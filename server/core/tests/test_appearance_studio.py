import json
import uuid
from unittest.mock import patch, MagicMock
from django.test import TestCase
from django.contrib.auth.models import User
from rest_framework.test import APIClient
from rest_framework import serializers

from core.models import (
    Movie,
    Bookmark,
    Review,
    SiteAppearanceConfig,
    HeroBannerItem,
    SpotlightConfig,
    CommunitySectionConfig,
    SITE_THEME_PRESETS,
)
from core.serializers import (
    SiteAppearanceConfigSerializer,
    HeroBannerItemSerializer,
    SpotlightConfigSerializer,
)


class AppearanceStudioTestCase(TestCase):
    """
    Bộ kiểm thử toàn diện cho Single Design System & Appearance Studio
    Bao phủ Models, Serializers, API Endpoints, Video Trimming & Stream CORS Proxy.
    """

    def setUp(self):
        self.client = APIClient()

        # Người dùng thường
        self.normal_user = User.objects.create_user(
            username='viewer',
            email='viewer@meophim.vip',
            password='Password123!'
        )

        # Quản trị viên
        self.admin_user = User.objects.create_superuser(
            username='admin_boss',
            email='admin@meophim.vip',
            password='AdminPassword123!'
        )

        # Phim mẫu
        self.movie = Movie.objects.create(
            name='Dune: Part Two',
            slug='dune-part-two',
            origin_name='Dune: Hành Tinh Cát 2',
            year=2024,
            genres='Khoa Học Viễn Tưởng, Hành Động',
            country='Âu Mỹ',
            poster_url='https://example.com/dune_poster.jpg',
            backdrop_url='https://example.com/dune_backdrop.jpg',
            is_published=True,
            view_total=1500,
        )

        self.movie2 = Movie.objects.create(
            name='Oppenheimer',
            slug='oppenheimer-2023',
            origin_name='Oppenheimer',
            year=2023,
            genres='Tiểu Sử, Lịch Sử, Hành Động',
            country='Âu Mỹ',
            poster_url='https://example.com/opp_poster.jpg',
            backdrop_url='https://example.com/opp_backdrop.jpg',
            is_published=True,
            view_total=2300,
        )

        # Bookmark mẫu
        Bookmark.objects.create(user=self.normal_user, movie=self.movie)
        Bookmark.objects.create(user=self.admin_user, movie=self.movie)
        Bookmark.objects.create(user=self.normal_user, movie=self.movie2)

        # Đánh giá mẫu
        self.spam_user = User.objects.create_user(
            username='spammer_guy',
            email='spammer@fake.com',
            password='Password123!'
        )

        self.review1 = Review.objects.create(
            movie=self.movie,
            user=self.normal_user,
            name='Minh Trí',
            rating=5,
            comment='Phim quá đỉnh cao hình ảnh và âm thanh!',
            is_hidden=False,
            is_flagged=False,
        )
        self.review_spam = Review.objects.create(
            movie=self.movie,
            user=self.spam_user,
            name='Spammer',
            rating=1,
            comment='Xem cờ bạc cá cược tại website lừa đảo!',
            is_hidden=False,
            is_flagged=False,
        )

    # --------------------------------------------------------------------------
    # 1. Models & Singleton Helpers
    # --------------------------------------------------------------------------
    def test_site_appearance_config_model(self):
        cfg = SiteAppearanceConfig.get_solo()
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.theme_preset, 'midnight_slate')
        self.assertEqual(cfg.accent, '#ff5e1a')
        self.assertEqual(cfg.login_mode, 'custom_backdrop')
        self.assertEqual(cfg.login_overlay_darkness, 0.65)
        self.assertTrue(cfg.is_active)

    def test_spotlight_config_model(self):
        spotlight = SpotlightConfig.get_solo()
        self.assertIsNotNone(spotlight)
        self.assertEqual(spotlight.section_title, 'Tiêu Điểm Điện Ảnh')
        self.assertEqual(spotlight.mode, 'manual_curated')

    def test_community_section_config_model(self):
        comm = CommunitySectionConfig.get_solo()
        self.assertIsNotNone(comm)
        self.assertTrue(comm.is_enabled)
        self.assertEqual(comm.time_range, '7d')

    def test_hero_banner_item_model(self):
        banner = HeroBannerItem.objects.create(
            movie=self.movie,
            title='Dune Part Two - IMAX 4K',
            custom_backdrop='https://example.com/custom_dune.jpg',
            crop_transform={'scale': 1.05, 'offsetX': 0, 'offsetY': -10, 'aspectRatio': '21/9'},
            preview_video_url='https://example.com/dune_preview.mp4',
            preview_start=5.0,
            preview_end=25.0,
            order=1,
            is_active=True,
        )
        self.assertEqual(banner.title, 'Dune Part Two - IMAX 4K')
        self.assertEqual(banner.movie, self.movie)
        self.assertEqual(banner.crop_transform['aspectRatio'], '21/9')

    # --------------------------------------------------------------------------
    # 2. Serializers Validation
    # --------------------------------------------------------------------------
    def test_site_appearance_serializer_darkness_validation(self):
        cfg = SiteAppearanceConfig.get_solo()
        # Darkness < 0.40 should fail
        ser = SiteAppearanceConfigSerializer(cfg, data={'login_overlay_darkness': 0.20}, partial=True)
        self.assertFalse(ser.is_valid())
        self.assertIn('login_overlay_darkness', ser.errors)

        # Darkness > 0.85 should fail
        ser = SiteAppearanceConfigSerializer(cfg, data={'login_overlay_darkness': 0.95}, partial=True)
        self.assertFalse(ser.is_valid())
        self.assertIn('login_overlay_darkness', ser.errors)

        # Darkness in [0.40, 0.85] passes
        ser = SiteAppearanceConfigSerializer(cfg, data={'login_overlay_darkness': 0.72}, partial=True)
        self.assertTrue(ser.is_valid())

    def test_site_appearance_serializer_preset_validation(self):
        cfg = SiteAppearanceConfig.get_solo()
        ser = SiteAppearanceConfigSerializer(cfg, data={'theme_preset': 'invalid_preset'}, partial=True)
        self.assertFalse(ser.is_valid())
        self.assertIn('theme_preset', ser.errors)

        ser = SiteAppearanceConfigSerializer(cfg, data={'theme_preset': 'obsidian_cinema'}, partial=True)
        self.assertTrue(ser.is_valid())

    def test_hero_banner_serializer_preview_validation(self):
        # End <= Start should fail
        data = {
            'title': 'Test Banner',
            'preview_start': 20.0,
            'preview_end': 10.0,
        }
        ser = HeroBannerItemSerializer(data=data)
        self.assertFalse(ser.is_valid())
        self.assertIn('preview_end', ser.errors)

        # Negative start should fail
        data2 = {
            'title': 'Test Banner',
            'preview_start': -5.0,
            'preview_end': 10.0,
        }
        ser2 = HeroBannerItemSerializer(data=data2)
        self.assertFalse(ser2.is_valid())
        self.assertIn('preview_start', ser2.errors)

    # --------------------------------------------------------------------------
    # 3. GET & PUT /api/appearance/config/
    # --------------------------------------------------------------------------
    def test_get_appearance_config_public(self):
        response = self.client.get('/api/appearance/config/')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn('theme', data)
        self.assertIn('presets', data)
        self.assertIn('hero_banners', data)
        self.assertIn('spotlight', data)
        self.assertIn('community', data)
        self.assertIn('community_stats', data)
        self.assertEqual(data['theme']['theme_preset'], 'midnight_slate')
        self.assertIn('obsidian_cinema', data['presets'])

    def test_put_appearance_config_permission_denied_for_anonymous_and_user(self):
        payload = {'theme_preset': 'deep_indigo', 'accent': '#6366f1'}
        # Anonymous
        resp1 = self.client.put('/api/appearance/config/', payload, format='json')
        self.assertEqual(resp1.status_code, 403)

        # Normal User
        self.client.force_authenticate(user=self.normal_user)
        resp2 = self.client.put('/api/appearance/config/', payload, format='json')
        self.assertEqual(resp2.status_code, 403)

    def test_put_appearance_config_success_for_admin(self):
        self.client.force_authenticate(user=self.admin_user)
        payload = {
            'theme_preset': 'obsidian_cinema',
            'login_mode': 'poster_wall',
            'login_overlay_darkness': 0.75,
            'spotlight': {
                'section_title': 'Tuyển Tập Oppenheimer & Dune',
                'mode': 'manual_curated',
                'movie_ids': [str(self.movie._id), str(self.movie2._id)],
            },
            'community': {
                'is_enabled': True,
                'time_range': '30d',
                'filtered_keywords': ['cờ bạc', 'cá cược'],
            }
        }
        response = self.client.put('/api/appearance/config/', payload, format='json')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['theme']['theme_preset'], 'obsidian_cinema')
        self.assertEqual(data['theme']['login_mode'], 'poster_wall')
        self.assertEqual(data['spotlight']['section_title'], 'Tuyển Tập Oppenheimer & Dune')

        # Verify DB state
        cfg = SiteAppearanceConfig.get_solo()
        self.assertEqual(cfg.theme_preset, 'obsidian_cinema')
        self.assertEqual(cfg.login_mode, 'poster_wall')
        self.assertEqual(cfg.login_overlay_darkness, 0.75)

    # --------------------------------------------------------------------------
    # 4. Hero Banner CRUD Endpoints
    # --------------------------------------------------------------------------
    def test_hero_banner_crud(self):
        # 1. Anonymous create fails
        create_payload = {
            'title': 'Banner 1',
            'movie_id': str(self.movie._id),
            'custom_backdrop': 'https://example.com/banner.jpg',
            'preview_start': 0.0,
            'preview_end': 15.0,
            'order': 1,
            'is_active': True,
        }
        res_fail = self.client.post('/api/appearance/hero-banners/', create_payload, format='json')
        self.assertEqual(res_fail.status_code, 403)

        # 2. Admin creates banner
        self.client.force_authenticate(user=self.admin_user)
        res_create = self.client.post('/api/appearance/hero-banners/', create_payload, format='json')
        self.assertEqual(res_create.status_code, 201)
        created_data = res_create.json()
        banner_id = created_data['id']
        self.assertEqual(created_data['title'], 'Banner 1')
        self.assertIsNotNone(created_data['movie'])
        self.assertEqual(created_data['movie']['slug'], 'dune-part-two')

        # 3. GET list
        res_list = self.client.get('/api/appearance/hero-banners/')
        self.assertEqual(res_list.status_code, 200)
        self.assertTrue(len(res_list.json()) >= 1)

        # 4. PUT update
        update_payload = {'title': 'Banner 1 Updated', 'order': 5}
        res_update = self.client.patch(f'/api/appearance/hero-banners/{banner_id}/', update_payload, format='json')
        self.assertEqual(res_update.status_code, 200)
        self.assertEqual(res_update.json()['title'], 'Banner 1 Updated')
        self.assertEqual(res_update.json()['order'], 5)

        # 5. Reorder
        reorder_payload = [{'id': banner_id, 'order': 10}]
        res_reorder = self.client.post('/api/appearance/hero-banners/reorder/', reorder_payload, format='json')
        self.assertEqual(res_reorder.status_code, 200)
        b_refreshed = HeroBannerItem.objects.get(_id=banner_id)
        self.assertEqual(b_refreshed.order, 10)

        # 6. DELETE
        res_del = self.client.delete(f'/api/appearance/hero-banners/{banner_id}/')
        self.assertEqual(res_del.status_code, 200)
        self.assertTrue(res_del.json().get('success'))
        self.assertFalse(HeroBannerItem.objects.filter(_id=banner_id).exists())

    # --------------------------------------------------------------------------
    # 5. Community Ranking Endpoint
    # --------------------------------------------------------------------------
    def test_community_ranking_endpoint(self):
        comm_cfg = CommunitySectionConfig.get_solo()
        comm_cfg.filtered_keywords = ['cờ bạc', 'lừa đảo']
        comm_cfg.pinned_review_ids = [str(self.review1._id)]
        comm_cfg.save()

        response = self.client.get('/api/appearance/community-ranking/?time_range=7d&fresh=1')
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertIn('top_bookmarked', data)
        self.assertIn('trending_genres', data)
        self.assertIn('recent_reviews', data)

        # Top bookmarked should contain our movies
        top_books = data['top_bookmarked']
        self.assertTrue(len(top_books) >= 1)
        # Check bookmark count annotation
        self.assertIn('bookmark_count', top_books[0])

        # Spam review with 'cờ bạc' should be filtered out
        review_comments = [r['comment'] for r in data['recent_reviews']]
        self.assertIn('Phim quá đỉnh cao hình ảnh và âm thanh!', review_comments)
        for c in review_comments:
            self.assertNotIn('cờ bạc', c)

        # Pinned review should have is_pinned=True
        pinned = [r for r in data['recent_reviews'] if r.get('is_pinned')]
        self.assertTrue(len(pinned) >= 1)
        self.assertEqual(pinned[0]['id'], str(self.review1._id))

    # --------------------------------------------------------------------------
    # 6. Trim Video Preview Endpoint Removed (Deprecated)
    # --------------------------------------------------------------------------
    def test_trim_video_endpoint_removed(self):
        """Xác nhận endpoint trim-video đã bị loại bỏ hoàn toàn (404 Not Found khi authenticated)."""
        self.client.force_authenticate(user=self.admin_user)
        res = self.client.post('/api/appearance/trim-video/', {'start': 0, 'duration': 15})
        self.assertEqual(res.status_code, 404)

    # --------------------------------------------------------------------------
    # 7. Safe CORS Stream Proxy Endpoint
    # --------------------------------------------------------------------------
    def test_stream_proxy_options_cors(self):
        res = self.client.options('/api/stream/proxy/')
        self.assertEqual(res.status_code, 204)
        self.assertEqual(res.headers.get('Access-Control-Allow-Origin'), '*')
        self.assertIn('GET', res.headers.get('Access-Control-Allow-Methods', ''))

    def test_stream_proxy_blocked_local_and_ssrf(self):
        # 127.0.0.1 blocked
        res1 = self.client.get('/api/stream/proxy/?url=http://127.0.0.1:8000/secret.ts')
        self.assertEqual(res1.status_code, 403)

        # 169.254.169.254 metadata blocked
        res2 = self.client.get('/api/stream/proxy/?url=http://169.254.169.254/metadata')
        self.assertEqual(res2.status_code, 403)

        # localhost blocked
        res3 = self.client.get('/api/stream/proxy/?url=http://localhost/secret.m3u8')
        self.assertEqual(res3.status_code, 403)

        # Also via /api/streams/proxy/
        res4 = self.client.get('/api/streams/proxy/?url=http://127.0.0.1:8000/test.m3u8')
        self.assertEqual(res4.status_code, 403)
