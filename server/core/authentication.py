import logging
import time
from django.utils.translation import gettext_lazy as _
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed, InvalidToken, TokenError
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import UntypedToken

from core.services.security import get_security_cache

logger = logging.getLogger(__name__)


def _cache_has_any_key(cache_backend, keys: list[str]) -> bool:
    """Check whether any key in `keys` is truthy using get_many() with fallback to get()."""
    if not cache_backend or not keys:
        return False
    get_many = getattr(cache_backend, 'get_many', None)
    if callable(get_many):
        try:
            values = get_many(keys)
        except (AttributeError, NotImplementedError, TypeError):
            values = None
        if isinstance(values, dict):
            return any(bool(values.get(k)) for k in keys)
    return any(bool(cache_backend.get(k)) for k in keys)


def _build_user_revocation_keys(user_id, jti=None) -> list[str]:
    keys = []
    if user_id is not None:
        keys.extend([
            f"revoked_user_{user_id}",
            f"revoked_users:{user_id}",
            f"blacklisted_user_{user_id}",
        ])
    if jti:
        keys.append(f"revoked_jti:{jti}")
    return keys


def _any_revocation_flag_set(keys: list[str], fail_closed: bool = False) -> bool:
    """
    Batch-read JWT/user revocation flags via get_many() on `'security'` cache
    (`redis_core` `noeviction`), with fallback to `'default'` cache when distinct.
    Guarded to fail-open for regular users, and fail-closed (AuthenticationFailed)
    for privileged staff/admin operations or when fail_closed=True.
    """
    if not keys:
        return False
    sec_cache = None
    sec_exc = None
    try:
        sec_cache = get_security_cache()
        if _cache_has_any_key(sec_cache, keys):
            return True
    except Exception as exc:
        sec_exc = exc
        logger.warning("Security cache failure while checking revocation flags %s: %s.", keys, exc)

    try:
        from django.core.cache import cache as default_cache
        if default_cache and default_cache is not sec_cache and _cache_has_any_key(default_cache, keys):
            return True
    except Exception as exc:
        logger.warning("Default cache failure while checking revocation flags %s: %s.", keys, exc)
        if sec_exc is not None and fail_closed:
            raise AuthenticationFailed(_("Hệ thống bảo mật tạm thời bận. Vui lòng thử lại sau ít phút."))

    if sec_exc is not None and fail_closed:
        raise AuthenticationFailed(_("Hệ thống bảo mật tạm thời bận. Vui lòng thử lại sau ít phút."))

    return False


def _get_revocation_flag(key: str) -> bool:
    """
    Read a JWT/user revocation flag primarily from the dedicated `'security'` cache
    (`redis_core` `noeviction`), with defense-in-depth fallback to `'default'` cache
    when distinct (for legacy writers/tests).
    Guarded to fail-open (returns False) on Redis/Cache failure so users are not locked out.
    """
    return _any_revocation_flag_set([key]) if key else False


def revoke_token_jti(raw_token: str, default_ttl: int = 86400 * 7) -> bool:
    """
    Revoke a JWT access or refresh token immediately by caching its JTI in `revoked_jti:{jti}`
    on the dedicated `'security'` cache (`redis_core` `noeviction`).
    Works without requiring `rest_framework_simplejwt.token_blacklist` DB migrations.
    """
    if not raw_token or not isinstance(raw_token, str):
        return False
    token_str = raw_token.strip()
    if token_str.lower().startswith('bearer '):
        token_str = token_str[7:].strip()
    if not token_str:
        return False
    try:
        parsed = UntypedToken(token_str)
    except (TokenError, InvalidToken, Exception):
        return False

    jti = parsed.get('jti')
    if not jti:
        return False

    exp = parsed.get('exp')
    ttl = default_ttl
    if exp is not None:
        try:
            remaining = int(float(exp) - time.time()) + 60
            ttl = max(60, min(86400 * 30, remaining))
        except (TypeError, ValueError):
            ttl = default_ttl

    try:
        get_security_cache().set(f"revoked_jti:{jti}", True, timeout=ttl)
        return True
    except Exception as exc:
        logger.warning("Failed to revoke token JTI %s: %s", jti, exc)
        return False


