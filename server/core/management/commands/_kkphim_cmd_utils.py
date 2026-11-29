import json
import logging
import math
import random
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests
from django.db import close_old_connections
from django.db.utils import OperationalError
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from core.models import Movie
from core.services.kkphim_sync_service import (
    count_valid_kkphim_episodes,
    get_valid_kkphim_episode_counts,
)

logger = logging.getLogger('core.crawler')

KKPHIM_LATEST_LIST_URL_V3 = 'https://phimapi.com/danh-sach/phim-moi-cap-nhat-v3?page={page}'
KKPHIM_LATEST_LIST_URL_V1 = 'https://phimapi.com/danh-sach/phim-moi-cap-nhat?page={page}'
KKPHIM_LATEST_LIST_URL = KKPHIM_LATEST_LIST_URL_V3

_THREAD_LOCAL = threading.local()


def get_thread_session() -> requests.Session:
    """Trả về requests.Session riêng cho từng thread với connection pool & HTTP retry."""
    session = getattr(_THREAD_LOCAL, 'session', None)
    if session is None:
        session = requests.Session()
        retry = Retry(
            total=3,
            connect=3,
            read=3,
            backoff_factor=0.6,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({'GET'}),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=10, max_retries=retry)
        session.mount('https://', adapter)
        session.mount('http://', adapter)
        session.headers.update({
            'User-Agent': 'MeoPhim-Crawler/2.0 (+https://meophim.vip)',
            'Accept': 'application/json',
        })
        _THREAD_LOCAL.session = session
    return session


def _fetch_list_from_url(url: str, page: int, timeout: int) -> Tuple[List[Dict[str, Any]], int, int]:
    session = get_thread_session()
    resp = session.get(url, timeout=timeout)
    if resp.status_code != 200:
        raise RuntimeError(f"KKPhim API HTTP {resp.status_code} tại trang {page}: {url}")

    payload = resp.json()
    if not isinstance(payload, dict):
        raise RuntimeError(f"Phản hồi JSON không hợp lệ tại trang {page}")

    data_node = payload.get('data') if isinstance(payload.get('data'), dict) else {}
    items = payload.get('items') or data_node.get('items') or []
    pagination = (
        payload.get('pagination')
        or (data_node.get('params') or {}).get('pagination')
        or {}
    )

    raw_total_items = pagination.get('totalItems') or pagination.get('total_items') or 0
    try:
        total_items = max(0, int(raw_total_items))
    except (ValueError, TypeError):
        total_items = 0

    raw_per_page = pagination.get('totalItemsPerPage') or pagination.get('total_items_per_page') or 0
    try:
        per_page = max(0, int(raw_per_page))
    except (ValueError, TypeError):
        per_page = 0

    raw_total_pages = pagination.get('totalPages') or pagination.get('total_pages') or 0
    try:
        total_pages = int(raw_total_pages)
    except (ValueError, TypeError):
        total_pages = 0

    if total_pages <= 0 and total_items > 0 and per_page > 0:
        total_pages = math.ceil(total_items / per_page)
    total_pages = max(1, total_pages)

    if total_items <= 0 and items:
        total_items = len(items)

    return list(items), total_pages, total_items


def fetch_provider_list_page_with_meta(
    page: int,
    server_node: Any = None,
    timeout: int = 15,
) -> Tuple[List[Dict[str, Any]], int, int]:
    """
    Lấy danh sách phim theo trang từ bất kỳ `ServerNode` nào thông qua `ProviderAdapterRegistry`
    (hỗ trợ `kkphim_v3`, `ophim_v1`, `nguonc_v1`, `generic_json`).
    Trả về (items, total_pages, total_items).
    """
    from core.providers import ProviderAdapterRegistry
    from core.services.kkphim_sync_service import get_active_crawlable_server_nodes

    target_node = server_node
    if target_node is None:
        active_nodes = get_active_crawlable_server_nodes()
        if not active_nodes:
            raise RuntimeError("No active crawlable ServerNode configured in Admin.")
        target_node = active_nodes[0]

    adapter = ProviderAdapterRegistry.infer_adapter_for_node(target_node)
    page_result = adapter.fetch_recent_page(target_node, page=page, session=get_thread_session())
    items = [item.to_dict() for item in page_result.items]
    return items, page_result.total_pages, page_result.total_items


def fetch_provider_list_page(
    page: int,
    server_node: Any = None,
    timeout: int = 15,
) -> Tuple[List[Dict[str, Any]], int]:
    items, total_pages, _ = fetch_provider_list_page_with_meta(
        page=page,
        server_node=server_node,
        timeout=timeout,
    )
    return items, total_pages


