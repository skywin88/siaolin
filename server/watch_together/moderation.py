"""
Moderation helpers synchronizing PostgreSQL WatchUserModeration with Redis (`wt:mod:user:{user_id}`)
and broadcasting live ADMIN_MUTE_USER events to active rooms.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from django.db.models import Q
from django.utils import timezone

from .models import WatchUserModeration
from .redis_state import store
from .settings_cache import broadcast_to_room, send_direct_to_user


def _is_entry_expired(entry: dict) -> bool:
    exp = entry.get('expires_at')
    if not exp:
        return False
    try:
        dt = datetime.fromisoformat(exp)
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, timezone.utc)
        return dt <= timezone.now()
    except (ValueError, TypeError):
        return False


def sync_user_moderations_to_redis(user_id: int) -> dict[str, dict]:
    """Query active DB moderations for user_id, expire outdated ones, and refresh Redis cache."""
    now = timezone.now()
    WatchUserModeration.objects.filter(
        user_id=user_id,
        is_active=True,
        expires_at__isnull=False,
        expires_at__lte=now,
    ).update(is_active=False)

    active_qs = WatchUserModeration.objects.filter(
        user_id=user_id,
        is_active=True,
    ).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now)
    ).order_by('-created_at')

    mod_map: dict[str, dict] = {}
    for row in active_qs:
        if row.action_type not in mod_map:
            mod_map[row.action_type] = {
                'id': row.id,
                'action_type': row.action_type,
                'reason': row.reason,
                'expires_at': row.expires_at.isoformat() if row.expires_at else None,
            }

    store.set_user_moderation_cache(user_id, mod_map)
    return mod_map


def get_active_user_moderations(user_id: int) -> dict[str, dict]:
    cached = store.get_user_moderation_cache(user_id)
    if cached is not None:
        # Check if any cached entry has expired since caching
        if any(_is_entry_expired(v) for v in cached.values()):
            return sync_user_moderations_to_redis(user_id)
        return cached
    return sync_user_moderations_to_redis(user_id)


def is_user_moderated(user_id: int, action_type: str) -> tuple[bool, Optional[dict]]:
    mods = get_active_user_moderations(user_id)
    entry = mods.get(action_type)
    if entry and not _is_entry_expired(entry):
        return True, entry
    return False, None


def apply_moderation(
    user_id: int,
    action_type: str,
    reason: str = '',
    expires_at=None,
    admin_id: Optional[int] = None,
) -> WatchUserModeration:
    mod = WatchUserModeration.objects.create(
        user_id=int(user_id),
        action_type=action_type,
        reason=(reason or '')[:300],
        expires_at=expires_at,
        created_by_admin_id=admin_id,
        is_active=True,
    )
    sync_user_moderations_to_redis(int(user_id))

    active_room = store.get_user_active_room(int(user_id))
    if active_room:
        if action_type == WatchUserModeration.ACTION_MUTE_VOICE:
            store.leave_voice(active_room, int(user_id))
        payload = {
            'type': 'ADMIN_MUTE_USER',
            'user_id': int(user_id),
            'action_type': action_type,
            'reason': mod.reason,
            'expires_at': mod.expires_at.isoformat() if mod.expires_at else None,
            'active': True,
        }
        broadcast_to_room(active_room, payload)
        send_direct_to_user(int(user_id), active_room, payload)
    return mod


def revoke_moderation(mod: WatchUserModeration) -> WatchUserModeration:
    if mod.is_active:
        mod.is_active = False
        mod.save(update_fields=['is_active'])
    sync_user_moderations_to_redis(int(mod.user_id))

    active_room = store.get_user_active_room(int(mod.user_id))
    if active_room:
        payload = {
            'type': 'ADMIN_MUTE_USER',
            'user_id': int(mod.user_id),
            'action_type': mod.action_type,
            'reason': '',
            'expires_at': None,
            'active': False,
        }
        broadcast_to_room(active_room, payload)
    return mod


def expire_outdated_moderations() -> int:
    now = timezone.now()
    expired_qs = WatchUserModeration.objects.filter(
        is_active=True,
        expires_at__isnull=False,
        expires_at__lte=now,
    )
    affected_user_ids = list(expired_qs.values_list('user_id', flat=True).distinct())
    count = expired_qs.update(is_active=False)
    for uid in affected_user_ids:
        sync_user_moderations_to_redis(int(uid))
    return count
