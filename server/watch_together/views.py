"""
REST API views for Watch Together (User + Admin).
All hot room state is read/written from Redis (`watch_together.redis_state.store`).
Only WatchTogetherSetting and WatchUserModeration touch PostgreSQL.
"""
from __future__ import annotations

import secrets
import string
import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password, make_password
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from core.models import Episode, Movie
from core.permissions import IsActiveNonBannedUser, IsAdminOrSuperAdmin

from .models import WatchTogetherSetting, WatchUserModeration
from .moderation import apply_moderation, is_user_moderated, revoke_moderation
from .redis_state import TICKET_TTL_SECONDS, now_ms, sanitize_no_stream_urls, store
from .serializers import (
    CreateRoomSerializer,
    InviteUserSerializer,
    UpdateRoomSerializer,
    VerifyRoomPasswordSerializer,
    WatchTogetherSettingSerializer,
    WatchUserModerationSerializer,
)
from .settings_cache import (
    broadcast_config_updated,
    broadcast_room_closed,
    broadcast_to_room,
    get_ice_servers,
    get_watch_settings_dict,
    invalidate_watch_settings_cache,
)

User = get_user_model()

ROOM_CODE_ALPHABET = string.ascii_uppercase + string.digits


def _generate_room_code(length: int = 6) -> str:
    for _ in range(20):
        code = ''.join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(length))
        if store.get_room_meta(code) is None:
            return code
    return uuid.uuid4().hex[:8].upper()


def _sanitize_poster_url(raw: str) -> str:
    val = str(raw or '').strip()
    if not val:
        return ''
    lower = val.lower()
    if lower.startswith(('http://', 'https://')) or (val.startswith('/') and not val.startswith('//')):
        return val[:500]
    return ''


def _resolve_movie_and_episode_with_found(data: dict) -> tuple[dict, bool]:
    """Resolve movie/episode metadata from DB if provided; NEVER return stream URLs."""
    from core.views.movies._helpers import find_movie_by_id_or_slug

    movie_id = str(data.get('movie_id') or '').strip()
    movie_slug = str(data.get('movie_slug') or '').strip()
    movie_title = str(data.get('movie_title') or '').strip()
    movie_poster = _sanitize_poster_url(data.get('movie_poster') or '')
    episode_id = str(data.get('episode_id') or '').strip()
    episode_name = str(data.get('episode_name') or '').strip()

    movie_obj = None
    if movie_id:
        movie_obj = find_movie_by_id_or_slug(movie_id, published_only=True)
    if movie_obj is None and movie_slug:
        movie_obj = find_movie_by_id_or_slug(movie_slug, published_only=True)

    if movie_obj is not None:
        movie_id = str(movie_obj._id)
        movie_slug = movie_obj.slug or str(movie_obj._id)
        movie_title = movie_obj.name or movie_title
        movie_poster = _sanitize_poster_url(movie_obj.poster_url or movie_obj.thumb_url or movie_poster)

    ep_obj = None
    if episode_id:
        ep_qs = (
            Episode.objects.filter(movie=movie_obj, is_active=True)
            if movie_obj is not None
            else Episode.objects.filter(is_active=True)
        )
        if len(episode_id) in (32, 36):
            try:
                ep_uid = uuid.UUID(episode_id)
                ep_obj = ep_qs.filter(_id=ep_uid).only('_id', 'name', 'number', 'slug').first()
            except (ValueError, TypeError, AttributeError):
                ep_obj = None
        if ep_obj is None:
            ep_obj = ep_qs.filter(slug=episode_id).only('_id', 'name', 'number', 'slug').first()

    if ep_obj is None and not episode_id and movie_obj is not None:
        ep_obj = (
            Episode.objects.filter(movie=movie_obj, is_active=True)
            .order_by('season', 'number', 'priority', 'server_name')
            .only('_id', 'name', 'number', 'slug')
            .first()
        )

    if ep_obj is not None:
        episode_id = str(ep_obj._id)
        episode_name = ep_obj.name or f"Tập {ep_obj.number or 1}"

    return {
        'movie_id': movie_id,
        'movie_slug': movie_slug,
        'movie_title': movie_title,
        'movie_poster': movie_poster,
        'episode_id': episode_id,
        'episode_name': episode_name,
    }, (movie_obj is not None)


