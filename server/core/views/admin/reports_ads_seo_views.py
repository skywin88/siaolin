import logging

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers as drf_serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core.models import Advertisement, BrokenReport, Movie, SystemSetting
from core.permissions import (
    ALL_ADMIN_ROLES,
    SUPERADMIN_ONLY_ROLES,
    IsAdminOrSuperAdmin,
    IsModeratorOrAbove,
    IsSuperAdmin,
)
from core.serializers import AdvertisementSerializer, MovieDetailSerializer
from core.tasks import auto_heal_report_task
from core.write_serializers import (
    AdminReportResolveSerializer,
    AdvertisementAdminWriteSerializer,
    validate_safe_http_or_local_url,
)

from ._shared import (
    _facade_attr,
    _get_authenticated_admin,
    _get_superadmin_or_admin_user,
    _invalidate_ads_cache,
    _invalidate_movie_cache,
    _invalidate_site_settings_cache,
    _log_admin_action,
    _parse_uuid_list_safe,
    _parse_uuid_safe,
)

logger = logging.getLogger('core.views.admin_suite_views')


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getReportsList(request):
    """Danh sách vé báo lỗi tập phim."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    status_filter = request.GET.get('status')
    issue_type = request.GET.get('issue_type')
    search_q = request.GET.get('q', '').strip()

    qs = BrokenReport.objects.select_related('movie', 'episode')
    if status_filter:
        qs = qs.filter(status=status_filter)
    if issue_type and issue_type != 'all':
        qs = qs.filter(issue_type=issue_type)
    if search_q:
        qs = qs.filter(
            Q(movie__name__icontains=search_q)
            | Q(description__icontains=search_q)
            | Q(reported_server__icontains=search_q)
            | Q(ip_address__icontains=search_q)
        )

    try:
        page = max(1, int(request.GET.get('page', 1)))
        page_size = min(100, max(1, int(request.GET.get('page_size', 25))))
    except ValueError:
        page, page_size = 1, 25

    total = qs.count()
    start = (page - 1) * page_size
    reports_slice = qs.order_by('-createdAt')[start:start + page_size]

    data = [{
        '_id': str(r._id),
        'movie_id': str(r.movie._id),
        'movie_name': r.movie.name,
        'episode_id': str(r.episode._id) if r.episode else None,
        'episode_name': r.episode.name if r.episode else 'Phim Lẻ',
        'season': r.episode.season if r.episode else 1,
        'episode_number': r.episode.number if r.episode else 1,
        'source_id': str(r.episode._id) if r.episode else None,
        'current_url': r.episode.url if r.episode else r.movie.url,
        'issue_type': r.issue_type,
        'issue_type_display': r.get_issue_type_display(),
        'description': r.description or '',
        'reported_server': r.reported_server or '',
        'status': r.status,
        'admin_note': r.admin_note or '',
        'ip_address': r.ip_address or '',
        'createdAt': r.createdAt.isoformat(),
        'resolvedAt': r.resolvedAt.isoformat() if r.resolvedAt else None,
    } for r in reports_slice]

    counts = {
        'pending': BrokenReport.objects.filter(status='pending').count(),
        'in_progress': BrokenReport.objects.filter(status='in_progress').count(),
        'resolved': BrokenReport.objects.filter(status='resolved').count(),
        'ignored': BrokenReport.objects.filter(status='ignored').count(),
    }

    pages = (total + page_size - 1) // page_size if total > 0 else 1
    return Response({'results': data, 'page': page, 'pages': pages, 'total': total, 'counts': counts})


@api_view(['POST'])
@permission_classes([IsModeratorOrAbove])
def resolveReport(request, pk):
    """Cập nhật trạng thái vé báo lỗi qua AdminReportResolveSerializer và tùy chọn thay link an toàn."""
    user = _get_authenticated_admin(request, allowed_roles=ALL_ADMIN_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã báo cáo không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        report = BrokenReport.objects.get(_id=uid)
    except BrokenReport.DoesNotExist:
        return Response({'detail': 'Báo cáo không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    data = request.data if isinstance(request.data, dict) else {}
    ser = AdminReportResolveSerializer(data=data)
    if not ser.is_valid():
        return Response({'detail': 'Dữ liệu xử lý báo cáo không hợp lệ.', 'errors': ser.errors}, status=status.HTTP_400_BAD_REQUEST)

    new_status = ser.validated_data.get('status', 'resolved')
    admin_note = ser.validated_data.get('admin_note')
    raw_new_url = str(data.get('new_url') or '').strip()
    new_url = ''
    if raw_new_url:
        try:
            new_url = validate_safe_http_or_local_url(raw_new_url, allow_relative=True)
        except drf_serializers.ValidationError as exc:
            return Response(
                {'detail': str(exc.detail[0] if isinstance(exc.detail, list) else exc.detail)},
                status=status.HTTP_400_BAD_REQUEST,
            )

    report.status = new_status
    if 'admin_note' in data and admin_note is not None:
        report.admin_note = admin_note
    if new_status == 'resolved':
        report.resolvedAt = timezone.now()

    if new_url and report.episode:
        report.episode.url = new_url
        if 'm3u8' in new_url.lower():
            report.episode.hls_url = new_url
            report.episode.raw_m3u8_url = new_url
            report.episode.stream_type = 'hls'
        report.episode.is_broken = False
        report.episode.is_manual = True
        report.episode.save()

    report.save()
    if report.movie:
        _invalidate_movie_cache(str(report.movie._id), report.movie.slug)
    _log_admin_action(request, user, 'resolve_report', 'BrokenReport', str(pk), f'Trạng thái: {new_status}')
    return Response({'detail': 'Đã xử lý vé báo lỗi thành công!'})


@api_view(['POST'])
@permission_classes([IsModeratorOrAbove])
def autoHealReport(request, pk):
    """
    1-Click Auto-healing Re-crawl bất đồng bộ qua Celery (`auto_heal_report_task.delay`) -> 202 Accepted.
    """
    user = _get_authenticated_admin(request, allowed_roles=ALL_ADMIN_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã báo cáo không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        report = BrokenReport.objects.select_related('movie', 'episode').get(_id=uid)
    except BrokenReport.DoesNotExist:
        return Response({'detail': 'Báo cáo không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    movie = report.movie
    if not movie or not movie.slug:
        return Response({'detail': 'Không thể re-crawl: Phim không có slug định danh.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        heal_task_fn = _facade_attr('auto_heal_report_task', auto_heal_report_task)
        task_res = heal_task_fn.delay(str(report._id), movie.slug)
    except Exception as exc:
        logger.warning("autoHealReport failed dispatching Celery task for report %s: %s", pk, exc)
        return Response(
            {'detail': 'Hàng đợi xử lý nền tạm thời không khả dụng. Vui lòng thử lại sau.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    report.status = 'in_progress'
    report.save(update_fields=['status'])
    _log_admin_action(
        request, user, 'auto_heal_report', 'BrokenReport', str(pk),
        f'Đưa tác vụ Auto-Heal phim {movie.name} vào Celery',
    )

    return Response({
        'status': 'accepted',
        'task_id': str(getattr(task_res, 'id', '') or ''),
        'report_id': str(report._id),
        'movie_id': str(movie._id),
        'detail': f"Đã đưa yêu cầu tự động hồi phục link phim '{movie.name}' vào hàng đợi xử lý nền!",
    }, status=status.HTTP_202_ACCEPTED)


@api_view(['POST'])
@permission_classes([IsModeratorOrAbove])
def bulkReportsAction(request):
    """Xử lý hàng loạt vé báo lỗi (Đổi trạng thái sang resolved/ignored)."""
    user = _get_authenticated_admin(request, allowed_roles=ALL_ADMIN_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    ids = _parse_uuid_list_safe(request.data.get('ids') or [])
    new_status = str(request.data.get('status', 'resolved') or 'resolved').strip()
    allowed_statuses = {c[0] for c in BrokenReport.STATUS_CHOICES}
    if not ids or new_status not in allowed_statuses:
        return Response({'detail': 'Danh sách ID hoặc trạng thái báo cáo không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    updated = BrokenReport.objects.filter(_id__in=ids).update(
        status=new_status,
        resolvedAt=timezone.now() if new_status == 'resolved' else None,
    )
    cache.delete('admin_movie_counts')
    return Response({'detail': f"Đã cập nhật trạng thái {updated} vé báo lỗi!", 'affected': updated})


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getAdsList(request):
    """Module 7: Danh sách toàn bộ vùng quảng cáo (không rò rỉ html_content/script_url thô)."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        from core.views.ad_views import flush_ad_metrics
        flush_ad_metrics()
    except Exception:
        pass
    ads = Advertisement.objects.all().order_by('sort_order', '-priority', '-createdAt', '-_id')
    return Response(AdvertisementSerializer(ads, many=True, context={'request': request, 'is_admin': True}).data)


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def createAd(request):
    """Tạo vùng quảng cáo mới qua AdvertisementAdminWriteSerializer (chống XSS & giữ nguyên skip_delay=0)."""
    user = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    ser = AdvertisementAdminWriteSerializer(data=request.data)
    if not ser.is_valid():
        return Response({'detail': 'Dữ liệu quảng cáo không hợp lệ.', 'errors': ser.errors}, status=status.HTTP_400_BAD_REQUEST)

    ad = ser.save()
    _invalidate_ads_cache()
    _log_admin_action(request, user, 'create_ad', 'Advertisement', str(ad._id), f"Tạo quảng cáo '{ad.title}' ({ad.position})")
    return Response(AdvertisementSerializer(ad, context={'request': request, 'is_admin': True}).data, status=status.HTTP_201_CREATED)


