"""
ASGI config for server project.

Exposes the ASGI callable ``application`` handling HTTP and WebSocket
protocols via Django Channels.
"""

import os

from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'server.settings')

django_asgi_app = get_asgi_application()

from watch_together.auth import TicketAuthMiddleware  # noqa: E402
from watch_together.routing import websocket_urlpatterns  # noqa: E402

application = ProtocolTypeRouter({
    'http': django_asgi_app,
    'websocket': AllowedHostsOriginValidator(
        TicketAuthMiddleware(
            URLRouter(websocket_urlpatterns)
        )
    ),
})
