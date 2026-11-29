import uuid

from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone

from .movies import Movie


class Review(models.Model):
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    movie = models.ForeignKey(Movie, on_delete=models.SET_NULL, null=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    name = models.CharField(max_length=200, null=True, blank=True)
    episode_number = models.IntegerField(null=True, blank=True)
    rating = models.IntegerField(null=True, blank=True, default=0)
    comment = models.TextField(null=True, blank=True)
    is_hidden = models.BooleanField(default=False)
    is_flagged = models.BooleanField(default=False)
    flagged_reason = models.CharField(max_length=255, blank=True, null=True)
    createdAt = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-createdAt']
        unique_together = ('movie', 'user')
        indexes = [
            models.Index(fields=['movie', 'is_hidden', '-createdAt'], name='idx_review_movie_pub'),
            models.Index(fields=['is_hidden', 'is_flagged', '-createdAt'], name='idx_review_vis_created'),
        ]

    def __str__(self):
        return f"{self.name}: {self.comment[:30] if self.comment else ''}"


class WatchHistory(models.Model):
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE)
    season = models.IntegerField(default=1)
    episode_number = models.IntegerField(default=1)
    current_time = models.FloatField(default=0.0)
    duration = models.FloatField(default=0.0)
    updatedAt = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('user', 'movie', 'season', 'episode_number')
        ordering = ['-updatedAt']
        indexes = [
            models.Index(fields=['user', '-updatedAt'], name='idx_whist_user_updated'),
            models.Index(fields=['user', 'movie', 'season', 'episode_number'], name='idx_whist_usr_mv_sn_ep'),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.movie.name} S{self.season}E{self.episode_number}: {self.current_time}s"


class UserProfile(models.Model):
    ROLE_CHOICES = (
        ('superadmin', 'Super Admin (Toàn quyền hệ thống)'),
        ('admin', 'Admin (Quản trị viên hệ thống)'),
        ('editor', 'Editor / Uploader (Đăng phim & sửa tập)'),
        ('moderator', 'Moderator (Duyệt bình luận & báo lỗi)'),
        ('user', 'Khán giả thông thường'),
    )
    TIER_CHOICES = (
        ('free', 'Thành viên Tiêu chuẩn (Có QC)'),
        ('vip', 'Thành viên VIP (Không QC)'),
        ('premium', 'Thành viên 4K Ultra VIP'),
    )
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile', primary_key=True)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='user')
    tier = models.CharField(max_length=20, choices=TIER_CHOICES, default='free')
    avatar_url = models.CharField(max_length=500, blank=True, null=True)
    previous_avatar_url = models.CharField(max_length=500, blank=True, null=True)
    is_banned = models.BooleanField(default=False)
    ban_reason = models.CharField(max_length=255, blank=True, null=True)
    vip_expires_at = models.DateTimeField(null=True, blank=True)
    session_revoked_at = models.DateTimeField(null=True, blank=True)
    phone = models.CharField(max_length=20, blank=True, null=True)
    tokens = models.IntegerField(default=0)
    token_version = models.PositiveIntegerField(default=1, db_index=True)
    password_changed_at = models.DateTimeField(null=True, blank=True)
    must_change_password = models.BooleanField(default=False)
    # Mã định danh công khai (VD: "abcd#1234") dùng để nhắn tin mà không lộ email/username.
    account_code = models.CharField(max_length=30, unique=True, null=True, blank=True, db_index=True)
    # Mốc thời gian người dùng đã xem chuông thông báo tập mới (tủ phim yêu thích).
    notifications_seen_at = models.DateTimeField(null=True, blank=True)
    # Thông tin thiết bị & hoạt động gần nhất (đồng bộ nền từ Telemetry Engine).
    last_device_summary = models.CharField(max_length=160, blank=True, default='')
    last_login_ip = models.CharField(max_length=50, blank=True, default='')
    last_activity_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=['role', 'tier'], name='idx_uprof_role_tier'),
        ]

    @property
    def is_vip(self):
        if self.tier not in ('vip', 'premium'):
            return False
        if self.vip_expires_at and self.vip_expires_at <= timezone.now():
            return False
        return True

    @is_vip.setter
    def is_vip(self, value):
        if not value and self.tier in ('vip', 'premium'):
            self.tier = 'free'
        elif value and self.tier == 'free':
            self.tier = 'vip'

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            cleaned_fields = [f for f in update_fields if f != 'is_vip']
            if 'is_vip' in update_fields and 'tier' not in cleaned_fields:
                cleaned_fields.append('tier')
            kwargs['update_fields'] = cleaned_fields
        if not self.account_code:
            from core.services.account_code import generate_account_code
            self.account_code = generate_account_code(getattr(self.user, 'username', '') or '')
            update_fields = kwargs.get('update_fields')
            if update_fields is not None and 'account_code' not in update_fields:
                kwargs['update_fields'] = list(update_fields) + ['account_code']
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user.username} - {self.role} ({self.tier}) - {self.tokens} Tokens"


