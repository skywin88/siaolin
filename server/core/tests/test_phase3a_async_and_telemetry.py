import json
import os
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import transaction
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from core.models import (
    Advertisement,
    BrokenReport,
    Category,
    ChatMessage,
    Collection,
    Episode,
    EpisodeDailyStats,
    HeroBannerItem,
    HeroBannerSettings,
    Movie,
    MovieDailyStats,
    MovieHourlyStats,
    PreviewTrimJob,
    PromoBanner,
    ServerNode,
    SiteAppearanceConfig,
    SiteFooterConfig,
    TrafficDimensionDaily,
    UserProfile,
)


class Phase3ACacheKeysTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_movie_detail_keys_and_invalidation_bumps_catalog_version(self):
        from core.cache_keys import (
            MOVIE_CATALOG_VERSION_KEY,
            invalidate_movie_caches,
            movie_detail_keys,
        )

        movie_id = str(uuid.uuid4())
        slug = 'test-cache-keys-movie'

        keys = movie_detail_keys(movie_id=movie_id, slug=slug)
        self.assertIn(f"movie_detail_v5_p0_{movie_id}", keys)
        self.assertIn(f"movie_detail_v5_p1_{movie_id}", keys)
        self.assertIn(f"movie_detail_v5_p0_{slug}", keys)
        self.assertIn(f"movie_detail_v5_p1_{slug}", keys)
        self.assertIn(f"movie_detail_v4_{movie_id}", keys)
        self.assertIn(f"movie_detail_v4_{slug}", keys)

        for k in keys:
            cache.set(k, {'cached': True}, timeout=300)
        cache.set(MOVIE_CATALOG_VERSION_KEY, 100, timeout=300)

        invalidate_movie_caches(movie_id=movie_id, slug=slug, bump_catalog=True)

        for k in keys:
            self.assertIsNone(cache.get(k), f"Expected key {k} to be deleted")
        self.assertGreater(int(cache.get(MOVIE_CATALOG_VERSION_KEY) or 0), 100)

    def test_ads_hero_site_taxonomy_and_revocation_helpers(self):
        from core.cache_keys import (
            ACTIVE_ADS_KEY,
            APPEARANCE_CONFIG_KEY,
            GLOBAL_TAXONOMY_KEY,
            HERO_VERSION_KEY,
            PUBLIC_HERO_BANNERS_KEY,
            PUBLIC_SITE_CONFIG_KEY,
            SITE_BOOTSTRAP_KEY,
            clear_user_revocation_keys,
            invalidate_ads_caches,
            invalidate_hero_caches,
            invalidate_site_settings_caches,
            invalidate_taxonomy_caches,
        )

        # Ads invalidation
        cache.set(ACTIVE_ADS_KEY, {'ads': []}, timeout=300)
        cache.set('active_ads_p_header_banner_vip_False', {'ads': []}, timeout=300)
        cache.set('ads_bundle_v1_header_banner', {'ads': []}, timeout=300)
        cache.set(HERO_VERSION_KEY, 10, timeout=300)
        invalidate_ads_caches()
        self.assertIsNone(cache.get(ACTIVE_ADS_KEY))
        self.assertIsNone(cache.get('active_ads_p_header_banner_vip_False'))
        self.assertIsNone(cache.get('ads_bundle_v1_header_banner'))
        self.assertGreater(int(cache.get(HERO_VERSION_KEY) or 0), 10)

        # Hero invalidation
        cache.set(PUBLIC_HERO_BANNERS_KEY, {'items': []}, timeout=300)
        cache.set(SITE_BOOTSTRAP_KEY, {'ok': True}, timeout=300)
        cache.set(APPEARANCE_CONFIG_KEY, {'ok': True}, timeout=300)
        invalidate_hero_caches()
        self.assertIsNone(cache.get(PUBLIC_HERO_BANNERS_KEY))
        self.assertIsNone(cache.get(SITE_BOOTSTRAP_KEY))
        self.assertIsNone(cache.get(APPEARANCE_CONFIG_KEY))

        # Site settings invalidation
        cache.set(PUBLIC_SITE_CONFIG_KEY, {'site_name': 'MeoPhim'}, timeout=300)
        cache.set(SITE_BOOTSTRAP_KEY, {'ok': True}, timeout=300)
        invalidate_site_settings_caches()
        self.assertIsNone(cache.get(PUBLIC_SITE_CONFIG_KEY))
        self.assertIsNone(cache.get(SITE_BOOTSTRAP_KEY))

        # Taxonomy invalidation
        cache.set(GLOBAL_TAXONOMY_KEY, {'genres': []}, timeout=300)
        invalidate_taxonomy_caches()
        self.assertIsNone(cache.get(GLOBAL_TAXONOMY_KEY))

        # User revocation clear clears BOTH key formats
        cache.set('revoked_user_42', True, timeout=300)
        cache.set('revoked_users:42', True, timeout=300)
        clear_user_revocation_keys(42)
        self.assertIsNone(cache.get('revoked_user_42'))
        self.assertIsNone(cache.get('revoked_users:42'))


class Phase3ASignalsAndSyncSignalsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username='phase3a_user',
            email='phase3a@example.com',
            password='Password123!',
        )
        self.movie = Movie.objects.create(
            name='Phase 3A Movie',
            slug='phase-3a-movie',
            is_published=True,
        )

    def tearDown(self):
        cache.clear()

    @patch('core.services.r2_storage.delete_file', return_value=True)
    def test_hero_r2_delete_wrapped_in_on_commit_prevents_rollback_destruction(self, mock_delete):
        banner = HeroBannerItem.objects.create(
            movie=self.movie,
            title='Rollback Safe Banner',
            hero_video_source_url='https://www.youtube.com/watch?v=zSWdZVtXT7E',
            hero_video_desktop_url='https://cdn.meophim.vip/hero-trailers/p3a/desktop.mp4',
            hero_video_mobile_url='https://cdn.meophim.vip/hero-trailers/p3a/mobile.mp4',
            hero_video_status='READY',
        )
        mock_delete.reset_mock()

        # Rolled-back save changing source URL MUST NOT delete R2 files
        with self.assertRaises(RuntimeError):
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic():
                    banner.hero_video_source_url = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
                    banner.save()
                    raise RuntimeError('Simulated DB rollback on save')
        mock_delete.assert_not_called()

        # Rolled-back delete MUST NOT delete R2 files
        banner_pk = banner._id
        with self.assertRaises(RuntimeError):
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic():
                    banner.delete()
                    raise RuntimeError('Simulated DB rollback on delete')
        mock_delete.assert_not_called()

        # Re-fetch banner (still exists in DB after rollback) and commit delete
        banner = HeroBannerItem.objects.get(_id=banner_pk)
        with self.captureOnCommitCallbacks(execute=True):
            banner.delete()
        self.assertEqual(mock_delete.call_count, 2)
        mock_delete.assert_any_call('https://cdn.meophim.vip/hero-trailers/p3a/desktop.mp4')
        mock_delete.assert_any_call('https://cdn.meophim.vip/hero-trailers/p3a/mobile.mp4')

    def test_movie_and_episode_save_never_spawn_threads_and_use_on_commit(self):
        from core.cache_keys import movie_detail_keys

        # Populate canonical cache keys
        detail_keys = movie_detail_keys(movie_id=str(self.movie._id), slug=self.movie.slug)
        for k in detail_keys:
            cache.set(k, {'stale': True}, timeout=300)

        with patch('threading.Thread') as mock_thread:
            # Rolled-back transaction must NOT clear cache
            with self.assertRaises(RuntimeError):
                with self.captureOnCommitCallbacks(execute=True):
                    with transaction.atomic():
                        self.movie.name = 'Rolled Back Title'
                        self.movie.save()
                        raise RuntimeError('rollback')

            mock_thread.assert_not_called()
            self.assertIsNotNone(cache.get(f"movie_detail_v5_p0_{self.movie.slug}"))

            # Committed save clears canonical keys WITHOUT spawning threads
            with self.captureOnCommitCallbacks(execute=True):
                self.movie.name = 'Committed Title'
                self.movie.save()
                Episode.objects.create(
                    movie=self.movie,
                    number=1,
                    name='Tập 1',
                    url='https://cdn.example.com/ep1.m3u8',
                    hls_url='https://cdn.example.com/ep1.m3u8',
                )

            mock_thread.assert_not_called()
            self.assertIsNone(cache.get(f"movie_detail_v5_p0_{self.movie.slug}"))
            self.assertIsNone(cache.get(f"movie_detail_v5_p1_{self.movie.slug}"))

    @override_settings(EDGE_SYNC_URL='https://edge.meophim.vip', SERVER_ROLE='core')
    def test_rapid_episode_saves_coalesce_celery_edge_dispatch(self):
        cache.clear()
        with patch('core.tasks.dispatch_sync_purge_task.delay') as mock_delay, \
             patch('threading.Thread') as mock_thread:
            with self.captureOnCommitCallbacks(execute=True):
                for ep_num in range(1, 11):
                    Episode.objects.create(
                        movie=self.movie,
                        number=ep_num,
                        name=f'Tập {ep_num}',
                        url=f'https://cdn.example.com/ep{ep_num}.m3u8',
                        hls_url=f'https://cdn.example.com/ep{ep_num}.m3u8',
                    )
            mock_thread.assert_not_called()
            # 10 rapid saves for the same movie MUST coalesce into 1 Celery dispatch!
            self.assertEqual(mock_delay.call_count, 1)

    def test_unbanning_user_profile_clears_both_revocation_keys(self):
        profile = UserProfile.objects.get(user=self.user)
        with self.captureOnCommitCallbacks(execute=True):
            profile.is_banned = True
            profile.save()

        self.assertTrue(cache.get(f"revoked_user_{self.user.id}"))
        self.assertTrue(cache.get(f"revoked_users:{self.user.id}"))

        with self.captureOnCommitCallbacks(execute=True):
            profile.is_banned = False
            profile.save()

        self.assertIsNone(cache.get(f"revoked_user_{self.user.id}"))
        self.assertIsNone(cache.get(f"revoked_users:{self.user.id}"))

    def test_new_ui_model_signals_invalidate_canonical_caches(self):
        from core.cache_keys import (
            ACTIVE_ADS_KEY,
            APPEARANCE_CONFIG_KEY,
            GLOBAL_TAXONOMY_KEY,
            PUBLIC_HERO_BANNERS_KEY,
            SITE_BOOTSTRAP_KEY,
        )

        cache.set(PUBLIC_HERO_BANNERS_KEY, {'items': []}, timeout=300)
        cache.set(SITE_BOOTSTRAP_KEY, {'v': 1}, timeout=300)
        with self.captureOnCommitCallbacks(execute=True):
            HeroBannerItem.objects.create(movie=self.movie, title='Signal Hero')
        self.assertIsNone(cache.get(PUBLIC_HERO_BANNERS_KEY))
        self.assertIsNone(cache.get(SITE_BOOTSTRAP_KEY))

        cache.set(APPEARANCE_CONFIG_KEY, {'ok': True}, timeout=300)
        with self.captureOnCommitCallbacks(execute=True):
            cfg = SiteAppearanceConfig.get_solo()
            cfg.accent = '#ff0000'
            cfg.save()
        self.assertIsNone(cache.get(APPEARANCE_CONFIG_KEY))

        cache.set(SITE_BOOTSTRAP_KEY, {'v': 1}, timeout=300)
        with self.captureOnCommitCallbacks(execute=True):
            footer = SiteFooterConfig.get_config()
            footer.save()
        self.assertIsNone(cache.get(SITE_BOOTSTRAP_KEY))

        cache.set(ACTIVE_ADS_KEY, {'ads': []}, timeout=300)
        with self.captureOnCommitCallbacks(execute=True):
            PromoBanner.objects.create(title='Promo Signal', is_active=True)
        self.assertIsNone(cache.get(ACTIVE_ADS_KEY))

        cache.set(GLOBAL_TAXONOMY_KEY, {'genres': []}, timeout=300)
        with self.captureOnCommitCallbacks(execute=True):
            Category.objects.create(name='Hành Động P3A', slug='hanh-dong-p3a')
        self.assertIsNone(cache.get(GLOBAL_TAXONOMY_KEY))

        cache.set(GLOBAL_TAXONOMY_KEY, {'genres': []}, timeout=300)
        with self.captureOnCommitCallbacks(execute=True):
            Collection.objects.create(name='Bộ Sưu Tập P3A', slug='bo-suu-tap-p3a')
        self.assertIsNone(cache.get(GLOBAL_TAXONOMY_KEY))

    @override_settings(EDGE_SYNC_URL='https://edge.meophim.vip', SERVER_ROLE='core', INTERNAL_SYNC_SECRET='test_sync_secret_12345678901234567890')
    def test_cache_backed_outbox_caps_at_200_and_flushes(self):
        from core.sync_signals import SYNC_OUTBOX_KEY, enqueue_sync_outbox, flush_pending_outbox

        cache.delete(SYNC_OUTBOX_KEY)
        for i in range(225):
            enqueue_sync_outbox({
                'cache_keys': [f'k_{i}'],
                'revalidate_paths': ['/'],
                'tags': ['movie'],
                'timestamp': 1.0,
            })

        stored = cache.get(SYNC_OUTBOX_KEY) or []
        self.assertEqual(len(stored), 200)
        self.assertEqual(stored[0]['cache_keys'], ['k_25'])
        self.assertEqual(stored[-1]['cache_keys'], ['k_224'])

        mock_resp = MagicMock(status_code=200)
        with patch('core.sync_signals.requests.post', return_value=mock_resp):
            stats = flush_pending_outbox()

        self.assertEqual(stats['processed'], 200)
        self.assertEqual(stats['succeeded'], 200)
        self.assertEqual(stats['requeued'], 0)
        self.assertFalse(cache.get(SYNC_OUTBOX_KEY))


