import copy
import random
import re
import sys
import uuid

from django.core.cache import cache
from django.db.models import F, Prefetch, Q

from core.cache_keys import CATEGORY_NAME_MAP_CACHE_KEY, get_movie_catalog_version
from core.models import Category, Episode, EpisodeServer, Movie, Review
from core.serializers import (
    _annotate_group_servers_with_audio,
    _extract_effective_embed,
    _get_primary_legacy_node_id,
    _is_allowed_episode,
    _node_allows_streamc,
    build_episode_servers_payload,
    get_active_server_nodes_config,
)
from core.services.security import (
    decrypt_stream_token,
    decrypt_stream_url,
    encrypt_stream_token,
    is_backend_stream_proxy_enabled,
    sanitize_direct_stream_url,
)
from core.utils.text_sanitizers import normalize_intent_query

_FACADE_MODULE = 'core.views.movie_views'


def _facade_attr(name: str, fallback):
    """Resolve attribute from core.views.movie_views so @patch('core.views.movie_views.X') applies."""
    facade = sys.modules.get(_FACADE_MODULE)
    if facade is not None:
        return getattr(facade, name, fallback)
    return fallback


# ==============================================================================
# TAXONOMY ROUTING, INTENT RESOLVER & SORT ALLOWLIST (Task 4)
# ==============================================================================

TAXONOMY_INTENT_MAP = {
    # Genre intents
    "tinh cam": ("genre", "tinh-cam"),
    "lang man": ("genre", "tinh-cam"),
    "hanh dong": ("genre", "hanh-dong"),
    "co trang": ("genre", "co-trang"),
    "vien tuong": ("genre", "vien-tuong"),
    "anime": ("genre", "hoat-hinh"),
    "hoat hinh": ("genre", "hoat-hinh"),
    "kinh di": ("genre", "kinh-di"),
    "hai huoc": ("genre", "hai-huoc"),
    # Country intents
    "han quoc": ("country", "han-quoc"),
    "phim han": ("country", "han-quoc"),
    "han": ("country", "han-quoc"),
    "trung quoc": ("country", "trung-quoc"),
    "phim trung": ("country", "trung-quoc"),
    "trung": ("country", "trung-quoc"),
    "au my": ("country", "au-my"),
    "phim my": ("country", "au-my"),
    "my": ("country", "au-my"),
    # Chieu rap intents
    "chieu rap": ("chieurap", True),
    "phim chieu rap": ("chieurap", True),
}

SORT_ALLOWLIST = {
    'latest': [F('source_modified_at').desc(nulls_last=True), '-updatedAt', '-createdAt', '-_id'],
    'view': ['-views', '-createdAt', '-_id'],
    'views': ['-views', '-createdAt', '-_id'],
    'rating': ['-rating', '-createdAt', '-_id'],
    'year': ['-year', '-createdAt', '-_id'],
    'oldest': ['year', 'createdAt', '-_id'],
    'comments': ['-numReviews', '-views', '-createdAt', '-_id'],
    'favorite': ['-rating', '-numReviews', '-views', '-_id'],
}

