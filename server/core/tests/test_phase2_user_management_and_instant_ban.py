from unittest import mock
from django.contrib.auth.models import User
from django.core.cache import caches
from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import AdminNotification, AdminNotificationRead, UserProfile
from core.cache_keys import clear_user_revocation_keys, set_user_revocation_keys, sync_user_sec_cache


class Phase2UserManagementAndInstantBanTests(TestCase):
    def setUp(self):
        for c in caches.all():
            c.clear()
        self.client = APIClient()

        # Create superadmin
        self.superadmin = User.objects.create_superuser(
            username='admin_boss',
            email='boss@meophim.vip',
            password='Password123!',
        )
        self.superadmin_prof, _ = UserProfile.objects.get_or_create(user=self.superadmin)
        self.superadmin_prof.role = 'superadmin'
        self.superadmin_prof.tier = 'premium'
        self.superadmin_prof.save()

        # Create normal user
        self.user = User.objects.create_user(
            username='test_watcher',
            email='watcher@meophim.vip',
            password='Password123!',
        )
        self.user_prof, _ = UserProfile.objects.get_or_create(user=self.user)
        self.user_prof.role = 'user'
        self.user_prof.tier = 'free'
        self.user_prof.tokens = 50
        self.user_prof.save()

        # Generate JWT for superadmin
        refresh_admin = RefreshToken.for_user(self.superadmin)
        self.admin_token = str(refresh_admin.access_token)
        self.admin_headers = {'HTTP_AUTHORIZATION': f'Bearer {self.admin_token}'}

        # Generate JWT for user
        refresh_user = RefreshToken.for_user(self.user)
        self.user_token = str(refresh_user.access_token)
        self.user_headers = {'HTTP_AUTHORIZATION': f'Bearer {self.user_token}'}

    def tearDown(self):
        for c in caches.all():
            c.clear()

    def test_admin_reset_password_argon2_and_revocation(self):
        url = f'/api/admin-suite/users/{self.user.id}/reset-password/'
        payload = {
            'new_password': 'NewSafePassword2026@',
            'must_change_password': True,
        }

        with mock.patch('core.views.admin.users_tokens_views._send_force_disconnect_ws') as mock_ws_send:
            resp = self.client.post(url, payload, format='json', **self.admin_headers)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['token_version'], 2)

        self.user.refresh_from_db()
        self.user_prof.refresh_from_db()

        # Check Argon2 password hash
        self.assertTrue(self.user.check_password('NewSafePassword2026@'))
        self.assertTrue(self.user.password.startswith('argon2$argon2id$'))

        # Check token_version bumped and must_change_password set
        self.assertEqual(self.user_prof.token_version, 2)
        self.assertTrue(self.user_prof.must_change_password)
        self.assertIsNotNone(self.user_prof.password_changed_at)

        # Check WebSocket FORCE_DISCONNECT was broadcasted
        mock_ws_send.assert_called_once()
        self.assertEqual(mock_ws_send.call_args[0][0], self.user.id)

        # Check old JWT token is rejected due to stale token_version
        profile_url = '/api/users/profile/'
        resp_old = self.client.get(profile_url, **self.user_headers)
        self.assertIn(resp_old.status_code, (401, 403))

    def test_user_ban_instant_disconnect_and_rejection(self):
        url = f'/api/admin-suite/users/{self.user.id}/update/'
        payload = {
            'is_banned': True,
            'ban_reason': 'Spam bình luận độc hại',
        }

        with mock.patch('core.views.admin.users_tokens_views._send_force_disconnect_ws') as mock_ws_send:
            resp = self.client.put(url, payload, format='json', **self.admin_headers)

        self.assertEqual(resp.status_code, 200)
        self.user_prof.refresh_from_db()
        self.assertTrue(self.user_prof.is_banned)
        self.assertEqual(self.user_prof.ban_reason, 'Spam bình luận độc hại')

        # Check WebSocket FORCE_DISCONNECT sent
        mock_ws_send.assert_called_once_with(self.user.id, 'Spam bình luận độc hại')

        # Fast-path check: rejected immediately
        resp_check = self.client.get('/api/users/profile/', **self.user_headers)
        self.assertIn(resp_check.status_code, (401, 403))

    def test_admin_notification_crud_and_user_read_flow(self):
        # 1. Admin sends system notification to 'all'
        send_url = '/api/admin-suite/notifications/send/'
        send_payload = {
            'title': 'Bảo trì máy chủ lúc 02:00',
            'content': 'Hệ thống sẽ bảo trì nâng cấp trong 15 phút.',
            'type': 'warning',
            'target_group': 'all',
            'action_url': '/phimhay',
        }
        resp_send = self.client.post(send_url, send_payload, format='json', **self.admin_headers)
        self.assertEqual(resp_send.status_code, 201)
        notif_id = resp_send.data['_id']

        # 2. User fetches notifications
        user_notif_url = '/api/users/notifications/'
        resp_notif = self.client.get(user_notif_url, **self.user_headers)
        self.assertEqual(resp_notif.status_code, 200)
        self.assertEqual(resp_notif.data['unread_count'], 1)
        self.assertEqual(len(resp_notif.data['results']), 1)
        self.assertFalse(resp_notif.data['results'][0]['is_read'])

        # 3. User marks notification as read
        read_url = f'/api/users/notifications/{notif_id}/read/'
        resp_read = self.client.post(read_url, **self.user_headers)
        self.assertEqual(resp_read.status_code, 200)

        # 4. User fetches again -> unread_count is now 0
        resp_notif_2 = self.client.get(user_notif_url, **self.user_headers)
        self.assertEqual(resp_notif_2.status_code, 200)
        self.assertEqual(resp_notif_2.data['unread_count'], 0)
        self.assertTrue(resp_notif_2.data['results'][0]['is_read'])

        # 5. Admin lists sent notifications
        admin_list_url = '/api/admin-suite/notifications/'
        resp_admin_list = self.client.get(admin_list_url, **self.admin_headers)
        self.assertEqual(resp_admin_list.status_code, 200)
        self.assertEqual(len(resp_admin_list.data['results']), 1)

        # 6. Admin deletes notification
        admin_del_url = f'/api/admin-suite/notifications/{notif_id}/delete/'
        resp_del = self.client.delete(admin_del_url, **self.admin_headers)
        self.assertEqual(resp_del.status_code, 200)
        self.assertEqual(AdminNotification.objects.count(), 0)
