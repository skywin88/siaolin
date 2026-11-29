import uuid
from unittest.mock import MagicMock, patch
from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from core.models import Advertisement, Movie, UserProfile
from core.serializers import ensure_vip_status_fresh
from core.services.telemetry_service import (
    TelemetryEngine,
    _get_redis_connection,
    _set_fixed_expire_48h,
)
from core.views.ad_views import (
    _buffer_ad_metric,
    flush_ad_metrics,
    getLayoutPlacements,
    neutralTelemetryPing,
    trackAdClick,
    trackAdImpression,
)
from core.views.telemetry_views import playback_heartbeat_view


class TelemetryRedisDecouplingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()

    def test_get_redis_connection_reads_redis_core_url(self):
        """_get_redis_connection must prioritize REDIS_CORE_URL over REDIS_URL."""
        with patch('core.services.telemetry_service._REDIS_CLIENT', None), \
             patch('core.services.telemetry_service._REDIS_RETRY_AFTER', 0.0), \
             patch('redis.from_url') as mock_from_url:
            mock_client = MagicMock()
            mock_from_url.return_value = mock_client

            with override_settings(
                REDIS_CORE_URL='redis://:core_pass@redis_core:6379/1',
                REDIS_URL='redis://:default_pass@redis_cache:6379/0',
            ):
                conn = _get_redis_connection()
                self.assertIsNotNone(conn)
                mock_from_url.assert_called_once_with(
                    'redis://:core_pass@redis_core:6379/1',
                    decode_responses=True,
                    socket_timeout=1.0,
                )

    def test_set_fixed_expire_48h_pipeline_support(self):
        """_set_fixed_expire_48h must support both pipeline and client without error."""
        mock_pipe = MagicMock()
        _set_fixed_expire_48h(mock_pipe, 'analytics:test_key', 172800)
        mock_pipe.expire.assert_called_once_with('analytics:test_key', 172800, nx=True)

    def test_record_view_with_buffer_batches_in_pipeline(self):
        """record_view_with_buffer must batch visitor, milestone, and counters in a single pipeline execute."""
        movie = Movie.objects.create(name="Pipeline Test Movie", views=0)
        mock_redis = MagicMock()
        mock_pipe = MagicMock()
        mock_redis.pipeline.return_value = mock_pipe
        # Lua script returns 1 (buffered count)
        mock_redis.eval.return_value = 1

        with patch('core.services.telemetry_service._get_redis_connection', return_value=mock_redis):
            res = TelemetryEngine.record_view_with_buffer(
                movie_id=str(movie._id),
                client_ip='198.51.100.1',
                user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
                episode_number=1,
                device_type='desktop',
                os_name='Windows',
                browser_name='Chrome',
                country='VN',
            )
            self.assertTrue(res['counted'])
            # Must create a pipeline and call execute() exactly once
            mock_redis.pipeline.assert_called_once()
            mock_pipe.execute.assert_called_once()
            # Verify pipeline received pfadd and incr operations
            self.assertTrue(mock_pipe.pfadd.called)
            self.assertTrue(mock_pipe.incr.called)

    def test_record_heartbeat_batches_in_pipeline(self):
        """record_heartbeat must batch duration and lua execution in pipeline without separate sequential RTTs."""
        movie = Movie.objects.create(name="Heartbeat Movie", views=0)
        mock_redis = MagicMock()
        mock_pipe = MagicMock()
        mock_redis.pipeline.return_value = mock_pipe

        with patch('core.services.telemetry_service._get_redis_connection', return_value=mock_redis):
            res = TelemetryEngine.record_heartbeat(
                session_id='sess_test_123',
                movie_id=str(movie._id),
                is_playing=True,
                duration_seconds=30,
            )
            self.assertTrue(res['ok'])
            mock_redis.pipeline.assert_called_once()
            mock_pipe.execute.assert_called_once()

    def test_playback_heartbeat_view_uses_core_redis(self):
        """playback_heartbeat_view must use persistent core redis pipeline."""
        movie = Movie.objects.create(name="Heartbeat View Movie", views=0)
        req = self.factory.post(
            '/api/v1/telemetry/heartbeat/',
            {
                'movie_id': str(movie._id),
                'episode_number': 1,
                'playback_seconds': 30,
                'event_type': 'heartbeat',
            },
            format='json',
        )

        mock_redis = MagicMock()
        mock_pipe = MagicMock()
        mock_redis.pipeline.return_value = mock_pipe

        with patch('core.services.telemetry_service._get_redis_connection', return_value=mock_redis):
            resp = playback_heartbeat_view(req)
            self.assertEqual(resp.status_code, 200)
            mock_pipe.hincrby.assert_called_once_with('movie:views:buffer', str(movie._id), 1)
            mock_pipe.execute.assert_called_once()


class AdViewsRedisDecouplingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.ad = Advertisement.objects.create(
            title="Sponsor Test Ad",
            placement="banner",
            position="banner",
            media_type="image",
            media_url="https://example.com/ad.jpg",
            target_url="https://example.com",
            is_active=True,
            impressions=10,
            clicks=2,
        )

    def test_buffer_ad_metric_uses_redis_hincrby_without_sync_flush(self):
        """_buffer_ad_metric must use atomic HINCRBY on Redis and NEVER call flush_ad_metrics."""
        mock_redis = MagicMock()
        mock_redis.hincrby.return_value = 5

        with patch('core.services.telemetry_service._get_redis_connection', return_value=mock_redis), \
             patch('core.views.ad_views.flush_ad_metrics') as mock_flush:
            val = _buffer_ad_metric(self.ad._id, kind='imp')
            self.assertEqual(val, 5)
            mock_redis.hincrby.assert_called_once_with('ad_metrics_imp', str(self.ad._id), 1)
            mock_flush.assert_not_called()

            val_clk = _buffer_ad_metric(self.ad._id, kind='click')
            self.assertEqual(val_clk, 5)
            mock_redis.hincrby.assert_called_with('ad_metrics_click', str(self.ad._id), 1)
            mock_flush.assert_not_called()

    def test_track_ad_impression_and_click_no_db_write(self):
        """trackAdImpression and trackAdClick must execute with zero DB flush inside handler."""
        mock_redis = MagicMock()
        mock_redis.hincrby.return_value = 1

        with patch('core.services.telemetry_service._get_redis_connection', return_value=mock_redis), \
             patch('core.views.ad_views.flush_ad_metrics') as mock_flush:
            req_imp = self.factory.post(f'/api/ads/{self.ad._id}/impression/')
            resp_imp = trackAdImpression(req_imp, pk=str(self.ad._id))
            self.assertEqual(resp_imp.status_code, 200)
            mock_flush.assert_not_called()

            req_clk = self.factory.post(f'/api/ads/{self.ad._id}/click/')
            resp_clk = trackAdClick(req_clk, pk=str(self.ad._id))
            self.assertEqual(resp_clk.status_code, 200)
            mock_flush.assert_not_called()

    def test_neutral_telemetry_ping_no_db_write(self):
        """neutralTelemetryPing must track metrics into Redis without synchronous DB flush."""
        mock_redis = MagicMock()
        mock_redis.hincrby.return_value = 1

        with patch('core.services.telemetry_service._get_redis_connection', return_value=mock_redis), \
             patch('core.views.ad_views.flush_ad_metrics') as mock_flush:
            req = self.factory.post(
                '/api/v1/telemetry/p/',
                {'id': str(self.ad._id), 'type': 'impression'},
                format='json',
            )
            resp = neutralTelemetryPing(req)
            self.assertEqual(resp.status_code, 200)
            mock_flush.assert_not_called()
            mock_redis.hincrby.assert_called_once_with('ad_metrics_imp', str(self.ad._id), 1)

    def test_flush_ad_metrics_drains_redis_hashes_in_single_transaction(self):
        """flush_ad_metrics must drain ad_metrics_imp/click and perform bulk update in atomic transaction."""
        ad_id_str = str(self.ad._id)
        mock_redis = MagicMock()

        # Simulate Redis having metrics in processing keys after rename
        def mock_hgetall(key):
            if 'ad_metrics_imp' in key:
                return {ad_id_str.encode('utf-8'): b'15'}
            if 'ad_metrics_click' in key:
                return {ad_id_str.encode('utf-8'): b'4'}
            return {}

        mock_redis.hgetall.side_effect = mock_hgetall

        with patch('core.services.telemetry_service._get_redis_connection', return_value=mock_redis):
            res = flush_ad_metrics()
            self.assertEqual(res['flushed'], 1)
            self.assertEqual(res['failed'], 0)

            # Check DB updated accurately
            self.ad.refresh_from_db()
            self.assertEqual(self.ad.impressions, 10 + 15)
            self.assertEqual(self.ad.clicks, 2 + 4)

            # Processing keys were deleted after commit
            self.assertEqual(mock_redis.delete.call_count, 2)

    def test_ensure_vip_status_fresh_is_read_only_on_get(self):
        """ensure_vip_status_fresh must NOT call profile.save() synchronously."""
        from django.contrib.auth.models import User
        user = User.objects.create_user(username=f'testvip_{uuid.uuid4().hex[:8]}')
        profile = getattr(user, 'profile', None) or UserProfile.objects.filter(user=user).first()
        profile.tier = 'vip'
        profile.vip_expires_at = timezone.now() - timezone.timedelta(days=1)
        UserProfile.objects.filter(pk=profile.pk).update(tier='vip', vip_expires_at=profile.vip_expires_at)
        profile.refresh_from_db()

        with patch.object(profile, 'save') as mock_save, \
             patch('core.tasks.sync_expired_vip_profile_task.delay') as mock_task_delay:
            updated = ensure_vip_status_fresh(profile, auto_persist=False)
            self.assertEqual(updated.tier, 'free')
            # Synchronous save must NOT be called on GET!
            mock_save.assert_not_called()
            # Celery task delay was dispatched for async persistence
            mock_task_delay.assert_called_once_with(str(user.id))

    def test_get_layout_placements_public_cache_control_headers(self):
        """getLayoutPlacements must return public Cache-Control headers for anonymous viewers."""
        req = self.factory.get('/api/v1/layout/placements/?device=desktop')
        resp = getLayoutPlacements(req)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('public', resp['Cache-Control'])
        self.assertIn('s-maxage=60', resp['Cache-Control'])
        self.assertIn('stale-while-revalidate=180', resp['Cache-Control'])
