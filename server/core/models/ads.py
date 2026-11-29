import logging
import uuid

from django.contrib.auth.models import User
from django.db import DatabaseError, OperationalError, models

logger = logging.getLogger(__name__)


class Advertisement(models.Model):
    PLACEMENT_CHOICES = (
        ('sticky_left', 'Sticky Left (Cột dính bên trái)'),
        ('sticky_right', 'Sticky Right (Cột dính bên phải)'),
        ('sticky_bottom', 'Sticky Bottom (Thanh dính chân màn hình)'),
        ('sticky_top', 'Sticky Top (Thanh dính đầu trang)'),
        ('native_category', 'Native Category (Kẹp giữa danh mục/kệ phim)'),
        ('sponsor_strip', 'Sponsor Strip (Dải nhà tài trợ)'),
        ('hero_trigger', 'Hero Trigger (Nút / Banner kích hoạt tại Hero)'),
        ('hero_slide', 'Hero Slide (Slide quảng cáo riêng tại Hero)'),
        ('poster_badge', 'Poster Badge (Góc huy hiệu trên poster)'),
        ('player_preroll', 'Player Pre-roll (Trước khi phát video)'),
        ('player_midroll', 'Player Mid-roll (Giữa video)'),
        ('player_pause', 'Player Pause (Khi tạm dừng video)'),
        ('sidebar', 'Sidebar (Thanh bên 300x250)'),
        ('banner', 'Banner Header / In-page'),
        ('footer', 'Footer Banner'),
        ('popup', 'Popup / Modal'),
        # Backward compatibility choices
        ('header_banner', 'Top Banner Header (728x90)'),
        ('footer_banner', 'Banner chân trang (Footer Banner)'),
        ('catfish_bottom', 'Thanh dính chân trang (Catfish Bottom)'),
        ('floating_corner', 'Thẻ nổi góc màn hình (Floating Corner)'),
        ('watch_below_player', 'Banner dưới trình phát video (Watch Below Player)'),
        ('popup_overlay', 'Cửa sổ nổi giữa màn hình (Popup Overlay)'),
        ('native_infeed', 'Thẻ Tự Nhiên Giữa Kệ Phim (Native In-Feed)'),
        ('next_ep_card', 'Thẻ Ưu Đãi Dưới Player / Chuyển Tập'),
        ('player_postroll', 'Post-roll Video Quảng cáo sau phim'),
        ('player_overlay', 'Banner nổi trong trình phát video'),
        ('sidebar_banner', 'Sidebar Banner (300x250)'),
        ('popunder', 'Popunder (Cửa sổ bật ngầm)'),
        ('interstitial', 'Màn hình chờ chuyển cảnh (Interstitial)'),
    )
    POSITION_CHOICES = PLACEMENT_CHOICES
    MEDIA_TYPE_CHOICES = (
        ('image', 'Hình ảnh Banner (JPG/PNG/WebP)'),
        ('animated_image', 'Ảnh động (GIF/APNG)'),
        ('video', 'Video Quảng cáo (MP4/WebM/HLS)'),
        ('lottie', 'Lottie JSON Animation'),
        ('custom_html', 'Mã HTML Tùy Chỉnh'),
        ('iframe', 'Iframe Bảo Mật'),
        ('vast_xml', 'VAST / VPAID XML Ad Tag'),
        # Backward compatibility choices:
        ('html', 'Mã HTML nhúng'),
        ('script', 'Mã Javascript / Thẻ Script bên thứ ba'),
        ('vast', 'VAST / VPAID Video Ad Tag XML'),
        ('native_card', 'Thẻ Quảng cáo Tự nhiên (Native Card)'),
    )
    ANIMATION_PRESET_CHOICES = (
        ('none', 'Không hiệu ứng (None)'),
        ('glow_pulse', 'Phát sáng nhẹ (Glow Pulse)'),
        ('shimmer', 'Lấp lánh (Shimmer)'),
        ('shake', 'Rung nhẹ (Shake)'),
        ('hover_zoom', 'Phóng to khi rê chuột (Hover Zoom)'),
        ('custom_css', 'Tùy chỉnh CSS'),
    )
    DEVICE_TARGET_CHOICES = (
        ('all', 'Tất cả'),
        ('desktop', 'Máy tính (PC)'),
        ('mobile', 'Điện thoại (Mobile)'),
        ('tv', 'Smart TV'),
    )
    ALIGNMENT_CHOICES = (
        ('left', 'Trái'),
        ('center', 'Giữa'),
        ('right', 'Phải'),
    )
    CORNER_POSITION_CHOICES = (
        ('bottom_right', 'Góc dưới phải'),
        ('bottom_left', 'Góc dưới trái'),
    )
    OBJECT_FIT_CHOICES = (
        ('fill', 'Full Frame (Stretch)'),
        ('cover', 'Cover (Crop)'),
        ('contain', 'Contain (Original Ratio)'),
    )

    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    title = models.CharField(max_length=200)
    placement = models.CharField(max_length=50, choices=PLACEMENT_CHOICES, blank=True, default='banner', db_index=True)
    position = models.CharField(max_length=50, choices=PLACEMENT_CHOICES, default='header_banner', db_index=True)
    media_type = models.CharField(max_length=32, choices=MEDIA_TYPE_CHOICES, default='image')
    animation_preset = models.CharField(max_length=32, choices=ANIMATION_PRESET_CHOICES, default='none')
    custom_css_class = models.CharField(max_length=128, blank=True, default='')
    allow_close = models.BooleanField(default=True)
    open_in_new_tab = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    target_device = models.CharField(max_length=16, choices=DEVICE_TARGET_CHOICES, default='all', db_index=True)
    frequency_capping_minutes = models.IntegerField(default=0)
    slot_config = models.JSONField(default=dict, blank=True)
    media_url = models.CharField(max_length=1000, blank=True, null=True, help_text='Link hình ảnh hoặc link video MP4/M3U8')
    mobile_media_url = models.CharField(max_length=1000, blank=True, default='', help_text='Link hình ảnh/video riêng cho Mobile')
    tv_media_url = models.CharField(max_length=1000, blank=True, default='', help_text='Link hình ảnh/video riêng cho Smart TV')
    target_url = models.CharField(max_length=1000, blank=True, null=True, help_text='Link chuyển hướng khi người xem bấm vào')
    html_content = models.TextField(blank=True, null=True, help_text='Mã nhúng HTML nếu dùng loại HTML')
    script_url = models.CharField(max_length=1000, blank=True, null=True, help_text='Link Script quảng cáo')
    vast_url = models.CharField(max_length=1000, blank=True, null=True, help_text='Link XML VAST / VPAID')
    skip_delay_seconds = models.PositiveSmallIntegerField(default=5, help_text='Số giây người xem phải xem trước khi hiện nút Bỏ qua')
    midroll_at_seconds = models.IntegerField(default=600, help_text='Số giây bắt đầu phát midroll')
    hide_for_vip = models.BooleanField(default=True, help_text='Tự động miễn quảng cáo cho tài khoản VIP/Premium')
    device_target = models.CharField(max_length=16, choices=DEVICE_TARGET_CHOICES, default='all', db_index=True)
    size_preset = models.CharField(max_length=32, default='auto')
    object_fit = models.CharField(max_length=16, choices=OBJECT_FIT_CHOICES, default='contain')
    width_px = models.PositiveIntegerField(null=True, blank=True)
    height_px = models.PositiveIntegerField(null=True, blank=True)
    max_width_px = models.PositiveIntegerField(null=True, blank=True)
    alignment = models.CharField(max_length=16, choices=ALIGNMENT_CHOICES, default='center')
    corner_position = models.CharField(max_length=20, choices=CORNER_POSITION_CHOICES, default='bottom_right')
    offset_bottom_px = models.PositiveIntegerField(default=16)
    cta_text = models.CharField(max_length=80, blank=True, default='')
    badge_label = models.CharField(max_length=40, blank=True, default='Tài trợ')
    priority = models.PositiveSmallIntegerField(default=50)
    start_at = models.DateTimeField(null=True, blank=True)
    end_at = models.DateTimeField(null=True, blank=True)
    frequency_cap_per_session = models.PositiveSmallIntegerField(default=0)
    cooldown_minutes = models.PositiveIntegerField(default=0)
    exclude_paths = models.TextField(blank=True, default='/login,/register,/profile,/mralex')
    is_active = models.BooleanField(default=True)
    impressions = models.IntegerField(default=0)
    clicks = models.IntegerField(default=0)
    createdAt = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', '-priority', '-createdAt', '-_id']
        indexes = [
            models.Index(fields=['is_active', 'position', '-createdAt'], name='idx_ad_act_pos_created'),
            models.Index(fields=['is_active', 'placement', '-createdAt'], name='idx_ad_act_plc_created'),
            models.Index(fields=['is_active', '-priority', '-createdAt'], name='idx_ad_act_prio_cre'),
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._orig_placement = self.placement
        self._orig_position = self.position
        self._orig_target_device = self.target_device
        self._orig_device_target = self.device_target

    def save(self, *args, **kwargs):
        is_adding = self._state.adding

        # Sync placement <-> position without overwriting an explicit position with default placement='banner'
        if is_adding:
            placement_is_default = (self.placement == 'banner')
            position_is_default = (self.position == 'header_banner')
            if self.position and not position_is_default and placement_is_default:
                self.placement = self.position
            elif self.placement and not placement_is_default and position_is_default:
                self.position = self.placement
            elif self.placement and not self.position:
                self.position = self.placement
            elif self.position and not self.placement:
                self.placement = self.position
            elif placement_is_default and position_is_default:
                # Both fields stayed at their column defaults ('banner' vs 'header_banner');
                # keep the canonical header_banner position rather than silently downgrading to 'banner'.
                self.placement = self.position
        else:
            orig_placement = getattr(self, '_orig_placement', self.placement)
            orig_position = getattr(self, '_orig_position', self.position)
            placement_changed = (self.placement != orig_placement)
            position_changed = (self.position != orig_position)
            if position_changed and not placement_changed and self.position:
                self.placement = self.position
            elif placement_changed and not position_changed and self.placement:
                self.position = self.placement
            elif placement_changed and position_changed:
                if self.placement and self.placement != self.position:
                    self.position = self.placement
            elif self.placement and not self.position:
                self.position = self.placement
            elif self.position and not self.placement:
                self.placement = self.position

        # Standardize target_device <-> device_target
        if self.target_device != getattr(self, '_orig_target_device', self.target_device):
            self.device_target = self.target_device or 'all'
        elif self.device_target != getattr(self, '_orig_device_target', self.device_target):
            self.target_device = self.device_target or 'all'
        else:
            eff_dev = self.target_device or self.device_target or 'all'
            self.target_device = self.device_target = eff_dev

        super().save(*args, **kwargs)
        self._orig_placement = self.placement
        self._orig_position = self.position
        self._orig_target_device = self.target_device
        self._orig_device_target = self.device_target

    def __str__(self):
        return f"{self.title} ({self.placement or self.position})"


class PromoBanner(models.Model):
    placement_key = models.CharField(max_length=64, unique=True, db_index=True)
    badge_text = models.CharField(max_length=120, blank=True, default='')
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, default='')
    perks = models.JSONField(default=list, blank=True)
    primary_cta_text = models.CharField(max_length=100, default='Nâng cấp VIP ngay')
    primary_cta_url = models.CharField(max_length=500, default='/profile?tab=vip')
    secondary_cta_text = models.CharField(max_length=100, blank=True, default='')
    secondary_cta_url = models.CharField(max_length=500, blank=True, default='/profile?tab=vip')
    image_url = models.CharField(max_length=500, blank=True, default='')
    linked_movie_id = models.UUIDField(null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'promo_banners'
        ordering = ['-created_at']
        verbose_name = 'Promo Banner'
        verbose_name_plural = 'Promo Banners'

    def __str__(self):
        return f"{self.placement_key} - {self.title}"

    @classmethod
    def seed_default_home_vip_promo(cls):
        """Seed default 'home_vip_promo' banner if missing (read-first & safe on read-only DB)."""
        defaults = {
            'badge_text': 'ƯU ĐÃI VIP ĐẶC QUYỀN',
            'title': 'Trải nghiệm xem phim không giới hạn cùng MeoPhim VIP',
            'description': 'Mở khóa toàn bộ kho phim 4K HDR, âm thanh vòm Dolby Atmos, không quảng cáo và tốc độ truyền phát ưu tiên cao nhất.',
            'perks': [
                'Chất lượng hình ảnh 4K Ultra HD & Dolby Vision',
                'Không quảng cáo ngắt quãng trải nghiệm',
                'Xem sớm các bom tấn rạp độc quyền',
                'Tải phim xem offline không giới hạn',
            ],
            'primary_cta_text': 'Nâng cấp VIP ngay',
            'primary_cta_url': '/profile?tab=vip',
            'secondary_cta_text': 'Tìm hiểu thêm',
            'secondary_cta_url': '/profile?tab=vip',
            'image_url': '',
            'is_active': True,
        }
        try:
            existing = cls.objects.filter(placement_key='home_vip_promo').first()
            if existing:
                return existing, False
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("PromoBanner.seed_default_home_vip_promo read fallback: %s", exc)
            return cls(placement_key='home_vip_promo', **defaults), False
        try:
            obj, created = cls.objects.get_or_create(
                placement_key='home_vip_promo',
                defaults=defaults,
            )
            return obj, created
        except (OperationalError, DatabaseError, Exception) as exc:
            logger.warning("PromoBanner.seed_default_home_vip_promo write fallback: %s", exc)
            return cls(placement_key='home_vip_promo', **defaults), False

    @classmethod
    def get_or_seed_home_vip_promo(cls):
        """Return the seeded 'home_vip_promo' PromoBanner instance."""
        obj, _ = cls.seed_default_home_vip_promo()
        return obj
