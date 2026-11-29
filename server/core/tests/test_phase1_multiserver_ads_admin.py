"""
Phase 1A Forensic Remediation Test Suite:
- B-C1 & B-H1: Episode server_node integrity, deleteServer deactivation, manual/bulk episode node linkage, audio_type mutation.
- B-C3, B-C4, B-M1, B-M2, B-M4, B-M12: Multi-server URL mapping (direct_hls, direct_mp4, embed_iframe, external_api),
  unequal multi-audio tracks, stream_status, priority=0 preservation, top_playback/get_playback_url leak prevention,
  ServerResolverService array JSON path extraction, empty 200 miss caching, SafeDict template formatting.
- B-C8, B-C9, B-C10, B-H3, B-H4, B-H16, B-M3, I-C8, I-M4: Ads model sync & ordering, write serializer validation,
  getLayoutPlacements Redis cache + CDN rewrite + strict device filter, /p-frame/ XSS escape + zero external CDN + Edge routing,
  neutralTelemetryPing IP dedup, atomic flush_ad_metrics + Celery Beat schedule, stream security key alignment.
- B-C6, B-C7, F-H7: Admin RBAC for saveSystemSettings + server_type length validation, Footer alias persistence,
  Server Node Test Connection (inactive existing nodes & draft payloads with SSRF protection).
"""

from __future__ import annotations

import json
import os
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import resolve
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.cache_keys import invalidate_site_settings_caches
from core.models import (
    Advertisement,
    Episode,
    EpisodeServer,
    Movie,
    ServerNode,
    SiteFooterConfig,
    SystemSetting,
    UserProfile,
)
from core.serializers import (
    EpisodeSerializer,
    MovieDetailSerializer,
    build_episode_servers_payload,
)
from core.services.cdn_rewriter import clear_cdn_settings_cache
from core.services.security import _get_stream_security_config
from core.services.server_resolver import (
    ServerResolverService,
    _extract_json_path,
    _safe_format_template,
)
from core.views.ad_views import _buffer_ad_metric, flush_ad_metrics
from core.views.movie_views import _sanitize_episode_dict_public
from core.write_serializers import (
    SUPERADMIN_ONLY_SETTING_KEYS,
    AdvertisementAdminWriteSerializer,
)


def _make_auth_headers(user: User) -> dict[str, str]:
    token = str(RefreshToken.for_user(user).access_token)
    return {'HTTP_AUTHORIZATION': f'Bearer {token}'}


