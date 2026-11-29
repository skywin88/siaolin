import html
import re
from urllib.parse import urlencode, urlparse

from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import URLValidator
from rest_framework import serializers

from core.middleware import get_client_ip
from core.models import ServerNode, normalize_vietnamese_nfc
from core.services.cdn_rewriter import (
    build_cdn_hls_manifest_url,
    get_cdn_base_url,
    is_cdn_hls_proxy_enabled,
    normalize_audio_type,
    rewrite_image_to_cdn,
)
from core.services.crawler_service import extract_m3u8_from_embed
from core.services.security import (
    decrypt_stream_token,
    decrypt_stream_url,
    encrypt_stream_token,
    encrypt_stream_url,
    is_backend_stream_proxy_enabled,
    is_stream_obfuscation_enabled,
    sanitize_direct_stream_url,
)


_NODE_TEMPLATE_TOKENS = ('{slug}', '{ep}', '{episode}', '{season}', '{audio_type}', '{audio}')

_SOURCE_DOMAIN_RE = re.compile(
    r'(?:(?<!me)ophim\d*|kkphim\d*|phimapi|streamc|kkphimplayer\d*|phimimg)',
    re.IGNORECASE,
)

_SENSITIVE_SOURCE_FIELDS = (
    'link_m3u8',
    'link_embed',
    'source_url',
    'provider_name',
    'raw_m3u8_url',
    'm3u8_url',
    'embed_url',
    'source_provider',
    'server_kind',
    'encryption_key_hex',
    'encryption_iv_hex',
)

DEFAULT_SERVER_NODES_SEED = [
    {
        'name': 'Server 1',
        'code': 'server-1',
        'server_type': 'direct_hls',
        'adapter_type': 'kkphim_v3',
        'display_badge': 'VIP',
        'base_url': 'https://phimapi.com',
        'image_base_url': 'https://phimimg.com',
        'image_orientation_mode': 'standard',
        'hls_ad_filter_profile': 'kkphim_strict',
        'is_primary_metadata': True,
        'priority': 1,
        'is_active': True,
        'status': 'online',
    },
]

CACHE_KEY_ACTIVE_SERVER_NODES = 'active_server_nodes_config_v1'

_UNSAFE_BANNER_URL_SCHEMES = ('javascript:', 'data:', 'vbscript:', 'file:', 'blob:')
_BANNER_HTTP_URL_VALIDATOR = URLValidator(schemes=['http', 'https'])
_BUNNY_STREAM_PLAY_RE = re.compile(
    r'^https?://(?P<host>(?:player|iframe)\.mediadelivery\.net|video\.bunnycdn\.com)/play/(?P<lib_id>[a-zA-Z0-9_-]+)/(?P<vid_id>[a-zA-Z0-9_-]+)(?:/)?(?:\?(?P<query>.*))?$',
    re.IGNORECASE,
)
_STRICT_CSS_COLOR_RE = re.compile(
    r'^(?:'
    r'#[0-9a-fA-F]{3,4}|#[0-9a-fA-F]{6}|#[0-9a-fA-F]{8}'
    r'|rgba?\(\s*\d{1,3}%?\s*(?:,\s*|\s+)\d{1,3}%?\s*(?:,\s*|\s+)\d{1,3}%?(?:\s*(?:,|/)\s*(?:0|1|0?\.\d+|\d{1,3}%))?\s*\)'
    r'|hsla?\(\s*\d{1,3}(?:\.\d+)?(?:deg|rad|turn)?\s*(?:,\s*|\s+)\d{1,3}(?:\.\d+)?%\s*(?:,\s*|\s+)\d{1,3}(?:\.\d+)?%(?:\s*(?:,|/)\s*(?:0|1|0?\.\d+|\d{1,3}%))?\s*\)'
    r')$'
)


def _normalize_poster_url(raw_url: str | None, *, is_admin: bool = False) -> str:
    """Rewrite public image/poster URLs dynamically to Single CDN; keep raw URLs for Admin editors."""
    cleaned = str(raw_url or '').strip()
    if not cleaned:
        return ''
    if is_admin:
        return cleaned
    return rewrite_image_to_cdn(cleaned)


def _has_active_embed_node(active_nodes: list[dict] | None = None) -> bool:
    nodes = active_nodes if active_nodes is not None else get_active_server_nodes_config()
    return any(
        (n.get('server_type') or '').strip().lower() in ('embed_iframe', 'embed_provider')
        for n in (nodes or [])
    )


def _has_active_mp4_node(active_nodes: list[dict] | None = None) -> bool:
    nodes = active_nodes if active_nodes is not None else get_active_server_nodes_config()
    return any(
        (n.get('server_type') or '').strip().lower() in ('direct_mp4', 'storage_direct')
        for n in (nodes or [])
    )


def _has_active_hls_node(active_nodes: list[dict] | None = None) -> bool:
    nodes = active_nodes if active_nodes is not None else get_active_server_nodes_config()
    return any(
        (n.get('server_type') or 'direct_hls').strip().lower() in ('direct_hls', 'hls_cdn', 'gdrive_proxy', 'storage_direct')
        for n in (nodes or [])
    )


def _is_direct_video_url(url: str | None) -> bool:
    clean = str(url or '').strip().split('?', 1)[0].split('#', 1)[0].lower()
    return clean.endswith(('.mp4', '.webm', '.mov', '.m4v'))


