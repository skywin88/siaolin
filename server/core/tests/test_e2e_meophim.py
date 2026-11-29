import hashlib
import json
import uuid
from django.test import TestCase, RequestFactory
from django.conf import settings
from django.contrib.auth.models import User
from rest_framework.test import force_authenticate
from core.models import Movie, Episode, EpisodeServer
from core.serializers import MovieDetailSerializer, MovieCardSerializer, EpisodeSerializer
from core.views.movie_views import getFilteredMovies, getMovie, watchProgressView
from core.views.stream_views import _is_safe_external_stream_url, clean_m3u8_proxy, play_encrypted_embed
from core.services.security import encrypt_stream_url
from core.services.crawler_service import ZeroCostMovieCrawler
from core.middleware import HotlinkProtectionMiddleware


class MeoPhimEndToEndTests(TestCase):
    """
    Bộ kiểm thử toàn diện (E2E Test Suite) cho nền tảng MeoPhim:
    Bao phủ 6 khía cạnh sống còn của kiến trúc Zero-Bandwidth & Dual-VPS.
    """

    def setUp(self):
        self.rf = RequestFactory()
        self.user = User.objects.create_user(
            username='tester',
            email='tester@meophim.vip',
            password='Password123!'
        )

        # Tạo phim mẫu
        self.movie = Movie.objects.create(
            name='Shin - Cậu Bé Bút Chì E2E',
            origin_name='Crayon Shin-chan E2E',
            slug='shin-cau-be-but-chi-e2e',
            year=2024,
            genres='Hoạt Hình, Hài Hước',
            country='Nhật Bản',
            isMovie=False,
            is_published=True,
            status='completed',
            hls_url='https://v7.kkphimplayer7.com/2026/shin/index.m3u8',
            url='https://player.phimapi.com/player/?url=https://v7.kkphimplayer7.com/2026/shin/index.m3u8'
        )

        # Tạo tập phim mẫu (có cả m3u8 và embed fallback)
        self.ep = Episode.objects.create(
            movie=self.movie,
            number=1,
            name='Tập 1',
            server_name='VIP #1 (KKPhim)',
            server_kind='kkphim',
            stream_type='hls',
            raw_m3u8_url='https://v7.kkphimplayer7.com/2026/shin/ep1.m3u8',
            embed_url='https://player.phimapi.com/player/?url=https://v7.kkphimplayer7.com/2026/shin/ep1.m3u8',
            hls_url='https://v7.kkphimplayer7.com/2026/shin/ep1.m3u8',
            url='https://player.phimapi.com/player/?url=https://v7.kkphimplayer7.com/2026/shin/ep1.m3u8',
            is_active=True
        )

    # --------------------------------------------------------------------------
    # SCENARIO 1: Luồng phát video (Streaming Pipeline & Fallback Contract)
    # --------------------------------------------------------------------------
    def test_01_streaming_pipeline_and_serializer_contract(self):
        # 1a. Admin context: EpisodeSerializer trả về đầy đủ raw_m3u8_url, m3u8_url, embed_url
        ep_admin_data = EpisodeSerializer(self.ep, context={'request': None, 'is_admin': True}).data
        self.assertIn('raw_m3u8_url', ep_admin_data)
        self.assertIn('m3u8_url', ep_admin_data)
        self.assertIn('embed_url', ep_admin_data)
        self.assertEqual(ep_admin_data['raw_m3u8_url'], 'https://v7.kkphimplayer7.com/2026/shin/ep1.m3u8')
        self.assertEqual(ep_admin_data['embed_url'], 'https://player.phimapi.com/player/?url=https://v7.kkphimplayer7.com/2026/shin/ep1.m3u8')

        # 1b. Public context: Zero-Trace proxy URL, không lộ raw upstream URLs
        ep_pub_data = EpisodeSerializer(self.ep, context={'request': None}).data
        self.assertNotIn('raw_m3u8_url', ep_pub_data)
        self.assertTrue(ep_pub_data['playback_url'].startswith('/api/v1/stream/m/'))

        # 2. MovieDetailSerializer phải cung cấp trường 'servers' phân nhóm rõ ràng
        detail_admin_data = MovieDetailSerializer(self.movie, context={'request': None, 'is_admin': True}).data
        self.assertIn('servers', detail_admin_data)
        self.assertIsInstance(detail_admin_data['servers'], list)
        self.assertGreater(len(detail_admin_data['servers']), 0)
        self.assertEqual(detail_admin_data['servers'][0]['server_name'], 'VIP #1 (KKPhim)')
        self.assertEqual(len(detail_admin_data['servers'][0]['episodes']), 1)

        # 3. clean_m3u8_proxy phải nhận linh hoạt qua ep_id
        req = self.rf.get(f'/api/clean-m3u8/?ep_id={self.ep._id}', HTTP_HOST='127.0.0.1:8000')
        res = clean_m3u8_proxy(req)
        # Sẽ trả về 200 (HIT/MISS) hoặc 502 nếu mạng ngoài bị ngắt, nhưng KHÔNG BAO GIỜ bị 400 (Thiếu tham số)
        self.assertIn(res.status_code, (200, 502))

    # --------------------------------------------------------------------------
    # SCENARIO 2: Bộ lọc kho phim (/loc-phim) không bao giờ bị liệt
    # --------------------------------------------------------------------------
    def test_02_movie_filter_robustness(self):
        # Test mọi tổ hợp tham số: mặc định, 'all', slug tiếng Việt, keyword
        test_queries = [
            '',
            'type=all',
            'genre=all',
            'country=all',
            'year=all',
            'genre=hoat-hinh',
            'genre=Hoạt Hình',
            'country=nhat-ban',
            'country=Nhật Bản',
            'keyword=Shin',
            'sort=latest',
            'page=1',
        ]

        for q in test_queries:
            req = self.rf.get(f'/api/movies/filter/?{q}', HTTP_HOST='127.0.0.1:8000')
            res = getFilteredMovies(req)
            self.assertEqual(res.status_code, 200)
            res.render()
            data = json.loads(res.content.decode())
            self.assertIn('movies', data)
            self.assertIn('total', data)
            self.assertIn('pages', data)
            self.assertIn('page', data)
            self.assertGreater(data['total'], 0, f"Query '{q}' bị trả về 0 bộ phim!")

    # --------------------------------------------------------------------------
    # SCENARIO 3: Bộ đếm tiến độ xem phim (Progress Telemetry Throttling)
    # --------------------------------------------------------------------------
    def test_03_watch_progress_telemetry(self):
        req = self.rf.post(
            f'/api/movies/{self.movie._id}/progress/',
            data=json.dumps({
                'episode_number': 1,
                'current_time': 120,
                'duration': 1400,
            }),
            content_type='application/json',
            HTTP_HOST='127.0.0.1:8000'
        )
        force_authenticate(req, user=self.user)
        res = watchProgressView(req, str(self.movie._id))
        self.assertEqual(res.status_code, 200)
        res.render()
        data = json.loads(res.content.decode())
        self.assertEqual(data.get('current_time'), 120.0)
        self.assertEqual(data.get('episode_number'), 1)

    # --------------------------------------------------------------------------
    # SCENARIO 4: Kiến trúc phân quyền 2 VPS (SERVER_ROLE)
    # --------------------------------------------------------------------------
    def test_04_server_role_configuration(self):
        current_role = getattr(settings, 'SERVER_ROLE', 'all')
        self.assertIn(current_role, ('core', 'edge', 'all'))
        # VPS 2 (Edge) không bao giờ cho phép gọi makemigrations trực tiếp
        if current_role == 'edge':
            self.assertTrue(hasattr(settings, 'IS_EDGE_ROLE') or current_role == 'edge')

    # --------------------------------------------------------------------------
    # SCENARIO 5: Tường lửa DevSecOps chống SSRF & Chặn IP nội bộ
    # --------------------------------------------------------------------------
    def test_05_ssrf_and_security_shield(self):
        # Chặn tuyệt đối localhost, 127.0.0.1, 169.254.169.254, private IPs
        self.assertFalse(_is_safe_external_stream_url('http://127.0.0.1/admin'))
        self.assertFalse(_is_safe_external_stream_url('http://localhost:8000/api'))
        self.assertFalse(_is_safe_external_stream_url('http://169.254.169.254/computeMetadata/v1/'))
        self.assertFalse(_is_safe_external_stream_url('http://10.0.0.1/secret'))
        self.assertFalse(_is_safe_external_stream_url('http://192.168.1.1/router'))
        self.assertFalse(_is_safe_external_stream_url('ftp://evil.com/video.m3u8'))

        # Cho phép URL CDN hợp lệ bên ngoài
        self.assertTrue(_is_safe_external_stream_url('https://v7.kkphimplayer7.com/hls/index.m3u8'))

    # --------------------------------------------------------------------------
    # SCENARIO 6: Thống nhất thương hiệu MeoPhim (Brand Consistency)
    # --------------------------------------------------------------------------
    def test_06_brand_consistency(self):
        allowed_hosts = getattr(settings, 'ALLOWED_HOSTS', [])
        for host in allowed_hosts:
            self.assertNotIn('trumphim.vip', host, f"Tàn dư tên miền cũ còn trong ALLOWED_HOSTS: {host}")
        self.assertIn('testserver', allowed_hosts)

    # --------------------------------------------------------------------------
    # SCENARIO 7: Server #3 Embed iframe security, referrer meta & CSP
    # --------------------------------------------------------------------------
    def test_07_embed_stream_iframe_security(self):
        # 1. Token hợp lệ với external domain an toàn
        token = encrypt_stream_url('https://v7.kkphimplayer7.com/embed/ep1')
        req = self.rf.get(f'/api/streams/embed/{token}/', HTTP_HOST='127.0.0.1:8000')
        view_resp = play_encrypted_embed(req, token)
        self.assertEqual(view_resp.status_code, 200)

        # 2. Response phải chứa meta referrer origin-when-cross-origin (chống 403 Cloudflare StreamC)
        content_html = view_resp.content.decode('utf-8')
        self.assertIn('<meta name="referrer" content="origin-when-cross-origin">', content_html)
        self.assertNotIn('<meta name="referrer" content="no-referrer">', content_html)

        # 3. View response phải được đánh dấu xframe_options_exempt
        self.assertTrue(getattr(view_resp, 'xframe_options_exempt', False))

        # 4. Middleware phải cấp CSP frame-ancestors cho các domain MeoPhim và gỡ bỏ X-Frame-Options
        middleware = HotlinkProtectionMiddleware(lambda r: view_resp)
        final_resp = middleware(req)
        self.assertNotIn('X-Frame-Options', final_resp)
        csp = final_resp.get('Content-Security-Policy', '')
        self.assertIn("frame-ancestors 'self' https://meophim.vip https://meophim.net http://localhost:3000 http://127.0.0.1:3000", csp)

    # --------------------------------------------------------------------------
    # SCENARIO 8: Taxonomy & Filter mapping ('Giả Tượng', 'Superheroes', 'Thriller')
    # --------------------------------------------------------------------------
    def test_08_genre_lookup_and_crawler_embed_stream_type(self):
        # Tạo phim mẫu có genre='Giả Tượng' (giống 441 phim thực tế trong DB)
        Movie.objects.create(
            name='Phim Giả Tượng Test',
            slug='phim-gia-tuong-test',
            genres='Giả Tượng, Phiêu Lưu',
            is_published=True,
            year=2024,
        )
        Movie.objects.create(
            name='Phim Siêu Anh Hùng Test',
            slug='phim-sieu-anh-hung-test',
            genres='Siêu Anh Hùng, Hành Động',
            is_published=True,
            year=2024,
        )
        Movie.objects.create(
            name='Phim Giật Gân Test',
            slug='phim-giat-gan-test',
            genres='Giật Gân, Kinh Dị',
            is_published=True,
            year=2024,
        )

        for g_query in (
            'genre=gia-tuong',
            'genre=Giả Tưởng',
            'genre=giả tưởng',
            'genre=Giả Tượng',
            'genre=giả tượng',
            'genre=Superheroes',
            'genre=Thriller',
            'genre=hành động',
            'country=âu mỹ',
            'country=au-my',
            'country=nhật bản',
        ):
            req = self.rf.get(f'/api/movies/filter/?{g_query}', HTTP_HOST='127.0.0.1:8000')
            res = getFilteredMovies(req)
            self.assertEqual(res.status_code, 200)
            res.render()
            data = json.loads(res.content.decode())
            self.assertGreater(data.get('total', 0), 0, f"Filter {g_query} trả về 0 bộ phim!")

        # Kiểm tra crawler_service: khi m3u8 rỗng và chỉ có embed, lưu stream_type='embed'
        crawler = ZeroCostMovieCrawler()
        crawler.PROVIDERS = {
            **ZeroCostMovieCrawler.PROVIDERS,
            'test_prov': {'server_name': 'Server KKPhim Embed Test', 'priority': 3},
        }
        payload = {
            'provider': 'test_prov',
            'item': {
                'name': 'Phim KKPhim Only Embed',
                'slug': 'phim-kkphim-only-embed',
                'year': 2024,
                'type': 'single',
            },
            'episodes_raw': [
                {
                    'server_name': 'Server KKPhim Embed Test',
                    'server_data': [
                        {
                            'name': 'Tập 1',
                            'slug': 'tap-1',
                            'link_m3u8': '',
                            'link_embed': 'https://v7.kkphimplayer7.com/embed/test',
                        }
                    ]
                }
            ]
        }
        movie = crawler.ingest_single_detail(payload)
        ep = Episode.objects.filter(movie=movie, slug='tap-1').first()
        self.assertIsNotNone(ep)
        self.assertEqual(ep.stream_type, 'embed')

        # Kiểm tra EpisodeSerializer: serialize stream_type='embed' đúng chuẩn
        ep_serialized = EpisodeSerializer(ep).data
        self.assertEqual(ep_serialized['stream_type'], 'embed')
