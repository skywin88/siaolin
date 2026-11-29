import getpass
import os
from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.models import User
from django.utils import timezone
from core.models import UserProfile


class Command(BaseCommand):
    help = 'Tạo hoặc đặt lại mật khẩu cho tài khoản Quản Trị Viên (Admin)'

    def add_arguments(self, parser):
        parser.add_argument('--username', type=str, default='admin', help='Tên tài khoản admin (mặc định: admin)')
        parser.add_argument('--password', type=str, default='', help='Mật khẩu mới (bắt buộc qua --password, env ADMIN_RESET_PASSWORD hoặc nhập tương tác)')
        parser.add_argument('--email', type=str, default='admin@meophim.vip', help='Email admin')

    def handle(self, *args, **options):
        username = (options['username'] or '').strip()
        password = (options['password'] or os.environ.get('ADMIN_RESET_PASSWORD') or '').strip()
        email = (options['email'] or '').strip()

        if not password:
            try:
                password = getpass.getpass('Nhập mật khẩu mới cho Admin (>= 10 ký tự): ').strip()
            except (EOFError, OSError):
                password = ''

        if not password or len(password) < 10:
            raise CommandError('Vui lòng cung cấp mật khẩu mạnh (>= 10 ký tự) qua --password, ADMIN_RESET_PASSWORD hoặc nhập tương tác.')

        user = User.objects.filter(username__iexact=username).first()
        if not user:
            user = User.objects.create(
                username=username,
                email=email,
                first_name='Super Admin',
                is_active=True,
                is_staff=True,
                is_superuser=True,
            )
            self.stdout.write(self.style.SUCCESS(f"Da tao moi tai khoan Admin '{username}'!"))
        else:
            user.is_active = True
            user.is_staff = True
            user.is_superuser = True
            if email and not user.email:
                user.email = email

        user.set_password(password)
        user.save()

        UserProfile.objects.update_or_create(
            user=user,
            defaults={
                'role': 'superadmin',
                'tier': 'vip',
                'is_banned': False,
                'ban_reason': '',
                'session_revoked_at': timezone.now(),
            }
        )
        cache.delete(f"revoked_user_{user.id}")
        cache.delete(f"revoked_users:{user.id}")
        cache.delete(f"blacklisted_user_{user.id}")

        self.stdout.write(self.style.SUCCESS("=== DAT LAI MAT KHAU ADMIN THANH CONG ==="))
        self.stdout.write(self.style.SUCCESS(f"Tai khoan: {username}"))
        self.stdout.write(self.style.SUCCESS("Mat khau : [DA CAP NHAT - AN VI LY DO BAO MAT]"))
        self.stdout.write(self.style.SUCCESS("Link Admin: /mralex/admin"))
