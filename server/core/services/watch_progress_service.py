import json
import logging
import math
import threading
import time
import uuid
from typing import Any

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import DatabaseError, IntegrityError, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

_REDIS_BUFFER_ENABLED = True
_DIRTY_ITEMS_KEY = 'wh_dirty_items'
_BUFFER_HASH_PREFIX = 'wh_buf:'
_BUFFER_KEY_TTL = 86400 * 7  # 7 days

_MEM_LOCK = threading.RLock()
_IN_MEMORY_BUFFER: dict[str, str] = {}
_IN_MEMORY_DIRTY: set[str] = set()


def _get_raw_redis_client(cache_backend: Any = None):
    """Lấy raw redis.Redis client hỗ trợ đầy đủ hget, hset, sadd, spop, pipeline."""
    try:
        from django_redis import get_redis_connection
        return get_redis_connection("default")
    except Exception:
        pass
    cb = cache_backend or cache
    client = getattr(cb, 'client', None) or getattr(cb, '_client', None)
    if hasattr(client, 'get_client'):
        try:
            return client.get_client(write=True)
        except Exception:
            pass
    return client


def _safe_int(val: Any, default: int = 1, min_val: int = 1, max_val: int = 50000) -> int:
    try:
        i = int(val)
        return max(min_val, min(max_val, i))
    except (ValueError, TypeError):
        return default


def _safe_float(val: Any, default: float = 0.0, min_val: float = 0.0, max_val: float = 86400.0) -> float:
    try:
        f = float(val)
        if not math.isfinite(f):
            return default
        return max(min_val, min(max_val, f))
    except (ValueError, TypeError):
        return default


def _make_field_key(movie_id: Any, season: int, episode_number: int) -> str:
    clean_movie = str(movie_id or '').replace('-', '')
    return f"{clean_movie}_{_safe_int(season, 1, 1, 500)}_{_safe_int(episode_number, 1, 1, 50000)}"


def _make_dirty_item_key(user_id: int, movie_id: Any, season: int, episode_number: int) -> str:
    clean_movie = str(movie_id or '').replace('-', '')
    return f"{_safe_int(user_id, 0, 0, 2147483647)}:{clean_movie}:{_safe_int(season, 1, 1, 500)}:{_safe_int(episode_number, 1, 1, 50000)}"


def _parse_dirty_item_key(item_key: str) -> tuple[int, str, int, int] | None:
    try:
        parts = item_key.split(':')
        if len(parts) != 4:
            return None
        return int(parts[0]), parts[1], int(parts[2]), int(parts[3])
    except Exception:
        return None


def get_buffered_watch_progress(
    user_id: int, movie_id: Any, season: int, episode_number: int, cache_backend: Any = None
) -> dict[str, Any] | None:
    """Lấy dữ liệu tiến độ xem mới nhất đang nằm trong bộ đệm Redis hoặc RAM."""
    clean_field = _make_field_key(movie_id, season, episode_number)
    hash_key = f"{_BUFFER_HASH_PREFIX}{_safe_int(user_id, 0, 0)}"
    mem_key = f"{hash_key}:{clean_field}"

    # 1. Try raw Redis client
    try:
        client = _get_raw_redis_client(cache_backend)
        raw_val = None
        if client and hasattr(client, 'hget'):
            try:
                raw_val = client.hget(hash_key, clean_field)
                if isinstance(raw_val, bytes):
                    raw_val = raw_val.decode('utf-8')
            except Exception:
                raw_val = None
        if not raw_val:
            cb = cache_backend or cache
            raw_val = cb.get(mem_key)

        if raw_val:
            data = json.loads(raw_val)
            if isinstance(data, dict):
                return data
    except Exception as exc:
        logger.debug("Redis read buffered watch progress error: %s", exc)

    # 2. Check in-memory fallback
    with _MEM_LOCK:
        raw_mem = _IN_MEMORY_BUFFER.get(mem_key)
        if raw_mem:
            try:
                data = json.loads(raw_mem)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    return None


