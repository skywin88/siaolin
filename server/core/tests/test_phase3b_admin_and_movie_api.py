import uuid
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from core.models import (
    AdminAuditLog,
    Advertisement,
    BrokenReport,
    Episode,
    EpisodeServer,
    HeroBannerItem,
    Movie,
    ServerNode,
    SystemSetting,
    TokenDepositOrder,
    UserProfile,
)
from core.serializers import (
    AdvertisementSerializer,
    HeroBannerItemSerializer,
    MovieDetailSerializer,
)


def _auth_headers(user: User) -> dict:
    tok = RefreshToken.for_user(user)
    access = tok.access_token
    return {'HTTP_AUTHORIZATION': f'Bearer {str(access)}'}


class Wave3BAdminAndMovieAPISecurityTests(TestCase):
    """
    TDD Security, RBAC, Multi-Server Audio Preservation, Telemetry Hardening,
    and Async Celery 202 Test Suite for Wave 3B.
    """

    def setUp(self):
        cache.clear()
        self.client = APIClient()

        # Users across all 5 RBAC tiers
        self.superadmin = User.objects.create_superuser(
            username='w3b_super',
            email='w3b_super@meophim.vip',
            password='SuperPassword123!',
        )
        UserProfile.objects.update_or_create(
            user=self.superadmin,
            defaults={'role': 'superadmin', 'tier': 'vip'},
        )

        self.admin_user = User.objects.create_user(
            username='w3b_admin',
            email='w3b_admin@meophim.vip',
            password='AdminPassword123!',
            is_staff=True,
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'admin', 'tier': 'free'},
        )

        self.editor_user = User.objects.create_user(
            username='w3b_editor',
            email='w3b_editor@meophim.vip',
            password='EditorPassword123!',
            is_staff=False,
        )
        UserProfile.objects.update_or_create(
            user=self.editor_user,
            defaults={'role': 'editor', 'tier': 'free'},
        )

        self.moderator_user = User.objects.create_user(
            username='w3b_mod',
            email='w3b_mod@meophim.vip',
            password='ModPassword123!',
            is_staff=False,
        )
        UserProfile.objects.update_or_create(
            user=self.moderator_user,
            defaults={'role': 'moderator', 'tier': 'free'},
        )

        self.viewer_user = User.objects.create_user(
            username='w3b_viewer',
            email='w3b_viewer@meophim.vip',
            password='ViewerPassword123!',
            is_staff=False,
        )
        UserProfile.objects.update_or_create(
            user=self.viewer_user,
            defaults={'role': 'user', 'tier': 'free'},
        )

        self.super_headers = _auth_headers(self.superadmin)
        self.admin_headers = _auth_headers(self.admin_user)
        self.editor_headers = _auth_headers(self.editor_user)
        self.mod_headers = _auth_headers(self.moderator_user)
        self.viewer_headers = _auth_headers(self.viewer_user)

        # Sample movies
        self.movie = Movie.objects.create(
            name='Multi Audio Anime',
            origin_name='Multi Audio Anime',
            slug='multi-audio-anime',
            type='hoathinh',
            isMovie=False,
            year=2025,
            release_year=2025,
            genres='Hoạt Hình, Hành Động',
            poster_url='https://phimimg.com/poster-anime.jpg',
            backdrop_url='https://phimimg.com/backdrop-anime.jpg',
            hero_video_source_url='https://cdn.meophim.vip/teasers/anime.mp4',
            hero_video_desktop_url='https://r2.meophim.vip/desktop/anime.mp4',
            hero_video_mobile_url='https://r2.meophim.vip/mobile/anime.mp4',
            hero_video_status='READY',
            is_published=True,
            is_hero_eligible=True,
        )

        self.tvshow_movie = Movie.objects.create(
            name='Running Man VN',
            origin_name='Running Man VN',
            slug='running-man-vn',
            type='tvshows',
            isMovie=False,
            year=2025,
            release_year=2025,
            genres='Giải Trí',
            poster_url='https://phimimg.com/poster-tvshow.jpg',
            is_published=True,
        )

    def tearDown(self):
        cache.clear()

    # =========================================================================
    # 1. saveSystemSettings Allowlist & Privilege Escalation Defense
    # =========================================================================

    def test_save_system_settings_blocks_admin_from_superadmin_keys_and_unknown_keys(self):
        # Admin blocked from ads_master_enabled
        r_ads = self.client.post(
            '/api/admin-suite/settings/save/',
            {'ads_master_enabled': 'false'},
            format='json',
            **self.admin_headers,
        )
        self.assertIn(r_ads.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_403_FORBIDDEN))
        self.assertFalse(SystemSetting.objects.filter(key='ads_master_enabled').exists())

        # Admin blocked from stream_hotlink_protection
        r_hotlink = self.client.post(
            '/api/admin-suite/settings/save/',
            {'stream_hotlink_protection': 'false'},
            format='json',
            **self.admin_headers,
        )
        self.assertIn(r_hotlink.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_403_FORBIDDEN))
        self.assertFalse(SystemSetting.objects.filter(key='stream_hotlink_protection').exists())

        # Admin allowed site_name
        r_ok = self.client.post(
            '/api/admin-suite/settings/save/',
            {'site_name': 'MeoPhim Hardened'},
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(r_ok.status_code, status.HTTP_200_OK)
        self.assertEqual(SystemSetting.objects.get(key='site_name').value, 'MeoPhim Hardened')

        # Superadmin allowed ads_master_enabled
        r_super = self.client.post(
            '/api/admin-suite/settings/save/',
            {'ads_master_enabled': 'false'},
            format='json',
            **self.super_headers,
        )
        self.assertEqual(r_super.status_code, status.HTTP_200_OK)
        self.assertEqual(SystemSetting.objects.get(key='ads_master_enabled').value, 'false')

        # Unknown key blocked even for superadmin
        r_unknown = self.client.post(
            '/api/admin-suite/settings/save/',
            {'arbitrary_injected_key': 'pwned'},
            format='json',
            **self.super_headers,
        )
        self.assertEqual(r_unknown.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(SystemSetting.objects.filter(key='arbitrary_injected_key').exists())

    def test_get_system_settings_masks_new_sensitive_keys(self):
        secret_keys = [
            'stream_signing_secret',
            'internal_sync_secret',
            'r2_secret_access_key',
            'turnstile_secret_key',
            'chat_encryption_key',
        ]
        for k in secret_keys:
            SystemSetting.objects.update_or_create(key=k, defaults={'value': f'secret_{k}'})
        SystemSetting.objects.update_or_create(key='site_name', defaults={'value': 'MeoPhim'})

        resp = self.client.get('/api/admin-suite/settings/', **self.admin_headers)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data.get('site_name'), 'MeoPhim')
        for k in secret_keys:
            self.assertNotIn(k, resp.data)

        # Moderator cannot read system settings
        r_mod = self.client.get('/api/admin-suite/settings/', **self.mod_headers)
        self.assertEqual(r_mod.status_code, status.HTTP_403_FORBIDDEN)

    # =========================================================================
    # 2. RBAC Matrix, Role Parity, Unban JWT Clearing & Moderator is_staff Fix
    # =========================================================================

    def test_rbac_matrix_financial_content_sync_and_image_proxy(self):
        order = TokenDepositOrder.objects.create(
            user=self.viewer_user,
            code='W3B-ORD-001',
            amount_vnd=100000,
            tokens=100,
            status='pending',
        )

        # Editor MUST be blocked (403) on approveTokenOrder and rejectTokenOrder
        r_ed_app = self.client.post(
            f'/api/admin-suite/tokens/orders/{order._id}/approve/',
            {},
            format='json',
            **self.editor_headers,
        )
        self.assertEqual(r_ed_app.status_code, status.HTTP_403_FORBIDDEN)

        r_ed_rej = self.client.post(
            f'/api/admin-suite/tokens/orders/{order._id}/reject/',
            {},
            format='json',
            **self.editor_headers,
        )
        self.assertEqual(r_ed_rej.status_code, status.HTTP_403_FORBIDDEN)

        # Admin MUST be allowed (201) on createMovieAdmin (fixes role 'admin' lockout bug)
        r_adm_create = self.client.post(
            '/api/admin-suite/movies/create/',
            {
                'name': 'Admin Created Movie',
                'slug': 'admin-created-movie',
                'type': 'single',
                'poster_url': 'https://phimimg.com/admin-movie.jpg',
            },
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(r_adm_create.status_code, status.HTTP_201_CREATED)

        # Moderator MUST be blocked (403) on triggerSyncRepair & adminImageProxy
        r_mod_sync = self.client.post(
            '/api/admin-suite/sync/repair/',
            {'slug': 'multi-audio-anime'},
            format='json',
            **self.mod_headers,
        )
        self.assertEqual(r_mod_sync.status_code, status.HTTP_403_FORBIDDEN)

        r_mod_proxy = self.client.get(
            '/api/admin-suite/media/image-proxy/?url=https://image.tmdb.org/t/p/w500/test.jpg',
            **self.mod_headers,
        )
        self.assertEqual(r_mod_proxy.status_code, status.HTTP_403_FORBIDDEN)

        # Admin allowed to approveTokenOrder, blocked from adjustUserTokens (SuperAdmin only)
        r_adm_app = self.client.post(
            f'/api/admin-suite/tokens/orders/{order._id}/approve/',
            {},
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(r_adm_app.status_code, status.HTTP_200_OK)

        r_adm_adj = self.client.post(
            f'/api/admin-suite/tokens/users/{self.viewer_user.id}/adjust/',
            {'amount': 50, 'action': 'add'},
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(r_adm_adj.status_code, status.HTTP_403_FORBIDDEN)

    def test_update_user_role_tier_moderator_no_is_staff_and_unban_clears_revocation_keys(self):
        # 1. Promoting viewer to moderator MUST NOT set is_staff=True
        r_mod = self.client.put(
            f'/api/admin-suite/users/{self.viewer_user.id}/update/',
            {'role': 'moderator'},
            format='json',
            **self.super_headers,
        )
        self.assertEqual(r_mod.status_code, status.HTTP_200_OK)
        self.viewer_user.refresh_from_db()
        self.viewer_user.profile.refresh_from_db()
        self.assertEqual(self.viewer_user.profile.role, 'moderator')
        self.assertFalse(self.viewer_user.is_staff, 'Moderator must NOT receive Django is_staff=True!')

        # 2. Banning & then unbanning MUST clear BOTH revoked_user_{id} and revoked_users:{id}
        cache.set(f'revoked_user_{self.viewer_user.id}', True, timeout=3600)
        cache.set(f'revoked_users:{self.viewer_user.id}', True, timeout=3600)

        r_unban = self.client.put(
            f'/api/admin-suite/users/{self.viewer_user.id}/update/',
            {'is_banned': False, 'is_active': True},
            format='json',
            **self.super_headers,
        )
        self.assertEqual(r_unban.status_code, status.HTTP_200_OK)
        self.assertIsNone(cache.get(f'revoked_user_{self.viewer_user.id}'))
        self.assertIsNone(cache.get(f'revoked_users:{self.viewer_user.id}'))

    def test_ads_crud_blocks_xss_preserves_skip_delay_zero_and_hides_raw_html(self):
        # XSS html_content / script_url rejected
        r_xss = self.client.post(
            '/api/admin-suite/ads/manage/create/',
            {
                'title': 'Bad Ad',
                'position': 'header_banner',
                'media_type': 'image',
                'html_content': '<script>alert(1)</script>',
            },
            format='json',
            **self.super_headers,
        )
        self.assertEqual(r_xss.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid ad with skip_delay_seconds=0 preserved (not overwritten to 5!)
        r_ok = self.client.post(
            '/api/admin-suite/ads/manage/create/',
            {
                'title': 'Clean Banner',
                'position': 'header_banner',
                'media_type': 'image',
                'media_url': 'https://cdn.meophim.vip/ad.webp',
                'target_url': 'https://meophim.vip/vip',
                'skip_delay_seconds': 0,
                'device_target': 'desktop',
                'size_preset': 'leaderboard_728x90',
                'cta_text': 'Xem ngay',
                'priority': 90,
            },
            format='json',
            **self.super_headers,
        )
        self.assertEqual(r_ok.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r_ok.data['skip_delay_seconds'], 0)
        self.assertEqual(r_ok.data['device_target'], 'desktop')
        self.assertEqual(r_ok.data['size_preset'], 'leaderboard_728x90')
        self.assertIn('ctr', r_ok.data)
        self.assertNotIn('html_content', r_ok.data)
        self.assertNotIn('script_url', r_ok.data)
        self.assertTrue(AdminAuditLog.objects.filter(action='create_ad').exists())

        # AdvertisementSerializer does not leak html_content/script_url
        ad_obj = Advertisement.objects.get(_id=r_ok.data['_id'])
        ad_obj.html_content = '<script>secret()</script>'
        ad_obj.script_url = 'https://evil.example/a.js'
        ad_obj.save()
        ser_data = AdvertisementSerializer(ad_obj).data
        self.assertNotIn('html_content', ser_data)
        self.assertNotIn('script_url', ser_data)
        self.assertIn('exclude_paths', ser_data)
        self.assertIn('ctr', ser_data)

        # Malformed UUID returns 400/404 instead of 500
        r_bad_uuid = self.client.put(
            '/api/admin-suite/ads/manage/not-a-valid-uuid/update/',
            {'title': 'Updated'},
            format='json',
            **self.super_headers,
        )
        self.assertIn(r_bad_uuid.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND))

    # =========================================================================
    # 3. TMDB Path Traversal, Image Proxy SSRF, Subtitle Validation & Async 202
    # =========================================================================

    def test_tmdb_rejects_invalid_media_type_traversal(self):
        r_search = self.client.get(
            '/api/admin-suite/tmdb/search/?q=dune&type=../../secret',
            **self.editor_headers,
        )
        self.assertEqual(r_search.status_code, status.HTTP_400_BAD_REQUEST)

        r_fetch = self.client.post(
            '/api/admin-suite/tmdb/fetch/',
            {'tmdb_id': '12345', 'type': '../../secret'},
            format='json',
            **self.editor_headers,
        )
        self.assertEqual(r_fetch.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_image_proxy_enforces_hostname_allowlist_and_no_redirects(self):
        # Non-allowlisted host blocked
        r_evil = self.client.get(
            '/api/admin-suite/media/image-proxy/?url=https://evil-attacker.example.com/p.png',
            **self.editor_headers,
        )
        self.assertEqual(r_evil.status_code, status.HTTP_400_BAD_REQUEST)

        # Redirect from allowed host to evil host blocked
        redir_resp = MagicMock()
        redir_resp.status_code = 302
        redir_resp.headers = {'Location': 'http://169.254.169.254/latest/meta-data/'}
        with patch('core.views.admin_suite_views.is_safe_public_url', return_value=True), \
             patch('core.views.admin_suite_views.requests.get', return_value=redir_resp) as mock_get:
            r_redir = self.client.get(
                '/api/admin-suite/media/image-proxy/?url=https://image.tmdb.org/t/p/w500/test.jpg',
                **self.editor_headers,
            )
            self.assertEqual(r_redir.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertFalse(mock_get.call_args.kwargs.get('allow_redirects', True))

    def test_manage_source_subtitles_validates_extension_size_and_utf8(self):
        ep = Episode.objects.create(
            movie=self.movie,
            season=1,
            number=1,
            name='Tập 1',
            server_name='Vietsub #1',
            raw_m3u8_url='https://cdn.example.com/ep1.m3u8',
            hls_url='https://cdn.example.com/ep1.m3u8',
        )

        # Bad extension rejected
        bad_ext = SimpleUploadedFile('shell.php', b'<?php echo 1; ?>', content_type='text/plain')
        r_ext = self.client.post(
            f'/api/admin-suite/sources/{ep._id}/subtitles/',
            {'file': bad_ext, 'lang': 'vi'},
            format='multipart',
            **self.editor_headers,
        )
        self.assertEqual(r_ext.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid UTF-8 rejected
        bad_utf8 = SimpleUploadedFile('sub.srt', b'\xff\xfe\x80\x81invalid', content_type='text/plain')
        r_utf8 = self.client.post(
            f'/api/admin-suite/sources/{ep._id}/subtitles/',
            {'file': bad_utf8, 'lang': 'vi'},
            format='multipart',
            **self.editor_headers,
        )
        self.assertEqual(r_utf8.status_code, status.HTTP_400_BAD_REQUEST)

        # Oversized (> 2MB) rejected
        too_big = SimpleUploadedFile('big.vtt', b'WEBVTT\n\n' + (b'A' * (2 * 1024 * 1024 + 10)), content_type='text/vtt')
        r_big = self.client.post(
            f'/api/admin-suite/sources/{ep._id}/subtitles/',
            {'file': too_big, 'lang': 'vi'},
            format='multipart',
            **self.editor_headers,
        )
        self.assertEqual(r_big.status_code, status.HTTP_400_BAD_REQUEST)

    def test_async_celery_202_for_auto_heal_sync_repair_crawler_and_server_health(self):
        report = BrokenReport.objects.create(
            movie=self.movie,
            issue_type='broken_link',
            description='Link lỗi',
            status='pending',
        )

        with patch('core.views.admin_suite_views.auto_heal_report_task.delay') as mock_heal:
            mock_heal.return_value = MagicMock(id='task-heal-1')
            r_heal = self.client.post(
                f'/api/admin-suite/reports/{report._id}/auto-heal/',
                {},
                format='json',
                **self.mod_headers,
            )
            self.assertEqual(r_heal.status_code, status.HTTP_202_ACCEPTED)
            mock_heal.assert_called_once_with(str(report._id), self.movie.slug)

        with patch('core.views.admin_suite_views.jit_sync_movie_task.delay') as mock_jit:
            mock_jit.return_value = MagicMock(id='task-jit-1')
            r_slug = self.client.post(
                '/api/admin-suite/sync/repair/',
                {'slug': self.movie.slug},
                format='json',
                **self.admin_headers,
            )
            self.assertEqual(r_slug.status_code, status.HTTP_202_ACCEPTED)
            mock_jit.assert_called_once_with(self.movie.slug)

        with patch('core.views.admin_suite_views.repair_incomplete_movies_task.delay') as mock_rep:
            mock_rep.return_value = MagicMock(id='task-rep-1')
            r_batch = self.client.post(
                '/api/admin-suite/sync/repair/',
                {'mode': 'incomplete', 'limit': 25},
                format='json',
                **self.admin_headers,
            )
            self.assertEqual(r_batch.status_code, status.HTTP_202_ACCEPTED)
            mock_rep.assert_called_once_with(25)

        with patch('core.views.admin_suite_views.run_crawler_celery_task.delay') as mock_crawl:
            mock_crawl.return_value = MagicMock(id='task-crawl-1')
            r_crawl = self.client.post(
                '/api/admin-suite/crawler/run/',
                {'pages': 2, 'sources': ['kkphim']},
                format='json',
                **self.admin_headers,
            )
            self.assertEqual(r_crawl.status_code, status.HTTP_202_ACCEPTED)
            mock_crawl.assert_called_once()

        with patch('core.views.admin_suite_views.check_servers_health_task.delay') as mock_health:
            mock_health.return_value = MagicMock(id='task-health-1')
            r_health = self.client.post(
                '/api/admin-suite/servers/check/',
                {},
                format='json',
                **self.editor_headers,
            )
            self.assertEqual(r_health.status_code, status.HTTP_202_ACCEPTED)
            mock_health.assert_called_once()

    def test_admin_login_sets_iat_ts_claim(self):
        resp = self.client.post(
            '/api/admin-suite/auth/login/',
            {'username': 'w3b_admin', 'password': 'AdminPassword123!'},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        tok = AccessToken(resp.data['access'])
        self.assertIn('iat_ts', tok)
        self.assertIsInstance(tok['iat_ts'], float)

    # =========================================================================
    # 4. MovieDetailSerializer Multi-Server Audio Groups, Caching & Hero Video
    # =========================================================================

    def test_movie_detail_serializer_server_groups_ordering_audio_labels_and_single_cache(self):
        # Insert in reverse alphabetical order so naive sorting puts Lồng Tiếng before Vietsub!
        srv_lt = EpisodeServer.objects.create(
            movie=self.movie, server_name='#Hà Nội (Lồng Tiếng)', source_provider='kkphim', priority=1
        )
        srv_tm = EpisodeServer.objects.create(
            movie=self.movie, server_name='#Hà Nội (Thuyết Minh)', source_provider='kkphim', priority=1
        )
        srv_vs = EpisodeServer.objects.create(
            movie=self.movie, server_name='#Hà Nội (Vietsub)', source_provider='kkphim', priority=1
        )

        Episode.objects.create(
            movie=self.movie, server=srv_lt, season=1, number=1, name='Tập 1', slug='tap-1',
            server_name='#Hà Nội (Lồng Tiếng)', priority=1,
            raw_m3u8_url='https://cdn.example.com/lt/ep1.m3u8', hls_url='https://cdn.example.com/lt/ep1.m3u8',
        )
        Episode.objects.create(
            movie=self.movie, server=srv_tm, season=1, number=1, name='Tập 1', slug='tap-1',
            server_name='#Hà Nội (Thuyết Minh)', priority=1,
            raw_m3u8_url='https://cdn.example.com/tm/ep1.m3u8', hls_url='https://cdn.example.com/tm/ep1.m3u8',
        )
        Episode.objects.create(
            movie=self.movie, server=srv_vs, season=1, number=1, name='Tập 1', slug='tap-1',
            server_name='#Hà Nội (Vietsub)', priority=1,
            raw_m3u8_url='https://cdn.example.com/vs/ep1.m3u8', hls_url='https://cdn.example.com/vs/ep1.m3u8',
        )
        Episode.objects.create(
            movie=self.movie, server=srv_vs, season=1, number=2, name='Tập 2', slug='tap-2',
            server_name='#Hà Nội (Vietsub)', priority=1,
            raw_m3u8_url='https://cdn.example.com/vs/ep2.m3u8', hls_url='https://cdn.example.com/vs/ep2.m3u8',
        )

        serializer = MovieDetailSerializer(self.movie)
        with patch.object(
            MovieDetailSerializer,
            '_build_episodes_and_groups',
            wraps=serializer._build_episodes_and_groups,
        ) as spy_build:
            data = serializer.data
            # Must compute episodes + server_groups ONLY ONCE across episodes, servers, server_groups, stream_status
            self.assertEqual(spy_build.call_count, 1)

        # Verify self._episodes_cache populated
        self.assertIn(str(self.movie._id), getattr(serializer, '_episodes_cache', {}))

        # Verify server_groups ordering: Vietsub (#1), Thuyết Minh (#2), Lồng Tiếng (#3)
        groups = data.get('server_groups')
        self.assertIsInstance(groups, list)
        self.assertEqual(len(groups), 3)
        self.assertEqual([g['label'] for g in groups], ['Vietsub', 'Thuyết Minh', 'Lồng Tiếng'])
        self.assertEqual([g['priority'] for g in groups], [1, 2, 3])
        self.assertEqual(groups[0]['episode_count'], 2)
        self.assertEqual(groups[1]['episode_count'], 1)
        self.assertEqual(groups[2]['episode_count'], 1)

        # Verify backward-compatible episodes has Vietsub FIRST and preserves audio labels
        eps = data.get('episodes')
        self.assertEqual(len(eps), 2)
        ep1_servers = eps[0]['servers']
        self.assertGreaterEqual(len(ep1_servers), 3)
        self.assertIn('Vietsub', ep1_servers[0]['label'])
        self.assertIn('Thuyết Minh', ep1_servers[1]['label'])
        self.assertIn('Lồng Tiếng', ep1_servers[2]['label'])
        self.assertEqual(eps[0]['server_name'], ep1_servers[0]['label'])

        # Verify public GET /api/movies/<slug>/ preserves server_groups & audio labels
        resp = self.client.get(f'/api/movies/{self.movie.slug}/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual([g['label'] for g in resp.data['server_groups']], ['Vietsub', 'Thuyết Minh', 'Lồng Tiếng'])
        self.assertIn('Vietsub', resp.data['episodes'][0]['servers'][0]['label'])
        self.assertIn('Thuyết Minh', resp.data['episodes'][0]['servers'][1]['label'])
        self.assertIn('Lồng Tiếng', resp.data['episodes'][0]['servers'][2]['label'])

    def test_get_movie_dispatches_async_jit_sync_on_missing_or_poison_episodes(self):
        # Movie with ONLY poison streamc.xyz episode (0 valid KKPhim episodes!)
        poison_movie = Movie.objects.create(
            name='Poison Movie',
            slug='poison-movie-test',
            type='series',
            isMovie=False,
            total_episodes=12,
            episode_total_num=12,
            is_published=True,
        )
        Episode.objects.create(
            movie=poison_movie,
            season=1,
            number=1,
            name='Tập 1',
            server_name='OPhim #1',
            raw_m3u8_url='https://cdn.streamc.xyz/bad/index.m3u8',
            hls_url='https://cdn.streamc.xyz/bad/index.m3u8',
        )

        with patch('core.views.movie_views.jit_sync_movie_task.delay') as mock_jit:
            resp = self.client.get(f'/api/movies/{poison_movie.slug}/')
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            self.assertTrue(resp.data.get('episodes_syncing'))
            mock_jit.assert_called_once_with(poison_movie.slug)
            self.assertIsNotNone(cache.get(f'jit_crawl_lock:{poison_movie.slug}'))

            # Second request within 30s single-flight lock does NOT re-dispatch
            resp2 = self.client.get(f'/api/movies/{poison_movie.slug}/')
            self.assertEqual(resp2.status_code, status.HTTP_200_OK)
            self.assertEqual(mock_jit.call_count, 1)

    def test_hero_banner_serializer_accepts_non_youtube_mp4_hls_and_exposes_video_fields(self):
        banner = HeroBannerItem.objects.create(
            movie=self.movie,
            title='Hero MP4 Test',
            is_active=True,
            order=1,
        )
        ser = HeroBannerItemSerializer(
            banner,
            data={
                'video_url': 'https://cdn.meophim.vip/teasers/hero.mp4',
                'hero_video_source_url': 'https://cdn.meophim.vip/teasers/hero.m3u8',
                'hero_video_clip_start': 5,
                'hero_video_clip_length': 20,
            },
            partial=True,
        )
        self.assertTrue(ser.is_valid(), f'Unexpected serializer errors: {ser.errors}')
        saved = ser.save()
        out = HeroBannerItemSerializer(saved).data
        for f in (
            'hero_video_source_url',
            'hero_video_desktop_url',
            'hero_video_mobile_url',
            'hero_video_status',
            'hero_video_clip_start',
            'hero_video_clip_length',
        ):
            self.assertIn(f, out)

        # Also check getTopMovies & getCuratedDashboard preserve hero video fields for anonymous users
        r_top = self.client.get('/api/movies/top/')
        self.assertEqual(r_top.status_code, status.HTTP_200_OK)
        top_by_slug = {m['slug']: m for m in r_top.data}
        self.assertIn(self.movie.slug, top_by_slug)
        self.assertEqual(top_by_slug[self.movie.slug]['hero_video_desktop_url'], 'https://r2.meophim.vip/desktop/anime.mp4')
        self.assertEqual(top_by_slug[self.movie.slug]['hero_video_status'], 'READY')

        r_curated = self.client.get('/api/movies/dashboard-curated/')
        self.assertEqual(r_curated.status_code, status.HTTP_200_OK)
        hero_cards = r_curated.data.get('hero') or []
        self.assertGreaterEqual(len(hero_cards), 1)
        self.assertIn('hero_video_desktop_url', hero_cards[0])
        self.assertIn('hero_video_mobile_url', hero_cards[0])
        self.assertIn('hero_video_source_url', hero_cards[0])
        self.assertIn('hero_video_status', hero_cards[0])

    # =========================================================================
    # 5. Telemetry Hardening, IP Spoofing Defense & getFilteredMovies Types
    # =========================================================================

    def test_track_movie_view_telemetry_rejects_fake_movie_and_ignores_spoofed_cf_ip(self):
        fake_uuid = str(uuid.uuid4())
        with patch('core.views.movie_views.TelemetryEngine.record_view_with_buffer') as mock_rec:
            r_fake = self.client.post(
                '/api/movies/telemetry/view/',
                {'movie_id': fake_uuid, 'episode_number': 1},
                format='json',
            )
            self.assertEqual(r_fake.status_code, status.HTTP_404_NOT_FOUND)
            mock_rec.assert_not_called()

        # Untrusted public REMOTE_ADDR spoofing CF-Connecting-IP MUST be ignored!
        with patch(
            'core.views.movie_views.TelemetryEngine.record_view_with_buffer',
            return_value={'counted': True},
        ) as mock_rec:
            r_spoof = self.client.post(
                '/api/movies/telemetry/view/',
                {'movie_id': str(self.movie._id), 'episode_number': 1, 'device_type': 'desktop'},
                format='json',
                REMOTE_ADDR='198.51.100.77',
                HTTP_CF_CONNECTING_IP='1.2.3.4',
            )
            self.assertEqual(r_spoof.status_code, status.HTTP_200_OK)
            mock_rec.assert_called_once()
            self.assertEqual(mock_rec.call_args.kwargs['client_ip'], '198.51.100.77')

    def test_filtered_movies_supports_hoathinh_and_tvshows_and_public_allowany(self):
        # Anonymous user can access public filtered movies with type=hoathinh and type=tvshows
        r_hh = self.client.get('/api/movies/filter/?type=hoathinh')
        self.assertEqual(r_hh.status_code, status.HTTP_200_OK)
        hh_slugs = [m['slug'] for m in r_hh.data['movies']]
        self.assertIn(self.movie.slug, hh_slugs)
        self.assertNotIn(self.tvshow_movie.slug, hh_slugs)

        r_tv = self.client.get('/api/movies/filter/?type=tvshows')
        self.assertEqual(r_tv.status_code, status.HTTP_200_OK)
        tv_slugs = [m['slug'] for m in r_tv.data['movies']]
        self.assertIn(self.tvshow_movie.slug, tv_slugs)
        self.assertNotIn(self.movie.slug, tv_slugs)

        # Other public endpoints work anonymously under global IsAuthenticated
        for pub_url in (
            '/api/movies/',
            '/api/movies/taxonomy/',
            '/api/movies/search-suggest/?q=Multi',
            '/api/movies/random/',
        ):
            r_pub = self.client.get(pub_url)
            self.assertEqual(r_pub.status_code, status.HTTP_200_OK, f'{pub_url} failed for anonymous user')

        # Authenticated viewer endpoint reportBrokenEpisode blocks anonymous
        r_rep_anon = self.client.post(
            f'/api/movies/{self.movie.slug}/report/',
            {'issue_type': 'broken_link', 'description': 'test'},
            format='json',
        )
        self.assertEqual(r_rep_anon.status_code, status.HTTP_401_UNAUTHORIZED)
