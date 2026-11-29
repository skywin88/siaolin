import gzip
import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile

import django
from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.http import FileResponse
from django.utils import timezone
from rest_framework import serializers as drf_serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core.cache_keys import (
    ACTIVE_SERVER_NODES_KEY,
    bump_hero_version,
    bump_movie_catalog_version,
    bump_server_nodes_version,
    bump_site_config_version_cache,
    invalidate_hero_caches,
)
from core.models import BrokenReport, ServerNode, SystemSetting, TranscodeJob
from core.permissions import SUPERADMIN_ONLY_ROLES, IsAdminOrSuperAdmin, IsSuperAdmin, resolve_user_role
from core.services.security import is_safe_public_url
from core.write_serializers import (
    AdminSystemSettingsWriteSerializer,
    SUPERADMIN_ONLY_SETTING_KEYS,
    validate_safe_http_or_local_url,
    validate_server_node_type,
)

from ._shared import (
    _facade_attr,
    _get_authenticated_admin,
    _get_superadmin_or_admin_user,
    _invalidate_ads_cache,
    _invalidate_movie_cache,
    _invalidate_site_settings_cache,
    _invalidate_taxonomy_cache,
    _log_admin_action,
    _parse_uuid_safe,
)

logger = logging.getLogger('core.views.admin_suite_views')

SENSITIVE_KEYS = {
    'tmdb_api_key',
    'stream_token_secret',
    'stream_signing_secret',
    'internal_sync_secret',
    'r2_secret_access_key',
    'turnstile_secret_key',
    'chat_encryption_key',
    'smtp_password',
    'smtp_user',
    'mailjet_api_key',
    'mailjet_secret_key',
}

# Non-sensitive SSOT brand/UI keys actively read by site_config_views._build_bootstrap_payload & getPublicSiteConfig
_EXTRA_ADMIN_BRAND_UI_SETTING_KEYS = frozenset({
    'site_slogan',
    'site_url',
    'site_logo',
    'site_favicon',
    'header_announcement_enabled',
    'header_announcement_text',
    'header_announcement_link',
    'theme_preset',
    'theme_primary_color',
    'theme_bg_style',
    'theme_ambient_glow',
    'theme_surface_brightness',
    'theme_card_glow',
    'theme_hero_spotlight',
    'footer_contact_email',
    'footer_contact_telegram',
    'footer_contact_hotline',
    'footer_contact_zalo',
    'footer_contact_facebook',
    'footer_contact_address',
    'footer_copyright_text',
    'footer_dmca_text',
    'watch_vpn_notice',
    'watch_server_notice',
    'header_categories',
    'explore_pills',
    'topic_cards',
    'trending_keywords',
})

