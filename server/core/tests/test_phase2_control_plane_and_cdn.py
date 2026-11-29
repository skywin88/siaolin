"""
Phase 2B + Phase 3B + Phase 4B Backend Verification Test Suite:
- Multi-provider Crawler Control Plane (`saveCrawlerConfig`, `runCrawlerJob`)
- ServerNode Adapter CRUD & `is_primary_metadata` exclusivity + `ProviderAdapterRegistry` connection probe
- Dynamic Single-CDN Image Proxy (`/px/i/n/<node_code>/<path>`, `/px/i/w/<token>`, `adminImageProxy`)
- Multi-provider `MovieDetailSerializer` & `getMovie` without KKPhim-only lock-in
- `MovieCardSerializer` episode progress fields (`episode_current`, `episode_total`)
- `sync_views.py` HMAC raw timestamp verification (B-M10)
- Stability & concurrency regressions (B-M5, B-M6, B-M11, B-L5, B-L6)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import DatabaseError, IntegrityError
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.cache_keys import bump_server_nodes_version
from core.models import Episode, EpisodeServer, Movie, Review, ServerNode, SystemSetting, UserProfile
from core.serializers import MovieCardSerializer, MovieDetailSerializer
from core.services.cdn_rewriter import clear_cdn_settings_cache


def _make_auth_client(username: str, role: str = 'admin', is_superuser: bool = False) -> tuple[APIClient, User]:
    user = User.objects.create_user(
        username=username,
        email=f'{username}@example.com',
        password='StrongPassword123!',
        is_staff=role in ('superadmin', 'admin', 'editor', 'moderator') or is_superuser,
        is_superuser=is_superuser,
    )
    UserProfile.objects.update_or_create(user=user, defaults={'role': role})
    token = str(RefreshToken.for_user(user).access_token)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
    return client, user


def _mock_http_response(
    *,
    status_code: int = 200,
    content_type: str = 'image/jpeg',
    body: bytes = b'\xff\xd8\xff\xe0\x00\x10JFIF',
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = {
        'Content-Type': content_type,
        'Content-Length': str(len(body)),
    }
    resp.iter_content.return_value = [body]
    resp.close.return_value = None
    return resp


class CrawlerAndServerNodeControlPlaneTests(TestCase):
    def setUp(self):
        cache.clear()
        clear_cdn_settings_cache()
        self.admin_client, self.admin_user = _make_auth_client('ctrl_admin', role='admin')

    def tearDown(self):
        cache.clear()
        clear_cdn_settings_cache()

    def test_save_crawler_config_accepts_all_provider_adapters(self):
        """saveCrawlerConfig accepts ophim_v1, nguonc_v1, generic_json without HTTP 400."""
        for source_list in (
            ['ophim_v1'],
            ['nguonc_v1'],
            ['generic_json'],
            ['kkphim_v3', 'ophim_v1', 'nguonc_v1', 'generic_json'],
        ):
            resp = self.admin_client.post(
                '/api/admin-suite/crawler/config/save/',
                {
                    'enabled': True,
                    'interval_minutes': 15,
                    'pages': 2,
                    'sources': source_list,
                    'respect_locked': True,
                },
                format='json',
            )
            self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
            self.assertEqual(resp.data['sources'], source_list)

        # Invalid source still rejected with HTTP 400
        bad_resp = self.admin_client.post(
            '/api/admin-suite/crawler/config/save/',
            {'enabled': True, 'sources': ['invalid_unknown_provider!']},
            format='json',
        )
        self.assertEqual(bad_resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_run_crawler_job_accepts_all_provider_adapters(self):
        """runCrawlerJob accepts ophim_v1, nguonc_v1, generic_json (and active node code) without HTTP 400."""
        ServerNode.objects.create(
            name='Custom Partner Node',
            code='partner-node-1',
            server_type='direct_hls',
            adapter_type='generic_json',
            base_url='https://api.partner-movies.example.com',
            is_active=True,
            priority=2,
        )

        with patch('core.views.admin_suite_views._is_celery_worker_active', return_value=True), \
             patch('core.views.admin_suite_views.run_crawler_celery_task.delay') as mock_delay:
            mock_delay.return_value = MagicMock(id='task-multi-1')
            for src in ('ophim_v1', 'nguonc_v1', 'generic_json', 'partner-node-1'):
                resp = self.admin_client.post(
                    '/api/admin-suite/crawler/run/',
                    {'mode': 'fast', 'pages': 2, 'sources': [src]},
                    format='json',
                )
                self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED, f"Failed for {src}: {resp.data}")
                self.assertEqual(resp.data['status'], 'accepted')

            bad = self.admin_client.post(
                '/api/admin-suite/crawler/run/',
                {'mode': 'fast', 'pages': 1, 'sources': ['not-a-valid-source']},
                format='json',
            )
            self.assertEqual(bad.status_code, status.HTTP_400_BAD_REQUEST)

    @patch('core.views.admin_suite_views.is_safe_public_url', return_value=True)
    @patch('core.services.security.is_safe_public_url', return_value=True)
    def test_server_node_crud_persists_adapter_fields_and_primary_metadata_exclusivity(self, _mock_s, _mock_v):
        """ServerNode CRUD persists all pluggable adapter fields & enforces atomic is_primary_metadata exclusivity."""
        payload_a = {
            'name': 'OPhim Primary',
            'code': 'ophim-primary',
            'server_type': 'direct_hls',
            'adapter_type': 'ophim_v1',
            'display_badge': 'OPHIM',
            'base_url': 'https://ophim1.com',
            'image_base_url': 'https://img.ophim.live/uploads/movies',
            'image_orientation_mode': 'kkphim_inverted',
            'hls_ad_filter_profile': 'kkphim',
            'allowed_hosts': ['ophim1.com', 'img.ophim.live'],
            'is_primary_metadata': True,
            'provider_config': {'recent_endpoint': '/danh-sach/phim-moi-cap-nhat?page={page}'},
            'priority': 1,
            'is_active': True,
        }
        resp_a = self.admin_client.post('/api/admin-suite/servers/save/', payload_a, format='json')
        self.assertEqual(resp_a.status_code, status.HTTP_200_OK, resp_a.data)
        node_a = ServerNode.objects.get(_id=resp_a.data['_id'])
        self.assertEqual(node_a.adapter_type, 'ophim_v1')
        self.assertEqual(node_a.image_base_url, 'https://img.ophim.live/uploads/movies')
        self.assertEqual(node_a.image_orientation_mode, 'kkphim_inverted')
        self.assertEqual(node_a.hls_ad_filter_profile, 'kkphim')
        self.assertEqual(node_a.allowed_hosts, ['ophim1.com', 'img.ophim.live'])
        self.assertTrue(node_a.is_primary_metadata)
        self.assertEqual(node_a.provider_config, {'recent_endpoint': '/danh-sach/phim-moi-cap-nhat?page={page}'})

        # Creating/saving Node B with is_primary_metadata=True must clear Node A atomically
        payload_b = {
            'name': 'Generic JSON Primary',
            'code': 'generic-primary',
            'server_type': 'direct_hls',
            'adapter_type': 'generic_json',
            'base_url': 'https://api.custom-feed.example.com',
            'image_base_url': 'https://cdn-img.custom-feed.example.com',
            'image_orientation_mode': 'standard',
            'hls_ad_filter_profile': 'none',
            'allowed_hosts': ['api.custom-feed.example.com', 'cdn-img.custom-feed.example.com'],
            'is_primary_metadata': True,
            'provider_config': {
                'recent_endpoint': '/v1/movies?page={page}',
                'detail_endpoint': '/v1/movies/{slug}',
            },
            'priority': 2,
            'is_active': True,
        }
        resp_b = self.admin_client.post('/api/admin-suite/servers/save/', payload_b, format='json')
        self.assertEqual(resp_b.status_code, status.HTTP_200_OK, resp_b.data)
        node_a.refresh_from_db()
        node_b = ServerNode.objects.get(_id=resp_b.data['_id'])
        self.assertFalse(node_a.is_primary_metadata)
        self.assertTrue(node_b.is_primary_metadata)
        self.assertEqual(ServerNode.objects.filter(is_primary_metadata=True).count(), 1)

        # GET list exposes all adapter fields
        list_resp = self.admin_client.get('/api/admin-suite/servers/')
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        by_code = {item['code']: item for item in list_resp.data}
        self.assertEqual(by_code['generic-primary']['adapter_type'], 'generic_json')
        self.assertEqual(by_code['generic-primary']['image_orientation_mode'], 'standard')
        self.assertEqual(by_code['generic-primary']['hls_ad_filter_profile'], 'none')
        self.assertTrue(by_code['generic-primary']['is_primary_metadata'])
        self.assertFalse(by_code['ophim-primary']['is_primary_metadata'])

    @patch('core.views.admin_suite_views.is_safe_public_url', return_value=True)
    def test_test_server_connection_uses_provider_adapter_registry(self, _mock_safe):
        """testServerConnection delegates crawlable adapters to ProviderAdapterRegistry."""
        fake_adapter = MagicMock()
        fake_adapter.supports_crawl = True
        fake_adapter.adapter_type = 'ophim_v1'
        fake_adapter.get_base_url.return_value = 'https://ophim1.com'
        fake_adapter.get_config.return_value = {}
        fake_adapter.build_recent_url.return_value = 'https://ophim1.com/danh-sach/phim-moi-cap-nhat?page=1'
        fake_adapter.test_connection.return_value = {
            'ok': True,
            'status_code': 200,
            'latency_ms': 42,
            'sample_count': 24,
            'adapter_type': 'ophim_v1',
            'message': 'OK',
        }

        with patch('core.providers.ProviderAdapterRegistry.get_adapter', return_value=fake_adapter):
            resp = self.admin_client.post(
                '/api/admin-suite/servers/test/',
                {
                    'server_type': 'direct_hls',
                    'adapter_type': 'ophim_v1',
                    'base_url': 'https://ophim1.com',
                },
                format='json',
            )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertTrue(resp.data['ok'])
        self.assertEqual(resp.data['sample_count'], 24)
        self.assertEqual(resp.data['adapter_type'], 'ophim_v1')
        fake_adapter.test_connection.assert_called_once()

    def test_code1_generic_json_list_endpoint_field_map_and_ssrf_validation(self):
        """[CODE-1] GenericJsonAdapter & registry support list_endpoint + field_map aliases; validate_provider_config SSRF-checks both."""
        from rest_framework import serializers as drf_serializers
        from core.providers import GenericJsonAdapter, ProviderAdapterRegistry
        from core.write_serializers import validate_provider_config

        # 1. infer_adapter_for_node recognizes list_endpoint in 'auto' mode
        node = ServerNode(
            name='Alias Generic Partner',
            code='alias-partner',
            base_url='https://api.alias-partner.example.com',
            image_base_url='https://img.alias-partner.example.com',
            adapter_type='auto',
            provider_config={
                'list_endpoint': '/v2/catalog?page={page}',
                'detail_endpoint': '/v2/catalog/{slug}',
                'items_path': 'payload.entries',
                'movie_path': 'payload.film',
                'field_map': {
                    'slug': 'meta.code',
                    'name': 'meta.vn_title',
                    'origin_name': 'meta.en_title',
                    'year': 'meta.release_yr',
                    'poster_url': 'artwork.vertical',
                    'thumb_url': 'artwork.horizontal',
                },
            },
            is_active=True,
        )
        inferred = ProviderAdapterRegistry.infer_adapter_for_node(node)
        self.assertIsInstance(inferred, GenericJsonAdapter)
        self.assertEqual(
            inferred.build_recent_url(node.base_url, 3, node.provider_config),
            'https://api.alias-partner.example.com/v2/catalog?page=3',
        )

        # 2. fetch_recent_page & fetch_movie_detail resolve nested field_map keys cleanly
        fake_session = MagicMock()
        list_resp = MagicMock(status_code=200)
        list_resp.json.return_value = {
            'payload': {
                'entries': [
                    {
                        'meta': {
                            'code': 'alias-film-1',
                            'vn_title': 'Phim Alias',
                            'en_title': 'Alias Film',
                            'release_yr': 2026,
                        }
                    }
                ]
            },
            'total_pages': 4,
        }
        detail_resp = MagicMock(status_code=200)
        detail_resp.json.return_value = {
            'payload': {
                'film': {
                    'meta': {
                        'code': 'alias-film-1',
                        'vn_title': 'Phim Alias',
                        'en_title': 'Alias Film',
                        'release_yr': 2026,
                    },
                    'artwork': {
                        'vertical': '/posters/p1.jpg',
                        'horizontal': '/thumbs/t1.jpg',
                    },
                }
            },
            'episodes': [
                {'name': 'Tập 1', 'slug': 'tap-1', 'm3u8': 'https://cdn.alias-partner.example.com/ep1.m3u8'}
            ],
        }

        with patch('core.providers.base.ssrf_safe_fetch', side_effect=[list_resp, detail_resp]):
            page_res = inferred.fetch_recent_page(node, page=1, session=fake_session)
            self.assertEqual(len(page_res.items), 1)
            self.assertEqual(page_res.items[0].external_slug, 'alias-film-1')
            self.assertEqual(page_res.items[0].name, 'Phim Alias')
            self.assertEqual(page_res.items[0].origin_name, 'Alias Film')
            self.assertEqual(page_res.items[0].year, 2026)

            norm_movie, norm_eps = inferred.fetch_movie_detail(node, 'alias-film-1', session=fake_session)
            self.assertEqual(norm_movie.name, 'Phim Alias')
            self.assertEqual(norm_movie.origin_name, 'Alias Film')
            self.assertEqual(norm_movie.year, 2026)
            self.assertEqual(norm_movie.poster_url, 'https://img.alias-partner.example.com/posters/p1.jpg')
            self.assertEqual(norm_movie.thumb_url, 'https://img.alias-partner.example.com/thumbs/t1.jpg')
            self.assertEqual(len(norm_eps), 1)

        # 3. validate_provider_config SSRF-blocks private/metadata list_endpoint & recent_endpoint
        for bad_key in ('list_endpoint', 'recent_endpoint', 'detail_endpoint'):
            with self.assertRaises(drf_serializers.ValidationError):
                validate_provider_config({bad_key: 'http://169.254.169.254/latest/meta-data/'})
            with self.assertRaises(drf_serializers.ValidationError):
                validate_provider_config({bad_key: 'http://127.0.0.1:8000/internal'})
        # Relative paths remain valid
        ok_cfg = validate_provider_config({
            'list_endpoint': '/v2/catalog?page={page}',
            'detail_endpoint': '/v2/catalog/{slug}',
        })
        self.assertEqual(ok_cfg['list_endpoint'], '/v2/catalog?page={page}')


class DynamicCdnImageProxyTests(TestCase):
    def setUp(self):
        cache.clear()
        clear_cdn_settings_cache()
        self.admin_client, _ = _make_auth_client('cdn_admin', role='admin')

    def tearDown(self):
        cache.clear()
        clear_cdn_settings_cache()

    @patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True)
    @patch('core.views.cdn_proxy_views.ssrf_safe_fetch')
    def test_node_image_proxy_dynamic_and_security_headers_and_rejections(self, mock_fetch, _mock_safe):
        """
        /px/i/n/<node_code>/<path> proxies dynamically via ssrf_safe_fetch, sets CSP sandbox + nosniff,
        and rejects image/svg+xml and HTML soft-404 with 415/502.
        """
        ServerNode.objects.create(
            name='Partner Media Node',
            code='partner-cdn',
            server_type='direct_hls',
            adapter_type='generic_json',
            base_url='https://api.partner-cdn.example.com',
            image_base_url='https://img.partner-cdn.example.com/posters',
            allowed_hosts=['img.partner-cdn.example.com'],
            is_active=True,
            priority=2,
        )
        bump_server_nodes_version()
        clear_cdn_settings_cache()

        # 1. Valid image -> 200 OK with CSP sandbox & nosniff
        jpeg_bytes = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00'
        mock_fetch.return_value = _mock_http_response(
            status_code=200,
            content_type='image/jpeg',
            body=jpeg_bytes,
        )
        resp_ok = self.client.get('/px/i/n/partner-cdn/2026/poster.jpg')
        self.assertEqual(resp_ok.status_code, 200)
        self.assertEqual(resp_ok.content, jpeg_bytes)
        self.assertEqual(resp_ok['Content-Security-Policy'], "default-src 'none'; sandbox")
        self.assertEqual(resp_ok['X-Content-Type-Options'], 'nosniff')
        called_url = mock_fetch.call_args[0][0]
        self.assertEqual(called_url, 'https://img.partner-cdn.example.com/posters/2026/poster.jpg')

        # 2. SVG Content-Type -> rejected with 415
        mock_fetch.return_value = _mock_http_response(
            status_code=200,
            content_type='image/svg+xml',
            body=b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        )
        resp_svg = self.client.get('/px/i/n/partner-cdn/2026/evil.jpg')
        self.assertEqual(resp_svg.status_code, 415)
        self.assertEqual(resp_svg['Cache-Control'], 'no-store')

        # 3. HTML soft-404 disguised with text/html -> rejected with 415
        mock_fetch.return_value = _mock_http_response(
            status_code=200,
            content_type='text/html; charset=utf-8',
            body=b'<!DOCTYPE html><html><body>404 Not Found</body></html>',
        )
        resp_html_ct = self.client.get('/px/i/n/partner-cdn/2026/missing.jpg')
        self.assertIn(resp_html_ct.status_code, (415, 502))

        # 4. HTML soft-404 disguised with image/jpeg content-type -> rejected by payload sniff with 415
        mock_fetch.return_value = _mock_http_response(
            status_code=200,
            content_type='image/jpeg',
            body=b'<!DOCTYPE html><html><body>Error page</body></html>',
        )
        resp_html_sniff = self.client.get('/px/i/n/partner-cdn/2026/fake.jpg')
        self.assertIn(resp_html_sniff.status_code, (415, 502))

        # 5. Inactive / unknown node code -> 404
        resp_unknown = self.client.get('/px/i/n/nonexistent-node/poster.jpg')
        self.assertEqual(resp_unknown.status_code, 404)

    @patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True)
    @patch('core.views.cdn_proxy_views.ssrf_safe_fetch')
    def test_b64_image_proxy_allows_dynamic_node_and_cdn_allowed_image_domains(self, mock_fetch, _mock_safe):
        """/px/i/w/<token> dynamically allows active ServerNode.image_base_url & cdn_allowed_image_domains."""
        ServerNode.objects.create(
            name='Dynamic Img Node',
            code='dyn-img',
            server_type='direct_hls',
            adapter_type='generic_json',
            image_base_url='https://media.dyn-node.example.com',
            is_active=True,
            priority=3,
        )
        SystemSetting.objects.update_or_create(
            key='cdn_allowed_image_domains',
            defaults={'value': 'assets.extra-partner.example.com, static.other.example.org'},
        )
        bump_server_nodes_version()
        cache.clear()
        clear_cdn_settings_cache()

        webp_bytes = b'RIFF\x1a\x00\x00\x00WEBPVP8 '
        mock_fetch.return_value = _mock_http_response(
            status_code=200,
            content_type='image/webp',
            body=webp_bytes,
        )

        # 1. Allowed via active ServerNode.image_base_url
        tok_node = base64.urlsafe_b64encode(b'https://media.dyn-node.example.com/a/b.webp').decode('ascii').rstrip('=')
        r1 = self.client.get(f'/px/i/w/{tok_node}')
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1['Content-Security-Policy'], "default-src 'none'; sandbox")
        self.assertEqual(r1['X-Content-Type-Options'], 'nosniff')

        # 2. Allowed via SystemSetting cdn_allowed_image_domains
        tok_cfg = base64.urlsafe_b64encode(b'https://assets.extra-partner.example.com/poster.webp').decode('ascii').rstrip('=')
        r2 = self.client.get(f'/px/i/w/{tok_cfg}')
        self.assertEqual(r2.status_code, 200)

        # 3. Unlisted domain -> 403 Forbidden
        tok_evil = base64.urlsafe_b64encode(b'https://unlisted-evil-host.example.net/p.webp').decode('ascii').rstrip('=')
        r3 = self.client.get(f'/px/i/w/{tok_evil}')
        self.assertEqual(r3.status_code, 403)

        # 4. [CODE-6] Public site-config & bootstrap expose merged active ServerNode + SystemSetting image domains
        ServerNode.objects.create(
            name='Inactive Img Node',
            code='inactive-img',
            server_type='direct_hls',
            adapter_type='generic_json',
            image_base_url='https://disabled-node.example.com',
            allowed_hosts=['disabled-extra.example.com'],
            is_active=False,
            priority=9,
        )
        ServerNode.objects.filter(code='dyn-img').update(allowed_hosts=['cdn-allowed.dyn-node.example.com'])
        bump_server_nodes_version()
        cache.clear()
        clear_cdn_settings_cache()

        cfg_resp = self.client.get('/api/movies/site-config/')
        self.assertEqual(cfg_resp.status_code, 200)
        cfg_domains = {
            d.strip()
            for d in (cfg_resp.json().get('cdn_allowed_image_domains') or '').split(',')
            if d.strip()
        }
        self.assertIn('assets.extra-partner.example.com', cfg_domains)
        self.assertIn('static.other.example.org', cfg_domains)
        self.assertIn('media.dyn-node.example.com', cfg_domains)
        self.assertIn('cdn-allowed.dyn-node.example.com', cfg_domains)
        self.assertNotIn('disabled-node.example.com', cfg_domains)
        self.assertNotIn('disabled-extra.example.com', cfg_domains)

        boot_resp = self.client.get('/api/v1/site/bootstrap/?fresh=1')
        self.assertEqual(boot_resp.status_code, 200)
        boot_domains = {
            d.strip()
            for d in (boot_resp.json().get('cdn_allowed_image_domains') or '').split(',')
            if d.strip()
        }
        self.assertEqual(boot_domains, cfg_domains)

    @patch('core.views.admin_suite_views.is_safe_public_url', return_value=True)
    @patch('core.views.admin_suite_views.ssrf_safe_fetch')
    def test_admin_image_proxy_accepts_dynamic_node_and_sets_csp(self, mock_fetch, _mock_safe):
        """adminImageProxy accepts dynamic active ServerNode.image_base_url via ssrf_safe_fetch."""
        ServerNode.objects.create(
            name='Admin Proxy Node',
            code='adm-proxy-node',
            server_type='direct_hls',
            adapter_type='ophim_v1',
            image_base_url='https://posters.dynamic-admin.example.com',
            is_active=True,
            priority=2,
        )
        bump_server_nodes_version()
        clear_cdn_settings_cache()

        mock_fetch.return_value = _mock_http_response(
            status_code=200,
            content_type='image/png',
            body=b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR',
        )
        resp = self.admin_client.get(
            '/api/admin-suite/media/image-proxy/',
            {'url': 'https://posters.dynamic-admin.example.com/hero.png'},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Content-Security-Policy', resp)
        self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')
        mock_fetch.assert_called_once()


class MultiProviderMovieDetailAndCardTests(TestCase):
    def setUp(self):
        cache.clear()
        clear_cdn_settings_cache()

    def tearDown(self):
        cache.clear()
        clear_cdn_settings_cache()

    def test_non_kkphim_episodes_served_and_no_blocking_kkphim_crawl_when_server1_disabled(self):
        """
        When Server 1 (KKPhim) is disabled while Server 2 (ophim_v1) & Server 3 (generic_json) are active:
        - MovieDetailSerializer & getMovie serve active ophim_v1 / generic_json episodes without dropping them.
        - getMovie does NOT trigger blocking sync_movie_detail / HTTP calls to phimapi.com!
        """
        ServerNode.objects.create(
            name='Server 1',
            code='server-1',
            server_type='direct_hls',
            adapter_type='kkphim_v3',
            base_url='https://phimapi.com',
            priority=1,
            is_active=False,
        )
        node_ophim = ServerNode.objects.create(
            name='Server 2 (OPhim)',
            code='ophim-srv2',
            server_type='direct_hls',
            adapter_type='ophim_v1',
            base_url='https://ophim1.com',
            priority=2,
            is_active=True,
        )
        node_generic = ServerNode.objects.create(
            name='Server 3 (Partner)',
            code='generic-srv3',
            server_type='direct_hls',
            adapter_type='generic_json',
            base_url='https://api.partner.example.com',
            provider_config={'detail_endpoint': '/movies/{slug}'},
            priority=3,
            is_active=True,
        )
        movie = Movie.objects.create(
            name='Multi Provider Drama',
            slug='multi-provider-drama',
            type='series',
            isMovie=False,
            is_published=True,
            episode_current='Tập 2',
            episode_total='12',
            episode_total_num=2,
            total_episodes=2,
            sync_status='OK',
        )
        ep_srv_ophim = EpisodeServer.objects.create(
            movie=movie,
            server_node=node_ophim,
            audio_type='Vietsub',
            server_name='OPhim Vietsub',
            source_provider='ophim',
            priority=2,
            is_active=True,
        )
        ep_srv_generic = EpisodeServer.objects.create(
            movie=movie,
            server_node=node_generic,
            audio_type='Vietsub',
            server_name='Partner Vietsub',
            source_provider='generic_json',
            priority=3,
            is_active=True,
        )
        for num in (1, 2):
            Episode.objects.create(
                movie=movie,
                server=ep_srv_ophim,
                server_node=node_ophim,
                audio_type='Vietsub',
                season=1,
                number=num,
                slug=f'tap-{num}',
                name=f'Tập {num}',
                server_kind='ophim',
                raw_m3u8_url=f'https://cdn.ophim-stream.example.com/ep{num}/index.m3u8',
                is_active=True,
            )
            Episode.objects.create(
                movie=movie,
                server=ep_srv_generic,
                server_node=node_generic,
                audio_type='Vietsub',
                season=1,
                number=num,
                slug=f'tap-{num}',
                name=f'Tập {num}',
                server_kind='generic_json',
                raw_m3u8_url=f'https://cdn.partner-stream.example.com/ep{num}/index.m3u8',
                is_active=True,
            )

        bump_server_nodes_version()
        cache.clear()

        # 1. MovieDetailSerializer directly serves both ophim_v1 & generic_json nodes
        ser_data = MovieDetailSerializer(movie).data
        self.assertEqual(len(ser_data['episodes']), 2)
        ep1_server_ids = {sv['server_id'] for sv in ser_data['episodes'][0]['servers']}
        self.assertEqual(ep1_server_ids, {str(node_ophim._id), str(node_generic._id)})
        self.assertEqual(ser_data['stream_status'], 'READY')

        # 2. getMovie HTTP endpoint serves both servers and NEVER calls sync_movie_detail
        with patch('core.views.movie_views.sync_movie_detail') as mock_sync:
            resp = self.client.get(f'/api/movies/{movie.slug}/')
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(len(body['episodes']), 2)
        resp_sv_ids = {sv['server_id'] for sv in body['episodes'][0]['servers']}
        self.assertEqual(resp_sv_ids, {str(node_ophim._id), str(node_generic._id)})
        self.assertEqual(body['stream_status'], 'READY')
        mock_sync.assert_not_called()

    def test_movie_card_serializer_includes_episode_current_and_episode_total(self):
        """MovieCardSerializer exposes episode_current & episode_total for series cards."""
        movie = Movie.objects.create(
            name='Series Card Check',
            slug='series-card-check',
            type='series',
            isMovie=False,
            is_published=True,
            episode_current='Tập 8/16',
            episode_total='16',
            total_episodes=16,
        )
        data = MovieCardSerializer(movie).data
        self.assertEqual(data['episode_current'], 'Tập 8/16')
        self.assertEqual(data['episode_total'], '16')


class SyncViewsHmacRawTimestampTests(TestCase):
    def setUp(self):
        cache.clear()

    @override_settings(INTERNAL_SYNC_SECRET='super-secret-sync-key-123')
    def test_hmac_accepts_integer_and_float_trailing_zero_timestamp_strings(self):
        """
        [B-M10] sync_views.py verifies HMAC using raw X-Sync-Timestamp header string verbatim,
        accepting both integer ("1700000000") and float with trailing zero ("1700000000.50")
        without float re-formatting drift.
        """
        secret = 'super-secret-sync-key-123'
        fixed_now = 1700000000.50

        with patch('core.views.sync_views.time.time', return_value=fixed_now):
            for raw_ts in ('1700000000', '1700000000.50'):
                cache.set('purge_me_key', 'val', timeout=60)
                payload = {'cache_keys': ['purge_me_key'], 'revalidate_paths': []}
                raw_body = json.dumps(payload)
                sig = hmac.new(
                    secret.encode('utf-8'),
                    f"{raw_ts}.{raw_body}".encode('utf-8'),
                    hashlib.sha256,
                ).hexdigest()

                resp = self.client.post(
                    '/api/internal/sync-purge/',
                    data=raw_body,
                    content_type='application/json',
                    HTTP_X_SYNC_SIGNATURE=sig,
                    HTTP_X_SYNC_TIMESTAMP=raw_ts,
                )
                self.assertEqual(resp.status_code, 200, f"Failed for raw_ts={raw_ts}: {resp.content}")
                self.assertEqual(resp.json()['status'], 'ok')
                self.assertIsNone(cache.get('purge_me_key'))

            # Non-finite timestamp ("nan", "inf") rejected with 400
            for bad_ts in ('nan', 'inf', '-inf', 'not-a-number'):
                raw_body = json.dumps({'cache_keys': []})
                sig = hmac.new(
                    secret.encode('utf-8'),
                    f"{bad_ts}.{raw_body}".encode('utf-8'),
                    hashlib.sha256,
                ).hexdigest()
                bad_resp = self.client.post(
                    '/api/internal/sync-purge/',
                    data=raw_body,
                    content_type='application/json',
                    HTTP_X_SYNC_SIGNATURE=sig,
                    HTTP_X_SYNC_TIMESTAMP=bad_ts,
                )
                self.assertEqual(bad_resp.status_code, 400)


class Phase4BStabilityAndConcurrencyRegressionTests(TestCase):
    def setUp(self):
        cache.clear()
        clear_cdn_settings_cache()
        self.user_client, self.normal_user = _make_auth_client('review_user', role='user')
        self.admin_client, self.admin_user = _make_auth_client('movie_editor', role='editor')

    def tearDown(self):
        cache.clear()
        clear_cdn_settings_cache()

    def test_bm5_create_movie_review_concurrent_integrity_error_returns_400(self):
        """[B-M5] Concurrent first-review IntegrityError returns HTTP 400 instead of 500."""
        movie = Movie.objects.create(
            name='Review Race Movie',
            slug='review-race-movie',
            is_published=True,
        )
        with patch('core.views.movie_views.Review.objects.create', side_effect=IntegrityError('duplicate key')):
            resp = self.user_client.post(
                f'/api/movies/{movie.slug}/reviews/',
                {'rating': 5, 'comment': 'Great movie'},
                format='json',
            )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], 'Movie already reviewed')

    def test_bm6_create_movie_admin_retries_slug_integrity_error(self):
        """[B-M6] createMovieAdmin recovers from concurrent slug IntegrityError via unique suffix retry."""
        from core.views.admin_suite_views import _SafeAdminMovieWriteSerializer

        real_save = _SafeAdminMovieWriteSerializer.save
        calls = {'n': 0}

        def _flaky_save(self_ser, **kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                raise IntegrityError('UNIQUE constraint failed: core_movie.slug')
            return real_save(self_ser, **kwargs)

        with patch.object(_SafeAdminMovieWriteSerializer, 'save', _flaky_save):
            resp = self.admin_client.post(
                '/api/admin-suite/movies/create/',
                {'name': 'Slug Race Test Movie', 'slug': 'slug-race-test-movie'},
                format='json',
            )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(calls['n'], 2)
        created = Movie.objects.get(_id=resp.data['_id'])
        self.assertTrue(created.slug.startswith('slug-race-test-movie-'))

    def test_bm11_get_movie_refetch_preserves_published_only_for_non_staff(self):
        """[B-M11] After JIT self-heal, non-staff viewers receive 404 if movie became unpublished."""
        ServerNode.objects.create(
            name='Server 1',
            code='server-1',
            server_type='direct_hls',
            adapter_type='kkphim_v3',
            base_url='https://phimapi.com',
            priority=1,
            is_active=True,
        )
        bump_server_nodes_version()
        movie = Movie.objects.create(
            name='Unpublished During Sync',
            slug='unpublished-during-sync',
            type='series',
            isMovie=False,
            is_published=True,
        )

        def _unpublish_during_sync(target_movie, force=False):
            Movie.objects.filter(_id=target_movie._id).update(is_published=False)
            return True

        with patch('core.views.movie_views._run_sync_jit_self_heal', side_effect=_unpublish_during_sync):
            resp = self.client.get(f'/api/movies/{movie.slug}/')
        self.assertEqual(resp.status_code, 404)

    def test_bl5_unified_canonical_jit_lock_key_signals_syncing(self):
        """[B-L5] Canonical lock key jit_sync_movie_lock:{slug} blocks duplicate sync and signals episodes_syncing."""
        ServerNode.objects.create(
            name='Server 1',
            code='server-1',
            server_type='direct_hls',
            adapter_type='kkphim_v3',
            base_url='https://phimapi.com',
            priority=1,
            is_active=True,
        )
        bump_server_nodes_version()
        movie = Movie.objects.create(
            name='Locked JIT Movie',
            slug='locked-jit-movie',
            type='series',
            isMovie=False,
            is_published=True,
        )
        # Simulate another worker holding canonical lock
        cache.set(f'jit_sync_movie_lock:{movie.slug}', '1', timeout=60)

        with patch('core.views.movie_views.sync_movie_detail') as mock_sync:
            resp = self.client.get(f'/api/movies/{movie.slug}/')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json().get('episodes_syncing'))
        mock_sync.assert_not_called()

    def test_bl6_watch_progress_returns_503_on_database_error(self):
        """[B-L6] watchProgressView logs DatabaseError and returns HTTP 503 instead of pretending 200 OK."""
        movie = Movie.objects.create(
            name='Progress DB Error Movie',
            slug='progress-db-error-movie',
            is_published=True,
        )
        with patch('core.views.movie_views.WatchHistory.objects.create', side_effect=DatabaseError('db down')):
            resp = self.user_client.post(
                f'/api/movies/{movie.slug}/progress/',
                {'episode_number': 1, 'current_time': 42.5, 'duration': 1800},
                format='json',
            )
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
