import time
import uuid

from django.core.cache import cache
from django.db.models import Q
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.cache_keys import CURATED_DASHBOARD_STALE_KEY
from core.models import Movie, Review
from core.serializers import MovieCardSerializer, ReviewMiniSerializer

from ._helpers import (
    RAW_COUNTRY_LOOKUP,
    RAW_GENRE_LOOKUP,
    _build_taxonomy_filter_q,
    _facade_attr,
    _get_movie_catalog_version,
    _is_admin_refresh_allowed,
    _rotate_movie_pool,
)


def _enrich_fallback_hero_card(card: dict) -> dict:
    """Normalize a fallback MovieCard dict into the full Hero Showcase payload contract."""
    from core.services.cdn_rewriter import rewrite_hero_video_to_cdn

    c = dict(card)
    img = c.get('hero_backdrop_url') or c.get('card_backdrop_url') or c.get('backdrop_url') or c.get('thumb_url') or c.get('poster_url') or ''
    title_val = c.get('name') or ''
    desc_val = c.get('description') or ''
    cta_val = f"/movie/{c.get('slug') or c.get('_id')}" if (c.get('slug') or c.get('_id')) else '/phimhay'
    vid_val = (
        rewrite_hero_video_to_cdn(c.get('preview_video_url') or '')
        or rewrite_hero_video_to_cdn(c.get('trailer_url') or '')
    )
    c['title'] = title_val
    c['subtitle'] = ''
    c['image_url'] = img
    c['hero_backdrop_url'] = img
    c['custom_backdrop'] = img
    c['cta_link'] = cta_val
    c['video_url'] = vid_val
    c['preview_video_url'] = vid_val
    c['resolved_image_url'] = img
    c['resolved_title'] = title_val
    c['resolved_description'] = desc_val
    c['resolved_badge'] = ''
    c['resolved_cta_link'] = cta_val
    c['resolved_video_url'] = vid_val
    c.setdefault('hero_video_source_url', '')
    c.setdefault('hero_video_desktop_url', '')
    c.setdefault('hero_video_mobile_url', '')
    c.setdefault('hero_video_status', 'NONE')
    c.setdefault('hero_video_clip_start', 0)
    c.setdefault('hero_video_clip_length', 35)
    c.setdefault('title_logo_url', '')
    c.setdefault('title_logo_x', 0.0)
    c.setdefault('title_logo_y', 0.0)
    c.setdefault('title_logo_scale', 1.0)
    return c


def _rotated_section(
    published_qs,
    *,
    kind: str,
    slug: str,
    field_name: str,
    lookup_map: dict,
    slot_seed: int,
    offset: int,
    limit: int = 16,
    pool_size: int = 300,
):
    """Fetch a rotated dashboard rail filtered by a single country or genre taxonomy slug."""
    rotate_pool_fn = _facade_attr('_rotate_movie_pool', _rotate_movie_pool)
    build_taxonomy_q = _facade_attr('_build_taxonomy_filter_q', _build_taxonomy_filter_q)
    filtered = published_qs.filter(
        build_taxonomy_q(kind=kind, raw_value=slug, field_name=field_name, lookup_map=lookup_map)
    ).order_by('-createdAt')
    return rotate_pool_fn(filtered, slot_seed + offset, limit=limit, pool_size=pool_size)


