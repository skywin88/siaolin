import hashlib
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core.models import (
    Episode,
    EpisodeDailyStats,
    Movie,
    MovieDailyStats,
    MovieHourlyStats,
    TrafficDimensionDaily,
)
from core.services.redis_lua_scripts import (
    BUFFER_VIEW_LUA_SCRIPT,
    HEARTBEAT_LUA_SCRIPT,
    POP_BUFFERED_VIEWS_LUA_SCRIPT,
)

logger = logging.getLogger(__name__)

# Redis Direct Client (lazy-loaded if REDIS_URL is configured, with retry cooldown)
_REDIS_CLIENT = None
_REDIS_RETRY_AFTER = 0.0
_REDIS_RETRY_COOLDOWN_SEC = 30.0
_SLOT_SECONDS = 60

# Múi giờ chuẩn Việt Nam (GMT+7)
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

_ISO_COUNTRY_RE = re.compile(r'^[A-Z]{2}$')


def get_vn_now():
    """Lấy thời gian hiện tại theo múi giờ chuẩn Việt Nam (Asia/Ho_Chi_Minh)."""
    return timezone.now().astimezone(VN_TZ)


def get_vn_date_str(dt=None):
    """Lấy chuỗi ngày YYYY-MM-DD theo giờ Việt Nam."""
    if dt is None:
        return get_vn_now().strftime("%Y-%m-%d")
    if hasattr(dt, 'astimezone'):
        return dt.astimezone(VN_TZ).strftime("%Y-%m-%d")
    if hasattr(dt, 'strftime'):
        return dt.strftime("%Y-%m-%d")
    return str(dt)


def get_vn_hour(dt=None):
    """Lấy giờ hiện tại 0..23 theo giờ Việt Nam."""
    if dt is None:
        return get_vn_now().hour
    if hasattr(dt, 'astimezone'):
        return dt.astimezone(VN_TZ).hour
    if hasattr(dt, 'hour'):
        return dt.hour
    return 0


def _set_fixed_expire_48h(r, key: str, ttl_seconds: int = 172800):
    """
    Khắc phục lỗi Rolling TTL: Gán EXPIRE 48 giờ dứt khoát tính từ đầu ngày, không gia hạn liên tục.
    Chỉ set EXPIRE khi key chưa có thời hạn (ttl == -1) hoặc qua cờ nx=True (Redis 7+).
    Hỗ trợ cả Redis client trực tiếp lẫn Redis pipeline object mà không tốn RTT phụ.
    """
    try:
        if r:
            try:
                # Redis 7+ native EXPIRE ... NX (chỉ gán TTL khi key chưa có thời hạn)
                r.expire(key, ttl_seconds, nx=True)
            except (TypeError, Exception):
                if hasattr(r, 'ttl') and r.ttl(key) == -1:
                    r.expire(key, ttl_seconds)
    except Exception as exc:
        logger.debug("Failed setting fixed TTL on Redis key '%s': %s", key, exc)


def parse_user_agent_dimensions(user_agent: str, client_hint_device: str = ''):
    """Phân loại thiết bị, hệ điều hành và trình duyệt từ User-Agent."""
    ua = (user_agent or '').lower()
    hint_dev = str(client_hint_device or '').strip().lower()

    # Phân loại thiết bị
    if hint_dev in ('mobile', 'tablet', 'desktop', 'smart_tv'):
        device = hint_dev
    elif any(k in ua for k in ['smart-tv', 'smarttv', 'googletv', 'appletv', 'hbbtv', 'netcast', 'viera', 'tizen', 'webos']):
        device = 'smart_tv'
    elif any(k in ua for k in ['ipad', 'tablet', 'playbook', 'silk']):
        device = 'tablet'
    elif any(k in ua for k in ['mobile', 'android', 'iphone', 'ipod', 'blackberry', 'iemobile', 'opera mini']):
        device = 'mobile'
    else:
        device = 'desktop'

    # Phân loại hệ điều hành
    if 'windows' in ua:
        os_name = 'Windows'
    elif 'android' in ua:
        os_name = 'Android'
    elif 'iphone' in ua or 'ipad' in ua or 'ios' in ua:
        os_name = 'iOS'
    elif 'mac os' in ua or 'macintosh' in ua:
        os_name = 'macOS'
    elif 'linux' in ua:
        os_name = 'Linux'
    elif 'tizen' in ua or 'webos' in ua:
        os_name = 'SmartTV OS'
    else:
        os_name = 'Other'

    # Phân loại trình duyệt
    if 'edg/' in ua or 'edge/' in ua:
        browser = 'Edge'
    elif 'opr/' in ua or 'opera' in ua:
        browser = 'Opera'
    elif 'firefox' in ua or 'fxios' in ua:
        browser = 'Firefox'
    elif 'chrome' in ua or 'crios' in ua:
        browser = 'Chrome'
    elif 'safari' in ua:
        browser = 'Safari'
    else:
        browser = 'Other'

    return {
        'device': device,
        'os': os_name,
        'browser': browser,
    }


def _get_redis_connection():
    global _REDIS_CLIENT, _REDIS_RETRY_AFTER
    if _REDIS_CLIENT is not None and _REDIS_CLIENT is not False:
        return _REDIS_CLIENT
    now_mono = time.monotonic()
    if _REDIS_CLIENT is False and now_mono < _REDIS_RETRY_AFTER:
        return None
    redis_url = (
        getattr(settings, 'REDIS_CORE_URL', None)
        or os.environ.get('REDIS_CORE_URL')
        or getattr(settings, 'REDIS_URL', '')
    )
    if redis_url:
        try:
            import redis
            client = redis.from_url(redis_url, decode_responses=True, socket_timeout=1.0)
            client.ping()
            _REDIS_CLIENT = client
            _REDIS_RETRY_AFTER = 0.0
            return _REDIS_CLIENT
        except Exception as exc:
            logger.warning("Không thể kết nối trực tiếp Redis: %s. Chuyển sang Django cache fallback.", exc)
            _REDIS_CLIENT = False
            _REDIS_RETRY_AFTER = now_mono + _REDIS_RETRY_COOLDOWN_SEC
    return None


def _safe_incr(key: str, delta: int = 1, timeout: int = 86400) -> int:
    """Increment cache key O(1) an toàn không bị quăng ValueError nếu key chưa tồn tại."""
    if cache.add(key, delta, timeout=timeout):
        return delta
    try:
        val = cache.incr(key, delta)
        if isinstance(val, int):
            return val
        curr = int(cache.get(key) or 0) + delta
        cache.set(key, max(0, curr), timeout=timeout)
        return max(0, curr)
    except Exception:
        curr = int(cache.get(key) or 0) + delta
        cache.set(key, max(0, curr), timeout=timeout)
        return max(0, curr)


