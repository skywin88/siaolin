"""
Dynamic Single CDN Rewriter & Deterministic HLS Proxy Token Minting for MeoPhim.

Guarantees:
- Database NEVER stores CDN domains (only raw upstream URLs or relative paths).
- Outgoing responses dynamically rewrite external images & local assets to `cdn_base_url`
  (Admin SystemSetting `cdn_base_url` -> env `NEXT_PUBLIC_CDN_URL` -> env `CDN_PUBLIC_DOMAIN`,
  ignoring placeholder `cdn.yourdomain.com`, degrading cleanly to `""` relative `/px/...` in dev).
- HLS streams use deterministic 6-hour time-bucket HMAC-SHA256 tokens so every viewer
  within a 6-hour window gets the exact same URL for Nginx/CDN edge caching (12h validity).
- Audio track names are strictly normalized into `Vietsub` (1), `Thuyết Minh` (2), or `Lồng Tiếng` (3).
"""

from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import ipaddress
import json
import os
import re
import threading
import time
import unicodedata
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache
from django.dispatch import receiver
from django.test.signals import setting_changed

from core.services.hls_ad_filter import (
    compact_hls_ad_filter_profile,
    normalize_hls_ad_filter_profile,
)

CDN_CONFIG_CACHE_KEY = 'cdn_rewriter_config_v1'
CDN_CONFIG_CACHE_TTL = 300  # 5 minutes

_LOCAL_SETTINGS_LOCK = threading.Lock()
_LOCAL_SETTINGS_MEMO: dict | None = None
_LOCAL_SETTINGS_EXPIRES_AT: float = 0.0
_LOCAL_SETTINGS_TTL: float = 1.0

_LOCAL_NODES_LOCK = threading.Lock()
_LOCAL_NODES_MEMO: tuple[int, dict] | None = None
_LOCAL_NODES_EXPIRES_AT: float = 0.0

_SAFE_NODE_CODE_RE = re.compile(r'^[a-zA-Z0-9._-]{1,64}$')
_BLOCKED_IMAGE_HOSTS = frozenset({
    'localhost',
    '127.0.0.1',
    '0.0.0.0',
    '::1',
    '169.254.169.254',
    'metadata.google.internal',
    'metadata',
})

HLS_TOKEN_BUCKET_SECONDS = 21600  # 6 hours

_CDN_BASE_ORIGIN_RE = re.compile(r'^https?://[a-z0-9.-]+(?::\d+)?$', re.IGNORECASE)

IMAGE_HOST_ALIASES: dict[str, str] = {
    'phimimg.com': 'p1',
    'img.phimapi.com': 'p2',
    'img.ophim.live': 'o1',
    'image.tmdb.org': 't1',
    'img.nguonc.com': 'n1',
    'cdn2.tuoitre.vn': 'c2',
    'images.unsplash.com': 'u1',
}

ALIAS_TO_IMAGE_HOST: dict[str, str] = {
    'p1': 'phimimg.com',
    'p2': 'img.phimapi.com',
    'o1': 'img.ophim.live',
    't1': 'image.tmdb.org',
    'n1': 'img.nguonc.com',
    'c2': 'cdn2.tuoitre.vn',
    'u1': 'images.unsplash.com',
}

BASE_ALLOWED_IMAGE_PROXY_DOMAINS: frozenset[str] = frozenset(IMAGE_HOST_ALIASES.keys()) | frozenset({
    'ophim1.com',
    'img.ophim1.com',
    'ophim17.cc',
    'ophim18.cc',
})

# Static alias for callers that import ALLOWED_IMAGE_PROXY_DOMAINS directly
ALLOWED_IMAGE_PROXY_DOMAINS: frozenset[str] = BASE_ALLOWED_IMAGE_PROXY_DOMAINS

_LOCAL_ASSET_PREFIXES: tuple[str, ...] = (
    '/media/',
    '/branding/',
    '/images/',
    '/static/',
    '/fonts/',
)

_PLACEHOLDER_CDN_HOSTS: tuple[str, ...] = (
    'cdn.yourdomain.com',
    'yourdomain.com',
    'example.com',
)

_YOUTUBE_HOSTS: tuple[str, ...] = (
    'youtube.com',
    'www.youtube.com',
    'm.youtube.com',
    'youtu.be',
    'youtube-nocookie.com',
    'www.youtube-nocookie.com',
)


