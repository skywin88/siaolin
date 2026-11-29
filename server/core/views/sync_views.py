import hashlib
import hmac
import json
import logging
import math
import time
from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny

logger = logging.getLogger(__name__)


@api_view(['POST'])
@permission_classes([AllowAny])
def internal_sync_purge_view(request):
    """
    Endpoint nhận tín hiệu xóa Cache & Revalidate từ VPS 1 (Core):
    1. Kiểm tra Timestamp không lệch quá ±60s (Chống Replay Attack), sử dụng trực tiếp
       chuỗi `X-Sync-Timestamp` gốc (hoặc chuỗi timestamp trong payload) để không bị lệch
       định dạng float (ví dụ `"1700000000.50"` vs `"1700000000.5"`).
    2. So khớp chữ ký HMAC-SHA256 bằng hmac.compare_digest (Chống Timing Attack).
    3. Xóa các key trong Redis Cache.
    4. Kích hoạt Next.js On-Demand ISR Revalidation qua HTTP POST nội bộ.
    """
    raw_signature = (
        request.headers.get('X-Sync-Signature')
        or request.META.get('HTTP_X_SYNC_SIGNATURE', '')
    ).strip()
    raw_ts_header = (
        request.headers.get('X-Sync-Timestamp')
        or request.META.get('HTTP_X_SYNC_TIMESTAMP', '')
    ).strip()
    raw_body = request.body.decode('utf-8')

    try:
        data = json.loads(raw_body)
    except Exception:
        return JsonResponse({'detail': 'Malformed JSON payload'}, status=400)

    if not isinstance(data, dict):
        return JsonResponse({'detail': 'JSON payload must be an object'}, status=400)

    # [B-M10] Prefer raw X-Sync-Timestamp header string directly so trailing zeroes / integer
    # vs float formatting never drift when verifying HMAC. Fall back to body timestamp for
    # backward compatibility with legacy callers.
    if raw_ts_header:
        raw_ts_str = raw_ts_header
    else:
        body_ts = data.get('timestamp')
        if body_ts is None or isinstance(body_ts, bool) or str(body_ts).strip() == '':
            return JsonResponse({'detail': 'Missing timestamp in sync payload'}, status=400)
        raw_ts_str = body_ts.strip() if isinstance(body_ts, str) else str(body_ts)

    try:
        ts_float = float(raw_ts_str)
    except (ValueError, TypeError):
        return JsonResponse({'detail': 'Invalid timestamp format'}, status=400)

    if not math.isfinite(ts_float):
        return JsonResponse({'detail': 'Invalid non-finite timestamp'}, status=400)

    # 1. Chống Replay Attack: Từ chối nếu timestamp lệch quá 60 giây
    now = time.time()
    if abs(now - ts_float) > 60:
        logger.warning("Rejected sync-purge request due to timestamp skew: now=%s, req=%s", now, ts_float)
        return JsonResponse({'detail': 'Sync timestamp expired or out of allowed window'}, status=403)

    # 2. Chống Timing Attack: HMAC-SHA256 verification using raw timestamp string verbatim
    secret = getattr(settings, 'INTERNAL_SYNC_SECRET', '')
    if not secret:
        logger.error("Rejected sync-purge request: INTERNAL_SYNC_SECRET is not configured")
        return JsonResponse({'detail': 'Sync secret not configured'}, status=403)

    expected_hmac = hmac.new(
        secret.encode('utf-8'),
        f"{raw_ts_str}.{raw_body}".encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()

    if not raw_signature or not hmac.compare_digest(expected_hmac, raw_signature):
        logger.warning("Rejected sync-purge request due to invalid HMAC signature")
        return JsonResponse({'detail': 'Unauthorized sync signature'}, status=403)

    # 3. Xóa Redis Cache
    cache_keys = data.get('cache_keys') or []
    purged_count = 0
    for key in cache_keys:
        try:
            if '*' in key:
                # Nếu là pattern wildcard và cache backend hỗ trợ delete_pattern
                if hasattr(cache, 'delete_pattern'):
                    cache.delete_pattern(key)
                else:
                    cache.delete(key.replace('*', ''))
            else:
                cache.delete(key)
            purged_count += 1
        except Exception as e:
            logger.error(f"Error deleting cache key {key}: {e}")

    # 4. Kích hoạt Next.js On-Demand ISR Revalidation qua revalidation_service (thống nhất secret & chunking)
    revalidate_paths = data.get('revalidate_paths') or []
    revalidate_status = 'skipped'

    if revalidate_paths:
        try:
            from core.services.revalidation_service import trigger_nextjs_revalidation
            ok = trigger_nextjs_revalidation(paths=revalidate_paths, blocking=True)
            revalidate_status = 'ok' if ok else 'failed'
        except Exception as e:
            revalidate_status = 'error'
            logger.warning(f"Failed to notify Next.js ISR: {e}")

    return JsonResponse({
        'status': 'ok',
        'purged_keys_count': purged_count,
        'revalidate_status': revalidate_status,
        'timestamp': now,
    })
