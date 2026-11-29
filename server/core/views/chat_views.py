import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone as dt_tz
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection, transaction
from django.db.models import Q, Count, Subquery, OuterRef
from django.utils import timezone
from django.utils.html import escape, strip_tags
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, BasePermission, IsAuthenticated
from rest_framework.response import Response

from core.authentication import CookieJWTAuthentication
from core.models import ChatMessage, UserProfile, AdminAuditLog
from core.permissions import (
    IsAdminOrSuperAdmin,
    IsSuperAdmin,
    authenticate_request_user,
)
from core.services.account_code import normalize_account_code, ensure_valid_random_account_code
from core.services.security import (
    CHAT_ENC_PREFIX,
    CHAT_ENC_PREFIXES,
    is_chat_ciphertext,
    encrypt_chat_message,
    decrypt_chat_message,
    get_chat_security_config,
    save_chat_security_config,
)
from core.views.admin_suite_views import _log_admin_action


def _sanitize_chat_text(raw_content: str) -> str:
    """Khử sạch HTML tags và XSS payloads chống Stored XSS trong kênh chat."""
    if not raw_content:
        return ''
    cleaned = re.sub(r'</?[a-zA-Z][^>]*>?', '', str(raw_content))
    return escape(strip_tags(cleaned)).strip()


def _bind_explicit_bearer_jwt(request) -> bool:
    """
    When an explicit `Authorization: Bearer <jwt>` header is provided, validate it
    through CookieJWTAuthentication and bind (user, token) onto request before RBAC
    checks. Fails closed if the Bearer token is invalid, expired, or revoked.
    """
    auth_header = request.META.get('HTTP_AUTHORIZATION', '')
    if not (isinstance(auth_header, str) and auth_header.strip().lower().startswith('bearer ')):
        return True
    try:
        auth_result = CookieJWTAuthentication().authenticate(request)
    except Exception:
        return False
    if not auth_result or not auth_result[0]:
        return False
    request.user, request.auth = auth_result
    return True


class _ChatAdminOrSuperAdmin(IsAdminOrSuperAdmin):
    def has_permission(self, request, view):
        if not _bind_explicit_bearer_jwt(request):
            return False
        return super().has_permission(request, view)


class _ChatSuperAdmin(IsSuperAdmin):
    def has_permission(self, request, view):
        if not _bind_explicit_bearer_jwt(request):
            return False
        return super().has_permission(request, view)


class IsPublicReadOrAdminWrite(BasePermission):
    """GET is public; POST/PUT/PATCH/DELETE requires Admin or SuperAdmin."""

    message = 'Yêu cầu quyền Quản trị viên (Admin / Super Admin).'

    def has_permission(self, request, view):
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            return True
        return _ChatAdminOrSuperAdmin().has_permission(request, view)


def _mask_username_if_incognito(raw_name: str, account_code: str, incognito: bool = False) -> str:
    if not raw_name:
        return f"Ẩn danh ({account_code})" if account_code else "Ẩn danh"
    if incognito:
        base = raw_name.split('@')[0] if '@' in raw_name else raw_name
        masked = (base[:2] + '***') if len(base) > 2 else '***'
        return f"Ẩn danh ({account_code})" if account_code else masked
    return raw_name


def _serialize_user_public(u: User, incognito: bool = False):
    if not u:
        return {'id': 0, 'name': 'Khách', 'role': 'user', 'tier': 'free', 'avatar_url': '', 'account_code': ''}
    prof = getattr(u, 'profile', None)
    acc_code = ensure_valid_random_account_code(prof) if prof else ''
    role = prof.role if prof else ('superadmin' if u.is_staff else 'user')
    is_staff_role = u.is_staff or role in ('superadmin', 'editor', 'moderator')

    if incognito:
        display_name = 'BQT Bảo Mật' if is_staff_role else _mask_username_if_incognito(u.username, acc_code, True)
        safe_username = 'bqt_baomat' if is_staff_role else (acc_code or _mask_username_if_incognito(u.username, acc_code, True))
        avatar_url = ''
    else:
        display_name = u.first_name or u.username
        safe_username = u.username
        avatar_url = prof.avatar_url if prof and prof.avatar_url else ''

    return {
        'id': u.id,
        'name': display_name,
        'username': safe_username,
        'role': role,
        'tier': prof.tier if prof else 'free',
        'avatar_url': avatar_url,
        'account_code': acc_code,
    }


def _get_message_context_id(m: ChatMessage) -> str:
    if m.channel == 'support':
        return f"support:{m.thread_user_id or m.sender_id}"
    if m.channel == 'p2p':
        uids = sorted([m.sender_id or 0, m.recipient_id or 0])
        return f"p2p:{uids[0]}:{uids[1]}"
    return m.channel or 'community'


