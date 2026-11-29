"""
OPhim v1 Provider Adapter (`adapter_type = 'ophim_v1'`).
Supports `ophim1.com` (`/danh-sach/phim-moi-cap-nhat?page={page}` and `/phim/{slug}`),
as well as `/v1/api/` envelope payloads, `pathImage` / `APP_DOMAIN_CDN_IMAGE` relative paths,
and `https://img.ophim.live/uploads/movies/` image normalization (NEVER phimimg.com).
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

logger = logging.getLogger('core.providers.ophim')


def _extract_ophim_ids(movie_data: dict[str, Any]) -> tuple[str, str]:
    tmdb_val = movie_data.get('tmdb')
    tmdb_id = str(tmdb_val.get('id') if isinstance(tmdb_val, dict) else (movie_data.get('tmdb_id') or tmdb_val or '')).strip()
    if tmdb_id in ('0', 'None', 'null'):
        tmdb_id = ''
    imdb_val = movie_data.get('imdb')
    imdb_id = str(imdb_val.get('id') if isinstance(imdb_val, dict) else (movie_data.get('imdb_id') or imdb_val or '')).strip()
    if imdb_id in ('0', 'None', 'null'):
        imdb_id = ''
    return tmdb_id, imdb_id


class OPhimV1Adapter(BaseProviderAdapter):
    adapter_type: str = 'ophim_v1'
    display_name: str = 'OPhim v1 (ophim1.com)'
    supports_crawl: bool = True
    default_image_orientation: str = 'standard'
    default_hls_filter_profile: str = 'none'
    default_image_base_url: str = 'https://img.ophim.live/uploads/movies'
    default_base_url: str = 'https://ophim1.com'

    def build_recent_url(self, base_url: str, page: int, config: dict[str, Any] | None = None) -> str:
        base = (base_url or self.default_base_url).strip().rstrip('/')
        cfg = config or {}
        endpoint = str(cfg.get('recent_endpoint') or '/danh-sach/phim-moi-cap-nhat?page={page}').strip()
        p = max(1, int(page or 1))
        if endpoint.startswith(('http://', 'https://')):
            return safe_url_template(endpoint, page=p)
        return f"{base}/{safe_url_template(endpoint.lstrip('/'), page=p)}"

    def build_detail_url(self, base_url: str, external_slug: str, config: dict[str, Any] | None = None) -> str:
        base = (base_url or self.default_base_url).strip().rstrip('/')
        cfg = config or {}
        endpoint = str(cfg.get('detail_endpoint') or '/phim/{slug}').strip()
        if endpoint.startswith(('http://', 'https://')):
            return safe_url_template(endpoint, slug=external_slug, external_slug=external_slug)
        return f"{base}/{safe_url_template(endpoint.lstrip('/'), slug=external_slug, external_slug=external_slug)}"

    def _resolve_ophim_image_base(self, payload: dict[str, Any]) -> str:
        data_node = payload.get('data') if isinstance(payload.get('data'), dict) else {}
        path_image = str(payload.get('pathImage') or data_node.get('pathImage') or '').strip().rstrip('/')
        if path_image:
            return path_image
        cdn_domain = str(data_node.get('APP_DOMAIN_CDN_IMAGE') or payload.get('APP_DOMAIN_CDN_IMAGE') or '').strip().rstrip('/')
        if cdn_domain:
            if '/uploads/movies' in cdn_domain:
                return cdn_domain
            return f"{cdn_domain}/uploads/movies"
        return self.default_image_base_url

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

        data_node = payload.get('data') if isinstance(payload.get('data'), dict) else {}
        raw_items = payload.get('items') or data_node.get('items') or []
        pagination = (
            payload.get('pagination')
            or (data_node.get('params') or {}).get('pagination')
            or {}
        )
        total_items = max(0, safe_int(pagination.get('totalItems') or pagination.get('total_items'), 0))
        per_page = max(0, safe_int(pagination.get('totalItemsPerPage') or pagination.get('total_items_per_page'), 0))
        total_pages = safe_int(pagination.get('totalPages') or pagination.get('total_pages'), 0)
        if total_pages <= 0 and total_items > 0 and per_page > 0:
            total_pages = math.ceil(total_items / per_page)
        total_pages = max(1, total_pages)

        img_base = self._resolve_ophim_image_base(payload)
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
                origin_name=clean_html_text(entry.get('origin_name') or ''),
                year=safe_int(entry.get('year'), 0),
                episode_current=_nfc_str(entry.get('episode_current') or ''),
                episode_total=_nfc_str(entry.get('episode_total') or ''),
                source_modified_at=parse_modified_datetime(entry.get('modified')),
                external_id=str(entry.get('_id') or '').strip(),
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
            image_base_url=img_base,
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

        if payload.get('status') is False or str(payload.get('status') or '').lower() == 'error':
            msg = str(payload.get('msg') or payload.get('message') or f"OPhim returned error for '{clean_slug}'")
            is_404 = any(tok in msg.lower() for tok in ('not found', 'không tìm thấy', '404'))
            raise ProviderError(msg, status_code=404 if is_404 else 0, not_found=is_404)

        data_node = payload.get('data') if isinstance(payload.get('data'), dict) else {}
        movie_data = payload.get('movie') or data_node.get('item')
        if not isinstance(movie_data, dict) or not movie_data:
            raise ProviderError(f"Missing or empty 'movie' object in OPhim payload for '{clean_slug}'")

        episodes_raw = payload.get('episodes') or movie_data.get('episodes') or []
        if not isinstance(episodes_raw, list):
            episodes_raw = []

        img_base = self._resolve_ophim_image_base(payload)
        orientation = self.get_image_orientation(node)

        raw_poster = str(movie_data.get('poster_url') or '').strip()
        raw_thumb = str(movie_data.get('thumb_url') or '').strip()

        resolved_poster = self.resolve_image_url(raw_poster, node, fallback_image_base=img_base)
        resolved_thumb = self.resolve_image_url(raw_thumb, node, fallback_image_base=img_base)

        # In OPhim's native payload, thumb_url is typically vertical (2:3) and poster_url is horizontal (16:9).
        # Under 'standard' orientation we expose canonical poster_url=portrait (2:3), thumb_url=landscape (16:9),
        # while respecting explicit '/poster' or '/thumb' path hints when already correctly oriented.
        if orientation == 'standard':
            has_explicit_hint = (
                '/poster' in resolved_poster.lower()
                or '/thumb' in resolved_thumb.lower()
            )
            if has_explicit_hint:
                canonical_poster = resolved_poster or resolved_thumb
                canonical_thumb = resolved_thumb or resolved_poster
                backdrop_url = resolved_thumb or resolved_poster
            else:
                canonical_poster = resolved_thumb or resolved_poster
                canonical_thumb = resolved_poster or resolved_thumb
                backdrop_url = resolved_poster or resolved_thumb
        else:
            canonical_poster = resolved_poster or resolved_thumb
            canonical_thumb = resolved_thumb or resolved_poster
            backdrop_url = resolved_poster or resolved_thumb

        raw_time = str(movie_data.get('time') or '').strip()
        m_time = re.search(r'(\d+)', raw_time)
        time_minutes = int(m_time.group(1)) if m_time else None

        raw_status = str(movie_data.get('status') or '').strip().lower()
        status_val = raw_status if raw_status in ('ongoing', 'completed', 'upcoming') else (
            'upcoming' if raw_status in ('trailer', 'coming_soon') else 'completed'
        )
        tmdb_id, imdb_id = _extract_ophim_ids(movie_data)

        norm_movie = NormalizedMovie(
            external_slug=str(movie_data.get('slug') or clean_slug).strip().lower() or clean_slug,
            name=(clean_html_text(movie_data.get('name') or clean_slug) or clean_slug)[:200],
            origin_name=clean_html_text(movie_data.get('origin_name') or movie_data.get('original_name') or '')[:250],
            external_id=str(movie_data.get('_id') or '').strip()[:255],
            description=clean_html_text(movie_data.get('content') or movie_data.get('description') or ''),
            genres=extract_csv_text(movie_data.get('category') or movie_data.get('genres'), '')[:200],
            country=extract_csv_text(movie_data.get('country'), 'Âu Mỹ')[:100],
            director=extract_csv_text(movie_data.get('director'), 'Đang cập nhật')[:200],
            year=safe_int(movie_data.get('year'), 0),
            movie_type=str(movie_data.get('type') or 'series').strip().lower(),
            status=status_val,
            poster_url=canonical_poster,
            thumb_url=canonical_thumb,
            backdrop_url=backdrop_url,
            trailer_url=sanitize_media_url(movie_data.get('trailer_url') or '', max_len=500),
            quality=(_nfc_str(movie_data.get('quality')) or 'FHD')[:50],
            lang=(_nfc_str(movie_data.get('lang')) or 'Vietsub')[:50],
            episode_current=_nfc_str(movie_data.get('episode_current') or '')[:100],
            episode_total=_nfc_str(movie_data.get('episode_total') or '')[:100],
            time_minutes=time_minutes,
            tmdb_id=tmdb_id,
            imdb_id=imdb_id,
            is_chieurap=bool(movie_data.get('chieurap')),
            source_modified_at=parse_modified_datetime(movie_data.get('modified')),
            image_orientation=orientation,
            raw_payload=movie_data,
        )

        node_allowed_hosts = tuple(build_node_allowed_hosts(node, extra_hosts=('ophim1.com', 'img.ophim.live')))
        episodes: list[NormalizedEpisode] = []
        for grp_idx, grp in enumerate(episodes_raw, start=1):
            if not isinstance(grp, dict):
                continue
            raw_srv_name = _nfc_str(grp.get('server_name')) or f"Vietsub #{grp_idx}"
            audio_type, _ = normalize_audio_type(raw_srv_name)
            s_data = grp.get('server_data') or []
            if not isinstance(s_data, list):
                continue
            for ep_idx, item in enumerate(s_data, start=1):
                if not isinstance(item, dict):
                    continue
                m3u8, embed = normalize_episode_stream_urls(
                    item.get('link_m3u8') or item.get('m3u8') or '',
                    item.get('link_embed') or item.get('embed') or '',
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
