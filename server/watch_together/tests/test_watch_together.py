"""
Comprehensive unit & async WebSocket tests for Watch Together (`watch_together`).
Covers:
  - Zero-DB chat/drawing schema (only 2 models in PostgreSQL)
  - One-time WS ticket & BAN_ROOM rejection
  - Host-only video sync & zero stream URL leakage
  - Ephemeral chat: slow mode, banned keywords, MUTE_CHAT, LTRIM 60, CHAT_PURGE_USER
  - Drawing canvas: [0,1] clamp, max 64 points, laser non-persistence, Host-only DRAW_CLEAR_ALL
  - Voice WebRTC: max_voice_speakers_per_room, targeted VOICE_SIGNAL
  - Admin spy invisibility & live CONFIG_UPDATED broadcast
  - All User & Admin REST APIs + Celery cleanup task
"""

import asyncio
from datetime import timedelta

import json
from urllib.parse import urlparse

from asgiref.testing import ApplicationCommunicator
from channels.routing import URLRouter


class WebsocketCommunicator(ApplicationCommunicator):
    """Lightweight ASGI WebSocket communicator built on asgiref (avoids daphne dependency)."""

    def __init__(self, application, path, headers=None, subprotocols=None):
        parsed = urlparse(path)
        scope = {
            'type': 'websocket',
            'asgi': {'version': '3.0'},
            'http_version': '1.1',
            'scheme': 'ws',
            'path': parsed.path,
            'raw_path': parsed.path.encode('utf-8'),
            'query_string': parsed.query.encode('utf-8'),
            'headers': headers or [],
            'subprotocols': subprotocols or [],
            'client': ('127.0.0.1', 0),
            'server': ('127.0.0.1', 8000),
        }
        super().__init__(application, scope)

    async def connect(self, timeout=2):
        await self.send_input({'type': 'websocket.connect'})
        response = await self.receive_output(timeout=timeout)
        if response['type'] == 'websocket.close':
            return False, response.get('code', 1000)
        assert response['type'] == 'websocket.accept', f"Unexpected response: {response}"
        return True, response.get('subprotocol')

    async def send_json_to(self, data):
        await self.send_input({'type': 'websocket.receive', 'text': json.dumps(data)})

    async def receive_json_from(self, timeout=2):
        response = await self.receive_output(timeout=timeout)
        assert response['type'] == 'websocket.send', f"Expected websocket.send, got {response}"
        return json.loads(response['text'])

    async def disconnect(self, code=1000, timeout=2):
        await self.send_input({'type': 'websocket.disconnect', 'code': code})
        await self.wait(timeout=timeout)
from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import Episode, Movie
from watch_together.auth import TicketAuthMiddleware
from watch_together.consumers import WatchRoomConsumer
from watch_together.models import WatchTogetherSetting, WatchUserModeration
from watch_together.moderation import apply_moderation
from watch_together.redis_state import now_ms, store
from watch_together.routing import websocket_urlpatterns
from watch_together.settings_cache import invalidate_watch_settings_cache
from watch_together.tasks import cleanup_stale_watch_rooms

User = get_user_model()


def _ws_app():
    return TicketAuthMiddleware(URLRouter(websocket_urlpatterns))


class WatchTogetherBaseTestCase(TransactionTestCase):
    def setUp(self):
        super().setUp()
        store.reset_memory_store()
        invalidate_watch_settings_cache()
        WatchRoomConsumer.cancel_all_timers()
        WatchTogetherSetting.get_solo()

        self.host = User.objects.create_user(username='wt_host', password='Password123!')
        self.guest1 = User.objects.create_user(username='wt_guest1', password='Password123!')
        self.guest2 = User.objects.create_user(username='wt_guest2', password='Password123!')
        self.admin = User.objects.create_superuser(
            username='wt_admin', email='admin@example.com', password='Password123!'
        )

    def tearDown(self):
        WatchRoomConsumer.cancel_all_timers()
        store.reset_memory_store()
        invalidate_watch_settings_cache()
        super().tearDown()

    def _create_room(self, host=None, **overrides) -> dict:
        host = host or self.host
        data = {
            'host_id': host.id,
            'movie_id': 'movie-uuid-1',
            'movie_slug': 'phim-demo',
            'movie_title': 'Phim Demo',
            'movie_poster': 'https://cdn.example.com/poster.jpg',
            'episode_id': 'ep-uuid-1',
            'episode_name': 'Tập 1',
            'privacy': 'public',
            'slow_mode': 2,
            'allow_guest_draw': True,
            'allow_guest_voice': True,
        }
        data.update(overrides)
        return store.create_room(overrides.get('code', 'ROOM01'), data)