def fetch_kkphim_list_page_with_meta(
    page: int,
    timeout: int = 15,
    *,
    base_url: Optional[str] = None,
    server_node: Any = None,
) -> Tuple[List[Dict[str, Any]], int, int]:
    """
    Lấy danh sách phim theo trang từ KKPhim/ServerNode (qua `ProviderAdapterRegistry` nếu có `server_node`),
    tự động fallback sang v1 nếu v3 lỗi.
    Trả về (items, total_pages, total_items).
    """
    if server_node is not None:
        return fetch_provider_list_page_with_meta(page=page, server_node=server_node, timeout=timeout)

    clean_base = str(base_url or '').strip().rstrip('/')
    if clean_base:
        v3_url = f"{clean_base}/danh-sach/phim-moi-cap-nhat-v3?page={page}"
        v1_url = f"{clean_base}/danh-sach/phim-moi-cap-nhat?page={page}"
    else:
        v3_url = KKPHIM_LATEST_LIST_URL_V3.format(page=page)
        v1_url = KKPHIM_LATEST_LIST_URL_V1.format(page=page)
    try:
        return _fetch_list_from_url(v3_url, page=page, timeout=timeout)
    except Exception as v3_exc:
        logger.warning(
            "KKPhim v3 list failed on page %d (%s); falling back to v1.",
            page,
            v3_exc,
        )
        return _fetch_list_from_url(v1_url, page=page, timeout=timeout)


