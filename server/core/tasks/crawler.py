import json
import logging
import secrets
import threading
import time
from datetime import timedelta
from typing import Any

import requests
from celery import shared_task
from django.core.cache import cache
from django.db import close_old_connections
from django.db.models import Q
from django.utils import timezone

from core.cache_keys import (
    ACTIVE_SERVER_NODES_KEY,
    CRAWLER_GLOBAL_LOCK_NAME,
    SERVER_HEALTH_CACHE_KEY,
    invalidate_movie_caches,
    invalidate_site_settings_caches,
    invalidate_taxonomy_caches,
)
from core.models import BrokenReport, CrawlLog, Movie, ServerNode, SystemSetting
from core.services.crawler_service import ZeroCostMovieCrawler
from core.services.security import is_safe_public_url, ssrf_safe_fetch

from ._shared import (
    _facade_attr,
    _is_celery_worker_active,
    _resolve_movie_slug,
    acquire_crawler_mutex_facade,
    is_crawler_mutex_held_facade,
    single_flight_cache_lock,
)

logger = logging.getLogger('core.tasks')

_KKPHIM_PRIMARY_SOURCES = frozenset({'kkphim', 'phimapi', 'new', 'all'})


def recover_stale_crawl_logs(
    *,
    stale_after_seconds: int = 900,
    exclude_log_id: str | None = None,
    mutex_held_by_caller: bool = False,
) -> int:
    """
    Recover orphaned `CrawlLog(status='running')` rows whose Celery/CLI worker was hard-killed
    or whose distributed mutex expired (`[B-H6]`).
    - When `mutex_held_by_caller=True`, the caller currently owns the exclusive global crawler mutex,
      so ANY other `status='running'` log older than `stale_after_seconds` is guaranteed orphaned.
    - When `mutex_held_by_caller=False`, only recovers stale rows if the global mutex is NOT held
      (or if the row is older than max(stale_after_seconds, 3600)).
    """
    tz = _facade_attr('timezone', timezone)
    now = tz.now()
    bounded_sec = max(10, int(stale_after_seconds or 900))
    if not mutex_held_by_caller and is_crawler_mutex_held_facade():
        # Mutex is actively held by a live worker; only reap truly ancient (>1h) ghosts
        bounded_sec = max(bounded_sec, 3600)

    cutoff = now - timedelta(seconds=bounded_sec)
    qs = CrawlLog.objects.filter(
        status='running',
        finished_at__isnull=True,
        started_at__lt=cutoff,
    )
    if exclude_log_id:
        qs = qs.exclude(_id=exclude_log_id)

    stale_logs = list(qs[:100])
    if not stale_logs:
        return 0

    recovered = 0
    for row in stale_logs:
        try:
            existing_errs = json.loads(row.errors_json or '[]')
            if not isinstance(existing_errs, list):
                existing_errs = [existing_errs]
        except Exception:
            existing_errs = []
        existing_errs.append(
            f"Recovered stale running CrawlLog at {now.isoformat()} (worker timeout or expired mutex)."
        )
        row.status = 'failed'
        row.errors_json = json.dumps(existing_errs[:20], ensure_ascii=False)
        row.finished_at = now
        row.save(update_fields=['status', 'errors_json', 'finished_at'])
        recovered += 1

    if recovered:
        logger.warning("Recovered %d stale 'running' CrawlLog row(s).", recovered)
    return recovered


@shared_task(name='core.tasks.recover_stale_crawl_logs_task', soft_time_limit=60, time_limit=90)
def recover_stale_crawl_logs_task(stale_after_seconds: int = 900) -> dict[str, Any]:
    """Periodic Celery task to reap orphaned `CrawlLog(status='running')` rows (`[B-H6]`)."""
    recover_fn = _facade_attr('recover_stale_crawl_logs', recover_stale_crawl_logs)
    recovered = recover_fn(stale_after_seconds=stale_after_seconds, mutex_held_by_caller=False)
    return {'status': 'ok', 'recovered': recovered}


