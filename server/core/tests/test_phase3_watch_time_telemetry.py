import uuid
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache, caches
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from core.models import (
    Movie,
    UserDeviceSession,
    UserMovieWatchStat,
    UserProfile,
    UserWatchStat,
)
from core.services.device_detector import parse_device_telemetry
from core.services.watch_time_service import format_watch_duration
from core.tasks import flush_user_watch_time_task

User = get_user_model()


class _FakePipeline:
    def __init__(self, store: '_FakeRedis'):
        self._store = store
        self._ops: list[tuple[str, tuple, dict]] = []

    def __getattr__(self, name):
        def _queued(*args, **kwargs):
            self._ops.append((name, args, kwargs))
            return self
        return _queued

    def execute(self):
        results = []
        for name, args, kwargs in self._ops:
            fn = getattr(self._store, name)
            results.append(fn(*args, **kwargs))
        self._ops.clear()
        return results


class _FakeRedis:
    """Minimal in-memory Redis mock supporting Phase 3 watch-time commands and pipelines."""

    def __init__(self):
        self.kv: dict[str, object] = {}
        self.sets: dict[str, set[str]] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.ttls: dict[str, int] = {}

    def pipeline(self):
        return _FakePipeline(self)

    def incrby(self, key: str, amount: int = 1):
        curr = int(self.kv.get(key, 0) or 0) + int(amount)
        self.kv[key] = str(curr)
        return curr

    def decrby(self, key: str, amount: int = 1):
        curr = int(self.kv.get(key, 0) or 0) - int(amount)
        self.kv[key] = str(curr)
        return curr

    def get(self, key: str):
        return self.kv.get(key)

    def getdel(self, key: str):
        return self.kv.pop(key, None)

    def set(self, key: str, value, ex=None, nx: bool = False):
        if nx and key in self.kv:
            return None
        self.kv[key] = str(value)
        if ex is not None:
            self.ttls[key] = int(ex)
        return True

    def setex(self, key: str, time_s: int, value):
        self.kv[key] = str(value)
        self.ttls[key] = int(time_s)
        return True

    def exists(self, key: str) -> int:
        return 1 if (key in self.kv or key in self.hashes or key in self.sets) else 0

    def delete(self, *keys: str) -> int:
        cnt = 0
        for k in keys:
            if k in self.kv:
                del self.kv[k]
                cnt += 1
            if k in self.hashes:
                del self.hashes[k]
                cnt += 1
            if k in self.sets:
                del self.sets[k]
                cnt += 1
        return cnt

    def expire(self, key: str, time_s: int):
        self.ttls[key] = int(time_s)
        return True

    def sadd(self, key: str, *values):
        s = self.sets.setdefault(key, set())
        added = 0
        for v in values:
            sv = str(v)
            if sv not in s:
                s.add(sv)
                added += 1
        return added

    def spop(self, key: str, count: int = 1):
        s = self.sets.get(key)
        if not s:
            return []
        popped = []
        for _ in range(min(count, len(s))):
            popped.append(s.pop())
        return popped

    def smembers(self, key: str):
        return set(self.sets.get(key, set()))

    def srem(self, key: str, *values):
        s = self.sets.get(key, set())
        removed = 0
        for v in values:
            if str(v) in s:
                s.remove(str(v))
                removed += 1
        return removed

    def hset(self, key: str, mapping: dict | None = None, **kwargs):
        h = self.hashes.setdefault(key, {})
        if mapping:
            for k, v in mapping.items():
                h[str(k)] = str(v)
        for k, v in kwargs.items():
            h[str(k)] = str(v)
        return len(h)

    def hgetall(self, key: str):
        return dict(self.hashes.get(key, {}))


