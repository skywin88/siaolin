import os
from django.conf import settings
from django.urls import path
from server.urls_common import (
    build_media_urlpatterns,
    common_urlpatterns,
    core_admin_urlpatterns,
    serve_media_with_fallback,  # noqa: F401
)

role = getattr(settings, 'SERVER_ROLE', os.environ.get('SERVER_ROLE', 'all')).strip().lower()

if role == 'edge':
    from server.urls_edge import urlpatterns
elif role == 'core':
    from server.urls_core import urlpatterns
else:
    from django.contrib import admin

    # SERVER_ROLE == 'all' (Single VPS Mode)
    urlpatterns = [
        path('django-cp-core/', admin.site.urls),
        *common_urlpatterns,
        *core_admin_urlpatterns,
        *build_media_urlpatterns(),
    ]
