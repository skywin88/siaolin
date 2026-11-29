import gc
import json
import logging
import re
import unicodedata
from urllib.parse import parse_qs, unquote, urlparse

import requests
from django.conf import settings
from django.utils import timezone
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from core.cache_keys import (
    CRAWLER_GLOBAL_LOCK_KEY,
    CRAWLER_GLOBAL_LOCK_NAME,
    acquire_crawler_lock_token,
    release_crawler_lock_token,
    renew_crawler_lock_token,
)
from core.models import CrawlLog, Episode, Movie, SlugRedirect
from core.sync_signals import queue_sync_event
from core.utils.text_sanitizers import (
    _nfc_str,
    extract_csv_text as _extract_csv_nfc,
    remove_accents,
)

logger = logging.getLogger('core.crawler')

ADVISORY_LOCK_ID = 998877

ALLOWED_CRAWLER_CATEGORIES = (
    'all',
    'new',
    'kkphim',
    'phimapi',
    'phim-le',
    'phim-bo',
    'hoat-hinh',
    'tv-shows',
)

SAFE_SLUG_PATTERN = re.compile(r'^[a-z0-9._-]+$')


def _is_safe_slug(slug) -> bool:
    clean = str(slug or '').strip().lower()
    if not clean or len(clean) > 250:
        return False
    if clean.startswith('.') or '..' in clean or '/' in clean or '\\' in clean:
        return False
    return bool(SAFE_SLUG_PATTERN.fullmatch(clean))


def _safe_unquote(v: str) -> str:
    """Giải mã an toàn URL encoding một hoặc nhiều lớp (VD: %252F -> %2F -> /)."""
    if not v:
        return ''
    s = str(v).strip()
    for _ in range(3):
        if '%' in s:
            nxt = unquote(s)
            if nxt == s:
                break
            s = nxt
        else:
            break
    return s.strip()


def extract_m3u8_from_embed(url: str) -> str:
    """
    Bóc tách URL .m3u8 từ link player/embed nếu có tham số ?url=...
    hoặc query param chứa .m3u8, hoặc URL trực tiếp kết thúc bằng .m3u8.
    """
    if not url or not isinstance(url, str):
        return ''
    u = url.strip()
    if not u:
        return ''

    if '?' in u or '&' in u:
        try:
            parsed = urlparse(u)
            qs = parse_qs(parsed.query)
            for param in ('url', 'link', 'source', 'file', 'm3u8'):
                for val in qs.get(param, []):
                    val_clean = _safe_unquote(val)
                    if '.m3u8' in val_clean:
                        return val_clean
        except Exception:
            pass

        m = re.search(r'[?&](?:url|link|source|file|m3u8)=([^&]+)', u, re.IGNORECASE)
        if m:
            try:
                val = _safe_unquote(m.group(1))
                if '.m3u8' in val:
                    return val
            except Exception:
                pass

    if '.m3u8' in u and not any(k in u.lower() for k in ('/player/?', '/player?', '/embed/?', '/embed?')):
        return u

    return ''


def build_normalized_key(origin_name: str, release_year: int) -> str:
    clean = remove_accents(origin_name or '').lower().strip()
    clean = re.sub(r'[^a-z0-9]+', '_', clean).strip('_')
    return f"{clean}_{release_year or 0}"


class CrawlMovieResult(tuple):
    """
    Tuple kết quả cào phim (created: bool, ep_count: int).
    Vừa cho phép giải nén `created, ep_count = crawler.crawl_movie_by_slug(...)`,
    vừa tương thích biểu thức boolean `if crawler.crawl_movie_by_slug(...)`.
    """
    def __new__(cls, created: bool, ep_count: int):
        return super().__new__(cls, (bool(created), int(ep_count)))

    @property
    def created(self) -> bool:
        return self[0]

    @property
    def ep_count(self) -> int:
        return self[1]

    def __bool__(self) -> bool:
        return bool(self[0] or self[1] > 0)


