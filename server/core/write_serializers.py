"""
Strict Zero-Trust DRF Write & Validation Serializers for MeoPhim.
Eliminates raw `request.data.get` / `setattr` Mass Assignment across Admin, Hero, Ads, and Telemetry APIs.
"""

from __future__ import annotations

import html
import ipaddress
import json
import math
import re
import uuid
from urllib.parse import urlparse

from django.conf import settings
from rest_framework import serializers

from core.models import (
    Advertisement,
    BrokenReport,
    Category,
    Collection,
    Episode,
    HeroBannerItem,
    Movie,
    PromoBanner,
    ServerNode,
    UserProfile,
    resolve_movie_classification,
)

SAFE_LOCAL_MEDIA_PREFIXES = ('/media/', '/media/uploads/', '/static/', '/images/', '/px/', '/branding/')
FORBIDDEN_URL_SCHEMES = ('javascript:', 'vbscript:', 'data:', 'file:', 'ftp:')

ALLOWED_AD_MEDIA_TYPES = (
    'image', 'animated_image', 'video', 'lottie',
    'custom_html', 'iframe', 'vast_xml',
    'native_card', 'script', 'vast',
)
ALLOWED_AD_POSITIONS = {choice[0] for choice in Advertisement.POSITION_CHOICES}
ALLOWED_AD_SIZE_PRESETS = frozenset({
    'auto',
    'leaderboard_728x90',
    'billboard_970x250',
    'mobile_320x50',
    'mobile_320x100',
    'rectangle_300x250',
    'custom',
})

ALLOWED_SERVER_NODE_TYPES = frozenset({
    'direct_hls',
    'direct_mp4',
    'embed_iframe',
    'external_api',
    'hls_cdn',
    'gdrive_proxy',
    'embed_provider',
    'storage_direct',
})

ALLOWED_SERVER_ADAPTER_TYPES = frozenset(choice[0] for choice in ServerNode.ADAPTER_TYPE_CHOICES)
ALLOWED_IMAGE_ORIENTATION_MODES = frozenset(choice[0] for choice in ServerNode.IMAGE_ORIENTATION_CHOICES)
ALLOWED_HLS_AD_FILTER_PROFILES = frozenset(choice[0] for choice in ServerNode.HLS_AD_FILTER_PROFILE_CHOICES)


def validate_server_node_type(value: str | None, *, default: str = 'direct_hls') -> str:
    """Validate ServerNode.server_type against allowed choices and strict <= 32 char DB limit (B-C6)."""
    raw = str(value or default).strip().lower()
    if not raw:
        raw = default
    if len(raw) > 32 or raw not in ALLOWED_SERVER_NODE_TYPES:
        raise serializers.ValidationError(
            f"server_type không hợp lệ (tối đa 32 ký tự). Chỉ chấp nhận: {', '.join(sorted(ALLOWED_SERVER_NODE_TYPES))}."
        )
    return raw


def validate_server_adapter_type(value: str | None, *, default: str = 'auto') -> str:
    """Validate ServerNode.adapter_type against registered/allowed adapter choices."""
    raw = str(value or default).strip().lower()
    if not raw:
        raw = default
    allowed = set(ALLOWED_SERVER_ADAPTER_TYPES)
    try:
        from core.providers import ProviderAdapterRegistry
        for item in ProviderAdapterRegistry.list_adapters():
            at = str(item.get('adapter_type') or '').strip().lower()
            if at:
                allowed.add(at)
    except Exception:
        pass
    if len(raw) > 32 or raw not in allowed:
        raise serializers.ValidationError(
            f"adapter_type không hợp lệ. Chỉ chấp nhận: {', '.join(sorted(allowed))}."
        )
    return raw


def validate_image_orientation_mode(value: str | None, *, default: str = 'auto') -> str:
    raw = str(value or default).strip().lower()
    if not raw:
        raw = default
    if raw not in ALLOWED_IMAGE_ORIENTATION_MODES:
        raise serializers.ValidationError(
            f"image_orientation_mode không hợp lệ. Chỉ chấp nhận: {', '.join(sorted(ALLOWED_IMAGE_ORIENTATION_MODES))}."
        )
    return raw


def validate_hls_ad_filter_profile(value: str | None, *, default: str = 'auto') -> str:
    raw = str(value or default).strip().lower()
    if not raw:
        raw = default
    if raw not in ALLOWED_HLS_AD_FILTER_PROFILES:
        raise serializers.ValidationError(
            f"hls_ad_filter_profile không hợp lệ. Chỉ chấp nhận: {', '.join(sorted(ALLOWED_HLS_AD_FILTER_PROFILES))}."
        )
    return raw


def validate_server_allowed_hosts(value) -> list[str]:
    """Normalize and validate ServerNode.allowed_hosts (list or CSV) rejecting private/loopback/IP literals."""
    if value is None or value == '':
        return []
    if isinstance(value, str):
        raw_items = value.replace('\n', ',').split(',')
    elif isinstance(value, (list, tuple, set)):
        raw_items = list(value)
    else:
        raise serializers.ValidationError('allowed_hosts phải là danh sách tên miền hoặc chuỗi phân tách bởi dấu phẩy.')

    cleaned: list[str] = []
    for item in raw_items:
        s = str(item or '').strip().lower()
        if not s:
            continue
        if '://' in s:
            s = (urlparse(s).hostname or '').strip().lower()
        s = s.lstrip('.').rstrip('./')
        if (
            not s
            or not _STRICT_HOSTNAME_RE.fullmatch(s)
            or s == 'localhost'
            or s.endswith(('.local', '.internal', '.localhost'))
        ):
            raise serializers.ValidationError(f"Tên miền không hợp lệ trong allowed_hosts: '{item}'.")
        try:
            ipaddress.ip_address(s)
            raise serializers.ValidationError(f"Không chấp nhận địa chỉ IP trực tiếp trong allowed_hosts: '{item}'.")
        except ValueError as exc:
            if 'Không chấp nhận địa chỉ IP' in str(exc):
                raise
        if s not in cleaned:
            cleaned.append(s)
    return cleaned


def validate_ssrf_public_url(url_candidate: str | None, *, field_label: str = 'url') -> str:
    """Validate an optional HTTP(S) URL against SSRF rules (supporting template placeholders)."""
    raw_u = str(url_candidate or '').strip()
    if not raw_u:
        return ''
    parsed = urlparse(raw_u)
    scheme = (parsed.scheme or '').lower()
    if scheme not in ('http', 'https'):
        raise serializers.ValidationError(f"{field_label} phải sử dụng giao thức http:// hoặc https://")
    hostname = (parsed.hostname or '').strip().lower()
    if not hostname:
        raise serializers.ValidationError(f"{field_label} thiếu tên miền (hostname).")
    probe_url = (
        raw_u.replace('{slug}', 'probe-slug')
        .replace('{external_slug}', 'probe-slug')
        .replace('{ep}', '1')
        .replace('{episode}', '1')
        .replace('{season}', '1')
        .replace('{page}', '1')
    )
    from core.services.security import is_safe_public_url
    if not is_safe_public_url(probe_url):
        raise serializers.ValidationError(
            f"{field_label} trỏ tới địa chỉ nội bộ hoặc không an toàn (SSRF Protection)."
        )
    return raw_u


