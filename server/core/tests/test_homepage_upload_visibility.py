from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import Movie


class HomepageUploadVisibilityTests(TestCase):
    """
    Verify that newly uploaded movies via Admin immediately appear across homepage,
    community ranking, and catalog/filter endpoints without stale cache delays,
    and that series creation/updates persist isMovie=False & type='series'.
    """

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.admin_user = User.objects.create_superuser(
            username="upload_admin",
            email="upload_admin@meophim.test",
            password="AdminPassword123!",
        )
        token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.admin_headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"}

        self.seed_movie = Movie.objects.create(
            name="Seed Movie Old",
            origin_name="Seed Movie Old",
            slug="seed-movie-old",
            year=2024,
            genres="Hành Động, Phiêu Lưu",
            country="Âu Mỹ",
            poster_url="https://cdn.example.com/seed-poster.jpg",
            backdrop_url="https://cdn.example.com/seed-backdrop.jpg",
            isMovie=True,
            type="single",
            is_published=True,
            views=100,
            numReviews=2,
            rating=8.0,
        )

    def tearDown(self):
        cache.clear()

    def test_admin_created_movie_immediately_visible_and_invalidates_caches(self):
        # Prime caches BEFORE creating new movie
        r_dash_before = self.client.get("/api/movies/dashboard-curated/")
        self.assertEqual(r_dash_before.status_code, 200)
        self.assertIn("no-store", r_dash_before.headers.get("Cache-Control", ""))

        r_movies_before = self.client.get("/api/movies/")
        self.assertEqual(r_movies_before.status_code, 200)
        self.assertEqual(r_movies_before.json()["total"], 1)
        self.assertIn("no-store", r_movies_before.headers.get("Cache-Control", ""))

        r_filter_before = self.client.get("/api/movies/filter/")
        self.assertEqual(r_filter_before.status_code, 200)
        self.assertEqual(r_filter_before.json()["total"], 1)
        self.assertIn("no-store", r_filter_before.headers.get("Cache-Control", ""))

        r_top_before = self.client.get("/api/movies/top/")
        self.assertEqual(r_top_before.status_code, 200)
        self.assertIn("no-store", r_top_before.headers.get("Cache-Control", ""))

        r_rank_before = self.client.get("/api/appearance/community-ranking/?time_range=7d")
        self.assertEqual(r_rank_before.status_code, 200)
        self.assertIn("no-store", r_rank_before.headers.get("Cache-Control", ""))

        # Create a brand new movie via Admin API
        create_resp = self.client.post(
            "/api/admin-suite/movies/create/",
            {
                "name": "Brand New Blockbuster 2026",
                "origin_name": "Brand New Blockbuster",
                "year": 2026,
                "genres": "Kinh Dị, Bí Ẩn",
                "country": "Hàn Quốc",
                "poster_url": "https://cdn.example.com/new-poster.jpg",
                "backdrop_url": "https://cdn.example.com/new-backdrop.jpg",
                "isMovie": True,
            },
            format="json",
            **self.admin_headers,
        )
        self.assertEqual(create_resp.status_code, 201)
        new_movie_id = create_resp.json()["_id"]

        # 1. Dashboard curated MUST immediately show the new movie in bilingualLatest, cinemaLatest, and hero
        r_dash_after = self.client.get("/api/movies/dashboard-curated/")
        self.assertEqual(r_dash_after.status_code, 200)
        dash_data = r_dash_after.json()

        bilingual_ids = [m["_id"] for m in dash_data["bilingualLatest"]]
        self.assertEqual(bilingual_ids[0], new_movie_id)

        cinema_ids = [m["_id"] for m in dash_data["cinemaLatest"]]
        self.assertEqual(cinema_ids[0], new_movie_id)

        hero_ids = [m["_id"] for m in dash_data["hero"]]
        self.assertIn(new_movie_id, hero_ids)

        # Verify numReviews is serialized on MovieCardSerializer
        self.assertIn("numReviews", dash_data["bilingualLatest"][0])

        # 2. /api/movies/ and /api/movies/filter/ caches MUST be invalidated immediately
        r_movies_after = self.client.get("/api/movies/")
        self.assertEqual(r_movies_after.status_code, 200)
        self.assertEqual(r_movies_after.json()["total"], 2)
        self.assertIn(new_movie_id, [m["_id"] for m in r_movies_after.json()["movies"]])

        r_filter_after = self.client.get("/api/movies/filter/")
        self.assertEqual(r_filter_after.status_code, 200)
        self.assertEqual(r_filter_after.json()["total"], 2)
        self.assertIn(new_movie_id, [m["_id"] for m in r_filter_after.json()["movies"]])

        # 3. Community ranking MUST include top_commented, non-empty top_favorited, and enriched trending_genres
        r_rank_after = self.client.get("/api/appearance/community-ranking/?time_range=7d")
        self.assertEqual(r_rank_after.status_code, 200)
        self.assertIn("no-store", r_rank_after.headers.get("Cache-Control", ""))
        rank_data = r_rank_after.json()

        self.assertIn("top_commented", rank_data)
        self.assertIn("top_favorited", rank_data)
        self.assertIn("trending_genres", rank_data)
        self.assertGreaterEqual(len(rank_data["top_commented"]), 2)
        self.assertGreaterEqual(len(rank_data["top_favorited"]), 2)
        self.assertIn(new_movie_id, [m["_id"] for m in rank_data["top_commented"]])
        self.assertIn(new_movie_id, [m["_id"] for m in rank_data["top_favorited"]])

        # Verify MovieMiniSerializer includes views and numReviews
        self.assertIn("views", rank_data["top_commented"][0])
        self.assertIn("numReviews", rank_data["top_commented"][0])

        # Verify trending_genres backward compatibility & new fields
        self.assertTrue(len(rank_data["trending_genres"]) >= 1)
        first_genre = rank_data["trending_genres"][0]
        self.assertIn("genre", first_genre)
        self.assertIn("name", first_genre)
        self.assertIn("query", first_genre)
        self.assertIsInstance(first_genre["count"], int)
        self.assertIn("hot", first_genre)
        self.assertTrue(first_genre["hot"])

    def test_create_and_update_series_persists_is_movie_false_and_type_series(self):
        # Create series with isMovie=False and NO explicit type field
        create_resp = self.client.post(
            "/api/admin-suite/movies/create/",
            {
                "name": "Test Korean Drama Series",
                "year": 2026,
                "country": "Hàn Quốc",
                "isMovie": False,
                "total_episodes": 16,
            },
            format="json",
            **self.admin_headers,
        )
        self.assertEqual(create_resp.status_code, 201)
        series_id = create_resp.json()["_id"]
        series_movie = Movie.objects.get(_id=series_id)
        self.assertFalse(series_movie.isMovie)
        self.assertEqual(series_movie.type, "series")
        self.assertTrue(series_movie.is_published)

        # Update existing single movie to isMovie=False without explicit type
        update_resp = self.client.put(
            f"/api/admin-suite/movies/{self.seed_movie._id}/update/",
            {
                "isMovie": False,
                "is_published": False,
            },
            format="json",
            **self.admin_headers,
        )
        self.assertEqual(update_resp.status_code, 200)
        self.seed_movie.refresh_from_db()
        self.assertFalse(self.seed_movie.isMovie)
        self.assertEqual(self.seed_movie.type, "series")
        self.assertFalse(self.seed_movie.is_published)