def _strip_accents(value: str) -> str:
    if not value:
        return ''
    nfkd = unicodedata.normalize('NFKD', str(value))
    out = ''.join(ch for ch in nfkd if not unicodedata.combining(ch))
    return out.replace('đ', 'd').replace('Đ', 'D')


def _parse_bool(raw, default: bool = True) -> bool:
    if raw is None or str(raw).strip() == '':
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in ('true', '1', 'yes', 'on')


def _clean_cdn_base(raw_val: str | None) -> str:
    val = str(raw_val or '').strip().rstrip('/')
    if not val:
        return ''
    if not _CDN_BASE_ORIGIN_RE.fullmatch(val):
        return ''
    lower = val.lower()
    if any(ph in lower for ph in _PLACEHOLDER_CDN_HOSTS):
        return ''
    try:
        parsed = urlparse(val)
        hostname = (parsed.hostname or '').strip().lower()
        if not hostname or hostname.startswith('.') or hostname.endswith('.') or '..' in hostname:
            return ''
        if parsed.port is not None and not (1 <= parsed.port <= 65535):
            return ''
    except ValueError:
        return ''
    return val


def _normalize_public_image_host(raw_val: str | None) -> str:
    """Normalize a hostname or URL to a lowercase public domain name, rejecting loopback/private/IP literals."""
    if not raw_val:
        return ''
    s = str(raw_val).strip()
    if not s:
        return ''
    if '://' in s:
        try:
            host = (urlparse(s).hostname or '').strip().lower().rstrip('.')
        except ValueError:
            return ''
    else:
        host = s.split('/', 1)[0].split(':', 1)[0].strip().lower().lstrip('.').rstrip('.')
    if (
        not host
        or '.' not in host
        or any(ch.isspace() for ch in host)
        or host in _BLOCKED_IMAGE_HOSTS
        or host.endswith(('.local', '.internal', '.localhost'))
    ):
        return ''
    try:
        ipaddress.ip_address(host)
        return ''
    except ValueError:
        pass
    return host


def clear_cdn_settings_cache() -> None:
    """Clear the 5-second process-local CDN settings and active ServerNode image memos immediately."""
    global _LOCAL_SETTINGS_MEMO, _LOCAL_SETTINGS_EXPIRES_AT
    global _LOCAL_NODES_MEMO, _LOCAL_NODES_EXPIRES_AT
    with _LOCAL_SETTINGS_LOCK:
        _LOCAL_SETTINGS_MEMO = None
        _LOCAL_SETTINGS_EXPIRES_AT = 0.0
    with _LOCAL_NODES_LOCK:
        _LOCAL_NODES_MEMO = None
        _LOCAL_NODES_EXPIRES_AT = 0.0


