import logging
import uuid
from collections import defaultdict

import html
import json
import re
import time
from urllib.parse import urlparse

from django.core.cache import cache
from django.db import models, transaction
from django.db.models import F
from django.http import HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.clickjacking import xframe_options_exempt
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from core.authentication import CookieJWTAuthentication
from core.cache_keys import ACTIVE_ADS_KEY, invalidate_ads_caches
from core.middleware import get_client_ip
from core.models import AdminAuditLog, Advertisement, SystemSetting
from core.permissions import (
    IsAdminOrSuperAdmin,
    IsSuperAdmin,
    authenticate_request_user,
    resolve_user_role,
)
from core.serializers import ensure_vip_status_fresh
from core.write_serializers import (
    ALLOWED_AD_MEDIA_TYPES,
    AdvertisementAdminWriteSerializer,
    AdvertisementPublicSerializer,
)

logger = logging.getLogger('core.ad_views')

ACTIVE_ADS_CACHE_KEY = ACTIVE_ADS_KEY
_AD_IMP_FLUSH_THRESHOLD = 20
_AD_CLICK_FLUSH_THRESHOLD = 10
_AD_TRACK_DEDUP_TTL_SECONDS = 60


class AdTrackThrottle(ScopedRateThrottle):
    """ScopedRateThrottle bound to 'ad_track' (60/min) for function-based @api_view handlers."""

    scope = 'ad_track'

    def allow_request(self, request, view):
        if not getattr(view, self.scope_attr, None):
            setattr(view, self.scope_attr, self.scope)
        return super().allow_request(request, view)


def _parse_uuid(val):
    try:
        return uuid.UUID(str(val).strip())
    except (ValueError, TypeError, AttributeError):
        return None


def _parse_bool(raw, default: bool = True) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() not in ('false', '0', 'no', 'off', '')


_ADS_LAYOUT_VERSION_KEY = 'ads_layout_cache_version_v1'


def _get_ads_layout_version() -> int:
    try:
        v = cache.get(_ADS_LAYOUT_VERSION_KEY)
        if v is not None:
            return int(v)
    except (ValueError, TypeError):
        pass
    return 1


def _invalidate_ads_cache():
    """Xóa có chọn lọc toàn bộ cache phân hệ Quảng cáo thông qua core.cache_keys SSOT."""
    now_ms = int(time.time() * 1000)
    prev = _get_ads_layout_version()
    cache.set(_ADS_LAYOUT_VERSION_KEY, max(now_ms, prev + 1), timeout=86400 * 30)
    return invalidate_ads_caches()


def _log_ad_audit(request, user, action: str, target_model: str = 'Advertisement', target_id: str = '', details: str = ''):
    try:
        AdminAuditLog.objects.create(
            user=user if (user and getattr(user, 'is_authenticated', False)) else None,
            username=getattr(user, 'username', 'system'),
            action=action,
            target_model=target_model,
            target_id=str(target_id) if target_id else '',
            ip_address=get_client_ip(request),
            details=str(details)[:500] if details else '',
        )
    except Exception as exc:
        logger.warning("Failed writing Advertisement AdminAuditLog (%s): %s", action, exc)


def _subtract_buffered_metric(buf_key: str, delta: int) -> int:
    """Atomically decrement a buffered counter by delta after DB commit; delete if <= 0. Returns remaining."""
    if delta <= 0:
        return int(cache.get(buf_key) or 0)
    try:
        remaining = cache.decr(buf_key, delta)
        if remaining is None:
            cur = int(cache.get(buf_key) or 0)
            remaining = max(0, cur - delta)
            if remaining > 0:
                cache.set(buf_key, remaining, timeout=3600)
            else:
                cache.delete(buf_key)
            return remaining
    except ValueError:
        return 0
    except Exception:
        cur = int(cache.get(buf_key) or 0)
        remaining = max(0, cur - delta)
        if remaining > 0:
            cache.set(buf_key, remaining, timeout=3600)
        else:
            cache.delete(buf_key)
        return remaining
    if remaining is None or remaining <= 0:
        cache.delete(buf_key)
        return 0
    return int(remaining)


