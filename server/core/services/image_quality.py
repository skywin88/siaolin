"""
MeoPhim 3-Tier Image Quality & Sharpness Verification Service
=============================================================
Zero-Trust SSRF Protection, Pillow Decompression Bomb Shield,
and Laplacian-variance sharpness calculation for Hero Banner qualification.
"""

import io
import logging
import os
from pathlib import Path
from typing import Dict, Any, Union
from urllib.parse import urljoin, urlparse

import requests
from django.conf import settings
from django.utils import timezone
from PIL import Image, ImageFilter, ImageStat
from rest_framework.exceptions import ValidationError

from core.services.security import validate_safe_stream_url

logger = logging.getLogger('core.image_quality')


class TransientImageFetchError(ValidationError):
    """Lỗi mạng tạm thời (timeout / connection error / HTTP 5xx) khi tải ảnh backdrop."""
    pass

# Pillow Security: Decompression bomb defense
Image.MAX_IMAGE_PIXELS = 40_000_000

# Limits
MAX_IMAGE_DOWNLOAD_BYTES = 15 * 1024 * 1024  # 15 MB
DOWNLOAD_TIMEOUT = (5, 10)  # (connect, read)
CHUNK_SIZE = 64 * 1024  # 64 KB

# Default thresholds
MIN_RESOLUTION_WIDTH = 1280
MIN_RESOLUTION_HEIGHT = 720
MIN_ASPECT_RATIO = 1.55
MAX_ASPECT_RATIO = 2.40
DEFAULT_MIN_SHARPNESS_SCORE = 42.0


