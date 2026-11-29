import logging
import uuid

from django.db import DatabaseError, OperationalError, models

from .movies import HERO_VIDEO_STATUS_CHOICES, Movie, normalize_vietnamese_nfc

logger = logging.getLogger(__name__)

HERO_BANNER_NFC_TEXT_FIELDS = (
    'title', 'subtitle', 'description', 'badge_text',
)


class HeroBannerSettings(models.Model):
    """
    Cấu hình quản lý trình chiếu Hero Banner toàn hệ thống (Singleton).
    """
    id = models.IntegerField(primary_key=True, default=1, editable=False)
    auto_swap_slides = models.BooleanField(default=True)
    swap_interval_sec = models.PositiveIntegerField(default=7)  # min 3, max 30
    auto_fill_enabled = models.BooleanField(default=True)
    max_hero_slides = models.PositiveIntegerField(default=5)  # min 1, max 10
    auto_scan_enabled = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hero_banner_settings'
        verbose_name = 'Hero Banner Settings'
        verbose_name_plural = 'Hero Banner Settings'

    def __str__(self):
        return f"HeroBannerSettings(auto_swap={self.auto_swap_slides}, fill={self.auto_fill_enabled}, max={self.max_hero_slides})"

    def save(self, *args, **kwargs):
        self.id = 1
        if self.swap_interval_sec < 3:
            self.swap_interval_sec = 3
        elif self.swap_interval_sec > 30:
            self.swap_interval_sec = 30
        if self.max_hero_slides < 1:
            self.max_hero_slides = 1
        elif self.max_hero_slides > 10:
            self.max_hero_slides = 10
        super().save(*args, **kwargs)
        try:
            from django.core.cache import cache
            cache.delete('public_hero_banners_v1')
        except Exception:
            pass

    @classmethod
    def get_settings(cls):
        try:
            obj = cls.objects.filter(id=1).first()
            if obj:
                return obj
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("HeroBannerSettings.get_settings read fallback: %s", exc)
            return cls(id=1)
        try:
            obj, _ = cls.objects.get_or_create(id=1)
            return obj
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("HeroBannerSettings.get_settings write fallback: %s", exc)
            return cls(id=1)

    @classmethod
    def get_solo(cls):
        return cls.get_settings()