def extract_episode_number(name: str, slug: str, default: int = 1) -> int:
    clean_name = str(name or '').strip().lower()
    clean_slug = str(slug or '').strip().lower()
    if clean_name in ('full', 'tap-full', 'tron-bo') or clean_slug in ('full', 'tap-full', 'tron-bo'):
        return 1
    m_name = re.search(r'(?:t[aậ]p|ep(?:isode)?)[-_\s.:]*(\d+)', clean_name)
    if m_name:
        try:
            return int(m_name.group(1))
        except ValueError:
            pass
    m_slug = re.search(r'(?:t[aậ]p|ep(?:isode)?)[-_\s.:]*(\d+)', clean_slug)
    if m_slug:
        try:
            return int(m_slug.group(1))
        except ValueError:
            pass
    if clean_name.isdigit():
        try:
            return int(clean_name)
        except ValueError:
            pass
    m_end = re.search(r'[-_\s](\d+)\s*$', clean_name)
    if m_end:
        try:
            return int(m_end.group(1))
        except ValueError:
            pass
    for num in re.findall(r'\b\d+\b', f"{clean_name} {clean_slug}"):
        try:
            val = int(num)
            if val not in (360, 480, 720, 1080, 2160) and not (1900 <= val <= 2099):
                return val
        except ValueError:
            pass
    return default