@api_view(['GET'])
@permission_classes([AllowAny])
def getCuratedDashboard(request):
    """
    API tổng hợp toàn diện cho Dashboard Trang Chủ (Netflix/Phimmoi VIP style)
    Bao gồm Hero Showcase (đồng bộ 100% SSOT với HeroBannerItem của Admin),
    các cụm chủ đề điện ảnh theo quốc gia, thể loại, đánh giá cộng đồng thực tế và bảng xếp hạng.
    """
    cache_obj = _facade_attr('cache', cache)
    movie_cls = _facade_attr('Movie', Movie)
    review_cls = _facade_attr('Review', Review)
    rotate_pool_fn = _facade_attr('_rotate_movie_pool', _rotate_movie_pool)
    build_taxonomy_q = _facade_attr('_build_taxonomy_filter_q', _build_taxonomy_filter_q)

    raw_refresh = request.GET.get('refresh') == '1' or request.query_params.get('refresh') == '1'
    force_refresh = raw_refresh and _facade_attr('_is_admin_refresh_allowed', _is_admin_refresh_allowed)(request)
    hero_ver = cache_obj.get('dashboard_curated_hero_version') or 0
    catalog_ver = _facade_attr('_get_movie_catalog_version', _get_movie_catalog_version)()
    lock_key = None
    acquired = False
    if force_refresh:
        slot_seed = int(time.time() * 1000) % 1000000
        cache_key = None
        seconds_remaining = 180
    else:
        slot_seed = int(time.time() // 180)
        seconds_remaining = max(1, 180 - int(time.time() % 180))
        cache_key = f"curated_dashboard_home_slot_3m_{slot_seed}_hv_{hero_ver}_cv_{catalog_ver}"
        cached = cache_obj.get(cache_key)
        if cached is not None:
            resp = Response(cached)
            resp['Cache-Control'] = 'public, max-age=0, s-maxage=2, stale-while-revalidate=10, must-revalidate'
            return resp

        lock_key = f"lock_{cache_key}"
        legacy_lock_key = f"lock_curated_dashboard_home_slot_3m_{slot_seed}_hv_{hero_ver}"
        if cache_obj.get(legacy_lock_key):
            acquired = False
        else:
            acquired = bool(cache_obj.add(lock_key, "1", timeout=10))
        if not acquired:
            stale_data = cache_obj.get(CURATED_DASHBOARD_STALE_KEY)
            if stale_data is not None:
                resp = Response(stale_data)
                resp['Cache-Control'] = 'public, max-age=0, s-maxage=2, stale-while-revalidate=10, must-revalidate'
                resp['X-Cache-Status'] = 'STALE-FALLBACK'
                return resp
            for _ in range(2):
                time.sleep(0.02)
                cached = cache_obj.get(cache_key) or cache_obj.get(CURATED_DASHBOARD_STALE_KEY)
                if cached is not None:
                    resp = Response(cached)
                    resp['Cache-Control'] = 'public, max-age=0, s-maxage=2, stale-while-revalidate=10, must-revalidate'
                    return resp
            fallback_stale = cache_obj.get(CURATED_DASHBOARD_STALE_KEY)
            if fallback_stale:
                resp = Response(fallback_stale)
                resp['Cache-Control'] = 'public, max-age=0, s-maxage=2, stale-while-revalidate=10, must-revalidate'
                resp['X-Cache-Status'] = 'STALE-FALLBACK'
                return resp
            return Response({'hero': [], 'message': 'Dữ liệu đang được chuẩn bị, vui lòng thử lại sau giây lát.'}, status=200)

    try:
        ctx = {'request': request}
        from core.views.hero_banner_views import _build_public_hero_payload
        hero_payload = _build_public_hero_payload()
        hero_items = hero_payload.get('items') or []

        # Nạp MovieCardSerializer cho các phim trong hero_payload['items'] và giữ toàn bộ tùy chỉnh của Admin
        hero_movie_ids = []
        for item in hero_items:
            mid = item.get('movie_id') or (item.get('movie') or {}).get('_id') or (item.get('movie') or {}).get('id')
            if mid:
                try:
                    hero_movie_ids.append(uuid.UUID(str(mid)))
                except (ValueError, TypeError):
                    pass

        hero_movies_map = {
            str(m._id): MovieCardSerializer(m, context=ctx).data
            for m in movie_cls.objects.filter(_id__in=hero_movie_ids, is_published=True)
        }

        hero_cards = []
        for item in hero_items:
            mid_str = str(item.get('movie_id') or (item.get('movie') or {}).get('_id') or (item.get('movie') or {}).get('id') or '')
            base_card = dict(hero_movies_map.get(mid_str) or item.get('movie') or {})

            resolved_img = (
                item.get('resolved_image_url')
                or item.get('image_url')
                or item.get('custom_image_url')
                or item.get('hero_backdrop_url')
                or item.get('custom_backdrop')
                or base_card.get('hero_backdrop_url')
                or base_card.get('card_backdrop_url')
                or base_card.get('backdrop_url')
                or base_card.get('thumb_url')
                or base_card.get('poster_url')
                or ''
            )
            resolved_title = item.get('resolved_title') or item.get('title') or base_card.get('name') or ''
            resolved_desc = (
                item.get('resolved_description')
                or item.get('description')
                or item.get('subtitle')
                or base_card.get('description')
                or ''
            )
            resolved_badge = item.get('resolved_badge') if item.get('resolved_badge') is not None else (item.get('badge_text') or '')
            resolved_cta = (
                item.get('resolved_cta_link')
                or item.get('cta_link')
                or (f"/movie/{base_card.get('slug') or mid_str}" if (base_card.get('slug') or mid_str) else '/phimhay')
            )
            resolved_vid = (
                item.get('resolved_video_url')
                or item.get('video_url')
                or item.get('preview_video_url')
                or ''
            )

            if resolved_title:
                base_card['name'] = resolved_title
                base_card['title'] = resolved_title
            if resolved_img:
                base_card['backdrop_url'] = resolved_img
                base_card['custom_backdrop'] = resolved_img
                base_card['hero_backdrop_url'] = resolved_img
                base_card['image_url'] = resolved_img
            else:
                base_card['image_url'] = ''
            base_card['custom_image_url'] = item.get('custom_image_url') or ''
            base_card['subtitle'] = item.get('subtitle') or ''
            base_card['description'] = resolved_desc
            base_card['cta_link'] = resolved_cta
            base_card['badge_text'] = resolved_badge
            base_card['video_url'] = resolved_vid
            base_card['preview_video_url'] = resolved_vid
            base_card['resolved_image_url'] = resolved_img
            base_card['resolved_title'] = resolved_title
            base_card['resolved_description'] = resolved_desc
            base_card['resolved_badge'] = resolved_badge
            base_card['resolved_cta_link'] = resolved_cta
            base_card['resolved_video_url'] = resolved_vid
            base_card['hero_video_source_url'] = item.get('hero_video_source_url') or base_card.get('hero_video_source_url') or ''
            base_card['hero_video_desktop_url'] = item.get('hero_video_desktop_url') or base_card.get('hero_video_desktop_url') or ''
            base_card['hero_video_mobile_url'] = item.get('hero_video_mobile_url') or base_card.get('hero_video_mobile_url') or ''
            base_card['hero_video_status'] = item.get('hero_video_status') or base_card.get('hero_video_status') or 'NONE'
            base_card['hero_video_clip_start'] = item.get('hero_video_clip_start', base_card.get('hero_video_clip_start', 0))
            base_card['hero_video_clip_length'] = item.get('hero_video_clip_length', base_card.get('hero_video_clip_length', 35))
            base_card['title_logo_url'] = item.get('title_logo_url') or base_card.get('title_logo_url') or ''
            base_card['title_logo_x'] = float(item.get('title_logo_x', 0.0) or 0.0)
            base_card['title_logo_y'] = float(item.get('title_logo_y', 0.0) or 0.0)
            base_card['title_logo_scale'] = float(
                item.get('title_logo_scale', 1.0) if item.get('title_logo_scale') is not None else 1.0
            )
            base_card['image_focal_x'] = item.get('image_focal_x', 50.0)
            base_card['image_focal_y'] = item.get('image_focal_y', 50.0)
            base_card['hero_focal_x'] = item.get('hero_focal_x', 50)
            base_card['hero_focal_y'] = item.get('hero_focal_y', 20)
            base_card['image_scale'] = item.get('image_scale', 1.0)
            base_card['crop_transform'] = item.get('crop_transform') or {}
            base_card['preview_start_sec'] = item.get('preview_start_sec', 0.0)
            base_card['preview_duration_sec'] = item.get('preview_duration_sec', 20.0)
            base_card['is_pinned'] = item.get('is_pinned', False)
            base_card['is_auto_filled'] = item.get('is_auto_filled', False)
            base_card['hero_banner_id'] = item.get('id')
            if base_card.get('_id') or base_card.get('id') or base_card.get('name'):
                if not base_card.get('_id') and mid_str:
                    base_card['_id'] = mid_str
                hero_cards.append(base_card)

        published_qs = movie_cls.objects.filter(is_published=True)
        hero_settings_data = hero_payload.get('settings') or {}
        auto_fill_enabled = bool(hero_settings_data.get('auto_fill_enabled', True))
        max_hero_slides = int(hero_settings_data.get('max_hero_slides', 5) or 5)

        if not hero_cards:
            hero_base_qs = published_qs.filter(hero_excluded=False).exclude(
                (Q(backdrop_url__isnull=True) | Q(backdrop_url='')) &
                (Q(poster_url__isnull=True) | Q(poster_url='')) &
                (Q(thumb_url__isnull=True) | Q(thumb_url=''))
            ).order_by('-createdAt', '-updatedAt')
            hero_qs = list(hero_base_qs[:8])
            if not hero_qs:
                hero_qs = list(published_qs.filter(hero_excluded=False).order_by('-createdAt', '-views')[:8])
            hero_cards = [_enrich_fallback_hero_card(c) for c in MovieCardSerializer(hero_qs, many=True, context=ctx).data]
        elif auto_fill_enabled and len(hero_cards) < max_hero_slides:
            existing_hero_ids = set()
            for card in hero_cards:
                cid = card.get('_id') or card.get('id')
                if cid:
                    try:
                        existing_hero_ids.add(uuid.UUID(str(cid)))
                    except (ValueError, TypeError):
                        pass
            remaining = max_hero_slides - len(hero_cards)
            fallback_movies = list(
                published_qs.filter(hero_excluded=False)
                .exclude(_id__in=existing_hero_ids)
                .order_by('-createdAt', '-updatedAt')[:remaining]
            )
            if fallback_movies:
                hero_cards.extend([_enrich_fallback_hero_card(c) for c in MovieCardSerializer(fallback_movies, many=True, context=ctx).data])

        korean_qs = _rotated_section(published_qs, kind='country', slug='han-quoc', field_name='country', lookup_map=RAW_COUNTRY_LOOKUP, slot_seed=slot_seed, offset=101)
        chinese_qs = _rotated_section(published_qs, kind='country', slug='trung-quoc', field_name='country', lookup_map=RAW_COUNTRY_LOOKUP, slot_seed=slot_seed, offset=102)
        thai_qs = _rotated_section(published_qs, kind='country', slug='thai-lan', field_name='country', lookup_map=RAW_COUNTRY_LOOKUP, slot_seed=slot_seed, offset=103)
        usuk_qs = _rotated_section(published_qs, kind='country', slug='au-my', field_name='country', lookup_map=RAW_COUNTRY_LOOKUP, slot_seed=slot_seed, offset=104)
        bilingual_qs = list(published_qs.order_by('-createdAt', '-updatedAt')[:16])
        cinema_qs = list(published_qs.filter(isMovie=True).order_by('-createdAt', '-updatedAt')[:16])
        vietnam_qs = _rotated_section(published_qs, kind='country', slug='viet-nam', field_name='country', lookup_map=RAW_COUNTRY_LOOKUP, slot_seed=slot_seed, offset=107)
        horror_qs = _rotated_section(published_qs, kind='genre', slug='kinh-di', field_name='genres', lookup_map=RAW_GENRE_LOOKUP, slot_seed=slot_seed, offset=108)
        japan_qs = _rotated_section(published_qs, kind='country', slug='nhat-ban', field_name='country', lookup_map=RAW_COUNTRY_LOOKUP, slot_seed=slot_seed, offset=109)
        series_qs = rotate_pool_fn(
            published_qs.filter(isMovie=False).order_by('-views', '-createdAt'),
            slot_seed + 110, limit=16, pool_size=300
        )
        action_qs = _rotated_section(published_qs, kind='genre', slug='hanh-dong', field_name='genres', lookup_map=RAW_GENRE_LOOKUP, slot_seed=slot_seed, offset=111)
        mystery_qs = rotate_pool_fn(
            published_qs.filter(
                build_taxonomy_q(kind='genre', raw_value='bi-an', field_name='genres', lookup_map=RAW_GENRE_LOOKUP)
                | build_taxonomy_q(kind='genre', raw_value='hinh-su', field_name='genres', lookup_map=RAW_GENRE_LOOKUP)
            ).order_by('-createdAt'),
            slot_seed + 112, limit=16, pool_size=300
        )
        hongkong_qs = _rotated_section(published_qs, kind='country', slug='hong-kong', field_name='country', lookup_map=RAW_COUNTRY_LOOKUP, slot_seed=slot_seed, offset=113)
        top10_qs = rotate_pool_fn(
            published_qs.filter(isMovie=True).order_by('-views', '-rating'),
            slot_seed + 114, limit=10, pool_size=200
        )

        recent_reviews_qs = (
            review_cls.objects.filter(is_hidden=False, is_flagged=False)
            .select_related('user', 'movie')
            .order_by('-createdAt')[:6]
        )
        recent_reviews_data = ReviewMiniSerializer(recent_reviews_qs, many=True).data

        result = {
            'hero': hero_cards,
            'hero_banners': hero_payload,
            'recent_reviews': recent_reviews_data,
            'korean': MovieCardSerializer(korean_qs, many=True, context=ctx).data,
            'chinese': MovieCardSerializer(chinese_qs, many=True, context=ctx).data,
            'thai': MovieCardSerializer(thai_qs, many=True, context=ctx).data,
            'usUk': MovieCardSerializer(usuk_qs, many=True, context=ctx).data,
            'bilingualLatest': MovieCardSerializer(bilingual_qs, many=True, context=ctx).data,
            'cinemaLatest': MovieCardSerializer(cinema_qs, many=True, context=ctx).data,
            'vietnamese': MovieCardSerializer(vietnam_qs, many=True, context=ctx).data,
            'horror': MovieCardSerializer(horror_qs, many=True, context=ctx).data,
            'japanese': MovieCardSerializer(japan_qs, many=True, context=ctx).data,
            'seriesCompleted': MovieCardSerializer(series_qs, many=True, context=ctx).data,
            'action': MovieCardSerializer(action_qs, many=True, context=ctx).data,
            'mystery': MovieCardSerializer(mystery_qs, many=True, context=ctx).data,
            'hongKong': MovieCardSerializer(hongkong_qs, many=True, context=ctx).data,
            'top10Today': MovieCardSerializer(top10_qs, many=True, context=ctx).data,
            'rotationSlot': slot_seed,
            'intervalSeconds': 180,
            'nextRotationIn': seconds_remaining,
        }

        if cache_key:
            cache_obj.set(cache_key, result, timeout=seconds_remaining)
            cache_obj.set(CURATED_DASHBOARD_STALE_KEY, result, timeout=86400)
        resp = Response(result)
        resp['Cache-Control'] = 'public, max-age=0, s-maxage=2, stale-while-revalidate=10, must-revalidate'
        return resp
    finally:
        if acquired and lock_key:
            cache_obj.delete(lock_key)


getCuratedHomeDashboard = getCuratedDashboard
