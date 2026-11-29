import logging
import uuid
from collections import Counter
from datetime import timedelta

from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.response import Response

from core.cache_keys import invalidate_hero_caches, invalidate_site_settings_caches
from core.middleware import get_client_ip
from core.permissions import (
    ADMIN_AND_ABOVE_ROLES,
    IsAdminOrSuperAdmin,
    authenticate_request_user,
    resolve_user_role,
)
from core.models import (
    Bookmark,
    CommunitySectionConfig,
    HeroBannerItem,
    Movie,
    Review,
    SiteAppearanceConfig,
    SpotlightConfig,
    SystemSetting,
    SITE_THEME_PRESETS,
    AdminAuditLog,
)
from core.serializers import (
    CommunitySectionConfigSerializer,
    HeroBannerItemSerializer,
    MovieMiniSerializer,
    ReviewMiniSerializer,
    SiteAppearanceConfigSerializer,
    SpotlightConfigSerializer,
)

logger = logging.getLogger('core.appearance')

CACHE_KEY_APPEARANCE_CONFIG = 'site_appearance_full_config_v1'
CACHE_KEY_COMMUNITY_RANKING_PREFIX = 'appearance_community_ranking_v1_'


class IsPublicReadOrAdminWrite(BasePermission):
    """Fail-closed DRF permission: public GET/HEAD/OPTIONS, Admin/SuperAdmin ONLY for mutations."""

    message = 'Bạn không có quyền quản trị giao diện.'

    def has_permission(self, request, view):
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            return True
        return IsAdminOrSuperAdmin().has_permission(request, view)


def _get_request_admin_user(request):
    """
    Xác thực quyền quản trị viên Fail-Closed (Zero-Trust):
    - Kiểm tra profile.is_banned kể cả với tài khoản is_staff (qua resolve_user_role).
    - Từ chối moderator/editor khỏi thao tác sửa giao diện (chỉ cho phép superadmin/admin).
    """
    user, _ = authenticate_request_user(request)
    if not user:
        return None
    if resolve_user_role(user) in ADMIN_AND_ABOVE_ROLES:
        return user
    return None


def _log_appearance_audit(request, user, action, target_model='', target_id='', details=''):
    try:
        AdminAuditLog.objects.create(
            user=user if (user and getattr(user, 'is_authenticated', False)) else None,
            username=getattr(user, 'username', 'system'),
            action=action,
            target_model=target_model,
            target_id=str(target_id) if target_id else '',
            ip_address=get_client_ip(request),
            details=str(details) if details else '',
        )
    except Exception:
        pass


def _invalidate_appearance_cache():
    """Xóa cache giao diện, site settings, hero banner, dashboard-curated & bảng xếp hạng qua core.cache_keys SSOT."""
    from core.views.hero_banner_views import _invalidate_hero_and_bump_version
    invalidate_hero_caches()
    invalidate_site_settings_caches()
    return _invalidate_hero_and_bump_version()


def _sync_theme_system_settings(appearance_cfg: SiteAppearanceConfig) -> None:
    """Keep SystemSetting theme tokens synchronized with SiteAppearanceConfig for SSOT parity."""
    for key, value in (
        ('theme_preset', appearance_cfg.theme_preset),
        ('theme_bg_style', appearance_cfg.bg_base),
        ('theme_primary_color', appearance_cfg.accent),
    ):
        SystemSetting.objects.update_or_create(key=key, defaults={'value': value})