def flush_ad_metrics(pk=None):
    """
    Đẩy số lượt impression/click đang đệm trong Redis Hash / RAM Cache xuống Database nguyên tử:
    - Rút cạn (drain) `ad_metrics_imp` và `ad_metrics_click` từ Redis qua atomic rename.
    - Kết hợp bộ đệm fallback từ Django cache (nếu có).
    - Thực hiện cập nhật hàng loạt (bulk updates) xuống `Advertisement` (và `AdPlacement` nếu tồn tại)
      trong DUY NHẤT một database transaction (`with transaction.atomic():`).
    - Hoàn trả lại bộ đệm nếu DB commit thất bại (zero data loss).
    """
    from django.apps import apps
    from core.services.telemetry_service import _get_redis_connection

    r = None
    try:
        r = _get_redis_connection()
    except Exception as exc:
        logger.debug("Redis connection unavailable during flush_ad_metrics: %s", exc)

    proc_imp_key = f"ad_metrics_imp:processing:{uuid.uuid4().hex}"
    proc_click_key = f"ad_metrics_click:processing:{uuid.uuid4().hex}"
    has_proc_imp = False
    has_proc_click = False

    drained_imp: dict[str, int] = {}
    drained_click: dict[str, int] = {}

    if r:
        try:
            r.rename('ad_metrics_imp', proc_imp_key)
            has_proc_imp = True
            raw_imp = r.hgetall(proc_imp_key) or {}
            for k, v in raw_imp.items():
                k_str = k.decode('utf-8') if isinstance(k, bytes) else str(k)
                try:
                    val = int(v.decode('utf-8') if isinstance(v, bytes) else v)
                    if val > 0:
                        drained_imp[k_str] = drained_imp.get(k_str, 0) + val
                except (ValueError, TypeError):
                    continue
        except Exception:
            has_proc_imp = False

        try:
            r.rename('ad_metrics_click', proc_click_key)
            has_proc_click = True
            raw_click = r.hgetall(proc_click_key) or {}
            for k, v in raw_click.items():
                k_str = k.decode('utf-8') if isinstance(k, bytes) else str(k)
                try:
                    val = int(v.decode('utf-8') if isinstance(v, bytes) else v)
                    if val > 0:
                        drained_click[k_str] = drained_click.get(k_str, 0) + val
                except (ValueError, TypeError):
                    continue
        except Exception:
            has_proc_click = False

    # Snapshot cache fallback
    cache_imp: dict[str, int] = {}
    cache_click: dict[str, int] = {}
    dirty_pks = set(cache.get("ad_metrics_dirty_pks") or [])
    if pk is not None:
        uid_single = _parse_uuid(pk)
        if uid_single is not None:
            dirty_pks.add(str(uid_single))

    for ad_id in list(dirty_pks):
        imp_key = f"ad_imp_buf_{ad_id}"
        click_key = f"ad_click_buf_{ad_id}"
        i_val = int(cache.get(imp_key) or 0)
        c_val = int(cache.get(click_key) or 0)
        if i_val > 0:
            cache_imp[ad_id] = i_val
            drained_imp[ad_id] = drained_imp.get(ad_id, 0) + i_val
        if c_val > 0:
            cache_click[ad_id] = c_val
            drained_click[ad_id] = drained_click.get(ad_id, 0) + c_val

    all_ad_ids = set(drained_imp.keys()) | set(drained_click.keys())
    if not all_ad_ids:
        if r:
            try:
                if has_proc_imp:
                    r.delete(proc_imp_key)
                if has_proc_click:
                    r.delete(proc_click_key)
            except Exception:
                pass
        return {'flushed': 0, 'failed': 0}

    ad_placement_model = None
    try:
        ad_placement_model = apps.get_model('core', 'AdPlacement', require_ready=False)
    except LookupError:
        ad_placement_model = None

    flushed_count = 0
    failed_count = 0

    valid_updates: list[tuple[uuid.UUID, int, int]] = []
    for ad_id in all_ad_ids:
        uid = _parse_uuid(ad_id)
        if uid is None:
            continue
        imp_cnt = drained_imp.get(ad_id, 0)
        clk_cnt = drained_click.get(ad_id, 0)
        if imp_cnt > 0 or clk_cnt > 0:
            valid_updates.append((uid, imp_cnt, clk_cnt))

    if not valid_updates:
        if r:
            try:
                if has_proc_imp:
                    r.delete(proc_imp_key)
                if has_proc_click:
                    r.delete(proc_click_key)
            except Exception:
                pass
        return {'flushed': 0, 'failed': 0}

    try:
        with transaction.atomic():
            for uid, imp_cnt, clk_cnt in valid_updates:
                update_kwargs = {}
                if imp_cnt > 0:
                    update_kwargs["impressions"] = F("impressions") + imp_cnt
                if clk_cnt > 0:
                    update_kwargs["clicks"] = F("clicks") + clk_cnt

                Advertisement.objects.filter(_id=uid).update(**update_kwargs)
                if ad_placement_model is not None:
                    try:
                        ad_placement_model.objects.filter(
                            models.Q(_id=uid) | models.Q(id=uid)
                        ).update(**update_kwargs)
                    except Exception:
                        pass
                flushed_count += 1

        # DB commit succeeded -> cleanup processing keys and cache deltas
        if r:
            try:
                if has_proc_imp:
                    r.delete(proc_imp_key)
                if has_proc_click:
                    r.delete(proc_click_key)
            except Exception as exc:
                logger.warning("Error deleting ad metrics proc keys: %s", exc)

        for ad_id in cache_imp:
            _subtract_buffered_metric(f"ad_imp_buf_{ad_id}", cache_imp[ad_id])
        for ad_id in cache_click:
            _subtract_buffered_metric(f"ad_click_buf_{ad_id}", cache_click[ad_id])

        # Recalculate remaining dirty PKs in cache
        latest_dirty = set(cache.get("ad_metrics_dirty_pks") or [])
        cleanly_flushed = set(cache_imp.keys()) | set(cache_click.keys())
        remaining_dirty = set()
        for ad_id in cleanly_flushed:
            if int(cache.get(f"ad_imp_buf_{ad_id}") or 0) > 0 or int(cache.get(f"ad_click_buf_{ad_id}") or 0) > 0:
                remaining_dirty.add(ad_id)
        final_dirty = (latest_dirty - cleanly_flushed) | remaining_dirty
        if final_dirty:
            cache.set("ad_metrics_dirty_pks", list(final_dirty), timeout=3600)
        else:
            cache.delete("ad_metrics_dirty_pks")

    except Exception as exc:
        logger.warning("flush_ad_metrics DB atomic transaction failed: %s", exc)
        failed_count = len(valid_updates)

        # Restore drained Redis counts so zero metrics are lost
        if r:
            try:
                pipe = r.pipeline()
                for ad_id, val in drained_imp.items():
                    if val > 0:
                        pipe.hincrby('ad_metrics_imp', ad_id, val)
                for ad_id, val in drained_click.items():
                    if val > 0:
                        pipe.hincrby('ad_metrics_click', ad_id, val)
                if has_proc_imp:
                    pipe.delete(proc_imp_key)
                if has_proc_click:
                    pipe.delete(proc_click_key)
                pipe.execute()
            except Exception as r_exc:
                logger.error("Failed restoring ad metrics to Redis: %s", r_exc)

    return {'flushed': flushed_count, 'failed': failed_count}


