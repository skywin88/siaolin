import uuid
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

import core.models as core_models
from core.models import (
    Actor,
    AdminAuditLog,
    Advertisement,
    Bookmark,
    BrokenReport,
    Category,
    ChatMessage,
    Collection,
    CommunitySectionConfig,
    COMMUNITY_TIME_RANGE_CHOICES,
    CrawlCheckpoint,
    CrawlLog,
    Episode,
    EpisodeDailyStats,
    EpisodeServer,
    HERO_BANNER_NFC_TEXT_FIELDS,
    HERO_VIDEO_STATUS_CHOICES,
    HeroBannerItem,
    HeroBannerSettings,
    LOGIN_MODE_CHOICES,
    MOVIE_NFC_TEXT_FIELDS,
    Movie,
    MovieDailyStats,
    MovieHourlyStats,
    PasswordReset,
    PreviewTrimJob,
    PromoBanner,
    Review,
    SITE_THEME_PRESETS,
    SPOTLIGHT_MODE_CHOICES,
    ServerNode,
    SiteAppearanceConfig,
    SiteFooterConfig,
    SlugRedirect,
    SpotlightConfig,
    SystemSetting,
    THEME_PRESET_CHOICES,
    TokenDepositOrder,
    TrafficDimensionDaily,
    TranscodeJob,
    UserProfile,
    WalletTransaction,
    WatchHistory,
    default_footer_columns,
    default_footer_social_links,
    normalize_vietnamese_nfc,
    remove_accents,
)


ALL_35_MODEL_NAMES = (
    'Category',
    'Actor',
    'Movie',
    'Collection',
    'EpisodeServer',
    'Episode',
    'SlugRedirect',
    'Review',
    'WatchHistory',
    'UserProfile',
    'TokenDepositOrder',
    'WalletTransaction',
    'Bookmark',
    'PasswordReset',
    'AdminAuditLog',
    'Advertisement',
    'PromoBanner',
    'HeroBannerSettings',
    'HeroBannerItem',
    'PreviewTrimJob',
    'MovieHourlyStats',
    'MovieDailyStats',
    'EpisodeDailyStats',
    'TrafficDimensionDaily',
    'CrawlLog',
    'CrawlCheckpoint',
    'TranscodeJob',
    'BrokenReport',
    'ServerNode',
    'ChatMessage',
    'SystemSetting',
    'SiteAppearanceConfig',
    'SpotlightConfig',
    'CommunitySectionConfig',
    'SiteFooterConfig',
)


class ModelsPackageExportsTests(TestCase):
    def test_models_is_package_and_exports_all_35_models_and_constants(self):
        self.assertTrue(
            hasattr(core_models, '__path__'),
            'core.models must be a Python package (server/core/models/)',
        )
        self.assertEqual(len(ALL_35_MODEL_NAMES), 35)
        for model_name in ALL_35_MODEL_NAMES:
            cls = getattr(core_models, model_name, None)
            self.assertIsNotNone(cls, f'{model_name} missing from core.models')
            self.assertEqual(cls._meta.app_label, 'core')

        # Constants & helpers backward compatibility
        self.assertIn('midnight_slate', SITE_THEME_PRESETS)
        self.assertTrue(len(THEME_PRESET_CHOICES) >= 5)
        self.assertTrue(len(LOGIN_MODE_CHOICES) >= 2)
        self.assertTrue(len(SPOTLIGHT_MODE_CHOICES) >= 2)
        self.assertTrue(len(COMMUNITY_TIME_RANGE_CHOICES) >= 3)
        self.assertTrue(len(HERO_VIDEO_STATUS_CHOICES) >= 5)
        self.assertIn('name', MOVIE_NFC_TEXT_FIELDS)
        self.assertIn('title', HERO_BANNER_NFC_TEXT_FIELDS)
        self.assertEqual(remove_accents('Đạo diễn'), 'Dao dien')
        self.assertEqual(normalize_vietnamese_nfc('Phim'), 'Phim')
        self.assertIsInstance(default_footer_social_links(), dict)
        self.assertIsInstance(default_footer_columns(), list)
        self.assertTrue(hasattr(core_models, 'resolve_movie_classification'))


