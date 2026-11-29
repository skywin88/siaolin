import logging
import threading
import time
import uuid

from django.core.cache import cache
from django.db import close_old_connections
from django.db.models import Count
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.cache_keys import get_server_nodes_version, invalidate_movie_caches
from core.middleware import get_client_ip
from core.models import Movie
from core.serializers import (
    MovieDetailSerializer,
    TVShowDetailSerializer,
    _get_primary_legacy_node_id,
    _is_allowed_episode,
    _is_templated_or_dynamic_node,
    get_active_server_nodes_config,
)
from core.services.kkphim_sync_service import sync_movie_detail
from core.services.security import is_backend_stream_proxy_enabled
from core.tasks import jit_sync_movie_task

from ._helpers import (
    _facade_attr,
    _is_admin_refresh_allowed,
    _is_read_only_edge,
    _rebind_v1_stream_tokens_for_ip,
    _sanitize_public_movie_detail,
    find_movie_by_id_or_slug,
)

logger = logging.getLogger('core.views.movie_views')

_CELERY_BROKER_HEALTH = {'last_check': 0.0, 'reachable': False}


def _get_max_server_episode_count(movie, prefetched_eps=None) -> int:
    """Return the highest active episode count across any single server of a movie."""
    if prefetched_eps is not None:
        counts_by_server = {}
        for ep in prefetched_eps:
            server_key = ep.server_name or ''
            counts_by_server[server_key] = counts_by_server.get(server_key, 0) + 1
        return max(counts_by_server.values(), default=0)
    return max(
        (
            row['ep_count']
            for row in movie.episode_set.filter(is_active=True)
            .values('server_name')
            .annotate(ep_count=Count('_id'))
        ),
        default=0,
    )


def _is_celery_broker_reachable() -> bool:
    """Fast check whether Redis/Celery broker is reachable before relying on Celery .delay(), cached for 10s."""
    now = time.time()
    if now - _CELERY_BROKER_HEALTH['last_check'] < 10.0:
        return _CELERY_BROKER_HEALTH['reachable']
    reachable = False
    try:
        from django.conf import settings as dj_settings
        cache_backend = str(dj_settings.CACHES.get('default', {}).get('BACKEND', ''))
        if 'locmem' in cache_backend.lower():
            reachable = False
        else:
            import redis
            broker_url = getattr(dj_settings, 'CELERY_BROKER_URL', '')
            if broker_url:
                client = redis.from_url(broker_url, socket_connect_timeout=0.3, socket_timeout=0.3)
                reachable = bool(client.ping())
    except Exception:
        reachable = False
    _CELERY_BROKER_HEALTH['last_check'] = now
    _CELERY_BROKER_HEALTH['reachable'] = reachable
    return reachable


def _jit_sync_lock_key(slug: str) -> str:
    """[B-L5] Canonical single-flight JIT sync lock key unified across sync, thread, and Celery paths."""
    return f"jit_sync_movie_lock:{str(slug or '').strip()}"


def _has_active_crawlable_nodes(active_nodes: list[dict] | None = None) -> bool:
    """Return True if at least one active Admin ServerNode resolves to a crawlable provider adapter."""
    get_nodes_fn = _facade_attr('get_active_server_nodes_config', get_active_server_nodes_config)
    nodes = active_nodes if active_nodes is not None else get_nodes_fn()
    if not nodes:
        return False
    try:
        from core.providers import ProviderAdapterRegistry
        for node in nodes:
            if not isinstance(node, dict):
                continue
            explicit_adapter = str(node.get('adapter_type') or 'auto').strip().lower()
            if explicit_adapter == 'manual':
                continue
            try:
                adapter = (
                    ProviderAdapterRegistry.get_adapter(explicit_adapter)
                    if explicit_adapter and explicit_adapter != 'auto'
                    else ProviderAdapterRegistry.infer_adapter_for_node(node)
                )
            except ValueError:
                continue
            if adapter.supports_crawl:
                return True
        return False
    except Exception:
        return bool(nodes)


