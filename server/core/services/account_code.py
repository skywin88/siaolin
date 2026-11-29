"""
Sinh / chuẩn hóa / kiểm tra mã định danh tài khoản công khai dạng ``abcd#1234``.

- 4 ký tự chữ thường ngẫu nhiên a-z (sinh bằng ``secrets`` cho mọi tài khoản, không lấy từ username).
- ``#`` + 4 chữ số ngẫu nhiên (sinh bằng ``secrets`` để không đoán được).
- Không bao giờ chứa email / username đầy đủ.
"""
import re
import secrets
import string
import urllib.parse

ACCOUNT_CODE_REGEX = re.compile(r'^[a-z0-9]{2,12}#[0-9]{4}$')
STRICT_RANDOM_CODE_REGEX = re.compile(r'^[a-z]{4}#[0-9]{4}$')
_MAX_ATTEMPTS = 60


def normalize_account_code(raw: str) -> str:
    """Chuẩn hóa mã do người dùng nhập hoặc từ URL (%23 -> #): bỏ khoảng trắng, chữ thường. Trả về '' nếu sai định dạng."""
    if not raw:
        return ''
    decoded = urllib.parse.unquote(urllib.parse.unquote(str(raw or '')))
    code = re.sub(r'\s+', '', decoded).lower()
    return code if ACCOUNT_CODE_REGEX.match(code) else ''


def _extract_username_stem(seed: str = '') -> str:
    clean = re.sub(r'[^a-z]', '', (seed or '').lower())
    return clean[:4] if len(clean) >= 3 else ''


def _random_prefix(seed: str = '') -> str:
    stem = _extract_username_stem(seed)
    while True:
        letters = ''.join(secrets.choice(string.ascii_lowercase) for _ in range(4))
        if letters == 'admi':
            continue
        if stem and letters.startswith(stem):
            continue
        return letters


def generate_account_code(seed: str = '') -> str:
    """Sinh mã ngẫu nhiên 4 chữ cái + # + 4 chữ số duy nhất trong bảng UserProfile."""
    from core.models import UserProfile

    for _ in range(_MAX_ATTEMPTS):
        prefix = _random_prefix(seed)
        code = f"{prefix}#{secrets.randbelow(10000):04d}"
        if not UserProfile.objects.filter(account_code=code).exists():
            return code
    # Dự phòng cực hiếm khi không gian mã bị trùng
    prefix = _random_prefix(seed)
    return f"{prefix}#{secrets.randbelow(10000):04d}"


def _is_username_derived_code(current: str, user) -> bool:
    if not current or '#' not in current:
        return True
    prefix = current.split('#', 1)[0]
    if prefix == 'admi':
        return True
    if not user:
        return False
    for candidate in (getattr(user, 'username', ''), getattr(user, 'email', '').split('@')[0], getattr(user, 'first_name', '')):
        stem = _extract_username_stem(candidate)
        if stem and prefix.startswith(stem):
            return True
    return False


def ensure_valid_random_account_code(profile) -> str:
    """Đảm bảo UserProfile có mã ngẫu nhiên hợp lệ 4 chữ cái + # + 4 chữ số (đổi mọi mã cũ bắt đầu bằng admi# hoặc lấy từ username)."""
    if not profile:
        return ''
    current = (profile.account_code or '').strip().lower()
    user = getattr(profile, 'user', None)
    if (
        not current
        or not STRICT_RANDOM_CODE_REGEX.match(current)
        or _is_username_derived_code(current, user)
    ):
        seed = getattr(user, 'username', '') if user else ''
        profile.account_code = generate_account_code(seed)
        try:
            profile.save(update_fields=['account_code'])
        except Exception:
            pass
    return profile.account_code or ''

