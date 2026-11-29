"""
Non-blocking Next.js On-Demand Revalidation service for MeoPhim.
Sends HTTP POST to `${FRONTEND_INTERNAL_URL}/api/revalidate` with header `X-Internal-Sync-Token`
when movies or site settings are created/updated.
"""

from __future__ import annotations

import atexit
import logging
import os
import re
import threading
import time
from typing import Iterable

import requests
from django.conf import settings

logger = logging.getLogger('core.revalidation')

_MAX_PATHS_PER_BATCH = 48
_SAFE_REVALIDATE_PATH_RE = re.compile(r'^/[a-zA-Z0-9/_.-]*$')
_SAFE_REVALIDATE_TAG_RE = re.compile(r'^[a-zA-Z0-9._:-]{1,64}$')

_PLACEHOLDER_SECRET_SUBSTRINGS = (
    'change-me',
    'change_me',
    'changeme',
    'your-secret',
    'your_secret',
    'your-revalidate',
    'your_revalidate',
    'placeholder',
    'replace_with_',
    'replace-with-',
    'django-insecure-',
    'example-secret',
    'example_secret',
)

_PENDING_THREADS_LOCK = threading.Lock()
_PENDING_THREADS: list[threading.Thread] = []


def _is_valid_revalidation_secret(raw_secret: str) -> bool:
    """Reject empty or known `.env.example` placeholder revalidation secrets."""
    s = str(raw_secret or '').strip()
    if not s or len(s) < 8:
        return False
    lower = s.lower()
    if lower in ('secret', 'token', 'none', 'null', 'default', 'test'):
        return False
    if any(marker in lower for marker in _PLACEHOLDER_SECRET_SUBSTRINGS):
        return False
    return True


def _resolve_revalidation_target() -> tuple[str, str]:
    """
    Resolve Next.js internal URL and direct `REVALIDATE_SECRET` matching
    `client/pages/api/revalidate.ts` (`process.env.REVALIDATE_SECRET || process.env.INTERNAL_SYNC_SECRET`).
    Never falls back to HKDF-derived `settings.INTERNAL_SYNC_SECRET` (eliminates 401 mismatch)
    and rejects known `.env.example` placeholder secrets.
    """
    frontend_url = (
        os.environ.get('FRONTEND_INTERNAL_URL')
        or getattr(settings, 'FRONTEND_INTERNAL_URL', '')
        or ''
    ).strip().rstrip('/')
    raw_secret = (
        os.environ.get('REVALIDATE_SECRET')
        or getattr(settings, 'REVALIDATE_SECRET', '')
        or os.environ.get('INTERNAL_SYNC_SECRET')
        or ''
    ).strip()
    if not _is_valid_revalidation_secret(raw_secret):
        if raw_secret:
            logger.warning("Revalidation skipped: REVALIDATE_SECRET appears to be a placeholder or weak value.")
        return frontend_url, ''
    return frontend_url, raw_secret


def flush_pending_revalidations(timeout: float = 3.0) -> int:
    """
    Join any pending background revalidation threads with a bounded total wait so CLI
    management commands do not terminate prematurely and drop in-flight revalidations.
    Returns the number of threads that finished before the deadline.
    """
    with _PENDING_THREADS_LOCK:
        threads = [t for t in _PENDING_THREADS if t.is_alive()]
        _PENDING_THREADS[:] = threads

    deadline = time.monotonic() + max(0.0, float(timeout))
    joined_count = 0
    for t in threads:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            t.join(timeout=remaining)
            if not t.is_alive():
                joined_count += 1
        except Exception:
            pass

    with _PENDING_THREADS_LOCK:
        _PENDING_THREADS[:] = [t for t in _PENDING_THREADS if t.is_alive()]
    return joined_count


atexit.register(flush_pending_revalidations)


