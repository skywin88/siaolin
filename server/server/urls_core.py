from django.contrib import admin
from django.urls import path
from server.urls_common import (
    build_media_urlpatterns,
    common_urlpatterns,
    core_admin_urlpatterns,
    serve_media_with_fallback,  # noqa: F401
)

urlpatterns = [
    # Secret Django Admin Portal for Core VPS (Accessible via SSH Tunnel)
    path('secret-admin/', admin.site.urls),
    *common_urlpatterns,
    *core_admin_urlpatterns,
    *build_media_urlpatterns(),
]
