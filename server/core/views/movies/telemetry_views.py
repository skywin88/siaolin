import hashlib
import json
import math
import re
import uuid

from django.core.cache import cache
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from core.middleware import _is_trusted_proxy, get_client_ip
from core.models import Movie
from core.services.device_detector import parse_device_telemetry
from core.services.telemetry_service import TelemetryEngine
from core.services.watch_time_service import record_user_playback_heartbeat
from core.write_serializers import TelemetryEventSerializer

from ._helpers import _facade_attr


class TelemetryThrottle(ScopedRateThrottle):
    """
    ScopedRateThrottle bound to 'telemetry' (30/min).
    Uses composite identity (IP + User/Session/Device) to eliminate false-positive
    429 blocking across multi-user NAT/CGNAT environments (dorms, offices, mobile networks).
    """

    scope = 'telemetry'

    def get_ident(self, request):
        ip = _facade_attr('get_client_ip', get_client_ip)(request)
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


def _parse_telemetry_request_payload(request) -> dict:
    payload = request.data
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception:
            payload = {}
    if not payload and getattr(request, 'body', None):
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except Exception:
            payload = {}
    if hasattr(payload, 'dict'):
        return payload.dict()
    return dict(payload) if isinstance(payload, dict) else {}


def _verify_telemetry_movie_exists(movie_id: str = '', slug: str = '') -> str | None:
    """
    Verify movie_id or slug exists in DB via short-TTL cache `movie_exists:{id}` (TTL 600s)
    so fake UUIDs cannot pollute Redis HyperLogLogs or TrafficDimensionDaily.
    """
    ident = str(movie_id or slug or '').strip()
    if not ident:
        return None
    cache_obj = _facade_attr('cache', cache)
    cache_key = f"movie_exists:{ident}"
    cached = cache_obj.get(cache_key)
    if cached is not None:
        return cached or None

    resolved_id = ''
    try:
        uid = uuid.UUID(ident)
        row = Movie.objects.filter(_id=uid).values_list('_id', flat=True).first()
        if row:
            resolved_id = str(row)
    except (ValueError, TypeError, AttributeError):
        row = Movie.objects.filter(slug=ident).values_list('_id', flat=True).first()
        if row:
            resolved_id = str(row)

    cache_obj.set(cache_key, resolved_id, timeout=600)
    return resolved_id or None


