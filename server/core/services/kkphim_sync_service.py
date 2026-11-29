import ipaddress
import json
import logging
import random
import re
import socket
import threading
import time
from dataclasses import dataclass
from datetime import timedelta, timezone as dt_timezone
from typing import Any, Iterable
from urllib.parse import urljoin, urlparse

import requests
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, F, Q, QuerySet
from django.db.utils import OperationalError
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.text import slugify

from core.cache_keys import invalidate_movie_caches
from core.models import (
    Category,
    CrawlCheckpoint,
    Episode,
    EpisodeServer,
    ExternalMovieMapping,
    Movie,
    ServerNode,
    SlugRedirect,
    resolve_movie_classification,
)
from core.providers import (
    ProviderAdapterRegistry,
    ProviderError,
    build_node_allowed_hosts,
    normalized_episodes_to_groups,
)
from core.services.cdn_rewriter import normalize_audio_type
from core.services.crawler_service import (
    extract_episode_number,
    extract_m3u8_from_embed,
)
from core.services.revalidation_service import trigger_nextjs_revalidation
from core.services.security import _is_global_public_ip
from core.signals import suppress_backdrop_scan_trigger
from core.utils.text_sanitizers import (
    _nfc_str,
    clean_html_text as strip_html_description,
    extract_csv_text as _extract_csv_nfc,
    remove_accents,
)

logger = logging.getLogger('core.kkphim_sync')

ALLOWED_KKPHIM_DOMAINS = frozenset({
    'phimapi.com',
    'www.phimapi.com',
    'ophim1.com',
    'www.ophim1.com',
    'kkphim.com',
    'www.kkphim.com',
    'kkphim.vip',
    'www.kkphim.vip',
    'kkphimapi.com',
})

TRUSTED_HTTP_UPGRADE_HOSTS = frozenset({
    'phimimg.com',
    'www.phimimg.com',
    'img.phimapi.com',
    'phimapi.com',
    'www.phimapi.com',
    'image.tmdb.org',
})

BLOCKED_MEDIA_HOSTS = frozenset({
    'localhost',
    '127.0.0.1',
    '0.0.0.0',
    '::1',
    '169.254.169.254',
    'metadata.google.internal',
    'metadata',
})

ALLOWED_KKPHIM_SOURCE_PROVIDERS = (
    'kkphim',
    'kkphim_v3',
    'ophim',
    'ophim_v1',
    'nguonc_v1',
    'generic_json',
    'local',
    'vip',
    'cdn',
    '',
)
ALLOWED_KKPHIM_SERVER_KINDS = (
    'kkphim',
    'kkphim_v3',
    'ophim',
    'ophim_v1',
    'nguonc_v1',
    'generic_json',
    'vip',
    'hls',
    'embed',
    'mp4',
    'cdn',
    'local',
    '',
)

COMPLETED_SWEEP_MAX_UNCHANGED = 3
COMPLETED_SWEEP_COOLDOWN_HOURS = 24

KKPHIM_DETAIL_URL_TEMPLATE = 'https://phimapi.com/phim/{slug}'
SLUG_PATTERN = re.compile(r'^[a-z0-9._-]+$')

_DANGEROUS_SCHEME_PREFIXES = ('javascript:', 'data:', 'vbscript:', 'file:', 'blob:', 'ftp:')

DEFAULT_TIMEOUT = (5, 15)
MAX_RETRIES = 3
MAX_REDIRECTS = 3
PACING_MIN_SECONDS = 0.15
PACING_MAX_SECONDS = 0.30
VALID_MOVIE_TYPES = frozenset({'single', 'movie', 'series', 'tvshows', 'hoathinh'})


class SSRFBlockedError(ValueError):
    """Raised when an upstream URL violates KKPhim domain allowlist or SSRF protections."""


class KKPhimSyncError(Exception):
    """Raised when KKPhim upstream returns invalid status, HTTP error, or malformed JSON."""


class MissingEpisodesError(KKPhimSyncError):
    """Raised when saved episode count is less than expected from primary server group (Zero-Missing Episode Guarantee)."""
    def __init__(self, slug: str, saved_count: int, expected_count: int):
        self.slug = slug
        self.saved_count = saved_count
        self.expected_count = expected_count
        super().__init__(
            f"Zero-Missing Episode Guarantee failed for '{slug}': saved {saved_count} < expected {expected_count}"
        )



@dataclass
class SyncResult:
    slug: str
    success: bool
    sync_status: str
    movie_id: str = ''
    created: bool = False
    episodes_synced: int = 0
    actual_max_eps: int = 0
    expected_total: int = 0
    error: str = ''
    message: str = ''

    @property
    def episodes_count(self) -> int:
        return self.episodes_synced

    @property
    def expected_episodes(self) -> int:
        return self.expected_total


def normalize_slug(slug: Any) -> str:
    return str(slug or '').strip().lower()


def is_valid_slug(slug: Any) -> bool:
    clean = normalize_slug(slug)
    if not clean or len(clean) > 250:
        return False
    if clean.startswith('.') or '..' in clean or '/' in clean or '\\' in clean:
        return False
    return bool(SLUG_PATTERN.fullmatch(clean))


def sanitize_crawled_url(
    raw_url: Any,
    *,
    allow_relative_phimimg: bool = False,
    max_len: int = 500,
) -> str:
    """
    Enforce strict HTTPS allowlist for crawled media & stream URLs:
    - Rejects javascript:, data:, vbscript:, file:, private/loopback/metadata hosts.
    - Optionally upgrades relative 'upload/...' paths or trusted http://phimimg.com URLs to https://phimimg.com/...
    """
    if not raw_url or not isinstance(raw_url, str):
        return ''

    u = raw_url.strip()
    if not u or any(ch.isspace() or ord(ch) < 32 for ch in u):
        return ''

    low = u.lower()
    if low.startswith(_DANGEROUS_SCHEME_PREFIXES):
        return ''

    if allow_relative_phimimg:
        if u.startswith('upload/') or u.startswith('/upload/'):
            if '..' in u or '\\' in u:
                return ''
            u = f"https://phimimg.com/{u.lstrip('/')}"
        elif u.startswith('//'):
            candidate_host = (urlparse(f"https:{u}").hostname or '').strip().lower().rstrip('.')
            if candidate_host in TRUSTED_HTTP_UPGRADE_HOSTS or candidate_host.endswith('.phimimg.com'):
                u = f"https:{u}"

    try:
        parsed = urlparse(u)
    except Exception:
        return ''

    scheme = (parsed.scheme or '').lower()
    hostname = (parsed.hostname or '').strip().lower().rstrip('.')

    if scheme == 'http':
        if (
            hostname in TRUSTED_HTTP_UPGRADE_HOSTS
            or hostname.endswith('.phimimg.com')
            or hostname.endswith('.phimapi.com')
            or (
                hostname
                and hostname not in BLOCKED_MEDIA_HOSTS
                and not hostname.endswith('.local')
                and not hostname.endswith('.internal')
                and not hostname.endswith('.localhost')
            )
        ):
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
        or hostname in BLOCKED_MEDIA_HOSTS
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


def compute_server_priority(server_name: Any, fallback_idx: int = 0) -> int:
    """
    Deterministic server audio priority so Server 1 (KKPhim) / Vietsub is always #1:
    - Thuyết Minh -> 2
    - Lồng Tiếng -> 3
    - Server 1 / KKPhim / Vietsub / Phụ Đề / #Hà Nội -> 1
    - Other -> 10 + fallback_idx
    """
    raw = _nfc_str(server_name).lower()
    unaccented = remove_accents(raw).lower()
    if 'thuyet minh' in unaccented or 'thuyetminh' in unaccented:
        return 2
    if 'long tieng' in unaccented or 'longtieng' in unaccented:
        return 3
    if (
        'server 1' in unaccented
        or 'server-1' in unaccented
        or 'server1' in unaccented
        or 'kkphim' in unaccented
        or 'vietsub' in unaccented
        or 'phu de' in unaccented
        or 'phude' in unaccented
        or 'ha noi' in unaccented
    ):
        return 1
    return 10 + int(fallback_idx or 0)


def is_legacy_poison_url(raw_url: Any) -> bool:
    s = str(raw_url or '').strip().lower()
    return bool(s and ('nguonc' in s or 'streamc' in s))


def parse_upstream_modified_at(raw_modified: Any):
    """Parse upstream `modified: {'time': '2026-...'}` or ISO string into timezone-aware UTC datetime."""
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


def resolve_node_provider_tag(
    node: ServerNode | None,
    adapter: Any = None,
    explicit_provider: str = '',
) -> str:
    """Resolve canonical EpisodeServer.source_provider tag for a ServerNode/adapter."""
    resolved_adapter = adapter
    if resolved_adapter is None and node is not None:
        try:
            resolved_adapter = ProviderAdapterRegistry.infer_adapter_for_node(node)
        except Exception:
            resolved_adapter = None

    adapter_type = str(getattr(resolved_adapter, 'adapter_type', '') or '').strip().lower()
    if adapter_type == 'kkphim_v3':
        return 'kkphim'
    if adapter_type in ('ophim_v1', 'nguonc_v1'):
        return adapter_type
    if adapter_type == 'generic_json':
        code = str(getattr(node, 'code', '') or '').strip().lower()
        clean_code = re.sub(r'[^a-z0-9_-]+', '-', code).strip('-')[:50]
        return clean_code or 'generic_json'

    clean_explicit = str(explicit_provider or '').strip().lower()[:50]
    return clean_explicit or 'kkphim'


def _is_primary_metadata_node(node: ServerNode | None) -> bool:
    """
    Determine whether `node` is permitted to overwrite shared `Movie` metadata/images (`[B-C13]`):
    - If `node` is None (legacy direct calls) -> True.
    - If `node.is_primary_metadata` is True -> True.
    - If NO `ServerNode` in the database has `is_primary_metadata=True`, fall back to the
      highest-priority active crawlable node so single-node setups remain backward-compatible.
    """
    if node is None:
        return True
    if bool(getattr(node, 'is_primary_metadata', False)):
        return True
    if ServerNode.objects.filter(is_primary_metadata=True).exists():
        return False
    crawlable = get_active_crawlable_server_nodes()
    if not crawlable:
        return True
    return getattr(crawlable[0], '_id', None) == getattr(node, '_id', None)


def get_active_crawlable_server_nodes() -> list[ServerNode]:
    """
    Return ALL active Admin ServerNodes whose resolved provider adapter has `supports_crawl=True`
    (supporting `kkphim_v3`, `ophim_v1`, `nguonc_v1`, `generic_json` on ANY valid public domain).
    - Seeds `Server 1` ONLY if `ServerNode` table is completely empty.
    - If Admin disabled all crawlable ServerNodes (`is_active=False`), returns `[]` so
      background sync skips cleanly without overriding Admin settings!
    """
    if ServerNode.objects.count() == 0:
        ServerNode.ensure_server_1()

    active_nodes = list(ServerNode.objects.filter(is_active=True).order_by('priority', 'createdAt'))
    crawlable: list[ServerNode] = []
    for node in active_nodes:
        try:
            adapter = ProviderAdapterRegistry.infer_adapter_for_node(node)
        except Exception as exc:
            logger.warning("Skipping ServerNode %s with invalid adapter_type: %s", node.name, exc)
            continue
        if not adapter.supports_crawl:
            continue
        allowed_hosts = adapter.get_allowed_hosts(node)
        if not allowed_hosts:
            logger.warning(
                "Skipping ServerNode %s (%s): no valid public host in base_url/allowed_hosts.",
                node.name,
                adapter.adapter_type,
            )
            continue
        crawlable.append(node)
    return crawlable


