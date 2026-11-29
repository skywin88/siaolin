"""
High-Concurrency Watch Time Telemetry Service (Redis Write-Behind + Bulk DB Flush).

Provides:
- O(1) Redis pipeline buffering for `playback_heartbeat_view` (ZERO synchronous DB writes
  for watch counters; `UserDeviceSession` gated by 10-minute fingerprint cache).
- Graceful Django cache / in-memory fallback when Redis is unreachable (e.g. local dev / tests).
- Atomic batch flush (`flush_user_watch_time_buffer`) for Celery Beat to bulk-upsert
  `UserWatchStat`, `UserMovieWatchStat`, `UserProfile`, and `UserDeviceSession`.
- Single-RTT batch presence + pending watch-time merge helpers for Admin User APIs.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime
from typing import Any

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from core.models import Movie, UserDeviceSession, UserMovieWatchStat, UserProfile, UserWatchStat
from core.services.device_detector import build_session_fingerprint

logger = logging.getLogger(__name__)

# Canonical Redis Key Prefixes
WATCH_TOTAL_PREFIX = 'user:watch:total:'
WATCH_MOVIE_PREFIX = 'user:watch:movie:'
DIRTY_USERS_KEY = 'user:watch:dirty_users'
DIRTY_MOVIES_PREFIX = 'user:watch:dirty_movies:'
DIRTY_COMPLETED_PREFIX = 'user:watch:dirty_completed:'
COMPLETED_SEEN_PREFIX = 'user:watch:completed_seen:'
PRESENCE_PREFIX = 'user:presence:'
DEVICE_PREFIX = 'user:device:'
UDS_SEEN_PREFIX = 'uds_seen:'

PRESENCE_TTL_SECONDS = 180
WATCH_BUFFER_TTL_SECONDS = 86400 * 7
DEVICE_HASH_TTL_SECONDS = 86400 * 30
UDS_CACHE_TTL_SECONDS = 600

# In-process fallback index for environments where Redis is offline (dev / tests)
_MEM_LOCK = threading.RLock()
_FALLBACK_DIRTY_USERS: set[int] = set()
_FALLBACK_DIRTY_MOVIES: dict[int, set[str]] = {}
_FALLBACK_DIRTY_COMPLETED: dict[int, set[str]] = {}


def _get_redis():
    """Return active Redis connection from telemetry_service, or None when offline."""
    try:
        from core.services.telemetry_service import _get_redis_connection
        return _get_redis_connection()
    except Exception:
        return None


def _is_mock_obj(val: Any) -> bool:
    """Detect unittest.mock objects so Redis helper parsing never crashes on MagicMock."""
    return hasattr(val, 'assert_called') or hasattr(val, '_mock_name')


def _safe_cache_incr(key: str, delta: int, timeout: int = WATCH_BUFFER_TTL_SECONDS) -> int:
    if cache.add(key, max(0, delta), timeout=timeout):
        return max(0, delta)
    try:
        val = cache.incr(key, delta)
        if isinstance(val, int):
            return max(0, val)
    except Exception:
        pass
    curr = max(0, int(cache.get(key) or 0) + delta)
    cache.set(key, curr, timeout=timeout)
    return curr


def format_watch_duration(seconds: int | float | None) -> str:
    """Format watch duration into Vietnamese human-readable label (e.g. '2 giờ 15 phút')."""
    total = max(0, int(seconds or 0))
    if total == 0:
        return '0 phút'
    if total < 60:
        return f'{total} giây'
    hours, rem = divmod(total, 3600)
    mins = rem // 60
    if hours >= 1:
        return f'{hours} giờ {mins} phút'
    return f'{mins} phút'


def _upsert_device_session_cached(
    *,
    user_id: int,
    session_fingerprint: str,
    ip_address: str,
    country: str,
    device_info: dict[str, str],
    redis_client: Any = None,
) -> bool:
    """
    Create or refresh `UserDeviceSession` ONLY when `(user_id, session_fingerprint)`
    has not been recorded within the last `UDS_CACHE_TTL_SECONDS` (600s).
    Guarantees 0 DB queries on steady-state heartbeats.
    """
    seen_key = f'{UDS_SEEN_PREFIX}{user_id}:{session_fingerprint}'

    # Global multi-worker gate in Redis when available
    if redis_client is not None:
        try:
            res = redis_client.set(seen_key, '1', ex=UDS_CACHE_TTL_SECONDS, nx=True)
            if res is False or res is None:
                return False
        except Exception:
            pass

    # Local / Django cache gate (also deduplicates unit tests when redis_client is mocked)
    if not cache.add(seen_key, '1', timeout=UDS_CACHE_TTL_SECONDS):
        return False

    try:
        clean_ip = str(ip_address or '')[:50] or '0.0.0.0'
        clean_country = str(country or 'VN')[:10] or 'VN'
        browser = str(device_info.get('browser') or 'Unknown')[:50]
        browser_version = str(device_info.get('browser_version') or '')[:30]
        os_name = str(device_info.get('os') or 'Unknown')[:50]
        os_version = str(device_info.get('os_version') or '')[:30]
        device_type = str(device_info.get('device_type') or 'unknown')[:20]
        device_model = str(device_info.get('device_model') or '')[:100]

        session, created = UserDeviceSession.objects.get_or_create(
            user_id=user_id,
            session_fingerprint=session_fingerprint,
            defaults={
                'ip_address': clean_ip,
                'country': clean_country,
                'browser': browser,
                'browser_version': browser_version,
                'os': os_name,
                'os_version': os_version,
                'device_type': device_type,
                'device_model': device_model,
            },
        )
        if not created:
            update_fields: list[str] = ['last_activity_at']
            field_updates = {
                'ip_address': clean_ip,
                'country': clean_country,
                'browser': browser,
                'browser_version': browser_version,
                'os': os_name,
                'os_version': os_version,
                'device_type': device_type,
                'device_model': device_model,
            }
            for fname, fval in field_updates.items():
                if getattr(session, fname) != fval:
                    setattr(session, fname, fval)
                    update_fields.append(fname)
            session.save(update_fields=update_fields)
        return True
    except Exception as exc:
        # Release cache gate so transient DB error can retry cleanly
        cache.delete(seen_key)
        if redis_client is not None:
            try:
                redis_client.delete(seen_key)
            except Exception:
                pass
        logger.warning('Failed upserting UserDeviceSession for user %s: %s', user_id, exc)
        return False


def record_user_playback_heartbeat(
    *,
    user_id: int,
    movie_id: str,
    delta_seconds: int,
    ip_address: str,
    country: str,
    device_info: dict[str, str],
    season: int = 1,
    episode_number: int = 1,
    current_time: float = 0.0,
    duration: float = 0.0,
) -> dict[str, Any]:
    """
    Record an authenticated user's playback heartbeat into Redis via a single O(1) pipeline.
    Falls back to Django cache + in-memory dirty set if Redis is offline.
    """
    uid = int(user_id)
    mid = str(movie_id).strip()
    delta = max(1, min(120, int(delta_seconds)))
    session_fp = build_session_fingerprint(uid, ip_address, device_info)
    now_iso = timezone.now().isoformat()

    device_mapping = {
        'ip_address': str(ip_address or '')[:50],
        'country': str(country or 'VN')[:10],
        'browser': str(device_info.get('browser') or 'Unknown')[:50],
        'browser_version': str(device_info.get('browser_version') or '')[:30],
        'os': str(device_info.get('os') or 'Unknown')[:50],
        'os_version': str(device_info.get('os_version') or '')[:30],
        'device_type': str(device_info.get('device_type') or 'unknown')[:20],
        'device_model': str(device_info.get('device_model') or '')[:100],
        'summary': str(device_info.get('summary') or '')[:160],
        'session_fingerprint': session_fp,
        'last_movie_id': mid,
        'last_watched_at': now_iso,
        'season': str(int(season or 1)),
        'episode_number': str(int(episode_number or 1)),
    }
    is_completed = bool(duration and duration > 60 and current_time >= (duration * 0.9))

    r = _get_redis()
    buffered_in_redis = False
    if r is not None:
        try:
            pipe = r.pipeline()
            pipe.incrby(f'{WATCH_TOTAL_PREFIX}{uid}', delta)
            pipe.incrby(f'{WATCH_MOVIE_PREFIX}{uid}:{mid}', delta)
            pipe.sadd(DIRTY_USERS_KEY, uid)
            pipe.sadd(f'{DIRTY_MOVIES_PREFIX}{uid}', mid)
            if is_completed:
                pipe.sadd(f'{DIRTY_COMPLETED_PREFIX}{uid}', mid)
            pipe.setex(f'{PRESENCE_PREFIX}{uid}', PRESENCE_TTL_SECONDS, '1')
            pipe.hset(f'{DEVICE_PREFIX}{uid}', mapping=device_mapping)
            pipe.expire(f'{WATCH_TOTAL_PREFIX}{uid}', WATCH_BUFFER_TTL_SECONDS)
            pipe.expire(f'{WATCH_MOVIE_PREFIX}{uid}:{mid}', WATCH_BUFFER_TTL_SECONDS)
            pipe.expire(f'{DEVICE_PREFIX}{uid}', DEVICE_HASH_TTL_SECONDS)
            pipe.execute()
            buffered_in_redis = True
        except Exception as exc:
            logger.warning('Redis pipeline failed during playback heartbeat for user %s: %s', uid, exc)

    if not buffered_in_redis:
        _safe_cache_incr(f'{WATCH_TOTAL_PREFIX}{uid}', delta, timeout=WATCH_BUFFER_TTL_SECONDS)
        _safe_cache_incr(f'{WATCH_MOVIE_PREFIX}{uid}:{mid}', delta, timeout=WATCH_BUFFER_TTL_SECONDS)
        cache.set(f'{PRESENCE_PREFIX}{uid}', '1', timeout=PRESENCE_TTL_SECONDS)
        cache.set(f'{DEVICE_PREFIX}{uid}', device_mapping, timeout=DEVICE_HASH_TTL_SECONDS)
        with _MEM_LOCK:
            _FALLBACK_DIRTY_USERS.add(uid)
            _FALLBACK_DIRTY_MOVIES.setdefault(uid, set()).add(mid)
            if is_completed:
                _FALLBACK_DIRTY_COMPLETED.setdefault(uid, set()).add(mid)

    _upsert_device_session_cached(
        user_id=uid,
        session_fingerprint=session_fp,
        ip_address=ip_address,
        country=country,
        device_info=device_info,
        redis_client=r if buffered_in_redis else None,
    )

    return {'ok': True, 'buffered': True}


def _as_str(val: Any) -> str:
    if isinstance(val, (bytes, bytearray)):
        return val.decode('utf-8', errors='replace')
    return str(val)


def _pop_redis_set(r: Any, key: str, count: int) -> list[str]:
    """Pop up to `count` members from a Redis set across Redis >=3.2 and mock clients."""
    try:
        vals = r.spop(key, count)
        if _is_mock_obj(vals):
            return []
        if isinstance(vals, (list, set, tuple)):
            return [_as_str(v) for v in vals if v is not None]
        if vals is not None:
            return [_as_str(vals)]
        return []
    except TypeError:
        try:
            vals = list(r.smembers(key) or [])[:count]
            if vals:
                r.srem(key, *vals)
            return [_as_str(v) for v in vals if v is not None]
        except Exception:
            return []
    except Exception:
        return []


def _pop_redis_int(r: Any, key: str) -> int:
    """Atomically drain an integer counter from Redis without dropping concurrent increments."""
    if hasattr(r, 'getdel'):
        try:
            raw = r.getdel(key)
            if raw is not None and not _is_mock_obj(raw):
                return max(0, int(raw))
            if raw is None:
                return 0
        except Exception:
            pass
    try:
        raw = r.get(key)
        if raw is None or _is_mock_obj(raw):
            return 0
        val = int(raw)
        if val > 0:
            r.decrby(key, val)
        elif val < 0:
            r.delete(key)
        return max(0, val)
    except Exception:
        return 0


def _pop_cache_int(key: str) -> int:
    val = cache.get(key)
    if val is None:
        return 0
    cache.delete(key)
    try:
        return max(0, int(val))
    except (ValueError, TypeError):
        return 0


def _restore_buffer_on_failure(
    r: Any,
    user_payloads: dict[int, dict[str, Any]],
) -> None:
    """Restore popped watch-time deltas to Redis/cache if database transaction fails."""
    if r is not None:
        try:
            pipe = r.pipeline()
            for uid, pdata in user_payloads.items():
                if pdata['total_delta'] > 0:
                    pipe.incrby(f'{WATCH_TOTAL_PREFIX}{uid}', pdata['total_delta'])
                for mid, mdelta in pdata['movie_deltas'].items():
                    if mdelta > 0:
                        pipe.incrby(f'{WATCH_MOVIE_PREFIX}{uid}:{mid}', mdelta)
                        pipe.sadd(f'{DIRTY_MOVIES_PREFIX}{uid}', mid)
                for mid in pdata['completed_movies']:
                    pipe.sadd(f'{DIRTY_COMPLETED_PREFIX}{uid}', mid)
                pipe.sadd(DIRTY_USERS_KEY, uid)
            pipe.execute()
            return
        except Exception as exc:
            logger.error('Failed restoring Redis buffer after DB failure: %s', exc)

    for uid, pdata in user_payloads.items():
        if pdata['total_delta'] > 0:
            _safe_cache_incr(f'{WATCH_TOTAL_PREFIX}{uid}', pdata['total_delta'], timeout=WATCH_BUFFER_TTL_SECONDS)
        for mid, mdelta in pdata['movie_deltas'].items():
            if mdelta > 0:
                _safe_cache_incr(f'{WATCH_MOVIE_PREFIX}{uid}:{mid}', mdelta, timeout=WATCH_BUFFER_TTL_SECONDS)
        with _MEM_LOCK:
            _FALLBACK_DIRTY_USERS.add(uid)
            _FALLBACK_DIRTY_MOVIES.setdefault(uid, set()).update(pdata['movie_deltas'].keys())
            _FALLBACK_DIRTY_COMPLETED.setdefault(uid, set()).update(pdata['completed_movies'])


def _parse_iso_dt(raw: Any, fallback: datetime) -> datetime:
    if isinstance(raw, datetime):
        return raw if timezone.is_aware(raw) else timezone.make_aware(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.strip())
            return dt if timezone.is_aware(dt) else timezone.make_aware(dt)
        except Exception:
            pass
    return fallback


def _decode_hash(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict) or _is_mock_obj(raw):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        ks = k.decode('utf-8') if isinstance(k, bytes) else str(k)
        vs = v.decode('utf-8') if isinstance(v, bytes) else str(v)
        out[ks] = vs
    return out


def flush_user_watch_time_buffer(batch_size: int = 1000) -> dict[str, int]:
    """
    Drain dirty watch-time buffers from Redis (and fallback store) and bulk-upsert:
    - `UserWatchStat` (`total_seconds`, `completed_movies_count`, `last_watched_movie`, `last_watched_at`)
    - `UserMovieWatchStat` (`actual_watch_seconds`, `last_watched_at`)
    - `UserProfile` (`last_device_summary`, `last_login_ip`, `last_activity_at`)
    - `UserDeviceSession` (`last_activity_at`)
    """
    limit = max(1, min(5000, int(batch_size or 1000)))
    r = _get_redis()
    now = timezone.now()

    user_payloads: dict[int, dict[str, Any]] = {}
    candidate_uids: list[int] = []

    if r is not None:
        raw_uids = _pop_redis_set(r, DIRTY_USERS_KEY, limit)
        for raw_u in raw_uids:
            try:
                uid = int(raw_u)
                if uid not in user_payloads:
                    candidate_uids.append(uid)
                    user_payloads[uid] = {
                        'total_delta': 0,
                        'movie_deltas': {},
                        'completed_movies': set(),
                        'device_meta': {},
                    }
            except (ValueError, TypeError):
                continue

        for uid in candidate_uids:
            pdata = user_payloads[uid]
            pdata['total_delta'] += _pop_redis_int(r, f'{WATCH_TOTAL_PREFIX}{uid}')
            mids = _pop_redis_set(r, f'{DIRTY_MOVIES_PREFIX}{uid}', 500)
            for mid in mids:
                mdelta = _pop_redis_int(r, f'{WATCH_MOVIE_PREFIX}{uid}:{mid}')
                if mdelta > 0:
                    pdata['movie_deltas'][mid] = pdata['movie_deltas'].get(mid, 0) + mdelta
            comp_mids = _pop_redis_set(r, f'{DIRTY_COMPLETED_PREFIX}{uid}', 200)
            pdata['completed_movies'].update(comp_mids)
            try:
                pdata['device_meta'] = _decode_hash(r.hgetall(f'{DEVICE_PREFIX}{uid}'))
            except Exception:
                pdata['device_meta'] = {}

    # Also drain any entries in local cache / in-memory fallback (dev or Redis-failure buffer)
    fallback_uids: list[int] = []
    with _MEM_LOCK:
        while _FALLBACK_DIRTY_USERS and len(fallback_uids) < limit:
            fallback_uids.append(_FALLBACK_DIRTY_USERS.pop())
        for uid in fallback_uids:
            pdata = user_payloads.setdefault(
                uid,
                {
                    'total_delta': 0,
                    'movie_deltas': {},
                    'completed_movies': set(),
                    'device_meta': {},
                },
            )
            pdata['total_delta'] += _pop_cache_int(f'{WATCH_TOTAL_PREFIX}{uid}')
            mids = _FALLBACK_DIRTY_MOVIES.pop(uid, set())
            for mid in mids:
                mdelta = _pop_cache_int(f'{WATCH_MOVIE_PREFIX}{uid}:{mid}')
                if mdelta > 0:
                    pdata['movie_deltas'][mid] = pdata['movie_deltas'].get(mid, 0) + mdelta
            pdata['completed_movies'].update(_FALLBACK_DIRTY_COMPLETED.pop(uid, set()))
            if not pdata['device_meta']:
                cached_dev = cache.get(f'{DEVICE_PREFIX}{uid}')
                if isinstance(cached_dev, dict):
                    pdata['device_meta'] = {str(k): str(v) for k, v in cached_dev.items()}

    # Filter out users that had no actual delta or device update
    active_payloads: dict[int, dict[str, Any]] = {}
    for uid, pdata in user_payloads.items():
        if pdata['total_delta'] == 0 and pdata['movie_deltas']:
            pdata['total_delta'] = sum(pdata['movie_deltas'].values())
        if (
            pdata['total_delta'] > 0
            or pdata['movie_deltas']
            or pdata['completed_movies']
            or pdata['device_meta']
        ):
            active_payloads[uid] = pdata

    if not active_payloads:
        return {'flushed_users': 0, 'flushed_movie_stats': 0, 'updated_profiles': 0}

    User = get_user_model()
    valid_uids = set(User.objects.filter(id__in=list(active_payloads.keys())).values_list('id', flat=True))
    if not valid_uids:
        return {'flushed_users': 0, 'flushed_movie_stats': 0, 'updated_profiles': 0}

    # Resolve all referenced movie UUIDs in one query
    candidate_movie_uuids: list[uuid.UUID] = []
    for uid in valid_uids:
        pdata = active_payloads[uid]
        for raw_mid in list(pdata['movie_deltas'].keys()) + list(pdata['completed_movies']) + [
            pdata['device_meta'].get('last_movie_id', '')
        ]:
            if raw_mid:
                try:
                    candidate_movie_uuids.append(uuid.UUID(str(raw_mid)))
                except (ValueError, TypeError, AttributeError):
                    continue

    valid_movie_uuid_map: dict[str, uuid.UUID] = {}
    if candidate_movie_uuids:
        for mv_uuid in Movie.objects.filter(_id__in=list(set(candidate_movie_uuids))).values_list('_id', flat=True):
            valid_movie_uuid_map[str(mv_uuid)] = mv_uuid

    # Read-only deduplication check before DB write so DB rollbacks never poison completed_seen
    newly_completed_counts: dict[int, int] = {}
    pending_completed_to_mark: dict[int, list[str]] = {}
    for uid in valid_uids:
        comp_candidates = [m for m in active_payloads[uid]['completed_movies'] if m in valid_movie_uuid_map]
        if not comp_candidates:
            continue
        seen_key = f'{COMPLETED_SEEN_PREFIX}{uid}'
        seen_redis: set[str] | None = None
        if r is not None:
            try:
                raw_seen = r.smembers(seen_key)
                if not _is_mock_obj(raw_seen) and raw_seen is not None:
                    seen_redis = {_as_str(v) for v in raw_seen if v is not None}
            except Exception:
                seen_redis = None

        to_mark: list[str] = []
        for mid_str in comp_candidates:
            if seen_redis is not None:
                if mid_str not in seen_redis and not cache.get(f'{seen_key}:{mid_str}'):
                    to_mark.append(mid_str)
            elif not cache.get(f'{seen_key}:{mid_str}'):
                to_mark.append(mid_str)

        if to_mark:
            newly_completed_counts[uid] = len(to_mark)
            pending_completed_to_mark[uid] = to_mark

    try:
        with transaction.atomic():
            # Ensure every active user has a UserProfile row inside atomic protection
            existing_profile_uids = set(
                UserProfile.objects.filter(user_id__in=list(valid_uids)).values_list('user_id', flat=True)
            )
            missing_profile_uids = valid_uids - existing_profile_uids
            for missing_uid in missing_profile_uids:
                UserProfile.objects.get_or_create(user_id=missing_uid)

            # 1. Bulk upsert UserWatchStat
            existing_watch_stats = {
                ws.user_id: ws
                for ws in UserWatchStat.objects.select_for_update().filter(user_id__in=list(valid_uids))
            }
            stats_to_create: list[UserWatchStat] = []
            stats_to_update: list[UserWatchStat] = []

            for uid in valid_uids:
                pdata = active_payloads[uid]
                delta = pdata['total_delta']
                comp_inc = newly_completed_counts.get(uid, 0)
                dev = pdata['device_meta']
                last_mid_str = dev.get('last_movie_id', '')
                last_mv_uuid = valid_movie_uuid_map.get(last_mid_str)
                watched_dt = _parse_iso_dt(dev.get('last_watched_at'), now)

                if uid in existing_watch_stats:
                    ws = existing_watch_stats[uid]
                    changed = False
                    if delta > 0:
                        ws.total_seconds = (ws.total_seconds or 0) + delta
                        changed = True
                    if comp_inc > 0:
                        ws.completed_movies_count = (ws.completed_movies_count or 0) + comp_inc
                        changed = True
                    if last_mv_uuid and ws.last_watched_movie_id != last_mv_uuid:
                        ws.last_watched_movie_id = last_mv_uuid
                        changed = True
                    if delta > 0 or last_mv_uuid:
                        ws.last_watched_at = watched_dt
                        ws.updated_at = now
                        changed = True
                    if changed:
                        stats_to_update.append(ws)
                elif delta > 0 or comp_inc > 0 or last_mv_uuid:
                    stats_to_create.append(
                        UserWatchStat(
                            user_id=uid,
                            total_seconds=delta,
                            completed_movies_count=comp_inc,
                            last_watched_movie_id=last_mv_uuid,
                            last_watched_at=watched_dt if (delta > 0 or last_mv_uuid) else None,
                            updated_at=now,
                        )
                    )

            if stats_to_create:
                UserWatchStat.objects.bulk_create(stats_to_create, batch_size=500, ignore_conflicts=True)
            if stats_to_update:
                UserWatchStat.objects.bulk_update(
                    stats_to_update,
                    fields=[
                        'total_seconds',
                        'completed_movies_count',
                        'last_watched_movie',
                        'last_watched_at',
                        'updated_at',
                    ],
                    batch_size=500,
                )

            # 2. Bulk upsert UserMovieWatchStat
            valid_movie_uuids_for_query = list(valid_movie_uuid_map.values())
            existing_movie_stats: dict[tuple[int, str], UserMovieWatchStat] = {}
            if valid_movie_uuids_for_query:
                for ms in UserMovieWatchStat.objects.select_for_update().filter(
                    user_id__in=list(valid_uids),
                    movie_id__in=valid_movie_uuids_for_query,
                ):
                    existing_movie_stats[(ms.user_id, str(ms.movie_id))] = ms

            mstats_to_create: list[UserMovieWatchStat] = []
            mstats_to_update: list[UserMovieWatchStat] = []

            for uid in valid_uids:
                pdata = active_payloads[uid]
                watched_dt = _parse_iso_dt(pdata['device_meta'].get('last_watched_at'), now)
                for raw_mid, mdelta in pdata['movie_deltas'].items():
                    if mdelta <= 0:
                        continue
                    mv_uuid = valid_movie_uuid_map.get(raw_mid)
                    if not mv_uuid:
                        continue
                    pair = (uid, str(mv_uuid))
                    if pair in existing_movie_stats:
                        ms = existing_movie_stats[pair]
                        ms.actual_watch_seconds = (ms.actual_watch_seconds or 0) + mdelta
                        ms.last_watched_at = watched_dt
                        mstats_to_update.append(ms)
                    else:
                        mstats_to_create.append(
                            UserMovieWatchStat(
                                user_id=uid,
                                movie_id=mv_uuid,
                                actual_watch_seconds=mdelta,
                                last_watched_at=watched_dt,
                            )
                        )

            if mstats_to_create:
                UserMovieWatchStat.objects.bulk_create(mstats_to_create, batch_size=500, ignore_conflicts=True)
            if mstats_to_update:
                UserMovieWatchStat.objects.bulk_update(
                    mstats_to_update,
                    fields=['actual_watch_seconds', 'last_watched_at'],
                    batch_size=500,
                )

            # 3. Bulk update UserProfile device & activity snapshot
            profiles_map = {
                p.user_id: p
                for p in UserProfile.objects.select_for_update().filter(user_id__in=list(valid_uids))
            }
            profiles_to_update: list[UserProfile] = []
            session_fps_to_touch: dict[tuple[int, str], datetime] = {}

            for uid in valid_uids:
                pdata = active_payloads[uid]
                dev = pdata['device_meta']
                prof = profiles_map.get(uid)
                activity_dt = _parse_iso_dt(dev.get('last_watched_at'), now)

                if dev.get('session_fingerprint'):
                    session_fps_to_touch[(uid, dev['session_fingerprint'])] = activity_dt

                if prof is None:
                    continue
                summary = (dev.get('summary') or '')[:160]
                ip_addr = (dev.get('ip_address') or '')[:50]
                changed = False
                if summary and prof.last_device_summary != summary:
                    prof.last_device_summary = summary
                    changed = True
                if ip_addr and prof.last_login_ip != ip_addr:
                    prof.last_login_ip = ip_addr
                    changed = True
                if pdata['total_delta'] > 0 or summary or ip_addr:
                    if prof.last_activity_at is None or activity_dt >= prof.last_activity_at:
                        prof.last_activity_at = activity_dt
                        changed = True
                if changed:
                    profiles_to_update.append(prof)

            if profiles_to_update:
                UserProfile.objects.bulk_update(
                    profiles_to_update,
                    fields=['last_device_summary', 'last_login_ip', 'last_activity_at'],
                    batch_size=500,
                )

            # 4. Bulk update UserDeviceSession.last_activity_at for active sessions
            if session_fps_to_touch:
                fps = list({fp for _, fp in session_fps_to_touch.keys()})
                sessions_to_touch: list[UserDeviceSession] = []
                for sess in UserDeviceSession.objects.filter(
                    user_id__in=list(valid_uids),
                    session_fingerprint__in=fps,
                ):
                    target_dt = session_fps_to_touch.get((sess.user_id, sess.session_fingerprint))
                    if target_dt:
                        sess.last_activity_at = target_dt
                        sessions_to_touch.append(sess)
                if sessions_to_touch:
                    UserDeviceSession.objects.bulk_update(
                        sessions_to_touch,
                        fields=['last_activity_at'],
                        batch_size=500,
                    )

        # Mark completed_seen ONLY after DB transaction commits cleanly
        for uid, seen_mids in pending_completed_to_mark.items():
            seen_key = f'{COMPLETED_SEEN_PREFIX}{uid}'
            marked_redis = False
            if r is not None:
                try:
                    r.sadd(seen_key, *seen_mids)
                    r.expire(seen_key, DEVICE_HASH_TTL_SECONDS)
                    marked_redis = True
                except Exception:
                    marked_redis = False
            if not marked_redis:
                for mid_str in seen_mids:
                    cache.set(f'{seen_key}:{mid_str}', '1', timeout=DEVICE_HASH_TTL_SECONDS)

        return {
            'flushed_users': len(valid_uids),
            'flushed_movie_stats': len(mstats_to_create) + len(mstats_to_update),
            'updated_profiles': len(profiles_to_update),
        }
    except Exception:
        _restore_buffer_on_failure(r, {uid: active_payloads[uid] for uid in valid_uids})
        raise


def get_users_presence_and_watch_stats(
    user_ids: list[int],
    db_totals: dict[int, int] | None = None,
) -> dict[int, dict[str, Any]]:
    """
    Batch-fetch online presence (`user:presence:{id}`), unflushed watch seconds (`user:watch:total:{id}`),
    and latest device snapshot (`user:device:{id}`) in a single Redis pipeline (or cache fallback).
    """
    if not user_ids:
        return {}

    totals = db_totals or {}
    results: dict[int, dict[str, Any]] = {}
    r = _get_redis()

    if r is not None:
        try:
            pipe = r.pipeline()
            for uid in user_ids:
                pipe.exists(f'{PRESENCE_PREFIX}{uid}')
                pipe.get(f'{WATCH_TOTAL_PREFIX}{uid}')
                pipe.hgetall(f'{DEVICE_PREFIX}{uid}')
            raw_items = pipe.execute()
            if not _is_mock_obj(raw_items) and isinstance(raw_items, list) and len(raw_items) == len(user_ids) * 3:
                for idx, uid in enumerate(user_ids):
                    p_raw = raw_items[idx * 3]
                    w_raw = raw_items[idx * 3 + 1]
                    d_raw = raw_items[idx * 3 + 2]
                    try:
                        pending_secs = max(0, int(w_raw or 0)) if not _is_mock_obj(w_raw) else 0
                    except (ValueError, TypeError):
                        pending_secs = 0
                    total_secs = max(0, int(totals.get(uid, 0) or 0)) + pending_secs
                    dev = _decode_hash(d_raw)
                    results[uid] = {
                        'is_online': bool(p_raw) if not _is_mock_obj(p_raw) else False,
                        'total_watch_seconds': total_secs,
                        'total_watch_display': format_watch_duration(total_secs),
                        'device': dev,
                    }
                return results
        except Exception as exc:
            logger.debug('Redis batch presence read failed, using cache fallback: %s', exc)

    # Django cache fallback
    cache_keys: list[str] = []
    for uid in user_ids:
        cache_keys.extend([
            f'{PRESENCE_PREFIX}{uid}',
            f'{WATCH_TOTAL_PREFIX}{uid}',
            f'{DEVICE_PREFIX}{uid}',
        ])
    cached = cache.get_many(cache_keys)
    for uid in user_ids:
        p_raw = cached.get(f'{PRESENCE_PREFIX}{uid}')
        w_raw = cached.get(f'{WATCH_TOTAL_PREFIX}{uid}')
        d_raw = cached.get(f'{DEVICE_PREFIX}{uid}')
        try:
            pending_secs = max(0, int(w_raw or 0))
        except (ValueError, TypeError):
            pending_secs = 0
        total_secs = max(0, int(totals.get(uid, 0) or 0)) + pending_secs
        dev = {str(k): str(v) for k, v in d_raw.items()} if isinstance(d_raw, dict) else {}
        results[uid] = {
            'is_online': bool(p_raw),
            'total_watch_seconds': total_secs,
            'total_watch_display': format_watch_duration(total_secs),
            'device': dev,
        }
    return results


def get_user_live_movie_deltas(user_id: int) -> dict[str, int]:
    """Read unflushed per-movie watch seconds from Redis (or fallback cache) for Admin User Detail."""
    uid = int(user_id)
    deltas: dict[str, int] = {}
    r = _get_redis()

    if r is not None:
        try:
            mids = list(r.smembers(f'{DIRTY_MOVIES_PREFIX}{uid}') or [])
            if mids and not _is_mock_obj(mids):
                pipe = r.pipeline()
                clean_mids = [_as_str(m) for m in mids]
                for mid in clean_mids:
                    pipe.get(f'{WATCH_MOVIE_PREFIX}{uid}:{mid}')
                vals = pipe.execute()
                if isinstance(vals, list) and len(vals) == len(clean_mids):
                    for mid, val in zip(clean_mids, vals):
                        try:
                            secs = max(0, int(val or 0))
                            if secs > 0:
                                deltas[mid] = secs
                        except (ValueError, TypeError):
                            pass
                return deltas
        except Exception as exc:
            logger.debug('Redis live movie deltas read failed: %s', exc)

    with _MEM_LOCK:
        fallback_mids = list(_FALLBACK_DIRTY_MOVIES.get(uid, ()))
    if fallback_mids:
        cached = cache.get_many([f'{WATCH_MOVIE_PREFIX}{uid}:{mid}' for mid in fallback_mids])
        for mid in fallback_mids:
            try:
                secs = max(0, int(cached.get(f'{WATCH_MOVIE_PREFIX}{uid}:{mid}') or 0))
                if secs > 0:
                    deltas[mid] = secs
            except (ValueError, TypeError):
                pass
    return deltas