def _buffer_ad_metric(pk, kind="imp", threshold=None) -> int:
    """
    Ghi nhận metric impression hoặc click của quảng cáo vào Redis Hash O(1) nguyên tử:
    - Atomically increment metrics in Redis using HINCRBY:
      client.hincrby('ad_metrics_imp', str(ad_id), 1)
      client.hincrby('ad_metrics_click', str(ad_id), 1)
    - TUYỆT ĐỐI KHÔNG gọi flush_ad_metrics() đồng bộ trong HTTP handler (100% Celery Beat flush).
    - Hỗ trợ fallback sang Django cache khi Redis không khả dụng.
    """
    uid = _parse_uuid(pk)
    if uid is None:
        return 0
    ad_id = str(uid)

    try:
        from core.services.telemetry_service import _get_redis_connection
        r = _get_redis_connection()
        if r:
            hkey = 'ad_metrics_imp' if kind == 'imp' else 'ad_metrics_click'
            return int(r.hincrby(hkey, ad_id, 1))
    except Exception as exc:
        logger.warning("Redis ad metric buffer failed, fallback to cache: %s", exc)

    buf_key = f"ad_{kind}_buf_{ad_id}"
    if cache.add(buf_key, 1, timeout=3600):
        new_val = 1
    else:
        try:
            new_val = cache.incr(buf_key)
            if new_val is None:
                new_val = int(cache.get(buf_key) or 0) + 1
                cache.set(buf_key, new_val, timeout=3600)
        except Exception:
            new_val = int(cache.get(buf_key) or 0) + 1
            cache.set(buf_key, new_val, timeout=3600)

    dirty_pks = set(cache.get("ad_metrics_dirty_pks") or [])
    if ad_id not in dirty_pks:
        dirty_pks.add(ad_id)
        cache.set("ad_metrics_dirty_pks", list(dirty_pks), timeout=3600)

    return new_val


def _get_cached_ads_payload() -> dict:
    """
    Lấy toàn bộ công tắc tổng + danh sách quảng cáo an toàn đang active từ cache (60s TTL).
    Loại bỏ hoàn toàn raw html/script/vast và sắp xếp theo (-priority, -createdAt).
    """
    payload = cache.get(ACTIVE_ADS_CACHE_KEY)
    if isinstance(payload, dict) and 'ads' in payload:
        return payload

    s_map = dict(
        SystemSetting.objects.filter(
            key__in=["ads_master_enabled", "ads_hide_for_vip"]
        ).values_list("key", "value")
    )
    master_enabled = (s_map.get("ads_master_enabled") or "true").strip().lower() != "false"
    hide_for_vip = (s_map.get("ads_hide_for_vip") or "true").strip().lower() != "false"

    ads_qs = (
        Advertisement.objects.filter(
            is_active=True,
            media_type__in=ALLOWED_AD_MEDIA_TYPES,
        )
        .order_by('sort_order', '-priority', '-createdAt', '-_id')
    )
    ads_data = AdvertisementPublicSerializer(ads_qs, many=True).data

    payload = {
        "master_enabled": master_enabled,
        "hide_for_vip": hide_for_vip,
        "ads": ads_data,
    }
    cache.set(ACTIVE_ADS_CACHE_KEY, payload, timeout=60)
    return payload


def _detect_viewer_vip(request) -> bool:
    """
    Xác thực tùy chọn người xem qua CookieJWTAuthentication (Bearer header hoặc HttpOnly access_token cookie).
    - Không miễn trừ tài khoản Staff/Superuser để Admin luôn preview được quảng cáo.
    - Trả về True nếu tài khoản thường có profile.tier != 'free' và gói VIP còn hạn.
    """
    if request.query_params.get('preview') == '1' or request.query_params.get('admin') == '1':
        return False

    user = None
    if request.META.get('HTTP_AUTHORIZATION') or request.COOKIES.get('access_token'):
        try:
            res = CookieJWTAuthentication().authenticate(request)
            if res is not None:
                user, _ = res
        except Exception:
            user = None
    elif getattr(request, 'user', None) and getattr(request.user, 'is_authenticated', False):
        user = request.user

    if not user or not getattr(user, 'is_active', False):
        return False

    # Staff/superuser luôn xem quảng cáo để kiểm duyệt chất lượng
    if getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False):
        return False

    profile = getattr(user, 'profile', None)
    if profile is None:
        return False

    prof = ensure_vip_status_fresh(profile)
    if not prof:
        return False
    tier = str(getattr(prof, 'tier', 'free') or 'free').strip().lower()
    if tier == 'free':
        return False
    return True


def _is_vip_user(request, hide_for_vip_enabled=None) -> bool:
    if hide_for_vip_enabled is None:
        payload = _get_cached_ads_payload()
        hide_for_vip_enabled = payload.get("hide_for_vip", True)
    if not hide_for_vip_enabled:
        return False
    return _detect_viewer_vip(request)


PUBLIC_BUNDLE_MEDIA_TYPES = frozenset({'image', 'animated_image', 'video', 'native_card'})


def _filter_ads_for_viewer(
    ads_list: list,
    *,
    device: str = '',
    position: str = '',
    now=None,
) -> list:
    """Lọc danh sách quảng cáo theo khung lịch (start_at/end_at) và loại media an toàn."""
    if now is None:
        now = timezone.now()

    clean_pos = (position or '').strip()
    pos_set = None
    if clean_pos:
        pos_set = {p.strip() for p in clean_pos.split(',') if p.strip()}

    filtered = []
    for ad in ads_list or []:
        if not isinstance(ad, dict):
            continue
        if ad.get('is_active') is False:
            continue
        media_type = str(ad.get('media_type') or '').strip().lower()
        if media_type not in PUBLIC_BUNDLE_MEDIA_TYPES:
            continue

        if pos_set is not None and ad.get('position') not in pos_set:
            continue

        raw_start = ad.get('start_at')
        if raw_start:
            dt_start = parse_datetime(str(raw_start)) if isinstance(raw_start, str) else raw_start
            if dt_start is not None:
                if timezone.is_naive(dt_start):
                    dt_start = timezone.make_aware(dt_start, timezone.get_current_timezone())
                if dt_start > now:
                    continue

        raw_end = ad.get('end_at')
        if raw_end:
            dt_end = parse_datetime(str(raw_end)) if isinstance(raw_end, str) else raw_end
            if dt_end is not None:
                if timezone.is_naive(dt_end):
                    dt_end = timezone.make_aware(dt_end, timezone.get_current_timezone())
                if dt_end < now:
                    continue

        filtered.append(ad)

    return filtered


