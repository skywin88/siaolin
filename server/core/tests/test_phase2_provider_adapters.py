"""
Phase 2A Comprehensive Test Suite:
- Pillar 1: Pluggable Provider Adapters (`KKPhimV3Adapter`, `OPhimV1Adapter`, `NguonCAdapter`,
  `GenericJsonAdapter`, `ManualProviderAdapter`, `ProviderAdapterRegistry`, SSRF protection, `test_connection`).
- Pillar 2 & 3: `ServerNode` adapter fields, `ExternalMovieMapping` constraints, cross-provider matching,
  `[B-C13]` primary metadata overwrite protection, 404 isolation per provider.
- Sync Engine Reliability: `[B-M13]` global `max_movies` & `'partial'` status, `[B-H8]` ongoing sweep
  local-skip & completed-movie stabilization cooldown, `[B-H10]` `sn{sn_ver}` cache invalidation.
- HLS Ad Filter Profiles: `profile='none'` & non-KKPhim `/convert/` preservation vs `profile='kkphim'`.
- CLI Safety: `resync_active_servers` `[B-H7]` safe abort on empty/unreachable nodes, manual/local
  episode protection, `[B-M14]` exact `servers_deleted` count, `[B-L7]` `CrawlLog` recording.
- Worker/Task/Signal Reliability: `[B-H5]` `apps.py` management command guard + mutex + `CrawlLog`,
  `[B-C11]` dynamic `SystemSetting` interval/pages in `tasks.py`, `[B-H6]` stale `CrawlLog` recovery,
  `[B-M9]` bulk sync backdrop scan suppression, `[B-H9]` `SERVER_ROLE='all'` ISR revalidation.
"""

from __future__ import annotations

import json
import socket
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from core.apps import _run_in_process_auto_sync_iteration, _should_start_auto_sync_worker
from core.cache_keys import bump_server_nodes_version, get_server_nodes_version
from core.management.commands.resync_active_servers import Command as ResyncCommand
from core.models import (
    CrawlLog,
    Episode,
    EpisodeServer,
    ExternalMovieMapping,
    Movie,
    ServerNode,
    SystemSetting,
)
from core.providers import (
    GenericJsonAdapter,
    KKPhimV3Adapter,
    ManualProviderAdapter,
    NguonCAdapter,
    OPhimV1Adapter,
    ProviderAdapterRegistry,
    ProviderSSRFError,
    extract_json_path,
)
from core.services.crawler_service import ZeroCostMovieCrawler
from core.services.hls_ad_filter import clean_media_m3u8
from core.services.kkphim_sync_service import (
    get_active_crawlable_server_nodes,
    run_auto_sync_cycle,
    run_ongoing_sweep_cycle,
    sync_movie_detail,
    sync_movie_payload,
)
from core.signals import suppress_backdrop_scan_trigger
from core.sync_signals import _dispatch_edge_async
from core.tasks import (
    CRAWLER_GLOBAL_LOCK_NAME,
    acquire_crawler_mutex,
    auto_sync_fast_feed_task,
    recover_stale_crawl_logs,
)


def _mock_public_dns(*args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('104.21.10.20', 443))]


class _FakeResponse:
    def __init__(self, payload, status_code=200, headers=None):
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return self._payload

    def close(self):
        pass


