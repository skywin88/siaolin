import json

from django.core.cache import cache
from django.db.models import Q
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.cache_keys import get_movie_catalog_version
from core.models import Category, Collection, Movie, PromoBanner, SiteFooterConfig, SystemSetting
from core.serializers import (
    CollectionSerializer,
    MovieSerializer,
    PromoBannerSerializer,
    SiteFooterConfigSerializer,
    get_active_server_nodes_config,
)

from ._helpers import _facade_attr, _is_read_only_edge

DEFAULT_NAV_HEADER_CATEGORIES = [
    {"label": "Hành Động", "href": "/loc-phim?genre=Hành Động"},
    {"label": "Tình Cảm", "href": "/loc-phim?genre=Tình Cảm"},
    {"label": "Cổ Trang", "href": "/loc-phim?genre=Cổ Trang"},
    {"label": "Kinh Dị", "href": "/loc-phim?genre=Kinh Dị"},
    {"label": "Viễn Tưởng", "href": "/loc-phim?genre=Viễn Tưởng"},
    {"label": "Hàn Quốc", "href": "/loc-phim?country=Hàn Quốc"},
    {"label": "Trung Quốc", "href": "/loc-phim?country=Trung Quốc"},
    {"label": "Âu Mỹ", "href": "/loc-phim?country=Âu Mỹ"},
]

DEFAULT_EXPLORE_PILLS = [
    {"id": "discover", "label": "Đề Xuất", "query": "", "href": "/loc-phim"},
    {"id": "chieurap", "label": "Chiếu Rạp", "query": "chieurap=1", "href": "/loc-phim?chieurap=1"},
    {"id": "series", "label": "Phim Bộ", "query": "type=series", "href": "/loc-phim?type=series"},
    {"id": "single", "label": "Phim Lẻ", "query": "type=single", "href": "/loc-phim?type=single"},
    {"id": "hanh-dong", "label": "Hành Động", "query": "genre=Hành Động", "href": "/loc-phim?genre=Hành Động"},
    {"id": "vien-tuong", "label": "Viễn Tưởng", "query": "genre=Viễn Tưởng", "href": "/loc-phim?genre=Viễn Tưởng"},
    {"id": "han-quoc", "label": "Hàn Quốc", "query": "country=Hàn Quốc", "href": "/loc-phim?country=Hàn Quốc"},
    {"id": "trung-quoc", "label": "Trung Quốc", "query": "country=Trung Quốc", "href": "/loc-phim?country=Trung Quốc"},
    {"id": "au-my", "label": "Âu Mỹ", "query": "country=Âu Mỹ", "href": "/loc-phim?country=Âu Mỹ"},
    {"id": "hoat-hinh", "label": "Anime", "query": "genre=Hoạt Hình", "href": "/loc-phim?genre=Hoạt Hình"},
    {"id": "kinh-di", "label": "Kinh Dị", "query": "genre=Kinh Dị", "href": "/loc-phim?genre=Kinh Dị"},
]

DEFAULT_TOPIC_CARDS = [
    {"title": "Bom Tấn Hành Động", "subtitle": "Kịch tính nghẹt thở", "href": "/loc-phim?genre=Hành Động", "gradient": "from-amber-600/80 to-red-900/90"},
    {"title": "Phim Hàn Tuyển Chọn", "subtitle": "Lãng mạn & drama đỉnh cao", "href": "/loc-phim?country=Hàn Quốc", "gradient": "from-rose-600/80 to-purple-900/90"},
    {"title": "Hoa Ngữ Cổ Trang", "subtitle": "Tiên hiệp & kiếm hiệp", "href": "/loc-phim?country=Trung Quốc", "gradient": "from-emerald-600/80 to-teal-950/90"},
    {"title": "Hollywood & Âu Mỹ", "subtitle": "Kỹ xảo điện ảnh IMAX", "href": "/loc-phim?country=Âu Mỹ", "gradient": "from-blue-600/80 to-indigo-950/90"},
    {"title": "Thế Giới Anime", "subtitle": "Hoạt hình Nhật Bản đặc sắc", "href": "/loc-phim?genre=Hoạt Hình", "gradient": "from-violet-600/80 to-fuchsia-950/90"},
    {"title": "Kinh Dị & Bí Ẩn", "subtitle": "Ám ảnh từng khung hình", "href": "/loc-phim?genre=Kinh Dị", "gradient": "from-slate-700/80 to-zinc-950/90"},
]


