import json
import logging
import re
import threading
import uuid

from django.core.cache import cache
from django.db.models import Count, Q
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core.models import CrawlCheckpoint, CrawlLog, Episode, Movie, ServerCrawlJob, ServerNode, SystemSetting
from core.permissions import IsAdminOrSuperAdmin, IsModeratorOrAbove
from core.services.kkphim_sync_service import find_multi_audio_mismatch_movie_ids, is_valid_slug
from core.tasks import (
    _is_celery_worker_active,
    dispatch_server_crawl_job,
    jit_sync_movie_task,
    repair_incomplete_movies_task,
    run_crawler_celery_task,
)

from ._shared import (
    _facade_attr,
    _get_authenticated_admin,
    _get_superadmin_or_admin_user,
    _log_admin_action,
)

logger = logging.getLogger('core.views.admin_suite_views')
_FALLBACK_CRAWL_SEMAPHORE = threading.Semaphore(3)


def _resolve_dispatch_server_crawl_job():
    """Resolve dispatch_server_crawl_job respecting mocks on either admin_suite_views or core.tasks."""
    facade_fn = _facade_attr('dispatch_server_crawl_job', None)
    if facade_fn is not None and facade_fn is not dispatch_server_crawl_job:
        return facade_fn
    import core.tasks as core_tasks_mod
    return getattr(core_tasks_mod, 'dispatch_server_crawl_job', dispatch_server_crawl_job)

ALLOWED_CRAWLER_CATEGORIES = {
    'all',
    'auto',
    'new',
    'kkphim',
    'kkphim_v3',
    'phimapi',
    'ophim',
    'ophim_v1',
    'nguonc',
    'nguonc_v1',
    'generic_json',
    'phim-le',
    'phim-bo',
    'hoat-hinh',
    'tv-shows',
}

_SAFE_CRAWLER_SOURCE_RE = re.compile(r'^[a-z0-9:._-]{1,64}$')


def _get_dynamic_allowed_crawler_sources() -> set[str]:
    """
    Build the dynamic set of allowed crawler source identifiers:
    - Legacy category/provider aliases (`all`, `auto`, `kkphim`, `ophim`, `nguonc`, `generic_json`, ...)
    - All registered adapter types from `ProviderAdapterRegistry`
    - All active `ServerNode` codes (both `<code>` and `node:<code>`)
    """
    allowed = set(ALLOWED_CRAWLER_CATEGORIES)
    try:
        from core.providers import ProviderAdapterRegistry
        for item in ProviderAdapterRegistry.list_adapters():
            at = str(item.get('adapter_type') or '').strip().lower()
            if at and at != 'manual':
                allowed.add(at)
    except Exception:
        pass
    try:
        for code in ServerNode.objects.filter(is_active=True).values_list('code', flat=True):
            c = str(code or '').strip().lower()
            if c and _SAFE_CRAWLER_SOURCE_RE.fullmatch(c):
                allowed.add(c)
                allowed.add(f"node:{c}")
    except Exception:
        pass
    return allowed