def _extract_effective_mp4(instance_or_dict) -> str:
    """Extract a direct MP4/WebM/MOV/M4V video URL from an Episode or dict."""
    if isinstance(instance_or_dict, dict):
        candidates = (
            instance_or_dict.get('mp4_url'),
            instance_or_dict.get('url'),
            instance_or_dict.get('playback_url'),
            instance_or_dict.get('hls_url'),
            instance_or_dict.get('embed_url'),
        )
    else:
        candidates = (
            getattr(instance_or_dict, 'url', ''),
            getattr(instance_or_dict, 'hls_url', ''),
            getattr(instance_or_dict, 'embed_url', ''),
        )
    for raw in candidates:
        s = str(raw or '').strip()
        if not s or not _is_direct_video_url(s):
            continue
        sanitized = sanitize_direct_stream_url(s, is_hls=False)
        if sanitized and _is_direct_video_url(sanitized):
            return sanitized
    return ''


def _is_templated_or_dynamic_node(node: dict) -> bool:
    """Return True if a ServerNode can resolve/generate a playback URL dynamically without per-node DB Episode rows."""
    n_type = str(node.get('server_type') or 'direct_hls').strip().lower()
    if n_type == 'external_api':
        return True
    base_url = str(node.get('base_url') or '').strip()
    cfg = node.get('config_json') or {}
    if any(tok in base_url for tok in _NODE_TEMPLATE_TOKENS):
        return True
    if isinstance(cfg, dict):
        for k in ('hls_template', 'embed_template', 'mp4_template', 'endpoint', 'api_endpoint_template'):
            val = str(cfg.get(k) or '').strip()
            if val and any(tok in val for tok in _NODE_TEMPLATE_TOKENS):
                return True
    return False


def _format_node_template_url(node: dict, episode_context: dict | None) -> str:
    """Safely format a ServerNode URL template when explicitly configured with placeholders."""
    if not episode_context:
        return ''
    from core.services.server_resolver import _safe_format_template

    n_type = str(node.get('server_type') or 'direct_hls').strip().lower()
    cfg = node.get('config_json') or {}
    tpl = ''
    if isinstance(cfg, dict):
        if n_type in ('direct_hls', 'hls_cdn', 'gdrive_proxy'):
            tpl = str(cfg.get('hls_template') or '').strip()
        elif n_type in ('direct_mp4', 'storage_direct'):
            tpl = str(cfg.get('mp4_template') or '').strip()
        elif n_type in ('embed_iframe', 'embed_provider'):
            tpl = str(cfg.get('embed_template') or '').strip()
    if not tpl:
        base_url = str(node.get('base_url') or '').strip()
        if any(tok in base_url for tok in _NODE_TEMPLATE_TOKENS):
            tpl = base_url
    if not tpl:
        return ''
    return _safe_format_template(tpl, episode_context).strip()


def _apply_node_cdn_prefix_transform(src_m3u8: str, node: dict) -> str:
    """
    Apply explicit CDN origin/prefix rewrite for a direct_hls ServerNode when configured
    via config_json (`cdn_prefix` or `rewrite_origin` or `replace_host`).
    """
    if not src_m3u8:
        return ''
    cfg = node.get('config_json') or {}
    if not isinstance(cfg, dict):
        return ''
    prefix = str(cfg.get('cdn_prefix') or cfg.get('rewrite_origin') or '').strip().rstrip('/')
    if not prefix:
        if cfg.get('rewrite_base_url') and node.get('base_url'):
            prefix = str(node.get('base_url') or '').strip().rstrip('/')
    if not prefix or not prefix.startswith(('http://', 'https://')):
        return ''
    parsed = urlparse(src_m3u8)
    if not parsed.path:
        return ''
    suffix = parsed.path + (f"?{parsed.query}" if parsed.query else '')
    return sanitize_direct_stream_url(f"{prefix}{suffix}", is_hls=True)


def _get_primary_legacy_node_id(active_nodes: list[dict]) -> str:
    """
    Determine which active ServerNode (if any) owns legacy `server_node_id=None` episodes (B-C1):
    - If `code='server-1'` exists in DB: returns its ID ONLY when it is active; returns '' if disabled.
    - Else: checks the lowest-priority ServerNode in DB; returns its ID ONLY when it is active.
    This guarantees disabled/deleted primary servers NEVER leak orphaned NULL episodes into Server 2!
    """
    if not active_nodes:
        return ''
    active_ids = {str(n.get('_id') or '') for n in active_nodes if n.get('_id')}
    for n in active_nodes:
        if str(n.get('code') or '').strip().lower() == 'server-1' and n.get('_id'):
            return str(n['_id'])
    try:
        s1 = ServerNode.objects.filter(code='server-1').only('_id', 'is_active').first()
        if s1 is not None:
            return str(s1._id) if s1.is_active and str(s1._id) in active_ids else ''
        primary = ServerNode.objects.order_by('priority', 'createdAt').only('_id', 'is_active').first()
        if primary is not None:
            return str(primary._id) if primary.is_active and str(primary._id) in active_ids else ''
    except Exception:
        pass
    return ''


def _node_allows_streamc(node_or_dict) -> bool:
    """Return True if a ServerNode explicitly uses NguonC or whitelists streamc.xyz."""
    if not node_or_dict:
        return False
    if isinstance(node_or_dict, dict):
        is_active = bool(node_or_dict.get('is_active', True))
        adapter_type = str(node_or_dict.get('adapter_type') or '').strip().lower()
        base_url = str(node_or_dict.get('base_url') or '').strip().lower()
        allowed_hosts = node_or_dict.get('allowed_hosts') or []
    else:
        is_active = bool(getattr(node_or_dict, 'is_active', True))
        adapter_type = str(getattr(node_or_dict, 'adapter_type', '') or '').strip().lower()
        base_url = str(getattr(node_or_dict, 'base_url', '') or '').strip().lower()
        allowed_hosts = getattr(node_or_dict, 'allowed_hosts', None) or []

    if not is_active:
        return False
    if adapter_type == 'nguonc_v1' or 'nguonc' in base_url or 'streamc.xyz' in base_url:
        return True
    if isinstance(allowed_hosts, (list, tuple, set)):
        return any('streamc.xyz' in str(h or '').lower() for h in allowed_hosts)
    return 'streamc.xyz' in str(allowed_hosts or '').lower()