class ZeroCostMovieCrawler:
    PROVIDERS = {
        'kkphim': {
            'server_name': 'VIP Direct / KKPhim',
            'priority': 1,
            'list_url': 'https://phimapi.com/danh-sach/phim-moi-cap-nhat-v3?page={page}',
            'detail_url': 'https://phimapi.com/phim/{slug}',
        },
    }

    def __init__(self, timeout: int = 10, source: str = None, **kwargs):
        self.timeout = timeout
        clean_source = str(source or '').strip().lower()
        self.source = clean_source if clean_source in ALLOWED_CRAWLER_CATEGORIES else 'kkphim'
        self.session = requests.Session()
        retry_strategy = Retry(
            total=3,
            backoff_factor=0.6,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({'GET'}),
        )
        adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20, max_retries=retry_strategy)
        self.session.mount('https://', adapter)
        self.session.mount('http://', adapter)
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
            'Accept': 'application/json',
        })

    def _save_movie_payload(self, slug: str, payload: dict):
        """
        Lưu diff payload qua unified sync_movie_payload (sanitize HTML/URL,
        resolve_movie_classification, multi-server priority, bảo toàn UUID và is_manual).
        """
        from core.services.kkphim_sync_service import sync_movie_payload

        movie_data = payload.get("movie") or {}
        episodes_data = payload.get("episodes") or []
        movie_slug = slug or movie_data.get("slug") or ''
        _movie, res = sync_movie_payload(
            movie_slug,
            movie_data,
            episodes_data,
            source_provider='kkphim',
        )
        return res.created, res.episodes_synced

    CRAWLER_LOCK_KEY = CRAWLER_GLOBAL_LOCK_KEY
    CRAWLER_LOCK_TTL = 1800

    def acquire_advisory_lock(self) -> bool:
        """Khóa phân tán Redis/Cache dùng chung với global crawler mutex chống chồng lấn."""
        try:
            acquired, owner_token, redis_conn = acquire_crawler_lock_token(
                CRAWLER_GLOBAL_LOCK_NAME,
                ttl=self.CRAWLER_LOCK_TTL,
            )
            self._lock_acquired = acquired
            self._lock_owner_token = owner_token
            self._lock_redis_conn = redis_conn
            return acquired
        except Exception as e:
            logger.warning(f"Distributed crawler lock acquire failed: {e}")
            self._lock_acquired = False
            self._lock_owner_token = ''
            self._lock_redis_conn = None
            return False

    def renew_advisory_lock(self) -> bool:
        """Gia hạn TTL khóa phân tán trên mỗi trang để tránh hết hạn giữa chừng."""
        if not getattr(self, '_lock_acquired', False):
            return False
        try:
            return renew_crawler_lock_token(
                CRAWLER_GLOBAL_LOCK_NAME,
                getattr(self, '_lock_owner_token', ''),
                ttl=self.CRAWLER_LOCK_TTL,
                redis_conn=getattr(self, '_lock_redis_conn', None),
            )
        except Exception as e:
            logger.warning(f"Distributed crawler lock renew failed: {e}")
            return False

    def release_advisory_lock(self):
        if not getattr(self, '_lock_acquired', False):
            return
        try:
            release_crawler_lock_token(
                CRAWLER_GLOBAL_LOCK_NAME,
                getattr(self, '_lock_owner_token', ''),
                redis_conn=getattr(self, '_lock_redis_conn', None),
            )
        except Exception as e:
            logger.warning(f"Distributed crawler lock release error: {e}")
        finally:
            self._lock_acquired = False
            self._lock_owner_token = ''
            self._lock_redis_conn = None

    def fetch_tmdb_enrichment(self, title: str, year: int = None, tmdb_id: str = None) -> dict:
        api_key = getattr(settings, 'TMDB_API_KEY', '')
        if not api_key:
            return {}
        try:
            if tmdb_id:
                url = f"https://api.themoviedb.org/3/movie/{tmdb_id}?api_key={api_key}&language=vi-VN"
                r = self.session.get(url, timeout=5)
                if r.status_code == 200:
                    data = r.json()
                    return {
                        'poster_url': f"https://image.tmdb.org/t/p/w500{data.get('poster_path')}" if data.get('poster_path') else None,
                        'backdrop_url': f"https://image.tmdb.org/t/p/original{data.get('backdrop_path')}" if data.get('backdrop_path') else None,
                        'tmdb_rating': data.get('vote_average'),
                        'description': _nfc_str(data.get('overview')) or None,
                    }
            if title:
                url = f"https://api.themoviedb.org/3/search/multi?api_key={api_key}&query={title}&language=vi-VN"
                if year:
                    url += f"&year={year}"
                r = self.session.get(url, timeout=5)
                if r.status_code == 200:
                    results = r.json().get('results') or []
                    if results:
                        first = results[0]
                        return {
                            'tmdb_id': str(first.get('id')),
                            'poster_url': f"https://image.tmdb.org/t/p/w500{first.get('poster_path')}" if first.get('poster_path') else None,
                            'backdrop_url': f"https://image.tmdb.org/t/p/original{first.get('backdrop_path')}" if first.get('backdrop_path') else None,
                            'tmdb_rating': first.get('vote_average'),
                            'description': _nfc_str(first.get('overview')) or None,
                        }
        except Exception:
            pass
        return {}

    def find_canonical_movie(
        self,
        tmdb_id: str = '',
        slug: str = '',
        origin_name: str = '',
        release_year: int = 0,
        movie_type: str = 'single',
        name: str = '',
        year: int = None,
        isMovie: bool = None,
    ):
        """
        Tra cứu Movie chuẩn tắc CHỈ theo `slug` chính xác hoặc `SlugRedirect`.
        Tuyệt đối KHÔNG gộp 2 slug KKPhim khác nhau theo fuzzy name/year hay tmdb_id.
        """
        if not slug:
            return None
        raw_slug = str(slug).strip()
        clean_slug = raw_slug.lower()
        if not clean_slug:
            return None

        match = Movie.objects.filter(slug=clean_slug).first()
        if match:
            return match

        if raw_slug != clean_slug:
            match = Movie.objects.filter(slug=raw_slug).first()
            if match:
                return match

        redirect = SlugRedirect.objects.filter(old_slug=clean_slug).first()
        if redirect is None and raw_slug != clean_slug:
            redirect = SlugRedirect.objects.filter(old_slug=raw_slug).first()
        if redirect:
            match = Movie.objects.filter(slug=redirect.new_slug).first()
            if match:
                return match

        return None

    def _parse_kkphim_detail(self, slug: str, server_node=None) -> dict:
        from core.providers import ProviderAdapterRegistry, normalized_episodes_to_groups
        from core.services.kkphim_sync_service import get_active_crawlable_server_nodes

        clean_slug = str(slug or '').strip().lower()
        if not _is_safe_slug(clean_slug):
            logger.warning("Rejected invalid provider slug before URL interpolation: %r", slug)
            return {}

        target_node = server_node
        if target_node is None:
            active_nodes = get_active_crawlable_server_nodes()
            target_node = active_nodes[0] if active_nodes else None
        if target_node is None:
            return {}

        try:
            adapter = ProviderAdapterRegistry.infer_adapter_for_node(target_node)
            norm_movie, norm_eps = adapter.fetch_movie_detail(target_node, clean_slug, session=self.session)
            if norm_movie is None:
                return {}
            return {
                'item': norm_movie.to_movie_data_dict(),
                'episodes_raw': normalized_episodes_to_groups(norm_eps),
                'provider': adapter.adapter_type,
            }
        except Exception as e:
            logger.warning(f"Error parsing provider detail {clean_slug}: {e}")
            return {}

    def ingest_single_detail(self, detail_payload: dict) -> Movie:
        """
        Delegate KKPhim single-movie ingestion cleanly to kkphim_sync_service
        (supports both slug string -> sync_movie_detail and pre-fetched payload -> sync_movie_payload).
        """
        from core.services.kkphim_sync_service import (
            sanitize_crawled_url,
            strip_html_description,
            sync_movie_detail,
            sync_movie_payload,
        )

        if isinstance(detail_payload, str):
            res = sync_movie_detail(detail_payload)
            if not res.success:
                return None
            movie = Movie.objects.filter(slug=res.slug).first()
            if movie:
                movie._is_newly_created = res.created
            return movie

        if not isinstance(detail_payload, dict):
            return None

        item = detail_payload.get('item') or detail_payload.get('movie') or {}
        if not isinstance(item, dict) or not item:
            slug_only = detail_payload.get('slug')
            if slug_only:
                res = sync_movie_detail(str(slug_only))
                if not res.success:
                    return None
                movie = Movie.objects.filter(slug=res.slug).first()
                if movie:
                    movie._is_newly_created = res.created
                return movie
            return None

        episodes_raw = (
            detail_payload.get('episodes_raw')
            if 'episodes_raw' in detail_payload
            else (detail_payload.get('episodes') or [])
        )
        slug = str(item.get('slug') or detail_payload.get('slug') or '').strip().lower()
        if not _is_safe_slug(slug):
            logger.warning("Rejected invalid slug in ingest_single_detail: %r", slug)
            return None

        movie, res = sync_movie_payload(
            slug,
            item,
            episodes_raw if isinstance(episodes_raw, list) else [],
            source_provider=str(detail_payload.get('provider') or 'kkphim'),
        )
        if movie is None:
            return None
        movie._is_newly_created = res.created

        if res.created:
            enrichment = self.fetch_tmdb_enrichment(
                movie.origin_name or movie.name,
                movie.release_year or movie.year,
                movie.tmdb_id,
            )
            if enrichment:
                changed = False
                for k, v in enrichment.items():
                    if not v or getattr(movie, k, None):
                        continue
                    if k in ('poster_url', 'backdrop_url'):
                        v = sanitize_crawled_url(v, allow_relative_phimimg=True, max_len=500)
                        if not v:
                            continue
                    elif k == 'description':
                        v = strip_html_description(v)
                    elif isinstance(v, str):
                        v = unicodedata.normalize('NFC', v)
                    setattr(movie, k, v)
                    changed = True
                if changed:
                    movie.save()

        return movie

    def crawl_multi_sources(self, pages: int = 1):
        """Tiến trình cào phim mới cập nhật từ tất cả Admin ServerNode đang hoạt động qua ProviderAdapterRegistry."""
        from core.providers import ProviderAdapterRegistry
        from core.services.kkphim_sync_service import (
            get_active_crawlable_server_nodes,
            sync_movie_detail,
        )
        from core.signals import suppress_backdrop_scan_trigger

        if not self.acquire_advisory_lock():
            logger.warning("Crawler already running on another process. Skipping overlap.")
            return {'status': 'locked', 'created': 0, 'updated': 0, 'episodes': 0}

        active_nodes = get_active_crawlable_server_nodes()
        sources_label = ','.join(n.code or n.name for n in active_nodes)[:255] if active_nodes else 'none'
        log_obj = CrawlLog.objects.create(
            trigger='auto',
            sources=sources_label,
            pages=pages,
            status='running'
        )

        if not active_nodes:
            log_obj.status = 'success'
            log_obj.finished_at = timezone.now()
            log_obj.save()
            self.release_advisory_lock()
            return {'status': 'skipped_no_active_servers', 'created': 0, 'updated': 0, 'episodes': 0, 'errors': []}

        created_movies = []
        updated_movies = []
        item_errors = []
        pages_ok = 0
        try:
            with suppress_backdrop_scan_trigger():
                for node in active_nodes:
                    adapter = ProviderAdapterRegistry.infer_adapter_for_node(node)
                    for p in range(1, pages + 1):
                        try:
                            page_res = adapter.fetch_recent_page(node, page=p, session=self.session)
                            pages_ok += 1
                        except Exception as e:
                            item_errors.append(f"[{node.code or node.name}] Page {p}: {e}")
                            logger.error("Error crawling node=%s page=%d: %s", node.code or node.name, p, e)
                            continue

                        for p_item in page_res.items:
                            slug = str(p_item.external_slug or '').strip().lower()
                            if not slug:
                                continue
                            try:
                                res = sync_movie_detail(slug, server_node=node, defer_invalidation=True)
                                if res.success:
                                    if res.created:
                                        created_movies.append(res.slug)
                                    else:
                                        updated_movies.append(res.slug)
                                else:
                                    item_errors.append(f"{slug}: {res.error}")
                                    logger.warning("Sync failed for item '%s' on page %d: %s", slug, p, res.error)
                            except Exception as item_exc:
                                item_errors.append(f"{slug}: {item_exc}")
                                logger.error("Error crawling item '%s' on page %d: %s", slug, p, item_exc)
                                continue

                        gc.collect()

            all_slugs = list(set(created_movies + updated_movies))
            reval_paths = ['/'] + [f"/movie/{s}" for s in all_slugs[:50]]
            queue_sync_event(
                cache_keys=['movies_list_*', 'home_featured_movies', 'home_recent_movies'],
                revalidate_paths=reval_paths,
                tag='crawl_batch'
            )

            created_count = len(set(created_movies))
            updated_count = len(set(updated_movies))
            total_eps = Episode.objects.filter(movie__slug__in=all_slugs).count() if all_slugs else 0

            final_status = 'success' if not item_errors else ('partial' if (pages_ok > 0 or all_slugs) else 'failed')
            log_obj.status = final_status
            log_obj.created_count = created_count
            log_obj.updated_count = updated_count
            log_obj.episodes_count = total_eps
            if item_errors:
                log_obj.errors_json = json.dumps(item_errors[:200], ensure_ascii=False)
            log_obj.finished_at = timezone.now()
            log_obj.save()
            return {
                'status': final_status,
                'created': created_count,
                'updated': updated_count,
                'episodes': total_eps,
                'errors': item_errors,
            }
        except Exception as e:
            log_obj.status = 'failed'
            log_obj.finished_at = timezone.now()
            log_obj.save()
            logger.exception(f"Crawler failed: {e}")
            return {'status': 'error', 'detail': str(e), 'created': 0, 'updated': 0, 'episodes': 0}
        finally:
            self.release_advisory_lock()

    def crawl_movie_by_slug(self, slug: str) -> CrawlMovieResult:
        """Cào phim theo slug qua unified kkphim_sync_service.sync_movie_detail."""
        from core.services.kkphim_sync_service import count_valid_kkphim_episodes, sync_movie_detail

        try:
            res = sync_movie_detail(slug)
            if not res.success:
                return CrawlMovieResult(False, 0)
            movie = Movie.objects.filter(slug=res.slug).first()
            ep_count = count_valid_kkphim_episodes(movie) if movie else res.episodes_synced
            return CrawlMovieResult(res.created, ep_count)
        except Exception as e:
            logger.error(f"Error crawling movie by slug {slug}: {e}")
            return CrawlMovieResult(False, 0)

    def resync_single_movie(self, movie_id: str):
        """Tự chữa lành phim qua unified sync_movie_detail và xóa sạch cache v5 (bao gồm khóa `sn{sn_ver}` `[B-H10]`)."""
        from core.cache_keys import movie_detail_keys
        from core.services.kkphim_sync_service import (
            _invalidate_movie_detail_cache,
            sync_movie_detail,
        )

        try:
            movie = Movie.objects.filter(_id=movie_id).first()
            if not movie:
                return False
            slug = str(movie.slug or '').strip()
            movie_id_str = str(movie._id)

            res = sync_movie_detail(slug)
            _invalidate_movie_detail_cache(movie_id_str, slug)

            detail_keys = movie_detail_keys(movie_id=movie_id_str, slug=slug)
            queue_sync_event(
                cache_keys=list(dict.fromkeys(detail_keys + [
                    f"movie_detail_{slug}",
                    "clean_m3u8:*",
                ])),
                revalidate_paths=[f"/movie/{slug}"],
                tag='resync_movie',
            )
            return bool(res.success)
        except Exception as e:
            logger.error(f"Error resyncing single movie {movie_id}: {e}")
            return False

    def crawl_pages(self, pages: int = 1, categories: list = None) -> dict:
        """Tương thích ngược với management commands: cào đồng bộ các trang mới nhất."""
        res = self.crawl_multi_sources(pages=pages)
        return {
            'created': res.get('created', 0),
            'updated': res.get('updated', 0),
            'episodes': res.get('episodes', 0),
            'errors': res.get('errors', []) if res.get('status') in ('success', 'partial', 'skipped_no_active_servers') else [res.get('detail', 'error')],
        }

    def get_kkphim_total_pages(self, category: str = 'all', server_node=None) -> int:
        """Lấy tổng số trang hiện có từ active ServerNode thông qua ProviderAdapterRegistry."""
        from core.providers import ProviderAdapterRegistry
        from core.services.kkphim_sync_service import get_active_crawlable_server_nodes

        try:
            target_node = server_node
            if target_node is None:
                active_nodes = get_active_crawlable_server_nodes()
                target_node = active_nodes[0] if active_nodes else None
            if target_node is None:
                return 1

            adapter = ProviderAdapterRegistry.infer_adapter_for_node(target_node)
            if category in ('phim-le', 'phim-bo', 'hoat-hinh', 'tv-shows') and adapter.adapter_type == 'kkphim_v3':
                base = adapter.get_base_url(target_node)
                url = f'{base}/v1/api/danh-sach/{category}?page=1'
                data = adapter._fetch_json(url, target_node, session=self.session)
                pag = data.get('pagination') or (data.get('data') or {}).get('params', {}).get('pagination') or {}
                total_pages = pag.get('totalPages') or pag.get('total_pages') or 1
                return int(total_pages)

            page_res = adapter.fetch_recent_page(target_node, page=1, session=self.session)
            return max(1, int(page_res.total_pages or 1))
        except Exception as e:
            logger.warning(f"Error getting provider total pages: {e}")
            return 1

    def crawl_kkphim_page(self, page: int = 1, category: str = 'all', server_node=None) -> dict:
        """Cào 1 trang cụ thể từ active ServerNode qua ProviderAdapterRegistry + unified sync_movie_detail."""
        from core.providers import ProviderAdapterRegistry
        from core.services.kkphim_sync_service import (
            get_active_crawlable_server_nodes,
            sync_movie_detail,
        )
        from core.signals import suppress_backdrop_scan_trigger

        created_count = 0
        updated_count = 0
        episodes_count = 0
        errors = []

        try:
            target_node = server_node
            if target_node is None:
                active_nodes = get_active_crawlable_server_nodes()
                target_node = active_nodes[0] if active_nodes else None
            if target_node is None:
                return {'status': 'skipped_no_active_servers', 'created': 0, 'updated': 0, 'episodes': 0, 'total_pages': 0, 'errors': []}

            adapter = ProviderAdapterRegistry.infer_adapter_for_node(target_node)
            if category in ('phim-le', 'phim-bo', 'hoat-hinh', 'tv-shows') and adapter.adapter_type == 'kkphim_v3':
                base = adapter.get_base_url(target_node)
                url = f'{base}/v1/api/danh-sach/{category}?page={page}'
                data = adapter._fetch_json(url, target_node, session=self.session)
                raw_items = data.get('items') or (data.get('data') or {}).get('items') or []
                pag = data.get('pagination') or (data.get('data') or {}).get('params', {}).get('pagination') or {}
                total_pages = int(pag.get('totalPages') or pag.get('total_pages') or 0)
                slugs = [str((i or {}).get('slug') or '').strip().lower() for i in raw_items if isinstance(i, dict)]
            else:
                page_res = adapter.fetch_recent_page(target_node, page=page, session=self.session)
                total_pages = page_res.total_pages
                slugs = [p_item.external_slug for p_item in page_res.items]

            with suppress_backdrop_scan_trigger():
                for slug in slugs:
                    if not slug:
                        continue
                    try:
                        res = sync_movie_detail(slug, server_node=target_node)
                        if res.success:
                            if res.created:
                                created_count += 1
                            else:
                                updated_count += 1
                            episodes_count += int(res.episodes_synced)
                        else:
                            errors.append(f"{slug}: {res.error}")
                    except Exception as e:
                        errors.append(f"{slug}: {e}")

            return {
                'status': 'success' if not errors else ('partial' if (created_count or updated_count) else 'error'),
                'created': created_count,
                'updated': updated_count,
                'episodes': episodes_count,
                'total_pages': total_pages,
                'errors': errors,
            }
        except Exception as e:
            return {'status': 'error', 'created': 0, 'updated': 0, 'episodes': 0, 'errors': [str(e)]}

    def crawl_phimapi_page(self, page: int = 1, category: str = 'new') -> dict:
        return self.crawl_kkphim_page(page=page, category=category)

    def crawl_phimapi_single_movie(self, slug: str) -> dict:
        """Route single-movie sync to kkphim_sync_service.sync_movie_detail, returning legacy dict shape."""
        from core.services.kkphim_sync_service import sync_movie_detail

        try:
            res = sync_movie_detail(slug)
            if not res.success:
                return {
                    'status': 'error',
                    'detail': res.error or res.message or 'Không tìm thấy phim trên KKPhim',
                    'created': False,
                    'episodes_count': 0,
                    'sync_status': res.sync_status,
                }
            return {
                'status': 'success',
                'created': bool(res.created),
                'episodes_count': int(res.episodes_synced),
                'sync_status': res.sync_status,
                'movie_id': res.movie_id,
                'slug': res.slug,
            }
        except Exception as e:
            return {'status': 'error', 'detail': str(e), 'created': False, 'episodes_count': 0}

    def crawl_kkphim_range(self, from_page: int = 1, to_page: int = None, category: str = 'all', page_callback=None) -> dict:
        """
        Cào toàn bộ hoặc theo khoảng trang từ KKPhim.
        Gia hạn khóa phân tán trên mỗi trang và không bao giờ đẩy checkpoint vượt qua trang lỗi mà không ghi nhận.
        """
        if not self.acquire_advisory_lock():
            logger.warning("Crawler already running on another process.")
            return {'status': 'locked', 'created': 0, 'updated': 0, 'episodes': 0, 'errors': ['Lock is busy']}

        if to_page is None:
            to_page = self.get_kkphim_total_pages(category)

        total_pages_to_crawl = max(0, to_page - from_page + 1)
        log_obj = CrawlLog.objects.create(
            trigger='manual',
            sources=f"kkphim:{category}",
            pages=total_pages_to_crawl,
            status='running'
        )

        created_total = 0
        updated_total = 0
        episodes_total = 0
        all_errors = []
        failed_pages = []
        last_success_page = from_page - 1

        try:
            for p in range(from_page, to_page + 1):
                self.renew_advisory_lock()

                res = self.crawl_kkphim_page(page=p, category=category)
                c = res.get('created', 0)
                u = res.get('updated', 0)
                ep = res.get('episodes', 0)
                created_total += c
                updated_total += u
                episodes_total += ep
                if res.get('errors'):
                    all_errors.extend(res['errors'])

                page_ok = (res.get('status') == 'success')
                if not page_ok:
                    failed_pages.append(p)
                    logger.warning("KKPhim range crawl failed on page %d; recording without advancing checkpoint.", p)
                elif not failed_pages:
                    last_success_page = p

                checkpoint_data = {
                    'checkpoint_page': last_success_page,
                    'last_attempted_page': p,
                    'from_page': from_page,
                    'to_page': to_page,
                    'category': category,
                    'failed_pages': failed_pages,
                    'errors_count': len(all_errors),
                }
                log_obj.pages = last_success_page
                log_obj.created_count = created_total
                log_obj.updated_count = updated_total
                log_obj.episodes_count = episodes_total
                log_obj.errors_json = json.dumps(checkpoint_data, ensure_ascii=False)
                log_obj.save()

                if page_ok and not failed_pages:
                    try:
                        from core.models import SystemSetting
                        SystemSetting.objects.update_or_create(
                            key='crawl_checkpoint_kkphim',
                            defaults={'value': str(last_success_page), 'description': f'KKPhim crawl checkpoint: page {last_success_page}/{to_page}'}
                        )
                    except Exception:
                        pass

                if page_callback:
                    page_callback(p, to_page, c, u, ep)

                gc.collect()

            log_obj.status = 'success'
            log_obj.finished_at = timezone.now()
            log_obj.save()

            queue_sync_event(
                cache_keys=['movies_list_*', 'home_featured_movies', 'home_recent_movies'],
                revalidate_paths=['/'],
                tag='crawl_kkphim_range'
            )

            return {
                'status': 'success',
                'created': created_total,
                'updated': updated_total,
                'episodes': episodes_total,
                'from_page': from_page,
                'to_page': to_page,
                'last_page': last_success_page,
                'failed_pages': failed_pages,
                'errors': all_errors,
            }
        except KeyboardInterrupt:
            log_obj.status = 'interrupted'
            log_obj.finished_at = timezone.now()
            log_obj.save()
            logger.info(f"Crawl stopped by user at page {last_success_page}")
            return {
                'status': 'interrupted',
                'created': created_total,
                'updated': updated_total,
                'episodes': episodes_total,
                'last_page': last_success_page,
                'failed_pages': failed_pages,
                'errors': all_errors,
            }
        except Exception as e:
            log_obj.status = 'failed'
            log_obj.finished_at = timezone.now()
            all_errors.append(str(e))
            log_obj.save()
            logger.exception(f"Crawl KKPhim range error: {e}")
            return {
                'status': 'error',
                'detail': str(e),
                'created': created_total,
                'updated': updated_total,
                'episodes': episodes_total,
                'last_page': last_success_page,
                'failed_pages': failed_pages,
                'errors': all_errors,
            }
        finally:
            self.release_advisory_lock()

    # Aliases for external and inter-service calls
    save_diff_payload = _save_movie_payload
    upsert_kkphim_movie = ingest_single_detail


def save_diff_payload(slug: str, payload: dict):
    """Module-level function to save diff payload preserving movie and episode state."""
    crawler = ZeroCostMovieCrawler()
    return crawler.save_diff_payload(slug, payload)


def upsert_kkphim_movie(detail_payload: dict) -> Movie:
    """Module-level function to ingest/upsert a KKPhim movie payload."""
    crawler = ZeroCostMovieCrawler()
    return crawler.upsert_kkphim_movie(detail_payload)
