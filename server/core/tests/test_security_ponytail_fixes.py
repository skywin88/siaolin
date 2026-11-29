import uuid
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from core.authentication import CookieJWTAuthentication
from core.middleware import DynamicIPHostMiddleware, get_client_ip
from core.models import (
    AdminAuditLog,
    ChatMessage,
    Movie,
    TokenDepositOrder,
    UserProfile,
)
from core.serializers import _is_admin_request
from core.services.transcoder import FFmpegHLSTranscoder
from server.settings import base as base_settings


class PonytailSecurityFixesTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.rf = RequestFactory()

        self.superadmin = User.objects.create_superuser(
            username="sec_superadmin",
            email="super@example.com",
            password="StrongPassword123!",
        )
        UserProfile.objects.update_or_create(
            user=self.superadmin,
            defaults={"role": "superadmin", "is_banned": False},
        )

        self.moderator = User.objects.create_user(
            username="sec_mod",
            email="mod@example.com",
            password="StrongPassword123!",
            is_staff=True,
        )
        UserProfile.objects.update_or_create(
            user=self.moderator,
            defaults={"role": "moderator", "is_banned": False},
        )

        self.editor = User.objects.create_user(
            username="sec_editor",
            email="editor@example.com",
            password="StrongPassword123!",
            is_staff=True,
        )
        UserProfile.objects.update_or_create(
            user=self.editor,
            defaults={"role": "editor", "is_banned": False},
        )

        self.member = User.objects.create_user(
            username="sec_member",
            email="member@example.com",
            password="StrongPassword123!",
        )
        self.member_profile, _ = UserProfile.objects.update_or_create(
            user=self.member,
            defaults={"role": "member", "is_banned": False, "tokens": 50},
        )

    def _bearer(self, user):
        token = AccessToken.for_user(user)
        return f"Bearer {str(token)}"

    # ------------------------------------------------------------------
    # CRIT-01: CookieJWTAuthentication fail-closed + no JWTAuthentication fallback
    # ------------------------------------------------------------------
    def test_crit01_default_auth_excludes_simplejwt_and_banned_user_raises(self):
        auth_classes = settings.REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"]
        self.assertNotIn(
            "rest_framework_simplejwt.authentication.JWTAuthentication",
            auth_classes,
        )
        self.assertIn("core.authentication.CookieJWTAuthentication", auth_classes)

        token = AccessToken.for_user(self.member)
        self.member_profile.is_banned = True
        self.member_profile.save(update_fields=["is_banned"])

        req = self.rf.get("/api/users/profile/", HTTP_AUTHORIZATION=f"Bearer {token}")
        auth = CookieJWTAuthentication()
        with self.assertRaises(AuthenticationFailed):
            auth.authenticate(req)

    def test_crit01_revoked_jti_and_same_second_session_revoked_rejected(self):
        token = AccessToken.for_user(self.member)
        jti = token.get("jti")
        cache.set(f"revoked_jti:{jti}", True, timeout=300)

        req = self.rf.get("/api/users/profile/", HTTP_AUTHORIZATION=f"Bearer {token}")
        with self.assertRaises(AuthenticationFailed):
            CookieJWTAuthentication().authenticate(req)

        cache.delete(f"revoked_jti:{jti}")
        # Same-second revocation (iat <= session_revoked_at) must reject
        iat_dt = timezone.datetime.fromtimestamp(
            int(token["iat"]), tz=timezone.get_current_timezone()
        )
        self.member_profile.session_revoked_at = iat_dt
        self.member_profile.save(update_fields=["session_revoked_at"])

        req2 = self.rf.get("/api/users/profile/", HTTP_AUTHORIZATION=f"Bearer {token}")
        with self.assertRaises(AuthenticationFailed):
            CookieJWTAuthentication().authenticate(req2)

    # ------------------------------------------------------------------
    # CRIT-05: stream_cors_proxy XSS/content-type allowlist & AES key signed token default
    # ------------------------------------------------------------------
    @override_settings(ENABLE_BACKEND_STREAM_PROXY=True)
    @patch("core.views.stream_views.is_safe_public_url", return_value=True)
    @patch("core.views.stream_views._STREAM_SESSION.get")
    def test_crit05_stream_cors_proxy_blocks_html_and_svg_and_sets_nosniff(
        self, mock_get, _mock_safe
    ):
        for bad_ct in ("text/html; charset=utf-8", "image/svg+xml"):
            resp_mock = MagicMock()
            resp_mock.status_code = 200
            resp_mock.headers = {"Content-Type": bad_ct}
            resp_mock.iter_content.return_value = [b"<script>alert(1)</script>"]
            mock_get.return_value = resp_mock

            res = self.client.get(
                "/api/stream/proxy/?url=https://cdn.example.com/evil.m3u8"
            )
            self.assertEqual(res.status_code, 415)

        good_mock = MagicMock()
        good_mock.status_code = 200
        good_mock.headers = {"Content-Type": "application/vnd.apple.mpegurl"}
        good_mock.iter_content.return_value = [b"#EXTM3U\n#EXT-X-ENDLIST\n"]
        mock_get.return_value = good_mock

        ok_res = self.client.get(
            "/api/stream/proxy/?url=https://cdn.example.com/master.m3u8"
        )
        self.assertEqual(ok_res.status_code, 200)
        self.assertEqual(ok_res["X-Content-Type-Options"], "nosniff")

    def test_crit05_aes_key_requires_signed_token_by_default(self):
        movie = Movie.objects.create(name="Encrypted Movie", slug="enc-movie-test")
        res = self.client.get(f"/api/streams/key/{movie._id}/")
        self.assertEqual(res.status_code, 403)

    # ------------------------------------------------------------------
    # CRIT-06 / CRIT-07: Transcode path traversal & argument injection blocked
    # ------------------------------------------------------------------
    def test_crit06_trigger_transcode_and_transcoder_block_traversal(self):
        movie = Movie.objects.create(name="Transcode Test", slug="transcode-test-sec")
        self.client.credentials(HTTP_AUTHORIZATION=self._bearer(self.superadmin))

        for bad_name in ("../../etc/passwd", "-f.mp4", "subdir/video.mp4"):
            res = self.client.post(
                f"/api/streams/transcode/{movie._id}/",
                {"filename": bad_name},
                format="json",
            )
            self.assertEqual(res.status_code, 400)

        with self.assertRaises(ValueError):
            FFmpegHLSTranscoder(
                movie_id=str(movie._id), episode_number=1
            )._validate_input_video_path("/etc/passwd")

    # ------------------------------------------------------------------
    # CRIT-08: _is_admin_request never trusts path alone
    # ------------------------------------------------------------------
    def test_crit08_is_admin_request_requires_authenticated_staff(self):
        anon_req = self.rf.get("/api/admin-suite/movies/")
        self.assertFalse(_is_admin_request({"request": anon_req}))

        member_req = self.rf.get("/api/admin-suite/movies/")
        member_req.user = self.member
        self.assertFalse(_is_admin_request({"request": member_req}))

        admin_req = self.rf.get("/api/admin-suite/movies/")
        admin_req.user = self.superadmin
        self.assertTrue(_is_admin_request({"request": admin_req}))

    # ------------------------------------------------------------------
    # CRIT-09 & CRIT-10: RBAC privilege escalation & atomic wallet/order guards
    # ------------------------------------------------------------------
    def test_crit09_moderator_cannot_edit_staff_or_change_email(self):
        self.client.credentials(HTTP_AUTHORIZATION=self._bearer(self.moderator))

        # Moderator cannot modify an editor/admin account
        res_staff = self.client.put(
            f"/api/admin-suite/users/{self.editor.id}/update/",
            {"is_banned": True},
            format="json",
        )
        self.assertEqual(res_staff.status_code, 403)

        # Moderator cannot change a member's email
        res_email = self.client.put(
            f"/api/admin-suite/users/{self.member.id}/update/",
            {"email": "hijack@example.com"},
            format="json",
        )
        self.assertEqual(res_email.status_code, 403)
        self.member.refresh_from_db()
        self.assertEqual(self.member.email, "member@example.com")

    def test_crit10_approve_token_order_requires_pending_and_atomic_vip_purchase(self):
        rejected_order = TokenDepositOrder.objects.create(
            user=self.member,
            code="DEP-REJ-001",
            amount_crypto=10,
            tokens=100,
            txid="0xrejectedtx123",
            status="rejected",
        )
        self.client.credentials(HTTP_AUTHORIZATION=self._bearer(self.superadmin))
        res_approve = self.client.post(
            f"/api/admin-suite/tokens/orders/{rejected_order._id}/approve/"
        )
        self.assertEqual(res_approve.status_code, 400)
        self.member_profile.refresh_from_db()
        self.assertEqual(self.member_profile.tokens, 50)

        # VIP purchase rejects insufficient balance and atomically deducts valid balance
        self.client.credentials(HTTP_AUTHORIZATION=self._bearer(self.member))
        res_fail = self.client.post(
            "/api/users/wallet/buy-vip/", {"package_id": "vip_1y"}, format="json"
        )
        self.assertEqual(res_fail.status_code, 400)

        self.member_profile.tokens = 120
        self.member_profile.save(update_fields=["tokens"])
        res_ok = self.client.post(
            "/api/users/wallet/buy-vip/", {"package_id": "vip_1m"}, format="json"
        )
        self.assertEqual(res_ok.status_code, 200)
        self.member_profile.refresh_from_db()
        self.assertEqual(self.member_profile.tokens, 70)
        self.assertTrue(self.member_profile.is_vip)

    # ------------------------------------------------------------------
    # CRIT-11: Trusted-proxy IP extraction & no ALLOWED_HOSTS mutation
    # ------------------------------------------------------------------
    def test_crit11_get_client_ip_ignores_untrusted_headers_and_no_host_mutation(self):
        spoofed_req = self.rf.get(
            "/api/healthz/",
            REMOTE_ADDR="198.51.100.77",
            HTTP_CF_CONNECTING_IP="1.2.3.4",
            HTTP_X_FORWARDED_FOR="5.6.7.8",
        )
        self.assertEqual(get_client_ip(spoofed_req), "198.51.100.77")

        proxied_req = self.rf.get(
            "/api/healthz/",
            REMOTE_ADDR="127.0.0.1",
            HTTP_CF_CONNECTING_IP="203.0.113.9",
        )
        self.assertEqual(get_client_ip(proxied_req), "203.0.113.9")

        before_hosts = list(settings.ALLOWED_HOSTS)
        mw = DynamicIPHostMiddleware(lambda r: HttpResponse("ok"))
        evil_req = self.rf.get(
            "/api/healthz/",
            REMOTE_ADDR="198.51.100.77",
            HTTP_HOST="evil-attacker.example.com",
        )
        mw(evil_req)
        self.assertEqual(list(settings.ALLOWED_HOSTS), before_hosts)
        self.assertNotIn("evil-attacker.example.com", settings.ALLOWED_HOSTS)

    # ------------------------------------------------------------------
    # CRIT-18 / MED: Heartbeat validation, VIP expiry, audit log protection, secret key fail-closed
    # ------------------------------------------------------------------
    def test_crit18_heartbeat_validates_uuid_and_seconds(self):
        res_bad_uuid = self.client.post(
            "/api/telemetry/heartbeat/",
            {"movie_id": "not-a-uuid", "playback_seconds": 30},
            format="json",
        )
        self.assertEqual(res_bad_uuid.status_code, 400)

        movie = Movie.objects.create(name="HB Movie", slug="hb-movie-sec")
        res_short = self.client.post(
            "/api/telemetry/heartbeat/",
            {"movie_id": str(movie._id), "playback_seconds": 0},
            format="json",
        )
        self.assertEqual(res_short.status_code, 200)
        self.assertFalse(res_short.json().get("counted"))

    def test_vip_expiry_and_audit_log_protection_and_secret_fail_closed(self):
        # Expired VIP returns False
        self.member_profile.tier = "vip"
        self.member_profile.vip_expires_at = timezone.now() - timedelta(minutes=5)
        self.member_profile.save(update_fields=["tier", "vip_expires_at"])
        self.assertFalse(self.member_profile.is_vip)

        # User burning support thread must NOT delete AdminAuditLog
        ChatMessage.objects.create(
            channel="support",
            sender=self.member,
            thread_user=self.member,
            content="Help me",
        )
        AdminAuditLog.objects.create(
            user=self.superadmin,
            username=self.superadmin.username,
            action="TEST_KEEP",
            target_model="SupportThread",
            target_id=str(self.member.id),
            details="kept",
        )
        self.client.credentials(HTTP_AUTHORIZATION=self._bearer(self.member))
        res_burn = self.client.post("/api/chat/support/burn/")
        self.assertEqual(res_burn.status_code, 200)
        self.assertTrue(AdminAuditLog.objects.filter(action="TEST_KEEP").exists())

        # Secret key fails closed in production when DJANGO_SECRET_KEY missing/placeholder
        with patch.dict("os.environ", {"DJANGO_SECRET_KEY": "REPLACE_WITH_SECRET"}, clear=False):
            with patch.object(base_settings, "DEBUG", False), patch.object(
                base_settings, "IS_TESTING", False
            ), patch.object(base_settings, "IS_RUNSERVER", False), patch.object(
                base_settings.sys, "argv", ["gunicorn", "server.wsgi"]
            ):
                with self.assertRaises(RuntimeError):
                    base_settings._get_or_create_secret_key()
