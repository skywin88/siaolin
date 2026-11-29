import logging
import re
import secrets
import string
import uuid
from datetime import timedelta
from urllib.parse import urlparse

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core.authentication import clear_user_online_status
from core.cache_keys import (
    clear_user_revocation_keys,
    invalidate_user_sec_cache,
    set_user_revocation_keys,
    sync_user_sec_cache,
)
from core.models import (
    AdminNotification,
    Bookmark,
    Movie,
    Review,
    TokenDepositOrder,
    UserDeviceSession,
    UserMovieWatchStat,
    UserProfile,
    UserWatchStat,
    WalletTransaction,
    WatchHistory,
)
from core.permissions import (
    ALL_ADMIN_ROLES,
    SUPERADMIN_ONLY_ROLES,
    IsAdminOrSuperAdmin,
    IsSuperAdmin,
    resolve_user_role,
)
from core.services.account_code import normalize_account_code
from core.services.security import get_security_cache
from core.services.watch_time_service import (
    format_watch_duration,
    get_user_live_movie_deltas,
    get_users_presence_and_watch_stats,
)
from core.write_serializers import AdminUserRoleTierSerializer

from ._shared import (
    _facade_attr,
    _get_authenticated_admin,
    _get_superadmin_or_admin_user,
    _log_admin_action,
    _parse_uuid_safe,
)

logger = logging.getLogger(__name__)

_USERNAME_RE = re.compile(r'^[a-zA-Z0-9_.-]{3,30}$')
_NOTIF_SPECIAL_CHARS = '!@#$%^&*_-+='
_ALLOWED_NOTIF_TYPES = frozenset({'info', 'warning', 'urgent'})
_ALLOWED_NOTIF_GROUPS = frozenset({'individual', 'all', 'vip', 'staff'})


def _generate_strong_password(length: int = 12) -> str:
    """Sinh mật khẩu ngẫu nhiên an toàn bằng CSPRNG gồm chữ hoa, chữ thường, số và ký tự đặc biệt."""
    target_len = max(12, int(length or 12))
    chars = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice(_NOTIF_SPECIAL_CHARS),
    ]
    pool = string.ascii_uppercase + string.ascii_lowercase + string.digits + _NOTIF_SPECIAL_CHARS
    chars.extend(secrets.choice(pool) for _ in range(target_len - len(chars)))
    for i in range(len(chars) - 1, 0, -1):
        j = secrets.randbelow(i + 1)
        chars[i], chars[j] = chars[j], chars[i]
    return ''.join(chars)


def _validate_safe_action_url(raw_url: str) -> tuple[bool, str]:
    """Chỉ cho phép đường dẫn nội bộ an toàn (/...) hoặc http/https; chặn javascript:/data:."""
    cleaned = strip_tags(str(raw_url or '')).strip()
    if not cleaned:
        return True, ''
    if len(cleaned) > 500 or any(ord(ch) < 32 for ch in cleaned):
        return False, ''
    if cleaned.startswith('/') and not cleaned.startswith('//'):
        return True, cleaned
    try:
        parsed = urlparse(cleaned)
    except Exception:
        return False, ''
    if parsed.scheme.lower() in ('http', 'https') and parsed.netloc:
        return True, cleaned
    return False, ''


def _send_force_disconnect_ws(user_id: int, reason: str = '') -> None:
    """Đẩy tín hiệu FORCE_DISCONNECT tới group Channels wt_user_{user_id} để ngắt kết nối WebSocket tức thì."""
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        channel_layer = get_channel_layer()
        if channel_layer is None:
            return
        async_to_sync(channel_layer.group_send)(
            f"wt_user_{int(user_id)}",
            {
                'type': 'wt_direct',
                'payload': {
                    'type': 'FORCE_DISCONNECT',
                    'reason': str(reason or 'Tài khoản của bạn đã bị khóa hoặc thu hồi phiên.'),
                },
            },
        )
    except Exception as exc:
        logger.warning("Failed sending FORCE_DISCONNECT WebSocket signal for user %s: %s", user_id, exc)


def _serialize_admin_notification(notif: AdminNotification) -> dict:
    return {
        '_id': str(notif._id),
        'id': str(notif._id),
        'title': notif.title,
        'content': notif.content,
        'type': notif.type,
        'target_group': notif.target_group,
        'action_url': notif.action_url or '',
        'recipient_id': notif.recipient_id,
        'recipient_username': notif.recipient.username if notif.recipient else None,
        'recipient_name': (notif.recipient.first_name or notif.recipient.username) if notif.recipient else None,
        'sender_id': notif.sender_id,
        'sender_username': notif.sender.username if notif.sender else None,
        'is_read': bool(notif.is_read),
        'read_at': notif.read_at.isoformat() if notif.read_at else None,
        'createdAt': notif.createdAt.isoformat(),
    }