def _load_image_bytes(image_source: Union[str, bytes, io.BytesIO]) -> bytes:
    """
    Tải hoặc đọc dữ liệu bytes của ảnh với Zero-Trust SSRF và giới hạn dung lượng 15MB.
    """
    if isinstance(image_source, (bytes, bytearray)):
        if len(image_source) > MAX_IMAGE_DOWNLOAD_BYTES:
            raise ValidationError(f"Kích thước ảnh vượt quá giới hạn cho phép ({len(image_source)} > {MAX_IMAGE_DOWNLOAD_BYTES} bytes).")
        return bytes(image_source)

    if isinstance(image_source, io.BytesIO):
        data = image_source.getvalue()
        if len(data) > MAX_IMAGE_DOWNLOAD_BYTES:
            raise ValidationError(f"Kích thước ảnh vượt quá giới hạn cho phép ({len(data)} > {MAX_IMAGE_DOWNLOAD_BYTES} bytes).")
        return data

    if not isinstance(image_source, str) or not image_source.strip():
        raise ValidationError("Nguồn ảnh không hợp lệ hoặc để trống.")

    src = image_source.strip()

    # 1. Local Media Path (/media/... hoặc đường dẫn nội bộ)
    if src.startswith('/media/') or not (src.startswith('http://') or src.startswith('https://')):
        media_root = Path(getattr(settings, 'MEDIA_ROOT', '')).resolve()
        rel_path = src.replace('/media/', '', 1).lstrip('/\\')
        full_path = (media_root / rel_path).resolve()

        # Path traversal guard via Path.resolve().is_relative_to()
        if not full_path.is_relative_to(media_root):
            raise ValidationError("Phát hiện đường dẫn file không an toàn (Path Traversal).")

        if not full_path.is_file():
            raise ValidationError(f"Không tìm thấy file ảnh nội bộ: {rel_path}")

        file_size = full_path.stat().st_size
        if file_size > MAX_IMAGE_DOWNLOAD_BYTES:
            raise ValidationError(f"File ảnh cục bộ vượt quá giới hạn 15MB ({file_size} bytes).")

        return full_path.read_bytes()

    # 2. Remote URL - Zero-Trust SSRF Defense (including 301/302 redirect hops)
    headers = {
        'User-Agent': 'MeoPhim-HeroQualityScanner/2.0 (Security; High-Res Checker)',
        'Accept': 'image/webp,image/jpeg,image/png,image/*;q=0.8',
    }

    current_url = src
    upstream_resp = None
    try:
        for _ in range(4):
            safe_url = validate_safe_stream_url(current_url)
            resp = requests.get(
                safe_url,
                stream=True,
                timeout=DOWNLOAD_TIMEOUT,
                headers=headers,
                allow_redirects=False,
            )
            if resp.status_code in (301, 302, 303, 307, 308):
                location = (resp.headers.get('Location') or '').strip()
                resp.close()
                if not location:
                    raise ValidationError("Chuyển hướng ảnh không hợp lệ (thiếu Location).")
                current_url = urljoin(safe_url, location)
                continue
            upstream_resp = resp
            break

        if upstream_resp is None:
            raise ValidationError("Quá nhiều bước chuyển hướng khi tải ảnh.")

        if upstream_resp.status_code >= 500:
            raise TransientImageFetchError(f"Nguồn ảnh tạm thời lỗi máy chủ (HTTP {upstream_resp.status_code}).")
        upstream_resp.raise_for_status()

        # Check Content-Length header if available
        content_length = upstream_resp.headers.get('Content-Length')
        if content_length and content_length.isdigit() and int(content_length) > MAX_IMAGE_DOWNLOAD_BYTES:
            raise ValidationError(f"Header Content-Length vượt quá 15MB ({content_length} bytes).")

        content = bytearray()
        for chunk in upstream_resp.iter_content(chunk_size=CHUNK_SIZE):
            if chunk:
                content.extend(chunk)
                if len(content) > MAX_IMAGE_DOWNLOAD_BYTES:
                    raise ValidationError("Dữ liệu tải về vượt quá trần 15MB an toàn.")

        return bytes(content)
    except ValidationError:
        raise
    except (requests.Timeout, requests.ConnectionError) as e:
        logger.warning(f"Lỗi mạng tạm thời/timeout khi tải ảnh {src}: {e}")
        raise TransientImageFetchError(f"Lỗi mạng tạm thời hoặc timeout khi tải ảnh: {str(e)}")
    except requests.RequestException as e:
        logger.warning(f"Lỗi tải ảnh từ nguồn URL {src}: {e}")
        resp_obj = getattr(e, 'response', None)
        if resp_obj is not None and getattr(resp_obj, 'status_code', 0) >= 500:
            raise TransientImageFetchError(f"Lỗi máy chủ nguồn 5xx khi tải ảnh: {str(e)}")
        raise ValidationError(f"Không thể kết nối hoặc tải ảnh từ URL: {str(e)}")
    finally:
        if upstream_resp is not None:
            try:
                upstream_resp.close()
            except Exception as exc:
                logger.warning("Failed closing upstream image response: %s", exc)


