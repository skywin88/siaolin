"""
Zero-Trust Image Upload Validator (Magic Bytes + Pillow Verification + UUID Naming).

Eliminates:
- Extension / MIME-type spoofing (e.g. PHP/HTML/SVG disguised as .png or .jpg)
- Corrupted / polyglot / decompression-bomb image payloads
- Path Traversal via attacker-controlled client filenames
"""

import io
import uuid
from typing import Iterable, Tuple

from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 40_000_000

_FORMAT_TO_EXT = {
    'JPEG': '.jpg',
    'PNG': '.png',
    'WEBP': '.webp',
    'GIF': '.gif',
}


def _detect_magic_format(header: bytes) -> str:
    """Identify image format strictly from leading magic bytes."""
    if not header or len(header) < 8:
        return ''
    if header.startswith(b'\xff\xd8\xff'):
        return 'JPEG'
    if header.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'PNG'
    if len(header) >= 12 and header[:4] == b'RIFF' and header[8:12] == b'WEBP':
        return 'WEBP'
    if header.startswith((b'GIF87a', b'GIF89a')):
        return 'GIF'
    return ''


def _normalize_allowed_formats(allowed_formats: Iterable[str]) -> Tuple[str, ...]:
    normalized = []
    for fmt in allowed_formats:
        upper = str(fmt or '').strip().upper()
        if upper == 'JPG':
            upper = 'JPEG'
        if upper in _FORMAT_TO_EXT and upper not in normalized:
            normalized.append(upper)
    if not normalized:
        raise ValueError("allowed_formats must contain at least one supported image format.")
    return tuple(normalized)


def validate_image_bytes(
    raw_bytes: bytes,
    max_bytes: int = 15 * 1024 * 1024,
    allowed_formats: Iterable[str] = ('JPEG', 'PNG', 'WEBP'),
) -> Tuple[str, str]:
    """
    Validate raw image bytes via size bounds, magic header signature, and Pillow verify().

    Returns:
        (canonical_ext, safe_uuid_filename) e.g. ('.png', '<32hex>.png')
    """
    allowed = _normalize_allowed_formats(allowed_formats)

    if not raw_bytes or not isinstance(raw_bytes, (bytes, bytearray)):
        raise ValidationError('Tệp ảnh rỗng hoặc không hợp lệ.')

    byte_size = len(raw_bytes)
    if byte_size <= 0:
        raise ValidationError('Tệp ảnh rỗng (0 bytes).')
    if byte_size > max_bytes:
        max_mb = max(1, max_bytes // (1024 * 1024))
        raise ValidationError(f'Dung lượng ảnh vượt quá giới hạn cho phép ({max_mb}MB).')

    magic_fmt = _detect_magic_format(bytes(raw_bytes[:16]))
    if not magic_fmt or magic_fmt not in allowed:
        raise ValidationError(
            f'Nội dung tệp không phải ảnh hợp lệ (Magic bytes mismatch). Chỉ chấp nhận: {", ".join(allowed)}.'
        )

    stream = io.BytesIO(raw_bytes)
    try:
        with Image.open(stream) as img:
            detected_format = (img.format or '').upper()
            if detected_format not in allowed or detected_format != magic_fmt:
                raise ValidationError(
                    f'Định dạng ảnh không khớp hoặc không được hỗ trợ ({detected_format or "UNKNOWN"}).'
                )
            img.verify()
    except ValidationError:
        raise
    except Image.DecompressionBombError:
        raise ValidationError('Ảnh vượt quá giới hạn pixel an toàn (Decompression Bomb protection).')
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ValidationError(f'Tệp ảnh bị hỏng hoặc không hợp lệ: {exc}')

    canonical_ext = _FORMAT_TO_EXT[magic_fmt]
    safe_filename = f"{uuid.uuid4().hex}{canonical_ext}"
    return canonical_ext, safe_filename


def validate_uploaded_image(
    file_obj,
    max_bytes: int = 15 * 1024 * 1024,
    allowed_formats: Iterable[str] = ('JPEG', 'PNG', 'WEBP'),
) -> Tuple[str, str]:
    """
    Validate a Django UploadedFile / file-like image object using:
    1. Size bounds (0 < size <= max_bytes)
    2. Real leading magic bytes (JPEG/PNG/WEBP)
    3. Pillow Image.open() format check + img.verify()
    4. Pointer reset via file_obj.seek(0)

    Never trusts client-supplied filename or extension.

    Returns:
        (canonical_ext, safe_uuid_filename) e.g. ('.jpg', '<32hex>.jpg')
    """
    allowed = _normalize_allowed_formats(allowed_formats)

    if file_obj is None:
        raise ValidationError('Không tìm thấy tệp ảnh tải lên.')

    file_size = getattr(file_obj, 'size', None)
    if file_size is None:
        pos = file_obj.tell()
        file_obj.seek(0, io.SEEK_END)
        file_size = file_obj.tell()
        file_obj.seek(pos)

    if file_size <= 0:
        raise ValidationError('Tệp ảnh rỗng (0 bytes).')
    if file_size > max_bytes:
        max_mb = max(1, max_bytes // (1024 * 1024))
        raise ValidationError(f'Dung lượng ảnh vượt quá giới hạn {max_mb}MB.')

    try:
        file_obj.seek(0)
        header = file_obj.read(16)
        file_obj.seek(0)

        magic_fmt = _detect_magic_format(header)
        if not magic_fmt or magic_fmt not in allowed:
            raise ValidationError(
                f'Nội dung tệp không phải ảnh hợp lệ (Magic bytes mismatch). Chỉ chấp nhận: {", ".join(allowed)}.'
            )

        with Image.open(file_obj) as img:
            detected_format = (img.format or '').upper()
            if detected_format not in allowed or detected_format != magic_fmt:
                raise ValidationError(
                    f'Định dạng ảnh không khớp hoặc không được hỗ trợ ({detected_format or "UNKNOWN"}).'
                )
            img.verify()
    except ValidationError:
        raise
    except Image.DecompressionBombError:
        raise ValidationError('Ảnh vượt quá giới hạn pixel an toàn (Decompression Bomb protection).')
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ValidationError(f'Tệp ảnh bị hỏng hoặc không phải hình ảnh hợp lệ: {exc}')
    finally:
        file_obj.seek(0)

    canonical_ext = _FORMAT_TO_EXT[magic_fmt]
    safe_filename = f"{uuid.uuid4().hex}{canonical_ext}"
    return canonical_ext, safe_filename
