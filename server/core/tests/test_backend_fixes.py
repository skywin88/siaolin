import io
import os
import uuid
from unittest import mock
from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import (
    Episode,
    EpisodeServer,
    HeroBannerItem,
    Movie,
    ServerNode,
    UserProfile,
)
from core.serializers import (
    HeroBannerItemSerializer,
    _validate_safe_banner_url,
)
from core.services.kkphim_sync_service import (
    _sync_server_episodes,
    sync_movie_detail,
)
from core.views.movie_views import _run_sync_jit_self_heal, getMovie
from core.write_serializers import (
    HeroMediaUpdateSerializer,
    SAFE_LOCAL_MEDIA_PREFIXES,
    validate_safe_http_or_local_url,
)


def _auth_headers(user: User) -> dict:
    tok = RefreshToken.for_user(user)
    return {'HTTP_AUTHORIZATION': f'Bearer {str(tok.access_token)}'}


class TestKKPhimEpisodeSyncFixes(TestCase):
    """Verify unique constraint resolution & deduplication shield in _sync_server_episodes."""

    def setUp(self):
        cache.clear()
        self.movie = Movie.objects.create(
            name='Test Movie Anime',
            slug='test-movie-anime',
            type='series',
            isMovie=False,
            year=2026,
            is_published=True,
        )
        self.server_node = ServerNode.objects.create(
            name='KKPhim Main CDN',
            code='kkphim-node-test',
            adapter_type='kkphim_v3',
            is_active=True,
            priority=1,
        )
        self.server = EpisodeServer.objects.create(
            movie=self.movie,
            server_node=self.server_node,
            server_name='Vietsub #1',
            audio_type='Vietsub',
            source_provider='kkphim',
            priority=1,
        )

    def test_sync_server_episodes_resolves_differing_slug_by_number(self):
        """
        When DB already has (movie, server_node, audio_type, season=1, number=1) with slug 'tap-1',
        and upstream sends ep_number=1 with slug 'tap-01', _sync_server_episodes must find existing
        by number and update it without throwing IntegrityError on uniq_ep_node_audio_season_num.
        """
        existing_ep = Episode.objects.create(
            movie=self.movie,
            server=self.server,
            server_node=self.server_node,
            audio_type='Vietsub',
            season=1,
            number=1,
            slug='tap-1',
            name='Tập 1',
            url='https://cdn.example.com/old.m3u8',
            raw_m3u8_url='https://cdn.example.com/old.m3u8',
            hls_url='https://cdn.example.com/old.m3u8',
            is_active=True,
        )

        episodes_data = [
            {
                'server_name': 'Vietsub #1',
                'server_data': [
                    {
                        'season': 1,
                        'name': 'Tập 01',
                        'slug': 'tap-01',  # Upstream uses tap-01 instead of tap-1
                        'number': 1,
                        'link_m3u8': 'https://cdn.example.com/new-01.m3u8',
                        'link_embed': '',
                    }
                ],
            }
        ]

        # Call _sync_server_episodes
        synced_count = _sync_server_episodes(
            movie=self.movie,
            episodes_data=episodes_data,
            server_1_node=self.server_node,
            allow_nguonc=True,
        )

        self.assertEqual(synced_count, 1)
        existing_ep.refresh_from_db()
        self.assertEqual(existing_ep.slug, 'tap-01')
        self.assertEqual(existing_ep.hls_url, 'https://cdn.example.com/new-01.m3u8')
        # Ensure no duplicate episode was created
        self.assertEqual(Episode.objects.filter(movie=self.movie).count(), 1)

    def test_sync_server_episodes_deduplicates_duplicate_numbers_in_upstream(self):
        """
        When upstream returns two items resolving to the same episode number within the same group,
        the deduplication shield ensures only one episode is updated/created and no duplicates enter to_create.
        """
        episodes_data = [
            {
                'server_name': 'Vietsub #1',
                'server_data': [
                    {
                        'season': 1,
                        'name': 'Tập 1 (HD)',
                        'slug': 'tap-1-hd',
                        'number': 1,
                        'link_m3u8': 'https://cdn.example.com/hd-1.m3u8',
                    },
                    {
                        'season': 1,
                        'name': 'Tập 1 (SD)',
                        'slug': 'tap-1-sd',
                        'number': 1,
                        'link_m3u8': 'https://cdn.example.com/sd-1.m3u8',
                    },
                ],
            }
        ]

        synced_count = _sync_server_episodes(
            movie=self.movie,
            episodes_data=episodes_data,
            server_1_node=self.server_node,
            allow_nguonc=True,
        )

        self.assertGreaterEqual(synced_count, 1)
        # Exactly 1 episode in DB for number 1, not 2
        eps = Episode.objects.filter(movie=self.movie, number=1)
        self.assertEqual(eps.count(), 1)