def _get_dynamic_crawler_settings() -> dict[str, Any]:
    """
    Read Admin crawler `SystemSetting` controls dynamically so periodic Beat tasks honor
    Admin interval/pages/limit updates without requiring a Beat restart (`[B-C11]`).
    """
    keys = [
        'crawler_enabled',
        'auto_crawl_enabled',
        'crawler_pages',
        'auto_crawl_pages',
        'crawler_interval_minutes',
        'auto_crawl_interval_minutes',
        'crawler_ongoing_interval_minutes',
        'crawler_ongoing_limit',
    ]
    try:
        rows = dict(SystemSetting.objects.filter(key__in=keys).values_list('key', 'value'))
    except Exception:
        rows = {}

    raw_enabled = rows.get('crawler_enabled')
    if raw_enabled is None or str(raw_enabled).strip() == '':
        raw_enabled = rows.get('auto_crawl_enabled')
    enabled = True
    if raw_enabled is not None and str(raw_enabled).strip() != '':
        enabled = str(raw_enabled).strip().lower() not in ('false', '0', 'no', 'off')

    def _opt_int(key1: str, key2: str | None = None) -> int | None:
        raw = rows.get(key1)
        if (raw is None or str(raw).strip() == '') and key2:
            raw = rows.get(key2)
        if raw is None or str(raw).strip() == '':
            return None
        try:
            return int(str(raw).strip())
        except (TypeError, ValueError):
            return None

    pages_val = _opt_int('crawler_pages', 'auto_crawl_pages')
    if pages_val is not None:
        pages_val = max(1, min(10, pages_val))

    interval_val = _opt_int('crawler_interval_minutes', 'auto_crawl_interval_minutes')
    if interval_val is not None:
        interval_val = max(1, min(1440, interval_val))

    ongoing_interval_val = _opt_int('crawler_ongoing_interval_minutes')
    if ongoing_interval_val is not None:
        ongoing_interval_val = max(5, min(1440, ongoing_interval_val))

    ongoing_limit_val = _opt_int('crawler_ongoing_limit')
    if ongoing_limit_val is not None:
        ongoing_limit_val = max(1, min(500, ongoing_limit_val))

    return {
        'enabled': enabled,
        'pages': pages_val,
        'interval_minutes': interval_val,
        'ongoing_interval_minutes': ongoing_interval_val,
        'ongoing_limit': ongoing_limit_val,
    }


def _is_crawler_enabled_default_true() -> bool:
    """Default `crawler_enabled` to True when unset in SystemSetting."""
    cfg_fn = _facade_attr('_get_dynamic_crawler_settings', _get_dynamic_crawler_settings)
    return bool(cfg_fn().get('enabled', True))


def _get_active_crawl_sources_label() -> str:
    try:
        from core.services.kkphim_sync_service import get_active_crawlable_server_nodes
        nodes = get_active_crawlable_server_nodes()
        if nodes:
            return ','.join(n.code or n.name for n in nodes)[:255]
    except Exception:
        pass
    return 'phimapi'


def _check_crawler_interval_throttle(
    *,
    trigger: str,
    interval_minutes: int | None,
    min_floor_seconds: int,
) -> dict[str, Any] | None:
    """Return a throttled payload if the previous completed run for `trigger` is within its dynamic interval."""
    if interval_minutes is None:
        return None
    last_completed = (
        CrawlLog.objects.filter(
            trigger=trigger,
            status__in=('success', 'partial'),
            finished_at__isnull=False,
        )
        .order_by('-finished_at')
        .only('finished_at')
        .first()
    )
    if last_completed is None or last_completed.finished_at is None:
        return None
    min_gap_sec = max(min_floor_seconds, int(interval_minutes) * 60 - 30)
    tz = _facade_attr('timezone', timezone)
    elapsed_since = (tz.now() - last_completed.finished_at).total_seconds()
    if elapsed_since < min_gap_sec:
        return {
            'status': 'throttled_interval',
            'interval_minutes': interval_minutes,
            'next_run_in_seconds': max(1, int(min_gap_sec - elapsed_since)),
            'created': 0,
            'updated': 0,
            'episodes': 0,
            'duration_seconds': 0.0,
        }
    return None


def _map_sync_status_to_log_status(sync_status: Any) -> str:
    sync_st = str(sync_status or '').lower()
    if sync_st in ('success', 'skipped_no_active_servers'):
        return 'success'
    if sync_st == 'partial':
        return 'partial'
    return 'failed'


def _normalize_sources_list(raw_sources: Any, default: str = 'kkphim') -> list[str]:
    if isinstance(raw_sources, (list, tuple)):
        raw_list = [str(s).strip().lower() for s in raw_sources if str(s).strip()]
    else:
        raw_list = [s.strip().lower() for s in str(raw_sources or default).split(',') if s.strip()]
    source_list = [s for s in raw_list if s]
    return source_list or [default]


