import hashlib
import ipaddress
import json
import logging
import re
import time
import uuid
from urllib.parse import urljoin, urlparse
import requests
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import F
from django.http import HttpResponse, JsonResponse
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from core.middleware import get_client_ip
from core.models import Movie, Episode
from core.services.security import is_safe_public_url, ssrf_safe_fetch
from core.write_serializers import TelemetryEventSerializer

logger = logging.getLogger('core.telemetry')

_MAX_SUBTITLE_BYTES = 2 * 1024 * 1024  # 2 MB cap
_MAX_PROXY_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB cap
_SUBTITLE_CACHE_TTL_SECONDS = 1800  # 30 minutes
_VIEW_BUF_DIRTY_SET_KEY = 'view_buf_dirty_set'
_ALLOWED_SUBTITLE_CONTENT_TYPES = frozenset({
    'text/vtt',
    'text/plain',
    'text/srt',
    'text/x-srt',
    'application/x-subrip',
    'application/vtt',
})
_SUBTITLE_DOMAIN_KEYWORDS = ('phim', 'ophim', 'kkphim', 'tmdb', 'sub', 'cdn')
_SRT_TIMESTAMP_START_RE = re.compile(
    r'^(?:\d+\s*\r?\n)?\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[,.]\d{3}',
    re.MULTILINE,
)


def _is_allowed_subtitle_host(hostname: str) -> bool:
    host = (hostname or '').strip().lower().rstrip('.')
    if not host:
        return False
    # Reject raw IP addresses
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass

    allowed_domains: set[str] = set()
    try:
        from core.services.cdn_rewriter import get_allowed_image_proxy_domains
        allowed_domains.update(get_allowed_image_proxy_domains())
    except Exception:
        pass

    try:
        from core.models import ServerNode
        for base_url in ServerNode.objects.filter(is_active=True).values_list('base_url', flat=True):
            if base_url:
                h = (urlparse(str(base_url)).hostname or '').strip().lower().rstrip('.')
                if h:
                    allowed_domains.add(h)
    except Exception:
        pass

    if any(host == d or host.endswith('.' + d) for d in allowed_domains):
        return True
    if any(kw in host for kw in _SUBTITLE_DOMAIN_KEYWORDS):
        return True
    return False


def _is_valid_subtitle_payload(text: str) -> bool:
    cleaned = (text or '').lstrip('\ufeff').lstrip()
    if not cleaned:
        return False
    if cleaned.startswith('WEBVTT'):
        return True
    return bool(_SRT_TIMESTAMP_START_RE.match(cleaned[:512]))


class TelemetryThrottle(ScopedRateThrottle):
    """
    ScopedRateThrottle bound to 'telemetry' (30/min).
    Uses composite identity (IP + User/Session/Device) to eliminate false-positive
    429 blocking across multi-user NAT/CGNAT environments.
    """

    scope = 'telemetry'

    def get_ident(self, request):
        ip = get_client_ip(request)
        user = getattr(request, 'user', None)
        if user and getattr(user, 'is_authenticated', False):
            return f"u_{user.id}_{ip}"
        session_id = request.headers.get('X-Session-ID') or request.COOKIES.get('sessionid')
        if session_id:
            return f"s_{str(session_id)[:32]}_{ip}"
        device_id = request.headers.get('X-Device-ID')
        if device_id:
            return f"d_{str(device_id)[:32]}_{ip}"
        return ip

    def allow_request(self, request, view):
        if not getattr(view, self.scope_attr, None):
            setattr(view, self.scope_attr, self.scope)
        return super().allow_request(request, view)


