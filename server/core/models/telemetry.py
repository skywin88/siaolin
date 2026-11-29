import uuid

from django.db import models

from .movies import Episode, Movie


class MovieHourlyStats(models.Model):
    """
    Thống kê theo từng khung giờ (0h - 23h) cho từng bộ phim theo chuẩn GA4 Realtime.
    Phục vụ vẽ biểu đồ xu hướng theo giờ trong ngày.
    """
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='hourly_stats')
    date = models.DateField(db_index=True)
    hour = models.IntegerField(db_index=True)
    views = models.BigIntegerField(default=0)
    unique_viewers = models.IntegerField(default=0)
    watch_duration_seconds = models.BigIntegerField(default=0)
    peak_ccu = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'movie_hourly_stats'
        ordering = ['-date', '-hour']
        constraints = [
            models.UniqueConstraint(fields=['movie', 'date', 'hour'], name='unique_movie_hourly_stat')
        ]
        indexes = [
            models.Index(fields=['date', 'hour']),
            models.Index(fields=['movie', 'date']),
        ]

    def __str__(self):
        return f"{self.movie.name or self.movie_id} [{self.date} {self.hour:02d}:00]: {self.views} views, {self.unique_viewers} UV"


class MovieDailyStats(models.Model):
    """
    Thống kê tổng hợp theo ngày của từng bộ phim.
    Lưu giữ Retention Funnel (0%, 25%, 50%, 75%, 90%, 100%) dạng JSON.
    """
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='daily_stats')
    date = models.DateField(db_index=True)
    views = models.BigIntegerField(default=0)
    unique_viewers = models.IntegerField(default=0)
    watch_duration_seconds = models.BigIntegerField(default=0)
    avg_watch_duration = models.FloatField(default=0.0)
    completion_rate = models.FloatField(default=0.0)
    peak_ccu = models.IntegerField(default=0)
    retention_funnel_json = models.TextField(default='{}', blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'movie_daily_stats'
        ordering = ['-date', '-views']
        constraints = [
            models.UniqueConstraint(fields=['movie', 'date'], name='unique_movie_daily_stat')
        ]
        indexes = [
            models.Index(fields=['date', '-views']),
            models.Index(fields=['movie', 'date']),
        ]

    def __str__(self):
        return f"{self.movie.name or self.movie_id} [{self.date}]: {self.views} views, {self.unique_viewers} UV"


class EpisodeDailyStats(models.Model):
    """
    Thống kê lượt xem theo từng tập phim cụ thể trong ngày.
    """
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='episode_daily_stats')
    episode = models.ForeignKey(Episode, on_delete=models.SET_NULL, null=True, blank=True, related_name='daily_stats')
    episode_number = models.IntegerField(default=1, db_index=True)
    date = models.DateField(db_index=True)
    views = models.BigIntegerField(default=0)
    unique_viewers = models.IntegerField(default=0)
    watch_duration_seconds = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'episode_daily_stats'
        ordering = ['-date', '-views']
        constraints = [
            models.UniqueConstraint(fields=['movie', 'episode_number', 'date'], name='unique_episode_daily_stat')
        ]
        indexes = [
            models.Index(fields=['date', '-views']),
            models.Index(fields=['movie', 'episode_number', 'date']),
        ]

    def __str__(self):
        return f"{self.movie.name or self.movie_id} Tập {self.episode_number} [{self.date}]: {self.views} views"


class TrafficDimensionDaily(models.Model):
    """
    Thống kê phân loại lưu lượng truy cập hàng ngày theo chiều:
    - device: desktop, mobile, tablet, smart_tv
    - os: Windows, Android, iOS, macOS, Linux, Other
    - browser: Chrome, Safari, Firefox, Edge, Opera, Other
    - country: VN, US, JP, KR, Other
    """
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    date = models.DateField(db_index=True)
    dimension_type = models.CharField(max_length=50, db_index=True)
    dimension_value = models.CharField(max_length=100, db_index=True)
    views = models.BigIntegerField(default=0)
    unique_viewers = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'traffic_dimension_daily'
        ordering = ['-date', '-views']
        constraints = [
            models.UniqueConstraint(fields=['date', 'dimension_type', 'dimension_value'], name='unique_traffic_dim_daily')
        ]
        indexes = [
            models.Index(fields=['date', 'dimension_type']),
        ]

    def __str__(self):
        return f"[{self.date}] {self.dimension_type}:{self.dimension_value} -> {self.views} views, {self.unique_viewers} UV"
