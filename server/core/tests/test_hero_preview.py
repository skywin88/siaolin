import os
import uuid
import json
from unittest.mock import patch, MagicMock
from pathlib import Path

from django.test import TestCase, override_settings
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth.models import User
from rest_framework.test import APIClient
from rest_framework.exceptions import ValidationError
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import Movie, Episode, HeroBannerItem, PreviewTrimJob, UserProfile, AdminAuditLog
from core.services.security import validate_safe_stream_url, safe_delete_preview_file
from core.services.ffmpeg_trimmer import (
    trim_hero_preview,
    process_uploaded_preview,
    process_preview_trim_job_async,
)


class HeroPreviewSuiteTestCase(TestCase):
    """
    Test suite toàn diện cho Hệ thống Cắt & Phát Video Preview Ngắn Hero Banner:
    - Models: HeroBannerItem mở rộng và PreviewTrimJob
    - Module bảo mật: Chống SSRF, Argument Injection, Path Traversal
    - Service FFmpeg: Trim, Clamp thời gian, Fast Seek, Upload chuẩn hóa H.264
    - Worker nền & Atomic Concurrency Lock
    - Toàn bộ 5 REST API Endpoints chuẩn Admin RBAC
    """

    def setUp(self):
        self.client = APIClient()

        # Tạo user thường
        self.normal_user = User.objects.create_user(
            username='viewer_user',
            email='viewer@meophim.com',
            password='Password123!'
        )

        # Tạo admin user
        self.admin_user = User.objects.create_superuser(
            username='admin_boss',
            email='admin@meophim.com',
            password='AdminPassword123!'
        )

        # Sinh JWT Tokens chuẩn cho API Client vượt qua middleware
        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.admin_headers = {'HTTP_AUTHORIZATION': f'Bearer {admin_token}'}

        user_token = str(RefreshToken.for_user(self.normal_user).access_token)
        self.user_headers = {'HTTP_AUTHORIZATION': f'Bearer {user_token}'}

        # Tạo Movie mẫu
        self.movie = Movie.objects.create(
            name='Interstellar 2014',
            slug='interstellar-2014',
            origin_name='Hố Đen Tử Thần',
            year=2014,
            genres='Khoa Học Viễn Tưởng',
            country='Âu Mỹ',
            hls_url='https://example.com/master.m3u8',
            url='https://example.com/direct.mp4',
            stream_type='hls',
            is_published=True
        )

        # Tạo Episodes cho Movie
        self.ep1 = Episode.objects.create(
            movie=self.movie,
            season=1,
            number=1,
            name='Tập 1',
            server_name='Server VIP #1',
            server_kind='vip',
            stream_type='hls',
            hls_url='https://example.com/ep1/master.m3u8',
            priority=1,
            is_active=True
        )
        self.ep2 = Episode.objects.create(
            movie=self.movie,
            season=1,
            number=2,
            name='Tập 2',
            server_name='Server Backup',
            server_kind='embed',
            stream_type='embed',
            url='https://example.com/embed/ep2',
            priority=2,
            is_active=True
        )

        # Tạo HeroBannerItem mẫu
        self.hero_item = HeroBannerItem.objects.create(
            movie=self.movie,
            title='Interstellar IMAX',
            custom_backdrop='https://example.com/backdrop.jpg',
            preview_video_url='',
            preview_file_name='',
            preview_start_sec=10.0,
            preview_duration_sec=20.0,
            order=1,
            is_active=True
        )

    # ----------------------------------------------------------------------
    # 1. Database Model Tests
    # ----------------------------------------------------------------------
    def test_hero_banner_item_model_fields(self):
        """Xác minh các trường mới và chỉ mục của HeroBannerItem."""
        self.assertEqual(self.hero_item.preview_start_sec, 10.0)
        self.assertEqual(self.hero_item.preview_duration_sec, 20.0)
        self.assertEqual(self.hero_item.preview_video_url, '')
        self.assertEqual(self.hero_item.preview_file_name, '')
        self.assertIsNotNone(self.hero_item.created_at)
        self.assertIsNotNone(self.hero_item.updated_at)
        self.assertEqual(self.hero_item.order, 1)

    def test_preview_trim_job_model(self):
        """Xác minh model PreviewTrimJob liên kết với HeroBannerItem."""
        job = PreviewTrimJob.objects.create(
            hero_item=self.hero_item,
            source_url='https://example.com/stream.m3u8',
            start_sec=15.0,
            duration_sec=25.0,
            status='PENDING'
        )
        self.assertIsInstance(job.id, uuid.UUID)
        self.assertEqual(job.status, 'PENDING')
        self.assertEqual(job.hero_item, self.hero_item)
        self.assertEqual(str(job), f"TrimJob {job.id} [PENDING] - {self.hero_item._id}")

    # ----------------------------------------------------------------------
    # 2. Security Module Tests (SSRF & Path Traversal)
    # ----------------------------------------------------------------------
    def test_ssrf_and_argument_injection_prevention(self):
        """Kiểm tra chặn toàn diện SSRF, FFmpeg Argument Injection và Private IP."""
        bad_urls = [
            '',
            '   ',
            '-i /etc/passwd',
            '--output /tmp/test',
            'file:///etc/passwd',
            'ftp://example.com/test.mp4',
            'http://127.0.0.1/stream.m3u8',
            'http://127.0.0.1:8000/stream.m3u8',
            'http://localhost/video.mp4',
            'http://169.254.169.254/latest/meta-data/',
            'http://10.0.0.1/video.mp4',
            'http://192.168.1.1/video.mp4',
            'http://172.16.0.1/video.mp4',
            'http://example.com:8080/video.mp4',
            'http://example.com /space',
        ]
        for url in bad_urls:
            with self.assertRaises(ValidationError, msg=f"URL should be blocked: {url}"):
                validate_safe_stream_url(url)

    @patch('socket.getaddrinfo')
    def test_validate_safe_stream_url_success_and_whitelist(self, mock_getaddrinfo):
        """Kiểm tra URL hợp lệ vượt qua kiểm tra IP Global và cấu hình domain whitelist."""
        mock_getaddrinfo.return_value = [
            (2, 1, 6, '', ('93.184.216.34', 443))  # Example public IP
        ]
        valid_url = "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/BigBuckBunny.mp4"

        # 1. Khi không cấu hình whitelist -> cho phép
        with override_settings(ALLOWED_STREAM_DOMAINS=[]):
            res = validate_safe_stream_url(valid_url)
            self.assertEqual(res, valid_url)

        # 2. Khi cấu hình whitelist có tên miền -> cho phép
        with override_settings(ALLOWED_STREAM_DOMAINS=['commondatastorage.googleapis.com']):
            res = validate_safe_stream_url(valid_url)
            self.assertEqual(res, valid_url)

        # 3. Khi cấu hình whitelist không chứa tên miền -> raise ValidationError
        with override_settings(ALLOWED_STREAM_DOMAINS=['other-cdn.com']):
            with self.assertRaises(ValidationError):
                validate_safe_stream_url(valid_url)

    def test_safe_delete_preview_file(self):
        """Kiểm tra xóa an toàn và chặn Path Traversal."""
        # Chặn các ký tự nguy hiểm
        self.assertFalse(safe_delete_preview_file('../secret.txt'))
        self.assertFalse(safe_delete_preview_file('..\\secret.txt'))
        self.assertFalse(safe_delete_preview_file('/etc/passwd'))
        self.assertFalse(safe_delete_preview_file(''))
        self.assertFalse(safe_delete_preview_file('   '))

        # Tạo file hợp lệ trong thư mục hero_previews để kiểm tra xóa
        preview_dir = Path(settings.MEDIA_ROOT) / 'hero_previews'
        preview_dir.mkdir(parents=True, exist_ok=True)
        test_file = preview_dir / 'test_delete_me.mp4'
        test_file.write_text('fake_preview_content')

        self.assertTrue(test_file.exists())
        self.assertTrue(safe_delete_preview_file('test_delete_me.mp4'))
        self.assertFalse(test_file.exists())

    # ----------------------------------------------------------------------
    # 3. FFmpeg Trimmer Service Tests
    # ----------------------------------------------------------------------
    @patch('subprocess.run')
    def test_trim_hero_preview_clamping_and_execution(self, mock_run):
        """Kiểm tra giới hạn duration (5-30s), fast seek (-ss trước -i), và tạo file output."""
        def fake_subprocess(cmd, **kwargs):
            out_file = cmd[-1]
            with open(out_file, 'wb') as f:
                f.write(b'0' * 15000)
            mock = MagicMock()
            mock.returncode = 0
            mock.stderr = ''
            return mock

        mock_run.side_effect = fake_subprocess

        filename, output_url = trim_hero_preview('https://example.com/video.mp4', start_sec=-5.0, duration_sec=2.0)
        self.assertTrue(filename.startswith('preview_'))
        self.assertTrue(filename.endswith('.mp4'))
        self.assertEqual(output_url, f"/media/hero_previews/{filename}")

        last_call_cmd = mock_run.call_args[0][0]
        ss_idx = last_call_cmd.index('-ss')
        i_idx = last_call_cmd.index('-i')
        self.assertLess(ss_idx, i_idx, "Fast seek (-ss) MUST come before input (-i)")

        t_idx = last_call_cmd.index('-t')
        self.assertEqual(last_call_cmd[t_idx + 1], '5.000', "Duration must be clamped to minimum 5.0s")
        self.assertEqual(last_call_cmd[ss_idx + 1], '0.000', "Start sec must be clamped to 0.0s")

        safe_delete_preview_file(filename)

    @patch('subprocess.run')
    def test_process_uploaded_preview(self, mock_run):
        """Kiểm tra xử lý upload video hợp lệ và chuẩn hóa qua FFprobe/FFmpeg."""
        def fake_subprocess(cmd, **kwargs):
            if 'stream=codec_type' in ' '.join(cmd):
                mock = MagicMock()
                mock.returncode = 0
                mock.stdout = 'video\n'
                mock.stderr = ''
                return mock

            out_file = cmd[-1]
            with open(out_file, 'wb') as f:
                f.write(b'0' * 15000)
            mock = MagicMock()
            mock.returncode = 0
            mock.stderr = ''
            return mock

        mock_run.side_effect = fake_subprocess

        fake_mp4 = b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom' + (b'\x00' * 1000)
        fake_upload = SimpleUploadedFile("sample.mp4", fake_mp4, content_type="video/mp4")
        filename, output_url = process_uploaded_preview(fake_upload)
        self.assertTrue(filename.startswith('preview_'))
        self.assertEqual(output_url, f"/media/hero_previews/{filename}")

        # Verify ffprobe was called with -protocol_whitelist file right before -v error
        probe_cmd = mock_run.call_args_list[0][0][0]
        wl_idx = probe_cmd.index('-protocol_whitelist')
        v_idx = probe_cmd.index('-v')
        self.assertEqual(probe_cmd[wl_idx + 1], 'file')
        self.assertEqual(wl_idx + 2, v_idx)

        safe_delete_preview_file(filename)

        # Verify WebM/MKV EBML magic bytes are accepted
        fake_webm = b'\x1a\x45\xdf\xa3' + (b'\x00' * 1000)
        webm_upload = SimpleUploadedFile("sample.webm", fake_webm, content_type="video/webm")
        webm_name, _ = process_uploaded_preview(webm_upload)
        self.assertTrue(webm_name.startswith('preview_'))
        safe_delete_preview_file(webm_name)

    def test_process_uploaded_preview_rejects_large_bad_ext_and_invalid_magic_bytes(self):
        """Kiểm tra từ chối file >25MB, file đuôi sai, M3U8 smuggling và magic bytes giả."""
        bad_ext_file = SimpleUploadedFile("virus.exe", b'fake', content_type="application/octet-stream")
        with self.assertRaises(ValidationError):
            process_uploaded_preview(bad_ext_file)

        big_file = SimpleUploadedFile("large.mp4", b'0', content_type="video/mp4")
        big_file.size = 26 * 1024 * 1024
        with self.assertRaises(ValidationError):
            process_uploaded_preview(big_file)

        # Reject #EXTM3U HLS playlist disguised as .mp4 (SSRF smuggling)
        m3u8_smuggle = SimpleUploadedFile(
            "evil.mp4",
            b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\nhttp://169.254.169.254/latest/meta-data/\n",
            content_type="video/mp4",
        )
        with self.assertRaises(ValidationError):
            process_uploaded_preview(m3u8_smuggle)

        # Reject plain text/random bytes missing video container magic bytes
        bad_magic_mp4 = SimpleUploadedFile("fake.mp4", b"not_a_real_mp4_header" * 10, content_type="video/mp4")
        with self.assertRaises(ValidationError):
            process_uploaded_preview(bad_magic_mp4)

        bad_magic_webm = SimpleUploadedFile("fake.webm", b"\x00\x00\x00\x18ftypmp42" * 5, content_type="video/webm")
        with self.assertRaises(ValidationError):
            process_uploaded_preview(bad_magic_webm)

    # ----------------------------------------------------------------------
    # 4. Async Worker & Atomic Concurrency Lock Tests
    # ----------------------------------------------------------------------
    @patch('core.services.ffmpeg_trimmer.trim_hero_preview')
    def test_process_preview_trim_job_async_success(self, mock_trim):
        """Kiểm tra worker nền cập nhật HeroBannerItem và trạng thái job COMPLETED."""
        mock_trim.return_value = ('preview_test123.mp4', '/media/hero_previews/preview_test123.mp4')

        job = PreviewTrimJob.objects.create(
            hero_item=self.hero_item,
            source_url='https://example.com/test.mp4',
            start_sec=12.0,
            duration_sec=18.0,
            status='PENDING'
        )

        process_preview_trim_job_async(str(job.id))

        job.refresh_from_db()
        self.assertEqual(job.status, 'COMPLETED')
        self.assertEqual(job.output_url, '/media/hero_previews/preview_test123.mp4')
        self.assertEqual(job.error_message, '')

        self.hero_item.refresh_from_db()
        self.assertEqual(self.hero_item.preview_file_name, 'preview_test123.mp4')
        self.assertEqual(self.hero_item.preview_video_url, '/media/hero_previews/preview_test123.mp4')
        self.assertEqual(self.hero_item.preview_start_sec, 12.0)
        self.assertEqual(self.hero_item.preview_duration_sec, 18.0)

    @patch('core.services.ffmpeg_trimmer.trim_hero_preview')
    def test_process_preview_trim_job_async_failure(self, mock_trim):
        """Kiểm tra worker nền xử lý lỗi và đánh dấu job FAILED."""
        mock_trim.side_effect = RuntimeError("Network stream timed out")

        job = PreviewTrimJob.objects.create(
            hero_item=self.hero_item,
            source_url='https://example.com/broken.m3u8',
            start_sec=0.0,
            duration_sec=15.0,
            status='PENDING'
        )

        process_preview_trim_job_async(str(job.id))

        job.refresh_from_db()
        self.assertEqual(job.status, 'FAILED')
        self.assertIn("Network stream timed out", job.error_message)

    # ----------------------------------------------------------------------
    # 5. REST API Endpoints Tests
    # ----------------------------------------------------------------------
    def test_endpoints_rbac_protection(self):
        """Kiểm tra tất cả endpoint từ chối người dùng chưa đăng nhập hoặc không có quyền Admin."""
        endpoints = [
            ('get', f'/api/admin-suite/hero-preview/movie-sources/{self.movie._id}/', None),
            ('post', '/api/admin-suite/hero-preview/trim/', {'hero_item_id': str(self.hero_item._id)}),
            ('get', f'/api/admin-suite/hero-preview/jobs/{uuid.uuid4()}/', None),
            ('post', '/api/admin-suite/hero-preview/upload/', {'hero_item_id': str(self.hero_item._id)}),
            ('delete', f'/api/admin-suite/hero-preview/{self.hero_item._id}/', None),
        ]

        # 1. Unauthenticated -> 401
        for method, url, data in endpoints:
            handler = getattr(self.client, method)
            resp = handler(url, data=data, format='json')
            self.assertEqual(resp.status_code, 401, f"Endpoint {url} failed unauthenticated check")

        # 2. Normal user (non-admin) -> 401 hoặc 403
        for method, url, data in endpoints:
            handler = getattr(self.client, method)
            resp = handler(url, data=data, format='json', **self.user_headers)
            self.assertIn(resp.status_code, [401, 403], f"Endpoint {url} failed normal user permission check")

    def test_get_movie_sources_for_preview(self):
        """Kiểm tra endpoint trả về danh sách source và episodes ưu tiên direct stream."""
        url = f'/api/admin-suite/hero-preview/movie-sources/{self.movie._id}/'
        resp = self.client.get(url, **self.admin_headers)
        self.assertEqual(resp.status_code, 200)

        data = resp.json()
        self.assertEqual(data['movie_id'], str(self.movie._id))
        self.assertEqual(data['movie_name'], self.movie.name)
        self.assertGreaterEqual(len(data['episodes']), 2)

        # Tập 1 có hls_url (.m3u8) được gắn is_direct_stream = True và ưu tiên đầu tiên
        self.assertTrue(data['episodes'][0]['is_direct_stream'])
        self.assertEqual(data['episodes'][0]['name'], 'Tập 1')

    @patch('core.views.hero_preview_views.validate_safe_stream_url')
    @patch('core.views.hero_preview_views.dispatch_preview_trim_job')
    def test_create_trim_job_and_concurrency_lock(self, mock_dispatch, mock_validate):
        """Kiểm tra POST trim: Tạo job thành công và chặn Conflict (409) khi có active job."""
        mock_validate.side_effect = lambda u: u

        payload = {
            'hero_item_id': str(self.hero_item._id),
            'source_url': 'https://example.com/safe_stream.m3u8',
            'start_sec': 10.0,
            'duration_sec': 20.0
        }

        # 1. Gọi lần đầu -> 202 Accepted
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post('/api/admin-suite/hero-preview/trim/', payload, format='json', **self.admin_headers)
        self.assertEqual(resp.status_code, 202)
        job_id = resp.json()['job_id']
        self.assertTrue(mock_dispatch.called)

        # 2. Gọi lần hai ngay sau đó khi job cũ còn PENDING -> 409 Conflict
        resp2 = self.client.post('/api/admin-suite/hero-preview/trim/', payload, format='json', **self.admin_headers)
        self.assertEqual(resp2.status_code, 409)
        self.assertIn("Slide này đang có tiến trình", resp2.json()['detail'])

        # 3. GET Job Status -> 200 OK
        resp_status = self.client.get(f'/api/admin-suite/hero-preview/jobs/{job_id}/', **self.admin_headers)
        self.assertEqual(resp_status.status_code, 200)
        self.assertEqual(resp_status.json()['job_id'], job_id)
        self.assertEqual(resp_status.json()['status'], 'PENDING')

    @patch('core.views.hero_preview_views.process_uploaded_preview')
    def test_upload_hero_preview_file_endpoint(self, mock_process):
        """Kiểm tra POST upload video trực tiếp cho HeroBannerItem."""
        mock_process.return_value = ('preview_uploaded_999.mp4', '/media/hero_previews/preview_uploaded_999.mp4')

        fake_file = SimpleUploadedFile("banner.mp4", b"dummy_content", content_type="video/mp4")
        resp = self.client.post(
            '/api/admin-suite/hero-preview/upload/',
            {'hero_item_id': str(self.hero_item._id), 'file': fake_file},
            format='multipart',
            **self.admin_headers
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['preview_video_url'], '/media/hero_previews/preview_uploaded_999.mp4')

        self.hero_item.refresh_from_db()
        self.assertEqual(self.hero_item.preview_file_name, 'preview_uploaded_999.mp4')
        self.assertEqual(self.hero_item.preview_video_url, '/media/hero_previews/preview_uploaded_999.mp4')

    def test_delete_hero_preview_endpoint(self):
        """Kiểm tra DELETE video preview khỏi HeroBannerItem và dọn dẹp đĩa."""
        # Set fake preview file
        self.hero_item.preview_video_url = '/media/hero_previews/preview_to_delete.mp4'
        self.hero_item.preview_file_name = 'preview_to_delete.mp4'
        self.hero_item.save()

        # Tạo file thật trên đĩa để test xóa
        target_path = Path(settings.MEDIA_ROOT) / 'hero_previews' / 'preview_to_delete.mp4'
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text("dummy")

        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.delete(f'/api/admin-suite/hero-preview/{self.hero_item._id}/', **self.admin_headers)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['success'])

        self.hero_item.refresh_from_db()
        self.assertEqual(self.hero_item.preview_video_url, '')
        self.assertEqual(self.hero_item.preview_file_name, '')
        self.assertFalse(target_path.exists())
        self.assertTrue(
            AdminAuditLog.objects.filter(
                action='DELETE_HERO_PREVIEW_VIDEO',
                target_id=str(self.hero_item._id),
            ).exists()
        )

    def test_preview_endpoints_invalid_uuid_sanitized_job_error_and_audit_logs(self):
        """Kiểm tra bắt DjangoValidationError cho UUID sai, sanitize raw FFmpeg stderr và ghi AuditLog."""
        # 1. Invalid UUID on upload & delete -> 404 (không crash 500)
        fake_file = SimpleUploadedFile("banner.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64, content_type="video/mp4")
        resp_bad_upload = self.client.post(
            '/api/admin-suite/hero-preview/upload/',
            {'hero_item_id': 'not-a-valid-uuid', 'file': fake_file},
            format='multipart',
            **self.admin_headers,
        )
        self.assertEqual(resp_bad_upload.status_code, 404)

        resp_bad_delete = self.client.delete(
            '/api/admin-suite/hero-preview/not-a-valid-uuid/',
            **self.admin_headers,
        )
        self.assertEqual(resp_bad_delete.status_code, 404)

        # 2. Failed job status NEVER leaks raw FFmpeg stderr or internal filesystem paths
        failed_job = PreviewTrimJob.objects.create(
            hero_item=self.hero_item,
            source_url='https://example.com/broken.m3u8',
            status='FAILED',
            error_message='FFmpeg trim error: /srv/app/media/.tmp_secret.mp4: Invalid data found when processing input',
        )
        resp_job = self.client.get(
            f'/api/admin-suite/hero-preview/jobs/{failed_job.id}/',
            **self.admin_headers,
        )
        self.assertEqual(resp_job.status_code, 200)
        err_out = resp_job.json()['error_message']
        self.assertTrue(err_out)
        self.assertNotIn('/srv/app/media', err_out)
        self.assertNotIn('.tmp_secret.mp4', err_out)
        self.assertNotIn('Invalid data found', err_out)

        # 3. Audit logs recorded for create_trim_job and upload_hero_preview_file
        with (
            patch('core.views.hero_preview_views.validate_safe_stream_url', side_effect=lambda u: u),
            patch('core.views.hero_preview_views.dispatch_preview_trim_job'),
        ):
            r_trim = self.client.post(
                '/api/admin-suite/hero-preview/trim/',
                {
                    'hero_item_id': str(self.hero_item._id),
                    'source_url': 'https://example.com/safe.m3u8',
                    'start_sec': 5.0,
                    'duration_sec': 15.0,
                },
                format='json',
                **self.admin_headers,
            )
        self.assertEqual(r_trim.status_code, 202)
        self.assertTrue(
            AdminAuditLog.objects.filter(
                action='CREATE_HERO_PREVIEW_TRIM_JOB',
                target_id=str(self.hero_item._id),
            ).exists()
        )

        with patch(
            'core.views.hero_preview_views.process_uploaded_preview',
            return_value=('preview_audit.mp4', '/media/hero_previews/preview_audit.mp4'),
        ):
            r_up = self.client.post(
                '/api/admin-suite/hero-preview/upload/',
                {'hero_item_id': str(self.hero_item._id), 'file': fake_file},
                format='multipart',
                **self.admin_headers,
            )
        self.assertEqual(r_up.status_code, 200)
        self.assertTrue(
            AdminAuditLog.objects.filter(
                action='UPLOAD_HERO_PREVIEW_VIDEO',
                target_id=str(self.hero_item._id),
            ).exists()
        )
