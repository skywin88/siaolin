"""
Phase 0 (P0 Stability, Split Redis, PgBouncer Compatibility, SSRF IPv4 Preference,
DoS & Cache Security, CDN Proxy Integrity, Revalidation, Atomic View Flush) Test Suite.
"""

from __future__ import annotations

import os
import socket
import threading
import time
import uuid
from unittest import mock

import requests
from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache, caches
from django.db import OperationalError
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.middleware import HotlinkProtectionMiddleware, get_client_ip
from core.models import Actor, Advertisement, Collection, Episode, Movie, ServerNode, SystemSetting, UserProfile
from core.services.cdn_rewriter import mint_cdn_hls_token
from core.services.revalidation_service import (
    _is_valid_revalidation_secret,
    flush_pending_revalidations,
    trigger_nextjs_revalidation,
)
from core.services.security import (
    _resolve_and_validate_public_ips,
    decrypt_stream_token,
    encrypt_stream_token,
    get_security_cache,
    ssrf_safe_fetch,
)
from core.tasks import flush_views_buffer_to_db
from server.settings import base as base_settings


class Phase0SettingsAndSplitRedisTests(TestCase):
    def test_split_redis_security_cache_alias_and_celery_resilience(self):
        self.assertIn('default', settings.CACHES)
        self.assertIn('security', settings.CACHES)
        self.assertIs(get_security_cache(), caches['security'])
        self.assertTrue(settings.CELERY_BROKER_CONNECTION_RETRY)
        self.assertTrue(settings.CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP)
        self.assertGreaterEqual(settings.CELERY_BROKER_TRANSPORT_OPTIONS.get('socket_timeout', 0), 5)

    def test_csrf_trusted_origins_never_auto_trusts_backend_or_cdn(self):
        with mock.patch.object(base_settings, 'ALLOWED_HOSTS', ['meophim.vip', 'backend', 'cdn.meophim.com', 'cdn.example.com']), \
             mock.patch.dict(os.environ, {'CSRF_TRUSTED_ORIGINS': 'https://meophim.vip'}, clear=False):
            origins = base_settings._build_csrf_trusted_origins()
            self.assertIn('https://meophim.vip', origins)
            self.assertNotIn('https://backend', origins)
            self.assertNotIn('http://backend', origins)
            self.assertNotIn('https://cdn.meophim.com', origins)
            self.assertNotIn('https://cdn.example.com', origins)

    def test_production_configure_cache_does_not_downgrade_to_locmem_on_blip(self):
        with mock.patch.object(base_settings, 'IS_TESTING', False), \
             mock.patch.object(base_settings, 'DEBUG', False), \
             mock.patch.object(base_settings, 'REDIS_CACHE_URL', 'redis://redis_cache:6379/1'), \
             mock.patch.object(base_settings, 'REDIS_CORE_URL', 'redis://redis_core:6379/0'), \
             mock.patch.dict(os.environ, {'USE_LOCMEM_CACHE': 'false'}, clear=False):
            cfg = base_settings._configure_cache()
            self.assertNotIn('locmem', cfg['default']['BACKEND'].lower())
            self.assertNotIn('locmem', cfg['security']['BACKEND'].lower())
            self.assertEqual(cfg['default']['LOCATION'], 'redis://redis_cache:6379/1')
            self.assertEqual(cfg['security']['LOCATION'], 'redis://redis_core:6379/0')
            if 'OPTIONS' in cfg['default']:
                self.assertTrue(cfg['default']['OPTIONS'].get('IGNORE_EXCEPTIONS'))

    def test_pgbouncer_db_options_have_no_startup_statement_timeout(self):
        # Verify base.py source/settings do not inject `-c statement_timeout=` when PgBouncer is active
        src = (settings.BASE_DIR / 'server' / 'settings' / 'base.py').read_text(encoding='utf-8')
        self.assertNotIn("'-c statement_timeout=", src)
        self.assertNotIn('"-c statement_timeout=', src)
        self.assertEqual(base_settings.SIMPLE_JWT['ROTATE_REFRESH_TOKENS'], False)


