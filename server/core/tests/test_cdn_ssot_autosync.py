"""
Comprehensive Backend Verification Suite for:
1. Dynamic Single CDN Rewriter & Whitelisted Image / Deterministic HLS Proxies (`/px/i/...`, `/px/hls/...`)
2. 100% Admin <-> Frontend Server SSOT & 2-Tier Audio Separation (Zero `Server #2 EMBED`, Zero `MeoPhim VIP #1`)
3. Smart Upsert on `(movie, server_node, audio_type, season, slug)` & Legacy `nguonc.com` Scrubbing
4. 2-Stream Continuous Auto-Sync (`auto_sync_fast_feed_task`, `auto_sync_ongoing_sweep_task`, mutex lock, `CrawlLog`, Next.js revalidation)
"""

from __future__ import annotations

import base64
import json
import os
import time
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.cache_keys import invalidate_site_settings_caches
from core.models import (
    CrawlLog,
    Episode,
    EpisodeServer,
    HeroBannerItem,
    Movie,
    ServerNode,
    SystemSetting,
)
from core.serializers import (
    MovieCardSerializer,
    MovieDetailSerializer,
    build_episode_servers_payload,
    get_active_server_nodes_config,
)
from core.services.cdn_rewriter import (
    _clean_cdn_base,
    build_cdn_hls_manifest_url,
    build_cdn_hls_segment_url,
    clear_cdn_settings_cache,
    get_cdn_base_url,
    mint_cdn_hls_token,
    normalize_audio_type,
    rewrite_image_to_cdn,
    verify_cdn_hls_token,
)
from core.services.kkphim_sync_service import sync_movie_payload
from core.services.revalidation_service import trigger_nextjs_revalidation
from core.tasks import (
    acquire_crawler_mutex,
    auto_sync_fast_feed_task,
    auto_sync_ongoing_sweep_task,
)


