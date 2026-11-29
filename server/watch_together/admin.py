from django.contrib import admin

from .models import WatchTogetherSetting, WatchUserModeration


@admin.register(WatchTogetherSetting)
class WatchTogetherSettingAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'is_enabled',
        'enable_voice_chat',
        'enable_drawing_canvas',
        'enable_fun_interactions',
        'max_users_per_room',
        'max_voice_speakers_per_room',
        'default_slow_mode_seconds',
        'updated_at',
    )

    def has_add_permission(self, request):
        return not WatchTogetherSetting.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(WatchUserModeration)
class WatchUserModerationAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'user_id',
        'action_type',
        'reason',
        'is_active',
        'expires_at',
        'created_by_admin_id',
        'created_at',
    )
    list_filter = ('action_type', 'is_active')
    search_fields = ('user_id', 'reason')
