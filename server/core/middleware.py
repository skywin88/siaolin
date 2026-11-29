import hmac
import ipaddress
import logging
import os
from urllib.parse import urlparse
from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.utils.cache import patch_vary_headers

from core.services.security import get_security_cache
from core.services.safe_cache import safe_incr_window

logger = logging.getLogger(__name__)


class DynamicIPHostMiddleware:
    """
    Không bao giờ mutate settings.ALLOWED_HOSTS từ HTTP_HOST của client (chống Host Header Injection).
    Chỉ cho phép đánh dấu secure trên loopback khi chạy dev local qua manage.py runserver (IS_RUNSERVER).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if getattr(settings, 'IS_RUNSERVER', False):
            raw_host = request.META.get('HTTP_HOST', '')
            host_only = raw_host.split(':')[0].strip().strip('[]').lower() if raw_host else ''
            remote_addr = (request.META.get('REMOTE_ADDR') or '').strip().lower()
            if host_only in ('127.0.0.1', 'localhost') and remote_addr in ('127.0.0.1', '::1'):
                request.is_secure = lambda: True

        return self.get_response(request)

BLOCKED_PATH_PATTERNS = (
    '/.git',
    '/.env',
    '/.svn',
    '/wp-admin',
    '/wp-login',
    '/phpmyadmin',
    'db.sqlite3',
    '.sql',
    '.bak',
    '/config.php',
)

MIDDLEWARE_CONFIG_CACHE_KEY = "middleware_dynamic_config_v1"
IP_BLACKLIST_CACHE_KEY = "security_ip_blacklist_set_v1"

_DEFAULT_TRUSTED_PROXY_NETS = (
    ipaddress.ip_network('127.0.0.0/8'),
    ipaddress.ip_network('::1/128'),
    ipaddress.ip_network('10.0.0.0/8'),
    ipaddress.ip_network('172.16.0.0/12'),
    ipaddress.ip_network('192.168.0.0/16'),
    ipaddress.ip_network('fc00::/7'),
)


def _iter_configured_trusted_proxies():
    for attr in ('TRUSTED_PROXY_IPS', 'TRUSTED_PROXIES'):
        raw = getattr(settings, attr, None)
        if isinstance(raw, str):
            for entry in raw.split(','):
                if entry.strip():
                    yield entry.strip()
        elif isinstance(raw, (list, tuple, set, frozenset)):
            for entry in raw:
                if str(entry).strip():
                    yield str(entry).strip()
    env_raw = os.environ.get('TRUSTED_PROXY_IPS', '')
    if env_raw:
        for entry in env_raw.split(','):
            if entry.strip():
                yield entry.strip()


def _is_trusted_proxy(remote_addr: str) -> bool:
    if not remote_addr:
        return False
    clean = remote_addr.strip().strip('[]')
    if clean.lower() == 'localhost':
        return True
    try:
        ip_obj = ipaddress.ip_address(clean)
    except ValueError:
        return False
    for entry in _iter_configured_trusted_proxies():
        try:
            if ip_obj in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return any(ip_obj in net for net in _DEFAULT_TRUSTED_PROXY_NETS)


_INTERNAL_PROXY_NETWORKS = (
    ipaddress.ip_network('127.0.0.0/8'),
    ipaddress.ip_network('::1/128'),
    ipaddress.ip_network('10.0.0.0/8'),
    ipaddress.ip_network('172.16.0.0/12'),
    ipaddress.ip_network('192.168.0.0/16'),
    ipaddress.ip_network('fc00::/7'),
)


def _is_internal_remote_ip(remote_addr: str) -> bool:
    """Kiểm tra remote_addr có thuộc dải mạng local/private subnets hay không."""
    if not remote_addr:
        return False
    clean = str(remote_addr).strip().strip('[]').lower()
    if clean in ('127.0.0.1', '::1', 'localhost', 'testclient', '') or clean.startswith('127.'):
        return True
    try:
        ip_obj = ipaddress.ip_address(clean)
        return any(ip_obj in net for net in _INTERNAL_PROXY_NETWORKS)
    except ValueError:
        return False


def _verify_internal_proxy(request) -> bool:
    """
    Xác thực yêu cầu từ Next.js SSR hoặc internal reverse proxy nội bộ:
    1. Header X-Internal-Proxy-Secret khớp INTERNAL_SYNC_SECRET, REVALIDATE_SECRET hoặc INTERNAL_PROXY_SECRET.
    2. Remote IP (REMOTE_ADDR) nằm trong dải IP nội bộ / private subnets (127.0.0.1, ::1, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16).
    """
    internal_secret = ''
    if hasattr(request, 'headers') and request.headers is not None:
        internal_secret = (
            request.headers.get('X-Internal-Proxy-Secret')
            or request.headers.get('x-internal-proxy-secret')
            or ''
        )
    if not internal_secret and hasattr(request, 'META') and request.META:
        internal_secret = request.META.get('HTTP_X_INTERNAL_PROXY_SECRET', '')

    if not internal_secret:
        return False

    raw_secrets = [
        getattr(settings, 'INTERNAL_SYNC_SECRET', None),
        getattr(settings, 'REVALIDATE_SECRET', None),
        getattr(settings, 'INTERNAL_PROXY_SECRET', None),
        os.environ.get('INTERNAL_PROXY_SECRET'),
        os.environ.get('INTERNAL_SYNC_SECRET'),
        os.environ.get('REVALIDATE_SECRET'),
    ]
    trusted_secrets = {str(s).strip() for s in raw_secrets if s and str(s).strip()}
    if not trusted_secrets:
        return False

    cand = str(internal_secret).strip()
    if not any(hmac.compare_digest(cand, s) for s in trusted_secrets):
        return False

    remote_addr = (request.META.get('REMOTE_ADDR') or '127.0.0.1').strip()
    return _is_internal_remote_ip(remote_addr)


def _parse_valid_ip(raw_ip: str) -> str:
    clean = (raw_ip or '').strip().strip('[]')
    if not clean:
        return ''
    try:
        return str(ipaddress.ip_address(clean))
    except ValueError:
        return ''


def get_client_ip(request):
    """
    Trích xuất địa chỉ IP thực tế của client theo nguyên tắc Zero-Trust:
    - Chỉ tin `X-Client-IP` khi `_verify_internal_proxy(request)` xác thực thành công.
    - Chỉ đọc `CF-Connecting-IP` / `X-Forwarded-For` khi `REMOTE_ADDR` thuộc TRUSTED_PROXY_IPS / private proxy CIDR.
    - Duyệt `X-Forwarded-For` từ PHẢI sang TRÁI, bỏ qua các hop proxy nội bộ đáng tin cậy để chặn giả mạo IP ở đầu chuỗi.
    """
    remote_addr = (request.META.get('REMOTE_ADDR') or '127.0.0.1').strip()
    if _verify_internal_proxy(request):
        client_ip_hdr = _parse_valid_ip(request.META.get('HTTP_X_CLIENT_IP') or '')
        if client_ip_hdr:
            return client_ip_hdr
    if _is_trusted_proxy(remote_addr):
        cf_ip = _parse_valid_ip(request.META.get('HTTP_CF_CONNECTING_IP') or '')
        if cf_ip:
            return cf_ip
        xff = (request.META.get('HTTP_X_FORWARDED_FOR') or '').strip()
        if xff:
            valid_hops = []
            for part in xff.split(','):
                parsed_hop = _parse_valid_ip(part)
                if parsed_hop:
                    valid_hops.append(parsed_hop)
            if valid_hops:
                for hop in reversed(valid_hops):
                    if not _is_trusted_proxy(hop):
                        return hop
                return valid_hops[0]
    return remote_addr


def _get_blacklisted_ips():
    """Lấy danh sách IP bị cấm từ SystemSetting có đệm RAM Cache 60s."""
    ips = cache.get(IP_BLACKLIST_CACHE_KEY)
    if isinstance(ips, set):
        return ips

    res = set()
    try:
        from core.models import SystemSetting
        row = SystemSetting.objects.filter(key='security_ip_blacklist').first()
        if row and row.value:
            raw_val = row.value.strip()
            if raw_val.startswith('[') and raw_val.endswith(']'):
                import json
                try:
                    parsed = json.loads(raw_val)
                    if isinstance(parsed, list):
                        for item in parsed:
                            c = str(item).strip()
                            if c:
                                res.add(c)
                except Exception as json_exc:
                    logger.warning("Failed parsing security_ip_blacklist JSON: %s", json_exc)
            if not res:
                for item in raw_val.replace('\n', ',').split(','):
                    cleaned = item.strip()
                    if cleaned:
                        res.add(cleaned)
    except Exception as exc:
        logger.warning("Failed loading security_ip_blacklist from DB: %s", exc)
        return set()

    cache.set(IP_BLACKLIST_CACHE_KEY, res, timeout=60)
    return res


def _get_middleware_dynamic_config():
    """Đọc cấu hình bảo mật luồng phát & bảo trì từ SystemSetting có đệm RAM Cache 60s."""
    cfg = cache.get(MIDDLEWARE_CONFIG_CACHE_KEY)
    if isinstance(cfg, dict):
        return cfg

    default_hotlink = bool(getattr(settings, 'ENABLE_HOTLINK_PROTECTION', False))
    default_domains = [d.strip().lower() for d in getattr(settings, 'ALLOWED_STREAM_DOMAINS', []) if d.strip()]
    cfg = {
        'hotlink_protection': default_hotlink,
        'allowed_domains': default_domains,
        'maintenance_mode': False,
        'maintenance_message': 'Hệ thống đang bảo trì nâng cấp định kỳ. Vui lòng quay lại sau ít phút!',
    }
    try:
        from core.models import SystemSetting
        rows = dict(
            SystemSetting.objects.filter(
                key__in=[
                    'stream_hotlink_protection',
                    'stream_allowed_domains',
                    'maintenance_mode',
                    'maintenance_message',
                ]
            ).values_list('key', 'value')
        )
        if 'stream_hotlink_protection' in rows and rows['stream_hotlink_protection'] is not None:
            cfg['hotlink_protection'] = rows['stream_hotlink_protection'].strip().lower() == 'true'
        if 'stream_allowed_domains' in rows and rows['stream_allowed_domains']:
            extra = [
                d.strip().lower()
                for d in rows['stream_allowed_domains'].replace('\n', ',').split(',')
                if d.strip()
            ]
            cfg['allowed_domains'] = list(set(default_domains + extra))
        if 'maintenance_mode' in rows and rows['maintenance_mode'] is not None:
            cfg['maintenance_mode'] = rows['maintenance_mode'].strip().lower() == 'true'
        if 'maintenance_message' in rows and rows['maintenance_message']:
            cfg['maintenance_message'] = rows['maintenance_message'].strip()
    except Exception:
        pass

    cache.set(MIDDLEWARE_CONFIG_CACHE_KEY, cfg, timeout=60)
    return cfg


def _verify_jwt_user_status(user, token):
    """
    Kiểm tra đồng bộ trạng thái tài khoản JWT:
    - active, không nằm trong danh sách thu hồi khẩn cấp (revoked_user_*, blacklisted_user_*, revoked_jti:*)
      trên cả `caches['security']` (redis_core) lẫn `caches['default']`
    - không bị khóa (profile.is_banned)
    - token iat không cũ hơn/bằng thời điểm thu hồi phiên (profile.session_revoked_at)
    Trả về (is_valid_user: bool, is_admin_role: bool)
    """
    from core.authentication import (
        _build_user_revocation_keys,
        _cache_has_any_key,
        is_user_session_revoked,
    )
    if is_user_session_revoked(user, token):
        return False, False

    try:
        sec_cache = get_security_cache()
        uid = getattr(user, 'id', None)
        jti = token.get('jti') if (token is not None and hasattr(token, 'get')) else None
        keys = _build_user_revocation_keys(uid, jti)
        if _cache_has_any_key(sec_cache, keys):
            return False, False
    except Exception as exc:
        logger.debug("Security cache revocation check failed in _verify_jwt_user_status: %s", exc)

    profile = getattr(user, 'profile', None)
    role = getattr(profile, 'role', None) if profile is not None else None
    is_admin_role = bool(
        user.is_superuser
        or user.is_staff
        or role in ('superadmin', 'admin', 'editor', 'moderator')
    )
    return True, is_admin_role


def _is_allowed_hotlink_host(host: str, allowed: set) -> bool:
    if not host:
        return True
    if _is_internal_remote_ip(host):
        return True
    clean_host = host.strip().strip('[]').lower().rstrip('.')
    for entry in allowed:
        clean_entry = str(entry or '').strip().lstrip('.').lower().rstrip('.')
        if not clean_entry:
            continue
        if clean_host == clean_entry or clean_host.endswith('.' + clean_entry):
            return True
    return False


_MAX_TELEMETRY_PAYLOAD_BYTES = 16 * 1024  # 16 KB hard ceiling
_TELEMETRY_RATE_LIMIT_RPM = 40


def _apply_security_headers(response, path_lower: str):
    """Attach OWASP security headers & hardened CSP consistently to all responses."""
    response['X-Content-Type-Options'] = 'nosniff'
    response['X-XSS-Protection'] = '1; mode=block'
    response['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=(), payment=()'
    if path_lower.startswith('/api/streams/embed/'):
        allowed_origins = ["'self'"]
        for o in getattr(settings, 'CSRF_TRUSTED_ORIGINS', []):
            if o and isinstance(o, str):
                allowed_origins.append(o.rstrip('/'))
        if getattr(settings, 'DEBUG', False):
            allowed_origins.extend(["http://localhost:3000", "http://127.0.0.1:3000"])
        ancestors_str = ' '.join(dict.fromkeys(allowed_origins))
        response['Content-Security-Policy'] = (
            f"frame-ancestors {ancestors_str}; object-src 'none'; base-uri 'self';"
        )
        if 'X-Frame-Options' in response:
            del response['X-Frame-Options']
    elif path_lower.startswith('/p-frame/'):
        response['X-Frame-Options'] = 'SAMEORIGIN'
        if 'Content-Security-Policy' not in response:
            response['Content-Security-Policy'] = (
                "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms; "
                "default-src 'self' https: data: blob: 'unsafe-inline'; "
                "frame-ancestors 'self'; "
                "object-src 'none'; base-uri 'none';"
            )
    elif path_lower.startswith('/px/'):
        response['Access-Control-Allow-Origin'] = '*'
        if 'X-Frame-Options' in response:
            del response['X-Frame-Options']
    else:
        response['X-Frame-Options'] = 'SAMEORIGIN'
        response['Content-Security-Policy'] = "frame-ancestors 'self'; object-src 'none'; base-uri 'self';"

    if 'Server' in response:
        response['Server'] = 'MeoPhim-Shield'
    if 'X-Powered-By' in response:
        del response['X-Powered-By']
    return response


_HOTLINK_PROTECTED_STREAM_PREFIXES = (
    '/api/streams/',
    '/api/v1/stream/',
    '/px/hls/',
    '/api/clean-m3u8/',
)


def _check_stream_hotlink(request, dyn_cfg: dict):
    """Return a 403 JsonResponse if hotlink protection is active and Origin/Referer is disallowed."""
    hotlink_enabled = bool(getattr(settings, 'ENABLE_HOTLINK_PROTECTION', False)) or dyn_cfg.get('hotlink_protection', False)
    if not hotlink_enabled:
        return None

    # Miễn trừ hotlink protection cho request từ trusted internal proxy (Next.js SSR / Node proxy)
    if getattr(request, '_is_internal_proxy', False) or _verify_internal_proxy(request):
        return None

    current_host = (request.get_host() or '').split(':')[0].strip().lower()
    allowed = set(d.strip().lower() for d in getattr(settings, 'ALLOWED_STREAM_DOMAINS', []) if d.strip())
    allowed.update(d.strip().lower() for d in dyn_cfg.get('allowed_domains', []) if d.strip())
    allowed.update(['localhost', '127.0.0.1', current_host])
    
    # Core canonical domains always allowed by default
    allowed.update({'meophim.net', 'www.meophim.net', 'meophim.vip', 'www.meophim.vip'})

    for h in getattr(settings, 'ALLOWED_HOSTS', []):
        clean_h = h.strip().lower()
        if clean_h == '*':
            return None
        if clean_h:
            allowed.add(clean_h)

    for origin_attr in ('CORS_ALLOWED_ORIGINS', 'CSRF_TRUSTED_ORIGINS'):
        for entry in getattr(settings, origin_attr, []) or []:
            raw = str(entry or '').strip()
            if not raw:
                continue
            if '://' in raw:
                try:
                    host = (urlparse(raw).hostname or '').strip().lower()
                except Exception:
                    host = ''
            else:
                host = raw.split('/', 1)[0].split(':', 1)[0].strip().lower()
            if host and host not in ('*', '0.0.0.0'):
                allowed.add(host)

    for dom in getattr(settings, 'SITE_DOMAIN_LIST', []) or []:
        clean_dom = str(dom or '').strip().lstrip('.').lower()
        if clean_dom:
            allowed.add(clean_dom)
            allowed.add(f"www.{clean_dom}")
            allowed.add(f"cdn.{clean_dom}")

    if '*' in allowed or getattr(settings, 'ALLOW_ANY_HOST', False):
        return None

    referer = request.META.get('HTTP_REFERER', '')
    origin = request.META.get('HTTP_ORIGIN', '')
    ref_host = (urlparse(referer).hostname or '').lower() if referer else ''
    orig_host = (urlparse(origin).hostname or '').lower() if origin else ''

    # Cho phép internal requests vượt qua khi Referer / Origin rỗng hoặc thuộc subnet nội bộ
    if not ref_host and not orig_host:
        remote_addr = (request.META.get('REMOTE_ADDR') or '127.0.0.1').strip()
        if _is_internal_remote_ip(remote_addr):
            return None

    if ref_host and not _is_allowed_hotlink_host(ref_host, allowed):
        return JsonResponse({'detail': 'Hotlink prohibited'}, status=403)
    if orig_host and not _is_allowed_hotlink_host(orig_host, allowed):
        return JsonResponse({'detail': 'Hotlink prohibited'}, status=403)
    return None


class HotlinkProtectionMiddleware:
    """
    Lớp khiên bảo mật đa tầng (WAF, Anti-Hotlink & Hardening Middleware) cho MeoPhim:
    1. Chặn dò quét file nhạy cảm (.git, .env, db.sqlite3, wp-admin...).
    2. Chống Brute-force đăng nhập & Rate-Limit chống bot cào API.
    3. Chống Hotlink ăn cắp băng thông luồng phát HLS khi bật ENABLE_HOTLINK_PROTECTION / stream_hotlink_protection.
    4. Đồng bộ kiểm tra thu hồi phiên JWT (revoked_user_*, is_banned, session_revoked_at) & RBAC Admin.
    5. Ẩn thông tin máy chủ (Server banner) và gắn Security Headers chuẩn OWASP.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path_lower = request.path.lower()

        # 1. Chặn ngay các nỗ lực dò quét lỗ hổng / tải trộm source (.git, .env, sqlite3...)
        if any(pat in path_lower for pat in BLOCKED_PATH_PATTERNS):
            return HttpResponse(status=404)

        # 1a. Fast-path cho Single-CDN Proxy (/px/...) không bị rate-limit/maintenance/JWT overhead,
        #     nhưng vẫn áp dụng kiểm tra Anti-Hotlink cho /px/hls/ khi được bật.
        if path_lower.startswith('/px/'):
            if path_lower.startswith('/px/hls/') and request.method != 'OPTIONS':
                dyn_cfg_px = _get_middleware_dynamic_config()
                hotlink_resp = _check_stream_hotlink(request, dyn_cfg_px)
                if hotlink_resp is not None:
                    return _apply_security_headers(hotlink_resp, path_lower)
            response = self.get_response(request)
            return _apply_security_headers(response, path_lower)

        is_internal_proxy = _verify_internal_proxy(request)
        setattr(request, '_is_internal_proxy', is_internal_proxy)

        client_ip = get_client_ip(request)

        clean_ip = (client_ip or '').replace('::ffff:', '').strip().lower()
        is_local = (
            (getattr(settings, 'DEBUG', False) or getattr(settings, 'IS_RUNSERVER', False))
            and (clean_ip in ('127.0.0.1', '::1', 'localhost', 'testclient', '') or clean_ip.startswith('127.'))
        )

        # 1b. Kiểm tra IP Blacklist (Access Control) - cấm toàn diện các IP độc hại / crawler trái phép
        # (Ngoại trừ cả hai route login admin để nhất quán và tránh tự khóa khi cấu hình nhầm)
        blacklisted_ips = _get_blacklisted_ips()
        is_admin_login_route = (
            path_lower.startswith('/api/admin-suite/auth/login')
            or path_lower.startswith('/api/admin/auth/login')
        )
        if client_ip in blacklisted_ips and not is_admin_login_route:
            return JsonResponse(
                {'detail': 'Access Denied: Your IP address is blocked by MeoPhim Security Policy.'},
                status=403,
            )

        dyn_cfg = _get_middleware_dynamic_config()

        # 2. Chống Hotlink luồng phát trên toàn bộ stream routes (/api/streams/, /api/v1/stream/, /px/hls/, /api/clean-m3u8/)
        if request.method != 'OPTIONS' and any(path_lower.startswith(p) for p in _HOTLINK_PROTECTED_STREAM_PREFIXES):
            hotlink_resp = _check_stream_hotlink(request, dyn_cfg)
            if hotlink_resp is not None:
                return _apply_security_headers(hotlink_resp, path_lower)

        # 3. Kiểm tra Bearer Token hoặc HttpOnly Cookie nếu có gửi kèm & Bảo vệ nghiêm ngặt các API Quản Trị
        is_write_method = request.method in ('POST', 'PUT', 'PATCH', 'DELETE')
        is_admin_auth_gate = (
            path_lower.startswith('/api/admin-suite/auth/login')
            or path_lower.startswith('/api/admin-suite/auth/refresh')
            or path_lower.startswith('/api/admin/auth/login')
            or path_lower.startswith('/api/admin/auth/refresh')
        )
        is_admin_api = (
            ((path_lower.startswith('/api/admin-suite/') or path_lower.startswith('/api/admin/')) and not is_admin_auth_gate)
            or (path_lower.startswith('/api/appearance/') and is_write_method)
            or path_lower.startswith('/api/chat/admin/')
            or (path_lower.startswith('/api/chat/security-config/') and is_write_method)
            or path_lower.startswith('/api/ads/manage/')
            or (path_lower.startswith('/api/ads/') and is_write_method and not path_lower.endswith('/impression/') and not path_lower.endswith('/click/'))
            or path_lower.startswith('/api/users/update/')
            or path_lower.startswith('/api/users/delete/')
            or path_lower.startswith('/api/streams/local-upload/')
            or path_lower.startswith('/api/streams/presigned-upload/')
            or path_lower.startswith('/api/streams/transcode/')
        )

        _PROTECTED_AUTH_PREFIXES = (
            '/api/admin-suite/',
            '/api/admin/',
            '/api/users/profile',
            '/api/users/dashboard',
            '/api/users/bookmarks',
            '/api/users/watch-history',
            '/api/users/history',
            '/api/users/comments',
            '/api/users/session',
            '/api/users/notifications',
            '/api/users/wallet',
            '/api/wallet/',
            '/api/chat/community/post',
            '/api/chat/support',
            '/api/chat/p2p',
            '/api/chat/lookup',
            '/api/chat/admin',
        )
        is_public_chat_read = (
            request.method == 'GET'
            and (
                path_lower.startswith('/api/chat/community')
                or path_lower.startswith('/api/chat/security-config')
            )
            and not path_lower.startswith('/api/chat/community/post')
        )
        is_protected_auth_endpoint = (
            is_admin_api
            or (
                not is_public_chat_read
                and any(path_lower.startswith(prefix) for prefix in _PROTECTED_AUTH_PREFIXES)
                and not is_admin_auth_gate
            )
        )

        auth_header = request.META.get('HTTP_AUTHORIZATION', '')
        has_bearer = auth_header.startswith('Bearer ')
        has_cookie_token = bool(request.COOKIES.get('access_token'))
        is_valid_admin = False
        is_authenticated_non_admin = False

        if request.method != 'OPTIONS' and (is_admin_api or ((has_bearer or has_cookie_token) and path_lower.startswith('/api/'))):
            from core.authentication import CookieJWTAuthentication
            from rest_framework_simplejwt.exceptions import AuthenticationFailed
            auth = CookieJWTAuthentication()
            try:
                auth_res = auth.authenticate(request)
                if auth_res is None and getattr(request, '_force_auth_user', None) is not None:
                    auth_res = (request._force_auth_user, getattr(request, '_force_auth_token', None))
                if auth_res is not None:
                    user, token = auth_res
                    is_valid_user, is_admin_role = _verify_jwt_user_status(user, token)
                    if not is_valid_user:
                        if is_protected_auth_endpoint:
                            return JsonResponse(
                                {'detail': 'Phiên đăng nhập đã bị thu hồi hoặc tài khoản đã bị khóa.'},
                                status=401,
                            )
                        setattr(request, '_cached_jwt_auth', None)
                        raw_req = getattr(request, '_request', None)
                        if raw_req is not None:
                            setattr(raw_req, '_cached_jwt_auth', None)
                    else:
                        is_valid_admin = is_admin_role
                        is_authenticated_non_admin = not is_admin_role
            except AuthenticationFailed:
                if is_protected_auth_endpoint:
                    return JsonResponse(
                        {'detail': 'Phiên đăng nhập đã bị thu hồi hoặc tài khoản đã bị khóa.'},
                        status=401,
                    )
                # Public endpoint with stale/invalid cookie (e.g., user_id absent after DB switch):
                # leave request unauthenticated so DRF serves public AllowAny views normally.
                setattr(request, '_cached_jwt_auth', None)
                raw_req = getattr(request, '_request', None)
                if raw_req is not None:
                    setattr(raw_req, '_cached_jwt_auth', None)
                is_valid_admin = False
                is_authenticated_non_admin = False
            except Exception:
                is_valid_admin = False

            if is_admin_api and not is_valid_admin:
                if is_authenticated_non_admin or path_lower.startswith('/api/appearance/'):
                    return JsonResponse(
                        {'detail': 'Bạn không có quyền quản trị (Admin Permission Required).'},
                        status=403,
                    )
                return JsonResponse(
                    {'detail': 'Yêu cầu đăng nhập tài khoản Quản Trị Viên (Admin Authentication Required).'},
                    status=401,
                )

        # 3b. Chế độ Bảo Trì Toàn Hệ Thống (Maintenance Mode) cho các API public (miễn trừ Admin & Auth Login)
        if (
            dyn_cfg.get('maintenance_mode', False)
            and request.method != 'OPTIONS'
            and path_lower.startswith('/api/')
            and not is_admin_api
            and not is_valid_admin
            and not path_lower.startswith('/api/admin-suite/')
            and not path_lower.startswith('/api/users/login')
            and not path_lower.startswith('/api/health')
        ):
            return JsonResponse(
                {
                    'detail': dyn_cfg.get('maintenance_message') or 'Hệ thống đang bảo trì nâng cấp.',
                    'maintenance': True,
                },
                status=503,
            )

        # 4. Chống Brute-Force trên cổng Đăng nhập / Đăng ký / Refresh / OTP / Admin Login (Tăng nguyên tử trên security cache)
        rl_cache = cache if getattr(settings, 'IS_TESTING', False) else get_security_cache()
        normalized_path = path_lower if path_lower.endswith('/') else f"{path_lower}/"
        if not is_local and normalized_path in (
            '/api/users/login/',
            '/api/users/register/',
            '/api/users/token/refresh/',
            '/api/users/forgot-password/',
            '/api/users/reset-password/',
            '/api/admin-suite/auth/login/',
            '/api/admin-suite/auth/refresh/',
            '/api/admin/auth/login/',
            '/api/admin/auth/refresh/',
        ):
            auth_key = f"sec_auth_rl_{client_ip}"
            req_count = safe_incr_window(rl_cache, auth_key, timeout=60)
            if req_count > 30:
                return _apply_security_headers(
                    JsonResponse(
                        {'detail': 'Phát hiện truy cập bất thường. Vui lòng thử lại sau 1 phút.'},
                        status=429,
                    ),
                    path_lower,
                )

        # 4b. Giới hạn dung lượng (<= 16KB) & tốc độ (40 req/min/IP) riêng cho Telemetry APIs
        if (
            path_lower.startswith('/api/movies/telemetry/')
            or path_lower.startswith('/api/telemetry/')
            or path_lower.startswith('/api/v1/telemetry/')
        ):
            if request.method in ('POST', 'PUT', 'PATCH'):
                raw_cl = request.META.get('CONTENT_LENGTH')
                if raw_cl:
                    try:
                        if int(raw_cl) > _MAX_TELEMETRY_PAYLOAD_BYTES:
                            return _apply_security_headers(
                                JsonResponse(
                                    {'detail': 'Telemetry payload exceeds 16KB limit.'},
                                    status=413,
                                ),
                                path_lower,
                            )
                    except (ValueError, TypeError):
                        pass
                try:
                    if len(request.body) > _MAX_TELEMETRY_PAYLOAD_BYTES:
                        return _apply_security_headers(
                            JsonResponse(
                                {'detail': 'Telemetry payload exceeds 16KB limit.'},
                                status=413,
                            ),
                            path_lower,
                        )
                except Exception:
                    return _apply_security_headers(
                        JsonResponse({'detail': 'Invalid telemetry payload.'}, status=400),
                        path_lower,
                    )

            if not is_local:
                tel_key = f"sec_tel_rl_{client_ip}"
                tel_count = safe_incr_window(rl_cache, tel_key, timeout=60)
                if tel_count > _TELEMETRY_RATE_LIMIT_RPM:
                    return _apply_security_headers(
                        JsonResponse(
                            {'detail': 'Too many telemetry requests. Rate limit exceeded.'},
                            status=429,
                        ),
                        path_lower,
                    )

        # 5. Rate-limit chống Bot DDoS / Cào trộm API từ IP ngoài (Tăng nguyên tử trên security cache)
        # Miễn trừ hoàn toàn cho trusted internal proxy (Next.js SSR instance) để giải phóng bottleneck 10 req/s (600/min)
        if (
            not is_local
            and not is_internal_proxy
            and path_lower.startswith('/api/')
            and not path_lower.startswith('/api/health')
            and not path_lower.startswith('/health')
        ):
            api_key = f"sec_api_rl_{client_ip}"
            req_count = safe_incr_window(rl_cache, api_key, timeout=60)
            if req_count > 600:
                return _apply_security_headers(
                    JsonResponse(
                        {'detail': 'Too many requests. Rate limit exceeded.'},
                        status=429,
                    ),
                    path_lower,
                )

        response = self.get_response(request)

        # 6. Gắn các Header bảo mật chuẩn OWASP & ẩn thông tin Server
        return _apply_security_headers(response, path_lower)


