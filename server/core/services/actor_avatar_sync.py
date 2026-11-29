"""
MeoPhim Actor Avatar Synchronization Service
==========================================
Zero-Trust SSRF-safe synchronization of real actor portrait URLs from TMDB,
movie source APIs, TVMaze, and Wikipedia, with cross-platform file locking.
"""

import concurrent.futures
import contextlib
import logging
import os
import sys
import unicodedata
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urljoin

import requests
from django.conf import settings
from django.db import close_old_connections
from django.db.models import Count
from django.utils import timezone
from rest_framework.exceptions import ValidationError as DRFValidationError
from django.core.exceptions import ValidationError as DjangoValidationError

from core.models import Actor
from core.services.security import validate_safe_stream_url

logger = logging.getLogger('core.actor_avatar_sync')

HTTP_CHECK_TIMEOUT = 4
DEFAULT_BATCH_SIZE = 100
DEFAULT_WORKERS = 3

PLACEHOLDER_URL_FRAGMENTS = (
    'no-avatar',
    'no_avatar',
    'noavatar',
    'default.png',
    'default-avatar',
    'default_avatar',
    'placeholder',
    'no-image',
    'no_image',
    'blank.png',
    'unknown.png',
    'avatar-default',
    'dummy',
)

PLACEHOLDER_NAMES = {
    '',
    'đang cập nhật',
    'dang cap nhat',
    'n/a',
    'na',
    'unknown',
    'updating',
    'none',
    'null',
    '-',
}

_PERSON_CATEGORY_HINTS = (
    'births',
    'living people',
    'actors',
    'actresses',
    'film',
    'television',
    'voice actors',
    'directors',
    'singers',
    'musicians',
    'comedians',
    'diễn viên',
    'nhân vật',
    'sinh năm',
    'còn sống',
    'nghệ sĩ',
    'đạo diễn',
)


def _normalize_name(text: str) -> str:
    if not text:
        return ''
    nfkd = unicodedata.normalize('NFKD', str(text))
    stripped = ''.join(c for c in nfkd if not unicodedata.combining(c))
    stripped = stripped.replace('đ', 'd').replace('Đ', 'D')
    return ' '.join(stripped.lower().strip().split())


def _is_placeholder_name(name: Optional[str]) -> bool:
    if not name or not isinstance(name, str):
        return True
    cleaned = name.strip()
    if len(cleaned) < 2:
        return True
    return cleaned.lower() in PLACEHOLDER_NAMES or _normalize_name(cleaned) in PLACEHOLDER_NAMES


def _is_placeholder_url(url: str) -> bool:
    low = url.strip().lower()
    if not low or low.endswith('.svg'):
        return True
    return any(frag in low for frag in PLACEHOLDER_URL_FRAGMENTS)


def _get_lock_file_path() -> str:
    media_root = getattr(settings, 'MEDIA_ROOT', '')
    if not media_root:
        media_root = os.path.join(getattr(settings, 'BASE_DIR', os.getcwd()), 'media')
    return os.path.join(media_root, '.actor_sync.lock')


@contextlib.contextmanager
def actor_sync_lock():
    """
    Cross-platform non-blocking file lock context manager (.actor_sync.lock).
    Supports Windows (msvcrt) and POSIX/Linux (fcntl).
    """
    lock_path = _get_lock_file_path()
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)

    lock_file = None
    has_lock = False
    try:
        lock_file = open(lock_path, 'a+b')
        if sys.platform == 'win32':
            import msvcrt
            try:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                has_lock = True
            except (IOError, OSError):
                has_lock = False
        else:
            import fcntl
            try:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                has_lock = True
            except (IOError, OSError):
                has_lock = False

        yield has_lock
    finally:
        if has_lock and lock_file:
            try:
                if sys.platform == 'win32':
                    import msvcrt
                    try:
                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                    except Exception:
                        pass
                else:
                    import fcntl
                    try:
                        fcntl.flock(lock_file, fcntl.LOCK_UN)
                    except Exception:
                        pass
            except Exception:
                pass

        if lock_file:
            try:
                lock_file.close()
            except Exception:
                pass


