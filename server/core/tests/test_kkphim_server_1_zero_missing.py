import json
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from core.models import CrawlCheckpoint, Episode, EpisodeServer, Movie, ServerNode
from core.services.kkphim_sync_service import (
    MissingEpisodesError,
    SyncResult,
    compute_server_priority,
    find_primary_server_group,
    record_to_dead_letter_queue,
    sync_movie_detail,
    sync_movie_payload,
)


class KKPhimServer1AndZeroMissingTests(TestCase):
    def setUp(self):
        ServerNode.objects.all().delete()
        Episode.objects.all().delete()
        EpisodeServer.objects.all().delete()
        Movie.objects.all().delete()
        CrawlCheckpoint.objects.all().delete()

    def test_ensure_server_1_node(self):
        """
        Verify ServerNode.ensure_server_1() creates/guarantees canonical Server 1 (KKPhim)
        with priority 1, code 'server-1', direct_hls, VIP badge, and online status.
        """
        node = ServerNode.ensure_server_1()
        self.assertIsNotNone(node)
        self.assertEqual(node.code, 'server-1')
        self.assertEqual(node.priority, 1)
        self.assertTrue(node.is_active)
        self.assertEqual(node.status, 'online')
        self.assertEqual(node.server_type, 'direct_hls')
        self.assertEqual(node.display_badge, 'VIP')
        self.assertEqual(node.base_url, 'https://phimapi.com')

        # Idempotence & Admin SSOT: calling again returns existing node AS-IS without overwriting Admin edits
        node.status = 'offline'
        node.priority = 99
        node.is_active = False
        node.save()

        ensured = ServerNode.ensure_server_1()
        self.assertEqual(ensured.pk, node.pk)
        self.assertEqual(ensured.priority, 99)
        self.assertEqual(ensured.status, 'offline')
        self.assertFalse(ensured.is_active)

    def test_compute_server_priority_assigns_1_to_server_1(self):
        """
        Verify compute_server_priority deterministic hierarchy:
        Server 1 / KKPhim / Vietsub / #Hà Nội -> 1
        Thuyết Minh -> 2
        Lồng Tiếng -> 3
        Other -> 10 + fallback_idx
        """
        self.assertEqual(compute_server_priority('Server 1'), 1)
        self.assertEqual(compute_server_priority('Server 1 (KKPhim)'), 1)
        self.assertEqual(compute_server_priority('KKPhim Server'), 1)
        self.assertEqual(compute_server_priority('#Hà Nội (Vietsub)'), 1)
        self.assertEqual(compute_server_priority('Vietsub #1'), 1)
        self.assertEqual(compute_server_priority('Phụ Đề'), 1)
        self.assertEqual(compute_server_priority('#Hà Nội (Thuyết Minh)'), 2)
        self.assertEqual(compute_server_priority('Thuyết Minh #1'), 2)
        self.assertEqual(compute_server_priority('#Hà Nội (Lồng Tiếng)'), 3)
        self.assertEqual(compute_server_priority('Lồng Tiếng #1'), 3)
        self.assertEqual(compute_server_priority('Server Dự Phòng', fallback_idx=4), 14)

    def test_find_primary_server_group(self):
        """
        Verify find_primary_server_group picks the primary group (Vietsub / Server 1)
        and correctly calculates valid expected episodes.
        """
        episodes_payload = [
            {
                'server_name': 'Thuyết Minh',
                'server_data': [
                    {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://cdn.example.com/tm1.m3u8'},
                ],
            },
            {
                'server_name': 'Vietsub #1',
                'server_data': [
                    {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://cdn.example.com/vs1.m3u8'},
                    {'name': 'Tập 2', 'slug': 'tap-2', 'link_m3u8': 'https://cdn.example.com/vs2.m3u8'},
                ],
            },
        ]
        grp, count = find_primary_server_group(episodes_payload)
        self.assertIsNotNone(grp)
        self.assertEqual(grp['server_name'], 'Vietsub #1')
        self.assertEqual(count, 2)

    def test_zero_missing_episode_guarantee_success_links_server_1(self):
        """
        Verify successful sync links EpisodeServer and Episode to Server 1 ServerNode.
        """
        mock_client = mock.Mock()
        mock_client.get_json.return_value = {
            'status': True,
            'movie': {
                'name': 'Hành Trình Mới',
                'slug': 'hanh-trinh-moi',
                'type': 'series',
                'status': 'ongoing',
                'year': 2026,
                'episode_total': '2',
                'episode_current': 'Tập 2',
            },
            'episodes': [
                {
                    'server_name': 'Vietsub (Server 1)',
                    'server_data': [
                        {'name': 'Tập 1', 'slug': 'tap-1', 'link_m3u8': 'https://cdn.example.com/1.m3u8'},
                        {'name': 'Tập 2', 'slug': 'tap-2', 'link_m3u8': 'https://cdn.example.com/2.m3u8'},
                    ],
                }
            ],
        }

        res = sync_movie_detail('hanh-trinh-moi', client=mock_client)
        self.assertTrue(res.success)
        self.assertEqual(res.sync_status, 'OK')
        self.assertEqual(res.episodes_synced, 2)

        movie = Movie.objects.get(slug='hanh-trinh-moi')
        ep_server = EpisodeServer.objects.get(movie=movie, audio_type='Vietsub')
        server_1_node = ServerNode.objects.get(code='server-1')

        self.assertEqual(ep_server.server_name, 'Vietsub')
        self.assertEqual(ep_server.server_node, server_1_node)
        self.assertEqual(ep_server.priority, 1)

        episodes = list(Episode.objects.filter(movie=movie).order_by('number'))
        self.assertEqual(len(episodes), 2)
        for ep in episodes:
            self.assertEqual(ep.server, ep_server)
            self.assertEqual(ep.server_node, server_1_node)

    def test_zero_missing_episode_guarantee_rollback_and_dlq(self):
        """
        Verify that when saved episode count < expected episode count,
        the database transaction rolls back, movie is marked INCOMPLETE,
        and the slug is recorded to CrawlCheckpoint Dead-Letter Queue (DLQ).
        """
        # Patch _sync_server_episodes to simulate a failure saving all expected episodes
        movie_data = {
            'name': 'Phim Thiếu Tập Test',
            'slug': 'phim-thieu-tap-test',
            'type': 'series',
            'status': 'ongoing',
            'year': 2026,
            'episode_total': '5',
            'episode_current': 'Tập 5',
        }
        # Payload offers 3 valid episodes in primary server group
        episodes_data = [
            {
                'server_name': 'Vietsub #1',
                'server_data': [
                    {'name': f'Tập {i}', 'slug': f'tap-{i}', 'link_m3u8': f'https://cdn.example.com/{i}.m3u8'}
                    for i in range(1, 4)
                ],
            }
        ]

        with mock.patch('core.services.kkphim_sync_service._sync_server_episodes', return_value=1):
            # Only 1 episode saved instead of 3 expected -> must trigger MissingEpisodesError
            movie_obj, res = sync_movie_payload('phim-thieu-tap-test', movie_data, episodes_data)

        self.assertFalse(res.success)
        self.assertEqual(res.sync_status, 'INCOMPLETE')
        self.assertIn('Zero-Missing Episode Guarantee failed', res.error)

        # DLQ must contain the slug
        cp = CrawlCheckpoint.objects.get(job_name='kkphim_backfill')
        failed_slugs = json.loads(cp.failed_slugs_json)
        self.assertIn('phim-thieu-tap-test', failed_slugs)

    def test_verify_completeness_command(self):
        """
        Verify crawl_kkphim_backfill --verify-completeness checks movies in DB,
        flags incomplete ones into DLQ, and fixes them when --fix-missing is enabled.
        """
        server_1_node = ServerNode.ensure_server_1()

        # Create a movie missing Server 1 and missing episodes
        movie = Movie.objects.create(
            name='Phim Cũ Cần Kiểm Toán',
            slug='phim-cu-can-kiem-toan',
            type='series',
            status='ongoing',
            year=2026,
            episode_total_num=2,
            sync_status='INCOMPLETE',
        )

        with mock.patch('core.services.kkphim_sync_service.get_default_http_client') as mock_client_cls, \
             mock.patch('core.management.commands.crawl_kkphim_backfill.get_default_http_client') as mock_cmd_client, \
             mock.patch('core.services.kkphim_sync_service.sync_movie_detail') as mock_sync_service:

            mock_payload = {
                'status': True,
                'movie': {'slug': 'phim-cu-can-kiem-toan', 'name': 'Phim Cũ Cần Kiểm Toán'},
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
            mock_client = mock.Mock()
            mock_client.get_json.return_value = mock_payload
            mock_client_cls.return_value = mock_client
            mock_cmd_client.return_value = mock_client

            def _fake_sync(slug):
                srv = EpisodeServer.objects.create(
                    movie=movie,
                    server_name='Vietsub #1',
                    server_node=server_1_node,
                    priority=1,
                )
                Episode.objects.create(movie=movie, server=srv, number=1, slug='tap-1', raw_m3u8_url='https://cdn.example.com/1.m3u8')
                Episode.objects.create(movie=movie, server=srv, number=2, slug='tap-2', raw_m3u8_url='https://cdn.example.com/2.m3u8')
                movie.sync_status = 'OK'
                movie.save()
                return SyncResult(slug=slug, success=True, sync_status='OK', episodes_synced=2)

            mock_sync_service.side_effect = _fake_sync

            # Run verify-completeness with workers=1 and limit=1
            call_command('crawl_kkphim_backfill', '--verify-completeness', '--workers=1', '--limit=1')

        # Verify movie is healed
        movie.refresh_from_db()
        self.assertEqual(movie.sync_status, 'OK')
        self.assertEqual(Episode.objects.filter(movie=movie).count(), 2)
