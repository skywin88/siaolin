import logging
import os
import secrets
from typing import Any

from celery import shared_task
from django.db import close_old_connections, transaction

from core.cache_keys import invalidate_hero_caches, invalidate_movie_caches
from core.models import Episode, HeroBannerItem, PreviewTrimJob, ServerNode, TranscodeJob
from core.services.security import safe_delete_preview_file
from core.services.storage_service import S3R2StorageService
from core.services.transcoder import FFmpegHLSTranscoder

from ._shared import _facade_attr, single_flight_cache_lock

logger = logging.getLogger('core.tasks')


@shared_task(name='core.tasks.transcode_and_upload_hls_task', bind=True, soft_time_limit=1800, time_limit=1900)
def transcode_and_upload_hls_task(self, job_id: str, base_api_url: str = 'http://localhost:8000'):
    job = TranscodeJob.objects.get(_id=job_id)
    movie = job.movie
    try:
        job.status = 'processing'
        job.progress = 20
        job.save()

        transcoder_cls = _facade_attr('FFmpegHLSTranscoder', FFmpegHLSTranscoder)
        transcoder = transcoder_cls(
            movie_id=str(movie._id),
            episode_number=job.episode_number,
            enable_aes128=job.enable_aes128,
        )
        result = transcoder.transcode(job.input_path, base_api_url=base_api_url)

        job.status = 'uploading'
        job.progress = 75
        job.save()

        storage_cls = _facade_attr('S3R2StorageService', S3R2StorageService)
        storage = storage_cls()
        remote_prefix = f"movies/{movie._id}/ep_{job.episode_number}"
        master_url = storage.upload_hls_directory(result['output_dir'], remote_prefix)

        movie.hls_url = master_url
        movie.stream_type = 'hls'
        movie.is_encrypted = result['is_encrypted']
        movie.encryption_key_hex = result['encryption_key_hex']
        movie.encryption_iv_hex = result['encryption_iv_hex']
        movie.save()

        server_label = 'Cloudflare R2 VIP (ABR)' if storage.enabled else 'Máy Chủ Nội Bộ VIP (ABR)'
        active_node = (
            ServerNode.objects.filter(is_active=True).order_by('priority', 'createdAt').first()
            or ServerNode.ensure_server_1()
        )
        ep_slug = f'tap-{job.episode_number}'
        ep_audio_type = 'Vietsub'
        Episode.objects.update_or_create(
            movie=movie,
            server_node=active_node,
            audio_type=ep_audio_type,
            season=job.season,
            slug=ep_slug,
            defaults={
                'number': job.episode_number,
                'name': f'Tập {job.episode_number}',
                'server_name': server_label,
                'server_kind': 'vip',
                'stream_type': 'hls',
                'hls_url': master_url,
                'raw_m3u8_url': master_url if '.m3u8' in str(master_url or '').lower() else '',
                'url': master_url,
                'encryption_key_hex': result.get('encryption_key_hex'),
                'encryption_iv_hex': result.get('encryption_iv_hex'),
                'is_active': True,
                'is_manual': True,
            },
        )
        Episode.objects.filter(
            movie=movie,
            season=job.season,
            number=job.episode_number,
        ).update(
            encryption_key_hex=result.get('encryption_key_hex'),
            encryption_iv_hex=result.get('encryption_iv_hex'),
        )

        job.output_hls_url = master_url
        job.status = 'completed'
        job.progress = 100
        job.save()

        _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(
            movie_id=str(movie._id),
            slug=movie.slug,
            bump_catalog=True,
        )
        return {'status': 'completed', 'master_url': master_url}
    except Exception as exc:
        logger.exception("transcode_and_upload_hls_task failed for job %s: %s", job_id, exc)
        job.status = 'failed'
        job.log = str(exc)
        job.save()
        raise


@shared_task(name='core.tasks.trim_hero_preview_celery_task', bind=True, soft_time_limit=150, time_limit=180)
def trim_hero_preview_celery_task(self, job_id: str):
    """Tác vụ Celery cắt video preview hero banner."""
    from core.services.ffmpeg_trimmer import process_preview_trim_job_async
    return process_preview_trim_job_async(job_id)


