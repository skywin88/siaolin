import uuid
from unittest.mock import patch, MagicMock
from django.test import TestCase
from django.contrib.auth.models import User
from django.core.management import call_command
from rest_framework.test import APIClient

from core.models import Movie, Episode, EpisodeServer, HeroBannerItem, UserProfile
from core.serializers import MovieDetailSerializer, HeroBannerItemSerializer
from core.services.crawler_service import ZeroCostMovieCrawler, save_diff_payload, upsert_kkphim_movie
from core.services.security import is_safe_public_url


class BackendArchitectChangesTestCase(TestCase):
    """
    Test suite kiểm tra toàn bộ các hạng mục nâng cấp Backend:
    1. Hero Banner Client-First Streaming & Cache Header.
    2. Xử lý tập rỗng và cập nhật sync_status (TRAILER_ONLY / PENDING).
    3. Management Command repair_movie_sync_status (dry-run, thực thi, idempotency).
    4. MovieDetailSerializer stream_status SSOT logic.
    5. Security Hardening: vô hiệu hóa route api/images/proxy/ và phòng vệ SSRF.
    """

    def setUp(self):
        self.admin_user = User.objects.create_superuser(
            username='backend_admin',
            email='admin@meophim.net',
            password='TestPassword123!',
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'tier': 'vip'},
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin_user)

    # ==========================================================================
    # 1. HERO BANNER CLIENT-FIRST STREAMING & CACHE
    # ==========================================================================
    def test_admin_rebuild_hero_video_client_first(self):
        """API rebuild video trả về HTTP 200, status READY, message Client-First, không enqueue worker."""
        movie = Movie.objects.create(name="Film Hero", slug="film-hero", trailer_url="https://youtube.com/watch?v=dQw4w9WgXcQ")
        banner = HeroBannerItem.objects.create(movie=movie, title="Banner 1", order=1)

        url = f"/api/admin/hero-banners/{banner._id}/rebuild-video/"
        payload = {'hero_video_source_url': 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'}
        res = self.client.post(url, payload, format='json')

        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data.get('success'))
        self.assertEqual(res.data.get('hero_video_status'), 'READY')
        self.assertEqual(res.data.get('message'), "Đã lưu cấu hình video trực tiếp (Client-First)")

        banner.refresh_from_db()
        self.assertEqual(banner.hero_video_status, 'READY')
        self.assertEqual(banner.hero_video_source_url, 'https://www.youtube.com/watch?v=dQw4w9WgXcQ')

    def test_admin_update_hero_media_client_first(self):
        """Khi cập nhật hero_video_source_url qua media endpoint, hero_video_status thành READY."""
        banner = HeroBannerItem.objects.create(title="Banner Media", order=2)
        url = f"/api/admin/hero-banners/{banner._id}/media/"
        payload = {'hero_video_source_url': 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'}
        res = self.client.patch(url, payload, format='json')

        self.assertEqual(res.status_code, 200)
        banner.refresh_from_db()
        self.assertEqual(banner.hero_video_status, 'READY')

    def test_public_hero_banners_cache_control_header(self):
        """public_hero_banners_view trả về header Cache-Control: public, max-age=0, s-maxage=2, stale-while-revalidate=10, must-revalidate."""
        client = APIClient()
        res = client.get('/api/hero-banners/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            res.headers.get('Cache-Control'),
            'public, max-age=0, s-maxage=2, stale-while-revalidate=10, must-revalidate',
        )

    # ==========================================================================
    # 2. CRAWLER SERVICE BỎ QUA TẬP RỖNG & GÁN SYNC_STATUS
    # ==========================================================================
    def test_crawler_save_diff_payload_skips_empty_episodes_and_sets_status(self):
        """save_diff_payload bỏ qua tập rỗng link, gán TRAILER_ONLY nếu có trailer, PENDING nếu không."""
        # Phim có trailer nhưng các tập phim đều rỗng link
        payload_with_trailer = {
            "movie": {
                "name": "Empty With Trailer",
                "slug": "empty-with-trailer",
                "content": "Description",
                "trailer_url": "https://youtube.com/watch?v=dQw4w9WgXcQ",
            },
            "episodes": [
                {
                    "server_name": "Server 1",
                    "server_data": [
                        {"name": "Tập 1", "slug": "tap-1", "link_m3u8": "", "link_embed": ""},
                        {"name": "Tập 2", "slug": "tap-2", "link_m3u8": "   ", "link_embed": ""},
                    ]
                }
            ]
        }
        crawler = ZeroCostMovieCrawler()
        crawler._save_movie_payload("empty-with-trailer", payload_with_trailer)
        movie1 = Movie.objects.get(slug="empty-with-trailer")
        # Không có Episode nào được tạo vì link rỗng
        self.assertEqual(Episode.objects.filter(movie=movie1).count(), 0)
        self.assertEqual(movie1.sync_status, 'TRAILER_ONLY')

        # Phim không có trailer và các tập phim đều rỗng link
        payload_without_trailer = {
            "movie": {
                "name": "Empty No Trailer",
                "slug": "empty-no-trailer",
                "content": "Description",
            },
            "episodes": [
                {
                    "server_name": "Server 1",
                    "server_data": [
                        {"name": "Tập 1", "slug": "tap-1", "link_m3u8": "", "link_embed": ""},
                    ]
                }
            ]
        }
        crawler._save_movie_payload("empty-no-trailer", payload_without_trailer)
        movie2 = Movie.objects.get(slug="empty-no-trailer")
        self.assertEqual(Episode.objects.filter(movie=movie2).count(), 0)
        self.assertEqual(movie2.sync_status, 'PENDING')

    def test_crawler_ingest_single_detail_skips_empty_episodes(self):
        """ingest_single_detail (upsert_kkphim_movie) bỏ qua tập rỗng và gán sync_status chuẩn xác."""
        detail_payload = {
            "item": {
                "name": "KK Movie",
                "slug": "kk-movie",
                "content": "KK Content",
                "trailer_url": "https://youtube.com/watch?v=xyz",
            },
            "episodes_raw": [
                {
                    "server_name": "Vietsub #1",
                    "server_data": [
                        {"name": "Tập 1", "slug": "tap-1", "link_m3u8": "", "link_embed": ""},
                    ]
                }
            ]
        }
        crawler = ZeroCostMovieCrawler()
        movie = crawler.ingest_single_detail(detail_payload)
        self.assertIsNotNone(movie)
        self.assertEqual(Episode.objects.filter(movie=movie).count(), 0)
        self.assertEqual(movie.sync_status, 'TRAILER_ONLY')

    # ==========================================================================
    # 3. MANAGEMENT COMMAND REPAIR_MOVIE_SYNC_STATUS
    # ==========================================================================
    def test_repair_movie_sync_status_command(self):
        """Lệnh repair_movie_sync_status xóa tập ma và cập nhật đúng phim kẹt OK."""
        # 1. Phim OK có tập phim hợp lệ -> giữ nguyên OK
        movie_ok = Movie.objects.create(name="Film Valid", slug="film-valid", sync_status='OK')
        server = EpisodeServer.objects.create(movie=movie_ok, server_name="Server 1")
        Episode.objects.create(movie=movie_ok, server=server, name="Tập 1", slug="tap-1", hls_url="https://cdn.com/1.m3u8", is_active=True)

        # 2. Phim OK không có tập nào, có trailer -> chuyển sang TRAILER_ONLY
        movie_trailer = Movie.objects.create(
            name="Film Trailer",
            slug="film-trailer",
            sync_status='OK',
            trailer_url="https://youtube.com/watch?v=trailer",
        )

        # 3. Phim OK không có tập nào, không trailer -> chuyển sang PENDING
        movie_pending = Movie.objects.create(
            name="Film Pending",
            slug="film-pending",
            sync_status='OK',
            trailer_url="",
        )

        # 4. Episode ma (hls_url, embed_url, url đều rỗng)
        ghost_ep = Episode.objects.create(
            movie=movie_pending,
            server=server,
            name="Ghost Ep",
            slug="ghost-ep",
            hls_url="",
            embed_url="",
            url="",
        )

        # Chạy thử với --dry-run
        call_command('repair_movie_sync_status', dry_run=True)
        # Kiểm tra database chưa thay đổi trong dry-run
        movie_trailer.refresh_from_db()
        self.assertEqual(movie_trailer.sync_status, 'OK')
        self.assertTrue(Episode.objects.filter(pk=ghost_ep.pk).exists())

        # Chạy thực tế (không dry-run)
        call_command('repair_movie_sync_status')

        # Tập ma đã bị xóa
        self.assertFalse(Episode.objects.filter(pk=ghost_ep.pk).exists())

        # Trạng thái được cập nhật chuẩn xác
        movie_ok.refresh_from_db()
        self.assertEqual(movie_ok.sync_status, 'OK')

        movie_trailer.refresh_from_db()
        self.assertEqual(movie_trailer.sync_status, 'TRAILER_ONLY')

        movie_pending.refresh_from_db()
        self.assertEqual(movie_pending.sync_status, 'PENDING')

        # Idempotency check: Chạy lần 2 không gây lỗi và giữ nguyên trạng thái
        call_command('repair_movie_sync_status')
        movie_trailer.refresh_from_db()
        self.assertEqual(movie_trailer.sync_status, 'TRAILER_ONLY')
        movie_pending.refresh_from_db()
        self.assertEqual(movie_pending.sync_status, 'PENDING')

    # ==========================================================================
    # 4. MOVIE DETAIL SERIALIZER STREAM_STATUS
    # ==========================================================================
    def test_movie_detail_serializer_stream_status_field(self):
        """MovieDetailSerializer trả về stream_status chính xác theo chuẩn SSOT."""
        # TH1: obj.sync_status == 'SYNCING' -> 'SYNCING'
        m1 = Movie.objects.create(name="M1", slug="m1", sync_status='SYNCING')
        s1 = MovieDetailSerializer(m1).data
        self.assertEqual(s1.get('stream_status'), 'SYNCING')

        # TH2: obj.sync_status == 'TRAILER_ONLY' -> 'TRAILER_ONLY'
        m2 = Movie.objects.create(name="M2", slug="m2", sync_status='TRAILER_ONLY', trailer_url="https://youtube.com/trailer")
        s2 = MovieDetailSerializer(m2).data
        self.assertEqual(s2.get('stream_status'), 'TRAILER_ONLY')

        # TH3: có episode/server khả dụng -> 'READY'
        m3 = Movie.objects.create(name="M3", slug="m3", sync_status='OK')
        srv = EpisodeServer.objects.create(movie=m3, server_name="Direct")
        Episode.objects.create(movie=m3, server=srv, name="Tập 1", slug="t1", hls_url="https://stream.com/live.m3u8", is_active=True)
        s3 = MovieDetailSerializer(m3).data
        self.assertEqual(s3.get('stream_status'), 'READY')

        # TH4: 0 tập, có trailer_url -> 'TRAILER_ONLY'
        m4 = Movie.objects.create(name="M4", slug="m4", sync_status='PENDING', trailer_url="https://youtube.com/trailer")
        s4 = MovieDetailSerializer(m4).data
        self.assertEqual(s4.get('stream_status'), 'TRAILER_ONLY')

        # TH5: 0 tập, không trailer_url -> 'UNAVAILABLE'
        m5 = Movie.objects.create(name="M5", slug="m5", sync_status='PENDING', trailer_url="")
        s5 = MovieDetailSerializer(m5).data
        self.assertEqual(s5.get('stream_status'), 'UNAVAILABLE')

    # ==========================================================================
    # 5. SECURITY HARDENING: DISABLED IMAGE PROXY & SSRF PROTECTION
    # ==========================================================================
    def test_image_proxy_route_is_disabled(self):
        """Route api/images/proxy/ đã bị vô hiệu hóa (trả về 404)."""
        client = APIClient()
        res = client.get('/api/images/proxy/?url=https://images.unsplash.com/photo.jpg')
        self.assertEqual(res.status_code, 404)

    def test_ssrf_protection_blocks_private_and_loopback_ips(self):
        """is_safe_public_url chặn loopback, private IP ranges, link-local metadata."""
        unsafe_targets = [
            "http://127.0.0.1/manifest.m3u8",
            "http://localhost:8000/stream.m3u8",
            "http://10.0.0.1/test.m3u8",
            "http://172.16.0.1/test.m3u8",
            "http://192.168.1.1/test.m3u8",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/stream.m3u8",
        ]
        for bad_url in unsafe_targets:
            with self.subTest(bad_url=bad_url):
                self.assertFalse(is_safe_public_url(bad_url))

        # URL an toàn công cộng hợp lệ (kiểm tra với mock DNS public IP)
        with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('104.21.5.12', 443))]):
            self.assertTrue(is_safe_public_url("https://pub-cdn.meophim.net/test.m3u8"))