def _load_active_node_image_config() -> dict:
    """
    Load active ServerNode image_base_url & allowed_hosts dynamically from DB,
    cached in Redis keyed by monotonic `server_nodes_version_v1` (instant invalidation on node save/delete).
    """
    global _LOCAL_NODES_MEMO, _LOCAL_NODES_EXPIRES_AT
    try:
        from core.cache_keys import get_server_nodes_version
        sn_ver = get_server_nodes_version()
    except Exception:
        sn_ver = 1

    now_mono = time.monotonic()
    with _LOCAL_NODES_LOCK:
        if _LOCAL_NODES_MEMO is not None and _LOCAL_NODES_MEMO[0] == sn_ver and now_mono < _LOCAL_NODES_EXPIRES_AT:
            return _LOCAL_NODES_MEMO[1]

    redis_key = f"cdn_active_node_image_cfg_v1_sn{sn_ver}"
    cached = cache.get(redis_key)
    if isinstance(cached, dict) and 'hosts' in cached and 'node_image_bases' in cached:
        with _LOCAL_NODES_LOCK:
            _LOCAL_NODES_MEMO = (sn_ver, cached)
            _LOCAL_NODES_EXPIRES_AT = time.monotonic() + _LOCAL_SETTINGS_TTL
        return cached

    hosts: set[str] = set()
    node_image_bases: dict[str, str] = {}
    host_to_node_code: dict[str, str] = {}

    try:
        from core.models import ServerNode
        active_nodes = ServerNode.objects.filter(is_active=True).order_by('priority', 'createdAt').only(
            'code', 'image_base_url', 'allowed_hosts', 'provider_config'
        )
        for node in active_nodes:
            code_clean = str(getattr(node, 'code', '') or '').strip().lower()
            cfg = getattr(node, 'provider_config', None)
            cfg_dict = cfg if isinstance(cfg, dict) else {}

            raw_img_base = str(
                getattr(node, 'image_base_url', '')
                or cfg_dict.get('image_base_url')
                or ''
            ).strip().rstrip('/')
            if raw_img_base:
                img_host = _normalize_public_image_host(raw_img_base)
                if img_host:
                    hosts.add(img_host)
                    parsed_base = urlparse(raw_img_base if '://' in raw_img_base else f"https://{raw_img_base}")
                    scheme = (parsed_base.scheme or 'https').lower()
                    if scheme == 'http':
                        scheme = 'https'
                    if scheme == 'https' and parsed_base.netloc:
                        norm_base = f"{scheme}://{parsed_base.netloc}{(parsed_base.path or '').rstrip('/')}"
                        if code_clean and _SAFE_NODE_CODE_RE.fullmatch(code_clean):
                            node_image_bases.setdefault(code_clean, norm_base)
                            host_to_node_code.setdefault(img_host, code_clean)

            for raw_allowed in (getattr(node, 'allowed_hosts', None), cfg_dict.get('allowed_hosts')):
                if isinstance(raw_allowed, str):
                    items = raw_allowed.replace('\n', ',').split(',')
                elif isinstance(raw_allowed, (list, tuple, set)):
                    items = raw_allowed
                else:
                    items = ()
                for entry in items:
                    h = _normalize_public_image_host(entry)
                    if h:
                        hosts.add(h)
    except Exception:
        pass

    result = {
        'hosts': sorted(hosts),
        'node_image_bases': node_image_bases,
        'host_to_node_code': host_to_node_code,
    }
    try:
        cache.set(redis_key, result, timeout=CDN_CONFIG_CACHE_TTL)
    except Exception:
        pass
    with _LOCAL_NODES_LOCK:
        _LOCAL_NODES_MEMO = (sn_ver, result)
        _LOCAL_NODES_EXPIRES_AT = time.monotonic() + _LOCAL_SETTINGS_TTL
    return result


def get_active_node_image_base_url(node_code: str | None) -> str:
    """Resolve the active ServerNode's sanitized `image_base_url` by `node_code` (case-insensitive)."""
    clean_code = str(node_code or '').strip().lower()
    if not clean_code or not _SAFE_NODE_CODE_RE.fullmatch(clean_code):
        return ''
    node_cfg = _load_active_node_image_config()
    return str((node_cfg.get('node_image_bases') or {}).get(clean_code) or '').strip().rstrip('/')


def _load_cdn_settings() -> dict:
    global _LOCAL_SETTINGS_MEMO, _LOCAL_SETTINGS_EXPIRES_AT
    now_mono = time.monotonic()
    with _LOCAL_SETTINGS_LOCK:
        if _LOCAL_SETTINGS_MEMO is not None and now_mono < _LOCAL_SETTINGS_EXPIRES_AT:
            return _LOCAL_SETTINGS_MEMO

    cached = cache.get(CDN_CONFIG_CACHE_KEY)
    if isinstance(cached, dict):
        with _LOCAL_SETTINGS_LOCK:
            _LOCAL_SETTINGS_MEMO = cached
            _LOCAL_SETTINGS_EXPIRES_AT = time.monotonic() + _LOCAL_SETTINGS_TTL
        return cached

    rows: dict[str, str] = {}
    try:
        from core.models import SystemSetting
        rows = dict(
            SystemSetting.objects.filter(
                key__in=[
                    'cdn_base_url',
                    'cdn_proxy_images',
                    'cdn_proxy_hls',
                    'cdn_hls_segment_mode',
                    'emergency_mode',
                    'cdn_allowed_image_domains',
                ]
            ).values_list('key', 'value')
        )
    except Exception:
        rows = {}

    cfg = {
        'cdn_base_url': str(rows.get('cdn_base_url') or '').strip(),
        'cdn_proxy_images': rows.get('cdn_proxy_images'),
        'cdn_proxy_hls': rows.get('cdn_proxy_hls'),
        'cdn_hls_segment_mode': rows.get('cdn_hls_segment_mode'),
        'emergency_mode': rows.get('emergency_mode'),
        'cdn_allowed_image_domains': str(rows.get('cdn_allowed_image_domains') or '').strip(),
    }
    try:
        cache.set(CDN_CONFIG_CACHE_KEY, cfg, timeout=CDN_CONFIG_CACHE_TTL)
    except Exception:
        pass
    with _LOCAL_SETTINGS_LOCK:
        _LOCAL_SETTINGS_MEMO = cfg
        _LOCAL_SETTINGS_EXPIRES_AT = time.monotonic() + _LOCAL_SETTINGS_TTL
    return cfg


