import time
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from core.models import Movie, WatchHistory
from core.services.watch_progress_service import (
    _DIRTY_ITEMS_KEY,
    buffer_watch_progress,
    flush_watch_progress_buffer,
    get_buffered_watch_progress,
)
from core.tasks.telemetry import flush_watch_progress_buffer_task

User = get_user_model()


class WriteDecouplingAndEdgeCachingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = User.objects.create_user(username='streamer1', password='password123')
        self.client.force_authenticate(user=self.user)

        self.movie = Movie.objects.create(
            name='Test OTT Movie',
            slug='test-ott-movie',
            is_published=True,
            total_episodes=24,
        )

    def tearDown(self):
        cache.clear()

    def test_buffer_watch_progress_and_get_buffered(self):
        """Kiểm tra ghi đệm Redis O(1) và đọc tiến độ chưa flush."""
        res = buffer_watch_progress(
            user_id=self.user.id,
            movie_id=self.movie._id,
            season=1,
            episode_number=3,
            current_time=125.5,
            duration=3600.0,
            is_completed=False,
            cache_backend=cache,
            allow_memory_fallback=True,
        )
        self.assertIsNotNone(res)
        self.assertEqual(res['current_time'], 125.5)

        # Đọc từ buffer
        buffered = get_buffered_watch_progress(
            user_id=self.user.id,
            movie_id=self.movie._id,
            season=1,
            episode_number=3,
            cache_backend=cache,
        )
        self.assertIsNotNone(buffered)
        self.assertEqual(buffered['current_time'], 125.5)
        self.assertEqual(buffered['duration'], 3600.0)

    def test_flush_watch_progress_buffer_to_database(self):
        """Kiểm tra Celery worker xả lô đệm từ Redis xuống PostgreSQL/DB."""
        buffer_watch_progress(
            user_id=self.user.id,
            movie_id=self.movie._id,
            season=1,
            episode_number=5,
            current_time=540.0,
            duration=2400.0,
            cache_backend=cache,
            allow_memory_fallback=True,
        )
        self.assertEqual(WatchHistory.objects.filter(user=self.user, movie=self.movie).count(), 0)

        # Thực thi flush
        flushed = flush_watch_progress_buffer(batch_size=100, cache_backend=cache)
        self.assertEqual(flushed, 1)

        wh = WatchHistory.objects.filter(user=self.user, movie=self.movie, season=1, episode_number=5).first()
        self.assertIsNotNone(wh)
        self.assertEqual(wh.current_time, 540.0)
        self.assertEqual(wh.duration, 2400.0)

    def test_flush_watch_progress_buffer_task_celery(self):
        """Kiểm tra periodic task Celery flush_watch_progress_buffer_task."""
        buffer_watch_progress(
            user_id=self.user.id,
            movie_id=self.movie._id,
            season=1,
            episode_number=1,
            current_time=300.0,
            duration=1200.0,
            cache_backend=cache,
            allow_memory_fallback=True,
        )
        res = flush_watch_progress_buffer_task(batch_size=50)
        self.assertEqual(res.get('status'), 'ok')
        self.assertGreaterEqual(res.get('flushed_count', 0), 1)

    def test_watch_progress_endpoint_uses_buffer_on_normal_heartbeat(self):
        """Khi client gửi heartbeat thông thường, API đệm vào cache và trả HTTP 200 buffered=True."""
        mock_buf = {
            'user_id': self.user.id,
            'movie_id': str(self.movie._id),
            'season': 1,
            'episode_number': 2,
            'current_time': 88.0,
            'duration': 1800.0,
        }
        with patch('core.views.movies.engagement_views.buffer_watch_progress', return_value=mock_buf):
            resp = self.client.post(
                f'/api/movies/{self.movie.slug}/progress/',
                {
                    'season': 1,
                    'episode_number': 2,
                    'current_time': 88.0,
                    'duration': 1800.0,
                },
                format='json',
            )
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            self.assertTrue(resp.json().get('buffered'))
            self.assertEqual(resp.json().get('current_time'), 88.0)

            # GET lại ngay lập tức sẽ đọc từ buffer
            with patch('core.views.movies.engagement_views.get_buffered_watch_progress', return_value=mock_buf):
                get_resp = self.client.get(f'/api/movies/{self.movie.slug}/progress/?season=1&episode=2')
                self.assertEqual(get_resp.status_code, status.HTTP_200_OK)
                self.assertEqual(get_resp.json().get('current_time'), 88.0)
                self.assertTrue(get_resp.json().get('buffered'))

    def test_manifest_proxy_returns_edge_cache_public_header(self):
        """Manifest proxy trả về Cache-Control: public kèm s-maxage cho Cloudflare Edge caching."""
        from core.services.security import encrypt_stream_token
        token = encrypt_stream_token({
            'u': 'https://upstream-cdn.example.com/stream/index.m3u8',
            'p': 'strict',
            'e': int(time.time() + 3600),
        })

        mock_manifest = "#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:10.0,\nseg1.ts\n#EXT-X-ENDLIST\n"
        with patch('core.views.stream_views._is_backend_stream_proxy_enabled', return_value=True):
            with patch('core.views.stream_views.is_safe_public_url', return_value=True):
                with patch('core.views.stream_views._v1_fetch_with_ssrf_redirects') as mock_fetch:
                    mock_resp = MagicMock()
                    mock_resp.status_code = 200
                    mock_resp.headers = {'Content-Length': str(len(mock_manifest))}
                    mock_resp.iter_content = lambda chunk_size=65536: [mock_manifest.encode('utf-8')]
                    mock_resp.close = MagicMock()
                    mock_fetch.return_value = (mock_resp, 'https://upstream-cdn.example.com/stream/index.m3u8')

                    resp = self.client.get(
                        f'/api/v1/stream/m/{token}.m3u8',
                        HTTP_ORIGIN='http://testserver',
                        HTTP_REFERER='http://testserver/watch/test',
                    )
                    self.assertEqual(resp.status_code, 200)
                    self.assertIn('public', resp.headers.get('Cache-Control', ''))
                    self.assertIn('s-maxage=30', resp.headers.get('Cache-Control', ''))
                    self.assertIn('stale-while-revalidate', resp.headers.get('Cache-Control', ''))
                    self.assertIn('Accept-Encoding', resp.headers.get('Vary', ''))
