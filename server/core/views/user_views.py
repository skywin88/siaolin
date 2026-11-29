import html
import math
import os
import re
import secrets
import hashlib
import logging
import uuid
import urllib.parse
from datetime import datetime, timedelta, timezone as dt_tz
from django.utils import timezone
from django.core.cache import cache
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.core.mail import EmailMultiAlternatives, get_connection
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q, Avg, Count, F
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from django.contrib.auth.models import User
from django.utils.html import strip_tags
from core.cache_keys import (
    clear_user_revocation_keys,
    invalidate_movie_caches,
    set_user_revocation_keys,
    sync_user_sec_cache,
)
from core.middleware import get_client_ip
from core.permissions import ALL_ADMIN_ROLES, IsAdminOrSuperAdmin, IsSuperAdmin, resolve_user_role
from core.turnstile import verify_turnstile_token, get_turnstile_remote_ip
from core.models import (
    AdminNotification, AdminNotificationRead,
    Movie, Bookmark, WatchHistory, Review, UserProfile,
    PasswordReset, TokenDepositOrder, WalletTransaction, SystemSetting
)
from core.serializers import UserSerializer, UserSerializerWithToken, MovieSerializer, ensure_vip_status_fresh
from rest_framework_simplejwt.exceptions import AuthenticationFailed, InvalidToken, TokenError
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView
from rest_framework_simplejwt.tokens import RefreshToken, UntypedToken
from rest_framework_simplejwt.authentication import JWTAuthentication
from core.authentication import (
    CookieJWTAuthentication,
    clear_user_online_status,
    is_jti_revoked,
    is_user_session_revoked,
    record_user_activity_metadata,
    revoke_token_jti,
)

from django.contrib.auth.hashers import make_password
from rest_framework import status


def _safe_movie_poster(m) -> str:
    """Trả về link poster an toàn tuyệt đối, tránh ngoại lệ ValueError nếu ImageField trống."""
    if not m:
        return '/images/placeholder.png'
    poster = m.poster_url or m.thumb_url
    if not poster and m.image:
        try:
            poster = m.image.url
        except Exception:
            poster = '/images/placeholder.png'
    return poster or '/images/placeholder.png'


def find_movie_by_id_or_slug(pk):
    """Tìm movie theo UUID hoặc Slug, an toàn không crash."""
    if not pk:
        return None
    clean_pk = str(pk).strip()
    if len(clean_pk) in (32, 36):
        try:
            uid = uuid.UUID(clean_pk)
            m = Movie.objects.filter(_id=uid).first()
            if m:
                return m
        except Exception:
            pass
    m = Movie.objects.filter(slug=clean_pk).first()
    if m:
        return m
    try:
        return Movie.objects.filter(_id=clean_pk).first()
    except Exception:
        return None


def _sanitize_text(val: str, max_len: int = 500) -> str:
    if not val:
        return ''
    from django.utils.html import escape, strip_tags
    s = re.sub(r'</?[a-zA-Z][^>]*>?', '', str(val))
    cleaned = escape(strip_tags(s)).strip()
    return cleaned[:max_len]



class MyTokenObtainPairSerializer(TokenObtainPairSerializer):
    default_error_messages = {
        'no_active_account': 'Tài khoản hoặc mật khẩu không chính xác. Vui lòng kiểm tra lại!'
    }

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        prof = getattr(user, 'profile', None)
        if prof is None:
            try:
                prof = UserProfile.objects.filter(user=user).first()
            except Exception:
                prof = None
        tv = int(getattr(prof, 'token_version', 1) or 1) if prof else 1
        token['token_version'] = tv
        now_ts = timezone.now().timestamp()
        revoked_at = getattr(prof, 'session_revoked_at', None) if prof else None
        if revoked_at:
            now_ts = max(now_ts, revoked_at.timestamp() + 0.001)
        token['iat_ts'] = now_ts
        return token

    def validate(self, attrs):
        login_input = str(attrs.get(self.username_field, '')).strip()
        if login_input:
            matched_user = (
                User.objects.filter(email__iexact=login_input).first()
                or User.objects.filter(username__iexact=login_input).first()
            )
            if matched_user:
                attrs[self.username_field] = matched_user.username

        data = super().validate(attrs)

        profile = getattr(self.user, 'profile', None)
        if profile is None:
            profile, _ = UserProfile.objects.get_or_create(user=self.user)
        if profile and profile.is_banned:
            raise AuthenticationFailed('Tài khoản của bạn đã bị khóa quyền truy cập.', code='user_banned')

        # Nếu user không bị cấm, xóa đồng bộ CẢ HAI khóa revoked_user_* và revoked_users:* để mở khóa ngay sau unban/reset mật khẩu
        clear_user_revocation_keys(self.user.id)
        sync_user_sec_cache(self.user, profile)

        serializer = UserSerializerWithToken(self.user).data
        for k, v in serializer.items():
            data[k] = v
        data['must_change_password'] = bool(getattr(profile, 'must_change_password', False))

        return data


class AuthLoginThrottle(AnonRateThrottle):
    scope = 'auth_login'

    def get_ident(self, request):
        return get_client_ip(request)


class AuthRegisterThrottle(AnonRateThrottle):
    scope = 'auth_register'

    def get_ident(self, request):
        return get_client_ip(request)


_TURNSTILE_TOKEN_KEYS = (
    'cf_turnstile_token',
    'turnstile_token',
    'cf-turnstile-response',
    'cf_turnstile_response',
    'captcha_token',
)


def _extract_turnstile_token(request) -> str:
    data = request.data
    if isinstance(data, dict):
        for key in _TURNSTILE_TOKEN_KEYS:
            val = data.get(key)
            if isinstance(val, str):
                if val.strip():
                    return val
            elif val:
                return val
    return ''


class MyTokenObtainPairView(TokenObtainPairView):
    serializer_class = MyTokenObtainPairSerializer
    permission_classes = [AllowAny]
    throttle_classes = [AuthLoginThrottle]

    def post(self, request, *args, **kwargs):
        ok, err_msg = verify_turnstile_token(
            _extract_turnstile_token(request),
            get_turnstile_remote_ip(request),
        )
        if not ok:
            return Response({'detail': err_msg}, status=status.HTTP_400_BAD_REQUEST)

        response = super().post(request, *args, **kwargs)
        if response.status_code == 200 and isinstance(response.data, dict):
            uid = response.data.get('id')
            if uid is not None:
                user_obj = User.objects.select_related('profile').filter(id=uid).first()
                if user_obj is not None:
                    record_user_activity_metadata(user_obj, request=request, persist_db=True)
                    sync_user_sec_cache(user_obj, getattr(user_obj, 'profile', None))
            access_token = response.data.get('token')
            refresh_token = response.data.get('refresh')
            forwarded_proto = request.META.get('HTTP_X_FORWARDED_PROTO', '')
            secure = request.is_secure() or ('https' in forwarded_proto.lower())
            samesite = 'Lax'
            cookie_domain = getattr(settings, 'SESSION_COOKIE_DOMAIN', None)
            if access_token:
                response.set_cookie(
                    'access_token',
                    access_token,
                    max_age=3600,
                    httponly=True,
                    secure=secure,
                    samesite=samesite,
                    domain=cookie_domain,
                )
            if refresh_token:
                response.set_cookie(
                    'refresh_token',
                    refresh_token,
                    max_age=7 * 86400,
                    httponly=True,
                    secure=secure,
                    samesite=samesite,
                    domain=cookie_domain,
                )
        return response