@api_view(['PUT', 'PATCH'])
@permission_classes([IsSuperAdmin])
def updateAd(request, pk):
    """Cập nhật thông tin vùng quảng cáo qua AdvertisementAdminWriteSerializer."""
    user = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã quảng cáo không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        ad = Advertisement.objects.get(_id=uid)
    except Advertisement.DoesNotExist:
        return Response({'detail': 'Quảng cáo không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    ser = AdvertisementAdminWriteSerializer(ad, data=request.data, partial=True)
    if not ser.is_valid():
        return Response({'detail': 'Dữ liệu cập nhật quảng cáo không hợp lệ.', 'errors': ser.errors}, status=status.HTTP_400_BAD_REQUEST)

    ad = ser.save()
    _invalidate_ads_cache()
    _log_admin_action(request, user, 'update_ad', 'Advertisement', str(ad._id), f"Cập nhật quảng cáo '{ad.title}' ({ad.position})")
    return Response(AdvertisementSerializer(ad, context={'request': request, 'is_admin': True}).data)


@api_view(['DELETE'])
@permission_classes([IsSuperAdmin])
def deleteAd(request, pk):
    """Xóa vùng quảng cáo."""
    user = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã quảng cáo không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        ad = Advertisement.objects.get(_id=uid)
        ad_title = ad.title
        ad_id_str = str(ad._id)
        ad.delete()
        cache.delete(f"ad_exists_{ad_id_str}")
        _invalidate_ads_cache()
        _log_admin_action(request, user, 'delete_ad', 'Advertisement', ad_id_str, f"Xóa quảng cáo '{ad_title}'")
        return Response({'detail': 'Đã xóa quảng cáo thành công!'})
    except Advertisement.DoesNotExist:
        return Response({'detail': 'Quảng cáo không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)


def _save_master_ad_switch_impl(request):
    user = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    raw_en = request.data.get('enabled')
    if raw_en is None and 'ads_master_enabled' in request.data:
        raw_en = request.data.get('ads_master_enabled')
    if raw_en is None:
        raw_en = True
    raw_vip = request.data.get('hide_for_vip', True)
    enabled_bool = raw_en if isinstance(raw_en, bool) else str(raw_en).strip().lower() not in ('false', '0', 'no', 'off', '')
    hide_vip_bool = raw_vip if isinstance(raw_vip, bool) else str(raw_vip).strip().lower() not in ('false', '0', 'no', 'off', '')
    enabled = 'true' if enabled_bool else 'false'
    hide_for_vip = 'true' if hide_vip_bool else 'false'

    SystemSetting.objects.update_or_create(key='ads_master_enabled', defaults={'value': enabled})
    SystemSetting.objects.update_or_create(key='ads_hide_for_vip', defaults={'value': hide_for_vip})

    _invalidate_ads_cache()
    _log_admin_action(
        request, user, 'save_master_ad_switch', 'SystemSetting', 'ads_master_enabled',
        f'Bật quảng cáo={enabled}, Miễn trừ VIP={hide_for_vip}',
    )
    return Response({
        'detail': 'Đã cập nhật công tắc tổng quảng cáo toàn trang!',
        'enabled': enabled_bool,
        'hide_for_vip': hide_vip_bool,
    })


@api_view(['GET', 'POST'])
@permission_classes([IsAdminOrSuperAdmin])
def getMasterAdSwitch(request):
    """Lấy hoặc cập nhật trạng thái công tắc tổng (Master Ad Kill-Switch)."""
    if request.method == 'POST':
        return _save_master_ad_switch_impl(request)

    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    s_en = SystemSetting.objects.filter(key='ads_master_enabled').first()
    s_vip = SystemSetting.objects.filter(key='ads_hide_for_vip').first()
    return Response({
        'enabled': s_en.value.lower() == 'true' if s_en and s_en.value else True,
        'hide_for_vip': s_vip.value.lower() == 'true' if s_vip and s_vip.value else True,
    })


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def saveMasterAdSwitch(request):
    """Bật/Tắt công tắc tổng quảng cáo toàn bộ hệ thống."""
    return _save_master_ad_switch_impl(request)


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getSeoConfig(request):
    """Cấu hình SEO mẫu (Meta Title, Description, OG Tag, Google Verification)."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    def _val(k, default):
        s = SystemSetting.objects.filter(key=k).first()
        return s.value if s else default

    current_site_url = request.build_absolute_uri('/')[:-1] if request else ''
    return Response({
        'site_name': _val('seo_site_name', 'MeoPhim'),
        'site_url': _val('seo_site_url', current_site_url or 'http://localhost:3000'),
        'title_template': _val('seo_title_template', 'Xem Phim {name} ({year}) {quality} {labels} | {site_name}'),
        'description_template': _val('seo_description_template', 'Xem phim {name} ({origin_name}) trọn bộ Full HD vietsub thuyết minh. {description}'),
        'episode_title_template': _val('seo_episode_title_template', 'Xem Phim {name} {episode} Vietsub Full HD | {site_name}'),
        'keywords_template': _val('seo_keywords_template', '{name}, xem phim {name}, {origin_name}, phim {year}, {genres}'),
        'og_image_default': _val('seo_og_image_default', '/images/og_image.jpg'),
        'google_verification': _val('seo_google_verification', ''),
    })


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def saveSeoConfig(request):
    """Lưu mẫu SEO động."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data
    current_site_url = request.build_absolute_uri('/')[:-1] if request else ''
    mapping = {
        'seo_site_name': data.get('site_name', 'MeoPhim'),
        'seo_site_url': data.get('site_url', current_site_url or 'http://localhost:3000'),
        'seo_title_template': data.get('title_template', ''),
        'seo_description_template': data.get('description_template', ''),
        'seo_episode_title_template': data.get('episode_title_template', ''),
        'seo_keywords_template': data.get('keywords_template', ''),
        'seo_og_image_default': data.get('og_image_default', ''),
        'seo_google_verification': data.get('google_verification', ''),
    }
    for k, v in mapping.items():
        SystemSetting.objects.update_or_create(key=k, defaults={'value': v})

    _invalidate_site_settings_cache()
    _invalidate_movie_cache()
    _log_admin_action(request, user, 'save_seo_config', 'SystemSetting', 'seo', 'Cập nhật cấu hình SEO động')
    return Response({'detail': 'Đã cập nhật cấu hình SEO động thành công!'})


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getSeoPreview(request):
    """Xem trước kết quả SEO thực tế cho một phim (Đồng bộ 100% với MovieDetailSerializer)."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    movie_id = request.GET.get('movie_id')
    if movie_id:
        uid = _parse_uuid_safe(movie_id)
        if uid is None:
            return Response({'detail': 'Mã phim không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
        movie = Movie.objects.filter(_id=uid).first()
    else:
        movie = Movie.objects.order_by('-views').first()
    if not movie:
        return Response({'detail': 'Chưa có phim nào trong hệ thống.'}, status=status.HTTP_404_NOT_FOUND)

    seo_data = MovieDetailSerializer().get_seo(movie)
    title = seo_data.get('title', '')
    desc = seo_data.get('description', '')
    keywords = seo_data.get('keywords', '')
    site_origin = request.build_absolute_uri('/')[:-1]
    poster = movie.poster_url or movie.backdrop_url or f"{site_origin}/images/poster.jpg"

    json_ld = {
        "@context": "https://schema.org",
        "@type": "Movie" if movie.isMovie else "TVSeries",
        "name": movie.name,
        "alternateName": movie.origin_name or '',
        "image": poster,
        "dateCreated": str(movie.releasedAt or f"{movie.year}-01-01"),
        "description": movie.description[:200] if movie.description else '',
        "aggregateRating": {
            "@type": "AggregateRating",
            "ratingValue": str(movie.rating or "4.8"),
            "bestRating": "5",
            "ratingCount": str(movie.numReviews or 1),
        },
    }

    return Response({
        'title': title,
        'description': desc,
        'keywords': keywords,
        'canonical': f"{site_origin}/movie/{movie.slug or movie._id}",
        'og': {
            'title': title,
            'description': desc,
            'image': poster,
            'type': 'video.movie' if movie.isMovie else 'video.tv_show',
            'url': f"{site_origin}/movie/{movie.slug or movie._id}",
        },
        'json_ld': json_ld,
    })


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getSitemapInfo(request):
    """Lấy thông tin sitemap động."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    count = Movie.objects.count()
    last_movie = Movie.objects.order_by('-updatedAt').first()
    site_origin = request.build_absolute_uri('/')[:-1]
    return Response({
        'sitemap_url': f"{site_origin}/sitemap.xml",
        'total_urls': count + 5,
        'last_movie_update': last_movie.updatedAt.isoformat() if last_movie and last_movie.updatedAt else timezone.now().isoformat(),
    })
