import logging
import secrets
from datetime import timedelta
from typing import Any

from celery import shared_task
from django.core.cache import cache
from django.db import close_old_connections, connection, transaction
from django.db.models import Q
from django.utils import timezone

from core.models import AdminAuditLog, ChatMessage

from ._shared import _facade_attr

logger = logging.getLogger('core.tasks')


@shared_task(name='core.tasks.shred_expired_chat_messages_task', bind=True, soft_time_limit=60, time_limit=90)
def shred_expired_chat_messages_task(self, batch_limit: int = 500) -> dict[str, Any]:
    """
    Tiêu hủy định kỳ các tin nhắn chat hết hạn (Ephemeral TTL) trong Celery Beat,
    tách hoàn toàn tác vụ DB DELETE/UPDATE ra khỏi các endpoint GET chat.
    """
    close_old_connections()
    try:
        from core.services.security import get_chat_security_config

        sec_cfg = get_chat_security_config()
        ttl_seconds = int(sec_cfg.get('ephemeral_ttl', 0) or 0)
        if ttl_seconds <= 0:
            return {'status': 'disabled', 'shredded': 0, 'ephemeral_ttl': 0}

        tz = _facade_attr('timezone', timezone)
        cache_backend = _facade_attr('cache', cache)
        cutoff = tz.now() - timedelta(seconds=ttl_seconds)
        bounded = max(1, min(2000, int(batch_limit or 500)))
        rows = list(
            ChatMessage.objects.filter(
                channel__in=['support', 'p2p'],
                createdAt__lt=cutoff,
            ).values_list('_id', 'thread_user_id')[:bounded]
        )
        if not rows:
            return {'status': 'ok', 'shredded': 0, 'ephemeral_ttl': ttl_seconds}

        target_ids = [r[0] for r in rows]
        thread_uids = list({r[1] for r in rows if r[1] is not None})

        try:
            if 'sqlite' in connection.vendor:
                with connection.cursor() as cursor:
                    cursor.execute("PRAGMA secure_delete = ON;")
        except Exception as exc:
            logger.debug("Unable to enable SQLite secure_delete pragma: %s", exc)

        with transaction.atomic():
            noise_payload = f"SHREDDED_{secrets.token_hex(48)}"
            ChatMessage.objects.filter(_id__in=target_ids).update(
                content=noise_payload,
                metadata_json='',
                is_read=True,
                is_deleted=True,
            )
            ChatMessage.objects.filter(_id__in=target_ids).update(
                content='0' * 64,
                metadata_json='',
            )
            ChatMessage.objects.filter(_id__in=target_ids).delete()

            chat_actions = [
                'reply_support_chat',
                'delete_chat_message',
                'shred_support_thread',
                'purge_all_support_chats',
            ]
            str_msg_ids = [str(x) for x in target_ids]
            audit_q = Q(target_model='ChatMessage', target_id__in=str_msg_ids)
            if thread_uids:
                str_uids = [str(u) for u in thread_uids]
                audit_q |= Q(action__in=chat_actions, target_id__in=str_uids)
            try:
                AdminAuditLog.objects.filter(audit_q).delete()
            except Exception as exc:
                logger.warning("Failed pruning expired chat audit logs: %s", exc)

        if thread_uids:
            cooldown_keys = []
            for uid in thread_uids:
                cooldown_keys.extend([
                    f"chat_support_cd_{uid}",
                    f"chat_comm_cd_{uid}",
                    f"chat_cooldown_comm_{uid}",
                ])
            cache_backend.delete_many(cooldown_keys)

        return {'status': 'ok', 'shredded': len(target_ids), 'ephemeral_ttl': ttl_seconds}
    finally:
        close_old_connections()


@shared_task(name='core.tasks.sync_expired_vip_profile_task', soft_time_limit=30, time_limit=60)
def sync_expired_vip_profile_task(profile_or_user_id: str):
    """Lưu trạng thái VIP hết hạn xuống DB dưới nền (tránh write lock trên HTTP GET)."""
    if not profile_or_user_id:
        return False
    from core.models import UserProfile
    from django.db import models
    tz = _facade_attr('timezone', timezone)
    try:
        updated = UserProfile.objects.filter(
            models.Q(user_id=profile_or_user_id) | models.Q(id=profile_or_user_id),
            vip_expires_at__lt=tz.now(),
            tier__in=['vip', 'premium'],
        ).update(tier='free')
        return bool(updated)
    except Exception as exc:
        logger.warning("sync_expired_vip_profile_task error: %s", exc)
        return False
