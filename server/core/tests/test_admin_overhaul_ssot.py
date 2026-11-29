import io
import json
import os
import shutil
import tempfile
import uuid
from datetime import datetime, timezone as dt_tz
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import (
    AdminAuditLog,
    Advertisement,
    CommunitySectionConfig,
    HeroBannerItem,
    HeroBannerSettings,
    Movie,
    PreviewTrimJob,
    SiteAppearanceConfig,
    SiteFooterConfig,
    SpotlightConfig,
    SystemSetting,
    UserProfile,
)


class AdminOverhaulSSOTTestCase(TestCase):
    """
    Comprehensive integration & unit test suite for MeoPhim Admin Overhaul & SSOT:
    1. Settings save & /api/v1/site/bootstrap/ SSOT round-trip + config_version busting
    2. Audit log ISO-8601 UTC formatting & admin/superadmin RBAC
    3. IP Blacklist middleware 403 blocking (CF-Connecting-IP, XFF, REMOTE_ADDR) & DB backup
    4. Pillow crop-and-save creating real WebP (16:9, 21:9, 2:3), clamping, EXIF strip & SSRF guard
    5. FFmpeg trimming (async trim job)
    """

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.temp_media_dir = tempfile.mkdtemp(prefix='meophim_ssot_media_')
        self._override = override_settings(MEDIA_ROOT=self.temp_media_dir)
        self._override.enable()

        # 1. Superadmin
        self.superadmin = User.objects.create_superuser(
            username='ssot_superadmin',
            email='super@meophim.vip',
            password='SuperPassword123!',
        )
        UserProfile.objects.update_or_create(
            user=self.superadmin,
            defaults={'role': 'superadmin', 'tier': 'vip'},
        )
        super_token = str(RefreshToken.for_user(self.superadmin).access_token)
        self.super_headers = {'HTTP_AUTHORIZATION': f'Bearer {super_token}'}

        # 2. Admin (role='admin', is_staff=True, is_superuser=False)
        self.admin_user = User.objects.create_user(
            username='ssot_admin',
            email='admin@meophim.vip',
            password='AdminPassword123!',
            is_staff=True,
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'admin', 'tier': 'free'},
        )
        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.admin_headers = {'HTTP_AUTHORIZATION': f'Bearer {admin_token}'}

        # 3. Normal user
        self.normal_user = User.objects.create_user(
            username='ssot_viewer',
            email='viewer@meophim.vip',
            password='ViewerPassword123!',
        )
        user_token = str(RefreshToken.for_user(self.normal_user).access_token)
        self.user_headers = {'HTTP_AUTHORIZATION': f'Bearer {user_token}'}

        # Sample Movie & HeroBannerItem
        self.movie = Movie.objects.create(
            name='Dune: Part Two',
            origin_name='Dune: Hành Tinh Cát 2',
            slug='dune-part-two-ssot',
            year=2024,
            release_year=2024,
            quality='4K',
            quality_status='4K HDR',
            rating=8.9,
            description='Paul Atreides unites with the Fremen.',
            poster_url='https://cdn.example.com/dune-poster.jpg',
            backdrop_url='https://cdn.example.com/dune-backdrop.jpg',
            is_published=True,
            is_hero_eligible=True,
        )
        self.banner = HeroBannerItem.objects.create(
            movie=self.movie,
            title='Dune: Part Two',
            badge_text='4K IMAX',
            custom_backdrop='https://cdn.example.com/dune-backdrop.jpg',
            order=1,
            is_active=True,
            is_pinned=True,
        )

    def tearDown(self):
        self._override.disable()
        shutil.rmtree(self.temp_media_dir, ignore_errors=True)
        cache.clear()

    # ------------------------------------------------------------------
    # Test 1: Settings save & /api/v1/site/bootstrap/ SSOT round-trip
    # ------------------------------------------------------------------
    def test_settings_save_and_bootstrap_ssot_round_trip(self):
        # Normal user cannot save settings
        forbidden = self.client.post(
            '/api/admin-suite/settings/save/',
            {'site_name': 'Hacked'},
            format='json',
            **self.user_headers,
        )
        self.assertIn(forbidden.status_code, (401, 403))

        # Initial bootstrap fetch
        boot1 = self.client.get('/api/v1/site/bootstrap/')
        self.assertEqual(boot1.status_code, 200)
        d1 = boot1.json()
        for key in ('brand', 'theme', 'hero', 'spotlight', 'community', 'footer', 'ads', 'config_version'):
            self.assertIn(key, d1)
        self.assertIsInstance(d1['config_version'], int)
        v1 = d1['config_version']

        # Admin (non-superuser) saves partial settings payload
        save_resp = self.client.post(
            '/api/admin-suite/settings/save/',
            {
                'site_name': 'MeoPhim Cinema SSOT',
                'header_announcement_enabled': True,
                'header_announcement_text': 'Bảo trì server 02:00 sáng',
                'header_announcement_link': '/thong-bao',
            },
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(save_resp.status_code, 200)
        self.assertEqual(save_resp.data.get('status'), 'ok')
        self.assertIn('detail', save_resp.data)

        # Bootstrap immediately reflects updated brand & incremented config_version
        boot2 = self.client.get('/api/v1/site/bootstrap/')
        self.assertEqual(boot2.status_code, 200)
        d2 = boot2.json()
        self.assertGreater(d2['config_version'], v1)
        self.assertEqual(d2['brand']['site_name'], 'MeoPhim Cinema SSOT')
        self.assertTrue(d2['brand']['header_announcement_enabled'])
        self.assertEqual(d2['brand']['header_announcement_text'], 'Bảo trì server 02:00 sáng')
        self.assertEqual(d2['brand']['header_announcement_link'], '/thong-bao')

        # Check theme & css_variables in bootstrap after appearance update
        v2 = d2['config_version']
        app_resp = self.client.put(
            '/api/appearance/config/',
            {'theme_preset': 'obsidian_cinema', 'accent': '#e50914'},
            format='json',
            **self.super_headers,
        )
        self.assertEqual(app_resp.status_code, 200)

        boot3 = self.client.get('/api/v1/site/bootstrap/')
        self.assertEqual(boot3.status_code, 200)
        d3 = boot3.json()
        self.assertGreater(d3['config_version'], v2)
        self.assertEqual(d3['theme']['theme_preset'], 'obsidian_cinema')
        self.assertEqual(d3['theme']['accent'], '#e50914')
        self.assertEqual(d3['theme']['css_variables']['--accent'], '#e50914')

        # Check footer update bumps config_version & updates bootstrap
        v3 = d3['config_version']
        footer_resp = self.client.patch(
            '/api/admin-suite/site-config/footer/',
            {'tagline': 'SSOT Footer Tagline 2026'},
            format='json',
            **self.super_headers,
        )
        self.assertEqual(footer_resp.status_code, 200)
        boot4 = self.client.get('/api/v1/site/bootstrap/')
        self.assertEqual(boot4.status_code, 200)
        d4 = boot4.json()
        self.assertGreater(d4['config_version'], v3)
        self.assertEqual(d4['footer']['tagline'], 'SSOT Footer Tagline 2026')

        # Check ads master switch & ad create bump config_version & reflect in bootstrap
        v4 = d4['config_version']
        ad_resp = self.client.post(
            '/api/admin-suite/ads/manage/create/',
            {'title': 'Header Banner Test', 'position': 'header_banner', 'is_active': True},
            format='json',
            **self.super_headers,
        )
        self.assertEqual(ad_resp.status_code, 201)
        boot5 = self.client.get('/api/v1/site/bootstrap/')
        d5 = boot5.json()
        self.assertGreater(d5['config_version'], v4)
        self.assertIn('header_banner', d5['ads']['active_positions'])

        # Check hero items structure in bootstrap
        self.assertGreaterEqual(len(d5['hero']['items']), 1)
        hero_item = d5['hero']['items'][0]
        self.assertEqual(hero_item['id'], str(self.banner._id))
        self.assertEqual(hero_item['movie']['name'], 'Dune: Part Two')
        self.assertIn('rating', hero_item['movie'])
        self.assertIn('description', hero_item['movie'])
        self.assertIn('aspect_ratio', hero_item)

    # ------------------------------------------------------------------
    # Test 2: Audit log ISO-8601 formatting
    # ------------------------------------------------------------------
    def test_audit_log_iso8601_formatting_and_admin_access(self):
        AdminAuditLog.objects.create(
            user=self.admin_user,
            username=self.admin_user.username,
            action='SAVE_SYSTEM_SETTINGS',
            target_model='SystemSetting',
            target_id='site_name',
            ip_address='198.51.100.10',
            details='Updated site_name',
        )

        # Admin role can fetch audit logs
        resp = self.client.get('/api/admin-suite/audit-logs/', **self.admin_headers)
        self.assertEqual(resp.status_code, 200)
        self.assertIsInstance(resp.data, list)
        self.assertGreaterEqual(len(resp.data), 1)

        entry = resp.data[0]
        self.assertIn('created_at', entry)
        self.assertIn('timestamp', entry)
        self.assertEqual(entry['created_at'], entry['timestamp'])

        # Verify strict ISO-8601 UTC format (parseable via datetime.fromisoformat)
        parsed = datetime.fromisoformat(entry['created_at'])
        self.assertIsNotNone(parsed.tzinfo)
        self.assertEqual(parsed.utcoffset().total_seconds(), 0)

        # Normal user denied
        denied = self.client.get('/api/admin-suite/audit-logs/', **self.user_headers)
        self.assertIn(denied.status_code, (401, 403))

    # ------------------------------------------------------------------
    # Test 3: IP Blacklist middleware 403 blocking & Database Backup
    # ------------------------------------------------------------------
    def test_ip_blacklist_middleware_403_and_db_backup(self):
        bad_ip_1 = '203.0.113.55'
        bad_ip_2 = '198.51.100.88'

        # Admin (not just superadmin) adds IP to blacklist
        add_resp = self.client.post(
            '/api/admin-suite/security/ip-blacklist/add/',
            {'ip': bad_ip_1},
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(add_resp.status_code, 200)
        self.assertIn(bad_ip_1, add_resp.data['blacklisted_ips'])

        # Blocked via REMOTE_ADDR
        r_remote = self.client.get('/healthz/', REMOTE_ADDR=bad_ip_1)
        self.assertEqual(r_remote.status_code, 403)
        self.assertIn('Access Denied', r_remote.json()['detail'])

        # Blocked via CF-Connecting-IP
        r_cf = self.client.get('/healthz/', HTTP_CF_CONNECTING_IP=bad_ip_1, REMOTE_ADDR='10.0.0.2')
        self.assertEqual(r_cf.status_code, 403)

        # Blocked via X-Forwarded-For
        r_xff = self.client.get('/healthz/', HTTP_X_FORWARDED_FOR=f'{bad_ip_1}, 10.0.0.2')
        self.assertEqual(r_xff.status_code, 403)

        # Login route exempted
        r_login = self.client.post(
            '/api/admin-suite/auth/login/',
            {'username': 'nope', 'password': 'bad'},
            format='json',
            HTTP_CF_CONNECTING_IP=bad_ip_1,
        )
        self.assertNotEqual(r_login.status_code, 403)

        # Admin removes IP -> unblocked immediately
        rem_resp = self.client.post(
            '/api/admin-suite/security/ip-blacklist/remove/',
            {'ip': bad_ip_1},
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(rem_resp.status_code, 200)
        self.assertNotIn(bad_ip_1, rem_resp.data['blacklisted_ips'])

        r_unblocked = self.client.get('/healthz/', HTTP_CF_CONNECTING_IP=bad_ip_1)
        self.assertEqual(r_unblocked.status_code, 200)

        # Database backup endpoint restricted strictly to superadmin (CRIT-09)
        non_super_resp = self.client.get('/api/admin-suite/backup/download/', **self.admin_headers)
        self.assertEqual(non_super_resp.status_code, 403)

        with patch('core.views.admin_suite_views.call_command', create=True) as _:
            backup_resp = self.client.get('/api/admin-suite/backup/download/', **self.super_headers)
            # In SQLite test DB (:memory: or file), sqlite engine handles or returns 200/404 cleanly;
            # verify permission check passed (never 401/403) and if SQLite file exists returns 200
            self.assertNotIn(backup_resp.status_code, (401, 403))

        # Test SQLite snapshot creation explicitly with a temporary sqlite file
        tmp_db = tempfile.NamedTemporaryFile(suffix='.sqlite3', delete=False)
        tmp_db.close()
        try:
            import sqlite3
            conn = sqlite3.connect(tmp_db.name)
            conn.execute('CREATE TABLE test_t (id INTEGER PRIMARY KEY)')
            conn.commit()
            conn.close()

            with patch.dict(
                settings.DATABASES['default'],
                {'ENGINE': 'django.db.backends.sqlite3', 'NAME': tmp_db.name},
            ):
                snap_resp = self.client.get('/api/admin-suite/backup/download/', **self.super_headers)
                self.assertEqual(snap_resp.status_code, 200)
                self.assertIn('attachment; filename="meophim_backup_', snap_resp['Content-Disposition'])
                self.assertTrue(snap_resp.content.startswith(b'SQLite format 3'))
        finally:
            if os.path.exists(tmp_db.name):
                os.remove(tmp_db.name)

    # ------------------------------------------------------------------
    # Test 4: Pillow crop-and-save creating real WebP
    # ------------------------------------------------------------------
    def _make_test_png_bytes(self, width=800, height=600, mode='RGBA') -> bytes:
        img = Image.new(mode, (width, height), (220, 80, 40, 200) if mode == 'RGBA' else (220, 80, 40))
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        return buf.getvalue()

    def test_pillow_crop_and_save_webp_export_and_ssrf(self):
        boot_before = self.client.get('/api/v1/site/bootstrap/').json()
        v_before = boot_before['config_version']

        # 4a. Upload RGBA image + out-of-bounds crop coords -> clamped + 16:9 WebP (1920x1080)
        png_bytes = self._make_test_png_bytes(width=800, height=500, mode='RGBA')
        upload = SimpleUploadedFile('hero_src.png', png_bytes, content_type='image/png')

        resp = self.client.post(
            f'/api/admin-suite/hero-banners/{self.banner._id}/crop-and-save/',
            {
                'image': upload,
                'aspect_ratio': '16:9',
                'croppedAreaPixels': json.dumps({'x': -25, 'y': 10, 'width': 900, 'height': 450}),
            },
            format='multipart',
            **self.admin_headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data.get('status'), 'ok')
        self.assertIn('/media/hero_banners/hero_', resp.data['custom_image_url'])
        self.assertIn('.webp?v=', resp.data['custom_image_url'])

        self.banner.refresh_from_db()
        self.assertEqual(self.banner.image_focal_x, 50.0)
        self.assertEqual(self.banner.image_focal_y, 50.0)
        self.assertEqual(self.banner.image_scale, 1.0)
        self.assertEqual(self.banner.crop_transform['aspect_ratio'], '16:9')
        # Verify clamping applied cleanly
        self.assertEqual(self.banner.crop_transform['cropped_area'], {'x': 0, 'y': 10, 'width': 800, 'height': 450})

        # Verify actual WebP file on disk
        webp_path = Path(self.temp_media_dir) / 'hero_banners' / self.banner.custom_image_file
        self.assertTrue(webp_path.is_file())
        with Image.open(webp_path) as saved_img:
            self.assertEqual(saved_img.format, 'WEBP')
            self.assertEqual(saved_img.size, (1920, 1080))
            self.assertEqual(saved_img.getexif(), {})

        # Verify bootstrap config_version bumped
        boot_after = self.client.get('/api/v1/site/bootstrap/').json()
        self.assertGreater(boot_after['config_version'], v_before)

        # 4b. Test 21:9 & 2:3 via source_image_url (mocking validate_safe_stream_url + requests.get)
        mock_resp = MagicMock()
        mock_resp.headers = {'Content-Length': str(len(png_bytes))}
        mock_resp.iter_content.return_value = [png_bytes]
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False

        with patch('core.views.hero_banner_views.validate_safe_stream_url', return_value='https://cdn.example.com/art.png'), \
             patch('core.views.hero_banner_views.requests.get', return_value=mock_resp):
            resp_21_9 = self.client.post(
                f'/api/admin-suite/hero-banners/{self.banner._id}/crop-and-save/',
                {
                    'source_image_url': 'https://cdn.example.com/art.png',
                    'aspect_ratio': '21:9',
                    'croppedAreaPixels': {'x': 20, 'y': 20, 'width': 700, 'height': 300},
                },
                format='json',
                **self.admin_headers,
            )
        self.assertEqual(resp_21_9.status_code, 200)
        self.banner.refresh_from_db()
        webp_21_9 = Path(self.temp_media_dir) / 'hero_banners' / self.banner.custom_image_file
        with Image.open(webp_21_9) as saved_21_9:
            self.assertEqual(saved_21_9.format, 'WEBP')
            self.assertEqual(saved_21_9.size, (2560, 1097))

        # 4c. SSRF protection blocks private/loopback IP URLs
        ssrf_resp = self.client.post(
            f'/api/admin-suite/hero-banners/{self.banner._id}/crop-and-save/',
            {
                'source_image_url': 'http://127.0.0.1/secret.png',
                'aspect_ratio': '2:3',
                'croppedAreaPixels': {'x': 0, 'y': 0, 'width': 100, 'height': 150},
            },
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(ssrf_resp.status_code, 400)

    # ------------------------------------------------------------------
    # Test 5: FFmpeg trimming
    # ------------------------------------------------------------------
    def test_ffmpeg_trimming_endpoint_and_async_worker(self):
        from core.services.ffmpeg_trimmer import process_preview_trim_job_async

        boot_before = self.client.get('/api/v1/site/bootstrap/').json()
        v_before = boot_before['config_version']

        # 5a. Trim endpoint validates SSRF and creates PreviewTrimJob
        ssrf_trim = self.client.post(
            '/api/admin-suite/hero-preview/trim/',
            {
                'hero_item_id': str(self.banner._id),
                'source_url': 'http://169.254.169.254/latest/meta-data/',
                'start_sec': 5,
                'duration_sec': 15,
            },
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(ssrf_trim.status_code, 400)

        with patch('core.views.hero_preview_views.validate_safe_stream_url', return_value='https://cdn.example.com/movie.m3u8'), \
             patch('core.views.hero_preview_views.dispatch_preview_trim_job') as mock_dispatch:
            with self.captureOnCommitCallbacks(execute=True):
                trim_resp = self.client.post(
                    '/api/admin-suite/hero-preview/trim/',
                    {
                        'hero_item_id': str(self.banner._id),
                        'source_url': 'https://cdn.example.com/movie.m3u8',
                        'start_sec': 12.0,
                        'duration_sec': 18.0,
                    },
                    format='json',
                    **self.admin_headers,
                )

        self.assertEqual(trim_resp.status_code, 202)
        job_id = trim_resp.data['job_id']
        mock_dispatch.assert_called_once()

        # 5b. Run async worker with mocked subprocess.run producing valid MP4 bytes (>10KB)
        def fake_ffmpeg_run(cmd, **kwargs):
            out_path = cmd[-1]
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            with open(out_path, 'wb') as f:
                f.write(b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 16384)
            proc = MagicMock()
            proc.returncode = 0
            proc.stderr = ''
            return proc

        with patch('core.services.ffmpeg_trimmer.validate_safe_stream_url', side_effect=lambda u: u), \
                patch('core.services.ffmpeg_trimmer.subprocess.run', side_effect=fake_ffmpeg_run):
            with self.captureOnCommitCallbacks(execute=True):
                process_preview_trim_job_async(job_id)

        job = PreviewTrimJob.objects.get(id=job_id)
        self.assertEqual(job.status, 'COMPLETED')
        self.assertTrue(job.output_url.startswith('/media/hero_previews/preview_'))

        self.banner.refresh_from_db()
        self.assertEqual(self.banner.preview_video_url, job.output_url)

        # Verify output file exists in MEDIA_ROOT/hero_previews/
        preview_path = Path(self.temp_media_dir) / 'hero_previews' / self.banner.preview_file_name
        self.assertTrue(preview_path.is_file())
        self.assertGreater(preview_path.stat().st_size, 10240)

        # Verify bootstrap config_version bumped on completion
        boot_after = self.client.get('/api/v1/site/bootstrap/').json()
        self.assertGreater(boot_after['config_version'], v_before)
        self.assertEqual(boot_after['hero']['items'][0]['preview_video_url'], job.output_url)
