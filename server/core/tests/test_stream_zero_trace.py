import json
import time
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import Episode, EpisodeServer, Movie, UserProfile
from core.serializers import EpisodeSerializer, MovieDetailSerializer
from core.services.security import (
    decrypt_stream_token,
    encrypt_stream_token,
    is_safe_public_url,
)


def _mock_stream_response(
    status_code=200,
    body=b'',
    headers=None,
):
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = dict(headers or {})

    def _iter_content(chunk_size=65536):
        if not body:
            return
        for i in range(0, len(body), chunk_size):
            yield body[i : i + chunk_size]

    resp.iter_content.side_effect = _iter_content
    return resp


class StreamZeroTraceAndSanitizationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

        # Admin user
        self.admin_user = User.objects.create_user(
            username='zero_admin',
            email='zero_admin@meophim.test',
            password='Password123!',
            is_staff=True,
            is_superuser=True,
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'tier': 'vip', 'is_vip': True},
        )
        self.admin_token = str(RefreshToken.for_user(self.admin_user).access_token)

        # Normal public user
        self.normal_user = User.objects.create_user(
            username='zero_user',
            email='zero_user@meophim.test',
            password='Password123!',
            is_staff=False,
        )
        UserProfile.objects.update_or_create(
            user=self.normal_user,
            defaults={'role': 'user', 'tier': 'free'},
        )
        self.user_token = str(RefreshToken.for_user(self.normal_user).access_token)

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_public_movie_detail_by_slug_zero_trace_and_server_standardization(self):
        """
        Test public GET /api/movies/<slug>/ in opt-in proxy mode (ENABLE_BACKEND_STREAM_PROXY=True):
        - Response contains NO external domain (ophim, kkphim, http://).
        - Returns servers array with playback_url starting with /api/v1/stream/m/.
        - Iframe-only sources are filtered out.
        - Episodes have clean server_name, playback_url, episode_number, name.
        """
        movie = Movie.objects.create(
            name='Cuộc Chiến Sinh Tồn',
            slug='cuoc-chien-sinh-ton',
            isMovie=False,
            hls_url='https://vip.kkphimplayer.com/movie/master.m3u8',
            url='https://player.phimapi.com/player/?url=master',
        )

        sv1 = EpisodeServer.objects.create(
            movie=movie,
            server_name='VIP #1 (KKPhim)',
            source_provider='kkphim',
            priority=1,
        )
        sv2 = EpisodeServer.objects.create(
            movie=movie,
            server_name='Dự phòng #2 (OPhim)',
            source_provider='ophim',
            priority=2,
        )
        sv3_iframe = EpisodeServer.objects.create(
            movie=movie,
            server_name='Server Backup Iframe Only',
            source_provider='embed_backup',
            priority=3,
        )

        # Episode 1 on KKPhim HLS
        Episode.objects.create(
            movie=movie,
            server=sv1,
            season=1,
            number=1,
            name='Tập 1',
            server_name='VIP #1 (KKPhim)',
            server_kind='kkphim',
            stream_type='hls',
            raw_m3u8_url='https://vip.kkphimplayer.com/movie/ep1.m3u8',
            hls_url='https://vip.kkphimplayer.com/movie/ep1.m3u8',
            embed_url='https://player.phimapi.com/player/?url=ep1',
            url='https://player.phimapi.com/player/?url=ep1',
            priority=1,
            is_active=True,
        )
        # Episode 1 on OPhim HLS
        Episode.objects.create(
            movie=movie,
            server=sv2,
            season=1,
            number=1,
            name='Tập 1',
            server_name='Dự phòng #2 (OPhim)',
            server_kind='ophim',
            stream_type='hls',
            raw_m3u8_url='https://ophim1.cc/movie/ep1.m3u8',
            hls_url='https://ophim1.cc/movie/ep1.m3u8',
            priority=2,
            is_active=True,
        )
        # Episode 1 on Backup Iframe only (no m3u8)
        Episode.objects.create(
            movie=movie,
            server=sv3_iframe,
            season=1,
            number=1,
            name='Tập 1',
            server_name='Server Backup Iframe Only',
            server_kind='embed_backup',
            stream_type='embed',
            raw_m3u8_url='',
            hls_url='',
            embed_url='https://embed.example-cdn.com/player/ep1',
            url='https://embed.example-cdn.com/player/ep1',
            priority=3,
            is_active=True,
        )

        resp = self.client.get(f'/api/movies/{movie.slug}/')
        self.assertEqual(resp.status_code, 200)

        raw_json = resp.content.decode('utf-8')
        lower_json = raw_json.lower()

        # 1. Zero raw m3u8 disclosure (excluding 'meophim')
        self.assertNotRegex(lower_json, r'(?<!me)ophim')
        for forbidden in ('kkphim', 'ophim1'):
            self.assertNotIn(forbidden, lower_json)

        data = json.loads(raw_json)

        # 2. Standardized dynamic ServerNode servers array
        self.assertGreaterEqual(len(data['servers']), 2)
        self.assertEqual(data['servers'][0]['id'], 'sv_1')
        self.assertEqual(data['servers'][0]['label'], 'MeoPhim VIP #1')
        self.assertTrue(data['servers'][0]['playback_url'].startswith('/api/v1/stream/m/'))
        self.assertTrue(data['servers'][0]['playback_url'].endswith('.m3u8'))

        self.assertEqual(data['servers'][1]['id'], 'sv_2')
        self.assertEqual(data['servers'][1]['label'], 'MeoPhim VIP #2')
        self.assertTrue(data['servers'][1]['playback_url'].startswith('/api/v1/stream/m/'))
        self.assertTrue(data['servers'][1]['playback_url'].endswith('.m3u8'))

        # Verify Fernet token can be decrypted cleanly on backend
        token_1 = data['servers'][0]['playback_url'].replace('/api/v1/stream/m/', '').replace('.m3u8', '')
        dec_1 = decrypt_stream_token(token_1)
        self.assertIsNotNone(dec_1)
        self.assertEqual(dec_1['u'], 'https://vip.kkphimplayer.com/movie/ep1.m3u8')

        token_2 = data['servers'][1]['playback_url'].replace('/api/v1/stream/m/', '').replace('.m3u8', '')
        dec_2 = decrypt_stream_token(token_2)
        self.assertIsNotNone(dec_2)
        self.assertEqual(dec_2['u'], 'https://ophim1.cc/movie/ep1.m3u8')

        # 3. Episodes are grouped by (season, number) with all 4 dynamic ServerNode options
        self.assertGreaterEqual(len(data['episodes']), 1)

        # 4. Episodes contain clean fields and NO raw URLs
        for ep in data['episodes']:
            self.assertTrue(ep['playback_url'].startswith('/api/v1/stream/m/'))
            self.assertTrue(ep['signed_hls_url'].startswith('/api/v1/stream/m/'))
            self.assertTrue(ep['hls_url'].startswith('/api/v1/stream/m/'))
            self.assertIn('MeoPhim VIP', ep['server_name'])
            self.assertEqual(ep['episode_number'], 1)
            self.assertEqual(ep['name'], 'Tập 1')
            self.assertEqual(len(ep['servers']), 4)

            for forbidden_field in (
                'link_m3u8', 'source_url', 'provider_name',
                'raw_m3u8_url', 'm3u8_url', 'embed_url', 'url',
                'source_provider', 'server_kind', 'encryption_key_hex', 'encryption_iv_hex',
            ):
                self.assertNotIn(forbidden_field, ep)

        # 5. Top level movie fields sanitized
        for forbidden_field in (
            'link_m3u8', 'link_embed', 'source_url', 'provider_name',
            'raw_m3u8_url', 'm3u8_url', 'embed_url', 'url',
            'server_kind', 'encryption_key_hex', 'encryption_iv_hex',
        ):
            self.assertNotIn(forbidden_field, data)

        self.assertTrue(data['playback_url'].startswith('/api/v1/stream/m/'))
        self.assertTrue(data['hls_url'].startswith('/api/v1/stream/m/'))
        self.assertTrue(data['signed_hls_url'].startswith('/api/v1/stream/m/'))

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_direct_serializers_public_vs_admin_context(self):
        """
        Verify EpisodeSerializer and MovieDetailSerializer:
        - When not _is_admin_request(context): outputs sanitized zero-trace structure.
        - When _is_admin_request(context): retains raw m3u8/embed URLs for admin suite.
        """
        movie = Movie.objects.create(
            name='Test Movie Direct',
            slug='test-movie-direct',
            isMovie=True,
            hls_url='https://vip.kkphimplayer.com/direct/master.m3u8',
            url='https://player.phimapi.com/player/?url=direct',
        )
        ep = Episode.objects.create(
            movie=movie,
            season=1,
            number=1,
            name='Tập 1',
            server_name='VIP #1 (KKPhim)',
            stream_type='hls',
            raw_m3u8_url='https://vip.kkphimplayer.com/direct/ep1.m3u8',
            hls_url='https://vip.kkphimplayer.com/direct/ep1.m3u8',
            embed_url='https://player.phimapi.com/player/?url=direct-ep1',
            url='https://player.phimapi.com/player/?url=direct-ep1',
            is_active=True,
        )

        # 1. Public context
        pub_ep_data = EpisodeSerializer(ep, context={}).data
        self.assertTrue(pub_ep_data['playback_url'].startswith('/api/v1/stream/m/'))
        self.assertNotIn('raw_m3u8_url', pub_ep_data)
        self.assertNotIn('embed_url', pub_ep_data)
        self.assertNotIn('url', pub_ep_data)
        self.assertEqual(pub_ep_data['server_name'], 'MeoPhim VIP #1')

        pub_movie_data = MovieDetailSerializer(movie, context={}).data
        self.assertTrue(pub_movie_data['playback_url'].startswith('/api/v1/stream/m/'))
        self.assertGreaterEqual(len(pub_movie_data['servers']), 1)
        self.assertEqual(pub_movie_data['servers'][0]['id'], 'sv_1')
        self.assertEqual(pub_movie_data['servers'][0]['label'], 'MeoPhim VIP #1')
        self.assertTrue(pub_movie_data['servers'][0]['playback_url'].startswith('/api/v1/stream/m/'))

        # 2. Admin context
        admin_ctx = {'is_admin': True}
        admin_ep_data = EpisodeSerializer(ep, context=admin_ctx).data
        self.assertEqual(admin_ep_data['raw_m3u8_url'], 'https://vip.kkphimplayer.com/direct/ep1.m3u8')
        self.assertEqual(admin_ep_data['embed_url'], 'https://player.phimapi.com/player/?url=direct-ep1')
        self.assertEqual(admin_ep_data['server_name'], 'VIP #1 (KKPhim)')

        admin_movie_data = MovieDetailSerializer(movie, context=admin_ctx).data
        self.assertEqual(admin_movie_data['hls_url'], 'https://vip.kkphimplayer.com/direct/master.m3u8')
        self.assertEqual(admin_movie_data['url'], 'https://player.phimapi.com/player/?url=direct')

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_fernet_token_encryption_tampering_and_expiration(self):
        """
        Test Fernet token security:
        - Token generated with TTL = 10800s.
        - Modifying 1 character in token -> v1_stream_manifest_proxy returns 403.
        - Modifying 1 character in token -> v1_stream_segment_proxy returns 403.
        - Expired token returns 403.
        """
        upstream = 'https://cdn.example-media.com/hls/master.m3u8'
        token = encrypt_stream_token({'u': upstream, 'ip': '127.0.0.1'})
        self.assertTrue(token.startswith('gAAAAAB'))

        # Decrypt valid token
        payload = decrypt_stream_token(token)
        self.assertIsNotNone(payload)
        self.assertEqual(payload['u'], upstream)
        self.assertGreater(payload['e'], int(time.time()) + 10000)

        # Tampering: modify 1 character
        char_to_swap = 'Z' if token[-5] != 'Z' else 'Y'
        tampered = token[:-5] + char_to_swap + token[-4:]
        self.assertIsNone(decrypt_stream_token(tampered))

        resp_manifest = self.client.get(f'/api/v1/stream/m/{tampered}.m3u8')
        self.assertEqual(resp_manifest.status_code, 403)

        resp_segment = self.client.get(f'/api/v1/stream/s/{tampered}.ts')
        self.assertEqual(resp_segment.status_code, 403)

        # Expired token
        expired_token = encrypt_stream_token({
            'u': upstream,
            'e': int(time.time()) - 30,
            'ip': '127.0.0.1',
        })
        self.assertIsNone(decrypt_stream_token(expired_token))
        resp_expired = self.client.get(f'/api/v1/stream/m/{expired_token}.m3u8')
        self.assertEqual(resp_expired.status_code, 403)

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_ssrf_protection_blocks_private_and_metadata_ips(self):
        """
        Test SSRF protection:
        - Target URL resolving to 127.0.0.1 -> returns 400.
        - Target URL resolving to 169.254.169.254 -> returns 400.
        - Link-local and private IPs blocked.
        """
        self.assertFalse(is_safe_public_url('http://169.254.169.254/latest/meta-data/'))
        self.assertFalse(is_safe_public_url('http://127.0.0.1:8000/internal.m3u8'))
        self.assertFalse(is_safe_public_url('http://10.0.0.1/video.m3u8'))
        self.assertFalse(is_safe_public_url('http://192.168.1.1/video.m3u8'))

        # Direct IP in token payload
        for bad_url in (
            'http://169.254.169.254/latest/meta-data/',
            'http://127.0.0.1:8000/secret.m3u8',
            'http://10.0.0.1/internal.m3u8',
        ):
            tok = encrypt_stream_token({'u': bad_url, 'ip': ''})
            resp = self.client.get(f'/api/v1/stream/m/{tok}.m3u8')
            self.assertEqual(resp.status_code, 400)

            resp_seg = self.client.get(f'/api/v1/stream/s/{tok}.ts')
            self.assertEqual(resp_seg.status_code, 400)

        # DNS resolving to loopback 127.0.0.1
        dns_tok = encrypt_stream_token({'u': 'https://dns-rebind-local.example.com/playlist.m3u8', 'ip': ''})
        with patch('core.services.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 443))]):
            resp_dns = self.client.get(f'/api/v1/stream/m/{dns_tok}.m3u8')
            self.assertEqual(resp_dns.status_code, 400)

        # DNS resolving to metadata 169.254.169.254
        meta_tok = encrypt_stream_token({'u': 'https://dns-rebind-meta.example.com/playlist.m3u8', 'ip': ''})
        with patch('core.services.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('169.254.169.254', 443))]):
            resp_meta = self.client.get(f'/api/v1/stream/m/{meta_tok}.m3u8')
            self.assertEqual(resp_meta.status_code, 400)

    def test_image_proxy_admin_auth_cors_and_ssrf(self):
        """
        Test Image Proxy GET /api/admin-suite/media/image-proxy/?url=...:
        - Anonymous user -> 401.
        - Regular user -> 403.
        - Admin user with valid image -> 200 with CORS Access-Control-Allow-Origin: *.
        - Admin user with SSRF URL -> 400.
        """
        target_img = 'https://image.tmdb.org/t/p/w500/sample_poster.webp'

        # 1. Anonymous user blocked
        anon_resp = self.client.get(f'/api/admin-suite/media/image-proxy/?url={target_img}')
        self.assertIn(anon_resp.status_code, (401, 403))

        # 2. Non-admin regular user blocked
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.user_token}')
        user_resp = self.client.get(f'/api/admin-suite/media/image-proxy/?url={target_img}')
        self.assertEqual(user_resp.status_code, 403)

        # 3. Admin user SSRF blocked with 400
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        ssrf_local = self.client.get('/api/admin-suite/media/image-proxy/?url=http://127.0.0.1:8000/internal.png')
        self.assertEqual(ssrf_local.status_code, 400)

        ssrf_meta = self.client.get('/api/admin-suite/media/image-proxy/?url=http://169.254.169.254/latest/meta-data/')
        self.assertEqual(ssrf_meta.status_code, 400)

        # 4. Admin user valid image -> 200 with Access-Control-Allow-Origin: *
        fake_webp = b'RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00mock_webp_data'
        mock_img = _mock_stream_response(
            status_code=200,
            body=fake_webp,
            headers={'Content-Type': 'image/webp', 'Content-Length': str(len(fake_webp))},
        )
        with patch('core.services.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('13.224.161.10', 443))]):
            with patch('core.views.admin_suite_views.requests.get', return_value=mock_img):
                ok_resp = self.client.get(f'/api/admin-suite/media/image-proxy/?url={target_img}')

        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp['Content-Type'], 'image/webp')
        self.assertEqual(ok_resp['Access-Control-Allow-Origin'], '*')
        self.assertEqual(ok_resp.content, fake_webp)

        # 5. OPTIONS preflight
        opt_resp = self.client.options('/api/admin-suite/media/image-proxy/')
        self.assertEqual(opt_resp.status_code, 204)
        self.assertEqual(opt_resp['Access-Control-Allow-Origin'], '*')

    def test_direct_client_side_streaming_by_slug_default_mode_and_https_upgrade(self):
        """
        Test default Direct Client-Side Streaming mode (ENABLE_BACKEND_STREAM_PROXY=False):
        - GET /api/movies/<slug>/ returns direct https://...m3u8 URLs in playback_url, hls_url,
          signed_hls_url, servers[*]['playback_url'], and episodes[*]['servers'][*]['playback_url']
          (NEVER /api/v1/stream/m/... or /api/clean-m3u8/).
        - http:// HLS URLs stored in DB (e.g. http://vip.kkphimplayer.com/movie/ep1.m3u8) are
          automatically upgraded to https://vip.kkphimplayer.com/movie/ep1.m3u8 to prevent Mixed Content.
        - Backup embed_url (valid https://...) is included as an embed backup server in servers
          (stream_type: 'embed') and link_embed on the episode.
        """
        movie = Movie.objects.create(
            name='Chiến Binh Trực Tuyến',
            slug='chien-binh-truc-tuyen',
            isMovie=False,
            hls_url='http://vip.kkphimplayer.com/movie/master.m3u8',
            url='https://embed.example-cdn.com/player/master',
        )
        sv1 = EpisodeServer.objects.create(
            movie=movie,
            server_name='VIP #1 (KKPhim)',
            source_provider='kkphim',
            priority=1,
        )
        sv2 = EpisodeServer.objects.create(
            movie=movie,
            server_name='Dự phòng #2 (OPhim)',
            source_provider='ophim',
            priority=2,
        )

        Episode.objects.create(
            movie=movie,
            server=sv1,
            season=1,
            number=1,
            name='Tập 1',
            server_name='VIP #1 (KKPhim)',
            server_kind='kkphim',
            stream_type='hls',
            raw_m3u8_url='http://vip.kkphimplayer.com/movie/ep1.m3u8',
            hls_url='http://vip.kkphimplayer.com/movie/ep1.m3u8',
            embed_url='https://embed.example-cdn.com/player/ep1',
            url='https://embed.example-cdn.com/player/ep1',
            priority=1,
            is_active=True,
        )
        Episode.objects.create(
            movie=movie,
            server=sv2,
            season=1,
            number=1,
            name='Tập 1',
            server_name='Dự phòng #2 (OPhim)',
            server_kind='ophim',
            stream_type='hls',
            raw_m3u8_url='http://ophim1.cc/movie/ep1.m3u8',
            hls_url='http://ophim1.cc/movie/ep1.m3u8',
            priority=2,
            is_active=True,
        )

        resp = self.client.get(f'/api/movies/{movie.slug}/')
        self.assertEqual(resp.status_code, 200)
        raw_text = resp.content.decode('utf-8')
        data = json.loads(raw_text)

        # NEVER returns backend proxy routes when ENABLE_BACKEND_STREAM_PROXY=False
        self.assertNotIn('/api/v1/stream/m/', raw_text)
        self.assertNotIn('/api/clean-m3u8/', raw_text)

        # Movie top-level URLs are direct https://...m3u8 (upgraded from http://)
        self.assertTrue(data['playback_url'].startswith('https://'))
        self.assertTrue(data['playback_url'].endswith('.m3u8'))
        self.assertEqual(data['hls_url'], data['playback_url'])
        self.assertEqual(data['signed_hls_url'], data['playback_url'])

        # Check servers array
        self.assertGreaterEqual(len(data['servers']), 2)
        hls_servers = [s for s in data['servers'] if s.get('stream_type') == 'hls']
        embed_servers = [s for s in data['servers'] if s.get('stream_type') == 'embed']

        self.assertEqual(hls_servers[0]['playback_url'], 'https://vip.kkphimplayer.com/movie/ep1.m3u8')
        self.assertEqual(hls_servers[1]['playback_url'], 'https://ophim1.cc/movie/ep1.m3u8')
        for sv in data['servers']:
            self.assertTrue(sv['playback_url'].startswith('https://'))
            self.assertNotIn('/api/v1/stream/m/', sv['playback_url'])
            self.assertNotIn('/api/clean-m3u8/', sv['playback_url'])

        # Backup embed_url is included as an embed backup server in servers (stream_type: 'embed')
        self.assertGreaterEqual(len(embed_servers), 1)
        self.assertEqual(embed_servers[0]['playback_url'], 'https://embed.example-cdn.com/player/ep1')

        # Episode 1 fields & episode servers
        self.assertEqual(len(data['episodes']), 1)
        ep1 = data['episodes'][0]
        self.assertEqual(ep1['playback_url'], 'https://vip.kkphimplayer.com/movie/ep1.m3u8')
        self.assertEqual(ep1['hls_url'], 'https://vip.kkphimplayer.com/movie/ep1.m3u8')
        self.assertEqual(ep1['signed_hls_url'], 'https://vip.kkphimplayer.com/movie/ep1.m3u8')
        self.assertEqual(ep1.get('link_embed'), 'https://embed.example-cdn.com/player/ep1')

        for ep_sv in ep1['servers']:
            self.assertTrue(ep_sv['playback_url'].startswith('https://'))
            self.assertNotIn('/api/v1/stream/m/', ep_sv['playback_url'])
            self.assertNotIn('/api/clean-m3u8/', ep_sv['playback_url'])

    def test_zero_trust_url_validation_rejects_malicious_xss_urls(self):
        """
        Test Zero-Trust URL validation in default Direct Client-Side Streaming mode:
        Malicious XSS URLs in DB (javascript:alert(1), data:text/html,<script>alert(1)</script>,
        vbscript:msgbox(1)) are strictly rejected/stripped and NEVER returned in playback_url,
        hls_url, servers, or link_embed.
        """
        movie = Movie.objects.create(
            name='Phim Kiem Tra XSS',
            slug='phim-kiem-tra-xss',
            isMovie=False,
            hls_url='javascript:alert(1)',
            url='data:text/html,<script>alert(1)</script>',
        )
        ep_xss_only = Episode.objects.create(
            movie=movie,
            season=1,
            number=1,
            name='Tập 1 XSS',
            server_name='VIP #1',
            stream_type='hls',
            raw_m3u8_url='javascript:alert(1)',
            hls_url='data:text/html,<script>alert(1)</script>',
            embed_url='vbscript:msgbox(1)',
            url='javascript:alert(1)',
            is_active=True,
        )
        ep_mixed = Episode.objects.create(
            movie=movie,
            season=1,
            number=2,
            name='Tập 2 Safe HLS + XSS Embed',
            server_name='VIP #1',
            stream_type='hls',
            raw_m3u8_url='http://vip.kkphimplayer.com/movie/ep2.m3u8',
            hls_url='http://vip.kkphimplayer.com/movie/ep2.m3u8',
            embed_url='javascript:alert(1)',
            url='data:text/html,<script>alert(1)</script>',
            is_active=True,
        )

        # Direct EpisodeSerializer check on malicious episode
        xss_ep_data = EpisodeSerializer(ep_xss_only, context={}).data
        self.assertEqual(xss_ep_data['playback_url'], '')
        self.assertEqual(xss_ep_data['hls_url'], '')
        self.assertEqual(xss_ep_data['signed_hls_url'], '')
        self.assertFalse(xss_ep_data.get('link_embed'))

        # Direct EpisodeSerializer check on episode with valid HLS + malicious embed
        mixed_ep_data = EpisodeSerializer(ep_mixed, context={}).data
        self.assertEqual(mixed_ep_data['playback_url'], 'https://vip.kkphimplayer.com/movie/ep2.m3u8')
        self.assertFalse(mixed_ep_data.get('link_embed'))

        # Movie detail API response check
        resp = self.client.get(f'/api/movies/{movie.slug}/')
        self.assertEqual(resp.status_code, 200)
        raw_text = resp.content.decode('utf-8')
        lower_text = raw_text.lower()

        for xss_scheme in ('javascript:', 'data:text/html', 'vbscript:'):
            self.assertNotIn(xss_scheme, lower_text)

        data = json.loads(raw_text)
        self.assertEqual(data['playback_url'], 'https://vip.kkphimplayer.com/movie/ep2.m3u8')
        self.assertEqual(len(data['episodes']), 1)
        self.assertEqual(data['episodes'][0]['episode_number'], 2)
        self.assertEqual(data['episodes'][0]['playback_url'], 'https://vip.kkphimplayer.com/movie/ep2.m3u8')
        self.assertFalse(data['episodes'][0].get('link_embed'))
        for sv in data['servers']:
            self.assertNotEqual(sv.get('stream_type'), 'embed')
            self.assertTrue(sv['playback_url'].startswith('https://'))

    def test_proxy_views_fail_closed_with_zero_outbound_http_calls_when_disabled(self):
        """
        Verify calling all stream proxy endpoints when ENABLE_BACKEND_STREAM_PROXY=False (default)
        immediately returns HTTP 410 (or 403) and makes ZERO outbound HTTP calls.
        """
        tok_v1 = encrypt_stream_token({'u': 'https://example.com/index.m3u8', 'ip': ''})
        endpoints = [
            '/api/clean-m3u8/?url=https://example.com/index.m3u8',
            '/api/clean-m3u8/key/?token=abc',
            f'/api/v1/stream/m/{tok_v1}.m3u8',
            f'/api/v1/stream/s/{tok_v1}.ts',
            f'/api/streams/play/{tok_v1}/stream.m3u8',
            f'/api/streams/embed/{tok_v1}/',
            '/api/stream/proxy/?url=https://example.com/index.m3u8',
        ]
        with patch('core.views.stream_views._STREAM_SESSION.get') as mock_get:
            for endpoint in endpoints:
                resp = self.client.get(endpoint)
                self.assertIn(
                    resp.status_code,
                    (410, 403),
                    f"Expected 410 or 403 for {endpoint}, got {resp.status_code}",
                )
            mock_get.assert_not_called()
