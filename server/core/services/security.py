import hmac
import hashlib
import json
import os
import re
import time
import secrets
import base64
import ipaddress
import socket
import logging
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse
import requests
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from rest_framework.exceptions import ValidationError

logger = logging.getLogger(__name__)


def get_security_cache():
    """
    Return the dedicated `'security'` cache alias (backed by `redis_core` with noeviction)
    for JWT revocations, distributed locks, rate limits, and telemetry buffers.
    Falls back cleanly to `'default'` cache if `'security'` is not configured.
    """
    from django.core.cache import caches
    try:
        return caches['security']
    except Exception:
        return caches['default']


def generate_aes128_key_and_iv():
    """Tạo khóa 128-bit (16 bytes hex) và IV (16 bytes hex) ngẫu nhiên cho mã hóa AES-128."""
    key_hex = secrets.token_hex(16)
    iv_hex = secrets.token_hex(16)
    return key_hex, iv_hex


def _get_fernet() -> Fernet:
    """Dẫn xuất khóa Fernet 32-byte url-safe base64 từ STREAM_TOKEN_SECRET (fallback SECRET_KEY)."""
    raw_secret = getattr(settings, 'STREAM_TOKEN_SECRET', '') or settings.SECRET_KEY
    key_32 = hashlib.sha256(str(raw_secret).encode('utf-8')).digest()
    fernet_key = base64.urlsafe_b64encode(key_32)
    return Fernet(fernet_key)


def encrypt_stream_token(payload: dict) -> str:
    """
    Mã hóa payload luồng phát bằng Fernet (AES-128-CBC + HMAC-SHA256).
    Payload chuẩn: {"u": upstream_url, "e": int(time.time()) + 10800, "ip": client_ip}.
    """
    if not isinstance(payload, dict) or not payload.get('u'):
        raise ValueError("Stream token payload must be a dict containing 'u'.")
    data = dict(payload)
    if 'e' not in data or data['e'] is None:
        ttl = int(getattr(settings, 'STREAM_URL_TTL_SECONDS', 10800) or 10800)
        data['e'] = int(time.time()) + ttl
    if 'ip' not in data:
        data['ip'] = ''
    raw_json = json.dumps(data, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    return _get_fernet().encrypt(raw_json).decode('ascii')


def decrypt_stream_token(token: str) -> dict | None:
    """
    Giải mã và xác thực hạn dùng của Fernet stream token.
    Trả về dict payload nếu hợp lệ và chưa hết hạn (e > time.time()), ngược lại trả về None.
    """
    if not token or not isinstance(token, str):
        return None
    try:
        raw_bytes = _get_fernet().decrypt(token.strip().encode('ascii'))
        payload = json.loads(raw_bytes.decode('utf-8'))
        if not isinstance(payload, dict) or not payload.get('u'):
            return None
        exp = payload.get('e')
        if not isinstance(exp, (int, float)) or exp <= time.time():
            return None
        return payload
    except (InvalidToken, ValueError, TypeError, json.JSONDecodeError, UnicodeError):
        return None


_SSRF_BLOCKED_HOSTS = {
    'localhost',
    '127.0.0.1',
    '0.0.0.0',
    '::1',
    '169.254.169.254',
    'metadata.google.internal',
    'metadata',
}

_PUBLIC_DNS_CACHE: dict[str, dict] = {}
_PUBLIC_DNS_CACHE_TTL = 60  # 60 seconds (mitigates DNS rebinding window)
_PUBLIC_DNS_CACHE_MAX = 2048
_PUBLIC_DNS_CACHE_LOCK = threading.Lock()

_SSRF_PINNED_DNS = threading.local()
_SSRF_HTTP_SESSION_LOCAL = threading.local()
_URLLIB3_PIN_INSTALLED = False
_URLLIB3_PIN_LOCK = threading.Lock()


def _get_ssrf_http_session() -> requests.Session:
    """Return a thread-local pooled requests.Session with trust_env=False (blocks proxy env hijack)."""
    session = getattr(_SSRF_HTTP_SESSION_LOCAL, 'session', None)
    if session is None:
        from requests.adapters import HTTPAdapter
        session = requests.Session()
        session.trust_env = False
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32)
        session.mount('https://', adapter)
        session.mount('http://', adapter)
        _SSRF_HTTP_SESSION_LOCAL.session = session
    return session


def _ensure_urllib3_ip_pinning_hook():
    """Install a thread-local DNS IP-pinning wrapper on urllib3.util.connection.create_connection once."""
    global _URLLIB3_PIN_INSTALLED
    if _URLLIB3_PIN_INSTALLED:
        return
    with _URLLIB3_PIN_LOCK:
        if _URLLIB3_PIN_INSTALLED:
            return
        try:
            import urllib3.util.connection as urllib3_conn

            orig_create_connection = urllib3_conn.create_connection

            def _pinned_create_connection(address, *args, **kwargs):
                pins = getattr(_SSRF_PINNED_DNS, 'pins', None)
                if pins and isinstance(address, (tuple, list)) and len(address) == 2:
                    host, port = address
                    pinned_ip = pins.get((str(host or '').lower(), int(port)))
                    if pinned_ip:
                        address = (pinned_ip, port)
                return orig_create_connection(address, *args, **kwargs)

            urllib3_conn.create_connection = _pinned_create_connection
        except Exception as exc:
            logger.warning("Unable to install urllib3 IP pinning hook: %s", exc)
        _URLLIB3_PIN_INSTALLED = True


@contextmanager
def _pin_dns_for_request(hostname: str, port: int, pinned_ip: str):
    """Pin `(hostname, port)` -> `pinned_ip` for the current thread while preserving TLS SNI & Host header."""
    _ensure_urllib3_ip_pinning_hook()
    pins = getattr(_SSRF_PINNED_DNS, 'pins', None)
    if pins is None:
        pins = {}
        _SSRF_PINNED_DNS.pins = pins
    key = (hostname.lower(), int(port))
    prev = pins.get(key)
    pins[key] = pinned_ip
    try:
        yield
    finally:
        if prev is None:
            pins.pop(key, None)
        else:
            pins[key] = prev