class EpisodeIntegrityAndMultiServerTests(TestCase):
    def setUp(self):
        cache.clear()
        clear_cdn_settings_cache()
        ServerNode.objects.all().delete()
        Episode.objects.all().delete()
        EpisodeServer.objects.all().delete()
        Movie.objects.all().delete()
        self.client = APIClient()

        self.superadmin = User.objects.create_superuser('p1_super', 'p1_super@test.com', 'Pass12345!')
        UserProfile.objects.update_or_create(user=self.superadmin, defaults={'role': 'superadmin', 'is_banned': False})
        self.super_headers = _make_auth_headers(self.superadmin)

        self.admin = User.objects.create_user('p1_admin', 'p1_admin@test.com', 'Pass12345!', is_staff=True)
        UserProfile.objects.update_or_create(user=self.admin, defaults={'role': 'admin', 'is_banned': False})
        self.admin_headers = _make_auth_headers(self.admin)

    def test_bh1_episode_save_allows_mutating_audio_type_back_to_vietsub(self):
        node1 = ServerNode.objects.create(name='Server 1', code='server-1', server_type='direct_hls', priority=1, is_active=True)
        movie = Movie.objects.create(name='Audio Mutate Movie', slug='audio-mutate-movie', type='series')
        ep_srv = EpisodeServer.objects.create(
            movie=movie, server_node=node1, audio_type='Lồng Tiếng', server_name='#Hà Nội (Lồng Tiếng)'
        )
        # Newly created without audio_type auto-infers from server_name / EpisodeServer
        ep = Episode.objects.create(
            movie=movie,
            server=ep_srv,
            server_node=node1,
            season=1,
            number=1,
            slug='tap-1',
            server_name='#Hà Nội (Lồng Tiếng)',
            raw_m3u8_url='https://cdn.example.com/lt-1.m3u8',
        )
        self.assertEqual(ep.audio_type, 'Lồng Tiếng')

        # Explicitly mutating audio_type back to Vietsub on update MUST be preserved!
        ep.audio_type = 'Vietsub'
        ep.save()
        ep.refresh_from_db()
        self.assertEqual(ep.audio_type, 'Vietsub')

        # Lowercase 'vietsub' also allowed on update without reverting to Lồng Tiếng
        ep.audio_type = 'vietsub'
        ep.save()
        ep.refresh_from_db()
        self.assertEqual(ep.audio_type, 'vietsub')

    def test_bc1_delete_server_deactivates_episodes_and_closes_null_leak(self):
        node1 = ServerNode.objects.create(name='Server 1', code='server-1', server_type='direct_hls', priority=1, is_active=True)
        node2 = ServerNode.objects.create(name='Server 2', code='server-2', server_type='direct_hls', priority=2, is_active=True)
        movie = Movie.objects.create(name='Delete Leak Test', slug='delete-leak-test', type='series', is_published=True)

        srv2 = EpisodeServer.objects.create(movie=movie, server_node=node2, audio_type='Vietsub', server_name='S2')
        ep2 = Episode.objects.create(
            movie=movie,
            server=srv2,
            server_node=node2,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            raw_m3u8_url='https://s2.example.com/leaked.m3u8',
            is_active=True,
        )

        # Delete Server 2 via admin endpoint
        resp = self.client.delete(f'/api/admin-suite/servers/{node2._id}/delete/', **self.super_headers)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

        ep2.refresh_from_db()
        srv2.refresh_from_db()
        self.assertIsNone(ep2.server_node_id)
        self.assertFalse(ep2.is_active)
        self.assertFalse(srv2.is_active)

        # Deleted Server 2's episode MUST NOT leak back into Server 1!
        detail = self.client.get(f'/api/movies/{movie.slug}/').json()
        self.assertEqual(detail['episodes'], [])
        self.assertEqual(detail['servers'], [])

    def test_bc1_orphaned_null_episode_blocked_when_primary_server_disabled(self):
        node1 = ServerNode.objects.create(name='Server 1', code='server-1', server_type='direct_hls', priority=1, is_active=False)
        node2 = ServerNode.objects.create(name='Server 2', code='server-2', server_type='direct_hls', priority=2, is_active=True)
        movie = Movie.objects.create(name='Orphan Null Test', slug='orphan-null-test', type='series', is_published=True)

        # Legacy episode with server_node=NULL
        Episode.objects.create(
            movie=movie,
            server_node=None,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            raw_m3u8_url='https://legacy.example.com/ep1.m3u8',
            is_active=True,
        )
        cache.clear()
        data = MovieDetailSerializer(movie).data
        # Server 1 (primary) is disabled -> orphaned NULL episode MUST NOT leak into Server 2!
        self.assertEqual(data['episodes'], [])
        self.assertEqual(data['servers'], [])
        self.assertEqual(data['stream_status'], 'NO_SOURCE')

    def test_bc1_bulk_and_manual_episode_creation_link_server_node(self):
        node1 = ServerNode.objects.create(name='Server 1', code='server-1', server_type='direct_hls', priority=1, is_active=True)
        node2 = ServerNode.objects.create(name='Server 2', code='server-2', server_type='direct_mp4', priority=2, is_active=True)
        movie = Movie.objects.create(name='Manual Ep Linkage', slug='manual-ep-linkage', type='series', is_published=True)

        # bulkAddEpisodes without explicit server_node_id -> assigns primary active node1
        r_bulk = self.client.post(
            f'/api/admin-suite/movies/{movie._id}/episodes/bulk/',
            {
                'season': 1,
                'server_name': 'Vietsub #1',
                'lines': '1|https://cdn1.example.com/ep1.m3u8\n2|https://cdn1.example.com/ep2.m3u8',
            },
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(r_bulk.status_code, status.HTTP_200_OK)
        self.assertEqual(Episode.objects.filter(movie=movie, server_node=node1).count(), 2)
        self.assertEqual(Episode.objects.filter(movie=movie, server_node__isnull=True).count(), 0)

        # addSourceToEpisode with explicit server_node_id=node2 -> assigns node2
        r_add = self.client.post(
            f'/api/admin-suite/movies/{movie._id}/sources/',
            {
                'season': 1,
                'number': 1,
                'server_name': 'MP4 Fast',
                'server_node_id': str(node2._id),
                'url': 'https://mp4.example.com/ep1.mp4',
            },
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(r_add.status_code, status.HTTP_201_CREATED)
        ep_mp4 = Episode.objects.get(_id=r_add.json()['_id'])
        self.assertEqual(ep_mp4.server_node_id, node2._id)
        self.assertEqual(ep_mp4.stream_type, 'mp4')

    def test_bc3_all_four_server_types_isolated_and_mapped_correctly(self):
        n_hls1 = ServerNode.objects.create(
            name='Server 1 HLS', code='server-1', server_type='direct_hls', display_badge='VIP', priority=1, is_active=True
        )
        n_hls2 = ServerNode.objects.create(
            name='Server 2 HLS', code='server-2', server_type='direct_hls', display_badge='HLS2', priority=2, is_active=True
        )
        n_mp4 = ServerNode.objects.create(
            name='Server 3 MP4', code='server-3', server_type='direct_mp4', display_badge='MP4', priority=3, is_active=True
        )
        n_embed = ServerNode.objects.create(
            name='Server 4 Embed', code='server-4', server_type='embed_iframe', display_badge='EMB', priority=4, is_active=True
        )
        n_ext = ServerNode.objects.create(
            name='Server 5 API',
            code='server-5',
            server_type='external_api',
            display_badge='API',
            base_url='https://partner.example.com/api/{slug}?ep={ep}',
            priority=5,
            is_active=True,
        )

        movie = Movie.objects.create(name='Multi Server Movie', slug='multi-server-movie', type='series', is_published=True)
        # Server 1 has HLS + phimapi embed (which Server 4 MUST NOT steal!)
        Episode.objects.create(
            movie=movie,
            server_node=n_hls1,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            raw_m3u8_url='https://s1.examplecdn.com/ep1.m3u8',
            embed_url='https://player.phimapi.com/player/?url=https://s1.examplecdn.com/ep1.m3u8',
            is_active=True,
        )
        # Server 3 has its own MP4 stream
        Episode.objects.create(
            movie=movie,
            server_node=n_mp4,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            url='https://cdn3.example.com/movie-ep1.mp4',
            stream_type='mp4',
            is_active=True,
        )

        data = MovieDetailSerializer(movie).data
        ep1 = data['episodes'][0]
        sv_by_id = {sv['server_id']: sv for sv in ep1['servers']}

        # 1. Server 1 HLS present
        self.assertIn(str(n_hls1._id), sv_by_id)
        self.assertEqual(sv_by_id[str(n_hls1._id)]['stream_type'], 'hls')
        # 2. Server 2 HLS has NO stream of its own -> MUST NOT duplicate Server 1's .m3u8!
        self.assertNotIn(str(n_hls2._id), sv_by_id)
        # 3. Server 3 MP4 emits stream_type='mp4' & direct .mp4 playback_url (NEVER wrapped in /px/hls/m/*.m3u8!)
        self.assertIn(str(n_mp4._id), sv_by_id)
        self.assertEqual(sv_by_id[str(n_mp4._id)]['stream_type'], 'mp4')
        self.assertEqual(sv_by_id[str(n_mp4._id)]['playback_url'], 'https://cdn3.example.com/movie-ep1.mp4')
        self.assertNotIn('/px/hls/m/', sv_by_id[str(n_mp4._id)]['playback_url'])
        # 4. Server 4 Embed has NO stream of its own -> MUST NOT steal Server 1's player.phimapi.com!
        self.assertNotIn(str(n_embed._id), sv_by_id)
        # 5. Server 5 External API emits full query context (slug, ep, season, audio_type)
        self.assertIn(str(n_ext._id), sv_by_id)
        ext_res_url = sv_by_id[str(n_ext._id)]['resolve_url']
        self.assertIn('slug=multi-server-movie', ext_res_url)
        self.assertIn('ep=1', ext_res_url)
        self.assertIn('season=1', ext_res_url)
        self.assertIn('audio_type=Vietsub', ext_res_url)

        # Now add Server 2's own HLS + Server 4's own Embed -> both appear cleanly with their OWN URLs!
        Episode.objects.create(
            movie=movie,
            server_node=n_hls2,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            raw_m3u8_url='https://s2.examplecdn.com/own-ep1.m3u8',
            is_active=True,
        )
        Episode.objects.create(
            movie=movie,
            server_node=n_embed,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            embed_url='https://clean-embed.example.com/v/ep1',
            is_active=True,
        )
        cache.clear()
        data2 = MovieDetailSerializer(movie).data
        sv2_by_id = {sv['server_id']: sv for sv in data2['episodes'][0]['servers']}
        self.assertIn(str(n_hls2._id), sv2_by_id)
        self.assertNotEqual(sv2_by_id[str(n_hls1._id)]['playback_url'], sv2_by_id[str(n_hls2._id)]['playback_url'])
        self.assertIn(str(n_embed._id), sv2_by_id)
        self.assertEqual(sv2_by_id[str(n_embed._id)]['embed_url'], 'https://clean-embed.example.com/v/ep1')

    def test_bc3_external_api_survives_when_server1_disabled(self):
        n1 = ServerNode.objects.create(name='Server 1', code='server-1', server_type='direct_hls', priority=1, is_active=False)
        n2 = ServerNode.objects.create(
            name='Server 2 API',
            code='server-2',
            server_type='external_api',
            base_url='https://partner.example.com/resolve/{slug}/{ep}',
            priority=2,
            is_active=True,
        )
        movie = Movie.objects.create(name='Ext Survive Movie', slug='ext-survive', type='series', is_published=True)
        Episode.objects.create(
            movie=movie, server_node=n1, audio_type='Vietsub', season=1, number=1, slug='tap-1',
            raw_m3u8_url='https://s1.example.com/ep1.m3u8', is_active=True,
        )
        cache.clear()
        data = MovieDetailSerializer(movie).data
        self.assertEqual(len(data['servers']), 1)
        self.assertEqual(data['servers'][0]['server_id'], str(n2._id))
        self.assertEqual(len(data['episodes']), 1)
        ep_svs = data['episodes'][0]['servers']
        self.assertEqual(len(ep_svs), 1)
        self.assertEqual(ep_svs[0]['server_id'], str(n2._id))
        self.assertIn('slug=ext-survive', ep_svs[0]['resolve_url'])
        self.assertEqual(data['stream_status'], 'READY')

    def test_bc4_unequal_multi_audio_tracks_preserve_all_20_long_tieng_episodes(self):
        node1 = ServerNode.objects.create(name='Server 1', code='server-1', server_type='direct_hls', priority=1, is_active=True)
        movie = Movie.objects.create(name='Unequal Audio Series', slug='unequal-audio', type='series', is_published=True)

        for i in range(1, 14):
            Episode.objects.create(
                movie=movie, server_node=node1, audio_type='Vietsub', season=1, number=i, slug=f'tap-{i}',
                raw_m3u8_url=f'https://s1.example.com/vs/{i}.m3u8', is_active=True,
            )
        for i in range(1, 21):
            Episode.objects.create(
                movie=movie, server_node=node1, audio_type='Lồng Tiếng', season=1, number=i, slug=f'tap-{i}',
                raw_m3u8_url=f'https://s1.example.com/lt/{i}.m3u8', is_active=True,
            )

        resp = self.client.get(f'/api/movies/{movie.slug}/')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['audio_tracks'], ['Vietsub', 'Lồng Tiếng'])
        self.assertEqual(len(data['episodes_by_audio']['Vietsub']), 13)
        self.assertEqual(len(data['episodes_by_audio']['Lồng Tiếng']), 20)
        self.assertEqual(len(data['episodes']), 20)
        ep20 = next((e for e in data['episodes'] if e['episode_number'] == 20), None)
        self.assertIsNotNone(ep20)
        self.assertEqual(ep20['audio_type'], 'Lồng Tiếng')

    def test_bm1_bm2_bm12_stream_status_priority_zero_and_no_raw_hls_leak(self):
        # B-M2: _sanitize_episode_dict_public preserves priority=0
        n0 = ServerNode.objects.create(name='Zero Priority Node', code='server-0', server_type='direct_hls', priority=0, is_active=True)
        active_nodes = [{
            '_id': str(n0._id), 'name': n0.name, 'code': n0.code,
            'server_type': 'direct_hls', 'display_badge': 'P0', 'priority': 0, 'is_active': True,
        }]
        cleaned = _sanitize_episode_dict_public(
            {
                'season': 1, 'number': 1, 'slug': 'tap-1',
                'servers': [{
                    'server_id': str(n0._id), 'name': n0.name, 'priority': 0,
                    'stream_type': 'hls', 'playback_url': 'https://cdn.example.com/p0.m3u8',
                }],
            },
            proxy_enabled=False,
            client_ip='',
            active_nodes=active_nodes,
        )
        self.assertIsNotNone(cleaned)
        self.assertEqual(cleaned['servers'][0]['priority'], 0)

        # B-M1 & B-M12: When all nodes disabled, NEVER leak raw movie.hls_url or Episode.get_playback_url
        movie = Movie.objects.create(
            name='No Leak Movie',
            slug='no-leak-movie',
            hls_url='https://secret-origin.example.com/raw-leak.m3u8',
            is_published=True,
        )
        ep = Episode.objects.create(
            movie=movie, server_node=n0, season=1, number=1, slug='tap-1',
            raw_m3u8_url='https://secret-origin.example.com/ep1.m3u8', is_active=True,
        )
        n0.is_active = False
        n0.save(update_fields=['is_active'])
        cache.clear()

        ep_ser_data = EpisodeSerializer(ep).data
        self.assertEqual(ep_ser_data['playback_url'], '')
        m_data = MovieDetailSerializer(movie).data
        self.assertEqual(m_data['playback_url'], '')
        self.assertEqual(m_data['hls_url'], '')
        self.assertEqual(m_data['stream_status'], 'MISSING')

    def test_bm4_resolver_array_path_empty_200_miss_and_resolve_node_mp4(self):
        # Array indexing in both bracket & dotted forms
        nested = {
            'episodes': [
                {'server_data': [{'link_m3u8': 'https://cdn.example.com/ep1.m3u8'}]}
            ]
        }
        self.assertEqual(_extract_json_path(nested, 'episodes[0].server_data[0].link_m3u8'), 'https://cdn.example.com/ep1.m3u8')
        self.assertEqual(_extract_json_path(nested, 'episodes.0.server_data.0.link_m3u8'), 'https://cdn.example.com/ep1.m3u8')
        self.assertEqual(_extract_json_path(nested, 'episodes[99].server_data[0].link_m3u8'), '')

        # Safe template formatting never raises KeyError/ValueError on unknown keys or stray braces
        self.assertEqual(
            _safe_format_template('https://cdn.example.com/{slug}/ep-{ep}/{unknown}.m3u8', {'slug': 'abc', 'ep': 2}),
            'https://cdn.example.com/abc/ep-2/.m3u8',
        )
        self.assertIn('abc', _safe_format_template('https://cdn.example.com/{slug}/{bad', {'slug': 'abc', 'ep': 1}))

        # Empty HTTP 200 MUST return success=False and NEVER cache success=True
        ext_node = ServerNode.objects.create(
            name='Empty 200 API',
            server_type='external_api',
            base_url='https://partner.example.com/api/{slug}?ep={ep}',
            config_json={'endpoint': 'https://partner.example.com/api/{slug}?ep={ep}'},
            is_active=True,
        )
        empty_resp = mock.MagicMock(status_code=200)
        empty_resp.json.return_value = {'status': True, 'episodes': []}
        with mock.patch('core.services.server_resolver.ssrf_safe_fetch', return_value=empty_resp):
            r1 = ServerResolverService.resolve_stream(ext_node, 'missing-movie', 1)
            self.assertFalse(r1['success'])
            # Second call hits brief miss cache (still success=False, NEVER success=True!)
            r2 = ServerResolverService.resolve_stream(ext_node, 'missing-movie', 1)
            self.assertFalse(r2['success'])
            self.assertTrue(r2['cached'])

        # resolve_node_stream_view with direct_mp4 NEVER wraps .mp4 inside /px/hls/m/*.m3u8
        mp4_node = ServerNode.objects.create(
            name='MP4 Node',
            server_type='direct_mp4',
            base_url='https://mp4.example.com/{slug}/s{season}-ep-{ep}.mp4',
            is_active=True,
        )
        r_mp4 = self.client.get(f'/api/v1/stream/resolve-node/{mp4_node._id}/?slug=my-film&ep=3&season=2&audio_type=Vietsub')
        self.assertEqual(r_mp4.status_code, 200)
        d_mp4 = r_mp4.json()
        self.assertTrue(d_mp4['success'])
        self.assertEqual(d_mp4['stream_type'], 'mp4')
        self.assertEqual(d_mp4['playback_url'], 'https://mp4.example.com/my-film/s2-ep-3.mp4')
        self.assertNotIn('/px/hls/m/', d_mp4['playback_url'])
        self.assertEqual(d_mp4['m3u8_url'], '')

        # resolve_node_stream_view with cdn_proxy_hls=False still returns playback_url
        hls_node = ServerNode.objects.create(
            name='HLS Direct Node',
            server_type='direct_hls',
            base_url='https://hls.example.com/{slug}/ep-{ep}.m3u8',
            is_active=True,
        )
        SystemSetting.objects.update_or_create(key='cdn_proxy_hls', defaults={'value': 'false'})
        invalidate_site_settings_caches()
        r_hls = self.client.get(f'/api/v1/stream/resolve-node/{hls_node._id}/?slug=my-film&ep=1')
        self.assertEqual(r_hls.status_code, 200)
        self.assertEqual(r_hls.json()['playback_url'], 'https://hls.example.com/my-film/ep-1.m3u8')


class AdsEngineAndSecurityConfigTests(TestCase):
    def setUp(self):
        cache.clear()
        clear_cdn_settings_cache()
        Advertisement.objects.all().delete()
        SystemSetting.objects.all().delete()
        self.client = APIClient()

        self.superadmin = User.objects.create_superuser('p1_ads_super', 'p1_ads_super@test.com', 'Pass12345!')
        UserProfile.objects.update_or_create(user=self.superadmin, defaults={'role': 'superadmin', 'is_banned': False})
        self.super_headers = _make_auth_headers(self.superadmin)

    def test_bc8_advertisement_save_preserves_position_and_allows_device_reset_to_all(self):
        # Creating with explicit position='player_preroll' (leaving placement at default 'banner') MUST NOT overwrite to 'banner'!
        ad = Advertisement.objects.create(
            title='Preroll Ad',
            position='player_preroll',
            media_type='video',
            media_url='https://cdn.example.com/pre.mp4',
            target_device='mobile',
        )
        ad.refresh_from_db()
        self.assertEqual(ad.position, 'player_preroll')
        self.assertEqual(ad.placement, 'player_preroll')
        self.assertEqual(ad.target_device, 'mobile')
        self.assertEqual(ad.device_target, 'mobile')

        # Resetting target_device back to 'all' MUST persist!
        ad.target_device = 'all'
        ad.save()
        ad.refresh_from_db()
        self.assertEqual(ad.target_device, 'all')
        self.assertEqual(ad.device_target, 'all')

    def test_bc9_advertisement_write_serializer_vast_and_non_media_types(self):
        # vast_xml with vast_url (no media_url) -> valid
        ser_vast = AdvertisementAdminWriteSerializer(data={
            'title': 'VAST Tag Ad',
            'placement': 'player_preroll',
            'media_type': 'vast_xml',
            'vast_url': 'https://ads.example.com/vast.xml',
        })
        self.assertTrue(ser_vast.is_valid(), ser_vast.errors)
        ad_vast = ser_vast.save()
        self.assertEqual(ad_vast.vast_url, 'https://ads.example.com/vast.xml')

        # custom_html without media_url -> valid
        ser_html = AdvertisementAdminWriteSerializer(data={
            'title': 'Custom HTML Ad',
            'placement': 'popup',
            'media_type': 'custom_html',
            'html_content': '<div>Banner</div>',
        })
        self.assertTrue(ser_html.is_valid(), ser_html.errors)

        # iframe with target_url (no media_url) -> valid
        ser_iframe = AdvertisementAdminWriteSerializer(data={
            'title': 'Iframe Ad',
            'placement': 'sidebar',
            'media_type': 'iframe',
            'target_url': 'https://partner.example.com/frame',
        })
        self.assertTrue(ser_iframe.is_valid(), ser_iframe.errors)

        # popunder with target_url (no media_url) -> valid
        ser_pop = AdvertisementAdminWriteSerializer(data={
            'title': 'Popunder Ad',
            'placement': 'popunder',
            'media_type': 'image',
            'target_url': 'https://partner.example.com/offer',
        })
        self.assertTrue(ser_pop.is_valid(), ser_pop.errors)

        # native_card without media_url -> valid
        ser_native = AdvertisementAdminWriteSerializer(data={
            'title': 'Native Text Card',
            'placement': 'native_infeed',
            'media_type': 'native_card',
            'target_url': 'https://partner.example.com/card',
        })
        self.assertTrue(ser_native.is_valid(), ser_native.errors)

        # midroll_at_seconds=0 allowed when disabled, >= 5 required when active midroll
        ser_mid_disabled = AdvertisementAdminWriteSerializer(data={
            'title': 'Disabled Midroll',
            'placement': 'player_midroll',
            'media_type': 'video',
            'media_url': 'https://cdn.example.com/mid.mp4',
            'midroll_at_seconds': 0,
            'is_active': False,
        })
        self.assertTrue(ser_mid_disabled.is_valid(), ser_mid_disabled.errors)

        ser_mid_bad = AdvertisementAdminWriteSerializer(data={
            'title': 'Too Short Midroll',
            'placement': 'player_midroll',
            'media_type': 'video',
            'media_url': 'https://cdn.example.com/mid.mp4',
            'midroll_at_seconds': 2,
            'is_active': True,
        })
        self.assertFalse(ser_mid_bad.is_valid())

    def test_bh4_bm3_layout_placements_cache_cdn_rewrite_and_strict_device_filter(self):
        with mock.patch.dict(os.environ, {'NEXT_PUBLIC_CDN_URL': 'https://cdn.meophim.com'}, clear=False):
            invalidate_site_settings_caches()
            ad_mobile = Advertisement.objects.create(
                title='Mobile Only',
                placement='sticky_bottom',
                media_type='image',
                media_url='https://phimimg.com/upload/ad_mob.jpg',
                target_device='mobile',
                sort_order=1,
                priority=10,
                is_active=True,
            )
            # Simulate a legacy unsynced DB row where device_target remained 'all'
            Advertisement.objects.filter(_id=ad_mobile._id).update(device_target='all')

            ad_desktop_1 = Advertisement.objects.create(
                title='Desktop First',
                placement='sticky_bottom',
                media_type='image',
                media_url='https://phimimg.com/upload/ad_d1.jpg',
                target_device='desktop',
                sort_order=1,
                priority=10,
                is_active=True,
            )
            ad_desktop_2 = Advertisement.objects.create(
                title='Desktop Second',
                placement='sticky_bottom',
                media_type='image',
                media_url='/media/ads/ad_d2.png',
                target_device='desktop',
                sort_order=2,
                priority=99,
                is_active=True,
            )

            resp_desk = self.client.get('/api/v1/layout/placements/?zone=sticky_bottom')
            self.assertEqual(resp_desk.status_code, 200)
            placements = resp_desk.json()['placements']
            ids = [p['id'] for p in placements]
            # All active ads are returned, client-side renders responsively
            self.assertIn(str(ad_mobile._id), ids)
            self.assertIn(str(ad_desktop_1._id), ids)
            self.assertIn(str(ad_desktop_2._id), ids)
            # CDN rewrite applied (zero phimimg.com leak)
            media_urls = [p['media_url'] for p in placements]
            self.assertIn('https://cdn.meophim.com/px/i/p1/upload/ad_d1.jpg', media_urls)
            self.assertIn('https://cdn.meophim.com/media/ads/ad_d2.png', media_urls)

            # Second request served from Redis/cache (0 DB queries for Advertisement)
            with self.assertNumQueries(0):
                resp_cached = self.client.get('/api/v1/layout/placements/?zone=sticky_bottom')
                self.assertEqual(resp_cached.status_code, 200)
                self.assertEqual(len(resp_cached.json()['placements']), 3)

    def test_code4_layout_placements_includes_midroll_layout_and_frequency_cap_fields(self):
        """[CODE-4] /api/v1/layout/placements/ returns complete mid-roll, layout, frequency-cap, and p_frame_url config."""
        ad = Advertisement.objects.create(
            title='Full Config Midroll Ad',
            placement='player_midroll',
            position='player_midroll',
            media_type='script',
            script_url='https://ads.example.com/midroll.js',
            midroll_at_seconds=420,
            size_preset='rectangle_300x250',
            width_px=300,
            height_px=250,
            max_width_px=728,
            alignment='right',
            corner_position='bottom_left',
            offset_bottom_px=24,
            frequency_cap_per_session=3,
            cooldown_minutes=15,
            frequency_capping_minutes=30,
            is_active=True,
        )
        resp = self.client.get('/api/v1/layout/placements/?zone=player_midroll')
        self.assertEqual(resp.status_code, 200)
        placements = resp.json()['placements']
        self.assertEqual(len(placements), 1)
        item = placements[0]
        self.assertEqual(item['midroll_at_seconds'], 420)
        self.assertEqual(item['size_preset'], 'rectangle_300x250')
        self.assertEqual(item['max_width_px'], 728)
        self.assertEqual(item['alignment'], 'right')
        self.assertEqual(item['corner_position'], 'bottom_left')
        self.assertEqual(item['offset_bottom_px'], 24)
        self.assertEqual(item['frequency_cap_per_session'], 3)
        self.assertEqual(item['cooldown_minutes'], 15)
        self.assertEqual(item['frequency_capping_minutes'], 30)
        self.assertEqual(item['p_frame_url'], f'/p-frame/{ad._id}/')

    def test_ic8_bh3_p_frame_xss_escape_no_external_cdn_and_edge_routing(self):
        ad_lottie = Advertisement.objects.create(
            title='Lottie XSS Test',
            placement='popup',
            media_type='lottie',
            media_url='https://cdn.example.com/a.json?</script><script>alert(1)</script>',
            is_active=True,
        )
        resp = self.client.get(f'/p-frame/{ad_lottie._id}/')
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode('utf-8')
        # Zero external cdnjs dependency
        self.assertNotIn('cdnjs.cloudflare.com', body)
        # Escaped </script inside inline JSON
        self.assertNotIn('</script><script>alert(1)</script>', body)
        csp = resp['Content-Security-Policy']
        self.assertIn("frame-ancestors 'self'", csp)
        self.assertNotIn('unsafe-eval', csp)
        self.assertNotIn("'self' *", csp)

        # B-H3: Verify p-frame resolves cleanly on Edge VPS URLconf (`server.urls_edge`)
        match = resolve(f'/p-frame/{ad_lottie._id}/', urlconf='server.urls_edge')
        self.assertEqual(match.func.__name__, 'renderSandboxedPFrame')
        match_no_slash = resolve(f'/p-frame/{ad_lottie._id}', urlconf='server.urls_edge')
        self.assertEqual(match_no_slash.func.__name__, 'renderSandboxedPFrame')

    def test_im4_bc10_telemetry_ip_dedup_atomic_flush_and_celery_beat(self):
        # B-C10: Verify Celery Beat schedule includes flush_ad_metrics_task
        beat = getattr(settings, 'CELERY_BEAT_SCHEDULE', {})
        flush_entries = [v for v in beat.values() if 'flush_ad_metrics' in str(v.get('task', ''))]
        self.assertTrue(len(flush_entries) >= 1, 'flush_ad_metrics_task missing from CELERY_BEAT_SCHEDULE')
        self.assertLessEqual(float(flush_entries[0]['schedule']), 120.0)

        ad = Advertisement.objects.create(
            title='Dedup & Flush Ad', placement='banner', media_type='image', media_url='/media/ads/a.png', is_active=True
        )
        # I-M4: Same IP sending 2 impressions within 60s -> deduplicated!
        r1 = self.client.post('/api/v1/telemetry/p/', {'id': str(ad._id), 'type': 'impression'}, format='json')
        r2 = self.client.post('/api/v1/telemetry/p/', {'id': str(ad._id), 'type': 'impression'}, format='json')
        self.assertEqual(r1.status_code, 200)
        self.assertTrue(r2.json().get('deduplicated'))

        flush_ad_metrics(pk=ad._id)
        ad.refresh_from_db()
        self.assertEqual(ad.impressions, 1)

        # Atomic flush error safety: if DB update raises, buffer is preserved!
        _buffer_ad_metric(ad._id, kind='click', threshold=100)
        with mock.patch('core.models.Advertisement.objects.filter', side_effect=RuntimeError('DB hiccup')):
            res_err = flush_ad_metrics(pk=ad._id)
            self.assertEqual(res_err['failed'], 1)
        # Retry succeeds with zero lost clicks
        res_ok = flush_ad_metrics(pk=ad._id)
        self.assertEqual(res_ok['flushed'], 1)
        ad.refresh_from_db()
        self.assertEqual(ad.clicks, 1)

    def test_bh16_stream_security_keys_synchronized(self):
        for k in ('stream_signed_url_enabled', 'stream_signed_url_ttl', 'stream_token_ttl_seconds', 'stream_obfuscation', 'stream_aes128_default'):
            self.assertIn(k, SUPERADMIN_ONLY_SETTING_KEYS)

        resp = self.client.post(
            '/api/admin-suite/security/stream/save/',
            {
                'hotlink_protection': True,
                'allowed_domains': ['meophim.vip'],
                'signed_url_enabled': True,
                'signed_url_ttl': 7200,
                'obfuscation': False,
                'aes128_default': True,
            },
            format='json',
            **self.super_headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(SystemSetting.objects.get(key='stream_signed_url_ttl').value, '7200')
        self.assertEqual(SystemSetting.objects.get(key='stream_token_ttl_seconds').value, '7200')
        cache.delete('stream_security_config_v1')
        cfg = _get_stream_security_config()
        self.assertEqual(cfg['ttl'], 7200)
        self.assertTrue(cfg['signed_url_enabled'])


class AdminRBACFooterAndServerTestEndpointTests(TestCase):
    def setUp(self):
        cache.clear()
        SystemSetting.objects.all().delete()
        ServerNode.objects.all().delete()
        SiteFooterConfig.objects.all().delete()
        self.client = APIClient()

        self.superadmin = User.objects.create_superuser('p1_rbac_super', 'p1_rbac_super@test.com', 'Pass12345!')
        UserProfile.objects.update_or_create(user=self.superadmin, defaults={'role': 'superadmin', 'is_banned': False})
        self.super_headers = _make_auth_headers(self.superadmin)

        self.admin = User.objects.create_user('p1_rbac_admin', 'p1_rbac_admin@test.com', 'Pass12345!', is_staff=True)
        UserProfile.objects.update_or_create(user=self.admin, defaults={'role': 'admin', 'is_banned': False})
        self.admin_headers = _make_auth_headers(self.admin)

    def test_bc6_regular_admin_saves_general_settings_with_unchanged_superadmin_keys(self):
        SystemSetting.objects.create(key='cdn_base_url', value='https://cdn.meophim.com')
        SystemSetting.objects.create(key='ads_master_enabled', value='true')
        SystemSetting.objects.create(key='site_name', value='Old Name')

        # 1. Regular admin submits full form with unchanged superadmin keys -> 200 OK!
        r_ok = self.client.post(
            '/api/admin-suite/settings/save/',
            {
                'site_name': 'Updated Name',
                'cdn_base_url': 'https://cdn.meophim.com',
                'ads_master_enabled': True,
            },
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(r_ok.status_code, status.HTTP_200_OK, r_ok.data)
        self.assertEqual(SystemSetting.objects.get(key='site_name').value, 'Updated Name')
        self.assertEqual(SystemSetting.objects.get(key='cdn_base_url').value, 'https://cdn.meophim.com')

        # 2. Regular admin attempts to MODIFY cdn_base_url -> 403 Forbidden!
        r_forbid = self.client.post(
            '/api/admin-suite/settings/save/',
            {
                'site_name': 'Hacked Name',
                'cdn_base_url': 'https://evil-cdn.example.com',
            },
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(r_forbid.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(SystemSetting.objects.get(key='cdn_base_url').value, 'https://cdn.meophim.com')

        # 3. Superadmin submitting oversized/invalid server_type (>32 chars) -> 400 Bad Request
        r_bad_srv = self.client.post(
            '/api/admin-suite/settings/save/',
            {
                'streaming_servers': [
                    {'name': 'Bad Type', 'server_type': 'x' * 40, 'base_url': 'https://cdn.example.com'}
                ],
            },
            format='json',
            **self.super_headers,
        )
        self.assertEqual(r_bad_srv.status_code, status.HTTP_400_BAD_REQUEST)

    def test_bc7_footer_save_accepts_socials_and_support_aliases(self):
        payload = {
            'tagline': 'MeoPhim Cinema 4K',
            'socials': {
                'facebook': 'https://facebook.com/meophim',
                'telegram': 'https://t.me/meophim_official',
                'youtube': 'https://youtube.com/@meophim',
                'tiktok': 'https://tiktok.com/@meophim',
                'zalo': 'https://zalo.me/meophim',
            },
            'support_email': 'help@meophim.vip',
            'support_telegram': '@meophim_support',
            'support_hotline': '1900-1234',
            'support_zalo': '0909123456',
            'support_fanpage': 'https://fb.com/meophim.support',
        }
        resp = self.client.patch(
            '/api/admin-suite/site-config/footer/',
            payload,
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        data = resp.json()
        self.assertEqual(data['social_links']['facebook'], 'https://facebook.com/meophim')
        self.assertEqual(data['socials']['telegram'], 'https://t.me/meophim_official')
        self.assertEqual(data['contact_email'], 'help@meophim.vip')
        self.assertEqual(data['contact_telegram'], '@meophim_support')
        self.assertEqual(data['contact_hotline'], '1900-1234')
        self.assertEqual(data['contact_zalo'], '0909123456')
        self.assertEqual(data['contact_facebook'], 'https://fb.com/meophim.support')
        self.assertEqual(data['support_fanpage'], 'https://fb.com/meophim.support')

        # Verify persisted to DB
        cfg = SiteFooterConfig.get_config()
        self.assertEqual(cfg.social_links['youtube'], 'https://youtube.com/@meophim')
        self.assertEqual(cfg.contact_email, 'help@meophim.vip')
        self.assertEqual(cfg.contact_facebook, 'https://fb.com/meophim.support')

    def test_fh7_server_node_test_connection_inactive_node_and_draft_payload(self):
        # 1. Existing INACTIVE ServerNode MUST NOT 404!
        inactive_node = ServerNode.objects.create(
            name='Inactive Ext API',
            server_type='external_api',
            base_url='https://api.partner.example/resolve/{slug}/{ep}',
            is_active=False,
        )
        fake_resp = mock.MagicMock(status_code=200)
        fake_resp.json.return_value = {'m3u8_url': 'https://cdn.partner.example/live.m3u8'}

        with mock.patch('core.views.admin_suite_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.admin_suite_views.ssrf_safe_fetch', return_value=fake_resp):
            r_existing = self.client.post(
                f'/api/admin-suite/servers/{inactive_node._id}/test/',
                {},
                format='json',
                **self.admin_headers,
            )
            self.assertEqual(r_existing.status_code, status.HTTP_200_OK)
            d_existing = r_existing.json()
            self.assertTrue(d_existing['success'])
            self.assertTrue(d_existing['reachable'])
            self.assertGreaterEqual(d_existing['latency_ms'], 1)
            self.assertEqual(d_existing['extracted_stream'], 'https://cdn.partner.example/live.m3u8')

        # 2. Draft payload posted directly from Admin form (no DB node yet)
        fake_head_resp = mock.MagicMock(status_code=200)
        with mock.patch('core.views.admin_suite_views.is_safe_public_url', return_value=True), \
             mock.patch('core.views.admin_suite_views.ssrf_safe_fetch', return_value=fake_head_resp):
            r_draft = self.client.post(
                '/api/admin-suite/servers/test/',
                {
                    'base_url': 'https://cdn2.example.com/{slug}/ep-{ep}.m3u8',
                    'server_type': 'direct_hls',
                },
                format='json',
                **self.admin_headers,
            )
            self.assertEqual(r_draft.status_code, status.HTTP_200_OK)
            self.assertTrue(r_draft.json()['reachable'])
            self.assertEqual(r_draft.json()['tested_url'], 'https://cdn2.example.com/test-movie/ep-1.m3u8')

        # 3. SSRF private/loopback URL rejected with 400
        r_ssrf = self.client.post(
            '/api/admin-suite/servers/test/',
            {
                'base_url': 'http://127.0.0.1:8000/secret',
                'server_type': 'external_api',
            },
            format='json',
            **self.admin_headers,
        )
        self.assertEqual(r_ssrf.status_code, status.HTTP_400_BAD_REQUEST)
