from unittest import mock
from django.test import TestCase, RequestFactory
from django.http import HttpResponseRedirect
from core.models import Movie, Episode, EpisodeServer
from core.services.crawler_service import (
    ZeroCostMovieCrawler,
    build_normalized_key,
    extract_episode_number,
    CrawlMovieResult,
)
from core.services.hls_ad_filter import clean_media_m3u8
from core.serializers import EpisodeSerializer
from core.views.stream_views import clean_m3u8_proxy


class KKPhimSyncAndAdFilterTests(TestCase):
    """
    Test suite kiểm thử crawler KKPhim (single-source) & HLS Ad Filter:
    1. Chỉ cấu hình duy nhất nguồn KKPhim trong ZeroCostMovieCrawler.PROVIDERS.
    2. Chống trùng phim (Deduplication theo tmdb_id, normalized_key, dung sai ±1 năm).
    3. Bộ lọc quảng cáo HLS Ad Filter và chuẩn hóa URI tương đối.
    4. Khớp số tập (extract_episode_number) & CrawlMovieResult unpacking.
    5. Failover tự động của clean_m3u8_proxy khi tập chính lỗi.
    """

    def setUp(self):
        self.rf = RequestFactory()
        self.crawler = ZeroCostMovieCrawler()

    def test_01_single_kkphim_provider_configured(self):
        self.assertEqual(list(ZeroCostMovieCrawler.PROVIDERS.keys()), ['kkphim'])
        self.assertIn('phimapi.com', ZeroCostMovieCrawler.PROVIDERS['kkphim']['list_url'])

    def test_02_deduplication_by_tmdb_id(self):
        """Phim đã tồn tại với tmdb_id=99999 không bị tạo trùng khi ingest lại từ KKPhim."""
        kk_movie = Movie.objects.create(
            name="Oppenheimer KKPhim",
            origin_name="Oppenheimer",
            slug="oppenheimer-kkphim",
            year=2023,
            release_year=2023,
            tmdb_id="99999",
            type="single",
        )
        initial_movie_count = Movie.objects.count()

        kk_payload = {
            'provider': 'kkphim',
            'item': {
                'name': 'Oppenheimer Updated',
                'origin_name': 'Oppenheimer',
                'slug': 'oppenheimer-different-slug',
                'year': 2023,
                'tmdb': {'id': '99999'},
                'type': 'single',
            },
            'episodes_raw': [
                {
                    'server_name': 'VIP Direct / KKPhim',
                    'server_data': [
                        {
                            'name': 'Full',
                            'slug': 'tap-full',
                            'link_m3u8': 'https://kkcdn.com/oppenheimer/full.m3u8',
                            'link_embed': '',
                        }
                    ],
                }
            ],
        }

        result_movie = self.crawler.ingest_single_detail(kk_payload)
        self.assertEqual(result_movie.pk, kk_movie.pk)
        self.assertEqual(Movie.objects.count(), initial_movie_count)
        servers = EpisodeServer.objects.filter(movie=kk_movie)
        self.assertEqual(servers.count(), 1)
        self.assertEqual(servers[0].source_provider, 'kkphim')

    def test_03_deduplication_by_normalized_key_and_year_variance(self):
        norm_key = build_normalized_key("Avatar: The Way of Water", 2022)
        self.assertEqual(norm_key, "avatar_the_way_of_water_2022")

        existing_movie = Movie.objects.create(
            name="Avatar 2: Dòng Chảy Của Nước",
            origin_name="Avatar: The Way of Water",
            slug="avatar-2-dong-chay-cua-nuoc",
            year=2022,
            release_year=2022,
            type="single",
        )
        self.assertEqual(existing_movie.normalized_key, norm_key)

        matched = self.crawler.find_canonical_movie(
            slug="avatar-way-of-water-2023",
            origin_name="Avatar: The Way of Water",
            name="Avatar 2",
            year=2023,
        )
        self.assertIsNotNone(matched)
        self.assertEqual(matched.pk, existing_movie.pk)

    def test_04_episode_serializer_zero_trace_proxy_url(self):
        movie = Movie.objects.create(name="Proxy Test", slug="proxy-test-kk", year=2026)
        s_kk = EpisodeServer.objects.create(
            movie=movie,
            server_name="VIP Direct / KKPhim",
            source_provider="kkphim",
            priority=1,
        )
        ep = Episode.objects.create(
            movie=movie,
            server=s_kk,
            number=1,
            name="Tập 1",
            server_name=s_kk.server_name,
            server_kind="kkphim",
            priority=1,
            raw_m3u8_url="https://kkcdn.com/stream/ep1.m3u8",
        )

        data = EpisodeSerializer(ep, context={'request': None}).data
        self.assertTrue(data['playback_url'].startswith('/api/v1/stream/m/'))
        self.assertTrue(data['hls_url'].startswith('/api/v1/stream/m/'))
        self.assertNotIn('raw_m3u8_url', data)

    def test_05_hls_ad_filter_removes_betting_and_normalizes_relative_uris(self):
        raw_playlist = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:10