def _safe_fetch_public_bytes(
    url: str,
    *,
    headers: dict,
    timeout=(3, 6),
    max_bytes: int = _MAX_SUBTITLE_BYTES,
    allowed_domains: tuple[str, ...] | None = None,
    max_redirects: int = 3,
):
    """
    Zero-Trust SSRF-safe HTTP fetcher using ssrf_safe_fetch() with DNS IP pinning:
    - Validates initial URL and every redirect hop against private/loopback/metadata IPs.
    - Optionally enforces strict hostname allowlist on every hop.
    - Streams response with a hard byte ceiling to prevent OOM.
    """
    upstream_resp = None
    try:
        try:
            upstream_resp = ssrf_safe_fetch(
                url,
                headers=headers,
                timeout=timeout,
                max_redirects=max_redirects,
                stream=True,
                allowed_domains=allowed_domains,
                request_fn=requests.get,
            )
        except ValueError:
            return None, None, 403

        if upstream_resp is None:
            return None, None, 502
        if upstream_resp.status_code != 200:
            return None, None, upstream_resp.status_code

        raw_cl = upstream_resp.headers.get('Content-Length')
        if raw_cl and str(raw_cl).isdigit() and int(raw_cl) > max_bytes:
            return None, None, 413

        buf = bytearray()
        for chunk in upstream_resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            buf.extend(chunk)
            if len(buf) > max_bytes:
                return None, None, 413

        return bytes(buf), upstream_resp.headers.get('Content-Type', ''), 200
    finally:
        if upstream_resp is not None:
            try:
                upstream_resp.close()
            except Exception as close_exc:
                logger.warning("Failed closing upstream response: %s", close_exc)


def srt_to_vtt(srt_content: str) -> str:
    """Chuyển đổi phụ đề định dạng SubRip (.srt) sang WebVTT (.vtt) chuẩn."""
    if not srt_content:
        return 'WEBVTT\n\n'
    # Đổi dấu phẩy phân cách mili-giây sang dấu chấm theo chuẩn WebVTT
    vtt = re.sub(r'(\d{2}:\d{2}:\d{2}),(\d{3})', r'\1.\2', srt_content)
    # Đảm bảo có header WEBVTT ở đầu
    if not vtt.strip().startswith('WEBVTT'):
        vtt = 'WEBVTT\n\n' + vtt.lstrip()
    return vtt


@api_view(['GET'])
@permission_classes([AllowAny])
def proxy_subtitle_vtt(request):
    """
    Proxy và chuẩn hóa phụ đề sang WebVTT (.vtt) kèm CORS header:
    - Nhận tham số ?url=...
    - Kiểm tra hostname thuộc allowlist + SSRF protection
    - Xác thực chặt Content-Type và nội dung WEBVTT / SRT trước khi cache
    - Cache Redis 30 phút (1800s) chống cache flooding
    """
    sub_url = (request.query_params.get('url') or '').strip()
    if not sub_url or not is_safe_public_url(sub_url):
        return HttpResponse('Invalid or forbidden subtitle URL', status=400)

    hostname = (urlparse(sub_url).hostname or '').strip().lower()
    if not _is_allowed_subtitle_host(hostname):
        return HttpResponse('Forbidden subtitle domain', status=403)

    cache_key = f"sub_vtt_{hashlib.md5(sub_url.encode('utf-8')).hexdigest()}"
    cached_vtt = cache.get(cache_key)
    if cached_vtt:
        resp = HttpResponse(cached_vtt, content_type='text/vtt; charset=utf-8')
        resp['Access-Control-Allow-Origin'] = '*'
        resp['Cache-Control'] = f'public, max-age={_SUBTITLE_CACHE_TTL_SECONDS}'
        return resp

    try:
        raw_bytes, raw_ct, status_code = _safe_fetch_public_bytes(
            sub_url,
            headers={'User-Agent': 'Mozilla/5.0'},
            timeout=(3, 5),
            max_bytes=_MAX_SUBTITLE_BYTES,
        )
        if status_code == 403:
            return HttpResponse('Forbidden subtitle URL', status=403)
        if status_code == 413:
            return HttpResponse('Subtitle file too large', status=413)
        if status_code != 200 or raw_bytes is None:
            return HttpResponse('Failed to fetch subtitle', status=502)

        ct_clean = (raw_ct or '').split(';', 1)[0].strip().lower()
        if ct_clean and ct_clean not in _ALLOWED_SUBTITLE_CONTENT_TYPES:
            return HttpResponse('Invalid subtitle content type', status=400)

        content = raw_bytes.decode('utf-8', errors='replace')
        if not _is_valid_subtitle_payload(content):
            return HttpResponse('Invalid subtitle format', status=400)

        vtt_content = srt_to_vtt(content)
        cache.set(cache_key, vtt_content, timeout=_SUBTITLE_CACHE_TTL_SECONDS)

        resp = HttpResponse(vtt_content, content_type='text/vtt; charset=utf-8')
        resp['Access-Control-Allow-Origin'] = '*'
        resp['Cache-Control'] = f'public, max-age={_SUBTITLE_CACHE_TTL_SECONDS}'
        return resp
    except Exception as e:
        logger.error("Error proxying subtitle: %s", e)
        return HttpResponse('Error proxying subtitle', status=502)


