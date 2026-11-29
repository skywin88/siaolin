import json
import logging
import os
import secrets
import time
import uuid
from datetime import datetime, timedelta
from typing import Any

import requests
from celery import shared_task
from django.core.cache import cache
from django.db import close_old_connections, connection, transaction
from django.db.models import Q
from django.utils import timezone

from core.cache_keys import (
    ACTIVE_SERVER_NODES_KEY,
    CRAWLER_GLOBAL_LOCK_NAME,
    SERVER_HEALTH_CACHE_KEY,
    acquire_crawler_mutex,
    invalidate_hero_caches,
    invalidate_movie_caches,
    invalidate_site_settings_caches,
    invalidate_taxonomy_caches,
    is_crawler_mutex_currently_held as _is_crawler_mutex_currently_held,
)
from core.models import (
    AdminAuditLog,
    BrokenReport,
    ChatMessage,
    CrawlLog,
    Episode,
    HeroBannerItem,
    Movie,
    PreviewTrimJob,
    ServerNode,
    SystemSetting,
    TranscodeJob,
)
from core.services.crawler_service import ALLOWED_CRAWLER_CATEGORIES, ZeroCostMovieCrawler
from core.services.security import is_safe_public_url, safe_delete_preview_file, ssrf_safe_fetch
from core.services.storage_service import S3R2StorageService
from core.services.transcoder import FFmpegHLSTranscoder

from ._shared import (
    _facade_attr,
    _is_celery_worker_active,
    _resolve_movie_slug,
    acquire_crawler_mutex_facade,
    is_crawler_mutex_held_facade,
    single_flight_cache_lock,
)
from .crawler import (
    _KKPHIM_PRIMARY_SOURCES,
    _dispatch_rebuild_curated_dashboard,
    _execute_server_crawl_job,
    _get_active_crawl_sources_label,
    _get_dynamic_crawler_settings,
    _is_crawler_enabled_default_true,
    _trigger_on_demand_self_heal,
    auto_heal_report_task,
    auto_sync_fast_feed_task,
    auto_sync_ongoing_sweep_task,
    check_servers_health_task,
    dispatch_server_crawl_job,
    jit_sync_movie_task,
    rebuild_curated_dashboard_cache_task,
    recover_stale_crawl_logs,
    recover_stale_crawl_logs_task,
    repair_incomplete_movies_task,
    run_crawler_celery_task,
    run_server_crawl_job_task,
    scheduled_crawl_latest_movies,
    trigger_on_demand_self_heal,
)
from .maintenance import (
    shred_expired_chat_messages_task,
    sync_expired_vip_profile_task,
)
from .media import (
    build_hero_video_r2_task,
    process_uploaded_hero_preview_task,
    run_auto_scan_batch_task,
    scan_hero_movie_task,
    transcode_and_upload_hls_task,
    trim_hero_preview_celery_task,
)
from .sync import (
    dispatch_sync_purge_task,
    retry_sync_outbox_task,
)
from .telemetry import (
    archive_daily_analytics_task,
    flush_ad_metrics_task,
    flush_redis_views_buffer_task,
    flush_user_watch_time_task,
    flush_views_buffer_to_db,
    flush_watch_progress_buffer_task,
    reset_periodic_views_task,
    rollup_realtime_analytics_task,
)

logger = logging.getLogger(__name__)

__all__ = [
    # Shared helpers & constants
    'ACTIVE_SERVER_NODES_KEY',
    'ALLOWED_CRAWLER_CATEGORIES',
    'CRAWLER_GLOBAL_LOCK_NAME',
    'SERVER_HEALTH_CACHE_KEY',
    'acquire_crawler_mutex',
    'acquire_crawler_mutex_facade',
    'is_crawler_mutex_held_facade',
    'invalidate_hero_caches',
    'invalidate_movie_caches',
    'invalidate_site_settings_caches',
    'invalidate_taxonomy_caches',
    'is_safe_public_url',
    'safe_delete_preview_file',
    'ssrf_safe_fetch',
    'single_flight_cache_lock',
    'ZeroCostMovieCrawler',
    'S3R2StorageService',
    'FFmpegHLSTranscoder',
    'requests',
    # Crawler tasks & helpers
    'recover_stale_crawl_logs',
    'recover_stale_crawl_logs_task',
    'auto_sync_fast_feed_task',
    'auto_sync_ongoing_sweep_task',
    'scheduled_crawl_latest_movies',
    'run_crawler_celery_task',
    'jit_sync_movie_task',
    'trigger_on_demand_self_heal',
    'rebuild_curated_dashboard_cache_task',
    'repair_incomplete_movies_task',
    'auto_heal_report_task',
    'check_servers_health_task',
    'run_server_crawl_job_task',
    'dispatch_server_crawl_job',
    # Media tasks
    'transcode_and_upload_hls_task',
    'trim_hero_preview_celery_task',
    'process_uploaded_hero_preview_task',
    'build_hero_video_r2_task',
    'scan_hero_movie_task',
    'run_auto_scan_batch_task',
    # Telemetry tasks & helpers
    'flush_views_buffer_to_db',
    'flush_redis_views_buffer_task',
    'reset_periodic_views_task',
    'rollup_realtime_analytics_task',
    'archive_daily_analytics_task',
    'flush_ad_metrics_task',
    'flush_watch_progress_buffer_task',
    'flush_user_watch_time_task',
    # Sync tasks
    'dispatch_sync_purge_task',
    'retry_sync_outbox_task',
    # Maintenance tasks
    'shred_expired_chat_messages_task',
    'sync_expired_vip_profile_task',
]
