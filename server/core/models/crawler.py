import uuid

from django.db import models

from .movies import Episode, Movie


class CrawlLog(models.Model):
    STATUS_CHOICES = (
        ('running', 'Đang cào'),
        ('success', 'Thành công'),
        ('partial', 'Hoàn tất một phần'),
        ('failed', 'Thất bại'),
    )
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    trigger = models.CharField(max_length=20, default='auto')  # auto | manual
    sources = models.CharField(max_length=255, default='phimapi')
    pages = models.IntegerField(default=1)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='running', db_index=True)
    created_count = models.IntegerField(default=0)
    updated_count = models.IntegerField(default=0)
    episodes_count = models.IntegerField(default=0)
    errors_json = models.TextField(blank=True, null=True, default='[]')
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-started_at']

    def __str__(self):
        return f"CrawlLog {self._id} ({self.status}) - {self.trigger}"


class CrawlCheckpoint(models.Model):
    job_name = models.CharField(max_length=100, unique=True)
    current_page = models.IntegerField(default=1)
    total_pages = models.IntegerField(default=0)
    last_slug = models.CharField(max_length=250, blank=True, default='')
    status = models.CharField(max_length=24, default='idle', db_index=True)
    failed_pages_json = models.TextField(blank=True, default='[]')
    failed_slugs_json = models.TextField(blank=True, default='[]')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'crawl_checkpoint'
        ordering = ['-updated_at']

    def __str__(self):
        return f"{self.job_name} (page {self.current_page}/{self.total_pages})"


class TranscodeJob(models.Model):
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE)
    season = models.IntegerField(default=1)
    episode_number = models.IntegerField(default=1)
    ladder_json = models.CharField(max_length=200, default='["360p","720p","1080p"]')
    status = models.CharField(max_length=20, default='pending')  # pending, processing, completed, failed
    input_path = models.CharField(max_length=500)
    output_hls_url = models.CharField(max_length=500, null=True, blank=True)
    enable_aes128 = models.BooleanField(default=True)
    progress = models.IntegerField(default=0)
    log = models.TextField(null=True, blank=True)
    createdAt = models.DateTimeField(auto_now_add=True)
    updatedAt = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['movie', 'episode_number', 'status']),
        ]

    def __str__(self):
        return f"TranscodeJob {self._id} - {self.movie.name} ({self.status})"


