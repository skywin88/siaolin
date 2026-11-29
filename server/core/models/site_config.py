import logging
import uuid

from django.db import DatabaseError, OperationalError, models

logger = logging.getLogger(__name__)

# ==============================================================================
# SINGLE DESIGN SYSTEM & APPEARANCE STUDIO MODELS
# ==============================================================================

THEME_PRESET_CHOICES = (
    ('midnight_slate', 'Midnight Slate'),
    ('obsidian_cinema', 'Obsidian Cinema'),
    ('deep_indigo', 'Deep Indigo'),
    ('warm_charcoal', 'Warm Charcoal'),
    ('nordic_graphite', 'Nordic Graphite'),
)

LOGIN_MODE_CHOICES = (
    ('custom_backdrop', 'Custom Backdrop'),
    ('poster_wall', 'Poster Wall'),
)

SPOTLIGHT_MODE_CHOICES = (
    ('auto_genre', 'Auto Genre'),
    ('manual_curated', 'Manual Curated'),
)

COMMUNITY_TIME_RANGE_CHOICES = (
    ('today', 'Hôm nay'),
    ('7d', '7 ngày qua'),
    ('30d', '30 ngày qua'),
)

SITE_THEME_PRESETS = {
    'midnight_slate': {
        'id': 'midnight_slate',
        'name': 'Midnight Slate',
        'bg_base': '#191b24',
        'bg_surface': '#222533',
        'bg_elevated': '#2a2e40',
        'border_subtle': 'rgba(255, 255, 255, 0.08)',
        'accent': '#ff5e1a',
    },
    'obsidian_cinema': {
        'id': 'obsidian_cinema',
        'name': 'Obsidian Cinema',
        'bg_base': '#0d0e12',
        'bg_surface': '#15171e',
        'bg_elevated': '#1d202a',
        'border_subtle': 'rgba(255, 255, 255, 0.06)',
        'accent': '#e50914',
    },
    'deep_indigo': {
        'id': 'deep_indigo',
        'name': 'Deep Indigo',
        'bg_base': '#0b0f19',
        'bg_surface': '#121829',
        'bg_elevated': '#1c2438',
        'border_subtle': 'rgba(255, 255, 255, 0.08)',
        'accent': '#6366f1',
    },
    'warm_charcoal': {
        'id': 'warm_charcoal',
        'name': 'Warm Charcoal',
        'bg_base': '#171514',
        'bg_surface': '#211e1c',
        'bg_elevated': '#2c2825',
        'border_subtle': 'rgba(255, 255, 255, 0.07)',
        'accent': '#f59e0b',
    },
    'nordic_graphite': {
        'id': 'nordic_graphite',
        'name': 'Nordic Graphite',
        'bg_base': '#14181d',
        'bg_surface': '#1b2229',
        'bg_elevated': '#252e37',
        'border_subtle': 'rgba(255, 255, 255, 0.08)',
        'accent': '#06b6d4',
    },
}


class SystemSetting(models.Model):
    key = models.CharField(max_length=100, unique=True, primary_key=True)
    value = models.TextField(blank=True, null=True)
    description = models.CharField(max_length=255, blank=True, null=True)
    updatedAt = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.key


