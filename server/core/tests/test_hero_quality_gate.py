import io
import os
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import HeroBannerItem, HeroBannerSettings, Movie
from core.services.hero_scanner import (
    file_scanner_lock,
    is_scanner_active,
    run_auto_scan_batch,
)
from core.services.image_quality import (
    analyze_image_quality,
    scan_single_movie_backdrop,
)
from core.services.security import validate_safe_stream_url


def _make_sharp_checkerboard_bytes(width: int = 1920, height: int = 1080, fmt: str = "PNG") -> bytes:
    """Create a synthetic high-contrast checkerboard image with strong Laplacian edges."""
    tile = 6
    row_a = ((b"\xff" * tile + b"\x00" * tile) * ((width // (tile * 2)) + 1))[:width]
    row_b = ((b"\x00" * tile + b"\xff" * tile) * ((width // (tile * 2)) + 1))[:width]
    block_a = row_a * tile
    block_b = row_b * tile
    pair = block_a + block_b
    raw = (pair * ((height // (tile * 2)) + 1))[: width * height]

    img = Image.frombytes("L", (width, height), raw).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _make_flat_image_bytes(
    width: int = 1920,
    height: int = 1080,
    color: tuple = (42, 48, 60),
    fmt: str = "PNG",
) -> bytes:
    """Create a uniform flat-color image with zero edge variance."""
    img = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _make_jpeg_with_exif_bytes(width: int = 2400, height: int = 1350) -> bytes:
    """Create a sharp JPEG image containing explicit EXIF metadata tags."""
    tile = 6
    row_a = ((b"\xff" * tile + b"\x00" * tile) * ((width // (tile * 2)) + 1))[:width]
    row_b = ((b"\x00" * tile + b"\xff" * tile) * ((width // (tile * 2)) + 1))[:width]
    pair = (row_a * tile) + (row_b * tile)
    raw = (pair * ((height // (tile * 2)) + 1))[: width * height]

    img = Image.frombytes("L", (width, height), raw).convert("RGB")
    exif = Image.Exif()
    exif[271] = "Canon"          # Make
    exif[272] = "EOS R5"         # Model
    exif[305] = "MeoPhim Test"   # Software

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95, exif=exif.tobytes())
    return buf.getvalue()


class ImageQualityGateTests(TestCase):
    """Unit tests for the 3-tier Image Quality Gate & Backdrop Scanner."""

    def test_valid_hd_sharp_image_passes_all_gates(self):
        raw_bytes = _make_sharp_checkerboard_bytes(1920, 1080)
        result = analyze_image_quality(raw_bytes)

        self.assertTrue(result["is_hero_eligible"])
        self.assertIsNone(result["gate_failed"])
        self.assertEqual(result["width"], 1920)
        self.assertEqual(result["height"], 1080)
        self.assertGreaterEqual(result["width"], 1280)
        self.assertGreaterEqual(result["height"], 720)
        self.assertGreaterEqual(result["aspect_ratio"], 1.55)
        self.assertLessEqual(result["aspect_ratio"], 2.40)
        self.assertGreaterEqual(result["sharpness"], 42.0)
        self.assertGreater(result["variance"], 0.0)
        self.assertEqual(result["format"], "PNG")

    def test_reject_low_resolution(self):
        raw_bytes = _make_sharp_checkerboard_bytes(800, 450)
        result = analyze_image_quality(raw_bytes)

        self.assertFalse(result["is_hero_eligible"])
        self.assertEqual(result["gate_failed"], "resolution")
        self.assertEqual(result["width"], 800)
        self.assertEqual(result["height"], 450)
        self.assertEqual(result["sharpness"], 0.0)

    def test_reject_wrong_aspect_ratio_portrait_and_ultrawide(self):
        # Portrait >= 1280x720 threshold (1280x1920 -> ratio 0.6667 < 1.55) reaches Gate 2
        portrait_hd = _make_sharp_checkerboard_bytes(1280, 1920)
        res_portrait = analyze_image_quality(portrait_hd)
        self.assertFalse(res_portrait["is_hero_eligible"])
        self.assertEqual(res_portrait["gate_failed"], "aspect_ratio")
        self.assertAlmostEqual(res_portrait["aspect_ratio"], 0.6667, places=3)
        self.assertLess(res_portrait["aspect_ratio"], 1.55)

        # Small portrait 600x900 (ratio ~0.67) is also rejected
        small_portrait = _make_sharp_checkerboard_bytes(600, 900)
        res_small = analyze_image_quality(small_portrait)
        self.assertFalse(res_small["is_hero_eligible"])
        self.assertAlmostEqual(res_small["aspect_ratio"], 0.6667, places=3)

        # Ultrawide > 2.40 (2560x800 -> ratio 3.20) rejected at Gate 2
        ultrawide = _make_sharp_checkerboard_bytes(2560, 800)
        res_ultra = analyze_image_quality(ultrawide)
        self.assertFalse(res_ultra["is_hero_eligible"])
        self.assertEqual(res_ultra["gate_failed"], "aspect_ratio")
        self.assertGreater(res_ultra["aspect_ratio"], 2.40)

    def test_reject_blurry_flat_image(self):
        flat_bytes = _make_flat_image_bytes(1920, 1080)
        result = analyze_image_quality(flat_bytes)

        self.assertFalse(result["is_hero_eligible"])
        self.assertEqual(result["gate_failed"], "sharpness")
        self.assertEqual(result["width"], 1920)
        self.assertEqual(result["height"], 1080)
        self.assertEqual(result["variance"], 0.0)
        self.assertEqual(result["sharpness"], 0.0)

    def test_scan_single_movie_backdrop_updates_database(self):
        movie = Movie.objects.create(
            name="HD Eligible Movie",
            slug="hd-eligible-movie",
            backdrop_url="https://cdn.example.com/backdrop-hd.png",
        )
        hd_bytes = _make_sharp_checkerboard_bytes(1920, 1080)

        with patch("core.services.image_quality._load_image_bytes", return_value=hd_bytes):
            res = scan_single_movie_backdrop(str(movie._id))

        self.assertTrue(res["is_hero_eligible"])
        movie.refresh_from_db()
        self.assertTrue(movie.is_hero_eligible)
        self.assertEqual(movie.backdrop_width, 1920)
        self.assertEqual(movie.backdrop_height, 1080)
        self.assertGreaterEqual(movie.backdrop_sharpness, 42.0)
        self.assertIsNotNone(movie.backdrop_checked_at)
        self.assertEqual(movie.backdrop_checked_url, movie.backdrop_url)


class ZeroTrustSSRFTests(TestCase):
    """Zero-Trust SSRF protection tests for image quality & stream URL validator."""

    @patch("core.services.image_quality.requests.get")
    def test_ssrf_blocks_metadata_loopback_and_private_ips(self, mock_requests_get):
        blocked_urls = [
            "http://169.254.169.254/latest/meta-data/",
            "http://127.0.0.1:8000/admin/",
            "http://10.0.0.1/",
            "http://192.168.1.1/",
        ]

        for url in blocked_urls:
            with self.assertRaises(ValidationError, msg=f"validate_safe_stream_url must reject {url}"):
                validate_safe_stream_url(url)

            with self.assertRaises(ValidationError, msg=f"analyze_image_quality must reject {url}"):
                analyze_image_quality(url)

        mock_requests_get.assert_not_called()

    @patch("core.services.security.socket.getaddrinfo")
    @patch("core.services.image_quality.requests.get")
    def test_ssrf_blocks_dns_rebinding_to_private_or_metadata_ip(self, mock_requests_get, mock_getaddrinfo):
        for resolved_ip in ("169.254.169.254", "127.0.0.1", "10.0.0.5", "192.168.1.50"):
            mock_getaddrinfo.return_value = [(2, 1, 6, "", (resolved_ip, 80))]
            with self.assertRaises(ValidationError, msg=f"DNS resolution to {resolved_ip} must be blocked"):
                analyze_image_quality("https://public-looking-domain.example.com/poster.jpg")

        mock_requests_get.assert_not_called()


class CrossPlatformFileLockTests(TestCase):
    """Cross-platform non-blocking file lock concurrency tests."""

    def setUp(self):
        self.temp_media = tempfile.mkdtemp(prefix="hero_lock_test_")

    def tearDown(self):
        shutil.rmtree(self.temp_media, ignore_errors=True)

    def test_file_scanner_lock_prevents_overlapping_runs(self):
        with override_settings(MEDIA_ROOT=self.temp_media):
            self.assertFalse(is_scanner_active())

            with file_scanner_lock() as acquired_first:
                self.assertTrue(acquired_first)
                self.assertTrue(is_scanner_active())

                # Overlapping lock acquisition must fail immediately (non-blocking)
                with file_scanner_lock() as acquired_second:
                    self.assertFalse(acquired_second)

                # Batch scanner must exit early without scanning when lock is held
                HeroBannerSettings.get_settings()
                batch_result = run_auto_scan_batch(batch_size=10)
                self.assertTrue(batch_result["is_running"])
                self.assertEqual(batch_result["scanned"], 0)

            # Once released, lock can be acquired again
            self.assertFalse(is_scanner_active())
            with file_scanner_lock() as acquired_after:
                self.assertTrue(acquired_after)


class HeroBannerAPITests(TestCase):
    """Integration tests for Public Auto-Fill vs Manual Lock, RBAC, and WebP Upload."""

    def setUp(self):
        cache.clear()
        self.temp_media = tempfile.mkdtemp(prefix="hero_api_test_")
        self.media_override = override_settings(MEDIA_ROOT=self.temp_media)
        self.media_override.enable()

        self.client = APIClient()

        self.normal_user = User.objects.create_user(
            username="normal_viewer",
            email="viewer@meophim.test",
            password="UserPass123!",
        )
        self.admin_user = User.objects.create_superuser(
            username="hero_admin",
            email="admin@meophim.test",
            password="AdminPass123!",
        )

        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.admin_headers = {"HTTP_AUTHORIZATION": f"Bearer {admin_token}"}

        user_token = str(RefreshToken.for_user(self.normal_user).access_token)
        self.user_headers = {"HTTP_AUTHORIZATION": f"Bearer {user_token}"}

        self.pinned_movie = Movie.objects.create(
            name="Pinned Movie",
            slug="pinned-movie",
            backdrop_url="https://cdn.example.com/pinned.jpg",
            backdrop_width=1920,
            backdrop_height=1080,
            backdrop_sharpness=88.0,
            is_hero_eligible=True,
            is_published=True,
        )
        self.eligible_movie_1 = Movie.objects.create(
            name="Auto Sharpest Movie",
            slug="auto-sharpest-movie",
            backdrop_url="https://cdn.example.com/sharp1.jpg",
            backdrop_width=1920,
            backdrop_height=1080,
            backdrop_sharpness=95.0,
            is_hero_eligible=True,
            hero_excluded=False,
            is_published=True,
        )
        self.eligible_movie_2 = Movie.objects.create(
            name="Auto Second Movie",
            slug="auto-second-movie",
            backdrop_url="https://cdn.example.com/sharp2.jpg",
            backdrop_width=1920,
            backdrop_height=1080,
            backdrop_sharpness=75.0,
            is_hero_eligible=True,
            hero_excluded=False,
            is_published=True,
        )
        self.excluded_movie = Movie.objects.create(
            name="Excluded Sharp Movie",
            slug="excluded-sharp-movie",
            backdrop_url="https://cdn.example.com/excluded.jpg",
            backdrop_width=1920,
            backdrop_height=1080,
            backdrop_sharpness=99.0,
            is_hero_eligible=True,
            hero_excluded=True,
            is_published=True,
        )
        self.ineligible_movie = Movie.objects.create(
            name="Blurry Movie",
            slug="blurry-movie",
            backdrop_url="https://cdn.example.com/blurry.jpg",
            backdrop_width=800,
            backdrop_height=450,
            backdrop_sharpness=12.0,
            is_hero_eligible=False,
            hero_excluded=False,
            is_published=True,
        )

        self.banner_item = HeroBannerItem.objects.create(
            movie=self.pinned_movie,
            title="Pinned Movie Hero",
            custom_backdrop=self.pinned_movie.backdrop_url,
            order=1,
            is_active=True,
            is_pinned=True,
        )

    def tearDown(self):
        cache.clear()
        self.media_override.disable()
        shutil.rmtree(self.temp_media, ignore_errors=True)

    def test_public_api_auto_fill_enabled(self):
        settings_obj = HeroBannerSettings.get_settings()
        settings_obj.auto_fill_enabled = True
        settings_obj.max_hero_slides = 5
        settings_obj.save()

        resp = self.client.get("/api/hero-banners/")
        self.assertEqual(resp.status_code, 200)

        payload = resp.json()
        items = payload["items"]

        # 1 pinned + 2 eligible non-excluded movies = 3 slides
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["id"], str(self.banner_item._id))
        self.assertTrue(items[0]["is_pinned"])

        auto_movie_ids = [item["movie_id"] for item in items[1:]]
        self.assertEqual(
            auto_movie_ids,
            [str(self.eligible_movie_1._id), str(self.eligible_movie_2._id)],
        )
        self.assertTrue(all(item["is_auto_filled"] for item in items[1:]))
        self.assertNotIn(str(self.excluded_movie._id), auto_movie_ids)
        self.assertNotIn(str(self.ineligible_movie._id), auto_movie_ids)

    def test_public_api_auto_fill_respects_max_hero_slides(self):
        settings_obj = HeroBannerSettings.get_settings()
        settings_obj.auto_fill_enabled = True
        settings_obj.max_hero_slides = 2
        settings_obj.save()

        resp = self.client.get("/api/hero-banners/")
        self.assertEqual(resp.status_code, 200)

        items = resp.json()["items"]
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["id"], str(self.banner_item._id))
        self.assertEqual(items[1]["movie_id"], str(self.eligible_movie_1._id))

    def test_public_api_manual_lock_never_auto_fills(self):
        settings_obj = HeroBannerSettings.get_settings()
        settings_obj.auto_fill_enabled = False
        settings_obj.max_hero_slides = 5
        settings_obj.save()

        resp = self.client.get("/api/hero-banners/")
        self.assertEqual(resp.status_code, 200)

        payload = resp.json()
        self.assertFalse(payload["settings"]["auto_fill_enabled"])
        items = payload["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], str(self.banner_item._id))

    def test_rbac_security_blocks_unauthenticated_and_non_admin_allows_admin(self):
        protected_endpoints = [
            ("get", "/api/admin-suite/hero-banners/settings/", None),
            ("patch", "/api/admin-suite/hero-banners/settings/", {"auto_fill_enabled": False}),
            ("post", "/api/admin-suite/hero-banners/scan-batch/", {"batch_size": 5}),
            ("get", "/api/admin-suite/hero-banners/eligible-movies/", None),
            ("post", "/api/admin-suite/hero-banners/pin-or-replace/", {"slot_id": str(self.banner_item._id)}),
            ("post", "/api/admin-suite/hero-banners/reorder/", {"order_ids": [str(self.banner_item._id)]}),
            ("get", "/api/admin-suite/hero-banners/", None),
            ("post", "/api/admin-suite/hero-banners/", {"title": "Unauthorized Banner"}),
            ("get", f"/api/admin-suite/hero-banners/{self.banner_item._id}/", None),
            ("post", f"/api/admin-suite/hero-banners/{self.banner_item._id}/upload-image/", {}),
            ("delete", f"/api/admin-suite/hero-banners/{self.banner_item._id}/custom-image/", None),
        ]

        for method, url, data in protected_endpoints:
            unauth_resp = getattr(self.client, method)(url, data=data, format="json")
            self.assertIn(
                unauth_resp.status_code,
                (401, 403),
                f"Unauthenticated {method.upper()} {url} must return 401 or 403, got {unauth_resp.status_code}",
            )

            user_resp = getattr(self.client, method)(url, data=data, format="json", **self.user_headers)
            self.assertIn(
                user_resp.status_code,
                (401, 403),
                f"Non-admin {method.upper()} {url} must return 401 or 403, got {user_resp.status_code}",
            )

        # Admin access succeeds with 200/201
        get_settings_resp = self.client.get("/api/admin-suite/hero-banners/settings/", **self.admin_headers)
        self.assertEqual(get_settings_resp.status_code, 200)

        get_list_resp = self.client.get("/api/admin-suite/hero-banners/", **self.admin_headers)
        self.assertEqual(get_list_resp.status_code, 200)

        create_resp = self.client.post(
            "/api/admin-suite/hero-banners/",
            {
                "movie_id": str(self.eligible_movie_1._id),
                "title": "Admin Created Slide",
                "order": 2,
                "is_active": True,
                "is_pinned": True,
            },
            format="json",
            **self.admin_headers,
        )
        self.assertEqual(create_resp.status_code, 201)
        self.assertEqual(create_resp.json()["title"], "Admin Created Slide")

    def test_custom_webp_image_upload_quality_90_and_exif_stripped(self):
        jpeg_with_exif = _make_jpeg_with_exif_bytes(2400, 1350)

        # Verify source JPEG genuinely contains EXIF before upload
        with Image.open(io.BytesIO(jpeg_with_exif)) as src_img:
            self.assertGreater(len(src_img.getexif()), 0)

        upload_file = SimpleUploadedFile(
            "banner_with_exif.jpg",
            jpeg_with_exif,
            content_type="image/jpeg",
        )

        save_calls = []
        original_save = Image.Image.save

        def spy_save(img_self, fp, format=None, **params):
            save_calls.append({"fp": fp, "format": format, "params": dict(params)})
            return original_save(img_self, fp, format=format, **params)

        url = f"/api/admin-suite/hero-banners/{self.banner_item._id}/upload-image/"
        with patch.object(Image.Image, "save", new=spy_save):
            resp = self.client.post(
                url,
                {"image": upload_file},
                format="multipart",
                **self.admin_headers,
            )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        rel_url = data["custom_image_url"]
        self.assertTrue(rel_url.startswith("/media/hero_banners/"))
        self.assertTrue(rel_url.endswith(".webp"))

        # Verify WebP quality=90 save parameters
        self.assertEqual(len(save_calls), 1)
        self.assertEqual(save_calls[0]["format"], "WEBP")
        self.assertEqual(save_calls[0]["params"].get("quality"), 90)
        self.assertNotIn("exif", save_calls[0]["params"])

        # Verify saved file on disk is valid WebP, kept at native resolution (cap is now 3840px for 4K/TV), and EXIF stripped
        self.banner_item.refresh_from_db()
        self.assertEqual(self.banner_item.custom_image_url, rel_url)
        self.assertEqual(self.banner_item.custom_backdrop, rel_url)
        self.assertTrue(self.banner_item.custom_image_file.endswith(".webp"))

        saved_path = Path(self.temp_media) / "hero_banners" / self.banner_item.custom_image_file
        self.assertTrue(saved_path.is_file())

        with Image.open(saved_path) as saved_img:
            self.assertEqual(saved_img.format, "WEBP")
            self.assertEqual(saved_img.size, (2400, 1350))
            self.assertFalse(saved_img.info.get("exif"))
            self.assertEqual(len(saved_img.getexif()), 0)