RAW_GENRE_LOOKUP = {
    'hanh-dong': ['Hành Động', 'Action'],
    'Hành Động': ['Hành Động', 'Action'],
    'vien-tuong': ['Viễn Tưởng', 'Science Fiction'],
    'Viễn Tưởng': ['Viễn Tưởng', 'Science Fiction'],
    'phieu-luu': ['Phiêu Lưu', 'Adventure'],
    'Phiêu Lưu': ['Phiêu Lưu', 'Adventure'],
    'hoat-hinh': ['Hoạt Hình', 'Animation', 'Anime'],
    'Hoạt Hình': ['Hoạt Hình', 'Animation', 'Anime'],
    'kinh-di': ['Kinh Dị', 'Horror'],
    'Kinh Dị': ['Kinh Dị', 'Horror'],
    'hai-huoc': ['Hài Hước', 'Comedy'],
    'Hài Hước': ['Hài Hước', 'Comedy'],
    'tinh-cam': ['Tình Cảm', 'Romance'],
    'Tình Cảm': ['Tình Cảm', 'Romance'],
    'bi-an': ['Bí Ẩn', 'Mysteri', 'Mystery'],
    'Bí Ẩn': ['Bí Ẩn', 'Mysteri', 'Mystery'],
    'chinh-kich': ['Chính Kịch', 'Drama'],
    'Chính Kịch': ['Chính Kịch', 'Drama'],
    'gia-tuong': ['Giả Tưởng', 'Giả Tượng', 'Fantasy', 'Thần Thoại'],
    'Giả Tưởng': ['Giả Tưởng', 'Giả Tượng', 'Fantasy', 'Thần Thoại'],
    'co-trang': ['Cổ Trang', 'Costume'],
    'Cổ Trang': ['Cổ Trang', 'Costume'],
    'tam-ly': ['Tâm Lý', 'Psychological'],
    'Tâm Lý': ['Tâm Lý', 'Psychological'],
    'vo-thuat': ['Võ Thuật', 'Martial Arts'],
    'Võ Thuật': ['Võ Thuật', 'Martial Arts'],
    'tai-lieu': ['Tài Liệu', 'Documentary'],
    'Tài Liệu': ['Tài Liệu', 'Documentary'],
    'chien-tranh': ['Chiến Tranh', 'War'],
    'Chiến Tranh': ['Chiến Tranh', 'War'],
    'hinh-su': ['Hình Sự', 'Crime'],
    'Hình Sự': ['Hình Sự', 'Crime'],
    'hoc-duong': ['Học Đường', 'School'],
    'Học Đường': ['Học Đường', 'School'],
    'gia-dinh': ['Gia Đình', 'Family'],
    'Gia Đình': ['Gia Đình', 'Family'],
    'am-nhac': ['Âm Nhạc', 'Music'],
    'Âm Nhạc': ['Âm Nhạc', 'Music'],
    'lich-su': ['Lịch Sử', 'History'],
    'Lịch Sử': ['Lịch Sử', 'History'],
    'khoa-hoc': ['Khoa Học', 'Science'],
    'Khoa Học': ['Khoa Học', 'Science'],
    'tre-em': ['Trẻ Em', 'Kids', 'Children'],
    'Trẻ Em': ['Trẻ Em', 'Kids', 'Children'],
    'mien-tay': ['Miền Tây', 'Western'],
    'Miền Tây': ['Miền Tây', 'Western'],
    'the-thao': ['Thể Thao', 'Sport'],
    'Thể Thao': ['Thể Thao', 'Sport'],
    'than-thoai': ['Thần Thoại', 'Mythology'],
    'Thần Thoại': ['Thần Thoại', 'Mythology'],
    'superheroes': ['Siêu Anh Hùng', 'Superheroes'],
    'sieu-anh-hung': ['Siêu Anh Hùng', 'Superheroes'],
    'thriller': ['Giật Gân', 'Thriller'],
    'giat-gan': ['Giật Gân', 'Thriller'],
    'phim-18': ['Phim 18+', 'Phim 18', '18+'],
    'Phim 18+': ['Phim 18+', 'Phim 18', '18+'],
    'phim-ngan': ['Phim Ngắn', 'Short'],
    'Phim Ngắn': ['Phim Ngắn', 'Short'],
    'kinh-dien': ['Kinh Điển', 'Classic'],
    'Kinh Điển': ['Kinh Điển', 'Classic'],
}

RAW_COUNTRY_LOOKUP = {
    'han-quoc': ['Hàn Quốc', 'Korea'],
    'Hàn Quốc': ['Hàn Quốc', 'Korea'],
    'trung-quoc': ['Trung Quốc', 'China'],
    'Trung Quốc': ['Trung Quốc', 'China'],
    'au-my': ['Âu Mỹ', 'Mỹ', 'United States', 'US', 'UK'],
    'Âu Mỹ': ['Âu Mỹ', 'Mỹ', 'United States', 'US', 'UK'],
    'viet-nam': ['Việt Nam', 'Vietnam'],
    'Việt Nam': ['Việt Nam', 'Vietnam'],
    'nhat-ban': ['Nhật Bản', 'Japan'],
    'Nhật Bản': ['Nhật Bản', 'Japan'],
    'thai-lan': ['Thái Lan', 'Thailand'],
    'Thái Lan': ['Thái Lan', 'Thailand'],
    'dai-loan': ['Đài Loan', 'Taiwan'],
    'Đài Loan': ['Đài Loan', 'Taiwan'],
    'hong-kong': ['Hồng Kông', 'Hong Kong'],
    'Hồng Kông': ['Hồng Kông', 'Hong Kong'],
    'anh': ['Anh', 'UK', 'Anh Quốc'],
    'Anh': ['Anh', 'UK', 'Anh Quốc'],
    'an-do': ['Ấn Độ', 'India'],
    'Ấn Độ': ['Ấn Độ', 'India'],
    'phap': ['Pháp', 'France'],
    'Pháp': ['Pháp', 'France'],
    'canada': ['Canada'],
    'Canada': ['Canada'],
    'duc': ['Đức', 'Germany'],
    'Đức': ['Đức', 'Germany'],
    'tay-ban-nha': ['Tây Ban Nha', 'Spain'],
    'Tây Ban Nha': ['Tây Ban Nha', 'Spain'],
    'y': ['Ý', 'Italy'],
    'Ý': ['Ý', 'Italy'],
    'uc': ['Úc', 'Australia'],
    'Úc': ['Úc', 'Australia'],
    'nga': ['Nga', 'Russia'],
    'Nga': ['Nga', 'Russia'],
}

_get_movie_catalog_version = get_movie_catalog_version


def _build_csv_token_q(field_name: str, term: str) -> Q:
    """Build boundary-safe case-insensitive Q matching a single CSV token (prevents 'US' matching 'Russia')."""
    clean_term = str(term or '').strip()
    if not clean_term:
        return Q()
    pattern = rf'(^|,\s*){re.escape(clean_term)}(\s*,|$)'
    return Q(**{f'{field_name}__iexact': clean_term}) | Q(**{f'{field_name}__iregex': pattern})