@shared_task(name='core.tasks.process_uploaded_hero_preview_task', bind=True, soft_time_limit=150, time_limit=180)
def process_uploaded_hero_preview_task(self, job_id: str, temp_file_path: str) -> dict[str, Any]:
    """
    Xử lý bất đồng bộ file video preview tải lên từ Admin (FFprobe + FFmpeg + R2 upload)
    thay vì chặn luồng HTTP worker.
    """
    close_old_connections()
    try:
        from core.services.ffmpeg_trimmer import process_uploaded_preview_from_path

        job = PreviewTrimJob.objects.filter(id=job_id).first()
        if job is None:
            logger.error("process_uploaded_hero_preview_task: PreviewTrimJob %s not found.", job_id)
            return {'status': 'not_found', 'job_id': str(job_id)}

        if job.status == 'COMPLETED' and job.output_url:
            return {'status': 'COMPLETED', 'job_id': str(job_id), 'output_url': job.output_url}

        job.status = 'PROCESSING'
        job.save(update_fields=['status', 'updated_at'])

        try:
            final_filename, output_url = process_uploaded_preview_from_path(temp_file_path)

            with transaction.atomic():
                hero_item = HeroBannerItem.objects.select_for_update().get(pk=job.hero_item_id)
                old_filename = hero_item.preview_file_name

                hero_item.preview_file_name = final_filename
                hero_item.preview_video_url = output_url
                hero_item.video_url = output_url
                hero_item.preview_start_sec = 0.0
                hero_item.preview_duration_sec = 0.0
                hero_item.save(update_fields=[
                    'preview_file_name',
                    'preview_video_url',
                    'video_url',
                    'preview_start_sec',
                    'preview_duration_sec',
                    'updated_at',
                ])

                job.status = 'COMPLETED'
                job.output_url = output_url
                job.error_message = ''
                job.save(update_fields=['status', 'output_url', 'error_message', 'updated_at'])

                delete_fn = _facade_attr('safe_delete_preview_file', safe_delete_preview_file)
                inv_hero_fn = _facade_attr('invalidate_hero_caches', invalidate_hero_caches)
                if old_filename and old_filename != final_filename:
                    transaction.on_commit(lambda fname=old_filename: delete_fn(fname))
                transaction.on_commit(inv_hero_fn)

            return {
                'status': 'COMPLETED',
                'job_id': str(job_id),
                'filename': final_filename,
                'output_url': output_url,
            }
        except Exception as exc:
            logger.error("process_uploaded_hero_preview_task %s failed: %s", job_id, exc, exc_info=True)
            job.status = 'FAILED'
            job.error_message = str(exc)[:1000]
            job.save(update_fields=['status', 'error_message', 'updated_at'])
            return {'status': 'FAILED', 'job_id': str(job_id), 'error': str(exc)[:300]}
    finally:
        if temp_file_path and os.path.isfile(temp_file_path):
            try:
                os.remove(temp_file_path)
            except OSError as exc:
                logger.warning("Failed removing staged upload temp file %s: %s", temp_file_path, exc)
        close_old_connections()


@shared_task(name='core.tasks.build_hero_video_r2_task', bind=True, soft_time_limit=420, time_limit=480)
def build_hero_video_r2_task(self, hero_item_id: str, force: bool = False) -> dict[str, Any]:
    """
    Kết nối pipeline tạo video Hero Banner MP4 (yt-dlp + cropdetect + H.264 + Cloudflare R2)
    vào Celery với khóa đơn luồng phân tán (single-flight lock, max_workers=1 CPU safety).
    """
    clean_id = str(hero_item_id or '').strip()
    if not clean_id:
        return {'status': 'invalid', 'error': 'Missing hero_item_id'}

    if not force:
        item = HeroBannerItem.objects.filter(_id=clean_id).only(
            'hero_video_status', 'hero_video_desktop_url', 'hero_video_mobile_url'
        ).first()
        if (
            item is not None
            and item.hero_video_status == 'READY'
            and item.hero_video_desktop_url
            and item.hero_video_mobile_url
        ):
            return {
                'status': 'already_ready',
                'hero_item_id': clean_id,
                'desktop_url': item.hero_video_desktop_url,
                'mobile_url': item.hero_video_mobile_url,
            }

    global_lock_key = 'hero_video_build_single_flight_lock'
    lock_owner = f"{clean_id}:{secrets.token_hex(6)}"
    with single_flight_cache_lock(global_lock_key, lock_owner, timeout=480) as acquired:
        if not acquired:
            logger.info("build_hero_video_r2_task skipped for %s: single-flight lock busy.", clean_id)
            return {'status': 'locked', 'hero_item_id': clean_id}

        try:
            from core.services import hero_video_pipeline
            return hero_video_pipeline.process_hero_item_video(clean_id)
        except Exception as exc:
            logger.exception("build_hero_video_r2_task failed for %s: %s", clean_id, exc)
            return {'status': 'FAILED', 'success': False, 'hero_item_id': clean_id, 'error': str(exc)}


@shared_task(name='core.tasks.scan_hero_movie_task', soft_time_limit=60, time_limit=90)
def scan_hero_movie_task(movie_id: str):
    """Tác vụ Celery quét và tính điểm chất lượng backdrop cho phim."""
    from core.services.image_quality import scan_single_movie_backdrop
    return scan_single_movie_backdrop(movie_id)


@shared_task(name='core.tasks.run_auto_scan_batch_task', soft_time_limit=600, time_limit=660)
def run_auto_scan_batch_task(batch_size: int = 40):
    """Tác vụ Celery quét hàng loạt backdrop phim chất lượng Hero."""
    from core.services.hero_scanner import run_auto_scan_batch
    return run_auto_scan_batch(batch_size=batch_size)
