from __future__ import annotations

from rest_framework import serializers

from .models import WatchTogetherSetting, WatchUserModeration


class WatchTogetherSettingSerializer(serializers.ModelSerializer):
    class Meta:
        model = WatchTogetherSetting
        fields = (
            'is_enabled',
            'enable_voice_chat',
            'enable_fun_interactions',
            'max_rooms_per_user',
            'max_users_per_room',
            'max_voice_speakers_per_room',
            'default_slow_mode_seconds',
            'banned_keywords',
            'updated_at',
        )
        read_only_fields = ('updated_at',)


class WatchUserModerationSerializer(serializers.ModelSerializer):
    is_currently_active = serializers.BooleanField(read_only=True)

    class Meta:
        model = WatchUserModeration
        fields = (
            'id',
            'user_id',
            'action_type',
            'reason',
            'expires_at',
            'created_by_admin_id',
            'is_active',
            'is_currently_active',
            'created_at',
        )
        read_only_fields = ('id', 'created_by_admin_id', 'is_active', 'is_currently_active', 'created_at')


class CreateRoomSerializer(serializers.Serializer):
    movie_id = serializers.CharField(required=False, allow_blank=True, default='')
    movie_slug = serializers.CharField(required=False, allow_blank=True, default='')
    movie_title = serializers.CharField(required=False, allow_blank=True, default='', max_length=250)
    movie_poster = serializers.CharField(required=False, allow_blank=True, default='', max_length=500)
    episode_id = serializers.CharField(required=False, allow_blank=True, default='')
    episode_name = serializers.CharField(required=False, allow_blank=True, default='', max_length=120)
    privacy = serializers.ChoiceField(choices=('public', 'private', 'whitelist'), default='public')
    password = serializers.CharField(required=False, allow_blank=True, default='', max_length=32)
    whitelist_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
        default=list,
    )
    slow_mode = serializers.IntegerField(required=False, min_value=1, max_value=120)
    allow_guest_voice = serializers.BooleanField(required=False, default=True)

    def validate_password(self, value: str) -> str:
        raw = str(value or '').strip()
        if not raw:
            return ''
        if len(raw) < 4 or len(raw) > 32:
            raise serializers.ValidationError('Mật khẩu phòng phải có độ dài từ 4 đến 32 ký tự.')
        return raw

    def validate_movie_poster(self, value: str) -> str:
        raw = str(value or '').strip()
        if not raw:
            return ''
        lower = raw.lower()
        if lower.startswith(('http://', 'https://')) or (raw.startswith('/') and not raw.startswith('//')):
            return raw
        raise serializers.ValidationError('URL poster không hợp lệ (chỉ chấp nhận http://, https:// hoặc đường dẫn tương đối /).')


class UpdateRoomSerializer(serializers.Serializer):
    movie_id = serializers.CharField(required=False, allow_blank=True)
    movie_slug = serializers.CharField(required=False, allow_blank=True)
    movie_title = serializers.CharField(required=False, allow_blank=True, max_length=250)
    movie_poster = serializers.CharField(required=False, allow_blank=True, max_length=500)
    episode_id = serializers.CharField(required=False, allow_blank=True)
    episode_name = serializers.CharField(required=False, allow_blank=True, max_length=120)
    privacy = serializers.ChoiceField(choices=('public', 'private', 'whitelist'), required=False)
    password = serializers.CharField(required=False, allow_blank=True, max_length=32)
    whitelist_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )
    slow_mode = serializers.IntegerField(required=False, min_value=1, max_value=120)
    allow_guest_voice = serializers.BooleanField(required=False)
    is_playing = serializers.BooleanField(required=False)

    def validate_password(self, value: str) -> str:
        raw = str(value or '').strip()
        if not raw:
            return ''
        if len(raw) < 4 or len(raw) > 32:
            raise serializers.ValidationError('Mật khẩu phòng phải có độ dài từ 4 đến 32 ký tự.')
        return raw

    def validate_movie_poster(self, value: str) -> str:
        raw = str(value or '').strip()
        if not raw:
            return ''
        lower = raw.lower()
        if lower.startswith(('http://', 'https://')) or (raw.startswith('/') and not raw.startswith('//')):
            return raw
        raise serializers.ValidationError('URL poster không hợp lệ (chỉ chấp nhận http://, https:// hoặc đường dẫn tương đối /).')


class VerifyRoomPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(required=True, min_length=1, max_length=64)


class InviteUserSerializer(serializers.Serializer):
    target_user_id = serializers.IntegerField(required=False, min_value=1)
    username = serializers.CharField(required=False, allow_blank=True, max_length=150)
    account_code = serializers.CharField(required=False, allow_blank=True, max_length=60)
    message = serializers.CharField(required=False, allow_blank=True, default='', max_length=200)
