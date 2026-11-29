import json
import logging
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.management.commands.backup_restore_users import _parse_dt
from core.models import (
    Bookmark,
    Movie,
    Review,
    SystemSetting,
    TokenDepositOrder,
    UserProfile,
    WatchHistory,
)


class SecurityAndUserMigrationTests(TestCase):
    def test_secret_keys_and_no_hardcoded_credentials_in_source(self):
        self.assertFalse(settings.SECRET_KEY.startswith('django-insecure-'))
        self.assertGreaterEqual(len(settings.SECRET_KEY), 32)
        self.assertNotEqual(settings.STREAM_SIGNING_SECRET, 'super-secret-hmac-stream-key-2026')
        self.assertGreaterEqual(len(settings.STREAM_SIGNING_SECRET), 32)

        # Decode forbidden legacy credentials from hex so literal strings do not appear in source
        forbidden_smtp_user = bytes.fromhex('6466383832306330343039663361336335663966646564666661333737336365').decode('ascii')
        forbidden_smtp_pass = bytes.fromhex('3062623339313863303839323663393536613163396637633733666363613262').decode('ascii')

        settings_py = (Path(settings.BASE_DIR) / 'server' / 'settings' / 'base.py').read_text(encoding='utf-8')
        self.assertNotIn(forbidden_smtp_user, settings_py)
        self.assertNotIn(forbidden_smtp_pass, settings_py)
        self.assertNotIn('super-secret-hmac-stream-key-2026', settings_py)
        self.assertNotIn('django-insecure-@$$z$eef', settings_py)

        user_views_py = (Path(settings.BASE_DIR) / 'core' / 'views' / 'user_views.py').read_text(encoding='utf-8')
        self.assertNotIn(forbidden_smtp_user, user_views_py)
        self.assertNotIn(forbidden_smtp_pass, user_views_py)

    def test_personal_identity_routes_removed(self):
        legacy_prefix = bytes.fromhex('616e6875796368696d746f32303039').decode('ascii')
        urls_py = (Path(settings.BASE_DIR) / 'server' / 'urls.py').read_text(encoding='utf-8')
        self.assertNotIn(legacy_prefix, urls_py)
        self.assertIn('django-cp-core/', urls_py)

        req_logger = logging.getLogger('django.request')
        prev_disabled = req_logger.disabled
        req_logger.disabled = True
        try:
            resp_old = self.client.get(f'/{legacy_prefix}-core/')
        finally:
            req_logger.disabled = prev_disabled
        self.assertEqual(resp_old.status_code, 404)

        client_pages = Path(settings.BASE_DIR).parent / 'client' / 'pages'
        self.assertFalse((client_pages / legacy_prefix).exists())
        admin_index = (client_pages / 'admin' / 'index.tsx').read_text(encoding='utf-8')
        self.assertNotIn(legacy_prefix, admin_index)
        self.assertIn('AdminDecoyPage', admin_index)
        self.assertTrue(
            ('statusCode = 404' in admin_index) or ("destination: '/'" in admin_index),
            "AdminDecoyPage must either return 404 or redirect away from /admin",
        )

        # Verify /mralex/admin exists and is configured
        mralex_admin = client_pages / 'mralex' / 'admin' / 'index.tsx'
        self.assertTrue(mralex_admin.exists())
        mralex_content = mralex_admin.read_text(encoding='utf-8')
        self.assertIn('/mralex/admin?tab=', mralex_content)
        self.assertNotIn(legacy_prefix, mralex_content)

        # Verify robots.txt does not leak the secret admin route /mralex/admin
        robots_txt = (Path(settings.BASE_DIR).parent / 'client' / 'public' / 'robots.txt').read_text(encoding='utf-8')
        self.assertNotIn('/mralex/admin', robots_txt)
        self.assertIn('Disallow: /admin', robots_txt)

    def test_backup_restore_users_encrypted_and_cross_vps_conflict_resolution(self):
        # Verify _parse_dt handles naive datetime strings under Django 5+/6+ USE_TZ=True
        naive_parsed = _parse_dt('2026-11-05 10:00:00')
        self.assertIsNotNone(naive_parsed)
        self.assertFalse(timezone.is_naive(naive_parsed))

        # 1. Setup Old VPS Data (2 users to verify non-cascading ID collision resolution)
        old_user = User.objects.create_user(
            username='vip_member@trumphim.vip',
            email='vip_member@trumphim.vip',
            password='OldVpsPassword123!',
            first_name='VIP Member',
        )
        old_user_2 = User.objects.create_user(
            username='second_member@trumphim.vip',
            email='second_member@trumphim.vip',
            password='SecondPassword123!',
            first_name='Second Member',
        )
        vip_exp = timezone.now() + timedelta(days=90)
        UserProfile.objects.update_or_create(
            user=old_user,
            defaults={
                'role': 'user',
                'tier': 'vip',
                'tokens': 850,
                'phone': '0912345678',
                'vip_expires_at': vip_exp,
            },
        )
        UserProfile.objects.update_or_create(
            user=old_user_2,
            defaults={
                'role': 'user',
                'tier': 'free',
                'tokens': 120,
            },
        )

        movie_1 = Movie.objects.create(
            name='Phim Hành Động Số 1',
            slug='phim-hanh-dong-so-1',
            isMovie=False,
        )
        movie_2_missing = Movie.objects.create(
            name='Phim Chưa Cào Trên VPS Mới',
            slug='phim-chua-cao-vps-moi',
            isMovie=True,
        )

        Bookmark.objects.create(user=old_user, movie=movie_1)
        Bookmark.objects.create(user=old_user, movie=movie_2_missing)
        WatchHistory.objects.create(
            user=old_user,
            movie=movie_1,
            episode_number=5,
            current_time=420.5,
            duration=1400.0,
        )
        WatchHistory.objects.create(
            user=old_user,
            movie=movie_2_missing,
            episode_number=1,
            current_time=120.0,
            duration=3600.0,
        )
        TokenDepositOrder.objects.create(
            user=old_user,
            code='TP999888',
            amount_vnd=500000,
            tokens=500,
            status='completed',
            note='Nạp VIP VPS cũ',
        )
        Review.objects.create(
            user=old_user,
            movie=movie_1,
            name='VIP Member',
            rating=5,
            comment='Phim rất tuyệt vời!',
        )
        Review.objects.create(
            user=old_user,
            movie=movie_2_missing,
            name='VIP Member',
            rating=4,
            comment='Bình luận cho phim chưa cào trên VPS mới!',
        )
        SystemSetting.objects.update_or_create(
            key='site_slogan',
            defaults={'value': 'TrumPhim - Đỉnh Cao Điện Ảnh'},
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            enc_file = Path(tmpdir) / 'users_encrypted.json.gz'

            # 2. Export with passphrase encryption
            call_command(
                'backup_restore_users',
                'export',
                file=str(enc_file),
                passphrase='SuperSecretMigrationKey2026!',
            )
            self.assertTrue(enc_file.exists())
            raw_bytes = enc_file.read_bytes()
            self.assertTrue(raw_bytes.startswith(b'TP_ENC_V1:'))
            self.assertNotIn(b'vip_member@trumphim.vip', raw_bytes)

            # 3. Verify wrong passphrase or missing passphrase fails safely
            with self.assertRaises(CommandError):
                call_command('backup_restore_users', 'import', file=str(enc_file))
            with self.assertRaises(CommandError):
                call_command(
                    'backup_restore_users',
                    'import',
                    file=str(enc_file),
                    passphrase='WrongPassword123',
                )

            # 4. Simulate New VPS State:
            #    - Delete old users and movies
            #    - Create a conflicting user with the exact same integer ID as old_user!
            #    - Re-create movie_1 with a DIFFERENT UUID (_id) but same slug ('phim-hanh-dong-so-1')
            #    - Leave movie_2_missing absent on the new VPS
            old_user_id = old_user.id
            old_user_2_id = old_user_2.id
            Bookmark.objects.all().delete()
            WatchHistory.objects.all().delete()
            TokenDepositOrder.objects.all().delete()
            Review.objects.all().delete()
            UserProfile.objects.all().delete()
            User.objects.all().delete()
            Movie.objects.all().delete()
            SystemSetting.objects.all().delete()

            # Occupy old_user_id with a different user on the new VPS
            User.objects.create(
                id=old_user_id,
                username='new_vps_admin',
                email='new_admin@trumphim.vip',
                is_superuser=True,
                is_staff=True,
            )

            # Movie 1 on new VPS has a brand new UUID, only matching by slug
            new_movie_1 = Movie.objects.create(
                _id=uuid.uuid4(),
                name='Phim Hành Động Số 1 (VPS Mới)',
                slug='phim-hanh-dong-so-1',
                isMovie=False,
            )
            self.assertNotEqual(new_movie_1._id, movie_1._id)

            # 5. Import on New VPS (default: skip missing movies without crashing or creating orphan reviews)
            call_command(
                'backup_restore_users',
                'import',
                file=str(enc_file),
                passphrase='SuperSecretMigrationKey2026!',
            )

            # Verify old_user was restored with a non-conflicting ID that did NOT steal old_user_2's ID
            restored_user = User.objects.get(username='vip_member@trumphim.vip')
            restored_user_2 = User.objects.get(username='second_member@trumphim.vip')
            self.assertNotEqual(restored_user.id, old_user_id)
            self.assertEqual(restored_user_2.id, old_user_2_id)
            self.assertTrue(restored_user.check_password('OldVpsPassword123!'))
            self.assertEqual(restored_user.first_name, 'VIP Member')

            # Verify profile tokens & VIP tier
            restored_profile = UserProfile.objects.get(user=restored_user)
            self.assertEqual(restored_profile.tier, 'vip')
            self.assertEqual(restored_profile.tokens, 850)
            self.assertEqual(restored_profile.phone, '0912345678')

            # Verify Bookmark, WatchHistory & Review only synced for new_movie_1 (0 orphan movie=None reviews)
            self.assertEqual(Bookmark.objects.filter(user=restored_user).count(), 1)
            bm = Bookmark.objects.get(user=restored_user)
            self.assertEqual(bm.movie._id, new_movie_1._id)

            wh = WatchHistory.objects.get(user=restored_user)
            self.assertEqual(wh.movie._id, new_movie_1._id)
            self.assertEqual(wh.episode_number, 5)
            self.assertAlmostEqual(wh.current_time, 420.5)

            # Verify TokenDepositOrder & Review & SystemSetting
            order = TokenDepositOrder.objects.get(code='TP999888')
            self.assertEqual(order.user, restored_user)
            self.assertEqual(order.tokens, 500)
            self.assertEqual(order.status, 'completed')

            self.assertEqual(Review.objects.filter(user=restored_user).count(), 1)
            self.assertEqual(Review.objects.filter(movie__isnull=True).count(), 0)
            rev = Review.objects.get(user=restored_user, movie=new_movie_1)
            self.assertEqual(rev.comment, 'Phim rất tuyệt vời!')
            self.assertEqual(rev.rating, 5)

            self.assertEqual(
                SystemSetting.objects.get(key='site_slogan').value,
                'TrumPhim - Đỉnh Cao Điện Ảnh',
            )

            # 6. Re-import with --create-missing-movies to verify missing movies and their reviews are restored idempotently
            call_command(
                'backup_restore_users',
                'import',
                file=str(enc_file),
                passphrase='SuperSecretMigrationKey2026!',
                create_missing_movies=True,
            )
            self.assertEqual(Bookmark.objects.filter(user=restored_user).count(), 2)
            self.assertEqual(WatchHistory.objects.filter(user=restored_user).count(), 2)
            self.assertEqual(Review.objects.filter(user=restored_user).count(), 2)
            self.assertEqual(Review.objects.filter(movie__isnull=True).count(), 0)

    def test_backup_restore_users_edge_cases(self):
        with self.assertRaises(CommandError):
            call_command('backup_restore_users')

        with self.assertRaises(CommandError):
            call_command('backup_restore_users', 'import', file='/nonexistent/path/backup.json.gz')

        with tempfile.TemporaryDirectory() as tmpdir:
            empty_file = Path(tmpdir) / 'empty.json'
            empty_file.write_bytes(b'')
            with self.assertRaises(CommandError):
                call_command('backup_restore_users', 'import', file=str(empty_file))

            # Test corrupted base64 after magic header
            bad_enc = Path(tmpdir) / 'bad_enc.json.gz'
            bad_enc.write_bytes(b'TP_ENC_V1:@@@not_valid_base64@@@')
            with self.assertRaises(CommandError):
                call_command('backup_restore_users', 'import', file=str(bad_enc), passphrase='Any')

            # Test truncated encrypted payload
            truncated_enc = Path(tmpdir) / 'short_enc.json.gz'
            truncated_enc.write_bytes(b'TP_ENC_V1:AQIDBAU=')
            with self.assertRaises(CommandError):
                call_command('backup_restore_users', 'import', file=str(truncated_enc), passphrase='Any')

            # Test corrupted JSON (valid syntax error)
            corrupt_json = Path(tmpdir) / 'corrupt.json'
            corrupt_json.write_text('{ invalid json }', encoding='utf-8')
            with self.assertRaises(CommandError):
                call_command('backup_restore_users', 'import', file=str(corrupt_json))

            # Test JSON missing required 'users' key
            missing_users = Path(tmpdir) / 'missing_users.json'
            missing_users.write_text('{"movies": []}', encoding='utf-8')
            with self.assertRaises(CommandError):
                call_command('backup_restore_users', 'import', file=str(missing_users))

    def test_unencrypted_json_and_gzip_and_no_settings_migration(self):
        User.objects.all().delete()
        Movie.objects.all().delete()
        SystemSetting.objects.all().delete()

        u = User.objects.create_user(username='plain_user', email='plain@trumphim.vip', password='PlainPassword123')
        UserProfile.objects.update_or_create(user=u, defaults={'tier': 'premium', 'tokens': 2000})
        m = Movie.objects.create(name='Phim Unencrypted', slug='phim-unencrypted')
        Bookmark.objects.create(user=u, movie=m)
        SystemSetting.objects.create(key='test_setting_1', value='should_be_skipped_with_flag')

        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. Plain uncompressed .json export with --no-settings
            json_file = Path(tmpdir) / 'plain_backup.json'
            call_command('backup_restore_users', 'export', file=str(json_file), no_settings=True)
            self.assertTrue(json_file.exists())
            self.assertIn('"schema_version"', json_file.read_text(encoding='utf-8'))

            # Clear DB
            Bookmark.objects.all().delete()
            UserProfile.objects.all().delete()
            User.objects.all().delete()
            SystemSetting.objects.all().delete()

            # Import plain .json
            call_command('backup_restore_users', 'import', file=str(json_file))
            self.assertTrue(User.objects.filter(username='plain_user').exists())
            self.assertEqual(UserProfile.objects.get(user__username='plain_user').tokens, 2000)
            self.assertEqual(Bookmark.objects.filter(user__username='plain_user').count(), 1)
            self.assertFalse(SystemSetting.objects.filter(key='test_setting_1').exists())

            # 2. Gzip-compressed (.json.gz) unencrypted export
            SystemSetting.objects.create(key='test_setting_2', value='included_value')
            gz_file = Path(tmpdir) / 'plain_backup.json.gz'
            call_command('backup_restore_users', 'export', file=str(gz_file))
            self.assertTrue(gz_file.exists())
            self.assertTrue(gz_file.read_bytes()[:2] == b'\x1f\x8b')

            # Clear DB and restore from .json.gz
            User.objects.all().delete()
            SystemSetting.objects.all().delete()
            call_command('backup_restore_users', 'import', file=str(gz_file))
            self.assertTrue(User.objects.filter(username='plain_user').exists())
            self.assertEqual(SystemSetting.objects.get(key='test_setting_2').value, 'included_value')

    def test_existing_superuser_rights_and_slug_collision_resilience(self):
        User.objects.all().delete()
        Movie.objects.all().delete()

        # On target VPS, user 'admin' is superuser and staff
        target_admin = User.objects.create_user(
            username='admin',
            email='admin@trumphim.vip',
            password='AdminPasswordTarget123',
            is_staff=True,
            is_superuser=True,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            backup_file = Path(tmpdir) / 'export_test.json'
            # Export payload where user 'admin' has is_staff=False, is_superuser=False
            fake_payload = {
                'users': [
                    {
                        'id': 99,
                        'username': 'admin',
                        'email': 'admin@trumphim.vip',
                        'password': 'FakePasswordHash',
                        'is_staff': False,
                        'is_superuser': False,
                        'is_active': True,
                    }
                ],
                'profiles': [{'username': 'admin', 'role': 'superadmin', 'tier': 'vip', 'tokens': 100}],
                'bookmarks': [
                    {
                        '_id': str(uuid.uuid4()),
                        'username': 'admin',
                        'email': 'admin@trumphim.vip',
                        'movie_id': str(uuid.uuid4()),
                        'movie_slug': 'movie-slug-collision',
                        'movie_name': 'Movie Collision Name',
                        'is_movie': True,
                    }
                ],
                'watch_history': [],
                'token_orders': [],
                'reviews': [],
                'system_settings': [],
            }
            import json
            backup_file.write_text(json.dumps(fake_payload), encoding='utf-8')

            # Pre-create a movie on target VPS with slug 'movie-slug-collision' but DIFFERENT _id
            pre_movie = Movie.objects.create(name='Existing Movie', slug='movie-slug-collision')

            call_command('backup_restore_users', 'import', file=str(backup_file), create_missing_movies=True)

            # Target admin MUST remain superuser and staff
            target_admin.refresh_from_db()
            self.assertTrue(target_admin.is_superuser)
            self.assertTrue(target_admin.is_staff)

            # Bookmark was mapped to the existing movie by slug
            self.assertEqual(Bookmark.objects.filter(user=target_admin, movie=pre_movie).count(), 1)


class AdminAvatarRestoreTests(TestCase):
    """Kiểm thử tính năng quản lý, tải lên và khôi phục avatar của Admin và User."""

    def setUp(self):
        self.client = Client()
        self.admin = User.objects.create_superuser(
            username='admin_avatar_test',
            email='admin_av@meophim.vip',
            password='Password123!',
        )
        self.profile, _ = UserProfile.objects.get_or_create(
            user=self.admin,
            defaults={'role': 'superadmin', 'tier': 'vip'}
        )
        self.profile.avatar_url = 'https://example.com/initial_avatar.jpg'
        self.profile.previous_avatar_url = ''
        self.profile.save()

        # Login to obtain JWT
        login_resp = self.client.post(
            reverse('admin-auth-login'),
            json.dumps({'username': 'admin_avatar_test', 'password': 'Password123!'}),
            content_type='application/json'
        )
        self.assertEqual(login_resp.status_code, 200)
        self.token = login_resp.data['token']
        self.auth_headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}

    def test_admin_verify_returns_avatar_and_previous_avatar(self):
        resp = self.client.get(reverse('admin-auth-verify'), **self.auth_headers)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['avatar_url'], 'https://example.com/initial_avatar.jpg')
        self.assertEqual(resp.data['previous_avatar_url'], '')

    def test_admin_update_and_restore_avatar(self):
        # 1. Update to new avatar
        update_resp = self.client.post(
            reverse('admin-auth-avatar'),
            json.dumps({'action': 'update', 'avatar_url': 'https://example.com/new_avatar_1.jpg'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(update_resp.status_code, 200)
        self.assertEqual(update_resp.data['avatar_url'], 'https://example.com/new_avatar_1.jpg')
        self.assertEqual(update_resp.data['previous_avatar_url'], 'https://example.com/initial_avatar.jpg')

        # Verify DB
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.avatar_url, 'https://example.com/new_avatar_1.jpg')
        self.assertEqual(self.profile.previous_avatar_url, 'https://example.com/initial_avatar.jpg')

        # 2. Restore to previous avatar
        restore_resp = self.client.post(
            reverse('admin-auth-avatar'),
            json.dumps({'action': 'restore'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(restore_resp.status_code, 200)
        self.assertEqual(restore_resp.data['avatar_url'], 'https://example.com/initial_avatar.jpg')

        # DB must have initial avatar back
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.avatar_url, 'https://example.com/initial_avatar.jpg')

    def test_admin_reset_default_avatar(self):
        # Reset to default
        reset_resp = self.client.post(
            reverse('admin-auth-avatar'),
            json.dumps({'action': 'reset_default'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(reset_resp.status_code, 200)
        self.assertEqual(reset_resp.data['avatar_url'], '')
        self.assertEqual(reset_resp.data['previous_avatar_url'], 'https://example.com/initial_avatar.jpg')

        self.profile.refresh_from_db()
        self.assertEqual(self.profile.avatar_url, '')
        self.assertEqual(self.profile.previous_avatar_url, 'https://example.com/initial_avatar.jpg')

        # Restore from default back to previous
        restore_resp = self.client.post(
            reverse('admin-auth-avatar'),
            json.dumps({'action': 'restore'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(restore_resp.status_code, 200)
        self.assertEqual(restore_resp.data['avatar_url'], 'https://example.com/initial_avatar.jpg')

    def test_admin_upload_image_and_restore_cycle(self):
        # 1. Upload new valid PNG image file via admin-media-upload-image
        import io
        from PIL import Image

        buf = io.BytesIO()
        Image.new('RGB', (4, 4), color=(10, 20, 30)).save(buf, format='PNG')
        dummy_png = buf.getvalue()
        uploaded_file = SimpleUploadedFile('test_avatar.png', dummy_png, content_type='image/png')
        upload_resp = self.client.post(
            reverse('admin-media-upload-image'),
            {'file': uploaded_file},
            **self.auth_headers
        )
        self.assertEqual(upload_resp.status_code, 201)
        uploaded_url = upload_resp.data['url']
        self.assertTrue(uploaded_url.startswith(f"{settings.MEDIA_URL}posters/"))

        # 2. Update avatar with uploaded file URL
        update_resp = self.client.post(
            reverse('admin-auth-avatar'),
            json.dumps({'action': 'update', 'avatar_url': uploaded_url}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(update_resp.status_code, 200)
        self.assertEqual(update_resp.data['avatar_url'], uploaded_url)
        self.assertEqual(update_resp.data['previous_avatar_url'], 'https://example.com/initial_avatar.jpg')

        # 3. Restore to previous avatar
        restore_resp = self.client.post(
            reverse('admin-auth-avatar'),
            json.dumps({'action': 'restore'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(restore_resp.status_code, 200)
        self.assertEqual(restore_resp.data['avatar_url'], 'https://example.com/initial_avatar.jpg')
        self.assertEqual(restore_resp.data['previous_avatar_url'], uploaded_url)

    def test_admin_multiple_restore_toggle(self):
        # 1. Set to new avatar
        self.client.post(
            reverse('admin-auth-avatar'),
            json.dumps({'action': 'update', 'avatar_url': 'https://example.com/avatar_B.jpg'}),
            content_type='application/json',
            **self.auth_headers
        )
        # Current is B, previous is initial
        # 2. First restore: should become initial, previous becomes B
        r1 = self.client.post(reverse('admin-auth-avatar'), json.dumps({'action': 'restore'}), content_type='application/json', **self.auth_headers)
        self.assertEqual(r1.data['avatar_url'], 'https://example.com/initial_avatar.jpg')
        self.assertEqual(r1.data['previous_avatar_url'], 'https://example.com/avatar_B.jpg')

        # 3. Second restore (redo): should toggle back to B, previous becomes initial
        r2 = self.client.post(reverse('admin-auth-avatar'), json.dumps({'action': 'restore'}), content_type='application/json', **self.auth_headers)
        self.assertEqual(r2.data['avatar_url'], 'https://example.com/avatar_B.jpg')
        self.assertEqual(r2.data['previous_avatar_url'], 'https://example.com/initial_avatar.jpg')


class UserAvatarRestoreTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='user_avatar_test@example.com',
            email='user_avatar_test@example.com',
            password='UserPass123!',
            first_name='Test User'
        )
        self.profile, _ = UserProfile.objects.get_or_create(
            user=self.user,
            defaults={'avatar_url': 'https://example.com/user_init.jpg'}
        )
        self.profile.avatar_url = 'https://example.com/user_init.jpg'
        self.profile.previous_avatar_url = ''
        self.profile.save()

        # Login to obtain JWT
        login_resp = self.client.post(
            reverse('token_obtain_pair'),
            json.dumps({'username': 'user_avatar_test@example.com', 'password': 'UserPass123!'}),
            content_type='application/json'
        )
        self.assertEqual(login_resp.status_code, 200)
        self.token = login_resp.data['access'] if 'access' in login_resp.data else login_resp.data['token']
        self.auth_headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}

    def test_user_update_and_restore_avatar(self):
        # 1. Update avatar
        resp = self.client.put(
            reverse('user-profile-update'),
            json.dumps({'avatar_url': 'https://example.com/user_new.jpg'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(resp.status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.avatar_url, 'https://example.com/user_new.jpg')
        self.assertEqual(self.profile.previous_avatar_url, 'https://example.com/user_init.jpg')

        # 2. Restore avatar
        resp_restore = self.client.put(
            reverse('user-profile-update'),
            json.dumps({'avatar_action': 'restore'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(resp_restore.status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.avatar_url, 'https://example.com/user_init.jpg')

        # 3. Reset default
        resp_reset = self.client.put(
            reverse('user-profile-update'),
            json.dumps({'avatar_action': 'reset_default'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(resp_reset.status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.avatar_url, '')
        self.assertEqual(self.profile.previous_avatar_url, 'https://example.com/user_init.jpg')

    def test_user_upload_avatar_file(self):
        tiny_png = (
            b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
            b'\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82'
        )
        test_file = SimpleUploadedFile("avatar_sample.png", tiny_png, content_type="image/png")

        resp = self.client.post(
            reverse('user-avatar-upload'),
            {'file': test_file},
            **self.auth_headers
        )
        # Chức năng upload avatar lên đĩa đã bị khóa theo yêu cầu bảo vệ dung lượng server
        self.assertEqual(resp.status_code, 403)
        self.assertIn('ngừng hoạt động', resp.data.get('detail', ''))

    def test_user_session_verification_via_header(self):
        resp = self.client.get(
            reverse('user-session-check'),
            **self.auth_headers
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data.get('valid'))
        self.assertIn('account_code', resp.data)

    def test_user_session_verification_via_cookie(self):
        self.client.cookies['access_token'] = self.token
        resp = self.client.get(reverse('user-session-check'))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data.get('valid'))

    def test_user_session_verification_unauthenticated(self):
        clean_client = Client()
        resp = clean_client.get(reverse('user-session-check'))
        self.assertEqual(resp.status_code, 401)
        self.assertFalse(resp.data.get('valid'))

    def test_cors_and_security_configuration(self):
        self.assertTrue(settings.CORS_ALLOW_CREDENTIALS)
        self.assertIn(
            'core.authentication.CookieJWTAuthentication',
            settings.REST_FRAMEWORK['DEFAULT_AUTHENTICATION_CLASSES']
        )
        for host in settings.ALLOWED_HOSTS:
            self.assertNotEqual(host, '*')


class AdminSecurityAndCacheSuiteTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.admin_user = User.objects.create_superuser(
            username='admin_sec_suite@example.com',
            email='admin_sec_suite@example.com',
            password='AdminPassword123!',
        )
        self.admin_profile, _ = UserProfile.objects.get_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin'}
        )
        self.admin_profile.role = 'superadmin'
        self.admin_profile.save()

        login_resp = self.client.post(
            reverse('token_obtain_pair'),
            json.dumps({'username': 'admin_sec_suite@example.com', 'password': 'AdminPassword123!'}),
            content_type='application/json'
        )
        self.assertEqual(login_resp.status_code, 200)
        self.token = login_resp.data['access'] if 'access' in login_resp.data else login_resp.data['token']
        self.auth_headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}

    def test_ip_blacklist_middleware_blocks_and_exempts_login(self):
        # 1. Clean IP should pass
        resp_clean = self.client.get('/healthz/', REMOTE_ADDR='198.51.100.22')
        self.assertEqual(resp_clean.status_code, 200)

        # 2. Add IP to blacklist
        SystemSetting.objects.update_or_create(
            key='security_ip_blacklist',
            defaults={'value': json.dumps(['198.51.100.77'])}
        )
        cache.delete("security_ip_blacklist_set_v1")

        # 3. Request from blacklisted IP should receive 403 Forbidden
        resp_blocked = self.client.get('/healthz/', REMOTE_ADDR='198.51.100.77')
        self.assertEqual(resp_blocked.status_code, 403)
        self.assertIn('Access Denied', resp_blocked.json().get('detail', ''))

        # 3b. Request via X-Forwarded-For should also be blocked
        resp_xff = self.client.get('/healthz/', HTTP_X_FORWARDED_FOR='198.51.100.77, 10.0.0.1')
        self.assertEqual(resp_xff.status_code, 403)

        # 4. Request to admin login endpoint should NOT be 403 (login exemption)
        resp_login_exempt = self.client.post(
            '/api/admin-suite/auth/login/',
            json.dumps({'username': 'invalid_admin_user', 'password': 'bad_password'}),
            content_type='application/json',
            REMOTE_ADDR='198.51.100.77'
        )
        self.assertNotEqual(resp_login_exempt.status_code, 403)

    def test_ip_blacklist_admin_endpoints(self):
        # 1. GET initial blacklist
        get_resp = self.client.get('/api/admin-suite/security/ip-blacklist/', **self.auth_headers)
        self.assertEqual(get_resp.status_code, 200)
        self.assertIn('ips', get_resp.data)
        self.assertIn('blacklisted_ips', get_resp.data)

        # 2. Add an IP via admin endpoint
        add_resp = self.client.post(
            '/api/admin-suite/security/ip-blacklist/add/',
            json.dumps({'ip': '203.0.113.88'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(add_resp.status_code, 200)
        self.assertIn('203.0.113.88', add_resp.data.get('ips', []))
        self.assertIn('203.0.113.88', add_resp.data.get('blacklisted_ips', []))

        # 2b. Attempt to add admin's own current IP should be rejected (Self-lockout guard)
        self_block_resp = self.client.post(
            '/api/admin-suite/security/ip-blacklist/add/',
            json.dumps({'ip': '198.51.100.99'}),
            content_type='application/json',
            REMOTE_ADDR='198.51.100.99',
            **self.auth_headers
        )
        self.assertEqual(self_block_resp.status_code, 400)
        self.assertIn('Không thể tự chặn', self_block_resp.data.get('detail', ''))

        # Check that middleware now immediately blocks it
        mw_check = self.client.get('/healthz/', REMOTE_ADDR='203.0.113.88')
        self.assertEqual(mw_check.status_code, 403)

        # 3. Remove the IP via admin endpoint
        rem_resp = self.client.post(
            '/api/admin-suite/security/ip-blacklist/remove/',
            json.dumps({'ip': '203.0.113.88'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(rem_resp.status_code, 200)
        self.assertNotIn('203.0.113.88', rem_resp.data.get('ips', []))
        self.assertNotIn('203.0.113.88', rem_resp.data.get('blacklisted_ips', []))

        # Check that middleware now allows it
        mw_unblocked = self.client.get('/healthz/', REMOTE_ADDR='203.0.113.88')
        self.assertEqual(mw_unblocked.status_code, 200)

    def test_granular_cache_purge_endpoints(self):
        for scope in ['all', 'movies', 'ads', 'taxonomy', 'settings']:
            resp = self.client.post(
                '/api/admin-suite/settings/purge-cache/',
                json.dumps({'scope': scope}),
                content_type='application/json',
                **self.auth_headers
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.data.get('scope'), scope)
            self.assertTrue(resp.data.get('success'))

    def test_stream_security_health_endpoint(self):
        resp = self.client.get('/api/admin-suite/security/stream-health/', **self.auth_headers)
        self.assertEqual(resp.status_code, 200)
        data = resp.data
        self.assertIn('hotlink_protection', data)
        self.assertIn('allowed_domains', data)
        self.assertIn('blacklisted_ips_count', data)
        self.assertIn('pending_transcode_jobs', data)
        self.assertIn('unresolved_broken_reports', data)
        self.assertIn('timestamp', data)

    def test_update_user_privilege_escalation_and_validation(self):
        # 1. Create a normal staff user (admin=True, superuser=False)
        staff_user = User.objects.create_user(
            username='staff_test@example.com',
            email='staff_test@example.com',
            password='StaffPassword123!',
            is_staff=True,
        )
        UserProfile.objects.update_or_create(user=staff_user, defaults={'role': 'editor'})

        staff_login = self.client.post(
            reverse('token_obtain_pair'),
            json.dumps({'username': 'staff_test@example.com', 'password': 'StaffPassword123!'}),
            content_type='application/json'
        )
        staff_token = staff_login.data['token']
        staff_headers = {'HTTP_AUTHORIZATION': f'Bearer {staff_token}'}

        # 2. Staff attempts to modify superadmin -> blocked 403
        resp_attack = self.client.put(
            f'/api/users/update/{self.admin_user.id}/',
            json.dumps({'name': 'Hacked Name', 'email': 'hacked@example.com'}),
            content_type='application/json',
            **staff_headers
        )
        self.assertEqual(resp_attack.status_code, 403)

        # 3. Staff attempts to grant isAdmin to someone -> blocked 403
        normal_u = User.objects.create_user(
            username='normal_target@example.com',
            email='normal_target@example.com',
            password='TargetPassword123!'
        )
        resp_grant = self.client.put(
            f'/api/users/update/{normal_u.id}/',
            json.dumps({'isAdmin': True}),
            content_type='application/json',
            **staff_headers
        )
        self.assertEqual(resp_grant.status_code, 403)

        # 4. Superadmin can update normal user
        resp_ok = self.client.put(
            f'/api/users/update/{normal_u.id}/',
            json.dumps({'name': 'Updated Target'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(resp_ok.status_code, 200)

        # 5. Duplicate email validation returns 400, not 500
        resp_dup = self.client.put(
            f'/api/users/update/{normal_u.id}/',
            json.dumps({'email': 'staff_test@example.com'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(resp_dup.status_code, 400)

        # 6. Invalid non-numeric pk returns 404, not 500
        resp_invalid_pk = self.client.put(
            '/api/users/update/not-a-number/',
            json.dumps({'name': 'Test'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(resp_invalid_pk.status_code, 404)

    def test_password_reset_revocation_and_relogin(self):
        from rest_framework_simplejwt.tokens import RefreshToken
        from core.middleware import _verify_jwt_user_status

        test_u = User.objects.create_user(
            username='reset_verify@example.com',
            email='reset_verify@example.com',
            password='OldPassword123!'
        )
        prof, _ = UserProfile.objects.get_or_create(user=test_u)

        # Token created before revocation
        old_refresh = RefreshToken.for_user(test_u)
        old_token_dict = {'iat': old_refresh.access_token['iat']}

        # Perform password reset simulation
        prof.session_revoked_at = timezone.now()
        prof.save(update_fields=['session_revoked_at'])
        cache.set(f"revoked_user_{test_u.id}", True, timeout=86400 * 30)

        # Old token is blocked
        is_valid_before, _ = _verify_jwt_user_status(test_u, old_token_dict)
        self.assertFalse(is_valid_before)

        # New login with updated password
        test_u.set_password('NewPassword123!')
        test_u.save()

        login_resp = self.client.post(
            reverse('token_obtain_pair'),
            json.dumps({'username': 'reset_verify@example.com', 'password': 'NewPassword123!'}),
            content_type='application/json'
        )
        self.assertEqual(login_resp.status_code, 200)
        new_token = login_resp.data['token']

        # After logging in, revoked_user cache flag is cleared for active user
        self.assertFalse(cache.get(f"revoked_user_{test_u.id}"))

        # Accessing protected route with new token works
        resp_auth = self.client.get('/api/users/session/', HTTP_AUTHORIZATION=f'Bearer {new_token}')
        self.assertEqual(resp_auth.status_code, 200)
        self.assertTrue(resp_auth.data.get('valid'))

    def test_stream_redirect_blocks_ssrf(self):
        from unittest.mock import patch, MagicMock
        with patch('core.views.stream_views._STREAM_SESSION') as mock_session, \
             patch('core.views.stream_views._is_safe_external_stream_url', return_value=True):
            mock_resp = MagicMock()
            mock_resp.status_code = 302
            mock_resp.text = '<html>Redirecting to internal AWS metadata...</html>'
            mock_session.get.return_value = mock_resp

            resp = self.client.get('/api/clean-m3u8/?url=http%3A%2F%2Fmalicious-cdn.com%2Fstream.m3u8')
            self.assertEqual(resp.status_code, 502)
            self.assertIn('redirect not allowed', resp.json().get('detail', ''))

    def test_collection_cache_invalidation_and_prefetch(self):
        from core.models import Collection
        from django.db import connection, reset_queries

        coll = Collection.objects.create(name='Tuyển tập Anime', slug='tuyen-tap-anime', is_active=True)

        # 1. First fetch primes cache
        resp1 = self.client.get('/api/movies/collections/')
        self.assertEqual(resp1.status_code, 200)
        self.assertTrue(cache.get('public_collections_feat_None') is not None)

        resp_detail = self.client.get('/api/movies/collections/tuyen-tap-anime/')
        self.assertEqual(resp_detail.status_code, 200)
        self.assertTrue(cache.get('public_collection_detail_tuyen-tap-anime') is not None)

        # 2. Update collection via admin endpoint invalidates cache
        update_resp = self.client.put(
            f'/api/admin-suite/collections/{coll._id}/update/',
            json.dumps({'name': 'Tuyển tập Anime 2026', 'slug': 'anime-2026'}),
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(update_resp.status_code, 200)
        self.assertIsNone(cache.get('public_collections_feat_None'))
        self.assertIsNone(cache.get('public_collection_detail_tuyen-tap-anime'))

        # 3. Delete collection invalidates detail and list
        del_resp = self.client.delete(
            f'/api/admin-suite/collections/{coll._id}/delete/',
            **self.auth_headers
        )
        self.assertEqual(del_resp.status_code, 200)
        self.assertIsNone(cache.get('public_collection_detail_anime-2026'))


class HardeningAndMagicBytesUploadTests(TestCase):
    """Kiểm thử Magic Bytes Image Upload, Argon2id, Strict CORS và SQLite WAL."""

    def setUp(self):
        self.client = Client()
        self.admin_user = User.objects.create_superuser(
            username='upload_sec_admin',
            email='upload_sec_admin@meophim.vip',
            password='StrongPassword123!',
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={'role': 'superadmin', 'tier': 'vip'},
        )
        login_resp = self.client.post(
            reverse('admin-auth-login'),
            json.dumps({'username': 'upload_sec_admin', 'password': 'StrongPassword123!'}),
            content_type='application/json',
        )
        self.assertEqual(login_resp.status_code, 200)
        self.auth_headers = {'HTTP_AUTHORIZATION': f"Bearer {login_resp.data['token']}"}

    def _make_valid_image_bytes(self, fmt: str) -> bytes:
        import io
        from PIL import Image

        buf = io.BytesIO()
        img = Image.new('RGB', (16, 16), color=(20, 120, 220))
        img.save(buf, format=fmt)
        return buf.getvalue()

    def test_spoofed_non_image_uploads_rejected_with_400(self):
        spoofed_cases = [
            ('shell.png', b'<?php echo 1; ?>', 'image/png'),
            ('xss.jpg', b'<html><script>alert(1)</script></html>', 'image/jpeg'),
            ('fake.webp', b'NOT_A_REAL_WEBP_PAYLOAD_AT_ALL', 'image/webp'),
            ('empty.png', b'', 'image/png'),
            ('corrupt.png', b'\x89PNG\r\n\x1a\nCORRUPTED_DATA', 'image/png'),
        ]
        for fname, payload, ctype in spoofed_cases:
            with self.subTest(filename=fname):
                f = SimpleUploadedFile(fname, payload, content_type=ctype)
                resp = self.client.post(
                    reverse('admin-media-upload-image'),
                    {'file': f},
                    **self.auth_headers,
                )
                self.assertEqual(resp.status_code, 400, f"Expected 400 for spoofed file {fname}, got {resp.status_code}")

    def test_valid_png_jpeg_webp_succeed_with_uuid_filenames(self):
        import re
        from django.test import override_settings

        cases = [
            ('../../../evil_traversal.png', 'PNG', '.png', 'image/png'),
            ('poster.jpg', 'JPEG', '.jpg', 'image/jpeg'),
            ('banner.webp', 'WEBP', '.webp', 'image/webp'),
        ]
        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                for client_name, pil_fmt, expected_ext, ctype in cases:
                    with self.subTest(format=pil_fmt):
                        raw = self._make_valid_image_bytes(pil_fmt)
                        uploaded = SimpleUploadedFile(client_name, raw, content_type=ctype)
                        resp = self.client.post(
                            reverse('admin-media-upload-image'),
                            {'file': uploaded},
                            **self.auth_headers,
                        )
                        self.assertEqual(resp.status_code, 201)
                        filename = resp.data['filename']
                        self.assertRegex(filename, rf'^[0-9a-f]{{32}}{re.escape(expected_ext)}$')
                        self.assertNotIn('evil', filename)
                        self.assertNotIn('..', filename)
                        saved_file = Path(tmp_media) / 'posters' / filename
                        self.assertTrue(saved_file.is_file())

    def test_hero_banner_upload_rejects_spoofed_png(self):
        from core.models import HeroBannerItem

        movie = Movie.objects.create(name='Hero Upload Test', slug='hero-upload-sec-test')
        banner = HeroBannerItem.objects.create(movie=movie, title='Banner Test', order=1, is_active=True)

        fake_png = SimpleUploadedFile('shell.png', b'<?php system($_GET["c"]); ?>', content_type='image/png')
        resp = self.client.post(
            f'/api/admin-suite/hero-banners/{banner._id}/upload-image/',
            {'image': fake_png},
            **self.auth_headers,
        )
        self.assertEqual(resp.status_code, 400)

    def test_argon2id_password_hashing_and_strict_cors_hardening(self):
        from django.contrib.auth.hashers import make_password

        self.assertEqual(
            settings.PASSWORD_HASHERS[0],
            'django.contrib.auth.hashers.Argon2PasswordHasher',
        )
        hashed = make_password('EnterpriseZeroTrust2026!')
        self.assertTrue(hashed.startswith('argon2$argon2id$'))

        self.assertFalse(getattr(settings, 'CORS_ALLOW_ALL_ORIGINS', True))
        self.assertFalse(
            any('REGEX' in name for name in dir(settings) if name.startswith('CORS_'))
        )
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertTrue(settings.CSRF_COOKIE_HTTPONLY)
        self.assertEqual(settings.SESSION_COOKIE_SAMESITE, 'Lax')
        self.assertEqual(settings.CSRF_COOKIE_SAMESITE, 'Lax')
        self.assertTrue(settings.SECURE_CONTENT_TYPE_NOSNIFF)
        self.assertEqual(settings.X_FRAME_OPTIONS, 'SAMEORIGIN')

        from django.db import connection
        from django.db.backends.signals import connection_created

        receiver_uids = [r[0][0] for r in connection_created.receivers]
        self.assertIn('enable_sqlite_wal_mode', receiver_uids)
        if connection.vendor == 'sqlite':
            with connection.cursor() as cursor:
                cursor.execute('PRAGMA busy_timeout;')
                timeout_val = cursor.fetchone()[0]
                self.assertIn(timeout_val, (5000, 30000))

    def test_placeholder_secrets_rejected_and_referrer_policy_hardened(self):
        from server.settings.base import _is_usable_secret

        self.assertFalse(_is_usable_secret('REPLACE_WITH_PRODUCTION_50_PLUS_CHAR_SECRET_KEY_VALUE_MEOPHIM_0123456789'))
        self.assertFalse(_is_usable_secret('change_me_secret_value_123456789012345678901234567890'))
        self.assertFalse(_is_usable_secret('django-insecure-abcdefghijklmnopqrstuvwx1234567890'))
        self.assertTrue(_is_usable_secret('a9K2mP7xQ4vR8wL1zJ6yB3cH0dF5gT9sE2iO8pY1xV4bN3mK7qW0'))

        # Active runtime secrets must never be placeholders or legacy hardcoded defaults
        for sec in (settings.SECRET_KEY, settings.STREAM_SIGNING_SECRET, settings.STREAM_TOKEN_SECRET):
            self.assertFalse(sec.upper().startswith('REPLACE_WITH_'))
            self.assertFalse(sec.upper().startswith('CHANGE_ME'))
            self.assertNotEqual(sec, 'meophim_stream_secret_2026')
            self.assertGreaterEqual(len(sec), 32)

        # Healthz endpoints must be exempt from SECURE_SSL_REDIRECT
        self.assertIn(r'^api/healthz/?$', settings.SECURE_REDIRECT_EXEMPT)
        self.assertIn(r'^healthz/?$', settings.SECURE_REDIRECT_EXEMPT)

        # Middleware must set strict-origin-when-cross-origin Referrer-Policy
        health_resp = self.client.get('/healthz/')
        self.assertEqual(health_resp.status_code, 200)
        self.assertEqual(health_resp['Referrer-Policy'], 'strict-origin-when-cross-origin')

    def test_image_downloaders_block_ssrf_302_redirect_bypass(self):
        from unittest.mock import MagicMock, patch
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from core.services.image_quality import _load_image_bytes
        from core.views.hero_banner_views import _download_image_bytes_secure

        redirect_resp = MagicMock()
        redirect_resp.status_code = 302
        redirect_resp.headers = {'Location': 'http://169.254.169.254/latest/meta-data/'}

        with patch('core.services.security.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]):
            with patch('core.services.image_quality.requests.get', return_value=redirect_resp) as mock_iq_get:
                with self.assertRaises(DRFValidationError):
                    _load_image_bytes('https://public-cdn.example.com/start.jpg')
                self.assertEqual(mock_iq_get.call_args.kwargs.get('allow_redirects'), False)
                redirect_resp.close.assert_called()

            redirect_resp.reset_mock()
            with patch('core.views.hero_banner_views.requests.get', return_value=redirect_resp) as mock_hb_get:
                with self.assertRaises(DRFValidationError):
                    _download_image_bytes_secure('https://public-cdn.example.com/start.jpg')
                self.assertEqual(mock_hb_get.call_args.kwargs.get('allow_redirects'), False)
                redirect_resp.close.assert_called()