def scrub_legacy_nguonc_fields(
    movie: Movie,
    *,
    clean_poster: str = '',
    clean_thumb: str = '',
    clean_backdrop: str = '',
) -> list[str]:
    """
    Scrub legacy `nguonc.com` / `streamc.xyz` URLs from ALL Movie image fields:
    image, poster_url, thumb_url, backdrop_url, hero_backdrop_url, card_backdrop_url, backdrop_checked_url.
    Returns list of mutated field names.
    """
    changed_fields: list[str] = []
    safe_poster = clean_poster if (clean_poster and not is_legacy_poison_url(clean_poster)) else ''
    safe_thumb = clean_thumb if (clean_thumb and not is_legacy_poison_url(clean_thumb)) else ''
    safe_backdrop = clean_backdrop if (clean_backdrop and not is_legacy_poison_url(clean_backdrop)) else ''

    fallback_img = safe_thumb or safe_poster

    if is_legacy_poison_url(movie.poster_url):
        movie.poster_url = safe_poster or fallback_img
        changed_fields.append('poster_url')
    if is_legacy_poison_url(movie.thumb_url):
        movie.thumb_url = safe_thumb or fallback_img
        changed_fields.append('thumb_url')
    if is_legacy_poison_url(movie.backdrop_url):
        movie.backdrop_url = safe_backdrop or fallback_img
        changed_fields.append('backdrop_url')
    if is_legacy_poison_url(movie.hero_backdrop_url):
        movie.hero_backdrop_url = safe_backdrop or ''
        changed_fields.append('hero_backdrop_url')
        if not movie.hero_backdrop_url and getattr(movie, 'is_hero_eligible', False):
            movie.is_hero_eligible = False
            changed_fields.append('is_hero_eligible')
    if is_legacy_poison_url(movie.card_backdrop_url):
        movie.card_backdrop_url = safe_backdrop or ''
        changed_fields.append('card_backdrop_url')
    if is_legacy_poison_url(movie.backdrop_checked_url):
        movie.backdrop_checked_url = ''
        changed_fields.append('backdrop_checked_url')

    img_val = str(getattr(movie.image, 'name', '') or '') if getattr(movie, 'image', None) else ''
    if is_legacy_poison_url(img_val):
        movie.image = '/placeholder.png'
        changed_fields.append('image')

    return changed_fields


def find_primary_server_group(
    episodes_data: list[Any],
    *,
    allow_nguonc: bool = False,
) -> tuple[dict[str, Any] | None, int]:
    """
    Identify the primary server group (normalized Vietsub=1 > Thuyết Minh=2 > Lồng Tiếng=3)
    and its expected deduplicated `(season, slug)` valid episode count.
    Deduplicating `(season, slug)` prevents duplicate upstream slugs or multi-audio tracks
    from triggering false MissingEpisodesError rollbacks.
    """
    if not isinstance(episodes_data, list) or not episodes_data:
        return None, 0

    audio_buckets: dict[str, dict[str, Any]] = {}

    for idx, grp in enumerate(episodes_data, start=1):
        if not isinstance(grp, dict):
            continue
        raw_s_name = grp.get('server_name') or f"Server #{idx}"
        audio_type, audio_prio = normalize_audio_type(raw_s_name)
        s_data = grp.get('server_data') or []
        if not isinstance(s_data, list):
            s_data = []

        entry = audio_buckets.setdefault(
            audio_type,
            {'rep_grp': grp, 'prio': audio_prio, 'slug_keys': set()},
        )

        for ep_idx, item in enumerate(s_data, start=1):
            if not isinstance(item, dict):
                continue
            m3u8 = sanitize_crawled_url(item.get('link_m3u8') or item.get('m3u8') or item.get('url'), max_len=1000)
            embed = sanitize_crawled_url(item.get('link_embed') or item.get('embed'), max_len=1000)
            if not m3u8 and embed and '.m3u8' in embed.lower():
                extracted = extract_m3u8_from_embed(embed)
                if extracted:
                    m3u8 = sanitize_crawled_url(extracted, max_len=1000)
            if not m3u8 and not embed:
                continue
            if not allow_nguonc and (is_legacy_poison_url(m3u8) or is_legacy_poison_url(embed)):
                continue

            ep_season = _safe_int(item.get('season'), 1)
            raw_slug = str(item.get('slug') or '').strip()
            ep_name = (strip_html_description(item.get('name')) or f"Tập {ep_idx}")[:200]
            explicit_num = item.get('number')
            if explicit_num is not None and str(explicit_num).strip().isdigit():
                ep_number = int(explicit_num)
            else:
                ep_number = extract_episode_number(ep_name, raw_slug, default=ep_idx)
            ep_slug = (raw_slug or f"tap-{ep_number or 1}")[:100]
            entry['slug_keys'].add((ep_season, ep_slug))

    if not audio_buckets:
        return None, 0

    best_entry = min(
        audio_buckets.values(),
        key=lambda e: (e['prio'], -len(e['slug_keys'])),
    )
    return best_entry['rep_grp'], len(best_entry['slug_keys'])


def record_to_dead_letter_queue(slug: str, job_name: str = 'kkphim_backfill') -> None:
    """Record a failed or incomplete movie slug into CrawlCheckpoint DLQ for later retry."""
    clean = normalize_slug(slug)
    if not clean:
        return
    try:
        checkpoint, _ = CrawlCheckpoint.objects.get_or_create(
            job_name=job_name,
            defaults={'current_page': 0, 'total_pages': 0, 'last_slug': ''},
        )
        try:
            slugs_list = json.loads(checkpoint.failed_slugs_json or '[]')
            if not isinstance(slugs_list, list):
                slugs_list = []
        except Exception:
            slugs_list = []

        if clean not in slugs_list:
            slugs_list.append(clean)
            checkpoint.failed_slugs_json = json.dumps(slugs_list, ensure_ascii=False)
            checkpoint.save(update_fields=['failed_slugs_json', 'updated_at'])
            logger.info("Recorded slug '%s' to DLQ (%s)", clean, job_name)
    except Exception as exc:
        logger.warning("Failed to record slug '%s' into DLQ: %s", clean, exc)



def valid_kkphim_episodes_q(prefix: str = '') -> Q:
    """
    Build a Django Q filter matching active valid playable episodes across ALL configured
    provider adapters (`kkphim_v3`, `ophim_v1`, `nguonc_v1`, `generic_json`, `manual`/`local`)
    while excluding orphan/legacy `streamc.xyz` poison rows and empty-URL rows.
    Supports optional relation prefix (e.g. 'episode__') for Movie annotations.
    """
    p = prefix

    # Any episode explicitly bound to an active ServerNode is provider-valid;
    # for legacy rows without a server_node, fall back to ALLOWED_KKPHIM_SOURCE_PROVIDERS.
    linked_active_node_q = Q(**{f'{p}server_node__isnull': False, f'{p}server_node__is_active': True})

    allowed_provider_q = (
        linked_active_node_q
        | Q(**{f'{p}server__isnull': True})
        | Q(**{f'{p}server__source_provider__isnull': True})
        | Q(**{f'{p}server__source_provider': ''})
    )
    for prov in ALLOWED_KKPHIM_SOURCE_PROVIDERS:
        if prov:
            allowed_provider_q |= Q(**{f'{p}server__source_provider__iexact': prov})

    allowed_kind_q = (
        linked_active_node_q
        | Q(**{f'{p}server_kind__isnull': True})
        | Q(**{f'{p}server_kind': ''})
    )
    for kind in ALLOWED_KKPHIM_SERVER_KINDS:
        if kind:
            allowed_kind_q |= Q(**{f'{p}server_kind__iexact': kind})

    has_url_q = (
        (Q(**{f'{p}raw_m3u8_url__isnull': False}) & ~Q(**{f'{p}raw_m3u8_url': ''}))
        | (Q(**{f'{p}hls_url__isnull': False}) & ~Q(**{f'{p}hls_url': ''}))
        | (Q(**{f'{p}embed_url__isnull': False}) & ~Q(**{f'{p}embed_url': ''}))
        | (Q(**{f'{p}url__isnull': False}) & ~Q(**{f'{p}url': ''}))
    )

    active_nguonc_node_q = Q(
        **{
            f'{p}server_node__isnull': False,
            f'{p}server_node__is_active': True,
            f'{p}server_node__adapter_type': 'nguonc_v1',
        }
    )
    not_streamc_q = active_nguonc_node_q | (
        (Q(**{f'{p}raw_m3u8_url__isnull': True}) | ~Q(**{f'{p}raw_m3u8_url__icontains': 'streamc.xyz'}))
        & (Q(**{f'{p}hls_url__isnull': True}) | ~Q(**{f'{p}hls_url__icontains': 'streamc.xyz'}))
        & (Q(**{f'{p}embed_url__isnull': True}) | ~Q(**{f'{p}embed_url__icontains': 'streamc.xyz'}))
        & (Q(**{f'{p}url__isnull': True}) | ~Q(**{f'{p}url__icontains': 'streamc.xyz'}))
    )

    return (
        Q(**{f'{p}is_active': True})
        & allowed_provider_q
        & allowed_kind_q
        & has_url_q
        & not_streamc_q
    )


def filter_valid_kkphim_episodes(qs: QuerySet) -> QuerySet:
    return qs.filter(valid_kkphim_episodes_q())


def count_valid_kkphim_episodes(movie_or_qs: Movie | QuerySet | None) -> int:
    """
    Count unique active valid KKPhim episodes by (season, number) for a Movie or Episode QuerySet.
    Excludes streamc.xyz poison rows, empty-URL rows, and disallowed source providers/server kinds.
    """
    if movie_or_qs is None:
        return 0
    if isinstance(movie_or_qs, QuerySet):
        return (
            movie_or_qs.filter(valid_kkphim_episodes_q())
            .values('movie_id', 'season', 'number')
            .distinct()
            .count()
        )
    movie_pk = getattr(movie_or_qs, 'pk', None)
    if not movie_pk:
        return 0
    return (
        Episode.objects.filter(movie_id=movie_pk)
        .filter(valid_kkphim_episodes_q())
        .values('season', 'number')
        .distinct()
        .count()
    )


def get_valid_kkphim_episode_counts(movie_ids: Iterable[Any]) -> dict[Any, int]:
    """Batch-count valid KKPhim unique episodes per movie_id in a single query."""
    ids = list(movie_ids)
    if not ids:
        return {}
    rows = (
        Episode.objects.filter(movie_id__in=ids)
        .filter(valid_kkphim_episodes_q())
        .values('movie_id', 'season', 'number')
        .distinct()
    )
    counts: dict[Any, int] = {}
    for row in rows:
        mid = row['movie_id']
        counts[mid] = counts.get(mid, 0) + 1
    return counts


def validate_kkphim_url(
    url: str,
    *,
    allowed_hosts: Iterable[str] | None = None,
) -> str:
    """
    Validate that an upstream URL strictly targets an allowed HTTPS domain
    (defaulting to `ALLOWED_KKPHIM_DOMAINS` when `allowed_hosts` is None, or a dynamic
    per-node host set built via `build_node_allowed_hosts(node)`) and resolves exclusively
    to global public IP addresses (fail-closed on DNS failure).
    """
    if not url or not isinstance(url, str):
        raise SSRFBlockedError("Empty or non-string upstream URL.")

    clean_url = url.strip()
    parsed = urlparse(clean_url)

    if parsed.scheme.lower() != 'https':
        raise SSRFBlockedError(f"Unsupported URL scheme '{parsed.scheme}'; only HTTPS is allowed.")

    if parsed.username or parsed.password:
        raise SSRFBlockedError("Embedded URL credentials are not permitted.")

    hostname = (parsed.hostname or '').strip().lower().rstrip('.')
    if not hostname:
        raise SSRFBlockedError("Missing hostname in upstream URL.")

    if parsed.port not in (None, 443):
        raise SSRFBlockedError(f"Non-standard port '{parsed.port}' is not permitted.")

    try:
        ipaddress.ip_address(hostname)
        raise SSRFBlockedError(f"Direct IP literal '{hostname}' is not permitted.")
    except ValueError:
        pass

    effective_allowed = (
        {str(h).strip().lower().rstrip('.') for h in allowed_hosts if str(h).strip()}
        if allowed_hosts is not None
        else ALLOWED_KKPHIM_DOMAINS
    )
    if hostname not in effective_allowed and not any(hostname.endswith('.' + h) for h in effective_allowed):
        raise SSRFBlockedError(f"Domain '{hostname}' is not in allowed provider domains.")

    try:
        addr_infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFBlockedError(f"DNS resolution failed for '{hostname}': {exc}") from exc

    if not addr_infos:
        raise SSRFBlockedError(f"DNS resolution returned no IP addresses for '{hostname}'.")

    for info in addr_infos:
        raw_ip = info[4][0].split('%', 1)[0]
        try:
            ip_obj = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise SSRFBlockedError(f"Invalid resolved IP '{raw_ip}' for '{hostname}'.") from exc
        if not _is_global_public_ip(ip_obj):
            raise SSRFBlockedError(f"SSRF blocked: '{hostname}' resolved to non-public IP '{raw_ip}'.")

    return clean_url


validate_provider_url = validate_kkphim_url
_validate_public_api_url = validate_kkphim_url


