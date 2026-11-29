import logging
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.core.cache import cache

from core.models import Actor
from core.serializers import ActorDetailSerialize, ActorSerializer

logger = logging.getLogger(__name__)


@api_view(['GET'])
@permission_classes([AllowAny])
def getActors(request):
    """Danh sách diễn viên có phân trang & caching để chống quá tải server."""
    page = request.query_params.get('page', 1)
    keyword = (request.query_params.get('keyword') or '').strip()
    cache_key = f"actors_list_{keyword}_{page}"
    cached_data = cache.get(cache_key)
    if cached_data is not None:
        return Response(cached_data)

    qs = Actor.objects.all().order_by('-has_real_avatar', '-movie_count', 'name')
    if keyword:
        qs = qs.filter(name__icontains=keyword)

    paginator = Paginator(qs, 24)
    try:
        actors = paginator.page(page)
    except (PageNotAnInteger, EmptyPage):
        actors = paginator.page(1)
        page = 1

    serializer = ActorSerializer(actors, many=True)
    resp = {
        'actors': serializer.data,
        'page': int(page),
        'pages': paginator.num_pages,
        'total': paginator.count,
    }
    cache.set(cache_key, resp, timeout=300)
    return Response(resp)


@api_view(['GET'])
@permission_classes([AllowAny])
def getActor(request, pk):
    """Chi tiết diễn viên theo ID."""
    cache_key = f"actor_detail_{pk}"
    cached = cache.get(cache_key)
    if cached is not None:
        return Response(cached)

    try:
        actor = Actor.objects.get(_id=pk)
        serializer = ActorDetailSerialize(actor, many=False)
        cache.set(cache_key, serializer.data, timeout=600)
        return Response(serializer.data)
    except Actor.DoesNotExist:
        return Response({'detail': 'Actor not found'}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        logger.warning("Failed to fetch actor %s: %s", pk, e)
        return Response({'detail': 'Invalid actor identifier'}, status=status.HTTP_400_BAD_REQUEST)