@api_view(['GET'])
@permission_classes([AllowAny])
def proxy_image_view(request):
    """
    Image Reverse Proxy ẩn hoàn toàn CDN nguồn (phimimg.com, tmdb) khỏi DevTools.
    Cache RAM/Redis binary 7 ngày, client chỉ nhìn thấy domain nội bộ.
    """
    raw_url = (request.query_params.get('url') or '').strip()
    if not raw_url:
        return HttpResponse(status=404)

    # Giải mã nếu là đường dẫn rút gọn
    if raw_url.startswith(('upload/', 'uploads/')):
        target_url = f"https://phimimg.com/{raw_url}"
    elif raw_url.startswith(('http://', 'https://')):
        target_url = raw_url
    else:
        target_url = f"https://phimimg.com/{raw_url.lstrip('/')}"

    allowed_domains = ('phimimg.com', 'image.tmdb.org', 'images.unsplash.com')
    try:
        hostname = (urlparse(target_url).hostname or '').lower()
        if not any(hostname == d or hostname.endswith('.' + d) for d in allowed_domains):
            return HttpResponse('Forbidden target domain', status=403)
    except Exception:
        return HttpResponse('Invalid URL', status=400)

    if not is_safe_public_url(target_url):
        return HttpResponse('Forbidden target URL', status=403)

    cache_key = f"img_pxy_v1_{hashlib.md5(target_url.encode('utf-8')).hexdigest()}"
    cached_img = cache.get(cache_key)
    if cached_img:
        resp = HttpResponse(cached_img['content'], content_type=cached_img['content_type'])
        resp['X-Content-Type-Options'] = 'nosniff'
        resp['Cache-Control'] = 'public, max-age=604800, immutable'
        resp['Access-Control-Allow-Origin'] = '*'
        return resp

    try:
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0.0.0 Safari/537.36'}
        raw_bytes, raw_ct, status_code = _safe_fetch_public_bytes(
            target_url,
            headers=headers,
            timeout=(3, 6),
            max_bytes=_MAX_PROXY_IMAGE_BYTES,
            allowed_domains=allowed_domains,
        )
        if status_code == 200 and raw_bytes is not None:
            c_type = (raw_ct or 'image/jpeg').split(';', 1)[0].strip()
            if not c_type.lower().startswith('image/') or c_type.lower() == 'image/svg+xml' or 'svg' in c_type.lower():
                return HttpResponse('Invalid image content type', status=400)
            cache.set(cache_key, {'content': raw_bytes, 'content_type': c_type}, timeout=604800)
            resp = HttpResponse(raw_bytes, content_type=c_type)
            resp['X-Content-Type-Options'] = 'nosniff'
            resp['Cache-Control'] = 'public, max-age=604800, immutable'
            resp['Access-Control-Allow-Origin'] = '*'
            return resp
        return HttpResponse(status=status_code if status_code in (403, 404, 413) else 502)
    except Exception as e:
        logger.warning("Image proxy error for %s: %s", target_url, e)
        return HttpResponse(status=502)