class Pillar1ProviderAdaptersAndRegistryTests(TestCase):
    def setUp(self):
        cache.clear()
        ServerNode.objects.all().delete()

    def test_registry_lists_all_builtin_adapters_and_infers_nodes(self):
        adapters = {a['adapter_type']: a for a in ProviderAdapterRegistry.list_adapters()}
        for expected in ('kkphim_v3', 'ophim_v1', 'nguonc_v1', 'generic_json', 'manual'):
            self.assertIn(expected, adapters)

        n_kk = ServerNode(name='KK', code='server-1', base_url='https://phimapi.com', adapter_type='auto')
        n_op = ServerNode(name='OP', code='ophim', base_url='https://ophim1.com', adapter_type='auto')
        n_nc = ServerNode(name='NC', code='nguonc', base_url='https://phim.nguonc.com', adapter_type='auto')
        n_gen = ServerNode(
            name='NewAPI',
            code='new-api',
            base_url='https://api.newprovider.xyz',
            adapter_type='auto',
            provider_config={'recent_endpoint': '/v2/latest?page={page}', 'detail_endpoint': '/v2/film/{slug}'},
        )
        n_man = ServerNode(name='Manual', code='cdn-man', base_url='https://cdn.myvod.net', adapter_type='auto')
        n_explicit = ServerNode(
            name='ExplicitGen',
            code='exp-gen',
            base_url='https://api.partner.io',
            adapter_type='generic_json',
        )

        self.assertIsInstance(ProviderAdapterRegistry.infer_adapter_for_node(n_kk), KKPhimV3Adapter)
        self.assertIsInstance(ProviderAdapterRegistry.infer_adapter_for_node(n_op), OPhimV1Adapter)
        self.assertIsInstance(ProviderAdapterRegistry.infer_adapter_for_node(n_nc), NguonCAdapter)
        self.assertIsInstance(ProviderAdapterRegistry.infer_adapter_for_node(n_gen), GenericJsonAdapter)
        self.assertIsInstance(ProviderAdapterRegistry.infer_adapter_for_node(n_man), ManualProviderAdapter)
        self.assertIsInstance(ProviderAdapterRegistry.infer_adapter_for_node(n_explicit), GenericJsonAdapter)

    def test_ophim_adapter_parses_path_image_without_phimimg_hardcode(self):
        node = ServerNode.objects.create(
            name='OPhim Main',
            code='ophim-1',
            base_url='https://ophim1.com',
            adapter_type='ophim_v1',
            is_active=True,
        )
        adapter = ProviderAdapterRegistry.infer_adapter_for_node(node)
        self.assertEqual(adapter.default_image_orientation, 'standard')
        self.assertEqual(adapter.default_hls_filter_profile, 'none')
        self.assertEqual(
            adapter.build_recent_url('https://ophim1.com', 2),
            'https://ophim1.com/danh-sach/phim-moi-cap-nhat?page=2',
        )
        self.assertEqual(
            adapter.build_detail_url('https://ophim1.com', 'solo-leveling'),
            'https://ophim1.com/phim/solo-leveling',
        )

        detail_payload = {
            'status': True,
            'pathImage': 'https://img.ophim.live/uploads/movies/',
            'movie': {
                '_id': 'op-1001',
                'name': 'Solo Leveling',
                'origin_name': 'Ore dake Level Up na Ken',
                'slug': 'solo-leveling',
                'type': 'hoathinh',
                'status': 'ongoing',
                'year': 2026,
                'poster_url': 'solo-poster.jpg',
                'thumb_url': 'solo-thumb.jpg',
                'episode_current': 'Tập 2',
                'episode_total': '12',
                'tmdb': {'id': '127532'},
            },
            'episodes': [
                {
                    'server_name': 'Vietsub #1',
                    'server_data': [
                        {'name': '1', 'slug': '1', 'link_m3u8': 'https://vip.opstream90.com/1/index.m3u8'},
                        {'name': '2', 'slug': '2', 'link_m3u8': 'https://vip.opstream90.com/2/index.m3u8'},
                    ],
                }
            ],
        }
        fake_session = mock.Mock()
        fake_session.get = mock.Mock(return_value=_FakeResponse(detail_payload))

        with mock.patch('core.services.security.socket.getaddrinfo', side_effect=_mock_public_dns):
            movie, eps = adapter.fetch_movie_detail(node, 'solo-leveling', session=fake_session)

        self.assertIsNotNone(movie)
        # OPhim native payload stores portrait (2:3) in thumb_url and landscape (16:9) in poster_url
        self.assertEqual(movie.poster_url, 'https://img.ophim.live/uploads/movies/solo-thumb.jpg')
        self.assertEqual(movie.thumb_url, 'https://img.ophim.live/uploads/movies/solo-poster.jpg')
        self.assertEqual(movie.backdrop_url, 'https://img.ophim.live/uploads/movies/solo-poster.jpg')
        self.assertNotIn('phimimg.com', movie.poster_url)
        self.assertNotIn('phimimg.com', movie.thumb_url)
        self.assertEqual(len(eps), 2)
        self.assertEqual(eps[0].audio_type, 'Vietsub')
        self.assertEqual(eps[0].m3u8_url, 'https://vip.opstream90.com/1/index.m3u8')

    def test_nguonc_adapter_parses_nested_category_and_items_episodes(self):
        node = ServerNode.objects.create(
            name='NguonC API',
            code='nguonc-1',
            base_url='https://phim.nguonc.com',
            adapter_type='nguonc_v1',
            is_active=True,
        )
        adapter = ProviderAdapterRegistry.infer_adapter_for_node(node)
        self.assertEqual(
            adapter.build_recent_url('https://phim.nguonc.com', 1),
            'https://phim.nguonc.com/api/films/phim-moi-cap-nhat?page=1',
        )
        self.assertEqual(
            adapter.build_detail_url('https://phim.nguonc.com', 'dao-hai-tac'),
            'https://phim.nguonc.com/api/film/dao-hai-tac',
        )

        detail_payload = {
            'status': 'success',
            'movie': {
                'id': 'nc-99',
                'name': 'Đảo Hải Tặc',
                'original_name': 'One Piece',
                'slug': 'dao-hai-tac',
                'poster_url': 'https://img.nguonc.com/films/op-poster.jpg',
                'thumb_url': 'https://img.nguonc.com/films/op-thumb.jpg',
                'description': '<p>Hải tặc <b>mũ rơm</b></p>',
                'total_episodes': 1100,
                'current_episode': 'Tập 10',
                'quality': 'FHD',
                'language': 'Vietsub',
                'category': {
                    '1': {'group': {'name': 'Định dạng'}, 'list': [{'name': 'Hoạt hình'}]},
                    '2': {'group': {'name': 'Thể loại'}, 'list': [{'name': 'Hành Động'}, {'name': 'Phiêu Lưu'}]},
                    '3': {'group': {'name': 'Năm'}, 'list': [{'name': '1999'}]},
                    '4': {'group': {'name': 'Quốc gia'}, 'list': [{'name': 'Nhật Bản'}]},
                },
                'episodes': [
                    {
                        'server_name': 'Vietsub #1',
                        'items': [
                            {
                                'name': 'Tập 1',
                                'slug': 'tap-1',
                                'm3u8': 'https://cdn.nguonc.com/op/1.m3u8',
                                'embed': 'https://embed.nguonc.com/op/1',
                            }
                        ],
                    }
                ],
            },
        }
        fake_session = mock.Mock()
        fake_session.get = mock.Mock(return_value=_FakeResponse(detail_payload))

        with mock.patch('core.services.security.socket.getaddrinfo', side_effect=_mock_public_dns):
            movie, eps = adapter.fetch_movie_detail(node, 'dao-hai-tac', session=fake_session)

        self.assertIsNotNone(movie)
        self.assertEqual(movie.movie_type, 'hoathinh')
        self.assertEqual(movie.genres, 'Hành Động, Phiêu Lưu')
        self.assertEqual(movie.country, 'Nhật Bản')
        self.assertEqual(movie.year, 1999)
        self.assertEqual(movie.description, 'Hải tặc mũ rơm')
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0].m3u8_url, 'https://cdn.nguonc.com/op/1.m3u8')
        self.assertEqual(eps[0].embed_url, 'https://embed.nguonc.com/op/1')

    def test_generic_json_adapter_config_driven_new_domain_and_ssrf_block(self):
        # Safe JSONPath extraction with dot, bracket, fallback, and dunder blocking
        sample = {'data': {'items': [{'meta': {'slug': 'cyber-2077'}}]}}
        self.assertEqual(extract_json_path(sample, 'data.items[0].meta.slug'), 'cyber-2077')
        self.assertEqual(extract_json_path(sample, 'missing|data.items[0].meta.slug'), 'cyber-2077')
        self.assertIsNone(extract_json_path(sample, 'data.__class__.__name__'))

        node = ServerNode.objects.create(
            name='Brand New Provider XYZ',
            code='newprovider-xyz',
            base_url='https://api.newprovider.xyz',
            image_base_url='https://img.newprovider.xyz',
            adapter_type='generic_json',
            provider_config={
                'recent_endpoint': '/v3/catalog/latest?p={page}',
                'detail_endpoint': '/v3/catalog/item/{slug}',
                'items_path': 'payload.records',
                'total_pages_path': 'payload.meta.pages',
                'slug_path': 'code',
                'movie_path': 'payload.film',
                'name_path': 'title',
                'origin_name_path': 'english_title',
                'poster_path': 'artwork.vertical',
                'thumb_path': 'artwork.horizontal',
                'episodes_path': 'payload.streams',
                'ep_name_path': 'label',
                'ep_slug_path': 'key',
                'ep_m3u8_path': 'hls_url',
                'ep_embed_path': 'iframe_url',
                'ep_audio_path': 'track_lang',
                'headers': {'X-Partner-Key': 'secret-demo-token'},
            },
            is_active=True,
        )

        # Dynamic crawlable discovery includes ANY valid public domain without code changes!
        active_nodes = get_active_crawlable_server_nodes()
        self.assertIn(node, active_nodes)

        adapter = ProviderAdapterRegistry.infer_adapter_for_node(node)
        recent_payload = {
            'payload': {
                'meta': {'pages': 7},
                'records': [{'code': 'dune-part-three', 'title': 'Dune 3', 'year': 2026}],
            }
        }
        detail_payload = {
            'payload': {
                'film': {
                    'code': 'dune-part-three',
                    'title': 'Dune: Phần 3',
                    'english_title': 'Dune Messiah',
                    'year': 2026,
                    'type': 'single',
                    'status': 'completed',
                    'artwork': {
                        'vertical': 'posters/dune3-v.webp',
                        'horizontal': 'backdrops/dune3-h.webp',
                    },
                },
                'streams': [
                    {
                        'label': 'Full',
                        'key': 'full',
                        'hls_url': 'https://cdn.newprovider.xyz/dune3/master.m3u8',
                        'iframe_url': '',
                        'track_lang': 'Thuyết Minh',
                    }
                ],
            }
        }

        fake_session = mock.Mock()
        fake_session.get = mock.Mock(side_effect=[_FakeResponse(recent_payload), _FakeResponse(detail_payload)])

        with mock.patch('core.services.security.socket.getaddrinfo', side_effect=_mock_public_dns):
            probe = adapter.test_connection(node, session=fake_session)
            self.assertTrue(probe['ok'])
            self.assertEqual(probe['status_code'], 200)
            self.assertEqual(probe['sample_count'], 1)
            self.assertEqual(probe['adapter_type'], 'generic_json')

            movie, eps = adapter.fetch_movie_detail(node, 'dune-part-three', session=fake_session)

        self.assertIsNotNone(movie)
        self.assertEqual(movie.name, 'Dune: Phần 3')
        self.assertEqual(movie.poster_url, 'https://img.newprovider.xyz/posters/dune3-v.webp')
        self.assertEqual(movie.thumb_url, 'https://img.newprovider.xyz/backdrops/dune3-h.webp')
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0].audio_type, 'Thuyết Minh')
        # Custom header was forwarded
        sent_headers = fake_session.get.call_args_list[0].kwargs['headers']
        self.assertEqual(sent_headers.get('X-Partner-Key'), 'secret-demo-token')

        # SSRF protection strictly blocks private / metadata hosts on generic_json!
        ssrf_node = ServerNode(
            name='Evil SSRF Node',
            code='evil',
            base_url='http://169.254.169.254',
            adapter_type='generic_json',
            is_active=True,
        )
        probe_ssrf = adapter.test_connection(ssrf_node)
        self.assertFalse(probe_ssrf['ok'])
        self.assertEqual(probe_ssrf['status_code'], 0)
        with self.assertRaises(ProviderSSRFError):
            adapter.fetch_recent_page(ssrf_node, page=1)


