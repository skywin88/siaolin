from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import (
    Advertisement,
    Category,
    Episode,
    Movie,
    Review,
    SystemSetting,
    UserProfile,
    WatchHistory,
)
from core.serializers import EpisodeSerializer, MovieDetailSerializer
from core.services.crawler_service import ZeroCostMovieCrawler
from core.services.security import (
    decrypt_stream_url,
    generate_signed_stream_token,
    obfuscate_stream_url,
    verify_signed_stream_token,
)
from core.services.telemetry_service import (
    flush_buffered_views,
    get_live_ccu,
    heartbeat_user,
    record_movie_view,
)
from core.views.ad_views import flush_ad_metrics
from core.views.admin_suite_views import (
    _invalidate_ads_cache,
    _invalidate_movie_cache,
    _invalidate_site_settings_cache,
    _invalidate_taxonomy_cache,
)
from core.views.stream_views import (
    _DNS_CACHE,
    _DNS_CACHE_MAX_SIZE,
    _is_safe_external_stream_url,
)


class OneMillionCCURegressionTests(TestCase):
    def setUp(self):
        from core.services.security import get_security_cache
        cache.clear()
        get_security_cache().clear()
        _DNS_CACHE.clear()
        self.client = APIClient()

        # Superadmin user
        self.admin_user = User.objects.create_user(
            username="superadmin_test",
            email="admin@trumphim.vip",
            password="StrongPassword123!",
            is_staff=True,
            is_superuser=True,
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={"role": "superadmin", "tier": "vip"},
        )
        self.admin_token = str(RefreshToken.for_user(self.admin_user).access_token)

        # Normal user
        self.normal_user = User.objects.create_user(
            username="viewer_test",
            email="viewer@trumphim.vip",
            password="ViewerPassword123!",
        )
        UserProfile.objects.update_or_create(
            user=self.normal_user,
            defaults={"role": "user", "tier": "free"},
        )
        self.user_token = str(RefreshToken.for_user(self.normal_user).access_token)

    def tearDown(self):
        from core.services.security import get_security_cache
        cache.clear()
        get_security_cache().clear()
        _DNS_CACHE.clear()

    # =========================================================================
    # MODULE 1: CRAWLER ATOMIC DIFF UPSERT & EPISODE UUID PRESERVATION
    # =========================================================================
    def test_crawler_diff_upsert_preserves_episode_uuid_and_manual_sources(self):
        crawler = ZeroCostMovieCrawler()
        initial_payload = {
            "movie": {
                "name": "Đảo Hải Tặc",
                "origin_name": "One Piece",
                "slug": "dao-hai-tac",
                "content": "Hành trình tìm kiếm kho báu One Piece.",
                "type": "series",
                "status": "ongoing",
                "poster_url": "https://cdn.example.com/op-poster.jpg",
                "thumb_url": "https://cdn.example.com/op-backdrop.jpg",
                "year": 1999,
                "time": "24 phút/tập",
                "episode_current": "Tập 2",
                "episode_total": "1100",
                "quality": "FHD",
                "lang": "Vietsub",
                "category": [{"name": "Hành Động"}, {"name": "Phiêu Lưu"}],
                "country": [{"name": "Nhật Bản"}],
                "actor": ["Luffy", "Zoro"],
                "director": ["Oda Eiichiro"],
            },
            "episodes": [
                {
                    "server_name": "Vietsub #1",
                    "server_data": [
                        {
                            "name": "Tập 1",
                            "slug": "tap-1",
                            "link_embed": "https://embed.example.com/op-ep1-v1",
                            "link_m3u8": "https://hls.example.com/op-ep1-v1.m3u8",
                        },
                        {
                            "name": "Tập 2",
                            "slug": "tap-2",
                            "link_embed": "https://embed.example.com/op-ep2-v1",
                            "link_m3u8": "https://hls.example.com/op-ep2-v1.m3u8",
                        },
                    ],
                }
            ],
        }

        is_created, ep_count = crawler._save_movie_payload("dao-hai-tac", initial_payload)
        self.assertTrue(is_created)
        movie = Movie.objects.get(slug="dao-hai-tac")
        self.assertEqual(Episode.objects.filter(movie=movie, server_name="Vietsub #1").count(), 2)

        ep1_before = Episode.objects.get(movie=movie, season=1, number=1, server_name="Vietsub #1")
        ep2_before = Episode.objects.get(movie=movie, season=1, number=2, server_name="Vietsub #1")
        self.assertFalse(ep1_before.is_manual)
        ep1_original_uuid = ep1_before._id
        ep2_original_uuid = ep2_before._id

        # Admin manually curates Episode 1 on a custom VIP server and locks metadata
        manual_ep = Episode.objects.create(
            movie=movie,
            season=1,
            number=1,
            name="Tập 1 (VIP 4K)",
            server_name="TrumPhim VIP",
            url="https://vip.trumphim.vip/op-ep1",
            hls_url="https://vip.trumphim.vip/op-ep1.m3u8",
            is_manual=True,
        )
        movie.name = "Đảo Hải Tặc (Bản Đặc Biệt Admin)"
        movie.lock_metadata = True
        movie.save()

        # Re-crawl with updated Episode 1 URL, unchanged Episode 2, and new Episode 3
        updated_payload = {
            "movie": {
                **initial_payload["movie"],
                "name": "Tên Bị Ghi Đè Từ Nguồn Cào",
            },
            "episodes": [
                {
                    "server_name": "Vietsub #1",
                    "server_data": [
                        {
                            "name": "Tập 1",
                            "slug": "tap-1",
                            "link_embed": "https://embed.example.com/op-ep1-v2-fixed",
                            "link_m3u8": "https://hls.example.com/op-ep1-v2-fixed.m3u8",
                        },
                        {
                            "name": "Tập 2",
                            "slug": "tap-2",
                            "link_embed": "https://embed.example.com/op-ep2-v1",
                            "link_m3u8": "https://hls.example.com/op-ep2-v1.m3u8",
                        },
                        {
                            "name": "Tập 3",
                            "slug": "tap-3",
                            "link_embed": "https://embed.example.com/op-ep3-v1",
                            "link_m3u8": "https://hls.example.com/op-ep3-v1.m3u8",
                        },
                    ],
                }
            ],
        }

        is_created_2, ep_count_2 = crawler._save_movie_payload("dao-hai-tac", updated_payload)
        self.assertFalse(is_created_2)
        self.assertEqual(Episode.objects.filter(movie=movie, server_name="Vietsub #1").count(), 3)

        # Verify lock_metadata protected Admin's curated title
        movie_after = Movie.objects.get(slug="dao-hai-tac")
        self.assertEqual(movie_after.name, "Đảo Hải Tặc (Bản Đặc Biệt Admin)")

        # Verify Episode 1 & 2 preserved their exact primary key UUIDs and Episode 1 updated its HLS URL
        ep1_after = Episode.objects.get(movie=movie, season=1, number=1, server_name="Vietsub #1")
        ep2_after = Episode.objects.get(movie=movie, season=1, number=2, server_name="Vietsub #1")
        ep3_after = Episode.objects.get(movie=movie, season=1, number=3, server_name="Vietsub #1")

        self.assertEqual(ep1_after._id, ep1_original_uuid)
        self.assertEqual(ep2_after._id, ep2_original_uuid)
        self.assertEqual(ep1_after.hls_url, "https://hls.example.com/op-ep1-v2-fixed.m3u8")
        self.assertEqual(ep3_after.hls_url, "https://hls.example.com/op-ep3-v1.m3u8")

        # Verify Admin's manual episode is untouched
        manual_ep_after = Episode.objects.get(_id=manual_ep._id)
        self.assertEqual(manual_ep_after.hls_url, "https://vip.trumphim.vip/op-ep1.m3u8")

        # Verify DB-level UniqueConstraint blocks duplicate (movie, season, number, server_name)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Episode.objects.create(
                    movie=movie,
                    season=1,
                    number=1,
                    server_name="Vietsub #1",
                    hls_url="https://duplicate.example.com/dup.m3u8",
                )

    # =========================================================================
    # MODULE 2: MOVIE VIEWS (SINGLEFLIGHT, TAXONOMY, SEARCH, WATCH PROGRESS)
    # =========================================================================
    def test_curated_dashboard_singleflight_serves_stale_fallback_without_stampede(self):
        stale_data = {
            "hero_banners": [{"name": "Stale Hero Movie"}],
            "top10_series": [],
            "top10_movies": [],
        }
        cache.set("curated_dashboard_stale_fallback", stale_data, timeout=3600)

        import time
        slot = int(time.time() // 180)
        hero_ver = cache.get("dashboard_curated_hero_version") or 0
        cache_key = f"curated_dashboard_home_slot_3m_{slot}_hv_{hero_ver}"
        lock_key = f"lock_{cache_key}"

        # Simulate another worker currently holding the rebuild lock
        cache.set(lock_key, "1", timeout=10)
        # Prime middleware config cache so 0 DB queries occur
        self.client.get("/api/movies/dashboard-curated/")

        with self.assertNumQueries(0):
            resp = self.client.get("/api/movies/dashboard-curated/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["hero_banners"][0]["name"], "Stale Hero Movie")

    def test_taxonomy_merges_dynamic_categories_and_search_supports_unaccented_vietnamese(self):
        Movie.objects.create(
            name="Đảo Hải Tặc",
            origin_name="One Piece",
            slug="dao-hai-tac",
            year=2025,
            genres="Hành Động, Anime",
        )
        Movie.objects.create(
            name="Thám Tử Lừng Danh Conan",
            origin_name="Detective Conan",
            slug="tham-tu-lung-danh-conan",
            year=2025,
            genres="Hình Sự, Anime",
        )

        # Create a custom active Category in DB
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.admin_token}")
        create_cat_resp = self.client.post(
            "/api/admin-suite/categories/",
            {"name": "Tu Tiên Huyền Huyễn", "kind": "genre", "is_active": True},
            format="json",
        )
        self.assertEqual(create_cat_resp.status_code, 201)

        # Public taxonomy must include the new dynamic genre
        self.client.credentials()
        tax_resp = self.client.get("/api/movies/taxonomy/")
        self.assertEqual(tax_resp.status_code, 200)
        genre_labels = [
            (g["label"] if isinstance(g, dict) else g)
            for g in tax_resp.json()["genres"]
        ]
        self.assertIn("Tu Tiên Huyền Huyễn", genre_labels)

        # Unaccented Vietnamese search "dao hai tac" must match "Đảo Hải Tặc" via slug
        search_resp = self.client.get("/api/movies/search-suggest/?q=dao%20hai%20tac")
        self.assertEqual(search_resp.status_code, 200)
        results = search_resp.json()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["slug"], "dao-hai-tac")

    def test_watch_progress_deduplication_and_force_override(self):
        movie = Movie.objects.create(name="Phim Test Tiến Độ", slug="phim-test-tien-do")
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.user_token}")

        # 1st update: writes to DB
        r1 = self.client.post(
            f"/api/movies/{movie._id}/progress/",
            {"episode_number": 1, "current_time": 100, "duration": 1200},
            format="json",
        )
        self.assertEqual(r1.status_code, 200)
        self.assertFalse(r1.json().get("deduplicated", False))
        wh = WatchHistory.objects.get(user=self.normal_user, movie=movie, episode_number=1)
        self.assertEqual(wh.current_time, 100.0)

        # 2nd update 3 seconds later (delta < 10s, force=False): deduplicated in cache with 0 DB writes
        r2 = self.client.post(
            f"/api/movies/{movie._id}/progress/",
            {"episode_number": 1, "current_time": 103, "duration": 1200},
            format="json",
        )
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(r2.json().get("deduplicated", False))
        wh.refresh_from_db()
        self.assertEqual(wh.current_time, 100.0)

        # 3rd update with force=True (e.g. user paused or hid tab): writes immediately to DB
        r3 = self.client.post(
            f"/api/movies/{movie._id}/progress/",
            {"episode_number": 1, "current_time": 105, "duration": 1200, "force": True},
            format="json",
        )
        self.assertEqual(r3.status_code, 200)
        self.assertFalse(r3.json().get("deduplicated", False))
        wh.refresh_from_db()
        self.assertEqual(wh.current_time, 105.0)

        # 4th update with completed=True (even with small delta and force=False): bypasses deduplication
        r4 = self.client.post(
            f"/api/movies/{movie._id}/progress/",
            {"episode_number": 1, "current_time": 108, "duration": 1200, "completed": True},
            format="json",
        )
        self.assertEqual(r4.status_code, 200)
        self.assertFalse(r4.json().get("deduplicated", False))
        wh.refresh_from_db()
        self.assertEqual(wh.current_time, 108.0)

        # 5th update: mount ping at 0s (current_time=0, duration=0, force=True) must NOT wipe saved progress
        r5 = self.client.post(
            f"/api/movies/{movie._id}/progress/",
            {"episode_number": 1, "current_time": 0, "duration": 0, "force": True},
            format="json",
        )
        self.assertEqual(r5.status_code, 200)
        wh.refresh_from_db()
        self.assertEqual(wh.current_time, 108.0)

    # =========================================================================
    # MODULE 2 & 3: ADS CACHE & BUFFERED IMPRESSION / CLICK FLUSH
    # =========================================================================
    def test_active_ads_zero_db_queries_on_cache_hit_and_buffered_metrics(self):
        ad = Advertisement.objects.create(
            title="Banner Test 1M CCU",
            position="header_banner",
            media_type="image",
            media_url="https://cdn.example.com/ad.jpg",
            target_url="https://example.com",
            is_active=True,
        )

        # 1st call warms active_ads_payload_v1
        resp1 = self.client.get("/api/ads/?position=header_banner")
        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(len(resp1.json()), 1)

        # 2nd call hits RAM cache with 0 database queries
        with self.assertNumQueries(0):
            resp2 = self.client.get("/api/ads/?position=header_banner")
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.json()[0]["title"], "Banner Test 1M CCU")

        # Track 5 impressions and 3 clicks (buffered in cache without immediate DB lock)
        for _ in range(5):
            imp_res = self.client.post(f"/api/ads/{ad._id}/impression/")
            self.assertEqual(imp_res.status_code, 200)
        for _ in range(3):
            clk_res = self.client.post(f"/api/ads/{ad._id}/click/")
            self.assertEqual(clk_res.status_code, 200)

        # Malformed UUIDs must return 404 (not HTTP 500 ValidationError) and not poison dirty set
        bad_imp = self.client.post("/api/ads/not-a-valid-uuid/impression/")
        self.assertEqual(bad_imp.status_code, 404)
        bad_clk = self.client.post("/api/ads/not-a-valid-uuid/click/")
        self.assertEqual(bad_clk.status_code, 404)

        # Flush buffered metrics and verify DB totals
        flush_ad_metrics()
        ad.refresh_from_db()
        self.assertEqual(ad.impressions, 5)
        self.assertEqual(ad.clicks, 3)
        self.assertFalse(cache.get("ad_metrics_dirty_pks"))

    # =========================================================================
    # MODULE 2: STREAM SSRF PROTECTION & DNS CACHE BOUND
    # =========================================================================
    def test_ssrf_protection_and_dns_cache_max_size_eviction(self):
        self.assertFalse(_is_safe_external_stream_url("http://127.0.0.1:8000/admin"))
        self.assertFalse(_is_safe_external_stream_url("http://localhost/secret.m3u8"))
        self.assertFalse(_is_safe_external_stream_url("http://169.254.169.254/latest/meta-data/"))
        self.assertFalse(_is_safe_external_stream_url("http://192.168.1.1/stream.m3u8"))
        self.assertFalse(_is_safe_external_stream_url("http://0.0.0.0/stream.m3u8"))
        self.assertFalse(_is_safe_external_stream_url("http://224.0.0.1/multicast.m3u8"))
        self.assertFalse(_is_safe_external_stream_url("ftp://files.example.com/video.mp4"))
        self.assertTrue(_is_safe_external_stream_url("https://8.8.8.8/playlist.m3u8"))

        # Flood _DNS_CACHE via actual _is_safe_external_stream_url calls and verify eviction keeps size bounded
        import socket
        from unittest.mock import patch
        _DNS_CACHE.clear()

        def _fake_getaddrinfo(host, port, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443))]

        with patch("core.services.security.socket.getaddrinfo", new=_fake_getaddrinfo):
            for i in range(_DNS_CACHE_MAX_SIZE + 50):
                self.assertTrue(
                    _is_safe_external_stream_url(f"https://cdn-{i}.example.com/live/index.m3u8")
                )

        self.assertGreater(len(_DNS_CACHE), 0)
        self.assertLessEqual(len(_DNS_CACHE), _DNS_CACHE_MAX_SIZE)

    # =========================================================================
    # MODULE 3 & 6: BAN COMMENT AUTHOR, JWT REVOCATION & DYNAMIC MIDDLEWARE
    # =========================================================================
    def test_ban_comment_author_preserves_revocation_key_and_middleware_blocks_token(self):
        movie = Movie.objects.create(name="Phim Kiểm Duyệt", slug="phim-kiem-duyet")
        review = Review.objects.create(
            movie=movie,
            user=self.normal_user,
            name=self.normal_user.username,
            rating=5,
            comment="Bình luận spam",
        )

        # Admin bans the comment author
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.admin_token}")
        ban_resp = self.client.post(
            f"/api/admin-suite/comments/{review._id}/ban-author/",
            {"reason": "Spam link", "purge": True},
            format="json",
        )
        self.assertEqual(ban_resp.status_code, 200)

        # Critical regression check: revoked_user_{id} MUST still exist in cache (not wiped by cache.clear()!)
        self.assertTrue(cache.get(f"revoked_user_{self.normal_user.id}"))

        # The banned user's existing JWT token must now be rejected immediately by middleware with 401
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.user_token}")
        blocked_resp = self.client.get("/api/users/profile/")
        self.assertEqual(blocked_resp.status_code, 401)

    def test_dynamic_maintenance_mode_and_hotlink_protection_settings(self):
        SystemSetting.objects.update_or_create(key="maintenance_mode", defaults={"value": "true"})
        _invalidate_site_settings_cache()

        # Anonymous / normal user gets 503 during maintenance mode
        self.client.credentials()
        maint_resp = self.client.get("/api/movies/top/")
        self.assertEqual(maint_resp.status_code, 503)
        self.assertTrue(maint_resp.json().get("maintenance"))

        # Admin still has full access during maintenance mode
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.admin_token}")
        admin_resp = self.client.get("/api/admin-suite/settings/")
        self.assertEqual(admin_resp.status_code, 200)

        # Turn off maintenance mode, turn on stream_hotlink_protection
        SystemSetting.objects.update_or_create(key="maintenance_mode", defaults={"value": "false"})
        SystemSetting.objects.update_or_create(key="stream_hotlink_protection", defaults={"value": "true"})
        SystemSetting.objects.update_or_create(key="stream_allowed_domains", defaults={"value": "trumphim.vip"})
        _invalidate_site_settings_cache()

        self.client.credentials()
        hotlink_blocked = self.client.get(
            "/api/streams/play/dummy/stream.m3u8",
            HTTP_REFERER="https://pirate-site.evil.com/watch",
        )
        self.assertEqual(hotlink_blocked.status_code, 403)

    # =========================================================================
    # MODULE 3: DYNAMIC SEO TEMPLATES, SITE-CONFIG & STREAM OBFUSCATION SYNC
    # =========================================================================
    def test_serializer_dynamic_seo_templates_and_stream_obfuscation_sync(self):
        # Warm public site-config cache first
        self.client.credentials()
        cfg1 = self.client.get("/api/movies/site-config/")
        self.assertEqual(cfg1.status_code, 200)

        # Admin saves new site_name via saveSystemSettings -> must invalidate public_site_config_v1 immediately
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.admin_token}")
        save_cfg = self.client.post(
            "/api/admin-suite/settings/save/",
            {"site_name": "TrumPhim Ultra 4K"},
            format="json",
        )
        self.assertEqual(save_cfg.status_code, 200)

        self.client.credentials()
        cfg2 = self.client.get("/api/movies/site-config/")
        self.assertEqual(cfg2.status_code, 200)
        self.assertEqual(cfg2.json().get("site_name"), "TrumPhim Ultra 4K")

        SystemSetting.objects.update_or_create(
            key="seo_site_name", defaults={"value": "TrumPhim Cinema"}
        )
        SystemSetting.objects.update_or_create(
            key="seo_title_template",
            defaults={"value": "Phim {name} ({year}) [{quality}] - {site_name}"},
        )
        SystemSetting.objects.update_or_create(
            key="stream_obfuscation", defaults={"value": "true"}
        )
        SystemSetting.objects.update_or_create(
            key="stream_signed_url_ttl", defaults={"value": "7200"}
        )
        _invalidate_site_settings_cache()

        movie = Movie.objects.create(
            name="ửng Thử Lửa",
            origin_name="Fire Test",
            slug="ung-thu-lua",
            year=2026,
            quality_status="4K",
            hls_url="https://cdn.example.com/master.m3u8",
        )
        ep = Episode.objects.create(
            movie=movie,
            season=1,
            number=1,
            server_name="Vietsub #1",
            hls_url="https://cdn.example.com/ep1.m3u8",
        )

        detail_data = MovieDetailSerializer(movie).data
        self.assertEqual(
            detail_data["seo"]["title"],
            "Phim ửng Thử Lửa (2026) [4K] - TrumPhim Cinema",
        )

        ep_data = EpisodeSerializer(ep).data
        self.assertTrue(
            ep_data["hls_url"].startswith("/api/v1/stream/m/")
            or ep_data["hls_url"].startswith("/api/clean-m3u8/?token=")
            or "/api/streams/play/" in ep_data["hls_url"]
        )
        if ep_data["hls_url"].startswith("/api/v1/stream/m/"):
            from core.services.security import decrypt_stream_token

            token = ep_data["hls_url"].split("/api/v1/stream/m/", 1)[1].split(".", 1)[0]
            payload = decrypt_stream_token(token)
            self.assertIsNotNone(payload)
            self.assertEqual(payload.get("u"), "https://cdn.example.com/ep1.m3u8")
        elif "?token=" in ep_data["hls_url"]:
            token = ep_data["hls_url"].split("?token=")[1].split("&")[0]
            self.assertEqual(decrypt_stream_url(token), "https://cdn.example.com/ep1.m3u8")
        else:
            token = ep_data["hls_url"].split("/api/streams/play/")[1].split("/")[0]
            self.assertEqual(decrypt_stream_url(token), "https://cdn.example.com/ep1.m3u8")

        signed = generate_signed_stream_token("ep1", "127.0.0.1")
        self.assertTrue(
            verify_signed_stream_token("ep1", signed["token"], str(signed["expires"]), "127.0.0.1")
        )

    def test_admin_episode_upsert_and_broken_report_manual_protection(self):
        from core.models import BrokenReport

        movie = Movie.objects.create(name="Phim Quản Trị Tập", slug="phim-quan-tri-tap")
        ep = Episode.objects.create(
            movie=movie,
            season=1,
            number=1,
            server_name="Vietsub",
            url="https://old-crawler.example.com/ep1.m3u8",
            hls_url="https://old-crawler.example.com/ep1.m3u8",
            is_manual=False,
        )

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.admin_token}")
        # Calling addSourceToEpisode on an already-existing (movie, season, number, server_name) must upsert cleanly (201), not IntegrityError 500
        dup_create = self.client.post(
            f"/api/admin-suite/movies/{movie._id}/episodes/create/",
            {
                "season": 1,
                "number": 1,
                "name": "Tập 1 (Bản Admin)",
                "server_name": "Vietsub",
                "url": "https://admin-override.example.com/ep1.m3u8",
            },
            format="json",
        )
        self.assertEqual(dup_create.status_code, 201)
        ep.refresh_from_db()
        self.assertTrue(ep.is_manual)
        self.assertEqual(ep.url, "https://admin-override.example.com/ep1.m3u8")

        # Reset is_manual=False to simulate a crawled episode fixed via BrokenReport resolve
        ep.is_manual = False
        ep.save(update_fields=["is_manual"])
        report = BrokenReport.objects.create(movie=movie, episode=ep, description="Link die")

        resolve_resp = self.client.post(
            f"/api/admin-suite/reports/{report._id}/resolve/",
            {"status": "resolved", "new_url": "https://fixed-by-admin.example.com/ep1.m3u8"},
            format="json",
        )
        self.assertEqual(resolve_resp.status_code, 200)
        ep.refresh_from_db()
        self.assertTrue(ep.is_manual)
        self.assertEqual(ep.hls_url, "https://fixed-by-admin.example.com/ep1.m3u8")

    # =========================================================================
    # MODULE 5: O(1) TELEMETRY CCU & WRITE-BACK VIEW BUFFER
    # =========================================================================
    def test_telemetry_o1_ccu_deduplication_and_view_buffer_flush(self):
        movie = Movie.objects.create(name="Phim Telemetry", slug="phim-telemetry", views=100)

        # Duplicate heartbeats from the same session_id in the same slot must only count as 1 CCU
        heartbeat_user("sess_alpha", movie_id=str(movie._id), is_playing=True)
        heartbeat_user("sess_alpha", movie_id=str(movie._id), is_playing=True)
        heartbeat_user("sess_beta", movie_id="phim-telemetry", is_playing=True)
        self.assertEqual(get_live_ccu(), 2)

        # Stopping playback decrements active slot CCU
        heartbeat_user("sess_beta", movie_id="phim-telemetry", is_playing=False)
        self.assertEqual(get_live_ccu(), 1)

        # Buffered view recording (threshold=50 so it stays in cache until flushed)
        for i in range(7):
            res = record_movie_view(
                str(movie._id),
                client_ip=f"10.0.0.{i}",
                user_agent="Mozilla/5.0 Chrome/126.0",
                flush_threshold=50,
            )
            self.assertTrue(res["counted"])

        # Also record a view by slug and by a non-existent slug (must not crash flush_buffered_views)
        record_movie_view("phim-telemetry", client_ip="10.0.1.1", user_agent="Mozilla/5.0", flush_threshold=50)
        record_movie_view("non-existent-slug", client_ip="10.0.1.2", user_agent="Mozilla/5.0", flush_threshold=50)

        # Duplicate IP + UA within 6h is blocked
        dup_res = record_movie_view(
            str(movie._id),
            client_ip="10.0.0.0",
            user_agent="Mozilla/5.0 Chrome/126.0",
            flush_threshold=50,
        )
        self.assertFalse(dup_res["counted"])

        # Before flush, DB views is still 100
        movie.refresh_from_db()
        self.assertEqual(movie.views, 100)

        # Flush buffered views to DB (7 by UUID + 1 by slug = 8; non-existent-slug safely discarded)
        flushed = flush_buffered_views()
        self.assertEqual(flushed, 8)
        movie.refresh_from_db()
        self.assertEqual(movie.views, 108)
        self.assertFalse(cache.get("telemetry_dirty_view_movies"))
