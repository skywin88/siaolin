import json
import uuid
from datetime import datetime, timedelta
from django.db.models import Sum, Avg, Count, Max, Q
from django.core.cache import cache
from django.core.paginator import Paginator
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework import status

from core.models import (
    Movie,
    Episode,
    MovieHourlyStats,
    MovieDailyStats,
    EpisodeDailyStats,
    TrafficDimensionDaily,
)
from core.permissions import IsModeratorOrAbove
from core.services.telemetry_service import (
    TelemetryEngine,
    get_vn_now,
    get_vn_date_str,
    get_vn_hour,
)


def _parse_range_dates(range_str: str):
    """Tính toán khoảng ngày hiện tại và khoảng ngày cùng kỳ trước đó để so sánh %."""
    now_vn = get_vn_now()
    today = now_vn.date()

    if range_str == 'yesterday':
        cur_end = today - timedelta(days=1)
        cur_start = cur_end
        prev_end = today - timedelta(days=2)
        prev_start = prev_end
    elif range_str == '7d':
        cur_end = today
        cur_start = today - timedelta(days=6)
        prev_end = today - timedelta(days=7)
        prev_start = today - timedelta(days=13)
    elif range_str == '30d':
        cur_end = today
        cur_start = today - timedelta(days=29)
        prev_end = today - timedelta(days=30)
        prev_start = today - timedelta(days=59)
    elif range_str == 'this_month':
        cur_end = today
        cur_start = today.replace(day=1)
        days_count = (cur_end - cur_start).days + 1
        prev_end = cur_start - timedelta(days=1)
        prev_start = prev_end - timedelta(days=days_count - 1)
    else:  # 'today'
        range_str = 'today'
        cur_end = today
        cur_start = today
        prev_end = today - timedelta(days=1)
        prev_start = prev_end

    return cur_start, cur_end, prev_start, prev_end, range_str