def _is_allowed_episode(ep, *, allow_inactive_node: bool = False) -> bool:
    """
    Provider-agnostic episode validity gate relying on active ServerNode & Episode SSOT
    (NEVER drops ophim/nguonc/generic_json/custom source_provider or server_kind tags).
    Still blocks orphan/legacy `streamc.xyz` poison rows unless bound to an active NguonC node.
    """
    allows_streamc = False
    if isinstance(ep, dict):
        srv = ep.get('server')
        ep_node = ep.get('server_node')
        if ep_node and _node_allows_streamc(ep_node):
            allows_streamc = True
        elif isinstance(srv, dict) and _node_allows_streamc(srv.get('server_node')):
            allows_streamc = True
        else:
            # Dict payloads from serializer/cache may carry server_id / servers bound to active NguonC node
            sv_list = ep.get('servers')
            if isinstance(sv_list, list) and sv_list:
                active_nodes = get_active_server_nodes_config()
                active_map = {str(n.get('_id') or ''): n for n in active_nodes if n.get('_id')}
                for sv in sv_list:
                    if isinstance(sv, dict):
                        sid = str(sv.get('server_id') or sv.get('node_id') or sv.get('id') or '')
                        if sid and _node_allows_streamc(active_map.get(sid)):
                            allows_streamc = True
                            break
        urls = (
            ep.get('raw_m3u8_url'),
            ep.get('m3u8_url'),
            ep.get('link_m3u8'),
            ep.get('hls_url'),
            ep.get('embed_url'),
            ep.get('link_embed'),
            ep.get('url'),
            ep.get('playback_url'),
        )
    else:
        srv = getattr(ep, 'server', None)
        ep_node = getattr(ep, 'server_node', None) or (getattr(srv, 'server_node', None) if srv else None)
        if not allow_inactive_node and ep_node is not None and not getattr(ep_node, 'is_active', True):
            return False
        if ep_node is not None and _node_allows_streamc(ep_node):
            allows_streamc = True
        urls = (
            getattr(ep, 'raw_m3u8_url', ''),
            getattr(ep, 'hls_url', ''),
            getattr(ep, 'embed_url', ''),
            getattr(ep, 'url', ''),
        )

    if not allows_streamc:
        for u in urls:
            if u and 'streamc.xyz' in str(u).lower():
                return False
    return True


# Backward-compatible alias for legacy callers
_is_allowed_kkphim_episode = _is_allowed_episode


def _extract_client_ip(context: dict) -> str:
    if not context or not isinstance(context, dict):
        return ''
    request = context.get('request')
    if request and hasattr(request, 'META'):
        return get_client_ip(request)
    return ''


def _extract_effective_hls(instance_or_dict) -> str:
    """
    Trích xuất link HLS (.m3u8) thực tế.
    Trả về '' nếu chỉ có link iframe/embed (không có .m3u8).
    """
    if isinstance(instance_or_dict, dict):
        raw = (instance_or_dict.get('raw_m3u8_url') or instance_or_dict.get('m3u8_url') or instance_or_dict.get('link_m3u8') or '').strip()
        hls = (instance_or_dict.get('hls_url') or '').strip()
        embed = (instance_or_dict.get('embed_url') or instance_or_dict.get('link_embed') or instance_or_dict.get('url') or '').strip()
        playback = (instance_or_dict.get('playback_url') or '').strip()
    else:
        raw = (getattr(instance_or_dict, 'raw_m3u8_url', '') or '').strip()
        hls = (getattr(instance_or_dict, 'hls_url', '') or '').strip()
        embed = (getattr(instance_or_dict, 'embed_url', '') or getattr(instance_or_dict, 'url', '') or '').strip()
        playback = (getattr(instance_or_dict, 'playback_url', '') or '').strip()

    extracted = ''
    if raw and '.m3u8' in raw.lower():
        extracted = raw
    elif hls and '.m3u8' in hls.lower() and hls.startswith(('http://', 'https://', '/static/hls/', '/media/')):
        extracted = hls
    elif embed and '.m3u8' in embed.lower():
        cand = extract_m3u8_from_embed(embed)
        if cand and '.m3u8' in cand.lower():
            extracted = cand
    elif playback and '/api/v1/stream/m/' in playback:
        tok = playback.split('/api/v1/stream/m/', 1)[1].split('.', 1)[0]
        payload = decrypt_stream_token(tok)
        if payload and payload.get('u'):
            extracted = payload['u']
    elif hls and '/api/v1/stream/m/' in hls:
        tok = hls.split('/api/v1/stream/m/', 1)[1].split('.', 1)[0]
        payload = decrypt_stream_token(tok)
        if payload and payload.get('u'):
            extracted = payload['u']
    elif hls and 'token=' in hls:
        tok = hls.split('token=', 1)[1].split('&', 1)[0]
        dec = decrypt_stream_url(tok)
        if dec and '.m3u8' in dec.lower():
            extracted = dec
    elif hls and '/api/streams/play/' in hls:
        tok = hls.split('/api/streams/play/', 1)[1].split('/', 1)[0]
        dec = decrypt_stream_url(tok)
        if dec and '.m3u8' in dec.lower():
            extracted = dec
    elif playback and '.m3u8' in playback.lower() and playback.startswith(('http://', 'https://', '/static/hls/', '/media/')):
        extracted = playback
    return sanitize_direct_stream_url(extracted, is_hls=True) if extracted else ''


