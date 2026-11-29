import time

from django.conf import settings
from django.contrib.auth.models import User
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken

from core.authentication import is_user_session_revoked, record_user_activity_metadata
from core.cache_keys import (
    clear_user_revocation_keys,
    set_user_revocation_keys,
    sync_user_sec_cache,
)
from core.middleware import get_client_ip
from core.models import UserProfile
from core.permissions import (
    ALL_ADMIN_ROLES,
    SUPERADMIN_ONLY_ROLES,
    IsModeratorOrAbove,
    IsSuperAdmin,
    resolve_user_role,
)
from core.serializers import UserSerializerWithToken
from core.services.security import get_security_cache

from ._shared import (
    _facade_attr,
    _get_authenticated_admin,
    _get_user_role,
    _log_admin_action,
)


# ==============================================================================
# 1. AUTHENTICATION & SECURITY GATE
# ==============================================================================

@api_view(['POST'])
@permission_classes([AllowAny])
def adminLoginView(request):
    """Cổng đăng nhập bảo mật Admin CMS với Brute-Force lockout nguyên tử trên security cache (redis_core)."""
    client_ip = _facade_attr('get_client_ip', get_client_ip)(request)
    sec_cache = _facade_attr('get_security_cache', get_security_cache)()
    fail_key = f"admin_vault_fail_{client_ip}"
    failed_attempts = int(sec_cache.get(fail_key) or 0)
    if failed_attempts >= 5:
        return Response(
            {'detail': 'CẢNH BÁO BẢO MẬT: IP của bạn đã bị khóa tạm thời 15 phút do nhập sai mật khẩu Admin quá 5 lần!'},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    identifier = (request.data.get('username') or '').strip()
    password = request.data.get('password') or ''

    if not identifier or not password:
        return Response(
            {'detail': 'Vui lòng nhập đầy đủ Tài khoản và Mật khẩu Quản trị.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    user = User.objects.filter(
        Q(username__iexact=identifier) | Q(email__iexact=identifier)
    ).first()

    if not user or not user.check_password(password):
        if sec_cache.add(fail_key, 1, timeout=900):
            new_attempts = 1
        else:
            try:
                new_attempts = sec_cache.incr(fail_key) or 1
            except ValueError:
                sec_cache.set(fail_key, 1, timeout=900)
                new_attempts = 1
            except Exception:
                new_attempts = 1
        remaining = max(0, 5 - (new_attempts or 1))
        return Response(
            {'detail': f'Tài khoản hoặc mật khẩu Admin không chính xác! (Còn {remaining} lần thử trước khi khóa IP)'},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    profile, _ = UserProfile.objects.get_or_create(user=user)
    if profile.is_banned or not user.is_active:
        return Response({'detail': 'Tài khoản này đã bị khóa quyền truy cập.'}, status=status.HTTP_403_FORBIDDEN)

    user_role = resolve_user_role(user)
    if user_role not in ALL_ADMIN_ROLES:
        return Response({'detail': 'Tài khoản này không có đặc quyền Quản Trị Viên!'}, status=status.HTTP_403_FORBIDDEN)

    sec_cache.delete(fail_key)
    _facade_attr('clear_user_revocation_keys', clear_user_revocation_keys)(user.id)
    record_user_activity_metadata(user, request=request, persist_db=True)
    sync_user_sec_cache(user, profile)

    tv = int(getattr(profile, 'token_version', 1) or 1)
    refresh = RefreshToken.for_user(user)
    refresh['token_version'] = tv
    access = refresh.access_token
    access['token_version'] = tv
    access['iat_ts'] = time.time()
    access_token = str(access)
    refresh_token = str(refresh)

    forwarded_proto = request.META.get('HTTP_X_FORWARDED_PROTO', '')
    secure = request.is_secure() or ('https' in forwarded_proto.lower())
    samesite = 'Lax'

    res = Response({
        'token': access_token,
        'access': access_token,
        'refresh': refresh_token,
        'refresh_token': refresh_token,
        'username': user.username,
        'email': user.email,
        'name': user.first_name or user.username,
        'role': user_role,
        'avatar_url': profile.avatar_url or '',
        'previous_avatar_url': profile.previous_avatar_url or '',
        'detail': 'Xác thực Quản Trị Viên thành công!',
    })
    cookie_domain = getattr(settings, 'SESSION_COOKIE_DOMAIN', None)
    res.set_cookie(
        'access_token',
        access_token,
        max_age=3600,
        httponly=True,
        secure=secure,
        samesite=samesite,
        domain=cookie_domain,
    )
    res.set_cookie(
        'refresh_token',
        refresh_token,
        max_age=7 * 86400,
        httponly=True,
        secure=secure,
        samesite=samesite,
        domain=cookie_domain,
    )
    return res


@api_view(['POST'])
@permission_classes([AllowAny])
def adminRefreshTokenView(request):
    """
    Làm mới access_token cho Admin từ refresh_token (hỗ trợ request body hoặc HttpOnly Cookie).
    Kiểm tra xác thực token, user.is_active, session revocation, và đặc quyền Admin.
    """
    raw_refresh = (
        (request.data.get('refresh') if isinstance(request.data, dict) else None)
        or (request.data.get('refresh_token') if isinstance(request.data, dict) else None)
        or request.COOKIES.get('refresh_token')
    )
    if not raw_refresh:
        return Response(
            {'detail': 'Không tìm thấy refresh token.'},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    try:
        refresh = RefreshToken(str(raw_refresh).strip())
        user_id = refresh.get('user_id')
        if not user_id:
            return Response({'detail': 'Token không hợp lệ.'}, status=status.HTTP_401_UNAUTHORIZED)

        user = User.objects.filter(id=user_id, is_active=True).select_related('profile').first()
        if not user:
            return Response({'detail': 'Tài khoản không hợp lệ hoặc đã bị vô hiệu hóa.'}, status=status.HTTP_401_UNAUTHORIZED)

        if is_user_session_revoked(user, refresh):
            return Response({'detail': 'Phiên đăng nhập đã bị thu hồi hoặc tài khoản đã bị khóa.'}, status=status.HTTP_401_UNAUTHORIZED)

        profile = getattr(user, 'profile', None)
        if profile and profile.is_banned:
            return Response({'detail': 'Tài khoản này đã bị khóa quyền truy cập.'}, status=status.HTTP_403_FORBIDDEN)

        user_role = _get_user_role(user)
        if user_role not in ['superadmin', 'admin', 'editor', 'moderator']:
            return Response({'detail': 'Tài khoản không có đặc quyền Quản Trị Viên!'}, status=status.HTTP_403_FORBIDDEN)

        tv = int(getattr(profile, 'token_version', 1) or 1) if profile else 1
        new_access_tok = refresh.access_token
        new_access_tok['token_version'] = tv
        new_access_tok['iat_ts'] = timezone.now().timestamp()
        new_access = str(new_access_tok)
        record_user_activity_metadata(user, request=request, persist_db=True)

        forwarded_proto = request.META.get('HTTP_X_FORWARDED_PROTO', '')
        secure = request.is_secure() or ('https' in forwarded_proto.lower())
        res = Response({'token': new_access, 'access': new_access}, status=status.HTTP_200_OK)
        res.set_cookie(
            'access_token',
            new_access,
            max_age=3600,
            httponly=True,
            secure=secure,
            samesite='Lax',
            domain=getattr(settings, 'SESSION_COOKIE_DOMAIN', None),
        )
        return res
    except Exception:
        return Response(
            {'detail': 'Refresh token không hợp lệ hoặc đã hết hạn.'},
            status=status.HTTP_401_UNAUTHORIZED,
        )


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def adminVerifyView(request):
    """Kiểm tra tính hợp lệ của phiên đăng nhập JWT Admin."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'authenticated': False}, status=status.HTTP_401_UNAUTHORIZED)
    profile, _ = UserProfile.objects.get_or_create(user=user)
    return Response({
        'authenticated': True,
        'username': user.username,
        'email': user.email,
        'name': user.first_name or user.username,
        'role': _get_user_role(user),
        'avatar_url': profile.avatar_url or '',
        'previous_avatar_url': profile.previous_avatar_url or '',
    })


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def adminChangePasswordView(request):
    """Cho phép Super Admin đổi Username và Password trực tiếp trên giao diện."""
    user = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    current_password = request.data.get('current_password') or ''
    new_username = (request.data.get('new_username') or '').strip()
    new_password = (request.data.get('new_password') or '').strip()

    if not user.check_password(current_password):
        return Response({'detail': 'Mật khẩu hiện tại không chính xác!'}, status=status.HTTP_400_BAD_REQUEST)

    if new_username and new_username != user.username:
        if User.objects.filter(username__iexact=new_username).exclude(id=user.id).exists():
            return Response({'detail': 'Tên đăng nhập mới đã tồn tại, vui lòng chọn tên khác.'}, status=status.HTTP_400_BAD_REQUEST)
        user.username = new_username

    if new_password:
        if len(new_password) < 6:
            return Response({'detail': 'Mật khẩu mới phải có ít nhất 6 ký tự.'}, status=status.HTTP_400_BAD_REQUEST)
        user.set_password(new_password)

    user.save()
    profile, _ = UserProfile.objects.get_or_create(user=user)
    if new_password:
        now = timezone.now()
        profile.session_revoked_at = now
        profile.password_changed_at = now
        profile.must_change_password = False
        profile.token_version = int(profile.token_version or 1) + 1
        profile.save(update_fields=['session_revoked_at', 'password_changed_at', 'must_change_password', 'token_version'])
    _facade_attr('clear_user_revocation_keys', clear_user_revocation_keys)(user.id)
    sync_user_sec_cache(user, profile)

    _log_admin_action(
        request, user, 'change_admin_credentials', 'User', str(user.id),
        f'Đổi thông tin bảo mật Admin thành công (Username: {user.username})'
    )

    tv = int(getattr(profile, 'token_version', 1) or 1)
    refresh = RefreshToken.for_user(user)
    refresh['token_version'] = tv
    access = refresh.access_token
    access['token_version'] = tv
    issued_ts = time.time()
    if profile.session_revoked_at:
        issued_ts = max(issued_ts, profile.session_revoked_at.timestamp() + 0.001)
    access['iat_ts'] = issued_ts
    refresh['iat_ts'] = issued_ts
    access_token = str(access)
    refresh_token = str(refresh)

    forwarded_proto = request.META.get('HTTP_X_FORWARDED_PROTO', '')
    secure = request.is_secure() or ('https' in forwarded_proto.lower())
    samesite = 'Lax'

    res = Response({
        'detail': 'Đã cập nhật thông tin bảo mật Admin thành công!',
        'token': access_token,
        'access': access_token,
        'refresh': refresh_token,
        'refresh_token': refresh_token,
        'username': user.username,
        'email': user.email,
        'role': _get_user_role(user),
        'avatar_url': profile.avatar_url or '',
        'previous_avatar_url': profile.previous_avatar_url or '',
    })
    cookie_domain = getattr(settings, 'SESSION_COOKIE_DOMAIN', None)
    res.set_cookie(
        'access_token',
        access_token,
        max_age=3600,
        httponly=True,
        secure=secure,
        samesite=samesite,
        domain=cookie_domain,
    )
    res.set_cookie(
        'refresh_token',
        refresh_token,
        max_age=7 * 86400,
        httponly=True,
        secure=secure,
        samesite=samesite,
        domain=cookie_domain,
    )
    return res


@api_view(['POST'])
@permission_classes([IsModeratorOrAbove])
def adminAvatarActionView(request):
    """
    Quản lý & Khôi phục Avatar Quản Trị Viên:
    - action == 'restore': Hoàn tác về avatar cũ trước đó (previous_avatar_url)
    - action == 'reset_default': Khôi phục về avatar mặc định
    - action == 'update': Cập nhật avatar mới từ URL hoặc upload tệp
    """
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    profile, _ = UserProfile.objects.get_or_create(user=user)
    action = request.data.get('action') or 'update'
    new_avatar = (request.data.get('avatar_url') or '').strip()

    if action == 'restore':
        old_avatar = profile.previous_avatar_url
        if not old_avatar:
            return Response({'detail': 'Chưa có ảnh avatar cũ nào trước đó để khôi phục.'}, status=status.HTTP_400_BAD_REQUEST)
        current_av = profile.avatar_url or ''
        profile.avatar_url = old_avatar
        profile.previous_avatar_url = current_av
        profile.save()
        _log_admin_action(
            request, user, 'restore_admin_avatar', 'UserProfile', str(user.id),
            f'Khôi phục về avatar cũ: {old_avatar}'
        )
        return Response({
            'detail': 'Đã khôi phục về ảnh avatar cũ thành công!',
            'avatar_url': profile.avatar_url,
            'previous_avatar_url': profile.previous_avatar_url,
        })

    elif action == 'reset_default':
        if profile.avatar_url:
            profile.previous_avatar_url = profile.avatar_url
        profile.avatar_url = ''
        profile.save()
        _log_admin_action(
            request, user, 'reset_default_avatar', 'UserProfile', str(user.id),
            'Khôi phục avatar mặc định của hệ thống'
        )
        return Response({
            'detail': 'Đã khôi phục về avatar mặc định của hệ thống!',
            'avatar_url': '',
            'previous_avatar_url': profile.previous_avatar_url or '',
        })

    else:
        if not new_avatar:
            return Response({'detail': 'Đường dẫn avatar không được để trống.'}, status=status.HTTP_400_BAD_REQUEST)
        if not (new_avatar.startswith(('http://', 'https://', '/')) or new_avatar.startswith('data:image/')) or new_avatar.lower().startswith('data:image/svg'):
            return Response({'detail': 'Đường dẫn avatar không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

        # Lưu avatar hiện tại làm previous_avatar_url trước khi đổi ảnh mới
        if profile.avatar_url and profile.avatar_url != new_avatar:
            profile.previous_avatar_url = profile.avatar_url

        profile.avatar_url = new_avatar
        profile.save()
        _log_admin_action(
            request, user, 'update_admin_avatar', 'UserProfile', str(user.id),
            'Cập nhật avatar Quản Trị Viên mới'
        )
        return Response({
            'detail': 'Cập nhật avatar Quản Trị Viên thành công!',
            'avatar_url': profile.avatar_url,
            'previous_avatar_url': profile.previous_avatar_url or '',
        })