#EXT-X-MAP:URI="init.mp4"
#EXTINF:10.0,
segment_001.ts
#EXTINF:10.0,
segment_002.ts
#EXT-X-DISCONTINUITY
#EXTINF:10.0,
https://ads.f8bet-nhacai.com/qc_01.ts
#EXTINF:10.0,
https://ads.f8bet-nhacai.com/qc_02.ts
#EXT-X-DISCONTINUITY
#EXTINF:10.0,
segment_003.ts
#EXT-X-ENDLIST"""

        source_url = "https://kkcdn.example.com/videos/hls/index.m3u8"
        cleaned = clean_media_m3u8(raw_playlist, source_url)

        self.assertNotIn("f8bet-nhacai", cleaned)
        self.assertNotIn("qc_01.ts", cleaned)
        self.assertIn("https://kkcdn.example.com/videos/hls/segment_001.ts", cleaned)
        self.assertIn("https://kkcdn.example.com/videos/hls/segment_002.ts", cleaned)
        self.assertIn("https://kkcdn.example.com/videos/hls/segment_003.ts", cleaned)
        self.assertIn('URI="https://kkcdn.example.com/videos/hls/init.mp4"', cleaned)

    def test_06_extract_episode_number_and_crawl_result(self):
        self.assertEqual(extract_episode_number("Tập 1", "tap-1"), 1)
        self.assertEqual(extract_episode_number("1080p Tập 3", "1080p-tap-3"), 3)
        self.assertEqual(extract_episode_number("Season 2 Tập 5", "season-2-tap-5"), 5)
        self.assertEqual(extract_episode_number("Full", "full"), 1)
        self.assertEqual(extract_episode_number("Tập đặc biệt", "special", default=99), 99)

        res_success = CrawlMovieResult(True, 15)
        created, ep_count = res_success
        self.assertTrue(created)
        self.assertEqual(ep_count, 15)
        self.assertTrue(bool(res_success))
        self.assertFalse(bool(CrawlMovieResult(False, 0)))

    def test_07_series_is_movie_flag_synchronized(self):
        series_movie = Movie(
            name="Stranger Things",
            origin_name="Stranger Things",
            slug="stranger-things-kk-test",
            year=2024,
            type="series",
            isMovie=True,
        )
        series_movie.save()
        self.assertFalse(series_movie.isMovie)

    @mock.patch('core.views.stream_views._is_safe_external_stream_url', return_value=True)
    @mock.patch('core.views.stream_views._safe_get_m3u8', side_effect=Exception("CDN 502 Bad Gateway"))
    def test_08_clean_m3u8_proxy_failover_redirect_with_ep_id(self, mock_get_m3u8, mock_safe_url):
        movie = Movie.objects.create(name="Failover Movie", slug="failover-movie-kk", year=2026)
        s_primary = EpisodeServer.objects.create(
            movie=movie,
            server_name="VIP Direct / KKPhim #1",
            source_provider="kkphim",
            priority=1,
        )
        s_backup = EpisodeServer.objects.create(
            movie=movie,
            server_name="VIP Direct / KKPhim #2",
            source_provider="kkphim",
            priority=2,
        )
        ep_primary = Episode.objects.create(
            movie=movie,
            server=s_primary,
            server_name=s_primary.server_name,
            number=1,
            name="Tập 1",
            priority=1,
            raw_m3u8_url="https://kkcdn.com/fail.m3u8",
        )
        ep_backup = Episode.objects.create(
            movie=movie,
            server=s_backup,
            server_name=s_backup.server_name,
            number=1,
            name="Tập 1",
            priority=2,
            raw_m3u8_url="https://kkcdn.com/live/backup.m3u8",
        )

        request = self.rf.get(f'/api/clean-m3u8/?url={ep_primary.raw_m3u8_url}&ep_id={ep_primary._id}')
        response = clean_m3u8_proxy(request)

        self.assertIsInstance(response, HttpResponseRedirect)
        self.assertIn(str(ep_backup._id), response.url)
        self.assertIn("token=", response.url)
        self.assertNotIn("backup.m3u8", response.url)
        from core.services.security import decrypt_stream_url
        tok = response.url.split("token=", 1)[1].split("&", 1)[0]
        self.assertIn("backup.m3u8", decrypt_stream_url(tok))
        ep_primary.refresh_from_db()
        self.assertTrue(ep_primary.is_broken)
