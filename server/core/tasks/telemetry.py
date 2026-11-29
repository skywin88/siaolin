import logging
from datetime import timedelta
from typing import Any

from celery import shared_task

from core.cache_keys import invalidate_movie_caches

from ._shared import _facade_attr

logger = logging.getLogger('core.tasks')


def flush_views_buffer_to_db():
    """Atomic Redis-after-DB-commit view buffer flush (canonical entrypoint re-exported from telemetry_views)."""
    from core.views.telemetry_views import flush_views_buffer_to_db as _atomic_flush_views_buffer_to_db
    return _atomic_flush_views_buffer_to_db()


@shared_task(name='core.tasks.flush_redis_views_buffer_task', soft_time_limit=120, time_limit=150)
def flush_redis_views_buffer_task():
    """Định kỳ 10 phút: Gom bộ đệm lượt xem từ Redis/Cache và Bulk Update xuống Database (atomic after-commit)."""
    from core.services.telemetry_service import TelemetryEngine
    telemetry_flushed = 0
    legacy_result = None
    try:
        telemetry_flushed = TelemetryEngine.flush_buffered_views()
    except Exception as exc:
        logger.error("TelemetryEngine.flush_buffered_views failed: %s", exc, exc_info=True)

    try:
        flush_fn = _facade_attr('flush_views_buffer_to_db', flush_views_buffer_to_db)
        legacy_result = flush_fn()
    except Exception as exc:
        logger.error("Failed to flush legacy views buffer to db: %s", exc, exc_info=True)
        return {'status': 'error', 'telemetry_flushed': telemetry_flushed, 'detail': str(exc)}

    return {
        'status': 'ok',
        'telemetry_flushed': telemetry_flushed,
        'legacy_result': legacy_result,
    }


@shared_task(name='core.tasks.reset_periodic_views_task', soft_time_limit=120, time_limit=150)
def reset_periodic_views_task():
    """Tự động reset bảng xếp hạng định kỳ (Ngày/Tuần/Tháng)."""
    from django.core.management import call_command
    call_command('reset_periodic_views')
    _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(bump_catalog=True)
    return {'status': 'ok'}


@shared_task(name='core.tasks.rollup_realtime_analytics_task', soft_time_limit=180, time_limit=240)
def rollup_realtime_analytics_task(target_date_str: str = None):
    """
    Tác vụ Celery chạy định kỳ mỗi 5 phút:
    Dồn toàn bộ chỉ số từ RAM / Redis HyperLogLog / Lua Write-Back Buffer vào CSDL.
    """
    from core.services.telemetry_service import TelemetryEngine
    return TelemetryEngine.rollup_analytics_to_db(target_date_str=target_date_str)


@shared_task(name='core.tasks.archive_daily_analytics_task', soft_time_limit=240, time_limit=300)
def archive_daily_analytics_task():
    """Tác vụ Celery chốt sổ ngày hôm qua (00:05 mỗi ngày giờ VN)."""
    from core.services.telemetry_service import TelemetryEngine, get_vn_now
    yesterday = (get_vn_now() - timedelta(days=1)).strftime("%Y-%m-%d")
    res = TelemetryEngine.rollup_analytics_to_db(target_date_str=yesterday)
    return {'archived_date': yesterday, 'result': res}


@shared_task(name='core.tasks.flush_ad_metrics_task', soft_time_limit=60, time_limit=90)
def flush_ad_metrics_task():
    """Định kỳ 60s: Đẩy bộ đệm impression/click quảng cáo từ Redis/Cache xuống Database (B-C10)."""
    from core.views.ad_views import flush_ad_metrics
    return flush_ad_metrics()


@shared_task(name='core.tasks.flush_watch_progress_buffer_task', soft_time_limit=60, time_limit=90)
def flush_watch_progress_buffer_task(batch_size: int = 1000) -> dict[str, Any]:
    """
    [P0 Write-Heavy Decoupling]: Định kỳ 30s:
    Xả bộ đệm tiến độ xem phim từ Redis Hash xuống PostgreSQL theo batch.
    """
    from core.services.watch_progress_service import flush_watch_progress_buffer
    try:
        count = flush_watch_progress_buffer(batch_size=batch_size)
        return {'status': 'ok', 'flushed_count': count}
    except Exception as exc:
        logger.error("flush_watch_progress_buffer_task failed: %s", exc, exc_info=True)
        return {'status': 'error', 'detail': str(exc)}


@shared_task(name='core.tasks.flush_user_watch_time_task', soft_time_limit=120, time_limit=150)
def flush_user_watch_time_task(batch_size: int = 1000) -> dict[str, Any]:
    """
    Định kỳ 60s: Xả bộ đệm tổng thời lượng xem (`user:watch:dirty_users`),
    thời lượng thực xem từng phim và snapshot thiết bị vào PostgreSQL theo batch.
    """
    from core.services.watch_time_service import flush_user_watch_time_buffer
    try:
        res = flush_user_watch_time_buffer(batch_size=batch_size)
        return {'status': 'ok', **res}
    except Exception as exc:
        logger.error("flush_user_watch_time_task failed: %s", exc, exc_info=True)
        return {'status': 'error', 'detail': str(exc)}


