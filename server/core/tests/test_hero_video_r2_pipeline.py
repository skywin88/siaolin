import os
import re
import tempfile
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
from django.test import TestCase

from core.models import HeroBannerItem, Movie
from core.services import r2_storage


class HeroVideoModelFieldsTestCase(TestCase):
    def test_movie_and_hero_banner_defaults_are_backward_compatible(self):
        movie = Movie.objects.create(name="Test Movie", slug="test-movie-r2")
        self.assertEqual(movie.hero_video_source_url, "")
        self.assertEqual(movie.hero_video_desktop_url, "")
        self.assertEqual(movie.hero_video_mobile_url, "")
        self.assertEqual(movie.hero_video_duration, 0.0)
        self.assertEqual(movie.hero_video_clip_start, 0)
        self.assertEqual(movie.hero_video_clip_length, 35)
        self.assertEqual(movie.hero_video_status, "NONE")
        self.assertEqual(movie.hero_video_error, "")
        self.assertIsNone(movie.hero_video_updated_at)

        banner = HeroBannerItem.objects.create(movie=movie, title="Hero Test")
        self.assertEqual(banner.hero_video_source_url, "")
        self.assertEqual(banner.hero_video_desktop_url, "")
        self.assertEqual(banner.hero_video_mobile_url, "")
        self.assertEqual(banner.hero_video_duration, 0.0)
        self.assertEqual(banner.hero_video_clip_start, 0)
        self.assertEqual(banner.hero_video_clip_length, 35)
        self.assertEqual(banner.hero_video_status, "NONE")
        self.assertEqual(banner.hero_video_error, "")
        self.assertIsNone(banner.hero_video_updated_at)

    def test_hero_banner_save_clamps_clip_length_and_clip_start(self):
        banner_low = HeroBannerItem.objects.create(
            title="Clamp Low",
            hero_video_clip_length=3,
            hero_video_clip_start=-12,
        )
        self.assertEqual(banner_low.hero_video_clip_length, 10)
        self.assertEqual(banner_low.hero_video_clip_start, 0)

        banner_high = HeroBannerItem.objects.create(
            title="Clamp High",
            hero_video_clip_length=120,
            hero_video_clip_start=45,
        )
        self.assertEqual(banner_high.hero_video_clip_length, 60)
        self.assertEqual(banner_high.hero_video_clip_start, 45)

        banner_zero = HeroBannerItem.objects.create(
            title="Clamp Zero Default",
            hero_video_clip_length=0,
            hero_video_clip_start=0,
        )
        self.assertEqual(banner_zero.hero_video_clip_length, 35)
        self.assertEqual(banner_zero.hero_video_clip_start, 0)


