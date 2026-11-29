import hashlib
import random
import time

from django.core.cache import cache
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.db.models import Case, IntegerField, Q, Value, When
from django.utils.text import slugify
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from core.cache_keys import get_movie_catalog_version
from core.middleware import get_client_ip
from core.models import Movie
from core.serializers import MovieCardSerializer

from ._helpers import (
    SORT_ALLOWLIST,
    _apply_taxonomy_and_chieurap_filters,
    _facade_attr,
    _get_movie_catalog_version,
    _is_admin_refresh_allowed,
    _rotate_movie_pool,
    resolve_search_intent,
)

_EMPTY_FILTER_VALUES = ('', 'all', 'tat-ca', 'tat_ca', 'undefined', 'null')


class SearchCatalogThrottle(ScopedRateThrottle):
    """
    Giới hạn tốc độ tìm kiếm phim (60 req/phút/IP) để chống DoS Full-Table Scan ILIKE.
    Chỉ kích hoạt khi request thực sự có tham số query (q/keyword/search).
    """

    scope = 'search'

    def get_ident(self, request):
        return _facade_attr('get_client_ip', get_client_ip)(request)

    def allow_request(self, request, view):
        params = getattr(request, 'query_params', None)
        if params is None:
            params = getattr(request, 'GET', {})
        q = (
            params.get('q')
            or params.get('keyword')
            or params.get('search')
            or ''
        ).strip()
        if not q:
            return True
        if not getattr(view, self.scope_attr, None):
            setattr(view, self.scope_attr, self.scope)
        return super().allow_request(request, view)


class SearchSuggestionsThrottle(ScopedRateThrottle):
    """Giới hạn tốc độ gợi ý tìm kiếm (60 req/phút/IP)."""

    scope = 'search'

    def get_ident(self, request):
        return _facade_attr('get_client_ip', get_client_ip)(request)

    def allow_request(self, request, view):
        if not getattr(view, self.scope_attr, None):
            setattr(view, self.scope_attr, self.scope)
        return super().allow_request(request, view)


def _clean_filter_param(raw_value: str, *, include_taxonomy_all: bool = True) -> str:
    """Normalize empty or placeholder filter query param strings to ''."""
    empty_tokens = _EMPTY_FILTER_VALUES if include_taxonomy_all else ('', 'undefined', 'null')
    return '' if raw_value.lower() in empty_tokens else raw_value


