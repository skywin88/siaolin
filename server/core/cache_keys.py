"""
Single Source of Truth (SSOT) for all Django/Redis cache keys, version bumpers,
and targeted cache invalidation helpers across Core & Edge nodes.
"""

from __future__ import annotations

from contextlib import contextmanager
import fnmatch
import logging
import os
import secrets
import time
from typing import Any

from django.core.cache import cache

logger = logging.getLogger('core.cache_keys')

# ==============================================================================
# CANONICAL CACHE KEY CONSTANTS
# ==============================================================================

MOVIE_CATALOG_VERSION_KEY = 'movie_catalog_version'
HERO_VERSION_KEY = 'dashboard_curated_hero_version'
ACTIVE_ADS_KEY = 'active_ads_payload_v1'
PUBLIC_HERO_BANNERS_KEY = 'public_hero_banners_v1'
SITE_BOOTSTRAP_KEY = 'site_bootstrap_ssot_v1'
PUBLIC_SITE_CONFIG_KEY = 'public_site_config_v1'
APPEARANCE_CONFIG_KEY = 'site_appearance_full_config_v1'
GLOBAL_TAXONOMY_KEY = 'global_movie_taxonomy_v1'

SITE_FOOTER_CONFIG_KEY = 'site_footer_config'
SITE_CONFIG_VERSION_KEY = 'site_config_version_v1'
SERVER_NODES_VERSION_KEY = 'server_nodes_version_v1'
ACTIVE_SERVER_NODES_KEY = 'active_server_nodes_config_v1'
SERVER_HEALTH_CACHE_KEY = 'admin_server_nodes_health_v1'
CURATED_DASHBOARD_STALE_KEY = 'curated_dashboard_stale_fallback'
ADMIN_MOVIE_COUNTS_KEY = 'admin_movie_counts'
SYNC_OUTBOX_KEY = 'sync_purge_outbox_v1'
CATEGORY_NAME_MAP_CACHE_KEY = 'category_kind_slug_name_map_v1'

CRAWLER_GLOBAL_LOCK_NAME = 'crawler_sync_global'
CRAWLER_GLOBAL_LOCK_KEY = f"crawler_mutex:{CRAWLER_GLOBAL_LOCK_NAME}"

VERSION_TTL_SECONDS = 86400 * 30

AD_POSITIONS: tuple[str, ...] = (
    '',
    'sticky_left',
    'sticky_right',
    'sticky_bottom',
    'sticky_top',
    'native_category',
    'sponsor_strip',
    'hero_trigger',
    'hero_slide',
    'poster_badge',
    'player_preroll',
    'player_midroll',
    'player_pause',
    'sidebar',
    'banner',
    'footer',
    'popup',
    'header_banner',
    'footer_banner',
    'catfish_bottom',
    'floating_corner',
    'watch_below_player',
    'popup_overlay',
    'native_infeed',
    'next_ep_card',
    'player_postroll',
    'player_overlay',
    'sidebar_banner',
    'popunder',
    'interstitial',
    'popup_interstitial',
    'home_middle',
)

_COMMUNITY_RANKING_KEYS: tuple[str, ...] = (
    'appearance_community_ranking_v1_today',
    'appearance_community_ranking_v1_7d',
    'appearance_community_ranking_v1_30d',
)


def _bump_monotonic_version(version_key: str, timeout: int = VERSION_TTL_SECONDS) -> int:
    """Monotonically increment a millisecond-based cache version key."""
    now_ms = int(time.time() * 1000)
    try:
        prev = int(cache.get(version_key) or 0)
    except (ValueError, TypeError):
        prev = 0
    new_val = max(now_ms, prev + 1)
    try:
        cache.set(version_key, new_val, timeout=timeout)
    except Exception as exc:
        logger.warning("Failed bumping cache version key '%s': %s", version_key, exc)
    return new_val