class TelemetryEngine:
    """
    Hệ thống đo lường thời gian thực (Real-time Telemetry) phân tán chuẩn 1,000,000 CCU:
    - Độ phức tạp O(1) cho cả đọc và ghi (Time-Slotted Bucket Counters + Atomic Deduplication).
    - Zero synchronous DB flushes inside HTTP request handlers (100% delegated to Celery Beat).
    - Strict dimension allowlists & cardinality caps (anti-DoS).
    - Batched prefetch + bulk_create / bulk_update rollup in short transactions.
    """

    ALLOWED_DEVICES = frozenset({'desktop', 'mobile', 'tablet', 'smart_tv', 'other'})
    ALLOWED_OS = frozenset({'Windows', 'Android', 'iOS', 'macOS', 'Linux', 'SmartTV OS', 'Other'})
    ALLOWED_BROWSERS = frozenset({'Chrome', 'Safari', 'Firefox', 'Edge', 'Opera', 'Other'})
    ALLOWED_DIMENSION_TYPES = frozenset({'device', 'os', 'browser', 'country'})

    _OS_CANONICAL_MAP = {item.lower(): item for item in ALLOWED_OS}
    _BROWSER_CANONICAL_MAP = {item.lower(): item for item in ALLOWED_BROWSERS}

    MAX_FALLBACK_UV_SET_SIZE = 10000
    MIN_EPISODE_NUMBER = 1
    MAX_EPISODE_NUMBER = 5000
    MIN_DURATION_SECONDS = 0
    MAX_DURATION_SECONDS = 14400

    @classmethod
    def sanitize_device(cls, raw_value: str, fallback: str = 'other') -> str:
        val = str(raw_value or '').strip().lower()
        if not val:
            fb = str(fallback or '').strip().lower()
            return fb if fb in cls.ALLOWED_DEVICES else 'other'
        return val if val in cls.ALLOWED_DEVICES else 'other'

    @classmethod
    def sanitize_os(cls, raw_value: str, fallback: str = 'Other') -> str:
        val = str(raw_value or '').strip()
        if not val:
            fb = cls._OS_CANONICAL_MAP.get(str(fallback or '').strip().lower())
            return fb or 'Other'
        return cls._OS_CANONICAL_MAP.get(val.lower(), 'Other')

    @classmethod
    def sanitize_browser(cls, raw_value: str, fallback: str = 'Other') -> str:
        val = str(raw_value or '').strip()
        if not val:
            fb = cls._BROWSER_CANONICAL_MAP.get(str(fallback or '').strip().lower())
            return fb or 'Other'
        return cls._BROWSER_CANONICAL_MAP.get(val.lower(), 'Other')

    @classmethod
    def sanitize_country(cls, raw_value: str) -> str:
        val = str(raw_value or '').strip().upper()
        if _ISO_COUNTRY_RE.fullmatch(val):
            return val
        return 'VN'

    @classmethod
    def sanitize_dimension(cls, dim_type: str, dim_val: str) -> tuple[str, str]:
        dt = str(dim_type or '').strip().lower()
        if dt == 'device':
            return 'device', cls.sanitize_device(dim_val)
        if dt == 'os':
            return 'os', cls.sanitize_os(dim_val)
        if dt == 'browser':
            return 'browser', cls.sanitize_browser(dim_val)
        if dt == 'country':
            return 'country', cls.sanitize_country(dim_val)
        return '', ''

    @classmethod
    def clamp_episode_number(cls, raw_ep) -> int:
        try:
            ep = int(raw_ep)
        except (TypeError, ValueError):
            return cls.MIN_EPISODE_NUMBER
        return max(cls.MIN_EPISODE_NUMBER, min(cls.MAX_EPISODE_NUMBER, ep))

    @classmethod
    def clamp_duration_seconds(cls, raw_dur) -> int:
        try:
            dur = int(raw_dur)
        except (TypeError, ValueError):
            return 0
        return max(cls.MIN_DURATION_SECONDS, min(cls.MAX_DURATION_SECONDS, dur))

    @classmethod
    def record_unique_visitor(
        cls,
        fingerprint: str,
        movie_id: str = '',
        episode_number: int = 1,
        dimension_type: str = '',
        dimension_value: str = '',
        date_str: str = '',
        pipe=None,
    ) -> int:
        """
        Sử dụng Redis HyperLogLog (PFADD analytics:uv:day:{YYYY-MM-DD} {fingerprint})
        để đếm khán giả duy nhất (UV) siêu nhẹ (12KB RAM).
        Hỗ trợ Redis pipeline để batch nhiều PFADD trong 1 RTT.
        Fallback Django cache giới hạn tối đa 10,000 phần tử.
        """
        if not fingerprint:
            return 0
        if not date_str:
            date_str = get_vn_date_str()

        ep_num = cls.clamp_episode_number(episode_number) if episode_number else 0
        safe_dim_type, safe_dim_val = (
            cls.sanitize_dimension(dimension_type, dimension_value)
            if (dimension_type and dimension_value)
            else ('', '')
        )

        target = pipe or _get_redis_connection()
        if target:
            try:
                g_key = f"analytics:uv:day:{date_str}"
                target.pfadd(g_key, fingerprint)
                _set_fixed_expire_48h(target, g_key)

                if movie_id:
                    m_key = f"analytics:uv:movie:{movie_id}:{date_str}"
                    target.pfadd(m_key, fingerprint)
                    _set_fixed_expire_48h(target, m_key)

                    if ep_num:
                        ep_key = f"analytics:uv:ep:{movie_id}:{ep_num}:{date_str}"
                        target.pfadd(ep_key, fingerprint)
                        _set_fixed_expire_48h(target, ep_key)

                if safe_dim_type and safe_dim_val:
                    dim_key = f"analytics:uv:dim:{safe_dim_type}:{safe_dim_val}:{date_str}"
                    target.pfadd(dim_key, fingerprint)
                    _set_fixed_expire_48h(target, dim_key)

                return 1
            except Exception as exc:
                if pipe is None:
                    logger.warning("Lỗi Redis HyperLogLog: %s", exc)
                else:
                    raise

        # Fallback Django cache (capped strictly at MAX_FALLBACK_UV_SET_SIZE = 10,000)
        cache_key = f"analytics_uv_set_{date_str}"
        uv_set = cache.get(cache_key) or set()
        if isinstance(uv_set, set) and fingerprint not in uv_set and len(uv_set) < cls.MAX_FALLBACK_UV_SET_SIZE:
            uv_set.add(fingerprint)
            cache.set(cache_key, uv_set, timeout=172800)

        if movie_id:
            m_cache_key = f"analytics_uv_movie_{movie_id}_{date_str}"
            m_uv_set = cache.get(m_cache_key) or set()
            if isinstance(m_uv_set, set) and fingerprint not in m_uv_set and len(m_uv_set) < cls.MAX_FALLBACK_UV_SET_SIZE:
                m_uv_set.add(fingerprint)
                cache.set(m_cache_key, m_uv_set, timeout=172800)
        return 1

    @classmethod
    def get_unique_viewers_count(cls, date_str: str = '', movie_id: str = '') -> int:
        """Đọc tổng khán giả duy nhất (UV) trong ngày từ Redis HyperLogLog (PFCOUNT)."""
        if not date_str:
            date_str = get_vn_date_str()
        r = _get_redis_connection()
        if r:
            try:
                key = f"analytics:uv:movie:{movie_id}:{date_str}" if movie_id else f"analytics:uv:day:{date_str}"
                return int(r.pfcount(key) or 0)
            except Exception as exc:
                logger.warning("Lỗi đọc pfcount: %s", exc)
        if movie_id:
            uv_set = cache.get(f"analytics_uv_movie_{movie_id}_{date_str}")
        else:
            uv_set = cache.get(f"analytics_uv_set_{date_str}")
        return len(uv_set) if isinstance(uv_set, (set, list)) else 0

    @classmethod
    def record_video_milestone(
        cls,
        movie_id: str,
        milestone: int,
        session_id: str = '',
        date_str: str = '',
        pipe=None,
    ) -> dict:
        """
        Đếm các mốc Video Milestones (0%, 25%, 50%, 75%, 90%, 100%) vào Redis Hash.
        Chống lặp trên cùng 1 session để tránh tình trạng người dùng tua đi tua lại.
        Hỗ trợ Redis pipeline để batch ghi nhận trong 1 RTT.
        """
        if not movie_id or milestone not in (0, 25, 50, 75, 90, 100):
            return {'recorded': False, 'reason': 'invalid_args'}
        if not date_str:
            date_str = get_vn_date_str()
        mid = str(movie_id).strip()

        lock_key = f"analytics:ms_seen:{session_id}:{mid}:{milestone}" if session_id else ""
        target = pipe or _get_redis_connection()
        if target:
            try:
                if pipe is not None:
                    if lock_key:
                        target.set(lock_key, "1", nx=True, ex=86400)
                    hkey = f"analytics:milestones:{mid}:{date_str}"
                    target.hincrby(hkey, str(milestone), 1)
                    _set_fixed_expire_48h(target, hkey, 172800)
                    target.sadd(f"analytics:active_movies:{date_str}", mid)
                    _set_fixed_expire_48h(target, f"analytics:active_movies:{date_str}", 172800)
                    return {'recorded': True, 'milestone': milestone}
                else:
                    if lock_key:
                        if not target.set(lock_key, "1", nx=True, ex=86400):
                            return {'recorded': False, 'reason': 'already_recorded'}
                    hkey = f"analytics:milestones:{mid}:{date_str}"
                    target.hincrby(hkey, str(milestone), 1)
                    _set_fixed_expire_48h(target, hkey, 172800)
                    target.sadd(f"analytics:active_movies:{date_str}", mid)
                    _set_fixed_expire_48h(target, f"analytics:active_movies:{date_str}", 172800)
                    return {'recorded': True, 'milestone': milestone}
            except Exception as exc:
                if pipe is None:
                    logger.warning("Lỗi Redis video milestone: %s", exc)
                else:
                    raise

        # Fallback Django cache
        if lock_key and not cache.add(lock_key, True, timeout=86400):
            return {'recorded': False, 'reason': 'already_recorded'}
        hkey = f"analytics_milestones_{mid}_{date_str}"
        m_dict = cache.get(hkey) or {}
        if not isinstance(m_dict, dict):
            m_dict = {}
        m_dict[str(milestone)] = int(m_dict.get(str(milestone), 0)) + 1
        cache.set(hkey, m_dict, timeout=172800)

        act_m = set(cache.get(f"analytics_active_movies_{date_str}") or [])
        if mid not in act_m:
            act_m.add(mid)
            cache.set(f"analytics_active_movies_{date_str}", list(act_m), timeout=172800)
        return {'recorded': True, 'milestone': milestone}

    @classmethod
    def record_watch_duration(
        cls,
        movie_id: str,
        duration_seconds: int,
        episode_number: int = 1,
        date_str: str = '',
        pipe=None,
    ) -> int:
        """Tích lũy thời lượng xem video thực tế (tính bằng giây, giới hạn 0..14400)."""
        if not movie_id:
            return 0
        dur = cls.clamp_duration_seconds(duration_seconds)
        if dur <= 0:
            return 0
        if not date_str:
            date_str = get_vn_date_str()
        mid = str(movie_id).strip()
        ep_num = cls.clamp_episode_number(episode_number) if episode_number else 0

        target = pipe or _get_redis_connection()
        if target:
            try:
                m_dur_key = f"analytics:duration:movie:day:{mid}:{date_str}"
                target.incrby(m_dur_key, dur)
                _set_fixed_expire_48h(target, m_dur_key, 172800)

                g_dur_key = f"analytics:duration:day:{date_str}"
                target.incrby(g_dur_key, dur)
                _set_fixed_expire_48h(target, g_dur_key, 172800)

                if ep_num:
                    ep_dur_key = f"analytics:duration:ep:day:{mid}:{ep_num}:{date_str}"
                    target.incrby(ep_dur_key, dur)
                    _set_fixed_expire_48h(target, ep_dur_key, 172800)
                    target.sadd(f"analytics:active_episodes:{date_str}", f"{mid}:{ep_num}")
                    _set_fixed_expire_48h(target, f"analytics:active_episodes:{date_str}", 172800)

                target.sadd(f"analytics:active_movies:{date_str}", mid)
                _set_fixed_expire_48h(target, f"analytics:active_movies:{date_str}", 172800)
                return dur
            except Exception as exc:
                if pipe is None:
                    logger.warning("Lỗi Redis record_watch_duration: %s", exc)
                else:
                    raise

        # Fallback cache
        _safe_incr(f"analytics_duration_movie_day_{mid}_{date_str}", dur, timeout=172800)
        _safe_incr(f"analytics_duration_day_{date_str}", dur, timeout=172800)
        if ep_num:
            _safe_incr(f"analytics_duration_ep_day_{mid}_{ep_num}_{date_str}", dur, timeout=172800)
            act_ep = set(cache.get(f"analytics_active_episodes_{date_str}") or [])
            act_ep.add(f"{mid}:{ep_num}")
            cache.set(f"analytics_active_episodes_{date_str}", list(act_ep), timeout=172800)

        act_m = set(cache.get(f"analytics_active_movies_{date_str}") or [])
        if mid not in act_m:
            act_m.add(mid)
            cache.set(f"analytics_active_movies_{date_str}", list(act_m), timeout=172800)
        return dur

    @classmethod
    def update_peak_ccu(cls, movie_id: str = '', ccu_value: int = 0, date_str: str = '', hour: int = None):
        """Cập nhật đỉnh CCU (Peak CCU) của toàn trang và từng phim."""
        if ccu_value <= 0:
            return
        if not date_str:
            date_str = get_vn_date_str()
        if hour is None:
            hour = get_vn_hour()
        r = _get_redis_connection()
        if r:
            try:
                g_key = f"analytics:peak_ccu:day:{date_str}"
                curr_g = int(r.get(g_key) or 0)
                if ccu_value > curr_g:
                    r.set(g_key, ccu_value)
                    _set_fixed_expire_48h(r, g_key, 172800)

                if movie_id:
                    m_key = f"analytics:peak_ccu:movie:day:{movie_id}:{date_str}"
                    curr_m = int(r.get(m_key) or 0)
                    if ccu_value > curr_m:
                        r.set(m_key, ccu_value)
                        _set_fixed_expire_48h(r, m_key, 172800)

                    h_key = f"analytics:peak_ccu:movie:hour:{movie_id}:{date_str}:{hour}"
                    curr_h = int(r.get(h_key) or 0)
                    if ccu_value > curr_h:
                        r.set(h_key, ccu_value)
                        _set_fixed_expire_48h(r, h_key, 172800)
            except Exception as exc:
                logger.debug("Redis update_peak_ccu error: %s", exc)

        # Fallback cache
        g_c_key = f"analytics_peak_ccu_day_{date_str}"
        curr_gc = int(cache.get(g_c_key) or 0)
        if ccu_value > curr_gc:
            cache.set(g_c_key, ccu_value, timeout=172800)
        if movie_id:
            m_c_key = f"analytics_peak_ccu_movie_day_{movie_id}_{date_str}"
            curr_mc = int(cache.get(m_c_key) or 0)
            if ccu_value > curr_mc:
                cache.set(m_c_key, ccu_value, timeout=172800)
            h_c_key = f"analytics_peak_ccu_movie_hour_{movie_id}_{date_str}_{hour}"
            curr_hc = int(cache.get(h_c_key) or 0)
            if ccu_value > curr_hc:
                cache.set(h_c_key, ccu_value, timeout=172800)

    @classmethod
    def get_today_views_count(cls, date_str: str = '') -> int:
        """Lấy tổng lượt phát trong ngày O(1) từ Redis hoặc Cache fallback."""
        if not date_str:
            date_str = get_vn_date_str()
        r = _get_redis_connection()
        if r:
            try:
                val = r.get(f"analytics:views:day:{date_str}")
                if val is not None:
                    return int(val)
                val2 = r.get("views_today_count")
                if val2 is not None:
                    return int(val2)
            except Exception as exc:
                logger.debug("Redis get_today_views_count error: %s", exc)
        return int(cache.get(f"analytics_views_day_{date_str}") or cache.get('views_today_count') or 0)

    @classmethod
    def record_heartbeat(
        cls,
        session_id: str,
        movie_id: str = '',
        bitrate_kbps: int = 2500,
        is_playing: bool = True,
        duration_seconds: int = 0,
    ) -> dict:
        if not session_id:
            session_id = uuid.uuid4().hex
        now_ts = timezone.now().timestamp()
        slot = int(now_ts // _SLOT_SECONDS)
        r = _get_redis_connection()

        clamped_dur = cls.clamp_duration_seconds(duration_seconds)

        if r:
            try:
                seen_key = f"ccu:seen:{slot}:{session_id}"
                slot_key = f"ccu:slot:{slot}"
                if not is_playing:
                    pipe = r.pipeline()
                    pipe.delete(seen_key)
                    pipe.decr(slot_key)
                    pipe.execute()
                    return {'ok': True, 'engine': 'redis_o1_slot', 'session_id': session_id}

                m_seen_key = f"ccu:mseen:{slot}:{movie_id}:{session_id}" if movie_id else ""
                m_slot_key = f"ccu:mslot:{movie_id}:{slot}" if movie_id else ""

                pipe = r.pipeline()
                if clamped_dur > 0 and movie_id:
                    cls.record_watch_duration(movie_id, clamped_dur, pipe=pipe)

                pipe.eval(
                    HEARTBEAT_LUA_SCRIPT,
                    4,
                    seen_key,
                    slot_key,
                    m_seen_key,
                    m_slot_key,
                    120,
                )
                if movie_id:
                    pipe.sadd("telemetry:ccu:active_movies", str(movie_id))
                    pipe.expire("telemetry:ccu:active_movies", 180)

                pipe.execute()
                return {'ok': True, 'engine': 'redis_o1_slot', 'session_id': session_id}
            except Exception as exc:
                logger.error("Lỗi Redis pipelined telemetry heartbeat: %s", exc)

        # === CHẾ ĐỘ O(1) TIME-SLOTTED BUCKETS TRÊN DJANGO CACHE ===
        seen_key = f"ccu_seen_{slot}_{session_id}"
        slot_key = f"telemetry_slot_{slot}"

        if not is_playing:
            if cache.get(seen_key):
                cache.delete(seen_key)
                curr = int(cache.get(slot_key) or 0)
                if curr > 0:
                    cache.set(slot_key, curr - 1, timeout=180)
            return {'ok': True, 'engine': 'django_cache_o1_slot', 'session_id': session_id}

        if cache.add(seen_key, 1, timeout=120):
            _safe_incr(slot_key, 1, timeout=180)

        if movie_id:
            m_seen_key = f"ccu_m_seen_{slot}_{movie_id}_{session_id}"
            if cache.add(m_seen_key, 1, timeout=120):
                _safe_incr(f"movie_ccu_slot_{movie_id}_{slot}", 1, timeout=180)
            active_movs = cache.get("active_movie_ids_set") or set()
            if isinstance(active_movs, set) and str(movie_id) not in active_movs and len(active_movs) < 100:
                active_movs.add(str(movie_id))
                cache.set("active_movie_ids_set", active_movs, timeout=180)

        if clamped_dur > 0 and movie_id:
            try:
                cls.record_watch_duration(movie_id, clamped_dur, pipe=None)
            except Exception as e:
                logger.warning("Fallback record_watch_duration error: %s", e)

        live_ccu = cls.get_live_ccu()
        cls.update_peak_ccu(movie_id=movie_id, ccu_value=live_ccu)

        return {'ok': True, 'engine': 'django_cache_o1_slot', 'session_id': session_id}

    @classmethod
    def get_live_ccu(cls) -> int:
        """Đọc số người xem đồng thời (CCU) với độ phức tạp O(1)."""
        now_ts = timezone.now().timestamp()
        curr_slot = int(now_ts // _SLOT_SECONDS)
        r = _get_redis_connection()

        if r:
            try:
                vals = r.mget([f"ccu:slot:{curr_slot}", f"ccu:slot:{curr_slot - 1}"])
                c1 = max(0, int(vals[0] or 0))
                c2 = max(0, int(vals[1] or 0))
                if c1 > 0 or c2 > 0:
                    return max(c1, c2)
            except Exception as exc:
                logger.error("Lỗi đọc CCU O(1) từ Redis: %s", exc)

        c1 = int(cache.get(f"telemetry_slot_{curr_slot}") or 0)
        c2 = int(cache.get(f"telemetry_slot_{curr_slot - 1}") or 0)
        return max(0, c1, c2)

    @classmethod
    def get_realtime_metrics(cls) -> dict:
        now_ts = timezone.now().timestamp()
        curr_slot = int(now_ts // _SLOT_SECONDS)
        r = _get_redis_connection()

        ccu_count = cls.get_live_ccu()
        ccu_by_movie = []
        movie_counts = {}

        if r:
            try:
                active_movie_ids = list(r.smembers("telemetry:ccu:active_movies") or [])[:50]
                for mid in active_movie_ids:
                    vals = r.mget([f"ccu:mslot:{mid}:{curr_slot}", f"ccu:mslot:{mid}:{curr_slot - 1}"])
                    m_count = max(int(vals[0] or 0), int(vals[1] or 0))
                    if m_count > 0:
                        movie_counts[str(mid)] = m_count
                    else:
                        r.srem("telemetry:ccu:active_movies", mid)
            except Exception as exc:
                logger.error("Lỗi đọc Redis movie metrics: %s", exc)

        if not movie_counts:
            active_movs = cache.get("active_movie_ids_set") or set()
            for mid in list(active_movs)[:50]:
                mc1 = int(cache.get(f"movie_ccu_slot_{mid}_{curr_slot}") or 0)
                mc2 = int(cache.get(f"movie_ccu_slot_{mid}_{curr_slot - 1}") or 0)
                total_m = max(mc1, mc2)
                if total_m > 0:
                    movie_counts[str(mid)] = total_m

        if movie_counts:
            top_mids = sorted(movie_counts.keys(), key=lambda k: movie_counts[k], reverse=True)[:5]
            valid_uuids = []
            slug_mids = []
            for m_key in top_mids:
                try:
                    valid_uuids.append(uuid.UUID(str(m_key)))
                except (ValueError, TypeError, AttributeError):
                    slug_mids.append(str(m_key))

            m_names = {}
            if valid_uuids:
                for m in Movie.objects.filter(_id__in=valid_uuids).only('_id', 'name'):
                    m_names[str(m._id)] = m.name
            if slug_mids:
                for m in Movie.objects.filter(slug__in=slug_mids).only('slug', 'name'):
                    m_names[str(m.slug)] = m.name

            for mid in top_mids:
                ccu_by_movie.append({
                    'movie_id': mid,
                    'name': m_names.get(mid, 'Đang phát sóng'),
                    'viewers': movie_counts[mid],
                })

        bandwidth_mbps = round((ccu_count * 2.5), 2)
        today_views = cls.get_today_views_count()
        bandwidth_gb_today = round(today_views * 0.75 + (bandwidth_mbps * 0.45), 2)

        return {
            'ccu': ccu_count,
            'ccu_by_movie': ccu_by_movie,
            'bandwidth_mbps': bandwidth_mbps,
            'bandwidth_gb_today': bandwidth_gb_today,
            'views_today': today_views,
        }

    @classmethod
    def flush_buffered_views(cls, movie_id: str = None) -> int:
        """
        Đẩy toàn bộ lượt xem đang đệm trong RAM/Redis xuống Database theo lô nguyên tử (F('views') + delta).
        CHỈ được gọi từ Celery Beat (`rollup_realtime_analytics_task` / `flush_redis_views_buffer_task`),
        KHÔNG BAO GIỜ chạy đồng bộ bên trong HTTP view public.
        """
        dirty_key = "telemetry_dirty_view_movies"
        dirty_movies = set(cache.get(dirty_key) or [])
        if movie_id:
            dirty_movies.add(str(movie_id))

        r = _get_redis_connection()
        if r:
            try:
                redis_dirty = r.smembers("telemetry:dirty_view_movies") or []
                for m in redis_dirty:
                    dirty_movies.add(str(m))
            except Exception as exc:
                logger.debug("Redis dirty_view_movies read error: %s", exc)

        if not dirty_movies:
            return 0

        total_flushed = 0
        remaining_dirty = set()

        for mid in dirty_movies:
            mid_str = str(mid).strip()
            if not mid_str:
                continue
            pending_key = f"pending_views_buf_{mid_str}"
            delta = 0
            if r:
                try:
                    delta += int(r.eval(POP_BUFFERED_VIEWS_LUA_SCRIPT, 1, pending_key) or 0)
                    r.srem("telemetry:dirty_view_movies", mid_str)
                except Exception as exc:
                    logger.debug("Redis pop buffered views error for %s: %s", mid_str, exc)
            cached_delta = int(cache.get(pending_key) or 0)
            delta += cached_delta

            if delta > 0:
                try:
                    update_kwargs = {
                        'views': F('views') + delta,
                        'view_total': F('view_total') + delta,
                        'view_day': F('view_day') + delta,
                        'view_week': F('view_week') + delta,
                        'view_month': F('view_month') + delta,
                    }
                    try:
                        uid = uuid.UUID(mid_str)
                        updated_rows = Movie.objects.filter(_id=uid).update(**update_kwargs)
                    except (ValueError, TypeError, AttributeError):
                        updated_rows = Movie.objects.filter(slug=mid_str).update(**update_kwargs)

                    if cached_delta > 0:
                        cache.delete(pending_key)
                    if updated_rows > 0:
                        total_flushed += delta
                except Exception as exc:
                    logger.error("Lỗi flush lượt xem phim %s: %s", mid_str, exc)
                    if cached_delta == 0:
                        _safe_incr(pending_key, delta, timeout=3600)
                    remaining_dirty.add(mid_str)

        if remaining_dirty:
            cache.set(dirty_key, list(remaining_dirty), timeout=86400)
        else:
            cache.delete(dirty_key)

        return total_flushed

    @classmethod
    def _incr_view_counters(
        cls,
        movie_id: str,
        episode_number: int,
        date_str: str,
        hour: int,
        device_type: str,
        os_name: str,
        country: str,
        browser_name: str = '',
        pipe=None,
    ):
        """Tăng các bộ đếm phân tích theo giờ, ngày, tập và các chiều không gian (Dimensions). Hỗ trợ pipelining."""
        target = pipe or _get_redis_connection()
        mid = str(movie_id).strip()
        ep_num = cls.clamp_episode_number(episode_number)
        dev = cls.sanitize_device(device_type)
        os_val = cls.sanitize_os(os_name)
        br_val = cls.sanitize_browser(browser_name)
        ctry = cls.sanitize_country(country)

        if target:
            try:
                g_key = f"analytics:views:day:{date_str}"
                target.incr(g_key)
                _set_fixed_expire_48h(target, g_key)

                md_key = f"analytics:views:movie:day:{mid}:{date_str}"
                target.incr(md_key)
                _set_fixed_expire_48h(target, md_key)

                mh_key = f"analytics:views:movie:hour:{mid}:{date_str}:{hour}"
                target.incr(mh_key)
                _set_fixed_expire_48h(target, mh_key)

                ep_key = f"analytics:views:ep:day:{mid}:{ep_num}:{date_str}"
                target.incr(ep_key)
                _set_fixed_expire_48h(target, ep_key)

                dim_dev_key = f"analytics:views:dim:device:{dev}:{date_str}"
                target.incr(dim_dev_key)
                _set_fixed_expire_48h(target, dim_dev_key)

                dim_os_key = f"analytics:views:dim:os:{os_val}:{date_str}"
                target.incr(dim_os_key)
                _set_fixed_expire_48h(target, dim_os_key)

                dim_br_key = f"analytics:views:dim:browser:{br_val}:{date_str}"
                target.incr(dim_br_key)
                _set_fixed_expire_48h(target, dim_br_key)

                dim_ctry_key = f"analytics:views:dim:country:{ctry}:{date_str}"
                target.incr(dim_ctry_key)
                _set_fixed_expire_48h(target, dim_ctry_key)

                act_m = f"analytics:active_movies:{date_str}"
                target.sadd(act_m, mid)
                _set_fixed_expire_48h(target, act_m)

                act_ep = f"analytics:active_episodes:{date_str}"
                target.sadd(act_ep, f"{mid}:{ep_num}")
                _set_fixed_expire_48h(target, act_ep)

                act_dim = f"analytics:active_dimensions:{date_str}"
                target.sadd(act_dim, f"device:{dev}", f"os:{os_val}", f"browser:{br_val}", f"country:{ctry}")
                _set_fixed_expire_48h(target, act_dim)
                return
            except Exception as exc:
                if pipe is None:
                    logger.warning("Lỗi _incr_view_counters Redis: %s", exc)
                else:
                    raise

        # Fallback Cache
        _safe_incr(f"analytics_views_day_{date_str}", 1, timeout=172800)
        _safe_incr(f"analytics_views_movie_day_{mid}_{date_str}", 1, timeout=172800)
        _safe_incr(f"analytics_views_movie_hour_{mid}_{date_str}_{hour}", 1, timeout=172800)
        _safe_incr(f"analytics_views_movie_hour_{mid}_{date_str}:{hour}", 1, timeout=172800)
        _safe_incr(f"analytics_views_ep_day_{mid}_{ep_num}_{date_str}", 1, timeout=172800)
        _safe_incr(f"analytics_views_dim_device_{dev}_{date_str}", 1, timeout=172800)
        _safe_incr(f"analytics_views_dim_os_{os_val}_{date_str}", 1, timeout=172800)
        _safe_incr(f"analytics_views_dim_browser_{br_val}_{date_str}", 1, timeout=172800)
        _safe_incr(f"analytics_views_dim_country_{ctry}_{date_str}", 1, timeout=172800)

        act_m = set(cache.get(f"analytics_active_movies_{date_str}") or [])
        if mid not in act_m:
            act_m.add(mid)
            cache.set(f"analytics_active_movies_{date_str}", list(act_m), timeout=172800)

        act_ep = set(cache.get(f"analytics_active_episodes_{date_str}") or [])
        ep_token = f"{mid}:{ep_num}"
        if ep_token not in act_ep:
            act_ep.add(ep_token)
            cache.set(f"analytics_active_episodes_{date_str}", list(act_ep), timeout=172800)

        act_dim = set(cache.get(f"analytics_active_dimensions_{date_str}") or [])
        new_dims = {f"device:{dev}", f"os:{os_val}", f"browser:{br_val}", f"country:{ctry}"}
        if not new_dims.issubset(act_dim):
            act_dim.update(new_dims)
            cache.set(f"analytics_active_dimensions_{date_str}", list(act_dim), timeout=172800)

    @classmethod
    def record_view_with_buffer(
        cls,
        movie_id: str,
        client_ip: str = '',
        user_agent: str = '',
        flush_threshold: int = 10,
        episode_number: int = 1,
        device_type: str = '',
        os_name: str = '',
        browser_name: str = '',
        country: str = 'VN',
    ) -> dict:
        """
        Ghi nhận lượt xem phim O(1) hoàn toàn trên Redis/Cache (0 SQL queries trong HTTP handler).
        Việc xả dữ liệu xuống CSDL chỉ do Celery Beat đảm nhận (`rollup_realtime_analytics_task` /
        `flush_redis_views_buffer_task`), chấm dứt hoàn toàn write contention trên SQLite/Postgres.
        Sử dụng Redis pipeline để gom toàn bộ các bộ đếm vào 1 RTT duy nhất.
        """
        if not movie_id:
            return {'counted': False, 'reason': 'missing_movie_id'}

        mid = str(movie_id).strip()
        if not mid:
            return {'counted': False, 'reason': 'missing_movie_id'}

        ua = user_agent or ''
        bot_keywords = ['bot', 'crawl', 'spider', 'slurp', 'mediapartners', 'lighthouse', 'headless']
        if ua and any(b in ua.lower() for b in bot_keywords):
            return {'counted': False, 'reason': 'bot_detected'}

        lock_key = ''
        if client_ip or user_agent:
            fingerprint = hashlib.sha256(f"{client_ip}_{ua}_{mid}".encode('utf-8')).hexdigest()
            lock_key = f"view_lock_{fingerprint}"

        pending_key = f"pending_views_buf_{mid}"
        dirty_key = "telemetry_dirty_view_movies"

        counted = False
        buffered_count = 0

        r = _get_redis_connection()
        if r:
            try:
                res = int(r.eval(
                    BUFFER_VIEW_LUA_SCRIPT,
                    4,
                    lock_key,
                    pending_key,
                    "telemetry:dirty_view_movies",
                    "views_today_count",
                    mid,
                    21600,
                ))
                if res == -1:
                    return {'counted': False, 'reason': 'already_counted_recently'}
                buffered_count = res
                counted = True
            except Exception as exc:
                logger.warning("Lỗi Redis Lua view buffer, fallback sang Django cache: %s", exc)

        if not counted:
            if lock_key:
                if not cache.add(lock_key, True, timeout=21600):
                    return {'counted': False, 'reason': 'already_counted_recently'}

            _safe_incr('views_today_count', 1, timeout=86400)
            buffered_count = _safe_incr(pending_key, 1, timeout=3600)

            dirty_set = set(cache.get(dirty_key) or [])
            if mid not in dirty_set:
                dirty_set.add(mid)
                cache.set(dirty_key, list(dirty_set), timeout=86400)
            counted = True

        # Pipeline GA4 Rollup Ingestion (strictly sanitized against allowlists & caps)
        now_vn = get_vn_now()
        date_str = now_vn.strftime("%Y-%m-%d")
        hour = now_vn.hour

        ep_num = cls.clamp_episode_number(episode_number)
        dims = parse_user_agent_dimensions(ua, client_hint_device=device_type)
        dev = cls.sanitize_device(device_type, fallback=dims['device'])
        os_val = cls.sanitize_os(os_name, fallback=dims['os'])
        browser_val = cls.sanitize_browser(browser_name, fallback=dims['browser'])
        ctry = cls.sanitize_country(country)

        user_fp = hashlib.sha256(f"{client_ip}_{ua}".encode('utf-8')).hexdigest()[:24]

        if r:
            try:
                pipe = r.pipeline()
                cls.record_unique_visitor(
                    fingerprint=user_fp,
                    movie_id=mid,
                    episode_number=ep_num,
                    dimension_type='device',
                    dimension_value=dev,
                    date_str=date_str,
                    pipe=pipe,
                )
                cls.record_unique_visitor(
                    fingerprint=user_fp,
                    dimension_type='os',
                    dimension_value=os_val,
                    date_str=date_str,
                    pipe=pipe,
                )
                cls.record_unique_visitor(
                    fingerprint=user_fp,
                    dimension_type='browser',
                    dimension_value=browser_val,
                    date_str=date_str,
                    pipe=pipe,
                )
                cls.record_video_milestone(mid, milestone=0, session_id=user_fp, date_str=date_str, pipe=pipe)
                cls._incr_view_counters(
                    movie_id=mid,
                    episode_number=ep_num,
                    date_str=date_str,
                    hour=hour,
                    device_type=dev,
                    os_name=os_val,
                    country=ctry,
                    browser_name=browser_val,
                    pipe=pipe,
                )
                pipe.execute()
                return {'counted': True, 'buffered': buffered_count}
            except Exception as exc:
                logger.warning("Lỗi Redis pipelined telemetry ingestion: %s. Chuyển sang fallback cache.", exc)

        cls.record_unique_visitor(
            fingerprint=user_fp,
            movie_id=mid,
            episode_number=ep_num,
            dimension_type='device',
            dimension_value=dev,
            date_str=date_str,
        )
        cls.record_unique_visitor(
            fingerprint=user_fp,
            dimension_type='os',
            dimension_value=os_val,
            date_str=date_str,
        )
        cls.record_unique_visitor(
            fingerprint=user_fp,
            dimension_type='browser',
            dimension_value=browser_val,
            date_str=date_str,
        )

        cls.record_video_milestone(mid, milestone=0, session_id=user_fp, date_str=date_str)
        cls._incr_view_counters(
            movie_id=mid,
            episode_number=ep_num,
            date_str=date_str,
            hour=hour,
            device_type=dev,
            os_name=os_val,
            country=ctry,
            browser_name=browser_val,
        )

        return {'counted': True, 'buffered': buffered_count}

    @classmethod
    def _resolve_movies_batch(cls, raw_keys: set[str]) -> dict[str, Movie]:
        """Resolve UUID and slug movie identifiers in at most 2 bulk SELECT queries."""
        valid_uuids: list[uuid.UUID] = []
        slug_keys: list[str] = []
        for key in raw_keys:
            cleaned = str(key or '').strip()
            if not cleaned:
                continue
            try:
                valid_uuids.append(uuid.UUID(cleaned))
            except (ValueError, TypeError, AttributeError):
                slug_keys.append(cleaned)

        resolved: dict[str, Movie] = {}
        if valid_uuids:
            for m in Movie.objects.filter(_id__in=valid_uuids).only('_id', 'slug'):
                resolved[str(m._id)] = m
                if m.slug:
                    resolved[str(m.slug)] = m
        if slug_keys:
            for m in Movie.objects.filter(slug__in=slug_keys).only('_id', 'slug'):
                resolved[str(m._id)] = m
                if m.slug:
                    resolved[str(m.slug)] = m
        return resolved

    @classmethod
    def rollup_analytics_to_db(cls, target_date_str: str = None) -> dict:
        """
        Dồn toàn bộ chỉ số đệm từ Redis / Cache sang Database theo lô (Batched Prefetch +
        bulk_create / bulk_update trong short transactions):
        - Prefetch 4 bảng thống kê cho `target_date` đúng 4 câu SELECT.
        - Giảm hàng trăm câu `update_or_create` lẻ thành vài lệnh bulk trong transaction ngắn.
        """
        if not target_date_str:
            target_date_str = get_vn_date_str()

        try:
            target_date = datetime.strptime(target_date_str, "%Y-%m-%d").date()
        except Exception:
            target_date = get_vn_now().date()
            target_date_str = target_date.strftime("%Y-%m-%d")

        r = _get_redis_connection()
        now_ts = timezone.now()

        # 1. Thu thập tập active movies, episodes, dimensions từ Redis + Cache
        movie_ids: set[str] = set()
        if r:
            try:
                for m in (r.smembers(f"analytics:active_movies:{target_date_str}") or []):
                    movie_ids.add(str(m))
            except Exception as exc:
                logger.debug("Redis active_movies read error: %s", exc)
        for m in (cache.get(f"analytics_active_movies_{target_date_str}") or []):
            movie_ids.add(str(m))

        active_eps: set[str] = set()
        if r:
            try:
                for ep in (r.smembers(f"analytics:active_episodes:{target_date_str}") or []):
                    active_eps.add(str(ep))
            except Exception as exc:
                logger.debug("Redis active_episodes read error: %s", exc)
        for ep in (cache.get(f"analytics_active_episodes_{target_date_str}") or []):
            active_eps.add(str(ep))

        active_dims: set[str] = set()
        if r:
            try:
                for d in (r.smembers(f"analytics:active_dimensions:{target_date_str}") or []):
                    active_dims.add(str(d))
            except Exception as exc:
                logger.debug("Redis active_dimensions read error: %s", exc)
        for d in (cache.get(f"analytics_active_dimensions_{target_date_str}") or []):
            active_dims.add(str(d))

        # Parse active episodes upfront so we can batch-resolve all Movie & Episode rows
        parsed_eps: list[tuple[str, int]] = []
        ep_movie_keys: set[str] = set()
        ep_numbers: set[int] = set()
        for ep_key in active_eps:
            try:
                parts = ep_key.split(':', 1)
                mid_str = parts[0].strip()
                ep_num = cls.clamp_episode_number(int(parts[1]))
                if mid_str:
                    parsed_eps.append((mid_str, ep_num))
                    ep_movie_keys.add(mid_str)
                    ep_numbers.add(ep_num)
            except Exception:
                continue

        all_movie_lookup_keys = movie_ids | ep_movie_keys
        movies_map = cls._resolve_movies_batch(all_movie_lookup_keys) if all_movie_lookup_keys else {}

        # Batch resolve Episode objects for EpisodeDailyStats
        episodes_map: dict[tuple[uuid.UUID, int], Episode] = {}
        if parsed_eps and movies_map:
            target_movie_pks = {movies_map[mid]._id for mid, _ in parsed_eps if mid in movies_map}
            if target_movie_pks and ep_numbers:
                for ep_obj in Episode.objects.filter(
                    movie_id__in=target_movie_pks,
                    number__in=ep_numbers,
                ).only('_id', 'movie_id', 'number'):
                    key = (ep_obj.movie_id, ep_obj.number)
                    if key not in episodes_map:
                        episodes_map[key] = ep_obj

        # 2. Prefetch existing stats for target_date in EXACTLY 4 queries
        existing_daily = {
            obj.movie_id: obj
            for obj in MovieDailyStats.objects.filter(date=target_date)
        }
        existing_hourly = {
            (obj.movie_id, obj.hour): obj
            for obj in MovieHourlyStats.objects.filter(date=target_date)
        }
        existing_episodes = {
            (obj.movie_id, obj.episode_number): obj
            for obj in EpisodeDailyStats.objects.filter(date=target_date)
        }
        existing_dims = {
            (obj.dimension_type, obj.dimension_value): obj
            for obj in TrafficDimensionDaily.objects.filter(date=target_date)
        }

        # 3. Compute in-memory MovieDailyStats & MovieHourlyStats batches
        current_vn_now = get_vn_now()
        hours_to_check = (
            range(24)
            if target_date < current_vn_now.date()
            else range(current_vn_now.hour + 1)
        )

        # Deduplicate in case both UUID and slug were recorded for the same movie
        daily_payloads: dict[uuid.UUID, tuple[Movie, dict]] = {}
        hourly_payloads: dict[tuple[uuid.UUID, int], tuple[Movie, dict]] = {}

        for mid_str in movie_ids:
            movie = movies_map.get(mid_str)
            if movie is None:
                continue

            d_views = 0
            d_uv = 0
            d_dur = 0
            d_peak = 0
            milestones = {}
            if r:
                try:
                    d_views = int(r.get(f"analytics:views:movie:day:{mid_str}:{target_date_str}") or 0)
                    d_uv = int(r.pfcount(f"analytics:uv:movie:{mid_str}:{target_date_str}") or 0)
                    d_dur = int(r.get(f"analytics:duration:movie:day:{mid_str}:{target_date_str}") or 0)
                    d_peak = int(r.get(f"analytics:peak_ccu:movie:day:{mid_str}:{target_date_str}") or 0)
                    milestones = r.hgetall(f"analytics:milestones:{mid_str}:{target_date_str}") or {}
                except Exception as exc:
                    logger.debug("Redis daily stats read error for %s: %s", mid_str, exc)

            if d_views == 0:
                d_views = int(cache.get(f"analytics_views_movie_day_{mid_str}_{target_date_str}") or 0)
            if d_uv == 0:
                uv_set = cache.get(f"analytics_uv_movie_{mid_str}_{target_date_str}") or set()
                d_uv = len(uv_set) if isinstance(uv_set, (set, list)) else 0
            if d_dur == 0:
                d_dur = int(cache.get(f"analytics_duration_movie_day_{mid_str}_{target_date_str}") or 0)
            if d_peak == 0:
                d_peak = int(cache.get(f"analytics_peak_ccu_movie_day_{mid_str}_{target_date_str}") or 0)
            if not milestones:
                milestones = cache.get(f"analytics_milestones_{mid_str}_{target_date_str}") or {}

            funnel_clean = {k: int(milestones.get(k, 0)) for k in ("0", "25", "50", "75", "90", "100")}
            funnel_clean["0"] = max(funnel_clean.get("0", 0), d_views)

            if movie._id in daily_payloads:
                _, prev = daily_payloads[movie._id]
                d_views = max(prev['views'], d_views)
                d_uv = max(prev['unique_viewers'], d_uv)
                d_dur = max(prev['watch_duration_seconds'], d_dur)
                d_peak = max(prev['peak_ccu'], d_peak)
                for k in ("0", "25", "50", "75", "90", "100"):
                    funnel_clean[k] = max(prev['funnel'].get(k, 0), funnel_clean[k])

            avg_dur = round(d_dur / max(d_views, 1), 2)
            m0 = funnel_clean.get("0", 0) or d_views
            m100 = funnel_clean.get("100", 0)
            completion_rate = round((m100 / max(m0, 1)) * 100, 2)

            daily_payloads[movie._id] = (movie, {
                'views': d_views,
                'unique_viewers': d_uv,
                'watch_duration_seconds': d_dur,
                'avg_watch_duration': avg_dur,
                'completion_rate': completion_rate,
                'peak_ccu': d_peak,
                'funnel': funnel_clean,
                'retention_funnel_json': json.dumps(funnel_clean),
            })

            for h in hours_to_check:
                h_views = 0
                h_peak = 0
                if r:
                    try:
                        h_views = int(r.get(f"analytics:views:movie:hour:{mid_str}:{target_date_str}:{h}") or 0)
                        h_peak = int(r.get(f"analytics:peak_ccu:movie:hour:{mid_str}:{target_date_str}:{h}") or 0)
                    except Exception as exc:
                        logger.debug("Redis hourly stats read error for %s h=%d: %s", mid_str, h, exc)
                if h_views == 0:
                    h_views = int(
                        cache.get(f"analytics_views_movie_hour_{mid_str}_{target_date_str}_{h}")
                        or cache.get(f"analytics_views_movie_hour_{mid_str}_{target_date_str}:{h}")
                        or 0
                    )
                if h_peak == 0:
                    h_peak = int(cache.get(f"analytics_peak_ccu_movie_hour_{mid_str}_{target_date_str}_{h}") or 0)

                if h_views > 0 or h_peak > 0:
                    hk = (movie._id, h)
                    h_uv = min(h_views, d_uv or h_views)
                    if hk in hourly_payloads:
                        _, prev_h = hourly_payloads[hk]
                        h_views = max(prev_h['views'], h_views)
                        h_uv = max(prev_h['unique_viewers'], h_uv)
                        h_peak = max(prev_h['peak_ccu'], h_peak)
                    hourly_payloads[hk] = (movie, {
                        'views': h_views,
                        'unique_viewers': h_uv,
                        'peak_ccu': h_peak,
                    })

        daily_to_create: list[MovieDailyStats] = []
        daily_to_update: list[MovieDailyStats] = []
        for movie_pk, (movie, vals) in daily_payloads.items():
            existing = existing_daily.get(movie_pk)
            if existing is not None:
                existing.views = vals['views']
                existing.unique_viewers = vals['unique_viewers']
                existing.watch_duration_seconds = vals['watch_duration_seconds']
                existing.avg_watch_duration = vals['avg_watch_duration']
                existing.completion_rate = vals['completion_rate']
                existing.peak_ccu = vals['peak_ccu']
                existing.retention_funnel_json = vals['retention_funnel_json']
                existing.updated_at = now_ts
                daily_to_update.append(existing)
            else:
                daily_to_create.append(MovieDailyStats(
                    movie=movie,
                    date=target_date,
                    views=vals['views'],
                    unique_viewers=vals['unique_viewers'],
                    watch_duration_seconds=vals['watch_duration_seconds'],
                    avg_watch_duration=vals['avg_watch_duration'],
                    completion_rate=vals['completion_rate'],
                    peak_ccu=vals['peak_ccu'],
                    retention_funnel_json=vals['retention_funnel_json'],
                ))

        if daily_to_create or daily_to_update:
            with transaction.atomic():
                if daily_to_create:
                    MovieDailyStats.objects.bulk_create(daily_to_create, batch_size=200)
                if daily_to_update:
                    MovieDailyStats.objects.bulk_update(
                        daily_to_update,
                        [
                            'views',
                            'unique_viewers',
                            'watch_duration_seconds',
                            'avg_watch_duration',
                            'completion_rate',
                            'peak_ccu',
                            'retention_funnel_json',
                            'updated_at',
                        ],
                        batch_size=200,
                    )
        daily_count = len(daily_to_create) + len(daily_to_update)

        hourly_to_create: list[MovieHourlyStats] = []
        hourly_to_update: list[MovieHourlyStats] = []
        for (movie_pk, hour_val), (movie, vals) in hourly_payloads.items():
            existing = existing_hourly.get((movie_pk, hour_val))
            if existing is not None:
                existing.views = vals['views']
                existing.unique_viewers = vals['unique_viewers']
                existing.peak_ccu = vals['peak_ccu']
                existing.updated_at = now_ts
                hourly_to_update.append(existing)
            else:
                hourly_to_create.append(MovieHourlyStats(
                    movie=movie,
                    date=target_date,
                    hour=hour_val,
                    views=vals['views'],
                    unique_viewers=vals['unique_viewers'],
                    peak_ccu=vals['peak_ccu'],
                ))

        if hourly_to_create or hourly_to_update:
            with transaction.atomic():
                if hourly_to_create:
                    MovieHourlyStats.objects.bulk_create(hourly_to_create, batch_size=200)
                if hourly_to_update:
                    MovieHourlyStats.objects.bulk_update(
                        hourly_to_update,
                        ['views', 'unique_viewers', 'peak_ccu', 'updated_at'],
                        batch_size=200,
                    )
        hourly_count = len(hourly_to_create) + len(hourly_to_update)

        # 4. Batched EpisodeDailyStats
        ep_payloads: dict[tuple[uuid.UUID, int], tuple[Movie, dict]] = {}
        for mid_str, ep_num in parsed_eps:
            movie = movies_map.get(mid_str)
            if movie is None:
                continue

            ep_views = 0
            ep_uv = 0
            ep_dur = 0
            if r:
                try:
                    ep_views = int(r.get(f"analytics:views:ep:day:{mid_str}:{ep_num}:{target_date_str}") or 0)
                    ep_uv = int(r.pfcount(f"analytics:uv:ep:{mid_str}:{ep_num}:{target_date_str}") or 0)
                    ep_dur = int(r.get(f"analytics:duration:ep:day:{mid_str}:{ep_num}:{target_date_str}") or 0)
                except Exception as exc:
                    logger.debug("Redis episode stats read error for %s ep=%d: %s", mid_str, ep_num, exc)
            if ep_views == 0:
                ep_views = int(cache.get(f"analytics_views_ep_day_{mid_str}_{ep_num}_{target_date_str}") or 0)
            if ep_dur == 0:
                ep_dur = int(cache.get(f"analytics_duration_ep_day_{mid_str}_{ep_num}_{target_date_str}") or 0)
            if ep_uv == 0:
                uv_set = cache.get(f"analytics_uv_ep_{mid_str}_{ep_num}_{target_date_str}") or set()
                ep_uv = len(uv_set) if isinstance(uv_set, (set, list)) else 0

            ek = (movie._id, ep_num)
            if ek in ep_payloads:
                _, prev_e = ep_payloads[ek]
                ep_views = max(prev_e['views'], ep_views)
                ep_uv = max(prev_e['unique_viewers'], ep_uv)
                ep_dur = max(prev_e['watch_duration_seconds'], ep_dur)

            ep_payloads[ek] = (movie, {
                'episode': episodes_map.get(ek),
                'views': ep_views,
                'unique_viewers': ep_uv,
                'watch_duration_seconds': ep_dur,
            })

        ep_to_create: list[EpisodeDailyStats] = []
        ep_to_update: list[EpisodeDailyStats] = []
        for (movie_pk, ep_num), (movie, vals) in ep_payloads.items():
            existing = existing_episodes.get((movie_pk, ep_num))
            if existing is not None:
                existing.episode = vals['episode']
                existing.views = vals['views']
                existing.unique_viewers = vals['unique_viewers']
                existing.watch_duration_seconds = vals['watch_duration_seconds']
                existing.updated_at = now_ts
                ep_to_update.append(existing)
            else:
                ep_to_create.append(EpisodeDailyStats(
                    movie=movie,
                    episode=vals['episode'],
                    episode_number=ep_num,
                    date=target_date,
                    views=vals['views'],
                    unique_viewers=vals['unique_viewers'],
                    watch_duration_seconds=vals['watch_duration_seconds'],
                ))

        if ep_to_create or ep_to_update:
            with transaction.atomic():
                if ep_to_create:
                    EpisodeDailyStats.objects.bulk_create(ep_to_create, batch_size=200)
                if ep_to_update:
                    EpisodeDailyStats.objects.bulk_update(
                        ep_to_update,
                        ['episode', 'views', 'unique_viewers', 'watch_duration_seconds', 'updated_at'],
                        batch_size=200,
                    )
        episode_count = len(ep_to_create) + len(ep_to_update)

        # 5. Batched TrafficDimensionDaily (with allowlist enforcement)
        dim_payloads: dict[tuple[str, str], dict[str, int]] = {}
        for dim_item in active_dims:
            try:
                raw_type, raw_val = dim_item.split(':', 1)
            except ValueError:
                continue

            dim_type, dim_val = cls.sanitize_dimension(raw_type, raw_val)
            if not dim_type or not dim_val:
                continue

            dim_views = 0
            dim_uv = 0
            if r:
                try:
                    dim_views = int(r.get(f"analytics:views:dim:{raw_type}:{raw_val}:{target_date_str}") or 0)
                    dim_uv = int(r.pfcount(f"analytics:uv:dim:{raw_type}:{raw_val}:{target_date_str}") or 0)
                except Exception as exc:
                    logger.debug("Redis dimension stats read error for %s: %s", dim_item, exc)
            if dim_views == 0:
                dim_views = int(cache.get(f"analytics_views_dim_{raw_type}_{raw_val}_{target_date_str}") or 0)
            if dim_uv == 0:
                uv_set = cache.get(f"analytics_uv_dim_{raw_type}_{raw_val}_{target_date_str}") or set()
                dim_uv = len(uv_set) if isinstance(uv_set, (set, list)) else 0

            if dim_views > 0:
                dk = (dim_type, dim_val)
                if dk in dim_payloads:
                    dim_payloads[dk]['views'] = max(dim_payloads[dk]['views'], dim_views)
                    dim_payloads[dk]['unique_viewers'] = max(dim_payloads[dk]['unique_viewers'], dim_uv)
                else:
                    dim_payloads[dk] = {'views': dim_views, 'unique_viewers': dim_uv}

        dim_to_create: list[TrafficDimensionDaily] = []
        dim_to_update: list[TrafficDimensionDaily] = []
        for (dim_type, dim_val), vals in dim_payloads.items():
            existing = existing_dims.get((dim_type, dim_val))
            if existing is not None:
                existing.views = vals['views']
                existing.unique_viewers = vals['unique_viewers']
                existing.updated_at = now_ts
                dim_to_update.append(existing)
            else:
                dim_to_create.append(TrafficDimensionDaily(
                    date=target_date,
                    dimension_type=dim_type,
                    dimension_value=dim_val,
                    views=vals['views'],
                    unique_viewers=vals['unique_viewers'],
                ))

        if dim_to_create or dim_to_update:
            with transaction.atomic():
                if dim_to_create:
                    TrafficDimensionDaily.objects.bulk_create(dim_to_create, batch_size=200)
                if dim_to_update:
                    TrafficDimensionDaily.objects.bulk_update(
                        dim_to_update,
                        ['views', 'unique_viewers', 'updated_at'],
                        batch_size=200,
                    )
        dim_count = len(dim_to_create) + len(dim_to_update)

        # 6. Flush Write-Back view buffer into Movie counters
        cls.flush_buffered_views()

        return {
            'status': 'success',
            'date': target_date_str,
            'daily_stats_updated': daily_count,
            'hourly_stats_updated': hourly_count,
            'episode_stats_updated': episode_count,
            'dimension_stats_updated': dim_count,
        }


# Module-level O(1) helpers for convenience & backward compatibility
def heartbeat_user(session_id: str, movie_id: str = '', is_playing: bool = True, duration_seconds: int = 0) -> dict:
    return TelemetryEngine.record_heartbeat(
        session_id=session_id,
        movie_id=movie_id,
        is_playing=is_playing,
        duration_seconds=duration_seconds,
    )


def get_live_ccu() -> int:
    return TelemetryEngine.get_live_ccu()


def record_movie_view(
    movie_id: str,
    client_ip: str = '',
    user_agent: str = '',
    flush_threshold: int = 100,
    episode_number: int = 1,
    device_type: str = '',
    os_name: str = '',
    browser_name: str = '',
    country: str = 'VN',
) -> dict:
    return TelemetryEngine.record_view_with_buffer(
        movie_id=movie_id,
        client_ip=client_ip,
        user_agent=user_agent,
        flush_threshold=flush_threshold,
        episode_number=episode_number,
        device_type=device_type,
        os_name=os_name,
        browser_name=browser_name,
        country=country,
    )


def flush_buffered_views(movie_id: str = None) -> int:
    return TelemetryEngine.flush_buffered_views(movie_id=movie_id)


def record_unique_visitor(
    fingerprint: str,
    movie_id: str = '',
    episode_number: int = 1,
    dimension_type: str = '',
    dimension_value: str = '',
    date_str: str = '',
) -> int:
    return TelemetryEngine.record_unique_visitor(
        fingerprint=fingerprint,
        movie_id=movie_id,
        episode_number=episode_number,
        dimension_type=dimension_type,
        dimension_value=dimension_value,
        date_str=date_str,
    )


def record_video_milestone(movie_id: str, milestone: int, session_id: str = '', date_str: str = '') -> dict:
    return TelemetryEngine.record_video_milestone(
        movie_id=movie_id,
        milestone=milestone,
        session_id=session_id,
        date_str=date_str,
    )


def record_watch_duration(movie_id: str, duration_seconds: int, episode_number: int = 1, date_str: str = '') -> int:
    return TelemetryEngine.record_watch_duration(
        movie_id=movie_id,
        duration_seconds=duration_seconds,
        episode_number=episode_number,
        date_str=date_str,
    )


def get_today_views_count(date_str: str = '') -> int:
    return TelemetryEngine.get_today_views_count(date_str=date_str)