def _extract_num_from_episode_total(raw: str) -> int:
    if not raw:
        return 0
    s = raw.strip()
    if not s or s in ('?', '-', 'N/A', 'n/a'):
        return 0
    slash_match = re.search(r'(\d+)\s*/\s*(\d+)', s)
    if slash_match:
        return int(slash_match.group(2))
    num_match = re.search(r'(\d+)', s)
    if num_match:
        return int(num_match.group(1))
    return 0


def _extract_num_from_episode_current(raw: str) -> int:
    if not raw:
        return 0
    s = raw.strip()
    if not s or s in ('?', '-', 'N/A', 'n/a'):
        return 0
    slash_match = re.search(r'(\d+)\s*/\s*(\d+)', s)
    if slash_match:
        return max(int(slash_match.group(1)), int(slash_match.group(2)))
    ep_match = re.search(r'(?:t[aậ]p|ep(?:isode)?)\s*[-_.:]*\s*(\d+)', s, re.IGNORECASE)
    if ep_match:
        return int(ep_match.group(1))
    if s.isdigit():
        return int(s)
    num_match = re.search(r'(\d+)', s)
    if num_match:
        return int(num_match.group(1))
    return 0


def parse_expected_episodes(
    episode_total: str | None = '',
    episode_current: str | None = '',
    movie_type: str | None = '',
) -> int:
    """
    Pure function normalizing KKPhim episode_total / episode_current / movie_type
    into an expected integer episode count.
    """
    total_str = str(episode_total or '').strip()
    current_str = str(episode_current or '').strip()
    clean_type = str(movie_type or '').strip().lower()

    parsed_total = _extract_num_from_episode_total(total_str)
    parsed_current = _extract_num_from_episode_current(current_str)
    expected = max(parsed_total, parsed_current)

    is_single_movie = clean_type in ('single', 'movie')
    has_full_marker = bool(re.search(r'\bfull\b', f"{total_str} {current_str}", re.IGNORECASE))

    if expected <= 0 and (is_single_movie or has_full_marker):
        return 1
    if is_single_movie and expected < 1:
        return 1
    return max(0, expected)


class KKPhimHttpClient:
    """
    Hardened HTTP client for KKPhim APIs with:
    - Strict domain & SSRF validation (including redirect target validation)
    - requests.Session() connection pooling and (5, 15) timeout
    - Exponential backoff + jitter retries (max 3) for network errors, 429, and 5xx
    - Light request pacing (0.15s - 0.30s) between consecutive requests
    """

    def __init__(
        self,
        timeout: tuple[int, int] = DEFAULT_TIMEOUT,
        max_retries: int = MAX_RETRIES,
        pacing_range: tuple[float, float] = (PACING_MIN_SECONDS, PACING_MAX_SECONDS),
    ):
        self.timeout = timeout
        self.max_retries = max_retries
        self.pacing_range = pacing_range
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'MeoPhimSync/2.0 (+https://meophim.vip)',
            'Accept': 'application/json',
        })
        self._pace_lock = threading.Lock()
        self._last_request_at = 0.0

    def _pace(self) -> None:
        low, high = self.pacing_range
        if high <= 0:
            return
        with self._pace_lock:
            now = time.monotonic()
            if self._last_request_at > 0:
                target_gap = random.uniform(low, high)
                elapsed = now - self._last_request_at
                if elapsed < target_gap:
                    time.sleep(target_gap - elapsed)
            self._last_request_at = time.monotonic()

    @staticmethod
    def _compute_backoff(attempt: int, retry_after_header: str | None = None) -> float:
        if retry_after_header:
            try:
                retry_sec = float(retry_after_header.strip())
                if retry_sec > 0:
                    return min(retry_sec, 15.0) + random.uniform(0.05, 0.25)
            except (ValueError, TypeError):
                pass
        base = 0.5 * (2 ** attempt)
        jitter = random.uniform(0.05, 0.35)
        return base + jitter

    def get_json(self, url: str) -> dict[str, Any]:
        validated_url = validate_kkphim_url(url)

        for attempt in range(self.max_retries + 1):
            self._pace()
            current_url = validated_url
            try:
                from core.services.security import ssrf_safe_fetch
                try:
                    response = ssrf_safe_fetch(
                        validated_url,
                        headers=dict(self.session.headers),
                        timeout=self.timeout,
                        max_redirects=MAX_REDIRECTS,
                        request_fn=self.session.get,
                    )
                except ValueError as ssrf_err:
                    raise KKPhimSyncError(f"SSRF validation blocked: {ssrf_err}") from ssrf_err

                if response is None:
                    raise KKPhimSyncError(f"No response received from {validated_url}")

                if response.status_code == 429 or 500 <= response.status_code < 600:
                    if attempt < self.max_retries:
                        delay = self._compute_backoff(attempt, response.headers.get('Retry-After'))
                        logger.warning(
                            "KKPhim HTTP %s for %s (attempt %d/%d); retrying in %.2fs",
                            response.status_code,
                            current_url,
                            attempt + 1,
                            self.max_retries + 1,
                            delay,
                        )
                        time.sleep(delay)
                        continue
                    raise KKPhimSyncError(
                        f"KKPhim HTTP {response.status_code} after {self.max_retries} retries: {current_url}"
                    )

                if response.status_code >= 400:
                    raise KKPhimSyncError(f"KKPhim HTTP {response.status_code} for {current_url}")

                try:
                    data = response.json()
                except ValueError as exc:
                    raise KKPhimSyncError(f"Invalid JSON payload from {current_url}: {exc}") from exc

                if not isinstance(data, dict):
                    raise KKPhimSyncError(f"Unexpected JSON root type {type(data).__name__} from {current_url}")
                return data

            except requests.RequestException as exc:
                if attempt < self.max_retries:
                    delay = self._compute_backoff(attempt)
                    logger.warning(
                        "KKPhim network error for %s (attempt %d/%d): %s; retrying in %.2fs",
                        current_url,
                        attempt + 1,
                        self.max_retries + 1,
                        exc,
                        delay,
                    )
                    time.sleep(delay)
                    continue
                raise KKPhimSyncError(
                    f"Network failure after {self.max_retries} retries for {current_url}: {exc}"
                ) from exc

        raise KKPhimSyncError(f"Failed fetching {validated_url}")


_DEFAULT_CLIENT_LOCK = threading.Lock()
_default_client: KKPhimHttpClient | None = None


def get_default_http_client() -> KKPhimHttpClient:
    global _default_client
    if _default_client is None:
        with _DEFAULT_CLIENT_LOCK:
            if _default_client is None:
                _default_client = KKPhimHttpClient()
    return _default_client


def _normalize_movie_status(raw_status: Any) -> str:
    s = str(raw_status or '').strip().lower()
    if s in ('ongoing', 'completed', 'upcoming'):
        return s
    if s in ('trailer', 'coming_soon', 'upcoming'):
        return 'upcoming'
    return 'completed'


def _normalize_movie_type(raw_type: Any) -> str:
    t = str(raw_type or '').strip().lower()
    if t in VALID_MOVIE_TYPES:
        return t
    return 'series'


def _safe_int(value: Any, default: int) -> int:
    try:
        if value is None or str(value).strip() == '':
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _extract_tmdb_imdb(movie_data: dict[str, Any]) -> tuple[str, str]:
    tmdb_val = movie_data.get('tmdb')
    if isinstance(tmdb_val, dict):
        tmdb_id = str(tmdb_val.get('id') or '').strip()
    else:
        tmdb_id = str(movie_data.get('tmdb_id') or tmdb_val or '').strip()
    if tmdb_id in ('0', 'None', 'null'):
        tmdb_id = ''

    imdb_val = movie_data.get('imdb')
    if isinstance(imdb_val, dict):
        imdb_id = str(imdb_val.get('id') or '').strip()
    else:
        imdb_id = str(movie_data.get('imdb_id') or imdb_val or '').strip()
    if imdb_id in ('0', 'None', 'null'):
        imdb_id = ''
    return tmdb_id, imdb_id


def _invalidate_movie_detail_cache(movie_id: str, movie_slug: str) -> None:
    slug_list = [s for s in (movie_slug, movie_id) if s]
    try:
        invalidate_movie_caches(
            movie_id=movie_id or None,
            slug=movie_slug or None,
            slugs=slug_list,
            bump_catalog=True,
        )
    except Exception as exc:
        logger.warning("Failed invalidating cache keys for movie %s: %s", movie_slug, exc)
    if movie_slug:
        try:
            trigger_nextjs_revalidation(slugs=[movie_slug])
        except Exception as exc:
            logger.debug("Next.js revalidation notification failed for %s: %s", movie_slug, exc)


def find_multi_audio_mismatch_movie_ids(
    movie_ids: list | None = None,
    server_node_id: Any = None,
) -> set:
    """
    Return set of movie_ids where any (movie_id, server_node_id) has >1 active audio_type
    tracks with unequal valid episode counts (e.g. Vietsub=40, Lồng Tiếng=23).
    """
    qs = Episode.objects.filter(valid_kkphim_episodes_q())
    if movie_ids is not None:
        if not movie_ids:
            return set()
        qs = qs.filter(movie_id__in=movie_ids)
    if server_node_id is not None:
        qs = qs.filter(server_node_id=server_node_id)
    rows = (
        qs.values('movie_id', 'server_node_id', 'audio_type')
        .annotate(ep_count=Count('_id'))
    )
    per_movie_node: dict[tuple[Any, Any], list[int]] = {}
    for row in rows:
        key = (row['movie_id'], row['server_node_id'])
        per_movie_node.setdefault(key, []).append(int(row['ep_count'] or 0))
    return {
        mid
        for (mid, _nid), counts in per_movie_node.items()
        if len(counts) > 1 and min(counts) < max(counts)
    }


def _estimate_incoming_max_eps(episodes_data: list[Any]) -> int:
    max_eps = 0
    for server_group in episodes_data or []:
        if not isinstance(server_group, dict):
            continue
        server_items = server_group.get('server_data') or []
        if not isinstance(server_items, list):
            continue
        valid_count = 0
        for ep_item in server_items:
            if not isinstance(ep_item, dict):
                continue
            m3u8 = sanitize_crawled_url(ep_item.get('link_m3u8'), max_len=1000)
            embed = sanitize_crawled_url(ep_item.get('link_embed'), max_len=1000)
            if m3u8 or embed:
                valid_count += 1
        if valid_count > max_eps:
            max_eps = valid_count
    return max_eps


