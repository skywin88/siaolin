from django.urls import path
from core.views import hero_banner_views

urlpatterns = [
    path('hero-banners/<str:banner_id>/upload-video/', hero_banner_views.admin_upload_hero_banner_video_view, name='hero-banner-upload-video'),
]
