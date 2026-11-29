import re
import unicodedata
import uuid

from django.contrib.auth.models import User
from django.db import models


def normalize_vietnamese_nfc(value):
    if value is None or not isinstance(value, str):
        return value
    return unicodedata.normalize('NFC', value)


MOVIE_NFC_TEXT_FIELDS = (
    'name', 'origin_name', 'description', 'genres', 'country', 'director',
    'quality_status', 'quality', 'lang', 'episode_current', 'episode_total',
    'schedule_note', 'seo_title', 'seo_description', 'seo_keywords',
)

HERO_VIDEO_STATUS_CHOICES = (
    ('NONE', 'Chưa có'),
    ('PENDING', 'Đang chờ'),
    ('PROCESSING', 'Đang xử lý'),
    ('READY', 'Sẵn sàng'),
    ('FAILED', 'Lỗi'),
)


def remove_accents(input_str: str) -> str:
    if not input_str:
        return ''
    nfkd_form = unicodedata.normalize('NFKD', str(input_str))
    res = "".join([c for c in nfkd_form if not unicodedata.combining(c)])
    return res.replace('đ', 'd').replace('Đ', 'D')


_MOVIE_TYPE_ALIASES = {
    'hoathinh': 'hoathinh',
    'hoat-hinh': 'hoathinh',
    'hoat_hinh': 'hoathinh',
    'anime': 'hoathinh',
    'animation': 'hoathinh',
    'tvshows': 'tvshows',
    'tvshow': 'tvshows',
    'tv-shows': 'tvshows',
    'tv-show': 'tvshows',
    'tv_shows': 'tvshows',
    'tv_show': 'tvshows',
    'series': 'series',
    'phim-bo': 'series',
    'phim_bo': 'series',
    'single': 'single',
    'movie': 'single',
    'phim-le': 'single',
    'phim_le': 'single',
}

_RESOLUTION_TOKEN_RE = re.compile(r'\b(?:360|480|540|720|1080|1440|2160|4320)p\b|\b[248]k\b', re.IGNORECASE)
_SINGLE_ONLY_STATUS_RE = re.compile(
    r'^(?:full(?:\s*hd|\s*sd|\s*vietsub|\s*thuyet\s*minh|\s*long\s*tieng)?'
    r'|hd|fhd|sd|cam|trailer|upcoming|sap\s*chieu|\s|\(|\)|-)+$',
    re.IGNORECASE,
)
_FRACTION_RE = re.compile(r'(?<!\d)(\d{1,4})\s*/\s*(\d{1,4})(?!\d)')
_EP_MARKER_RE = re.compile(r'(?:\btap\b|\bepisode\b|\bep\.?)\s*(\d{1,4})(?:\s*[-–~]\s*(\d{1,4}))?\b')
_COUNT_BEFORE_TAP_RE = re.compile(r'\b(\d{1,4})\s*tap\b')
_SEASON_EP_RE = re.compile(r'\bs\d{1,2}\s*e(\d{1,4})\b')


def _parse_episode_int(value) -> int:
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    text = str(value).strip()
    if not text:
        return 0
    cleaned = _RESOLUTION_TOKEN_RE.sub('', text)
    m = re.search(r'(\d{1,5})', cleaned)
    return int(m.group(1)) if m else 0


def _extract_episode_count_from_current(episode_current) -> int:
    text = str(episode_current or '').strip()
    if not text:
        return 0
    unaccented = remove_accents(text).lower()
    cleaned = _RESOLUTION_TOKEN_RE.sub('', unaccented)
    if _SINGLE_ONLY_STATUS_RE.fullmatch(cleaned):
        return 0

    counts = []
    for m in _FRACTION_RE.finditer(cleaned):
        counts.append(int(m.group(1)))
        counts.append(int(m.group(2)))
    for m in _EP_MARKER_RE.finditer(cleaned):
        counts.append(int(m.group(1)))
        if m.group(2):
            counts.append(int(m.group(2)))
    for m in _COUNT_BEFORE_TAP_RE.finditer(cleaned):
        counts.append(int(m.group(1)))
    for m in _SEASON_EP_RE.finditer(cleaned):
        counts.append(int(m.group(1)))

    return max(counts) if counts else 0