def _ensure_ad_exists(uid) -> bool:
    ad_id = str(uid)
    payload = cache.get(ACTIVE_ADS_CACHE_KEY)
    if isinstance(payload, dict):
        if any(str(a.get('_id')) == ad_id for a in (payload.get('ads') or [])):
            return True

    exists_key = f"ad_exists_{ad_id}"
    exists = cache.get(exists_key)
    if exists is None:
        exists = Advertisement.objects.filter(_id=uid).exists()
        cache.set(exists_key, exists, timeout=300)
    return bool(exists)


@api_view(['GET'])
@permission_classes([AllowAny])
def getAdsBundle(request):
    """
    GET /api/ads/bundle/?device=desktop|mobile&page=home|watch|all
    Phase 4 Batched Ads API:
    - Trả về { enabled, hide_for_vip, is_vip, ads_by_position, ads } trong duy nhất 1 HTTP call.
    - Nhận diện VIP qua CookieJWTAuthentication (Bearer / HttpOnly Cookie).
    - Lọc theo lịch chạy (start_at/end_at), thiết bị (device_target), media an toàn (image/video/native_card)
      và sắp xếp theo (-priority, -createdAt).
    """
    payload = _get_cached_ads_payload()
    enabled = bool(payload.get("master_enabled", True))
    hide_for_vip = bool(payload.get("hide_for_vip", True))
    is_vip = _detect_viewer_vip(request)

    if not enabled or (is_vip and hide_for_vip):
        return Response({
            'enabled': enabled,
            'hide_for_vip': hide_for_vip,
            'is_vip': is_vip,
            'ads_by_position': {},
            'ads': [],
        })

    position = (request.query_params.get('position') or '').strip()
    ads_list = _filter_ads_for_viewer(
        payload.get("ads") or [],
        position=position,
    )

    if is_vip:
        ads_list = [ad for ad in ads_list if not ad.get('hide_for_vip', True)]

    ads_by_position: dict[str, list] = defaultdict(list)
    for ad in ads_list:
        pos = str(ad.get('position') or '').strip()
        if pos:
            ads_by_position[pos].append(ad)

    return Response({
        'enabled': enabled,
        'hide_for_vip': hide_for_vip,
        'is_vip': is_vip,
        'ads_by_position': dict(ads_by_position),
        'ads': ads_list,
    })


@api_view(['GET'])
@permission_classes([AllowAny])
def getActiveAds(request):
    """
    GET /api/ads/ | /api/ads/active/ | /api/ads/placements/
    Lấy danh sách quảng cáo đang chạy (đã lọc VIP, thiết bị, lịch chạy và XSS-safe).
    """
    payload = _get_cached_ads_payload()
    if not payload.get("master_enabled", True):
        return Response([])

    position = (request.query_params.get('position') or '').strip()
    is_vip = _is_vip_user(request, hide_for_vip_enabled=payload.get("hide_for_vip", True))

    ads_list = _filter_ads_for_viewer(
        payload.get("ads") or [],
        position=position,
    )

    if is_vip:
        ads_list = [ad for ad in ads_list if not ad.get('hide_for_vip', True)]

    return Response(ads_list)


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([AdTrackThrottle])
def trackAdImpression(request, pk):
    """Ghi nhận lượt hiển thị qua bộ đệm Redis Hash O(1) kèm chống spam IP 60s & ScopedRateThrottle (0 DB write)."""
    uid = _parse_uuid(pk)
    if uid is None or not _ensure_ad_exists(uid):
        return Response({'detail': 'Quảng cáo không tồn tại'}, status=status.HTTP_404_NOT_FOUND)

    client_ip = get_client_ip(request)
    dedup_key = f"ad_dedup_imp_{uid}_{client_ip}"
    if not cache.add(dedup_key, '1', timeout=_AD_TRACK_DEDUP_TTL_SECONDS):
        return Response({'status': 'deduplicated'})

    try:
        _buffer_ad_metric(uid, kind="imp")
        return Response({'status': 'impression tracked'})
    except Exception:
        return Response({'status': 'ignored'})


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([AdTrackThrottle])
def trackAdClick(request, pk):
    """Ghi nhận lượt click vào quảng cáo qua bộ đệm Redis Hash O(1) kèm chống spam IP 60s & ScopedRateThrottle (0 DB write)."""
    uid = _parse_uuid(pk)
    if uid is None or not _ensure_ad_exists(uid):
        return Response({'detail': 'Quảng cáo không tồn tại'}, status=status.HTTP_404_NOT_FOUND)

    client_ip = get_client_ip(request)
    dedup_key = f"ad_dedup_click_{uid}_{client_ip}"
    if not cache.add(dedup_key, '1', timeout=_AD_TRACK_DEDUP_TTL_SECONDS):
        return Response({'status': 'deduplicated'})

    _buffer_ad_metric(uid, kind="click")
    return Response({'status': 'click tracked'})


# --- ADMIN CRUD ADS & MASTER PRE-ROLL CONTROL ---

@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getAdminAds(request):
    # Throttled flush (tối đa 1 lần mỗi 30s hoặc khi có ?flush=1) chống treo worker khi tải dữ liệu quảng cáo
    should_flush = str(request.query_params.get('flush', '')).lower() in ('1', 'true')
    if should_flush or cache.add('ad_admin_flush_throttle', '1', timeout=30):
        try:
            flush_ad_metrics()
        except Exception as exc:
            logger.debug("Throttled ad metrics flush in getAdminAds: %s", exc)
    ads = Advertisement.objects.all().order_by('sort_order', '-priority', '-createdAt', '-_id')
    serializer = AdvertisementPublicSerializer(ads, many=True, context={'request': request, 'is_admin': True})
    return Response(serializer.data)