class DynamicCdnRewriterAndProxyTests(TestCase):
    def setUp(self):
        cache.clear()
        clear_cdn_settings_cache()
        self.client = APIClient()
        SystemSetting.objects.filter(
            key__in=['cdn_base_url', 'cdn_proxy_images', 'cdn_proxy_hls', 'cdn_allowed_image_domains']
        ).delete()

    def test_cdn_base_url_resolution_and_placeholder_ignore(self):
        with mock.patch.dict(os.environ, {'NEXT_PUBLIC_CDN_URL': '', 'CDN_PUBLIC_DOMAIN': 'https://cdn.yourdomain.com'}, clear=False):
            invalidate_site_settings_caches()
            self.assertEqual(get_cdn_base_url(), '')

        with mock.patch.dict(os.environ, {'NEXT_PUBLIC_CDN_URL': 'https://cdn.meophim.com/'}, clear=False):
            invalidate_site_settings_caches()
            self.assertEqual(get_cdn_base_url(), 'https://cdn.meophim.com')

        # SystemSetting overrides env
        SystemSetting.objects.create(key='cdn_base_url', value='https://edge.meophim.net/')
        invalidate_site_settings_caches()
        self.assertEqual(get_cdn_base_url(), 'https://edge.meophim.net')

        # Strict origin validation in _clean_cdn_base rejects malicious/invalid values
        for bad in (
            'javascript:alert(1)',
            'https://cdn.meophim.com/path',
            'https://cdn.meophim.com"><script>',
            'https://user:pass@cdn.meophim.com',
            'https://cdn.meophim.com\r\nX-Injected: 1',
        ):
            self.assertEqual(_clean_cdn_base(bad), '', f"Should reject invalid cdn_base_url: {bad!r}")

        # ophim1.com / img.ophim1.com proxy cleanly via /px/i/w/<b64> without o1 host collision
        with mock.patch.dict(os.environ, {'NEXT_PUBLIC_CDN_URL': 'https://cdn.meophim.com'}, clear=False):
            SystemSetting.objects.filter(key='cdn_base_url').delete()
            invalidate_site_settings_caches()
            r_ophim1 = rewrite_image_to_cdn('https://ophim1.com/uploads/movies/a.jpg')
            self.assertTrue(r_ophim1.startswith('https://cdn.meophim.com/px/i/w/'))
            self.assertNotIn('/px/i/o1/', r_ophim1)

    def test_image_rewriting_zero_external_domain_leak(self):
        with mock.patch.dict(os.environ, {'NEXT_PUBLIC_CDN_URL': 'https://cdn.meophim.com'}, clear=False):
            invalidate_site_settings_caches()

            # Alias hosts
            r1 = rewrite_image_to_cdn('https://phimimg.com/upload/vod/2026/poster.webp')
            self.assertEqual(r1, 'https://cdn.meophim.com/px/i/p1/upload/vod/2026/poster.webp')
            self.assertNotIn('phimimg.com', r1)

            r2 = rewrite_image_to_cdn('https://image.tmdb.org/t/p/w500/abc.jpg')
            self.assertEqual(r2, 'https://cdn.meophim.com/px/i/t1/t/p/w500/abc.jpg')
            self.assertNotIn('image.tmdb.org', r2)

            r3 = rewrite_image_to_cdn('https://img.nguonc.com/films/poster.jpg')
            self.assertEqual(r3, 'https://cdn.meophim.com/px/i/n1/films/poster.jpg')
            self.assertNotIn('nguonc.com', r3)

            r4 = rewrite_image_to_cdn('https://cdn2.tuoitre.vn/thumb/pic.jpg')
            self.assertEqual(r4, 'https://cdn.meophim.com/px/i/c2/thumb/pic.jpg')
            self.assertNotIn('tuoitre.vn', r4)

            # Relative upload path
            r5 = rewrite_image_to_cdn('upload/vod/2026/a.jpg')
            self.assertEqual(r5, 'https://cdn.meophim.com/px/i/p1/upload/vod/2026/a.jpg')

            # Local /media/ asset
            r6 = rewrite_image_to_cdn('/media/posters/hero.webp')
            self.assertEqual(r6, 'https://cdn.meophim.com/media/posters/hero.webp')

            # Whitelisted non-alias domain -> /px/i/w/<b64>
            r7 = rewrite_image_to_cdn('https://ophim17.cc/uploads/poster.jpg')
            self.assertTrue(r7.startswith('https://cdn.meophim.com/px/i/w/'))
            self.assertNotIn('ophim17.cc', r7)

            # Local dev fallback when CDN unset -> clean relative /px/...
            with mock.patch.dict(os.environ, {'NEXT_PUBLIC_CDN_URL': '', 'CDN_PUBLIC_DOMAIN': ''}, clear=False):
                invalidate_site_settings_caches()
                r_dev = rewrite_image_to_cdn('https://phimimg.com/upload/a.jpg')
                self.assertEqual(r_dev, '/px/i/p1/upload/a.jpg')

    def test_deterministic_hls_token_and_bucket_validity(self):
        raw_m3u8 = 'https://s1.examplecdn.com/hls/ep1/index.m3u8'
        t1 = mint_cdn_hls_token(raw_m3u8)
        t2 = mint_cdn_hls_token(raw_m3u8)
        self.assertEqual(t1, t2)
        self.assertEqual(verify_cdn_hls_token(t1), raw_m3u8)

        # Previous 6h bucket (b - 1) is accepted (up to 12h validity)
        cur_b = int(time.time() // 21600)
        prev_tok = mint_cdn_hls_token(raw_m3u8, bucket=cur_b - 1)
        self.assertEqual(verify_cdn_hls_token(prev_tok), raw_m3u8)

        # Expired bucket (b - 2) is rejected
        expired_tok = mint_cdn_hls_token(raw_m3u8, bucket=cur_b - 2)
        self.assertIsNone(verify_cdn_hls_token(expired_tok))

        # Tampered token is rejected
        tampered = t1[:-2] + ('AA' if not t1.endswith('AA') else 'BB')
        self.assertIsNone(verify_cdn_hls_token(tampered))

        # Manifest & segment URL format
        m_url = build_cdn_hls_manifest_url(raw_m3u8)
        s_url = build_cdn_hls_segment_url('https://s1.examplecdn.com/hls/ep1/seg001.ts')
        self.assertTrue(m_url.endswith('.m3u8'))
        self.assertIn('/px/hls/m/', m_url)
        self.assertTrue(s_url.endswith('.ts'))
        self.assertIn('/px/hls/s/', s_url)

    def test_image_proxy_whitelist_ssrf_and_svg_rejection(self):
        # 1. Unknown alias -> 403
        resp_unknown = self.client.get('/px/i/evil/secret.png')
        self.assertEqual(resp_unknown.status_code, 403)

        # 2. Non-whitelisted domain via /px/i/w/<b64> -> 403
        evil_b64 = base64.urlsafe_b64encode(b'https://evil-tracker.example.net/x.png').decode('ascii').rstrip('=')
        resp_evil = self.client.get(f'/px/i/w/{evil_b64}')
        self.assertEqual(resp_evil.status_code, 403)

        # 3. Localhost / SSRF attempt via /px/i/w/<b64> -> 403
        ssrf_b64 = base64.urlsafe_b64encode(b'http://127.0.0.1:8000/admin').decode('ascii').rstrip('=')
        resp_ssrf = self.client.get(f'/px/i/w/{ssrf_b64}')
        self.assertEqual(resp_ssrf.status_code, 403)

        # 4. SVG extension on whitelisted alias -> 403
        resp_svg_ext = self.client.get('/px/i/p1/upload/xss.svg')
        self.assertEqual(resp_svg_ext.status_code, 403)

        # 5. SVG content-type disguised as .png -> 403
        fake_svg_resp = mock.MagicMock()
        fake_svg_resp.status_code = 200
        fake_svg_resp.headers = {'Content-Type': 'image/svg+xml'}
        fake_svg_resp.iter_content.return_value = [b'<svg onload=alert(1)></svg>']

        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_svg_resp):
            resp_svg_ct = self.client.get('/px/i/p1/upload/disguised.png')
            self.assertEqual(resp_svg_ct.status_code, 403)

        # 6. Valid whitelisted image -> 200 with immutable cache & CORS
        fake_ok_resp = mock.MagicMock()
        fake_ok_resp.status_code = 200
        fake_ok_resp.headers = {'Content-Type': 'image/webp', 'Content-Length': '12'}
        fake_ok_resp.iter_content.return_value = [b'RIFF\x00\x00\x00\x00WEBP']

        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_ok_resp):
            resp_ok = self.client.get('/px/i/p1/upload/poster.webp')
            self.assertEqual(resp_ok.status_code, 200)
            self.assertEqual(resp_ok['Access-Control-Allow-Origin'], '*')
            self.assertIn('immutable', resp_ok['Cache-Control'])

    def test_hls_manifest_and_segment_proxy_rewrite_and_ssrf_guard(self):
        # 1. Invalid token -> 403
        self.assertEqual(self.client.get('/px/hls/m/badtoken.m3u8').status_code, 403)
        self.assertEqual(self.client.get('/px/hls/s/badtoken.ts').status_code, 403)

        # 2. SSRF URL inside valid token -> 403
        ssrf_tok = mint_cdn_hls_token('http://169.254.169.254/latest/meta-data/')
        self.assertEqual(self.client.get(f'/px/hls/m/{ssrf_tok}.m3u8').status_code, 403)

        # 3. Valid manifest -> cleans ads, strips provider comment, rewrites key/segments to /px/hls/s/
        upstream_m3u8 = (
            "#EXTM3U\n"
            "#EXT-X-VERSION:3\n"
            "# Generated by phimapi kkphim\n"
            "#EXT-X-TARGETDURATION:6\n"
            '#EXT-X-KEY:METHOD=AES-128,URI="enc.key"\n'
            "#EXTINF:6.0,\n"
            "seg001.ts\n"
            "#EXTINF:6.0,\n"
            "seg002.ts\n"
            "#EXT-X-ENDLIST\n"
        )
        fake_manifest_resp = mock.MagicMock()
        fake_manifest_resp.status_code = 200
        fake_manifest_resp.url = 'https://s1.examplecdn.com/vod/index.m3u8'
        fake_manifest_resp.content = upstream_m3u8.encode('utf-8')
        fake_manifest_resp.iter_content.return_value = [upstream_m3u8.encode('utf-8')]

        valid_tok = mint_cdn_hls_token('https://s1.examplecdn.com/vod/index.m3u8')
        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_manifest_resp):
            resp = self.client.get(f'/px/hls/m/{valid_tok}.m3u8')
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['Content-Type'], 'application/vnd.apple.mpegurl')
            self.assertEqual(resp['Access-Control-Allow-Origin'], '*')
            body = resp.content.decode('utf-8')
            self.assertNotIn('phimapi', body.lower())
            self.assertNotIn('kkphim', body.lower())
            self.assertNotIn('s1.examplecdn.com', body)
            self.assertIn('/px/hls/s/', body)

        # 4. Valid segment streaming with Range header -> 206 Partial Content (cacheable by Nginx, sandboxed)
        fake_seg_resp = mock.MagicMock()
        fake_seg_resp.status_code = 206
        fake_seg_resp.url = 'https://s1.examplecdn.com/vod/seg001.ts'
        fake_seg_resp.headers = {
            'Content-Type': 'video/mp2t',
            'Content-Length': '8',
            'Content-Range': 'bytes 0-7/100',
        }
        fake_seg_resp.iter_content.return_value = [b'\x47\x40\x11\x10\x00\x00\x00\x00']

        seg_tok = mint_cdn_hls_token('https://s1.examplecdn.com/vod/seg001.ts', token_type='s')
        # Purpose binding: segment token rejected on manifest proxy; manifest token rejected on segment proxy
        self.assertEqual(self.client.get(f'/px/hls/m/{seg_tok}.m3u8').status_code, 403)
        self.assertEqual(self.client.get(f'/px/hls/s/{valid_tok}.ts').status_code, 403)

        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_seg_resp):
            seg_resp = self.client.get(f'/px/hls/s/{seg_tok}.ts', HTTP_RANGE='bytes=0-7')
            self.assertEqual(seg_resp.status_code, 206)
            self.assertEqual(seg_resp['Access-Control-Allow-Origin'], '*')
            self.assertNotIn('X-Accel-Buffering', seg_resp)
            self.assertEqual(seg_resp['X-Content-Type-Options'], 'nosniff')
            self.assertIn('sandbox', seg_resp['Content-Security-Policy'])
            self.assertIn('immutable', seg_resp['Cache-Control'])
            streamed = b''.join(seg_resp.streaming_content)
            self.assertEqual(len(streamed), 8)

        # 5. Segment integrity: text/html soft-404 upstream on /px/hls/s/ rejected with HTTP 502 & no-store
        fake_xss_seg = mock.MagicMock()
        fake_xss_seg.status_code = 200
        fake_xss_seg.url = 'https://s1.examplecdn.com/vod/evil.html'
        fake_xss_seg.headers = {'Content-Type': 'text/html; charset=utf-8', 'Content-Length': '25'}
        fake_xss_seg.iter_content.return_value = [b'<script>alert(1)</script>']
        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_xss_seg):
            xss_resp = self.client.get(f'/px/hls/s/{seg_tok}.ts')
            self.assertEqual(xss_resp.status_code, 502)
            self.assertEqual(xss_resp['Cache-Control'], 'no-store')


