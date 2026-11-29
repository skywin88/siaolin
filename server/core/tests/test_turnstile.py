from unittest.mock import MagicMock, patch

import requests
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.turnstile import (
    TURNSTILE_ERROR_MESSAGE,
    TURNSTILE_MAX_TOKEN_LENGTH,
    TURNSTILE_TIMEOUT_SECONDS,
    TURNSTILE_VERIFY_URL,
    verify_turnstile_token,
)

TEST_SECRET_KEY = "test-turnstile-secret-do-not-use-in-prod"


class TurnstileUnitTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        TURNSTILE_ALLOWED_HOSTNAMES=[],
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_valid_token_succeeds_and_sends_expected_payload(self, mock_post):
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "success": True,
            "hostname": "meophim.net",
        }
        mock_post.return_value = mock_response

        ok, err = verify_turnstile_token("  valid-token-abc  ", remote_ip="203.0.113.42")

        self.assertTrue(ok)
        self.assertEqual(err, "")
        mock_post.assert_called_once_with(
            TURNSTILE_VERIFY_URL,
            data={
                "secret": TEST_SECRET_KEY,
                "response": "valid-token-abc",
                "remoteip": "203.0.113.42",
            },
            timeout=TURNSTILE_TIMEOUT_SECONDS,
        )

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_empty_none_whitespace_and_oversized_tokens_fail_without_http_call(self, mock_post):
        invalid_tokens = [
            "",
            None,
            "   \t\n  ",
            12345,
            ["token"],
            "a" * (TURNSTILE_MAX_TOKEN_LENGTH + 1),
        ]
        for bad_token in invalid_tokens:
            with self.subTest(bad_token=type(bad_token).__name__):
                ok, err = verify_turnstile_token(bad_token, remote_ip="203.0.113.10")
                self.assertFalse(ok)
                self.assertEqual(err, TURNSTILE_ERROR_MESSAGE)

        mock_post.assert_not_called()

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_invalid_or_expired_token_returns_generic_error_without_leaking_details(self, mock_post):
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "success": False,
            "error-codes": ["timeout-or-duplicate"],
        }
        mock_post.return_value = mock_response

        with self.assertLogs("core.turnstile", level="WARNING") as cm:
            ok, err = verify_turnstile_token("expired-token-xyz", remote_ip="203.0.113.11")

        self.assertFalse(ok)
        self.assertEqual(err, TURNSTILE_ERROR_MESSAGE)
        self.assertNotIn("timeout-or-duplicate", err)
        self.assertNotIn(TEST_SECRET_KEY, err)
        joined_logs = "\n".join(cm.output)
        self.assertNotIn(TEST_SECRET_KEY, joined_logs)
        self.assertNotIn("expired-token-xyz", joined_logs)

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_timeout_request_exception_and_malformed_json_fail_safely(self, mock_post):
        mock_post.side_effect = requests.Timeout("timed out")
        ok, err = verify_turnstile_token("valid-looking-token", remote_ip="203.0.113.12")
        self.assertFalse(ok)
        self.assertEqual(err, TURNSTILE_ERROR_MESSAGE)

        mock_post.side_effect = requests.ConnectionError("network down")
        ok, err = verify_turnstile_token("valid-looking-token", remote_ip="203.0.113.12")
        self.assertFalse(ok)
        self.assertEqual(err, TURNSTILE_ERROR_MESSAGE)

        bad_json_resp = MagicMock()
        bad_json_resp.json.side_effect = ValueError("No JSON object could be decoded")
        mock_post.side_effect = None
        mock_post.return_value = bad_json_resp
        ok, err = verify_turnstile_token("valid-looking-token", remote_ip="203.0.113.12")
        self.assertFalse(ok)
        self.assertEqual(err, TURNSTILE_ERROR_MESSAGE)

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY="",
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_missing_secret_key_in_production_fails_closed_without_network(self, mock_post):
        with self.assertLogs("core.turnstile", level="CRITICAL"):
            ok, err = verify_turnstile_token("some-token", remote_ip="203.0.113.13")

        self.assertFalse(ok)
        self.assertEqual(err, TURNSTILE_ERROR_MESSAGE)
        mock_post.assert_not_called()

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY="",
        DEBUG=True,
    )
    @patch("core.turnstile.requests.post")
    def test_missing_secret_key_in_debug_mode_skips_verification(self, mock_post):
        with self.assertLogs("core.turnstile", level="WARNING"):
            ok, err = verify_turnstile_token("", remote_ip="127.0.0.1")

        self.assertTrue(ok)
        self.assertEqual(err, "")
        mock_post.assert_not_called()

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        TURNSTILE_ALLOWED_HOSTNAMES=["meophim.net", "www.meophim.net"],
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_production_allowed_hostnames_enforced(self, mock_post):
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "success": True,
            "hostname": "evil-phishing.example",
        }
        mock_post.return_value = mock_response

        ok, err = verify_turnstile_token("token-host-mismatch", remote_ip="203.0.113.14")
        self.assertFalse(ok)
        self.assertEqual(err, TURNSTILE_ERROR_MESSAGE)

        mock_response.json.return_value = {
            "success": True,
            "hostname": "WWW.MEOPHIM.NET",
        }
        ok, err = verify_turnstile_token("token-host-ok", remote_ip="203.0.113.14")
        self.assertTrue(ok)
        self.assertEqual(err, "")


class TurnstileAuthIntegrationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.existing_email = "existing_turnstile@example.com"
        self.existing_password = "StrongPassword123!"
        self.user = User.objects.create_user(
            username=self.existing_email,
            email=self.existing_email,
            password=self.existing_password,
            first_name="Existing User",
        )

    def tearDown(self):
        cache.clear()

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        TURNSTILE_ALLOWED_HOSTNAMES=["meophim.net", "www.meophim.net"],
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_register_rejects_missing_and_invalid_token_without_creating_user(self, mock_post):
        resp_missing = self.client.post(
            "/api/users/register/",
            {
                "name": "Bot User",
                "email": "bot_missing@example.com",
                "password": "Password123!",
            },
            format="json",
            REMOTE_ADDR="127.0.0.1",
            HTTP_CF_CONNECTING_IP="198.51.100.1",
        )
        self.assertEqual(resp_missing.status_code, 400)
        self.assertEqual(resp_missing.data["detail"], TURNSTILE_ERROR_MESSAGE)
        self.assertFalse(User.objects.filter(email="bot_missing@example.com").exists())
        mock_post.assert_not_called()

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "success": False,
            "error-codes": ["invalid-input-response"],
        }
        mock_post.return_value = mock_response

        resp_invalid = self.client.post(
            "/api/users/register/",
            {
                "name": "Bot User",
                "email": "bot_invalid@example.com",
                "password": "Password123!",
                "cf_turnstile_token": "bad-token",
            },
            format="json",
            REMOTE_ADDR="127.0.0.1",
            HTTP_CF_CONNECTING_IP="198.51.100.2",
        )
        self.assertEqual(resp_invalid.status_code, 400)
        self.assertEqual(resp_invalid.data["detail"], TURNSTILE_ERROR_MESSAGE)
        self.assertFalse(User.objects.filter(email="bot_invalid@example.com").exists())

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        TURNSTILE_ALLOWED_HOSTNAMES=["meophim.net", "www.meophim.net"],
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_login_rejects_missing_invalid_and_nondict_payload(self, mock_post):
        resp_missing = self.client.post(
            "/api/users/login/",
            {
                "username": self.existing_email,
                "password": self.existing_password,
            },
            format="json",
            REMOTE_ADDR="127.0.0.1",
            HTTP_CF_CONNECTING_IP="198.51.100.3",
        )
        self.assertEqual(resp_missing.status_code, 400)
        self.assertEqual(resp_missing.data["detail"], TURNSTILE_ERROR_MESSAGE)
        self.assertNotIn("token", resp_missing.data)
        mock_post.assert_not_called()

        resp_nondict = self.client.post(
            "/api/users/login/",
            ["unexpected", "list"],
            format="json",
            REMOTE_ADDR="127.0.0.1",
            HTTP_CF_CONNECTING_IP="198.51.100.4",
        )
        self.assertEqual(resp_nondict.status_code, 400)
        self.assertEqual(resp_nondict.data["detail"], TURNSTILE_ERROR_MESSAGE)
        mock_post.assert_not_called()

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        TURNSTILE_ALLOWED_HOSTNAMES=["meophim.net", "www.meophim.net"],
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_register_and_login_succeed_with_valid_token_and_forward_cf_ip(self, mock_post):
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "success": True,
            "hostname": "meophim.net",
        }
        mock_post.return_value = mock_response

        reg_resp = self.client.post(
            "/api/users/register/",
            {
                "name": "Valid User",
                "email": "valid_turnstile@example.com",
                "password": "Password123!",
                "cf_turnstile_token": "valid-register-token",
            },
            format="json",
            REMOTE_ADDR="127.0.0.1",
            HTTP_CF_CONNECTING_IP="198.51.100.55",
        )
        self.assertEqual(reg_resp.status_code, 201)
        self.assertTrue(User.objects.filter(email="valid_turnstile@example.com").exists())
        mock_post.assert_called_with(
            TURNSTILE_VERIFY_URL,
            data={
                "secret": TEST_SECRET_KEY,
                "response": "valid-register-token",
                "remoteip": "198.51.100.55",
            },
            timeout=TURNSTILE_TIMEOUT_SECONDS,
        )

        login_resp = self.client.post(
            "/api/users/login/",
            {
                "username": "valid_turnstile@example.com",
                "password": "Password123!",
                "cf_turnstile_token": "valid-login-token",
            },
            format="json",
            REMOTE_ADDR="127.0.0.1",
            HTTP_CF_CONNECTING_IP="198.51.100.66",
        )
        self.assertEqual(login_resp.status_code, 200)
        self.assertIn("token", login_resp.data)
        mock_post.assert_called_with(
            TURNSTILE_VERIFY_URL,
            data={
                "secret": TEST_SECRET_KEY,
                "response": "valid-login-token",
                "remoteip": "198.51.100.66",
            },
            timeout=TURNSTILE_TIMEOUT_SECONDS,
        )

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_auth_endpoints_drf_throttling_blocks_burst_with_429(self, mock_post):
        # Register throttle defaults to 10/min
        reg_statuses = []
        for idx in range(11):
            resp = self.client.post(
                "/api/users/register/",
                {
                    "name": f"Burst {idx}",
                    "email": f"burst_{idx}@example.com",
                    "password": "Password123!",
                },
                format="json",
                REMOTE_ADDR="127.0.0.1",
                HTTP_CF_CONNECTING_IP="198.51.100.90",
            )
            reg_statuses.append(resp.status_code)

        self.assertEqual(reg_statuses[:10], [400] * 10)
        self.assertEqual(reg_statuses[10], 429)

        # Login throttle defaults to 15/min (separate client IP)
        login_statuses = []
        for _ in range(16):
            resp = self.client.post(
                "/api/users/login/",
                {
                    "username": self.existing_email,
                    "password": self.existing_password,
                },
                format="json",
                REMOTE_ADDR="127.0.0.1",
                HTTP_CF_CONNECTING_IP="198.51.100.91",
            )
            login_statuses.append(resp.status_code)

        self.assertEqual(login_statuses[:15], [400] * 15)
        self.assertEqual(login_statuses[15], 429)
        mock_post.assert_not_called()

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        TURNSTILE_ALLOWED_HOSTNAMES=["meophim.net", "www.meophim.net"],
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_private_and_loopback_ips_omitted_from_remoteip_payload(self, mock_post):
        from core.turnstile import _is_valid_turnstile_remote_ip, get_turnstile_remote_ip

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "success": True,
            "hostname": "meophim.net",
        }
        mock_post.return_value = mock_response

        private_ips = ["127.0.0.1", "::1", "10.0.0.1", "172.18.0.1", "192.168.1.5", "100.64.0.1", "fc00::1"]
        for bad_ip in private_ips:
            with self.subTest(ip=bad_ip):
                self.assertFalse(_is_valid_turnstile_remote_ip(bad_ip))
                mock_post.reset_mock()
                ok, err = verify_turnstile_token("valid-token-private-ip", remote_ip=bad_ip)
                self.assertTrue(ok)
                self.assertEqual(err, "")
                sent_data = mock_post.call_args.kwargs["data"]
                self.assertNotIn("remoteip", sent_data)
                self.assertEqual(sent_data["secret"], TEST_SECRET_KEY)
                self.assertEqual(sent_data["response"], "valid-token-private-ip")

        # Also verify get_turnstile_remote_ip returns None for loopback/private request
        fake_req = MagicMock()
        fake_req.META = {"REMOTE_ADDR": "127.0.0.1"}
        self.assertIsNone(get_turnstile_remote_ip(fake_req))

        fake_req_priv = MagicMock()
        fake_req_priv.META = {"REMOTE_ADDR": "172.18.0.1"}
        self.assertIsNone(get_turnstile_remote_ip(fake_req_priv))

        # Public & RFC 5737 test IPs remain valid
        self.assertTrue(_is_valid_turnstile_remote_ip("203.0.113.42"))
        self.assertTrue(_is_valid_turnstile_remote_ip("198.51.100.55"))

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        TURNSTILE_ALLOWED_HOSTNAMES=["meophim.net", "www.meophim.net"],
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_fallback_token_keys_work_on_login_and_register(self, mock_post):
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "success": True,
            "hostname": "meophim.net",
        }
        mock_post.return_value = mock_response

        reg_resp = self.client.post(
            "/api/users/register/",
            {
                "name": "Fallback Key User",
                "email": "fallback_turnstile@example.com",
                "password": "Password123!",
                "turnstile_token": "fallback-register-tok",
            },
            format="json",
            REMOTE_ADDR="127.0.0.1",
            HTTP_CF_CONNECTING_IP="198.51.100.70",
        )
        self.assertEqual(reg_resp.status_code, 201)
        self.assertEqual(mock_post.call_args.kwargs["data"]["response"], "fallback-register-tok")

        login_resp = self.client.post(
            "/api/users/login/",
            {
                "username": "fallback_turnstile@example.com",
                "password": "Password123!",
                "cf-turnstile-response": "fallback-login-tok",
            },
            format="json",
            REMOTE_ADDR="127.0.0.1",
            HTTP_CF_CONNECTING_IP="198.51.100.71",
        )
        self.assertEqual(login_resp.status_code, 200)
        self.assertIn("token", login_resp.data)
        self.assertEqual(mock_post.call_args.kwargs["data"]["response"], "fallback-login-tok")

    @override_settings(
        TURNSTILE_ENABLED=True,
        TURNSTILE_SECRET_KEY=TEST_SECRET_KEY,
        DEBUG=False,
    )
    @patch("core.turnstile.requests.post")
    def test_detailed_rejection_logging_includes_error_codes_and_hostname_without_leaking_secrets(self, mock_post):
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "success": False,
            "error-codes": ["invalid-input-response", "timeout-or-duplicate"],
            "hostname": "meophim.vip",
            "action": "login",
            "challenge_ts": "2026-11-21T02:00:00Z",
            "messages": ["token expired"],
        }
        mock_post.return_value = mock_response

        raw_token = "super-sensitive-raw-turnstile-token-999"
        with self.assertLogs("core.turnstile", level="WARNING") as cm:
            ok, err = verify_turnstile_token(raw_token, remote_ip="203.0.113.88")

        self.assertFalse(ok)
        self.assertEqual(err, TURNSTILE_ERROR_MESSAGE)
        joined = "\n".join(cm.output)
        self.assertIn("invalid-input-response", joined)
        self.assertIn("timeout-or-duplicate", joined)
        self.assertIn("meophim.vip", joined)
        self.assertNotIn(TEST_SECRET_KEY, joined)
        self.assertNotIn(raw_token, joined)

    def test_clean_env_value_helper_strips_quotes_and_whitespace(self):
        from server.settings.base import _clean_env_value

        self.assertEqual(_clean_env_value('  "0x4AAAAAA_secret"  '), "0x4AAAAAA_secret")
        self.assertEqual(_clean_env_value(" '0x4AAAAAA_secret' "), "0x4AAAAAA_secret")
        self.assertEqual(_clean_env_value("meophim.net"), "meophim.net")
        self.assertEqual(_clean_env_value('""'), "")
        self.assertEqual(_clean_env_value("  "), "")
        self.assertEqual(_clean_env_value(None), "")
