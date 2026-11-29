from django.urls import path
from core.views import ad_views as views

# Public-only Advertisement URLs for Edge VPS (STRICTLY excludes manage/* admin endpoints)
urlpatterns = [
    path('', views.getActiveAds, name='active-ads-edge-root'),
    path('active/', views.getActiveAds, name='active-ads-edge'),
    path('bundle/', views.getAdsBundle, name='ads-bundle-edge'),
    path('placements/', views.getActiveAds, name='ad-placements-edge'),
    path('layout/placements/', views.getLayoutPlacements, name='ad-layout-placements-edge'),
    path('telemetry/p/', views.neutralTelemetryPing, name='ad-telemetry-ping-edge'),
    path('<str:pk>/impression/', views.trackAdImpression, name='track-ad-impression-edge'),
    path('<str:pk>/click/', views.trackAdClick, name='track-ad-click-edge'),
]