def validate_provider_config(value) -> dict:
    """Validate ServerNode.provider_config JSON object and SSRF-check any embedded absolute URLs."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise serializers.ValidationError('provider_config phải là một JSON object hợp lệ.')
    cleaned = dict(value)
    for url_key in (
        'image_base_url',
        'endpoint',
        'recent_endpoint',
        'list_endpoint',
        'detail_endpoint',
        'api_endpoint_template',
    ):
        raw_val = cleaned.get(url_key)
        if isinstance(raw_val, str):
            raw_s = raw_val.strip()
            if '://' in raw_s or raw_s.startswith('//'):
                validate_ssrf_public_url(raw_s, field_label=f'provider_config.{url_key}')
    if 'allowed_hosts' in cleaned and cleaned['allowed_hosts'] is not None:
        cleaned['allowed_hosts'] = validate_server_allowed_hosts(cleaned['allowed_hosts'])
    return cleaned


ALLOWED_TELEMETRY_DEVICES = frozenset({'desktop', 'mobile', 'tablet', 'smart_tv', 'other', ''})
ALLOWED_TELEMETRY_BROWSERS = frozenset({'Chrome', 'Safari', 'Firefox', 'Edge', 'Opera', 'Other', ''})
ALLOWED_TELEMETRY_MILESTONES = frozenset({0, 25, 50, 75, 90, 100})

# Role-tiered SystemSetting allowlist (prevents Mass Assignment & Admin -> SuperAdmin privilege escalation)
ADMIN_WRITABLE_SETTING_KEYS = frozenset({
    'site_name',
    'site_title',
    'site_description',
    'site_keywords',
    'site_tagline',
    'site_logo_url',
    'site_favicon_url',
    'contact_email',
    'support_telegram',
    'support_facebook',
    'support_zalo',
    'announcement_bar_text',
    'announcement_bar_enabled',
    'header_announcement_enabled',
    'header_announcement_text',
    'header_announcement_link',
    'header_announcement_badge',
    'watch_custom_banner',
    'watch_notice_text',
    'crawler_enabled',
    'crawler_pages',
    'crawler_sources',
    'crawler_interval_minutes',
    'seo_default_title',
    'seo_default_description',
    'seo_robots_txt',
    'hero_auto_swap_enabled',
    'hero_swap_interval_sec',
    'default_player_theme',
})

SUPERADMIN_ONLY_SETTING_KEYS = frozenset({
    'cdn_base_url',
    'cdn_proxy_images',
    'cdn_proxy_hls',
    'cdn_hls_segment_mode',
    'cdn_allowed_image_domains',
    'emergency_mode',
    'ads_master_enabled',
    'ads_hide_for_vip',
    'popunder_enabled',
    'popunder_url',
    'popunder_cooldown_minutes',
    'popunder_frequency_per_day',
    'popunder_delay_sec',
    'popunder_button_configs',
    'vast_preroll_url',
    'stream_hotlink_protection',
    'stream_allowed_domains',
    'stream_signed_url_enabled',
    'stream_signed_url_ttl',
    'stream_token_ttl_seconds',
    'stream_obfuscation',
    'stream_aes128_default',
    'stream_proxy_enabled',
    'security_cors_origins',
    'security_ip_blacklist',
    'security_rate_limit_rpm',
    'security_token_secret',
    'maintenance_mode',
    'maintenance_message',
    'custom_css',
    'smtp_host',
    'smtp_port',
    'smtp_user',
    'smtp_password',
    'smtp_from_email',
    'smtp_use_tls',
    'tmdb_api_key',
    'payment_bank_name',
    'payment_bank_account',
    'payment_bank_owner',
    'payment_crypto_address',
    'payment_crypto_network',
    'payment_qr_url',
    'vip_price_monthly',
    'vip_price_quarterly',
    'vip_price_yearly',
    'turnstile_enabled',
    'turnstile_site_key',
    'turnstile_secret_key',
    'chat_encryption_enabled',
    'chat_auto_shred_hours',
    'registration_enabled',
    'comments_enabled',
    'comments_auto_moderate',
    'comments_banned_keywords',
})

ALL_ALLOWED_SETTING_KEYS = ADMIN_WRITABLE_SETTING_KEYS | SUPERADMIN_ONLY_SETTING_KEYS

_ISO_COUNTRY_RE = re.compile(r'^[A-Z]{2}$')


_BUNNY_STREAM_PLAY_RE = re.compile(
    r'^https?://(?P<host>(?:player|iframe)\.mediadelivery\.net|video\.bunnycdn\.com)/play/(?P<lib_id>[a-zA-Z0-9_-]+)/(?P<vid_id>[a-zA-Z0-9_-]+)(?:/)?(?:\?(?P<query>.*))?$',
    re.IGNORECASE,
)


def _extract_or_normalize_banner_video_url(raw_val: str | None) -> str:
    """
    Extract src from <iframe ...> embed snippets and normalize Bunny Stream /play/<lib>/<vid>
    URLs into /embed/<lib>/<vid> before running strict URL validation.
    """
    if raw_val is None:
        return ""
    val = str(raw_val).strip()
    if not val:
        return ""

    lower_raw = val.lower()
    if '<iframe' in lower_raw:
        if any(bad in lower_raw for bad in ('javascript:', 'data:', 'vbscript:', 'srcdoc=')):
            raise serializers.ValidationError("Mã nhúng <iframe> chứa thuộc tính hoặc giao thức không an toàn.")
        src_match = re.search(r'(?:^|\s)src\s*=\s*["\']([^"\']+)["\']', val, re.IGNORECASE)
        if not src_match:
            raise serializers.ValidationError("Không tìm thấy thuộc tính src hợp lệ trong mã nhúng <iframe>.")
        val = html.unescape(src_match.group(1)).strip()
        if val.startswith('//'):
            val = f"https:{val}"

    m_bunny = _BUNNY_STREAM_PLAY_RE.match(val)
    if m_bunny:
        host = m_bunny.group('host')
        lib_id = m_bunny.group('lib_id')
        vid_id = m_bunny.group('vid_id')
        query = (m_bunny.group('query') or '').strip()
        if not query:
            query = 'autoplay=true&loop=true&preload=true&responsive=true'
        val = f"https://{host}/embed/{lib_id}/{vid_id}?{query}"

    return val


def validate_safe_http_or_local_url(value: str | None, *, allow_relative: bool = False, allow_http_dev: bool = False) -> str:
    raw = str(value or '').strip()
    if not raw:
        return ''
    lower = raw.lower()
    if any(lower.startswith(bad) for bad in FORBIDDEN_URL_SCHEMES):
        raise serializers.ValidationError('Đường dẫn chứa giao thức không an toàn.')
    if any(ch in raw for ch in ('\r', '\n', '\x00', '<', '>', '"', "'")):
        raise serializers.ValidationError('Đường dẫn chứa ký tự không hợp lệ.')
    if allow_relative and (raw.startswith(('/',)) or raw.startswith(SAFE_LOCAL_MEDIA_PREFIXES)):
        if raw.startswith('//') or '..' in raw or '\\' in raw:
            raise serializers.ValidationError('Đường dẫn nội bộ không hợp lệ.')
        return raw
    parsed = urlparse(raw)
    allowed_schemes = ('https', 'http') if allow_http_dev else ('https',)
    if parsed.scheme.lower() not in allowed_schemes or not parsed.netloc:
        if parsed.scheme.lower() == 'http' and (parsed.hostname or '').lower() in ('localhost', '127.0.0.1'):
            return raw
        raise serializers.ValidationError('Chỉ chấp nhận đường dẫn bắt đầu bằng https:// hoặc đường dẫn nội bộ.')
    return raw


def _validate_safe_ad_url(value: str | None, *, allow_relative: bool = True) -> str:
    return validate_safe_http_or_local_url(value, allow_relative=allow_relative)


class AdvertisementPublicSerializer(serializers.ModelSerializer):
    """Public representation of Advertisement including html_content and script_url for script/HTML placements."""

    ctr = serializers.SerializerMethodField()

    class Meta:
        model = Advertisement
        fields = [
            '_id',
            'title',
            'placement',
            'position',
            'media_type',
            'animation_preset',
            'custom_css_class',
            'allow_close',
            'open_in_new_tab',
            'sort_order',
            'target_device',
            'frequency_capping_minutes',
            'slot_config',
            'media_url',
            'mobile_media_url',
            'tv_media_url',
            'target_url',
            'html_content',
            'script_url',
            'vast_url',
            'skip_delay_seconds',
            'midroll_at_seconds',
            'hide_for_vip',
            'device_target',
            'size_preset',
            'object_fit',
            'width_px',
            'height_px',
            'max_width_px',
            'alignment',
            'corner_position',
            'offset_bottom_px',
            'cta_text',
            'badge_label',
            'priority',
            'start_at',
            'end_at',
            'frequency_cap_per_session',
            'cooldown_minutes',
            'exclude_paths',
            'is_active',
            'impressions',
            'clicks',
            'ctr',
            'createdAt',
        ]
        read_only_fields = fields

    def get_ctr(self, obj):
        impr = int(getattr(obj, 'impressions', 0) or 0)
        clicks = int(getattr(obj, 'clicks', 0) or 0)
        if impr <= 0:
            return 0.0
        return round((clicks / float(impr)) * 100.0, 2)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request') if isinstance(self.context, dict) else None
        path = getattr(request, 'path', '') if request else ''
        is_admin_ctx = bool(self.context.get('is_admin')) if isinstance(self.context, dict) else False
        if not is_admin_ctx and '/admin-suite/' not in path and '/admin/' not in path:
            data.pop('html_content', None)
            data.pop('script_url', None)
            data.pop('vast_url', None)
            media_type = str(data.get('media_type') or 'image').strip().lower()
            if media_type in ('image', 'animated_image', 'native_card', 'video'):
                from core.services.cdn_rewriter import rewrite_image_to_cdn
                for url_field in ('media_url', 'mobile_media_url', 'tv_media_url'):
                    raw_u = str(data.get(url_field) or '').strip()
                    if raw_u:
                        data[url_field] = rewrite_image_to_cdn(raw_u)
        return data


class AdvertisementAdminWriteSerializer(serializers.ModelSerializer):
    """Write serializer for Admin Advertisement CRUD supporting image, video, native_card, html, and script."""

    title = serializers.CharField(max_length=200, trim_whitespace=True)
    placement = serializers.ChoiceField(choices=Advertisement.PLACEMENT_CHOICES, required=False, default='banner')
    position = serializers.ChoiceField(choices=Advertisement.POSITION_CHOICES, required=False, default='header_banner')
    media_type = serializers.ChoiceField(
        choices=[(k, k) for k in ALLOWED_AD_MEDIA_TYPES],
        default='image',
    )
    animation_preset = serializers.ChoiceField(choices=Advertisement.ANIMATION_PRESET_CHOICES, required=False, default='none')
    custom_css_class = serializers.CharField(max_length=128, required=False, allow_blank=True, default='')
    allow_close = serializers.BooleanField(required=False, default=True)
    open_in_new_tab = serializers.BooleanField(required=False, default=True)
    sort_order = serializers.IntegerField(required=False, default=0)
    target_device = serializers.ChoiceField(choices=Advertisement.DEVICE_TARGET_CHOICES, required=False, default='all')
    frequency_capping_minutes = serializers.IntegerField(min_value=0, max_value=10080, required=False, default=0)
    slot_config = serializers.JSONField(required=False, default=dict)
    media_url = serializers.CharField(max_length=20000, required=False, allow_blank=True, allow_null=True, default='', trim_whitespace=False)
    mobile_media_url = serializers.CharField(max_length=1000, required=False, allow_blank=True, allow_null=True, default='')
    tv_media_url = serializers.CharField(max_length=1000, required=False, allow_blank=True, allow_null=True, default='')
    target_url = serializers.CharField(max_length=1000, required=False, allow_blank=True, allow_null=True, default='')
    html_content = serializers.CharField(max_length=20000, required=False, allow_blank=True, allow_null=True, default='', trim_whitespace=False)
    script_url = serializers.CharField(max_length=1000, required=False, allow_blank=True, allow_null=True, default='')
    vast_url = serializers.CharField(max_length=1000, required=False, allow_blank=True, allow_null=True, default='')
    skip_delay_seconds = serializers.IntegerField(min_value=0, max_value=60, required=False, default=5)
    midroll_at_seconds = serializers.IntegerField(min_value=0, max_value=21600, required=False, default=600)
    hide_for_vip = serializers.BooleanField(required=False, default=True)
    device_target = serializers.ChoiceField(choices=Advertisement.DEVICE_TARGET_CHOICES, required=False, default='all')
    size_preset = serializers.ChoiceField(
        choices=[(k, k) for k in sorted(ALLOWED_AD_SIZE_PRESETS)],
        required=False,
        default='auto',
    )
    object_fit = serializers.ChoiceField(
        choices=Advertisement.OBJECT_FIT_CHOICES,
        required=False,
        default='contain',
    )
    width_px = serializers.IntegerField(min_value=1, max_value=4096, required=False, allow_null=True)
    height_px = serializers.IntegerField(min_value=1, max_value=4096, required=False, allow_null=True)
    max_width_px = serializers.IntegerField(min_value=1, max_value=4096, required=False, allow_null=True)
    alignment = serializers.ChoiceField(choices=Advertisement.ALIGNMENT_CHOICES, required=False, default='center')
    corner_position = serializers.ChoiceField(choices=Advertisement.CORNER_POSITION_CHOICES, required=False, default='bottom_right')
    offset_bottom_px = serializers.IntegerField(min_value=0, max_value=300, required=False, default=16)
    cta_text = serializers.CharField(max_length=80, required=False, allow_blank=True, default='')
    badge_label = serializers.CharField(max_length=40, required=False, allow_blank=True, default='Tài trợ')
    priority = serializers.IntegerField(min_value=1, max_value=100, required=False, default=50)
    start_at = serializers.DateTimeField(required=False, allow_null=True)
    end_at = serializers.DateTimeField(required=False, allow_null=True)
    frequency_cap_per_session = serializers.IntegerField(min_value=0, max_value=100, required=False, default=0)
    cooldown_minutes = serializers.IntegerField(min_value=0, max_value=10080, required=False, default=0)
    exclude_paths = serializers.CharField(max_length=500, required=False, allow_blank=True, default='/login,/register,/profile,/mralex')
    is_active = serializers.BooleanField(required=False, default=True)

    class Meta:
        model = Advertisement
        fields = [
            'title',
            'placement',
            'position',
            'media_type',
            'animation_preset',
            'custom_css_class',
            'allow_close',
            'open_in_new_tab',
            'sort_order',
            'target_device',
            'frequency_capping_minutes',
            'slot_config',
            'media_url',
            'mobile_media_url',
            'tv_media_url',
            'target_url',
            'html_content',
            'script_url',
            'vast_url',
            'skip_delay_seconds',
            'midroll_at_seconds',
            'hide_for_vip',
            'device_target',
            'size_preset',
            'object_fit',
            'width_px',
            'height_px',
            'max_width_px',
            'alignment',
            'corner_position',
            'offset_bottom_px',
            'cta_text',
            'badge_label',
            'priority',
            'start_at',
            'end_at',
            'frequency_cap_per_session',
            'cooldown_minutes',
            'exclude_paths',
            'is_active',
        ]

    def validate_media_url(self, value):
        raw = str(value or '').strip()
        if not raw:
            return ''
        # If admin passed raw HTML/script tag in media_url for html/custom_html/script ad type, defer handling to validate()
        raw_input = getattr(self, 'initial_data', None) or {}
        eff_type = str(raw_input.get('media_type') or getattr(self.instance, 'media_type', 'image') or 'image').strip().lower()
        if eff_type in ('html', 'custom_html', 'script') and '<' in raw and '>' in raw:
            return raw
        return _validate_safe_ad_url(raw, allow_relative=True)

    def validate_mobile_media_url(self, value):
        return _validate_safe_ad_url(value, allow_relative=True)

    def validate_tv_media_url(self, value):
        return _validate_safe_ad_url(value, allow_relative=True)

    def validate_target_url(self, value):
        return _validate_safe_ad_url(value, allow_relative=True)

    def validate_vast_url(self, value):
        return _validate_safe_ad_url(value, allow_relative=True)

    def validate_script_url(self, value):
        raw = str(value or '').strip()
        if not raw:
            return ''
        if '<' in raw and '>' in raw:
            src_match = re.search(r'\bsrc\s*=\s*["\']([^"\']+)["\']', raw, re.IGNORECASE)
            if src_match:
                raw = html.unescape(src_match.group(1)).strip()
            else:
                return ''
        return _validate_safe_ad_url(raw, allow_relative=True)

    def validate_html_content(self, value):
        if value is None:
            return ''
        return str(value).strip()

    def validate_title(self, value):
        cleaned = re.sub(r'<[^>]+>', '', str(value or '')).strip()
        if not cleaned:
            raise serializers.ValidationError('Tiêu đề quảng cáo không được để trống.')
        return cleaned

    def validate_cta_text(self, value):
        return re.sub(r'<[^>]+>', '', str(value or '')).strip()

    def validate_badge_label(self, value):
        return re.sub(r'<[^>]+>', '', str(value or '')).strip()

    def validate(self, attrs):
        start_at = attrs.get('start_at', getattr(self.instance, 'start_at', None))
        end_at = attrs.get('end_at', getattr(self.instance, 'end_at', None))
        if start_at and end_at and end_at <= start_at:
            raise serializers.ValidationError({'end_at': 'Thời điểm kết thúc phải lớn hơn thời điểm bắt đầu.'})

        raw_input = getattr(self, 'initial_data', None) or {}
        if isinstance(raw_input, dict):
            # Sync placement <-> position & target_device <-> device_target respecting explicit input
            has_placement = 'placement' in raw_input and raw_input.get('placement') not in (None, '')
            has_position = 'position' in raw_input and raw_input.get('position') not in (None, '')
            if has_position and not has_placement and 'position' in attrs:
                attrs['placement'] = attrs['position']
            elif has_placement and not has_position and 'placement' in attrs:
                attrs['position'] = attrs['placement']

            has_td = 'target_device' in raw_input and raw_input.get('target_device') not in (None, '')
            has_dt = 'device_target' in raw_input and raw_input.get('device_target') not in (None, '')
            if has_td and not has_dt and 'target_device' in attrs:
                attrs['device_target'] = attrs['target_device']
            elif has_dt and not has_td and 'device_target' in attrs:
                attrs['target_device'] = attrs['device_target']

        eff_placement = str(
            attrs.get('placement')
            or attrs.get('position')
            or getattr(self.instance, 'placement', '')
            or getattr(self.instance, 'position', '')
            or ''
        ).strip().lower()

        # Midroll timing check: allow >= 0 when disabled/non-midroll, require >= 5 when midroll is active
        midroll_sec = attrs.get('midroll_at_seconds', getattr(self.instance, 'midroll_at_seconds', 600))
        is_active_val = attrs.get('is_active', getattr(self.instance, 'is_active', True))
        if eff_placement == 'player_midroll' and is_active_val and midroll_sec is not None and int(midroll_sec) < 5:
            raise serializers.ValidationError({'midroll_at_seconds': 'Thời điểm phát mid-roll phải từ 5 giây trở lên khi đang bật.'})

        media_type = str(attrs.get('media_type', getattr(self.instance, 'media_type', 'image')) or 'image').strip().lower()
        media_url = str(attrs.get('media_url', getattr(self.instance, 'media_url', '') or '') or '').strip()
        target_url = str(attrs.get('target_url', getattr(self.instance, 'target_url', '') or '') or '').strip()
        html_content = str(attrs.get('html_content', getattr(self.instance, 'html_content', '') or '') or '').strip()
        script_url = str(attrs.get('script_url', getattr(self.instance, 'script_url', '') or '') or '').strip()
        vast_url = str(attrs.get('vast_url', getattr(self.instance, 'vast_url', '') or '') or '').strip()
        slot_config = attrs.get('slot_config', getattr(self.instance, 'slot_config', None))

        # If raw_input passed <script...> in script_url and html_content was empty, preserve the full tag in html_content
        raw_script_input = str(raw_input.get('script_url') or '').strip() if isinstance(raw_input, dict) else ''
        if '<' in raw_script_input and '>' in raw_script_input and not html_content:
            html_content = raw_script_input

        # If media_url contains raw HTML/script tags for html/custom_html/script type, move it to html_content
        if media_type in ('html', 'custom_html', 'script') and '<' in media_url and '>' in media_url:
            if not html_content:
                html_content = media_url
            if media_type == 'script' and not script_url:
                src_match = re.search(r'\bsrc\s*=\s*["\']([^"\']+)["\']', media_url, re.IGNORECASE)
                if src_match:
                    extracted_src = html.unescape(src_match.group(1)).strip()
                    script_url = _validate_safe_ad_url(extracted_src, allow_relative=True)
            media_url = ''

        if media_type in ('html', 'custom_html'):
            if not html_content and not media_url:
                raise serializers.ValidationError({'html_content': 'Vui lòng nhập mã HTML nhúng (html_content) hoặc đường dẫn media_url.'})
            attrs['html_content'] = html_content
            attrs['media_url'] = media_url
        elif media_type == 'script':
            if not script_url and media_url:
                script_url = _validate_safe_ad_url(media_url, allow_relative=True)
            elif script_url and not media_url:
                media_url = script_url
            if not script_url and not html_content and not media_url:
                raise serializers.ValidationError({'script_url': 'Vui lòng nhập đường dẫn Script (script_url) hoặc thẻ <script> (html_content).'})
            attrs['script_url'] = script_url
            attrs['html_content'] = html_content
            attrs['media_url'] = media_url
        elif media_type == 'iframe':
            if not target_url and not html_content and not media_url:
                raise serializers.ValidationError({'target_url': 'Vui lòng nhập đường dẫn iframe (target_url) hoặc mã nhúng (html_content).'})
            attrs['target_url'] = target_url
            attrs['html_content'] = html_content
            attrs['media_url'] = media_url
        elif media_type == 'lottie':
            has_lottie_cfg = isinstance(slot_config, dict) and bool(slot_config.get('lottie_url') or slot_config.get('animation_data'))
            if not media_url and not html_content and not has_lottie_cfg:
                raise serializers.ValidationError({'media_url': 'Vui lòng cung cấp đường dẫn Lottie JSON (media_url) hoặc dữ liệu animation.'})
            if media_url:
                attrs['media_url'] = _validate_safe_ad_url(media_url, allow_relative=True)
        elif media_type in ('vast_xml', 'vast'):
            if not vast_url and media_url:
                vast_url = _validate_safe_ad_url(media_url, allow_relative=True)
            if not vast_url and not html_content and not media_url:
                raise serializers.ValidationError({'vast_url': 'Vui lòng nhập đường dẫn VAST XML (vast_url) hoặc nội dung VAST.'})
            attrs['vast_url'] = vast_url
            attrs['media_url'] = media_url
        elif media_type == 'native_card':
            if media_url:
                attrs['media_url'] = _validate_safe_ad_url(media_url, allow_relative=True)
        elif eff_placement == 'popunder':
            if not target_url and not script_url and not media_url:
                raise serializers.ValidationError({'target_url': 'Vui lòng nhập đường dẫn đích (target_url) hoặc script_url cho quảng cáo Popunder.'})
            if media_url:
                attrs['media_url'] = _validate_safe_ad_url(media_url, allow_relative=True)
        else:
            # media_type in ('image', 'animated_image', 'video')
            mobile_media_url = str(attrs.get('mobile_media_url', getattr(self.instance, 'mobile_media_url', '') or '') or '').strip()
            tv_media_url = str(attrs.get('tv_media_url', getattr(self.instance, 'tv_media_url', '') or '') or '').strip()
            if not media_url and not mobile_media_url and not tv_media_url:
                raise serializers.ValidationError({'media_url': 'Vui lòng tải lên tệp hoặc nhập đường dẫn Media hợp lệ.'})
            if media_url:
                attrs['media_url'] = _validate_safe_ad_url(media_url, allow_relative=True)

        return attrs


class PromoBannerAdminWriteSerializer(serializers.ModelSerializer):
    title = serializers.CharField(max_length=255, trim_whitespace=True)
    primary_cta_url = serializers.CharField(max_length=500, required=False, default='/profile?tab=vip')
    secondary_cta_url = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')
    image_url = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')
    linked_movie_id = serializers.UUIDField(required=False, allow_null=True)

    class Meta:
        model = PromoBanner
        fields = [
            'badge_text',
            'title',
            'description',
            'perks',
            'primary_cta_text',
            'primary_cta_url',
            'secondary_cta_text',
            'secondary_cta_url',
            'image_url',
            'linked_movie_id',
            'is_active',
            'starts_at',
            'ends_at',
        ]

    def validate_primary_cta_url(self, value):
        return validate_safe_http_or_local_url(value, allow_relative=True) or '/profile?tab=vip'

    def validate_secondary_cta_url(self, value):
        return validate_safe_http_or_local_url(value, allow_relative=True)

    def validate_image_url(self, value):
        return validate_safe_http_or_local_url(value, allow_relative=True)


class AdminMovieWriteSerializer(serializers.ModelSerializer):
    """Validated write serializer for Admin Movie Create/Update (prevents raw setattr)."""

    name = serializers.CharField(max_length=255, trim_whitespace=True)
    origin_name = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')
    slug = serializers.SlugField(max_length=255, required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True, default='')
    poster_url = serializers.CharField(max_length=1000, required=False, allow_blank=True, allow_null=True, default='')
    thumb_url = serializers.CharField(max_length=1000, required=False, allow_blank=True, allow_null=True, default='')
    backdrop_url = serializers.CharField(max_length=1000, required=False, allow_blank=True, allow_null=True, default='')
    trailer_url = serializers.CharField(max_length=1000, required=False, allow_blank=True, allow_null=True, default='')
    url = serializers.CharField(max_length=1000, required=False, allow_blank=True, allow_null=True, default='')
    hls_url = serializers.CharField(max_length=1000, required=False, allow_blank=True, allow_null=True, default='')
    type = serializers.ChoiceField(
        choices=[('single', 'single'), ('series', 'series'), ('hoathinh', 'hoathinh'), ('tvshows', 'tvshows'), ('movie', 'movie')],
        required=False,
        default='single',
    )
    release_year = serializers.IntegerField(min_value=1900, max_value=2100, required=False, allow_null=True)
    total_episodes = serializers.IntegerField(min_value=0, max_value=10000, required=False, default=0)
    episode_total_num = serializers.IntegerField(min_value=0, max_value=10000, required=False, default=0)
    rating = serializers.FloatField(min_value=0.0, max_value=10.0, required=False, default=0.0)

    class Meta:
        model = Movie
        fields = [
            'name',
            'origin_name',
            'slug',
            'description',
            'poster_url',
            'thumb_url',
            'backdrop_url',
            'trailer_url',
            'url',
            'hls_url',
            'type',
            'isMovie',
            'is_published',
            'is_featured',
            'genres',
            'quality',
            'quality_status',
            'episode_current',
            'total_episodes',
            'episode_total_num',
            'release_year',
            'rating',
            'status',
            'lock_metadata',
        ]

    def _check_url(self, value, allow_relative=True):
        return validate_safe_http_or_local_url(value, allow_relative=allow_relative)

    def validate_poster_url(self, value):
        return self._check_url(value, allow_relative=True)

    def validate_thumb_url(self, value):
        return self._check_url(value, allow_relative=True)

    def validate_backdrop_url(self, value):
        return self._check_url(value, allow_relative=True)

    def validate_trailer_url(self, value):
        return self._check_url(value, allow_relative=False)

    def validate_url(self, value):
        return self._check_url(value, allow_relative=True)

    def validate_hls_url(self, value):
        return self._check_url(value, allow_relative=True)

    def validate_description(self, value):
        return re.sub(r'<[^>]+>', '', str(value or '')).strip()

    def validate(self, attrs):
        raw_type = attrs.get('type', getattr(self.instance, 'type', 'single'))
        ep_cur = attrs.get('episode_current', getattr(self.instance, 'episode_current', ''))
        ep_tot = max(
            int(attrs.get('episode_total_num', getattr(self.instance, 'episode_total_num', 0)) or 0),
            int(attrs.get('total_episodes', getattr(self.instance, 'total_episodes', 0)) or 0),
        )
        genres = attrs.get('genres', getattr(self.instance, 'genres', ''))
        norm_type, is_single = resolve_movie_classification(raw_type, ep_cur, ep_tot, 0, genres)
        attrs['type'] = norm_type
        if 'isMovie' not in attrs or not is_single:
            attrs['isMovie'] = is_single
        return attrs


class AdminEpisodeSourceSerializer(serializers.Serializer):
    """Strict validator for adding/updating episode streaming sources."""

    season = serializers.IntegerField(min_value=1, max_value=100, required=False, default=1)
    number = serializers.IntegerField(min_value=1, max_value=10000, required=False, default=1)
    name = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')
    server_name = serializers.CharField(max_length=120, required=False, default='Vietsub #1')
    server_node_id = serializers.UUIDField(required=False, allow_null=True)
    server_node = serializers.UUIDField(required=False, allow_null=True)
    audio_type = serializers.CharField(max_length=32, required=False, allow_blank=True, default='')
    server_kind = serializers.CharField(
        max_length=32,
        required=False,
        allow_blank=True,
        default='vip',
    )
    stream_type = serializers.ChoiceField(
        choices=[('hls', 'hls'), ('embed', 'embed'), ('mp4', 'mp4'), ('direct', 'direct')],
        required=False,
        default='hls',
    )
    url = serializers.CharField(max_length=1500, required=False, allow_blank=True, default='')
    hls_url = serializers.CharField(max_length=1500, required=False, allow_blank=True, default='')
    raw_m3u8_url = serializers.CharField(max_length=1500, required=False, allow_blank=True, default='')
    embed_url = serializers.CharField(max_length=1500, required=False, allow_blank=True, default='')
    priority = serializers.IntegerField(min_value=1, max_value=100, required=False, default=1)
    is_active = serializers.BooleanField(required=False, default=True)

    def validate_server_kind(self, value):
        cleaned = re.sub(r'[^a-zA-Z0-9._-]', '', str(value or 'vip').strip().lower())
        return (cleaned or 'vip')[:32]

    def validate_url(self, value):
        return validate_safe_http_or_local_url(value, allow_relative=True)

    def validate_hls_url(self, value):
        return validate_safe_http_or_local_url(value, allow_relative=True)

    def validate_raw_m3u8_url(self, value):
        return validate_safe_http_or_local_url(value, allow_relative=True)

    def validate_embed_url(self, value):
        return validate_safe_http_or_local_url(value, allow_relative=False)


class ServerNodeWriteSerializer(serializers.ModelSerializer):
    """Strict write serializer for creating/updating ServerNode including pluggable provider adapter fields."""

    name = serializers.CharField(max_length=100, required=False, default='Máy chủ mới')
    code = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')
    server_type = serializers.CharField(max_length=32, required=False, default='direct_hls')
    adapter_type = serializers.CharField(max_length=32, required=False, default='auto')
    display_badge = serializers.CharField(max_length=32, required=False, allow_blank=True, default='HLS')
    source_mode = serializers.CharField(max_length=32, required=False, allow_blank=True, default='direct')
    base_url = serializers.CharField(max_length=500, required=False, allow_blank=True, allow_null=True, default='')
    image_base_url = serializers.CharField(max_length=500, required=False, allow_blank=True, allow_null=True, default='')
    image_orientation_mode = serializers.CharField(max_length=32, required=False, default='auto')
    hls_ad_filter_profile = serializers.CharField(max_length=32, required=False, default='auto')
    allowed_hosts = serializers.JSONField(required=False, default=list)
    is_primary_metadata = serializers.BooleanField(required=False, default=False)
    provider_config = serializers.JSONField(required=False, default=dict)
    config_json = serializers.JSONField(required=False, default=dict)
    priority = serializers.IntegerField(min_value=1, max_value=100, required=False, default=1)
    is_active = serializers.BooleanField(required=False, default=True)
    status = serializers.ChoiceField(
        choices=[('online', 'online'), ('degraded', 'degraded'), ('offline', 'offline'), ('unknown', 'unknown')],
        required=False,
        default='online',
    )

    class Meta:
        model = ServerNode
        fields = [
            'name',
            'code',
            'server_type',
            'adapter_type',
            'display_badge',
            'source_mode',
            'base_url',
            'image_base_url',
            'image_orientation_mode',
            'hls_ad_filter_profile',
            'allowed_hosts',
            'is_primary_metadata',
            'provider_config',
            'config_json',
            'priority',
            'is_active',
            'status',
        ]

    def validate_server_type(self, value):
        return validate_server_node_type(value)

    def validate_adapter_type(self, value):
        return validate_server_adapter_type(value)

    def validate_image_orientation_mode(self, value):
        return validate_image_orientation_mode(value)

    def validate_hls_ad_filter_profile(self, value):
        return validate_hls_ad_filter_profile(value)

    def validate_allowed_hosts(self, value):
        return validate_server_allowed_hosts(value)

    def validate_base_url(self, value):
        return validate_ssrf_public_url(value, field_label='base_url')

    def validate_image_base_url(self, value):
        return validate_ssrf_public_url(value, field_label='image_base_url')

    def validate_provider_config(self, value):
        return validate_provider_config(value)

    def validate_config_json(self, value):
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise serializers.ValidationError('config_json phải là một JSON object hợp lệ.')
        if value.get('endpoint'):
            validate_ssrf_public_url(value.get('endpoint'), field_label='config_json.endpoint')
        return value


_CDN_ORIGIN_RE = re.compile(r'^https?://[a-z0-9.-]+(?::\d+)?$', re.IGNORECASE)
_STRICT_HOSTNAME_RE = re.compile(
    r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$',
    re.IGNORECASE,
)

_SETTING_RELATIVE_OR_HTTP_URL_KEYS = frozenset({
    'header_announcement_link',
    'site_logo',
    'site_favicon',
    'site_logo_url',
    'site_favicon_url',
    'payment_qr_url',
})
_SETTING_ABSOLUTE_HTTP_URL_KEYS = frozenset({
    'site_url',
    'popunder_url',
    'vast_preroll_url',
})


def validate_cdn_base_url_setting(value: str | None) -> str:
    raw = str(value or '').strip().rstrip('/')
    if not raw:
        return ''
    if not _CDN_ORIGIN_RE.fullmatch(raw):
        raise serializers.ValidationError(
            'cdn_base_url phải là origin hợp lệ dạng https://cdn.example.com (không chứa path, khoảng trắng hoặc ký tự đặc biệt).'
        )
    try:
        parsed = urlparse(raw)
        hostname = (parsed.hostname or '').strip().lower()
        port = parsed.port
    except ValueError as exc:
        raise serializers.ValidationError('cdn_base_url chứa port hoặc tên miền không hợp lệ.') from exc

    if not hostname or hostname.startswith('.') or hostname.endswith('.') or '..' in hostname:
        raise serializers.ValidationError('cdn_base_url chứa tên miền không hợp lệ.')
    if port is not None and not (1 <= port <= 65535):
        raise serializers.ValidationError('cdn_base_url chứa port không hợp lệ.')

    is_debug_localhost = bool(getattr(settings, 'DEBUG', False)) and hostname in ('localhost', '127.0.0.1')
    if not is_debug_localhost:
        from core.services.security import is_safe_public_url
        if not is_safe_public_url(raw):
            raise serializers.ValidationError('cdn_base_url phải trỏ tới tên miền công cộng hợp lệ (SSRF Protection).')
    return raw


def validate_cdn_allowed_image_domains_setting(value: str | None) -> str:
    raw = str(value or '').strip()
    if not raw:
        return ''
    normalized: list[str] = []
    for chunk in raw.replace('\n', ',').split(','):
        host = chunk.strip().lower()
        if not host:
            continue
        if (
            not _STRICT_HOSTNAME_RE.fullmatch(host)
            or host == 'localhost'
            or host.endswith(('.local', '.internal', '.localhost'))
        ):
            raise serializers.ValidationError(
                f"Tên miền không hợp lệ trong cdn_allowed_image_domains: '{host}'."
            )
        try:
            ipaddress.ip_address(host)
            raise serializers.ValidationError(
                f"Không chấp nhận địa chỉ IP trực tiếp trong cdn_allowed_image_domains: '{host}'."
            )
        except ValueError as exc:
            if 'Không chấp nhận địa chỉ IP' in str(exc):
                raise
        if host not in normalized:
            normalized.append(host)
    return ','.join(normalized)


class AdminSystemSettingsWriteSerializer(serializers.Serializer):
    """Role-aware allowlisted SystemSetting validator blocking Mass Assignment."""

    def __init__(self, *args, user_role: str = 'admin', **kwargs):
        self.user_role = str(user_role or 'user').lower()
        super().__init__(*args, **kwargs)

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError('Payload cấu hình phải là JSON object.')
        allowed = ALL_ALLOWED_SETTING_KEYS if self.user_role == 'superadmin' else ADMIN_WRITABLE_SETTING_KEYS
        cleaned = {}
        forbidden_keys = []
        unknown_keys = []
        allow_http_dev = bool(getattr(settings, 'DEBUG', False))

        for raw_k, raw_v in data.items():
            k = str(raw_k or '').strip()
            if not k:
                continue
            if k not in ALL_ALLOWED_SETTING_KEYS:
                unknown_keys.append(k)
                continue
            if k not in allowed:
                forbidden_keys.append(k)
                continue
            if isinstance(raw_v, dict):
                val_str = json.dumps(raw_v, ensure_ascii=False)
            elif isinstance(raw_v, list):
                val_str = json.dumps(raw_v, ensure_ascii=False)
            else:
                val_str = '' if raw_v is None else str(raw_v)
            if len(val_str) > 20000:
                raise serializers.ValidationError({k: 'Giá trị cấu hình quá dài (tối đa 20,000 ký tự).'})

            try:
                if k == 'cdn_base_url':
                    val_str = validate_cdn_base_url_setting(val_str)
                elif k == 'cdn_allowed_image_domains':
                    val_str = validate_cdn_allowed_image_domains_setting(val_str)
                elif k == 'cdn_hls_segment_mode':
                    mode_norm = val_str.strip().lower()
                    if not mode_norm:
                        val_str = 'direct'
                    elif mode_norm in ('direct', 'proxy'):
                        val_str = mode_norm
                    else:
                        raise serializers.ValidationError("cdn_hls_segment_mode chỉ chấp nhận 'direct' hoặc 'proxy'.")
                elif k == 'emergency_mode':
                    if isinstance(raw_v, bool):
                        val_str = 'true' if raw_v else 'false'
                    else:
                        norm_bool = val_str.strip().lower()
                        if norm_bool in ('true', '1', 'yes', 'on'):
                            val_str = 'true'
                        elif norm_bool in ('false', '0', 'no', 'off', ''):
                            val_str = 'false'
                        else:
                            raise serializers.ValidationError('emergency_mode phải là giá trị boolean (true/false).')
                elif k == 'popunder_button_configs':
                    if isinstance(raw_v, dict):
                        val_str = json.dumps(raw_v, ensure_ascii=False)
                    elif isinstance(raw_v, list) or (raw_v is not None and not isinstance(raw_v, str)):
                        raise serializers.ValidationError('popunder_button_configs phải là một JSON object (dict) hợp lệ.')
                    else:
                        stripped_cfg = val_str.strip()
                        if not stripped_cfg:
                            val_str = '{}'
                        else:
                            try:
                                parsed_cfg = json.loads(stripped_cfg)
                            except (ValueError, TypeError) as exc:
                                raise serializers.ValidationError('popunder_button_configs chứa JSON không hợp lệ.') from exc
                            if not isinstance(parsed_cfg, dict):
                                raise serializers.ValidationError('popunder_button_configs phải là một JSON object (dict) hợp lệ.')
                            val_str = json.dumps(parsed_cfg, ensure_ascii=False)
                elif k == 'popunder_frequency_per_day' and val_str.strip():
                    try:
                        freq_val = int(val_str.strip())
                    except (ValueError, TypeError) as exc:
                        raise serializers.ValidationError('popunder_frequency_per_day phải là số nguyên >= 1.') from exc
                    if freq_val < 1:
                        raise serializers.ValidationError('popunder_frequency_per_day phải lớn hơn hoặc bằng 1.')
                    val_str = str(freq_val)
                elif k == 'popunder_delay_sec' and val_str.strip():
                    try:
                        delay_val = int(val_str.strip())
                    except (ValueError, TypeError) as exc:
                        raise serializers.ValidationError('popunder_delay_sec phải là số nguyên >= 0.') from exc
                    if delay_val < 0:
                        raise serializers.ValidationError('popunder_delay_sec phải lớn hơn hoặc bằng 0.')
                    val_str = str(delay_val)
                elif k in _SETTING_RELATIVE_OR_HTTP_URL_KEYS and val_str.strip():
                    val_str = validate_safe_http_or_local_url(
                        val_str,
                        allow_relative=True,
                        allow_http_dev=allow_http_dev,
                    )
                elif k in _SETTING_ABSOLUTE_HTTP_URL_KEYS and val_str.strip():
                    val_str = validate_safe_http_or_local_url(
                        val_str,
                        allow_relative=False,
                        allow_http_dev=allow_http_dev,
                    )
            except serializers.ValidationError as exc:
                detail = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
                raise serializers.ValidationError({k: detail})

            cleaned[k] = val_str

        if forbidden_keys:
            raise serializers.ValidationError(
                {'detail': f"Yêu cầu quyền Super Admin để thay đổi các khóa nhạy cảm: {', '.join(sorted(forbidden_keys))}"}
            )
        if unknown_keys:
            raise serializers.ValidationError(
                {'detail': f"Khóa cấu hình không nằm trong danh sách cho phép: {', '.join(sorted(unknown_keys))}"}
            )
        return cleaned


class AdminUserRoleTierSerializer(serializers.Serializer):
    """Strict validator for Admin updating user role / VIP tier / ban status."""

    role = serializers.ChoiceField(choices=UserProfile.ROLE_CHOICES, required=False)
    tier = serializers.ChoiceField(choices=UserProfile.TIER_CHOICES, required=False)
    is_banned = serializers.BooleanField(required=False)
    is_active = serializers.BooleanField(required=False)
    vip_days = serializers.IntegerField(min_value=0, max_value=3650, required=False)
    vip_expires_at = serializers.DateTimeField(required=False, allow_null=True)


class AdminReportResolveSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=BrokenReport.STATUS_CHOICES, required=False, default='resolved')
    admin_note = serializers.CharField(max_length=1000, required=False, allow_blank=True, default='')


class HeroMediaUpdateSerializer(serializers.Serializer):
    """Strict validator for HeroBannerItem media updates."""

    title = serializers.CharField(max_length=255, required=False, allow_blank=True)
    description = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    badge = serializers.CharField(max_length=80, required=False, allow_blank=True)
    cta_url = serializers.CharField(max_length=500, required=False, allow_blank=True)
    image_url = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    hero_backdrop_url = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    hero_mobile_backdrop_url = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    mobile_backdrop_url = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    hero_tv_backdrop_url = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    tv_backdrop_url = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    hero_logo_url = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    title_logo_x = serializers.FloatField(min_value=-100.0, max_value=100.0, required=False)
    title_logo_y = serializers.FloatField(min_value=-100.0, max_value=100.0, required=False)
    title_logo_scale = serializers.FloatField(min_value=0.2, max_value=3.0, required=False)
    video_url = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    preview_video_url = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    hero_video_source_url = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    focal_point_x = serializers.FloatField(min_value=0.0, max_value=100.0, required=False)
    focal_point_y = serializers.FloatField(min_value=0.0, max_value=100.0, required=False)
    focal_x = serializers.FloatField(min_value=0.0, max_value=100.0, required=False)
    focal_y = serializers.FloatField(min_value=0.0, max_value=100.0, required=False)
    hero_video_clip_start = serializers.FloatField(min_value=0.0, max_value=600.0, required=False)
    hero_video_clip_length = serializers.FloatField(min_value=10.0, max_value=60.0, required=False)
    is_active = serializers.BooleanField(required=False)

    def _safe_media(self, value):
        return validate_safe_http_or_local_url(value, allow_relative=True)

    def _safe_video(self, value):
        normalized = _extract_or_normalize_banner_video_url(value)
        return validate_safe_http_or_local_url(normalized, allow_relative=True)

    validate_image_url = _safe_media
    validate_hero_backdrop_url = _safe_media
    validate_hero_mobile_backdrop_url = _safe_media
    validate_mobile_backdrop_url = _safe_media
    validate_hero_tv_backdrop_url = _safe_media
    validate_tv_backdrop_url = _safe_media
    validate_hero_logo_url = _safe_media
    validate_video_url = _safe_video
    validate_preview_video_url = _safe_video
    validate_hero_video_source_url = _safe_video
    validate_cta_url = _safe_media

    def _validate_finite_range(self, value, field_name: str, min_val: float, max_val: float) -> float:
        val = float(value)
        if not math.isfinite(val) or val < min_val or val > max_val:
            raise serializers.ValidationError(f"{field_name} phải nằm trong khoảng từ {min_val} đến {max_val}.")
        return val

    def validate_title_logo_x(self, value):
        return self._validate_finite_range(value, 'title_logo_x', -100.0, 100.0)

    def validate_title_logo_y(self, value):
        return self._validate_finite_range(value, 'title_logo_y', -100.0, 100.0)

    def validate_title_logo_scale(self, value):
        return self._validate_finite_range(value, 'title_logo_scale', 0.2, 3.0)


class TelemetryEventSerializer(serializers.Serializer):
    """Strict allowlist validator for all public telemetry endpoints (blocks DB/Redis Cardinality DoS)."""

    movie_id = serializers.CharField(max_length=128, required=False, allow_blank=True, default='')
    slug = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')
    episode_id = serializers.CharField(max_length=128, required=False, allow_blank=True, default='')
    episode_number = serializers.IntegerField(min_value=1, max_value=5000, required=False, default=1)
    session_id = serializers.CharField(max_length=128, required=False, allow_blank=True, default='')
    device_type = serializers.CharField(max_length=24, required=False, allow_blank=True, default='')
    browser_name = serializers.CharField(max_length=32, required=False, allow_blank=True, default='')
    bitrate_kbps = serializers.IntegerField(min_value=0, max_value=50000, required=False, default=2500)
    playing = serializers.BooleanField(required=False, default=True)
    duration_seconds = serializers.IntegerField(min_value=0, max_value=14400, required=False, default=0)
    playback_seconds = serializers.IntegerField(min_value=0, max_value=14400, required=False, default=0)
    milestone = serializers.IntegerField(required=False, allow_null=True)

    def validate_device_type(self, value):
        val = str(value or '').strip().lower()
        return val if val in ALLOWED_TELEMETRY_DEVICES else ''

    def validate_browser_name(self, value):
        raw = str(value or '').strip()
        for allowed in ALLOWED_TELEMETRY_BROWSERS:
            if allowed and raw.lower() == allowed.lower():
                return allowed
        return ''

    def validate_session_id(self, value):
        cleaned = re.sub(r'[^a-zA-Z0-9._-]', '', str(value or '').strip())
        return cleaned[:64]

    def validate_movie_id(self, value):
        raw = str(value or '').strip()
        if not raw:
            return ''
        # Allow either valid UUID or safe slug
        try:
            return str(uuid.UUID(raw))
        except (ValueError, TypeError, AttributeError):
            if re.fullmatch(r'[a-zA-Z0-9._-]{1,128}', raw):
                return raw
            raise serializers.ValidationError('movie_id không hợp lệ.')
