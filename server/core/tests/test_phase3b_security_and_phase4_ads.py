import base64
import hashlib
import hmac
import io
import json
import secrets
import uuid
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import Resolver404, resolve
from django.utils import timezone
from PIL import Image
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import (
    AdminAuditLog,
    Advertisement,
    ChatMessage,
    HeroBannerItem,
    Movie,
    PreviewTrimJob,
    PromoBanner,
    SystemSetting,
    UserProfile,
)


def _make_jwt_headers(user):
    refresh = RefreshToken.for_user(user)
    return {
        'HTTP_AUTHORIZATION': f'Bearer {str(refresh.access_token)}',
    }, str(refresh.access_token), str(refresh)


def _make_png_bytes(width=120, height=80, color=(20, 120, 220)):
    buf = io.BytesIO()
    Image.new('RGB', (width, height), color).save(buf, format='PNG')
    return buf.getvalue()


class Phase3BSecurityAndPhase4AdsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

        self.superadmin = User.objects.create_superuser(
            username='sa_p3b@meophim.vip',
            email='sa_p3b@meophim.vip',
            password='Password123!',
            first_name='Super Admin',
        )
        UserProfile.objects.update_or_create(
            user=self.superadmin,
            defaults={'role': 'superadmin', 'tier': 'vip'},
        )

        self.admin_user = User.objects.create_user(
            username='admin_p3b@meophim.vip',
            email='admin_p3b@meophim.vip',
            password='Password123!',
            is_staff=True,
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'admin', 'tier': 'free'},
        )

        self.editor_user = User.objects.create_user(
            username='editor_p3b@meophim.vip',
            email='editor_p3b@meophim.vip',
            password='Password123!',
            is_staff=True,
        )
        UserProfile.objects.update_or_create(
            user=self.editor_user,
            defaults={'role': 'editor', 'tier': 'free'},
        )

        self.mod_user = User.objects.create_user(
            username='mod_p3b@meophim.vip',
            email='mod_p3b@meophim.vip',
            password='Password123!',
            is_staff=True,
        )
        UserProfile.objects.update_or_create(
            user=self.mod_user,
            defaults={'role': 'moderator', 'tier': 'free'},
        )

        self.normal_user = User.objects.create_user(
            username='viewer_p3b@meophim.vip',
            email='viewer_p3b@meophim.vip',
            password='Password123!',
        )
        UserProfile.objects.update_or_create(
            user=self.normal_user,
            defaults={'role': 'user', 'tier': 'free'},
        )

        self.vip_user = User.objects.create_user(
            username='vip_p3b@meophim.vip',
            email='vip_p3b@meophim.vip',
            password='Password123!',
        )
        UserProfile.objects.update_or_create(
            user=self.vip_user,
            defaults={
                'role': 'user',
                'tier': 'vip',
                'vip_expires_at': timezone.now() + timedelta(days=30),
            },
        )

        self.banned_staff = User.objects.create_user(
            username='banned_staff@meophim.vip',
            email='banned_staff@meophim.vip',
            password='Password123!',
            is_staff=True,
        )
        UserProfile.objects.update_or_create(
            user=self.banned_staff,
            defaults={'role': 'admin', 'is_banned': True},
        )

        self.sa_headers, self.sa_access, self.sa_refresh = _make_jwt_headers(self.superadmin)
        self.admin_headers, _, _ = _make_jwt_headers(self.admin_user)
        self.editor_headers, _, _ = _make_jwt_headers(self.editor_user)
        self.mod_headers, _, _ = _make_jwt_headers(self.mod_user)
        self.user_headers, self.user_access, self.user_refresh = _make_jwt_headers(self.normal_user)
        self.vip_headers, self.vip_access, _ = _make_jwt_headers(self.vip_user)
        self.banned_headers, _, _ = _make_jwt_headers(self.banned_staff)

        self.movie = Movie.objects.create(
            name='Phase 3B Test Movie',
            slug='phase-3b-test-movie',
            is_published=True,
            backdrop_url='https://cdn.example.com/desktop-orig.jpg',
        )
        self.hero_item = HeroBannerItem.objects.create(
            movie=self.movie,
            title='Hero 3B',
            hero_backdrop_url='https://cdn.example.com/desktop-hero.jpg',
            image_url='https://cdn.example.com/desktop-hero.jpg',
            hero_video_source_url='https://www.youtube.com/watch?v=dQw4w9WgXcQ',
            hero_video_desktop_url='https://r2.example.com/desktop.mp4',
            hero_video_mobile_url='https://r2.example.com/mobile.mp4',
            hero_video_status='READY',
            is_active=True,
            order=1,
        )

    def tearDown(self):
        cache.clear()

    # ------------------------------------------------------------------
    # 1. Fail-Closed DRF Settings & Celery Beat Schedule
    # ------------------------------------------------------------------
    def test_settings_fail_closed_and_celery_schedules(self):
        rf = settings.REST_FRAMEWORK
        self.assertEqual(
            rf.get('DEFAULT_PERMISSION_CLASSES'),
            ('rest_framework.permissions.IsAuthenticated',),
        )
        rates = rf.get('DEFAULT_THROTTLE_RATES', {})
        self.assertIn('telemetry', rates)
        self.assertIn('ad_track', rates)
        self.assertTrue(getattr(settings, 'CHAT_ENCRYPTION_KEY', ''))
        self.assertNotEqual(settings.CHAT_ENCRYPTION_KEY, settings.SECRET_KEY)

        beat = settings.CELERY_BEAT_SCHEDULE
        beat_tasks = {cfg['task']: cfg['schedule'] for cfg in beat.values()}
        self.assertIn('core.tasks.retry_sync_outbox_task', beat_tasks)
        self.assertEqual(beat_tasks['core.tasks.retry_sync_outbox_task'], 120.0)
        self.assertIn('core.tasks.shred_expired_chat_messages_task', beat_tasks)
        self.assertEqual(beat_tasks['core.tasks.shred_expired_chat_messages_task'], 600.0)

    # ------------------------------------------------------------------
    # 2. Phase 4 Ads Bundle & Admin CRUD Hardening
    # ------------------------------------------------------------------
    def test_ads_bundle_priority_device_schedule_skip0_and_vip_exclusion(self):
        now = timezone.now()
        ad_low = Advertisement.objects.create(
            title='Low Priority Desktop',
            position='header_banner',
            media_type='image',
            media_url='https://cdn.meophim.vip/low.jpg',
            target_url='https://meophim.vip/low',
            device_target='desktop',
            priority=10,
            skip_delay_seconds=5,
            is_active=True,
        )
        ad_high = Advertisement.objects.create(
            title='High Priority All',
            position='header_banner',
            media_type='image',
            media_url='https://cdn.meophim.vip/high.jpg',
            target_url='https://meophim.vip/high',
            device_target='all',
            priority=90,
            skip_delay_seconds=0,
            is_active=True,
        )
        Advertisement.objects.create(
            title='Mobile Only Ad',
            position='catfish_bottom',
            media_type='image',
            media_url='https://cdn.meophim.vip/mob.jpg',
            target_url='https://meophim.vip/mob',
            device_target='mobile',
            priority=80,
            is_active=True,
        )
        # Out-of-window scheduled ads
        Advertisement.objects.create(
            title='Future Ad',
            position='header_banner',
            media_type='image',
            media_url='https://cdn.meophim.vip/future.jpg',
            start_at=now + timedelta(hours=2),
            is_active=True,
        )
        Advertisement.objects.create(
            title='Expired Ad',
            position='header_banner',
            media_type='image',
            media_url='https://cdn.meophim.vip/expired.jpg',
            end_at=now - timedelta(hours=2),
            is_active=True,
        )
        # Legacy raw HTML ad must NEVER be returned in public bundle
        Advertisement.objects.create(
            title='Legacy Evil HTML',
            position='header_banner',
            media_type='html',
            html_content='<script>alert(1)</script>',
            is_active=True,
        )

        # Desktop anonymous viewer
        resp_desktop = self.client.get('/api/ads/bundle/?device=desktop')
        self.assertEqual(resp_desktop.status_code, status.HTTP_200_OK)
        data = resp_desktop.json()
        self.assertTrue(data['enabled'])
        self.assertTrue(data['hide_for_vip'])
        self.assertFalse(data['is_vip'])
        header_ads = data['ads_by_position'].get('header_banner', [])
        self.assertEqual([a['_id'] for a in header_ads], [str(ad_high._id), str(ad_low._id)])
        self.assertEqual(header_ads[0]['skip_delay_seconds'], 0)
        # Anonymous viewer receives all active ads; client-side renders responsively
        self.assertIn('catfish_bottom', data['ads_by_position'])
        for ad in data['ads']:
            self.assertNotIn('html_content', ad)
            self.assertNotIn('script_url', ad)
            self.assertIn(ad['media_type'], ('image', 'video', 'native_card'))

        # Mobile anonymous viewer sees all active ads
        resp_mobile = self.client.get('/api/ads/bundle/?device=mobile')
        self.assertEqual(resp_mobile.status_code, status.HTTP_200_OK)
        m_data = resp_mobile.json()
        m_titles = [a['title'] for a in m_data['ads']]
        self.assertIn('Mobile Only Ad', m_titles)
        self.assertIn('High Priority All', m_titles)
        self.assertIn('Low Priority Desktop', m_titles)

        # Authenticated VIP viewer gets empty ads!
        resp_vip = self.client.get('/api/ads/bundle/?device=desktop', **self.vip_headers)
        self.assertEqual(resp_vip.status_code, status.HTTP_200_OK)
        v_data = resp_vip.json()
        self.assertTrue(v_data['is_vip'])
        self.assertEqual(v_data['ads'], [])
        self.assertEqual(v_data['ads_by_position'], {})

    def test_ads_admin_crud_xss_rejection_skip0_invalid_uuid_and_audit_log(self):
        # 1. Reject javascript: URL
        r_js = self.client.post(
            '/api/ads/manage/create/',
            {
                'title': 'XSS Attempt',
                'position': 'header_banner',
                'media_type': 'image',
                'media_url': 'https://cdn.meophim.vip/ad.jpg',
                'target_url': 'javascript:alert(1)',
            },
            format='json',
            **self.sa_headers,
        )
        self.assertEqual(r_js.status_code, status.HTTP_400_BAD_REQUEST)

        # 2. Reject raw html_content & media_type='html'
        r_html = self.client.post(
            '/api/ads/manage/create/',
            {
                'title': 'HTML Ad',
                'position': 'header_banner',
                'media_type': 'html',
                'html_content': '<img src=x onerror=alert(1)>',
            },
            format='json',
            **self.sa_headers,
        )
        self.assertEqual(r_html.status_code, status.HTTP_400_BAD_REQUEST)

        # 3. Create valid ad with skip_delay_seconds=0 -> persists 0 + logs AdminAuditLog
        r_ok = self.client.post(
            '/api/ads/manage/create/',
            {
                'title': 'Clean Pre-roll Zero Skip',
                'position': 'player_preroll',
                'media_type': 'video',
                'media_url': 'https://cdn.meophim.vip/preroll.mp4',
                'target_url': 'https://meophim.vip/offer',
                'skip_delay_seconds': 0,
                'priority': 85,
                'device_target': 'all',
            },
            format='json',
            **self.sa_headers,
        )
        self.assertEqual(r_ok.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r_ok.json()['skip_delay_seconds'], 0)
        ad_id = r_ok.json()['_id']
        self.assertEqual(Advertisement.objects.get(_id=ad_id).skip_delay_seconds, 0)
        self.assertTrue(
            AdminAuditLog.objects.filter(target_model='Advertisement', target_id=ad_id).exists()
        )

        # 4. Invalid UUID on update/delete returns 400 or 404 (NEVER 500!)
        r_bad_upd = self.client.put(
            '/api/ads/manage/not-a-uuid/update/',
            {'title': 'Updated'},
            format='json',
            **self.sa_headers,
        )
        self.assertIn(r_bad_upd.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND))

        r_bad_del = self.client.delete(
            '/api/ads/manage/not-a-uuid/delete/',
            **self.sa_headers,
        )
        self.assertIn(r_bad_del.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND))

        # 5. Valid delete succeeds and writes audit log
        r_del = self.client.delete(f'/api/ads/manage/{ad_id}/delete/', **self.sa_headers)
        self.assertEqual(r_del.status_code, status.HTTP_200_OK)
        self.assertFalse(Advertisement.objects.filter(_id=ad_id).exists())

    # ------------------------------------------------------------------
    # 3. RBAC Fail-Closed Matrix & No UUID Oracle
    # ------------------------------------------------------------------
    def test_rbac_fail_closed_for_moderator_and_no_uuid_oracle(self):
        # Moderator MUST get 403 on hero_preview_views
        self.assertEqual(
            self.client.get(
                f'/api/admin-suite/hero-preview/movie-sources/{self.movie._id}/',
                **self.mod_headers,
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Moderator MUST get 403 on appearance mutations
        self.assertEqual(
            self.client.put(
                '/api/appearance/config/',
                {'theme_preset': 'obsidian_cinema'},
                format='json',
                **self.mod_headers,
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                '/api/appearance/hero-banners/reorder/',
                [{'id': str(self.hero_item._id), 'order': 2}],
                format='json',
                **self.mod_headers,
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.delete(
                f'/api/appearance/hero-banners/{self.hero_item._id}/',
                **self.mod_headers,
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Moderator MUST get 403 on chat admin threads & security config write
        self.assertEqual(
            self.client.get('/api/chat/admin/threads/', **self.mod_headers).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                f'/api/chat/admin/threads/{self.normal_user.id}/shred/',
                **self.mod_headers,
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Moderator MUST get 403 on ad_views admin
        self.assertEqual(
            self.client.get('/api/ads/manage/', **self.mod_headers).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                '/api/ads/manage/create/',
                {'title': 'Unauthorized', 'position': 'header_banner'},
                format='json',
                **self.mod_headers,
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Moderator CAN read analytics_views (read-only dashboard charts, aligned with dashboard/realtime RBAC)
        self.assertEqual(
            self.client.get('/api/admin-suite/analytics/kpi/', **self.mod_headers).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self.client.get('/api/admin-suite/analytics/rankings/', **self.mod_headers).status_code,
            status.HTTP_200_OK,
        )

        # Unauthenticated DELETE on nonexistent UUID returns 401/403 (NOT 404 UUID oracle!)
        random_id = uuid.uuid4()
        r_unauth_del = self.client.delete(f'/api/appearance/hero-banners/{random_id}/')
        self.assertIn(r_unauth_del.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

        # Banned staff user MUST be blocked on appearance mutations
        r_banned = self.client.put(
            '/api/appearance/config/',
            {'theme_preset': 'obsidian_cinema'},
            format='json',
            **self.banned_headers,
        )
        self.assertIn(r_banned.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

        # Analytics invalid numeric query param returns 400 (not 500)
        r_bad_q = self.client.get(
            '/api/admin-suite/analytics/rankings/?page=notanumber',
            **self.admin_headers,
        )
        self.assertEqual(r_bad_q.status_code, status.HTTP_400_BAD_REQUEST)

    # ------------------------------------------------------------------
    # 4. Async 202 Delegation, Mobile Backdrop Isolation & Bootstrap Fields
    # ------------------------------------------------------------------
    def test_hero_preview_upload_and_scan_batch_and_rebuild_video_return_202(self):
        fake_mp4 = SimpleUploadedFile(
            'preview.mp4',
            b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 256,
            content_type='video/mp4',
        )
        with patch('core.views.hero_preview_views.process_uploaded_hero_preview_task.delay') as mock_upload_delay:
            with self.captureOnCommitCallbacks(execute=True):
                r_up = self.client.post(
                    '/api/admin-suite/hero-preview/upload/',
                    {'hero_item_id': str(self.hero_item._id), 'file': fake_mp4},
                    format='multipart',
                    **self.editor_headers,
                )
        self.assertEqual(r_up.status_code, status.HTTP_202_ACCEPTED)
        body = r_up.json()
        self.assertIn('job_id', body)
        mock_upload_delay.assert_called_once()
        # Clean up staged temp file created during upload
        staged_path = mock_upload_delay.call_args[0][1]
        import os
        if os.path.exists(staged_path):
            os.remove(staged_path)

        with patch('core.views.hero_banner_views.run_auto_scan_batch_task.delay') as mock_scan_delay:
            r_scan = self.client.post(
                '/api/admin-suite/hero-banners/scan-batch/',
                {'batch_size': 20},
                format='json',
                **self.editor_headers,
            )
        self.assertEqual(r_scan.status_code, status.HTTP_202_ACCEPTED)
        mock_scan_delay.assert_called_once()

        with patch('core.views.hero_banner_views.build_hero_video_r2_task.delay') as mock_build_delay:
            r_reb = self.client.post(
                f'/api/admin/hero-banners/{self.hero_item._id}/rebuild-video/',
                {'hero_video_source_url': 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'},
                format='json',
                **self.editor_headers,
            )
        self.assertEqual(r_reb.status_code, status.HTTP_202_ACCEPTED)
        mock_build_delay.assert_called_once()

    def test_hero_mobile_backdrop_upload_does_not_overwrite_desktop_backdrop(self):
        import os

        orig_desktop = self.hero_item.hero_backdrop_url
        png_file = SimpleUploadedFile('mobile_bg.png', _make_png_bytes(), content_type='image/png')
        r_mob = self.client.post(
            f'/api/admin/hero-banners/{self.hero_item._id}/upload-custom/',
            {'file': png_file, 'media_kind': 'mobile_backdrop', 'target': 'mobile_backdrop'},
            format='multipart',
            **self.editor_headers,
        )
        self.assertEqual(r_mob.status_code, status.HTTP_200_OK)
        data = r_mob.json()
        mob_url = data.get('hero_mobile_backdrop_url', '')
        self.assertTrue(mob_url.startswith('/media/hero_banners/'))
        try:
            self.hero_item.refresh_from_db()
            self.assertEqual(self.hero_item.hero_backdrop_url, orig_desktop)
        finally:
            rel_path = mob_url.replace('/media/', '', 1).lstrip('/')
            full_path = os.path.join(settings.MEDIA_ROOT, rel_path)
            if os.path.isfile(full_path):
                os.remove(full_path)

    def test_site_bootstrap_includes_hero_video_fields(self):
        resp = self.client.get('/api/v1/site/bootstrap/?fresh=1')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        items = resp.json().get('hero', {}).get('items', [])
        self.assertTrue(len(items) >= 1)
        first = items[0]
        self.assertEqual(first.get('hero_video_desktop_url'), 'https://r2.example.com/desktop.mp4')
        self.assertEqual(first.get('hero_video_mobile_url'), 'https://r2.example.com/mobile.mp4')
        self.assertEqual(first.get('hero_video_source_url'), 'https://www.youtube.com/watch?v=dQw4w9WgXcQ')
        self.assertEqual(first.get('hero_video_status'), 'READY')

    # ------------------------------------------------------------------
    # 5. Logout JTI Revocation, Unban Lockout Fix, Forgot-Password Uniformity & No Hardcoded Bank
    # ------------------------------------------------------------------
    def test_logout_revokes_access_and_refresh_jti_immediately(self):
        # Access token works before logout
        ok_resp = self.client.get('/api/users/profile/', **self.user_headers)
        self.assertEqual(ok_resp.status_code, status.HTTP_200_OK)

        # Call logout passing both access header and refresh body
        logout_resp = self.client.post(
            '/api/users/logout/',
            {'refresh': self.user_refresh},
            format='json',
            **self.user_headers,
        )
        self.assertEqual(logout_resp.status_code, status.HTTP_200_OK)

        # Same access JWT MUST immediately fail with 401!
        after_resp = self.client.get('/api/users/profile/', **self.user_headers)
        self.assertEqual(after_resp.status_code, status.HTTP_401_UNAUTHORIZED)

        # Same refresh JWT MUST immediately fail with 401!
        ref_resp = self.client.post(
            '/api/users/token/refresh/',
            {'refresh': self.user_refresh},
            format='json',
        )
        self.assertEqual(ref_resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_login_after_unban_clears_both_revocation_keys(self):
        cache.set(f'revoked_user_{self.normal_user.id}', True, timeout=3600)
        cache.set(f'revoked_users:{self.normal_user.id}', True, timeout=3600)

        login_resp = self.client.post(
            '/api/users/login/',
            {'username': self.normal_user.email, 'password': 'Password123!'},
            format='json',
        )
        self.assertEqual(login_resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(cache.get(f'revoked_user_{self.normal_user.id}'))
        self.assertIsNone(cache.get(f'revoked_users:{self.normal_user.id}'))

    def test_forgot_password_rate_limit_prevents_user_enumeration_and_no_hardcoded_bank(self):
        # Non-existent email: 1st -> 200, 2nd within 60s -> 429 (identical to existing email!)
        r1 = self.client.post(
            '/api/users/forgot-password/',
            {'email': 'does_not_exist@example.com'},
            format='json',
        )
        r2 = self.client.post(
            '/api/users/forgot-password/',
            {'email': 'does_not_exist@example.com'},
            format='json',
        )
        self.assertEqual(r1.status_code, status.HTTP_200_OK)
        self.assertEqual(r2.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

        # No hardcoded sample bank account or crypto wallet
        from core.views.user_views import _get_bank_config
        cfg = _get_bank_config()
        self.assertEqual(cfg['account_number'], '')
        self.assertEqual(cfg['crypto_info']['wallet_address'], '')

    # ------------------------------------------------------------------
    # 6. Dual-VPS Edge & Core URL Hygiene
    # ------------------------------------------------------------------
    def test_edge_and_core_url_hygiene(self):
        # Edge includes public banners & public ads bundle/active
        self.assertIsNotNone(resolve('/api/banners/home_vip_promo/', urlconf='server.urls_edge'))
        self.assertIsNotNone(resolve('/api/ads/bundle/', urlconf='server.urls_edge'))
        self.assertIsNotNone(resolve('/api/ads/active/', urlconf='server.urls_edge'))

        # Edge EXCLUDES admin ads manage & admin chat routes completely!
        for forbidden_edge_path in (
            '/api/ads/manage/',
            '/api/ads/manage/create/',
            '/api/chat/admin/threads/',
            '/api/chat/admin/purge-all/',
        ):
            with self.subTest(path=forbidden_edge_path):
                with self.assertRaises(Resolver404):
                    resolve(forbidden_edge_path, urlconf='server.urls_edge')

        # Core includes rebuild-video and api/admin/ parity
        self.assertIsNotNone(
            resolve(f'/api/admin/hero-banners/{uuid.uuid4()}/rebuild-video/', urlconf='server.urls_core')
        )
        self.assertIsNotNone(
            resolve('/api/admin/analytics/kpi/', urlconf='server.urls_core')
        )

    # ------------------------------------------------------------------
    # 7. Crypto Upgrades, SSRF IP-Pinning, Telemetry 16KB Cap & Upload 25MB Cap
    # ------------------------------------------------------------------
    def test_fernet_chat_encryption_and_legacy_encv1_compatibility(self):
        from core.services.security import (
            CHAT_ENC_PREFIX,
            _PUBLIC_DNS_CACHE_TTL,
            _chat_keystream,
            _derive_chat_keys,
            decrypt_chat_message,
            decrypt_stream_url,
            encrypt_chat_message,
            encrypt_stream_url,
        )

        self.assertEqual(_PUBLIC_DNS_CACHE_TTL, 60)

        # Fernet encrypt + decrypt
        ct = encrypt_chat_message('Mật mã tuyệt mật 2026', context_id='support:42')
        self.assertTrue(ct.startswith(CHAT_ENC_PREFIX))
        self.assertNotIn('2026', ct)
        self.assertEqual(decrypt_chat_message(ct, context_id='support:42'), 'Mật mã tuyệt mật 2026')
        # Wrong context must not silently decrypt
        self.assertNotEqual(decrypt_chat_message(ct, context_id='support:999'), 'Mật mã tuyệt mật 2026')

        # Legacy ENCv1$ ciphertext remains readable
        nonce = secrets.token_bytes(16)
        enc_key, mac_key = _derive_chat_keys(nonce, 'support:7')
        raw_bytes = 'Legacy secret chat'.encode('utf-8')
        stream = _chat_keystream(enc_key, nonce, len(raw_bytes))
        c_bytes = bytes(a ^ b for a, b in zip(raw_bytes, stream))
        tag = hmac.new(mac_key, b'ENCv1' + nonce + b'support:7' + c_bytes, hashlib.sha256).digest()[:16]
        legacy_ct = 'ENCv1$' + base64.urlsafe_b64encode(nonce + tag + c_bytes).decode('ascii').rstrip('=')
        self.assertEqual(decrypt_chat_message(legacy_ct, context_id='support:7'), 'Legacy secret chat')

        # Stream URL encryption uses random nonce (non-deterministic) + decrypts cleanly
        url = 'https://cdn.example.com/stream/master.m3u8'
        tok1 = encrypt_stream_url(url)
        tok2 = encrypt_stream_url(url)
        self.assertNotEqual(tok1, tok2)
        self.assertEqual(decrypt_stream_url(tok1), url)
        self.assertEqual(decrypt_stream_url(tok2), url)

    def test_ssrf_safe_fetch_blocks_private_and_unsafe_redirects(self):
        from core.services.security import ssrf_safe_fetch

        with self.assertRaises(ValueError):
            ssrf_safe_fetch('http://127.0.0.1/secret')

        with self.assertRaises(ValueError):
            ssrf_safe_fetch('http://169.254.169.254/latest/meta-data/')

        redirect_resp = MagicMock(status_code=302, headers={'Location': 'http://169.254.169.254/latest/meta-data/'})
        with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]), \
             patch('requests.get', return_value=redirect_resp):
            with self.assertRaises(ValueError):
                ssrf_safe_fetch('https://example.com/start')

    def test_telemetry_16kb_cap_csp_header_and_locmem_buffer_flush(self):
        # 1. Payload > 16KB rejected with 413
        oversized = json.dumps({'movie_id': str(self.movie._id), 'blob': 'A' * 20000})
        r_big = self.client.post(
            '/api/telemetry/heartbeat/',
            data=oversized,
            content_type='application/json',
        )
        self.assertEqual(r_big.status_code, status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
        csp = r_big.get('Content-Security-Policy', '')
        self.assertIn("object-src 'none'", csp)
        self.assertIn("base-uri 'self'", csp)

        # 2. Fake UUID is rejected (404) so it cannot pollute buffer
        r_fake = self.client.post(
            '/api/telemetry/heartbeat/',
            {'movie_id': str(uuid.uuid4()), 'playback_seconds': 35},
            format='json',
        )
        self.assertEqual(r_fake.status_code, status.HTTP_404_NOT_FOUND)

        # 3. Valid movie heartbeat buffers in LocMemCache fallback and flushes to DB!
        with patch.dict('sys.modules', {'django_redis': None}):
            r_hb = self.client.post(
                '/api/telemetry/heartbeat/',
                {'movie_id': str(self.movie._id), 'episode_number': 1, 'playback_seconds': 35},
                format='json',
            )
            self.assertEqual(r_hb.status_code, status.HTTP_200_OK)
            self.assertTrue(r_hb.json().get('recorded'))

            from core.views.telemetry_views import flush_views_buffer_to_db
            flush_res = flush_views_buffer_to_db()
            self.assertEqual(flush_res['flushed'], 1)
            self.movie.refresh_from_db()
            self.assertEqual(self.movie.views, 1)

    def test_local_upload_endpoint_25mb_cap(self):
        r_too_big = self.client.put(
            '/api/streams/local-upload/?key=big.mp4',
            data=b'0',
            content_type='application/octet-stream',
            CONTENT_LENGTH=str(26 * 1024 * 1024),
            **self.editor_headers,
        )
        self.assertEqual(r_too_big.status_code, status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)

    def test_ad_tracking_ip_dedup_and_promo_banner_write_serializer(self):
        from core.views.ad_views import flush_ad_metrics

        ad = Advertisement.objects.create(
            title='Dedup Banner',
            position='header_banner',
            media_type='image',
            media_url='https://cdn.example.com/dedup.jpg',
            target_url='https://example.com/offer',
            is_active=True,
        )
        # First impression increments counter; immediate repeat from same IP is deduplicated
        r_imp1 = self.client.post(f'/api/ads/{ad._id}/impression/')
        r_imp2 = self.client.post(f'/api/ads/{ad._id}/impression/')
        self.assertEqual(r_imp1.status_code, status.HTTP_200_OK)
        self.assertEqual(r_imp2.status_code, status.HTTP_200_OK)
        self.assertEqual(r_imp2.json().get('status'), 'deduplicated')
        flush_ad_metrics(pk=ad._id)
        ad.refresh_from_db()
        self.assertEqual(ad.impressions, 1)

        # First click increments counter; immediate repeat from same IP is deduplicated
        r_clk1 = self.client.post(f'/api/ads/{ad._id}/click/')
        r_clk2 = self.client.post(f'/api/ads/{ad._id}/click/')
        self.assertEqual(r_clk1.status_code, status.HTTP_200_OK)
        self.assertEqual(r_clk2.status_code, status.HTTP_200_OK)
        self.assertEqual(r_clk2.json().get('status'), 'deduplicated')
        flush_ad_metrics(pk=ad._id)
        ad.refresh_from_db()
        self.assertEqual(ad.clicks, 1)

        # PromoBanner admin write serializer: rejects javascript: primary_cta_url
        r_xss = self.client.put(
            '/api/admin/banners/home_vip_promo/',
            {'primary_cta_url': 'javascript:alert(1)'},
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(r_xss.status_code, status.HTTP_400_BAD_REQUEST)

        # PromoBanner admin write serializer: accepts UUID linked_movie_id & defaults CTA
        r_ok = self.client.put(
            '/api/admin/banners/home_vip_promo/',
            {
                'title': 'VIP 2026',
                'primary_cta_url': '',
                'linked_movie_id': str(self.movie._id),
            },
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(r_ok.status_code, status.HTTP_200_OK)
        body = r_ok.json()
        self.assertEqual(body.get('primary_cta_url'), '/profile?tab=vip')
        self.assertEqual(str(body.get('linked_movie_id')), str(self.movie._id))

    def test_chat_get_hides_expired_messages_without_db_writes_and_celery_shreds(self):
        from core.services.security import save_chat_security_config
        from core.tasks import shred_expired_chat_messages_task

        save_chat_security_config({'e2ee_enabled': True, 'ephemeral_ttl': 300, 'incognito_mode': True})
        msg = ChatMessage.objects.create(
            channel='support',
            sender=self.normal_user,
            thread_user=self.normal_user,
            content='Expired secret',
        )
        ChatMessage.objects.filter(_id=msg._id).update(createdAt=timezone.now() - timedelta(seconds=600))

        # GET /api/chat/support/ hides expired message via read-only cutoff (ZERO DB delete on GET!)
        r_get = self.client.get('/api/chat/support/', **self.user_headers)
        self.assertEqual(r_get.status_code, status.HTTP_200_OK)
        self.assertEqual(len(r_get.json().get('results', [])), 0)
        self.assertEqual(ChatMessage.objects.filter(_id=msg._id).count(), 1)

        # Background Celery task shreds expired message cleanly
        res = shred_expired_chat_messages_task()
        self.assertGreaterEqual(res.get('shredded', 0), 1)
        self.assertEqual(ChatMessage.objects.filter(_id=msg._id).count(), 0)

