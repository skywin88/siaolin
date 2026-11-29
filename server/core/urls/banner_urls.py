from django.urls import path
from core.views import banner_views
from core.urls.banner_public_urls import urlpatterns as public_banner_urlpatterns

urlpatterns = [
    *public_banner_urlpatterns,
    path('admin/banners/', banner_views.list_admin_banners, name='admin-banners-list'),
    path('admin/banners/<str:placement_key>/', banner_views.update_admin_banner, name='admin-banner-update'),
]
