import os
from unittest.mock import patch, MagicMock

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import Actor, Movie, SiteFooterConfig, SystemSetting, UserProfile
from core.services.actor_avatar_sync import (
    _is_placeholder_url,
    sync_actors_batch,
    validate_actor_avatar_url,
)


class MeoPhimUpgradeBackendTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.admin_user = User.objects.create_user(
            username='upgrade_admin',
            email='upgrade_admin@example.com',
            password='StrongPassword123!',
            is_staff=True,
            is_superuser=True,
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'tier': 'vip', 'is_vip': True},
        )
        self.normal_user = User.objects.create_user(
            username='upgrade_user',
            email='upgrade_user@example.com',
            password='StrongPassword123!',
            is_staff=False,
        )
        self.admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.user_token = str(RefreshToken.for_user(self.normal_user).access_token)

    def test_hang_muc_1_settings_and_sensitive_key_filtering(self):
        self.assertTrue(hasattr(settings, 'TMDB_API_KEY'))
        self.assertTrue(hasattr(settings, 'STREAM_TOKEN_SECRET'))
        self.assertTrue(hasattr(settings, 'EMAIL_HOST_USER'))
        self.assertTrue(hasattr(settings, 'EMAIL_HOST_PASSWORD'))

        SystemSetting.objects.create(key='site_name', value='MeoPhim')
        SystemSetting.objects.create(key='tmdb_api_key', value='secret_tmdb_123')
        SystemSetting.objects.create(key='stream_token_secret', value='secret_stream_123')
        SystemSetting.objects.create(key='smtp_password', value='secret_smtp_pass')
        SystemSetting.objects.create(key='smtp_user', value='secret_smtp_user')
        SystemSetting.objects.create(key='mailjet_api_key', value='secret_mj_key')
        SystemSetting.objects.create(key='mailjet_secret_key', value='secret_mj_sec')

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.admin_token}")
        resp = self.client.get('/api/admin-suite/settings/')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get('site_name'), 'MeoPhim')
        for secret_key in (
            'tmdb_api_key',
            'stream_token_secret',
            'smtp_password',
            'smtp_user',
            'mailjet_api_key',
            'mailjet_secret_key',
        ):
            self.assertNotIn(secret_key, data)

    def test_hang_muc_1_tmdb_and_smtp_env_priority(self):
        SystemSetting.objects.update_or_create(key='tmdb_api_key', defaults={'value': 'db_tmdb_key'})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.admin_token}")

        mock_resp = MagicMock()
        mock_resp.__enter__.return_value.read.return_value = b'{"results": []}'
        with patch.dict(os.environ, {'TMDB_API_KEY': 'env_tmdb_key'}):
            with patch('urllib.request.urlopen', return_value=mock_resp) as mock_urlopen:
                resp = self.client.get('/api/admin-suite/tmdb/search/?q=Matrix')
                self.assertEqual(resp.status_code, 200)
                called_req = mock_urlopen.call_args[0][0]
                self.assertIn('api_key=env_tmdb_key', called_req.full_url)

        SystemSetting.objects.update_or_create(key='smtp_user', defaults={'value': 'db_user'})
        SystemSetting.objects.update_or_create(key='smtp_password', defaults={'value': 'db_pass'})
        from core.views.user_views import send_otp_via_smtp

        with patch.dict(os.environ, {'EMAIL_HOST_USER': 'env_smtp_user', 'EMAIL_HOST_PASSWORD': 'env_smtp_password'}):
            with patch('core.views.user_views.get_connection') as mock_conn, patch('core.views.user_views.EmailMultiAlternatives') as mock_mail:
                mock_mail.return_value.send.return_value = 1
                ok, err = send_otp_via_smtp('to@example.com', 'Sub', 'Text', '<p>Html</p>', '123456')
                self.assertTrue(ok)
                self.assertIsNone(err)
                self.assertEqual(mock_conn.call_args.kwargs['username'], 'env_smtp_user')
                self.assertEqual(mock_conn.call_args.kwargs['password'], 'env_smtp_password')

    def test_hang_muc_2_footer_config_endpoints_and_cache_invalidation(self):
        # Public endpoint returns singleton defaults
        pub_resp = self.client.get('/api/site-config/footer/')
        self.assertEqual(pub_resp.status_code, 200)
        pub_data = pub_resp.json()
        self.assertEqual(pub_data['tagline'], 'Xem Phim HD Vietsub Miễn Phí Tốc Độ Cao')
        self.assertEqual(len(pub_data['columns']), 3)
        self.assertIn('facebook', pub_data['social_links'])

        # Non-admin denied by middleware (401) and DRF IsAdminUser (403)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.user_token}")
        denied = self.client.patch('/api/admin-suite/site-config/footer/', {'tagline': 'Hack'}, format='json')
        self.assertIn(denied.status_code, (401, 403))

        from core.views.site_config_views import admin_footer_config_view
        rf = APIRequestFactory()
        req = rf.patch('/api/admin-suite/site-config/footer/', {'tagline': 'Hack'}, format='json')
        force_authenticate(req, user=self.normal_user)
        direct_denied = admin_footer_config_view(req)
        self.assertEqual(direct_denied.status_code, 403)

        # Warm caches
        cache.set('public_site_config_v1', {'stale': True}, timeout=300)
        cache.set('site_appearance_full_config_v1', {'stale': True}, timeout=300)
        cache.set('site_footer_config', {'stale': True}, timeout=300)

        # Admin updates footer config
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.admin_token}")
        patch_resp = self.client.patch(
            '/api/admin-suite/site-config/footer/',
            {
                'tagline': 'MeoPhim 4K HDR',
                'contact_email': 'contact@meophim.test',
                'contact_hotline': '0901.234.567',
                'social_links': {'facebook': 'https://fb.com/meophim', 'telegram': 'https://t.me/meophim'},
            },
            format='json',
        )
        self.assertEqual(patch_resp.status_code, 200)
        self.assertEqual(patch_resp.json()['tagline'], 'MeoPhim 4K HDR')

        # Caches invalidated
        self.assertIsNone(cache.get('public_site_config_v1'))
        self.assertIsNone(cache.get('site_appearance_full_config_v1'))
        self.assertIsNone(cache.get('site_footer_config'))

        # Public site-config merges footer and has no hardcoded 0988.888.888 / support@meophim.vip
        self.client.credentials()
        site_cfg = self.client.get('/api/movies/site-config/')
        self.assertEqual(site_cfg.status_code, 200)
        site_json = site_cfg.json()
        self.assertEqual(site_json['footer']['tagline'], 'MeoPhim 4K HDR')
        self.assertEqual(site_json['footer_contact_email'], 'contact@meophim.test')
        self.assertEqual(site_json['footer_contact_hotline'], '0901.234.567')

        # Clear footer contact values -> must return '' instead of hardcoded 0988.888.888 or support@meophim.vip
        cfg = SiteFooterConfig.get_config()
        cfg.contact_email = ''
        cfg.contact_hotline = ''
        cfg.save()
        cache.delete('public_site_config_v1')
        site_cfg_empty = self.client.get('/api/movies/site-config/').json()
        self.assertEqual(site_cfg_empty['footer_contact_email'], '')
        self.assertEqual(site_cfg_empty['footer_contact_hotline'], '')

    def test_hang_muc_6_actor_avatar_validation_sync_and_ordering(self):
        self.assertTrue(_is_placeholder_url('https://cdn.example.com/no-avatar.png'))
        self.assertTrue(_is_placeholder_url('https://cdn.example.com/default.png'))
        self.assertIsNone(validate_actor_avatar_url('http://127.0.0.1/avatar.jpg'))

        m1 = Movie.objects.create(name='Movie 1', slug='movie-1')
        m2 = Movie.objects.create(name='Movie 2', slug='movie-2')

        a_no_img = Actor.objects.create(name='AAA No Avatar', has_real_avatar=False, movie_count=10)
        a_real_low = Actor.objects.create(
            name='ZZZ Real Low',
            avatar_url='https://image.tmdb.org/t/p/w185/real1.jpg',
            has_real_avatar=True,
            movie_count=1,
        )
        a_real_high = Actor.objects.create(
            name='BBB Real High',
            avatar_url='https://image.tmdb.org/t/p/w185/real2.jpg',
            has_real_avatar=True,
            movie_count=5,
        )
        m1.actors.add(a_real_high)
        m2.actors.add(a_real_high)

        resp = self.client.get('/api/actors/')
        self.assertEqual(resp.status_code, 200)
        names = [a['name'] for a in resp.json()['actors']]
        self.assertEqual(names, ['BBB Real High', 'ZZZ Real Low', 'AAA No Avatar'])

        # Test sync_actors_batch with mocked lookup & HTTP validation
        a_pending = Actor.objects.create(name='Mocked Star')
        m1.actors.add(a_pending)
        with patch('core.services.actor_avatar_sync.find_and_validate_actor_avatar', return_value='https://image.tmdb.org/t/p/w342/mock.jpg'):
            res = sync_actors_batch(batch_size=10, workers=1, force=False)
            self.assertEqual(res['processed'], 4)
        a_pending.refresh_from_db()
        self.assertTrue(a_pending.has_real_avatar)
        self.assertEqual(a_pending.movie_count, 1)
        self.assertIsNotNone(a_pending.avatar_checked_at)
