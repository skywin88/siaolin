"""
Layer 3 Hardening Verification Suite:
1. Nginx Directory/File Hardening checks (`nginx/site.conf.template`, `deploy/nginx_meophim.conf`).
2. Django HLS Stream Origin / Referer Guard (`_is_allowed_hls_request_origin` & `ENFORCE_STRICT_HLS_REFERER`).
3. Django HLS Anti-Bulk-Download Burst Rate Limiter (`_check_hls_burst_rate_limit` -> HTTP 429, fail-open on cache error).
4. Same-origin normal browser manifest & segment playback (`200` OK) on `/px/hls/...` and `/api/v1/stream/...`.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.services.cdn_rewriter import clear_cdn_settings_cache, mint_cdn_hls_token
from core.services.security import encrypt_stream_token


class Layer3NginxHardeningConfigTests(TestCase):
    def test_nginx_configs_have_autoindex_off_and_sensitive_file_blocks(self):
        repo_root = Path(__file__).resolve().parents[3]
        for rel_path in ('nginx/site.conf.template', 'deploy/nginx_meophim.conf'):
            conf_path = repo_root / rel_path
            self.assertTrue(conf_path.exists(), f"Missing Nginx config: {rel_path}")
            text = conf_path.read_text(encoding='utf-8')

            self.assertIn('autoindex off;', text, f"{rel_path} must explicitly set autoindex off;")
            self.assertIn(r'location ~ /\.(?!well-known)', text, f"{rel_path} must block dotfiles except .well-known")
            self.assertIn(
                r'\.(map|sqlite3|db|sql|gz|env|git|py|pyc|sh|ini|log|bak|ts|tsx|yml|yaml|lock)$',
                text,
                f"{rel_path} must block source maps & sensitive/source file extensions",
            )
            self.assertIn(
                r'(package\.json|package-lock\.json|yarn\.lock|tsconfig\.json|next\.config\.js|ecosystem\.config\.js|docker-compose\.yml|README\.md)$',
                text,
                f"{rel_path} must block exact sensitive filenames",
            )
            # Ensure HLS .ts stream routes appear before the .ts extension deny regex
            stream_idx = text.find('location ~ ^/(px|api/v1/stream|static/hls)/')
            if stream_idx == -1:
                stream_idx = text.find('location ~ ^/(api/v1/stream|static/hls)/')
            ext_deny_idx = text.rfind(r'\.(map|sqlite3|db|sql|gz|env|git|py|pyc|sh|ini|log|bak|ts|tsx|yml|yaml|lock)$')
            self.assertNotEqual(stream_idx, -1, f"{rel_path} missing HLS stream proxy location")
            self.assertGreater(
                ext_deny_idx,
                stream_idx,
                f"{rel_path} must place .ts extension deny rule after HLS stream routes so .ts segments work",
            )


class Layer3HlsStreamOriginAndBurstLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        clear_cdn_settings_cache()
        self.client = APIClient()
        self.manifest_url = 'https://s1.examplecdn.com/vod/master.m3u8'
        self.segment_url = 'https://s1.examplecdn.com/vod/seg001.ts'
        self.manifest_token = mint_cdn_hls_token(self.manifest_url, token_type='m')
        self.segment_token = mint_cdn_hls_token(self.segment_url, token_type='s')

    def _mock_manifest_resp(self):
        body = (
            b"#EXTM3U\n"
            b"#EXT-X-VERSION:3\n"
            b"#EXT-X-TARGETDURATION:6\n"
            b"#EXTINF:6.0,\n"
            b"seg001.ts\n"
            b"#EXT-X-ENDLIST\n"
        )
        resp = mock.MagicMock()
        resp.status_code = 200
        resp.url = self.manifest_url
        resp.headers = {'Content-Type': 'application/vnd.apple.mpegurl', 'Content-Length': str(len(body))}
        resp.content = body
        resp.iter_content.return_value = [body]
        return resp

    def _mock_segment_resp(self):
        payload = b'\x47\x40\x11\x10' + b'\x00' * 184
        resp = mock.MagicMock()
        resp.status_code = 200
        resp.url = self.segment_url
        resp.headers = {'Content-Type': 'video/mp2t', 'Content-Length': str(len(payload))}
        resp.iter_content.return_value = [payload]
        return resp

    def test_foreign_origin_and_referer_rejected_with_403(self):
        foreign_origins = [
            'https://evil-leecher.example',
            'https://evil-meophim.net',
            'null',
        ]
        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch') as mock_fetch:
            for bad_origin in foreign_origins:
                resp_m = self.client.get(
                    f'/px/hls/m/{self.manifest_token}.m3u8',
                    HTTP_ORIGIN=bad_origin,
                )
                self.assertEqual(resp_m.status_code, 403, f"Expected 403 for manifest Origin={bad_origin}")

                resp_s = self.client.get(
                    f'/px/hls/s/{self.segment_token}.ts',
                    HTTP_ORIGIN=bad_origin,
                )
                self.assertEqual(resp_s.status_code, 403, f"Expected 403 for segment Origin={bad_origin}")

            for bad_ref in (
                'https://pirate-site.com/watch/123',
                'https://fake-testserver.evil/player',
            ):
                resp_m = self.client.get(
                    f'/px/hls/m/{self.manifest_token}.m3u8',
                    HTTP_REFERER=bad_ref,
                )
                self.assertEqual(resp_m.status_code, 403, f"Expected 403 for manifest Referer={bad_ref}")

                resp_s = self.client.get(
                    f'/px/hls/s/{self.segment_token}.ts',
                    HTTP_REFERER=bad_ref,
                )
                self.assertEqual(resp_s.status_code, 403, f"Expected 403 for segment Referer={bad_ref}")

            mock_fetch.assert_not_called()

    @override_settings(
        ENFORCE_STRICT_HLS_REFERER=True,
        ALLOWED_HOSTS=['testserver', 'meophim.net'],
        CORS_ALLOWED_ORIGINS=['https://meophim.net'],
        CSRF_TRUSTED_ORIGINS=['https://meophim.net'],
    )
    def test_strict_no_referer_mode_blocks_scrapers_allows_same_origin(self):
        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch') as mock_fetch:
            mock_fetch.side_effect = [
                self._mock_manifest_resp(),
                self._mock_segment_resp(),
                self._mock_manifest_resp(),
            ]

            # Bare scraper request (no Origin, no Referer) -> 403
            bare_m = self.client.get(
                f'/px/hls/m/{self.manifest_token}.m3u8',
                HTTP_USER_AGENT='curl/8.4.0',
            )
            self.assertEqual(bare_m.status_code, 403)

            bare_s = self.client.get(
                f'/px/hls/s/{self.segment_token}.ts',
                HTTP_USER_AGENT='Wget/1.21',
            )
            self.assertEqual(bare_s.status_code, 403)

            # Same-origin browser requests -> 200
            ok_m = self.client.get(
                f'/px/hls/m/{self.manifest_token}.m3u8',
                HTTP_ORIGIN='https://meophim.net',
                HTTP_REFERER='https://meophim.net/watch/test-movie',
            )
            self.assertEqual(ok_m.status_code, 200)

            ok_s = self.client.get(
                f'/px/hls/s/{self.segment_token}.ts',
                HTTP_REFERER='http://testserver/watch/test-movie',
            )
            self.assertEqual(ok_s.status_code, 200)
            self.assertEqual(len(b''.join(ok_s.streaming_content)), 188)

            # Privacy-stripped browser sending Sec-Fetch-Site: same-origin -> 200
            ok_sec_fetch = self.client.get(
                f'/px/hls/m/{self.manifest_token}.m3u8',
                HTTP_SEC_FETCH_SITE='same-origin',
            )
            self.assertEqual(ok_sec_fetch.status_code, 200)

        # Also verify env toggle works when settings is untouched
        with override_settings(ENFORCE_STRICT_HLS_REFERER=False):
            with mock.patch.dict(os.environ, {'ENFORCE_STRICT_HLS_REFERER': 'true'}, clear=False), \
                 mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
                 mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch') as mock_fetch_env:
                # Re-use _INITIAL check: env overrides when setting wasn't changed from default
                bare_env = self.client.get(f'/px/hls/m/{self.manifest_token}.m3u8')
                self.assertEqual(bare_env.status_code, 403)
                mock_fetch_env.assert_not_called()

    @override_settings(
        HLS_MANIFEST_RATE_LIMIT_PER_10S=3,
        HLS_SEGMENT_RATE_LIMIT_PER_10S=4,
    )
    def test_burst_rate_limiter_returns_429_and_fails_open_if_cache_down(self):
        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', side_effect=lambda *a, **kw: self._mock_segment_resp()):
            for idx in range(4):
                resp = self.client.get(
                    f'/px/hls/s/{self.segment_token}.ts',
                    HTTP_ORIGIN='http://testserver',
                )
                self.assertEqual(resp.status_code, 200, f"Segment request {idx + 1}/4 should pass")
                _ = b''.join(resp.streaming_content)

            blocked = self.client.get(
                f'/px/hls/s/{self.segment_token}.ts',
                HTTP_ORIGIN='http://testserver',
            )
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked['Cache-Control'], 'no-store')
            self.assertIn('Retry-After', blocked)

        # Manifest rate limit check (threshold = 3)
        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', side_effect=lambda *a, **kw: self._mock_manifest_resp()):
            for idx in range(3):
                resp = self.client.get(
                    f'/px/hls/m/{self.manifest_token}.m3u8',
                    HTTP_ORIGIN='http://testserver',
                )
                self.assertEqual(resp.status_code, 200, f"Manifest request {idx + 1}/3 should pass")

            blocked_m = self.client.get(
                f'/px/hls/m/{self.manifest_token}.m3u8',
                HTTP_ORIGIN='http://testserver',
            )
            self.assertEqual(blocked_m.status_code, 429)

        # Cache failure must fail open (allow playback instead of 500 or false 429)
        broken_cache = mock.MagicMock()
        broken_cache.add.side_effect = RuntimeError('Redis down')
        broken_cache.get.side_effect = RuntimeError('Redis down')
        broken_cache.incr.side_effect = RuntimeError('Redis down')
        with mock.patch('core.views.cdn_proxy_views.cache', broken_cache), \
             mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=self._mock_segment_resp()):
            failopen_resp = self.client.get(
                f'/px/hls/s/{self.segment_token}.ts',
                HTTP_ORIGIN='http://testserver',
            )
            self.assertEqual(failopen_resp.status_code, 200)
            _ = b''.join(failopen_resp.streaming_content)

    @override_settings(
        ENABLE_BACKEND_STREAM_PROXY=True,
        HLS_MANIFEST_RATE_LIMIT_PER_10S=2,
        HLS_SEGMENT_RATE_LIMIT_PER_10S=2,
    )
    def test_v1_stream_proxy_also_enforces_burst_rate_limit(self):
        tok_m = encrypt_stream_token({'u': self.manifest_url, 'ip': '127.0.0.1'})
        tok_s = encrypt_stream_token({'u': self.segment_url, 'ip': '127.0.0.1', 'ps': 1})

        with mock.patch('core.views.stream_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.stream_views._v1_fetch_with_ssrf_redirects') as mock_v1_fetch:
            mock_v1_fetch.side_effect = [
                (self._mock_manifest_resp(), self.manifest_url),
                (self._mock_manifest_resp(), self.manifest_url),
                (self._mock_segment_resp(), self.segment_url),
                (self._mock_segment_resp(), self.segment_url),
            ]
            for _ in range(2):
                r_m = self.client.get(f'/api/v1/stream/m/{tok_m}.m3u8', HTTP_REFERER='http://testserver/watch')
                self.assertEqual(r_m.status_code, 200)
            self.assertEqual(
                self.client.get(f'/api/v1/stream/m/{tok_m}.m3u8', HTTP_REFERER='http://testserver/watch').status_code,
                429,
            )

            for _ in range(2):
                r_s = self.client.get(f'/api/v1/stream/s/{tok_s}.ts', HTTP_REFERER='http://testserver/watch')
                self.assertEqual(r_s.status_code, 200)
                _ = b''.join(r_s.streaming_content)
            self.assertEqual(
                self.client.get(f'/api/v1/stream/s/{tok_s}.ts', HTTP_REFERER='http://testserver/watch').status_code,
                429,
            )

    @override_settings(
        SITE_URL='https://watch.meophim.vip',
        CDN_PUBLIC_DOMAIN='https://cdn.meophim.vip',
    )
    def test_normal_browser_same_origin_manifest_and_segment_playback_succeeds(self):
        clear_cdn_settings_cache()
        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.get_cdn_hls_segment_mode', return_value='proxy'), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch') as mock_fetch:
            mock_fetch.side_effect = [
                self._mock_manifest_resp(),
                self._mock_segment_resp(),
            ]

            resp_m = self.client.get(
                f'/px/hls/m/{self.manifest_token}.m3u8',
                HTTP_ORIGIN='https://watch.meophim.vip',
                HTTP_REFERER='https://watch.meophim.vip/xem-phim/test',
            )
            self.assertEqual(resp_m.status_code, 200)
            self.assertEqual(resp_m['Content-Type'], 'application/vnd.apple.mpegurl')
            self.assertIn('/px/hls/s/', resp_m.content.decode('utf-8'))

            resp_s = self.client.get(
                f'/px/hls/s/{self.segment_token}.ts',
                HTTP_ORIGIN='https://cdn.meophim.vip',
                HTTP_REFERER='https://watch.meophim.vip/xem-phim/test',
            )
            self.assertEqual(resp_s.status_code, 200)
            self.assertEqual(resp_s['Content-Type'], 'video/mp2t')
            self.assertEqual(len(b''.join(resp_s.streaming_content)), 188)