def analyze_image_quality(image_bytes_or_url: Union[str, bytes, io.BytesIO]) -> Dict[str, Any]:
    """
    Bộ lọc chất lượng ảnh 3 tầng:
    - Cổng 1: Resolution (width >= 1280 and height >= 720)
    - Cổng 2: Aspect Ratio (1.55 <= width/height <= 2.40)
    - Cổng 3: Sharpness Score (Laplacian variance >= HERO_MIN_SHARPNESS_SCORE)
    """
    raw_bytes = _load_image_bytes(image_bytes_or_url)

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            width, height = img.size
            img_format = (img.format or 'UNKNOWN').upper()

            # Gate 1: Resolution
            if width < MIN_RESOLUTION_WIDTH or height < MIN_RESOLUTION_HEIGHT:
                aspect_ratio = round(width / float(height), 4) if height > 0 else 0.0
                return {
                    "width": width,
                    "height": height,
                    "aspect_ratio": aspect_ratio,
                    "sharpness": 0.0,
                    "variance": 0.0,
                    "is_hero_eligible": False,
                    "gate_failed": "resolution",
                    "reason": f"Độ phân giải quá thấp ({width}x{height} < {MIN_RESOLUTION_WIDTH}x{MIN_RESOLUTION_HEIGHT})",
                    "format": img_format,
                }

            # Gate 2: Aspect Ratio (Chuẩn landscape 16:9 đến 21:9)
            aspect_ratio = round(width / float(height), 4)
            if aspect_ratio < MIN_ASPECT_RATIO or aspect_ratio > MAX_ASPECT_RATIO:
                return {
                    "width": width,
                    "height": height,
                    "aspect_ratio": aspect_ratio,
                    "sharpness": 0.0,
                    "variance": 0.0,
                    "is_hero_eligible": False,
                    "gate_failed": "aspect_ratio",
                    "reason": f"Tỷ lệ khung hình {aspect_ratio:.2f} không nằm trong dải chuẩn landscape [{MIN_ASPECT_RATIO}, {MAX_ASPECT_RATIO}]",
                    "format": img_format,
                }

            # Gate 3: Sharpness Score via Normalized Laplacian Variance
            # 1. Chuyển sang Grayscale
            gray = img.convert('L')

            # 2. Chuẩn hóa kích thước về width=640 để điểm nét độc lập với độ phân giải
            norm_w = 640
            norm_h = max(1, int(round(norm_w * height / float(width))))
            resample_filter = getattr(Image, 'Resampling', Image).LANCZOS
            gray_norm = gray.resize((norm_w, norm_h), resample=resample_filter)

            # 3. Kernel Laplacian 3x3 phát hiện biên cạnh
            # [ 0,  1,  0 ]
            # [ 1, -4,  1 ]
            # [ 0,  1,  0 ]
            laplacian_kernel = ImageFilter.Kernel((3, 3), [0, 1, 0, 1, -4, 1, 0, 1, 0], scale=1)
            edge_map = gray_norm.filter(laplacian_kernel)

            # 4. Cắt vùng trung tâm 80% (từ 10% đến 90% mỗi chiều) để loại trừ khung đen / viền
            crop_box = (
                int(round(norm_w * 0.10)),
                int(round(norm_h * 0.10)),
                int(round(norm_w * 0.90)),
                int(round(norm_h * 0.90)),
            )
            central_crop = edge_map.crop(crop_box)

            # 5. Tính phương sai độ chênh lệch biên
            stat = ImageStat.Stat(central_crop)
            variance = float(stat.var[0]) if stat.var else 0.0

            # 6. Chuẩn hóa thang 0 -> 100 (variance 500 tương đương 100 điểm)
            sharpness = round(min(100.0, max(0.0, (variance / 500.0) * 100.0)), 2)

            min_score = float(getattr(settings, 'HERO_MIN_SHARPNESS_SCORE', DEFAULT_MIN_SHARPNESS_SCORE))
            is_hero_eligible = (sharpness >= min_score)

            if is_hero_eligible:
                gate_failed = None
                reason = f"Đạt chuẩn Hero Banner (Điểm nét: {sharpness:.1f}/100, Kích thước: {width}x{height})"
            else:
                gate_failed = "sharpness"
                reason = f"Ảnh bị mờ hoặc thiếu chi tiết ({sharpness:.1f} < {min_score})"

            return {
                "width": width,
                "height": height,
                "aspect_ratio": aspect_ratio,
                "sharpness": sharpness,
                "variance": round(variance, 2),
                "is_hero_eligible": is_hero_eligible,
                "gate_failed": gate_failed,
                "reason": reason,
                "format": img_format,
            }
    except Exception as exc:
        if isinstance(exc, ValidationError):
            raise
        logger.warning(f"Lỗi phân tích hình ảnh Pillow: {exc}")
        raise ValidationError(f"Tập tin không phải định dạng ảnh hợp lệ hoặc bị hỏng ({str(exc)})")


