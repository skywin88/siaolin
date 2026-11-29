"""
Unit and integration tests for Phase 4: Full Catalog Crawler & Deep Episode Sync.
"""

from unittest import mock
import uuid

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from core.models import Episode, EpisodeServer, Movie, ServerCrawlJob, ServerNode
from core.providers.kkphim import KKPhimV3Adapter
from core.services.full_crawl_engine import FullCatalogSyncEngine

User = get_user_model()


class Phase4FullCrawlEngineTests(TestCase):
    def setUp(self):
        self.node = ServerNode.objects.create(
            name='Test Provider Server',
            code='test-provider-server',
            server_type='direct_hls',
            adapter_type='kkphim_v3',
            base_url='https://phimapi.com',
            image_base_url='https://phimimg.com',
            priority=1,
            is_active=True,
            status='online',
        )

        self.admin = User.objects.create_superuser(
            username='admin_crawler',
            email='admin_crawler@example.com',
            password='Password123!',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_full_catalog_sync_engine_lifecycle(self):
        """Verify FullCatalogSyncEngine creates job and responds to pause/resume/cancel."""
        engine = FullCatalogSyncEngine(
            node=self.node,
            crawl_mode='full',
            reverse_order=True,
            max_pages=2,
        )
        self.assertIsNotNone(engine.job)
        job_id = engine.job.pk
        self.assertEqual(engine.job.status, 'pending')
        self.assertEqual(engine.job.crawl_mode, 'full')
        self.assertTrue(engine.job.checkpoint_data.get('reverse'))

        # Pause
        FullCatalogSyncEngine.pause_job(job_id)
        job = ServerCrawlJob.objects.get(pk=job_id)
        self.assertEqual(job.status, 'paused')

        # Resume
        FullCatalogSyncEngine.resume_job(job_id)
        job.refresh_from_db()
        self.assertEqual(job.status, 'pending')

        # Cancel
        FullCatalogSyncEngine.cancel_job(job_id)
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')

    def test_kkphim_provider_stream_url_auto_upgrade(self):
        """Verify sanitize_media_url in KKPhim adapter auto-upgrades http:// stream URLs."""
        adapter = KKPhimV3Adapter()

        fake_payload = {
            'status': True,
            'msg': 'Success',
            'movie': {
                'slug': 'phim-test-http-stream',
                'name': 'Phim Test HTTP Stream',
                'origin_name': 'Test Stream URL',
                '_id': 'fake_id_123',
                'trailer_url': 'http://youtube.com/watch?v=123',
                'status': 'completed',
                'type': 'single',
            },
            'episodes': [
                {
                    'server_name': 'Vietsub #1',
                    'server_data': [
                        {
                            'name': 'Tập 1',
                            'slug': 'tap-1',
                            'link_m3u8': 'http://cdn.upstream-stream.com/hls/index.m3u8',
                            'link_embed': 'http://cdn.upstream-stream.com/embed/1',
                        }
                    ],
                }
            ],
        }

        with mock.patch.object(adapter, '_fetch_json', return_value=fake_payload):
            norm_movie, norm_episodes = adapter.fetch_movie_detail(self.node, 'phim-test-http-stream')

        self.assertIsNotNone(norm_movie)
        self.assertTrue(norm_movie.trailer_url.startswith('https://'))
        self.assertEqual(len(norm_episodes), 1)
        self.assertTrue(norm_episodes[0].m3u8_url.startswith('https://'))
        self.assertTrue(norm_episodes[0].embed_url.startswith('https://'))

    def test_admin_start_crawl_api(self):
        """Verify POST /api/admin/servers/<node_id>/crawl/ launches a ServerCrawlJob."""
        url = f'/api/admin/servers/{self.node._id}/crawl/'
        payload = {
            'mode': 'full',
            'reverse': True,
            'max_pages': 5,
        }
        with mock.patch('core.tasks.dispatch_server_crawl_job') as mock_dispatch:
            res = self.client.post(url, payload, format='json')

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertIn('job_id', res.data)
        job_id = res.data['job_id']
        mock_dispatch.assert_called_once_with(job_id)

        job = ServerCrawlJob.objects.get(pk=job_id)
        self.assertEqual(job.node, self.node)
        self.assertEqual(job.crawl_mode, 'full')
        self.assertEqual(job.status, 'pending')

    def test_admin_list_and_status_crawl_jobs_api(self):
        """Verify GET /api/admin/servers/crawl-jobs/ and /status/ endpoints."""
        job = ServerCrawlJob.objects.create(
            node=self.node,
            crawl_mode='incremental',
            status='running',
            current_page=2,
            total_pages=10,
            items_processed=40,
            items_success=39,
            items_failed=1,
            error_log=[{'time': '2026-11-25T10:00:00Z', 'error': 'Timeout on slug abc'}],
        )

        list_url = '/api/admin/servers/crawl-jobs/'
        res_list = self.client.get(list_url)
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        self.assertTrue(any(j['id'] == job.pk for j in res_list.data))

        status_url = f'/api/admin/servers/crawl-jobs/{job.pk}/status/'
        res_status = self.client.get(status_url)
        self.assertEqual(res_status.status_code, status.HTTP_200_OK)
        self.assertEqual(res_status.data['status'], 'running')
        self.assertEqual(res_status.data['current_page'], 2)
        self.assertEqual(res_status.data['total_pages'], 10)
        self.assertEqual(res_status.data['items_processed'], 40)
        self.assertEqual(len(res_status.data['error_log']), 1)

    def test_admin_control_crawl_job_api(self):
        """Verify POST /api/admin/servers/crawl-jobs/<job_id>/control/ pauses and resumes job."""
        job = ServerCrawlJob.objects.create(
            node=self.node,
            crawl_mode='missing_episodes',
            status='running',
            current_page=1,
            total_pages=1,
        )

        control_url = f'/api/admin/servers/crawl-jobs/{job.pk}/control/'

        # Pause
        res_pause = self.client.post(control_url, {'action': 'pause'}, format='json')
        self.assertEqual(res_pause.status_code, status.HTTP_200_OK)
        self.assertEqual(res_pause.data['status'], 'paused')

        job.refresh_from_db()
        self.assertEqual(job.status, 'paused')

        # Resume
        with mock.patch('core.tasks.dispatch_server_crawl_job'):
            res_resume = self.client.post(control_url, {'action': 'resume'}, format='json')
        self.assertEqual(res_resume.status_code, status.HTTP_200_OK)
        self.assertEqual(res_resume.data['status'], 'pending')

        job.refresh_from_db()
        self.assertEqual(job.status, 'pending')

        # Cancel
        res_cancel = self.client.post(control_url, {'action': 'cancel'}, format='json')
        self.assertEqual(res_cancel.status_code, status.HTTP_200_OK)
        self.assertEqual(res_cancel.data['status'], 'cancelled')

        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')

    def test_full_catalog_sync_engine_run_execution(self):
        """Verify FullCatalogSyncEngine.run executes reverse scan and updates counters."""
        engine = FullCatalogSyncEngine(
            node=self.node,
            crawl_mode='full',
            reverse_order=True,
            max_pages=2,
            request_delay=0.0,
        )

        from core.providers.base import (
            NormalizedEpisode,
            NormalizedMovie,
            ProviderPageItem,
            ProviderPageResult,
        )

        mock_page_res = ProviderPageResult(
            page=1,
            total_pages=2,
            total_items=2,
            items=[
                ProviderPageItem(external_slug='phim-test-reverse-1', name='Phim 1'),
            ],
            adapter_type='kkphim_v3',
        )

        mock_norm_movie = NormalizedMovie(
            external_slug='phim-test-reverse-1',
            name='Phim Test Reverse 1',
            origin_name='Test Reverse 1',
            movie_type='single',
            status='completed',
        )
        mock_norm_eps = [
            NormalizedEpisode(
                name='Tập 1',
                slug='tap-1',
                number=1,
                audio_type='Vietsub',
                server_name='Vietsub #1',
                m3u8_url='https://cdn.example.com/1.m3u8',
            )
        ]

        with mock.patch.object(engine.adapter, 'fetch_recent_page', return_value=mock_page_res), \
             mock.patch.object(engine.adapter, 'fetch_movie_detail', return_value=(mock_norm_movie, mock_norm_eps)):
            summary = engine.run()

        self.assertEqual(summary['status'], 'completed')
        self.assertGreaterEqual(summary['items_processed'], 1)
        self.assertGreaterEqual(summary['items_success'], 1)

        job = ServerCrawlJob.objects.get(pk=engine.job.pk)
        self.assertEqual(job.status, 'completed')
        self.assertIsNotNone(job.completed_at)
        self.assertIn('completed_pages', job.checkpoint_data)

    def test_crawler_engine_distributed_lock_prevents_concurrent_run(self):
        """Verify distributed lock prevents 2 crawler workers from running concurrently on the same node."""
        from django.core.cache import cache

        engine1 = FullCatalogSyncEngine(node=self.node, crawl_mode='incremental', max_pages=1)
        engine2 = FullCatalogSyncEngine(node=self.node, crawl_mode='incremental', max_pages=1)

        lock_key = f"crawler_node_lock:{self.node.pk}"
        # Pre-acquire lock simulating another active job
        cache.set(lock_key, str(engine1.job.pk), timeout=7200)

        try:
            summary2 = engine2.run()
            self.assertEqual(summary2['status'], 'failed')
            self.assertIn("Máy chủ này đang có một tiến trình cào khác đang chạy", summary2['error'])

            engine2.job.refresh_from_db()
            self.assertEqual(engine2.job.status, 'failed')
            self.assertTrue(any(
                "Máy chủ này đang có một tiến trình cào khác đang chạy" in log.get('error', '')
                for log in engine2.job.error_log
            ))
        finally:
            cache.delete(lock_key)
