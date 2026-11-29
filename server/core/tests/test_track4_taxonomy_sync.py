import json
from unittest import mock
from django.core.management import call_command
from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.test import APITestCase

from core.cache_keys import invalidate_taxonomy_caches, GLOBAL_TAXONOMY_KEY
from core.models import Category, ServerNode
from core.models.taxonomy import Category as TaxonomyCategory
from django.core.cache import cache


class Track4TaxonomySyncTests(APITestCase):
    def setUp(self):
        Category.objects.all().delete()
        invalidate_taxonomy_caches()

        self.admin = User.objects.create_superuser(
            username='admin_track4',
            email='admin@track4.com',
            password='Password123!',
        )
        self.editor = User.objects.create_user(
            username='editor_track4',
            email='editor@track4.com',
            password='Password123!',
            is_staff=True,
        )

        ServerNode.objects.update_or_create(
            code='server-1',
            defaults={
                'name': 'KKPhim Primary',
                'adapter_type': 'kkphim_v3',
                'base_url': 'https://phimapi.com',
                'is_active': True,
                'priority': 1,
            },
        )

    def test_taxonomy_model_reexport(self):
        """Verify Category is cleanly accessible from core.models.taxonomy."""
        self.assertIs(Category, TaxonomyCategory)

    def test_sync_kkphim_taxonomy_command_dry_run(self):
        """Verify dry-run mode fetches items without touching the database."""
        mock_items = [
            {'name': 'Hành Động', 'slug': 'hanh-dong'},
            {'name': 'Cổ Trang', 'slug': 'co-trang'},
            {'name': 'Tình Cảm', 'slug': 'tinh-cam'},
        ]
        with mock.patch('core.management.commands.sync_kkphim_taxonomy.Command._fetch_items_from_urls', return_value=mock_items):
            call_command('sync_kkphim_taxonomy', dry_run=True)

        self.assertEqual(Category.objects.count(), 0)

    def test_sync_kkphim_taxonomy_command_execution_and_ordering(self):
        """Verify management command creates records and sets order."""
        mock_items = [
            {'name': 'Hành Động', 'slug': 'hanh-dong'},
            {'name': 'Cổ Trang', 'slug': 'co-trang'},
            {'name': 'Tình Cảm', 'slug': 'tinh-cam'},
        ]
        with mock.patch('core.management.commands.sync_kkphim_taxonomy.Command._fetch_items_from_urls', return_value=mock_items):
            call_command('sync_kkphim_taxonomy')

        self.assertEqual(Category.objects.filter(kind='genre').count(), 3)
        hanhdong = Category.objects.get(slug='hanh-dong')
        self.assertEqual(hanhdong.name, 'Hành Động')
        self.assertTrue(hanhdong.is_active)
        self.assertEqual(hanhdong.order, 1)

        cotrang = Category.objects.get(slug='co-trang')
        self.assertEqual(cotrang.order, 2)

    def test_admin_cms_edit_category_title_and_order_reflects_in_taxonomy(self):
        """Admin CMS updates category title & order, and /api/movies/taxonomy/ returns it accurately."""
        cat = Category.objects.create(name='Hành Động', slug='hanh-dong', kind='genre', order=10, is_active=True)
        Category.objects.create(name='Kinh Dị', slug='kinh-di', kind='genre', order=20, is_active=True)

        # Before edit: order is 10, 20
        resp1 = self.client.get('/api/movies/taxonomy/?fresh=1')
        self.assertEqual(resp1.status_code, status.HTTP_200_OK)
        slugs1 = [g['slug'] for g in resp1.json()['genres']]
        self.assertEqual(slugs1[:2], ['hanh-dong', 'kinh-di'])

        # Admin edits title to 'Hành Động & Phiêu Lưu' and order to 30 (moving it after 'kinh-di')
        self.client.force_authenticate(user=self.admin)
        update_resp = self.client.put(
            f'/api/admin-suite/categories/{cat._id}/',
            {
                'name': 'Hành Động & Phiêu Lưu',
                'order': 30,
                'is_active': True,
                'kind': 'genre',
            },
            format='json',
        )
        self.assertEqual(update_resp.status_code, status.HTTP_200_OK)

        # Public taxonomy endpoint must reflect updated title and new order
        self.client.force_authenticate(user=None)
        resp2 = self.client.get('/api/movies/taxonomy/?fresh=1')
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        genres2 = resp2.json()['genres']
        self.assertEqual(genres2[0]['slug'], 'kinh-di')
        self.assertEqual(genres2[1]['slug'], 'hanh-dong')
        self.assertEqual(genres2[1]['label'], 'Hành Động & Phiêu Lưu')

    def test_taxonomy_endpoint_returns_kkphim_genres_ordered(self):
        """Ensure /api/movies/taxonomy/ returns categories ordered by order then name."""
        Category.objects.create(name='Z Thể Thao', slug='the-thao', kind='genre', order=2, is_active=True)
        Category.objects.create(name='A Bí Ẩn', slug='bi-an', kind='genre', order=1, is_active=True)
        Category.objects.create(name='B Cổ Trang', slug='co-trang', kind='genre', order=1, is_active=True)

        resp = self.client.get('/api/movies/taxonomy/?fresh=1')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        slugs = [g['slug'] for g in data['genres']]
        # order=1 sorted by name: 'A Bí Ẩn' -> 'bi-an', 'B Cổ Trang' -> 'co-trang', then order=2: 'the-thao'
        self.assertEqual(slugs, ['bi-an', 'co-trang', 'the-thao'])