def is_jti_revoked(validated_token) -> bool:
    """Check whether a validated JWT's JTI has been explicitly revoked (e.g. on logout)."""
    if validated_token is None or not hasattr(validated_token, 'get'):
        return False
    jti = validated_token.get('jti')
    if not jti:
        return False
    return _get_revocation_flag(f"revoked_jti:{jti}")


def _is_token_issued_before_revocation(validated_token, revoked_at) -> bool:
    """
    Kiểm tra token được phát hành trước hoặc đúng tại thời điểm thu hồi phiên (<=).
    Hỗ trợ claim 'iat_ts' (float microsecond) để phân biệt token login mới trong cùng 1 giây sau reset mật khẩu.
    """
    if not revoked_at or validated_token is None or not hasattr(validated_token, 'get'):
        return False
    token_iat_ts = validated_token.get('iat_ts')
    if token_iat_ts is not None:
        try:
            return float(token_iat_ts) <= revoked_at.timestamp()
        except (TypeError, ValueError):
            return True
    token_iat = validated_token.get('iat')
    if token_iat is not None:
        try:
            return int(token_iat) <= int(revoked_at.timestamp())
        except (TypeError, ValueError):
            return True
    return False


def _get_token_version(validated_token) -> int:
    """
    Extract `token_version` claim from a validated JWT.
    Tokens without `token_version` default to 1 (initial UserProfile.token_version default).
    Malformed non-integer claims fail closed as version 0 (< 1).
    """
    if validated_token is None or not hasattr(validated_token, 'get'):
        return 1
    raw_tv = validated_token.get('token_version')
    if raw_tv is None:
        return 1
    try:
        return int(raw_tv)
    except (TypeError, ValueError):
        return 0


def _get_user_sec_cache(user_id) -> dict | None:
    """Read O(1) `user_sec:{user_id}` dict from dedicated 'security' cache."""
    if user_id is None:
        return None
    try:
        cached = get_security_cache().get(f"user_sec:{user_id}")
        if isinstance(cached, dict):
            return cached
    except Exception as exc:
        logger.debug("Security cache lookup failed for user_sec:%s: %s", user_id, exc)
    return None


def _sync_user_sec_safely(user, profile=None) -> None:
    try:
        from core.cache_keys import sync_user_sec_cache
        sync_user_sec_cache(user, profile)
    except Exception as exc:
        logger.debug("Failed syncing user_sec cache for user %s: %s", getattr(user, 'id', None), exc)


def record_user_activity_metadata(user, request=None, persist_db: bool = False) -> None:
    """
    Record lightweight live presence (`user_online:{user_id}` TTL=300s) and optionally
    persist `last_activity_at`, `last_login_ip`, and `last_device_summary` on POST auth events.
    """
    uid = getattr(user, 'id', None)
    if uid is None:
        return
    from django.core.cache import cache as default_cache
    from django.utils import timezone

    now = timezone.now()
    try:
        default_cache.set(f"user_online:{uid}", now.isoformat(), timeout=300)
    except Exception:
        pass

    if not persist_db:
        return

    update_kwargs = {'last_activity_at': now}
    if request is not None:
        try:
            from core.middleware import get_client_ip
            ip = str(get_client_ip(request) or '')[:50]
            if ip:
                update_kwargs['last_login_ip'] = ip
        except Exception:
            pass
        try:
            ua = str(request.META.get('HTTP_USER_AGENT', '') or '')[:512]
            ch_ua = str(request.META.get('HTTP_SEC_CH_UA', '') or '')[:256]
            ch_plat = str(request.META.get('HTTP_SEC_CH_UA_PLATFORM', '') or '')[:64]
            if ua or ch_ua or ch_plat:
                summary = ''
                try:
                    from core.services.device_detector import parse_device_telemetry
                    tel = parse_device_telemetry(request)
                    cand = str(tel.get('summary') or '').strip()
                    if cand and not cand.startswith('Unknown'):
                        summary = cand
                except Exception:
                    summary = ''
                if not summary and ua:
                    from core.services.telemetry_service import parse_user_agent_dimensions
                    dims = parse_user_agent_dimensions(ua)
                    summary = f"{dims.get('browser', 'Other')} / {dims.get('os', 'Other')} ({dims.get('device', 'desktop')})"
                if summary:
                    update_kwargs['last_device_summary'] = summary[:160]
        except Exception:
            pass

    try:
        from core.models import UserProfile
        updated = UserProfile.objects.filter(user_id=uid).update(**update_kwargs)
        if updated == 0:
            UserProfile.objects.get_or_create(user_id=uid, defaults=update_kwargs)
    except Exception as exc:
        logger.debug("Failed persisting activity metadata for user %s: %s", uid, exc)