def validate_actor_avatar_url(raw_url: str) -> Optional[str]:
    """
    Zero-Trust validation for an actor avatar URL:
    - Non-empty http/https URL, not a known placeholder URL
    - Passes validate_safe_stream_url SSRF protection
    - Fast HTTP HEAD (with GET fallback) within 4s timeout returning 200 & image/*
    """
    if not raw_url or not isinstance(raw_url, str):
        return None

    candidate = raw_url.strip()
    if _is_placeholder_url(candidate):
        return None

    try:
        safe_url = validate_safe_stream_url(candidate)
    except (DRFValidationError, DjangoValidationError, Exception):
        return None

    headers = {
        'User-Agent': 'MeoPhim-ActorSync/1.0 (+https://meophim.vip)',
        'Accept': 'image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8',
    }

    def _probe_with_safe_redirects(start_url: str, method: str = 'HEAD', max_hops: int = 3):
        if _is_placeholder_url(start_url):
            return None, start_url
        from core.services.security import ssrf_safe_fetch
        try:
            req_fn = requests.head if method == 'HEAD' else requests.get
            resp = ssrf_safe_fetch(
                start_url,
                headers=headers,
                timeout=(3, int(HTTP_CHECK_TIMEOUT)),
                max_redirects=max_hops,
                stream=(method != 'HEAD'),
                request_fn=req_fn,
            )
            final_url = getattr(resp, 'url', start_url) or start_url
            return resp, final_url
        except Exception as exc:
            logger.debug("_probe_with_safe_redirects error for %s: %s", start_url, exc)
            return None, start_url

    try:
        resp, final_url = _probe_with_safe_redirects(safe_url, method='HEAD', max_hops=3)
        if resp is None:
            return None
        content_type = (resp.headers.get('Content-Type') or '').split(';', 1)[0].strip().lower()

        if resp.status_code in (403, 405) or (resp.status_code == 200 and not content_type):
            resp.close()
            get_resp, final_url = _probe_with_safe_redirects(safe_url, method='GET', max_hops=3)
            if get_resp is None:
                return None
            try:
                content_type = (get_resp.headers.get('Content-Type') or '').split(';', 1)[0].strip().lower()
                if get_resp.status_code != 200 or not content_type.startswith('image/') or 'svg' in content_type:
                    return None
            finally:
                get_resp.close()
        elif resp.status_code != 200 or not content_type.startswith('image/') or 'svg' in content_type:
            resp.close()
            return None
        else:
            resp.close()

        return safe_url
    except Exception:
        return None


def _lookup_from_tmdb(actor: Actor, session: requests.Session) -> Optional[str]:
    tmdb_key = (os.getenv('TMDB_API_KEY') or getattr(settings, 'TMDB_API_KEY', '') or '').strip()
    if not tmdb_key:
        return None

    norm_target = _normalize_name(actor.name or '')

    # 1. If actor already has tmdb_id
    if actor.tmdb_id and str(actor.tmdb_id).strip().isdigit():
        try:
            url = f"https://api.themoviedb.org/3/person/{actor.tmdb_id.strip()}?api_key={tmdb_key}"
            r = session.get(url, timeout=HTTP_CHECK_TIMEOUT)
            if r.status_code == 200:
                profile_path = r.json().get('profile_path')
                if profile_path:
                    return f"https://image.tmdb.org/t/p/w342{profile_path}"
        except Exception:
            pass

    # 2. Search TMDB person by name
    try:
        url = f"https://api.themoviedb.org/3/search/person?api_key={tmdb_key}&query={quote(actor.name.strip())}"
        r = session.get(url, timeout=HTTP_CHECK_TIMEOUT)
        if r.status_code == 200:
            results = r.json().get('results') or []
            for item in results:
                if item.get('profile_path') and _normalize_name(item.get('name', '')) == norm_target:
                    return f"https://image.tmdb.org/t/p/w342{item['profile_path']}"
            for item in results:
                if item.get('profile_path'):
                    return f"https://image.tmdb.org/t/p/w342{item['profile_path']}"
    except Exception:
        pass

    # 3. Check linked movies that have tmdb_id
    try:
        movies = actor.movie_actor.exclude(tmdb_id__isnull=True).exclude(tmdb_id='')[:3]
        for movie in movies:
            tid = str(movie.tmdb_id).strip()
            if not tid.isdigit():
                continue
            media_type = 'tv' if movie.type in ('series', 'tvshows', 'hoathinh') else 'movie'
            url = f"https://api.themoviedb.org/3/{media_type}/{tid}/credits?api_key={tmdb_key}"
            r = session.get(url, timeout=HTTP_CHECK_TIMEOUT)
            if r.status_code == 200:
                for cast_member in r.json().get('cast') or []:
                    if cast_member.get('profile_path') and _normalize_name(cast_member.get('name', '')) == norm_target:
                        return f"https://image.tmdb.org/t/p/w342{cast_member['profile_path']}"
    except Exception:
        pass

    return None


