import logging
import os
import uuid

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers, status
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from core.cache_keys import invalidate_hero_caches
from core.models import Episode, HeroBannerItem, Movie, PreviewTrimJob
from core.permissions import IsEditorOrAbove, authenticate_request_user
from core.services.ffmpeg_trimmer import (
    dispatch_preview_trim_job,
    get_hero_previews_dir,
    process_uploaded_preview,
)
from core.services.security import safe_delete_preview_file, validate_safe_stream_url
from core.tasks import process_uploaded_hero_preview_task, trim_hero_preview_celery_task
from core.views.admin_suite_views import _log_admin_action
from core.views.hero_banner_views import _invalidate_hero_and_bump_version

logger = logging.getLogger('core.hero_preview')

_MAX_PREVIEW_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
_ALLOWED_PREVIEW_EXTS = frozenset({'.mp4', '.webm', '.mov', '.mkv'})


def _sanitize_trim_job_error(job: PreviewTrimJob) -> str:
    """Trả về thông báo lỗi chung an toàn, tuyệt đối không rò rỉ raw FFmpeg stderr hay đường dẫn máy chủ."""
    if job.status != 'FAILED':
        return ''
    raw = (job.error_message or '').lower()
    if not raw:
        return 'Không thể cắt video preview. Vui lòng thử lại.'
    if 'timeout' in raw or 'timed out' in raw:
        return 'Quá thời gian xử lý video preview. Vui lòng thử lại hoặc chọn nguồn phát khác.'
    if 'không hợp lệ' in raw or 'quá nhỏ' in raw:
        return 'Video preview đầu ra không hợp lệ. Vui lòng kiểm tra thời lượng hoặc nguồn phát.'
    if 'ssrf' in raw or 'giao thức' in raw or 'tên miền' in raw or 'không được phép' in raw:
        return 'Nguồn video không hợp lệ hoặc không được phép truy cập.'
    return 'Không thể xử lý cắt video preview từ nguồn đã chọn. Vui lòng kiểm tra nguồn phát và thử lại.'


def _dispatch_trim_celery_job(job_id: str):
    """Dispatch preview trim job through Celery (with ffmpeg_trimmer dispatch compatibility)."""
    try:
        return dispatch_preview_trim_job(str(job_id))
    except Exception:
        return trim_hero_preview_celery_task.delay(str(job_id))


# --------------------------------------------------------------------------
# Serializers
# --------------------------------------------------------------------------
class HeroPreviewTrimSerializer(serializers.Serializer):
    hero_item_id = serializers.UUIDField(required=True)
    source_url = serializers.CharField(max_length=1000, required=True)
    start_sec = serializers.FloatField(default=0.0, min_value=0.0, required=False)
    duration_sec = serializers.FloatField(default=20.0, min_value=5.0, max_value=30.0, required=False)

    def validate_source_url(self, value):
        return validate_safe_stream_url(value)

    def validate_hero_item_id(self, value):
        if not HeroBannerItem.objects.filter(_id=value).exists():
            raise serializers.ValidationError("HeroBannerItem không tồn tại.")
        return value


class PreviewTrimJobStatusSerializer(serializers.ModelSerializer):
    job_id = serializers.UUIDField(source='id', read_only=True)
    error_message = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = PreviewTrimJob
        fields = ['job_id', 'status', 'output_url', 'error_message', 'updated_at']

    def get_error_message(self, obj):
        return _sanitize_trim_job_error(obj)


