import hashlib
import hmac
import json
import time
from django.test import TestCase, Client
from django.conf import settings
from django.core.cache import cache
from core.models import Movie, Episode, EpisodeServer, SlugRedirect, UserProfile
from core.views.stream_views import _is_safe_external_stream_url
from core.services.hls_ad_filter import clean_media_m3u8


class SwarmArchitectureTests(TestCase):
    def setUp(self):
        self.client = Client()
        cache.clear()

    def test_ssrf_and_dns_protection(self):
        """Kiểm tra chống tuyệt đối SSRF đối với IP nội bộ, loopback và metadata."""
        unsafe_urls = [
            'http://127.0.0.1:8000/api/',
            'http://localhost:8000/secret-admin/',
            'http://169.254.169.254/computeMetadata/v1/',
            'http://10.0.0.1/admin',
            'http://192.168.1.1/router',
            'http://172.16.0.1/db',
            'http://0.0.0.0:8000/',
            'file:///etc/passwd',
            'ftp://example.com/file',
        ]
        for url in unsafe_urls:
            self.assertFalse(
                _is_safe_external_stream_url(url),
                f"URL không an toàn lọt qua bộ lọc SSRF: {url}"
            )

        # URL an toàn
        safe_url = 'https://phimimg.com/uploads/movies/sample.m3u8'
        self.assertTrue(_is_safe_external_stream_url(safe_url))

    def test_cross_vps_sync_purge_webhook(self):
        """Kiểm tra cơ chế đồng bộ Cache xuyên VPS chống Replay Attack và Timing Attack."""
        secret = getattr(settings, 'INTERNAL_SYNC_SECRET', 'test_secret')

        # 1. Payload hợp lệ
        now = time.time()
        payload = {
            'cache_keys': ['test_movie_key_1', 'home_featured'],
            'revalidate_paths': ['/', '/movie/sample'],
            'timestamp': now,
        }
        raw_body = json.dumps(payload)
        sig = hmac.new(secret.encode('utf-8'), f"{now}.{raw_body}".encode('utf-8'), hashlib.sha256).hexdigest()

        resp = self.client.post(
            '/api/internal/sync-purge/',
            data=raw_body,
            content_type='application/json',
            HTTP_X_SYNC_SIGNATURE=sig
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json().get('status'), 'ok')

        # 2. Chống Replay Attack: Từ chối request có timestamp cũ hơn 60s
        old_time = now - 120
        payload['timestamp'] = old_time
        old_body = json.dumps(payload)
        old_sig = hmac.new(secret.encode('utf-8'), f"{old_time}.{old_body}".encode('utf-8'), hashlib.sha256).hexdigest()

        resp_old = self.client.post(
            '/api/internal/sync-purge/',
            data=old_body,
            content_type='application/json',
            HTTP_X_SYNC_SIGNATURE=old_sig
        )
        self.assertEqual(resp_old.status_code, 403)

        # 3. Chống Giả Mạo: Chữ ký sai bị từ chối
        resp_fake = self.client.post(
            '/api/internal/sync-purge/',
            data=raw_body,
            content_type='application/json',
            HTTP_X_SYNC_SIGNATURE='fake_signature_abc'
        )
        self.assertEqual(resp_fake.status_code, 403)

    def test_model_canonical_fields_and_servers(self):
        """Kiểm tra tính toàn vẹn của models: normalized_key, EpisodeServer, SlugRedirect."""
        movie = Movie.objects.create(
            name="Đấu Phá Thương Khung",
            origin_name="Battle Through The Heavens",
            slug="dau-pha-thuong-khung",
            year=2026,
            type="series",
        )
        # Tự sinh normalized_key và search_text
        self.assertIn("battle_through_the_heavens_2026", movie.normalized_key)
        self.assertIn("dau pha thuong khung", movie.search_text)

        # Tạo Server và Tập phim
        server = EpisodeServer.objects.create(
            movie=movie,
            server_name="VIP #1 (KKPhim)",
            source_provider="kkphim",
            priority=1,
        )
        ep = Episode.objects.create(
            movie=movie,
            server=server,
            number=1,
            name="Tập 1",
            raw_m3u8_url="https://cdn.example.com/hls/ep1.m3u8",
        )
        self.assertEqual(ep.slug, "tap-1")
        self.assertEqual(ep.hls_url, ep.raw_m3u8_url)

        # Tạo SlugRedirect chống DMCA
        redirect = SlugRedirect.objects.create(
            old_slug="dau-pha-thuong-khung",
            new_slug="dau-pha-thuong-khung-dmca1"
        )
        self.assertEqual(str(redirect), "dau-pha-thuong-khung -> dau-pha-thuong-khung-dmca1")

    def test_hls_ext_x_key_rewriting(self):
        """Kiểm tra tự động viết lại thẻ #EXT-X-KEY qua /api/clean-m3u8/key/ để chống chặn CORS."""
        sample_m3u8 = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:10
#EXT-X-KEY:METHOD=AES-128,URI="enc.key",IV=0x1234567890abcdef1234567890abcdef
#EXTINF:10.0,
segment_001.ts
#EXT-X-ENDLIST"""

        from unittest.mock import patch
        with patch('core.services.security.is_safe_public_url', return_value=True):
            cleaned = clean_media_m3u8(sample_m3u8, "https://source-cdn.com/stream/index.m3u8")
        self.assertIn("/api/clean-m3u8/key/?token=", cleaned)
        self.assertIn("https://source-cdn.com/stream/segment_001.ts", cleaned)

    def test_telemetry_heartbeat_anti_spam(self):
        """Kiểm tra heartbeat đếm lượt xem ghi vào Redis buffer và chống F5 spam."""
        movie = Movie.objects.create(name="Phim Test View", slug="phim-test-view")
        payload = {
            'movie_id': str(movie._id),
            'episode_number': 1,
            'playback_seconds': 35,
        }

        # Request 1: Đếm view thành công
        r1 = self.client.post('/api/telemetry/heartbeat/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(r1.status_code, 200)
        self.assertTrue(r1.json().get('recorded'))

        # Request 2 (ngay sau đó): Bị khóa 30 phút chống F5 spam
        r2 = self.client.post('/api/telemetry/heartbeat/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(r2.status_code, 200)
        self.assertFalse(r2.json().get('recorded'))