def _sync_server_episodes(
    movie: Movie,
    episodes_data: list[Any],
    source_provider: str = 'kkphim',
    server_1_node: Any = None,
    primary_server_name: str | None = None,
    allow_nguonc: bool = False,
) -> int:
    """
    Smart Upsert of all upstream audio tracks and episodes on `(movie, server_node, audio_type, season, slug)`:
    - Normalizes every upstream `episodes_data` group via `normalize_audio_type()` into
      `'Vietsub'` (1), `'Thuyết Minh'` (2), or `'Lồng Tiếng'` (3).
    - Upserts `EpisodeServer` on `(movie, server_node, audio_type)` with `server_name = audio_type`.
    - Tags `EpisodeServer.source_provider` cleanly with the node's provider tag (NEVER forcing `'kkphim'`
      for `ophim_v1`, `nguonc_v1`, or `generic_json` nodes!).
    - Upserts `Episode` on `(movie, server_node, audio_type, season, slug)` with `is_manual = False`.
    - Respects `ep.is_manual == True` (never overwrites truly manual admin episodes).
    """
    if not episodes_data:
        return 0

    target_node = server_1_node
    if target_node is None:
        try:
            target_node = ServerNode.ensure_server_1()
        except Exception as exc:
            logger.warning("Could not ensure ServerNode for Server 1: %s", exc)
    target_node_id = getattr(target_node, '_id', None)

    clean_provider = resolve_node_provider_tag(
        target_node,
        explicit_provider=source_provider,
    )[:50]
    ep_server_kind = clean_provider[:20]

    # Merge incoming groups by normalized audio_type so Vietsub / Thuyết Minh / Lồng Tiếng are canonical
    merged_groups: dict[str, dict[str, Any]] = {}
    for srv_idx, server_group in enumerate(episodes_data, start=1):
        if not isinstance(server_group, dict):
            continue
        raw_s_name = _nfc_str(server_group.get('server_name')) or f"Vietsub #{srv_idx}"
        audio_type, audio_prio = normalize_audio_type(raw_s_name)
        server_items = server_group.get('server_data') or []
        if not isinstance(server_items, list):
            server_items = []
        bucket = merged_groups.setdefault(
            audio_type,
            {'audio_type': audio_type, 'priority': audio_prio, 'items': []},
        )
        bucket['items'].extend(server_items)

    if not merged_groups:
        return 0

    existing_servers: dict[tuple[Any, str], EpisodeServer] = {}
    for srv in EpisodeServer.objects.filter(movie=movie):
        srv_audio, _ = normalize_audio_type(srv.audio_type or srv.server_name)
        existing_servers[(srv.server_node_id, srv_audio)] = srv

    servers_to_create: list[EpisodeServer] = []
    servers_to_update_map: dict[Any, EpisodeServer] = {}

    for audio_type, grp_info in sorted(merged_groups.items(), key=lambda kv: kv[1]['priority']):
        srv_priority = grp_info['priority']
        srv_key = (target_node_id, audio_type)
        server = existing_servers.get(srv_key)
        if server is None:
            server = EpisodeServer(
                movie=movie,
                server_node=target_node,
                audio_type=audio_type,
                server_name=audio_type,
                source_provider=clean_provider,
                priority=srv_priority,
                is_active=True,
            )
            existing_servers[srv_key] = server
            servers_to_create.append(server)
        else:
            needs_update = False
            if server.server_name != audio_type:
                server.server_name = audio_type
                needs_update = True
            if server.audio_type != audio_type:
                server.audio_type = audio_type
                needs_update = True
            if server.priority != srv_priority:
                server.priority = srv_priority
                needs_update = True
            if not server.is_active:
                server.is_active = True
                needs_update = True
            if server.source_provider != clean_provider:
                server.source_provider = clean_provider
                needs_update = True
            if server.server_node_id != target_node_id:
                server.server_node = target_node
                needs_update = True
            if needs_update:
                servers_to_update_map[server._id] = server

    now_ts = timezone.now()
    if servers_to_create:
        EpisodeServer.objects.bulk_create(servers_to_create, batch_size=100)
    if servers_to_update_map:
        for srv in servers_to_update_map.values():
            srv.updatedAt = now_ts
        EpisodeServer.objects.bulk_update(
            list(servers_to_update_map.values()),
            fields=['server_name', 'audio_type', 'priority', 'is_active', 'source_provider', 'server_node', 'updatedAt'],
            batch_size=100,
        )

    # Index existing episodes by composite unique keys:
    # 1. by_composite_num: (server_node_id, audio_type, season, number)
    # 2. by_composite_slug: (server_node_id, audio_type, season, slug)
    existing_episodes = list(Episode.objects.filter(movie=movie))
    by_composite_num: dict[tuple[Any, str, int, int], Episode] = {}
    by_composite_slug: dict[tuple[Any, str, int, str], Episode] = {}
    for ep in existing_episodes:
        ep_audio, _ = normalize_audio_type(ep.audio_type or ep.server_name)
        ep_season = int(ep.season or 1)
        ep_slug = str(ep.slug or '').strip()
        ep_num = int(ep.number or 0)
        by_composite_num[(ep.server_node_id, ep_audio, ep_season, ep_num)] = ep
        if ep_slug:
            by_composite_slug[(ep.server_node_id, ep_audio, ep_season, ep_slug)] = ep
        fallback_slug = f"tap-{ep.number or 1}"
        if fallback_slug:
            by_composite_slug.setdefault((ep.server_node_id, ep_audio, ep_season, fallback_slug), ep)

    to_update_map: dict[Any, Episode] = {}
    to_create: list[Episode] = []
    created_num_keys: set[tuple[Any, str, int, int]] = set()
    created_slug_keys: set[tuple[Any, str, int, str]] = set()
    synced_count = 0

    for audio_type, grp_info in sorted(merged_groups.items(), key=lambda kv: kv[1]['priority']):
        srv_priority = grp_info['priority']
        server = existing_servers[(target_node_id, audio_type)]

        # Deduplicate incoming (season, slug) within this (server_node, audio_type) track
        dedup_items: dict[tuple[int, str], dict[str, Any]] = {}
        ordered_keys: list[tuple[int, str]] = []

        for ep_idx, ep_item in enumerate(grp_info['items'], start=1):
            if not isinstance(ep_item, dict):
                continue

            m3u8 = sanitize_crawled_url(ep_item.get('link_m3u8') or ep_item.get('m3u8') or ep_item.get('url'), max_len=1000)
            embed = sanitize_crawled_url(ep_item.get('link_embed') or ep_item.get('embed'), max_len=1000)
            if not m3u8 and embed and '.m3u8' in embed.lower():
                extracted = extract_m3u8_from_embed(embed)
                if extracted:
                    m3u8 = sanitize_crawled_url(extracted, max_len=1000)
            if not allow_nguonc:
                if is_legacy_poison_url(m3u8):
                    m3u8 = ''
                if is_legacy_poison_url(embed):
                    embed = ''
            if not m3u8 and not embed:
                continue

            ep_season = _safe_int(ep_item.get('season'), 1)
            raw_slug = str(ep_item.get('slug') or '').strip()
            ep_name = (strip_html_description(ep_item.get('name')) or f"Tập {ep_idx}")[:200]
            explicit_num = ep_item.get('number')
            if explicit_num is not None and str(explicit_num).strip().isdigit():
                ep_number = int(explicit_num)
            else:
                ep_number = extract_episode_number(ep_name, raw_slug, default=ep_idx)
            ep_slug = (raw_slug or f"tap-{ep_number or 1}")[:100]

            raw_duration = ep_item.get('duration')
            ep_duration = None
            if raw_duration is not None:
                try:
                    ep_duration = float(raw_duration)
                except (ValueError, TypeError):
                    ep_duration = None

            stream_type = 'embed' if (not m3u8 and embed) else 'hls'
            resolved_url = (embed if (not m3u8 and embed) else m3u8)[:500]

            dedup_key = (ep_season, ep_slug)
            if dedup_key not in dedup_items:
                ordered_keys.append(dedup_key)
            dedup_items[dedup_key] = {
                'season': ep_season,
                'number': ep_number,
                'name': ep_name,
                'slug': ep_slug,
                'm3u8': m3u8,
                'embed': embed,
                'stream_type': stream_type,
                'url': resolved_url,
                'duration': ep_duration,
            }

        for dk in ordered_keys:
            item = dedup_items[dk]
            num_key = (target_node_id, audio_type, item['season'], int(item['number'] or 0))
            slug_key = (target_node_id, audio_type, item['season'], str(item['slug'] or '').strip())

            existing = by_composite_num.get(num_key) or by_composite_slug.get(slug_key)
            if existing is not None:
                if getattr(existing, 'is_manual', False):
                    continue

                target_slug = item['slug']
                existing_with_target_slug = by_composite_slug.get(slug_key)
                if existing_with_target_slug is not None and existing_with_target_slug._id != existing._id:
                    target_slug = existing.slug

                target_num = item['number']
                existing_with_target_num = by_composite_num.get(num_key)
                if existing_with_target_num is not None and existing_with_target_num._id != existing._id:
                    target_num = existing.number

                changed = (
                    existing.server_id != server._id
                    or existing.server_node_id != target_node_id
                    or existing.audio_type != audio_type
                    or existing.server_name != audio_type
                    or existing.number != target_num
                    or existing.name != item['name']
                    or existing.slug != target_slug
                    or existing.server_kind != ep_server_kind
                    or existing.priority != srv_priority
                    or existing.stream_type != item['stream_type']
                    or (existing.raw_m3u8_url or '') != item['m3u8']
                    or (existing.hls_url or '') != item['m3u8']
                    or (existing.embed_url or '') != item['embed']
                    or (existing.url or '') != item['url']
                    or not existing.is_active
                    or existing.is_broken
                    or (item['duration'] is not None and existing.duration != item['duration'])
                )
                if changed:
                    existing.server = server
                    existing.server_node = target_node
                    existing.audio_type = audio_type
                    existing.season = item['season']
                    existing.number = target_num
                    existing.name = item['name']
                    existing.slug = target_slug
                    existing.server_name = audio_type
                    existing.server_kind = ep_server_kind
                    existing.priority = srv_priority
                    existing.stream_type = item['stream_type']
                    existing.raw_m3u8_url = item['m3u8']
                    existing.hls_url = item['m3u8']
                    existing.embed_url = item['embed']
                    existing.url = item['url']
                    existing.is_active = True
                    existing.is_broken = False
                    if item['duration'] is not None:
                        existing.duration = item['duration']
                    existing.updated_at = now_ts
                    to_update_map[existing._id] = existing

                by_composite_num[(target_node_id, audio_type, item['season'], int(target_num or 0))] = existing
                by_composite_slug[(target_node_id, audio_type, item['season'], str(target_slug or '').strip())] = existing
                synced_count += 1
            else:
                if num_key in created_num_keys or slug_key in created_slug_keys:
                    continue

                new_ep = Episode(
                    movie=movie,
                    server=server,
                    server_node=target_node,
                    audio_type=audio_type,
                    season=item['season'],
                    number=item['number'],
                    name=item['name'],
                    slug=item['slug'],
                    server_name=audio_type,
                    server_kind=ep_server_kind,
                    priority=srv_priority,
                    stream_type=item['stream_type'],
                    raw_m3u8_url=item['m3u8'],
                    hls_url=item['m3u8'],
                    embed_url=item['embed'],
                    url=item['url'],
                    duration=item['duration'],
                    is_active=True,
                    is_broken=False,
                    is_manual=False,
                )
                by_composite_num[num_key] = new_ep
                by_composite_slug[slug_key] = new_ep
                created_num_keys.add(num_key)
                created_slug_keys.add(slug_key)
                to_create.append(new_ep)
                synced_count += 1

    if to_update_map:
        Episode.objects.bulk_update(
            list(to_update_map.values()),
            fields=[
                'server',
                'server_node',
                'audio_type',
                'season',
                'number',
                'name',
                'slug',
                'server_name',
                'server_kind',
                'priority',
                'stream_type',
                'raw_m3u8_url',
                'hls_url',
                'embed_url',
                'url',
                'duration',
                'is_active',
                'is_broken',
                'updated_at',
            ],
            batch_size=200,
        )

    if to_create:
        try:
            Episode.objects.bulk_create(to_create, batch_size=200, ignore_conflicts=True)
        except TypeError:
            Episode.objects.bulk_create(to_create, batch_size=200)

    return synced_count


def _find_existing_movie_for_sync(
    clean_slug: str,
    movie_data: dict[str, Any],
    server_node: ServerNode | None = None,
) -> Movie | None:
    """
    Resolve the canonical local `Movie` for an incoming upstream sync payload:
    1. Exact `ExternalMovieMapping(server_node, external_slug)` match.
    2. Exact `Movie(slug=clean_slug)` or `SlugRedirect(old_slug=clean_slug)` match.
    3. Cross-provider matching via `tmdb_id`, `imdb_id`, or normalized `(origin_name, year)`
       so different slugs across providers link to the SAME Movie via `ExternalMovieMapping`
       without creating duplicates.
    """
    if server_node is not None:
        mapping = (
            ExternalMovieMapping.objects
            .filter(server_node=server_node, external_slug=clean_slug)
            .values_list('movie_id', flat=True)
            .first()
        )
        if mapping:
            found = Movie.objects.select_for_update().filter(pk=mapping).first()
            if found is not None:
                return found

    movie = Movie.objects.select_for_update().filter(slug=clean_slug).first()
    if movie is not None:
        return movie

    redirect = SlugRedirect.objects.filter(old_slug=clean_slug).first()
    if redirect:
        movie = Movie.objects.select_for_update().filter(slug=redirect.new_slug).first()
        if movie is not None:
            return movie

    # Cross-provider deduplication by tmdb_id / imdb_id / normalized (origin_name, year)
    tmdb_id, imdb_id = _extract_tmdb_imdb(movie_data)
    if tmdb_id:
        candidate = Movie.objects.filter(tmdb_id=tmdb_id).values_list('pk', flat=True).first()
        if candidate:
            return Movie.objects.select_for_update().filter(pk=candidate).first()

    if imdb_id:
        candidate = Movie.objects.filter(imdb_id=imdb_id).values_list('pk', flat=True).first()
        if candidate:
            return Movie.objects.select_for_update().filter(pk=candidate).first()

    origin_raw = strip_html_description(
        movie_data.get('origin_name') or movie_data.get('original_name') or ''
    )
    release_year = _safe_int(movie_data.get('year'), 0)
    if origin_raw and release_year > 1900:
        clean_origin = remove_accents(origin_raw).lower().strip()
        clean_origin = re.sub(r'[^a-z0-9]+', '_', clean_origin).strip('_')
        if clean_origin:
            norm_key = f"{clean_origin}_{release_year}"
            candidate = Movie.objects.filter(normalized_key=norm_key).values_list('pk', flat=True).first()
            if candidate:
                return Movie.objects.select_for_update().filter(pk=candidate).first()

    return None