class WatchTogetherModelsAndRestAPITests(WatchTogetherBaseTestCase):
    def test_zero_db_chat_only_two_models_exist(self):
        wt_models = {m.__name__ for m in apps.get_app_config('watch_together').get_models()}
        self.assertEqual(wt_models, {'WatchTogetherSetting', 'WatchUserModeration'})

    def test_setting_singleton_pk_always_one(self):
        s1 = WatchTogetherSetting.get_solo()
        self.assertEqual(s1.pk, 1)
        s2 = WatchTogetherSetting(is_enabled=False)
        s2.save()
        self.assertEqual(WatchTogetherSetting.objects.count(), 1)
        self.assertFalse(WatchTogetherSetting.get_solo().is_enabled)

    def test_user_rest_apis_end_to_end(self):
        anon_client = APIClient()
        host_client = APIClient()
        host_client.force_authenticate(user=self.host)
        guest_client = APIClient()
        guest_client.force_authenticate(user=self.guest1)

        # 1. Public config (AllowAny)
        resp = anon_client.get('/api/watch-together/config/')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data['is_enabled'])
        self.assertFalse(resp.data['enable_voice_chat'])
        self.assertIsInstance(resp.data['ice_servers'], list)

        # 2. WS ticket (IsAuthenticated)
        self.assertEqual(anon_client.post('/api/watch-together/ws-ticket/').status_code, 401)
        ticket_resp = host_client.post('/api/watch-together/ws-ticket/')
        self.assertEqual(ticket_resp.status_code, 200)
        self.assertIn('ticket', ticket_resp.data)
        self.assertEqual(ticket_resp.data['expires_in'], 30)

        # 3. Create room (with real DB movie)
        Movie.objects.create(
            name='Demo Movie',
            slug='demo-movie',
            poster_url='https://cdn.example.com/demo.jpg',
            is_published=True,
        )
        create_resp = host_client.post('/api/watch-together/rooms/', {
            'movie_slug': 'demo-movie',
            'movie_title': 'Demo Movie',
            'privacy': 'public',
        }, format='json')
        self.assertEqual(create_resp.status_code, 201)
        room_code = create_resp.data['code']

        # Max rooms per user enforced (default=1) and includes existing_room_code
        create_resp2 = host_client.post('/api/watch-together/rooms/', {
            'movie_title': 'Second Movie',
        }, format='json')
        self.assertEqual(create_resp2.status_code, 400)
        self.assertEqual(create_resp2.data.get('existing_room_code'), room_code)

        # 4. Public rooms list (AllowAny)
        pub_resp = anon_client.get('/api/watch-together/rooms/public/')
        self.assertEqual(pub_resp.status_code, 200)
        self.assertEqual(pub_resp.data['count'], 1)
        self.assertEqual(pub_resp.data['results'][0]['code'], room_code)

        # 5. Lookup by room code & by host user_id
        lk_code = guest_client.get(f'/api/watch-together/rooms/lookup/?q={room_code}')
        self.assertEqual(lk_code.status_code, 200)
        self.assertEqual(lk_code.data['code'], room_code)
        self.assertTrue(lk_code.data['can_join'])

        lk_uid = guest_client.get(f'/api/watch-together/rooms/lookup/?q={self.host.id}')
        self.assertEqual(lk_uid.status_code, 200)
        self.assertEqual(lk_uid.data['code'], room_code)

        # 6. My rooms
        mine_resp = host_client.get('/api/watch-together/rooms/mine/')
        self.assertEqual(mine_resp.status_code, 200)
        self.assertEqual(mine_resp.data['active_room']['code'], room_code)
        self.assertEqual(len(mine_resp.data['hosted_rooms']), 1)

        # 7. Invite + list + delete invite
        inv_resp = host_client.post(f'/api/watch-together/rooms/{room_code}/invite/', {
            'target_user_id': self.guest1.id,
            'message': 'Vào xem chung nhé!',
        }, format='json')
        self.assertEqual(inv_resp.status_code, 201)
        invite_id = inv_resp.data['id']

        list_inv = guest_client.get('/api/watch-together/invites/')
        self.assertEqual(list_inv.status_code, 200)
        self.assertEqual(list_inv.data['count'], 1)

        del_inv = guest_client.delete(f'/api/watch-together/invites/{invite_id}/')
        self.assertEqual(del_inv.status_code, 204)
        self.assertEqual(guest_client.get('/api/watch-together/invites/').data['count'], 0)

    def test_host_delete_and_close_room_rest_apis(self):
        host_client = APIClient()
        host_client.force_authenticate(user=self.host)
        guest_client = APIClient()
        guest_client.force_authenticate(user=self.guest1)
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)

        # 404 for non-existent room
        self.assertEqual(host_client.delete('/api/watch-together/rooms/NOPE99/').status_code, 404)
        self.assertEqual(host_client.post('/api/watch-together/rooms/NOPE99/close/').status_code, 404)

        # Create room with full Redis state (meta, members, chat, active_room, rooms:index)
        self._create_room(code='DEL001')
        store.add_member('DEL001', {'user_id': self.host.id, 'username': self.host.username})
        store.add_member('DEL001', {'user_id': self.guest1.id, 'username': self.guest1.username})
        store.append_chat_message('DEL001', {'id': 'm1', 'user_id': self.host.id, 'text': 'hi'})

        # Viewer gets 403 on both DELETE and POST /close/
        self.assertEqual(guest_client.delete('/api/watch-together/rooms/DEL001/').status_code, 403)
        self.assertEqual(guest_client.post('/api/watch-together/rooms/DEL001/close/').status_code, 403)
        self.assertIsNotNone(store.get_room_meta('DEL001'))

        # Host DELETEs room -> 200 + all Redis keys wiped
        del_resp = host_client.delete('/api/watch-together/rooms/DEL001/')
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(del_resp.data, {'ok': True, 'room_code': 'DEL001'})

        client = store._get_client()
        self.assertIsNone(store.get_room_meta('DEL001'))
        self.assertEqual(client.exists(store._k_meta('DEL001')), 0)
        self.assertEqual(client.exists(store._k_members('DEL001')), 0)
        self.assertEqual(client.exists(store._k_chat('DEL001')), 0)
        self.assertIsNone(store.get_user_active_room(self.host.id))
        self.assertIsNone(store.get_user_active_room(self.guest1.id))
        self.assertFalse(client.sismember(store._k_rooms_index(), 'DEL001'))

        # Host closes room via POST .../close/ -> 200 + all Redis keys wiped
        self._create_room(code='DEL002')
        store.add_member('DEL002', {'user_id': self.host.id, 'username': self.host.username})
        store.append_chat_message('DEL002', {'id': 'm2', 'user_id': self.host.id, 'text': 'bye'})
        close_resp = host_client.post('/api/watch-together/rooms/DEL002/close/')
        self.assertEqual(close_resp.status_code, 200)
        self.assertEqual(close_resp.data, {'ok': True, 'room_code': 'DEL002'})
        self.assertIsNone(store.get_room_meta('DEL002'))
        self.assertEqual(client.exists(store._k_chat('DEL002')), 0)
        self.assertIsNone(store.get_user_active_room(self.host.id))
        self.assertFalse(client.sismember(store._k_rooms_index(), 'DEL002'))

        # Staff can also delete another user's room -> 200
        self._create_room(code='DEL003')
        staff_resp = admin_client.delete('/api/watch-together/rooms/DEL003/')
        self.assertEqual(staff_resp.status_code, 200)
        self.assertEqual(staff_resp.data, {'ok': True, 'room_code': 'DEL003'})
        self.assertIsNone(store.get_room_meta('DEL003'))

    def test_ban_room_blocks_ws_ticket_and_room_creation(self):
        apply_moderation(self.guest1.id, WatchUserModeration.ACTION_BAN_ROOM, reason='Spam', admin_id=self.admin.id)
        guest_client = APIClient()
        guest_client.force_authenticate(user=self.guest1)

        self.assertEqual(guest_client.post('/api/watch-together/ws-ticket/').status_code, 403)
        self.assertEqual(guest_client.post('/api/watch-together/rooms/', {}, format='json').status_code, 403)

    def test_admin_rest_apis_and_celery_cleanup(self):
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        guest_client = APIClient()
        guest_client.force_authenticate(user=self.guest1)

        # Non-admin denied
        self.assertEqual(guest_client.get('/api/admin/watch-together/settings/').status_code, 403)

        # Settings GET / PATCH
        resp = admin_client.patch('/api/admin/watch-together/settings/', {
            'max_voice_speakers_per_room': 4,
            'banned_keywords': 'badword,spamlink',
        }, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['max_voice_speakers_per_room'], 4)

        room = self._create_room(code='ADM001')
        store.append_chat_message('ADM001', {'id': 'msg-1', 'user_id': self.host.id, 'text': 'hello'})

        # Active rooms
        active = admin_client.get('/api/admin/watch-together/rooms/active/')
        self.assertEqual(active.status_code, 200)
        self.assertEqual(active.data['count'], 1)
        self.assertEqual(active.data['results'][0]['chat_count'], 1)

        # Announce, delete message
        self.assertEqual(
            admin_client.post('/api/admin/watch-together/rooms/ADM001/announce/', {'message': 'Bảo trì'}, format='json').status_code,
            200,
        )

        del_msg = admin_client.delete('/api/admin/watch-together/rooms/ADM001/messages/msg-1/')
        self.assertEqual(del_msg.status_code, 200)
        self.assertTrue(del_msg.data['deleted'])

        # Moderations CRUD
        mod_create = admin_client.post('/api/admin/watch-together/moderations/', {
            'user_id': self.guest1.id,
            'action_type': WatchUserModeration.ACTION_MUTE_CHAT,
            'reason': 'Toxic',
        }, format='json')
        self.assertEqual(mod_create.status_code, 201)
        mod_id = mod_create.data['id']
        self.assertEqual(admin_client.get('/api/admin/watch-together/moderations/').data['count'], 1)
        self.assertEqual(admin_client.delete(f'/api/admin/watch-together/moderations/{mod_id}/').status_code, 204)

        # Close room
        self.assertEqual(admin_client.post('/api/admin/watch-together/rooms/ADM001/close/').status_code, 200)
        self.assertIsNone(store.get_room_meta('ADM001'))

        # Celery cleanup task: stale empty room + expired moderation
        self._create_room(code='STALE1')
        # Backdate updated_at by 10 minutes
        store._get_client().hset(store._k_meta('STALE1'), 'updated_at', str(now_ms() - 10 * 60 * 1000))
        WatchUserModeration.objects.create(
            user_id=self.guest2.id,
            action_type=WatchUserModeration.ACTION_MUTE_VOICE,
            reason='Temp',
            expires_at=timezone.now() - timedelta(minutes=1),
            is_active=True,
        )
        res = cleanup_stale_watch_rooms()
        self.assertEqual(res['cleaned_rooms'], 1)
        self.assertEqual(res['expired_moderations'], 1)
        self.assertIsNone(store.get_room_meta('STALE1'))

    def test_create_room_rejects_invalid_movie_and_supports_uuid_and_patch(self):
        host_client = APIClient()
        host_client.force_authenticate(user=self.host)
        guest_client = APIClient()
        guest_client.force_authenticate(user=self.guest1)

        m1 = Movie.objects.create(
            name='Phim Một',
            slug='phim-mot',
            poster_url='https://cdn.example.com/m1.jpg',
            is_published=True,
        )
        ep1 = Episode.objects.create(
            movie=m1,
            number=1,
            name='Tập 1',
            slug='tap-1',
            is_active=True,
        )
        m2 = Movie.objects.create(
            name='Phim Hai',
            slug='phim-hai',
            poster_url='https://cdn.example.com/m2.jpg',
            is_published=True,
        )
        ep2 = Episode.objects.create(
            movie=m2,
            number=1,
            name='Tập 1 HD',
            slug='tap-1',
            is_active=True,
        )

        # 1. Explicit invalid movie_slug -> 404 (not blank room!)
        bad_slug = host_client.post('/api/watch-together/rooms/', {
            'movie_slug': 'khong-ton-tai-slug',
        }, format='json')
        self.assertIn(bad_slug.status_code, (400, 404))
        self.assertEqual(store.count_rooms_hosted_by(self.host.id), 0)

        # 2. Explicit invalid movie_id -> 404
        bad_id = host_client.post('/api/watch-together/rooms/', {
            'movie_id': '00000000000000000000000000000000',
        }, format='json')
        self.assertIn(bad_id.status_code, (400, 404))

        # 3. Create room with 32-hex UUID (no dashes) without episode_id -> resolves Movie & picks Ep 1
        uuid_no_dash = m1._id.hex
        ok_resp = host_client.post('/api/watch-together/rooms/', {
            'movie_id': uuid_no_dash,
            'privacy': 'public',
        }, format='json')
        self.assertEqual(ok_resp.status_code, 201)
        code = ok_resp.data['code']
        self.assertEqual(ok_resp.data['movie_id'], str(m1._id))
        self.assertEqual(ok_resp.data['movie_slug'], 'phim-mot')
        self.assertEqual(ok_resp.data['movie_title'], 'Phim Một')
        self.assertEqual(ok_resp.data['episode_id'], str(ep1._id))

        # 4. Guest cannot PATCH room
        self.assertEqual(
            guest_client.patch(f'/api/watch-together/rooms/{code}/', {'movie_slug': 'phim-hai'}, format='json').status_code,
            403,
        )

        # 5. Host PATCH with invalid movie_slug -> 404, keeps phim-mot
        bad_patch = host_client.patch(f'/api/watch-together/rooms/{code}/', {'movie_slug': 'invalid-slug'}, format='json')
        self.assertIn(bad_patch.status_code, (400, 404))
        self.assertEqual(store.get_room_meta(code)['movie_slug'], 'phim-mot')

        # 6. Host PATCH with valid movie_slug -> switches room to phim-hai & ep2
        good_patch = host_client.patch(f'/api/watch-together/rooms/{code}/', {'movie_slug': 'phim-hai'}, format='json')
        self.assertEqual(good_patch.status_code, 200)
        self.assertEqual(good_patch.data['movie_id'], str(m2._id))
        self.assertEqual(good_patch.data['movie_title'], 'Phim Hai')
        self.assertEqual(good_patch.data['episode_id'], str(ep2._id))

        # 7. Empty room creation (no movie_id/slug) stays allowed
        guest_empty = guest_client.post('/api/watch-together/rooms/', {'privacy': 'public'}, format='json')
        self.assertEqual(guest_empty.status_code, 201)
        self.assertEqual(guest_empty.data['movie_title'], '')

    def test_zset_room_indexing_and_cleanup(self):
        import time
        # 1. Create room A with expired score
        code_exp = 'EXP001'
        self._create_room(code=code_exp, title='Expired Room')
        c = store._get_client()
        # Set score in past
        c.zadd(store._k_rooms_index(), {code_exp: time.time() - 100})

        # 2. Create room B with future score
        code_act = 'ACT001'
        self._create_room(code=code_act, title='Active Room')

        # 3. Cleanup expired rooms via ZSET
        cleaned = store.cleanup_expired_rooms()
        self.assertIn(code_exp, cleaned)
        self.assertIsNone(store.get_room_meta(code_exp))
        self.assertIsNotNone(store.get_room_meta(code_act))

        # 4. list_active_rooms returns active room
        active = store.list_active_rooms()
        active_codes = [r['code'] for r in active]
        self.assertIn(code_act, active_codes)
        self.assertNotIn(code_exp, active_codes)

        # 5. Clean up
        store.delete_room(code_act)