@api_view(['GET', 'POST'])
@permission_classes([IsAdminOrSuperAdmin])
def masterAdSwitchView(request):
    """Lấy (Admin+) hoặc cập nhật (SuperAdmin only) trạng thái công tắc tổng quảng cáo."""
    if request.method == 'GET':
        s_en = SystemSetting.objects.filter(key='ads_master_enabled').first()
        s_vip = SystemSetting.objects.filter(key='ads_hide_for_vip').first()
        return Response({
            'enabled': s_en.value.lower() == 'true' if s_en and s_en.value else True,
            'hide_for_vip': s_vip.value.lower() == 'true' if s_vip and s_vip.value else True,
        })

    user, _ = authenticate_request_user(request)
    if not user or resolve_user_role(user) != 'superadmin':
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    enabled_bool = _parse_bool(request.data.get('enabled', True), default=True)
    hide_vip_bool = _parse_bool(request.data.get('hide_for_vip', True), default=True)
    SystemSetting.objects.update_or_create(
        key='ads_master_enabled',
        defaults={'value': 'true' if enabled_bool else 'false'},
    )
    SystemSetting.objects.update_or_create(
        key='ads_hide_for_vip',
        defaults={'value': 'true' if hide_vip_bool else 'false'},
    )
    _invalidate_ads_cache()
    _log_ad_audit(
        request,
        user,
        action='UPDATE_ADS_MASTER_SWITCH',
        target_model='SystemSetting',
        target_id='ads_master_enabled',
        details=f"enabled={enabled_bool}, hide_for_vip={hide_vip_bool}",
    )
    return Response({
        'detail': 'Đã cập nhật công tắc tổng quảng cáo!',
        'enabled': enabled_bool,
        'hide_for_vip': hide_vip_bool,
    })


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def toggleMasterPreroll(request):
    user, _ = authenticate_request_user(request)
    action = str(request.data.get('action', 'disable_all')).strip()
    preroll_qs = Advertisement.objects.filter(position='player_preroll')

    if action == 'delete_all':
        count = preroll_qs.count()
        preroll_qs.delete()
        _invalidate_ads_cache()
        _log_ad_audit(
            request,
            user,
            action='DELETE_ALL_PREROLL_ADS',
            details=f"Deleted {count} player_preroll ads",
        )
        return Response({'detail': f'Đã gỡ vĩnh viễn {count} quảng cáo video Pre-roll khỏi hệ thống!', 'active_count': 0})

    if action == 'enable_all':
        raw_skip = request.data.get('skip_delay_seconds', 5)
        try:
            skip_sec = max(0, min(60, int(raw_skip if raw_skip is not None else 5)))
        except (ValueError, TypeError):
            return Response({'detail': 'skip_delay_seconds phải là số nguyên từ 0 đến 60.'}, status=status.HTTP_400_BAD_REQUEST)

        target_url = request.build_absolute_uri('/')[:-1] if request else '/'
        if not preroll_qs.exists():
            Advertisement.objects.create(
                title='Video Quảng Cáo Tài Trợ Đầu Phim (Pre-roll)',
                position='player_preroll',
                media_type='video',
                media_url='https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/ForBiggerBlazes.mp4',
                target_url=target_url,
                skip_delay_seconds=skip_sec,
                is_active=True,
            )
        else:
            preroll_qs.update(is_active=True, skip_delay_seconds=skip_sec)
        _invalidate_ads_cache()
        _log_ad_audit(
            request,
            user,
            action='ENABLE_ALL_PREROLL_ADS',
            details=f"Enabled player_preroll ads (skip_delay_seconds={skip_sec})",
        )
        return Response({'detail': 'Đã BẬT quảng cáo video Pre-roll!', 'active_count': preroll_qs.count()})

    preroll_qs.update(is_active=False)
    _invalidate_ads_cache()
    _log_ad_audit(
        request,
        user,
        action='DISABLE_ALL_PREROLL_ADS',
        details='Disabled all player_preroll ads',
    )
    return Response({'detail': 'Đã TẮT quảng cáo video Pre-roll!', 'active_count': 0})


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def createAd(request):
    user, _ = authenticate_request_user(request)
    serializer = AdvertisementAdminWriteSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    ad = serializer.save()
    _invalidate_ads_cache()
    _log_ad_audit(
        request,
        user,
        action='CREATE_AD',
        target_model='Advertisement',
        target_id=str(ad._id),
        details=f"Created ad '{ad.title}' ({ad.position}, {ad.media_type})",
    )
    return Response(AdvertisementPublicSerializer(ad, context={'request': request, 'is_admin': True}).data, status=status.HTTP_201_CREATED)