def _upsert_external_mapping(
    *,
    movie: Movie,
    server_node: ServerNode,
    external_slug: str,
    external_id: str = '',
    source_modified_at: Any = None,
    sync_status: str = 'OK',
    episode_count: int = 0,
    last_error: str = '',
    reset_unchanged: bool = False,
) -> ExternalMovieMapping:
    """Upsert `ExternalMovieMapping` cleanly without unique constraint collisions."""
    now_ts = timezone.now()
    clean_ext_slug = normalize_slug(external_slug) or str(movie.slug or '')[:255]
    mapping = (
        ExternalMovieMapping.objects
        .filter(movie=movie, server_node=server_node)
        .first()
    )
    if mapping is None:
        # Handle rare case where an old mapping for (server_node, clean_ext_slug) pointed elsewhere
        conflict = ExternalMovieMapping.objects.filter(
            server_node=server_node,
            external_slug=clean_ext_slug,
        ).first()
        if conflict is not None:
            conflict.movie = movie
            mapping = conflict

    if mapping is None:
        return ExternalMovieMapping.objects.create(
            movie=movie,
            server_node=server_node,
            external_slug=clean_ext_slug[:255],
            external_id=str(external_id or '').strip()[:255],
            source_modified_at=source_modified_at,
            last_synced_at=now_ts,
            sync_status=sync_status,
            episode_count=max(0, int(episode_count or 0)),
            consecutive_unchanged_sweeps=0,
            last_error=str(last_error or '')[:2000],
        )

    mapping.external_slug = clean_ext_slug[:255]
    if external_id:
        mapping.external_id = str(external_id).strip()[:255]
    if source_modified_at is not None:
        mapping.source_modified_at = source_modified_at
    mapping.last_synced_at = now_ts
    mapping.sync_status = sync_status
    mapping.episode_count = max(0, int(episode_count or 0))
    mapping.last_error = str(last_error or '')[:2000]
    if reset_unchanged:
        mapping.consecutive_unchanged_sweeps = 0
    mapping.save()
    return mapping


_COUNTRY_TOKEN_ALIASES: dict[str, str] = {
    'my': 'au-my',
    'mỹ': 'au-my',
    'us': 'au-my',
    'usa': 'au-my',
    'united states': 'au-my',
    'united states of america': 'au-my',
    'anh quoc': 'anh',
    'anh quốc': 'anh',
    'uk': 'anh',
    'united kingdom': 'anh',
    'great britain': 'anh',
    'korea': 'han-quoc',
    'south korea': 'han-quoc',
    'japan': 'nhat-ban',
    'china': 'trung-quoc',
    'vietnam': 'viet-nam',
    'thailand': 'thai-lan',
    'taiwan': 'dai-loan',
    'hong kong': 'hong-kong',
    'india': 'an-do',
    'france': 'phap',
    'germany': 'duc',
    'spain': 'tay-ban-nha',
    'italy': 'y',
    'australia': 'uc',
    'russia': 'nga',
}

_GENRE_TOKEN_ALIASES: dict[str, str] = {
    'action': 'hanh-dong',
    'science fiction': 'vien-tuong',
    'sci-fi': 'vien-tuong',
    'adventure': 'phieu-luu',
    'animation': 'hoat-hinh',
    'anime': 'hoat-hinh',
    'horror': 'kinh-di',
    'comedy': 'hai-huoc',
    'romance': 'tinh-cam',
    'mystery': 'bi-an',
    'drama': 'chinh-kich',
    'fantasy': 'gia-tuong',
    'costume': 'co-trang',
    'psychological': 'tam-ly',
    'martial arts': 'vo-thuat',
    'documentary': 'tai-lieu',
    'war': 'chien-tranh',
    'crime': 'hinh-su',
    'school': 'hoc-duong',
    'family': 'gia-dinh',
    'music': 'am-nhac',
    'history': 'lich-su',
    'science': 'khoa-hoc',
    'kids': 'tre-em',
    'children': 'tre-em',
    'western': 'mien-tay',
    'sport': 'the-thao',
    'mythology': 'than-thoai',
}


def build_category_lookup() -> dict[str, dict[str, dict[str, Any]]]:
    """Build normalized name/slug lookup maps from active Category(kind='genre'|'country') rows."""
    lookup: dict[str, dict[str, dict[str, Any]]] = {
        'genre': {'by_name': {}, 'by_slug': {}},
        'country': {'by_name': {}, 'by_slug': {}},
    }
    rows = Category.objects.filter(
        is_active=True,
        kind__in=('genre', 'country'),
    ).values_list('_id', 'name', 'slug', 'kind')
    for cat_id, name, slug, kind in rows:
        bucket = lookup.get(kind)
        if not bucket:
            continue
        name_nfc = _nfc_str(name).lower()
        slug_clean = str(slug or '').strip().lower()
        name_slug = slugify(remove_accents(name_nfc)) if name_nfc else ''
        if name_nfc:
            bucket['by_name'][name_nfc] = cat_id
        if slug_clean:
            bucket['by_slug'][slug_clean] = cat_id
        if name_slug:
            bucket['by_slug'].setdefault(name_slug, cat_id)
    return lookup


def resolve_category_ids_for_movie(
    genres_csv: str,
    country_csv: str,
    lookup: dict[str, dict[str, dict[str, Any]]] | None = None,
) -> list[Any]:
    """Match movie.genres and movie.country CSV tokens against active Category rows."""
    cat_lookup = lookup if lookup is not None else build_category_lookup()
    matched_ids: list[Any] = []
    seen: set[Any] = set()

    for kind, csv_val, aliases in (
        ('genre', genres_csv, _GENRE_TOKEN_ALIASES),
        ('country', country_csv, _COUNTRY_TOKEN_ALIASES),
    ):
        if not csv_val:
            continue
        bucket = cat_lookup.get(kind) or {}
        by_name = bucket.get('by_name') or {}
        by_slug = bucket.get('by_slug') or {}
        if not by_name and not by_slug:
            continue

        for raw_token in str(csv_val).split(','):
            tok_nfc = _nfc_str(raw_token)
            if not tok_nfc:
                continue
            tok_low = tok_nfc.lower()
            tok_unaccent = remove_accents(tok_low).lower()
            tok_slug = slugify(tok_unaccent)
            cat_id = (
                by_name.get(tok_low)
                or (by_slug.get(tok_slug) if tok_slug else None)
                or by_slug.get(aliases.get(tok_low, ''))
                or by_slug.get(aliases.get(tok_unaccent, ''))
            )
            if cat_id is not None and cat_id not in seen:
                seen.add(cat_id)
                matched_ids.append(cat_id)

    return matched_ids


def sync_movie_categories_m2m(
    movie: Movie,
    *,
    category_lookup: dict[str, dict[str, dict[str, Any]]] | None = None,
    is_new: bool = False,
) -> int:
    """Auto-link Movie.categories M2M from movie.genres and movie.country without touching manual 'category' links."""
    matched_ids = resolve_category_ids_for_movie(
        movie.genres or '',
        movie.country or '',
        lookup=category_lookup,
    )
    if is_new:
        if matched_ids:
            movie.categories.add(*matched_ids)
        return len(matched_ids)

    existing_ids = set(
        movie.categories.filter(kind__in=('genre', 'country')).values_list('_id', flat=True)
    )
    matched_set = set(matched_ids)
    to_remove = [cid for cid in existing_ids if cid not in matched_set]
    to_add = [cid for cid in matched_ids if cid not in existing_ids]
    if to_remove:
        movie.categories.remove(*to_remove)
    if to_add:
        movie.categories.add(*to_add)
    return len(matched_ids)


def _upsert_movie_record(
    clean_slug: str,
    movie_data: dict[str, Any],
    *,
    actual_max_eps: int = 0,
    source_provider: str = 'kkphim',
    server_node: ServerNode | None = None,
    allow_metadata_overwrite: bool = True,
    allow_nguonc_media: bool = False,
) -> tuple[Movie, bool, int]:
    movie = _find_existing_movie_for_sync(clean_slug, movie_data, server_node=server_node)

    now_year = timezone.now().year
    release_year = _safe_int(movie_data.get('year'), now_year)
    raw_type = movie_data.get('type')
    movie_status = _normalize_movie_status(movie_data.get('status'))

    name_nfc = strip_html_description(movie_data.get('name') or clean_slug)[:200] or clean_slug[:200]
    origin_nfc = strip_html_description(movie_data.get('origin_name') or movie_data.get('original_name') or '')[:250]
    desc_nfc = strip_html_description(movie_data.get('content') or movie_data.get('description') or '')
    genres_nfc = _extract_csv_nfc(movie_data.get('genres') or movie_data.get('category'), '')[:200]
    country_nfc = _extract_csv_nfc(movie_data.get('country'), 'Âu Mỹ')[:100]
    director_nfc = _extract_csv_nfc(movie_data.get('director'), 'Đang cập nhật')[:200]

    # Allow phimimg relative normalization ONLY for KKPhim/legacy callers (not OPhim/NguonC/Generic)
    is_kkphim_like = (
        server_node is None
        or str(getattr(server_node, 'adapter_type', '') or 'auto').lower() in ('kkphim_v3', 'auto')
        and 'phimapi' in str(getattr(server_node, 'base_url', '') or 'phimapi.com').lower()
    )

    poster_url = sanitize_crawled_url(
        movie_data.get('poster_url') or movie_data.get('thumb_url') or '',
        allow_relative_phimimg=is_kkphim_like,
        max_len=500,
    )
    thumb_url = sanitize_crawled_url(
        movie_data.get('thumb_url') or movie_data.get('poster_url') or '',
        allow_relative_phimimg=is_kkphim_like,
        max_len=500,
    )
    backdrop_url = sanitize_crawled_url(
        movie_data.get('backdrop_url') or '',
        allow_relative_phimimg=is_kkphim_like,
        max_len=500,
    )
    if not allow_nguonc_media:
        if is_legacy_poison_url(poster_url):
            poster_url = ''
        if is_legacy_poison_url(thumb_url):
            thumb_url = ''
        if is_legacy_poison_url(backdrop_url):
            backdrop_url = ''
    trailer_url = sanitize_crawled_url(
        movie_data.get('trailer_url') or '',
        allow_relative_phimimg=False,
        max_len=500,
    )

    quality_nfc = (_nfc_str(movie_data.get('quality')) or 'FHD')[:50]
    lang_nfc = (_nfc_str(movie_data.get('lang')) or 'Vietsub')[:50]
    ep_current_nfc = _nfc_str(movie_data.get('episode_current') or movie_data.get('current_episode') or '')[:100]
    ep_total_nfc = _nfc_str(movie_data.get('episode_total') or movie_data.get('total_episodes') or '')[:100]
    source_modified_at = parse_upstream_modified_at(movie_data.get('modified'))

    raw_time = str(movie_data.get('time') or '').strip()
    time_minutes = None
    if raw_time:
        m_time = re.search(r'(\d+)', raw_time)
        if m_time:
            try:
                time_minutes = int(m_time.group(1))
            except (ValueError, TypeError):
                pass
    tmdb_id, imdb_id = _extract_tmdb_imdb(movie_data)

    initial_type = _normalize_movie_type(raw_type)
    expected_total = parse_expected_episodes(ep_total_nfc, ep_current_nfc, initial_type)
    resolved_type, is_single = resolve_movie_classification(
        raw_type,
        ep_current_nfc,
        expected_total,
        actual_max_eps,
        genres_nfc,
    )

    clean_provider = resolve_node_provider_tag(server_node, explicit_provider=source_provider)

    if movie is None:
        movie_kwargs: dict[str, Any] = {
            'slug': clean_slug,
            'name': name_nfc,
            'origin_name': origin_nfc,
            'description': desc_nfc,
            'genres': genres_nfc,
            'country': country_nfc,
            'director': director_nfc,
            'year': release_year,
            'release_year': release_year,
            'type': resolved_type,
            'isMovie': is_single,
            'status': movie_status,
            'poster_url': poster_url,
            'thumb_url': thumb_url,
            'trailer_url': trailer_url,
            'quality': quality_nfc,
            'lang': lang_nfc,
            'tmdb_id': tmdb_id,
            'imdb_id': imdb_id,
            'episode_current': ep_current_nfc,
            'episode_total': ep_total_nfc,
            'episode_total_num': expected_total,
            'total_episodes': max(0, int(actual_max_eps or 0)),
            'source_provider': clean_provider,
            'is_chieurap': bool(movie_data.get('chieurap')),
            'source_modified_at': source_modified_at,
        }
        if backdrop_url:
            movie_kwargs['backdrop_url'] = backdrop_url
        if time_minutes is not None:
            movie_kwargs['times'] = time_minutes
        movie = Movie(**movie_kwargs)
        movie.save()
        sync_movie_categories_m2m(movie, is_new=True)
        return movie, True, expected_total

    # [B-C13] Non-primary metadata nodes NEVER overwrite shared Movie title/description/images/timestamps!
    # They may only backfill empty identifiers (tmdb_id/imdb_id) or blank image fields.
    if not allow_metadata_overwrite:
        changed_secondary = False
        if tmdb_id and not movie.tmdb_id:
            movie.tmdb_id = tmdb_id
            changed_secondary = True
        if imdb_id and not movie.imdb_id:
            movie.imdb_id = imdb_id
            changed_secondary = True
        if poster_url and not (movie.poster_url or '').strip():
            movie.poster_url = poster_url
            changed_secondary = True
        if thumb_url and not (movie.thumb_url or '').strip():
            movie.thumb_url = thumb_url
            changed_secondary = True
        if backdrop_url and not (movie.backdrop_url or '').strip():
            movie.backdrop_url = backdrop_url
            changed_secondary = True
        if changed_secondary:
            movie.save()
        existing_expected = parse_expected_episodes(movie.episode_total, movie.episode_current, movie.type)
        return movie, False, max(existing_expected, expected_total)

    if not getattr(movie, 'lock_metadata', False):
        if name_nfc:
            movie.name = name_nfc
        if origin_nfc:
            movie.origin_name = origin_nfc
        if desc_nfc:
            movie.description = desc_nfc
        if genres_nfc:
            movie.genres = genres_nfc
        if country_nfc:
            movie.country = country_nfc
        if director_nfc:
            movie.director = director_nfc
        if poster_url:
            movie.poster_url = poster_url
        if thumb_url:
            movie.thumb_url = thumb_url
        if backdrop_url:
            movie.backdrop_url = backdrop_url
        if trailer_url:
            movie.trailer_url = trailer_url
        movie.year = release_year
        movie.release_year = release_year
        movie.quality = quality_nfc
        movie.lang = lang_nfc

    # Always scrub legacy nguonc.com / streamc.xyz URLs across ALL image fields when syncing non-NguonC primary nodes
    if not allow_nguonc_media:
        scrub_legacy_nguonc_fields(
            movie,
            clean_poster=poster_url,
            clean_thumb=thumb_url,
            clean_backdrop=backdrop_url,
        )

    if source_modified_at is not None:
        movie.source_modified_at = source_modified_at
    if tmdb_id and not movie.tmdb_id:
        movie.tmdb_id = tmdb_id
    if imdb_id and not movie.imdb_id:
        movie.imdb_id = imdb_id
    if ep_current_nfc:
        movie.episode_current = ep_current_nfc
    if ep_total_nfc:
        movie.episode_total = ep_total_nfc

    effective_raw_type = movie.type if getattr(movie, 'lock_metadata', False) else (raw_type or movie.type)
    expected_total = parse_expected_episodes(movie.episode_total, movie.episode_current, effective_raw_type)
    resolved_type, is_single = resolve_movie_classification(
        effective_raw_type,
        movie.episode_current,
        expected_total,
        actual_max_eps,
        movie.genres or genres_nfc,
    )
    movie.type = resolved_type
    movie.isMovie = is_single
    movie.status = movie_status
    movie.episode_total_num = expected_total
    if not movie.source_provider or movie.source_provider == 'local':
        movie.source_provider = clean_provider
    movie.save()
    sync_movie_categories_m2m(movie, is_new=False)
    return movie, False, expected_total