def _extract_effective_embed(instance_or_dict) -> str:
    """Trích xuất link Embed / Player dự phòng từ Episode (dict hoặc model instance)."""
    if isinstance(instance_or_dict, dict):
        embed = (instance_or_dict.get('embed_url') or instance_or_dict.get('link_embed') or '').strip()
        raw_url = (instance_or_dict.get('url') or '').strip()
    else:
        embed = (getattr(instance_or_dict, 'embed_url', '') or getattr(instance_or_dict, 'link_embed', '') or '').strip()
        raw_url = (getattr(instance_or_dict, 'url', '') or '').strip()

    for candidate in (embed, raw_url):
        if not candidate:
            continue
        target = candidate
        if '/api/streams/embed/' in target:
            tok = target.split('/api/streams/embed/', 1)[1].split('/', 1)[0].split('?', 1)[0]
            target = decrypt_stream_url(tok) or ''
        if not target:
            continue
        if target.lower().split('?', 1)[0].endswith('.m3u8'):
            continue
        sanitized = sanitize_direct_stream_url(target, is_hls=False)
        if sanitized:
            return sanitized
    return ''


def get_active_server_nodes_config() -> list[dict]:
    """
    Đọc danh sách ServerNode đang hoạt động từ CSDL (Single Source of Truth),
    sắp xếp theo priority, createdAt và đệm cache 60s.
    - Chỉ seed duy nhất `Server 1` khi bảng ServerNode đang trống hoàn toàn.
    - Nếu bảng ServerNode đã có dữ liệu nhưng Admin tắt toàn bộ (`is_active=False`),
      cache và trả về `[]` — TUYỆT ĐỐI KHÔNG tự bịa server ảo!
    """
    cached = cache.get(CACHE_KEY_ACTIVE_SERVER_NODES)
    if isinstance(cached, list):
        return cached

    try:
        if not ServerNode.objects.exists():
            for item in DEFAULT_SERVER_NODES_SEED:
                ServerNode.objects.create(**item)

        active_qs = ServerNode.objects.filter(is_active=True).order_by('priority', 'createdAt')
        nodes = [
            {
                '_id': str(node._id),
                'id': str(node._id),
                'server_id': str(node._id),
                'code': node.code or f"node-{idx}",
                'name': (node.name or f"Server {idx}").strip(),
                'label': (node.name or f"Server {idx}").strip(),
                'server_type': node.server_type or 'direct_hls',
                'adapter_type': getattr(node, 'adapter_type', 'auto') or 'auto',
                'display_badge': node.display_badge or 'VIP',
                'source_mode': node.source_mode or 'direct',
                'image_base_url': getattr(node, 'image_base_url', '') or '',
                'image_orientation_mode': getattr(node, 'image_orientation_mode', 'auto') or 'auto',
                'hls_ad_filter_profile': getattr(node, 'hls_ad_filter_profile', 'auto') or 'auto',
                'allowed_hosts': list(getattr(node, 'allowed_hosts', None) or []),
                'is_primary_metadata': bool(getattr(node, 'is_primary_metadata', False)),
                'provider_config': dict(getattr(node, 'provider_config', None) or {}),
                'config_json': node.config_json or {},
                'base_url': node.base_url or '',
                'priority': node.priority if node.priority is not None else idx,
                'is_active': bool(node.is_active),
                'status': node.status or 'online',
            }
            for idx, node in enumerate(active_qs, start=1)
        ]
    except Exception:
        nodes = []

    cache.set(CACHE_KEY_ACTIVE_SERVER_NODES, nodes, timeout=60)
    return nodes


def _get_primary_image_orientation_mode(active_nodes: list[dict] | None = None) -> str:
    """Resolve effective image_orientation_mode ('standard' | 'kkphim_inverted') from cached active ServerNodes."""
    nodes = active_nodes if active_nodes is not None else get_active_server_nodes_config()
    if not nodes:
        return 'standard'
    primary = next((n for n in nodes if n.get('is_primary_metadata')), None) or nodes[0]
    mode = str(primary.get('image_orientation_mode') or 'auto').strip().lower()
    if mode in ('standard', 'kkphim_inverted'):
        return mode
    try:
        from core.providers import ProviderAdapterRegistry
        adapter = ProviderAdapterRegistry.infer_adapter_for_node(primary)
        return adapter.get_image_orientation(primary)
    except Exception:
        return 'standard'


