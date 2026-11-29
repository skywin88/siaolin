"""
Fast cached access to WatchTogetherSetting singleton + live broadcast helper.
"""
from __future__ import annotations

import logging
import re

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings

from .models import WatchTogetherSetting
from .redis_state import store

logger = logging.getLogger(__name__)


def get_ice_servers() -> list:
    return list(getattr(settings, 'WT_ICE_SERVERS', [
        {'urls': ['stun:stun.l.google.com:19302', 'stun:stun1.l.google.com:19302']},
    ]))


def get_watch_settings_dict(force_refresh: bool = False) -> dict:
    if not force_refresh:
        cached = store.get_cached_settings()
        if cached is not None:
            cached['enable_voice_chat'] = False
            return cached
    obj = WatchTogetherSetting.get_solo()
    data = obj.to_config_dict()
    data['enable_voice_chat'] = False
    store.set_cached_settings(data, ttl=60)
    return data


get_watch_settings = get_watch_settings_dict


def invalidate_watch_settings_cache():
    store.clear_cached_settings()


def filter_banned_keywords(text: str, keywords: list[str]) -> str:
    """Replace any configured banned keyword (case-insensitive) with '***'."""
    if not text or not keywords:
        return text
    cleaned = text
    for kw in keywords:
        kw_s = str(kw or '').strip()
        if not kw_s:
            continue
        pattern = re.compile(re.escape(kw_s), re.IGNORECASE)
        cleaned = pattern.sub('***', cleaned)
    return cleaned


def broadcast_to_room(room_code: str, payload: dict):
    """Synchronously broadcast an event payload to a Watch Together room group."""
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    group_name = f"wt_room_{room_code.upper()}"
    try:
        async_to_sync(channel_layer.group_send)(
            group_name,
            {
                'type': 'wt.broadcast',
                'payload': payload,
            },
        )
    except Exception as exc:
        logger.warning("broadcast_to_room(%s) failed: %s", room_code, exc)


def send_direct_to_user(user_id: int, room_code: str, payload: dict):
    """Synchronously send a targeted event payload to a specific user's personal channel group."""
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    group_name = f"wt_user_{int(user_id)}"
    try:
        async_to_sync(channel_layer.group_send)(
            group_name,
            {
                'type': 'wt.direct',
                'room_code': room_code.upper(),
                'payload': payload,
            },
        )
    except Exception as exc:
        logger.warning("send_direct_to_user(%s) failed: %s", user_id, exc)


def broadcast_room_closed(room_code: str, payload: dict):
    """Synchronously broadcast ROOM_CLOSED to a Watch Together room group (closes WS with 4009)."""
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    group_name = f"wt_room_{room_code.upper()}"
    try:
        async_to_sync(channel_layer.group_send)(
            group_name,
            {
                'type': 'wt.room_closed',
                'payload': payload,
            },
        )
    except Exception as exc:
        logger.warning("broadcast_room_closed(%s) failed: %s", room_code, exc)


def broadcast_config_updated(config_dict: dict):
    """Broadcast CONFIG_UPDATED to every active Watch Together room."""
    public_cfg = {
        'is_enabled': config_dict.get('is_enabled', True),
        'enable_voice_chat': False,
        'enable_drawing_canvas': False,
        'enable_fun_interactions': config_dict.get('enable_fun_interactions', True),
        'max_rooms_per_user': config_dict.get('max_rooms_per_user', 1),
        'max_users_per_room': config_dict.get('max_users_per_room', 30),
        'max_voice_speakers_per_room': config_dict.get('max_voice_speakers_per_room', 8),
        'default_slow_mode_seconds': config_dict.get('default_slow_mode_seconds', 2),
    }
    payload = {
        'type': 'CONFIG_UPDATED',
        'config': public_cfg,
    }
    for room in store.list_active_rooms():
        broadcast_to_room(room['code'], payload)
