import uuid

from django.db import IntegrityError
from django.db.models import Count
from django.utils.text import slugify
from rest_framework import serializers as drf_serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core.models import Actor, Category, Collection, Movie
from core.permissions import EDITOR_AND_ABOVE_ROLES, IsEditorOrAbove, IsModeratorOrAbove
from core.serializers import CategorySerializer, CollectionSerializer
from core.write_serializers import validate_safe_http_or_local_url

from ._shared import (
    IsModeratorReadOrEditorWrite,
    _get_authenticated_admin,
    _invalidate_movie_cache,
    _invalidate_taxonomy_cache,
    _parse_uuid_list_safe,
    _parse_uuid_safe,
)


@api_view(['GET', 'POST'])
@permission_classes([IsModeratorReadOrEditorWrite])
def getCategoriesList(request):
    """Module 4: Quản lý danh mục & thể loại phim."""
    if request.method == 'POST':
        return createCategory(getattr(request, '_request', request))

    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    kind = request.GET.get('kind')
    qs = Category.objects.all().annotate(annotated_movie_count=Count('movies'))
    if kind:
        qs = qs.filter(kind=kind)

    serializer = CategorySerializer(qs, many=True)
    return Response(serializer.data)


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def createCategory(request):
    """Tạo mới danh mục / thể loại."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    name = (request.data.get('name') or '').strip()
    if not name:
        return Response({'detail': 'Tên danh mục không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)

    raw_slug_src = (request.data.get('slug') or name).replace('đ', 'd').replace('Đ', 'D')
    slug = slugify(raw_slug_src)
    if Category.objects.filter(slug=slug).exists():
        slug = f"{slug}-{uuid.uuid4().hex[:4]}"

    cat = Category.objects.create(
        name=name,
        slug=slug,
        kind=request.data.get('kind', 'genre'),
        order=int(request.data.get('order', 0) or 0),
        is_active=bool(request.data.get('is_active', True)),
        show_on_home=bool(request.data.get('show_on_home', True)),
    )
    _invalidate_taxonomy_cache()
    return Response(CategorySerializer(cat).data, status=status.HTTP_201_CREATED)


@api_view(['PUT', 'PATCH'])
@permission_classes([IsEditorOrAbove])
def updateCategory(request, pk):
    """Cập nhật danh mục / thể loại."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã danh mục không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        cat = Category.objects.get(_id=uid)
    except Category.DoesNotExist:
        return Response({'detail': 'Danh mục không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    data = request.data
    try:
        if 'name' in data:
            new_name = str(data['name'] or '').strip()
            if not new_name:
                return Response({'detail': 'Tên danh mục không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)
            cat.name = new_name
        if 'slug' in data and data['slug']:
            new_slug = slugify(str(data['slug']).replace('đ', 'd').replace('Đ', 'D'))
            if not new_slug:
                return Response({'detail': 'Slug danh mục không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
            cat.slug = new_slug
        if 'kind' in data:
            cat.kind = str(data['kind'] or 'genre').strip()
        if 'order' in data:
            cat.order = int(data['order'])
        if 'is_active' in data:
            cat.is_active = bool(data['is_active'])
        if 'show_on_home' in data:
            cat.show_on_home = bool(data['show_on_home'])
        cat.save()
    except (ValueError, TypeError):
        return Response({'detail': 'Dữ liệu danh mục không hợp lệ (kiểm tra thứ tự hoặc định dạng trường).'}, status=status.HTTP_400_BAD_REQUEST)
    except IntegrityError:
        return Response({'detail': 'Slug hoặc tên danh mục đã tồn tại.'}, status=status.HTTP_400_BAD_REQUEST)
    _invalidate_taxonomy_cache()
    return Response(CategorySerializer(cat).data)


@api_view(['DELETE'])
@permission_classes([IsEditorOrAbove])
def deleteCategory(request, pk):
    """Xóa danh mục / thể loại."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã danh mục không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        cat = Category.objects.get(_id=uid)
        cat.delete()
        _invalidate_taxonomy_cache()
        return Response({'detail': 'Đã xóa danh mục thành công!'})
    except Category.DoesNotExist:
        return Response({'detail': 'Danh mục không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def syncCategoriesFromGenres(request):
    """Tự động đồng bộ các thể loại hiện có từ toàn bộ kho phim sang bảng Category."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    raw_genres = Movie.objects.values_list('genres', flat=True)
    all_genres = set()
    for item in raw_genres:
        if item:
            for g in item.split(','):
                g = g.strip()
                if g:
                    all_genres.add(g)

    created_count = 0
    for g_name in all_genres:
        s = slugify(g_name.replace('đ', 'd').replace('Đ', 'D'))
        if s and not Category.objects.filter(slug=s).exists():
            Category.objects.create(name=g_name, slug=s, kind='genre', is_active=True, show_on_home=True)
            created_count += 1

    _invalidate_taxonomy_cache()
    return Response({'detail': f"Đã đồng bộ {created_count} thể loại phim mới vào cơ sở dữ liệu!", 'created': created_count})


@api_view(['GET', 'POST'])
@permission_classes([IsModeratorReadOrEditorWrite])
def getPeopleList(request):
    """Danh sách diễn viên & đạo diễn."""
    if request.method == 'POST':
        return createPerson(getattr(request, '_request', request))

    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    q = (request.GET.get('q') or '').strip()
    role = request.GET.get('role')

    qs = Actor.objects.all().annotate(
        acted_cnt=Count('movie_actor', distinct=True),
        directed_cnt=Count('directed_movies', distinct=True),
    )
    if q:
        qs = qs.filter(name__icontains=q)
    if role:
        qs = qs.filter(role=role)

    try:
        page = max(1, int(request.GET.get('page', 1)))
        page_size = min(100, max(1, int(request.GET.get('page_size', 20))))
    except ValueError:
        page, page_size = 1, 20

    total = qs.count()
    start = (page - 1) * page_size
    items = qs[start:start + page_size]

    data = [{
        '_id': str(a._id),
        'name': a.name,
        'role': a.role,
        'role_display': a.get_role_display(),
        'avatar_url': a.avatar_url or (a.image.url if a.image else ''),
        'birth': a.birth or '',
        'bio': a.bio or a.description or '',
        'tmdb_id': a.tmdb_id or '',
        'movie_count': getattr(a, 'acted_cnt', 0) + getattr(a, 'directed_cnt', 0),
    } for a in items]

    pages = (total + page_size - 1) // page_size if total > 0 else 1
    return Response({'results': data, 'page': page, 'pages': pages, 'total': total})


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getPersonDetail(request, pk):
    """Chi tiết nghệ sĩ cùng danh sách các phim đã tham gia."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã nghệ sĩ không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        a = Actor.objects.get(_id=uid)
    except Actor.DoesNotExist:
        return Response({'detail': 'Không tìm thấy nghệ sĩ.'}, status=status.HTTP_404_NOT_FOUND)

    acted = a.movie_actor.all()
    directed = a.directed_movies.all()

    movies_data = []
    for m in acted:
        movies_data.append({
            '_id': str(m._id),
            'name': m.name,
            'year': m.year,
            'poster_url': m.poster_url or '',
            'as': 'actor',
        })
    for m in directed:
        movies_data.append({
            '_id': str(m._id),
            'name': m.name,
            'year': m.year,
            'poster_url': m.poster_url or '',
            'as': 'director',
        })

    return Response({
        '_id': str(a._id),
        'name': a.name,
        'role': a.role,
        'avatar_url': a.avatar_url or '',
        'birth': a.birth or '',
        'bio': a.bio or a.description or '',
        'tmdb_id': a.tmdb_id or '',
        'movies': movies_data,
    })


def _validate_admin_media_url_field(raw_val) -> tuple[str | None, str | None]:
    """Validate image/link URL fields: allow only http://, https://, safe relative /..., or empty string."""
    if raw_val is None or str(raw_val).strip() == '':
        return '', None
    try:
        cleaned = validate_safe_http_or_local_url(str(raw_val), allow_relative=True, allow_http_dev=True)
        return cleaned, None
    except drf_serializers.ValidationError as exc:
        detail = exc.detail[0] if isinstance(exc.detail, list) and exc.detail else exc.detail
        return None, str(detail)


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def createPerson(request):
    """Thêm hồ sơ nghệ sĩ mới."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    name = (request.data.get('name') or '').strip()
    if not name:
        return Response({'detail': 'Tên nghệ sĩ không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)

    clean_avatar, url_err = _validate_admin_media_url_field(request.data.get('avatar_url', ''))
    if url_err:
        return Response({'detail': url_err}, status=status.HTTP_400_BAD_REQUEST)

    slug = slugify(name.replace('đ', 'd').replace('Đ', 'D'))
    if Actor.objects.filter(slug=slug).exists():
        slug = f"{slug}-{uuid.uuid4().hex[:4]}"

    a = Actor.objects.create(
        name=name,
        slug=slug,
        role=request.data.get('role', 'actor'),
        avatar_url=clean_avatar,
        birth=request.data.get('birth', ''),
        bio=request.data.get('bio', ''),
        tmdb_id=request.data.get('tmdb_id', ''),
    )
    return Response({'detail': 'Đã thêm nghệ sĩ thành công!', '_id': str(a._id)}, status=status.HTTP_201_CREATED)


@api_view(['PUT'])
@permission_classes([IsEditorOrAbove])
def updatePerson(request, pk):
    """Cập nhật thông tin nghệ sĩ."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã nghệ sĩ không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        a = Actor.objects.get(_id=uid)
    except Actor.DoesNotExist:
        return Response({'detail': 'Không tìm thấy nghệ sĩ.'}, status=status.HTTP_404_NOT_FOUND)

    data = request.data
    try:
        if 'avatar_url' in data:
            clean_avatar, url_err = _validate_admin_media_url_field(data.get('avatar_url'))
            if url_err:
                return Response({'detail': url_err}, status=status.HTTP_400_BAD_REQUEST)
            a.avatar_url = clean_avatar
        if 'name' in data:
            new_name = str(data.get('name') or '').strip()
            if not new_name:
                return Response({'detail': 'Tên nghệ sĩ không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)
            a.name = new_name
        for field in ['role', 'birth', 'bio', 'tmdb_id']:
            if field in data:
                setattr(a, field, data[field])
        a.save()
    except (ValueError, TypeError):
        return Response({'detail': 'Dữ liệu nghệ sĩ không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    except IntegrityError:
        return Response({'detail': 'Nghệ sĩ hoặc slug đã tồn tại.'}, status=status.HTTP_400_BAD_REQUEST)
    return Response({'detail': 'Đã cập nhật nghệ sĩ thành công!'})


@api_view(['DELETE'])
@permission_classes([IsEditorOrAbove])
def deletePerson(request, pk):
    """Xóa hồ sơ nghệ sĩ."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã nghệ sĩ không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        a = Actor.objects.get(_id=uid)
        a.delete()
        return Response({'detail': 'Đã xóa hồ sơ nghệ sĩ!'})
    except Actor.DoesNotExist:
        return Response({'detail': 'Không tìm thấy nghệ sĩ.'}, status=status.HTTP_404_NOT_FOUND)


@api_view(['GET', 'POST'])
@permission_classes([IsModeratorReadOrEditorWrite])
def getCollectionsList(request):
    """Danh sách các tuyển tập chủ đề."""
    if request.method == 'POST':
        return createCollection(getattr(request, '_request', request))

    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    colls = Collection.objects.prefetch_related('movies').all()
    serializer = CollectionSerializer(colls, many=True)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getCollectionDetail(request, pk):
    """Chi tiết tuyển tập đầy đủ danh sách phim."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã tuyển tập không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        c = Collection.objects.get(_id=uid)
    except Collection.DoesNotExist:
        return Response({'detail': 'Không tìm thấy tuyển tập.'}, status=status.HTTP_404_NOT_FOUND)

    movies = c.movies.all()
    return Response({
        '_id': str(c._id),
        'name': c.name,
        'slug': c.slug,
        'description': c.description or '',
        'cover_url': c.cover_url or '',
        'is_featured': c.is_featured,
        'is_active': c.is_active,
        'order': c.order,
        'movies': [{
            '_id': str(m._id),
            'name': m.name,
            'slug': m.slug,
            'poster_url': m.poster_url or '',
            'year': m.year,
            'isMovie': m.isMovie,
            'rating': str(m.rating),
        } for m in movies],
    })


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def createCollection(request):
    """Tạo mới tuyển tập theo chủ đề."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data
    name = (data.get('name') or '').strip()
    if not name:
        return Response({'detail': 'Tên tuyển tập không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)

    clean_cover, url_err = _validate_admin_media_url_field(data.get('cover_url', ''))
    if url_err:
        return Response({'detail': url_err}, status=status.HTTP_400_BAD_REQUEST)

    slug = slugify(str(data.get('slug') or name).replace('đ', 'd').replace('Đ', 'D'))
    if Collection.objects.filter(slug=slug).exists():
        slug = f"{slug}-{uuid.uuid4().hex[:4]}"

    coll = Collection.objects.create(
        name=name,
        slug=slug,
        description=data.get('description', ''),
        cover_url=clean_cover,
        is_featured=bool(data.get('is_featured', False)),
        is_active=bool(data.get('is_active', True)),
        order=int(data.get('order', 0) or 0),
    )
    movie_ids = _parse_uuid_list_safe(data.get('movie_ids') or [])
    if movie_ids:
        coll.movies.set(Movie.objects.filter(_id__in=movie_ids))

    _invalidate_movie_cache()
    _invalidate_taxonomy_cache(collection_slug=coll.slug)
    return Response({'detail': 'Tạo tuyển tập thành công!', '_id': str(coll._id)}, status=status.HTTP_201_CREATED)


@api_view(['PUT'])
@permission_classes([IsEditorOrAbove])
def updateCollection(request, pk):
    """Cập nhật tuyển tập."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã tuyển tập không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        coll = Collection.objects.get(_id=uid)
    except Collection.DoesNotExist:
        return Response({'detail': 'Không tìm thấy tuyển tập.'}, status=status.HTTP_404_NOT_FOUND)

    data = request.data
    old_slug = coll.slug
    try:
        if 'cover_url' in data:
            clean_cover, url_err = _validate_admin_media_url_field(data.get('cover_url'))
            if url_err:
                return Response({'detail': url_err}, status=status.HTTP_400_BAD_REQUEST)
            coll.cover_url = clean_cover
        if 'name' in data:
            new_name = str(data.get('name') or '').strip()
            if not new_name:
                return Response({'detail': 'Tên tuyển tập không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)
            coll.name = new_name
        if 'description' in data:
            coll.description = str(data.get('description') or '')
        if 'is_featured' in data:
            coll.is_featured = bool(data['is_featured'])
        if 'is_active' in data:
            coll.is_active = bool(data['is_active'])
        if 'order' in data:
            coll.order = int(data['order'])
        if 'slug' in data and data['slug']:
            new_slug = slugify(str(data['slug']).replace('đ', 'd').replace('Đ', 'D'))
            if not new_slug:
                return Response({'detail': 'Slug tuyển tập không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
            coll.slug = new_slug

        if 'movie_ids' in data:
            movie_ids = _parse_uuid_list_safe(data.get('movie_ids') or [])
            coll.movies.set(Movie.objects.filter(_id__in=movie_ids))

        coll.save()
    except (ValueError, TypeError):
        return Response({'detail': 'Dữ liệu tuyển tập không hợp lệ (kiểm tra thứ tự hoặc định dạng trường).'}, status=status.HTTP_400_BAD_REQUEST)
    except IntegrityError:
        return Response({'detail': 'Slug tuyển tập đã tồn tại.'}, status=status.HTTP_400_BAD_REQUEST)
    _invalidate_movie_cache()
    _invalidate_taxonomy_cache(collection_slug=old_slug)
    if coll.slug and coll.slug != old_slug:
        _invalidate_taxonomy_cache(collection_slug=coll.slug)
    return Response({'detail': 'Cập nhật tuyển tập thành công!'})


@api_view(['DELETE'])
@permission_classes([IsEditorOrAbove])
def deleteCollection(request, pk):
    """Xóa tuyển tập."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã tuyển tập không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        coll = Collection.objects.get(_id=uid)
        coll_slug = coll.slug
        coll.delete()
        _invalidate_movie_cache()
        _invalidate_taxonomy_cache(collection_slug=coll_slug)
        return Response({'detail': 'Đã xóa tuyển tập!'})
    except Collection.DoesNotExist:
        return Response({'detail': 'Không tìm thấy tuyển tập.'}, status=status.HTTP_404_NOT_FOUND)