MeoPhimSecurityMiddleware = HotlinkProtectionMiddleware
TrumPhimSecurityMiddleware = HotlinkProtectionMiddleware


_PUBLIC_CACHEABLE_API_EXACT_PATHS = frozenset({
    '/api/movies/filter/',
    '/api/movies/home/',
    '/api/movies/curated/',
    '/api/movies/trending/',
    '/api/movies/taxonomy/',
    '/api/site-config/',
    '/api/movies/site-config/',
    '/api/v1/layout/placements/',
})

_PUBLIC_CACHE_EXCLUDED_PREFIXES = (
    '/api/movies/telemetry/',
    '/api/users/',
    '/api/admin',
    '/api/mralex',
)

_PUBLIC_CACHE_EXCLUDED_SUBPATHS = (
    '/progress/',
    '/report/',
    '/comments/',
)

_NON_CACHEABLE_MOVIE_SLUGS = frozenset({
    'random',
    'telemetry',
    'progress',
    'report',
    'comments',
})


def _is_public_cacheable_api_path(path: str) -> bool:
    path_lower = (path or '').strip().lower()
    if not path_lower:
        return False
    normalized = path_lower if path_lower.endswith('/') else f'{path_lower}/'

    if any(normalized.startswith(prefix) for prefix in _PUBLIC_CACHE_EXCLUDED_PREFIXES):
        return False
    if any(seg in normalized for seg in _PUBLIC_CACHE_EXCLUDED_SUBPATHS):
        return False

    if normalized in _PUBLIC_CACHEABLE_API_EXACT_PATHS:
        return True
    if normalized.startswith('/api/site-config/'):
        return True
    if normalized.startswith('/api/movies/'):
        rest = normalized[len('/api/movies/'):].strip('/')
        if rest and '/' not in rest and rest not in _NON_CACHEABLE_MOVIE_SLUGS:
            return True
    return False


