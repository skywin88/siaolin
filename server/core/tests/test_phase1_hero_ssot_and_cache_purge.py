from pathlib import Path
import re
import uuid
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.cache_keys import (
    CURATED_DASHBOARD_STALE_KEY,
    HERO_VERSION_KEY,
    PUBLIC_HERO_BANNERS_KEY,
    invalidate_hero_caches,
    movie_detail_keys,
)
from core.models import (
    Actor,
    CommunitySectionConfig,
    HeroBannerItem,
    Movie,
    Review,
    SpotlightConfig,
    UserProfile,
)
from core.serializers import HeroBannerItemSerializer


class Phase1HeroSSOTAndCachePurgeTests(TestCase):
    """Phase 1 verification: HeroBanner SSOT, Cache-Control, pattern purge, signals, and config contracts."""

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.admin_user = User.objects.create_superuser(
            username=f"p1_admin_{uuid.uuid4().hex[:6]}",
            email='p1_admin@meophim.test',
            password='AdminPassword123!',
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'tier': 'vip', 'is_vip': True},
        )
        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.admin_headers = {'HTTP_AUTHORIZATION': f'Bearer {admin_token}'}

        self.viewer_user = User.objects.create_user(
            username=f"p1_viewer_{uuid.uuid4().hex[:6]}",
            email='p1_viewer@meophim.test',
            password='UserPassword123!',
        )
        self.movie = Movie.objects.create(
            name='Phase 1 Hero Movie',
            slug=f"phase-1-hero-movie-{uuid.uuid4().hex[:6]}",
            description='Movie description for hero banner',
            backdrop_url='https://cdn.example.com/backdrop.jpg',
            poster_url='https://cdn.example.com/poster.jpg',
            is_published=True,
            isMovie=True,
        )

    def tearDown(self):
        cache.clear()

    def test_hero_banner_serializer_backdrop_url_ssot(self):
        ser = HeroBannerItemSerializer(
            data={
                'movie': str(self.movie._id),
                'title': 'Custom Hero Slide',
                'hero_backdrop_url': 'https://cdn.example.com/master-hero.jpg',
                'hero_focal_x': 50,
                'hero_focal_y': 25,
                'is_active': True,
            }
        )
        self.assertTrue(ser.is_valid(), f"Serializer errors: {ser.errors}")
        banner = ser.save()

        self.assertEqual(banner.hero_backdrop_url, 'https://cdn.example.com/master-hero.jpg')
        data = HeroBannerItemSerializer(banner).data
        self.assertEqual(data.get('hero_backdrop_url'), 'https://cdn.example.com/master-hero.jpg')
        self.assertEqual(data.get('hero_focal_x'), 50)
        self.assertEqual(data.get('hero_focal_y'), 25)

        # Unsafe scheme must still be rejected
        bad_ser = HeroBannerItemSerializer(
            banner,
            data={'hero_backdrop_url': 'javascript:alert(1)'},
            partial=True,
        )
        self.assertFalse(bad_ser.is_valid())
        self.assertIn('hero_backdrop_url', bad_ser.errors)

    def test_admin_update_hero_media_auto_creates_banner_from_movie_uuid(self):
        self.assertFalse(HeroBannerItem.objects.filter(movie=self.movie).exists())

        url = f"/api/admin/hero-banners/{self.movie._id}/media/"
        res = self.client.patch(
            url,
            {
                'mobile_backdrop_url': 'https://cdn.example.com/auto-created-mobile.jpg',
                'hero_focal_x': 42,
                'hero_focal_y': 28,
            },
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(res.status_code, 200, res.content)
        banner = HeroBannerItem.objects.filter(movie=self.movie).first()
        self.assertIsNotNone(banner)
        self.assertEqual(banner.title, self.movie.name)
        self.assertEqual(banner.hero_mobile_backdrop_url, 'https://cdn.example.com/auto-created-mobile.jpg')

        # Repeating with the same Movie UUID reuses the same HeroBannerItem without duplication
        res2 = self.client.patch(
            url,
            {'hero_backdrop_url': 'https://cdn.example.com/updated-desktop.jpg'},
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(res2.status_code, 200, res2.content)
        self.assertEqual(HeroBannerItem.objects.filter(movie=self.movie).count(), 1)
        banner.refresh_from_db()
        self.assertEqual(banner.hero_backdrop_url, 'https://cdn.example.com/updated-desktop.jpg')

        # Unknown UUID still returns 404
        res_404 = self.client.patch(
            f"/api/admin/hero-banners/{uuid.uuid4()}/media/",
            {'hero_backdrop_url': 'https://cdn.example.com/missing.jpg'},
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(res_404.status_code, 404)

    def test_public_hero_banners_and_dashboard_curated_cache_control_headers(self):
        expected_cc = 'public, max-age=0, s-maxage=2, stale-while-revalidate=10, must-revalidate'

        r_hero = self.client.get('/api/hero-banners/')
        self.assertEqual(r_hero.status_code, 200)
        self.assertEqual(r_hero.headers.get('Cache-Control'), expected_cc)

        r_dash_miss = self.client.get('/api/movies/dashboard-curated/')
        self.assertEqual(r_dash_miss.status_code, 200)
        self.assertEqual(r_dash_miss.headers.get('Cache-Control'), expected_cc)

        r_dash_hit = self.client.get('/api/movies/dashboard-curated/')
        self.assertEqual(r_dash_hit.status_code, 200)
        self.assertEqual(r_dash_hit.headers.get('Cache-Control'), expected_cc)

    def test_invalidate_hero_caches_clears_slot_patterns_stale_key_and_bumps_version(self):
        slot_key_1 = 'curated_dashboard_home_slot_3m_12345_hv_100_cv_1'
        slot_key_2 = 'curated_dashboard_home_slot_3m_99999_hv_100_cv_2'
        lock_key = 'lock_curated_dashboard_home_slot_3m_12345_hv_100_cv_1'
        ranking_key = 'appearance_community_ranking_v1_7d_cv1'

        cache.set(slot_key_1, {'hero': []}, timeout=300)
        cache.set(slot_key_2, {'hero': []}, timeout=300)
        cache.set(lock_key, '1', timeout=300)
        cache.set(ranking_key, {'top': []}, timeout=300)
        cache.set(CURATED_DASHBOARD_STALE_KEY, {'hero': ['stale']}, timeout=300)
        cache.set(PUBLIC_HERO_BANNERS_KEY, {'items': []}, timeout=300)
        cache.set(HERO_VERSION_KEY, 100, timeout=300)

        returned_keys = invalidate_hero_caches()

        self.assertIsNone(cache.get(slot_key_1))
        self.assertIsNone(cache.get(slot_key_2))
        self.assertIsNone(cache.get(lock_key))
        self.assertIsNone(cache.get(ranking_key))
        self.assertIsNone(cache.get(CURATED_DASHBOARD_STALE_KEY))
        self.assertIsNone(cache.get(PUBLIC_HERO_BANNERS_KEY))
        self.assertGreater(int(cache.get(HERO_VERSION_KEY)), 100)
        self.assertIn('curated_dashboard_home_slot_3m_*', returned_keys)
        self.assertIn(CURATED_DASHBOARD_STALE_KEY, returned_keys)

    @override_settings(EDGE_SYNC_URL='https://edge.meophim.vip', SERVER_ROLE='core')
    def test_sync_signals_for_spotlight_community_actor_review_watch_together(self):
        with patch('core.tasks.dispatch_sync_purge_task.delay') as mock_delay:
            # 1. SpotlightConfig
            cache.set(CURATED_DASHBOARD_STALE_KEY, {'stale': True}, timeout=300)
            cache.set('curated_dashboard_home_slot_3m_777_hv_0_cv_0', {'stale': True}, timeout=300)
            with self.captureOnCommitCallbacks(execute=True):
                spotlight = SpotlightConfig.get_solo()
                spotlight.title = 'Spotlight Updated'
                spotlight.save()
            self.assertIsNone(cache.get(CURATED_DASHBOARD_STALE_KEY))
            self.assertIsNone(cache.get('curated_dashboard_home_slot_3m_777_hv_0_cv_0'))
            self.assertGreaterEqual(mock_delay.call_count, 1)

            # 2. CommunitySectionConfig
            mock_delay.reset_mock()
            cache.clear()
            cache.set(CURATED_DASHBOARD_STALE_KEY, {'stale': True}, timeout=300)
            with self.captureOnCommitCallbacks(execute=True):
                comm = CommunitySectionConfig.get_solo()
                comm.title = 'Community Updated'
                comm.save()
            self.assertIsNone(cache.get(CURATED_DASHBOARD_STALE_KEY))
            self.assertEqual(mock_delay.call_count, 1)

            # 3. Actor (save + delete)
            mock_delay.reset_mock()
            cache.clear()
            actor = Actor.objects.create(name='Actor Sync Test', slug=f"actor-sync-{uuid.uuid4().hex[:6]}")
            cache.set('actors_list__1', {'actors': []}, timeout=300)
            cache.set(f"actor_detail_{actor._id}", {'name': 'old'}, timeout=300)
            with self.captureOnCommitCallbacks(execute=True):
                actor.name = 'Actor Sync Updated'
                actor.save()
            self.assertIsNone(cache.get('actors_list__1'))
            self.assertIsNone(cache.get(f"actor_detail_{actor._id}"))
            self.assertGreaterEqual(mock_delay.call_count, 1)

            # 4. Review (save + delete)
            mock_delay.reset_mock()
            cache.clear()
            detail_keys = movie_detail_keys(movie_id=str(self.movie._id), slug=self.movie.slug)
            for k in detail_keys:
                cache.set(k, {'stale': True}, timeout=300)
            rev_key = f"reviews_movie_{self.movie._id}_p1"
            cache.set(rev_key, {'reviews': []}, timeout=300)
            with self.captureOnCommitCallbacks(execute=True):
                review = Review.objects.create(
                    movie=self.movie,
                    user=self.viewer_user,
                    name=self.viewer_user.username,
                    rating=5,
                    comment='Tuyệt vời!',
                )
            for k in detail_keys:
                self.assertIsNone(cache.get(k))
            self.assertIsNone(cache.get(rev_key))
            self.assertGreaterEqual(mock_delay.call_count, 1)

            mock_delay.reset_mock()
            cache.clear()
            cache.set(rev_key, {'reviews': []}, timeout=300)
            with self.captureOnCommitCallbacks(execute=True):
                review.delete()
            self.assertIsNone(cache.get(rev_key))
            self.assertGreaterEqual(mock_delay.call_count, 1)

            # 5. WatchTogetherSetting
            mock_delay.reset_mock()
            cache.clear()
            from watch_together.models import WatchTogetherSetting
            with self.captureOnCommitCallbacks(execute=True):
                wt_cfg = WatchTogetherSetting.get_solo()
            mock_delay.reset_mock()
            cache.clear()
            with patch('watch_together.settings_cache.invalidate_watch_settings_cache') as mock_wt_inv:
                with self.captureOnCommitCallbacks(execute=True):
                    wt_cfg.max_rooms_per_user = 4
                    wt_cfg.save()
            mock_wt_inv.assert_called_once()
            self.assertEqual(mock_delay.call_count, 1)

    @override_settings(EDGE_SYNC_URL='https://edge.meophim.vip', SERVER_ROLE='core')
    def test_user_profile_tier_change_clears_session_cache_and_dispatches_sync_without_revoking_jwt(self):
        profile = UserProfile.objects.get(user=self.viewer_user)
        uid = self.viewer_user.id
        profile_key = f"user_profile_{uid}"
        session_key_u = f"user_session_{uid}"
        session_key_c = f"user_session:{uid}"
        cache.set(profile_key, {'tier': 'free'}, timeout=300)
        cache.set(session_key_u, {'tier': 'free'}, timeout=300)
        cache.set(session_key_c, {'tier': 'free'}, timeout=300)

        with patch('core.tasks.dispatch_sync_purge_task.delay') as mock_delay:
            with self.captureOnCommitCallbacks(execute=True):
                profile.tier = 'vip'
                profile.is_vip = True
                profile.save()

        self.assertIsNone(cache.get(profile_key))
        self.assertIsNone(cache.get(session_key_u))
        self.assertIsNone(cache.get(session_key_c))
        self.assertIsNone(cache.get(f"revoked_user_{uid}"))
        self.assertIsNone(cache.get(f"revoked_users:{uid}"))
        mock_delay.assert_called_once()
        call_kwargs = mock_delay.call_args.kwargs
        self.assertIn('user_tier', call_kwargs.get('tags', []))
        self.assertIn(session_key_u, call_kwargs.get('cache_keys', []))
        self.assertIn(profile_key, call_kwargs.get('cache_keys', []))

    def test_client_and_nginx_config_contracts(self):
        repo_root = Path(__file__).resolve().parents[3]

        phimhay_text = (repo_root / 'client' / 'pages' / 'phimhay.tsx').read_text(encoding='utf-8')
        self.assertIn("'public, s-maxage=2, stale-while-revalidate=10'", phimhay_text)
        self.assertNotIn('s-maxage=30, stale-while-revalidate=120', phimhay_text)

        taxonomy_text = (repo_root / 'client' / 'utils' / 'taxonomyCache.ts').read_text(encoding='utf-8')
        self.assertIn('TAXONOMY_RAM_TTL_MS = 60_000', taxonomy_text)
        self.assertIn('TAXONOMY_RAM_TTL_MS', taxonomy_text)

        nginx_text = (repo_root / 'deploy' / 'nginx_meophim.conf').read_text(encoding='utf-8')
        api_blocks = re.findall(r'location /api/\s*\{[\s\S]*?\n    \}', nginx_text)
        self.assertEqual(len(api_blocks), 2)
        for blk in api_blocks:
            self.assertIn('proxy_cache_valid 200 2s;', blk)
            self.assertNotIn('proxy_cache_valid 200 30s;', blk)
            self.assertIn('$http_x_admin_bypass', blk)

        ssr_blocks = re.findall(r'location ~ \^/\(\|phimhay\|loc-phim\|movie/\.\+\)\$\s*\{[\s\S]*?\n    \}', nginx_text)
        self.assertEqual(len(ssr_blocks), 2)
        for blk in ssr_blocks:
            self.assertIn('proxy_cache_valid 200 2s;', blk)
            self.assertNotIn('proxy_cache_valid 200 60s;', blk)
            self.assertIn('$http_x_admin_bypass', blk)
