from __future__ import annotations

import socket
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from core.models import Category, Movie, ServerNode, SystemSetting
from core.providers import KKPhimV3Adapter, OPhimV1Adapter
from core.serializers import (
    DEFAULT_SERVER_NODES_SEED,
    MovieCardSerializer,
    _get_primary_image_orientation_mode,
)
from core.services.cdn_rewriter import clear_cdn_settings_cache
from core.services.kkphim_sync_service import sync_movie_payload
from core.views.movie_views import RAW_GENRE_LOOKUP, SORT_ALLOWLIST


def _mock_public_dns(*args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('104.21.10.20', 443))]


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def close(self):
        pass


class WorkstreamARatiosAndFilterTests(APITestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    # ------------------------------------------------------------------
    # 1. Poster Orientation & MovieCardSerializer
    # ------------------------------------------------------------------
    def test_kkphim_and_seed_default_orientation_are_standard(self):
        self.assertEqual(KKPhimV3Adapter.default_image_orientation, 'standard')
        self.assertEqual(DEFAULT_SERVER_NODES_SEED[0]['image_orientation_mode'], 'standard')

        ServerNode.objects.all().delete()
        cache.clear()
        self.assertEqual(_get_primary_image_orientation_mode(), 'standard')

        # Auto mode on KKPhim server-1 resolves to 'standard'
        ServerNode.objects.update_or_create(
            code='server-1',
            defaults={
                'name': 'Server 1',
                'adapter_type': 'kkphim_v3',
                'base_url': 'https://phimapi.com',
                'image_orientation_mode': 'auto',
                'is_primary_metadata': True,
                'is_active': True,
                'priority': 1,
            },
        )
        cache.clear()
        self.assertEqual(_get_primary_image_orientation_mode(), 'standard')

    def test_ophim_standard_orientation_swaps_native_and_respects_explicit_path_hints(self):
        node = ServerNode.objects.create(
            name='OPhim Node',
            code='ophim-test',
            adapter_type='ophim_v1',
            base_url='https://ophim1.com',
            image_orientation_mode='standard',
            is_active=True,
        )
        adapter = OPhimV1Adapter()

        # Case A: Standard OPhim payload where thumb_url is 2:3 portrait and poster_url is 16:9 landscape
        native_payload = {
            'status': True,
            'pathImage': 'https://img.ophim.live/uploads/movies/',
            'movie': {
                '_id': 'op-1',
                'name': 'OPhim Movie',
                'slug': 'ophim-movie',
                'type': 'single',
                'poster_url': 'ophim-movie-poster.jpg',
                'thumb_url': 'ophim-movie-thumb.jpg',
            },
            'episodes': [],
        }
        fake_session = mock.Mock()
        fake_session.get = mock.Mock(return_value=_FakeResponse(native_payload))
        with mock.patch('core.services.security.socket.getaddrinfo', side_effect=_mock_public_dns):
            movie, _ = adapter.fetch_movie_detail(node, 'ophim-movie', session=fake_session)

        self.assertEqual(movie.poster_url, 'https://img.ophim.live/uploads/movies/ophim-movie-thumb.jpg')
        self.assertEqual(movie.thumb_url, 'https://img.ophim.live/uploads/movies/ophim-movie-poster.jpg')
        self.assertEqual(movie.backdrop_url, 'https://img.ophim.live/uploads/movies/ophim-movie-poster.jpg')

        # Case B: Explicit '/poster' or '/thumb' filename hint is respected
        hint_payload = {
            'status': True,
            'pathImage': 'https://img.ophim.live/uploads/movies/',
            'movie': {
                '_id': 'op-2',
                'name': 'OPhim Explicit Hint',
                'slug': 'ophim-explicit-hint',
                'type': 'single',
                'poster_url': 'https://img.ophim.live/uploads/movies/123/poster.jpg',
                'thumb_url': 'https://img.ophim.live/uploads/movies/123/thumb.jpg',
            },
            'episodes': [],
        }
        fake_session.get = mock.Mock(return_value=_FakeResponse(hint_payload))
        with mock.patch('core.services.security.socket.getaddrinfo', side_effect=_mock_public_dns):
            hint_movie, _ = adapter.fetch_movie_detail(node, 'ophim-explicit-hint', session=fake_session)

        self.assertEqual(hint_movie.poster_url, 'https://img.ophim.live/uploads/movies/123/poster.jpg')
        self.assertEqual(hint_movie.thumb_url, 'https://img.ophim.live/uploads/movies/123/thumb.jpg')
        self.assertEqual(hint_movie.backdrop_url, 'https://img.ophim.live/uploads/movies/123/thumb.jpg')

    def test_movie_card_serializer_exposes_and_normalizes_hero_and_card_backdrops(self):
        SystemSetting.objects.update_or_create(
            key='cdn_base_url',
            defaults={'value': 'https://cdn.meophim.vip'},
        )
        SystemSetting.objects.update_or_create(
            key='cdn_proxy_images',
            defaults={'value': 'true'},
        )
        clear_cdn_settings_cache()
        movie = Movie.objects.create(
            name='Card Backdrop Test',
            slug='card-backdrop-test',
            poster_url='https://phimimg.com/uploads/p.webp',
            thumb_url='https://phimimg.com/uploads/t.webp',
            backdrop_url='https://phimimg.com/uploads/b.webp',
            hero_backdrop_url='https://image.tmdb.org/t/p/original/hero.jpg',
            card_backdrop_url='https://image.tmdb.org/t/p/w780/card.jpg',
            is_published=True,
        )
        data = MovieCardSerializer(movie).data
        self.assertIn('hero_backdrop_url', data)
        self.assertIn('card_backdrop_url', data)
        self.assertTrue(data['poster_url'].startswith('https://cdn.meophim.vip'))
        self.assertTrue(data['hero_backdrop_url'].startswith('https://cdn.meophim.vip'))
        self.assertTrue(data['card_backdrop_url'].startswith('https://cdn.meophim.vip'))
        clear_cdn_settings_cache()

    # ------------------------------------------------------------------
    # 2. Filter Type Isolation, Sort Determinism & False Positives
    # ------------------------------------------------------------------
    def test_filter_type_isolation_excludes_hoathinh_and_tvshows_from_series(self):
        Movie.objects.create(name='Single 1', slug='single-1', type='single', isMovie=True, is_published=True)
        Movie.objects.create(name='Series 1', slug='series-1', type='series', isMovie=False, is_published=True)
        Movie.objects.create(
            name='Anime 1', slug='anime-1', type='hoathinh', isMovie=False,
            genres='Hoạt Hình', is_published=True,
        )
        Movie.objects.create(name='TV Show 1', slug='tvshow-1', type='tvshows', isMovie=False, is_published=True)

        res_series = self.client.get('/api/movies/filter/?type=phim-bo')
        self.assertEqual(res_series.status_code, status.HTTP_200_OK)
        series_slugs = {m['slug'] for m in res_series.json()['movies']}
        self.assertEqual(series_slugs, {'series-1'})

        res_single = self.client.get('/api/movies/filter/?type=phim-le')
        self.assertEqual(res_single.status_code, status.HTTP_200_OK)
        single_slugs = {m['slug'] for m in res_single.json()['movies']}
        self.assertEqual(single_slugs, {'single-1'})

        res_hh = self.client.get('/api/movies/filter/?type=hoathinh')
        self.assertEqual(res_hh.status_code, status.HTTP_200_OK)
        self.assertEqual({m['slug'] for m in res_hh.json()['movies']}, {'anime-1'})

        res_tv = self.client.get('/api/movies/filter/?type=tvshows')
        self.assertEqual(res_tv.status_code, status.HTTP_200_OK)
        self.assertEqual({m['slug'] for m in res_tv.json()['movies']}, {'tvshow-1'})

    def test_sort_allowlist_tie_breaker_and_no_page_drift(self):
        for key, ordering in SORT_ALLOWLIST.items():
            self.assertEqual(ordering[-1], '-_id', f"Sort '{key}' must end with '-_id'")

        now = timezone.now()
        # Create 30 movies with identical timestamps except source_modified_at on some
        for i in range(30):
            Movie.objects.create(
                name=f'Movie {i:02d}',
                slug=f'movie-sort-{i:02d}',
                year=2025,
                source_modified_at=(now - timedelta(minutes=i)) if i < 15 else None,
                is_published=True,
            )

        p1 = self.client.get('/api/movies/filter/?sort=latest&page=1&limit=12').json()
        p2 = self.client.get('/api/movies/filter/?sort=latest&page=2&limit=12').json()
        p3 = self.client.get('/api/movies/filter/?sort=latest&page=3&limit=12').json()

        self.assertEqual(len(p1['movies']), 12)
        self.assertEqual(len(p2['movies']), 12)
        self.assertEqual(len(p3['movies']), 6)

        all_slugs = [m['slug'] for p in (p1, p2, p3) for m in p['movies']]
        self.assertEqual(len(all_slugs), 30)
        self.assertEqual(len(set(all_slugs)), 30)
        # First movie has most recent source_modified_at
        self.assertEqual(p1['movies'][0]['slug'], 'movie-sort-00')

    def test_genre_and_country_false_positives_eliminated(self):
        self.assertNotIn('Hành Động', RAW_GENRE_LOOKUP['sieu-anh-hung'])
        self.assertNotIn('Viễn Tưởng', RAW_GENRE_LOOKUP['sieu-anh-hung'])
        self.assertNotIn('Kinh Dị', RAW_GENRE_LOOKUP['giat-gan'])
        self.assertNotIn('Bí Ẩn', RAW_GENRE_LOOKUP['giat-gan'])
        self.assertNotIn('Crime', RAW_GENRE_LOOKUP['bi-an'])

        Movie.objects.create(name='Action SciFi', slug='action-scifi', genres='Hành Động, Viễn Tưởng', country='Russia', is_published=True)
        Movie.objects.create(name='Horror Mystery', slug='horror-mystery', genres='Kinh Dị, Bí Ẩn', country='Australia', is_published=True)
        Movie.objects.create(name='Crime Film', slug='crime-film', genres='Hình Sự, Crime', country='Austria', is_published=True)
        Movie.objects.create(name='Singapore Film', slug='sg-film', genres='Tâm Lý', country='Singapore', is_published=True)
        Movie.objects.create(name='Ukraine Film', slug='ua-film', genres='Tâm Lý', country='Ukraina', is_published=True)
        Movie.objects.create(name='US Kenya Film', slug='us-kenya', genres='Tài Liệu', country='Mỹ, Kenya', is_published=True)
        Movie.objects.create(name='Pure US Code', slug='pure-us', genres='Hành Động', country='US', is_published=True)
        Movie.objects.create(name='Au My Film', slug='au-my-film', genres='Siêu Anh Hùng', country='Âu Mỹ', is_published=True)
        Movie.objects.create(name='Nga Film', slug='nga-film', genres='Giật Gân', country='Nga', is_published=True)

        # Genre false-positive checks
        self.assertEqual(
            {m['slug'] for m in self.client.get('/api/movies/filter/?genre=sieu-anh-hung').json()['movies']},
            {'au-my-film'},
        )
        self.assertEqual(
            {m['slug'] for m in self.client.get('/api/movies/filter/?genre=giat-gan').json()['movies']},
            {'nga-film'},
        )
        self.assertEqual(
            {m['slug'] for m in self.client.get('/api/movies/filter/?genre=bi-an').json()['movies']},
            {'horror-mystery'},
        )

        # Country boundary-safe checks ('US' must NEVER match Russia/Australia/Austria)
        au_my_slugs = {m['slug'] for m in self.client.get('/api/movies/filter/?country=au-my').json()['movies']}
        self.assertEqual(au_my_slugs, {'us-kenya', 'pure-us', 'au-my-film'})

        # 'Nga' matches 'Nga' and 'Russia', and must NEVER match 'Singapore'
        nga_slugs = {m['slug'] for m in self.client.get('/api/movies/filter/?country=nga').json()['movies']}
        self.assertEqual(nga_slugs, {'nga-film', 'action-scifi'})

        # 'anh' ('UK') must NEVER match 'Ukraina'
        anh_slugs = {m['slug'] for m in self.client.get('/api/movies/filter/?country=anh').json()['movies']}
        self.assertEqual(anh_slugs, set())

    def test_pagination_defaults_to_24_clamps_limit_and_clamps_empty_page(self):
        for i in range(30):
            Movie.objects.create(name=f'Page Item {i}', slug=f'page-item-{i:02d}', is_published=True)

        default_resp = self.client.get('/api/movies/filter/').json()
        self.assertEqual(len(default_resp['movies']), 24)
        self.assertEqual(default_resp['pages'], 2)
        self.assertEqual(default_resp['total'], 30)

        # Clamped low/high limit
        min_resp = self.client.get('/api/movies/filter/?limit=3').json()
        self.assertEqual(len(min_resp['movies']), 12)
        max_resp = self.client.get('/api/movies/filter/?limit=200').json()
        self.assertEqual(len(max_resp['movies']), 30)

        # EmptyPage (page=999) clamps to last page (page=2), NOT page 1
        over_resp = self.client.get('/api/movies/filter/?page=999').json()
        self.assertEqual(over_resp['page'], 2)
        self.assertEqual(over_resp['pages'], 2)
        self.assertEqual(len(over_resp['movies']), 6)

    def test_taxonomy_fallback_uses_hyphenated_slugs(self):
        Category.objects.all().delete()
        cache.clear()
        resp = self.client.get('/api/movies/taxonomy/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        genre_slugs = [g['slug'] for g in data['genres']]
        country_slugs = [c['slug'] for c in data['countries']]
        self.assertIn('hanh-dong', genre_slugs)
        self.assertIn('tinh-cam', genre_slugs)
        self.assertIn('sieu-anh-hung', genre_slugs)
        self.assertIn('au-my', country_slugs)
        for s in genre_slugs + country_slugs:
            self.assertEqual(s, s.lower())
            self.assertNotIn(' ', s)

    # ------------------------------------------------------------------
    # 3. Sync M2M Auto-Link & Backfill Command
    # ------------------------------------------------------------------
    def test_sync_auto_links_categories_and_backfill_command(self):
        cat_action = Category.objects.create(name='Hành Động', slug='hanh-dong', kind='genre', is_active=True)
        cat_drama = Category.objects.create(name='Chính Kịch', slug='chinh-kich', kind='genre', is_active=True)
        cat_aumy = Category.objects.create(name='Âu Mỹ', slug='au-my', kind='country', is_active=True)
        cat_jp = Category.objects.create(name='Nhật Bản', slug='nhat-ban', kind='country', is_active=True)
        cat_featured = Category.objects.create(name='Phim Hot', slug='phim-hot', kind='category', is_active=True)

        node, _ = ServerNode.objects.update_or_create(
            code='server-1',
            defaults={
                'name': 'Server 1',
                'adapter_type': 'kkphim_v3',
                'base_url': 'https://phimapi.com',
                'is_primary_metadata': True,
                'is_active': True,
            },
        )

        # 1. Sync new movie -> M2M categories auto-linked
        payload_movie = {
            'name': 'Synced Action',
            'origin_name': 'Synced Action',
            'slug': 'synced-action',
            'type': 'single',
            'status': 'completed',
            'year': 2025,
            'category': [{'name': 'Hành Động'}, {'name': 'Chính Kịch'}],
            'country': [{'name': 'Mỹ'}],
            'poster_url': 'https://phimimg.com/upload/a.webp',
            'thumb_url': 'https://phimimg.com/upload/b.webp',
        }
        eps = [{'server_name': 'Vietsub #1', 'server_data': [{'name': 'Full', 'slug': 'full', 'link_m3u8': 'https://s1.phim1280.tv/a/index.m3u8'}]}]
        movie, res = sync_movie_payload('synced-action', payload_movie, eps, server_node=node, defer_invalidation=True)
        self.assertTrue(res.success)
        linked_slugs = set(movie.categories.values_list('slug', flat=True))
        self.assertEqual(linked_slugs, {'hanh-dong', 'chinh-kich', 'au-my'})

        # Preserve manual kind='category' link on re-sync
        movie.categories.add(cat_featured)
        payload_movie['category'] = [{'name': 'Hành Động'}]
        payload_movie['country'] = [{'name': 'Nhật Bản'}]
        movie, res2 = sync_movie_payload('synced-action', payload_movie, eps, server_node=node, defer_invalidation=True)
        self.assertTrue(res2.success)
        self.assertEqual(
            set(movie.categories.values_list('slug', flat=True)),
            {'hanh-dong', 'nhat-ban', 'phim-hot'},
        )

        # 2. Legacy movie without M2M links -> backfill_movie_categories command populates it
        legacy = Movie.objects.create(
            name='Legacy Unlinked',
            slug='legacy-unlinked',
            genres='Chính Kịch, Hành Động',
            country='Nhật Bản, Mỹ',
            is_published=True,
        )
        self.assertEqual(legacy.categories.count(), 0)

        dry_out = StringIO()
        call_command('backfill_movie_categories', '--dry-run', stdout=dry_out)
        self.assertEqual(legacy.categories.count(), 0)
        self.assertIn('DRY-RUN', dry_out.getvalue())

        apply_out = StringIO()
        call_command('backfill_movie_categories', stdout=apply_out)
        self.assertIn('APPLIED', apply_out.getvalue())
        self.assertEqual(
            set(legacy.categories.values_list('slug', flat=True)),
            {'chinh-kich', 'hanh-dong', 'nhat-ban', 'au-my'},
        )