class MovieClassificationAndIndexesTests(TestCase):
    def test_resolve_movie_classification_cyberpunk_edgerunners_s2(self):
        resolve_movie_classification = core_models.resolve_movie_classification
        norm_type, is_single = resolve_movie_classification(
            'single',
            episode_current='Hoàn Tất (10/10)',
            episode_total=0,
            actual_max_eps=0,
            genres='Hoạt Hình, Hành Động',
        )
        self.assertEqual((norm_type, is_single), ('hoathinh', False))

        movie = Movie.objects.create(
            name='Cyberpunk Edgerunners (Phần 2)',
            slug='cyberpunk-edgerunners-phan-2',
            type='single',
            episode_current='Hoàn Tất (10/10)',
            genres='Hoạt Hình, Hành Động',
        )
        movie.refresh_from_db()
        self.assertEqual(movie.type, 'hoathinh')
        self.assertFalse(movie.isMovie)

    def test_resolve_movie_classification_episode_total_num_forces_series(self):
        movie = Movie.objects.create(
            name='Series With Episode Total Num',
            slug='series-with-episode-total-num',
            type='single',
            episode_current='Tập 1',
            episode_total_num=10,
            genres='Hành Động, Tâm Lý',
        )
        movie.refresh_from_db()
        self.assertEqual(movie.type, 'series')
        self.assertFalse(movie.isMovie)

    def test_resolve_movie_classification_true_single_movie(self):
        resolve_movie_classification = core_models.resolve_movie_classification
        for ep_cur in ('Full HD', 'Full', 'Full 1080p', 'Full 4K', 'Trailer', 'Tập 1', 'Hoàn Tất (1/1)'):
            norm_type, is_single = resolve_movie_classification(
                'single',
                episode_current=ep_cur,
                episode_total=1,
                actual_max_eps=0,
                genres='Hành Động',
            )
            self.assertEqual(
                (norm_type, is_single),
                ('single', True),
                f'Unexpected classification for episode_current={ep_cur!r}',
            )

        movie = Movie.objects.create(
            name='Single Action Blockbuster',
            slug='single-action-blockbuster',
            type='single',
            episode_current='Full HD',
            episode_total_num=1,
            genres='Hành Động',
        )
        movie.refresh_from_db()
        self.assertEqual(movie.type, 'single')
        self.assertTrue(movie.isMovie)

    def test_resolve_movie_classification_aliases_and_fractions(self):
        resolve_movie_classification = core_models.resolve_movie_classification
        self.assertEqual(resolve_movie_classification('hoat-hinh'), ('hoathinh', False))
        self.assertEqual(resolve_movie_classification('tvshow'), ('tvshows', False))
        self.assertEqual(resolve_movie_classification('tv-shows'), ('tvshows', False))
        self.assertEqual(resolve_movie_classification('movie', 'Full HD', 1), ('single', True))
        self.assertEqual(resolve_movie_classification('single', 'Tập 12', 0, 0, 'Tâm Lý'), ('series', False))
        self.assertEqual(resolve_movie_classification('single', '10/10', 0, 0, 'Anime'), ('hoathinh', False))
        self.assertEqual(resolve_movie_classification('single', 'Tập 1/16', 0, 0, 'Chính Kịch'), ('series', False))
        self.assertEqual(resolve_movie_classification('single', 'Full', 0, 8, 'Tâm Lý'), ('series', False))

    def test_movie_meta_indexes_clean_up_single_field_duplicates_and_keep_composites(self):
        index_fields = [tuple(idx.fields) for idx in Movie._meta.indexes]
        # Duplicate single-field indexes of db_index=True columns must be removed
        for dup in (
            ('normalized_key',),
            ('-views',),
            ('-rating',),
            ('-view_total',),
            ('-view_day',),
            ('-view_week',),
            ('-view_month',),
        ):
            self.assertNotIn(dup, index_fields, f'Duplicate index {dup} should be removed')

        # Composite indexes and non-db_index updatedAt index must be preserved
        for kept in (
            ('isMovie', '-createdAt'),
            ('country', '-createdAt'),
            ('year', '-createdAt'),
            ('-views', '-rating'),
            ('isMovie', '-views', '-createdAt'),
            ('status', '-createdAt'),
            ('-updatedAt',),
            ('is_published', 'is_featured', '-createdAt'),
        ):
            self.assertIn(kept, index_fields, f'Expected index {kept} to be preserved')