def resolve_movie_classification(
    raw_type,
    episode_current='',
    episode_total=0,
    actual_max_eps=0,
    genres='',
) -> tuple[str, bool]:
    """
    Resolve canonical `(normalized_type, is_single_movie)` for a Movie.

    Prevents multi-episode series/anime (e.g. `episode_current="Hoàn Tất (10/10)"`
    or `episode_total > 1`) from being locked into `type='single'` / `isMovie=True`.
    """
    raw = str(raw_type or '').strip().lower()
    normalized_type = _MOVIE_TYPE_ALIASES.get(raw, raw)

    ep_total_num = _parse_episode_int(episode_total)
    actual_eps_num = _parse_episode_int(actual_max_eps)
    ep_current_num = _extract_episode_count_from_current(episode_current)
    has_multi_episode_evidence = (
        ep_total_num > 1 or actual_eps_num > 1 or ep_current_num > 1
    )

    genres_nfc = normalize_vietnamese_nfc(str(genres or '')).lower()
    genres_unaccent = remove_accents(genres_nfc)
    is_animation_genre = (
        'hoạt hình' in genres_nfc
        or 'hoat hinh' in genres_unaccent
        or 'anime' in genres_unaccent
    )

    if has_multi_episode_evidence:
        is_single = False
        if normalized_type in ('single', ''):
            normalized_type = 'hoathinh' if is_animation_genre else 'series'
    elif normalized_type in ('series', 'tvshows', 'hoathinh'):
        is_single = False
    else:
        if not normalized_type:
            normalized_type = 'single'
        is_single = True

    return normalized_type, is_single


class Category(models.Model):
    KIND_CHOICES = (
        ('category', 'Danh mục chính'),
        ('genre', 'Thể loại phim'),
        ('country', 'Quốc gia'),
    )
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    name = models.CharField(max_length=150, db_index=True)
    slug = models.SlugField(max_length=200, unique=True, db_index=True)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default='genre')
    order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True)
    show_on_home = models.BooleanField(default=True)
    createdAt = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['order', 'name']

    def __str__(self):
        return f"{self.name} ({self.kind})"


