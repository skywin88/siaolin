import os
import re
import io
import json
import math
import threading
import time
import uuid
import logging
from pathlib import Path
from typing import List, Dict, Any
from urllib.parse import urljoin

import requests
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone
from django.utils.text import slugify
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, serializers
from rest_framework.decorators import api_view, permission_classes, parser_classes
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from PIL import Image, ImageOps

from core.authentication import is_user_session_revoked
from core.cache_keys import invalidate_hero_caches
from core.models import (
    Movie,
    HeroBannerItem,
    HeroBannerSettings,
    normalize_vietnamese_nfc,
    remove_accents,
)
from core.permissions import (
    ALL_ADMIN_ROLES,
    EDITOR_AND_ABOVE_ROLES,
    IsEditorOrAbove,
    IsModeratorOrAbove,
    authenticate_request_user,
    resolve_user_role,
)
from core.serializers import (
    HeroBannerItemSerializer,
    HeroBannerSettingsSerializer,
    MovieMiniSerializer,
    _validate_safe_banner_url,
)
from core.services.security import validate_safe_stream_url, safe_delete_preview_file
from core.services.image_quality import (
    _load_image_bytes,
    MAX_IMAGE_DOWNLOAD_BYTES,
)
from core.services.hero_scanner import _get_lock_file_path
from core.tasks import build_hero_video_r2_task, run_auto_scan_batch_task
from core.utils.image_validator import validate_image_bytes, validate_uploaded_image
from core.views.admin_suite_views import _get_authenticated_admin, _log_admin_action, _invalidate_movie_cache
from core.write_serializers import HeroMediaUpdateSerializer

logger = logging.getLogger('core.hero_banner_views')

_HERO_ADMIN_ROLES = ('superadmin', 'admin', 'editor', 'moderator')

CROP_ASPECT_TARGETS = {
    '16:9': (1920, 1080),
    '21:9': (2560, 1097),
    '2:3': (1200, 1800),
}


def _parse_clamped_float(raw_value, *, default: float, min_val: float, max_val: float) -> float:
    """Parse float defensively, rejecting NaN/Inf and clamping to [min_val, max_val]."""
    try:
        val = float(raw_value)
    except (ValueError, TypeError):
        return default
    if not math.isfinite(val):
        return default
    return max(min_val, min(max_val, val))


def _trigger_nextjs_hero_revalidate():
    """
    Gửi thông báo non-blocking (daemon thread) sang Next.js /api/revalidate
    (hỗ trợ thống nhất REVALIDATE_SECRET / INTERNAL_SYNC_SECRET).
    """
    frontend_base = (
        getattr(settings, 'FRONTEND_INTERNAL_URL', '') or 'http://127.0.0.1:3000'
    ).strip().rstrip('/')
    revalidate_url = (
        getattr(settings, 'NEXTJS_REVALIDATE_URL', '') or ''
    ).strip() or f"{frontend_base}/api/revalidate"
    secret = (
        getattr(settings, 'REVALIDATE_SECRET', '')
        or getattr(settings, 'INTERNAL_SYNC_SECRET', '')
        or ''
    ).strip()
    if not revalidate_url or not secret:
        return

    def _worker():
        try:
            requests.post(
                revalidate_url,
                json={
                    'secret': secret,
                    'paths': ['/', '/phimhay'],
                    'tags': ['hero-banners'],
                },
                headers={
                    'X-Internal-Sync-Token': secret,
                    'x-revalidate-secret': secret,
                },
                timeout=1.5,
                allow_redirects=False,
            )
        except Exception as exc:
            logger.debug("Next.js /api/revalidate notification skipped/failed: %s", exc)

    t = threading.Thread(target=_worker, daemon=True, name="hero-banner-revalidate")
    t.start()


def _invalidate_hero_and_bump_version():
    """
    Xóa cache Hero Banner trang chủ, dashboard-curated qua core.cache_keys SSOT,
    tăng phiên bản SSOT Bootstrap và kích hoạt Next.js /api/revalidate bất đồng bộ.
    """
    from core.views.site_config_views import bump_site_config_version

    invalidate_hero_caches()
    new_version = bump_site_config_version()
    _trigger_nextjs_hero_revalidate()
    return new_version


def _safe_delete_banner_image_file(filename: str) -> bool:
    """Xóa an toàn file ảnh crop cũ trong media/hero_banners chống Path Traversal."""
    if not filename or not isinstance(filename, str):
        return False
    cleaned = filename.strip()
    if not cleaned or '/' in cleaned or '\\' in cleaned or '..' in cleaned or Path(cleaned).name != cleaned:
        return False
    try:
        banners_dir = (Path(settings.MEDIA_ROOT) / 'hero_banners').resolve()
        target = (banners_dir / cleaned).resolve()
        if target.is_relative_to(banners_dir) and target.is_file():
            target.unlink(missing_ok=True)
            return True
    except Exception as exc:
        logger.warning("Failed deleting old hero banner file %s: %s", cleaned, exc)
    return False


def _extract_mobile_backdrop_url(banner=None) -> str:
    """Helper dọn dẹp: trả về chuỗi rỗng vì hệ thống chuẩn hóa dùng 1 ảnh hero_backdrop_url duy nhất."""
    return ''


def _extract_tv_backdrop_url(banner) -> str:
    direct = str(getattr(banner, 'hero_tv_backdrop_url', '') or '').strip()
    if direct:
        return direct
    ct = getattr(banner, 'crop_transform', None)
    if isinstance(ct, dict):
        return str(ct.get('hero_tv_backdrop_url') or ct.get('tv_backdrop_url') or '').strip()
    return ''


def _maybe_upload_banner_to_r2(local_path: str, filename: str, content_type: str = 'image/webp') -> str | None:
    try:
        from core.services import r2_storage
        is_enabled = getattr(r2_storage, 'is_r2_enabled', None) or getattr(r2_storage, 'is_r2_configured', None)
        if callable(is_enabled) and is_enabled():
            return r2_storage.upload_file(local_path, f"hero_banners/{filename}", content_type=content_type)
    except Exception as exc:
        logger.warning("Optional R2 upload failed for hero banner %s, keeping local /media/: %s", filename, exc)
    return None


def _check_admin(request, *, require_editor: bool = False):
    """
    Xác thực quyền quản trị viên Fail-Closed RBAC qua core.permissions:
    - Mặc định cho phép Moderator+ trên read-only, Editor+ trên mutations.
    - Từ chối ngay tài khoản bị ban / thu hồi phiên.
    """
    user, _ = authenticate_request_user(request)
    if not user:
        return None
    role = resolve_user_role(user)
    allowed = EDITOR_AND_ABOVE_ROLES if require_editor else ALL_ADMIN_ROLES
    if role in allowed:
        return user
    return None


class IsHeroBannerAdmin(IsEditorOrAbove):
    """Fail-closed Editor+ DRF permission for Hero Banner mutations."""
    message = 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'


class IsHeroBannerReadOrEditorWrite(BasePermission):
    """Read-only allows Moderator+; write mutations strictly require Editor+."""
    message = 'Yêu cầu quyền Biên tập viên (Editor) trở lên để chỉnh sửa Hero Banner.'

    def has_permission(self, request, view):
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            return IsModeratorOrAbove().has_permission(request, view)
        return IsEditorOrAbove().has_permission(request, view)


# ==============================================================================
# 1. PUBLIC HOMEPAGE HERO BANNERS API
# ==============================================================================

