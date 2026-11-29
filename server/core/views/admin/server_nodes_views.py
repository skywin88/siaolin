import logging
import time
from urllib.parse import urlparse

import requests
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers as drf_serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core.cache_keys import ACTIVE_SERVER_NODES_KEY, bump_server_nodes_version
from core.models import Episode, EpisodeServer, ServerNode
from core.permissions import (
    ADMIN_AND_ABOVE_ROLES,
    EDITOR_AND_ABOVE_ROLES,
    IsAdminOrSuperAdmin,
    IsEditorOrAbove,
    IsModeratorOrAbove,
)
from core.serializers import ServerNodeSerializer, get_active_server_nodes_config
from core.services.security import is_safe_public_url, ssrf_safe_fetch
from core.tasks import check_servers_health_task
from core.write_serializers import (
    validate_hls_ad_filter_profile,
    validate_image_orientation_mode,
    validate_provider_config,
    validate_server_adapter_type,
    validate_server_allowed_hosts,
    validate_server_node_type,
)

from ._shared import (
    _facade_attr,
    _get_authenticated_admin,
    _invalidate_movie_cache,
    _invalidate_site_settings_cache,
    _log_admin_action,
    _parse_uuid_safe,
)

logger = logging.getLogger('core.views.admin_suite_views')


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def checkServersHealth(request):
    """Đẩy tác vụ kiểm tra sức khỏe ServerNode (HEAD ping chống SSRF) sang Celery Worker (202 Accepted)."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        task_fn = _facade_attr('check_servers_health_task', check_servers_health_task)
        task_res = task_fn.delay()
    except Exception as exc:
        logger.warning("checkServersHealth failed dispatching Celery task: %s", exc)
        return Response(
            {'detail': 'Hàng đợi xử lý nền tạm thời không khả dụng. Vui lòng thử lại sau.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    _log_admin_action(
        request, user, 'check_servers_health', 'ServerNode', 'all',
        'Kích hoạt kiểm tra sức khỏe ServerNode qua Celery',
    )
    return Response({
        'status': 'accepted',
        'task_id': str(getattr(task_res, 'id', '') or ''),
        'detail': 'Đã đưa tác vụ kiểm tra sức khỏe các máy chủ vào hàng đợi xử lý nền.',
    }, status=status.HTTP_202_ACCEPTED)


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getServersList(request):
    """Lấy danh sách máy chủ CDN & Streaming bao gồm đầy đủ cấu hình Provider Adapter."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)
    if not ServerNode.objects.exists():
        get_active_server_nodes_config()
    qs = ServerNode.objects.order_by('priority', 'createdAt', 'name')
    return Response(ServerNodeSerializer(qs, many=True).data)


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def saveServer(request):
    """Tạo hoặc cập nhật cấu hình ServerNode (kèm đầy đủ trường Pluggable Provider Adapter) với SSRF protection & atomic primary metadata."""
    user = _get_authenticated_admin(request, allowed_roles=ADMIN_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data if isinstance(request.data, dict) else {}
    s_id = data.get('_id') or data.get('id')
    is_new = True
    if s_id:
        uid = _parse_uuid_safe(s_id)
        if uid is None:
            return Response({'detail': 'Mã máy chủ không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            s = ServerNode.objects.get(_id=uid)
            is_new = False
        except ServerNode.DoesNotExist:
            return Response({'detail': 'Không tìm thấy máy chủ.'}, status=status.HTTP_404_NOT_FOUND)
    else:
        s = ServerNode()

    safe_url_fn = _facade_attr('is_safe_public_url', is_safe_public_url)

    def _validate_ssrf(url_candidate: str, field_lbl: str = 'base_url') -> str:
        raw_u = str(url_candidate or '').strip()
        if not raw_u:
            return ''
        parsed = urlparse(raw_u)
        scheme = (parsed.scheme or '').lower()
        if scheme not in ('http', 'https'):
            raise drf_serializers.ValidationError(f"{field_lbl} phải sử dụng giao thức http:// hoặc https://")
        hostname = (parsed.hostname or '').strip().lower()
        if not hostname:
            raise drf_serializers.ValidationError(f"{field_lbl} thiếu tên miền (hostname).")
        probe_url = (
            raw_u.replace('{slug}', 'probe-slug')
            .replace('{external_slug}', 'probe-slug')
            .replace('{ep}', '1')
            .replace('{episode}', '1')
            .replace('{season}', '1')
            .replace('{page}', '1')
        )
        if not safe_url_fn(probe_url):
            raise drf_serializers.ValidationError(f"{field_lbl} trỏ tới địa chỉ nội bộ hoặc không an toàn (SSRF Protection).")
        return raw_u

    def _err_detail(exc: drf_serializers.ValidationError) -> str:
        return str(exc.detail[0] if isinstance(exc.detail, list) else exc.detail)

    raw_base_url = str(data.get('base_url', s.base_url or '') or '').strip()
    if raw_base_url:
        try:
            raw_base_url = _validate_ssrf(raw_base_url, 'base_url')
        except drf_serializers.ValidationError as exc:
            return Response({'detail': _err_detail(exc)}, status=status.HTTP_400_BAD_REQUEST)

    raw_image_base_url = str(
        data.get('image_base_url', getattr(s, 'image_base_url', '') or '') or ''
    ).strip()
    if raw_image_base_url:
        try:
            raw_image_base_url = _validate_ssrf(raw_image_base_url, 'image_base_url')
        except drf_serializers.ValidationError as exc:
            return Response({'detail': _err_detail(exc)}, status=status.HTTP_400_BAD_REQUEST)

    try:
        raw_adapter_type = validate_server_adapter_type(
            data.get('adapter_type', getattr(s, 'adapter_type', 'auto') or 'auto')
        )
        raw_type_input = data.get('server_type')
        if (raw_type_input is None or str(raw_type_input).strip() == '') and raw_adapter_type in (
            'kkphim_v3', 'ophim_v1', 'nguonc_v1', 'generic_json'
        ):
            raw_type = 'direct_hls'
        else:
            raw_type = validate_server_node_type(
                raw_type_input if raw_type_input is not None else (s.server_type or 'direct_hls')
            )
        raw_orientation = validate_image_orientation_mode(
            data.get('image_orientation_mode', getattr(s, 'image_orientation_mode', 'auto') or 'auto')
        )
        raw_hls_profile = validate_hls_ad_filter_profile(
            data.get('hls_ad_filter_profile', getattr(s, 'hls_ad_filter_profile', 'auto') or 'auto')
        )
    except drf_serializers.ValidationError as exc:
        return Response({'detail': _err_detail(exc)}, status=status.HTTP_400_BAD_REQUEST)

    allowed_hosts_val = None
    if 'allowed_hosts' in data:
        try:
            allowed_hosts_val = validate_server_allowed_hosts(data.get('allowed_hosts'))
        except drf_serializers.ValidationError as exc:
            return Response({'detail': _err_detail(exc)}, status=status.HTTP_400_BAD_REQUEST)

    provider_config_val = None
    if 'provider_config' in data:
        try:
            provider_config_val = validate_provider_config(data.get('provider_config'))
        except drf_serializers.ValidationError as exc:
            return Response({'detail': _err_detail(exc)}, status=status.HTTP_400_BAD_REQUEST)

    config_json = data.get('config_json')
    if config_json is not None and not isinstance(config_json, dict):
        return Response({'detail': 'config_json phải là một JSON object hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    if isinstance(config_json, dict) and config_json.get('endpoint'):
        try:
            _validate_ssrf(config_json['endpoint'], 'config_json.endpoint')
        except drf_serializers.ValidationError as exc:
            return Response({'detail': _err_detail(exc)}, status=status.HTTP_400_BAD_REQUEST)

    s.name = str(data.get('name', s.name or 'Máy chủ mới') or 'Máy chủ mới').strip()[:100]
    raw_code = str(data.get('code', s.code or '') or '').strip().lower()[:64]
    if raw_code:
        if is_new:
            base_code = raw_code
            candidate_code = base_code
            suffix_idx = 2
            while ServerNode.objects.filter(code=candidate_code).exists():
                suffix = f"-{suffix_idx}"
                candidate_code = f"{base_code[:64 - len(suffix)]}{suffix}"
                suffix_idx += 1
            raw_code = candidate_code
        else:
            if ServerNode.objects.filter(code=raw_code).exclude(pk=s.pk).exists():
                return Response(
                    {'detail': f"Mã máy chủ '{raw_code}' đã được sử dụng bởi máy chủ khác."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
    s.code = raw_code

    # Clone Server 1's active HLS ad-filter profile onto newly created or 'auto' ServerNodes
    force_no_ad_raw = data.get('force_no_ad_filter')
    force_no_ad_explicit_false = (
        force_no_ad_raw is False
        or (isinstance(force_no_ad_raw, str) and force_no_ad_raw.strip().lower() in ('false', '0', 'no'))
    )
    should_clone_server1_filter = (
        raw_hls_profile in ('', 'auto')
        or (is_new and 'hls_ad_filter_profile' not in data)
        or (raw_hls_profile == 'none' and force_no_ad_explicit_false)
    )
    if s.code == 'server-1' and raw_hls_profile in ('', 'auto', 'none') and not (
        force_no_ad_raw is True
        or (isinstance(force_no_ad_raw, str) and force_no_ad_raw.strip().lower() in ('true', '1', 'yes'))
    ):
        raw_hls_profile = 'kkphim_strict'
    elif should_clone_server1_filter:
        server1 = (
            ServerNode.objects.filter(code='server-1').first()
            or ServerNode.objects.filter(is_primary_metadata=True).order_by('priority', 'createdAt').first()
            or ServerNode.objects.order_by('priority', 'createdAt').first()
        )
        s1_prof = str(getattr(server1, 'hls_ad_filter_profile', '') or '').strip().lower()
        raw_hls_profile = s1_prof if s1_prof in ('kkphim', 'kkphim_strict', 'aggressive') else 'kkphim_strict'

    s.server_type = raw_type
    s.adapter_type = raw_adapter_type
    s.display_badge = str(data.get('display_badge', s.display_badge or 'HLS') or 'HLS').strip()[:32]
    s.source_mode = str(data.get('source_mode', s.source_mode or 'direct') or 'direct').strip()[:32]
    s.base_url = raw_base_url
    s.image_base_url = raw_image_base_url
    s.image_orientation_mode = raw_orientation
    s.hls_ad_filter_profile = raw_hls_profile
    if allowed_hosts_val is not None:
        s.allowed_hosts = allowed_hosts_val
    if provider_config_val is not None:
        s.provider_config = provider_config_val
    if config_json is not None:
        s.config_json = config_json
    if 'is_primary_metadata' in data:
        raw_primary = data.get('is_primary_metadata')
        if isinstance(raw_primary, str):
            s.is_primary_metadata = raw_primary.strip().lower() in ('true', '1', 'yes', 'on')
        else:
            s.is_primary_metadata = bool(raw_primary)

    try:
        s.priority = max(1, min(100, int(data.get('priority', s.priority or 1))))
    except (ValueError, TypeError):
        s.priority = 1
    s.is_active = bool(data['is_active']) if 'is_active' in data else (s.is_active if s_id else True)
    raw_status = str(data.get('status', s.status or 'online') or 'online').strip().lower()
    s.status = raw_status if raw_status in ('online', 'degraded', 'offline', 'unknown') else 'online'

    with transaction.atomic():
        if s.is_primary_metadata:
            ServerNode.objects.exclude(_id=s._id).filter(is_primary_metadata=True).update(is_primary_metadata=False)
        s.save()

    bump_server_nodes_version()
    cache.delete(ACTIVE_SERVER_NODES_KEY)
    _invalidate_site_settings_cache()
    _invalidate_movie_cache()

    action_label = 'create_server_node' if is_new else 'update_server_node'
    _log_admin_action(
        request, user, action_label, 'ServerNode', str(s._id),
        f"Đã lưu máy chủ {s.name} ({s.server_type}, adapter={s.adapter_type})",
    )
    serialized = ServerNodeSerializer(s).data
    return Response({'detail': 'Lưu cấu hình máy chủ thành công!', **serialized})


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def testServerConnection(request, pk=None):
    """
    F-H7 + Phase 2B: Kiểm tra kết nối thực tế cho ServerNode (hỗ trợ cả node đã lưu — bao gồm node đang tắt is_active=False —
    lẫn payload nháp gửi trực tiếp từ Form Admin).
    - Nếu `adapter_type` có hỗ trợ cào (hoặc tự nhận diện qua `ProviderAdapterRegistry.infer_adapter_for_node`),
      gọi `adapter.test_connection(...)` để trả về `sample_count`, `latency_ms`, `adapter_type` thực tế!
    - Ngược lại (`manual` / `external_api` template / `direct_hls`), dùng `ssrf_safe_fetch` kiểm tra reachability & `extracted_stream`.
    """
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data if isinstance(request.data, dict) else {}
    target_pk = pk or data.get('_id') or data.get('server_id') or data.get('node_id')
    node = None
    if target_pk:
        uid = _parse_uuid_safe(target_pk)
        if uid is None:
            return Response({'detail': 'Mã máy chủ không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
        node = ServerNode.objects.filter(_id=uid).first()
        if node is None:
            return Response({'detail': 'Không tìm thấy máy chủ.'}, status=status.HTTP_404_NOT_FOUND)

    raw_server_type = data.get('server_type') or (node.server_type if node else 'direct_hls')
    try:
        server_type = validate_server_node_type(raw_server_type)
    except drf_serializers.ValidationError as exc:
        detail_msg = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
        return Response({'detail': str(detail_msg)}, status=status.HTTP_400_BAD_REQUEST)

    raw_adapter_type = data.get('adapter_type') or (getattr(node, 'adapter_type', 'auto') if node else 'auto')
    try:
        adapter_type = validate_server_adapter_type(raw_adapter_type)
    except drf_serializers.ValidationError as exc:
        detail_msg = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
        return Response({'detail': str(detail_msg)}, status=status.HTTP_400_BAD_REQUEST)

    cfg = data.get('config_json')
    if cfg is None:
        cfg = (node.config_json if node and isinstance(node.config_json, dict) else {})
    elif not isinstance(cfg, dict):
        return Response({'detail': 'config_json phải là JSON object hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    prov_cfg = data.get('provider_config')
    if prov_cfg is None:
        prov_cfg = (node.provider_config if node and isinstance(getattr(node, 'provider_config', None), dict) else {})
    elif not isinstance(prov_cfg, dict):
        return Response({'detail': 'provider_config phải là JSON object hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    raw_allowed_hosts = data.get('allowed_hosts')
    if raw_allowed_hosts is None:
        allowed_hosts = list(getattr(node, 'allowed_hosts', None) or []) if node else []
    else:
        try:
            allowed_hosts = validate_server_allowed_hosts(raw_allowed_hosts)
        except drf_serializers.ValidationError as exc:
            detail_msg = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
            return Response({'detail': str(detail_msg)}, status=status.HTTP_400_BAD_REQUEST)

    raw_base_url = str(data.get('base_url') or (node.base_url if node else '') or '').strip()
    raw_image_base_url = str(
        data.get('image_base_url') or (getattr(node, 'image_base_url', '') if node else '') or ''
    ).strip()

    probe_node_dict = {
        'code': str(data.get('code') or (node.code if node else '') or '').strip(),
        'server_type': server_type,
        'adapter_type': adapter_type,
        'base_url': raw_base_url,
        'image_base_url': raw_image_base_url,
        'allowed_hosts': allowed_hosts,
        'provider_config': prov_cfg,
        'config_json': cfg,
    }

    safe_url_fn = _facade_attr('is_safe_public_url', is_safe_public_url)
    fetch_fn = _facade_attr('ssrf_safe_fetch', ssrf_safe_fetch)
    requests_mod = _facade_attr('requests', requests)

    from core.providers import ProviderAdapterRegistry
    try:
        adapter = (
            ProviderAdapterRegistry.get_adapter(adapter_type)
            if adapter_type and adapter_type != 'auto'
            else ProviderAdapterRegistry.infer_adapter_for_node(probe_node_dict)
        )
    except ValueError as exc:
        return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    if adapter.supports_crawl:
        eff_base = adapter.get_base_url(probe_node_dict)
        if not eff_base:
            return Response({'detail': 'Vui lòng cung cấp base_url để kiểm tra adapter.'}, status=status.HTTP_400_BAD_REQUEST)
        parsed_base = urlparse(eff_base)
        if (parsed_base.scheme or '').lower() not in ('http', 'https') or not parsed_base.hostname:
            return Response({'detail': 'base_url phải sử dụng giao thức http:// hoặc https:// và có tên miền hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
        if not safe_url_fn(eff_base):
            return Response(
                {'detail': 'URL đích bị chặn bởi chính sách chống SSRF (chỉ chấp nhận tên miền/IP công cộng).'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        probe_res = adapter.test_connection(probe_node_dict)
        msg = str(probe_res.get('message') or '')
        if 'ssrf' in msg.lower() or 'blocked' in msg.lower() and not probe_res.get('status_code'):
            return Response({'detail': msg}, status=status.HTTP_400_BAD_REQUEST)

        ok = bool(probe_res.get('ok'))
        status_code = probe_res.get('status_code')
        latency_ms = max(1, int(probe_res.get('latency_ms') or 1))
        sample_count = int(probe_res.get('sample_count') or 0)
        tested_url = adapter.build_recent_url(eff_base, 1, adapter.get_config(probe_node_dict)) or eff_base

        if node is not None:
            ServerNode.objects.filter(_id=node._id).update(
                latency_ms=latency_ms if ok else 0,
                status='online' if ok else ('degraded' if status_code and status_code < 500 else 'offline'),
                last_checked_at=timezone.now(),
            )

        return Response({
            'success': ok,
            'ok': ok,
            'reachable': ok or (bool(status_code) and int(status_code) < 500),
            'status_code': status_code,
            'latency_ms': latency_ms,
            'sample_count': sample_count,
            'adapter_type': probe_res.get('adapter_type') or adapter.adapter_type,
            'tested_url': tested_url,
            'server_type': server_type,
            'server_id': str(node._id) if node else None,
            'is_active': bool(node.is_active) if node else None,
            'extracted_stream': '',
            'detail': msg or (
                f"Kết nối thành công ({adapter.adapter_type}: {sample_count} phim mẫu, {latency_ms}ms)."
                if ok
                else f"Không thể kết nối adapter {adapter.adapter_type} ({latency_ms}ms)."
            ),
        })

    raw_template = str(
        data.get('api_endpoint_template')
        or cfg.get('endpoint')
        or cfg.get('api_endpoint_template')
        or raw_base_url
        or ''
    ).strip()
    if not raw_template:
        return Response({'detail': 'Vui lòng cung cấp base_url hoặc api_endpoint_template để kiểm tra.'}, status=status.HTTP_400_BAD_REQUEST)

    from core.services.server_resolver import _extract_stream_field, _safe_format_template

    test_slug = str(data.get('slug') or 'test-movie').strip()
    test_ep = str(data.get('ep') or data.get('episode') or '1').strip()
    test_season = str(data.get('season') or '1').strip()
    probe_url = _safe_format_template(
        raw_template,
        {'slug': test_slug, 'ep': test_ep, 'episode': test_ep, 'season': test_season, 'audio_type': 'Vietsub'},
    )

    parsed = urlparse(probe_url)
    if (parsed.scheme or '').lower() not in ('http', 'https') or not parsed.hostname:
        return Response({'detail': 'URL kiểm tra phải sử dụng giao thức http:// hoặc https:// và có tên miền hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    if not safe_url_fn(probe_url):
        return Response(
            {'detail': 'URL đích bị chặn bởi chính sách chống SSRF (chỉ chấp nhận tên miền/IP công cộng).'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    headers = dict(cfg.get('headers') or {}) if isinstance(cfg.get('headers'), dict) else {}
    headers.setdefault('User-Agent', 'MeoPhim-ServerProbe/2.0')

    started = time.monotonic()
    resp = None
    try:
        if server_type == 'external_api':
            resp = fetch_fn(probe_url, headers=headers, timeout=(2.0, 4.0))
        else:
            resp = fetch_fn(probe_url, headers=headers, timeout=(2.0, 4.0), request_fn=requests_mod.head)
            if resp.status_code == 405:
                resp.close()
                resp = fetch_fn(probe_url, headers=headers, timeout=(2.0, 4.0), stream=True)

        latency_ms = max(1, int((time.monotonic() - started) * 1000))
        status_code = int(resp.status_code)
        reachable = status_code < 500
        ok = status_code < 400

        extracted_stream = ''
        if server_type == 'external_api' and status_code == 200:
            try:
                body_json = resp.json()
                extracted_stream = str(
                    _extract_stream_field(body_json, cfg.get('m3u8_field', 'm3u8_url'))
                    or _extract_stream_field(body_json, cfg.get('embed_field', 'embed_url'))
                    or ''
                ).strip()
            except Exception:
                extracted_stream = ''

        if node is not None:
            ServerNode.objects.filter(_id=node._id).update(
                latency_ms=latency_ms,
                status='online' if ok else 'degraded',
                last_checked_at=timezone.now(),
            )

        return Response({
            'success': ok,
            'ok': ok,
            'reachable': reachable,
            'status_code': status_code,
            'latency_ms': latency_ms,
            'sample_count': 0,
            'adapter_type': adapter.adapter_type,
            'tested_url': probe_url,
            'server_type': server_type,
            'server_id': str(node._id) if node else None,
            'is_active': bool(node.is_active) if node else None,
            'extracted_stream': extracted_stream,
            'detail': (
                f"Kết nối thành công (HTTP {status_code}, {latency_ms}ms)."
                if ok
                else f"Máy chủ phản hồi HTTP {status_code} ({latency_ms}ms)."
            ),
        })
    except ValueError as ssrf_exc:
        return Response({'detail': str(ssrf_exc)}, status=status.HTTP_400_BAD_REQUEST)
    except Exception as exc:
        latency_ms = max(1, int((time.monotonic() - started) * 1000))
        if node is not None:
            ServerNode.objects.filter(_id=node._id).update(
                latency_ms=0,
                status='offline',
                last_checked_at=timezone.now(),
            )
        return Response({
            'success': False,
            'ok': False,
            'reachable': False,
            'status_code': None,
            'latency_ms': latency_ms,
            'sample_count': 0,
            'adapter_type': adapter.adapter_type,
            'tested_url': probe_url,
            'server_type': server_type,
            'server_id': str(node._id) if node else None,
            'detail': "Không thể kết nối tới máy chủ nguồn. Vui lòng kiểm tra lại URL hoặc trạng thái mạng.",
        })
    finally:
        if resp is not None and hasattr(resp, 'close'):
            try:
                resp.close()
            except Exception:
                pass


@api_view(['DELETE'])
@permission_classes([IsAdminOrSuperAdmin])
def deleteServer(request, pk):
    """
    Xóa server node với audit log và bump version.
    B-C1: Vô hiệu hóa toàn bộ Episode & EpisodeServer liên kết TRƯỚC khi xóa ServerNode
    để tránh on_delete=SET_NULL làm rò rỉ tập phim của server đã xóa vào Server 1!
    """
    user = _get_authenticated_admin(request, allowed_roles=ADMIN_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)
    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã máy chủ không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        with transaction.atomic():
            s = ServerNode.objects.get(_id=uid)
            node_name = s.name
            Episode.objects.filter(Q(server_node=s) | Q(server__server_node=s)).update(
                is_active=False, server_node=None, server=None
            )
            EpisodeServer.objects.filter(server_node=s).update(is_active=False, server_node=None)
            s.delete()
        bump_server_nodes_version()
        cache.delete(ACTIVE_SERVER_NODES_KEY)
        _invalidate_site_settings_cache()
        _invalidate_movie_cache()
        _log_admin_action(request, user, 'delete_server_node', 'ServerNode', str(uid), f"Đã xóa máy chủ {node_name}")
        return Response({'detail': 'Đã xóa máy chủ thành công!'})
    except ServerNode.DoesNotExist:
        return Response({'detail': 'Máy chủ không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)
