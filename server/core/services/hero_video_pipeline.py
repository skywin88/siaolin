"""
MeoPhim Hero Video Processing Pipeline
======================================
Secure YouTube download (yt-dlp), letterbox crop detection (ffprobe/cropdetect),
unified master 720p HD H.264 MP4 encoding (+faststart), and Cloudflare R2
upload with local MEDIA_ROOT/hero_previews fallback.
"""

from __future__ import annotations

import concurrent.futures
import importlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.db import close_old_connections, transaction

from core.models import HeroBannerItem
from core.services.security import safe_delete_preview_file

try:
    import boto3
    from botocore.client import Config as BotoConfig
    from botocore.exceptions import BotoCoreError, ClientError
except ImportError:
    boto3 = None
    BotoConfig = None
    BotoCoreError = Exception
    ClientError = Exception

logger = logging.getLogger("core.hero_video_pipeline")

ALLOWED_YOUTUBE_DOMAINS = frozenset({
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
})
YOUTUBE_VIDEO_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")
CROPDETECT_LINE_RE = re.compile(r"\bcrop=(\d+):(\d+):(\d+):(\d+)\b")

YTDLP_FORMAT_SPEC = (
    "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]"
    "/best[height<=1080][ext=mp4]/best"
)
YTDLP_TIMEOUT_SEC = 120
FFPROBE_TIMEOUT_SEC = 30
CROPDETECT_TIMEOUT_SEC = 30
FFMPEG_ENCODE_TIMEOUT_SEC = 180

MIN_CROP_HEIGHT_RATIO = 0.72
MIN_CROP_WIDTH_RATIO = 0.85
DEFAULT_CLIP_START_SEC = 0.0
DEFAULT_CLIP_LENGTH_SEC = 35.0
MIN_OUTPUT_FILE_BYTES = 10 * 1024
HERO_PROTOCOL_WHITELIST = "file,https,tls,tcp,crypto"
MAX_SOURCE_DIMENSION = 4096


class HeroVideoPipelineError(RuntimeError):
    """Raised when any stage of the hero video pipeline fails."""


@dataclass(frozen=True)
class VideoMetadata:
    width: int
    height: int
    duration: float


@dataclass(frozen=True)
class CropRect:
    width: int
    height: int
    x: int
    y: int


def _get_binary(name: str, env_var: Optional[str] = None) -> str:
    if env_var:
        override = (os.environ.get(env_var) or "").strip()
        if override and Path(override).is_file():
            return override
    resolved = shutil.which(name)
    if not resolved:
        raise HeroVideoPipelineError(f"Required binary '{name}' is not installed or not in PATH.")
    return resolved


def _wrap_linux_nice(cmd: list[str]) -> list[str]:
    if sys.platform.startswith("linux"):
        nice_bin = shutil.which("nice")
        if nice_bin:
            return [nice_bin, "-n", "15", *cmd]
    return cmd


def _run_subprocess(cmd: list[str], *, timeout: int, step_name: str) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise HeroVideoPipelineError(f"{step_name} timed out after {timeout}s.") from exc
    except OSError as exc:
        raise HeroVideoPipelineError(f"Failed executing {step_name}: {exc}") from exc

    if proc.returncode != 0:
        stderr_tail = (proc.stderr or "").strip()[-800:]
        stdout_tail = (proc.stdout or "").strip()[-400:]
        detail = stderr_tail or stdout_tail or f"exit code {proc.returncode}"
        raise HeroVideoPipelineError(f"{step_name} failed (rc={proc.returncode}): {detail}")
    return proc