@shared_task(name='core.tasks.auto_sync_fast_feed_task', bind=True, soft_time_limit=540, time_limit=600)
def auto_sync_fast_feed_task(self, pages: int | None = None, log_id: str | None = None, force: bool = False) -> dict[str, Any]:
    """
    Stream 1 (Celery Beat periodic):
    Scans pages 1..pages across ALL active Admin crawlable servers (`kkphim_v3`, `ophim_v1`,
    `nguonc_v1`, `generic_json`), honors Admin `SystemSetting` interval/pages dynamically (`[B-C11]`),
    recovers stale running `CrawlLog` rows (`[B-H6]`), and persists `CrawlLog(trigger='auto_fast', ...)`.
    """
    started = time.monotonic()
    cfg = _facade_attr('_get_dynamic_crawler_settings', _get_dynamic_crawler_settings)()

    if not force and not cfg['enabled']:
        return {'status': 'disabled', 'created': 0, 'updated': 0, 'episodes': 0, 'duration_seconds': 0.0}

    # Honor Admin crawler_interval_minutes dynamically for periodic runs (`[B-C11]`)
    if not force:
        throttled = _check_crawler_interval_throttle(
            trigger='auto_fast',
            interval_minutes=cfg['interval_minutes'],
            min_floor_seconds=30,
        )
        if throttled is not None:
            return throttled

    with acquire_crawler_mutex_facade(CRAWLER_GLOBAL_LOCK_NAME, ttl=600) as acquired:
        if not acquired:
            return {'status': 'locked', 'created': 0, 'updated': 0, 'episodes': 0, 'duration_seconds': 0.0}

        effective_pages = cfg['pages'] if (not force and cfg['pages'] is not None) else (pages if pages is not None else 3)
        clean_pages = max(1, min(10, int(effective_pages or 3)))
        sources_label_fn = _facade_attr('_get_active_crawl_sources_label', _get_active_crawl_sources_label)
        log = CrawlLog.objects.filter(_id=log_id).first() if log_id else None
        if log is None:
            log = CrawlLog.objects.create(
                trigger='auto_fast',
                sources=sources_label_fn(),
                pages=clean_pages,
                status='running',
            )

        # Reap any previously crashed/stale 'running' CrawlLogs now that we hold the exclusive mutex (`[B-H6]`)
        _facade_attr('recover_stale_crawl_logs', recover_stale_crawl_logs)(
            stale_after_seconds=60,
            exclude_log_id=str(log._id),
            mutex_held_by_caller=True,
        )

        close_old_connections()
        tz = _facade_attr('timezone', timezone)
        try:
            from core.services.kkphim_sync_service import run_auto_sync_cycle
            res = run_auto_sync_cycle(pages=clean_pages)
            created_cnt = int(res.get('created_count', 0) or 0)
            updated_cnt = int(res.get('updated_count', 0) or 0)
            episodes_cnt = int(res.get('episodes_count', 0) or 0)
            errors = list(res.get('errors') or [])
            final_status = _map_sync_status_to_log_status(res.get('status'))

            log.status = final_status
            log.created_count = created_cnt
            log.updated_count = updated_cnt
            log.episodes_count = episodes_cnt
            log.errors_json = json.dumps(errors[:20], ensure_ascii=False)
            log.finished_at = tz.now()
            log.save(update_fields=[
                'status', 'created_count', 'updated_count', 'episodes_count', 'errors_json', 'finished_at'
            ])

            if created_cnt or updated_cnt or episodes_cnt:
                _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(bump_catalog=True)
                _facade_attr('invalidate_taxonomy_caches', invalidate_taxonomy_caches)()
                _facade_attr('_dispatch_rebuild_curated_dashboard', _dispatch_rebuild_curated_dashboard)()

            duration = round(time.monotonic() - started, 2)
            return {
                'status': final_status,
                'sync_status': res.get('status'),
                'log_id': str(log._id),
                'pages': clean_pages,
                'created': created_cnt,
                'updated': updated_cnt,
                'episodes': episodes_cnt,
                'errors': errors[:20],
                'duration_seconds': duration,
            }
        except Exception as exc:
            logger.exception("auto_sync_fast_feed_task failed: %s", exc)
            log.status = 'failed'
            log.errors_json = json.dumps([str(exc)], ensure_ascii=False)
            log.finished_at = tz.now()
            log.save(update_fields=['status', 'errors_json', 'finished_at'])
            raise
        finally:
            close_old_connections()


