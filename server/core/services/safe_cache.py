"""
Safe Cache Utilities for MeoPhim.
Provides fail-open primitives for cache/rate-limiting operations so that
Redis downtime, connection timeouts, or IGNORE_EXCEPTIONS returning None
never crash application requests with 500 TypeError.
"""

import logging
import time

logger = logging.getLogger(__name__)

_LAST_WARN_TIME = 0.0
_WARN_INTERVAL_SEC = 30.0


def _log_cache_warning(action: str, key: str, exc_or_val=None):
    """Throttle warning logs to at most once per 30 seconds to prevent log flooding."""
    global _LAST_WARN_TIME
    now = time.time()
    if now - _LAST_WARN_TIME >= _WARN_INTERVAL_SEC:
        _LAST_WARN_TIME = now
        logger.warning(
            "Cache backend unavailable or returned None during '%s' for key '%s' (%s). Failing open.",
            action,
            key,
            exc_or_val,
        )


def safe_incr_window(cache_client, key: str, timeout: int = 60) -> int:
    """
    Atomic window counter for rate limiters.
    Fail-open contract:
    - If cache is healthy: returns current count (int >= 1).
    - If cache fails, times out, or returns None (IGNORE_EXCEPTIONS=True):
      returns 1 (never raises, never returns None), allowing legitimate traffic.
    """
    if cache_client is None:
        return 1

    try:
        if not cache_client.add(key, 1, timeout=timeout):
            try:
                val = cache_client.incr(key)
                if isinstance(val, int):
                    return val
                # When django-redis IGNORE_EXCEPTIONS=True catches Redis connection failure, incr() returns None
                _log_cache_warning("incr", key, val)
                return 1
            except ValueError:
                # Key expired right between add and incr, or non-int value
                try:
                    cache_client.set(key, 1, timeout=timeout)
                except Exception:
                    pass
                return 1
            except Exception as exc:
                _log_cache_warning("incr", key, exc)
                return 1
        return 1
    except Exception as exc:
        _log_cache_warning("add", key, exc)
        return 1


def safe_incr(cache_client, key: str, delta: int = 1, timeout: int = 60) -> int:
    """
    Safely increment key by delta. Always returns an integer (never None).
    """
    if cache_client is None:
        return delta

    try:
        if cache_client.add(key, delta, timeout=timeout):
            return delta
        val = cache_client.incr(key, delta)
        if isinstance(val, int):
            return val
        _log_cache_warning("incr", key, val)
        return delta
    except Exception as exc:
        _log_cache_warning("safe_incr", key, exc)
        return delta


def safe_get(cache_client, key: str, default=None):
    """Safely get from cache without raising on connection error."""
    if cache_client is None:
        return default
    try:
        val = cache_client.get(key)
        return default if val is None else val
    except Exception as exc:
        _log_cache_warning("get", key, exc)
        return default


def safe_set(cache_client, key: str, value, timeout: int = 60) -> bool:
    """Safely set a key without raising."""
    if cache_client is None:
        return False
    try:
        cache_client.set(key, value, timeout=timeout)
        return True
    except Exception as exc:
        _log_cache_warning("set", key, exc)
        return False


def safe_delete(cache_client, key: str) -> bool:
    """Safely delete a key without raising."""
    if cache_client is None:
        return False
    try:
        cache_client.delete(key)
        return True
    except Exception as exc:
        _log_cache_warning("delete", key, exc)
        return False


def safe_add_dedup(*args, **kwargs) -> bool:
    """
    Safely perform deduplication check via cache.add().
    Fail-open contract:
    - If key does not exist: adds key and returns True (operation allowed/acquired).
    - If key already exists: returns False (duplicate detected, operation rejected).
    - If cache/Redis is unavailable, times out, or raises exception: returns True
      and logs warning (fail-open so legitimate requests are never blocked by Redis downtime).

    Supports signatures:
      safe_add_dedup(key, value=1, timeout=60, cache_client=None)
      safe_add_dedup(cache_client, key, value=1, timeout=60)
    """
    cache_client = kwargs.get('cache_client')
    key = kwargs.get('key')
    value = kwargs.get('value', 1)
    timeout = kwargs.get('timeout', 60)

    if args:
        if hasattr(args[0], 'add') and not isinstance(args[0], str):
            cache_client = args[0]
            if len(args) > 1:
                key = args[1]
            if len(args) > 2:
                value = args[2]
            if len(args) > 3:
                timeout = args[3]
        else:
            key = args[0]
            if len(args) > 1:
                value = args[1]
            if len(args) > 2:
                timeout = args[2]

    if cache_client is None:
        try:
            from django.core.cache import cache as default_cache
            cache_client = default_cache
        except Exception as exc:
            _log_cache_warning("add_dedup_import", str(key), exc)
            return True

    try:
        res = cache_client.add(key, value, timeout=timeout)
        if res is None:
            # When django-redis IGNORE_EXCEPTIONS=True catches connection failure, add() returns None
            _log_cache_warning("add_dedup", str(key), "returned None")
            return True
        return bool(res)
    except Exception as exc:
        _log_cache_warning("add_dedup", str(key), exc)
        return True