def fetch_kkphim_list_page(
    page: int,
    timeout: int = 15,
    *,
    base_url: Optional[str] = None,
    server_node: Any = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Lấy danh sách phim theo trang từ KKPhim/ServerNode v3 (fallback v1) hoặc bất kỳ adapter nào.
    Trả về (items, total_pages) tương thích ngược 100% với các caller hiện có.
    """
    items, total_pages, _total_items = fetch_kkphim_list_page_with_meta(
        page=page,
        timeout=timeout,
        base_url=base_url,
        server_node=server_node,
    )
    return items, total_pages


def parse_source_episode_counts(item: Dict[str, Any]) -> Tuple[int, int]:
    """
    Trích xuất (current_ep_num, total_ep_num) từ item danh sách KKPhim.
    Ví dụ: 'Hoàn tất (24/24)' -> (24, 24); 'Tập 15' -> (15, 0); 'Full' -> (1, 1).
    """
    ep_cur_raw = str(item.get('episode_current') or '').strip()
    ep_tot_raw = str(item.get('episode_total') or '').strip()

    cur_num = 0
    tot_num = 0

    if ep_cur_raw:
        slash_m = re.search(r'(\d+)\s*/\s*(\d+)', ep_cur_raw)
        if slash_m:
            cur_num = int(slash_m.group(1))
            tot_num = int(slash_m.group(2))
        else:
            low_cur = ep_cur_raw.lower()
            if any(token in low_cur for token in ('full', 'tron-bo', 'trọn bộ')):
                cur_num = 1
            elif 'trailer' not in low_cur and 'upcoming' not in low_cur:
                ep_m = re.search(r'(?:t[aậ]p|ep(?:isode)?)\s*[-.:]*\s*(\d+)', ep_cur_raw, re.IGNORECASE)
                if ep_m:
                    cur_num = int(ep_m.group(1))
                elif ep_cur_raw.isdigit():
                    cur_num = int(ep_cur_raw)

    if ep_tot_raw:
        tot_m = re.search(r'(\d+)', ep_tot_raw)
        if tot_m:
            parsed_tot = int(tot_m.group(1))
            if parsed_tot > tot_num:
                tot_num = parsed_tot

    return cur_num, tot_num


def get_movies_unique_episode_counts(movie_ids: Iterable[Any]) -> Dict[Any, int]:
    """
    Đếm số tập KKPhim hợp lệ duy nhất theo (season, number) cho tập movie_id trong 1 query,
    đồng nhất 1:1 với serializers._is_allowed_kkphim_episode (loại trừ streamc.xyz, link rỗng, nguồn lạ).
    """
    return get_valid_kkphim_episode_counts(movie_ids)


def get_single_movie_unique_episode_count(movie: Optional[Movie]) -> int:
    """Đếm số tập KKPhim hợp lệ duy nhất đang hoạt động của 1 Movie."""
    return count_valid_kkphim_episodes(movie)


def load_checkpoint_json_list(raw_json: Any) -> List[Any]:
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
        if isinstance(parsed, list):
            return list(parsed)
    except (TypeError, ValueError):
        pass
    return []


def dump_checkpoint_json_list(values: Iterable[Any]) -> str:
    deduped = list(dict.fromkeys(values))
    return json.dumps(deduped, ensure_ascii=False)


def run_with_sqlite_retry(fn, *args, max_retries: int = 4, **kwargs):
    """
    Thực thi hàm ghi DB kèm backoff retry khi gặp lỗi SQLite 'database is locked'.
    """
    attempt = 0
    while True:
        close_old_connections()
        try:
            return fn(*args, **kwargs)
        except OperationalError as exc:
            msg = str(exc).lower()
            is_lock_err = ('locked' in msg) or ('busy' in msg)
            if not is_lock_err or attempt >= max_retries:
                raise
            delay = 0.25 * (2 ** attempt) + random.uniform(0.05, 0.25)
            logger.warning("DB lock detected (%s), retrying in %.2fs (attempt %d/%d)", exc, delay, attempt + 1, max_retries)
            time.sleep(delay)
            attempt += 1
        finally:
            close_old_connections()


def interpret_sync_result(raw_result: Any) -> Dict[str, Any]:
    """
    Chuẩn hóa giá trị trả về từ core.services.kkphim_sync_service.sync_movie_detail(slug)
    bất kể service trả về dict, Movie instance, tuple hay bool.
    """
    if raw_result is None or raw_result is False:
        return {'ok': False, 'created': False, 'sync_status': 'FAILED', 'error': 'sync_movie_detail returned empty/False'}

    if isinstance(raw_result, dict):
        status_str = str(raw_result.get('status') or raw_result.get('sync_status') or '').upper()
        ok = raw_result.get('ok')
        if ok is None:
            ok = raw_result.get('success')
        if ok is None:
            ok = status_str not in ('ERROR', 'FAILED', 'FAIL')
        return {
            'ok': bool(ok),
            'created': bool(raw_result.get('created') or raw_result.get('is_created')),
            'sync_status': status_str or ('OK' if ok else 'FAILED'),
            'error': str(raw_result.get('error') or raw_result.get('detail') or ''),
        }

    if isinstance(raw_result, Movie):
        sync_st = str(getattr(raw_result, 'sync_status', '') or 'OK').upper()
        return {
            'ok': sync_st != 'FAILED',
            'created': bool(getattr(raw_result, '_is_newly_created', False)),
            'sync_status': sync_st,
            'error': getattr(raw_result, 'sync_error', '') or '',
        }

    if hasattr(raw_result, 'success') and hasattr(raw_result, 'sync_status'):
        return {
            'ok': bool(raw_result.success),
            'created': bool(getattr(raw_result, 'created', False)),
            'sync_status': str(raw_result.sync_status).upper(),
            'error': str(getattr(raw_result, 'error', '') or ''),
        }

    if isinstance(raw_result, tuple):
        if len(raw_result) >= 2 and isinstance(raw_result[0], Movie):
            return {
                'ok': True,
                'created': bool(raw_result[1]),
                'sync_status': str(getattr(raw_result[0], 'sync_status', '') or 'OK').upper(),
                'error': getattr(raw_result[0], 'sync_error', '') or '',
            }
        return {'ok': bool(raw_result[0]), 'created': False, 'sync_status': 'OK', 'error': ''}

    return {'ok': bool(raw_result), 'created': False, 'sync_status': 'OK', 'error': ''}


def invalidate_caches_safely(slugs: Optional[List[str]] = None, tag: str = 'kkphim_sync') -> None:
    """Làm mới cache nội bộ và bắn tín hiệu đồng bộ Edge/Next.js ISR an toàn."""
    clean_slugs = [s for s in (slugs or []) if s]
    try:
        from core.views.admin_suite_views import _invalidate_movie_cache, _invalidate_taxonomy_cache
        if len(clean_slugs) == 1:
            _invalidate_movie_cache(slug=clean_slugs[0])
        else:
            _invalidate_movie_cache()
        _invalidate_taxonomy_cache()
    except Exception as exc:
        logger.debug("Local admin cache invalidation skipped: %s", exc)

    try:
        from core.sync_signals import queue_sync_event
        reval_paths = ['/'] + [f"/movie/{s}" for s in clean_slugs[:50]]
        queue_sync_event(
            cache_keys=['movies_list_*', 'home_featured_movies', 'home_recent_movies'],
            revalidate_paths=reval_paths,
            tag=tag,
        )
    except Exception as exc:
        logger.debug("Sync event dispatch skipped: %s", exc)