class DeviceDetectorTests(TestCase):
    def setUp(self):
        parse_device_telemetry.cache_clear()

    def test_vietnamese_browser_priority_order(self):
        # Cốc Cốc wins over Chrome/Chromium even when both appear in UA and CH
        cc = parse_device_telemetry(
            user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) coc_coc_browser/124.0.146 Chrome/124.0.6367.207 Safari/537.36',
            sec_ch_ua='"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
            sec_ch_ua_platform='"Windows"',
            sec_ch_ua_platform_version='"15.0.0"',
        )
        self.assertEqual(cc['browser'], 'Cốc Cốc')
        self.assertEqual(cc['browser_version'], '124.0.146')
        self.assertEqual(cc['os'], 'Windows')
        self.assertEqual(cc['os_version'], '11')
        self.assertEqual(cc['device_type'], 'desktop')

        edge = parse_device_telemetry(
            user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0.0.0 Safari/537.36 Edg/125.0.2535.67',
            sec_ch_ua='"Microsoft Edge";v="125", "Chromium";v="125", "Not.A/Brand";v="24"',
            sec_ch_ua_platform='"Windows"',
            sec_ch_ua_platform_version='"10.0.0"',
        )
        self.assertEqual(edge['browser'], 'Edge')
        self.assertEqual(edge['os'], 'Windows')
        self.assertEqual(edge['os_version'], '10')

        opera = parse_device_telemetry(
            user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36 OPR/110.0.0.0',
        )
        self.assertEqual(opera['browser'], 'Opera')

        samsung = parse_device_telemetry(
            user_agent='Mozilla/5.0 (Linux; Android 14; K) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/25.0 Chrome/121.0.0.0 Mobile Safari/537.36',
            sec_ch_ua_platform='"Android"',
            sec_ch_ua_platform_version='"14.0.0"',
            sec_ch_ua_model='"SM-S928B"',
            sec_ch_ua_mobile='?1',
        )
        self.assertEqual(samsung['browser'], 'Samsung Internet')
        self.assertEqual(samsung['os'], 'Android')
        self.assertEqual(samsung['os_version'], '14.0.0')
        self.assertEqual(samsung['device_type'], 'mobile')
        self.assertEqual(samsung['device_model'], 'SM-S928B')

        chrome = parse_device_telemetry(
            user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
        )
        self.assertEqual(chrome['browser'], 'Chrome')
        self.assertEqual(chrome['os'], 'macOS')
        self.assertEqual(chrome['device_type'], 'desktop')

        firefox = parse_device_telemetry(
            user_agent='Mozilla/5.0 (X11; Linux x86_64; rv:127.0) Gecko/20100101 Firefox/127.0',
        )
        self.assertEqual(firefox['browser'], 'Firefox')
        self.assertEqual(firefox['os'], 'Linux')
        self.assertEqual(firefox['device_type'], 'desktop')

        safari = parse_device_telemetry(
            user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15',
        )
        self.assertEqual(safari['browser'], 'Safari')
        self.assertEqual(safari['browser_version'], '17.5')

    def test_honest_apple_ios_detection_without_fabricating_models(self):
        iphone = parse_device_telemetry(
            user_agent='Mozilla/5.0 (iPhone; CPU iPhone OS 17_5_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1',
        )
        self.assertEqual(iphone['browser'], 'Safari')
        self.assertEqual(iphone['os'], 'iOS')
        self.assertEqual(iphone['os_version'], '17.5.1')
        self.assertEqual(iphone['device_type'], 'mobile')
        self.assertEqual(iphone['device_model'], 'iPhone')
        self.assertIn('iPhone (iOS 17.5.1)', iphone['summary'])

        ipad = parse_device_telemetry(
            user_agent='Mozilla/5.0 (iPad; CPU OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/124.0.6367.88 Mobile/15E148 Safari/604.1',
        )
        self.assertEqual(ipad['browser'], 'Chrome')
        self.assertEqual(ipad['os'], 'iOS')
        self.assertEqual(ipad['os_version'], '17.4')
        self.assertEqual(ipad['device_type'], 'tablet')
        self.assertEqual(ipad['device_model'], 'iPad')
        self.assertIn('iPad (iOS 17.4)', ipad['summary'])

    def test_smart_tv_and_tablet_detection_and_lru_cache(self):
        tv = parse_device_telemetry(
            user_agent='Mozilla/5.0 (SMART-TV; LINUX; Tizen 7.0) AppleWebKit/537.36 (KHTML, like Gecko) 94.0.4606.31/7.0 TV Safari/537.36',
        )
        self.assertEqual(tv['device_type'], 'smart_tv')
        self.assertEqual(tv['os'], 'Tizen')

        android_tab = parse_device_telemetry(
            user_agent='Mozilla/5.0 (Linux; Android 13; SM-X910 Build/TP1A) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36',
        )
        self.assertEqual(android_tab['device_type'], 'tablet')
        self.assertEqual(android_tab['device_model'], 'SM-X910')

        # Verify bounded lru_cache(maxsize=8192) & immutability against caller mutation
        ci_before = parse_device_telemetry.cache_info()
        self.assertEqual(ci_before.maxsize, 8192)
        d1 = parse_device_telemetry(user_agent=tv['summary'])
        d1['browser'] = 'MUTATED'
        d2 = parse_device_telemetry(user_agent=tv['summary'])
        self.assertNotEqual(d2['browser'], 'MUTATED')
        ci_after = parse_device_telemetry.cache_info()
        self.assertGreaterEqual(ci_after.hits, ci_before.hits + 1)


