"""
Django Channels WebSocket Consumer for Watch Together (`/ws/watch-together/<room_code>/`).
Zero-DB Chat & Offload Media:
  - No chat messages or drawing strokes ever touch PostgreSQL.
  - No .m3u8 / video stream URLs are ever transmitted over WebSocket.
  - WebRTC signaling (`VOICE_SIGNAL`) is routed directly to `wt_user_{target_user_id}`.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from typing import Any, Optional
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .models import WatchUserModeration
from .moderation import _is_entry_expired, apply_moderation, is_user_moderated
from .redis_state import (
    MAX_RECENT_CHAT,
    now_ms,
    sanitize_no_stream_urls,
    store,
)
from .settings_cache import (
    filter_banned_keywords,
    get_ice_servers,
    get_watch_settings_dict,
)

logger = logging.getLogger(__name__)

MAX_CHAT_LENGTH = 200
MAX_DANMAKU_LENGTH = 120
WS_MAX_MESSAGES_PER_SECOND = 35
ALLOWED_PRIVACY = frozenset({'public', 'private', 'whitelist'})
HEX_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{3,8}$')
SFX_ID_RE = re.compile(r'^[a-z0-9_-]{1,24}$')
ALLOWED_SFX_IDS = frozenset({
    'airhorn', 'ba_dum_tss', 'boing', 'sad_trombone', 'applause', 'wow_chime',
    'horn', 'rimshot', 'sad', 'clap', 'wow',
})
HTML_TAG_RE = re.compile(r'<[^>]+>')


def _sanitize_color(val: Any, default: str = '#f97316') -> str:
    raw = str(val or '').strip()
    if HEX_COLOR_RE.match(raw):
        return raw
    return default


def _sanitize_poster_url(val: Any) -> str:
    raw = str(val or '').strip()
    if not raw:
        return ''
    lower = raw.lower()
    if lower.startswith(('http://', 'https://')) or (raw.startswith('/') and not raw.startswith('//')):
        return raw[:500]
    return ''


def _strip_html(text: str) -> str:
    return HTML_TAG_RE.sub('', text).strip()


def _clamp01(val: Any) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return 0.0
    if f < 0.0:
        return 0.0
    if f > 1.0:
        return 1.0
    return round(f, 5)


def _get_user_avatar(user) -> str:
    profile = getattr(user, 'profile', None)
    if profile is not None:
        return str(getattr(profile, 'avatar_url', '') or '')
    return ''


class WatchRoomConsumer(AsyncJsonWebsocketConsumer):
    # Configurable grace periods (overridable in tests)
    HOST_TRANSFER_GRACE_SECONDS = 60.0
    EMPTY_ROOM_GRACE_SECONDS = 90.0
    CHAT_PURGE_GRACE_SECONDS = 30.0

    # Active background grace timers
    _host_transfer_tasks: dict[str, asyncio.Task] = {}
    _empty_room_tasks: dict[str, asyncio.Task] = {}
    _chat_purge_tasks: dict[tuple[str, int], asyncio.Task] = {}
    _active_user_channels: dict[tuple[str, int], str] = {}

    @classmethod
    def cancel_room_timers(cls, room_code: str):
        """Cancel all pending background grace timers for a specific room."""
        code = str(room_code or '').upper()
        if not code:
            return
        cls._cancel_timer(cls._host_transfer_tasks, code)
        cls._cancel_timer(cls._empty_room_tasks, code)
        for key in [k for k in list(cls._chat_purge_tasks.keys()) if k[0] == code]:
            cls._cancel_timer(cls._chat_purge_tasks, key)
        for key in [k for k in list(cls._active_user_channels.keys()) if k[0] == code]:
            cls._active_user_channels.pop(key, None)

    @classmethod
    def cancel_all_timers(cls):
        """Cancel all pending background grace timers (useful in test teardown)."""
        for task_map in (cls._host_transfer_tasks, cls._empty_room_tasks, cls._chat_purge_tasks):
            for task in list(task_map.values()):
                if not task.done():
                    task.cancel()
            task_map.clear()
        cls._active_user_channels.clear()

    @classmethod
    async def _get_cached_settings_async(cls) -> dict:
        """Đọc settings từ Redis Cache O(1) với TTL 60s (Zero DB query trên từng socket event)."""
        try:
            cached = store.get_cached_settings()
            if cached is not None and isinstance(cached, dict):
                return cached
        except Exception:
            pass
        cfg = await database_sync_to_async(get_watch_settings_dict)()
        try:
            store.set_cached_settings(cfg, ttl=60)
        except Exception:
            pass
        return cfg

    @classmethod
    async def _is_user_moderated_async(cls, user_id: int, action: str) -> tuple[bool, dict | None]:
        """Đọc trạng thái kiểm duyệt người dùng từ Redis Cache O(1) chống cạn kiệt ASGI thread pool."""
        uid = int(user_id)
        try:
            cached = store.get_user_moderation_cache(uid)
            if cached is not None and isinstance(cached, dict):
                if not any(_is_entry_expired(v) for v in cached.values()):
                    info = cached.get(action)
                    if info and isinstance(info, dict):
                        return True, info
                    return False, None
        except Exception:
            pass
        return await database_sync_to_async(is_user_moderated)(uid, action)

    def _is_host(self, meta: dict) -> bool:
        return int(meta.get('host_id', 0)) == int(self.user.id)

    def _is_host_or_cohost(self, meta: dict) -> bool:
        uid = int(self.user.id)
        return int(meta.get('host_id', 0)) == uid or uid in (meta.get('co_host_ids') or [])

    def _is_admin_user(self) -> bool:
        return bool(getattr(self.user, 'is_staff', False) or getattr(self.user, 'is_superuser', False))

    async def _send_error(self, code: str, message: str, **extra):
        payload = {'type': 'ERROR', 'code': code, 'message': message}
        payload.update(extra)
        await self.send_json(payload)

    async def _broadcast(self, payload: dict):
        await self.channel_layer.group_send(
            self.room_group_name,
            {'type': 'wt.broadcast', 'payload': payload},
        )

    async def _send_direct(self, target_user_id: int, payload: dict):
        await self.channel_layer.group_send(
            f"wt_user_{int(target_user_id)}",
            {
                'type': 'wt.direct',
                'room_code': self.room_code,
                'payload': payload,
            },
        )

    # --- Connection Lifecycle ---
    async def connect(self):
        self.user = self.scope.get('user')
        self.room_code = str(self.scope['url_route']['kwargs'].get('room_code', '')).upper()
        self.room_group_name = f"wt_room_{self.room_code}"
        self.user_group_name = ''
        self.is_admin_spy = False
        self.joined = False
        self._ws_rl_window_start = 0.0
        self._ws_rl_count = 0

        if not self.user or not self.user.is_authenticated:
            await self.close(code=4001)
            return

        prof = getattr(self.user, 'profile', None)
        if not getattr(self.user, 'is_active', False) or (prof is not None and getattr(prof, 'is_banned', False)):
            await self.close(code=4003)
            return

        raw_qs = self.scope.get('query_string', b'').decode('utf-8', errors='ignore')
        params = parse_qs(raw_qs)
        mode = (params.get('mode') or [''])[0].strip().lower()
        if mode == 'admin_spy':
            if not self._is_admin_user():
                await self.close(code=4003)
                return
            self.is_admin_spy = True

        cfg = await self._get_cached_settings_async()
        if not cfg.get('is_enabled', True) and not self.is_admin_spy:
            await self.close(code=4003)
            return

        meta = store.get_room_meta(self.room_code)
        if not meta:
            await self.close(code=4004)
            return

        if not self.is_admin_spy:
            # Check room password protection (anti-bypass)
            if meta.get('has_password') or meta.get('_password_hash'):
                is_host = int(meta.get('host_id', 0)) == int(self.user.id)
                if not is_host:
                    room_access_token = (params.get('room_access_token') or [''])[0].strip()
                    if not room_access_token or not store.verify_room_access(self.room_code, self.user.id, token=room_access_token):
                        logger.warning(
                            "WatchRoomConsumer: Rejected unauthorized user %s for password-protected room %s",
                            self.user.id,
                            self.room_code,
                        )
                        await self.close(code=4003)
                        return

            banned_global, _ = await self._is_user_moderated_async(
                self.user.id, WatchUserModeration.ACTION_BAN_ROOM
            )
            if banned_global:
                await self.close(code=4003)
                return

            if int(self.user.id) in (meta.get('banned_ids') or []):
                await self.close(code=4003)
                return

            if meta.get('privacy') == 'whitelist':
                allowed_ids = set(meta.get('whitelist_ids') or [])
                if not self._is_host_or_cohost(meta) and int(self.user.id) not in allowed_ids:
                    await self.close(code=4003)
                    return

            existing_member = store.get_member(self.room_code, self.user.id)
            max_users = int(cfg.get('max_users_per_room', 30))
            if not existing_member and store.member_count(self.room_code) >= max_users:
                await self.close(code=4008)
                return

        self.user_group_name = f"wt_user_{int(self.user.id)}"
        await self.channel_layer.group_add(self.room_group_name, self.channel_name)
        await self.channel_layer.group_add(self.user_group_name, self.channel_name)
        await self.accept()
        self.joined = True

        # Cancel any pending cleanup/grace timers
        self._cancel_timer(self._empty_room_tasks, self.room_code)
        store.clear_room_empty_at(self.room_code)
        self._cancel_timer(self._chat_purge_tasks, (self.room_code, int(self.user.id)))
        if int(meta.get('host_id', 0)) == int(self.user.id):
            self._cancel_timer(self._host_transfer_tasks, self.room_code)

        if not self.is_admin_spy:
            self._active_user_channels[(self.room_code, int(self.user.id))] = self.channel_name
            member_info = store.add_member(self.room_code, {
                'user_id': int(self.user.id),
                'username': self.user.username,
                'avatar': _get_user_avatar(self.user),
                'joined_at': now_ms(),
                'voice_active': False,
                'is_muted': False,
            })
            store.renew_room_ttl(self.room_code)
            await self._broadcast({
                'type': 'MEMBER_JOIN',
                'member': member_info,
                'member_count': store.member_count(self.room_code),
            })

        public_cfg = {
            'is_enabled': cfg.get('is_enabled', True),
            'enable_voice_chat': False,
            'enable_drawing_canvas': False,
            'enable_fun_interactions': cfg.get('enable_fun_interactions', True),
            'max_users_per_room': cfg.get('max_users_per_room', 30),
            'max_voice_speakers_per_room': cfg.get('max_voice_speakers_per_room', 8),
            'default_slow_mode_seconds': cfg.get('default_slow_mode_seconds', 2),
        }
        await self.send_json({
            'type': 'ROOM_SNAPSHOT',
            'room': sanitize_no_stream_urls(meta),
            'members': store.get_members(self.room_code),
            'voice_peers': store.get_voice_peers(self.room_code),
            'recent_chat': store.get_recent_chat(self.room_code),
            'config': public_cfg,
            'ice_servers': get_ice_servers(),
            'is_admin_spy': self.is_admin_spy,
            'server_timestamp': now_ms(),
        })

    async def disconnect(self, close_code):
        if self.room_group_name:
            await self.channel_layer.group_discard(self.room_group_name, self.channel_name)
        if self.user_group_name:
            await self.channel_layer.group_discard(self.user_group_name, self.channel_name)

        if not self.joined or self.is_admin_spy or not self.user or not self.user.is_authenticated:
            return

        uid = int(self.user.id)
        active_key = (self.room_code, uid)
        current_active = self._active_user_channels.get(active_key)
        if current_active is not None and current_active != self.channel_name:
            return
        self._active_user_channels.pop(active_key, None)

        was_in_voice = uid in store.get_voice_peers(self.room_code)
        store.remove_member(self.room_code, uid)

        meta = store.get_room_meta(self.room_code)
        if not meta:
            return

        if was_in_voice:
            await self._broadcast({
                'type': 'VOICE_LEAVE',
                'user_id': uid,
                'voice_peers': store.get_voice_peers(self.room_code),
            })

        remaining_count = store.member_count(self.room_code)
        await self._broadcast({
            'type': 'MEMBER_LEAVE',
            'user_id': uid,
            'username': self.user.username,
            'member_count': remaining_count,
        })

        # 1. Schedule 30s host transfer if host left and other members remain
        if int(meta.get('host_id', 0)) == uid and remaining_count > 0:
            self._schedule_host_transfer(self.room_code, uid)

        # 2. Schedule 15s empty room auto-close if room is now empty
        if remaining_count == 0:
            store.mark_room_empty_at(self.room_code)
            self._schedule_empty_room_cleanup(self.room_code)

    # --- Background Grace Timers ---
    @staticmethod
    def _cancel_timer(task_map: dict, key):
        task = task_map.pop(key, None)
        if task and not task.done():
            task.cancel()

    def _schedule_chat_purge(self, room_code: str, user_id: int):
        key = (room_code, int(user_id))
        self._cancel_timer(self._chat_purge_tasks, key)
        channel_layer = self.channel_layer
        delay = self.CHAT_PURGE_GRACE_SECONDS

        async def _purge_worker():
            try:
                await asyncio.sleep(delay)
                if store.get_member(room_code, user_id) is not None:
                    return  # User reconnected within grace window
                if store.get_room_meta(room_code) is None:
                    return
                removed = store.purge_user_messages(room_code, user_id)
                if removed > 0:
                    await channel_layer.group_send(
                        f"wt_room_{room_code}",
                        {
                            'type': 'wt.broadcast',
                            'payload': {
                                'type': 'CHAT_PURGE_USER',
                                'user_id': int(user_id),
                                'removed_count': removed,
                            },
                        },
                    )
            except asyncio.CancelledError:
                return
            finally:
                self._chat_purge_tasks.pop(key, None)

        self._chat_purge_tasks[key] = asyncio.create_task(_purge_worker())

    def _schedule_host_transfer(self, room_code: str, old_host_id: int):
        self._cancel_timer(self._host_transfer_tasks, room_code)
        channel_layer = self.channel_layer
        delay = self.HOST_TRANSFER_GRACE_SECONDS

        async def _transfer_worker():
            try:
                await asyncio.sleep(delay)
                meta = store.get_room_meta(room_code)
                if not meta or int(meta.get('host_id', 0)) != int(old_host_id):
                    return
                if store.get_member(room_code, old_host_id) is not None:
                    return  # Host came back
                members = store.get_members(room_code)
                if not members:
                    return
                co_hosts = set(meta.get('co_host_ids') or [])
                candidate = next((m for m in members if int(m['user_id']) in co_hosts), members[0])
                new_host_id = int(candidate['user_id'])
                new_co_hosts = [cid for cid in (meta.get('co_host_ids') or []) if cid != new_host_id]
                store.update_room_meta(room_code, {'host_id': new_host_id, 'co_host_ids': new_co_hosts})
                await channel_layer.group_send(
                    f"wt_room_{room_code}",
                    {
                        'type': 'wt.broadcast',
                        'payload': {
                            'type': 'HOST_TRANSFERRED',
                            'old_host_id': int(old_host_id),
                            'new_host_id': new_host_id,
                            'new_host_username': candidate.get('username', ''),
                        },
                    },
                )
            except asyncio.CancelledError:
                return
            finally:
                self._host_transfer_tasks.pop(room_code, None)

        self._host_transfer_tasks[room_code] = asyncio.create_task(_transfer_worker())

    def _schedule_empty_room_cleanup(self, room_code: str):
        self._cancel_timer(self._empty_room_tasks, room_code)
        delay = self.EMPTY_ROOM_GRACE_SECONDS
        channel_layer = self.channel_layer

        async def _cleanup_worker():
            try:
                await asyncio.sleep(delay)
                if store.member_count(room_code) == 0:
                    logger.info("WatchRoomConsumer: Room %s remained empty after %.1fs grace; auto-closing room.", room_code, delay)
                    if channel_layer:
                        await channel_layer.group_send(
                            f"wt_room_{room_code}",
                            {'type': 'wt_room_closed', 'reason': 'EMPTY_EXPIRED'},
                        )
                    store.delete_room(room_code)
            except asyncio.CancelledError:
                return
            finally:
                self._empty_room_tasks.pop(room_code, None)

        self._empty_room_tasks[room_code] = asyncio.create_task(_cleanup_worker())

    # --- Incoming Message Router ---
    async def receive_json(self, content: dict, **kwargs):
        now_t = time.monotonic()
        if now_t - self._ws_rl_window_start >= 1.0:
            self._ws_rl_window_start = now_t
            self._ws_rl_count = 1
        else:
            self._ws_rl_count += 1
            if self._ws_rl_count > WS_MAX_MESSAGES_PER_SECOND:
                await self._send_error('WS_RATE_LIMITED', 'Tốc độ gửi yêu cầu vượt quá giới hạn cho phép.')
                return

        if not isinstance(content, dict):
            return
        event_type = str(content.get('type') or '').strip().upper()
        if not event_type:
            return

        meta = store.get_room_meta(self.room_code)
        if not meta:
            await self._send_error('ROOM_CLOSED', 'Phòng đã đóng.')
            await self.close(code=4004)
            return

        store.renew_room_ttl(self.room_code)

        # Admin commands
        if event_type.startswith('ADMIN_'):
            await self._handle_admin_command(event_type, content, meta)
            return

        if self.is_admin_spy:
            await self._send_error('SPY_READ_ONLY', 'Chế độ Admin Spy chỉ hỗ trợ lệnh quản trị.')
            return

        # Video Sync
        if event_type in ('PLAY', 'PAUSE', 'SEEK', 'CHANGE_EPISODE', 'CHANGE_MOVIE', 'HEARTBEAT'):
            await self._handle_video_sync(event_type, content, meta)
            return

        # Ephemeral Chat
        if event_type == 'CHAT_SEND':
            await self._handle_chat_send(content, meta)
            return

        # Voice Chat (disabled)
        if event_type.startswith('VOICE_') or event_type in ('HOST_MUTE_USER_VOICE', 'LOCK_VOICE_ALL'):
            await self._send_error('VOICE_DISABLED', 'Tính năng thoại đã được tắt.')
            return

        # Fun Interactions
        if event_type in ('REACTION_BURST', 'SOUNDBOARD_PLAY', 'DANMAKU'):
            await self._handle_fun(event_type, content, meta)
            return

        # Host Room Management
        if event_type in ('GRANT_COHOST', 'KICK', 'BAN_FROM_ROOM', 'ROOM_SETTINGS', 'CLOSE_ROOM'):
            await self._handle_room_management(event_type, content, meta)
            return

        await self._send_error('UNKNOWN_EVENT', f'Sự kiện không hỗ trợ: {event_type}')

    # --- 1. Video Sync ---
    async def _handle_video_sync(self, event_type: str, content: dict, meta: dict):
        if not self._is_host_or_cohost(meta):
            await self._send_error('FORBIDDEN_SYNC', 'Chỉ chủ phòng hoặc đồng chủ phòng mới có quyền điều khiển video.')
            return

        ts = now_ms()
        try:
            video_time = max(0.0, float(content.get('video_time', meta.get('video_time', 0.0))))
        except (TypeError, ValueError):
            video_time = float(meta.get('video_time', 0.0))

        updates: dict[str, Any] = {'server_timestamp': ts, 'video_time': video_time}
        payload: dict[str, Any] = {
            'type': event_type,
            'user_id': int(self.user.id),
            'video_time': video_time,
            'server_timestamp': ts,
        }

        if event_type == 'PLAY':
            updates['is_playing'] = True
            payload['is_playing'] = True
        elif event_type == 'PAUSE':
            updates['is_playing'] = False
            payload['is_playing'] = False
        elif event_type == 'SEEK':
            payload['is_playing'] = bool(meta.get('is_playing', False))
        elif event_type == 'HEARTBEAT':
            is_playing = bool(content.get('is_playing', meta.get('is_playing', False)))
            updates['is_playing'] = is_playing
            payload['is_playing'] = is_playing
        elif event_type == 'CHANGE_EPISODE':
            from .views import _resolve_movie_and_episode_with_found

            raw_ep_id = str(content.get('episode_id') or '').strip()
            raw_ep_name = str(content.get('episode_name') or '').strip()[:120]
            if not raw_ep_id:
                await self._send_error('INVALID_EPISODE', 'Thiếu mã tập phim cần chuyển.')
                return
            resolved_ep, _ = await database_sync_to_async(_resolve_movie_and_episode_with_found)({
                'movie_id': meta.get('movie_id', ''),
                'movie_slug': meta.get('movie_slug', ''),
                'episode_id': raw_ep_id,
                'episode_name': raw_ep_name,
            })
            episode_id = resolved_ep['episode_id'] or raw_ep_id
            episode_name = (resolved_ep['episode_name'] or raw_ep_name)[:120]
            is_playing = bool(content.get('is_playing', True))
            updates.update({
                'episode_id': episode_id,
                'episode_name': episode_name,
                'video_time': 0.0,
                'is_playing': is_playing,
            })
            payload.update({
                'episode_id': episode_id,
                'episode_name': episode_name,
                'video_time': 0.0,
                'is_playing': is_playing,
            })
        elif event_type == 'CHANGE_MOVIE':
            from .views import _resolve_movie_and_episode_with_found

            raw_movie_id = str(content.get('movie_id') or '').strip()
            raw_movie_slug = str(content.get('movie_slug') or '').strip()[:250]
            if not raw_movie_id and not raw_movie_slug:
                await self._send_error('INVALID_MOVIE', 'Thiếu thông tin phim cần chuyển.')
                return
            resolved, movie_found = await database_sync_to_async(_resolve_movie_and_episode_with_found)(content)
            if not movie_found:
                await self._send_error('INVALID_MOVIE', 'Không tìm thấy phim được chọn trên hệ thống.')
                return
            is_playing = bool(content.get('is_playing', False))
            updates.update({
                'movie_id': resolved['movie_id'],
                'movie_slug': resolved['movie_slug'],
                'movie_title': resolved['movie_title'],
                'movie_poster': resolved['movie_poster'],
                'episode_id': resolved['episode_id'],
                'episode_name': resolved['episode_name'],
                'video_time': 0.0,
                'is_playing': is_playing,
            })
            payload.update({
                'movie_id': resolved['movie_id'],
                'movie_slug': resolved['movie_slug'],
                'movie_title': resolved['movie_title'],
                'movie_poster': resolved['movie_poster'],
                'episode_id': resolved['episode_id'],
                'episode_name': resolved['episode_name'],
                'video_time': 0.0,
                'is_playing': is_playing,
            })

        store.update_room_meta(self.room_code, updates)
        await self._broadcast(sanitize_no_stream_urls(payload))

    # --- 2. Ephemeral Chat (Rolling 50 Messages) ---
    async def _handle_chat_send(self, content: dict, meta: dict):
        muted, mod_info = await self._is_user_moderated_async(
            self.user.id, WatchUserModeration.ACTION_MUTE_CHAT
        )
        if muted:
            await self._send_error(
                'CHAT_MUTED',
                'Bạn đang bị khóa chat.',
                reason=(mod_info or {}).get('reason', ''),
            )
            return

        cfg = await self._get_cached_settings_async()
        slow_mode = int(meta.get('slow_mode', cfg.get('default_slow_mode_seconds', 2)))

        if not self._is_admin_user():
            # Anti-spam rate limiting: max 1 message / 1.5s (window=2s)
            allowed_fast, retry_fast = store.check_rate_limit('chat_fast', self.room_code, self.user.id, limit=1, window_seconds=2)
            if not allowed_fast:
                await self.send_json({
                    'type': 'CHAT_RATE_LIMITED',
                    'message': 'Bạn đang chat quá nhanh, chờ giây lát...',
                    'retry_after': retry_fast,
                })
                return

            # Anti-spam burst limiting: max 8 messages / 15s
            allowed_burst, retry_burst = store.check_rate_limit('chat_burst', self.room_code, self.user.id, limit=8, window_seconds=15)
            if not allowed_burst:
                await self.send_json({
                    'type': 'CHAT_RATE_LIMITED',
                    'message': 'Bạn gửi quá nhiều tin nhắn, vui lòng chờ giây lát...',
                    'retry_after': retry_burst,
                })
                return

            if slow_mode > 0:
                allowed, retry_after = store.check_rate_limit('chat_slow', self.room_code, self.user.id, 1, slow_mode)
                if not allowed:
                    await self._send_error('SLOW_MODE', f'Vui lòng đợi {retry_after}s trước khi gửi tin tiếp theo.', retry_after=retry_after)
                    return

        # Clean, strip HTML, collapse consecutive whitespace/newlines, cap to 200 chars
        raw_text = _strip_html(str(content.get('text') or ''))
        clean_text = re.sub(r'[\r\n\t]+', ' ', raw_text).strip()
        if not clean_text:
            await self._send_error('EMPTY_MESSAGE', 'Nội dung tin nhắn không được để trống.')
            return
        if len(clean_text) > MAX_CHAT_LENGTH:
            clean_text = clean_text[:MAX_CHAT_LENGTH]

        filtered_text = filter_banned_keywords(clean_text, cfg.get('banned_keywords_list') or [])
        msg = {
            'id': uuid.uuid4().hex,
            'user_id': int(self.user.id),
            'username': self.user.username,
            'avatar': _get_user_avatar(self.user),
            'text': filtered_text,
            'timestamp': now_ms(),
        }
        store.append_chat_message(self.room_code, msg, max_len=MAX_RECENT_CHAT)
        await self._broadcast({'type': 'CHAT_MESSAGE', 'message': msg})

    # --- 3. Voice WebRTC Signaling (Disabled) ---
    async def _handle_voice(self, event_type: str, content: dict, meta: dict):
        await self._send_error('VOICE_DISABLED', 'Tính năng thoại đã được tắt.')

    # --- 5. Fun Interactions ---
    async def _handle_fun(self, event_type: str, content: dict, meta: dict):
        cfg = await self._get_cached_settings_async()
        if not cfg.get('enable_fun_interactions', True):
            await self._send_error('FUN_DISABLED', 'Tính năng tương tác vui đang bị tắt trên hệ thống.')
            return

        if event_type == 'REACTION_BURST':
            allowed, retry = store.check_rate_limit('reaction', self.room_code, self.user.id, 3, 1)
            if not allowed:
                await self._send_error('RATE_LIMITED', 'Bạn thả biểu cảm quá nhanh.', retry_after=retry)
                return
            emoji = str(content.get('emoji') or '❤️')[:16]
            await self._broadcast({
                'type': 'REACTION_BURST',
                'user_id': int(self.user.id),
                'username': self.user.username,
                'emoji': emoji,
                'timestamp': now_ms(),
            })
            return

        if event_type == 'SOUNDBOARD_PLAY':
            allowed, retry = store.check_rate_limit('sfx', self.room_code, self.user.id, 1, 5)
            if not allowed:
                await self._send_error('RATE_LIMITED', 'Vui lòng đợi trước khi phát hiệu ứng âm thanh tiếp theo.', retry_after=retry)
                return
            sfx_id = str(content.get('sfx_id') or '').strip().lower()
            if not sfx_id or sfx_id not in ALLOWED_SFX_IDS or not SFX_ID_RE.match(sfx_id):
                await self._send_error('INVALID_SFX', 'Hiệu ứng âm thanh không hợp lệ.')
                return
            await self._broadcast({
                'type': 'SOUNDBOARD_PLAY',
                'user_id': int(self.user.id),
                'username': self.user.username,
                'sfx_id': sfx_id,
                'timestamp': now_ms(),
            })
            return

        if event_type == 'DANMAKU':
            muted, _ = await self._is_user_moderated_async(
                self.user.id, WatchUserModeration.ACTION_MUTE_CHAT
            )
            if muted:
                await self._send_error('CHAT_MUTED', 'Bạn đang bị khóa chat.')
                return
            allowed, retry = store.check_rate_limit('danmaku', self.room_code, self.user.id, 2, 3)
            if not allowed:
                await self._send_error('RATE_LIMITED', 'Gửi danmaku quá nhanh.', retry_after=retry)
                return
            text = _strip_html(str(content.get('text') or ''))[:MAX_DANMAKU_LENGTH]
            if not text:
                return
            filtered = filter_banned_keywords(text, cfg.get('banned_keywords_list') or [])
            await self._broadcast({
                'type': 'DANMAKU',
                'user_id': int(self.user.id),
                'username': self.user.username,
                'text': filtered,
                'color': _sanitize_color(content.get('color'), '#f97316'),
                'timestamp': now_ms(),
            })

    # --- 6. Host Room Management ---
    async def _handle_room_management(self, event_type: str, content: dict, meta: dict):
        if event_type == 'CLOSE_ROOM':
            if not (self._is_host(meta) or self._is_admin_user()):
                await self._send_error('FORBIDDEN', 'Chỉ chủ phòng mới có quyền đóng phòng.')
                return
            reason = str(content.get('reason') or 'Chủ phòng đã đóng phòng.')[:300]
            self._cancel_timer(self._host_transfer_tasks, self.room_code)
            self._cancel_timer(self._empty_room_tasks, self.room_code)
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    'type': 'wt.room_closed',
                    'payload': {
                        'type': 'ROOM_CLOSED',
                        'reason': reason,
                        'closed_by': int(self.user.id),
                    },
                },
            )
            store.destroy_room(self.room_code)
            return

        if event_type == 'GRANT_COHOST':
            if not self._is_host(meta):
                await self._send_error('FORBIDDEN', 'Chỉ chủ phòng mới có quyền cấp/gỡ đồng chủ phòng.')
                return
            try:
                target_id = int(content.get('target_user_id'))
            except (TypeError, ValueError):
                return
            grant = bool(content.get('grant', True))
            co_hosts = list(meta.get('co_host_ids') or [])
            if grant and target_id != int(meta['host_id']) and target_id not in co_hosts:
                co_hosts.append(target_id)
            elif not grant and target_id in co_hosts:
                co_hosts.remove(target_id)
            updated = store.update_room_meta(self.room_code, {'co_host_ids': co_hosts}) or meta
            await self._broadcast({'type': 'ROOM_UPDATED', 'room': sanitize_no_stream_urls(updated)})
            return

        if not self._is_host_or_cohost(meta):
            await self._send_error('FORBIDDEN', 'Chỉ chủ phòng hoặc đồng chủ phòng mới có quyền này.')
            return

        if event_type in ('KICK', 'BAN_FROM_ROOM'):
            try:
                target_id = int(content.get('target_user_id'))
            except (TypeError, ValueError):
                return
            if target_id == int(meta.get('host_id', 0)):
                await self._send_error('FORBIDDEN', 'Không thể kick/cấm chủ phòng.')
                return
            reason = str(content.get('reason') or '')[:200]
            if event_type == 'BAN_FROM_ROOM':
                banned = list(meta.get('banned_ids') or [])
                if target_id not in banned:
                    banned.append(target_id)
                store.update_room_meta(self.room_code, {'banned_ids': banned})
                await self._send_direct(target_id, {'type': 'BANNED', 'reason': reason})
                await self._broadcast({'type': 'MEMBER_BANNED', 'user_id': target_id, 'reason': reason})
            else:
                await self._send_direct(target_id, {'type': 'KICKED', 'reason': reason})
                await self._broadcast({'type': 'MEMBER_KICKED', 'user_id': target_id, 'reason': reason})
            return

        if event_type == 'ROOM_SETTINGS':
            updates: dict[str, Any] = {}
            if 'privacy' in content and content['privacy'] in ALLOWED_PRIVACY:
                updates['privacy'] = content['privacy']
            if 'whitelist_ids' in content and isinstance(content['whitelist_ids'], list):
                updates['whitelist_ids'] = [int(x) for x in content['whitelist_ids'] if str(x).isdigit()]
            if 'slow_mode' in content:
                try:
                    updates['slow_mode'] = max(1, min(120, int(content['slow_mode'])))
                except (TypeError, ValueError):
                    pass
            for bfield in ('allow_guest_voice',):
                if bfield in content:
                    updates[bfield] = bool(content[bfield])
            updated = store.update_room_meta(self.room_code, updates) or meta
            await self._broadcast({'type': 'ROOM_UPDATED', 'room': sanitize_no_stream_urls(updated)})

    # --- 7. Admin Live Commands ---
    async def _handle_admin_command(self, event_type: str, content: dict, meta: dict):
        if not self._is_admin_user():
            await self._send_error('FORBIDDEN_ADMIN', 'Chỉ quản trị viên mới có quyền thực thi lệnh này.')
            return

        if event_type == 'ADMIN_DELETE_MESSAGE':
            msg_id = str(content.get('message_id') or '').strip()
            if msg_id:
                store.delete_message(self.room_code, msg_id)
                await self._broadcast({'type': 'ADMIN_DELETE_MESSAGE', 'message_id': msg_id})
            return

        if event_type == 'ADMIN_SYSTEM_NOTICE':
            message = str(content.get('message') or '').strip()[:500]
            if message:
                await self._broadcast({
                    'type': 'ADMIN_SYSTEM_NOTICE',
                    'message': message,
                    'timestamp': now_ms(),
                })
            return

        if event_type == 'ADMIN_FORCE_CLOSE_ROOM':
            reason = str(content.get('reason') or 'Phòng đã bị đóng bởi quản trị viên.')[:300]
            self.cancel_room_timers(self.room_code)
            await self._broadcast({'type': 'ADMIN_FORCE_CLOSE_ROOM', 'reason': reason})
            store.delete_room(self.room_code)
            return

        if event_type == 'ADMIN_MUTE_USER':
            try:
                target_id = int(content.get('target_user_id'))
            except (TypeError, ValueError):
                return
            action_type = str(content.get('action_type') or WatchUserModeration.ACTION_MUTE_CHAT)
            if action_type not in (
                WatchUserModeration.ACTION_MUTE_CHAT,
                WatchUserModeration.ACTION_MUTE_VOICE,
                WatchUserModeration.ACTION_BAN_ROOM,
            ):
                return
            reason = str(content.get('reason') or '')[:300]
            await database_sync_to_async(apply_moderation)(
                target_id, action_type, reason, None, self.user.id
            )
            return

        if event_type == 'ADMIN_TOGGLE_ROOM_FEATURE':
            updates = {}
            for field in ('allow_guest_voice',):
                if field in content:
                    updates[field] = bool(content[field])
            if updates:
                updated = store.update_room_meta(self.room_code, updates) or meta
                await self._broadcast({
                    'type': 'ADMIN_TOGGLE_ROOM_FEATURE',
                    'room': sanitize_no_stream_urls(updated),
                })

    # --- Channel Layer Event Handlers ---
    async def wt_room_closed(self, event: dict):
        payload = event.get('payload') or {
            'type': 'ROOM_CLOSED',
            'reason': event.get('reason', 'Chủ phòng đã đóng phòng.'),
            'closed_by': event.get('closed_by'),
        }
        await self.send_json(payload)
        await self.close(code=4009)

    async def wt_broadcast(self, event: dict):
        payload = event.get('payload') or {}
        await self.send_json(payload)
        ev_type = payload.get('type')
        if ev_type == 'ADMIN_FORCE_CLOSE_ROOM':
            await self.close(code=4010)
        elif ev_type == 'ROOM_CLOSED':
            await self.close(code=4009)
        elif ev_type == 'ADMIN_MUTE_USER':
            if (
                not self.is_admin_spy
                and payload.get('active')
                and int(payload.get('user_id', -1)) == int(self.user.id)
                and payload.get('action_type') == WatchUserModeration.ACTION_BAN_ROOM
            ):
                await self.close(code=4003)

    async def wt_direct(self, event: dict):
        payload = event.get('payload') or {}
        ev_type = payload.get('type')
        if ev_type == 'FORCE_DISCONNECT':
            await self.send_json(payload)
            await self.close(code=4003)
            return

        target_room = str(event.get('room_code', '')).upper()
        if target_room and target_room != self.room_code:
            return

        await self.send_json(payload)
        if ev_type in ('KICKED', 'BANNED') and not self.is_admin_spy:
            await self.close(code=4003)
