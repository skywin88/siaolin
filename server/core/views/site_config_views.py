import json
import logging
import time

from django.core.cache import cache
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.cache_keys import invalidate_site_settings_caches
from core.permissions import IsAdminOrSuperAdmin, authenticate_request_user, resolve_user_role, ADMIN_AND_ABOVE_ROLES
from core.models import (
    Advertisement,
    CommunitySectionConfig,
    HeroBannerItem,
    HeroBannerSettings,
    Movie,
    SiteAppearanceConfig,
    SiteFooterConfig,
    SpotlightConfig,
    SystemSetting,
)
from core.serializers import (
    CommunitySectionConfigSerializer,
    SiteAppearanceConfigSerializer,
    SiteFooterConfigSerializer,
    SpotlightConfigSerializer,
)

logger = logging.getLogger('core.site_config')

CACHE_KEY_SITE_FOOTER_CONFIG = 'site_footer_config'
CACHE_KEY_PUBLIC_SITE_CONFIG = 'public_site_config_v1'
CACHE_KEY_APPEARANCE_CONFIG = 'site_appearance_full_config_v1'
CACHE_KEY_SITE_BOOTSTRAP = 'site_bootstrap_ssot_v1'
CACHE_KEY_SITE_CONFIG_VERSION = 'site_config_version_v1'
CACHE_KEY_HERO_BANNERS_PUBLIC = 'public_hero_banners_v1'
SYSTEM_SETTING_VERSION_KEY = 'site_config_version'

PUBLIC_SYSTEM_SETTING_KEYS = frozenset({
    'site_name',
    'site_title',
    'site_slogan',
    'site_description',
    'site_url',
    'site_logo',
    'site_favicon',
    'theme_preset',
    'theme_primary_color',
    'theme_bg_style',
    'theme_ambient_glow',
    'theme_surface_brightness',
    'theme_card_glow',
    'theme_hero_spotlight',
    'header_announcement_enabled',
    'header_announcement_text',
    'header_announcement_link',
    'watch_vpn_notice',
    'watch_server_notice',
    'watch_custom_banner',
    'ads_master_enabled',
    'ads_hide_for_vip',
    'popunder_enabled',
    'popunder_frequency_per_day',
    'popunder_delay_sec',
    'popunder_button_configs',
    'cdn_base_url',
    'cdn_proxy_images',
    'cdn_proxy_hls',
    'cdn_hls_segment_mode',
    'cdn_allowed_image_domains',
    'emergency_mode',
})


def _parse_bool_setting(raw_val, default: bool = False) -> bool:
    if raw_val is None:
        return default
    if isinstance(raw_val, bool):
        return raw_val
    return str(raw_val).strip().lower() in ('true', '1', 'yes', 'on')


def _parse_int_setting(raw_val, default: int, minimum: int = 0) -> int:
    try:
        val = int(str(raw_val).strip())
        return max(minimum, val)
    except (ValueError, TypeError, AttributeError):
        return default


def _parse_json_dict_setting(raw_val, default: dict | None = None) -> dict:
    fallback = dict(default) if isinstance(default, dict) else {}
    if raw_val is None:
        return fallback
    if isinstance(raw_val, dict):
        return raw_val
    if isinstance(raw_val, str):
        cleaned = raw_val.strip()
        if not cleaned:
            return fallback
        try:
            parsed = json.loads(cleaned)
            return parsed if isinstance(parsed, dict) else fallback
        except (ValueError, TypeError):
            return fallback
    return fallback