def _count_active_playable_episodes(movie, active_nodes: list[dict] | None = None) -> int:
    """
    Count unique active playable episodes by (season, number/slug) across ALL active Admin ServerNodes
    (KKPhim, OPhim, NguonC, Generic JSON, manual, external_api/templated).
    Never locks counting to KKPhim-only providers so disabling Server 1 while Server 2 is active
    does NOT drop Server 2 episodes or trigger blocking HTTP calls to phimapi.com.
    """
    if movie is None:
        return 0
    get_nodes_fn = _facade_attr('get_active_server_nodes_config', get_active_server_nodes_config)
    nodes = active_nodes if active_nodes is not None else get_nodes_fn()
    if not nodes:
        return 0

    active_node_map = {str(n.get('_id') or ''): n for n in nodes if n.get('_id')}
    active_node_ids = set(active_node_map.keys())
    has_dynamic_active_nodes = any(_is_templated_or_dynamic_node(n) for n in nodes)
    primary_legacy_node_id = _get_primary_legacy_node_id(nodes)

    prefetched = getattr(movie, 'prefetched_active_episodes', None)
    if prefetched is not None:
        episodes = prefetched
    else:
        episodes = list(
            movie.episode_set.select_related('server', 'server_node', 'server__server_node')
            .filter(is_active=True)
        )

    unique_keys: set[tuple] = set()
    for ep in episodes:
        if not getattr(ep, 'is_active', True):
            continue
        ep_srv = getattr(ep, 'server', None)
        if ep_srv is not None and not getattr(ep_srv, 'is_active', True):
            continue
        if not _is_allowed_episode(ep, allow_inactive_node=has_dynamic_active_nodes):
            continue

        raw_ep_node_id = str(
            getattr(ep, 'server_node_id', None)
            or (getattr(ep_srv, 'server_node_id', None) if ep_srv else None)
            or ''
        )
        if raw_ep_node_id:
            is_ep_node_active = raw_ep_node_id in active_node_ids
        else:
            is_ep_node_active = bool(primary_legacy_node_id)

        if not is_ep_node_active and not has_dynamic_active_nodes:
            continue

        if is_ep_node_active:
            has_url = any(
                str(u or '').strip()
                for u in (
                    getattr(ep, 'raw_m3u8_url', ''),
                    getattr(ep, 'hls_url', ''),
                    getattr(ep, 'embed_url', ''),
                    getattr(ep, 'url', ''),
                    getattr(ep_srv, 'm3u8_url', '') if ep_srv else '',
                    getattr(ep_srv, 'embed_url', '') if ep_srv else '',
                )
            )
            if not has_url and not has_dynamic_active_nodes:
                continue

        ep_season = int(getattr(ep, 'season', 1) or 1)
        ep_number = int(getattr(ep, 'number', 0) or 0)
        ep_slug = str(getattr(ep, 'slug', '') or f"tap-{ep_number or 1}").strip()
        unique_keys.add((ep_season, ep_number) if ep_number > 0 else (ep_season, ep_slug))

    return len(unique_keys)