class PlaybackHeartbeatAndAdminWatchTimeTests(TestCase):
    def setUp(self):
        for c in caches.all():
            c.clear()
        parse_device_telemetry.cache_clear()
        self.client = APIClient()
        self.user = User.objects.create_user(username='viewer1', password='password123')
        self.admin = User.objects.create_superuser(username='bossadmin', email='boss@meophim.test', password='password123')
        UserProfile.objects.get_or_create(user=self.user)
        UserProfile.objects.update_or_create(user=self.admin, defaults={'role': 'superadmin'})
        self.movie = Movie.objects.create(
            name='Lật Mặt 7',
            slug='lat-mat-7',
            is_published=True,
            total_episodes=1,
        )
        self.movie_2 = Movie.objects.create(
            name='Mai 2024',
            slug='mai-2024',
            is_published=True,
            total_episodes=1,
        )

    def tearDown(self):
        from core.services import watch_time_service as wts

        with wts._MEM_LOCK:
            wts._FALLBACK_DIRTY_USERS.clear()
            wts._FALLBACK_DIRTY_MOVIES.clear()
            wts._FALLBACK_DIRTY_COMPLETED.clear()
        for c in caches.all():
            c.clear()
        parse_device_telemetry.cache_clear()

    def test_playback_heartbeat_requires_auth_and_validates_payload(self):
        resp_anon = self.client.post(
            '/api/movies/telemetry/playback-heartbeat/',
            {'movie_id': str(self.movie._id), 'delta_seconds': 30},
            format='json',
        )
        self.assertEqual(resp_anon.status_code, status.HTTP_401_UNAUTHORIZED)

        self.client.force_authenticate(user=self.user)
        resp_missing = self.client.post('/api/movies/telemetry/playback-heartbeat/', {'delta_seconds': 30}, format='json')
        self.assertEqual(resp_missing.status_code, status.HTTP_400_BAD_REQUEST)

        resp_not_found = self.client.post(
            '/api/movies/telemetry/playback-heartbeat/',
            {'movie_id': str(uuid.uuid4()), 'delta_seconds': 30},
            format='json',
        )
        self.assertEqual(resp_not_found.status_code, status.HTTP_404_NOT_FOUND)

        resp_bad_delta = self.client.post(
            '/api/movies/telemetry/playback-heartbeat/',
            {'movie_id': str(self.movie._id), 'delta_seconds': True},
            format='json',
        )
        self.assertEqual(resp_bad_delta.status_code, status.HTTP_400_BAD_REQUEST)

    def test_playback_heartbeat_redis_pipeline_clamping_and_zero_db_repeat(self):
        fake_redis = _FakeRedis()
        self.client.force_authenticate(user=self.user)

        headers = {
            'HTTP_USER_AGENT': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) coc_coc_browser/124.0 Chrome/124.0.0.0 Safari/537.36',
            'HTTP_SEC_CH_UA_PLATFORM': '"Windows"',
            'HTTP_SEC_CH_UA_PLATFORM_VERSION': '"15.0.0"',
            'REMOTE_ADDR': '113.161.42.10',
        }

        with patch('core.services.telemetry_service._get_redis_connection', return_value=fake_redis):
            # 1. Clamp > 120 down to 120 + create UserDeviceSession
            r1 = self.client.post(
                '/api/movies/telemetry/playback-heartbeat/',
                {'movie_id': str(self.movie._id), 'delta_seconds': 999, 'current_time': 120, 'duration': 3600},
                format='json',
                **headers,
            )
            self.assertEqual(r1.status_code, status.HTTP_200_OK)
            self.assertEqual(r1.data, {'ok': True, 'buffered': True})
            self.assertEqual(fake_redis.get(f'user:watch:total:{self.user.id}'), '120')
            self.assertEqual(fake_redis.get(f'user:watch:movie:{self.user.id}:{self.movie._id}'), '120')
            self.assertIn(str(self.user.id), fake_redis.smembers('user:watch:dirty_users'))
            self.assertEqual(fake_redis.get(f'user:presence:{self.user.id}'), '1')
            self.assertEqual(fake_redis.ttls[f'user:presence:{self.user.id}'], 180)
            dev_hash = fake_redis.hgetall(f'user:device:{self.user.id}')
            self.assertEqual(dev_hash.get('browser'), 'Cốc Cốc')
            self.assertEqual(dev_hash.get('os_version'), '11')

            self.assertEqual(UserDeviceSession.objects.filter(user=self.user).count(), 1)
            sess = UserDeviceSession.objects.get(user=self.user)
            self.assertEqual(sess.browser, 'Cốc Cốc')
            self.assertEqual(sess.os, 'Windows')
            self.assertEqual(sess.ip_address, '113.161.42.10')

            # 2. Steady-state repeat heartbeat within 10-min cache window runs ZERO DB queries!
            with self.assertNumQueries(0):
                r2 = self.client.post(
                    '/api/movies/telemetry/playback-heartbeat/',
                    {'movie_id': str(self.movie._id), 'delta_seconds': -10},
                    format='json',
                    **headers,
                )
            self.assertEqual(r2.status_code, status.HTTP_200_OK)
            # -10 clamped to 1 => 120 + 1 = 121
            self.assertEqual(fake_redis.get(f'user:watch:total:{self.user.id}'), '121')

    def test_flush_task_admin_live_merge_and_rollback(self):
        fake_redis = _FakeRedis()
        self.assertIn('flush_user_watch_time_60s', settings.CELERY_BEAT_SCHEDULE)
        self.assertEqual(format_watch_duration(0), '0 phút')
        self.assertEqual(format_watch_duration(45), '45 giây')
        self.assertEqual(format_watch_duration(900), '15 phút')
        self.assertEqual(format_watch_duration(8100), '2 giờ 15 phút')

        with patch('core.services.telemetry_service._get_redis_connection', return_value=fake_redis):
            self.client.force_authenticate(user=self.user)
            self.client.post(
                '/api/movies/telemetry/playback-heartbeat/',
                {'movie_id': str(self.movie._id), 'delta_seconds': 60, 'current_time': 3500, 'duration': 3600},
                format='json',
                HTTP_USER_AGENT='Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 Version/17.5 Mobile/15E148 Safari/604.1',
            )
            self.client.post(
                '/api/movies/telemetry/playback-heartbeat/',
                {'movie_id': str(self.movie_2._id), 'delta_seconds': 30, 'current_time': 30, 'duration': 3600},
                format='json',
                HTTP_USER_AGENT='Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 Version/17.5 Mobile/15E148 Safari/604.1',
            )

            # Before flush: Admin Users list & detail merge live Redis state + presence
            self.client.force_authenticate(user=self.admin)
            list_res = self.client.get('/api/admin-suite/users/')
            self.assertEqual(list_res.status_code, status.HTTP_200_OK)
            users_by_name = {item['username']: item for item in list_res.data['results']}
            self.assertTrue(users_by_name['viewer1']['is_online'])
            self.assertEqual(users_by_name['viewer1']['total_watch_seconds'], 90)
            self.assertEqual(users_by_name['viewer1']['total_watch_display'], '1 phút')
            self.assertFalse(users_by_name['bossadmin']['is_online'])

            detail_res = self.client.get(f'/api/admin-suite/users/{self.user.id}/')
            self.assertEqual(detail_res.status_code, status.HTTP_200_OK)
            self.assertTrue(detail_res.data['is_online'])
            self.assertEqual(detail_res.data['total_watch_seconds'], 90)
            self.assertEqual(len(detail_res.data['device_sessions']), 1)
            self.assertEqual(detail_res.data['device_sessions'][0]['device_model'], 'iPhone')
            self.assertEqual(len(detail_res.data['movie_watch_stats']), 2)
            self.assertEqual(detail_res.data['movie_watch_stats'][0]['actual_watch_seconds'], 60)

            # Simulate DB error during flush -> verifies atomic restore back into Redis
            with patch('core.services.watch_time_service.UserWatchStat.objects.bulk_create', side_effect=RuntimeError('db down')):
                err_res = flush_user_watch_time_task(batch_size=100)
            self.assertEqual(err_res['status'], 'error')
            self.assertEqual(fake_redis.get(f'user:watch:total:{self.user.id}'), '90')
            self.assertIn(str(self.user.id), fake_redis.smembers('user:watch:dirty_users'))

            # Real flush succeeds and persists UserWatchStat, UserMovieWatchStat, UserProfile
            ok_res = flush_user_watch_time_task(batch_size=100)
            self.assertEqual(ok_res['status'], 'ok')
            self.assertEqual(ok_res['flushed_users'], 1)
            self.assertEqual(ok_res['flushed_movie_stats'], 2)

            ws = UserWatchStat.objects.get(user=self.user)
            self.assertEqual(ws.total_seconds, 90)
            self.assertEqual(ws.completed_movies_count, 1)
            self.assertEqual(ws.last_watched_movie_id, self.movie_2._id)

            ms1 = UserMovieWatchStat.objects.get(user=self.user, movie=self.movie)
            self.assertEqual(ms1.actual_watch_seconds, 60)
            ms2 = UserMovieWatchStat.objects.get(user=self.user, movie=self.movie_2)
            self.assertEqual(ms2.actual_watch_seconds, 30)

            prof = UserProfile.objects.get(user=self.user)
            self.assertIn('iPhone (iOS 17.5)', prof.last_device_summary)
            self.assertIsNotNone(prof.last_activity_at)

            # Subsequent heartbeat + flush accumulates cleanly on top of DB values
            self.client.force_authenticate(user=self.user)
            self.client.post(
                '/api/movies/telemetry/playback-heartbeat/',
                {'movie_id': str(self.movie._id), 'delta_seconds': 3510, 'current_time': 3500, 'duration': 3600},
                format='json',
            )
            # Watch seconds capped per request at 120s
            self.assertEqual(fake_redis.get(f'user:watch:total:{self.user.id}'), '120')
            flush_user_watch_time_task(batch_size=100)
            ws.refresh_from_db()
            self.assertEqual(ws.total_seconds, 210)
            self.assertEqual(ws.last_watched_movie_id, self.movie._id)
            # Completed movie wasn't double counted
            self.assertEqual(ws.completed_movies_count, 1)

            # Expired presence TTL switches is_online -> False while DB watch totals persist
            fake_redis.delete(f'user:presence:{self.user.id}')
            self.client.force_authenticate(user=self.admin)
            list_offline = self.client.get('/api/admin-suite/users/')
            self.assertEqual(list_offline.status_code, status.HTTP_200_OK)
            offline_map = {item['username']: item for item in list_offline.data['results']}
            self.assertFalse(offline_map['viewer1']['is_online'])
            self.assertEqual(offline_map['viewer1']['total_watch_seconds'], 210)
            self.assertEqual(offline_map['viewer1']['total_watch_display'], '3 phút')

    def test_django_cache_fallback_and_admin_rbac(self):
        # Regular user cannot access Admin Users endpoints
        self.client.force_authenticate(user=self.user)
        self.assertEqual(self.client.get('/api/admin-suite/users/').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get(f'/api/admin-suite/users/{self.user.id}/').status_code, status.HTTP_403_FORBIDDEN)

        # Simulate Redis offline -> falls back to Django cache cleanly
        with patch('core.services.telemetry_service._get_redis_connection', return_value=None):
            res = self.client.post(
                '/api/movies/telemetry/playback-heartbeat/',
                {'movie_id': str(self.movie._id), 'delta_seconds': 45, 'current_time': 3500, 'duration': 3600},
                format='json',
                HTTP_USER_AGENT='Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0.0.0 Safari/537.36',
            )
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            self.assertEqual(res.data, {'ok': True, 'buffered': True})

            self.client.force_authenticate(user=self.admin)
            detail = self.client.get(f'/api/admin-suite/users/{self.user.id}/')
            self.assertEqual(detail.status_code, status.HTTP_200_OK)
            self.assertTrue(detail.data['is_online'])
            self.assertEqual(detail.data['total_watch_seconds'], 45)
            self.assertEqual(len(detail.data['movie_watch_stats']), 1)
            self.assertEqual(detail.data['movie_watch_stats'][0]['actual_watch_seconds'], 45)

            flushed = flush_user_watch_time_task(batch_size=100)
            self.assertEqual(flushed['status'], 'ok')
            self.assertEqual(flushed['flushed_users'], 1)
            ws = UserWatchStat.objects.get(user=self.user)
            self.assertEqual(ws.total_seconds, 45)
            self.assertEqual(ws.completed_movies_count, 1)
