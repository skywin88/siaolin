"""
Pluggable Movie Provider Adapter Base Abstractions, Canonical DTOs, Dynamic SSRF Allowlist,
and ProviderAdapterRegistry for MeoPhim.
"""

from __future__ import annotations

import ipaddress
import logging
import random
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone as dt_timezone
from typing import Any, Iterable
from urllib.parse import quote, urljoin, urlparse

import requests
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.services.cdn_rewriter import normalize_audio_type
from core.services.security import _is_global_public_ip, ssrf_safe_fetch
from core.utils.text_sanitizers import clean_html_text, extract_csv_text

logger = logging.getLogger('core.providers')

_DANGEROUS_SCHEMES = ('javascript:', 'data:', 'vbscript:', 'file:', 'blob:', 'ftp:')
_BLOCKED_HOSTS = frozenset({
    'localhost',
    '127.0.0.1',
    '0.0.0.0',
    '::1',
    '169.254.169.254',
    'metadata.google.internal',
    'metadata',
})
_SLUG_SAFE_RE = re.compile(r'^[a-z0-9._-]+$')
_TEMPLATE_KEY_RE = re.compile(r'\{([a-zA-Z_][a-zA-Z0-9_]*)\}')

DEFAULT_PROVIDER_TIMEOUT = (5, 15)
DEFAULT_PROVIDER_HEADERS = {
    'User-Agent': 'MeoPhimSync/3.0 (+https://meophim.vip)',
    'Accept': 'application/json',
}


class ProviderError(Exception):
    """Base error raised by provider adapters when upstream fetch or parsing fails."""

    def __init__(self, message: str, *, status_code: int = 0, not_found: bool = False):
        super().__init__(message)
        self.status_code = int(status_code or 0)
        self.not_found = bool(not_found or self.status_code == 404)


class ProviderSSRFError(ProviderError, ValueError):
    """Raised when a provider URL or redirect violates SSRF or host allowlist rules."""


@dataclass
class ProviderCapabilities:
    supports_crawl: bool = True
    supports_detail: bool = True
    supports_pagination: bool = True
    supports_test_connection: bool = True
    default_image_orientation: str = 'standard'
    default_hls_filter_profile: str = 'none'
    default_image_base_url: str = ''

    def to_dict(self) -> dict[str, Any]:
        return {
            'supports_crawl': self.supports_crawl,
            'supports_detail': self.supports_detail,
            'supports_pagination': self.supports_pagination,
            'supports_test_connection': self.supports_test_connection,
            'default_image_orientation': self.default_image_orientation,
            'default_hls_filter_profile': self.default_hls_filter_profile,
            'default_image_base_url': self.default_image_base_url,
        }


@dataclass
class NormalizedEpisode:
    name: str
    slug: str
    number: int
    season: int = 1
    audio_type: str = 'Vietsub'
    server_name: str = 'Vietsub'
    m3u8_url: str = ''
    embed_url: str = ''
    duration: float | None = None

    def to_server_item_dict(self) -> dict[str, Any]:
        return {
            'name': self.name,
            'slug': self.slug,
            'number': self.number,
            'season': self.season,
            'link_m3u8': self.m3u8_url,
            'link_embed': self.embed_url,
            'duration': self.duration,
        }


