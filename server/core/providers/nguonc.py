"""
NguonC v1 Provider Adapter (`adapter_type = 'nguonc_v1'`).
Supports `phim.nguonc.com`:
- List: `/api/films/phim-moi-cap-nhat?page={page}`
- Detail: `/api/film/{slug}`
- Episodes: `movie.episodes[].items[]` (`m3u8` & `embed` fields)
- Standard image roles (`poster_url` portrait 2:3, `thumb_url` landscape 16:9).
"""

from __future__ import annotations

import logging
import math
import re
from typing import Any

from core.providers.base import (
    BaseProviderAdapter,
    NormalizedEpisode,
    NormalizedMovie,
    ProviderError,
    ProviderPageItem,
    ProviderPageResult,
    build_node_allowed_hosts,
    clean_html_text,
    extract_csv_text,
    normalize_episode_stream_urls,
    parse_modified_datetime,
    safe_int,
    safe_url_template,
    sanitize_media_url,
)
from core.services.cdn_rewriter import normalize_audio_type
from core.services.crawler_service import _nfc_str, extract_episode_number

logger = logging.getLogger('core.providers.nguonc')


def _parse_nguonc_category_map(raw_cat: Any) -> dict[str, Any]:
    """
    NguonC returns `category` as a numbered dict:
    {
      "1": {"group": {"name": "Định dạng"}, "list": [{"name": "Phim bộ"}]},
      "2": {"group": {"name": "Thể loại"}, "list": [{"name": "Hành Động"}]},
      "3": {"group": {"name": "Năm"}, "list": [{"name": "2026"}]},
      "4": {"group": {"name": "Quốc gia"}, "list": [{"name": "Hàn Quốc"}]}
    }
    """
    parsed: dict[str, Any] = {'genres': '', 'country': '', 'year': 0, 'movie_type': ''}
    if isinstance(raw_cat, list):
        parsed['genres'] = extract_csv_text(raw_cat, '')
        return parsed
    if not isinstance(raw_cat, dict):
        return parsed

    for entry in raw_cat.values():
        if not isinstance(entry, dict):
            continue
        group_name = str((entry.get('group') or {}).get('name') or '').strip().lower()
        items = entry.get('list') or []
        names = [
            _nfc_str(i.get('name'))
            for i in items
            if isinstance(i, dict) and str(i.get('name') or '').strip()
        ]
        if not names:
            continue
        if 'thể loại' in group_name or 'the loai' in group_name:
            parsed['genres'] = ', '.join(names)
        elif 'quốc gia' in group_name or 'quoc gia' in group_name:
            parsed['country'] = ', '.join(names)
        elif 'năm' in group_name or 'nam' in group_name:
            parsed['year'] = safe_int(names[0], 0)
        elif 'định dạng' in group_name or 'dinh dang' in group_name:
            fmt = names[0].lower()
            if 'lẻ' in fmt or 'le' in fmt:
                parsed['movie_type'] = 'single'
            elif 'hoạt hình' in fmt or 'hoat hinh' in fmt or 'anime' in fmt:
                parsed['movie_type'] = 'hoathinh'
            elif 'tv' in fmt:
                parsed['movie_type'] = 'tvshows'
            else:
                parsed['movie_type'] = 'series'
    return parsed