def scan_single_movie_backdrop(movie_id: str) -> Dict[str, Any]:
    """
    Phân tích và cập nhật trực tiếp chất lượng backdrop vào bản ghi Movie trong Database.
    """
    from core.models import Movie

    try:
        movie = Movie.objects.filter(_id=movie_id).first()
        if not movie:
            return {"error": f"Movie {movie_id} does not exist", "is_hero_eligible": False}

        backdrop_url = (getattr(movie, 'hero_backdrop_url', '') or movie.backdrop_url or "").strip()

        # Nếu không có backdrop_url
        if not backdrop_url:
            movie.backdrop_width = 0
            movie.backdrop_height = 0
            movie.backdrop_aspect_ratio = 0.0
            movie.backdrop_sharpness = 0.0
            movie.is_hero_eligible = False
            movie.backdrop_checked_at = timezone.now()
            movie.backdrop_checked_url = ""
            movie.save(update_fields=[
                'backdrop_width', 'backdrop_height', 'backdrop_aspect_ratio',
                'backdrop_sharpness', 'is_hero_eligible', 'backdrop_checked_at', 'backdrop_checked_url'
            ])
            return {
                "movie_id": str(movie._id),
                "is_hero_eligible": False,
                "reason": "Phim chưa có backdrop_url",
                "width": 0,
                "height": 0,
                "aspect_ratio": 0.0,
                "sharpness": 0.0,
            }

        try:
            analysis = analyze_image_quality(backdrop_url)
            movie.backdrop_width = analysis['width']
            movie.backdrop_height = analysis['height']
            movie.backdrop_aspect_ratio = analysis['aspect_ratio']
            movie.backdrop_sharpness = analysis['sharpness']
            movie.is_hero_eligible = analysis['is_hero_eligible']
            movie.backdrop_checked_at = timezone.now()
            movie.backdrop_checked_url = backdrop_url
            movie.save(update_fields=[
                'backdrop_width', 'backdrop_height', 'backdrop_aspect_ratio',
                'backdrop_sharpness', 'is_hero_eligible', 'backdrop_checked_at', 'backdrop_checked_url'
            ])
            return {
                "movie_id": str(movie._id),
                **analysis,
            }
        except TransientImageFetchError as net_err:
            # Không ghi backdrop_checked_at khi lỗi mạng tạm thời 5xx/timeout để lần quét sau thử lại
            logger.warning(f"Transient network/5xx error scanning backdrop for movie {movie._id} ({backdrop_url}): {net_err}")
            return {
                "movie_id": str(movie._id),
                "is_hero_eligible": bool(movie.is_hero_eligible),
                "transient_error": True,
                "reason": str(net_err),
                "width": movie.backdrop_width or 0,
                "height": movie.backdrop_height or 0,
                "aspect_ratio": movie.backdrop_aspect_ratio or 0.0,
                "sharpness": movie.backdrop_sharpness or 0.0,
            }
        except Exception as scan_err:
            logger.warning(f"Scan backdrop error for movie {movie._id} ({backdrop_url}): {scan_err}")
            movie.backdrop_width = 0
            movie.backdrop_height = 0
            movie.backdrop_aspect_ratio = 0.0
            movie.backdrop_sharpness = 0.0
            movie.is_hero_eligible = False
            movie.backdrop_checked_at = timezone.now()
            movie.backdrop_checked_url = backdrop_url
            movie.save(update_fields=[
                'backdrop_width', 'backdrop_height', 'backdrop_aspect_ratio',
                'backdrop_sharpness', 'is_hero_eligible', 'backdrop_checked_at', 'backdrop_checked_url'
            ])
            return {
                "movie_id": str(movie._id),
                "is_hero_eligible": False,
                "reason": str(scan_err),
                "width": 0,
                "height": 0,
                "aspect_ratio": 0.0,
                "sharpness": 0.0,
            }
    except Exception as exc:
        logger.error(f"Critical error scanning movie {movie_id}: {exc}", exc_info=True)
        return {"error": str(exc), "is_hero_eligible": False}
