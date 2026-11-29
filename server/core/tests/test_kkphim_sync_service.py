from unittest import mock
import requests
from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, connection
from django.test import RequestFactory, TestCase, TransactionTestCase

from core.models import CrawlCheckpoint, Episode, EpisodeServer, Movie
from core.services.kkphim_sync_service import (
    KKPhimHttpClient,
    KKPhimSyncError,
    SSRFBlockedError,
    SyncResult,
    parse_expected_episodes,
    sync_movie_detail,
    validate_kkphim_url,
)
from core.views.movie_views import getMovie


class SqlitePragmaAndModelSchemaTests(TestCase):
    def test_sqlite_timeout_and_foreign_keys_pragma(self):
        if connection.vendor == 'sqlite':
            self.assertEqual(settings.DATABASES['default']['OPTIONS'].get('timeout'), 30)
            with connection.cursor() as cursor:
                cursor.execute('PRAGMA foreign_keys;')
                row = cursor.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[0], 1)

    def test_crawl_checkpoint_model_and_episode_slug_constraint(self):
        cp = CrawlCheckpoint.objects.create(
            job_name='kkphim_latest_v3',
            current_page=3,
            total_pages=120,
            last_slug='phim-mau-2026',
        )
        self.assertEqual(str(cp), 'kkphim_latest_v3 (page 3/120)')

        movie = Movie.objects.create(name='Constraint Movie', slug='constraint-movie', year=2026)
        ep1 = Episode.objects.create(
            movie=movie,
            season=1,
            number=5,
            server_name='Vietsub #1',
            slug='',
            is_manual=False,
        )
        self.assertEqual(ep1.slug, 'tap-5')

        # Multi-season same-slug is now allowed (constraint scoped on movie, season, server_name, slug)
        ep_s2 = Episode.objects.create(
            movie=movie,
            season=2,
            number=5,
            server_name='Vietsub #1',
            slug='tap-5',
            is_manual=False,
        )
        self.assertEqual(ep_s2.season, 2)
        self.assertEqual(ep_s2.slug, 'tap-5')

        # Same-season same-slug collision on the same server must still raise IntegrityError
        with self.assertRaises(IntegrityError):
            Episode.objects.create(
                movie=movie,
                season=1,
                number=99,
                server_name='Vietsub #1',
                slug='tap-5',
                is_manual=False,
            )


class ParseExpectedEpisodesTests(TestCase):
    def test_parse_various_formats(self):
        self.assertEqual(parse_expected_episodes('24', '', 'series'), 24)
        self.assertEqual(parse_expected_episodes('24 Tập', '', 'series'), 24)
        self.assertEqual(parse_expected_episodes('', 'Hoàn Tất (24/24)', 'series'), 24)
        self.assertEqual(parse_expected_episodes('?', 'Tập 18', 'series'), 18)
        self.assertEqual(parse_expected_episodes('24', 'Tập 18', 'series'), 24)
        self.assertEqual(parse_expected_episodes('?', '', 'single'), 1)
        self.assertEqual(parse_expected_episodes('', 'Full', 'movie'), 1)
        self.assertEqual(parse_expected_episodes('', 'Full', 'series'), 1)
        self.assertEqual(parse_expected_episodes('?', '', 'series'), 0)
        self.assertEqual(parse_expected_episodes('', '', 'series'), 0)
        self.assertEqual(parse_expected_episodes(None, None, 'series'), 0)
        self.assertEqual(parse_expected_episodes(None, None, 'single'), 1)