@api_view(['GET'])
@permission_classes([AllowAny])
@throttle_classes([SearchCatalogThrottle])
def getMovies(request):
    raw_query = (request.query_params.get('q') or request.query_params.get('keyword') or request.query_params.get('search') or '').strip()
    raw_genre = (request.query_params.get('genre') or '').strip()
    raw_country = (request.query_params.get('country') or '').strip()
    raw_chieurap = (request.query_params.get('chieurap') or '').strip()
    raw_sort = (request.query_params.get('sort') or request.query_params.get('order_by') or request.query_params.get('sort_by') or '').strip()
    page = request.query_params.get('page') or 1

    # Chuẩn hóa giá trị rỗng/mặc định
    genre = _clean_filter_param(raw_genre)
    country = _clean_filter_param(raw_country)
    chieurap = raw_chieurap.lower() in ('1', 'true', 'yes', 'chieurap')

    # Sort allowlist validation (prevent SQL injection)
    sort_key = raw_sort.lower() if raw_sort else 'latest'
    if sort_key not in SORT_ALLOWLIST:
        return Response(
            {'detail': f"Invalid sort parameter '{raw_sort}'. Allowed: {', '.join(SORT_ALLOWLIST.keys())}"},
            status=status.HTTP_400_BAD_REQUEST
        )

    cache_obj = _facade_attr('cache', cache)
    movie_cls = _facade_attr('Movie', Movie)
    catalog_ver = _facade_attr('_get_movie_catalog_version', _get_movie_catalog_version)()
    cache_hash = hashlib.md5(f"movies_v5_{raw_query}_{genre}_{country}_{chieurap}_{sort_key}_p{page}".encode('utf-8')).hexdigest()
    cache_key = f"movies_v5_cv{catalog_ver}_{cache_hash}"
    cached_data = cache_obj.get(cache_key)
    if cached_data:
        resp = Response(cached_data)
        resp['Cache-Control'] = 'public, s-maxage=60, stale-while-revalidate=300'
        return resp

    # Singleflight lock to prevent cache stampede under high concurrency
    lock_key = f"lock_{cache_key}"
    acquired = bool(cache_obj.add(lock_key, "1", timeout=10))
    if not acquired:
        for _ in range(3):
            time.sleep(0.04)
            cached_data = cache_obj.get(cache_key)
            if cached_data:
                resp = Response(cached_data)
                resp['Cache-Control'] = 'public, s-maxage=60, stale-while-revalidate=300'
                return resp

    try:
        qs = movie_cls.objects.filter(is_published=True)

        # Intent Resolver on search text
        search_keyword = None
        if raw_query:
            intent = _facade_attr('resolve_search_intent', resolve_search_intent)(raw_query)
            if intent:
                intent_type, intent_val = intent
                if intent_type == 'genre':
                    genre = intent_val
                elif intent_type == 'country':
                    country = intent_val
                elif intent_type == 'chieurap':
                    chieurap = True
            else:
                search_keyword = raw_query

        qs = _apply_taxonomy_and_chieurap_filters(qs, genre=genre, country=country, chieurap=chieurap)

        # When search text is NOT an intent: filter ONLY on title fields (DO NOT search content or long description fields)
        if search_keyword:
            qs = qs.filter(Q(name__icontains=search_keyword) | Q(origin_name__icontains=search_keyword))

        # Apply sort allowlist
        qs = qs.order_by(*SORT_ALLOWLIST[sort_key]).distinct()

        # Defend against heavy field overfetching in movie listings
        qs = qs.only(
            '_id', 'name', 'slug', 'origin_name', 'poster_url', 'thumb_url',
            'backdrop_url', 'hero_backdrop_url', 'card_backdrop_url', 'image',
            'total_episodes', 'episode_current', 'episode_total', 'rating',
            'year', 'quality_status', 'labels_json', 'isMovie', 'stream_type',
            'views', 'numReviews', 'times', 'genres', 'country', 'trailer_url',
            'hero_video_source_url', 'hero_video_desktop_url', 'hero_video_mobile_url',
            'hero_video_status', 'hero_video_clip_start', 'hero_video_clip_length',
            'releasedAt', 'createdAt',
        )

        paginator = Paginator(qs, 15)
        try:
            movies_page = paginator.page(page)
        except PageNotAnInteger:
            movies_page = paginator.page(1)
            page = 1
        except EmptyPage:
            movies_page = paginator.page(paginator.num_pages)
            page = paginator.num_pages

        serializer = MovieCardSerializer(movies_page, many=True, context={'request': request})
        response_data = {
            'movies': serializer.data,
            'page': int(page),
            'pages': paginator.num_pages,
            'total': paginator.count,
        }
        cache_obj.set(cache_key, response_data, timeout=180)
        resp = Response(response_data)
        resp['Cache-Control'] = 'public, s-maxage=60, stale-while-revalidate=300'
        return resp
    finally:
        if acquired:
            try:
                cache_obj.delete(lock_key)
            except Exception:
                pass