class Phase3ATelemetryHardeningTests(TestCase):
    def setUp(self):
        cache.clear()
        self.movie1 = Movie.objects.create(name='Telemetry M1', slug='telemetry-m1', views=0)
        self.movie2 = Movie.objects.create(name='Telemetry M2', slug='telemetry-m2', views=0)
        self.ep1 = Episode.objects.create(movie=self.movie1, number=1, name='Tập 1')
        self.ep2 = Episode.objects.create(movie=self.movie2, number=2, name='Tập 2')

    def tearDown(self):
        cache.clear()

    def test_record_view_with_buffer_executes_zero_sql_queries_after_15_views(self):
        from core.services.telemetry_service import TelemetryEngine

        mid = str(self.movie1._id)
        # Ensure Redis direct client is bypassed so we test the Django cache path deterministically
        with patch('core.services.telemetry_service._get_redis_connection', return_value=None):
            with self.assertNumQueries(0):
                for i in range(15):
                    res = TelemetryEngine.record_view_with_buffer(
                        movie_id=mid,
                        client_ip=f'203.0.113.{i + 1}',
                        user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0',
                        flush_threshold=5,
                        episode_number=1,
                    )
                    self.assertTrue(res['counted'])

        # DB views must still be 0 until Celery beat flushes
        self.movie1.refresh_from_db()
        self.assertEqual(self.movie1.views, 0)

        # Explicit flush persists all 15 views in one atomic update
        flushed = TelemetryEngine.flush_buffered_views()
        self.assertEqual(flushed, 15)
        self.movie1.refresh_from_db()
        self.assertEqual(self.movie1.views, 15)

    def test_telemetry_sanitizes_dimensions_and_enforces_caps(self):
        from core.services.telemetry_service import TelemetryEngine, get_vn_date_str

        mid = str(self.movie1._id)
        today_str = get_vn_date_str()

        with patch('core.services.telemetry_service._get_redis_connection', return_value=None):
            res = TelemetryEngine.record_view_with_buffer(
                movie_id=mid,
                client_ip='198.51.100.50',
                user_agent='CustomClient/1.0',
                episode_number=999999,  # Must clamp to 5000
                device_type='evil<script>alert(1)</script>',
                os_name='HackedOS_999',
                browser_name='AttackerBrowser/1.0',
                country='INVALID_COUNTRY_123',
            )
            self.assertTrue(res['counted'])

            dur_capped = TelemetryEngine.record_watch_duration(mid, duration_seconds=999999, episode_number=999999)
            self.assertEqual(dur_capped, 14400)

            rollup = TelemetryEngine.rollup_analytics_to_db(target_date_str=today_str)
            self.assertEqual(rollup['status'], 'success')

        dims = list(TrafficDimensionDaily.objects.values_list('dimension_type', 'dimension_value'))
        self.assertIn(('device', 'other'), dims)
        self.assertIn(('os', 'Other'), dims)
        self.assertIn(('browser', 'Other'), dims)
        self.assertIn(('country', 'VN'), dims)
        for dtype, dval in dims:
            self.assertNotIn('evil', dval)
            self.assertNotIn('HackedOS', dval)
            self.assertNotIn('AttackerBrowser', dval)
            self.assertNotIn('INVALID', dval)

        ep_stat = EpisodeDailyStats.objects.filter(movie=self.movie1, episode_number=5000).first()
        self.assertIsNotNone(ep_stat)
        self.assertEqual(ep_stat.watch_duration_seconds, 14400)

    def test_fallback_uv_set_capped_at_10000(self):
        from core.services.telemetry_service import TelemetryEngine, get_vn_date_str

        today_str = get_vn_date_str()
        self.assertEqual(TelemetryEngine.MAX_FALLBACK_UV_SET_SIZE, 10000)

        pre_filled = {f"fp_{i}" for i in range(10000)}
        cache.set(f"analytics_uv_set_{today_str}", pre_filled, timeout=300)

        with patch('core.services.telemetry_service._get_redis_connection', return_value=None):
            TelemetryEngine.record_unique_visitor('fp_overflow_10001', date_str=today_str)

        uv_set = cache.get(f"analytics_uv_set_{today_str}")
        self.assertEqual(len(uv_set), 10000)
        self.assertNotIn('fp_overflow_10001', uv_set)

    def test_rollup_analytics_to_db_batches_inserts_and_updates(self):
        from core.services.telemetry_service import TelemetryEngine, get_vn_date_str

        today_str = get_vn_date_str()
        with patch('core.services.telemetry_service._get_redis_connection', return_value=None):
            TelemetryEngine.record_view_with_buffer(
                str(self.movie1._id), client_ip='198.51.100.1',
                user_agent='Mozilla/5.0 (Windows NT 10.0) Chrome/126.0', episode_number=1,
            )
            TelemetryEngine.record_view_with_buffer(
                str(self.movie2._id), client_ip='198.51.100.2',
                user_agent='Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1', episode_number=2,
            )
            res1 = TelemetryEngine.rollup_analytics_to_db(target_date_str=today_str)
            self.assertEqual(res1['daily_stats_updated'], 2)
            self.assertEqual(res1['episode_stats_updated'], 2)

            # Second pass tests bulk_update path cleanly
            TelemetryEngine.record_view_with_buffer(
                str(self.movie1._id), client_ip='198.51.100.3',
                user_agent='Mozilla/5.0 (Windows NT 10.0) Chrome/126.0', episode_number=1,
            )
            res2 = TelemetryEngine.rollup_analytics_to_db(target_date_str=today_str)
            self.assertEqual(res2['daily_stats_updated'], 2)

        d1 = MovieDailyStats.objects.get(movie=self.movie1)
        self.assertEqual(d1.views, 2)
        h1 = MovieHourlyStats.objects.filter(movie=self.movie1).first()
        self.assertIsNotNone(h1)
        self.assertEqual(h1.views, 2)