def _calc_diff(current_val, prev_val):
    """Tính % tăng giảm so với cùng kỳ trước: ((current - prev) / prev) * 100."""
    if prev_val == 0 or prev_val is None:
        return 100.0 if (current_val and current_val > 0) else 0.0
    return round(((current_val - prev_val) / float(prev_val)) * 100.0, 1)


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getAnalyticsKPI(request):
    """
    GET /api/admin-suite/analytics/kpi/?range=today|yesterday|7d|30d|this_month&compare=1
    Trả về 4 KPI chuẩn GA4:
    1. Active CCU (Live Realtime)
    2. Lượt phát (Total Plays) kèm % so sánh
    3. Khán giả duy nhất (Unique Viewers HyperLogLog) kèm % so sánh
    4. Thời lượng xem TB (Avg Watch Duration) & Tỷ lệ hoàn thành (Completion Rate) kèm % so sánh
    """
    try:
        range_param = str(request.GET.get('range', 'today') or 'today').strip().lower()
        compare = str(request.GET.get('compare', '1') or '1').strip().lower() in ('1', 'true', 'yes')
    except (ValueError, TypeError):
        return Response({'detail': 'Tham số truy vấn không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    cur_start, cur_end, prev_start, prev_end, clean_range = _parse_range_dates(range_param)
    today = get_vn_now().date()
    today_str = get_vn_date_str()

    # 1. Live CCU
    active_ccu = TelemetryEngine.get_live_ccu()

    # 2. Lượt phát (Plays)
    prev_plays_agg = MovieDailyStats.objects.filter(date__range=(prev_start, prev_end)).aggregate(s=Sum('views'))['s'] or 0

    if cur_start <= today <= cur_end:
        past_end = min(cur_end, today - timedelta(days=1))
        past_plays = 0
        if cur_start <= past_end:
            past_plays = MovieDailyStats.objects.filter(date__range=(cur_start, past_end)).aggregate(s=Sum('views'))['s'] or 0

        today_db_views = MovieDailyStats.objects.filter(date=today).aggregate(s=Sum('views'))['s'] or 0
        today_live_views = TelemetryEngine.get_today_views_count(today_str)
        today_actual_views = max(today_db_views, today_live_views)
        cur_plays_agg = past_plays + today_actual_views
    else:
        cur_plays_agg = MovieDailyStats.objects.filter(date__range=(cur_start, cur_end)).aggregate(s=Sum('views'))['s'] or 0

    # 3. Khán giả duy nhất (UV)
    if clean_range == 'today':
        today_db_uv = MovieDailyStats.objects.filter(date=today).aggregate(s=Sum('unique_viewers'))['s'] or 0
        today_live_uv = TelemetryEngine.get_unique_viewers_count(today_str)
        cur_uv = max(today_db_uv, today_live_uv)
        prev_uv = MovieDailyStats.objects.filter(date=prev_start).aggregate(s=Sum('unique_viewers'))['s'] or 0
    else:
        prev_uv = MovieDailyStats.objects.filter(date__range=(prev_start, prev_end)).aggregate(s=Sum('unique_viewers'))['s'] or 0
        if cur_start <= today <= cur_end:
            past_end = min(cur_end, today - timedelta(days=1))
            past_uv = 0
            if cur_start <= past_end:
                past_uv = MovieDailyStats.objects.filter(date__range=(cur_start, past_end)).aggregate(s=Sum('unique_viewers'))['s'] or 0
            today_db_uv = MovieDailyStats.objects.filter(date=today).aggregate(s=Sum('unique_viewers'))['s'] or 0
            today_live_uv = TelemetryEngine.get_unique_viewers_count(today_str)
            today_actual_uv = max(today_db_uv, today_live_uv)
            cur_uv = past_uv + today_actual_uv
        else:
            cur_uv = MovieDailyStats.objects.filter(date__range=(cur_start, cur_end)).aggregate(s=Sum('unique_viewers'))['s'] or 0

    if cur_uv > cur_plays_agg and cur_plays_agg > 0:
        cur_uv = cur_plays_agg

    if prev_uv > prev_plays_agg and prev_plays_agg > 0:
        prev_uv = prev_plays_agg

    # 4. Thời lượng xem trung bình & Tỷ lệ hoàn thành
    cur_stats = MovieDailyStats.objects.filter(date__range=(cur_start, cur_end)).aggregate(
        tot_dur=Sum('watch_duration_seconds'),
        avg_comp=Avg('completion_rate')
    )
    prev_stats = MovieDailyStats.objects.filter(date__range=(prev_start, prev_end)).aggregate(
        tot_dur=Sum('watch_duration_seconds'),
        avg_comp=Avg('completion_rate')
    )

    cur_dur_total = cur_stats['tot_dur'] or 0
    prev_dur_total = prev_stats['tot_dur'] or 0

    cur_avg_dur = round(cur_dur_total / max(cur_plays_agg, 1), 1) if cur_dur_total > 0 else 0
    prev_avg_dur = round(prev_dur_total / max(prev_plays_agg, 1), 1) if prev_dur_total > 0 else 0

    cur_comp = round(float(cur_stats['avg_comp'] or 0.0), 1)
    prev_comp = round(float(prev_stats['avg_comp'] or 0.0), 1)

    # Định dạng thời lượng mm:ss
    dur_minutes = int(cur_avg_dur // 60)
    dur_seconds = int(cur_avg_dur % 60)
    formatted_duration = f"{dur_minutes}p {dur_seconds:02d}s" if cur_avg_dur > 0 else "0p 00s"

    return Response({
        'range': clean_range,
        'compare_enabled': compare,
        'period_label': {
            'today': 'Hôm nay',
            'yesterday': 'Hôm qua',
            '7d': '7 ngày qua',
            '30d': '30 ngày qua',
            'this_month': 'Tháng này',
        }.get(clean_range, clean_range),
        'kpi': {
            'ccu': {
                'title': 'Active CCU',
                'value': active_ccu,
                'status': 'live',
                'description': 'Khán giả đang xem trực tiếp theo thời gian thực (O(1) Slotting)',
            },
            'plays': {
                'title': 'Tổng Lượt Phát',
                'value': cur_plays_agg,
                'prev_value': prev_plays_agg if compare else None,
                'diff_percent': _calc_diff(cur_plays_agg, prev_plays_agg) if compare else 0.0,
                'is_positive': (cur_plays_agg >= prev_plays_agg),
            },
            'unique_viewers': {
                'title': 'Khán Giả Duy Nhất (UV)',
                'value': cur_uv,
                'prev_value': prev_uv if compare else None,
                'diff_percent': _calc_diff(cur_uv, prev_uv) if compare else 0.0,
                'is_positive': (cur_uv >= prev_uv),
                'method': 'Redis HyperLogLog (PFADD)',
            },
            'engagement': {
                'title': 'Thời Lượng TB & Hoàn Thành',
                'avg_duration_seconds': cur_avg_dur,
                'formatted_duration': formatted_duration,
                'completion_rate': cur_comp,
                'formatted_completion': f"{cur_comp}%",
                'prev_duration': prev_avg_dur if compare else None,
                'diff_duration_percent': _calc_diff(cur_avg_dur, prev_avg_dur) if compare else 0.0,
                'prev_completion': prev_comp if compare else None,
                'diff_completion_percent': _calc_diff(cur_comp, prev_comp) if compare else 0.0,
            },
        },
        'generated_at': get_vn_now().isoformat(),
    })


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getAnalyticsTimeseries(request):
    """
    GET /api/admin-suite/analytics/chart/timeseries/?range=today|7d|30d&interval=hour|day
    Dữ liệu biểu đồ xu hướng (Line Chart) đa trục: Plays, UV, Peak CCU.
    """
    try:
        range_param = str(request.GET.get('range', 'today') or 'today').strip().lower()
        interval = str(request.GET.get('interval', '') or '').strip().lower()
    except (ValueError, TypeError):
        return Response({'detail': 'Tham số truy vấn không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    cur_start, cur_end, _, _, clean_range = _parse_range_dates(range_param)
    today = get_vn_now().date()
    today_str = get_vn_date_str()
    cur_hour = get_vn_hour()

    # Biểu đồ theo giờ (24 khung giờ 00h - 23h) nếu interval == 'hour' hoặc range == 'today' / 'yesterday'
    if interval == 'hour' or clean_range in ('today', 'yesterday'):
        target_date = cur_start
        hourly_records = MovieHourlyStats.objects.filter(date=target_date).values('hour').annotate(
            total_views=Sum('views'),
            total_uv=Sum('unique_viewers'),
            max_ccu=Max('peak_ccu')
        )
        map_hourly = {r['hour']: r for r in hourly_records}

        points = []
        for h in range(24):
            rec = map_hourly.get(h, {})
            h_views = rec.get('total_views') or 0
            h_uv = rec.get('total_uv') or 0
            h_ccu = rec.get('max_ccu') or 0

            # Nếu là ngày hôm nay và đang ở giờ hiện tại, kết nối live metric
            if target_date == today and h == cur_hour:
                live_ccu = TelemetryEngine.get_live_ccu()
                h_ccu = max(h_ccu, live_ccu)
                live_today = TelemetryEngine.get_today_views_count(today_str)
                if h_views == 0 and live_today > 0:
                    h_views = live_today
                if h_uv == 0:
                    h_uv = TelemetryEngine.get_unique_viewers_count(today_str)

            points.append({
                'time': f"{h:02d}:00",
                'hour': h,
                'plays': h_views,
                'uv': min(h_uv, h_views) if h_views > 0 else h_uv,
                'peak_ccu': h_ccu,
            })

        return Response({
            'interval': 'hour',
            'range': clean_range,
            'date': target_date.strftime("%Y-%m-%d"),
            'points': points,
        })

    # Biểu đồ theo ngày (Daily Timeseries) cho 7d, 30d, this_month
    daily_records = MovieDailyStats.objects.filter(date__range=(cur_start, cur_end)).values('date').annotate(
        total_views=Sum('views'),
        total_uv=Sum('unique_viewers'),
        max_ccu=Max('peak_ccu')
    )
    map_daily = {r['date'].strftime("%Y-%m-%d"): r for r in daily_records}

    points = []
    curr = cur_start
    while curr <= cur_end:
        ds = curr.strftime("%Y-%m-%d")
        rec = map_daily.get(ds, {})
        d_views = rec.get('total_views') or 0
        d_uv = rec.get('total_uv') or 0
        d_ccu = rec.get('max_ccu') or 0

        # Live overlay nếu là hôm nay
        if curr == today:
            live_views = TelemetryEngine.get_today_views_count(today_str)
            if live_views > d_views:
                d_views = live_views
            live_uv = TelemetryEngine.get_unique_viewers_count(today_str)
            if live_uv > d_uv:
                d_uv = live_uv
            live_ccu = TelemetryEngine.get_live_ccu()
            d_ccu = max(d_ccu, live_ccu)

        points.append({
            'date': ds,
            'label': curr.strftime("%d/%m"),
            'plays': d_views,
            'uv': d_uv,
            'peak_ccu': d_ccu,
        })
        curr += timedelta(days=1)

    return Response({
        'interval': 'day',
        'range': clean_range,
        'points': points,
    })


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getAnalyticsRetention(request):
    """
    GET /api/admin-suite/analytics/chart/retention/?movie_id=...
    Dữ liệu phễu giữ chân video (Retention Funnel): 0%, 25%, 50%, 75%, 90%, 100%.
    """
    try:
        movie_id = str(request.GET.get('movie_id', '') or '').strip()
    except (ValueError, TypeError):
        return Response({'detail': 'Tham số movie_id không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    target_movie = None
    if movie_id and movie_id != 'all':
        try:
            uid = uuid.UUID(movie_id)
            target_movie = Movie.objects.filter(_id=uid).first()
        except Exception:
            target_movie = Movie.objects.filter(slug=movie_id).first()
        if not target_movie:
            return Response({'detail': 'Không tìm thấy bộ phim yêu cầu.'}, status=status.HTTP_404_NOT_FOUND)

    # Thu thập dữ liệu phễu từ MovieDailyStats 30 ngày gần nhất
    now_vn = get_vn_now()
    since_date = (now_vn - timedelta(days=30)).date()

    qs = MovieDailyStats.objects.filter(date__gte=since_date)
    if target_movie:
        qs = qs.filter(movie=target_movie)

    milestone_totals = {"0": 0, "25": 0, "50": 0, "75": 0, "90": 0, "100": 0}
    for row in qs.only('retention_funnel_json', 'views'):
        if row.retention_funnel_json:
            try:
                data = json.loads(row.retention_funnel_json)
                for k in milestone_totals.keys():
                    milestone_totals[k] += int(data.get(k, 0))
            except Exception:
                pass

    base_count = milestone_totals["0"]
    if base_count > 0:
        m0 = base_count
        p0 = 100.0
        p25 = round(min(100.0, (milestone_totals["25"] / m0) * 100), 1)
        p50 = round(min(100.0, (milestone_totals["50"] / m0) * 100), 1)
        p75 = round(min(100.0, (milestone_totals["75"] / m0) * 100), 1)
        p90 = round(min(100.0, (milestone_totals["90"] / m0) * 100), 1)
        p100 = round(min(100.0, (milestone_totals["100"] / m0) * 100), 1)
    else:
        p0 = p25 = p50 = p75 = p90 = p100 = 0.0

    funnel_steps = [
        {'step': '0%', 'label': 'Bắt đầu phát (0%)', 'count': milestone_totals["0"], 'percentage': p0, 'dropoff': 0.0},
        {'step': '25%', 'label': 'Xem 25% thời lượng', 'count': milestone_totals["25"], 'percentage': p25, 'dropoff': max(0.0, round(p0 - p25, 1))},
        {'step': '50%', 'label': 'Xem một nửa (50%)', 'count': milestone_totals["50"], 'percentage': p50, 'dropoff': max(0.0, round(p25 - p50, 1))},
        {'step': '75%', 'label': 'Xem 75% thời lượng', 'count': milestone_totals["75"], 'percentage': p75, 'dropoff': max(0.0, round(p50 - p75, 1))},
        {'step': '90%', 'label': 'Đến phần kết (90%)', 'count': milestone_totals["90"], 'percentage': p90, 'dropoff': max(0.0, round(p75 - p90, 1))},
        {'step': '100%', 'label': 'Xem hết phim (100%)', 'count': milestone_totals["100"], 'percentage': p100, 'dropoff': max(0.0, round(p90 - p100, 1))},
    ]

    return Response({
        'movie_id': str(target_movie._id) if target_movie else 'all',
        'movie_name': target_movie.name if target_movie else 'Toàn Bộ Hệ Thống (Toàn Site)',
        'completion_rate': funnel_steps[-1]['percentage'],
        'funnel': funnel_steps,
    })


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getAnalyticsDimensions(request):
    """
    GET /api/admin-suite/analytics/chart/dimensions/?type=device|os|browser|country&range=today|7d|30d
    Dữ liệu phân bố lưu lượng theo thiết bị (Mobile vs Desktop vs Smart TV), hệ điều hành, trình duyệt và quốc gia.
    """
    try:
        dim_type = str(request.GET.get('type', 'device') or 'device').strip().lower()
        if dim_type not in ('device', 'os', 'browser', 'country'):
            dim_type = 'device'
        range_param = str(request.GET.get('range', '7d') or '7d').strip().lower()
    except (ValueError, TypeError):
        return Response({'detail': 'Tham số truy vấn không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    cur_start, cur_end, _, _, _ = _parse_range_dates(range_param)

    rows = TrafficDimensionDaily.objects.filter(
        dimension_type=dim_type,
        date__range=(cur_start, cur_end)
    ).values('dimension_value').annotate(
        total_views=Sum('views'),
        total_uv=Sum('unique_viewers')
    ).order_by('-total_views')

    items = []
    total_views_sum = 0
    for r in rows:
        v = r['total_views'] or 0
        total_views_sum += v
        items.append({
            'name': r['dimension_value'],
            'value': v,
            'uv': r['total_uv'] or 0,
        })

    # Nếu chưa có số liệu trong database, trả về các nhóm chiều với giá trị thực tế là 0 (không bịa số liệu ảo)
    if not items:
        if dim_type == 'device':
            items = [
                {'name': 'Desktop (Máy tính)', 'value': 0, 'uv': 0},
                {'name': 'Mobile (Điện thoại)', 'value': 0, 'uv': 0},
                {'name': 'Tablet (Máy tính bảng)', 'value': 0, 'uv': 0},
                {'name': 'Smart TV (Tivi thông minh)', 'value': 0, 'uv': 0},
            ]
        elif dim_type == 'os':
            items = [
                {'name': 'Windows', 'value': 0, 'uv': 0},
                {'name': 'Android', 'value': 0, 'uv': 0},
                {'name': 'iOS', 'value': 0, 'uv': 0},
                {'name': 'macOS', 'value': 0, 'uv': 0},
                {'name': 'Khác', 'value': 0, 'uv': 0},
            ]
        elif dim_type == 'browser':
            items = [
                {'name': 'Chrome', 'value': 0, 'uv': 0},
                {'name': 'Safari', 'value': 0, 'uv': 0},
                {'name': 'Edge', 'value': 0, 'uv': 0},
                {'name': 'Firefox', 'value': 0, 'uv': 0},
                {'name': 'Khác', 'value': 0, 'uv': 0},
            ]
        else:  # country
            items = [
                {'name': 'Việt Nam (VN)', 'value': 0, 'uv': 0},
                {'name': 'Hoa Kỳ (US)', 'value': 0, 'uv': 0},
                {'name': 'Nhật Bản (JP)', 'value': 0, 'uv': 0},
                {'name': 'Quốc tế khác', 'value': 0, 'uv': 0},
            ]
        total_views_sum = 0

    for item in items:
        item['percentage'] = round((item['value'] / total_views_sum) * 100, 1) if total_views_sum > 0 else 0.0

    return Response({
        'dimension_type': dim_type,
        'total_views': total_views_sum,
        'items': items,
    })


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getAnalyticsRankings(request):
    """
    GET /api/admin-suite/analytics/rankings/?period=day|week|month&type=movies|episodes&q=...&page=1&page_size=10
    Bảng xếp hạng phim và tập phim dựa trên 100% dữ liệu thực từ bảng DailyStats.
    Có tìm kiếm và phân trang.
    """
    try:
        period = str(request.GET.get('period', 'day') or 'day').strip().lower()
        ranking_type = str(request.GET.get('type', 'movies') or 'movies').strip().lower()
        q = str(request.GET.get('q', '') or '').strip()
        raw_page = request.GET.get('page', 1)
        raw_page_size = request.GET.get('page_size', 10)
        page = max(1, int(raw_page if raw_page not in (None, '') else 1))
        page_size = min(max(5, int(raw_page_size if raw_page_size not in (None, '') else 10)), 50)
    except (ValueError, TypeError):
        return Response(
            {'detail': 'Tham số phân trang (page / page_size) không hợp lệ.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    now_vn = get_vn_now()
    today = now_vn.date()
    if period == 'week':
        start_date = today - timedelta(days=6)
    elif period == 'month':
        start_date = today - timedelta(days=29)
    else:  # day
        period = 'day'
        start_date = today

    if ranking_type == 'episodes':
        qs = EpisodeDailyStats.objects.filter(date__range=(start_date, today)).select_related('movie')
        if q:
            qs = qs.filter(Q(movie__name__icontains=q) | Q(movie__slug__icontains=q))

        grouped = qs.values(
            'movie___id', 'movie__name', 'movie__slug', 'movie__thumb_url', 'movie__poster_url', 'episode_number'
        ).annotate(
            period_views=Sum('views'),
            period_uv=Sum('unique_viewers'),
            period_duration=Sum('watch_duration_seconds')
        ).order_by('-period_views')

        total_count = grouped.count()
        paginator = Paginator(grouped, page_size)
        page_obj = paginator.get_page(page)

        items = []
        for rank_idx, r in enumerate(page_obj.object_list, start=(page - 1) * page_size + 1):
            dur_mins = round((r['period_duration'] or 0) / 60, 1)
            items.append({
                'rank': rank_idx,
                'movie_id': str(r['movie___id']),
                'movie_name': r['movie__name'],
                'movie_slug': r['movie__slug'],
                'thumb_url': r['movie__thumb_url'] or r['movie__poster_url'] or '/placeholder.png',
                'episode_number': r['episode_number'],
                'label': f"Tập {r['episode_number']}",
                'views': r['period_views'] or 0,
                'unique_viewers': r['period_uv'] or 0,
                'duration_minutes': dur_mins,
            })

        # Fallback từ bảng Episode thực tế trong DB nếu bảng EpisodeDailyStats chưa có bản ghi
        if not items and not q:
            fallback_eps = Episode.objects.select_related('movie').order_by('-createdAt')[:page_size]
            for idx, ep in enumerate(fallback_eps, start=1):
                items.append({
                    'rank': idx,
                    'movie_id': str(ep.movie._id) if ep.movie else '',
                    'movie_name': ep.movie.name if ep.movie else '',
                    'movie_slug': ep.movie.slug if ep.movie else '',
                    'thumb_url': (ep.movie.thumb_url or ep.movie.poster_url or '/placeholder.png') if ep.movie else '/placeholder.png',
                    'episode_number': ep.number,
                    'label': ep.name or f"Tập {ep.number}",
                    'views': 0,
                    'unique_viewers': 0,
                    'duration_minutes': 0.0,
                })
            total_count = len(items)

        return Response({
            'ranking_type': 'episodes',
            'period': period,
            'page': page,
            'page_size': page_size,
            'total_items': total_count,
            'total_pages': paginator.num_pages if paginator.count > 0 else 1,
            'items': items,
        })

    # Ranking Phim (movies)
    qs = MovieDailyStats.objects.filter(date__range=(start_date, today)).select_related('movie')
    if q:
        qs = qs.filter(Q(movie__name__icontains=q) | Q(movie__slug__icontains=q))

    grouped = qs.values(
        'movie___id', 'movie__name', 'movie__slug', 'movie__thumb_url', 'movie__poster_url', 'movie__views'
    ).annotate(
        period_views=Sum('views'),
        period_uv=Sum('unique_viewers'),
        period_duration=Sum('watch_duration_seconds'),
        avg_completion=Avg('completion_rate')
    ).order_by('-period_views')

    total_count = grouped.count()
    paginator = Paginator(grouped, page_size)
    page_obj = paginator.get_page(page)

    items = []
    for rank_idx, r in enumerate(page_obj.object_list, start=(page - 1) * page_size + 1):
        dur_mins = round((r['period_duration'] or 0) / 60, 1)
        comp_rate = round(float(r['avg_completion'] or 0.0), 1)
        items.append({
            'rank': rank_idx,
            'movie_id': str(r['movie___id']),
            'movie_name': r['movie__name'],
            'movie_slug': r['movie__slug'],
            'thumb_url': r['movie__thumb_url'] or r['movie__poster_url'] or '/placeholder.png',
            'views': r['period_views'] or 0,
            'all_time_views': r['movie__views'] or 0,
            'unique_viewers': r['period_uv'] or 0,
            'duration_minutes': dur_mins,
            'completion_rate': comp_rate,
        })

    # Fallback từ bảng Movie thực tế trong DB nếu bảng DailyStats chưa có bản ghi
    if not items and not q:
        order_field = '-view_day' if period == 'day' else ('-view_week' if period == 'week' else '-view_month')
        fallback_movies = Movie.objects.order_by(order_field, '-views')[:page_size]
        for idx, m in enumerate(fallback_movies, start=1):
            real_period_views = m.view_day if period == 'day' else (m.view_week if period == 'week' else (m.view_month or m.views))
            items.append({
                'rank': idx,
                'movie_id': str(m._id),
                'movie_name': m.name,
                'movie_slug': m.slug,
                'thumb_url': m.thumb_url or m.poster_url or '/placeholder.png',
                'views': int(real_period_views or 0),
                'all_time_views': int(m.views or 0),
                'unique_viewers': 0,
                'duration_minutes': 0.0,
                'completion_rate': 0.0,
            })
        total_count = len(items)

    return Response({
        'ranking_type': 'movies',
        'period': period,
        'page': page,
        'page_size': page_size,
        'total_items': total_count,
        'total_pages': paginator.num_pages if paginator.count > 0 else 1,
        'items': items,
    })
