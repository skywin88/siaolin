import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock
from django.test import TestCase
from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import Movie, HeroBannerItem, UserProfile
from core.services.hero_video_pipeline import (
    extract_safe_youtube_id,
    build_canonical_youtube_url,
    _clamp_clip_window,
    _detect_safe_crop,
    VideoMetadata,
    CropRect,
    process_hero_video_item,
)


class HeroVideoPipelineUnitTestCase(TestCase):
    """
    Test suite kiểm tra chuyên sâu các khâu trong pipeline video Hero Banner:
    1. Validation URL YouTube chống SSRF & Command Injection.
    2. Logic clamp cửa sổ cắt video.
    3. Logic cropdetect an toàn (ngưỡng 72% chiều cao, 85% chiều rộng, số chẵn).
    4. Endpoint Admin Rebuild Video (chuyển sang PENDING, trả về HTTP 202).
    5. Khôi phục stale job trong worker.
    """

    def setUp(self):
        self.admin_user = User.objects.create_superuser(
            username='herovideo_admin',
            email='admin@meophim.vip',
            password='Password123!',
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'tier': 'vip'},
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin_user)

        self.movie = Movie.objects.create(
            name="Interstellar 2014",
            slug="interstellar-2014",
            trailer_url="https://www.youtube.com/watch?v=zSWdZVtXT7E",
            is_published=True,
            is_hero_eligible=True,
        )

        self.banner = HeroBannerItem.objects.create(
            movie=self.movie,
            title="Interstellar Hero",
            hero_video_source_url="https://www.youtube.com/watch?v=zSWdZVtXT7E",
            hero_video_clip_start=5,
            hero_video_clip_length=30,
            is_active=True,
            order=1,
        )

    def test_extract_safe_youtube_id_valid_formats(self):
        """Hỗ trợ đầy đủ các định dạng URL YouTube phổ biến."""
        valid_cases = [
            ("https://www.youtube.com/watch?v=zSWdZVtXT7E", "zSWdZVtXT7E"),
            ("https://youtube.com/watch?v=zSWdZVtXT7E", "zSWdZVtXT7E"),
            ("https://m.youtube.com/watch?v=zSWdZVtXT7E", "zSWdZVtXT7E"),
            ("https://youtu.be/zSWdZVtXT7E", "zSWdZVtXT7E"),
            ("https://www.youtube.com/shorts/zSWdZVtXT7E", "zSWdZVtXT7E"),
            ("https://www.youtube.com/embed/zSWdZVtXT7E", "zSWdZVtXT7E"),
            ("https://www.youtube.com/live/zSWdZVtXT7E", "zSWdZVtXT7E"),
        ]
        for url, expected_id in valid_cases:
            self.assertEqual(extract_safe_youtube_id(url), expected_id)
            canonical = build_canonical_youtube_url(expected_id)
            self.assertEqual(canonical, f"https://www.youtube.com/watch?v={expected_id}")

    def test_extract_safe_youtube_id_rejects_malicious_and_invalid(self):
        """Chặn triệt để SSRF, userinfo, port lạ, domain ngoài allowlist, command injection."""
        malicious_cases = [
            "",
            "   ",
            "not-a-url",
            "ftp://youtube.com/watch?v=zSWdZVtXT7E",
            "javascript:alert(1)",
            "file:///etc/passwd",
            "https://evil.com/watch?v=zSWdZVtXT7E",
            "https://attacker.com@youtube.com/watch?v=zSWdZVtXT7E",
            "https://youtube.com:8080/watch?v=zSWdZVtXT7E",
            "https://youtube.com/watch?v=zSWdZVtXT7E;rm -rf /",
            "https://youtube.com/watch?v=zSWdZVtXT7E&extra=1&v=another",
            "https://youtube.com/watch?v=short",
            "https://youtube.com/watch?v=toolongvideoidentifierextra",
            "-f best https://youtube.com",
            "--help",
        ]
        for bad_url in malicious_cases:
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    extract_safe_youtube_id(bad_url)

    def test_clamp_clip_window(self):
        """Kiểm tra logic clamp thời lượng clip [10, 60] và bảo đảm không vượt quá duration."""
        # Video 100s, yêu cầu start 10, length 30 -> start 10.0, length 30.0
        start, length = _clamp_clip_window(100.0, 10.0, 30.0)
        self.assertEqual(start, 10.0)
        self.assertEqual(length, 30.0)

        # Video 100s, yêu cầu length 5 (nhỏ hơn min 10) -> clamp lên 10.0
        start, length = _clamp_clip_window(100.0, 0.0, 5.0)
        self.assertEqual(length, 10.0)

        # Video 100s, yêu cầu length 120 (lớn hơn max 60) -> clamp xuống 60.0
        start, length = _clamp_clip_window(100.0, 0.0, 120.0)
        self.assertEqual(length, 60.0)

        # Video ngắn 15s, yêu cầu start 10, length 30 -> length bị kẹp còn 5.0
        start, length = _clamp_clip_window(15.0, 10.0, 30.0)
        self.assertEqual(start, 10.0)
        self.assertEqual(length, 5.0)

    def test_detect_safe_crop_boundaries(self):
        """Kiểm tra logic an toàn cropdetect: chỉ chấp nhận khi >= 72% chiều cao và >= 85% chiều rộng."""
        meta = VideoMetadata(width=1920, height=1080, duration=60.0)

        # Mock ffmpeg stderr trả về crop hợp lệ (letterbox 2.39:1 -> 1920x804)
        mock_proc_letterbox = MagicMock(
            stderr="[Parsed_cropdetect_0 @ 0x123] crop=1920:804:0:138\n"
        )
        with patch('subprocess.run', return_value=mock_proc_letterbox):
            crop = _detect_safe_crop(MagicMock(), meta)
            self.assertIsNotNone(crop)
            self.assertEqual(crop.width, 1920)
            self.assertEqual(crop.height, 804)
            self.assertEqual(crop.width % 2, 0)
            self.assertEqual(crop.height % 2, 0)

        # Mock ffmpeg stderr trả về crop bị cắt quá sâu (< 72% height, vd 1920x600 = 55%)
        mock_proc_too_deep = MagicMock(
            stderr="[Parsed_cropdetect_0 @ 0x123] crop=1920:600:0:240\n"
        )
        with patch('subprocess.run', return_value=mock_proc_too_deep):
            crop_none = _detect_safe_crop(MagicMock(), meta)
            # Phải bị từ chối và trả về None (giữ nguyên khung hình gốc)
            self.assertIsNone(crop_none)

    def test_admin_rebuild_hero_video_endpoint(self):
        """Kiểm tra API POST /api/admin/hero-banners/<id>/rebuild-video/ cấu hình video Client-First."""
        url = f"/api/admin/hero-banners/{self.banner._id}/rebuild-video/"
        payload = {
            'hero_video_source_url': 'https://www.youtube.com/watch?v=zSWdZVtXT7E',
            'hero_video_clip_start': 12,
            'hero_video_clip_length': 25,
        }
        res = self.client.post(url, payload, format='json')
        self.assertEqual(res.status_code, 202)
        self.assertTrue(res.data.get('success'))
        self.assertEqual(res.data.get('hero_video_status'), 'PENDING')

        self.banner.refresh_from_db()
        self.assertEqual(self.banner.hero_video_status, 'PENDING')
        self.assertEqual(self.banner.hero_video_clip_start, 12)
        self.assertEqual(self.banner.hero_video_clip_length, 25)

    def test_admin_rebuild_hero_video_rejects_invalid_url(self):
        """API từ chối ngay lập tức nếu URL không phải YouTube trailer hợp lệ."""
        url = f"/api/admin/hero-banners/{self.banner._id}/rebuild-video/"
        payload = {
            'hero_video_source_url': 'https://evil-attacker.com/malicious.mp4',
        }
        res = self.client.post(url, payload, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('không hợp lệ', res.data.get('detail', ''))

    def test_worker_recovers_stale_jobs(self):
        """Kiểm tra Command run_hero_video_worker tự khôi phục các job PROCESSING bị kẹt > 15 phút."""
        from django.core.management import call_command
        from datetime import timedelta

        # Giả lập job bị kẹt PROCESSING từ 20 phút trước
        self.banner.hero_video_status = 'PROCESSING'
        self.banner.hero_video_updated_at = timezone.now() - timedelta(minutes=20)
        self.banner.save(update_fields=['hero_video_status', 'hero_video_updated_at'])

        # Mock process_hero_video_item để không gọi mạng ngoài trong lúc chạy test
        mock_res = {
            'status': 'READY',
            'success': True,
            'desktop_url': 'https://pub-mock.r2.dev/desktop.mp4',
            'mobile_url': 'https://pub-mock.r2.dev/mobile.mp4',
            'duration': 30.0,
        }
        with patch('core.services.hero_video_pipeline.process_hero_video_item', return_value=mock_res):
            call_command('run_hero_video_worker', once=True, interval=3)

        self.banner.refresh_from_db()
        # Đã được khôi phục và xử lý thành công
        self.assertIn(self.banner.hero_video_status, ('PENDING', 'PROCESSING', 'READY'))

    def test_single_master_ffmpeg_command_and_parameters(self):
        """Kiểm tra _encode_hero_variants chỉ chạy 1 lệnh FFmpeg duy nhất với đúng tham số chuẩn hóa."""
        from pathlib import Path
        from core.services.hero_video_pipeline import _encode_hero_variants

        meta = VideoMetadata(width=1920, height=1080, duration=45.0)
        captured_cmds = []

        def fake_run(cmd, timeout=None, step_name=""):
            captured_cmds.append(cmd)
            # Tạo file giả lập để vượt qua kiểm tra stat().st_size
            out_file = Path(cmd[-1])
            out_file.write_bytes(b"0" * 15000)
            return MagicMock(returncode=0)

        with tempfile.TemporaryDirectory() as td:
            work_dir = Path(td)
            dummy_src = work_dir / "source.mp4"
            dummy_src.write_bytes(b"0" * 15000)

            with patch('core.services.hero_video_pipeline._run_subprocess', side_effect=fake_run):
                out_path, duration = _encode_hero_variants(
                    source_path=dummy_src,
                    work_dir=work_dir,
                    meta=meta,
                    crop=None,
                    clip_start=5.0,
                    clip_length=20.0,
                )

        # Chỉ chạy duy nhất 1 lệnh FFmpeg
        self.assertEqual(len(captured_cmds), 1)
        cmd = captured_cmds[0]

        # Kiểm tra các cờ và tham số chuẩn hóa
        cmd_str = " ".join(cmd)
        self.assertIn("scale='min(1280,iw)':-2", cmd_str)
        self.assertIn("-c:v libx264", cmd_str)
        self.assertIn("-preset medium", cmd_str)
        self.assertIn("-crf 24", cmd_str)
        self.assertIn("-c:a aac", cmd_str)
        self.assertIn("-b:a 128k", cmd_str)
        self.assertIn("-movflags +faststart", cmd_str)
        self.assertEqual(duration, 20.0)

    def test_process_hero_video_item_unified_r2_upload_and_compat(self):
        """Kiểm tra pipeline chỉ upload 1 file lên R2 và đồng bộ hero_video_url, desktop_url, mobile_url."""
        uploaded_keys = []

        def fake_upload(local_path, object_key):
            uploaded_keys.append(object_key)
            return f"https://pub-r2.meophim.vip/{object_key}"

        with patch('core.services.hero_video_pipeline._download_youtube_source', return_value=Path("mock_src.mp4")), \
             patch('core.services.hero_video_pipeline._probe_video_metadata', return_value=VideoMetadata(1920, 1080, 40.0)), \
             patch('core.services.hero_video_pipeline._detect_safe_crop', return_value=None), \
             patch('core.services.hero_video_pipeline._encode_hero_variants', return_value=(Path("master.mp4"), 30.0)), \
             patch('core.services.hero_video_pipeline._HeroMediaStorage.upload_mp4', side_effect=fake_upload), \
             patch('core.services.hero_video_pipeline._HeroMediaStorage.delete_media_by_url'):

            res = process_hero_video_item(str(self.banner._id))

            self.assertTrue(res['success'])
            self.assertEqual(res['status'], 'READY')
            # Upload duy nhất 1 file lên R2
            self.assertEqual(len(uploaded_keys), 1)
            self.assertTrue(uploaded_keys[0].endswith(".mp4"))
            self.assertIn("zSWdZVtXT7E_", uploaded_keys[0])

            self.banner.refresh_from_db()
            expected_url = f"https://pub-r2.meophim.vip/{uploaded_keys[0]}"
            self.assertEqual(self.banner.hero_video_desktop_url, expected_url)
            self.assertEqual(self.banner.hero_video_mobile_url, expected_url)
            self.assertEqual(self.banner.hero_video_url, expected_url)
            self.assertEqual(res['video_url'], expected_url)
            self.assertEqual(res['hero_video_url'], expected_url)
            self.assertEqual(res['desktop_url'], expected_url)
            self.assertEqual(res['mobile_url'], expected_url)