class Phase3AFFmpegAndPipelineHardeningTests(TestCase):
    def setUp(self):
        cache.clear()
        self.movie = Movie.objects.create(name='Pipeline Movie', slug='pipeline-movie')
        self.banner = HeroBannerItem.objects.create(movie=self.movie, title='Pipeline Banner')

    def test_ffmpeg_trimmer_rejects_plaintext_http_and_private_ips(self):
        from core.services.ffmpeg_trimmer import trim_hero_preview

        for bad_url in (
            'http://example.com/video.mp4',
            'http://cdn.meophim.vip/stream.m3u8',
            'https://127.0.0.1/stream.m3u8',
            'https://169.254.169.254/latest/meta-data/',
            'https://10.0.0.1/internal.mp4',
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValidationError):
                    trim_hero_preview(bad_url, start_sec=0.0, duration_sec=10.0)

    def test_ffmpeg_trimmer_blocks_redirect_and_m3u8_ssrf(self):
        from core.services.ffmpeg_trimmer import trim_hero_preview

        # 1. HTTP redirect to metadata IP is blocked
        redirect_resp = MagicMock(
            status_code=302,
            headers={'Location': 'https://169.254.169.254/latest/meta-data/'},
        )
        with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]), \
             patch('core.services.ffmpeg_trimmer.requests.get', return_value=redirect_resp):
            with self.assertRaises(ValidationError):
                trim_hero_preview('https://cdn.example.com/redirect.mp4', start_sec=0.0, duration_sec=10.0)

        # 2. HLS .m3u8 manifest pointing to private IP or plaintext http is blocked
        evil_m3u8_resp = MagicMock(
            status_code=200,
            headers={'Content-Type': 'application/vnd.apple.mpegurl'},
            iter_content=MagicMock(return_value=[
                b"#EXTM3U\n#EXTINF:4.0,\nhttp://127.0.0.1/internal.ts\n"
            ]),
        )
        with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]), \
             patch('core.services.ffmpeg_trimmer.requests.get', return_value=evil_m3u8_resp):
            with self.assertRaises(ValidationError):
                trim_hero_preview('https://cdn.example.com/master.m3u8', start_sec=0.0, duration_sec=10.0)

    def test_ffmpeg_trimmer_protocol_whitelist_has_no_http_and_uploads_to_r2_when_enabled(self):
        from core.services.ffmpeg_trimmer import trim_hero_preview

        ok_resp = MagicMock(status_code=200, headers={'Content-Type': 'video/mp4'})

        def fake_subprocess(cmd, **kwargs):
            out_file = cmd[-1]
            with open(out_file, 'wb') as f:
                f.write(b'0' * 15000)
            return MagicMock(returncode=0, stderr='', stdout='')

        with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]), \
             patch('core.services.ffmpeg_trimmer.requests.get', return_value=ok_resp), \
             patch('core.services.ffmpeg_trimmer.subprocess.run', side_effect=fake_subprocess) as mock_run:
            filename, output_url = trim_hero_preview('https://cdn.example.com/safe.mp4', start_sec=1.0, duration_sec=10.0)

        cmd = mock_run.call_args[0][0]
        wl_idx = cmd.index('-protocol_whitelist')
        wl_val = cmd[wl_idx + 1]
        self.assertEqual(wl_val, 'https,tls,tcp,crypto')
        self.assertNotIn('http,', wl_val)
        self.assertNotIn(',http', wl_val)
        self.assertTrue(output_url.startswith('/media/hero_previews/'))

        from core.services.security import safe_delete_preview_file
        safe_delete_preview_file(filename)

    def test_ffmpeg_trimmer_rejects_resolution_and_duration_bombs(self):
        from core.services.ffmpeg_trimmer import process_uploaded_preview

        fake_mp4 = b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom' + (b'\x00' * 1000)

        # > 4K resolution bomb
        bomb_probe = MagicMock(
            returncode=0,
            stdout='codec_type=video\nwidth=7680\nheight=4320\nduration=30.0\n',
            stderr='',
        )
        with patch('core.services.ffmpeg_trimmer.subprocess.run', return_value=bomb_probe):
            upload = SimpleUploadedFile('8k_bomb.mp4', fake_mp4, content_type='video/mp4')
            with self.assertRaises(ValidationError):
                process_uploaded_preview(upload)

        # > 18000s duration bomb
        dur_probe = MagicMock(
            returncode=0,
            stdout='codec_type=video\nwidth=1920\nheight=1080\nduration=25000.0\n',
            stderr='',
        )
        with patch('core.services.ffmpeg_trimmer.subprocess.run', return_value=dur_probe):
            upload2 = SimpleUploadedFile('long_bomb.mp4', fake_mp4, content_type='video/mp4')
            with self.assertRaises(ValidationError):
                process_uploaded_preview(upload2)

    def test_dispatch_preview_trim_job_delegates_to_celery(self):
        from core.services.ffmpeg_trimmer import dispatch_preview_trim_job

        job_id = str(uuid.uuid4())
        with patch('core.tasks.trim_hero_preview_celery_task.delay', return_value='async-res') as mock_delay:
            res = dispatch_preview_trim_job(job_id)
        mock_delay.assert_called_once_with(job_id)
        self.assertEqual(res, 'async-res')

    def test_storage_service_and_hero_pipeline_unify_r2_and_s3_config(self):
        from core.services.hero_video_pipeline import _HeroMediaStorage
        from core.services.storage_service import S3R2StorageService

        r2_env = {
            'R2_ACCOUNT_ID': 'r2acc999',
            'R2_ACCESS_KEY_ID': 'r2_key',
            'R2_SECRET_ACCESS_KEY': 'r2_secret',
            'R2_BUCKET_NAME': 'r2-unified-bucket',
            'R2_PUBLIC_BASE_URL': 'https://r2-cdn.meophim.vip/',
            'S3_ENDPOINT_URL': 'https://s3-legacy.example.com',
            'S3_ACCESS_KEY_ID': 's3_key',
            'S3_SECRET_ACCESS_KEY': 's3_secret',
            'S3_BUCKET_NAME': 's3-legacy-bucket',
            'CDN_PUBLIC_DOMAIN': 'https://s3-cdn.meophim.vip',
        }
        with patch.dict(os.environ, r2_env, clear=True), \
             override_settings(USE_S3_STORAGE=True), \
             patch('core.services.storage_service.boto3.client', return_value=MagicMock()), \
             patch('core.services.hero_video_pipeline.boto3.client', return_value=MagicMock()):
            svc = S3R2StorageService()
            self.assertEqual(svc.bucket, 'r2-unified-bucket')
            self.assertEqual(svc.cdn_domain, 'https://r2-cdn.meophim.vip')
            self.assertEqual(svc.endpoint_url, 'https://r2acc999.r2.cloudflarestorage.com')

            hero_store = _HeroMediaStorage()
            self.assertEqual(hero_store.bucket, 'r2-unified-bucket')
            self.assertEqual(hero_store.public_base_url, 'https://r2-cdn.meophim.vip')

        # Fallback to S3_* when R2_* is absent
        s3_only_env = {
            'S3_ENDPOINT_URL': 'https://s3acc123.r2.cloudflarestorage.com',
            'S3_ACCESS_KEY_ID': 's3_only_key',
            'S3_SECRET_ACCESS_KEY': 's3_only_secret',
            'S3_BUCKET_NAME': 's3-fallback-bucket',
            'CDN_PUBLIC_DOMAIN': 'https://s3-fallback.meophim.vip/',
        }
        with patch.dict(os.environ, s3_only_env, clear=True), \
             override_settings(USE_S3_STORAGE=True), \
             patch('core.services.storage_service.boto3.client', return_value=MagicMock()), \
             patch('core.services.hero_video_pipeline.boto3.client', return_value=MagicMock()):
            svc_s3 = S3R2StorageService()
            self.assertEqual(svc_s3.bucket, 's3-fallback-bucket')
            self.assertEqual(svc_s3.cdn_domain, 'https://s3-fallback.meophim.vip')
            self.assertEqual(svc_s3.endpoint_url, 'https://s3acc123.r2.cloudflarestorage.com')

            hero_s3 = _HeroMediaStorage()
            self.assertEqual(hero_s3.bucket, 's3-fallback-bucket')
            self.assertEqual(hero_s3.public_base_url, 'https://s3-fallback.meophim.vip')
            self.assertTrue(hero_s3.is_r2_enabled)

    def test_hero_video_pipeline_adds_protocol_whitelist_and_4k_cap(self):
        from core.services.hero_video_pipeline import (
            HeroVideoPipelineError,
            _probe_video_metadata,
        )

        # Verify >4096 rejected
        big_json = json.dumps({'streams': [{'width': 5120, 'height': 2880, 'duration': '60.0'}]})
        with patch('core.services.hero_video_pipeline._get_binary', return_value='ffprobe'), \
             patch('core.services.hero_video_pipeline._run_subprocess', return_value=MagicMock(stdout=big_json)) as mock_sub:
            with self.assertRaises(HeroVideoPipelineError):
                _probe_video_metadata(Path('/tmp/source.mp4'))
            cmd = mock_sub.call_args[0][0]
            self.assertIn('-protocol_whitelist', cmd)
            wl = cmd[cmd.index('-protocol_whitelist') + 1]
            self.assertEqual(wl, 'file,https,tls,tcp,crypto')

    def test_transcoder_caps_threads_to_2_and_timeout_to_1800(self):
        from core.services.transcoder import FFmpegHLSTranscoder

        with tempfile.TemporaryDirectory() as tmp_dir:
            media_dir = Path(tmp_dir) / 'media'
            hls_dir = Path(tmp_dir) / 'hls'
            media_dir.mkdir()
            hls_dir.mkdir()
            sample = media_dir / 'input.mp4'
            sample.write_bytes(b'0' * 1024)

            with override_settings(MEDIA_ROOT=media_dir, HLS_OUTPUT_ROOT=hls_dir):
                transcoder = FFmpegHLSTranscoder(movie_id='t-movie', episode_number=1, enable_aes128=False)
                with patch('core.services.transcoder.subprocess.run', return_value=MagicMock(returncode=0, stderr=b'')) as mock_run:
                    transcoder.transcode(str(sample))

                cmd = mock_run.call_args[0][0]
                t_idx = cmd.index('-threads')
                self.assertEqual(cmd[t_idx + 1], '2')
                self.assertEqual(mock_run.call_args.kwargs.get('timeout'), 1800)


