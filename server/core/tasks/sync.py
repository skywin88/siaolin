import time
from typing import Any

from celery import shared_task


@shared_task(name='core.tasks.dispatch_sync_purge_task', bind=True, soft_time_limit=20, time_limit=30)
def dispatch_sync_purge_task(
    self,
    cache_keys: list,
    revalidate_paths: list,
    tags: list | None = None,
) -> dict[str, Any]:
    """Gửi lệnh xóa Cache & ISR Revalidate ký HMAC-SHA256 sang Edge qua Celery Worker."""
    from core.sync_signals import dispatch_sync_webhook

    tag_list = [str(t) for t in (tags or []) if t]
    payload = {
        'cache_keys': [str(k) for k in (cache_keys or []) if k],
        'revalidate_paths': [str(p) for p in (revalidate_paths or []) if p],
        'tags': tag_list,
        'tag': tag_list[0] if tag_list else 'general',
        'timestamp': time.time(),
    }
    ok = dispatch_sync_webhook(payload, enqueue_on_failure=True)
    return {'ok': ok, 'keys_count': len(payload['cache_keys'])}


@shared_task(name='core.tasks.retry_sync_outbox_task', bind=True, soft_time_limit=60, time_limit=90)
def retry_sync_outbox_task(self) -> dict[str, int]:
    """Xả hàng đợi sync outbox trong Redis/Cache khi Edge phục hồi."""
    from core.sync_signals import flush_pending_outbox
    return flush_pending_outbox()