def _get_or_bump_site_version(bump: bool = False) -> int:
    """
    Lấy hoặc tăng đơn điệu phiên bản cấu hình toàn trang (config_version).
    Dùng làm SSOT cache-busting cho Frontend & Edge cache.
    """
    now_ms = int(time.time() * 1000)
    if bump:
        current = cache.get(CACHE_KEY_SITE_CONFIG_VERSION)
        if current is None:
            try:
                row = SystemSetting.objects.filter(key=SYSTEM_SETTING_VERSION_KEY).first()
                current = int(row.value) if row and row.value else 0
            except Exception:
                current = 0
        else:
            try:
                current = int(current)
            except (ValueError, TypeError):
                current = 0

        new_version = max(now_ms, current + 1)
        try:
            SystemSetting.objects.update_or_create(
                key=SYSTEM_SETTING_VERSION_KEY,
                defaults={
                    'value': str(new_version),
                    'description': 'SSOT Bootstrap Config Version Timestamp',
                },
            )
        except Exception as exc:
            logger.warning("Failed to persist site_config_version: %s", exc)
        cache.set(CACHE_KEY_SITE_CONFIG_VERSION, new_version, timeout=86400 * 30)
        return new_version

    cached_ver = cache.get(CACHE_KEY_SITE_CONFIG_VERSION)
    if cached_ver is not None:
        try:
            return int(cached_ver)
        except (ValueError, TypeError):
            pass

    try:
        row = SystemSetting.objects.filter(key=SYSTEM_SETTING_VERSION_KEY).first()
        if row and row.value:
            ver = int(row.value)
            cache.set(CACHE_KEY_SITE_CONFIG_VERSION, ver, timeout=86400 * 30)
            return ver
    except Exception:
        pass

    ver = now_ms
    try:
        SystemSetting.objects.update_or_create(
            key=SYSTEM_SETTING_VERSION_KEY,
            defaults={
                'value': str(ver),
                'description': 'SSOT Bootstrap Config Version Timestamp',
            },
        )
    except Exception:
        pass
    cache.set(CACHE_KEY_SITE_CONFIG_VERSION, ver, timeout=86400 * 30)
    return ver


def bump_site_config_version() -> int:
    """
    Xóa ngay lập tức các cache cấu hình toàn site thông qua core.cache_keys SSOT
    và tăng config_version để mọi client nhận thay đổi theo thời gian thực.
    """
    invalidate_site_settings_caches()
    return _get_or_bump_site_version(bump=True)


def invalidate_footer_and_site_caches() -> None:
    """Xóa bộ nhớ đệm cấu hình footer và site config toàn hệ thống, đồng thời bump version."""
    bump_site_config_version()


def _serialize_bootstrap_movie(movie: Movie | None) -> dict | None:
    if not movie:
        return None
    from core.services.cdn_rewriter import rewrite_image_to_cdn
    year_val = getattr(movie, 'release_year', None) or getattr(movie, 'year', None)
    quality_val = getattr(movie, 'quality', None) or getattr(movie, 'quality_status', '') or ''
    rating_val = getattr(movie, 'rating', None)
    if rating_val is None:
        rating_val = getattr(movie, 'tmdb_rating', None)
    return {
        'id': str(movie._id),
        '_id': str(movie._id),
        'name': movie.name or '',
        'origin_name': movie.origin_name or '',
        'slug': movie.slug or '',
        'poster_url': rewrite_image_to_cdn(movie.poster_url or ''),
        'thumb_url': rewrite_image_to_cdn(movie.thumb_url or ''),
        'backdrop_url': rewrite_image_to_cdn(movie.backdrop_url or ''),
        'quality': quality_val,
        'quality_status': movie.quality_status or '',
        'year': year_val,
        'release_year': movie.release_year,
        'rating': rating_val,
        'tmdb_rating': movie.tmdb_rating,
        'description': movie.description or '',
        'genres': movie.genres or '',
        'country': movie.country or '',
        'type': movie.type or '',
    }


def _extract_aspect_ratio(crop_transform) -> str:
    if isinstance(crop_transform, dict):
        ar = crop_transform.get('aspect_ratio') or crop_transform.get('aspectRatio')
        if ar in ('16:9', '21:9', '2:3'):
            return ar
    return '16:9'