def _serialize_message(m: ChatMessage, sec_cfg: dict = None):
    if sec_cfg is None:
        sec_cfg = get_chat_security_config()
    incognito = bool(sec_cfg.get('incognito_mode', True)) and m.channel in ('support', 'p2p')
    ctx_id = _get_message_context_id(m)

    raw_meta = m.metadata_json or ''
    if is_chat_ciphertext(raw_meta):
        raw_meta = decrypt_chat_message(raw_meta, context_id=ctx_id)

    metadata = {}
    if raw_meta:
        try:
            metadata = json.loads(raw_meta)
        except Exception:
            metadata = {}

    is_encrypted_at_rest = is_chat_ciphertext(str(m.content or ''))
    decrypted_content = decrypt_chat_message(m.content, context_id=ctx_id) if is_encrypted_at_rest else m.content
    has_client_e2ee = bool(
        metadata.get('e2ee_locked')
        or metadata.get('e2ee_client')
        or str(decrypted_content or '').startswith('E2EE_LOCK::')
    )

    ttl_seconds = int(sec_cfg.get('ephemeral_ttl', 0) or 0)
    expires_at_ms = None
    if ttl_seconds > 0 and m.channel in ('support', 'p2p') and m.createdAt:
        expires_at_ms = int((m.createdAt.timestamp() + ttl_seconds) * 1000)

    return {
        '_id': str(m._id),
        'channel': m.channel,
        'sender': _serialize_user_public(m.sender, incognito=incognito),
        'recipient': _serialize_user_public(m.recipient, incognito=incognito) if m.recipient else None,
        'thread_user_id': m.thread_user_id,
        'is_staff_reply': m.is_staff_reply,
        'content': decrypted_content,
        'is_encrypted': is_encrypted_at_rest or has_client_e2ee,
        'ephemeral_ttl': ttl_seconds if m.channel in ('support', 'p2p') else 0,
        'expires_at_ms': expires_at_ms,
        'metadata': metadata,
        'is_read': m.is_read,
        'createdAt': m.createdAt.isoformat(),
        'timestamp': int(m.createdAt.timestamp() * 1000),
    }


def _forensic_shred_queryset(qs, thread_user_ids=None, message_ids=None, purge_all: bool = False, clear_audit_logs: bool = True) -> int:
    """
    Cơ chế Tiêu Hủy Vĩnh Viễn Không Để Lại Dấu Vết (Zero-Trace Forensic Shredder):
      1. Bật PRAGMA secure_delete = ON (trên SQLite) để điền 0 vào trang B-tree khi xóa.
      2. Ghi đè (Overwrite) cột content và metadata_json bằng nhiễu ngẫu nhiên 256-bit rồi chuỗi 0
         ngay trên đĩa trước khi xóa bản ghi.
      3. Xóa cứng (Hard Delete) hoàn toàn khỏi bảng ChatMessage.
      4. Xóa sạch mọi bản ghi AdminAuditLog có liên quan đến tin nhắn hoặc cuộc trò chuyện.
      5. Xóa sạch các khóa Cache Redis/RAM liên quan.
    """
    target_ids = list(qs.values_list('_id', flat=True))
    if not target_ids and not thread_user_ids and not message_ids and not purge_all:
        return 0

    count = len(target_ids)
    try:
        if 'sqlite' in connection.vendor:
            with connection.cursor() as cursor:
                cursor.execute("PRAGMA secure_delete = ON;")
    except Exception:
        pass

    if count > 0:
        noise_payload = f"SHREDDED_{secrets.token_hex(48)}"
        ChatMessage.objects.filter(_id__in=target_ids).update(
            content=noise_payload,
            metadata_json='',
            is_read=True,
            is_deleted=True,
        )
        ChatMessage.objects.filter(_id__in=target_ids).update(
            content='0' * 64,
            metadata_json='',
        )
        ChatMessage.objects.filter(_id__in=target_ids).delete()

    # Dọn sạch mọi dấu vết trong AdminAuditLog chỉ thuộc về các tin nhắn / hội thoại bị tiêu hủy
    chat_actions = [
        'reply_support_chat',
        'delete_chat_message',
        'shred_support_thread',
        'purge_all_support_chats',
    ]
    audit_q = Q()
    has_audit_filter = False

    if purge_all:
        audit_q |= Q(action__in=chat_actions) | Q(target_model='ChatMessage')
        has_audit_filter = True

    all_msg_ids = [str(x) for x in (message_ids or [])] + [str(x) for x in target_ids]
    if all_msg_ids:
        audit_q |= Q(target_model='ChatMessage', target_id__in=all_msg_ids)
        has_audit_filter = True

    if thread_user_ids:
        str_uids = [str(u) for u in thread_user_ids if u is not None]
        if str_uids:
            audit_q |= Q(action__in=chat_actions, target_id__in=str_uids)
            for uid_str in str_uids:
                audit_q |= Q(action__in=chat_actions, details__icontains=f"thread_{uid_str}")
            has_audit_filter = True

    if clear_audit_logs and has_audit_filter:
        try:
            AdminAuditLog.objects.filter(audit_q).delete()
        except Exception:
            pass

    # Xóa cache liên quan
    if thread_user_ids:
        cache_keys = []
        for uid in thread_user_ids:
            cache_keys.append(f"chat_support_cd_{uid}")
            cache_keys.append(f"chat_comm_cd_{uid}")
            cache_keys.append(f"chat_cooldown_comm_{uid}")
        if cache_keys:
            cache.delete_many(cache_keys)

    return count


