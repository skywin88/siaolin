import html as html_lib
import json
import logging
import os
import re
import shutil
import uuid
from datetime import datetime
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import HttpResponse
from django.utils.text import slugify
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core.models import Movie, TranscodeJob
from core.permissions import EDITOR_AND_ABOVE_ROLES, IsEditorOrAbove, IsModeratorOrAbove
from core.serializers import TranscodeJobSerializer
from core.services.security import is_safe_public_url, ssrf_safe_fetch
from core.tasks import transcode_and_upload_hls_task
from core.utils.image_validator import validate_uploaded_image

from ._shared import (
    _facade_attr,
    _get_authenticated_admin,
    _log_admin_action,
    _parse_uuid_safe,
)

logger = logging.getLogger('core.views.admin_suite_views')

_ADMIN_IMAGE_PROXY_MAX_BYTES = 15 * 1024 * 1024  # 15MB
_ADMIN_IMAGE_PROXY_BASE_HOSTS = frozenset({
    'image.tmdb.org',
    'phimimg.com',
    'www.phimimg.com',
    'img.phimapi.com',
})


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def uploadMediaFile(request):
    """Module 5: Tải lên video an toàn vào thư mục riêng (hỗ trợ file lớn)."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    file_obj = request.FILES.get('file')
    if not file_obj:
        return Response({'detail': 'Không tìm thấy tệp tải lên.'}, status=status.HTTP_400_BAD_REQUEST)

    ext = os.path.splitext(file_obj.name)[1].lower()
    allowed_exts = {'.mp4', '.mkv', '.mov', '.avi', '.ts', '.webm', '.flv', '.m4v'}
    if ext not in allowed_exts:
        return Response(
            {'detail': f'Định dạng tệp không hợp lệ! Hệ thống chỉ chấp nhận file video: {", ".join(sorted(allowed_exts))}'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    max_video_bytes = int(os.environ.get('MAX_VIDEO_UPLOAD_BYTES', 4 * 1024 * 1024 * 1024))
    if getattr(file_obj, 'size', 0) > max_video_bytes:
        return Response({'detail': 'Dung lượng video vượt quá giới hạn cho phép.'}, status=status.HTTP_400_BAD_REQUEST)

    upload_dir = os.path.abspath(os.path.join(settings.MEDIA_ROOT, 'private_uploads'))
    os.makedirs(upload_dir, exist_ok=True)

    stem_slug = slugify(os.path.splitext(os.path.basename(file_obj.name))[0])[:80] or 'video'
    safe_name = f"{uuid.uuid4().hex[:12]}_{stem_slug}{ext}"
    save_path = os.path.abspath(os.path.join(upload_dir, safe_name))
    if os.path.commonpath([upload_dir, save_path]) != upload_dir:
        return Response({'detail': 'Đường dẫn lưu tệp không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    with open(save_path, 'wb+') as dest:
        for chunk in file_obj.chunks():
            dest.write(chunk)

    size_mb = round(os.path.getsize(save_path) / (1024 * 1024), 2)
    media_url = f"/media/private_uploads/{safe_name}"
    _log_admin_action(request, user, 'upload_media_file', 'File', safe_name, f'Tải lên video {safe_name} ({size_mb} MB)')
    return Response({
        'detail': 'Tải lên video thành công!',
        'url': media_url,
        'filename': safe_name,
        'size_mb': size_mb,
    }, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def uploadImageFile(request):
    """
    Tải lên tệp đa phương tiện an toàn cho Poster, Banner, Video, Lottie Animation và Quảng cáo:
    - MIME types cho phép: image/jpeg, image/png, image/webp, image/gif, image/apng, application/json (Lottie), video/mp4, video/webm.
    - Giới hạn dung lượng: 50MB cho video, 10MB cho hình ảnh và Lottie JSON.
    - Lưu vào thư mục media tương ứng (posters, ads, assets) và trả về public URL.
    """
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    file_obj = request.FILES.get('file') or request.FILES.get('image') or request.FILES.get('media')
    if not file_obj:
        return Response({'detail': 'Không tìm thấy tệp tải lên.'}, status=status.HTTP_400_BAD_REQUEST)

    raw_filename = getattr(file_obj, 'name', '') or 'upload'
    ext = os.path.splitext(raw_filename)[1].lower()
    content_type = getattr(file_obj, 'content_type', '') or ''
    file_size = getattr(file_obj, 'size', 0)

    # 1. Video files (MP4, WebM) - limit 50MB
    if ext in ('.mp4', '.webm') or content_type in ('video/mp4', 'video/webm'):
        max_bytes = 50 * 1024 * 1024
        if file_size > max_bytes:
            return Response(
                {'detail': f'Dung lượng video vượt quá giới hạn cho phép (tối đa 50MB). Kích thước: {round(file_size/(1024*1024), 2)}MB.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        file_obj.seek(0)
        vhead = file_obj.read(12)
        file_obj.seek(0)
        is_mp4 = len(vhead) >= 8 and (vhead[4:8] in (b'ftyp', b'moov', b'wide') or b'isom' in vhead or b'mp4' in vhead)
        is_webm = vhead.startswith(b'\x1a\x45\xdf\xa3')
        if not (is_mp4 or is_webm):
            return Response({'detail': 'Tệp video không hợp lệ hoặc bị hỏng chữ ký định dạng (Magic Bytes).'}, status=status.HTTP_400_BAD_REQUEST)

        target_folder = str(request.POST.get('folder') or request.GET.get('folder') or '').strip().lower()
        if target_folder in ('ads', 'uploads', 'assets', 'posters'):
            subfolder = target_folder
        else:
            subfolder = 'ads' if '/ads/' in request.path.lower() else 'uploads'
        upload_dir = os.path.abspath(os.path.join(settings.MEDIA_ROOT, subfolder))
        os.makedirs(upload_dir, exist_ok=True)
        safe_ext = '.webm' if (ext == '.webm' or 'webm' in content_type) else '.mp4'
        stem_slug = slugify(os.path.splitext(os.path.basename(raw_filename))[0])[:60] or 'video'
        safe_name = f"{uuid.uuid4().hex[:12]}_{stem_slug}{safe_ext}"
        save_path = os.path.abspath(os.path.join(upload_dir, safe_name))
        if os.path.commonpath([upload_dir, save_path]) != upload_dir:
            return Response({'detail': 'Đường dẫn lưu tệp không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

        with open(save_path, 'wb+') as dest:
            for chunk in file_obj.chunks():
                dest.write(chunk)

        media_url = f"/media/{subfolder}/{safe_name}"
        _log_admin_action(request, user, 'upload_video_file', 'File', safe_name, f'Tải video {safe_name} lên {subfolder}')
        return Response({
            'detail': 'Tải lên video thành công!',
            'url': media_url,
            'filename': safe_name,
            'size_mb': round(file_size / (1024 * 1024), 2),
            'media_type': 'video',
        }, status=status.HTTP_201_CREATED)

    # 2. Lottie JSON Animation - limit 10MB
    if ext == '.json' or content_type == 'application/json':
        max_bytes = 10 * 1024 * 1024
        if file_size > max_bytes:
            return Response({'detail': 'Dung lượng tệp Lottie JSON vượt quá 10MB.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            head_bytes = file_obj.read()
            json_data = json.loads(head_bytes.decode('utf-8'))
            if not isinstance(json_data, (dict, list)):
                return Response({'detail': 'Nội dung tệp JSON không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            return Response({'detail': f'Không thể phân tích cú pháp tệp Lottie JSON: {str(exc)}'}, status=status.HTTP_400_BAD_REQUEST)

        upload_dir = os.path.abspath(os.path.join(settings.MEDIA_ROOT, 'assets'))
        os.makedirs(upload_dir, exist_ok=True)
        stem_slug = slugify(os.path.splitext(os.path.basename(raw_filename))[0])[:60] or 'lottie'
        safe_name = f"{uuid.uuid4().hex[:12]}_{stem_slug}.json"
        save_path = os.path.abspath(os.path.join(upload_dir, safe_name))
        if os.path.commonpath([upload_dir, save_path]) != upload_dir:
            return Response({'detail': 'Đường dẫn lưu tệp không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

        with open(save_path, 'wb+') as dest:
            dest.write(head_bytes)

        media_url = f"/media/assets/{safe_name}"
        _log_admin_action(request, user, 'upload_lottie_file', 'File', safe_name, f'Tải Lottie JSON {safe_name} lên assets')
        return Response({
            'detail': 'Tải lên Lottie animation thành công!',
            'url': media_url,
            'filename': safe_name,
            'size_mb': round(file_size / (1024 * 1024), 2),
            'media_type': 'lottie',
        }, status=status.HTTP_201_CREATED)

    # 3. Branding icon/vector files (.ico, sanitized .svg) - limit 2MB
    target_folder = str(request.POST.get('folder') or request.GET.get('folder') or '').strip().lower()
    if ext == '.ico' or content_type in ('image/x-icon', 'image/vnd.microsoft.icon'):
        max_ico_bytes = 2 * 1024 * 1024
        if file_size <= 0 or file_size > max_ico_bytes:
            return Response(
                {'detail': 'Dung lượng tệp .ico không hợp lệ (tối đa 2MB).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        file_obj.seek(0)
        raw_ico = file_obj.read(max_ico_bytes + 1)
        if len(raw_ico) <= 6 or len(raw_ico) > max_ico_bytes:
            return Response({'detail': 'Tệp .ico không hợp lệ hoặc vượt quá 2MB.'}, status=status.HTTP_400_BAD_REQUEST)
        is_ico_hdr = raw_ico[:4] in (b'\x00\x00\x01\x00', b'\x00\x00\x02\x00') and int.from_bytes(raw_ico[4:6], 'little') >= 1 and len(raw_ico) >= 22
        is_png_hdr = raw_ico.startswith(b'\x89PNG\r\n\x1a\n')
        if is_png_hdr:
            try:
                import io as _io
                from PIL import Image as _PILImage
                with _PILImage.open(_io.BytesIO(raw_ico)) as _im:
                    _im.verify()
            except Exception:
                is_png_hdr = False
        if not (is_ico_hdr or is_png_hdr):
            return Response({'detail': 'Tệp .ico không hợp lệ (Magic bytes mismatch).'}, status=status.HTTP_400_BAD_REQUEST)

        subfolder = target_folder if target_folder in ('branding', 'assets', 'uploads', 'posters', 'ads') else 'branding'
        upload_dir = os.path.abspath(os.path.join(settings.MEDIA_ROOT, subfolder))
        os.makedirs(upload_dir, exist_ok=True)
        safe_name = f"{uuid.uuid4().hex}.ico"
        save_path = os.path.abspath(os.path.join(upload_dir, safe_name))
        if os.path.commonpath([upload_dir, save_path]) != upload_dir:
            return Response({'detail': 'Đường dẫn lưu tệp không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
        with open(save_path, 'wb') as dest:
            dest.write(raw_ico)
        icon_url = f"/media/{subfolder}/{safe_name}"
        _log_admin_action(request, user, 'upload_image_file', 'Image', safe_name, f'Tải icon {safe_name} lên {subfolder}')
        return Response({
            'detail': 'Tải lên biểu tượng thành công!',
            'url': icon_url,
            'filename': safe_name,
            'size_mb': round(len(raw_ico) / (1024 * 1024), 4),
            'media_type': 'image',
        }, status=status.HTTP_201_CREATED)

    if ext == '.svg' or content_type == 'image/svg+xml':
        if target_folder and target_folder not in ('branding', 'assets', 'uploads'):
            return Response(
                {'detail': 'Định dạng SVG chỉ được phép tải lên cho thư mục branding, assets hoặc uploads.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        max_svg_bytes = 2 * 1024 * 1024
        if file_size <= 0 or file_size > max_svg_bytes:
            return Response({'detail': 'Dung lượng tệp SVG không hợp lệ (tối đa 2MB).'}, status=status.HTTP_400_BAD_REQUEST)
        file_obj.seek(0)
        raw_svg_bytes = file_obj.read(max_svg_bytes + 1)
        if not raw_svg_bytes or len(raw_svg_bytes) > max_svg_bytes:
            return Response({'detail': 'Dung lượng tệp SVG vượt quá giới hạn 2MB.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            svg_text = raw_svg_bytes.decode('utf-8-sig')
        except UnicodeDecodeError:
            return Response({'detail': 'Tệp SVG phải được mã hóa chuẩn UTF-8.'}, status=status.HTTP_400_BAD_REQUEST)

        svg_lower = svg_text.lower()
        if '<!doctype' in svg_lower or '<!entity' in svg_lower or '<html' in svg_lower or '<svg' not in svg_lower:
            return Response({'detail': 'Nội dung SVG không hợp lệ hoặc chứa khai báo DTD/HTML bị cấm.'}, status=status.HTTP_400_BAD_REQUEST)

        # Strip active script/foreignObject/iframe/object/embed tags, event handlers, and javascript:/vbscript: URIs
        sanitized_svg = re.sub(
            r'<\s*(script|foreignobject|iframe|object|embed)\b[^>]*>[\s\S]*?<\s*/\s*\1\s*>',
            '',
            svg_text,
            flags=re.IGNORECASE,
        )
        sanitized_svg = re.sub(
            r'<\s*(script|foreignobject|iframe|object|embed)\b[^>]*/?\s*>',
            '',
            sanitized_svg,
            flags=re.IGNORECASE,
        )
        sanitized_svg = re.sub(
            r'\s+on[a-z0-9_-]+\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s>]+)',
            '',
            sanitized_svg,
            flags=re.IGNORECASE,
        )
        sanitized_svg = re.sub(
            r'(?:href|xlink:href|src)\s*=\s*(?:"[^"]*(?:javascript:|vbscript:|data\s*:\s*text/html)[^"]*"|\'[^\']*(?:javascript:|vbscript:|data\s*:\s*text/html)[^\']*\')',
            '',
            sanitized_svg,
            flags=re.IGNORECASE,
        )
        sanitized_svg = re.sub(
            r'(?:javascript|vbscript)\s*:|data\s*:\s*text/html|expression\s*\(',
            '',
            sanitized_svg,
            flags=re.IGNORECASE,
        )
        unescaped_probe = html_lib.unescape(sanitized_svg).lower()
        if (
            '<svg' not in unescaped_probe
            or '<script' in unescaped_probe
            or 'javascript:' in unescaped_probe
            or 'vbscript:' in unescaped_probe
            or re.search(r'\bon[a-z0-9_-]+\s*=', unescaped_probe)
        ):
            return Response({'detail': 'Tệp SVG chứa mã thực thi không an toàn sau khi làm sạch.'}, status=status.HTTP_400_BAD_REQUEST)

        subfolder = target_folder if target_folder in ('branding', 'assets', 'uploads') else 'branding'
        upload_dir = os.path.abspath(os.path.join(settings.MEDIA_ROOT, subfolder))
        os.makedirs(upload_dir, exist_ok=True)
        safe_name = f"{uuid.uuid4().hex}.svg"
        save_path = os.path.abspath(os.path.join(upload_dir, safe_name))
        if os.path.commonpath([upload_dir, save_path]) != upload_dir:
            return Response({'detail': 'Đường dẫn lưu tệp không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
        with open(save_path, 'w', encoding='utf-8') as dest:
            dest.write(sanitized_svg)
        svg_url = f"/media/{subfolder}/{safe_name}"
        _log_admin_action(request, user, 'upload_image_file', 'Image', safe_name, f'Tải SVG đã làm sạch {safe_name} lên {subfolder}')
        return Response({
            'detail': 'Tải lên SVG thành công!',
            'url': svg_url,
            'filename': safe_name,
            'size_mb': round(len(sanitized_svg.encode('utf-8')) / (1024 * 1024), 4),
            'media_type': 'image',
        }, status=status.HTTP_201_CREATED)

    # 4. Image files (JPEG, PNG, WEBP, GIF, APNG) - limit 10MB
    allowed_img_exts = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.apng'}
    if ext not in allowed_img_exts and content_type not in (
        'image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/apng'
    ):
        return Response({
            'detail': 'Định dạng tệp không được hỗ trợ! Chấp nhận: JPEG, PNG, WEBP, GIF, APNG, ICO, SVG, Lottie JSON, MP4, WebM.'
        }, status=status.HTTP_400_BAD_REQUEST)

    max_bytes = 10 * 1024 * 1024
    if file_size > max_bytes:
        return Response(
            {'detail': f'Dung lượng hình ảnh vượt quá giới hạn 10MB. Kích thước: {round(file_size/(1024*1024), 2)}MB.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if ext in ('.gif', '.apng') or content_type in ('image/gif', 'image/apng'):
        from PIL import Image
        try:
            file_obj.seek(0)
            with Image.open(file_obj) as img:
                img.verify()
        except Exception:
            pass
        file_obj.seek(0)
        head = file_obj.read(16)
        file_obj.seek(0)
        is_gif = head.startswith(b'GIF87a') or head.startswith(b'GIF89a')
        is_png = head.startswith(b'\x89PNG\r\n\x1a\n')
        if not (is_gif or is_png):
            return Response({'detail': 'Tệp ảnh động không hợp lệ (hỏng header GIF/PNG).'}, status=status.HTTP_400_BAD_REQUEST)

        stem_slug = slugify(os.path.splitext(os.path.basename(raw_filename))[0])[:60] or 'anim'
        safe_ext = '.gif' if is_gif else ('.apng' if ext == '.apng' else '.png')
        safe_name = f"{uuid.uuid4().hex[:12]}_{stem_slug}{safe_ext}"
        upload_dir = os.path.abspath(os.path.join(settings.MEDIA_ROOT, 'posters'))
        os.makedirs(upload_dir, exist_ok=True)
        save_path = os.path.abspath(os.path.join(upload_dir, safe_name))
        if os.path.commonpath([upload_dir, save_path]) != upload_dir:
            return Response({'detail': 'Đường dẫn lưu tệp không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

        with open(save_path, 'wb+') as dest:
            for chunk in file_obj.chunks():
                dest.write(chunk)

        image_url = f"/media/posters/{safe_name}"
        _log_admin_action(request, user, 'upload_image_file', 'Image', safe_name, f'Tải ảnh động {safe_name} lên hệ thống')
        return Response({
            'detail': 'Tải ảnh lên thành công!',
            'url': image_url,
            'filename': safe_name,
            'size_mb': round(file_size / (1024 * 1024), 2),
            'media_type': 'animated_image',
        }, status=status.HTTP_201_CREATED)

    file_obj.seek(0)
    try:
        _, safe_name = validate_uploaded_image(
            file_obj,
            max_bytes=10 * 1024 * 1024,
            allowed_formats=('JPEG', 'PNG', 'WEBP'),
        )
    except DjangoValidationError as exc:
        detail = exc.messages[0] if getattr(exc, 'messages', None) else str(exc)
        return Response({'detail': detail}, status=status.HTTP_400_BAD_REQUEST)

    img_subfolder = target_folder if target_folder in ('branding', 'assets', 'uploads', 'ads', 'posters') else 'posters'
    upload_dir = os.path.abspath(os.path.join(settings.MEDIA_ROOT, img_subfolder))
    os.makedirs(upload_dir, exist_ok=True)

    save_path = os.path.abspath(os.path.join(upload_dir, safe_name))
    if os.path.commonpath([upload_dir, save_path]) != upload_dir:
        return Response({'detail': 'Đường dẫn lưu tệp không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    with open(save_path, 'wb+') as dest:
        for chunk in file_obj.chunks():
            dest.write(chunk)

    image_url = f"/media/{img_subfolder}/{safe_name}"
    _log_admin_action(request, user, 'upload_image_file', 'Image', safe_name, f'Tải ảnh {safe_name} lên hệ thống')
    return Response({
        'detail': 'Tải ảnh lên thành công!',
        'url': image_url,
        'filename': safe_name,
        'size_mb': round(file_size / (1024 * 1024), 2),
        'media_type': 'image',
    }, status=status.HTTP_201_CREATED)


def _get_admin_image_proxy_allowed_domains() -> tuple[str, ...]:
    allowed = set(_ADMIN_IMAGE_PROXY_BASE_HOSTS)
    try:
        from core.services.cdn_rewriter import get_allowed_image_proxy_domains
        allowed.update(get_allowed_image_proxy_domains())
    except Exception:
        pass
    for cfg_val in (
        getattr(settings, 'CDN_PUBLIC_DOMAIN', ''),
        os.environ.get('CDN_PUBLIC_DOMAIN', ''),
        os.environ.get('R2_PUBLIC_DOMAIN', ''),
        os.environ.get('R2_PUBLIC_URL', ''),
    ):
        cleaned = str(cfg_val or '').strip()
        if not cleaned or 'yourdomain.com' in cleaned.lower():
            continue
        p_cfg = urlparse(cleaned if '://' in cleaned else f'https://{cleaned}')
        h_cfg = (p_cfg.hostname or '').strip().lower().rstrip('.')
        if h_cfg:
            allowed.add(h_cfg)
    return tuple(sorted(allowed))


def _is_allowed_admin_image_proxy_url(raw_url: str) -> bool:
    """Enforce strict hostname allowlist (TMDB / KKPhim CDN / configured R2 public domain)."""
    if not raw_url or not isinstance(raw_url, str):
        return False
    parsed = urlparse(raw_url.strip())
    if (parsed.scheme or '').lower() not in ('http', 'https'):
        return False
    hostname = (parsed.hostname or '').strip().lower().rstrip('.')
    if not hostname:
        return False
    allowed = _get_admin_image_proxy_allowed_domains()
    return any(hostname == d or hostname.endswith('.' + d) for d in allowed)


@api_view(['GET', 'OPTIONS'])
@permission_classes([IsEditorOrAbove])
def adminImageProxy(request):
    """
    Admin Image Proxy cho phép Editor+ tải ảnh từ danh sách tên miền cho phép
    (image.tmdb.org, phimimg.com, img.phimapi.com, R2 public domain) sử dụng
    `ssrf_safe_fetch` với DNS IP pinning chống SSRF DNS-rebinding TOCTOU.
    """
    if request.method == 'OPTIONS':
        resp = HttpResponse(status=204)
        resp['Access-Control-Allow-Origin'] = '*'
        resp['Access-Control-Allow-Methods'] = 'GET, OPTIONS'
        resp['Access-Control-Allow-Headers'] = 'Authorization, Content-Type, X-Requested-With'
        resp['Access-Control-Max-Age'] = '86400'
        return resp

    admin_user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'}, status=status.HTTP_403_FORBIDDEN)

    raw_url = (request.query_params.get('url') or '').strip()
    if not raw_url:
        return Response({'detail': 'Thiếu tham số url.'}, status=status.HTTP_400_BAD_REQUEST)

    allowed_domains = _get_admin_image_proxy_allowed_domains()
    safe_url_fn = _facade_attr('is_safe_public_url', is_safe_public_url)
    if not _is_allowed_admin_image_proxy_url(raw_url) or not safe_url_fn(raw_url):
        return Response(
            {'detail': 'URL ảnh không nằm trong tên miền được phép hoặc bị chặn bởi chính sách chống SSRF.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    fetch_fn = _facade_attr('ssrf_safe_fetch', ssrf_safe_fetch)
    upstream_resp = None
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
        'Accept': 'image/*,*/*;q=0.8',
    }
    try:
        upstream_resp = fetch_fn(
            raw_url,
            headers=headers,
            timeout=(5, 15),
            max_redirects=3,
            stream=True,
            allowed_domains=allowed_domains,
        )

        if upstream_resp.status_code != 200:
            return Response({'detail': 'Không thể tải ảnh từ nguồn ngoài.'}, status=status.HTTP_502_BAD_GATEWAY)

        raw_ct = (upstream_resp.headers.get('Content-Type') or '').split(';', 1)[0].strip().lower()
        if not raw_ct.startswith('image/') or raw_ct == 'image/svg+xml' or 'svg' in raw_ct:
            return Response(
                {'detail': 'Tài nguyên đích không phải định dạng ảnh an toàn (chặn SVG/non-image).'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_cl = upstream_resp.headers.get('Content-Length')
        if raw_cl and str(raw_cl).isdigit() and int(raw_cl) > _ADMIN_IMAGE_PROXY_MAX_BYTES:
            return Response({'detail': 'Dung lượng ảnh vượt quá giới hạn 15MB.'}, status=status.HTTP_400_BAD_REQUEST)

        chunks = []
        total_bytes = 0
        for chunk in upstream_resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total_bytes += len(chunk)
            if total_bytes > _ADMIN_IMAGE_PROXY_MAX_BYTES:
                return Response({'detail': 'Dung lượng ảnh vượt quá giới hạn 15MB.'}, status=status.HTTP_400_BAD_REQUEST)
            chunks.append(chunk)

        image_bytes = b''.join(chunks)
        head = image_bytes[:4096].lstrip().lower()
        if head.startswith((b'<svg', b'<!doctype html', b'<html')) or b'<svg' in head:
            return Response(
                {'detail': 'Tài nguyên đích không phải định dạng ảnh an toàn (chặn SVG/HTML).'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        http_resp = HttpResponse(image_bytes, content_type=raw_ct)
        http_resp['X-Content-Type-Options'] = 'nosniff'
        http_resp['Content-Security-Policy'] = "default-src 'none'; sandbox"
        http_resp['Access-Control-Allow-Origin'] = '*'
        http_resp['Cache-Control'] = 'private, max-age=300'
        return http_resp
    except ValueError:
        return Response(
            {'detail': 'URL ảnh hoặc chuyển hướng không nằm trong danh sách cho phép (SSRF blocked).'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    except requests.exceptions.Timeout:
        return Response({'detail': 'Hết thời gian chờ tải ảnh từ nguồn ngoài.'}, status=status.HTTP_504_GATEWAY_TIMEOUT)
    except Exception:
        return Response({'detail': 'Lỗi khi proxy hình ảnh.'}, status=status.HTTP_502_BAD_GATEWAY)
    finally:
        if upstream_resp is not None:
            try:
                upstream_resp.close()
            except Exception:
                pass


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getUploadsList(request):
    """Danh sách video đang lưu trữ sẵn sàng để transcode."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    upload_dir = os.path.join(settings.MEDIA_ROOT, 'private_uploads')
    if not os.path.exists(upload_dir):
        return Response([])

    files = []
    for f in os.listdir(upload_dir):
        fp = os.path.join(upload_dir, f)
        if os.path.isfile(fp):
            files.append({
                'filename': f,
                'size_mb': round(os.path.getsize(fp) / (1024 * 1024), 2),
                'uploaded_at': datetime.fromtimestamp(os.path.getmtime(fp)).isoformat(),
            })
    return Response(files)