def _build_bootstrap_payload() -> dict:
    try:
        settings_dict = {s.key: s.value for s in SystemSetting.objects.all()}
    except Exception:
        settings_dict = {}

    # 1. Brand
    brand = {
        'site_name': settings_dict.get('site_name', 'MeoPhim'),
        'site_title': settings_dict.get('site_title', 'MeoPhim - Thế Giới Phim Điện Ảnh Chuẩn HD'),
        'site_slogan': settings_dict.get('site_slogan') or settings_dict.get(
            'site_description', 'Xem Phim HD Vietsub Miễn Phí Tốc Độ Cao'
        ),
        'site_logo': settings_dict.get('site_logo', '/images/logo.png'),
        'site_favicon': settings_dict.get('site_favicon', '/favicon.ico'),
        'header_announcement_enabled': _parse_bool_setting(
            settings_dict.get('header_announcement_enabled'), default=False
        ),
        'header_announcement_text': settings_dict.get('header_announcement_text', ''),
        'header_announcement_link': settings_dict.get('header_announcement_link', ''),
    }

    # 2. Theme (SiteAppearanceConfig)
    appearance_cfg = SiteAppearanceConfig.get_solo()
    appearance_data = SiteAppearanceConfigSerializer(appearance_cfg).data
    css_variables = {
        '--bg-base': appearance_cfg.bg_base,
        '--bg-surface': appearance_cfg.bg_surface,
        '--bg-elevated': appearance_cfg.bg_elevated,
        '--border-subtle': appearance_cfg.border_subtle,
        '--accent': appearance_cfg.accent,
        '--login-overlay-darkness': str(appearance_cfg.login_overlay_darkness),
    }
    theme = {
        'theme_preset': appearance_data.get('theme_preset', appearance_cfg.theme_preset),
        'bg_base': appearance_data.get('bg_base', appearance_cfg.bg_base),
        'bg_surface': appearance_data.get('bg_surface', appearance_cfg.bg_surface),
        'bg_elevated': appearance_data.get('bg_elevated', appearance_cfg.bg_elevated),
        'border_subtle': appearance_data.get('border_subtle', appearance_cfg.border_subtle),
        'accent': appearance_data.get('accent', appearance_cfg.accent),
        'login_mode': appearance_data.get('login_mode', appearance_cfg.login_mode),
        'login_backdrop_url': appearance_data.get('login_backdrop_url', appearance_cfg.login_backdrop_url),
        'login_overlay_darkness': appearance_data.get(
            'login_overlay_darkness', appearance_cfg.login_overlay_darkness
        ),
        'css_variables': css_variables,
    }

    # 3. Hero Settings + Active Items
    hero_settings_obj = HeroBannerSettings.get_settings()
    hero_settings = {
        'auto_swap_slides': hero_settings_obj.auto_swap_slides,
        'swap_interval_sec': hero_settings_obj.swap_interval_sec,
        'auto_fill_enabled': hero_settings_obj.auto_fill_enabled,
        'max_hero_slides': hero_settings_obj.max_hero_slides,
        'auto_scan_enabled': hero_settings_obj.auto_scan_enabled,
    }

    active_banners = (
        HeroBannerItem.objects.filter(is_active=True)
        .select_related('movie')
        .order_by('order', '-created_at')
    )

    hero_items = []
    existing_movie_ids = set()
    from core.serializers import HeroBannerItemSerializer
    from core.models import normalize_vietnamese_nfc
    from core.services.cdn_rewriter import rewrite_image_to_cdn
    for banner in active_banners:
        if banner.movie_id:
            existing_movie_ids.add(banner.movie_id)
        crop_transform = banner.crop_transform if isinstance(banner.crop_transform, dict) else {}
        serialized_banner = HeroBannerItemSerializer(banner).data
        resolved_img = serialized_banner.get('hero_backdrop_url') or serialized_banner.get('resolved_image_url') or ''
        resolved_vid = serialized_banner.get('hero_video_url') or serialized_banner.get('resolved_video_url') or ''
        focal_x = int(getattr(banner, 'hero_focal_x', 50) if getattr(banner, 'hero_focal_x', None) is not None else 50)
        focal_y = int(getattr(banner, 'hero_focal_y', 20) if getattr(banner, 'hero_focal_y', None) is not None else 20)
        hero_items.append({
            'id': str(banner._id),
            '_id': str(banner._id),
            'movie_id': str(banner.movie_id) if banner.movie_id else None,
            'title': serialized_banner.get('resolved_title') or '',
            'subtitle': banner.subtitle or '',
            'description': serialized_banner.get('resolved_description') or '',
            'badge_text': serialized_banner.get('resolved_badge') or '',
            'cta_link': serialized_banner.get('resolved_cta_link') or '',
            'image_url': resolved_img,
            'hero_backdrop_url': resolved_img,
            'hero_video_url': resolved_vid,
            'hero_focal_x': focal_x,
            'hero_focal_y': focal_y,
            'custom_backdrop': resolved_img,
            'custom_image_url': serialized_banner.get('custom_image_url') or '',
            'video_url': resolved_vid,
            'preview_video_url': resolved_vid,
            'hero_video_desktop_url': serialized_banner.get('hero_video_desktop_url') or '',
            'hero_video_mobile_url': serialized_banner.get('hero_video_mobile_url') or '',
            'hero_video_source_url': serialized_banner.get('hero_video_source_url') or '',
            'hero_video_status': serialized_banner.get('hero_video_status') or 'NONE',
            'resolved_image_url': resolved_img,
            'resolved_title': serialized_banner.get('resolved_title') or '',
            'resolved_description': serialized_banner.get('resolved_description') or '',
            'resolved_badge': serialized_banner.get('resolved_badge') or '',
            'resolved_cta_link': serialized_banner.get('resolved_cta_link') or '',
            'resolved_video_url': resolved_vid,
            'preview_start_sec': banner.preview_start_sec,
            'preview_duration_sec': banner.preview_duration_sec,
            'image_focal_x': banner.image_focal_x,
            'image_focal_y': banner.image_focal_y,
            'image_scale': banner.image_scale,
            'title_logo_url': rewrite_image_to_cdn(
                banner.title_logo_url
                or (getattr(banner.movie, 'title_logo_url', '') if banner.movie else '')
                or ''
            ),
            'title_logo_x': float(getattr(banner, 'title_logo_x', 0.0) or 0.0),
            'title_logo_y': float(getattr(banner, 'title_logo_y', 0.0) or 0.0),
            'title_logo_scale': float(
                getattr(banner, 'title_logo_scale', 1.0)
                if getattr(banner, 'title_logo_scale', None) is not None
                else 1.0
            ),
            'aspect_ratio': _extract_aspect_ratio(crop_transform),
            'crop_transform': crop_transform,
            'order': banner.order,
            'is_pinned': banner.is_pinned,
            'is_auto_filled': False,
            'movie': _serialize_bootstrap_movie(banner.movie),
        })

    if hero_settings_obj.auto_fill_enabled and len(hero_items) < hero_settings_obj.max_hero_slides:
        missing_count = hero_settings_obj.max_hero_slides - len(hero_items)
        auto_movies = (
            Movie.objects.filter(is_published=True, is_hero_eligible=True, hero_excluded=False)
            .exclude(_id__in=existing_movie_ids)
            .order_by('-backdrop_sharpness', '-createdAt')[:missing_count]
        )
        next_order = len(hero_items) + 1
        for movie in auto_movies:
            from core.services.cdn_rewriter import rewrite_hero_video_to_cdn, rewrite_image_to_cdn
            auto_img = rewrite_image_to_cdn(
                getattr(movie, 'hero_backdrop_url', '') or movie.backdrop_url or movie.poster_url or ''
            )
            auto_title = normalize_vietnamese_nfc(movie.name or '')
            auto_desc = normalize_vietnamese_nfc(movie.description or '')
            auto_badge = normalize_vietnamese_nfc('HD CHỌN LỌC')
            auto_cta = f"/movie/{movie.slug or movie._id}"
            # Never expose YouTube trailer_url as Hero slide video_url/preview_video_url
            auto_vid = rewrite_hero_video_to_cdn(
                getattr(movie, 'hero_video_desktop_url', '')
                or getattr(movie, 'preview_video_url', '')
                or getattr(movie, 'hero_video_source_url', '')
                or ''
            )
            auto_focal_x = int(getattr(movie, 'hero_focal_x', 50) if getattr(movie, 'hero_focal_x', None) is not None else 50)
            auto_focal_y = int(getattr(movie, 'hero_focal_y', 20) if getattr(movie, 'hero_focal_y', None) is not None else 20)
            hero_items.append({
                'id': f"auto-{movie._id}",
                '_id': f"auto-{movie._id}",
                'movie_id': str(movie._id),
                'title': auto_title,
                'subtitle': '',
                'description': auto_desc,
                'badge_text': auto_badge,
                'cta_link': auto_cta,
                'image_url': auto_img,
                'hero_backdrop_url': auto_img,
                'hero_video_url': auto_vid,
                'hero_focal_x': auto_focal_x,
                'hero_focal_y': auto_focal_y,
                'custom_backdrop': auto_img,
                'custom_image_url': '',
                'video_url': auto_vid,
                'preview_video_url': auto_vid,
                'hero_video_desktop_url': rewrite_hero_video_to_cdn(getattr(movie, 'hero_video_desktop_url', '') or ''),
                'hero_video_mobile_url': rewrite_hero_video_to_cdn(getattr(movie, 'hero_video_mobile_url', '') or ''),
                'hero_video_source_url': rewrite_hero_video_to_cdn(getattr(movie, 'hero_video_source_url', '') or ''),
                'hero_video_status': getattr(movie, 'hero_video_status', 'NONE') or 'NONE',
                'resolved_image_url': auto_img,
                'resolved_title': auto_title,
                'resolved_description': auto_desc,
                'resolved_badge': auto_badge,
                'resolved_cta_link': auto_cta,
                'resolved_video_url': auto_vid,
                'preview_start_sec': 0.0,
                'preview_duration_sec': 20.0,
                'image_focal_x': 50.0,
                'image_focal_y': 50.0,
                'image_scale': 1.0,
                'title_logo_url': rewrite_image_to_cdn(getattr(movie, 'title_logo_url', '') or ''),
                'title_logo_x': 0.0,
                'title_logo_y': 0.0,
                'title_logo_scale': 1.0,
                'aspect_ratio': '16:9',
                'crop_transform': {},
                'order': next_order,
                'is_pinned': False,
                'is_auto_filled': True,
                'movie': _serialize_bootstrap_movie(movie),
            })
            next_order += 1

    # 4. Spotlight
    spotlight_cfg = SpotlightConfig.get_solo()
    spotlight = SpotlightConfigSerializer(spotlight_cfg).data

    # 5. Community
    community_cfg = CommunitySectionConfig.get_solo()
    community = CommunitySectionConfigSerializer(community_cfg).data
    community['chat_enabled'] = _parse_bool_setting(settings_dict.get('chat_enabled'), default=True)
    community['ranking_enabled'] = bool(community_cfg.is_enabled) and _parse_bool_setting(
        settings_dict.get('ranking_enabled'), default=True
    )

    # 6. Footer
    footer_cfg = SiteFooterConfig.get_config()
    footer = SiteFooterConfigSerializer(footer_cfg).data

    # 7. Ads
    ads_master_enabled = _parse_bool_setting(settings_dict.get('ads_master_enabled'), default=True)
    ads_hide_for_vip = _parse_bool_setting(settings_dict.get('ads_hide_for_vip'), default=True)
    popunder_enabled = _parse_bool_setting(settings_dict.get('popunder_enabled'), default=True)
    popunder_frequency_per_day = _parse_int_setting(
        settings_dict.get('popunder_frequency_per_day'), default=2, minimum=1
    )
    popunder_delay_sec = _parse_int_setting(
        settings_dict.get('popunder_delay_sec'), default=10, minimum=0
    )
    popunder_button_configs = _parse_json_dict_setting(
        settings_dict.get('popunder_button_configs'), default={}
    )
    active_positions = []
    if ads_master_enabled:
        active_positions = sorted(
            {
                pos
                for pos in Advertisement.objects.filter(is_active=True).values_list('position', flat=True)
                if pos
            }
        )
    ads = {
        'ads_master_enabled': ads_master_enabled,
        'ads_hide_for_vip': ads_hide_for_vip,
        'popunder_enabled': popunder_enabled,
        'popunder_frequency_per_day': popunder_frequency_per_day,
        'popunder_delay_sec': popunder_delay_sec,
        'popunder_button_configs': popunder_button_configs,
        'active_positions': active_positions,
    }

    config_version = _get_or_bump_site_version(bump=False)
    from core.views.movie_views import get_or_seed_dynamic_site_ui_config
    from core.services.cdn_rewriter import (
        get_cdn_base_url,
        get_cdn_hls_segment_mode,
        get_public_allowed_image_domains_csv,
        is_cdn_hls_proxy_enabled,
        is_cdn_image_proxy_enabled,
        is_emergency_mode_enabled,
    )
    dynamic_ui = get_or_seed_dynamic_site_ui_config(settings_dict)

    return {
        'brand': brand,
        'theme': theme,
        'hero': {
            'settings': hero_settings,
            'items': hero_items,
        },
        'spotlight': spotlight,
        'community': community,
        'footer': footer,
        'ads': ads,
        'cdn_base_url': get_cdn_base_url(),
        'cdn_proxy_images': is_cdn_image_proxy_enabled(),
        'cdn_proxy_hls': is_cdn_hls_proxy_enabled(),
        'cdn_hls_segment_mode': get_cdn_hls_segment_mode(),
        'cdn_allowed_image_domains': get_public_allowed_image_domains_csv(),
        'emergency_mode': is_emergency_mode_enabled(),
        'config_version': config_version,
        **dynamic_ui,
    }