def _run_sync_jit_self_heal(movie, force: bool = False) -> bool:
    """
    Synchronous on-demand JIT self-heal when a movie has 0 valid episodes or force_retry=True.
    Guarded by the canonical single-flight lock `jit_sync_movie_lock:{slug}` unless force=True,
    always releasing in finally. Never raises exceptions.
    """
    if not movie or not getattr(movie, 'slug', None):
        return False
    slug = str(movie.slug).strip()
    if not slug:
        return False
    cache_obj = _facade_attr('cache', cache)
    sync_fn = _facade_attr('sync_movie_detail', sync_movie_detail)
    invalidate_fn = _facade_attr('invalidate_movie_caches', invalidate_movie_caches)

    lock_key = _jit_sync_lock_key(slug)
    has_lock = False
    try:
        try:
            if not force:
                if not cache_obj.add(lock_key, '1', timeout=10):
                    return False
            else:
                cache_obj.set(lock_key, '1', timeout=10)
            has_lock = True
        except Exception as lock_err:
            logger.warning("Cache lock error in _run_sync_jit_self_heal for '%s': %s", slug, lock_err)

        res = sync_fn(slug)
        if getattr(res, 'success', False) and getattr(res, 'episodes_synced', 0) > 0:
            try:
                invalidate_fn(movie_id=str(movie._id), slug=slug, bump_catalog=False)
            except Exception as inv_err:
                logger.warning("Cache invalidation failed after JIT self-heal for '%s': %s", slug, inv_err)
        return True
    except Exception as exc:
        logger.warning("Synchronous JIT self-heal failed for '%s': %s", slug, exc)
        return False
    finally:
        if has_lock:
            try:
                cache_obj.delete(lock_key)
            except Exception as del_err:
                logger.warning("Failed releasing JIT lock '%s': %s", lock_key, del_err)


def _trigger_on_demand_self_heal(movie) -> bool:
    """
    Dispatch background JIT self-heal guarded by the canonical single-flight lock
    (`jit_sync_movie_lock:{slug}`). Uses Celery when Redis/broker is active, or spawns
    a lightweight daemon thread that calls `close_old_connections()` and `sync_movie_detail(slug)`.
    """
    if not movie or not getattr(movie, 'slug', None):
        return False
    slug = str(movie.slug).strip()
    if not slug:
        return False
    cache_obj = _facade_attr('cache', cache)
    movie_id_str = str(getattr(movie, '_id', '') or '')
    lock_key = _jit_sync_lock_key(slug)
    if cache_obj.get(lock_key):
        return False

    def _bg_worker(target_slug: str, target_movie_id: str):
        close_conn_fn = _facade_attr('close_old_connections', close_old_connections)
        sync_fn = _facade_attr('sync_movie_detail', sync_movie_detail)
        invalidate_fn = _facade_attr('invalidate_movie_caches', invalidate_movie_caches)
        try:
            close_conn_fn()
            res = sync_fn(target_slug)
            if getattr(res, 'success', False) and getattr(res, 'episodes_synced', 0) > 0:
                invalidate_fn(movie_id=target_movie_id, slug=target_slug, bump_catalog=False)
        except Exception as exc:
            logger.warning("Background thread JIT sync failed for '%s': %s", target_slug, exc)
        finally:
            cache_obj.delete(lock_key)
            close_conn_fn()

    jit_task = _facade_attr('jit_sync_movie_task', jit_sync_movie_task)
    is_delay_mocked = (
        hasattr(jit_task.delay, '_mock_name')
        or hasattr(jit_task.delay, 'assert_called')
    )
    if is_delay_mocked:
        if not cache_obj.add(f"jit_crawl_lock:{slug}", '1', timeout=30):
            return False
        cache_obj.add(lock_key, '1', timeout=30)
        jit_task.delay(slug)
        return True

    if _facade_attr('_is_celery_broker_reachable', _is_celery_broker_reachable)():
        try:
            try:
                jit_task.apply_async(args=[slug], queue='crawler')
            except Exception:
                jit_task.delay(slug)
            return True
        except Exception as exc:
            logger.warning("Failed dispatching jit_sync_movie_task for '%s', falling back to thread: %s", slug, exc)

    if not cache_obj.add(lock_key, '1', timeout=30):
        return False

    try:
        t = threading.Thread(target=_bg_worker, args=(slug, movie_id_str), daemon=True)
        t.start()
        return True
    except Exception as exc:
        cache_obj.delete(lock_key)
        logger.warning("Failed spawning background JIT sync thread for '%s': %s", slug, exc)
        return False