class PublicApiCacheControlMiddleware:
    """
    Phase 3: Edge Cache-Control middleware for public read-only GET APIs.
    - Authenticated requests (Authorization header or sessionid/access_token cookie)
      ALWAYS receive `Cache-Control: private, no-store` to prevent leaking user/VIP data.
    - Anonymous 200 OK responses without `no-store`/`private` receive
      `Cache-Control: public, s-maxage=60, stale-while-revalidate=300` and `Vary: Accept-Encoding`.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        if request.method not in ('GET', 'HEAD'):
            return response

        if not _is_public_cacheable_api_path(getattr(request, 'path', '')):
            return response

        auth_header = (request.META.get('HTTP_AUTHORIZATION') or '').strip()
        if not auth_header and hasattr(request, 'headers') and request.headers is not None:
            auth_header = (request.headers.get('Authorization') or '').strip()
        cookies = getattr(request, 'COOKIES', None) or {}
        has_auth = bool(
            auth_header
            or cookies.get('sessionid')
            or cookies.get('access_token')
        )

        if has_auth:
            response['Cache-Control'] = 'private, no-store'
            return response

        if getattr(response, 'status_code', None) == 200:
            existing_cc = (response.get('Cache-Control') or '').lower()
            if 'no-store' not in existing_cc and 'private' not in existing_cc:
                if not existing_cc.strip():
                    response['Cache-Control'] = 'public, s-maxage=60, stale-while-revalidate=300'
                patch_vary_headers(response, ('Accept-Encoding',))

        return response
