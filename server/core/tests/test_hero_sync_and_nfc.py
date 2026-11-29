import io
import unicodedata
from unittest.mock import patch, MagicMock

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework import serializers
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import (
    HeroBannerItem,
    HeroBannerSettings,
    Movie,
    SiteAppearanceConfig,
    UserProfile,
    normalize_vietnamese_nfc,
)
from core.serializers import (
    HeroBannerItemSerializer,
    MovieMiniSerializer,
    SiteAppearanceConfigSerializer,
    _validate_safe_banner_url,
)
from core.services.crawler_service import ZeroCostMovieCrawler
from core.views.hero_banner_views import _invalidate_hero_and_bump_version


def _to_nfd(text: str) -> str:
    return unicodedata.normalize('NFD', text)


class UnicodeNFCNormalizationTests(TestCase):
    """Tests for Unicode NFC normalization across Models, Crawler, Serializers & Management Command."""

    def test_normalize_vietnamese_nfc_helper(self):
        nfd = _to_nfd("Đấu Phá Thương Khung: Phiên Bản Đặc Biệt")
        self.assertFalse(unicodedata.is_normalized('NFC', nfd))
        nfc = normalize_vietnamese_nfc(nfd)
        self.assertTrue(unicodedata.is_normalized('NFC', nfc))
        self.assertEqual(nfc, "Đấu Phá Thương Khung: Phiên Bản Đặc Biệt")
        self.assertIsNone(normalize_vietnamese_nfc(None))
        self.assertEqual(normalize_vietnamese_nfc(123), 123)

    def test_movie_save_normalizes_all_vietnamese_fields_to_nfc(self):
        nfd_name = _to_nfd("Hành Trình Về Phương Đông")
        nfd_origin = _to_nfd("Đông Du Ký")
        nfd_desc = _to_nfd("Bộ phim điện ảnh đặc sắc nhất năm.")
        nfd_genres = _to_nfd("Hành Động, Phiêu Lưu, Cổ Trang")
        nfd_country = _to_nfd("Việt Nam")
        nfd_director = _to_nfd("Nguyễn Quang Dũng")
        nfd_schedule = _to_nfd("Phát sóng Thứ Bảy hàng tuần")

        movie = Movie.objects.create(
            name=nfd_name,
            origin_name=nfd_origin,
            slug="hanh-trinh-ve-phuong-dong",
            description=nfd_desc,
            genres=nfd_genres,
            country=nfd_country,
            director=nfd_director,
            quality_status=_to_nfd("Siêu Nét 4K"),
            quality=_to_nfd("Bản Đẹp"),
            lang=_to_nfd("Thuyết Minh"),
            episode_current=_to_nfd("Tập 12"),
            episode_total=_to_nfd("24 Tập"),
            schedule_note=nfd_schedule,
            seo_title=_to_nfd("Xem Phim Hành Trình"),
            seo_description=_to_nfd("Mô tả chuẩn SEO tiếng Việt"),
            seo_keywords=_to_nfd("phim hành động, phim cổ trang"),
            year=2026,
        )
        movie.refresh_from_db()

        for field_name in (
            'name', 'origin_name', 'description', 'genres', 'country', 'director',
            'quality_status', 'quality', 'lang', 'episode_current', 'episode_total',
            'schedule_note', 'seo_title', 'seo_description', 'seo_keywords', 'search_text',
        ):
            val = getattr(movie, field_name)
            self.assertTrue(
                unicodedata.is_normalized('NFC', val),
                f"Movie.{field_name} was not normalized to NFC: {val!r}",
            )

    def test_hero_banner_save_normalizes_nfc_and_syncs_image_video(self):
        long_signed_url = "https://cdn.example.com/signed/hero-backdrop.webp?" + ("sig=" + "a" * 700)
        long_video_url = "https://cdn.example.com/signed/hero-teaser.mp4?" + ("tok=" + "b" * 700)

        banner = HeroBannerItem.objects.create(
            title=_to_nfd("Siêu Phẩm Điện Ảnh"),
            subtitle=_to_nfd("Khởi Chiếu Độc Quyền"),
            description=_to_nfd("Trải nghiệm âm thanh sống động nhất."),
            badge_text=_to_nfd("Độc Quyền 4K"),
            image_url=long_signed_url,
            video_url=long_video_url,
        )
        banner.refresh_from_db()

        for field_name in ('title', 'subtitle', 'description', 'badge_text'):
            val = getattr(banner, field_name)
            self.assertTrue(unicodedata.is_normalized('NFC', val))

        self.assertEqual(banner.image_url, long_signed_url)
        self.assertEqual(banner.custom_backdrop, long_signed_url)
        self.assertEqual(banner.video_url, long_video_url)
        self.assertEqual(banner.preview_video_url, long_video_url)

    def test_normalize_vietnamese_nfc_management_command_dry_run_and_live(self):
        movie = Movie.objects.create(
            name="Placeholder",
            slug="cmd-nfc-movie",
            year=2025,
        )
        banner = HeroBannerItem.objects.create(
            movie=movie,
            title="Placeholder Banner",
        )

        # Bypass save() via QuerySet.update() to inject genuine NFD rows into DB
        nfd_movie_name = _to_nfd("Mắt Biếc")
        nfd_banner_title = _to_nfd("Siêu Phẩm Mùa Hè")
        nfd_banner_sub = _to_nfd("Phụ Đề Tiếng Việt")
        Movie.objects.filter(_id=movie._id).update(
            name=nfd_movie_name,
            genres=_to_nfd("Tình Cảm, Học Đường"),
            normalized_key="stale_key",
            search_text="stale_search",
        )
        HeroBannerItem.objects.filter(_id=banner._id).update(
            title=nfd_banner_title,
            subtitle=nfd_banner_sub,
        )

        # 1. Dry-run MUST NOT mutate DB
        dry_out = io.StringIO()
        call_command('normalize_vietnamese_nfc', '--dry-run', stdout=dry_out)
        self.assertIn('DRY-RUN', dry_out.getvalue())
        movie.refresh_from_db()
        banner.refresh_from_db()
        self.assertFalse(unicodedata.is_normalized('NFC', movie.name))
        self.assertFalse(unicodedata.is_normalized('NFC', banner.title))

        # 2. Live run MUST normalize both Movie & HeroBannerItem and recompute search_text/normalized_key
        live_out = io.StringIO()
        call_command('normalize_vietnamese_nfc', stdout=live_out)
        output_text = live_out.getvalue()
        self.assertIn('remaining non-NFC Movie rows: 0', output_text)
        self.assertIn('remaining non-NFC HeroBannerItem rows: 0', output_text)
        self.assertIn('[VERIFIED]', output_text)

        movie.refresh_from_db()
        banner.refresh_from_db()
        self.assertTrue(unicodedata.is_normalized('NFC', movie.name))
        self.assertTrue(unicodedata.is_normalized('NFC', movie.genres))
        self.assertEqual(movie.normalized_key, 'mat_biec_2025')
        self.assertIn('mắt biếc', movie.search_text)
        self.assertTrue(unicodedata.is_normalized('NFC', banner.title))
        self.assertTrue(unicodedata.is_normalized('NFC', banner.subtitle))

    def test_crawler_normalizes_movie_fields_to_nfc(self):
        crawler = ZeroCostMovieCrawler()
        payload = {
            'provider': 'kkphim',
            'item': {
                'slug': 'crawler-nfc-test',
                'name': _to_nfd('Đào, Phở Và Piano'),
                'origin_name': _to_nfd('Đào Phở Piano'),
                'content': _to_nfd('Câu chuyện lịch sử cảm động tại Hà Nội.'),
                'category': [{'name': _to_nfd('Lịch Sử')}, {'name': _to_nfd('Chính Kịch')}],
                'country': [{'name': _to_nfd('Việt Nam')}],
                'director': [_to_nfd('Phi Tiến Sơn')],
                'year': 2024,
                'type': 'single',
            },
            'episodes_raw': [],
        }
        with patch.object(crawler, 'fetch_tmdb_enrichment', return_value={}):
            movie = crawler.ingest_single_detail(payload)

        movie.refresh_from_db()
        for f in ('name', 'origin_name', 'description', 'genres', 'country', 'director'):
            val = getattr(movie, f)
            self.assertTrue(val, f"Expected non-empty {f}")
            self.assertTrue(unicodedata.is_normalized('NFC', val), f"Crawler {f} not NFC: {val!r}")