@shared_task(name='core.tasks.auto_sync_ongoing_sweep_task', bind=True, soft_time_limit=3300, time_limit=3600)
def auto_sync_ongoing_sweep_task(self, limit: int | None = None, log_id: str | None = None, force: bool = False) -> dict[str, Any]:
    """
    Stream 2 (Celery Beat periodic):
    Sweeps ongoing / incomplete / under-populated movies ordered by `last_synced_at ASC NULLS FIRST`
    across ALL active crawlable ServerNodes, honors dynamic `SystemSetting` controls (`[B-C11]`),
    recovers stale `CrawlLog` rows (`[B-H6]`), and persists `CrawlLog(trigger='auto_ongoing', ...)`.
    """
    started = time.monotonic()
    cfg = _facade_attr('_get_dynamic_crawler_settings', _get_dynamic_crawler_settings)()

    if not force and not cfg['enabled']:
        return {'status': 'disabled', 'created': 0, 'updated': 0, 'episodes': 0, 'duration_seconds': 0.0}

    if not force:
        throttled = _check_crawler_interval_throttle(
            trigger='auto_ongoing',
            interval_minutes=cfg['ongoing_interval_minutes'],
            min_floor_seconds=60,
        )
        if throttled is not None:
            return throttled

    with acquire_crawler_mutex_facade(CRAWLER_GLOBAL_LOCK_NAME, ttl=3600) as acquired:
        if not acquired:
            return {'status': 'locked', 'created': 0, 'updated': 0, 'episodes': 0, 'duration_seconds': 0.0}

        effective_limit = (
            cfg['ongoing_limit']
            if (not force and cfg['ongoing_limit'] is not None)
            else (limit if limit is not None else 120)
        )
        bounded_limit = max(1, min(500, int(effective_limit or 120)))
        sources_label_fn = _facade_attr('_get_active_crawl_sources_label', _get_active_crawl_sources_label)
        log = CrawlLog.objects.filter(_id=log_id).first() if log_id else None
        if log is None:
            log = CrawlLog.objects.create(
                trigger='auto_ongoing',
                sources=sources_label_fn(),
                pages=bounded_limit,
                status='running',
            )

        _facade_attr('recover_stale_crawl_logs', recover_stale_crawl_logs)(
            stale_after_seconds=60,
            exclude_log_id=str(log._id),
            mutex_held_by_caller=True,
        )

        close_old_connections()
        tz = _facade_attr('timezone', timezone)
        try:
            from core.services.kkphim_sync_service import run_ongoing_sweep_cycle
            res = run_ongoing_sweep_cycle(limit=bounded_limit)
            updated_cnt = int(res.get('updated_count', 0) or 0)
            episodes_cnt = int(res.get('episodes_count', 0) or 0)
            errors = list(res.get('errors') or [])
            final_status = _map_sync_status_to_log_status(res.get('status'))

            log.status = final_status
            log.created_count = 0
            log.updated_count = updated_cnt
            log.episodes_count = episodes_cnt
            log.errors_json = json.dumps(errors[:20], ensure_ascii=False)
            log.finished_at = tz.now()
            log.save(update_fields=[
                'status', 'created_count', 'updated_count', 'episodes_count', 'errors_json', 'finished_at'
            ])

            if updated_cnt or episodes_cnt:
                _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(bump_catalog=True)

            duration = round(time.monotonic() - started, 2)
            return {
                'status': final_status,
                'sync_status': res.get('status'),
                'log_id': str(log._id),
                'limit': bounded_limit,
                'created': 0,
                'updated': updated_cnt,
                'episodes': episodes_cnt,
                'errors': errors[:20],
                'duration_seconds': duration,
            }
        except Exception as exc:
            logger.exception("auto_sync_ongoing_sweep_task failed: %s", exc)
            log.status = 'failed'
            log.errors_json = json.dumps([str(exc)], ensure_ascii=False)
            log.finished_at = tz.now()
            log.save(update_fields=['status', 'errors_json', 'finished_at'])
            raise
        finally:
            close_old_connections()


@shared_task(name='core.tasks.scheduled_crawl_latest_movies', soft_time_limit=600, time_limit=660)
def scheduled_crawl_latest_movies(source: str = 'all', pages: int = 2):
    settings_map = dict(
        SystemSetting.objects.filter(
            key__in=['crawler_enabled', 'crawler_pages', 'crawler_sources']
        ).values_list('key', 'value')
    )
    if (
        'crawler_enabled' in settings_map
        and str(settings_map['crawler_enabled'] or '').strip().lower() in ('false', '0', 'no', 'off')
    ):
        return {'status': 'disabled', 'created': 0, 'updated': 0, 'episodes': 0, 'errors': []}

    raw_pages = settings_map.get('crawler_pages')
    try:
        cfg_pages = (
            max(1, int(raw_pages))
            if raw_pages is not None and str(raw_pages).strip() != ''
            else max(1, int(pages or 2))
        )
    except (ValueError, TypeError):
        cfg_pages = max(1, int(pages or 2))

    raw_sources = settings_map.get('crawler_sources') or source or 'kkphim'
    source_list = _normalize_sources_list(raw_sources, default='kkphim')

    created_total = 0
    updated_total = 0
    episodes_total = 0
    errors: list[str] = []

    use_kkphim_sync = any(s in _KKPHIM_PRIMARY_SOURCES for s in source_list)
    extra_categories = [s for s in source_list if s not in _KKPHIM_PRIMARY_SOURCES]

    with acquire_crawler_mutex_facade(CRAWLER_GLOBAL_LOCK_NAME, ttl=600) as acquired:
        if not acquired:
            return {'status': 'locked', 'created': 0, 'updated': 0, 'episodes': 0, 'errors': []}

        if use_kkphim_sync:
            from core.services.kkphim_sync_service import run_auto_sync_cycle
            sync_res = run_auto_sync_cycle(pages=cfg_pages)
            created_total += int(sync_res.get('created_count', 0) or 0)
            updated_total += int(sync_res.get('updated_count', 0) or 0)
            episodes_total += int(sync_res.get('episodes_count', 0) or 0)
            if sync_res.get('errors'):
                errors.extend(sync_res['errors'])

        if extra_categories:
            crawler_cls = _facade_attr('ZeroCostMovieCrawler', ZeroCostMovieCrawler)
            crawler = crawler_cls(source=extra_categories[0])
            for cat in extra_categories:
                for p in range(1, cfg_pages + 1):
                    res = crawler.crawl_phimapi_page(p, category=cat)
                    created_total += int(res.get('created', 0) or 0)
                    updated_total += int(res.get('updated', 0) or 0)
                    episodes_total += int(res.get('episodes', 0) or 0)
                    if res.get('errors'):
                        errors.extend(res['errors'])

        _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(bump_catalog=True)
        _facade_attr('invalidate_taxonomy_caches', invalidate_taxonomy_caches)()
        _facade_attr('_dispatch_rebuild_curated_dashboard', _dispatch_rebuild_curated_dashboard)()
        return {
            'status': 'success' if (not errors or created_total or updated_total) else 'failed',
            'created': created_total,
            'updated': updated_total,
            'episodes': episodes_total,
            'errors': errors[:20],
        }