def _delete_cache_pattern(pat: str) -> None:
    """Delete cache keys matching a wildcard pattern across Redis and LocMemCache backends."""
    if hasattr(cache, 'delete_pattern'):
        cache.delete_pattern(pat)
        return
    cache_dict = getattr(cache, '_cache', None)
    if isinstance(cache_dict, dict):
        prefix = cache.make_key('')
        cache_lock = getattr(cache, '_lock', None)
        if cache_lock is not None:
            with cache_lock:
                stored_keys = list(cache_dict.keys())
        else:
            stored_keys = list(cache_dict.keys())
        matched_keys: list[str] = []
        for stored_key in stored_keys:
            key_str = str(stored_key)
            unprefixed = key_str[len(prefix):] if prefix and key_str.startswith(prefix) else key_str
            if fnmatch.fnmatchcase(unprefixed, pat):
                matched_keys.append(unprefixed)
        if matched_keys:
            cache.delete_many(matched_keys)
        return
    cache.delete(pat.replace('*', ''))


def _safe_delete_many(keys: list[str], patterns: list[str] | None = None) -> list[str]:
    """Delete concrete keys and optional wildcard patterns without raising."""
    unique_keys = list(dict.fromkeys(k for k in keys if k))
    if unique_keys:
        try:
            cache.delete_many(unique_keys)
        except Exception as exc:
            logger.warning("cache.delete_many failed (%d keys): %s", len(unique_keys), exc)
            for key in unique_keys:
                try:
                    cache.delete(key)
                except Exception as inner_exc:
                    logger.debug("cache.delete failed for '%s': %s", key, inner_exc)

    if patterns:
        for pat in patterns:
            if not pat:
                continue
            try:
                _delete_cache_pattern(pat)
            except Exception as exc:
                logger.debug("cache pattern delete failed for '%s': %s", pat, exc)
    return unique_keys


# ==============================================================================
# CANONICAL KEY BUILDERS
# ==============================================================================

def movie_detail_keys(movie_id: Any = None, slug: Any = None) -> list[str]:
    """
    Return all canonical movie detail cache keys (v5 p0/p1/unprefixed + versioned + legacy v4)
    for a movie ID and/or slug.
    """
    identifiers: list[str] = []
    for raw in (movie_id, slug):
        if raw is None:
            continue
        cleaned = str(raw).strip()
        if cleaned and cleaned not in identifiers:
            identifiers.append(cleaned)

    sn_ver = get_server_nodes_version()
    keys: list[str] = []
    for ident in identifiers:
        keys.extend([
            f"movie_detail_v5_p0_{ident}",
            f"movie_detail_v5_p1_{ident}",
            f"movie_detail_v5_p0_sn{sn_ver}_{ident}",
            f"movie_detail_v5_p1_sn{sn_ver}_{ident}",
            f"movie_detail_v5_{ident}",
            f"movie_detail_v4_{ident}",
        ])
    return keys


def user_revocation_keys(user_id: Any) -> list[str]:
    """Return BOTH legacy and colon-delimited JWT revocation cache keys for a user."""
    if user_id is None:
        return []
    uid = str(user_id).strip()
    if not uid:
        return []
    return [
        f"revoked_user_{uid}",
        f"revoked_users:{uid}",
    ]


def ads_cache_keys() -> list[str]:
    keys: list[str] = [
        ACTIVE_ADS_KEY,
        'ads_master_config',
        'ads_all_list',
        'ads_bundle_v1',
        'ads_bundle_v1_vip_False',
        'ads_bundle_v1_vip_True',
        'ads_bundle_v1_0',
        'ads_bundle_v1_1',
        SITE_BOOTSTRAP_KEY,
        PUBLIC_SITE_CONFIG_KEY,
    ]
    for pos in AD_POSITIONS:
        keys.append(f"active_ads_p_{pos}_vip_False")
        keys.append(f"active_ads_p_{pos}_vip_True")
        if pos:
            keys.append(f"ads_bundle_v1_{pos}")
            keys.append(f"ads_bundle_v1_{pos}_vip_False")
            keys.append(f"ads_bundle_v1_{pos}_vip_True")
    return list(dict.fromkeys(keys))


