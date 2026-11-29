import os

from django.conf import settings
from django.urls import include, path, re_path
from django.views.static import serve

from core.views import (
    ad_views,
    cdn_proxy_views,
    hero_banner_views,
    site_config_views,
    stream_views,
    sync_views,
    system_views,
    telemetry_views,
)


def serve_media_with_fallback(request, path):
    """Serve media from MEDIA_ROOT first, falling back to BASE_DIR/media safely."""
    clean_rel = str(path or '').lstrip('/\\')
    primary_root = os.path.abspath(str(settings.MEDIA_ROOT))
    primary_candidate = os.path.abspath(os.path.join(primary_root, clean_rel))
    try:
        if os.path.commonpath([primary_root, primary_candidate]) == primary_root and os.path.isfile(primary_candidate):
            return serve(request, path, document_root=primary_root)
    except (ValueError, Exception):
        pass
    fallback_root = os.path.abspath(os.path.join(str(settings.BASE_DIR), 'media'))
    try:
        fallback_candidate = os.path.abspath(os.path.join(fallback_root, clean_rel))
        if os.path.commonpath([fallback_root, fallback_candidate]) == fallback_root and os.path.isfile(fallback_candidate):
            return serve(request, path, document_root=fallback_root)
    except (ValueError, Exception):
        pass
    return serve(request, path, document_root=primary_root)


# Routes shared identically across All, Core, and Edge VPS roles
common_urlpatterns = [
    path('health/', system_views.health_view, name='health-root'),
    path('api/health/', system_views.health_view, name='health-api'),
    path('healthz/', system_views.healthz_view, name='healthz-root'),
    path('api/healthz/', system_views.healthz_view, name='healthz'),
    # Single-CDN Whitelisted Image & Deterministic HLS Proxy Routes
    re_path(r'^px/i/w/(?P<b64_url>[^/]+)/?$', cdn_proxy_views.cdn_image_b64_proxy, name='cdn-px-image-b64'),
    path('px/i/n/<str:node_code>/<path:img_path>', cdn_proxy_views.cdn_image_node_proxy, name='cdn-px-image-node'),
    path('px/i/<str:alias>/<path:subpath>', cdn_proxy_views.cdn_image_alias_proxy, name='cdn-px-image-alias'),
    re_path(
        r'^px/hls/m/p/(?P<token>[^/]+?)(?:\.m3u8)?/?$',
        cdn_proxy_views.cdn_hls_manifest_proxy,
        {'force_segment_mode': 'proxy'},
        name='cdn-px-hls-manifest-proxy-fallback',
    ),
    re_path(r'^px/hls/m/(?P<token>[^/]+?)\.m3u8/?$', cdn_proxy_views.cdn_hls_manifest_proxy, name='cdn-px-hls-manifest'),
    re_path(r'^px/hls/s/(?P<token>[^/]+?)(?:\.ts|\.m4s|\.key|\.mp4)?/?$', cdn_proxy_views.cdn_hls_segment_proxy, name='cdn-px-hls-segment'),
    # Resilient Cross-VPS Cache Purge & Next.js ISR Trigger Endpoint
    path('api/internal/sync-purge/', sync_views.internal_sync_purge_view, name='internal-sync-purge'),
    # Safe CORS HLS Stream Proxy & Zero-Bandwidth HLS Aggregator Cleaning Proxy
    path('api/stream/proxy/', stream_views.stream_cors_proxy, name='stream-proxy-root'),
    path('api/clean-m3u8/key/', stream_views.clean_m3u8_key_proxy, name='clean-m3u8-key-root'),
    path('api/clean-m3u8/', stream_views.clean_m3u8_proxy, name='clean-m3u8'),
    # Subtitle WebVTT Normalizer Proxy
    path('api/subtitles/proxy/', telemetry_views.proxy_subtitle_vtt, name='proxy-subtitles'),
    # Vô hiệu hóa route proxy ảnh để chống SSRF và chống hút băng thông máy chủ (Client dùng trực tiếp CDN/Next.js Image)
    # path('api/images/proxy/', telemetry_views.proxy_image_view, name='proxy-images'),
    # Playback Heartbeat Telemetry & View Write-behind Buffer
    path('api/telemetry/heartbeat/', telemetry_views.playback_heartbeat_view, name='playback-heartbeat'),
    path('api/telemetry/heartbeat', telemetry_views.playback_heartbeat_view, name='playback-heartbeat-noslash'),
    # Public Client Facing APIs
    path('api/v1/layout/placements/', ad_views.getLayoutPlacements, name='v1-layout-placements'),
    path('api/v1/layout/placements', ad_views.getLayoutPlacements, name='v1-layout-placements-noslash'),
    path('api/v1/telemetry/p/', ad_views.neutralTelemetryPing, name='v1-neutral-telemetry-ping'),
    path('api/v1/telemetry/p', ad_views.neutralTelemetryPing, name='v1-neutral-telemetry-ping-noslash'),
    re_path(r'^p-frame/(?P<ad_id>[^/]+)/?$', ad_views.renderSandboxedPFrame, name='p-frame'),
    path('api/hero-banners/', hero_banner_views.public_hero_banners_view, name='public-hero-banners'),
    path('api/site-config/footer/', site_config_views.get_public_footer_config, name='public-site-footer-config'),
    path('api/v1/site/bootstrap/', site_config_views.get_site_bootstrap, name='site-bootstrap'),
    path('api/appearance/', include('core.urls.appearance_urls')),
    path('api/users/', include('core.urls.user_urls')),
    path('api/actors/', include('core.urls.actor_urls')),
    path('api/movies/', include('core.urls.movie_urls')),
    path('api/v1/stream/', include('core.urls.v1_stream_urls')),
    path('', include('watch_together.urls')),
]


