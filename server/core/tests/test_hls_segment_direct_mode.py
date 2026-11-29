import os
from unittest import mock

from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from rest_framework.test import APIClient

from core.middleware import PublicApiCacheControlMiddleware
from core.models import SystemSetting
from core.services.cdn_rewriter import (
    clear_cdn_settings_cache,
    get_cdn_hls_segment_mode,
    is_emergency_mode_enabled,
    mint_cdn_hls_token,
)
from core.views.cdn_proxy_views import _rewrite_cdn_hls_manifest
from core.write_serializers import AdminSystemSettingsWriteSerializer


class HybridHlsSegmentDirectModeTests(TestCase):
    def setUp(self):
        cache.clear()
        clear_cdn_settings_cache()
        self.client = APIClient()

    def tearDown(self):
        cache.clear()
        clear_cdn_settings_cache()

    def test_settings_precedence_for_segment_mode_and_emergency_mode(self):
        """Priority: SystemSetting -> env -> default ('direct' / False)."""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('CDN_HLS_SEGMENT_MODE', None)
            os.environ.pop('EMERGENCY_MODE', None)
            clear_cdn_settings_cache()
            self.assertEqual(get_cdn_hls_segment_mode(), 'direct')
            self.assertFalse(is_emergency_mode_enabled())

        with mock.patch.dict(
            os.environ,
            {'CDN_HLS_SEGMENT_MODE': 'proxy', 'EMERGENCY_MODE': 'true'},
            clear=False,
        ):
            clear_cdn_settings_cache()
            self.assertEqual(get_cdn_hls_segment_mode(), 'proxy')
            self.assertTrue(is_emergency_mode_enabled())

            # DB SystemSetting overrides env
            SystemSetting.objects.update_or_create(
                key='cdn_hls_segment_mode',
                defaults={'value': 'direct'},
            )
            SystemSetting.objects.update_or_create(
                key='emergency_mode',
                defaults={'value': 'false'},
            )
            cache.clear()
            clear_cdn_settings_cache()
            self.assertEqual(get_cdn_hls_segment_mode(), 'direct')
            self.assertFalse(is_emergency_mode_enabled())

    def test_rewrite_direct_mode_segments_and_map_direct_while_key_and_child_proxied_and_ads_stripped(self):
        """
        In default 'direct' mode:
        - Media segments (.ts, .m4s) & #EXT-X-MAP emit direct absolute upstream URLs.
        - Ads are filtered by clean_m3u8_manifest_text.
        - #EXT-X-KEY remains proxied via /px/hls/s/... with kind=k.
        - Child .m3u8 manifests remain proxied via /px/hls/m/....
        """
        source_url = 'https://video.upstream.example/hls/ep1/index.m3u8'
        media_playlist = (
            '#EXTM3U\n'
            '#EXT-X-VERSION:7\n'
            '#EXT-X-TARGETDURATION:6\n'
            '#EXT-X-KEY:METHOD=AES-128,URI="keys/enc.key"\n'
            '#EXT-X-MAP:URI="init/init.mp4"\n'
            '#EXTINF:4.000,\n'
            'seg_0001.ts\n'
            '#EXTINF:4.000,\n'
            'seg_0002.m4s\n'
            '#EXT-X-DISCONTINUITY\n'
            '#EXTINF:3.000,\n'
            'https://ads.badcdn.example/v7/adjump/ad_01.ts\n'
            '#EXT-X-DISCONTINUITY\n'
            '#EXTINF:4.000,\n'
            'seg_0003.ts\n'
            '#EXT-X-ENDLIST\n'
        )

        rewritten = _rewrite_cdn_hls_manifest(
            media_playlist,
            source_url,
            cdn_base='https://cdn.meophim.test',
            segment_mode='direct',
        )
        lines = rewritten.splitlines()

        # Media segments are direct absolute upstream URLs (not /px/hls/s/)
        self.assertIn('https://video.upstream.example/hls/ep1/seg_0001.ts', lines)
        self.assertIn('https://video.upstream.example/hls/ep1/seg_0002.m4s', lines)
        self.assertIn('https://video.upstream.example/hls/ep1/seg_0003.ts', lines)

        # Ad segment stripped
        self.assertNotIn('adjump', rewritten)
        self.assertNotIn('ad_01.ts', rewritten)

        # #EXT-X-MAP is direct absolute upstream URL
        map_lines = [ln for ln in lines if ln.startswith('#EXT-X-MAP')]
        self.assertEqual(len(map_lines), 1)
        self.assertIn('URI="https://video.upstream.example/hls/ep1/init/init.mp4"', map_lines[0])
        self.assertNotIn('/px/hls/s/', map_lines[0])

        # #EXT-X-KEY still goes through proxy with kind=k
        key_lines = [ln for ln in lines if ln.startswith('#EXT-X-KEY')]
        self.assertEqual(len(key_lines), 1)
        self.assertIn('URI="https://cdn.meophim.test/px/hls/s/', key_lines[0])
        self.assertIn('kind=k', key_lines[0])

        # Master playlist child .m3u8 still proxied through /px/hls/m/
        master_playlist = (
            '#EXTM3U\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720\n'
            '720p/index.m3u8\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=4000000,RESOLUTION=1920x1080\n'
            '1080p/index.m3u8\n'
        )
        rewritten_master = _rewrite_cdn_hls_manifest(
            master_playlist,
            'https://video.upstream.example/hls/master.m3u8',
            cdn_base='https://cdn.meophim.test',
            segment_mode='direct',
        )
        child_urls = [ln for ln in rewritten_master.splitlines() if ln and not ln.startswith('#')]
        self.assertEqual(len(child_urls), 2)
        for child_url in child_urls:
            self.assertTrue(child_url.startswith('https://cdn.meophim.test/px/hls/m/'))
            self.assertNotIn('/px/hls/m/p/', child_url)

    def test_rewrite_proxy_mode_proxies_segments_and_map(self):
        """In 'proxy' mode, segments and #EXT-X-MAP are rewritten to /px/hls/s/..."""
        source_url = 'https://video.upstream.example/hls/ep2/index.m3u8'
        media_playlist = (
            '#EXTM3U\n'
            '#EXT-X-VERSION:7\n'
            '#EXT-X-TARGETDURATION:6\n'
            '#EXT-X-MAP:URI="init.mp4"\n'
            '#EXTINF:4.000,\n'
            'chunk_01.ts\n'
            '#EXT-X-ENDLIST\n'
        )

        rewritten = _rewrite_cdn_hls_manifest(
            media_playlist,
            source_url,
            cdn_base='https://cdn.meophim.test',
            segment_mode='proxy',
        )
        lines = rewritten.splitlines()
        seg_lines = [ln for ln in lines if ln and not ln.startswith('#')]
        self.assertEqual(len(seg_lines), 1)
        self.assertTrue(seg_lines[0].startswith('https://cdn.meophim.test/px/hls/s/'))

        map_lines = [ln for ln in lines if ln.startswith('#EXT-X-MAP')]
        self.assertEqual(len(map_lines), 1)
        self.assertIn('URI="https://cdn.meophim.test/px/hls/s/', map_lines[0])

    def test_fallback_proxy_route_forces_proxy_mode_for_segments_and_child_manifests(self):
        """
        GET /px/hls/m/p/<token>.m3u8 (and without .m3u8) forces segment_mode='proxy' even when
        global mode is 'direct', and rewrites child manifests to /px/hls/m/p/...
        """
        media_url = 'https://video.upstream.example/hls/ep3/index.m3u8'
        media_token = mint_cdn_hls_token(media_url, token_type='m')
        media_body = (
            '#EXTM3U\n'
            '#EXT-X-TARGETDURATION:6\n'
            '#EXTINF:4.000,\n'
            'seg_01.ts\n'
            '#EXT-X-ENDLIST\n'
        )

        fake_media_resp = mock.MagicMock()
        fake_media_resp.status_code = 200
        fake_media_resp.url = media_url
        fake_media_resp.headers = {'Content-Type': 'application/vnd.apple.mpegurl'}
        fake_media_resp.iter_content.return_value = [media_body.encode('utf-8')]

        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_media_resp):
            # Default /px/hls/m/<token>.m3u8 -> direct mode
            resp_direct = self.client.get(f'/px/hls/m/{media_token}.m3u8')
            self.assertEqual(resp_direct.status_code, 200)
            body_direct = resp_direct.content.decode('utf-8')
            self.assertIn('https://video.upstream.example/hls/ep3/seg_01.ts', body_direct)
            self.assertNotIn('/px/hls/s/', body_direct)

            # Fallback /px/hls/m/p/<token>.m3u8 -> proxy mode
            fake_media_resp.iter_content.return_value = [media_body.encode('utf-8')]
            resp_proxy = self.client.get(f'/px/hls/m/p/{media_token}.m3u8')
            self.assertEqual(resp_proxy.status_code, 200)
            body_proxy = resp_proxy.content.decode('utf-8')
            self.assertIn('/px/hls/s/', body_proxy)
            self.assertNotIn('https://video.upstream.example/hls/ep3/seg_01.ts', body_proxy)

            # Fallback without .m3u8 suffix
            fake_media_resp.iter_content.return_value = [media_body.encode('utf-8')]
            resp_proxy_no_ext = self.client.get(f'/px/hls/m/p/{media_token}')
            self.assertEqual(resp_proxy_no_ext.status_code, 200)
            self.assertIn('/px/hls/s/', resp_proxy_no_ext.content.decode('utf-8'))

            # Query param ?seg=proxy on normal route
            fake_media_resp.iter_content.return_value = [media_body.encode('utf-8')]
            resp_qs_proxy = self.client.get(f'/px/hls/m/{media_token}.m3u8?seg=proxy')
            self.assertEqual(resp_qs_proxy.status_code, 200)
            self.assertIn('/px/hls/s/', resp_qs_proxy.content.decode('utf-8'))

        # Multi-variant master via /px/hls/m/p/<token>.m3u8 propagates /px/hls/m/p/ to child manifests
        master_url = 'https://video.upstream.example/hls/multi/master.m3u8'
        master_token = mint_cdn_hls_token(master_url, token_type='m')
        master_body = (
            '#EXTM3U\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=1200000\n'
            '720p.m3u8\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=2500000\n'
            '1080p.m3u8\n'
        )
        fake_master_resp = mock.MagicMock()
        fake_master_resp.status_code = 200
        fake_master_resp.url = master_url
        fake_master_resp.headers = {'Content-Type': 'application/vnd.apple.mpegurl'}
        fake_master_resp.iter_content.return_value = [master_body.encode('utf-8')]

        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_master_resp):
            resp_master = self.client.get(f'/px/hls/m/p/{master_token}.m3u8')
            self.assertEqual(resp_master.status_code, 200)
            child_lines = [
                ln for ln in resp_master.content.decode('utf-8').splitlines()
                if ln and not ln.startswith('#')
            ]
            self.assertEqual(len(child_lines), 2)
            for child in child_lines:
                self.assertIn('/px/hls/m/p/', child)

    def test_admin_cms_serializer_and_public_site_config_sync(self):
        """AdminSystemSettingsWriteSerializer validates cdn_hls_segment_mode & emergency_mode; public APIs expose them."""
        ser_ok = AdminSystemSettingsWriteSerializer(
            data={'cdn_hls_segment_mode': 'proxy', 'emergency_mode': True},
            user_role='superadmin',
        )
        self.assertTrue(ser_ok.is_valid(), ser_ok.errors)
        self.assertEqual(ser_ok.validated_data['cdn_hls_segment_mode'], 'proxy')
        self.assertEqual(ser_ok.validated_data['emergency_mode'], 'true')

        ser_bad = AdminSystemSettingsWriteSerializer(
            data={'cdn_hls_segment_mode': 'invalid_mode'},
            user_role='superadmin',
        )
        self.assertFalse(ser_bad.is_valid())

        SystemSetting.objects.update_or_create(key='cdn_hls_segment_mode', defaults={'value': 'proxy'})
        SystemSetting.objects.update_or_create(key='emergency_mode', defaults={'value': 'true'})
        cache.clear()
        clear_cdn_settings_cache()

        resp = self.client.get('/api/movies/site-config/')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get('cdn_hls_segment_mode'), 'proxy')
        self.assertTrue(data.get('emergency_mode'))


class PublicApiCacheControlMiddlewareTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.middleware = PublicApiCacheControlMiddleware(lambda req: HttpResponse('ok', status=200))

    def test_anonymous_public_get_apis_receive_public_cache_control_and_vary(self):
        public_paths = [
            '/api/movies/filter/',
            '/api/movies/home/',
            '/api/movies/curated/',
            '/api/movies/trending/',
            '/api/movies/taxonomy/',
            '/api/site-config/',
            '/api/v1/layout/placements/',
            '/api/movies/avengers-endgame/',
        ]
        for path in public_paths:
            req = self.factory.get(path)
            resp = self.middleware(req)
            self.assertEqual(
                resp.get('Cache-Control'),
                'public, s-maxage=60, stale-while-revalidate=300',
                f'Unexpected Cache-Control for {path}',
            )
            self.assertIn('Accept-Encoding', resp.get('Vary', ''))

    def test_authenticated_requests_receive_private_no_store(self):
        # Authorization header
        req_auth = self.factory.get('/api/movies/filter/', HTTP_AUTHORIZATION='Bearer fake-jwt-token')
        resp_auth = self.middleware(req_auth)
        self.assertEqual(resp_auth.get('Cache-Control'), 'private, no-store')

        # sessionid cookie
        req_sess = self.factory.get('/api/movies/avengers-endgame/')
        req_sess.COOKIES['sessionid'] = 'abc123session'
        resp_sess = self.middleware(req_sess)
        self.assertEqual(resp_sess.get('Cache-Control'), 'private, no-store')

    def test_excluded_paths_and_existing_private_responses_are_untouched(self):
        excluded_paths = [
            '/api/movies/telemetry/view/',
            '/api/movies/avengers-endgame/progress/',
            '/api/movies/avengers-endgame/report/',
            '/api/movies/avengers-endgame/comments/',
            '/api/users/profile/',
            '/api/admin/dashboard/',
            '/api/admin-suite/settings/',
            '/api/mralex/panel/',
        ]
        for path in excluded_paths:
            req = self.factory.get(path)
            resp = self.middleware(req)
            self.assertIsNone(resp.get('Cache-Control'), f'Should not cache {path}')

        # Existing no-store/private response is preserved
        def _private_view(_req):
            r = HttpResponse('secret', status=200)
            r['Cache-Control'] = 'private, no-store'
            return r

        mw_private = PublicApiCacheControlMiddleware(_private_view)
        resp_priv = mw_private(self.factory.get('/api/site-config/'))
        self.assertEqual(resp_priv.get('Cache-Control'), 'private, no-store')
