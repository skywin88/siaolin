from django.urls import path
from core.views import appearance

urlpatterns = [
    # Cấu hình Single Design System & Theme Tokens
    path('config/', appearance.appearance_config_view, name='appearance-config'),
    path('config/reset/', appearance.appearance_config_reset_view, name='appearance-config-reset'),

    # CRUD & Reorder Hero Dynamic Banners
    path('hero-banners/', appearance.hero_banner_list_create_view, name='appearance-hero-banners'),
    path('hero-banners/reorder/', appearance.hero_banner_reorder_view, name='appearance-hero-banners-reorder'),
    path('hero-banners/<uuid:banner_id>/', appearance.hero_banner_detail_view, name='appearance-hero-banner-detail'),

    # Bảng xếp hạng cộng đồng (Top bookmarks, trending genres, recent reviews)
    path('community-ranking/', appearance.community_ranking_view, name='appearance-community-ranking'),
]