def hero_cache_keys() -> list[str]:
    return [
        PUBLIC_HERO_BANNERS_KEY,
        APPEARANCE_CONFIG_KEY,
        SITE_BOOTSTRAP_KEY,
        'curated_dashboard_v3',
        CURATED_DASHBOARD_STALE_KEY,
        'dashboard_curated_data',
        *_COMMUNITY_RANKING_KEYS,
    ]


def site_settings_cache_keys() -> list[str]:
    return [
        'middleware_dynamic_config_v1',
        'stream_security_config_v1',
        'chat_security_config_v1',
        'seo_config_cache_v1',
        'cdn_rewriter_config_v1',
        PUBLIC_SITE_CONFIG_KEY,
        'public_site_settings_v1',
        SITE_FOOTER_CONFIG_KEY,
        APPEARANCE_CONFIG_KEY,
        SITE_BOOTSTRAP_KEY,
        PUBLIC_HERO_BANNERS_KEY,
        ACTIVE_SERVER_NODES_KEY,
    ]


def taxonomy_cache_keys() -> list[str]:
    return [
        GLOBAL_TAXONOMY_KEY,
        CATEGORY_NAME_MAP_CACHE_KEY,
        'movie_taxonomy_v1',
        'movie_taxonomy_data',
        'categories_list',
        ADMIN_MOVIE_COUNTS_KEY,
        'public_collections_list',
        'featured_collections_v1',
        'public_collections_feat_None',
        'public_collections_feat_1',
        'public_collections_feat_0',
        'public_collections_feat_',
    ]


# ==============================================================================
# VERSION BUMPERS & INVALIDATION HELPERS
# ==============================================================================

def get_movie_catalog_version() -> int:
    """Return the current monotonic movie catalog version from cache."""
    try:
        return int(cache.get(MOVIE_CATALOG_VERSION_KEY) or 0)
    except (TypeError, ValueError):
        return 0


def bump_movie_catalog_version() -> int:
    return _bump_monotonic_version(MOVIE_CATALOG_VERSION_KEY)


def bump_hero_version() -> int:
    return _bump_monotonic_version(HERO_VERSION_KEY)


def bump_site_config_version_cache() -> int:
    """
    Monotonically bump the site bootstrap config_version in cache (<1ms, zero DB writes).
    Read directly by site_config_views._get_or_bump_site_version(bump=False).
    """
    return _bump_monotonic_version(SITE_CONFIG_VERSION_KEY)


def get_server_nodes_version() -> int:
    """Return the current monotonic version of active ServerNodes."""
    try:
        val = cache.get(SERVER_NODES_VERSION_KEY)
        if val is not None:
            return int(val)
    except (ValueError, TypeError):
        pass
    return 1


def bump_server_nodes_version() -> int:
    """
    Monotonically increment the ServerNodes version key and invalidate
    the active server nodes configuration cache.
    """
    new_ver = _bump_monotonic_version(SERVER_NODES_VERSION_KEY)
    _safe_delete_many([ACTIVE_SERVER_NODES_KEY])
    return new_ver


