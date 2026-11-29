from rest_framework import serializers

from core.models import Advertisement, PromoBanner

from .common import _is_admin_request, _normalize_poster_url, validate_banner_url


class AdvertisementSerializer(serializers.ModelSerializer):
    """Advertisement serializer exposing Phase 4 targeting/sizing fields along with html_content and script_url."""

    ctr = serializers.SerializerMethodField(read_only=True)
    hero_backdrop_url = serializers.SerializerMethodField(read_only=True)
    hero_video_url = serializers.SerializerMethodField(read_only=True)
    hero_focal_x = serializers.IntegerField(default=50, read_only=True)
    hero_focal_y = serializers.IntegerField(default=20, read_only=True)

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
            'hero_backdrop_url',
            'hero_video_url',
            'hero_focal_x',
            'hero_focal_y',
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
        read_only_fields = [
            '_id',
            'impressions',
            'clicks',
            'ctr',
            'hero_backdrop_url',
            'hero_video_url',
            'hero_focal_x',
            'hero_focal_y',
            'createdAt',
        ]

    def get_ctr(self, obj):
        impr = int(getattr(obj, 'impressions', 0) or 0)
        clicks = int(getattr(obj, 'clicks', 0) or 0)
        if impr <= 0:
            return 0.0
        return round((clicks / float(impr)) * 100.0, 2)

    def get_hero_backdrop_url(self, obj):
        media_type = str(getattr(obj, 'media_type', '') or '').strip().lower()
        if media_type not in ('video', 'vast', 'vast_xml'):
            return getattr(obj, 'media_url', '') or ''
        return ''

    def get_hero_video_url(self, obj):
        media_type = str(getattr(obj, 'media_type', '') or '').strip().lower()
        if media_type in ('video', 'vast', 'vast_xml'):
            return getattr(obj, 'media_url', '') or getattr(obj, 'vast_url', '') or ''
        return ''

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not _is_admin_request(self.context):
            media_type = str(data.get('media_type') or 'image').strip().lower()
            if media_type in ('image', 'animated_image', 'native_card', 'video'):
                for url_field in ('media_url', 'mobile_media_url', 'tv_media_url', 'hero_backdrop_url'):
                    raw_u = str(data.get(url_field) or '').strip()
                    if raw_u:
                        data[url_field] = _normalize_poster_url(raw_u)
            if data.get('hero_video_url'):
                from core.services.cdn_rewriter import rewrite_hero_video_to_cdn
                data['hero_video_url'] = rewrite_hero_video_to_cdn(data['hero_video_url'])
        return data


class PromoBannerSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(read_only=True)
    updated_by_username = serializers.CharField(source='updated_by.username', read_only=True, default='')

    class Meta:
        model = PromoBanner
        fields = [
            'id',
            'placement_key',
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
            'updated_by',
            'updated_by_username',
            'updated_at',
            'created_at',
        ]
        read_only_fields = ['id', 'updated_by', 'updated_at', 'created_at', 'updated_by_username']

    def validate_primary_cta_url(self, value):
        valid, msg = validate_banner_url(value, "primary_cta_url")
        if not valid:
            raise serializers.ValidationError(msg)
        return value

    def validate_secondary_cta_url(self, value):
        valid, msg = validate_banner_url(value, "secondary_cta_url")
        if not valid:
            raise serializers.ValidationError(msg)
        return value