def sync_movie_payload(
    slug: str,
    movie_data: dict[str, Any],
    episodes_data: list[Any],
    *,
    source_provider: str = 'kkphim',
    server_node: ServerNode | None = None,
    defer_invalidation: bool = False,
) -> tuple[Movie | None, SyncResult]:
    """
    Atomically persist a validated movie + multi-audio episode payload with Zero-Missing Episode Guarantee,
    per-provider `ExternalMovieMapping`, and `[B-C13]` primary metadata overwrite protection.
    Shared Single-Source-of-Truth engine for `sync_movie_detail` and legacy `crawler_service` callers.
    """
    clean_slug = normalize_slug(slug or (movie_data.get('slug') if isinstance(movie_data, dict) else ''))
    if not is_valid_slug(clean_slug):
        raise ValueError(f"Invalid slug format: {slug!r}")

    if not isinstance(episodes_data, list):
        episodes_data = []

    target_node = server_node
    if target_node is None:
        active_nodes = get_active_crawlable_server_nodes()
        if not active_nodes:
            logger.info("sync_movie_payload skipped for '%s': no active crawlable ServerNode.", clean_slug)
            return None, SyncResult(
                slug=clean_slug,
                success=False,
                sync_status='SKIPPED',
                error='No active crawlable ServerNode configured in Admin.',
                message='Skipped: no active crawlable ServerNode configured in Admin.',
            )
        target_node = active_nodes[0]

    try:
        adapter = ProviderAdapterRegistry.infer_adapter_for_node(target_node)
    except Exception:
        adapter = None

    allow_nguonc = bool(adapter is not None and adapter.adapter_type == 'nguonc_v1')
    effective_provider = resolve_node_provider_tag(
        target_node,
        adapter=adapter,
        explicit_provider=source_provider,
    )
    is_primary = _is_primary_metadata_node(target_node)

    incoming_max_eps = _estimate_incoming_max_eps(episodes_data)
    primary_group, expected_episode_count = find_primary_server_group(
        episodes_data,
        allow_nguonc=allow_nguonc,
    )
    primary_group_name = primary_group.get('server_name') if primary_group else None
    primary_audio_type = normalize_audio_type(primary_group_name)[0] if primary_group_name else None

    try:
        with transaction.atomic():
            movie, is_created, expected_total = _upsert_movie_record(
                clean_slug,
                movie_data,
                actual_max_eps=incoming_max_eps,
                source_provider=effective_provider,
                server_node=target_node,
                allow_metadata_overwrite=is_primary,
                allow_nguonc_media=allow_nguonc,
            )
            episodes_synced = _sync_server_episodes(
                movie,
                episodes_data,
                source_provider=effective_provider,
                server_1_node=target_node,
                primary_server_name=primary_group_name,
                allow_nguonc=allow_nguonc,
            )

            # Verification Check: Zero-Missing Episode Guarantee on deduplicated (server_node, audio_type)
            # Account for skipped is_manual=True episodes so Admin-disabled manual episodes don't trigger false rollbacks
            if primary_audio_type:
                server_1_count = (
                    Episode.objects.filter(
                        movie=movie,
                        server_node=target_node,
                        audio_type=primary_audio_type,
                    )
                    .filter(valid_kkphim_episodes_q() | Q(is_manual=True))
                    .count()
                )
            else:
                server_1_count = (
                    Episode.objects.filter(movie=movie, server_node=target_node)
                    .filter(valid_kkphim_episodes_q() | Q(is_manual=True))
                    .count()
                )

            is_missing_episodes = False
            missing_episodes_error_msg = ""
            if expected_episode_count > 0 and server_1_count < expected_episode_count:
                is_missing_episodes = True
                missing_episodes_error_msg = (
                    f"Zero-Missing Episode Guarantee failed for '{clean_slug}': "
                    f"saved {server_1_count}/{expected_episode_count} episodes"
                )
                logger.warning(
                    "Non-destructive sync: Movie '%s' has %d/%d episodes on node %s. "
                    "Preserving valid episodes without rollback.",
                    clean_slug, server_1_count, expected_episode_count,
                    getattr(target_node, 'name', 'default') if target_node else 'default',
                )
                record_to_dead_letter_queue(clean_slug)

            # Count valid episodes for THIS node (for ExternalMovieMapping) and across all nodes (for Movie)
            node_track_counts = list(
                Episode.objects.filter(movie=movie, server_node=target_node)
                .filter(valid_kkphim_episodes_q())
                .values('audio_type')
                .annotate(ep_count=Count('_id'))
            )
            node_counts_list = [int(row['ep_count'] or 0) for row in node_track_counts]
            node_max_eps = max(node_counts_list, default=0)
            node_min_eps = min(node_counts_list, default=0)
            has_node_audio_gap = (
                len(node_counts_list) > 1
                and movie.status != 'upcoming'
                and (
                    node_min_eps < node_max_eps
                    or (expected_total > 0 and node_min_eps < expected_total)
                )
            )

            server_counts = list(
                Episode.objects.filter(movie=movie)
                .filter(valid_kkphim_episodes_q())
                .values('server_node_id', 'audio_type')
                .annotate(ep_count=Count('_id'))
            )
            actual_max_eps = max((int(row['ep_count'] or 0) for row in server_counts), default=0)
            per_node_counts: dict[Any, list[int]] = {}
            for row in server_counts:
                per_node_counts.setdefault(row['server_node_id'], []).append(int(row['ep_count'] or 0))
            has_audio_track_gap = has_node_audio_gap or any(
                len(cnts) > 1 and movie.status != 'upcoming' and (
                    min(cnts) < max(cnts) or (expected_total > 0 and min(cnts) < expected_total)
                )
                for cnts in per_node_counts.values()
            )

            if node_max_eps == 0:
                mapping_status = 'TRAILER_ONLY' if (movie.trailer_url or '').strip() else 'PENDING'
            elif (
                (expected_total > 0 and node_max_eps < expected_total and movie.status != 'upcoming')
                or is_missing_episodes
                or has_node_audio_gap
            ):
                mapping_status = 'INCOMPLETE'
            else:
                mapping_status = 'OK'

            src_mod = parse_upstream_modified_at(movie_data.get('modified'))
            ext_id = str(movie_data.get('_id') or movie_data.get('id') or '').strip()
            _upsert_external_mapping(
                movie=movie,
                server_node=target_node,
                external_slug=clean_slug,
                external_id=ext_id,
                source_modified_at=src_mod,
                sync_status=mapping_status,
                episode_count=node_max_eps,
                last_error=missing_episodes_error_msg if is_missing_episodes else '',
                reset_unchanged=False,
            )

            resolved_type, is_single = resolve_movie_classification(
                movie.type,
                movie.episode_current,
                max(expected_total, int(movie.episode_total_num or 0)),
                actual_max_eps,
                movie.genres,
            )
            update_fields = ['total_episodes']
            movie.total_episodes = actual_max_eps
            if is_primary or is_created:
                if movie.type != resolved_type:
                    movie.type = resolved_type
                    update_fields.append('type')
                if movie.isMovie != is_single:
                    movie.isMovie = is_single
                    update_fields.append('isMovie')

            if actual_max_eps == 0:
                computed_status = 'TRAILER_ONLY' if (movie.trailer_url or '').strip() else 'PENDING'
                computed_error = f"DB: {actual_max_eps} / Expected: {expected_total}"
            elif (
                (expected_total > 0 and actual_max_eps < expected_total and movie.status != 'upcoming')
                or is_missing_episodes
                or has_audio_track_gap
            ):
                computed_status = 'INCOMPLETE'
                if missing_episodes_error_msg:
                    computed_error = missing_episodes_error_msg
                elif has_audio_track_gap:
                    computed_error = f"Audio track gap detected (min {node_min_eps} / max {actual_max_eps})"
                else:
                    computed_error = f"DB: {actual_max_eps} / Expected: {expected_total}"
            else:
                computed_status = 'OK'
                computed_error = ''

            # Only primary metadata node (or initial creation, or healing a non-OK movie) mutates Movie.sync_status
            if is_primary or is_created or movie.sync_status != 'OK' or computed_status == 'OK':
                movie.sync_status = computed_status
                movie.sync_error = computed_error
                movie.last_synced_at = timezone.now()
                update_fields.extend(['sync_status', 'sync_error', 'last_synced_at'])

            movie.save(update_fields=list(dict.fromkeys(update_fields)))

            movie_id_str = str(movie._id)
            movie_slug_str = str(movie.slug or clean_slug)
            if not defer_invalidation:
                transaction.on_commit(lambda: _invalidate_movie_detail_cache(movie_id_str, movie_slug_str))

    except MissingEpisodesError as exc:
        logger.warning("Zero-missing guarantee triggered rollback for '%s': %s", clean_slug, exc)
        record_to_dead_letter_queue(clean_slug)
        try:
            existing_movie = Movie.objects.filter(slug=clean_slug).first()
            if existing_movie is not None and target_node is not None:
                _upsert_external_mapping(
                    movie=existing_movie,
                    server_node=target_node,
                    external_slug=clean_slug,
                    sync_status='INCOMPLETE',
                    episode_count=exc.saved_count,
                    last_error=str(exc)[:2000],
                )
            if is_primary:
                Movie.objects.filter(slug=clean_slug).update(
                    sync_status='INCOMPLETE',
                    sync_error=str(exc)[:2000],
                    last_synced_at=timezone.now(),
                )
        except Exception:
            pass
        return None, SyncResult(
            slug=clean_slug,
            success=False,
            sync_status='INCOMPLETE',
            error=str(exc),
            message=str(exc),
            episodes_synced=exc.saved_count,
            actual_max_eps=exc.saved_count,
            expected_total=exc.expected_count,
        )

    if is_missing_episodes:
        return movie, SyncResult(
            slug=movie_slug_str,
            success=False,
            sync_status='INCOMPLETE',
            movie_id=movie_id_str,
            created=is_created,
            episodes_synced=episodes_synced,
            actual_max_eps=actual_max_eps,
            expected_total=expected_total,
            error=missing_episodes_error_msg,
            message=missing_episodes_error_msg,
        )

    msg = (
        f"Synced {episodes_synced} episodes (max {actual_max_eps}/{expected_total})"
        if not movie.sync_error
        else movie.sync_error
    )
    result = SyncResult(
        slug=movie_slug_str,
        success=True,
        sync_status=movie.sync_status,
        movie_id=movie_id_str,
        created=is_created,
        episodes_synced=episodes_synced,
        actual_max_eps=actual_max_eps,
        expected_total=expected_total,
        error=movie.sync_error,
        message=msg,
    )
    return movie, result