def _auto_shred_expired_messages(sec_cfg: dict = None):
    """Tự động tiêu hủy không dấu vết các tin nhắn đã vượt quá thời gian sống Ephemeral TTL."""
    if sec_cfg is None:
        sec_cfg = get_chat_security_config()
    ttl_seconds = int(sec_cfg.get('ephemeral_ttl', 0) or 0)
    if ttl_seconds <= 0:
        return 0
    cutoff = timezone.now() - timedelta(seconds=ttl_seconds)
    expired_qs = ChatMessage.objects.filter(
        channel__in=['support', 'p2p'],
        createdAt__lt=cutoff,
    )
    if expired_qs.exists():
        thread_uids = list(expired_qs.values_list('thread_user_id', flat=True).distinct())
        return _forensic_shred_queryset(expired_qs, thread_user_ids=[u for u in thread_uids if u])
    return 0


# ==============================================================================
# 0. CẤU HÌNH BẢO MẬT CHAT & TIÊU HỦY DỮ LIỆU (ADMIN & CLIENT)
# ==============================================================================

@api_view(['GET', 'POST'])
@permission_classes([IsPublicReadOrAdminWrite])
def chatSecurityConfigView(request):
    """
    GET: Lấy trạng thái cấu hình bảo mật Chat (E2EE, Ephemeral TTL, Incognito, Zero-Audit).
    POST: Admin/SuperAdmin cập nhật cấu hình bảo mật Chat.
    """
    if request.method == 'GET':
        cfg = get_chat_security_config()
        return Response(cfg)

    updated = save_chat_security_config(request.data or {})
    # Nếu bật chế độ mã hóa E2EE, tự động mã hóa toàn bộ tin nhắn support/p2p cũ còn ở dạng văn bản thuần
    if updated.get('e2ee_enabled', True):
        unencrypted_qs = ChatMessage.objects.filter(channel__in=['support', 'p2p']).exclude(
            Q(content__startswith=CHAT_ENC_PREFIX) | Q(content__startswith='ENCv1$')
        )
        updated_msgs = []
        for msg in unencrypted_qs[:500]:
            ctx_id = _get_message_context_id(msg)
            msg.content = encrypt_chat_message(msg.content, context_id=ctx_id)
            if msg.metadata_json and not is_chat_ciphertext(msg.metadata_json):
                msg.metadata_json = encrypt_chat_message(msg.metadata_json, context_id=ctx_id)
            updated_msgs.append(msg)
        if updated_msgs:
            with transaction.atomic():
                ChatMessage.objects.bulk_update(updated_msgs, ['content', 'metadata_json'])

    # Nếu cài đặt TTL > 0, lập tức quét và tiêu hủy các tin nhắn đã quá hạn (Admin POST action)
    shredded = _auto_shred_expired_messages(updated)
    return Response({
        'detail': 'Đã cập nhật chính sách Bảo Mật Tuyệt Đối & Zero-Trace cho hệ thống Chat!',
        'config': updated,
        'expired_shredded': shredded,
    })


