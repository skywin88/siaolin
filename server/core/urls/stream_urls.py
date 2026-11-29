from core.urls.stream_admin_urls import urlpatterns as admin_stream_urlpatterns
from core.urls.stream_public_urls import urlpatterns as public_stream_urlpatterns

urlpatterns = [
    *public_stream_urlpatterns,
    *admin_stream_urlpatterns,
]