def clear_user_online_status(user_id) -> None:
    if user_id is None:
        return
    try:
        from django.core.cache import cache as default_cache
        default_cache.delete(f"user_online:{user_id}")
        default_cache.delete(f"user:presence:{user_id}")
    except Exception:
        pass
    try:
        from core.services.watch_time_service import PRESENCE_PREFIX, _get_redis
        r = _get_redis()
        if r is not None:
            r.delete(f"{PRESENCE_PREFIX}{user_id}")
    except Exception:
        pass


def is_user_session_revoked(user, validated_token=None) -> bool:
    """
    Zero-Trust Session Revocation Check:
    Kiểm tra user có bị khóa, thu hồi phiên trong security cache (user_sec:*, revoked_user_*,
    revoked_users:*, blacklisted_user_*, revoked_jti:*), token_version lỗi thời, hoặc token iat
    cũ hơn/bằng profile.session_revoked_at hay không.
    Guarded against Redis failure (fail-open for regular users; fail-closed for staff).
    """
    if not user or not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', False):
        return True

    uid = user.id
    jti = validated_token.get('jti') if (validated_token is not None and hasattr(validated_token, 'get')) else None
    is_privileged = bool(getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False))
    try:
        if _any_revocation_flag_set(_build_user_revocation_keys(uid, jti), fail_closed=is_privileged):
            return True
    except Exception as exc:
        if is_privileged:
            raise
        logger.warning(
            "Redis failure in is_user_session_revoked for user %s: %s. Failing open.",
            getattr(user, 'id', None),
            exc,
        )

    cached_sec = _get_user_sec_cache(uid)
    if isinstance(cached_sec, dict):
        if cached_sec.get('is_banned') or cached_sec.get('is_active') is False:
            return True
        if validated_token is not None:
            cached_tv = int(cached_sec.get('token_version') or 1)
            if _get_token_version(validated_token) < cached_tv:
                return True

    try:
        profile = getattr(user, 'profile', None)
        if profile is not None:
            if getattr(profile, 'is_banned', False):
                return True
            if validated_token is not None:
                db_tv = int(getattr(profile, 'token_version', 1) or 1)
                if _get_token_version(validated_token) < db_tv:
                    return True
            if getattr(profile, 'session_revoked_at', None) and validated_token is not None:
                if _is_token_issued_before_revocation(validated_token, profile.session_revoked_at):
                    return True
    except Exception as exc:
        logger.warning(
            "Profile check failure in is_user_session_revoked for user %s: %s.",
            getattr(user, 'id', None),
            exc,
        )

    return False