class TokenDepositOrder(models.Model):
    STATUS_CHOICES = (
        ('pending', 'Chờ duyệt'),
        ('completed', 'Đã cộng token'),
        ('rejected', 'Từ chối'),
    )
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name='token_orders')
    code = models.CharField(max_length=40, unique=True, db_index=True)
    amount_vnd = models.IntegerField(default=0)
    tokens = models.IntegerField(default=0)
    payment_method = models.CharField(max_length=50, default='bank_transfer')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    note = models.TextField(blank=True, null=True)
    # Nạp qua ví điện tử (Trust Wallet / USDT): mạng lưới, số USDT và mã giao dịch blockchain
    crypto_network = models.CharField(max_length=20, blank=True, default='')
    amount_crypto = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    txid = models.CharField(max_length=100, null=True, blank=True, unique=True)
    createdAt = models.DateTimeField(auto_now_add=True)
    updatedAt = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-createdAt']
        indexes = [
            models.Index(fields=['user', '-createdAt'], name='idx_token_user_created'),
            models.Index(fields=['status', '-createdAt'], name='idx_token_st_created'),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.code} ({self.tokens} tokens - {self.status})"


class WalletTransaction(models.Model):
    TX_TYPE_CHOICES = (
        ('deposit', 'Nạp Token'),
        ('vip_purchase', 'Mua gói VIP'),
        ('admin_adjust', 'Admin điều chỉnh'),
        ('refund', 'Hoàn tiền'),
    )
    _id = models.UUIDField(default=uuid.uuid4, primary_key=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name='wallet_transactions')
    tx_type = models.CharField(max_length=30, choices=TX_TYPE_CHOICES, db_index=True)
    amount = models.IntegerField()
    balance_after = models.IntegerField()
    description = models.CharField(max_length=255, blank=True, default='')
    reference_id = models.CharField(max_length=100, blank=True, default='', db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', '-created_at']),
        ]

    def __str__(self):
        return f"{self.user.username} [{self.tx_type}] {self.amount:+d} -> {self.balance_after}"


class Bookmark(models.Model):
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='bookmarks')
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='bookmarked_by')
    createdAt = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'movie')
        ordering = ['-createdAt']
        indexes = [
            models.Index(fields=['user', '-createdAt'], name='idx_bookmark_user_created'),
        ]

    def __str__(self):
        return f"{self.user.username} -> {self.movie.name}"


class PasswordReset(models.Model):
    id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='password_resets')
    email = models.EmailField(db_index=True)
    otp_hash = models.CharField(max_length=255)
    attempts = models.IntegerField(default=0)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'password_resets'
        ordering = ['-created_at']

    def __str__(self):
        return f"PasswordReset for {self.email} ({self.id})"