def _build_public_hero_payload() -> Dict[str, Any]:
    """
    Xây dựng dữ liệu Hero Banners chuẩn Single Source of Truth (SSOT) cho Trang chủ:
    - Trả về {'settings': settings_data, 'items': items}.
    - Được dùng chung bởi GET /api/hero-banners/ và GET /api/movies/dashboard-curated/.
    - Tuyệt đối không để movie.hero_backdrop_url ghi đè ảnh tùy chỉnh của banner.
    """
    settings_obj = HeroBannerSettings.get_settings()
    settings_data = HeroBannerSettingsSerializer(settings_obj).data

    active_banners = (
        HeroBannerItem.objects.filter(is_active=True)
        .select_related('movie')
        .order_by('order', '-created_at')
    )

    items: List[Dict[str, Any]] = []
    existing_movie_ids = set()

    from core.services.cdn_rewriter import rewrite_hero_video_to_cdn, rewrite_image_to_cdn

    for banner in active_banners:
        item_data = HeroBannerItemSerializer(banner).data
        if banner.movie_id:
            existing_movie_ids.add(banner.movie_id)

        resolved_image = rewrite_image_to_cdn(item_data.get('resolved_image_url') or '')
        mobile_backdrop = rewrite_image_to_cdn(_extract_mobile_backdrop_url(banner))
        tv_backdrop = rewrite_image_to_cdn(_extract_tv_backdrop_url(banner))
        item_data['hero_backdrop_url'] = resolved_image
        item_data['hero_mobile_backdrop_url'] = mobile_backdrop
        item_data['mobile_backdrop_url'] = mobile_backdrop
        item_data['hero_tv_backdrop_url'] = tv_backdrop
        item_data['image_url'] = resolved_image
        item_data['custom_backdrop'] = resolved_image
        item_data['resolved_image_url'] = resolved_image

        raw_source_url = (getattr(banner, 'hero_video_source_url', '') or '').strip()
        if not raw_source_url and banner.movie:
            raw_source_url = (getattr(banner.movie, 'hero_video_source_url', '') or '').strip()

        # Hero Banner MP4 R2 Video Fields (direct video URLs rewritten to CDN, YouTube preserved)
        rewritten_source = rewrite_hero_video_to_cdn(raw_source_url)
        item_data['hero_video_source_url'] = rewritten_source or raw_source_url
        item_data['hero_video_desktop_url'] = rewrite_hero_video_to_cdn(getattr(banner, 'hero_video_desktop_url', '') or '')
        item_data['hero_video_mobile_url'] = rewrite_hero_video_to_cdn(getattr(banner, 'hero_video_mobile_url', '') or '')
        item_data['hero_video_duration'] = float(getattr(banner, 'hero_video_duration', 0.0) or 0.0)
        item_data['hero_video_clip_start'] = int(getattr(banner, 'hero_video_clip_start', 0) or 0)
        item_data['hero_video_clip_length'] = int(getattr(banner, 'hero_video_clip_length', 35) or 35)
        item_data['hero_video_status'] = getattr(banner, 'hero_video_status', 'NONE') or 'NONE'
        item_data['hero_video_error'] = getattr(banner, 'hero_video_error', '') or ''

        # Fallback resolved_video_url to hero_video_source_url if rewrite_hero_video_to_cdn returns empty for YouTube links
        candidate_video = (
            item_data.get('resolved_video_url')
            or item_data.get('video_url')
            or item_data.get('preview_video_url')
            or ''
        )
        resolved_video = rewrite_hero_video_to_cdn(candidate_video)
        if not resolved_video and item_data.get('hero_video_source_url'):
            resolved_video = item_data['hero_video_source_url']

        item_data['video_url'] = resolved_video
        item_data['hero_video_url'] = resolved_video
        item_data['preview_video_url'] = resolved_video
        item_data['resolved_video_url'] = resolved_video

        if banner.movie:
            m = banner.movie
            item_data['title_logo_url'] = rewrite_image_to_cdn(banner.title_logo_url or getattr(m, 'title_logo_url', '') or '')
            item_data['hero_focal_x'] = banner.hero_focal_x if banner.hero_focal_x != 50 else (getattr(m, 'hero_focal_x', 50) or 50)
            item_data['hero_focal_y'] = banner.hero_focal_y if banner.hero_focal_y != 20 else (getattr(m, 'hero_focal_y', 20) or 20)
            item_data['movie_backdrop_sharpness'] = m.backdrop_sharpness
            item_data['movie_backdrop_width'] = m.backdrop_width
            item_data['movie_backdrop_height'] = m.backdrop_height
            item_data['movie_is_hero_eligible'] = m.is_hero_eligible
            item_data['movie_views_total'] = getattr(m, 'view_total', 0) or getattr(m, 'views', 0)
        item_data['title_logo_x'] = float(getattr(banner, 'title_logo_x', 0.0) or 0.0)
        item_data['title_logo_y'] = float(getattr(banner, 'title_logo_y', 0.0) or 0.0)
        item_data['title_logo_scale'] = float(getattr(banner, 'title_logo_scale', 1.0) if getattr(banner, 'title_logo_scale', None) is not None else 1.0)
        items.append(item_data)

    # Tự động bù phim nếu auto_fill_enabled == True và số lượng chưa đủ max_hero_slides
    if settings_obj.auto_fill_enabled and len(items) < settings_obj.max_hero_slides:
        missing_count = settings_obj.max_hero_slides - len(items)
        auto_movies = (
            Movie.objects.filter(is_published=True, is_hero_eligible=True, hero_excluded=False)
            .exclude(_id__in=existing_movie_ids)
            .order_by('-backdrop_sharpness', '-createdAt')[:missing_count]
        )

        current_order = len(items) + 1
        for movie in auto_movies:
            existing_movie_ids.add(movie._id)
            auto_img = rewrite_image_to_cdn(
                getattr(movie, 'hero_backdrop_url', '') or movie.backdrop_url or movie.poster_url or ''
            )
            auto_title = normalize_vietnamese_nfc(movie.name or '')
            auto_desc = normalize_vietnamese_nfc(movie.description or '')
            auto_badge = normalize_vietnamese_nfc('HD CHỌN LỌC')
            auto_cta = f"/movie/{movie.slug or movie._id}"
            raw_auto_source = (getattr(movie, 'hero_video_source_url', '') or '').strip()
            rewritten_auto_source = rewrite_hero_video_to_cdn(raw_auto_source)
            auto_source = rewritten_auto_source or raw_auto_source

            # Fallback resolved_video_url to hero_video_source_url if rewrite_hero_video_to_cdn returns empty for YouTube links
            auto_vid = rewrite_hero_video_to_cdn(
                getattr(movie, 'hero_video_desktop_url', '')
                or getattr(movie, 'preview_video_url', '')
                or raw_auto_source
                or ''
            )
            if not auto_vid and auto_source:
                auto_vid = auto_source
            auto_item = {
                'id': f"auto-{movie._id}",
                '_id': f"auto-{movie._id}",
                'movie': MovieMiniSerializer(movie).data,
                'movie_id': str(movie._id),
                'title': auto_title,
                'subtitle': '',
                'description': auto_desc,
                'badge_text': auto_badge,
                'cta_link': auto_cta,
                'image_url': auto_img,
                'video_url': auto_vid,
                'hero_video_url': auto_vid,
                'custom_backdrop': auto_img,
                'hero_backdrop_url': auto_img,
                'hero_tv_backdrop_url': '',
                'card_backdrop_url': rewrite_image_to_cdn(getattr(movie, 'card_backdrop_url', '') or movie.backdrop_url or ''),
                'title_logo_url': rewrite_image_to_cdn(getattr(movie, 'title_logo_url', '') or ''),
                'title_logo_x': 0.0,
                'title_logo_y': 0.0,
                'title_logo_scale': 1.0,
                'custom_image_url': '',
                'custom_image_file': '',
                'resolved_image_url': auto_img,
                'resolved_title': auto_title,
                'resolved_description': auto_desc,
                'resolved_badge': auto_badge,
                'resolved_cta_link': auto_cta,
                'resolved_video_url': auto_vid,
                'image_focal_x': float(getattr(movie, 'hero_focal_x', 50) or 50),
                'image_focal_y': float(getattr(movie, 'hero_focal_y', 20) or 20),
                'hero_focal_x': getattr(movie, 'hero_focal_x', 50) or 50,
                'hero_focal_y': getattr(movie, 'hero_focal_y', 20) or 20,
                'image_scale': 1.0,
                'is_pinned': False,
                'is_auto_filled': True,
                'preview_video_url': auto_vid,
                'preview_start_sec': 0.0,
                'preview_duration_sec': 20.0,
                'hero_video_source_url': auto_source,
                'hero_video_desktop_url': rewrite_hero_video_to_cdn(getattr(movie, 'hero_video_desktop_url', '') or ''),
                'hero_video_mobile_url': rewrite_hero_video_to_cdn(getattr(movie, 'hero_video_mobile_url', '') or ''),
                'hero_video_duration': float(getattr(movie, 'hero_video_duration', 0.0) or 0.0),
                'hero_video_clip_start': int(getattr(movie, 'hero_video_clip_start', 0) or 0),
                'hero_video_clip_length': int(getattr(movie, 'hero_video_clip_length', 35) or 35),
                'hero_video_status': getattr(movie, 'hero_video_status', 'NONE') or 'NONE',
                'hero_video_error': getattr(movie, 'hero_video_error', '') or '',
                'order': current_order,
                'is_active': True,
                'movie_backdrop_sharpness': movie.backdrop_sharpness,
                'movie_backdrop_width': movie.backdrop_width,
                'movie_backdrop_height': movie.backdrop_height,
                'movie_is_hero_eligible': movie.is_hero_eligible,
                'movie_views_total': getattr(movie, 'view_total', 0) or getattr(movie, 'views', 0),
            }
            items.append(auto_item)
            current_order += 1

    return {
        'settings': settings_data,
        'items': items,
    }


@api_view(['GET'])
@permission_classes([AllowAny])
def public_hero_banners_view(request):
    """
    GET /api/hero-banners/ (hoặc /api/appearance/hero-banners/)
    Trả về cấu hình điều khiển Auto-Swap và danh sách slide chuẩn nét 16:9 cho Trang chủ.
    """
    fresh = request.query_params.get('fresh') == '1'
    payload = None if fresh else cache.get('public_hero_banners_v1')
    if payload is None:
        payload = _build_public_hero_payload()
        cache.set('public_hero_banners_v1', payload, timeout=300)
    resp = Response(payload)
    resp['Cache-Control'] = 'public, max-age=0, s-maxage=2, stale-while-revalidate=10, must-revalidate'
    return resp


# ==============================================================================
# 2. ADMIN HERO SETTINGS & SCAN PROGRESS STATS
# ==============================================================================

