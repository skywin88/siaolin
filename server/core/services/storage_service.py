import logging
import mimetypes
import os
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import unquote, urlparse

from django.conf import settings

try:
    import boto3
    from botocore.client import Config
except ImportError:
    boto3 = None
    Config = None

logger = logging.getLogger('core.storage')

_PLACEHOLDER_MARKERS = (
    '<account_id>',
    'pub-xxxxxx.r2.dev',
    'cdn.yourdomain.com',
)


def _clean_config_val(raw: object) -> str:
    val = str(raw or '').strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        val = val[1:-1].strip()
    return val


def _is_placeholder(val: str) -> bool:
    if not val:
        return True
    low = val.lower()
    return any(marker in low for marker in _PLACEHOLDER_MARKERS)


def _first_valid(*candidates: object, allow_placeholder: bool = False) -> str:
    for cand in candidates:
        cleaned = _clean_config_val(cand)
        if not cleaned:
            continue
        if not allow_placeholder and _is_placeholder(cleaned):
            continue
        return cleaned
    return ''


def resolve_r2_s3_config() -> Dict[str, str]:
    """
    Single Source of Truth for Cloudflare R2 / S3 storage configuration.
    Reads R2_* settings/env FIRST, then falls back seamlessly to S3_* / CDN_PUBLIC_DOMAIN.
    """
    # R2_* overrides in Django settings take priority if explicitly defined (e.g., override_settings),
    # followed by os.environ R2_*, then os.environ S3_*, then Django settings S3_*.
    r2_endpoint = _first_valid(
        getattr(settings, 'R2_ENDPOINT_URL', ''),
        os.environ.get('R2_ENDPOINT_URL', ''),
    )
    r2_account_id = _first_valid(
        getattr(settings, 'R2_ACCOUNT_ID', ''),
        os.environ.get('R2_ACCOUNT_ID', ''),
    )
    if not r2_endpoint and r2_account_id:
        r2_endpoint = f"https://{r2_account_id}.r2.cloudflarestorage.com"

    s3_endpoint = _first_valid(
        os.environ.get('S3_ENDPOINT_URL', ''),
        getattr(settings, 'S3_ENDPOINT_URL', ''),
    )
    endpoint_url = (r2_endpoint or s3_endpoint).rstrip('/')

    access_key_id = _first_valid(
        getattr(settings, 'R2_ACCESS_KEY_ID', ''),
        os.environ.get('R2_ACCESS_KEY_ID', ''),
        os.environ.get('S3_ACCESS_KEY_ID', ''),
        getattr(settings, 'S3_ACCESS_KEY_ID', ''),
    )
    secret_access_key = _first_valid(
        getattr(settings, 'R2_SECRET_ACCESS_KEY', ''),
        os.environ.get('R2_SECRET_ACCESS_KEY', ''),
        os.environ.get('S3_SECRET_ACCESS_KEY', ''),
        getattr(settings, 'S3_SECRET_ACCESS_KEY', ''),
    )
    bucket_name = _first_valid(
        getattr(settings, 'R2_BUCKET_NAME', ''),
        os.environ.get('R2_BUCKET_NAME', ''),
        os.environ.get('S3_BUCKET_NAME', ''),
        getattr(settings, 'S3_BUCKET_NAME', ''),
        'movie-hls-bucket',
        allow_placeholder=True,
    )
    public_base_url = _first_valid(
        getattr(settings, 'R2_PUBLIC_BASE_URL', ''),
        os.environ.get('R2_PUBLIC_BASE_URL', ''),
        os.environ.get('CDN_PUBLIC_DOMAIN', ''),
        getattr(settings, 'CDN_PUBLIC_DOMAIN', ''),
    ).rstrip('/')
    region_name = _first_valid(
        getattr(settings, 'R2_REGION_NAME', ''),
        os.environ.get('R2_REGION_NAME', ''),
        os.environ.get('S3_REGION_NAME', ''),
        getattr(settings, 'S3_REGION_NAME', ''),
        'auto',
        allow_placeholder=True,
    )

    return {
        'account_id': r2_account_id,
        'endpoint_url': endpoint_url,
        'access_key_id': access_key_id,
        'secret_access_key': secret_access_key,
        'bucket_name': bucket_name,
        'public_base_url': public_base_url,
        'region_name': region_name,
    }


