"""
KKPhim / PhimAPI v3 Provider Adapter (`adapter_type = 'kkphim_v3'`).
Preserves 100% of existing KKPhim zero-missing-episode parsing, `phimimg.com` relative
`upload/` normalization, `standard` (2:3 poster_url, 16:9 thumb_url) image mapping, and `kkphim` HLS ad filter profile.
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

logger = logging.getLogger('core.providers.kkphim')


def _extract_tmdb_imdb(movie_data: dict[str, Any]) -> tuple[str, str]:
    tmdb_val = movie_data.get('tmdb')
    if isinstance(tmdb_val, dict):
        tmdb_id = str(tmdb_val.get('id') or '').strip()
    else:
        tmdb_id = str(movie_data.get('tmdb_id') or tmdb_val or '').strip()
    if tmdb_id in ('0', 'None', 'null'):
        tmdb_id = ''

    imdb_val = movie_data.get('imdb')
    if isinstance(imdb_val, dict):
        imdb_id = str(imdb_val.get('id') or '').strip()
    else:
        imdb_id = str(movie_data.get('imdb_id') or imdb_val or '').strip()
    if imdb_id in ('0', 'None', 'null'):
        imdb_id = ''
    return tmdb_id, imdb_id


def _normalize_status(raw_status: Any) -> str:
    s = str(raw_status or '').strip().lower()
    if s in ('ongoing', 'completed', 'upcoming'):
        return s
    if s in ('trailer', 'coming_soon'):
        return 'upcoming'
    return 'completed'


def _extract_time_minutes(raw_time: Any) -> int | None:
    s = str(raw_time or '').strip()
    if not s:
        return None
    m = re.search(r'(\d+)', s)
    if not m:
        return None
    try:
        return int(m.group(1))
    except (ValueError, TypeError):
        return None


class KKPhimV3Adapter(BaseProviderAdapter):
    adapter_type: str = 'kkphim_v3'
    display_name: str = 'KKPhim / PhimAPI v3'
    supports_crawl: bool = True
    default_image_orientation: str = 'standard'
    default_hls_filter_profile: str = 'kkphim'
    default_image_base_url: str = 'https://phimimg.com'
    default_base_url: str = 'https://phimapi.com'

    def build_recent_url(self, base_url: str, page: int, config: dict[str, Any] | None = None) -> str:
        base = (base_url or self.default_base_url).strip().rstrip('/')
        cfg = config or {}
        endpoint = str(cfg.get('recent_endpoint') or '/danh-sach/phim-moi-cap-nhat-v3?page={page}').strip()
        if endpoint.startswith(('http://', 'https://')):
            return safe_url_template(endpoint, page=max(1, int(page or 1)))
        return f"{base}/{endpoint.lstrip('/')}" if '{page}' not in endpoint else f"{base}/{safe_url_template(endpoint.lstrip('/'), page=max(1, int(page or 1)))}"

    def build_recent_v1_url(self, base_url: str, page: int) -> str:
        base = (base_url or self.default_base_url).strip().rstrip('/')
        return f"{base}/danh-sach/phim-moi-cap-nhat?page={max(1, int(page or 1))}"

    def build_detail_url(self, base_url: str, external_slug: str, config: dict[str, Any] | None = None) -> str:
        base = (base_url or self.default_base_url).strip().rstrip('/')
        cfg = config or {}
        endpoint = str(cfg.get('detail_endpoint') or '/phim/{slug}').strip()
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
        v3_url = self.build_recent_url(base_url, page, cfg)
        used_url = v3_url
        try:
            payload = self._fetch_json(v3_url, node, session=session)
        except ProviderError as exc:
            if not cfg.get('recent_endpoint'):
                v1_url = self.build_recent_v1_url(base_url, page)
                logger.warning("KKPhim v3 list failed on page %d (%s); falling back to v1.", page, exc)
                payload = self._fetch_json(v1_url, node, session=session)
                used_url = v1_url
            else:
                raise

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
            source_url=used_url,
            image_base_url=str(payload.get('pathImage') or self.default_image_base_url).strip().rstrip('/'),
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
        detail_url = self.build_detail_url(base_url, clean_slug, cfg)
        payload = self._fetch_json(detail_url, node, session=session)

        if payload.get('status') is False:
            msg = str(payload.get('msg') or f"KKPhim returned status=False for slug '{clean_slug}'")
            is_404 = any(tok in msg.lower() for tok in ('not found', 'không tìm thấy', '404'))
            raise ProviderError(msg, status_code=404 if is_404 else 0, not_found=is_404)

        movie_data = payload.get('movie')
        if not isinstance(movie_data, dict) or not movie_data:
            raise ProviderError(f"Missing or empty 'movie' object in payload for '{clean_slug}'")

        episodes_raw = payload.get('episodes') or []
        if not isinstance(episodes_raw, list):
            episodes_raw = []

        path_image = str(payload.get('pathImage') or '').strip().rstrip('/')
        poster_raw = movie_data.get('poster_url') or movie_data.get('thumb_url') or ''
        thumb_raw = movie_data.get('thumb_url') or movie_data.get('poster_url') or ''
        backdrop_raw = movie_data.get('backdrop_url') or ''

        poster_url = self.resolve_image_url(poster_raw, node, fallback_image_base=path_image)
        thumb_url = self.resolve_image_url(thumb_raw, node, fallback_image_base=path_image)
        backdrop_url = self.resolve_image_url(backdrop_raw, node, fallback_image_base=path_image)
        node_allowed_hosts = tuple(build_node_allowed_hosts(node, extra_hosts=('phimapi.com', 'phimimg.com', 'youtube.com', 'youtu.be')))
        raw_trailer = str(movie_data.get('trailer_url') or '').strip()
        if raw_trailer.lower().startswith('http://'):
            raw_trailer = 'https://' + raw_trailer[7:]
        trailer_url = sanitize_media_url(raw_trailer, max_len=500, allow_http_upgrade_hosts=node_allowed_hosts)
        tmdb_id, imdb_id = _extract_tmdb_imdb(movie_data)

        norm_movie = NormalizedMovie(
            external_slug=str(movie_data.get('slug') or clean_slug).strip().lower() or clean_slug,
            name=(clean_html_text(movie_data.get('name') or clean_slug) or clean_slug)[:200],
            origin_name=clean_html_text(movie_data.get('origin_name') or movie_data.get('original_name') or '')[:250],
            external_id=str(movie_data.get('_id') or '').strip()[:255],
            description=clean_html_text(movie_data.get('content') or movie_data.get('description') or ''),
            genres=extract_csv_text(movie_data.get('genres') or movie_data.get('category'), '')[:200],
            country=extract_csv_text(movie_data.get('country'), 'Âu Mỹ')[:100],
            director=extract_csv_text(movie_data.get('director'), 'Đang cập nhật')[:200],
            year=safe_int(movie_data.get('year'), 0),
            movie_type=str(movie_data.get('type') or 'series').strip().lower(),
            status=_normalize_status(movie_data.get('status')),
            poster_url=poster_url,
            thumb_url=thumb_url,
            backdrop_url=backdrop_url,
            trailer_url=trailer_url,
            quality=(_nfc_str(movie_data.get('quality')) or 'FHD')[:50],
            lang=(_nfc_str(movie_data.get('lang')) or 'Vietsub')[:50],
            episode_current=_nfc_str(movie_data.get('episode_current') or movie_data.get('current_episode') or '')[:100],
            episode_total=_nfc_str(movie_data.get('episode_total') or movie_data.get('total_episodes') or '')[:100],
            time_minutes=_extract_time_minutes(movie_data.get('time')),
            tmdb_id=tmdb_id,
            imdb_id=imdb_id,
            is_chieurap=bool(movie_data.get('chieurap')),
            source_modified_at=parse_modified_datetime(movie_data.get('modified')),
            image_orientation=self.get_image_orientation(node),
            raw_payload=movie_data,
        )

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
                    item.get('link_m3u8') or item.get('m3u8') or item.get('url') or '',
                    item.get('link_embed') or item.get('embed') or '',
                    node_allowed_hosts=node_allowed_hosts,
                    upgrade_http_m3u8=True,
                    upgrade_http_embed=True,
                )
                if not m3u8 and not embed:
                    continue
                ep_season = safe_int(item.get('season'), 1) or 1
                raw_ep_slug = str(item.get('slug') or '').strip()
                ep_name = (clean_html_text(item.get('name')) or f"Tập {ep_idx}")[:200]
                explicit_num = item.get('number')
                if explicit_num is not None and str(explicit_num).strip().isdigit():
                    ep_num = int(explicit_num)
                else:
                    ep_num = extract_episode_number(ep_name, raw_ep_slug, default=ep_idx)
                ep_slug = (raw_ep_slug or f"tap-{ep_num or 1}")[:100]
                raw_dur = item.get('duration')
                ep_dur = None
                if raw_dur is not None:
                    try:
                        ep_dur = float(raw_dur)
                    except (ValueError, TypeError):
                        ep_dur = None

                episodes.append(NormalizedEpisode(
                    name=ep_name,
                    slug=ep_slug,
                    number=ep_num,
                    season=ep_season,
                    audio_type=audio_type,
                    server_name=raw_srv_name,
                    m3u8_url=m3u8,
                    embed_url=embed,
                    duration=ep_dur,
                ))

        return norm_movie, episodes
