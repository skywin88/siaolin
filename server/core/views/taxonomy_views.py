import logging
from django.db import transaction
from django.db.models import Q
from django.utils.text import slugify
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from django.core.cache import cache
from core.cache_keys import invalidate_taxonomy_caches
from core.models import Category, ServerNode
from core.permissions import IsEditorOrAbove
from core.services.security import ssrf_safe_fetch

logger = logging.getLogger(__name__)

DEFAULT_KKPHIM_GENRES = [
    {"label": "Bí Ẩn", "slug": "bi-an", "en": "bi-an"},
    {"label": "Chiến Tranh", "slug": "chien-tranh", "en": "chien-tranh"},
    {"label": "Chính Kịch", "slug": "chinh-kich", "en": "chinh-kich"},
    {"label": "Cổ Trang", "slug": "co-trang", "en": "co-trang"},
    {"label": "Gia Đình", "slug": "gia-dinh", "en": "gia-dinh"},
    {"label": "Hài Hước", "slug": "hai-huoc", "en": "hai-huoc"},
    {"label": "Hành Động", "slug": "hanh-dong", "en": "hanh-dong"},
    {"label": "Hình Sự", "slug": "hinh-su", "en": "hinh-su"},
    {"label": "Học Đường", "slug": "hoc-duong", "en": "hoc-duong"},
    {"label": "Hoạt Hình", "slug": "hoat-hinh", "en": "hoat-hinh"},
    {"label": "Khoa Học", "slug": "khoa-hoc", "en": "khoa-hoc"},
    {"label": "Kinh Dị", "slug": "kinh-di", "en": "kinh-di"},
    {"label": "Kinh Điển", "slug": "kinh-dien", "en": "kinh-dien"},
    {"label": "Lịch Sử", "slug": "lich-su", "en": "lich-su"},
    {"label": "Miền Tây", "slug": "mien-tay", "en": "mien-tay"},
    {"label": "Phim 18+", "slug": "phim-18", "en": "phim-18"},
    {"label": "Phim Ngắn", "slug": "phim-ngan", "en": "phim-ngan"},
    {"label": "Phiêu Lưu", "slug": "phieu-luu", "en": "phieu-luu"},
    {"label": "Thần Thoại", "slug": "than-thoai", "en": "than-thoai"},
    {"label": "Thể Thao", "slug": "the-thao", "en": "the-thao"},
    {"label": "Trẻ Em", "slug": "tre-em", "en": "tre-em"},
    {"label": "Tài Liệu", "slug": "tai-lieu", "en": "tai-lieu"},
    {"label": "Tâm Lý", "slug": "tam-ly", "en": "tam-ly"},
    {"label": "Tình Cảm", "slug": "tinh-cam", "en": "tinh-cam"},
    {"label": "Viễn Tưởng", "slug": "vien-tuong", "en": "vien-tuong"},
    {"label": "Võ Thuật", "slug": "vo-thuat", "en": "vo-thuat"},
    {"label": "Âm Nhạc", "slug": "am-nhac", "en": "am-nhac"},
    {"label": "Siêu Anh Hùng", "slug": "sieu-anh-hung", "en": "sieu-anh-hung"},
    {"label": "Giật Gân / Gay Cấn", "slug": "giat-gan", "en": "giat-gan"},
]