def _lookup_from_movie_sources(actor: Actor, session: requests.Session) -> Optional[str]:
    norm_target = _normalize_name(actor.name or '')
    try:
        movie_slugs = list(actor.movie_actor.exclude(slug__isnull=True).exclude(slug='').values_list('slug', flat=True)[:2])
    except Exception:
        movie_slugs = []

    for slug in movie_slugs:
        try:
            url = f"https://ophim1.com/v1/api/phim/{quote(slug)}/peoples"
            r = session.get(url, timeout=HTTP_CHECK_TIMEOUT)
            if r.status_code != 200:
                continue
            payload = r.json()
            peoples = (payload.get('data') or {}).get('peoples') or payload.get('peoples') or []
            for person in peoples:
                p_name = person.get('name') or person.get('original_name') or ''
                if _normalize_name(p_name) != norm_target:
                    continue
                profile_path = person.get('profile_path') or ''
                if profile_path.startswith('http://') or profile_path.startswith('https://'):
                    return profile_path
                if profile_path.startswith('/'):
                    return f"https://image.tmdb.org/t/p/w185{profile_path}"
        except Exception:
            continue

    return None


def _lookup_from_tvmaze(actor: Actor, session: requests.Session) -> Optional[str]:
    norm_target = _normalize_name(actor.name or '')
    try:
        url = f"https://api.tvmaze.com/search/people?q={quote(actor.name.strip())}"
        r = session.get(url, timeout=HTTP_CHECK_TIMEOUT)
        if r.status_code != 200:
            return None
        for entry in r.json() or []:
            person = entry.get('person') or {}
            if _normalize_name(person.get('name', '')) != norm_target:
                continue
            image = person.get('image') or {}
            candidate = image.get('medium') or image.get('original')
            if candidate:
                return candidate
    except Exception:
        pass
    return None


def _lookup_from_wikipedia(actor: Actor, session: requests.Session) -> Optional[str]:
    norm_target = _normalize_name(actor.name or '')
    name_clean = (actor.name or '').strip()
    if not name_clean:
        return None

    for lang in ('en', 'vi'):
        try:
            api_url = (
                f"https://{lang}.wikipedia.org/w/api.php"
                f"?action=query&titles={quote(name_clean)}&redirects=1"
                f"&prop=pageimages|categories&cllimit=25&format=json&pithumbsize=400"
            )
            r = session.get(api_url, timeout=HTTP_CHECK_TIMEOUT)
            if r.status_code != 200:
                continue
            pages = (r.json().get('query') or {}).get('pages') or {}
            for page_id, page in pages.items():
                if str(page_id) == '-1' or page.get('missing') is not None:
                    continue
                thumb = (page.get('thumbnail') or {}).get('source')
                if not thumb:
                    continue

                # Ensure page title matches person or categories confirm it is a person/actor
                title_norm = _normalize_name((page.get('title') or '').split('(')[0])
                cats = ' '.join((c.get('title') or '').lower() for c in (page.get('categories') or []))
                is_person_cat = any(hint in cats for hint in _PERSON_CATEGORY_HINTS)
                if title_norm == norm_target and (is_person_cat or not cats):
                    return thumb
        except Exception:
            continue
    return None


def find_and_validate_actor_avatar(actor: Actor) -> Optional[str]:
    """
    Search across configured sources and validate a real portrait URL for an Actor.
    """
    if _is_placeholder_name(actor.name):
        return None

    # 1. Check existing avatar_url first if present
    if actor.avatar_url and actor.avatar_url.strip():
        existing_valid = validate_actor_avatar_url(actor.avatar_url)
        if existing_valid:
            return existing_valid

    session = requests.Session()
    session.headers.update({'User-Agent': 'MeoPhim-ActorSync/1.0 (+https://meophim.vip)'})

    try:
        for lookup_fn in (
            _lookup_from_tmdb,
            _lookup_from_movie_sources,
            _lookup_from_tvmaze,
            _lookup_from_wikipedia,
        ):
            candidate = lookup_fn(actor, session)
            if candidate:
                valid_url = validate_actor_avatar_url(candidate)
                if valid_url:
                    return valid_url
    finally:
        session.close()

    return None