def _movie_exists_cached(movie_id: str) -> bool:
    """Verify movie UUID exists in DB with a 10-minute cache to stop fake-UUID Redis flooding."""
    cache_key = f"movie_exists:{movie_id}"
    cached = cache.get(cache_key)
    if cached is not None:
        return bool(cached)
    exists = Movie.objects.filter(_id=movie_id).exists()
    cache.set(cache_key, exists, timeout=600)
    return exists


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([TelemetryThrottle])
def playback_heartbeat_view(request):
    """
    Endpoint Telemetry Heartbeat (Chống Bot, Cardinality DoS & F5 tăng view ảo):
    - Xác thực chặt payload bằng TelemetryEventSerializer.
    - Kiểm tra tồn tại movie_id (cache movie_exists:{id} 10 phút) chống bơm UUID rác vào Redis.
    - Chỉ ghi nhận sau khi người dùng đã xem thực tế >= 25 giây.
    - Khóa Redis SETNX view_lock:{ip_or_user}:{movie_id}:{episode_id} với TTL = 30 phút (1800s).
    - Tăng bộ đệm Redis HINCRBY movie:views:buffer {movie_id} 1 hoặc LocMemCache tracked dirty set.
    """
    serializer = TelemetryEventSerializer(data=request.data or {})
    if not serializer.is_valid():
        return JsonResponse({'status': 'ignored', 'errors': serializer.errors}, status=400)

    v = serializer.validated_data
    movie_id = str(v.get('movie_id') or '').strip()
    ep_id = str(v.get('episode_id') or v.get('episode_number') or '1').strip()
    playback_seconds = int(v.get('playback_seconds') or v.get('duration_seconds') or 0)

    if not movie_id:
        return JsonResponse({'status': 'ignored', 'reason': 'missing movie_id'})

    try:
        movie_id = str(uuid.UUID(movie_id))
    except (ValueError, TypeError, AttributeError):
        return JsonResponse({'status': 'ignored', 'reason': 'invalid movie_id'}, status=400)

    if not _movie_exists_cached(movie_id):
        return JsonResponse({'status': 'ignored', 'reason': 'movie_not_found'}, status=404)

    # Bỏ qua nếu chưa xem đủ 25 giây thực tế
    if playback_seconds < 25:
        return JsonResponse({'status': 'ignored', 'reason': 'playback too short'})

    user_id = str(request.user.id) if request.user.is_authenticated else ''
    client_ip = get_client_ip(request)
    viewer_identifier = user_id if user_id else client_ip

    # Khóa chống Spam F5 trong 30 phút
    lock_key = f"view_lock:{viewer_identifier}:{movie_id}:{ep_id}"
    is_new_view = cache.add(lock_key, "1", timeout=1800)

    if is_new_view:
        # Tăng bộ đệm RAM/Redis cho Movie trên persistent redis_core qua pipeline
        try:
            from core.services.telemetry_service import _get_redis_connection
            r = _get_redis_connection()
            if r:
                pipe = r.pipeline()
                pipe.hincrby('movie:views:buffer', movie_id, 1)
                pipe.execute()
            else:
                raise ConnectionError("Core Redis client unavailable")
        except Exception:
            # Fallback nếu dùng LocMemCache dev: đếm vào view_buf_mov_* và theo dõi trong view_buf_dirty_set
            buf_key = f"view_buf_mov_{movie_id}"
            if not cache.add(buf_key, 1, timeout=86400):
                try:
                    cache.incr(buf_key)
                except Exception:
                    curr = int(cache.get(buf_key) or 0)
                    cache.set(buf_key, curr + 1, timeout=86400)
            dirty_set = set(cache.get(_VIEW_BUF_DIRTY_SET_KEY) or [])
            if movie_id not in dirty_set:
                dirty_set.add(movie_id)
                cache.set(_VIEW_BUF_DIRTY_SET_KEY, list(dirty_set), timeout=86400)

        return JsonResponse({'status': 'counted', 'movie_id': movie_id, 'recorded': True})

    return JsonResponse({'status': 'skipped_locked', 'movie_id': movie_id, 'recorded': False})


