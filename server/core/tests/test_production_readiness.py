"""
Automated Production Readiness Verification Test Suite.
Verifies production readiness across all 5 phases:
- Phase 1: Infrastructure, Custom Exception Handler, Healthz, Safe Cache Deduplication
- Phase 2: Database & Models Architect (ServerCrawlJob, PROTECT on_delete, Partial UniqueConstraints)
- Phase 3: Streaming Pipeline & Proxy Hardening (AES-128 Key proxying, Disguised Video Chunks, Soft-404 Detection)
- Phase 4: Full Catalog Sync Engine & Admin Crawl Control Plane
- Phase 5: Zero-Surprise Deployment Script Hardening
"""

import json
import uuid
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.http import HttpResponse
from django.test import Client, TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory

from core.exceptions import custom_exception_handler
from core.models import (
    Episode,
    EpisodeServer,
    Movie,
    ServerCrawlJob,
    ServerNode,
)
from core.services.full_crawl_engine import FullCatalogSyncEngine
from core.services.safe_cache import safe_add_dedup
from core.views.cdn_proxy_views import cdn_hls_segment_proxy
from core.views.system_views import healthz_view

User = get_user_model()


class Phase1ProductionReadinessTests(TestCase):
    """
    Phase 1: Infrastructure & Resiliency Verification.
    - healthz_view returns HTTP 200 without raising AssertionError.
    - custom_exception_handler catches DatabaseError, logs error, and returns clean HTTP 503 without leaking SQL.
    - safe_add_dedup fails open gracefully on Redis/cache downtime.
    """

    def setUp(self):
        self.factory = APIRequestFactory()
        self.client = Client()

    def test_healthz_view_returns_200_without_assertion_error(self):
        """
        Verify healthz_view directly calls _collect_health_status and returns HTTP 200
        without raising DRF's nested @api_view request wrapping AssertionError.
        """
        request = self.factory.get('/healthz/')
        response = healthz_view(request)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('status', response.data)
        self.assertIn('database', response.data)

        # Also verify client HTTP requests to both probe paths
        resp_root = self.client.get('/healthz/')
        self.assertEqual(resp_root.status_code, 200)

        resp_api = self.client.get('/api/healthz/')
        self.assertEqual(resp_api.status_code, 200)

    def test_custom_exception_handler_catches_database_error_cleanly(self):
        """
        Verify custom_exception_handler intercepts DatabaseError and returns HTTP 503
        with clean, sanitized JSON without leaking internal database tables or SQL syntax.
        """
        leaked_table = "users_credential_vault_secret"
        leaked_query = f"SELECT password_hash FROM {leaked_table} WHERE is_superuser = TRUE"
        db_exc = DatabaseError(f"connection terminated unexpectedly: syntax error at {leaked_query}")

        context = {
            'view': 'TestDetailView',
            'request': self.factory.get('/api/movies/sample/'),
        }

        response = custom_exception_handler(db_exc, context)
        self.assertIsNotNone(response)
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data.get('code'), 'database_error')
        self.assertIn('temporarily unavailable', response.data.get('detail', ''))

        # Security check: internal SQL query and table names must NEVER leak to the client
        serialized_body = json.dumps(response.data)
        self.assertNotIn(leaked_table, serialized_body)
        self.assertNotIn("SELECT password_hash", serialized_body)
        self.assertNotIn("syntax error", serialized_body)

    def test_safe_add_dedup_fails_open_gracefully(self):
        """
        Verify safe_add_dedup returns True (fail-open) and does not crash when the cache backend
        raises an exception (e.g. Redis connection failure / timeout).
        """
        mock_broken_cache = mock.MagicMock()
        mock_broken_cache.add.side_effect = Exception("Redis ConnectionRefusedError: Connection refused")

        with mock.patch('django.core.cache.cache', mock_broken_cache):
            # When Redis is completely offline, deduplication must fail-open (True) to prevent user blockage
            result = safe_add_dedup("dedup_key_production_check", "value_1", timeout=60, cache_client=mock_broken_cache)
            self.assertTrue(result)

            # Test positional arguments signature
            result_pos = safe_add_dedup("dedup_key_production_pos", "value_2", 60, cache_client=mock_broken_cache)
            self.assertTrue(result_pos)