def invalidate_movie_caches(
    movie_id: Any = None,
    slug: Any = None,
    bump_catalog: bool = True,
    slugs: list[Any] | None = None,
) -> list[str]:
    """
    Invalidate canonical detail keys (v5 p0/p1 + legacy v4) and movie catalog/dashboard keys.
    Optionally bumps `movie_catalog_version` for O(1) versioned list cache invalidation.
    """
    keys = movie_detail_keys(movie_id=movie_id, slug=slug)
    extra_idents: list[Any] = [movie_id, slug]
    if slugs:
        for item in slugs:
            keys.extend(movie_detail_keys(slug=item))
            extra_idents.append(item)

    for raw in extra_idents:
        if raw is None:
            continue
        ident = str(raw).strip()
        if ident:
            keys.extend([
                f"movie_meta_{ident}",
                f"movie_stream_{ident}",
                f"movie_episodes_{ident}",
                f"movie_exists:{ident}",
            ])

    if movie_id is not None and str(movie_id).strip():
        mid = str(movie_id).strip()
        keys.extend([
            f"episodes_movie_{mid}",
            f"servers_movie_{mid}",
        ])

    keys.extend([
        ADMIN_MOVIE_COUNTS_KEY,
        # Intentionally preserve CURATED_DASHBOARD_STALE_KEY during movie/catalog invalidation
        # so visitors receive instant stale fallback while the background task rebuilds the fresh cache.
        'curated_dashboard_v3',
        'dashboard_curated_data',
        'all_movie_ids_v1',
        'sitemap_total_movies_count',
        'home_movies_v4',
        'home_movies_v4_data',
        'public_collections_list',
        'featured_collections_v1',
        *_COMMUNITY_RANKING_KEYS,
    ])

    deleted = _safe_delete_many(keys)
    if bump_catalog:
        bump_movie_catalog_version()
    return deleted


def invalidate_ads_caches() -> list[str]:
    """Clear active_ads_payload_v1, ads_bundle_v1_*, per-position keys, and bump layout/hero/site versions."""
    _bump_monotonic_version('ads_layout_cache_version_v1')
    keys = ads_cache_keys()
    deleted = _safe_delete_many(keys, patterns=['ads_bundle_v1_*', 'ads_layout_v*'])
    bump_hero_version()
    bump_site_config_version_cache()
    return deleted


_HERO_PURGE_PATTERNS: tuple[str, ...] = (
    'curated_dashboard_home_slot_3m_*',
    'lock_curated_dashboard_home_slot_3m_*',
    'curated_dashboard_*',
    'public_hero_banners_*',
    'appearance_community_ranking_v1_*',
)


def invalidate_hero_caches() -> list[str]:
    """Clear public hero banner, appearance, bootstrap, and curated dashboard keys; bump hero/site versions."""
    keys = hero_cache_keys()
    patterns = list(_HERO_PURGE_PATTERNS)
    deleted = _safe_delete_many(keys, patterns=patterns)
    bump_hero_version()
    bump_site_config_version_cache()
    return list(dict.fromkeys([*deleted, *patterns]))


def invalidate_site_settings_caches() -> list[str]:
    """Clear public site config, bootstrap, footer, appearance, and dynamic middleware config caches."""
    keys = site_settings_cache_keys()
    deleted = _safe_delete_many(keys)
    try:
        from core.services.cdn_rewriter import clear_cdn_settings_cache
        clear_cdn_settings_cache()
    except Exception as exc:
        logger.debug("clear_cdn_settings_cache skipped: %s", exc)
    bump_hero_version()
    bump_site_config_version_cache()
    return deleted


def invalidate_taxonomy_caches(collection_slug: str | None = None) -> list[str]:
    """Clear global taxonomy, categories, collections, and bump catalog version."""
    keys = taxonomy_cache_keys()
    if collection_slug:
        keys.append(f"public_collection_detail_{str(collection_slug).strip()}")
    deleted = _safe_delete_many(keys)
    bump_movie_catalog_version()
    return deleted


def set_user_revocation_keys(user_id: Any, timeout: int = VERSION_TTL_SECONDS) -> list[str]:
    """
    Mark a user's JWT sessions revoked across BOTH legacy and colon-delimited key formats
    on the dedicated `'security'` cache (`redis_core` `noeviction`).
    """
    from core.services.security import get_security_cache
    sec_cache = get_security_cache()
    keys = user_revocation_keys(user_id)
    for key in keys:
        try:
            sec_cache.set(key, True, timeout=timeout)
        except Exception as exc:
            logger.warning("Failed setting user revocation key '%s': %s", key, exc)
    return keys