def _is_staff_fresh_allowed(request) -> bool:
    if request.query_params.get('fresh') != '1':
        return False
    user = getattr(request, 'user', None)
    return bool(
        user
        and getattr(user, 'is_authenticated', False)
        and (getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False))
    )


def _check_admin(request):
    user, _ = authenticate_request_user(request)
    if not user:
        return None
    if resolve_user_role(user) in ADMIN_AND_ABOVE_ROLES:
        return user
    return None


@api_view(['GET'])
@permission_classes([AllowAny])
def get_site_bootstrap(request):
    """
    GET /api/v1/site/bootstrap/
    Single Source of Truth (SSOT) Bootstrap API trả về toàn bộ cấu hình live:
    brand, theme, hero, spotlight, community, footer, ads, và config_version.
    """
    fresh = _is_staff_fresh_allowed(request)
    if not fresh:
        cached = cache.get(CACHE_KEY_SITE_BOOTSTRAP)
        if isinstance(cached, dict) and cached.get('config_version') == _get_or_bump_site_version(bump=False):
            resp = Response(cached)
            resp['Cache-Control'] = 'public, max-age=15, stale-while-revalidate=30'
            return resp

    payload = _build_bootstrap_payload()
    cache.set(CACHE_KEY_SITE_BOOTSTRAP, payload, timeout=300)
    resp = Response(payload)
    resp['Cache-Control'] = 'public, max-age=15, stale-while-revalidate=30'
    return resp