class Phase0SsrfIpv4PreferenceTests(TestCase):
    def test_resolve_public_ips_prefers_ipv4_before_ipv6_and_blocks_private(self):
        # Dual-stack response with IPv6 listed first -> IPv4 MUST be ordered first
        dual_stack = [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, '', ('2606:4700:4700::1111', 443, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('104.21.10.20', 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('172.67.20.30', 443)),
        ]
        with mock.patch('core.services.security.socket.getaddrinfo', return_value=dual_stack):
            ips = _resolve_and_validate_public_ips('dualstack.example.com', 443)
            self.assertEqual(ips[0], '104.21.10.20')
            self.assertEqual(ips[1], '172.67.20.30')
            self.assertEqual(ips[2], '2606:4700:4700::1111')

        # Mixed public + private IP -> fail-closed ValueError
        mixed_private = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('104.21.10.20', 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.5', 443)),
        ]
        with mock.patch('core.services.security.socket.getaddrinfo', return_value=mixed_private):
            with self.assertRaises(ValueError):
                _resolve_and_validate_public_ips('mixed.example.com', 443)

    def test_ssrf_safe_fetch_falls_back_across_candidate_public_ips_on_oserror(self):
        dual_stack = [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, '', ('2606:4700:4700::1111', 443, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('104.21.10.20', 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('172.67.20.30', 443)),
        ]
        attempted_pins: list[str] = []
        ok_resp = mock.MagicMock(status_code=200, headers={})

        def _fake_fetcher(url, **kwargs):
            from core.services.security import _SSRF_PINNED_DNS
            pinned = (_SSRF_PINNED_DNS.pins or {}).get(('fallback.example.com', 443))
            attempted_pins.append(pinned)
            if len(attempted_pins) == 1:
                raise OSError(101, 'Network is unreachable')
            return ok_resp

        with mock.patch('core.services.security.socket.getaddrinfo', return_value=dual_stack):
            resp = ssrf_safe_fetch('https://fallback.example.com/playlist.m3u8', request_fn=_fake_fetcher)
            self.assertIs(resp, ok_resp)
            # First tried IPv4 #1, failed with OSError, then succeeded on IPv4 #2 (never crashed on IPv6 first!)
            self.assertEqual(attempted_pins, ['104.21.10.20', '172.67.20.30'])


class Phase0MiddlewareAndAdminSecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        get_security_cache().clear()
        self.client = APIClient()
        self.rf = RequestFactory()
        self.admin_user = User.objects.create_superuser(
            username='p0_admin',
            email='p0_admin@meophim.test',
            password='StrongPassword123!',
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'is_banned': False},
        )
        self.admin_token = str(RefreshToken.for_user(self.admin_user).access_token)

    def test_get_client_ip_walks_xff_right_to_left_skipping_trusted_proxies(self):
        req = self.rf.get(
            '/api/healthz/',
            REMOTE_ADDR='172.18.0.2',
            HTTP_X_FORWARDED_FOR='1.2.3.4, 198.51.100.88, 172.18.0.5',
        )
        self.assertEqual(get_client_ip(req), '198.51.100.88')

        # Untrusted REMOTE_ADDR ignores both CF-Connecting-IP and XFF
        untrusted = self.rf.get(
            '/api/healthz/',
            REMOTE_ADDR='203.0.113.44',
            HTTP_CF_CONNECTING_IP='9.9.9.9',
            HTTP_X_FORWARDED_FOR='8.8.8.8',
        )
        self.assertEqual(get_client_ip(untrusted), '203.0.113.44')

    def test_p_frame_csp_disallows_unsafe_eval_and_wildcard_frame_ancestors(self):
        ad = Advertisement.objects.create(
            title='CSP Test Ad',
            placement='popup',
            media_type='custom_html',
            html_content='<div>Safe Promo</div>',
            is_active=True,
        )
        resp = self.client.get(f'/p-frame/{ad._id}/')
        self.assertEqual(resp.status_code, 200)
        csp = resp['Content-Security-Policy']
        self.assertNotIn('unsafe-eval', csp)
        self.assertIn("frame-ancestors 'self'", csp)
        self.assertNotIn('frame-ancestors *', csp)
        self.assertNotIn("'self' *", csp)

    def test_sec1_p_frame_preserves_view_csp_with_opaque_sandbox_and_script_origins(self):
        """[SEC-1 + CODE-3.3] Middleware preserves /p-frame/ view CSP, enforces opaque sandbox (no allow-same-origin), and allows exact script origins."""
        ad_html = Advertisement.objects.create(
            title='Opaque Sandbox HTML Ad',
            placement='popup',
            media_type='custom_html',
            html_content='<div>Promo</div>',
            is_active=True,
        )
        r_html = self.client.get(f'/p-frame/{ad_html._id}/')
        self.assertEqual(r_html.status_code, 200)
        csp_html = r_html['Content-Security-Policy']
        self.assertIn('sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms;', csp_html)
        self.assertNotIn('allow-same-origin', csp_html)
        self.assertIn("object-src 'none';", csp_html)
        self.assertIn("base-uri 'none';", csp_html)
        self.assertIn("frame-ancestors 'self';", csp_html)

        # Lottie ad must allow exact request origin for /static/vendor/lottie.min.js + 'unsafe-inline'
        ad_lottie = Advertisement.objects.create(
            title='Lottie Opaque Ad',
            placement='popup',
            media_type='lottie',
            media_url='https://cdn.example.com/anim.json',
            is_active=True,
        )
        r_lottie = self.client.get(f'/p-frame/{ad_lottie._id}/', HTTP_HOST='meophim.vip', HTTP_X_FORWARDED_PROTO='https')
        self.assertEqual(r_lottie.status_code, 200)
        csp_lottie = r_lottie['Content-Security-Policy']
        self.assertIn('sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms;', csp_lottie)
        self.assertNotIn('allow-same-origin', csp_lottie)
        self.assertIn("script-src https://meophim.vip 'unsafe-inline';", csp_lottie)

        # External script ad must allow exact https://<hostname> origin of ad.script_url
        ad_script = Advertisement.objects.create(
            title='External Script Ad',
            placement='banner',
            media_type='script',
            script_url='https://ads-sdk.partner.example.com/v2/embed.js',
            is_active=True,
        )
        r_script = self.client.get(f'/p-frame/{ad_script._id}/')
        self.assertEqual(r_script.status_code, 200)
        csp_script = r_script['Content-Security-Policy']
        self.assertIn('sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms;', csp_script)
        self.assertNotIn('allow-same-origin', csp_script)
        self.assertIn("script-src https://ads-sdk.partner.example.com 'unsafe-inline';", csp_script)

    def test_sec2_jwt_revocations_and_admin_lockout_routed_to_security_cache(self):
        """[SEC-2] All JWT revocations & admin brute-force lockouts live on get_security_cache() and survive default cache eviction."""
        from core.authentication import CookieJWTAuthentication, is_jti_revoked, revoke_token_jti
        from core.cache_keys import clear_user_revocation_keys, set_user_revocation_keys
        from rest_framework_simplejwt.exceptions import AuthenticationFailed

        sec_cache = get_security_cache()
        member = User.objects.create_user('sec2_member', 'sec2@test.com', 'Pass12345!')
        UserProfile.objects.update_or_create(user=member, defaults={'role': 'user', 'is_banned': False})

        # 1. revoke_token_jti writes to security cache and survives default cache.clear()
        access_tok = RefreshToken.for_user(member).access_token
        self.assertTrue(revoke_token_jti(str(access_tok)))
        jti = access_tok['jti']
        self.assertTrue(sec_cache.get(f"revoked_jti:{jti}"))
        self.assertIsNone(cache.get(f"revoked_jti:{jti}"))
        cache.clear()
        self.assertTrue(is_jti_revoked(access_tok))
        req = self.rf.get('/api/users/profile/', HTTP_AUTHORIZATION=f'Bearer {access_tok}')
        with self.assertRaises(AuthenticationFailed):
            CookieJWTAuthentication().authenticate(req)

        # 2. set_user_revocation_keys writes to security cache and survives default cache.clear()
        access_tok2 = RefreshToken.for_user(member).access_token
        set_user_revocation_keys(member.id)
        self.assertTrue(sec_cache.get(f"revoked_user_{member.id}"))
        self.assertTrue(sec_cache.get(f"revoked_users:{member.id}"))
        self.assertIsNone(cache.get(f"revoked_user_{member.id}"))
        cache.clear()
        req2 = self.rf.get('/api/users/profile/', HTTP_AUTHORIZATION=f'Bearer {access_tok2}')
        with self.assertRaises(AuthenticationFailed):
            CookieJWTAuthentication().authenticate(req2)

        clear_user_revocation_keys(member.id)
        self.assertIsNone(sec_cache.get(f"revoked_user_{member.id}"))
        self.assertIsNone(sec_cache.get(f"revoked_users:{member.id}"))

        # 3. Admin brute-force lockout writes to security cache and survives default cache.clear()
        for _ in range(5):
            r_fail = self.client.post(
                '/api/admin-suite/auth/login/',
                {'username': 'p0_admin', 'password': 'WrongPassword!'},
                format='json',
                REMOTE_ADDR='198.51.100.55',
            )
            self.assertEqual(r_fail.status_code, 401)
        self.assertGreaterEqual(int(sec_cache.get('admin_vault_fail_198.51.100.55') or 0), 5)
        self.assertIsNone(cache.get('admin_vault_fail_198.51.100.55'))
        cache.clear()
        r_locked = self.client.post(
            '/api/admin-suite/auth/login/',
            {'username': 'p0_admin', 'password': 'StrongPassword123!'},
            format='json',
            REMOTE_ADDR='198.51.100.55',
        )
        self.assertEqual(r_locked.status_code, 429)

        # 4. deleteUserAccount writes blacklisted_user_{id} to security cache
        victim = User.objects.create_user('sec2_victim', 'sec2_victim@test.com', 'Pass12345!')
        victim_id = victim.id
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        r_del = self.client.delete(f'/api/admin-suite/users/{victim_id}/delete/')
        self.assertEqual(r_del.status_code, 200)
        self.assertTrue(sec_cache.get(f"blacklisted_user_{victim_id}"))
        self.assertIsNone(cache.get(f"blacklisted_user_{victim_id}"))

    def test_ip_blacklist_consistent_for_admin_and_admin_suite_login(self):
        SystemSetting.objects.update_or_create(
            key='security_ip_blacklist',
            defaults={'value': '198.51.100.99'},
        )
        cache.delete('security_ip_blacklist_set_v1')
        mw = HotlinkProtectionMiddleware(lambda req: HttpResponse('ok', status=200))

        blocked = mw(self.rf.get('/api/movies/', REMOTE_ADDR='198.51.100.99'))
        self.assertEqual(blocked.status_code, 403)

        login_suite = mw(self.rf.post('/api/admin-suite/auth/login/', REMOTE_ADDR='198.51.100.99'))
        self.assertEqual(login_suite.status_code, 200)

        login_legacy = mw(self.rf.post('/api/admin/auth/login/', REMOTE_ADDR='198.51.100.99'))
        self.assertEqual(login_legacy.status_code, 200)

    @override_settings(ENABLE_HOTLINK_PROTECTION=True, ALLOWED_STREAM_DOMAINS=['meophim.vip'])
    def test_hotlink_protection_covers_v1_stream_px_hls_and_clean_m3u8(self):
        mw = HotlinkProtectionMiddleware(lambda req: HttpResponse('ok', status=200))
        for path in (
            '/api/streams/play/abc/stream.m3u8',
            '/api/v1/stream/m/abc.m3u8',
            '/px/hls/m/abc.m3u8',
            '/api/clean-m3u8/?token=abc',
        ):
            bad_req = self.rf.get(path, HTTP_REFERER='https://evil-leech.example.net/watch')
            resp_bad = mw(bad_req)
            self.assertEqual(resp_bad.status_code, 403, f"Expected 403 hotlink block on {path}")

            ok_req = self.rf.get(path, HTTP_REFERER='https://meophim.vip/watch')
            resp_ok = mw(ok_req)
            self.assertEqual(resp_ok.status_code, 200, f"Expected 200 allowed referer on {path}")

    def test_purge_system_cache_preserves_security_cache_and_revocations(self):
        sec_cache = get_security_cache()
        sec_cache.set('revoked_user_999', True, timeout=3600)
        sec_cache.set('revoked_jti:keep-me-123', True, timeout=3600)
        cache.set('revoked_user_888', True, timeout=3600)
        cache.set('public_site_config_v1', {'stale': True}, timeout=300)

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        resp = self.client.post('/api/admin-suite/settings/purge-cache/', {'scope': 'all'}, format='json')
        self.assertEqual(resp.status_code, 200)

        # Public cache invalidated, but security cache & revocation keys MUST survive!
        self.assertIsNone(cache.get('public_site_config_v1'))
        self.assertTrue(sec_cache.get('revoked_user_999'))
        self.assertTrue(sec_cache.get('revoked_jti:keep-me-123'))
        self.assertTrue(cache.get('revoked_user_888'))

    def test_update_person_and_collection_reject_xss_url_schemes(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        actor = Actor.objects.create(name='Test Actor', slug='test-actor-p0')
        coll = Collection.objects.create(name='Test Coll', slug='test-coll-p0')

        for bad_url in ('javascript:alert(1)', 'data:text/html,<script>alert(1)</script>', 'vbscript:msgbox(1)'):
            r_person = self.client.put(
                f'/api/admin-suite/people/{actor._id}/update/',
                {'avatar_url': bad_url},
                format='json',
            )
            self.assertEqual(r_person.status_code, 400, f"Person accepted unsafe URL: {bad_url}")

            r_coll = self.client.put(
                f'/api/admin-suite/collections/{coll._id}/update/',
                {'cover_url': bad_url},
                format='json',
            )
            self.assertEqual(r_coll.status_code, 400, f"Collection accepted unsafe URL: {bad_url}")

        r_ok_person = self.client.put(
            f'/api/admin-suite/people/{actor._id}/update/',
            {'avatar_url': 'https://image.tmdb.org/t/p/w500/ok.jpg'},
            format='json',
        )
        self.assertEqual(r_ok_person.status_code, 200)

        r_ok_coll = self.client.put(
            f'/api/admin-suite/collections/{coll._id}/update/',
            {'cover_url': '/media/posters/ok.jpg'},
            format='json',
        )
        self.assertEqual(r_ok_coll.status_code, 200)

    @override_settings(INTERNAL_SYNC_SECRET='test-internal-secret-12345', IS_TESTING=True, DEBUG=False, IS_RUNSERVER=False)
    def test_internal_proxy_bypasses_sec_api_rate_limit_and_tracks_forwarded_client(self):
        mw = HotlinkProtectionMiddleware(lambda req: HttpResponse('ok', status=200))
        sec_cache = cache
        api_key = "sec_api_rl_198.51.100.22"
        sec_cache.set(api_key, 601, timeout=60)

        # 1. External unauthenticated request over limit gets 429
        req_untrusted = self.rf.get('/api/movies/curated/', REMOTE_ADDR='198.51.100.22')
        resp = mw(req_untrusted)
        self.assertEqual(resp.status_code, 429)

        # 2. Trusted proxy with valid secret from 127.0.0.1 -> bypasses 600 req/min rate limit
        req_trusted = self.rf.get(
            '/api/movies/curated/',
            REMOTE_ADDR='127.0.0.1',
            HTTP_X_INTERNAL_PROXY_SECRET='test-internal-secret-12345',
            HTTP_X_FORWARDED_FOR='203.0.113.88',
        )
        resp_trusted = mw(req_trusted)
        self.assertEqual(resp_trusted.status_code, 200)

        # 3. Stream hotlink bypass for trusted internal proxy
        stream_req = self.rf.get(
            '/px/hls/m/test.m3u8',
            REMOTE_ADDR='127.0.0.1',
            HTTP_X_INTERNAL_PROXY_SECRET='test-internal-secret-12345',
        )
        resp_stream = mw(stream_req)
        self.assertEqual(resp_stream.status_code, 200)


class Phase0MovieViewsAndTokenIsolationTests(TestCase):
    def setUp(self):
        cache.clear()
        get_security_cache().clear()
        self.client = APIClient()
        self.admin_user = User.objects.create_superuser(
            username='p0_mv_admin',
            email='p0_mv_admin@meophim.test',
            password='StrongPassword123!',
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'is_banned': False},
        )
        self.admin_token = str(RefreshToken.for_user(self.admin_user).access_token)

        self.node, _ = ServerNode.objects.update_or_create(
            code='server-1',
            defaults={
                'name': 'Server 1',
                'server_type': 'direct_hls',
                'display_badge': 'VIP',
                'base_url': 'https://phimapi.com',
                'priority': 1,
                'is_active': True,
                'status': 'online',
            },
        )
        self.movie = Movie.objects.create(
            name='Phase0 Guard Movie',
            slug='phase0-guard-movie',
            isMovie=True,
            is_published=True,
            hls_url='https://cdn.example-video.com/hls/master.m3u8',
        )
        Episode.objects.create(
            movie=self.movie,
            server_node=self.node,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            name='Tập 1',
            server_name='Vietsub',
            stream_type='hls',
            raw_m3u8_url='https://cdn.example-video.com/hls/ep1.m3u8',
            hls_url='https://cdn.example-video.com/hls/ep1.m3u8',
            is_active=True,
        )

    def test_anonymous_refresh_and_retry_cannot_bypass_cache_or_trigger_sync(self):
        # Prime cache
        r1 = self.client.get(f'/api/movies/{self.movie.slug}/')
        self.assertEqual(r1.status_code, 200)

        with mock.patch('core.views.movie_views._run_sync_jit_self_heal') as mock_sync:
            r_anon_refresh = self.client.get(f'/api/movies/{self.movie.slug}/?refresh=1')
            r_anon_retry = self.client.get(f'/api/movies/{self.movie.slug}/?retry=1')
            self.assertEqual(r_anon_refresh.status_code, 200)
            self.assertEqual(r_anon_retry.status_code, 200)
            mock_sync.assert_not_called()

        # Staff/Admin IS allowed to force refresh
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        with mock.patch('core.views.movie_views._run_sync_jit_self_heal', return_value=True) as mock_sync_admin:
            r_admin_refresh = self.client.get(f'/api/movies/{self.movie.slug}/?refresh=1')
            self.assertEqual(r_admin_refresh.status_code, 200)
            mock_sync_admin.assert_called_once()

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_movie_detail_cache_does_not_leak_per_ip_fernet_tokens(self):
        from core.services.cdn_rewriter import clear_cdn_settings_cache
        SystemSetting.objects.update_or_create(key='cdn_proxy_hls', defaults={'value': 'false'})
        clear_cdn_settings_cache()

        # Request 1 from IP A populates shared cache
        r_a = self.client.get(
            f'/api/movies/{self.movie.slug}/',
            REMOTE_ADDR='172.18.0.2',
            HTTP_X_FORWARDED_FOR='198.51.100.10',
        )
        self.assertEqual(r_a.status_code, 200)
        url_a = r_a.json()['playback_url']
        self.assertTrue(url_a.startswith('/api/v1/stream/m/'))
        tok_a = url_a.split('/api/v1/stream/m/', 1)[1].removesuffix('.m3u8')
        dec_a = decrypt_stream_token(tok_a)
        self.assertEqual(dec_a['ip'], '198.51.100.10')

        # Request 2 from IP B hits the SAME shared cache key -> MUST get IP B's token, NOT IP A's!
        r_b = self.client.get(
            f'/api/movies/{self.movie.slug}/',
            REMOTE_ADDR='172.18.0.2',
            HTTP_X_FORWARDED_FOR='198.51.100.20',
        )
        self.assertEqual(r_b.status_code, 200)
        url_b = r_b.json()['playback_url']
        tok_b = url_b.split('/api/v1/stream/m/', 1)[1].removesuffix('.m3u8')
        dec_b = decrypt_stream_token(tok_b)
        self.assertEqual(dec_b['ip'], '198.51.100.20')
        self.assertNotEqual(tok_a, tok_b)

        # Also verify the cached Redis entry itself stores IP-neutral ('') tokens!
        cached_entry = cache.get(f"movie_detail_v5_p1_sn1_{self.movie.slug}") or cache.get(f"movie_detail_v5_p1_{self.movie.slug}")
        self.assertIsNotNone(cached_entry)
        cached_tok = cached_entry['playback_url'].split('/api/v1/stream/m/', 1)[1].removesuffix('.m3u8')
        self.assertEqual(decrypt_stream_token(cached_tok)['ip'], '')

    @override_settings(SERVER_ROLE='edge')
    def test_public_site_config_read_only_edge_does_not_write_db(self):
        cache.clear()
        with mock.patch('core.models.SystemSetting.objects.get_or_create', side_effect=OperationalError('read-only DB')), \
             mock.patch('core.models.PromoBanner.get_or_seed_home_vip_promo', side_effect=OperationalError('read-only DB')), \
             mock.patch('core.models.SiteFooterConfig.get_config', side_effect=OperationalError('read-only DB')):
            resp = self.client.get('/api/movies/site-config/')
            self.assertEqual(resp.status_code, 200)
            self.assertIn('site_name', resp.json())

    def test_sec3_unpublished_movie_viewed_by_staff_never_poisons_public_cache(self):
        """[SEC-3] Staff viewing an unpublished movie MUST NOT write shared movie_detail_v5_* cache keys or leak it to anonymous users."""
        draft_movie = Movie.objects.create(
            name='Secret Draft Movie',
            slug='secret-draft-movie',
            isMovie=True,
            is_published=False,
            hls_url='https://cdn.example-video.com/hls/draft.m3u8',
        )
        Episode.objects.create(
            movie=draft_movie,
            server_node=self.node,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            name='Tập 1',
            server_name='Vietsub',
            stream_type='hls',
            raw_m3u8_url='https://cdn.example-video.com/hls/draft-ep1.m3u8',
            hls_url='https://cdn.example-video.com/hls/draft-ep1.m3u8',
            is_active=True,
        )

        # 1. Staff viewer can preview the unpublished movie, with private/no-store headers
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        r_staff = self.client.get(f'/api/movies/{draft_movie.slug}/')
        self.assertEqual(r_staff.status_code, 200)
        self.assertEqual(r_staff.json()['slug'], draft_movie.slug)
        self.assertIn('no-store', r_staff.get('Cache-Control', ''))

        # 2. Public cache keys MUST remain empty for the unpublished movie
        self.assertIsNone(cache.get(f"movie_detail_v5_p0_sn1_{draft_movie.slug}"))
        self.assertIsNone(cache.get(f"movie_detail_v5_p0_{draft_movie.slug}"))
        self.assertIsNone(cache.get(f"movie_detail_v5_p0_sn1_{draft_movie._id}"))
        self.assertIsNone(cache.get(f"movie_detail_v5_p0_{draft_movie._id}"))

        # 3. Anonymous viewer MUST still receive 404 Not Found
        self.client.credentials()
        r_anon = self.client.get(f'/api/movies/{draft_movie.slug}/')
        self.assertEqual(r_anon.status_code, 404)
        r_anon_id = self.client.get(f'/api/movies/{draft_movie._id}/')
        self.assertEqual(r_anon_id.status_code, 404)


class Phase0CdnProxyAndStreamHardeningTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_cdn_hls_live_vs_vod_cache_ttl_and_upstream_origin_headers(self):
        live_m3u8 = (
            "#EXTM3U\n"
            "#EXT-X-VERSION:3\n"
            "#EXT-X-TARGETDURATION:4\n"
            "#EXTINF:4.0,\n"
            "chunk001.ts\n"
        )
        fake_live = mock.MagicMock()
        fake_live.status_code = 200
        fake_live.url = 'https://live.examplecdn.com/stream/live.m3u8'
        fake_live.headers = {'Content-Type': 'application/vnd.apple.mpegurl'}
        fake_live.iter_content.return_value = [live_m3u8.encode('utf-8')]

        tok = mint_cdn_hls_token('https://live.examplecdn.com/stream/live.m3u8', token_type='m')
        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_live) as mock_fetch:
            resp = self.client.get(f'/px/hls/m/{tok}.m3u8')
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['Cache-Control'], 'public, max-age=3')
            # Upstream Origin & Referer derived from target host
            sent_headers = mock_fetch.call_args.kwargs['headers']
            self.assertEqual(sent_headers['Origin'], 'https://live.examplecdn.com')
            self.assertEqual(sent_headers['Referer'], 'https://live.examplecdn.com/')

    def test_cdn_hls_segment_rejects_json_html_soft404_and_oversized_stream(self):
        seg_tok = mint_cdn_hls_token('https://s1.examplecdn.com/vod/seg001.ts', token_type='s')

        # 1. JSON soft-404 disguised as octet-stream
        fake_json_404 = mock.MagicMock()
        fake_json_404.status_code = 200
        fake_json_404.url = 'https://s1.examplecdn.com/vod/seg001.ts'
        fake_json_404.headers = {'Content-Type': 'application/octet-stream'}
        fake_json_404.iter_content.return_value = [b'{"error": "segment expired"}']
        with mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_json_404):
            r_soft = self.client.get(f'/px/hls/s/{seg_tok}.ts')
            self.assertEqual(r_soft.status_code, 502)
            self.assertEqual(r_soft['Cache-Control'], 'no-store')

        # 2. Oversized chunked stream (exceeds 25MB limit without Content-Length) -> abort 502, never truncate 200!
        fake_huge = mock.MagicMock()
        fake_huge.status_code = 200
        fake_huge.url = 'https://s1.examplecdn.com/vod/seg001.ts'
        fake_huge.headers = {'Content-Type': 'video/mp2t'}
        fake_huge.iter_content.return_value = [b'\x47' * 2048, b'\x47' * 2048]
        with mock.patch('core.views.cdn_proxy_views._MAX_SEGMENT_BYTES', 3000), \
             mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch', return_value=fake_huge):
            r_huge = self.client.get(f'/px/hls/s/{seg_tok}.ts')
            self.assertEqual(r_huge.status_code, 502)
            self.assertEqual(r_huge['Cache-Control'], 'no-store')

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True, DEBUG=False, IS_TESTING=False)
    def test_v1_stream_production_blocks_missing_origin_without_matching_ip_token(self):
        # Token bound to another IP with NO Origin/Referer in production -> 403
        stolen_tok = encrypt_stream_token({'u': 'https://cdn.example-video.com/a.m3u8', 'ip': '203.0.113.5'})
        r_stolen = self.client.get(
            f'/api/v1/stream/m/{stolen_tok}.m3u8',
            REMOTE_ADDR='172.18.0.2',
            HTTP_X_FORWARDED_FOR='198.51.100.77',
        )
        self.assertEqual(r_stolen.status_code, 403)

        # Token with empty ip and NO Origin/Referer in production -> 403
        unbound_tok = encrypt_stream_token({'u': 'https://cdn.example-video.com/a.m3u8', 'ip': ''})
        r_unbound = self.client.get(
            f'/api/v1/stream/m/{unbound_tok}.m3u8',
            REMOTE_ADDR='172.18.0.2',
            HTTP_X_FORWARDED_FOR='198.51.100.77',
        )
        self.assertEqual(r_unbound.status_code, 403)

    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    def test_clean_m3u8_proxy_failover_enqueues_async_task_never_sync_crawl(self):
        from core.services.security import encrypt_stream_url
        movie = Movie.objects.create(name='Failover Async Movie', slug='failover-async-movie', is_published=True)
        ep1 = Episode.objects.create(
            movie=movie,
            season=1,
            number=1,
            slug='tap-1-a',
            name='Tập 1',
            server_name='Vietsub #1',
            stream_type='hls',
            raw_m3u8_url='https://broken.examplecdn.com/ep1.m3u8',
            hls_url='https://broken.examplecdn.com/ep1.m3u8',
            priority=1,
            is_active=True,
        )
        ep2 = Episode.objects.create(
            movie=movie,
            season=1,
            number=1,
            slug='tap-1-b',
            name='Tập 1',
            server_name='Vietsub #2',
            stream_type='hls',
            raw_m3u8_url='https://backup.examplecdn.com/ep1.m3u8',
            hls_url='https://backup.examplecdn.com/ep1.m3u8',
            priority=2,
            is_active=True,
        )
        tok = encrypt_stream_url(ep1.raw_m3u8_url)
        with mock.patch('core.views.stream_views._is_safe_external_stream_url', return_value=True), \
             mock.patch('core.views.stream_views._safe_get_m3u8', side_effect=requests.exceptions.ConnectionError('down')), \
             mock.patch('core.services.crawler_service.ZeroCostMovieCrawler.resync_single_movie') as mock_sync_crawl, \
             mock.patch('core.tasks.jit_sync_movie_task.delay') as mock_async_delay:
            resp = self.client.get(f'/api/clean-m3u8/?token={tok}&ep_id={ep1._id}')
            self.assertEqual(resp.status_code, 302)
            self.assertIn(str(ep2._id), resp['Location'])
            mock_sync_crawl.assert_not_called()
            mock_async_delay.assert_called_once_with(movie.slug)