class CookieJWTAuthentication(JWTAuthentication):
    """
    Extends JWTAuthentication to support reading JWT tokens from:
    1. 'Authorization: Bearer <token>' HTTP header (standard)
    2. 'access_token' HttpOnly Cookie (secure cookie-based authentication)
    Also pre-fetches UserProfile via select_related('profile') and caches
    (user, validated_token) on request._cached_jwt_auth to prevent duplicate
    JWT decoding and DB queries across Middleware and DRF Views.
    """

    def get_user(self, validated_token):
        try:
            user_id = validated_token[api_settings.USER_ID_CLAIM]
        except KeyError:
            raise InvalidToken(_("Token contained no recognizable user identification"))

        jti = validated_token.get('jti')
        tok_ver = _get_token_version(validated_token)

        # Fast-path O(1) Redis security state check (`user_sec:{user_id}` + revocation keys)
        # Rejects banned/inactive/stale-version/revoked tokens BEFORE touching Postgres/SQLite.
        cached_sec = _get_user_sec_cache(user_id)
        if isinstance(cached_sec, dict):
            cached_role = str(cached_sec.get('role') or '').strip().lower()
            is_cached_priv = cached_role in {'superadmin', 'admin', 'editor', 'moderator'}
            if _any_revocation_flag_set(_build_user_revocation_keys(user_id, jti), fail_closed=is_cached_priv):
                raise AuthenticationFailed(_("Token has been revoked"), code="token_revoked")
            if cached_sec.get('is_banned'):
                raise AuthenticationFailed(_("User account is banned"), code="user_banned")
            if cached_sec.get('is_active') is False:
                raise AuthenticationFailed(_("User is inactive"), code="user_inactive")
            cached_tv = int(cached_sec.get('token_version') or 1)
            if tok_ver < cached_tv:
                raise AuthenticationFailed(_("Token version has expired"), code="token_revoked")
        elif _any_revocation_flag_set(_build_user_revocation_keys(user_id, jti), fail_closed=False):
            raise AuthenticationFailed(_("Token has been revoked"), code="token_revoked")

        try:
            user = self.user_model.objects.select_related('profile').get(
                **{api_settings.USER_ID_FIELD: user_id}
            )
        except self.user_model.DoesNotExist:
            raise AuthenticationFailed(_("User not found"), code="user_not_found")

        profile = getattr(user, 'profile', None)
        if not user.is_active:
            _sync_user_sec_safely(user, profile)
            raise AuthenticationFailed(_("User is inactive"), code="user_inactive")

        if profile and profile.is_banned:
            _sync_user_sec_safely(user, profile)
            raise AuthenticationFailed(_("User account is banned"), code="user_banned")

        db_tv = int(getattr(profile, 'token_version', 1) or 1) if profile else 1
        if tok_ver < db_tv:
            _sync_user_sec_safely(user, profile)
            raise AuthenticationFailed(_("Token version has expired"), code="token_revoked")

        profile_role = str(getattr(profile, 'role', '') or '').strip().lower()
        is_privileged_user = bool(
            getattr(user, 'is_staff', False)
            or getattr(user, 'is_superuser', False)
            or profile_role in {'superadmin', 'admin', 'editor', 'moderator'}
        )
        if _any_revocation_flag_set(_build_user_revocation_keys(user_id, jti), fail_closed=is_privileged_user):
            raise AuthenticationFailed(_("Token has been revoked"), code="token_revoked")

        if profile and getattr(profile, 'session_revoked_at', None):
            if _is_token_issued_before_revocation(validated_token, profile.session_revoked_at):
                raise AuthenticationFailed(_("Session has been revoked"), code="token_revoked")

        expected_role = (
            'superadmin'
            if getattr(user, 'is_superuser', False)
            else (profile_role if profile_role in {'superadmin', 'admin', 'editor', 'moderator', 'user'} else ('editor' if user.is_staff else 'user'))
        )
        if (
            not isinstance(cached_sec, dict)
            or cached_sec.get('is_banned') is not False
            or cached_sec.get('is_active') is not True
            or int(cached_sec.get('token_version') or 1) != db_tv
            or str(cached_sec.get('role') or '') != expected_role
        ):
            _sync_user_sec_safely(user, profile)

        return user

    def authenticate(self, request):
        raw_request = getattr(request, '_request', request)
        if hasattr(raw_request, '_cached_jwt_auth'):
            cached = raw_request._cached_jwt_auth
            if isinstance(cached, Exception):
                raise cached
            setattr(request, '_cached_jwt_auth', cached)
            return cached

        result = None
        header = self.get_header(request)
        if header is not None:
            raw_token = self.get_raw_token(header)
            if raw_token is not None:
                try:
                    validated_token = self.get_validated_token(raw_token)
                    result = (self.get_user(validated_token), validated_token)
                except InvalidToken:
                    result = None
                except AuthenticationFailed as exc:
                    setattr(raw_request, '_cached_jwt_auth', exc)
                    setattr(request, '_cached_jwt_auth', exc)
                    raise

        if result is None:
            # Fallback to HttpOnly cookie
            cookie_token = request.COOKIES.get('access_token')
            if cookie_token:
                try:
                    validated_token = self.get_validated_token(cookie_token)
                    result = (self.get_user(validated_token), validated_token)
                except InvalidToken:
                    result = None
                except AuthenticationFailed as exc:
                    setattr(raw_request, '_cached_jwt_auth', exc)
                    setattr(request, '_cached_jwt_auth', exc)
                    raise

        setattr(raw_request, '_cached_jwt_auth', result)
        setattr(request, '_cached_jwt_auth', result)
        return result
