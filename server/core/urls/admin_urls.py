from django.urls import path
from core.views import admin_suite_views as views
from core.views import analytics_views
from core.views import hero_preview_views
from core.views import hero_banner_views
from core.views import site_config_views
from core.views import banner_views

urlpatterns = [
    # 0. GA4 VIP Deep Analytics API
    path('analytics/kpi/', analytics_views.getAnalyticsKPI, name='admin-analytics-kpi'),
    path('analytics/chart/timeseries/', analytics_views.getAnalyticsTimeseries, name='admin-analytics-chart-timeseries'),
    path('analytics/chart/retention/', analytics_views.getAnalyticsRetention, name='admin-analytics-chart-retention'),
    path('analytics/chart/dimensions/', analytics_views.getAnalyticsDimensions, name='admin-analytics-chart-dimensions'),
    path('analytics/rankings/', analytics_views.getAnalyticsRankings, name='admin-analytics-rankings'),

    # 1. Auth & Admin Security Gate
    path('auth/login/', views.adminLoginView, name='admin-auth-login'),
    path('auth/refresh/', views.adminRefreshTokenView, name='admin-auth-refresh'),
    path('auth/verify/', views.adminVerifyView, name='admin-auth-verify'),
    path('auth/change-password/', views.adminChangePasswordView, name='admin-auth-change-password'),
    path('auth/avatar/', views.adminAvatarActionView, name='admin-auth-avatar'),

    # 2. Dashboard & Server Monitoring
    path('dashboard/realtime/', views.getRealtimeDashboard, name='admin-dashboard-realtime'),
    path('dashboard/content/', views.getContentMetrics, name='admin-dashboard-content'),
    path('overview/', views.getContentMetrics, name='admin-overview-alias'),
    path('servers/', views.getServersList, name='admin-servers-list'),
    path('servers/check/', views.checkServersHealth, name='admin-servers-check'),
    path('servers/save/', views.saveServer, name='admin-server-save'),
    path('servers/test/', views.testServerConnection, name='admin-server-test'),
    path('servers/<str:pk>/test/', views.testServerConnection, name='admin-server-test-by-id'),
    path('servers/<str:pk>/delete/', views.deleteServer, name='admin-server-delete'),
    path('servers/crawl-jobs/', views.listCrawlJobs, name='admin-servers-crawl-jobs-list'),
    path('servers/crawl-jobs/<str:job_id>/status/', views.getCrawlJobStatus, name='admin-servers-crawl-job-status'),
    path('servers/crawl-jobs/<str:job_id>/control/', views.controlCrawlJob, name='admin-servers-crawl-job-control'),
    path('servers/<str:node_id>/crawl/', views.startServerCrawl, name='admin-server-start-crawl'),

    # 3. Movies & Series Management
    path('movies/', views.getMoviesAdminList, name='admin-movies-list'),
    path('movies/create/', views.createMovieAdmin, name='admin-movie-create'),
    path('movies/bulk/', views.bulkMoviesAction, name='admin-movies-bulk'),
    path('movies/<str:pk>/', views.getMovieAdminDetail, name='admin-movie-detail'),
    path('movies/<str:pk>/update/', views.updateMovieAdmin, name='admin-movie-update'),
    path('movies/<str:pk>/delete/', views.deleteMovieAdmin, name='admin-movie-delete'),
    path('tmdb/search/', views.searchTmdb, name='admin-tmdb-search'),
    path('tmdb/fetch/', views.fetchTmdbMetadata, name='admin-tmdb-fetch'),

    # 4. Episodes & Multi-Server Management
    path('movies/<str:pk>/episodes/', views.getMovieEpisodesGrouped, name='admin-episodes-grouped'),
    path('movies/<str:pk>/episodes/create/', views.addSourceToEpisode, name='admin-episodes-create'),
    path('movies/<str:pk>/episodes/meta/', views.updateEpisodeMetadata, name='admin-episodes-meta'),
    path('movies/<str:pk>/episodes/remove/', views.removeEpisodeGroup, name='admin-episodes-remove'),
    path('movies/<str:pk>/episodes/bulk/', views.bulkAddEpisodes, name='admin-episodes-bulk'),
    path('movies/<str:pk>/sources/', views.addSourceToEpisode, name='admin-add-source'),
    path('sources/<str:pk>/', views.updateSource, name='admin-source-update'),
    path('sources/<str:pk>/delete/', views.deleteSource, name='admin-source-delete'),
    path('sources/<str:pk>/subtitles/', views.manageSourceSubtitles, name='admin-source-subtitles'),
    path('sources/<str:pk>/subtitles/delete/', views.deleteSourceSubtitle, name='admin-source-subtitles-delete'),

    # 5. Taxonomy, Cast & Collections
    path('categories/', views.getCategoriesList, name='admin-categories-list'),
    path('categories/create/', views.createCategory, name='admin-categories-create'),
    path('categories/sync-genres/', views.syncCategoriesFromGenres, name='admin-categories-sync'),
    path('categories/<str:pk>/', views.updateCategory, name='admin-category-update'),
    path('categories/<str:pk>/delete/', views.deleteCategory, name='admin-category-delete'),
    path('people/', views.getPeopleList, name='admin-people-list'),
    path('people/create/', views.createPerson, name='admin-people-create'),
    path('people/<str:pk>/', views.getPersonDetail, name='admin-person-detail'),
    path('people/<str:pk>/update/', views.updatePerson, name='admin-person-update'),
    path('people/<str:pk>/delete/', views.deletePerson, name='admin-person-delete'),
    path('collections/', views.getCollectionsList, name='admin-collections-list'),
    path('collections/create/', views.createCollection, name='admin-collections-create'),
    path('collections/<str:pk>/', views.getCollectionDetail, name='admin-collection-detail'),
    path('collections/<str:pk>/update/', views.updateCollection, name='admin-collection-update'),
    path('collections/<str:pk>/delete/', views.deleteCollection, name='admin-collection-delete'),

    # 6. Media, Transcoding, Stream Security & Auto-Crawler
    path('media/upload/', views.uploadMediaFile, name='admin-media-upload'),
    path('media/upload-image/', views.uploadImageFile, name='admin-media-upload-image'),
    path('media/image-proxy/', views.adminImageProxy, name='admin-media-image-proxy'),
    path('media/uploads/', views.getUploadsList, name='admin-media-uploads-list'),
    path('media/uploads/delete/', views.deleteUploadFile, name='admin-media-uploads-delete'),
    path('media/transcode/', views.createTranscodeJob, name='admin-transcode-create'),
    path('media/jobs/', views.getTranscodeJobsList, name='admin-transcode-jobs'),
    path('media/jobs/<str:pk>/retry/', views.retryTranscodeJob, name='admin-transcode-retry'),
    path('media/jobs/<str:pk>/delete/', views.deleteTranscodeJob, name='admin-transcode-delete'),
    path('media/status/', views.getMediaStatus, name='admin-media-status'),
    path('security/stream/', views.getStreamSecurityConfig, name='admin-stream-security-get'),
    path('security/stream/save/', views.saveStreamSecurityConfig, name='admin-stream-security-save'),
    path('security/stream-health/', views.getStreamSecurityHealth, name='admin-security-stream-health'),
    path('security/ip-blacklist/', views.getBlacklistedIPs, name='admin-security-ip-blacklist'),
    path('security/ip-blacklist/add/', views.addBlacklistedIP, name='admin-security-ip-blacklist-add'),
    path('security/ip-blacklist/remove/', views.removeBlacklistedIP, name='admin-security-ip-blacklist-remove'),
    path('crawler/config/', views.getCrawlerConfig, name='admin-crawler-config-get'),
    path('crawler/config/save/', views.saveCrawlerConfig, name='admin-crawler-config-save'),
    path('crawler/run/', views.runCrawlerJob, name='admin-crawler-run'),
    path('crawler/logs/', views.getCrawlerLogs, name='admin-crawler-logs'),
    path('crawler/progress/', views.getCrawlerProgress, name='admin-crawler-progress'),
    path('sync/stats/', views.getSyncStats, name='admin-sync-stats'),
    path('sync/repair/', views.triggerSyncRepair, name='admin-sync-repair'),

    # 7. Users & Community Moderation
    path('users/', views.getUsersList, name='admin-users-list'),
    path('users/<str:pk>/', views.getUserDetail, name='admin-user-detail'),
    path('users/<str:pk>/update/', views.updateUserRoleTier, name='admin-user-update'),
    path('users/<str:pk>/reset-password/', views.adminResetPassword, name='admin-user-reset-password'),
    path('users/<str:pk>/revoke-sessions/', views.revokeUserSessions, name='admin-user-revoke-sessions'),
    path('users/<str:pk>/delete/', views.deleteUserAccount, name='admin-user-delete'),
    path('notifications/send/', views.adminSendNotification, name='admin-notifications-send'),
    path('notifications/', views.adminGetNotifications, name='admin-notifications-list'),
    path('notifications/<str:pk>/delete/', views.adminDeleteNotification, name='admin-notification-delete'),
    path('comments/', views.getCommentsModeration, name='admin-comments-list'),
    path('comments/keywords/', views.getKeywordsFilter, name='admin-comments-keywords-get'),
    path('comments/keywords/save/', views.saveKeywordsFilter, name='admin-comments-keywords-save'),
    path('comments/bulk-delete/', views.bulkDeleteComments, name='admin-comments-bulk-delete'),
    path('comments/<str:pk>/hide/', views.toggleCommentHide, name='admin-comment-hide'),
    path('comments/<str:pk>/delete/', views.deleteComment, name='admin-comment-delete'),
    path('comments/<str:pk>/ban-author/', views.banCommentAuthor, name='admin-comment-ban-author'),
    path('reports/', views.getReportsList, name='admin-reports-list'),
    path('reports/bulk/', views.bulkReportsAction, name='admin-reports-bulk'),
    path('reports/<str:pk>/resolve/', views.resolveReport, name='admin-report-resolve'),
    path('reports/<str:pk>/auto-heal/', views.autoHealReport, name='admin-report-auto-heal'),

    # 8. Monetization & SEO
    path('tokens/orders/', views.getAdminTokenOrders, name='admin-token-orders-list'),
    path('tokens/orders/<str:pk>/approve/', views.approveTokenOrder, name='admin-token-order-approve'),
    path('tokens/orders/<str:pk>/reject/', views.rejectTokenOrder, name='admin-token-order-reject'),
    path('tokens/users/<str:pk>/adjust/', views.adjustUserTokens, name='admin-user-tokens-adjust'),
    path('ads/manage/', views.getAdsList, name='admin-ads-manage-list'),
    path('ads/manage/create/', views.createAd, name='admin-ads-manage-create'),
    path('ads/manage/master/', views.getMasterAdSwitch, name='admin-ads-master-get'),
    path('ads/manage/master/save/', views.saveMasterAdSwitch, name='admin-ads-master-save'),
    path('ads/manage/<str:pk>/', views.updateAd, name='admin-ads-manage-update-short'),
    path('ads/manage/<str:pk>/update/', views.updateAd, name='admin-ads-manage-update'),
    path('ads/manage/<str:pk>/delete/', views.deleteAd, name='admin-ads-manage-delete'),
    path('seo/config/', views.getSeoConfig, name='admin-seo-config-get'),
    path('seo/config/save/', views.saveSeoConfig, name='admin-seo-config-save'),
    path('seo/preview/', views.getSeoPreview, name='admin-seo-preview'),
    path('seo/sitemap-info/', views.getSitemapInfo, name='admin-seo-sitemap-info'),

    # 9. System Settings & Audit
    path('settings/', views.getSystemSettings, name='admin-settings-get'),
    path('settings/save/', views.saveSystemSettings, name='admin-settings-save'),
    path('settings/test-smtp/', views.testSmtpConnection, name='admin-settings-test-smtp'),
    path('settings/purge-cache/', views.purgeSystemCache, name='admin-settings-purge-cache'),
    path('site-config/footer/', site_config_views.admin_footer_config_view, name='admin-site-footer-config'),
    path('system/info/', views.getSystemInfo, name='admin-system-info'),
    path('audit-logs/', views.getAdminAuditLogs, name='admin-audit-logs'),
    path('audit-logs/purge/', views.purgeAdminAuditLogs, name='admin-audit-logs-purge'),
    path('backup/download/', views.exportDatabaseBackup, name='admin-backup-download'),

    # 10. Hero Banner Video Preview Suite (FFmpeg Zero-Trust Trimmer)
    path('hero-preview/movie-sources/<str:movie_id>/', hero_preview_views.get_movie_sources_for_preview, name='admin-hero-preview-movie-sources'),
    path('hero-preview/trim/', hero_preview_views.create_trim_job, name='admin-hero-preview-trim'),
    path('hero-preview/jobs/<uuid:job_id>/', hero_preview_views.get_trim_job_status, name='admin-hero-preview-job-status'),
    path('hero-preview/upload/', hero_preview_views.upload_hero_preview_file, name='admin-hero-preview-upload'),
    path('hero-preview/<str:hero_item_id>/', hero_preview_views.delete_hero_preview, name='admin-hero-preview-delete'),

    # 11. Hero Banner Direct Control, Image Quality Gate & Auto-Swap
    path('hero-banners/settings/', hero_banner_views.admin_hero_settings_view, name='admin-hero-settings'),
    path('hero-banners/scan-batch/', hero_banner_views.admin_trigger_scan_batch_view, name='admin-hero-scan-batch'),
    path('hero-banners/eligible-movies/', hero_banner_views.admin_eligible_movies_view, name='admin-hero-eligible-movies'),
    path('hero-banners/pin-or-replace/', hero_banner_views.admin_pin_or_replace_view, name='admin-hero-pin-or-replace'),
    path('hero-banners/reorder/', hero_banner_views.admin_reorder_banners_view, name='admin-hero-reorder'),
    path('hero-banners/', hero_banner_views.admin_hero_banner_list_create_view, name='admin-hero-banners-list-create'),
    path('hero-banners/<str:banner_id>/crop-and-save/', hero_banner_views.admin_crop_and_save_banner_view, name='admin-hero-crop-and-save'),
    path('hero-banners/<str:banner_id>/upload-image/', hero_banner_views.admin_upload_banner_image_view, name='admin-hero-upload-image'),
    path('hero-banners/<str:banner_id>/upload-video/', hero_banner_views.admin_upload_hero_banner_video_view, name='admin-hero-upload-video'),
    path('hero-banners/<str:banner_id>/custom-image/', hero_banner_views.admin_delete_custom_image_view, name='admin-hero-delete-custom-image'),
    path('hero-banners/<str:banner_id>/rebuild-video/', hero_banner_views.admin_rebuild_hero_video_view, name='admin-hero-rebuild-video'),
    path('hero-banners/<str:banner_id>/', hero_banner_views.admin_hero_banner_detail_view, name='admin-hero-banner-detail'),

    # 12. Promo VIP Banners Suite
    path('banners/', banner_views.list_admin_banners, name='admin-suite-banners-list'),
    path('banners/<str:placement_key>/', banner_views.update_admin_banner, name='admin-suite-banner-update'),
]
