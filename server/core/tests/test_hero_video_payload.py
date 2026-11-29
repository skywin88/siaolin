from django.test import TestCase
from django.core.cache import cache
from rest_framework.test import APIClient

from core.models import Movie, HeroBannerItem, HeroBannerSettings
from core.views.hero_banner_views import _build_public_hero_payload


class HeroVideoPayloadTestCase(TestCase):
    """
    Test suite kiểm tra tính toàn vẹn của payload Hero Banner:
    - Hàm _build_public_hero_payload() phải luôn trả về đủ 3 trường:
      'video_url', 'preview_video_url', 'resolved_video_url'.
    - Kiểm tra cả banner tạo thủ công (HeroBannerItem) và banner auto-filled từ Movie.
    - Kiểm tra fallback video từ Movie khi banner không cấu hình video riêng.
    - Kiểm tra API public GET /api/hero-banners/ và GET /api/movies/dashboard-curated/.
    """

    def setUp(self):
        cache.clear()
        self.client = APIClient()

        # Cấu hình Hero Settings
        self.settings = HeroBannerSettings.get_settings()
        self.settings.auto_fill_enabled = True
        self.settings.max_hero_slides = 5
        self.settings.save()

        # Tạo phim mẫu 1 (cho banner thủ công)
        self.movie_manual = Movie.objects.create(
            name="Inception 2010",
            slug="inception-2010",
            origin_name="Kẻ Đánh Cắp Giấc Mơ",
            year=2010,
            is_published=True,
            is_hero_eligible=True,
            hero_excluded=False,
            backdrop_url="https://example.com/inception_backdrop.jpg",
            trailer_url="https://www.youtube.com/watch?v=YoHD9XEInc0",
        )

        # Tạo phim mẫu 2 (cho auto-fill)
        self.movie_auto = Movie.objects.create(
            name="Oppenheimer 2023",
            slug="oppenheimer-2023",
            origin_name="Oppenheimer",
            year=2023,
            is_published=True,
            is_hero_eligible=True,
            hero_excluded=False,
            backdrop_url="https://example.com/oppenheimer_backdrop.jpg",
            trailer_url="https://example.com/oppenheimer_preview.mp4",
            backdrop_sharpness=95.0,
        )

        # Tạo banner thủ công có video_url YouTube
        self.banner = HeroBannerItem.objects.create(
            movie=self.movie_manual,
            title="Inception Đặc Biệt",
            video_url="https://youtu.be/OiR_lMNlJko?si=_FBOtzotMRMBNgvO",
            is_active=True,
            order=1,
        )

    def test_build_public_hero_payload_contains_all_video_fields_manual_banner(self):
        """Kiểm tra banner thủ công trả về đủ video_url, preview_video_url, resolved_video_url."""
        payload = _build_public_hero_payload()
        self.assertIn("items", payload)
        self.assertGreater(len(payload["items"]), 0)

        manual_item = payload["items"][0]
        self.assertIn("video_url", manual_item)
        self.assertIn("preview_video_url", manual_item)
        self.assertIn("resolved_video_url", manual_item)

        expected_video = "https://youtu.be/OiR_lMNlJko?si=_FBOtzotMRMBNgvO"
        self.assertEqual(manual_item["video_url"], expected_video)
        self.assertEqual(manual_item["preview_video_url"], expected_video)
        self.assertEqual(manual_item["resolved_video_url"], expected_video)

    def test_build_public_hero_payload_contains_all_video_fields_auto_filled(self):
        """Kiểm tra auto-filled banner trả về đủ video_url, preview_video_url, resolved_video_url."""
        payload = _build_public_hero_payload()
        auto_items = [it for it in payload["items"] if it.get("is_auto_filled")]
        self.assertGreater(len(auto_items), 0, "Cần có ít nhất 1 auto-filled item khi auto_fill_enabled=True")

        for auto_item in auto_items:
            self.assertIn("video_url", auto_item)
            self.assertIn("preview_video_url", auto_item)
            self.assertIn("resolved_video_url", auto_item)

            # Phim auto của chúng ta có preview_video_url="https://example.com/oppenheimer_preview.mp4"
            if auto_item.get("movie_id") == str(self.movie_auto._id):
                self.assertEqual(auto_item["video_url"], "https://example.com/oppenheimer_preview.mp4")
                self.assertEqual(auto_item["preview_video_url"], "https://example.com/oppenheimer_preview.mp4")
                self.assertEqual(auto_item["resolved_video_url"], "https://example.com/oppenheimer_preview.mp4")

    def test_build_public_hero_payload_fallback_to_movie_trailer(self):
        """Kiểm tra banner không có video_url riêng thì fallback sang movie.trailer_url."""
        # Tạo banner thứ 2 không có video riêng
        banner_fallback = HeroBannerItem.objects.create(
            movie=self.movie_manual,
            title="Inception Fallback Video",
            video_url="",
            preview_video_url="",
            is_active=True,
            order=2,
        )

        payload = _build_public_hero_payload()
        items_by_id = {str(it.get("id")): it for it in payload["items"]}
        item_data = items_by_id.get(str(banner_fallback._id))
        self.assertIsNotNone(item_data)

        self.assertIn("video_url", item_data)
        self.assertIn("preview_video_url", item_data)
        self.assertIn("resolved_video_url", item_data)

        # Cả 3 trường phải được resolve từ movie_manual.trailer_url
        expected_trailer = "https://www.youtube.com/watch?v=YoHD9XEInc0"
        self.assertEqual(item_data["resolved_video_url"], expected_trailer)
        self.assertEqual(item_data["video_url"], expected_trailer)
        self.assertEqual(item_data["preview_video_url"], expected_trailer)

    def test_public_hero_banners_api_endpoint(self):
        """Kiểm tra GET /api/hero-banners/ trả về HTTP 200 và tất cả items có đủ 3 trường video."""
        response = self.client.get("/api/hero-banners/")
        self.assertEqual(response.status_code, 200)

        data = response.json()
        self.assertIn("items", data)
        self.assertGreater(len(data["items"]), 0)

        for idx, it in enumerate(data["items"]):
            self.assertIn("video_url", it, f"Item index {idx} thiếu 'video_url'")
            self.assertIn("preview_video_url", it, f"Item index {idx} thiếu 'preview_video_url'")
            self.assertIn("resolved_video_url", it, f"Item index {idx} thiếu 'resolved_video_url'")

    def test_dashboard_curated_api_endpoint(self):
        """Kiểm tra GET /api/movies/dashboard-curated/ trả về HTTP 200 và hero_banners có đủ 3 trường video."""
        response = self.client.get("/api/movies/dashboard-curated/")
        self.assertEqual(response.status_code, 200)

        data = response.json()
        hero_data = data.get("hero_banners") or {}
        items = hero_data.get("items") or []
        self.assertGreater(len(items), 0)

        for idx, it in enumerate(items):
            self.assertIn("video_url", it, f"Curated Hero Item {idx} thiếu 'video_url'")
            self.assertIn("preview_video_url", it, f"Curated Hero Item {idx} thiếu 'preview_video_url'")
            self.assertIn("resolved_video_url", it, f"Curated Hero Item {idx} thiếu 'resolved_video_url'")