class SiteAppearanceConfig(models.Model):
    """
    Cấu hình giao diện và Single Design System toàn trang web (Theme Tokens & Login Branding).
    """
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    theme_preset = models.CharField(max_length=50, default='midnight_slate', choices=THEME_PRESET_CHOICES)
    bg_base = models.CharField(max_length=30, default='#191b24')
    bg_surface = models.CharField(max_length=30, default='#222533')
    bg_elevated = models.CharField(max_length=30, default='#2a2e40')
    border_subtle = models.CharField(max_length=40, default='rgba(255, 255, 255, 0.08)')
    accent = models.CharField(max_length=30, default='#ff5e1a')
    login_mode = models.CharField(max_length=30, default='custom_backdrop', choices=LOGIN_MODE_CHOICES)
    login_backdrop_url = models.URLField(max_length=500, blank=True, default='')
    login_overlay_darkness = models.FloatField(default=0.65)  # 0.40 to 0.85
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'site_appearance_config'
        verbose_name = 'Site Appearance Config'
        verbose_name_plural = 'Site Appearance Configs'

    def __str__(self):
        return f"SiteAppearanceConfig ({self.theme_preset})"

    @classmethod
    def get_solo(cls):
        """Trả về bản ghi active duy nhất hoặc tự khởi tạo nếu chưa có (an toàn khi DB chỉ đọc)."""
        try:
            config = cls.objects.filter(is_active=True).first()
            if not config:
                config = cls.objects.first()
            if config:
                return config
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("SiteAppearanceConfig.get_solo read fallback: %s", exc)
            return cls()
        try:
            return cls.objects.create()
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("SiteAppearanceConfig.get_solo write fallback: %s", exc)
            return cls()


class SpotlightConfig(models.Model):
    """
    Cấu hình tiêu điểm điện ảnh (Spotlight) trên trang chủ.
    Hỗ trợ chế độ tự động theo thể loại (auto_genre) hoặc tuyển chọn thủ công (manual_curated).
    """
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    section_title = models.CharField(max_length=255, default='Tiêu Điểm Điện Ảnh')
    mode = models.CharField(max_length=30, default='manual_curated', choices=SPOTLIGHT_MODE_CHOICES)
    selected_genre = models.CharField(max_length=100, blank=True, default='')
    movie_ids = models.JSONField(default=list, blank=True)  # List movie UUIDs/IDs
    is_active = models.BooleanField(default=True, db_index=True)
    position_order = models.IntegerField(default=1)

    class Meta:
        db_table = 'spotlight_configs'
        ordering = ['position_order']

    def __str__(self):
        return f"{self.section_title} ({self.mode})"

    @classmethod
    def get_solo(cls):
        try:
            cfg = cls.objects.filter(is_active=True).order_by('position_order').first()
            if not cfg:
                cfg = cls.objects.first()
            if cfg:
                return cfg
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("SpotlightConfig.get_solo read fallback: %s", exc)
            return cls()
        try:
            return cls.objects.create()
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("SpotlightConfig.get_solo write fallback: %s", exc)
            return cls()


class CommunitySectionConfig(models.Model):
    """
    Cấu hình hiển thị cộng đồng và đánh giá nổi bật trên trang chủ.
    """
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    is_enabled = models.BooleanField(default=True)
    time_range = models.CharField(max_length=20, default='7d', choices=COMMUNITY_TIME_RANGE_CHOICES)
    pinned_review_ids = models.JSONField(default=list, blank=True)
    filtered_keywords = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = 'community_section_config'
        verbose_name = 'Community Section Config'

    def __str__(self):
        return f"Community Section (Enabled: {self.is_enabled}, Range: {self.time_range})"

    @classmethod
    def get_solo(cls):
        try:
            cfg = cls.objects.first()
            if cfg:
                return cfg
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("CommunitySectionConfig.get_solo read fallback: %s", exc)
            return cls()
        try:
            return cls.objects.create()
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("CommunitySectionConfig.get_solo write fallback: %s", exc)
            return cls()


def default_footer_social_links():
    return {
        "facebook": "",
        "tiktok": "",
        "youtube": "",
        "telegram": "",
        "zalo": "",
    }