@api_view(['GET', 'PATCH'])
@permission_classes([IsHeroBannerReadOrEditorWrite])
def admin_hero_settings_view(request):
    """
    GET / PATCH /api/admin-suite/hero-banners/settings/
    - GET: Đọc cấu hình Auto-Swap, Auto-Fill, Auto-Scan và thống kê tiến độ quét tự động.
    - PATCH: Cập nhật tức thì cấu hình HeroBannerSettings.
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    settings_obj = HeroBannerSettings.get_settings()

    if request.method == 'PATCH':
        serializer = HeroBannerSettingsSerializer(settings_obj, data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        _invalidate_hero_and_bump_version()
        _log_admin_action(
            request,
            admin_user,
            action='UPDATE_HERO_SETTINGS',
            target_model='HeroBannerSettings',
            details=f"Updated hero settings: {request.data}",
        )
        return Response(serializer.data)

    # GET: Tính toán thống kê quét tự động
    total_movies = Movie.objects.count()
    scanned_movies = Movie.objects.filter(backdrop_checked_at__isnull=False).count()
    eligible_movies = Movie.objects.filter(is_hero_eligible=True).count()
    rejected_blurry_or_ratio = Movie.objects.filter(backdrop_checked_at__isnull=False, is_hero_eligible=False).count()
    pending_movies = Movie.objects.filter(
        backdrop_url__isnull=False,
        backdrop_checked_at__isnull=True
    ).exclude(backdrop_url="").count()

    # Kiểm tra file lock xem có tiến trình quét đang chạy hay không
    lock_path = _get_lock_file_path()
    is_scanning_now = False
    if os.path.exists(lock_path):
        try:
            mtime = os.path.getmtime(lock_path)
            # Nếu file lock được cập nhật trong 2 phút gần nhất
            if (timezone.now().timestamp() - mtime) < 120:
                is_scanning_now = True
        except OSError:
            pass

    return Response({
        'settings': HeroBannerSettingsSerializer(settings_obj).data,
        'stats': {
            'total_movies': total_movies,
            'scanned_movies': scanned_movies,
            'eligible_movies': eligible_movies,
            'rejected_blurry_or_ratio': rejected_blurry_or_ratio,
            'pending_movies': pending_movies,
            'is_scanning_now': is_scanning_now,
        }
    })


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def admin_trigger_scan_batch_view(request):
    """
    POST /api/admin-suite/hero-banners/scan-batch/
    Đẩy tác vụ quét hàng loạt backdrop phim chất lượng Hero vào Celery (`run_auto_scan_batch_task`)
    và trả về 202 Accepted tức thì (không chặn HTTP worker).
    """
    admin_user = _check_admin(request, require_editor=True)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        batch_size = min(max(int(request.data.get('batch_size', 40)), 1), 100)
    except (ValueError, TypeError):
        batch_size = 40

    task_id = None
    try:
        async_res = run_auto_scan_batch_task.delay(batch_size=batch_size)
        task_id = getattr(async_res, 'id', None)
    except Exception as exc:
        logger.warning("Celery run_auto_scan_batch_task.delay failed: %s", exc)

    _log_admin_action(
        request,
        admin_user,
        action='TRIGGER_HERO_BATCH_SCAN',
        target_model='Movie',
        details=f"Queued async scan batch of {batch_size} (task_id={task_id})",
    )
    return Response(
        {
            'status': 'queued',
            'batch_size': batch_size,
            'task_id': str(task_id) if task_id else None,
            'message': f'Đã đưa tác vụ quét {batch_size} phim vào hàng đợi xử lý nền.',
        },
        status=status.HTTP_202_ACCEPTED,
    )


# ==============================================================================
# 3. ELIGIBLE MOVIES AUTOCOMPLETE SEARCH
# ==============================================================================

@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def admin_eligible_movies_view(request):
    """
    GET /api/admin-suite/hero-banners/eligible-movies/?q=...&only_sharp=false&page=1&page_size=24
    Tìm kiếm toàn bộ kho phim (hoặc lọc chỉ phim HD nét) để chọn/đổi phim trên Hero Banner.
    Mặc định only_sharp=false để hiển thị toàn bộ phim trong hệ thống.
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    q = (request.query_params.get('q') or '').strip()
    only_sharp = request.query_params.get('only_sharp', 'false').lower() in ('1', 'true', 'yes')
    try:
        page = max(int(request.query_params.get('page', 1) or 1), 1)
    except (ValueError, TypeError):
        page = 1
    try:
        raw_ps = request.query_params.get('page_size') or request.query_params.get('limit') or 24
        page_size = min(max(int(raw_ps), 1), 100)
    except (ValueError, TypeError):
        page_size = 24

    qs = Movie.objects.all()

    if only_sharp:
        qs = qs.filter(is_hero_eligible=True, hero_excluded=False)

    if q:
        q_unaccent = remove_accents(q).lower().strip()
        q_slug = slugify(q.replace('đ', 'd').replace('Đ', 'd'))
        q_filter = (
            Q(name__icontains=q)
            | Q(origin_name__icontains=q)
            | Q(slug__icontains=q)
        )
        if q_slug:
            q_filter |= Q(slug__icontains=q_slug)
        if q_unaccent:
            q_filter |= (
                Q(search_text__icontains=q_unaccent)
                | Q(name__icontains=q_unaccent)
                | Q(origin_name__icontains=q_unaccent)
            )
        qs = qs.filter(q_filter)

    pinned_movie_ids = set(
        str(mid)
        for mid in HeroBannerItem.objects.filter(movie__isnull=False).values_list('movie_id', flat=True)
    )

    qs = qs.order_by('-backdrop_sharpness', '-year', '-createdAt')
    total_count = qs.count()
    offset = (page - 1) * page_size
    page_items = qs[offset : offset + page_size]

    results = []
    for m in page_items:
        mid_str = str(m._id)
        results.append({
            '_id': mid_str,
            'id': mid_str,
            'name': m.name or '',
            'origin_name': m.origin_name or '',
            'slug': m.slug or '',
            'year': getattr(m, 'release_year', None) or getattr(m, 'year', None),
            'poster_url': m.poster_url or '',
            'thumb_url': m.thumb_url or '',
            'backdrop_url': m.backdrop_url or '',
            'backdrop_width': m.backdrop_width,
            'backdrop_height': m.backdrop_height,
            'backdrop_aspect_ratio': m.backdrop_aspect_ratio,
            'backdrop_sharpness': m.backdrop_sharpness,
            'is_hero_eligible': m.is_hero_eligible,
            'hero_excluded': m.hero_excluded,
            'is_pinned_in_hero': mid_str in pinned_movie_ids,
        })

    return Response({
        'items': results,
        'results': results,
        'total': total_count,
        'page': page,
        'page_size': page_size,
        'has_more': (offset + len(results)) < total_count,
    })


# ==============================================================================
# 4. CRUD HERO BANNERS & IN-PLACE PIN / REPLACE
# ==============================================================================