@api_view(['POST'])
@permission_classes([AllowAny])
def refreshTokenView(request):
    """Làm mới access_token từ refresh_token (hỗ trợ cả JSON body và HttpOnly Cookie)."""
    raw_refresh = (
        (request.data.get('refresh') if isinstance(request.data, dict) else None)
        or request.COOKIES.get('refresh_token')
    )
    if not raw_refresh:
        return Response(
            {'detail': 'Không tìm thấy refresh token.'},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    try:
        refresh = RefreshToken(str(raw_refresh).strip())
        if is_jti_revoked(refresh):
            return Response(
                {'detail': 'Phiên đăng nhập đã bị thu hồi.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        user_id = refresh.get('user_id')
        if not user_id:
            return Response({'detail': 'Tài khoản không hợp lệ.'}, status=status.HTTP_401_UNAUTHORIZED)

        user = User.objects.filter(id=user_id, is_active=True).select_related('profile').first()
        if not user:
            return Response({'detail': 'Tài khoản không hợp lệ.'}, status=status.HTTP_401_UNAUTHORIZED)
        if is_user_session_revoked(user, refresh):
            return Response({'detail': 'Phiên đăng nhập đã bị thu hồi hoặc tài khoản đã bị khóa.'}, status=status.HTTP_401_UNAUTHORIZED)

        prof = getattr(user, 'profile', None)
        tv = int(getattr(prof, 'token_version', 1) or 1) if prof else 1
        new_access_tok = refresh.access_token
        new_access_tok['token_version'] = tv
        now_ts = timezone.now().timestamp()
        revoked_at = getattr(prof, 'session_revoked_at', None) if prof else None
        if revoked_at:
            now_ts = max(now_ts, revoked_at.timestamp() + 0.001)
        new_access_tok['iat_ts'] = now_ts
        new_access = str(new_access_tok)

        record_user_activity_metadata(user, request=request, persist_db=True)
        sync_user_sec_cache(user, prof)

        forwarded_proto = request.META.get('HTTP_X_FORWARDED_PROTO', '')
        secure = request.is_secure() or ('https' in forwarded_proto.lower())
        res = Response({'access': new_access, 'token': new_access}, status=status.HTTP_200_OK)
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


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([AuthRegisterThrottle])
def registerUser(request):
    ok, err_msg = verify_turnstile_token(
        _extract_turnstile_token(request),
        get_turnstile_remote_ip(request),
    )
    if not ok:
        return Response({'detail': err_msg}, status=status.HTTP_400_BAD_REQUEST)

    data = request.data if isinstance(request.data, dict) else {}
    name = _sanitize_text(data.get('name', ''), 80).strip()
    email = _sanitize_text(data.get('email', ''), 120).lower().strip()
    password = str(data.get('password', ''))

    if not name:
        return Response(
            {'detail': 'Vui lòng cung cấp tên hiển thị!'},
            status=status.HTTP_400_BAD_REQUEST
        )
    if not email or '@' not in email:
        return Response(
            {'detail': 'Vui lòng cung cấp địa chỉ email hợp lệ!'},
            status=status.HTTP_400_BAD_REQUEST
        )
    if not password:
        return Response(
            {'detail': 'Vui lòng nhập mật khẩu!'},
            status=status.HTTP_400_BAD_REQUEST
        )
    if len(password) < 6:
        return Response(
            {'detail': 'Mật khẩu chưa đủ ký tự! Mật khẩu phải có độ dài tối thiểu 6 ký tự.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        if User.objects.filter(email__iexact=email).exists() or User.objects.filter(username__iexact=email).exists():
            return Response(
                {'detail': 'Email này đã được đăng ký tài khoản khác!'},
                status=status.HTTP_400_BAD_REQUEST
            )

        user = User.objects.create(
            first_name=name,
            username=email,
            email=email,
            password=make_password(password)
        )
        prof, _ = UserProfile.objects.get_or_create(user=user, defaults={'role': 'user', 'tier': 'free'})
        user.profile = prof
        record_user_activity_metadata(user, request=request, persist_db=True)
        sync_user_sec_cache(user, prof)
        serializer = UserSerializerWithToken(user, many=False)
        res = Response(serializer.data, status=status.HTTP_201_CREATED)
        access_token = serializer.data.get('token')
        refresh_token = serializer.data.get('refresh')
        if not refresh_token:
            rt = RefreshToken.for_user(user)
            rt['token_version'] = int(getattr(prof, 'token_version', 1) or 1)
            rt['iat_ts'] = timezone.now().timestamp()
            refresh_token = str(rt)
        forwarded_proto = request.META.get('HTTP_X_FORWARDED_PROTO', '')
        secure = request.is_secure() or ('https' in forwarded_proto.lower())
        samesite = 'Lax'
        if access_token:
            res.set_cookie(
                'access_token',
                access_token,
                max_age=3600,
                httponly=True,
                secure=secure,
                samesite=samesite,
            )
        if refresh_token:
            res.set_cookie(
                'refresh_token',
                refresh_token,
                max_age=7 * 86400,
                httponly=True,
                secure=secure,
                samesite=samesite,
            )
        return res
    except Exception as e:
        logging.exception("User registration failed: %s", e)
        return Response(
            {'detail': 'Không thể đăng ký tài khoản lúc này. Vui lòng thử lại.'},
            status=status.HTTP_400_BAD_REQUEST
        )


def _extract_user_id_from_raw_token(raw_token: str):
    if not raw_token or not isinstance(raw_token, str):
        return None
    token_str = raw_token.strip()
    if token_str.lower().startswith('bearer '):
        token_str = token_str[7:].strip()
    if not token_str:
        return None
    try:
        parsed = UntypedToken(token_str)
        return parsed.get('user_id')
    except (TokenError, InvalidToken, Exception):
        return None


@api_view(['POST'])
@permission_classes([AllowAny])
def logoutUserView(request):
    """
    Action Logout:
    - Thu hồi tức thì JTI của cả access_token lẫn refresh_token trong cache (`revoked_jti:{jti}`)
      để mọi JWT vừa đăng xuất mất hiệu lực ngay lập tức.
    - Xóa HttpOnly Cookies (`access_token`, `refresh_token`) và trạng thái online cache.
    """
    uid_candidates = set()
    auth_header = request.META.get('HTTP_AUTHORIZATION', '')
    if auth_header:
        uid = _extract_user_id_from_raw_token(auth_header)
        if uid is not None:
            uid_candidates.add(uid)
        revoke_token_jti(auth_header)

    cookie_access = request.COOKIES.get('access_token')
    if cookie_access:
        uid = _extract_user_id_from_raw_token(cookie_access)
        if uid is not None:
            uid_candidates.add(uid)
        revoke_token_jti(cookie_access)

    raw_refresh = (
        (request.data.get('refresh') if isinstance(request.data, dict) else None)
        or request.COOKIES.get('refresh_token')
    )
    if raw_refresh:
        uid = _extract_user_id_from_raw_token(str(raw_refresh))
        if uid is not None:
            uid_candidates.add(uid)
        revoke_token_jti(str(raw_refresh))

    cookie_refresh = request.COOKIES.get('refresh_token')
    if cookie_refresh and cookie_refresh != raw_refresh:
        uid = _extract_user_id_from_raw_token(cookie_refresh)
        if uid is not None:
            uid_candidates.add(uid)
        revoke_token_jti(cookie_refresh)

    for uid in uid_candidates:
        clear_user_online_status(uid)

    res = Response({'detail': 'Đã đăng xuất thành công!'})
    res.delete_cookie('refresh_token')
    res.delete_cookie('access_token')
    return res


@api_view(['PUT'])
@permission_classes([IsAuthenticated])
def updateUserProfile(request):
    user = request.user
    data = request.data

    clean_email = None
    email_changed = False
    if 'email' in data and data['email']:
        clean_email = _sanitize_text(data['email'], 120).lower()
        if '@' not in clean_email:
            return Response({'detail': 'Địa chỉ email không hợp lệ!'}, status=status.HTTP_400_BAD_REQUEST)
        current_email = (user.email or '').strip().lower()
        if clean_email != current_email:
            email_changed = True
            if (
                User.objects.filter(email__iexact=clean_email).exclude(id=user.id).exists()
                or (not user.is_superuser and User.objects.filter(username__iexact=clean_email).exclude(id=user.id).exists())
            ):
                return Response({'detail': 'Email này đã được sử dụng bởi tài khoản khác!'}, status=status.HTTP_400_BAD_REQUEST)

    password = data.get('password', '')
    password_changed = isinstance(password, str) and password.strip() != ''
    if password_changed and len(password.strip()) < 6:
        return Response({'detail': 'Mật khẩu phải có độ dài tối thiểu 6 ký tự.'}, status=status.HTTP_400_BAD_REQUEST)

    if (password_changed or email_changed) and user.has_usable_password():
        current_password = data.get('current_password', '')
        if not isinstance(current_password, str) or not current_password or not user.check_password(current_password):
            return Response(
                {'detail': 'Mật khẩu hiện tại không chính xác hoặc bị thiếu.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

    if 'name' in data and data['name']:
        user.first_name = _sanitize_text(data['name'], 80)
    if clean_email is not None:
        if not user.is_superuser:
            user.username = clean_email
        user.email = clean_email
    if password_changed:
        user.set_password(password)

    user.save()

    profile, _ = UserProfile.objects.get_or_create(user=user)
    if password_changed:
        now = timezone.now()
        profile.token_version = int(profile.token_version or 1) + 1
        profile.password_changed_at = now
        profile.must_change_password = False
        profile.session_revoked_at = now
        profile.save(update_fields=['token_version', 'password_changed_at', 'must_change_password', 'session_revoked_at'])
        user.profile = profile
        sync_user_sec_cache(user, profile)
    avatar_action = data.get('avatar_action')
    if avatar_action == 'restore':
        if profile.previous_avatar_url:
            old_av = profile.previous_avatar_url
            profile.previous_avatar_url = profile.avatar_url or ''
            profile.avatar_url = old_av
            profile.save()
    elif avatar_action == 'reset_default':
        if profile.avatar_url:
            profile.previous_avatar_url = profile.avatar_url
        profile.avatar_url = ''
        profile.save()
    elif 'avatar_url' in data:
        avatar = _sanitize_text(data['avatar_url'], 500)
        if (avatar.startswith(('http://', 'https://', '/')) or avatar.startswith('data:image/')) and not avatar.lower().startswith('data:image/svg'):
            if profile.avatar_url and profile.avatar_url != avatar:
                profile.previous_avatar_url = profile.avatar_url
            profile.avatar_url = avatar
            profile.save()

    user.profile = profile
    serializer = UserSerializerWithToken(user, many=False)
    return Response(serializer.data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def uploadUserAvatarView(request):
    """Khóa tải lên hình ảnh Avatar người dùng lên ổ đĩa máy chủ."""
    return Response(
        {
            'detail': 'Chức năng tải ảnh đại diện lên máy chủ đã ngừng hoạt động để tối ưu dung lượng. Vui lòng chọn avatar mẫu có sẵn hoặc cập nhật bằng URL ảnh ngoài.'
        },
        status=status.HTTP_403_FORBIDDEN
    )



@api_view(['GET'])
@permission_classes([IsAuthenticated])
def getUserProfile(request):
    user = request.user
    serializer = UserSerializer(user, many=False)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def getUserDashboard(request):
    """Giải phẫu Khu vực User Profile (/profile): Overview, Bookmarks, History, Comments."""
    user = request.user
    profile, _ = UserProfile.objects.get_or_create(
        user=user,
        defaults={
            'role': 'superadmin' if user.is_staff or user.is_superuser else 'user',
            'tier': 'vip' if user.is_staff else 'free',
        }
    )
    ensure_vip_status_fresh(profile)

    # 1. Bookmarks (Tủ phim - nạp 24 mục mới nhất cho trang tổng quan)
    bookmarks_qs = Bookmark.objects.filter(user=user).select_related('movie').order_by('-createdAt')[:24]
    bookmarks_data = []
    for b in bookmarks_qs:
        m = b.movie
        if not m:
            continue
        bookmarks_data.append({
            '_id': str(b._id),
            'movie_id': str(m._id),
            'movie_slug': m.slug or str(m._id),
            'name': m.name,
            'origin_name': m.origin_name or '',
            'poster_url': _safe_movie_poster(m),
            'genres': m.genres or '',
            'isMovie': m.isMovie,
            'rating': str(m.rating or '5.0'),
            'quality_status': m.quality_status or 'Full HD',
            'year': m.year or (m.releasedAt.year if m.releasedAt else 2026),
            'createdAt': b.createdAt,
        })

    # 2. Watch History (Lịch sử xem - nạp 24 mục mới nhất cho trang tổng quan)
    history_qs = WatchHistory.objects.filter(user=user).select_related('movie').order_by('-updatedAt')[:24]
    history_data = []
    for h in history_qs:
        m = h.movie
        if not m:
            continue
        history_data.append({
            '_id': str(h._id),
            'movie_id': str(m._id),
            'movie_slug': m.slug or str(m._id),
            'movie_name': m.name,
            'poster_url': _safe_movie_poster(m),
            'isMovie': m.isMovie,
            'episode_number': h.episode_number,
            'current_time': round(h.current_time, 1),
            'duration': round(h.duration, 1),
            'updatedAt': h.updatedAt,
        })

    # 3. My Comments (Quản lý bình luận của tôi - nạp 24 mục mới nhất)
    comments_qs = Review.objects.filter(user=user).select_related('movie').order_by('-createdAt')[:24]
    comments_data = []
    for c in comments_qs:
        m = c.movie
        comments_data.append({
            '_id': str(c._id),
            'movie_id': str(m._id) if m else '',
            'movie_slug': (m.slug or str(m._id)) if m else '',
            'movie_name': m.name if m else 'Phim đã xóa',
            'poster_url': _safe_movie_poster(m),
            'rating': c.rating,
            'comment': c.comment or '',
            'createdAt': c.createdAt,
        })

    return Response({
        'user': UserSerializer(user).data,
        'bookmarks': bookmarks_data,
        'history': history_data,
        'comments': comments_data,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def getUserWatchHistory(request):
    """Lấy danh sách lịch sử xem phim của người dùng có phân trang chuẩn OTT."""
    user = request.user
    try:
        page = max(1, int(request.query_params.get('page', 1)))
    except (ValueError, TypeError):
        page = 1
    try:
        page_size = min(50, max(5, int(request.query_params.get('page_size', 20))))
    except (ValueError, TypeError):
        page_size = 20

    history_qs = (
        WatchHistory.objects.filter(user=user)
        .select_related('movie')
        .order_by('-updatedAt')
    )
    total_count = history_qs.count()
    start = (page - 1) * page_size
    end = start + page_size
    page_items = history_qs[start:end]

    history_data = []
    for h in page_items:
        m = h.movie
        if not m:
            continue
        history_data.append({
            '_id': str(h._id),
            'movie_id': str(m._id),
            'movie_slug': m.slug or str(m._id),
            'movie_name': m.name,
            'poster_url': _safe_movie_poster(m),
            'isMovie': m.isMovie,
            'episode_number': h.episode_number,
            'current_time': round(h.current_time, 1),
            'duration': round(h.duration, 1),
            'updatedAt': h.updatedAt,
        })

    return Response({
        'history': history_data,
        'page': page,
        'page_size': page_size,
        'total': total_count,
        'total_pages': (total_count + page_size - 1) // page_size if total_count > 0 else 1,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def getUserBookmarks(request):
    """Lấy danh sách Tủ phim (Bookmarks) của người dùng có phân trang chuẩn OTT."""
    user = request.user
    try:
        page = max(1, int(request.query_params.get('page', 1)))
    except (ValueError, TypeError):
        page = 1
    try:
        page_size = min(50, max(5, int(request.query_params.get('page_size', 20))))
    except (ValueError, TypeError):
        page_size = 20

    bookmarks_qs = (
        Bookmark.objects.filter(user=user)
        .select_related('movie')
        .order_by('-createdAt')
    )
    total_count = bookmarks_qs.count()
    start = (page - 1) * page_size
    end = start + page_size
    page_items = bookmarks_qs[start:end]

    bookmarks_data = []
    for b in page_items:
        m = b.movie
        if not m:
            continue
        bookmarks_data.append({
            '_id': str(b._id),
            'movie_id': str(m._id),
            'movie_slug': m.slug or str(m._id),
            'name': m.name,
            'origin_name': m.origin_name or '',
            'poster_url': _safe_movie_poster(m),
            'genres': m.genres or '',
            'isMovie': m.isMovie,
            'rating': str(m.rating or '5.0'),
            'quality_status': m.quality_status or 'Full HD',
            'year': m.year or (m.releasedAt.year if m.releasedAt else 2026),
            'createdAt': b.createdAt,
        })

    return Response({
        'bookmarks': bookmarks_data,
        'page': page,
        'page_size': page_size,
        'total': total_count,
        'total_pages': (total_count + page_size - 1) // page_size if total_count > 0 else 1,
    })


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def toggleMovieBookmark(request, movie_pk):
    """Lưu hoặc bỏ lưu phim vào Tủ phim (Bookmark) của người dùng."""
    movie = find_movie_by_id_or_slug(movie_pk)
    if not movie:
        return Response({'detail': 'Không tìm thấy phim'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        exists = Bookmark.objects.filter(user=request.user, movie=movie).exists()
        return Response({'bookmarked': exists})

    with transaction.atomic():
        deleted_count, _ = Bookmark.objects.filter(user=request.user, movie=movie).delete()
        if deleted_count == 0:
            Bookmark.objects.get_or_create(user=request.user, movie=movie)
            return Response({'bookmarked': True, 'detail': 'Đã lưu vào Tủ phim yêu thích'})
        return Response({'bookmarked': False, 'detail': 'Đã xóa khỏi Tủ phim'})


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def deleteWatchHistoryItem(request, history_pk):
    """Xóa một mục phim/tập cụ thể khỏi lịch sử xem của người dùng."""
    try:
        clean_pk = str(history_pk).strip()
        history = None
        if len(clean_pk) in (32, 36):
            try:
                uid = uuid.UUID(clean_pk)
                history = WatchHistory.objects.filter(_id=uid, user=request.user).first()
            except Exception:
                pass
        if not history:
            history = WatchHistory.objects.filter(_id=clean_pk, user=request.user).first()

        if not history:
            return Response({'detail': 'Không tìm thấy mục lịch sử xem'}, status=status.HTTP_404_NOT_FOUND)

        history.delete()
        return Response({'detail': 'Đã xóa phim khỏi lịch sử xem'})
    except Exception as e:
        logging.warning("Failed deleting watch history item %s: %s", history_pk, e)
        return Response({'detail': 'Không thể xóa mục lịch sử xem.'}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def clearAllWatchHistory(request):
    """Xóa toàn bộ lịch sử xem của người dùng."""
    count, _ = WatchHistory.objects.filter(user=request.user).delete()
    return Response({'detail': f'Đã xóa sạch toàn bộ lịch sử xem ({count} mục)'})


def _apply_comment_moderation(raw_comment: str):
    """Kiểm tra từ cấm trong SystemSetting (comment_bad_keywords, comment_auto_hide)."""
    DEFAULT_BAD_KWS = [
        'cược', 'casino', 'thabet', 'kubet', 'nhà cái', 'lô đề', 'kèo nhà cái',
        'đụ', 'lồn', 'buồi', 'fuck', 'sex', 'phim sex', 'gái gọi'
    ]
    s_map = dict(
        SystemSetting.objects.filter(
            key__in=['comment_bad_keywords', 'comment_auto_hide']
        ).values_list('key', 'value')
    )
    raw_kws = s_map.get('comment_bad_keywords')
    if raw_kws is not None and str(raw_kws).strip():
        keywords = [k.strip().lower() for k in str(raw_kws).split(',') if k.strip()]
    else:
        keywords = DEFAULT_BAD_KWS

    auto_hide_raw = s_map.get('comment_auto_hide')
    auto_hide = str(auto_hide_raw).strip().lower() != 'false' if auto_hide_raw is not None else True

    comment_text = raw_comment or ''
    # Chặn chèn link cờ bạc, Zalo, Telegram, rút gọn link
    spam_link_pattern = re.compile(
        r'(?:https?://|t\.me/|zalo\.me/|bit\.ly/|tinyurl\.com/|wa\.me/|[a-z0-9-]+\.(?:bet|top|vip|pro|cc|fun|club|link|win|online))\S*',
        re.IGNORECASE
    )
    if spam_link_pattern.search(comment_text):
        return comment_text, True, True, "Chứa liên kết quảng cáo hoặc cờ bạc"

    lower_comment = comment_text.lower()
    matched = [kw for kw in keywords if kw and kw in lower_comment]
    if not matched:
        return comment_text, False, False, None

    reason = f"Chứa từ khóa vi phạm: {', '.join(matched[:5])}"
    if auto_hide:
        return comment_text, True, True, reason

    masked_text = comment_text
    for kw in matched:
        masked_text = re.sub(re.escape(kw), '***', masked_text, flags=re.IGNORECASE)
    return masked_text, False, True, reason


@api_view(['PUT', 'DELETE'])
@permission_classes([IsAuthenticated])
def manageMyComment(request, review_pk):
    """Cho phép user sửa hoặc xóa bình luận của chính mình trong trang /profile."""
    try:
        review = Review.objects.get(_id=review_pk, user=request.user)
    except Review.DoesNotExist:
        return Response({'detail': 'Không tìm thấy bình luận'}, status=status.HTTP_404_NOT_FOUND)

    movie = review.movie

    if request.method == 'DELETE':
        with transaction.atomic():
            review.delete()
            if movie:
                agg = movie.review_set.filter(is_hidden=False, rating__isnull=False).aggregate(avg=Avg('rating'), cnt=Count('_id'))
                movie.numReviews = agg['cnt'] or 0
                movie.rating = round(float(agg['avg'] or 0.0), 1)
                movie.save(update_fields=['numReviews', 'rating'])
        if movie:
            invalidate_movie_caches(movie_id=str(movie._id), slug=movie.slug, bump_catalog=False)
        return Response({'detail': 'Đã xóa bình luận của bạn'})

    # PUT: Update comment / rating
    data = request.data
    parsed_rating = None
    if 'rating' in data and data['rating'] is not None:
        try:
            parsed_rating = int(data['rating'])
        except (TypeError, ValueError):
            return Response({'detail': 'Điểm đánh giá (rating) không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        if 'comment' in data:
            clean_comment = _sanitize_text(data['comment'], 1000)
            mod_comment, is_hidden, is_flagged, flagged_reason = _apply_comment_moderation(clean_comment)
            review.comment = mod_comment
            review.is_hidden = is_hidden
            review.is_flagged = is_flagged
            review.flagged_reason = flagged_reason
        if parsed_rating is not None and parsed_rating > 0:
            review.rating = max(1, min(5, parsed_rating))
        review.save()

        if movie:
            agg = movie.review_set.filter(is_hidden=False, rating__isnull=False).aggregate(avg=Avg('rating'), cnt=Count('_id'))
            movie.numReviews = agg['cnt'] or 0
            movie.rating = round(float(agg['avg'] or 0.0), 1)
            movie.save(update_fields=['numReviews', 'rating'])

    if movie:
        invalidate_movie_caches(movie_id=str(movie._id), slug=movie.slug, bump_catalog=False)

    return Response({'detail': 'Đã cập nhật bình luận thành công'})


def _check_admin(request):
    """Xác thực quyền quản trị viên kèm kiểm tra thu hồi phiên (revoked_user_{id} & session_revoked_at)."""
    from core.views.admin_suite_views import _get_authenticated_admin
    auth_admin = _get_authenticated_admin(request)
    if auth_admin:
        return auth_admin
    user = getattr(request, 'user', None)
    if user and getattr(user, 'is_authenticated', False) and (user.is_staff or user.is_superuser):
        if is_user_session_revoked(user, getattr(request, 'auth', None)):
            return None
        return user
    return None


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getUsers(request):
    """Lấy danh sách người dùng có phân trang và sắp xếp an toàn."""
    if not _check_admin(request):
        return Response({'detail': 'Phiên đăng nhập quản trị không hợp lệ hoặc đã bị thu hồi.'}, status=status.HTTP_401_UNAUTHORIZED)
    page = request.query_params.get('page', 1)
    keyword = (request.query_params.get('keyword') or '').strip()
    users_qs = User.objects.all().select_related('profile').order_by('-date_joined')
    if keyword:
        users_qs = users_qs.filter(
            Q(username__icontains=keyword) | Q(email__icontains=keyword) | Q(first_name__icontains=keyword)
        )
    paginator = Paginator(users_qs, 25)
    try:
        users = paginator.page(page)
    except (PageNotAnInteger, EmptyPage):
        users = paginator.page(1)
        page = 1
    serializer = UserSerializer(users, many=True)
    return Response({
        'users': serializer.data,
        'page': int(page),
        'pages': paginator.num_pages,
        'total': paginator.count,
    })


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getUserById(request, pk):
    if not _check_admin(request):
        return Response({'detail': 'Phiên đăng nhập quản trị không hợp lệ hoặc đã bị thu hồi.'}, status=status.HTTP_401_UNAUTHORIZED)
    try:
        user = User.objects.select_related('profile').get(id=pk)
    except (User.DoesNotExist, ValueError):
        return Response({'detail': 'Người dùng không tồn tại'}, status=status.HTTP_404_NOT_FOUND)
    serializer = UserSerializer(user, many=False)
    return Response(serializer.data)


def _is_superadmin(user) -> bool:
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    prof = getattr(user, 'profile', None)
    return bool(prof and prof.role == 'superadmin')


@api_view(['PUT'])
@permission_classes([IsSuperAdmin])
def updateUser(request, pk):
    admin = _check_admin(request)
    if not admin:
        return Response({'detail': 'Phiên đăng nhập quản trị không hợp lệ hoặc đã bị thu hồi.'}, status=status.HTTP_401_UNAUTHORIZED)
    if not _is_superadmin(admin):
        return Response(
            {'detail': 'Chỉ Super Admin mới có quyền cập nhật tài khoản người dùng!'},
            status=status.HTTP_403_FORBIDDEN
        )
    try:
        user = User.objects.get(id=pk)
    except (User.DoesNotExist, ValueError):
        return Response({'detail': 'Người dùng không tồn tại'}, status=status.HTTP_404_NOT_FOUND)

    data = request.data

    if 'name' in data:
        user.first_name = _sanitize_text(data['name'], 80)
    if 'email' in data:
        clean_email = _sanitize_text(data['email'], 120).lower()
        if not clean_email or '@' not in clean_email:
            return Response({'detail': 'Vui lòng cung cấp địa chỉ email hợp lệ!'}, status=status.HTTP_400_BAD_REQUEST)
        if User.objects.filter(email__iexact=clean_email).exclude(id=user.id).exists() or User.objects.filter(username__iexact=clean_email).exclude(id=user.id).exists():
            return Response({'detail': 'Email này đã được sử dụng bởi tài khoản khác!'}, status=status.HTTP_400_BAD_REQUEST)
        if not user.is_superuser:
            user.username = clean_email
        user.email = clean_email
    if 'isAdmin' in data:
        if user.id == admin.id and not bool(data['isAdmin']):
            return Response(
                {'detail': 'Không thể tự hủy quyền Quản trị viên của chính mình!'},
                status=status.HTTP_400_BAD_REQUEST
            )
        user.is_staff = bool(data['isAdmin'])

    user.save()

    serializer = UserSerializer(user, many=False)

    return Response(serializer.data)


@api_view(['DELETE'])
@permission_classes([IsSuperAdmin])
def deleteUser(request, pk):
    admin = _check_admin(request)
    if not admin:
        return Response({'detail': 'Phiên đăng nhập quản trị không hợp lệ hoặc đã bị thu hồi.'}, status=status.HTTP_401_UNAUTHORIZED)
    if not _is_superadmin(admin):
        return Response(
            {'detail': 'Chỉ Super Admin mới có quyền xóa tài khoản người dùng!'},
            status=status.HTTP_403_FORBIDDEN
        )
    try:
        userForDeletion = User.objects.get(id=pk)
    except (User.DoesNotExist, ValueError):
        return Response({'detail': 'Người dùng không tồn tại'}, status=status.HTTP_404_NOT_FOUND)
    if userForDeletion.id == admin.id:
        return Response({'detail': 'Không thể tự xóa chính tài khoản của bạn!'}, status=status.HTTP_400_BAD_REQUEST)
    if userForDeletion.is_superuser:
        return Response({'detail': 'Không thể xóa tài khoản Super Admin gốc!'}, status=status.HTTP_400_BAD_REQUEST)
    uid = userForDeletion.id
    revocation_timeout = 86400 * 60
    set_user_revocation_keys(uid, timeout=revocation_timeout)
    from core.services.security import get_security_cache
    sec_cache = get_security_cache()
    for target_cache in (sec_cache, cache):
        if target_cache is None:
            continue
        if target_cache is cache and sec_cache is cache:
            continue
        for key in (f"blacklisted_user_{uid}", f"revoked_user_{uid}"):
            try:
                target_cache.set(key, True, timeout=revocation_timeout)
            except Exception as exc:
                logging.warning("Failed setting deletion revocation key '%s': %s", key, exc)
    userForDeletion.delete()
    return Response('User was deleted')


# ==============================================================================
# HỆ THỐNG GỬI MAIL SMTP & ĐẶT LẠI MẬT KHẨU (MAILJET SMTP / FORGOT PASSWORD)
# ==============================================================================

def send_otp_via_smtp(to_email, subject, text_content, html_content, otp_code):
    """
    Gửi email OTP qua Mailjet SMTP với khả năng tự thích ứng:
    - Máy chủ mặc định: in-v3.mailjet.com
    - Port: 587 (TLS) hoặc cổng tùy chỉnh từ SystemSetting / .env
    - Hỗ trợ đọc cấu hình từ SystemSetting trong cơ sở dữ liệu hoặc biến môi trường
    """
    settings_map = {}
    try:
        settings_map = {s.key: s.value for s in SystemSetting.objects.filter(key__startswith='smtp_')}
    except Exception as e:
        logging.warning(f"Không thể đọc SystemSetting: {e}")

    host = (
        os.getenv('EMAIL_HOST')
        or getattr(settings, 'EMAIL_HOST', '')
        or settings_map.get('smtp_host')
        or 'in-v3.mailjet.com'
    )
    raw_port = (
        os.getenv('EMAIL_PORT')
        or getattr(settings, 'EMAIL_PORT', None)
        or settings_map.get('smtp_port')
        or 587
    )
    try:
        port = int(raw_port)
    except Exception:
        port = 587

    env_user = (os.getenv('EMAIL_HOST_USER') or getattr(settings, 'EMAIL_HOST_USER', '') or '').strip()
    env_pwd = (os.getenv('EMAIL_HOST_PASSWORD') or getattr(settings, 'EMAIL_HOST_PASSWORD', '') or '').strip()
    db_user = (settings_map.get('smtp_user') or '').strip()
    db_pwd = (settings_map.get('smtp_password') or '').strip()

    user = env_user or db_user
    password = env_pwd or db_pwd
    from_email = (
        settings_map.get('smtp_from_email')
        or os.getenv('DEFAULT_FROM_EMAIL')
        or getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@localhost')
    )

    # Danh sách cổng kết nối: ưu tiên cổng được cấu hình (587 TLS)
    ports_to_try = [port]
    if port != 587 and 587 not in ports_to_try:
        ports_to_try.append(587)

    smtp_use_tls = settings_map.get('smtp_use_tls', 'true').lower() in ('true', '1', 'yes')
    passwords = []
    if env_pwd:
        passwords.append(env_pwd)
    if db_pwd and db_pwd not in passwords:
        passwords.append(db_pwd)
    if not passwords:
        passwords = ['']

    last_error = None
    for p in ports_to_try:
        use_ssl = (p == 465)
        use_tls = (p == 587) or (not use_ssl and smtp_use_tls)
        for pwd in passwords:
            try:
                conn = get_connection(
                    backend='django.core.mail.backends.smtp.EmailBackend',
                    host=host,
                    port=p,
                    username=user,
                    password=pwd,
                    use_tls=use_tls,
                    use_ssl=use_ssl,
                    timeout=8,
                )
                msg = EmailMultiAlternatives(
                    subject=subject,
                    body=text_content,
                    from_email=from_email,
                    to=[to_email],
                    connection=conn,
                )
                msg.attach_alternative(html_content, "text/html")
                msg.send(fail_silently=False)
                logging.info(f"[MAILJET_SMTP] Đã gửi OTP thành công tới {to_email} qua {host}:{p}")
                return True, None
            except Exception as ex_pwd:
                last_error = ex_pwd

    logging.warning(f"[MAILJET_SMTP] Gửi email tới {to_email} thất bại: {last_error}")
    return False, str(last_error)


@api_view(['POST'])
@permission_classes([AllowAny])
def forgotPasswordView(request):
    """
    API 1: Yêu cầu đặt lại mật khẩu & Gửi mã OTP
    - Sinh mã OTP 6 chữ số bằng CSPRNG (secrets)
    - Băm mã một chiều (SHA-256) trước khi lưu vào database
    - Rate limit đồng nhất theo IP + SHA-256(email) TRƯỚC khi truy vấn DB (chống User Enumeration tuyệt đối)
    """
    data = request.data
    raw_email = _sanitize_text(data.get('email', ''), 120).lower().strip()

    if not raw_email or '@' not in raw_email:
        return Response(
            {'detail': 'Vui lòng cung cấp địa chỉ email hợp lệ.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # 1. Chống Spam & User Enumeration: Rate-limit đồng nhất theo (client_ip, hash(email)) TRƯỚC truy vấn DB
    client_ip = get_client_ip(request)
    email_hash = hashlib.sha256(raw_email.encode('utf-8')).hexdigest()[:32]
    rl_key = f"forgot_pwd_rl:{client_ip}:{email_hash}"
    if not cache.add(rl_key, '1', timeout=60):
        return Response(
            {'detail': 'Bạn vừa yêu cầu mã xác thực. Vui lòng đợi 60 giây trước khi yêu cầu gửi lại.'},
            status=status.HTTP_429_TOO_MANY_REQUESTS
        )

    # 2. Tìm người dùng theo email hoặc username
    user = User.objects.filter(email__iexact=raw_email).first()
    if not user:
        user = User.objects.filter(username__iexact=raw_email).first()

    # 3. Chống dò tìm tài khoản (Prevent User Enumeration):
    # Dù email có tồn tại hay không, luôn trả về cùng một thông báo thành công
    neutral_message = 'Nếu email tồn tại trong hệ thống, mã xác thực (OTP) 6 chữ số đã được gửi tới hộp thư của bạn.'

    if not user:
        return Response({'detail': neutral_message}, status=status.HTTP_200_OK)

    # 4. Sinh mã OTP 6 chữ số ngẫu nhiên an toàn bằng CSPRNG (secrets.randbelow)
    otp = str(secrets.randbelow(900000) + 100000)  # Tạo số từ 100000 đến 999999
    otp_hash = hashlib.sha256(otp.encode('utf-8')).hexdigest()
    expires_at = timezone.now() + timedelta(minutes=10)

    # 5. Xóa các yêu cầu cũ của user này và lưu bản ghi mới
    PasswordReset.objects.filter(user=user).delete()
    PasswordReset.objects.create(
        user=user,
        email=user.email or raw_email,
        otp_hash=otp_hash,
        attempts=0,
        expires_at=expires_at
    )

    # 6. Gửi Email chứa mã OTP cho người dùng
    subject = "Mã xác thực đặt lại mật khẩu của bạn - MeoPhim"
    display_name = user.first_name or user.username
    safe_html_name = html.escape(str(display_name), quote=True)
    text_content = f"Xin chào {display_name},\n\nMã xác thực OTP đặt lại mật khẩu của bạn là: {otp}\nMã này có hiệu lực trong 10 phút. Tuyệt đối không chia sẻ mã này cho bất kỳ ai."
    
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
    </head>
    <body style="margin: 0; padding: 0; background-color: #0b0d14; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;">
        <table width="100%" border="0" cellspacing="0" cellpadding="0" style="background-color: #0b0d14; padding: 40px 15px;">
            <tr>
                <td align="center">
                    <table width="100%" max-width="560" border="0" cellspacing="0" cellpadding="0" style="max-width: 560px; background-color: #111522; border-radius: 24px; border: 1px solid rgba(245, 158, 11, 0.35); overflow: hidden; box-shadow: 0 20px 40px rgba(0, 0, 0, 0.8);">
                        <!-- Header MeoPhim -->
                        <tr>
                            <td align="center" style="padding: 35px 30px 20px 30px; border-bottom: 1px solid rgba(255, 255, 255, 0.08);">
                                <div style="display: inline-block; width: 56px; height: 56px; line-height: 56px; border-radius: 16px; background: linear-gradient(135deg, #fbbf24 0%, #d97706 100%); color: #0b0d14; font-size: 28px; text-align: center; box-shadow: 0 8px 16px rgba(245, 158, 11, 0.3);">
                                    🐱
                                </div>
                                <h1 style="color: #ffffff; font-size: 24px; font-weight: 900; margin: 15px 0 5px 0; letter-spacing: 1.5px; text-transform: uppercase;">MEOPHIM</h1>
                                <p style="color: #fbbf24; font-size: 12px; font-weight: 700; margin: 0; letter-spacing: 1px; text-transform: uppercase;">Xem Phim HD Vietsub Miễn Phí Tốc Độ Cao</p>
                            </td>
                        </tr>

                        <!-- Body Nội Dung -->
                        <tr>
                            <td style="padding: 35px 30px;">
                                <h2 style="color: #ffffff; font-size: 19px; font-weight: 800; margin: 0 0 15px 0;">Yêu cầu đặt lại mật khẩu</h2>
                                <p style="color: #cbd5e1; font-size: 14px; line-height: 1.6; margin: 0 0 20px 0;">
                                    Xin chào <strong style="color: #ffffff;">{safe_html_name}</strong>, chúng tôi đã nhận được yêu cầu cấp lại mật khẩu cho tài khoản MeoPhim của bạn.
                                </p>

                                <p style="color: #94a3b8; font-size: 13px; margin: 0 0 10px 0;">Mã xác thực một lần (OTP) của bạn là:</p>
                                
                                <!-- Khung OTP Nổi Bật -->
                                <table width="100%" border="0" cellspacing="0" cellpadding="0" style="margin: 20px 0;">
                                    <tr>
                                        <td align="center">
                                            <div style="display: inline-block; background-color: #05070c; border: 2px dashed #f59e0b; border-radius: 16px; padding: 18px 36px; text-align: center;">
                                                <span style="font-family: 'Courier New', Courier, monospace; color: #fbbf24; font-size: 36px; font-weight: 900; letter-spacing: 10px; display: block;">
                                                    {otp}
                                                </span>
                                            </div>
                                        </td>
                                    </tr>
                                </table>

                                <div style="background-color: rgba(244, 63, 94, 0.1); border-left: 4px solid #f43f5e; padding: 12px 15px; border-radius: 8px; margin: 25px 0 15px 0;">
                                    <p style="color: #fca5a5; font-size: 12px; font-weight: 700; margin: 0; line-height: 1.5;">
                                        ⏱ Mã xác thực có hiệu lực trong vòng <strong>10 phút</strong>. Tuyệt đối KHÔNG chia sẻ mã này cho bất kỳ ai!
                                    </p>
                                </div>

                                <p style="color: #64748b; font-size: 12px; line-height: 1.5; margin: 0;">
                                    Nếu bạn không thực hiện yêu cầu này, vui lòng bỏ qua email. Mật khẩu hiện tại của bạn vẫn được bảo vệ an toàn.
                                </p>
                            </td>
                        </tr>

                        <!-- Footer -->
                        <tr>
                            <td align="center" style="padding: 20px 30px; background-color: #0d101b; border-top: 1px solid rgba(255, 255, 255, 0.05); color: #64748b; font-size: 11px;">
                                &copy; 2026 MeoPhim Enterprise. Tất cả các quyền được bảo lưu.
                            </td>
                        </tr>
                    </table>
                </td>
            </tr>
        </table>
    </body>
    </html>
    """

    # 6. Gửi Email OTP qua Mailjet SMTP
    email_sent, smtp_err = send_otp_via_smtp(user.email or raw_email, subject, text_content, html_content, otp)

    resp_data = {'detail': neutral_message}
    if not email_sent:
        logging.warning(f"Mailjet SMTP dispatch error for {raw_email}: {smtp_err}")

    return Response(resp_data, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def resetPasswordView(request):
    """
    API 2: Xác thực mã OTP & Cập nhật mật khẩu mới
    - Kiểm tra thời hạn hiệu lực (10 phút)
    - Chống Brute-force: Tối đa 5 lần nhập sai
    - Cập nhật mật khẩu băm bảo mật (make_password)
    - Xóa mã OTP và thu hồi phiên đăng nhập cũ
    """
    data = request.data
    raw_email = _sanitize_text(data.get('email', ''), 120).lower().strip()
    otp = str(data.get('otp', '')).strip()
    new_password = str(data.get('new_password', '')).strip()

    if not raw_email or not otp or not new_password:
        return Response(
            {'detail': 'Vui lòng cung cấp đầy đủ email, mã xác thực OTP và mật khẩu mới.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if len(new_password) < 6:
        return Response(
            {'detail': 'Mật khẩu mới phải có độ dài tối thiểu 6 ký tự.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    user = User.objects.filter(email__iexact=raw_email).first()
    if not user:
        user = User.objects.filter(username__iexact=raw_email).first()

    if not user:
        return Response(
            {'detail': 'Yêu cầu không hợp lệ hoặc tài khoản không tồn tại.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    with transaction.atomic():
        reset_record = PasswordReset.objects.select_for_update().filter(user=user).order_by('-created_at').first()

        # 1. Kiểm tra tồn tại và thời gian hết hạn (10 phút)
        if not reset_record or timezone.now() > reset_record.expires_at:
            if reset_record:
                reset_record.delete()
            return Response(
                {'detail': 'Mã xác thực không tồn tại hoặc đã hết hiệu lực (chỉ có hiệu lực trong 10 phút). Vui lòng yêu cầu mã mới.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 2. Chống Brute-force: Kiểm tra số lần nhập sai (tối đa 5 lần)
        if reset_record.attempts >= 5:
            reset_record.delete()
            return Response(
                {'detail': 'Bạn đã nhập sai mã xác thực quá 5 lần quy định. Mã này đã bị hủy bỏ vì lý do an toàn. Vui lòng gửi lại yêu cầu.'},
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )

        # 3. Đối chiếu mã OTP (Constant-time SHA-256 hash comparison chống Timing Attack)
        incoming_hash = hashlib.sha256(otp.encode('utf-8')).hexdigest()
        if not secrets.compare_digest(incoming_hash, reset_record.otp_hash):
            reset_record.attempts += 1
            reset_record.save(update_fields=['attempts'])
            remaining = max(0, 5 - reset_record.attempts)
            return Response(
                {'detail': f'Mã xác thực OTP không chính xác! Bạn còn {remaining} lần thử trước khi mã bị khóa vĩnh viễn.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 4. Cập nhật mật khẩu mới và thu hồi phiên đăng nhập cũ
        user.set_password(new_password)
        user.save()

        profile, _ = UserProfile.objects.select_for_update().get_or_create(user=user)
        now = timezone.now()
        profile.token_version = int(profile.token_version or 1) + 1
        profile.password_changed_at = now
        profile.must_change_password = False
        profile.session_revoked_at = now
        profile.save(update_fields=['token_version', 'password_changed_at', 'must_change_password', 'session_revoked_at'])
        set_user_revocation_keys(user.id)
        sync_user_sec_cache(user, profile)
        clear_user_online_status(user.id)

        # 5. Xóa ngay mã OTP vừa sử dụng
        reset_record.delete()

    return Response(
        {'detail': 'Đặt lại mật khẩu thành công! Bạn có thể đăng nhập ngay với mật khẩu mới.'},
        status=status.HTTP_200_OK
    )


@api_view(['GET'])
@permission_classes([AllowAny])
def verifyUserSession(request):
    """
    Kiểm tra tính hợp lệ tức thì của phiên đăng nhập (Instant User Termination & Session Revocation).
    Nếu tài khoản bị xóa, bị cấm hoặc bị Admin thu hồi phiên, trả về 401 để Client tự động logout.
    """
    auth = CookieJWTAuthentication()
    try:
        res = auth.authenticate(request)
        if res is None:
            return Response({'valid': False, 'code': 'invalid_token', 'detail': 'Phiên đăng nhập không hợp lệ.'}, status=status.HTTP_401_UNAUTHORIZED)

        user, token = res
        if not user or not user.is_active:
            return Response({'valid': False, 'code': 'account_terminated', 'detail': 'Tài khoản không tồn tại hoặc đã bị vô hiệu hóa.'}, status=status.HTTP_401_UNAUTHORIZED)

        from core.services.security import get_security_cache
        sec_cache = get_security_cache()
        if (
            sec_cache.get(f"revoked_user_{user.id}")
            or sec_cache.get(f"blacklisted_user_{user.id}")
            or cache.get(f"revoked_user_{user.id}")
            or cache.get(f"blacklisted_user_{user.id}")
        ):
            return Response({'valid': False, 'code': 'token_revoked', 'detail': 'Phiên làm việc đã bị quản trị viên thu hồi.'}, status=status.HTTP_401_UNAUTHORIZED)

        from core.services.account_code import ensure_valid_random_account_code
        prof, _ = UserProfile.objects.get_or_create(
            user=user,
            defaults={
                'role': 'superadmin' if user.is_staff or user.is_superuser else 'user',
                'tier': 'vip' if user.is_staff else 'free',
            },
        )
        if prof:
            if prof.is_banned:
                return Response({'valid': False, 'code': 'account_banned', 'detail': f"Tài khoản đã bị cấm: {prof.ban_reason or 'Vi phạm quy định'}"}, status=status.HTTP_401_UNAUTHORIZED)

            if is_user_session_revoked(user, token):
                return Response({'valid': False, 'code': 'token_revoked', 'detail': 'Phiên đăng nhập đã hết hạn hoặc bị thu hồi.'}, status=status.HTTP_401_UNAUTHORIZED)

        record_user_activity_metadata(user, request=request, persist_db=False)
        acc_code = ensure_valid_random_account_code(prof) if prof else ''
        return Response({
            'valid': True,
            'user_id': user.id,
            'username': user.username,
            'name': user.first_name or user.username,
            'role': prof.role if prof else 'user',
            'tier': prof.tier if prof else 'free',
            'account_code': acc_code,
            'must_change_password': bool(prof.must_change_password) if prof else False,
        })
    except Exception as e:
        logging.warning("Session verification error: %s", e)
        return Response({'valid': False, 'code': 'auth_error', 'detail': 'Phiên đăng nhập không hợp lệ.'}, status=status.HTTP_401_UNAUTHORIZED)


# ==============================================================================
# HỆ THỐNG VÍ TOKEN & MUA GÓI VIP (WALLET & VIP SUBSCRIPTION)
# ==============================================================================

DEFAULT_VIP_PACKAGES = [
    {
        'id': 'vip_1m',
        'name': 'Gói VIP 1 Tháng',
        'days': 30,
        'price_tokens': 50,
        'price_vnd': 50000,
        'badge': 'Cơ Bản',
        'features': [
            'Tắt 100% mọi loại quảng cáo (Banner & Video)',
            'Xem phim Full HD không giới hạn',
            'Huy hiệu VIP bên cạnh tài khoản',
        ],
    },
    {
        'id': 'vip_3m',
        'name': 'Gói VIP 3 Tháng',
        'days': 90,
        'price_tokens': 120,
        'price_vnd': 120000,
        'badge': 'Tiết Kiệm 20%',
        'features': [
            'Tiết kiệm 20% so với gia hạn từng tháng',
            'Tắt toàn bộ quảng cáo trọn vẹn 90 ngày',
            'Ưu tiên băng thông máy chủ xem cực mượt',
        ],
    },
    {
        'id': 'vip_1y',
        'name': 'Gói VIP 1 Năm',
        'days': 365,
        'price_tokens': 450,
        'price_vnd': 450000,
        'badge': 'Phổ Biến Nhất',
        'features': [
            'Tiết kiệm 25% chi phí (chỉ 37k/tháng)',
            'Mở khóa toàn bộ đặc quyền VIP cả năm',
            'Hỗ trợ ưu tiên kỹ thuật 24/7',
        ],
    },
    {
        'id': 'vip_life',
        'name': 'Gói VIP Vĩnh Viễn',
        'days': 99999,
        'price_tokens': 999,
        'price_vnd': 999000,
        'badge': 'Đẳng Cấp Nhất',
        'features': [
            'Sở hữu trọn đời không bao giờ hết hạn',
            'Được xem trước các phim chiếu rạp mới nhất',
            'Huy hiệu Vàng VIP Diamond danh giá',
        ],
    },
]


def _sanitize_memo_prefix(raw_prefix: str) -> str:
    """Làm sạch tiền tố nội dung chuyển khoản chuẩn Napas247 (chỉ giữ chữ cái không dấu, số và khoảng trắng)."""
    import unicodedata
    if not raw_prefix:
        return 'MEOPHIM'
    # Chuyển tiếng Việt có dấu thành không dấu
    normalized = unicodedata.normalize('NFKD', str(raw_prefix)).encode('ascii', 'ignore').decode('ascii')
    # Giữ lại chữ, số, khoảng trắng và placeholder {code}
    cleaned = re.sub(r'[^A-Za-z0-9\s\{\}]', ' ', normalized)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned or 'MEOPHIM'


def _build_transfer_memo(memo_prefix: str, code: str) -> str:
    """
    Sinh nội dung chuyển khoản an toàn, ngắn gọn, không lộ email/username của khách
    và tương thích 100% với mọi App Ngân hàng (không chứa @, dấu chấm hay ký tự đặc biệt).
    """
    safe_prefix = _sanitize_memo_prefix(memo_prefix)
    if '{code}' in safe_prefix.lower():
        pattern = re.compile(re.escape('{code}'), re.IGNORECASE)
        memo = pattern.sub(code, safe_prefix)
    else:
        memo = f"{safe_prefix} {code}".strip()
    # Đảm bảo chỉ còn chữ cái in hoa, chữ số và khoảng trắng
    memo = re.sub(r'[^A-Za-z0-9\s]', ' ', memo)
    return re.sub(r'\s+', ' ', memo).strip().upper()


def _get_bank_config():
    """Lấy cấu hình tài khoản ngân hàng, mã QR và cú pháp nội dung chuyển khoản nạp token."""
    keys = [
        'deposit_enabled',
        'token_deposit_master_enabled',
        'bank_qr_mode',
        'bank_code',
        'bank_name',
        'bank_account',
        'bank_holder',
        'bank_custom_qr_url',
        'bank_memo_prefix',
        'bank_note',
        'token_rate_vnd',
        'crypto_deposit_enabled',
        'crypto_wallet_address',
        'crypto_network',
        'crypto_qr_image',
        'crypto_rate_usdt',
        'crypto_instructions',
    ]
    settings_map = {
        s.key: s.value
        for s in SystemSetting.objects.filter(key__in=keys)
    }

    master_val = str(settings_map.get('token_deposit_master_enabled', 'true')).strip().lower()
    deposit_val = str(settings_map.get('deposit_enabled', 'true')).strip().lower()
    master_deposit_enabled = master_val not in ('false', '0', 'no', 'off')
    deposit_enabled = master_deposit_enabled and (deposit_val not in ('false', '0', 'no', 'off'))

    qr_mode = (settings_map.get('bank_qr_mode') or 'vietqr').strip().lower()
    if qr_mode not in ('vietqr', 'custom'):
        qr_mode = 'vietqr'

    bank_code = (settings_map.get('bank_code') or 'MB').strip().upper()
    bank_name = (settings_map.get('bank_name') or 'MBBank (Quân Đội)').strip()
    account_number = (settings_map.get('bank_account') or '').strip()
    account_holder = (settings_map.get('bank_holder') or '').strip().upper()
    custom_qr_url = (settings_map.get('bank_custom_qr_url') or '').strip()
    memo_prefix = (settings_map.get('bank_memo_prefix') or 'MEOPHIM').strip()
    bank_note = (
        settings_map.get('bank_note')
        or 'Vui lòng điền chính xác Nội dung chuyển khoản ở trên để hệ thống tự động cộng Token vào tài khoản của bạn ngay khi nhận được tiền.'
    ).strip()

    rate_raw = str(settings_map.get('token_rate_vnd') or '1000').strip()
    rate_vnd = int(rate_raw) if rate_raw.isdigit() and int(rate_raw) > 0 else 1000

    # Cấu hình Cổng ví Crypto (Trust Wallet / USDT BEP20 - TRC20)
    crypto_enabled_raw = str(settings_map.get('crypto_deposit_enabled', 'true')).strip().lower()
    crypto_enabled = master_deposit_enabled and (crypto_enabled_raw not in ('false', '0', 'no', 'off'))
    crypto_wallet_address = (settings_map.get('crypto_wallet_address') or '').strip()
    crypto_network = (settings_map.get('crypto_network') or 'USDT (BEP-20)').strip()
    crypto_qr_image = (settings_map.get('crypto_qr_image') or '').strip()
    crypto_rate_raw = str(settings_map.get('crypto_rate_usdt') or '25').strip()
    crypto_rate_usdt = int(crypto_rate_raw) if crypto_rate_raw.isdigit() and int(crypto_rate_raw) > 0 else 25
    crypto_instructions = (
        settings_map.get('crypto_instructions')
        or 'Vui lòng chuyển USDT theo đúng Mạng Lưới hiển thị ở trên. Sau khi hoàn tất giao dịch trên Trust Wallet/ví Crypto, hãy dán Mã giao dịch (TXID) vào bên dưới để Admin kiểm tra và cộng Token.'
    ).strip()

    return {
        'deposit_enabled': deposit_enabled,
        'token_deposit_master_enabled': master_deposit_enabled,
        'qr_mode': qr_mode,
        'bank_code': bank_code,
        'bank_name': bank_name,
        'account_number': account_number,
        'account_holder': account_holder,
        'custom_qr_url': custom_qr_url,
        'memo_prefix': memo_prefix,
        'sample_memo': _build_transfer_memo(memo_prefix, 'TP888999'),
        'bank_note': bank_note,
        'rate_vnd_per_token': rate_vnd,
        'crypto_info': {
            'enabled': crypto_enabled,
            'wallet_address': crypto_wallet_address,
            'network': crypto_network,
            'qr_image': crypto_qr_image,
            'rate_usdt_to_token': crypto_rate_usdt,
            'instructions': crypto_instructions,
        },
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def getUserWalletView(request):
    """Lấy số dư token, trạng thái VIP, thông tin ngân hàng và danh sách gói VIP."""
    user = request.user
    profile, _ = UserProfile.objects.get_or_create(user=user)
    ensure_vip_status_fresh(profile)
    bank_info = _get_bank_config()

    # Nếu cổng nạp đang tắt, ẩn thông tin STK nhạy cảm khỏi payload trả về cho client
    public_bank_info = dict(bank_info)
    if not bank_info.get('deposit_enabled', True):
        public_bank_info['account_number'] = ''
        public_bank_info['account_holder'] = ''
        public_bank_info['custom_qr_url'] = ''

    orders = TokenDepositOrder.objects.filter(user=user).order_by('-createdAt')[:10]
    orders_data = [
        {
            '_id': str(o._id),
            'code': o.code,
            'amount_vnd': o.amount_vnd,
            'amount_crypto': str(o.amount_crypto) if o.amount_crypto is not None else None,
            'crypto_network': o.crypto_network,
            'payment_method': o.payment_method,
            'txid': o.txid,
            'tokens': o.tokens,
            'status': o.status,
            'createdAt': o.createdAt.strftime('%d/%m/%Y %H:%M'),
        }
        for o in orders
    ]

    txs = WalletTransaction.objects.filter(user=user).order_by('-created_at')[:20]
    transactions_data = [
        {
            '_id': str(tx._id),
            'tx_type': tx.tx_type,
            'amount': tx.amount,
            'balance_after': tx.balance_after,
            'description': tx.description,
            'reference_id': tx.reference_id,
            'created_at': tx.created_at.strftime('%d/%m/%Y %H:%M'),
        }
        for tx in txs
    ]

    return Response({
        'tokens': profile.tokens,
        'tier': profile.tier,
        'is_vip': profile.is_vip,
        'vip_expires_at': profile.vip_expires_at.strftime('%d/%m/%Y %H:%M') if profile.vip_expires_at else None,
        'bank_info': public_bank_info,
        'crypto_info': bank_info.get('crypto_info', {}),
        'vip_packages': DEFAULT_VIP_PACKAGES,
        'orders': orders_data,
        'deposit_orders': orders_data,
        'transactions': transactions_data,
    })


def _generate_unique_deposit_code(prefix: str, max_retries: int = 10) -> str:
    """Generate a collision-free 6-digit TokenDepositOrder code with up to 10 retries inside atomic txn."""
    for _ in range(max_retries):
        candidate = f"{prefix}{secrets.randbelow(900000) + 100000}"
        if not TokenDepositOrder.objects.filter(code=candidate).exists():
            return candidate
    raise IntegrityError("Không thể sinh mã đơn nạp duy nhất sau 10 lần thử.")


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def createTokenDepositOrderView(request):
    """
    Tạo đơn nạp token qua chuyển khoản ngân hàng (VietQR) hoặc Ví điện tử Crypto (Trust Wallet / USDT).
    Bảo vệ nguyên tử (transaction.atomic) cho kiểm tra TXID và sinh mã 6 chữ số duy nhất.
    """
    user = request.user
    bank_info = _get_bank_config()
    if not bank_info.get('token_deposit_master_enabled', True):
        return Response({'detail': 'Hệ thống nạp Token hiện đang tạm bảo trì theo cấu hình của Ban Quản Trị.'}, status=status.HTTP_400_BAD_REQUEST)

    UserProfile.objects.get_or_create(user=user)
    payment_method = str(request.data.get('payment_method', 'bank_transfer')).strip().lower()

    if payment_method in ('crypto', 'trustwallet', 'usdt'):
        crypto_info = bank_info.get('crypto_info', {})
        if not crypto_info.get('enabled', True):
            return Response({'detail': 'Cổng nạp Crypto hiện đang tạm bảo trì.'}, status=status.HTTP_400_BAD_REQUEST)

        txid = str(request.data.get('txid', '')).strip().lower()[:100]
        if not txid:
            return Response({'detail': 'Vui lòng cung cấp mã giao dịch (TXID / Transaction Hash).'}, status=status.HTTP_400_BAD_REQUEST)
        if len(txid) < 8:
            return Response({'detail': 'Mã giao dịch (TXID) không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            amount_crypto = float(request.data.get('amount_crypto', 0))
        except (ValueError, TypeError):
            amount_crypto = 0.0

        if not math.isfinite(amount_crypto) or amount_crypto < 1.0 or amount_crypto > 100000.0:
            return Response({'detail': 'Số lượng USDT nạp phải từ 1 đến 100.000 USDT.'}, status=status.HTTP_400_BAD_REQUEST)

        rate_usdt = max(1, int(crypto_info.get('rate_usdt_to_token', 25)))
        tokens = int(round(amount_crypto * rate_usdt))
        network = str(request.data.get('crypto_network') or crypto_info.get('network', 'USDT (BEP-20)')).strip()[:20]

        try:
            with transaction.atomic():
                UserProfile.objects.select_for_update().get(user=user)
                if TokenDepositOrder.objects.filter(user=user, status='pending').count() >= 5:
                    return Response(
                        {'detail': 'Bạn đã đạt giới hạn tối đa 5 đơn nạp đang chờ duyệt. Vui lòng chờ duyệt trước khi tạo đơn mới.'},
                        status=status.HTTP_429_TOO_MANY_REQUESTS,
                    )
                if TokenDepositOrder.objects.select_for_update().filter(txid__iexact=txid).exists():
                    return Response(
                        {'detail': 'Mã băm giao dịch (TXID) này đã được gửi trong một đơn nạp khác trước đó!'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                code = _generate_unique_deposit_code('CR', max_retries=10)
                order = TokenDepositOrder.objects.create(
                    user=user,
                    code=code,
                    amount_vnd=int(amount_crypto * 25400),
                    tokens=tokens,
                    payment_method='crypto',
                    crypto_network=network,
                    amount_crypto=amount_crypto,
                    txid=txid,
                    status='pending',
                    note=f"Nạp qua {network} - TXID: {txid}",
                )
        except IntegrityError:
            return Response(
                {'detail': 'Không thể tạo đơn nạp do xung đột mã giao dịch. Vui lòng thử lại!'},
                status=status.HTTP_409_CONFLICT,
            )

        return Response({
            'detail': 'Đã gửi lệnh nạp qua Ví Crypto thành công! Ban Quản Trị sẽ xác thực trên Blockchain và duyệt cộng Token trong 5 phút.',
            'order': {
                '_id': str(order._id),
                'code': order.code,
                'amount_crypto': str(order.amount_crypto),
                'crypto_network': order.crypto_network,
                'txid': order.txid,
                'tokens': order.tokens,
                'status': order.status,
            }
        })

    if not bank_info.get('deposit_enabled', True):
        return Response(
            {'detail': 'Cổng nạp Token hiện đang tạm bảo trì hoặc đóng theo cấu hình của Quản trị viên. Vui lòng quay lại sau!'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        amount_vnd = int(request.data.get('amount_vnd', 50000))
    except (ValueError, TypeError):
        return Response({'detail': 'Số tiền nạp không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    if amount_vnd < 10000 or amount_vnd > 1_000_000_000:
        return Response({'detail': 'Số tiền nạp phải từ 10.000 ₫ đến 1.000.000.000 ₫.'}, status=status.HTTP_400_BAD_REQUEST)

    rate = max(1, int(bank_info.get('rate_vnd_per_token', 1000)))
    tokens = amount_vnd // rate

    # Sinh mã giao dịch duy nhất bên trong transaction.atomic (tối đa 10 lần thử lại)
    try:
        with transaction.atomic():
            UserProfile.objects.select_for_update().get(user=user)
            if TokenDepositOrder.objects.filter(user=user, status='pending').count() >= 5:
                return Response(
                    {'detail': 'Bạn đã đạt giới hạn tối đa 5 đơn nạp đang chờ duyệt. Vui lòng chờ duyệt trước khi tạo đơn mới.'},
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
            code = _generate_unique_deposit_code('TP', max_retries=10)
            order = TokenDepositOrder.objects.create(
                user=user,
                code=code,
                amount_vnd=amount_vnd,
                tokens=tokens,
                payment_method='bank_transfer',
                status='pending',
            )
    except IntegrityError:
        return Response(
            {'detail': 'Không thể tạo mã đơn nạp duy nhất lúc này. Vui lòng thử lại!'},
            status=status.HTTP_409_CONFLICT,
        )

    # Sinh nội dung chuyển khoản chuẩn Napas247 theo cú pháp Admin cấu hình (không lộ email)
    memo = _build_transfer_memo(bank_info.get('memo_prefix', 'MEOPHIM'), code)

    # Xác định URL ảnh QR: ưu tiên Ảnh QR tùy chỉnh nếu Admin chọn chế độ 'custom'
    qr_mode = bank_info.get('qr_mode', 'vietqr')
    custom_qr_url = bank_info.get('custom_qr_url', '')
    if qr_mode == 'custom' and custom_qr_url:
        vietqr_url = custom_qr_url
    else:
        bank_code = bank_info.get('bank_code', 'MB')
        acc_num = bank_info.get('account_number', '')
        acc_holder = urllib.parse.quote(str(bank_info.get('account_holder', '')))
        vietqr_url = (
            f"https://img.vietqr.io/image/{bank_code}-{acc_num}-compact2.png"
            f"?amount={amount_vnd}&addInfo={urllib.parse.quote(memo)}&accountName={acc_holder}"
        )

    return Response({
        'detail': 'Đã tạo lệnh nạp token thành công!',
        'order': {
            '_id': str(order._id),
            'code': order.code,
            'amount_vnd': order.amount_vnd,
            'tokens': order.tokens,
            'memo': memo,
            'status': order.status,
            'bank_info': bank_info,
            'vietqr_url': vietqr_url,
        }
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def purchaseVipWithTokenView(request):
    """
    Người dùng sử dụng số dư Token để mua hoặc gia hạn gói VIP.
    Bảo vệ nguyên tử (Atomic Transaction & Row-level Lock) chống Double-spending & Race conditions.
    """
    user = request.user
    package_id = request.data.get('package_id')

    pkg = next((p for p in DEFAULT_VIP_PACKAGES if p['id'] == package_id), None)
    if not pkg:
        return Response({'detail': 'Gói VIP không hợp lệ!'}, status=status.HTTP_400_BAD_REQUEST)

    price = int(pkg['price_tokens'])
    with transaction.atomic():
        UserProfile.objects.get_or_create(user=user)
        updated = UserProfile.objects.filter(user=user, tokens__gte=price).update(tokens=F('tokens') - price)
        if updated != 1:
            curr_profile = UserProfile.objects.filter(user=user).first()
            curr_tokens = curr_profile.tokens if curr_profile else 0
            missing = max(0, price - curr_tokens)
            return Response(
                {'detail': f'Số dư không đủ! Bạn cần thêm {missing} Token ({missing * 1000:,} ₫) để kích hoạt gói này.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        profile = UserProfile.objects.select_for_update().get(user=user)
        profile.tier = 'vip'

        now = timezone.now()
        if pkg['days'] >= 99999:
            # Gói Vĩnh Viễn
            profile.vip_expires_at = now + timedelta(days=36500)
        else:
            # Nếu đang là VIP còn hạn thì cộng dồn ngày
            if profile.vip_expires_at and profile.vip_expires_at > now:
                profile.vip_expires_at += timedelta(days=pkg['days'])
            else:
                profile.vip_expires_at = now + timedelta(days=pkg['days'])

        profile.save(update_fields=['tier', 'vip_expires_at'])
        WalletTransaction.objects.create(
            user=user,
            tx_type='vip_purchase',
            amount=-price,
            balance_after=profile.tokens,
            description=f"Mua {pkg['name']} ({pkg['days']} ngày)",
            reference_id=str(pkg['id']),
        )

    return Response({
        'detail': f'Chúc mừng! Bạn đã kích hoạt thành công {pkg["name"]}!',
        'tokens': profile.tokens,
        'tier': profile.tier,
        'vip_expires_at': profile.vip_expires_at.strftime('%d/%m/%Y %H:%M'),
    })


# ==============================================================================
# HỆ THỐNG THÔNG BÁO CÁ NHÂN & NHÓM TỪ QUẢN TRỊ VIÊN (USER NOTIFICATIONS)
# ==============================================================================

def _get_user_notification_scope(user):
    """Xác định các nhóm thông báo hợp lệ (individual + all + vip/staff nếu đủ điều kiện)."""
    prof = getattr(user, 'profile', None)
    if prof is None:
        prof, _ = UserProfile.objects.get_or_create(user=user)
    ensure_vip_status_fresh(prof)

    group_targets = ['all']
    if prof and prof.is_vip:
        group_targets.append('vip')
    if resolve_user_role(user) in ALL_ADMIN_ROLES:
        group_targets.append('staff')

    eligible_q = Q(target_group='individual', recipient=user) | Q(target_group__in=group_targets)
    return group_targets, eligible_q


def _count_unread_user_notifications(user, group_targets: list[str]) -> int:
    read_broadcast_ids = AdminNotificationRead.objects.filter(user=user).values_list('notification_id', flat=True)
    unread_individual = AdminNotification.objects.filter(
        target_group='individual',
        recipient=user,
        is_read=False,
    ).count()
    unread_broadcast = AdminNotification.objects.filter(
        target_group__in=group_targets,
    ).exclude(_id__in=read_broadcast_ids).count()
    return unread_individual + unread_broadcast


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def getUserNotifications(request):
    """Lấy danh sách thông báo dành cho người dùng kèm tổng số lượng chưa đọc (unread_count)."""
    user = request.user
    group_targets, eligible_q = _get_user_notification_scope(user)

    try:
        limit = min(100, max(1, int(request.GET.get('limit', 30))))
    except (TypeError, ValueError):
        limit = 30

    unread_count = _count_unread_user_notifications(user, group_targets)
    items = list(
        AdminNotification.objects.filter(eligible_q)
        .select_related('sender')
        .order_by('-createdAt')[:limit]
    )

    broadcast_ids = [n._id for n in items if n.target_group != 'individual']
    read_receipt_map = {}
    if broadcast_ids:
        for rec in AdminNotificationRead.objects.filter(
            user=user, notification_id__in=broadcast_ids
        ).only('notification_id', 'read_at'):
            read_receipt_map[rec.notification_id] = rec.read_at

    serialized = []
    for n in items:
        if n.target_group == 'individual':
            item_is_read = bool(n.is_read)
            item_read_at = n.read_at.isoformat() if n.read_at else None
        else:
            receipt_dt = read_receipt_map.get(n._id)
            item_is_read = receipt_dt is not None
            item_read_at = receipt_dt.isoformat() if receipt_dt else None

        serialized.append({
            '_id': str(n._id),
            'id': str(n._id),
            'title': n.title,
            'content': n.content,
            'type': n.type,
            'target_group': n.target_group,
            'action_url': n.action_url or '',
            'sender_id': n.sender_id,
            'sender_name': n.sender.username if n.sender else 'Ban Quản Trị',
            'is_read': item_is_read,
            'read_at': item_read_at,
            'createdAt': n.createdAt.isoformat(),
        })

    return Response({
        'results': serialized,
        'notifications': serialized,
        'unread_count': unread_count,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def markNotificationRead(request, pk):
    """Đánh dấu một thông báo là đã đọc (cô lập read-state theo user cho thông báo nhóm)."""
    try:
        uid = uuid.UUID(str(pk).strip())
    except (ValueError, TypeError, AttributeError):
        return Response({'detail': 'Mã thông báo không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    user = request.user
    group_targets, eligible_q = _get_user_notification_scope(user)
    notif = AdminNotification.objects.filter(_id=uid).filter(eligible_q).first()
    if notif is None:
        return Response({'detail': 'Thông báo không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    if notif.target_group == 'individual':
        if not notif.is_read:
            notif.is_read = True
            notif.read_at = timezone.now()
            notif.save(update_fields=['is_read', 'read_at'])
    else:
        AdminNotificationRead.objects.get_or_create(notification=notif, user=user)

    unread_count = _count_unread_user_notifications(user, group_targets)
    return Response({
        'status': 'ok',
        'unread_count': unread_count,
        'detail': 'Đã đánh dấu thông báo đã đọc.',
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def markAllNotificationsRead(request):
    """Đánh dấu toàn bộ thông báo của người dùng là đã đọc."""
    user = request.user
    group_targets, _ = _get_user_notification_scope(user)
    now = timezone.now()

    with transaction.atomic():
        AdminNotification.objects.filter(
            target_group='individual',
            recipient=user,
            is_read=False,
        ).update(is_read=True, read_at=now)

        read_broadcast_ids = AdminNotificationRead.objects.filter(user=user).values_list('notification_id', flat=True)
        unread_broadcast_ids = list(
            AdminNotification.objects.filter(target_group__in=group_targets)
            .exclude(_id__in=read_broadcast_ids)
            .values_list('_id', flat=True)
        )
        if unread_broadcast_ids:
            AdminNotificationRead.objects.bulk_create(
                [AdminNotificationRead(notification_id=nid, user=user) for nid in unread_broadcast_ids],
                ignore_conflicts=True,
            )

    return Response({
        'status': 'ok',
        'unread_count': 0,
        'detail': 'Đã đánh dấu tất cả thông báo là đã đọc.',
    })


