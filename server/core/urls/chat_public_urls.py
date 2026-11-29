from django.urls import path
from core.views import chat_views as views

# Public & authenticated viewer Chat URLs for Edge VPS (STRICTLY excludes admin/* endpoints)
urlpatterns = [
    path('community/', views.getCommunityMessages, name='chat-community-list-edge'),
    path('community/post/', views.postCommunityMessage, name='chat-community-post-edge'),
    path('security-config/', views.chatSecurityConfigView, name='chat-security-config-edge'),
    path('support/', views.getSupportThreadMessages, name='chat-support-messages-edge'),
    path('support/post/', views.postSupportMessage, name='chat-support-post-edge'),
    path('support/burn/', views.burnOwnSupportThread, name='chat-support-burn-edge'),
    path('lookup/', views.lookupAccountCode, name='chat-lookup-code-query-edge'),
    path('lookup/<str:code>/', views.lookupAccountCode, name='chat-lookup-code-edge'),
    path('p2p/post/', views.postP2pMessage, name='chat-p2p-post-query-edge'),
    path('p2p/', views.getP2pMessages, name='chat-p2p-messages-query-edge'),
    path('p2p/<str:code>/post/', views.postP2pMessage, name='chat-p2p-post-edge'),
    path('p2p/<str:code>/', views.getP2pMessages, name='chat-p2p-messages-edge'),
]