def _send_revalidation_request(
    endpoint: str,
    secret: str,
    payload: dict,
    *,
    timeout: float = 2.5,
) -> bool:
    try:
        resp = requests.post(
            endpoint,
            json=payload,
            headers={
                'Content-Type': 'application/json',
                'X-Internal-Sync-Token': secret,
            },
            timeout=timeout,
            allow_redirects=False,
        )
        if 200 <= resp.status_code < 300:
            return True
        logger.debug("Next.js revalidate returned HTTP %s for %s", resp.status_code, endpoint)
        return False
    except Exception as exc:
        logger.debug("Next.js revalidate skipped/failed for %s: %s", endpoint, exc)
        return False


def _is_valid_revalidate_path(path_val: str) -> bool:
    if not path_val or len(path_val) > 300:
        return False
    if '//' in path_val or '..' in path_val:
        return False
    return bool(_SAFE_REVALIDATE_PATH_RE.fullmatch(path_val))


def trigger_nextjs_revalidation(
    slugs: Iterable[str] | None = None,
    paths: Iterable[str] | None = None,
    tags: Iterable[str] | None = None,
    *,
    blocking: bool = False,
) -> bool:
    """
    Send non-blocking HTTP POST (timeout 2.5s) to `${FRONTEND_INTERNAL_URL}/api/revalidate`
    with header `X-Internal-Sync-Token` and JSON `{ "slugs": [...], "paths": [...] }`.
    Validates slugs & paths strictly and chunks `paths` into batches <= 48 so
    Next.js `MAX_REVALIDATE_PATHS = 50` never returns 400.
    Fail-silent if Next.js is offline.
    """
    frontend_url, secret = _resolve_revalidation_target()
    if not frontend_url or not secret:
        return False

    from core.services.kkphim_sync_service import is_valid_slug, normalize_slug

    clean_slugs: list[str] = []
    seen_slugs: set[str] = set()
    for s in (slugs or []):
        norm = normalize_slug(s)
        if norm and norm not in seen_slugs and is_valid_slug(norm):
            seen_slugs.add(norm)
            clean_slugs.append(norm)

    clean_paths: list[str] = ['/', '/phimhay']
    for p in (paths or []):
        ps = str(p or '').strip()
        if ps and _is_valid_revalidate_path(ps) and ps not in clean_paths:
            clean_paths.append(ps)
    for s in clean_slugs:
        mp = f"/movie/{s}"
        if _is_valid_revalidate_path(mp) and mp not in clean_paths:
            clean_paths.append(mp)

    clean_tags: list[str] = []
    for t in (tags or []):
        ts = str(t or '').strip()
        if ts and _SAFE_REVALIDATE_TAG_RE.fullmatch(ts) and ts not in clean_tags:
            clean_tags.append(ts)

    endpoint = f"{frontend_url}/api/revalidate"

    batches: list[dict] = []
    for idx in range(0, len(clean_paths), _MAX_PATHS_PER_BATCH):
        chunk_paths = clean_paths[idx:idx + _MAX_PATHS_PER_BATCH]
        chunk_slugs = [
            p[len('/movie/'):]
            for p in chunk_paths
            if p.startswith('/movie/') and p[len('/movie/'):] in seen_slugs
        ]
        payload: dict = {
            'slugs': chunk_slugs if idx > 0 else (chunk_slugs or clean_slugs[:_MAX_PATHS_PER_BATCH]),
            'paths': chunk_paths,
        }
        if clean_tags and idx == 0:
            payload['tags'] = clean_tags
        batches.append(payload)

    def _dispatch_all() -> bool:
        all_ok = True
        for batch_payload in batches:
            if not _send_revalidation_request(endpoint, secret, batch_payload, timeout=2.5):
                all_ok = False
        return all_ok

    if blocking:
        return _dispatch_all()

    try:
        t = threading.Thread(
            target=_dispatch_all,
            daemon=True,
            name='nextjs-revalidate',
        )
        with _PENDING_THREADS_LOCK:
            _PENDING_THREADS[:] = [existing for existing in _PENDING_THREADS if existing.is_alive()]
            _PENDING_THREADS.append(t)
        t.start()
        return True
    except Exception as exc:
        logger.debug("Failed spawning Next.js revalidate thread: %s", exc)
        return False