def clear_user_revocation_keys(user_id: Any) -> list[str]:
    """
    Clear BOTH `revoked_user_{user_id}` AND `revoked_users:{user_id}` on `'security'` cache
    (and `'default'` cache if distinct) so unbanned users are immediately unlocked.
    """
    keys = user_revocation_keys(user_id)
    if not keys:
        return []
    from core.services.security import get_security_cache
    sec_cache = get_security_cache()
    try:
        sec_cache.delete_many(keys)
    except Exception as exc:
        logger.warning("sec_cache.delete_many failed (%d keys): %s", len(keys), exc)
        for key in keys:
            try:
                sec_cache.delete(key)
            except Exception as inner_exc:
                logger.debug("sec_cache.delete failed for '%s': %s", key, inner_exc)
    if cache is not sec_cache:
        _safe_delete_many(keys)
    return keys


USER_SECURITY_CACHE_TTL = 3600


def user_security_cache_key(user_id: Any) -> str:
    return f"user_sec:{user_id}"


def resolve_user_security_role(user, profile=None) -> str:
    """Resolve effective role label for user_sec:{user_id} cache without DB queries."""
    if profile is not None and getattr(profile, 'is_banned', False):
        return 'user'
    if getattr(user, 'is_superuser', False):
        return 'superadmin'
    raw_role = str(getattr(profile, 'role', '') or '').strip().lower()
    if raw_role in ('superadmin', 'admin', 'editor', 'moderator', 'user'):
        return raw_role
    if getattr(user, 'is_staff', False):
        return 'editor'
    return 'user'


def build_user_security_payload(user, profile=None) -> dict:
    """Build canonical O(1) Redis security state for user_sec:{user_id}."""
    if profile is None:
        profile = getattr(user, 'profile', None)
    return {
        'is_banned': bool(getattr(profile, 'is_banned', False)) if profile is not None else False,
        'is_active': bool(getattr(user, 'is_active', False)),
        'token_version': int(getattr(profile, 'token_version', 1) or 1) if profile is not None else 1,
        'role': resolve_user_security_role(user, profile),
    }


def sync_user_sec_cache(user, profile=None, timeout: int = USER_SECURITY_CACHE_TTL) -> dict | None:
    """Persist user_sec:{user_id} in the dedicated 'security' cache."""
    if not user or getattr(user, 'id', None) is None:
        return None
    from core.services.security import get_security_cache
    payload = build_user_security_payload(user, profile)
    key = user_security_cache_key(user.id)
    try:
        get_security_cache().set(key, payload, timeout=timeout)
        return payload
    except Exception as exc:
        logger.warning("Failed syncing user security cache '%s': %s", key, exc)
        return None


def invalidate_user_sec_cache(user_id: Any) -> bool:
    """Remove user_sec:{user_id} from security cache (and default cache if distinct)."""
    if user_id is None:
        return False
    from core.services.security import get_security_cache
    key = user_security_cache_key(user_id)
    sec_cache = get_security_cache()
    ok = True
    try:
        sec_cache.delete(key)
    except Exception as exc:
        logger.warning("Failed invalidating user security cache '%s': %s", key, exc)
        ok = False
    if cache is not sec_cache:
        try:
            cache.delete(key)
        except Exception:
            pass
    return ok


# ==============================================================================
# DISTRIBUTED CRAWLER MUTEX HELPERS
# ==============================================================================

_LUA_COMPARE_AND_DELETE = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('del', KEYS[1]) else return 0 end"
)

_LUA_COMPARE_AND_EXPIRE = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('expire', KEYS[1], tonumber(ARGV[2])) else return 0 end"
)


def _get_crawler_redis_connection():
    try:
        from django_redis import get_redis_connection
        return get_redis_connection('default')
    except Exception:
        return None


def _crawler_mutex_cache_key(lock_name: str = CRAWLER_GLOBAL_LOCK_NAME) -> str:
    clean_name = str(lock_name or CRAWLER_GLOBAL_LOCK_NAME).strip()
    return f"crawler_mutex:{clean_name}"