class Phase3ACeleryTasksTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='task_u', email='task_u@example.com', password='Password123!')
        self.movie = Movie.objects.create(
            name='Task Movie',
            slug='task-movie',
            sync_status='INCOMPLETE',
            is_published=True,
        )
        self.banner = HeroBannerItem.objects.create(
            movie=self.movie,
            title='Task Banner',
            hero_video_source_url='https://www.youtube.com/watch?v=zSWdZVtXT7E',
        )

    def tearDown(self):
        cache.clear()

    def test_build_hero_video_r2_task_uses_single_flight_lock(self):
        from core.tasks import build_hero_video_r2_task

        # Pre-acquire global lock -> task must skip safely without launching FFmpeg
        cache.set('hero_video_build_single_flight_lock', 'other-item', timeout=300)
        with patch('core.services.hero_video_pipeline.process_hero_item_video') as mock_pipe:
            res_locked = build_hero_video_r2_task(str(self.banner._id), force=True)
            self.assertEqual(res_locked['status'], 'locked')
            mock_pipe.assert_not_called()

        cache.delete('hero_video_build_single_flight_lock')
        with patch('core.services.hero_video_pipeline.process_hero_item_video', return_value={'status': 'READY', 'success': True}) as mock_pipe:
            res_ok = build_hero_video_r2_task(str(self.banner._id), force=True)
            self.assertEqual(res_ok['status'], 'READY')
            mock_pipe.assert_called_once_with(str(self.banner._id))
        # Lock released cleanly in finally
        self.assertIsNone(cache.get('hero_video_build_single_flight_lock'))

    def test_jit_sync_repair_auto_heal_health_and_shred_tasks(self):
        from core.services.kkphim_sync_service import SyncResult
        from core.tasks import (
            auto_heal_report_task,
            check_servers_health_task,
            jit_sync_movie_task,
            repair_incomplete_movies_task,
            shred_expired_chat_messages_task,
        )

        # 1. jit_sync_movie_task
        cache.set(f"movie_detail_v5_p0_{self.movie.slug}", {'stale': True}, timeout=300)
        fake_res = SyncResult(slug=self.movie.slug, success=True, sync_status='OK', movie_id=str(self.movie._id), episodes_synced=12)
        with patch('core.services.kkphim_sync_service.sync_movie_detail', return_value=fake_res) as mock_sync:
            res = jit_sync_movie_task(self.movie.slug)
            self.assertTrue(res['success'])
            mock_sync.assert_called_once_with(self.movie.slug)
        self.assertIsNone(cache.get(f"movie_detail_v5_p0_{self.movie.slug}"))

        # 2. repair_incomplete_movies_task
        with patch('core.services.kkphim_sync_service.sync_movie_detail', return_value=fake_res):
            rep_res = repair_incomplete_movies_task(limit=10)
            self.assertEqual(rep_res['status'], 'completed')
            self.assertEqual(rep_res['repaired'], 1)

        # 3. auto_heal_report_task
        report = BrokenReport.objects.create(movie=self.movie, issue_type='broken_link', status='pending')
        with patch('core.services.kkphim_sync_service.sync_movie_detail', return_value=fake_res):
            heal_res = auto_heal_report_task(str(report._id), self.movie.slug)
            self.assertEqual(heal_res['status'], 'resolved')
        report.refresh_from_db()
        self.assertEqual(report.status, 'resolved')

        # 4. check_servers_health_task
        node = ServerNode.objects.create(name='CDN Test', base_url='https://cdn.example.com', is_active=True)
        with patch('core.tasks.is_safe_public_url', return_value=True), \
             patch('core.tasks.requests.head', return_value=MagicMock(status_code=200)):
            h_res = check_servers_health_task()
            self.assertEqual(h_res['checked'], 1)
            self.assertIsNotNone(cache.get('admin_server_nodes_health_v1'))
        node.refresh_from_db()
        self.assertEqual(node.status, 'online')

        # 5. shred_expired_chat_messages_task
        old_msg = ChatMessage.objects.create(
            channel='support',
            sender=self.user,
            thread_user_id=self.user.id,
            content='secret expired message',
        )
        ChatMessage.objects.filter(_id=old_msg._id).update(createdAt=timezone.now() - timedelta(hours=2))
        with patch('core.services.security.get_chat_security_config', return_value={'ephemeral_ttl': 60}):
            shred_res = shred_expired_chat_messages_task()
            self.assertEqual(shred_res['shredded'], 1)
        self.assertFalse(ChatMessage.objects.filter(_id=old_msg._id).exists())

    def test_process_uploaded_hero_preview_task_completes_job_and_cleans_temp_file(self):
        from core.tasks import process_uploaded_hero_preview_task

        job = PreviewTrimJob.objects.create(
            hero_item=self.banner,
            source_url='https://upload.local/temp.mp4',
            status='PENDING',
        )
        with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as tf:
            tf.write(b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 100)
            temp_path = tf.name

        with patch('core.services.ffmpeg_trimmer.process_uploaded_preview_from_path', return_value=('preview_async_1.mp4', '/media/hero_previews/preview_async_1.mp4')):
            with self.captureOnCommitCallbacks(execute=True):
                res = process_uploaded_hero_preview_task(str(job.id), temp_path)

        self.assertEqual(res['status'], 'COMPLETED')
        job.refresh_from_db()
        self.assertEqual(job.status, 'COMPLETED')
        self.assertEqual(job.output_url, '/media/hero_previews/preview_async_1.mp4')
        self.assertFalse(os.path.exists(temp_path))