class AdminAuditLog(models.Model):
    id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='admin_audit_logs')
    username = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=100)
    target_model = models.CharField(max_length=100, blank=True)
    target_id = models.CharField(max_length=100, blank=True)
    ip_address = models.CharField(max_length=50, blank=True)
    details = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'admin_audit_logs'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['action', '-created_at']),
            models.Index(fields=['user', '-created_at']),
        ]

    def __str__(self):
        return f"[{self.created_at.strftime('%Y-%m-%d %H:%M')}] {self.username} -> {self.action} on {self.target_model}:{self.target_id}"


class AdminNotification(models.Model):
    TYPE_CHOICES = (
        ('info', 'Thông tin'),
        ('warning', 'Cảnh báo'),
        ('urgent', 'Khẩn cấp'),
    )
    TARGET_GROUP_CHOICES = (
        ('individual', 'Cá nhân'),
        ('all', 'Toàn bộ'),
        ('vip', 'VIP'),
        ('staff', 'Nhân sự'),
    )
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='received_notifications')
    sender = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='sent_admin_notifications')
    title = models.CharField(max_length=200)
    content = models.TextField(max_length=4000)
    type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='info')
    target_group = models.CharField(max_length=20, choices=TARGET_GROUP_CHOICES, default='individual')
    action_url = models.CharField(max_length=500, blank=True, default='')
    is_read = models.BooleanField(default=False, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)
    createdAt = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-createdAt']
        indexes = [
            models.Index(fields=['recipient', 'is_read', '-createdAt'], name='idx_adnotif_rec_read_crt'),
            models.Index(fields=['target_group', '-createdAt'], name='idx_adnotif_grp_crt'),
        ]

    def __str__(self):
        target = self.recipient.username if self.recipient_id else f"group:{self.target_group}"
        return f"[{self.type}] {self.title} -> {target}"


class AdminNotificationRead(models.Model):
    """Bản ghi xác nhận đã đọc riêng cho từng user đối với thông báo gửi theo nhóm (all/vip/staff)."""

    notification = models.ForeignKey(AdminNotification, on_delete=models.CASCADE, related_name='read_receipts')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notification_reads')
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('notification', 'user')
        indexes = [
            models.Index(fields=['user', 'notification'], name='idx_adnread_usr_notif'),
        ]


class UserDeviceSession(models.Model):
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='device_sessions')
    session_fingerprint = models.CharField(max_length=64, db_index=True)
    ip_address = models.CharField(max_length=50)
    country = models.CharField(max_length=10, default='VN')
    browser = models.CharField(max_length=50)
    browser_version = models.CharField(max_length=30, blank=True, default='')
    os = models.CharField(max_length=50)
    os_version = models.CharField(max_length=30, blank=True, default='')
    device_type = models.CharField(max_length=20, default='unknown')
    device_model = models.CharField(max_length=100, blank=True, default='')
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_activity_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        ordering = ['-last_activity_at']
        indexes = [
            models.Index(fields=['user', '-last_activity_at'], name='idx_uds_user_last_act'),
            models.Index(fields=['session_fingerprint'], name='idx_uds_sess_fp'),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.browser} / {self.os} ({self.ip_address})"


class UserWatchStat(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='watch_stat', primary_key=True)
    total_seconds = models.BigIntegerField(default=0)
    completed_movies_count = models.PositiveIntegerField(default=0)
    last_watched_movie = models.ForeignKey('Movie', on_delete=models.SET_NULL, null=True, blank=True)
    last_watched_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username}: {self.total_seconds}s"


class UserMovieWatchStat(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='movie_watch_stats')
    movie = models.ForeignKey('Movie', on_delete=models.CASCADE)
    actual_watch_seconds = models.BigIntegerField(default=0)
    last_watched_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('user', 'movie')
        ordering = ['-last_watched_at']
        indexes = [
            models.Index(fields=['user', '-actual_watch_seconds'], name='idx_umws_user_sec'),
        ]

    def __str__(self):
        return f"{self.user.username} -> {self.movie.name}: {self.actual_watch_seconds}s"