def _format_server_entry(
    idx: int,
    node: dict,
    playback_url: str = '',
    stream_type: str = 'hls',
    m3u8_url: str = '',
    embed_url: str = '',
    requires_resolve: bool = False,
    resolve_url: str = '',
    custom_name: str = '',
) -> dict:
    """Standardized builder for episode server payloads guaranteeing SSOT field contracts."""
    node_id = str(node.get('_id') or node.get('server_id') or node.get('id') or f"sv_{idx}")
    node_code = str(node.get('code') or '').strip()
    name = (custom_name or node.get('name') or node.get('label') or f"Server {idx}").strip()
    s_type = node.get('server_type') or ('embed_iframe' if stream_type == 'embed' else ('direct_mp4' if stream_type == 'mp4' else 'direct_hls'))
    badge = node.get('display_badge') or ('VIP' if stream_type == 'hls' else ('MP4' if stream_type == 'mp4' else ('Embed' if stream_type in ('embed', 'iframe') else 'HLS')))
    raw_prio = node.get('priority')
    prio = raw_prio if raw_prio is not None else idx
    req_resolve = bool(requires_resolve or s_type == 'external_api')
    res_url = resolve_url or (f"/api/v1/stream/resolve-node/{node_id}/" if req_resolve else '')

    return {
        'id': node_id,
        'server_id': node_id,
        'node_id': node_id,
        'code': node_code,
        'label': name,
        'name': name,
        'server_name': name,
        'server_type': s_type,
        'display_badge': badge,
        'priority': prio,
        'stream_type': stream_type,
        'playback_url': playback_url,
        'm3u8_url': m3u8_url or (playback_url if stream_type == 'hls' else ''),
        'embed_url': embed_url or (playback_url if stream_type in ('embed', 'iframe', 'mp4') else ''),
        'requires_resolve': req_resolve,
        'resolve_url': res_url,
    }


def _wrap_hls_for_public(
    raw_m3u8: str,
    *,
    client_ip: str = '',
    proxy_segments: bool = False,
    ad_filter_profile: str | None = None,
    source_mode: str | None = None,
) -> str:
    """Rewrite a sanitized HLS URL for public playback via CDN HLS proxy when enabled."""
    if not raw_m3u8:
        return ''
    u = str(raw_m3u8).strip()
    if u.startswith(('/static/hls/', '/media/')):
        cdn_base = get_cdn_base_url()
        return f"{cdn_base}{u}" if cdn_base else u
    is_proxy_mode = bool(proxy_segments or str(source_mode or '').strip().lower() == 'proxy')
    if is_cdn_hls_proxy_enabled():
        return build_cdn_hls_manifest_url(
            u,
            force_proxy=is_proxy_mode,
            profile=ad_filter_profile,
            segment_mode=('proxy' if is_proxy_mode else None),
        )
    if is_backend_stream_proxy_enabled():
        payload: dict[str, object] = {'u': u, 'ip': client_ip}
        if is_proxy_mode:
            payload['ps'] = 1
        if ad_filter_profile and str(ad_filter_profile).strip().lower() != 'auto':
            payload['p'] = str(ad_filter_profile).strip().lower()
        tok = encrypt_stream_token(payload)
        return f"/api/v1/stream/m/{tok}.m3u8"
    return sanitize_direct_stream_url(u, is_hls=True)