class HeroBannerItem(models.Model):
    """
    Banner động Hero trên trang chủ, hỗ trợ tỷ lệ crop tùy chỉnh và video preview ngắn.
    """
    HERO_VIDEO_STATUS_CHOICES = HERO_VIDEO_STATUS_CHOICES

    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    movie = models.ForeignKey(Movie, on_delete=models.SET_NULL, null=True, blank=True, related_name='hero_banners', db_index=True)
    is_pinned = models.BooleanField(default=True)
    badge_text = models.CharField(max_length=60, blank=True, default="")
    subtitle = models.CharField(max_length=500, blank=True, default="")
    description = models.TextField(blank=True, default="")
    cta_link = models.CharField(max_length=2048, blank=True, default="")
    image_url = models.TextField(blank=True, default="")
    video_url = models.TextField(blank=True, default="")
    custom_image_url = models.CharField(max_length=2048, blank=True, default="")
    custom_image_file = models.CharField(max_length=128, blank=True, default="")
    image_focal_x = models.FloatField(default=50.0)  # 0 - 100%
    image_focal_y = models.FloatField(default=50.0)  # 0 - 100%
    image_scale = models.FloatField(default=1.0)  # 1.0 - 2.2
    title = models.CharField(max_length=255, blank=True, default="")
    custom_backdrop = models.CharField(max_length=2048, blank=True, default="")
    hero_backdrop_url = models.CharField(max_length=2048, blank=True, default="")
    hero_mobile_backdrop_url = models.CharField(max_length=1000, blank=True, default="")
    hero_tv_backdrop_url = models.CharField(max_length=1000, blank=True, default="")
    title_logo_url = models.CharField(max_length=2048, blank=True, default="")
    title_logo_x = models.FloatField(default=0.0)
    title_logo_y = models.FloatField(default=0.0)
    title_logo_scale = models.FloatField(default=1.0)
    hero_focal_x = models.PositiveSmallIntegerField(default=50)
    hero_focal_y = models.PositiveSmallIntegerField(default=20)
    crop_transform = models.JSONField(default=dict, blank=True)  # { scale: 1, offsetX: 0, offsetY: 0, aspectRatio: '21/9' }
    preview_video_url = models.CharField(max_length=2048, blank=True, default="")
    preview_file_name = models.CharField(max_length=128, blank=True, default="")
    preview_start_sec = models.FloatField(default=0.0)
    preview_duration_sec = models.FloatField(default=20.0)
    preview_start = models.FloatField(default=0.0)
    preview_end = models.FloatField(default=20.0)
    hero_video_source_url = models.URLField(max_length=500, blank=True, default="")
    hero_video_desktop_url = models.URLField(max_length=1000, blank=True, default="")
    hero_video_mobile_url = models.URLField(max_length=1000, blank=True, default="")
    hero_video_duration = models.FloatField(default=0.0)

    @property
    def hero_video_url(self) -> str:
        return self.hero_video_desktop_url or self.hero_video_mobile_url or ""

    @hero_video_url.setter
    def hero_video_url(self, value: str):
        val = str(value or "").strip()
        self.hero_video_desktop_url = val
        self.hero_video_mobile_url = val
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
    order = models.IntegerField(default=0, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hero_banner_items'
        ordering = ['order', '-created_at']
        indexes = [
            models.Index(fields=['is_active', 'order', '-created_at'], name='idx_hero_act_ord_created'),
        ]

    def save(self, *args, **kwargs):
        for field_name in HERO_BANNER_NFC_TEXT_FIELDS:
            val = getattr(self, field_name, None)
            if isinstance(val, str):
                setattr(self, field_name, normalize_vietnamese_nfc(val))

        img_url = (self.image_url or "").strip()
        cust_bg = (self.custom_backdrop or "").strip()
        hero_bg = (self.hero_backdrop_url or "").strip()
        vid_url = (self.video_url or "").strip()
        prev_vid = (self.preview_video_url or "").strip()

        update_fields = kwargs.get('update_fields')
        if update_fields is None:
            if img_url and not cust_bg:
                self.custom_backdrop = img_url[:2048]
                cust_bg = self.custom_backdrop
            elif cust_bg and not img_url:
                self.image_url = cust_bg
                img_url = cust_bg
            elif hero_bg and not img_url and not cust_bg:
                self.image_url = hero_bg
                self.custom_backdrop = hero_bg[:2048]
                img_url = hero_bg
                cust_bg = self.custom_backdrop

            if not hero_bg and (img_url or cust_bg):
                self.hero_backdrop_url = (img_url or cust_bg)[:2048]

            if vid_url and not prev_vid:
                self.preview_video_url = vid_url[:2048]
            elif prev_vid and not vid_url:
                self.video_url = prev_vid
        else:
            uf = list(update_fields)
            uf_set = set(uf)

            # Sync only from explicitly updated image/video fields so fields cleared to "" are never resurrected.
            if 'image_url' in uf_set:
                if 'custom_backdrop' not in uf_set:
                    self.custom_backdrop = img_url[:2048]
                    uf.append('custom_backdrop')
                if 'hero_backdrop_url' not in uf_set:
                    self.hero_backdrop_url = img_url[:2048]
                    uf.append('hero_backdrop_url')
            elif 'custom_backdrop' in uf_set:
                self.image_url = cust_bg
                uf.append('image_url')
                if 'hero_backdrop_url' not in uf_set:
                    self.hero_backdrop_url = cust_bg[:2048]
                    uf.append('hero_backdrop_url')
            elif 'hero_backdrop_url' in uf_set:
                self.image_url = hero_bg
                uf.append('image_url')
                self.custom_backdrop = hero_bg[:2048]
                uf.append('custom_backdrop')

            if 'video_url' in uf_set and 'preview_video_url' not in uf_set:
                self.preview_video_url = vid_url[:2048]
                uf.append('preview_video_url')
            elif 'preview_video_url' in uf_set and 'video_url' not in uf_set:
                self.video_url = prev_vid
                uf.append('video_url')

            kwargs['update_fields'] = list(dict.fromkeys(uf))

        # Enforce CharField bounds to prevent PostgreSQL DataError
        if isinstance(self.custom_backdrop, str) and len(self.custom_backdrop) > 2048:
            self.custom_backdrop = self.custom_backdrop[:2048]
        if isinstance(self.hero_backdrop_url, str) and len(self.hero_backdrop_url) > 2048:
            self.hero_backdrop_url = self.hero_backdrop_url[:2048]
        if isinstance(self.hero_mobile_backdrop_url, str) and len(self.hero_mobile_backdrop_url) > 1000:
            self.hero_mobile_backdrop_url = self.hero_mobile_backdrop_url[:1000]
        if isinstance(self.hero_tv_backdrop_url, str) and len(self.hero_tv_backdrop_url) > 1000:
            self.hero_tv_backdrop_url = self.hero_tv_backdrop_url[:1000]
        if isinstance(self.preview_video_url, str) and len(self.preview_video_url) > 2048:
            self.preview_video_url = self.preview_video_url[:2048]

        try:
            clip_length = int(self.hero_video_clip_length or 35)
        except (TypeError, ValueError):
            clip_length = 35
        self.hero_video_clip_length = max(10, min(60, clip_length))

        try:
            clip_start = int(self.hero_video_clip_start or 0)
        except (TypeError, ValueError):
            clip_start = 0
        self.hero_video_clip_start = max(0, clip_start)

        super().save(*args, **kwargs)

    def __str__(self):
        return self.title or (self.movie.name if self.movie else str(self._id))


class PreviewTrimJob(models.Model):
    """
    Lưu vết và điều phối tác vụ cắt video preview cho Hero Banner bằng FFmpeg async worker.
    """
    STATUS_CHOICES = (
        ('PENDING', 'Pending'),
        ('PROCESSING', 'Processing'),
        ('COMPLETED', 'Completed'),
        ('FAILED', 'Failed'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hero_item = models.ForeignKey(HeroBannerItem, on_delete=models.CASCADE, related_name="trim_jobs")
    source_url = models.URLField(max_length=1000)
    start_sec = models.FloatField(default=0.0)
    duration_sec = models.FloatField(default=20.0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING', db_index=True)
    output_url = models.CharField(max_length=500, blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'preview_trim_jobs'
        ordering = ['-created_at']

    def __str__(self):
        return f"TrimJob {self.id} [{self.status}] - {self.hero_item_id}"
