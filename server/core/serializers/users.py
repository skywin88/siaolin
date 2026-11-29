from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import WatchHistory


def ensure_vip_status_fresh(profile, auto_persist: bool = False):
    """Kiểm tra hạn VIP tự động: nếu đã quá hạn vip_expires_at thì hạ cấp về free trong bộ nhớ (read-only on GET).
    Tuyệt đối không chạy profile.save() đồng bộ trong HTTP GET requests để tránh database locks & write contention.
    Trạng thái được cập nhật in-memory cho request hiện tại và ủy thác việc lưu DB cho Celery async task.
    """
    if not profile:
        return None
    if (profile.is_vip or getattr(profile, 'tier', 'free') in ('vip', 'premium')) and profile.vip_expires_at and profile.vip_expires_at < timezone.now():
        profile.is_vip = False
        profile.tier = 'free'
        if auto_persist:
            try:
                profile.save(update_fields=['is_vip', 'tier'])
            except Exception:
                pass
        else:
            try:
                from core.tasks import sync_expired_vip_profile_task
                user_id_val = str(getattr(profile, 'user_id', None) or getattr(profile, 'id', None) or profile.pk)
                sync_expired_vip_profile_task.delay(user_id_val)
            except Exception:
                pass
    return profile


class UserSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField(read_only=True)
    _id = serializers.SerializerMethodField(read_only=True)
    isAdmin = serializers.SerializerMethodField(read_only=True)
    tier = serializers.SerializerMethodField(read_only=True)
    is_vip = serializers.SerializerMethodField(read_only=True)
    role = serializers.SerializerMethodField(read_only=True)
    avatar_url = serializers.SerializerMethodField(read_only=True)
    previous_avatar_url = serializers.SerializerMethodField(read_only=True)
    tokens = serializers.SerializerMethodField(read_only=True)
    vip_expires_at = serializers.SerializerMethodField(read_only=True)
    account_code = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = User
        fields = ['id', '_id', 'username', 'email', 'name', 'isAdmin', 'tier', 'is_vip', 'role', 'avatar_url', 'previous_avatar_url', 'tokens', 'vip_expires_at', 'account_code', 'date_joined']

    def get__id(self, obj):
        return obj.id

    def get_isAdmin(self, obj):
        return obj.is_staff

    def get_name(self, obj):
        name = obj.first_name
        if not name:
            name = obj.email or obj.username
        return name

    def get_tier(self, obj):
        profile = ensure_vip_status_fresh(getattr(obj, 'profile', None))
        return profile.tier if profile else ('vip' if obj.is_staff else 'free')

    def get_is_vip(self, obj):
        return self.get_tier(obj) in ('vip', 'premium')

    def get_role(self, obj):
        profile = getattr(obj, 'profile', None)
        return profile.role if profile else ('superadmin' if obj.is_staff else 'user')

    def get_avatar_url(self, obj):
        profile = getattr(obj, 'profile', None)
        return (profile.avatar_url if profile and profile.avatar_url else '')

    def get_previous_avatar_url(self, obj):
        profile = getattr(obj, 'profile', None)
        return (profile.previous_avatar_url if profile and profile.previous_avatar_url else '')

    def get_tokens(self, obj):
        profile = getattr(obj, 'profile', None)
        return profile.tokens if profile else 0

    def get_vip_expires_at(self, obj):
        profile = getattr(obj, 'profile', None)
        return profile.vip_expires_at.isoformat() if profile and profile.vip_expires_at else None

    def get_account_code(self, obj):
        try:
            profile = getattr(obj, 'profile', None)
        except Exception:
            profile = None
        if not profile:
            from core.models import UserProfile
            profile, _ = UserProfile.objects.get_or_create(
                user=obj,
                defaults={
                    'role': 'superadmin' if obj.is_superuser else ('editor' if obj.is_staff else 'user'),
                    'tier': 'vip' if (obj.is_superuser or obj.is_staff) else 'free',
                }
            )
        from core.services.account_code import ensure_valid_random_account_code
        return ensure_valid_random_account_code(profile)


class UserSerializerWithToken(UserSerializer):
    token = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = User
        fields = ['id', '_id', 'username', 'email', 'name', 'isAdmin', 'tier', 'is_vip', 'role', 'avatar_url', 'previous_avatar_url', 'tokens', 'vip_expires_at', 'account_code', 'date_joined', 'token']

    def get_token(self, obj):
        token = RefreshToken.for_user(obj)
        prof = getattr(obj, 'profile', None)
        tv = int(getattr(prof, 'token_version', 1) or 1) if prof else 1
        token['token_version'] = tv
        access = token.access_token
        access['token_version'] = tv
        now_ts = timezone.now().timestamp()
        revoked_at = getattr(prof, 'session_revoked_at', None) if prof else None
        if revoked_at:
            now_ts = max(now_ts, revoked_at.timestamp() + 0.001)
        token['iat_ts'] = now_ts
        access['iat_ts'] = now_ts
        return str(access)


class WatchHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = WatchHistory
        fields = '__all__'