class Pillar2And3MultiProviderSyncAndMappingTests(TestCase):
    def setUp(self):
        cache.clear()
        ServerNode.objects.all().delete()
        ExternalMovieMapping.objects.all().delete()
        Episode.objects.all().delete()
        EpisodeServer.objects.all().delete()
        Movie.objects.all().delete()
        CrawlLog.objects.all().delete()

        self.node_primary = ServerNode.objects.create(
            name='Server 1 KKPhim',
            code='server-1',
            base_url='https://phimapi.com',
            image_base_url='https://phimimg.com',
            adapter_type='kkphim_v3',
            image_orientation_mode='kkphim_inverted',
            hls_ad_filter_profile='kkphim',
            is_primary_metadata=True,
            priority=1,
            is_active=True,
        )
        self.node_secondary = ServerNode.objects.create(
            name='Server 2 OPhim',
            code='ophim-2',
            base_url='https://ophim1.com',
            image_base_url='https://img.ophim.live/uploads/movies',
            adapter_type='ophim_v1',
            image_orientation_mode='standard',
            hls_ad_filter_profile='none',
            is_primary_metadata=False,
            priority=2,
            is_active=True,
        )

    def test_cross_provider_mapping_primary_metadata_protection_and_404_isolation(self):
        # 1. Primary KKPhim syncs movie with slug='dao-hai-tac' and tmdb_id='37854'
        kk_payload_movie = {
            'name': 'Đảo Hải Tặc (Bản Chuẩn)',
            'origin_name': 'One Piece',
            'slug': 'dao-hai-tac',
            'type': 'hoathinh',
            'status': 'ongoing',
            'year': 1999,
            'description': 'Mô tả gốc từ nguồn chính KKPhim',
            'poster_url': 'https://phimimg.com/upload/op-primary-poster.webp',
            'thumb_url': 'https://phimimg.com/upload/op-primary-thumb.webp',
            'episode_current': 'Tập 2',
            'episode_total': '2',
            'tmdb': {'id': '37854'},
            'modified': {'time': '2026-11-24T08:00:00Z'},
        }
        kk_eps = [
            {
                'server_name': '#Hà Nội (Vietsub)',
                'server_data': [
                    {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://s1.phim1280.tv/op/1.m3u8'},
                    {'name': 'Tập 2', 'slug': 'tap-2', 'link_m3u8': 'https://s1.phim1280.tv/op/2.m3u8'},
                ],
            }
        ]
        m1, res1 = sync_movie_payload(
            'dao-hai-tac',
            kk_payload_movie,
            kk_eps,
            server_node=self.node_primary,
            defer_invalidation=True,
        )
        self.assertTrue(res1.success)
        self.assertEqual(Movie.objects.count(), 1)
        self.assertEqual(m1.sync_status, 'OK')

        # 2. Secondary OPhim syncs SAME movie under a DIFFERENT slug ('vua-hai-tac-one-piece')
        #    with different title/description/poster -> MUST match existing Movie (zero duplicate),
        #    MUST NOT overwrite primary metadata ([B-C13]), and MUST tag EpisodeServer as 'ophim_v1'!
        op_payload_movie = {
            'name': 'Vua Hải Tặc (OPhim Title)',
            'origin_name': 'One Piece',
            'slug': 'vua-hai-tac-one-piece',
            'type': 'hoathinh',
            'status': 'ongoing',
            'year': 1999,
            'description': 'Mô tả từ nguồn phụ OPhim KHÔNG được ghi đè!',
            'poster_url': 'https://img.ophim.live/uploads/movies/op-secondary.jpg',
            'thumb_url': 'https://img.ophim.live/uploads/movies/op-secondary-thumb.jpg',
            'episode_current': 'Tập 1',
            'episode_total': '100',
            'tmdb': {'id': '37854'},
            'modified': {'time': '2026-11-24T12:00:00Z'},
        }
        op_eps = [
            {
                'server_name': 'Vietsub #1',
                'server_data': [
                    {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://vip.opstream16.com/op/1.m3u8'},
                ],
            }
        ]
        m2, res2 = sync_movie_payload(
            'vua-hai-tac-one-piece',
            op_payload_movie,
            op_eps,
            server_node=self.node_secondary,
            defer_invalidation=True,
        )
        self.assertTrue(res2.success)
        self.assertEqual(Movie.objects.count(), 1)
        self.assertEqual(m2._id, m1._id)

        m1.refresh_from_db()
        # [B-C13] Primary metadata & images & sync_status untouched!
        self.assertEqual(m1.name, 'Đảo Hải Tặc (Bản Chuẩn)')
        self.assertEqual(m1.description, 'Mô tả gốc từ nguồn chính KKPhim')
        self.assertEqual(m1.poster_url, 'https://phimimg.com/upload/op-primary-poster.webp')
        self.assertEqual(m1.sync_status, 'OK')

        # Two ExternalMovieMapping rows linked to the same Movie
        self.assertEqual(ExternalMovieMapping.objects.filter(movie=m1).count(), 2)
        op_map = ExternalMovieMapping.objects.get(movie=m1, server_node=self.node_secondary)
        self.assertEqual(op_map.external_slug, 'vua-hai-tac-one-piece')
        self.assertEqual(op_map.episode_count, 1)

        # EpisodeServer tagged cleanly with 'ophim_v1' (NOT forced to 'kkphim')
        op_srv = EpisodeServer.objects.get(movie=m1, server_node=self.node_secondary)
        self.assertEqual(op_srv.source_provider, 'ophim_v1')

        # 3. 404 on Provider B marks ONLY Provider B's mapping 'FAILED', NEVER poisons Movie.sync_status!
        fake_404_session = mock.Mock()
        fake_404_session.get = mock.Mock(return_value=_FakeResponse({'status': False, 'msg': 'Not found'}, status_code=404))
        with mock.patch('core.services.security.socket.getaddrinfo', side_effect=_mock_public_dns):
            fail_res = sync_movie_detail(
                'vua-hai-tac-one-piece',
                client=fake_404_session,
                server_node=self.node_secondary,
                defer_invalidation=True,
            )
        self.assertFalse(fail_res.success)
        op_map.refresh_from_db()
        m1.refresh_from_db()
        self.assertEqual(op_map.sync_status, 'FAILED')
        self.assertEqual(m1.sync_status, 'OK')

    def test_external_movie_mapping_unique_constraints(self):
        movie_a = Movie.objects.create(name='Movie A', slug='movie-a')
        movie_b = Movie.objects.create(name='Movie B', slug='movie-b')
        ExternalMovieMapping.objects.create(
            movie=movie_a,
            server_node=self.node_primary,
            external_slug='ext-slug-1',
        )
        # Same (server_node, external_slug) -> IntegrityError
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ExternalMovieMapping.objects.create(
                    movie=movie_b,
                    server_node=self.node_primary,
                    external_slug='ext-slug-1',
                )
        # Same (movie, server_node) -> IntegrityError
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ExternalMovieMapping.objects.create(
                    movie=movie_a,
                    server_node=self.node_primary,
                    external_slug='ext-slug-2',
                )

    def test_bm13_global_max_movies_and_partial_status(self):
        from core.providers.base import ProviderPageItem, ProviderPageResult

        page_kk = ProviderPageResult(
            page=1,
            total_pages=1,
            total_items=2,
            items=[
                ProviderPageItem(external_slug='m-1', name='M1'),
                ProviderPageItem(external_slug='m-2', name='M2'),
            ],
            adapter_type='kkphim_v3',
        )
        page_op = ProviderPageResult(
            page=1,
            total_pages=1,
            total_items=2,
            items=[
                ProviderPageItem(external_slug='m-3', name='M3'),
                ProviderPageItem(external_slug='m-4', name='M4'),
            ],
            adapter_type='ophim_v1',
        )

        synced_calls: list[tuple[str, str]] = []

        def _fake_sync_detail(slug, server_node=None, defer_invalidation=False):
            synced_calls.append((slug, server_node.code))
            Movie.objects.get_or_create(slug=slug, defaults={'name': slug})
            from core.services.kkphim_sync_service import SyncResult
            return SyncResult(slug=slug, success=True, sync_status='OK', created=True, episodes_synced=1)

        with mock.patch.object(KKPhimV3Adapter, 'fetch_recent_page', return_value=page_kk), \
             mock.patch.object(OPhimV1Adapter, 'fetch_recent_page', side_effect=[page_op, RuntimeError('page 2 timeout')]), \
             mock.patch('core.services.kkphim_sync_service.sync_movie_detail', side_effect=_fake_sync_detail):
            res = run_auto_sync_cycle(pages=2, max_movies=3)

        # Global max_movies=3 across BOTH nodes (2 from KKPhim + 1 from OPhim = 3, NOT 3*2=6!)
        self.assertEqual(len(synced_calls), 3)
        # Because page 2 of OPhim errored while other pages/movies succeeded -> status MUST be 'partial'!
        self.assertEqual(res['status'], 'partial')
        self.assertGreaterEqual(len(res['errors']), 1)

    def test_bh8_ongoing_sweep_skips_local_and_stabilized_completed_movies(self):
        # 1. Purely local/manual movie with status='ongoing' -> MUST be skipped!
        local_movie = Movie.objects.create(
            name='Local Exclusive',
            slug='local-exclusive',
            status='ongoing',
            source_provider='local',
        )
        # 2. Completed movie with episode_total_num mismatch that already stabilized (>=3 unchanged sweeps within 24h)
        stabilized_movie = Movie.objects.create(
            name='Stabilized Completed',
            slug='stabilized-completed',
            status='completed',
            sync_status='INCOMPLETE',
            episode_total_num=24,
            total_episodes=20,
            source_provider='kkphim',
        )
        ExternalMovieMapping.objects.create(
            movie=stabilized_movie,
            server_node=self.node_primary,
            external_slug='stabilized-completed',
            sync_status='INCOMPLETE',
            episode_count=20,
            consecutive_unchanged_sweeps=3,
            last_synced_at=timezone.now() - timedelta(hours=2),
        )
        ExternalMovieMapping.objects.create(
            movie=stabilized_movie,
            server_node=self.node_secondary,
            external_slug='stabilized-completed',
            sync_status='INCOMPLETE',
            episode_count=20,
            consecutive_unchanged_sweeps=3,
            last_synced_at=timezone.now() - timedelta(hours=2),
        )
        # 3. Genuine ongoing crawled movie -> MUST be swept!
        ongoing_movie = Movie.objects.create(
            name='Active Ongoing',
            slug='active-ongoing',
            status='ongoing',
            source_provider='kkphim',
        )
        ExternalMovieMapping.objects.create(
            movie=ongoing_movie,
            server_node=self.node_primary,
            external_slug='active-ongoing-ext',
            sync_status='OK',
            episode_count=5,
            last_synced_at=timezone.now() - timedelta(hours=3),
        )

        called_slugs: list[str] = []

        def _fake_sweep(slug, server_node=None, defer_invalidation=False):
            called_slugs.append(slug)
            from core.services.kkphim_sync_service import SyncResult
            return SyncResult(slug=slug, success=True, sync_status='OK', episodes_synced=1)

        with mock.patch('core.services.kkphim_sync_service.sync_movie_detail', side_effect=_fake_sweep):
            res = run_ongoing_sweep_cycle(limit=50)

        self.assertNotIn('local-exclusive', called_slugs)
        self.assertNotIn('stabilized-completed', called_slugs)
        self.assertIn('active-ongoing-ext', called_slugs)
        self.assertEqual(res['skipped_stabilized'], 2)


class HlsProfileAndCacheAndCliSafetyTests(TestCase):
    def setUp(self):
        cache.clear()
        ServerNode.objects.all().delete()
        Episode.objects.all().delete()
        EpisodeServer.objects.all().delete()
        Movie.objects.all().delete()
        CrawlLog.objects.all().delete()

    def test_hls_ad_filter_respects_profile_and_preserves_non_kkphim_convert_paths(self):
        # Non-KKPhim HLS provider legitimately serving playlist + segments under /convert/
        non_kk_base = 'https://vod.partnercdn.io/movies/convert/index.m3u8'
        playlist = (
            "#EXTM3U\n"
            "#EXT-X-VERSION:3\n"
            "#EXT-X-TARGETDURATION:6\n"
            "#EXTINF:6.0,\nseg001.ts\n"
            "#EXTINF:6.0,\nseg002.ts\n"
            "#EXT-X-ENDLIST"
        )
        out_auto = clean_media_m3u8(playlist, non_kk_base, rewrite_key=False, profile='auto')
        self.assertIn('https://vod.partnercdn.io/movies/convert/seg001.ts', out_auto)
        self.assertIn('https://vod.partnercdn.io/movies/convert/seg002.ts', out_auto)

        # Explicit profile='none' preserves even /convertv8/ and skips ad removal
        kk_playlist = (
            "#EXTM3U\n#EXT-X-VERSION:3\n"
            "#EXTINF:4.0,\nhttps://s1.phim1280.tv/hls/seg1.ts\n"
            "#EXT-X-DISCONTINUITY\n"
            "#EXTINF:4.0,\nhttps://s1.phim1280.tv/hls/convertv8/seg2.ts\n"
            "#EXT-X-ENDLIST"
        )
        out_none = clean_media_m3u8(kk_playlist, 'https://s1.phim1280.tv/hls/index.m3u8', rewrite_key=False, profile='none')
        self.assertIn('/convertv8/seg2.ts', out_none)

        # Explicit profile='kkphim' restores /convertv8/ cleanly
        out_kk = clean_media_m3u8(kk_playlist, 'https://s1.phim1280.tv/hls/index.m3u8', rewrite_key=False, profile='kkphim')
        self.assertNotIn('/convertv8/', out_kk)
        self.assertIn('https://s1.phim1280.tv/hls/seg2.ts', out_kk)

    def test_bh10_crawler_resync_single_movie_invalidates_sn_versioned_cache_keys(self):
        node = ServerNode.objects.create(
            name='Server 1',
            code='server-1',
            base_url='https://phimapi.com',
            adapter_type='kkphim_v3',
            is_active=True,
        )
        movie = Movie.objects.create(name='Cache Bug Test', slug='cache-bug-test')
        sn_ver = bump_server_nodes_version()
        self.assertEqual(get_server_nodes_version(), sn_ver)

        sn_key = f"movie_detail_v5_p0_sn{sn_ver}_cache-bug-test"
        cache.set(sn_key, {'stale': True}, timeout=300)
        self.assertIsNotNone(cache.get(sn_key))

        from core.services.kkphim_sync_service import SyncResult
        with mock.patch(
            'core.services.kkphim_sync_service.sync_movie_detail',
            return_value=SyncResult(slug='cache-bug-test', success=True, sync_status='OK', movie_id=str(movie._id)),
        ):
            ok = ZeroCostMovieCrawler().resync_single_movie(str(movie._id))

        self.assertTrue(ok)
        self.assertIsNone(cache.get(sn_key))

    def test_bh7_resync_active_servers_aborts_safely_when_no_active_or_unreachable_nodes(self):
        # Create an inactive crawl node + an active manual node + existing episodes
        disabled_node = ServerNode.objects.create(
            name='Disabled KK',
            code='server-1',
            base_url='https://phimapi.com',
            adapter_type='kkphim_v3',
            is_active=False,
        )
        manual_node = ServerNode.objects.create(
            name='Manual R2',
            code='manual-r2',
            adapter_type='manual',
            is_active=True,
        )
        movie = Movie.objects.create(name='Protected Movie', slug='protected-movie', status='completed')
        ep_kk = Episode.objects.create(
            movie=movie,
            server_node=disabled_node,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            raw_m3u8_url='https://cdn.example.com/ep1.m3u8',
            is_active=True,
            is_manual=False,
        )
        ep_manual = Episode.objects.create(
            movie=movie,
            server_node=manual_node,
            audio_type='Vietsub',
            season=1,
            number=2,
            slug='tap-2',
            raw_m3u8_url='https://r2.meophim.vip/ep2.m3u8',
            is_active=True,
            is_manual=False,
        )

        # Case 1: ZERO active crawlable ServerNodes -> MUST ABORT safely, leaving ALL episodes untouched!
        res_empty = ResyncCommand().run_resync(clean_legacy=True, ongoing_only=True)
        self.assertTrue(res_empty['aborted'])
        self.assertEqual(res_empty['abort_reason'], 'no_active_crawlable_nodes')
        ep_kk.refresh_from_db()
        ep_manual.refresh_from_db()
        self.assertTrue(ep_kk.is_active)
        self.assertTrue(ep_manual.is_active)
        # CrawlLog recorded for CLI run ([B-L7])
        self.assertTrue(CrawlLog.objects.filter(_id=res_empty['log_id'], trigger='cli_resync', status='failed').exists())

        # Case 2: Active crawlable node exists, BUT reachability probe fails -> MUST ABORT BEFORE touching episodes!
        disabled_node.is_active = True
        disabled_node.save(update_fields=['is_active'])
        with mock.patch.object(
            KKPhimV3Adapter,
            'test_connection',
            return_value={'ok': False, 'status_code': 503, 'latency_ms': 100, 'sample_count': 0, 'adapter_type': 'kkphim_v3', 'message': 'Upstream down'},
        ):
            res_down = ResyncCommand().run_resync(ongoing_only=True, clean_legacy=True, verify_reachability=True)
        self.assertTrue(res_down['aborted'])
        self.assertEqual(res_down['abort_reason'], 'no_reachable_nodes')
        ep_kk.refresh_from_db()
        ep_manual.refresh_from_db()
        self.assertTrue(ep_kk.is_active)
        self.assertTrue(ep_manual.is_active)

    def test_bm14_resync_servers_deleted_counts_servers_not_cascade_episodes(self):
        ServerNode.objects.create(
            name='Active KK',
            code='server-1',
            base_url='https://phimapi.com',
            adapter_type='kkphim_v3',
            is_active=True,
        )
        movie = Movie.objects.create(name='Cascade Count Movie', slug='cascade-count-movie')
        # 1 legacy nguonc EpisodeServer owning 3 non-nguonc-url Episodes -> deleting the server cascades 3 episodes
        legacy_srv = EpisodeServer.objects.create(
            movie=movie,
            server_node=None,
            audio_type='Vietsub',
            server_name='Legacy NguonC',
            source_provider='nguonc',
        )
        for i in range(1, 4):
            Episode.objects.create(
                movie=movie,
                server=legacy_srv,
                server_node=None,
                audio_type='Vietsub',
                season=1,
                number=i,
                slug=f'tap-{i}',
                raw_m3u8_url=f'https://other.cdn.example.com/{i}.m3u8',
                is_active=True,
            )

        res = ResyncCommand().run_resync(clean_legacy=True)
        self.assertFalse(res['aborted'])
        # Exact EpisodeServer count = 1 (NOT 4 including 3 cascaded episodes!)
        self.assertEqual(res['clean_stats']['servers_deleted'], 1)
        self.assertTrue(CrawlLog.objects.filter(_id=res['log_id'], trigger='cli_resync', status='success').exists())


class AppsTasksAndSignalsReliabilityTests(TestCase):
    def setUp(self):
        cache.clear()
        CrawlLog.objects.all().delete()
        SystemSetting.objects.all().delete()
        ServerNode.objects.all().delete()
        Movie.objects.all().delete()

    def test_bh5_apps_never_spawns_daemon_for_management_commands_and_uses_mutex_and_log(self):
        for cmd in (
            'createsuperuser',
            'dumpdata',
            'loaddata',
            'migrate',
            'makemigrations',
            'collectstatic',
            'shell',
            'test',
            'check',
            'any_custom_cli_cmd',
        ):
            self.assertFalse(
                _should_start_auto_sync_worker(argv=['manage.py', cmd], environ={'ENABLE_IN_PROCESS_CRAWLER': 'True'}),
                f"In-process daemon MUST NOT start for manage.py {cmd}",
            )

        # Allowed ONLY for runserver with --noreload or RUN_MAIN=true
        self.assertTrue(
            _should_start_auto_sync_worker(
                argv=['manage.py', 'runserver', '--noreload'],
                environ={'ENABLE_IN_PROCESS_CRAWLER': 'True'},
            )
        )
        self.assertFalse(
            _should_start_auto_sync_worker(
                argv=['manage.py', 'runserver'],
                environ={'ENABLE_IN_PROCESS_CRAWLER': 'True', 'RUN_MAIN': ''},
            )
        )

        # In-process iteration respects global crawler mutex & writes CrawlLog(trigger='auto_inproc')
        with acquire_crawler_mutex(CRAWLER_GLOBAL_LOCK_NAME, ttl=60):
            locked_res = _run_in_process_auto_sync_iteration()
            self.assertEqual(locked_res['status'], 'locked')

        with mock.patch(
            'core.services.kkphim_sync_service.run_auto_sync_cycle',
            return_value={'status': 'success', 'created_count': 1, 'updated_count': 0, 'episodes_count': 5, 'errors': []},
        ):
            ok_res = _run_in_process_auto_sync_iteration()
            self.assertEqual(ok_res['status'], 'success')
            log = CrawlLog.objects.get(_id=ok_res['log_id'])
            self.assertEqual(log.trigger, 'auto_inproc')
            self.assertEqual(log.status, 'success')
            self.assertEqual(log.episodes_count, 5)

    def test_bc11_and_bh6_tasks_honor_dynamic_settings_and_recover_stale_crawl_logs(self):
        # [B-H6] Stale running CrawlLog recovered when mutex is not held
        stale_log = CrawlLog.objects.create(
            trigger='auto_fast',
            sources='phimapi',
            pages=3,
            status='running',
        )
        CrawlLog.objects.filter(_id=stale_log._id).update(
            started_at=timezone.now() - timedelta(minutes=30),
        )
        recovered = recover_stale_crawl_logs(stale_after_seconds=900)
        self.assertEqual(recovered, 1)
        stale_log.refresh_from_db()
        self.assertEqual(stale_log.status, 'failed')
        self.assertIsNotNone(stale_log.finished_at)

        # [B-C11] Dynamic SystemSetting crawler_pages & crawler_interval_minutes honored!
        SystemSetting.objects.create(key='crawler_pages', value='6')
        SystemSetting.objects.create(key='crawler_interval_minutes', value='30')

        with mock.patch(
            'core.services.kkphim_sync_service.run_auto_sync_cycle',
            return_value={'status': 'success', 'created_count': 1, 'updated_count': 0, 'episodes_count': 2, 'errors': []},
        ) as mock_run:
            first_res = auto_sync_fast_feed_task()
            self.assertEqual(first_res['status'], 'success')
            self.assertEqual(first_res['pages'], 6)
            mock_run.assert_called_once_with(pages=6)

            # Second periodic invocation within 30-min interval -> throttled!
            second_res = auto_sync_fast_feed_task()
            self.assertEqual(second_res['status'], 'throttled_interval')
            self.assertEqual(mock_run.call_count, 1)

            # force=True bypasses interval throttle
            forced_res = auto_sync_fast_feed_task(pages=2, force=True)
            self.assertEqual(forced_res['status'], 'success')
            self.assertEqual(mock_run.call_count, 2)

    def test_bm9_suppress_backdrop_scan_trigger_during_bulk_sync(self):
        with mock.patch('core.services.hero_scanner.dispatch_scan_movie') as mock_scan:
            with suppress_backdrop_scan_trigger():
                with self.captureOnCommitCallbacks(execute=True):
                    Movie.objects.create(
                        name='Bulk Crawled Movie',
                        slug='bulk-crawled-movie',
                        backdrop_url='https://image.tmdb.org/t/p/original/bulk.jpg',
                    )
            self.assertEqual(mock_scan.call_count, 0)

            # Outside suppression context, normal admin edit still triggers backdrop scan
            with self.captureOnCommitCallbacks(execute=True):
                Movie.objects.create(
                    name='Manual Admin Movie',
                    slug='manual-admin-movie',
                    backdrop_url='https://image.tmdb.org/t/p/original/manual.jpg',
                )
            self.assertEqual(mock_scan.call_count, 1)

    @override_settings(SERVER_ROLE='all', EDGE_SYNC_URL='', EDGE_INTERNAL_URL='')
    def test_bh9_sync_signals_trigger_isr_revalidation_in_server_role_all(self):
        with mock.patch(
            'core.services.revalidation_service.trigger_nextjs_revalidation',
            return_value=True,
        ) as mock_reval:
            ok = _dispatch_edge_async(
                cache_keys=['movie_detail_v5_p0_demo'],
                revalidate_paths=['/', '/movie/demo'],
                tags=['movie'],
                scope='movie:bh9-test',
            )
        self.assertTrue(ok)
        mock_reval.assert_called_once_with(paths=['/', '/movie/demo'], tags=['movie'])