def get_cdn_base_url() -> str:
    """
    Resolve active CDN base URL dynamically at runtime:
    1. Admin SystemSetting('cdn_base_url') (5m Redis cache)
    2. os.environ['NEXT_PUBLIC_CDN_URL']
    3. os.environ['CDN_PUBLIC_DOMAIN'] (ignoring placeholder 'cdn.yourdomain.com')
    4. "" in local dev so rewritten URLs are clean relative paths (/px/...)
    """
    cfg = _load_cdn_settings()
    for candidate in (
        cfg.get('cdn_base_url'),
        os.environ.get('NEXT_PUBLIC_CDN_URL'),
        os.environ.get('CDN_PUBLIC_DOMAIN'),
    ):
        cleaned = _clean_cdn_base(candidate)
        if cleaned:
            return cleaned
    return ''


def is_cdn_image_proxy_enabled() -> bool:
    cfg = _load_cdn_settings()
    raw_db = cfg.get('cdn_proxy_images')
    if raw_db is not None and str(raw_db).strip() != '':
        return _parse_bool(raw_db, default=True)
    raw_env = os.environ.get('CDN_PROXY_IMAGES')
    if raw_env is not None and str(raw_env).strip() != '':
        return _parse_bool(raw_env, default=True)
    return True


def is_cdn_hls_proxy_enabled() -> bool:
    """
    Determine whether DIRECT_HLS streams should be rewritten through `/px/hls/m/<token>.m3u8`.
    Priority: SystemSetting('cdn_proxy_hls') -> env CDN_PROXY_HLS -> True.
    """
    cfg = _load_cdn_settings()
    raw_db = cfg.get('cdn_proxy_hls')
    if raw_db is not None and str(raw_db).strip() != '':
        return _parse_bool(raw_db, default=True)
    raw_env = os.environ.get('CDN_PROXY_HLS')
    if raw_env is not None and str(raw_env).strip() != '':
        return _parse_bool(raw_env, default=True)
    return True


def get_cdn_hls_segment_mode() -> str:
    """
    Determine hybrid HLS segment delivery mode:
    - 'direct' (default): proxy manifests & AES keys only; browser fetches media segments (.ts/.m4s) directly.
    - 'proxy': proxy all segments through `/px/hls/s/<token>.ts`.
    Priority: SystemSetting('cdn_hls_segment_mode') -> env CDN_HLS_SEGMENT_MODE -> 'direct'.
    """
    cfg = _load_cdn_settings()
    raw_db = cfg.get('cdn_hls_segment_mode')
    if raw_db is not None and str(raw_db).strip() != '':
        return 'proxy' if str(raw_db).strip().lower() == 'proxy' else 'direct'
    raw_env = os.environ.get('CDN_HLS_SEGMENT_MODE')
    if raw_env is not None and str(raw_env).strip() != '':
        return 'proxy' if str(raw_env).strip().lower() == 'proxy' else 'direct'
    return 'direct'


def is_emergency_mode_enabled() -> bool:
    """
    Determine whether site-wide emergency mode is active.
    Priority: SystemSetting('emergency_mode') -> env EMERGENCY_MODE -> False.
    """
    cfg = _load_cdn_settings()
    raw_db = cfg.get('emergency_mode')
    if raw_db is not None and str(raw_db).strip() != '':
        return _parse_bool(raw_db, default=False)
    raw_env = os.environ.get('EMERGENCY_MODE')
    if raw_env is not None and str(raw_env).strip() != '':
        return _parse_bool(raw_env, default=False)
    return False


def get_allowed_image_proxy_domains() -> frozenset[str]:
    """
    Return the strict whitelist of allowed image proxy hostnames:
    union of BASE_ALLOWED_IMAGE_PROXY_DOMAINS + SystemSetting('cdn_allowed_image_domains')
    + active ServerNode.image_base_url / allowed_hosts / provider_config hosts.
    """
    cfg = _load_cdn_settings()
    extra_raw = cfg.get('cdn_allowed_image_domains') or ''
    extras: set[str] = set()
    for item in extra_raw.replace('\n', ',').split(','):
        host = _normalize_public_image_host(item)
        if host:
            extras.add(host)

    node_cfg = _load_active_node_image_config()
    for node_host in (node_cfg.get('hosts') or ()):
        h = _normalize_public_image_host(node_host)
        if h:
            extras.add(h)

    if not extras:
        return BASE_ALLOWED_IMAGE_PROXY_DOMAINS
    return BASE_ALLOWED_IMAGE_PROXY_DOMAINS | frozenset(extras)


