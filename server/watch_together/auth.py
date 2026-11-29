"""
One-time WebSocket Ticket authentication middleware for Django Channels.
Reads `?ticket=<token>` from query string, atomically consumes it from Redis,
and attaches the authenticated Django User to `scope['user']`.
"""
from __future__ import annotations

from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser

from core.authentication import is_user_session_revoked

from .redis_state import store

User = get_user_model()


@database_sync_to_async
def _get_active_user(user_id: int):
    try:
        user = User.objects.select_related('profile').get(pk=user_id, is_active=True)
        profile = getattr(user, 'profile', None)
        if profile is not None and getattr(profile, 'is_banned', False):
            return AnonymousUser()
        if is_user_session_revoked(user):
            return AnonymousUser()
        return user
    except User.DoesNotExist:
        return AnonymousUser()


class TicketAuthMiddleware(BaseMiddleware):
    async def __call__(self, scope, receive, send):
        raw_qs = scope.get('query_string', b'').decode('utf-8', errors='ignore')
        params = parse_qs(raw_qs)
        ticket_list = params.get('ticket')
        ticket = ticket_list[0].strip() if ticket_list else ''

        user = AnonymousUser()
        if ticket:
            user_id = store.consume_ws_ticket(ticket)
            if user_id is not None:
                user = await _get_active_user(user_id)

        scope['user'] = user
        return await super().__call__(scope, receive, send)