def buffer_watch_progress(
    user_id: int,
    movie_id: Any,
    season: int,
    episode_number: int,
    current_time: float,
    duration: float,
    is_completed: bool = False,
    force_save: bool = False,
    explicit_reset: bool = False,
    cache_backend: Any = None,
    allow_memory_fallback: bool = False,
) -> dict[str, Any] | None:
    """
    Ghi nhận tiến độ xem phim vào bộ đệm Redis Hash O(1):
    - Khi Redis online: Ghi vào Redis O(1), trả về payload (0 truy vấn DB).
    - Khi Redis offline: Trả về None để caller thực thi ghi trực tiếp an toàn vào PostgreSQL.
    """
    clean_field = _make_field_key(movie_id, season, episode_number)
    dirty_token = _make_dirty_item_key(user_id, movie_id, season, episode_number)
    hash_key = f"{_BUFFER_HASH_PREFIX}{_safe_int(user_id, 0, 0)}"
    mem_key = f"{hash_key}:{clean_field}"
    now_ts = time.time()

    payload = {
        'user_id': _safe_int(user_id, 0, 0),
        'movie_id': str(movie_id),
        'season': _safe_int(season, 1, 1, 500),
        'episode_number': _safe_int(episode_number, 1, 1, 50000),
        'current_time': _safe_float(current_time, 0.0),
        'duration': _safe_float(duration, 0.0),
        'is_completed': bool(is_completed),
        'force_save': bool(force_save),
        'explicit_reset': bool(explicit_reset),
        'timestamp': now_ts,
    }
    encoded = json.dumps(payload)

    # 1. Thử ghi vào Redis qua raw client
    saved_to_redis = False
    try:
        client = _get_raw_redis_client(cache_backend)
        if client and hasattr(client, 'hset') and hasattr(client, 'sadd'):
            client.hset(hash_key, clean_field, encoded)
            if hasattr(client, 'expire'):
                client.expire(hash_key, _BUFFER_KEY_TTL)
            client.sadd(_DIRTY_ITEMS_KEY, dirty_token)
            saved_to_redis = True
    except Exception as exc:
        logger.debug("Redis buffer_watch_progress error: %s", exc)

    if saved_to_redis:
        return payload

    # 2. Nếu cho phép in-memory fallback (hoặc khi test/dev)
    if allow_memory_fallback:
        with _MEM_LOCK:
            _IN_MEMORY_BUFFER[mem_key] = encoded
            _IN_MEMORY_DIRTY.add(dirty_token)
        return payload

    # Redis offline -> Trả về None để fallback xuống Database an toàn
    return None


