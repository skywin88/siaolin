from django.urls import path
from core.views import chat_views as views

urlpatterns = [
    # Community Chat
    path('community/', views.getCommunityMessages, name='chat-community-list'),
    path('community/post/', views.postCommunityMessage, name='chat-community-post'),

    # Security & Zero-Trace Configuration
    path('security-config/', views.chatSecurityConfigView, name='chat-security-config'),

    # Support / Work Contact Chat
    path('support/', views.getSupportThreadMessages, name='chat-support-messages'),
    path('support/post/', views.postSupportMessage, name='chat-support-post'),
    path('support/burn/', views.burnOwnSupportThread, name='chat-support-burn'),

    # P2P by account_code (both query-param and path variable supported)
    path('lookup/', views.lookupAccountCode, name='chat-lookup-code-query'),
    path('lookup/<str:code>/', views.lookupAccountCode, name='chat-lookup-code'),
    path('p2p/post/', views.postP2pMessage, name='chat-p2p-post-query'),
    path('p2p/', views.getP2pMessages, name='chat-p2p-messages-query'),
    path('p2p/<str:code>/post/', views.postP2pMessage, name='chat-p2p-post'),
    path('p2p/<str:code>/', views.getP2pMessages, name='chat-p2p-messages'),

    # Admin Management & Forensic Shredding
    path('admin/threads/', views.adminListSupportThreads, name='chat-admin-threads'),
    path('admin/threads/<int:user_id>/', views.adminGetThreadMessages, name='chat-admin-thread-detail'),
    path('admin/threads/<int:user_id>/reply/', views.adminReplySupportThread, name='chat-admin-thread-reply'),
    path('admin/threads/<int:user_id>/shred/', views.adminShredSupportThread, name='chat-admin-thread-shred'),
    path('admin/purge-all/', views.adminPurgeAllSupportThreads, name='chat-admin-purge-all'),
    path('admin/messages/<str:message_id>/delete/', views.adminDeleteChatMessage, name='chat-admin-message-delete'),
]
