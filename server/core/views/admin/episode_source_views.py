import json
import logging
import os
import re
import uuid

from django.conf import settings
from django.db import transaction
from rest_framework import serializers as drf_serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core.models import Episode, EpisodeServer, Movie, ServerNode
from core.permissions import EDITOR_AND_ABOVE_ROLES, IsEditorOrAbove
from core.write_serializers import AdminEpisodeSourceSerializer, validate_safe_http_or_local_url

from ._shared import (
    IsModeratorReadOrEditorWrite,
    _get_authenticated_admin,
    _invalidate_movie_cache,
    _log_admin_action,
    _parse_uuid_safe,
)

logger = logging.getLogger('core.views.admin_suite_views')

_MAX_SUBTITLE_UPLOAD_BYTES = 2 * 1024 * 1024  # 2MB hard cap
_ALLOWED_SUBTITLE_EXTS = frozenset({'.srt', '.vtt'})


@api_view(['GET', 'POST'])
@permission_classes([IsModeratorReadOrEditorWrite])
def getMovieEpisodesGrouped(request, pk):
    """Module 3: Quản lý tập phim theo cấu trúc Phim bộ -> Phần (Season) -> Tập -> Nguồn."""
    if request.method == 'POST':
        return addSourceToEpisode(getattr(request, '_request', request), pk)

    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã phim không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        movie = Movie.objects.get(_id=uid)
    except Movie.DoesNotExist:
        return Response({'detail': 'Phim không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    episodes = Episode.objects.filter(movie=movie).order_by('season', 'number', 'priority', 'server_name')

    seasons_dict = {}
    for ep in episodes:
        s_num = ep.season or 1
        ep_num = ep.number or 1
        key = f"{s_num}-{ep_num}"

        if s_num not in seasons_dict:
            seasons_dict[s_num] = {}

        if ep_num not in seasons_dict[s_num]:
            seasons_dict[s_num][ep_num] = {
                'key': key,
                'season': s_num,
                'number': ep_num,
                'name': ep.name,
                'thumbnail_url': ep.thumbnail_url or '',
                'outro_start': ep.outro_start,
                'duration': ep.duration,
                'sources': [],
            }

        try:
            subs = json.loads(ep.subtitles_json or '[]')
        except Exception:
            subs = []
        try:
            auds = json.loads(ep.audio_tracks_json or '[]')
        except Exception:
            auds = []

        has_m3u8 = bool((ep.raw_m3u8_url or '').strip() or (ep.hls_url and '.m3u8' in ep.hls_url.lower()))
        has_iframe = bool((ep.embed_url or ep.url or '').strip())
        is_iframe_only = (not has_m3u8) and has_iframe
        hidden_note = 'Chỉ có Iframe - Đã ẩn chống lộ nguồn' if is_iframe_only else ''

        seasons_dict[s_num][ep_num]['sources'].append({
            '_id': str(ep._id),
            'server_name': ep.server_name,
            'server_kind': ep.server_kind,
            'stream_type': ep.stream_type,
            'url': ep.url,
            'hls_url': ep.hls_url,
            'priority': ep.priority,
            'is_active': ep.is_active,
            'is_manual': ep.is_manual,
            'is_iframe_only': is_iframe_only,
            'public_hidden_reason': hidden_note,
            'status_note': hidden_note,
            'subtitles': subs,
            'audio_tracks': auds,
        })

    seasons_list = []
    for s_num in sorted(seasons_dict.keys()):
        eps_list = [seasons_dict[s_num][ep_num] for ep_num in sorted(seasons_dict[s_num].keys())]
        seasons_list.append({
            'season': s_num,
            'episodes': eps_list,
        })

    return Response({
        'movie': {
            '_id': str(movie._id),
            'name': movie.name,
            'isMovie': movie.isMovie,
        },
        'seasons': seasons_list,
    })


@api_view(['PUT'])
@permission_classes([IsEditorOrAbove])
def updateEpisodeMetadata(request, pk):
    """Cập nhật thông tin tập (Tên, Ảnh thumbnail, Outro/Duration) cho toàn bộ nguồn của tập."""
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

    data = request.data
    try:
        season = int(data.get('season', 1))
        number = int(data.get('number', 1))
    except (ValueError, TypeError):
        return Response({'detail': 'Số mùa hoặc số tập không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    eps = Episode.objects.filter(movie=movie, season=season, number=number)
    if not eps.exists():
        return Response({'detail': 'Không tìm thấy tập phim để cập nhật.'}, status=status.HTTP_404_NOT_FOUND)

    update_fields = {}
    if 'name' in data:
        update_fields['name'] = str(data['name'] or '').strip()[:200]
    if 'thumbnail_url' in data:
        try:
            update_fields['thumbnail_url'] = validate_safe_http_or_local_url(data['thumbnail_url'], allow_relative=True)
        except drf_serializers.ValidationError as exc:
            return Response(
                {'detail': str(exc.detail[0] if isinstance(exc.detail, list) else exc.detail)},
                status=status.HTTP_400_BAD_REQUEST,
            )
    if 'outro_start' in data:
        update_fields['outro_start'] = data['outro_start']
    if 'duration' in data:
        update_fields['duration'] = data['duration']
    if 'new_season' in data and data['new_season']:
        update_fields['season'] = int(data['new_season'])
    if 'new_number' in data and data['new_number']:
        update_fields['number'] = int(data['new_number'])

    eps.update(**update_fields)
    _invalidate_movie_cache(str(movie._id), movie.slug)
    return Response({'detail': f"Đã cập nhật metadata tập {number} thành công!"})


@api_view(['DELETE'])
@permission_classes([IsEditorOrAbove])
def removeEpisodeGroup(request, pk):
    """Xóa toàn bộ các nguồn phát của một tập phim."""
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

    try:
        season = int(request.GET.get('season', 1))
        number = int(request.GET.get('number', 1))
    except (ValueError, TypeError):
        return Response({'detail': 'Số mùa hoặc số tập không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    deleted, _ = Episode.objects.filter(movie=movie, season=season, number=number).delete()
    _invalidate_movie_cache(str(movie._id), movie.slug)
    return Response({'detail': f"Đã xóa toàn bộ nguồn phát tập {number} (Phần {season})!", 'deleted': deleted})


def _resolve_target_server_node_for_episode(data: dict) -> ServerNode | None:
    """Resolve explicit server_node_id/server_node (raising ValidationError if missing) or fall back to primary active ServerNode."""
    raw_nid = data.get('server_node_id') or data.get('server_node')
    if raw_nid is not None and str(raw_nid).strip() != '':
        nid = _parse_uuid_safe(raw_nid)
        if nid is not None:
            found = ServerNode.objects.filter(_id=nid).first()
        else:
            found = ServerNode.objects.filter(code=str(raw_nid).strip().lower()).first()
        if found is None:
            raise drf_serializers.ValidationError({'server_node_id': 'Không tìm thấy máy chủ (ServerNode) tương ứng.'})
        return found
    return (
        ServerNode.objects.filter(is_active=True).order_by('priority', 'createdAt').first()
        or ServerNode.ensure_server_1()
    )


def _upsert_manual_episode(
    *,
    movie: Movie,
    server_node: ServerNode | None,
    audio_type: str,
    season: int,
    number: int,
    ep_slug: str,
    defaults: dict,
) -> tuple[Episode, bool]:
    """
    Upsert an Episode cleanly by looking up `(movie, server_node, audio_type, season, number)`
    FIRST before `slug`, preventing `IntegrityError` on `uniq_ep_node_audio_season_num`.
    """
    existing = Episode.objects.filter(
        movie=movie,
        server_node=server_node,
        audio_type=audio_type,
        season=season,
        number=number,
    ).first()
    if existing is None:
        existing = Episode.objects.filter(
            movie=movie,
            server_node=server_node,
            audio_type=audio_type,
            season=season,
            slug=ep_slug,
        ).first()

    if existing is not None:
        for k, v_val in defaults.items():
            setattr(existing, k, v_val)
        if existing.slug != ep_slug:
            slug_conflict = Episode.objects.filter(
                movie=movie,
                server_node=server_node,
                audio_type=audio_type,
                season=season,
                slug=ep_slug,
            ).exclude(_id=existing._id).exists()
            if not slug_conflict:
                existing.slug = ep_slug
        existing.save()
        return existing, False

    ep = Episode.objects.create(
        movie=movie,
        server_node=server_node,
        audio_type=audio_type,
        season=season,
        number=number,
        slug=ep_slug,
        **defaults,
    )
    return ep, True


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def bulkAddEpisodes(request, pk):
    """Nhập hàng loạt tập phim từ danh sách dạng text (1|url hoặc Tập 1|url), liên kết chuẩn ServerNode (B-C1)."""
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

    from core.services.cdn_rewriter import normalize_audio_type

    data = request.data if isinstance(request.data, dict) else {}
    season = int(data.get('season', 1) or 1)
    server_name = (data.get('server_name') or 'Vietsub #1').strip()[:100]
    server_kind = str(data.get('server_kind', 'vip') or 'vip').strip()[:20]
    lines_text = str(data.get('lines', '') or '')
    try:
        target_node = _resolve_target_server_node_for_episode(data)
    except drf_serializers.ValidationError as exc:
        detail = exc.detail.get('server_node_id') if isinstance(exc.detail, dict) else exc.detail
        return Response({'detail': str(detail)}, status=status.HTTP_400_BAD_REQUEST)
    raw_audio_in = str(data.get('audio_type') or '').strip()
    audio_type, _ = normalize_audio_type(raw_audio_in or server_name)

    created = 0
    updated = 0

    with transaction.atomic():
        ep_server, _ = EpisodeServer.objects.get_or_create(
            movie=movie,
            server_node=target_node,
            audio_type=audio_type,
            defaults={
                'server_name': server_name,
                'source_provider': 'local',
                'priority': target_node.priority if target_node and target_node.priority is not None else 1,
                'is_active': True,
            },
        )
        for raw_line in lines_text.splitlines():
            line = raw_line.strip()
            if not line or '|' not in line:
                continue
            parts = line.split('|', 1)
            part_name = parts[0].strip()
            url = parts[1].strip()
            try:
                url = validate_safe_http_or_local_url(url, allow_relative=True)
            except drf_serializers.ValidationError:
                continue
            if not url:
                continue

            num_match = re.search(r'\d+', part_name)
            ep_num = int(num_match.group()) if num_match else 1
            name = part_name if 'tập' in part_name.lower() or 'tap' in part_name.lower() else f"Tập {part_name}"
            ep_slug = f"tap-{ep_num}"

            clean_url_base = url.split('?', 1)[0].split('#', 1)[0].lower()
            hls_url = url if 'm3u8' in url.lower() else ''
            stream_type = 'hls' if hls_url else ('mp4' if clean_url_base.endswith(('.mp4', '.webm', '.mov', '.m4v')) else 'embed')
            embed_url = url if stream_type == 'embed' else ''

            _ep, is_created = _upsert_manual_episode(
                movie=movie,
                server_node=target_node,
                audio_type=audio_type,
                season=season,
                number=ep_num,
                ep_slug=ep_slug,
                defaults={
                    'server': ep_server,
                    'name': name,
                    'server_name': server_name,
                    'server_kind': server_kind,
                    'stream_type': stream_type,
                    'url': url,
                    'hls_url': hls_url,
                    'raw_m3u8_url': hls_url,
                    'embed_url': embed_url,
                    'is_active': True,
                    'is_manual': True,
                },
            )
            if is_created:
                created += 1
            else:
                updated += 1

    _invalidate_movie_cache(str(movie._id), movie.slug)
    return Response({'detail': f"Nhập hàng loạt thành công: {created} tập mới, {updated} tập cập nhật!", 'created': created, 'updated': updated})


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def addSourceToEpisode(request, pk):
    """Thêm một nguồn phát mới vào tập phim đã có (xác thực qua AdminEpisodeSourceSerializer & gán ServerNode chuẩn B-C1)."""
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

    data = request.data if isinstance(request.data, dict) else {}
    ser = AdminEpisodeSourceSerializer(data=data)
    if not ser.is_valid():
        return Response({'detail': 'Dữ liệu nguồn phát không hợp lệ.', 'errors': ser.errors}, status=status.HTTP_400_BAD_REQUEST)

    from core.services.cdn_rewriter import normalize_audio_type

    v = ser.validated_data
    season = v.get('season', 1)
    number = v.get('number', 1)
    url = (v.get('url') or '').strip()
    hls_url = (v.get('hls_url') or '').strip() or (url if 'm3u8' in url.lower() else '')
    raw_m3u8_url = (v.get('raw_m3u8_url') or '').strip()
    if not raw_m3u8_url:
        if hls_url and '.m3u8' in hls_url.lower():
            raw_m3u8_url = hls_url
        elif url and '.m3u8' in url.lower():
            raw_m3u8_url = url
        elif hls_url:
            raw_m3u8_url = hls_url
    embed_url = (v.get('embed_url') or '').strip()
    srv_name = (v.get('server_name') or 'Vietsub #2').strip()
    clean_url_base = url.split('?', 1)[0].split('#', 1)[0].lower()
    inferred_stream_type = (
        'hls' if 'm3u8' in (hls_url or url).lower()
        else ('mp4' if clean_url_base.endswith(('.mp4', '.webm', '.mov', '.m4v')) else v.get('stream_type', 'embed'))
    )
    if not embed_url and inferred_stream_type == 'embed' and url:
        embed_url = url

    thumb_url = None
    if data.get('thumbnail_url'):
        try:
            thumb_url = validate_safe_http_or_local_url(data.get('thumbnail_url'), allow_relative=True)
        except drf_serializers.ValidationError as exc:
            return Response({'detail': str(exc.detail[0] if isinstance(exc.detail, list) else exc.detail)}, status=status.HTTP_400_BAD_REQUEST)

    outro_val = None
    if data.get('outro_start') is not None and str(data.get('outro_start')).strip() != '':
        try:
            outro_val = float(data.get('outro_start'))
        except (ValueError, TypeError):
            outro_val = None

    try:
        target_node = _resolve_target_server_node_for_episode({
            'server_node_id': v.get('server_node_id') or data.get('server_node_id'),
            'server_node': v.get('server_node') or data.get('server_node'),
        })
    except drf_serializers.ValidationError as exc:
        detail = exc.detail.get('server_node_id') if isinstance(exc.detail, dict) else exc.detail
        return Response({'detail': str(detail)}, status=status.HTTP_400_BAD_REQUEST)
    raw_audio_in = str(v.get('audio_type') or data.get('audio_type') or '').strip()
    audio_type, _ = normalize_audio_type(raw_audio_in or srv_name)
    ep_slug = f"tap-{number}"

    with transaction.atomic():
        ep_server, _ = EpisodeServer.objects.get_or_create(
            movie=movie,
            server_node=target_node,
            audio_type=audio_type,
            defaults={
                'server_name': srv_name,
                'source_provider': 'local',
                'priority': v.get('priority', 1),
                'is_active': v.get('is_active', True),
            },
        )
        ep, _ = _upsert_manual_episode(
            movie=movie,
            server_node=target_node,
            audio_type=audio_type,
            season=season,
            number=number,
            ep_slug=ep_slug,
            defaults={
                'server': ep_server,
                'server_name': srv_name,
                'name': (v.get('name') or '').strip() or f"Tập {number}",
                'thumbnail_url': thumb_url,
                'outro_start': outro_val,
                'server_kind': v.get('server_kind', 'vip'),
                'stream_type': inferred_stream_type,
                'url': url,
                'hls_url': hls_url,
                'raw_m3u8_url': raw_m3u8_url,
                'embed_url': embed_url,
                'priority': v.get('priority', 1),
                'is_active': v.get('is_active', True),
                'is_manual': True,
            },
        )
    _invalidate_movie_cache(str(movie._id), movie.slug)
    _log_admin_action(
        request, user, 'add_episode_source', 'Episode', str(ep._id),
        f'Thêm nguồn phát tập S{season}E{number} ({ep.server_name}) cho phim {movie.name}'
    )
    return Response({'detail': 'Đã thêm nguồn phát mới!', '_id': str(ep._id), 'server_node_id': str(target_node._id) if target_node else None}, status=status.HTTP_201_CREATED)


@api_view(['PUT'])
@permission_classes([IsEditorOrAbove])
def updateSource(request, pk):
    """Cập nhật thuộc tính của một nguồn phát qua AdminEpisodeSourceSerializer."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã nguồn phát không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        source = Episode.objects.get(_id=uid)
    except Episode.DoesNotExist:
        return Response({'detail': 'Không tìm thấy nguồn phát.'}, status=status.HTTP_404_NOT_FOUND)

    data = request.data if isinstance(request.data, dict) else {}
    ser = AdminEpisodeSourceSerializer(data=data, partial=True)
    if not ser.is_valid():
        return Response({'detail': 'Dữ liệu cập nhật nguồn phát không hợp lệ.', 'errors': ser.errors}, status=status.HTTP_400_BAD_REQUEST)
    v = ser.validated_data

    if 'server_name' in data and v.get('server_name'):
        new_srv_name = str(v['server_name']).strip()
        if new_srv_name != source.server_name:
            colliding_qs = Episode.objects.filter(
                movie=source.movie,
                season=source.season,
                number=source.number,
                server_name=new_srv_name,
            ).exclude(_id=source._id)
            if colliding_qs.exists():
                force_replace = (
                    str(request.GET.get('force_replace', '')).strip().lower() in ('1', 'true', 'yes')
                    or bool(data.get('force_replace'))
                )
                if not force_replace:
                    return Response(
                        {
                            'detail': f"Đã tồn tại nguồn phát '{new_srv_name}' cho tập {source.number} (Phần {source.season}). Truyền ?force_replace=true để xác nhận ghi đè.",
                            'conflict_server_name': new_srv_name,
                            'conflict_count': colliding_qs.count(),
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                colliding_qs.delete()
            source.server_name = new_srv_name
    if 'server_kind' in data:
        source.server_kind = v['server_kind']
    if 'stream_type' in data:
        source.stream_type = v['stream_type']
    if 'url' in data:
        source.url = v['url']
        if 'm3u8' in str(source.url or '').lower():
            if not data.get('hls_url'):
                source.hls_url = source.url
            source.raw_m3u8_url = source.url
            source.stream_type = 'hls'
    if 'hls_url' in data:
        source.hls_url = v['hls_url']
        if source.hls_url:
            source.raw_m3u8_url = source.hls_url
            source.stream_type = 'hls'
    if 'raw_m3u8_url' in data:
        source.raw_m3u8_url = v['raw_m3u8_url']
    if 'embed_url' in data:
        source.embed_url = v['embed_url']
    if 'priority' in data:
        source.priority = v['priority']
    if 'is_active' in data:
        source.is_active = v['is_active']

    if 'subtitles' in data:
        source.subtitles_json = json.dumps(data['subtitles'], ensure_ascii=False) if isinstance(data['subtitles'], list) else str(data['subtitles'])
    if 'audio_tracks' in data:
        source.audio_tracks_json = json.dumps(data['audio_tracks'], ensure_ascii=False) if isinstance(data['audio_tracks'], list) else str(data['audio_tracks'])

    source.is_manual = True
    source.save()
    if source.movie:
        _invalidate_movie_cache(str(source.movie._id), source.movie.slug)
    return Response({'detail': 'Đã cập nhật nguồn phát thành công!'})


@api_view(['DELETE'])
@permission_classes([IsEditorOrAbove])
def deleteSource(request, pk):
    """Xóa một nguồn phát đơn lẻ."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã nguồn phát không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        source = Episode.objects.get(_id=uid)
        m = source.movie
        source.delete()
        if m:
            _invalidate_movie_cache(str(m._id), m.slug)
        return Response({'detail': 'Đã xóa nguồn phát!'})
    except Episode.DoesNotExist:
        return Response({'detail': 'Không tìm thấy nguồn phát.'}, status=status.HTTP_404_NOT_FOUND)


def _convert_srt_to_vtt(srt_content: str) -> str:
    """Chuyển đổi phụ đề định dạng SRT sang WebVTT (.vtt)."""
    text = srt_content.replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'(\d{2}:\d{2}:\d{2}),(\d{3})', r'\1.\2', text)
    return "WEBVTT\n\n" + text.strip() + "\n"


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def manageSourceSubtitles(request, pk):
    """Tải lên tệp phụ đề (.srt hoặc .vtt, tối đa 2MB, UTF-8 hợp lệ) hoặc liên kết phụ đề an toàn."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã nguồn phát không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        source = Episode.objects.get(_id=uid)
    except Episode.DoesNotExist:
        return Response({'detail': 'Không tìm thấy nguồn phát.'}, status=status.HTTP_404_NOT_FOUND)

    lang = str(request.data.get('lang', 'vi') or 'vi').strip()[:16]
    label = str(request.data.get('label', 'Tiếng Việt') or 'Tiếng Việt').strip()[:64]
    apply_all = str(request.data.get('apply_all', '')).lower() in ('1', 'true', 'yes')

    sub_url = ''
    sub_file = request.FILES.get('file')

    if sub_file:
        ext = os.path.splitext(str(getattr(sub_file, 'name', '') or ''))[1].lower()
        if ext not in _ALLOWED_SUBTITLE_EXTS:
            return Response(
                {'detail': 'Định dạng phụ đề không hợp lệ. Chỉ chấp nhận tệp .srt hoặc .vtt.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if getattr(sub_file, 'size', 0) > _MAX_SUBTITLE_UPLOAD_BYTES:
            return Response(
                {'detail': 'Dung lượng tệp phụ đề vượt quá giới hạn tối đa 2MB.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_bytes = sub_file.read(_MAX_SUBTITLE_UPLOAD_BYTES + 1)
        if len(raw_bytes) > _MAX_SUBTITLE_UPLOAD_BYTES:
            return Response(
                {'detail': 'Dung lượng tệp phụ đề vượt quá giới hạn tối đa 2MB.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            content = raw_bytes.decode('utf-8-sig')
        except UnicodeDecodeError:
            return Response(
                {'detail': 'Tệp phụ đề phải được mã hóa chuẩn UTF-8 hợp lệ.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        sub_dir = os.path.join(settings.MEDIA_ROOT, 'subtitles')
        os.makedirs(sub_dir, exist_ok=True)

        filename = f"sub_{uuid.uuid4().hex[:12]}.vtt"
        file_path = os.path.join(sub_dir, filename)

        if ext == '.srt':
            vtt_content = _convert_srt_to_vtt(content)
        else:
            vtt_content = content if content.lstrip().startswith('WEBVTT') else f"WEBVTT\n\n{content}"

        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(vtt_content)

        sub_url = f"/media/subtitles/{filename}"
    else:
        raw_sub_url = str(request.data.get('url', '') or '').strip()
        if raw_sub_url:
            try:
                sub_url = validate_safe_http_or_local_url(raw_sub_url, allow_relative=True)
            except drf_serializers.ValidationError as exc:
                return Response(
                    {'detail': str(exc.detail[0] if isinstance(exc.detail, list) else exc.detail)},
                    status=status.HTTP_400_BAD_REQUEST,
                )

    if not sub_url:
        return Response({'detail': 'Vui lòng tải lên tệp (.srt, .vtt) hoặc nhập đường dẫn phụ đề.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        subs = json.loads(source.subtitles_json or '[]')
    except Exception:
        subs = []

    subs = [s for s in subs if s.get('lang') != lang]
    subs.append({'lang': lang, 'label': label, 'url': sub_url})

    source.subtitles_json = json.dumps(subs, ensure_ascii=False)
    source.save()

    if apply_all and source.movie:
        Episode.objects.filter(
            movie=source.movie,
            season=source.season,
            number=source.number,
        ).update(subtitles_json=source.subtitles_json)

    if source.movie:
        _invalidate_movie_cache(str(source.movie._id), source.movie.slug)
    return Response({'detail': f"Đã lưu phụ đề '{label}' thành công!", 'subtitles': subs})


@api_view(['DELETE'])
@permission_classes([IsEditorOrAbove])
def deleteSourceSubtitle(request, pk):
    """Xóa phụ đề khỏi nguồn phát."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã nguồn phát không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        source = Episode.objects.get(_id=uid)
    except Episode.DoesNotExist:
        return Response({'detail': 'Không tìm thấy nguồn phát.'}, status=status.HTTP_404_NOT_FOUND)

    url_to_remove = request.GET.get('url')
    try:
        subs = json.loads(source.subtitles_json or '[]')
    except Exception:
        subs = []

    subs = [s for s in subs if s.get('url') != url_to_remove]
    source.subtitles_json = json.dumps(subs, ensure_ascii=False)
    source.save()
    if source.movie:
        _invalidate_movie_cache(str(source.movie._id), source.movie.slug)
    return Response({'detail': 'Đã xóa phụ đề thành công!', 'subtitles': subs})
