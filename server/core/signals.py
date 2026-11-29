import logging
import threading
from contextlib import contextmanager

from django.db.models.signals import pre_save, post_save, post_delete
from django.dispatch import receiver
from django.contrib.auth.models import User

logger = logging.getLogger(__name__)

_BULK_SYNC_LOCAL = threading.local()


def is_backdrop_scan_suppressed() -> bool:
    return bool(getattr(_BULK_SYNC_LOCAL, 'suppress_backdrop_depth', 0) > 0)


@contextmanager
def suppress_backdrop_scan_trigger():
    """
    Suppress per-movie `movie_backdrop_quality_trigger` dispatches during bulk crawler
    sync runs (`[B-M9]`) so syncing hundreds of movies does not flood Celery/HTTP workers.
    """
    prev = getattr(_BULK_SYNC_LOCAL, 'suppress_backdrop_depth', 0)
    _BULK_SYNC_LOCAL.suppress_backdrop_depth = prev + 1
    try:
        yield
    finally:
        _BULK_SYNC_LOCAL.suppress_backdrop_depth = max(0, getattr(_BULK_SYNC_LOCAL, 'suppress_backdrop_depth', 1) - 1)


def updateUser(sender, instance, **kwargs):
    user = instance
    if not user.username and user.email != '':
        user.username = user.email


pre_save.connect(updateUser, sender=User)


@receiver(post_save, sender=User)
def create_user_profile_signal(sender, instance, created, **kwargs):
    """Đảm bảo mọi User tạo mới đều có UserProfile và mã định danh duy nhất (account_code)."""
    from core.models import UserProfile
    from core.services.account_code import ensure_valid_random_account_code

    prof, is_new = UserProfile.objects.get_or_create(
        user=instance,
        defaults={
            'role': 'superadmin' if instance.is_superuser else ('editor' if instance.is_staff else 'user'),
            'tier': 'vip' if (instance.is_superuser or instance.is_staff) else 'free',
        }
    )
    ensure_valid_random_account_code(prof)


@receiver(post_save, sender='core.Movie')
def movie_backdrop_quality_trigger(sender, instance, created, **kwargs):
    """
    Hook tự động kích hoạt tính toán chất lượng backdrop khi phim mới được tạo hoặc backdrop_url thay đổi.
    Bỏ qua trong quá trình cào hàng loạt (bulk crawler sync) để tránh bão tác vụ nền `[B-M9]`.
    """
    if is_backdrop_scan_suppressed() or getattr(instance, '_skip_backdrop_scan', False):
        return
    if kwargs.get('raw'):
        return

    backdrop_url = (instance.backdrop_url or '').strip()
    checked_url = (instance.backdrop_checked_url or '').strip()

    # Nếu có backdrop_url và URL khác với URL đã kiểm định trước đó (hoặc chưa kiểm định)
    if backdrop_url and (backdrop_url != checked_url or instance.backdrop_checked_at is None):
        from django.db import transaction
        from core.services.hero_scanner import dispatch_scan_movie
        movie_id = str(instance._id)
        transaction.on_commit(lambda: dispatch_scan_movie(movie_id))


def _cleanup_r2_urls(urls):
    """Delete unique non-empty R2 hero video URLs safely without raising on failure."""
    if not urls:
        return
    from core.services import r2_storage

    seen = set()
    for raw_url in urls:
        url = raw_url.strip() if isinstance(raw_url, str) else ''
        if not url or url in seen:
            continue
        seen.add(url)
        try:
            r2_storage.delete_file(url)
        except Exception as exc:
            logger.warning("Failed to cleanup R2 hero video '%s': %s", url, exc)


@receiver(pre_save, sender='core.HeroBannerItem')
def capture_hero_banner_old_r2_urls(sender, instance, raw=False, update_fields=None, **kwargs):
    """
    Capture stale R2 hero video URLs before saving when hero_video_source_url
    or video URLs change or are cleared.
    """
    if raw or instance._state.adding or not instance.pk:
        return

    old = (
        sender.objects.filter(pk=instance.pk)
        .only('hero_video_source_url', 'hero_video_desktop_url', 'hero_video_mobile_url')
        .first()
    )
    if old is None:
        return

    uf_set = set(update_fields) if update_fields is not None else None
    check_source = uf_set is None or 'hero_video_source_url' in uf_set
    check_video = uf_set is None or bool({'hero_video_desktop_url', 'hero_video_mobile_url'} & uf_set)

    source_changed = check_source and ((old.hero_video_source_url or '').strip() != (instance.hero_video_source_url or '').strip())

    old_urls = {
        u.strip()
        for u in (old.hero_video_desktop_url, old.hero_video_mobile_url)
        if isinstance(u, str) and u.strip()
    }
    new_urls = {
        u.strip()
        for u in (instance.hero_video_desktop_url, instance.hero_video_mobile_url)
        if isinstance(u, str) and u.strip()
    }

    stale_urls: list[str] = []
    if source_changed or check_video:
        stale_urls = [u for u in old_urls if u not in new_urls]

    instance._pending_r2_cleanup_urls = stale_urls


@receiver(post_save, sender='core.HeroBannerItem')
def cleanup_hero_banner_r2_on_save(sender, instance, created, raw=False, **kwargs):
    """Delete stale R2 hero video files captured in pre_save ONLY after DB commit succeeds."""
    urls = getattr(instance, '_pending_r2_cleanup_urls', None)
    if hasattr(instance, '_pending_r2_cleanup_urls'):
        delattr(instance, '_pending_r2_cleanup_urls')
    if raw or created or not urls:
        return
    from django.db import transaction
    targets = list(urls)
    transaction.on_commit(lambda pending=targets: _cleanup_r2_urls(pending))


@receiver(post_delete, sender='core.HeroBannerItem')
def cleanup_hero_banner_r2_on_delete(sender, instance, **kwargs):
    """Delete R2 hero video files ONLY after DB delete commits (deduplicated)."""
    urls = list({
        raw_url.strip()
        for raw_url in (instance.hero_video_desktop_url, instance.hero_video_mobile_url)
        if isinstance(raw_url, str) and raw_url.strip()
    })
    if not urls:
        return
    from django.db import transaction
    transaction.on_commit(lambda pending=urls: _cleanup_r2_urls(pending))


