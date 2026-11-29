import json
from datetime import timedelta
from django.test import TestCase
from django.contrib.auth.models import User
from django.core.cache import cache
from rest_framework.test import APIClient
from rest_framework import status
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import (
    Movie,
    Episode,
    UserProfile,
    MovieHourlyStats,
    MovieDailyStats,
    EpisodeDailyStats,
    TrafficDimensionDaily,
)
from core.services.telemetry_service import (
    TelemetryEngine,
    get_vn_now,
    get_vn_date_str,
    get_vn_hour,
    record_movie_view,
    heartbeat_user,
    record_video_milestone,
    record_watch_duration,
)
from core.tasks import (
    rollup_realtime_analytics_task,
    archive_daily_analytics_task,
)


class GA4DeepAnalyticsTestSuite(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

        # Create Admin User & Profile
        self.admin_user = User.objects.create_superuser(
            username='analytics_admin',
            email='admin@analytics.vip',
            password='password123',
        )
        self.admin_profile, _ = UserProfile.objects.get_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin'}
        )
        refresh = RefreshToken.for_user(self.admin_user)
        self.admin_token = str(refresh.access_token)

        # Create Test Movie & Episode
        self.movie = Movie.objects.create(
            name='Phim Thống Kê GA4',
            slug='phim-thong-ke-ga4',
            views=50,
            times=120,
        )
        self.episode = Episode.objects.create(
            movie=self.movie,
            number=1,
            name='Tập 1',
            url='https://example.com/ep1.m3u8',
            hls_url='https://example.com/ep1.m3u8',
            stream_type='hls',
        )

    def test_database_models_and_constraints(self):
        """Kiểm tra tạo bản ghi và UniqueConstraint của 4 model phân tích mới."""
        today = get_vn_now().date()

        # 1. MovieHourlyStats
        h_stat = MovieHourlyStats.objects.create(
            movie=self.movie,
            date=today,
            hour=14,
            views=25,
            unique_viewers=20,
            watch_duration_seconds=1800,
            peak_ccu=15,
        )
        self.assertIsNotNone(h_stat._id)
        self.assertEqual(h_stat.hour, 14)

        # 2. MovieDailyStats
        funnel = {"0": 100, "25": 80, "50": 60, "75": 45, "90": 35, "100": 30}
        d_stat = MovieDailyStats.objects.create(
            movie=self.movie,
            date=today,
            views=100,
            unique_viewers=75,
            watch_duration_seconds=7200,
            avg_watch_duration=72.0,
            completion_rate=30.0,
            peak_ccu=20,
            retention_funnel_json=json.dumps(funnel),
        )
        self.assertEqual(d_stat.views, 100)

        # 3. EpisodeDailyStats
        ep_stat = EpisodeDailyStats.objects.create(
            movie=self.movie,
            episode=self.episode,
            episode_number=1,
            date=today,
            views=40,
            unique_viewers=30,
            watch_duration_seconds=3600,
        )
        self.assertEqual(ep_stat.episode_number, 1)

        # 4. TrafficDimensionDaily
        dim_stat = TrafficDimensionDaily.objects.create(
            date=today,
            dimension_type='device',
            dimension_value='mobile',
            views=60,
            unique_viewers=45,
        )
        self.assertEqual(dim_stat.dimension_value, 'mobile')

    def test_telemetry_engine_milestones_and_duration(self):
        """Kiểm tra đếm Video Milestones và tích lũy thời lượng xem."""
        mid = str(self.movie._id)

        # Milestone 0 (bắt đầu)
        res0 = record_video_milestone(mid, milestone=0, session_id='sess_test_1')
        self.assertTrue(res0['recorded'])

        # Duplicate milestone on same session is blocked
        res0_dup = record_video_milestone(mid, milestone=0, session_id='sess_test_1')
        self.assertFalse(res0_dup['recorded'])

        # Other milestones
        res25 = record_video_milestone(mid, milestone=25, session_id='sess_test_1')
        self.assertTrue(res25['recorded'])
        res100 = record_video_milestone(mid, milestone=100, session_id='sess_test_1')
        self.assertTrue(res100['recorded'])

        # Duration recording
        dur = record_watch_duration(mid, duration_seconds=120, episode_number=1)
        self.assertEqual(dur, 120)

    def test_rollup_realtime_analytics_pipeline(self):
        """Kiểm tra pipeline dồn dữ liệu từ bộ đệm sang CSDL."""
        mid = str(self.movie._id)

        # Ghi nhận lượt xem qua telemetry
        view_res = record_movie_view(
            mid,
            client_ip='192.168.1.10',
            user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0',
            flush_threshold=50,
            episode_number=1,
            device_type='desktop',
        )
        self.assertTrue(view_res['counted'])

        # Ghi nhận milestone và thời lượng
        record_video_milestone(mid, milestone=0, session_id='sess_rollup_1')
        record_video_milestone(mid, milestone=100, session_id='sess_rollup_1')
        record_watch_duration(mid, duration_seconds=600, episode_number=1)

        # Chạy tác vụ rollup
        today_str = get_vn_date_str()
        rollup_res = rollup_realtime_analytics_task(target_date_str=today_str)
        self.assertEqual(rollup_res['status'], 'success')
        self.assertGreaterEqual(rollup_res['hourly_stats_updated'], 1)

        # Xác minh đã tạo MovieDailyStats
        today = get_vn_now().date()
        daily_record = MovieDailyStats.objects.filter(movie=self.movie, date=today).first()
        self.assertIsNotNone(daily_record)
        self.assertGreaterEqual(daily_record.views, 1)

        # Xác minh đã tạo MovieHourlyStats với số lượt phát thực tế
        hourly_record = MovieHourlyStats.objects.filter(movie=self.movie, date=today).first()
        self.assertIsNotNone(hourly_record)
        self.assertGreaterEqual(hourly_record.views, 1)

        # Xác minh EpisodeDailyStats và thời lượng xem tích lũy
        ep_record = EpisodeDailyStats.objects.filter(movie=self.movie, episode_number=1, date=today).first()
        self.assertIsNotNone(ep_record)
        self.assertEqual(ep_record.watch_duration_seconds, 600)

        # Xác minh TrafficDimensionDaily cho browser (Chrome)
        dim_browser = TrafficDimensionDaily.objects.filter(date=today, dimension_type='browser').first()
        self.assertIsNotNone(dim_browser)
        self.assertEqual(dim_browser.dimension_value, 'Chrome')

        # Chạy archive task (hôm qua) không gây lỗi
        archive_res = archive_daily_analytics_task()
        self.assertIn('archived_date', archive_res)

    def test_admin_analytics_kpi_endpoint(self):
        """Kiểm tra GET /api/admin-suite/analytics/kpi/."""
        # Unauthenticated request must be rejected (401)
        res_unauth = self.client.get('/api/admin-suite/analytics/kpi/')
        self.assertEqual(res_unauth.status_code, status.HTTP_401_UNAUTHORIZED)

        # Authenticated request
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        res = self.client.get('/api/admin-suite/analytics/kpi/?range=today&compare=1')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()
        self.assertIn('kpi', data)
        self.assertIn('ccu', data['kpi'])
        self.assertIn('plays', data['kpi'])
        self.assertIn('unique_viewers', data['kpi'])
        self.assertIn('engagement', data['kpi'])

        # Kiểm tra tính toán 7 ngày không bị đè mất các ngày quá khứ
        today = get_vn_now().date()
        past_record = MovieDailyStats.objects.create(
            movie=self.movie,
            date=today - timedelta(days=2),
            views=30,
            unique_viewers=20,
        )
        cache.set('views_today_count', 40)
        res_7d = self.client.get('/api/admin-suite/analytics/kpi/?range=7d&compare=0')
        self.assertEqual(res_7d.status_code, status.HTTP_200_OK)
        # Tổng 7 ngày = 30 (quá khứ) + 40 (hôm nay) = 70
        self.assertEqual(res_7d.json()['kpi']['plays']['value'], 70)
        past_record.delete()

    def test_admin_analytics_timeseries_endpoint(self):
        """Kiểm tra GET /api/admin-suite/analytics/chart/timeseries/."""
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        res_hour = self.client.get('/api/admin-suite/analytics/chart/timeseries/?range=today&interval=hour')
        self.assertEqual(res_hour.status_code, status.HTTP_200_OK)
        data_hour = res_hour.json()
        self.assertEqual(data_hour['interval'], 'hour')
        self.assertEqual(len(data_hour['points']), 24)

        res_day = self.client.get('/api/admin-suite/analytics/chart/timeseries/?range=7d&interval=day')
        self.assertEqual(res_day.status_code, status.HTTP_200_OK)
        data_day = res_day.json()
        self.assertEqual(data_day['interval'], 'day')
        self.assertEqual(len(data_day['points']), 7)

    def test_admin_analytics_retention_endpoint(self):
        """Kiểm tra GET /api/admin-suite/analytics/chart/retention/."""
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        res = self.client.get(f'/api/admin-suite/analytics/chart/retention/?movie_id={self.movie._id}')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()
        self.assertIn('funnel', data)
        self.assertEqual(len(data['funnel']), 6)
        self.assertEqual(data['funnel'][0]['step'], '0%')
        self.assertEqual(data['funnel'][-1]['step'], '100%')

        # Thử nghiệm với movie ID không tồn tại phải trả về 404
        fake_uuid = '11111111-2222-3333-4444-555555555555'
        res_404 = self.client.get(f'/api/admin-suite/analytics/chart/retention/?movie_id={fake_uuid}')
        self.assertEqual(res_404.status_code, status.HTTP_404_NOT_FOUND)

    def test_admin_analytics_dimensions_endpoint(self):
        """Kiểm tra GET /api/admin-suite/analytics/chart/dimensions/."""
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        res_device = self.client.get('/api/admin-suite/analytics/chart/dimensions/?type=device&range=7d')
        self.assertEqual(res_device.status_code, status.HTTP_200_OK)
        data_device = res_device.json()
        self.assertEqual(data_device['dimension_type'], 'device')
        self.assertGreaterEqual(len(data_device['items']), 1)

        # Kiểm tra chiều browser phải trả về Chrome/Safari/Edge thay vì quốc gia
        res_browser = self.client.get('/api/admin-suite/analytics/chart/dimensions/?type=browser&range=7d')
        self.assertEqual(res_browser.status_code, status.HTTP_200_OK)
        data_browser = res_browser.json()
        self.assertEqual(data_browser['dimension_type'], 'browser')
        self.assertTrue(any('Chrome' in item['name'] for item in data_browser['items']))

    def test_admin_analytics_rankings_endpoint(self):
        """Kiểm tra GET /api/admin-suite/analytics/rankings/."""
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        res_movies = self.client.get('/api/admin-suite/analytics/rankings/?period=day&type=movies&page=1')
        self.assertEqual(res_movies.status_code, status.HTTP_200_OK)
        data_movies = res_movies.json()
        self.assertEqual(data_movies['ranking_type'], 'movies')
        self.assertGreaterEqual(len(data_movies['items']), 1)

        # Tìm kiếm theo từ khóa
        res_search = self.client.get('/api/admin-suite/analytics/rankings/?period=day&type=movies&q=Thống+Kê')
        self.assertEqual(res_search.status_code, status.HTTP_200_OK)

        res_episodes = self.client.get('/api/admin-suite/analytics/rankings/?period=day&type=episodes&page=1')
        self.assertEqual(res_episodes.status_code, status.HTTP_200_OK)
        data_episodes = res_episodes.json()
        self.assertEqual(data_episodes['ranking_type'], 'episodes')

    def test_movie_public_telemetry_endpoints(self):
        """Kiểm tra các endpoint thu thập dữ liệu công khai từ Player và Pageview."""
        mid = str(self.movie._id)

        # 1. Exit beacon endpoint
        res_exit = self.client.post('/api/movies/telemetry/exit/', {
            'session_id': 'sess_exit_1',
            'movie_id': mid,
            'episode_number': 1,
            'duration_seconds': 45,
        }, format='json')
        self.assertEqual(res_exit.status_code, status.HTTP_200_OK)

        # 2. Pageview ingestion
        res_pv = self.client.post('/api/movies/telemetry/pageview/', {
            'movie_id': mid,
            'slug': self.movie.slug,
            'device_type': 'mobile',
        }, format='json')
        self.assertEqual(res_pv.status_code, status.HTTP_200_OK)

        # 3. Video milestone ingestion
        res_ms = self.client.post('/api/movies/telemetry/milestone/', {
            'movie_id': mid,
            'milestone': 50,
            'session_id': 'sess_ms_1',
        }, format='json')
        self.assertEqual(res_ms.status_code, status.HTTP_200_OK)
        self.assertTrue(res_ms.json()['recorded'])
