import json
import time
from django.test import TestCase
from django.contrib.auth.models import User
from django.core.cache import cache
from rest_framework.test import APIClient
from rest_framework import status

from core.models import UserProfile, ChatMessage, TokenDepositOrder, Movie, Episode, BrokenReport
from core.services.account_code import generate_account_code, normalize_account_code


class ChatAndCryptoTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

        # Admin user
        self.admin_user = User.objects.create_superuser(
            username='admin_test@meophim.vip',
            email='admin_test@meophim.vip',
            password='Password123!',
            first_name='Admin Boss',
        )
        self.admin_profile, _ = UserProfile.objects.get_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'tier': 'vip'}
        )
        if not self.admin_profile.account_code:
            self.admin_profile.account_code = generate_account_code('admin_test')
            self.admin_profile.save()

        # Normal User A
        self.user_a = User.objects.create_user(
            username='usera@meophim.vip',
            email='usera@meophim.vip',
            password='Password123!',
            first_name='User Alpha',
        )
        self.profile_a, _ = UserProfile.objects.get_or_create(
            user=self.user_a,
            defaults={'role': 'user', 'tier': 'free'}
        )
        if not self.profile_a.account_code:
            self.profile_a.account_code = generate_account_code('usera')
            self.profile_a.save()

        # Normal User B
        self.user_b = User.objects.create_user(
            username='userb@meophim.vip',
            email='userb@meophim.vip',
            password='Password123!',
            first_name='User Beta',
        )
        self.profile_b, _ = UserProfile.objects.get_or_create(
            user=self.user_b,
            defaults={'role': 'user', 'tier': 'free'}
        )
        if not self.profile_b.account_code:
            self.profile_b.account_code = generate_account_code('userb')
            self.profile_b.save()

    def test_account_code_format_and_normalization(self):
        code = self.profile_a.account_code
        self.assertTrue(len(code) >= 7)
        self.assertIn('#', code)
        self.assertEqual(normalize_account_code(code), code.lower())
        self.assertEqual(normalize_account_code(f"  {code.upper()}  "), code.lower())
        self.assertEqual(normalize_account_code("invalid_code"), "")
        self.assertEqual(normalize_account_code("abc#12"), "")

    def test_community_chat_flow(self):
        import urllib.parse
        # 1. Guest can view community messages
        resp = self.client.get('/api/chat/community/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn('results', resp.data)

        # 2. Guest cannot post
        resp = self.client.post('/api/chat/community/post/', {'content': 'Hello from guest'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

        # 3. Authenticated user can post
        self.client.force_authenticate(user=self.user_a)
        resp = self.client.post('/api/chat/community/post/', {
            'content': 'Xin chào cộng đồng MeoPhim!',
            'metadata': {
                'type': 'movie_share',
                'movie_id': 'test-slug-123',
                'movie_title': 'Avatar 3',
                'movie_slug': 'avatar-3',
                'movie_poster': 'https://image.tmdb.org/t/p/w500/test.jpg',
            }
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data['message']['content'], 'Xin chào cộng đồng MeoPhim!')
        self.assertEqual(resp.data['message']['metadata']['movie_title'], 'Avatar 3')

        # 4. Normal user faces 10s cooldown
        resp2 = self.client.post('/api/chat/community/post/', {'content': 'Spam test'}, format='json')
        self.assertEqual(resp2.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

        # 5. Privileged user (Admin / VIP) bypasses cooldown
        self.client.force_authenticate(user=self.admin_user)
        admin_post = self.client.post('/api/chat/community/post/', {'content': 'Admin announcement 1'}, format='json')
        self.assertEqual(admin_post.status_code, status.HTTP_201_CREATED)
        admin_post_2 = self.client.post('/api/chat/community/post/', {'content': 'Admin announcement 2'}, format='json')
        self.assertEqual(admin_post_2.status_code, status.HTTP_201_CREATED)

    def test_support_and_work_chat_flow(self):
        # User A sends support message
        self.client.force_authenticate(user=self.user_a)
        resp = self.client.post('/api/chat/support/post/', {'content': 'Cần hợp tác quảng cáo'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

        # User A reads support thread
        thread_resp = self.client.get('/api/chat/support/')
        self.assertEqual(thread_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(thread_resp.data['results']), 1)
        self.assertEqual(thread_resp.data['results'][0]['content'], 'Cần hợp tác quảng cáo')

        # Admin lists threads
        from rest_framework_simplejwt.tokens import RefreshToken
        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {admin_token}')

        admin_threads = self.client.get('/api/chat/admin/threads/')
        self.assertEqual(admin_threads.status_code, status.HTTP_200_OK)
        thread_users = [t['user_id'] for t in admin_threads.data]
        self.assertIn(self.user_a.id, thread_users)

        # Admin replies to User A
        reply_resp = self.client.post(
            f'/api/chat/admin/threads/{self.user_a.id}/reply/',
            {'content': 'Chào bạn, vui lòng gửi proposal qua email support.'},
            format='json'
        )
        self.assertEqual(reply_resp.status_code, status.HTTP_201_CREATED)
        self.assertTrue(reply_resp.data['message']['is_staff_reply'])

    def test_p2p_chat_flow(self):
        import urllib.parse
        encoded_b = urllib.parse.quote(self.profile_b.account_code)
        encoded_a = urllib.parse.quote(self.profile_a.account_code)

        # User A looks up User B by account_code
        self.client.force_authenticate(user=self.user_a)
        lookup = self.client.get(f'/api/chat/lookup/{encoded_b}/')
        self.assertEqual(lookup.status_code, status.HTTP_200_OK)
        self.assertEqual(lookup.data['account_code'], self.profile_b.account_code)

        # Cannot look up own account code
        own_lookup = self.client.get(f'/api/chat/lookup/{encoded_a}/')
        self.assertEqual(own_lookup.status_code, status.HTTP_400_BAD_REQUEST)

        # User A sends P2P message to User B
        p2p_post = self.client.post(
            f'/api/chat/p2p/{encoded_b}/post/',
            {'content': 'Xin chào User B!'},
            format='json'
        )
        self.assertEqual(p2p_post.status_code, status.HTTP_201_CREATED)

        # User B reads P2P messages with User A
        self.client.force_authenticate(user=self.user_b)
        p2p_history = self.client.get(f'/api/chat/p2p/{encoded_a}/')
        self.assertEqual(p2p_history.status_code, status.HTTP_200_OK)
        self.assertEqual(len(p2p_history.data['results']), 1)
        self.assertEqual(p2p_history.data['results'][0]['content'], 'Xin chào User B!')

    def test_crypto_deposit_order_flow(self):
        self.client.force_authenticate(user=self.user_a)
        # Create crypto deposit order
        txid = '0x1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef'
        resp = self.client.post('/api/users/wallet/deposit/', {
            'payment_method': 'crypto',
            'amount_crypto': 10,
            'crypto_network': 'USDT (BEP-20)',
            'txid': txid,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        order_id = resp.data['order']['_id']

        # Duplicate TXID should be rejected
        dup_resp = self.client.post('/api/users/wallet/deposit/', {
            'payment_method': 'crypto',
            'amount_crypto': 10,
            'crypto_network': 'USDT (BEP-20)',
            'txid': txid,
        }, format='json')
        self.assertEqual(dup_resp.status_code, status.HTTP_400_BAD_REQUEST)

        # Admin approves crypto order
        from rest_framework_simplejwt.tokens import RefreshToken
        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {admin_token}')

        approve_resp = self.client.post(f'/api/admin-suite/tokens/orders/{order_id}/approve/')
        self.assertEqual(approve_resp.status_code, status.HTTP_200_OK)

        self.profile_a.refresh_from_db()
        self.assertGreater(self.profile_a.tokens, 0)

    def test_incremental_chat_polling_with_since(self):
        self.client.force_authenticate(user=self.admin_user)
        # Post 2 messages with small sleep
        self.client.post('/api/chat/community/post/', {'content': 'First message'}, format='json')
        time.sleep(0.05)
        cutoff_ts = int(time.time() * 1000)
        time.sleep(0.05)
        self.client.post('/api/chat/community/post/', {'content': 'Second message'}, format='json')

        # Poll since cutoff_ts (milliseconds format)
        resp = self.client.get(f'/api/chat/community/?since={cutoff_ts}')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Must not crash with AttributeError: module timezone has no attribute utc
        self.assertTrue(len(resp.data['results']) >= 1)
        contents = [m['content'] for m in resp.data['results']]
        self.assertIn('Second message', contents)

    def test_admin_update_account_code(self):
        from rest_framework_simplejwt.tokens import RefreshToken
        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {admin_token}')

        # 1. Update to valid new code
        resp = self.client.put(
            f'/api/admin-suite/users/{self.user_a.id}/update/',
            {'account_code': 'hero#9999'},
            format='json'
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.profile_a.refresh_from_db()
        self.assertEqual(self.profile_a.account_code, 'hero#9999')

        # 2. Duplicate code should fail
        resp_dup = self.client.put(
            f'/api/admin-suite/users/{self.user_b.id}/update/',
            {'account_code': 'hero#9999'},
            format='json'
        )
        self.assertEqual(resp_dup.status_code, status.HTTP_400_BAD_REQUEST)

        # 3. Submitting unchanged code should succeed
        resp_same = self.client.put(
            f'/api/admin-suite/users/{self.user_a.id}/update/',
            {'account_code': 'hero#9999', 'name': 'Updated Name'},
            format='json'
        )
        self.assertEqual(resp_same.status_code, status.HTTP_200_OK)

    def test_auto_heal_report(self):
        from unittest.mock import patch
        from rest_framework_simplejwt.tokens import RefreshToken
        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {admin_token}')

        movie = Movie.objects.create(name='Test Broken Movie', slug='test-broken-movie')
        report = BrokenReport.objects.create(movie=movie, issue_type='broken_link')

        with patch('core.services.crawler_service.ZeroCostMovieCrawler.crawl_movie_by_slug') as mock_crawl:
            mock_crawl.return_value = {'status': 'success'}
            resp = self.client.post(f'/api/admin-suite/reports/{report._id}/auto-heal/')
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            mock_crawl.assert_called_once_with('test-broken-movie')

            report.refresh_from_db()
            self.assertEqual(report.status, 'resolved')

        # Invalid UUID should return 404, not 500
        resp_invalid = self.client.post('/api/admin-suite/reports/not-a-valid-uuid/auto-heal/')
        self.assertEqual(resp_invalid.status_code, status.HTTP_404_NOT_FOUND)

    def test_aead_encryption_at_rest_and_zero_trace_shredding(self):
        from rest_framework_simplejwt.tokens import RefreshToken
        from core.models import AdminAuditLog
        from core.services.security import CHAT_ENC_PREFIX

        # 1. User A sends a confidential support message
        self.client.force_authenticate(user=self.user_a)
        secret_text = 'Mật khẩu hợp đồng VIP: 998877 - Tuyệt mật không để lộ!'
        post_resp = self.client.post('/api/chat/support/post/', {'content': secret_text}, format='json')
        self.assertEqual(post_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(post_resp.data['message']['content'], secret_text)
        self.assertTrue(post_resp.data['message']['is_encrypted'])

        # 2. Verify raw database record is encrypted with ENCv1$ and does NOT contain plaintext
        msg_id = post_resp.data['message']['_id']
        raw_db_msg = ChatMessage.objects.get(_id=msg_id)
        self.assertTrue(raw_db_msg.content.startswith(CHAT_ENC_PREFIX))
        self.assertNotIn('998877', raw_db_msg.content)
        self.assertNotIn('Tuyệt mật', raw_db_msg.content)

        # 3. Admin replies and then performs Zero-Trace Forensic Shred on User A's thread
        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {admin_token}')

        reply_resp = self.client.post(
            f'/api/chat/admin/threads/{self.user_a.id}/reply/',
            {'content': 'Đã nhận thông tin mật, sẽ tiêu hủy ngay sau khi đọc.'},
            format='json'
        )
        self.assertEqual(reply_resp.status_code, status.HTTP_201_CREATED)
        reply_db = ChatMessage.objects.get(_id=reply_resp.data['message']['_id'])
        self.assertTrue(reply_db.content.startswith(CHAT_ENC_PREFIX))

        # Create a dummy audit log referencing user_a to verify forensic audit scrubbing
        AdminAuditLog.objects.create(
            user=self.admin_user,
            username=self.admin_user.username,
            action='reply_support_chat',
            target_model='User',
            target_id=str(self.user_a.id),
            details=f'Reply to thread_{self.user_a.id}'
        )

        shred_resp = self.client.post(f'/api/chat/admin/threads/{self.user_a.id}/shred/')
        self.assertEqual(shred_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(shred_resp.data['shredded_count'], 2)

        # Verify 0 messages remain in DB (even soft-deleted) and 0 audit logs remain for this thread
        self.assertEqual(ChatMessage.objects.filter(channel='support', thread_user=self.user_a).count(), 0)
        self.assertEqual(
            AdminAuditLog.objects.filter(action='reply_support_chat', target_id=str(self.user_a.id)).count(),
            0
        )

    def test_user_self_burn_and_admin_panic_wipe(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        # User A sends 2 messages then burns own thread
        self.client.force_authenticate(user=self.user_a)
        self.client.post('/api/chat/support/post/', {'content': 'Tin nhắn tự hủy 1'}, format='json')
        time.sleep(2.1)
        self.client.post('/api/chat/support/post/', {'content': 'Tin nhắn tự hủy 2'}, format='json')

        burn_resp = self.client.post('/api/chat/support/burn/')
        self.assertEqual(burn_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(ChatMessage.objects.filter(channel='support', thread_user=self.user_a).count(), 0)

        # User B sends a message, then Admin triggers Panic Wipe
        self.client.force_authenticate(user=self.user_b)
        self.client.post('/api/chat/support/post/', {'content': 'Tin nhắn của User B'}, format='json')
        self.assertEqual(ChatMessage.objects.filter(channel='support').count(), 1)

        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {admin_token}')
        purge_resp = self.client.post('/api/chat/admin/purge-all/')
        self.assertEqual(purge_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(ChatMessage.objects.filter(channel='support').count(), 0)

    def test_ephemeral_ttl_auto_destruction_and_security_config(self):
        from datetime import timedelta
        from django.utils import timezone
        from rest_framework_simplejwt.tokens import RefreshToken

        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {admin_token}')

        # Admin configures Ephemeral TTL = 300s (5 minutes) and Incognito mode = true
        cfg_resp = self.client.post('/api/chat/security-config/', {
            'e2ee_enabled': True,
            'ephemeral_ttl': 300,
            'incognito_mode': True,
            'zero_audit_log': True,
            'allow_user_burn': True,
            'anti_copy_guard': True,
        }, format='json')
        self.assertEqual(cfg_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(cfg_resp.data['config']['ephemeral_ttl'], 300)
        self.assertEqual(cfg_resp.data['config']['incognito_mode'], True)

        # Create an expired support message (created 10 minutes ago)
        msg = ChatMessage.objects.create(
            sender=self.user_a,
            channel='support',
            thread_user=self.user_a,
            content='Expired secret message'
        )
        ChatMessage.objects.filter(_id=msg._id).update(
            createdAt=timezone.now() - timedelta(seconds=600)
        )

        # Fetching support thread hides expired message without synchronous DB writes; Celery task shreds DB
        self.client.force_authenticate(user=self.user_a)
        get_resp = self.client.get('/api/chat/support/')
        self.assertEqual(get_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(get_resp.data['results']), 0)
        from core.tasks import shred_expired_chat_messages_task
        shred_expired_chat_messages_task()
        self.assertEqual(ChatMessage.objects.filter(_id=msg._id).count(), 0)

    def test_high_ctr_ad_positions_and_public_luxury_theme_config(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        # 1. Verify Public Site Config returns Velvet Obsidian Slate (#101626) & luxury theme keys
        cfg_resp = self.client.get('/api/movies/site-config/')
        self.assertEqual(cfg_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(cfg_resp.data.get('theme_bg_style'), '#101626')
        self.assertEqual(cfg_resp.data.get('theme_ambient_glow'), True)
        self.assertEqual(cfg_resp.data.get('theme_hero_spotlight'), True)

        # 2. Admin creates ads in the new high-CTR non-intrusive positions
        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {admin_token}')

        for pos in ['native_infeed', 'player_pause', 'next_ep_card']:
            create_resp = self.client.post('/api/ads/manage/create/', {
                'title': f'Campaign {pos}',
                'position': pos,
                'media_type': 'image',
                'media_url': 'https://meophim.vip/banner.jpg',
                'target_url': 'https://meophim.vip/promo',
                'is_active': True,
            }, format='json')
            self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
            ad_id = create_resp.data['_id']

            # Public client fetches ad by position
            list_resp = self.client.get(f'/api/ads/?position={pos}')
            self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
            self.assertEqual(len(list_resp.data), 1)
            self.assertEqual(list_resp.data[0]['position'], pos)

            # Track impression & click
            imp_resp = self.client.post(f'/api/ads/{ad_id}/impression/')
            self.assertEqual(imp_resp.status_code, status.HTTP_200_OK)
            clk_resp = self.client.post(f'/api/ads/{ad_id}/click/')
            self.assertEqual(clk_resp.status_code, status.HTTP_200_OK)

    def test_incognito_masking_and_scoped_forensic_shred_and_e2ee_metadata(self):
        import urllib.parse
        from rest_framework_simplejwt.tokens import RefreshToken
        from core.models import AdminAuditLog, UserProfile
        from core.services.security import save_chat_security_config

        # Give user_a and user_b avatars and verify incognito_mode=True masks real names & avatars
        UserProfile.objects.filter(user=self.user_a).update(avatar_url='https://example.com/a.png')
        UserProfile.objects.filter(user=self.user_b).update(avatar_url='https://example.com/b.png')
        save_chat_security_config({'incognito_mode': True, 'zero_audit_log': False})

        # 1. User A sends client-locked E2EE message with metadata={'e2ee_client': True}
        self.client.force_authenticate(user=self.user_a)
        post_a = self.client.post('/api/chat/support/post/', {
            'content': 'E2EE_LOCK::v1::somesalt::someiv::somecipher',
            'metadata': {'e2ee_client': True},
        }, format='json')
        self.assertEqual(post_a.status_code, status.HTTP_201_CREATED)
        msg_a = post_a.data['message']
        # Real first_name "User Alpha" and real avatar must be masked in incognito mode
        self.assertNotEqual(msg_a['sender']['name'], 'User Alpha')
        self.assertEqual(msg_a['sender']['avatar_url'], '')
        self.assertTrue(msg_a['metadata'].get('e2ee_client'))
        self.assertTrue(msg_a['metadata'].get('e2ee_locked'))

        # Verify GET /api/chat/support/ returns security_config key
        get_sup = self.client.get('/api/chat/support/')
        self.assertEqual(get_sup.status_code, status.HTTP_200_OK)
        self.assertIn('security_config', get_sup.data)
        self.assertTrue(get_sup.data['security_config']['incognito_mode'])

        # Verify lookupAccountCode masks User B's real first_name and avatar in incognito mode
        encoded_b = urllib.parse.quote(self.profile_b.account_code)
        lookup_resp = self.client.get(f'/api/chat/lookup/{encoded_b}/')
        self.assertEqual(lookup_resp.status_code, status.HTTP_200_OK)
        self.assertNotEqual(lookup_resp.data['name'], 'User Beta')
        self.assertEqual(lookup_resp.data['avatar_url'], '')

        # 2. Admin replies to both User A and User B with zero_audit_log=False so audit logs are created
        admin_token = str(RefreshToken.for_user(self.admin_user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {admin_token}')
        reply_a = self.client.post(f'/api/chat/admin/threads/{self.user_a.id}/reply/', {
            'content': 'E2EE_LOCK::v1::adminsalt::adminiv::admincipher',
            'metadata': {'e2ee_client': True},
        }, format='json')
        self.assertEqual(reply_a.status_code, status.HTTP_201_CREATED)
        reply_msg_a = reply_a.data['message']
        self.assertTrue(reply_msg_a['metadata'].get('e2ee_client'))
        self.assertEqual(reply_msg_a['sender']['name'], 'BQT Bảo Mật')

        reply_b = self.client.post(f'/api/chat/admin/threads/{self.user_b.id}/reply/', {
            'content': 'Hello User B',
        }, format='json')
        self.assertEqual(reply_b.status_code, status.HTTP_201_CREATED)

        # Both User A and User B should have audit logs now
        self.assertEqual(
            AdminAuditLog.objects.filter(action='reply_support_chat', target_id=str(self.user_a.id)).count(), 1
        )
        self.assertEqual(
            AdminAuditLog.objects.filter(action='reply_support_chat', target_id=str(self.user_b.id)).count(), 1
        )

        # Admin thread list in incognito mode should mask real first_name
        threads_resp = self.client.get('/api/chat/admin/threads/')
        self.assertEqual(threads_resp.status_code, status.HTTP_200_OK)
        for t in threads_resp.data:
            self.assertNotIn(t['name'], ['User Alpha', 'User Beta'])

        # 3. Shredding User A's thread must NOT wipe User B's audit log
        shred_a = self.client.post(f'/api/chat/admin/threads/{self.user_a.id}/shred/')
        self.assertEqual(shred_a.status_code, status.HTTP_200_OK)
        self.assertEqual(
            AdminAuditLog.objects.filter(action='reply_support_chat', target_id=str(self.user_a.id)).count(), 0
        )
        self.assertEqual(
            AdminAuditLog.objects.filter(action='reply_support_chat', target_id=str(self.user_b.id)).count(), 1
        )

    def test_random_account_code_never_starts_with_admi_and_migrates_legacy(self):
        import re
        from core.services.account_code import ensure_valid_random_account_code

        for seed in ['admin', 'administrator', 'admin@meophim.vip', 'user']:
            code = generate_account_code(seed)
            self.assertRegex(code, r'^[a-z]{4}#\d{4}$')
            self.assertFalse(code.startswith('admi#'))

        # Force legacy 'admi#6482' on admin_profile and verify auto-migration
        self.admin_profile.account_code = 'admi#6482'
        self.admin_profile.save(update_fields=['account_code'])
        migrated = ensure_valid_random_account_code(self.admin_profile)
        self.assertRegex(migrated, r'^[a-z]{4}#\d{4}$')
        self.assertNotEqual(migrated[:5], 'admi#')
        self.admin_profile.refresh_from_db()
        self.assertEqual(self.admin_profile.account_code, migrated)

    def test_p2p_lookup_and_messaging_with_query_params_and_percent23(self):
        self.client.force_authenticate(user=self.user_a)
        code_b = self.profile_b.account_code
        pct_encoded = code_b.replace('#', '%23')

        # 1. Lookup via ?code= query parameter
        res_q = self.client.get(f'/api/chat/lookup/?code={pct_encoded}')
        self.assertEqual(res_q.status_code, status.HTTP_200_OK)
        self.assertEqual(res_q.data['account_code'], code_b)

        # 2. Post P2P message via /api/chat/p2p/post/ with code in JSON body
        post_res = self.client.post(
            '/api/chat/p2p/post/',
            {'code': code_b, 'content': 'Tin nhắn qua query/body không lỗi dấu #'},
            format='json',
        )
        self.assertEqual(post_res.status_code, status.HTTP_201_CREATED)

        # 3. Fetch P2P history via /api/chat/p2p/?code=...
        hist_res = self.client.get(f'/api/chat/p2p/?code={pct_encoded}')
        self.assertEqual(hist_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(hist_res.data['results']), 1)
        self.assertEqual(hist_res.data['results'][0]['content'], 'Tin nhắn qua query/body không lỗi dấu #')

    def test_arbitrary_popunder_ip_limit_in_site_config_and_full_pool_rotation(self):
        from core.models import SystemSetting
        from core.views.movie_views import _rotate_movie_pool

        SystemSetting.objects.update_or_create(key='popunder_enabled', defaults={'value': 'true'})
        SystemSetting.objects.update_or_create(key='popunder_frequency_per_day', defaults={'value': '10000'})
        SystemSetting.objects.update_or_create(key='popunder_delay_sec', defaults={'value': '4'})

        cfg_resp = self.client.get('/api/movies/site-config/')
        self.assertEqual(cfg_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(cfg_resp.data['popunder_enabled'], True)
        self.assertEqual(cfg_resp.data['popunder_frequency_per_day'], 10000)
        self.assertEqual(cfg_resp.data['popunder_delay_sec'], 4)

        # Create 25 movies and verify _rotate_movie_pool rotates all items (including first 2) across slots
        for idx in range(25):
            Movie.objects.create(
                name=f'Movie Test {idx}',
                slug=f'movie-test-{idx}',
                isMovie=True,
                views=idx * 10,
            )
        qs = Movie.objects.all().order_by('-views', '-createdAt')
        slot_1 = [str(m._id) for m in _rotate_movie_pool(qs, slot_seed=100, limit=10)]
        slot_2 = [str(m._id) for m in _rotate_movie_pool(qs, slot_seed=101, limit=10)]
        self.assertEqual(len(slot_1), 10)
        self.assertEqual(len(slot_2), 10)
        self.assertNotEqual(slot_1, slot_2)

    def test_movie_card_serializer_includes_trailer_url(self):
        from core.serializers import MovieCardSerializer
        m = Movie.objects.create(
            name='Avatar 3: Fire and Ash',
            slug='avatar-3-fire-and-ash',
            trailer_url='https://www.youtube.com/watch?v=dQw4w9WgXcQ',
            isMovie=True,
        )
        data = MovieCardSerializer(m).data
        self.assertIn('trailer_url', data)
        self.assertEqual(data['trailer_url'], 'https://www.youtube.com/watch?v=dQw4w9WgXcQ')

    def test_token_deposit_master_switch_and_crypto_config(self):
        from core.models import SystemSetting

        self.client.force_authenticate(user=self.user_a)

        # 1. Default: Enabled
        w_res = self.client.get('/api/users/wallet/')
        self.assertEqual(w_res.status_code, status.HTTP_200_OK)
        self.assertTrue(w_res.data['bank_info']['token_deposit_master_enabled'])
        self.assertTrue(w_res.data['bank_info']['deposit_enabled'])
        self.assertTrue(w_res.data['crypto_info']['enabled'])

        # 2. Configure custom crypto address & rates in SystemSetting
        SystemSetting.objects.update_or_create(key='crypto_wallet_address', defaults={'value': '0xCustomWalletAddress123'})
        SystemSetting.objects.update_or_create(key='crypto_network', defaults={'value': 'USDT (TRC-20)'})
        SystemSetting.objects.update_or_create(key='crypto_rate_usdt', defaults={'value': '30'})
        SystemSetting.objects.update_or_create(key='crypto_instructions', defaults={'value': 'Custom guide for crypto'})

        w_res2 = self.client.get('/api/users/wallet/')
        self.assertEqual(w_res2.data['crypto_info']['wallet_address'], '0xCustomWalletAddress123')
        self.assertEqual(w_res2.data['crypto_info']['network'], 'USDT (TRC-20)')
        self.assertEqual(w_res2.data['crypto_info']['rate_usdt_to_token'], 30)
        self.assertEqual(w_res2.data['crypto_info']['instructions'], 'Custom guide for crypto')

        # 3. Disable via token_deposit_master_enabled = 'false'
        SystemSetting.objects.update_or_create(key='token_deposit_master_enabled', defaults={'value': 'false'})
        w_res3 = self.client.get('/api/users/wallet/')
        self.assertFalse(w_res3.data['bank_info']['token_deposit_master_enabled'])
        self.assertFalse(w_res3.data['bank_info']['deposit_enabled'])
        self.assertFalse(w_res3.data['crypto_info']['enabled'])

        # Order creation should be rejected with 400
        order_res = self.client.post('/api/users/wallet/deposit/', {'amount_vnd': 50000}, format='json')
        self.assertEqual(order_res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('tạm bảo trì', order_res.data['detail'])

        # 4. Turn master back on, but disable crypto_deposit_enabled = 'false'
        SystemSetting.objects.update_or_create(key='token_deposit_master_enabled', defaults={'value': 'true'})
        SystemSetting.objects.update_or_create(key='crypto_deposit_enabled', defaults={'value': 'false'})
        w_res4 = self.client.get('/api/users/wallet/')
        self.assertTrue(w_res4.data['bank_info']['token_deposit_master_enabled'])
        self.assertTrue(w_res4.data['bank_info']['deposit_enabled'])
        self.assertFalse(w_res4.data['crypto_info']['enabled'])

        # Crypto deposit rejected
        crypto_order = self.client.post('/api/users/wallet/deposit/', {
            'payment_method': 'crypto',
            'txid': '0x1234567890abcdef',
            'amount_crypto': '10',
        }, format='json')
        self.assertEqual(crypto_order.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Crypto hiện đang tạm bảo trì', crypto_order.data['detail'])