class StrictAdminServerSSOTAndAudioSeparationTests(TestCase):
    def setUp(self):
        cache.clear()
        ServerNode.objects.all().delete()
        Episode.objects.all().delete()
        EpisodeServer.objects.all().delete()
        Movie.objects.all().delete()
        self.client = APIClient()

    def test_normalize_audio_type_never_returns_meophim_vip(self):
        self.assertEqual(normalize_audio_type('#Hà Nội (Vietsub)'), ('Vietsub', 1))
        self.assertEqual(normalize_audio_type('#Hà Nội'), ('Vietsub', 1))
        self.assertEqual(normalize_audio_type('#Đà Nẵng'), ('Vietsub', 1))
        self.assertEqual(normalize_audio_type('Server 1'), ('Vietsub', 1))
        self.assertEqual(normalize_audio_type('MeoPhim VIP #1'), ('Vietsub', 1))
        self.assertEqual(normalize_audio_type(''), ('Vietsub', 1))
        self.assertEqual(normalize_audio_type('#Hà Nội (Thuyết Minh)'), ('Thuyết Minh', 2))
        self.assertEqual(normalize_audio_type('#Hà Nội (Lồng Tiếng)'), ('Lồng Tiếng', 3))
        self.assertEqual(normalize_audio_type('Server #1 (Dub)'), ('Lồng Tiếng', 3))

    def test_strict_single_active_server_ssot_zero_embed_synthesis(self):
        node1 = ServerNode.objects.create(
            name='Server 1',
            code='server-1',
            server_type='direct_hls',
            display_badge='VIP',
            base_url='https://phimapi.com',
            priority=1,
            is_active=True,
            status='online',
        )
        movie = Movie.objects.create(
            name='Phim SSOT Test',
            slug='phim-ssot-test',
            type='series',
            poster_url='https://phimimg.com/upload/poster.jpg',
            is_published=True,
        )
        ep_srv_vs = EpisodeServer.objects.create(
            movie=movie,
            server_node=node1,
            audio_type='Vietsub',
            server_name='#Hà Nội',
            priority=1,
        )
        ep_srv_lt = EpisodeServer.objects.create(
            movie=movie,
            server_node=node1,
            audio_type='Lồng Tiếng',
            server_name='#Hà Nội (Lồng Tiếng)',
            priority=3,
        )
        Episode.objects.create(
            movie=movie,
            server=ep_srv_vs,
            server_node=node1,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            server_name='#Hà Nội',
            raw_m3u8_url='https://s1.examplecdn.com/vs1.m3u8',
            embed_url='https://player.example.com/embed/1',
            is_active=True,
        )
        Episode.objects.create(
            movie=movie,
            server=ep_srv_lt,
            server_node=node1,
            audio_type='Lồng Tiếng',
            season=1,
            number=1,
            slug='tap-1',
            server_name='#Hà Nội (Lồng Tiếng)',
            raw_m3u8_url='https://s1.examplecdn.com/lt1.m3u8',
            embed_url='https://player.example.com/embed/lt1',
            is_active=True,
        )

        resp = self.client.get('/api/movies/phim-ssot-test/')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        # Poster rewritten to Single CDN proxy (no phimimg.com leak)
        self.assertNotIn('phimimg.com', data['poster_url'])
        self.assertIn('/px/i/p1/', data['poster_url'])

        # Tier 1: ONLY 1 active ServerNode ('Server 1', badge 'VIP'), ZERO synthesized Server #2 EMBED!
        self.assertEqual(len(data['servers']), 1)
        s0 = data['servers'][0]
        self.assertEqual(s0['id'], str(node1._id))
        self.assertEqual(s0['name'], 'Server 1')
        self.assertEqual(s0['label'], 'Server 1')
        self.assertEqual(s0['display_badge'], 'VIP')
        self.assertEqual(s0['server_type'], 'direct_hls')

        # Tier 2: Strictly normalized audio tracks ('Vietsub' & 'Lồng Tiếng'), zero 'MeoPhim VIP #1'
        group_labels = [g['audio_type'] for g in data['server_groups']]
        self.assertEqual(group_labels, ['Vietsub', 'Lồng Tiếng'])
        for grp in data['server_groups']:
            self.assertNotIn('MeoPhim VIP', grp['label'])
            for ep in grp['episodes']:
                self.assertNotIn('link_embed', ep)
                self.assertEqual(len(ep['servers']), 1)
                self.assertEqual(ep['servers'][0]['name'], 'Server 1')
                self.assertEqual(ep['servers'][0]['label'], 'Server 1')
                self.assertEqual(ep['servers'][0]['audio_type'], grp['audio_type'])
                self.assertIn('/px/hls/m/', ep['servers'][0]['playback_url'])

        # Now Admin disables Server 1 -> API returns [] and ensure_server_1() MUST NOT re-enable it!
        node1.is_active = False
        node1.save(update_fields=['is_active'])
        cache.clear()

        ensured = ServerNode.ensure_server_1()
        self.assertEqual(ensured.pk, node1.pk)
        self.assertFalse(ensured.is_active)

        self.assertEqual(get_active_server_nodes_config(), [])
        self.assertEqual(
            build_episode_servers_payload(['https://s1.examplecdn.com/vs1.m3u8'], ['https://embed.test/1']),
            [],
        )

        resp_disabled = self.client.get('/api/movies/phim-ssot-test/')
        self.assertEqual(resp_disabled.status_code, 200)
        disabled_data = resp_disabled.json()
        self.assertEqual(disabled_data['servers'], [])
        self.assertEqual(disabled_data['server_groups'], [])
        self.assertEqual(disabled_data['episodes'], [])
        self.assertEqual(disabled_data['stream_status'], 'MISSING')
        self.assertEqual(disabled_data['hls_url'], '')
        self.assertEqual(disabled_data['playback_url'], '')

    def test_hero_banner_never_exposes_youtube_trailer_as_video_url(self):
        movie = Movie.objects.create(
            name='Phim Hero YouTube Test',
            slug='phim-hero-yt',
            poster_url='https://phimimg.com/upload/hero.jpg',
            backdrop_url='https://image.tmdb.org/t/p/original/hero.jpg',
            trailer_url='https://www.youtube.com/watch?v=dQw4w9WgXcQ',
            is_hero_eligible=True,
            is_published=True,
        )
        HeroBannerItem.objects.create(
            movie=movie,
            title='Hero Slide 1',
            is_active=True,
            order=1,
        )
        cache.clear()
        resp = self.client.get('/api/hero-banners/')
        self.assertEqual(resp.status_code, 200)
        items = resp.json().get('items', [])
        self.assertGreaterEqual(len(items), 1)
        slide = items[0]
        self.assertEqual(slide['video_url'], '')
        self.assertEqual(slide['preview_video_url'], '')
        self.assertEqual(slide['resolved_video_url'], '')
        self.assertNotIn('image.tmdb.org', slide['resolved_image_url'])