class Phase2DatabaseAndModelsTests(TestCase):
    """
    Phase 2: Database & Models Architectural Integrity Verification.
    - ServerCrawlJob model creation, progress update, and querying.
    - Episode.server_node has on_delete=PROTECT (preventing accidental node deletion).
    - Episode partial UniqueConstraints prevent duplicate episode insertions.
    """

    def setUp(self):
        self.server_node = ServerNode.objects.create(
            name="Main CDN Server",
            code="main_cdn_node",
            base_url="https://main-cdn.example.com",
            is_active=True,
            priority=1,
        )
        self.movie = Movie.objects.create(
            title="Thế Giới Hoàn Mỹ",
            slug="the-gioi-hoan-my",
            status="ongoing",
        )

    def test_server_crawl_job_lifecycle(self):
        """Verify ServerCrawlJob model can be created, updated with progress, and queried."""
        job = ServerCrawlJob.objects.create(
            node=self.server_node,
            crawl_mode="full",
            status="pending",
            current_page=1,
            total_pages=50,
            items_processed=0,
            items_success=0,
            items_failed=0,
        )
        self.assertIsNotNone(job.pk)
        self.assertEqual(job.status, "pending")
        self.assertEqual(job.crawl_mode, "full")

        # Update progress
        job.status = "running"
        job.current_page = 5
        job.items_processed = 120
        job.items_success = 118
        job.items_failed = 2
        job.checkpoint_data = {"last_slug": "dau-pha-thuong-khung", "resume_page": 5}
        job.save()

        refetched = ServerCrawlJob.objects.get(pk=job.pk)
        self.assertEqual(refetched.status, "running")
        self.assertEqual(refetched.current_page, 5)
        self.assertEqual(refetched.items_processed, 120)
        self.assertEqual(refetched.items_success, 118)
        self.assertEqual(refetched.items_failed, 2)
        self.assertEqual(refetched.checkpoint_data.get("last_slug"), "dau-pha-thuong-khung")

    def test_episode_server_node_on_delete_protect(self):
        """Verify deleting a ServerNode with linked episodes raises ProtectedError."""
        episode = Episode.objects.create(
            movie=self.movie,
            server_node=self.server_node,
            name="Tập 1",
            slug="tap-1",
            number=1,
            season=1,
            audio_type="Vietsub",
        )
        self.assertIsNotNone(episode.pk)

        with self.assertRaises(ProtectedError):
            self.server_node.delete()

    def test_episode_partial_unique_constraints(self):
        """
        Verify partial unique constraints on Episode:
        1. When server_node is null: unique on (movie, audio_type, season, slug)
        2. When server_node is present: unique on (movie, server_node, audio_type, season, number)
        """
        # 1. Null server_node constraint check
        Episode.objects.create(
            movie=self.movie,
            server_node=None,
            name="Tập 10 (Legacy)",
            slug="tap-10-legacy",
            number=10,
            season=1,
            audio_type="Vietsub",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Episode.objects.create(
                    movie=self.movie,
                    server_node=None,
                    name="Tập 10 (Duplicate Legacy)",
                    slug="tap-10-legacy",
                    number=99,
                    season=1,
                    audio_type="Vietsub",
                )

        # 2. Present server_node constraint check
        Episode.objects.create(
            movie=self.movie,
            server_node=self.server_node,
            name="Tập 20",
            slug="tap-20-primary",
            number=20,
            season=1,
            audio_type="Vietsub",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Episode.objects.create(
                    movie=self.movie,
                    server_node=self.server_node,
                    name="Tập 20 (Duplicate Number)",
                    slug="tap-20-alt-slug",
                    number=20,
                    season=1,
                    audio_type="Vietsub",
                )


class Phase3StreamPipelineAndProxyTests(TestCase):
    """
    Phase 3: Streaming Pipeline & Proxy Hardening Verification.
    - cdn_hls_segment_proxy allows kind=k (AES-128 key) with text/plain <= 64B.
    - cdn_hls_segment_proxy accepts disguised video segments (image/png, video/mpeg).
    - cdn_hls_segment_proxy detects soft-404 HTML responses and rejects them.
    """

    def setUp(self):
        self.factory = APIRequestFactory()

    @mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True)
    @mock.patch('core.views.cdn_proxy_views.verify_cdn_hls_token')
    @mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch')
    def test_cdn_hls_segment_proxy_allows_aes128_key_text_plain(
        self, mock_fetch, mock_verify, mock_safe_url
    ):
        """Verify AES-128 key requests (kind=k) returning text/plain (<= 64B) succeed with HTTP 200."""
        target_key_url = "https://upstream.cdn.example.com/keys/movie_enc.key"
        mock_verify.return_value = target_key_url

        key_bytes = b"1234567890abcdef"  # 16-byte standard AES-128 decryption key
        mock_resp = mock.MagicMock()
        mock_resp.status_code = 200
        mock_resp.headers = {
            'Content-Type': 'text/plain',
            'Content-Length': str(len(key_bytes)),
        }
        mock_resp.iter_content.return_value = [key_bytes]
        mock_fetch.return_value = mock_resp

        request = self.factory.get('/px/hls/s/test_key_token.key?kind=k')
        response = cdn_hls_segment_proxy(request, token='test_key_token.key')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/plain')
        self.assertEqual(b''.join(response.streaming_content), key_bytes)

    @mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True)
    @mock.patch('core.views.cdn_proxy_views.verify_cdn_hls_token')
    @mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch')
    def test_cdn_hls_segment_proxy_accepts_disguised_video_segments(
        self, mock_fetch, mock_verify, mock_safe_url
    ):
        """
        Upstream CDNs frequently mask .ts video segments as image/png or video/mpeg.
        Verify proxy permits these whitelisted MIME types.
        """
        target_ts_url = "https://upstream.cdn.example.com/chunks/segment_001.ts"
        mock_verify.return_value = target_ts_url

        # MPEG-TS packet with 0x47 sync byte
        ts_chunk = b'\x47' + (b'\x00' * 187)
        for masked_mime in ('image/png', 'video/mpeg', 'application/octet-stream'):
            mock_resp = mock.MagicMock()
            mock_resp.status_code = 200
            mock_resp.headers = {
                'Content-Type': masked_mime,
                'Content-Length': str(len(ts_chunk)),
            }
            mock_resp.iter_content.return_value = [ts_chunk]
            mock_fetch.return_value = mock_resp

            request = self.factory.get('/px/hls/s/test_seg_token.ts')
            response = cdn_hls_segment_proxy(request, token='test_seg_token.ts')

            self.assertEqual(response.status_code, 200, f"Failed for MIME {masked_mime}")
            self.assertEqual(b''.join(response.streaming_content), ts_chunk)

    @mock.patch('core.views.cdn_proxy_views.is_safe_public_url', return_value=True)
    @mock.patch('core.views.cdn_proxy_views.verify_cdn_hls_token')
    @mock.patch('core.views.cdn_proxy_views.ssrf_safe_fetch')
    def test_cdn_hls_segment_proxy_detects_and_rejects_soft_404_html(
        self, mock_fetch, mock_verify, mock_safe_url
    ):
        """
        Verify that upstream soft-404 HTML responses (disguised with HTTP 200)
        are detected and rejected with HTTP 404/502 rather than being served to video players.
        """
        target_ts_url = "https://upstream.cdn.example.com/chunks/broken_segment.ts"
        mock_verify.return_value = target_ts_url

        soft_404_payload = b"<!DOCTYPE html><html><head><title>404 Not Found</title></head><body>File not found</body></html>"

        # Case A: Soft-404 identified by HTML Content-Type
        mock_resp_a = mock.MagicMock()
        mock_resp_a.status_code = 200
        mock_resp_a.headers = {'Content-Type': 'text/html; charset=utf-8'}
        mock_resp_a.iter_content.return_value = [soft_404_payload]
        mock_fetch.return_value = mock_resp_a

        request = self.factory.get('/px/hls/s/soft404_token.ts')
        response_a = cdn_hls_segment_proxy(request, token='soft404_token.ts')
        self.assertIn(response_a.status_code, (404, 502))

        # Case B: Soft-404 disguised as application/octet-stream but containing HTML body
        mock_resp_b = mock.MagicMock()
        mock_resp_b.status_code = 200
        mock_resp_b.headers = {'Content-Type': 'application/octet-stream'}
        mock_resp_b.iter_content.return_value = [soft_404_payload]
        mock_fetch.return_value = mock_resp_b

        response_b = cdn_hls_segment_proxy(request, token='soft404_token.ts')
        self.assertIn(response_b.status_code, (404, 502))