def extract_safe_youtube_id(url: str) -> str:
    """
    Strictly validate a YouTube URL against an explicit domain allowlist and
    return the 11-character videoId. Blocks non-http(s) schemes, credentials,
    non-standard ports, and SSRF/option-injection payloads.
    """
    if not url or not isinstance(url, str):
        raise ValueError("YouTube URL must be a non-empty string.")

    cleaned = url.strip()
    if not cleaned or cleaned.startswith("-") or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError("Invalid characters in YouTube URL.")

    try:
        parsed = urlparse(cleaned)
    except ValueError as exc:
        raise ValueError(f"Malformed YouTube URL: {exc}") from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Disallowed URL scheme '{scheme}'. Only http/https are permitted.")

    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Credentials in YouTube URL are not allowed.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid port in YouTube URL.") from exc
    if port is not None and port not in (80, 443):
        raise ValueError(f"Disallowed port {port} in YouTube URL.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if hostname not in ALLOWED_YOUTUBE_DOMAINS:
        raise ValueError(f"Domain '{hostname}' is not in the YouTube allowlist.")

    path_segments = [seg for seg in (parsed.path or "").split("/") if seg]
    candidate_id = ""

    if hostname == "youtu.be":
        if len(path_segments) != 1:
            raise ValueError("Invalid youtu.be URL path.")
        candidate_id = path_segments[0]
    else:
        if path_segments == ["watch"]:
            v_values = parse_qs(parsed.query, keep_blank_values=False).get("v") or []
            if len(v_values) != 1:
                raise ValueError("YouTube watch URL must contain a single 'v' parameter.")
            candidate_id = v_values[0].strip()
        elif len(path_segments) >= 2 and path_segments[0] in ("shorts", "embed", "live", "v"):
            candidate_id = path_segments[1].strip()
        else:
            raise ValueError("Unsupported YouTube URL format.")

    if not YOUTUBE_VIDEO_ID_RE.fullmatch(candidate_id):
        raise ValueError("Extracted YouTube video ID does not match 11-character format.")

    return candidate_id


def build_canonical_youtube_url(video_id: str) -> str:
    if not YOUTUBE_VIDEO_ID_RE.fullmatch(video_id or ""):
        raise ValueError("Invalid YouTube video ID.")
    return f"https://www.youtube.com/watch?v={video_id}"


def _download_youtube_source(canonical_url: str, work_dir: Path) -> Path:
    ytdlp_bin = _get_binary("yt-dlp", "YTDLP_BIN")
    output_template = str(work_dir / "source.%(ext)s")

    cmd = [
        ytdlp_bin,
        "-f", YTDLP_FORMAT_SPEC,
        "--max-filesize", "150M",
        "--no-playlist",
        "--socket-timeout", "15",
        "--retries", "2",
        "--no-exec",
        "--restrict-filenames",
        "--merge-output-format", "mp4",
        "-o", output_template,
    ]

    cookies_path = (
        os.environ.get("YTDLP_COOKIES_PATH")
        or getattr(settings, "YTDLP_COOKIES_PATH", "")
        or ""
    ).strip()
    if cookies_path:
        if cookies_path.startswith("-"):
            raise HeroVideoPipelineError("Invalid YTDLP_COOKIES_PATH value.")
        cookie_file = Path(cookies_path)
        if cookie_file.is_file():
            cmd.extend(["--cookies", str(cookie_file)])
        else:
            logger.warning("YTDLP_COOKIES_PATH is set but file does not exist: %s", cookies_path)

    cmd.extend(["--", canonical_url])
    _run_subprocess(cmd, timeout=YTDLP_TIMEOUT_SEC, step_name="yt-dlp download")

    preferred = work_dir / "source.mp4"
    if preferred.is_file() and preferred.stat().st_size > 1024:
        return preferred

    candidates = [
        p for p in work_dir.iterdir()
        if p.is_file()
        and not p.name.endswith((".part", ".ytdl", ".tmp"))
        and p.stat().st_size > 1024
    ]
    if not candidates:
        raise HeroVideoPipelineError("yt-dlp completed but no valid video file was produced.")

    candidates.sort(key=lambda p: p.stat().st_size, reverse=True)
    return candidates[0]


def _probe_video_metadata(source_path: Path) -> VideoMetadata:
    ffprobe_bin = _get_binary("ffprobe", "FFPROBE_BIN")
    cmd = [
        ffprobe_bin,
        "-protocol_whitelist", HERO_PROTOCOL_WHITELIST,
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,duration:format=duration",
        "-of", "json",
        str(source_path),
    ]
    proc = _run_subprocess(cmd, timeout=FFPROBE_TIMEOUT_SEC, step_name="ffprobe metadata")

    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise HeroVideoPipelineError(f"Failed parsing ffprobe JSON output: {exc}") from exc

    streams = payload.get("streams") or []
    if not streams:
        raise HeroVideoPipelineError("No video stream found in downloaded file.")

    v_stream = streams[0]
    try:
        width = int(v_stream.get("width") or 0)
        height = int(v_stream.get("height") or 0)
    except (TypeError, ValueError) as exc:
        raise HeroVideoPipelineError(f"Invalid video dimensions from ffprobe: {exc}") from exc

    if width <= 0 or height <= 0:
        raise HeroVideoPipelineError(f"Non-positive video dimensions: {width}x{height}.")
    if width > MAX_SOURCE_DIMENSION or height > MAX_SOURCE_DIMENSION:
        raise HeroVideoPipelineError(
            f"Source video resolution {width}x{height} exceeds maximum allowed {MAX_SOURCE_DIMENSION}x{MAX_SOURCE_DIMENSION}."
        )

    duration = 0.0
    for raw_dur in (v_stream.get("duration"), (payload.get("format") or {}).get("duration")):
        if raw_dur is None:
            continue
        try:
            parsed_dur = float(raw_dur)
            if math.isfinite(parsed_dur) and parsed_dur > 0:
                duration = parsed_dur
                break
        except (TypeError, ValueError):
            continue

    if duration <= 0.0:
        raise HeroVideoPipelineError("Unable to determine a positive video duration via ffprobe.")

    return VideoMetadata(width=width, height=height, duration=duration)


def _detect_safe_crop(source_path: Path, meta: VideoMetadata) -> Optional[CropRect]:
    ffmpeg_bin = _get_binary("ffmpeg", "FFMPEG_BIN")

    if meta.duration <= 1.5:
        sample_ratios = (0.50,)
    else:
        sample_ratios = (0.15, 0.325, 0.50, 0.675, 0.85)

    detected_boxes: list[tuple[int, int, int, int]] = []
    for ratio in sample_ratios:
        ts = max(0.0, min(meta.duration - 0.2, meta.duration * ratio))
        cmd = _wrap_linux_nice([
            ffmpeg_bin,
            "-protocol_whitelist", HERO_PROTOCOL_WHITELIST,
            "-hide_banner",
            "-ss", f"{ts:.3f}",
            "-i", str(source_path),
            "-frames:v", "5",
            "-an",
            "-vf", "cropdetect=24:16:0",
            "-threads", "2",
            "-f", "null",
            "-",
        ])
        try:
            proc = subprocess.run(
                cmd,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=CROPDETECT_TIMEOUT_SEC,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            logger.warning("cropdetect sample at %.2fs skipped: %s", ts, exc)
            continue

        matches = CROPDETECT_LINE_RE.findall(proc.stderr or "")
        if not matches:
            continue

        w_s, h_s, x_s, y_s = matches[-1]
        w, h, x, y = int(w_s), int(h_s), int(x_s), int(y_s)
        if w > 0 and h > 0 and x >= 0 and y >= 0 and (x + w) <= meta.width and (y + h) <= meta.height:
            detected_boxes.append((w, h, x, y))

    if not detected_boxes:
        return None

    min_x = min(box[2] for box in detected_boxes)
    min_y = min(box[3] for box in detected_boxes)
    max_x2 = max(box[2] + box[0] for box in detected_boxes)
    max_y2 = max(box[3] + box[1] for box in detected_boxes)

    crop_w = (max_x2 - min_x) & ~1
    crop_h = (max_y2 - min_y) & ~1

    if min_x + crop_w > meta.width:
        crop_w = (meta.width - min_x) & ~1
    if min_y + crop_h > meta.height:
        crop_h = (meta.height - min_y) & ~1

    if crop_w <= 0 or crop_h <= 0:
        return None

    min_allowed_h = meta.height * MIN_CROP_HEIGHT_RATIO
    min_allowed_w = meta.width * MIN_CROP_WIDTH_RATIO
    if crop_h < min_allowed_h or crop_w < min_allowed_w:
        logger.info(
            "Skipping cropdetect (%dx%d): below safety bounds (>= %.0fx%.0f of %dx%d).",
            crop_w, crop_h, min_allowed_w, min_allowed_h, meta.width, meta.height,
        )
        return None

    even_orig_w = meta.width & ~1
    even_orig_h = meta.height & ~1
    if crop_w >= even_orig_w and crop_h >= even_orig_h:
        return None

    return CropRect(width=crop_w, height=crop_h, x=min_x, y=min_y)


def _clamp_clip_window(duration: float, clip_start: float, clip_length: float) -> tuple[float, float]:
    start = 0.0 if not math.isfinite(clip_start) else max(0.0, float(clip_start))
    length = DEFAULT_CLIP_LENGTH_SEC if not math.isfinite(clip_length) else max(10.0, min(60.0, float(clip_length)))

    if start >= duration:
        start = max(0.0, duration - length)

    available = max(0.0, duration - start)
    actual_length = min(length, available)
    if actual_length <= 0.5:
        start = 0.0
        actual_length = duration
    return round(start, 3), round(actual_length, 3)


def _build_vf_filter(crop: Optional[CropRect], meta: VideoMetadata) -> str:
    parts: list[str] = []
    if crop is not None:
        parts.append(f"crop={crop.width}:{crop.height}:{crop.x}:{crop.y}")
    elif (meta.width % 2 != 0) or (meta.height % 2 != 0):
        parts.append(f"crop={meta.width & ~1}:{meta.height & ~1}:0:0")
    parts.append("scale='min(1280,iw)':-2")
    return ",".join(parts)


def _encode_hero_variants(
    source_path: Path,
    work_dir: Path,
    meta: VideoMetadata,
    crop: Optional[CropRect],
    clip_start: float,
    clip_length: float,
) -> tuple[Path, float]:
    """
    Encode single master 720p HD MP4 video with 1 single FFmpeg execution:
      - Scale: scale='min(1280,iw)':-2 (720p HD)
      - Codec: libx264 -preset medium -crf 24
      - Audio: aac -b:a 128k -ac 2 -ar 44100
      - Faststart: -movflags +faststart (instant playback on 4G mobile and PC)
    """
    start_sec, actual_length = _clamp_clip_window(meta.duration, clip_start, clip_length)
    output_path = work_dir / "master.mp4"
    vf_filter = _build_vf_filter(crop, meta)

    ffmpeg_bin = _get_binary("ffmpeg", "FFMPEG_BIN")
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel", "error",
        "-protocol_whitelist", HERO_PROTOCOL_WHITELIST,
        "-ss", f"{start_sec:.3f}",
        "-i", str(source_path),
        "-t", f"{actual_length:.3f}",
        "-map", "0:v:0",
        "-map", "0:a:0?",
        "-vf", vf_filter,
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-preset", "medium",
        "-crf", "24",
        "-c:a", "aac",
        "-b:a", "128k",
        "-ac", "2",
        "-ar", "44100",
        "-movflags", "+faststart",
        "-threads", "2",
        str(output_path),
    ]

    wrapped_cmd = _wrap_linux_nice(cmd)
    _run_subprocess(
        wrapped_cmd,
        timeout=FFMPEG_ENCODE_TIMEOUT_SEC,
        step_name="ffmpeg master encode",
    )

    if not output_path.is_file() or output_path.stat().st_size < MIN_OUTPUT_FILE_BYTES:
        size = output_path.stat().st_size if output_path.is_file() else 0
        raise HeroVideoPipelineError(
            f"FFmpeg master output is invalid or too small ({size} bytes)."
        )
    return output_path, actual_length


class _HeroMediaStorage:
    """
    Integrates with `core.services.r2_storage` when present, falls back to direct
    R2 boto3 configuration via R2_* env/settings, and falls back to local
    MEDIA_ROOT/hero_previews/ for local development when R2 is not configured.
    """

    def __init__(self) -> None:
        from core.services.storage_service import resolve_r2_s3_config

        self._r2_module = self._load_r2_module()
        cfg = resolve_r2_s3_config()

        self.account_id = cfg["account_id"]
        self.endpoint_url = cfg["endpoint_url"]
        self.access_key = cfg["access_key_id"]
        self.secret_key = cfg["secret_access_key"]
        self.bucket = cfg["bucket_name"] or "meophim-media"
        self.public_base_url = cfg["public_base_url"].rstrip("/")
        self.region_name = cfg["region_name"] or "auto"
        self._boto_client = None

        if not self._has_external_r2() and self._has_direct_r2_creds() and boto3 and BotoConfig:
            try:
                self._boto_client = boto3.client(
                    "s3",
                    endpoint_url=self.endpoint_url,
                    aws_access_key_id=self.access_key,
                    aws_secret_access_key=self.secret_key,
                    region_name=self.region_name,
                    config=BotoConfig(signature_version="s3v4"),
                )
            except Exception as exc:
                logger.warning("Failed initializing direct boto3 R2/S3 client: %s", exc)

    @staticmethod
    def _load_r2_module() -> Any:
        try:
            return importlib.import_module("core.services.r2_storage")
        except ImportError:
            return None

    def _has_direct_r2_creds(self) -> bool:
        return bool(
            self.endpoint_url
            and self.access_key
            and self.secret_key
            and self.bucket
            and self.public_base_url
            and not self.public_base_url.endswith("pub-xxxxxx.r2.dev")
        )

    def _has_external_r2(self) -> bool:
        if self._r2_module is not None:
            is_cfg_fn = getattr(self._r2_module, "is_r2_configured", None)
            if callable(is_cfg_fn):
                return bool(is_cfg_fn())
            for fn_name in ("upload_file", "upload_to_r2"):
                if callable(getattr(self._r2_module, fn_name, None)) and self._has_direct_r2_creds():
                    return True
        return False

    @property
    def is_r2_enabled(self) -> bool:
        return self._has_external_r2() or (self._boto_client is not None)

    def upload_mp4(self, local_path: Path, object_key: str) -> str:
        clean_key = object_key.lstrip("/")
        if self._r2_module is not None and self._has_external_r2():
            for fn_name in ("upload_file", "upload_to_r2"):
                fn = getattr(self._r2_module, fn_name, None)
                if callable(fn):
                    url = fn(str(local_path), clean_key, content_type="video/mp4")
                    if url:
                        return str(url)

        if self._boto_client is not None:
            try:
                self._boto_client.upload_file(
                    str(local_path),
                    self.bucket,
                    clean_key,
                    ExtraArgs={
                        "ContentType": "video/mp4",
                        "CacheControl": "public, max-age=31536000, immutable",
                    },
                )
            except (BotoCoreError, ClientError, OSError) as exc:
                raise HeroVideoPipelineError(f"R2 upload failed for '{clean_key}': {exc}") from exc
            return f"{self.public_base_url}/{clean_key}"

        # Local dev fallback inside MEDIA_ROOT/hero_previews/
        previews_dir = (Path(settings.MEDIA_ROOT) / "hero_previews").resolve()
        previews_dir.mkdir(parents=True, exist_ok=True)
        local_filename = Path(clean_key).name
        if not local_filename or "/" in local_filename or "\\" in local_filename or ".." in local_filename:
            raise HeroVideoPipelineError("Invalid local preview filename.")

        dest_path = (previews_dir / local_filename).resolve()
        if not dest_path.is_relative_to(previews_dir):
            raise HeroVideoPipelineError("Resolved local destination escapes hero_previews directory.")

        tmp_dest = previews_dir / f".tmp_{local_filename}"
        try:
            shutil.copy2(str(local_path), str(tmp_dest))
            os.replace(str(tmp_dest), str(dest_path))
        finally:
            if tmp_dest.exists():
                try:
                    tmp_dest.unlink()
                except OSError as exc:
                    logger.warning("Failed removing temporary local file %s: %s", tmp_dest, exc)

        return f"/media/hero_previews/{local_filename}"

    def _extract_r2_key_from_url(self, media_url: str) -> Optional[str]:
        if not media_url or not isinstance(media_url, str):
            return None
        cleaned = media_url.strip()
        if not cleaned or cleaned.startswith("/"):
            return None

        base_candidates = [self.public_base_url]
        if self._r2_module is not None:
            r2_base = getattr(self._r2_module, "R2_PUBLIC_BASE_URL", "")
            if r2_base:
                base_candidates.append(str(r2_base).strip().rstrip("/"))

        for base in base_candidates:
            if base and cleaned.startswith(base + "/"):
                key = cleaned[len(base) + 1:].split("?", 1)[0].lstrip("/")
                if key and ".." not in key:
                    return key
        return None

    def delete_media_by_url(self, media_url: str) -> None:
        if not media_url or not isinstance(media_url, str):
            return
        cleaned = media_url.strip()
        if not cleaned:
            return

        if cleaned.startswith("/media/hero_previews/"):
            fname = cleaned[len("/media/hero_previews/"):].split("?", 1)[0].strip()
            if fname:
                safe_delete_preview_file(fname)
            return

        r2_key = self._extract_r2_key_from_url(cleaned)
        if not r2_key:
            return

        if self._r2_module is not None:
            for fn_name in ("delete_file", "delete_object", "delete_from_r2"):
                fn = getattr(self._r2_module, fn_name, None)
                if callable(fn):
                    try:
                        fn(r2_key)
                        return
                    except Exception as exc:
                        logger.warning("Failed deleting R2 object %s via %s: %s", r2_key, fn_name, exc)
                        return

        if self._boto_client is not None:
            try:
                self._boto_client.delete_object(Bucket=self.bucket, Key=r2_key)
            except (BotoCoreError, ClientError) as exc:
                logger.warning("Failed deleting R2 object '%s': %s", r2_key, exc)


def _resolve_item_source_and_window(
    item: HeroBannerItem,
    *,
    source_url: Optional[str],
    clip_start: Optional[float],
    clip_length: Optional[float],
) -> tuple[str, float, float]:
    resolved_source = (source_url or "").strip()
    if not resolved_source:
        for attr in ("hero_video_source_url", "youtube_url", "video_url", "preview_video_url"):
            val = (getattr(item, attr, "") or "").strip()
            if val:
                resolved_source = val
                break
    if not resolved_source and item.movie is not None:
        resolved_source = (getattr(item.movie, "trailer_url", "") or "").strip()

    if not resolved_source:
        raise HeroVideoPipelineError("HeroBannerItem has no source YouTube URL to process.")

    if clip_start is not None:
        resolved_start = float(clip_start)
    else:
        resolved_start = float(
            getattr(item, "hero_video_clip_start", None)
            or getattr(item, "preview_start_sec", None)
            or getattr(item, "preview_start", DEFAULT_CLIP_START_SEC)
            or DEFAULT_CLIP_START_SEC
        )

    if clip_length is not None:
        resolved_length = float(clip_length)
    else:
        raw_len = (
            getattr(item, "hero_video_clip_length", None)
            or getattr(item, "preview_duration_sec", None)
        )
        if raw_len is None:
            p_start = float(getattr(item, "preview_start", 0.0) or 0.0)
            p_end = float(getattr(item, "preview_end", 0.0) or 0.0)
            raw_len = (p_end - p_start) if p_end > p_start else DEFAULT_CLIP_LENGTH_SEC
        resolved_length = float(raw_len or DEFAULT_CLIP_LENGTH_SEC)

    return resolved_source, max(0.0, resolved_start), max(10.0, min(60.0, resolved_length))


def _invalidate_hero_caches_safe() -> None:
    try:
        from core.cache_keys import invalidate_hero_caches
        invalidate_hero_caches()
    except Exception as exc:
        logger.warning("Failed canonical hero cache invalidation: %s", exc)
    try:
        from core.views.hero_banner_views import _invalidate_hero_and_bump_version
        _invalidate_hero_and_bump_version()
    except Exception as exc:
        logger.warning("Failed invalidating hero banner cache after video update: %s", exc)


def _mark_item_failed(banner_item_id: str, error_message: str) -> None:
    truncated_err = (error_message or "Unknown pipeline error")[:2000]
    try:
        with transaction.atomic():
            item = HeroBannerItem.objects.select_for_update().get(_id=banner_item_id)
            update_fields: list[str] = []
            if hasattr(item, "hero_video_status"):
                item.hero_video_status = "FAILED"
                update_fields.append("hero_video_status")
            if hasattr(item, "hero_video_error"):
                item.hero_video_error = truncated_err
                update_fields.append("hero_video_error")
            if update_fields:
                if hasattr(item, "updated_at"):
                    update_fields.append("updated_at")
                item.save(update_fields=update_fields)
    except Exception as db_exc:
        logger.error(
            "Failed recording FAILED status on HeroBannerItem %s: %s",
            banner_item_id,
            db_exc,
            exc_info=True,
        )


def process_hero_video_item(
    banner_item_id: str,
    *,
    source_url: Optional[str] = None,
    clip_start: Optional[float] = None,
    clip_length: Optional[float] = None,
) -> dict[str, Any]:
    """
    Atomically process a single HeroBannerItem:
      1. Validate YouTube URL & reconstruct canonical URL (anti-SSRF).
      2. Download source video via yt-dlp into an isolated TemporaryDirectory.
      3. Probe resolution/duration & detect safe cinema letterbox crop.
      4. Encode single master 720p HD MP4 video with 1 single FFmpeg execution (+faststart).
      5. Upload single video to Cloudflare R2: {video_id}_{ts}.mp4 (or local fallback).
      6. Atomically update HeroBannerItem (hero_video_url, desktop_url, mobile_url)
         and delete previous R2/local assets on commit.
    """
    close_old_connections()
    storage = _HeroMediaStorage()
    uploaded_urls: list[str] = []
    tmp_dir_ctx: Optional[tempfile.TemporaryDirectory[str]] = None

    try:
        # Phase 1: Claim item & mark PROCESSING
        with transaction.atomic():
            try:
                item = (
                    HeroBannerItem.objects.select_for_update()
                    .select_related("movie")
                    .get(_id=banner_item_id)
                )
            except (HeroBannerItem.DoesNotExist, ValueError) as exc:
                raise HeroVideoPipelineError(f"HeroBannerItem '{banner_item_id}' not found.") from exc

            raw_source_url, start_sec, length_sec = _resolve_item_source_and_window(
                item,
                source_url=source_url,
                clip_start=clip_start,
                clip_length=clip_length,
            )
            old_video_url = (getattr(item, "hero_video_url", "") or "").strip()
            old_desktop_url = (getattr(item, "hero_video_desktop_url", "") or "").strip()
            old_mobile_url = (getattr(item, "hero_video_mobile_url", "") or "").strip()

            claim_fields: list[str] = []
            if hasattr(item, "hero_video_status"):
                item.hero_video_status = "PROCESSING"
                claim_fields.append("hero_video_status")
            if hasattr(item, "hero_video_error"):
                item.hero_video_error = ""
                claim_fields.append("hero_video_error")
            if claim_fields:
                if hasattr(item, "updated_at"):
                    claim_fields.append("updated_at")
                item.save(update_fields=claim_fields)

        # Phase 2: Validate URL strictly & download/process inside isolated temp dir
        video_id = extract_safe_youtube_id(raw_source_url)
        canonical_url = build_canonical_youtube_url(video_id)

        tmp_dir_ctx = tempfile.TemporaryDirectory(prefix="hero_vid_")
        work_dir = Path(tmp_dir_ctx.name)

        source_path = _download_youtube_source(canonical_url, work_dir)
        meta = _probe_video_metadata(source_path)
        crop_rect = _detect_safe_crop(source_path, meta)

        master_local, encoded_duration = _encode_hero_variants(
            source_path=source_path,
            work_dir=work_dir,
            meta=meta,
            crop=crop_rect,
            clip_start=start_sec,
            clip_length=length_sec,
        )

        # Phase 3: Upload single master video to Cloudflare R2
        movie_slug = item.movie.slug if (item.movie and item.movie.slug) else f"banner_{banner_item_id}"
        clean_slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", movie_slug).strip("-") or "hero"
        ts = int(time.time())
        video_key = f"hero-trailers/{clean_slug}/{video_id}_{ts}.mp4"

        video_url = storage.upload_mp4(master_local, video_key)
        uploaded_urls.append(video_url)

        # Phase 4: Atomic DB commit & post-commit cleanup of superseded assets
        with transaction.atomic():
            item = HeroBannerItem.objects.select_for_update().get(_id=banner_item_id)
            if hasattr(item, "hero_video_url"):
                try:
                    setattr(item, "hero_video_url", video_url)
                except Exception:
                    pass
            item.hero_video_desktop_url = video_url
            item.hero_video_mobile_url = video_url
            item.hero_video_duration = encoded_duration
            item.hero_video_status = "READY"
            item.hero_video_error = ""
            update_fields = [
                "hero_video_desktop_url",
                "hero_video_mobile_url",
                "hero_video_duration",
                "hero_video_status",
                "hero_video_error",
            ]
            item_model_fields = {f.name for f in item._meta.get_fields()}
            if "hero_video_url" in item_model_fields:
                update_fields.append("hero_video_url")
            if hasattr(item, "updated_at"):
                update_fields.append("updated_at")
            item.save(update_fields=update_fields)

            urls_to_cleanup = [
                old_url
                for old_url in {old_video_url, old_desktop_url, old_mobile_url}
                if old_url and old_url != video_url
            ]
            if urls_to_cleanup:
                transaction.on_commit(
                    lambda targets=urls_to_cleanup: [storage.delete_media_by_url(u) for u in targets]
                )
            transaction.on_commit(_invalidate_hero_caches_safe)

        logger.info(
            "HeroBannerItem %s video pipeline READY (video_id=%s, duration=%.2fs, crop=%s, r2=%s)",
            banner_item_id,
            video_id,
            encoded_duration,
            f"{crop_rect.width}x{crop_rect.height}+{crop_rect.x}+{crop_rect.y}" if crop_rect else "none",
            storage.is_r2_enabled,
        )

        return {
            "status": "READY",
            "success": True,
            "banner_item_id": str(banner_item_id),
            "youtube_id": video_id,
            "video_url": video_url,
            "hero_video_url": video_url,
            "desktop_url": video_url,
            "mobile_url": video_url,
            "duration": encoded_duration,
            "hero_video_desktop_url": video_url,
            "hero_video_mobile_url": video_url,
            "hero_video_duration": encoded_duration,
            "crop_applied": crop_rect is not None,
            "storage_backend": "r2" if storage.is_r2_enabled else "local_media",
            "r2_uploaded": storage.is_r2_enabled,
        }

    except Exception as exc:
        logger.exception("Hero video pipeline failed for item %s: %s", banner_item_id, exc)
        for orphan_url in uploaded_urls:
            try:
                storage.delete_media_by_url(orphan_url)
            except Exception as cleanup_exc:
                logger.warning("Failed cleaning up orphan media %s: %s", orphan_url, cleanup_exc)

        _mark_item_failed(str(banner_item_id), str(exc))
        return {
            "status": "FAILED",
            "success": False,
            "banner_item_id": str(banner_item_id),
            "error": str(exc),
        }

    finally:
        if tmp_dir_ctx is not None:
            try:
                tmp_dir_ctx.cleanup()
            except Exception as exc:
                logger.warning("Failed cleaning up TemporaryDirectory: %s", exc)
        close_old_connections()


# Canonical alias expected by Celery task `core.tasks.build_hero_video_r2_task`
process_hero_item_video = process_hero_video_item
