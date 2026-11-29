import uuid
from unittest import mock

from django.core.cache import cache
from django.test import RequestFactory, TestCase

from core.cache_keys import (
    CURATED_DASHBOARD_STALE_KEY,
    invalidate_movie_caches,
)
from core.models import Episode, Movie, ServerNode
from core.tasks import (
    jit_sync_movie_task,
    rebuild_curated_dashboard_cache_task,
    trigger_on_demand_self_heal,
)
from core.views.movie_views import (
    _trigger_on_demand_self_heal,
    getCuratedDashboard,
    getFilteredMovies,
    getMovie,
    getMovies,
    getTopMovies,
)


class MultiTierCacheAndJITDecouplingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.rf = RequestFactory()
        self.node = ServerNode.objects.filter(is_active=True).first()
        if not self.node:
            self.node = ServerNode.objects.create(
                name='Test Server 1',
                code=f"test-srv-{uuid.uuid4().hex[:6]}",
                is_active=True,
                is_crawlable=True,
                server_kind='vip',
                priority=1,
            )

        self.playable_movie = Movie.objects.create(
            name='Playable Movie',
            slug=f"playable-movie-{uuid.uuid4().hex[:6]}",
            country='Hàn Quốc',
            genres='Hành Động, Kinh Dị',
            is_published=True,
            isMovie=True,
            year=2026,
            sync_status='OK',
        )
        self.episode = Episode.objects.create(
            movie=self.playable_movie,
            server_node=self.node,
            season=1,
            number=1,
            name='Tập 1',
            stream_type='hls',
            raw_m3u8_url='https://cdn.example.com/hls/ep1.m3u8',
            hls_url='https://cdn.example.com/hls/ep1.m3u8',
            is_active=True,
        )

        self.missing_ep_movie = Movie.objects.create(
            name='Missing Episode Movie',
            slug=f"missing-ep-movie-{uuid.uuid4().hex[:6]}",
            country='Trung Quốc',
            genres='Bí Ẩn',
            is_published=True,
            isMovie=True,
            year=2026,
            sync_status='INCOMPLETE',
        )

        self.draft_movie = Movie.objects.create(
            name='Draft Movie',
            slug=f"draft-movie-{uuid.uuid4().hex[:6]}",
            is_published=False,
            isMovie=True,
        )

    def test_public_apis_cache_control_headers(self):
        """
        getMovies, getTopMovies, getCuratedDashboard, getFilteredMovies must return:
        Cache-Control: public, s-maxage=60, stale-while-revalidate=300
        """
        expected_cc = 'public, s-maxage=60, stale-while-revalidate=300'

        # 1. getMovies (fresh and cached)
        req = self.rf.get('/api/movies/')
        r_movies = getMovies(req)
        self.assertEqual(r_movies.status_code, 200)
        self.assertEqual(r_movies.get('Cache-Control'), expected_cc)

        r_movies_cached = getMovies(req)
        self.assertEqual(r_movies_cached.status_code, 200)
        self.assertEqual(r_movies_cached.get('Cache-Control'), expected_cc)

        # 2. getTopMovies (fresh and cached)
        req_top = self.rf.get('/api/movies/top/')
        r_top = getTopMovies(req_top)
        self.assertEqual(r_top.status_code, 200)
        self.assertEqual(r_top.get('Cache-Control'), expected_cc)

        r_top_cached = getTopMovies(req_top)
        self.assertEqual(r_top_cached.status_code, 200)
        self.assertEqual(r_top_cached.get('Cache-Control'), expected_cc)

        # 3. getCuratedDashboard (Phase 1 short edge micro-cache)
        expected_curated_cc = 'public, max-age=0, s-maxage=2, stale-while-revalidate=10, must-revalidate'
        req_dash = self.rf.get('/api/curated-dashboard/')
        r_dash = getCuratedDashboard(req_dash)
        self.assertEqual(r_dash.status_code, 200)
        self.assertEqual(r_dash.get('Cache-Control'), expected_curated_cc)

        r_dash_cached = getCuratedDashboard(req_dash)
        self.assertEqual(r_dash_cached.status_code, 200)
        self.assertEqual(r_dash_cached.get('Cache-Control'), expected_curated_cc)

        # 4. getFilteredMovies (fresh and cached)
        req_filter = self.rf.get('/api/movies/filter/')
        r_filter = getFilteredMovies(req_filter)
        self.assertEqual(r_filter.status_code, 200)
        self.assertEqual(r_filter.get('Cache-Control'), expected_cc)

        r_filter_cached = getFilteredMovies(req_filter)
        self.assertEqual(r_filter_cached.status_code, 200)
        self.assertEqual(r_filter_cached.get('Cache-Control'), expected_cc)

    def test_get_movie_cache_control_headers(self):
        """
        getMovie must return:
        - Published & playable: Cache-Control: public, s-maxage=30, stale-while-revalidate=120
        - Draft / unpublished: Cache-Control: private, no-store...
        - Missing episodes / actively syncing: Cache-Control: no-store, no-cache, must-revalidate, max-age=0
        """
        # Published & playable
        req = self.rf.get(f"/api/movies/{self.playable_movie.slug}/")
        r_play = getMovie(req, self.playable_movie.slug)
        self.assertEqual(r_play.status_code, 200)
        self.assertEqual(
            r_play.get('Cache-Control'),
            'public, s-maxage=30, stale-while-revalidate=120',
        )

        # Cached published & playable
        r_play_cached = getMovie(req, self.playable_movie.slug)
        self.assertEqual(r_play_cached.status_code, 200)
        self.assertEqual(
            r_play_cached.get('Cache-Control'),
            'public, s-maxage=30, stale-while-revalidate=120',
        )

        # Missing episodes (syncing)
        req_miss = self.rf.get(f"/api/movies/{self.missing_ep_movie.slug}/")
        with mock.patch('core.views.movie_views._trigger_on_demand_self_heal') as mock_bg:
            r_miss = getMovie(req_miss, self.missing_ep_movie.slug)
            self.assertEqual(r_miss.status_code, 200)
            self.assertEqual(
                r_miss.get('Cache-Control'),
                'no-store, no-cache, must-revalidate, max-age=0',
            )

        # Draft / unpublished movie
        req_draft = self.rf.get(f"/api/movies/{self.draft_movie.slug}/")
        # Anonymous viewing unpublished returns 404
        r_draft = getMovie(req_draft, self.draft_movie.slug)
        self.assertEqual(r_draft.status_code, 404)

    def test_jit_scraping_decoupled_no_sync_worker_blocking(self):
        """
        When a movie with 0 episodes is requested:
        1. Synchronous `_run_sync_jit_self_heal` is NOT called.
        2. Non-blocking `_trigger_on_demand_self_heal` is dispatched.
        3. Response returns immediately with `episodes_syncing = True`.
        """
        req = self.rf.get(f"/api/movies/{self.missing_ep_movie.slug}/")

        with mock.patch('core.views.movie_views._run_sync_jit_self_heal') as mock_sync_heal, \
             mock.patch('core.views.movie_views._trigger_on_demand_self_heal') as mock_bg_heal:
            resp = getMovie(req, self.missing_ep_movie.slug)

            self.assertEqual(resp.status_code, 200)
            # Synchronous JIT MUST NOT be called (prevents Gunicorn worker blocking)
            mock_sync_heal.assert_not_called()
            # Background JIT MUST be dispatched
            mock_bg_heal.assert_called_once()
            # Client receives episodes_syncing = True immediately
            self.assertTrue(resp.data.get('episodes_syncing'))

    def test_curated_dashboard_stale_fallback_not_deleted_on_crawler_invalidation(self):
        """
        invalidate_movie_caches MUST NOT delete CURATED_DASHBOARD_STALE_KEY,
        preventing cache stampedes so visitors always get instant stale fallback.
        """
        stale_sample_data = {'hero': [{'title': 'Stale Hero Banner'}], 'korean': []}
        cache.set(CURATED_DASHBOARD_STALE_KEY, stale_sample_data, timeout=3600)

        # Crawler invalidates movie caches with catalog bump
        deleted_keys = invalidate_movie_caches(
            movie_id=str(self.playable_movie._id),
            slug=self.playable_movie.slug,
            bump_catalog=True,
        )

        self.assertNotIn(CURATED_DASHBOARD_STALE_KEY, deleted_keys)
        self.assertEqual(cache.get(CURATED_DASHBOARD_STALE_KEY), stale_sample_data)

    def test_rebuild_curated_dashboard_cache_task_populates_stale_and_fresh_cache(self):
        """rebuild_curated_dashboard_cache_task executes and populates cache."""
        result = rebuild_curated_dashboard_cache_task()
        self.assertEqual(result.get('status'), 'ok')
        self.assertEqual(result.get('http_status'), 200)

        stale_val = cache.get(CURATED_DASHBOARD_STALE_KEY)
        self.assertIsNotNone(stale_val)
        self.assertIn('hero', stale_val)
        self.assertIn('korean', stale_val)

    def test_trigger_on_demand_self_heal_task_accepts_uuid_or_slug(self):
        """trigger_on_demand_self_heal Celery task works with both movie UUID and slug."""
        with mock.patch('core.services.kkphim_sync_service.sync_movie_detail') as mock_sync:
            mock_sync.return_value = mock.Mock(
                success=True,
                sync_status='SUCCESS',
                movie_id=str(self.playable_movie._id),
                episodes_synced=1,
                error=None,
            )

            # Test calling with UUID string
            res_id = trigger_on_demand_self_heal(str(self.playable_movie._id))
            self.assertTrue(res_id.get('success'))

            # Test calling with slug string
            res_slug = trigger_on_demand_self_heal(self.playable_movie.slug)
            self.assertTrue(res_slug.get('success'))