@api_view(['GET'])
@permission_classes([AllowAny])
def getTopMovies(request):
    raw_refresh = request.GET.get('refresh') == '1' or request.query_params.get('refresh') == '1' or request.query_params.get('random') == '1'
    is_refresh = raw_refresh and _facade_attr('_is_admin_refresh_allowed', _is_admin_refresh_allowed)(request)
    cache_obj = _facade_attr('cache', cache)
    movie_cls = _facade_attr('Movie', Movie)
    rotate_pool_fn = _facade_attr('_rotate_movie_pool', _rotate_movie_pool)
    catalog_ver = _facade_attr('_get_movie_catalog_version', _get_movie_catalog_version)()

    if is_refresh:
        slot_seed = int(time.time() * 1000) % 10000000
        cache_key = None
        seconds_remaining = 180
    else:
        slot_seed = int(time.time() // 180)
        seconds_remaining = max(1, 180 - int(time.time() % 180))
        cache_key = f"top_movies_list_slot_3m_{slot_seed}_cv{catalog_ver}"
        cached_data = cache_obj.get(cache_key)
        if cached_data:
            resp = Response(cached_data)
            resp['Cache-Control'] = 'public, s-maxage=60, stale-while-revalidate=300'
            return resp

    base_qs = movie_cls.objects.filter(is_published=True).exclude(
        (Q(poster_url__isnull=True) | Q(poster_url='')) &
        (Q(thumb_url__isnull=True) | Q(thumb_url=''))
    ).order_by('-updatedAt', '-createdAt')

    movies = rotate_pool_fn(base_qs, slot_seed + 77, limit=8, pool_size=240)
    if not movies:
        movies = rotate_pool_fn(movie_cls.objects.filter(is_published=True).order_by('-updatedAt', '-createdAt'), slot_seed + 77, limit=8, pool_size=240)
    serializer = MovieCardSerializer(movies, many=True, context={'request': request})
    if cache_key:
        cache_obj.set(cache_key, serializer.data, timeout=seconds_remaining)
    resp = Response(serializer.data)
    resp['Cache-Control'] = 'public, s-maxage=60, stale-while-revalidate=300'
    return resp


@api_view(['GET'])
@permission_classes([AllowAny])
@throttle_classes([SearchSuggestionsThrottle])
def getSearchSuggestions(request):
    """Realtime Debounce Search Suggestions (hỗ trợ tiếng Việt có dấu & không dấu + xếp hạng match_rank)."""
    q = (request.query_params.get('q') or '').strip()[:80]
    if not q:
        return Response([])

    cache_obj = _facade_attr('cache', cache)
    movie_cls = _facade_attr('Movie', Movie)
    catalog_ver = _facade_attr('get_movie_catalog_version', get_movie_catalog_version)()
    q_hash = hashlib.md5(q.lower().encode('utf-8')).hexdigest()[:16]
    cache_key = f"search_suggest_v2_v{catalog_ver}_{q_hash}"
    cached = cache_obj.get(cache_key)
    if cached is not None:
        return Response(cached)

    q_slug = slugify(q.replace('đ', 'd').replace('Đ', 'd'))
    filter_q = Q(name__icontains=q) | Q(origin_name__icontains=q) | Q(genres__icontains=q)
    if q_slug:
        filter_q |= Q(slug__icontains=q_slug)

    prefix_q = Q(name__istartswith=q) | Q(origin_name__istartswith=q)
    if q_slug:
        prefix_q |= Q(slug__istartswith=q_slug)

    qs = (
        movie_cls.objects.filter(is_published=True).filter(filter_q)
        .annotate(
            match_rank=Case(
                When(prefix_q, then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            )
        )
        .order_by('match_rank', '-views', '-createdAt')[:8]
    )

    from core.services.cdn_rewriter import rewrite_image_to_cdn
    results = []
    for m in qs:
        results.append({
            '_id': str(m._id),
            'name': m.name,
            'origin_name': m.origin_name or '',
            'slug': m.slug or '',
            'poster_url': rewrite_image_to_cdn(m.poster_url or (m.image.url if m.image else '/images/placeholder.png')),
            'thumb_url': rewrite_image_to_cdn(m.thumb_url or m.poster_url or ''),
            'year': m.year or (m.releasedAt.year if m.releasedAt else 2026),
            'isMovie': m.isMovie,
            'rating': str(m.rating or '5.0'),
            'quality_status': m.quality_status or 'Full HD',
            'country': m.country or 'Âu Mỹ',
        })
    cache_obj.set(cache_key, results, timeout=180)
    return Response(results)


@api_view(['GET'])
@permission_classes([AllowAny])
def getRandomMovie(request):
    """Lấy ngẫu nhiên 1 bộ phim bất kỳ qua B-Tree Primary Key Index (<1ms) để người xem khám phá ngay."""
    cache_obj = _facade_attr('cache', cache)
    movie_cls = _facade_attr('Movie', Movie)
    movie_ids = cache_obj.get('all_movie_ids_v1')
    if not movie_ids:
        movie_ids = list(movie_cls.objects.filter(is_published=True).values_list('_id', flat=True))
        if not movie_ids:
            return Response({'detail': 'Chưa có phim trong hệ thống'}, status=status.HTTP_404_NOT_FOUND)
        cache_obj.set('all_movie_ids_v1', movie_ids, timeout=600)

    chosen_id = random.choice(movie_ids)
    movie = movie_cls.objects.filter(_id=chosen_id, is_published=True).first() or movie_cls.objects.filter(is_published=True).first()
    if not movie:
        return Response({'detail': 'Chưa có phim trong hệ thống'}, status=status.HTTP_404_NOT_FOUND)

    from core.services.cdn_rewriter import rewrite_image_to_cdn
    return Response({
        '_id': str(movie._id),
        'slug': movie.slug,
        'name': movie.name,
        'origin_name': movie.origin_name or '',
        'year': movie.year,
        'isMovie': movie.isMovie,
        'rating': str(movie.rating or '5.0'),
        'poster_url': rewrite_image_to_cdn(movie.poster_url or movie.thumb_url or ''),
    })


@api_view(['GET'])
@permission_classes([AllowAny])
def getFilteredMovies(request):
    """Trang Lọc Phim (/loc-phim) với URL Query Params động, Pagination & RAM Cache 180s."""
    raw_genre = (request.query_params.get('genre') or '').strip()[:50]
    raw_country = (request.query_params.get('country') or '').strip()[:50]
    raw_year = (request.query_params.get('year') or '').strip()[:20]
    raw_type = (request.query_params.get('type') or '').strip()[:20]  # single | series
    raw_chieurap = (request.query_params.get('chieurap') or '').strip()[:20]
    sort_by = (request.query_params.get('sort') or request.query_params.get('order_by') or 'latest').strip()[:20]
    raw_keyword = (request.query_params.get('q') or request.query_params.get('keyword') or '').strip()[:100]

    # Chuẩn hóa giá trị rỗng/mặc định: bỏ qua 'all', 'tat-ca', 'undefined', 'null'
    genre = _clean_filter_param(raw_genre)
    country = _clean_filter_param(raw_country)
    year = _clean_filter_param(raw_year)
    movie_type = _clean_filter_param(raw_type)
    chieurap = raw_chieurap.lower() in ('1', 'true', 'yes', 'chieurap')
    keyword = _clean_filter_param(raw_keyword, include_taxonomy_all=False)

    # Sort allowlist validation (prevent SQL injection)
    sort_key = sort_by.lower() if sort_by else 'latest'
    if sort_key not in SORT_ALLOWLIST:
        return Response(
            {'detail': f"Invalid sort parameter '{sort_by}'. Allowed: {', '.join(SORT_ALLOWLIST.keys())}"},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        page = max(1, int(request.query_params.get('page') or 1))
    except ValueError:
        page = 1

    raw_limit = request.query_params.get('limit')
    try:
        page_size = max(12, min(48, int(raw_limit))) if raw_limit not in (None, '') else 24
    except (TypeError, ValueError):
        page_size = 24

    cache_obj = _facade_attr('cache', cache)
    movie_cls = _facade_attr('Movie', Movie)
    catalog_ver = _facade_attr('_get_movie_catalog_version', _get_movie_catalog_version)()
    cache_hash = hashlib.md5(f"{genre}_{country}_{year}_{movie_type}_{chieurap}_{sort_key}_{keyword.lower()}_p{page}_l{page_size}".encode('utf-8')).hexdigest()
    cache_key = f"filter_v5_cv{catalog_ver}_{cache_hash}"
    cached_resp = cache_obj.get(cache_key)
    if cached_resp is not None:
        resp = Response(cached_resp)
        resp['Cache-Control'] = 'public, s-maxage=60, stale-while-revalidate=300'
        return resp

    qs = movie_cls.objects.filter(is_published=True)

    # Intent Resolver on keyword/q
    if keyword:
        intent = _facade_attr('resolve_search_intent', resolve_search_intent)(keyword)
        if intent:
            intent_type, intent_val = intent
            if intent_type == 'genre':
                genre = intent_val
            elif intent_type == 'country':
                country = intent_val
            elif intent_type == 'chieurap':
                chieurap = True
            keyword = ''
        else:
            # Filter ONLY on title fields; DO NOT search content or long description fields
            qs = qs.filter(Q(name__icontains=keyword) | Q(origin_name__icontains=keyword))

    qs = _apply_taxonomy_and_chieurap_filters(qs, genre=genre, country=country, chieurap=chieurap)

    if year:
        if year == 'before_2020':
            qs = qs.filter(Q(year__lt=2020) | Q(releasedAt__year__lt=2020))
        elif year.isdigit():
            y = int(year)
            qs = qs.filter(Q(year=y) | Q(releasedAt__year=y))

    norm_movie_type = movie_type.lower()
    if norm_movie_type in ('single', 'movie', 'phim-le', 'phim_le'):
        qs = qs.filter(Q(type='single') | (Q(isMovie=True) & ~Q(type__in=['hoathinh', 'tvshows'])))
    elif norm_movie_type in ('series', 'phim-bo', 'phim_bo'):
        qs = qs.filter(Q(type='series') | Q(isMovie=False, type=''))
    elif norm_movie_type in ('tvshows', 'tvshow', 'tv-shows', 'tv-show', 'tv_shows', 'tv_show'):
        qs = qs.filter(type='tvshows')
    elif norm_movie_type in ('hoathinh', 'hoat-hinh', 'hoat_hinh', 'anime', 'animation'):
        qs = qs.filter(Q(type='hoathinh') | Q(genres__icontains='Hoạt Hình') | Q(genres__icontains='Anime'))

    qs = qs.order_by(*SORT_ALLOWLIST[sort_key]).distinct()

    paginator = Paginator(qs, page_size)
    try:
        movies_page = paginator.page(page)
    except PageNotAnInteger:
        page = 1
        movies_page = paginator.page(1)
    except EmptyPage:
        page = max(1, paginator.num_pages)
        movies_page = paginator.page(page)

    serializer = MovieCardSerializer(movies_page, many=True, context={'request': request})
    resp_data = {
        'movies': serializer.data,
        'page': page,
        'pages': paginator.num_pages,
        'total': paginator.count,
        'limit': page_size,
    }
    cache_obj.set(cache_key, resp_data, timeout=180)
    resp = Response(resp_data)
    resp['Cache-Control'] = 'public, s-maxage=60, stale-while-revalidate=300'
    return resp