@api_view(['GET'])
@permission_classes([AllowAny])
def get_public_footer_config(request):
    """
    GET /api/site-config/footer/
    Trả về cấu hình chân trang (Footer) công khai cho Frontend Client.
    """
    fresh = _is_staff_fresh_allowed(request)
    if not fresh:
        cached = cache.get(CACHE_KEY_SITE_FOOTER_CONFIG)
        if cached is not None:
            return Response(cached)

    config = SiteFooterConfig.get_config()
    data = SiteFooterConfigSerializer(config).data
    cache.set(CACHE_KEY_SITE_FOOTER_CONFIG, data, timeout=300)
    return Response(data)


@api_view(['GET', 'PATCH', 'PUT'])
@permission_classes([IsAdminOrSuperAdmin])
def admin_footer_config_view(request):
    """
    GET / PATCH / PUT /api/admin-suite/site-config/footer/
    Quản trị viên đọc hoặc cập nhật cấu hình chân trang (SiteFooterConfig).
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    config = SiteFooterConfig.get_config()

    if request.method == 'GET':
        return Response(SiteFooterConfigSerializer(config).data)

    partial = request.method == 'PATCH'
    serializer = SiteFooterConfigSerializer(config, data=request.data, partial=partial)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    serializer.save()
    invalidate_footer_and_site_caches()

    from core.views.admin_suite_views import _log_admin_action
    _log_admin_action(
        request,
        admin_user,
        action='UPDATE_FOOTER_CONFIG',
        target_model='SiteFooterConfig',
        target_id=str(config.id),
        details='Cập nhật cấu hình chân trang (SiteFooterConfig)',
    )

    return Response(serializer.data)