def get_public_allowed_image_domains_csv() -> str:
    """
    Return a deterministic comma-separated list of all allowed dynamic image proxy domains
    (SystemSetting `cdn_allowed_image_domains` + active `ServerNode` image/allowed hosts + base domains)
    so frontend `client/lib/cdn.ts` stays 100% synchronized with backend `/px/i/...` proxies.
    """
    return ','.join(sorted(get_allowed_image_proxy_domains()))


def get_trusted_http_upgrade_hosts() -> frozenset[str]:
    """
    Hosts eligible for transparent `http://` -> `https://` upgrade:
    dynamically derived from base image hosts + active ServerNode.image_base_url / allowed_hosts
    + SystemSetting('cdn_allowed_image_domains').
    """
    return get_allowed_image_proxy_domains()


def upgrade_trusted_http_url(raw_url: str | None) -> str:
    """Upgrade `http://` to `https://` dynamically for any host registered in trusted/active ServerNode domains."""
    if not raw_url or not isinstance(raw_url, str):
        return ''
    url = raw_url.strip()
    if not url.lower().startswith('http://'):
        return url
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or '').strip().lower().rstrip('.')
    except Exception:
        return url
    if not host:
        return url
    trusted = get_trusted_http_upgrade_hosts()
    if host in trusted or any(host.endswith('.' + d) for d in trusted):
        return 'https://' + url[len('http://'):]
    return url


def is_allowed_image_proxy_host(hostname: str) -> bool:
    host = (hostname or '').strip().lower().rstrip('.')
    if not host:
        return False
    allowed = get_allowed_image_proxy_domains()
    if host in allowed:
        return True
    return any(host.endswith('.' + d) for d in allowed)


def normalize_audio_type(raw_name: str | None) -> tuple[str, int]:
    """
    Strictly normalize any raw upstream server/track label into one of 3 canonical audio tracks:
    - 'long tieng' / 'longtieng' / 'dub' -> ('Lồng Tiếng', 3)
    - 'thuyet minh' / 'thuyetminh'       -> ('Thuyết Minh', 2)
    - Everything else                    -> ('Vietsub', 1)
    NEVER returns 'MeoPhim VIP #1' or upstream provider names.
    """
    text = unicodedata.normalize('NFC', str(raw_name or '').strip())
    unaccented = _strip_accents(text).lower()
    if 'long tieng' in unaccented or 'longtieng' in unaccented or 'dub' in unaccented:
        return 'Lồng Tiếng', 3
    if 'thuyet minh' in unaccented or 'thuyetminh' in unaccented:
        return 'Thuyết Minh', 2
    return 'Vietsub', 1


def is_youtube_url(url: str | None) -> bool:
    if not url or not isinstance(url, str):
        return False
    raw = url.strip()
    if not raw:
        return False
    try:
        host = (urlparse(raw).hostname or '').strip().lower()
    except Exception:
        return False
    return any(host == yh or host.endswith('.' + yh) for yh in _YOUTUBE_HOSTS)


def is_direct_hero_video_url(url: str | None) -> bool:
    """Return True only for direct playable video URLs (MP4/WebM/MOV/M4V/HLS or local /media/), rejecting YouTube."""
    if not url or not isinstance(url, str):
        return False
    raw = url.strip()
    if not raw or is_youtube_url(raw):
        return False
    clean_path = raw.split('?', 1)[0].split('#', 1)[0].lower()
    if clean_path.endswith(('.mp4', '.webm', '.mov', '.mkv', '.m4v', '.m3u8')):
        return True
    if raw.startswith(('/media/', '/static/hls/', '/px/hls/')):
        return True
    return False


def rewrite_hero_video_to_cdn(raw_url: str | None) -> str:
    """Return direct video URL rewritten to CDN if relative /media/, or '' if YouTube/empty."""
    if not raw_url or not isinstance(raw_url, str):
        return ''
    url = raw_url.strip()
    if not url or not is_direct_hero_video_url(url):
        return ''
    cdn_base = get_cdn_base_url()
    if url.startswith(('/media/', '/static/hls/', '/px/hls/')):
        return f"{cdn_base}{url}" if cdn_base else url
    return url


