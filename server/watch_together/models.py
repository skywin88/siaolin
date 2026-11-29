from django.db import models
from django.utils import timezone


class WatchTogetherSetting(models.Model):
    """
    Singleton configuration (pk=1) controlling Watch Together global feature flags,
    room/voice limits, slow-mode defaults, and banned chat keywords.
    """
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    is_enabled = models.BooleanField(default=True)
    enable_voice_chat = models.BooleanField(default=True)
    enable_drawing_canvas = models.BooleanField(default=False)
    enable_fun_interactions = models.BooleanField(default=True)
    max_rooms_per_user = models.PositiveIntegerField(default=1)
    max_users_per_room = models.PositiveIntegerField(default=30)
    max_voice_speakers_per_room = models.PositiveIntegerField(default=8)
    default_slow_mode_seconds = models.PositiveIntegerField(default=2)
    banned_keywords = models.TextField(blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'watch_together_setting'
        verbose_name = 'Watch Together Setting'
        verbose_name_plural = 'Watch Together Settings'

    def save(self, *args, **kwargs):
        self.pk = 1
        if self._state.adding and type(self).objects.filter(pk=1).exists():
            self._state.adding = False
            kwargs.pop('force_insert', None)
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls) -> 'WatchTogetherSetting':
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def to_config_dict(self) -> dict:
        keywords = [
            kw.strip()
            for kw in str(self.banned_keywords or '').replace('\r', '\n').replace(',', '\n').split('\n')
            if kw.strip()
        ]
        return {
            'is_enabled': bool(self.is_enabled),
            'enable_voice_chat': bool(self.enable_voice_chat),
            'enable_drawing_canvas': False,
            'enable_fun_interactions': bool(self.enable_fun_interactions),
            'max_rooms_per_user': int(self.max_rooms_per_user),
            'max_users_per_room': int(self.max_users_per_room),
            'max_voice_speakers_per_room': int(self.max_voice_speakers_per_room),
            'default_slow_mode_seconds': int(self.default_slow_mode_seconds),
            'banned_keywords': self.banned_keywords or '',
            'banned_keywords_list': keywords,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }

    def __str__(self):
        return f"WatchTogetherSetting(enabled={self.is_enabled})"


class WatchUserModeration(models.Model):
    """
    Global moderation actions for Watch Together users (chat mute, voice mute, room ban).
    Active moderation state is mirrored into Redis (`wt:mod:user:{user_id}`) for O(1) checks.
    """
    ACTION_MUTE_CHAT = 'MUTE_CHAT'
    ACTION_MUTE_VOICE = 'MUTE_VOICE'
    ACTION_BAN_ROOM = 'BAN_ROOM'

    ACTION_CHOICES = (
        (ACTION_MUTE_CHAT, 'Mute Chat'),
        (ACTION_MUTE_VOICE, 'Mute Voice'),
        (ACTION_BAN_ROOM, 'Ban Room'),
    )

    user_id = models.BigIntegerField(db_index=True)
    action_type = models.CharField(max_length=20, choices=ACTION_CHOICES, db_index=True)
    reason = models.CharField(max_length=300, blank=True, default='')
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_by_admin_id = models.BigIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'watch_together_user_moderation'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user_id', 'action_type', 'is_active'], name='idx_wt_mod_user_action'),
            models.Index(fields=['is_active', 'expires_at'], name='idx_wt_mod_active_exp'),
        ]

    @property
    def is_currently_active(self) -> bool:
        if not self.is_active:
            return False
        if self.expires_at and self.expires_at <= timezone.now():
            return False
        return True

    def __str__(self):
        return f"WatchUserModeration(user={self.user_id}, action={self.action_type}, active={self.is_active})"
