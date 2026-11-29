from django.urls import include, path
from server.urls_common import (
    build_media_urlpatterns,
    common_urlpatterns,
    serve_media_with_fallback,  # noqa: F401
)

# EDGE URL ROUTING: Excludes Django Admin, Crawler & Upload/Transcode/Admin URLs completely from source level
urlpatterns = [
    *common_urlpatterns,
    path('api/streams/', include('core.urls.stream_public_urls')),
    path('api/ads/', include('core.urls.ad_public_urls')),
    path('api/chat/', include('core.urls.chat_public_urls')),
    path('api/', include('core.urls.banner_public_urls')),
    *build_media_urlpatterns(),
]