def default_footer_columns():
    return [
        {
            "title": "VỀ MEOPHIM",
            "items": [
                {"label": "Giới thiệu nền tảng", "href": "/about", "is_visible": True},
                {"label": "Tuyển dụng", "href": "/about?tab=recruitment", "is_visible": True},
                {"label": "Liên hệ hợp tác", "href": "/about?tab=contact", "is_visible": True},
                {"label": "Liên hệ quảng cáo", "href": "/about?tab=ads", "is_visible": True},
            ],
        },
        {
            "title": "DỊCH VỤ & THỂ LOẠI",
            "items": [
                {"label": "Phim Bộ Đặc Sắc", "href": "/loc-phim?type=series", "is_visible": True},
                {"label": "Phim Lẻ Chiếu Rạp", "href": "/loc-phim?type=single", "is_visible": True},
                {"label": "Anime & Hoạt Hình", "href": "/loc-phim?genre=Hoạt Hình", "is_visible": True},
                {"label": "Phim Chiếu Rạp Mới", "href": "/loc-phim?chieurap=1", "is_visible": True},
                {"label": "Phim Hành Động", "href": "/loc-phim?genre=Hành Động", "is_visible": True},
            ],
        },
        {
            "title": "QUY ĐỊNH & CHÍNH SÁCH",
            "items": [
                {"label": "Điều khoản sử dụng", "href": "/about?tab=tos", "is_visible": True},
                {"label": "Chính sách bảo mật", "href": "/about?tab=privacy", "is_visible": True},
                {"label": "Khiếu nại bản quyền DMCA", "href": "/about?tab=dmca", "is_visible": True},
                {"label": "Chính sách Cookie", "href": "/about?tab=cookies", "is_visible": True},
            ],
        },
    ]


class SiteFooterConfig(models.Model):
    """
    Cấu hình chân trang (Footer) động toàn hệ thống (Singleton).
    """
    id = models.IntegerField(primary_key=True, default=1, editable=False)
    tagline = models.CharField(
        max_length=500,
        default='Xem Phim HD Vietsub Miễn Phí Tốc Độ Cao',
    )
    social_links = models.JSONField(default=default_footer_social_links, blank=True)
    columns = models.JSONField(default=default_footer_columns, blank=True)
    apps_enabled = models.BooleanField(default=True)
    apps_title = models.CharField(max_length=200, default='Ứng dụng MeoPhim')
    apps_description = models.CharField(
        max_length=500,
        default='Tận hưởng trải nghiệm điện ảnh mọi lúc mọi nơi.',
    )
    app_store_url = models.CharField(max_length=500, blank=True, default='')
    google_play_url = models.CharField(max_length=500, blank=True, default='')
    smart_tv_url = models.CharField(max_length=500, blank=True, default='')
    support_title = models.CharField(
        max_length=200,
        default='TỔNG ĐÀI CHĂM SÓC KHÁCH HÀNG & HỖ TRỢ KỸ THUẬT',
    )
    support_subtitle = models.CharField(
        max_length=500,
        default='Giải đáp khiếu nại, báo lỗi luồng chiếu hoặc liên hệ hợp tác nội dung',
    )
    contact_email = models.CharField(max_length=200, blank=True, default='')
    contact_telegram = models.CharField(max_length=200, blank=True, default='')
    contact_hotline = models.CharField(max_length=100, blank=True, default='')
    contact_zalo = models.CharField(max_length=200, blank=True, default='')
    contact_facebook = models.CharField(max_length=200, blank=True, default='')
    copyright_text = models.CharField(
        max_length=500,
        default='© 2026 MeoPhim Entertainment. All rights reserved.',
    )
    dmca_text = models.CharField(
        max_length=500,
        default='Chuẩn FPT Play x Lucian Labs Design System - Tối ưu truyền phát trực tuyến tốc độ cao.',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'site_footer_config'
        verbose_name = 'Site Footer Config'
        verbose_name_plural = 'Site Footer Configs'

    def __str__(self):
        return f"SiteFooterConfig ({self.tagline[:40]})"

    def save(self, *args, **kwargs):
        self.id = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_config(cls):
        try:
            obj = cls.objects.filter(id=1).first()
            if obj:
                return obj
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("SiteFooterConfig.get_config read fallback: %s", exc)
            return cls(id=1)
        try:
            obj, _ = cls.objects.get_or_create(id=1)
            return obj
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("SiteFooterConfig.get_config write fallback: %s", exc)
            return cls(id=1)
