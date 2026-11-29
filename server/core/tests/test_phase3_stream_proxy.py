import hashlib
from unittest import mock
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from core.models.crawler import ServerNode
from core.models.movies import Movie, Episode
from core.services.cdn_rewriter import mint_cdn_hls_token, clear_cdn_settings_cache
from core.views.cdn_proxy_views import _rewrite_cdn_hls_manifest


class Phase3StreamingPipelineTests(TestCase):
    def setUp(self):
        cache.clear()
        clear_cdn_settings_cache()
        self.client = APIClient()

    def test_aes_128_key_request_text_plain_up_to_64_bytes(self):
        """AES-128 key requests (kind=k or .key) allow text/plain up to 64 bytes without 502."""
        raw_key_url = 'https://s1.examplecdn.com/keys/enc.key'
        key_token = mint_cdn_hls_token(raw_key_url, token_type='s')

        fake_key_resp = mock.MagicMock()
        fake_key_resp.status_code = 200
        fake_key_resp.url = raw_key_url
        fake_key_resp.headers = {'Content-Type': 'text/plain', 'Content-Length': '16'}
        fake_key_resp.iter_content.return_value = [b'0123456789abcdef']

        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_key_resp):
            # 1. Via ?kind=k
            resp = self.client.get(f'/px/hls/s/{key_token}.ts?kind=k')
            self.assertEqual(resp.status_code, 200)
            streamed = b''.join(resp.streaming_content)
            self.assertEqual(streamed, b'0123456789abcdef')
            self.assertEqual(resp['Access-Control-Allow-Origin'], '*')

            # 2. Via .key suffix
            resp_key = self.client.get(f'/px/hls/s/{key_token}.key')
            self.assertEqual(resp_key.status_code, 200)

    def test_aes_128_key_oversized_rejected(self):
        """AES-128 key requests exceeding 64 bytes are rejected with HTTP 502."""
        raw_key_url = 'https://s1.examplecdn.com/keys/large.key'
        key_token = mint_cdn_hls_token(raw_key_url, token_type='s')

        fake_key_resp = mock.MagicMock()
        fake_key_resp.status_code = 200
        fake_key_resp.url = raw_key_url
        fake_key_resp.headers = {'Content-Type': 'text/plain', 'Content-Length': '65'}
        fake_key_resp.iter_content.return_value = [b'a' * 65]

        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_key_resp):
            resp = self.client.get(f'/px/hls/s/{key_token}.key')
            self.assertEqual(resp.status_code, 502)

    def test_video_segment_masked_mime_types(self):
        """Upstream CDNs masking .ts files as image/* (png, jpeg, webp, gif, bmp), video/mpeg, application/mp2t are accepted."""
        raw_ts_url = 'https://s1.examplecdn.com/video/chunk_001.ts'
        seg_token = mint_cdn_hls_token(raw_ts_url, token_type='s')

        test_mimes = [
            'image/png',
            'image/jpeg',
            'image/webp',
            'image/gif',
            'image/bmp',
            'video/mpeg',
            'application/mp2t',
            'application/octet-stream',
        ]
        for mime in test_mimes:
            fake_resp = mock.MagicMock()
            fake_resp.status_code = 200
            fake_resp.url = raw_ts_url
            fake_resp.headers = {'Content-Type': mime, 'Content-Length': '188'}
            fake_resp.iter_content.return_value = [b'\x47' + b'\x00' * 187]

            with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
                 mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_resp):
                resp = self.client.get(f'/px/hls/s/{seg_token}.ts')
                self.assertEqual(resp.status_code, 200, f"Failed for mime {mime}")
                streamed = b''.join(resp.streaming_content)
                self.assertEqual(len(streamed), 188)

    def test_soft_404_detection_returns_404(self):
        """If first 256 bytes contain <!DOCTYPE html, <html, or 404 Not Found, return HTTP 404."""
        raw_ts_url = 'https://s1.examplecdn.com/video/chunk_404.ts'
        seg_token = mint_cdn_hls_token(raw_ts_url, token_type='s')

        payloads = [
            b'<!DOCTYPE html><html><body><h1>Error</h1></body></html>',
            b'<html><head><title>Gone</title></head></html>',
            b'The requested resource 404 Not Found on this server',
        ]

        for payload in payloads:
            fake_resp = mock.MagicMock()
            fake_resp.status_code = 200  # Upstream CDN returns 200 OK for soft-404
            fake_resp.url = raw_ts_url
            fake_resp.headers = {'Content-Type': 'application/octet-stream', 'Content-Length': str(len(payload))}
            fake_resp.iter_content.return_value = [payload]

            with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
                 mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_resp):
                resp = self.client.get(f'/px/hls/s/{seg_token}.ts')
                self.assertEqual(resp.status_code, 404, f"Failed to detect soft 404 for payload: {payload}")
                self.assertEqual(resp['Cache-Control'], 'no-store')

    def test_playlist_rewriting_iframe_and_multivariant(self):
        """#EXT-X-I-FRAME-STREAM-INF and multi-variant #EXT-X-STREAM-INF are properly rewritten to CDN proxy route."""
        source_url = 'https://cdn.upstream.com/master.m3u8'
        sample_master = (
            '#EXTM3U\n'
            '#EXT-X-VERSION:4\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=1280000,RESOLUTION=1280x720\n'
            '720p.m3u8\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=2560000,RESOLUTION=1920x1080\n'
            '1080p.m3u8\n'
            '#EXT-X-I-FRAME-STREAM-INF:BANDWIDTH=860000,URI="iframe_low.m3u8"\n'
            '#EXT-X-KEY:METHOD=AES-128,URI="enc.key"\n'
        )

        rewritten = _rewrite_cdn_hls_manifest(sample_master, source_url, cdn_base='https://cdn.meophim.com')
        self.assertIn('/px/hls/m/', rewritten)
        self.assertIn('/px/hls/s/', rewritten)
        self.assertIn('kind=k', rewritten)
        # Verify #EXT-X-I-FRAME-STREAM-INF URI is rewritten with /px/hls/m/
        for line in rewritten.splitlines():
            if line.startswith('#EXT-X-I-FRAME-STREAM-INF'):
                self.assertIn('URI="https://cdn.meophim.com/px/hls/m/', line)
            elif line.startswith('#EXT-X-KEY'):
                self.assertIn('URI="https://cdn.meophim.com/px/hls/s/', line)
                self.assertIn('kind=k', line)

    def test_resolve_node_stream_view_fallback_to_alternate_node(self):
        """When primary node fails or has no stream, fall back cleanly to alternate active server node."""
        movie = Movie.objects.create(name='Fallback Test Movie', slug='fallback-test-movie')
        primary_node = ServerNode.objects.create(
            name='Primary Failing Node',
            server_type='direct_hls',
            base_url='',  # Empty -> cannot resolve stream
            is_active=True,
            priority=1,
        )
        alt_node = ServerNode.objects.create(
            name='Alternate Active Node',
            server_type='direct_hls',
            base_url='https://backup.stream.com/{slug}/ep-{ep}.m3u8',
            is_active=True,
            priority=2,
        )

        # Episode associated with alt_node
        Episode.objects.create(
            movie=movie,
            server_node=alt_node,
            number=1,
            season=1,
            hls_url='https://backup.stream.com/fallback-test-movie/ep-1.m3u8',
            is_active=True,
        )

        resp = self.client.get(f'/api/v1/stream/resolve-node/{primary_node._id}/?slug=fallback-test-movie&ep=1')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['success'])
        from core.services.cdn_rewriter import verify_cdn_hls_token
        # Verify the playback_url wraps the alternate node's stream URL
        token = data['playback_url'].split('/px/hls/m/')[-1]
        self.assertEqual(verify_cdn_hls_token(token), 'https://backup.stream.com/fallback-test-movie/ep-1.m3u8')

    def test_segment_proxy_streams_chunks_directly_without_ram_buffering(self):
        """cdn_hls_segment_proxy streams upstream directly using StreamingHttpResponse with required headers."""
        raw_ts_url = 'https://s1.examplecdn.com/video/stream_test_001.ts'
        seg_token = mint_cdn_hls_token(raw_ts_url, token_type='s')

        chunk_1 = b'\x47' * 65536
        chunk_2 = b'\x47' * 1024
        total_len = len(chunk_1) + len(chunk_2)

        fake_resp = mock.MagicMock()
        fake_resp.status_code = 200
        fake_resp.url = raw_ts_url
        fake_resp.headers = {
            'Content-Type': 'video/mp2t',
            'Content-Length': str(total_len),
            'Accept-Ranges': 'bytes',
        }
        fake_resp.iter_content.return_value = [chunk_1, chunk_2]

        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_resp):
            resp = self.client.get(f'/px/hls/s/{seg_token}.ts')
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['Content-Type'], 'video/mp2t')
            self.assertEqual(resp['Accept-Ranges'], 'bytes')
            self.assertEqual(resp['Cache-Control'], 'public, max-age=86400, s-maxage=86400, immutable')
            self.assertEqual(resp['Content-Length'], str(total_len))

            # Consume the stream generator
            chunks_received = list(resp.streaming_content)
            self.assertEqual(len(chunks_received), 2)
            self.assertEqual(b''.join(chunks_received), chunk_1 + chunk_2)

            # Upstream resp must be closed upon stream completion
            fake_resp.close.assert_called_once()

    def test_segment_proxy_does_not_cache_ts_binary_blobs_in_redis(self):
        """Video segment bytes must NEVER be stored in redis cache."""
        raw_ts_url = 'https://s1.examplecdn.com/video/no_cache_test_002.ts'
        seg_token = mint_cdn_hls_token(raw_ts_url, token_type='s')
        chunk = b'\x47' * 188

        fake_resp = mock.MagicMock()
        fake_resp.status_code = 200
        fake_resp.url = raw_ts_url
        fake_resp.headers = {'Content-Type': 'video/mp2t', 'Content-Length': '188'}
        fake_resp.iter_content.return_value = [chunk]

        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_resp):
            resp = self.client.get(f'/px/hls/s/{seg_token}.ts')
            self.assertEqual(resp.status_code, 200)
            _ = b''.join(resp.streaming_content)

            # Verify no segment keys exist in cache
            seg_hash = hashlib.sha256(raw_ts_url.encode('utf-8')).hexdigest()[:32]
            self.assertIsNone(cache.get(f'cdn_hls_seg_{seg_hash}'))
            self.assertIsNone(cache.get(f'sf_seg_lock:{seg_hash}'))

    def test_server_node_profile_and_source_mode_propagation_through_token(self):
        """ServerNode.hls_ad_filter_profile & source_mode='proxy' propagate cleanly through /px/hls/m/."""
        from core.serializers import build_episode_servers_payload
        from core.services.cdn_rewriter import inspect_cdn_hls_token

        raw_m3u8 = 'https://cdn.example.com/vod/index.m3u8'
        nodes = [
            {
                '_id': 'node-ks',
                'name': 'Server KS',
                'code': 'server-ks',
                'server_type': 'direct_hls',
                'source_mode': 'proxy',
                'hls_ad_filter_profile': 'kkphim_strict',
                'priority': 1,
            },
            {
                '_id': 'node-none',
                'name': 'Server None',
                'code': 'server-none',
                'server_type': 'direct_hls',
                'source_mode': 'direct',
                'hls_ad_filter_profile': 'none',
                'priority': 2,
            },
        ]
        node_streams = {
            'node-ks': {'m3u8': [raw_m3u8]},
            'node-none': {'m3u8': [raw_m3u8]},
        }
        payload = build_episode_servers_payload([], [], active_nodes=nodes, node_streams=node_streams)
        self.assertEqual(len(payload), 2)

        ks_url = payload[0]['playback_url']
        self.assertIn('/px/hls/m/p/', ks_url)
        ks_tok = ks_url.split('/px/hls/m/p/', 1)[1].split('.m3u8', 1)[0]
        ks_data = inspect_cdn_hls_token(ks_tok)
        self.assertEqual(ks_data.get('p'), 'ks')
        self.assertEqual(ks_data.get('sm'), 'p')

        none_url = payload[1]['playback_url']
        self.assertIn('/px/hls/m/', none_url)
        self.assertNotIn('/px/hls/m/p/', none_url)
        none_tok = none_url.split('/px/hls/m/', 1)[1].split('.m3u8', 1)[0]
        none_data = inspect_cdn_hls_token(none_tok)
        self.assertEqual(none_data.get('p'), 'no')

        # Verify manifest proxy applies token profile 'none' (preserves convert/) vs 'kkphim_strict' (strips i999.ai)
        upstream_playlist = (
            '#EXTM3U\n'
            '#EXT-X-TARGETDURATION:4\n'
            '#EXTINF:4.0,\n'
            'https://cdn.example.com/vod/convert/seg_01.ts\n'
            '#EXT-X-DISCONTINUITY\n'
            '#EXTINF:4.0,\n'
            'https://i999.ai/convertv8/ad_01.ts\n'
            '#EXT-X-ENDLIST\n'
        )
        fake_resp = mock.MagicMock()
        fake_resp.status_code = 200
        fake_resp.url = raw_m3u8
        fake_resp.headers = {'Content-Type': 'application/vnd.apple.mpegurl'}
        fake_resp.iter_content.return_value = [upstream_playlist.encode('utf-8')]

        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_resp):
            resp_ks = self.client.get(ks_url)
            self.assertEqual(resp_ks.status_code, 200)
            body_ks = resp_ks.content.decode('utf-8')
            self.assertNotIn('i999.ai', body_ks)
            self.assertIn('/px/hls/s/', body_ks)

            fake_resp.iter_content.return_value = [upstream_playlist.encode('utf-8')]
            resp_none = self.client.get(none_url)
            self.assertEqual(resp_none.status_code, 200)
            body_none = resp_none.content.decode('utf-8')
            self.assertIn('https://cdn.example.com/vod/convert/seg_01.ts', body_none)
            self.assertIn('https://i999.ai/convertv8/ad_01.ts', body_none)

    def test_non_extm3u_html_upstream_rejected_and_not_cached(self):
        """Upstream HTTP 200 returning HTML error page instead of #EXTM3U returns 502 no-store and is never cached."""
        raw_m3u8 = 'https://cdn.example.com/vod/broken_html.m3u8'
        tok = mint_cdn_hls_token(raw_m3u8, token_type='m')

        html_resp = mock.MagicMock()
        html_resp.status_code = 200
        html_resp.url = raw_m3u8
        html_resp.headers = {'Content-Type': 'text/html'}
        html_resp.iter_content.return_value = [b'<html><body>Upstream Error</body></html>']

        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=html_resp):
            resp = self.client.get(f'/px/hls/m/{tok}.m3u8')
            self.assertEqual(resp.status_code, 502)
            self.assertEqual(resp['Cache-Control'], 'no-store')

    def test_strict_hls_referer_allows_apple_avplayer_and_smart_tv_with_valid_token(self):
        """Under ENFORCE_STRICT_HLS_REFERER=True, native Apple AVPlayer / Smart TV with valid signed token are allowed."""
        from django.test import override_settings

        raw_m3u8 = 'https://cdn.example.com/vod/tv_avplayer.m3u8'
        tok = mint_cdn_hls_token(raw_m3u8, token_type='m')
        valid_body = b'#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4.0,\nseg1.ts\n#EXT-X-ENDLIST\n'
        fake_resp = mock.MagicMock()
        fake_resp.status_code = 200
        fake_resp.url = raw_m3u8
        fake_resp.headers = {'Content-Type': 'application/vnd.apple.mpegurl'}
        fake_resp.iter_content.return_value = [valid_body]

        with override_settings(ENFORCE_STRICT_HLS_REFERER=True), \
             mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_resp):
            resp_ios = self.client.get(
                f'/px/hls/m/{tok}.m3u8',
                HTTP_USER_AGENT='AppleCoreMedia/1.0.0.21E236 (iPhone; U; CPU OS 17_4 like Mac OS X; en_us)',
            )
            self.assertEqual(resp_ios.status_code, 200)

            fake_resp.iter_content.return_value = [valid_body]
            resp_tv = self.client.get(
                f'/px/hls/m/{tok}.m3u8',
                HTTP_USER_AGENT='Mozilla/5.0 (SMART-TV; LINUX; Tizen 6.5) AppleWebKit/537.36',
            )
            self.assertEqual(resp_tv.status_code, 200)

            # Foreign Origin/Referer is STILL rejected even with AppleCoreMedia UA + valid token
            resp_evil = self.client.get(
                f'/px/hls/m/{tok}.m3u8',
                HTTP_USER_AGENT='AppleCoreMedia/1.0.0.21E236',
                HTTP_ORIGIN='https://evil-leecher.example',
            )
            self.assertEqual(resp_evil.status_code, 403)