class S3R2StorageService:
    def __init__(self):
        cfg = resolve_r2_s3_config()
        self.enabled = bool(getattr(settings, 'USE_S3_STORAGE', False))
        self.endpoint_url = cfg['endpoint_url']
        self.access_key_id = cfg['access_key_id']
        self.secret_access_key = cfg['secret_access_key']
        self.bucket = cfg['bucket_name'] or 'movie-hls-bucket'
        self.cdn_domain = cfg['public_base_url'].rstrip('/')
        self.public_base_url = self.cdn_domain
        self.region_name = cfg['region_name'] or 'auto'
        self.client = None

        if self.enabled and boto3 and Config and self.endpoint_url and self.access_key_id and self.secret_access_key:
            try:
                self.client = boto3.client(
                    's3',
                    endpoint_url=self.endpoint_url,
                    aws_access_key_id=self.access_key_id,
                    aws_secret_access_key=self.secret_access_key,
                    region_name=self.region_name,
                    config=Config(signature_version='s3v4'),
                )
            except Exception as exc:
                logger.warning("Failed to initialize S3/R2 boto3 client: %s", exc)
                self.client = None

    def generate_presigned_upload_url(self, object_key: str, content_type: str = 'video/mp4', expires_in: int = 3600) -> str:
        if not self.enabled or not self.client:
            return f"/api/streams/local-upload/?key={object_key}"
        return self.client.generate_presigned_url(
            ClientMethod='put_object',
            Params={'Bucket': self.bucket, 'Key': object_key, 'ContentType': content_type},
            ExpiresIn=expires_in,
        )

    def upload_file(
        self,
        local_path: str,
        object_key: str,
        content_type: Optional[str] = None,
        cache_control: str = 'public, max-age=31536000, immutable',
    ) -> Optional[str]:
        """Upload a single local file to R2/S3 and return its public URL, or None when disabled."""
        if not self.enabled or not self.client or not self.cdn_domain:
            return None
        file_path = Path(local_path)
        if not file_path.is_file():
            raise FileNotFoundError(f"Local file not found for R2/S3 upload: {local_path}")
        clean_key = str(object_key or '').strip().lstrip('/')
        if not clean_key or '..' in clean_key:
            raise ValueError("object_key must be a safe non-empty relative key.")

        resolved_ct = (
            content_type
            or mimetypes.guess_type(file_path.name)[0]
            or 'application/octet-stream'
        )
        self.client.upload_file(
            str(file_path),
            self.bucket,
            clean_key,
            ExtraArgs={'ContentType': resolved_ct, 'CacheControl': cache_control},
        )
        return f"{self.cdn_domain}/{clean_key}"

    def delete_file(self, object_key_or_url: str) -> bool:
        """Delete an object from R2/S3 by key or public URL."""
        if not self.enabled or not self.client or not object_key_or_url:
            return False
        raw = str(object_key_or_url).strip()
        key = ''
        parsed = urlparse(raw)
        if parsed.scheme in ('http', 'https'):
            if self.cdn_domain and raw.startswith(self.cdn_domain + '/'):
                key = unquote(raw[len(self.cdn_domain) + 1:].split('?', 1)[0]).lstrip('/')
        elif not parsed.scheme:
            key = raw.lstrip('/')
        if not key or '..' in key:
            return False
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
            return True
        except Exception as exc:
            logger.warning("Failed deleting R2/S3 object '%s': %s", key, exc)
            return False

    def upload_hls_directory(self, local_dir: str, remote_prefix: str) -> str:
        local_path = Path(local_dir)
        if not self.enabled or not self.client:
            hls_root = Path(getattr(settings, 'HLS_OUTPUT_ROOT', Path(settings.BASE_DIR) / 'static' / 'hls')).resolve()
            resolved_local = local_path.resolve()
            try:
                rel_path = resolved_local.relative_to(hls_root).as_posix().strip('/')
                return f"/static/hls/{rel_path}/master.m3u8"
            except ValueError:
                clean_prefix = remote_prefix.strip('/')
                if clean_prefix.startswith('movies/'):
                    clean_prefix = clean_prefix[len('movies/'):]
                return f"/static/hls/{clean_prefix}/master.m3u8"

        for root, _, files in os.walk(local_path):
            for fname in files:
                if fname.endswith('.key') or fname.endswith('.keyinfo'):
                    continue
                full_file_path = Path(root) / fname
                rel_path = full_file_path.relative_to(local_path).as_posix()
                s3_key = f"{remote_prefix.strip('/')}/{rel_path}"

                if fname.endswith('.m3u8'):
                    content_type = 'application/vnd.apple.mpegurl'
                    cache_control = 'public, max-age=60'
                elif fname.endswith('.ts'):
                    content_type = 'video/MP2T'
                    cache_control = 'public, max-age=31536000, immutable'
                else:
                    content_type = mimetypes.guess_type(fname)[0] or 'application/octet-stream'
                    cache_control = 'public, max-age=86400'

                self.client.upload_file(
                    str(full_file_path),
                    self.bucket,
                    s3_key,
                    ExtraArgs={'ContentType': content_type, 'CacheControl': cache_control}
                )
        return f"{self.cdn_domain}/{remote_prefix.strip('/')}/master.m3u8"