def rewrite_image_to_cdn(
    raw_url: str | None,
    *,
    image_base_url: str | None = None,
    node_code: str | None = None,
) -> str:
    """
    Dynamically rewrite an image URL to the configured Single CDN proxy path without mutating the DB:
    - Empty -> ""
    - Already rewritten CDN URL or `/px/i/...` -> return as-is (with `cdn_base` prepended if relative `/px/i/`)
    - Local `/media/...`, `/branding/...`, `/images/...`, `/static/...`, `/fonts/...` -> `${cdn_base}${raw_url}`
    - Relative paths:
      - When `node_code` is explicitly supplied -> `${cdn_base}/px/i/n/${node_code}/${clean_path}`
      - When `image_base_url` is explicitly supplied -> resolve against `image_base_url` (NOT hardcoded phimimg.com)
      - Legacy KKPhim fallback (`upload/...` or `uploads/...` with no node/base context) -> `${cdn_base}/px/i/p1/${clean_path}`
    - External `http(s)://`:
      - Dynamically upgrades `http://` -> `https://` for hosts registered on active `ServerNode.image_base_url` / `allowed_hosts` / `cdn_allowed_image_domains`
      - Host in IMAGE_HOST_ALIASES -> `${cdn_base}/px/i/${alias}/${path_with_query}`
      - Host in dynamic allowed image domains (active ServerNodes + SystemSetting) -> `${cdn_base}/px/i/w/${urlsafe_b64encode_no_pad(url)}`
    """
    if not raw_url or not isinstance(raw_url, str):
        return ''
    url = raw_url.strip()
    if not url:
        return ''

    cdn_base = get_cdn_base_url()

    # Already rewritten CDN URL
    if cdn_base and url.startswith(cdn_base + '/'):
        return url
    if url.startswith('/px/i/'):
        return f"{cdn_base}{url}" if cdn_base else url

    # Local first-party assets
    if url.startswith(_LOCAL_ASSET_PREFIXES):
        return f"{cdn_base}{url}" if cdn_base else url

    # Relative paths (non-HTTP(S))
    if not url.lower().startswith(('http://', 'https://')):
        clean_path = url.lstrip('/')
        if not clean_path or '..' in clean_path or '\\' in clean_path:
            return url

        clean_code = str(node_code or '').strip().lower()
        if clean_code and _SAFE_NODE_CODE_RE.fullmatch(clean_code):
            if is_cdn_image_proxy_enabled():
                return f"{cdn_base}/px/i/n/{clean_code}/{clean_path}"
            resolved_base = (
                str(image_base_url or '').strip().rstrip('/')
                or get_active_node_image_base_url(clean_code)
            )
            return f"{resolved_base}/{clean_path}" if resolved_base else url

        clean_img_base = str(image_base_url or '').strip().rstrip('/')
        if clean_img_base and clean_img_base.lower().startswith(('http://', 'https://')):
            url = f"{clean_img_base}/{clean_path}"
        elif url.startswith(('upload/', 'uploads/', '/upload/', '/uploads/')):
            # Legacy KKPhim relative path fallback (only when no explicit image_base_url / node_code supplied)
            return f"{cdn_base}/px/i/p1/{clean_path}"
        else:
            return url

    # External HTTP(S) URLs: dynamically upgrade http:// -> https:// for trusted/active ServerNode hosts
    url = upgrade_trusted_http_url(url)

    if not is_cdn_image_proxy_enabled():
        return url

    try:
        parsed = urlparse(url)
    except Exception:
        return url

    host = (parsed.hostname or '').strip().lower().rstrip('.')
    if not host:
        return url

    if cdn_base:
        cdn_host = (urlparse(cdn_base).hostname or '').strip().lower().rstrip('.')
        if cdn_host and host == cdn_host:
            return url

    alias = IMAGE_HOST_ALIASES.get(host)
    if alias:
        rel_path = (parsed.path or '').lstrip('/')
        if not rel_path:
            return url
        path_with_query = f"{rel_path}?{parsed.query}" if parsed.query else rel_path
        return f"{cdn_base}/px/i/{alias}/{path_with_query}"

    if is_allowed_image_proxy_host(host):
        b64 = base64.urlsafe_b64encode(url.encode('utf-8')).decode('ascii').rstrip('=')
        return f"{cdn_base}/px/i/w/{b64}"

    return url