_SAFE_PUBLIC_CACHE_PATTERNS = (
    'movie_detail_*',
    'movies_v*',
    'filter_v*',
    'top_movies_*',
    'curated_dashboard_*',
    'search_suggest_*',
    'public_collection*',
    'sitemap_*',
    'cdn_hls_m3u8_*',
    'clean_m3u8_*',
    'hls_m3u8_*',
    'v1_m3u8_*',
    'active_ads_*',
    'ads_bundle_*',
    'sub_vtt_*',
    'img_pxy_*',
    'public_site_*',
)


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getStreamSecurityConfig(request):
    """Cấu hình bảo mật Hotlink, Signed URL, AES-128 (đồng bộ khóa SSOT B-H16)."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    def _get_val(k, default):
        s = SystemSetting.objects.filter(key=k).first()
        return s.value if s and s.value is not None else default

    raw_ttl = _get_val('stream_signed_url_ttl', '') or _get_val('stream_token_ttl_seconds', '14400')
    try:
        ttl_int = max(60, int(str(raw_ttl).strip()))
    except (ValueError, TypeError):
        ttl_int = 14400

    default_domains = getattr(settings, 'SITE_DOMAIN_LIST', ['localhost'])
    default_allowed_str = ','.join(default_domains) if default_domains else 'localhost'
    return Response({
        'hotlink_protection': _get_val('stream_hotlink_protection', 'true').lower() == 'true',
        'allowed_domains': [d.strip() for d in _get_val('stream_allowed_domains', default_allowed_str).split(',') if d.strip()],
        'signed_url_enabled': _get_val('stream_signed_url_enabled', 'true').lower() == 'true',
        'signed_url_ttl': ttl_int,
        'token_ttl_seconds': ttl_int,
        'obfuscation': _get_val('stream_obfuscation', 'true').lower() == 'true',
        'aes128_default': _get_val('stream_aes128_default', 'true').lower() == 'true',
    })


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def saveStreamSecurityConfig(request):
    """Lưu cấu hình bảo mật luồng phát (đồng bộ khóa SSOT với write_serializers.py & security.py B-H16)."""
    user = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data if isinstance(request.data, dict) else {}
    raw_ttl = data.get('signed_url_ttl', data.get('token_ttl_seconds', 14400))
    try:
        ttl_val = max(60, int(raw_ttl))
    except (ValueError, TypeError):
        return Response({'detail': 'signed_url_ttl phải là số nguyên >= 60 giây.'}, status=status.HTTP_400_BAD_REQUEST)

    default_domains = getattr(settings, 'SITE_DOMAIN_LIST', None) or ['localhost']
    raw_domains = data.get('allowed_domains', default_domains)
    if isinstance(raw_domains, list):
        allowed_domains_str = ','.join(str(d).strip() for d in raw_domains if str(d).strip())
    else:
        allowed_domains_str = str(raw_domains or '').strip()

    mapping = {
        'stream_hotlink_protection': str(bool(data.get('hotlink_protection', True))).lower(),
        'stream_allowed_domains': allowed_domains_str,
        'stream_signed_url_enabled': str(bool(data.get('signed_url_enabled', True))).lower(),
        'stream_signed_url_ttl': str(ttl_val),
        'stream_token_ttl_seconds': str(ttl_val),
        'stream_obfuscation': str(bool(data.get('obfuscation', True))).lower(),
        'stream_aes128_default': str(bool(data.get('aes128_default', True))).lower(),
    }
    for k, v in mapping.items():
        SystemSetting.objects.update_or_create(key=k, defaults={'value': v})

    _invalidate_site_settings_cache()
    _invalidate_movie_cache()
    _log_admin_action(
        request, user, 'save_stream_security_config', 'SystemSetting', 'stream_security',
        'Cập nhật cấu hình bảo mật luồng phát',
    )
    return Response({'detail': 'Cập nhật cấu hình bảo mật luồng phát thành công!'})


class _AutoCleanupFile:
    """File-like wrapper for FileResponse that deletes the temporary file when closed."""

    def __init__(self, path: str):
        self._path = path
        self._file = open(path, 'rb')

    def read(self, size: int = -1):
        return self._file.read(size)

    def __iter__(self):
        return iter(self._file)

    def close(self):
        try:
            self._file.close()
        finally:
            if self._path and os.path.exists(self._path):
                try:
                    os.remove(self._path)
                except Exception:
                    pass


@api_view(['GET'])
@permission_classes([IsSuperAdmin])
def exportDatabaseBackup(request):
    """Xuất nhanh snapshot CSDL SQLite / Backup an toàn dạng streaming chỉ dành riêng cho Super Admin."""
    user = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    _log_admin_action(request, user, 'export_backup', 'Database', '', 'Super Admin tải snapshot CSDL về máy')
    db_engine = settings.DATABASES['default']['ENGINE']
    db_name = settings.DATABASES['default']['NAME']

    if 'sqlite' in db_engine:
        db_path = str(db_name)
        if not os.path.exists(db_path):
            return Response({'detail': 'Không tìm thấy file CSDL SQLite.'}, status=status.HTTP_404_NOT_FOUND)

        temp_snapshot = tempfile.NamedTemporaryFile(suffix='.sqlite3', delete=False)
        tmp_path = temp_snapshot.name
        temp_snapshot.close()
        src_conn = None
        dst_conn = None
        try:
            src_conn = sqlite3.connect(db_path)
            dst_conn = sqlite3.connect(tmp_path)
            src_conn.backup(dst_conn)
        except Exception as e:
            logger.error("exportDatabaseBackup SQLite backup error: %s", e, exc_info=True)
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            return Response({'detail': 'Lỗi tạo bản sao lưu SQLite an toàn.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        finally:
            if dst_conn is not None:
                try:
                    dst_conn.close()
                except Exception:
                    pass
            if src_conn is not None:
                try:
                    src_conn.close()
                except Exception:
                    pass

        filename = f"meophim_backup_{timezone.now().strftime('%Y%m%d_%H%M%S')}.sqlite3"
        return FileResponse(
            _AutoCleanupFile(tmp_path),
            as_attachment=True,
            filename=filename,
            content_type='application/x-sqlite3',
        )

    call_cmd_fn = _facade_attr('call_command', call_command)
    temp_dump = tempfile.NamedTemporaryFile(suffix='.json.gz', delete=False)
    tmp_path = temp_dump.name
    temp_dump.close()
    try:
        with gzip.open(tmp_path, 'wt', encoding='utf-8') as f:
            call_cmd_fn('dumpdata', '--exclude', 'contenttypes', '--exclude', 'auth.permission', stdout=f)
    except Exception as e:
        logger.error("exportDatabaseBackup error: %s", e, exc_info=True)
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        return Response({'detail': 'Lỗi xuất dữ liệu sao lưu.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    filename = f"meophim_db_dump_{timezone.now().strftime('%Y%m%d_%H%M%S')}.json.gz"
    return FileResponse(
        _AutoCleanupFile(tmp_path),
        as_attachment=True,
        filename=filename,
        content_type='application/gzip',
    )


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getSystemSettings(request):
    """Toàn bộ cấu hình hệ thống (lọc bỏ các khóa bí mật Zero-Trust, chỉ 1 truy vấn DB) kèm cấu hình động SSOT."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    from core.views.movie_views import get_or_seed_dynamic_site_ui_config
    raw_dict = dict(SystemSetting.objects.values_list('key', 'value'))
    dynamic_ui = get_or_seed_dynamic_site_ui_config(raw_dict)

    result = {k: v for k, v in raw_dict.items() if k not in SENSITIVE_KEYS}
    result.setdefault('streaming_servers', dynamic_ui.get('streaming_servers', []))
    result.setdefault('promo_banner', dynamic_ui.get('promo_banner'))
    return Response(result)


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def saveSystemSettings(request):
    """
    Lưu cấu hình hệ thống (chặn Mass Assignment & Admin -> SuperAdmin privilege escalation
    thông qua AdminSystemSettingsWriteSerializer theo đúng phân cấp vai trò).
    """
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data
    if not isinstance(data, dict):
        return Response({'detail': 'Dữ liệu cài đặt không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    user_role = resolve_user_role(user)
    standard_scalar_payload = {}
    extra_ui_payload = {}
    streaming_servers_payload = None
    promo_banner_payload = None

    for raw_k, raw_v in data.items():
        k = str(raw_k or '').strip()
        if not k or k == 'site_config_version':
            continue
        if k == 'streaming_servers' and isinstance(raw_v, list):
            streaming_servers_payload = raw_v
            continue
        if k == 'promo_banner' and isinstance(raw_v, dict):
            promo_banner_payload = raw_v
            continue

        if isinstance(raw_v, bool):
            norm_v = 'true' if raw_v else 'false'
        elif raw_v is None:
            norm_v = ''
        elif isinstance(raw_v, (dict, list)):
            norm_v = json.dumps(raw_v, ensure_ascii=False)
        else:
            norm_v = str(raw_v)

        if k in _EXTRA_ADMIN_BRAND_UI_SETTING_KEYS:
            if len(norm_v) > 20000:
                return Response({k: 'Giá trị cấu hình quá dài (tối đa 20,000 ký tự).'}, status=status.HTTP_400_BAD_REQUEST)
            if k in ('header_announcement_link', 'site_logo', 'site_favicon') and norm_v.strip():
                try:
                    norm_v = validate_safe_http_or_local_url(
                        norm_v,
                        allow_relative=True,
                        allow_http_dev=bool(getattr(settings, 'DEBUG', False)),
                    )
                except drf_serializers.ValidationError as exc:
                    detail = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
                    return Response({k: str(detail)}, status=status.HTTP_400_BAD_REQUEST)
            elif k == 'site_url' and norm_v.strip():
                try:
                    norm_v = validate_safe_http_or_local_url(
                        norm_v,
                        allow_relative=False,
                        allow_http_dev=bool(getattr(settings, 'DEBUG', False)),
                    )
                except drf_serializers.ValidationError as exc:
                    detail = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
                    return Response({k: str(detail)}, status=status.HTTP_400_BAD_REQUEST)
            extra_ui_payload[k] = norm_v
        else:
            standard_scalar_payload[k] = norm_v

    # B-C6: Regular admins submitting full settings form can save non-superadmin keys;
    # ignore unchanged SUPERADMIN_ONLY_SETTING_KEYS and return 403 ONLY if they attempt to MODIFY one.
    if user_role != 'superadmin' and standard_scalar_payload:
        super_keys_in_req = [k for k in standard_scalar_payload.keys() if k in SUPERADMIN_ONLY_SETTING_KEYS]
        if super_keys_in_req:
            existing_super_map = dict(
                SystemSetting.objects.filter(key__in=super_keys_in_req).values_list('key', 'value')
            )
            for sk in super_keys_in_req:
                if sk in existing_super_map:
                    existing_norm = str(existing_super_map[sk] if existing_super_map[sk] is not None else '').strip()
                    incoming_norm = str(standard_scalar_payload[sk] if standard_scalar_payload[sk] is not None else '').strip()
                    if incoming_norm == existing_norm or (
                        incoming_norm.lower() in ('true', 'false') and incoming_norm.lower() == existing_norm.lower()
                    ):
                        standard_scalar_payload.pop(sk, None)

    validated_standard = {}
    if standard_scalar_payload:
        ser = AdminSystemSettingsWriteSerializer(data=standard_scalar_payload, user_role=user_role)
        if not ser.is_valid():
            attempted_superadmin_keys = [
                k for k in standard_scalar_payload.keys()
                if k in SUPERADMIN_ONLY_SETTING_KEYS and user_role != 'superadmin'
            ]
            err_status = status.HTTP_403_FORBIDDEN if attempted_superadmin_keys else status.HTTP_400_BAD_REQUEST
            return Response(ser.errors, status=err_status)
        validated_standard = ser.validated_data

    updated_keys = []
    safe_url_fn = _facade_attr('is_safe_public_url', is_safe_public_url)

    if streaming_servers_payload is not None:
        should_update_servers = True
        if user_role != 'superadmin':
            existing_nodes_map = {
                str(n._id): {
                    'name': (n.name or '').strip(),
                    'server_type': (n.server_type or '').strip().lower(),
                    'base_url': (n.base_url or '').strip(),
                    'priority': int(n.priority if n.priority is not None else 1),
                    'is_active': bool(n.is_active),
                    'status': (n.status or 'online').strip().lower(),
                }
                for n in ServerNode.objects.all()
            }
            mutates_servers = False
            for idx, sv in enumerate(streaming_servers_payload, start=1):
                if not isinstance(sv, dict):
                    continue
                sv_uid = _parse_uuid_safe(sv.get('_id') or sv.get('id'))
                existing_snap = existing_nodes_map.get(str(sv_uid)) if sv_uid is not None else None
                if existing_snap is None:
                    mutates_servers = True
                    break
                incoming_snap = {
                    'name': str(sv.get('name') or sv.get('label') or existing_snap['name']).strip(),
                    'server_type': str(sv.get('server_type') or existing_snap['server_type']).strip().lower(),
                    'base_url': str(sv.get('base_url') if 'base_url' in sv else existing_snap['base_url']).strip(),
                    'priority': int(sv.get('priority', existing_snap['priority']) if sv.get('priority') is not None else existing_snap['priority']),
                    'is_active': bool(sv.get('is_active', existing_snap['is_active'])),
                    'status': str(sv.get('status') or existing_snap['status']).strip().lower(),
                }
                if incoming_snap != existing_snap:
                    mutates_servers = True
                    break
            if mutates_servers:
                return Response(
                    {'detail': 'Yêu cầu quyền Super Admin để thay đổi cấu hình streaming_servers.'},
                    status=status.HTTP_403_FORBIDDEN,
                )
            should_update_servers = False

        if should_update_servers:
            for idx, sv in enumerate(streaming_servers_payload, start=1):
                if not isinstance(sv, dict):
                    continue
                sv_uid = _parse_uuid_safe(sv.get('_id'))
                sv_obj = ServerNode.objects.filter(_id=sv_uid).first() if sv_uid is not None else None
                if not sv_obj:
                    sv_obj = ServerNode()
                raw_burl = str(sv.get('base_url') or '').strip()
                if raw_burl:
                    try:
                        raw_burl = validate_safe_http_or_local_url(raw_burl, allow_relative=False)
                    except drf_serializers.ValidationError as exc:
                        return Response(
                            {'detail': str(exc.detail[0] if isinstance(exc.detail, list) else exc.detail)},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    probe_burl = raw_burl.replace('{slug}', 'probe-slug').replace('{ep}', '1').replace('{episode}', '1')
                    if not safe_url_fn(probe_burl):
                        return Response(
                            {'detail': 'streaming_servers[].base_url trỏ tới địa chỉ nội bộ hoặc không an toàn (SSRF Protection).'},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                try:
                    valid_sv_type = validate_server_node_type(sv.get('server_type'), default='hls_cdn')
                except drf_serializers.ValidationError as exc:
                    detail_msg = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
                    return Response({'detail': str(detail_msg)}, status=status.HTTP_400_BAD_REQUEST)

                sv_obj.name = str(sv.get('name') or sv.get('label') or f'MeoPhim VIP #{idx}').strip()[:100]
                sv_obj.server_type = valid_sv_type
                sv_obj.base_url = raw_burl
                sv_prio = sv.get('priority')
                sv_obj.priority = int(sv_prio) if sv_prio is not None else idx
                sv_obj.is_active = bool(sv.get('is_active', True))
                sv_obj.status = str(sv.get('status') or 'online').strip()[:20]
                sv_obj.save()
            bump_server_nodes_version()
            cache.delete(ACTIVE_SERVER_NODES_KEY)
            updated_keys.append('streaming_servers')

    if promo_banner_payload is not None:
        from core.models import PromoBanner
        from core.serializers import PromoBannerSerializer
        promo_obj = PromoBanner.get_or_seed_home_vip_promo()
        p_ser = PromoBannerSerializer(promo_obj, data=promo_banner_payload, partial=True)
        if not p_ser.is_valid():
            return Response({'detail': 'Dữ liệu PromoBanner không hợp lệ.', 'errors': p_ser.errors}, status=status.HTTP_400_BAD_REQUEST)
        p_ser.save(updated_by=user)
        updated_keys.append('promo_banner')

    merged_settings = {}
    merged_settings.update(extra_ui_payload)
    merged_settings.update(validated_standard)
    for k, val_str in merged_settings.items():
        SystemSetting.objects.update_or_create(key=k, defaults={'value': val_str})
        updated_keys.append(k)

    _invalidate_site_settings_cache()
    _invalidate_ads_cache()
    _invalidate_movie_cache()
    from core.views.site_config_views import bump_site_config_version
    new_version = bump_site_config_version()

    _log_admin_action(
        request,
        user,
        'SAVE_SYSTEM_SETTINGS',
        'SystemSetting',
        '',
        f"Cập nhật cấu hình hệ thống ({len(updated_keys)} khóa): {', '.join(updated_keys[:10])}",
    )
    return Response({
        'status': 'ok',
        'config_version': new_version,
        'detail': 'Cấu hình hệ thống đã được cập nhật thành công!',
    })


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def purgeSystemCache(request):
    """
    Xóa bộ nhớ đệm Cache an toàn theo phân hệ (Granular Cache Purge).
    TUYỆT ĐỐI không gọi cache.clear() để bảo toàn toàn bộ security cache
    (JWT revocations, distributed mutex locks, rate limits, view/ad telemetry buffers).
    """
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    scope = str(request.data.get('scope', 'all')).strip().lower()
    if scope == 'movies':
        _invalidate_movie_cache()
        msg = 'Đã xóa bộ nhớ đệm Phim và Danh sách trang chủ thành công!'
    elif scope == 'ads':
        _invalidate_ads_cache()
        msg = 'Đã xóa bộ nhớ đệm Quảng cáo thành công!'
    elif scope == 'taxonomy':
        _invalidate_taxonomy_cache()
        msg = 'Đã xóa bộ nhớ đệm Thể loại & Danh mục thành công!'
    elif scope == 'settings':
        _invalidate_site_settings_cache()
        msg = 'Đã xóa bộ nhớ đệm Cài đặt hệ thống thành công!'
    else:
        _invalidate_movie_cache()
        _invalidate_ads_cache()
        _invalidate_taxonomy_cache()
        _invalidate_site_settings_cache()
        invalidate_hero_caches()
        bump_movie_catalog_version()
        bump_hero_version()
        bump_server_nodes_version()
        bump_site_config_version_cache()
        if hasattr(cache, 'delete_pattern'):
            for pat in _SAFE_PUBLIC_CACHE_PATTERNS:
                try:
                    cache.delete_pattern(pat)
                except Exception as exc:
                    logger.debug("purgeSystemCache delete_pattern '%s' skipped: %s", pat, exc)
        try:
            from core.services.cdn_rewriter import clear_cdn_settings_cache
            clear_cdn_settings_cache()
        except Exception:
            pass
        msg = 'Đã làm mới và xóa bộ nhớ đệm nội dung công khai thành công (bảo toàn toàn bộ phiên bảo mật)!'

    from core.views.site_config_views import bump_site_config_version
    new_version = bump_site_config_version()
    try:
        cache.set('nginx_cache_version_v1', new_version, timeout=86400 * 30)
    except Exception:
        pass
    try:
        from core.services.revalidation_service import trigger_nextjs_revalidation
        trigger_nextjs_revalidation(
            paths=['/', '/phimhay'],
            tags=['site-config', 'hero-banners', 'movies'],
            blocking=False,
        )
    except Exception as exc:
        logger.debug("purgeSystemCache Next.js revalidation skipped: %s", exc)

    _log_admin_action(request, user, 'PURGE_CACHE', 'Cache', scope, f'Dọn dẹp cache phân hệ {scope}')
    return Response({
        'detail': msg,
        'scope': scope,
        'success': True,
        'config_version': new_version,
        'nginx_version': new_version,
    })


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getStreamSecurityHealth(request):
    """Kiểm tra đo lường tình trạng bảo mật luồng phát, WAF và hàng đợi Transcoder."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    from core.middleware import _get_blacklisted_ips, _get_middleware_dynamic_config
    dyn_cfg = _get_middleware_dynamic_config()
    b_ips = _get_blacklisted_ips()

    pending_jobs = TranscodeJob.objects.filter(status__in=['pending', 'processing']).count()
    unresolved_reports = BrokenReport.objects.exclude(status='resolved').count()

    return Response({
        'hotlink_protection': dyn_cfg.get('hotlink_protection', False),
        'allowed_domains_count': len(dyn_cfg.get('allowed_domains', [])),
        'allowed_domains': dyn_cfg.get('allowed_domains', []),
        'maintenance_mode': dyn_cfg.get('maintenance_mode', False),
        'blacklisted_ips_count': len(b_ips),
        'waf_rate_limit_active': True,
        'pending_transcode_jobs': pending_jobs,
        'unresolved_broken_reports': unresolved_reports,
        'timestamp': timezone.now().isoformat(),
    })


@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getSystemInfo(request):
    """Thông tin hạ tầng và máy chủ."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    free_gb = 100.0
    try:
        _, _, free = shutil.disk_usage(settings.BASE_DIR)
        free_gb = round(free / (1024 ** 3), 1)
    except Exception:
        pass

    return Response({
        'version': 'MeoPhim Enterprise 3.0',
        'python': sys.version.split()[0],
        'django': django.__version__,
        'db_engine': settings.DATABASES['default']['ENGINE'].split('.')[-1],
        'ffmpeg': shutil.which('ffmpeg') is not None,
        'disk_free_gb': free_gb,
        'debug': settings.DEBUG,
        'server_time': timezone.now().isoformat(),
    })


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def testSmtpConnection(request):
    """Admin kiểm tra kết nối Mailjet / Gmail SMTP và gửi email test thử nghiệm."""
    user = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    target_email = (request.data.get('email') or user.email or 'admin@example.com').strip()
    if not target_email or '@' not in target_email:
        return Response({'detail': 'Vui lòng cung cấp email nhận thư kiểm tra hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    from core.views.user_views import send_otp_via_smtp
    smtp_host = (
        os.getenv('EMAIL_HOST')
        or getattr(settings, 'EMAIL_HOST', '')
        or SystemSetting.objects.filter(key='smtp_host').values_list('value', flat=True).first()
        or 'in-v3.mailjet.com'
    )
    smtp_port = (
        os.getenv('EMAIL_PORT')
        or getattr(settings, 'EMAIL_PORT', None)
        or SystemSetting.objects.filter(key='smtp_port').values_list('value', flat=True).first()
        or 587
    )
    smtp_from = (
        SystemSetting.objects.filter(key='smtp_from_email').values_list('value', flat=True).first()
        or os.getenv('DEFAULT_FROM_EMAIL')
        or getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@localhost')
    )
    subject = "[MeoPhim] Kiểm tra kết nối SMTP Mailjet thành công"
    text_content = "Xin chào Admin,\n\nKết nối máy chủ Mailjet SMTP trên hệ thống MeoPhim của bạn đã hoạt động chính xác 100%!"
    html_content = f"""
    <div style="font-family: sans-serif; background: #0b0d14; color: #fff; padding: 25px; border-radius: 16px; border: 1px solid #f59e0b;">
        <h2 style="color: #fbbf24; margin: 0 0 10px 0;">🎉 Kết Nối SMTP Mailjet Hoạt Động Thành Công!</h2>
        <p style="color: #cbd5e1; line-height: 1.6;">Email thử nghiệm này được gửi trực tiếp từ hệ thống MeoPhim Enterprise Streaming Server.</p>
        <div style="background: rgba(245, 158, 11, 0.1); border-left: 4px solid #f59e0b; padding: 12px; margin-top: 15px; border-radius: 4px;">
            <p style="color: #fbbf24; margin: 0; font-size: 13px;">Người gửi: {smtp_from} | Máy chủ: {smtp_host}:{smtp_port}</p>
        </div>
    </div>
    """

    success, err_msg = send_otp_via_smtp(target_email, subject, text_content, html_content, 'TEST_OTP')
    if success:
        return Response({'detail': f'Gửi email thử nghiệm thành công tới {target_email}! Vui lòng kiểm tra hộp thư.'})
    logger.warning("testSmtpConnection failed for %s: %s", target_email, err_msg)
    return Response(
        {'detail': 'Không thể kết nối hoặc gửi email qua SMTP. Vui lòng kiểm tra cấu hình SMTP trên máy chủ.'},
        status=status.HTTP_400_BAD_REQUEST,
    )