class Actor(models.Model):
    ROLE_CHOICES = (
        ('actor', 'Diễn viên'),
        ('director', 'Đạo diễn'),
        ('both', 'Diễn viên & Đạo diễn'),
    )
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=200, null=True, blank=True, db_index=True)
    slug = models.SlugField(max_length=250, null=True, blank=True, db_index=True)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='actor')
    birth = models.CharField(max_length=200, null=True, blank=True)
    sex = models.BooleanField(null=True, blank=True)
    image = models.ImageField(null=True, blank=True, default='/placeholder.png')
    avatar_url = models.CharField(max_length=500, null=True, blank=True)
    avatar_checked_at = models.DateTimeField(null=True, blank=True)
    has_real_avatar = models.BooleanField(default=False, db_index=True)
    movie_count = models.IntegerField(default=0, db_index=True)
    tmdb_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
    bio = models.TextField(null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    createdAt = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name or str(self._id)


class Movie(models.Model):
    STREAM_TYPE_CHOICES = (
        ('hls', 'Luồng phát trực tiếp (.m3u8)'),
        ('embed', 'Trình phát nhúng (Embed Player)'),
        ('mp4', 'Video trực tiếp (.mp4)'),
    )
    AGE_RATING_CHOICES = (
        ('P', 'P - Phổ biến mọi lứa tuổi'),
        ('K', 'K - Khán giả dưới 13 tuổi có người giám hộ'),
        ('T13', 'T13 - Khán giả từ đủ 13 tuổi'),
        ('T16', 'T16 - Khán giả từ đủ 16 tuổi'),
        ('T18', 'T18 - Khán giả từ đủ 18 tuổi'),
    )
    STATUS_CHOICES = (
        ('ongoing', 'Đang phát sóng'),
        ('completed', 'Đã hoàn tất'),
        ('upcoming', 'Sắp chiếu'),
    )
    SYNC_STATUS_CHOICES = (
        ('OK', 'Đủ tập'),
        ('INCOMPLETE', 'Thiếu tập'),
        ('FAILED', 'Lỗi đồng bộ'),
        ('PENDING', 'Chờ xử lý'),
        ('TRAILER_ONLY', 'Chỉ có trailer'),
        ('SYNCING', 'Đang đồng bộ'),
    )
    HERO_VIDEO_STATUS_CHOICES = HERO_VIDEO_STATUS_CHOICES

    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=200, null=True, blank=True, db_index=True)
    slug = models.CharField(max_length=250, null=True, blank=True, unique=True, db_index=True)
    origin_name = models.CharField(max_length=250, null=True, blank=True, db_index=True)
    tmdb_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
    imdb_id = models.CharField(max_length=50, null=True, blank=True, db_index=True)
    image = models.ImageField(null=True, blank=True, default='/placeholder.png')
    poster_url = models.CharField(max_length=500, null=True, blank=True)
    thumb_url = models.CharField(max_length=500, null=True, blank=True)
    backdrop_url = models.CharField(max_length=500, null=True, blank=True)
    hero_backdrop_url = models.CharField(max_length=500, null=True, blank=True)
    card_backdrop_url = models.CharField(max_length=500, null=True, blank=True)
    title_logo_url = models.CharField(max_length=500, null=True, blank=True)
    hero_focal_x = models.PositiveSmallIntegerField(default=50)
    hero_focal_y = models.PositiveSmallIntegerField(default=20)
    tmdb_media_type = models.CharField(max_length=20, null=True, blank=True, default='movie', choices=(('movie', 'Movie'), ('tv', 'TV')))
    tmdb_enriched_at = models.DateTimeField(null=True, blank=True, db_index=True)
    backdrop_width = models.PositiveIntegerField(default=0)
    backdrop_height = models.PositiveIntegerField(default=0)
    backdrop_aspect_ratio = models.FloatField(default=0.0)
    backdrop_sharpness = models.FloatField(default=0.0, db_index=True)
    is_hero_eligible = models.BooleanField(default=False, db_index=True)
    backdrop_checked_at = models.DateTimeField(null=True, blank=True, db_index=True)
    backdrop_checked_url = models.CharField(max_length=500, blank=True, default="")
    hero_excluded = models.BooleanField(default=False, db_index=True)
    trailer_url = models.CharField(max_length=500, null=True, blank=True)
    hero_video_source_url = models.URLField(max_length=500, blank=True, default="")
    hero_video_desktop_url = models.URLField(max_length=1000, blank=True, default="")
    hero_video_mobile_url = models.URLField(max_length=1000, blank=True, default="")
    hero_video_duration = models.FloatField(default=0.0)
    hero_video_clip_start = models.IntegerField(default=0)
    hero_video_clip_length = models.IntegerField(default=35)
    hero_video_status = models.CharField(
        max_length=20,
        choices=HERO_VIDEO_STATUS_CHOICES,
        default='NONE',
        db_index=True,
    )
    hero_video_error = models.TextField(blank=True, default="")
    hero_video_updated_at = models.DateTimeField(null=True, blank=True)
    genres = models.CharField(max_length=200, null=True, blank=True, db_index=True)
    country = models.CharField(max_length=100, null=True, blank=True, default='Âu Mỹ', db_index=True)
    year = models.IntegerField(null=True, blank=True, default=2026, db_index=True)
    director = models.CharField(max_length=200, null=True, blank=True, default='Đang cập nhật')
    quality_status = models.CharField(max_length=50, null=True, blank=True, default='Full HD')
    labels_json = models.TextField(null=True, blank=True, default='["FHD","Vietsub"]')
    age_rating = models.CharField(max_length=20, choices=AGE_RATING_CHOICES, default='T16')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='completed')
    description = models.TextField(null=True, blank=True)
    actors = models.ManyToManyField(Actor, related_name='movie_actor', blank=True)
    directors = models.ManyToManyField(Actor, related_name='directed_movies', blank=True)
    categories = models.ManyToManyField(Category, related_name='movies', blank=True)
    releasedAt = models.DateField(null=True, blank=True)
    times = models.IntegerField(null=True, blank=True, default=120)
    url = models.CharField(max_length=500, null=True, blank=True)
    hls_url = models.CharField(max_length=500, null=True, blank=True)
    stream_type = models.CharField(max_length=20, choices=STREAM_TYPE_CHOICES, default='hls')
    qualities = models.CharField(max_length=100, null=True, blank=True, default='Auto,1080p,720p,360p')
    subtitles_json = models.TextField(null=True, blank=True, default='[]')
    is_encrypted = models.BooleanField(default=False)
    encryption_key_hex = models.CharField(max_length=64, null=True, blank=True)
    encryption_iv_hex = models.CharField(max_length=64, null=True, blank=True)
    source_provider = models.CharField(max_length=50, null=True, blank=True, default='local', db_index=True)
    isMovie = models.BooleanField(default=True, db_index=True)
    is_chieurap = models.BooleanField(default=False, db_index=True)
    rating = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, default=5.0, db_index=True)
    tmdb_rating = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    numReviews = models.IntegerField(null=True, blank=True, default=0)
    views = models.IntegerField(null=True, blank=True, default=0, db_index=True)
    lock_metadata = models.BooleanField(default=False)
    total_episodes = models.IntegerField(null=True, blank=True, default=0)
    schedule_weekdays = models.CharField(max_length=100, null=True, blank=True, default='')
    schedule_time = models.CharField(max_length=20, null=True, blank=True, default='')
    schedule_note = models.CharField(max_length=255, null=True, blank=True, default='')
    seo_title = models.CharField(max_length=255, null=True, blank=True)
    seo_description = models.TextField(null=True, blank=True)
    seo_keywords = models.CharField(max_length=500, null=True, blank=True)
    normalized_key = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    release_year = models.IntegerField(null=True, blank=True, db_index=True)
    view_total = models.BigIntegerField(default=0, db_index=True)
    view_day = models.IntegerField(default=0, db_index=True)
    view_week = models.IntegerField(default=0, db_index=True)
    view_month = models.IntegerField(default=0, db_index=True)
    search_text = models.TextField(blank=True, default='')
    is_published = models.BooleanField(default=True, db_index=True)
    is_featured = models.BooleanField(default=False, db_index=True)
    episode_current = models.CharField(max_length=100, null=True, blank=True, default='')
    episode_total = models.CharField(max_length=100, null=True, blank=True, default='')
    episode_total_num = models.IntegerField(default=0, db_index=True)
    source_modified_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_synced_at = models.DateTimeField(null=True, blank=True, db_index=True)
    sync_status = models.CharField(
        max_length=20,
        choices=SYNC_STATUS_CHOICES,
        default='OK',
        db_index=True,
    )
    sync_error = models.TextField(blank=True, default='')
    quality = models.CharField(max_length=50, null=True, blank=True, default='FHD')
    lang = models.CharField(max_length=50, null=True, blank=True, default='Vietsub')
    type = models.CharField(max_length=20, default='single', db_index=True)
    createdAt = models.DateTimeField(auto_now_add=True, db_index=True)
    updatedAt = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-createdAt']
        indexes = [
            models.Index(fields=['isMovie', '-createdAt']),
            models.Index(fields=['country', '-createdAt']),
            models.Index(fields=['year', '-createdAt']),
            models.Index(fields=['-views', '-rating'], name='idx_movie_views_rating'),
            models.Index(fields=['isMovie', '-views', '-createdAt'], name='idx_movie_type_views_created'),
            models.Index(fields=['status', '-createdAt'], name='idx_movie_status_created'),
            models.Index(fields=['status', 'last_synced_at'], name='idx_movie_status_synced'),
            models.Index(fields=['-updatedAt'], name='idx_movie_updated_at'),
            models.Index(fields=['is_published', 'is_featured', '-createdAt'], name='idx_movie_pub_feat'),
            models.Index(fields=['is_published', 'type', '-view_total'], name='idx_mv_pub_type_views'),
            models.Index(fields=['is_published', 'country', '-view_total'], name='idx_mv_pub_ctry_views'),
            models.Index(fields=['is_published', 'year', '-createdAt'], name='idx_mv_pub_yr_created'),
            models.Index(fields=['is_published', '-views'], name='idx_mv_pub_views'),
            models.Index(fields=['is_published', '-source_modified_at'], name='idx_mv_pub_src_mod'),
            models.Index(fields=['is_published', '-numReviews', '-views'], name='idx_mv_pub_rev_views'),
            models.Index(fields=['is_published', '-rating', '-numReviews'], name='idx_mv_pub_rating_rev'),
        ]

    @property
    def title(self):
        return self.name or ''

    @title.setter
    def title(self, val):
        self.name = val

    def save(self, *args, **kwargs):
        for field_name in MOVIE_NFC_TEXT_FIELDS:
            val = getattr(self, field_name, None)
            if isinstance(val, str):
                setattr(self, field_name, normalize_vietnamese_nfc(val))
        episode_total_evidence = max(
            _parse_episode_int(self.episode_total_num),
            _parse_episode_int(self.total_episodes),
            _parse_episode_int(self.episode_total),
        )
        resolved_type, is_single = resolve_movie_classification(
            self.type,
            self.episode_current,
            episode_total_evidence,
            0,
            self.genres,
        )
        self.type = resolved_type
        self.isMovie = is_single
        if not self.release_year and self.year:
            self.release_year = self.year
        elif not self.year and self.release_year:
            self.year = self.release_year
        if not self.view_total and self.views:
            self.view_total = self.views
        elif not self.views and self.view_total:
            self.views = self.view_total
        base_name = self.origin_name or self.name or ''
        clean_name = remove_accents(base_name).lower().strip()
        clean_name = re.sub(r'[^a-z0-9]+', '_', clean_name).strip('_')
        self.normalized_key = f"{clean_name}_{self.release_year or self.year or 0}"
        unaccent_name = remove_accents(self.name or '')
        self.search_text = normalize_vietnamese_nfc(
            f"{self.name or ''} {unaccent_name} {self.origin_name or ''} {self.director or ''} {self.genres or ''}".strip().lower()
        )
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name or str(self._id)


