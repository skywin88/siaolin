import json
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.db import OperationalError
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from core.models import (
    CommunitySectionConfig,
    Episode,
    HeroBannerSettings,
    Movie,
    PromoBanner,
    SiteAppearanceConfig,
    SiteFooterConfig,
    SpotlightConfig,
)
from core.serializers import build_episode_servers_payload
from core.services.storage_service import S3R2StorageService
from core.services.transcoder import FFmpegHLSTranscoder


class ReadOnlySingletonFallbackTests(TestCase):
    def test_hero_banner_settings_readonly_fallback(self):
        HeroBannerSettings.objects.all().delete()
        with patch.object(
            HeroBannerSettings.objects,
            'get_or_create',
            side_effect=OperationalError('attempt to write a readonly database'),
        ):
            cfg = HeroBannerSettings.get_settings()
        self.assertIsInstance(cfg, HeroBannerSettings)
        self.assertEqual(cfg.id, 1)
        self.assertEqual(cfg.max_hero_slides, 5)
        self.assertTrue(cfg.auto_fill_enabled)

    def test_community_section_config_readonly_fallback(self):
        CommunitySectionConfig.objects.all().delete()
        with patch.object(
            CommunitySectionConfig.objects,
            'create',
            side_effect=OperationalError('attempt to write a readonly database'),
        ):
            cfg = CommunitySectionConfig.get_solo()
        self.assertIsInstance(cfg, CommunitySectionConfig)
        self.assertTrue(cfg.is_enabled)
        self.assertEqual(cfg.time_range, '7d')

    def test_promo_banner_seed_readonly_fallback(self):
        PromoBanner.objects.filter(placement_key='home_vip_promo').delete()
        with patch.object(
            PromoBanner.objects,
            'get_or_create',
            side_effect=OperationalError('attempt to write a readonly database'),
        ):
            banner, created = PromoBanner.seed_default_home_vip_promo()
        self.assertIsInstance(banner, PromoBanner)
        self.assertFalse(created)
        self.assertEqual(banner.placement_key, 'home_vip_promo')
        self.assertTrue(banner.is_active)

    def test_other_singletons_readonly_fallback(self):
        SiteAppearanceConfig.objects.all().delete()
        SpotlightConfig.objects.all().delete()
        SiteFooterConfig.objects.all().delete()

        with patch.object(
            SiteAppearanceConfig.objects,
            'create',
            side_effect=OperationalError('attempt to write a readonly database'),
        ):
            app_cfg = SiteAppearanceConfig.get_solo()
        self.assertIsInstance(app_cfg, SiteAppearanceConfig)

        with patch.object(
            SpotlightConfig.objects,
            'create',
            side_effect=OperationalError('attempt to write a readonly database'),
        ):
            spot_cfg = SpotlightConfig.get_solo()
        self.assertIsInstance(spot_cfg, SpotlightConfig)

        with patch.object(
            SiteFooterConfig.objects,
            'get_or_create',
            side_effect=OperationalError('attempt to write a readonly database'),
        ):
            footer_cfg = SiteFooterConfig.get_config()
        self.assertIsInstance(footer_cfg, SiteFooterConfig)
        self.assertEqual(footer_cfg.id, 1)

    def test_public_banner_endpoint_survives_readonly_seed(self):
        PromoBanner.objects.filter(placement_key='home_vip_promo').delete()
        client = APIClient()
        with patch.object(
            PromoBanner.objects,
            'get_or_create',
            side_effect=OperationalError('attempt to write a readonly database'),
        ):
            resp = client.get('/api/banners/home_vip_promo/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json().get('placement_key'), 'home_vip_promo')

    def test_appearance_community_handles_non_string_filtered_keywords(self):
        cache.clear()
        cfg = CommunitySectionConfig.get_solo()
        cfg.filtered_keywords = [123, None, '  SpamWord  ', {'nested': True}]
        cfg.save()
        client = APIClient()
        resp = client.get('/api/appearance/community-ranking/')
        self.assertEqual(resp.status_code, 200)


class StaleCookiePublicEndpointTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        Movie.objects.create(
            name='Phim Công Khai',
            slug='phim-cong-khai-stale-cookie',
            is_published=True,
            is_hero_eligible=True,
            hero_excluded=False,
        )
        # Mint a cryptographically valid JWT pointing to a user_id that does not exist in DB
        token = AccessToken()
        token['user_id'] = 99999999
        self.stale_token = str(token)

    def test_public_dashboard_curated_returns_200_with_stale_access_token_cookie(self):
        self.client.cookies['access_token'] = self.stale_token
        resp = self.client.get('/api/movies/dashboard-curated/')
        self.assertEqual(resp.status_code, 200)

    def test_protected_profile_still_returns_401_with_stale_access_token_cookie(self):
        self.client.cookies['access_token'] = self.stale_token
        resp = self.client.get('/api/users/profile/')
        self.assertEqual(resp.status_code, 401)

    def test_site_bootstrap_auto_fill_excludes_unpublished_movies(self):
        cache.clear()
        Movie.objects.create(
            name='Phim Bản Nháp Ẩn',
            slug='phim-ban-nhap-an',
            is_published=False,
            is_hero_eligible=True,
            hero_excluded=False,
            backdrop_sharpness=9999.0,
        )
        resp = self.client.get('/api/v1/site/bootstrap/')
        self.assertEqual(resp.status_code, 200)
        hero_titles = [item.get('title') for item in resp.json().get('hero', {}).get('items', [])]
        self.assertNotIn('Phim Bản Nháp Ẩn', hero_titles)
        self.assertIn('Phim Công Khai', hero_titles)


class LocalVideoAndStoragePipelineTests(TestCase):
    def test_build_episode_servers_local_hls_not_wrapped_and_mp4_detected(self):
        local_hls = '/static/hls/12345678-1234-1234-1234-1234567890ab/ep_1/master.m3u8'
        servers = build_episode_servers_payload(
            m3u8_sources=[local_hls],
            embed_sources=[],
            client_ip='127.0.0.1',
        )
        self.assertGreaterEqual(len(servers), 1)
        self.assertEqual(servers[0]['playback_url'], local_hls)
        self.assertEqual(servers[0]['stream_type'], 'hls')
        for srv in servers:
            self.assertNotIn('/api/v1/stream/m/', srv['playback_url'])
            self.assertNotIn('/api/clean-m3u8/', srv['playback_url'])

        mp4_servers = build_episode_servers_payload(
            m3u8_sources=[],
            embed_sources=[
                'https://cdn.example.com/videos/demo.mp4?expires=12345',
                'https://player.example.com/embed/abc',
            ],
            client_ip='127.0.0.1',
        )
        self.assertEqual(len(mp4_servers), 2)
        self.assertEqual(mp4_servers[0]['stream_type'], 'mp4')
        self.assertEqual(mp4_servers[0]['playback_url'], 'https://cdn.example.com/videos/demo.mp4?expires=12345')
        self.assertEqual(mp4_servers[1]['stream_type'], 'embed')

    def test_storage_service_local_hls_url_has_no_movies_prefix(self):
        movie_id = '11111111-2222-3333-4444-555555555555'
        with tempfile.TemporaryDirectory() as tmp_hls_root:
            local_ep_dir = Path(tmp_hls_root) / movie_id / 'ep_1'
            local_ep_dir.mkdir(parents=True, exist_ok=True)
            with override_settings(USE_S3_STORAGE=False, HLS_OUTPUT_ROOT=Path(tmp_hls_root)):
                service = S3R2StorageService()
                url = service.upload_hls_directory(
                    str(local_ep_dir),
                    f"movies/{movie_id}/ep_1",
                )
        self.assertEqual(url, f"/static/hls/{movie_id}/ep_1/master.m3u8")

    def test_transcoder_validates_file_inside_media_uploads_and_blocks_outside(self):
        with tempfile.TemporaryDirectory() as tmp_media:
            priv_dir = Path(tmp_media) / 'private_uploads'
            priv_dir.mkdir(parents=True, exist_ok=True)
            sample = priv_dir / 'sample.mp4'
            sample.write_bytes(b'fake-mp4')

            with override_settings(MEDIA_ROOT=Path(tmp_media)):
                transcoder = FFmpegHLSTranscoder(movie_id='test-movie-validate', episode_number=1)
                validated = transcoder._validate_input_video_path(str(sample))
                self.assertEqual(Path(validated).resolve(), sample.resolve())

                with self.assertRaises(ValueError):
                    transcoder._validate_input_video_path('/etc/passwd')

    def test_check_storage_command_json_output(self):
        out = StringIO()
        call_command('check_storage', '--json', stdout=out)
        data = json.loads(out.getvalue())
        self.assertIn('database', data)
        self.assertIn('migrations', data)
        self.assertIn('counts', data)
        self.assertIn('storage', data)
        self.assertIn('split_brain', data)
        self.assertIn('movies_total', data['counts'])
        self.assertIn('movies_published', data['counts'])
        self.assertIn('movies_unpublished', data['counts'])
        self.assertIn('episodes_total', data['counts'])
        self.assertIn('hero_banners_active', data['counts'])
        self.assertIn('media_root', data['storage'])
        self.assertIn('hls_output_root', data['storage'])
