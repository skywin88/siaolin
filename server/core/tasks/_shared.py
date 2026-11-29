import logging
import sys
import uuid
from contextlib import contextmanager
from typing import Any

from django.core.cache import cache
from django.db import close_old_connections

from core.cache_keys import (
    CRAWLER_GLOBAL_LOCK_NAME,
    acquire_crawler_mutex,
    is_crawler_mutex_currently_held as _is_crawler_mutex_currently_held,
)
from core.models import Movie

logger = logging.getLogger('core.tasks')


def _facade_attr(name: str, default: Any) -> Any:
    """
    Resolve an attribute from the `core.tasks` package facade if loaded.
    Ensures `unittest.mock.patch('core.tasks.<symbol>')` transparently intercepts calls inside submodules.
    """
    facade = sys.modules.get('core.tasks')
    if facade is not None and hasattr(facade, name):
        return getattr(facade, name)
    return default


def _resolve_movie_slug(target: Any) -> str:
    """Resolve a movie UUID (if matched in DB) to its slug, otherwise return the stripped target string."""
    clean = str(target or '').strip()
    if not clean:
        return ''
    try:
        val_uuid = uuid.UUID(clean)
        resolved_slug = Movie.objects.filter(_id=val_uuid).values_list('slug', flat=True).first()
        if resolved_slug:
            return str(resolved_slug).strip()
    except (ValueError, TypeError, AttributeError):
        pass
    except Exception as exc:
        logger.debug("Unable to resolve movie slug for '%s': %s", clean, exc)
    return clean


def _is_celery_worker_active() -> bool:
    """Quickly verify that both Celery broker AND at least one Celery worker are responsive."""
    try:
        from django.conf import settings as dj_settings
        if getattr(dj_settings, 'IS_TESTING', False):
            return False
        cache_backend = str(dj_settings.CACHES.get('default', {}).get('BACKEND', ''))
        if 'locmem' in cache_backend.lower():
            return False
        import redis
        broker_url = getattr(dj_settings, 'CELERY_BROKER_URL', '')
        if not broker_url:
            return False
        r_client = redis.from_url(broker_url, socket_connect_timeout=0.3, socket_timeout=0.3)
        if not r_client.ping():
            return False
        from server.celery import app as celery_app
        ping_res = celery_app.control.ping(timeout=0.4)
        return bool(ping_res)
    except Exception:
        return False


@contextmanager
def single_flight_cache_lock(lock_key: str, lock_owner: str, timeout: int):
    """
    Acquire an owner-tagged single-flight cache lock (`cache.add`) and release it in `finally`
    only if the caller still owns the lock key.
    """
    cache_backend = _facade_attr('cache', cache)
    acquired = bool(cache_backend.add(lock_key, lock_owner, timeout=timeout))
    try:
        yield acquired
    finally:
        if acquired:
            try:
                if cache_backend.get(lock_key) == lock_owner:
                    cache_backend.delete(lock_key)
            except Exception as exc:
                logger.warning("Failed releasing lock '%s': %s", lock_key, exc)
            close_old_connections()


def acquire_crawler_mutex_facade(lock_name: str = CRAWLER_GLOBAL_LOCK_NAME, ttl: int = 600):
    """Acquire global crawler mutex via `core.tasks.acquire_crawler_mutex` facade when patched."""
    fn = _facade_attr('acquire_crawler_mutex', acquire_crawler_mutex)
    return fn(lock_name, ttl=ttl)


def is_crawler_mutex_held_facade() -> bool:
    """Check whether the global crawler mutex is currently held via facade when patched."""
    fn = _facade_attr('_is_crawler_mutex_currently_held', _is_crawler_mutex_currently_held)
    return bool(fn())