class Collection(models.Model):
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=250, unique=True, db_index=True)
    description = models.TextField(blank=True, null=True)
    cover_url = models.CharField(max_length=500, blank=True, null=True)
    is_featured = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True, db_index=True)
    order = models.IntegerField(default=0)
    movies = models.ManyToManyField(Movie, related_name='collections', blank=True)
    createdAt = models.DateTimeField(auto_now_add=True)
    updatedAt = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['order', '-createdAt']

    def __str__(self):
        return self.name


class EpisodeServer(models.Model):
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='episode_servers')
    server_node = models.ForeignKey('core.ServerNode', null=True, blank=True, on_delete=models.PROTECT, related_name='episode_servers')
    audio_type = models.CharField(max_length=32, default='Vietsub', db_index=True)
    server_name = models.CharField(max_length=100)
    server_slug = models.CharField(max_length=100, blank=True, default='', db_index=True)
    m3u8_url = models.CharField(max_length=1000, blank=True, default='')
    embed_url = models.CharField(max_length=1000, blank=True, default='')
    source_provider = models.CharField(max_length=50, default='kkphim', db_index=True)
    priority = models.IntegerField(default=1)
    is_active = models.BooleanField(default=True)
    createdAt = models.DateTimeField(auto_now_add=True)
    updatedAt = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['priority', 'server_name']
        indexes = [
            models.Index(fields=['movie', 'is_active', 'priority']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['movie', 'server_node', 'audio_type'],
                name='uniq_ep_srv_movie_node_audio',
            ),
        ]

    def __str__(self):
        return f"{self.server_name} ({self.source_provider}) - {self.movie.name if self.movie else ''}"