DEFAULT_KKPHIM_COUNTRIES = [
    {"label": "Anh", "slug": "anh"},
    {"label": "Ba Lan", "slug": "ba-lan"},
    {"label": "Brazil", "slug": "brazil"},
    {"label": "Bồ Đào Nha", "slug": "bo-dao-nha"},
    {"label": "Canada", "slug": "canada"},
    {"label": "Châu Phi", "slug": "chau-phi"},
    {"label": "Hà Lan", "slug": "ha-lan"},
    {"label": "Hàn Quốc", "slug": "han-quoc"},
    {"label": "Hồng Kông", "slug": "hong-kong"},
    {"label": "Indonesia", "slug": "indonesia"},
    {"label": "Malaysia", "slug": "malaysia"},
    {"label": "Mexico", "slug": "mexico"},
    {"label": "Na Uy", "slug": "na-uy"},
    {"label": "Nam Phi", "slug": "nam-phi"},
    {"label": "Nga", "slug": "nga"},
    {"label": "Nhật Bản", "slug": "nhat-ban"},
    {"label": "Philippines", "slug": "philippines"},
    {"label": "Pháp", "slug": "phap"},
    {"label": "Quốc Gia Khác", "slug": "quoc-gia-khac"},
    {"label": "Thái Lan", "slug": "thai-lan"},
    {"label": "Thổ Nhĩ Kỳ", "slug": "tho-nhi-ky"},
    {"label": "Thụy Sĩ", "slug": "thuy-si"},
    {"label": "Thụy Điển", "slug": "thuy-dien"},
    {"label": "Trung Quốc", "slug": "trung-quoc"},
    {"label": "Tây Ban Nha", "slug": "tay-ban-nha"},
    {"label": "UAE", "slug": "uae"},
    {"label": "Ukraina", "slug": "ukraina"},
    {"label": "Việt Nam", "slug": "viet-nam"},
    {"label": "Âu Mỹ", "slug": "au-my"},
    {"label": "Úc", "slug": "uc"},
    {"label": "Ý", "slug": "y"},
    {"label": "Đan Mạch", "slug": "dan-mach"},
    {"label": "Đài Loan", "slug": "dai-loan"},
    {"label": "Đức", "slug": "duc"},
    {"label": "Ả Rập Xê Út", "slug": "a-rap-xe-ut"},
    {"label": "Ấn Độ", "slug": "an-do"},
]

DEFAULT_HEADER_CATEGORIES = [
    {"id": "phim-le", "label": "Phim Lẻ", "href": "/loc-phim?type=single"},
    {"id": "phim-bo", "label": "Phim Bộ", "href": "/loc-phim?type=series"},
    {"id": "hoat-hinh", "label": "Hoạt Hình", "href": "/loc-phim?type=hoathinh"},
    {"id": "tv-shows", "label": "TV Shows", "href": "/loc-phim?type=tvshows"},
]


def _invalidate_taxonomy_cache(collection_slug: str | None = None):
    """Clear taxonomy and collection caches via core.cache_keys SSOT."""
    return invalidate_taxonomy_caches(collection_slug=collection_slug)


def _serialize_taxonomy_categories(categories) -> list[dict]:
    items = []
    seen_slugs = set()
    for cat in categories:
        name_clean = (cat.name or '').strip()
        slug_clean = (cat.slug or '').strip() or slugify(name_clean.replace('đ', 'd').replace('Đ', 'd'))
        if not name_clean or not slug_clean or slug_clean in seen_slugs:
            continue
        items.append({
            "id": str(cat._id),
            "label": name_clean,
            "name": name_clean,
            "slug": slug_clean,
            "en": slug_clean,
        })
        seen_slugs.add(slug_clean)
    return items


def _resolve_kkphim_base_url() -> str:
    default_url = 'https://phimapi.com'
    try:
        node = (
            ServerNode.objects.filter(is_active=True)
            .filter(
                Q(adapter_type__icontains='kkphim')
                | Q(base_url__icontains='phimapi')
                | Q(base_url__icontains='kkphim')
                | Q(code='server-1')
            )
            .order_by('priority')
            .first()
        )
        raw = str(getattr(node, 'base_url', '') or '').strip().rstrip('/')
        if raw.startswith(('http://', 'https://')):
            return raw
    except Exception:
        pass
    return default_url


