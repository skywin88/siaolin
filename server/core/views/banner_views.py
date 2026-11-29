import logging
import re

from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.cache_keys import invalidate_hero_caches
from core.models import PromoBanner
from core.permissions import IsAdminOrSuperAdmin, authenticate_request_user
from core.serializers import PromoBannerSerializer
from core.write_serializers import PromoBannerAdminWriteSerializer

logger = logging.getLogger('core.banner_views')

_PLACEMENT_KEY_RE = re.compile(r'^[a-zA-Z0-9_-]{2,64}$')


@api_view(['GET'])
@permission_classes([AllowAny])
def get_public_banner(request, placement_key: str):
    """
    GET /api/banners/<placement_key>/
    Public endpoint.
    Checks is_active=True and timeframe starts_at <= now <= ends_at.
    Returns banner data or 404 if not found/inactive.
    """
    now = timezone.now()
    banner = PromoBanner.objects.filter(
        placement_key=placement_key,
        is_active=True,
    ).filter(
        Q(starts_at__isnull=True) | Q(starts_at__lte=now)
    ).filter(
        Q(ends_at__isnull=True) | Q(ends_at__gte=now)
    ).first()

    if not banner:
        # Auto-seed default home_vip_promo if requested and missing
        if placement_key == 'home_vip_promo':
            try:
                seeded_banner, _ = PromoBanner.seed_default_home_vip_promo()
                if seeded_banner and seeded_banner.is_active:
                    starts_ok = not seeded_banner.starts_at or seeded_banner.starts_at <= now
                    ends_ok = not seeded_banner.ends_at or seeded_banner.ends_at >= now
                    if starts_ok and ends_ok:
                        return Response(PromoBannerSerializer(seeded_banner).data)
            except Exception as exc:
                logger.warning("Failed to seed/fallback default home_vip_promo: %s", exc)

        return Response(
            {'detail': f"Banner '{placement_key}' not found or inactive."},
            status=status.HTTP_404_NOT_FOUND,
        )

    serializer = PromoBannerSerializer(banner)
    return Response(serializer.data, status=status.HTTP_200_OK)


@api_view(['GET', 'POST'])
@permission_classes([IsAdminOrSuperAdmin])
def list_admin_banners(request):
    """
    GET /api/admin/banners/
    Admin/SuperAdmin only. Returns all banners.
    POST /api/admin/banners/
    Admin/SuperAdmin only. Creates a new banner validated via PromoBannerAdminWriteSerializer.
    """
    admin_user, _ = authenticate_request_user(request)

    if request.method == 'GET':
        banners = PromoBanner.objects.select_related('updated_by').order_by('-created_at')
        serializer = PromoBannerSerializer(banners, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    data = dict(request.data) if isinstance(request.data, dict) else {}
    placement_key = str(data.get('placement_key') or '').strip()
    if not placement_key or not _PLACEMENT_KEY_RE.fullmatch(placement_key):
        return Response(
            {'placement_key': ['placement_key không hợp lệ (chỉ gồm chữ, số, _, -; dài 2-64 ký tự).']},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if PromoBanner.objects.filter(placement_key=placement_key).exists():
        return Response(
            {'placement_key': [f"Banner '{placement_key}' đã tồn tại."]},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not data.get('primary_cta_url'):
        data['primary_cta_url'] = '/profile?tab=vip'

    serializer = PromoBannerAdminWriteSerializer(data=data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    banner = serializer.save(placement_key=placement_key, updated_by=admin_user)
    invalidate_hero_caches()
    return Response(PromoBannerSerializer(banner).data, status=status.HTTP_201_CREATED)


@api_view(['GET', 'PUT', 'PATCH'])
@permission_classes([IsAdminOrSuperAdmin])
def update_admin_banner(request, placement_key: str):
    """
    GET /api/admin/banners/<placement_key>/
    PUT/PATCH /api/admin/banners/<placement_key>/
    Admin/SuperAdmin only. Validated through PromoBannerAdminWriteSerializer.
    """
    admin_user, _ = authenticate_request_user(request)

    banner = PromoBanner.objects.filter(placement_key=placement_key).first()

    if request.method == 'GET':
        if not banner:
            if placement_key == 'home_vip_promo':
                banner, _ = PromoBanner.seed_default_home_vip_promo()
            else:
                return Response(
                    {'detail': f"Banner '{placement_key}' not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        return Response(PromoBannerSerializer(banner).data, status=status.HTTP_200_OK)

    if not _PLACEMENT_KEY_RE.fullmatch(str(placement_key or '').strip()):
        return Response({'detail': 'placement_key không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    data = dict(request.data) if isinstance(request.data, dict) else {}
    if 'primary_cta_url' in data and not str(data.get('primary_cta_url') or '').strip():
        data['primary_cta_url'] = '/profile?tab=vip'
    if not banner:
        banner = PromoBanner(
            placement_key=placement_key,
            title=str(data.get('title') or placement_key).strip()[:255],
            primary_cta_url='/profile?tab=vip',
        )
        if not data.get('primary_cta_url'):
            data['primary_cta_url'] = '/profile?tab=vip'

    serializer = PromoBannerAdminWriteSerializer(banner, data=data, partial=True)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    updated_banner = serializer.save(updated_by=admin_user)
    invalidate_hero_caches()
    return Response(PromoBannerSerializer(updated_banner).data, status=status.HTTP_200_OK)