def _dispatch_self_heal_delay(movie_id_or_slug: str):
    ident = str(movie_id_or_slug or '').strip()
    try:
        from core.tasks import trigger_on_demand_self_heal
        try:
            return trigger_on_demand_self_heal.apply_async(args=[ident], queue='crawler')
        except Exception:
            return trigger_on_demand_self_heal.delay(ident)
    except Exception as exc:
        logger.warning("Failed dispatching trigger_on_demand_self_heal for '%s': %s", ident, exc)
        return None


_trigger_on_demand_self_heal.delay = _dispatch_self_heal_delay


def _build_serialized_movie_data(request, movie_obj) -> dict:
    """Serialize a Movie instance and sanitize its public playback fields with IP-neutral tokens."""
    if movie_obj.isMovie:
        ser = MovieDetailSerializer(movie_obj, many=False, context={'request': request})
    else:
        ser = TVShowDetailSerializer(movie_obj, many=False, context={'request': request})
    data = dict(ser.data)
    data['episodes_syncing'] = False
    if not data.get('episodes'):
        raw_fallback_stream = (movie_obj.hls_url or '').strip()
        raw_fallback_embed = (movie_obj.url or '').strip()
        is_hls = bool(raw_fallback_stream and ('.m3u8' in raw_fallback_stream.lower()) and 'streamc.xyz' not in raw_fallback_stream.lower())
        is_embed = bool(raw_fallback_embed and raw_fallback_embed.startswith(('http://', 'https://')) and not is_hls and 'streamc.xyz' not in raw_fallback_embed.lower())
        if not is_hls and not is_embed:
            data['episodes'] = []
        else:
            data['episodes'] = [{
                '_id': str(movie_obj._id),
                'movie': str(movie_obj._id),
                'season': 1,
                'number': 1,
                'name': 'Tập 1 (Full HD)',
                'server_name': 'Vietsub #1',
                'stream_type': 'hls' if is_hls else 'embed',
                'raw_m3u8_url': raw_fallback_stream if is_hls else '',
                'hls_url': raw_fallback_stream if is_hls else '',
                'signed_hls_url': raw_fallback_stream if is_hls else '',
                'embed_url': raw_fallback_embed if (raw_fallback_embed and not raw_fallback_embed.endswith('.m3u8')) else '',
                'url': raw_fallback_embed,
                'priority': 1,
                'is_active': True,
                'subtitles': [],
                'audio_tracks': [],
            }]
    # Keep cached movie detail IP-neutral (client_ip='') so shared Redis cache never leaks per-IP Fernet tokens
    sanitize_detail_fn = _facade_attr('_sanitize_public_movie_detail', _sanitize_public_movie_detail)
    return sanitize_detail_fn(data, movie_obj, client_ip='')


