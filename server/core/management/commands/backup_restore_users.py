"""
Django Management Command: backup_restore_users
Sao lưu (Export) và Phục hồi (Import) an toàn toàn bộ dữ liệu tài khoản người dùng
(User, UserProfile, Bookmark, WatchHistory, TokenDepositOrder, Review, SystemSetting)
khi di chuyển từ VPS cũ sang VPS mới mà không bị lỗi xung đột khóa ngoại hay trùng ID.

Hỗ trợ:
- Nén Gzip tự động (.json.gz)
- Mã hóa xác thực (Authenticated Encryption PBKDF2-HMAC-SHA256 + CTR Keystream + HMAC-SHA256) bằng --passphrase
- Tự động ánh xạ lại User theo username/email và Movie theo UUID hoặc slug

Cách dùng:
    # 1. Xuất dữ liệu người dùng trên VPS cũ (nén + mã hóa mật khẩu):
    python manage.py backup_restore_users export --file backups/users_migration.json.gz --passphrase "MatKhauBaoMatCuaBan"

    # 2. Nhập dữ liệu người dùng trên VPS mới:
    python manage.py backup_restore_users import --file backups/users_migration.json.gz --passphrase "MatKhauBaoMatCuaBan"
"""

import base64
import gzip
import hashlib
import hmac
import json
import os
import secrets
import sys
import uuid
from datetime import datetime, timezone as dt_timezone
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.core.management.color import no_style
from django.db import connection, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.models import (
    Bookmark,
    Movie,
    Review,
    SystemSetting,
    TokenDepositOrder,
    UserProfile,
    WatchHistory,
)

MAGIC_HEADER = b"TP_ENC_V1:"


def _derive_keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    """Dẫn xuất khóa mã hóa (32B) và khóa HMAC (32B) từ passphrase bằng PBKDF2-HMAC-SHA256."""
    dk = hashlib.pbkdf2_hmac(
        'sha256',
        passphrase.encode('utf-8'),
        salt,
        iterations=200_000,
        dklen=64,
    )
    return dk[:32], dk[32:]