# --------------------------------------------------------------------------
# 1. GET Movie Sources & Episodes
# --------------------------------------------------------------------------
@api_view(['GET'])
@permission_classes([IsEditorOrAbove])
def get_movie_sources_for_preview(request, movie_id: str):
    """
    GET /api/admin-suite/hero-preview/movie-sources/<str:movie_id>/
    Trả về danh sách các tập và máy chủ nguồn của bộ phim, ưu tiên các luồng trực tiếp (.m3u8, .mp4).
    """
    try:
        movie = Movie.objects.get(_id=movie_id)
    except (Movie.DoesNotExist, ValueError, DjangoValidationError):
        movie = Movie.objects.filter(slug=movie_id).first()
        if not movie:
            return Response({'detail': 'Bộ phim không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    episodes = Episode.objects.filter(movie=movie, is_active=True).order_by('season', 'number', 'priority')

    direct_extensions = ('.m3u8', '.mp4')

    def is_direct(stream_url: str, stream_type: str) -> bool:
        if not stream_url:
            return False
        clean = stream_url.split('?')[0].lower()
        return clean.endswith(direct_extensions) or stream_type in ('hls', 'mp4')

    movie_direct_sources = []
    if movie.hls_url:
        movie_direct_sources.append({
            'source_label': 'Movie Direct HLS',
            'stream_type': 'hls',
            'url': movie.hls_url,
            'is_direct': True,
        })
    if movie.url and movie.url != movie.hls_url:
        movie_direct_sources.append({
            'source_label': 'Movie Direct Video',
            'stream_type': movie.stream_type or 'mp4',
            'url': movie.url,
            'is_direct': is_direct(movie.url, movie.stream_type),
        })

    episodes_data = []
    for ep in episodes:
        best_url = ep.hls_url or ep.raw_m3u8_url or ep.url or ''
        ep_is_direct = is_direct(best_url, ep.stream_type)

        episodes_data.append({
            'id': str(ep._id),
            'season': ep.season,
            'number': ep.number,
            'name': ep.name or f"Tập {ep.number}",
            'server_name': ep.server_name or 'Default Server',
            'server_kind': ep.server_kind,
            'stream_type': ep.stream_type,
            'url': ep.url or '',
            'hls_url': ep.hls_url or '',
            'raw_m3u8_url': ep.raw_m3u8_url or '',
            'playable_url': best_url,
            'is_direct_stream': ep_is_direct,
        })

    episodes_data.sort(key=lambda x: (not x['is_direct_stream'], x['season'], x['number']))

    return Response({
        'movie_id': str(movie._id),
        'movie_name': movie.name,
        'movie_slug': movie.slug,
        'backdrop_url': movie.backdrop_url or '',
        'poster_url': movie.poster_url or '',
        'movie_direct_sources': movie_direct_sources,
        'episodes': episodes_data,
        'total_episodes': len(episodes_data),
    }, status=status.HTTP_200_OK)


# --------------------------------------------------------------------------
# 2. POST Trim Request
# --------------------------------------------------------------------------
@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
def create_trim_job(request):
    """
    POST /api/admin-suite/hero-preview/trim/
    Tạo job cắt video preview nền cho slide Hero Banner và đẩy sang Celery (`trim_hero_preview_celery_task`).
    """
    admin_user, _ = authenticate_request_user(request)

    serializer = HeroPreviewTrimSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data

    hero_item_id = data['hero_item_id']
    source_url = data['source_url']
    start_sec = data.get('start_sec', 0.0)
    duration_sec = data.get('duration_sec', 20.0)

    with transaction.atomic():
        try:
            hero_item = HeroBannerItem.objects.select_for_update().get(_id=hero_item_id)
        except HeroBannerItem.DoesNotExist:
            return Response({'detail': 'Slide banner không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

        active_job = PreviewTrimJob.objects.filter(
            hero_item=hero_item,
            status__in=['PENDING', 'PROCESSING'],
        ).first()

        if active_job:
            return Response(
                {
                    'detail': 'Slide này đang có tiến trình xử lý video preview, vui lòng đợi hoàn tất.',
                    'job_id': str(active_job.id),
                    'status': active_job.status,
                },
                status=status.HTTP_409_CONFLICT,
            )

        job = PreviewTrimJob.objects.create(
            hero_item=hero_item,
            source_url=source_url,
            start_sec=start_sec,
            duration_sec=duration_sec,
            status='PENDING',
        )

        transaction.on_commit(lambda j_id=str(job.id): _dispatch_trim_celery_job(j_id))

    _log_admin_action(
        request,
        admin_user,
        action='CREATE_HERO_PREVIEW_TRIM_JOB',
        target_model='HeroBannerItem',
        target_id=str(hero_item._id),
        details=f"Queued trim job {job.id} (start={start_sec}s, duration={duration_sec}s)",
    )

    return Response({
        'job_id': str(job.id),
        'status': job.status,
        'message': 'Đã tiếp nhận yêu cầu cắt preview video.',
    }, status=status.HTTP_202_ACCEPTED)


# --------------------------------------------------------------------------
# 3. GET Job Status
# --------------------------------------------------------------------------
@api_view(['GET'])
@permission_classes([IsEditorOrAbove])
def get_trim_job_status(request, job_id: uuid.UUID):
    """
    GET /api/admin-suite/hero-preview/jobs/<uuid:job_id>/
    Trả về tiến độ và kết quả của tác vụ cắt/tải video preview.
    """
    try:
        job = PreviewTrimJob.objects.get(id=job_id)
    except (PreviewTrimJob.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'Không tìm thấy tác vụ xử lý.'}, status=status.HTTP_404_NOT_FOUND)

    return Response({
        'job_id': str(job.id),
        'status': job.status,
        'output_url': job.output_url,
        'error_message': _sanitize_trim_job_error(job),
        'updated_at': job.updated_at,
    }, status=status.HTTP_200_OK)


# --------------------------------------------------------------------------
# 4. POST Upload Preview Video (Async Celery 202 Delegation — Zero sync FFmpeg)
# --------------------------------------------------------------------------
@api_view(['POST'])
@permission_classes([IsEditorOrAbove])
@parser_classes([MultiPartParser, FormParser])
def upload_hero_preview_file(request):
    """
    POST /api/admin-suite/hero-preview/upload/
    Xác thực sơ bộ tệp tải lên (<= 25MB, đuôi hợp lệ), lưu tạm an toàn trên đĩa,
    tạo PreviewTrimJob(status='PENDING'), đẩy sang Celery `process_uploaded_hero_preview_task.delay(...)`
    và phản hồi ngay lập tức 202 Accepted (không chạy FFmpeg đồng bộ trong HTTP worker).
    """
    admin_user, _ = authenticate_request_user(request)

    hero_item_id = request.data.get('hero_item_id')
    if not hero_item_id:
        return Response({'detail': 'Thiếu tham số hero_item_id.'}, status=status.HTTP_400_BAD_REQUEST)

    uploaded_file = request.FILES.get('file')
    if not uploaded_file:
        return Response({'detail': 'Vui lòng đính kèm tệp video (file).'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        hero_item = HeroBannerItem.objects.get(_id=hero_item_id)
    except (HeroBannerItem.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'HeroBannerItem không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    file_size = getattr(uploaded_file, 'size', None)
    if file_size is not None and file_size > _MAX_PREVIEW_UPLOAD_BYTES:
        return Response(
            {'detail': 'File video vượt quá giới hạn cho phép (tối đa 25MB).'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    orig_name = os.path.basename(str(getattr(uploaded_file, 'name', '') or ''))
    ext = os.path.splitext(orig_name)[1].lower()
    if ext not in _ALLOWED_PREVIEW_EXTS:
        return Response(
            {'detail': f"Định dạng '{ext}' không được hỗ trợ. Chỉ chấp nhận: {', '.join(sorted(_ALLOWED_PREVIEW_EXTS))}."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    output_dir = get_hero_previews_dir()
    staged_filename = f".in_upload_{uuid.uuid4().hex}{ext}"
    temp_path = os.path.join(output_dir, staged_filename)

    total_written = 0
    try:
        with open(temp_path, 'wb') as dst:
            for chunk in uploaded_file.chunks():
                if not chunk:
                    continue
                total_written += len(chunk)
                if total_written > _MAX_PREVIEW_UPLOAD_BYTES:
                    dst.close()
                    if os.path.exists(temp_path):
                        os.remove(temp_path)
                    return Response(
                        {'detail': 'File video vượt quá giới hạn cho phép (tối đa 25MB).'},
                        status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    )
                dst.write(chunk)
    except OSError as exc:
        logger.error("Failed staging uploaded hero preview file: %s", exc)
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        return Response({'detail': 'Không thể lưu tệp tải lên tạm thời.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    with transaction.atomic():
        locked_item = HeroBannerItem.objects.select_for_update().get(_id=hero_item._id)
        job = PreviewTrimJob.objects.create(
            hero_item=locked_item,
            source_url=f"https://upload.local/{staged_filename}",
            start_sec=0.0,
            duration_sec=0.0,
            status='PENDING',
        )

        def _enqueue_upload_task(j_id=str(job.id), tp=temp_path):
            try:
                process_uploaded_hero_preview_task.delay(j_id, tp)
            except Exception as exc:
                logger.warning("Celery process_uploaded_hero_preview_task.delay failed for %s: %s", j_id, exc)

        transaction.on_commit(_enqueue_upload_task)

    _log_admin_action(
        request,
        admin_user,
        action='UPLOAD_HERO_PREVIEW_VIDEO',
        target_model='HeroBannerItem',
        target_id=str(hero_item._id),
        details=f"Queued async preview upload job {job.id} ({staged_filename})",
    )

    return Response({
        'job_id': str(job.id),
        'status': job.status,
        'message': 'Đã tiếp nhận tệp video preview và đưa vào hàng đợi xử lý nền.',
    }, status=status.HTTP_202_ACCEPTED)


# --------------------------------------------------------------------------
# 5. DELETE Hero Preview Video
# --------------------------------------------------------------------------
@api_view(['DELETE'])
@permission_classes([IsEditorOrAbove])
def delete_hero_preview(request, hero_item_id: str):
    """
    DELETE /api/admin-suite/hero-preview/<str:hero_item_id>/
    Xóa video preview khỏi banner và xóa file vật lý trên đĩa.
    """
    admin_user, _ = authenticate_request_user(request)

    try:
        hero_item = HeroBannerItem.objects.get(_id=hero_item_id)
    except (HeroBannerItem.DoesNotExist, ValueError, DjangoValidationError):
        return Response({'detail': 'HeroBannerItem không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    with transaction.atomic():
        locked_item = HeroBannerItem.objects.select_for_update().get(_id=hero_item._id)
        old_filename = locked_item.preview_file_name

        locked_item.preview_video_url = ""
        locked_item.video_url = ""
        locked_item.preview_file_name = ""
        locked_item.preview_start_sec = 0.0
        locked_item.preview_duration_sec = 20.0
        locked_item.save(update_fields=[
            'preview_video_url',
            'video_url',
            'preview_file_name',
            'preview_start_sec',
            'preview_duration_sec',
            'updated_at',
        ])

        if old_filename:
            transaction.on_commit(lambda fname=old_filename: safe_delete_preview_file(fname))

    invalidate_hero_caches()
    _invalidate_hero_and_bump_version()
    _log_admin_action(
        request,
        admin_user,
        action='DELETE_HERO_PREVIEW_VIDEO',
        target_model='HeroBannerItem',
        target_id=str(hero_item._id),
        details=f"Deleted preview video: {old_filename or 'none'}",
    )

    return Response({
        'success': True,
        'message': 'Đã xóa video preview thành công.',
    }, status=status.HTTP_200_OK)