@functools.lru_cache(maxsize=4)
def _get_hls_hmac_secret() -> bytes:
    raw = (
        getattr(settings, 'STREAM_SIGNING_SECRET', '')
        or getattr(settings, 'STREAM_TOKEN_SECRET', '')
        or getattr(settings, 'SECRET_KEY', '')
    )
    return hashlib.sha256(f"meophim:cdn-hls-proxy:v1:{raw}".encode('utf-8')).digest()


@receiver(setting_changed)
def _clear_hls_hmac_secret_on_setting_change(sender, setting, **kwargs):
    if setting in ('STREAM_SIGNING_SECRET', 'STREAM_TOKEN_SECRET', 'SECRET_KEY'):
        _get_hls_hmac_secret.cache_clear()


def _current_hls_bucket(now_ts: float | None = None) -> int:
    ts = time.time() if now_ts is None else float(now_ts)
    return int(ts // HLS_TOKEN_BUCKET_SECONDS)


def mint_cdn_hls_token(
    raw_url: str,
    *,
    bucket: int | None = None,
    token_type: str = 'm',
    profile: str | None = None,
    segment_mode: str | None = None,
) -> str:
    """
    Mint a deterministic HMAC-SHA256 signed token for an HLS manifest/segment URL
    using a 6-hour time bucket so all users in the same 6h window receive the exact same URL.
    Format: urlsafe_b64encode(16-byte-HMAC + json({"u": raw_url, "b": bucket, "t": token_type, ...})) without '=' padding.
    Optional compact fields:
      - "p": compact ad-filter profile ('kk', 'ks', 'ag', 'no'; omitted for 'auto')
      - "sm": segment mode override ('p' or 'd'; omitted when unset)
    """
    clean_url = str(raw_url or '').strip()
    if not clean_url:
        return ''
    b = _current_hls_bucket() if bucket is None else int(bucket)
    t = str(token_type or 'm').strip().lower() or 'm'
    payload: dict[str, object] = {'u': clean_url, 'b': b, 't': t}
    if profile:
        compact_p = compact_hls_ad_filter_profile(profile)
        if compact_p:
            payload['p'] = compact_p
    if segment_mode is not None:
        sm_raw = str(segment_mode or '').strip().lower()
        if sm_raw in ('p', 'proxy'):
            payload['sm'] = 'p'
        elif sm_raw in ('d', 'direct'):
            payload['sm'] = 'd'
    payload_bytes = json.dumps(
        payload,
        separators=(',', ':'),
        ensure_ascii=False,
    ).encode('utf-8')
    sig = hmac.new(_get_hls_hmac_secret(), payload_bytes, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(sig + payload_bytes).decode('ascii').rstrip('=')


def inspect_cdn_hls_token(token: str) -> dict | None:
    """
    Safely inspect token payload dict (e.g. {'u': ..., 'b': ..., 't': ...}) if valid.
    """
    if not token or not isinstance(token, str):
        return None
    clean = token.strip()
    for ext in ('.m3u8', '.ts', '.m4s', '.aac', '.key', '.mp4'):
        if clean.lower().endswith(ext):
            clean = clean[:-len(ext)]
            break
    if not clean:
        return None
    try:
        padding = '=' * (-len(clean) % 4)
        raw_bytes = base64.urlsafe_b64decode((clean + padding).encode('ascii'))
        if len(raw_bytes) <= 18:
            return None
        payload_bytes = raw_bytes[16:]
        data = json.loads(payload_bytes.decode('utf-8'))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return None


def verify_cdn_hls_token(
    token: str,
    *,
    now_ts: float | None = None,
    expected_type: str | tuple[str, ...] | list[str] | set[str] | None = None,
    return_payload: bool = False,
) -> str | tuple[str | None, dict | None] | None:
    """
    Verify a deterministic HLS proxy token:
    - Validates 16-byte HMAC-SHA256 signature via constant-time comparison.
    - Enforces token purpose (`t`) when `expected_type` is supplied ('m', 's', 'k', or collections).
      If expected_type is 's', tokens of type 's' or 'k' are accepted for segment/key proxy flexibility.
    - Accepts current 6h bucket `b` and previous bucket `b - 1` (up to 12h validity).
    - Returns the original upstream URL string (or (url, payload) if return_payload=True), or None if invalid/expired.
    """
    if not token or not isinstance(token, str):
        return (None, None) if return_payload else None
    clean = token.strip()
    for ext in ('.m3u8', '.ts', '.m4s', '.aac', '.key', '.mp4'):
        if clean.lower().endswith(ext):
            clean = clean[:-len(ext)]
            break
    if not clean:
        return (None, None) if return_payload else None

    try:
        padding = '=' * (-len(clean) % 4)
        raw_bytes = base64.urlsafe_b64decode((clean + padding).encode('ascii'))
    except Exception:
        return (None, None) if return_payload else None

    if len(raw_bytes) <= 18:
        return (None, None) if return_payload else None

    sig = raw_bytes[:16]
    payload_bytes = raw_bytes[16:]
    expected_sig = hmac.new(_get_hls_hmac_secret(), payload_bytes, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(sig, expected_sig):
        return (None, None) if return_payload else None

    try:
        data = json.loads(payload_bytes.decode('utf-8'))
    except Exception:
        return (None, None) if return_payload else None

    if not isinstance(data, dict):
        return (None, None) if return_payload else None
    u = data.get('u')
    b = data.get('b')
    if not isinstance(u, str) or not u.strip():
        return (None, None) if return_payload else None
    if not isinstance(b, int) or isinstance(b, bool):
        return (None, None) if return_payload else None

    if expected_type is not None:
        token_t = str(data.get('t') or '').strip().lower()
        if isinstance(expected_type, (tuple, list, set, frozenset)):
            allowed_types = {str(x).strip().lower() for x in expected_type}
        elif str(expected_type).strip().lower() == 's':
            allowed_types = {'s', 'k'}
        else:
            allowed_types = {str(expected_type).strip().lower()}
        if token_t not in allowed_types:
            return (None, None) if return_payload else None

    cur_bucket = _current_hls_bucket(now_ts=now_ts)
    if b not in (cur_bucket, cur_bucket - 1):
        return (None, None) if return_payload else None

    clean_u = u.strip()
    if return_payload:
        return (clean_u, data)
    return clean_u


def build_cdn_hls_manifest_url(
    raw_url: str,
    *,
    cdn_base: str | None = None,
    force_proxy: bool = False,
    profile: str | None = None,
    segment_mode: str | None = None,
) -> str:
    """Build deterministic CDN HLS manifest proxy URL: `${cdn_base}/px/hls/m/[p/]${token}.m3u8`."""
    clean_url = str(raw_url or '').strip()
    if not clean_url:
        return ''
    resolved_base = get_cdn_base_url() if cdn_base is None else (_clean_cdn_base(cdn_base) if cdn_base else '')
    sm_raw = str(segment_mode or '').strip().lower()
    effective_force_proxy = bool(force_proxy or sm_raw in ('p', 'proxy'))
    if '/px/hls/m/' in clean_url:
        if effective_force_proxy and '/px/hls/m/p/' not in clean_url:
            clean_url = clean_url.replace('/px/hls/m/', '/px/hls/m/p/', 1)
        if resolved_base and clean_url.startswith('/px/hls/m/'):
            return f"{resolved_base}{clean_url}"
        return clean_url
    if clean_url.startswith(('/static/hls/', '/media/')):
        return f"{resolved_base}{clean_url}" if resolved_base else clean_url
    norm_profile = normalize_hls_ad_filter_profile(profile) if profile else None
    token = mint_cdn_hls_token(
        clean_url,
        token_type='m',
        profile=norm_profile,
        segment_mode=segment_mode,
    )
    if not token:
        return ''
    prefix = '/px/hls/m/p/' if effective_force_proxy else '/px/hls/m/'
    return f"{resolved_base}{prefix}{token}.m3u8"


def build_cdn_hls_segment_url(
    raw_url: str,
    *,
    cdn_base: str | None = None,
    token_type: str = 's',
) -> str:
    """Build deterministic CDN HLS segment/key proxy URL: `${cdn_base}/px/hls/s/${token}.(ts|key)`."""
    clean_url = str(raw_url or '').strip()
    if not clean_url:
        return ''
    resolved_base = get_cdn_base_url() if cdn_base is None else (_clean_cdn_base(cdn_base) if cdn_base else '')
    if '/px/hls/s/' in clean_url:
        if resolved_base and clean_url.startswith('/px/hls/s/'):
            return f"{resolved_base}{clean_url}"
        return clean_url
    token = mint_cdn_hls_token(clean_url, token_type=token_type)
    if not token:
        return ''
    ext = '.key' if token_type == 'k' else '.ts'
    return f"{resolved_base}/px/hls/s/{token}{ext}"


# Aliases matching plan terminology
build_deterministic_hls_manifest_url = build_cdn_hls_manifest_url
build_deterministic_hls_segment_url = build_cdn_hls_segment_url