class BrokenReport(models.Model):
    ISSUE_CHOICES = (
        ('broken_link', 'Link hỏng / Không phát được video'),
        ('no_audio', 'Mất tiếng / Lỗi âm thanh'),
        ('desync_sub', 'Lệch phụ đề / Thiếu sub'),
        ('wrong_episode', 'Sai tập / Nhầm tập khác'),
        ('slow_buffer', 'Buffer chậm / Giật lag'),
    )
    STATUS_CHOICES = (
        ('pending', 'Chờ xử lý'),
        ('in_progress', 'Đang xử lý'),
        ('resolved', 'Đã xử lý xong'),
        ('ignored', 'Bỏ qua / Link bình thường'),
    )
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE)
    episode = models.ForeignKey(Episode, on_delete=models.SET_NULL, null=True, blank=True)
    issue_type = models.CharField(max_length=50, choices=ISSUE_CHOICES, default='broken_link')
    description = models.TextField(blank=True, null=True)
    reported_server = models.CharField(max_length=100, blank=True, null=True)
    ip_address = models.CharField(max_length=50, blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    admin_note = models.TextField(blank=True, null=True)
    resolvedAt = models.DateTimeField(null=True, blank=True)
    createdAt = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-createdAt']
        indexes = [
            models.Index(fields=['status', '-createdAt'], name='idx_broken_st_created'),
            models.Index(fields=['movie', 'status'], name='idx_broken_mov_st'),
        ]

    def __str__(self):
        return f"{self.movie.name} - {self.issue_type} ({self.status})"


class ServerNode(models.Model):
    TYPE_CHOICES = (
        ('direct_hls', 'Direct HLS (.m3u8)'),
        ('direct_mp4', 'Direct MP4'),
        ('embed_iframe', 'Embed / Iframe'),
        ('external_api', '3rd-Party Film API'),
        # Legacy compatibility choices:
        ('hls_cdn', 'CDN HLS Phân Phối Trực Tiếp'),
        ('gdrive_proxy', 'Proxy VIP Google Drive'),
        ('embed_provider', 'Nguồn Embed Bên Ngoài (Dood/Fembed/Hydrax)'),
        ('storage_direct', 'Máy Chủ Lưu Trữ Gốc (Direct Storage)'),
    )
    SOURCE_MODE_CHOICES = (
        ('direct', 'Direct Stream'),
        ('proxy', 'Backend Proxy'),
        ('resolve', 'External API Resolve'),
    )
    STATUS_CHOICES = (
        ('online', 'Online'),
        ('degraded', 'Degraded'),
        ('offline', 'Offline'),
        ('unknown', 'Unknown'),
    )
    ADAPTER_TYPE_CHOICES = (
        ('auto', 'Tự động nhận diện'),
        ('kkphim_v3', 'KKPhim / PhimAPI v3'),
        ('ophim_v1', 'OPhim v1'),
        ('nguonc_v1', 'NguonC v1'),
        ('generic_json', 'Generic JSON API (Tùy chỉnh)'),
        ('manual', 'Thủ công (Không tự động cào)'),
    )
    IMAGE_ORIENTATION_CHOICES = (
        ('auto', 'Tự động theo Adapter'),
        ('standard', 'Chuẩn (poster dọc 2:3, thumb ngang 16:9)'),
        ('kkphim_inverted', 'KKPhim (thumb dọc, poster ngang)'),
    )
    HLS_AD_FILTER_PROFILE_CHOICES = (
        ('auto', 'Tự động theo Adapter'),
        ('kkphim', 'Bộ lọc QC KKPhim'),
        ('kkphim_strict', 'Bộ lọc QC Nghiêm Ngặt (KKPhim Strict)'),
        ('aggressive', 'Bộ lọc QC Mạnh (Aggressive)'),
        ('none', 'Không lọc (Nguyên bản)'),
    )
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=64, unique=True, db_index=True)  # e.g. 'server-1', 'hls-cdn', 'kkphim-source'
    server_type = models.CharField(max_length=32, choices=TYPE_CHOICES, default='direct_hls', db_index=True)
    adapter_type = models.CharField(max_length=32, choices=ADAPTER_TYPE_CHOICES, default='auto', db_index=True)
    display_badge = models.CharField(max_length=32, blank=True, default='HLS')  # e.g. 'VIP', 'HLS', 'Dự Phòng', 'Nhanh'
    source_mode = models.CharField(max_length=32, choices=SOURCE_MODE_CHOICES, default='direct')  # 'direct', 'proxy', 'resolve'
    base_url = models.CharField(max_length=500, blank=True, null=True)
    image_base_url = models.URLField(max_length=500, blank=True, default='')
    image_orientation_mode = models.CharField(
        max_length=32,
        choices=IMAGE_ORIENTATION_CHOICES,
        default='auto',
    )
    hls_ad_filter_profile = models.CharField(
        max_length=32,
        choices=HLS_AD_FILTER_PROFILE_CHOICES,
        default='auto',
    )
    allowed_hosts = models.JSONField(default=list, blank=True)
    is_primary_metadata = models.BooleanField(default=False, db_index=True)
    provider_config = models.JSONField(default=dict, blank=True)
    config_json = models.JSONField(default=dict, blank=True)  # endpoint, slug_param, episode_param, headers, etc.
    priority = models.IntegerField(default=1, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='online', db_index=True)  # online, degraded, offline, unknown
    current_bandwidth_mbps = models.FloatField(default=120.5)
    disk_usage_percent = models.IntegerField(default=45)
    latency_ms = models.IntegerField(default=35)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    createdAt = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['priority', 'name']
        indexes = [
            models.Index(fields=['is_active', 'priority', 'createdAt'], name='idx_srvnode_act_prio_created'),
            models.Index(fields=['status', 'is_active'], name='idx_srvnode_stat_act'),
        ]

    def __str__(self):
        return f"{self.name} (P{self.priority} - {self.status})"

    def save(self, *args, **kwargs):
        clean_code = str(self.code or '').strip().lower()
        if not clean_code:
            from django.utils.text import slugify
            base_slug = slugify(self.name or '').strip() or 'server'
            candidate = base_slug
            idx = 1
            while ServerNode.objects.filter(code=candidate).exclude(pk=self.pk).exists():
                idx += 1
                candidate = f"{base_slug}-{idx}"
            clean_code = candidate
        self.code = clean_code
        super().save(*args, **kwargs)

    @classmethod
    def ensure_server_1(cls) -> "ServerNode":
        """
        Return existing `code='server-1'` ServerNode AS-IS without ever overwriting Admin edits
        (`name`, `display_badge`, `server_type`, `priority`, `is_active`, `status`, `base_url`).
        Only seeds default `Server 1` when no `server-1` row exists AND `ServerNode` table is empty.
        """
        node = cls.objects.filter(code='server-1').first()
        if node is not None:
            return node

        if cls.objects.count() == 0:
            return cls.objects.create(
                name='Server 1',
                code='server-1',
                server_type='direct_hls',
                adapter_type='kkphim_v3',
                display_badge='VIP',
                priority=1,
                is_active=True,
                status='online',
                base_url='https://phimapi.com',
                image_base_url='https://phimimg.com',
                image_orientation_mode='kkphim_inverted',
                hls_ad_filter_profile='kkphim_strict',
                is_primary_metadata=True,
                source_mode='direct',
            )

        return (
            cls.objects.filter(is_active=True).order_by('priority', 'createdAt').first()
            or cls.objects.order_by('priority', 'createdAt').first()
        )


class ServerCrawlJob(models.Model):
    CRAWL_MODE_CHOICES = (
        ('full', 'Full Catalog'),
        ('incremental', 'Incremental'),
        ('missing_episodes', 'Missing Episodes Only'),
    )
    STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('paused', 'Paused'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        ('cancelled', 'Cancelled'),
    )

    node = models.ForeignKey('core.ServerNode', on_delete=models.CASCADE, related_name='crawl_jobs')
    crawl_mode = models.CharField(max_length=32, choices=CRAWL_MODE_CHOICES, default='full')
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default='pending')
    current_page = models.IntegerField(default=1)
    total_pages = models.IntegerField(default=1)
    items_processed = models.IntegerField(default=0)
    items_success = models.IntegerField(default=0)
    items_failed = models.IntegerField(default=0)
    error_log = models.JSONField(default=list, blank=True)
    checkpoint_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['node', 'status']),
        ]

    def __str__(self):
        return f"Job {self.pk} - {self.node.name} ({self.crawl_mode}: {self.status})"