@api_view(['PUT', 'PATCH'])
@permission_classes([IsSuperAdmin])
def updateAd(request, pk):
    user, _ = authenticate_request_user(request)
    uid = _parse_uuid(pk)
    if uid is None:
        return Response({'detail': 'Mã định danh quảng cáo không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    ad = Advertisement.objects.filter(_id=uid).first()
    if ad is None:
        return Response({'detail': 'Quảng cáo không tồn tại'}, status=status.HTTP_404_NOT_FOUND)

    serializer = AdvertisementAdminWriteSerializer(ad, data=request.data, partial=True)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    updated = serializer.save()
    _invalidate_ads_cache()
    _log_ad_audit(
        request,
        user,
        action='UPDATE_AD',
        target_model='Advertisement',
        target_id=str(updated._id),
        details=f"Updated ad '{updated.title}' ({updated.position})",
    )
    return Response(AdvertisementPublicSerializer(updated, context={'request': request, 'is_admin': True}).data)


@api_view(['DELETE'])
@permission_classes([IsSuperAdmin])
def deleteAd(request, pk):
    user, _ = authenticate_request_user(request)
    uid = _parse_uuid(pk)
    if uid is None:
        return Response({'detail': 'Mã định danh quảng cáo không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    ad = Advertisement.objects.filter(_id=uid).first()
    if ad is None:
        return Response({'detail': 'Quảng cáo không tồn tại'}, status=status.HTTP_404_NOT_FOUND)

    title = ad.title
    ad.delete()
    cache.delete(f"ad_exists_{uid}")
    _invalidate_ads_cache()
    _log_ad_audit(
        request,
        user,
        action='DELETE_AD',
        target_model='Advertisement',
        target_id=str(uid),
        details=f"Deleted ad '{title}'",
    )
    return Response({'detail': 'Đã xóa quảng cáo'})


def _get_cached_layout_base(device: str = '', *, bypass_cache: bool = False) -> dict:
    """
    Cache neutral layout placements in Redis keyed by ads_version (SSoT Single Key):
    - Dùng 1 cache key duy nhất: ads_layout_v{ver}.
    - Query toàn bộ quảng cáo active không lọc bỏ theo device.
    - Rewrites media URLs dynamically via Single CDN rewriter (`rewrite_image_to_cdn`).
    - Preserves consistent ordering (`sort_order`, `-priority`, `-createdAt`, `-_id`).
    """
    ads_ver = _get_ads_layout_version()
    cache_key = f"ads_layout_v{ads_ver}"
    if not bypass_cache:
        cached = cache.get(cache_key)
        if isinstance(cached, dict) and 'items' in cached:
            return cached

    s_map = dict(
        SystemSetting.objects.filter(
            key__in=["ads_master_enabled", "ads_hide_for_vip"]
        ).values_list("key", "value")
    )
    master_enabled = (s_map.get("ads_master_enabled") or "true").strip().lower() != "false"
    hide_for_vip = (s_map.get("ads_hide_for_vip") or "true").strip().lower() != "false"

    qs = Advertisement.objects.filter(is_active=True)

    from core.services.cdn_rewriter import rewrite_image_to_cdn

    items = []
    for ad in qs.order_by('sort_order', '-priority', '-createdAt', '-_id'):
        p_zone = ad.placement or ad.position
        p_frame_url = None
        if ad.media_type in ('custom_html', 'iframe', 'html', 'script', 'lottie') or ad.html_content:
            p_frame_url = f"/p-frame/{ad._id}/"

        raw_media = str(ad.media_url or '').strip()
        rewritten_media = rewrite_image_to_cdn(raw_media) if raw_media else ''
        raw_mobile_media = str(getattr(ad, 'mobile_media_url', '') or '').strip()
        rewritten_mobile_media = rewrite_image_to_cdn(raw_mobile_media) if raw_mobile_media else ''
        raw_tv_media = str(getattr(ad, 'tv_media_url', '') or '').strip()
        rewritten_tv_media = rewrite_image_to_cdn(raw_tv_media) if raw_tv_media else ''

        items.append({
            'id': str(ad._id),
            'title': ad.title,
            'zone': p_zone,
            'placement': p_zone,
            'position': ad.position or p_zone,
            'media_type': ad.media_type,
            'media_url': rewritten_media,
            'mobile_media_url': rewritten_mobile_media,
            'tv_media_url': rewritten_tv_media,
            'target_url': ad.target_url or '',
            'vast_url': ad.vast_url or '',
            'animation_preset': ad.animation_preset or 'none',
            'custom_css_class': ad.custom_css_class or '',
            'allow_close': ad.allow_close,
            'open_in_new_tab': ad.open_in_new_tab,
            'sort_order': ad.sort_order,
            'priority': ad.priority,
            'target_device': ad.target_device or ad.device_target or 'all',
            'device_target': ad.device_target or ad.target_device or 'all',
            'frequency_capping_minutes': ad.frequency_capping_minutes,
            'frequency_cap_per_session': ad.frequency_cap_per_session,
            'cooldown_minutes': ad.cooldown_minutes,
            'slot_config': ad.slot_config or {},
            'size_preset': ad.size_preset or 'auto',
            'object_fit': ad.object_fit or 'contain',
            'width_px': ad.width_px,
            'height_px': ad.height_px,
            'max_width_px': ad.max_width_px,
            'alignment': ad.alignment or 'center',
            'corner_position': ad.corner_position or 'bottom_right',
            'offset_bottom_px': ad.offset_bottom_px,
            'cta_text': ad.cta_text or '',
            'badge_label': ad.badge_label or 'Tài trợ',
            'skip_delay_seconds': ad.skip_delay_seconds,
            'midroll_at_seconds': ad.midroll_at_seconds,
            'hide_for_vip': ad.hide_for_vip,
            'p_frame_url': p_frame_url,
            '_start_at': ad.start_at.isoformat() if ad.start_at else None,
            '_end_at': ad.end_at.isoformat() if ad.end_at else None,
            '_exclude_paths': ad.exclude_paths or '',
        })

    payload = {
        'master_enabled': master_enabled,
        'hide_for_vip': hide_for_vip,
        'items': items,
    }
    cache.set(cache_key, payload, timeout=60)
    return payload


@api_view(['GET'])
@permission_classes([AllowAny])
def getLayoutPlacements(request):
    """
    Neutral layout placement API (Anti-AdBlock neutral endpoint).
    Endpoint: /api/v1/layout/placements/
    Decoupled VIP status from public placement payload cache so public placements
    can be cached at CDN/Edge with `Cache-Control: public, s-maxage=60, stale-while-revalidate=180`.
    """
    raw_zone = request.query_params.get('zone') or request.query_params.get('placement') or ''
    raw_path = (request.query_params.get('path') or '').strip()
    raw_page = (request.query_params.get('page') or '').strip()
    current_path = raw_path
    if not current_path and raw_page:
        current_path = raw_page if raw_page.startswith('/') else f'/{raw_page}'
    user = getattr(request, 'user', None)
    bypass_cache = bool(
        request.query_params.get('fresh') == '1'
        and user
        and getattr(user, 'is_authenticated', False)
        and (getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False))
    )

    base = _get_cached_layout_base(bypass_cache=bypass_cache)
    master_enabled = bool(base.get('master_enabled', True))
    hide_for_vip = bool(base.get('hide_for_vip', True))

    has_auth_credentials = bool(
        request.META.get('HTTP_AUTHORIZATION')
        or request.COOKIES.get('access_token')
        or (getattr(request, 'user', None) and request.user.is_authenticated)
    )

    is_vip = False
    if has_auth_credentials and hide_for_vip:
        is_vip = _is_vip_user(request, hide_for_vip_enabled=hide_for_vip)

    if not master_enabled or (is_vip and hide_for_vip):
        resp = Response({'placements': [], 'total': 0})
        resp['Cache-Control'] = 'private, no-cache, no-store, must-revalidate'
        resp['Vary'] = 'Cookie, Authorization'
        return resp

    zones = {z.strip() for z in raw_zone.split(',') if z.strip()} if raw_zone else None
    clean_page = raw_page.lstrip('/').lower()
    now = timezone.now()
    placements = []

    for item in base.get('items') or []:
        if zones is not None:
            if item.get('placement') not in zones and item.get('position') not in zones:
                continue

        if is_vip and item.get('hide_for_vip', True):
            continue

        if clean_page and clean_page != 'all':
            sc = item.get('slot_config') or {}
            if isinstance(sc, dict):
                inc_pages = sc.get('pages') or sc.get('include_pages')
                if isinstance(inc_pages, list) and inc_pages:
                    allowed_pages = {str(p).strip().lstrip('/').lower() for p in inc_pages if str(p).strip()}
                    if allowed_pages and 'all' not in allowed_pages and clean_page not in allowed_pages:
                        continue
                exc_pages = sc.get('exclude_pages')
                if isinstance(exc_pages, list) and exc_pages:
                    blocked_pages = {str(p).strip().lstrip('/').lower() for p in exc_pages if str(p).strip()}
                    if clean_page in blocked_pages:
                        continue

        raw_start = item.get('_start_at')
        if raw_start:
            dt_start = parse_datetime(str(raw_start))
            if dt_start is not None:
                if timezone.is_naive(dt_start):
                    dt_start = timezone.make_aware(dt_start, timezone.get_current_timezone())
                if dt_start > now:
                    continue

        raw_end = item.get('_end_at')
        if raw_end:
            dt_end = parse_datetime(str(raw_end))
            if dt_end is not None:
                if timezone.is_naive(dt_end):
                    dt_end = timezone.make_aware(dt_end, timezone.get_current_timezone())
                if dt_end < now:
                    continue

        ex_raw = item.get('_exclude_paths') or ''
        if current_path and ex_raw:
            ex_paths = [p.strip() for p in ex_raw.split(',') if p.strip()]
            if any(current_path.startswith(p) for p in ex_paths):
                continue

        placements.append({k: v for k, v in item.items() if not k.startswith('_')})

    resp = Response({'placements': placements, 'total': len(placements)})
    if has_auth_credentials:
        resp['Cache-Control'] = 'private, max-age=60'
        resp['Vary'] = 'Cookie, Authorization'
    else:
        resp['Cache-Control'] = 'public, s-maxage=60, stale-while-revalidate=180'
        resp['Vary'] = 'Accept-Encoding, Cookie, Authorization'
    return resp


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([AdTrackThrottle])
def neutralTelemetryPing(request):
    """
    Neutral telemetry endpoint to track impression and click without adblock trigger (0 DB write).
    Endpoint: /api/v1/telemetry/p/
    Accepts: {"id": "<uuid>", "event": "impression" | "click", "type": "impression" | "click"}
    Includes 60s per-IP deduplication consistent with trackAdImpression/trackAdClick (I-M4).
    """
    raw_id = request.data.get('id') or request.data.get('ad_id') or request.data.get('p')
    uid = _parse_uuid(raw_id)
    if uid is None:
        return Response({'ok': False, 'detail': 'Invalid identifier'}, status=status.HTTP_400_BAD_REQUEST)

    if not _ensure_ad_exists(uid):
        return Response({'ok': False, 'detail': 'Unknown identifier'}, status=status.HTTP_404_NOT_FOUND)

    event_type = str(
        request.data.get('event')
        or request.data.get('type')
        or request.data.get('action')
        or 'impression'
    ).strip().lower()
    kind = 'click' if event_type in ('click', 'c') else 'imp'

    client_ip = get_client_ip(request)
    dedup_key = f"ad_dedup_{kind}_{uid}_{client_ip}"
    if not cache.add(dedup_key, '1', timeout=_AD_TRACK_DEDUP_TTL_SECONDS):
        return Response({'ok': True, 'deduplicated': True, 't': int(timezone.now().timestamp())})

    _buffer_ad_metric(str(uid), kind=kind)

    return Response({'ok': True, 't': int(timezone.now().timestamp())})


def _safe_inline_json(value) -> str:
    """Serialize JSON safely for inline <script> context, escaping </script and HTML meta-chars (I-C8)."""
    dumped = json.dumps(value, ensure_ascii=False)
    return (
        dumped.replace('&', '\\u0026')
        .replace('<', '\\u003c')
        .replace('>', '\\u003e')
        .replace('</', '<\\/')
        .replace('\u2028', '\\u2028')
        .replace('\u2029', '\\u2029')
    )


def _neutralize_script_breakout(raw_markup: str) -> str:
    """Escape case-insensitive </script sequences inside inline JSON/script blobs to prevent tag breakout."""
    return re.sub(r'</script', '<\\/script', str(raw_markup or ''), flags=re.IGNORECASE)


def _extract_safe_csp_origin(raw_url: str) -> str:
    """Extract a strict `scheme://host[:port]` origin safe for CSP source lists, or ''."""
    if not raw_url or not isinstance(raw_url, str):
        return ''
    try:
        parsed = urlparse(raw_url.strip())
    except ValueError:
        return ''
    scheme = (parsed.scheme or '').lower()
    if scheme not in ('http', 'https'):
        return ''
    host = (parsed.hostname or '').strip().lower()
    if not host or any(ch in host for ch in (' ', '\t', '\r', '\n', ';', ',', "'", '"', '\\')):
        return ''
    try:
        port = parsed.port
    except ValueError:
        return ''
    if port is not None:
        if (scheme == 'https' and port == 443) or (scheme == 'http' and port == 80):
            return f"{scheme}://{host}"
        return f"{scheme}://{host}:{port}"
    return f"{scheme}://{host}"


def _extract_validated_script_csp_origin(script_url: str, request_origin: str) -> str:
    """Return the exact allowed CSP script origin for a validated script_url, or ''."""
    clean = str(script_url or '').strip()
    if not clean:
        return ''
    if clean.startswith('/') and not clean.startswith('//'):
        return request_origin
    try:
        parsed = urlparse(clean)
    except ValueError:
        return ''
    scheme = (parsed.scheme or '').lower()
    host = (parsed.hostname or '').strip().lower()
    if scheme == 'https' or (scheme == 'http' and host in ('localhost', '127.0.0.1')):
        return _extract_safe_csp_origin(clean)
    return ''


@xframe_options_exempt
def renderSandboxedPFrame(request, ad_id):
    """
    Sandboxed iframe endpoint for secure HTML/JS ad rendering.
    Endpoint: /p-frame/<uuid:ad_id>/
    Renders custom HTML/JS inside an opaque sandboxed origin (`sandbox allow-scripts allow-popups
    allow-popups-to-escape-sandbox allow-forms` — NO `allow-same-origin`) with strict CSP
    (`frame-ancestors 'self'`, `object-src 'none'`, `base-uri 'none'`, NO `'unsafe-eval'`,
    and exact allowlisted script origins for Lottie / external script ads).
    """
    uid = _parse_uuid(ad_id)
    if uid is None:
        return HttpResponse("Invalid Frame ID", status=400, content_type="text/plain; charset=utf-8")

    ad = Advertisement.objects.filter(_id=uid, is_active=True).first()
    if not ad:
        return HttpResponse("Placement Not Found", status=404, content_type="text/plain; charset=utf-8")

    from core.services.cdn_rewriter import rewrite_image_to_cdn

    raw_html = ad.html_content or ''
    script_url = (ad.script_url or '').strip()
    target_url = ad.target_url or ''
    media_url = rewrite_image_to_cdn(ad.media_url or '') if ad.media_url else ''

    try:
        raw_host = (request.get_host() or '').strip()
    except Exception:
        raw_host = ''
    request_origin = _extract_safe_csp_origin(f"{request.scheme}://{raw_host}") if raw_host else ''
    validated_script_origin = _extract_validated_script_csp_origin(script_url, request_origin)
    safe_script_url = script_url if validated_script_origin else ''

    safe_title = html.escape(ad.title or '')
    safe_target = html.escape(target_url, quote=True)
    safe_media = html.escape(media_url, quote=True)

    # Build safe sandboxed frame HTML
    script_tag = f'<script src="{html.escape(safe_script_url, quote=True)}"></script>' if safe_script_url else ''
    body_content = ''

    if ad.media_type in ('custom_html', 'html') and raw_html:
        body_content = _neutralize_script_breakout(raw_html)
    elif ad.media_type == 'iframe' and target_url:
        body_content = f'<iframe src="{safe_target}" width="100%" height="100%" frameborder="0" scrolling="no" allowfullscreen sandbox="allow-scripts allow-popups"></iframe>'
    elif ad.media_type == 'lottie' and (media_url or raw_html):
        lottie_src_json = _safe_inline_json(media_url or '')
        fallback_link = f'<a href="{safe_target}" target="_blank" rel="noopener noreferrer">{safe_title}</a>' if target_url else safe_title
        body_content = f'''
        <div id="lottie-container" style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;"></div>
        <script src="/static/vendor/lottie.min.js" defer></script>
        <script>
          window.addEventListener('DOMContentLoaded', function() {{
            var container = document.getElementById('lottie-container');
            var src = {lottie_src_json};
            if (window.lottie && typeof window.lottie.loadAnimation === 'function' && src) {{
              window.lottie.loadAnimation({{
                container: container,
                renderer: 'svg',
                loop: true,
                autoplay: true,
                path: src
              }});
            }} else if (container) {{
              container.innerHTML = {_safe_inline_json(fallback_link)};
            }}
          }});
        </script>
        '''
    elif safe_script_url:
        body_content = f"{script_tag}\n{_neutralize_script_breakout(raw_html)}"
    else:
        link_target = ' target="_blank" rel="noopener noreferrer"' if ad.open_in_new_tab else ''
        body_content = f'<a href="{safe_target}"{link_target}><img src="{safe_media}" alt="{safe_title}" style="max-width:100%;height:auto;display:block;" /></a>'

    frame_html = f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{safe_title}</title>
  <style>
    *, *:before, *:after {{ box-sizing: border-box; }}
    html, body {{ margin: 0; padding: 0; width: 100%; height: 100%; overflow: hidden; background: transparent; }}
    a {{ text-decoration: none; display: block; }}
    img, video {{ max-width: 100%; height: auto; display: block; }}
  </style>
</head>
<body>
{body_content}
</body>
</html>"""

    # Derive exact script-src allowlist because `'self'` does not match an opaque CSP `sandbox` origin.
    script_sources: list[str] = []
    if ad.media_type == 'lottie':
        if request_origin:
            script_sources.append(request_origin)
        script_sources.append("'unsafe-inline'")
    elif ad.media_type == 'script' or safe_script_url:
        if validated_script_origin:
            script_sources.append(validated_script_origin)
        script_sources.append("'unsafe-inline'")
    else:
        script_sources.append("'unsafe-inline'")
    script_src_directive = ' '.join(dict.fromkeys(s for s in script_sources if s))
    origin_prefix = f"{request_origin} " if request_origin else ""

    response = HttpResponse(frame_html, content_type='text/html; charset=utf-8')
    response['Content-Security-Policy'] = (
        "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms; "
        f"default-src {origin_prefix}https: data: blob: 'unsafe-inline'; "
        f"script-src {script_src_directive}; "
        f"style-src {origin_prefix}'unsafe-inline'; "
        f"img-src {origin_prefix}https: data: blob:; "
        f"media-src {origin_prefix}https: data: blob:; "
        "frame-ancestors 'self'; "
        "object-src 'none'; "
        "base-uri 'none';"
    )
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'public, max-age=300'
    return response