class EpisodeConstraintsTests(TestCase):
    def setUp(self):
        self.movie = Movie.objects.create(
            name='Multi Season Anime',
            slug='multi-season-anime',
            type='hoathinh',
            episode_total_num=24,
        )

    def test_episode_server_duplicate_movie_and_name_raises_integrity_error(self):
        EpisodeServer.objects.create(
            movie=self.movie,
            server_name='Vietsub #1',
            source_provider='kkphim',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EpisodeServer.objects.create(
                    movie=self.movie,
                    server_name='Vietsub #1',
                    source_provider='ophim',
                )

        # Distinct server_name for same movie succeeds
        sv2 = EpisodeServer.objects.create(
            movie=self.movie,
            server_name='Thuyết Minh #1',
            source_provider='kkphim',
        )
        self.assertIsNotNone(sv2._id)

    def test_multi_season_episode_same_slug_succeeds_and_same_season_collides(self):
        ep_s1 = Episode.objects.create(
            movie=self.movie,
            season=1,
            number=1,
            name='Tập 1',
            slug='tap-1',
            server_name='Vietsub #1',
        )
        ep_s2 = Episode.objects.create(
            movie=self.movie,
            season=2,
            number=1,
            name='Tập 1',
            slug='tap-1',
            server_name='Vietsub #1',
        )
        self.assertNotEqual(ep_s1._id, ep_s2._id)
        self.assertEqual(Episode.objects.filter(movie=self.movie, slug='tap-1').count(), 2)

        # Duplicate slug in the SAME season on the same server still raises IntegrityError
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Episode.objects.create(
                    movie=self.movie,
                    season=1,
                    number=2,
                    name='Tập 2 (dup slug)',
                    slug='tap-1',
                    server_name='Vietsub #1',
                )


class AdsAndPromoBannerSchemaTests(TestCase):
    def test_advertisement_phase3_fields_positions_and_zero_skip_delay(self):
        now = timezone.now()
        ad = Advertisement.objects.create(
            title='Mobile Catfish Native Promo',
            position='catfish_bottom',
            media_type='native_card',
            media_url='https://cdn.example.com/ad.webp',
            target_url='https://example.com/offer',
            skip_delay_seconds=0,
            device_target='mobile',
            size_preset='728x90',
            width_px=728,
            height_px=90,
            max_width_px=960,
            alignment='center',
            corner_position='bottom_left',
            offset_bottom_px=24,
            cta_text='Xem ngay',
            badge_label='Tài trợ',
            priority=80,
            start_at=now - timedelta(hours=1),
            end_at=now + timedelta(days=7),
            frequency_cap_per_session=2,
            cooldown_minutes=15,
            exclude_paths='/login,/register,/profile,/mralex',
        )
        ad.full_clean()
        ad.refresh_from_db()
        self.assertEqual(ad.position, 'catfish_bottom')
        self.assertEqual(ad.media_type, 'native_card')
        self.assertEqual(ad.skip_delay_seconds, 0)
        self.assertEqual(ad.device_target, 'mobile')
        self.assertEqual(ad.frequency_cap_per_session, 2)
        self.assertEqual(ad.cooldown_minutes, 15)
        self.assertEqual(ad.corner_position, 'bottom_left')
        self.assertEqual(ad.offset_bottom_px, 24)
        self.assertEqual(ad.cta_text, 'Xem ngay')
        self.assertEqual(ad.priority, 80)

        # Ensure all new positions and media types are registered in choices
        position_keys = {k for k, _ in Advertisement.POSITION_CHOICES}
        for pos in (
            'header_banner',
            'footer_banner',
            'catfish_bottom',
            'floating_corner',
            'watch_below_player',
            'popup_overlay',
        ):
            self.assertIn(pos, position_keys)

        media_keys = {k for k, _ in Advertisement.MEDIA_TYPE_CHOICES}
        self.assertIn('native_card', media_keys)

    def test_promo_banner_linked_movie_id_accepts_uuid(self):
        movie_uuid = uuid.uuid4()
        banner = PromoBanner.objects.create(
            placement_key='uuid_linked_promo',
            title='UUID Linked Promo',
            linked_movie_id=movie_uuid,
        )
        banner.refresh_from_db()
        self.assertEqual(banner.linked_movie_id, movie_uuid)
        self.assertIsInstance(banner.linked_movie_id, uuid.UUID)


class CrawlCheckpointSchemaTests(TestCase):
    def test_crawl_checkpoint_persists_status_and_failed_queues(self):
        cp_default = CrawlCheckpoint.objects.create(job_name='kkphim_default_test')
        cp_default.refresh_from_db()
        self.assertEqual(cp_default.status, 'idle')
        self.assertEqual(cp_default.failed_pages_json, '[]')
        self.assertEqual(cp_default.failed_slugs_json, '[]')

        cp = CrawlCheckpoint.objects.create(
            job_name='kkphim_backfill_phase4',
            current_page=12,
            total_pages=100,
            last_slug='cyberpunk-edgerunners',
            status='running',
            failed_pages_json='[3, 7]',
            failed_slugs_json='["bad-slug-1", "bad-slug-2"]',
        )
        cp.refresh_from_db()
        self.assertEqual(cp.status, 'running')
        self.assertEqual(cp.failed_pages_json, '[3, 7]')
        self.assertEqual(cp.failed_slugs_json, '["bad-slug-1", "bad-slug-2"]')