class TestHeroBannerDirectVideoUploadAPI(TestCase):
    """Test suite for direct video upload endpoint POST /api/admin/hero-banners/<id>/upload-video/."""

    def setUp(self):
        cache.clear()
        self.client = APIClient()

        # Create admin user & editor user
        self.admin_user = User.objects.create_user(
            username='hero_admin_tester',
            email='hero_admin@meophim.vip',
            password='Password123!',
            is_staff=True,
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'admin', 'tier': 'vip'},
        )
        self.admin_headers = _auth_headers(self.admin_user)

        self.viewer_user = User.objects.create_user(
            username='hero_viewer_tester',
            email='hero_viewer@meophim.vip',
            password='Password123!',
            is_staff=False,
        )
        UserProfile.objects.update_or_create(
            user=self.viewer_user,
            defaults={'role': 'user', 'tier': 'free'},
        )
        self.viewer_headers = _auth_headers(self.viewer_user)

        # Create hero banner item
        self.banner = HeroBannerItem.objects.create(
            title='Test Hero Banner for Video Upload',
            hero_video_status='NONE',
            order=1,
            is_active=True,
        )

    def tearDown(self):
        super().tearDown()
        upload_dir = os.path.join(settings.MEDIA_ROOT, 'uploads', 'hero_videos')
        if os.path.exists(upload_dir):
            for f in os.listdir(upload_dir):
                try:
                    os.remove(os.path.join(upload_dir, f))
                except OSError:
                    pass

    def test_upload_video_requires_admin_permissions(self):
        """Non-admin requests must receive 403 Forbidden."""
        fake_video = SimpleUploadedFile('sample.mp4', b'fake mp4 content', content_type='video/mp4')
        url = f'/api/admin/hero-banners/{self.banner._id}/upload-video/'
        resp = self.client.post(url, {'video': fake_video}, format='multipart', **self.viewer_headers)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_upload_video_rejects_missing_file(self):
        """Missing file payload must receive 400 Bad Request."""
        url = f'/api/admin/hero-banners/{self.banner._id}/upload-video/'
        resp = self.client.post(url, {}, format='multipart', **self.admin_headers)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_upload_video_rejects_invalid_extension(self):
        """Unsupported extensions (e.g. .txt, .exe) must be rejected with 400."""
        fake_bad = SimpleUploadedFile('malicious.exe', b'MZ12345', content_type='video/mp4')
        url = f'/api/admin/hero-banners/{self.banner._id}/upload-video/'
        resp = self.client.post(url, {'video': fake_bad}, format='multipart', **self.admin_headers)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('không được hỗ trợ', resp.data.get('detail', ''))

    def test_upload_video_rejects_invalid_mime_type(self):
        """MIME type not starting with video/* must be rejected with 400."""
        fake_bad = SimpleUploadedFile('trailer.mp4', b'not a video', content_type='image/png')
        url = f'/api/admin/hero-banners/{self.banner._id}/upload-video/'
        resp = self.client.post(url, {'video': fake_bad}, format='multipart', **self.admin_headers)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('MIME type', resp.data.get('detail', ''))

    def test_upload_video_success_and_sets_ready_status(self):
        """
        Valid video file (.mp4, .webm, .mov, .mkv) up to 200MB saves safely,
        updates hero banner attributes and sets hero_video_status='READY'.
        """
        fake_video = SimpleUploadedFile(
            'trailer_action.mp4',
            b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom',
            content_type='video/mp4',
        )
        url = f'/api/admin/hero-banners/{self.banner._id}/upload-video/'
        resp = self.client.post(url, {'video': fake_video}, format='multipart', **self.admin_headers)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data.get('status'), 'success')
        video_url = resp.data.get('video_url', '')
        self.assertTrue(video_url.startswith('/media/uploads/hero_videos/'))
        self.assertTrue(video_url.endswith('.mp4'))

        # Check DB update
        self.banner.refresh_from_db()
        self.assertEqual(self.banner.hero_video_source_url, video_url)
        self.assertEqual(self.banner.hero_video_desktop_url, video_url)
        self.assertEqual(self.banner.hero_video_mobile_url, video_url)
        self.assertEqual(self.banner.video_url, video_url)
        self.assertEqual(self.banner.hero_video_status, 'READY')
        self.assertEqual(self.banner.hero_video_error, '')
        self.assertIsNotNone(self.banner.hero_video_updated_at)

    def test_upload_video_works_via_admin_suite_url_route(self):
        """Verify endpoint is accessible via /api/admin-suite/hero-banners/<str:banner_id>/upload-video/."""
        fake_video = SimpleUploadedFile(
            'trailer_webm.webm',
            b'\x1a\x45\xdf\xa3webm-test-bytes',
            content_type='video/webm',
        )
        url = f'/api/admin-suite/hero-banners/{self.banner._id}/upload-video/'
        resp = self.client.post(url, {'file': fake_video}, format='multipart', **self.admin_headers)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data.get('status'), 'success')
        self.assertTrue(resp.data.get('video_url', '').endswith('.webm'))

    def test_media_uploads_recognized_as_safe_in_serializers(self):
        """Ensure /media/uploads/ is accepted in serializers without validation errors."""
        self.assertIn('/media/uploads/', SAFE_LOCAL_MEDIA_PREFIXES)

        valid_url = '/media/uploads/hero_videos/abcd123_test.mp4'
        # Test helper function
        res1 = validate_safe_http_or_local_url(valid_url, allow_relative=True)
        self.assertEqual(res1, valid_url)

        res2 = _validate_safe_banner_url(valid_url, allow_relative=True)
        self.assertEqual(res2, valid_url)

        # Test HeroBannerItemSerializer
        ser = HeroBannerItemSerializer()
        cleaned = ser.validate_hero_video_source_url(valid_url)
        self.assertEqual(cleaned, valid_url)

        # Test HeroMediaUpdateSerializer
        update_ser = HeroMediaUpdateSerializer(data={'hero_video_source_url': valid_url})
        self.assertTrue(update_ser.is_valid(), update_ser.errors)
        self.assertEqual(update_ser.validated_data['hero_video_source_url'], valid_url)


