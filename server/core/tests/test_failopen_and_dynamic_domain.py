import time
from unittest import mock
from django.test import TestCase, Client, override_settings
from django.core.cache import cache, caches
from core.services.safe_cache import safe_incr_window, safe_incr
from core.views.stream_views import _is_allowed_v1_stream_origin


class FailOpenAndDynamicDomainTests(TestCase):
    def setUp(self):
        self.client = Client()

    def test_safe_incr_window_returns_int_on_cache_none(self):
        """When cache.incr returns None (common in django-redis IGNORE_EXCEPTIONS=True), safe_incr_window must return int 1."""
        with mock.patch.object(cache, 'incr', return_value=None):
            result = safe_incr_window(cache, 'test_mock_none_key', timeout=60)
            self.assertIsInstance(result, int)
            self.assertEqual(result, 1)

    def test_safe_incr_window_returns_int_on_cache_exception(self):
        """When cache.incr raises an exception (e.g. Redis connection refused), safe_incr_window must return int 1."""
        with mock.patch.object(cache, 'incr', side_effect=ConnectionError("Redis down")):
            result = safe_incr_window(cache, 'test_mock_exc_key', timeout=60)
            self.assertIsInstance(result, int)
            self.assertEqual(result, 1)

    def test_rate_limit_middleware_does_not_500_when_cache_returns_none(self):
        """
        Verify the exact bug report:
        if req_count > 600: TypeError: '>' not supported between instances of 'NoneType' and 'int'
        Ensure middleware runs safely without raising 500 when cache returns None.
        """
        security_cache = caches['security']
        with mock.patch.object(security_cache, 'incr', return_value=None):
            with mock.patch.object(cache, 'incr', return_value=None):
                res = self.client.get('/api/movies/dashboard-curated/')
                # Status may be 200 or 404 depending on database rows, but MUST NOT be 500!
                self.assertNotEqual(res.status_code, 500)

    def test_health_view_structure_and_status(self):
        """Verify GET /api/health/ and /health/ return expected JSON contract."""
        for path in ('/api/health/', '/health/'):
            res = self.client.get(path)
            self.assertIn(res.status_code, (200, 503))
            data = res.json()
            self.assertIn('status', data)
            self.assertIn(data['status'], ('ok', 'degraded', 'down'))
            self.assertIn('database', data)
            self.assertIn('ok', data['database'])
            self.assertIn('redis_core', data)
            self.assertIn('redis_cache', data)
            self.assertIn('disk_writable', data)
            self.assertIn('paths', data['disk_writable'])
            self.assertIn('time', data)

    @override_settings(ALLOWED_HOSTS=['*'], ALLOW_ANY_HOST=True)
    def test_dynamic_host_header_allowed(self):
        """When ALLOW_ANY_HOST=True, requests with any Host header must be accepted."""
        res = self.client.get('/api/health/', HTTP_HOST='completely-new-domain.com')
        self.assertEqual(res.status_code, 200)

    @override_settings(SITE_DOMAIN_LIST=['mysuperphim.org'])
    def test_stream_origin_accepts_site_domains_dynamically(self):
        """Stream origin check dynamically respects SITE_DOMAIN_LIST without hardcoding."""
        mock_req = mock.MagicMock()
        mock_req.get_host.return_value = 'mysuperphim.org'
        mock_req.META = {'HTTP_ORIGIN': 'https://mysuperphim.org', 'HTTP_REFERER': ''}
        self.assertTrue(_is_allowed_v1_stream_origin(mock_req))

        mock_req_www = mock.MagicMock()
        mock_req_www.get_host.return_value = 'www.mysuperphim.org'
        mock_req_www.META = {'HTTP_ORIGIN': 'https://www.mysuperphim.org', 'HTTP_REFERER': ''}
        self.assertTrue(_is_allowed_v1_stream_origin(mock_req_www))