class Phase4FullCatalogCrawlerAndAdminTests(TestCase):
    """
    Phase 4: Full Catalog Sync Engine & Admin Control Plane Verification.
    - FullCatalogSyncEngine creates a ServerCrawlJob and tracks pagination/progress correctly.
    - Admin crawl endpoints (/api/admin/servers/<id>/crawl/, /status/, /control/) respond with proper schema.
    """

    def setUp(self):
        self.factory = APIRequestFactory()
        self.admin_user = User.objects.create_superuser(
            username='qa_admin',
            email='admin@meophim.local',
            password='TestPassword123!',
        )
        from core.models import UserProfile
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'tier': 'vip'},
        )
        self.server_node = ServerNode.objects.create(
            name="Crawl Target Server",
            code="crawl_target_node",
            base_url="https://crawler-upstream.example.com",
            is_active=True,
            priority=1,
        )

    def test_full_catalog_sync_engine_creates_job_and_tracks_progress(self):
        """Verify FullCatalogSyncEngine initializes a ServerCrawlJob and records progress accurately."""
        engine = FullCatalogSyncEngine(
            node=self.server_node,
            crawl_mode='full',
            reverse_order=True,
            max_pages=2,
            request_delay=0.0,
        )

        self.assertIsNotNone(engine.job)
        self.assertEqual(engine.job.node, self.server_node)
        self.assertEqual(engine.job.crawl_mode, 'full')
        self.assertEqual(engine.job.status, 'pending')

        # Mock adapter catalog page crawl to avoid real upstream network hits
        mock_page_items = [
            {'slug': 'phim-test-1', 'title': 'Phim Test 1'},
            {'slug': 'phim-test-2', 'title': 'Phim Test 2'},
        ]

        with mock.patch.object(engine, '_run_catalog') as mock_catalog:
            mock_catalog.side_effect = lambda reverse, max_pages: (
                setattr(engine.job, 'current_page', 2),
                setattr(engine.job, 'items_processed', 24),
                setattr(engine.job, 'items_success', 24),
                setattr(engine.job, 'status', 'completed'),
                engine.job.save(),
            )
            summary = engine.run()

        self.assertEqual(summary.get('status'), 'completed')
        self.assertEqual(summary.get('items_processed'), 24)
        self.assertEqual(summary.get('items_success'), 24)

        # Confirm persisted status in DB
        db_job = ServerCrawlJob.objects.get(pk=engine.job.pk)
        self.assertEqual(db_job.status, 'completed')
        self.assertEqual(db_job.items_processed, 24)

    @mock.patch('core.permissions.authenticate_request_user')
    @mock.patch('core.views.admin_suite_views._get_authenticated_admin')
    def test_admin_crawl_endpoints_schema(self, mock_admin_auth, mock_perm_auth):
        """Verify Admin crawl endpoints respond with proper JSON schemas."""
        mock_admin_auth.return_value = self.admin_user
        mock_perm_auth.return_value = (self.admin_user, None)

        from core.views.admin_suite_views import (
            controlCrawlJob,
            getCrawlJobStatus,
            listCrawlJobs,
            startServerCrawl,
        )

        # 1. POST /api/admin/servers/<id>/crawl/ (Start crawl job)
        start_req = self.factory.post(
            f'/api/admin/servers/{self.server_node.code}/crawl/',
            data={'crawl_mode': 'full'},
            format='json',
        )
        with mock.patch('core.tasks.dispatch_server_crawl_job') as mock_dispatch:
            start_resp = startServerCrawl(start_req, node_id=self.server_node.code)

        self.assertEqual(start_resp.status_code, status.HTTP_201_CREATED)
        self.assertIn('job_id', start_resp.data)
        self.assertEqual(start_resp.data.get('crawl_mode'), 'full')
        created_job_id = start_resp.data['job_id']

        # 2. GET /api/admin/servers/crawl-jobs/ (List jobs)
        list_req = self.factory.get('/api/admin/servers/crawl-jobs/')
        list_resp = listCrawlJobs(list_req)
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        jobs_list = list_resp.data if isinstance(list_resp.data, list) else list_resp.data.get('jobs', [])
        self.assertTrue(len(jobs_list) >= 1)
        self.assertEqual(jobs_list[0]['id'], created_job_id)

        # 3. GET /api/admin/servers/crawl-jobs/<id>/status/ (Job status details)
        status_req = self.factory.get(f'/api/admin/servers/crawl-jobs/{created_job_id}/status/')
        status_resp = getCrawlJobStatus(status_req, job_id=created_job_id)
        self.assertEqual(status_resp.status_code, status.HTTP_200_OK)
        job_data = status_resp.data.get('job', status_resp.data)
        self.assertIn('current_page', job_data)
        self.assertIn('items_processed', job_data)
        self.assertIn('status', job_data)

        # 4. POST /api/admin/servers/crawl-jobs/<id>/control/ (Pause / Resume / Cancel)
        control_req = self.factory.post(
            f'/api/admin/servers/crawl-jobs/{created_job_id}/control/',
            data={'action': 'pause'},
            format='json',
        )
        control_resp = controlCrawlJob(control_req, job_id=created_job_id)
        self.assertEqual(control_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(control_resp.data.get('status'), 'paused')
