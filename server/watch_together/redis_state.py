"""
Zero-DB hot state store for Watch Together on Redis (DB 3).
Automatically falls back to a thread-safe in-memory backend during unit tests
or when local Redis is offline so dev/test never crashes.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from typing import Any, Optional, Set

from django.conf import settings

logger = logging.getLogger(__name__)

ROOM_TTL_SECONDS = 6 * 3600  # 6 hours auto-renewed on activity
INVITE_TTL_SECONDS = 24 * 3600  # 24 hours
TICKET_TTL_SECONDS = 30  # 30s one-time WS ticket
ROOM_ACCESS_TTL_SECONDS = 1800  # 30 minutes room access ticket
MAX_RECENT_CHAT = 50
MAX_USER_INVITES = 20

FORBIDDEN_STREAM_KEYS = frozenset({
    'url', 'hls_url', 'm3u8', 'm3u8_url', 'raw_m3u8_url',
    'embed_url', 'stream_url', 'video_url', 'source_url',
    'password_hash', '_password_hash', 'password',
})


def now_ms() -> int:
    return int(time.time() * 1000)


def sanitize_no_stream_urls(data: dict) -> dict:
    """Strip any forbidden video/stream URL keys from payloads."""
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if str(k).lower() not in FORBIDDEN_STREAM_KEYS}


class _ZSet(dict):
    """Sorted set container mapping member -> float score."""
    pass


class _InMemoryRedisBackend:
    """Thread-safe in-memory subset of Redis commands used by WatchRedisStore."""

    def __init__(self):
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {}
        self._expires: dict[str, float] = {}

    def reset(self):
        with self._lock:
            self._data.clear()
            self._expires.clear()

    def _purge_if_expired(self, key: str):
        exp = self._expires.get(key)
        if exp is not None and time.time() >= exp:
            self._data.pop(key, None)
            self._expires.pop(key, None)

    def exists(self, key: str) -> int:
        with self._lock:
            self._purge_if_expired(key)
            return 1 if key in self._data else 0

    def keys(self, pattern: str = '*') -> list[str]:
        import fnmatch
        with self._lock:
            out = []
            for k in list(self._data.keys()):
                self._purge_if_expired(k)
                if k in self._data and fnmatch.fnmatch(k, pattern):
                    out.append(k)
            return out

    def delete(self, *keys: str) -> int:
        with self._lock:
            removed = 0
            for k in keys:
                self._expires.pop(k, None)
                if k in self._data:
                    del self._data[k]
                    removed += 1
            return removed

    def expire(self, key: str, seconds: int) -> bool:
        with self._lock:
            self._purge_if_expired(key)
            if key not in self._data:
                return False
            self._expires[key] = time.time() + float(seconds)
            return True

    def ttl(self, key: str) -> int:
        with self._lock:
            self._purge_if_expired(key)
            if key not in self._data:
                return -2
            exp = self._expires.get(key)
            if exp is None:
                return -1
            return max(0, int(exp - time.time()))

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            self._purge_if_expired(key)
            val = self._data.get(key)
            return str(val) if isinstance(val, (str, int, float)) else None

    def set(self, key: str, value: Any, ex: Optional[int] = None) -> bool:
        with self._lock:
            self._data[key] = str(value)
            if ex is not None:
                self._expires[key] = time.time() + float(ex)
            else:
                self._expires.pop(key, None)
            return True

    def getdel(self, key: str) -> Optional[str]:
        with self._lock:
            self._purge_if_expired(key)
            val = self._data.pop(key, None)
            self._expires.pop(key, None)
            return str(val) if isinstance(val, (str, int, float)) else None

    def incr(self, key: str) -> int:
        with self._lock:
            self._purge_if_expired(key)
            cur = int(self._data.get(key, 0)) + 1
            self._data[key] = str(cur)
            return cur

    # Hash commands
    def hset(self, key: str, field: Optional[str] = None, value: Any = None, mapping: Optional[dict] = None) -> int:
        with self._lock:
            self._purge_if_expired(key)
            h = self._data.setdefault(key, {})
            if not isinstance(h, dict):
                h = {}
                self._data[key] = h
            added = 0
            if mapping:
                for k, v in mapping.items():
                    if str(k) not in h:
                        added += 1
                    h[str(k)] = str(v)
            if field is not None:
                if str(field) not in h:
                    added += 1
                h[str(field)] = str(value)
            return added

    def hget(self, key: str, field: str) -> Optional[str]:
        with self._lock:
            self._purge_if_expired(key)
            h = self._data.get(key)
            if not isinstance(h, dict):
                return None
            return h.get(str(field))

    def hgetall(self, key: str) -> dict[str, str]:
        with self._lock:
            self._purge_if_expired(key)
            h = self._data.get(key)
            return dict(h) if isinstance(h, dict) else {}

    def hdel(self, key: str, *fields: str) -> int:
        with self._lock:
            self._purge_if_expired(key)
            h = self._data.get(key)
            if not isinstance(h, dict):
                return 0
            removed = 0
            for f in fields:
                if str(f) in h:
                    del h[str(f)]
                    removed += 1
            return removed

    def hlen(self, key: str) -> int:
        with self._lock:
            self._purge_if_expired(key)
            h = self._data.get(key)
            return len(h) if isinstance(h, dict) else 0

    # Set commands
    def sadd(self, key: str, *values: Any) -> int:
        with self._lock:
            self._purge_if_expired(key)
            existing = self._data.get(key)
            if isinstance(existing, _ZSet):
                added = 0
                now_score = time.time() + ROOM_TTL_SECONDS
                for v in values:
                    sv = str(v)
                    if sv not in existing:
                        added += 1
                    existing[sv] = now_score
                return added
            s = self._data.setdefault(key, set())
            if not isinstance(s, set):
                s = set()
                self._data[key] = s
            before = len(s)
            for v in values:
                s.add(str(v))
            return len(s) - before

    def srem(self, key: str, *values: Any) -> int:
        with self._lock:
            self._purge_if_expired(key)
            existing = self._data.get(key)
            if isinstance(existing, _ZSet):
                removed = 0
                for v in values:
                    sv = str(v)
                    if sv in existing:
                        del existing[sv]
                        removed += 1
                return removed
            s = self._data.get(key)
            if not isinstance(s, set):
                return 0
            removed = 0
            for v in values:
                sv = str(v)
                if sv in s:
                    s.remove(sv)
                    removed += 1
            return removed

    def smembers(self, key: str) -> Set[str]:
        with self._lock:
            self._purge_if_expired(key)
            existing = self._data.get(key)
            if isinstance(existing, _ZSet):
                return set(existing.keys())
            return set(existing) if isinstance(existing, set) else set()

    def scard(self, key: str) -> int:
        with self._lock:
            self._purge_if_expired(key)
            existing = self._data.get(key)
            if isinstance(existing, _ZSet):
                return len(existing)
            return len(existing) if isinstance(existing, set) else 0

    def sismember(self, key: str, value: Any) -> bool:
        with self._lock:
            self._purge_if_expired(key)
            existing = self._data.get(key)
            if isinstance(existing, _ZSet):
                return str(value) in existing
            return str(value) in existing if isinstance(existing, set) else False

    # Sorted Set (ZSET) commands
    def zadd(self, key: str, mapping: Optional[dict[str, float]] = None, **kwargs) -> int:
        with self._lock:
            self._purge_if_expired(key)
            zs = self._data.setdefault(key, _ZSet())
            if not isinstance(zs, _ZSet):
                zs = _ZSet()
                self._data[key] = zs
            added = 0
            to_add: dict[str, Any] = {}
            if mapping:
                to_add.update(mapping)
            if kwargs:
                to_add.update(kwargs)
            for member, score in to_add.items():
                m_str = str(member)
                if m_str not in zs:
                    added += 1
                zs[m_str] = float(score)
            return added

    def zrem(self, key: str, *values: Any) -> int:
        with self._lock:
            self._purge_if_expired(key)
            zs = self._data.get(key)
            if not isinstance(zs, _ZSet):
                return 0
            removed = 0
            for v in values:
                sv = str(v)
                if sv in zs:
                    del zs[sv]
                    removed += 1
            return removed

    def zrangebyscore(
        self,
        key: str,
        min: float | str,
        max: float | str,
        start: Optional[int] = None,
        num: Optional[int] = None,
        withscores: bool = False,
    ) -> list:
        with self._lock:
            self._purge_if_expired(key)
            zs = self._data.get(key)
            if not isinstance(zs, _ZSet):
                return []

            def _parse_val(val, default):
                if isinstance(val, (int, float)):
                    return float(val)
                s = str(val).strip().lower()
                if s in ('-inf', '-infinity'):
                    return float('-inf')
                if s in ('+inf', '+infinity', 'inf', 'infinity'):
                    return float('inf')
                try:
                    return float(s)
                except (TypeError, ValueError):
                    return default

            min_val = _parse_val(min, float('-inf'))
            max_val = _parse_val(max, float('inf'))
            filtered = [(m, s) for m, s in zs.items() if min_val <= s <= max_val]
            filtered.sort(key=lambda item: (item[1], item[0]))
            if start is not None and num is not None:
                filtered = filtered[start:start + num]
            if withscores:
                return filtered
            return [m for m, _ in filtered]

    def zremrangebyscore(self, key: str, min: float | str, max: float | str) -> int:
        with self._lock:
            self._purge_if_expired(key)
            zs = self._data.get(key)
            if not isinstance(zs, _ZSet):
                return 0

            def _parse_val(val, default):
                if isinstance(val, (int, float)):
                    return float(val)
                s = str(val).strip().lower()
                if s in ('-inf', '-infinity'):
                    return float('-inf')
                if s in ('+inf', '+infinity', 'inf', 'infinity'):
                    return float('inf')
                try:
                    return float(s)
                except (TypeError, ValueError):
                    return default

            min_val = _parse_val(min, float('-inf'))
            max_val = _parse_val(max, float('inf'))
            to_remove = [m for m, s in zs.items() if min_val <= s <= max_val]
            for m in to_remove:
                del zs[m]
            return len(to_remove)

    def zrange(self, key: str, start: int, end: int, desc: bool = False, withscores: bool = False) -> list:
        with self._lock:
            self._purge_if_expired(key)
            zs = self._data.get(key)
            if not isinstance(zs, _ZSet):
                return []
            items = sorted(zs.items(), key=lambda item: (item[1], item[0]), reverse=desc)
            n = len(items)
            if start < 0:
                start = max(0, n + start)
            if end < 0:
                end = n + end
            if start > end or start >= n:
                return []
            sliced = items[start:end + 1]
            if withscores:
                return sliced
            return [m for m, _ in sliced]

    def zcard(self, key: str) -> int:
        with self._lock:
            self._purge_if_expired(key)
            zs = self._data.get(key)
            return len(zs) if isinstance(zs, _ZSet) else 0

    def zscore(self, key: str, member: str) -> Optional[float]:
        with self._lock:
            self._purge_if_expired(key)
            zs = self._data.get(key)
            if not isinstance(zs, _ZSet):
                return None
            return zs.get(str(member))

    def type(self, key: str) -> str:
        with self._lock:
            self._purge_if_expired(key)
            if key not in self._data:
                return 'none'
            val = self._data[key]
            if isinstance(val, _ZSet):
                return 'zset'
            if isinstance(val, set):
                return 'set'
            if isinstance(val, dict):
                return 'hash'
            if isinstance(val, list):
                return 'list'
            return 'string'

    # List commands
    def rpush(self, key: str, *values: Any) -> int:
        with self._lock:
            self._purge_if_expired(key)
            lst = self._data.setdefault(key, [])
            if not isinstance(lst, list):
                lst = []
                self._data[key] = lst
            for v in values:
                lst.append(str(v))
            return len(lst)

    def lpush(self, key: str, *values: Any) -> int:
        with self._lock:
            self._purge_if_expired(key)
            lst = self._data.setdefault(key, [])
            if not isinstance(lst, list):
                lst = []
                self._data[key] = lst
            for v in values:
                lst.insert(0, str(v))
            return len(lst)

    def ltrim(self, key: str, start: int, end: int) -> bool:
        with self._lock:
            self._purge_if_expired(key)
            lst = self._data.get(key)
            if not isinstance(lst, list):
                return True
            n = len(lst)
            if start < 0:
                start = max(0, n + start)
            if end < 0:
                end = n + end
            if start > end or start >= n:
                self._data[key] = []
            else:
                self._data[key] = lst[start:end + 1]
            return True

    def lrange(self, key: str, start: int, end: int) -> list[str]:
        with self._lock:
            self._purge_if_expired(key)
            lst = self._data.get(key)
            if not isinstance(lst, list):
                return []
            n = len(lst)
            if start < 0:
                start = max(0, n + start)
            if end < 0:
                end = n + end
            if start > end or start >= n:
                return []
            return list(lst[start:end + 1])

    def llen(self, key: str) -> int:
        with self._lock:
            self._purge_if_expired(key)
            lst = self._data.get(key)
            return len(lst) if isinstance(lst, list) else 0

    def pipeline(self):
        return _InMemoryPipeline(self)


class _InMemoryPipeline:
    """Minimal atomic pipeline wrapper for _InMemoryRedisBackend."""

    def __init__(self, backend: _InMemoryRedisBackend):
        self._backend = backend
        self._ops: list[tuple[str, tuple, dict]] = []

    def incr(self, key: str):
        self._ops.append(('incr', (key,), {}))
        return self

    def expire(self, key: str, seconds: int):
        self._ops.append(('expire', (key, seconds), {}))
        return self

    def ttl(self, key: str):
        self._ops.append(('ttl', (key,), {}))
        return self

    def execute(self) -> list[Any]:
        with self._backend._lock:
            results = []
            for method_name, args, kwargs in self._ops:
                fn = getattr(self._backend, method_name)
                results.append(fn(*args, **kwargs))
            self._ops.clear()
            return results


class WatchRedisStore:
    """
    Centralized Redis state manager for Watch Together rooms, members, voice peers,
    ephemeral chat, drawing strokes, invites, moderation cache, rate limits, and WS tickets.
    """

    REDIS_RETRY_COOLDOWN_SECONDS = 10.0

    def __init__(self):
        self._memory = _InMemoryRedisBackend()
        self._redis_client = None
        self._last_redis_retry_ts = 0.0
        self._init_lock = threading.RLock()

    def _get_client(self):
        if getattr(settings, 'IS_TESTING', False) or not getattr(settings, 'WT_REDIS_URL', ''):
            return self._memory
        if self._redis_client is not None:
            return self._redis_client
        now_t = time.monotonic()
        if self._last_redis_retry_ts and (now_t - self._last_redis_retry_ts) < self.REDIS_RETRY_COOLDOWN_SECONDS:
            return self._memory
        with self._init_lock:
            if self._redis_client is not None:
                return self._redis_client
            now_t = time.monotonic()
            if self._last_redis_retry_ts and (now_t - self._last_redis_retry_ts) < self.REDIS_RETRY_COOLDOWN_SECONDS:
                return self._memory
            self._last_redis_retry_ts = now_t
            try:
                import redis
                client = redis.Redis.from_url(
                    settings.WT_REDIS_URL,
                    decode_responses=True,
                    socket_connect_timeout=1.0,
                    socket_timeout=1.5,
                    retry_on_timeout=True,
                )
                client.ping()
                self._redis_client = client
            except Exception as exc:
                logger.info("WatchRedisStore: Redis unavailable (%s); using in-memory fallback (retry in 10s).", exc)
                self._redis_client = None
            return self._redis_client if self._redis_client is not None else self._memory

    def reset_memory_store(self):
        """Clear in-memory fallback store (for unit tests)."""
        self._memory.reset()

    # --- Key Builders ---
    @staticmethod
    def _k_meta(code: str) -> str:
        return f"wt:room:{code.upper()}:meta"

    @staticmethod
    def _k_members(code: str) -> str:
        return f"wt:room:{code.upper()}:members"

    @staticmethod
    def _k_voice(code: str) -> str:
        return f"wt:room:{code.upper()}:voice_peers"

    @staticmethod
    def _k_chat(code: str) -> str:
        return f"wt:room:{code.upper()}:recent_chat"

    @staticmethod
    def _k_room_access(code: str, user_id: int) -> str:
        return f"wt:room:{code.upper()}:access:{int(user_id)}"

    @staticmethod
    def _k_pw_rate_limit(code: str, key_id: str) -> str:
        return f"wt:room:{code.upper()}:pw_rl:{key_id}"

    @staticmethod
    def _k_room_empty_at(code: str) -> str:
        return f"wt:room:{code.upper()}:empty_at"

    @staticmethod
    def _k_active_room(user_id: int) -> str:
        return f"wt:user:{int(user_id)}:active_room"

    @staticmethod
    def _k_invites(user_id: int) -> str:
        return f"wt:user:{int(user_id)}:invites"

    @staticmethod
    def _k_mod(user_id: int) -> str:
        return f"wt:mod:user:{int(user_id)}"

    @staticmethod
    def _k_ratelimit(rl_type: str, code: str, user_id: int) -> str:
        return f"wt:ratelimit:{rl_type}:{code.upper()}:{int(user_id)}"

    @staticmethod
    def _k_ticket(token: str) -> str:
        return f"wt:ticket:{token}"

    @staticmethod
    def _k_rooms_index() -> str:
        return "wt:rooms:index"

    @staticmethod
    def _k_settings_cache() -> str:
        return "wt:settings:singleton"

    # --- WS One-Time Ticket ---
    def create_ws_ticket(self, user_id: int, ttl: int = TICKET_TTL_SECONDS) -> str:
        token = secrets.token_urlsafe(32)
        c = self._get_client()
        c.set(self._k_ticket(token), str(int(user_id)), ex=ttl)
        return token

    def consume_ws_ticket(self, token: str) -> Optional[int]:
        if not token:
            return None
        c = self._get_client()
        raw = c.getdel(self._k_ticket(token))
        if raw is None:
            return None
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None

    # --- Room Meta & Lifecycle ---
    @staticmethod
    def _parse_meta(code: str, raw: dict[str, str]) -> Optional[dict]:
        if not raw:
            return None

        def _json_list(val: str) -> list:
            try:
                parsed = json.loads(val or '[]')
                return parsed if isinstance(parsed, list) else []
            except (ValueError, TypeError):
                return []

        pw_hash = raw.get('password_hash', '')
        return {
            'code': raw.get('code') or code.upper(),
            'host_id': int(raw.get('host_id') or 0),
            'co_host_ids': [int(x) for x in _json_list(raw.get('co_host_ids', '[]'))],
            'movie_id': raw.get('movie_id', ''),
            'movie_slug': raw.get('movie_slug', ''),
            'movie_title': raw.get('movie_title', ''),
            'movie_poster': raw.get('movie_poster', ''),
            'episode_id': raw.get('episode_id', ''),
            'episode_name': raw.get('episode_name', ''),
            'privacy': raw.get('privacy', 'public'),
            'has_password': bool(pw_hash),
            '_password_hash': pw_hash,
            'whitelist_ids': [int(x) for x in _json_list(raw.get('whitelist_ids', '[]'))],
            'banned_ids': [int(x) for x in _json_list(raw.get('banned_ids', '[]'))],
            'is_playing': raw.get('is_playing', '0') == '1',
            'video_time': float(raw.get('video_time') or 0.0),
            'server_timestamp': int(raw.get('server_timestamp') or now_ms()),
            'updated_at': int(raw.get('updated_at') or now_ms()),
            'created_at': int(raw.get('created_at') or now_ms()),
            'slow_mode': int(raw.get('slow_mode') or 2),
            'allow_guest_voice': raw.get('allow_guest_voice', '1') == '1',
        }

    def create_room(self, code: str, meta: dict) -> dict:
        code = code.upper()
        ts = now_ms()
        pw_hash = str(meta.get('password_hash') or '')
        mapping = {
            'code': code,
            'host_id': str(int(meta['host_id'])),
            'co_host_ids': json.dumps([int(x) for x in meta.get('co_host_ids', [])]),
            'movie_id': str(meta.get('movie_id', '')),
            'movie_slug': str(meta.get('movie_slug', '')),
            'movie_title': str(meta.get('movie_title', '')),
            'movie_poster': str(meta.get('movie_poster', '')),
            'episode_id': str(meta.get('episode_id', '')),
            'episode_name': str(meta.get('episode_name', '')),
            'privacy': str(meta.get('privacy', 'public')),
            'password_hash': pw_hash,
            'whitelist_ids': json.dumps([int(x) for x in meta.get('whitelist_ids', [])]),
            'banned_ids': json.dumps([int(x) for x in meta.get('banned_ids', [])]),
            'is_playing': '1' if meta.get('is_playing') else '0',
            'video_time': str(float(meta.get('video_time', 0.0))),
            'server_timestamp': str(ts),
            'updated_at': str(ts),
            'created_at': str(ts),
            'slow_mode': str(int(meta.get('slow_mode', 2))),
            'allow_guest_voice': '1' if meta.get('allow_guest_voice', True) else '0',
        }
        c = self._get_client()
        c.hset(self._k_meta(code), mapping=mapping)
        c.expire(self._k_meta(code), ROOM_TTL_SECONDS)
        expire_at = time.time() + ROOM_TTL_SECONDS
        self._index_room(c, code, expire_at)
        self.set_user_active_room(int(meta['host_id']), code)
        return self._parse_meta(code, mapping)

    def _ensure_zset_compat(self, c):
        """Ensure wt:rooms:index is a ZSET; migrate legacy SET data if present."""
        try:
            k = self._k_rooms_index()
            key_type = c.type(k)
            if isinstance(key_type, bytes):
                key_type = key_type.decode('utf-8')
            if key_type == 'set':
                legacy_members = c.smembers(k)
                c.delete(k)
                now_expire = time.time() + ROOM_TTL_SECONDS
                for m in legacy_members:
                    if isinstance(m, bytes):
                        m = m.decode('utf-8')
                    c.zadd(k, {str(m).upper(): now_expire})
        except Exception as exc:
            logger.warning("Error checking/migrating rooms index to zset: %s", exc)

    def _index_room(self, c, code: str, expire_at: Optional[float] = None):
        if expire_at is None:
            expire_at = time.time() + ROOM_TTL_SECONDS
        code_clean = str(code).upper()
        k = self._k_rooms_index()
        try:
            c.zadd(k, {code_clean: float(expire_at)})
        except Exception as exc:
            if 'WRONGTYPE' in str(exc):
                self._ensure_zset_compat(c)
                c.zadd(k, {code_clean: float(expire_at)})
            else:
                raise

    def _unindex_room(self, c, code: str):
        code_clean = str(code).upper()
        k = self._k_rooms_index()
        try:
            c.zrem(k, code_clean)
        except Exception as exc:
            if 'WRONGTYPE' in str(exc):
                self._ensure_zset_compat(c)
                c.zrem(k, code_clean)
            else:
                try:
                    c.srem(k, code_clean)
                except Exception:
                    pass

    def get_room_meta(self, code: str) -> Optional[dict]:
        if not code:
            return None
        c = self._get_client()
        raw = c.hgetall(self._k_meta(code))
        return self._parse_meta(code, raw)

    def update_room_meta(self, code: str, updates: dict) -> Optional[dict]:
        code = code.upper()
        c = self._get_client()
        if not c.exists(self._k_meta(code)):
            return None
        mapping: dict[str, str] = {'updated_at': str(now_ms())}
        json_fields = {'co_host_ids', 'whitelist_ids', 'banned_ids'}
        bool_fields = {'is_playing', 'allow_guest_voice'}
        for k, v in sanitize_no_stream_urls(updates).items():
            if k in json_fields:
                mapping[k] = json.dumps([int(x) for x in (v or [])])
            elif k in bool_fields:
                mapping[k] = '1' if v else '0'
            elif k in {'host_id', 'slow_mode', 'server_timestamp'}:
                mapping[k] = str(int(v))
            elif k == 'video_time':
                mapping[k] = str(float(v))
            elif k == 'password_hash':
                mapping[k] = str(v or '')
            else:
                mapping[k] = str(v if v is not None else '')
        c.hset(self._k_meta(code), mapping=mapping)
        self.renew_room_ttl(code)
        return self.get_room_meta(code)

    def renew_room_ttl(self, code: str):
        code = code.upper()
        c = self._get_client()
        for key in (
            self._k_meta(code),
            self._k_members(code),
            self._k_voice(code),
            self._k_chat(code),
        ):
            c.expire(key, ROOM_TTL_SECONDS)
        expire_at = time.time() + ROOM_TTL_SECONDS
        self._index_room(c, code, expire_at)

    def delete_room(self, code: str):
        code = code.upper()
        c = self._get_client()
        meta = self.get_room_meta(code)
        members = self.get_members(code)
        user_ids = {int(m['user_id']) for m in members}
        if meta and meta.get('host_id'):
            user_ids.add(int(meta['host_id']))
        for uid in user_ids:
            if self.get_user_active_room(uid) == code:
                c.delete(self._k_active_room(uid))
            c.delete(self._k_room_access(code, uid))
        c.delete(
            self._k_meta(code),
            self._k_members(code),
            self._k_voice(code),
            self._k_chat(code),
            self._k_room_empty_at(code),
        )
        self._unindex_room(c, code)

    def destroy_room(self, code: str):
        """Alias for delete_room: completely removes all Redis keys for the room."""
        self.delete_room(code)

    def cleanup_expired_rooms(self) -> list[str]:
        """
        Clean up expired rooms using Redis ZSET scores in O(log N).
        Finds rooms where expire_at <= now, deletes their keys,
        and removes them from the sorted set via zremrangebyscore.
        """
        c = self._get_client()
        self._ensure_zset_compat(c)
        now = time.time()
        k = self._k_rooms_index()
        try:
            expired_codes = c.zrangebyscore(k, 0, now)
        except Exception as exc:
            if 'WRONGTYPE' in str(exc):
                self._ensure_zset_compat(c)
                expired_codes = c.zrangebyscore(k, 0, now)
            else:
                logger.warning("Error reading expired rooms from zset: %s", exc)
                return []

        cleaned = []
        if expired_codes:
            c.zremrangebyscore(k, 0, now)
            for code in expired_codes:
                if isinstance(code, bytes):
                    code = code.decode('utf-8')
                code_str = str(code).upper()
                self.delete_room(code_str)
                cleaned.append(code_str)
        return cleaned

    def list_active_rooms(self) -> list[dict]:
        c = self._get_client()
        self._ensure_zset_compat(c)
        now = time.time()
        k = self._k_rooms_index()
        # Sweep expired rooms first via O(log N) zrangebyscore / zremrangebyscore
        try:
            expired_codes = c.zrangebyscore(k, 0, now)
            if expired_codes:
                c.zremrangebyscore(k, 0, now)
                for code in expired_codes:
                    if isinstance(code, bytes):
                        code = code.decode('utf-8')
                    self.delete_room(str(code).upper())
        except Exception as exc:
            if 'WRONGTYPE' in str(exc):
                self._ensure_zset_compat(c)
            else:
                logger.warning("Error sweeping expired rooms: %s", exc)

        try:
            codes = c.zrangebyscore(k, now, '+inf')
        except Exception as exc:
            if 'WRONGTYPE' in str(exc):
                self._ensure_zset_compat(c)
                codes = c.zrangebyscore(k, now, '+inf')
            else:
                codes = []

        rooms = []
        for code in sorted(codes):
            if isinstance(code, bytes):
                code = code.decode('utf-8')
            code_str = str(code).upper()
            meta = self.get_room_meta(code_str)
            if meta is None:
                self._unindex_room(c, code_str)
                continue
            rooms.append(meta)
        return rooms

    def count_rooms_hosted_by(self, user_id: int) -> int:
        uid = int(user_id)
        return sum(1 for r in self.list_active_rooms() if r.get('host_id') == uid)

    # --- Active Room Tracking ---
    def set_user_active_room(self, user_id: int, code: str):
        c = self._get_client()
        c.set(self._k_active_room(user_id), code.upper(), ex=ROOM_TTL_SECONDS)

    def get_user_active_room(self, user_id: int) -> Optional[str]:
        c = self._get_client()
        return c.get(self._k_active_room(user_id))

    def clear_user_active_room(self, user_id: int, expected_code: Optional[str] = None):
        c = self._get_client()
        if expected_code:
            current = c.get(self._k_active_room(user_id))
            if current and current.upper() != expected_code.upper():
                return
        c.delete(self._k_active_room(user_id))

    # --- Members ---
    def add_member(self, code: str, member: dict):
        code = code.upper()
        c = self._get_client()
        uid = str(int(member['user_id']))
        payload = {
            'user_id': int(member['user_id']),
            'username': str(member.get('username', '')),
            'avatar': str(member.get('avatar', '') or ''),
            'joined_at': int(member.get('joined_at') or now_ms()),
            'voice_active': bool(member.get('voice_active', False)),
            'is_muted': bool(member.get('is_muted', False)),
        }
        c.hset(self._k_members(code), uid, json.dumps(payload))
        c.expire(self._k_members(code), ROOM_TTL_SECONDS)
        self.set_user_active_room(int(member['user_id']), code)
        return payload

    def update_member(self, code: str, user_id: int, **updates) -> Optional[dict]:
        code = code.upper()
        c = self._get_client()
        raw = c.hget(self._k_members(code), str(int(user_id)))
        if not raw:
            return None
        data = json.loads(raw)
        data.update(updates)
        c.hset(self._k_members(code), str(int(user_id)), json.dumps(data))
        c.expire(self._k_members(code), ROOM_TTL_SECONDS)
        return data

    def remove_member(self, code: str, user_id: int):
        code = code.upper()
        c = self._get_client()
        c.hdel(self._k_members(code), str(int(user_id)))
        c.srem(self._k_voice(code), str(int(user_id)))
        self.clear_user_active_room(user_id, expected_code=code)

    def get_member(self, code: str, user_id: int) -> Optional[dict]:
        c = self._get_client()
        raw = c.hget(self._k_members(code), str(int(user_id)))
        return json.loads(raw) if raw else None

    def get_members(self, code: str) -> list[dict]:
        c = self._get_client()
        raw_map = c.hgetall(self._k_members(code))
        members = []
        for val in raw_map.values():
            try:
                members.append(json.loads(val))
            except (ValueError, TypeError):
                continue
        members.sort(key=lambda m: int(m.get('joined_at', 0)))
        return members

    def member_count(self, code: str) -> int:
        c = self._get_client()
        return c.hlen(self._k_members(code))

    # --- Voice Peers ---
    def join_voice(self, code: str, user_id: int, max_speakers: int) -> tuple[bool, list[int]]:
        code = code.upper()
        c = self._get_client()
        key = self._k_voice(code)
        uid_str = str(int(user_id))
        if not c.sismember(key, uid_str):
            if c.scard(key) >= int(max_speakers):
                return False, self.get_voice_peers(code)
            c.sadd(key, uid_str)
            c.expire(key, ROOM_TTL_SECONDS)
        self.update_member(code, user_id, voice_active=True)
        return True, self.get_voice_peers(code)

    def leave_voice(self, code: str, user_id: int) -> list[int]:
        code = code.upper()
        c = self._get_client()
        c.srem(self._k_voice(code), str(int(user_id)))
        self.update_member(code, user_id, voice_active=False)
        return self.get_voice_peers(code)

    def clear_non_host_voice(self, code: str, keep_ids: set[int]) -> list[int]:
        code = code.upper()
        peers = self.get_voice_peers(code)
        for uid in peers:
            if uid not in keep_ids:
                self.leave_voice(code, uid)
        return self.get_voice_peers(code)

    def get_voice_peers(self, code: str) -> list[int]:
        c = self._get_client()
        return sorted(int(x) for x in c.smembers(self._k_voice(code)))

    # --- Ephemeral Chat (Zero-DB, LTRIM 60) ---
    def append_chat_message(self, code: str, msg: dict, max_len: int = MAX_RECENT_CHAT) -> dict:
        code = code.upper()
        c = self._get_client()
        key = self._k_chat(code)
        c.rpush(key, json.dumps(msg))
        c.ltrim(key, -int(max_len), -1)
        c.expire(key, ROOM_TTL_SECONDS)
        return msg

    def get_recent_chat(self, code: str) -> list[dict]:
        c = self._get_client()
        items = c.lrange(self._k_chat(code), 0, -1)
        out = []
        for raw in items:
            try:
                out.append(json.loads(raw))
            except (ValueError, TypeError):
                continue
        return out

    def purge_user_messages(self, code: str, user_id: int) -> int:
        code = code.upper()
        c = self._get_client()
        key = self._k_chat(code)
        items = self.get_recent_chat(code)
        uid = int(user_id)
        kept = [m for m in items if int(m.get('user_id', -1)) != uid]
        removed = len(items) - len(kept)
        if removed > 0:
            c.delete(key)
            if kept:
                c.rpush(key, *[json.dumps(m) for m in kept])
                c.expire(key, ROOM_TTL_SECONDS)
        return removed

    def delete_message(self, code: str, msg_id: str) -> bool:
        code = code.upper()
        c = self._get_client()
        key = self._k_chat(code)
        items = self.get_recent_chat(code)
        kept = [m for m in items if str(m.get('id')) != str(msg_id)]
        if len(kept) == len(items):
            return False
        c.delete(key)
        if kept:
            c.rpush(key, *[json.dumps(m) for m in kept])
            c.expire(key, ROOM_TTL_SECONDS)
        return True

    # --- Room Access & Password Protection (Zero-DB) ---
    def grant_room_access(self, code: str, user_id: int, ttl: int = ROOM_ACCESS_TTL_SECONDS) -> str:
        """
        Store a verified room access token for user after passing password check.
        """
        token = secrets.token_urlsafe(32)
        c = self._get_client()
        key = self._k_room_access(code, user_id)
        c.set(key, token, ex=ttl)
        return token

    def verify_room_access(self, code: str, user_id: int, token: Optional[str] = None) -> bool:
        """
        Check if user has valid access to a password-protected room.
        If token is provided, checks equality.
        """
        if not user_id:
            return False
        c = self._get_client()
        key = self._k_room_access(code, user_id)
        saved = c.get(key)
        if not saved:
            return False
        if token and saved != str(token):
            return False
        return True

    def revoke_room_access(self, code: str, user_id: int):
        c = self._get_client()
        c.delete(self._k_room_access(code, user_id))

    def record_password_attempt(
        self,
        code: str,
        key_id: str,
        max_attempts: int = 5,
        window_seconds: int = 60,
    ) -> tuple[bool, int]:
        """
        Tracks failed password attempts per (room_code, ip_or_user_id).
        Returns: (allowed, remaining_attempts_or_retry_after).
        """
        c = self._get_client()
        key = self._k_pw_rate_limit(code, key_id)
        pipe = c.pipeline()
        pipe.incr(key)
        pipe.ttl(key)
        count, current_ttl = pipe.execute()
        if count == 1 or current_ttl == -1:
            c.expire(key, window_seconds)
            current_ttl = window_seconds
        if count > max_attempts:
            retry_after = max(1, int(current_ttl) if current_ttl and current_ttl > 0 else window_seconds)
            return False, retry_after
        remaining = max(0, max_attempts - count)
        return True, remaining

    def reset_password_attempts(self, code: str, key_id: Optional[str] = None):
        c = self._get_client()
        if key_id:
            c.delete(self._k_pw_rate_limit(code, str(key_id)))
            c.delete(self._k_pw_rate_limit(code, f"{key_id}_127.0.0.1"))
        for k in c.keys(f"wt:room:{code}:pw_attempts:*"):
            c.delete(k)

    # --- 15s Empty Room Lifecycle Tracking ---
    def mark_room_empty_at(self, code: str) -> float:
        c = self._get_client()
        ts = time.time()
        c.set(self._k_room_empty_at(code), str(ts), ex=45)
        return ts

    def clear_room_empty_at(self, code: str):
        c = self._get_client()
        c.delete(self._k_room_empty_at(code))

    def get_room_empty_at(self, code: str) -> Optional[float]:
        c = self._get_client()
        val = c.get(self._k_room_empty_at(code))
        if val is None:
            return None
        try:
            return float(val)
        except (ValueError, TypeError):
            return None

    # --- Invites (TTL 24h, max 20) ---
    def add_invite(self, target_user_id: int, invite: dict) -> dict:
        c = self._get_client()
        key = self._k_invites(target_user_id)
        existing = self.get_invites(target_user_id)
        # Deduplicate same room invite
        room_code = str(invite.get('room_code', '')).upper()
        filtered = [inv for inv in existing if str(inv.get('room_code', '')).upper() != room_code]
        filtered.insert(0, invite)
        filtered = filtered[:MAX_USER_INVITES]
        c.delete(key)
        if filtered:
            c.rpush(key, *[json.dumps(inv) for inv in filtered])
            c.expire(key, INVITE_TTL_SECONDS)
        return invite

    def get_invites(self, user_id: int) -> list[dict]:
        c = self._get_client()
        items = c.lrange(self._k_invites(user_id), 0, -1)
        out = []
        for raw in items:
            try:
                out.append(json.loads(raw))
            except (ValueError, TypeError):
                continue
        return out

    def delete_invite(self, user_id: int, invite_id: str) -> bool:
        c = self._get_client()
        key = self._k_invites(user_id)
        items = self.get_invites(user_id)
        kept = [inv for inv in items if str(inv.get('id')) != str(invite_id)]
        if len(kept) == len(items):
            return False
        c.delete(key)
        if kept:
            c.rpush(key, *[json.dumps(inv) for inv in kept])
            c.expire(key, INVITE_TTL_SECONDS)
        return True

    # --- Moderation Cache ---
    def set_user_moderation_cache(self, user_id: int, moderations: dict[str, dict]):
        c = self._get_client()
        key = self._k_mod(user_id)
        c.delete(key)
        if moderations:
            mapping = {action: json.dumps(info) for action, info in moderations.items()}
            c.hset(key, mapping=mapping)
            c.expire(key, 3600)

    def get_user_moderation_cache(self, user_id: int) -> Optional[dict[str, dict]]:
        c = self._get_client()
        key = self._k_mod(user_id)
        if not c.exists(key):
            return None
        raw = c.hgetall(key)
        out = {}
        for k, v in raw.items():
            try:
                out[k] = json.loads(v)
            except (ValueError, TypeError):
                continue
        return out

    def clear_user_moderation_cache(self, user_id: int):
        c = self._get_client()
        c.delete(self._k_mod(user_id))

    # --- Settings Cache ---
    def get_cached_settings(self) -> Optional[dict]:
        c = self._get_client()
        raw = c.get(self._k_settings_cache())
        if not raw:
            return None
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return None

    def set_cached_settings(self, data: dict, ttl: int = 60):
        c = self._get_client()
        c.set(self._k_settings_cache(), json.dumps(data), ex=ttl)

    def clear_cached_settings(self):
        c = self._get_client()
        c.delete(self._k_settings_cache())

    # --- Rate Limiting ---
    def check_rate_limit(
        self,
        rl_type: str,
        code: str,
        user_id: int,
        limit: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        """
        Fixed-window counter in Redis using an atomic pipeline for incr + ttl/expire.
        Returns `(allowed, retry_after_seconds)`.
        """
        if limit <= 0 or window_seconds <= 0:
            return True, 0
        c = self._get_client()
        key = self._k_ratelimit(rl_type, code, user_id)
        win = int(window_seconds)
        pipe = c.pipeline()
        pipe.incr(key)
        pipe.ttl(key)
        count, current_ttl = pipe.execute()
        if count == 1 or current_ttl == -1:
            c.expire(key, win)
            current_ttl = win
        if count > limit:
            retry = max(1, int(current_ttl) if current_ttl and current_ttl > 0 else win)
            return False, retry
        return True, 0


store = WatchRedisStore()
