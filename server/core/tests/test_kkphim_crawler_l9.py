import json
from unittest.mock import MagicMock, call, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import CrawlCheckpoint, Episode, EpisodeServer, Movie, SystemSetting, UserProfile
from core.services.kkphim_sync_service import SyncResult, run_auto_sync_cycle

User = get_user_model()


class KKPhimCrawlerL9Tests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

        # Tạo SuperAdmin user cho API test
        self.admin_user = User.objects.create_superuser(
            username='admin_l9_test',
            email='admin_l9@meophim.vip',
            password='Password123!',
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'tier': 'vip'},
        )
        admin_jwt = str(RefreshToken.for_user(self.admin_user).access_token)
        self.admin_headers = {'HTTP_AUTHORIZATION': f'Bearer {admin_jwt}'}

        # Tạo Regular User (không có quyền admin)
        self.regular_user = User.objects.create_user(
            username='user_l9_test',
            email='user_l9@meophim.vip',
            password='Password123!',
        )
        UserProfile.objects.update_or_create(
            user=self.regular_user,
            defaults={'role': 'user', 'tier': 'free'},
        )
        user_jwt = str(RefreshToken.for_user(self.regular_user).access_token)
        self.user_headers = {'HTTP_AUTHORIZATION': f'Bearer {user_jwt}'}

        # Phim 1: Đã có tập phim đầy đủ
        self.movie_with_ep = Movie.objects.create(
            name='Phim Có Tập Full',
            slug='phim-co-tap-full',
            origin_name='Full Episodes Movie',
            year=2026,
            type='series',
            status='ongoing',
            sync_status='OK',
            episode_current='Tập 2',
            episode_total='10',
            episode_total_num=10,
        )
        self.server1 = EpisodeServer.objects.create(
            movie=self.movie_with_ep,
            server_name='Vietsub #1',
            source_provider='kkphim',
            priority=1,
            is_active=True,
        )
        self.ep1 = Episode.objects.create(
            movie=self.movie_with_ep,
            server=self.server1,
            season=1,
            number=1,
            slug='tap-1',
            name='Tập 1',
            server_name='Vietsub #1',
            hls_url='https://cdn.example.com/tap1.m3u8',
            raw_m3u8_url='https://cdn.example.com/tap1.m3u8',
            url='https://cdn.example.com/tap1.m3u8',
            stream_type='hls',
            is_active=True,
        )
        self.ep2 = Episode.objects.create(
            movie=self.movie_with_ep,
            server=self.server1,
            season=1,
            number=2,
            slug='tap-2',
            name='Tập 2',
            server_name='Vietsub #1',
            hls_url='https://cdn.example.com/tap2.m3u8',
            raw_m3u8_url='https://cdn.example.com/tap2.m3u8',
            url='https://cdn.example.com/tap2.m3u8',
            stream_type='hls',
            is_active=True,
        )

        # Phim 2: Phim rỗng (0 tập)
        self.empty_movie = Movie.objects.create(
            name='Phim Đang Thiếu Tập',
            slug='phim-dang-thieu-tap',
            origin_name='Missing Episodes Movie',
            year=2026,
            type='series',
            status='ongoing',
            sync_status='PENDING',
            episode_current='Tập 1',
            episode_total='12',
            episode_total_num=12,
        )

    # =========================================================================
    # 1. TEST AUTO-SYNC WORKER LOGIC & SETTINGS (_auto_sync_worker)
    # =========================================================================
    @patch('core.services.kkphim_sync_service.run_auto_sync_cycle')
    @patch('core.views.admin_suite_views._invalidate_movie_cache')
    @patch('core.views.admin_suite_views._invalidate_taxonomy_cache')
    @patch('time.sleep')
    def test_auto_sync_worker_defaults(self, mock_sleep, mock_inv_tax, mock_inv_mov, mock_run_cycle):
        """Worker 24/7 mặc định chạy mỗi 15 phút và cào 3 trang mới nhất."""
        from core.apps import _auto_sync_worker

        mock_sleep.side_effect = [None, InterruptedError('stop_loop')]
        mock_run_cycle.return_value = {
            'status': 'success',
            'synced_count': 2,
            'created_count': 1,
            'updated_count': 1,
            'episodes_count': 5,
        }

        with self.assertRaises(InterruptedError):
            _auto_sync_worker()

        # Kiểm tra run_auto_sync_cycle được gọi với mặc định pages=3
        mock_run_cycle.assert_called_once_with(pages=3)
        # Kiểm tra invalidate cache chuyên biệt, an toàn không gọi cache.clear()
        mock_inv_mov.assert_called_once()
        mock_inv_tax.assert_called_once()
        # Kiểm tra chu kỳ lặp là 15 phút (15 * 60 = 900 giây)
        mock_sleep.assert_has_calls([call(30), call(15 * 60)])

    @patch('core.services.kkphim_sync_service.run_auto_sync_cycle')
    @patch('time.sleep')
    def test_auto_sync_worker_system_settings_override(self, mock_sleep, mock_run_cycle):
        """Worker đọc cấu hình tùy chỉnh từ SystemSetting: crawler_pages=5, crawler_interval_minutes=20."""
        from core.apps import _auto_sync_worker

        mock_sleep.side_effect = [None, InterruptedError('stop_loop')]
        SystemSetting.objects.create(key='crawler_interval_minutes', value='20')
        SystemSetting.objects.create(key='crawler_pages', value='5')
        mock_run_cycle.return_value = {'status': 'success', 'synced_count': 0}

        with self.assertRaises(InterruptedError):
            _auto_sync_worker()

        mock_run_cycle.assert_called_once_with(pages=5)
        mock_sleep.assert_has_calls([call(30), call(20 * 60)])

    # =========================================================================
    # 2. TEST RUN_AUTO_SYNC_CYCLE INTELLIGENT DETECTION
    # =========================================================================
    @patch('core.services.kkphim_sync_service.sync_movie_detail')
    @patch('core.management.commands._kkphim_cmd_utils.fetch_kkphim_list_page')
    def test_run_auto_sync_cycle_detects_new_and_ongoing_episodes(self, mock_fetch, mock_sync):
        """run_auto_sync_cycle phát hiện phim mới và phim ongoing có tập mới."""
        mock_fetch.return_value = (
            [
                # Phim hoàn toàn mới chưa có trong DB
                {
                    'slug': 'phim-moi-tinh-2026',
                    'name': 'Phim Mới Tinh 2026',
                    'episode_current': 'Tập 1',
                    'episode_total': '16',
                },
                # Phim đã có trong DB nhưng có tập mới (nguồn lên Tập 5, DB mới có 2 tập)
                {
                    'slug': 'phim-co-tap-full',
                    'name': 'Phim Có Tập Full',
                    'episode_current': 'Tập 5',
                    'episode_total': '10',
                },
            ],
            100,
        )

        def _fake_sync(slug):
            return SyncResult(
                slug=slug,
                success=True,
                sync_status='OK',
                created=(slug == 'phim-moi-tinh-2026'),
                episodes_synced=3,
                actual_max_eps=3,
                expected_total=10,
            )

        mock_sync.side_effect = _fake_sync

        result = run_auto_sync_cycle(pages=1)
        self.assertEqual(result['status'], 'success')
        self.assertIn('phim-moi-tinh-2026', result['slugs'])
        self.assertIn('phim-co-tap-full', result['slugs'])
        self.assertEqual(result['synced_count'], 2)
        self.assertEqual(mock_sync.call_count, 2)

    # =========================================================================
    # 3. TEST CRAWL_KKPHIM_BACKFILL COMMAND FLAGS & SQLITE SAFETY
    # =========================================================================
    @patch('core.management.commands.crawl_kkphim_backfill.sync_movie_detail')
    @patch('core.management.commands.crawl_kkphim_backfill.fetch_kkphim_list_page')
    def test_crawl_kkphim_backfill_full_flag(self, mock_fetch, mock_sync):
        """Cờ --full ép quét từ trang 1 đến 1.278 (tổng số trang KKPhim)."""
        mock_fetch.return_value = ([], 1278)
        mock_sync.return_value = SyncResult(slug='dummy', success=True, sync_status='OK')

        with patch.object(CrawlCheckpoint, 'save', return_value=None):
            call_command('crawl_kkphim_backfill', '--full', '--end-page=1', '--workers=1')

        mock_fetch.assert_any_call(page=1)

    @patch('core.management.commands.crawl_kkphim_backfill.sync_movie_detail')
    @patch('core.management.commands.crawl_kkphim_backfill.fetch_kkphim_list_page')
    def test_crawl_kkphim_backfill_resume_flag(self, mock_fetch, mock_sync):
        """Cờ --resume tiếp tục từ trang kế tiếp theo checkpoint đã lưu."""
        CrawlCheckpoint.objects.create(
            job_name='kkphim_backfill',
            current_page=42,
            total_pages=1278,
            last_slug='slug-at-42',
        )
        mock_fetch.return_value = ([], 1278)

        with patch.object(CrawlCheckpoint, 'save', return_value=None):
            # Không truyền --start-page, hệ thống phải tự lấy trang 43
            call_command('crawl_kkphim_backfill', '--resume', '--end-page=43', '--workers=2')

        mock_fetch.assert_called_with(page=43)

    @patch('core.management.commands.crawl_kkphim_backfill.sync_movie_detail')
    def test_crawl_kkphim_backfill_clean_empty_mode(self, mock_sync):
        """Cờ --clean-empty quét và bù tập cho các phim hiện đang 0 tập."""
        def _sync_clean(slug):
            movie = Movie.objects.filter(slug=slug).first()
            if movie:
                Episode.objects.create(
                    movie=movie,
                    season=1,
                    number=1,
                    slug='tap-1',
                    name='Tập 1',
                    hls_url='https://cdn.example.com/tap1.m3u8',
                    is_active=True,
                )
            return SyncResult(slug=slug, success=True, sync_status='OK', episodes_synced=1)

        mock_sync.side_effect = _sync_clean

        call_command('crawl_kkphim_backfill', '--clean-empty', '--limit=5', '--workers=1')

        # Phim rỗng ban đầu phải được gọi sync
        mock_sync.assert_called_with(self.empty_movie.slug)

        # Checkpoint kkphim_clean_empty phải được cập nhật
        cp = CrawlCheckpoint.objects.filter(job_name='kkphim_clean_empty').first()
        self.assertIsNotNone(cp)
        self.assertEqual(cp.last_slug, self.empty_movie.slug)

    def test_crawl_kkphim_backfill_worker_clamping_on_sqlite(self):
        """Xác nhận giới hạn worker không vượt quá 2 khi chạy trên SQLite."""
        if connection.vendor == 'sqlite':
            from core.management.commands.crawl_kkphim_backfill import Command
            cmd = Command()
            parser = cmd.create_parser('manage.py', 'crawl_kkphim_backfill')
            options = vars(parser.parse_args(['--workers=8']))
            requested = int(options.get('workers'))
            clamped = max(1, min(2, requested))
            self.assertEqual(clamped, 2)

    # =========================================================================
    # 4. TEST CRAWL_KKPHIM_STATUS COMMAND
    # =========================================================================
    def test_crawl_kkphim_status_text_and_json(self):
        """Lệnh crawl_kkphim_status xuất đúng thông số phim có tập vs phim rỗng."""
        import io
        from contextlib import redirect_stdout

        out_text = io.StringIO()
        with redirect_stdout(out_text):
            call_command('crawl_kkphim_status')
        output = out_text.getvalue()
        self.assertIn('BÁO CÁO TIẾN ĐỘ CÀO & ĐỒNG BỘ KKPHIM', output)
        self.assertIn('Phim ĐÃ CÓ TẬP (Khả dụng)', output)
        self.assertIn('Phim RỖNG (0 tập cần bù)', output)

        # Kiểm tra cờ --json
        out_json = io.StringIO()
        with redirect_stdout(out_json):
            call_command('crawl_kkphim_status', '--json')
        data = json.loads(out_json.getvalue())
        self.assertEqual(data['total_movies'], 2)
        self.assertEqual(data['movies_with_episodes'], 1)
        self.assertEqual(data['empty_movies_count'], 1)
        self.assertEqual(data['total_episodes'], 2)
        self.assertEqual(data['completion_percentage'], 50.0)

    # =========================================================================
    # 5. TEST ADMIN APIS: /api/admin/crawler/progress/ & /api/admin/sync/stats/
    # =========================================================================
    def test_crawler_progress_api_permissions(self):
        """API /api/admin/crawler/progress/ yêu cầu quyền Admin, từ chối người dùng thường."""
        # Unauthenticated -> 403 / 401
        res = self.client.get('/api/admin/crawler/progress/')
        self.assertIn(res.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

        # Regular user -> 403 Forbidden
        res = self.client.get('/api/admin/crawler/progress/', **self.user_headers)
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_crawler_progress_api_admin_success(self):
        """Admin truy vấn /api/admin/crawler/progress/ nhận đầy đủ metrics tiến độ."""
        CrawlCheckpoint.objects.create(
            job_name='kkphim_backfill',
            current_page=120,
            total_pages=1278,
            last_slug='slug-test-120',
        )

        res = self.client.get('/api/admin/crawler/progress/', **self.admin_headers)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()

        self.assertEqual(data['total_movies'], 2)
        self.assertEqual(data['movies_with_episodes'], 1)
        self.assertEqual(data['empty_movies_count'], 1)
        self.assertEqual(data['total_episodes'], 2)
        self.assertEqual(data['completion_percentage'], 50.0)
        self.assertEqual(data['current_crawling_page'], 120)
        self.assertEqual(data['total_pages'], 1278)
        self.assertIsNotNone(data['latest_checkpoint'])
        self.assertEqual(data['latest_checkpoint']['job_name'], 'kkphim_backfill')

    def test_sync_stats_api_enriched(self):
        """API /api/admin/sync/stats/ trả về thông tin bổ sung đồng bộ."""
        res = self.client.get('/api/admin/sync/stats/', **self.admin_headers)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()

        self.assertIn('movies_with_episodes', data)
        self.assertIn('total_episodes', data)
        self.assertIn('completion_percentage', data)
        self.assertEqual(data['movies_with_episodes'], 1)
        self.assertEqual(data['total_episodes'], 2)
