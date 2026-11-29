from django.contrib.auth.models import User
from django.db.models import Q, Sum
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core.models import BrokenReport, Episode, Movie, Review, ServerNode
from core.permissions import IsModeratorOrAbove

from ._shared import _get_authenticated_admin


# ==============================================================================
# 2. DASHBOARD & CONTENT METRICS
# ==============================================================================

@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getRealtimeDashboard(request):
    """Module 1: Thống kê thời gian thực CCU, băng thông, trạng thái máy chủ (High-Scale 500k CCU)."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    from core.services.telemetry_service import TelemetryEngine
    metrics = TelemetryEngine.get_realtime_metrics()

    # Danh sách máy chủ ServerNode
    servers = list(ServerNode.objects.order_by('priority', 'name').values())

    return Response({
        'ccu': metrics['ccu'],
        'ccu_by_movie': metrics['ccu_by_movie'],
        'bandwidth_mbps': metrics['bandwidth_mbps'],
        'bandwidth_gb_today': metrics['bandwidth_gb_today'],
        'views_today': metrics['views_today'],
        'servers': servers,
        'generated_at': timezone.now().isoformat(),
    })


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getContentMetrics(request):
    """Module 1: Chỉ số nội dung & Bảng xếp hạng phim theo Ngày / Tuần / Tháng (100% số liệu DB thực)."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    now = timezone.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    total_movies = Movie.objects.count()
    single_movies = Movie.objects.filter(isMovie=True).count()
    series_movies = Movie.objects.filter(isMovie=False).count()
    total_episodes = Episode.objects.count()
    total_users = User.objects.count()
    episodes_today = Episode.objects.filter(createdAt__gte=today_start).count()
    movies_today = Movie.objects.filter(createdAt__gte=today_start).count()
    views_total = Movie.objects.aggregate(Sum('views'))['views__sum'] or 0

    def _serialize_top_movie(m, views_val):
        poster = m.poster_url or (m.image.url if m.image else '')
        return {
            '_id': str(m._id),
            'name': m.name,
            'poster_url': poster,
            'isMovie': m.isMovie,
            'views': int(views_val or 0),
        }

    top_day = [
        _serialize_top_movie(m, m.view_day)
        for m in Movie.objects.order_by('-view_day', '-views')[:5]
    ]
    top_week = [
        _serialize_top_movie(m, m.view_week)
        for m in Movie.objects.order_by('-view_week', '-views')[:6]
    ]
    top_month = [
        _serialize_top_movie(m, m.view_month or m.views)
        for m in Movie.objects.order_by('-view_month', '-views')[:8]
    ]

    # Cảnh báo hệ thống (báo lỗi chưa xử lý)
    urgent_reports = BrokenReport.objects.filter(status='pending').select_related('movie', 'episode').order_by('-createdAt')[:5]
    reports_data = [{
        '_id': str(r._id),
        'movie_id': str(r.movie._id),
        'movie_name': r.movie.name,
        'episode_name': r.episode.name if r.episode else 'Phim Lẻ',
        'issue_type': r.issue_type,
        'issue_type_display': r.get_issue_type_display(),
        'description': r.description or '',
        'reported_server': r.reported_server or '',
        'createdAt': r.createdAt.isoformat(),
    } for r in urgent_reports]

    pending_count = BrokenReport.objects.filter(status='pending').count()
    flagged_comments_count = Review.objects.filter(Q(is_flagged=True) | Q(is_hidden=True)).count()

    return Response({
        'totals': {
            'movies': total_movies,
            'single': single_movies,
            'series': series_movies,
            'episodes': total_episodes,
            'users': total_users,
            'episodes_today': episodes_today,
            'movies_today': movies_today,
            'views_total': views_total,
        },
        'metrics': {
            'today_views': Movie.objects.aggregate(Sum('view_day'))['view_day__sum'] or 0,
            'total_movies': total_movies,
            'total_episodes': total_episodes,
            'total_users': total_users,
            'views_total': views_total,
        },
        'top': {
            'day': top_day,
            'week': top_week,
            'month': top_month,
        },
        'urgent_reports': reports_data,
        'pending_reports': pending_count,
        'flagged_comments': flagged_comments_count,
    })