class HeroBannerSSOTAndSecurityTests(TestCase):
    """Tests for Zero-Trust URL validation, Hero SSOT Sync, RBAC, Public/Dashboard Payloads & Revalidation."""

    def setUp(self):
        cache.clear()
        self.client = APIClient()

        self.superadmin = User.objects.create_superuser(
            username='sync_super',
            email='sync_super@meophim.test',
            password='Password123!',
        )
        self.editor_non_staff = User.objects.create_user(
            username='sync_editor',
            email='sync_editor@meophim.test',
            password='Password123!',
            is_staff=False,
        )
        UserProfile.objects.update_or_create(
            user=self.editor_non_staff,
            defaults={'role': 'editor', 'tier': 'free'},
        )
        self.normal_user = User.objects.create_user(
            username='sync_viewer',
            email='sync_viewer@meophim.test',
            password='Password123!',
            is_staff=False,
        )
        UserProfile.objects.update_or_create(
            user=self.normal_user,
            defaults={'role': 'user', 'tier': 'free'},
        )

        self.super_headers = {
            'HTTP_AUTHORIZATION': f"Bearer {RefreshToken.for_user(self.superadmin).access_token}"
        }
        self.editor_headers = {
            'HTTP_AUTHORIZATION': f"Bearer {RefreshToken.for_user(self.editor_non_staff).access_token}"
        }
        self.user_headers = {
            'HTTP_AUTHORIZATION': f"Bearer {RefreshToken.for_user(self.normal_user).access_token}"
        }

        self.movie = Movie.objects.create(
            name="Đất Rừng Phương Nam",
            origin_name="Song of the South",
            slug="dat-rung-phuong-nam",
            description="Hành trình tìm cha của cậu bé An.",
            poster_url="https://cdn.example.com/movie-poster.jpg",
            backdrop_url="https://cdn.example.com/movie-backdrop.jpg",
            hero_backdrop_url="https://cdn.example.com/movie-tmdb-hero.jpg",
            age_rating="T13",
            times=110,
            isMovie=True,
            labels_json='["4K","Vietsub"]',
            episode_current="Full",
            episode_total="1",
            lang="Vietsub",
            is_published=True,
            is_hero_eligible=True,
            backdrop_sharpness=92.5,
        )

        self.banner = HeroBannerItem.objects.create(
            movie=self.movie,
            title="Banner Gốc",
            custom_image_url="/media/hero_banners/old_upload.webp",
            custom_backdrop="/media/hero_banners/old_upload.webp",
            hero_backdrop_url="/media/hero_banners/old_upload.webp",
            image_url="/media/hero_banners/old_upload.webp",
            preview_video_url="https://cdn.example.com/old-teaser.mp4",
            video_url="https://cdn.example.com/old-teaser.mp4",
            order=1,
            is_active=True,
            is_pinned=True,
        )

    def tearDown(self):
        cache.clear()

    def test_movie_mini_serializer_includes_extended_fields(self):
        data = MovieMiniSerializer(self.movie).data
        for field in (
            'description', 'age_rating', 'times', 'isMovie',
            'labels_json', 'episode_current', 'episode_total', 'lang',
        ):
            self.assertIn(field, data, f"MovieMiniSerializer missing field {field}")

    def test_zero_trust_url_validation_blocks_xss_and_unsafe_schemes(self):
        bad_urls = [
            "javascript:alert(1)",
            "JavaScript:alert(document.cookie)",
            "data:text/html,<script>alert(1)</script>",
            "data:image/svg+xml;base64,PHN2Zz4=",
            "vbscript:msgbox(1)",
            "file:///etc/passwd",
            "blob:https://meophim.vip/1234",
            "//evil.com/phishing.png",
            "https://evil.com/a.jpg\" onclick=\"alert(1)",
            "https://evil.com/a.jpg<script>",
            "https://evil.com/a.jpg'bad",
            "https://evil.com/a.jpg`tick`",
            "https://evil.com/has space.jpg",
            "https://evil.com/ctrl\nchar.jpg",
            "https://evil.com/null\x00byte.jpg",
            "/movie/not-allowed-for-image",
            "not-a-valid-url",
        ]
        for bad in bad_urls:
            with self.assertRaises(serializers.ValidationError, msg=f"Should reject {bad!r}"):
                _validate_safe_banner_url(bad, allow_relative=True, allow_site_paths=False)

        # Valid URLs
        self.assertEqual(_validate_safe_banner_url("", allow_relative=True), "")
        self.assertEqual(
            _validate_safe_banner_url("/media/hero_banners/hero_1.webp?v=123", allow_relative=True),
            "/media/hero_banners/hero_1.webp?v=123",
        )
        self.assertEqual(
            _validate_safe_banner_url("/images/banner.jpg", allow_relative=True),
            "/images/banner.jpg",
        )
        self.assertEqual(
            _validate_safe_banner_url("https://cdn.example.com/path/img.webp?sig=abc&exp=999", allow_relative=True),
            "https://cdn.example.com/path/img.webp?sig=abc&exp=999",
        )
        # Site paths allowed for cta_link
        self.assertEqual(
            _validate_safe_banner_url("/movie/dat-rung-phuong-nam", allow_relative=True, allow_site_paths=True),
            "/movie/dat-rung-phuong-nam",
        )
        self.assertEqual(
            _validate_safe_banner_url("/phimhay", allow_relative=True, allow_site_paths=True),
            "/phimhay",
        )

    def test_serializer_rejects_malicious_urls_on_all_url_fields(self):
        for field in (
            'image_url', 'custom_backdrop', 'custom_image_url', 'hero_backdrop_url',
            'title_logo_url', 'video_url', 'preview_video_url', 'teaser_url', 'cta_link',
        ):
            ser = HeroBannerItemSerializer(data={'title': 'Bad', field: 'javascript:alert(1)'})
            self.assertFalse(ser.is_valid(), f"{field} accepted javascript: URL")
            self.assertIn(field, ser.errors)

    def test_rbac_allows_non_staff_editor_blocks_normal_and_anon(self):
        detail_url = f"/api/admin-suite/hero-banners/{self.banner._id}/"
        # Anonymous -> 401
        self.assertEqual(self.client.get(detail_url).status_code, 401)
        # Normal user -> 403
        self.assertEqual(self.client.get(detail_url, **self.user_headers).status_code, 403)
        # Non-staff UserProfile.role='editor' -> 200 on Hero Banner AND Hero Preview
        self.assertEqual(self.client.get(detail_url, **self.editor_headers).status_code, 200)
        preview_url = f"/api/admin-suite/hero-preview/movie-sources/{self.movie._id}/"
        self.assertEqual(self.client.get(preview_url, **self.editor_headers).status_code, 200)

    def test_put_and_patch_sync_external_image_clears_stale_custom_image_and_syncs_video(self):
        detail_url = f"/api/admin-suite/hero-banners/{self.banner._id}/"
        new_ext_img = "https://cdn.example.com/brand-new-external-hero.webp?" + ("q=" + "z" * 600)
        new_teaser = "https://cdn.example.com/brand-new-teaser.mp4"

        # 1. PUT with external image_url + teaser_url + NFD text + cta_link
        resp = self.client.put(
            detail_url,
            {
                'title': _to_nfd('Đất Rừng Phương Nam 4K'),
                'subtitle': _to_nfd('Bản Chiếu Rạp Đặc Biệt'),
                'description': _to_nfd('Mô tả chi tiết chuẩn NFC từ Admin.'),
                'badge_text': _to_nfd('GHIM THỦ CÔNG'),
                'cta_link': '/movie/dat-rung-phuong-nam?watch=1',
                'image_url': new_ext_img,
                'teaser_url': new_teaser,
            },
            format='json',
            **self.editor_headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn('no-store', resp.headers.get('Cache-Control', ''))
        data = resp.json()

        # Verify DB & serializer fields synced 100%
        self.banner.refresh_from_db()
        self.assertEqual(self.banner.image_url, new_ext_img)
        self.assertEqual(self.banner.custom_backdrop, new_ext_img)
        self.assertEqual(self.banner.hero_backdrop_url, new_ext_img)
        self.assertEqual(self.banner.custom_image_url, "")  # Stale uploaded file cleared!
        self.assertEqual(self.banner.video_url, new_teaser)
        self.assertEqual(self.banner.preview_video_url, new_teaser)
        self.assertEqual(self.banner.cta_link, '/movie/dat-rung-phuong-nam?watch=1')
        self.assertTrue(unicodedata.is_normalized('NFC', self.banner.title))
        self.assertTrue(unicodedata.is_normalized('NFC', self.banner.subtitle))
        self.assertTrue(unicodedata.is_normalized('NFC', self.banner.description))

        # Verify resolved_* SSOT fields
        self.assertEqual(data['resolved_image_url'], new_ext_img)
        self.assertEqual(data['resolved_title'], 'Đất Rừng Phương Nam 4K')
        self.assertEqual(data['resolved_description'], 'Mô tả chi tiết chuẩn NFC từ Admin.')
        self.assertEqual(data['resolved_badge'], '')  # 'GHIM THỦ CÔNG' stripped!
        self.assertEqual(data['resolved_cta_link'], '/movie/dat-rung-phuong-nam?watch=1')
        self.assertEqual(data['resolved_video_url'], new_teaser)

        # 2. Public /api/hero-banners/ NEVER lets movie.hero_backdrop_url override banner image
        pub_resp = self.client.get('/api/hero-banners/')
        self.assertEqual(pub_resp.status_code, 200)
        pub_item = pub_resp.json()['items'][0]
        self.assertEqual(pub_item['resolved_image_url'], new_ext_img)
        self.assertEqual(pub_item['hero_backdrop_url'], new_ext_img)
        self.assertEqual(pub_item['image_url'], new_ext_img)
        self.assertEqual(pub_item['custom_backdrop'], new_ext_img)
        self.assertNotEqual(pub_item['hero_backdrop_url'], self.movie.hero_backdrop_url)

        # 3. Dashboard /api/movies/dashboard-curated/ hero cards match resolved_* 100%
        dash_resp = self.client.get('/api/movies/dashboard-curated/')
        self.assertEqual(dash_resp.status_code, 200)
        hero_card = dash_resp.json()['hero'][0]
        self.assertEqual(hero_card['resolved_image_url'], new_ext_img)
        self.assertEqual(hero_card['backdrop_url'], new_ext_img)
        self.assertEqual(hero_card['resolved_title'], 'Đất Rừng Phương Nam 4K')
        self.assertEqual(hero_card['resolved_description'], 'Mô tả chi tiết chuẩn NFC từ Admin.')
        self.assertEqual(hero_card['resolved_cta_link'], '/movie/dat-rung-phuong-nam?watch=1')
        self.assertEqual(hero_card['resolved_video_url'], new_teaser)

        # 4. PATCH clearing video_url="" clears BOTH video_url and preview_video_url
        clear_resp = self.client.patch(
            detail_url,
            {'video_url': ''},
            format='json',
            **self.editor_headers,
        )
        self.assertEqual(clear_resp.status_code, 200)
        self.banner.refresh_from_db()
        self.assertEqual(self.banner.video_url, '')
        self.assertEqual(self.banner.preview_video_url, '')
        self.assertEqual(clear_resp.json()['resolved_video_url'], '')

    def test_public_hero_never_overridden_by_movie_hero_backdrop_when_custom_image_set(self):
        # Banner has custom_image_url set, empty image_url/hero_backdrop_url, while movie has hero_backdrop_url
        HeroBannerItem.objects.filter(_id=self.banner._id).update(
            image_url='',
            hero_backdrop_url='',
            custom_backdrop='',
            custom_image_url='/media/hero_banners/admin_override.webp',
        )
        resp = self.client.get('/api/hero-banners/')
        self.assertEqual(resp.status_code, 200)
        item = resp.json()['items'][0]
        self.assertEqual(item['resolved_image_url'], '/media/hero_banners/admin_override.webp')
        self.assertEqual(item['hero_backdrop_url'], '/media/hero_banners/admin_override.webp')
        self.assertEqual(item['image_url'], '/media/hero_banners/admin_override.webp')
        self.assertEqual(item['custom_backdrop'], '/media/hero_banners/admin_override.webp')

    def test_auto_filled_items_include_resolved_fields_and_nfc(self):
        auto_movie = Movie.objects.create(
            name=_to_nfd("Bố Già 2021"),
            slug="bo-gia-2021",
            description=_to_nfd("Bộ phim gia đình xúc động."),
            backdrop_url="https://cdn.example.com/bogia.jpg",
            is_published=True,
            is_hero_eligible=True,
            hero_excluded=False,
            backdrop_sharpness=99.0,
        )
        settings_obj = HeroBannerSettings.get_settings()
        settings_obj.auto_fill_enabled = True
        settings_obj.max_hero_slides = 5
        settings_obj.save()

        resp = self.client.get('/api/hero-banners/')
        self.assertEqual(resp.status_code, 200)
        auto_items = [i for i in resp.json()['items'] if i.get('is_auto_filled')]
        self.assertTrue(any(i['movie_id'] == str(auto_movie._id) for i in auto_items))
        target = next(i for i in auto_items if i['movie_id'] == str(auto_movie._id))
        for key in (
            'resolved_image_url', 'image_url', 'resolved_title',
            'resolved_description', 'description', 'subtitle',
            'resolved_badge', 'resolved_cta_link', 'cta_link',
            'resolved_video_url', 'video_url',
        ):
            self.assertIn(key, target)
        self.assertTrue(unicodedata.is_normalized('NFC', target['resolved_title']))
        self.assertTrue(unicodedata.is_normalized('NFC', target['resolved_description']))
        self.assertEqual(target['resolved_cta_link'], '/movie/bo-gia-2021')

    @override_settings(
        FRONTEND_INTERNAL_URL='http://127.0.0.1:3000',
        INTERNAL_SYNC_SECRET='unit-test-secret-1234567890',
    )
    def test_invalidate_hero_calls_bump_once_and_triggers_nextjs_revalidate(self):
        threads_created = []

        class _InlineThread:
            def __init__(self, target, daemon=True, name=None):
                self._target = target
                self.daemon = daemon
                self.name = name
                threads_created.append(self)

            def start(self):
                self._target()

        with (
            patch('core.views.site_config_views.bump_site_config_version', return_value=999999) as mock_bump,
            patch('core.views.hero_banner_views.threading.Thread', side_effect=_InlineThread),
            patch('core.views.hero_banner_views.requests.post') as mock_post,
        ):
            ver = _invalidate_hero_and_bump_version()

        self.assertEqual(ver, 999999)
        self.assertEqual(mock_bump.call_count, 1, "bump_site_config_version must only be called ONCE")
        self.assertEqual(len(threads_created), 1)
        self.assertTrue(threads_created[0].daemon)
        mock_post.assert_called_once()
        call_args, call_kwargs = mock_post.call_args
        self.assertEqual(call_args[0], 'http://127.0.0.1:3000/api/revalidate')
        self.assertEqual(call_kwargs['timeout'], 1.5)
        self.assertIs(call_kwargs['allow_redirects'], False)
        self.assertEqual(
            call_kwargs['json'],
            {
                'secret': 'unit-test-secret-1234567890',
                'paths': ['/', '/phimhay'],
                'tags': ['hero-banners'],
            },
        )

    def test_url_length_cap_site_path_traversal_and_login_backdrop_validation(self):
        # >2048 chars rejected by _validate_safe_banner_url
        over_limit_url = "https://cdn.example.com/" + ("a" * 2040)
        with self.assertRaises(serializers.ValidationError):
            _validate_safe_banner_url(over_limit_url, allow_relative=True)

        # '..' blocked when allow_site_paths=True
        with self.assertRaises(serializers.ValidationError):
            _validate_safe_banner_url("/movie/../admin", allow_relative=True, allow_site_paths=True)

        # SiteAppearanceConfigSerializer validates login_backdrop_url
        cfg = SiteAppearanceConfig.get_solo()
        bad_ser = SiteAppearanceConfigSerializer(cfg, data={'login_backdrop_url': 'javascript:alert(1)'}, partial=True)
        self.assertFalse(bad_ser.is_valid())
        self.assertIn('login_backdrop_url', bad_ser.errors)

        ok_rel_ser = SiteAppearanceConfigSerializer(cfg, data={'login_backdrop_url': '/media/login/bg.webp'}, partial=True)
        self.assertTrue(ok_rel_ser.is_valid(), ok_rel_ser.errors)

        ok_https_ser = SiteAppearanceConfigSerializer(cfg, data={'login_backdrop_url': 'https://cdn.example.com/bg.webp'}, partial=True)
        self.assertTrue(ok_https_ser.is_valid(), ok_https_ser.errors)

    def test_subtitle_gracefully_truncates_over_500_chars_while_keeping_full_description(self):
        long_synopsis = _to_nfd("Nội dung phim dài ") * 60  # > 1000 chars
        detail_url = f"/api/admin-suite/hero-banners/{self.banner._id}/"
        resp = self.client.patch(
            detail_url,
            {
                'subtitle': long_synopsis,
                'description': long_synopsis,
            },
            format='json',
            **self.editor_headers,
        )
        self.assertEqual(resp.status_code, 200, resp.json())
        self.banner.refresh_from_db()
        self.assertEqual(len(self.banner.subtitle), 500)
        self.assertGreater(len(self.banner.description), 800)
        self.assertTrue(unicodedata.is_normalized('NFC', self.banner.subtitle))
        self.assertTrue(unicodedata.is_normalized('NFC', self.banner.description))

    def test_hero_banner_save_caps_2048_and_never_resurrects_cleared_fields_on_update_fields(self):
        # 1. Capping synced CharField fields to 2048 chars
        huge_url = "https://cdn.example.com/img?" + ("x" * 2500)
        huge_vid = "https://cdn.example.com/vid?" + ("y" * 2500)
        b = HeroBannerItem.objects.create(title="Huge", image_url=huge_url, video_url=huge_vid)
        b.refresh_from_db()
        self.assertEqual(len(b.custom_backdrop), 2048)
        self.assertEqual(len(b.hero_backdrop_url), 2048)
        self.assertEqual(len(b.preview_video_url), 2048)

        # 2. Explicitly clearing a field with update_fields MUST NOT resurrect it
        b.video_url = ""
        b.save(update_fields=['video_url'])
        b.refresh_from_db()
        self.assertEqual(b.video_url, "")
        self.assertEqual(b.preview_video_url, "")

        b.image_url = ""
        b.save(update_fields=['image_url'])
        b.refresh_from_db()
        self.assertEqual(b.image_url, "")
        self.assertEqual(b.custom_backdrop, "")
        self.assertEqual(b.hero_backdrop_url, "")

    def test_public_hero_banners_caches_and_invalidates_on_admin_write(self):
        cache.delete('public_hero_banners_v1')
        resp1 = self.client.get('/api/hero-banners/')
        self.assertEqual(resp1.status_code, 200)
        cached_payload = cache.get('public_hero_banners_v1')
        self.assertIsNotNone(cached_payload)
        self.assertEqual(cached_payload['items'][0]['id'], str(self.banner._id))

        # Admin write invalidates public_hero_banners_v1 immediately
        resp_upd = self.client.patch(
            f"/api/admin-suite/hero-banners/{self.banner._id}/",
            {'title': 'Tiêu Đề Đã Đổi'},
            format='json',
            **self.editor_headers,
        )
        self.assertEqual(resp_upd.status_code, 200)
        self.assertIsNone(cache.get('public_hero_banners_v1'))

        resp2 = self.client.get('/api/hero-banners/')
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.json()['items'][0]['resolved_title'], 'Tiêu Đề Đã Đổi')

    def test_pin_and_random_sharp_defensive_numeric_clamping(self):
        # random_sharp with invalid count / negative count does not crash
        resp_neg = self.client.post(
            '/api/admin-suite/hero-banners/',
            {'action': 'random_sharp', 'count': -3},
            format='json',
            **self.editor_headers,
        )
        self.assertEqual(resp_neg.status_code, 201)
        self.assertGreaterEqual(len(resp_neg.json()), 1)

        # pin-or-replace with out-of-range focal/scale & NaN string clamps cleanly
        resp_pin = self.client.post(
            '/api/admin-suite/hero-banners/pin-or-replace/',
            {
                'slot_id': f'auto-{self.movie._id}',
                'order': 'not-an-int',
                'image_focal_x': 999.0,
                'image_focal_y': 'NaN',
                'image_scale': 10.5,
            },
            format='json',
            **self.editor_headers,
        )
        self.assertEqual(resp_pin.status_code, 201)
        pinned_data = resp_pin.json()
        self.assertEqual(pinned_data['order'], 1)
        self.assertEqual(pinned_data['image_focal_x'], 100.0)
        self.assertEqual(pinned_data['image_focal_y'], 50.0)
        self.assertEqual(pinned_data['image_scale'], 2.2)

    def test_appearance_detail_hides_inactive_from_public_and_reorder_handles_invalid_items(self):
        inactive_banner = HeroBannerItem.objects.create(
            movie=self.movie,
            title="Draft Banner",
            is_active=False,
        )
        detail_url = f"/api/appearance/hero-banners/{inactive_banner._id}/"
        # Anonymous & normal user get 404 for inactive banner
        self.assertEqual(self.client.get(detail_url).status_code, 404)
        self.assertEqual(self.client.get(detail_url, **self.user_headers).status_code, 404)
        # Admin can still inspect inactive banner
        self.assertEqual(self.client.get(detail_url, **self.super_headers).status_code, 200)

        # Reorder safely ignores malformed UUIDs and non-int orders
        reorder_resp = self.client.post(
            '/api/appearance/hero-banners/reorder/',
            [
                {'id': 'not-a-uuid', 'order': 1},
                {'id': str(self.banner._id), 'order': 'bad-int'},
                {'id': str(self.banner._id), 'order': 7},
            ],
            format='json',
            **self.super_headers,
        )
        self.assertEqual(reorder_resp.status_code, 200)
        self.banner.refresh_from_db()
        self.assertEqual(self.banner.order, 7)

    def test_get_resolved_video_url_fallbacks_to_movie_preview_and_trailer(self):
        movie_with_preview = Movie.objects.create(
            name="Movie Preview Test",
            slug="movie-preview-test",
            trailer_url="https://cdn.example.com/movie_trailer.mp4",
            year=2026,
        )
        movie_with_preview.preview_video_url = "https://cdn.example.com/movie_preview.mp4"

        movie_with_trailer_only = Movie.objects.create(
            name="Movie Trailer Only Test",
            slug="movie-trailer-only-test",
            trailer_url="https://cdn.example.com/movie_trailer_only.mp4",
            year=2026,
        )
        movie_no_video = Movie.objects.create(
            name="Movie No Video Test",
            slug="movie-no-video-test",
            trailer_url="",
            year=2026,
        )

        # 1. Banner has its own video_url -> returns banner's video_url
        b1 = HeroBannerItem(movie=movie_with_preview, video_url="https://cdn.example.com/banner_vid.mp4", preview_video_url="")
        self.assertEqual(HeroBannerItemSerializer(b1).data['resolved_video_url'], "https://cdn.example.com/banner_vid.mp4")

        # 2. Banner has preview_video_url -> returns preview_video_url
        b2 = HeroBannerItem(movie=movie_with_preview, video_url="", preview_video_url="https://cdn.example.com/banner_prev.mp4")
        self.assertEqual(HeroBannerItemSerializer(b2).data['resolved_video_url'], "https://cdn.example.com/banner_prev.mp4")

        # 3. Banner has neither video -> fallbacks to movie.preview_video_url
        b3 = HeroBannerItem(movie=movie_with_preview, video_url="", preview_video_url="")
        self.assertEqual(HeroBannerItemSerializer(b3).data['resolved_video_url'], "https://cdn.example.com/movie_preview.mp4")

        # 4. Banner has neither and movie has no preview_video_url -> fallbacks to movie.trailer_url
        b4 = HeroBannerItem(movie=movie_with_trailer_only, video_url="", preview_video_url="")
        self.assertEqual(HeroBannerItemSerializer(b4).data['resolved_video_url'], "https://cdn.example.com/movie_trailer_only.mp4")

        # 5. Neither has video -> returns empty string
        b5 = HeroBannerItem(movie=movie_no_video, video_url="", preview_video_url="")
        self.assertEqual(HeroBannerItemSerializer(b5).data['resolved_video_url'], "")

        # 6. Banner without movie and without video -> returns empty string
        b6 = HeroBannerItem(movie=None, video_url="", preview_video_url="")
        self.assertEqual(HeroBannerItemSerializer(b6).data['resolved_video_url'], "")

    def test_sync_media_fields_bidirectional_exact(self):
        # Create with teaser_url
        ser_create = HeroBannerItemSerializer(data={
            'title': 'Test Teaser',
            'teaser_url': 'https://cdn.example.com/teaser.mp4',
            'preview_start': 0.0,
            'preview_end': 15.0,
        })
        self.assertTrue(ser_create.is_valid(), ser_create.errors)
        created_banner = ser_create.save()
        self.assertEqual(created_banner.video_url, 'https://cdn.example.com/teaser.mp4')
        self.assertEqual(created_banner.preview_video_url, 'https://cdn.example.com/teaser.mp4')

        # Update preview_video_url -> syncs to video_url
        ser_update1 = HeroBannerItemSerializer(created_banner, data={
            'preview_video_url': 'https://cdn.example.com/new_preview.mp4',
        }, partial=True)
        self.assertTrue(ser_update1.is_valid(), ser_update1.errors)
        updated1 = ser_update1.save()
        self.assertEqual(updated1.preview_video_url, 'https://cdn.example.com/new_preview.mp4')
        self.assertEqual(updated1.video_url, 'https://cdn.example.com/new_preview.mp4')

        # Update video_url -> syncs to preview_video_url
        ser_update2 = HeroBannerItemSerializer(created_banner, data={
            'video_url': 'https://cdn.example.com/new_video.mp4',
        }, partial=True)
        self.assertTrue(ser_update2.is_valid(), ser_update2.errors)
        updated2 = ser_update2.save()
        self.assertEqual(updated2.preview_video_url, 'https://cdn.example.com/new_video.mp4')
        self.assertEqual(updated2.video_url, 'https://cdn.example.com/new_video.mp4')

        # Clearing video_url to empty -> clears both fields
        ser_clear = HeroBannerItemSerializer(created_banner, data={
            'video_url': '',
        }, partial=True)
        self.assertTrue(ser_clear.is_valid(), ser_clear.errors)
        cleared = ser_clear.save()
        self.assertEqual(cleared.preview_video_url, '')
        self.assertEqual(cleared.video_url, '')

    def test_public_hero_payload_populates_video_fields_uniformly(self):
        from core.views.hero_banner_views import _build_public_hero_payload

        movie_with_vid = Movie.objects.create(
            name="Movie Uniform Test",
            slug="movie-uniform-test",
            trailer_url="https://cdn.example.com/uniform_movie.mp4",
            is_published=True,
            is_hero_eligible=True,
            hero_excluded=False,
            backdrop_sharpness=95.0,
            year=2026,
        )
        HeroBannerItem.objects.create(
            movie=movie_with_vid,
            title="Uniform Banner",
            video_url="https://cdn.example.com/uniform_banner.mp4",
            preview_video_url="https://cdn.example.com/uniform_banner.mp4",
            order=1,
            is_active=True,
        )

        settings_obj = HeroBannerSettings.get_settings()
        settings_obj.auto_fill_enabled = True
        settings_obj.max_hero_slides = 3
        settings_obj.save()

        payload = _build_public_hero_payload()
        self.assertIn('items', payload)
        self.assertGreaterEqual(len(payload['items']), 1)

        for item in payload['items']:
            vid = item.get('video_url', '')
            prev_vid = item.get('preview_video_url', '')
            res_vid = item.get('resolved_video_url', '')
            self.assertEqual(vid, prev_vid, f"Item {item.get('title')} video_url != preview_video_url")
            self.assertEqual(prev_vid, res_vid, f"Item {item.get('title')} preview_video_url != resolved_video_url")

    def test_normalize_vietnamese_nfc_command_multi_chunk_pk_slicing(self):
        # Verify PK keyset chunking handles multiple slices cleanly when BATCH_SIZE=2
        movies = [
            Movie.objects.create(name=f"Placeholder {i}", slug=f"chunk-movie-{i}", year=2025)
            for i in range(5)
        ]
        for idx, m in enumerate(movies):
            Movie.objects.filter(_id=m._id).update(name=_to_nfd(f"Phim Độc Quyền {idx}"))

        out = io.StringIO()
        with patch('core.management.commands.normalize_vietnamese_nfc.BATCH_SIZE', 2):
            call_command('normalize_vietnamese_nfc', stdout=out)

        self.assertIn('[VERIFIED]', out.getvalue())
        for m in movies:
            m.refresh_from_db()
            self.assertTrue(unicodedata.is_normalized('NFC', m.name))