def flush_watch_progress_buffer(batch_size: int = 2000, cache_backend: Any = None) -> int:
    """
    Tác vụ Celery định kỳ (mỗi 30 giây):
    Rút các bản ghi dirty từ Redis & RAM buffer, gom lô và Bulk Upsert DUY NHẤT 1 lần xuống Database.
    """
    from core.models import Movie, WatchHistory
    User = get_user_model()

    client = _get_raw_redis_client(cache_backend)
    dirty_tokens: list[str] = []

    # 1. Drain from Redis
    try:
        if client and hasattr(client, 'spop'):
            raw_popped = client.spop(_DIRTY_ITEMS_KEY, batch_size)
            if raw_popped:
                if isinstance(raw_popped, (bytes, str)):
                    raw_popped = [raw_popped]
                for tok in raw_popped:
                    if isinstance(tok, bytes):
                        tok = tok.decode('utf-8')
                    dirty_tokens.append(str(tok))
        else:
            cb = cache_backend or cache
            dirty_list_k = 'wh_dirty_items_fallback'
            existing_dirty = cb.get(dirty_list_k) or []
            if existing_dirty and isinstance(existing_dirty, list):
                dirty_tokens = list(existing_dirty[:batch_size])
                remaining = existing_dirty[batch_size:]
                if remaining:
                    cb.set(dirty_list_k, remaining, timeout=_BUFFER_KEY_TTL)
                else:
                    cb.delete(dirty_list_k)
    except Exception as exc:
        logger.debug("Error fetching dirty watch progress from redis: %s", exc)

    # 2. Drain from memory fallback
    with _MEM_LOCK:
        if _IN_MEMORY_DIRTY:
            remaining_capacity = max(0, batch_size - len(dirty_tokens))
            if remaining_capacity > 0:
                mem_batch = list(_IN_MEMORY_DIRTY)[:remaining_capacity]
                for tok in mem_batch:
                    _IN_MEMORY_DIRTY.remove(tok)
                    dirty_tokens.append(tok)

    if not dirty_tokens:
        return 0

    # Read buffered payloads & evict flushed memory buffer entries
    records_to_process: list[dict[str, Any]] = []
    for tok in dirty_tokens:
        parsed = _parse_dirty_item_key(tok)
        if not parsed:
            continue
        uid, m_clean, sn, ep = parsed
        buffered = get_buffered_watch_progress(uid, m_clean, sn, ep, cache_backend=cache_backend)
        if buffered:
            records_to_process.append(buffered)
        # Evict from in-memory fallback to prevent memory leaks
        with _MEM_LOCK:
            clean_field = _make_field_key(m_clean, sn, ep)
            hash_key = f"{_BUFFER_HASH_PREFIX}{uid}"
            _IN_MEMORY_BUFFER.pop(f"{hash_key}:{clean_field}", None)

    if not records_to_process:
        return 0

    # Collect unique users and movies needed
    user_ids = {r['user_id'] for r in records_to_process if r.get('user_id')}
    movie_id_strs = {r['movie_id'] for r in records_to_process if r.get('movie_id')}

    users_map = {u.id: u for u in User.objects.filter(id__in=user_ids)}
    movies_map = {}
    for m in Movie.objects.filter(Q_movie_lookup(movie_id_strs)):
        movies_map[str(m._id).replace('-', '')] = m
        movies_map[str(m._id)] = m

    # Bulk fetch existing WatchHistory records for all (user, movie) pairs in this batch
    existing_wh_map = {}
    if user_ids and movies_map:
        existing_whs = WatchHistory.objects.filter(
            user_id__in=user_ids,
            movie__in=movies_map.values(),
        ).select_related('movie')
        for wh in existing_whs:
            k = (wh.user_id, str(wh.movie._id).replace('-', ''), int(wh.season or 1), int(wh.episode_number or 1))
            existing_wh_map[k] = wh

    now_ts = timezone.now()
    to_create: list[WatchHistory] = []
    to_update: list[WatchHistory] = []
    processed_tuples: set[tuple] = set()

    for item in records_to_process:
        uid = item.get('user_id')
        user = users_map.get(uid)
        clean_mid = str(item.get('movie_id') or '').replace('-', '')
        movie = movies_map.get(clean_mid)
        if not user or not movie:
            continue

        c_time = _safe_float(item.get('current_time', 0.0))
        dur = _safe_float(item.get('duration', 0.0))
        sn = _safe_int(item.get('season', 1), 1, 1, 500)
        ep = _safe_int(item.get('episode_number', 1), 1, 1, 50000)
        force_save = bool(item.get('force_save'))
        explicit_reset = bool(item.get('explicit_reset'))

        tuple_key = (uid, clean_mid, sn, ep)
        if tuple_key in processed_tuples:
            continue
        processed_tuples.add(tuple_key)

        existing = existing_wh_map.get(tuple_key)
        if existing is not None:
            can_update = (
                explicit_reset
                or force_save
                or c_time >= existing.current_time
                or (existing.current_time - c_time < 30.0)
            )
            if can_update and (c_time > 0.0 or explicit_reset):
                existing.current_time = c_time
            if dur > 0.0 or explicit_reset:
                existing.duration = dur
            existing.updatedAt = now_ts
            to_update.append(existing)
        else:
            new_record = WatchHistory(
                user=user,
                movie=movie,
                season=sn,
                episode_number=ep,
                current_time=c_time,
                duration=dur,
            )
            to_create.append(new_record)
            existing_wh_map[tuple_key] = new_record

    flushed_count = len(to_create) + len(to_update)
    if flushed_count > 0:
        try:
            with transaction.atomic():
                if to_create:
                    WatchHistory.objects.bulk_create(to_create, ignore_conflicts=True, batch_size=500)
                if to_update:
                    WatchHistory.objects.bulk_update(to_update, fields=['current_time', 'duration', 'updatedAt'], batch_size=500)
            logger.info("Successfully bulk-flushed %d WatchHistory records (%d created, %d updated).", flushed_count, len(to_create), len(to_update))
        except Exception as batch_err:
            logger.error("Error bulk-flushing WatchHistory batch: %s", batch_err, exc_info=True)
            return 0

    return flushed_count


def Q_movie_lookup(movie_id_strs: set[str]):
    """Helper to query Movie by set of UUIDs (clean or hyphenated)."""
    from django.db.models import Q
    uuids = []
    for s in movie_id_strs:
        clean = str(s or '').strip()
        if len(clean) in (32, 36):
            try:
                uuids.append(uuid.UUID(clean))
            except Exception:
                pass
    return Q(_id__in=uuids)