class NguonCAdapter(BaseProviderAdapter):
    adapter_type: str = 'nguonc_v1'
    display_name: str = 'NguonC v1 (phim.nguonc.com)'
    supports_crawl: bool = True
    default_image_orientation: str = 'standard'
    default_hls_filter_profile: str = 'none'
    default_image_base_url: str = ''
    default_base_url: str = 'https://phim.nguonc.com'

    def build_recent_url(self, base_url: str, page: int, config: dict[str, Any] | None = None) -> str:
        base = (base_url or self.default_base_url).strip().rstrip('/')
        cfg = config or {}
        endpoint = str(cfg.get('recent_endpoint') or '/api/films/phim-moi-cap-nhat?page={page}').strip()
        p = max(1, int(page or 1))
        if endpoint.startswith(('http://', 'https://')):
            return safe_url_template(endpoint, page=p)
        return f"{base}/{safe_url_template(endpoint.lstrip('/'), page=p)}"

    def build_detail_url(self, base_url: str, external_slug: str, config: dict[str, Any] | None = None) -> str:
        base = (base_url or self.default_base_url).strip().rstrip('/')
        cfg = config or {}
        endpoint = str(cfg.get('detail_endpoint') or '/api/film/{slug}').strip()
        if endpoint.startswith(('http://', 'https://')):
            return safe_url_template(endpoint, slug=external_slug, external_slug=external_slug)
        return f"{base}/{safe_url_template(endpoint.lstrip('/'), slug=external_slug, external_slug=external_slug)}"

    def fetch_recent_page(
        self,
        node: Any,
        page: int = 1,
        session: Any = None,
    ) -> ProviderPageResult:
        base_url = self.get_base_url(node)
        cfg = self.get_config(node)
        url = self.build_recent_url(base_url, page, cfg)
        payload = self._fetch_json(url, node, session=session)

        raw_items = payload.get('items') or []
        paginate = payload.get('paginate') or payload.get('pagination') or {}
        total_items = max(0, safe_int(paginate.get('total_items') or paginate.get('totalItems'), 0))
        per_page = max(0, safe_int(paginate.get('items_per_page') or paginate.get('totalItemsPerPage'), 0))
        total_pages = safe_int(paginate.get('total_page') or paginate.get('total_pages') or paginate.get('totalPages'), 0)
        if total_pages <= 0 and total_items > 0 and per_page > 0:
            total_pages = math.ceil(total_items / per_page)
        total_pages = max(1, total_pages)

        items: list[ProviderPageItem] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            slug = str(entry.get('slug') or '').strip().lower()
            if not slug:
                continue
            items.append(ProviderPageItem(
                external_slug=slug,
                name=clean_html_text(entry.get('name') or ''),
                origin_name=clean_html_text(entry.get('original_name') or entry.get('origin_name') or ''),
                year=safe_int(entry.get('year'), 0),
                episode_current=_nfc_str(entry.get('current_episode') or entry.get('episode_current') or ''),
                episode_total=_nfc_str(entry.get('total_episodes') or entry.get('episode_total') or ''),
                source_modified_at=parse_modified_datetime(entry.get('modified')),
                external_id=str(entry.get('id') or entry.get('_id') or '').strip(),
                raw=entry,
            ))

        if total_items <= 0 and items:
            total_items = len(items)

        return ProviderPageResult(
            page=max(1, int(page or 1)),
            total_pages=total_pages,
            total_items=total_items,
            items=items,
            adapter_type=self.adapter_type,
            source_url=url,
            image_base_url=str(getattr(node, 'image_base_url', '') or '').strip().rstrip('/'),
        )

    def fetch_movie_detail(
        self,
        node: Any,
        external_slug: str,
        session: Any = None,
    ) -> tuple[NormalizedMovie | None, list[NormalizedEpisode]]:
        clean_slug = str(external_slug or '').strip().lower()
        base_url = self.get_base_url(node)
        cfg = self.get_config(node)
        url = self.build_detail_url(base_url, clean_slug, cfg)
        payload = self._fetch_json(url, node, session=session)

        status_flag = payload.get('status')
        if status_flag is False or str(status_flag or '').lower() == 'error':
            msg = str(payload.get('message') or payload.get('msg') or f"NguonC returned error for '{clean_slug}'")
            is_404 = any(tok in msg.lower() for tok in ('not found', 'không tìm thấy', '404'))
            raise ProviderError(msg, status_code=404 if is_404 else 0, not_found=is_404)

        movie_data = payload.get('movie')
        if not isinstance(movie_data, dict) or not movie_data:
            raise ProviderError(f"Missing or empty 'movie' object in NguonC payload for '{clean_slug}'")

        cat_info = _parse_nguonc_category_map(movie_data.get('category'))
        poster_url = self.resolve_image_url(str(movie_data.get('thumb_url') or movie_data.get('poster_url') or ''), node)
        thumb_url = self.resolve_image_url(str(movie_data.get('poster_url') or movie_data.get('thumb_url') or ''), node)
        # Preserve explicit poster_url / thumb_url under standard role if both provided distinctly
        explicit_poster = self.resolve_image_url(str(movie_data.get('poster_url') or ''), node)
        explicit_thumb = self.resolve_image_url(str(movie_data.get('thumb_url') or ''), node)
        if explicit_poster and explicit_thumb:
            poster_url = explicit_poster
            thumb_url = explicit_thumb

        ep_current = _nfc_str(movie_data.get('current_episode') or movie_data.get('episode_current') or '')
        ep_total = _nfc_str(movie_data.get('total_episodes') or movie_data.get('episode_total') or '')
        status_val = 'completed'
        low_cur = ep_current.lower()
        if 'hoàn tất' not in low_cur and 'full' not in low_cur and ep_current:
            tot_n = safe_int(ep_total, 0)
            cur_m = re.search(r'(\d+)', ep_current)
            cur_n = int(cur_m.group(1)) if cur_m else 0
            if tot_n > 0 and cur_n < tot_n:
                status_val = 'ongoing'
            elif 'đang' in low_cur or 'tập' in low_cur:
                status_val = 'ongoing'

        raw_time = str(movie_data.get('time') or '').strip()
        m_time = re.search(r'(\d+)', raw_time)
        time_minutes = int(m_time.group(1)) if m_time else None

        norm_movie = NormalizedMovie(
            external_slug=str(movie_data.get('slug') or clean_slug).strip().lower() or clean_slug,
            name=(clean_html_text(movie_data.get('name') or clean_slug) or clean_slug)[:200],
            origin_name=clean_html_text(movie_data.get('original_name') or movie_data.get('origin_name') or '')[:250],
            external_id=str(movie_data.get('id') or movie_data.get('_id') or '').strip()[:255],
            description=clean_html_text(movie_data.get('description') or movie_data.get('content') or ''),
            genres=(cat_info['genres'] or extract_csv_text(movie_data.get('genres'), ''))[:200],
            country=(cat_info['country'] or extract_csv_text(movie_data.get('country'), 'Âu Mỹ'))[:100],
            director=extract_csv_text(movie_data.get('director'), 'Đang cập nhật')[:200],
            year=safe_int(movie_data.get('year'), 0) or cat_info['year'],
            movie_type=cat_info['movie_type'] or str(movie_data.get('type') or 'series').strip().lower(),
            status=status_val,
            poster_url=poster_url,
            thumb_url=thumb_url,
            backdrop_url=thumb_url or poster_url,
            trailer_url=sanitize_media_url(movie_data.get('trailer_url') or '', max_len=500),
            quality=(_nfc_str(movie_data.get('quality')) or 'FHD')[:50],
            lang=(_nfc_str(movie_data.get('language') or movie_data.get('lang')) or 'Vietsub')[:50],
            episode_current=ep_current[:100],
            episode_total=ep_total[:100],
            time_minutes=time_minutes,
            source_modified_at=parse_modified_datetime(movie_data.get('modified')),
            image_orientation=self.get_image_orientation(node),
            raw_payload=movie_data,
        )

        episodes_raw = movie_data.get('episodes') or payload.get('episodes') or []
        if not isinstance(episodes_raw, list):
            episodes_raw = []

        node_allowed_hosts = tuple(build_node_allowed_hosts(node, extra_hosts=('phim.nguonc.com',)))
        episodes: list[NormalizedEpisode] = []
        for grp_idx, grp in enumerate(episodes_raw, start=1):
            if not isinstance(grp, dict):
                continue
            raw_srv_name = _nfc_str(grp.get('server_name')) or f"Vietsub #{grp_idx}"
            audio_type, _ = normalize_audio_type(raw_srv_name)
            items_list = grp.get('items') or grp.get('server_data') or []
            if not isinstance(items_list, list):
                continue
            for ep_idx, item in enumerate(items_list, start=1):
                if not isinstance(item, dict):
                    continue
                m3u8, embed = normalize_episode_stream_urls(
                    item.get('m3u8') or item.get('link_m3u8') or '',
                    item.get('embed') or item.get('link_embed') or '',
                    node_allowed_hosts=node_allowed_hosts,
                    upgrade_http_m3u8=True,
                )
                if not m3u8 and not embed:
                    continue
                ep_season = safe_int(item.get('season'), 1) or 1
                raw_ep_slug = str(item.get('slug') or '').strip()
                ep_name = (clean_html_text(item.get('name')) or f"Tập {ep_idx}")[:200]
                ep_num = extract_episode_number(ep_name, raw_ep_slug, default=ep_idx)
                ep_slug = (raw_ep_slug or f"tap-{ep_num or 1}")[:100]
                episodes.append(NormalizedEpisode(
                    name=ep_name,
                    slug=ep_slug,
                    number=ep_num,
                    season=ep_season,
                    audio_type=audio_type,
                    server_name=raw_srv_name,
                    m3u8_url=m3u8,
                    embed_url=embed,
                ))

        return norm_movie, episodes