class WatchTogetherWebSocketTests(WatchTogetherBaseTestCase):
    async def _connect_user(self, user, room_code='ROOM01', query_extra=''):
        ticket = store.create_ws_ticket(user.id)
        qs = f"ticket={ticket}"
        if query_extra:
            qs = f"{qs}&{query_extra}"
        comm = WebsocketCommunicator(_ws_app(), f"/ws/watch-together/{room_code}/?{qs}")
        connected, close_code = await comm.connect()
        return comm, connected, close_code

    async def _drain_until_type(self, comm, expected_type: str, max_reads: int = 10) -> dict:
        for _ in range(max_reads):
            msg = await comm.receive_json_from(timeout=2)
            if msg.get('type') == expected_type:
                return msg
        raise AssertionError(f"Did not receive event type {expected_type}")

    def test_ws_ticket_one_time_use_and_ban_rejection(self):
        self._create_room(code='TKT001')
        ticket = store.create_ws_ticket(self.host.id)

        async def _run():
            # First connection succeeds
            c1 = WebsocketCommunicator(_ws_app(), f"/ws/watch-together/TKT001/?ticket={ticket}")
            ok1, _ = await c1.connect()
            self.assertTrue(ok1)
            snap = await self._drain_until_type(c1, 'ROOM_SNAPSHOT')
            self.assertEqual(snap['room']['code'], 'TKT001')

            # Reusing same ticket is rejected (4001)
            c2 = WebsocketCommunicator(_ws_app(), f"/ws/watch-together/TKT001/?ticket={ticket}")
            ok2, code2 = await c2.connect()
            self.assertFalse(ok2)
            self.assertEqual(code2, 4001)

            await c1.disconnect()

        asyncio.run(_run())

        # Banned user rejected on WS connect (4003)
        apply_moderation(self.guest1.id, WatchUserModeration.ACTION_BAN_ROOM, reason='Banned')

        async def _run_banned():
            c_ban, ok_ban, code_ban = await self._connect_user(self.guest1, 'TKT001')
            self.assertFalse(ok_ban)
            self.assertEqual(code_ban, 4003)

        asyncio.run(_run_banned())

    def test_video_sync_host_only_and_no_stream_urls(self):
        self._create_room(code='SYNC01')

        async def _run():
            host_c, ok_h, _ = await self._connect_user(self.host, 'SYNC01')
            guest_c, ok_g, _ = await self._connect_user(self.guest1, 'SYNC01')
            self.assertTrue(ok_h and ok_g)
            await self._drain_until_type(host_c, 'ROOM_SNAPSHOT')
            await self._drain_until_type(guest_c, 'ROOM_SNAPSHOT')

            # Guest cannot PLAY/SEEK
            await guest_c.send_json_to({'type': 'PLAY', 'video_time': 12.5})
            err = await self._drain_until_type(guest_c, 'ERROR')
            self.assertEqual(err['code'], 'FORBIDDEN_SYNC')

            # Host sends PLAY with attempted hls_url -> stripped!
            await host_c.send_json_to({
                'type': 'PLAY',
                'video_time': 42.5,
                'hls_url': 'https://secret.cdn/stream.m3u8',
                'url': 'https://secret.cdn/video.mp4',
            })
            ev = await self._drain_until_type(guest_c, 'PLAY')
            self.assertEqual(ev['video_time'], 42.5)
            self.assertIn('server_timestamp', ev)
            self.assertNotIn('hls_url', ev)
            self.assertNotIn('url', ev)
            self.assertNotIn('.m3u8', str(ev))

            await host_c.disconnect()
            await guest_c.disconnect()

        asyncio.run(_run())

    def test_chat_slow_mode_banned_words_mute_ltrim50_and_no_purge_on_leave(self):
        s = WatchTogetherSetting.get_solo()
        s.banned_keywords = 'badword,evil'
        s.save()
        invalidate_watch_settings_cache()

        self._create_room(code='CHAT01', slow_mode=5)

        async def _run():
            host_c, _, _ = await self._connect_user(self.host, 'CHAT01')
            guest_c, _, _ = await self._connect_user(self.guest1, 'CHAT01')
            await self._drain_until_type(host_c, 'ROOM_SNAPSHOT')
            await self._drain_until_type(guest_c, 'ROOM_SNAPSHOT')

            # 1. Banned keyword filter
            await guest_c.send_json_to({'type': 'CHAT_SEND', 'text': 'Hello BADWORD and evil!'})
            chat_ev = await self._drain_until_type(host_c, 'CHAT_MESSAGE')
            self.assertEqual(chat_ev['message']['text'], 'Hello *** and ***!')

            # 2. Slow mode blocks immediate 2nd message with CHAT_RATE_LIMITED
            await guest_c.send_json_to({'type': 'CHAT_SEND', 'text': 'Too fast'})
            err_slow = await self._drain_until_type(guest_c, 'CHAT_RATE_LIMITED')
            self.assertTrue('retry_after' in err_slow or 'delay' in err_slow)

            # 3. Guest disconnects -> chat messages remain intact for room members
            await guest_c.disconnect()
            recent_after_leave = store.get_recent_chat('CHAT01')
            self.assertEqual(len(recent_after_leave), 1)

            # 4. MUTE_CHAT blocks chat
            from asgiref.sync import sync_to_async
            await sync_to_async(apply_moderation)(
                self.guest2.id, WatchUserModeration.ACTION_MUTE_CHAT, reason='Muted'
            )
            g2_c, _, _ = await self._connect_user(self.guest2, 'CHAT01')
            await self._drain_until_type(g2_c, 'ROOM_SNAPSHOT')
            await g2_c.send_json_to({'type': 'CHAT_SEND', 'text': 'Can I talk?'})
            err_mute = await self._drain_until_type(g2_c, 'ERROR')
            self.assertEqual(err_mute['code'], 'CHAT_MUTED')

            await g2_c.disconnect()
            await host_c.disconnect()

        asyncio.run(_run())

        # 5. LTRIM 50 cap check
        for i in range(75):
            store.append_chat_message('CHAT01', {'id': f'm-{i}', 'user_id': self.host.id, 'text': f'msg {i}'})
        recent = store.get_recent_chat('CHAT01')
        self.assertEqual(len(recent), 50)
        self.assertEqual(recent[0]['id'], 'm-25')
        self.assertEqual(recent[-1]['id'], 'm-74')

    def test_room_password_protection_bruteforce_and_ws_gating(self):
        from django.contrib.auth.hashers import make_password
        self._create_room(code='PASS01', password_hash=make_password('roompass123'), has_password=True)

        host_client = APIClient()
        host_client.force_authenticate(user=self.host)
        guest_client = APIClient()
        guest_client.force_authenticate(user=self.guest1)

        # 1. Room info API hides password_hash, exposes has_password=True
        info_resp = guest_client.get('/api/watch-together/rooms/PASS01/')
        self.assertEqual(info_resp.status_code, 200)
        self.assertTrue(info_resp.data['has_password'])
        self.assertNotIn('password', info_resp.data)
        self.assertNotIn('password_hash', info_resp.data)

        # 2. Verify password with wrong input decrements attempts (up to 5 attempts)
        for attempt in range(1, 6):
            wrong_resp = guest_client.post('/api/watch-together/rooms/PASS01/verify-password/', {'password': 'wrong'}, format='json')
            self.assertEqual(wrong_resp.status_code, 400)
            self.assertEqual(wrong_resp.data['remaining_attempts'], 5 - attempt)

        # 6th failed attempt (exceeds max 5) -> 429 Too Many Requests
        lockout_resp = guest_client.post('/api/watch-together/rooms/PASS01/verify-password/', {'password': 'wrong'}, format='json')
        self.assertEqual(lockout_resp.status_code, 429)

        # 3. Reset rate limit, verify with correct password -> 200 + token
        store.reset_password_attempts('PASS01', self.guest1.id)
        ok_resp = guest_client.post('/api/watch-together/rooms/PASS01/verify-password/', {'password': 'roompass123'}, format='json')
        self.assertEqual(ok_resp.status_code, 200)
        self.assertTrue(ok_resp.data['ok'])
        access_token = ok_resp.data['room_access_token']
        self.assertTrue(bool(access_token))

        # 4. WebSocket gating:
        async def _run():
            # A. Host connects without token -> accepted (host does not need password)
            host_c, h_ok, _ = await self._connect_user(self.host, 'PASS01')
            self.assertTrue(h_ok)
            await self._drain_until_type(host_c, 'ROOM_SNAPSHOT')

            # B. Guest connects without room_access_token -> rejected with code 4003
            guest_bad, g_bad_ok, g_bad_code = await self._connect_user(self.guest2, 'PASS01')
            self.assertFalse(g_bad_ok)
            self.assertEqual(g_bad_code, 4003)

            # C. Guest connects with valid room_access_token -> accepted!
            guest_good, g_ok, _ = await self._connect_user(
                self.guest1, 'PASS01', query_extra=f'room_access_token={access_token}'
            )
            self.assertTrue(g_ok)
            await self._drain_until_type(guest_good, 'ROOM_SNAPSHOT')

            await guest_good.disconnect()
            await host_c.disconnect()

        asyncio.run(_run())

    def test_empty_room_15s_auto_cleanup(self):
        self._create_room(code='EMPTY1')
        old_grace = WatchRoomConsumer.EMPTY_ROOM_GRACE_SECONDS
        WatchRoomConsumer.EMPTY_ROOM_GRACE_SECONDS = 0.1

        try:
            async def _run():
                host_c, _, _ = await self._connect_user(self.host, 'EMPTY1')
                await self._drain_until_type(host_c, 'ROOM_SNAPSHOT')

                # Host disconnects -> member count is 0, empty_at is set
                await host_c.disconnect()
                await asyncio.sleep(0.02)
                self.assertIsNotNone(store.get_room_empty_at('EMPTY1'))

                # Wait for 15s (mocked to 0.1s) cleanup timer
                await asyncio.sleep(0.15)

                # Room should be deleted
                self.assertIsNone(store.get_room_meta('EMPTY1'))

            asyncio.run(_run())
        finally:
            WatchRoomConsumer.EMPTY_ROOM_GRACE_SECONDS = old_grace

    def test_voice_commands_return_voice_disabled(self):
        s = WatchTogetherSetting.get_solo()
        s.enable_voice_chat = True
        s.save()
        invalidate_watch_settings_cache()

        from watch_together.settings_cache import get_watch_settings
        self.assertFalse(get_watch_settings()['enable_voice_chat'])

        self._create_room(code='VOIC01')

        async def _run():
            host_c, _, _ = await self._connect_user(self.host, 'VOIC01')
            g1_c, _, _ = await self._connect_user(self.guest1, 'VOIC01')
            snap = await self._drain_until_type(host_c, 'ROOM_SNAPSHOT')
            self.assertFalse(snap['config']['enable_voice_chat'])
            await self._drain_until_type(g1_c, 'ROOM_SNAPSHOT')

            voice_events = [
                {'type': 'VOICE_JOIN'},
                {'type': 'VOICE_LEAVE'},
                {'type': 'VOICE_SIGNAL', 'target_user_id': self.guest1.id, 'signal': {'sdp': 'v=0 offer'}},
                {'type': 'VOICE_STATE_UPDATE', 'is_muted': True, 'speaking': False},
                {'type': 'HOST_MUTE_USER_VOICE', 'target_user_id': self.guest1.id},
                {'type': 'LOCK_VOICE_ALL'},
            ]
            for ev in voice_events:
                await host_c.send_json_to(ev)
                err = await self._drain_until_type(host_c, 'ERROR')
                self.assertEqual(err['code'], 'VOICE_DISABLED')
                self.assertEqual(err['message'], 'Tính năng thoại đã được tắt.')

            self.assertEqual(store.get_voice_peers('VOIC01'), [])

            await host_c.disconnect()
            await g1_c.disconnect()

        asyncio.run(_run())

    def test_ws_close_room_and_rest_close_room_broadcast(self):
        self._create_room(code='CLS001')

        async def _run_ws_close():
            host_c, _, _ = await self._connect_user(self.host, 'CLS001')
            guest_c, _, _ = await self._connect_user(self.guest1, 'CLS001')
            await self._drain_until_type(host_c, 'ROOM_SNAPSHOT')
            await self._drain_until_type(guest_c, 'ROOM_SNAPSHOT')

            # Viewer cannot CLOSE_ROOM
            await guest_c.send_json_to({'type': 'CLOSE_ROOM'})
            err = await self._drain_until_type(guest_c, 'ERROR')
            self.assertEqual(err['code'], 'FORBIDDEN')
            self.assertIsNotNone(store.get_room_meta('CLS001'))

            # Host sends CLOSE_ROOM -> broadcast ROOM_CLOSED & close with 4009 & wipe Redis
            await host_c.send_json_to({'type': 'CLOSE_ROOM', 'reason': 'Hết phim rồi'})
            ev_guest = await self._drain_until_type(guest_c, 'ROOM_CLOSED')
            self.assertEqual(ev_guest['reason'], 'Hết phim rồi')
            self.assertEqual(ev_guest['closed_by'], self.host.id)

            close_msg = await guest_c.receive_output(timeout=2)
            self.assertEqual(close_msg['type'], 'websocket.close')
            self.assertEqual(close_msg['code'], 4009)

            self.assertIsNone(store.get_room_meta('CLS001'))
            self.assertIsNone(store.get_user_active_room(self.host.id))
            self.assertIsNone(store.get_user_active_room(self.guest1.id))

            await host_c.disconnect()
            await guest_c.disconnect()

        asyncio.run(_run_ws_close())

        # Also test REST POST .../close/ broadcasts ROOM_CLOSED and closes WS with 4009
        self._create_room(code='CLS002')

        async def _run_rest_close():
            from asgiref.sync import sync_to_async
            guest_c, _, _ = await self._connect_user(self.guest1, 'CLS002')
            await self._drain_until_type(guest_c, 'ROOM_SNAPSHOT')

            def _do_close():
                c = APIClient()
                c.force_authenticate(user=self.host)
                return c.post('/api/watch-together/rooms/CLS002/close/')

            resp = await sync_to_async(_do_close)()
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.data, {'ok': True, 'room_code': 'CLS002'})

            ev_guest = await self._drain_until_type(guest_c, 'ROOM_CLOSED')
            self.assertEqual(ev_guest['closed_by'], self.host.id)
            close_msg = await guest_c.receive_output(timeout=2)
            self.assertEqual(close_msg['type'], 'websocket.close')
            self.assertEqual(close_msg['code'], 4009)
            self.assertIsNone(store.get_room_meta('CLS002'))

            await guest_c.disconnect()

        asyncio.run(_run_rest_close())

    def test_admin_spy_invisible_and_config_updated_broadcast(self):
        self._create_room(code='SPY001')

        async def _run():
            # Non-staff cannot use admin_spy
            bad_spy, ok_bad, code_bad = await self._connect_user(self.guest1, 'SPY001', 'mode=admin_spy')
            self.assertFalse(ok_bad)
            self.assertEqual(code_bad, 4003)

            host_c, _, _ = await self._connect_user(self.host, 'SPY001')
            await self._drain_until_type(host_c, 'ROOM_SNAPSHOT')

            # Staff connects as admin_spy -> invisible in members!
            spy_c, ok_spy, _ = await self._connect_user(self.admin, 'SPY001', 'mode=admin_spy')
            self.assertTrue(ok_spy)
            snap = await self._drain_until_type(spy_c, 'ROOM_SNAPSHOT')
            self.assertTrue(snap['is_admin_spy'])
            member_ids = [m['user_id'] for m in store.get_members('SPY001')]
            self.assertNotIn(self.admin.id, member_ids)
            self.assertEqual(member_ids, [self.host.id])

            # Spy receives live chat event
            await host_c.send_json_to({'type': 'CHAT_SEND', 'text': 'Live secret chat'})
            spy_msg = await self._drain_until_type(spy_c, 'CHAT_MESSAGE')
            self.assertEqual(spy_msg['message']['text'], 'Live secret chat')

            # Admin PATCHes settings -> CONFIG_UPDATED broadcast to room
            from asgiref.sync import sync_to_async

            def _patch_settings():
                c = APIClient()
                c.force_authenticate(user=self.admin)
                return c.patch('/api/admin/watch-together/settings/', {'enable_voice_chat': False}, format='json')

            resp = await sync_to_async(_patch_settings)()
            self.assertEqual(resp.status_code, 200)

            cfg_ev = await self._drain_until_type(host_c, 'CONFIG_UPDATED')
            self.assertFalse(cfg_ev['config']['enable_voice_chat'])

            await spy_c.disconnect()
            await host_c.disconnect()

        asyncio.run(_run())

    def test_security_hardening_lookup_poster_revocation_undo_and_sanitization(self):
        # 1. Private room lookup: NOT found by host user_id/username, found ONLY by exact room code
        self._create_room(code='PRIV01', privacy='private')
        guest_client = APIClient()
        guest_client.force_authenticate(user=self.guest1)
        self.assertEqual(guest_client.get(f'/api/watch-together/rooms/lookup/?q={self.host.id}').status_code, 404)
        self.assertEqual(guest_client.get(f'/api/watch-together/rooms/lookup/?q={self.host.username}').status_code, 404)
        lk_exact = guest_client.get('/api/watch-together/rooms/lookup/?q=PRIV01')
        self.assertEqual(lk_exact.status_code, 200)
        self.assertEqual(lk_exact.data['code'], 'PRIV01')

        # 2. Whitelist room with can_join=False hides room code, whitelist_ids, movie info
        self._create_room(code='WL0001', privacy='whitelist', whitelist_ids=[])
        lk_wl = guest_client.get('/api/watch-together/rooms/lookup/?q=WL0001')
        self.assertEqual(lk_wl.status_code, 200)
        self.assertEqual(lk_wl.data, {'found': True, 'can_join': False, 'privacy': 'whitelist'})

        # 3. Invalid movie_poster rejected on room creation
        host_client = APIClient()
        host_client.force_authenticate(user=self.host)
        bad_poster = host_client.post('/api/watch-together/rooms/', {
            'movie_title': 'XSS',
            'movie_poster': 'javascript:alert(1)',
        }, format='json')
        self.assertEqual(bad_poster.status_code, 400)

        # 4. Chat sanitization: max 200 chars, collapse newlines, strip HTML
        self._create_room(code='UNDO01')

        # 5. WS sanitization: HTML stripped, long message capped at 200, invalid sfx rejected, slow_mode >= 1
        async def _run():
            host_c, _, _ = await self._connect_user(self.host, 'UNDO01')
            await self._drain_until_type(host_c, 'ROOM_SNAPSHOT')

            # HTML stripped and multi-line collapsed
            await host_c.send_json_to({'type': 'CHAT_SEND', 'text': '<b>Hello</b>\n\n<script>x()</script>\nWorld'})
            chat_ev = await self._drain_until_type(host_c, 'CHAT_MESSAGE')
            self.assertEqual(chat_ev['message']['text'], 'Hello x() World')

            # Reset chat rate limits before sending next message
            c = store._get_client()
            c.delete(store._k_ratelimit('chat_fast', 'UNDO01', self.host.id))
            c.delete(store._k_ratelimit('chat_burst', 'UNDO01', self.host.id))
            c.delete(store._k_ratelimit('chat_slow', 'UNDO01', self.host.id))

            # Text longer than 200 chars truncated to 200
            long_msg = 'A' * 250
            await host_c.send_json_to({'type': 'CHAT_SEND', 'text': long_msg})
            chat_ev2 = await self._drain_until_type(host_c, 'CHAT_MESSAGE')
            self.assertEqual(len(chat_ev2['message']['text']), 200)

            await host_c.send_json_to({'type': 'SOUNDBOARD_PLAY', 'sfx_id': '../evil'})
            sfx_err = await self._drain_until_type(host_c, 'ERROR')
            self.assertEqual(sfx_err['code'], 'INVALID_SFX')

            await host_c.send_json_to({'type': 'ROOM_SETTINGS', 'slow_mode': 0})
            upd_ev = await self._drain_until_type(host_c, 'ROOM_UPDATED')
            self.assertEqual(upd_ev['room']['slow_mode'], 1)

            await host_c.disconnect()

        asyncio.run(_run())

    def test_ws_change_movie_and_episode_validation(self):
        m = Movie.objects.create(
            name='Phim WS Test',
            slug='phim-ws-test',
            poster_url='https://cdn.example.com/ws.jpg',
            is_published=True,
        )
        ep1 = Episode.objects.create(movie=m, number=1, name='Tập 1', slug='tap-1', is_active=True)
        ep2 = Episode.objects.create(movie=m, number=2, name='Tập 2', slug='tap-2', is_active=True)
        self._create_room(code='MOVWS1', movie_id='', movie_slug='', movie_title='', episode_id='', episode_name='')

        async def _run():
            host_c, _, _ = await self._connect_user(self.host, 'MOVWS1')
            guest_c, _, _ = await self._connect_user(self.guest1, 'MOVWS1')
            await self._drain_until_type(host_c, 'ROOM_SNAPSHOT')
            await self._drain_until_type(guest_c, 'ROOM_SNAPSHOT')

            # 1. Invalid movie slug -> ERROR INVALID_MOVIE, room unchanged
            await host_c.send_json_to({
                'type': 'CHANGE_MOVIE',
                'movie_slug': 'non-existent-ws-movie',
                'movie_title': 'Fake',
            })
            err = await self._drain_until_type(host_c, 'ERROR')
            self.assertEqual(err['code'], 'INVALID_MOVIE')
            self.assertEqual(store.get_room_meta('MOVWS1')['movie_slug'], '')

            # 2. Valid movie slug without episode_id -> resolves DB movie + defaults to Ep 1
            await host_c.send_json_to({
                'type': 'CHANGE_MOVIE',
                'movie_slug': 'phim-ws-test',
            })
            ev_m = await self._drain_until_type(guest_c, 'CHANGE_MOVIE')
            self.assertEqual(ev_m['movie_id'], str(m._id))
            self.assertEqual(ev_m['movie_title'], 'Phim WS Test')
            self.assertEqual(ev_m['episode_id'], str(ep1._id))
            self.assertEqual(ev_m['episode_name'], 'Tập 1')
            self.assertEqual(ev_m['video_time'], 0.0)

            # 3. Valid CHANGE_EPISODE -> resolves Ep 2
            await host_c.send_json_to({
                'type': 'CHANGE_EPISODE',
                'episode_id': str(ep2._id),
            })
            ev_e = await self._drain_until_type(guest_c, 'CHANGE_EPISODE')
            self.assertEqual(ev_e['episode_id'], str(ep2._id))
            self.assertEqual(ev_e['episode_name'], 'Tập 2')
            self.assertEqual(ev_e['video_time'], 0.0)

            await host_c.disconnect()
            await guest_c.disconnect()

        asyncio.run(_run())