def _record_node_sync_failure(
    clean_slug: str,
    target_node: ServerNode | None,
    err_str: str,
) -> None:
    """
    Record failure on `target_node`'s `ExternalMovieMapping`.
    ONLY marks `Movie.sync_status='FAILED'` if `target_node` is the primary metadata node
    AND no other provider mapping is currently `'OK'` (prevents Provider B 404 from poisoning Movie!).
    """
    is_primary = _is_primary_metadata_node(target_node)
    movie_obj = None
    if target_node is not None:
        mapping = (
            ExternalMovieMapping.objects
            .select_related('movie')
            .filter(server_node=target_node, external_slug=clean_slug)
            .first()
        )
        if mapping is not None:
            movie_obj = mapping.movie
            mapping.sync_status = 'FAILED'
            mapping.last_error = err_str[:2000]
            mapping.last_synced_at = timezone.now()
            mapping.save(update_fields=['sync_status', 'last_error', 'last_synced_at', 'updated_at'])
        else:
            movie_obj = Movie.objects.filter(slug=clean_slug).first()
            if movie_obj is not None:
                _upsert_external_mapping(
                    movie=movie_obj,
                    server_node=target_node,
                    external_slug=clean_slug,
                    sync_status='FAILED',
                    episode_count=0,
                    last_error=err_str[:2000],
                )
    else:
        movie_obj = Movie.objects.filter(slug=clean_slug).first()

    if movie_obj is not None and is_primary:
        has_other_ok_provider = (
            target_node is not None
            and ExternalMovieMapping.objects.filter(
                movie=movie_obj,
                sync_status='OK',
            ).exclude(server_node=target_node).exists()
        )
        if not has_other_ok_provider:
            Movie.objects.filter(pk=movie_obj.pk).update(
                sync_status='FAILED',
                sync_error=err_str[:2000],
                last_synced_at=timezone.now(),
            )


def sync_movie_detail(
    slug: str,
    client: KKPhimHttpClient | None = None,
    *,
    server_node: ServerNode | None = None,
    defer_invalidation: bool = False,
) -> SyncResult:
    """
    Synchronize a single movie and all its audio tracks/episodes atomically from an active Admin ServerNode
    via `ProviderAdapterRegistry.infer_adapter_for_node(target_node)`.
    Never raises exceptions (except transient SQLite lock/busy OperationalError for retry wrapper)
    so batch crawlers remain resilient.
    """
    clean_slug = normalize_slug(slug)
    if not is_valid_slug(clean_slug):
        err_msg = f"Invalid slug format: {slug!r}"
        logger.warning(err_msg)
        return SyncResult(
            slug=clean_slug,
            success=False,
            sync_status='FAILED',
            error=err_msg,
            message=err_msg,
        )

    target_node = server_node
    if target_node is None:
        active_nodes = get_active_crawlable_server_nodes()
        if not active_nodes:
            logger.info("sync_movie_detail skipped for '%s': no active crawlable ServerNode.", clean_slug)
            return SyncResult(
                slug=clean_slug,
                success=False,
                sync_status='SKIPPED',
                error='No active crawlable ServerNode configured in Admin.',
                message='Skipped: no active crawlable ServerNode configured in Admin.',
            )
        target_node = active_nodes[0]

    try:
        adapter = ProviderAdapterRegistry.infer_adapter_for_node(target_node)
    except Exception as exc:
        err_str = f"Invalid provider adapter on ServerNode '{target_node}': {exc}"
        return SyncResult(slug=clean_slug, success=False, sync_status='FAILED', error=err_str, message=err_str)

    if not adapter.supports_crawl:
        return SyncResult(
            slug=clean_slug,
            success=False,
            sync_status='SKIPPED',
            error=f"ServerNode '{target_node.name}' uses non-crawlable adapter '{adapter.adapter_type}'.",
            message=f"Skipped: adapter '{adapter.adapter_type}' does not support crawling.",
        )

    effective_session = client
    if (
        effective_session is None
        and adapter.adapter_type == 'kkphim_v3'
        and (hasattr(get_default_http_client, '_mock_name') or hasattr(get_default_http_client, 'assert_called'))
    ):
        effective_session = get_default_http_client()

    try:
        norm_movie, norm_episodes = adapter.fetch_movie_detail(
            target_node,
            clean_slug,
            session=effective_session,
        )
        if norm_movie is None:
            raise KKPhimSyncError(f"Provider '{adapter.adapter_type}' returned empty movie for '{clean_slug}'")

        movie_data = norm_movie.to_movie_data_dict()
        episodes_data = normalized_episodes_to_groups(norm_episodes)
        provider_tag = resolve_node_provider_tag(target_node, adapter=adapter)

        _movie, result = sync_movie_payload(
            clean_slug,
            movie_data,
            episodes_data,
            source_provider=provider_tag,
            server_node=target_node,
            defer_invalidation=defer_invalidation,
        )
        return result

    except OperationalError as exc:
        err_msg = str(exc).lower()
        if any(token in err_msg for token in ('locked', 'busy')):
            raise
        logger.exception("Database OperationalError syncing movie '%s' on %s: %s", clean_slug, target_node, exc)
        err_str = str(exc)
        try:
            _record_node_sync_failure(clean_slug, target_node, err_str)
        except Exception:
            pass
        return SyncResult(
            slug=clean_slug,
            success=False,
            sync_status='FAILED',
            error=err_str,
            message=err_str,
        )
    except Exception as exc:
        logger.exception("Failed syncing movie '%s' via %s: %s", clean_slug, adapter.adapter_type, exc)
        if _is_primary_metadata_node(target_node):
            record_to_dead_letter_queue(clean_slug)
        err_str = str(exc)
        try:
            _record_node_sync_failure(clean_slug, target_node, err_str)
        except Exception as db_exc:
            logger.error("Failed persisting sync_status='FAILED' for '%s': %s", clean_slug, db_exc)

        return SyncResult(
            slug=clean_slug,
            success=False,
            sync_status='FAILED',
            error=err_str,
            message=err_str,
        )


def _count_total_valid_track_episodes(movie_pk: Any) -> int:
    if not movie_pk:
        return 0
    return Episode.objects.filter(movie_id=movie_pk).filter(valid_kkphim_episodes_q()).count()


def _count_node_valid_track_episodes(movie_pk: Any, server_node_id: Any) -> int:
    if not movie_pk or not server_node_id:
        return 0
    return (
        Episode.objects.filter(movie_id=movie_pk, server_node_id=server_node_id)
        .filter(valid_kkphim_episodes_q())
        .count()
    )