# ==============================================================================
# 1. KÊNH CỘNG ĐỒNG (COMMUNITY CHAT)
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def getCommunityMessages(request):
    """
    Lấy danh sách tin nhắn cộng đồng gần nhất (cho phép khách xem đọc).
    Hỗ trợ tham số ?since=<iso/ms> để adaptive micro-polling lấy tin mới tức thì mà không load lại toàn bộ.
    """
    sec_cfg = get_chat_security_config()
    since_ts = request.GET.get('since')
    qs = ChatMessage.objects.filter(channel='community', is_deleted=False).select_related('sender__profile')

    if since_ts:
        try:
            ts_float = float(since_ts)
            if ts_float > 1e11:  # milliseconds
                ts_float /= 1000.0
            dt = datetime.fromtimestamp(ts_float, tz=dt_tz.utc)
            qs = qs.filter(createdAt__gt=dt).order_by('createdAt')[:100]
        except Exception:
            qs = qs.order_by('-createdAt')[:50]
            qs = list(reversed(qs))
    else:
        qs = qs.order_by('-createdAt')[:50]
        qs = list(reversed(qs))

    data = [_serialize_message(m, sec_cfg=sec_cfg) for m in qs]
    return Response({'results': data, 'server_time': int(time.time() * 1000)})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def postCommunityMessage(request):
    """
    Đăng tin nhắn vào phòng chat Cộng Đồng.
    - Áp dụng Cooldown 10s cho thành viên thường (VIP/Admin miễn cooldown).
    - Hỗ trợ gửi kèm Card Phim (metadata: movie_id, title, poster, slug).
    """
    user = request.user
    prof, _ = UserProfile.objects.get_or_create(user=user)

    if prof.is_banned:
        return Response({'detail': f'Tài khoản của bạn đang bị cấm chat: {prof.ban_reason or "Vi phạm quy định"}'}, status=status.HTTP_403_FORBIDDEN)

    raw_content = str(request.data.get('content', '')).strip()
    content = _sanitize_chat_text(raw_content)
    metadata = request.data.get('metadata')

    if not content and not metadata:
        return Response({'detail': 'Nội dung tin nhắn không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)

    if len(content) > 1000:
        return Response({'detail': 'Tin nhắn quá dài (tối đa 1000 ký tự).'}, status=status.HTTP_400_BAD_REQUEST)

    # Cooldown 10 giây cho thành viên thường (role != superadmin, tier == free)
    is_privileged = user.is_staff or prof.tier in ('vip', 'premium') or prof.role in ('superadmin', 'editor', 'moderator')
    if not is_privileged:
        cd_key = f"chat_cooldown_comm_{user.id}"
        expires_at = cache.get(cd_key)
        now_ts = time.time()
        if expires_at and expires_at > now_ts:
            remaining = max(1, int(round(expires_at - now_ts)))
            return Response(
                {'detail': f'Vui lòng chờ {remaining} giây trước khi gửi tiếp để chống spam cộng đồng!'},
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )
        cache.set(cd_key, now_ts + 10.0, timeout=10)

    metadata_json = ''
    if metadata and isinstance(metadata, dict):
        try:
            metadata_json = json.dumps({
                'type': _sanitize_chat_text(str(metadata.get('type', 'movie_share'))) or 'movie_share',
                'movie_id': _sanitize_chat_text(str(metadata.get('movie_id', ''))),
                'movie_title': _sanitize_chat_text(str(metadata.get('movie_title', '')))[:150],
                'movie_slug': _sanitize_chat_text(str(metadata.get('movie_slug', '')))[:150],
                'movie_poster': _sanitize_chat_text(str(metadata.get('movie_poster', '')))[:300],
            })
        except Exception:
            metadata_json = ''

    msg = ChatMessage.objects.create(
        channel='community',
        sender=user,
        content=content,
        metadata_json=metadata_json,
    )

    return Response({'detail': 'Gửi tin nhắn thành công!', 'message': _serialize_message(msg)}, status=status.HTTP_201_CREATED)


# ==============================================================================
# 2. LIÊN HỆ CÔNG VIỆC / HỖ TRỢ TRỰC TIẾP BẢO MẬT TUYỆT ĐỐI (SUPPORT CHAT)
# ==============================================================================

def _apply_ephemeral_read_cutoff(qs, sec_cfg: dict):
    """Pure read-only TTL filter on GET endpoints (actual DB shredding runs in Celery Beat)."""
    ttl_seconds = int(sec_cfg.get('ephemeral_ttl', 0) or 0)
    if ttl_seconds > 0:
        cutoff = timezone.now() - timedelta(seconds=ttl_seconds)
        return qs.filter(createdAt__gte=cutoff)
    return qs


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def getSupportThreadMessages(request):
    """
    Lấy toàn bộ tin nhắn trong luồng hỗ trợ trực tiếp giữa Người dùng và Ban Quản Trị.
    Lọc chỉ đọc theo Ephemeral TTL và giải mã Zero-Trace trên RAM (không ghi/xóa DB trên GET).
    """
    sec_cfg = get_chat_security_config()

    user = request.user
    since_ts = request.GET.get('since')

    qs = ChatMessage.objects.filter(
        channel='support',
        thread_user=user,
        is_deleted=False,
    ).select_related('sender__profile')
    qs = _apply_ephemeral_read_cutoff(qs, sec_cfg)

    if since_ts:
        try:
            ts_float = float(since_ts)
            if ts_float > 1e11:
                ts_float /= 1000.0
            dt = datetime.fromtimestamp(ts_float, tz=dt_tz.utc)
            qs = qs.filter(createdAt__gt=dt).order_by('createdAt')
        except Exception:
            qs = list(reversed(qs.order_by('-createdAt')[:100]))
    else:
        qs = list(reversed(qs.order_by('-createdAt')[:100]))

    # Đánh dấu đã đọc các tin BQT gửi cho user
    ChatMessage.objects.filter(
        channel='support',
        thread_user=user,
        is_staff_reply=True,
        is_read=False,
    ).update(is_read=True)

    data = [_serialize_message(m, sec_cfg=sec_cfg) for m in qs]
    prof = getattr(user, 'profile', None)
    return Response({
        'account_code': ensure_valid_random_account_code(prof) if prof else '',
        'security': sec_cfg,
        'security_config': sec_cfg,
        'results': data,
        'server_time': int(time.time() * 1000),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def postSupportMessage(request):
    """
    Gửi tin nhắn liên hệ công việc hoặc hỗ trợ đến Ban Quản Trị.
    Mã hóa tự động bằng Fernet (Zero-Plaintext at Rest) trước khi lưu vào CSDL.
    """
    sec_cfg = get_chat_security_config()

    user = request.user
    prof, _ = UserProfile.objects.get_or_create(user=user)
    ensure_valid_random_account_code(prof)

    if prof.is_banned:
        return Response({'detail': f'Tài khoản bị hạn chế: {prof.ban_reason or "Vi phạm"}'}, status=status.HTTP_403_FORBIDDEN)

    raw_content = str(request.data.get('content', '')).strip()
    content = _sanitize_chat_text(raw_content)
    if not content:
        return Response({'detail': 'Nội dung tin nhắn không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)

    # Chống click đúp gửi lặp
    cd_key = f"chat_support_cd_{user.id}"
    if cache.get(cd_key):
        return Response({'detail': 'Thao tác quá nhanh, vui lòng chờ 2 giây.'}, status=status.HTTP_429_TOO_MANY_REQUESTS)
    cache.set(cd_key, True, timeout=2)

    clean_plain = content[:1000]
    ctx_id = f"support:{user.id}"
    stored_content = encrypt_chat_message(clean_plain, context_id=ctx_id) if sec_cfg.get('e2ee_enabled', True) else clean_plain

    metadata = request.data.get('metadata')
    stored_meta = ''
    is_client_locked = bool(
        (isinstance(metadata, dict) and (metadata.get('e2ee_locked') or metadata.get('e2ee_client')))
        or clean_plain.startswith('E2EE_LOCK::')
    )
    if is_client_locked or (isinstance(metadata, dict) and metadata):
        meta_dict = {
            'e2ee_locked': is_client_locked,
            'e2ee_client': is_client_locked,
        }
        if isinstance(metadata, dict):
            for k, v in metadata.items():
                if k not in meta_dict:
                    meta_dict[k] = _sanitize_chat_text(str(v))[:300] if isinstance(v, str) else v
        raw_meta_str = json.dumps(meta_dict)
        stored_meta = encrypt_chat_message(raw_meta_str, context_id=ctx_id) if sec_cfg.get('e2ee_enabled', True) else raw_meta_str

    msg = ChatMessage.objects.create(
        channel='support',
        sender=user,
        thread_user=user,
        is_staff_reply=False,
        content=stored_content,
        metadata_json=stored_meta,
    )

    return Response({'detail': 'Đã gửi tin nhắn bảo mật đến BQT!', 'message': _serialize_message(msg, sec_cfg=sec_cfg)}, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def burnOwnSupportThread(request):
    """
    Người dùng chủ động bấm nút 'Tiêu Hủy Cuộc Trò Chuyện' để xóa vĩnh viễn toàn bộ tin nhắn với Admin
    không để lại bất kỳ dấu vết nào trong CSDL hay nhật ký.
    """
    sec_cfg = get_chat_security_config()
    if not sec_cfg.get('allow_user_burn', True):
        return Response({'detail': 'Chức năng tự hủy cuộc trò chuyện hiện đang được quản trị viên khóa.'}, status=status.HTTP_403_FORBIDDEN)

    user = request.user
    qs = ChatMessage.objects.filter(channel='support', thread_user=user)
    shredded_count = _forensic_shred_queryset(qs, thread_user_ids=[user.id], clear_audit_logs=False)

    return Response({
        'detail': f'Đã tiêu hủy vĩnh viễn {shredded_count} tin nhắn không để lại dấu vết!',
        'shredded_count': shredded_count,
    })


# ==============================================================================
# 3. NHẮN TIN RIÊNG QUA MÃ ĐỊNH DANH (P2P CHAT BY ACCOUNT_CODE)
# ==============================================================================

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def lookupAccountCode(request, code=''):
    """Tra cứu người dùng bằng mã định danh abcd#1234 mà không làm lộ email hay số điện thoại."""
    raw_code = code or request.query_params.get('code') or request.GET.get('code') or ''
    clean_code = normalize_account_code(raw_code)
    if not clean_code:
        return Response({'detail': 'Mã định danh không đúng định dạng (VD: abcd#1234).'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        prof = UserProfile.objects.select_related('user').get(account_code__iexact=clean_code)
    except UserProfile.DoesNotExist:
        return Response({'detail': f'Không tìm thấy người dùng có mã {clean_code}.'}, status=status.HTTP_404_NOT_FOUND)

    u = prof.user
    if u.id == request.user.id:
        return Response({'detail': 'Đây là mã định danh của chính bạn.'}, status=status.HTTP_400_BAD_REQUEST)

    sec_cfg = get_chat_security_config()
    incognito = bool(sec_cfg.get('incognito_mode', True))
    partner_name = (
        _mask_username_if_incognito(u.username, prof.account_code, True)
        if incognito
        else (u.first_name or u.username)
    )
    return Response({
        'account_code': prof.account_code,
        'name': partner_name,
        'avatar_url': '' if incognito else (prof.avatar_url or ''),
        'tier': prof.tier,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def getP2pMessages(request, code=''):
    """Lấy lịch sử tin nhắn riêng với đối tác qua mã định danh (lọc chỉ đọc theo TTL)."""
    sec_cfg = get_chat_security_config()

    user = request.user
    raw_code = code or request.query_params.get('code') or request.GET.get('code') or ''
    clean_code = normalize_account_code(raw_code)
    if not clean_code:
        return Response({'detail': 'Mã định danh không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        partner_prof = UserProfile.objects.select_related('user').get(account_code__iexact=clean_code)
    except UserProfile.DoesNotExist:
        return Response({'detail': 'Người dùng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    partner = partner_prof.user

    p2p_qs = ChatMessage.objects.filter(
        channel='p2p',
        is_deleted=False,
    ).filter(
        (Q(sender=user) & Q(recipient=partner)) | (Q(sender=partner) & Q(recipient=user))
    ).select_related('sender__profile', 'recipient__profile')
    p2p_qs = _apply_ephemeral_read_cutoff(p2p_qs, sec_cfg)
    qs = list(reversed(p2p_qs.order_by('-createdAt')[:100]))

    # Đánh dấu đã đọc các tin đối tác gửi cho mình
    ChatMessage.objects.filter(
        channel='p2p',
        sender=partner,
        recipient=user,
        is_read=False,
    ).update(is_read=True)

    incognito = bool(sec_cfg.get('incognito_mode', True))
    partner_name = (
        _mask_username_if_incognito(partner.username, partner_prof.account_code, True)
        if incognito
        else (partner.first_name or partner.username)
    )
    data = [_serialize_message(m, sec_cfg=sec_cfg) for m in qs]
    return Response({
        'partner': {
            'account_code': partner_prof.account_code,
            'name': partner_name,
            'avatar_url': '' if incognito else (partner_prof.avatar_url or ''),
        },
        'security': sec_cfg,
        'security_config': sec_cfg,
        'results': data,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def postP2pMessage(request, code=''):
    """Gửi tin nhắn riêng tới người dùng bằng mã định danh (có mã hóa E2EE at rest)."""
    sec_cfg = get_chat_security_config()
    user = request.user
    prof, _ = UserProfile.objects.get_or_create(user=user)
    if prof.is_banned:
        return Response({'detail': f'Tài khoản của bạn đang bị cấm nhắn tin: {prof.ban_reason or "Vi phạm quy định"}'}, status=status.HTTP_403_FORBIDDEN)

    raw_code = (
        code
        or request.data.get('partner_code')
        or request.data.get('code')
        or request.query_params.get('code')
        or request.GET.get('code')
        or ''
    )
    clean_code = normalize_account_code(raw_code)
    if not clean_code:
        return Response({'detail': 'Mã định danh không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        partner_prof = UserProfile.objects.select_related('user').get(account_code__iexact=clean_code)
    except UserProfile.DoesNotExist:
        return Response({'detail': 'Người dùng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    partner = partner_prof.user
    if partner.id == user.id:
        return Response({'detail': 'Bạn không thể tự nhắn tin cho chính mình.'}, status=status.HTTP_400_BAD_REQUEST)

    raw_content = str(request.data.get('content', '')).strip()
    content = _sanitize_chat_text(raw_content)
    if not content:
        return Response({'detail': 'Nội dung tin nhắn không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)

    cd_key = f"chat_p2p_cd_{user.id}"
    if not cache.add(cd_key, True, timeout=2):
        return Response({'detail': 'Thao tác quá nhanh, vui lòng chờ 2 giây.'}, status=status.HTTP_429_TOO_MANY_REQUESTS)

    clean_plain = content[:1000]
    uids = sorted([user.id, partner.id])
    ctx_id = f"p2p:{uids[0]}:{uids[1]}"
    stored_content = encrypt_chat_message(clean_plain, context_id=ctx_id) if sec_cfg.get('e2ee_enabled', True) else clean_plain

    metadata = request.data.get('metadata')
    stored_meta = ''
    is_client_locked = bool(
        (isinstance(metadata, dict) and (metadata.get('e2ee_locked') or metadata.get('e2ee_client')))
        or clean_plain.startswith('E2EE_LOCK::')
    )
    if is_client_locked or (isinstance(metadata, dict) and metadata):
        meta_dict = {
            'e2ee_locked': is_client_locked,
            'e2ee_client': is_client_locked,
        }
        if isinstance(metadata, dict):
            for k, v in metadata.items():
                if k not in meta_dict:
                    meta_dict[k] = _sanitize_chat_text(str(v))[:300] if isinstance(v, str) else v
        raw_meta_str = json.dumps(meta_dict)
        stored_meta = encrypt_chat_message(raw_meta_str, context_id=ctx_id) if sec_cfg.get('e2ee_enabled', True) else raw_meta_str

    msg = ChatMessage.objects.create(
        channel='p2p',
        sender=user,
        recipient=partner,
        content=stored_content,
        metadata_json=stored_meta,
    )

    return Response({'detail': 'Đã gửi tin nhắn!', 'message': _serialize_message(msg, sec_cfg=sec_cfg)}, status=status.HTTP_201_CREATED)


# ==============================================================================
# 4. ADMIN CMS CHAT MANAGEMENT & FORENSIC ZERO-TRACE SHREDDING
# ==============================================================================

@api_view(['GET'])
@permission_classes([_ChatAdminOrSuperAdmin])
def adminListSupportThreads(request):
    """Quản trị viên (Admin / Super Admin) xem danh sách các luồng hỗ trợ từ người dùng."""
    sec_cfg = get_chat_security_config()
    incognito = bool(sec_cfg.get('incognito_mode', True))
    ttl_seconds = int(sec_cfg.get('ephemeral_ttl', 0) or 0)
    cutoff = timezone.now() - timedelta(seconds=ttl_seconds) if ttl_seconds > 0 else None

    last_msg_qs = ChatMessage.objects.filter(
        channel='support',
        thread_user=OuterRef('pk'),
        is_deleted=False,
    )
    if cutoff is not None:
        last_msg_qs = last_msg_qs.filter(createdAt__gte=cutoff)
    last_msg_qs = last_msg_qs.order_by('-createdAt')

    thread_filter = Q(chat_support_threads__channel='support', chat_support_threads__is_deleted=False)
    if cutoff is not None:
        thread_filter &= Q(chat_support_threads__createdAt__gte=cutoff)

    unread_filter = thread_filter & Q(
        chat_support_threads__is_staff_reply=False,
        chat_support_threads__is_read=False,
    )

    users = (
        User.objects.filter(thread_filter)
        .distinct()
        .select_related('profile')
        .annotate(
            total_messages=Count('chat_support_threads', filter=thread_filter, distinct=True),
            unread_count=Count('chat_support_threads', filter=unread_filter, distinct=True),
            last_msg_content=Subquery(last_msg_qs.values('content')[:1]),
            last_msg_created=Subquery(last_msg_qs.values('createdAt')[:1]),
            last_msg_staff=Subquery(last_msg_qs.values('is_staff_reply')[:1]),
        )
    )

    results = []
    for u in users:
        prof = getattr(u, 'profile', None)
        last_content = getattr(u, 'last_msg_content', None)
        last_created = getattr(u, 'last_msg_created', None)
        if last_content is None and last_created is None:
            continue
        unread_count = int(getattr(u, 'unread_count', 0) or 0)
        total_messages = int(getattr(u, 'total_messages', 0) or 0)
        is_last_staff = bool(getattr(u, 'last_msg_staff', False))

        ctx_id = f"support:{u.id}"
        last_preview = decrypt_chat_message(last_content, context_id=ctx_id) if last_content else ''
        acc_code = prof.account_code if prof else ''
        masked_user = _mask_username_if_incognito(u.username, acc_code, incognito)
        display_name = masked_user if incognito else (u.first_name or masked_user)

        results.append({
            'user_id': u.id,
            'username': acc_code if (incognito and acc_code) else masked_user,
            'name': display_name,
            'account_code': acc_code,
            'tier': prof.tier if prof else 'free',
            'unread_count': unread_count,
            'total_messages': total_messages,
            'is_encrypted': is_chat_ciphertext(str(last_content or '')) if last_content else True,
            'ephemeral_ttl': ttl_seconds,
            'last_message': last_preview[:160],
            'last_message_at': last_created.isoformat() if hasattr(last_created, 'isoformat') else (str(last_created) if last_created else None),
            'is_last_reply_from_staff': is_last_staff,
        })

    results.sort(key=lambda x: (x['unread_count'] > 0, x['last_message_at'] or ''), reverse=True)
    return Response(results)


@api_view(['GET'])
@permission_classes([_ChatAdminOrSuperAdmin])
def adminGetThreadMessages(request, user_id):
    """Admin/SuperAdmin xem chi tiết tin nhắn trong một luồng hỗ trợ (lọc chỉ đọc theo TTL)."""
    sec_cfg = get_chat_security_config()

    try:
        target_user = User.objects.select_related('profile').get(id=user_id)
    except User.DoesNotExist:
        return Response({'detail': 'Người dùng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    messages = ChatMessage.objects.filter(
        channel='support',
        thread_user=target_user,
        is_deleted=False,
    ).select_related('sender__profile')
    messages = _apply_ephemeral_read_cutoff(messages, sec_cfg).order_by('createdAt')

    # Đánh dấu đã đọc các tin nhắn từ user
    ChatMessage.objects.filter(
        channel='support',
        thread_user=target_user,
        is_staff_reply=False,
        is_read=False,
    ).update(is_read=True)

    incognito = bool(sec_cfg.get('incognito_mode', True))
    data = [_serialize_message(m, sec_cfg=sec_cfg) for m in messages]
    return Response({
        'target_user': _serialize_user_public(target_user, incognito=incognito),
        'security': sec_cfg,
        'security_config': sec_cfg,
        'results': data,
    })


@api_view(['POST'])
@permission_classes([_ChatAdminOrSuperAdmin])
def adminReplySupportThread(request, user_id):
    """
    Admin/SuperAdmin trả lời luồng hỗ trợ của người dùng (tự động gắn cờ is_staff_reply=True).
    Mã hóa Fernet Zero-Plaintext và tuyệt đối không ghi lộ nội dung vào AdminAuditLog!
    """
    admin, _ = authenticate_request_user(request)

    try:
        target_user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        return Response({'detail': 'Người dùng không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    raw_content = str(request.data.get('content', '')).strip()
    content = _sanitize_chat_text(raw_content)
    if not content:
        return Response({'detail': 'Nội dung tin nhắn không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)

    sec_cfg = get_chat_security_config()
    clean_plain = content[:1000]
    ctx_id = f"support:{target_user.id}"
    stored_content = encrypt_chat_message(clean_plain, context_id=ctx_id) if sec_cfg.get('e2ee_enabled', True) else clean_plain

    metadata = request.data.get('metadata')
    stored_meta = ''
    is_client_locked = bool(
        (isinstance(metadata, dict) and (metadata.get('e2ee_locked') or metadata.get('e2ee_client')))
        or clean_plain.startswith('E2EE_LOCK::')
    )
    if is_client_locked or (isinstance(metadata, dict) and metadata):
        meta_dict = {
            'e2ee_locked': is_client_locked,
            'e2ee_client': is_client_locked,
        }
        if isinstance(metadata, dict):
            for k, v in metadata.items():
                if k not in meta_dict:
                    meta_dict[k] = _sanitize_chat_text(str(v))[:300] if isinstance(v, str) else v
        raw_meta_str = json.dumps(meta_dict)
        stored_meta = encrypt_chat_message(raw_meta_str, context_id=ctx_id) if sec_cfg.get('e2ee_enabled', True) else raw_meta_str

    msg = ChatMessage.objects.create(
        channel='support',
        sender=admin,
        thread_user=target_user,
        is_staff_reply=True,
        content=stored_content,
        metadata_json=stored_meta,
    )

    if not sec_cfg.get('zero_audit_log', True):
        _log_admin_action(request, admin, 'reply_support_chat', 'User', str(user_id), 'Phản hồi hỗ trợ bảo mật')

    return Response({'detail': 'Đã gửi phản hồi bảo mật!', 'message': _serialize_message(msg, sec_cfg=sec_cfg)}, status=status.HTTP_201_CREATED)


@api_view(['POST', 'DELETE'])
@permission_classes([_ChatAdminOrSuperAdmin])
def adminShredSupportThread(request, user_id):
    """
    Admin/SuperAdmin tiêu hủy vĩnh viễn toàn bộ cuộc trò chuyện với một người dùng (Zero-Trace Forensic Wipe).
    """
    qs = ChatMessage.objects.filter(channel='support', thread_user_id=user_id)
    shredded_count = _forensic_shred_queryset(qs, thread_user_ids=[user_id])

    return Response({
        'detail': f'Đã tiêu hủy vĩnh viễn cuộc trò chuyện ({shredded_count} tin nhắn) không để lại bất kỳ dấu vết nào!',
        'shredded_count': shredded_count,
        'user_id': user_id,
    })


@api_view(['POST'])
@permission_classes([_ChatSuperAdmin])
def adminPurgeAllSupportThreads(request):
    """
    Nút Tiêu Hủy Khẩn Cấp (Nuclear Panic Wipe — Super Admin only).
    """
    include_p2p = bool(request.data.get('include_p2p', False))
    channels = ['support', 'p2p'] if include_p2p else ['support']

    qs = ChatMessage.objects.filter(channel__in=channels)
    thread_uids = list(qs.values_list('thread_user_id', flat=True).distinct())
    shredded_count = _forensic_shred_queryset(qs, thread_user_ids=[u for u in thread_uids if u], purge_all=True)

    return Response({
        'detail': f'Đã kích hoạt Tiêu Hủy Khẩn Cấp! Xóa vĩnh viễn {shredded_count} tin nhắn mật không để lại dấu tích.',
        'shredded_count': shredded_count,
    })


@api_view(['POST', 'DELETE'])
@permission_classes([_ChatAdminOrSuperAdmin])
def adminDeleteChatMessage(request, message_id):
    """
    Admin/SuperAdmin tiêu hủy 1 tin nhắn (Forensic Hard Delete).
    """
    qs = ChatMessage.objects.filter(_id=message_id)
    if not qs.exists():
        return Response({'detail': 'Tin nhắn không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    _forensic_shred_queryset(qs, message_ids=[message_id])
    return Response({'detail': 'Đã tiêu hủy vĩnh viễn tin nhắn khỏi hệ thống không để lại dấu vết!'})