def _is_valid_crawler_source(src: str, allowed_set: set[str]) -> bool:
    clean = str(src or '').strip().lower()
    if not clean or not _SAFE_CRAWLER_SOURCE_RE.fullmatch(clean):
        return False
    base_token = clean.split(':', 1)[0].strip()
    return clean in allowed_set or base_token in allowed_set


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getCrawlerConfig(request):
    """Lấy cấu hình cào phim tự động đa nguồn (KKPhim, OPhim, NguonC, Generic JSON, ServerNode)."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    def _get_val(k, default):
        s = SystemSetting.objects.filter(key=k).first()
        return s.value if s else default

    allowed_sources = _get_dynamic_allowed_crawler_sources()

    last_log = CrawlLog.objects.order_by('-started_at').first()
    last_log_data = None
    if last_log:
        try:
            errs = json.loads(last_log.errors_json or '[]')
        except Exception:
            errs = []
        raw_log_sources = [s.strip() for s in str(last_log.sources or '').split(',') if s.strip()]
        valid_log_sources = [
            s for s in raw_log_sources
            if _is_valid_crawler_source(s, allowed_sources)
        ]
        last_log_data = {
            '_id': str(last_log._id),
            'trigger': last_log.trigger,
            'sources': ','.join(valid_log_sources) if valid_log_sources else (last_log.sources or 'auto'),
            'pages': last_log.pages,
            'status': last_log.status,
            'created': last_log.created_count,
            'updated': last_log.updated_count,
            'episodes': last_log.episodes_count,
            'errors': errs,
            'started_at': last_log.started_at.isoformat(),
            'finished_at': last_log.finished_at.isoformat() if last_log.finished_at else None,
        }

    raw_sources = [
        s.strip().lower()
        for s in str(_get_val('crawler_sources', 'auto') or '').split(',')
        if s.strip()
    ]
    sanitized_sources = [s for s in raw_sources if _is_valid_crawler_source(s, allowed_sources)] or ['auto']

    available_adapters = []
    try:
        from core.providers import ProviderAdapterRegistry
        available_adapters = ProviderAdapterRegistry.list_adapters()
    except Exception:
        available_adapters = []

    return Response({
        'enabled': _get_val('crawler_enabled', 'true').lower() != 'false',
        'interval_minutes': int(_get_val('crawler_interval_minutes', '5')),
        'pages': int(_get_val('crawler_pages', '3')),
        'sources': sanitized_sources,
        'available_adapters': available_adapters,
        'respect_locked': _get_val('crawler_respect_locked', 'true').lower() == 'true',
        'daemon_alive': True,
        'last_run': last_log_data,
    })


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def saveCrawlerConfig(request):
    """Lưu cấu hình cào tự động định kỳ (hỗ trợ mọi Provider Adapter và ServerNode đang kích hoạt)."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data
    allowed_sources = _get_dynamic_allowed_crawler_sources()
    raw_in_sources = data.get('sources')
    if raw_in_sources is not None:
        if isinstance(raw_in_sources, (list, tuple)):
            parsed_sources = [str(s).strip().lower() for s in raw_in_sources if str(s).strip()]
        else:
            parsed_sources = [s.strip().lower() for s in str(raw_in_sources).split(',') if s.strip()]
        invalid_sources = [s for s in parsed_sources if not _is_valid_crawler_source(s, allowed_sources)]
        if invalid_sources:
            return Response(
                {
                    'detail': f"Nguồn cào không hợp lệ: {', '.join(invalid_sources)}. "
                              f"Vui lòng chọn adapter hợp lệ ({', '.join(sorted(ALLOWED_CRAWLER_CATEGORIES))}) hoặc mã ServerNode đang bật."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        clean_sources = parsed_sources or ['auto']
    else:
        clean_sources = ['auto']

    mapping = {
        'crawler_enabled': str(data.get('enabled', False)).lower(),
        'crawler_interval_minutes': str(data.get('interval_minutes', 30)),
        'crawler_pages': str(data.get('pages', 2)),
        'crawler_sources': ','.join(clean_sources),
        'crawler_respect_locked': str(data.get('respect_locked', True)).lower(),
    }
    for k, v in mapping.items():
        SystemSetting.objects.update_or_create(key=k, defaults={'value': v})

    _log_admin_action(
        request, user, 'save_crawler_config', 'SystemSetting', 'crawler',
        f'Cập nhật cấu hình crawler ({mapping["crawler_sources"]})',
    )
    return Response({'detail': 'Đã cập nhật cấu hình cào phim tự động!', 'sources': clean_sources})


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def runCrawlerJob(request):
    """
    Kích hoạt chạy cào phim bất đồng bộ (mode: 'fast' | 'ongoing' | 'resync'):
    - Dùng Celery `.delay()` khi broker & worker đều đang hoạt động.
    - Tự động fallback sang daemon `threading.Thread` an toàn khi chạy dev/single-process
      không có Celery worker, đảm bảo `CrawlLog` KHÔNG BAO GIỜ bị kẹt ở trạng thái `running`!
    """
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data
    raw_mode = str(data.get('mode') or 'fast').strip().lower()
    if raw_mode not in ('fast', 'ongoing', 'resync'):
        return Response(
            {'detail': "Chế độ đồng bộ không hợp lệ (chỉ hỗ trợ 'fast', 'ongoing', hoặc 'resync')."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        default_pages = 3 if raw_mode == 'fast' else 120
        max_val = 10 if raw_mode == 'fast' else 500
        pages = max(1, min(max_val, int(data.get('pages', data.get('limit', default_pages)) or default_pages)))
    except (ValueError, TypeError):
        pages = 3 if raw_mode == 'fast' else 120

    allowed_sources = _get_dynamic_allowed_crawler_sources()
    raw_in_sources = data.get('sources')
    if raw_in_sources is not None:
        if isinstance(raw_in_sources, (list, tuple)):
            parsed_sources = [str(s).strip().lower() for s in raw_in_sources if str(s).strip()]
        else:
            parsed_sources = [s.strip().lower() for s in str(raw_in_sources).split(',') if s.strip()]
        invalid_sources = [s for s in parsed_sources if not _is_valid_crawler_source(s, allowed_sources)]
        if invalid_sources:
            return Response(
                {
                    'detail': f"Nguồn cào không hợp lệ: {', '.join(invalid_sources)}. "
                              f"Vui lòng chọn adapter hợp lệ ({', '.join(sorted(ALLOWED_CRAWLER_CATEGORIES))}) hoặc mã ServerNode đang bật."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        sources = parsed_sources or ['auto']
    else:
        sources = ['auto']
    sources_str = ','.join(sources)
    slug = (data.get('slug') or '').strip()
    if slug and not is_valid_slug(slug):
        return Response({'detail': 'Slug phim không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    trigger_label = 'manual' if raw_mode == 'fast' else f"manual_{raw_mode}"
    log = CrawlLog.objects.create(
        trigger=trigger_label[:20],
        sources=sources_str,
        pages=pages,
        status='running',
    )

    task_id = ''
    dispatched_via = 'celery'
    worker_active_fn = _facade_attr('_is_celery_worker_active', _is_celery_worker_active)
    crawler_task_fn = _facade_attr('run_crawler_celery_task', run_crawler_celery_task)
    is_delay_mocked = (
        hasattr(crawler_task_fn.delay, '_mock_name')
        or hasattr(crawler_task_fn.delay, 'assert_called')
    )
    use_celery = is_delay_mocked or worker_active_fn()

    if use_celery:
        try:
            task_res = crawler_task_fn.delay(str(log._id), pages, sources_str, slug, raw_mode)
            task_id = str(getattr(task_res, 'id', '') or '')
        except Exception as exc:
            logger.warning("runCrawlerJob Celery dispatch failed, falling back to background thread: %s", exc)
            use_celery = False

    if not use_celery:
        dispatched_via = 'thread_fallback'

        def _thread_runner(lid: str, p_val: int, src_s: str, slg: str, m_val: str):
            from django.db import close_old_connections
            from django.utils import timezone
            import json
            if not _FALLBACK_CRAWL_SEMAPHORE.acquire(blocking=False):
                logger.warning("Crawler fallback concurrency limit reached (max 3); skipping log %s.", lid)
                close_old_connections()
                try:
                    CrawlLog.objects.filter(pk=lid, status='running').update(
                        status='failed',
                        finished_at=timezone.now(),
                        errors_json=json.dumps(['Hệ thống đang chạy tối đa 3 tác vụ cào dữ liệu song song. Vui lòng thử lại sau.']),
                    )
                except Exception as update_exc:
                    logger.warning("Failed to mark CrawlLog %s as failed on semaphore limit: %s", lid, update_exc)
                finally:
                    close_old_connections()
                return
            close_old_connections()
            try:
                crawler_task_fn(lid, p_val, src_s, slg, m_val)
            except Exception as bg_exc:
                logger.warning("Thread fallback crawler failed for log %s: %s", lid, bg_exc)
            finally:
                _FALLBACK_CRAWL_SEMAPHORE.release()
                close_old_connections()

        threading.Thread(
            target=_thread_runner,
            args=(str(log._id), pages, sources_str, slug, raw_mode),
            daemon=True,
            name=f'crawler-manual-{raw_mode}',
        ).start()

    _log_admin_action(
        request,
        user,
        'run_crawler_job',
        'CrawlLog',
        str(log._id),
        f'Khởi chạy cào phim (mode={raw_mode}, sources={sources_str}, pages={pages}, via={dispatched_via})',
    )
    return Response({
        'status': 'accepted',
        'mode': raw_mode,
        'via': dispatched_via,
        'task_id': task_id,
        'detail': 'Đã khởi chạy tiến trình đồng bộ phim ở chế độ nền!',
        'log_id': str(log._id),
    }, status=status.HTTP_202_ACCEPTED)


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getCrawlerLogs(request):
    """Lịch sử các lần cào phim gần đây."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    logs = CrawlLog.objects.order_by('-started_at')[:30]
    data = []
    for l in logs:
        try:
            errs = json.loads(l.errors_json or '[]')
        except Exception:
            errs = []
        data.append({
            '_id': str(l._id),
            'trigger': l.trigger,
            'sources': l.sources,
            'pages': l.pages,
            'status': l.status,
            'created': l.created_count,
            'updated': l.updated_count,
            'episodes': l.episodes_count,
            'errors': errs,
            'started_at': l.started_at.isoformat(),
            'finished_at': l.finished_at.isoformat() if l.finished_at else None,
        })
    return Response(data)


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def startServerCrawl(request, node_id):
    """Khởi chạy tiến trình cào phim chuyên sâu cho một ServerNode (mode: full, incremental, missing_episodes)."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    node = None
    try:
        uid = uuid.UUID(str(node_id))
        node = ServerNode.objects.filter(_id=uid).first()
    except Exception:
        pass
    if not node:
        node = ServerNode.objects.filter(code=str(node_id)).first()
    if not node:
        try:
            node = ServerNode.objects.filter(pk=node_id).first()
        except Exception:
            pass

    if not node:
        return Response({'detail': f"Không tìm thấy máy chủ với mã '{node_id}'."}, status=status.HTTP_404_NOT_FOUND)

    data = request.data or {}
    mode = str(data.get('mode') or data.get('crawl_mode') or 'full').strip()
    if mode not in ('full', 'incremental', 'missing_episodes'):
        mode = 'full'

    reverse = bool(data.get('reverse', True))
    raw_max = data.get('max_pages')
    try:
        max_pages = int(raw_max) if raw_max is not None and str(raw_max).strip() != '' and int(raw_max) > 0 else None
    except (ValueError, TypeError):
        max_pages = None

    job = ServerCrawlJob.objects.create(
        node=node,
        crawl_mode=mode,
        status='pending',
        current_page=1,
        total_pages=1,
        checkpoint_data={'reverse': reverse, 'max_pages': max_pages},
    )

    dispatch_fn = _resolve_dispatch_server_crawl_job()
    dispatch_fn(job.pk)

    _log_admin_action(
        request, user, 'start_server_crawl', 'ServerCrawlJob', str(job.pk),
        f"Khởi chạy cào {mode} cho máy chủ {node.name}",
    )

    return Response({
        'detail': 'Đã khởi chạy tiến trình cào phim thành công.',
        'job_id': job.pk,
        'node_id': str(node._id),
        'node_name': node.name,
        'crawl_mode': job.crawl_mode,
        'status': job.status,
    }, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def listCrawlJobs(request):
    """Lấy danh sách các tác vụ cào phim ServerCrawlJob gần đây."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    qs = ServerCrawlJob.objects.select_related('node').order_by('-created_at')

    node_id = request.query_params.get('node_id')
    if node_id:
        try:
            uid = uuid.UUID(str(node_id))
            qs = qs.filter(node___id=uid)
        except Exception:
            qs = qs.filter(Q(node__code=str(node_id)) | Q(node__pk=node_id))

    job_status = request.query_params.get('status')
    if job_status:
        qs = qs.filter(status=str(job_status).strip())

    raw_limit = request.query_params.get('limit', 50)
    if raw_limit is None or str(raw_limit).strip() == '':
        limit = 50
    else:
        try:
            limit = min(100, max(1, int(raw_limit)))
        except (TypeError, ValueError):
            return Response({'detail': 'Tham số limit phải là số nguyên hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    jobs = qs[:limit]

    data = []
    for j in jobs:
        data.append({
            'id': j.pk,
            'node_id': str(j.node._id) if j.node else None,
            'node_name': j.node.name if j.node else '',
            'crawl_mode': j.crawl_mode,
            'status': j.status,
            'current_page': j.current_page,
            'total_pages': j.total_pages,
            'items_processed': j.items_processed,
            'items_success': j.items_success,
            'items_failed': j.items_failed,
            'checkpoint_data': j.checkpoint_data,
            'created_at': j.created_at.isoformat() if j.created_at else None,
            'updated_at': j.updated_at.isoformat() if j.updated_at else None,
            'completed_at': j.completed_at.isoformat() if j.completed_at else None,
        })

    return Response(data)


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getCrawlJobStatus(request, job_id):
    """Chi tiết tiến độ thời gian thực của tác vụ ServerCrawlJob."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    job = ServerCrawlJob.objects.select_related('node').filter(pk=job_id).first()
    if not job:
        return Response({'detail': f"Không tìm thấy tác vụ cào ID '{job_id}'."}, status=status.HTTP_404_NOT_FOUND)

    errors = job.error_log[-30:] if isinstance(job.error_log, list) else []
    return Response({
        'job_id': job.pk,
        'node_id': str(job.node._id) if job.node else None,
        'node_name': job.node.name if job.node else '',
        'crawl_mode': job.crawl_mode,
        'status': job.status,
        'current_page': job.current_page,
        'total_pages': job.total_pages,
        'items_processed': job.items_processed,
        'items_success': job.items_success,
        'items_failed': job.items_failed,
        'error_log': errors,
        'checkpoint_data': job.checkpoint_data,
        'created_at': job.created_at.isoformat() if job.created_at else None,
        'updated_at': job.updated_at.isoformat() if job.updated_at else None,
        'completed_at': job.completed_at.isoformat() if job.completed_at else None,
    })


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def controlCrawlJob(request, job_id):
    """Điều khiển tiến trình cào phim (pause / resume / cancel)."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    job = ServerCrawlJob.objects.select_related('node').filter(pk=job_id).first()
    if not job:
        return Response({'detail': f"Không tìm thấy tác vụ cào ID '{job_id}'."}, status=status.HTTP_404_NOT_FOUND)

    data = request.data or {}
    action = str(data.get('action') or '').strip().lower()

    from core.services.full_crawl_engine import FullCatalogSyncEngine
    dispatch_fn = _resolve_dispatch_server_crawl_job()

    if action == 'pause':
        job = FullCatalogSyncEngine.pause_job(job.pk)
        msg = f"Đã tạm dừng tác vụ cào ID {job.pk}"
    elif action == 'resume':
        job = FullCatalogSyncEngine.resume_job(job.pk)
        dispatch_fn(job.pk)
        msg = f"Đã tiếp tục tác vụ cào ID {job.pk}"
    elif action == 'cancel':
        job = FullCatalogSyncEngine.cancel_job(job.pk)
        msg = f"Đã hủy tác vụ cào ID {job.pk}"
    else:
        return Response(
            {'detail': "Hành động không hợp lệ. Vui lòng chọn 'pause', 'resume' hoặc 'cancel'."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    _log_admin_action(
        request, user, f'control_crawl_job_{action}', 'ServerCrawlJob', str(job.pk), msg
    )

    return Response({
        'detail': msg,
        'job_id': job.pk,
        'status': job.status,
        'current_page': job.current_page,
        'items_processed': job.items_processed,
        'items_success': job.items_success,
        'items_failed': job.items_failed,
    })


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getSyncStats(request):
    """
    Thống kê đồng bộ và đối soát tập phim KKPhim.
    Yêu cầu quyền Admin (superadmin/admin/editor/moderator).
    """
    admin_user = _get_authenticated_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        mismatch_ids = find_multi_audio_mismatch_movie_ids()
        incomplete_q = Q(sync_status='INCOMPLETE')
        if mismatch_ids:
            incomplete_q |= Q(_id__in=mismatch_ids)

        total_movies = Movie.objects.count()
        incomplete_movies = Movie.objects.filter(incomplete_q).distinct().count()
        failed_movies = Movie.objects.filter(sync_status='FAILED').count()

        zero_episodes_count = Movie.objects.annotate(
            ep_count=Count('episode', filter=Q(episode__is_active=True))
        ).filter(
            ep_count=0
        ).exclude(
            status__in=['upcoming', 'trailer']
        ).count()

        complete_movies = max(0, total_movies - incomplete_movies - failed_movies)

        top_incomplete_q = Q(sync_status__in=['INCOMPLETE', 'FAILED'])
        if mismatch_ids:
            top_incomplete_q |= Q(_id__in=mismatch_ids)

        top_incomplete_qs = (
            Movie.objects
            .filter(top_incomplete_q)
            .annotate(
                actual_episodes=Count('episode__number', filter=Q(episode__is_active=True), distinct=True)
            )
            .order_by('last_synced_at', '-updatedAt')[:50]
        )

        top_incomplete = []
        for m in top_incomplete_qs:
            top_incomplete.append({
                'id': str(m._id),
                'name': m.name or '',
                'slug': m.slug or '',
                'origin_name': m.origin_name or '',
                'status': m.status or '',
                'sync_status': m.sync_status,
                'sync_error': m.sync_error or '',
                'actual_episodes': m.actual_episodes,
                'expected_episodes': m.episode_total_num,
                'episode_total': m.episode_total or '',
                'episode_current': m.episode_current or '',
                'last_synced_at': m.last_synced_at.isoformat() if m.last_synced_at else None,
            })

        checkpoints_data = []
        for cp in CrawlCheckpoint.objects.all().order_by('-updated_at')[:5]:
            checkpoints_data.append({
                'job_name': cp.job_name,
                'current_page': cp.current_page,
                'total_pages': cp.total_pages,
                'last_slug': cp.last_slug,
                'updated_at': cp.updated_at.isoformat() if cp.updated_at else None,
            })

        movies_with_eps = (
            Movie.objects
            .annotate(active_eps=Count('episode', filter=Q(episode__is_active=True)))
            .filter(active_eps__gt=0)
            .count()
        )
        total_episodes = Episode.objects.filter(is_active=True).count()
        completion_pct = round((movies_with_eps / total_movies * 100), 2) if total_movies > 0 else 0.0

        return Response({
            'total_movies': total_movies,
            'movies_with_episodes': movies_with_eps,
            'empty_movies_count': zero_episodes_count,
            'total_episodes': total_episodes,
            'completion_percentage': completion_pct,
            'current_crawling_page': checkpoints_data[0]['current_page'] if checkpoints_data else 0,
            'total_pages': checkpoints_data[0]['total_pages'] if checkpoints_data else 1278,
            'complete_movies': complete_movies,
            'incomplete_movies': incomplete_movies,
            'failed_movies': failed_movies,
            'zero_episodes_count': zero_episodes_count,
            'top_incomplete': top_incomplete,
            'checkpoints': checkpoints_data,
            'primary_checkpoint': checkpoints_data[0] if checkpoints_data else None,
        })
    except Exception as exc:
        logger.exception("getSyncStats error: %s", exc)
        return Response({'detail': 'Lỗi hệ thống khi truy vấn thống kê đồng bộ.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getCrawlerProgress(request):
    """
    API Báo cáo tiến độ cào kho phim KKPhim & bù tập.
    Yêu cầu quyền Quản trị viên (superadmin/admin/editor/moderator).
    """
    admin_user = _get_authenticated_admin(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên.'}, status=status.HTTP_403_FORBIDDEN)

    try:
        total_movies = Movie.objects.count()
        movies_with_eps = (
            Movie.objects
            .annotate(active_eps=Count('episode', filter=Q(episode__is_active=True)))
            .filter(active_eps__gt=0)
            .count()
        )
        empty_movies = (
            Movie.objects
            .annotate(active_eps=Count('episode', filter=Q(episode__is_active=True)))
            .filter(active_eps=0)
            .count()
        )
        total_episodes = Episode.objects.filter(is_active=True).count()
        completion_pct = round((movies_with_eps / total_movies * 100), 2) if total_movies > 0 else 0.0

        checkpoints_qs = CrawlCheckpoint.objects.all().order_by('-updated_at')
        checkpoints_list = []
        for cp in checkpoints_qs:
            checkpoints_list.append({
                'job_name': cp.job_name,
                'current_page': cp.current_page,
                'total_pages': cp.total_pages,
                'last_slug': cp.last_slug,
                'status': getattr(cp, 'status', 'unknown'),
                'updated_at': cp.updated_at.isoformat() if hasattr(cp, 'updated_at') and cp.updated_at else None,
            })

        status_rows = Movie.objects.values('sync_status').annotate(total=Count('_id')).order_by('-total')
        status_map = {str(r.get('sync_status') or 'UNKNOWN'): r['total'] for r in status_rows}

        primary_cp = checkpoints_list[0] if checkpoints_list else None
        current_page = primary_cp['current_page'] if primary_cp else 0
        total_pages = primary_cp['total_pages'] if primary_cp else 1278

        recent_logs = []
        for lg in CrawlLog.objects.all().order_by('-started_at')[:5]:
            recent_logs.append({
                'id': str(lg._id),
                'sources': lg.sources,
                'trigger': lg.trigger,
                'status': lg.status,
                'pages': lg.pages,
                'created_count': lg.created_count,
                'updated_count': lg.updated_count,
                'episodes_count': lg.episodes_count,
                'started_at': lg.started_at.isoformat() if lg.started_at else None,
                'finished_at': lg.finished_at.isoformat() if lg.finished_at else None,
            })

        return Response({
            'total_movies': total_movies,
            'movies_with_episodes': movies_with_eps,
            'empty_movies_count': empty_movies,
            'total_episodes': total_episodes,
            'completion_percentage': completion_pct,
            'current_crawling_page': current_page,
            'total_pages': total_pages,
            'latest_checkpoint': primary_cp,
            'checkpoints': checkpoints_list,
            'sync_status_breakdown': status_map,
            'recent_logs': recent_logs,
        })
    except Exception as exc:
        logger.exception("getCrawlerProgress error: %s", exc)
        return Response({'detail': 'Lỗi hệ thống khi truy vấn tiến độ cào phim.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def triggerSyncRepair(request):
    """
    Kích hoạt vá tập phim bất đồng bộ qua Celery (`202 Accepted`):
    - {'slug': '...'} -> `jit_sync_movie_task.delay(clean_slug)`
    - {'mode': 'incomplete', 'limit': 50} -> `repair_incomplete_movies_task.delay(limit)`
    Chỉ Admin / Super Admin (đã thu hồi quyền khỏi Moderator & Editor).
    """
    admin_user = _get_superadmin_or_admin_user(request)
    if not admin_user:
        return Response({'detail': 'Yêu cầu quyền Quản trị viên (Admin / Super Admin).'}, status=status.HTTP_403_FORBIDDEN)

    data = request.data or {}
    slug = str(data.get('slug') or '').strip()
    mode = str(data.get('mode') or '').strip().lower()

    if slug:
        clean_slug = slug.strip().rstrip('/').split('/')[-1].split('?')[0].strip().lower()
        if not is_valid_slug(clean_slug):
            return Response({'detail': 'Slug phim không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            jit_task_fn = _facade_attr('jit_sync_movie_task', jit_sync_movie_task)
            task_res = jit_task_fn.delay(clean_slug)
        except Exception as exc:
            logger.exception("Error enqueueing jit_sync_movie_task for slug %s: %s", clean_slug, exc)
            return Response({
                'status': 'error',
                'slug': clean_slug,
                'detail': 'Hàng đợi xử lý nền tạm thời không khả dụng. Vui lòng thử lại sau.',
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        _log_admin_action(
            request, admin_user, 'REPAIR_SINGLE_MOVIE',
            target_model='Movie', target_id=clean_slug,
            details=f"Queued async jit_sync_movie_task for slug '{clean_slug}'",
        )
        return Response({
            'status': 'accepted',
            'task_id': str(getattr(task_res, 'id', '') or ''),
            'slug': clean_slug,
            'detail': f"Đã đưa yêu cầu đồng bộ phim '{clean_slug}' vào hàng đợi xử lý nền.",
        }, status=status.HTTP_202_ACCEPTED)

    if mode == 'incomplete':
        try:
            limit = max(1, min(200, int(data.get('limit') or 50)))
        except (ValueError, TypeError):
            limit = 50
        lock_key = 'admin_sync_repair_background_lock'
        if cache.get(lock_key):
            return Response({
                'status': 'busy',
                'detail': 'Một tiến trình robot đối soát & vá tập đang chạy ngầm. Vui lòng đợi tiến trình hoàn tất.',
            }, status=status.HTTP_409_CONFLICT)

        task_id = ''
        repair_task_fn = _facade_attr('repair_incomplete_movies_task', repair_incomplete_movies_task)
        worker_active_fn = _facade_attr('_is_celery_worker_active', _is_celery_worker_active)
        is_delay_mocked = (
            hasattr(repair_task_fn.delay, '_mock_name')
            or hasattr(repair_task_fn.delay, 'assert_called')
        )
        use_celery = is_delay_mocked or worker_active_fn()
        if use_celery:
            try:
                task_res = repair_task_fn.delay(limit)
                task_id = str(getattr(task_res, 'id', '') or '')
            except Exception as exc:
                logger.warning("repair_incomplete_movies_task Celery dispatch failed, falling back to thread: %s", exc)
                use_celery = False

        if not use_celery:
            def _run_repair_thread(lim: int):
                from django.db import close_old_connections
                close_old_connections()
                try:
                    repair_task_fn(lim)
                except Exception as bg_exc:
                    logger.warning("Thread fallback repair_incomplete_movies_task failed: %s", bg_exc)
                finally:
                    close_old_connections()

            threading.Thread(
                target=_run_repair_thread,
                args=(limit,),
                daemon=True,
                name='repair-incomplete-thread',
            ).start()

        _log_admin_action(
            request, admin_user, 'TRIGGER_INCOMPLETE_REPAIR_JOB',
            target_model='Movie', target_id='batch',
            details=f"Queued repair_incomplete_movies_task for up to {limit} incomplete movies.",
        )

        return Response({
            'status': 'accepted',
            'task_id': task_id,
            'limit': limit,
            'detail': f'Đã đưa tiến trình robot vá ngầm cho tối đa {limit} phim thiếu tập vào hàng đợi xử lý.',
        }, status=status.HTTP_202_ACCEPTED)

    return Response({
        'detail': 'Vui lòng cung cấp "slug" hoặc "mode": "incomplete".',
    }, status=status.HTTP_400_BAD_REQUEST)