@api_view(['GET'])
@permission_classes([AllowAny])
def getPublicCollections(request):
    """Lấy danh sách các tuyển tập chủ đề (cache 600s)."""
    featured = request.GET.get('featured')
    cache_obj = _facade_attr('cache', cache)
    cache_key = f"public_collections_feat_{featured}"
    cached_data = cache_obj.get(cache_key)
    if cached_data is not None:
        return Response(cached_data)

    qs = Collection.objects.filter(is_active=True).prefetch_related('movies')
    if featured == '1':
        qs = qs.filter(is_featured=True)
    serializer = CollectionSerializer(qs, many=True)
    data = serializer.data
    cache_obj.set(cache_key, data, timeout=600)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def getPublicCollectionDetail(request, slug):
    """Chi tiết 1 tuyển tập theo slug (cache 600s)."""
    clean_slug = str(slug).strip()
    cache_obj = _facade_attr('cache', cache)
    cache_key = f"public_collection_detail_{clean_slug}"
    cached_data = cache_obj.get(cache_key)
    if cached_data is not None:
        return Response(cached_data)

    try:
        coll = Collection.objects.prefetch_related(
            'movies__actors', 'movies__directors', 'movies__categories'
        ).get(slug=clean_slug, is_active=True)
    except Collection.DoesNotExist:
        return Response({'detail': 'Tuyển tập không tồn tại'}, status=status.HTTP_404_NOT_FOUND)

    from core.services.cdn_rewriter import rewrite_image_to_cdn

    movies = coll.movies.filter(is_published=True)
    serializer = MovieSerializer(movies, many=True)
    data = {
        '_id': str(coll._id),
        'name': coll.name,
        'slug': coll.slug,
        'description': coll.description or '',
        'cover_url': rewrite_image_to_cdn(coll.cover_url or ''),
        'movies': serializer.data,
    }
    cache_obj.set(cache_key, data, timeout=600)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def getSitemapData(request):
    """
    Dữ liệu phục vụ sitemap.xml động đa tầng (Sitemap Index + Sub-sitemaps):
    - Hỗ trợ phân trang theo chunk 5.000 phim để Google Bot quét mượt mà không bị timeout hay quá 50MB.
    - Trả về metadata tổng số phim, số trang sitemap con và danh sách slug/ngày cập nhật.
    - Cache RAM/Redis 3600s để phản hồi tức thì (<5ms).
    """
    raw_page = request.query_params.get('page')
    try:
        page_size = int(request.query_params.get('page_size', 5000))
    except (ValueError, TypeError):
        page_size = 5000
    page_size = max(500, min(page_size, 10000))

    cache_obj = _facade_attr('cache', cache)
    total_movies = cache_obj.get('sitemap_total_movies_count')
    if total_movies is None:
        total_movies = Movie.objects.filter(is_published=True).count()
        cache_obj.set('sitemap_total_movies_count', total_movies, timeout=3600)

    total_pages = max(1, (total_movies + page_size - 1) // page_size)

    current_site_url = request.build_absolute_uri('/')[:-1] if request else ''
    if not raw_page:
        return Response({
            'site_url': current_site_url or 'http://localhost:3000',
            'total_movies': total_movies,
            'total_pages': total_pages,
            'page_size': page_size,
        })

    try:
        page_num = max(1, min(int(raw_page), total_pages))
    except ValueError:
        page_num = 1

    catalog_ver = _facade_attr('get_movie_catalog_version', get_movie_catalog_version)()
    cache_key = f"sitemap_chunk_v{catalog_ver}_p{page_num}_s{page_size}"
    cached_data = cache_obj.get(cache_key)
    if cached_data is not None:
        return Response(cached_data)

    offset = (page_num - 1) * page_size
    movies_chunk = list(
        Movie.objects.filter(is_published=True).order_by('-updatedAt')
        .values('_id', 'slug', 'updatedAt')[offset : offset + page_size]
    )

    data = {
        'site_url': current_site_url or 'http://localhost:3000',
        'page': page_num,
        'pages': total_pages,
        'page_size': page_size,
        'count': len(movies_chunk),
        'movies': movies_chunk,
    }
    cache_obj.set(cache_key, data, timeout=3600)
    return Response(data)


def _parse_or_seed_json_setting(settings_dict: dict, key: str, default_val: list, description: str = '') -> list:
    raw_val = settings_dict.get(key)
    if raw_val:
        try:
            parsed = json.loads(raw_val)
            if isinstance(parsed, list) and parsed:
                return parsed
        except Exception:
            pass
    if not _is_read_only_edge():
        try:
            SystemSetting.objects.get_or_create(
                key=key,
                defaults={
                    'value': json.dumps(default_val, ensure_ascii=False),
                    'description': description or f'Dynamic UI config for {key}',
                },
            )
        except Exception:
            pass
    return list(default_val)


def get_or_seed_dynamic_site_ui_config(settings_dict: dict = None) -> dict:
    """
    Trả về cấu hình giao diện động từ CSDL (SystemSetting, ServerNode, PromoBanner),
    tự động seed giá trị mặc định vào DB 1 lần nếu chưa có:
    - header_categories
    - explore_pills
    - topic_cards
    - trending_keywords
    - streaming_servers
    - promo_banner
    """
    if settings_dict is None:
        try:
            settings_dict = {s.key: s.value for s in SystemSetting.objects.all()}
        except Exception:
            settings_dict = {}

    header_categories = _parse_or_seed_json_setting(
        settings_dict,
        'header_categories',
        DEFAULT_NAV_HEADER_CATEGORIES,
        'Danh mục điều hướng nhanh trên Header (Tier-2 Nav)',
    )
    explore_pills = _parse_or_seed_json_setting(
        settings_dict,
        'explore_pills',
        DEFAULT_EXPLORE_PILLS,
        'Các nút lọc khám phá nhanh trên Trang chủ (Explore Filter Pills)',
    )
    topic_cards = _parse_or_seed_json_setting(
        settings_dict,
        'topic_cards',
        DEFAULT_TOPIC_CARDS,
        'Danh sách thẻ chủ đề khám phá trên Trang chủ (Topic Cards)',
    )

    trending_keywords = []
    raw_tk = (settings_dict.get('trending_keywords') or '').strip()
    if raw_tk:
        if raw_tk.startswith('['):
            try:
                parsed_tk = json.loads(raw_tk)
                if isinstance(parsed_tk, list):
                    trending_keywords = [str(k).strip() for k in parsed_tk if str(k).strip()]
            except Exception:
                pass
        if not trending_keywords:
            trending_keywords = [k.strip() for k in raw_tk.replace('\n', ',').split(',') if k.strip()]

    if not trending_keywords:
        try:
            top_movie_names = list(
                Movie.objects.filter(is_published=True)
                .exclude(Q(name__isnull=True) | Q(name=''))
                .order_by('-views', '-createdAt')
                .values_list('name', flat=True)[:8]
            )
            trending_keywords.extend(n.strip() for n in top_movie_names if n and n.strip())
            if len(trending_keywords) < 4:
                cat_names = list(
                    Category.objects.filter(is_active=True)
                    .values_list('name', flat=True)[:6]
                )
                for cn in cat_names:
                    if cn and cn.strip() and cn.strip() not in trending_keywords:
                        trending_keywords.append(cn.strip())
        except Exception:
            trending_keywords = []

    streaming_servers = _facade_attr('get_active_server_nodes_config', get_active_server_nodes_config)()

    promo_banner_data = None
    try:
        if _is_read_only_edge():
            promo_obj = PromoBanner.objects.filter(placement_key='home_vip_promo', is_active=True).first()
        else:
            promo_obj = PromoBanner.get_or_seed_home_vip_promo()
        if promo_obj and promo_obj.is_active:
            promo_banner_data = PromoBannerSerializer(promo_obj).data
    except Exception:
        promo_banner_data = None

    return {
        'header_categories': header_categories,
        'explore_pills': explore_pills,
        'topic_cards': topic_cards,
        'trending_keywords': trending_keywords,
        'streaming_servers': streaming_servers,
        'promo_banner': promo_banner_data,
    }


@api_view(['GET'])
@permission_classes([AllowAny])
def getPublicSiteConfig(request):
    """
    Cung cấp cấu hình công khai của website cho Frontend Client:
    Tên thương hiệu, khẩu hiệu, logo, theme màu sắc, giao diện, thông báo đầu trang,
    thông tin liên hệ chân trang, và các cấu hình động (header_categories, explore_pills,
    topic_cards, trending_keywords, streaming_servers, promo_banner).
    Cache RAM 300s, tự động clear khi admin lưu cấu hình qua saveSystemSettings.
    """
    cache_obj = _facade_attr('cache', cache)
    cache_key = "public_site_config_v1"
    cached = cache_obj.get(cache_key)
    if cached is not None:
        return Response(cached)

    try:
        settings_dict = {s.key: s.value for s in SystemSetting.objects.all()}
    except Exception:
        settings_dict = {}

    site_name = settings_dict.get('site_name', 'MeoPhim')
    site_title = settings_dict.get('site_title', 'MeoPhim - Thế Giới Phim Điện Ảnh Chuẩn HD')
    site_slogan = settings_dict.get(
        'site_slogan',
        settings_dict.get('site_description', 'Xem Phim HD Vietsub Miễn Phí Tốc Độ Cao'),
    )
    req_site_url = request.build_absolute_uri('/')[:-1] if request else ''
    site_url = settings_dict.get('site_url') or req_site_url or 'http://localhost:3000'
    site_logo = settings_dict.get('site_logo', '/images/logo.png')
    site_favicon = settings_dict.get('site_favicon', '/favicon.ico')
    theme_preset = settings_dict.get('theme_preset', 'gold')
    theme_primary_color = settings_dict.get('theme_primary_color', '#f59e0b')
    raw_bg = settings_dict.get('theme_bg_style', '#101626')
    theme_bg_style = '#101626' if raw_bg in ('', '#08090E', '#08090e') else raw_bg
    theme_ambient_glow = settings_dict.get('theme_ambient_glow', 'true') != 'false'
    theme_surface_brightness = settings_dict.get('theme_surface_brightness', 'comfortable')
    theme_card_glow = settings_dict.get('theme_card_glow', 'true') != 'false'
    theme_hero_spotlight = settings_dict.get('theme_hero_spotlight', 'true') != 'false'
    header_announcement_enabled = str(settings_dict.get('header_announcement_enabled', 'false')).strip().lower() in ('true', '1', 'yes')
    header_announcement_text = settings_dict.get('header_announcement_text', '')
    header_announcement_link = settings_dict.get('header_announcement_link', '')

    try:
        if _is_read_only_edge():
            footer_cfg = SiteFooterConfig.objects.filter(id=1).first() or SiteFooterConfig(id=1)
        else:
            footer_cfg = SiteFooterConfig.get_config()
    except Exception:
        footer_cfg = SiteFooterConfig(id=1)
    footer_data = SiteFooterConfigSerializer(footer_cfg).data

    footer_contact_email = footer_cfg.contact_email or settings_dict.get('footer_contact_email', '')
    footer_contact_telegram = footer_cfg.contact_telegram or settings_dict.get('footer_contact_telegram', '')
    footer_contact_hotline = footer_cfg.contact_hotline or settings_dict.get('footer_contact_hotline', '')
    footer_contact_zalo = footer_cfg.contact_zalo or settings_dict.get('footer_contact_zalo', '')
    footer_contact_facebook = footer_cfg.contact_facebook or settings_dict.get('footer_contact_facebook', '')
    footer_contact_address = settings_dict.get('footer_contact_address', 'Hệ Thống Điện Ảnh Kỹ Thuật Số Trực Tuyến')
    footer_copyright_text = footer_cfg.copyright_text or settings_dict.get(
        'footer_copyright_text', f'© 2026 {site_name}. All rights reserved.'
    )
    footer_dmca_text = footer_cfg.dmca_text or settings_dict.get(
        'footer_dmca_text', 'Miễn trừ trách nhiệm nội dung từ bên thứ ba (DMCA Compliance).'
    )
    custom_css = settings_dict.get('custom_css', '')

    watch_vpn_notice = settings_dict.get(
        'watch_vpn_notice',
        'Lưu ý: Không bật VPN hoặc DNS khi xem phim để tránh bị giảm tốc độ và gián đoạn đường truyền.',
    )
    watch_server_notice = settings_dict.get(
        'watch_server_notice',
        'Nếu xem bị giật hoặc đứng hình, hãy bấm đổi sang Server khác bên dưới.',
    )
    watch_custom_banner = settings_dict.get('watch_custom_banner', '')
    ads_master_enabled = settings_dict.get('ads_master_enabled', 'true').lower() != 'false'
    ads_hide_for_vip = settings_dict.get('ads_hide_for_vip', 'true').lower() != 'false'
    popunder_enabled = settings_dict.get('popunder_enabled', 'true').lower() != 'false'
    try:
        popunder_frequency_per_day = max(1, int(str(settings_dict.get('popunder_frequency_per_day', '2')).strip() or 2))
    except (ValueError, TypeError):
        popunder_frequency_per_day = 2
    try:
        popunder_delay_sec = max(0, int(str(settings_dict.get('popunder_delay_sec', '10')).strip() or 10))
    except (ValueError, TypeError):
        popunder_delay_sec = 10
    raw_pbc = settings_dict.get('popunder_button_configs', '')
    popunder_button_configs = {}
    if isinstance(raw_pbc, dict):
        popunder_button_configs = raw_pbc
    elif isinstance(raw_pbc, str) and raw_pbc.strip():
        try:
            parsed_pbc = json.loads(raw_pbc.strip())
            if isinstance(parsed_pbc, dict):
                popunder_button_configs = parsed_pbc
        except (ValueError, TypeError):
            popunder_button_configs = {}

    from core.views.site_config_views import PUBLIC_SYSTEM_SETTING_KEYS
    _compat_public_keys = frozenset({
        'footer_contact_email', 'footer_contact_telegram', 'footer_contact_hotline',
        'footer_contact_zalo', 'footer_contact_facebook', 'footer_contact_address',
        'footer_copyright_text', 'footer_dmca_text', 'custom_css',
    })
    allowed_keys = PUBLIC_SYSTEM_SETTING_KEYS | _compat_public_keys
    from core.services.cdn_rewriter import (
        get_cdn_base_url,
        get_cdn_hls_segment_mode,
        get_public_allowed_image_domains_csv,
        is_cdn_hls_proxy_enabled,
        is_cdn_image_proxy_enabled,
        is_emergency_mode_enabled,
    )
    cdn_base_url = get_cdn_base_url()
    cdn_proxy_images = is_cdn_image_proxy_enabled()
    cdn_proxy_hls = is_cdn_hls_proxy_enabled()
    cdn_hls_segment_mode = get_cdn_hls_segment_mode()
    cdn_allowed_image_domains = get_public_allowed_image_domains_csv()
    emergency_mode = is_emergency_mode_enabled()

    dynamic_ui = get_or_seed_dynamic_site_ui_config(settings_dict)

    data = {
        'site_name': site_name,
        'site_title': site_title,
        'site_slogan': site_slogan,
        'site_url': site_url,
        'site_logo': site_logo,
        'site_favicon': site_favicon,
        'theme_preset': theme_preset,
        'theme_primary_color': theme_primary_color,
        'theme_bg_style': theme_bg_style,
        'theme_ambient_glow': theme_ambient_glow,
        'theme_surface_brightness': theme_surface_brightness,
        'theme_card_glow': theme_card_glow,
        'theme_hero_spotlight': theme_hero_spotlight,
        'header_announcement_enabled': header_announcement_enabled,
        'header_announcement_text': header_announcement_text,
        'header_announcement_link': header_announcement_link,
        'footer_contact_email': footer_contact_email,
        'footer_contact_telegram': footer_contact_telegram,
        'footer_contact_hotline': footer_contact_hotline,
        'footer_contact_zalo': footer_contact_zalo,
        'footer_contact_facebook': footer_contact_facebook,
        'footer_contact_address': footer_contact_address,
        'footer_copyright_text': footer_copyright_text,
        'footer_dmca_text': footer_dmca_text,
        'footer': footer_data,
        'custom_css': custom_css,
        'watch_vpn_notice': watch_vpn_notice,
        'watch_server_notice': watch_server_notice,
        'watch_custom_banner': watch_custom_banner,
        'ads_master_enabled': ads_master_enabled,
        'ads_hide_for_vip': ads_hide_for_vip,
        'popunder_enabled': popunder_enabled,
        'popunder_frequency_per_day': popunder_frequency_per_day,
        'popunder_delay_sec': popunder_delay_sec,
        'popunder_button_configs': popunder_button_configs,
        'cdn_base_url': cdn_base_url,
        'cdn_proxy_images': cdn_proxy_images,
        'cdn_proxy_hls': cdn_proxy_hls,
        'cdn_hls_segment_mode': cdn_hls_segment_mode,
        'cdn_allowed_image_domains': cdn_allowed_image_domains,
        'emergency_mode': emergency_mode,
        'allowed_keys': sorted(allowed_keys),
        **dynamic_ui,
    }

    cache_obj.set(cache_key, data, timeout=300)
    return Response(data)