@shared_task(name='core.tasks.run_crawler_celery_task', bind=True, soft_time_limit=900, time_limit=960)
def run_crawler_celery_task(
    self,
    log_id: str,
    pages: int,
    sources: str,
    single_slug: str = '',
    mode: str = 'fast',
):
    """
    Tiến trình cào phim bất đồng bộ qua Celery Queue chuẩn Enterprise.
    Hỗ trợ các chế độ:
    - `fast`: quét nhanh pages 1..N từ active Admin ServerNode (Stream 1)
    - `ongoing`: quét sâu các phim đang chiếu / thiếu tập (Stream 2)
    - `resync`: làm sạch nguonc/streamc + đồng bộ lại các phim đang chiếu từ active ServerNode
    """
    log = CrawlLog.objects.filter(_id=log_id).first()
    if not log:
        return {'status': 'not_found'}

    clean_mode = str(mode or 'fast').strip().lower()
    created_total = 0
    updated_total = 0
    episodes_total = 0
    errors: list[str] = []
    synced_movie_id: str | None = None
    tz = _facade_attr('timezone', timezone)

    with acquire_crawler_mutex_facade(CRAWLER_GLOBAL_LOCK_NAME, ttl=960) as acquired:
        if not acquired:
            log.status = 'failed'
            log.errors_json = json.dumps(['Một tiến trình đồng bộ khác đang chạy. Vui lòng đợi hoàn tất.'], ensure_ascii=False)
            log.finished_at = tz.now()
            log.save(update_fields=['status', 'errors_json', 'finished_at'])
            return {'status': 'locked'}

        _facade_attr('recover_stale_crawl_logs', recover_stale_crawl_logs)(
            stale_after_seconds=60,
            exclude_log_id=str(log._id),
            mutex_held_by_caller=True,
        )
        close_old_connections()
        try:
            if single_slug:
                from core.services.kkphim_sync_service import sync_movie_detail
                res = sync_movie_detail(single_slug)
                if res.success:
                    synced_movie_id = res.movie_id or None
                    if res.created:
                        created_total += 1
                    else:
                        updated_total += 1
                    episodes_total += int(res.episodes_synced or 0)
                else:
                    errors.append(res.error or 'Lỗi khi đồng bộ phim từ KKPhim')
            elif clean_mode == 'ongoing':
                from core.services.kkphim_sync_service import run_ongoing_sweep_cycle
                limit_val = max(1, min(500, int(pages or 120)))
                sync_res = run_ongoing_sweep_cycle(limit=limit_val)
                updated_total += int(sync_res.get('updated_count', 0) or 0)
                episodes_total += int(sync_res.get('episodes_count', 0) or 0)
                if sync_res.get('errors'):
                    errors.extend(sync_res['errors'])
            elif clean_mode == 'resync':
                from core.management.commands.resync_active_servers import Command as ResyncCommand
                limit_val = max(1, min(500, int(pages or 120)))
                resync_res = ResyncCommand().run_resync(
                    ongoing_only=True,
                    clean_legacy=True,
                    limit=limit_val,
                )
                updated_total += int(resync_res.get('ok_count', 0) or 0)
                episodes_total += int(resync_res.get('episodes_count', 0) or 0)
                if resync_res.get('errors'):
                    errors.extend(resync_res['errors'])
            else:
                source_list = _normalize_sources_list(sources, default='kkphim')
                clean_pages = max(1, int(pages or 1))
                kkphim_ran = False
                crawler = None
                crawler_cls = _facade_attr('ZeroCostMovieCrawler', ZeroCostMovieCrawler)

                for src in source_list:
                    if src in _KKPHIM_PRIMARY_SOURCES:
                        if not kkphim_ran:
                            from core.services.kkphim_sync_service import run_auto_sync_cycle
                            kkphim_ran = True
                            sync_res = run_auto_sync_cycle(pages=clean_pages)
                            created_total += int(sync_res.get('created_count', 0) or 0)
                            updated_total += int(sync_res.get('updated_count', 0) or 0)
                            episodes_total += int(sync_res.get('episodes_count', 0) or 0)
                            if sync_res.get('errors'):
                                errors.extend(sync_res['errors'])
                    else:
                        if crawler is None:
                            crawler = crawler_cls()
                        for p in range(1, clean_pages + 1):
                            res = crawler.crawl_phimapi_page(p, category=src)
                            created_total += int(res.get('created', 0) or 0)
                            updated_total += int(res.get('updated', 0) or 0)
                            episodes_total += int(res.get('episodes', 0) or 0)
                            if res.get('errors'):
                                errors.extend(res['errors'])

            log.status = 'success'
            log.created_count = created_total
            log.updated_count = updated_total
            log.episodes_count = episodes_total
            log.errors_json = json.dumps(errors[:20], ensure_ascii=False)
            log.finished_at = tz.now()
            log.save()

            _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(
                movie_id=synced_movie_id,
                slug=single_slug or None,
                bump_catalog=True,
            )
            _facade_attr('invalidate_taxonomy_caches', invalidate_taxonomy_caches)()
            _facade_attr('_dispatch_rebuild_curated_dashboard', _dispatch_rebuild_curated_dashboard)()
            return {
                'status': 'success',
                'mode': clean_mode,
                'created': created_total,
                'updated': updated_total,
                'episodes': episodes_total,
            }
        except Exception as exc:
            logger.exception("run_crawler_celery_task failed for log %s: %s", log_id, exc)
            log.status = 'failed'
            errors.append(str(exc))
            log.errors_json = json.dumps(errors[:20], ensure_ascii=False)
            log.finished_at = tz.now()
            log.save()
            raise
        finally:
            close_old_connections()