def build_episode_servers_payload(
    m3u8_sources: list[str],
    embed_sources: list[str],
    client_ip: str = '',
    active_nodes: list[dict] = None,
    node_streams: dict[str, dict] | None = None,
    episode_context: dict | None = None,
) -> list[dict]:
    """
    Xây dựng danh sách server phát cho một tập phim dựa TUYỆT ĐỐI trên active ServerNode trong DB (SSOT):
    - Nếu Admin tắt hết ServerNode (`nodes == []`), trả về `[]` (không bịa server giả).
    - Không bao giờ tự tổng hợp `Server #2` / `Embed Dự Phòng` khi Admin không có node embed active.
    - `direct_hls`: CHỈ phát HLS thuộc ServerNode này (EpisodeServer / node-owned Episode / template / CDN prefix),
      TUYỆT ĐỐI KHÔNG nhân bản `.m3u8` của Server 1 sang Server 2.
    - `direct_mp4`: phát `playback_url` với `stream_type='mp4'`, TUYỆT ĐỐI KHÔNG bọc `.mp4` qua `/px/hls/m/<token>.m3u8`.
    - `embed_iframe`: CHỈ phát embed URL của chính ServerNode này (hoặc template `node.base_url`),
      TUYỆT ĐỐI KHÔNG ăn cắp `player.phimapi.com` của Server 1 sang Server 2.
    - `external_api`: đính kèm đầy đủ `slug`, `ep`, `season`, `audio_type` trên `resolve_url`.
    """
    nodes = get_active_server_nodes_config() if active_nodes is None else list(active_nodes)
    if not nodes:
        return []

    clean_m3u8 = list(
        dict.fromkeys(
            s for u in (m3u8_sources or [])
            if u and (s := sanitize_direct_stream_url(str(u), is_hls=True))
        )
    )
    clean_embeds = list(
        dict.fromkeys(
            s for u in (embed_sources or [])
            if u and (s := sanitize_direct_stream_url(str(u), is_hls=False))
        )
    )
    clean_non_phimapi_embeds = [
        u for u in clean_embeds if 'player.phimapi.com' not in u.lower()
    ]
    clean_mp4s = [u for u in clean_embeds if _is_direct_video_url(u)]

    servers: list[dict] = []
    hls_node_cursor = 0
    embed_node_cursor = 0
    mp4_node_cursor = 0

    for idx, node in enumerate(nodes, start=1):
        node_id = str(node.get('_id') or node.get('server_id') or node.get('id') or f"sv_{idx}")
        n_type = (node.get('server_type') or 'direct_hls').strip().lower()
        node_specific = (node_streams or {}).get(node_id) if isinstance(node_streams, dict) else None
        node_base_lower = str(node.get('base_url') or '').strip().lower()

        if n_type == 'external_api':
            res_url = f"/api/v1/stream/resolve-node/{node_id}/"
            if isinstance(episode_context, dict) and episode_context.get('slug'):
                q_params = {
                    'slug': str(episode_context.get('slug') or '').strip(),
                    'ep': str(episode_context.get('ep') or 1),
                    'season': str(episode_context.get('season') or 1),
                }
                if episode_context.get('audio_type'):
                    q_params['audio_type'] = str(episode_context['audio_type'])
                res_url = f"{res_url}?{urlencode(q_params)}"
            servers.append(
                _format_server_entry(
                    idx=idx,
                    node=node,
                    playback_url=res_url,
                    stream_type='resolve',
                    requires_resolve=True,
                    resolve_url=res_url,
                )
            )
            continue

        if n_type in ('embed_iframe', 'embed_provider'):
            own_embeds = list((node_specific or {}).get('embed') or [])
            # Never steal Server 1's player.phimapi.com unless this node explicitly configures player.phimapi.com
            if 'player.phimapi.com' not in node_base_lower:
                own_embeds = [u for u in own_embeds if 'player.phimapi.com' not in str(u).lower()]

            emb_url = ''
            if own_embeds:
                emb_url = own_embeds[0]
            else:
                tpl_emb = _format_node_template_url(node, episode_context)
                if tpl_emb:
                    emb_url = sanitize_direct_stream_url(tpl_emb, is_hls=False)
                elif node_streams is None and embed_node_cursor < len(clean_non_phimapi_embeds):
                    emb_url = clean_non_phimapi_embeds[embed_node_cursor]
                    embed_node_cursor += 1

            if not emb_url:
                continue
            if '.m3u8' in emb_url.lower():
                from core.services.crawler_service import extract_m3u8_from_embed
                extracted_hls = extract_m3u8_from_embed(emb_url)
                sanitized_hls = sanitize_direct_stream_url(extracted_hls, is_hls=True) if extracted_hls else ''
                if sanitized_hls:
                    wrapped = _wrap_hls_for_public(
                        sanitized_hls,
                        client_ip=client_ip,
                        ad_filter_profile=node.get('hls_ad_filter_profile'),
                        source_mode=node.get('source_mode'),
                    )
                    if wrapped:
                        servers.append(
                            _format_server_entry(
                                idx=idx,
                                node=node,
                                playback_url=wrapped,
                                stream_type='hls',
                                m3u8_url=wrapped,
                                embed_url=emb_url,
                            )
                        )
                        continue
            s_type = 'mp4' if _is_direct_video_url(emb_url) else 'embed'
            servers.append(
                _format_server_entry(
                    idx=idx,
                    node=node,
                    playback_url=emb_url,
                    stream_type=s_type,
                    embed_url=emb_url,
                )
            )
            continue

        if n_type == 'direct_mp4':
            own_mp4_candidates = (
                list((node_specific or {}).get('mp4') or [])
                + list((node_specific or {}).get('embed') or [])
                + list((node_specific or {}).get('m3u8') or [])
            )
            mp4_url = next((u for u in own_mp4_candidates if _is_direct_video_url(u)), '')
            if not mp4_url:
                tpl_mp4 = _format_node_template_url(node, episode_context)
                if tpl_mp4 and _is_direct_video_url(tpl_mp4):
                    mp4_url = sanitize_direct_stream_url(tpl_mp4, is_hls=False)
                elif node_streams is None and mp4_node_cursor < len(clean_mp4s):
                    mp4_url = clean_mp4s[mp4_node_cursor]
                    mp4_node_cursor += 1
            if not mp4_url:
                continue
            servers.append(
                _format_server_entry(
                    idx=idx,
                    node=node,
                    playback_url=mp4_url,
                    stream_type='mp4',
                    m3u8_url='',
                    embed_url=mp4_url,
                )
            )
            continue

        # Default HLS-capable ServerNode types: direct_hls, hls_cdn, gdrive_proxy, storage_direct
        node_m3u8s = list((node_specific or {}).get('m3u8') or [])
        node_mp4s = list((node_specific or {}).get('mp4') or [])
        node_embeds = list((node_specific or {}).get('embed') or [])
        src_m3u8 = ''
        if node_m3u8s:
            src_m3u8 = node_m3u8s[0]
        else:
            tpl_hls = _format_node_template_url(node, episode_context)
            if tpl_hls:
                src_m3u8 = sanitize_direct_stream_url(tpl_hls, is_hls=(not _is_direct_video_url(tpl_hls)))
            elif node_embeds:
                from core.services.crawler_service import extract_m3u8_from_embed
                for emb_cand in node_embeds:
                    ext_hls = extract_m3u8_from_embed(emb_cand)
                    if ext_hls:
                        sanitized_ext = sanitize_direct_stream_url(ext_hls, is_hls=True)
                        if sanitized_ext:
                            src_m3u8 = sanitized_ext
                            break
            if not src_m3u8 and clean_m3u8:
                transformed = _apply_node_cdn_prefix_transform(clean_m3u8[0], node)
                if transformed:
                    src_m3u8 = transformed
                elif node_streams is None and hls_node_cursor < len(clean_m3u8):
                    # Direct call without per-node map: consume at most 1 distinct source per node (NEVER duplicate!)
                    src_m3u8 = clean_m3u8[hls_node_cursor]

        if not src_m3u8 and n_type == 'storage_direct' and node_mp4s:
            src_m3u8 = node_mp4s[0]

        if not src_m3u8:
            continue

        hls_node_cursor += 1
        # Guard: if a direct MP4/WebM URL ended up on a storage_direct/direct_hls node, NEVER wrap in .m3u8 proxy!
        if _is_direct_video_url(src_m3u8) and '.m3u8' not in src_m3u8.lower():
            servers.append(
                _format_server_entry(
                    idx=idx,
                    node=node,
                    playback_url=src_m3u8,
                    stream_type='mp4',
                    m3u8_url='',
                    embed_url=src_m3u8,
                )
            )
            continue

        playback = _wrap_hls_for_public(
            src_m3u8,
            client_ip=client_ip,
            proxy_segments=(n_type == 'gdrive_proxy'),
            ad_filter_profile=node.get('hls_ad_filter_profile'),
            source_mode=node.get('source_mode'),
        )
        if not playback:
            continue

        servers.append(
            _format_server_entry(
                idx=idx,
                node=node,
                playback_url=playback,
                stream_type='hls',
                m3u8_url=playback,
            )
        )

    return servers