def _reset_appearance_to_default(request, admin_user) -> Response:
    """Reset SiteAppearanceConfig and SystemSetting theme keys to the default midnight_slate preset."""
    default_preset = SITE_THEME_PRESETS['midnight_slate']
    appearance_cfg = SiteAppearanceConfig.get_solo()
    with transaction.atomic():
        appearance_cfg.theme_preset = 'midnight_slate'
        appearance_cfg.bg_base = default_preset['bg_base']
        appearance_cfg.bg_surface = default_preset['bg_surface']
        appearance_cfg.bg_elevated = default_preset['bg_elevated']
        appearance_cfg.border_subtle = default_preset['border_subtle']
        appearance_cfg.accent = default_preset['accent']
        appearance_cfg.save()
        _sync_theme_system_settings(appearance_cfg)

    _invalidate_appearance_cache()
    _log_appearance_audit(
        request,
        admin_user,
        action='RESET_APPEARANCE_CONFIG',
        target_model='SiteAppearanceConfig',
        target_id=str(appearance_cfg._id),
        details='Reset theme tokens to default (midnight_slate)',
    )
    return Response({
        'success': True,
        'message': 'Đã khôi phục giao diện về cấu hình mặc định.',
        'theme': SiteAppearanceConfigSerializer(appearance_cfg).data,
        'presets': SITE_THEME_PRESETS,
        'spotlight': SpotlightConfigSerializer(SpotlightConfig.get_solo()).data,
        'community': CommunitySectionConfigSerializer(CommunitySectionConfig.get_solo()).data,
    })


# ==============================================================================
# 1. APPEARANCE CONFIG (GET: Public, PUT: Admin/SuperAdmin)
# ==============================================================================

