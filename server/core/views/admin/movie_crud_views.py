import json
import logging
import os
import uuid

import requests
from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils.text import slugify
from rest_framework import serializers as drf_serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core.cache_keys import invalidate_movie_caches
from core.models import Actor, Category, Collection, Movie, SystemSetting
from core.permissions import EDITOR_AND_ABOVE_ROLES, IsEditorOrAbove, IsModeratorOrAbove
from core.write_serializers import AdminMovieWriteSerializer

from ._shared import (
    IsModeratorReadOrEditorWrite,
    _facade_attr,
    _get_authenticated_admin,
    _invalidate_movie_cache,
    _log_admin_action,
    _parse_uuid_list_safe,
    _parse_uuid_safe,
)

logger = logging.getLogger('core.views.admin_suite_views')

_ALLOWED_TMDB_MEDIA_TYPES = frozenset({'movie', 'tv'})


class _SafeAdminMovieWriteSerializer(AdminMovieWriteSerializer):
    """
    Subclass of AdminMovieWriteSerializer aligned strictly with actual Movie model fields
    while preserving all URL/XSS/classification validators from core.write_serializers.
    """

    year = drf_serializers.IntegerField(min_value=1900, max_value=2100, required=False, allow_null=True)
    times = drf_serializers.IntegerField(min_value=0, max_value=2000, required=False, allow_null=True)
    country = drf_serializers.CharField(max_length=100, required=False, allow_blank=True, default='Âu Mỹ')
    lang = drf_serializers.CharField(max_length=50, required=False, allow_blank=True, default='Vietsub')
    age_rating = drf_serializers.ChoiceField(choices=Movie.AGE_RATING_CHOICES, required=False, default='T16')
    director = drf_serializers.CharField(max_length=200, required=False, allow_blank=True, default='Đang cập nhật')
    schedule_time = drf_serializers.CharField(max_length=20, required=False, allow_blank=True, default='')
    schedule_note = drf_serializers.CharField(max_length=255, required=False, allow_blank=True, default='')
    tmdb_id = drf_serializers.CharField(max_length=50, required=False, allow_blank=True, default='')
    imdb_id = drf_serializers.CharField(max_length=50, required=False, allow_blank=True, default='')
    seo_title = drf_serializers.CharField(max_length=255, required=False, allow_blank=True, default='')
    seo_description = drf_serializers.CharField(required=False, allow_blank=True, default='')
    seo_keywords = drf_serializers.CharField(max_length=500, required=False, allow_blank=True, default='')

    class Meta(AdminMovieWriteSerializer.Meta):
        model = Movie
        fields = [
            'name',
            'origin_name',
            'slug',
            'description',
            'poster_url',
            'thumb_url',
            'backdrop_url',
            'trailer_url',
            'url',
            'hls_url',
            'type',
            'isMovie',
            'is_published',
            'is_featured',
            'genres',
            'country',
            'lang',
            'quality',
            'quality_status',
            'episode_current',
            'total_episodes',
            'episode_total_num',
            'year',
            'release_year',
            'times',
            'age_rating',
            'director',
            'schedule_time',
            'schedule_note',
            'tmdb_id',
            'imdb_id',
            'seo_title',
            'seo_description',
            'seo_keywords',
            'rating',
            'status',
            'lock_metadata',
        ]