@shared_task(name='core.tasks.jit_sync_movie_task', bind=True, soft_time_limit=60, time_limit=90)
def jit_sync_movie_task(self, slug: str) -> dict[str, Any]:
    """
    Đồng bộ tập phim JIT bất đồng bộ cho getMovie (thay thế luồng đồng bộ & worker.join(3.0)).
    """
    clean_slug = _facade_attr('_resolve_movie_slug', _resolve_movie_slug)(slug)
    if not clean_slug:
        return {'success': False, 'status': 'invalid_slug'}

    cache_backend = _facade_attr('cache', cache)
    lock_key = f"jit_sync_movie_lock:{clean_slug}"
    if not cache_backend.add(lock_key, '1', timeout=60):
        return {'success': True, 'status': 'already_syncing', 'slug': clean_slug}

    close_old_connections()
    try:
        from core.services.kkphim_sync_service import sync_movie_detail
        res = sync_movie_detail(clean_slug)
        _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(
            movie_id=res.movie_id or None,
            slug=clean_slug,
            bump_catalog=False,
        )
        return {
            'success': bool(res.success),
            'status': res.sync_status,
            'slug': clean_slug,
            'movie_id': res.movie_id,
            'episodes_synced': res.episodes_synced,
            'error': res.error,
        }
    except Exception as exc:
        logger.warning("jit_sync_movie_task failed for slug '%s': %s", clean_slug, exc)
        return {'success': False, 'status': 'FAILED', 'slug': clean_slug, 'error': str(exc)}
    finally:
        cache_backend.delete(lock_key)
        close_old_connections()


@shared_task(name='core.tasks.trigger_on_demand_self_heal', bind=True, soft_time_limit=60, time_limit=90)
def trigger_on_demand_self_heal(self, movie_id_or_slug: str) -> dict[str, Any]:
    """
    Background Celery task on the 'crawler' queue for on-demand JIT self-heal.
    Resolves movie by ID or slug, then executes sync_movie_detail asynchronously.
    """
    slug = _facade_attr('_resolve_movie_slug', _resolve_movie_slug)(movie_id_or_slug)
    if not slug:
        return {'success': False, 'status': 'invalid_identifier'}

    jit_fn = _facade_attr('jit_sync_movie_task', jit_sync_movie_task)
    return jit_fn(slug)


_trigger_on_demand_self_heal = trigger_on_demand_self_heal


@shared_task(name='core.tasks.rebuild_curated_dashboard_cache_task', soft_time_limit=180, time_limit=240)
def rebuild_curated_dashboard_cache_task() -> dict[str, Any]:
    """
    Background worker task to rebuild the fresh curated dashboard cache after crawler runs or catalog bumps,
    preventing user-facing cache stampedes while CURATED_DASHBOARD_STALE_KEY serves instant responses.
    """
    close_old_connections()
    try:
        from django.test import RequestFactory
        from core.views.movie_views import getCuratedDashboard
        rf = RequestFactory()
        req = rf.get('/api/curated-dashboard/')
        resp = getCuratedDashboard(req)
        return {'status': 'ok', 'http_status': getattr(resp, 'status_code', 200)}
    except Exception as exc:
        logger.warning("rebuild_curated_dashboard_cache_task failed: %s", exc)
        return {'status': 'error', 'detail': str(exc)}
    finally:
        close_old_connections()


