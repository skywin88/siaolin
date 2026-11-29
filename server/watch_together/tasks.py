"""
Celery periodic tasks for Watch Together housekeeping:
  - Clean up orphaned/empty rooms idle for > 5 minutes.
  - Expire outdated WatchUserModeration entries and sync Redis.
"""

import logging

from celery import shared_task

from .moderation import expire_outdated_moderations
from .redis_state import now_ms, store

logger = logging.getLogger(__name__)

EMPTY_ROOM_STALE_MS = 5 * 60 * 1000  # 5 minutes


@shared_task(name='watch_together.tasks.cleanup_stale_watch_rooms')
def cleanup_stale_watch_rooms() -> dict:
    cleaned_rooms = 0
    current_ms = now_ms()

    # 1. Fast cleanup of TTL-expired rooms via Redis ZSET in O(log N)
    expired_codes = store.cleanup_expired_rooms()
    cleaned_rooms += len(expired_codes)

    # 2. Check remaining rooms for empty stale state (> 5 minutes idle)
    for room in store.list_active_rooms():
        code = room['code']
        members = store.member_count(code)
        updated_at = int(room.get('updated_at') or room.get('created_at') or 0)
        if members == 0 and (current_ms - updated_at) >= EMPTY_ROOM_STALE_MS:
            store.delete_room(code)
            cleaned_rooms += 1

    expired_mods = expire_outdated_moderations()
    if cleaned_rooms or expired_mods:
        logger.info(
            "cleanup_stale_watch_rooms: removed %d stale rooms, expired %d moderations.",
            cleaned_rooms,
            expired_mods,
        )
    return {
        'cleaned_rooms': cleaned_rooms,
        'expired_moderations': expired_mods,
    }