def _extract_kkphim_taxonomy_items(payload) -> list[dict[str, str]]:
    raw_items = None
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        data_block = payload.get('data')
        if isinstance(data_block, dict) and isinstance(data_block.get('items'), list):
            raw_items = data_block.get('items')
        elif isinstance(payload.get('items'), list):
            raw_items = payload.get('items')
        elif isinstance(data_block, list):
            raw_items = data_block

    if not isinstance(raw_items, list):
        return []

    parsed: list[dict[str, str]] = []
    seen_slugs = set()
    for row in raw_items:
        if not isinstance(row, dict):
            continue
        name = str(row.get('name') or '').strip()
        raw_slug = str(row.get('slug') or '').strip()
        slug = raw_slug or slugify(name.replace('đ', 'd').replace('Đ', 'd'))
        if not name or not slug or slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        parsed.append({'name': name[:150], 'slug': slug[:200]})
    return parsed


def _fetch_kkphim_taxonomy_items(candidate_urls: list[str]) -> list[dict[str, str]]:
    import sys
    fetch_fn = getattr(sys.modules.get('core.views.movie_views'), 'ssrf_safe_fetch', None) or ssrf_safe_fetch
    headers = {
        'Accept': 'application/json',
        'User-Agent': 'MeoPhim-TaxonomySync/1.0 (+https://meophim.vip)',
    }
    for url in candidate_urls:
        try:
            resp = fetch_fn(url, headers=headers, timeout=(4, 10))
            if getattr(resp, 'status_code', 0) != 200:
                continue
            payload = resp.json()
            items = _extract_kkphim_taxonomy_items(payload)
            if items:
                return items
        except Exception as exc:
            logger.warning("KKPhim taxonomy fetch failed for %s: %s", url, exc)
    return []


def _upsert_taxonomy_categories(items: list[dict[str, str]], kind: str, preserve_admin_order: bool = True) -> tuple[list[dict], list[str], int, int]:
    synced_slugs: list[str] = []
    synced_rows: list[dict] = []
    created_count = 0
    updated_count = 0

    for idx, item in enumerate(items, start=1):
        name = item['name']
        slug = item['slug']
        existing = Category.objects.filter(slug=slug).first()
        if existing is None:
            existing = Category.objects.filter(kind=kind, name__iexact=name).first()

        if existing is not None:
            changed_fields = []
            if existing.name != name:
                existing.name = name
                changed_fields.append('name')
            if existing.slug != slug and not Category.objects.filter(slug=slug).exclude(_id=existing._id).exists():
                existing.slug = slug
                changed_fields.append('slug')
            if existing.kind != kind:
                existing.kind = kind
                changed_fields.append('kind')
            # Only update order if preserve_admin_order is False or existing.order is unset
            if not preserve_admin_order or existing.order == 0:
                if existing.order != idx:
                    existing.order = idx
                    changed_fields.append('order')
            if not existing.is_active:
                existing.is_active = True
                changed_fields.append('is_active')
            if not existing.show_on_home:
                existing.show_on_home = True
                changed_fields.append('show_on_home')
            if changed_fields:
                existing.save(update_fields=changed_fields)
            updated_count += 1
            obj = existing
        else:
            obj = Category.objects.create(
                name=name,
                slug=slug,
                kind=kind,
                order=idx,
                is_active=True,
                show_on_home=True,
            )
            created_count += 1

        synced_slugs.append(obj.slug)
        synced_rows.append({
            'id': str(obj._id),
            'name': obj.name,
            'slug': obj.slug,
            'kind': obj.kind,
            'order': obj.order,
        })

    return synced_rows, synced_slugs, created_count, updated_count