class Episode(models.Model):
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, null=False, blank=False)
    server = models.ForeignKey(EpisodeServer, on_delete=models.CASCADE, null=True, blank=True, related_name='episodes')
    server_node = models.ForeignKey('core.ServerNode', null=True, blank=True, on_delete=models.PROTECT, related_name='node_episodes')
    audio_type = models.CharField(max_length=32, default='Vietsub', db_index=True)
    season = models.IntegerField(default=1)
    number = models.IntegerField(null=True, blank=True, default=1)
    name = models.CharField(max_length=200, null=True, blank=True, default='Tập 1')
    slug = models.CharField(max_length=100, blank=True, default='', db_index=True)
    thumbnail_url = models.CharField(max_length=500, null=True, blank=True)
    server_name = models.CharField(max_length=100, null=True, blank=True, default='Vietsub')
    server_kind = models.CharField(max_length=20, default='vip', db_index=True)  # vip, hls, embed, mp4
    stream_type = models.CharField(max_length=20, default='hls')
    url = models.CharField(max_length=500, null=True, blank=True)
    hls_url = models.URLField(max_length=1000, blank=True, null=True)
    raw_m3u8_url = models.CharField(max_length=1000, blank=True, default='')
    embed_url = models.CharField(max_length=1000, blank=True, default='')
    subtitle_vtt_url = models.CharField(max_length=1000, blank=True, default='')
    encryption_key_hex = models.CharField(max_length=64, blank=True, null=True)
    encryption_iv_hex = models.CharField(max_length=64, blank=True, null=True)
    subtitles_json = models.TextField(null=True, blank=True, default='[]')
    audio_tracks_json = models.TextField(null=True, blank=True, default='[]')
    outro_start = models.FloatField(null=True, blank=True)
    duration = models.FloatField(null=True, blank=True)
    priority = models.IntegerField(default=1)
    is_active = models.BooleanField(default=True, db_index=True)
    is_manual = models.BooleanField(default=False)
    is_broken = models.BooleanField(default=False, db_index=True)
    createdAt = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['season', 'number', 'priority', 'server_name']
        indexes = [
            models.Index(fields=['movie', 'is_active', 'number']),
            models.Index(fields=['movie', 'is_active', 'is_broken', 'number'], name='idx_ep_movie_act_brk_num'),
            models.Index(fields=['movie', 'season', 'number']),
            models.Index(fields=['server', 'slug']),
            models.Index(fields=['is_broken']),
            models.Index(fields=['-createdAt'], name='idx_episode_created_at'),
            models.Index(fields=['server_node', 'updated_at'], name='idx_ep_node_updated'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['movie', 'server_node', 'audio_type', 'season', 'slug'],
                name='uniq_ep_movie_node_audio_slug',
            ),
            models.UniqueConstraint(
                fields=['movie', 'audio_type', 'season', 'slug'],
                condition=models.Q(server_node__isnull=True),
                name='uniq_ep_legacy_null_node_slug',
            ),
            models.UniqueConstraint(
                fields=['movie', 'server_node', 'audio_type', 'season', 'number'],
                name='uniq_ep_node_audio_season_num',
            ),
        ]

    def save(self, *args, **kwargs):
        is_adding = self._state.adding
        clean_slug = str(self.slug or '').strip()
        if not clean_slug:
            self.slug = f"tap-{self.number or 1}"
        else:
            self.slug = clean_slug
        if not self.raw_m3u8_url and self.hls_url:
            self.raw_m3u8_url = self.hls_url
        elif not self.hls_url and self.raw_m3u8_url:
            self.hls_url = self.raw_m3u8_url

        raw_audio = str(self.audio_type or '').strip()
        if self.server:
            if not self.server_name:
                self.server_name = self.server.server_name
            if self.server_node_id is None and self.server.server_node_id is not None:
                self.server_node_id = self.server.server_node_id
            # Only auto-inherit server.audio_type when audio_type is empty OR on initial creation with default Vietsub
            if (not raw_audio or (is_adding and raw_audio.lower() == 'vietsub')) and getattr(self.server, 'audio_type', ''):
                srv_audio = str(self.server.audio_type or '').strip()
                if srv_audio and (not raw_audio or srv_audio.lower() != 'vietsub'):
                    self.audio_type = srv_audio
                    raw_audio = srv_audio

        if not raw_audio or (is_adding and raw_audio.lower() == 'vietsub'):
            from core.services.cdn_rewriter import normalize_audio_type
            hint = self.server_name or (self.server.server_name if self.server else '')
            if hint:
                norm_audio, _ = normalize_audio_type(hint)
                if not raw_audio or norm_audio != 'Vietsub':
                    self.audio_type = norm_audio
            elif not raw_audio:
                self.audio_type = 'Vietsub'
        else:
            self.audio_type = raw_audio
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.movie.name if self.movie else 'Movie'} - S{self.season}E{self.number} ({self.audio_type})"