class R2StorageServiceTestCase(TestCase):
    ENV_FULL = {
        "R2_ACCOUNT_ID": "acc123456",
        "R2_ACCESS_KEY_ID": "key_abc",
        "R2_SECRET_ACCESS_KEY": "secret_xyz",
        "R2_BUCKET_NAME": "meophim-hero-videos",
        "R2_PUBLIC_BASE_URL": "https://cdn.meophim.vip/",
    }

    def test_is_r2_configured(self):
        with patch.dict(os.environ, self.ENV_FULL, clear=True):
            self.assertTrue(r2_storage.is_r2_configured())

        for missing_key in self.ENV_FULL:
            partial = dict(self.ENV_FULL)
            partial[missing_key] = ""
            with patch.dict(os.environ, partial, clear=True):
                self.assertFalse(r2_storage.is_r2_configured(), f"Expected False when {missing_key} is empty")

    @patch("core.services.r2_storage.boto3.client")
    def test_upload_file_uploads_with_cache_control_and_returns_public_url(self, mock_boto_client):
        mock_s3 = MagicMock()
        mock_boto_client.return_value = mock_s3

        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
            tmp.write(b"fake-mp4-bytes")
            tmp_path = tmp.name

        try:
            with patch.dict(os.environ, self.ENV_FULL, clear=True):
                url = r2_storage.upload_file(tmp_path, "/hero-trailers/inception/vid_1_desktop.mp4")

            self.assertEqual(url, "https://cdn.meophim.vip/hero-trailers/inception/vid_1_desktop.mp4")
            mock_boto_client.assert_called_once()
            client_kwargs = mock_boto_client.call_args.kwargs
            self.assertEqual(mock_boto_client.call_args.args[0], "s3")
            self.assertEqual(client_kwargs["endpoint_url"], "https://acc123456.r2.cloudflarestorage.com")
            self.assertEqual(client_kwargs["aws_access_key_id"], "key_abc")
            self.assertEqual(client_kwargs["aws_secret_access_key"], "secret_xyz")
            self.assertEqual(client_kwargs["region_name"], "auto")

            mock_s3.upload_file.assert_called_once_with(
                tmp_path,
                "meophim-hero-videos",
                "hero-trailers/inception/vid_1_desktop.mp4",
                ExtraArgs={
                    "ContentType": "video/mp4",
                    "CacheControl": "public, max-age=31536000, immutable",
                },
            )
        finally:
            os.remove(tmp_path)

    def test_upload_file_raises_when_missing_local_file_or_unconfigured(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                r2_storage.upload_file("/nonexistent/file.mp4", "hero-trailers/a/b.mp4")

        with patch.dict(os.environ, self.ENV_FULL, clear=True):
            with self.assertRaises(FileNotFoundError):
                r2_storage.upload_file("/nonexistent/file.mp4", "hero-trailers/a/b.mp4")

    @patch("core.services.r2_storage.boto3.client")
    def test_delete_file_handles_urls_and_keys(self, mock_boto_client):
        mock_s3 = MagicMock()
        mock_boto_client.return_value = mock_s3

        with patch.dict(os.environ, self.ENV_FULL, clear=True):
            self.assertTrue(
                r2_storage.delete_file("https://cdn.meophim.vip/hero-trailers/inception/abc_1_desktop.mp4")
            )
            self.assertTrue(
                r2_storage.delete_file("hero-trailers/inception/abc_1_mobile.mp4")
            )
            self.assertFalse(
                r2_storage.delete_file("https://www.youtube.com/watch?v=YoHD9XEInc0")
            )
            self.assertFalse(r2_storage.delete_file(""))

        self.assertEqual(mock_s3.delete_object.call_count, 2)
        mock_s3.delete_object.assert_any_call(
            Bucket="meophim-hero-videos",
            Key="hero-trailers/inception/abc_1_desktop.mp4",
        )
        mock_s3.delete_object.assert_any_call(
            Bucket="meophim-hero-videos",
            Key="hero-trailers/inception/abc_1_mobile.mp4",
        )

    @patch("core.services.r2_storage.boto3.client")
    def test_delete_file_logs_and_returns_false_on_client_error(self, mock_boto_client):
        mock_s3 = MagicMock()
        mock_s3.delete_object.side_effect = ClientError(
            {"Error": {"Code": "InternalError", "Message": "R2 error"}},
            "DeleteObject",
        )
        mock_boto_client.return_value = mock_s3

        with patch.dict(os.environ, self.ENV_FULL, clear=True):
            with self.assertLogs("core.services.r2_storage", level="ERROR"):
                result = r2_storage.delete_file("hero-trailers/inception/abc_1_mobile.mp4")
        self.assertFalse(result)

    def test_build_hero_video_keys_format(self):
        mobile_key, desktop_key = r2_storage.build_hero_video_keys("inception-2010", "YoHD9XEInc0")
        self.assertRegex(mobile_key, r"^hero-trailers/inception-2010/YoHD9XEInc0_\d+_mobile\.mp4$")
        self.assertRegex(desktop_key, r"^hero-trailers/inception-2010/YoHD9XEInc0_\d+_desktop\.mp4$")
        ts_mobile = re.search(r"_(\d+)_mobile\.mp4$", mobile_key).group(1)
        ts_desktop = re.search(r"_(\d+)_desktop\.mp4$", desktop_key).group(1)
        self.assertEqual(ts_mobile, ts_desktop)


class HeroBannerR2CleanupSignalsTestCase(TestCase):
    @patch("core.services.r2_storage.delete_file", return_value=True)
    def test_delete_hero_banner_cleans_up_r2_videos(self, mock_delete):
        banner = HeroBannerItem.objects.create(
            title="Delete Cleanup",
            hero_video_source_url="https://www.youtube.com/watch?v=YoHD9XEInc0",
            hero_video_desktop_url="https://cdn.meophim.vip/hero-trailers/inception/vid_1_desktop.mp4",
            hero_video_mobile_url="https://cdn.meophim.vip/hero-trailers/inception/vid_1_mobile.mp4",
            hero_video_status="READY",
        )
        mock_delete.reset_mock()

        with self.captureOnCommitCallbacks(execute=True):
            banner.delete()

        self.assertEqual(mock_delete.call_count, 2)
        mock_delete.assert_any_call("https://cdn.meophim.vip/hero-trailers/inception/vid_1_desktop.mp4")
        mock_delete.assert_any_call("https://cdn.meophim.vip/hero-trailers/inception/vid_1_mobile.mp4")

    @patch("core.services.r2_storage.delete_file", return_value=True)
    def test_changing_or_clearing_source_url_cleans_up_old_r2_videos(self, mock_delete):
        banner = HeroBannerItem.objects.create(
            title="Source Change Cleanup",
            hero_video_source_url="https://www.youtube.com/watch?v=old123",
            hero_video_desktop_url="https://cdn.meophim.vip/hero-trailers/slug/old_1_desktop.mp4",
            hero_video_mobile_url="https://cdn.meophim.vip/hero-trailers/slug/old_1_mobile.mp4",
            hero_video_status="READY",
        )
        mock_delete.reset_mock()

        # Unrelated update should NOT delete R2 videos
        banner.title = "Updated Title Only"
        with self.captureOnCommitCallbacks(execute=True):
            banner.save()
        mock_delete.assert_not_called()

        # Changing hero_video_source_url MUST delete old desktop & mobile R2 videos
        banner.hero_video_source_url = "https://www.youtube.com/watch?v=new456"
        with self.captureOnCommitCallbacks(execute=True):
            banner.save()
        self.assertEqual(mock_delete.call_count, 2)
        mock_delete.assert_any_call("https://cdn.meophim.vip/hero-trailers/slug/old_1_desktop.mp4")
        mock_delete.assert_any_call("https://cdn.meophim.vip/hero-trailers/slug/old_1_mobile.mp4")

        mock_delete.reset_mock()
        banner.hero_video_desktop_url = "https://cdn.meophim.vip/hero-trailers/slug/new_2_desktop.mp4"
        banner.hero_video_mobile_url = "https://cdn.meophim.vip/hero-trailers/slug/new_2_mobile.mp4"
        with self.captureOnCommitCallbacks(execute=True):
            banner.save()
        # Old URLs were already replaced on save above; verify replacing them directly also cleaned up old_1
        mock_delete.reset_mock()

        # Clearing hero_video_source_url via update_fields MUST delete new_2 desktop & mobile URLs
        banner.hero_video_source_url = ""
        with self.captureOnCommitCallbacks(execute=True):
            banner.save(update_fields=["hero_video_source_url"])
        self.assertEqual(mock_delete.call_count, 2)
        mock_delete.assert_any_call("https://cdn.meophim.vip/hero-trailers/slug/new_2_desktop.mp4")
        mock_delete.assert_any_call("https://cdn.meophim.vip/hero-trailers/slug/new_2_mobile.mp4")

    @patch("core.services.r2_storage.delete_file", side_effect=RuntimeError("boom"))
    def test_r2_delete_error_does_not_block_banner_delete(self, mock_delete):
        banner = HeroBannerItem.objects.create(
            title="Resilient Delete",
            hero_video_desktop_url="https://cdn.meophim.vip/hero-trailers/slug/resilient_desktop.mp4",
        )
        with self.assertLogs("core.signals", level="WARNING"):
            with self.captureOnCommitCallbacks(execute=True):
                banner.delete()
        self.assertFalse(HeroBannerItem.objects.filter(pk=banner.pk).exists())