def _resolve_category_names(kind: str, slugs: list[str]) -> list[str]:
    """Resolve Category names for `(kind, slugs)` via a 300s cached map (avoids repeated SQL queries)."""
    cache_obj = _facade_attr('cache', cache)
    category_cls = _facade_attr('Category', Category)
    cached_map = cache_obj.get(CATEGORY_NAME_MAP_CACHE_KEY)
    if not isinstance(cached_map, dict):
        mapping: dict[str, dict[str, str]] = {}
        for c_kind, c_slug, c_name in category_cls.objects.values_list('kind', 'slug', 'name'):
            if c_kind and c_slug and c_name:
                mapping.setdefault(str(c_kind), {})[str(c_slug)] = str(c_name)
        cache_obj.set(CATEGORY_NAME_MAP_CACHE_KEY, mapping, timeout=300)
        cached_map = mapping
    kind_map = cached_map.get(kind) or {}
    names: list[str] = []
    for slug_item in slugs:
        name = kind_map.get(slug_item)
        if name and name not in names:
            names.append(name)
    return names


def _build_taxonomy_filter_q(
    *,
    kind: str,
    raw_value: str,
    field_name: str,
    lookup_map: dict[str, list[str]],
) -> Q:
    """Build relational M2M + boundary-safe CSV fallback filter for genre/country."""
    slug_val = normalize_intent_query(raw_value).replace(' ', '-')
    terms = list(
        lookup_map.get(raw_value)
        or lookup_map.get(slug_val)
        or [raw_value]
    )
    if raw_value not in terms:
        terms.append(raw_value)
    resolve_names = _facade_attr('_resolve_category_names', _resolve_category_names)
    for cat_name in resolve_names(kind, [raw_value, slug_val]):
        if cat_name and cat_name not in terms:
            terms.append(cat_name)

    q = Q(categories__slug=raw_value) | Q(categories__slug=slug_val)
    for term in terms:
        clean_t = str(term or '').strip()
        if clean_t:
            q |= _build_csv_token_q(field_name, clean_t)
    return q


def _apply_taxonomy_and_chieurap_filters(
    qs,
    *,
    genre: str = '',
    country: str = '',
    chieurap: bool = False,
):
    """Apply relational/CSV genre, country, and chieurap filters consistently."""
    movie_cls = _facade_attr('Movie', Movie)
    build_taxonomy_q = _facade_attr('_build_taxonomy_filter_q', _build_taxonomy_filter_q)

    # Exact relational genre filtering: categories__slug or boundary-safe CSV match
    if genre:
        qs = qs.filter(
            build_taxonomy_q(
                kind='genre',
                raw_value=genre,
                field_name='genres',
                lookup_map=RAW_GENRE_LOOKUP,
            )
        )

    # Country filtering: categories__slug or boundary-safe CSV match
    if country:
        qs = qs.filter(
            build_taxonomy_q(
                kind='country',
                raw_value=country,
                field_name='country',
                lookup_map=RAW_COUNTRY_LOOKUP,
            )
        )

    # Chieurap filtering: is_chieurap=True or type='chieurap'
    if chieurap:
        if any(f.name == 'is_chieurap' for f in movie_cls._meta.fields):
            qs = qs.filter(Q(is_chieurap=True) | Q(type='chieurap'))
        else:
            qs = qs.filter(type='chieurap')

    return qs


def resolve_search_intent(query_str: str):
    """
    Intent Resolver:
    - Normalizes query: strips accents (unicodedata NFKD), lowercases, strips leading 'phim '.
    - Matches against TAXONOMY_INTENT_MAP.
    - Returns (intent_type, val) or None.
    """
    if not query_str:
        return None
    cleaned = normalize_intent_query(query_str)
    if not cleaned:
        return None

    # Check full normalized query
    if cleaned in TAXONOMY_INTENT_MAP:
        return TAXONOMY_INTENT_MAP[cleaned]

    # Check with leading "phim " stripped
    if cleaned.startswith("phim "):
        stripped = cleaned[5:].strip()
        if stripped in TAXONOMY_INTENT_MAP:
            return TAXONOMY_INTENT_MAP[stripped]

    return None


def _is_read_only_edge() -> bool:
    """Return True when running as read-only Edge VPS (SERVER_ROLE='edge')."""
    from django.conf import settings as dj_settings
    return str(getattr(dj_settings, 'SERVER_ROLE', '') or '').strip().lower() == 'edge'


def _is_admin_refresh_allowed(request) -> bool:
    """Chỉ cho phép tham số ?refresh=1 / ?retry=1 bỏ qua cache khi người gọi là Admin/Staff hợp lệ."""
    user = getattr(request, 'user', None)
    if user and getattr(user, 'is_authenticated', False):
        if user.is_staff or user.is_superuser:
            return True
        profile = getattr(user, 'profile', None)
        role = (
            getattr(profile, 'role', None)
            or getattr(user, 'role', '')
            or ''
        ).strip().lower()
        if role in ('admin', 'superadmin'):
            return True
    try:
        from core.views.admin_suite_views import _get_authenticated_admin
        return _get_authenticated_admin(request) is not None
    except Exception:
        return False