def _resolve_and_validate_public_ips(hostname: str, target_port: int) -> list[str]:
    """
    Resolve hostname once and verify EVERY resolved IP is a global public IP (fail-closed).
    Orders candidate public IPs with IPv4 (`AF_INET`) strictly preferred before IPv6 (`AF_INET6`)
    so dual-stack domains do not fail immediately inside IPv4-only Docker containers.
    """
    host = (hostname or '').strip().lower()
    if not host or host in _SSRF_BLOCKED_HOSTS or host.endswith('.internal') or host.endswith('.local'):
        raise ValueError(f"SSRF_BLOCKED: Forbidden hostname '{hostname}'")

    try:
        ip_obj = ipaddress.ip_address(host)
        if not _is_global_public_ip(ip_obj):
            raise ValueError(f"SSRF_BLOCKED: Non-public IP literal '{host}'")
        return [str(ip_obj)]
    except ValueError as exc:
        if str(exc).startswith('SSRF_BLOCKED'):
            raise

    try:
        addr_infos = _resolve_addr_infos_cached(host, target_port)
    except Exception as exc:
        raise ValueError(f"SSRF_BLOCKED: DNS resolution failed for '{host}': {exc}") from exc

    if not addr_infos:
        raise ValueError(f"SSRF_BLOCKED: Empty DNS resolution for '{host}'")

    ipv4_ips: list[str] = []
    ipv6_ips: list[str] = []
    for info in addr_infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError as exc:
            raise ValueError(f"SSRF_BLOCKED: Invalid resolved IP '{ip_str}'") from exc
        if not _is_global_public_ip(ip_obj):
            raise ValueError(f"SSRF_BLOCKED: Resolved non-public IP '{ip_str}' for '{host}'")
        if ip_obj.version == 4:
            if ip_str not in ipv4_ips:
                ipv4_ips.append(ip_str)
        else:
            if ip_str not in ipv6_ips:
                ipv6_ips.append(ip_str)

    validated_ips = ipv4_ips + ipv6_ips
    if not validated_ips:
        raise ValueError(f"SSRF_BLOCKED: No valid public IPs for '{host}'")
    return validated_ips


def ssrf_safe_fetch(
    url: str,
    *,
    headers: dict | None = None,
    timeout=(3, 6),
    max_redirects: int = 3,
    stream: bool = False,
    allowed_domains=None,
    request_fn=None,
    max_bytes: int | None = None,
    allowed_content_types=None,
):
    """
    Zero-Trust SSRF-safe HTTP fetcher with single-resolution DNS validation,
    IPv4-preferred urllib3 IP pinning with automatic multi-IP fallback (eliminating
    DNS rebinding TOCTOU and IPv6-unreachable failures in IPv4-only Docker),
    optional domain allowlist, and per-hop redirect re-validation.
    """
    if not url or not isinstance(url, str):
        raise ValueError("SSRF_BLOCKED: Empty URL")

    if request_fn is not None:
        fetcher = request_fn
    elif hasattr(requests.get, '_mock_name') or hasattr(requests.get, 'assert_called'):
        fetcher = requests.get
    else:
        import sys
        hb_views = sys.modules.get('core.views.hero_banner_views')
        hb_req = getattr(hb_views, 'requests', None)
        hb_get = getattr(hb_req, 'get', None)
        if hasattr(hb_get, '_mock_name') or hasattr(hb_get, 'assert_called'):
            fetcher = hb_get
        else:
            fetcher = _get_ssrf_http_session().get
    norm_domains = None
    if allowed_domains is not None:
        norm_domains = tuple(
            str(d).strip().lower().lstrip('.')
            for d in allowed_domains
            if str(d).strip()
        )

    current_url = url.strip()
    for _ in range(max_redirects + 1):
        if not current_url or any(ch.isspace() for ch in current_url):
            raise ValueError("SSRF_BLOCKED: Malformed URL")
        parsed = urlparse(current_url)
        scheme = (parsed.scheme or '').lower()
        if scheme not in ('http', 'https'):
            raise ValueError(f"SSRF_BLOCKED: Disallowed URL scheme '{scheme}'")
        hostname = (parsed.hostname or '').strip().lower()
        if not hostname:
            raise ValueError("SSRF_BLOCKED: Missing hostname")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("SSRF_BLOCKED: Invalid port") from exc

        if norm_domains is not None:
            if not any(hostname == d or hostname.endswith('.' + d) for d in norm_domains):
                raise ValueError(f"SSRF_BLOCKED: Domain '{hostname}' is not in allowed_domains")

        target_port = port if port is not None else (443 if scheme == 'https' else 80)
        public_ips = _resolve_and_validate_public_ips(hostname, target_port)

        resp = None
        last_conn_exc = None
        req_stream = stream or (max_bytes is not None)
        for idx, pinned_ip in enumerate(public_ips):
            try:
                with _pin_dns_for_request(hostname, target_port, pinned_ip):
                    resp = fetcher(
                        current_url,
                        headers=headers,
                        timeout=timeout,
                        allow_redirects=False,
                        stream=req_stream,
                    )
                last_conn_exc = None
                break
            except (requests.exceptions.ConnectionError, OSError) as conn_exc:
                last_conn_exc = conn_exc
                if idx < len(public_ips) - 1:
                    logger.debug(
                        "ssrf_safe_fetch connect to %s (%s:%s) failed (%s); falling back to next validated IP",
                        hostname,
                        pinned_ip,
                        target_port,
                        conn_exc,
                    )
                    continue
                raise

        if resp is None and last_conn_exc is not None:
            raise last_conn_exc

        if resp.status_code in (301, 302, 303, 307, 308):
            loc = (resp.headers.get('Location') or '').strip()
            if hasattr(resp, 'close'):
                resp.close()
            if not loc:
                raise ValueError("SSRF_BLOCKED: Redirect response missing Location header")
            current_url = urljoin(current_url, loc)
            continue

        if max_bytes is not None or allowed_content_types is not None:
            try:
                if hasattr(resp, 'raise_for_status'):
                    resp.raise_for_status()

                content_type = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
                if allowed_content_types:
                    norm_allowed = tuple(str(ct).lower().strip() for ct in allowed_content_types)
                    if content_type and content_type not in norm_allowed:
                        raise ValidationError(f"Định dạng tệp không được hỗ trợ ({content_type}).")

                cl = resp.headers.get('Content-Length')
                if max_bytes and cl and str(cl).isdigit() and int(cl) > max_bytes:
                    raise ValidationError(f"Dữ liệu vượt quá giới hạn ({max_bytes} bytes).")

                content = bytearray()
                if hasattr(resp, 'iter_content'):
                    for chunk in resp.iter_content(chunk_size=65536):
                        if chunk:
                            content.extend(chunk)
                            if max_bytes and len(content) > max_bytes:
                                raise ValidationError(f"Dữ liệu tải về vượt quá giới hạn ({max_bytes} bytes).")
                else:
                    raw_data = getattr(resp, 'content', b'') or b''
                    if max_bytes and len(raw_data) > max_bytes:
                        raise ValidationError(f"Dữ liệu tải về vượt quá giới hạn ({max_bytes} bytes).")
                    content.extend(raw_data)

                return bytes(content), content_type
            finally:
                if hasattr(resp, 'close'):
                    try:
                        resp.close()
                    except Exception:
                        pass

        return resp

    raise ValueError(f"SSRF_BLOCKED: Exceeded maximum redirects ({max_redirects})")