@api_view(['GET', 'POST'])
@permission_classes([IsModeratorReadOrEditorWrite])
def getMoviesAdminList(request):
    """Module 2: Danh sách kho phim có tìm kiếm, bộ lọc Phim lẻ/bộ, nhãn, phân trang."""
    if request.method == 'POST':
        return createMovieAdmin(getattr(request, '_request', request))

    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    q = (request.GET.get('q') or '').strip()
    film_type = request.GET.get('type', 'all')
    status_filter = request.GET.get('status', '')
    label_filter = request.GET.get('label', '')
    sort_by = request.GET.get('sort', 'latest')

    qs = Movie.objects.all()

    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(origin_name__icontains=q) | Q(slug__icontains=q))

    if film_type == 'single':
        qs = qs.filter(isMovie=True)
    elif film_type == 'series':
        qs = qs.filter(isMovie=False)

    if status_filter:
        qs = qs.filter(status=status_filter)

    if label_filter:
        qs = qs.filter(labels_json__icontains=label_filter)

    if sort_by == 'views':
        qs = qs.order_by('-views')
    elif sort_by == 'name':
        qs = qs.order_by('name')
    elif sort_by == 'updated':
        qs = qs.order_by('-updatedAt')
    else:
        qs = qs.order_by('-createdAt')

    total = qs.count()
    qs = qs.annotate(episodes_count=Count('episode__number', distinct=True))

    counts = cache.get('admin_movie_counts')
    if not counts:
        counts = {
            'all': Movie.objects.count(),
            'single': Movie.objects.filter(isMovie=True).count(),
            'series': Movie.objects.filter(isMovie=False).count(),
        }
        cache.set('admin_movie_counts', counts, timeout=60)

    try:
        page = max(1, int(request.GET.get('page', 1)))
        page_size = min(100, max(1, int(request.GET.get('page_size', 25))))
    except ValueError:
        page, page_size = 1, 25

    start = (page - 1) * page_size
    end = start + page_size
    movies_slice = qs[start:end]

    results = []
    for m in movies_slice:
        try:
            lbls = json.loads(m.labels_json or '["FHD","Vietsub"]')
        except Exception:
            lbls = ['FHD', 'Vietsub']

        results.append({
            '_id': str(m._id),
            'name': m.name,
            'origin_name': m.origin_name or '',
            'slug': m.slug or '',
            'year': m.year,
            'times': m.times,
            'country': m.country,
            'age_rating': m.age_rating,
            'status': m.status,
            'isMovie': m.isMovie,
            'poster_url': m.poster_url or (m.image.url if m.image else ''),
            'thumb_url': m.thumb_url or '',
            'backdrop_url': m.backdrop_url or '',
            'labels': lbls,
            'quality_status': m.quality_status,
            'views': m.views,
            'rating': str(m.rating),
            'episodes_count': getattr(m, 'episodes_count', 0),
            'lock_metadata': m.lock_metadata,
            'tmdb_id': m.tmdb_id or '',
            'imdb_id': m.imdb_id or '',
            'updatedAt': m.updatedAt.isoformat() if m.updatedAt else '',
            'createdAt': m.createdAt.isoformat(),
        })

    pages = (total + page_size - 1) // page_size if total > 0 else 1
    return Response({
        'results': results,
        'movies': results,
        'page': page,
        'pages': pages,
        'total': total,
        'counts': counts,
    })


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getMovieAdminDetail(request, pk):
    """Lấy chi tiết toàn bộ phim cho Form sửa phim."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã phim không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        m = Movie.objects.get(_id=uid)
    except Movie.DoesNotExist:
        return Response({'detail': 'Phim không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    try:
        lbls = json.loads(m.labels_json or '["FHD","Vietsub"]')
    except Exception:
        lbls = ['FHD', 'Vietsub']

    weekdays = [int(w.strip()) for w in m.schedule_weekdays.split(',') if w.strip().isdigit()] if m.schedule_weekdays else []

    actors_list = [{'id': str(a._id), 'name': a.name, 'avatar_url': a.avatar_url or ''} for a in m.actors.all()]
    directors_list = [{'id': str(d._id), 'name': d.name} for d in m.directors.all()]
    categories_list = [{'id': str(c._id), 'name': c.name, 'slug': c.slug} for c in m.categories.all()]
    collections_list = [{'id': str(c._id), 'name': c.name} for c in m.collections.all()]

    data = {
        '_id': str(m._id),
        'name': m.name,
        'origin_name': m.origin_name or '',
        'slug': m.slug or '',
        'year': m.year,
        'times': m.times,
        'country': m.country,
        'age_rating': m.age_rating,
        'status': m.status,
        'isMovie': m.isMovie,
        'poster_url': m.poster_url or '',
        'thumb_url': m.thumb_url or '',
        'backdrop_url': m.backdrop_url or '',
        'trailer_url': m.trailer_url or '',
        'labels': lbls,
        'quality_status': m.quality_status,
        'description': m.description or '',
        'genres': m.genres or '',
        'director': m.director or '',
        'directors': directors_list,
        'actors': actors_list,
        'categories': categories_list,
        'collections': collections_list,
        'schedule_weekdays': weekdays,
        'schedule_time': m.schedule_time or '',
        'schedule_note': m.schedule_note or '',
        'total_episodes': m.total_episodes or 0,
        'views': m.views,
        'rating': str(m.rating),
        'tmdb_id': m.tmdb_id or '',
        'imdb_id': m.imdb_id or '',
        'tmdb_rating': float(m.tmdb_rating) if m.tmdb_rating else None,
        'lock_metadata': m.lock_metadata,
        'seo_title': m.seo_title or '',
        'seo_description': m.seo_description or '',
        'seo_keywords': m.seo_keywords or '',
        'createdAt': m.createdAt.isoformat(),
        'updatedAt': m.updatedAt.isoformat() if m.updatedAt else '',
    }
    return Response(data)


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def createMovieAdmin(request):
    """Tạo mới một bộ phim qua AdminMovieWriteSerializer (chống Mass Assignment & URL/XSS độc hại)."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data if isinstance(request.data, dict) else {}
    payload = dict(data)
    raw_name = (payload.get('name') or '').strip()
    if not raw_name:
        return Response({'detail': 'Tên phim không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)

    slug = slugify((payload.get('slug') or raw_name).strip().replace('đ', 'd').replace('Đ', 'D'))
    if not slug:
        slug = f"phim-{uuid.uuid4().hex[:8]}"
    orig_slug = slug
    idx = 1
    while Movie.objects.filter(slug=slug).exists():
        slug = f"{orig_slug}-{idx}"
        idx += 1
    payload['slug'] = slug

    ser_cls = _facade_attr('_SafeAdminMovieWriteSerializer', _SafeAdminMovieWriteSerializer)
    ser = ser_cls(data=payload)
    if not ser.is_valid():
        return Response({'detail': 'Dữ liệu phim không hợp lệ.', 'errors': ser.errors}, status=status.HTTP_400_BAD_REQUEST)

    labels = data.get('labels') or ['FHD', 'Vietsub']
    labels_json = json.dumps(labels, ensure_ascii=False) if isinstance(labels, list) else '["FHD","Vietsub"]'
    weekdays = data.get('schedule_weekdays') or []
    weekdays_str = ','.join(str(w) for w in weekdays) if isinstance(weekdays, list) else ''

    # [B-M6] Safely handle concurrent slug check-then-insert IntegrityError with bounded unique suffix retry
    movie = None
    candidate_slug = slug
    for attempt in range(6):
        try:
            with transaction.atomic():
                movie = ser.save(
                    user=user,
                    slug=candidate_slug,
                    labels_json=labels_json,
                    schedule_weekdays=weekdays_str,
                )
            break
        except IntegrityError as exc:
            if attempt >= 5:
                logger.warning("createMovieAdmin failed after slug collision retries for '%s': %s", orig_slug, exc)
                return Response(
                    {'detail': 'Slug phim bị trùng lặp đồng thời. Vui lòng thử lại.'},
                    status=status.HTTP_409_CONFLICT,
                )
            candidate_slug = f"{orig_slug[:230]}-{uuid.uuid4().hex[:6]}"

    cat_ids = _parse_uuid_list_safe(data.get('category_ids') or [])
    if cat_ids:
        movie.categories.set(Category.objects.filter(_id__in=cat_ids))

    coll_ids = _parse_uuid_list_safe(data.get('collection_ids') or [])
    if coll_ids:
        for coll in Collection.objects.filter(_id__in=coll_ids):
            coll.movies.add(movie)

    actor_names = data.get('actor_names') or []
    if isinstance(actor_names, str):
        actor_names = [a.strip() for a in actor_names.split(',') if a.strip()]
    for aname in actor_names:
        aname = str(aname).strip()
        if aname:
            act, _ = Actor.objects.get_or_create(name=aname, defaults={'role': 'actor'})
            movie.actors.add(act)

    _invalidate_movie_cache(str(movie._id), movie.slug)
    _log_admin_action(request, user, 'create_movie', 'Movie', str(movie._id), f"Tạo phim '{movie.name}'")
    return Response({'detail': 'Tạo phim mới thành công!', '_id': str(movie._id)}, status=status.HTTP_201_CREATED)


@api_view(['PUT'])
@permission_classes([IsEditorOrAbove])
@transaction.atomic
def updateMovieAdmin(request, pk):
    """Cập nhật thông tin phim qua AdminMovieWriteSerializer (chống raw setattr)."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã phim không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        movie = Movie.objects.get(_id=uid)
    except Movie.DoesNotExist:
        return Response({'detail': 'Phim không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    old_slug = movie.slug
    data = request.data if isinstance(request.data, dict) else {}
    payload = dict(data)
    if 'slug' in payload and payload['slug']:
        new_slug = slugify(str(payload['slug']).replace('đ', 'd').replace('Đ', 'D'))
        if new_slug and Movie.objects.filter(slug=new_slug).exclude(_id=movie._id).exists():
            new_slug = f"{new_slug}-{uuid.uuid4().hex[:4]}"
        payload['slug'] = new_slug or movie.slug

    ser_cls = _facade_attr('_SafeAdminMovieWriteSerializer', _SafeAdminMovieWriteSerializer)
    ser = ser_cls(movie, data=payload, partial=True)
    if not ser.is_valid():
        return Response({'detail': 'Dữ liệu cập nhật phim không hợp lệ.', 'errors': ser.errors}, status=status.HTTP_400_BAD_REQUEST)

    extra_save_kwargs = {}
    if 'lock_metadata' not in payload:
        extra_save_kwargs['lock_metadata'] = True
    if 'labels' in data:
        extra_save_kwargs['labels_json'] = (
            json.dumps(data['labels'], ensure_ascii=False)
            if isinstance(data['labels'], list)
            else str(data['labels'])
        )
    if 'schedule_weekdays' in data:
        weekdays = data['schedule_weekdays']
        extra_save_kwargs['schedule_weekdays'] = (
            ','.join(str(w) for w in weekdays)
            if isinstance(weekdays, list)
            else str(weekdays)
        )

    movie = ser.save(**extra_save_kwargs)

    if 'category_ids' in data:
        cat_ids = _parse_uuid_list_safe(data.get('category_ids') or [])
        movie.categories.set(Category.objects.filter(_id__in=cat_ids))

    if 'actor_names' in data:
        actor_names = data.get('actor_names') or []
        if isinstance(actor_names, str):
            actor_names = [a.strip() for a in actor_names.split(',') if a.strip()]
        acts = []
        for aname in actor_names:
            aname = str(aname).strip()
            if aname:
                act, _ = Actor.objects.get_or_create(name=aname, defaults={'role': 'actor'})
                acts.append(act)
        movie.actors.set(acts)

    if 'collection_ids' in data:
        coll_ids = _parse_uuid_list_safe(data.get('collection_ids') or [])
        movie.collections.set(Collection.objects.filter(_id__in=coll_ids))

    if old_slug and old_slug != movie.slug:
        from core.models.movies import SlugRedirect
        SlugRedirect.objects.update_or_create(
            old_slug=old_slug,
            defaults={'new_slug': movie.slug}
        )
        _invalidate_movie_cache(str(movie._id), old_slug)

    _invalidate_movie_cache(str(movie._id), movie.slug)
    _log_admin_action(request, user, 'update_movie', 'Movie', str(movie._id), f"Cập nhật phim '{movie.name}'")
    return Response({'detail': 'Cập nhật phim thành công!', '_id': str(movie._id)})


@api_view(['DELETE'])
@permission_classes([IsEditorOrAbove])
def deleteMovieAdmin(request, pk):
    """Xóa hoàn toàn phim và tập phim liên quan."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã phim không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        movie = Movie.objects.get(_id=uid)
        name = movie.name
        m_id = str(movie._id)
        m_slug = movie.slug
        movie.delete()
        _invalidate_movie_cache(m_id, m_slug)
        _log_admin_action(request, user, 'delete_movie', 'Movie', m_id, f"Xóa vĩnh viễn phim '{name}'")
        return Response({'detail': f"Đã xóa vĩnh viễn phim '{name}'!"})
    except Movie.DoesNotExist:
        return Response({'detail': 'Phim không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def bulkMoviesAction(request):
    """Thao tác hàng loạt trên nhiều phim (Xóa, Đổi trạng thái, Thêm nhãn, Khóa)."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    raw_ids = request.data.get('ids') or []
    ids = _parse_uuid_list_safe(raw_ids)
    action = request.data.get('action')
    val = request.data.get('value')

    if not ids or not action:
        return Response({'detail': 'Thiếu danh sách ID hợp lệ hoặc hành động.'}, status=status.HTTP_400_BAD_REQUEST)

    movies = Movie.objects.filter(_id__in=ids)
    movie_pairs = list(movies.values_list('_id', 'slug'))
    affected = len(movie_pairs)
    inv_caches_fn = _facade_attr('invalidate_movie_caches', invalidate_movie_caches)

    def _invalidate_bulk():
        for mid, mslug in movie_pairs:
            inv_caches_fn(movie_id=str(mid), slug=mslug, bump_catalog=False)
        _invalidate_movie_cache()

    if action == 'delete':
        _log_admin_action(
            request, user, 'bulk_delete_movies', 'Movie',
            str([str(i) for i in ids[:10]]), f'Xóa hàng loạt {affected} phim',
        )
        movies.delete()
        _invalidate_bulk()
        return Response({'detail': f"Đã xóa thành công {affected} bộ phim!", 'affected': affected})

    elif action == 'set_status':
        if val in ['ongoing', 'completed', 'upcoming']:
            movies.update(status=val)
            _invalidate_bulk()
            return Response({'detail': f"Đã chuyển trạng thái {affected} phim sang '{val}'!", 'affected': affected})

    elif action == 'lock':
        movies.update(lock_metadata=True)
        _invalidate_bulk()
        return Response({'detail': f"Đã khóa bảo vệ metadata cho {affected} phim!", 'affected': affected})

    elif action == 'unlock':
        movies.update(lock_metadata=False)
        _invalidate_bulk()
        return Response({'detail': f"Đã mở khóa metadata cho {affected} phim!", 'affected': affected})

    elif action == 'add_label' and val:
        for m in movies:
            try:
                lbls = json.loads(m.labels_json or '[]')
            except Exception:
                lbls = []
            if val not in lbls:
                lbls.append(val)
                m.labels_json = json.dumps(lbls, ensure_ascii=False)
                m.save(update_fields=['labels_json'])
        _invalidate_bulk()
        return Response({'detail': f"Đã gắn nhãn '{val}' cho {affected} phim!", 'affected': affected})

    return Response({'detail': 'Hành động không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET'])
@permission_classes([IsEditorOrAbove])
def searchTmdb(request):
    """Tìm kiếm phim trên TMDB API (strict allowlist media_type in ('movie', 'tv'))."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    q = (request.GET.get('q') or '').strip()[:200]
    media_type = str(request.GET.get('type', 'movie') or 'movie').strip().lower()
    if media_type not in _ALLOWED_TMDB_MEDIA_TYPES:
        return Response(
            {'detail': "Tham số 'type' không hợp lệ. Chỉ chấp nhận 'movie' hoặc 'tv'."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not q:
        return Response([])

    tmdb_key = (os.getenv('TMDB_API_KEY') or getattr(settings, 'TMDB_API_KEY', '') or '').strip()
    if not tmdb_key:
        tmdb_key_obj = SystemSetting.objects.filter(key='tmdb_api_key').first()
        tmdb_key = tmdb_key_obj.value.strip() if tmdb_key_obj and tmdb_key_obj.value else ''

    if not tmdb_key:
        return Response(
            {'detail': 'TMDB_API_KEY chưa được cấu hình. Vui lòng cấu hình TMDB API Key trong Cài đặt hệ thống.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE
        )

    requests_mod = _facade_attr('requests', requests)
    try:
        resp = requests_mod.get(
            f"https://api.themoviedb.org/3/search/{media_type}",
            params={'api_key': tmdb_key, 'query': q, 'language': 'vi-VN'},
            headers={'User-Agent': 'MeoPhim-API/1.0'},
            timeout=5,
            allow_redirects=False,
        )
        resp.raise_for_status()
        data = resp.json()
        results = []
        for item in data.get('results', [])[:10]:
            results.append({
                'tmdb_id': str(item.get('id')),
                'type': media_type,
                'title': item.get('title') or item.get('name'),
                'original_title': item.get('original_title') or item.get('original_name'),
                'year': (item.get('release_date') or item.get('first_air_date') or '2026')[:4],
                'poster_url': f"https://image.tmdb.org/t/p/w500{item.get('poster_path')}" if item.get('poster_path') else '',
                'overview': item.get('overview', ''),
            })
        return Response(results)
    except Exception as e:
        logger.warning("searchTmdb error: %s", type(e).__name__)
        return Response({'detail': 'Không thể kết nối tìm kiếm dữ liệu TMDB lúc này.'}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def fetchTmdbMetadata(request):
    """Lấy toàn bộ thông tin chi tiết phim từ TMDB bằng TMDB ID (strict media_type & numeric tmdb_id)."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    tmdb_id = str(request.data.get('tmdb_id') or '').strip()
    media_type = str(request.data.get('type', 'movie') or 'movie').strip().lower()
    if media_type not in _ALLOWED_TMDB_MEDIA_TYPES:
        return Response(
            {'detail': "Tham số 'type' không hợp lệ. Chỉ chấp nhận 'movie' hoặc 'tv'."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not tmdb_id or not tmdb_id.isdigit() or len(tmdb_id) > 12:
        return Response({'detail': 'Vui lòng cung cấp mã TMDB ID dạng số hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    tmdb_key = (os.getenv('TMDB_API_KEY') or getattr(settings, 'TMDB_API_KEY', '') or '').strip()
    if not tmdb_key:
        tmdb_key_obj = SystemSetting.objects.filter(key='tmdb_api_key').first()
        tmdb_key = tmdb_key_obj.value.strip() if tmdb_key_obj and tmdb_key_obj.value else ''

    if not tmdb_key:
        return Response({
            'detail': 'Chưa cấu hình TMDB API Key. Vui lòng vào Cài Đặt Hệ Thống -> Nhập TMDB API Key để sử dụng tính năng này.'
        }, status=status.HTTP_400_BAD_REQUEST)

    requests_mod = _facade_attr('requests', requests)
    try:
        resp = requests_mod.get(
            f"https://api.themoviedb.org/3/{media_type}/{tmdb_id}",
            params={
                'api_key': tmdb_key,
                'language': 'vi-VN',
                'append_to_response': 'credits,videos',
            },
            headers={'User-Agent': 'MeoPhim-API/1.0'},
            timeout=6,
            allow_redirects=False,
        )
        resp.raise_for_status()
        data = resp.json()

        name = data.get('title') or data.get('name')
        origin_name = data.get('original_title') or data.get('original_name')
        overview = data.get('overview') or ''
        date_str = data.get('release_date') or data.get('first_air_date') or '2026'
        year = int(date_str[:4]) if len(date_str) >= 4 and date_str[:4].isdigit() else 2026
        runtime = data.get('runtime') or (data.get('episode_run_time', [45])[0] if data.get('episode_run_time') else 120)
        genres = [g.get('name') for g in data.get('genres', [])]
        tmdb_rating = round(data.get('vote_average', 0.0), 1)

        poster_path = data.get('poster_path')
        backdrop_path = data.get('backdrop_path')
        poster_url = f"https://image.tmdb.org/t/p/w500{poster_path}" if poster_path else ''
        backdrop_url = f"https://image.tmdb.org/t/p/original{backdrop_path}" if backdrop_path else ''

        trailer_url = ''
        for v in data.get('videos', {}).get('results', []):
            if v.get('site') == 'YouTube' and v.get('type') in ['Trailer', 'Teaser']:
                trailer_url = f"https://www.youtube.com/embed/{v.get('key')}"
                break

        credits = data.get('credits', {})
        actors = []
        for c in credits.get('cast', [])[:8]:
            actors.append({
                'name': c.get('name'),
                'character': c.get('character', ''),
                'avatar_url': f"https://image.tmdb.org/t/p/w185{c.get('profile_path')}" if c.get('profile_path') else '',
            })

        directors = []
        for c in credits.get('crew', []):
            if c.get('job') == 'Director':
                directors.append(c.get('name'))

        return Response({
            'tmdb_id': tmdb_id,
            'imdb_id': data.get('imdb_id', ''),
            'type': media_type,
            'name': name,
            'origin_name': origin_name,
            'description': overview,
            'year': year,
            'times': runtime,
            'country': data.get('production_countries', [{}])[0].get('name', 'Âu Mỹ'),
            'tmdb_rating': tmdb_rating,
            'poster_url': poster_url,
            'backdrop_url': backdrop_url,
            'trailer_url': trailer_url,
            'genres': genres,
            'directors': directors,
            'actors': actors,
            'status': 'completed' if media_type == 'movie' else 'ongoing',
            'age_rating': 'T16',
            'total_episodes': data.get('number_of_episodes', 0),
        })
    except Exception as e:
        logger.warning("fetchTmdbMetadata error: %s", type(e).__name__)
        return Response({'detail': 'Không thể kết nối lấy metadata từ TMDB lúc này.'}, status=status.HTTP_400_BAD_REQUEST)