def _rotate_movie_pool(qs, slot_seed, limit=12, pool_size=240):
    """
    Thuật toán luân chuyển phim động tự động theo chu kỳ thời gian (3 phút/lần) siêu tốc:
    - Chỉ lấy danh sách tối đa 240 ID trong 1 câu SQL duy nhất (không dùng COUNT() hay nhiều OFFSET).
    - Xoay vòng (rotate) và xáo trộn ngay trên mảng Python pool_ids rồi truy vấn Movie.objects.filter(_id__in=selected_ids).
    """
    movie_cls = _facade_attr('Movie', Movie)
    rng = random.Random(slot_seed)
    effective_pool = min(max(int(limit), int(pool_size or 240)), 240)
    pool_ids = list(dict.fromkeys(qs.values_list('_id', flat=True)[:effective_pool]))
    if not pool_ids:
        return []

    if len(pool_ids) > 1:
        shift = int(slot_seed) % len(pool_ids)
        pool_ids = pool_ids[shift:] + pool_ids[:shift]
        rng.shuffle(pool_ids)

    selected_ids = pool_ids[:limit]
    movies_map = {m._id: m for m in movie_cls.objects.filter(_id__in=selected_ids)}
    return [movies_map[mid] for mid in selected_ids if mid in movies_map]


def find_movie_by_id_or_slug(pk, prefetch=False, published_only=False):
    """
    Tìm kiếm movie an toàn theo UUID (có hoặc không gạch nối) hoặc theo slug URL.
    Không bao giờ gây crash 500 do lỗi ValidationError định dạng UUID.
    """
    if not pk:
        return None
    clean_pk = str(pk).strip()
    movie_cls = _facade_attr('Movie', Movie)
    review_cls = _facade_attr('Review', Review)
    episode_cls = _facade_attr('Episode', Episode)
    ep_server_cls = _facade_attr('EpisodeServer', EpisodeServer)

    qs = movie_cls.objects.filter(is_published=True) if published_only else movie_cls.objects
    if prefetch:
        qs = qs.prefetch_related(
            'actors',
            'categories',
            'directors',
            Prefetch(
                'review_set',
                queryset=review_cls.objects.filter(is_hidden=False).order_by('-createdAt'),
                to_attr='prefetched_visible_reviews'
            ),
            Prefetch(
                'episode_set',
                queryset=episode_cls.objects.select_related(
                    'server',
                    'server_node',
                    'server__server_node',
                ).filter(is_active=True).order_by('season', 'number', 'priority', 'server_name'),
                to_attr='prefetched_active_episodes'
            ),
            Prefetch(
                'episode_servers',
                queryset=ep_server_cls.objects.select_related('server_node').filter(is_active=True).order_by('priority', 'server_name'),
                to_attr='prefetched_active_episode_servers'
            ),
        )

    # 1. Thử giải mã UUID
    if len(clean_pk) in (32, 36):
        try:
            uid = uuid.UUID(clean_pk)
            m = qs.filter(_id=uid).first()
            if m:
                return m
        except Exception:
            pass

    # 2. Tìm theo slug
    m = qs.filter(slug=clean_pk).first()
    if m:
        return m

    # 3. Tìm theo string ID nếu có
    try:
        m = qs.filter(_id=clean_pk).first()
        if m:
            return m
    except Exception:
        pass

    return None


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
_SOURCE_DOMAIN_RE = re.compile(
    r'(?:(?<!me)ophim\d*|kkphim\d*|phimapi|streamc|kkphimplayer\d*)',
    re.IGNORECASE,
)


def _extract_raw_m3u8_from_ep_dict(ep: dict) -> str:
    """Trích xuất URL .m3u8 gốc từ dict tập phim (trả về '' nếu tập chỉ có iframe/embed)."""
    extracted = ''
    playback = (ep.get('playback_url') or '').strip()
    raw = (ep.get('raw_m3u8_url') or ep.get('m3u8_url') or ep.get('link_m3u8') or '').strip()
    hls = (ep.get('hls_url') or '').strip()

    if playback and '/api/v1/stream/m/' in playback:
        tok = playback.split('/api/v1/stream/m/', 1)[1].split('.', 1)[0]
        payload = decrypt_stream_token(tok)
        if payload and payload.get('u'):
            extracted = payload['u']
    elif raw and '.m3u8' in raw.lower():
        extracted = raw
    elif hls:
        if hls.startswith(('http://', 'https://', '/static/hls/', '/media/')) and '.m3u8' in hls.lower():
            extracted = hls
        elif '/api/v1/stream/m/' in hls:
            tok = hls.split('/api/v1/stream/m/', 1)[1].split('.', 1)[0]
            payload = decrypt_stream_token(tok)
            if payload and payload.get('u'):
                extracted = payload['u']
        elif 'token=' in hls:
            tok = hls.split('token=', 1)[1].split('&', 1)[0]
            dec = decrypt_stream_url(tok)
            if dec and '.m3u8' in dec.lower():
                extracted = dec
        elif '/api/streams/play/' in hls:
            tok = hls.split('/api/streams/play/', 1)[1].split('/', 1)[0]
            dec = decrypt_stream_url(tok)
            if dec and '.m3u8' in dec.lower():
                extracted = dec
    if not extracted and playback and playback.startswith(('http://', 'https://', '/static/hls/', '/media/')) and '.m3u8' in playback.lower():
        extracted = playback
    return sanitize_direct_stream_url(extracted, is_hls=True) if extracted else ''