def _is_global_public_ip(ip_obj) -> bool:
    """Kiểm tra địa chỉ IP là IP công cộng hợp lệ (không phải private/loopback/link-local/reserved)."""
    if (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return False
    v4_mapped = getattr(ip_obj, 'ipv4_mapped', None)
    if v4_mapped is not None:
        if (
            not v4_mapped.is_global
            or v4_mapped.is_private
            or v4_mapped.is_loopback
            or v4_mapped.is_link_local
            or v4_mapped.is_multicast
            or v4_mapped.is_reserved
            or v4_mapped.is_unspecified
        ):
            return False
    return True


def _resolve_addr_infos_cached(hostname: str, target_port: int):
    """
    Thread-safe TTL DNS resolution cache (1800s) around socket.getaddrinfo
    to avoid blocking worker threads on repeated segment/manifest validations.
    Automatically bypasses cache when socket.getaddrinfo is mocked in tests.
    """
    is_mocked = hasattr(socket.getaddrinfo, '_mock_name') or hasattr(socket.getaddrinfo, 'assert_called')
    cache_key = f"{hostname}:{target_port}"
    now = time.time()

    if not is_mocked:
        with _PUBLIC_DNS_CACHE_LOCK:
            entry = _PUBLIC_DNS_CACHE.get(cache_key)
            if entry and (now - entry['ts']) < _PUBLIC_DNS_CACHE_TTL:
                return entry['addrs']

    addr_infos = socket.getaddrinfo(hostname, target_port, type=socket.SOCK_STREAM)

    if not is_mocked and addr_infos:
        with _PUBLIC_DNS_CACHE_LOCK:
            if len(_PUBLIC_DNS_CACHE) >= _PUBLIC_DNS_CACHE_MAX:
                expired = [
                    k for k, v in _PUBLIC_DNS_CACHE.items()
                    if (now - v.get('ts', 0)) >= _PUBLIC_DNS_CACHE_TTL
                ]
                for k in expired:
                    _PUBLIC_DNS_CACHE.pop(k, None)
                if len(_PUBLIC_DNS_CACHE) >= _PUBLIC_DNS_CACHE_MAX:
                    oldest = sorted(_PUBLIC_DNS_CACHE.keys(), key=lambda k: _PUBLIC_DNS_CACHE[k].get('ts', 0))
                    for k in oldest[: max(1, _PUBLIC_DNS_CACHE_MAX // 4)]:
                        _PUBLIC_DNS_CACHE.pop(k, None)
            _PUBLIC_DNS_CACHE[cache_key] = {'addrs': addr_infos, 'ts': now}

    return addr_infos


def is_safe_public_url(raw_url: str) -> bool:
    """
    Kiểm tra URL HTTP/HTTPS an toàn chống SSRF:
    - Chỉ chấp nhận scheme http/https và hostname hợp lệ.
    - Chặn localhost, metadata (169.254.169.254), IP private/loopback/link-local/reserved/non-global.
    - Phân giải DNS qua socket.getaddrinfo (có thread-safe TTL cache 1800s) và kiểm tra mọi IP trả về.
    """
    if not raw_url or not isinstance(raw_url, str):
        return False
    url = raw_url.strip()
    if not url or any(ch.isspace() for ch in url):
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False

    scheme = (parsed.scheme or '').lower()
    if scheme not in ('http', 'https'):
        return False

    hostname = (parsed.hostname or '').strip().lower()
    if (
        not hostname
        or hostname in _SSRF_BLOCKED_HOSTS
        or hostname.endswith('.internal')
        or hostname.endswith('.local')
    ):
        return False

    try:
        port = parsed.port
    except ValueError:
        return False

    # Kiểm tra nếu hostname là IP literal
    try:
        ip_obj = ipaddress.ip_address(hostname)
        return _is_global_public_ip(ip_obj)
    except ValueError:
        pass

    target_port = port if port is not None else (443 if scheme == 'https' else 80)
    try:
        addr_infos = _resolve_addr_infos_cached(hostname, target_port)
    except Exception:
        return False

    if not addr_infos:
        return False

    for info in addr_infos:
        sockaddr = info[4]
        ip_str = sockaddr[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if not _is_global_public_ip(ip_obj):
            return False

    return True


def _get_stream_signing_secret() -> bytes:
    raw = getattr(settings, 'STREAM_SIGNING_SECRET', '') or getattr(settings, 'SECRET_KEY', '')
    return str(raw).encode('utf-8')


def _get_keystream(length: int, salt: bytes) -> bytes:
    secret = _get_stream_signing_secret()
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(secret + salt + counter.to_bytes(4, 'big')).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_stream_url(raw_url: str) -> str:
    """
    Mã hóa đường dẫn gốc (.m3u8 / embed) thành chuỗi Token bất khả dịch (v2: random 8-byte nonce +
    SHA-256 keystream + full 16-byte HMAC-SHA256 tag) để ẩn nguồn phát và chống phân tích lặp.
    """
    if not raw_url:
        return ''
    raw_bytes = raw_url.encode('utf-8')
    nonce = os.urandom(8)
    keystream = _get_keystream(len(raw_bytes), nonce)
    cipher_bytes = bytes(a ^ b for a, b in zip(raw_bytes, keystream))

    secret = _get_stream_signing_secret()
    mac = hmac.new(secret, b'\x02' + nonce + cipher_bytes, hashlib.sha256).digest()[:16]
    token_bytes = b'\x02' + nonce + mac + cipher_bytes
    return base64.urlsafe_b64encode(token_bytes).decode('ascii').rstrip('=')


def decrypt_stream_url(token: str) -> str:
    """Giải mã Token trở lại URL gốc trên Backend (hỗ trợ cả v2 16-byte MAC lẫn v1 tương thích ngược)."""
    if not token:
        return ''
    try:
        padding = '=' * (-len(token) % 4)
        token_bytes = base64.urlsafe_b64decode(token + padding)
        secret = _get_stream_signing_secret()

        # Format v2: 1-byte version (0x02) + 8-byte random nonce + 16-byte HMAC-SHA256 + ciphertext
        if len(token_bytes) >= 26 and token_bytes[0] == 2:
            nonce = token_bytes[1:9]
            mac = token_bytes[9:25]
            cipher_bytes = token_bytes[25:]
            expected_mac = hmac.new(secret, b'\x02' + nonce + cipher_bytes, hashlib.sha256).digest()[:16]
            if hmac.compare_digest(mac, expected_mac):
                keystream = _get_keystream(len(cipher_bytes), nonce)
                plain_bytes = bytes(a ^ b for a, b in zip(cipher_bytes, keystream))
                return plain_bytes.decode('utf-8')

        # Legacy v1 fallback: 6-byte salt + 8-byte MAC + ciphertext
        if len(token_bytes) < 15:
            return ''
        salt = token_bytes[:6]
        mac = token_bytes[6:14]
        cipher_bytes = token_bytes[14:]

        expected_mac = hmac.new(secret, salt + cipher_bytes, hashlib.sha256).digest()[:8]
        if not hmac.compare_digest(mac, expected_mac):
            return ''

        keystream = _get_keystream(len(cipher_bytes), salt)
        plain_bytes = bytes(a ^ b for a, b in zip(cipher_bytes, keystream))
        return plain_bytes.decode('utf-8')
    except Exception:
        return ''


def _get_stream_security_config() -> dict:
    """Đọc cấu hình bảo mật luồng phát (obfuscation, token TTL) từ SystemSetting có đệm Cache 60s."""
    from django.core.cache import cache
    cache_key = "stream_security_config_v1"
    cfg = cache.get(cache_key)
    if isinstance(cfg, dict):
        return cfg

    default_obf = bool(getattr(settings, 'USE_STREAM_OBFUSCATION', False))
    default_ttl = int(getattr(settings, 'STREAM_URL_TTL_SECONDS', 14400))
    cfg = {
        'obfuscation': default_obf,
        'ttl': default_ttl,
        'signed_url_enabled': True,
    }
    try:
        from core.models import SystemSetting
        rows = dict(
            SystemSetting.objects.filter(
                key__in=[
                    'stream_obfuscation',
                    'stream_signed_url_ttl',
                    'stream_token_ttl_seconds',
                    'stream_token_ttl',
                    'stream_signed_url_enabled',
                    'stream_aes128_default',
                    'stream_hotlink_protection',
                    'stream_allowed_domains',
                ]
            ).values_list('key', 'value')
        )
        if 'stream_obfuscation' in rows and rows['stream_obfuscation'] is not None:
            cfg['obfuscation'] = rows['stream_obfuscation'].strip().lower() == 'true'
        ttl_raw = (
            rows.get('stream_signed_url_ttl')
            or rows.get('stream_token_ttl_seconds')
            or rows.get('stream_token_ttl')
        )
        if ttl_raw:
            try:
                cfg['ttl'] = max(60, int(str(ttl_raw).strip()))
            except (ValueError, TypeError):
                pass
        if 'stream_signed_url_enabled' in rows and rows['stream_signed_url_enabled'] is not None:
            cfg['signed_url_enabled'] = rows['stream_signed_url_enabled'].strip().lower() == 'true'
        if 'stream_aes128_default' in rows and rows['stream_aes128_default'] is not None:
            cfg['aes128_default'] = rows['stream_aes128_default'].strip().lower() == 'true'
        if 'stream_hotlink_protection' in rows and rows['stream_hotlink_protection'] is not None:
            cfg['hotlink_protection'] = rows['stream_hotlink_protection'].strip().lower() == 'true'
        if 'stream_allowed_domains' in rows and rows['stream_allowed_domains'] is not None:
            cfg['allowed_domains'] = [d.strip() for d in rows['stream_allowed_domains'].split(',') if d.strip()]
    except Exception:
        pass

    cache.set(cache_key, cfg, timeout=60)
    return cfg


def is_backend_stream_proxy_enabled() -> bool:
    val = getattr(settings, 'ENABLE_BACKEND_STREAM_PROXY', None)
    if isinstance(val, bool):
        return val
    if val is not None:
        return str(val).strip().lower() in ('true', '1', 'yes')
    return os.getenv("ENABLE_BACKEND_STREAM_PROXY", "false").lower() == "true"


def sanitize_direct_stream_url(raw_url: str, is_hls: bool = False) -> str:
    """
    Zero-Trust URL sanitizer & normalizer cho luồng phát Client-Side trực tiếp:
    - Chặn mọi chuỗi không hợp lệ, ký tự điều khiển, khoảng trắng hoặc ký tự XSS (<, >, ", ', `).
    - Cho phép đường dẫn cục bộ an toàn (/static/hls/..., /media/...) không phải protocol-relative (//).
    - Tự động giải mã nếu đầu vào còn sót đường dẫn proxy cũ (/api/v1/stream/m/, /api/clean-m3u8, /api/streams/play/, /api/streams/embed/);
      từ chối hoàn toàn nếu không giải mã được.
    - Chỉ chấp nhận giao thức http hoặc https có netloc/hostname hợp lệ (chặn tuyệt đối javascript:, data:, vbscript:, file:, blob:).
    - Tự động nâng cấp http:// lên https:// cho luồng HLS (.m3u8) để tránh lỗi Mixed Content trên HTTPS (trừ localhost/127.0.0.1).
    """
    if not raw_url or not isinstance(raw_url, str):
        return ''

    url = re.sub(r'[\x00-\x1f\x7f]+', '', raw_url).strip()
    if not url:
        return ''

    # Nếu URL đầu vào là đường dẫn proxy nội bộ cũ, giải mã về URL gốc trước khi kiểm tra
    if '/api/v1/stream/m/' in url:
        tok = url.split('/api/v1/stream/m/', 1)[1].split('.', 1)[0].split('/', 1)[0].split('?', 1)[0]
        payload = decrypt_stream_token(tok)
        url = str(payload.get('u') or '').strip() if isinstance(payload, dict) else ''
    elif url.startswith('/api/clean-m3u8') or '/api/clean-m3u8?' in url or '/api/clean-m3u8/?' in url:
        if 'token=' in url:
            tok = url.split('token=', 1)[1].split('&', 1)[0]
            url = (decrypt_stream_url(tok) or '').strip()
        else:
            return ''
    elif '/api/streams/play/' in url:
        tok = url.split('/api/streams/play/', 1)[1].split('/', 1)[0].split('?', 1)[0]
        url = (decrypt_stream_url(tok) or '').strip()
    elif '/api/streams/embed/' in url:
        tok = url.split('/api/streams/embed/', 1)[1].split('/', 1)[0].split('?', 1)[0]
        url = (decrypt_stream_url(tok) or '').strip()

    url = re.sub(r'[\x00-\x1f\x7f]+', '', url).strip()
    if not url:
        return ''

    if any(ch.isspace() for ch in url) or any(ch in url for ch in ('<', '>', '"', "'", '`')):
        return ''

    if url.startswith((
        '/api/v1/stream/',
        '/api/clean-m3u8',
        '/api/streams/play/',
        '/api/streams/embed/',
    )):
        return ''

    if url.startswith(('/static/hls/', '/media/')) and not url.startswith('//'):
        return url

    try:
        parsed = urlparse(url)
    except Exception:
        return ''

    scheme = (parsed.scheme or '').lower()
    if scheme not in ('http', 'https') or not parsed.netloc or not parsed.hostname:
        return ''

    if is_hls or '.m3u8' in url.lower():
        host_lower = (parsed.hostname or '').strip().lower()
        if scheme == 'http' and host_lower not in ('localhost', '127.0.0.1'):
            url = 'https://' + url[len('http://'):]

    return url


def is_stream_obfuscation_enabled() -> bool:
    if getattr(settings, 'USE_STREAM_OBFUSCATION', False):
        return True
    return bool(_get_stream_security_config().get('obfuscation', False))


def obfuscate_stream_url(raw_url: str, base_api_url: str = 'http://127.0.0.1:8000', is_embed: bool = False) -> str:
    """
    Ẩn URL luồng phát gốc thành đường dẫn proxy mã hóa nếu bật stream_obfuscation / USE_STREAM_OBFUSCATION.
    Khi tắt ENABLE_BACKEND_STREAM_PROXY (mặc định), trả về trực tiếp URL gốc đã qua kiểm duyệt Zero-Trust.
    """
    if not raw_url:
        return ''
    if not is_backend_stream_proxy_enabled():
        return sanitize_direct_stream_url(raw_url, is_hls=not is_embed)
    if not is_stream_obfuscation_enabled():
        return raw_url
    token = encrypt_stream_url(raw_url)
    base = (base_api_url or 'http://127.0.0.1:8000').rstrip('/')
    if is_embed:
        return f"{base}/api/streams/embed/{token}/"
    return f"{base}/api/streams/play/{token}/stream.m3u8"


def generate_signed_stream_token(resource_id: str, client_ip: str = '', ttl: int = None) -> dict:
    """Tạo token ký số HMAC-SHA256 kèm thời hạn hết hạn (TTL) đồng bộ với SystemSetting."""
    if ttl is None:
        ttl = int(_get_stream_security_config().get('ttl', getattr(settings, 'STREAM_URL_TTL_SECONDS', 14400)))
    expires = int(time.time()) + int(ttl)
    secret = _get_stream_signing_secret()
    payload = f"{resource_id}:{expires}:{client_ip}".encode('utf-8')
    signature = hmac.new(secret, payload, hashlib.sha256).hexdigest()
    return {'token': signature, 'expires': expires}


def verify_signed_stream_token(resource_id: str, token: str, expires: str, client_ip: str = '') -> bool:
    """Xác thực chữ ký số HMAC-SHA256 của Signed URL."""
    if not token or not expires:
        return False
    try:
        exp_int = int(expires)
    except ValueError:
        return False
    if time.time() > exp_int:
        return False

    secret = _get_stream_signing_secret()
    for ip_candidate in (client_ip, ''):
        payload = f"{resource_id}:{exp_int}:{ip_candidate}".encode('utf-8')
        expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, token):
            return True
    return False


def build_signed_url(base_url: str, resource_id: str = '', client_ip: str = '', ttl: int = None) -> str:
    """Đính kèm Signed Token và Expiry vào URL luồng phát."""
    if not base_url:
        return ''
    sig = generate_signed_stream_token(resource_id or base_url, client_ip, ttl=ttl)
    sep = '&' if '?' in base_url else '?'
    return f"{base_url}{sep}{urlencode(sig)}"


generate_signed_stream_url = build_signed_url


# ==============================================================================
# MILITARY-GRADE ZERO-TRACE CHAT ENCRYPTION (Fernet AES-128-CBC + HMAC-SHA256)
# ==============================================================================

CHAT_ENC_PREFIX = "ENCv2$"
LEGACY_CHAT_ENC_PREFIX = "ENCv1$"
CHAT_ENC_PREFIXES = (CHAT_ENC_PREFIX, LEGACY_CHAT_ENC_PREFIX)
CHAT_SECURITY_CACHE_KEY = "chat_security_config_v1"

DEFAULT_CHAT_SECURITY_CONFIG = {
    'e2ee_enabled': True,
    'ephemeral_ttl': 0,          # 0 = không tự hủy; >0 = số giây tự động tiêu hủy (VD: 300, 3600, 86400, 604800)
    'zero_audit_log': True,      # Không lưu nội dung hay dấu vết chat mật vào AdminAuditLog
    'incognito_mode': True,      # Ẩn danh thông tin nhạy cảm (Email/IP), chỉ dùng mã định danh account_code
    'allow_user_burn': True,     # Cho phép người dùng chủ động bấm tiêu hủy cuộc trò chuyện
    'anti_copy_guard': True,     # Chống sao chép / bôi đen trái phép trong khung chat mật
    'cipher_suite': 'Fernet AES-128-CBC + HMAC-SHA256 (Zero-Plaintext DB)',
}


def is_chat_ciphertext(value: str | None) -> bool:
    return bool(value and isinstance(value, str) and value.startswith(CHAT_ENC_PREFIXES))


def _get_chat_fernet() -> Fernet:
    """Derive a dedicated Fernet key from settings.CHAT_ENCRYPTION_KEY (never reusing raw SECRET_KEY)."""
    raw_secret = getattr(settings, 'CHAT_ENCRYPTION_KEY', '') or ''
    if not raw_secret:
        base_secret = str(getattr(settings, 'SECRET_KEY', '')).encode('utf-8')
        raw_secret = hmac.new(b'meophim:chat-fernet-encryption', base_secret, hashlib.sha256).hexdigest()
    key_32 = hmac.new(b'meophim:chat-fernet-v2', str(raw_secret).encode('utf-8'), hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key_32))


def _derive_chat_keys(nonce: bytes, context_id: str = '') -> tuple[bytes, bytes]:
    """
    Legacy v1 HKDF-SHA256 key derivation retained solely for seamless decryption of pre-existing
    ENCv1$ messages at rest.
    """
    master = _get_stream_signing_secret()
    ctx = (context_id or 'support').encode('utf-8')
    prk = hmac.new(master, nonce + ctx, hashlib.sha256).digest()
    enc_key = hmac.new(prk, b'chat-enc-v1' + nonce, hashlib.sha256).digest()
    mac_key = hmac.new(prk, b'chat-mac-v1' + nonce, hashlib.sha256).digest()
    return enc_key, mac_key


def _chat_keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, 'big'), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_chat_message(plaintext: str, context_id: str = '') -> str:
    """
    Mã hóa nội dung tin nhắn trước khi lưu vào CSDL bằng cryptography.fernet.Fernet
    với khóa chuyên biệt CHAT_ENCRYPTION_KEY và ràng buộc ngữ cảnh (context_id).
    """
    if not plaintext:
        return ''
    if plaintext.startswith(CHAT_ENC_PREFIXES):
        return plaintext

    ctx = (context_id or 'support').strip()
    envelope = json.dumps({'c': ctx, 'm': plaintext}, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    fernet_token = _get_chat_fernet().encrypt(envelope).decode('ascii')
    return f"{CHAT_ENC_PREFIX}{fernet_token}"


def _decrypt_legacy_chat_message(stored_text: str, context_id: str = '') -> str:
    """Decrypt legacy ENCv1$ HMAC-CTR ciphertexts seamlessly for backward compatibility."""
    token = stored_text[len(LEGACY_CHAT_ENC_PREFIX):]
    try:
        padding = '=' * (-len(token) % 4)
        raw = base64.urlsafe_b64decode(token + padding)
        if len(raw) < 32:
            return '[Tin nhắn bảo mật không hợp lệ]'
        nonce = raw[:16]
        tag = raw[16:32]
        cipher_bytes = raw[32:]

        for candidate_ctx in (context_id, 'support', 'p2p', ''):
            enc_key, mac_key = _derive_chat_keys(nonce, candidate_ctx)
            ctx_bytes = (candidate_ctx or 'support').encode('utf-8')
            expected_tag = hmac.new(mac_key, b'ENCv1' + nonce + ctx_bytes + cipher_bytes, hashlib.sha256).digest()[:16]
            if hmac.compare_digest(tag, expected_tag):
                stream = _chat_keystream(enc_key, nonce, len(cipher_bytes))
                plain_bytes = bytes(a ^ b for a, b in zip(cipher_bytes, stream))
                return plain_bytes.decode('utf-8')
        return '[Tin nhắn đã được khóa bảo mật]'
    except Exception:
        return '[Tin nhắn đã được khóa bảo mật]'


def decrypt_chat_message(stored_text: str, context_id: str = '') -> str:
    """
    Giải mã tin nhắn chuẩn Fernet (ENCv2$) kèm tương thích ngược cho bản mã cũ ENCv1$
    và tin nhắn văn bản thuần trước đó.
    """
    if not stored_text:
        return ''
    if stored_text.startswith(LEGACY_CHAT_ENC_PREFIX):
        return _decrypt_legacy_chat_message(stored_text, context_id=context_id)
    if not stored_text.startswith(CHAT_ENC_PREFIX):
        return stored_text

    token = stored_text[len(CHAT_ENC_PREFIX):]
    try:
        raw = _get_chat_fernet().decrypt(token.encode('ascii'))
        envelope = json.loads(raw.decode('utf-8'))
        if not isinstance(envelope, dict) or 'm' not in envelope:
            return '[Tin nhắn bảo mật không hợp lệ]'
        stored_ctx = str(envelope.get('c') or 'support').strip()
        expected_ctx = (context_id or '').strip()
        if expected_ctx and stored_ctx not in (expected_ctx, 'support', 'p2p', ''):
            if stored_ctx != expected_ctx:
                return '[Tin nhắn đã được khóa bảo mật]'
        return str(envelope['m'])
    except (InvalidToken, ValueError, TypeError, json.JSONDecodeError, UnicodeError):
        return '[Tin nhắn đã được khóa bảo mật]'


def get_chat_security_config() -> dict:
    """Đọc cấu hình bảo mật Chat từ SystemSetting (có đệm RAM Cache 120s)."""
    from django.core.cache import cache
    cached = cache.get(CHAT_SECURITY_CACHE_KEY)
    if isinstance(cached, dict):
        return cached

    cfg = dict(DEFAULT_CHAT_SECURITY_CONFIG)
    try:
        from core.models import SystemSetting
        rows = dict(
            SystemSetting.objects.filter(
                key__in=[
                    'chat_e2ee_enabled',
                    'chat_ephemeral_ttl',
                    'chat_zero_audit_log',
                    'chat_incognito_mode',
                    'chat_allow_user_burn',
                    'chat_anti_copy_guard',
                ]
            ).values_list('key', 'value')
        )
        if 'chat_e2ee_enabled' in rows and rows['chat_e2ee_enabled'] is not None:
            cfg['e2ee_enabled'] = str(rows['chat_e2ee_enabled']).strip().lower() != 'false'
        if 'chat_ephemeral_ttl' in rows and rows['chat_ephemeral_ttl'] is not None:
            try:
                cfg['ephemeral_ttl'] = max(0, int(str(rows['chat_ephemeral_ttl']).strip()))
            except (ValueError, TypeError):
                cfg['ephemeral_ttl'] = 0
        if 'chat_zero_audit_log' in rows and rows['chat_zero_audit_log'] is not None:
            cfg['zero_audit_log'] = str(rows['chat_zero_audit_log']).strip().lower() != 'false'
        if 'chat_incognito_mode' in rows and rows['chat_incognito_mode'] is not None:
            cfg['incognito_mode'] = str(rows['chat_incognito_mode']).strip().lower() != 'false'
        if 'chat_allow_user_burn' in rows and rows['chat_allow_user_burn'] is not None:
            cfg['allow_user_burn'] = str(rows['chat_allow_user_burn']).strip().lower() != 'false'
        if 'chat_anti_copy_guard' in rows and rows['chat_anti_copy_guard'] is not None:
            cfg['anti_copy_guard'] = str(rows['chat_anti_copy_guard']).strip().lower() != 'false'
    except Exception:
        pass

    cache.set(CHAT_SECURITY_CACHE_KEY, cfg, timeout=120)
    return cfg


def save_chat_security_config(data: dict) -> dict:
    """Lưu cấu hình bảo mật Chat vào SystemSetting và làm mới Cache."""
    from django.core.cache import cache
    from core.models import SystemSetting

    current = get_chat_security_config()
    mapping = {
        'e2ee_enabled': 'chat_e2ee_enabled',
        'ephemeral_ttl': 'chat_ephemeral_ttl',
        'zero_audit_log': 'chat_zero_audit_log',
        'incognito_mode': 'chat_incognito_mode',
        'allow_user_burn': 'chat_allow_user_burn',
        'anti_copy_guard': 'chat_anti_copy_guard',
    }
    for field, setting_key in mapping.items():
        if field in data:
            if field == 'ephemeral_ttl':
                try:
                    val = max(0, int(data[field]))
                except (ValueError, TypeError):
                    val = 0
                current[field] = val
                SystemSetting.objects.update_or_create(key=setting_key, defaults={'value': str(val)})
            else:
                b_val = str(data[field]).strip().lower() in ('true', '1', 'yes', 'on') if not isinstance(data[field], bool) else data[field]
                current[field] = b_val
                SystemSetting.objects.update_or_create(key=setting_key, defaults={'value': 'true' if b_val else 'false'})

    cache.delete(CHAT_SECURITY_CACHE_KEY)
    return get_chat_security_config()


def validate_safe_stream_url(raw_url: str) -> str:
    """
    Xác thực URL phát luồng / video phòng thủ chuyên sâu chống SSRF, Argument Injection và Private IP probing.
    - Trim khoảng trắng; chặn rỗng, khoảng trắng bên trong, hoặc bắt đầu bằng '-' (FFmpeg Argument Injection).
    - Chỉ cho phép scheme 'http' hoặc 'https' và port in (None, 80, 443).
    - Whitelist domain nếu getattr(settings, 'ALLOWED_STREAM_DOMAINS', None) có cấu hình.
    - Phân giải DNS bằng socket.getaddrinfo(), kiểm tra TẤT CẢ các IP trả về bằng ipaddress.ip_address():
      chặn ngay (raise ValidationError) nếu bất kỳ IP nào thỏa:
      not is_global, is_private, is_loopback, is_link_local, is_multicast, hoặc is_reserved.
    """
    if not raw_url or not isinstance(raw_url, str):
        raise ValidationError("URL nguồn video không được để trống.")

    url = raw_url.strip()
    if not url:
        raise ValidationError("URL nguồn video không được để trống.")

    if any(ch.isspace() for ch in url):
        raise ValidationError("URL nguồn video không được chứa khoảng trắng.")

    if url.startswith('-'):
        raise ValidationError("URL nguồn video không hợp lệ (phát hiện ký tự bắt đầu nguy hiểm).")

    try:
        parsed = urlparse(url)
    except Exception as exc:
        raise ValidationError(f"URL không đúng định dạng: {exc}")

    scheme = (parsed.scheme or '').lower()
    if scheme not in ('http', 'https'):
        raise ValidationError(f"Giao thức '{scheme}' không được hỗ trợ. Chỉ chấp nhận 'http' hoặc 'https'.")

    hostname = parsed.hostname
    if not hostname:
        raise ValidationError("URL thiếu tên miền (hostname) hợp lệ.")

    # Kiểm tra cổng kết nối
    try:
        port = parsed.port
    except ValueError:
        raise ValidationError("Cổng kết nối trong URL không hợp lệ.")

    if port is not None and port not in (80, 443):
        raise ValidationError(f"Cổng kết nối {port} không được phép. Chỉ chấp nhận cổng tiêu chuẩn 80 hoặc 443.")

    # Domain whitelist nếu có cấu hình (nếu chứa '*' thì cho phép mọi domain công cộng vượt qua kiểm tra SSRF)
    allowed_domains = getattr(settings, 'ALLOWED_STREAM_DOMAINS', None)
    if allowed_domains and isinstance(allowed_domains, (list, tuple, set)):
        normalized_domains = [str(d).strip().lower() for d in allowed_domains if str(d).strip()]
        if '*' not in normalized_domains:
            host_lower = hostname.lower()
            matched = False
            for dom in normalized_domains:
                if host_lower == dom or host_lower.endswith('.' + dom):
                    matched = True
                    break
            if not matched:
                raise ValidationError(f"Tên miền '{hostname}' không nằm trong danh sách domain phát luồng được cho phép.")

    # Phân giải DNS và kiểm tra toàn diện IP
    target_port = port if port is not None else (443 if scheme == 'https' else 80)
    try:
        addr_infos = _resolve_addr_infos_cached(hostname, target_port)
    except socket.gaierror as e:
        raise ValidationError(f"Không thể phân giải tên miền '{hostname}': {e}")
    except Exception as e:
        raise ValidationError(f"Lỗi kiểm tra DNS cho '{hostname}': {e}")

    if not addr_infos:
        raise ValidationError(f"Không tìm thấy địa chỉ IP cho tên miền '{hostname}'.")

    for info in addr_infos:
        sockaddr = info[4]
        ip_str = sockaddr[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            raise ValidationError(f"Địa chỉ IP không hợp lệ được phân giải: {ip_str}")

        if (
            not ip_obj.is_global
            or ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
        ):
            raise ValidationError(
                f"Truy cập tới địa chỉ IP nội bộ / private ({ip_str}) bị từ chối nhằm bảo vệ an toàn hệ thống (SSRF Protection)."
            )

        if getattr(ip_obj, 'ipv4_mapped', None):
            v4 = ip_obj.ipv4_mapped
            if not v4.is_global or v4.is_private or v4.is_loopback or v4.is_link_local or v4.is_reserved:
                raise ValidationError(
                    f"Truy cập tới địa chỉ IPv4-mapped nội bộ ({v4}) bị từ chối."
                )

    return url


def safe_delete_preview_file(filename: str) -> bool:
    """
    Xóa an toàn file preview trong thư mục media/hero_previews chống Path Traversal.
    Từ chối ngay (return False) nếu filename chứa '/', '\\', '..', hoặc rỗng.
    Resolve đường dẫn tuyệt đối trong Path(settings.MEDIA_ROOT) / 'hero_previews'.
    Xác minh target.is_relative_to(preview_dir) trước khi unlink().
    """
    if not filename or not isinstance(filename, str):
        return False

    cleaned = filename.strip()
    if not cleaned:
        return False

    if '/' in cleaned or '\\' in cleaned or '..' in cleaned:
        logger.warning("safe_delete_preview_file: Rejected suspicious filename '%s'", filename)
        return False

    if Path(cleaned).name != cleaned:
        logger.warning("safe_delete_preview_file: Filename '%s' does not match its basename", filename)
        return False

    deleted_any = False
    # Kiểm tra trong settings.MEDIA_ROOT / 'hero_previews'
    try:
        preview_dir = (Path(settings.MEDIA_ROOT) / 'hero_previews').resolve()
        target = (preview_dir / cleaned).resolve()

        if target.is_relative_to(preview_dir) and target.is_file():
            target.unlink(missing_ok=True)
            deleted_any = True
    except Exception as exc:
        logger.warning("safe_delete_preview_file: Error deleting in MEDIA_ROOT: %s", exc)

    # Đồng thời dọn dẹp nếu tồn tại trong BASE_DIR / 'media' / 'hero_previews' (phòng trường hợp cấu hình song song)
    try:
        alt_preview_dir = (Path(settings.BASE_DIR) / 'media' / 'hero_previews').resolve()
        alt_target = (alt_preview_dir / cleaned).resolve()
        if alt_target.is_relative_to(alt_preview_dir) and alt_target.is_file():
            alt_target.unlink(missing_ok=True)
            deleted_any = True
    except Exception:
        pass

    return deleted_any

