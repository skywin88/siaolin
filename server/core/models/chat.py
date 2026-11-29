import uuid

from django.contrib.auth.models import User
from django.db import models


class ChatMessage(models.Model):
    """
    Tin nhắn trò chuyện 3 kênh:
      - community: phòng chat chung cho mọi thành viên.
      - support:   khách hàng <-> Ban Quản Trị (thread_user = khách hàng sở hữu luồng hỗ trợ).
      - p2p:       hai thành viên nhắn riêng qua mã định danh (sender -> recipient).
    """
    CHANNEL_CHOICES = (
        ('community', 'Cộng đồng'),
        ('support', 'Hỗ trợ / Liên hệ công việc'),
        ('p2p', 'Nhắn tin riêng'),
    )
    _id = models.UUIDField(default=uuid.uuid4, unique=True, primary_key=True, editable=False)
    channel = models.CharField(max_length=20, choices=CHANNEL_CHOICES, db_index=True)
    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name='chat_sent')
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='chat_received')
    thread_user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='chat_support_threads')
    is_staff_reply = models.BooleanField(default=False)
    content = models.TextField(max_length=4000)
    metadata_json = models.TextField(blank=True, default='')
    is_read = models.BooleanField(default=False)
    is_deleted = models.BooleanField(default=False)
    createdAt = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-createdAt']
        indexes = [
            models.Index(fields=['channel', '-createdAt'], name='idx_chat_channel_created'),
            models.Index(fields=['thread_user', '-createdAt'], name='idx_chat_thread_created'),
            models.Index(fields=['recipient', 'is_read'], name='idx_chat_recipient_read'),
        ]

    def __str__(self):
        return f"[{self.channel}] {self.sender_id}: {self.content[:30]}"