def _xor_keystream(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    """Mã hóa/Giải mã dòng bằng SHA-256 Counter Mode (CSPRNG stream)."""
    out = bytearray(len(data))
    block_size = 32
    num_blocks = (len(data) + block_size - 1) // block_size
    for counter in range(num_blocks):
        keystream_block = hashlib.sha256(
            enc_key + nonce + counter.to_bytes(8, 'big')
        ).digest()
        start = counter * block_size
        end = min(start + block_size, len(data))
        for i in range(start, end):
            out[i] = data[i] ^ keystream_block[i - start]
    return bytes(out)


def encrypt_payload(plain_bytes: bytes, passphrase: str) -> bytes:
    """Nén Gzip và mã hóa xác thực (Encrypt-then-MAC) dữ liệu backup."""
    compressed = gzip.compress(plain_bytes, compresslevel=9)
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _derive_keys(passphrase, salt)
    ciphertext = _xor_keystream(compressed, enc_key, nonce)
    mac = hmac.new(mac_key, MAGIC_HEADER + salt + nonce + ciphertext, hashlib.sha256).digest()
    blob = salt + nonce + mac + ciphertext
    return MAGIC_HEADER + base64.b64encode(blob)


def decrypt_payload(raw_bytes: bytes, passphrase: str) -> bytes:
    """Xác thực chữ ký HMAC và giải mã dữ liệu backup."""
    if not raw_bytes.startswith(MAGIC_HEADER):
        raise CommandError("File backup không có định dạng mã hóa TP_ENC_V1 hợp lệ.")
    if not passphrase:
        raise CommandError("File backup này đã được mã hóa! Vui lòng cung cấp --passphrase để giải mã.")
    try:
        blob = base64.b64decode(raw_bytes[len(MAGIC_HEADER):])
    except Exception as exc:
        raise CommandError(f"Dữ liệu backup mã hóa bị hỏng (Base64 error): {exc}") from exc

    if len(blob) < 64:
        raise CommandError("Dữ liệu backup mã hóa quá ngắn hoặc bị cắt cụt.")

    salt = blob[:16]
    nonce = blob[16:32]
    mac = blob[32:64]
    ciphertext = blob[64:]

    enc_key, mac_key = _derive_keys(passphrase, salt)
    expected_mac = hmac.new(mac_key, MAGIC_HEADER + salt + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected_mac):
        raise CommandError("Mật khẩu giải mã (--passphrase) không chính xác hoặc file backup đã bị thay đổi!")

    compressed = _xor_keystream(ciphertext, enc_key, nonce)
    try:
        return gzip.decompress(compressed)
    except Exception as exc:
        raise CommandError(f"Không thể giải nén dữ liệu sau khi giải mã: {exc}") from exc


def _parse_dt(val):
    if not val:
        return None
    if isinstance(val, datetime):
        dt = val
    else:
        dt = parse_datetime(str(val))
    if dt and timezone.is_naive(dt) and getattr(settings, 'USE_TZ', True):
        dt = timezone.make_aware(dt, dt_timezone.utc)
    return dt


def _parse_uuid(val):
    if not val:
        return None
    try:
        return uuid.UUID(str(val))
    except Exception:
        return None


class Command(BaseCommand):
    help = (
        "Sao lưu (export) và Phục hồi (import) toàn bộ tài khoản người dùng, hồ sơ VIP/Token, "
        "tủ phim, lịch sử xem, đơn nạp token, bình luận và cấu hình hệ thống sang VPS mới an toàn."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            'action',
            nargs='?',
            choices=['export', 'import', 'backup', 'restore'],
            default=None,
            help='Hành động cần thực hiện: export (hoặc backup) / import (hoặc restore)',
        )
        parser.add_argument(
            '--export',
            action='store_true',
            dest='flag_export',
            help='Chế độ xuất dữ liệu ra file backup',
        )
        parser.add_argument(
            '--import',
            action='store_true',
            dest='flag_import',
            help='Chế độ nhập dữ liệu từ file backup vào database',
        )
        parser.add_argument(
            '--file', '-f',
            type=str,
            default=os.path.join(settings.BASE_DIR, 'backups', 'users_migration_backup.json.gz'),
            help='Đường dẫn file sao lưu (mặc định: server/backups/users_migration_backup.json.gz)',
        )
        parser.add_argument(
            '--passphrase', '-p',
            type=str,
            default='',
            help='Mật khẩu mã hóa / giải mã file sao lưu (tùy chọn nhưng khuyến nghị khi chuyển VPS)',
        )
        parser.add_argument(
            '--no-settings',
            action='store_true',
            default=False,
            help='Bỏ qua không xuất/nhập bảng SystemSetting',
        )
        parser.add_argument(
            '--create-missing-movies',
            action='store_true',
            default=False,
            help='Tự động tạo bản ghi Movie giữ chỗ nếu phim trong Tủ phim/Lịch sử xem chưa được cào trên VPS mới',
        )

    def _safe_write(self, msg: str):
        for stream in (getattr(self.stdout, '_out', None), sys.stdout, sys.stderr):
            if stream is not None and hasattr(stream, 'reconfigure'):
                try:
                    stream.reconfigure(encoding='utf-8', errors='replace')
                except Exception:
                    pass
        try:
            self.stdout.write(msg)
        except UnicodeEncodeError:
            enc = getattr(getattr(self.stdout, '_out', None), 'encoding', None) or 'ascii'
            safe_msg = msg.encode(enc, errors='replace').decode(enc, errors='replace')
            self.stdout.write(safe_msg)

    def handle(self, *args, **options):
        action = options.get('action')
        if options.get('flag_export'):
            action = 'export'
        elif options.get('flag_import'):
            action = 'import'

        if action in ('backup', 'export'):
            return self._handle_export(options)
        elif action in ('restore', 'import'):
            return self._handle_import(options)
        else:
            raise CommandError(
                "Vui lòng chỉ định hành động 'export' hoặc 'import'. "
                "Ví dụ: python manage.py backup_restore_users export --file backups/users.json.gz"
            )

    def _handle_export(self, options):
        file_path = Path(options['file']).resolve()
        file_path.parent.mkdir(parents=True, exist_ok=True)
        passphrase = (options.get('passphrase') or '').strip()
        include_settings = not options.get('no_settings', False)

        users_data = []
        for u in User.objects.all().order_by('id'):
            users_data.append({
                'id': u.id,
                'username': u.username,
                'email': u.email or '',
                'password': u.password,  # Giữ nguyên chuỗi hash PBKDF2/Argon2 để user đăng nhập lại bình thường
                'first_name': u.first_name or '',
                'last_name': u.last_name or '',
                'is_active': bool(u.is_active),
                'is_staff': bool(u.is_staff),
                'is_superuser': bool(u.is_superuser),
                'last_login': u.last_login.isoformat() if u.last_login else None,
                'date_joined': u.date_joined.isoformat() if u.date_joined else None,
            })

        profiles_data = []
        for p in UserProfile.objects.select_related('user').all().order_by('user__id'):
            profiles_data.append({
                'username': p.user.username,
                'email': p.user.email or '',
                'role': p.role,
                'tier': p.tier,
                'avatar_url': p.avatar_url or '',
                'previous_avatar_url': p.previous_avatar_url or '',
                'account_code': p.account_code or '',
                'notifications_seen_at': p.notifications_seen_at.isoformat() if p.notifications_seen_at else None,
                'is_banned': bool(p.is_banned),
                'ban_reason': p.ban_reason or '',
                'vip_expires_at': p.vip_expires_at.isoformat() if p.vip_expires_at else None,
                'session_revoked_at': p.session_revoked_at.isoformat() if p.session_revoked_at else None,
                'phone': p.phone or '',
                'tokens': int(p.tokens or 0),
            })

        bookmarks_data = []
        for b in Bookmark.objects.select_related('user', 'movie').all().order_by('createdAt'):
            if not b.user or not b.movie:
                continue
            bookmarks_data.append({
                '_id': str(b._id),
                'username': b.user.username,
                'email': b.user.email or '',
                'movie_id': str(b.movie._id),
                'movie_slug': b.movie.slug or '',
                'movie_name': b.movie.name or '',
                'is_movie': bool(b.movie.isMovie),
                'createdAt': b.createdAt.isoformat() if b.createdAt else None,
            })

        watch_history_data = []
        for h in WatchHistory.objects.select_related('user', 'movie').all().order_by('updatedAt'):
            if not h.user or not h.movie:
                continue
            watch_history_data.append({
                '_id': str(h._id),
                'username': h.user.username,
                'email': h.user.email or '',
                'movie_id': str(h.movie._id),
                'movie_slug': h.movie.slug or '',
                'movie_name': h.movie.name or '',
                'is_movie': bool(h.movie.isMovie),
                'episode_number': int(h.episode_number or 1),
                'current_time': float(h.current_time or 0.0),
                'duration': float(h.duration or 0.0),
                'updatedAt': h.updatedAt.isoformat() if h.updatedAt else None,
            })

        token_orders_data = []
        for o in TokenDepositOrder.objects.select_related('user').all().order_by('createdAt'):
            if not o.user:
                continue
            token_orders_data.append({
                '_id': str(o._id),
                'username': o.user.username,
                'email': o.user.email or '',
                'code': o.code,
                'amount_vnd': int(o.amount_vnd or 0),
                'tokens': int(o.tokens or 0),
                'payment_method': o.payment_method or 'bank_transfer',
                'crypto_network': o.crypto_network or '',
                'amount_crypto': str(o.amount_crypto) if o.amount_crypto is not None else None,
                'txid': o.txid or None,
                'status': o.status or 'pending',
                'note': o.note or '',
                'createdAt': o.createdAt.isoformat() if o.createdAt else None,
                'updatedAt': o.updatedAt.isoformat() if o.updatedAt else None,
            })

        reviews_data = []
        for r in Review.objects.select_related('user', 'movie').all().order_by('createdAt'):
            reviews_data.append({
                '_id': str(r._id),
                'username': r.user.username if r.user else None,
                'email': (r.user.email or '') if r.user else '',
                'movie_id': str(r.movie._id) if r.movie else None,
                'movie_slug': (r.movie.slug or '') if r.movie else '',
                'movie_name': (r.movie.name or '') if r.movie else '',
                'name': r.name or '',
                'episode_number': r.episode_number,
                'rating': int(r.rating or 0),
                'comment': r.comment or '',
                'is_hidden': bool(r.is_hidden),
                'is_flagged': bool(r.is_flagged),
                'flagged_reason': r.flagged_reason or '',
                'createdAt': r.createdAt.isoformat() if r.createdAt else None,
            })

        settings_data = []
        if include_settings:
            for s in SystemSetting.objects.all().order_by('key'):
                settings_data.append({
                    'key': s.key,
                    'value': s.value,
                    'description': s.description or '',
                    'updatedAt': s.updatedAt.isoformat() if s.updatedAt else None,
                })

        payload = {
            'schema_version': '1.0',
            'exported_at': timezone.now().isoformat(),
            'counts': {
                'users': len(users_data),
                'profiles': len(profiles_data),
                'bookmarks': len(bookmarks_data),
                'watch_history': len(watch_history_data),
                'token_orders': len(token_orders_data),
                'reviews': len(reviews_data),
                'system_settings': len(settings_data),
            },
            'users': users_data,
            'profiles': profiles_data,
            'bookmarks': bookmarks_data,
            'watch_history': watch_history_data,
            'token_orders': token_orders_data,
            'reviews': reviews_data,
            'system_settings': settings_data,
        }

        raw_json = json.dumps(payload, ensure_ascii=False, indent=2).encode('utf-8')

        if passphrase:
            out_bytes = encrypt_payload(raw_json, passphrase)
            with open(file_path, 'wb') as f:
                f.write(out_bytes)
            mode_desc = "Gzip + Mã hóa PBKDF2-HMAC-SHA256"
        elif str(file_path).endswith('.gz'):
            with gzip.open(file_path, 'wb', compresslevel=9) as f:
                f.write(raw_json)
            mode_desc = "Nén Gzip (.json.gz)"
        else:
            with open(file_path, 'wb') as f:
                f.write(raw_json)
            mode_desc = "JSON nguyên bản (.json)"

        try:
            os.chmod(file_path, 0o600)
        except Exception:
            pass

        size_kb = file_path.stat().st_size / 1024.0
        self._safe_write(self.style.SUCCESS(
            f"[+] Đã sao lưu thành công dữ liệu người dùng ra file: {file_path} ({size_kb:.2f} KB - {mode_desc})"
        ))
        self._safe_write(
            f"    - Users: {len(users_data)} | Profiles: {len(profiles_data)} | "
            f"Bookmarks: {len(bookmarks_data)} | WatchHistory: {len(watch_history_data)} | "
            f"TokenOrders: {len(token_orders_data)} | Reviews: {len(reviews_data)} | "
            f"Settings: {len(settings_data)}"
        )

    def _handle_import(self, options):
        file_path = Path(options['file']).resolve()
        if not file_path.is_file():
            raise CommandError(f"Không tìm thấy file sao lưu tại: {file_path}")

        passphrase = (options.get('passphrase') or '').strip()
        include_settings = not options.get('no_settings', False)
        create_missing_movies = bool(options.get('create_missing_movies', False))

        raw_bytes = file_path.read_bytes()
        if not raw_bytes:
            raise CommandError("File sao lưu trống (0 bytes).")

        if raw_bytes.startswith(MAGIC_HEADER):
            json_bytes = decrypt_payload(raw_bytes, passphrase)
        elif raw_bytes[:2] == b'\x1f\x8b':
            try:
                json_bytes = gzip.decompress(raw_bytes)
            except Exception as exc:
                raise CommandError(f"File Gzip bị lỗi không thể giải nén: {exc}") from exc
        else:
            json_bytes = raw_bytes

        try:
            payload = json.loads(json_bytes.decode('utf-8'))
        except Exception as exc:
            raise CommandError(f"Nội dung JSON không hợp lệ: {exc}") from exc

        if not isinstance(payload, dict) or 'users' not in payload:
            raise CommandError("Cấu trúc file backup không hợp lệ (thiếu danh sách 'users').")

        stats = {
            'users_created': 0,
            'users_updated': 0,
            'profiles_synced': 0,
            'bookmarks_synced': 0,
            'bookmarks_skipped': 0,
            'history_synced': 0,
            'history_skipped': 0,
            'orders_synced': 0,
            'reviews_synced': 0,
            'reviews_skipped': 0,
            'settings_synced': 0,
        }

        def _resolve_movie(movie_id_str, movie_slug_str, movie_name_str='', is_movie=True):
            uid = _parse_uuid(movie_id_str)
            if uid:
                m = Movie.objects.filter(_id=uid).first()
                if m:
                    return m
            slug_clean = str(movie_slug_str or '').strip()
            if slug_clean:
                m = Movie.objects.filter(slug=slug_clean).first()
                if m:
                    return m
            if create_missing_movies and (uid or slug_clean):
                candidate_slug = slug_clean or f"restored-{str(uid)[:8]}"
                existing_m = Movie.objects.filter(slug=candidate_slug).first()
                if existing_m:
                    return existing_m
                fallback_slug = candidate_slug
                idx = 1
                while Movie.objects.filter(slug=fallback_slug).exists():
                    fallback_slug = f"{candidate_slug}-{idx}"
                    idx += 1
                create_kwargs = {
                    'name': movie_name_str or fallback_slug,
                    'slug': fallback_slug,
                    'isMovie': bool(is_movie),
                }
                if uid and not Movie.objects.filter(_id=uid).exists():
                    create_kwargs['_id'] = uid
                return Movie.objects.create(**create_kwargs)
            return None

        with transaction.atomic():
            user_map = {}
            users_list = payload.get('users', [])
            reserved_ids = {
                int(u_it['id'])
                for u_it in users_list
                if isinstance(u_it, dict) and str(u_it.get('id', '')).isdigit()
            }
            max_db_id = User.objects.order_by('-id').values_list('id', flat=True).first() or 0
            next_safe_user_id = max(max_db_id, max(reserved_ids, default=0)) + 1

            # 1. Phục hồi auth.User (Chống xung đột ID / username / email & bảo toàn chuỗi ID)
            for u_item in users_list:
                uname = (u_item.get('username') or '').strip()
                if not uname:
                    continue
                email = (u_item.get('email') or '').strip()

                existing_user = User.objects.filter(username__iexact=uname).first()
                if not existing_user and email:
                    existing_user = User.objects.filter(email__iexact=email).first()

                date_joined = _parse_dt(u_item.get('date_joined')) or timezone.now()
                last_login = _parse_dt(u_item.get('last_login'))

                if existing_user:
                    if email and not User.objects.filter(email__iexact=email).exclude(pk=existing_user.pk).exists():
                        existing_user.email = email
                    if u_item.get('password'):
                        existing_user.password = u_item['password']
                    existing_user.first_name = u_item.get('first_name', existing_user.first_name) or ''
                    existing_user.last_name = u_item.get('last_name', existing_user.last_name) or ''
                    existing_user.is_active = bool(u_item.get('is_active', True))
                    # Bảo toàn quyền quản trị hiện tại trên VPS mới nếu tài khoản đích đã là admin
                    existing_user.is_staff = existing_user.is_staff or bool(u_item.get('is_staff', False))
                    existing_user.is_superuser = existing_user.is_superuser or bool(u_item.get('is_superuser', False))
                    if last_login:
                        existing_user.last_login = last_login
                    existing_user.save()
                    user_map[uname.lower()] = existing_user
                    if email:
                        user_map[email.lower()] = existing_user
                    stats['users_updated'] += 1
                else:
                    # Nếu ID gốc chưa bị chiếm trên VPS mới thì giữ nguyên ID gốc;
                    # nếu đã bị chiếm thì cấp ID an toàn nằm ngoài vùng reserved_ids để không chiếm chỗ user kế tiếp.
                    orig_id = u_item.get('id')
                    if orig_id and str(orig_id).isdigit() and not User.objects.filter(id=int(orig_id)).exists():
                        target_id = int(orig_id)
                    else:
                        while User.objects.filter(id=next_safe_user_id).exists():
                            next_safe_user_id += 1
                        target_id = next_safe_user_id
                        next_safe_user_id += 1

                    create_kwargs = {
                        'id': target_id,
                        'username': uname,
                        'email': email,
                        'password': u_item.get('password') or '!',
                        'first_name': u_item.get('first_name') or '',
                        'last_name': u_item.get('last_name') or '',
                        'is_active': bool(u_item.get('is_active', True)),
                        'is_staff': bool(u_item.get('is_staff', False)),
                        'is_superuser': bool(u_item.get('is_superuser', False)),
                        'last_login': last_login,
                        'date_joined': date_joined,
                    }
                    new_user = User.objects.create(**create_kwargs)
                    user_map[uname.lower()] = new_user
                    if email:
                        user_map[email.lower()] = new_user
                    stats['users_created'] += 1

            def _find_user(username_str, email_str=''):
                if username_str and username_str.lower() in user_map:
                    return user_map[username_str.lower()]
                if email_str and email_str.lower() in user_map:
                    return user_map[email_str.lower()]
                if username_str:
                    u = User.objects.filter(username__iexact=username_str).first()
                    if u:
                        return u
                if email_str:
                    u = User.objects.filter(email__iexact=email_str).first()
                    if u:
                        return u
                return None

            # 2. Phục hồi core.UserProfile
            for p_item in payload.get('profiles', []):
                target_user = _find_user(p_item.get('username', ''), p_item.get('email', ''))
                if not target_user:
                    continue
                raw_acc_code = (p_item.get('account_code') or '').strip() or None
                if raw_acc_code and UserProfile.objects.exclude(user=target_user).filter(account_code=raw_acc_code).exists():
                    raw_acc_code = None
                profile_defaults = {
                    'role': p_item.get('role') or ('superadmin' if target_user.is_superuser else 'user'),
                    'tier': p_item.get('tier') or 'free',
                    'avatar_url': p_item.get('avatar_url') or '',
                    'previous_avatar_url': p_item.get('previous_avatar_url') or '',
                    'notifications_seen_at': _parse_dt(p_item.get('notifications_seen_at')),
                    'is_banned': bool(p_item.get('is_banned', False)),
                    'ban_reason': p_item.get('ban_reason') or '',
                    'vip_expires_at': _parse_dt(p_item.get('vip_expires_at')),
                    'session_revoked_at': _parse_dt(p_item.get('session_revoked_at')),
                    'phone': p_item.get('phone') or '',
                    'tokens': int(p_item.get('tokens') or 0),
                }
                if raw_acc_code:
                    profile_defaults['account_code'] = raw_acc_code
                UserProfile.objects.update_or_create(
                    user=target_user,
                    defaults=profile_defaults,
                )
                stats['profiles_synced'] += 1

            # 3. Phục hồi core.Bookmark
            for b_item in payload.get('bookmarks', []):
                target_user = _find_user(b_item.get('username', ''), b_item.get('email', ''))
                target_movie = _resolve_movie(
                    b_item.get('movie_id'),
                    b_item.get('movie_slug'),
                    b_item.get('movie_name', ''),
                    b_item.get('is_movie', True),
                )
                if not target_user or not target_movie:
                    stats['bookmarks_skipped'] += 1
                    continue
                bm, _ = Bookmark.objects.get_or_create(user=target_user, movie=target_movie)
                created_dt = _parse_dt(b_item.get('createdAt'))
                if created_dt:
                    Bookmark.objects.filter(pk=bm.pk).update(createdAt=created_dt)
                stats['bookmarks_synced'] += 1

            # 4. Phục hồi core.WatchHistory
            for h_item in payload.get('watch_history', []):
                target_user = _find_user(h_item.get('username', ''), h_item.get('email', ''))
                target_movie = _resolve_movie(
                    h_item.get('movie_id'),
                    h_item.get('movie_slug'),
                    h_item.get('movie_name', ''),
                    h_item.get('is_movie', True),
                )
                if not target_user or not target_movie:
                    stats['history_skipped'] += 1
                    continue
                ep_num = int(h_item.get('episode_number') or 1)
                wh, _ = WatchHistory.objects.update_or_create(
                    user=target_user,
                    movie=target_movie,
                    episode_number=ep_num,
                    defaults={
                        'current_time': float(h_item.get('current_time') or 0.0),
                        'duration': float(h_item.get('duration') or 0.0),
                    },
                )
                updated_dt = _parse_dt(h_item.get('updatedAt'))
                if updated_dt:
                    WatchHistory.objects.filter(pk=wh.pk).update(updatedAt=updated_dt)
                stats['history_synced'] += 1

            # 5. Phục hồi core.TokenDepositOrder
            from decimal import Decimal, InvalidOperation
            for o_item in payload.get('token_orders', []):
                target_user = _find_user(o_item.get('username', ''), o_item.get('email', ''))
                code = (o_item.get('code') or '').strip()
                if not target_user or not code:
                    continue
                raw_amount_crypto = o_item.get('amount_crypto')
                parsed_amount_crypto = None
                if raw_amount_crypto is not None and str(raw_amount_crypto).strip() != '':
                    try:
                        parsed_amount_crypto = Decimal(str(raw_amount_crypto).strip())
                    except (InvalidOperation, ValueError):
                        parsed_amount_crypto = None
                raw_txid = (o_item.get('txid') or '').strip() or None
                if raw_txid and TokenDepositOrder.objects.exclude(code=code).filter(txid=raw_txid).exists():
                    raw_txid = None
                order, _ = TokenDepositOrder.objects.update_or_create(
                    code=code,
                    defaults={
                        'user': target_user,
                        'amount_vnd': int(o_item.get('amount_vnd') or 0),
                        'tokens': int(o_item.get('tokens') or 0),
                        'payment_method': o_item.get('payment_method') or 'bank_transfer',
                        'crypto_network': o_item.get('crypto_network') or '',
                        'amount_crypto': parsed_amount_crypto,
                        'txid': raw_txid,
                        'status': o_item.get('status') or 'pending',
                        'note': o_item.get('note') or '',
                    },
                )
                update_fields = {}
                created_dt = _parse_dt(o_item.get('createdAt'))
                updated_dt = _parse_dt(o_item.get('updatedAt'))
                if created_dt:
                    update_fields['createdAt'] = created_dt
                if updated_dt:
                    update_fields['updatedAt'] = updated_dt
                if update_fields:
                    TokenDepositOrder.objects.filter(pk=order.pk).update(**update_fields)
                stats['orders_synced'] += 1

            # 6. Phục hồi core.Review
            touched_movie_ids = set()
            for r_item in payload.get('reviews', []):
                target_user = (
                    _find_user(r_item.get('username', ''), r_item.get('email', ''))
                    if (r_item.get('username') or r_item.get('email'))
                    else None
                )
                had_movie_ref = bool((r_item.get('movie_id') or '').strip() or (r_item.get('movie_slug') or '').strip())
                target_movie = _resolve_movie(
                    r_item.get('movie_id'),
                    r_item.get('movie_slug'),
                    r_item.get('movie_name', ''),
                    True,
                )
                if (had_movie_ref and not target_movie) or (not target_movie and not target_user):
                    stats['reviews_skipped'] += 1
                    continue

                defaults = {
                    'name': r_item.get('name') or (target_user.first_name or target_user.username if target_user else 'Khán giả'),
                    'episode_number': r_item.get('episode_number'),
                    'rating': int(r_item.get('rating') or 5),
                    'comment': r_item.get('comment') or '',
                    'is_hidden': bool(r_item.get('is_hidden', False)),
                    'is_flagged': bool(r_item.get('is_flagged', False)),
                    'flagged_reason': r_item.get('flagged_reason') or '',
                }
                rev_uid = _parse_uuid(r_item.get('_id'))
                existing_by_uid = Review.objects.filter(_id=rev_uid).first() if rev_uid else None
                existing_by_pair = (
                    Review.objects.filter(movie=target_movie, user=target_user).first()
                    if (target_movie and target_user)
                    else None
                )

                if existing_by_pair and existing_by_uid and existing_by_pair.pk != existing_by_uid.pk:
                    existing_by_uid.delete()
                    existing_by_uid = None

                rev = existing_by_pair or existing_by_uid
                if rev:
                    rev.movie = target_movie
                    rev.user = target_user
                    for k, v in defaults.items():
                        setattr(rev, k, v)
                    rev.save()
                else:
                    create_rev_kwargs = dict(defaults)
                    if rev_uid and not Review.objects.filter(_id=rev_uid).exists():
                        create_rev_kwargs['_id'] = rev_uid
                    rev = Review.objects.create(movie=target_movie, user=target_user, **create_rev_kwargs)

                if target_movie:
                    touched_movie_ids.add(target_movie._id)

                created_dt = _parse_dt(r_item.get('createdAt'))
                if created_dt:
                    Review.objects.filter(pk=rev.pk).update(createdAt=created_dt)
                stats['reviews_synced'] += 1

            from django.db.models import Avg, Count
            for m_id in touched_movie_ids:
                m_obj = Movie.objects.filter(_id=m_id).first()
                if m_obj:
                    agg = m_obj.review_set.filter(is_hidden=False, rating__isnull=False).aggregate(avg=Avg('rating'), cnt=Count('_id'))
                    m_obj.numReviews = agg['cnt'] or 0
                    m_obj.rating = round(float(agg['avg'] or 5.0), 1)
                    m_obj.save(update_fields=['numReviews', 'rating'])

            # 7. Phục hồi core.SystemSetting
            if include_settings:
                for s_item in payload.get('system_settings', []):
                    k = (s_item.get('key') or '').strip()
                    if not k:
                        continue
                    SystemSetting.objects.update_or_create(
                        key=k,
                        defaults={
                            'value': s_item.get('value'),
                            'description': s_item.get('description') or '',
                        },
                    )
                    stats['settings_synced'] += 1

            # 8. Đồng bộ lại chuỗi tự tăng (PostgreSQL Sequence Reset) sau khi chèn User ID tường minh
            try:
                seq_sql = connection.ops.sequence_reset_sql(
                    no_style(),
                    [User, UserProfile, Bookmark, WatchHistory, TokenDepositOrder, Review, SystemSetting],
                )
                if seq_sql:
                    with connection.cursor() as cursor:
                        for sql_stmt in seq_sql:
                            cursor.execute(sql_stmt)
            except Exception:
                pass

        self._safe_write(self.style.SUCCESS(
            f"[+] Phục hồi dữ liệu người dùng từ {file_path.name} hoàn tất 100%!"
        ))
        self._safe_write(
            f"    - Users: +{stats['users_created']} mới, {stats['users_updated']} cập nhật\n"
            f"    - Profiles: {stats['profiles_synced']} đồng bộ\n"
            f"    - Bookmarks: {stats['bookmarks_synced']} đồng bộ ({stats['bookmarks_skipped']} bỏ qua)\n"
            f"    - WatchHistory: {stats['history_synced']} đồng bộ ({stats['history_skipped']} bỏ qua)\n"
            f"    - TokenDepositOrders: {stats['orders_synced']} đồng bộ\n"
            f"    - Reviews: {stats['reviews_synced']} đồng bộ ({stats['reviews_skipped']} bỏ qua)\n"
            f"    - SystemSettings: {stats['settings_synced']} đồng bộ"
        )

