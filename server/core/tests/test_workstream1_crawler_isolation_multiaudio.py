"""
Workstream 1 Tests:
1. dispatch_server_crawl_job immediate daemon thread fallback without Celery/Redis hang + startServerCrawl 201.
2. New ServerNode auto-cloning Server 1 ad-filter profile, duplicate code handling, OPhim/NguonC http->https & embed m3u8 extraction, and /px/hls/m/ routing.
3. MovieDetailSerializer separate server_sections with independent episode counts for Server 1 vs Server 2 + addSourceToEpisode number-first lookup.
4. Multi-audio mismatch (Vietsub=40, Lồng Tiếng=23) detection & backfill to 40/40/40 across sync_movie_payload, missing-episode sweep, ongoing sweep, and repair task.
"""

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import (
    Episode,
    EpisodeServer,
    ExternalMovieMapping,
    Movie,
    ServerCrawlJob,
    ServerNode,
)
from core.providers.base import NormalizedEpisode, NormalizedMovie
from core.providers.nguonc import NguonCAdapter
from core.providers.ophim import OPhimV1Adapter
from core.serializers import MovieDetailSerializer, build_episode_servers_payload
from core.services.full_crawl_engine import FullCatalogSyncEngine
from core.services.hls_ad_filter import clean_m3u8_manifest_text
from core.services.kkphim_sync_service import (
    run_ongoing_sweep_cycle,
    sync_movie_payload,
)
from core.tasks import dispatch_server_crawl_job, repair_incomplete_movies_task

User = get_user_model()


def _admin_headers(user) -> dict:
    tok = RefreshToken.for_user(user)
    return {'HTTP_AUTHORIZATION': f'Bearer {str(tok.access_token)}'}


