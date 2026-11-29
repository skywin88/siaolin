from django.urls import path
from core.views import user_views as views


urlpatterns = [
    path('login/', views.MyTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('token/refresh/', views.refreshTokenView, name='token_refresh'),
    path('register/', views.registerUser, name='register'),
    path('logout/', views.logoutUserView, name='logout'),
    path('session/', views.verifyUserSession, name='user-session-check'),
    path('forgot-password/', views.forgotPasswordView, name='user-forgot-password'),
    path('reset-password/', views.resetPasswordView, name='user-reset-password'),
    path('dashboard/', views.getUserDashboard, name='user-dashboard'),
    path('history/', views.getUserWatchHistory, name='user-history-paginated'),
    path('history/clear/', views.clearAllWatchHistory, name='user-history-clear'),
    path('history/<str:history_pk>/delete/', views.deleteWatchHistoryItem, name='user-history-delete'),
    path('bookmarks/', views.getUserBookmarks, name='user-bookmarks-paginated'),
    path('bookmarks/<str:movie_pk>/', views.toggleMovieBookmark, name='user-bookmark-toggle'),
    path('comments/<str:review_pk>/', views.manageMyComment, name='user-comment-manage'),
    path('profile/', views.getUserProfile, name='users-profile'),
    path('profile/update/', views.updateUserProfile, name='user-profile-update'),
    path('profile/avatar/upload/', views.uploadUserAvatarView, name='user-avatar-upload'),
    path('wallet/', views.getUserWalletView, name='user-wallet'),
    path('wallet/deposit/', views.createTokenDepositOrderView, name='user-deposit-create'),
    path('wallet/buy-vip/', views.purchaseVipWithTokenView, name='user-buy-vip'),
    path('notifications/', views.getUserNotifications, name='user-notifications-list'),
    path('notifications/read-all/', views.markAllNotificationsRead, name='user-notifications-read-all'),
    path('notifications/<str:pk>/read/', views.markNotificationRead, name='user-notification-read'),
    path('', views.getUsers, name='users'),
    path('update/<str:pk>/', views.updateUser, name='user-update'),
    path('delete/<str:pk>/', views.deleteUser, name='user-delete'),
    path('<str:pk>/', views.getUserById, name='user'),
]