class Phase0RevalidationAndAtomicViewFlushTests(TestCase):
    def setUp(self):
        cache.clear()
        self.movie = Movie.objects.create(
            name='Atomic Flush Movie',
            slug='atomic-flush-movie',
            views=10,
            view_total=10,
        )

    def test_revalidation_rejects_placeholder_secrets_and_joins_background_threads(self):
        for bad in ('', 'change-me', 'change_me_please', 'your-secret-key', 'placeholder-value', 'replace_with_token'):
            self.assertFalse(_is_valid_revalidation_secret(bad), f"Should reject placeholder: {bad!r}")
        self.assertTrue(_is_valid_revalidation_secret('prod-reval-9f8e7d6c5b4a3210'))

        # Placeholder secret -> returns False and never calls requests.post
        with mock.patch.dict(os.environ, {'REVALIDATE_SECRET': 'change-me-in-prod'}, clear=False), \
             override_settings(REVALIDATE_SECRET='change-me-in-prod'), \
             mock.patch('core.services.revalidation_service.requests.post') as mock_post:
            self.assertFalse(trigger_nextjs_revalidation(slugs=['atomic-flush-movie'], blocking=True))
            mock_post.assert_not_called()

        # Non-blocking call + flush_pending_revalidations joins background thread cleanly
        completed = threading.Event()

        def _slow_post(*args, **kwargs):
            time.sleep(0.05)
            completed.set()
            return mock.MagicMock(status_code=200)

        with mock.patch.dict(os.environ, {'REVALIDATE_SECRET': 'prod-reval-9f8e7d6c5b4a3210'}, clear=False), \
             mock.patch('core.services.revalidation_service.requests.post', side_effect=_slow_post):
            ok = trigger_nextjs_revalidation(slugs=['atomic-flush-movie'], blocking=False)
            self.assertTrue(ok)
            flush_pending_revalidations(timeout=2.0)
            self.assertTrue(completed.is_set())

    def test_flush_views_buffer_preserves_counts_on_db_error_and_commits_cleanly(self):
        mid = str(self.movie._id)
        cache.set(f'view_buf_mov_{mid}', 7, timeout=86400)
        cache.set('view_buf_dirty_set', [mid], timeout=86400)

        # Simulate DB failure inside transaction.atomic() -> buffer MUST NOT be lost!
        with mock.patch.dict('sys.modules', {'django_redis': None}), \
             mock.patch('core.views.telemetry_views.Movie.objects.filter', side_effect=OperationalError('DB down')):
            with self.assertRaises(OperationalError):
                flush_views_buffer_to_db()

        self.assertEqual(cache.get(f'view_buf_mov_{mid}'), 7)
        self.assertIn(mid, cache.get('view_buf_dirty_set') or [])

        # Next retry succeeds -> DB updated and buffer cleaned up
        with mock.patch.dict('sys.modules', {'django_redis': None}):
            res = flush_views_buffer_to_db()
            self.assertEqual(res['status'], 'ok')
            self.assertEqual(res['flushed'], 1)

        self.movie.refresh_from_db()
        self.assertEqual(self.movie.views, 17)
        self.assertEqual(self.movie.view_total, 17)
        self.assertIsNone(cache.get(f'view_buf_mov_{mid}'))
        self.assertIsNone(cache.get('view_buf_dirty_set'))

    def test_flush_views_buffer_redis_atomic_rename_and_restore_on_db_error(self):
        mid = str(self.movie._id)
        fake_redis = mock.MagicMock()
        fake_redis.hgetall.return_value = {mid.encode('utf-8'): b'5'}
        restore_pipe = mock.MagicMock()
        fake_redis.pipeline.return_value = restore_pipe

        fake_django_redis = mock.MagicMock()
        fake_django_redis.get_redis_connection.return_value = fake_redis

        with mock.patch.dict('sys.modules', {'django_redis': fake_django_redis}), \
             mock.patch('core.views.telemetry_views.Movie.objects.filter', side_effect=OperationalError('DB down')):
            with self.assertRaises(OperationalError):
                flush_views_buffer_to_db()

        # Verify atomic RENAME was used and counts were restored via HINCRBY on failure!
        fake_redis.rename.assert_called_once()
        rename_args = fake_redis.rename.call_args[0]
        self.assertEqual(rename_args[0], 'movie:views:buffer')
        self.assertTrue(rename_args[1].startswith('movie:views:buffer:processing:'))
        restore_pipe.hincrby.assert_called_once_with('movie:views:buffer', mid, 5)
        restore_pipe.delete.assert_called_once_with(rename_args[1])
        restore_pipe.execute.assert_called_once()