@dataclass
class NormalizedMovie:
    external_slug: str
    name: str
    origin_name: str = ''
    external_id: str = ''
    description: str = ''
    genres: str = ''
    country: str = 'Âu Mỹ'
    director: str = 'Đang cập nhật'
    year: int = 0
    movie_type: str = 'series'
    status: str = 'completed'
    poster_url: str = ''
    thumb_url: str = ''
    backdrop_url: str = ''
    trailer_url: str = ''
    quality: str = 'FHD'
    lang: str = 'Vietsub'
    episode_current: str = ''
    episode_total: str = ''
    time_minutes: int | None = None
    tmdb_id: str = ''
    imdb_id: str = ''
    is_chieurap: bool = False
    source_modified_at: datetime | None = None
    image_orientation: str = 'standard'
    raw_payload: dict[str, Any] = field(default_factory=dict)

    def to_movie_data_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            'slug': self.external_slug,
            'name': self.name,
            'origin_name': self.origin_name,
            '_id': self.external_id,
            'content': self.description,
            'description': self.description,
            'genres': self.genres,
            'country': self.country,
            'director': self.director,
            'year': self.year,
            'type': self.movie_type,
            'status': self.status,
            'poster_url': self.poster_url,
            'thumb_url': self.thumb_url,
            'backdrop_url': self.backdrop_url,
            'trailer_url': self.trailer_url,
            'quality': self.quality,
            'lang': self.lang,
            'episode_current': self.episode_current,
            'episode_total': self.episode_total,
            'tmdb_id': self.tmdb_id,
            'imdb_id': self.imdb_id,
            'chieurap': self.is_chieurap,
        }
        if self.time_minutes is not None:
            data['time'] = f"{self.time_minutes} phút"
        if self.source_modified_at is not None:
            data['modified'] = {'time': self.source_modified_at.isoformat()}
        return data


@dataclass
class ProviderPageItem:
    external_slug: str
    name: str = ''
    origin_name: str = ''
    year: int = 0
    episode_current: str = ''
    episode_total: str = ''
    source_modified_at: datetime | None = None
    external_id: str = ''
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out = dict(self.raw) if isinstance(self.raw, dict) else {}
        out.setdefault('slug', self.external_slug)
        if self.name:
            out.setdefault('name', self.name)
        if self.origin_name:
            out.setdefault('origin_name', self.origin_name)
        if self.year:
            out.setdefault('year', self.year)
        if self.episode_current:
            out['episode_current'] = self.episode_current
        if self.episode_total:
            out['episode_total'] = self.episode_total
        if self.source_modified_at is not None and 'modified' not in out:
            out['modified'] = {'time': self.source_modified_at.isoformat()}
        return out


@dataclass
class ProviderPageResult:
    page: int
    total_pages: int
    total_items: int
    items: list[ProviderPageItem]
    adapter_type: str
    source_url: str = ''
    image_base_url: str = ''


def parse_modified_datetime(raw_modified: Any) -> datetime | None:
    """Parse upstream ISO datetime or `{'time': '...'}` into timezone-aware UTC datetime."""
    if not raw_modified:
        return None
    raw_str = ''
    if isinstance(raw_modified, dict):
        raw_str = str(raw_modified.get('time') or '').strip()
    elif isinstance(raw_modified, str):
        raw_str = raw_modified.strip()
    if not raw_str:
        return None
    try:
        dt = parse_datetime(raw_str)
        if dt is None:
            return None
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, dt_timezone.utc)
        return dt
    except Exception:
        return None


def safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or isinstance(value, bool) or str(value).strip() == '':
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def safe_url_template(template: str, **params: Any) -> str:
    """
    Substitute `{key}` tokens strictly using regex replacement (prevents Python str.format
    attribute/index traversal like `{slug.__class__}`).
    """
    def _repl(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in params:
            return match.group(0)
        val = str(params[key])
        if key in ('slug', 'external_slug'):
            return quote(val, safe='._-')
        return quote(val, safe='')

    return _TEMPLATE_KEY_RE.sub(_repl, str(template or ''))


def _normalize_public_hostname(raw_host_or_url: Any) -> str:
    if not raw_host_or_url:
        return ''
    s = str(raw_host_or_url).strip()
    if not s:
        return ''
    if '://' in s:
        host = (urlparse(s).hostname or '').strip().lower().rstrip('.')
    else:
        host = s.split('/', 1)[0].split(':', 1)[0].strip().lower().rstrip('.')
    if (
        not host
        or host in _BLOCKED_HOSTS
        or host.endswith('.local')
        or host.endswith('.internal')
        or host.endswith('.localhost')
        or '.' not in host
    ):
        return ''
    try:
        ip_obj = ipaddress.ip_address(host)
        if not _is_global_public_ip(ip_obj):
            return ''
        # Direct IP literals are disallowed in domain allowlists
        return ''
    except ValueError:
        pass
    return host


def _read_attr_or_key(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def build_node_allowed_hosts(
    node_or_config: Any,
    extra_hosts: Iterable[str] | None = None,
) -> tuple[str, ...]:
    """
    Build the dynamic, per-node SSRF host allowlist from:
    - `node.base_url`
    - `node.image_base_url`
    - `node.allowed_hosts` (list or CSV)
    - `node.provider_config.get('allowed_hosts')` / `image_base_url`
    - `extra_hosts`
    Strictly excludes private/loopback/metadata/IP-literal hosts.
    """
    hosts: list[str] = []

    def _add(val: Any) -> None:
        h = _normalize_public_hostname(val)
        if h and h not in hosts:
            hosts.append(h)

    _add(_read_attr_or_key(node_or_config, 'base_url', ''))
    _add(_read_attr_or_key(node_or_config, 'image_base_url', ''))

    raw_allowed = _read_attr_or_key(node_or_config, 'allowed_hosts', None)
    if isinstance(raw_allowed, str):
        for item in raw_allowed.split(','):
            _add(item)
    elif isinstance(raw_allowed, (list, tuple, set)):
        for item in raw_allowed:
            _add(item)

    cfg = _read_attr_or_key(node_or_config, 'provider_config', None)
    if isinstance(cfg, dict):
        _add(cfg.get('image_base_url', ''))
        cfg_allowed = cfg.get('allowed_hosts')
        if isinstance(cfg_allowed, str):
            for item in cfg_allowed.split(','):
                _add(item)
        elif isinstance(cfg_allowed, (list, tuple, set)):
            for item in cfg_allowed:
                _add(item)

    for item in (extra_hosts or ()):
        _add(item)

    return tuple(hosts)


def sanitize_media_url(
    raw_url: Any,
    *,
    image_base_url: str = '',
    max_len: int = 500,
    allow_http_upgrade_hosts: Iterable[str] = (),
) -> str:
    """
    Sanitize an absolute or relative media/stream URL safely:
    - Blocks javascript:, data:, vbscript:, file:, private/loopback/metadata hosts, path traversal.
    - Resolves relative paths ONLY against an explicitly supplied `image_base_url`
      (NEVER hardcoding phimimg.com for arbitrary providers).
    - Upgrades http:// -> https:// for trusted image hosts or when scheme is http on known CDN.
    """
    if not raw_url or not isinstance(raw_url, str):
        return ''
    u = raw_url.strip()
    if not u or any(ch.isspace() or ord(ch) < 32 for ch in u):
        return ''
    low = u.lower()
    if low.startswith(_DANGEROUS_SCHEMES):
        return ''

    if u.startswith('//'):
        u = f"https:{u}"
    elif '://' not in u:
        if not image_base_url:
            return ''
        if '..' in u or '\\' in u:
            return ''
        base = str(image_base_url).strip().rstrip('/')
        u = f"{base}/{u.lstrip('/')}"

    try:
        parsed = urlparse(u)
    except Exception:
        return ''

    scheme = (parsed.scheme or '').lower()
    hostname = (parsed.hostname or '').strip().lower().rstrip('.')

    upgrade_set = {str(h).strip().lower().rstrip('.') for h in allow_http_upgrade_hosts if h}
    if image_base_url:
        img_host = _normalize_public_hostname(image_base_url)
        if img_host:
            upgrade_set.add(img_host)

    if scheme == 'http':
        if hostname in upgrade_set or any(hostname.endswith('.' + h) for h in upgrade_set):
            u = 'https://' + u[len('http://'):]
            parsed = urlparse(u)
            scheme = 'https'
            hostname = (parsed.hostname or '').strip().lower().rstrip('.')
        else:
            return ''

    if scheme != 'https':
        return ''
    if parsed.username or parsed.password:
        return ''
    if (
        not hostname
        or hostname in _BLOCKED_HOSTS
        or hostname.endswith('.local')
        or hostname.endswith('.internal')
        or hostname.endswith('.localhost')
    ):
        return ''
    try:
        ip_obj = ipaddress.ip_address(hostname)
        if not _is_global_public_ip(ip_obj):
            return ''
    except ValueError:
        if '.' not in hostname:
            return ''

    try:
        port = parsed.port
    except ValueError:
        return ''
    if port is not None and port not in (443,):
        return ''

    return u[:max_len]


def normalize_episode_stream_urls(
    raw_m3u8: Any,
    raw_embed: Any,
    *,
    node_allowed_hosts: tuple[str, ...] | list[str] = (),
    upgrade_http_m3u8: bool = True,
    upgrade_http_embed: bool = False,
) -> tuple[str, str]:
    """
    Sanitize episode stream URLs (`m3u8`, `embed`), upgrading trusted `http://` -> `https://`
    for `.m3u8` URLs and extracting embedded `.m3u8` via `extract_m3u8_from_embed` whenever possible.
    """
    from core.services.crawler_service import extract_m3u8_from_embed

    m3u8_str = str(raw_m3u8 or '').strip()
    embed_str = str(raw_embed or '').strip()

    if upgrade_http_m3u8 and m3u8_str.lower().startswith('http://'):
        m3u8_str = 'https://' + m3u8_str[7:]
    if upgrade_http_embed and embed_str.lower().startswith('http://'):
        embed_str = 'https://' + embed_str[7:]

    m3u8_upgrade_hosts = list(node_allowed_hosts)
    if upgrade_http_m3u8 and m3u8_str:
        m3u8_host = _normalize_public_hostname(m3u8_str)
        if m3u8_host and m3u8_host not in m3u8_upgrade_hosts:
            m3u8_upgrade_hosts.append(m3u8_host)

    m3u8 = sanitize_media_url(
        m3u8_str,
        max_len=1000,
        allow_http_upgrade_hosts=tuple(m3u8_upgrade_hosts),
    )
    embed = sanitize_media_url(
        embed_str,
        max_len=1000,
        allow_http_upgrade_hosts=tuple(node_allowed_hosts),
    )

    if not m3u8 and (embed_str or embed):
        extracted = extract_m3u8_from_embed(embed_str or embed)
        if extracted:
            if upgrade_http_m3u8 and extracted.lower().startswith('http://'):
                extracted = 'https://' + extracted[7:]
            ext_hosts = list(m3u8_upgrade_hosts)
            ext_host = _normalize_public_hostname(extracted)
            if upgrade_http_m3u8 and ext_host and ext_host not in ext_hosts:
                ext_hosts.append(ext_host)
            m3u8 = sanitize_media_url(
                extracted,
                max_len=1000,
                allow_http_upgrade_hosts=tuple(ext_hosts),
            )

    return m3u8, embed


def normalized_episodes_to_groups(episodes: list[NormalizedEpisode]) -> list[dict[str, Any]]:
    """Convert flat `list[NormalizedEpisode]` into grouped `episodes_data` for sync_movie_payload."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for ep in episodes:
        srv_label = ep.audio_type or ep.server_name or 'Vietsub'
        if srv_label not in grouped:
            grouped[srv_label] = []
            order.append(srv_label)
        grouped[srv_label].append(ep.to_server_item_dict())
    return [{'server_name': label, 'server_data': grouped[label]} for label in order]


class BaseProviderAdapter(ABC):
    """Abstract base class for all pluggable film provider adapters."""

    adapter_type: str = 'base'
    display_name: str = 'Base Provider'
    supports_crawl: bool = True
    default_image_orientation: str = 'standard'
    default_hls_filter_profile: str = 'none'
    default_image_base_url: str = ''
    default_base_url: str = ''

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            supports_crawl=self.supports_crawl,
            supports_detail=self.supports_crawl,
            supports_pagination=self.supports_crawl,
            supports_test_connection=True,
            default_image_orientation=self.default_image_orientation,
            default_hls_filter_profile=self.default_hls_filter_profile,
            default_image_base_url=self.default_image_base_url,
        )

    def get_config(self, node_or_config: Any) -> dict[str, Any]:
        cfg = _read_attr_or_key(node_or_config, 'provider_config', None)
        if isinstance(cfg, dict):
            return dict(cfg)
        if isinstance(node_or_config, dict) and 'provider_config' not in node_or_config:
            # Allow passing raw config dict directly
            return dict(node_or_config)
        return {}

    def get_base_url(self, node_or_config: Any) -> str:
        raw = str(_read_attr_or_key(node_or_config, 'base_url', '') or '').strip().rstrip('/')
        return raw or self.default_base_url

    def get_image_orientation(self, node_or_config: Any) -> str:
        raw = str(_read_attr_or_key(node_or_config, 'image_orientation_mode', 'auto') or 'auto').strip().lower()
        if raw in ('standard', 'kkphim_inverted'):
            return raw
        return self.default_image_orientation

    def get_hls_filter_profile(self, node_or_config: Any) -> str:
        raw = str(_read_attr_or_key(node_or_config, 'hls_ad_filter_profile', 'auto') or 'auto').strip().lower()
        if raw in ('kkphim', 'kkphim_strict', 'aggressive', 'none'):
            return raw
        return self.default_hls_filter_profile

    def get_allowed_hosts(self, node_or_config: Any) -> tuple[str, ...]:
        extra: list[str] = []
        if self.default_base_url:
            extra.append(self.default_base_url)
        if self.default_image_base_url:
            extra.append(self.default_image_base_url)
        return build_node_allowed_hosts(node_or_config, extra_hosts=extra)

    def get_headers(self, node_or_config: Any) -> dict[str, str]:
        headers = dict(DEFAULT_PROVIDER_HEADERS)
        cfg = self.get_config(node_or_config)
        custom_headers = cfg.get('headers')
        if isinstance(custom_headers, dict):
            for k, v in custom_headers.items():
                ks = str(k or '').strip()
                vs = str(v or '').strip()
                if ks and vs and '\r' not in ks and '\n' not in ks and '\r' not in vs and '\n' not in vs:
                    headers[ks] = vs
        return headers

    def resolve_image_url(
        self,
        raw_url: str,
        node: Any = None,
        *,
        fallback_image_base: str = '',
    ) -> str:
        """
        Normalize a relative or absolute image URL using:
        1. `node.image_base_url`
        2. `node.provider_config['image_base_url']`
        3. `fallback_image_base` (e.g., `pathImage` returned by upstream response)
        4. `self.default_image_base_url`
        NEVER hardcodes `phimimg.com` for non-KKPhim providers.
        """
        node_img_base = str(_read_attr_or_key(node, 'image_base_url', '') or '').strip().rstrip('/')
        cfg_img_base = str(self.get_config(node).get('image_base_url') or '').strip().rstrip('/')
        fb_base = str(fallback_image_base or '').strip().rstrip('/')
        effective_base = node_img_base or cfg_img_base or fb_base or self.default_image_base_url
        upgrade_hosts = [h for h in (_normalize_public_hostname(effective_base),) if h]
        return sanitize_media_url(
            raw_url,
            image_base_url=effective_base,
            max_len=500,
            allow_http_upgrade_hosts=upgrade_hosts,
        )

    @abstractmethod
    def build_recent_url(self, base_url: str, page: int, config: dict[str, Any] | None = None) -> str:
        raise NotImplementedError

    @abstractmethod
    def build_detail_url(self, base_url: str, external_slug: str, config: dict[str, Any] | None = None) -> str:
        raise NotImplementedError

    @abstractmethod
    def fetch_recent_page(
        self,
        node: Any,
        page: int = 1,
        session: Any = None,
    ) -> ProviderPageResult:
        raise NotImplementedError

    @abstractmethod
    def fetch_movie_detail(
        self,
        node: Any,
        external_slug: str,
        session: Any = None,
    ) -> tuple[NormalizedMovie | None, list[NormalizedEpisode]]:
        raise NotImplementedError

    def _fetch_json(
        self,
        url: str,
        node_or_config: Any,
        *,
        session: Any = None,
        timeout: tuple[int, int] = DEFAULT_PROVIDER_TIMEOUT,
        max_retries: int = 2,
    ) -> dict[str, Any]:
        """
        Fetch JSON strictly via `ssrf_safe_fetch` with dynamic per-node `allowed_domains`,
        retry on 429/5xx/network blips, and optional injected mock client/session.
        """
        # Support injected client objects exposing `.get_json(url)` (e.g., KKPhimHttpClient or mock_client.get_json)
        # without being fooled by unittest.mock.Mock auto-creating arbitrary attributes on `hasattr(..., 'get_json')`.
        use_get_json = False
        if session is not None and not isinstance(session, requests.Session):
            mock_children = getattr(session, '_mock_children', None)
            if isinstance(mock_children, dict):
                use_get_json = 'get_json' in mock_children and 'get' not in mock_children
            else:
                use_get_json = callable(getattr(session, 'get_json', None))
        if use_get_json:
            data = session.get_json(url)
            if not isinstance(data, dict):
                raise ProviderError(f"Unexpected JSON root type {type(data).__name__} from {url}")
            return data

        allowed_hosts = self.get_allowed_hosts(node_or_config)
        if not allowed_hosts:
            raise ProviderSSRFError(f"SSRF blocked: no valid public allowed hosts for provider URL '{url}'")

        headers = self.get_headers(node_or_config)
        request_fn = getattr(session, 'get', None) if session is not None else None

        for attempt in range(max_retries + 1):
            try:
                resp = ssrf_safe_fetch(
                    url,
                    headers=headers,
                    timeout=timeout,
                    max_redirects=3,
                    allowed_domains=allowed_hosts,
                    request_fn=request_fn,
                )
            except ValueError as exc:
                raise ProviderSSRFError(str(exc)) from exc
            except requests.RequestException as exc:
                if attempt < max_retries:
                    delay = 0.4 * (2 ** attempt) + random.uniform(0.05, 0.2)
                    time.sleep(delay)
                    continue
                raise ProviderError(f"Network error fetching {url}: {exc}") from exc

            status_code = int(getattr(resp, 'status_code', 0) or 0)
            if status_code == 429 or 500 <= status_code < 600:
                if attempt < max_retries:
                    retry_after = (getattr(resp, 'headers', None) or {}).get('Retry-After')
                    delay = 0.5 * (2 ** attempt) + random.uniform(0.05, 0.25)
                    if retry_after:
                        try:
                            delay = min(10.0, max(0.2, float(retry_after)))
                        except (TypeError, ValueError):
                            pass
                    time.sleep(delay)
                    continue
                raise ProviderError(f"Upstream HTTP {status_code} for {url}", status_code=status_code)

            if status_code == 404:
                raise ProviderError(f"Upstream HTTP 404 Not Found for {url}", status_code=404, not_found=True)

            if status_code >= 400:
                raise ProviderError(f"Upstream HTTP {status_code} for {url}", status_code=status_code)

            try:
                data = resp.json()
            except Exception as exc:
                raise ProviderError(f"Invalid JSON payload from {url}: {exc}", status_code=status_code) from exc

            if not isinstance(data, dict):
                raise ProviderError(
                    f"Unexpected JSON root type {type(data).__name__} from {url}",
                    status_code=status_code,
                )
            return data

        raise ProviderError(f"Failed fetching {url}")

    def test_connection(self, node_or_config: Any, session: Any = None) -> dict[str, Any]:
        """
        Execute a real SSRF-safe probe against page 1 of this provider and return structured telemetry:
        `{ ok, status_code, latency_ms, sample_count, adapter_type, message }`.
        """
        started = time.monotonic()
        try:
            page_result = self.fetch_recent_page(node_or_config, page=1, session=session)
            latency_ms = max(1, int((time.monotonic() - started) * 1000))
            sample_count = len(page_result.items)
            ok = sample_count > 0 or page_result.total_pages >= 1
            return {
                'ok': ok,
                'status_code': 200,
                'latency_ms': latency_ms,
                'sample_count': sample_count,
                'adapter_type': self.adapter_type,
                'message': (
                    f"Connected ({self.adapter_type}): {sample_count} sample items, "
                    f"{page_result.total_pages} pages."
                ),
            }
        except ProviderSSRFError as exc:
            latency_ms = max(1, int((time.monotonic() - started) * 1000))
            return {
                'ok': False,
                'status_code': 0,
                'latency_ms': latency_ms,
                'sample_count': 0,
                'adapter_type': self.adapter_type,
                'message': str(exc),
            }
        except ProviderError as exc:
            latency_ms = max(1, int((time.monotonic() - started) * 1000))
            return {
                'ok': False,
                'status_code': exc.status_code,
                'latency_ms': latency_ms,
                'sample_count': 0,
                'adapter_type': self.adapter_type,
                'message': str(exc),
            }
        except Exception as exc:
            latency_ms = max(1, int((time.monotonic() - started) * 1000))
            return {
                'ok': False,
                'status_code': 0,
                'latency_ms': latency_ms,
                'sample_count': 0,
                'adapter_type': self.adapter_type,
                'message': str(exc),
            }


class ManualProviderAdapter(BaseProviderAdapter):
    """Non-crawlable adapter for manually managed HLS/MP4/Embed/CDN server nodes."""

    adapter_type: str = 'manual'
    display_name: str = 'Manual / Direct Stream (No Crawl)'
    supports_crawl: bool = False
    default_image_orientation: str = 'standard'
    default_hls_filter_profile: str = 'none'
    default_image_base_url: str = ''

    def build_recent_url(self, base_url: str, page: int, config: dict[str, Any] | None = None) -> str:
        return ''

    def build_detail_url(self, base_url: str, external_slug: str, config: dict[str, Any] | None = None) -> str:
        return ''

    def fetch_recent_page(self, node: Any, page: int = 1, session: Any = None) -> ProviderPageResult:
        raise ProviderError("Manual server node does not support crawling.")

    def fetch_movie_detail(
        self,
        node: Any,
        external_slug: str,
        session: Any = None,
    ) -> tuple[NormalizedMovie | None, list[NormalizedEpisode]]:
        raise ProviderError("Manual server node does not support detail crawling.")

    def test_connection(self, node_or_config: Any, session: Any = None) -> dict[str, Any]:
        base_url = self.get_base_url(node_or_config)
        if not base_url:
            return {
                'ok': True,
                'status_code': 200,
                'latency_ms': 1,
                'sample_count': 0,
                'adapter_type': self.adapter_type,
                'message': 'Manual node configured without base_url (crawl disabled).',
            }
        started = time.monotonic()
        try:
            allowed_hosts = self.get_allowed_hosts(node_or_config)
            if not allowed_hosts:
                raise ValueError(f"SSRF_BLOCKED: Invalid or non-public host in '{base_url}'")
            req_fn = getattr(session, 'head', None) or getattr(session, 'get', None) or requests.head
            resp = ssrf_safe_fetch(
                base_url,
                headers=self.get_headers(node_or_config),
                timeout=(3, 5),
                max_redirects=2,
                allowed_domains=allowed_hosts,
                request_fn=req_fn,
            )
            latency_ms = max(1, int((time.monotonic() - started) * 1000))
            code = int(getattr(resp, 'status_code', 0) or 0)
            ok = 100 <= code < 500
            return {
                'ok': ok,
                'status_code': code,
                'latency_ms': latency_ms,
                'sample_count': 0,
                'adapter_type': self.adapter_type,
                'message': f"Manual endpoint reachable (HTTP {code})." if ok else f"Endpoint returned HTTP {code}.",
            }
        except Exception as exc:
            latency_ms = max(1, int((time.monotonic() - started) * 1000))
            return {
                'ok': False,
                'status_code': 0,
                'latency_ms': latency_ms,
                'sample_count': 0,
                'adapter_type': self.adapter_type,
                'message': str(exc),
            }


_KKPHIM_INFER_HOSTS = frozenset({
    'phimapi.com',
    'www.phimapi.com',
    'kkphim.com',
    'www.kkphim.com',
    'kkphim.vip',
    'www.kkphim.vip',
    'kkphimapi.com',
})


class ProviderAdapterRegistry:
    """Thread-safe registry mapping `adapter_type` strings and `ServerNode` instances to provider adapters."""

    _adapters: dict[str, BaseProviderAdapter] = {}

    @classmethod
    def register(cls, adapter: BaseProviderAdapter) -> BaseProviderAdapter:
        key = str(getattr(adapter, 'adapter_type', '') or '').strip().lower()
        if not key:
            raise ValueError("Adapter must define a non-empty adapter_type.")
        cls._adapters[key] = adapter
        return adapter

    @classmethod
    def get_adapter(cls, adapter_type: str) -> BaseProviderAdapter:
        key = str(adapter_type or '').strip().lower()
        adapter = cls._adapters.get(key)
        if adapter is None:
            raise ValueError(f"Unknown provider adapter_type: {adapter_type!r}")
        return adapter

    @classmethod
    def list_adapters(cls) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for key, adapter in cls._adapters.items():
            result.append({
                'adapter_type': key,
                'display_name': adapter.display_name,
                'supports_crawl': adapter.supports_crawl,
                'capabilities': adapter.capabilities().to_dict(),
            })
        return result

    @classmethod
    def infer_adapter_for_node(cls, node: Any) -> BaseProviderAdapter:
        """
        Resolve the canonical adapter for a `ServerNode` (or config dict):
        1. Explicit `adapter_type` (anything other than `'auto'` / `''`) wins immediately.
        2. In `'auto'` mode, infers from `base_url` host, `code`, and `provider_config`:
           - `phimapi.com` / `kkphim.*` (or `code == 'server-1'` with empty `base_url`) -> `kkphim_v3`
           - `ophim*` -> `ophim_v1`
           - `nguonc*` -> `nguonc_v1`
           - `provider_config` containing `recent_endpoint`, `list_endpoint`, or `detail_endpoint` -> `generic_json`
           - Everything else -> `manual` (safe non-crawlable default).
        """
        explicit = str(_read_attr_or_key(node, 'adapter_type', 'auto') or 'auto').strip().lower()
        if explicit and explicit != 'auto':
            return cls.get_adapter(explicit)

        base_url = str(_read_attr_or_key(node, 'base_url', '') or '').strip()
        host = (urlparse(base_url).hostname or '').strip().lower().rstrip('.') if base_url else ''
        code = str(_read_attr_or_key(node, 'code', '') or '').strip().lower()
        cfg = _read_attr_or_key(node, 'provider_config', None)

        if host in _KKPHIM_INFER_HOSTS or (code == 'server-1' and not host):
            return cls.get_adapter('kkphim_v3')
        if host and (host.startswith('ophim') or '.ophim' in host):
            return cls.get_adapter('ophim_v1')
        if host and ('nguonc' in host):
            return cls.get_adapter('nguonc_v1')
        if isinstance(cfg, dict) and (
            cfg.get('recent_endpoint') or cfg.get('list_endpoint') or cfg.get('detail_endpoint')
        ):
            return cls.get_adapter('generic_json')

        return cls.get_adapter('manual')


__all__ = [
    'BaseProviderAdapter',
    'ManualProviderAdapter',
    'NormalizedEpisode',
    'NormalizedMovie',
    'ProviderAdapterRegistry',
    'ProviderCapabilities',
    'ProviderError',
    'ProviderPageItem',
    'ProviderPageResult',
    'ProviderSSRFError',
    'build_node_allowed_hosts',
    'clean_html_text',
    'extract_csv_text',
    'normalized_episodes_to_groups',
    'parse_modified_datetime',
    'safe_int',
    'safe_url_template',
    'sanitize_media_url',
]