def _resolve_movie_and_episode(data: dict) -> dict:
    """Resolve movie/episode metadata from DB if provided; NEVER return stream URLs."""
    resolved, _ = _resolve_movie_and_episode_with_found(data)
    return resolved


def _cancel_consumer_room_timers(room_code: str):
    from .consumers import WatchRoomConsumer
    WatchRoomConsumer.cancel_room_timers(room_code)


def _serialize_room_summary(meta: dict, host_usernames: dict[int, str] | None = None) -> dict:
    code = meta['code']
    host_id = int(meta.get('host_id', 0))
    if host_usernames is not None:
        host_username = host_usernames.get(host_id, '')
    else:
        u = User.objects.filter(pk=host_id).only('username').first()
        host_username = u.username if u else ''
    summary = sanitize_no_stream_urls(dict(meta))
    summary['host_username'] = host_username
    summary['member_count'] = store.member_count(code)
    summary['voice_count'] = len(store.get_voice_peers(code))
    return summary


# ==============================================================================
# USER ENDPOINTS
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def get_public_config(request):
    cfg = get_watch_settings_dict()
    return Response({
        'is_enabled': cfg['is_enabled'],
        'enable_voice_chat': cfg['enable_voice_chat'],
        'enable_drawing_canvas': False,
        'enable_fun_interactions': cfg['enable_fun_interactions'],
        'max_rooms_per_user': cfg['max_rooms_per_user'],
        'max_users_per_room': cfg['max_users_per_room'],
        'max_voice_speakers_per_room': cfg['max_voice_speakers_per_room'],
        'default_slow_mode_seconds': cfg['default_slow_mode_seconds'],
        'ice_servers': get_ice_servers(),
    })


