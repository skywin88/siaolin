import logging
import math
import re
import uuid

from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import Avg, Count
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from core.cache_keys import invalidate_movie_caches
from core.middleware import get_client_ip
from core.models import BrokenReport, Episode, Review, WatchHistory
from core.serializers import WatchHistorySerializer
from core.services.watch_progress_service import (
    buffer_watch_progress,
    get_buffered_watch_progress,
)

from ._helpers import _facade_attr, find_movie_by_id_or_slug

logger = logging.getLogger('core.views.movie_views')


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def reportBrokenEpisode(request, pk):
    """Người xem gửi báo lỗi link hỏng / mất tiếng / lệch sub từ trang xem phim."""
    ip_addr = _facade_attr('get_client_ip', get_client_ip)(request)
    cache_obj = _facade_attr('cache', cache)
    rate_key = f"rate_report_ep_{ip_addr}"
    cnt = cache_obj.get(rate_key, 0)
    if cnt >= 5:
        return Response(
            {'detail': 'Bạn đang gửi báo lỗi quá nhanh. Vui lòng thử lại sau ít phút.'},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
    cache_obj.set(rate_key, cnt + 1, timeout=60)

    movie = _facade_attr('find_movie_by_id_or_slug', find_movie_by_id_or_slug)(pk)
    if not movie:
        return Response({'detail': 'Không tìm thấy phim'}, status=status.HTTP_404_NOT_FOUND)

    data = request.data
    episode_id = data.get('episode_id')
    episode = None
    if episode_id:
        try:
            episode = Episode.objects.filter(_id=uuid.UUID(str(episode_id).strip())).first()
        except (ValueError, TypeError, AttributeError, DjangoValidationError):
            episode = None

    from django.utils.html import escape, strip_tags
    raw_desc = str(data.get('description', '') or '').strip()
    raw_server = str(data.get('reported_server', 'Vietsub #1') or 'Vietsub #1').strip()
    clean_desc = escape(strip_tags(re.sub(r'</?[a-zA-Z][^>]*>?', '', raw_desc)))[:500]
    clean_server = escape(strip_tags(re.sub(r'</?[a-zA-Z][^>]*>?', '', raw_server)))[:100]

    report = BrokenReport.objects.create(
        movie=movie,
        episode=episode,
        issue_type=str(data.get('issue_type', 'broken_link'))[:40],
        description=clean_desc,
        reported_server=clean_server,
        ip_address=ip_addr,
        status='pending',
    )
    return Response({
        'detail': 'Cảm ơn bạn! Báo lỗi đã được gửi tới Ban Quản Trị để khắc phục ngay.',
        '_id': str(report._id),
    }, status=status.HTTP_201_CREATED)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def watchProgressView(request, pk):
    """Lưu hoặc lấy tiến độ xem phim (Resume Watching & Watch History) của người dùng."""
    movie = _facade_attr('find_movie_by_id_or_slug', find_movie_by_id_or_slug)(pk)
    if not movie:
        return Response({'detail': 'Movie not found'}, status=status.HTTP_404_NOT_FOUND)

    try:
        raw_season = request.query_params.get('season') or (request.data.get('season') if request.data else None) or 1
        season_number = max(1, min(500, int(raw_season)))
    except Exception:
        season_number = 1

    try:
        raw_ep = request.query_params.get('episode') or (request.data.get('episode_number') if request.data else None) or 1
        if isinstance(raw_ep, str):
            digits = re.findall(r'\d+', raw_ep)
            episode_number = int(digits[0]) if digits else 1
        else:
            episode_number = int(raw_ep)
        episode_number = max(1, min(50000, episode_number))
    except Exception:
        episode_number = 1

    watch_history_model = _facade_attr('WatchHistory', WatchHistory)
    cache_obj = _facade_attr('cache', cache)
    dedup_key = f"wh_dedup_{request.user.id}_{movie._id}_s{season_number}_ep_{episode_number}"

    has_season_field = hasattr(watch_history_model, 'season')

    if request.method == 'GET':
        # 1. Đọc từ bộ đệm Redis trước để có tiến độ mới nhất tức thì (Zero DB query)
        buffered = get_buffered_watch_progress(
            request.user.id, movie._id, season_number, episode_number, cache_backend=cache_obj
        )
        if buffered is not None and isinstance(buffered, dict):
            return Response({
                'current_time': float(buffered.get('current_time', 0.0)),
                'duration': float(buffered.get('duration', 0.0)),
                'season': season_number,
                'episode_number': episode_number,
                'buffered': True,
            })

        filter_kwargs = {'user': request.user, 'movie': movie, 'episode_number': episode_number}
        if has_season_field:
            filter_kwargs['season'] = season_number
        history = watch_history_model.objects.filter(**filter_kwargs).first()
        if not history:
            return Response({'current_time': 0, 'duration': 0})
        return Response(WatchHistorySerializer(history).data)

    try:
        current_time = float(request.data.get('current_time', 0))
        if not math.isfinite(current_time):
            current_time = 0.0
    except (ValueError, TypeError):
        current_time = 0.0

    try:
        duration = float(request.data.get('duration', 0))
        if not math.isfinite(duration):
            duration = 0.0
    except (ValueError, TypeError):
        duration = 0.0

    current_time = max(0.0, min(86400.0, current_time))
    duration = max(0.0, min(86400.0, duration))
    is_completed = bool(request.data.get('completed')) if request.data else False
    if duration > 0 and current_time >= max(0.0, duration - 5.0):
        is_completed = True
    force_save = (bool(request.data.get('force')) if request.data else False) or is_completed
    explicit_reset = bool(request.data.get('reset')) if request.data else False

    # Khử trùng lặp ngắn hạn trong Cache nếu người xem chưa dịch chuyển quá 10 giây
    cached_wh = cache_obj.get(dedup_key)
    if (
        cached_wh is not None
        and not force_save
        and not explicit_reset
        and abs(current_time - float(cached_wh.get('current_time', -999.0))) < 10.0
    ):
        resp_payload = dict(cached_wh.get('data', {}))
        resp_payload['current_time'] = current_time
        if duration > 0:
            resp_payload['duration'] = duration
        resp_payload['deduplicated'] = True
        return Response(resp_payload)

    # [P0 Write-Heavy Decoupling]: Với heartbeat định kỳ (không phải force kết thúc / reset),
    # ghi vào Redis Buffer O(1) và trả kết quả tức thì < 2ms (0 truy vấn DB).
    if not force_save and not explicit_reset:
        buffered_payload = buffer_watch_progress(
            user_id=request.user.id,
            movie_id=movie._id,
            season=season_number,
            episode_number=episode_number,
            current_time=current_time,
            duration=duration,
            is_completed=is_completed,
            force_save=force_save,
            explicit_reset=explicit_reset,
            cache_backend=cache_obj,
        )
        if buffered_payload:
            resp_payload = {
                'current_time': current_time,
                'duration': duration,
                'season': season_number,
                'episode_number': episode_number,
                'buffered': True,
            }
            cache_obj.set(
                dedup_key,
                {'current_time': current_time, 'duration': duration, 'data': resp_payload},
                timeout=15,
            )
            return Response(resp_payload)

    # [B-L6] Cập nhật hoặc tạo mới WatchHistory an toàn chống Race Condition & đè tiến độ chéo thiết bị
    try:
        filter_kwargs = {'user': request.user, 'movie': movie, 'episode_number': episode_number}
        if has_season_field:
            filter_kwargs['season'] = season_number
        existing_wh = watch_history_model.objects.filter(**filter_kwargs).first()

        if existing_wh is not None:
            # Multi-device playback resume protection:
            # Don't let a freshly initialized video on Device B (current_time < 30s)
            # destroy Device A's further progress (e.g. 1500s) unless explicit_reset or force_save
            can_update_time = (
                explicit_reset
                or force_save
                or current_time >= existing_wh.current_time
                or (existing_wh.current_time - current_time < 30.0)
            )
            if can_update_time and (current_time > 0.0 or explicit_reset):
                existing_wh.current_time = current_time
            if duration > 0.0 or explicit_reset:
                existing_wh.duration = duration
            existing_wh.save(update_fields=['current_time', 'duration', 'updatedAt'])
            history = existing_wh
        else:
            try:
                with transaction.atomic():
                    create_kwargs = {
                        'user': request.user,
                        'movie': movie,
                        'episode_number': episode_number,
                        'current_time': current_time,
                        'duration': duration,
                    }
                    if has_season_field:
                        create_kwargs['season'] = season_number
                    history = watch_history_model.objects.create(**create_kwargs)
            except IntegrityError:
                history = watch_history_model.objects.filter(**filter_kwargs).first()
                if history is None:
                    logger.exception(
                        "WatchHistory IntegrityError but record missing for user=%s movie=%s s=%s ep=%s",
                        request.user.id,
                        movie._id,
                        season_number,
                        episode_number,
                    )
                    return Response(
                        {'detail': 'Không thể lưu tiến độ xem phim lúc này.'},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE,
                    )
                if current_time > 0.0 or explicit_reset:
                    history.current_time = current_time
                if duration > 0.0 or explicit_reset:
                    history.duration = duration
                history.save(update_fields=['current_time', 'duration', 'updatedAt'])
    except DatabaseError:
        logger.exception(
            "Database error saving WatchHistory for user=%s movie=%s ep=%s",
            request.user.id,
            movie._id,
            episode_number,
        )
        return Response(
            {'detail': 'Hệ thống cơ sở dữ liệu tạm thời bận. Vui lòng thử lại sau.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    serialized = WatchHistorySerializer(history).data
    cache_obj.set(
        dedup_key,
        {'current_time': history.current_time, 'duration': history.duration, 'data': serialized},
        timeout=15,
    )
    return Response(serialized)


@api_view(['GET', 'POST'])
@permission_classes([AllowAny])
def createMovieReview(request, pk):
    movie = _facade_attr('find_movie_by_id_or_slug', find_movie_by_id_or_slug)(pk)
    if not movie:
        return Response({'detail': 'Movie not found'}, status=status.HTTP_404_NOT_FOUND)

    # GET: Lấy danh sách bình luận có phân trang chuẩn OTT (cho phép khách vãng lai đọc)
    if request.method == 'GET':
        try:
            page = max(1, int(request.query_params.get('page', 1)))
        except (ValueError, TypeError):
            page = 1
        try:
            page_size = min(50, max(5, int(request.query_params.get('page_size', 20))))
        except (ValueError, TypeError):
            page_size = 20

        from core.serializers import ReviewSerializer
        review_model = _facade_attr('Review', Review)
        reviews_qs = (
            review_model.objects.filter(movie=movie, is_hidden=False)
            .select_related('user')
            .order_by('-createdAt')
        )
        total_count = reviews_qs.count()
        start = (page - 1) * page_size
        end = start + page_size
        page_items = reviews_qs[start:end]

        return Response({
            'reviews': ReviewSerializer(page_items, many=True, context={'request': request}).data,
            'page': page,
            'page_size': page_size,
            'total': total_count,
            'total_pages': (total_count + page_size - 1) // page_size if total_count > 0 else 1,
        })

    # POST: Gửi đánh giá / bình luận mới (bắt buộc đăng nhập)
    user = request.user
    if not user or not user.is_authenticated:
        return Response({'detail': 'Vui lòng đăng nhập để gửi bình luận.'}, status=status.HTTP_401_UNAUTHORIZED)

    # Rate-limiting: tối đa 5 lần gửi đánh giá trong 60 giây để chống bot spam
    ip_addr = _facade_attr('get_client_ip', get_client_ip)(request)
    cache_obj = _facade_attr('cache', cache)
    rate_key = f"rate_review_{user.id}_{ip_addr}"
    cnt = cache_obj.get(rate_key, 0)
    if cnt >= 5:
        return Response(
            {'detail': 'Bạn đang gửi đánh giá quá nhanh. Vui lòng thử lại sau ít phút.'},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
    cache_obj.set(rate_key, cnt + 1, timeout=60)

    data = request.data

    try:
        raw_rating = int(data.get('rating', 0) or 0)
    except (ValueError, TypeError):
        raw_rating = 0

    if raw_rating <= 0:
        return Response({'detail': 'Please select a rating'}, status=status.HTTP_400_BAD_REQUEST)

    from django.utils.html import escape, strip_tags
    raw_comment = str(data.get('comment', '') or '').strip()
    s_comment = re.sub(r'</?[a-zA-Z][^>]*>?', '', raw_comment)
    clean_comment = escape(strip_tags(s_comment))[:1000]
    rating_val = max(1, min(5, raw_rating))

    from core.views.user_views import _apply_comment_moderation
    mod_comment, is_hidden, is_flagged, flagged_reason = _apply_comment_moderation(clean_comment)
    review_model = _facade_attr('Review', Review)

    # [B-M5] Handle concurrent first-review creation safely: select_for_update() locks 0 rows
    # on a brand-new (movie, user) pair, so catch unique_together IntegrityError cleanly.
    try:
        with transaction.atomic():
            alreadyExists = movie.review_set.select_for_update().filter(user=user).exists()
            if alreadyExists:
                return Response({'detail': 'Movie already reviewed'}, status=status.HTTP_400_BAD_REQUEST)

            review_model.objects.create(
                user=user,
                movie=movie,
                name=user.first_name or user.username,
                rating=rating_val,
                comment=mod_comment,
                is_hidden=is_hidden,
                is_flagged=is_flagged,
                flagged_reason=flagged_reason,
            )
            agg = movie.review_set.filter(is_hidden=False, rating__isnull=False).aggregate(
                avg_rating=Avg('rating'), count_reviews=Count('_id')
            )
            movie.numReviews = agg['count_reviews'] or 0
            movie.rating = round(float(agg['avg_rating'] or 0.0), 1)
            movie.save(update_fields=['numReviews', 'rating'])
    except IntegrityError:
        return Response({'detail': 'Movie already reviewed'}, status=status.HTTP_400_BAD_REQUEST)

    # Chỉ xóa khóa cache cục bộ của chính bộ phim này, tuyệt đối không cache.clear() để tránh Cache Stampede
    _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(
        movie_id=str(movie._id), slug=movie.slug, bump_catalog=False
    )

    return Response({'detail': 'Review Added'})
