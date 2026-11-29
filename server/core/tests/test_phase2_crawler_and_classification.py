import io
import json
import os
import socket
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.db import OperationalError, connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from urllib3.util.retry import Retry

from core.models import CrawlCheckpoint, Episode, EpisodeServer, Movie, SlugRedirect, SystemSetting


class Phase2KKPhimSyncHardeningTests(TestCase):
    def setUp(self):
        cache.clear()

    @mock.patch('core.services.kkphim_sync_service.socket.getaddrinfo', side_effect=socket.gaierror('DNS failed'))
    def test_validate_kkphim_url_fails_closed_on_dns_gaierror(self, _mock_dns):
        from core.services.kkphim_sync_service import SSRFBlockedError, validate_kkphim_url

        with self.assertRaises(SSRFBlockedError):
            validate_kkphim_url('https://phimapi.com/phim/test-slug')

    def test_slug_validation_allows_dots_underscores_and_rejects_traversal(self):
        from core.services.kkphim_sync_service import SyncResult, is_valid_slug, sync_movie_detail

        self.assertTrue(is_valid_slug('phim-2.0_special'))
        self.assertTrue(is_valid_slug('  Cyberpunk_2077.S2  '))
        for bad in ('', '   ', '../secret', '.hidden', 'a..b', 'foo/bar', 'foo\\bar', 'slug!'):
            self.assertFalse(is_valid_slug(bad), f"Expected invalid slug: {bad!r}")

        res = sync_movie_detail('..bad')
        self.assertIsInstance(res, SyncResult)
        self.assertFalse(res.success)
        self.assertEqual(res.sync_status, 'FAILED')

    def test_invalidate_movie_detail_cache_no_name_error_and_bumps_catalog_version(self):
        from core.services.kkphim_sync_service import _invalidate_movie_detail_cache

        movie_id = '11111111-1111-1111-1111-111111111111'
        slug = 'cache-test-movie'
        for key in (
            f'movie_detail_v5_{movie_id}',
            f'movie_detail_v5_{slug}',
            f'movie_detail_v5_p0_{movie_id}',
            f'movie_detail_v5_p1_{movie_id}',
            f'movie_detail_v5_p0_{slug}',
            f'movie_detail_v5_p1_{slug}',
            f'movie_detail_v4_{movie_id}',
            f'movie_detail_v4_{slug}',
        ):
            cache.set(key, {'cached': True}, timeout=60)
        cache.set('movie_catalog_version', 100, timeout=60)

        ret = _invalidate_movie_detail_cache(movie_id, slug)
        self.assertIsNone(ret)
        self.assertIsNone(cache.get(f'movie_detail_v5_p0_{slug}'))
        self.assertIsNone(cache.get(f'movie_detail_v5_p1_{slug}'))
        self.assertIsNone(cache.get(f'movie_detail_v4_{slug}'))
        self.assertGreater(int(cache.get('movie_catalog_version') or 0), 100)

        # Even if cache backend raises OperationalError, must NEVER raise NameError or return SyncResult
        with mock.patch('core.services.kkphim_sync_service.cache.delete_many', side_effect=OperationalError('cache boom')):
            ret_err = _invalidate_movie_detail_cache(movie_id, slug)
        self.assertIsNone(ret_err)

    def test_multi_server_deterministic_priority_and_is_manual_preserved(self):
        from core.services.kkphim_sync_service import compute_server_priority, sync_movie_detail

        self.assertEqual(compute_server_priority('#Hà Nội (Vietsub)', 9), 1)
        self.assertEqual(compute_server_priority('#Hà Nội (Thuyết Minh)', 9), 2)
        self.assertEqual(compute_server_priority('#Hà Nội (Lồng Tiếng)', 9), 3)
        self.assertEqual(compute_server_priority('Server Backup', 4), 14)

        mock_client = mock.Mock()
        # Intentionally list Lồng Tiếng BEFORE Vietsub to prove deterministic priority wins over payload & alpha order
        mock_client.get_json.return_value = {
            'status': True,
            'movie': {
                'name': 'Multi Server Drama',
                'slug': 'multi-server-drama',
                'type': 'series',
                'status': 'completed',
                'year': 2026,
                'episode_total': '2',
                'episode_current': 'Hoàn Tất (2/2)',
            },
            'episodes': [
                {
                    'server_name': '#Hà Nội (Lồng Tiếng)',
                    'server_data': [
                        {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://cdn.example.com/lt1.m3u8'},
                        {'name': 'Tập 2', 'slug': 'tap-2', 'link_m3u8': 'https://cdn.example.com/lt2.m3u8'},
                    ],
                },
                {
                    'server_name': '#Hà Nội (Thuyết Minh)',
                    'server_data': [
                        {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://cdn.example.com/tm1.m3u8'},
                    ],
                },
                {
                    'server_name': '#Hà Nội (Vietsub)',
                    'server_data': [
                        {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://cdn.example.com/vs1.m3u8'},
                        {'name': 'Tập 2', 'slug': 'tap-2', 'link_m3u8': 'https://cdn.example.com/vs2.m3u8'},
                    ],
                },
            ],
        }

        res = sync_movie_detail('Multi-Server-Drama', client=mock_client)
        self.assertTrue(res.success)
        self.assertEqual(res.slug, 'multi-server-drama')

        movie = Movie.objects.get(slug='multi-server-drama')
        servers = list(EpisodeServer.objects.filter(movie=movie).order_by('priority', 'server_name'))
        self.assertEqual([s.server_name for s in servers], [
            'Vietsub',
            'Thuyết Minh',
            'Lồng Tiếng',
        ])
        self.assertEqual([s.priority for s in servers], [1, 2, 3])

        ep1_ordered = list(Episode.objects.filter(movie=movie, season=1, number=1))
        self.assertEqual(ep1_ordered[0].server_name, 'Vietsub')
        self.assertEqual([e.priority for e in ep1_ordered], [1, 2, 3])

        # Mark Vietsub Tập 1 as admin-edited (is_manual=True)
        ep1_vs = ep1_ordered[0]
        ep1_vs_uuid = ep1_vs._id
        ep1_vs.raw_m3u8_url = 'https://vip.custom.com/admin-4k.m3u8'
        ep1_vs.hls_url = 'https://vip.custom.com/admin-4k.m3u8'
        ep1_vs.url = 'https://vip.custom.com/admin-4k.m3u8'
        ep1_vs.is_manual = True
        ep1_vs.save()

        ep2_vs = Episode.objects.get(movie=movie, server_name='Vietsub', slug='tap-2')
        ep2_vs_uuid = ep2_vs._id

        # Re-sync with changed upstream URLs
        mock_client.get_json.return_value['episodes'][2]['server_data'][0]['link_m3u8'] = 'https://cdn.example.com/vs1-overwritten.m3u8'
        mock_client.get_json.return_value['episodes'][2]['server_data'][1]['link_m3u8'] = 'https://cdn.example.com/vs2-updated.m3u8'

        res2 = sync_movie_detail('multi-server-drama', client=mock_client)
        self.assertTrue(res2.success)

        ep1_vs.refresh_from_db()
        self.assertEqual(ep1_vs._id, ep1_vs_uuid)
        self.assertTrue(ep1_vs.is_manual)
        self.assertEqual(ep1_vs.raw_m3u8_url, 'https://vip.custom.com/admin-4k.m3u8')

        ep2_vs.refresh_from_db()
        self.assertEqual(ep2_vs._id, ep2_vs_uuid)
        self.assertFalse(ep2_vs.is_manual)
        self.assertEqual(ep2_vs.raw_m3u8_url, 'https://cdn.example.com/vs2-updated.m3u8')

    def test_sync_movie_detail_batch_query_efficiency_for_large_series(self):
        from core.services.kkphim_sync_service import sync_movie_detail

        mock_client = mock.Mock()
        mock_client.get_json.return_value = {
            'status': True,
            'movie': {
                'name': 'Batch Perf Anime',
                'slug': 'batch-perf-anime',
                'type': 'hoathinh',
                'status': 'completed',
                'year': 2026,
                'episode_total': '36',
                'episode_current': 'Hoàn Tất (36/36)',
            },
            'episodes': [
                {
                    'server_name': '#Hà Nội (Vietsub)',
                    'server_data': [
                        {'name': f'Tập {i}', 'slug': f'tap-{i}', 'link_m3u8': f'https://cdn.example.com/vs-{i}.m3u8'}
                        for i in range(1, 37)
                    ],
                },
                {
                    'server_name': '#Hà Nội (Thuyết Minh)',
                    'server_data': [
                        {'name': f'Tập {i}', 'slug': f'tap-{i}', 'link_m3u8': f'https://cdn.example.com/tm-{i}.m3u8'}
                        for i in range(1, 37)
                    ],
                },
            ],
        }

        with CaptureQueriesContext(connection) as ctx:
            res = sync_movie_detail('batch-perf-anime', client=mock_client)

        self.assertTrue(res.success)
        self.assertEqual(res.episodes_synced, 72)
        # Bulk implementation should stay well under 25 SQL queries for 72 episodes (vs ~300 previously)
        self.assertLessEqual(len(ctx.captured_queries), 25, f"Too many SQL queries: {len(ctx.captured_queries)}")

    def test_cyberpunk_classification_and_xss_payload_sanitization(self):
        from core.services.kkphim_sync_service import sync_movie_detail

        mock_client = mock.Mock()
        mock_client.get_json.return_value = {
            'status': True,
            'movie': {
                'name': 'Cyberpunk Edgerunners (Phần 2)',
                'origin_name': 'Cyberpunk: Edgerunners Season 2',
                'slug': 'cyberpunk-edgerunners-phan-2',
                'type': 'single',
                'status': 'completed',
                'year': 2026,
                'episode_total': '10',
                'episode_current': 'Hoàn Tất (10/10)',
                'category': [{'name': 'Hoạt Hình'}, {'name': 'Hành Động'}],
                'content': '<p>Night City&nbsp;&amp; Chrome<br/>Line 2</p><script>alert("xss")</script>',
                'poster_url': 'upload/vod/cyberpunk-poster.jpg',
                'thumb_url': 'http://phimimg.com/upload/vod/cyberpunk-thumb.jpg',
                'trailer_url': 'javascript:alert(1)',
            },
            'episodes': [
                {
                    'server_name': '#Hà Nội (Vietsub)',
                    'server_data': [
                        {
                            'name': f'Tập {i}',
                            'slug': f'tap-{i}',
                            'link_m3u8': f'https://cdn.example.com/cp-{i}.m3u8',
                            'link_embed': 'javascript:evil()',
                        }
                        for i in range(1, 11)
                    ] + [
                        {
                            'name': 'Tập 11 Poison',
                            'slug': 'tap-11',
                            'link_m3u8': 'data:text/html,<script>alert(1)</script>',
                            'link_embed': 'http://127.0.0.1/embed',
                        }
                    ],
                }
            ],
        }

        res = sync_movie_detail('cyberpunk-edgerunners-phan-2', client=mock_client)
        self.assertTrue(res.success)

        movie = Movie.objects.get(slug='cyberpunk-edgerunners-phan-2')
        self.assertEqual(movie.type, 'hoathinh')
        self.assertFalse(movie.isMovie)
        self.assertEqual(movie.description, 'Night City & Chrome\nLine 2')
        self.assertNotIn('<p>', movie.description)
        self.assertNotIn('script', movie.description.lower())
        self.assertEqual(movie.poster_url, 'https://phimimg.com/upload/vod/cyberpunk-poster.jpg')
        self.assertEqual(movie.thumb_url, 'https://phimimg.com/upload/vod/cyberpunk-thumb.jpg')
        self.assertEqual(movie.trailer_url, '')

        # Poison episode 11 must have been rejected, leaving 10 clean episodes
        self.assertEqual(Episode.objects.filter(movie=movie).count(), 10)
        ep1 = Episode.objects.get(movie=movie, slug='tap-1')
        self.assertEqual(ep1.embed_url, '')
        self.assertEqual(ep1.raw_m3u8_url, 'https://cdn.example.com/cp-1.m3u8')

    def test_count_valid_kkphim_episodes_excludes_streamc_empty_and_disallowed_providers(self):
        from core.services.kkphim_sync_service import count_valid_kkphim_episodes

        movie = Movie.objects.create(name='Parity Test', slug='parity-test', type='series', year=2026)
        srv_kk = EpisodeServer.objects.create(movie=movie, server_name='Vietsub #1', source_provider='kkphim', priority=1)
        srv_ophim = EpisodeServer.objects.create(movie=movie, server_name='OPhim #1', source_provider='ophim', priority=2)

        # Valid episode
        Episode.objects.create(
            movie=movie, server=srv_kk, season=1, number=1, slug='tap-1',
            server_name='Vietsub #1', server_kind='kkphim',
            raw_m3u8_url='https://cdn.example.com/1.m3u8', hls_url='https://cdn.example.com/1.m3u8',
            url='https://cdn.example.com/1.m3u8', is_active=True,
        )
        # streamc.xyz poison row
        Episode.objects.create(
            movie=movie, server=srv_kk, season=1, number=2, slug='tap-2',
            server_name='Vietsub #1', server_kind='kkphim',
            raw_m3u8_url='https://cdn.streamc.xyz/2.m3u8', hls_url='https://cdn.streamc.xyz/2.m3u8',
            url='https://cdn.streamc.xyz/2.m3u8', is_active=True,
        )
        # Empty URL row
        Episode.objects.create(
            movie=movie, server=srv_kk, season=1, number=3, slug='tap-3',
            server_name='Vietsub #1', server_kind='kkphim',
            raw_m3u8_url='', hls_url='', embed_url='', url='', is_active=True,
        )
        # Disallowed provider (ophim)
        Episode.objects.create(
            movie=movie, server=srv_ophim, season=1, number=4, slug='tap-4',
            server_name='OPhim #1', server_kind='ophim',
            raw_m3u8_url='https://cdn.example.com/4.m3u8', hls_url='https://cdn.example.com/4.m3u8',
            url='https://cdn.example.com/4.m3u8', is_active=True,
        )
        # Inactive valid episode
        Episode.objects.create(
            movie=movie, server=srv_kk, season=1, number=5, slug='tap-5',
            server_name='Vietsub #1', server_kind='kkphim',
            raw_m3u8_url='https://cdn.example.com/5.m3u8', hls_url='https://cdn.example.com/5.m3u8',
            url='https://cdn.example.com/5.m3u8', is_active=False,
        )

        self.assertEqual(count_valid_kkphim_episodes(movie), 1)
        self.assertEqual(count_valid_kkphim_episodes(Episode.objects.filter(movie=movie)), 1)


class Phase2CrawlerServiceAndTmdbAndAppsTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_crawler_http_adapter_retry_config_and_slug_validation(self):
        from core.services.crawler_service import ZeroCostMovieCrawler

        crawler = ZeroCostMovieCrawler()
        adapter = crawler.session.get_adapter('https://phimapi.com')
        self.assertIsInstance(adapter.max_retries, Retry)
        self.assertEqual(adapter.max_retries.total, 3)
        self.assertAlmostEqual(adapter.max_retries.backoff_factor, 0.6)
        self.assertIn(429, adapter.max_retries.status_forcelist)
        self.assertIn(503, adapter.max_retries.status_forcelist)

        with mock.patch.object(crawler.session, 'get') as mock_get:
            res = crawler._parse_kkphim_detail('../etc/passwd')
        self.assertEqual(res, {})
        mock_get.assert_not_called()

    def test_find_canonical_movie_strict_slug_no_cross_slug_merge(self):
        from core.services.crawler_service import ZeroCostMovieCrawler

        crawler = ZeroCostMovieCrawler()
        m1 = Movie.objects.create(
            name='Dune',
            origin_name='Dune',
            slug='dune-2021',
            year=2021,
            release_year=2021,
            tmdb_id='438631',
            type='single',
        )
        SlugRedirect.objects.create(old_slug='dune-old-slug', new_slug='dune-2021')

        # Exact slug match works
        self.assertEqual(crawler.find_canonical_movie(slug='dune-2021').pk, m1.pk)
        # SlugRedirect match works
        self.assertEqual(crawler.find_canonical_movie(slug='dune-old-slug').pk, m1.pk)
        # Distinct slug with SAME tmdb_id and SAME origin_name/year MUST NOT merge
        self.assertIsNone(
            crawler.find_canonical_movie(
                slug='dune-phan-1-ban-dac-biet',
                tmdb_id='438631',
                origin_name='Dune',
                name='Dune',
                release_year=2021,
                movie_type='single',
                isMovie=True,
            )
        )

    @mock.patch('core.services.kkphim_sync_service.sync_movie_detail')
    def test_crawl_phimapi_single_movie_and_by_slug_route_to_sync_service(self, mock_sync):
        from core.services.crawler_service import CrawlMovieResult, ZeroCostMovieCrawler
        from core.services.kkphim_sync_service import SyncResult

        movie = Movie.objects.create(name='Routed Movie', slug='routed-movie', year=2026)
        srv = EpisodeServer.objects.create(movie=movie, server_name='Vietsub #1', source_provider='kkphim', priority=1)
        Episode.objects.create(
            movie=movie, server=srv, season=1, number=1, slug='tap-1',
            server_name='Vietsub #1', server_kind='kkphim',
            raw_m3u8_url='https://cdn.example.com/1.m3u8', hls_url='https://cdn.example.com/1.m3u8',
            url='https://cdn.example.com/1.m3u8', is_active=True,
        )
        mock_sync.return_value = SyncResult(
            slug='routed-movie', success=True, sync_status='OK',
            movie_id=str(movie._id), created=True, episodes_synced=1,
        )

        crawler = ZeroCostMovieCrawler()
        legacy = crawler.crawl_phimapi_single_movie('routed-movie')
        self.assertEqual(legacy['status'], 'success')
        self.assertTrue(legacy['created'])
        self.assertEqual(legacy['episodes_count'], 1)

        by_slug = crawler.crawl_movie_by_slug('routed-movie')
        self.assertIsInstance(by_slug, CrawlMovieResult)
        self.assertEqual(tuple(by_slug), (True, 1))
        self.assertEqual(mock_sync.call_count, 2)

    @mock.patch('core.services.kkphim_sync_service.sync_movie_detail')
    def test_crawl_multi_sources_isolates_per_item_exception(self, mock_sync):
        from core.services.crawler_service import ZeroCostMovieCrawler
        from core.services.kkphim_sync_service import SyncResult

        crawler = ZeroCostMovieCrawler()
        fake_resp = mock.Mock(status_code=200)
        fake_resp.json.return_value = {
            'items': [{'slug': 'bad-item'}, {'slug': 'good-item-1'}, {'slug': 'good-item-2'}],
        }

        def _side_effect(slug):
            if slug == 'bad-item':
                raise RuntimeError('Single item exploded')
            return SyncResult(slug=slug, success=True, sync_status='OK', created=True, episodes_synced=1)

        mock_sync.side_effect = _side_effect
        with mock.patch.object(crawler.session, 'get', return_value=fake_resp):
            res = crawler.crawl_multi_sources(pages=1)

        self.assertEqual(res['status'], 'success')
        self.assertEqual(res['created'], 2)

    def test_crawl_kkphim_range_renews_lock_and_does_not_advance_past_failed_page(self):
        from core.services.crawler_service import ZeroCostMovieCrawler

        crawler = ZeroCostMovieCrawler()

        def _fake_page(page, category='all'):
            if page == 2:
                return {'status': 'error', 'created': 0, 'updated': 0, 'episodes': 0, 'errors': ['HTTP 502']}
            return {'status': 'success', 'created': 1, 'updated': 0, 'episodes': 2, 'errors': []}

        with mock.patch.object(crawler, 'crawl_kkphim_page', side_effect=_fake_page), \
             mock.patch.object(crawler, 'renew_advisory_lock', wraps=crawler.renew_advisory_lock) as mock_renew:
            res = crawler.crawl_kkphim_range(from_page=1, to_page=2)

        self.assertEqual(mock_renew.call_count, 2)
        # Page 2 failed, so checkpoint must NOT advance to page 2
        self.assertEqual(res['last_page'], 1)
        cp_setting = SystemSetting.objects.filter(key='crawl_checkpoint_kkphim').first()
        self.assertIsNotNone(cp_setting)
        self.assertEqual(cp_setting.value, '1')

    @mock.patch('core.services.kkphim_sync_service.sync_movie_detail')
    def test_resync_single_movie_invalidates_v5_p0_and_p1_keys(self, mock_sync):
        from core.services.crawler_service import ZeroCostMovieCrawler
        from core.services.kkphim_sync_service import SyncResult

        movie = Movie.objects.create(name='Resync V5', slug='resync-v5', year=2026)
        cache.set(f'movie_detail_v5_p0_{movie.slug}', {'stale': True}, timeout=60)
        cache.set(f'movie_detail_v5_p1_{movie.slug}', {'stale': True}, timeout=60)
        cache.set(f'movie_detail_v5_p0_{movie._id}', {'stale': True}, timeout=60)
        cache.set(f'movie_detail_v5_p1_{movie._id}', {'stale': True}, timeout=60)

        mock_sync.return_value = SyncResult(slug=movie.slug, success=True, sync_status='OK')

        crawler = ZeroCostMovieCrawler()
        with mock.patch('core.services.crawler_service.queue_sync_event') as mock_queue:
            ok = crawler.resync_single_movie(str(movie._id))

        self.assertTrue(ok)
        self.assertIsNone(cache.get(f'movie_detail_v5_p0_{movie.slug}'))
        self.assertIsNone(cache.get(f'movie_detail_v5_p1_{movie.slug}'))
        self.assertIsNone(cache.get(f'movie_detail_v5_p0_{movie._id}'))
        self.assertIsNone(cache.get(f'movie_detail_v5_p1_{movie._id}'))
        queued_keys = mock_queue.call_args.kwargs.get('cache_keys', [])
        self.assertIn(f'movie_detail_v5_p0_{movie.slug}', queued_keys)
        self.assertIn(f'movie_detail_v5_p1_{movie.slug}', queued_keys)

    def test_tmdb_media_treats_hoathinh_as_tv(self):
        from core.services.tmdb_media import TMDBMediaEnricher

        enricher = TMDBMediaEnricher()
        resp_404 = mock.Mock(status_code=404)
        resp_200 = mock.Mock(status_code=200)
        resp_200.json.return_value = {
            'movie': {'type': 'hoathinh', 'tmdb': {'id': '999001', 'type': ''}},
        }
        with mock.patch.object(enricher.session, 'get', side_effect=[resp_404, resp_200]):
            out = enricher.fetch_phimapi_images('anime-slug')
        self.assertEqual(out['tmdb_type'], 'tv')

        anime_movie = Movie.objects.create(
            name='Anime TV', slug='anime-tv', type='hoathinh', year=2026, tmdb_id='999001', tmdb_media_type='',
        )
        with mock.patch.object(enricher, 'fetch_phimapi_images', return_value={'backdrops': [], 'posters': [], 'tmdb_id': '999001', 'tmdb_type': ''}), \
             mock.patch.object(enricher, 'fetch_tmdb_images', return_value={'logos': [], 'backdrops': [], 'posters': []}) as mock_tmdb:
            gallery = enricher.get_gallery(anime_movie)
        self.assertEqual(gallery['tmdb_type'], 'tv')
        mock_tmdb.assert_called_once_with('999001', 'tv')

    def test_apps_management_command_skip_and_singleton_lock_and_run_main(self):
        from core.apps import _auto_sync_worker, _should_start_auto_sync_worker

        for cmd in (
            'crawl_kkphim_backfill',
            'crawl_kkphim_incremental',
            'audit_kkphim_episodes',
            'auto_sync_kkphim',
            'repair_movie_sync_status',
            'reconcile_kkphim_catalog',
            'repair_movie_classifications',
            'normalize_vietnamese_nfc',
            'crawl_movies',
        ):
            self.assertFalse(_should_start_auto_sync_worker(['manage.py', cmd], {'ENABLE_IN_PROCESS_CRAWLER': 'True'}))

        # runserver without RUN_MAIN='true' (parent reloader) must NOT spawn worker
        self.assertFalse(_should_start_auto_sync_worker(['manage.py', 'runserver'], {'ENABLE_IN_PROCESS_CRAWLER': 'True'}))
        # runserver with RUN_MAIN='true' (child) MAY spawn worker
        self.assertTrue(_should_start_auto_sync_worker(['manage.py', 'runserver'], {'ENABLE_IN_PROCESS_CRAWLER': 'True', 'RUN_MAIN': 'true'}))
        # runserver --noreload MAY spawn worker
        self.assertTrue(_should_start_auto_sync_worker(['manage.py', 'runserver', '--noreload'], {'ENABLE_IN_PROCESS_CRAWLER': 'True'}))

        # Singleton cache lock prevents duplicate worker execution
        cache.set('in_process_auto_sync_singleton', 999999, timeout=120)
        with mock.patch('time.sleep') as mock_sleep, \
             mock.patch('core.services.kkphim_sync_service.run_auto_sync_cycle') as mock_cycle:
            _auto_sync_worker()
        mock_sleep.assert_not_called()
        mock_cycle.assert_not_called()


class Phase2ManagementCommandsTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_kkphim_cmd_utils_uses_v3_with_v1_fallback(self):
        from core.management.commands._kkphim_cmd_utils import (
            KKPHIM_LATEST_LIST_URL_V1,
            KKPHIM_LATEST_LIST_URL_V3,
            fetch_kkphim_list_page_with_meta,
        )

        self.assertIn('phim-moi-cap-nhat-v3', KKPHIM_LATEST_LIST_URL_V3)

        mock_session = mock.Mock()
        v3_resp = mock.Mock(status_code=200)
        v3_resp.json.return_value = {
            'items': [{'slug': 'a'}],
            'pagination': {'totalPages': 1280, 'totalItems': 30720},
        }
        mock_session.get.return_value = v3_resp

        with mock.patch('core.management.commands._kkphim_cmd_utils.get_thread_session', return_value=mock_session):
            items, total_pages, total_items = fetch_kkphim_list_page_with_meta(page=1)
        self.assertEqual(len(items), 1)
        self.assertEqual(total_pages, 1280)
        self.assertEqual(total_items, 30720)
        self.assertIn('phim-moi-cap-nhat-v3', mock_session.get.call_args.args[0])

        # Fallback to v1 when v3 returns 500
        v3_fail = mock.Mock(status_code=500)
        v1_ok = mock.Mock(status_code=200)
        v1_ok.json.return_value = {
            'items': [{'slug': 'b'}],
            'pagination': {'totalPages': 3000, 'totalItems': 30000},
        }
        mock_session.get.side_effect = [v3_fail, v1_ok]
        with mock.patch('core.management.commands._kkphim_cmd_utils.get_thread_session', return_value=mock_session):
            items2, tp2, ti2 = fetch_kkphim_list_page_with_meta(page=1)
        self.assertEqual(items2[0]['slug'], 'b')
        self.assertEqual(tp2, 3000)
        self.assertEqual(ti2, 30000)
        self.assertEqual(mock_session.get.call_args_list[-1].args[0], KKPHIM_LATEST_LIST_URL_V1.format(page=1))

    @mock.patch('core.services.kkphim_sync_service.run_auto_sync_cycle')
    def test_auto_sync_kkphim_uses_correct_stats_keys(self, mock_cycle):
        mock_cycle.return_value = {
            'status': 'success',
            'created_count': 4,
            'updated_count': 7,
            'episodes_count': 23,
        }
        out = io.StringIO()
        call_command('auto_sync_kkphim', '--once', '--pages=1', stdout=out)
        output = out.getvalue()
        self.assertIn('+4 phim mới', output)
        self.assertIn('7 phim cập nhật tập mới', output)
        self.assertIn('Tổng 23 tập phát', output)

    def test_audit_kkphim_episodes_distinguishes_upcoming_trailer_from_incomplete(self):
        from core.management.commands.audit_kkphim_episodes import Command as AuditCmd

        upcoming = Movie.objects.create(name='Upcoming', slug='upcoming-mv', status='upcoming', sync_status='TRAILER_ONLY', year=2026)
        missing = Movie.objects.create(name='Missing', slug='missing-mv', status='completed', sync_status='PENDING', year=2026)

        self.assertEqual(AuditCmd._classify_audit_status(upcoming, 0, True), 'PHIM SẮP CHIẾU / TRAILER')
        self.assertEqual(AuditCmd._classify_audit_status(missing, 0, True), 'NGUỒN CHƯA CÓ ĐỦ')

    @mock.patch('core.management.commands.crawl_kkphim_backfill.sync_movie_detail')
    @mock.patch('core.management.commands.crawl_kkphim_backfill.fetch_kkphim_list_page')
    def test_crawl_kkphim_backfill_reverse_order_and_dead_letter_persistence(self, mock_fetch, mock_sync):
        from core.services.kkphim_sync_service import SyncResult

        fetched_pages = []

        def _fake_fetch(page):
            fetched_pages.append(page)
            if page == 2:
                raise RuntimeError('Upstream 502 on page 2')
            return ([{'slug': f'movie-p{page}', 'episode_current': 'Full'}], 3)

        def _fake_sync(slug):
            if slug == 'movie-p1':
                return SyncResult(slug=slug, success=False, sync_status='FAILED', error='timeout')
            return SyncResult(slug=slug, success=True, sync_status='OK', created=True, episodes_synced=1)

        mock_fetch.side_effect = _fake_fetch
        mock_sync.side_effect = _fake_sync

        call_command('crawl_kkphim_backfill', '--start-page=1', '--end-page=3', '--workers=1')

        # Initial probe page 1 + reverse walk: 3 -> 2 -> 1
        # Note page 1 is reused from probe (or fetched at end in reverse)
        self.assertEqual(fetched_pages[0], 1)
        self.assertEqual(fetched_pages[1:3], [3, 2])

        cp = CrawlCheckpoint.objects.get(job_name='kkphim_backfill')
        self.assertEqual(cp.status, 'completed')
        self.assertEqual(json.loads(cp.failed_pages_json), [2])
        self.assertEqual(json.loads(cp.failed_slugs_json), ['movie-p1'])

        # Now test --retry-failed replays failed page 2 and failed slug movie-p1 and clears DLQ on success
        mock_fetch.side_effect = lambda page: ([{'slug': f'movie-p{page}', 'episode_current': 'Full'}], 3)
        mock_sync.side_effect = lambda slug: SyncResult(slug=slug, success=True, sync_status='OK', created=True, episodes_synced=1)

        call_command('crawl_kkphim_backfill', '--retry-failed', '--workers=1')
        cp.refresh_from_db()
        self.assertEqual(json.loads(cp.failed_pages_json), [])
        self.assertEqual(json.loads(cp.failed_slugs_json), [])

    def test_repair_movie_classifications_command_dry_run_and_idempotent_fix(self):
        # Create movies and force corrupt DB state bypassing Movie.save() via .update()
        cp2 = Movie.objects.create(
            name='Cyberpunk Edgerunners (Phần 2)',
            slug='cyberpunk-repair-test',
            genres='Hoạt Hình, Hành Động',
            episode_current='Hoàn Tất (10/10)',
            episode_total='10',
            episode_total_num=10,
            description='<p>Mô tả <b>HTML</b><br/>Dòng 2</p><script>alert(1)</script>',
            year=2026,
        )
        Movie.objects.filter(pk=cp2.pk).update(type='single', isMovie=True)

        drama = Movie.objects.create(
            name='Misclassified Drama',
            slug='misclassified-drama',
            genres='Chính Kịch',
            episode_current='Tập 8',
            episode_total='8',
            episode_total_num=8,
            description='Plain text',
            year=2026,
        )
        Movie.objects.filter(pk=drama.pk).update(type='single', isMovie=True)

        # Dry run must NOT modify DB
        out_dry = io.StringIO()
        call_command('repair_movie_classifications', '--dry-run', stdout=out_dry)
        cp2.refresh_from_db()
        self.assertEqual(cp2.type, 'single')
        self.assertTrue(cp2.isMovie)
        self.assertIn('<p>', cp2.description)

        # Live run fixes classifications & strips HTML
        out_live = io.StringIO()
        call_command('repair_movie_classifications', stdout=out_live)
        cp2.refresh_from_db()
        drama.refresh_from_db()
        self.assertEqual(cp2.type, 'hoathinh')
        self.assertFalse(cp2.isMovie)
        self.assertEqual(cp2.description, 'Mô tả HTML\nDòng 2')
        self.assertEqual(drama.type, 'series')
        self.assertFalse(drama.isMovie)

        # Second run is strictly idempotent (0 updates)
        out_second = io.StringIO()
        call_command('repair_movie_classifications', stdout=out_second)
        self.assertIn('0', out_second.getvalue())

    @mock.patch('core.management.commands.crawl_kkphim_backfill.sync_movie_detail')
    @mock.patch('core.management.commands.crawl_kkphim_backfill.fetch_kkphim_list_page')
    def test_crawl_kkphim_backfill_refreshes_end_page_when_api_grows(self, mock_fetch, mock_sync):
        from core.services.kkphim_sync_service import SyncResult

        fetched_pages = []

        def _growing_fetch(page):
            fetched_pages.append(page)
            if page == 2:
                # Simulate catalog growing from 2 pages to 3 pages mid-crawl
                return ([{'slug': 'movie-p2', 'episode_current': 'Full'}], 3)
            return ([{'slug': f'movie-p{page}', 'episode_current': 'Full'}], 2 if page == 1 else 3)

        mock_fetch.side_effect = _growing_fetch
        mock_sync.side_effect = lambda slug: SyncResult(slug=slug, success=True, sync_status='OK', created=True, episodes_synced=1)

        call_command('crawl_kkphim_backfill', '--workers=1')

        # Initial probe page 1 sees 2 pages; reverse pops 2 -> discovers page 3 -> fetches 3 -> processes 1
        self.assertIn(3, fetched_pages)
        synced = [c.args[0] for c in mock_sync.call_args_list]
        self.assertIn('movie-p3', synced)
        cp = CrawlCheckpoint.objects.get(job_name='kkphim_backfill')
        self.assertEqual(cp.total_pages, 3)

    @mock.patch('core.management.commands.reconcile_kkphim_catalog.sync_movie_detail')
    @mock.patch('core.management.commands.reconcile_kkphim_catalog.fetch_kkphim_list_page_with_meta')
    def test_reconcile_kkphim_catalog_finds_missing_and_pending_in_reverse(self, mock_fetch, mock_sync):
        from core.services.kkphim_sync_service import SyncResult

        ok_movie = Movie.objects.create(name='Existing OK', slug='existing-ok', sync_status='OK', year=2026)
        ok_srv = EpisodeServer.objects.create(movie=ok_movie, server_name='Vietsub #1', source_provider='kkphim', priority=1)
        Episode.objects.create(
            movie=ok_movie,
            server=ok_srv,
            season=1,
            number=1,
            slug='tap-1',
            server_name='Vietsub #1',
            server_kind='kkphim',
            raw_m3u8_url='https://cdn.example.com/ok-1.m3u8',
            hls_url='https://cdn.example.com/ok-1.m3u8',
            url='https://cdn.example.com/ok-1.m3u8',
            is_active=True,
        )
        Movie.objects.create(name='Pending Movie', slug='pending-movie', sync_status='PENDING', year=2026)

        visited_pages = []

        def _fake_fetch(page):
            visited_pages.append(page)
            if page == 2:
                return ([{'slug': 'missing-from-db-p2'}], 2, 48)
            return ([{'slug': 'existing-ok'}, {'slug': 'missing-from-db-p1'}], 2, 48)

        mock_fetch.side_effect = _fake_fetch
        mock_sync.side_effect = lambda slug: SyncResult(slug=slug, success=True, sync_status='OK', created=True, episodes_synced=1)

        # Dry-run must NOT call sync_movie_detail
        out_dry = io.StringIO()
        call_command('reconcile_kkphim_catalog', '--max-pages=2', '--sync-pending-limit=10', '--dry-run', stdout=out_dry)
        self.assertEqual(mock_sync.call_count, 0)

        visited_pages.clear()
        out = io.StringIO()
        call_command('reconcile_kkphim_catalog', '--max-pages=2', '--sync-pending-limit=10', stdout=out)

        # Probe page 1 + reverse page 2
        self.assertEqual(visited_pages[0], 1)
        self.assertIn(2, visited_pages)

        synced_slugs = [c.args[0] for c in mock_sync.call_args_list]
        self.assertIn('missing-from-db-p2', synced_slugs)
        self.assertIn('missing-from-db-p1', synced_slugs)
        self.assertIn('pending-movie', synced_slugs)
        self.assertNotIn('existing-ok', synced_slugs)

        cp = CrawlCheckpoint.objects.get(job_name='kkphim_reconcile')
        self.assertEqual(cp.status, 'completed')
        self.assertEqual(json.loads(cp.failed_pages_json), [])
        self.assertEqual(json.loads(cp.failed_slugs_json), [])

    @mock.patch('core.management.commands.crawl_movies.sync_movie_detail')
    def test_crawl_movies_single_slug_uses_unified_sync(self, mock_sync):
        from core.services.kkphim_sync_service import SyncResult

        mock_sync.return_value = SyncResult(
            slug='dao-hai-tac', success=True, sync_status='OK', created=True, episodes_synced=12,
        )
        out = io.StringIO()
        call_command('crawl_movies', '--slug=https://phimapi.com/phim/Dao-Hai-Tac/', stdout=out)
        mock_sync.assert_called_once_with('dao-hai-tac')
        self.assertIn('12 tập phát', out.getvalue())
