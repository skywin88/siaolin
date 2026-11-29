import json
import math

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from core.models import (
    LOGIN_MODE_CHOICES,
    THEME_PRESET_CHOICES,
    CommunitySectionConfig,
    HeroBannerItem,
    HeroBannerSettings,
    Movie,
    ServerNode,
    SiteAppearanceConfig,
    SiteFooterConfig,
    SpotlightConfig,
    TranscodeJob,
    normalize_vietnamese_nfc,
)
from core.services.cdn_rewriter import rewrite_hero_video_to_cdn

from .common import (
    _STRICT_CSS_COLOR_RE,
    _clean_banner_badge_text,
    _extract_or_normalize_banner_video_url,
    _is_admin_request,
    _normalize_poster_url,
    _validate_safe_banner_url,
)
from .movies import MovieMiniSerializer


class ServerNodeSerializer(serializers.ModelSerializer):
    """Serializer exposing all ServerNode & pluggable provider adapter configuration fields."""

    id = serializers.UUIDField(source='_id', read_only=True)
    effective_adapter_type = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = ServerNode
        fields = [
            '_id',
            'id',
            'name',
            'code',
            'server_type',
            'adapter_type',
            'effective_adapter_type',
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
            'current_bandwidth_mbps',
            'disk_usage_percent',
            'latency_ms',
            'last_checked_at',
            'createdAt',
        ]
        read_only_fields = ['_id', 'id', 'effective_adapter_type', 'createdAt']

    def get_effective_adapter_type(self, obj):
        try:
            from core.providers import ProviderAdapterRegistry
            return ProviderAdapterRegistry.infer_adapter_for_node(obj).adapter_type
        except Exception:
            return getattr(obj, 'adapter_type', 'manual') or 'manual'


class TranscodeJobSerializer(serializers.ModelSerializer):
    ladder = serializers.SerializerMethodField(read_only=True)
    movie_name = serializers.CharField(source='movie.name', read_only=True)

    class Meta:
        model = TranscodeJob
        fields = '__all__'

    def get_ladder(self, obj):
        try:
            return json.loads(obj.ladder_json or '[]')
        except Exception:
            return ['360p', '720p', '1080p']


# ==============================================================================
# SINGLE DESIGN SYSTEM & APPEARANCE STUDIO SERIALIZERS
# ==============================================================================


class SiteAppearanceConfigSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source='_id', read_only=True)
    login_backdrop_url = serializers.CharField(
        max_length=500,
        required=False,
        allow_blank=True,
        allow_null=True,
    )

    class Meta:
        model = SiteAppearanceConfig
        fields = [
            'id', '_id', 'theme_preset', 'bg_base', 'bg_surface', 'bg_elevated',
            'border_subtle', 'accent', 'login_mode', 'login_backdrop_url',
            'login_overlay_darkness', 'is_active', 'updated_at'
        ]

    def validate_login_backdrop_url(self, value):
        cleaned = _validate_safe_banner_url(value, allow_relative=True)
        if len(cleaned) > 500:
            raise serializers.ValidationError("login_backdrop_url không được vượt quá 500 ký tự.")
        return cleaned

    def validate_theme_preset(self, value):
        allowed = [c[0] for c in THEME_PRESET_CHOICES]
        if value not in allowed:
            raise serializers.ValidationError(f"Invalid theme preset: '{value}'. Allowed choices: {allowed}")
        return value

    def validate_login_mode(self, value):
        allowed = [c[0] for c in LOGIN_MODE_CHOICES]
        if value not in allowed:
            raise serializers.ValidationError(f"Invalid login mode: '{value}'. Allowed choices: {allowed}")
        return value

    def validate_login_overlay_darkness(self, value):
        try:
            val = float(value)
        except (TypeError, ValueError):
            raise serializers.ValidationError("login_overlay_darkness must be a float number.")
        if not (0.40 <= round(val, 4) <= 0.85):
            raise serializers.ValidationError("login_overlay_darkness must be in the range [0.40, 0.85].")
        return round(val, 3)

    def _validate_color_value(self, field_name, value):
        if not value or not isinstance(value, str):
            raise serializers.ValidationError(f"{field_name} cannot be empty.")
        val = value.strip()
        if not _STRICT_CSS_COLOR_RE.match(val):
            raise serializers.ValidationError(f"{field_name} must be a valid hex, rgb/rgba, or hsl/hsla color string.")
        return val

    def validate_bg_base(self, value):
        return self._validate_color_value('bg_base', value)

    def validate_bg_surface(self, value):
        return self._validate_color_value('bg_surface', value)

    def validate_bg_elevated(self, value):
        return self._validate_color_value('bg_elevated', value)

    def validate_border_subtle(self, value):
        return self._validate_color_value('border_subtle', value)

    def validate_accent(self, value):
        return self._validate_color_value('accent', value)


class HeroBannerSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = HeroBannerSettings
        fields = [
            'auto_swap_slides', 'swap_interval_sec',
            'auto_fill_enabled', 'max_hero_slides',
            'auto_scan_enabled', 'updated_at'
        ]

    def validate_swap_interval_sec(self, value):
        if value < 3 or value > 30:
            raise serializers.ValidationError("swap_interval_sec phải nằm trong khoảng từ 3 đến 30 giây.")
        return value

    def validate_max_hero_slides(self, value):
        if value < 1 or value > 10:
            raise serializers.ValidationError("max_hero_slides phải nằm trong khoảng từ 1 đến 10.")
        return value


class HeroBannerItemSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source='_id', read_only=True)
    movie_id = serializers.UUIDField(source='movie._id', write_only=True, required=False, allow_null=True)
    movie = MovieMiniSerializer(read_only=True)
    subtitle = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    teaser_url = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)

    resolved_image_url = serializers.SerializerMethodField(read_only=True)
    resolved_title = serializers.SerializerMethodField(read_only=True)
    resolved_description = serializers.SerializerMethodField(read_only=True)
    resolved_badge = serializers.SerializerMethodField(read_only=True)
    resolved_cta_link = serializers.SerializerMethodField(read_only=True)
    resolved_video_url = serializers.SerializerMethodField(read_only=True)
    hero_video_url = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = HeroBannerItem
        fields = [
            'id', '_id', 'movie', 'movie_id', 'title', 'subtitle', 'description',
            'badge_text', 'cta_link', 'image_url', 'video_url', 'teaser_url',
            'custom_backdrop', 'custom_image_url', 'custom_image_file',
            'hero_backdrop_url', 'hero_mobile_backdrop_url', 'hero_tv_backdrop_url',
            'title_logo_url',
            'title_logo_x', 'title_logo_y', 'title_logo_scale',
            'hero_focal_x', 'hero_focal_y',
            'image_focal_x', 'image_focal_y', 'image_scale', 'is_pinned',
            'crop_transform', 'preview_video_url', 'preview_file_name',
            'preview_start_sec', 'preview_duration_sec',
            'preview_start', 'preview_end',
            'hero_video_url', 'hero_video_source_url', 'hero_video_desktop_url', 'hero_video_mobile_url',
            'hero_video_duration', 'hero_video_clip_start', 'hero_video_clip_length',
            'hero_video_status', 'hero_video_error', 'hero_video_updated_at',
            'order', 'is_active', 'created_at', 'updated_at',
            'resolved_image_url', 'resolved_title', 'resolved_description',
            'resolved_badge', 'resolved_cta_link', 'resolved_video_url',
        ]
        read_only_fields = [
            'id', '_id', 'custom_image_file', 'preview_file_name',
            'hero_video_url', 'hero_video_desktop_url', 'hero_video_mobile_url',
            'hero_video_duration', 'hero_video_status', 'hero_video_error',
            'hero_video_updated_at',
            'created_at', 'updated_at',
            'resolved_image_url', 'resolved_title', 'resolved_description',
            'resolved_badge', 'resolved_cta_link', 'resolved_video_url',
        ]

    def get_hero_video_url(self, obj):
        return self.get_resolved_video_url(obj)

    def get_resolved_image_url(self, obj):
        is_adm = _is_admin_request(self.context)
        for candidate in (
            getattr(obj, 'image_url', ''),
            getattr(obj, 'custom_image_url', ''),
            getattr(obj, 'hero_backdrop_url', ''),
            getattr(obj, 'custom_backdrop', ''),
        ):
            val = (candidate or '').strip()
            if val:
                return _normalize_poster_url(val, is_admin=is_adm)
        movie = getattr(obj, 'movie', None)
        if movie:
            for candidate in (
                getattr(movie, 'hero_backdrop_url', ''),
                getattr(movie, 'backdrop_url', ''),
                getattr(movie, 'poster_url', ''),
            ):
                val = (candidate or '').strip()
                if val:
                    return _normalize_poster_url(val, is_admin=is_adm)
        return ""

    def get_resolved_title(self, obj):
        banner_title = normalize_vietnamese_nfc((getattr(obj, 'title', '') or '').strip())
        if banner_title:
            return banner_title
        movie = getattr(obj, 'movie', None)
        if movie and getattr(movie, 'name', None):
            return normalize_vietnamese_nfc(str(movie.name).strip())
        return ""

    def get_resolved_description(self, obj):
        movie = getattr(obj, 'movie', None)
        for candidate in (
            getattr(obj, 'description', ''),
            getattr(obj, 'subtitle', ''),
            getattr(movie, 'description', '') if movie else '',
        ):
            val = normalize_vietnamese_nfc((candidate or '').strip())
            if val:
                return val
        return ""

    def get_resolved_badge(self, obj):
        return _clean_banner_badge_text(getattr(obj, 'badge_text', ''))

    def get_resolved_cta_link(self, obj):
        cta = (getattr(obj, 'cta_link', '') or '').strip()
        if cta:
            return cta
        movie = getattr(obj, 'movie', None)
        if movie:
            return f"/movie/{movie.slug or movie._id}"
        return "/phimhay"

    def get_resolved_video_url(self, obj):
        def _get_val(source, field):
            if source is None:
                return ""
            if isinstance(source, dict):
                return source.get(field, "")
            return getattr(source, field, "")

        is_adm = _is_admin_request(self.context)
        for candidate in (
            _get_val(obj, 'video_url'),
            _get_val(obj, 'preview_video_url'),
            _get_val(obj, 'hero_video_desktop_url'),
            _get_val(obj, 'hero_video_mobile_url'),
            _get_val(obj, 'hero_video_source_url'),
        ):
            val = (candidate or '').strip()
            if val:
                if is_adm:
                    return val
                direct_val = rewrite_hero_video_to_cdn(val)
                if direct_val:
                    return direct_val

        movie = _get_val(obj, 'movie')
        if movie:
            # Check movie video fields: direct desktop/mobile, source, preview_video_url, and trailer_url
            for candidate in (
                _get_val(movie, 'hero_video_desktop_url'),
                _get_val(movie, 'hero_video_mobile_url'),
                _get_val(movie, 'hero_video_source_url'),
                _get_val(movie, 'preview_video_url'),
                _get_val(movie, 'trailer_url'),
            ):
                val = (candidate or '').strip()
                if val:
                    if is_adm:
                        return val
                    direct_val = rewrite_hero_video_to_cdn(val)
                    if direct_val:
                        return direct_val
        return ""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not data.get('hero_backdrop_url'):
            data['hero_backdrop_url'] = data.get('resolved_image_url') or data.get('image_url') or ''
        if not data.get('hero_video_url'):
            data['hero_video_url'] = data.get('resolved_video_url') or data.get('video_url') or ''
        if data.get('hero_focal_x') is None:
            data['hero_focal_x'] = int(getattr(instance, 'hero_focal_x', 50) if not isinstance(instance, dict) else (instance.get('hero_focal_x') or 50))
        if data.get('hero_focal_y') is None:
            data['hero_focal_y'] = int(getattr(instance, 'hero_focal_y', 20) if not isinstance(instance, dict) else (instance.get('hero_focal_y') or 20))

        if not _is_admin_request(self.context):
            for img_field in (
                'image_url', 'custom_backdrop', 'custom_image_url',
                'hero_backdrop_url', 'hero_mobile_backdrop_url',
                'hero_tv_backdrop_url', 'title_logo_url', 'resolved_image_url',
            ):
                if data.get(img_field):
                    data[img_field] = _normalize_poster_url(data[img_field])
            for vid_field in (
                'video_url', 'preview_video_url', 'resolved_video_url',
                'hero_video_url', 'hero_video_desktop_url', 'hero_video_mobile_url',
            ):
                if data.get(vid_field):
                    data[vid_field] = rewrite_hero_video_to_cdn(data[vid_field])
            if data.get('hero_video_source_url'):
                rewritten_src = rewrite_hero_video_to_cdn(data['hero_video_source_url'])
                data['hero_video_source_url'] = rewritten_src or data['hero_video_source_url']
            if not data.get('resolved_video_url') and data.get('hero_video_source_url'):
                data['resolved_video_url'] = data['hero_video_source_url']
                if not data.get('video_url'):
                    data['video_url'] = data['hero_video_source_url']
                if not data.get('hero_video_url'):
                    data['hero_video_url'] = data['hero_video_source_url']
                if not data.get('preview_video_url'):
                    data['preview_video_url'] = data['hero_video_source_url']
        return data

    def validate_subtitle(self, value):
        if value is None:
            return ""
        cleaned = normalize_vietnamese_nfc(str(value).strip())
        return cleaned[:500]

    def validate_badge_text(self, value):
        return _clean_banner_badge_text(value)

    def validate_image_focal_x(self, value):
        if not math.isfinite(value) or value < 0.0 or value > 100.0:
            raise serializers.ValidationError("image_focal_x phải nằm trong khoảng từ 0% đến 100%.")
        return float(value)

    def validate_image_focal_y(self, value):
        if not math.isfinite(value) or value < 0.0 or value > 100.0:
            raise serializers.ValidationError("image_focal_y phải nằm trong khoảng từ 0% đến 100%.")
        return float(value)

    def validate_image_scale(self, value):
        if not math.isfinite(value) or value < 1.0 or value > 2.2:
            raise serializers.ValidationError("image_scale phải nằm trong khoảng từ 1.0 đến 2.2.")
        return float(value)

    def validate_preview_start(self, value):
        if not math.isfinite(value) or value < 0:
            raise serializers.ValidationError("preview_start must be >= 0.0.")
        return float(value)

    def validate_image_url(self, value):
        return _validate_safe_banner_url(value, allow_relative=True)

    def validate_custom_backdrop(self, value):
        return _validate_safe_banner_url(value, allow_relative=True)

    def validate_custom_image_url(self, value):
        return _validate_safe_banner_url(value, allow_relative=True)

    def validate_hero_backdrop_url(self, value):
        return _validate_safe_banner_url(value, allow_relative=True)

    def validate_hero_tv_backdrop_url(self, value):
        return _validate_safe_banner_url(value, allow_relative=True)

    def validate_title_logo_url(self, value):
        return _validate_safe_banner_url(value, allow_relative=True)

    def validate_title_logo_x(self, value):
        if value is None:
            return 0.0
        val = float(value)
        if not math.isfinite(val) or val < -100.0 or val > 100.0:
            raise serializers.ValidationError("title_logo_x phải nằm trong khoảng từ -100 đến 100.")
        return val

    def validate_title_logo_y(self, value):
        if value is None:
            return 0.0
        val = float(value)
        if not math.isfinite(val) or val < -100.0 or val > 100.0:
            raise serializers.ValidationError("title_logo_y phải nằm trong khoảng từ -100 đến 100.")
        return val

    def validate_title_logo_scale(self, value):
        if value is None:
            return 1.0
        val = float(value)
        if not math.isfinite(val) or val < 0.2 or val > 3.0:
            raise serializers.ValidationError("title_logo_scale phải nằm trong khoảng từ 0.2 đến 3.0.")
        return val

    def validate_video_url(self, value):
        normalized = _extract_or_normalize_banner_video_url(value)
        return _validate_safe_banner_url(normalized, allow_relative=True)

    def validate_preview_video_url(self, value):
        normalized = _extract_or_normalize_banner_video_url(value)
        return _validate_safe_banner_url(normalized, allow_relative=True)

    def validate_teaser_url(self, value):
        normalized = _extract_or_normalize_banner_video_url(value)
        return _validate_safe_banner_url(normalized, allow_relative=True)

    def validate_cta_link(self, value):
        return _validate_safe_banner_url(value, allow_relative=True, allow_site_paths=True)

    def validate_hero_video_source_url(self, value):
        if not value:
            return ""
        cleaned = _validate_safe_banner_url(value, allow_relative=True)
        if not cleaned:
            return ""
        # Allow direct MP4/WebM/MOV/M4V/HLS (.m3u8) or local /media/ teaser URLs in addition to YouTube URLs
        clean_path = cleaned.split('?', 1)[0].split('#', 1)[0].lower()
        if cleaned.startswith(('/media/', '/media/uploads/')) or clean_path.endswith(('.mp4', '.webm', '.mov', '.mkv', '.m4v', '.m3u8')):
            return cleaned
        from core.services.hero_video_pipeline import extract_safe_youtube_id
        try:
            extract_safe_youtube_id(cleaned)
        except ValueError as exc:
            raise serializers.ValidationError(f"URL video/trailer không hợp lệ (chỉ chấp nhận YouTube hoặc MP4/HLS an toàn): {exc}")
        return cleaned

    def validate(self, attrs):
        start = attrs.get('preview_start', getattr(self.instance, 'preview_start', 0.0) if self.instance else 0.0)
        end = attrs.get('preview_end', getattr(self.instance, 'preview_end', 20.0) if self.instance else 20.0)
        if end <= start:
            raise serializers.ValidationError({"preview_end": "preview_end must be greater than preview_start."})

        # Khi hero_video_source_url được truyền và có thay đổi -> kích hoạt trạng thái READY (Client-First)
        if 'hero_video_source_url' in attrs:
            new_source = (attrs.get('hero_video_source_url') or '').strip()
            old_source = (getattr(self.instance, 'hero_video_source_url', '') if self.instance else '').strip()
            if new_source and new_source != old_source:
                attrs['hero_video_status'] = 'READY'
                attrs['hero_video_error'] = ''
                from django.utils import timezone
                attrs['hero_video_updated_at'] = timezone.now()
            elif not new_source:
                attrs['hero_video_status'] = 'NONE'
                attrs['hero_video_error'] = ''

        for text_field in ('title', 'subtitle', 'description', 'badge_text'):
            if text_field in attrs and isinstance(attrs[text_field], str):
                attrs[text_field] = normalize_vietnamese_nfc(attrs[text_field])
        return attrs

    def _sync_media_fields(self, validated_data):
        # 1. Image URL sync across image_url / hero_backdrop_url / custom_backdrop / custom_image_url
        if any(k in validated_data for k in ('image_url', 'hero_backdrop_url', 'custom_backdrop')):
            if 'image_url' in validated_data:
                new_img = (validated_data['image_url'] or '').strip()
            elif 'hero_backdrop_url' in validated_data:
                new_img = (validated_data['hero_backdrop_url'] or '').strip()
            else:
                new_img = (validated_data['custom_backdrop'] or '').strip()

            validated_data['image_url'] = new_img
            validated_data['custom_backdrop'] = new_img
            validated_data['hero_backdrop_url'] = new_img

            if new_img.lower().startswith(('http://', 'https://')) and not new_img.startswith('/media/hero_banners/'):
                validated_data['custom_image_url'] = ""
            elif not new_img and not (validated_data.get('custom_image_url') or '').strip():
                validated_data['custom_image_url'] = ""

        # 2. Video URL sync across video_url / teaser_url / preview_video_url
        has_vid_key = any(k in validated_data for k in ('video_url', 'teaser_url', 'preview_video_url'))
        teaser_present = 'teaser_url' in validated_data
        teaser_val = validated_data.pop('teaser_url', None)
        if has_vid_key:
            v_vid = (validated_data['video_url'] or '').strip() if 'video_url' in validated_data else None
            v_prev = (validated_data['preview_video_url'] or '').strip() if 'preview_video_url' in validated_data else None
            v_teaser = (teaser_val or '').strip() if teaser_present else None

            new_vid = None
            if getattr(self, 'instance', None):
                cur_vid = (getattr(self.instance, 'video_url', '') or '').strip()
                cur_prev = (getattr(self.instance, 'preview_video_url', '') or '').strip()

                vid_changed = (v_vid is not None and v_vid != cur_vid)
                prev_changed = (v_prev is not None and v_prev != cur_prev)
                teaser_changed = (v_teaser is not None and v_teaser != cur_prev and v_teaser != cur_vid)

                if teaser_changed and not vid_changed and not prev_changed:
                    new_vid = v_teaser
                elif vid_changed and not prev_changed:
                    new_vid = v_vid
                elif prev_changed and not vid_changed:
                    new_vid = v_prev

            if new_vid is None:
                candidates = [c for c in (v_vid, v_prev, v_teaser) if c is not None]
                non_empty = [c for c in candidates if c]
                new_vid = non_empty[0] if non_empty else ""

            validated_data['video_url'] = new_vid
            validated_data['preview_video_url'] = new_vid

        # 3. Ensure subtitle / description persist cleanly in NFC
        if 'subtitle' in validated_data and validated_data['subtitle'] is None:
            validated_data['subtitle'] = ''
        if 'description' in validated_data and validated_data['description'] is None:
            validated_data['description'] = ''

        return validated_data

    def create(self, validated_data):
        validated_data.pop('movie', None)
        self._sync_media_fields(validated_data)

        movie_uuid = self.initial_data.get('movie_id') or self.initial_data.get('movie')
        if isinstance(movie_uuid, dict):
            movie_uuid = movie_uuid.get('_id') or movie_uuid.get('id')
        if movie_uuid:
            try:
                movie_obj = Movie.objects.get(_id=movie_uuid)
                validated_data['movie'] = movie_obj
                if not validated_data.get('title'):
                    validated_data['title'] = normalize_vietnamese_nfc(movie_obj.name or '')
                if not (
                    validated_data.get('image_url')
                    or validated_data.get('custom_backdrop')
                    or validated_data.get('hero_backdrop_url')
                    or validated_data.get('custom_image_url')
                ):
                    fallback_img = (
                        getattr(movie_obj, 'hero_backdrop_url', '')
                        or movie_obj.backdrop_url
                        or movie_obj.poster_url
                        or movie_obj.thumb_url
                        or ''
                    )
                    validated_data['custom_backdrop'] = fallback_img
                    validated_data['image_url'] = fallback_img
                    validated_data['hero_backdrop_url'] = fallback_img
            except (Movie.DoesNotExist, ValueError, TypeError, DjangoValidationError):
                raise serializers.ValidationError({"movie_id": f"Movie with id {movie_uuid} does not exist."})
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data.pop('movie', None)
        self._sync_media_fields(validated_data)

        if 'movie_id' in self.initial_data or 'movie' in self.initial_data:
            movie_uuid = self.initial_data.get('movie_id') or self.initial_data.get('movie')
            if isinstance(movie_uuid, dict):
                movie_uuid = movie_uuid.get('_id') or movie_uuid.get('id')
            if movie_uuid:
                try:
                    movie_obj = Movie.objects.get(_id=movie_uuid)
                    instance.movie = movie_obj
                except (Movie.DoesNotExist, ValueError, TypeError, DjangoValidationError):
                    raise serializers.ValidationError({"movie_id": f"Movie with id {movie_uuid} does not exist."})
            else:
                instance.movie = None
        return super().update(instance, validated_data)


class SpotlightConfigSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source='_id', read_only=True)
    resolved_movies = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = SpotlightConfig
        fields = [
            'id', '_id', 'section_title', 'mode', 'selected_genre',
            'movie_ids', 'is_active', 'position_order', 'resolved_movies'
        ]

    def get_resolved_movies(self, obj):
        try:
            if obj.mode == 'manual_curated' and obj.movie_ids:
                movies = Movie.objects.filter(_id__in=obj.movie_ids, is_published=True)
                movie_dict = {str(m._id): m for m in movies}
                ordered = [movie_dict[str(mid)] for mid in obj.movie_ids if str(mid) in movie_dict]
                return MovieMiniSerializer(ordered, many=True).data
            elif obj.mode == 'auto_genre' and obj.selected_genre:
                movies = Movie.objects.filter(
                    genres__icontains=obj.selected_genre,
                    is_published=True
                ).order_by('-view_total', '-createdAt')[:12]
                return MovieMiniSerializer(movies, many=True).data
            else:
                movies = Movie.objects.filter(is_published=True).order_by('-view_total')[:10]
                return MovieMiniSerializer(movies, many=True).data
        except Exception:
            return []


class CommunitySectionConfigSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source='_id', read_only=True)

    class Meta:
        model = CommunitySectionConfig
        fields = [
            'id', '_id', 'is_enabled', 'time_range', 'pinned_review_ids',
            'filtered_keywords'
        ]


class SiteFooterConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = SiteFooterConfig
        fields = [
            'id',
            'tagline',
            'social_links',
            'columns',
            'apps_enabled',
            'apps_title',
            'apps_description',
            'app_store_url',
            'google_play_url',
            'smart_tv_url',
            'support_title',
            'support_subtitle',
            'contact_email',
            'contact_telegram',
            'contact_hotline',
            'contact_zalo',
            'contact_facebook',
            'copyright_text',
            'dmca_text',
            'updated_at',
        ]
        read_only_fields = ['id', 'updated_at']

    def to_internal_value(self, data):
        if isinstance(data, dict):
            mutable = dict(data)
            # B-C7: Accept both canonical fields and legacy/frontend aliases so social links & contacts are never dropped
            if 'social_links' not in mutable and 'socials' in mutable:
                mutable['social_links'] = mutable.get('socials')
            alias_map = (
                ('support_email', 'contact_email'),
                ('support_telegram', 'contact_telegram'),
                ('support_hotline', 'contact_hotline'),
                ('support_zalo', 'contact_zalo'),
                ('support_facebook', 'contact_facebook'),
                ('support_fanpage', 'contact_facebook'),
            )
            for alias_key, canonical_key in alias_map:
                if canonical_key not in mutable and alias_key in mutable:
                    mutable[canonical_key] = mutable.get(alias_key)
            data = mutable
        return super().to_internal_value(data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # Expose canonical fields + backward-compatible aliases for frontend clients
        data['socials'] = data.get('social_links') or {}
        data['support_email'] = data.get('contact_email') or ''
        data['support_telegram'] = data.get('contact_telegram') or ''
        data['support_hotline'] = data.get('contact_hotline') or ''
        data['support_zalo'] = data.get('contact_zalo') or ''
        data['support_facebook'] = data.get('contact_facebook') or ''
        data['support_fanpage'] = data.get('contact_facebook') or ''
        return data

    def validate_social_links(self, value):
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise serializers.ValidationError("social_links phải là một đối tượng JSON.")
        allowed_keys = ('facebook', 'tiktok', 'youtube', 'telegram', 'zalo')
        return {k: str(value.get(k, '') or '').strip() for k in allowed_keys}

    def validate_columns(self, value):
        if value is None:
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("columns phải là một danh sách JSON.")
        normalized = []
        for idx, col in enumerate(value, start=1):
            if not isinstance(col, dict):
                raise serializers.ValidationError("Mỗi cột footer phải là một đối tượng JSON.")
            items = col.get('items', [])
            if not isinstance(items, list):
                raise serializers.ValidationError("items trong cột footer phải là một danh sách.")
            norm_items = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                norm_items.append({
                    'label': str(item.get('label', '') or '').strip(),
                    'href': str(item.get('href', '') or '').strip(),
                    'is_visible': bool(item.get('is_visible', True)),
                })
            col_entry = {
                'title': str(col.get('title', '') or '').strip(),
                'items': norm_items,
            }
            if col.get('id'):
                col_entry['id'] = str(col.get('id')).strip()
            normalized.append(col_entry)
        return normalized