@api_view(['GET', 'PUT'])
@permission_classes([IsPublicReadOrAdminWrite])
def appearance_config_view(request):
    """
    GET /api/appearance/config/
      - Trả về token màu giao diện đang kích hoạt, preset mẫu, danh sách hero banner,
        cấu hình spotlight và thống kê cộng đồng.
    PUT /api/appearance/config/
      - Dành cho Quản trị viên cập nhật theme tokens, spotlight, và community config.
    """
    if request.method == 'GET':
        fresh = request.query_params.get('fresh') == '1'
        if not fresh:
            cached_data = cache.get(CACHE_KEY_APPEARANCE_CONFIG)
            if cached_data:
                return Response(cached_data)

        # Lấy hoặc tạo cấu hình mặc định
        appearance_cfg = SiteAppearanceConfig.get_solo()
        spotlight_cfg = SpotlightConfig.get_solo()
        community_cfg = CommunitySectionConfig.get_solo()

        # Hero banners đang hoạt động
        hero_banners = HeroBannerItem.objects.filter(is_active=True).select_related('movie').order_by('order', '-created_at')

        # Thống kê nhanh cộng đồng
        try:
            total_bookmarks = Bookmark.objects.count()
            total_reviews = Review.objects.filter(is_hidden=False).count()
            total_movies = Movie.objects.filter(is_published=True).count()
        except Exception:
            total_bookmarks, total_reviews, total_movies = 0, 0, 0

        payload = {
            'theme': SiteAppearanceConfigSerializer(appearance_cfg).data,
            'presets': SITE_THEME_PRESETS,
            'hero_banners': HeroBannerItemSerializer(hero_banners, many=True).data,
            'spotlight': SpotlightConfigSerializer(spotlight_cfg).data,
            'community': CommunitySectionConfigSerializer(community_cfg).data,
            'community_stats': {
                'total_bookmarks': total_bookmarks,
                'total_reviews': total_reviews,
                'total_movies': total_movies,
            },
        }

        cache.set(CACHE_KEY_APPEARANCE_CONFIG, payload, timeout=60)
        return Response(payload)

    elif request.method == 'PUT':
        admin_user = _get_request_admin_user(request)
        if not admin_user:
            return Response({'detail': 'Bạn không có quyền thực hiện thao tác này.'}, status=status.HTTP_403_FORBIDDEN)

        data = dict(request.data) if isinstance(request.data, dict) else request.data.copy()
        if str(data.get('reset', '')).strip().lower() in ('true', '1', 'yes'):
            return _reset_appearance_to_default(request, admin_user)

        appearance_cfg = SiteAppearanceConfig.get_solo()

        # Nếu truyền theme_preset mà không truyền đè các màu, tự động áp dụng preset mẫu
        preset_name = data.get('theme_preset')
        if preset_name and preset_name in SITE_THEME_PRESETS:
            preset_data = SITE_THEME_PRESETS[preset_name]
            for key in ('bg_base', 'bg_surface', 'bg_elevated', 'border_subtle', 'accent'):
                if key not in data:
                    data[key] = preset_data[key]

        serializer = SiteAppearanceConfigSerializer(appearance_cfg, data=data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        spotlight_ser = None
        spotlight_data = data.get('spotlight')
        if 'spotlight' in data and spotlight_data is not None:
            if not isinstance(spotlight_data, dict):
                return Response({'spotlight': ['Cấu hình spotlight phải là một đối tượng JSON.']}, status=status.HTTP_400_BAD_REQUEST)
            spotlight_cfg = SpotlightConfig.get_solo()
            spotlight_ser = SpotlightConfigSerializer(spotlight_cfg, data=spotlight_data, partial=True)
            if not spotlight_ser.is_valid():
                return Response({'spotlight': spotlight_ser.errors}, status=status.HTTP_400_BAD_REQUEST)

        community_ser = None
        community_data = data.get('community')
        if 'community' in data and community_data is not None:
            if not isinstance(community_data, dict):
                return Response({'community': ['Cấu hình community phải là một đối tượng JSON.']}, status=status.HTTP_400_BAD_REQUEST)
            community_cfg = CommunitySectionConfig.get_solo()
            community_ser = CommunitySectionConfigSerializer(community_cfg, data=community_data, partial=True)
            if not community_ser.is_valid():
                return Response({'community': community_ser.errors}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            updated_cfg = serializer.save()
            _sync_theme_system_settings(updated_cfg)
            if spotlight_ser is not None:
                spotlight_ser.save()
            if community_ser is not None:
                community_ser.save()

        _invalidate_appearance_cache()
        _log_appearance_audit(
            request,
            admin_user,
            action='UPDATE_APPEARANCE_CONFIG',
            target_model='SiteAppearanceConfig',
            target_id=str(appearance_cfg._id),
            details=f"Updated theme to {appearance_cfg.theme_preset}",
        )

        return Response({
            'success': True,
            'message': 'Cập nhật cấu hình giao diện thành công.',
            'theme': serializer.data,
            'spotlight': SpotlightConfigSerializer(SpotlightConfig.get_solo()).data,
            'community': CommunitySectionConfigSerializer(CommunitySectionConfig.get_solo()).data,
        })


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def appearance_config_reset_view(request):
    """
    POST /api/appearance/config/reset/
    Khôi phục toàn bộ token màu giao diện về preset mặc định (midnight_slate)
    và đồng bộ SystemSetting + xóa cache site config.
    """
    admin_user = _get_request_admin_user(request)
    if not admin_user:
        return Response({'detail': 'Bạn không có quyền thực hiện thao tác này.'}, status=status.HTTP_403_FORBIDDEN)
    return _reset_appearance_to_default(request, admin_user)


# ==============================================================================
# 2. HERO BANNER ITEM CRUD & REORDER (Admin/Staff only)
# ==============================================================================

@api_view(['GET', 'POST'])
@permission_classes([IsPublicReadOrAdminWrite])
def hero_banner_list_create_view(request):
    """
    GET /api/appearance/hero-banners/
      - Trả về danh sách hero banner items (cho phép query ?all=true nếu là admin)
    POST /api/appearance/hero-banners/
      - Tạo mới một Hero Banner Item (Admin/Staff only)
    """
    if request.method == 'GET':
        admin_user = _get_request_admin_user(request)
        show_all = request.query_params.get('all') == 'true' and bool(admin_user)

        if show_all:
            banners = HeroBannerItem.objects.all().select_related('movie').order_by('order', '-created_at')
        else:
            banners = HeroBannerItem.objects.filter(is_active=True).select_related('movie').order_by('order', '-created_at')

        serializer = HeroBannerItemSerializer(banners, many=True, context={'request': request, 'is_admin': True})
        resp = Response(serializer.data)
        resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp

    elif request.method == 'POST':
        admin_user = _get_request_admin_user(request)
        if not admin_user:
            return Response({'detail': 'Bạn không có quyền quản trị.'}, status=status.HTTP_403_FORBIDDEN)

        data = dict(request.data) if isinstance(request.data, dict) else request.data.copy()
        movie_id_val = data.get('movie_id') or data.get('movie')
        if isinstance(movie_id_val, dict):
            movie_id_val = movie_id_val.get('_id') or movie_id_val.get('id')
        existing_banner = None
        if movie_id_val:
            try:
                existing_banner = HeroBannerItem.objects.select_related('movie').filter(movie___id=movie_id_val).first()
            except (ValueError, TypeError, DjangoValidationError):
                existing_banner = None

        if existing_banner is not None:
            serializer = HeroBannerItemSerializer(existing_banner, data=data, partial=True, context={'request': request, 'is_admin': True})
        else:
            serializer = HeroBannerItemSerializer(data=data, context={'request': request, 'is_admin': True})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        banner = serializer.save()
        from core.views.hero_banner_views import _invalidate_hero_and_bump_version
        _invalidate_hero_and_bump_version()
        _log_appearance_audit(
            request,
            admin_user,
            action='CREATE_HERO_BANNER',
            target_model='HeroBannerItem',
            target_id=str(banner._id),
            details=f"Created hero banner: {banner.title}",
        )
        resp = Response(HeroBannerItemSerializer(banner, context={'request': request, 'is_admin': True}).data, status=status.HTTP_201_CREATED)
        resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp


@api_view(['GET', 'PUT', 'PATCH', 'DELETE'])
@permission_classes([IsPublicReadOrAdminWrite])
def hero_banner_detail_view(request, banner_id):
    """
    GET /api/appearance/hero-banners/<banner_id>/
      - Chi tiết một banner
    PUT/PATCH /api/appearance/hero-banners/<banner_id>/
      - Cập nhật banner (Admin/SuperAdmin)
    DELETE /api/appearance/hero-banners/<banner_id>/
      - Xóa banner (Admin/SuperAdmin)
    """
    admin_user = None
    if request.method != 'GET':
        admin_user = _get_request_admin_user(request)
        if not admin_user:
            return Response({'detail': 'Bạn không có quyền quản trị.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        banner = HeroBannerItem.objects.select_related('movie').get(_id=banner_id)
    except (HeroBannerItem.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'Hero banner không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        if not banner.is_active and not _get_request_admin_user(request):
            return Response({'detail': 'Hero banner không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)
        resp = Response(HeroBannerItemSerializer(banner, context={'request': request, 'is_admin': True}).data)
        resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp

    if request.method in ('PUT', 'PATCH'):
        serializer = HeroBannerItemSerializer(banner, data=request.data, partial=True, context={'request': request, 'is_admin': True})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        updated_banner = serializer.save()
        from core.views.hero_banner_views import _invalidate_hero_and_bump_version
        _invalidate_hero_and_bump_version()
        _log_appearance_audit(
            request,
            admin_user,
            action='UPDATE_HERO_BANNER',
            target_model='HeroBannerItem',
            target_id=str(banner._id),
            details=f"Updated hero banner: {banner.title}",
        )
        resp = Response(HeroBannerItemSerializer(updated_banner, context={'request': request, 'is_admin': True}).data)
        resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp

    elif request.method == 'DELETE':
        from core.services.security import safe_delete_preview_file
        from core.views.hero_banner_views import (
            _invalidate_hero_and_bump_version,
            _safe_delete_banner_image_file,
        )

        banner_title = banner.title
        old_image_file = banner.custom_image_file
        old_preview_file = banner.preview_file_name

        with transaction.atomic():
            banner.delete()
            if old_image_file:
                transaction.on_commit(lambda fname=old_image_file: _safe_delete_banner_image_file(fname))
            if old_preview_file:
                transaction.on_commit(lambda fname=old_preview_file: safe_delete_preview_file(fname))

        _invalidate_hero_and_bump_version()
        _log_appearance_audit(
            request,
            admin_user,
            action='DELETE_HERO_BANNER',
            target_model='HeroBannerItem',
            target_id=str(banner_id),
            details=f"Deleted hero banner: {banner_title}",
        )
        return Response(
            {'success': True, 'message': 'Đã xóa hero banner thành công.'},
            status=status.HTTP_200_OK,
        )


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def hero_banner_reorder_view(request):
    """
    POST /api/appearance/hero-banners/reorder/
      - Cập nhật thứ tự sắp xếp nhiều banner cùng lúc:
        Body: [{"id": "uuid", "order": 0}, {"id": "uuid", "order": 1}, ...]
    """
    admin_user = _get_request_admin_user(request)
    if not admin_user:
        return Response({'detail': 'Bạn không có quyền quản trị.'}, status=status.HTTP_403_FORBIDDEN)

    items = request.data
    if not isinstance(items, list):
        return Response({'detail': 'Dữ liệu phải là danh sách [{"id": ..., "order": ...}]'}, status=status.HTTP_400_BAD_REQUEST)

    valid_updates = []
    for item in items:
        if not isinstance(item, dict):
            continue
        b_id = item.get('id') or item.get('_id')
        new_order = item.get('order')
        if b_id is None or new_order is None:
            continue
        try:
            parsed_uuid = uuid.UUID(str(b_id).strip())
            parsed_order = int(new_order)
        except (ValueError, TypeError, DjangoValidationError):
            continue
        valid_updates.append((parsed_uuid, parsed_order))

    with transaction.atomic():
        for parsed_uuid, parsed_order in valid_updates:
            HeroBannerItem.objects.filter(_id=parsed_uuid).update(order=parsed_order)

    from core.views.hero_banner_views import _invalidate_hero_and_bump_version
    _invalidate_hero_and_bump_version()
    _log_appearance_audit(
        request,
        admin_user,
        action='REORDER_HERO_BANNERS',
        target_model='HeroBannerItem',
        details=f"Reordered {len(items)} banners",
    )
    return Response({'success': True, 'message': 'Đã cập nhật thứ tự banner thành công.'})


# ==============================================================================
# 3. COMMUNITY RANKING (Public Endpoint)
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def community_ranking_view(request):
    """
    GET /api/appearance/community-ranking/
      - Trả về top phim được lưu bookmark nhiều nhất, các thể loại thịnh hành,
        và các bình luận đánh giá mới nhất (kèm bình luận ghim nếu có).
      - Hỗ trợ tham số ?time_range=today|7d|30d
    """
    time_range = request.query_params.get('time_range', '7d').lower().strip()
    if time_range not in ('today', '7d', '30d'):
        time_range = '7d'

    catalog_ver = int(cache.get('movie_catalog_version') or 0)
    cache_key = f"{CACHE_KEY_COMMUNITY_RANKING_PREFIX}{time_range}_cv{catalog_ver}"
    fresh = request.query_params.get('fresh') == '1'
    if not fresh:
        cached = cache.get(cache_key)
        if cached:
            resp = Response(cached)
            resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
            return resp

    now = timezone.now()
    if time_range == 'today':
        cutoff = now - timedelta(days=1)
    elif time_range == '30d':
        cutoff = now - timedelta(days=30)
    else:  # '7d'
        cutoff = now - timedelta(days=7)

    # 1. Top Bookmarked Movies
    bookmark_counts = (
        Bookmark.objects.filter(createdAt__gte=cutoff)
        .values('movie')
        .annotate(total=Count('_id'))
        .order_by('-total')[:10]
    )

    # Nếu trong khung thời gian hẹp có quá ít bookmark, mở rộng lấy toàn bộ để giao diện luôn đầy đủ
    if len(bookmark_counts) < 4:
        bookmark_counts = (
            Bookmark.objects.all()
            .values('movie')
            .annotate(total=Count('_id'))
            .order_by('-total')[:10]
        )

    movie_ids = [b['movie'] for b in bookmark_counts if b.get('movie')]
    movies_map = {
        str(m._id): m
        for m in Movie.objects.filter(_id__in=movie_ids, is_published=True)
    }

    top_bookmarked_list = []
    for b in bookmark_counts:
        mid_str = str(b['movie'])
        if mid_str in movies_map:
            movie_obj = movies_map[mid_str]
            serialized = MovieMiniSerializer(movie_obj).data
            serialized['bookmark_count'] = b['total']
            top_bookmarked_list.append(serialized)

    # 2. Top Commented & Top Favorited Movies
    top_commented_qs = (
        Movie.objects.filter(is_published=True)
        .order_by('-numReviews', '-views', '-createdAt')[:6]
    )
    top_commented_list = MovieMiniSerializer(top_commented_qs, many=True).data

    top_favorited_list = list(top_bookmarked_list[:6])
    if len(top_favorited_list) < 6:
        included_fav_ids = []
        for item in top_favorited_list:
            mid = item.get('_id') or item.get('id')
            if mid:
                try:
                    included_fav_ids.append(uuid.UUID(str(mid)))
                except (ValueError, TypeError):
                    pass
        needed = 6 - len(top_favorited_list)
        fallback_fav_qs = (
            Movie.objects.filter(is_published=True)
            .exclude(_id__in=included_fav_ids)
            .order_by('-rating', '-views', '-createdAt')[:needed]
        )
        for movie_obj in fallback_fav_qs:
            serialized = MovieMiniSerializer(movie_obj).data
            serialized['bookmark_count'] = 0
            top_favorited_list.append(serialized)

    # 3. Trending Genres
    # Tổng hợp thể loại từ các phim được bookmark nhiều và top views
    genre_counter = Counter()
    popular_movies = (
        Movie.objects.filter(is_published=True)
        .order_by('-view_total')
        .values_list('genres', flat=True)[:50]
    )
    for g_str in popular_movies:
        if g_str:
            for g in g_str.replace(';', ',').split(','):
                clean_g = g.strip()
                if clean_g and len(clean_g) > 1:
                    genre_counter[clean_g] += 1

    trending_genres = [
        {
            'genre': genre,
            'name': genre,
            'query': genre,
            'count': count,
            'hot': idx < 2,
        }
        for idx, (genre, count) in enumerate(genre_counter.most_common(8))
    ]

    # 4. Recent & Pinned Reviews
    community_cfg = CommunitySectionConfig.get_solo()
    pinned_ids = [str(pid) for pid in (community_cfg.pinned_review_ids or [])]
    filtered_keywords = [
        str(k).lower().strip()
        for k in (community_cfg.filtered_keywords or [])
        if k is not None and str(k).strip()
    ]

    # Lấy các review gần nhất không bị ẩn và không bị gắn cờ
    recent_reviews_qs = (
        Review.objects.filter(is_hidden=False, is_flagged=False)
        .select_related('movie', 'user')
        .order_by('-createdAt')[:40]
    )

    pinned_reviews = []
    unpinned_reviews = []

    for rev in recent_reviews_qs:
        # Lọc từ khóa cấm
        comment_lower = (rev.comment or '').lower()
        if any(bad_word in comment_lower for bad_word in filtered_keywords):
            continue

        rev_data = ReviewMiniSerializer(rev).data
        is_pinned = str(rev._id) in pinned_ids
        rev_data['is_pinned'] = is_pinned

        if is_pinned:
            pinned_reviews.append(rev_data)
        else:
            unpinned_reviews.append(rev_data)

    # Đưa pinned reviews lên đầu, lấy tối đa 10 reviews
    final_reviews = (pinned_reviews + unpinned_reviews)[:10]

    payload = {
        'time_range': time_range,
        'top_bookmarked': top_bookmarked_list,
        'top_commented': top_commented_list,
        'top_favorited': top_favorited_list,
        'trending_genres': trending_genres,
        'recent_reviews': final_reviews,
    }

    cache.set(cache_key, payload, timeout=60)
    resp = Response(payload)
    resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return resp
