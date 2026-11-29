"""
Config-Driven Generic JSON Provider Adapter (`adapter_type = 'generic_json'`).
Enables connecting ANY third-party movie JSON API purely via `ServerNode.provider_config`
using safe dot/bracket JSONPath extraction — zero Python code changes required.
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
    clean_html_text,
    extract_csv_text,
    parse_modified_datetime,
    safe_int,
    safe_url_template,
    sanitize_media_url,
)
from core.services.cdn_rewriter import normalize_audio_type
from core.services.crawler_service import _nfc_str, extract_episode_number, extract_m3u8_from_embed

logger = logging.getLogger('core.providers.generic_json')

_PATH_TOKEN_RE = re.compile(r'([^[.\]]+)|\[(-?\d+)\]')
_MAX_PATH_LEN = 256
_MAX_PATH_DEPTH = 20


def _extract_single_path(data: Any, path: str) -> tuple[bool, Any]:
    """
    Safely traverse a dict/list structure using dot & integer bracket notation:
    e.g. `data.items[0].slug`, `movie.poster_url`, `episodes[0].links[1].m3u8`.
    Never uses eval(), never accesses Python object attributes, blocks dunder keys.
    """
    clean = str(path or '').strip()
    if not clean or len(clean) > _MAX_PATH_LEN:
        return False, None
    if clean in ('.', '$'):
        return True, data

    if clean.startswith('$.'):
        clean = clean[2:]
    elif clean.startswith('$'):
        clean = clean[1:]

    tokens = _PATH_TOKEN_RE.findall(clean)
    if not tokens or len(tokens) > _MAX_PATH_DEPTH:
        return False, None

    current = data
    for key_tok, idx_tok in tokens:
        if key_tok:
            if key_tok.startswith('__') and key_tok.endswith('__'):
                return False, None
            if isinstance(current, dict) and key_tok in current:
                current = current[key_tok]
            else:
                return False, None
        elif idx_tok:
            if isinstance(current, list):
                try:
                    idx = int(idx_tok)
                    current = current[idx]
                except (ValueError, IndexError):
                    return False, None
            else:
                return False, None
        else:
            return False, None

    return True, current


def extract_json_path(data: Any, path_expr: str | None, default: Any = None) -> Any:
    """
    Extract value using safe dot/bracket JSONPath with optional `|` fallback alternatives,
    e.g. `'movie.poster_url|data.poster|poster'`.
    """
    if not path_expr:
        return default
    for candidate in str(path_expr).split('|'):
        cand = candidate.strip()
        if not cand:
            continue
        found, val = _extract_single_path(data, cand)
        if found and val is not None and val != '':
            return val
    return default


def _resolve_field_path(
    cfg: dict[str, Any],
    flat_key: str,
    map_keys: str | tuple[str, ...],
    default: str,
) -> str:
    """Resolve a JSONPath expression from flat `*_path` key, falling back to nested `field_map`, then default."""
    val = cfg.get(flat_key)
    if val is not None and str(val).strip():
        return str(val).strip()
    fmap = cfg.get('field_map')
    if isinstance(fmap, dict):
        keys = (map_keys,) if isinstance(map_keys, str) else map_keys
        for mk in keys:
            mval = fmap.get(mk)
            if mval is not None and str(mval).strip():
                return str(mval).strip()
    return default


class GenericJsonAdapter(BaseProviderAdapter):
    adapter_type: str = 'generic_json'
    display_name: str = 'Generic JSON API (Config-Driven)'
    supports_crawl: bool = True
    default_image_orientation: str = 'standard'
    default_hls_filter_profile: str = 'none'
    default_image_base_url: str = ''
    default_base_url: str = ''

    def build_recent_url(self, base_url: str, page: int, config: dict[str, Any] | None = None) -> str:
        base = (base_url or '').strip().rstrip('/')
        cfg = config or {}
        endpoint = str(cfg.get('recent_endpoint') or cfg.get('list_endpoint') or '/api/movies?page={page}').strip()
        p = max(1, int(page or 1))
        if endpoint.startswith(('http://', 'https://')):
            return safe_url_template(endpoint, page=p)
        if not base:
            raise ProviderError("GenericJsonAdapter requires ServerNode.base_url or absolute recent_endpoint.")
        return f"{base}/{safe_url_template(endpoint.lstrip('/'), page=p)}"

    def build_detail_url(self, base_url: str, external_slug: str, config: dict[str, Any] | None = None) -> str:
        base = (base_url or '').strip().rstrip('/')
        cfg = config or {}
        endpoint = str(cfg.get('detail_endpoint') or '/api/movies/{slug}').strip()
        if endpoint.startswith(('http://', 'https://')):
            return safe_url_template(endpoint, slug=external_slug, external_slug=external_slug)
        if not base:
            raise ProviderError("GenericJsonAdapter requires ServerNode.base_url or absolute detail_endpoint.")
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

        items_path = _resolve_field_path(cfg, 'items_path', ('items', 'items_path'), 'items|data.items|results')
        slug_path = _resolve_field_path(cfg, 'slug_path', ('slug', 'slug_path'), 'slug|id')
        name_path = _resolve_field_path(cfg, 'name_path', ('name', 'title', 'name_path'), 'name|title')
        origin_path = _resolve_field_path(
            cfg,
            'origin_name_path',
            ('origin_name', 'original_name', 'origin_name_path'),
            'origin_name|original_name|original_title',
        )
        year_path = _resolve_field_path(cfg, 'year_path', ('year', 'release_year', 'year_path'), 'year')
        ep_cur_path = _resolve_field_path(
            cfg,
            'episode_current_path',
            ('episode_current', 'episode_current_path'),
            'episode_current|current_episode',
        )
        ep_tot_path = _resolve_field_path(
            cfg,
            'episode_total_path',
            ('episode_total', 'episode_total_path'),
            'episode_total|total_episodes',
        )
        mod_path = _resolve_field_path(
            cfg,
            'modified_path',
            ('modified', 'updated_at', 'modified_path'),
            'modified.time|modified|updated_at',
        )
        ext_id_path = _resolve_field_path(
            cfg,
            'external_id_path',
            ('external_id', 'id', '_id', 'external_id_path'),
            '_id|id',
        )

        raw_items = extract_json_path(payload, items_path, default=[])
        if not isinstance(raw_items, list):
            raw_items = []

        total_pages_path = _resolve_field_path(
            cfg,
            'total_pages_path',
            ('total_pages', 'total_pages_path'),
            'pagination.totalPages|pagination.total_pages|paginate.total_page|meta.total_pages|total_pages|totalPages',
        )
        total_items_path = _resolve_field_path(
            cfg,
            'total_items_path',
            ('total_items', 'total_items_path'),
            'pagination.totalItems|pagination.total_items|paginate.total_items|meta.total|total_items|totalItems',
        )
        per_page_path = _resolve_field_path(
            cfg,
            'per_page_path',
            ('per_page', 'per_page_path'),
            'pagination.totalItemsPerPage|pagination.per_page|paginate.items_per_page|meta.per_page',
        )

        total_items = max(0, safe_int(extract_json_path(payload, total_items_path, 0), 0))
        per_page = max(0, safe_int(extract_json_path(payload, per_page_path, 0), 0))
        total_pages = safe_int(extract_json_path(payload, total_pages_path, 0), 0)
        if total_pages <= 0 and total_items > 0 and per_page > 0:
            total_pages = math.ceil(total_items / per_page)
        total_pages = max(1, total_pages)

        items: list[ProviderPageItem] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            slug = str(extract_json_path(entry, slug_path, '') or '').strip().lower()
            if not slug:
                continue
            items.append(ProviderPageItem(
                external_slug=slug,
                name=clean_html_text(extract_json_path(entry, name_path, '') or ''),
                origin_name=clean_html_text(extract_json_path(entry, origin_path, '') or ''),
                year=safe_int(extract_json_path(entry, year_path, 0), 0),
                episode_current=_nfc_str(extract_json_path(entry, ep_cur_path, '') or ''),
                episode_total=_nfc_str(extract_json_path(entry, ep_tot_path, '') or ''),
                source_modified_at=parse_modified_datetime(extract_json_path(entry, mod_path, None)),
                external_id=str(extract_json_path(entry, ext_id_path, '') or '').strip(),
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
            image_base_url=str(cfg.get('image_base_url') or getattr(node, 'image_base_url', '') or '').strip().rstrip('/'),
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

        movie_path = _resolve_field_path(cfg, 'movie_path', ('movie', 'movie_path'), 'movie|data.movie|data.item|data|.')
        movie_data = extract_json_path(payload, movie_path, default=None)
        if not isinstance(movie_data, dict) or not movie_data:
            raise ProviderError(f"GenericJsonAdapter could not extract movie object at '{movie_path}' for '{clean_slug}'")

        slug_path = _resolve_field_path(cfg, 'slug_path', ('slug', 'slug_path'), 'slug|id')
        name_path = _resolve_field_path(cfg, 'name_path', ('name', 'title', 'name_path'), 'name|title')
        origin_path = _resolve_field_path(
            cfg,
            'origin_name_path',
            ('origin_name', 'original_name', 'origin_name_path'),
            'origin_name|original_name|original_title',
        )
        desc_path = _resolve_field_path(
            cfg,
            'description_path',
            ('description', 'content', 'overview', 'description_path'),
            'description|content|overview',
        )
        poster_path = _resolve_field_path(cfg, 'poster_path', ('poster_url', 'poster', 'poster_path'), 'poster_url|poster')
        thumb_path = _resolve_field_path(
            cfg,
            'thumb_path',
            ('thumb_url', 'thumb', 'thumb_path'),
            'thumb_url|thumb|backdrop_url',
        )
        backdrop_path = _resolve_field_path(
            cfg,
            'backdrop_path',
            ('backdrop_url', 'backdrop', 'backdrop_path'),
            'backdrop_url|thumb_url|backdrop',
        )
        trailer_path = _resolve_field_path(cfg, 'trailer_path', ('trailer_url', 'trailer', 'trailer_path'), 'trailer_url|trailer')
        year_path = _resolve_field_path(cfg, 'year_path', ('year', 'release_year', 'year_path'), 'year')
        status_path = _resolve_field_path(cfg, 'status_path', ('status', 'status_path'), 'status')
        type_path = _resolve_field_path(cfg, 'type_path', ('type', 'movie_type', 'type_path'), 'type')
        genres_path = _resolve_field_path(cfg, 'genres_path', ('genres', 'category', 'genres_path'), 'genres|category')
        country_path = _resolve_field_path(cfg, 'country_path', ('country', 'country_path'), 'country')
        director_path = _resolve_field_path(cfg, 'director_path', ('director', 'director_path'), 'director')
        quality_path = _resolve_field_path(cfg, 'quality_path', ('quality', 'quality_path'), 'quality')
        lang_path = _resolve_field_path(cfg, 'lang_path', ('lang', 'language', 'lang_path'), 'lang|language')
        ep_cur_path = _resolve_field_path(
            cfg,
            'episode_current_path',
            ('episode_current', 'episode_current_path'),
            'episode_current|current_episode',
        )
        ep_tot_path = _resolve_field_path(
            cfg,
            'episode_total_path',
            ('episode_total', 'episode_total_path'),
            'episode_total|total_episodes',
        )
        mod_path = _resolve_field_path(
            cfg,
            'modified_path',
            ('modified', 'updated_at', 'modified_path'),
            'modified.time|modified|updated_at',
        )
        tmdb_path = _resolve_field_path(cfg, 'tmdb_id_path', ('tmdb_id', 'tmdb', 'tmdb_id_path'), 'tmdb.id|tmdb_id')
        imdb_path = _resolve_field_path(cfg, 'imdb_id_path', ('imdb_id', 'imdb', 'imdb_id_path'), 'imdb.id|imdb_id')
        ext_id_path = _resolve_field_path(
            cfg,
            'external_id_path',
            ('external_id', 'id', '_id', 'external_id_path'),
            '_id|id',
        )

        img_base = str(cfg.get('image_base_url') or '').strip().rstrip('/')
        poster_url = self.resolve_image_url(str(extract_json_path(movie_data, poster_path, '') or ''), node, fallback_image_base=img_base)
        thumb_url = self.resolve_image_url(str(extract_json_path(movie_data, thumb_path, '') or ''), node, fallback_image_base=img_base)
        backdrop_url = self.resolve_image_url(str(extract_json_path(movie_data, backdrop_path, '') or ''), node, fallback_image_base=img_base)

        raw_status = str(extract_json_path(movie_data, status_path, 'completed') or 'completed').strip().lower()
        status_val = raw_status if raw_status in ('ongoing', 'completed', 'upcoming') else (
            'upcoming' if raw_status in ('trailer', 'coming_soon') else 'completed'
        )
        tmdb_id = str(extract_json_path(movie_data, tmdb_path, '') or '').strip()
        if tmdb_id in ('0', 'None', 'null'):
            tmdb_id = ''
        imdb_id = str(extract_json_path(movie_data, imdb_path, '') or '').strip()
        if imdb_id in ('0', 'None', 'null'):
            imdb_id = ''

        resolved_slug = str(extract_json_path(movie_data, slug_path, clean_slug) or clean_slug).strip().lower() or clean_slug

        norm_movie = NormalizedMovie(
            external_slug=resolved_slug,
            name=(clean_html_text(extract_json_path(movie_data, name_path, clean_slug) or clean_slug) or clean_slug)[:200],
            origin_name=clean_html_text(extract_json_path(movie_data, origin_path, '') or '')[:250],
            external_id=str(extract_json_path(movie_data, ext_id_path, '') or '').strip()[:255],
            description=clean_html_text(extract_json_path(movie_data, desc_path, '') or ''),
            genres=extract_csv_text(extract_json_path(movie_data, genres_path, ''), '')[:200],
            country=extract_csv_text(extract_json_path(movie_data, country_path, 'Âu Mỹ'), 'Âu Mỹ')[:100],
            director=extract_csv_text(extract_json_path(movie_data, director_path, 'Đang cập nhật'), 'Đang cập nhật')[:200],
            year=safe_int(extract_json_path(movie_data, year_path, 0), 0),
            movie_type=str(extract_json_path(movie_data, type_path, 'series') or 'series').strip().lower(),
            status=status_val,
            poster_url=poster_url or thumb_url,
            thumb_url=thumb_url or poster_url,
            backdrop_url=backdrop_url or thumb_url or poster_url,
            trailer_url=sanitize_media_url(str(extract_json_path(movie_data, trailer_path, '') or ''), max_len=500),
            quality=(_nfc_str(extract_json_path(movie_data, quality_path, 'FHD') or 'FHD'))[:50],
            lang=(_nfc_str(extract_json_path(movie_data, lang_path, 'Vietsub') or 'Vietsub'))[:50],
            episode_current=_nfc_str(extract_json_path(movie_data, ep_cur_path, '') or '')[:100],
            episode_total=_nfc_str(extract_json_path(movie_data, ep_tot_path, '') or '')[:100],
            tmdb_id=tmdb_id,
            imdb_id=imdb_id,
            source_modified_at=parse_modified_datetime(extract_json_path(movie_data, mod_path, None)),
            image_orientation=self.get_image_orientation(node),
            raw_payload=movie_data,
        )

        # Episodes extraction: supports both root/movie path AND grouped or flat episode lists!
        episodes_path = _resolve_field_path(cfg, 'episodes_path', ('episodes', 'episodes_path'), 'episodes|data.episodes|movie.episodes')
        raw_eps = extract_json_path(payload, episodes_path, default=None)
        if raw_eps is None:
            raw_eps = extract_json_path(movie_data, episodes_path, default=[])
        if not isinstance(raw_eps, list):
            raw_eps = []

        ep_group_items_path = _resolve_field_path(
            cfg, 'ep_group_items_path', ('ep_group_items', 'server_data', 'ep_group_items_path'), 'server_data|items'
        )
        ep_name_path = _resolve_field_path(cfg, 'ep_name_path', ('ep_name', 'ep_name_path'), 'name|title')
        ep_slug_path = _resolve_field_path(cfg, 'ep_slug_path', ('ep_slug', 'ep_slug_path'), 'slug|id')
        ep_m3u8_path = _resolve_field_path(
            cfg, 'ep_m3u8_path', ('ep_m3u8', 'm3u8_url', 'm3u8', 'ep_m3u8_path'), 'm3u8|link_m3u8|hls|url'
        )
        ep_embed_path = _resolve_field_path(
            cfg, 'ep_embed_path', ('ep_embed', 'embed_url', 'embed', 'ep_embed_path'), 'embed|link_embed'
        )
        ep_audio_path = _resolve_field_path(
            cfg, 'ep_audio_path', ('ep_audio', 'audio_type', 'ep_audio_path'), 'server_name|audio_type|audio|lang'
        )
        ep_season_path = _resolve_field_path(cfg, 'ep_season_path', ('ep_season', 'season', 'ep_season_path'), 'season')
        ep_number_path = _resolve_field_path(cfg, 'ep_number_path', ('ep_number', 'number', 'ep_number_path'), 'number|ep')

        episodes: list[NormalizedEpisode] = []

        def _append_ep(item: dict[str, Any], ep_idx: int, group_audio_hint: str = '') -> None:
            m3u8 = sanitize_media_url(str(extract_json_path(item, ep_m3u8_path, '') or ''), max_len=1000)
            embed = sanitize_media_url(str(extract_json_path(item, ep_embed_path, '') or ''), max_len=1000)
            if not m3u8 and embed and '.m3u8' in embed.lower():
                extracted = extract_m3u8_from_embed(embed)
                if extracted:
                    m3u8 = sanitize_media_url(extracted, max_len=1000)
            if not m3u8 and not embed:
                return
            audio_hint = str(extract_json_path(item, ep_audio_path, '') or group_audio_hint or 'Vietsub')
            audio_type, _ = normalize_audio_type(audio_hint)
            ep_season = safe_int(extract_json_path(item, ep_season_path, 1), 1) or 1
            raw_ep_slug = str(extract_json_path(item, ep_slug_path, '') or '').strip()
            ep_name = (clean_html_text(extract_json_path(item, ep_name_path, '') or '') or f"Tập {ep_idx}")[:200]
            explicit_num = extract_json_path(item, ep_number_path, None)
            if explicit_num is not None and str(explicit_num).strip().isdigit():
                ep_num = int(explicit_num)
            else:
                ep_num = extract_episode_number(ep_name, raw_ep_slug, default=ep_idx)
            ep_slug = (raw_ep_slug or f"tap-{ep_num or 1}")[:100]
            episodes.append(NormalizedEpisode(
                name=ep_name,
                slug=ep_slug,
                number=ep_num,
                season=ep_season,
                audio_type=audio_type,
                server_name=_nfc_str(audio_hint) or audio_type,
                m3u8_url=m3u8,
                embed_url=embed,
            ))

        for idx, entry in enumerate(raw_eps, start=1):
            if not isinstance(entry, dict):
                continue
            nested = extract_json_path(entry, ep_group_items_path, default=None)
            if isinstance(nested, list):
                grp_audio = str(extract_json_path(entry, ep_audio_path, '') or f"Vietsub #{idx}")
                for ep_idx, sub in enumerate(nested, start=1):
                    if isinstance(sub, dict):
                        _append_ep(sub, ep_idx, group_audio_hint=grp_audio)
            else:
                _append_ep(entry, idx)

        return norm_movie, episodes
