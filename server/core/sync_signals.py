"""
Coalesced, transaction.on_commit-safe cache invalidation and Core->Edge sync dispatcher.
Zero raw threading.Thread spawning; Redis/cache-backed outbox drained via Celery Beat.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
import time
from typing import Any

import requests
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save

from core.cache_keys import (
    ACTIVE_SERVER_NODES_KEY,
    SERVER_NODES_VERSION_KEY,
    SYNC_OUTBOX_KEY,
    _safe_delete_many,
    ads_cache_keys,
    bump_movie_catalog_version,
    bump_server_nodes_version,
    clear_user_revocation_keys,
    hero_cache_keys,
    invalidate_ads_caches,
    invalidate_hero_caches,
    invalidate_movie_caches,
    invalidate_site_settings_caches,
    invalidate_taxonomy_caches,
    invalidate_user_sec_cache,
    movie_detail_keys,
    set_user_revocation_keys,
    site_settings_cache_keys,
    sync_user_sec_cache,
    taxonomy_cache_keys,
)

logger = logging.getLogger('core.sync')

SYNC_OUTBOX_MAX_ITEMS = 200
SYNC_OUTBOX_TTL_SECONDS = 86400
SYNC_COALESCE_TTL_SECONDS = 2
_SYNC_OUTBOX_FLUSH_LOCK_KEY = 'sync_purge_outbox_flush_lock_v1'
_LOCAL_OUTBOX_LOCK = threading.Lock()
_LUA_DRAIN_LIST = (
    "local items = redis.call('lrange', KEYS[1], 0, -1) "
    "redis.call('del', KEYS[1]) "
    "return items"
)


def _get_outbox_redis_conn():
    try:
        from django_redis import get_redis_connection
        return get_redis_connection('default')
    except Exception:
        return None


def _get_configured_edge_sync_url() -> str:
    """
    Return the remote Edge sync base URL when explicitly configured via EDGE_SYNC_URL,
    or via non-loopback EDGE_INTERNAL_URL on origin/core nodes. Returns '' in local/all mode.
    """
    explicit = (
        getattr(settings, 'EDGE_SYNC_URL', '')
        or os.environ.get('EDGE_SYNC_URL', '')
        or ''
    ).strip().rstrip('/')
    if explicit:
        return explicit

    role = getattr(settings, 'SERVER_ROLE', 'all').strip().lower()
    if role not in ('origin', 'core'):
        return ''

    edge_internal = (getattr(settings, 'EDGE_INTERNAL_URL', '') or '').strip().rstrip('/')
    if not edge_internal:
        return ''

    is_loopback = any(edge_internal.startswith(prefix) for prefix in (
        'http://127.0.0.1', 'https://127.0.0.1',
        'http://localhost', 'https://localhost',
        'http://backend', 'https://backend',
    ))
    return '' if is_loopback else edge_internal


def _perform_local_key_purge(cache_keys: list[str] | None) -> None:
    """Fast (<1ms) local cache key/pattern deletion without HTTP roundtrips."""
    if not cache_keys:
        return
    plain_keys: list[str] = []
    patterns: list[str] = []
    needs_catalog_bump = False

    for raw_key in cache_keys:
        key = str(raw_key or '').strip()
        if not key:
            continue
        if key == 'movies_list_*' or key in ('home_featured_movies', 'home_recent_movies'):
            needs_catalog_bump = True
        if key.startswith('movie_detail_') and not key.startswith(('movie_detail_v4_', 'movie_detail_v5_')):
            slug_part = key[len('movie_detail_'):]
            if slug_part:
                plain_keys.extend(movie_detail_keys(slug=slug_part))
        if '*' in key:
            patterns.append(key)
        else:
            plain_keys.append(key)

    _safe_delete_many(plain_keys, patterns=patterns)

    if needs_catalog_bump:
        bump_movie_catalog_version()


def enqueue_sync_outbox(payload: dict[str, Any]) -> int:
    """
    Append a failed Edge sync payload to the atomic Redis-list (or lock-guarded cache list)
    outbox, strictly capped at SYNC_OUTBOX_MAX_ITEMS (200).
    """
    item = dict(payload)
    redis_conn = _get_outbox_redis_conn()
    if redis_conn is not None:
        try:
            serialized = json.dumps(item, ensure_ascii=False)
            pipe = redis_conn.pipeline()
            pipe.rpush(SYNC_OUTBOX_KEY, serialized)
            pipe.ltrim(SYNC_OUTBOX_KEY, -SYNC_OUTBOX_MAX_ITEMS, -1)
            pipe.expire(SYNC_OUTBOX_KEY, SYNC_OUTBOX_TTL_SECONDS)
            pipe.llen(SYNC_OUTBOX_KEY)
            res = pipe.execute()
            return int(res[-1] or 0)
        except Exception as exc:
            logger.warning("Redis sync outbox enqueue failed; falling back to Django cache: %s", exc)

    try:
        with _LOCAL_OUTBOX_LOCK:
            items = cache.get(SYNC_OUTBOX_KEY)
            outbox = list(items) if isinstance(items, list) else []
            outbox.append(item)
            if len(outbox) > SYNC_OUTBOX_MAX_ITEMS:
                outbox = outbox[-SYNC_OUTBOX_MAX_ITEMS:]
            cache.set(SYNC_OUTBOX_KEY, outbox, timeout=SYNC_OUTBOX_TTL_SECONDS)
            return len(outbox)
    except Exception as exc:
        logger.warning("Failed persisting sync payload to cache outbox: %s", exc)
        return 0


def dispatch_sync_webhook(payload: dict[str, Any], *, enqueue_on_failure: bool = True) -> bool:
    """
    Deliver HMAC-SHA256 signed sync-purge HTTP POST to configured Edge node.
    Called from Celery tasks (`dispatch_sync_purge_task` / `retry_sync_outbox_task`),
    NEVER from raw request threads.
    """
    edge_url = _get_configured_edge_sync_url()
    if not edge_url:
        _perform_local_key_purge(payload.get('cache_keys') or [])
        return True

    secret = (getattr(settings, 'INTERNAL_SYNC_SECRET', '') or '').strip()
    if not secret:
        logger.warning("EDGE_SYNC_URL is configured but INTERNAL_SYNC_SECRET is empty; skipping Edge webhook.")
        return False

    outbound = dict(payload)
    outbound['timestamp'] = float(outbound.get('timestamp') or time.time())
    endpoint = f"{edge_url}/api/internal/sync-purge/"
    raw_body = json.dumps(outbound, ensure_ascii=False)
    signature = hmac.new(
        secret.encode('utf-8'),
        f"{outbound['timestamp']}.{raw_body}".encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()

    headers = {
        'Content-Type': 'application/json',
        'X-Sync-Signature': signature,
    }

    max_retries = 3
    backoff = 0.5
    for attempt in range(max_retries):
        try:
            resp = requests.post(
                endpoint,
                data=raw_body.encode('utf-8'),
                headers=headers,
                timeout=3,
                allow_redirects=False,
            )
            if resp.status_code == 200:
                return True
            logger.warning(
                "Sync-purge webhook attempt %d/%d to %s returned HTTP %s",
                attempt + 1,
                max_retries,
                endpoint,
                resp.status_code,
            )
        except Exception as exc:
            logger.warning(
                "Sync-purge webhook attempt %d/%d to %s failed: %s",
                attempt + 1,
                max_retries,
                endpoint,
                exc,
            )
        if attempt + 1 < max_retries:
            time.sleep(backoff)
            backoff *= 2

    if enqueue_on_failure:
        enqueue_sync_outbox(outbound)
    return False


def flush_pending_outbox() -> dict[str, int]:
    """
    Drain the atomic Redis-list / lock-guarded sync outbox (`sync_purge_outbox_v1`) when Edge recovers.
    Invoked periodically by Celery task `retry_sync_outbox_task`.
    """
    if not cache.add(_SYNC_OUTBOX_FLUSH_LOCK_KEY, '1', timeout=55):
        return {'processed': 0, 'succeeded': 0, 'requeued': 0, 'locked': 1}

    try:
        items: list[dict[str, Any]] = []
        redis_conn = _get_outbox_redis_conn()
        used_redis = False
        if redis_conn is not None:
            try:
                raw_entries = redis_conn.eval(_LUA_DRAIN_LIST, 1, SYNC_OUTBOX_KEY) or []
                used_redis = True
                for raw in raw_entries[-SYNC_OUTBOX_MAX_ITEMS:]:
                    try:
                        raw_str = raw.decode('utf-8') if isinstance(raw, (bytes, bytearray)) else str(raw)
                        parsed = json.loads(raw_str)
                        if isinstance(parsed, dict):
                            items.append(parsed)
                    except (ValueError, TypeError):
                        continue
            except Exception as exc:
                logger.warning("Redis sync outbox drain failed; falling back to Django cache: %s", exc)
                used_redis = False

        if not used_redis:
            with _LOCAL_OUTBOX_LOCK:
                raw_items = cache.get(SYNC_OUTBOX_KEY)
                if isinstance(raw_items, list) and raw_items:
                    items = [dict(i) for i in raw_items[-SYNC_OUTBOX_MAX_ITEMS:] if isinstance(i, dict)]
                    cache.delete(SYNC_OUTBOX_KEY)

        if not items:
            return {'processed': 0, 'succeeded': 0, 'requeued': 0}

        succeeded = 0
        failed_items: list[dict[str, Any]] = []
        for item in items:
            refreshed = dict(item)
            refreshed['timestamp'] = time.time()
            if dispatch_sync_webhook(refreshed, enqueue_on_failure=False):
                succeeded += 1
            else:
                failed_items.append(refreshed)

        if failed_items:
            if used_redis and redis_conn is not None:
                try:
                    pipe = redis_conn.pipeline()
                    for failed in reversed(failed_items):
                        pipe.lpush(SYNC_OUTBOX_KEY, json.dumps(failed, ensure_ascii=False))
                    pipe.ltrim(SYNC_OUTBOX_KEY, -SYNC_OUTBOX_MAX_ITEMS, -1)
                    pipe.expire(SYNC_OUTBOX_KEY, SYNC_OUTBOX_TTL_SECONDS)
                    pipe.execute()
                except Exception as exc:
                    logger.warning("Redis sync outbox requeue failed: %s", exc)
            else:
                with _LOCAL_OUTBOX_LOCK:
                    concurrent_items = cache.get(SYNC_OUTBOX_KEY)
                    merged = failed_items + (list(concurrent_items) if isinstance(concurrent_items, list) else [])
                    cache.set(
                        SYNC_OUTBOX_KEY,
                        merged[-SYNC_OUTBOX_MAX_ITEMS:],
                        timeout=SYNC_OUTBOX_TTL_SECONDS,
                    )

        return {
            'processed': len(items),
            'succeeded': succeeded,
            'requeued': len(failed_items),
        }
    finally:
        cache.delete(_SYNC_OUTBOX_FLUSH_LOCK_KEY)


def _trigger_local_isr_revalidation(
    revalidate_paths: list[str],
    tags: list[str],
) -> bool:
    """
    Trigger non-blocking Next.js On-Demand ISR revalidation in `SERVER_ROLE='all'`
    (and single-node Origin/Core without remote Edge) when `FRONTEND_INTERNAL_URL`
    and `REVALIDATE_SECRET` are configured (`[B-H9]`).
    """
    if not revalidate_paths and not tags:
        return False
    try:
        from core.services.revalidation_service import trigger_nextjs_revalidation
        return bool(trigger_nextjs_revalidation(paths=revalidate_paths, tags=tags))
    except Exception as exc:
        logger.debug("Local Next.js ISR revalidation skipped/failed: %s", exc)
        return False


def _dispatch_edge_async(
    *,
    cache_keys: list[str],
    revalidate_paths: list[str],
    tags: list[str],
    scope: str,
) -> bool:
    """
    Coalesce rapid updates by `scope` (TTL 2s) and either:
    - Enqueue HMAC-signed Edge webhook to Celery when `EDGE_SYNC_URL` (or remote `EDGE_INTERNAL_URL`) is configured; OR
    - Fire non-blocking Next.js ISR revalidation directly in `SERVER_ROLE='all'` mode (`[B-H9]`).
    """
    edge_url = _get_configured_edge_sync_url()
    role = getattr(settings, 'SERVER_ROLE', 'all').strip().lower()

    if not edge_url:
        if role not in ('all', 'origin', 'core') or (not revalidate_paths and not tags):
            return False
        debounce_key = f"sync_coalesce:{scope}"
        try:
            if not cache.add(debounce_key, '1', timeout=SYNC_COALESCE_TTL_SECONDS):
                return False
        except Exception as exc:
            logger.debug("sync_coalesce cache.add failed for local ISR scope '%s': %s", scope, exc)
        return _trigger_local_isr_revalidation(revalidate_paths, tags)

    debounce_key = f"sync_coalesce:{scope}"
    try:
        if not cache.add(debounce_key, '1', timeout=SYNC_COALESCE_TTL_SECONDS):
            return False
    except Exception as exc:
        logger.debug("sync_coalesce cache.add failed for scope '%s': %s", scope, exc)

    try:
        from core.tasks import dispatch_sync_purge_task
        dispatch_sync_purge_task.delay(
            cache_keys=cache_keys,
            revalidate_paths=revalidate_paths,
            tags=tags,
        )
        return True
    except Exception as exc:
        logger.warning(
            "Celery dispatch_sync_purge_task.delay failed for scope '%s' (%s); saving to cache outbox.",
            scope,
            exc,
        )
        enqueue_sync_outbox({
            'cache_keys': cache_keys,
            'revalidate_paths': revalidate_paths,
            'tags': tags,
            'tag': tags[0] if tags else 'general',
            'timestamp': time.time(),
        })
        return False


def queue_sync_event(
    cache_keys: list[str] | None = None,
    revalidate_paths: list[str] | None = None,
    tag: str = 'general',
    tags: list[str] | None = None,
    scope: str | None = None,
) -> None:
    """
    Invalidate local cache synchronously in <1ms and queue coalesced Edge webhook to Celery
    when EDGE_SYNC_URL is configured. NEVER spawns raw threading.Thread!
    """
    role = getattr(settings, 'SERVER_ROLE', 'all').strip().lower()
    if role not in ('origin', 'core', 'all'):
        return

    keys = [str(k) for k in (cache_keys or []) if k]
    paths = [str(p) for p in (revalidate_paths or []) if p]
    merged_tags = list(dict.fromkeys(([str(t) for t in (tags or []) if t] + ([str(tag)] if tag else []))))

    # 1. Local cache invalidation runs synchronously in <1ms
    _perform_local_key_purge(keys)

    # 2. Only queue remote Edge HTTP webhook to Celery when configured (debounced per scope)
    effective_scope = str(scope or (merged_tags[0] if merged_tags else 'general'))
    _dispatch_edge_async(
        cache_keys=keys,
        revalidate_paths=paths,
        tags=merged_tags,
        scope=effective_scope,
    )


def _resolve_related_movie_slug(instance: Any, movie_id: Any) -> str:
    """Resolve movie slug without extra DB queries when already cached on the instance."""
    cached_movie = instance._state.fields_cache.get('movie') if hasattr(instance, '_state') else None
    if cached_movie is not None:
        return str(getattr(cached_movie, 'slug', '') or '').strip()
    if not movie_id:
        return ''
    try:
        from core.models import Movie
        slug = Movie.objects.filter(pk=movie_id).values_list('slug', flat=True).first()
        return str(slug or '').strip()
    except Exception as exc:
        logger.debug("Unable to resolve movie slug for movie_id=%s: %s", movie_id, exc)
        return ''


_REGISTERED_RECEIVERS: list[Any] = []


def register_sync_signals() -> None:
    """Register transaction.on_commit-safe cache & Edge sync signals across all public UI models."""
    from core.models import (
        Actor,
        Advertisement,
        Category,
        Collection,
        CommunitySectionConfig,
        Episode,
        EpisodeServer,
        HeroBannerItem,
        HeroBannerSettings,
        Movie,
        PromoBanner,
        Review,
        SiteAppearanceConfig,
        SiteFooterConfig,
        SlugRedirect,
        SpotlightConfig,
        SystemSetting,
        UserProfile,
        ServerNode,
    )
    try:
        from watch_together.models import WatchTogetherSetting
    except ImportError:
        WatchTogetherSetting = None

    def _connect(signal, func, sender, uid: str):
        _REGISTERED_RECEIVERS.append(func)
        signal.connect(func, sender=sender, weak=False, dispatch_uid=uid)

    def on_movie_change(sender, instance, **kwargs):
        movie_id = str(instance.pk) if instance.pk else None
        slug = str(getattr(instance, 'slug', '') or '').strip() or None

        def _commit_cb():
            deleted_keys = invalidate_movie_caches(movie_id=movie_id, slug=slug, bump_catalog=True)
            paths = ['/', '/loc-phim']
            if slug:
                paths.append(f"/movie/{slug}")
            _dispatch_edge_async(
                cache_keys=deleted_keys,
                revalidate_paths=paths,
                tags=['movie'],
                scope=f"movie:{movie_id or slug or 'global'}",
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_movie_change, Movie, 'sync_movie_post_save')
    _connect(post_delete, on_movie_change, Movie, 'sync_movie_post_delete')

    def on_episode_change(sender, instance, **kwargs):
        ep_pk = str(instance.pk) if instance.pk else ''
        movie_id = str(getattr(instance, 'movie_id', '') or '').strip() or None
        cached_movie = instance._state.fields_cache.get('movie') if hasattr(instance, '_state') else None
        cached_slug = str(getattr(cached_movie, 'slug', '') or '').strip() if cached_movie is not None else ''

        def _commit_cb():
            scope = f"episode:{movie_id or ep_pk}"
            debounce_key = f"sync_coalesce:{scope}"
            slug = cached_slug
            acquired_window = False
            try:
                acquired_window = bool(cache.add(debounce_key, '1', timeout=SYNC_COALESCE_TTL_SECONDS))
            except Exception as exc:
                logger.debug("Episode coalesce check failed: %s", exc)
                acquired_window = True

            if not slug and acquired_window and movie_id:
                slug = _resolve_related_movie_slug(instance, movie_id)

            deleted_keys = invalidate_movie_caches(
                movie_id=movie_id,
                slug=slug or None,
                bump_catalog=acquired_window,
            )
            if ep_pk:
                _perform_local_key_purge([f"clean_m3u8:{ep_pk}:*"])

            if _get_configured_edge_sync_url():
                if acquired_window:
                    paths = [f"/movie/{slug}"] if slug else ['/']
                    edge_keys = list(deleted_keys)
                    if ep_pk:
                        edge_keys.append(f"clean_m3u8:{ep_pk}:*")
                    try:
                        from core.tasks import dispatch_sync_purge_task
                        dispatch_sync_purge_task.delay(
                            cache_keys=edge_keys,
                            revalidate_paths=paths,
                            tags=['episode'],
                        )
                    except Exception as exc:
                        logger.warning("Celery episode sync dispatch failed (%s); saving to outbox.", exc)
                        enqueue_sync_outbox({
                            'cache_keys': edge_keys,
                            'revalidate_paths': paths,
                            'tags': ['episode'],
                            'tag': 'episode',
                            'timestamp': time.time(),
                        })
                elif ep_pk:
                    enqueue_sync_outbox({
                        'cache_keys': [f"clean_m3u8:{ep_pk}:*"],
                        'revalidate_paths': [],
                        'tags': ['episode'],
                        'tag': 'episode',
                        'timestamp': time.time(),
                    })
            elif acquired_window:
                paths = [f"/movie/{slug}"] if slug else ['/']
                role = getattr(settings, 'SERVER_ROLE', 'all').strip().lower()
                if role in ('all', 'origin', 'core'):
                    _trigger_local_isr_revalidation(paths, ['episode'])

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_episode_change, Episode, 'sync_episode_post_save')
    _connect(post_delete, on_episode_change, Episode, 'sync_episode_post_delete')

    def on_server_change(sender, instance, **kwargs):
        movie_id = str(getattr(instance, 'movie_id', '') or '').strip() or None
        cached_movie = instance._state.fields_cache.get('movie') if hasattr(instance, '_state') else None
        cached_slug = str(getattr(cached_movie, 'slug', '') or '').strip() if cached_movie is not None else ''

        def _commit_cb():
            slug = cached_slug or _resolve_related_movie_slug(instance, movie_id)
            deleted_keys = invalidate_movie_caches(
                movie_id=movie_id,
                slug=slug or None,
                bump_catalog=False,
            )
            paths = [f"/movie/{slug}"] if slug else []
            _dispatch_edge_async(
                cache_keys=deleted_keys,
                revalidate_paths=paths,
                tags=['episode_server'],
                scope=f"episode_server:{movie_id or 'global'}",
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_server_change, EpisodeServer, 'sync_episode_server_post_save')
    _connect(post_delete, on_server_change, EpisodeServer, 'sync_episode_server_post_delete')

    def on_server_node_change(sender, instance, **kwargs):
        def _commit_cb():
            bump_server_nodes_version()
            keys = invalidate_site_settings_caches()
            _dispatch_edge_async(
                cache_keys=list(dict.fromkeys(keys + [SERVER_NODES_VERSION_KEY, ACTIVE_SERVER_NODES_KEY])),
                revalidate_paths=['/'],
                tags=['server_nodes'],
                scope='server_node',
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_server_node_change, ServerNode, 'sync_server_node_post_save')
    _connect(post_delete, on_server_node_change, ServerNode, 'sync_server_node_post_delete')

    def on_ad_change(sender, instance, **kwargs):
        ad_pk = str(instance.pk) if instance.pk else ''

        def _commit_cb():
            deleted_keys = invalidate_ads_caches()
            if ad_pk:
                cache.delete(f"ad_exists_{ad_pk}")
                deleted_keys.append(f"ad_exists_{ad_pk}")
            _dispatch_edge_async(
                cache_keys=deleted_keys,
                revalidate_paths=['/'],
                tags=['ad'],
                scope='ad',
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_ad_change, Advertisement, 'sync_ad_post_save')
    _connect(post_delete, on_ad_change, Advertisement, 'sync_ad_post_delete')

    def on_promo_banner_change(sender, instance, **kwargs):
        def _commit_cb():
            keys = invalidate_ads_caches() + invalidate_site_settings_caches()
            _dispatch_edge_async(
                cache_keys=list(dict.fromkeys(keys)),
                revalidate_paths=['/'],
                tags=['promo_banner'],
                scope='promo_banner',
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_promo_banner_change, PromoBanner, 'sync_promo_banner_post_save')
    _connect(post_delete, on_promo_banner_change, PromoBanner, 'sync_promo_banner_post_delete')

    def on_hero_item_change(sender, instance, **kwargs):
        def _commit_cb():
            deleted_keys = invalidate_hero_caches()
            _dispatch_edge_async(
                cache_keys=deleted_keys,
                revalidate_paths=['/', '/phimhay'],
                tags=['hero-banners'],
                scope='hero',
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_hero_item_change, HeroBannerItem, 'sync_hero_item_post_save')
    _connect(post_delete, on_hero_item_change, HeroBannerItem, 'sync_hero_item_post_delete')

    def on_hero_settings_change(sender, instance, **kwargs):
        def _commit_cb():
            deleted_keys = invalidate_hero_caches()
            _dispatch_edge_async(
                cache_keys=deleted_keys,
                revalidate_paths=['/', '/phimhay'],
                tags=['hero-banners'],
                scope='hero_settings',
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_hero_settings_change, HeroBannerSettings, 'sync_hero_settings_post_save')
    _connect(post_delete, on_hero_settings_change, HeroBannerSettings, 'sync_hero_settings_post_delete')

    def on_appearance_change(sender, instance, **kwargs):
        def _commit_cb():
            keys = invalidate_hero_caches() + invalidate_site_settings_caches()
            _dispatch_edge_async(
                cache_keys=list(dict.fromkeys(keys)),
                revalidate_paths=['/'],
                tags=['appearance'],
                scope='appearance',
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_appearance_change, SiteAppearanceConfig, 'sync_appearance_post_save')
    _connect(post_delete, on_appearance_change, SiteAppearanceConfig, 'sync_appearance_post_delete')

    def on_footer_change(sender, instance, **kwargs):
        def _commit_cb():
            deleted_keys = invalidate_site_settings_caches()
            _dispatch_edge_async(
                cache_keys=deleted_keys,
                revalidate_paths=['/'],
                tags=['site_footer'],
                scope='site_footer',
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_footer_change, SiteFooterConfig, 'sync_footer_post_save')
    _connect(post_delete, on_footer_change, SiteFooterConfig, 'sync_footer_post_delete')

    def on_setting_change(sender, instance, **kwargs):
        setting_key = str(getattr(instance, 'key', '') or '').strip()
        if setting_key == 'site_config_version':
            return
        setting_pk = str(instance.pk) if instance.pk else ''

        def _commit_cb():
            deleted_keys = invalidate_site_settings_caches()
            if setting_pk:
                cache.delete(f"setting_{setting_pk}")
                deleted_keys.append(f"setting_{setting_pk}")
            _dispatch_edge_async(
                cache_keys=deleted_keys,
                revalidate_paths=['/'],
                tags=['system_setting'],
                scope='system_setting',
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_setting_change, SystemSetting, 'sync_setting_post_save')
    _connect(post_delete, on_setting_change, SystemSetting, 'sync_setting_post_delete')

    def on_category_change(sender, instance, **kwargs):
        def _commit_cb():
            deleted_keys = invalidate_taxonomy_caches()
            _dispatch_edge_async(
                cache_keys=deleted_keys,
                revalidate_paths=['/', '/loc-phim'],
                tags=['taxonomy'],
                scope='taxonomy',
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_category_change, Category, 'sync_category_post_save')
    _connect(post_delete, on_category_change, Category, 'sync_category_post_delete')

    def on_collection_change(sender, instance, **kwargs):
        coll_slug = str(getattr(instance, 'slug', '') or '').strip() or None

        def _commit_cb():
            deleted_keys = invalidate_taxonomy_caches(collection_slug=coll_slug)
            paths = ['/', '/loc-phim']
            if coll_slug:
                paths.append(f"/collection/{coll_slug}")
            _dispatch_edge_async(
                cache_keys=deleted_keys,
                revalidate_paths=paths,
                tags=['collection'],
                scope=f"collection:{coll_slug or 'global'}",
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_collection_change, Collection, 'sync_collection_post_save')
    _connect(post_delete, on_collection_change, Collection, 'sync_collection_post_delete')

    def on_slug_redirect_change(sender, instance, **kwargs):
        old_slug = str(getattr(instance, 'old_slug', '') or '').strip()
        new_slug = str(getattr(instance, 'new_slug', '') or '').strip()

        def _commit_cb():
            keys = [f"slug_redirect_{old_slug}"] + movie_detail_keys(slug=old_slug) + movie_detail_keys(slug=new_slug)
            _perform_local_key_purge(keys)
            paths = [p for p in (f"/movie/{old_slug}" if old_slug else '', f"/movie/{new_slug}" if new_slug else '') if p]
            _dispatch_edge_async(
                cache_keys=keys,
                revalidate_paths=paths,
                tags=['slug_redirect'],
                scope=f"slug_redirect:{old_slug}",
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_slug_redirect_change, SlugRedirect, 'sync_slug_redirect_post_save')
    _connect(post_delete, on_slug_redirect_change, SlugRedirect, 'sync_slug_redirect_post_delete')

    def on_spotlight_change(sender, instance, **kwargs):
        def _commit_cb():
            deleted_keys = invalidate_hero_caches()
            extra_keys = ['spotlight_config_v1', 'spotlight_section_data']
            _perform_local_key_purge(extra_keys)
            _dispatch_edge_async(
                cache_keys=list(dict.fromkeys([*deleted_keys, *extra_keys])),
                revalidate_paths=['/', '/phimhay'],
                tags=['spotlight', 'hero-banners'],
                scope='spotlight',
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_spotlight_change, SpotlightConfig, 'sync_spotlight_post_save')
    _connect(post_delete, on_spotlight_change, SpotlightConfig, 'sync_spotlight_post_delete')

    def on_community_section_change(sender, instance, **kwargs):
        def _commit_cb():
            deleted_keys = invalidate_hero_caches()
            extra_keys = ['community_section_config_v1', 'community_ranking_data']
            _perform_local_key_purge(extra_keys)
            _dispatch_edge_async(
                cache_keys=list(dict.fromkeys([*deleted_keys, *extra_keys])),
                revalidate_paths=['/', '/phimhay'],
                tags=['community_section', 'hero-banners'],
                scope='community_section',
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_community_section_change, CommunitySectionConfig, 'sync_comm_sec_post_save')
    _connect(post_delete, on_community_section_change, CommunitySectionConfig, 'sync_comm_sec_post_delete')

    def on_actor_change(sender, instance, **kwargs):
        actor_id = str(instance.pk) if getattr(instance, 'pk', None) else ''

        def _commit_cb():
            bump_movie_catalog_version()
            actor_keys = [f"actor_detail_{actor_id}"] if actor_id else []
            actor_patterns = ['actors_list_*', 'actor_*']
            _safe_delete_many(actor_keys, patterns=actor_patterns)
            paths = ['/actor'] + ([f"/actor/{actor_id}"] if actor_id else [])
            _dispatch_edge_async(
                cache_keys=list(dict.fromkeys([*actor_keys, *actor_patterns])),
                revalidate_paths=paths,
                tags=['actor'],
                scope=f"actor:{actor_id or 'global'}",
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_actor_change, Actor, 'sync_actor_post_save')
    _connect(post_delete, on_actor_change, Actor, 'sync_actor_post_delete')

    def on_review_change(sender, instance, **kwargs):
        review_pk = str(instance.pk) if getattr(instance, 'pk', None) else ''
        movie_id = str(getattr(instance, 'movie_id', '') or '').strip() or None
        cached_movie = instance._state.fields_cache.get('movie') if hasattr(instance, '_state') else None
        cached_slug = str(getattr(cached_movie, 'slug', '') or '').strip() if cached_movie is not None else ''

        def _commit_cb():
            slug = cached_slug or _resolve_related_movie_slug(instance, movie_id)
            movie_keys = invalidate_movie_caches(
                movie_id=movie_id,
                slug=slug or None,
                bump_catalog=False,
            )
            hero_keys = invalidate_hero_caches()
            review_patterns = ['appearance_community_ranking_v1_*']
            if movie_id:
                review_patterns.extend([f"reviews_movie_{movie_id}*", f"reviews_summary_{movie_id}*"])
            _safe_delete_many([], patterns=review_patterns)
            paths = ['/', '/phimhay'] + ([f"/movie/{slug}"] if slug else [])
            _dispatch_edge_async(
                cache_keys=list(dict.fromkeys([*movie_keys, *hero_keys, *review_patterns])),
                revalidate_paths=paths,
                tags=['review'],
                scope=f"review:{movie_id or review_pk or 'global'}",
            )

        transaction.on_commit(_commit_cb)

    _connect(post_save, on_review_change, Review, 'sync_review_post_save')
    _connect(post_delete, on_review_change, Review, 'sync_review_post_delete')

    if WatchTogetherSetting is not None:
        def on_wt_settings_change(sender, instance, **kwargs):
            def _commit_cb():
                try:
                    from watch_together.settings_cache import invalidate_watch_settings_cache
                    invalidate_watch_settings_cache()
                except Exception as exc:
                    logger.debug("invalidate_watch_settings_cache failed: %s", exc)
                wt_keys = ['wt:settings:singleton', 'watch_together_settings']
                _perform_local_key_purge(wt_keys)
                _dispatch_edge_async(
                    cache_keys=wt_keys,
                    revalidate_paths=[],
                    tags=['watch_together_settings'],
                    scope='watch_together_settings',
                )

            transaction.on_commit(_commit_cb)

        _connect(post_save, on_wt_settings_change, WatchTogetherSetting, 'sync_wt_setting_post_save')
        _connect(post_delete, on_wt_settings_change, WatchTogetherSetting, 'sync_wt_setting_post_delete')

    def capture_user_profile_ban_state(sender, instance, raw=False, update_fields=None, **kwargs):
        if raw or instance._state.adding or not instance.pk:
            instance._prev_is_banned = None
            instance._prev_tier = None
            return
        if update_fields is not None:
            tracked = set(update_fields)
            if 'is_banned' not in tracked and 'tier' not in tracked:
                instance._prev_is_banned = None
                instance._prev_tier = None
                return
        row = sender.objects.filter(pk=instance.pk).values('is_banned', 'tier').first()
        if row:
            instance._prev_is_banned = bool(row.get('is_banned'))
            instance._prev_tier = str(row.get('tier') or '').strip()
        else:
            instance._prev_is_banned = None
            instance._prev_tier = None

    _connect(pre_save, capture_user_profile_ban_state, UserProfile, 'sync_user_profile_pre_save')

    def on_user_profile_change(sender, instance, created=False, update_fields=None, **kwargs):
        user_id = instance.user_id
        # Always invalidate stale O(1) user_sec:{user_id} cache on UserProfile mutation
        # so direct ORM saves (e.g. ban, role, token_version) never serve stale cache state.
        invalidate_user_sec_cache(user_id)
        is_banned = bool(instance.is_banned)
        prev_is_banned = getattr(instance, '_prev_is_banned', None)
        if hasattr(instance, '_prev_is_banned'):
            delattr(instance, '_prev_is_banned')

        prev_tier = getattr(instance, '_prev_tier', None)
        if hasattr(instance, '_prev_tier'):
            delattr(instance, '_prev_tier')
        current_tier = str(getattr(instance, 'tier', '') or '').strip()
        explicit_tier_field = update_fields is not None and 'tier' in set(update_fields)
        tier_changed = (not created) and (
            (prev_tier is not None and prev_tier != current_tier)
            or explicit_tier_field
        )

        explicit_ban_field = update_fields is not None and 'is_banned' in set(update_fields)
        unbanned = (not is_banned) and (prev_is_banned is True or (not created and explicit_ban_field))
        user_cache_keys = [
            f"user_profile_{user_id}",
            f"user_session_{user_id}",
            f"user_session:{user_id}",
        ]

        if is_banned:
            def _ban_commit():
                set_user_revocation_keys(user_id)
                try:
                    sync_user_sec_cache(instance.user, instance)
                except Exception:
                    pass
                _perform_local_key_purge(user_cache_keys)
                _dispatch_edge_async(
                    cache_keys=user_cache_keys,
                    revalidate_paths=[],
                    tags=['ban_user', 'user_tier'] if tier_changed else ['ban_user'],
                    scope=f"ban_user:{user_id}",
                )

            transaction.on_commit(_ban_commit)
        elif unbanned:
            def _unban_commit():
                cleared_keys = clear_user_revocation_keys(user_id)
                try:
                    sync_user_sec_cache(instance.user, instance)
                except Exception:
                    pass
                _perform_local_key_purge(user_cache_keys)
                _dispatch_edge_async(
                    cache_keys=list(dict.fromkeys(cleared_keys + user_cache_keys)),
                    revalidate_paths=[],
                    tags=['unban_user', 'user_tier'] if tier_changed else ['unban_user'],
                    scope=f"unban_user:{user_id}",
                )

            transaction.on_commit(_unban_commit)
        elif tier_changed:
            def _tier_commit():
                try:
                    sync_user_sec_cache(instance.user, instance)
                except Exception:
                    pass
                _perform_local_key_purge(user_cache_keys)
                _dispatch_edge_async(
                    cache_keys=user_cache_keys,
                    revalidate_paths=[],
                    tags=['user_tier'],
                    scope=f"user_tier:{user_id}",
                )

            transaction.on_commit(_tier_commit)

    _connect(post_save, on_user_profile_change, UserProfile, 'sync_user_profile_post_save')

    from django.contrib.auth.models import User

    def on_auth_user_sec_change(sender, instance, **kwargs):
        uid = getattr(instance, 'id', None)
        if uid is not None:
            invalidate_user_sec_cache(uid)

    _connect(post_save, on_auth_user_sec_change, User, 'sync_auth_user_sec_post_save')
    _connect(post_delete, on_auth_user_sec_change, User, 'sync_auth_user_sec_post_delete')
