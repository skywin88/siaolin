from unittest import mock
from django.test import TestCase
from django.contrib.auth.models import User
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import Movie, Episode, EpisodeServer, UserProfile
from core.services.crawler_service import ZeroCostMovieCrawler


class BackendArchitectL9Tests(TestCase):
    def setUp(self):
        self.client = APIClient()

        # 1. Admin user
        self.admin_user = User.objects.create_user(
            username='admin_boss',
            email='admin_boss@meophim.vip',
            password='Password123!',
            is_staff=True,
        )
        self.admin_profile, _ = UserProfile.objects.get_or_create(
            user=self.admin_user,
            defaults={'role': 'admin'}
        )
        self.admin_profile.role = 'admin'
        self.admin_profile.save()

        # 2. Normal user
        self.normal_user = User.objects.create_user(
            username='normal_user',
            email='normal_user@meophim.vip',
            password='Password123!',
        )
        self.normal_profile, _ = UserProfile.objects.get_or_create(
            user=self.normal_user,
            defaults={'role': 'user'}
        )
        self.normal_profile.role = 'user'
        self.normal_profile.save()

        self.crawler = ZeroCostMovieCrawler(timeout=5)

    def test_01_admin_login_returns_access_and_refresh_and_sets_cookies(self):
        """Kiểm tra adminLoginView sinh cả access và refresh token, đồng thời set HttpOnly cookies."""
        resp = self.client.post('/api/admin/auth/login/', {
            'username': 'admin_boss',
            'password': 'Password123!',
        }, format='json')

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn('token', data)
        self.assertIn('refresh', data)
        self.assertIn('refresh_token', data)
        self.assertEqual(data['role'], 'admin')

        # Kiểm tra cookies
        self.assertIn('access_token', resp.cookies)
        self.assertIn('refresh_token', resp.cookies)
        self.assertEqual(resp.cookies['access_token']['max-age'], 3600)
        self.assertEqual(resp.cookies['refresh_token']['max-age'], 7 * 86400)
        self.assertTrue(resp.cookies['access_token']['httponly'])
        self.assertTrue(resp.cookies['refresh_token']['httponly'])

    def test_02_admin_refresh_token_view_authorized_and_rbac(self):
        """Kiểm tra adminRefreshTokenView hoạt động với admin và chặn normal user."""
        admin_refresh = RefreshToken.for_user(self.admin_user)
        admin_refresh_str = str(admin_refresh)

        # 1. Admin refresh qua body (/api/admin/auth/refresh/)
        resp = self.client.post('/api/admin/auth/refresh/', {
            'refresh': admin_refresh_str,
        }, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('token', resp.json())
        self.assertIn('access', resp.json())
        self.assertIn('access_token', resp.cookies)

        # 2. Admin refresh qua Cookie (/api/admin-suite/auth/refresh/)
        self.client.cookies['refresh_token'] = admin_refresh_str
        resp_cookie = self.client.post('/api/admin-suite/auth/refresh/', {}, format='json')
        self.assertEqual(resp_cookie.status_code, 200)
        self.assertIn('token', resp_cookie.json())
        self.client.cookies.clear()

        # 3. Normal user refresh -> Bị từ chối 403 Forbidden
        user_refresh = RefreshToken.for_user(self.normal_user)
        resp_user = self.client.post('/api/admin/auth/refresh/', {
            'refresh': str(user_refresh),
        }, format='json')
        self.assertEqual(resp_user.status_code, 403)
        self.assertIn('Quản Trị Viên', resp_user.json().get('detail', ''))

        # 4. Refresh token không hợp lệ -> 401
        resp_invalid = self.client.post('/api/admin/auth/refresh/', {
            'refresh': 'invalid.token.payload',
        }, format='json')
        self.assertEqual(resp_invalid.status_code, 401)

    def test_03_crawler_prevent_swallowing_episodes_across_seasons(self):
        """
        Kiểm tra Crawler chống nuốt tập giữa các phần (Seasons):
        - Phim bộ: Không gộp theo tmdb_id nếu slug khác nhau.
        - Phim lẻ: Cho phép gộp theo tmdb_id.
        """
        # Tạo Phim bộ Season 1
        s1 = Movie.objects.create(
            name="Loki Phần 1",
            origin_name="Loki",
            slug="loki-phan-1",
            year=2021,
            release_year=2021,
            type="series",
            isMovie=False,
            tmdb_id="84958",
        )

        # 1. Tìm Season 1 theo slug -> Khớp
        match_s1 = self.crawler.find_canonical_movie(
            slug="loki-phan-1",
            movie_type="series",
            isMovie=False,
        )
        self.assertIsNotNone(match_s1)
        self.assertEqual(match_s1.pk, s1.pk)

        # 2. Season 2 có slug khác nhưng chung tmdb_id '84958'
        # TUYỆT ĐỐI KHÔNG GỘP vào Season 1!
        match_s2 = self.crawler.find_canonical_movie(
            tmdb_id="84958",
            slug="loki-phan-2",
            origin_name="Loki",
            release_year=2023,
            movie_type="series",
            isMovie=False,
        )
        self.assertIsNone(match_s2, "Phim bộ khác slug chung tmdb_id KHÔNG ĐƯỢC gộp vào Season 1!")

        # 3. Phim lẻ: Cùng tmdb_id khác slug thì ĐƯỢC gộp
        single_movie = Movie.objects.create(
            name="Inception 2010",
            origin_name="Inception",
            slug="inception-2010",
            year=2010,
            release_year=2010,
            type="single",
            isMovie=True,
            tmdb_id="27205",
        )
        match_single = self.crawler.find_canonical_movie(
            tmdb_id="27205",
            slug="inception-alternate-slug",
            origin_name="Inception",
            release_year=2010,
            movie_type="single",
            isMovie=True,
        )
        self.assertIsNotNone(match_single)
        self.assertEqual(match_single.pk, single_movie.pk)

    def test_04_jit_self_healing_when_watching_empty_episodes(self):
        """
        Kiểm tra cơ chế JIT Self-Healing khi người dùng xem phim bộ hoặc phim có total_episodes > 0
        nhưng hiện tại DB có 0 tập -> Tự động gọi sync_movie_detail.
        """
        movie = Movie.objects.create(
            name="Phim Bộ Rỗng Tập",
            origin_name="Empty Series",
            slug="phim-bo-rong-tap",
            year=2026,
            release_year=2026,
            type="series",
            isMovie=False,
            episode_total="16",
        )

        with mock.patch('core.services.kkphim_sync_service.sync_movie_detail') as mock_sync:
            # Tạo 1 tập phim giả lập được sinh ra khi sync_movie_detail chạy
            def fake_sync(slug):
                server = EpisodeServer.objects.create(movie=movie, server_name='Server 1')
                Episode.objects.create(
                    movie=movie,
                    server=server,
                    name='Tập 1',
                    slug='tap-1',
                    number=1,
                    hls_url='https://cdn.example.com/tap1.m3u8',
                    is_active=True,
                )
                return True

            mock_sync.side_effect = fake_sync

            resp = self.client.get(f'/api/movies/{movie.slug}/')
            self.assertEqual(resp.status_code, 200)
            mock_sync.assert_called_with('phim-bo-rong-tap')

            # Kiểm tra tập phim đã được nạp
            self.assertEqual(Episode.objects.filter(movie=movie, is_active=True).count(), 1)

    def test_05_repair_empty_episodes_command(self):
        """Kiểm tra command repair_empty_episodes chạy an toàn với --dry-run và --limit."""
        from django.core.management import call_command
        from io import StringIO

        # Tạo 2 phim rỗng tập có sync_status='OK'
        m1 = Movie.objects.create(
            name="Phim Rỗng 1",
            slug="phim-rong-1",
            year=2026,
            sync_status="OK",
            type="series",
            isMovie=False,
        )
        m2 = Movie.objects.create(
            name="Phim Rỗng 2",
            slug="phim-rong-2",
            year=2026,
            sync_status="OK",
            type="single",
            isMovie=True,
        )

        out = StringIO()
        # Chạy --dry-run
        call_command('repair_empty_episodes', '--dry-run', '--limit', '10', stdout=out)
        output = out.getvalue()
        self.assertIn('[CHẾ ĐỘ MÔ PHỎNG --dry-run]', output)
        self.assertIn('phim-rong-1', output)
        self.assertIn('phim-rong-2', output)

        # Chạy thực tế có mock sync_movie_detail
        with mock.patch('core.management.commands.repair_empty_episodes.sync_movie_detail') as mock_sync:
            mock_sync.return_value = {'ok': True, 'sync_status': 'OK'}
            out_real = StringIO()
            call_command('repair_empty_episodes', '--limit', '2', stdout=out_real)
            output_real = out_real.getvalue()
            self.assertIn('BÁO CÁO TỔNG KẾT CHỮA LÀNH PHIM RỖNG TẬP', output_real)
            self.assertEqual(mock_sync.call_count, 2)