def _rebind_v1_stream_url_for_ip(url_val: str, client_ip: str) -> str:
    """Re-mint a cached IP-neutral `/api/v1/stream/m/<token>.m3u8` URL bound to the requesting client_ip."""
    if not url_val or not isinstance(url_val, str) or '/api/v1/stream/m/' not in url_val:
        return url_val
    prefix, rest = url_val.split('/api/v1/stream/m/', 1)
    suffix = ''
    tok = rest
    if rest.endswith('.m3u8'):
        tok = rest[:-5]
        suffix = '.m3u8'
    payload = decrypt_stream_token(tok)
    if not payload or not payload.get('u'):
        return url_val
    new_payload = {'u': payload['u'], 'ip': client_ip or ''}
    if payload.get('ps'):
        new_payload['ps'] = payload['ps']
    fresh_tok = encrypt_stream_token(new_payload)
    return f"{prefix}/api/v1/stream/m/{fresh_tok}{suffix}"


def _rebind_v1_stream_tokens_for_ip(res_data: dict, client_ip: str) -> dict:
    """
    Deep-copy and re-sign any `/api/v1/stream/m/<fernet>.m3u8` URLs in a movie detail payload
    so shared Redis cache entries NEVER leak one client's IP-bound Fernet token to another IP.
    No-op fast path when backend stream proxy mode is disabled.
    """
    proxy_enabled_fn = _facade_attr('is_backend_stream_proxy_enabled', is_backend_stream_proxy_enabled)
    if not isinstance(res_data, dict) or not proxy_enabled_fn():
        return res_data

    out = copy.deepcopy(res_data)
    for top_key in ('playback_url', 'hls_url', 'signed_hls_url'):
        if top_key in out and isinstance(out[top_key], str):
            out[top_key] = _rebind_v1_stream_url_for_ip(out[top_key], client_ip)

    def _rewrite_server_list(servers):
        if not isinstance(servers, list):
            return
        for sv in servers:
            if not isinstance(sv, dict):
                continue
            for sv_key in ('playback_url', 'm3u8_url', 'hls_url'):
                if sv_key in sv and isinstance(sv[sv_key], str):
                    sv[sv_key] = _rebind_v1_stream_url_for_ip(sv[sv_key], client_ip)

    def _rewrite_episode_list(episodes):
        if not isinstance(episodes, list):
            return
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            for ep_key in ('playback_url', 'hls_url', 'signed_hls_url'):
                if ep_key in ep and isinstance(ep[ep_key], str):
                    ep[ep_key] = _rebind_v1_stream_url_for_ip(ep[ep_key], client_ip)
            _rewrite_server_list(ep.get('servers'))

    _rewrite_server_list(out.get('servers'))
    _rewrite_episode_list(out.get('episodes'))
    for grp in (out.get('server_groups') or []):
        if isinstance(grp, dict):
            _rewrite_episode_list(grp.get('episodes'))
    return out