def _clean_single_server_name(raw_name: str, index: int = 1) -> str:
    """
    Normalize raw server_name strictly into canonical audio track label:
    'Vietsub', 'Thuyết Minh', or 'Lồng Tiếng'. Never returns 'MeoPhim VIP #1'.
    """
    label, _ = normalize_audio_type(raw_name)
    return label


def _resolve_audio_group_info(raw_name: str, fallback_idx: int = 1) -> tuple[str, int]:
    """
    Deterministically resolve (canonical_audio_type, priority) via cdn_rewriter.normalize_audio_type:
    - Lồng Tiếng  -> ('Lồng Tiếng', 3)
    - Thuyết Minh -> ('Thuyết Minh', 2)
    - Everything else -> ('Vietsub', 1)
    NEVER returns 'MeoPhim VIP #1' or upstream provider names.
    """
    return normalize_audio_type(raw_name)


def _audio_type_key(audio_type: str) -> str:
    if audio_type == 'Thuyết Minh':
        return 'thuyet-minh'
    if audio_type == 'Lồng Tiếng':
        return 'long-tieng'
    return 'vietsub'


def _annotate_group_servers_with_audio(
    servers: list[dict],
    audio_label: str,
    audio_priority: int,
) -> list[dict]:
    """
    Strict 2-Tier Separation:
    NEVER overwrite `sv['name']` or `sv['label']` with `f"{audio_label} ({original_name})"`.
    Preserve pure Admin ServerNode identity (`id`, `server_id`, `code`, `name`, `label`,
    `display_badge`, `server_type`, `priority`) and attach `audio_type` / `audio_label` separately.
    """
    annotated = []
    hls_seen = False

    for idx, raw_sv in enumerate(servers or [], start=1):
        sv = dict(raw_sv)
        s_type = sv.get('stream_type') or 'hls'
        node_id = str(sv.get('server_id') or sv.get('node_id') or sv.get('id') or f"sv_{idx}")
        original_name = (sv.get('name') or sv.get('server_name') or sv.get('label') or f"Server {idx}").strip()
        raw_sv_prio = sv.get('priority')
        original_priority = raw_sv_prio if raw_sv_prio is not None else idx
        is_primary_hls = (s_type == 'hls' and not hls_seen)
        if s_type == 'hls':
            hls_seen = True

        sv['id'] = node_id
        sv['server_id'] = node_id
        sv['node_id'] = node_id
        sv['code'] = str(sv.get('code') or '').strip()
        sv['name'] = original_name
        sv['label'] = original_name
        sv['server_name'] = original_name
        sv['display_badge'] = sv.get('display_badge') or ('VIP' if s_type == 'hls' else 'Embed')
        sv['server_type'] = sv.get('server_type') or ('embed_iframe' if s_type == 'embed' else 'direct_hls')
        sv['priority'] = original_priority
        sv['audio_type'] = audio_label
        sv['audio_label'] = audio_label
        sv['audio_priority'] = audio_priority
        sv['_is_primary_hls'] = is_primary_hls
        sv['_sub_idx'] = idx

        if 'requires_resolve' not in sv:
            sv['requires_resolve'] = (sv.get('server_type') == 'external_api')
        if 'resolve_url' not in sv:
            sv['resolve_url'] = f"/api/v1/stream/resolve-node/{node_id}/" if sv.get('requires_resolve') else ''
        if 'm3u8_url' not in sv:
            sv['m3u8_url'] = sv.get('playback_url') if s_type == 'hls' else ''
        if 'embed_url' not in sv:
            sv['embed_url'] = sv.get('playback_url') if s_type in ('embed', 'mp4') else ''

        annotated.append(sv)

    return annotated


def _get_base_api_url(context: dict) -> str:
    request = context.get('request') if context else None
    if request:
        return request.build_absolute_uri('/')[:-1]
    return 'http://127.0.0.1:8000'


def _is_admin_request(context: dict) -> bool:
    if not context or not isinstance(context, dict):
        return False
    if context.get('is_admin') or context.get('admin'):
        return True
    request = context.get('request')
    if request:
        user = getattr(request, 'user', None)
        if user and getattr(user, 'is_authenticated', False) and (user.is_superuser or user.is_staff):
            path = getattr(request, 'path', '')
            if '/admin/' in path or '/admin-suite/' in path or '/mralex/admin' in path:
                return True
    return False


def _obfuscate_embed_url(raw_url: str, raw_hls: str, context: dict) -> str:
    """Legacy helper preserving external non-HLS embed URLs while stripping ad-wrapped wrapper URLs."""
    if not raw_url:
        return ''
    clean_raw = str(raw_url).strip()
    lower_raw = clean_raw.lower()
    if not clean_raw or '.m3u8' in lower_raw or 'player.phimapi.com' in lower_raw:
        return ''
    if not is_backend_stream_proxy_enabled():
        return sanitize_direct_stream_url(clean_raw, is_hls=False)
    if is_stream_obfuscation_enabled():
        if _is_admin_request(context):
            return clean_raw
        token = encrypt_stream_url(clean_raw)
        return f"/api/streams/embed/{token}/"
    return clean_raw


