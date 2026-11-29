import json
import logging
import os
import sys
import threading
import time
from django.apps import AppConfig
from django.db.backends.signals import connection_created
from django.utils import timezone

logger = logging.getLogger(__name__)
_auto_sync_started = False
_auto_sync_start_lock = threading.Lock()
_auto_sync_worker_lock = threading.Lock()

AUTO_SYNC_SINGLETON_CACHE_KEY = 'in_process_auto_sync_singleton'

MANAGEMENT_COMMANDS_SKIP_AUTO_SYNC = frozenset({
    'migrate',
    'makemigrations',
    'showmigrations',
    'sqlmigrate',
    'check',
    'shell',
    'dbshell',
    'test',
    'createsuperuser',
    'changepassword',
    'dumpdata',
    'loaddata',
    'flush',
    'clearsessions',
    'inspectdb',
    'diffsettings',
    'sendtestemail',
    'createcachetable',
    'backup_database',
    'backup_restore_users',
    'reset_admin',
    'collectstatic',
    'scan_hero_quality',
    'crawl_movies',
    'enrich_tmdb_media',
    'sync_actor_avatars',
    'check_storage',
    'crawl_kkphim_backfill',
    'crawl_kkphim_incremental',
    'audit_kkphim_episodes',
    'auto_sync_kkphim',
    'run_auto_sync',
    'resync_active_servers',
    'repair_movie_sync_status',
    'reconcile_kkphim_catalog',
    'repair_movie_classifications',
    'normalize_vietnamese_nfc',
    'crawl_kkphim_status',
})


def _should_start_auto_sync_worker(argv=None, environ=None) -> bool:
    """
    Strictly guard in-process auto-sync daemon startup (`[B-H5]`):
    - NEVER start during ANY Django management command (`createsuperuser`, `dumpdata`,
      `loaddata`, `migrate`, `makemigrations`, `collectstatic`, `shell`, `test`, `check`, etc.).
    - When invoked via `manage.py` or `django-admin`, ONLY `runserver` (with `--noreload`
      or `RUN_MAIN=true`) is eligible.
    - NEVER start inside Gunicorn or Celery worker processes.
    """
    args = list(sys.argv if argv is None else argv)
    env = os.environ if environ is None else environ

    is_manage_command = any(cmd in args for cmd in MANAGEMENT_COMMANDS_SKIP_AUTO_SYNC)
    if is_manage_command:
        return False

    prog = str(args[0]) if args else ''
    prog_base = os.path.basename(prog).lower()
    if prog_base in ('manage.py', 'django-admin', 'django-admin.py', 'pytest', 'pytest.exe'):
        if 'runserver' not in args:
            return False

    enable_thread = str(env.get('ENABLE_IN_PROCESS_CRAWLER', 'True')).lower() in ('true', '1', 'yes')
    if not enable_thread:
        return False

    is_gunicorn_worker = 'gunicorn' in prog.lower() or any('gunicorn' in str(arg).lower() for arg in args)
    is_celery_process = 'celery' in prog.lower() or any('celery' in str(arg).lower() for arg in args)
    if is_gunicorn_worker or is_celery_process:
        return False

    is_runserver = 'runserver' in args
    has_noreload = '--noreload' in args
    if is_runserver and not has_noreload and str(env.get('RUN_MAIN', '')).lower() != 'true':
        return False

    return True


