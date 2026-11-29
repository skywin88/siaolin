import copy
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from django.conf import settings
from django.core.cache import caches
from django.db import connection
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

logger = logging.getLogger(__name__)

_HEALTH_CACHE_LOCK = threading.Lock()
_LAST_HEALTH_RESULT: Optional[tuple[dict, int, float]] = None
_HEALTH_CACHE_TTL = 3.0  # seconds anti-DoS buffer


def _check_disk_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        test_file = path / f".probe_write_{time.time_ns()}.tmp"
        test_file.write_text("ok", encoding="utf-8")
        test_file.unlink(missing_ok=True)
        return True
    except Exception as exc:
        logger.warning("Disk writable check failed on %s: %s", path, exc)
        return False


def _check_cache_alias(alias: str) -> tuple[bool, float]:
    start = time.perf_counter()
    try:
        c = caches[alias]
        probe_key = f"_health_probe_{alias}_{time.time_ns()}"
        c.set(probe_key, "ok", timeout=5)
        val = c.get(probe_key)
        try:
            c.delete(probe_key)
        except Exception:
            pass
        latency = round((time.perf_counter() - start) * 1000, 2)
        return (val == "ok", latency)
    except Exception as exc:
        logger.warning("Cache probe failed for %s: %s", alias, exc)
        latency = round((time.perf_counter() - start) * 1000, 2)
        return (False, latency)


def _collect_health_status(request=None) -> tuple[dict, int]:
    """
    Comprehensive system health status collector.
    Reports status for Database, pending migrations, Redis Core, Redis Cache,
    and Persistent Disk partitions (data, media, logs, tmp).
    Returns a tuple of (payload_dict, http_status_code).
    Buffered with 3s TTL to prevent disk I/O and connection pool DoS.
    """
    global _LAST_HEALTH_RESULT
    now = time.time()
    force = False
    if request is not None:
        try:
            params = getattr(request, 'GET', None) or getattr(request, 'query_params', {})
            force = str(params.get('nocache', '')).lower() in ('1', 'true', 'yes')
        except Exception:
            force = False

    if not force and _LAST_HEALTH_RESULT is not None:
        payload, code, cached_at = _LAST_HEALTH_RESULT
        if now - cached_at < _HEALTH_CACHE_TTL:
            return copy.deepcopy(payload), code

    # 1. Database & Migrations
    db_ok = False
    pending_migrations: Optional[int] = None
    db_latency = 0.0
    db_start = time.perf_counter()
    try:
        connection.ensure_connection()
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1;")
            cursor.fetchone()
        db_ok = True
        db_latency = round((time.perf_counter() - db_start) * 1000, 2)

        try:
            from django.db.migrations.executor import MigrationExecutor
            executor = MigrationExecutor(connection)
            targets = executor.loader.graph.leaf_nodes()
            pending_migrations = len(executor.migration_plan(targets))
        except Exception as mig_exc:
            logger.debug("Could not inspect migration executor: %s", mig_exc)
    except Exception as exc:
        logger.error("Health check DB failure: %s", exc)
        db_latency = round((time.perf_counter() - db_start) * 1000, 2)

    # 2. Redis Core (security cache) & Redis Cache (default public cache)
    core_ok, core_latency = _check_cache_alias('security')
    cache_ok, cache_latency = _check_cache_alias('default')

    # 3. Disk Partitions Writable
    data_dir = getattr(settings, 'DATA_DIR', settings.BASE_DIR)
    media_dir = getattr(settings, 'MEDIA_ROOT', settings.BASE_DIR / 'static' / 'images')
    logs_dir = getattr(settings, 'LOGS_DIR', settings.BASE_DIR / 'logs')
    tmp_dir = getattr(settings, 'TMP_DIR', Path(settings.BASE_DIR / 'tmp'))

    disk_paths = {
        'data': _check_disk_writable(Path(data_dir)),
        'media': _check_disk_writable(Path(media_dir)),
        'logs': _check_disk_writable(Path(logs_dir)),
        'tmp': _check_disk_writable(Path(tmp_dir)),
    }
    all_disks_ok = all(disk_paths.values())

    # Overall Status Calculation
    if not db_ok:
        overall_status = "down"
        http_code = status.HTTP_503_SERVICE_UNAVAILABLE
    elif not core_ok or not cache_ok or not all_disks_ok or (pending_migrations and pending_migrations > 0):
        overall_status = "degraded"
        http_code = status.HTTP_200_OK
    else:
        overall_status = "ok"
        http_code = status.HTTP_200_OK

    payload = {
        "status": overall_status,
        "database": {
            "ok": db_ok,
            "pending_migrations": pending_migrations,
            "latency_ms": db_latency,
        },
        "redis_core": {
            "ok": core_ok,
            "latency_ms": core_latency,
        },
        "redis_cache": {
            "ok": cache_ok,
            "latency_ms": cache_latency,
        },
        "disk_writable": {
            "ok": all_disks_ok,
            "paths": disk_paths,
        },
        "time": datetime.now(timezone.utc).isoformat(),
    }
    with _HEALTH_CACHE_LOCK:
        _LAST_HEALTH_RESULT = (copy.deepcopy(payload), http_code, now)
    return payload, http_code


@api_view(['GET'])
@permission_classes([AllowAny])
def health_view(request):
    """
    Comprehensive system health-check endpoint.
    Reports status for Database, pending migrations, Redis Core, Redis Cache,
    and Persistent Disk partitions (data, media, logs, tmp).
    Never blocks on auth or rate limits.
    Returns HTTP 200 with 'degraded' if non-critical components fail,
    and returns HTTP 503 only when Database is completely unreachable (or ?strict=1 when status != 'ok').
    """
    payload, http_code = _collect_health_status(request)
    strict_mode = str(request.query_params.get('strict', '') or '').strip().lower() in ('1', 'true', 'yes')
    if strict_mode and payload.get('status') != 'ok':
        return Response(payload, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response(payload, status=http_code)


@api_view(['GET'])
@permission_classes([AllowAny])
def healthz_view(request):
    """
    Backwards-compatible legacy probe.
    Directly calls _collect_health_status without double-wrapping health_view.
    Returns HTTP 200 or HTTP 503 (with ?strict=1 returning 503 whenever status != 'ok').
    """
    payload, http_code = _collect_health_status(request)
    strict_mode = str(request.query_params.get('strict', '') or '').strip().lower() in ('1', 'true', 'yes')
    if strict_mode and payload.get('status') != 'ok':
        return Response(payload, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    if http_code == status.HTTP_200_OK:
        return Response(payload, status=status.HTTP_200_OK)
    return Response(payload, status=status.HTTP_503_SERVICE_UNAVAILABLE)