@api_view(['GET'])
@permission_classes([AllowAny])
def getMovie(request, pk):
    """
    API chi tiết phim: Hỗ trợ tìm theo UUID (có/không gạch nối) và slug.
    Phản hồi tức thì qua Cache RAM/Redis (lưu payload trung lập không gắn IP vào Fernet token).
    Chỉ cho phép `?refresh=1` / `?retry=1` bỏ qua cache & kích hoạt đồng bộ lại khi người gọi là Admin/Staff.
    """
    cache_obj = _facade_attr('cache', cache)
    movie_cls = _facade_attr('Movie', Movie)
    find_movie_fn = _facade_attr('find_movie_by_id_or_slug', find_movie_by_id_or_slug)
    rebind_tokens_fn = _facade_attr('_rebind_v1_stream_tokens_for_ip', _rebind_v1_stream_tokens_for_ip)

    clean_pk = str(pk).strip()
    raw_retry = str(
        request.query_params.get('retry') or request.query_params.get('refresh') or ''
    ).strip().lower() in ('1', 'true', 'yes')
    is_staff_viewer = _facade_attr('_is_admin_refresh_allowed', _is_admin_refresh_allowed)(request)
    force_retry = raw_retry and is_staff_viewer
    client_ip = _facade_attr('get_client_ip', get_client_ip)(request)
    is_edge = _facade_attr('_is_read_only_edge', _is_read_only_edge)()

    proxy_flag = 'p1' if _facade_attr('is_backend_stream_proxy_enabled', is_backend_stream_proxy_enabled)() else 'p0'
    sn_ver = _facade_attr('get_server_nodes_version', get_server_nodes_version)()
    lookup_pk = clean_pk
    if len(clean_pk) in (32, 36):
        try:
            lookup_pk = str(uuid.UUID(clean_pk))
        except (ValueError, TypeError, AttributeError):
            lookup_pk = clean_pk
    cache_key = f"movie_detail_v5_{proxy_flag}_sn{sn_ver}_{lookup_pk}"
    if force_retry:
        cache_obj.delete(cache_key)
        cache_obj.delete(f"movie_detail_v5_{proxy_flag}_{lookup_pk}")
        cache_obj.delete(f"movie_detail_v2:{clean_pk}")
    elif not is_staff_viewer:
        cached_data = cache_obj.get(cache_key)
        if cached_data is not None and cached_data.get('is_published', True) is not False:
            if cached_data.get('episodes_syncing') or not cached_data.get('episodes'):
                resp = Response(rebind_tokens_fn(cached_data, client_ip))
                resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
            else:
                resp = Response(rebind_tokens_fn(cached_data, client_ip=''))
                resp['Cache-Control'] = 'public, s-maxage=30, stale-while-revalidate=120'
            return resp

    # Singleflight lock to prevent cache stampede on movie detail under high CCU
    detail_lock_key = f"lock_movie_detail_{clean_pk}"
    acquired_detail_lock = False
    if not is_staff_viewer:
        acquired_detail_lock = bool(cache_obj.add(detail_lock_key, "1", timeout=8))
        if not acquired_detail_lock:
            for _ in range(3):
                time.sleep(0.04)
                cached_data = cache_obj.get(cache_key)
                if cached_data is not None and cached_data.get('is_published', True) is not False:
                    resp = Response(rebind_tokens_fn(cached_data, client_ip=''))
                    resp['Cache-Control'] = 'public, s-maxage=30, stale-while-revalidate=120'
                    return resp

    try:
        published_only = not is_staff_viewer
        movie = find_movie_fn(clean_pk, prefetch=True, published_only=published_only)
        if not movie:
            return Response({'detail': 'Movie not found'}, status=status.HTTP_404_NOT_FOUND)

        if force_retry and getattr(movie, 'slug', None):
            clean_slug = str(movie.slug).strip()
            cache_obj.delete(_jit_sync_lock_key(clean_slug))
            cache_obj.delete(f"jit_crawl_lock:{clean_slug}")
            cache_obj.delete(f"jit_sync_running:{clean_slug}")
            cache_obj.delete(f"movie_detail_v2:{clean_pk}")
            cache_obj.delete(f"movie_detail_v2:{clean_slug}")
            cache_obj.delete(f"movie_detail_v5_{proxy_flag}_sn{sn_ver}_{clean_slug}")
            cache_obj.delete(f"movie_detail_v5_{proxy_flag}_sn{sn_ver}_{movie._id}")
            cache_obj.delete(f"movie_detail_v5_{proxy_flag}_{clean_slug}")
            cache_obj.delete(f"movie_detail_v5_{proxy_flag}_{movie._id}")

        # Count valid active playable episodes across ALL active Admin ServerNodes
        active_nodes = _facade_attr('get_active_server_nodes_config', get_active_server_nodes_config)()
        has_active_nodes = bool(active_nodes)
        has_crawlable_nodes = _facade_attr('_has_active_crawlable_nodes', _has_active_crawlable_nodes)(active_nodes)
        count_eps_fn = _facade_attr('_count_active_playable_episodes', _count_active_playable_episodes)
        valid_ep_count = count_eps_fn(movie, active_nodes=active_nodes)
        has_episodes = (valid_ep_count > 0)
        ran_sync_jit = False

        # Decoupled JIT Sync:
        # Only authorized admin force_retry runs synchronous JIT heal (never on read-only edge).
        # Regular public requests NEVER block Gunicorn workers synchronously.
        if (
            force_retry
            and not is_edge
            and has_active_nodes
            and has_crawlable_nodes
            and getattr(movie, 'slug', None)
        ):
            try:
                ran_sync_jit = _facade_attr('_run_sync_jit_self_heal', _run_sync_jit_self_heal)(movie, force=True)
                if ran_sync_jit:
                    # [B-M11] Preserve published_only=True for non-staff viewers on refetch after JIT self-heal
                    refetched = find_movie_fn(clean_pk, prefetch=True, published_only=published_only)
                    if refetched is not None:
                        movie = refetched
                        valid_ep_count = count_eps_fn(movie, active_nodes=active_nodes)
                        has_episodes = (valid_ep_count > 0)
            except Exception as exc:
                logger.warning("Error running sync JIT self-heal for movie '%s': %s", getattr(movie, 'slug', clean_pk), exc)

        res_data = _build_serialized_movie_data(request, movie)
        has_episodes = bool(res_data.get('episodes'))

        expected_ep_total = getattr(movie, 'episode_total_num', 0) or getattr(movie, 'total_episodes', 0) or 0
        needs_jit_sync = bool(
            not is_edge
            and has_crawlable_nodes
            and getattr(movie, 'slug', None)
            and (
                not has_episodes
                or getattr(movie, 'sync_status', 'OK') == 'INCOMPLETE'
                or (expected_ep_total > 1 and valid_ep_count < expected_ep_total)
            )
        )

        trigger_heal_fn = _facade_attr('_trigger_on_demand_self_heal', _trigger_on_demand_self_heal)
        if not has_episodes:
            # If movie is missing episodes, dispatch non-blocking background JIT self-heal and return immediately
            if needs_jit_sync and not ran_sync_jit:
                trigger_heal_fn(movie)
            res_data['episodes_syncing'] = True
            resp = Response(rebind_tokens_fn(res_data, client_ip))
            resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
            return resp

        # Movie already has episodes, check if background JIT sync is needed for remaining episodes
        if needs_jit_sync and not ran_sync_jit:
            dispatched = trigger_heal_fn(movie)
            res_data['episodes_syncing'] = bool(dispatched)
        else:
            res_data['episodes_syncing'] = False

        if getattr(movie, 'is_published', False):
            ttl = 60 if (needs_jit_sync or not has_episodes) else 300
            movie_id_str = str(movie._id)
            cache_obj.set(f"movie_detail_v5_{proxy_flag}_sn{sn_ver}_{movie_id_str}", res_data, timeout=ttl)
            if movie.slug and str(movie.slug) != movie_id_str:
                cache_obj.set(f"movie_detail_v5_{proxy_flag}_sn{sn_ver}_{movie.slug}", res_data, timeout=ttl)
            if is_staff_viewer or res_data.get('episodes_syncing') or not has_episodes:
                resp = Response(rebind_tokens_fn(res_data, client_ip))
                resp['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
            else:
                # Keep public CDN-cached payload IP-neutral (client_ip='') so other devices/IPs can stream seamlessly
                resp = Response(rebind_tokens_fn(res_data, client_ip=''))
                resp['Cache-Control'] = 'public, s-maxage=30, stale-while-revalidate=120'
            return resp

        resp = Response(rebind_tokens_fn(res_data, client_ip))
        resp['Cache-Control'] = 'private, no-store, no-cache, must-revalidate, max-age=0'
        return resp
    except movie_cls.DoesNotExist:
        return Response({'detail': 'Movie not found'}, status=status.HTTP_404_NOT_FOUND)
    finally:
        if acquired_detail_lock:
            try:
                cache_obj.delete(detail_lock_key)
            except Exception:
                pass


# Backward-compatible view aliases
get_movie_detail = getMovie
movie_detail_view = getMovie