def _extract_or_normalize_banner_video_url(raw_val: str | None) -> str:
    """
    Extract src from <iframe ...> embed snippets and normalize Bunny Stream /play/<lib>/<vid>
    URLs into /embed/<lib>/<vid> before running strict URL validation.
    """
    if raw_val is None:
        return ""
    val = str(raw_val).strip()
    if not val:
        return ""

    lower_raw = val.lower()
    if '<iframe' in lower_raw:
        if any(bad in lower_raw for bad in ('javascript:', 'data:', 'vbscript:', 'srcdoc=')):
            raise serializers.ValidationError("Mã nhúng <iframe> chứa thuộc tính hoặc giao thức không an toàn.")
        src_match = re.search(r'(?:^|\s)src\s*=\s*["\']([^"\']+)["\']', val, re.IGNORECASE)
        if not src_match:
            raise serializers.ValidationError("Không tìm thấy thuộc tính src hợp lệ trong mã nhúng <iframe>.")
        val = html.unescape(src_match.group(1)).strip()
        if val.startswith('//'):
            val = f"https:{val}"

    m_bunny = _BUNNY_STREAM_PLAY_RE.match(val)
    if m_bunny:
        host = m_bunny.group('host')
        lib_id = m_bunny.group('lib_id')
        vid_id = m_bunny.group('vid_id')
        query = (m_bunny.group('query') or '').strip()
        if not query:
            query = 'autoplay=true&loop=true&preload=true&responsive=true'
        val = f"https://{host}/embed/{lib_id}/{vid_id}?{query}"

    return val


def _validate_safe_banner_url(
    value: str,
    *,
    allow_relative: bool = True,
    allow_site_paths: bool = False,
) -> str:
    """
    Zero-Trust URL validator for Hero Banner media & CTA fields:
    - Rejects control chars, internal whitespace, HTML/JS injection chars (<, >, ", ', `).
    - Strictly blocks javascript:, data:, vbscript:, file:, blob: and protocol-relative //.
    - Allows /media/ & /images/ when allow_relative=True.
    - Allows site-internal /... paths when allow_site_paths=True (for cta_link).
    - Otherwise enforces Django URLValidator(schemes=['http', 'https']) + parsed netloc.
    """
    if value is None:
        return ""
    val = str(value).strip()
    if not val:
        return ""
    if len(val) > 2048:
        raise serializers.ValidationError("URL không được vượt quá 2048 ký tự.")

    if any(ord(ch) < 32 or ord(ch) == 127 for ch in val):
        raise serializers.ValidationError("URL chứa ký tự điều khiển không hợp lệ.")
    if any(ch.isspace() for ch in val):
        raise serializers.ValidationError("URL không được chứa khoảng trắng.")
    if any(ch in val for ch in ('<', '>', '"', "'", '`')):
        raise serializers.ValidationError("URL chứa ký tự không an toàn.")

    lower_val = val.lower()
    if any(lower_val.startswith(scheme) for scheme in _UNSAFE_BANNER_URL_SCHEMES):
        raise serializers.ValidationError("Giao thức URL không được phép vì lý do bảo mật.")
    if val.startswith('//'):
        raise serializers.ValidationError("Không chấp nhận URL dạng protocol-relative (//).")

    if (allow_relative or allow_site_paths) and val.startswith('/'):
        if val.startswith('//') or val.startswith('/\\'):
            raise serializers.ValidationError("Không chấp nhận URL dạng protocol-relative (//).")
        if '..' in val or '\\' in val:
            raise serializers.ValidationError("Đường dẫn nội bộ không hợp lệ.")
        return val

    try:
        _BANNER_HTTP_URL_VALIDATOR(val)
    except DjangoValidationError:
        raise serializers.ValidationError(
            "URL không hợp lệ. Chỉ chấp nhận http://, https:// hoặc đường dẫn cho phép."
        )

    parsed = urlparse(val)
    if parsed.scheme.lower() not in ('http', 'https') or not parsed.netloc:
        raise serializers.ValidationError("URL phải có giao thức http:// hoặc https:// và tên miền hợp lệ.")

    return val


def _clean_banner_badge_text(value) -> str:
    if not value:
        return ""
    val = normalize_vietnamese_nfc(str(value).strip())
    if 'ghim thủ công' in val.lower():
        val = re.sub(r'ghim\s+thủ\s+công', '', val, flags=re.IGNORECASE).strip(' -|•·')
    return val


def validate_banner_url(url: str, field_name: str = "url") -> tuple[bool, str]:
    if not url:
        return True, ""
    cleaned = str(url).strip()
    if not cleaned:
        return True, ""
    lower = cleaned.lower()

    # Reject dangerous schemes anywhere in the URL
    dangerous_schemes = ('javascript:', 'data:', 'vbscript:', 'file:', 'about:')
    for scheme in dangerous_schemes:
        if scheme in lower:
            return False, f"Dangerous scheme '{scheme}' detected in {field_name}."

    # Reject protocol-relative or backslash-prefixed open redirect patterns ('//evil.com', '/\evil.com')
    if cleaned.startswith('//') or cleaned.startswith('/\\'):
        return False, f"Protocol-relative or backslash URL not allowed in {field_name}."

    # Must start with '/', 'https://', or 'http://localhost' (or http://127.0.0.1)
    allowed_prefixes = ('/', 'https://', 'http://localhost', 'http://127.0.0.1')
    if not any(lower.startswith(prefix) for prefix in allowed_prefixes):
        return False, f"{field_name} must start with '/' or 'https://' (or 'http://localhost'). Received: '{cleaned}'"

    return True, ""