def sync_single_actor_avatar(actor_id: Any, manage_connections: bool = True) -> Dict[str, Any]:
    """
    Synchronize a single Actor's avatar_url, has_real_avatar, avatar_checked_at, and movie_count.
    """
    if manage_connections:
        close_old_connections()
    try:
        actor = Actor.objects.get(_id=actor_id)
    except Actor.DoesNotExist:
        return {'status': 'missing', 'updated': False}

    try:
        movie_count = actor.movie_actor.count()
        valid_url = find_and_validate_actor_avatar(actor)
        now = timezone.now()

        actor.movie_count = movie_count
        actor.avatar_checked_at = now
        if valid_url:
            actor.avatar_url = valid_url
            actor.has_real_avatar = True
            actor.save(update_fields=['avatar_url', 'has_real_avatar', 'avatar_checked_at', 'movie_count'])
            return {'status': 'updated', 'updated': True, 'actor': actor.name, 'avatar_url': valid_url}

        actor.has_real_avatar = False
        if actor.avatar_url and _is_placeholder_url(actor.avatar_url):
            actor.avatar_url = ''
        actor.save(update_fields=['avatar_url', 'has_real_avatar', 'avatar_checked_at', 'movie_count'])
        return {'status': 'not_found', 'updated': False, 'actor': actor.name}
    except Exception as exc:
        logger.warning(f"Failed to sync actor {actor_id}: {exc}")
        return {'status': 'failed', 'updated': False, 'error': str(exc)}
    finally:
        if manage_connections:
            close_old_connections()


def sync_actors_batch(batch_size: int = DEFAULT_BATCH_SIZE, workers: int = DEFAULT_WORKERS, force: bool = False) -> Dict[str, Any]:
    """
    Synchronize real avatars for a batch of Actors using a cross-platform file lock
    (.actor_sync.lock) and bounded ThreadPoolExecutor concurrency.
    """
    batch_size = max(1, int(batch_size or DEFAULT_BATCH_SIZE))
    workers = max(1, min(10, int(workers or DEFAULT_WORKERS)))

    with actor_sync_lock() as lock_acquired:
        if not lock_acquired:
            return {
                'processed': 0,
                'updated': 0,
                'not_found': 0,
                'failed': 0,
                'is_running': True,
                'message': 'Một tiến trình đồng bộ ảnh diễn viên khác đang chạy (.actor_sync.lock).',
            }

        qs = Actor.objects.annotate(_mc=Count('movie_actor'))
        if not force:
            qs = qs.filter(avatar_checked_at__isnull=True)

        actor_ids: List[Any] = list(qs.order_by('-_mc', 'name').values_list('_id', flat=True)[:batch_size])
        if not actor_ids:
            return {
                'processed': 0,
                'updated': 0,
                'not_found': 0,
                'failed': 0,
                'is_running': False,
                'message': 'Không còn diễn viên nào cần kiểm tra.',
            }

        processed = 0
        updated = 0
        not_found = 0
        failed = 0

        if workers == 1:
            for aid in actor_ids:
                processed += 1
                res = sync_single_actor_avatar(aid, manage_connections=False)
                if res.get('status') == 'updated':
                    updated += 1
                elif res.get('status') == 'not_found':
                    not_found += 1
                else:
                    failed += 1
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
                futures = [executor.submit(sync_single_actor_avatar, aid, True) for aid in actor_ids]
                for fut in concurrent.futures.as_completed(futures):
                    processed += 1
                    try:
                        res = fut.result()
                        if res.get('status') == 'updated':
                            updated += 1
                        elif res.get('status') == 'not_found':
                            not_found += 1
                        else:
                            failed += 1
                    except Exception:
                        failed += 1

        remaining_qs = Actor.objects.filter(avatar_checked_at__isnull=True)
        return {
            'processed': processed,
            'updated': updated,
            'not_found': not_found,
            'failed': failed,
            'remaining': remaining_qs.count(),
            'is_running': False,
            'message': f'Đã đồng bộ {processed} diễn viên (+{updated} ảnh thật, {not_found} chưa có ảnh, {failed} lỗi).',
        }