@api_view(['GET', 'POST'])
@permission_classes([IsHeroBannerReadOrEditorWrite])
def admin_hero_banner_list_create_view(request):
    """
    GET / POST /api/admin-suite/hero-banners/
    - GET: Danh sách toàn bộ HeroBannerItem.
    - POST: Tạo mới hoặc tự động chọn 5 phim nét nhất nếu action='random_sharp'.
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    if request.method == 'GET':
        banners = HeroBannerItem.objects.all().select_related('movie').order_by('order', '-created_at')
        resp = Response(HeroBannerItemSerializer(banners, many=True, context={'request': request, 'is_admin': True}).data)
        resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp

    data = dict(request.data) if isinstance(request.data, dict) else request.data.copy()
    action = data.get('action')

    # Action đặc biệt: Tự chọn 5 phim nét nhất
    if action == 'random_sharp':
        try:
            count = max(1, min(int(data.get('count', 5)), 10))
        except (ValueError, TypeError):
            count = 5
        sharp_movies = (
            Movie.objects.filter(is_hero_eligible=True, hero_excluded=False)
            .order_by('-backdrop_sharpness', '-createdAt')[:count]
        )
        if not sharp_movies:
            sharp_movies = (
                Movie.objects.filter(hero_excluded=False)
                .exclude(Q(backdrop_url__isnull=True) | Q(backdrop_url=''))
                .order_by('-backdrop_sharpness', '-views', '-createdAt')[:count]
            )
        if not sharp_movies:
            return Response({'detail': 'Chưa có phim nào đạt chuẩn nét HD trong hệ thống.'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            HeroBannerItem.objects.filter(is_pinned=False).delete()
            created_banners = []
            for idx, movie in enumerate(sharp_movies):
                sharp_bg = (
                    getattr(movie, 'hero_backdrop_url', '')
                    or movie.backdrop_url
                    or movie.poster_url
                    or movie.thumb_url
                    or ''
                )
                banner, _ = HeroBannerItem.objects.update_or_create(
                    movie=movie,
                    defaults={
                        'title': normalize_vietnamese_nfc(movie.name or ''),
                        'badge_text': 'TOP NÉT HD',
                        'image_url': sharp_bg,
                        'hero_backdrop_url': sharp_bg,
                        'custom_backdrop': sharp_bg,
                        'order': idx + 1,
                        'is_active': True,
                        'is_pinned': True,
                        'image_focal_x': 50.0,
                        'image_focal_y': 50.0,
                        'image_scale': 1.0,
                    },
                )
                created_banners.append(banner)

        _invalidate_hero_and_bump_version()
        _log_admin_action(
            request,
            admin_user,
            action='AUTO_SELECT_SHARP_HERO_BANNERS',
            target_model='HeroBannerItem',
            details=f"Auto selected {len(created_banners)} sharpest movies for Hero Banner",
        )
        resp = Response(HeroBannerItemSerializer(created_banners, many=True, context={'request': request, 'is_admin': True}).data, status=status.HTTP_201_CREATED)
        resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp

    # Nếu truyền movie_id đã tồn tại trong HeroBannerItem, cập nhật slide đó thay vì tạo trùng lặp
    movie_id_val = data.get('movie_id') or data.get('movie')
    if isinstance(movie_id_val, dict):
        movie_id_val = movie_id_val.get('_id') or movie_id_val.get('id')

    existing_banner = None
    if movie_id_val:
        try:
            existing_banner = HeroBannerItem.objects.select_related('movie').filter(movie___id=movie_id_val).first()
        except (ValueError, DjangoValidationError):
            existing_banner = None

    if existing_banner is not None:
        if 'is_active' not in data:
            data['is_active'] = True
        if 'is_pinned' not in data:
            data['is_pinned'] = True
        serializer = HeroBannerItemSerializer(existing_banner, data=data, partial=True, context={'request': request, 'is_admin': True})
    else:
        serializer = HeroBannerItemSerializer(data=data, context={'request': request, 'is_admin': True})

    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    banner = serializer.save()
    _invalidate_hero_and_bump_version()
    _log_admin_action(
        request,
        admin_user,
        action='CREATE_HERO_BANNER',
        target_model='HeroBannerItem',
        target_id=str(banner._id),
        details=f"Created/Updated banner: {banner.title}",
    )
    resp = Response(HeroBannerItemSerializer(banner, context={'request': request, 'is_admin': True}).data, status=status.HTTP_201_CREATED)
    resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return resp


@api_view(['GET', 'PUT', 'PATCH', 'DELETE'])
@permission_classes([IsHeroBannerReadOrEditorWrite])
def admin_hero_banner_detail_view(request, banner_id):
    """
    GET / PUT / PATCH / DELETE /api/admin-suite/hero-banners/<str:banner_id>/
    - PUT / PATCH: Cập nhật trực tiếp movie_id (đổi phim tại chỗ), image_url, video_url, subtitle, description, cta_link, focal point, scale, badge, order.
    - DELETE: Xóa slide, tùy chọn exclude_from_auto=true để loại vĩnh viễn phim khỏi đề xuất.
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        banner = HeroBannerItem.objects.select_related('movie').get(_id=banner_id)
    except (HeroBannerItem.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'Slide Hero Banner không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        resp = Response(HeroBannerItemSerializer(banner, context={'request': request, 'is_admin': True}).data)
        resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp

    if request.method == 'DELETE':
        exclude_from_auto = request.query_params.get('exclude_from_auto', 'false').lower() in ('1', 'true', 'yes')
        movie_name = banner.movie.name if banner.movie else banner.title

        old_image_file = banner.custom_image_file
        old_preview_file = banner.preview_file_name

        with transaction.atomic():
            if exclude_from_auto and banner.movie:
                banner.movie.hero_excluded = True
                banner.movie.save(update_fields=['hero_excluded'])

            banner_uuid = str(banner._id)
            banner.delete()

            if old_image_file:
                transaction.on_commit(lambda fname=old_image_file: _safe_delete_banner_image_file(fname))
            if old_preview_file:
                transaction.on_commit(lambda fname=old_preview_file: safe_delete_preview_file(fname))

        _invalidate_hero_and_bump_version()
        _log_admin_action(
            request,
            admin_user,
            action='DELETE_HERO_BANNER',
            target_model='HeroBannerItem',
            target_id=banner_uuid,
            details=f"Deleted banner: {movie_name} (exclude_from_auto={exclude_from_auto})",
        )
        resp = Response({'success': True, 'message': 'Đã xóa slide Hero Banner thành công.'}, status=status.HTTP_200_OK)
        resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp

    # PUT / PATCH
    data = request.data
    old_image_to_delete = None
    # Hỗ trợ đổi movie_id trực tiếp tại slot
    if 'movie_id' in data:
        new_movie_id = data.get('movie_id')
        if new_movie_id:
            try:
                movie = Movie.objects.get(_id=new_movie_id)
                movie_changed = (str(banner.movie_id or '') != str(movie._id))
                banner.movie = movie
                if movie_changed:
                    if not data.get('title'):
                        banner.title = normalize_vietnamese_nfc(movie.name or '')
                    has_explicit_img = any(
                        bool((data.get(k) or '').strip()) if isinstance(data.get(k), str) else bool(data.get(k))
                        for k in ('custom_image_url', 'image_url', 'hero_backdrop_url', 'custom_backdrop')
                    )
                    if not data.get('keep_custom_image') and not has_explicit_img:
                        if banner.custom_image_file:
                            old_image_to_delete = banner.custom_image_file
                        fallback_bg = (
                            getattr(movie, 'hero_backdrop_url', '')
                            or movie.backdrop_url
                            or movie.poster_url
                            or ''
                        )
                        banner.custom_image_url = ""
                        banner.custom_image_file = ""
                        banner.image_url = fallback_bg
                        banner.hero_backdrop_url = fallback_bg
                        banner.custom_backdrop = fallback_bg
            except (Movie.DoesNotExist, ValueError, DjangoValidationError):
                return Response({'detail': f'Bộ phim với ID {new_movie_id} không tồn tại.'}, status=status.HTTP_400_BAD_REQUEST)
        else:
            banner.movie = None

    serializer = HeroBannerItemSerializer(banner, data=data, partial=True, context={'request': request, 'is_admin': True})
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        updated_banner = serializer.save()
        if old_image_to_delete:
            transaction.on_commit(lambda fname=old_image_to_delete: _safe_delete_banner_image_file(fname))
    _invalidate_hero_and_bump_version()
    _log_admin_action(
        request,
        admin_user,
        action='UPDATE_HERO_BANNER',
        target_model='HeroBannerItem',
        target_id=str(updated_banner._id),
        details=f"Updated banner: {updated_banner.title}",
    )
    resp = Response(HeroBannerItemSerializer(updated_banner, context={'request': request, 'is_admin': True}).data)
    resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return resp


@api_view(['POST'])
@permission_classes([IsHeroBannerAdmin])
def admin_pin_or_replace_view(request):
    """
    POST /api/admin-suite/hero-banners/pin-or-replace/
    1-click ghim slot do hệ thống tự bù (auto-uuid) hoặc thay thế bằng phim Admin chọn.
    Body: { "slot_id": "auto-<uuid>" | "<uuid>", "movie_id": "<uuid>", "order": 1 }
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    slot_id = str(request.data.get('slot_id') or '').strip()
    target_movie_id = request.data.get('movie_id')
    try:
        order = int(request.data.get('order', 1))
    except (ValueError, TypeError):
        order = 1

    # Nếu slot_id là dạng tự bù auto-<movie_uuid>
    if slot_id.startswith('auto-'):
        clean_movie_id = target_movie_id or slot_id.replace('auto-', '')
        try:
            movie = Movie.objects.get(_id=clean_movie_id)
        except (Movie.DoesNotExist, ValueError, DjangoValidationError):
            return Response({'detail': 'Bộ phim không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

        raw_badge = request.data.get('badge_text', '')
        badge_val = str(raw_badge or '').strip()
        if badge_val.lower() == 'ghim thủ công':
            badge_val = ''

        pin_bg = getattr(movie, 'hero_backdrop_url', '') or movie.backdrop_url or movie.poster_url or ''
        banner = HeroBannerItem.objects.create(
            movie=movie,
            title=normalize_vietnamese_nfc(movie.name or ''),
            badge_text=badge_val,
            image_url=pin_bg,
            hero_backdrop_url=pin_bg,
            custom_backdrop=pin_bg,
            order=order,
            is_active=True,
            is_pinned=True,
            image_focal_x=_parse_clamped_float(request.data.get('image_focal_x', 50.0), default=50.0, min_val=0.0, max_val=100.0),
            image_focal_y=_parse_clamped_float(request.data.get('image_focal_y', 50.0), default=50.0, min_val=0.0, max_val=100.0),
            image_scale=_parse_clamped_float(request.data.get('image_scale', 1.0), default=1.0, min_val=1.0, max_val=2.2),
        )
        _invalidate_hero_and_bump_version()
        return Response(HeroBannerItemSerializer(banner).data, status=status.HTTP_201_CREATED)

    # Nếu slot_id là UUID của banner có sẵn, thay thế phim
    try:
        banner = HeroBannerItem.objects.get(_id=slot_id)
        if target_movie_id:
            movie = Movie.objects.get(_id=target_movie_id)
            replace_bg = getattr(movie, 'hero_backdrop_url', '') or movie.backdrop_url or movie.poster_url or ''
            banner.movie = movie
            banner.title = normalize_vietnamese_nfc(movie.name or '')
            banner.custom_image_url = ''
            banner.image_url = replace_bg
            banner.hero_backdrop_url = replace_bg
            banner.custom_backdrop = replace_bg
        if 'badge_text' in request.data:
            raw_badge = request.data.get('badge_text', '')
            badge_val = str(raw_badge or '').strip()
            banner.badge_text = '' if badge_val.lower() == 'ghim thủ công' else badge_val
        elif banner.badge_text and 'ghim thủ công' in banner.badge_text.lower():
            banner.badge_text = ''
        banner.is_pinned = True
        banner.save()
        _invalidate_hero_and_bump_version()
        return Response(HeroBannerItemSerializer(banner).data)
    except (HeroBannerItem.DoesNotExist, Movie.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'Không tìm thấy Banner hoặc Phim tương ứng.'}, status=status.HTTP_404_NOT_FOUND)


# ==============================================================================
# 5. UPLOAD & DELETE CUSTOM WEBP IMAGE
# ==============================================================================

@api_view(['POST'])
@permission_classes([IsHeroBannerAdmin])
@parser_classes([MultiPartParser, FormParser, JSONParser])
def admin_upload_banner_image_view(request, banner_id):
    """
    POST /api/admin-suite/hero-banners/<str:banner_id>/upload-image/
    Upload file ảnh hoặc dán URL ảnh chất lượng cao:
    - Zero-Trust check qua Pillow (verify format, strip EXIF).
    - Tự động re-encode chuẩn WebP chất lượng 90 (max width 1920px).
    - Lưu nguyên tử vào media/hero_banners/banner_<uuid>.webp.
    - Xóa file cũ an toàn sau commit.
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        banner = HeroBannerItem.objects.get(_id=banner_id)
    except (HeroBannerItem.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'Slide Hero Banner không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    uploaded_file = request.FILES.get('image') or request.FILES.get('file')
    image_url = (request.data.get('image_url') or '').strip()

    raw_bytes = None
    if uploaded_file:
        try:
            validate_uploaded_image(
                uploaded_file,
                max_bytes=MAX_IMAGE_DOWNLOAD_BYTES,
                allowed_formats=('JPEG', 'PNG', 'WEBP'),
            )
        except DjangoValidationError as exc:
            detail = exc.messages[0] if getattr(exc, 'messages', None) else str(exc)
            return Response({'detail': detail}, status=status.HTTP_400_BAD_REQUEST)
        raw_bytes = uploaded_file.read()
    elif image_url:
        try:
            raw_bytes = _load_image_bytes(image_url)
            validate_image_bytes(
                raw_bytes,
                max_bytes=MAX_IMAGE_DOWNLOAD_BYTES,
                allowed_formats=('JPEG', 'PNG', 'WEBP'),
            )
        except DjangoValidationError as exc:
            detail = exc.messages[0] if getattr(exc, 'messages', None) else str(exc)
            return Response({'detail': detail}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.warning("Upload hero image download failed for %s: %s", image_url, e)
            return Response({'detail': 'Tải ảnh từ URL thất bại.'}, status=status.HTTP_400_BAD_REQUEST)
    else:
        return Response({'detail': 'Vui lòng cung cấp file upload hoặc image_url.'}, status=status.HTTP_400_BAD_REQUEST)

    # Xử lý ảnh bằng Pillow
    try:
        image_stream = io.BytesIO(raw_bytes)
        img = Image.open(image_stream)
        img.verify()

        # Re-open để xử lý sau verify
        image_stream.seek(0)
        img = Image.open(image_stream)

        # Chuyển đổi màu sắc sang RGB nếu có alpha hoặc CMYK
        if img.mode in ('RGBA', 'LA'):
            background = Image.new('RGB', img.size, (13, 14, 18))
            background.paste(img, mask=img.split()[-1])
            img = background
        elif img.mode != 'RGB':
            img = img.convert('RGB')

        orig_w, orig_h = img.size
        # Giới hạn chiều rộng tối đa 3840px (giữ nguyên độ nét 2560/4K)
        if orig_w > 3840:
            target_h = int((3840.0 / orig_w) * orig_h)
            img = img.resize((3840, target_h), Image.LANCZOS)

        # Thư mục lưu trữ
        save_dir = os.path.join(settings.MEDIA_ROOT, 'hero_banners')
        os.makedirs(save_dir, exist_ok=True)

        new_filename = f"hero_{uuid.uuid4().hex}.webp"
        final_path = os.path.join(save_dir, new_filename)
        temp_path = os.path.join(save_dir, f".tmp_{new_filename}")

        # Lưu ảnh WebP chất lượng 90, không chứa metadata EXIF
        img.save(temp_path, format='WEBP', quality=90, method=6)
        os.replace(temp_path, final_path)

        relative_url = _maybe_upload_banner_to_r2(final_path, new_filename, 'image/webp') or f"/media/hero_banners/{new_filename}"
        old_filename = banner.custom_image_file

        with transaction.atomic():
            banner.custom_image_url = relative_url
            banner.custom_image_file = new_filename
            banner.custom_backdrop = relative_url
            banner.hero_backdrop_url = relative_url
            banner.image_url = relative_url
            if banner.movie:
                banner.movie.hero_backdrop_url = relative_url
                banner.movie.save(update_fields=['hero_backdrop_url'])
            if 'image_focal_x' in request.data:
                banner.image_focal_x = _parse_clamped_float(
                    request.data.get('image_focal_x'),
                    default=banner.image_focal_x,
                    min_val=0.0,
                    max_val=100.0,
                )
            if 'image_focal_y' in request.data:
                banner.image_focal_y = _parse_clamped_float(
                    request.data.get('image_focal_y'),
                    default=banner.image_focal_y,
                    min_val=0.0,
                    max_val=100.0,
                )
            if 'image_scale' in request.data:
                banner.image_scale = _parse_clamped_float(
                    request.data.get('image_scale'),
                    default=banner.image_scale,
                    min_val=1.0,
                    max_val=2.2,
                )
            banner.save()

            # Xóa file cũ sau khi commit thành công
            if old_filename and old_filename != new_filename:
                transaction.on_commit(lambda fname=old_filename: (safe_delete_preview_file(fname), _safe_delete_banner_image_file(fname)))

        _invalidate_hero_and_bump_version()
        _log_admin_action(
            request,
            admin_user,
            action='UPLOAD_HERO_IMAGE',
            target_model='HeroBannerItem',
            target_id=str(banner._id),
            details=f"Uploaded custom WebP image: {new_filename}",
        )

        return Response({
            'success': True,
            'custom_image_url': relative_url,
            'url': relative_url,
            'hero_backdrop_url': relative_url,
            'banner': HeroBannerItemSerializer(banner, context={'request': request, 'is_admin': True}).data,
        })

    except Exception as exc:
        logger.error(f"Upload hero image error: {exc}", exc_info=True)
        return Response({'detail': 'Lỗi xử lý hình ảnh.'}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['DELETE'])
@permission_classes([IsHeroBannerAdmin])
def admin_delete_custom_image_view(request, banner_id):
    """
    DELETE /api/admin-suite/hero-banners/<str:banner_id>/custom-image/
    Xóa ảnh tùy chỉnh, khôi phục ảnh gốc của phim và reset focal point về 50/50 scale 1.0.
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        banner = HeroBannerItem.objects.select_related('movie').get(_id=banner_id)
    except (HeroBannerItem.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'Slide Hero Banner không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    old_file = banner.custom_image_file
    fallback_bg = ""
    if banner.movie:
        fallback_bg = (
            getattr(banner.movie, 'hero_backdrop_url', '')
            or banner.movie.backdrop_url
            or banner.movie.poster_url
            or ""
        )
    with transaction.atomic():
        banner.custom_image_url = ""
        banner.custom_image_file = ""
        banner.custom_backdrop = fallback_bg
        banner.hero_backdrop_url = fallback_bg
        banner.image_url = fallback_bg
        banner.image_focal_x = 50.0
        banner.image_focal_y = 50.0
        banner.image_scale = 1.0
        banner.save()

        if old_file:
            transaction.on_commit(lambda fname=old_file: (safe_delete_preview_file(fname), _safe_delete_banner_image_file(fname)))

    _invalidate_hero_and_bump_version()
    _log_admin_action(
        request,
        admin_user,
        action='DELETE_CUSTOM_HERO_IMAGE',
        target_model='HeroBannerItem',
        target_id=str(banner._id),
        details=f"Reset custom image for banner {banner._id}",
    )
    return Response({
        'success': True,
        'message': 'Đã xóa ảnh tùy chỉnh và khôi phục ảnh gốc của phim.',
        'banner': HeroBannerItemSerializer(banner).data,
    })


# ==============================================================================
# 6. REORDER HERO BANNERS
# ==============================================================================

@api_view(['POST'])
@permission_classes([IsHeroBannerAdmin])
def admin_reorder_banners_view(request):
    """
    POST /api/admin-suite/hero-banners/reorder/
    Lưu thứ tự kéo thả mảng ID: { "order_ids": ["uuid1", "uuid2", ...] }
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    order_ids = request.data.get('order_ids') or request.data.get('ordered_ids') or request.data.get('items') or []
    if not isinstance(order_ids, list):
        return Response({'detail': 'order_ids phải là mảng danh sách ID.'}, status=status.HTTP_400_BAD_REQUEST)

    valid_order_updates = []
    for index, item_id in enumerate(order_ids):
        clean_id = str(item_id).strip()
        if not clean_id or clean_id.startswith('auto-'):
            continue
        try:
            valid_order_updates.append((uuid.UUID(clean_id), index + 1))
        except (ValueError, TypeError):
            continue

    with transaction.atomic():
        for parsed_uuid, order_val in valid_order_updates:
            HeroBannerItem.objects.filter(_id=parsed_uuid).update(order=order_val)

    _invalidate_hero_and_bump_version()
    _log_admin_action(
        request,
        admin_user,
        action='REORDER_HERO_BANNERS',
        target_model='HeroBannerItem',
        details=f"Reordered {len(order_ids)} banners",
    )
    return Response({'success': True, 'message': 'Đã cập nhật thứ tự banner thành công.'})


def _download_image_bytes_secure(source_image_url: str) -> bytes:
    """Tải ảnh an toàn chống SSRF (kể cả 301/302 redirect bypass) với timeout=10s và tối đa 15MB."""
    src = (source_image_url or '').strip()
    if not src:
        raise serializers.ValidationError("source_image_url không được để trống.")

    if src.startswith('/media/'):
        return _load_image_bytes(src)

    try:
        from core.services.security import ssrf_safe_fetch
        content_bytes, _ = ssrf_safe_fetch(
            src,
            timeout=10,
            max_bytes=15 * 1024 * 1024,
            allowed_content_types=('image/webp', 'image/jpeg', 'image/png', 'image/gif')
        )
        return content_bytes
    except serializers.ValidationError:
        raise
    except Exception as exc:
        logger.warning("Download image bytes error for %s: %s", source_image_url, exc)
        raise serializers.ValidationError("Không thể tải ảnh từ URL nguồn.")


@api_view(['POST'])
@permission_classes([IsHeroBannerAdmin])
@parser_classes([MultiPartParser, FormParser, JSONParser])
def admin_crop_and_save_banner_view(request, banner_id):
    """
    POST /api/admin-suite/hero-banners/<str:banner_id>/crop-and-save/
    Cắt ảnh theo tọa độ croppedAreaPixels & aspect_ratio ('16:9', '21:9', '2:3'),
    resize LANCZOS, xóa EXIF, lưu chuẩn WebP (quality=90, method=6) nguyên tử vào
    media/hero_banners/hero_<uuid>.webp và bump config_version.
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        hero_item = HeroBannerItem.objects.get(_id=banner_id)
    except (HeroBannerItem.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'Slide Hero Banner không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    aspect_ratio = str(request.data.get('aspect_ratio') or '16:9').strip()
    if aspect_ratio not in CROP_ASPECT_TARGETS:
        return Response(
            {'detail': f"aspect_ratio không hợp lệ. Chỉ hỗ trợ: {', '.join(CROP_ASPECT_TARGETS.keys())}"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    target_w, target_h = CROP_ASPECT_TARGETS[aspect_ratio]

    raw_crop = request.data.get('croppedAreaPixels')
    if raw_crop is None:
        raw_crop = request.data.get('cropped_area')
    if isinstance(raw_crop, str):
        try:
            raw_crop = json.loads(raw_crop)
        except json.JSONDecodeError:
            return Response({'detail': 'croppedAreaPixels JSON không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    if not isinstance(raw_crop, dict):
        return Response(
            {'detail': 'croppedAreaPixels phải là object gồm x, y, width, height.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        raw_x = float(raw_crop.get('x', 0))
        raw_y = float(raw_crop.get('y', 0))
        raw_w = float(raw_crop.get('width', 0))
        raw_h = float(raw_crop.get('height', 0))
    except (TypeError, ValueError):
        return Response({'detail': 'Tọa độ croppedAreaPixels phải là số hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    if not all(math.isfinite(v) for v in (raw_x, raw_y, raw_w, raw_h)) or raw_w <= 0 or raw_h <= 0:
        return Response({'detail': 'Chiều rộng và chiều cao vùng cắt phải lớn hơn 0.'}, status=status.HTTP_400_BAD_REQUEST)

    uploaded_file = request.FILES.get('image') or request.FILES.get('file')
    source_image_url = (request.data.get('source_image_url') or request.data.get('image_url') or '').strip()

    try:
        if uploaded_file is not None:
            validate_uploaded_image(
                uploaded_file,
                max_bytes=MAX_IMAGE_DOWNLOAD_BYTES,
                allowed_formats=('JPEG', 'PNG', 'WEBP'),
            )
            raw_bytes = uploaded_file.read()
        elif source_image_url:
            raw_bytes = _download_image_bytes_secure(source_image_url)
            validate_image_bytes(
                raw_bytes,
                max_bytes=MAX_IMAGE_DOWNLOAD_BYTES,
                allowed_formats=('JPEG', 'PNG', 'WEBP'),
            )
        else:
            return Response(
                {'detail': 'Vui lòng cung cấp source_image_url hoặc tải lên tệp ảnh (image).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
    except DjangoValidationError as exc:
        detail = exc.messages[0] if getattr(exc, 'messages', None) else str(exc)
        return Response({'detail': detail}, status=status.HTTP_400_BAD_REQUEST)
    except serializers.ValidationError as ve:
        detail_msg = ve.detail[0] if isinstance(ve.detail, list) and ve.detail else str(ve.detail)
        return Response({'detail': detail_msg}, status=status.HTTP_400_BAD_REQUEST)
    except Exception as exc:
        logger.warning("Crop source image download error: %s", exc)
        return Response({'detail': 'Tải ảnh nguồn thất bại.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        Image.MAX_IMAGE_PIXELS = 40_000_000
        image_stream = io.BytesIO(raw_bytes)
        img = Image.open(image_stream)
        img.verify()

        image_stream.seek(0)
        img = Image.open(image_stream)
        img = ImageOps.exif_transpose(img)

        if img.mode in ('RGBA', 'LA', 'P'):
            if img.mode == 'P':
                img = img.convert('RGBA')
            background = Image.new('RGB', img.size, (13, 14, 18))
            background.paste(img, mask=img.split()[-1])
            img = background
        elif img.mode != 'RGB':
            img = img.convert('RGB')

        img_w, img_h = img.size
        if img_w <= 0 or img_h <= 0:
            return Response({'detail': 'Kích thước ảnh nguồn không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

        # Clamp crop box cleanly to image bounds: 0 <= x < img.width, 0 <= y < img.height
        left = max(0, min(int(round(raw_x)), img_w - 1))
        top = max(0, min(int(round(raw_y)), img_h - 1))
        right = max(left + 1, min(int(round(raw_x + raw_w)), img_w))
        bottom = max(top + 1, min(int(round(raw_y + raw_h)), img_h))

        cropped = img.crop((left, top, right, bottom))
        resized = cropped.resize((target_w, target_h), Image.LANCZOS)

        save_dir = os.path.join(settings.MEDIA_ROOT, 'hero_banners')
        os.makedirs(save_dir, exist_ok=True)

        new_filename = f"hero_{uuid.uuid4().hex}.webp"
        final_path = os.path.join(save_dir, new_filename)
        temp_path = os.path.join(save_dir, f".tmp_{new_filename}")

        try:
            # Pillow does not write EXIF unless exif=... is explicitly passed, stripping EXIF cleanly
            resized.save(temp_path, format='WEBP', quality=90, method=6)
            os.replace(temp_path, final_path)
        finally:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass

        version_ts = int(timezone.now().timestamp())
        uploaded_r2_url = _maybe_upload_banner_to_r2(final_path, new_filename, 'image/webp')
        custom_url = uploaded_r2_url or f"/media/hero_banners/{new_filename}?v={version_ts}"
        cropped_area_clamped = {
            'x': left,
            'y': top,
            'width': right - left,
            'height': bottom - top,
        }

        old_filename = hero_item.custom_image_file
        with transaction.atomic():
            existing_crop = dict(hero_item.crop_transform or {}) if isinstance(hero_item.crop_transform, dict) else {}
            hero_item.custom_image_url = custom_url
            hero_item.custom_image_file = new_filename
            hero_item.custom_backdrop = custom_url
            hero_item.hero_backdrop_url = custom_url
            hero_item.image_url = custom_url
            hero_item.image_focal_x = 50.0
            hero_item.image_focal_y = 50.0
            hero_item.image_scale = 1.0
            existing_crop.update({
                'aspect_ratio': aspect_ratio,
                'cropped_area': cropped_area_clamped,
            })
            hero_item.crop_transform = existing_crop
            if hero_item.movie:
                hero_item.movie.hero_backdrop_url = custom_url
                hero_item.movie.save(update_fields=['hero_backdrop_url'])
            hero_item.save()

            if old_filename and old_filename != new_filename:
                transaction.on_commit(lambda fname=old_filename: _safe_delete_banner_image_file(fname))

        _invalidate_hero_and_bump_version()
        _log_admin_action(
            request,
            admin_user,
            action='CROP_SAVE_HERO_IMAGE',
            target_model='HeroBannerItem',
            target_id=str(hero_item._id),
            details=f"Cropped and saved WebP {new_filename} ({aspect_ratio} -> {target_w}x{target_h})",
        )

        return Response({
            'status': 'ok',
            'custom_image_url': custom_url,
            'hero_backdrop_url': custom_url,
            'detail': 'Đã cắt và lưu ảnh Hero thành công!',
            'banner': HeroBannerItemSerializer(hero_item, context={'request': request, 'is_admin': True}).data,
        })
    except Image.DecompressionBombError:
        return Response({'detail': 'Ảnh vượt quá giới hạn pixel an toàn (MAX_IMAGE_PIXELS).'}, status=status.HTTP_400_BAD_REQUEST)
    except Exception as exc:
        logger.error("Crop and save hero image error: %s", exc, exc_info=True)
        return Response({'detail': 'Lỗi xử lý cắt ảnh.'}, status=status.HTTP_400_BAD_REQUEST)


# ==============================================================================
# 5. TMDB & PHIMAPI MEDIA ENRICHMENT & VISUAL GALLERY APIS (ADMIN STUDIO)
# ==============================================================================

@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def admin_get_tmdb_gallery(request, movie_id):
    """
    GET /api/admin/movies/<uuid:movie_id>/tmdb-gallery/
    Trả về danh sách Textless Backdrops (>= 1080p) và Title Logos PNG để Admin chọn trực quan.
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên (Admin).'}, status=status.HTTP_403_FORBIDDEN)

    try:
        movie = Movie.objects.get(_id=movie_id)
    except (Movie.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'Không tìm thấy phim yêu cầu.'}, status=status.HTTP_404_NOT_FOUND)

    from core.services.tmdb_media import TMDBMediaEnricher
    enricher = TMDBMediaEnricher()
    gallery_data = enricher.get_gallery(movie)
    return Response(gallery_data)


@api_view(['POST'])
@permission_classes([IsHeroBannerAdmin])
def admin_enrich_movie_tmdb(request, movie_id):
    """
    POST /api/admin/movies/<uuid:movie_id>/enrich-tmdb/
    Tự động kéo và gán ảnh nét nhất (>= 1080p) + Title Logo PNG trong 1 click.
    """
    admin_user = _check_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên (Admin).'}, status=status.HTTP_403_FORBIDDEN)

    try:
        movie = Movie.objects.get(_id=movie_id)
    except (Movie.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'Không tìm thấy phim yêu cầu.'}, status=status.HTTP_404_NOT_FOUND)

    from core.services.tmdb_media import TMDBMediaEnricher
    enricher = TMDBMediaEnricher()
    result = enricher.enrich_movie(movie, force=True)

    _invalidate_movie_cache(str(movie._id), movie.slug, bump_version=False)
    _invalidate_hero_and_bump_version()

    _log_admin_action(
        request,
        admin_user,
        action='ENRICH_MOVIE_MEDIA',
        target_model='Movie',
        target_id=str(movie._id),
        details=f"Auto enriched media from KKPhim/TMDB: hero={result.get('hero_backdrop_url')}, logo={result.get('title_logo_url')}",
    )

    return Response(result)


def _get_or_create_hero_item_by_id(item_id):
    """Resolve a HeroBannerItem by its _id or auto-create one when given a Movie _id."""
    try:
        return HeroBannerItem.objects.select_related('movie').get(_id=item_id)
    except (HeroBannerItem.DoesNotExist, ValueError, TypeError, DjangoValidationError):
        pass

    try:
        target_movie = Movie.objects.get(_id=item_id)
    except (Movie.DoesNotExist, ValueError, TypeError, DjangoValidationError):
        return None

    hero_item = HeroBannerItem.objects.select_related('movie').filter(movie=target_movie).first()
    if hero_item is not None:
        return hero_item

    max_order = HeroBannerItem.objects.aggregate(m=Max('order'))['m'] or 0
    fallback_bg = (
        getattr(target_movie, 'hero_backdrop_url', '')
        or target_movie.backdrop_url
        or target_movie.poster_url
        or target_movie.thumb_url
        or ''
    )
    return HeroBannerItem.objects.create(
        movie=target_movie,
        title=normalize_vietnamese_nfc(target_movie.name or ''),
        description=normalize_vietnamese_nfc(target_movie.description or ''),
        image_url=fallback_bg,
        hero_backdrop_url=fallback_bg,
        custom_backdrop=fallback_bg,
        title_logo_url=getattr(target_movie, 'title_logo_url', '') or '',
        hero_focal_x=int(getattr(target_movie, 'hero_focal_x', 50) or 50),
        hero_focal_y=int(getattr(target_movie, 'hero_focal_y', 20) or 20),
        order=max_order + 1,
        is_active=True,
        is_pinned=True,
    )


@api_view(['PATCH'])
@permission_classes([IsEditorOrAbove])
def admin_update_hero_media(request, item_id):
    """
    PATCH /api/admin/hero-banners/<uuid:item_id>/media/
    Cập nhật hình ảnh, mobile backdrop, title logo, focal point và video source cho banner
    sau khi kiểm duyệt nghiêm ngặt qua HeroMediaUpdateSerializer.
    """
    admin_user = _check_admin(request, require_editor=True)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    hero_item = _get_or_create_hero_item_by_id(item_id)
    if hero_item is None:
        return Response({'detail': 'Không tìm thấy Hero Banner yêu cầu.'}, status=status.HTTP_404_NOT_FOUND)

    raw_data = dict(request.data) if isinstance(request.data, dict) else {}
    # Normalize frontend aliases into HeroMediaUpdateSerializer fields
    normalized = dict(raw_data)
    if 'title_logo_url' in raw_data and 'hero_logo_url' not in normalized:
        normalized['hero_logo_url'] = raw_data.get('title_logo_url')
    if 'hero_focal_x' in raw_data and 'focal_x' not in normalized:
        normalized['focal_x'] = raw_data.get('hero_focal_x')
    if 'hero_focal_y' in raw_data and 'focal_y' not in normalized:
        normalized['focal_y'] = raw_data.get('hero_focal_y')

    serializer = HeroMediaUpdateSerializer(data=normalized)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    v = serializer.validated_data

    updated_hero_fields = []
    updated_movie_fields = []

    if 'hero_backdrop_url' in v or 'image_url' in v:
        url_val = v.get('image_url') if 'image_url' in v else v.get('hero_backdrop_url')
        url_val = url_val or ''
        hero_item.hero_backdrop_url = url_val
        hero_item.custom_backdrop = url_val
        hero_item.image_url = url_val
        updated_hero_fields.extend(['hero_backdrop_url', 'custom_backdrop', 'image_url'])
        if not url_val or (url_val.lower().startswith(('http://', 'https://')) and not url_val.startswith('/media/hero_banners/')):
            hero_item.custom_image_url = ""
            updated_hero_fields.append('custom_image_url')
        if hero_item.movie:
            hero_item.movie.hero_backdrop_url = url_val
            updated_movie_fields.append('hero_backdrop_url')

    if 'hero_mobile_backdrop_url' in v or 'mobile_backdrop_url' in v:
        mob_val = (
            v.get('hero_mobile_backdrop_url')
            if 'hero_mobile_backdrop_url' in v
            else v.get('mobile_backdrop_url')
        ) or ''
        if hasattr(hero_item, 'hero_mobile_backdrop_url'):
            hero_item.hero_mobile_backdrop_url = mob_val
            updated_hero_fields.append('hero_mobile_backdrop_url')
        ct = dict(hero_item.crop_transform or {}) if isinstance(hero_item.crop_transform, dict) else {}
        ct['hero_mobile_backdrop_url'] = mob_val
        ct['mobile_backdrop_url'] = mob_val
        hero_item.crop_transform = ct
        updated_hero_fields.append('crop_transform')

    if 'hero_tv_backdrop_url' in v or 'tv_backdrop_url' in v:
        tv_val = (
            v.get('hero_tv_backdrop_url')
            if 'hero_tv_backdrop_url' in v
            else v.get('tv_backdrop_url')
        ) or ''
        if hasattr(hero_item, 'hero_tv_backdrop_url'):
            hero_item.hero_tv_backdrop_url = tv_val
            updated_hero_fields.append('hero_tv_backdrop_url')
        ct = dict(hero_item.crop_transform or {}) if isinstance(hero_item.crop_transform, dict) else {}
        ct['hero_tv_backdrop_url'] = tv_val
        ct['tv_backdrop_url'] = tv_val
        hero_item.crop_transform = ct
        updated_hero_fields.append('crop_transform')

    if 'hero_logo_url' in v:
        logo_val = v.get('hero_logo_url') or ''
        hero_item.title_logo_url = logo_val
        updated_hero_fields.append('title_logo_url')
        if hero_item.movie:
            hero_item.movie.title_logo_url = logo_val
            updated_movie_fields.append('title_logo_url')

    if 'title_logo_x' in v:
        hero_item.title_logo_x = float(v['title_logo_x'])
        updated_hero_fields.append('title_logo_x')
    if 'title_logo_y' in v:
        hero_item.title_logo_y = float(v['title_logo_y'])
        updated_hero_fields.append('title_logo_y')
    if 'title_logo_scale' in v:
        hero_item.title_logo_scale = float(v['title_logo_scale'])
        updated_hero_fields.append('title_logo_scale')

    if 'focal_x' in v or 'focal_point_x' in v:
        raw_fx = v.get('focal_x') if 'focal_x' in v else v.get('focal_point_x')
        fx = max(0, min(100, int(round(float(raw_fx)))))
        hero_item.hero_focal_x = fx
        hero_item.image_focal_x = float(fx)
        updated_hero_fields.extend(['hero_focal_x', 'image_focal_x'])
        if hero_item.movie:
            hero_item.movie.hero_focal_x = fx
            updated_movie_fields.append('hero_focal_x')

    if 'focal_y' in v or 'focal_point_y' in v:
        raw_fy = v.get('focal_y') if 'focal_y' in v else v.get('focal_point_y')
        fy = max(0, min(100, int(round(float(raw_fy)))))
        hero_item.hero_focal_y = fy
        hero_item.image_focal_y = float(fy)
        updated_hero_fields.extend(['hero_focal_y', 'image_focal_y'])
        if hero_item.movie:
            hero_item.movie.hero_focal_y = fy
            updated_movie_fields.append('hero_focal_y')

    if 'hero_video_source_url' in v:
        raw_source = (v.get('hero_video_source_url') or '').strip()
        if raw_source:
            from core.services.hero_video_pipeline import extract_safe_youtube_id
            try:
                extract_safe_youtube_id(raw_source)
            except ValueError as ve:
                return Response({'detail': f'URL YouTube không hợp lệ: {ve}'}, status=status.HTTP_400_BAD_REQUEST)
        if hero_item.hero_video_source_url != raw_source:
            hero_item.hero_video_source_url = raw_source
            hero_item.hero_video_status = 'READY' if raw_source else 'NONE'
            hero_item.hero_video_error = ''
            hero_item.hero_video_updated_at = timezone.now()
            updated_hero_fields.extend(['hero_video_source_url', 'hero_video_status', 'hero_video_error', 'hero_video_updated_at'])

    if 'hero_video_clip_start' in v:
        hero_item.hero_video_clip_start = max(0, int(round(float(v['hero_video_clip_start']))))
        updated_hero_fields.append('hero_video_clip_start')

    if 'hero_video_clip_length' in v:
        hero_item.hero_video_clip_length = max(10, min(60, int(round(float(v['hero_video_clip_length'])))))
        updated_hero_fields.append('hero_video_clip_length')

    if 'title' in v:
        hero_item.title = v['title']
        updated_hero_fields.append('title')
    if 'description' in v:
        hero_item.description = v['description']
        updated_hero_fields.append('description')
    if 'badge' in v:
        hero_item.badge_text = v['badge']
        updated_hero_fields.append('badge_text')
    if 'cta_url' in v:
        hero_item.cta_link = v['cta_url']
        updated_hero_fields.append('cta_link')
    if 'video_url' in v or 'preview_video_url' in v:
        vid = v.get('preview_video_url') if 'preview_video_url' in v else v.get('video_url')
        hero_item.preview_video_url = vid or ''
        hero_item.video_url = vid or ''
        updated_hero_fields.extend(['preview_video_url', 'video_url'])
    if 'is_active' in v:
        hero_item.is_active = bool(v['is_active'])
        updated_hero_fields.append('is_active')

    if updated_hero_fields:
        hero_item.save(update_fields=list(dict.fromkeys(updated_hero_fields)))

    if updated_movie_fields and hero_item.movie:
        hero_item.movie.save(update_fields=list(dict.fromkeys(updated_movie_fields)))
        _invalidate_movie_cache(str(hero_item.movie._id), hero_item.movie.slug, bump_version=False)

    _invalidate_hero_and_bump_version()

    _log_admin_action(
        request,
        admin_user,
        action='UPDATE_HERO_MEDIA',
        target_model='HeroBannerItem',
        target_id=str(hero_item._id),
        details=f"Updated hero media: focal=({hero_item.hero_focal_x}%, {hero_item.hero_focal_y}%), backdrop={hero_item.hero_backdrop_url[:60]}",
    )

    banner_data = HeroBannerItemSerializer(hero_item, context={'request': request, 'is_admin': True}).data
    mob_url = _extract_mobile_backdrop_url(hero_item)
    tv_url = _extract_tv_backdrop_url(hero_item)
    banner_data['hero_mobile_backdrop_url'] = mob_url
    banner_data['mobile_backdrop_url'] = mob_url
    banner_data['hero_tv_backdrop_url'] = tv_url

    resp = Response({
        'status': 'ok',
        'detail': 'Cập nhật hình ảnh Hero Banner thành công!',
        'hero_mobile_backdrop_url': mob_url,
        'mobile_backdrop_url': mob_url,
        'hero_tv_backdrop_url': tv_url,
        'banner': banner_data,
    })
    resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return resp


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
@parser_classes([MultiPartParser, FormParser])
def admin_upload_hero_custom_media(request, item_id):
    """
    POST /api/admin/hero-banners/<uuid:item_id>/upload-custom/
    Tải lên ảnh Backdrop Desktop, Mobile Backdrop (độc lập, KHÔNG ghi đè desktop) hoặc Title Logo PNG.
    """
    admin_user = _check_admin(request, require_editor=True)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    hero_item = _get_or_create_hero_item_by_id(item_id)
    if hero_item is None:
        return Response({'detail': 'Không tìm thấy Hero Banner yêu cầu.'}, status=status.HTTP_404_NOT_FOUND)

    uploaded_file = request.FILES.get('file')
    if not uploaded_file:
        return Response({'detail': 'Vui lòng chọn file ảnh để tải lên.'}, status=status.HTTP_400_BAD_REQUEST)

    MAX_SIZE = 10 * 1024 * 1024
    if uploaded_file.size > MAX_SIZE:
        return Response({'detail': 'Dung lượng file vượt quá giới hạn tối đa 10MB.'}, status=status.HTTP_400_BAD_REQUEST)

    raw_kind = str(request.data.get('media_kind') or 'backdrop').strip().lower()
    raw_target = str(request.data.get('target') or '').strip().lower()
    raw_target_field = str(request.data.get('target_field') or '').strip().lower()
    is_tv_target = (
        raw_kind == 'tv_backdrop'
        or raw_target == 'tv_backdrop'
        or raw_target_field in ('hero_tv_backdrop_url', 'tv_backdrop_url')
    )
    if is_tv_target:
        media_kind = 'tv_backdrop'
    elif raw_kind == 'logo':
        media_kind = 'logo'
    else:
        media_kind = 'backdrop'

    file_bytes = uploaded_file.read()
    try:
        img_probe = Image.open(io.BytesIO(file_bytes))
        img_probe.verify()
        detected_format = (img_probe.format or '').upper()
    except Exception as e:
        logger.warning("Invalid image upload attempt: %s", e)
        return Response({'detail': 'File tải lên bị hỏng hoặc không phải là file ảnh hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    if detected_format not in ('JPEG', 'PNG', 'WEBP'):
        return Response({'detail': f'Định dạng ảnh {detected_format} không được hỗ trợ (chỉ chấp nhận JPEG, PNG, WEBP).'}, status=status.HTTP_400_BAD_REQUEST)

    if media_kind == 'logo' and detected_format != 'PNG':
        return Response({'detail': 'Title Logo bắt buộc phải là file PNG có nền trong suốt.'}, status=status.HTTP_400_BAD_REQUEST)

    img_real = Image.open(io.BytesIO(file_bytes))
    target_dir = Path(settings.MEDIA_ROOT) / 'hero_banners'
    target_dir.mkdir(parents=True, exist_ok=True)

    random_id = uuid.uuid4().hex[:16]
    timestamp = int(timezone.now().timestamp())

    if media_kind == 'logo':
        filename = f"logo_{random_id}_{timestamp}.png"
        filepath = target_dir / filename
        img_real.save(filepath, format='PNG', optimize=True)
        public_url = _maybe_upload_banner_to_r2(str(filepath), filename, 'image/png') or f"/media/hero_banners/{filename}"
        hero_item.title_logo_url = public_url
        if hero_item.movie:
            hero_item.movie.title_logo_url = public_url
            hero_item.movie.save(update_fields=['title_logo_url'])
        hero_item.save(update_fields=['title_logo_url'])
    elif media_kind == 'tv_backdrop':
        # STRICTLY update ONLY TV backdrop storage — NEVER touch desktop hero_backdrop_url!
        filename = f"tv_backdrop_{random_id}_{timestamp}.webp"
        filepath = target_dir / filename
        if img_real.mode in ('RGBA', 'LA'):
            bg = Image.new('RGB', img_real.size, (17, 17, 17))
            bg.paste(img_real, mask=img_real.split()[-1])
            bg.save(filepath, format='WEBP', quality=90, method=6)
        else:
            img_real.convert('RGB').save(filepath, format='WEBP', quality=90, method=6)
        public_url = _maybe_upload_banner_to_r2(str(filepath), filename, 'image/webp') or f"/media/hero_banners/{filename}"
        update_cols = ['crop_transform']
        if hasattr(hero_item, 'hero_tv_backdrop_url'):
            hero_item.hero_tv_backdrop_url = public_url
            update_cols.append('hero_tv_backdrop_url')
        ct = dict(hero_item.crop_transform or {}) if isinstance(hero_item.crop_transform, dict) else {}
        ct['hero_tv_backdrop_url'] = public_url
        ct['tv_backdrop_url'] = public_url
        hero_item.crop_transform = ct
        hero_item.save(update_fields=update_cols)
    else:
        filename = f"backdrop_{random_id}_{timestamp}.webp"
        filepath = target_dir / filename
        if img_real.mode in ('RGBA', 'LA'):
            bg = Image.new('RGB', img_real.size, (17, 17, 17))
            bg.paste(img_real, mask=img_real.split()[-1])
            bg.save(filepath, format='WEBP', quality=90, method=6)
        else:
            img_real.convert('RGB').save(filepath, format='WEBP', quality=90, method=6)
        public_url = _maybe_upload_banner_to_r2(str(filepath), filename, 'image/webp') or f"/media/hero_banners/{filename}"
        hero_item.hero_backdrop_url = public_url
        hero_item.custom_backdrop = public_url
        hero_item.image_url = public_url
        hero_item.custom_image_url = public_url
        hero_item.custom_image_file = filename
        if hero_item.movie:
            hero_item.movie.hero_backdrop_url = public_url
            hero_item.movie.save(update_fields=['hero_backdrop_url'])
        hero_item.save(update_fields=[
            'hero_backdrop_url', 'custom_backdrop', 'image_url',
            'custom_image_url', 'custom_image_file',
        ])

    _invalidate_hero_and_bump_version()

    _log_admin_action(
        request,
        admin_user,
        action='UPLOAD_HERO_MEDIA',
        target_model='HeroBannerItem',
        target_id=str(hero_item._id),
        details=f"Uploaded custom {media_kind} -> {public_url}",
    )

    banner_data = HeroBannerItemSerializer(hero_item, context={'request': request, 'is_admin': True}).data
    resp_payload = {
        'status': 'ok',
        'media_kind': media_kind,
        'url': public_url,
        'hero_backdrop_url': hero_item.hero_backdrop_url,
        'detail': f'Đã tải lên {media_kind} thành công!',
        'banner': banner_data,
    }
    resp = Response(resp_payload)
    resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return resp


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
@parser_classes([MultiPartParser, FormParser])
def admin_upload_hero_banner_video_view(request, banner_id=None, item_id=None):
    """
    POST /api/admin/hero-banners/<str:banner_id>/upload-video/
    POST /api/admin-suite/hero-banners/<str:banner_id>/upload-video/
    Direct hero banner video upload API with zero-trust validation and instant READY status.
    """
    admin_user = _check_admin(request, require_editor=True)
    if not admin_user:
        admin_user = _get_authenticated_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên / Biên tập viên.'}, status=status.HTTP_403_FORBIDDEN)

    target_id = banner_id or item_id
    if not target_id:
        return Response({'detail': 'Thiếu ID của Hero Banner.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        try:
            banner_uuid = uuid.UUID(str(target_id).strip())
            hero_item = HeroBannerItem.objects.select_related('movie').get(_id=banner_uuid)
        except (ValueError, TypeError):
            hero_item = HeroBannerItem.objects.select_related('movie').get(
                Q(movie__slug=target_id) | Q(title=target_id)
            )
    except (HeroBannerItem.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'Không tìm thấy Hero Banner yêu cầu.'}, status=status.HTTP_404_NOT_FOUND)

    uploaded_file = request.FILES.get('video') or request.FILES.get('file')
    if not uploaded_file:
        return Response({'detail': 'Vui lòng chọn file video để tải lên (tham số "video" hoặc "file").'}, status=status.HTTP_400_BAD_REQUEST)

    # 1. Validate file size (up to 200MB)
    MAX_VIDEO_SIZE = 200 * 1024 * 1024  # 200MB
    if uploaded_file.size > MAX_VIDEO_SIZE:
        return Response({'detail': 'Dung lượng file video vượt quá giới hạn tối đa 200MB.'}, status=status.HTTP_400_BAD_REQUEST)

    # 2. Validate file extension (.mp4, .webm, .mov, .mkv)
    orig_name = os.path.basename(str(getattr(uploaded_file, 'name', '') or ''))
    ext = os.path.splitext(orig_name)[1].lower()
    allowed_exts = ('.mp4', '.webm', '.mov', '.mkv')
    if ext not in allowed_exts:
        return Response({
            'detail': f"Định dạng video '{ext}' không được hỗ trợ. Chỉ chấp nhận các định dạng: .mp4, .webm, .mov, .mkv."
        }, status=status.HTTP_400_BAD_REQUEST)

    # 3. Validate MIME type (video/*)
    content_type = (getattr(uploaded_file, 'content_type', '') or '').lower()
    if content_type and not content_type.startswith('video/'):
        return Response({
            'detail': f"MIME type '{content_type}' không hợp lệ. Chỉ chấp nhận định dạng video/*."
        }, status=status.HTTP_400_BAD_REQUEST)

    # 4. Storage under media/uploads/hero_videos/<uuid>_<safe_filename>
    target_dir = Path(settings.MEDIA_ROOT) / 'uploads' / 'hero_videos'
    target_dir.mkdir(parents=True, exist_ok=True)

    file_uuid = uuid.uuid4().hex
    raw_stem = os.path.splitext(orig_name)[0]
    safe_stem = re.sub(r'[^a-zA-Z0-9_-]', '_', raw_stem)[:60].strip('_') or 'video'
    filename = f"{file_uuid}_{safe_stem}{ext}"
    filepath = target_dir / filename

    with open(filepath, 'wb') as dst:
        for chunk in uploaded_file.chunks():
            dst.write(chunk)

    relative_url = f"/media/uploads/hero_videos/{filename}"

    # 5. Update banner attributes
    now_ts = timezone.now()
    hero_item.hero_video_source_url = relative_url
    hero_item.hero_video_desktop_url = relative_url
    hero_item.hero_video_mobile_url = relative_url
    hero_item.hero_video_status = 'READY'
    hero_item.video_url = relative_url
    hero_item.hero_video_error = ''
    hero_item.hero_video_updated_at = now_ts
    hero_item.save(update_fields=[
        'hero_video_source_url',
        'hero_video_desktop_url',
        'hero_video_mobile_url',
        'hero_video_status',
        'video_url',
        'hero_video_error',
        'hero_video_updated_at',
    ])

    # 6. Invalidate hero caches & bump version
    _invalidate_hero_and_bump_version()

    _log_admin_action(
        request,
        admin_user,
        action='UPLOAD_HERO_BANNER_VIDEO',
        target_model='HeroBannerItem',
        target_id=str(hero_item._id),
        details=f"Uploaded direct hero banner video {filename} -> {relative_url}",
    )

    banner_data = HeroBannerItemSerializer(hero_item, context={'request': request, 'is_admin': True}).data

    resp_payload = {
        'status': 'success',
        'video_url': relative_url,
        'banner': banner_data,
    }
    resp = Response(resp_payload, status=status.HTTP_200_OK)
    resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return resp


# Backward-compatible alias
admin_upload_hero_video_view = admin_upload_hero_banner_video_view


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def admin_rebuild_hero_video_view(request, banner_id=None, item_id=None):
    """
    POST /api/admin/hero-banners/<id>/rebuild-video/ or /api/admin-suite/hero-banners/<id>/rebuild-video/
    Đưa video trailer của Hero Banner vào hàng đợi Celery (`build_hero_video_r2_task`)
    và trả về 202 Accepted ngay lập tức (không bao giờ chạy yt-dlp/ffmpeg đồng bộ).
    """
    admin_user = _check_admin(request, require_editor=True)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    target_id = item_id or banner_id
    try:
        hero_item = HeroBannerItem.objects.select_related('movie').get(_id=target_id)
    except (HeroBannerItem.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'Không tìm thấy Hero Banner yêu cầu.'}, status=status.HTTP_404_NOT_FOUND)

    data = request.data or {}
    source_url = (data.get('hero_video_source_url') or data.get('source_url') or hero_item.hero_video_source_url or '').strip()
    if not source_url and hero_item.movie and hero_item.movie.trailer_url:
        source_url = hero_item.movie.trailer_url.strip()

    if not source_url:
        return Response(
            {'detail': 'Hero Banner chưa có URL trailer YouTube. Vui lòng nhập link YouTube hợp lệ.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    from core.services.hero_video_pipeline import extract_safe_youtube_id
    try:
        extract_safe_youtube_id(source_url)
    except ValueError as exc:
        return Response({'detail': f'URL YouTube không hợp lệ: {exc}'}, status=status.HTTP_400_BAD_REQUEST)

    if 'hero_video_clip_start' in data or 'clip_start' in data:
        try:
            cs = max(0, int(data.get('hero_video_clip_start', data.get('clip_start'))))
            hero_item.hero_video_clip_start = cs
        except (ValueError, TypeError):
            pass

    if 'hero_video_clip_length' in data or 'clip_length' in data:
        try:
            cl = max(10, min(60, int(data.get('hero_video_clip_length', data.get('clip_length')))))
            hero_item.hero_video_clip_length = cl
        except (ValueError, TypeError):
            pass

    hero_item.hero_video_source_url = source_url
    hero_item.hero_video_status = 'PENDING'
    hero_item.hero_video_error = ''
    hero_item.hero_video_updated_at = timezone.now()
    hero_item.save(update_fields=[
        'hero_video_source_url',
        'hero_video_status',
        'hero_video_error',
        'hero_video_updated_at',
        'hero_video_clip_start',
        'hero_video_clip_length',
    ])

    force_rebuild = bool(data.get('force', True))
    task_id = None
    try:
        async_res = build_hero_video_r2_task.delay(str(hero_item._id), force=force_rebuild)
        task_id = getattr(async_res, 'id', None)
    except Exception as exc:
        logger.warning("Celery build_hero_video_r2_task.delay failed for %s: %s", hero_item._id, exc)

    _invalidate_hero_and_bump_version()
    _log_admin_action(
        request,
        admin_user,
        action='REBUILD_HERO_VIDEO',
        target_model='HeroBannerItem',
        target_id=str(hero_item._id),
        details=f"Queued async R2 video rebuild (task_id={task_id}) for: {hero_item.title or (hero_item.movie.name if hero_item.movie else 'N/A')}",
    )

    resp = Response({
        'status': 'queued',
        'success': True,
        'task_id': str(task_id) if task_id else None,
        'message': 'Đã đưa tác vụ tạo video Hero MP4 R2 vào hàng đợi xử lý nền.',
        'hero_video_status': 'PENDING',
        'banner': HeroBannerItemSerializer(hero_item).data,
    }, status=status.HTTP_202_ACCEPTED)
    resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return resp


HeroBannerUploadBackdropView = admin_upload_banner_image_view
HeroBannerCropBackdropView = admin_crop_and_save_banner_view


