"""
ServerResolverService: Single Source of Truth (SSOT) stream resolver for ServerNodes.
Supports direct HLS/MP4, embed iframes, and 3rd-party external API resolution
with robust SSRF prevention, circuit breaker, and 30-minute Redis caching.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import quote, urlparse

from django.core.cache import cache
from core.cache_keys import get_server_nodes_version
from core.models.crawler import ServerNode
from core.services.security import ssrf_safe_fetch

logger = logging.getLogger('core.server_resolver')

CACHE_TTL_STREAM_RESOLVE = 1800  # 30 minutes
CACHE_TTL_STREAM_MISS = 60  # 60 seconds for empty HTTP 200 misses
CIRCUIT_BREAKER_FAIL_THRESHOLD = 3
CIRCUIT_BREAKER_COOLDOWN_SECONDS = 120  # 2 minutes open window

_JSON_PATH_TOKEN_RE = re.compile(r'[^.\[\]]+|\[\s*(-?\d+)\s*\]')
_DIRECT_VIDEO_EXTS = ('.mp4', '.webm', '.mov', '.m4v')


class SafeDict(dict):
    """Formatting dictionary that returns empty string for missing template keys."""

    def __missing__(self, key: str) -> str:
        return ''


def _safe_format_template(template: str, variables: dict[str, Any]) -> str:
    """Safely format URL templates like '{slug}', '{ep}', '{season}', '{audio_type}' without KeyError/ValueError."""
    raw = str(template or '').strip()
    if not raw:
        return ''
    safe_vars = SafeDict({k: '' if v is None else str(v) for k, v in (variables or {}).items()})
    try:
        return raw.format_map(safe_vars)
    except (ValueError, KeyError, IndexError):
        out = raw
        for k, v in safe_vars.items():
            out = out.replace('{' + k + '}', v)
        return out


def _is_direct_video_url(url: str) -> bool:
    clean = str(url or '').strip().split('?', 1)[0].split('#', 1)[0].lower()
    return clean.endswith(_DIRECT_VIDEO_EXTS)


def _extract_json_path(data: Any, path: str) -> Any:
    """
    Safely traverse nested dicts & lists using dot and/or bracket notation:
    - 'data.stream.m3u8'
    - 'episodes[0].server_data[0].link_m3u8'
    - 'episodes.0.server_data.0.link_m3u8'
    Returns '' when path cannot be resolved.
    """
    if data is None or not path:
        return ''
    if isinstance(data, dict) and path in data:
        return data[path]

    tokens = _JSON_PATH_TOKEN_RE.findall(str(path).strip())
    if not tokens:
        return ''

    # Re-parse preserving both key names and bracket indices in order
    cur = data
    for m in _JSON_PATH_TOKEN_RE.finditer(str(path).strip()):
        bracket_idx = m.group(1)
        if bracket_idx is not None:
            if not isinstance(cur, (list, tuple)):
                return ''
            idx = int(bracket_idx)
            if idx < -len(cur) or idx >= len(cur):
                return ''
            cur = cur[idx]
        else:
            part = m.group(0)
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, (list, tuple)) and (part.isdigit() or (part.startswith('-') and part[1:].isdigit())):
                idx = int(part)
                if idx < -len(cur) or idx >= len(cur):
                    return ''
                cur = cur[idx]
            else:
                return ''
    return '' if cur is None else cur


def _extract_stream_field(data: Any, field_name: str) -> Any:
    """Safely traverse dict or list to extract a field like 'episodes[0].server_data[0].link_m3u8' or 'm3u8_url'."""
    if not isinstance(data, (dict, list)):
        return ''
    if field_name:
        extracted = _extract_json_path(data, field_name)
        if extracted != '' and extracted is not None:
            return extracted
    if not isinstance(data, dict):
        return ''
    # Common automatic fallback fields for film APIs
    fn_lower = str(field_name or '').lower()
    for candidate in ('m3u8', 'm3u8_url', 'link_m3u8', 'stream_url', 'play_url', 'hls', 'mp4', 'mp4_url', 'embed', 'embed_url', 'link_embed'):
        if candidate in data and isinstance(data[candidate], str) and data[candidate].strip():
            if any(k in fn_lower for k in ('m3u8', 'stream', 'hls')) and any(k in candidate for k in ('m3u8', 'hls', 'stream', 'play')):
                return data[candidate]
            if any(k in fn_lower for k in ('mp4', 'video')) and any(k in candidate for k in ('mp4', 'video', 'play')):
                return data[candidate]
            if any(k in fn_lower for k in ('embed', 'iframe')) and any(k in candidate for k in ('embed', 'iframe')):
                return data[candidate]
    return ''


class ServerResolverService:
    """Service to resolve streaming playback URLs according to ServerNode configuration."""

    @classmethod
    def resolve_stream(
        cls,
        server_node: ServerNode,
        movie_slug: str,
        episode_num: int | str = 1,
        context: dict | None = None,
    ) -> dict[str, Any]:
        """
        Resolve playback stream for a given ServerNode and episode.
        Returns a standardized playback dictionary.
        """
        ctx = context or {}
        clean_slug = str(movie_slug or '').strip()
        try:
            clean_ep = int(episode_num)
        except (ValueError, TypeError):
            clean_ep = 1
        try:
            clean_season = int(ctx.get('season', 1) or 1)
        except (ValueError, TypeError):
            clean_season = 1
        clean_audio = str(ctx.get('audio_type') or ctx.get('audio') or '').strip()

        tpl_vars = {
            'slug': clean_slug,
            'ep': clean_ep,
            'episode': clean_ep,
            'season': clean_season,
            'audio_type': clean_audio,
            'audio': clean_audio,
        }

        node_id = str(server_node._id)
        server_type = str(server_node.server_type or 'direct_hls').strip().lower()
        badge = server_node.display_badge or 'HLS'
        priority = server_node.priority if server_node.priority is not None else 1

        # 1. Direct HLS: immediate playback URL formatting
        if server_type in ('direct_hls', 'hls_cdn', 'gdrive_proxy'):
            m3u8 = str(ctx.get('raw_m3u8') or ctx.get('m3u8_url') or '').strip()
            if not m3u8 and server_node.base_url:
                base = server_node.base_url.strip()
                if any(tok in base for tok in ('{slug}', '{ep}', '{episode}', '{season}', '{audio_type}', '{audio}')):
                    m3u8 = _safe_format_template(base, tpl_vars)
                else:
                    m3u8 = f"{base.rstrip('/')}/{clean_slug}/ep-{clean_ep}.m3u8"
            is_mp4 = _is_direct_video_url(m3u8)
            return {
                'success': bool(m3u8),
                'server_id': node_id,
                'server_name': server_node.name,
                'server_type': 'direct_mp4' if is_mp4 else 'direct_hls',
                'stream_type': 'mp4' if is_mp4 else 'hls',
                'display_badge': badge or ('MP4' if is_mp4 else 'HLS'),
                'priority': priority,
                'playback_url': m3u8,
                'm3u8_url': '' if is_mp4 else m3u8,
                'mp4_url': m3u8 if is_mp4 else '',
                'embed_url': ctx.get('embed_url', ''),
                'backup_streams': [],
                'cached': False,
                'requires_resolve': False,
            }

        # 1b. Direct MP4: NEVER disguise as m3u8
        if server_type in ('direct_mp4', 'storage_direct'):
            mp4_url = str(ctx.get('raw_mp4') or ctx.get('mp4_url') or ctx.get('url') or ctx.get('playback_url') or '').strip()
            if not mp4_url and server_node.base_url:
                base = server_node.base_url.strip()
                if any(tok in base for tok in ('{slug}', '{ep}', '{episode}', '{season}', '{audio_type}', '{audio}')):
                    mp4_url = _safe_format_template(base, tpl_vars)
                else:
                    mp4_url = f"{base.rstrip('/')}/{clean_slug}/ep-{clean_ep}.mp4"
            return {
                'success': bool(mp4_url),
                'server_id': node_id,
                'server_name': server_node.name,
                'server_type': 'direct_mp4',
                'stream_type': 'mp4',
                'display_badge': badge or 'MP4',
                'priority': priority,
                'playback_url': mp4_url,
                'm3u8_url': '',
                'mp4_url': mp4_url,
                'embed_url': ctx.get('embed_url', ''),
                'backup_streams': [],
                'cached': False,
                'requires_resolve': False,
            }

        # 2. Embed Iframe: direct iframe URL formatting
        if server_type in ('embed_iframe', 'embed_provider'):
            embed = str(ctx.get('embed_url') or ctx.get('raw_embed') or '').strip()
            if not embed and server_node.base_url:
                base = server_node.base_url.strip()
                if any(tok in base for tok in ('{slug}', '{ep}', '{episode}', '{season}', '{audio_type}', '{audio}')):
                    embed = _safe_format_template(base, tpl_vars)
                else:
                    embed = f"{base.rstrip('/')}/embed/{clean_slug}?ep={clean_ep}"
            return {
                'success': bool(embed),
                'server_id': node_id,
                'server_name': server_node.name,
                'server_type': 'embed_iframe',
                'stream_type': 'embed',
                'display_badge': badge or 'Embed',
                'priority': priority,
                'playback_url': embed,
                'm3u8_url': '',
                'mp4_url': '',
                'embed_url': embed,
                'backup_streams': [],
                'cached': False,
                'requires_resolve': False,
            }

        # 3. External API: SSRF protection, Circuit Breaker, 30-min hit cache / 60s miss cache
        if server_type == 'external_api':
            sn_ver = get_server_nodes_version()
            cache_key = f"stream_res:v{sn_ver}:{node_id}:{clean_slug}:s{clean_season}:e{clean_ep}:{clean_audio}"
            cached_res = cache.get(cache_key)
            if isinstance(cached_res, dict) and 'success' in cached_res:
                res = dict(cached_res)
                res['cached'] = True
                return res

            cb_fail_key = f"circuit_breaker:fail:{node_id}"
            cb_open_key = f"circuit_breaker:open:{node_id}"

            # Check if Circuit Breaker is active
            if cache.get(cb_open_key):
                logger.warning("Circuit breaker OPEN for ServerNode %s (%s). Skipping external API.", node_id, server_node.name)
                return {
                    'success': False,
                    'error': 'Circuit breaker OPEN: Máy chủ nguồn tạm thời gián đoạn, đang dùng server dự phòng.',
                    'circuit_broken': True,
                    'server_id': node_id,
                    'server_name': server_node.name,
                    'server_type': 'external_api',
                    'stream_type': 'resolve',
                    'display_badge': 'Dự Phòng',
                    'priority': priority,
                    'playback_url': '',
                    'm3u8_url': '',
                    'mp4_url': '',
                    'embed_url': '',
                    'backup_streams': [],
                    'cached': False,
                    'requires_resolve': True,
                }

            cfg = server_node.config_json or {}
            endpoint = str(cfg.get('endpoint') or cfg.get('api_endpoint_template') or server_node.base_url or '').strip()
            if not endpoint:
                return {
                    'success': False,
                    'error': 'Missing endpoint configuration in external_api ServerNode.',
                    'server_id': node_id,
                    'server_name': server_node.name,
                    'server_type': 'external_api',
                    'stream_type': 'resolve',
                    'display_badge': badge,
                    'priority': priority,
                    'playback_url': '',
                    'm3u8_url': '',
                    'mp4_url': '',
                    'embed_url': '',
                    'backup_streams': [],
                    'cached': False,
                    'requires_resolve': True,
                }

            # Safe URL template formatting
            if any(tok in endpoint for tok in ('{slug}', '{ep}', '{episode}', '{season}', '{audio_type}', '{audio}')):
                formatted_url = _safe_format_template(
                    endpoint,
                    {
                        'slug': quote(clean_slug, safe=''),
                        'ep': clean_ep,
                        'episode': clean_ep,
                        'season': clean_season,
                        'audio_type': quote(clean_audio, safe=''),
                        'audio': quote(clean_audio, safe=''),
                    },
                )
            else:
                slug_param = cfg.get('slug_param', 'slug')
                ep_param = cfg.get('episode_param', 'ep')
                delimiter = '&' if '?' in endpoint else '?'
                formatted_url = f"{endpoint}{delimiter}{slug_param}={quote(clean_slug, safe='')}&{ep_param}={clean_ep}"
                if clean_season > 1:
                    formatted_url += f"&season={clean_season}"
                if clean_audio:
                    formatted_url += f"&audio_type={quote(clean_audio, safe='')}"

            headers = dict(cfg.get('headers') or {}) if isinstance(cfg.get('headers'), dict) else {}
            headers.setdefault('User-Agent', 'MeoPhim-StreamResolver/2.0')

            try:
                # SSRF safe fetch with DNS IP pinning and loopback/private subnet blocking
                response = ssrf_safe_fetch(formatted_url, headers=headers, timeout=(1.5, 3.0))
                if response.status_code == 200:
                    data = response.json()
                    m3u8_raw = _extract_stream_field(data, cfg.get('m3u8_field', 'm3u8_url'))
                    mp4_raw = _extract_stream_field(data, cfg.get('mp4_field', 'mp4_url'))
                    embed_raw = _extract_stream_field(data, cfg.get('embed_field', 'embed_url'))
                    backups_raw = _extract_stream_field(data, cfg.get('backups_field', 'backup_streams'))
                    if isinstance(backups_raw, list):
                        backups = [str(b).strip() for b in backups_raw if b]
                    elif isinstance(backups_raw, str) and backups_raw.strip():
                        backups = [backups_raw.strip()]
                    else:
                        backups = []

                    clean_m3u8 = str(m3u8_raw or '').strip() if isinstance(m3u8_raw, str) else ''
                    clean_mp4 = str(mp4_raw or '').strip() if isinstance(mp4_raw, str) else ''
                    clean_embed = str(embed_raw or '').strip() if isinstance(embed_raw, str) else ''

                    if clean_m3u8 and _is_direct_video_url(clean_m3u8):
                        if not clean_mp4:
                            clean_mp4 = clean_m3u8
                        clean_m3u8 = ''

                    # Reset circuit breaker failures on reachable HTTP 200
                    cache.delete(cb_fail_key)
                    if server_node.status == 'degraded':
                        ServerNode.objects.filter(_id=server_node._id).update(status='online')
                        server_node.status = 'online'

                    # NEVER cache an empty HTTP 200 (no playable URL) as success=True for 30 minutes
                    if not clean_m3u8 and not clean_mp4 and not clean_embed:
                        miss_result = {
                            'success': False,
                            'error': 'External API returned HTTP 200 without a playable stream URL.',
                            'server_id': node_id,
                            'server_name': server_node.name,
                            'server_type': 'external_api',
                            'stream_type': 'resolve',
                            'display_badge': badge or 'VIP',
                            'priority': priority,
                            'playback_url': '',
                            'm3u8_url': '',
                            'mp4_url': '',
                            'embed_url': '',
                            'backup_streams': backups,
                            'cached': False,
                            'requires_resolve': True,
                        }
                        cache.set(cache_key, miss_result, timeout=CACHE_TTL_STREAM_MISS)
                        return miss_result

                    if clean_m3u8:
                        resolved_stream_type = 'hls'
                        resolved_playback = clean_m3u8
                    elif clean_mp4:
                        resolved_stream_type = 'mp4'
                        resolved_playback = clean_mp4
                    else:
                        resolved_stream_type = 'embed'
                        resolved_playback = clean_embed

                    result = {
                        'success': True,
                        'server_id': node_id,
                        'server_name': server_node.name,
                        'server_type': 'external_api',
                        'stream_type': resolved_stream_type,
                        'display_badge': badge or 'VIP',
                        'priority': priority,
                        'playback_url': resolved_playback,
                        'm3u8_url': clean_m3u8,
                        'mp4_url': clean_mp4,
                        'embed_url': clean_embed,
                        'backup_streams': backups,
                        'cached': False,
                        'requires_resolve': False,
                    }
                    cache.set(cache_key, result, timeout=CACHE_TTL_STREAM_RESOLVE)
                    return result
                else:
                    raise ValueError(f"External API returned HTTP {response.status_code}")

            except Exception as exc:
                logger.error("Failed resolving stream from node %s (%s): %s", node_id, formatted_url, exc)
                # Increment failure count with TTL safety
                try:
                    fails = cache.incr(cb_fail_key)
                    if fails is None:
                        fails = int(cache.get(cb_fail_key) or 0) + 1
                        cache.set(cb_fail_key, fails, timeout=120)
                except Exception:
                    fails = int(cache.get(cb_fail_key) or 0) + 1
                    cache.set(cb_fail_key, fails, timeout=120)
                else:
                    if fails == 1:
                        try:
                            cache.expire(cb_fail_key, 120)
                        except Exception:
                            pass

                fails = fails or 0
                if fails >= CIRCUIT_BREAKER_FAIL_THRESHOLD:
                    cache.set(cb_open_key, '1', timeout=CIRCUIT_BREAKER_COOLDOWN_SECONDS)
                    if server_node.status != 'degraded':
                        ServerNode.objects.filter(_id=server_node._id).update(status='degraded')
                        server_node.status = 'degraded'
                    logger.warning(
                        "Circuit breaker TRIP: node %s exceeded %d consecutive failures. Cooldown: %ds",
                        node_id, CIRCUIT_BREAKER_FAIL_THRESHOLD, CIRCUIT_BREAKER_COOLDOWN_SECONDS
                    )

                return {
                    'success': False,
                    'error': f"Resolution error: {str(exc)}",
                    'server_id': node_id,
                    'server_name': server_node.name,
                    'server_type': 'external_api',
                    'stream_type': 'resolve',
                    'display_badge': badge,
                    'priority': priority,
                    'playback_url': '',
                    'm3u8_url': '',
                    'mp4_url': '',
                    'embed_url': '',
                    'backup_streams': [],
                    'cached': False,
                    'requires_resolve': True,
                }

        # Fallback for unexpected server_type
        fallback_m3u8 = str(ctx.get('raw_m3u8', '') or '').strip()
        fallback_embed = str(ctx.get('embed_url', '') or '').strip()
        fallback_playback = fallback_m3u8 or fallback_embed
        return {
            'success': bool(fallback_playback),
            'server_id': node_id,
            'server_name': server_node.name,
            'server_type': server_type,
            'stream_type': 'hls' if fallback_m3u8 else ('embed' if fallback_embed else 'hls'),
            'display_badge': badge,
            'priority': priority,
            'playback_url': fallback_playback,
            'm3u8_url': fallback_m3u8,
            'mp4_url': '',
            'embed_url': fallback_embed,
            'backup_streams': [],
            'cached': False,
            'requires_resolve': False,
        }
