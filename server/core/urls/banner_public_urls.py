from django.urls import path
from core.views import banner_views

# Public-only Banner URLs for Edge VPS (STRICTLY excludes admin/banners/* endpoints)
urlpatterns = [
    path('banners/<str:placement_key>/', banner_views.get_public_banner, name='public-banner'),
]
