import json
from datetime import timedelta
from django.test import TestCase
from django.utils import timezone
from django.contrib.auth.models import User
from django.core.cache import cache
from rest_framework import status
from rest_framework.test import APIClient

from core.models import Movie, Category, PromoBanner, UserProfile


class MeoPhimUpgradeTasksTestCase(TestCase):
    """
    Comprehensive test suite covering Tasks 1 to 7:
    1. Public banner retrieval and timeframe filtering (starts_at/ends_at, is_active)
    2. Admin banner PUT with strict URL validation (rejecting javascript:, data:, vbscript:, etc.)
    3. RBAC security (401/403 for unauthorized & regular non-admin users)
    4. Intent Resolver & exact taxonomy relational querying (genre, country, chieurap)
    5. Search text 'q' restricted strictly to title fields (never description/content)
    6. Whitelist of sort/order_by parameters (rejecting unrecognized params with 400)
    """

    def setUp(self):
        cache.clear()
        self.client = APIClient()

        # Regular user (non-admin, free tier)
        self.regular_user = User.objects.create_user(
            username='viewer_tester',
            email='viewer@meophim.vip',
            password='Password123!'
        )
        UserProfile.objects.get_or_create(
            user=self.regular_user,
            defaults={'role': 'user', 'tier': 'free'}
        )

        # Admin user (is_staff and is_superuser)
        self.admin_user = User.objects.create_superuser(
            username='admin_commander',
            email='admin@meophim.vip',
            password='AdminPassword123!'
        )
        UserProfile.objects.get_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'tier': 'vip'}
        )

        # Categories for taxonomy testing
        self.cat_romance = Category.objects.create(name='Tình Cảm', slug='tinh-cam', kind='genre')
        self.cat_action = Category.objects.create(name='Hành Động', slug='hanh-dong')
        self.cat_scifi = Category.objects.create(name='Viễn Tưởng', slug='vien-tuong')
        self.cat_animation = Category.objects.create(name='Hoạt Hình', slug='hoat-hinh')
        self.cat_horror = Category.objects.create(name='Kinh Dị', slug='kinh-di')
        self.cat_comedy = Category.objects.create(name='Hài Hước', slug='hai-huoc')
        self.cat_costume = Category.objects.create(name='Cổ Trang', slug='co-trang')

        # Sample Movies for Intent Resolver & Taxonomy testing
        self.movie_romance_korea = Movie.objects.create(
            name='Hạ Cánh Nơi Anh',
            origin_name='Crash Landing on You',
            slug='ha-canh-noi-anh',
            year=2020,
            views=50000,
            rating=9.5,
            country='Hàn Quốc',
            description='Phim truyền hình lãng mạn Hàn Quốc kinh điển',
            is_published=True,
        )
        self.movie_romance_korea.categories.add(self.cat_romance)

        self.movie_action_china = Movie.objects.create(
            name='Diệp Vấn 4',
            origin_name='Ip Man 4',
            slug='diep-van-4',
            year=2019,
            views=80000,
            rating=8.8,
            country='Trung Quốc',
            description='Phim võ thuật hành động mãn nhãn',
            is_published=True,
        )
        self.movie_action_china.categories.add(self.cat_action)

        self.movie_scifi_us = Movie.objects.create(
            name='Avatar: Dòng Chảy Của Nước',
            origin_name='Avatar: The Way of Water',
            slug='avatar-dong-chay-cua-nuoc',
            year=2022,
            views=120000,
            rating=9.0,
            country='Âu Mỹ',
            description='Bom tấn viễn tưởng ngoài không gian',
            is_published=True,
        )
        self.movie_scifi_us.categories.add(self.cat_scifi)

        self.movie_chieurap = Movie.objects.create(
            name='Mai',
            origin_name='Mai The Movie',
            slug='mai-chieu-rap',
            year=2024,
            views=200000,
            rating=8.5,
            country='Việt Nam',
            type='chieurap',
            is_chieurap=True,
            description='Phim chiếu rạp phá kỷ lục phòng vé',
            is_published=True,
        )
        self.movie_chieurap.categories.add(self.cat_romance)

        # Movie with "Avatar" inside description only (to test title-only restriction)
        self.movie_desc_only = Movie.objects.create(
            name='Cuộc Chiến Không Gian',
            origin_name='Space Battle',
            slug='cuoc-chien-khong-gian',
            year=2023,
            views=1000,
            rating=6.0,
            country='Âu Mỹ',
            description='Bộ phim này có đồ họa vượt trội cả Avatar và các phim khác.',
            is_published=True,
        )

    # ==========================================================================
    # 1. PUBLIC BANNER RETRIEVAL & TIMEFRAME FILTERING
    # ==========================================================================

    def test_public_banner_auto_seed_home_vip_promo(self):
        """Public endpoint GET /api/banners/home_vip_promo/ should auto-seed default banner."""
        PromoBanner.objects.filter(placement_key='home_vip_promo').delete()
        res = self.client.get('/api/banners/home_vip_promo/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()
        self.assertEqual(data['placement_key'], 'home_vip_promo')
        self.assertIn('VIP', data['title'])
        self.assertTrue(data['is_active'])

    def test_public_banner_timeframe_active(self):
        """Active banner within starts_at and ends_at returns 200."""
        now = timezone.now()
        PromoBanner.objects.create(
            placement_key='summer_sale',
            title='Summer Special Promo',
            is_active=True,
            starts_at=now - timedelta(days=2),
            ends_at=now + timedelta(days=2),
            primary_cta_url='/upgrade'
        )
        res = self.client.get('/api/banners/summer_sale/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.json()['title'], 'Summer Special Promo')

    def test_public_banner_inactive_returns_404(self):
        """Banner with is_active=False returns 404."""
        PromoBanner.objects.create(
            placement_key='disabled_promo',
            title='Disabled Promo',
            is_active=False,
            primary_cta_url='/upgrade'
        )
        res = self.client.get('/api/banners/disabled_promo/')
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

    def test_public_banner_future_starts_at_returns_404(self):
        """Banner with starts_at in the future returns 404."""
        now = timezone.now()
        PromoBanner.objects.create(
            placement_key='future_promo',
            title='Future Promo',
            is_active=True,
            starts_at=now + timedelta(days=5),
            ends_at=now + timedelta(days=10),
            primary_cta_url='/upgrade'
        )
        res = self.client.get('/api/banners/future_promo/')
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

    def test_public_banner_expired_ends_at_returns_404(self):
        """Banner with ends_at in the past returns 404."""
        now = timezone.now()
        PromoBanner.objects.create(
            placement_key='expired_promo',
            title='Expired Promo',
            is_active=True,
            starts_at=now - timedelta(days=10),
            ends_at=now - timedelta(days=1),
            primary_cta_url='/upgrade'
        )
        res = self.client.get('/api/banners/expired_promo/')
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

    # ==========================================================================
    # 2. ADMIN BANNER PUT WITH STRICT URL VALIDATION
    # ==========================================================================

    def test_admin_banner_put_rejects_javascript_url(self):
        """Admin PUT must strictly reject javascript: XSS payloads with 400 Bad Request."""
        self.client.force_authenticate(user=self.admin_user)
        payload = {
            'title': 'Hacked VIP Promo',
            'primary_cta_url': 'javascript:alert(document.cookie)',
        }
        res = self.client.put('/api/admin/banners/home_vip_promo/', payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Dangerous scheme', res.json().get('error', '') + res.json().get('detail', ''))

    def test_admin_banner_put_rejects_data_scheme_url(self):
        """Admin PUT must reject data: scheme URLs with 400 Bad Request."""
        self.client.force_authenticate(user=self.admin_user)
        payload = {
            'title': 'Data Scheme Test',
            'primary_cta_url': 'data:text/html,<script>alert(1)</script>',
        }
        res = self.client.put('/api/admin/banners/home_vip_promo/', payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_banner_put_rejects_arbitrary_insecure_scheme(self):
        """Admin PUT must reject URLs not starting with '/', 'https://', or 'http://localhost'."""
        self.client.force_authenticate(user=self.admin_user)
        payload = {
            'title': 'Insecure Scheme Test',
            'primary_cta_url': 'ftp://malicious.example.com/payload',
        }
        res = self.client.put('/api/admin/banners/home_vip_promo/', payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_banner_put_valid_relative_url(self):
        """Admin PUT accepts safe relative path starting with '/'."""
        self.client.force_authenticate(user=self.admin_user)
        payload = {
            'title': 'Nâng Cấp Gói Tháng 10',
            'primary_cta_url': '/goi-vip/thang-10',
            'secondary_cta_url': '/quyen-loi-vip',
        }
        res = self.client.put('/api/admin/banners/home_vip_promo/', payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()
        self.assertEqual(data['title'], 'Nâng Cấp Gói Tháng 10')
        self.assertEqual(data['primary_cta_url'], '/goi-vip/thang-10')

    def test_admin_banner_put_valid_https_url(self):
        """Admin PUT accepts safe external https:// URLs."""
        self.client.force_authenticate(user=self.admin_user)
        payload = {
            'title': 'Thanh Toán Qua Cổng Bảo Mật',
            'primary_cta_url': 'https://checkout.meophim.vip/order/vip',
        }
        res = self.client.put('/api/admin/banners/home_vip_promo/', payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.json()['primary_cta_url'], 'https://checkout.meophim.vip/order/vip')

    # ==========================================================================
    # 3. RBAC SECURITY (401/403 FOR UNAUTHORIZED USERS)
    # ==========================================================================

    def test_rbac_unauthenticated_admin_banners_rejected(self):
        """Unauthenticated requests to admin banner endpoints must return 401 or 403."""
        # Unauthenticated GET
        res_get = self.client.get('/api/admin/banners/')
        self.assertIn(res_get.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

        # Unauthenticated PUT
        res_put = self.client.put('/api/admin/banners/home_vip_promo/', {'title': 'Hack'}, format='json')
        self.assertIn(res_put.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

    def test_rbac_regular_user_admin_banners_forbidden(self):
        """Regular authenticated users without admin privileges must return 403 Forbidden."""
        self.client.force_authenticate(user=self.regular_user)
        res_get = self.client.get('/api/admin/banners/')
        self.assertEqual(res_get.status_code, status.HTTP_403_FORBIDDEN)

        res_put = self.client.put('/api/admin/banners/home_vip_promo/', {'title': 'Hack'}, format='json')
        self.assertEqual(res_put.status_code, status.HTTP_403_FORBIDDEN)

    def test_rbac_appearance_mutation_forbidden_for_regular_user(self):
        """Regular users attempting appearance mutations must receive 403 Forbidden."""
        self.client.force_authenticate(user=self.regular_user)
        res = self.client.put('/api/appearance/config/', {'theme_preset': 'cinema_gold'}, format='json')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_rbac_movie_mutation_forbidden_for_regular_user(self):
        """Regular users attempting movie creation must receive 401 Unauthorized or 403 Forbidden."""
        self.client.force_authenticate(user=self.regular_user)
        res = self.client.post('/api/admin-suite/movies/create/', {'name': 'Unauthorized Movie'}, format='json')
        self.assertIn(res.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

    # ==========================================================================
    # 4. TAXONOMY ROUTING & INTENT RESOLVER
    # ==========================================================================

    def test_intent_resolver_tinh_cam_resolves_exact_genre(self):
        """Search query 'phim tinh cam' or 'tình cảm' resolves to genre 'tinh-cam'."""
        cache.clear()
        res = self.client.get('/api/movies/?q=phim tinh cam')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        movies = res.json()['movies']
        slugs = [m['slug'] for m in movies]
        self.assertIn('ha-canh-noi-anh', slugs)
        self.assertNotIn('diep-van-4', slugs)

    def test_intent_resolver_hanh_dong_resolves_exact_genre(self):
        """Search query 'hành động' resolves to genre 'hanh-dong'."""
        cache.clear()
        res = self.client.get('/api/movies/?q=hành động')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        movies = res.json()['movies']
        slugs = [m['slug'] for m in movies]
        self.assertIn('diep-van-4', slugs)
        self.assertNotIn('ha-canh-noi-anh', slugs)

    def test_intent_resolver_han_quoc_resolves_country(self):
        """Search query 'phim hàn' or 'han quoc' resolves to country 'han-quoc'."""
        cache.clear()
        res = self.client.get('/api/movies/?q=phim hàn')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        movies = res.json()['movies']
        slugs = [m['slug'] for m in movies]
        self.assertIn('ha-canh-noi-anh', slugs)
        self.assertNotIn('diep-van-4', slugs)

    def test_intent_resolver_chieu_rap_resolves_chieurap(self):
        """Search query 'phim chiếu rạp' resolves to chieurap=True."""
        cache.clear()
        res = self.client.get('/api/movies/?q=phim chiếu rạp')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        movies = res.json()['movies']
        slugs = [m['slug'] for m in movies]
        self.assertIn('mai-chieu-rap', slugs)
        self.assertNotIn('avatar-dong-chay-cua-nuoc', slugs)

    def test_exact_relational_genre_filtering(self):
        """Exact relational query ?genre=tinh-cam matches category__slug."""
        cache.clear()
        res = self.client.get('/api/movies/?genre=tinh-cam')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        movies = res.json()['movies']
        slugs = [m['slug'] for m in movies]
        self.assertIn('ha-canh-noi-anh', slugs)
        self.assertNotIn('diep-van-4', slugs)

    def test_exact_country_filtering(self):
        """Query ?country=trung-quoc matches China movies."""
        cache.clear()
        res = self.client.get('/api/movies/?country=trung-quoc')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        movies = res.json()['movies']
        slugs = [m['slug'] for m in movies]
        self.assertIn('diep-van-4', slugs)
        self.assertNotIn('ha-canh-noi-anh', slugs)

    # ==========================================================================
    # 5. SEARCH TEXT 'Q' RESTRICTED STRICTLY TO TITLE FIELDS
    # ==========================================================================

    def test_search_q_matches_title_fields_only(self):
        """
        When 'q' is not an intent, search strictly matches name or origin_name.
        It must NEVER match words only located in description or content.
        """
        cache.clear()
        # Search "Avatar" -> matches Avatar title, but must NOT match movie_desc_only
        res = self.client.get('/api/movies/?q=Avatar')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        movies = res.json()['movies']
        slugs = [m['slug'] for m in movies]

        self.assertIn('avatar-dong-chay-cua-nuoc', slugs)
        self.assertNotIn('cuoc-chien-khong-gian', slugs)

    def test_search_q_does_not_leak_description(self):
        """Querying a word that only exists in description returns 0 results."""
        cache.clear()
        res = self.client.get('/api/movies/?q=vượt trội cả Avatar')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        movies = res.json()['movies']
        self.assertEqual(len(movies), 0)

    # ==========================================================================
    # 6. WHITELIST OF SORT / ORDER_BY PARAMETERS
    # ==========================================================================

    def test_sort_allowlist_valid_parameters(self):
        """Allowed sort parameters (latest, view, rating, year) return 200 OK."""
        for sort_param in ['latest', 'view', 'views', 'rating', 'year']:
            cache.clear()
            res = self.client.get(f'/api/movies/?sort={sort_param}')
            self.assertEqual(
                res.status_code,
                status.HTTP_200_OK,
                f"Sort param '{sort_param}' should be accepted with 200 OK."
            )

    def test_sort_allowlist_rejects_unrecognized_parameters(self):
        """Unrecognized sort parameters must be rejected with 400 Bad Request to prevent SQL injection."""
        malicious_inputs = [
            'id;DROP TABLE core_movie',
            'invalid_column',
            'user__password',
            'sleep(5)',
            'non_existent_field',
        ]
        for bad_sort in malicious_inputs:
            cache.clear()
            res = self.client.get(f'/api/movies/?sort={bad_sort}')
            self.assertEqual(
                res.status_code,
                status.HTTP_400_BAD_REQUEST,
                f"Malicious sort param '{bad_sort}' must return 400 Bad Request."
            )
            self.assertIn('Invalid sort parameter', res.json().get('detail', ''))