@api_view(['POST'])
@permission_classes([IsActiveNonBannedUser])
def issue_ws_ticket(request):
    cfg = get_watch_settings_dict()
    is_admin = bool(request.user.is_staff or request.user.is_superuser)
    if not cfg.get('is_enabled', True) and not is_admin:
        return Response(
            {'detail': 'Tính năng Xem Cùng Nhau hiện đang tạm tắt.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    banned, mod_info = is_user_moderated(request.user.id, WatchUserModeration.ACTION_BAN_ROOM)
    if banned and not is_admin:
        return Response(
            {
                'detail': 'Tài khoản của bạn đang bị cấm tham gia Xem Cùng Nhau.',
                'reason': (mod_info or {}).get('reason', ''),
                'expires_at': (mod_info or {}).get('expires_at'),
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    token = store.create_ws_ticket(request.user.id, ttl=TICKET_TTL_SECONDS)
    return Response({
        'ticket': token,
        'expires_in': TICKET_TTL_SECONDS,
    })


@api_view(['POST'])
@permission_classes([IsActiveNonBannedUser])
def create_room(request):
    cfg = get_watch_settings_dict()
    if not cfg.get('is_enabled', True):
        return Response(
            {'detail': 'Tính năng Xem Cùng Nhau hiện đang tạm tắt.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    banned, mod_info = is_user_moderated(request.user.id, WatchUserModeration.ACTION_BAN_ROOM)
    if banned:
        return Response(
            {
                'detail': 'Tài khoản của bạn đang bị cấm tạo/tham gia phòng Xem Cùng Nhau.',
                'reason': (mod_info or {}).get('reason', ''),
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    max_rooms = int(cfg.get('max_rooms_per_user', 1))
    current_hosted = store.count_rooms_hosted_by(request.user.id)
    if current_hosted >= max_rooms:
        uid = int(request.user.id)
        existing_code = ''
        for r in store.list_active_rooms():
            if int(r.get('host_id', 0)) == uid:
                existing_code = str(r.get('code') or '')
                break
        if not existing_code:
            existing_code = str(store.get_user_active_room(uid) or '')
        err_payload = {'detail': f'Bạn chỉ được tạo tối đa {max_rooms} phòng đang hoạt động cùng lúc.'}
        if existing_code:
            err_payload['existing_room_code'] = existing_code
        return Response(err_payload, status=status.HTTP_400_BAD_REQUEST)

    ser = CreateRoomSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    vd = ser.validated_data

    has_explicit_movie = bool(str(vd.get('movie_id') or '').strip() or str(vd.get('movie_slug') or '').strip())
    resolved, movie_found = _resolve_movie_and_episode_with_found(vd)
    if has_explicit_movie and not movie_found:
        return Response(
            {'detail': 'Không tìm thấy phim được chọn trên hệ thống.'},
            status=status.HTTP_404_NOT_FOUND,
        )

    code = _generate_room_code()
    raw_password = str(vd.get('password') or '').strip()
    pw_hash = make_password(raw_password) if raw_password else ''

    meta = store.create_room(code, {
        'host_id': request.user.id,
        'co_host_ids': [],
        'movie_id': resolved['movie_id'],
        'movie_slug': resolved['movie_slug'],
        'movie_title': resolved['movie_title'],
        'movie_poster': resolved['movie_poster'],
        'episode_id': resolved['episode_id'],
        'episode_name': resolved['episode_name'],
        'privacy': vd.get('privacy', 'public'),
        'password_hash': pw_hash,
        'whitelist_ids': vd.get('whitelist_ids', []),
        'banned_ids': [],
        'is_playing': False,
        'video_time': 0.0,
        'slow_mode': vd.get('slow_mode', cfg.get('default_slow_mode_seconds', 2)),
        'allow_guest_voice': vd.get('allow_guest_voice', True),
    })
    # Host automatically gets granted room access
    store.grant_room_access(code, request.user.id)
    return Response(_serialize_room_summary(meta, {request.user.id: request.user.username}), status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsActiveNonBannedUser])
def lookup_room(request):
    q = str(request.query_params.get('q') or '').strip()
    if not q:
        return Response({'detail': 'Thiếu tham số tìm kiếm q.'}, status=status.HTTP_400_BAD_REQUEST)

    # 1. Exact room code lookup (only path allowed to discover privacy == 'private')
    meta = store.get_room_meta(q.upper())

    # 2. Lookup by numeric host user_id or username / account_code (NEVER expose private rooms)
    if meta is None:
        target_user_id = None
        if q.isdigit():
            target_user_id = int(q)
        else:
            u = User.objects.filter(username__iexact=q).only('id').first()
            if u is None:
                u = User.objects.filter(profile__account_code__iexact=q).only('id').first()
            if u is not None:
                target_user_id = u.id

        if target_user_id is not None:
            active_code = store.get_user_active_room(target_user_id)
            if active_code:
                candidate = store.get_room_meta(active_code)
                if candidate is not None and candidate.get('privacy') != 'private':
                    meta = candidate
            if meta is None:
                for room in store.list_active_rooms():
                    if room.get('privacy') == 'private':
                        continue
                    if int(room.get('host_id', 0)) == int(target_user_id):
                        meta = room
                        break

    if meta is None:
        return Response({'detail': 'Không tìm thấy phòng phù hợp.'}, status=status.HTTP_404_NOT_FOUND)

    uid = int(request.user.id)
    is_banned = uid in (meta.get('banned_ids') or [])
    is_host_or_cohost = uid == int(meta.get('host_id', 0)) or uid in (meta.get('co_host_ids') or [])
    can_join = not is_banned and (
        meta.get('privacy') != 'whitelist'
        or is_host_or_cohost
        or uid in (meta.get('whitelist_ids') or [])
    )
    if not can_join:
        return Response({
            'found': True,
            'can_join': False,
            'privacy': meta.get('privacy', 'public'),
        })

    summary = _serialize_room_summary(meta)
    summary['can_join'] = True
    return Response(summary)


@api_view(['POST'])
@permission_classes([IsActiveNonBannedUser])
def verify_room_password(request, room_code: str):
    code = str(room_code or '').strip().upper()
    meta = store.get_room_meta(code)
    if not meta:
        return Response({'detail': 'Phòng xem chung đã đóng hoặc không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    pw_hash = meta.get('_password_hash') or ''
    # If room has no password, or user is host, access is granted automatically
    if not pw_hash or int(meta.get('host_id', 0)) == int(request.user.id):
        token = store.grant_room_access(code, request.user.id)
        return Response({'ok': True, 'success': True, 'room_access_token': token})

    # Rate limiting: Max 5 failed attempts per 60s per IP/User (anti-brute-force)
    ip = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0].strip() or request.META.get('REMOTE_ADDR') or 'ip'
    key_id = f"{request.user.id}_{ip}"
    allowed, retry_or_rem = store.record_password_attempt(code, key_id, max_attempts=5, window_seconds=60)
    if not allowed:
        return Response(
            {'detail': f'Bạn đã nhập sai mật khẩu quá 5 lần liên tiếp. Vui lòng thử lại sau {retry_or_rem} giây.'},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    ser = VerifyRoomPasswordSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    password_input = ser.validated_data['password']

    if check_password(password_input, pw_hash):
        store.reset_password_attempts(code, key_id)
        token = store.grant_room_access(code, request.user.id)
        return Response({'ok': True, 'success': True, 'room_access_token': token})

    return Response(
        {
            'detail': f'Mật khẩu phòng không chính xác. Bạn còn {retry_or_rem} lần thử.',
            'remaining_attempts': retry_or_rem,
        },
        status=status.HTTP_400_BAD_REQUEST,
    )


@api_view(['GET'])
@permission_classes([AllowAny])
def list_public_rooms(request):
    rooms = [r for r in store.list_active_rooms() if r.get('privacy') == 'public']
    host_ids = {int(r['host_id']) for r in rooms if r.get('host_id')}
    host_map = dict(User.objects.filter(pk__in=host_ids).values_list('id', 'username'))
    data = [_serialize_room_summary(r, host_map) for r in rooms]
    data.sort(key=lambda item: (-int(item.get('member_count', 0)), -int(item.get('created_at', 0))))
    return Response({'results': data, 'count': len(data)})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_rooms(request):
    uid = int(request.user.id)
    active_code = store.get_user_active_room(uid)
    active_room = None
    if active_code:
        meta = store.get_room_meta(active_code)
        if meta:
            active_room = _serialize_room_summary(meta)

    hosted = [
        _serialize_room_summary(r, {uid: request.user.username})
        for r in store.list_active_rooms()
        if int(r.get('host_id', 0)) == uid
    ]
    return Response({
        'active_room': active_room,
        'hosted_rooms': hosted,
    })


def _close_room_for_request(request, room_code: str) -> Response:
    code = room_code.upper()
    meta = store.get_room_meta(code)
    if not meta:
        return Response({'detail': 'Phòng không tồn tại hoặc đã đóng.'}, status=status.HTTP_404_NOT_FOUND)

    is_host = int(meta.get('host_id', 0)) == int(request.user.id)
    is_admin = bool(request.user.is_staff or request.user.is_superuser)
    if not (is_host or is_admin):
        return Response(
            {'detail': 'Chỉ chủ phòng mới có quyền đóng phòng.'},
            status=status.HTTP_403_FORBIDDEN,
        )

    reason = str(request.data.get('reason') or 'Chủ phòng đã đóng phòng.')[:300]
    _cancel_consumer_room_timers(code)
    broadcast_room_closed(code, {
        'type': 'ROOM_CLOSED',
        'reason': reason,
        'closed_by': request.user.id,
    })
    store.destroy_room(code)
    return Response({'ok': True, 'room_code': code}, status=status.HTTP_200_OK)


def _patch_room_for_request(request, room_code: str) -> Response:
    code = room_code.upper()
    meta = store.get_room_meta(code)
    if not meta:
        return Response({'detail': 'Phòng không tồn tại hoặc đã đóng.'}, status=status.HTTP_404_NOT_FOUND)

    uid = int(request.user.id)
    is_host_or_cohost = uid == int(meta.get('host_id', 0)) or uid in (meta.get('co_host_ids') or [])
    is_admin = bool(request.user.is_staff or request.user.is_superuser)
    if not (is_host_or_cohost or is_admin):
        return Response(
            {'detail': 'Chỉ chủ phòng hoặc đồng chủ phòng mới có quyền cập nhật phòng.'},
            status=status.HTTP_403_FORBIDDEN,
        )

    ser = UpdateRoomSerializer(data=request.data, partial=True)
    ser.is_valid(raise_exception=True)
    vd = ser.validated_data

    updates: dict = {}
    for field in ('privacy', 'whitelist_ids', 'slow_mode', 'allow_guest_voice'):
        if field in vd:
            updates[field] = vd[field]
    if 'password' in vd:
        raw_pw = str(vd.get('password') or '').strip()
        updates['password_hash'] = make_password(raw_pw) if raw_pw else ''

    raw_movie_id = str(vd.get('movie_id') or '').strip()
    raw_movie_slug = str(vd.get('movie_slug') or '').strip()
    raw_episode_id = str(vd.get('episode_id') or '').strip()
    movie_changed = bool(raw_movie_id or raw_movie_slug)
    episode_changed = False

    if movie_changed:
        resolved, movie_found = _resolve_movie_and_episode_with_found(vd)
        if not movie_found:
            return Response(
                {'detail': 'Không tìm thấy phim được chọn trên hệ thống.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        ts = now_ms()
        is_playing = bool(vd.get('is_playing', False))
        updates.update({
            'movie_id': resolved['movie_id'],
            'movie_slug': resolved['movie_slug'],
            'movie_title': resolved['movie_title'],
            'movie_poster': resolved['movie_poster'],
            'episode_id': resolved['episode_id'],
            'episode_name': resolved['episode_name'],
            'video_time': 0.0,
            'is_playing': is_playing,
            'server_timestamp': ts,
        })
        updated = store.update_room_meta(code, updates) or meta
        broadcast_to_room(code, sanitize_no_stream_urls({
            'type': 'CHANGE_MOVIE',
            'user_id': uid,
            'movie_id': updated['movie_id'],
            'movie_slug': updated['movie_slug'],
            'movie_title': updated['movie_title'],
            'movie_poster': updated['movie_poster'],
            'episode_id': updated['episode_id'],
            'episode_name': updated['episode_name'],
            'video_time': 0.0,
            'is_playing': is_playing,
            'server_timestamp': ts,
        }))
        return Response(_serialize_room_summary(updated), status=status.HTTP_200_OK)

    if raw_episode_id:
        episode_changed = True
        resolved_ep, _ = _resolve_movie_and_episode_with_found({
            'movie_id': meta.get('movie_id', ''),
            'movie_slug': meta.get('movie_slug', ''),
            'episode_id': raw_episode_id,
            'episode_name': vd.get('episode_name', ''),
        })
        ts = now_ms()
        is_playing = bool(vd.get('is_playing', True))
        updates.update({
            'episode_id': resolved_ep['episode_id'] or raw_episode_id,
            'episode_name': resolved_ep['episode_name'] or str(vd.get('episode_name') or '')[:120],
            'video_time': 0.0,
            'is_playing': is_playing,
            'server_timestamp': ts,
        })
        updated = store.update_room_meta(code, updates) or meta
        broadcast_to_room(code, sanitize_no_stream_urls({
            'type': 'CHANGE_EPISODE',
            'user_id': uid,
            'episode_id': updated['episode_id'],
            'episode_name': updated['episode_name'],
            'video_time': 0.0,
            'is_playing': is_playing,
            'server_timestamp': ts,
        }))
        return Response(_serialize_room_summary(updated), status=status.HTTP_200_OK)

    updated = store.update_room_meta(code, updates) if updates else meta
    if updates and not episode_changed:
        broadcast_to_room(code, {'type': 'ROOM_UPDATED', 'room': sanitize_no_stream_urls(updated or meta)})
    return Response(_serialize_room_summary(updated or meta), status=status.HTTP_200_OK)


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsActiveNonBannedUser])
def room_detail(request, room_code: str):
    code = room_code.upper()
    meta = store.get_room_meta(code)
    if not meta:
        return Response({'detail': 'Phòng không tồn tại hoặc đã đóng.'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response(_serialize_room_summary(meta), status=status.HTTP_200_OK)
    if request.method == 'PATCH':
        return _patch_room_for_request(request, room_code)
    return _close_room_for_request(request, room_code)


@api_view(['DELETE'])
@permission_classes([IsActiveNonBannedUser])
def delete_room(request, room_code: str):
    return _close_room_for_request(request, room_code)


@api_view(['POST'])
@permission_classes([IsActiveNonBannedUser])
def close_room(request, room_code: str):
    return _close_room_for_request(request, room_code)


@api_view(['POST'])
@permission_classes([IsActiveNonBannedUser])
def invite_to_room(request, room_code: str):
    meta = store.get_room_meta(room_code.upper())
    if not meta:
        return Response({'detail': 'Phòng không tồn tại hoặc đã đóng.'}, status=status.HTTP_404_NOT_FOUND)

    uid = int(request.user.id)
    is_host_or_cohost = uid == int(meta.get('host_id', 0)) or uid in (meta.get('co_host_ids') or [])
    is_member = store.get_member(meta['code'], uid) is not None
    if not is_host_or_cohost and not is_member:
        return Response({'detail': 'Bạn phải ở trong phòng để gửi lời mời.'}, status=status.HTTP_403_FORBIDDEN)

    ser = InviteUserSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    vd = ser.validated_data

    target_user = None
    if vd.get('target_user_id'):
        target_user = User.objects.filter(pk=vd['target_user_id'], is_active=True).first()
    elif vd.get('username'):
        target_user = User.objects.filter(username__iexact=vd['username'].strip(), is_active=True).first()
    elif vd.get('account_code'):
        target_user = User.objects.filter(profile__account_code__iexact=vd['account_code'].strip(), is_active=True).first()

    if target_user is None:
        return Response({'detail': 'Không tìm thấy người dùng được mời.'}, status=status.HTTP_404_NOT_FOUND)
    if target_user.id == request.user.id:
        return Response({'detail': 'Không thể tự mời chính mình.'}, status=status.HTTP_400_BAD_REQUEST)

    # Auto-add to whitelist when host/co-host invites into a whitelist room
    if meta.get('privacy') == 'whitelist' and is_host_or_cohost:
        wl = list(meta.get('whitelist_ids') or [])
        if target_user.id not in wl:
            wl.append(target_user.id)
            store.update_room_meta(meta['code'], {'whitelist_ids': wl})

    invite = {
        'id': uuid.uuid4().hex,
        'room_code': meta['code'],
        'movie_title': meta.get('movie_title', ''),
        'movie_poster': meta.get('movie_poster', ''),
        'from_user_id': request.user.id,
        'from_username': request.user.username,
        'message': vd.get('message', ''),
        'created_at': now_ms(),
    }
    store.add_invite(target_user.id, invite)
    return Response(invite, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def list_invites(request):
    invites = store.get_invites(request.user.id)
    # Keep only invites whose room is still active
    valid = [inv for inv in invites if store.get_room_meta(inv.get('room_code', '')) is not None]
    return Response({'results': valid, 'count': len(valid)})


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def delete_invite(request, invite_id: str):
    removed = store.delete_invite(request.user.id, invite_id)
    if not removed:
        return Response({'detail': 'Không tìm thấy lời mời.'}, status=status.HTTP_404_NOT_FOUND)
    return Response(status=status.HTTP_204_NO_CONTENT)


# ==============================================================================
# ADMIN ENDPOINTS
# ==============================================================================

@api_view(['GET', 'PATCH'])
@permission_classes([IsAdminOrSuperAdmin])
def admin_settings(request):
    setting = WatchTogetherSetting.get_solo()
    if request.method == 'GET':
        return Response(WatchTogetherSettingSerializer(setting).data)

    ser = WatchTogetherSettingSerializer(setting, data=request.data, partial=True)
    ser.is_valid(raise_exception=True)
    ser.save()
    invalidate_watch_settings_cache()
    cfg = get_watch_settings_dict(force_refresh=True)
    broadcast_config_updated(cfg)
    return Response(WatchTogetherSettingSerializer(setting).data)


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def admin_active_rooms(request):
    rooms = store.list_active_rooms()
    host_ids = {int(r['host_id']) for r in rooms if r.get('host_id')}
    host_map = dict(User.objects.filter(pk__in=host_ids).values_list('id', 'username'))
    out = []
    for r in rooms:
        code = r['code']
        item = _serialize_room_summary(r, host_map)
        item['chat_count'] = len(store.get_recent_chat(code))
        item['members'] = store.get_members(code)
        out.append(item)
    return Response({'results': out, 'count': len(out)})


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def admin_close_room(request, room_code: str):
    code = room_code.upper()
    meta = store.get_room_meta(code)
    if not meta:
        return Response({'detail': 'Phòng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)
    reason = str(request.data.get('reason') or 'Phòng đã bị đóng bởi quản trị viên.')[:300]
    _cancel_consumer_room_timers(code)
    broadcast_to_room(code, {
        'type': 'ADMIN_FORCE_CLOSE_ROOM',
        'reason': reason,
    })
    store.delete_room(code)
    return Response({'detail': 'Đã đóng phòng.', 'room_code': code})


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def admin_announce_room(request, room_code: str):
    code = room_code.upper()
    if not store.get_room_meta(code):
        return Response({'detail': 'Phòng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)
    message = str(request.data.get('message') or '').strip()[:500]
    if not message:
        return Response({'detail': 'Nội dung thông báo không được trống.'}, status=status.HTTP_400_BAD_REQUEST)
    broadcast_to_room(code, {
        'type': 'ADMIN_SYSTEM_NOTICE',
        'message': message,
        'timestamp': now_ms(),
    })
    return Response({'detail': 'Đã gửi thông báo.', 'room_code': code, 'message': message})


@api_view(['DELETE'])
@permission_classes([IsAdminOrSuperAdmin])
def admin_delete_message(request, room_code: str, msg_id: str):
    code = room_code.upper()
    if not store.get_room_meta(code):
        return Response({'detail': 'Phòng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)
    removed = store.delete_message(code, msg_id)
    broadcast_to_room(code, {'type': 'ADMIN_DELETE_MESSAGE', 'message_id': msg_id})
    return Response({'deleted': removed, 'message_id': msg_id})


@api_view(['GET', 'POST'])
@permission_classes([IsAdminOrSuperAdmin])
def admin_moderations(request):
    if request.method == 'GET':
        qs = WatchUserModeration.objects.all()
        user_id = request.query_params.get('user_id')
        if user_id and str(user_id).isdigit():
            qs = qs.filter(user_id=int(user_id))
        action_type = request.query_params.get('action_type')
        if action_type:
            qs = qs.filter(action_type=action_type)
        active_only = request.query_params.get('active_only')
        if str(active_only).lower() in ('1', 'true', 'yes'):
            qs = qs.filter(is_active=True)
        ser = WatchUserModerationSerializer(qs[:200], many=True)
        return Response({'results': ser.data, 'count': len(ser.data)})

    ser = WatchUserModerationSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    vd = ser.validated_data
    mod = apply_moderation(
        user_id=vd['user_id'],
        action_type=vd['action_type'],
        reason=vd.get('reason', ''),
        expires_at=vd.get('expires_at'),
        admin_id=request.user.id,
    )
    return Response(WatchUserModerationSerializer(mod).data, status=status.HTTP_201_CREATED)


@api_view(['DELETE'])
@permission_classes([IsAdminOrSuperAdmin])
def admin_revoke_moderation(request, mod_id: int):
    mod = get_object_or_404(WatchUserModeration, pk=mod_id)
    revoke_moderation(mod)
    return Response(status=status.HTTP_204_NO_CONTENT)
