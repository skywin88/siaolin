"""Cloudflare R2 S3-compatible object storage service for hero banner trailer videos."""

import logging
import os
import re
import time
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import unquote, urlparse

try:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError
except ImportError:  # pragma: no cover - fallback when boto3 is absent
    boto3 = None
    Config = None
    BotoCoreError = Exception
    ClientError = Exception

logger = logging.getLogger(__name__)

_REQUIRED_R2_ENV_KEYS = (
    'R2_ACCOUNT_ID',
    'R2_ACCESS_KEY_ID',
    'R2_SECRET_ACCESS_KEY',
    'R2_BUCKET_NAME',
    'R2_PUBLIC_BASE_URL',
)

_HERO_VIDEO_CACHE_CONTROL = 'public, max-age=31536000, immutable'


def _clean_env(name: str) -> str:
    raw = str(os.environ.get(name, '') or '').strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        raw = raw[1:-1].strip()
    return raw


def _get_r2_config() -> Dict[str, str]:
    return {
        'account_id': _clean_env('R2_ACCOUNT_ID'),
        'access_key_id': _clean_env('R2_ACCESS_KEY_ID'),
        'secret_access_key': _clean_env('R2_SECRET_ACCESS_KEY'),
        'bucket_name': _clean_env('R2_BUCKET_NAME'),
        'public_base_url': _clean_env('R2_PUBLIC_BASE_URL').rstrip('/'),
    }


def is_r2_configured() -> bool:
    """Return True if boto3 is available and all required R2 environment variables are set."""
    if boto3 is None or Config is None:
        return False
    cfg = _get_r2_config()
    return all(bool(cfg[key]) for key in (
        'account_id',
        'access_key_id',
        'secret_access_key',
        'bucket_name',
        'public_base_url',
    ))


def _get_r2_client(cfg: Optional[Dict[str, str]] = None):
    if boto3 is None or Config is None:
        raise RuntimeError("boto3 is not installed in the current Python environment.")
    resolved = cfg or _get_r2_config()
    missing = [
        env_key
        for env_key, cfg_key in zip(
            _REQUIRED_R2_ENV_KEYS,
            ('account_id', 'access_key_id', 'secret_access_key', 'bucket_name', 'public_base_url'),
        )
        if not resolved.get(cfg_key)
    ]
    if missing:
        raise RuntimeError(
            f"Cloudflare R2 is not configured. Missing environment variables: {', '.join(missing)}"
        )

    endpoint_url = f"https://{resolved['account_id']}.r2.cloudflarestorage.com"
    return boto3.client(
        's3',
        endpoint_url=endpoint_url,
        aws_access_key_id=resolved['access_key_id'],
        aws_secret_access_key=resolved['secret_access_key'],
        region_name='auto',
        config=Config(signature_version='s3v4'),
    )


def _extract_r2_key(
    r2_key_or_url: str,
    public_base_url: str = '',
    bucket_name: str = '',
) -> Optional[str]:
    if not isinstance(r2_key_or_url, str):
        return None
    raw = r2_key_or_url.strip()
    if not raw:
        return None

    parsed = urlparse(raw)
    if parsed.scheme in ('http', 'https'):
        url_host = (parsed.netloc or '').lower()
        url_path = parsed.path or ''

        if public_base_url:
            base_parsed = urlparse(public_base_url)
            base_host = (base_parsed.netloc or '').lower()
            base_path = (base_parsed.path or '').rstrip('/')
            if base_host and url_host == base_host:
                if base_path and url_path.startswith(base_path + '/'):
                    rel_path = url_path[len(base_path) + 1:]
                elif base_path and url_path == base_path:
                    return None
                else:
                    rel_path = url_path.lstrip('/')
                cleaned = unquote(rel_path).lstrip('/')
                return cleaned or None

        if url_host.endswith('.r2.dev'):
            cleaned = unquote(url_path).lstrip('/')
            return cleaned or None

        if url_host.endswith('.r2.cloudflarestorage.com'):
            cleaned = unquote(url_path).lstrip('/')
            if bucket_name and cleaned.startswith(f"{bucket_name}/"):
                cleaned = cleaned[len(bucket_name) + 1:]
            return cleaned or None

        return None

    if parsed.scheme:
        return None

    cleaned = raw.lstrip('/')
    return cleaned or None


def upload_file(local_path: str, r2_key: str, content_type: str = 'video/mp4') -> str:
    """
    Upload a local file to Cloudflare R2 and return its public CDN/R2 URL.
    """
    cfg = _get_r2_config()
    client = _get_r2_client(cfg)

    file_path = Path(local_path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Local file not found for R2 upload: {local_path}")

    clean_key = (r2_key or '').strip().lstrip('/')
    if not clean_key:
        raise ValueError("r2_key must be a non-empty object key.")

    resolved_content_type = (content_type or 'video/mp4').strip() or 'video/mp4'
    client.upload_file(
        str(file_path),
        cfg['bucket_name'],
        clean_key,
        ExtraArgs={
            'ContentType': resolved_content_type,
            'CacheControl': _HERO_VIDEO_CACHE_CONTROL,
        },
    )
    return f"{cfg['public_base_url'].rstrip('/')}/{clean_key}"


def delete_file(r2_key_or_url: str) -> bool:
    """
    Delete an object from Cloudflare R2 given either a full public URL or an R2 object key.
    Returns True if delete_object succeeded, False if skipped or failed.
    """
    if not is_r2_configured():
        logger.debug("Skipping R2 delete_file because Cloudflare R2 is not configured.")
        return False

    cfg = _get_r2_config()
    key = _extract_r2_key(
        r2_key_or_url,
        public_base_url=cfg['public_base_url'],
        bucket_name=cfg['bucket_name'],
    )
    if not key:
        logger.debug("Skipping R2 delete_file because no valid R2 key could be extracted from '%s'.", r2_key_or_url)
        return False

    try:
        client = _get_r2_client(cfg)
        client.delete_object(Bucket=cfg['bucket_name'], Key=key)
        return True
    except (ClientError, BotoCoreError, Exception) as exc:
        logger.error("Failed to delete object '%s' from Cloudflare R2: %s", key, exc, exc_info=True)
        return False


def _sanitize_key_segment(value: str, fallback: str) -> str:
    cleaned = re.sub(r'[^a-zA-Z0-9._-]+', '-', (value or '').strip()).strip('.-')
    return cleaned or fallback


def build_hero_video_keys(movie_slug: str, video_id: str) -> Tuple[str, str]:
    """
    Build deterministic timestamped R2 object keys for mobile and desktop hero trailer MP4s.
    Returns (mobile_key, desktop_key).
    """
    safe_slug = _sanitize_key_segment(movie_slug, 'movie')
    safe_video_id = _sanitize_key_segment(video_id, 'video')
    timestamp = int(time.time())
    mobile_key = f"hero-trailers/{safe_slug}/{safe_video_id}_{timestamp}_mobile.mp4"
    desktop_key = f"hero-trailers/{safe_slug}/{safe_video_id}_{timestamp}_desktop.mp4"
    return mobile_key, desktop_key