def _run_in_process_auto_sync_iteration() -> dict:
    """
    Execute a single guarded iteration of the in-process auto-sync worker:
    - Honors Admin `SystemSetting` (`crawler_enabled`, `crawler_interval_minutes`, `crawler_pages`).
    - Requires global `acquire_crawler_mutex(CRAWLER_GLOBAL_LOCK_NAME)` so it NEVER collides
      with Celery Beat or CLI runs (`[B-H5]`).
    - Persists `CrawlLog(trigger='auto_inproc', ...)` for full observability.
    """
    from core.models import CrawlLog, SystemSetting
    from core.services.kkphim_sync_service import run_auto_sync_cycle
    from core.tasks import (
        CRAWLER_GLOBAL_LOCK_NAME,
        _get_active_crawl_sources_label,
        acquire_crawler_mutex,
        recover_stale_crawl_logs,
    )
    from core.cache_keys import invalidate_movie_caches, invalidate_taxonomy_caches

    setting_enabled = (
        SystemSetting.objects.filter(key='crawler_enabled').first()
        or SystemSetting.objects.filter(key='auto_crawl_enabled').first()
    )
    is_enabled = (
        setting_enabled.value.strip().lower() not in ('false', '0', 'no', 'off')
        if (setting_enabled and str(setting_enabled.value or '').strip() != '')
        else True
    )

    setting_interval = (
        SystemSetting.objects.filter(key='crawler_interval_minutes').first()
        or SystemSetting.objects.filter(key='auto_crawl_interval_minutes').first()
    )
    try:
        interval_min = int(setting_interval.value) if setting_interval else 5
    except (TypeError, ValueError):
        interval_min = 5
    interval_min = max(5, min(1440, interval_min))

    if not is_enabled:
        return {'status': 'disabled', 'interval_min': interval_min}

    setting_pages = (
        SystemSetting.objects.filter(key='crawler_pages').first()
        or SystemSetting.objects.filter(key='auto_crawl_pages').first()
    )
    try:
        pages_to_crawl = max(1, min(10, int(setting_pages.value))) if setting_pages else 3
    except (TypeError, ValueError):
        pages_to_crawl = 3

    with acquire_crawler_mutex(CRAWLER_GLOBAL_LOCK_NAME, ttl=600) as acquired:
        if not acquired:
            logger.info("In-process auto-sync skipped: global crawler mutex is busy.")
            return {'status': 'locked', 'interval_min': interval_min}

        log = CrawlLog.objects.create(
            trigger='auto_inproc',
            sources=_get_active_crawl_sources_label(),
            pages=pages_to_crawl,
            status='running',
        )
        recover_stale_crawl_logs(stale_after_seconds=60, exclude_log_id=str(log._id), mutex_held_by_caller=True)
        try:
            logger.info(
                "Auto-sync worker starting run: pages=%d (interval=%d min)",
                pages_to_crawl,
                interval_min,
            )
            res = run_auto_sync_cycle(pages=pages_to_crawl)
            created_cnt = int(res.get('created_count', 0) or 0)
            updated_cnt = int(res.get('updated_count', 0) or 0)
            episodes_cnt = int(res.get('episodes_count', 0) or 0)
            errors = list(res.get('errors') or [])
            sync_st = str(res.get('status') or '').lower()
            if sync_st in ('success', 'skipped_no_active_servers'):
                final_status = 'success'
            elif sync_st == 'partial':
                final_status = 'partial'
            else:
                final_status = 'failed'

            log.status = final_status
            log.created_count = created_cnt
            log.updated_count = updated_cnt
            log.episodes_count = episodes_cnt
            log.errors_json = json.dumps(errors[:20], ensure_ascii=False)
            log.finished_at = timezone.now()
            log.save(update_fields=[
                'status', 'created_count', 'updated_count', 'episodes_count', 'errors_json', 'finished_at'
            ])

            logger.info(
                "Auto-sync worker finished run (%s): synced=%d, created=%d, updated=%d, eps=%d",
                final_status,
                res.get('synced_count', 0),
                created_cnt,
                updated_cnt,
                episodes_cnt,
            )
            if created_cnt or updated_cnt or episodes_cnt:
                invalidate_movie_caches(bump_catalog=True)
                invalidate_taxonomy_caches()
            return {
                'status': final_status,
                'interval_min': interval_min,
                'log_id': str(log._id),
                'created': created_cnt,
                'updated': updated_cnt,
                'episodes': episodes_cnt,
            }
        except Exception as exc:
            log.status = 'failed'
            log.errors_json = json.dumps([str(exc)], ensure_ascii=False)
            log.finished_at = timezone.now()
            log.save(update_fields=['status', 'errors_json', 'finished_at'])
            raise


