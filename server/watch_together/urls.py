from django.urls import path

from . import views

urlpatterns = [
    # User APIs
    path('api/watch-together/config/', views.get_public_config, name='wt-config'),
    path('api/watch-together/ws-ticket/', views.issue_ws_ticket, name='wt-ws-ticket'),
    path('api/watch-together/rooms/', views.create_room, name='wt-create-room'),
    path('api/watch-together/rooms/lookup/', views.lookup_room, name='wt-lookup-room'),
    path('api/watch-together/rooms/public/', views.list_public_rooms, name='wt-public-rooms'),
    path('api/watch-together/rooms/mine/', views.my_rooms, name='wt-my-rooms'),
    path('api/watch-together/rooms/<str:room_code>/verify-password/', views.verify_room_password, name='wt-verify-password'),
    path('api/watch-together/rooms/<str:room_code>/close/', views.close_room, name='wt-close-room'),
    path('api/watch-together/rooms/<str:room_code>/invite/', views.invite_to_room, name='wt-invite-room'),
    path('api/watch-together/rooms/<str:room_code>/', views.room_detail, name='wt-delete-room'),
    path('api/watch-together/invites/', views.list_invites, name='wt-list-invites'),
    path('api/watch-together/invites/<str:invite_id>/', views.delete_invite, name='wt-delete-invite'),

    # Admin APIs
    path('api/admin/watch-together/settings/', views.admin_settings, name='wt-admin-settings'),
    path('api/admin/watch-together/rooms/active/', views.admin_active_rooms, name='wt-admin-active-rooms'),
    path('api/admin/watch-together/rooms/<str:room_code>/close/', views.admin_close_room, name='wt-admin-close-room'),
    path('api/admin/watch-together/rooms/<str:room_code>/announce/', views.admin_announce_room, name='wt-admin-announce-room'),
    path('api/admin/watch-together/rooms/<str:room_code>/messages/<str:msg_id>/', views.admin_delete_message, name='wt-admin-delete-message'),
    path('api/admin/watch-together/moderations/', views.admin_moderations, name='wt-admin-moderations'),
    path('api/admin/watch-together/moderations/<int:mod_id>/', views.admin_revoke_moderation, name='wt-admin-revoke-moderation'),
]
