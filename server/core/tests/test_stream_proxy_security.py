import json
import time
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import Episode, EpisodeServer, Movie, UserProfile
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


class StreamProxyAndImageProxySecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.admin_user = User.objects.create_user(
            username='sec_admin',
            email='sec_admin@meophim.test',
            password='StrongPassword123!',
            is_staff=True,
            is_superuser=True,
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'tier': 'vip', 'is_vip': True},
        )
        self.normal_user = User.objects.create_user(
            username='sec_normal',
            email='sec_normal@meophim.test',
            password='StrongPassword123!',
            is_staff=False,
        )
        UserProfile.objects.update_or_create(
            user=self.normal_user,
            defaults={'role': 'user', 'tier': 'free'},
        )
        self.admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.user_token = str(RefreshToken.for_user(self.normal_user).access_token)

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_fernet_token_encrypt_decrypt_expiration_and_tampering(self):
        upstream = 'https://cdn.example-video.com/hls/master.m3u8'
        token = encrypt_stream_token({'u': upstream, 'ip': '203.0.113.5'})
        self.assertTrue(token.startswith('gAAAAAB'))

        decoded = decrypt_stream_token(token)
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded['u'], upstream)
        self.assertEqual(decoded['ip'], '203.0.113.5')
        self.assertGreater(decoded['e'], int(time.time()) + 10000)

        # Tampered token must fail decryption & return 403 on proxy endpoints
        tampered = token[:-4] + 'XXXX'
        self.assertIsNone(decrypt_stream_token(tampered))

        resp_m = self.client.get(f'/api/v1/stream/m/{tampered}.m3u8')
        self.assertEqual(resp_m.status_code, 403)

        resp_s = self.client.get(f'/api/v1/stream/s/{tampered}.ts')
        self.assertEqual(resp_s.status_code, 403)

        # Expired token must return None and 403
        expired_token = encrypt_stream_token({
            'u': upstream,
            'e': int(time.time()) - 60,
            'ip': '203.0.113.5',
        })
        self.assertIsNone(decrypt_stream_token(expired_token))
        resp_exp = self.client.get(f'/api/v1/stream/m/{expired_token}.m3u8')
        self.assertEqual(resp_exp.status_code, 403)

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_ssrf_protection_blocks_metadata_loopback_and_private_ips(self):
        self.assertFalse(is_safe_public_url('http://169.254.169.254/latest/meta-data/'))
        self.assertFalse(is_safe_public_url('http://127.0.0.1:8000/internal.m3u8'))
        self.assertFalse(is_safe_public_url('http://10.0.0.5/secret.m3u8'))
        self.assertFalse(is_safe_public_url('http://localhost/secret.m3u8'))
        self.assertFalse(is_safe_public_url('file:///etc/passwd'))

        for bad_url in (
            'http://169.254.169.254/latest/meta-data/iam/security-credentials/',
            'http://127.0.0.1:8080/internal.m3u8',
        ):
            tok = encrypt_stream_token({'u': bad_url, 'ip': '203.0.113.10'})
            resp_m = self.client.get(f'/api/v1/stream/m/{tok}.m3u8')
            self.assertEqual(resp_m.status_code, 400)
            resp_s = self.client.get(f'/api/v1/stream/s/{tok}.ts')
            self.assertEqual(resp_s.status_code, 400)

        # DNS resolving to private IP must also be blocked with 400
        tok_dns = encrypt_stream_token({'u': 'https://evil-rebind.example.com/live.m3u8', 'ip': ''})
        with patch('core.services.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('192.168.1.50', 443))]):
            resp_dns = self.client.get(f'/api/v1/stream/m/{tok_dns}.m3u8')
            self.assertEqual(resp_dns.status_code, 400)

        # 302 redirect to metadata IP must be blocked with 400
        tok_redir = encrypt_stream_token({'u': 'https://public-cdn.example.com/start.m3u8', 'ip': ''})
        redir_resp = _mock_stream_response(
            status_code=302,
            headers={'Location': 'http://169.254.169.254/latest/meta-data/'},
        )
        with patch('core.services.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]):
            with patch('core.views.stream_views._STREAM_SESSION.get', return_value=redir_resp):
                resp_r = self.client.get(f'/api/v1/stream/m/{tok_redir}.m3u8')
                self.assertEqual(resp_r.status_code, 400)
                redir_resp.close.assert_called()

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_referer_origin_check(self):
        tok = encrypt_stream_token({'u': 'https://cdn.public-video.com/playlist.m3u8', 'ip': ''})
        # Foreign hotlink domain blocked
        blocked = self.client.get(
            f'/api/v1/stream/m/{tok}.m3u8',
            HTTP_REFERER='https://pirate-leech.evil/watch',
        )
        self.assertEqual(blocked.status_code, 403)

        # Foreign origin blocked when DEBUG=False
        with override_settings(DEBUG=False, ENABLE_BACKEND_STREAM_PROXY=True):
            foreign_blocked = self.client.get(
                f'/api/v1/stream/m/{tok}.m3u8',
                HTTP_ORIGIN='https://evil-hotlink.example.org',
            )
            self.assertEqual(foreign_blocked.status_code, 403)

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_manifest_rewriter_strips_provider_and_rewrites_segments_keys_and_map(self):
        source_m3u8 = 'https://vip7.kkphimplayer7.com/2026/phim-hay/index.m3u8'
        tok_ps = encrypt_stream_token({'u': source_m3u8, 'ip': '', 'ps': 1})
        tok_direct = encrypt_stream_token({'u': source_m3u8, 'ip': ''})

        raw_manifest = """#EXTM3U
# Generated by KKPhim & OPhim Aggregator (https://kkphim.com)
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:10
#EXT-X-MAP:URI="init.mp4"
#EXT-X-KEY:METHOD=AES-128,URI="enc.key"
#EXTINF:10.0,
seg_001.ts
#EXT-X-DISCONTINUITY
#EXTINF:5.0,
https://ads.f8bet-nhacai.com/qc_01.ts
#EXT-X-DISCONTINUITY
#EXTINF:10.0,
seg_002.ts
#EXT-X-ENDLIST"""

        mock_upstream_ps = _mock_stream_response(
            status_code=200,
            body=raw_manifest.encode('utf-8'),
            headers={'Content-Type': 'application/vnd.apple.mpegurl'},
        )

        with patch('core.services.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]):
            with patch('core.views.stream_views._STREAM_SESSION.get', return_value=mock_upstream_ps):
                resp = self.client.get(
                    f'/api/v1/stream/m/{tok_ps}.m3u8',
                    HTTP_REFERER='https://meophim.vip/watch',
                )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/vnd.apple.mpegurl')
        self.assertEqual(resp['Access-Control-Allow-Origin'], '*')
        mock_upstream_ps.close.assert_called()

        body = resp.content.decode('utf-8')
        lower_body = body.lower()
        self.assertNotRegex(lower_body, r'(?<!me)ophim')
        for leaked in ('kkphim', 'f8bet', 'https://', 'http://'):
            self.assertNotIn(leaked, lower_body)

        self.assertIn('/api/v1/stream/s/', body)
        self.assertIn('.ts', body)
        self.assertIn('#EXT-X-MAP:URI="/api/v1/stream/s/', body)
        self.assertIn('#EXT-X-KEY:METHOD=AES-128,URI="/api/v1/stream/s/', body)

        # Also test direct CDN segment resolution mode (proxy_segments=False default)
        mock_upstream_direct = _mock_stream_response(
            status_code=200,
            body=raw_manifest.encode('utf-8'),
            headers={'Content-Type': 'application/vnd.apple.mpegurl'},
        )
        with patch('core.services.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]):
            with patch('core.views.stream_views._STREAM_SESSION.get', return_value=mock_upstream_direct):
                resp_direct = self.client.get(
                    f'/api/v1/stream/m/{tok_direct}.m3u8/',
                    HTTP_ORIGIN='http://localhost:3000',
                )
        self.assertEqual(resp_direct.status_code, 200)
        direct_body = resp_direct.content.decode('utf-8')
        self.assertNotIn('f8bet', direct_body.lower())
        self.assertIn('https://vip7.kkphimplayer7.com/2026/phim-hay/seg_001.ts', direct_body)
        self.assertIn('#EXT-X-KEY:METHOD=AES-128,URI="/api/v1/stream/s/', direct_body)

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_segment_proxy_streams_and_strips_upstream_headers(self):
        seg_url = 'https://cdn.public-video.com/hls/seg_001.ts'
        tok = encrypt_stream_token({'u': seg_url, 'ip': ''})
        payload_bytes = b'TS_PACKET_DATA_' * 100
        mock_upstream = _mock_stream_response(
            status_code=200,
            body=payload_bytes,
            headers={
                'Content-Type': 'video/mp2t',
                'Content-Length': str(len(payload_bytes)),
                'Server': 'nginx-upstream-secret',
                'Via': '1.1 upstream-proxy',
                'X-Powered-By': 'PHP/8.1',
                'CF-Ray': 'deadbeef-SIN',
                'Set-Cookie': 'upstream_sess=123',
                'X-Cache': 'HIT from kkphim',
            },
        )

        with patch('core.services.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]):
            with patch('core.views.stream_views._STREAM_SESSION.get', return_value=mock_upstream):
                resp = self.client.get(f'/api/v1/stream/s/{tok}.ts')

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'video/mp2t')
        self.assertEqual(resp['Content-Length'], str(len(payload_bytes)))
        self.assertEqual(resp['Access-Control-Allow-Origin'], '*')
        for stripped in ('Via', 'X-Powered-By', 'CF-Ray', 'Set-Cookie', 'X-Cache'):
            self.assertNotIn(stripped, resp)
        self.assertNotEqual(resp.get('Server'), 'nginx-upstream-secret')

        streamed = b''.join(resp.streaming_content)
        self.assertEqual(streamed, payload_bytes)
        mock_upstream.close.assert_called()

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_public_movie_detail_sanitizes_sources_and_hides_iframe_only_servers(self):
        movie = Movie.objects.create(
            name='Phim An Danh Bao Mat',
            slug='phim-an-danh-bao-mat',
            isMovie=False,
            hls_url='https://vip7.kkphimplayer7.com/phim/master.m3u8',
            url='https://player.phimapi.com/player/?url=https://vip7.kkphimplayer7.com/phim/master.m3u8',
        )
        sv1 = EpisodeServer.objects.create(
            movie=movie,
            server_name='VIP #1 (KKPhim)',
            source_provider='kkphim',
            priority=1,
        )
        sv2 = EpisodeServer.objects.create(
            movie=movie,
            server_name='Dự phòng (OPhim)',
            source_provider='ophim',
            priority=2,
        )
        sv3_embed_only = EpisodeServer.objects.create(
            movie=movie,
            server_name='Iframe Only (Backup)',
            source_provider='embed_backup',
            priority=3,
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
            raw_m3u8_url='https://vip7.kkphimplayer7.com/phim/ep1.m3u8',
            hls_url='https://vip7.kkphimplayer7.com/phim/ep1.m3u8',
            embed_url='https://player.phimapi.com/player/?url=ep1',
            url='https://player.phimapi.com/player/?url=ep1',
            priority=1,
            is_active=True,
        )
        Episode.objects.create(
            movie=movie,
            server=sv2,
            season=1,
            number=1,
            name='Tập 1',
            server_name='Dự phòng (OPhim)',
            server_kind='ophim',
            stream_type='hls',
            raw_m3u8_url='https://ophim1.cc/phim/ep1.m3u8',
            hls_url='https://ophim1.cc/phim/ep1.m3u8',
            priority=2,
            is_active=True,
        )
        Episode.objects.create(
            movie=movie,
            server=sv3_embed_only,
            season=1,
            number=1,
            name='Tập 1',
            server_name='Iframe Only (Backup)',
            server_kind='embed_backup',
            stream_type='embed',
            raw_m3u8_url='',
            hls_url='',
            embed_url='https://embed.example-cdn.com/player/123',
            url='https://embed.example-cdn.com/player/123',
            priority=3,
            is_active=True,
        )

        resp = self.client.get(f'/api/movies/{movie._id}/')
        self.assertEqual(resp.status_code, 200)
        raw_json = resp.content.decode('utf-8')
        lower_json = raw_json.lower()

        # Zero raw m3u8 source domains in public response (excluding brand name "meophim")
        self.assertNotRegex(lower_json, r'(?<!me)ophim')
        for forbidden in ('ophim1', 'kkphim'):
            self.assertNotIn(forbidden, lower_json)

        data = json.loads(raw_json)
        self.assertGreaterEqual(len(data['servers']), 2)
        self.assertEqual(data['servers'][0]['id'], 'sv_1')
        self.assertEqual(data['servers'][0]['label'], 'MeoPhim VIP #1')
        self.assertTrue(data['servers'][0]['playback_url'].startswith('/api/v1/stream/m/'))
        self.assertTrue(data['servers'][0]['playback_url'].endswith('.m3u8'))

        self.assertEqual(data['servers'][1]['id'], 'sv_2')
        self.assertEqual(data['servers'][1]['label'], 'MeoPhim VIP #2')
        self.assertTrue(data['servers'][1]['playback_url'].startswith('/api/v1/stream/m/'))

        # Verify Fernet token in playback_url decrypts cleanly on backend
        tok_1 = data['servers'][0]['playback_url'].split('/api/v1/stream/m/')[1].replace('.m3u8', '')
        self.assertEqual(decrypt_stream_token(tok_1)['u'], 'https://vip7.kkphimplayer7.com/phim/ep1.m3u8')

        # Forbidden keys removed from episodes and top-level
        for forbidden_key in ('link_m3u8', 'source_url', 'provider_name', 'raw_m3u8_url', 'm3u8_url', 'embed_url'):
            self.assertNotIn(forbidden_key, data)
            for ep in data['episodes']:
                self.assertNotIn(forbidden_key, ep)

        self.assertGreaterEqual(len(data['episodes'][0]['servers']), 2)

        # Admin endpoint still indicates iframe-only server status note
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        admin_eps = self.client.get(f'/api/admin-suite/movies/{movie._id}/episodes/')
        self.assertEqual(admin_eps.status_code, 200)
        admin_sources = admin_eps.json()['seasons'][0]['episodes'][0]['sources']
        iframe_src = [s for s in admin_sources if s['is_iframe_only']]
        self.assertEqual(len(iframe_src), 1)
        self.assertEqual(iframe_src[0]['public_hidden_reason'], 'Chỉ có Iframe - Đã ẩn chống lộ nguồn')

    def test_direct_client_side_streaming_default_behavior_and_security(self):
        """
        Verify Direct Client-Side Streaming default behavior (ENABLE_BACKEND_STREAM_PROXY=False):
        - GET /api/movies/<id>/ returns direct https://...m3u8 URLs in playback_url, hls_url,
          signed_hls_url, servers[*]['playback_url'], and episodes[*]['servers'][*]['playback_url'].
        - http:// HLS URLs in DB are automatically upgraded to https:// to prevent Mixed Content.
        - Malicious XSS schemes (javascript:, data:, vbscript:) are strictly rejected/stripped.
        - Valid https:// backup embed_url is included as an embed backup server and link_embed on episode.
        """
        movie = Movie.objects.create(
            name='Phim Direct Streaming',
            slug='phim-direct-streaming',
            isMovie=False,
            hls_url='http://vip.kkphimplayer.com/movie/master.m3u8',
            url='javascript:alert(1)',
        )
        sv1 = EpisodeServer.objects.create(
            movie=movie,
            server_name='VIP #1 (KKPhim)',
            source_provider='kkphim',
            priority=1,
        )
        sv2 = EpisodeServer.objects.create(
            movie=movie,
            server_name='Dự phòng (OPhim)',
            source_provider='ophim',
            priority=2,
        )
        sv_xss = EpisodeServer.objects.create(
            movie=movie,
            server_name='XSS Malicious Server',
            source_provider='evil',
            priority=3,
        )

        # Episode 1 with http:// HLS URL (must upgrade to https://) and valid https:// backup embed_url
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
        # Episode 1 secondary HLS source
        Episode.objects.create(
            movie=movie,
            server=sv2,
            season=1,
            number=1,
            name='Tập 1',
            server_name='Dự phòng (OPhim)',
            server_kind='ophim',
            stream_type='hls',
            raw_m3u8_url='https://ophim1.cc/movie/ep1.m3u8',
            hls_url='https://ophim1.cc/movie/ep1.m3u8',
            embed_url='data:text/html,<script>alert(1)</script>',
            url='vbscript:msgbox(1)',
            priority=2,
            is_active=True,
        )
        # Episode 2 with only malicious XSS URLs (must be completely rejected/stripped)
        Episode.objects.create(
            movie=movie,
            server=sv_xss,
            season=1,
            number=2,
            name='Tập 2 XSS',
            server_name='XSS Malicious Server',
            server_kind='evil',
            stream_type='hls',
            raw_m3u8_url='javascript:alert(1)//.m3u8',
            hls_url='data:text/html,<script>alert(1)</script>.m3u8',
            embed_url='vbscript:msgbox(1)',
            url='javascript:alert(1)',
            priority=3,
            is_active=True,
        )

        resp = self.client.get(f'/api/movies/{movie._id}/')
        self.assertEqual(resp.status_code, 200)
        raw_text = resp.content.decode('utf-8')
        data = json.loads(raw_text)

        # Never contains proxy routes when ENABLE_BACKEND_STREAM_PROXY=False
        self.assertNotIn('/api/v1/stream/m/', raw_text)
        self.assertNotIn('/api/clean-m3u8/', raw_text)

        # Malicious XSS URLs are strictly rejected and never appear anywhere in payload
        for xss_payload in ('javascript:', 'data:text/html', 'vbscript:'):
            self.assertNotIn(xss_payload, raw_text.lower())

        # Top-level playback_url, hls_url, signed_hls_url are direct https://...m3u8 (upgraded from http://)
        self.assertTrue(data['playback_url'].startswith('https://'))
        self.assertTrue(data['playback_url'].endswith('.m3u8'))
        self.assertEqual(data['hls_url'], data['playback_url'])
        self.assertEqual(data['signed_hls_url'], data['playback_url'])

        # Check top-level servers and episode servers
        self.assertGreaterEqual(len(data['servers']), 2)
        hls_servers = [s for s in data['servers'] if s.get('stream_type') == 'hls']
        embed_servers = [s for s in data['servers'] if s.get('stream_type') == 'embed']
        self.assertGreaterEqual(len(hls_servers), 2)
        for sv in hls_servers:
            self.assertTrue(sv['playback_url'].startswith('https://'))
            self.assertTrue(sv['playback_url'].endswith('.m3u8'))
            self.assertNotIn('/api/v1/stream/m/', sv['playback_url'])
            self.assertNotIn('/api/clean-m3u8/', sv['playback_url'])
        self.assertIn('https://vip.kkphimplayer.com/movie/ep1.m3u8', [s['playback_url'] for s in hls_servers])

        # Valid backup embed_url included in servers with stream_type='embed'
        self.assertGreaterEqual(len(embed_servers), 1)
        self.assertEqual(embed_servers[0]['playback_url'], 'https://embed.example-cdn.com/player/ep1')

        # Check episode 1 fields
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

    def test_fail_closed_proxy_endpoints_when_backend_stream_proxy_disabled_by_default(self):
        """
        Verify all legacy/stream proxy endpoints fail-closed with HTTP 410 (or 403)
        and make ZERO outbound HTTP calls when ENABLE_BACKEND_STREAM_PROXY=False (default).
        """
        tok_v1 = encrypt_stream_token({'u': 'https://example.com/index.m3u8', 'ip': ''})
        proxy_urls = [
            '/api/clean-m3u8/?url=https://example.com/index.m3u8',
            '/api/clean-m3u8/key/?token=abc',
            f'/api/v1/stream/m/{tok_v1}.m3u8',
            f'/api/v1/stream/s/{tok_v1}.ts',
            f'/api/streams/play/{tok_v1}/stream.m3u8',
            f'/api/streams/embed/{tok_v1}/',
            '/api/stream/proxy/?url=https://example.com/index.m3u8',
        ]
        with patch('core.views.stream_views._STREAM_SESSION.get') as mock_get:
            for url in proxy_urls:
                resp = self.client.get(url)
                self.assertIn(
                    resp.status_code,
                    (410, 403),
                    f"Expected 410 or 403 for {url} when proxy is disabled, got {resp.status_code}",
                )
            mock_get.assert_not_called()

    def test_admin_image_proxy_auth_ssrf_and_cors(self):
        target_img = 'https://image.tmdb.org/t/p/original/sample_poster.jpg'

        # 1. Anonymous user blocked (401/403)
        anon_resp = self.client.get(f'/api/admin-suite/media/image-proxy/?url={target_img}')
        self.assertIn(anon_resp.status_code, (401, 403))

        # 2. Normal user blocked (401/403)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.user_token}')
        user_resp = self.client.get(f'/api/admin-suite/media/image-proxy/?url={target_img}')
        self.assertIn(user_resp.status_code, (401, 403))

        # 3. Admin auth: SSRF blocked (400) for 169.254.169.254 & 127.0.0.1
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        ssrf_meta = self.client.get('/api/admin-suite/media/image-proxy/?url=http://169.254.169.254/latest/meta-data/')
        self.assertEqual(ssrf_meta.status_code, 400)

        ssrf_local = self.client.get('/api/admin-suite/media/image-proxy/?url=http://127.0.0.1:8000/secret.png')
        self.assertEqual(ssrf_local.status_code, 400)

        # 4. Reject non-image Content-Type
        html_resp = _mock_stream_response(
            status_code=200,
            body=b'<html>not an image</html>',
            headers={'Content-Type': 'text/html'},
        )
        with patch('core.services.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('13.224.161.10', 443))]):
            with patch('core.views.admin_suite_views.requests.get', return_value=html_resp):
                bad_ct = self.client.get(f'/api/admin-suite/media/image-proxy/?url={target_img}')
                self.assertEqual(bad_ct.status_code, 400)
                html_resp.close.assert_called()

        # 5. Valid image proxied via CookieJWTAuthentication with CORS & Cache-Control
        fake_jpeg = b'\xff\xd8\xff\xe0\x00\x10JFIF_MOCK_IMAGE_BYTES'
        img_resp = _mock_stream_response(
            status_code=200,
            body=fake_jpeg,
            headers={'Content-Type': 'image/jpeg', 'Content-Length': str(len(fake_jpeg))},
        )
        self.client.credentials()
        self.client.cookies['access_token'] = self.admin_token
        with patch('core.services.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('13.224.161.10', 443))]):
            with patch('core.views.admin_suite_views.requests.get', return_value=img_resp):
                ok_resp = self.client.get(f'/api/admin-suite/media/image-proxy/?url={target_img}')

        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp['Content-Type'], 'image/jpeg')
        self.assertEqual(ok_resp['Access-Control-Allow-Origin'], '*')
        self.assertEqual(ok_resp['Cache-Control'], 'private, max-age=300')
        self.assertEqual(ok_resp.content, fake_jpeg)
        img_resp.close.assert_called()