def _sanitize_episode_dict_public(ep_raw: dict, *, proxy_enabled: bool, client_ip: str, active_nodes: list) -> dict | None:
    """
    Sanitize a single episode dict for public API output enforcing strict 2-Tier SSOT:
    - Tier 1: Pure Admin ServerNode identity (`id`, `server_id`, `code`, `name`, `label`, `display_badge`, `server_type`, `priority`).
    - Tier 2: Normalized `audio_type` (`Vietsub`, `Thuyết Minh`, `Lồng Tiếng`).
    - Strips all sensitive upstream source keys and streamc.xyz links.
    - Never attaches `link_embed` unless an active embed `ServerNode` exists in Admin.
    """
    if not active_nodes:
        return None
    if not isinstance(ep_raw, dict) or not _is_allowed_episode(ep_raw):
        return None

    from core.serializers import _has_active_embed_node, _wrap_hls_for_public
    from core.services.cdn_rewriter import normalize_audio_type

    active_node_map = {str(n.get('_id') or ''): n for n in active_nodes if n.get('_id')}
    active_embed = _has_active_embed_node(active_nodes)
    has_active_nguonc = any(_node_allows_streamc(n) for n in active_nodes)

    ep = dict(ep_raw)
    raw_m3u8 = _extract_raw_m3u8_from_ep_dict(ep)
    raw_embed = _extract_effective_embed(ep)
    if not has_active_nguonc and (
        (raw_m3u8 and 'streamc.xyz' in raw_m3u8.lower())
        or (raw_embed and 'streamc.xyz' in raw_embed.lower())
    ):
        return None

    existing_svs = [sv for sv in (ep.get('servers') or []) if isinstance(sv, dict)]
    sanitized_existing_svs = []
    found_embed_for_link = raw_embed if active_embed else ''

    for sv in existing_svs:
        sv_url = (sv.get('playback_url') or '').strip()
        if not sv_url:
            continue

        sv_node_id = str(sv.get('server_id') or sv.get('node_id') or sv.get('id') or '')
        matched_node = active_node_map.get(sv_node_id)
        if active_node_map and sv_node_id and not matched_node:
            continue

        sv_allows_streamc = _node_allows_streamc(matched_node) if matched_node else False
        if not sv_allows_streamc and 'streamc.xyz' in sv_url.lower():
            continue

        sv_type = sv.get('stream_type') or 'hls'
        if sv_type == 'hls':
            if sv_url.startswith('/api/v1/stream/m/'):
                sv_url = _rebind_v1_stream_url_for_ip(sv_url, client_ip)
            elif not (
                '/px/hls/m/' in sv_url
                or sv_url.startswith(('/api/clean-m3u8/', '/static/hls/', '/media/'))
            ):
                clean_sv_url = sanitize_direct_stream_url(sv_url, is_hls=True)
                if not clean_sv_url or (not sv_allows_streamc and 'streamc.xyz' in clean_sv_url.lower()):
                    continue
                sv_url = _wrap_hls_for_public(clean_sv_url, client_ip=client_ip)
        elif sv_type == 'resolve':
            pass
        else:
            if not active_embed and sv_type in ('embed', 'iframe'):
                continue
            clean_sv_url = sanitize_direct_stream_url(sv_url, is_hls=False)
            if not clean_sv_url or (not sv_allows_streamc and 'streamc.xyz' in clean_sv_url.lower()):
                continue
            sv_url = clean_sv_url
            if active_embed and not found_embed_for_link:
                found_embed_for_link = clean_sv_url

        sv_audio_raw = (
            sv.get('audio_type')
            or sv.get('audio_label')
            or ep.get('audio_type')
            or ep.get('audio_label')
            or ep.get('server_name')
            or ''
        )
        clean_audio_lbl, clean_audio_pri = normalize_audio_type(sv_audio_raw)

        # Preserve pure Admin ServerNode name/label/badge/type/priority (NEVER mix audio into server name!)
        node_name = (
            (matched_node.get('name') if matched_node else None)
            or sv.get('name')
            or sv.get('server_name')
            or sv.get('label')
            or 'Server 1'
        ).strip()
        if _SOURCE_DOMAIN_RE.search(node_name):
            node_name = matched_node.get('name') if matched_node else 'Server 1'

        clean_sv = dict(sv)
        clean_sv['id'] = sv_node_id or (str(matched_node['_id']) if matched_node else f"sv_{len(sanitized_existing_svs) + 1}")
        clean_sv['server_id'] = clean_sv['id']
        clean_sv['code'] = (matched_node.get('code') if matched_node else None) or sv.get('code') or ''
        clean_sv['name'] = node_name
        clean_sv['label'] = node_name
        clean_sv['server_name'] = node_name
        clean_sv['display_badge'] = (matched_node.get('display_badge') if matched_node else None) or sv.get('display_badge') or 'VIP'
        clean_sv['server_type'] = (matched_node.get('server_type') if matched_node else None) or sv.get('server_type') or 'direct_hls'
        matched_prio = matched_node.get('priority') if matched_node else None
        sv_prio = sv.get('priority')
        clean_sv['priority'] = matched_prio if matched_prio is not None else (sv_prio if sv_prio is not None else 1)
        clean_sv['playback_url'] = sv_url
        clean_sv['audio_type'] = clean_audio_lbl
        clean_sv['audio_label'] = clean_audio_lbl
        clean_sv['audio_priority'] = clean_audio_pri
        for sensitive_key in _SENSITIVE_SOURCE_FIELDS:
            if sensitive_key in ('m3u8_url', 'embed_url'):
                continue
            clean_sv.pop(sensitive_key, None)
        clean_sv['m3u8_url'] = sv_url if sv_type == 'hls' else ''
        clean_sv['embed_url'] = sv_url if sv_type in ('embed', 'mp4') else ''
        clean_sv.pop('url', None)
        sanitized_existing_svs.append(clean_sv)

    if sanitized_existing_svs:
        servers_for_ep = sanitized_existing_svs
    else:
        if not raw_m3u8 and not (raw_embed and active_embed):
            return None
        audio_label, audio_pri = normalize_audio_type(
            ep.get('audio_type') or ep.get('audio_label') or ep.get('server_name') or 'Vietsub'
        )
        built = build_episode_servers_payload(
            [raw_m3u8] if raw_m3u8 else [],
            [raw_embed] if (raw_embed and active_embed) else [],
            client_ip=client_ip,
            active_nodes=active_nodes,
        )
        if not built:
            return None
        annotated = _annotate_group_servers_with_audio(built, audio_label=audio_label, audio_priority=audio_pri)
        servers_for_ep = [{k: v for k, v in sv.items() if not k.startswith('_')} for sv in annotated]

    first_sv = servers_for_ep[0]
    first_playback = first_sv.get('playback_url') or ''
    first_type = first_sv.get('stream_type') or 'hls'
    first_audio = first_sv.get('audio_type') or first_sv.get('audio_label') or 'Vietsub'

    for sensitive_key in _SENSITIVE_SOURCE_FIELDS:
        ep.pop(sensitive_key, None)
    ep.pop('url', None)

    if active_embed and found_embed_for_link:
        ep['link_embed'] = found_embed_for_link

    if ep.get('subtitle_vtt_url') and _SOURCE_DOMAIN_RE.search(str(ep['subtitle_vtt_url'])):
        ep['subtitle_vtt_url'] = ''
    if isinstance(ep.get('subtitles'), list):
        ep['subtitles'] = [
            sub for sub in ep['subtitles']
            if isinstance(sub, dict) and not _SOURCE_DOMAIN_RE.search(str(sub.get('url', '')))
        ]

    ep['servers'] = servers_for_ep
    ep['server_name'] = first_audio
    ep['audio_type'] = first_audio
    ep['audio_label'] = first_audio
    ep['stream_type'] = first_type
    ep['hls_url'] = first_playback if first_type == 'hls' else ''
    ep['signed_hls_url'] = first_playback if first_type == 'hls' else ''
    ep['playback_url'] = first_playback
    ep['priority'] = first_sv.get('audio_priority', ep.get('priority', 1))
    ep['episode_number'] = ep.get('number') or ep.get('episode_number') or 1
    return ep