# ==============================================================================
# 7. USERS, RBAC & TOKEN ORDERS / WALLET ADMIN MANAGEMENT
# ==============================================================================

@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getUsersList(request):
    """Module 6: Quản lý người dùng, phân quyền RBAC & Hạng thành viên VIP."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    q = (request.GET.get('q') or '').strip()
    role = request.GET.get('role')
    tier = request.GET.get('tier')
    banned = request.GET.get('banned')

    qs = User.objects.all().select_related('profile', 'watch_stat').annotate(
        comments_cnt=Count('review', distinct=True),
        history_cnt=Count('watchhistory', distinct=True),
        bookmarks_cnt=Count('bookmarks', distinct=True),
    )

    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(email__icontains=q) | Q(first_name__icontains=q))

    if role:
        qs = qs.filter(profile__role=role)

    if tier:
        qs = qs.filter(profile__tier=tier)

    if banned:
        qs = qs.filter(profile__is_banned=True)

    try:
        page = max(1, int(request.GET.get('page', 1)))
        page_size = min(100, max(1, int(request.GET.get('page_size', 25))))
    except ValueError:
        page, page_size = 1, 25

    total = qs.count()
    start = (page - 1) * page_size
    users_slice = list(qs.order_by('-date_joined')[start:start + page_size])

    db_totals: dict[int, int] = {}
    for u in users_slice:
        ws = getattr(u, 'watch_stat', None)
        db_totals[u.id] = int(ws.total_seconds or 0) if ws else 0
    live_stats = get_users_presence_and_watch_stats([u.id for u in users_slice], db_totals=db_totals)
    online_cache_map = (
        cache.get_many([f"user_online:{u.id}" for u in users_slice])
        if users_slice
        else {}
    )

    data = []
    for u in users_slice:
        prof = getattr(u, 'profile', None)
        r = prof.role if prof else ('superadmin' if u.is_superuser else ('editor' if u.is_staff else 'user'))
        t = prof.tier if prof else 'free'
        ls = live_stats.get(u.id, {})
        dev = ls.get('device') or {}
        is_banned_flag = bool(prof.is_banned) if prof else False
        is_online_flag = bool(
            u.is_active
            and not is_banned_flag
            and (ls.get('is_online', False) or online_cache_map.get(f"user_online:{u.id}"))
        )
        last_device_summary = dev.get('summary') or (prof.last_device_summary if prof else '') or ''
        last_login_ip = dev.get('ip_address') or (prof.last_login_ip if prof else '') or ''
        last_activity_at = dev.get('last_watched_at') or (
            prof.last_activity_at.isoformat() if (prof and prof.last_activity_at) else None
        )
        data.append({
            'id': u.id,
            'username': u.username,
            'email': u.email,
            'name': u.first_name or u.username,
            'role': r,
            'role_display': prof.get_role_display() if prof else r,
            'tier': t,
            'tier_display': prof.get_tier_display() if prof else t,
            'tokens': prof.tokens if prof else 0,
            'is_active': bool(u.is_active),
            'is_banned': is_banned_flag,
            'ban_reason': prof.ban_reason if prof else '',
            'token_version': int(getattr(prof, 'token_version', 1) or 1) if prof else 1,
            'password_changed_at': prof.password_changed_at.isoformat() if (prof and prof.password_changed_at) else None,
            'must_change_password': bool(prof.must_change_password) if prof else False,
            'vip_expires_at': prof.vip_expires_at.isoformat() if (prof and prof.vip_expires_at) else None,
            'account_code': prof.account_code if prof else '',
            'date_joined': u.date_joined.isoformat(),
            'last_login': u.last_login.isoformat() if u.last_login else None,
            'comments_count': getattr(u, 'comments_cnt', 0),
            'history_count': getattr(u, 'history_cnt', 0),
            'bookmarks_count': getattr(u, 'bookmarks_cnt', 0),
            'is_online': is_online_flag,
            'total_watch_seconds': int(ls.get('total_watch_seconds', db_totals.get(u.id, 0)) or 0),
            'total_watch_display': ls.get('total_watch_display') or format_watch_duration(db_totals.get(u.id, 0)),
            'last_device_summary': last_device_summary,
            'last_login_ip': last_login_ip,
            'last_activity_at': last_activity_at,
        })

    pages = (total + page_size - 1) // page_size if total > 0 else 1
    return Response({'results': data, 'page': page, 'pages': pages, 'total': total})


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getUserDetail(request, pk):
    """Lấy chi tiết người dùng cùng lịch sử xem phim, thiết bị đăng nhập và thời lượng thực xem."""
    admin = _get_superadmin_or_admin_user(request)
    if not admin:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        u = User.objects.get(id=int(pk))
    except (User.DoesNotExist, ValueError, TypeError):
        return Response({'detail': 'Người dùng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    prof, _ = UserProfile.objects.get_or_create(user=u)
    histories = WatchHistory.objects.filter(user=u).select_related('movie')[:10]
    bookmarks = Bookmark.objects.filter(user=u).select_related('movie')[:10]
    comments = Review.objects.filter(user=u).select_related('movie')[:10]
    watch_stat = UserWatchStat.objects.select_related('last_watched_movie').filter(user=u).first()
    db_total = int(watch_stat.total_seconds or 0) if watch_stat else 0

    live_info = get_users_presence_and_watch_stats([u.id], db_totals={u.id: db_total}).get(u.id, {})
    dev = live_info.get('device') or {}
    live_movie_deltas = get_user_live_movie_deltas(u.id)

    device_sessions = UserDeviceSession.objects.filter(user=u).order_by('-last_activity_at')[:20]
    db_movie_stats = list(
        UserMovieWatchStat.objects.filter(user=u)
        .select_related('movie')
        .order_by('-actual_watch_seconds', '-last_watched_at')[:30]
    )

    stats_by_mid: dict[str, dict] = {}
    for ms in db_movie_stats:
        mid_str = str(ms.movie_id)
        pending_secs = int(live_movie_deltas.get(mid_str, 0) or 0)
        secs = int(ms.actual_watch_seconds or 0) + pending_secs
        stats_by_mid[mid_str] = {
            'movie_id': mid_str,
            'movie_name': ms.movie.name,
            'movie_slug': ms.movie.slug,
            'actual_watch_seconds': secs,
            'watch_display': format_watch_duration(secs),
            'last_watched_at': (
                dev.get('last_watched_at')
                if pending_secs > 0 and dev.get('last_movie_id') == mid_str and dev.get('last_watched_at')
                else ms.last_watched_at.isoformat()
            ),
        }

    missing_mids = [mid for mid in live_movie_deltas.keys() if mid not in stats_by_mid]
    if missing_mids:
        missing_uuids = []
        for raw_mid in missing_mids:
            try:
                missing_uuids.append(uuid.UUID(str(raw_mid)))
            except (ValueError, TypeError, AttributeError):
                continue
        if missing_uuids:
            now_iso = timezone.now().isoformat()
            for m in Movie.objects.filter(_id__in=missing_uuids).only('_id', 'name', 'slug'):
                mid_str = str(m._id)
                secs = int(live_movie_deltas.get(mid_str, 0) or 0)
                if secs <= 0:
                    continue
                stats_by_mid[mid_str] = {
                    'movie_id': mid_str,
                    'movie_name': m.name,
                    'movie_slug': m.slug,
                    'actual_watch_seconds': secs,
                    'watch_display': format_watch_duration(secs),
                    'last_watched_at': dev.get('last_watched_at') or now_iso,
                }

    merged_movie_stats = sorted(
        stats_by_mid.values(),
        key=lambda item: item['actual_watch_seconds'],
        reverse=True,
    )[:30]

    is_online_detail = bool(
        u.is_active
        and not prof.is_banned
        and (live_info.get('is_online', False) or cache.get(f"user_online:{u.id}"))
    )

    return Response({
        'id': u.id,
        'username': u.username,
        'email': u.email,
        'name': u.first_name or u.username,
        'account_code': prof.account_code or '',
        'role': prof.role,
        'tier': prof.tier,
        'tokens': prof.tokens,
        'is_active': bool(u.is_active),
        'is_banned': prof.is_banned,
        'ban_reason': prof.ban_reason,
        'token_version': int(getattr(prof, 'token_version', 1) or 1),
        'password_changed_at': prof.password_changed_at.isoformat() if prof.password_changed_at else None,
        'must_change_password': bool(prof.must_change_password),
        'vip_expires_at': prof.vip_expires_at.isoformat() if prof.vip_expires_at else None,
        'date_joined': u.date_joined.isoformat(),
        'last_login': u.last_login.isoformat() if u.last_login else None,
        'is_online': is_online_detail,
        'total_watch_seconds': int(live_info.get('total_watch_seconds', db_total) or 0),
        'total_watch_display': live_info.get('total_watch_display') or format_watch_duration(db_total),
        'completed_movies_count': watch_stat.completed_movies_count if watch_stat else 0,
        'last_watched_movie': (
            {
                'movie_id': str(watch_stat.last_watched_movie._id),
                'movie_name': watch_stat.last_watched_movie.name,
            }
            if (watch_stat and watch_stat.last_watched_movie)
            else None
        ),
        'last_watched_at': (
            watch_stat.last_watched_at.isoformat()
            if (watch_stat and watch_stat.last_watched_at)
            else None
        ),
        'last_device_summary': dev.get('summary') or prof.last_device_summary or '',
        'last_login_ip': dev.get('ip_address') or prof.last_login_ip or '',
        'last_activity_at': dev.get('last_watched_at') or (
            prof.last_activity_at.isoformat() if prof.last_activity_at else None
        ),
        'device_sessions': [{
            '_id': str(ds._id),
            'session_fingerprint': ds.session_fingerprint,
            'ip_address': ds.ip_address,
            'country': ds.country,
            'browser': ds.browser,
            'browser_version': ds.browser_version,
            'os': ds.os,
            'os_version': ds.os_version,
            'device_type': ds.device_type,
            'device_model': ds.device_model,
            'first_seen_at': ds.first_seen_at.isoformat(),
            'last_activity_at': ds.last_activity_at.isoformat(),
        } for ds in device_sessions],
        'movie_watch_stats': merged_movie_stats,
        'history': [{
            'movie_id': str(h.movie._id),
            'movie_name': h.movie.name,
            'episode_number': h.episode_number,
            'current_time': h.current_time,
            'duration': h.duration,
            'updatedAt': h.updatedAt.isoformat(),
        } for h in histories],
        'bookmarks': [{
            'movie_id': str(b.movie._id),
            'movie_name': b.movie.name,
            'createdAt': b.createdAt.isoformat(),
        } for b in bookmarks],
        'comments': [{
            '_id': str(c._id),
            'movie_name': c.movie.name if c.movie else 'Phim',
            'comment': c.comment,
            'rating': c.rating,
            'is_hidden': c.is_hidden,
            'createdAt': c.createdAt.isoformat(),
        } for c in comments],
    })


@api_view(['PUT'])
@permission_classes([IsAdminOrSuperAdmin])
def updateUserRoleTier(request, pk):
    """
    Cập nhật quyền hạn (RBAC), hạng VIP, mã định danh hoặc Cấm/Mở khóa tài khoản:
    - Validate qua AdminUserRoleTierSerializer.
    - KHÔNG bao giờ gán is_staff=True cho moderator/editor (chỉ superadmin/admin mới có is_staff=True).
    - Khi mở khóa (is_banned=False hoặc is_active=True) gọi clear_user_revocation_keys(u.id).
    """
    admin = _get_superadmin_or_admin_user(request)
    if not admin:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        u = User.objects.get(id=int(pk))
    except (User.DoesNotExist, ValueError, TypeError):
        return Response({'detail': 'Người dùng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    admin_role = resolve_user_role(admin)
    target_role = resolve_user_role(u)

    # Chặn non-superadmin sửa đổi hoặc khóa tài khoản quản trị (superadmin/admin/editor/moderator)
    if admin_role != 'superadmin' and (u.is_superuser or u.is_staff or target_role in ALL_ADMIN_ROLES):
        return Response(
            {'detail': 'Chỉ Super Admin mới có quyền chỉnh sửa hoặc khóa tài khoản Quản trị viên / Nhân sự.'},
            status=status.HTTP_403_FORBIDDEN
        )

    data = request.data if isinstance(request.data, dict) else {}
    ser = AdminUserRoleTierSerializer(data=data)
    if not ser.is_valid():
        return Response({'detail': 'Dữ liệu cập nhật người dùng không hợp lệ.', 'errors': ser.errors}, status=status.HTTP_400_BAD_REQUEST)
    v = ser.validated_data

    prof, _ = UserProfile.objects.get_or_create(user=u)

    if 'name' in data:
        u.first_name = strip_tags(str(data['name'] or '')).strip()[:150]
    if 'username' in data and data['username'] is not None:
        new_username = strip_tags(str(data['username'] or '')).strip()
        if new_username != u.username:
            if not _USERNAME_RE.match(new_username):
                return Response(
                    {'detail': 'Tên đăng nhập phải dài 3-30 ký tự, chỉ gồm chữ cái, số, dấu chấm (.), gạch dưới (_) hoặc gạch nối (-).'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if User.objects.exclude(id=u.id).filter(username__iexact=new_username).exists():
                return Response(
                    {'detail': f"Tên đăng nhập '{new_username}' đã được tài khoản khác sử dụng."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            u.username = new_username
    if 'email' in data:
        if admin_role != 'superadmin':
            return Response(
                {'detail': 'Chỉ Super Admin mới có quyền thay đổi email của người dùng.'},
                status=status.HTTP_403_FORBIDDEN
            )
        u.email = strip_tags(str(data['email'] or '')).strip()[:254]

    # Sửa mã định danh account_code
    if 'account_code' in data:
        raw_code = str(data.get('account_code') or '').strip()
        if raw_code and raw_code != (prof.account_code or ''):
            clean_code = normalize_account_code(raw_code)
            if not clean_code:
                return Response({'detail': 'Mã định danh không đúng định dạng (VD: abcd#1234, 2-12 ký tự chữ thường + # + 4 số).'}, status=status.HTTP_400_BAD_REQUEST)
            if UserProfile.objects.exclude(user=u).filter(account_code=clean_code).exists():
                return Response({'detail': f'Mã định danh {clean_code} đã được tài khoản khác sử dụng!'}, status=status.HTTP_400_BAD_REQUEST)
            prof.account_code = clean_code
        elif not raw_code and not prof.account_code:
            from core.services.account_code import generate_account_code
            prof.account_code = generate_account_code(u.username or '')

    # Chỉ superadmin mới đổi được role, tier, vip_days, vip_expires_at và tokens
    if admin_role == 'superadmin':
        if 'role' in v:
            new_role = v['role']
            prof.role = new_role
            # Strictly restrict Django admin is_staff to superadmin/admin (NEVER moderator!)
            u.is_staff = (new_role in ('superadmin', 'admin'))
            u.is_superuser = (new_role == 'superadmin')
        if 'tier' in v:
            prof.tier = v['tier']
        if 'vip_days' in v and v['vip_days'] > 0:
            base_dt = prof.vip_expires_at if (prof.vip_expires_at and prof.vip_expires_at > timezone.now()) else timezone.now()
            prof.vip_expires_at = base_dt + timedelta(days=v['vip_days'])
            if prof.tier == 'free':
                prof.tier = 'vip'
        if 'vip_expires_at' in v:
            prof.vip_expires_at = v['vip_expires_at']
        if 'tokens' in data:
            try:
                prof.tokens = max(0, int(data['tokens']))
            except (ValueError, TypeError):
                return Response({'detail': 'Số lượng Token không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    # Ban / Unban handling
    was_banned = bool(prof.is_banned)
    unban_triggered = False
    ban_triggered = False

    if 'is_banned' in v:
        if v['is_banned']:
            ban_triggered = True
        else:
            unban_triggered = True
    if 'is_active' in v:
        if v['is_active']:
            if not ban_triggered:
                unban_triggered = True
        else:
            ban_triggered = True
            unban_triggered = False

    if ban_triggered:
        prof.is_banned = True
        prof.ban_reason = strip_tags(str(data.get('ban_reason') or 'Vi phạm quy định cộng đồng')).strip()[:255]
        u.is_active = False
        prof.token_version = int(prof.token_version or 1) + 1
        prof.session_revoked_at = timezone.now()
        _facade_attr('set_user_revocation_keys', set_user_revocation_keys)(u.id)
    elif unban_triggered:
        prof.is_banned = False
        if 'ban_reason' in data:
            prof.ban_reason = strip_tags(str(data.get('ban_reason') or '')).strip()[:255]
        else:
            prof.ban_reason = ''
        u.is_active = True
        _facade_attr('clear_user_revocation_keys', clear_user_revocation_keys)(u.id)
        sec_cache = _facade_attr('get_security_cache', get_security_cache)()
        sec_cache.delete(f"blacklisted_user_{u.id}")
        if cache is not sec_cache:
            cache.delete(f"blacklisted_user_{u.id}")

    u.save()
    prof.save()
    sync_user_sec_cache(u, prof)

    if ban_triggered:
        clear_user_online_status(u.id)
        if not was_banned:
            _send_force_disconnect_ws(u.id, prof.ban_reason)

    _log_admin_action(
        request, admin, 'update_user_role_tier', 'User', str(u.id),
        f"Cập nhật user '{u.username}': Role={prof.role}, Tier={prof.tier}, Code={prof.account_code}, Tokens={prof.tokens}, Banned={prof.is_banned}"
    )
    return Response({'detail': 'Cập nhật tài khoản người dùng thành công!'})


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def adminResetPassword(request, pk):
    """Super Admin đặt lại mật khẩu người dùng (Argon2id), tăng token_version và hủy toàn bộ JWT cũ tức thì."""
    admin = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not admin:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        u = User.objects.get(id=int(pk))
    except (User.DoesNotExist, ValueError, TypeError):
        return Response({'detail': 'Người dùng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    data = request.data if isinstance(request.data, dict) else {}
    auto_generate = bool(data.get('auto_generate', False))
    if auto_generate:
        new_pwd = _generate_strong_password(12)
    else:
        raw_pwd = str(data.get('new_password') or data.get('password') or '').strip()
        if len(raw_pwd) < 6:
            return Response(
                {'detail': 'Mật khẩu mới phải có tối thiểu 6 ký tự (hoặc chọn auto_generate=true).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(raw_pwd) > 128:
            return Response(
                {'detail': 'Mật khẩu mới không được vượt quá 128 ký tự.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        new_pwd = raw_pwd

    now = timezone.now()
    with transaction.atomic():
        u.set_password(new_pwd)
        u.save(update_fields=['password'])

        prof, _ = UserProfile.objects.select_for_update().get_or_create(user=u)
        prof.token_version = int(prof.token_version or 1) + 1
        prof.password_changed_at = now
        prof.session_revoked_at = now
        update_fields = ['token_version', 'password_changed_at', 'session_revoked_at']
        if 'must_change_password' in data:
            prof.must_change_password = bool(data.get('must_change_password'))
            update_fields.append('must_change_password')
        prof.save(update_fields=update_fields)

    _facade_attr('set_user_revocation_keys', set_user_revocation_keys)(u.id)
    sync_user_sec_cache(u, prof)
    clear_user_online_status(u.id)
    _send_force_disconnect_ws(u.id, 'Mật khẩu tài khoản đã được Quản trị viên đặt lại.')

    _log_admin_action(
        request, admin, 'admin_reset_password', 'User', str(u.id),
        f"Đặt lại mật khẩu cho '{u.username}' (token_version={prof.token_version}, auto_generate={auto_generate})"
    )
    return Response({
        'status': 'ok',
        'new_password': new_pwd,
        'token_version': prof.token_version,
        'password_changed_at': prof.password_changed_at.isoformat(),
        'must_change_password': bool(prof.must_change_password),
        'detail': 'Đặt lại mật khẩu thành công!',
    })


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def revokeUserSessions(request, pk):
    """Thu hồi phiên đăng nhập tức thì (Kick out tất cả thiết bị)."""
    admin = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not admin:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        u = User.objects.get(id=int(pk))
    except (User.DoesNotExist, ValueError, TypeError):
        return Response({'detail': 'Người dùng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    prof, _ = UserProfile.objects.get_or_create(user=u)
    prof.token_version = int(prof.token_version or 1) + 1
    prof.session_revoked_at = timezone.now()
    prof.save(update_fields=['token_version', 'session_revoked_at'])
    _facade_attr('set_user_revocation_keys', set_user_revocation_keys)(u.id)
    sync_user_sec_cache(u, prof)
    clear_user_online_status(u.id)
    _send_force_disconnect_ws(u.id, 'Phiên đăng nhập đã bị Quản trị viên thu hồi.')

    _log_admin_action(
        request, admin, 'revoke_user_sessions', 'User', str(u.id),
        f"Thu hồi toàn bộ phiên đăng nhập của '{u.username}'"
    )

    return Response({'detail': f"Đã thu hồi mọi phiên đăng nhập của '{u.username}' tức thì!"})


@api_view(['DELETE'])
@permission_classes([IsSuperAdmin])
def deleteUserAccount(request, pk):
    """Xóa vĩnh viễn tài khoản + Cascade dữ liệu + Chặn token ngay lập tức."""
    admin = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not admin:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        u = User.objects.get(id=int(pk))
    except (User.DoesNotExist, ValueError, TypeError):
        return Response({'detail': 'Người dùng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    if u.id == admin.id:
        return Response({'detail': 'Không thể xóa chính tài khoản bạn đang sử dụng!'}, status=status.HTTP_400_BAD_REQUEST)

    _facade_attr('set_user_revocation_keys', set_user_revocation_keys)(u.id)
    _facade_attr('get_security_cache', get_security_cache)().set(
        f"blacklisted_user_{u.id}", True, timeout=86400 * 60
    )
    invalidate_user_sec_cache(u.id)
    clear_user_online_status(u.id)
    _send_force_disconnect_ws(u.id, 'Tài khoản của bạn đã bị xóa.')
    u_name = u.username
    u.delete()

    _log_admin_action(
        request, admin, 'delete_user_account', 'User', str(pk),
        f"Xóa vĩnh viễn tài khoản '{u_name}' (ID: {pk})"
    )

    return Response({'detail': f"Đã xóa vĩnh viễn tài khoản '{u_name}' và thu hồi toàn bộ phiên truy cập!"})


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def adminSendNotification(request):
    """Admin gửi thông báo cá nhân hoặc thông báo nhóm (all / vip / staff)."""
    admin = _get_superadmin_or_admin_user(request)
    if not admin:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data if isinstance(request.data, dict) else {}
    title = strip_tags(str(data.get('title') or '')).strip()[:200]
    content = strip_tags(str(data.get('content') or '')).strip()[:4000]
    if not title or not content:
        return Response(
            {'detail': 'Vui lòng nhập đầy đủ tiêu đề và nội dung thông báo.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    notif_type = str(data.get('type') or 'info').strip().lower()
    if notif_type not in _ALLOWED_NOTIF_TYPES:
        return Response(
            {'detail': 'Loại thông báo không hợp lệ (chỉ chấp nhận: info, warning, urgent).'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    target_group = str(data.get('target_group') or 'individual').strip().lower()
    if target_group not in _ALLOWED_NOTIF_GROUPS:
        return Response(
            {'detail': 'Nhóm nhận thông báo không hợp lệ (chỉ chấp nhận: individual, all, vip, staff).'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    ok_url, safe_action_url = _validate_safe_action_url(data.get('action_url', ''))
    if not ok_url:
        return Response(
            {'detail': 'Đường dẫn đính kèm (action_url) không hợp lệ hoặc không an toàn.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    recipient = None
    if target_group == 'individual':
        raw_rec_id = data.get('recipient_id') if data.get('recipient_id') is not None else data.get('user_id')
        try:
            rec_uid = int(raw_rec_id)
        except (TypeError, ValueError):
            return Response(
                {'detail': 'Vui lòng chọn người dùng nhận thông báo cá nhân hợp lệ.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        recipient = User.objects.filter(id=rec_uid).first()
        if recipient is None:
            return Response({'detail': 'Người dùng nhận thông báo không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    notif = AdminNotification.objects.create(
        recipient=recipient,
        sender=admin,
        title=title,
        content=content,
        type=notif_type,
        target_group=target_group,
        action_url=safe_action_url,
    )

    if recipient is not None:
        try:
            from watch_together.settings_cache import send_direct_to_user
            send_direct_to_user(recipient.id, '', {
                'type': 'NOTIFICATION',
                'notification': {
                    '_id': str(notif._id),
                    'title': notif.title,
                    'content': notif.content,
                    'type': notif.type,
                    'action_url': notif.action_url,
                    'createdAt': notif.createdAt.isoformat(),
                },
            })
        except Exception:
            pass

    _log_admin_action(
        request, admin, 'send_admin_notification', 'AdminNotification', str(notif._id),
        f"Gửi thông báo [{notif_type}] tới {recipient.username if recipient else target_group}: {title[:80]}"
    )

    return Response(
        {
            'status': 'ok',
            'detail': 'Đã gửi thông báo thành công!',
            '_id': str(notif._id),
            'notification': _serialize_admin_notification(notif),
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def adminGetNotifications(request):
    """Admin xem danh sách thông báo đã gửi (hỗ trợ lọc và phân trang)."""
    admin = _get_superadmin_or_admin_user(request)
    if not admin:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    qs = AdminNotification.objects.select_related('recipient', 'sender').order_by('-createdAt')

    target_group = (request.GET.get('target_group') or '').strip().lower()
    if target_group in _ALLOWED_NOTIF_GROUPS:
        qs = qs.filter(target_group=target_group)

    notif_type = (request.GET.get('type') or '').strip().lower()
    if notif_type in _ALLOWED_NOTIF_TYPES:
        qs = qs.filter(type=notif_type)

    raw_rec = request.GET.get('recipient_id') or request.GET.get('user_id')
    if raw_rec:
        try:
            qs = qs.filter(recipient_id=int(raw_rec))
        except (TypeError, ValueError):
            pass

    q = (request.GET.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(content__icontains=q))

    try:
        page = max(1, int(request.GET.get('page', 1)))
        page_size = min(100, max(1, int(request.GET.get('page_size', 25))))
    except (TypeError, ValueError):
        page, page_size = 1, 25

    total = qs.count()
    start = (page - 1) * page_size
    items = list(qs[start:start + page_size])
    pages = (total + page_size - 1) // page_size if total > 0 else 1

    return Response({
        'results': [_serialize_admin_notification(n) for n in items],
        'page': page,
        'pages': pages,
        'total': total,
    })


@api_view(['DELETE'])
@permission_classes([IsAdminOrSuperAdmin])
def adminDeleteNotification(request, pk):
    """Admin xóa một thông báo đã gửi theo UUID."""
    admin = _get_superadmin_or_admin_user(request)
    if not admin:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã thông báo không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    notif = AdminNotification.objects.filter(_id=uid).first()
    if notif is None:
        return Response({'detail': 'Thông báo không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    title_snapshot = notif.title[:80]
    notif.delete()
    _log_admin_action(
        request, admin, 'delete_admin_notification', 'AdminNotification', str(uid),
        f"Xóa thông báo '{title_snapshot}'"
    )
    return Response({'status': 'ok', 'detail': 'Đã xóa thông báo thành công!'})


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getAdminTokenOrders(request):
    """Lấy danh sách các yêu cầu nạp token của thành viên."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    status_filter = request.query_params.get('status')
    qs = TokenDepositOrder.objects.all().select_related('user').order_by('-createdAt')
    if status_filter:
        qs = qs.filter(status=status_filter)

    orders = []
    for o in qs[:50]:
        orders.append({
            '_id': str(o._id),
            'user_id': o.user.id,
            'username': o.user.username,
            'email': o.user.email,
            'code': o.code,
            'amount_vnd': o.amount_vnd,
            'tokens': o.tokens,
            'payment_method': o.payment_method,
            'crypto_network': o.crypto_network,
            'amount_crypto': str(o.amount_crypto) if o.amount_crypto is not None else None,
            'txid': o.txid,
            'status': o.status,
            'createdAt': o.createdAt.strftime('%d/%m/%Y %H:%M'),
        })
    return Response(orders)


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def approveTokenOrder(request, pk):
    """
    Duyệt đơn nạp token và cộng token vào tài khoản người dùng (chỉ Admin / Super Admin; đã thu hồi khỏi Editor).
    Kiểm tra trạng thái pending trước khi chạy Conditional Atomic UPDATE chống duyệt trùng lặp (Double-spending)
    trên cả SQLite và PostgreSQL.
    """
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên (Admin / Super Admin).'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã đơn nạp không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        order = TokenDepositOrder.objects.select_related('user').filter(_id=uid).first()
        if order is None:
            return Response({'detail': 'Đơn nạp không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)
        if order.status != 'pending':
            return Response(
                {'detail': 'Chỉ có thể duyệt đơn nạp đang ở trạng thái chờ xử lý (pending)!'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        rows = TokenDepositOrder.objects.filter(_id=uid, status='pending').update(
            status='completed',
            updatedAt=timezone.now(),
        )
        if rows != 1:
            return Response(
                {'detail': 'Đơn nạp đã được xử lý đồng thời trước đó, không thể duyệt lại!'},
                status=status.HTTP_409_CONFLICT,
            )

        UserProfile.objects.get_or_create(user=order.user)
        UserProfile.objects.filter(user=order.user).update(tokens=F('tokens') + order.tokens)
        target_profile = UserProfile.objects.get(user=order.user)

        WalletTransaction.objects.create(
            user=order.user,
            tx_type='deposit',
            amount=order.tokens,
            balance_after=target_profile.tokens,
            description=f"Duyệt đơn nạp {order.code} (+{order.tokens} Token)",
            reference_id=order.code,
        )

        _log_admin_action(
            request, user, 'approve_token_order', 'TokenDepositOrder', str(order._id),
            f'Duyệt nạp +{order.tokens} Token ({order.amount_vnd:,} đ) cho user {order.user.username}'
        )

    return Response({
        'detail': f'Đã duyệt đơn thành công! Đã cộng +{order.tokens} Token cho người dùng {order.user.username}.',
        'current_tokens': target_profile.tokens,
    })


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def rejectTokenOrder(request, pk):
    """Từ chối đơn nạp token an toàn bằng kiểm tra trạng thái + Conditional Atomic UPDATE chống ghi đè đơn đã hoàn tất."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên (Admin / Super Admin).'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã đơn nạp không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        order = TokenDepositOrder.objects.select_related('user').filter(_id=uid).first()
        if order is None:
            return Response({'detail': 'Đơn nạp không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)
        if order.status != 'pending':
            return Response(
                {'detail': 'Đơn nạp này đã được xử lý trước đó, không thể từ chối!'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        rows = TokenDepositOrder.objects.filter(_id=uid, status='pending').update(
            status='rejected',
            updatedAt=timezone.now(),
        )
        if rows != 1:
            return Response(
                {'detail': 'Đơn nạp này đã được xử lý đồng thời trước đó, không thể từ chối!'},
                status=status.HTTP_409_CONFLICT,
            )

        _log_admin_action(
            request, user, 'reject_token_order', 'TokenDepositOrder', str(order._id),
            f'Từ chối đơn nạp {order.code} của {order.user.username}'
        )

    return Response({'detail': 'Đã từ chối đơn nạp token.'})


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def adjustUserTokens(request, pk):
    """Super Admin cộng hoặc trừ trực tiếp Token cho một User bất kỳ (có Atomic Lock & Audit Trail)."""
    admin = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not admin:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        target_user = User.objects.get(id=int(pk))
    except (User.DoesNotExist, ValueError, TypeError):
        return Response({'detail': 'Người dùng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    try:
        amount = int(request.data.get('amount', 0))
    except (ValueError, TypeError):
        return Response({'detail': 'Số lượng Token không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    if amount < 0:
        return Response({'detail': 'Số lượng Token phải là số không âm.'}, status=status.HTTP_400_BAD_REQUEST)
    action = request.data.get('action', 'add')  # 'add', 'subtract', 'set'

    with transaction.atomic():
        profile, _ = UserProfile.objects.select_for_update().get_or_create(user=target_user)
        old_tokens = profile.tokens

        if action == 'add':
            profile.tokens += amount
        elif action == 'subtract':
            profile.tokens = max(0, profile.tokens - amount)
        elif action == 'set':
            profile.tokens = max(0, amount)

        profile.save()
        delta_tokens = profile.tokens - old_tokens
        WalletTransaction.objects.create(
            user=target_user,
            tx_type='admin_adjust',
            amount=delta_tokens,
            balance_after=profile.tokens,
            description=f"Admin ({admin.username}) điều chỉnh Token ({action}: {amount})",
            reference_id=f"admin:{admin.id}",
        )

        _log_admin_action(
            request, admin, 'adjust_user_tokens', 'UserProfile', str(target_user.id),
            f'Điều chỉnh Token cho {target_user.username}: {action} {amount} (Cũ: {old_tokens} -> Mới: {profile.tokens})'
        )

    return Response({
        'detail': f'Đã cập nhật số dư của {target_user.username} thành {profile.tokens} Token!',
        'tokens': profile.tokens,
    })