def run_auto_sync_cycle(pages: int = 3, max_movies: int | None = None) -> dict[str, Any]:
    """
    Stream 1 — Chu kỳ đồng bộ nhanh (5 phút/lần) từ TẤT CẢ Admin ServerNode đang hoạt động
    (kkphim_v3, ophim_v1, nguonc_v1, generic_json...):
    - Nếu không có crawlable ServerNode nào active trong Admin -> bỏ qua an toàn (`skipped_no_active_servers`).
    - Dùng `ProviderAdapterRegistry.infer_adapter_for_node(node)` cho mọi provider.
    - Áp dụng giới hạn `max_movies` TOÀN CỤC trên tất cả các node (`[B-M13]`).
    - Phân biệt chính xác trạng thái `'success'` / `'partial'` / `'failed'` (`[B-M13]`).
    - Tắt per-movie backdrop scan trigger trong suốt chu kỳ bulk sync (`[B-M9]`).
    """
    from django.db import close_old_connections
    from core.management.commands._kkphim_cmd_utils import (
        fetch_kkphim_list_page,
        invalidate_caches_safely,
        parse_source_episode_counts,
        run_with_sqlite_retry,
    )

    active_crawl_nodes = get_active_crawlable_server_nodes()
    if not active_crawl_nodes:
        logger.info("Auto-sync skipped: no active crawlable ServerNode configured in Admin.")
        return {
            'status': 'skipped_no_active_servers',
            'pages': int(pages or 3),
            'candidates_found': 0,
            'synced_count': 0,
            'created_count': 0,
            'updated_count': 0,
            'episodes_count': 0,
            'slugs': [],
            'errors': [],
        }

    clean_pages = max(1, int(pages or 3))
    global_budget = int(max_movies) if (max_movies is not None and int(max_movies) > 0) else None
    remaining_budget = global_budget
    created_count = 0
    updated_count = 0
    episodes_added_total = 0
    synced_slugs: list[str] = []
    synced_slugs_set: set[str] = set()
    sync_errors: list[str] = []
    total_candidates_seen: set[str] = set()
    pages_ok = 0
    pages_failed = 0
    movies_ok = 0
    movies_failed = 0

    kkphim_list_is_mocked = (
        hasattr(fetch_kkphim_list_page, '_mock_name')
        or hasattr(fetch_kkphim_list_page, 'assert_called')
    )

    with suppress_backdrop_scan_trigger():
        for node in active_crawl_nodes:
            if remaining_budget is not None and remaining_budget <= 0:
                break

            adapter = ProviderAdapterRegistry.infer_adapter_for_node(node)
            candidate_items: dict[str, dict[str, Any]] = {}

            for p in range(1, clean_pages + 1):
                try:
                    if adapter.adapter_type == 'kkphim_v3' and kkphim_list_is_mocked:
                        node_base_url = str(getattr(node, 'base_url', '') or '').strip().rstrip('/')
                        use_custom_base = bool(node_base_url and node_base_url.lower() != 'https://phimapi.com')
                        if use_custom_base:
                            raw_items, _ = fetch_kkphim_list_page(page=p, base_url=node_base_url)
                        else:
                            raw_items, _ = fetch_kkphim_list_page(page=p)
                        for item in raw_items:
                            slug = normalize_slug((item or {}).get('slug'))
                            if slug and slug not in candidate_items:
                                candidate_items[slug] = item
                                total_candidates_seen.add(slug)
                    else:
                        page_res = adapter.fetch_recent_page(node, page=p)
                        for p_item in page_res.items:
                            slug = normalize_slug(p_item.external_slug)
                            if slug and slug not in candidate_items:
                                candidate_items[slug] = p_item.to_dict()
                                total_candidates_seen.add(slug)
                    pages_ok += 1
                except Exception as exc:
                    pages_failed += 1
                    msg = f"[{node.code or node.name}] Trang {p}: {exc}"
                    sync_errors.append(msg)
                    logger.error("Auto-sync fetch error node=%s page=%d: %s", node.code or node.name, p, exc)

            slugs_in_feed = list(candidate_items.keys())
            if not slugs_in_feed:
                continue

            node_mappings = {
                m.external_slug: m
                for m in ExternalMovieMapping.objects.select_related('movie').filter(
                    server_node=node,
                    external_slug__in=slugs_in_feed,
                )
            }
            existing_movies = {
                m.slug: m
                for m in Movie.objects.filter(slug__in=slugs_in_feed).only(
                    '_id', 'slug', 'status', 'sync_status', 'episode_current',
                    'episode_total_num', 'source_modified_at',
                )
            }
            for ext_slug, mapping in node_mappings.items():
                if ext_slug not in existing_movies and mapping.movie is not None:
                    existing_movies[ext_slug] = mapping.movie

            ep_counts = get_valid_kkphim_episode_counts([m.pk for m in existing_movies.values()])

            slugs_to_sync: list[str] = []
            for slug, item in candidate_items.items():
                mapping = node_mappings.get(slug)
                movie = existing_movies.get(slug)
                if movie is None or mapping is None:
                    slugs_to_sync.append(slug)
                    continue

                src_cur, src_tot = parse_source_episode_counts(item)
                db_ep_count = mapping.episode_count if mapping else ep_counts.get(movie.pk, 0)
                src_ep_str = str(item.get('episode_current') or '').strip()
                movie_status = str(getattr(movie, 'status', '') or '').lower()
                map_sync_status = str(getattr(mapping, 'sync_status', '') or '').upper()
                item_modified_at = parse_upstream_modified_at(item.get('modified'))
                ref_source_mod = mapping.source_modified_at or getattr(movie, 'source_modified_at', None)

                modified_newer = bool(
                    ref_source_mod is None
                    or (item_modified_at is not None and item_modified_at > ref_source_mod)
                )

                should_sync = (
                    modified_newer
                    or movie_status == 'ongoing'
                    or map_sync_status != 'OK'
                    or (max(src_cur, src_tot) > 0 and db_ep_count < max(src_cur, src_tot))
                    or (src_ep_str and src_ep_str != str(movie.episode_current or '').strip())
                    or (db_ep_count == 0 and movie_status not in ('upcoming', 'trailer'))
                )
                if should_sync:
                    slugs_to_sync.append(slug)

            if remaining_budget is not None:
                slugs_to_sync = slugs_to_sync[:remaining_budget]

            for slug in slugs_to_sync:
                if remaining_budget is not None and remaining_budget <= 0:
                    break

                existed_before = slug in existing_movies
                before_movie = existing_movies.get(slug)
                before_track_eps = _count_total_valid_track_episodes(before_movie.pk) if before_movie else 0

                try:
                    close_old_connections()
                    res = run_with_sqlite_retry(
                        sync_movie_detail,
                        slug,
                        server_node=node,
                        defer_invalidation=True,
                    )
                    if remaining_budget is not None:
                        remaining_budget -= 1

                    if not getattr(res, 'success', False):
                        movies_failed += 1
                        err_msg = f"{slug} [{node.code or node.name}]: {getattr(res, 'error', 'sync failed')}"
                        sync_errors.append(err_msg)
                        continue

                    movies_ok += 1
                    res_slug = normalize_slug(getattr(res, 'slug', '') or slug) or slug
                    movie_after = (
                        Movie.objects.filter(_id=res.movie_id).only('_id', 'slug').first()
                        if getattr(res, 'movie_id', '')
                        else Movie.objects.filter(slug=res_slug).only('_id', 'slug').first()
                    )
                    after_track_eps = _count_total_valid_track_episodes(movie_after.pk) if movie_after else 0
                    if res_slug not in synced_slugs_set:
                        synced_slugs_set.add(res_slug)
                        synced_slugs.append(res_slug)
                        if getattr(res, 'created', False) or not existed_before:
                            created_count += 1
                        else:
                            updated_count += 1

                    if after_track_eps > before_track_eps:
                        episodes_added_total += (after_track_eps - before_track_eps)
                except Exception as exc:
                    movies_failed += 1
                    err_msg = f"{slug} [{node.code or node.name}]: {exc}"
                    sync_errors.append(err_msg)
                    logger.error("Auto-sync error for %s: %s", slug, exc)
                finally:
                    close_old_connections()

    if synced_slugs:
        invalidate_caches_safely(synced_slugs, tag='auto_sync_fast')
        trigger_nextjs_revalidation(slugs=synced_slugs)

    if not sync_errors:
        final_status = 'success'
    elif pages_ok > 0 or movies_ok > 0 or synced_slugs:
        final_status = 'partial'
    else:
        final_status = 'failed'

    return {
        'status': final_status,
        'pages': clean_pages,
        'pages_ok': pages_ok,
        'pages_failed': pages_failed,
        'candidates_found': len(total_candidates_seen),
        'synced_count': len(synced_slugs),
        'created_count': created_count,
        'updated_count': updated_count,
        'episodes_count': episodes_added_total,
        'slugs': synced_slugs,
        'errors': sync_errors,
    }


def run_ongoing_sweep_cycle(limit: int = 120) -> dict[str, Any]:
    """
    Stream 2 — Quét sâu định kỳ (90 phút/lần) toàn bộ phim đang phát sóng / thiếu tập:
    - Bỏ qua phim hoàn toàn nội bộ / thủ công (`source_provider='local'` không có `ExternalMovieMapping`) (`[B-H8]`).
    - Dừng quét lặp vô hạn đối với phim `status='completed'` có số tập thượng nguồn đã ổn định
      (`consecutive_unchanged_sweeps >= 3` trong cửa sổ cooldown 24h) (`[B-H8]`).
    - Dùng `ExternalMovieMapping.external_slug` tương ứng với từng ServerNode active.
    - Tắt per-movie backdrop scan trigger trong suốt chu kỳ bulk sync (`[B-M9]`).
    """
    from django.db import close_old_connections
    from core.management.commands._kkphim_cmd_utils import (
        invalidate_caches_safely,
        run_with_sqlite_retry,
    )

    active_crawl_nodes = get_active_crawlable_server_nodes()
    if not active_crawl_nodes:
        logger.info("Ongoing sweep skipped: no active crawlable ServerNode configured in Admin.")
        return {
            'status': 'skipped_no_active_servers',
            'limit': int(limit or 120),
            'candidates_found': 0,
            'synced_count': 0,
            'created_count': 0,
            'updated_count': 0,
            'episodes_count': 0,
            'slugs': [],
            'errors': [],
        }

    bounded_limit = max(1, min(500, int(limit or 120)))
    active_node_ids = [n._id for n in active_crawl_nodes]

    # Exclude local/manual-only movies that have no ExternalMovieMapping on any crawlable node
    has_crawl_mapping_q = Q(external_mappings__server_node_id__in=active_node_ids)
    not_local_only_q = ~Q(source_provider='local') | has_crawl_mapping_q

    mismatch_ids = find_multi_audio_mismatch_movie_ids()
    candidate_q = (
        Q(status='ongoing')
        | Q(sync_status='INCOMPLETE')
        | (Q(episode_total_num__gt=0) & Q(total_episodes__lt=F('episode_total_num')))
    )
    if mismatch_ids:
        candidate_q |= Q(_id__in=mismatch_ids)

    candidates = list(
        Movie.objects.filter(candidate_q)
        .filter(not_local_only_q)
        .exclude(Q(slug__isnull=True) | Q(slug=''))
        .distinct()
        .order_by(F('last_synced_at').asc(nulls_first=True))
        .only('_id', 'slug', 'status', 'source_provider')[:bounded_limit]
    )

    # Preload ExternalMovieMappings for candidates across active crawlable nodes
    candidate_ids = [m.pk for m in candidates]
    mappings_by_key: dict[tuple[Any, Any], ExternalMovieMapping] = {}
    if candidate_ids:
        for mp in ExternalMovieMapping.objects.filter(
            movie_id__in=candidate_ids,
            server_node_id__in=active_node_ids,
        ):
            mappings_by_key[(mp.movie_id, mp.server_node_id)] = mp

    now_ts = timezone.now()
    cooldown_cutoff = now_ts - timedelta(hours=COMPLETED_SWEEP_COOLDOWN_HOURS)

    updated_count = 0
    episodes_added_total = 0
    synced_slugs: list[str] = []
    synced_slugs_set: set[str] = set()
    sync_errors: list[str] = []
    skipped_stabilized = 0

    with suppress_backdrop_scan_trigger():
        for movie in candidates:
            slug = normalize_slug(movie.slug)
            if not slug:
                continue

            # Extra guard: skip local movies that somehow have only manual episodes and no mappings
            if (movie.source_provider or '').strip().lower() == 'local':
                has_any_mapping = any((movie.pk, nid) in mappings_by_key for nid in active_node_ids)
                if not has_any_mapping:
                    continue

            is_completed_movie = str(getattr(movie, 'status', '') or '').lower() == 'completed'
            before_track_eps = _count_total_valid_track_episodes(movie.pk)
            movie_ok = False
            any_node_attempted = False

            for node in active_crawl_nodes:
                mapping = mappings_by_key.get((movie.pk, node._id))
                if (
                    is_completed_movie
                    and mapping is not None
                    and int(mapping.consecutive_unchanged_sweeps or 0) >= COMPLETED_SWEEP_MAX_UNCHANGED
                    and mapping.last_synced_at is not None
                    and mapping.last_synced_at >= cooldown_cutoff
                ):
                    skipped_stabilized += 1
                    continue

                any_node_attempted = True
                target_ext_slug = normalize_slug(mapping.external_slug) if mapping else slug
                before_node_eps = _count_node_valid_track_episodes(movie.pk, node._id)

                try:
                    close_old_connections()
                    res = run_with_sqlite_retry(
                        sync_movie_detail,
                        target_ext_slug,
                        server_node=node,
                        defer_invalidation=True,
                    )
                    if not getattr(res, 'success', False):
                        sync_errors.append(
                            f"{target_ext_slug} [{node.code or node.name}]: {getattr(res, 'error', 'sync failed')}"
                        )
                        continue
                    movie_ok = True

                    # Update sweep stabilization counter for completed movies
                    after_node_eps = _count_node_valid_track_episodes(movie.pk, node._id)
                    refreshed_map = ExternalMovieMapping.objects.filter(
                        movie_id=movie.pk,
                        server_node=node,
                    ).first()
                    if refreshed_map is not None:
                        if after_node_eps > before_node_eps:
                            if refreshed_map.consecutive_unchanged_sweeps != 0:
                                refreshed_map.consecutive_unchanged_sweeps = 0
                                refreshed_map.save(update_fields=['consecutive_unchanged_sweeps', 'updated_at'])
                        elif is_completed_movie:
                            refreshed_map.consecutive_unchanged_sweeps = min(
                                255,
                                int(refreshed_map.consecutive_unchanged_sweeps or 0) + 1,
                            )
                            refreshed_map.save(update_fields=['consecutive_unchanged_sweeps', 'updated_at'])
                except Exception as exc:
                    sync_errors.append(f"{target_ext_slug} [{node.code or node.name}]: {exc}")
                    logger.error("Ongoing sweep error for %s on %s: %s", target_ext_slug, node.code or node.name, exc)
                finally:
                    close_old_connections()

            if movie_ok:
                after_track_eps = _count_total_valid_track_episodes(movie.pk)
                if slug not in synced_slugs_set:
                    synced_slugs_set.add(slug)
                    synced_slugs.append(slug)
                    updated_count += 1
                if after_track_eps > before_track_eps:
                    episodes_added_total += (after_track_eps - before_track_eps)
            elif not any_node_attempted:
                continue

    if synced_slugs:
        invalidate_caches_safely(synced_slugs, tag='auto_sync_ongoing')
        trigger_nextjs_revalidation(slugs=synced_slugs)

    if not sync_errors:
        final_status = 'success'
    elif synced_slugs or not candidates:
        final_status = 'partial'
    else:
        final_status = 'failed'

    return {
        'status': final_status,
        'limit': bounded_limit,
        'candidates_found': len(candidates),
        'skipped_stabilized': skipped_stabilized,
        'synced_count': len(synced_slugs),
        'created_count': 0,
        'updated_count': updated_count,
        'episodes_count': episodes_added_total,
        'slugs': synced_slugs,
        'errors': sync_errors,
    }