def _auto_sync_worker():
    """Tiến trình chạy ngầm định kỳ 24/7 tự động cào phim mới & cập nhật tập mới nhất từ tất cả nguồn active."""
    if not _auto_sync_worker_lock.acquire(blocking=False):
        logger.info("Auto-sync worker already running in this process; skipping duplicate.")
        return

    pid = os.getpid()
    acquired_cache_singleton = False
    try:
        from django.core.cache import cache
        acquired_cache_singleton = bool(cache.add(AUTO_SYNC_SINGLETON_CACHE_KEY, pid, timeout=120))
        if not acquired_cache_singleton:
            logger.info(
                "Auto-sync singleton lock '%s' already held by another process; skipping duplicate.",
                AUTO_SYNC_SINGLETON_CACHE_KEY,
            )
            return

        # Chờ 30s sau khi server khởi động
        time.sleep(30)
        while True:
            interval_min = 15
            try:
                from django.db import close_old_connections
                close_old_connections()
                try:
                    cache.set(AUTO_SYNC_SINGLETON_CACHE_KEY, pid, timeout=max(120, interval_min * 60 + 120))
                except Exception:
                    pass

                outcome = _run_in_process_auto_sync_iteration()
                interval_min = int(outcome.get('interval_min', 15) or 15)
            except Exception as exc:
                logger.exception("Auto-sync worker iteration failed: %s", exc)
            finally:
                try:
                    from django.db import close_old_connections
                    close_old_connections()
                except Exception as exc:
                    logger.warning("Failed closing old DB connections in auto_sync_worker: %s", exc)

            try:
                cache.set(AUTO_SYNC_SINGLETON_CACHE_KEY, pid, timeout=max(120, interval_min * 60 + 120))
            except Exception:
                pass
            time.sleep(interval_min * 60)
    finally:
        if acquired_cache_singleton:
            try:
                from django.core.cache import cache
                if cache.get(AUTO_SYNC_SINGLETON_CACHE_KEY) == pid:
                    cache.delete(AUTO_SYNC_SINGLETON_CACHE_KEY)
            except Exception:
                pass
        _auto_sync_worker_lock.release()


def _enable_sqlite_wal_high_concurrency(sender, connection, **kwargs):
    """Kích hoạt chế độ WAL (Write-Ahead Logging) & page cache 64MB giúp SQLite chịu tải đọc/ghi đồng thời ổn định."""
    if connection.vendor == 'sqlite':
        try:
            with connection.cursor() as cursor:
                cursor.execute('PRAGMA journal_mode=WAL;')
                cursor.execute('PRAGMA wal_autocheckpoint=1000;')
                cursor.execute('PRAGMA journal_size_limit=67108864;')
                cursor.execute('PRAGMA synchronous=NORMAL;')
                cursor.execute('PRAGMA busy_timeout=30000;')
                cursor.execute('PRAGMA cache_size=-64000;')
                cursor.execute('PRAGMA mmap_size=268435456;')
                cursor.execute('PRAGMA temp_store=MEMORY;')
                cursor.execute('PRAGMA foreign_keys=ON;')
        except Exception as exc:
            logger.warning("Failed to enable SQLite WAL pragmas: %s", exc)


class CoreConfig(AppConfig):
    name = 'core'

    def ready(self):
        import core.signals
        try:
            from core.sync_signals import register_sync_signals
            register_sync_signals()
        except Exception as exc:
            logger.warning("Failed to register sync signals: %s", exc)
        if 'check_storage' not in sys.argv:
            connection_created.connect(
                _enable_sqlite_wal_high_concurrency,
                dispatch_uid='enable_sqlite_wal_mode',
            )

        global _auto_sync_started
        with _auto_sync_start_lock:
            if not _auto_sync_started and _should_start_auto_sync_worker(sys.argv, os.environ):
                _auto_sync_started = True
                threading.Thread(target=_auto_sync_worker, daemon=True, name='kkphim-auto-sync').start()