@api_view(['GET'])
@permission_classes([AllowAny])
def getMovieTaxonomy(request):
    """
    GET /api/movies/taxonomy/
    Danh sách Thể loại, Quốc gia, Năm phát hành và Header Categories.
    Đồng bộ động với Category Admin (xếp theo order ưu tiên, sau đó theo name) + SafeCache.
    """
    cache_key = "global_movie_taxonomy_v1"
    force_fresh = str(request.query_params.get('force') or request.query_params.get('fresh') or '').lower() in ('1', 'true', 'yes')
    if not force_fresh:
        cached = cache.get(cache_key)
        if cached:
            return Response(cached)

    genres = list(DEFAULT_KKPHIM_GENRES)
    countries = list(DEFAULT_KKPHIM_COUNTRIES)
    try:
        db_genres = list(Category.objects.filter(is_active=True, kind='genre').order_by('order', 'name'))
        if db_genres:
            serialized_genres = _serialize_taxonomy_categories(db_genres)
            if serialized_genres:
                genres = serialized_genres

        db_countries = list(Category.objects.filter(is_active=True, kind='country').order_by('order', 'name'))
        if db_countries:
            serialized_countries = _serialize_taxonomy_categories(db_countries)
            if serialized_countries:
                countries = serialized_countries
    except Exception as exc:
        logger.warning("Error fetching categories from DB in getMovieTaxonomy: %s", exc)

    years = [2026, 2025, 2024, 2023, 2022, 2021, 2020, 2019, 2018]

    data = {
        "genres": genres,
        "countries": countries,
        "years": years,
        "header_categories": DEFAULT_HEADER_CATEGORIES,
    }
    cache.set(cache_key, data, timeout=1800)  # 30 minutes TTL
    return Response(data)


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def syncTaxonomyFromKKPhim(request):
    """
    POST /api/movies/taxonomy/sync-kkphim/
    Đồng bộ chính thức danh sách Thể loại (/the-loai) và Quốc gia (/quoc-gia) từ KKPhim vào bảng Category.
    """
    raw_replace = request.data.get('replace', False) if isinstance(request.data, dict) else False
    if isinstance(raw_replace, bool):
        replace = raw_replace
    else:
        replace = str(raw_replace).strip().lower() in ('true', '1', 'yes')

    base_url = _resolve_kkphim_base_url()
    genre_urls = [f"{base_url}/the-loai", f"{base_url}/v1/api/the-loai"]
    country_urls = [f"{base_url}/quoc-gia", f"{base_url}/v1/api/quoc-gia"]
    if base_url != 'https://phimapi.com':
        genre_urls.extend(['https://phimapi.com/the-loai', 'https://phimapi.com/v1/api/the-loai'])
        country_urls.extend(['https://phimapi.com/quoc-gia', 'https://phimapi.com/v1/api/quoc-gia'])

    genre_items = _fetch_kkphim_taxonomy_items(genre_urls)
    country_items = _fetch_kkphim_taxonomy_items(country_urls)

    if not genre_items and not country_items:
        return Response(
            {'detail': 'Không thể tải danh sách thể loại hoặc quốc gia từ KKPhim.'},
            status=status.HTTP_502_BAD_GATEWAY,
        )

    deactivated_genres = 0
    deactivated_countries = 0
    with transaction.atomic():
        synced_genres, genre_slugs, g_created, g_updated = _upsert_taxonomy_categories(
            genre_items, 'genre', preserve_admin_order=True
        )
        synced_countries, country_slugs, c_created, c_updated = _upsert_taxonomy_categories(
            country_items, 'country', preserve_admin_order=True
        )

        if replace:
            if genre_slugs:
                deactivated_genres = Category.objects.filter(
                    kind='genre', is_active=True
                ).exclude(slug__in=genre_slugs).update(is_active=False)
            if country_slugs:
                deactivated_countries = Category.objects.filter(
                    kind='country', is_active=True
                ).exclude(slug__in=country_slugs).update(is_active=False)

    _invalidate_taxonomy_cache()
    return Response({
        'status': 'ok',
        'source_base_url': base_url,
        'replace': replace,
        'genres_count': len(synced_genres),
        'countries_count': len(synced_countries),
        'created': g_created + c_created,
        'updated': g_updated + c_updated,
        'deactivated': deactivated_genres + deactivated_countries,
        'genres': synced_genres,
        'countries': synced_countries,
    })