def _sanitize_public_movie_detail(res_data: dict, movie, client_ip: str = '') -> dict:
    """
    Strict 2-Tier Admin Server SSOT & Audio Separation sanitizer for Public Movie Detail API:
    - Tier 1 (`servers`): unique list of active Admin ServerNodes available on this movie, sorted by `(priority, name)`.
    - Tier 2 (`server_groups`): grouped strictly by normalized `audio_type` (`Vietsub` / `Thuyết Minh` / `Lồng Tiếng`).
    - When Admin has 0 active servers (`active_nodes == []`), returns `servers=[]`, `server_groups=[]`, `episodes=[]`.
    """
    from core.serializers import _audio_type_key
    from core.services.cdn_rewriter import normalize_audio_type

    proxy_enabled = _facade_attr('is_backend_stream_proxy_enabled', is_backend_stream_proxy_enabled)()
    active_nodes = _facade_attr('get_active_server_nodes_config', get_active_server_nodes_config)()
    sanitize_ep_fn = _facade_attr('_sanitize_episode_dict_public', _sanitize_episode_dict_public)

    if not active_nodes:
        res_data['episodes'] = []
        res_data['server_groups'] = []
        res_data['audio_tracks'] = []
        res_data['episodes_by_audio'] = {}
        res_data['servers'] = []
        res_data['stream_status'] = 'MISSING'
        for sensitive_key in _SENSITIVE_SOURCE_FIELDS:
            res_data.pop(sensitive_key, None)
        res_data.pop('url', None)
        res_data['hls_url'] = ''
        res_data['signed_hls_url'] = ''
        res_data['playback_url'] = ''
        res_data['source_provider'] = 'MeoPhim VIP CDN'
        return res_data

    server_summary: dict[str, dict] = {}

    def _collect_server_summary(ep_obj: dict) -> None:
        for sv in ep_obj.get('servers') or []:
            sv_id = str(sv.get('server_id') or sv.get('id') or '')
            if sv_id and sv_id not in server_summary:
                sv_prio = sv.get('priority')
                server_summary[sv_id] = {
                    'id': sv_id,
                    'server_id': sv_id,
                    'code': sv.get('code') or '',
                    'name': sv.get('name') or sv.get('label') or 'Server 1',
                    'label': sv.get('name') or sv.get('label') or 'Server 1',
                    'display_badge': sv.get('display_badge') or 'VIP',
                    'server_type': sv.get('server_type') or 'direct_hls',
                    'stream_type': sv.get('stream_type') or 'hls',
                    'priority': sv_prio if sv_prio is not None else 1,
                    'playback_url': sv.get('playback_url') or '',
                    'requires_resolve': bool(sv.get('requires_resolve', False)),
                    'resolve_url': sv.get('resolve_url') or '',
                }

    # 1. Sanitize flat backward-compatible `episodes` array (keyed consistently by season + number/slug)
    raw_episodes = list(res_data.get('episodes') or [])
    sanitized_episodes = []
    seen_ep_keys = set()

    for raw_ep in raw_episodes:
        if not isinstance(raw_ep, dict):
            continue
        ep_season = int(raw_ep.get('season') or 1)
        ep_num = int(raw_ep.get('number') or raw_ep.get('episode_number') or 0)
        ep_slug = str(raw_ep.get('slug') or f"tap-{ep_num or 1}").strip()
        ep_key = (ep_season, ep_num) if ep_num > 0 else (ep_season, ep_slug)
        if ep_key in seen_ep_keys:
            continue
        cleaned_ep = sanitize_ep_fn(
            raw_ep,
            proxy_enabled=proxy_enabled,
            client_ip=client_ip,
            active_nodes=active_nodes,
        )
        if not cleaned_ep:
            continue
        seen_ep_keys.add(ep_key)
        sanitized_episodes.append(cleaned_ep)
        _collect_server_summary(cleaned_ep)

    # 2. Preserve & sanitize `server_groups` strictly by normalized `audio_type`
    raw_groups = res_data.get('server_groups')
    sanitized_server_groups = []
    if isinstance(raw_groups, list) and raw_groups:
        merged_groups: dict[str, dict] = {}
        seen_group_ep_keys: dict[str, set] = {}
        for raw_grp in raw_groups:
            if not isinstance(raw_grp, dict):
                continue
            grp_raw_name = raw_grp.get('audio_type') or raw_grp.get('label') or raw_grp.get('server_name') or ''
            audio_label, audio_pri = normalize_audio_type(grp_raw_name)
            grp_seen = seen_group_ep_keys.setdefault(audio_label, set())
            grp_eps = []
            for raw_grp_ep in (raw_grp.get('episodes') or []):
                clean_grp_ep = sanitize_ep_fn(
                    raw_grp_ep,
                    proxy_enabled=proxy_enabled,
                    client_ip=client_ip,
                    active_nodes=active_nodes,
                )
                if not clean_grp_ep:
                    continue
                grp_ep_season = int(clean_grp_ep.get('season') or 1)
                grp_ep_num = int(clean_grp_ep.get('number') or clean_grp_ep.get('episode_number') or 0)
                grp_ep_slug = str(clean_grp_ep.get('slug') or f"tap-{grp_ep_num or 1}").strip()
                grp_ep_key = (grp_ep_season, grp_ep_num, audio_label) if grp_ep_num > 0 else (grp_ep_season, grp_ep_slug, audio_label)
                if grp_ep_key in grp_seen:
                    continue
                grp_seen.add(grp_ep_key)
                grp_eps.append(clean_grp_ep)
                _collect_server_summary(clean_grp_ep)
            if grp_eps:
                if audio_label not in merged_groups:
                    merged_groups[audio_label] = {
                        'key': _audio_type_key(audio_label),
                        'audio_type': audio_label,
                        'server_name': audio_label,
                        'label': audio_label,
                        'priority': audio_pri,
                        'episodes': [],
                    }
                merged_groups[audio_label]['episodes'].extend(grp_eps)
        for grp in merged_groups.values():
            grp['episode_count'] = len(grp['episodes'])
            sanitized_server_groups.append(grp)
        sanitized_server_groups.sort(key=lambda g: (g.get('priority') if g.get('priority') is not None else 99, g.get('audio_type', '')))
    elif sanitized_episodes:
        first_audio = sanitized_episodes[0].get('audio_type') or sanitized_episodes[0].get('audio_label') or 'Vietsub'
        lbl, pri = normalize_audio_type(first_audio)
        sanitized_server_groups.append({
            'key': _audio_type_key(lbl),
            'audio_type': lbl,
            'server_name': lbl,
            'label': lbl,
            'priority': pri,
            'episode_count': len(sanitized_episodes),
            'episodes': sanitized_episodes,
        })

    # Keep dynamic/external_api servers returned by MovieDetailSerializer even when episodes list is empty
    if not server_summary and isinstance(res_data.get('servers'), list):
        active_ids_set = {str(n.get('_id') or '') for n in active_nodes if n.get('_id')}
        for sv in res_data['servers']:
            if not isinstance(sv, dict):
                continue
            sv_id = str(sv.get('server_id') or sv.get('id') or '')
            if sv_id and sv_id in active_ids_set and sv_id not in server_summary:
                server_summary[sv_id] = sv

    res_data['episodes'] = sanitized_episodes
    res_data['server_groups'] = sanitized_server_groups
    res_data['audio_tracks'] = [g['audio_type'] for g in sanitized_server_groups]
    res_data['episodes_by_audio'] = {g['audio_type']: g['episodes'] for g in sanitized_server_groups}
    res_data['servers'] = sorted(
        server_summary.values(),
        key=lambda s: (s.get('priority') if s.get('priority') is not None else 99, s.get('name', '')),
    )

    # B-M1: Never leave stream_status='READY' if all episodes & servers were filtered out
    if not sanitized_episodes and not res_data['servers'] and res_data.get('stream_status') == 'READY':
        res_data['stream_status'] = 'TRAILER_ONLY' if (getattr(movie, 'trailer_url', '') or '').strip() else 'NO_SOURCE'

    # Xóa sạch trường nguồn trên object movie gốc
    for sensitive_key in _SENSITIVE_SOURCE_FIELDS:
        res_data.pop(sensitive_key, None)
    res_data.pop('url', None)

    # B-M12: Derive top_playback strictly from playable sanitized episodes/servers (never leak raw movie.hls_url)
    if sanitized_episodes and sanitized_episodes[0].get('playback_url'):
        top_playback = sanitized_episodes[0]['playback_url']
    elif res_data['servers'] and res_data['servers'][0].get('playback_url'):
        top_playback = res_data['servers'][0]['playback_url']
    else:
        top_playback = ''

    res_data['hls_url'] = top_playback
    res_data['signed_hls_url'] = top_playback
    res_data['playback_url'] = top_playback
    res_data['source_provider'] = 'MeoPhim VIP CDN'
    return res_data