def _dispatch_rebuild_curated_dashboard():
    """Dispatch background cache rebuild for curated dashboard without raising."""
    rebuild_task = _facade_attr('rebuild_curated_dashboard_cache_task', rebuild_curated_dashboard_cache_task)
    try:
        rebuild_task.apply_async(queue='crawler')
    except Exception:
        try:
            rebuild_task.delay()
        except Exception as exc:
            logger.debug("rebuild_curated_dashboard_cache_task dispatch skipped: %s", exc)


@shared_task(name='core.tasks.repair_incomplete_movies_task', bind=True, soft_time_limit=1500, time_limit=1800)
def repair_incomplete_movies_task(self, limit: int = 50) -> dict[str, Any]:
    """
    Tiến trình Celery vá các phim thiếu tập (INCOMPLETE/FAILED), thay thế raw threading.Thread
    trong triggerSyncRepair.
    """
    bounded_limit = max(1, min(200, int(limit or 50)))
    lock_key = 'admin_sync_repair_background_lock'
    lock_owner = secrets.token_hex(8)
    with single_flight_cache_lock(lock_key, lock_owner, timeout=1800) as acquired:
        if not acquired:
            return {'status': 'busy', 'repaired': 0, 'failed': 0}

        close_old_connections()
        repaired = 0
        failed = 0
        slugs_processed: list[str] = []
        from core.services.kkphim_sync_service import (
            find_multi_audio_mismatch_movie_ids,
            sync_movie_detail,
        )

        mismatch_ids = find_multi_audio_mismatch_movie_ids()
        repair_q = Q(sync_status__in=['INCOMPLETE', 'FAILED', 'PENDING'])
        if mismatch_ids:
            repair_q |= Q(_id__in=mismatch_ids)
        incomplete_slugs = list(
            Movie.objects.filter(repair_q)
            .exclude(slug='')
            .values_list('slug', flat=True)[:bounded_limit]
        )
        for slug in incomplete_slugs:
            clean_slug = str(slug or '').strip()
            if not clean_slug:
                continue
            try:
                res = sync_movie_detail(clean_slug)
                slugs_processed.append(clean_slug)
                if res.success:
                    repaired += 1
                else:
                    failed += 1
            except Exception as exc:
                failed += 1
                logger.error("repair_incomplete_movies_task error for '%s': %s", clean_slug, exc)
            finally:
                close_old_connections()

        if repaired > 0:
            _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(bump_catalog=True)

        return {
            'status': 'completed',
            'limit': bounded_limit,
            'total': len(incomplete_slugs),
            'repaired': repaired,
            'failed': failed,
            'slugs': slugs_processed[:50],
        }


@shared_task(name='core.tasks.auto_heal_report_task', bind=True, soft_time_limit=60, time_limit=90)
def auto_heal_report_task(self, report_id: str, slug: str) -> dict[str, Any]:
    """
    Tác vụ Celery 1-Click Auto-Heal cho BrokenReport, thay thế cuộc gọi crawler đồng bộ
    trong HTTP handler autoHealReport.
    """
    clean_slug = str(slug or '').strip()
    close_old_connections()
    tz = _facade_attr('timezone', timezone)
    try:
        report = BrokenReport.objects.select_related('movie', 'episode').filter(_id=report_id).first()
        if report is None:
            return {'status': 'not_found', 'report_id': str(report_id)}

        target_slug = clean_slug or (report.movie.slug if report.movie else '')
        if not target_slug:
            return {'status': 'invalid', 'report_id': str(report_id), 'detail': 'Missing slug'}

        from core.services.kkphim_sync_service import sync_movie_detail
        sync_res = sync_movie_detail(target_slug)
        if not sync_res.success:
            logger.warning(
                "auto_heal_report_task failed syncing '%s' for report %s: %s",
                target_slug,
                report_id,
                sync_res.error,
            )
            return {
                'status': 'failed',
                'report_id': str(report_id),
                'slug': target_slug,
                'error': sync_res.error,
            }

        now = tz.now()
        report.status = 'resolved'
        report.resolvedAt = now
        report.admin_note = (
            f'Tự động sửa link thành công qua Celery Auto-Heal lúc '
            f'{now.strftime("%H:%M %d/%m/%Y")} ({sync_res.episodes_synced} tập).'
        )
        report.save(update_fields=['status', 'resolvedAt', 'admin_note'])

        movie_id_str = str(report.movie_id) if report.movie_id else (sync_res.movie_id or None)
        _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(
            movie_id=movie_id_str,
            slug=target_slug,
            bump_catalog=True,
        )
        return {
            'status': 'resolved',
            'report_id': str(report_id),
            'movie_id': movie_id_str,
            'slug': target_slug,
            'episodes_synced': sync_res.episodes_synced,
        }
    except Exception as exc:
        logger.exception("auto_heal_report_task crashed for report %s: %s", report_id, exc)
        return {'status': 'error', 'report_id': str(report_id), 'error': str(exc)}
    finally:
        close_old_connections()