class KKPhimHttpClientSecurityTests(TestCase):
    def test_validate_kkphim_url_blocks_ssrf_and_allows_trusted_domains(self):
        self.assertEqual(
            validate_kkphim_url('https://phimapi.com/phim/test-slug'),
            'https://phimapi.com/phim/test-slug',
        )
        self.assertEqual(
            validate_kkphim_url('https://ophim1.com/phim/test-slug'),
            'https://ophim1.com/phim/test-slug',
        )
        self.assertEqual(
            validate_kkphim_url('https://kkphim.com/phim/test-slug'),
            'https://kkphim.com/phim/test-slug',
        )

        for bad_url in (
            '',
            'http://phimapi.com/phim/test',
            'https://evil.example.com/phim/test',
            'https://127.0.0.1/phim/test',
            'https://169.254.169.254/latest/meta-data/',
            'https://user:pass@phimapi.com/phim/test',
            'https://phimapi.com:8443/phim/test',
        ):
            with self.assertRaises(SSRFBlockedError):
                validate_kkphim_url(bad_url)

    @mock.patch('core.services.kkphim_sync_service.socket.getaddrinfo')
    def test_validate_kkphim_url_blocks_private_dns_resolution(self, mock_getaddrinfo):
        mock_getaddrinfo.return_value = [
            (2, 1, 6, '', ('127.0.0.1', 443)),
        ]
        with self.assertRaises(SSRFBlockedError):
            validate_kkphim_url('https://phimapi.com/phim/test-slug')

    @mock.patch('core.services.kkphim_sync_service.time.sleep')
    def test_http_client_retries_on_429_and_5xx_with_backoff_and_timeout(self, mock_sleep):
        client = KKPhimHttpClient(pacing_range=(0.0, 0.0))

        resp_429 = mock.Mock(status_code=429, headers={'Retry-After': '1'})
        resp_503 = mock.Mock(status_code=503, headers={})
        resp_200 = mock.Mock(status_code=200, headers={})
        resp_200.json.return_value = {'status': True, 'movie': {'name': 'OK'}}

        with mock.patch.object(client.session, 'get', side_effect=[resp_429, resp_503, resp_200]) as mock_get:
            data = client.get_json('https://phimapi.com/phim/ok-slug')

        self.assertEqual(data['movie']['name'], 'OK')
        self.assertEqual(mock_get.call_count, 3)
        for call in mock_get.call_args_list:
            self.assertEqual(call.kwargs['timeout'], (5, 15))
            self.assertFalse(call.kwargs['allow_redirects'])
        self.assertEqual(mock_sleep.call_count, 2)

    @mock.patch('core.services.kkphim_sync_service.time.sleep')
    def test_http_client_retries_network_error_max_3_times_and_fails(self, mock_sleep):
        client = KKPhimHttpClient(pacing_range=(0.0, 0.0))
        with mock.patch.object(
            client.session,
            'get',
            side_effect=requests.Timeout('read timed out'),
        ) as mock_get:
            with self.assertRaises(KKPhimSyncError):
                client.get_json('https://phimapi.com/phim/timeout-slug')

        self.assertEqual(mock_get.call_count, 4)  # 1 initial + 3 retries
        self.assertEqual(mock_sleep.call_count, 3)


class SyncMovieDetailTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_invalid_slug_rejected_without_exception(self):
        res = sync_movie_detail('../bad/slug!')
        self.assertIsInstance(res, SyncResult)
        self.assertFalse(res.success)
        self.assertEqual(res.sync_status, 'FAILED')
        self.assertIn('Invalid slug', res.error)

    def test_sync_movie_detail_ok_multi_server(self):
        mock_client = mock.Mock()
        mock_client.get_json.return_value = {
            'status': True,
            'movie': {
                'name': 'Phim Bộ Test',
                'origin_name': 'Series Test',
                'slug': 'phim-bo-test',
                'type': 'series',
                'status': 'completed',
                'year': 2026,
                'episode_total': '2 Tập',
                'episode_current': 'Hoàn Tất (2/2)',
                'poster_url': 'https://img.phimapi.com/poster.jpg',
                'thumb_url': 'https://img.phimapi.com/thumb.jpg',
                'tmdb': {'id': '777888'},
            },
            'episodes': [
                {
                    'server_name': 'Vietsub #1',
                    'server_data': [
                        {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://cdn.example.com/v1.m3u8', 'link_embed': ''},
                        {'name': 'Tập 2', 'slug': 'tap-2', 'link_m3u8': 'https://cdn.example.com/v2.m3u8', 'link_embed': ''},
                    ],
                },
                {
                    'server_name': 'Thuyết Minh #1',
                    'server_data': [
                        {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://cdn.example.com/tm1.m3u8', 'link_embed': ''},
                    ],
                },
            ],
        }

        res = sync_movie_detail('phim-bo-test', client=mock_client)
        self.assertTrue(res.success)
        self.assertTrue(res.created)
        self.assertEqual(res.sync_status, 'OK')
        self.assertEqual(res.expected_total, 2)
        self.assertEqual(res.actual_max_eps, 2)
        self.assertEqual(res.episodes_synced, 3)

        movie = Movie.objects.get(slug='phim-bo-test')
        self.assertEqual(movie.episode_total_num, 2)
        self.assertEqual(movie.sync_status, 'OK')
        self.assertEqual(movie.sync_error, '')
        self.assertIsNotNone(movie.last_synced_at)
        self.assertEqual(EpisodeServer.objects.filter(movie=movie).count(), 2)
        self.assertEqual(Episode.objects.filter(movie=movie).count(), 3)

    def test_sync_movie_detail_incomplete_detected(self):
        mock_client = mock.Mock()
        mock_client.get_json.return_value = {
            'status': True,
            'movie': {
                'name': 'Phim Thiếu Tập',
                'slug': 'phim-thieu-tap',
                'type': 'series',
                'status': 'completed',
                'year': 2026,
                'episode_total': '24',
                'episode_current': 'Hoàn Tất (24/24)',
            },
            'episodes': [
                {
                    'server_name': 'Vietsub #1',
                    'server_data': [
                        {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://cdn.example.com/1.m3u8'},
                        {'name': 'Tập 2', 'slug': 'tap-2', 'link_m3u8': 'https://cdn.example.com/2.m3u8'},
                    ],
                }
            ],
        }

        res = sync_movie_detail('phim-thieu-tap', client=mock_client)
        self.assertTrue(res.success)
        self.assertEqual(res.sync_status, 'INCOMPLETE')
        self.assertEqual(res.error, 'DB: 2 / Expected: 24')

        movie = Movie.objects.get(slug='phim-thieu-tap')
        self.assertEqual(movie.sync_status, 'INCOMPLETE')
        self.assertEqual(movie.sync_error, 'DB: 2 / Expected: 24')

    def test_sync_movie_detail_marks_failed_without_crashing_batch(self):
        movie = Movie.objects.create(
            name='Existing Broken Sync',
            slug='existing-broken-sync',
            year=2026,
            sync_status='OK',
        )
        mock_client = mock.Mock()
        mock_client.get_json.side_effect = KKPhimSyncError('HTTP 502 Bad Gateway')

        res = sync_movie_detail('existing-broken-sync', client=mock_client)
        self.assertFalse(res.success)
        self.assertEqual(res.sync_status, 'FAILED')
        self.assertIn('HTTP 502', res.error)

        movie.refresh_from_db()
        self.assertEqual(movie.sync_status, 'FAILED')
        self.assertIn('HTTP 502', movie.sync_error)
        self.assertIsNotNone(movie.last_synced_at)


class OnDemandSelfHealingViewTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.rf = RequestFactory()

    @mock.patch('core.services.kkphim_sync_service.sync_movie_detail')
    def test_get_movie_triggers_self_heal_with_10min_cache_lock(self, mock_sync):
        movie = Movie.objects.create(
            name='Incomplete Series',
            slug='incomplete-series',
            type='series',
            year=2026,
            episode_total='10',
            episode_total_num=10,
            sync_status='INCOMPLETE',
            is_published=True,
        )
        srv = EpisodeServer.objects.create(
            movie=movie,
            server_name='Vietsub #1',
            source_provider='kkphim',
            priority=1,
        )
        Episode.objects.create(
            movie=movie,
            server=srv,
            server_name='Vietsub #1',
            number=1,
            name='Tập 1',
            slug='tap-1',
            raw_m3u8_url='https://cdn.example.com/1.m3u8',
            is_manual=False,
        )

        def _fake_sync(slug):
            for num in range(2, 11):
                Episode.objects.update_or_create(
                    movie=movie,
                    server_name='Vietsub #1',
                    slug=f'tap-{num}',
                    defaults={
                        'server': srv,
                        'season': 1,
                        'number': num,
                        'name': f'Tập {num}',
                        'raw_m3u8_url': f'https://cdn.example.com/{num}.m3u8',
                        'hls_url': f'https://cdn.example.com/{num}.m3u8',
                        'url': f'https://cdn.example.com/{num}.m3u8',
                        'is_manual': False,
                    },
                )
            Movie.objects.filter(pk=movie.pk).update(sync_status='OK', sync_error='')
            return SyncResult(slug=slug, success=True, sync_status='OK', actual_max_eps=10, expected_total=10)

        mock_sync.side_effect = _fake_sync

        req1 = self.rf.get('/api/movies/incomplete-series/')
        resp1 = getMovie(req1, 'incomplete-series')
        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(mock_sync.call_count, 1)
        self.assertIsNotNone(cache.get('self_heal_lock:incomplete-series'))
        self.assertEqual(len(resp1.data['episodes']), 10)

        # Force cache miss while lock is still active -> sync must NOT run again within 10 minutes
        cache.delete('movie_detail_v5_p0_incomplete-series')
        cache.delete('movie_detail_v5_p1_incomplete-series')
        Movie.objects.filter(pk=movie.pk).update(sync_status='INCOMPLETE')

        req2 = self.rf.get('/api/movies/incomplete-series/')
        resp2 = getMovie(req2, 'incomplete-series')
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(mock_sync.call_count, 1)