def flush_views_buffer_to_db():
    """
    Tiến trình ngầm (chạy mỗi 10 phút) đảm bảo không mất dữ liệu lượt xem khi DB lỗi:
    - Redis: dùng `RENAME` nguyên tử sang khóa xử lý tạm `movie:views:buffer:processing:<uuid>`
      rồi mới chạy `transaction.atomic()`. CHỈ xóa khóa xử lý SAU KHI DB commit thành công.
      Nếu DB gặp lỗi, hoàn trả toàn bộ lượt xem vào `movie:views:buffer` bằng `HINCRBY`.
    - LocMemCache fallback: chỉ chụp (snapshot) giá trị trước transaction, CHỈ khấu trừ/xóa
      khỏi cache SAU KHI DB commit thành công.
    """
    redis_conn = None
    proc_key = None
    redis_counts: dict[str, int] = {}
    locmem_counts: dict[str, int] = {}
    buffer_data: dict[str, int] = {}

    try:
        try:
            from django_redis import get_redis_connection
            r = get_redis_connection('security')
        except Exception:
            r = None
        if not r:
            from core.services.telemetry_service import _get_redis_connection
            r = _get_redis_connection()
        if r is not None:
            candidate_proc_key = f"movie:views:buffer:processing:{uuid.uuid4().hex}"
            try:
                r.rename('movie:views:buffer', candidate_proc_key)
                redis_conn = r
                proc_key = candidate_proc_key
                raw_map = r.hgetall(proc_key) or {}
                for k, v in raw_map.items():
                    mid = k.decode('utf-8') if isinstance(k, bytes) else str(k)
                    try:
                        count = int(v.decode('utf-8') if isinstance(v, bytes) else v)
                    except (ValueError, TypeError):
                        continue
                    if count > 0:
                        redis_counts[mid] = redis_counts.get(mid, 0) + count
                        buffer_data[mid] = buffer_data.get(mid, 0) + count
            except Exception:
                # 'movie:views:buffer' does not exist yet or Redis unavailable
                redis_conn = None
                proc_key = None
        else:
            redis_conn = None
            proc_key = None
    except Exception:
        redis_conn = None
        proc_key = None

    # Snapshot LocMemCache fallback WITHOUT deleting before DB commit
    try:
        dirty_ids = list(cache.get(_VIEW_BUF_DIRTY_SET_KEY) or [])
        for mid in dirty_ids:
            buf_key = f"view_buf_mov_{mid}"
            raw_val = cache.get(buf_key)
            if raw_val is not None:
                try:
                    count = int(raw_val)
                    if count > 0:
                        mid_str = str(mid)
                        locmem_counts[mid_str] = locmem_counts.get(mid_str, 0) + count
                        buffer_data[mid_str] = buffer_data.get(mid_str, 0) + count
                except (ValueError, TypeError):
                    pass
    except Exception as exc:
        logger.warning("Failed reading LocMemCache views buffer fallback: %s", exc)

    if not buffer_data:
        if redis_conn is not None and proc_key:
            try:
                redis_conn.delete(proc_key)
            except Exception:
                pass
        return {'status': 'empty', 'flushed': 0}

    flushed_count = 0
    valid_updates = []
    for movie_id, inc_val in buffer_data.items():
        try:
            parsed_uuid = uuid.UUID(str(movie_id).strip())
            valid_updates.append((parsed_uuid, inc_val))
        except (ValueError, TypeError, AttributeError):
            logger.warning("Skipping invalid movie_id UUID in views buffer: %s", movie_id)

    try:
        with transaction.atomic():
            for parsed_uuid, inc_val in valid_updates:
                Movie.objects.filter(_id=parsed_uuid).update(
                    view_total=F('view_total') + inc_val,
                    views=F('views') + inc_val,
                    view_day=F('view_day') + inc_val,
                    view_week=F('view_week') + inc_val,
                    view_month=F('view_month') + inc_val,
                )
                flushed_count += 1
    except Exception:
        # DB failed -> restore Redis counts atomically so zero views are lost (LocMemCache untouched)
        if redis_conn is not None and proc_key:
            try:
                restore_pipe = redis_conn.pipeline()
                for mid, count in redis_counts.items():
                    if count > 0:
                        restore_pipe.hincrby('movie:views:buffer', mid, count)
                restore_pipe.delete(proc_key)
                restore_pipe.execute()
            except Exception as restore_exc:
                logger.error(
                    "Failed restoring Redis views buffer from processing key '%s': %s",
                    proc_key,
                    restore_exc,
                )
        raise

    # DB transaction committed cleanly -> now remove processed Redis & LocMemCache buffers
    if redis_conn is not None and proc_key:
        try:
            redis_conn.delete(proc_key)
        except Exception as del_exc:
            logger.warning("Failed deleting committed views processing key '%s': %s", proc_key, del_exc)

    if locmem_counts:
        try:
            remaining_dirty = set(cache.get(_VIEW_BUF_DIRTY_SET_KEY) or [])
            for mid_str, flushed_val in locmem_counts.items():
                buf_key = f"view_buf_mov_{mid_str}"
                try:
                    curr_val = int(cache.get(buf_key) or 0)
                except (ValueError, TypeError):
                    curr_val = 0
                leftover = curr_val - flushed_val
                if leftover > 0:
                    cache.set(buf_key, leftover, timeout=86400)
                else:
                    cache.delete(buf_key)
                    remaining_dirty.discard(mid_str)
            if remaining_dirty:
                cache.set(_VIEW_BUF_DIRTY_SET_KEY, list(remaining_dirty), timeout=86400)
            else:
                cache.delete(_VIEW_BUF_DIRTY_SET_KEY)
        except Exception as cleanup_exc:
            logger.warning("Failed cleaning committed LocMemCache views buffer: %s", cleanup_exc)

    logger.info(f"Successfully flushed views buffer for {flushed_count} movies.")
    return {'status': 'ok', 'flushed': flushed_count}