@shared_task(name='core.tasks.check_servers_health_task', bind=True, soft_time_limit=45, time_limit=60)
def check_servers_health_task(self) -> dict[str, Any]:
    """
    Kiểm tra sức khỏe tất cả ServerNode bất đồng bộ (HEAD ping có chống SSRF)
    và lưu cache để trang Admin đọc tức thì.
    """
    close_old_connections()
    tz = _facade_attr('timezone', timezone)
    cache_backend = _facade_attr('cache', cache)
    is_safe_fn = _facade_attr('is_safe_public_url', is_safe_public_url)
    requests_mod = _facade_attr('requests', requests)
    fetch_fn = _facade_attr('ssrf_safe_fetch', ssrf_safe_fetch)

    try:
        servers = list(ServerNode.objects.order_by('priority', 'name'))
        results: list[dict[str, Any]] = []
        now = tz.now()

        for node in servers:
            status_val = 'online'
            latency = 20
            base_url = str(node.base_url or '').strip()

            if base_url:
                if not is_safe_fn(base_url):
                    status_val = 'offline'
                    latency = 0
                else:
                    start = time.monotonic()
                    try:
                        resp = fetch_fn(
                            base_url,
                            headers={'User-Agent': 'MeoPhim-HealthCheck/1.0'},
                            timeout=(1.5, 1.5),
                            request_fn=requests_mod.head,
                        )
                        latency = max(10, int((time.monotonic() - start) * 1000))
                        status_val = 'online' if resp.status_code < 400 else 'degraded'
                    except Exception as exc:
                        logger.debug("Health check failed for ServerNode %s (%s): %s", node.name, base_url, exc)
                        status_val = 'offline'
                        latency = 0

            node.status = status_val
            node.latency_ms = latency
            node.last_checked_at = now
            results.append({
                '_id': str(node._id),
                'name': node.name,
                'server_type': node.server_type,
                'base_url': node.base_url,
                'priority': node.priority,
                'is_active': node.is_active,
                'status': node.status,
                'latency_ms': node.latency_ms,
                'last_checked_at': now.isoformat(),
            })

        if servers:
            ServerNode.objects.bulk_update(
                servers,
                ['status', 'latency_ms', 'last_checked_at'],
                batch_size=100,
            )

        payload = {
            'checked': len(results),
            'servers': results,
            'checked_at': now.isoformat(),
        }
        cache_backend.set(SERVER_HEALTH_CACHE_KEY, payload, timeout=300)
        cache_backend.delete(ACTIVE_SERVER_NODES_KEY)
        _facade_attr('invalidate_site_settings_caches', invalidate_site_settings_caches)()
        return payload
    finally:
        close_old_connections()


def _execute_server_crawl_job(job_id: int | str):
    """Execute a ServerCrawlJob synchronously with proper DB connection hygiene."""
    close_old_connections()
    try:
        from core.services.full_crawl_engine import FullCatalogSyncEngine
        engine = FullCatalogSyncEngine(job_id=job_id)
        return engine.run()
    finally:
        close_old_connections()


@shared_task(name='core.tasks.run_server_crawl_job_task', bind=True, soft_time_limit=36000, time_limit=36600)
def run_server_crawl_job_task(self, job_id: int | str):
    """
    Celery background runner executing a ServerCrawlJob with reverse pagination,
    deep multi-audio episode sync, and non-destructive ingest via FullCatalogSyncEngine.
    """
    exec_fn = _facade_attr('_execute_server_crawl_job', _execute_server_crawl_job)
    return exec_fn(job_id)


def dispatch_server_crawl_job(job_id: int | str):
    """
    Dispatch a ServerCrawlJob to Celery worker if broker & worker are active,
    otherwise immediately launch a daemon background thread without blocking on Redis retries.
    """
    is_worker_active = _facade_attr('_is_celery_worker_active', _is_celery_worker_active)
    crawl_task = _facade_attr('run_server_crawl_job_task', run_server_crawl_job_task)
    exec_fn = _facade_attr('_execute_server_crawl_job', _execute_server_crawl_job)

    if is_worker_active():
        try:
            return crawl_task.delay(job_id)
        except Exception as exc:
            logger.warning(
                "Celery dispatch failed for crawl job %s: %s",
                job_id,
                exc,
            )
    else:
        logger.warning(
            "Celery worker/broker inactive for crawl job %s.",
            job_id,
        )

    is_dev = getattr(settings, 'DEBUG', False) or getattr(settings, 'IS_TESTING', False)
    if is_dev:
        t = threading.Thread(
            target=exec_fn,
            args=(job_id,),
            name=f"crawl-job-thread-{job_id}",
            daemon=True,
        )
        t.start()
        return None

    # In production, do not spawn unbounded long-running crawl threads inside web workers
    try:
        from core.models import ServerCrawlJob
        ServerCrawlJob.objects.filter(pk=job_id, status='pending').update(
            status='failed',
            error_log="Celery worker/broker is inactive. Please ensure celery service is running."
        )
    except Exception as update_exc:
        logger.error("Failed marking ServerCrawlJob %s as failed: %s", job_id, update_exc)
    return None
