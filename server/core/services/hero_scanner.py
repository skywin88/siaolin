"""
MeoPhim Background Hero Quality Scanner Service
===============================================
Zero-Impact Auto Background Scanner with Cross-Platform File Locking,
Concurrency Throttling, and Realtime Signal Integration.
"""

import concurrent.futures
import contextlib
import logging
import os
import sys
import threading
import time
from typing import Dict, Any, List

from django.conf import settings
from django.db import close_old_connections
from django.db.models import Q
from django.utils import timezone

from core.models import Movie, HeroBannerSettings
from core.services.image_quality import scan_single_movie_backdrop

logger = logging.getLogger('core.hero_scanner')

DEFAULT_BATCH_SIZE = 40
MAX_CONCURRENT_THREADS = 2
INTER_IMAGE_SLEEP_SEC = 0.05  # 50ms cooldown between scans to protect CPU


def _get_lock_file_path() -> str:
    media_root = getattr(settings, 'MEDIA_ROOT', '')
    if not media_root:
        media_root = os.path.join(getattr(settings, 'BASE_DIR', os.getcwd()), 'media')
    return os.path.join(media_root, '.hero_scanner.lock')


@contextlib.contextmanager
def file_scanner_lock():
    """
    Cross-platform non-blocking file lock context manager.
    Supports Windows (msvcrt) and POSIX/Linux (fcntl).
    Yields True if lock acquired, False if another worker is scanning.
    """
    lock_path = _get_lock_file_path()
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)

    lock_file = None
    has_lock = False

    try:
        lock_file = open(lock_path, 'a+b')
        if sys.platform == 'win32':
            import msvcrt
            try:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                has_lock = True
            except (IOError, OSError):
                has_lock = False
        else:
            import fcntl
            try:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                has_lock = True
            except (IOError, OSError):
                has_lock = False

        yield has_lock
    finally:
        if has_lock and lock_file:
            try:
                if sys.platform == 'win32':
                    import msvcrt
                    try:
                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                    except Exception:
                        pass
                else:
                    import fcntl
                    try:
                        fcntl.flock(lock_file, fcntl.LOCK_UN)
                    except Exception:
                        pass
            except Exception:
                pass

        if lock_file:
            try:
                lock_file.close()
            except Exception:
                pass


def is_scanner_active() -> bool:
    """
    Kiểm tra xem hiện tại có tiến trình scanner nào đang giữ file lock không.
    """
    with file_scanner_lock() as acquired:
        return not acquired


def dispatch_scan_movie(movie_id: str) -> None:
    """
    Gửi tác vụ quét chất lượng ảnh của 1 phim chạy nền không đồng bộ.
    Tự động kiểm tra cài đặt auto_scan_enabled trước khi thực hiện.
    """
    try:
        settings_obj = HeroBannerSettings.get_settings()
        if not settings_obj.auto_scan_enabled:
            return
    except Exception:
        pass

    def _worker(mid: str):
        try:
            close_old_connections()
            scan_single_movie_backdrop(mid)
        except Exception as e:
            logger.warning(f"Error in async dispatch_scan_movie({mid}): {e}")
        finally:
            close_old_connections()

    # Thử gọi qua Celery shared_task nếu celery được cấu hình
    try:
        from core.tasks import scan_hero_movie_task
        scan_hero_movie_task.delay(movie_id)
        return
    except Exception:
        # Fallback sang Thread chạy ngầm an toàn
        thread = threading.Thread(target=_worker, args=(movie_id,), daemon=True)
        thread.start()


def run_auto_scan_batch(batch_size: int = DEFAULT_BATCH_SIZE, force: bool = False, started_at=None) -> Dict[str, Any]:
    """
    Quét theo lô các phim chưa được kiểm định backdrop.
    - Bảo đảm chỉ 1 worker chạy tại một thời điểm (file lock an toàn).
    - Thoát ngay trong <50ms nếu không còn phim nào chờ quét.
    - Giới hạn tối đa 2 luồng đồng thời, sleep 50ms giữa các ảnh để bảo vệ CPU.
    """
    # 1. Kiểm tra cấu hình hệ thống
    try:
        hero_settings = HeroBannerSettings.get_settings()
        if not hero_settings.auto_scan_enabled and not force:
            return {
                "scanned": 0,
                "eligible": 0,
                "rejected": 0,
                "skipped": 0,
                "is_running": False,
                "message": "Hero auto scan is disabled in settings.",
            }
    except Exception:
        pass

    # 2. Acquire lock
    with file_scanner_lock() as lock_acquired:
        if not lock_acquired:
            return {
                "scanned": 0,
                "eligible": 0,
                "rejected": 0,
                "skipped": 0,
                "is_running": True,
                "message": "Một tiến trình quét khác đang chạy (Lock active).",
            }

        # 3. Fast Exit Check: Query pending movies
        qs = Movie.objects.filter(
            (Q(hero_backdrop_url__isnull=False) & ~Q(hero_backdrop_url=""))
            | (Q(backdrop_url__isnull=False) & ~Q(backdrop_url=""))
        )
        if not force:
            qs = qs.filter(backdrop_checked_at__isnull=True)
        elif started_at is not None:
            qs = qs.filter(Q(backdrop_checked_at__isnull=True) | Q(backdrop_checked_at__lt=started_at))

        movie_ids: List[str] = list(qs.order_by('-updatedAt').values_list('_id', flat=True)[:batch_size])

        if not movie_ids:
            return {
                "scanned": 0,
                "eligible": 0,
                "rejected": 0,
                "skipped": 0,
                "is_running": False,
                "message": "Không có phim nào cần quét.",
            }

        scanned = 0
        eligible = 0
        rejected = 0
        errors = 0

        def _scan_item(mid: str):
            nonlocal scanned, eligible, rejected, errors
            try:
                close_old_connections()
                result = scan_single_movie_backdrop(mid)
                scanned += 1
                if result.get('is_hero_eligible'):
                    eligible += 1
                else:
                    rejected += 1
                # Cooldown to keep CPU low
                time.sleep(INTER_IMAGE_SLEEP_SEC)
                return result
            except Exception as e:
                errors += 1
                logger.error(f"Error scanning movie {mid}: {e}")
                return {"error": str(e), "is_hero_eligible": False}
            finally:
                close_old_connections()

        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_CONCURRENT_THREADS) as executor:
            list(executor.map(_scan_item, [str(m) for m in movie_ids]))

        return {
            "scanned": scanned,
            "eligible": eligible,
            "rejected": rejected,
            "errors": errors,
            "batch_size": len(movie_ids),
            "is_running": False,
            "message": f"Đã hoàn thành quét {scanned} phim ({eligible} đạt chuẩn, {rejected} không đạt).",
        }
