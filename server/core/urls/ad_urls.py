from django.urls import path
from core.views import ad_views as views

urlpatterns = [
    path('', views.getActiveAds, name='active-ads'),
    path('active/', views.getActiveAds, name='active-ads-alias'),
    path('bundle/', views.getAdsBundle, name='ads-bundle'),
    path('placements/', views.getActiveAds, name='ad-placements'),
    path('layout/placements/', views.getLayoutPlacements, name='ad-layout-placements'),
    path('telemetry/p/', views.neutralTelemetryPing, name='ad-telemetry-ping'),
    path('manage/', views.getAdminAds, name='admin-ads-list'),
    path('manage/master/', views.masterAdSwitchView, name='admin-ads-master'),
    path('manage/preroll-master/', views.toggleMasterPreroll, name='admin-preroll-master'),
    path('manage/create/', views.createAd, name='admin-ad-create'),
    path('manage/<str:pk>/', views.updateAd, name='admin-ad-update-short'),
    path('manage/<str:pk>/update/', views.updateAd, name='admin-ad-update'),
    path('manage/<str:pk>/delete/', views.deleteAd, name='admin-ad-delete'),
    path('<str:pk>/click/', views.trackAdClick, name='track-ad-click'),
    path('<str:pk>/impression/', views.trackAdImpression, name='track-ad-impression'),
]
