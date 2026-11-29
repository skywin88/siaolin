from django.urls import re_path

from .consumers import WatchRoomConsumer

websocket_urlpatterns = [
    re_path(r'^ws/watch-together/(?P<room_code>[A-Za-z0-9_-]+)/?$', WatchRoomConsumer.as_asgi()),
]