# Administrative & full-privilege routes (Core and Single-VPS All modes only; NEVER mounted on Edge)
core_admin_urlpatterns = [
    # Hero Banner TMDB Gallery & Media Enrichment Admin Endpoints
    path('api/admin/movies/<uuid:movie_id>/tmdb-gallery/', hero_banner_views.admin_get_tmdb_gallery, name='admin-tmdb-gallery'),
    path('api/admin/movies/<uuid:movie_id>/enrich-tmdb/', hero_banner_views.admin_enrich_movie_tmdb, name='admin-enrich-movie-tmdb'),
    path('api/admin/hero-banners/<uuid:item_id>/media/', hero_banner_views.admin_update_hero_media, name='admin-update-hero-media'),
    path('api/admin/hero-banners/<uuid:item_id>/upload-custom/', hero_banner_views.admin_upload_hero_custom_media, name='admin-upload-hero-custom-media'),
    path('api/admin/hero-banners/<uuid:item_id>/upload-video/', hero_banner_views.admin_upload_hero_banner_video_view, name='admin-upload-hero-video'),
    path('api/admin/hero-banners/<uuid:item_id>/rebuild-video/', hero_banner_views.admin_rebuild_hero_video_view, name='admin-rebuild-hero-video'),
    path('api/streams/', include('core.urls.stream_urls')),
    path('api/ads/', include('core.urls.ad_urls')),
    path('api/chat/', include('core.urls.chat_urls')),
    path('api/admin-suite/', include('core.urls.admin_urls')),
    path('api/admin/', include('core.urls.admin_urls')),
    path('api/', include('core.urls.banner_urls')),
]


def build_media_urlpatterns():
    """Serve local media/static fallback routes only when DEBUG or SERVE_MEDIA_FROM_DJANGO is enabled."""
    serve_from_django = os.environ.get('SERVE_MEDIA_FROM_DJANGO', 'False').strip().lower() in ('1', 'true', 'yes')
    if not (settings.DEBUG or serve_from_django):
        return []
    return [
        re_path(r'^media/posters/(?P<path>.*)$', serve, {'document_root': os.path.join(settings.MEDIA_ROOT, 'posters')}),
        re_path(r'^media/hero_previews/(?P<path>.*)$', serve, {'document_root': os.path.join(settings.MEDIA_ROOT, 'hero_previews')}),
        re_path(r'^media/hero_banners/(?P<path>.*)$', serve, {'document_root': os.path.join(settings.MEDIA_ROOT, 'hero_banners')}),
        re_path(r'^media/(?P<path>.*)$', serve_media_with_fallback),
        re_path(r'^images/(?P<path>.*)$', serve, {'document_root': settings.MEDIA_ROOT}),
        re_path(r'^static/hls/(?P<path>.*)$', serve, {'document_root': settings.HLS_OUTPUT_ROOT}),
    ]