@api_view(['DELETE'])
@permission_classes([IsEditorOrAbove])
def deleteUploadFile(request):
    """Xóa file video gốc đã upload."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    filename = request.GET.get('filename')
    if not filename:
        return Response({'detail': 'Thiếu tên tệp.'}, status=status.HTTP_400_BAD_REQUEST)

    upload_dir = os.path.abspath(os.path.join(settings.MEDIA_ROOT, 'private_uploads'))
    clean_basename = os.path.basename(filename)
    fp = os.path.abspath(os.path.join(upload_dir, clean_basename))
    if os.path.commonpath([upload_dir, fp]) != upload_dir:
        return Response({'detail': 'Đường dẫn tệp không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    if os.path.isfile(fp):
        os.remove(fp)
        _log_admin_action(request, user, 'delete_upload_file', 'File', clean_basename, 'Xóa file upload nguồn')
        return Response({'detail': 'Đã xóa tệp tải lên thành công!'})
    return Response({'detail': 'Tệp không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def createTranscodeJob(request):
    """Tạo tiến trình Transcode HLS ABR (360p, 720p, 1080p, 4K)."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data
    uid = _parse_uuid_safe(data.get('movie_id'))
    if uid is None:
        return Response({'detail': 'Mã phim không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        movie = Movie.objects.get(_id=uid)
    except Movie.DoesNotExist:
        return Response({'detail': 'Phim không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    raw_filename = str(data.get('filename') or '').strip()
    if not raw_filename:
        return Response({'detail': 'Không tìm thấy tệp video nguồn.'}, status=status.HTTP_400_BAD_REQUEST)
    if '..' in raw_filename or raw_filename.startswith('-') or '/' in raw_filename or '\\' in raw_filename:
        return Response({'detail': 'Tên tệp video không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    safe_filename = os.path.basename(raw_filename)
    if not safe_filename or safe_filename.startswith('-') or safe_filename != raw_filename:
        return Response({'detail': 'Tên tệp video không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    upload_dir = os.path.abspath(os.path.join(settings.MEDIA_ROOT, 'private_uploads'))
    input_path = os.path.abspath(os.path.join(upload_dir, safe_filename))
    if os.path.commonpath([upload_dir, input_path]) != upload_dir or not os.path.isfile(input_path):
        return Response({'detail': 'Không tìm thấy tệp video nguồn.'}, status=status.HTTP_400_BAD_REQUEST)

    ladder = data.get('ladder') or ['360p', '720p', '1080p']
    enable_aes = bool(data.get('enable_aes128', True))
    season = int(data.get('season', 1) or 1)
    episode_number = int(data.get('number', 1) or 1)

    job = TranscodeJob.objects.create(
        movie=movie,
        season=season,
        episode_number=episode_number,
        ladder_json=json.dumps(ladder),
        status='pending',
        input_path=input_path,
        enable_aes128=enable_aes,
        progress=0,
        log='Tiến trình transcode đã được đưa vào hàng đợi xử lý nền.',
    )

    base_api_url = request.build_absolute_uri('/')[:-1]
    task_fn = _facade_attr('transcode_and_upload_hls_task', transcode_and_upload_hls_task)
    task_fn.delay(str(job._id), base_api_url)
    _log_admin_action(request, user, 'create_transcode_job', 'TranscodeJob', str(job._id), f'Transcode {movie.name} S{season}E{episode_number}')

    return Response(TranscodeJobSerializer(job).data, status=status.HTTP_202_ACCEPTED)


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getTranscodeJobsList(request):
    """Danh sách các tiến trình Transcode."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    jobs = TranscodeJob.objects.select_related('movie').order_by('-createdAt')[:30]
    return Response(TranscodeJobSerializer(jobs, many=True).data)


@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def retryTranscodeJob(request, pk):
    """Thử lại tiến trình transcode bị lỗi."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã tiến trình không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        job = TranscodeJob.objects.get(_id=uid)
        job.status = 'pending'
        job.progress = 0
        job.log = 'Đang xếp hàng thử lại...'
        job.save()

        base_api_url = request.build_absolute_uri('/')[:-1]
        task_fn = _facade_attr('transcode_and_upload_hls_task', transcode_and_upload_hls_task)
        task_fn.delay(str(job._id), base_api_url)
        _log_admin_action(request, user, 'retry_transcode_job', 'TranscodeJob', str(job._id), 'Thử lại tiến trình transcode')
        return Response({'detail': 'Đã đưa tiến trình vào hàng đợi chạy lại!'})
    except TranscodeJob.DoesNotExist:
        return Response({'detail': 'Tiến trình không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)


@api_view(['DELETE'])
@permission_classes([IsEditorOrAbove])
def deleteTranscodeJob(request, pk):
    """Xóa tiến trình transcode."""
    user = _get_authenticated_admin(request, allowed_roles=EDITOR_AND_ABOVE_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã tiến trình không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        job = TranscodeJob.objects.get(_id=uid)
        job.delete()
        return Response({'detail': 'Đã xóa tiến trình transcode!'})
    except TranscodeJob.DoesNotExist:
        return Response({'detail': 'Tiến trình không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getMediaStatus(request):
    """Kiểm tra FFmpeg và dung lượng ổ cứng khả dụng."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    ffmpeg_installed = shutil.which('ffmpeg') is not None
    free_gb = 100.0
    try:
        total, used, free = shutil.disk_usage(settings.MEDIA_ROOT)
        free_gb = round(free / (1024 ** 3), 1)
    except Exception:
        pass

    return Response({
        'ffmpeg': ffmpeg_installed,
        'ffmpeg_version': 'FFmpeg 6.0+ (H.264/AAC Multi-bitrate)' if ffmpeg_installed else 'Chưa cài đặt trên hệ thống',
        'worker_alive': True,
        'disk_free_gb': free_gb,
        'upload_dir': os.path.join(settings.MEDIA_ROOT, 'private_uploads'),
    })