class SmartUpsertAndTwoStreamAutoSyncTests(TestCase):
    def setUp(self):
        cache.clear()
        ServerNode.objects.all().delete()
        Episode.objects.all().delete()
        EpisodeServer.objects.all().delete()
        Movie.objects.all().delete()
        CrawlLog.objects.all().delete()
        self.node1 = ServerNode.objects.create(
            name='Server 1',
            code='server-1',
            server_type='direct_hls',
            display_badge='VIP',
            base_url='https://phimapi.com',
            priority=1,
            is_active=True,
            status='online',
        )

    def test_smart_upsert_inserts_long_tieng_3_to_20_and_scrubs_nguonc(self):
        # Seed movie with legacy nguonc backdrop
        movie = Movie.objects.create(
            name='Trục Ngọc',
            slug='truc-ngoc',
            type='series',
            status='ongoing',
            poster_url='https://img.nguonc.com/old-poster.jpg',
            backdrop_url='https://img.nguonc.com/old-backdrop.jpg',
            hero_backdrop_url='https://img.nguonc.com/old-hero.jpg',
            card_backdrop_url='https://img.nguonc.com/old-card.jpg',
            backdrop_checked_url='https://img.nguonc.com/old-checked.jpg',
            is_hero_eligible=True,
        )

        # Initial sync: 13 Vietsub + 2 Lồng Tiếng episodes
        payload_1_movie = {
            'name': 'Trục Ngọc',
            'slug': 'truc-ngoc',
            'type': 'series',
            'status': 'ongoing',
            'year': 2026,
            'poster_url': 'https://phimimg.com/upload/vod/truc-ngoc-poster.webp',
            'thumb_url': 'https://phimimg.com/upload/vod/truc-ngoc-thumb.webp',
            'episode_current': 'Tập 13',
            'episode_total': '20',
            'modified': {'time': '2026-11-24T01:00:00.000Z'},
        }
        payload_1_eps = [
            {
                'server_name': '#Hà Nội (Vietsub)',
                'server_data': [
                    {'name': f'Tập {i}', 'slug': f'tap-{i}', 'link_m3u8': f'https://s1.examplecdn.com/vs/{i}.m3u8'}
                    for i in range(1, 14)
                ],
            },
            {
                'server_name': '#Hà Nội (Lồng Tiếng)',
                'server_data': [
                    {'name': f'Tập {i}', 'slug': f'tap-{i}', 'link_m3u8': f'https://s1.examplecdn.com/lt/{i}.m3u8'}
                    for i in range(1, 3)
                ],
            },
        ]

        with mock.patch('core.services.hero_scanner.dispatch_scan_movie'), \
             mock.patch('core.services.kkphim_sync_service.trigger_nextjs_revalidation') as mock_reval:
            with self.captureOnCommitCallbacks(execute=True):
                m1, res1 = sync_movie_payload('truc-ngoc', payload_1_movie, payload_1_eps)

        self.assertTrue(res1.success)
        mock_reval.assert_called_once_with(slugs=['truc-ngoc'])
        m1.refresh_from_db()
        # Legacy nguonc URLs scrubbed across ALL Movie image fields
        for f in ('poster_url', 'thumb_url', 'backdrop_url', 'hero_backdrop_url', 'card_backdrop_url', 'backdrop_checked_url'):
            self.assertNotIn('nguonc', str(getattr(m1, f, '') or '').lower(), f"Field {f} still contains nguonc")
        self.assertIsNotNone(m1.source_modified_at)
        self.assertEqual(Episode.objects.filter(movie=m1, server_node=self.node1, audio_type='Vietsub').count(), 13)
        self.assertEqual(Episode.objects.filter(movie=m1, server_node=self.node1, audio_type='Lồng Tiếng').count(), 2)

        # Upstream silently updates Lồng Tiếng from 2 -> 20 episodes while Vietsub stays at 13
        payload_2_movie = dict(payload_1_movie)
        payload_2_movie['modified'] = {'time': '2026-11-24T04:00:00.000Z'}
        payload_2_eps = [
            payload_1_eps[0],
            {
                'server_name': '#Hà Nội (Lồng Tiếng)',
                'server_data': [
                    {'name': f'Tập {i}', 'slug': f'tap-{i}', 'link_m3u8': f'https://s1.examplecdn.com/lt/{i}.m3u8'}
                    for i in range(1, 21)
                ],
            },
        ]

        with mock.patch('core.services.hero_scanner.dispatch_scan_movie'), \
             mock.patch('core.services.kkphim_sync_service.trigger_nextjs_revalidation') as mock_reval_2:
            with self.captureOnCommitCallbacks(execute=True):
                m2, res2 = sync_movie_payload('truc-ngoc', payload_2_movie, payload_2_eps)

        self.assertTrue(res2.success)
        mock_reval_2.assert_called_once_with(slugs=['truc-ngoc'])
        self.assertEqual(Episode.objects.filter(movie=m2, server_node=self.node1, audio_type='Vietsub').count(), 13)
        self.assertEqual(Episode.objects.filter(movie=m2, server_node=self.node1, audio_type='Lồng Tiếng').count(), 20)
        # Verify crawled episodes have is_manual=False
        self.assertFalse(
            Episode.objects.filter(movie=m2, is_manual=True).exists()
        )

    def test_mutex_lock_and_two_stream_tasks_with_crawl_log(self):
        # 1. Mutex lock prevents overlap
        with acquire_crawler_mutex('unit_test_lock', ttl=60) as first_ok:
            self.assertTrue(first_ok)
            with acquire_crawler_mutex('unit_test_lock', ttl=60) as second_ok:
                self.assertFalse(second_ok)
        # Released cleanly after exiting context
        with acquire_crawler_mutex('unit_test_lock', ttl=60) as third_ok:
            self.assertTrue(third_ok)

        # 2. Stream 1 (auto_sync_fast_feed_task) creates CrawlLog(trigger='auto_fast')
        with mock.patch(
            'core.services.kkphim_sync_service.run_auto_sync_cycle',
            return_value={
                'status': 'success',
                'created_count': 2,
                'updated_count': 3,
                'episodes_count': 18,
                'errors': [],
            },
        ):
            r_fast = auto_sync_fast_feed_task(pages=3)
            self.assertEqual(r_fast['status'], 'success')
            self.assertEqual(r_fast['created'], 2)
            self.assertEqual(r_fast['updated'], 3)
            self.assertEqual(r_fast['episodes'], 18)
            log_fast = CrawlLog.objects.get(_id=r_fast['log_id'])
            self.assertEqual(log_fast.trigger, 'auto_fast')
            self.assertEqual(log_fast.status, 'success')
            self.assertIsNotNone(log_fast.finished_at)

        # 3. Stream 2 (auto_sync_ongoing_sweep_task) creates CrawlLog(trigger='auto_ongoing')
        with mock.patch(
            'core.services.kkphim_sync_service.run_ongoing_sweep_cycle',
            return_value={
                'status': 'success',
                'updated_count': 5,
                'episodes_count': 24,
                'errors': [],
            },
        ):
            r_ongoing = auto_sync_ongoing_sweep_task(limit=50)
            self.assertEqual(r_ongoing['status'], 'success')
            self.assertEqual(r_ongoing['updated'], 5)
            self.assertEqual(r_ongoing['episodes'], 24)
            log_ongoing = CrawlLog.objects.get(_id=r_ongoing['log_id'])
            self.assertEqual(log_ongoing.trigger, 'auto_ongoing')
            self.assertEqual(log_ongoing.status, 'success')
            self.assertIsNotNone(log_ongoing.finished_at)

    @override_settings(REVALIDATE_SECRET='test-revalidation-secret-strong-value-123456')
    def test_trigger_nextjs_revalidation_sends_expected_headers_and_payload(self):
        fake_resp = mock.MagicMock(status_code=200)
        with mock.patch('core.services.revalidation_service.requests.post', return_value=fake_resp) as mock_post:
            ok = trigger_nextjs_revalidation(slugs=['truc-ngoc'], blocking=True)
            self.assertTrue(ok)
            mock_post.assert_called_once()
            args, kwargs = mock_post.call_args
            self.assertTrue(args[0].endswith('/api/revalidate'))
            self.assertIn('X-Internal-Sync-Token', kwargs['headers'])
            self.assertEqual(kwargs['json']['slugs'], ['truc-ngoc'])
            self.assertIn('/movie/truc-ngoc', kwargs['json']['paths'])
            self.assertIn('/', kwargs['json']['paths'])
            self.assertIn('/phimhay', kwargs['json']['paths'])

        # Chunking >48 paths into multiple requests and rejecting invalid paths/slugs
        fake_resp_chunk = mock.MagicMock(status_code=200)
        many_slugs = [f'movie-slug-{i}' for i in range(60)] + ['../evil', 'bad slug!']
        with mock.patch('core.services.revalidation_service.requests.post', return_value=fake_resp_chunk) as mock_post_2:
            ok2 = trigger_nextjs_revalidation(
                slugs=many_slugs,
                paths=['/valid-path', '//evil.com', '/bad/../path'],
                blocking=True,
            )
            self.assertTrue(ok2)
            self.assertEqual(mock_post_2.call_count, 2)
            for call_args in mock_post_2.call_args_list:
                sent_paths = call_args.kwargs['json']['paths']
                self.assertLessEqual(len(sent_paths), 48)
                self.assertNotIn('//evil.com', sent_paths)
                self.assertNotIn('/bad/../path', sent_paths)

    def test_resync_active_servers_clean_legacy_command(self):
        bad_movie = Movie.objects.create(
            name='Legacy Poison Movie',
            slug='legacy-poison',
            poster_url='https://img.nguonc.com/bad.jpg',
            backdrop_url='https://img.nguonc.com/bad-bg.jpg',
        )
        bad_srv = EpisodeServer.objects.create(
            movie=bad_movie,
            server_node=None,
            audio_type='Vietsub',
            server_name='NguonC',
            source_provider='nguonc',
        )
        Episode.objects.create(
            movie=bad_movie,
            server=bad_srv,
            server_node=None,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            raw_m3u8_url='https://streamc.xyz/bad.m3u8',
            is_active=True,
        )
        manual_ep = Episode.objects.create(
            movie=bad_movie,
            server=None,
            server_node=None,
            audio_type='Vietsub',
            season=1,
            number=2,
            slug='tap-2',
            server_kind='vip',
            hls_url='https://r2.meophim.vip/custom/tap-2.m3u8',
            is_active=True,
            is_manual=True,
        )
        call_command('resync_active_servers', '--clean-legacy')
        bad_movie.refresh_from_db()
        manual_ep.refresh_from_db()
        self.assertEqual(bad_movie.poster_url, '')
        self.assertEqual(bad_movie.backdrop_url, '')
        self.assertEqual(Episode.objects.filter(movie=bad_movie, is_manual=False).count(), 0)
        self.assertTrue(manual_ep.is_active)
        self.assertEqual(EpisodeServer.objects.filter(movie=bad_movie).count(), 0)

    def test_admin_rbac_and_url_validation_for_cdn_settings(self):
        from core.write_serializers import AdminSystemSettingsWriteSerializer

        # Regular admin CANNOT modify CDN infrastructure keys
        ser_admin = AdminSystemSettingsWriteSerializer(
            data={'cdn_base_url': 'https://cdn.meophim.com'},
            user_role='admin',
        )
        self.assertFalse(ser_admin.is_valid())

        # Superadmin CAN modify valid CDN keys (with public DNS mocked)
        with mock.patch('core.services.security.is_safe_public_url', return_value=True):
            ser_super = AdminSystemSettingsWriteSerializer(
                data={
                    'cdn_base_url': 'https://cdn.meophim.com/',
                    'cdn_proxy_images': 'true',
                    'cdn_proxy_hls': 'true',
                    'cdn_allowed_image_domains': 'img.example.com, cdn2.example.org',
                },
                user_role='superadmin',
            )
            self.assertTrue(ser_super.is_valid(), ser_super.errors)
            self.assertEqual(ser_super.validated_data['cdn_base_url'], 'https://cdn.meophim.com')
            self.assertEqual(ser_super.validated_data['cdn_allowed_image_domains'], 'img.example.com,cdn2.example.org')

        # Invalid cdn_base_url (path / XSS / javascript) & invalid domain (IP / .local) rejected
        ser_bad_cdn = AdminSystemSettingsWriteSerializer(
            data={'cdn_base_url': 'https://cdn.meophim.com/subpath'},
            user_role='superadmin',
        )
        self.assertFalse(ser_bad_cdn.is_valid())

        ser_bad_dom = AdminSystemSettingsWriteSerializer(
            data={'cdn_allowed_image_domains': '127.0.0.1'},
            user_role='superadmin',
        )
        self.assertFalse(ser_bad_dom.is_valid())

        ser_bad_dom_local = AdminSystemSettingsWriteSerializer(
            data={'cdn_allowed_image_domains': 'internal.local'},
            user_role='superadmin',
        )
        self.assertFalse(ser_bad_dom_local.is_valid())

        ser_bad_url = AdminSystemSettingsWriteSerializer(
            data={'header_announcement_link': 'javascript:alert(1)'},
            user_role='admin',
        )
        self.assertFalse(ser_bad_url.is_valid())

    def test_zero_missing_respects_disabled_manual_episode_and_total_episodes_tracking(self):
        movie = Movie.objects.create(
            name='Manual Ep Protection',
            slug='manual-ep-protection',
            type='series',
            status='ongoing',
        )
        Episode.objects.create(
            movie=movie,
            server_node=self.node1,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            server_kind='vip',
            hls_url='https://r2.meophim.vip/custom/1.m3u8',
            is_active=False,
            is_manual=True,
        )
        payload_movie = {
            'name': 'Manual Ep Protection',
            'slug': 'manual-ep-protection',
            'type': 'series',
            'status': 'ongoing',
            'episode_current': 'Tập 2',
            'episode_total': '10',
        }
        payload_eps = [
            {
                'server_name': '#Hà Nội (Vietsub)',
                'server_data': [
                    {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://s1.examplecdn.com/1.m3u8'},
                    {'name': 'Tập 2', 'slug': 'tap-2', 'link_m3u8': 'https://s1.examplecdn.com/2.m3u8'},
                ],
            }
        ]
        with mock.patch('core.services.hero_scanner.dispatch_scan_movie'), \
             mock.patch('core.services.kkphim_sync_service.trigger_nextjs_revalidation'):
            m, res = sync_movie_payload('manual-ep-protection', payload_movie, payload_eps, defer_invalidation=True)
        self.assertTrue(res.success)
        m.refresh_from_db()
        # episode_total_num reflects upstream expected (10), while total_episodes reflects actual active synced (1)
        self.assertEqual(m.episode_total_num, 10)
        self.assertEqual(m.total_episodes, 1)
        # Manual episode remained untouched (still is_manual=True, is_active=False)
        man_ep = Episode.objects.get(movie=m, slug='tap-1')
        self.assertTrue(man_ep.is_manual)
        self.assertFalse(man_ep.is_active)

        # When all crawlable ServerNodes are disabled, sync_movie_payload(server_node=None) skips cleanly
        self.node1.is_active = False
        self.node1.save(update_fields=['is_active'])
        m_skip, res_skip = sync_movie_payload('manual-ep-protection', payload_movie, payload_eps)
        self.assertIsNone(m_skip)
        self.assertEqual(res_skip.sync_status, 'SKIPPED')

    def test_global_crawler_mutex_blocks_cross_stream_overlap(self):
        from core.tasks import CRAWLER_GLOBAL_LOCK_NAME

        with acquire_crawler_mutex(CRAWLER_GLOBAL_LOCK_NAME, ttl=60) as held:
            self.assertTrue(held)
            r_fast = auto_sync_fast_feed_task(pages=1, force=True)
            r_ongoing = auto_sync_ongoing_sweep_task(limit=10, force=True)
            self.assertEqual(r_fast['status'], 'locked')
            self.assertEqual(r_ongoing['status'], 'locked')

    def test_image_alias_traversal_and_bounded_manifest_read(self):
        from core.views.cdn_proxy_views import _read_bounded_text

        for bad_sub in ('a%2e%2e/b.jpg', 'a%2fb.jpg', 'a%5cb.jpg', 'a?x=1', 'a#frag'):
            resp = self.client.get(f'/px/i/p1/{bad_sub}')
            self.assertIn(resp.status_code, (400, 403, 404), f"Unexpected status for {bad_sub}")

        # _read_bounded_text rejects Content-Length > max_bytes without touching .content
        class _StreamGuardResp:
            headers = {'Content-Length': str(3 * 1024 * 1024)}
            _content_consumed = False
            _content = False

            @property
            def content(self):
                raise AssertionError("Must NEVER access .content property on live stream=True response!")

            def iter_content(self, chunk_size=16384):
                raise AssertionError("Should reject via Content-Length before iterating!")

        self.assertIsNone(_read_bounded_text(_StreamGuardResp(), max_bytes=2 * 1024 * 1024))
