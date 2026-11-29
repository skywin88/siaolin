from django.urls import path, re_path
from core.views import stream_views

# Public playback & proxy Stream URLs for Edge VPS (STRICTLY excludes upload/transcode admin endpoints)
urlpatterns = [
    re_path(r'^play/(?P<token>[^/]+)/stream\.m3u8/?$', stream_views.play_encrypted_m3u8, name="play-encrypted-m3u8"),
    path('embed/<str:token>/', stream_views.play_encrypted_embed, name="play-encrypted-embed"),
    path('key/<str:movie_id>/', stream_views.get_aes128_decryption_key, name="stream-key"),
    path('proxy-m3u8/', stream_views.proxy_clean_m3u8, name="proxy-clean-m3u8"),
    path('clean-m3u8/key/', stream_views.clean_m3u8_key_proxy, name="clean-m3u8-key"),
    path('clean-m3u8/', stream_views.clean_m3u8_proxy, name="clean-m3u8-proxy"),
    path('proxy/', stream_views.stream_cors_proxy, name="stream-cors-proxy"),
]
