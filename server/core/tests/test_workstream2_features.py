import json
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from core.cache_keys import (
    APPEARANCE_CONFIG_KEY,
    GLOBAL_TAXONOMY_KEY,
    PUBLIC_SITE_CONFIG_KEY,
    SITE_BOOTSTRAP_KEY,
    invalidate_ads_caches,
)
from core.models import (
    Advertisement,
    Category,
    HeroBannerItem,
    Movie,
    SITE_THEME_PRESETS,
    ServerNode,
    SiteAppearanceConfig,
    SystemSetting,
    UserProfile,
)
from core.serializers import AdvertisementSerializer, HeroBannerItemSerializer
from core.write_serializers import (
    AdminSystemSettingsWriteSerializer,
    AdvertisementAdminWriteSerializer,
)


class _FakeResponse:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class Workstream2BackendTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='viewer_ws2', password='Password123!')
        UserProfile.objects.update_or_create(user=self.user, defaults={'role': 'user'})
        self.user.refresh_from_db()

        self.editor = User.objects.create_user(username='editor_ws2', password='Password123!')
        UserProfile.objects.update_or_create(user=self.editor, defaults={'role': 'editor'})
        self.editor.refresh_from_db()

        self.admin = User.objects.create_user(username='admin_ws2', password='Password123!', is_staff=True)
        UserProfile.objects.update_or_create(user=self.admin, defaults={'role': 'admin'})
        self.admin.refresh_from_db()

        self.superadmin = User.objects.create_user(
            username='superadmin_ws2',
            password='Password123!',
            is_staff=True,
            is_superuser=True,
        )
        UserProfile.objects.update_or_create(user=self.superadmin, defaults={'role': 'superadmin'})
        self.superadmin.refresh_from_db()

    def tearDown(self):
        cache.clear()

    # ------------------------------------------------------------------
    # 1. Ads Dimensions, Object Fit, Layout Placements & Popunder Config
    # ------------------------------------------------------------------
    def test_ad_dimensions_4k_and_object_fit_serializer_and_placements(self):
        ser = AdvertisementAdminWriteSerializer(data={
            'title': '4K Hero Banner Ad',
            'placement': 'banner',
            'position': 'banner',
            'media_type': 'image',
            'media_url': 'https://cdn.example.com/banner-1980x1000.webp',
            'target_url': 'https://partner.example.com/promo',
            'vast_url': 'https://ads.example.com/vast.xml',
            'object_fit': 'cover',
            'width_px': 1980,
            'height_px': 1000,
            'max_width_px': 2560,
            'slot_config': {'pages': ['home', 'movie']},
            'exclude_paths': '/watch,/login',
            'is_active': True,
        })
        self.assertTrue(ser.is_valid(), ser.errors)
        ad = ser.save()
        self.assertEqual(ad.width_px, 1980)
        self.assertEqual(ad.height_px, 1000)
        self.assertEqual(ad.max_width_px, 2560)
        self.assertEqual(ad.object_fit, 'cover')

        # Out-of-bounds dimensions and invalid object_fit fail cleanly
        bad_ser = AdvertisementAdminWriteSerializer(data={
            'title': 'Invalid Dimensions',
            'placement': 'banner',
            'media_type': 'image',
            'media_url': 'https://cdn.example.com/a.webp',
            'width_px': 5000,
            'object_fit': 'stretch_invalid',
        })
        self.assertFalse(bad_ser.is_valid())
        self.assertIn('width_px', bad_ser.errors)
        self.assertIn('object_fit', bad_ser.errors)

        # AdvertisementSerializer exposes object_fit
        admin_ser_data = AdvertisementSerializer(ad).data
        self.assertEqual(admin_ser_data['object_fit'], 'cover')

        # Layout placements include object_fit, width_px, height_px, max_width_px, vast_url
        resp_home = self.client.get('/api/v1/layout/placements/?zone=banner&page=home')
        self.assertEqual(resp_home.status_code, status.HTTP_200_OK)
        placements = resp_home.json()['placements']
        self.assertEqual(len(placements), 1)
        p = placements[0]
        self.assertEqual(p['object_fit'], 'cover')
        self.assertEqual(p['width_px'], 1980)
        self.assertEqual(p['height_px'], 1000)
        self.assertEqual(p['max_width_px'], 2560)
        self.assertEqual(p['vast_url'], 'https://ads.example.com/vast.xml')

        # Respects ?page=watch against exclude_paths & slot_config.pages
        resp_watch = self.client.get('/api/v1/layout/placements/?zone=banner&page=watch')
        self.assertEqual(resp_watch.status_code, status.HTTP_200_OK)
        self.assertEqual(resp_watch.json()['total'], 0)

        # Invalidate layout cache cleanly when ad changes
        Advertisement.objects.filter(_id=ad._id).update(object_fit='contain', width_px=1280)
        invalidate_ads_caches()
        resp_after = self.client.get('/api/v1/layout/placements/?zone=banner&page=home')
        self.assertEqual(resp_after.status_code, status.HTTP_200_OK)
        self.assertEqual(resp_after.json()['placements'][0]['object_fit'], 'contain')
        self.assertEqual(resp_after.json()['placements'][0]['width_px'], 1280)

    def test_popunder_button_configs_validation_and_public_exposure(self):
        # Non-superadmin cannot write popunder_button_configs
        admin_ser = AdminSystemSettingsWriteSerializer(
            data={'popunder_button_configs': {'watch_now': {'enabled': True}}},
            user_role='admin',
        )
        self.assertFalse(admin_ser.is_valid())

        # Invalid JSON array rejected
        bad_ser = AdminSystemSettingsWriteSerializer(
            data={'popunder_button_configs': '[1, 2, 3]'},
            user_role='superadmin',
        )
        self.assertFalse(bad_ser.is_valid())
        self.assertIn('popunder_button_configs', bad_ser.errors)

        # Valid dict accepted & normalized for superadmin
        btn_cfg = {
            'watch_now': {'enabled': True, 'url': 'https://ads.example.com/pop1', 'delay_sec': 2},
            'download': {'enabled': False},
        }
        good_ser = AdminSystemSettingsWriteSerializer(
            data={
                'popunder_frequency_per_day': '5',
                'popunder_delay_sec': '3',
                'popunder_button_configs': btn_cfg,
            },
            user_role='superadmin',
        )
        self.assertTrue(good_ser.is_valid(), good_ser.errors)
        for k, v in good_ser.validated_data.items():
            SystemSetting.objects.update_or_create(key=k, defaults={'value': v})

        cache.delete_many([PUBLIC_SITE_CONFIG_KEY, SITE_BOOTSTRAP_KEY])

        site_cfg_resp = self.client.get('/api/movies/site-config/')
        self.assertEqual(site_cfg_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(site_cfg_resp.json()['popunder_frequency_per_day'], 5)
        self.assertEqual(site_cfg_resp.json()['popunder_delay_sec'], 3)
        self.assertEqual(site_cfg_resp.json()['popunder_button_configs'], btn_cfg)

        bootstrap_resp = self.client.get('/api/v1/site/bootstrap/?fresh=1')
        self.assertEqual(bootstrap_resp.status_code, status.HTTP_200_OK)
        ads_block = bootstrap_resp.json()['ads']
        self.assertEqual(ads_block['popunder_frequency_per_day'], 5)
        self.assertEqual(ads_block['popunder_delay_sec'], 3)
        self.assertEqual(ads_block['popunder_button_configs'], btn_cfg)

    # ------------------------------------------------------------------
    # 2. HeroBannerItem Title Logo Positioning & Scale
    # ------------------------------------------------------------------
    def test_hero_banner_title_logo_positioning_and_exposure(self):
        movie = Movie.objects.create(
            name='Dune Part Two',
            slug='dune-part-two',
            is_published=True,
            backdrop_url='https://cdn.example.com/dune-bg.jpg',
            title_logo_url='https://cdn.example.com/dune-logo.png',
        )
        banner = HeroBannerItem.objects.create(
            movie=movie,
            title='Dune Part Two',
            image_url='https://cdn.example.com/dune-bg.jpg',
            title_logo_url='https://cdn.example.com/dune-logo.png',
            is_active=True,
            order=1,
        )
        self.assertEqual(banner.title_logo_x, 0.0)
        self.assertEqual(banner.title_logo_y, 0.0)
        self.assertEqual(banner.title_logo_scale, 1.0)

        # Serializer rejects out-of-range values
        bad_ser = HeroBannerItemSerializer(
            banner,
            data={'title_logo_x': 120.0, 'title_logo_scale': 4.5},
            partial=True,
        )
        self.assertFalse(bad_ser.is_valid())
        self.assertIn('title_logo_x', bad_ser.errors)
        self.assertIn('title_logo_scale', bad_ser.errors)

        # PATCH /api/admin/hero-banners/<uuid>/media/ validates & updates fields
        self.client.force_authenticate(user=self.editor)
        bad_patch = self.client.patch(
            f'/api/admin/hero-banners/{banner._id}/media/',
            {'title_logo_y': -150, 'title_logo_scale': 0.1},
            format='json',
        )
        self.assertEqual(bad_patch.status_code, status.HTTP_400_BAD_REQUEST)

        good_patch = self.client.patch(
            f'/api/admin/hero-banners/{banner._id}/media/',
            {'title_logo_x': -12.5, 'title_logo_y': 18.0, 'title_logo_scale': 1.45},
            format='json',
        )
        self.assertEqual(good_patch.status_code, status.HTTP_200_OK, good_patch.data)
        banner.refresh_from_db()
        self.assertEqual(banner.title_logo_x, -12.5)
        self.assertEqual(banner.title_logo_y, 18.0)
        self.assertEqual(banner.title_logo_scale, 1.45)

        # Verify exposure across public hero, curated dashboard, and bootstrap
        self.client.force_authenticate(user=None)
        hero_resp = self.client.get('/api/hero-banners/?fresh=1')
        self.assertEqual(hero_resp.status_code, status.HTTP_200_OK)
        hero_item = hero_resp.json()['items'][0]
        self.assertEqual(hero_item['title_logo_x'], -12.5)
        self.assertEqual(hero_item['title_logo_y'], 18.0)
        self.assertEqual(hero_item['title_logo_scale'], 1.45)

        dash_resp = self.client.get('/api/movies/dashboard-curated/')
        self.assertEqual(dash_resp.status_code, status.HTTP_200_OK)
        dash_hero = dash_resp.json()['hero'][0]
        self.assertEqual(dash_hero['title_logo_x'], -12.5)
        self.assertEqual(dash_hero['title_logo_y'], 18.0)
        self.assertEqual(dash_hero['title_logo_scale'], 1.45)

        boot_resp = self.client.get('/api/v1/site/bootstrap/?fresh=1')
        self.assertEqual(boot_resp.status_code, status.HTTP_200_OK)
        boot_hero = boot_resp.json()['hero']['items'][0]
        self.assertEqual(boot_hero['title_logo_url'], 'https://cdn.example.com/dune-logo.png')
        self.assertEqual(boot_hero['title_logo_x'], -12.5)
        self.assertEqual(boot_hero['title_logo_y'], 18.0)
        self.assertEqual(boot_hero['title_logo_scale'], 1.45)

    # ------------------------------------------------------------------
    # 3. KKPhim Official Taxonomy Sync & Editable Genres/Countries
    # ------------------------------------------------------------------
    def test_kkphim_taxonomy_sync_and_public_taxonomy_serves_db_only(self):
        # Legacy non-KKPhim genres
        Category.objects.create(name='Soap', slug='soap', kind='genre', order=1, is_active=True)
        Category.objects.create(name='Siêu Anh Hùng', slug='sieu-anh-hung', kind='genre', order=2, is_active=True)
        Category.objects.create(name='Hoạt Hình / Anime', slug='hoat-hinh-anime', kind='genre', order=3, is_active=True)

        ServerNode.objects.update_or_create(
            code='server-1',
            defaults={
                'name': 'KKPhim Primary',
                'adapter_type': 'kkphim_v3',
                'base_url': 'https://phimapi.com',
                'is_active': True,
                'priority': 1,
            },
        )

        # Permission check: anonymous & normal viewer denied
        anon_resp = self.client.post('/api/movies/taxonomy/sync-kkphim/', {}, format='json')
        self.assertIn(anon_resp.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

        self.client.force_authenticate(user=self.user)
        viewer_resp = self.client.post('/api/movies/taxonomy/sync-kkphim/', {}, format='json')
        self.assertEqual(viewer_resp.status_code, status.HTTP_403_FORBIDDEN)

        kk_genres = [
            {'_id': '1', 'name': 'Hành Động', 'slug': 'hanh-dong'},
            {'_id': '2', 'name': 'Khoa Học', 'slug': 'khoa-hoc'},
            {'_id': '3', 'name': 'Tình Cảm', 'slug': 'tinh-cam'},
        ]
        kk_countries = [
            {'_id': 'c1', 'name': 'Hàn Quốc', 'slug': 'han-quoc'},
            {'_id': 'c2', 'name': 'Nhật Bản', 'slug': 'nhat-ban'},
        ]

        def _fake_fetch(url, **kwargs):
            if 'the-loai' in url:
                return _FakeResponse(200, kk_genres)
            if 'quoc-gia' in url:
                return _FakeResponse(200, kk_countries)
            return _FakeResponse(404, {})

        cache.set(GLOBAL_TAXONOMY_KEY, {'genres': [{'label': 'Stale'}]}, timeout=300)

        self.client.force_authenticate(user=self.editor)
        with mock.patch('core.views.movie_views.ssrf_safe_fetch', side_effect=_fake_fetch):
            sync_resp = self.client.post('/api/movies/taxonomy/sync-kkphim/', {'replace': True}, format='json')

        self.assertEqual(sync_resp.status_code, status.HTTP_200_OK, sync_resp.data)
        sync_data = sync_resp.json()
        self.assertEqual(sync_data['genres_count'], 3)
        self.assertEqual(sync_data['countries_count'], 2)
        self.assertEqual(sync_data['deactivated'], 3)
        self.assertIsNone(cache.get(GLOBAL_TAXONOMY_KEY))

        # Legacy genres are deactivated
        self.assertFalse(Category.objects.get(slug='soap').is_active)
        self.assertFalse(Category.objects.get(slug='sieu-anh-hung').is_active)
        self.assertFalse(Category.objects.get(slug='hoat-hinh-anime').is_active)

        # Public taxonomy returns ONLY active DB genres and DB countries
        self.client.force_authenticate(user=None)
        tax_resp = self.client.get('/api/movies/taxonomy/')
        self.assertEqual(tax_resp.status_code, status.HTTP_200_OK)
        tax_data = tax_resp.json()
        self.assertEqual([g['slug'] for g in tax_data['genres']], ['hanh-dong', 'khoa-hoc', 'tinh-cam'])
        self.assertEqual([c['slug'] for c in tax_data['countries']], ['han-quoc', 'nhat-ban'])

        # Filtering by synced slug matches movie storing Vietnamese genre/country text
        Movie.objects.create(
            name='Interstellar Science',
            slug='interstellar-science',
            genres='Khoa Học',
            country='Hàn Quốc',
            is_published=True,
        )
        filter_resp = self.client.get('/api/movies/filter/?genre=khoa-hoc&country=han-quoc')
        self.assertEqual(filter_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(filter_resp.json()['total'], 1)

    # ------------------------------------------------------------------
    # 4. Theme Studio Reset-to-Default & Preset Parity
    # ------------------------------------------------------------------
    def test_theme_studio_reset_and_system_setting_parity(self):
        # Anonymous & viewer denied on reset
        self.assertIn(
            self.client.post('/api/appearance/config/reset/', {}, format='json').status_code,
            (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN),
        )
        self.client.force_authenticate(user=self.user)
        self.assertEqual(
            self.client.post('/api/appearance/config/reset/', {}, format='json').status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Admin updates theme to obsidian_cinema
        self.client.force_authenticate(user=self.admin)
        put_resp = self.client.put(
            '/api/appearance/config/',
            {'theme_preset': 'obsidian_cinema'},
            format='json',
        )
        self.assertEqual(put_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(SystemSetting.objects.get(key='theme_preset').value, 'obsidian_cinema')
        self.assertEqual(
            SystemSetting.objects.get(key='theme_bg_style').value,
            SITE_THEME_PRESETS['obsidian_cinema']['bg_base'],
        )
        self.assertEqual(
            SystemSetting.objects.get(key='theme_primary_color').value,
            SITE_THEME_PRESETS['obsidian_cinema']['accent'],
        )

        # Populate caches before reset to verify invalidation
        cache.set(APPEARANCE_CONFIG_KEY, {'stale': True}, timeout=300)
        cache.set(PUBLIC_SITE_CONFIG_KEY, {'stale': True}, timeout=300)
        cache.set(SITE_BOOTSTRAP_KEY, {'stale': True}, timeout=300)

        # POST /api/appearance/config/reset/ resets to midnight_slate default
        reset_resp = self.client.post('/api/appearance/config/reset/', {}, format='json')
        self.assertEqual(reset_resp.status_code, status.HTTP_200_OK)
        reset_data = reset_resp.json()
        default_preset = SITE_THEME_PRESETS['midnight_slate']
        self.assertTrue(reset_data['success'])
        self.assertEqual(reset_data['theme']['theme_preset'], 'midnight_slate')
        self.assertEqual(reset_data['theme']['bg_base'], default_preset['bg_base'])
        self.assertEqual(reset_data['theme']['accent'], default_preset['accent'])

        # SystemSetting synced and caches cleared
        self.assertEqual(SystemSetting.objects.get(key='theme_preset').value, 'midnight_slate')
        self.assertEqual(SystemSetting.objects.get(key='theme_bg_style').value, default_preset['bg_base'])
        self.assertEqual(SystemSetting.objects.get(key='theme_primary_color').value, default_preset['accent'])
        self.assertIsNone(cache.get(APPEARANCE_CONFIG_KEY))
        self.assertIsNone(cache.get(PUBLIC_SITE_CONFIG_KEY))
        self.assertIsNone(cache.get(SITE_BOOTSTRAP_KEY))

        # PUT /api/appearance/config/ with reset=True also resets cleanly
        self.client.put('/api/appearance/config/', {'theme_preset': 'deep_indigo'}, format='json')
        put_reset_resp = self.client.put('/api/appearance/config/', {'reset': True}, format='json')
        self.assertEqual(put_reset_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(put_reset_resp.json()['theme']['theme_preset'], 'midnight_slate')