class Workstream1Tests(TestCase):
    def setUp(self):
        cache.clear()
        Episode.objects.all().delete()
        EpisodeServer.objects.all().delete()
        ExternalMovieMapping.objects.all().delete()
        ServerCrawlJob.objects.all().delete()
        ServerNode.objects.all().delete()
        Movie.objects.all().delete()

        self.admin = User.objects.create_superuser(
            username='ws1_admin',
            email='ws1_admin@example.com',
            password='Password123!',
        )
        self.client = APIClient()
        self.headers = _admin_headers(self.admin)

    def test_1_dispatch_server_crawl_job_falls_back_to_daemon_thread_when_celery_offline(self):
        """
        When Celery/Redis is offline, dispatch_server_crawl_job MUST NOT call .delay(),
        must launch a daemon thread targeting _execute_server_crawl_job(job_id) (1 arg),
        and startServerCrawl must return 201 immediately.
        """
        node = ServerNode.ensure_server_1()
        job = ServerCrawlJob.objects.create(node=node, crawl_mode='full', status='pending')

        with mock.patch('core.tasks._is_celery_worker_active', return_value=False), \
             mock.patch('core.tasks.run_server_crawl_job_task.delay') as mock_delay, \
             mock.patch('core.tasks._execute_server_crawl_job') as mock_exec:
            fake_thread = mock.MagicMock()
            with mock.patch('threading.Thread', return_value=fake_thread) as mock_thread_cls:
                res = dispatch_server_crawl_job(job.pk)

        self.assertIsNone(res)
        mock_delay.assert_not_called()
        mock_thread_cls.assert_called_once()
        call_kwargs = mock_thread_cls.call_args.kwargs
        self.assertEqual(call_kwargs['args'], (job.pk,))
        self.assertTrue(call_kwargs['daemon'])
        fake_thread.start.assert_called_once()

        # Verify calling the target directly works with 1 arg (no bind=True 3-arg TypeError)
        with mock.patch('core.services.full_crawl_engine.FullCatalogSyncEngine.run', return_value={'status': 'completed'}) as mock_run:
            from core.tasks import _execute_server_crawl_job
            out = _execute_server_crawl_job(job.pk)
        self.assertEqual(out['status'], 'completed')
        mock_run.assert_called_once()
        mock_exec.assert_not_called()

        # Verify startServerCrawl returns 201 immediately without blocking on Redis
        with mock.patch('core.tasks._is_celery_worker_active', return_value=False), \
             mock.patch('core.tasks.run_server_crawl_job_task.delay') as mock_delay2, \
             mock.patch('threading.Thread', return_value=mock.MagicMock()):
            resp = self.client.post(
                f'/api/admin/servers/{node._id}/crawl/',
                {'mode': 'full', 'reverse': True, 'max_pages': 2},
                format='json',
                **self.headers,
            )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        mock_delay2.assert_not_called()

    @mock.patch('core.views.admin_suite_views.is_safe_public_url', return_value=True)
    def test_2_new_server_node_clones_server1_ad_filter_and_routes_hls_proxy(self, _mock_safe):
        """
        Server 1 uses active ad-filter profile ('kkphim_strict'); newly saved Server 2
        auto-clones Server 1's ad-filter profile, deduplicates duplicate code cleanly,
        defaults server_type to 'direct_hls' for API adapters, and routes HLS through /px/hls/m/.
        """
        s1 = ServerNode.ensure_server_1()
        self.assertEqual(s1.hls_ad_filter_profile, 'kkphim_strict')

        # Create Server 2 with adapter_type='ophim_v1' and profile='auto' -> clones Server 1
        resp2 = self.client.post(
            '/api/admin-suite/servers/save/',
            {
                'name': 'Server 2 OPhim',
                'code': 'server-2',
                'adapter_type': 'ophim_v1',
                'base_url': 'https://ophim1.com',
                'hls_ad_filter_profile': 'auto',
                'priority': 2,
            },
            format='json',
            **self.headers,
        )
        self.assertEqual(resp2.status_code, status.HTTP_200_OK, resp2.data)
        s2 = ServerNode.objects.get(_id=resp2.data['_id'])
        self.assertEqual(s2.hls_ad_filter_profile, 'kkphim_strict')
        self.assertEqual(s2.server_type, 'direct_hls')

        # Creating another ServerNode with colliding code='server-2' auto-suffixes cleanly (no 500 IntegrityError)
        resp_dup = self.client.post(
            '/api/admin-suite/servers/save/',
            {
                'name': 'Server 2 Mirror',
                'code': 'server-2',
                'adapter_type': 'nguonc_v1',
                'base_url': 'https://phim.nguonc.com',
                'priority': 3,
            },
            format='json',
            **self.headers,
        )
        self.assertEqual(resp_dup.status_code, status.HTTP_200_OK, resp_dup.data)
        s3 = ServerNode.objects.get(_id=resp_dup.data['_id'])
        self.assertEqual(s3.code, 'server-2-2')
        self.assertEqual(s3.hls_ad_filter_profile, 'kkphim_strict')

        # OPhim & NguonC upgrade http:// -> https:// for m3u8 and extract .m3u8 from embed
        ophim_adapter = OPhimV1Adapter()
        op_payload = {
            'status': True,
            'movie': {'name': 'OPhim Film', 'slug': 'ophim-film', 'type': 'single', 'status': 'completed'},
            'episodes': [
                {
                    'server_name': 'Vietsub #1',
                    'server_data': [
                        {
                            'name': 'Full',
                            'slug': 'full',
                            'link_m3u8': 'http://vip.opstream90.com/2026/film/index.m3u8',
                            'link_embed': 'https://player.opstream.net/embed/1',
                        },
                        {
                            'name': 'Tập 2',
                            'slug': 'tap-2',
                            'link_m3u8': '',
                            'link_embed': 'https://player.opstream.net/?url=http://vip.opstream90.com/2026/film/ep2.m3u8',
                        },
                    ],
                }
            ],
        }
        with mock.patch.object(ophim_adapter, '_fetch_json', return_value=op_payload):
            _, op_eps = ophim_adapter.fetch_movie_detail(s2, 'ophim-film')
        self.assertEqual(op_eps[0].m3u8_url, 'https://vip.opstream90.com/2026/film/index.m3u8')
        self.assertEqual(op_eps[1].m3u8_url, 'https://vip.opstream90.com/2026/film/ep2.m3u8')

        nguonc_adapter = NguonCAdapter()
        nc_payload = {
            'status': 'success',
            'movie': {
                'name': 'NguonC Film',
                'slug': 'nguonc-film',
                'episodes': [
                    {
                        'server_name': 'Vietsub #1',
                        'items': [
                            {
                                'name': 'Tập 1',
                                'slug': 'tap-1',
                                'm3u8': 'http://streamc.customcdn.org/hls/1.m3u8',
                                'embed': 'https://embed.customcdn.org/1',
                            }
                        ],
                    }
                ],
            },
        }
        with mock.patch.object(nguonc_adapter, '_fetch_json', return_value=nc_payload):
            _, nc_eps = nguonc_adapter.fetch_movie_detail(s3, 'nguonc-film')
        self.assertEqual(nc_eps[0].m3u8_url, 'https://streamc.customcdn.org/hls/1.m3u8')

        # build_episode_servers_payload routes Server 2's HLS (even extracted from embed) via /px/hls/m/
        node_streams = {
            str(s2._id): {
                'm3u8': [],
                'mp4': [],
                'embed': ['https://player.opstream.net/?url=https://vip.opstream90.com/2026/film/ep2.m3u8'],
            }
        }
        servers = build_episode_servers_payload(
            [],
            [],
            active_nodes=[{'_id': str(s2._id), 'name': s2.name, 'code': s2.code, 'server_type': 'direct_hls', 'priority': 2}],
            node_streams=node_streams,
        )
        self.assertEqual(len(servers), 1)
        self.assertEqual(servers[0]['stream_type'], 'hls')
        self.assertIn('/px/hls/m/', servers[0]['playback_url'])

        # clean_m3u8_manifest_text with kkphim_strict strips cross-domain ad blocks & strong ad tokens
        dirty_m3u8 = (
            "#EXTM3U\n#EXT-X-VERSION:3\n"
            "#EXTINF:4.0,\nhttps://vip.opstream90.com/hls/seg001.ts\n"
            "#EXTINF:4.0,\nhttps://vip.opstream90.com/hls/seg002.ts\n"
            "#EXTINF:4.0,\nhttps://vip.opstream90.com/hls/seg003.ts\n"
            "#EXT-X-DISCONTINUITY\n"
            "#EXTINF:5.0,\nhttps://ad-cdn.otherdomain.xyz/hls/promo_01.ts\n"
            "#EXTINF:5.0,\nhttps://vip.opstream90.com/ads/8xbet/banner.ts\n"
            "#EXT-X-DISCONTINUITY\n"
            "#EXTINF:4.0,\nhttps://vip.opstream90.com/hls/seg004.ts\n"
            "#EXT-X-ENDLIST"
        )
        cleaned = clean_m3u8_manifest_text(
            dirty_m3u8,
            source_m3u8_url='https://vip.opstream90.com/hls/index.m3u8',
            profile='kkphim_strict',
        )
        self.assertNotIn('otherdomain.xyz', cleaned)
        self.assertNotIn('8xbet', cleaned)
        self.assertIn('seg004.ts', cleaned)

    def test_3_movie_detail_serializer_separate_server_sections_and_manual_upsert(self):
        """
        MovieDetailSerializer outputs separate server_sections with independent episode counts
        (Server 1 = 40 eps, Server 2 = 45 eps) and isolated per-section servers.
        addSourceToEpisode looks up by (movie, server_node, audio_type, season, number) first.
        """
        s1 = ServerNode.objects.create(
            name='Server 1 VIP', code='server-1', server_type='direct_hls',
            display_badge='VIP', priority=1, is_active=True, hls_ad_filter_profile='kkphim_strict',
        )
        s2 = ServerNode.objects.create(
            name='Server 2 OPhim', code='server-2', server_type='direct_hls',
            display_badge='OPHIM', priority=2, is_active=True, hls_ad_filter_profile='kkphim_strict',
        )
        movie = Movie.objects.create(
            name='Dual Server Series', slug='dual-server-series', type='series', isMovie=False, is_published=True,
        )
        es1 = EpisodeServer.objects.create(
            movie=movie, server_node=s1, audio_type='Vietsub', server_name='Vietsub', source_provider='kkphim_v3', priority=1,
        )
        es2 = EpisodeServer.objects.create(
            movie=movie, server_node=s2, audio_type='Vietsub', server_name='Vietsub', source_provider='ophim_v1', priority=2,
        )

        Episode.objects.bulk_create([
            Episode(
                movie=movie, server=es1, server_node=s1, audio_type='Vietsub',
                season=1, number=i, slug=f'tap-{i}', name=f'Tập {i}',
                raw_m3u8_url=f'https://s1.example.com/ep{i}.m3u8', is_active=True,
            )
            for i in range(1, 41)
        ])
        Episode.objects.bulk_create([
            Episode(
                movie=movie, server=es2, server_node=s2, audio_type='Vietsub',
                season=1, number=i, slug=f'ep-{i}', name=f'Tập {i}',
                raw_m3u8_url=f'https://s2.example.com/ep{i}.m3u8', is_active=True,
            )
            for i in range(1, 46)
        ])

        cache.clear()
        data = MovieDetailSerializer(movie).data
        sections = data['server_sections']
        self.assertEqual(len(sections), 2)
        self.assertEqual(sections[0]['server_id'], str(s1._id))
        self.assertEqual(sections[0]['name'], 'Server 1 VIP')
        self.assertEqual(sections[0]['episode_count'], 40)
        self.assertEqual(len(sections[0]['episodes']), 40)
        self.assertEqual(
            {sv['server_id'] for sv in sections[0]['episodes'][0]['servers']},
            {str(s1._id)},
        )
        self.assertIn('/px/hls/m/', sections[0]['episodes'][0]['servers'][0]['playback_url'])

        self.assertEqual(sections[1]['server_id'], str(s2._id))
        self.assertEqual(sections[1]['name'], 'Server 2 OPhim')
        self.assertEqual(sections[1]['episode_count'], 45)
        self.assertEqual(len(sections[1]['episodes']), 45)
        self.assertEqual(
            {sv['server_id'] for sv in sections[1]['episodes'][0]['servers']},
            {str(s2._id)},
        )
        self.assertIn('/px/hls/m/', sections[1]['episodes'][0]['servers'][0]['playback_url'])

        # addSourceToEpisode on Server 2 ep=1 (which has slug='ep-1', not 'tap-1') must update cleanly, no IntegrityError
        r_upd = self.client.post(
            f'/api/admin-suite/movies/{movie._id}/sources/',
            {
                'season': 1,
                'number': 1,
                'server_node_id': str(s2._id),
                'audio_type': 'Vietsub',
                'server_name': 'Vietsub',
                'url': 'https://s2.example.com/ep1-fixed.m3u8',
            },
            format='json',
            **self.headers,
        )
        self.assertEqual(r_upd.status_code, status.HTTP_201_CREATED, r_upd.data)
        self.assertEqual(Episode.objects.filter(movie=movie, server_node=s2, season=1, number=1).count(), 1)

    def test_4_multi_audio_mismatch_detected_and_backfilled(self):
        """
        Movie with Vietsub=40 and Lồng Tiếng=23 is NOT frozen at sync_status='OK',
        is detected by FullCatalogSyncEngine._run_missing_episodes() (even if movie.sync_status=='OK'),
        run_ongoing_sweep_cycle, and repair_incomplete_movies_task, and is backfilled to 40/40/40.
        """
        s1 = ServerNode.ensure_server_1()

        partial_movie_payload = {
            'name': 'Multi Audio Epic',
            'slug': 'multi-audio-epic',
            'type': 'series',
            'status': 'completed',
            'year': 2026,
            'episode_current': 'Hoàn Tất (40/40)',
            'episode_total': '40',
        }
        partial_eps = [
            {
                'server_name': '#Hà Nội (Vietsub)',
                'server_data': [
                    {'name': f'Tập {i}', 'slug': f'tap-{i}', 'link_m3u8': f'https://cdn.example.com/vs/{i}.m3u8'}
                    for i in range(1, 41)
                ],
            },
            {
                'server_name': '#Hà Nội (Lồng Tiếng)',
                'server_data': [
                    {'name': f'Tập {i}', 'slug': f'tap-{i}', 'link_m3u8': f'https://cdn.example.com/lt/{i}.m3u8'}
                    for i in range(1, 24)
                ],
            },
        ]
        movie, res_partial = sync_movie_payload(
            'multi-audio-epic',
            partial_movie_payload,
            partial_eps,
            server_node=s1,
            defer_invalidation=True,
        )
        self.assertIsNotNone(movie)
        self.assertEqual(res_partial.sync_status, 'INCOMPLETE')
        movie.refresh_from_db()
        self.assertEqual(movie.sync_status, 'INCOMPLETE')

        # Even if an old DB row was previously frozen as sync_status='OK' with consecutive_unchanged_sweeps=5
        Movie.objects.filter(pk=movie.pk).update(sync_status='OK', total_episodes=40, episode_total_num=40)
        ExternalMovieMapping.objects.filter(movie=movie, server_node=s1).update(
            sync_status='OK', consecutive_unchanged_sweeps=5, last_synced_at=timezone.now() - timedelta(hours=1),
        )

        # Verify FullCatalogSyncEngine._run_missing_episodes() detects & backfills to 40/40/40
        full_norm_movie = NormalizedMovie(
            external_slug='multi-audio-epic',
            name='Multi Audio Epic',
            movie_type='series',
            status='completed',
            episode_current='Hoàn Tất (40/40)',
            episode_total='40',
        )
        full_norm_eps = (
            [
                NormalizedEpisode(
                    name=f'Tập {i}', slug=f'tap-{i}', number=i, audio_type='Vietsub',
                    server_name='#Hà Nội (Vietsub)', m3u8_url=f'https://cdn.example.com/vs/{i}.m3u8',
                )
                for i in range(1, 41)
            ]
            + [
                NormalizedEpisode(
                    name=f'Tập {i}', slug=f'tap-{i}', number=i, audio_type='Thuyết Minh',
                    server_name='#Hà Nội (Thuyết Minh)', m3u8_url=f'https://cdn.example.com/tm/{i}.m3u8',
                )
                for i in range(1, 41)
            ]
            + [
                NormalizedEpisode(
                    name=f'Tập {i}', slug=f'tap-{i}', number=i, audio_type='Lồng Tiếng',
                    server_name='#Hà Nội (Lồng Tiếng)', m3u8_url=f'https://cdn.example.com/lt/{i}.m3u8',
                )
                for i in range(1, 41)
            ]
        )

        engine = FullCatalogSyncEngine(node=s1, crawl_mode='missing_episodes', request_delay=0.0)
        with mock.patch.object(engine.adapter, 'fetch_movie_detail', return_value=(full_norm_movie, full_norm_eps)):
            summary = engine.run()

        self.assertEqual(summary['status'], 'completed')
        self.assertGreaterEqual(summary['items_success'], 1)
        movie.refresh_from_db()
        self.assertEqual(movie.sync_status, 'OK')
        self.assertEqual(Episode.objects.filter(movie=movie, server_node=s1, audio_type='Vietsub').count(), 40)
        self.assertEqual(Episode.objects.filter(movie=movie, server_node=s1, audio_type='Thuyết Minh').count(), 40)
        self.assertEqual(Episode.objects.filter(movie=movie, server_node=s1, audio_type='Lồng Tiếng').count(), 40)

        # Also verify run_ongoing_sweep_cycle & repair_incomplete_movies_task include mismatched OK movies
        Episode.objects.filter(movie=movie, server_node=s1, audio_type='Lồng Tiếng', number__gt=23).delete()
        Movie.objects.filter(pk=movie.pk).update(sync_status='OK')
        ExternalMovieMapping.objects.filter(movie=movie, server_node=s1).update(consecutive_unchanged_sweeps=0)

        swept_slugs = []

        def _fake_sync(slug, server_node=None, defer_invalidation=False):
            swept_slugs.append(slug)
            from core.services.kkphim_sync_service import SyncResult
            return SyncResult(slug=slug, success=True, sync_status='OK', episodes_synced=40)

        with mock.patch('core.services.kkphim_sync_service.sync_movie_detail', side_effect=_fake_sync):
            run_ongoing_sweep_cycle(limit=20)
            rep_res = repair_incomplete_movies_task(limit=20)
        self.assertIn('multi-audio-epic', swept_slugs)
        self.assertIn('multi-audio-epic', rep_res['slugs'])