def acquire_crawler_lock_token(
    lock_name: str = CRAWLER_GLOBAL_LOCK_NAME,
    ttl: int = 600,
) -> tuple[bool, str, Any]:
    """Acquire an atomic Redis/cache lock token; returns `(acquired, owner_token, redis_conn)`."""
    cache_key = _crawler_mutex_cache_key(lock_name)
    owner_token = f"{os.getpid()}:{secrets.token_hex(8)}"
    ttl_sec = max(30, int(ttl or 600))
    acquired = False
    redis_conn = _get_crawler_redis_connection()

    if redis_conn is not None:
        try:
            acquired = bool(redis_conn.set(cache_key, owner_token, nx=True, ex=ttl_sec))
        except Exception as exc:
            logger.warning("acquire_crawler_mutex Redis acquire failed for '%s': %s", cache_key, exc)
            redis_conn = None

    if redis_conn is None:
        try:
            acquired = bool(cache.add(cache_key, owner_token, timeout=ttl_sec))
        except Exception as exc:
            logger.warning("acquire_crawler_mutex failed to acquire '%s': %s", cache_key, exc)
            acquired = False

    return acquired, owner_token, redis_conn


def renew_crawler_lock_token(
    lock_name: str,
    owner_token: str,
    ttl: int = 1800,
    redis_conn: Any = None,
) -> bool:
    """Extend TTL of an active crawler lock token only if still owned by `owner_token`."""
    if not owner_token:
        return False
    cache_key = _crawler_mutex_cache_key(lock_name)
    ttl_sec = max(30, int(ttl or 1800))
    if redis_conn is not None:
        try:
            return bool(redis_conn.eval(_LUA_COMPARE_AND_EXPIRE, 1, cache_key, owner_token, ttl_sec))
        except Exception as exc:
            logger.warning("renew_crawler_lock_token Redis renew failed for '%s': %s", cache_key, exc)
            return False
    try:
        if cache.get(cache_key) == owner_token:
            cache.set(cache_key, owner_token, timeout=ttl_sec)
            return True
    except Exception as exc:
        logger.warning("renew_crawler_lock_token failed for '%s': %s", cache_key, exc)
    return False


def release_crawler_lock_token(
    lock_name: str,
    owner_token: str,
    redis_conn: Any = None,
) -> None:
    """Release an active crawler lock token safely via compare-and-delete."""
    cache_key = _crawler_mutex_cache_key(lock_name)
    if redis_conn is not None:
        try:
            redis_conn.eval(_LUA_COMPARE_AND_DELETE, 1, cache_key, owner_token)
        except Exception as exc:
            logger.warning("acquire_crawler_mutex Redis Lua release failed for '%s': %s", cache_key, exc)
        return
    try:
        if cache.get(cache_key) == owner_token:
            cache.delete(cache_key)
    except Exception as exc:
        logger.warning("acquire_crawler_mutex failed to release '%s': %s", cache_key, exc)


def is_crawler_mutex_currently_held(lock_name: str = CRAWLER_GLOBAL_LOCK_NAME) -> bool:
    """Return True if the distributed crawler mutex lock key currently exists."""
    cache_key = _crawler_mutex_cache_key(lock_name)
    redis_conn = _get_crawler_redis_connection()
    if redis_conn is not None:
        try:
            return bool(redis_conn.exists(cache_key))
        except Exception:
            pass
    try:
        return cache.get(cache_key) is not None
    except Exception:
        return False


@contextmanager
def acquire_crawler_mutex(lock_name: str = CRAWLER_GLOBAL_LOCK_NAME, ttl: int = 600):
    """
    Atomic Redis/cache mutex lock preventing Stream 1, Stream 2, and Manual crawler runs
    from overlapping on shared key `crawler_sync_global`.
    Uses atomic Redis SET NX EX + Lua compare-and-delete when Redis backend is active,
    falling back cleanly to Django cache for LocMemCache dev/tests.
    """
    acquired, owner_token, redis_conn = acquire_crawler_lock_token(lock_name=lock_name, ttl=ttl)
    try:
        yield acquired
    finally:
        if acquired:
            release_crawler_lock_token(lock_name=lock_name, owner_token=owner_token, redis_conn=redis_conn)