class TestMovieJITSelfHealGracefulDegradation(TestCase):
    """Verify that JIT self-heal failures never crash getMovie or raise 500."""

    def setUp(self):
        cache.clear()
        self.rf = RequestFactory()
        self.movie = Movie.objects.create(
            name='Test JIT Movie',
            slug='test-jit-movie',
            type='series',
            isMovie=False,
            year=2026,
            is_published=True,
            sync_status='INCOMPLETE',
        )

    @mock.patch('core.views.movie_views.sync_movie_detail')
    def test_run_sync_jit_self_heal_handles_exception_gracefully(self, mock_sync):
        """_run_sync_jit_self_heal must catch exceptions and return False without raising."""
        mock_sync.side_effect = RuntimeError("Upstream sync network down!")

        result = _run_sync_jit_self_heal(self.movie, force=True)
        self.assertFalse(result)

    @mock.patch('core.views.movie_views._run_sync_jit_self_heal')
    def test_get_movie_view_does_not_crash_when_jit_fails(self, mock_jit):
        """getMovie must return 200 OK even if _run_sync_jit_self_heal throws an exception."""
        mock_jit.side_effect = Exception("Catastrophic JIT crash!")

        req = self.rf.get(f'/api/movies/{self.movie.slug}/')
        resp = getMovie(req, self.movie.slug)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['slug'], self.movie.slug)