class SlugRedirect(models.Model):
    id = models.UUIDField(default=uuid.uuid4, primary_key=True, editable=False)
    old_slug = models.CharField(max_length=255, unique=True, db_index=True)
    new_slug = models.CharField(max_length=255, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'slug_redirects'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.old_slug} -> {self.new_slug}"


class ExternalMovieMapping(models.Model):
    """
    Per-provider mapping between a canonical local `Movie` and an upstream `ServerNode`'s
    external slug/id, sync health, episode count, and sweep stability counters.
    Eliminates cross-provider slug collisions and prevents one provider's 404 from
    poisoning `Movie.sync_status` or overwriting primary metadata.
    """
    SYNC_STATUS_CHOICES = (
        ('OK', 'Đồng bộ thành công'),
        ('INCOMPLETE', 'Thiếu tập'),
        ('FAILED', 'Lỗi đồng bộ'),
        ('PENDING', 'Chờ xử lý'),
        ('TRAILER_ONLY', 'Chỉ có trailer'),
        ('NOT_FOUND', 'Không tồn tại trên nguồn'),
    )

    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='external_mappings')
    server_node = models.ForeignKey('core.ServerNode', on_delete=models.CASCADE, related_name='movie_mappings')
    external_slug = models.CharField(max_length=255, db_index=True)
    external_id = models.CharField(max_length=255, blank=True, default='', db_index=True)
    source_modified_at = models.DateTimeField(null=True, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    sync_status = models.CharField(max_length=24, choices=SYNC_STATUS_CHOICES, default='PENDING', db_index=True)
    episode_count = models.IntegerField(default=0)
    consecutive_unchanged_sweeps = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'external_movie_mappings'
        ordering = ['-updated_at']
        indexes = [
            models.Index(fields=['server_node', 'sync_status'], name='idx_extmap_node_status'),
            models.Index(fields=['movie', 'sync_status'], name='idx_extmap_movie_status'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['server_node', 'external_slug'],
                name='uniq_extmap_node_slug',
            ),
            models.UniqueConstraint(
                fields=['movie', 'server_node'],
                name='uniq_extmap_movie_node',
            ),
        ]

    def __str__(self):
        return f"{self.external_slug} -> {self.movie_id} ({self.server_node_id})"