def _get_trusted_cf_country(request) -> str:
    remote_addr = (request.META.get('REMOTE_ADDR') or '').strip()
    if _facade_attr('_is_trusted_proxy', _is_trusted_proxy)(remote_addr):
        raw_cc = str(request.META.get('HTTP_CF_IPCOUNTRY') or '').strip().upper()
        if re.fullmatch(r'[A-Z]{2}', raw_cc):
            return raw_cc
    return 'VN'


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([TelemetryThrottle])
def trackMovieViewTelemetry(request):
    """
    Real-View Telemetry (Chống F5, Anti-Bot & Chống IP Spoofing / Cardinality DoS):
    - Xác thực chặt chẽ qua TelemetryEventSerializer.
    - Xác minh movie_id tồn tại qua cache `movie_exists:{id}` (TTL 600s).
    - Sử dụng `get_client_ip(request)` bỏ qua header giả mạo từ IP không tin cậy.
    """
    payload = _parse_telemetry_request_payload(request)
    ser = TelemetryEventSerializer(data=payload)
    if not ser.is_valid():
        return Response(
            {'counted': False, 'reason': 'invalid_payload', 'errors': ser.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    v = ser.validated_data
    movie_id = v.get('movie_id') or ''
    slug = v.get('slug') or ''
    if not movie_id and not slug:
        return Response({'counted': False, 'reason': 'missing_movie_id'}, status=status.HTTP_400_BAD_REQUEST)

    verified_movie_id = _verify_telemetry_movie_exists(movie_id, slug)
    if not verified_movie_id:
        return Response({'counted': False, 'reason': 'movie_not_found'}, status=status.HTTP_404_NOT_FOUND)

    ua = str(request.META.get('HTTP_USER_AGENT', '') or '')[:512]
    client_ip = _facade_attr('get_client_ip', get_client_ip)(request)
    country = _get_trusted_cf_country(request)

    engine = _facade_attr('TelemetryEngine', TelemetryEngine)
    res = engine.record_view_with_buffer(
        movie_id=verified_movie_id,
        client_ip=client_ip,
        user_agent=ua,
        episode_number=v.get('episode_number', 1),
        device_type=v.get('device_type', ''),
        browser_name=v.get('browser_name', ''),
        country=country,
    )
    return Response(res)


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([TelemetryThrottle])
def trackPlaybackHeartbeat(request):
    """
    Heartbeat Telemetry (High-Scale 500k CCU) được bảo vệ qua TelemetryEventSerializer,
    ScopedRateThrottle('telemetry') và kiểm tra tồn tại movie_exists:{id}.
    """
    payload = _parse_telemetry_request_payload(request)
    ser = TelemetryEventSerializer(data=payload)
    if not ser.is_valid():
        return Response(
            {'ok': False, 'reason': 'invalid_payload', 'errors': ser.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    v = ser.validated_data
    movie_id = v.get('movie_id') or ''
    slug = v.get('slug') or ''
    verified_movie_id = ''
    if movie_id or slug:
        verified_movie_id = _verify_telemetry_movie_exists(movie_id, slug) or ''
        if not verified_movie_id:
            return Response({'ok': False, 'reason': 'movie_not_found'}, status=status.HTTP_404_NOT_FOUND)

    session_id = v.get('session_id') or str(uuid.uuid4())
    engine = _facade_attr('TelemetryEngine', TelemetryEngine)
    res = engine.record_heartbeat(
        session_id=session_id,
        movie_id=verified_movie_id,
        bitrate_kbps=v.get('bitrate_kbps', 2500),
        is_playing=bool(v.get('playing', True)),
        duration_seconds=v.get('duration_seconds', 0),
    )
    return Response(res)


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([TelemetryThrottle])
def trackPlaybackExit(request):
    """Exit Telemetry Beacon qua navigator.sendBeacon được bảo vệ chống fake movie_id & DoS."""
    payload = _parse_telemetry_request_payload(request)
    ser = TelemetryEventSerializer(data=payload)
    if not ser.is_valid():
        return Response(
            {'ok': False, 'reason': 'invalid_payload', 'errors': ser.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    v = ser.validated_data
    movie_id = v.get('movie_id') or ''
    slug = v.get('slug') or ''
    verified_movie_id = ''
    if movie_id or slug:
        verified_movie_id = _verify_telemetry_movie_exists(movie_id, slug) or ''
        if not verified_movie_id:
            return Response({'ok': False, 'reason': 'movie_not_found'}, status=status.HTTP_404_NOT_FOUND)

    session_id = v.get('session_id') or ''
    episode_number = v.get('episode_number', 1)
    duration_seconds = v.get('duration_seconds', 0)
    engine = _facade_attr('TelemetryEngine', TelemetryEngine)

    if session_id:
        engine.record_heartbeat(session_id=session_id, movie_id=verified_movie_id, is_playing=False)

    if verified_movie_id and duration_seconds > 0:
        engine.record_watch_duration(
            movie_id=verified_movie_id,
            duration_seconds=duration_seconds,
            episode_number=episode_number,
        )

    return Response({'ok': True})


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([TelemetryThrottle])
def trackPageviewTelemetry(request):
    """
    Pageview Telemetry Ingestion: dùng `get_client_ip(request)`, TelemetryEventSerializer
    và xác minh `movie_exists:{id}` (TTL 600s) chống làm bẩn HyperLogLog / TrafficDimensionDaily.
    """
    payload = _parse_telemetry_request_payload(request)
    ser = TelemetryEventSerializer(data=payload)
    if not ser.is_valid():
        return Response(
            {'ok': False, 'reason': 'invalid_payload', 'errors': ser.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    v = ser.validated_data
    movie_id = v.get('movie_id') or ''
    slug = v.get('slug') or ''
    verified_movie_id = ''
    if movie_id or slug:
        verified_movie_id = _verify_telemetry_movie_exists(movie_id, slug) or ''
        if not verified_movie_id:
            return Response({'ok': False, 'reason': 'movie_not_found'}, status=status.HTTP_404_NOT_FOUND)

    ua = str(request.META.get('HTTP_USER_AGENT', '') or '')[:512]
    client_ip = _facade_attr('get_client_ip', get_client_ip)(request)
    device_type = v.get('device_type', '')

    if client_ip or ua:
        fp = hashlib.sha256(f"{client_ip}_{ua}".encode('utf-8')).hexdigest()[:24]
        engine = _facade_attr('TelemetryEngine', TelemetryEngine)
        engine.record_unique_visitor(
            fingerprint=fp,
            movie_id=verified_movie_id,
            dimension_type='device' if device_type else '',
            dimension_value=device_type if device_type else '',
        )

    return Response({'ok': True})


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([TelemetryThrottle])
def trackVideoMilestone(request):
    """
    Milestone Telemetry: ghi nhận các mốc Video Milestones (0, 25, 50, 75, 90, 100%)
    sau khi kiểm tra hợp lệ qua TelemetryEventSerializer và movie_exists:{id}.
    """
    payload = _parse_telemetry_request_payload(request)
    ser = TelemetryEventSerializer(data=payload)
    if not ser.is_valid():
        return Response(
            {'recorded': False, 'reason': 'invalid_milestone', 'errors': ser.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    v = ser.validated_data
    movie_id = v.get('movie_id') or ''
    slug = v.get('slug') or ''
    milestone = v.get('milestone')
    session_id = v.get('session_id') or ''

    if (not movie_id and not slug) or milestone not in (0, 25, 50, 75, 90, 100):
        return Response({'recorded': False, 'reason': 'invalid_milestone'}, status=status.HTTP_400_BAD_REQUEST)

    verified_movie_id = _verify_telemetry_movie_exists(movie_id, slug)
    if not verified_movie_id:
        return Response({'recorded': False, 'reason': 'movie_not_found'}, status=status.HTTP_404_NOT_FOUND)

    engine = _facade_attr('TelemetryEngine', TelemetryEngine)
    res = engine.record_video_milestone(
        movie_id=verified_movie_id,
        milestone=milestone,
        session_id=session_id,
    )
    return Response(res)


def _clamp_int_field(raw_val, default: int, min_val: int, max_val: int) -> int:
    if raw_val is None or raw_val == '' or isinstance(raw_val, bool):
        return default
    try:
        num = float(raw_val)
        if not math.isfinite(num):
            return default
        return max(min_val, min(max_val, int(round(num))))
    except (ValueError, TypeError):
        return default


def _clamp_float_field(raw_val, default: float, min_val: float, max_val: float) -> float:
    if raw_val is None or raw_val == '' or isinstance(raw_val, bool):
        return default
    try:
        num = float(raw_val)
        if not math.isfinite(num):
            return default
        return max(min_val, min(max_val, num))
    except (ValueError, TypeError):
        return default


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([TelemetryThrottle])
def playback_heartbeat_view(request):
    """
    Authenticated Watch-Time & Presence Heartbeat (`POST /api/movies/telemetry/playback-heartbeat/`):
    - Requires `IsAuthenticated` and `TelemetryThrottle` (30/min).
    - Validates & clamps `delta_seconds` (default 30, range 1..120) and `movie_id`/`slug`.
    - Parses zero-dependency device telemetry (`Sec-CH-UA*` + `User-Agent`) & client IP.
    - Buffers watch seconds, dirty flags, presence (TTL 180s), and device summary in O(1) Redis pipeline.
    - Updates `UserDeviceSession` gated by 10-min fingerprint cache to prevent DB chatter.
    """
    payload = _parse_telemetry_request_payload(request)
    movie_id = str(payload.get('movie_id') or '').strip()
    slug = str(payload.get('slug') or '').strip()
    if not movie_id and not slug:
        return Response({'ok': False, 'reason': 'missing_movie_id'}, status=status.HTTP_400_BAD_REQUEST)

    raw_delta = payload.get('delta_seconds')
    if raw_delta is None or raw_delta == '':
        delta_seconds = 30
    elif isinstance(raw_delta, bool):
        return Response({'ok': False, 'reason': 'invalid_delta_seconds'}, status=status.HTTP_400_BAD_REQUEST)
    else:
        try:
            parsed_delta = float(raw_delta)
            if not math.isfinite(parsed_delta):
                return Response({'ok': False, 'reason': 'invalid_delta_seconds'}, status=status.HTTP_400_BAD_REQUEST)
            delta_seconds = max(1, min(120, int(round(parsed_delta))))
        except (ValueError, TypeError):
            return Response({'ok': False, 'reason': 'invalid_delta_seconds'}, status=status.HTTP_400_BAD_REQUEST)

    verified_movie_id = _verify_telemetry_movie_exists(movie_id, slug)
    if not verified_movie_id:
        return Response({'ok': False, 'reason': 'movie_not_found'}, status=status.HTTP_404_NOT_FOUND)

    season = _clamp_int_field(payload.get('season'), 1, 1, 500)
    episode_number = _clamp_int_field(payload.get('episode_number'), 1, 1, 50000)
    current_time = _clamp_float_field(payload.get('current_time'), 0.0, 0.0, 86400.0)
    duration = _clamp_float_field(payload.get('duration'), 0.0, 0.0, 86400.0)

    client_ip = _facade_attr('get_client_ip', get_client_ip)(request)
    country = _get_trusted_cf_country(request)
    device_info = parse_device_telemetry(request)

    res = record_user_playback_heartbeat(
        user_id=request.user.id,
        movie_id=verified_movie_id,
        delta_seconds=delta_seconds,
        ip_address=client_ip,
        country=country,
        device_info=device_info,
        season=season,
        episode_number=episode_number,
        current_time=current_time,
        duration=duration,
    )
    return Response(res)


# Backward/naming alias for consistent view exports
trackUserPlaybackHeartbeat = playback_heartbeat_view

