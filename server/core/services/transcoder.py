import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from django.conf import settings
from .security import generate_aes128_key_and_iv

TRANSCODE_TIMEOUT_SEC = 1800
TRANSCODE_THREADS = '2'


def _wrap_linux_nice(cmd: list[str]) -> list[str]:
    if sys.platform.startswith('linux'):
        nice_bin = shutil.which('nice')
        if nice_bin:
            return [nice_bin, '-n', '15', *cmd]
    return cmd


class FFmpegHLSTranscoder:
    LADDER = [
        {'name': '360p',  'width': 640,  'height': 360,  'v_bitrate': '800k',  'maxrate': '856k',  'bufsize': '1200k', 'a_bitrate': '96k',  'bandwidth': 950000},
        {'name': '720p',  'width': 1280, 'height': 720,  'v_bitrate': '2500k', 'maxrate': '2675k', 'bufsize': '3750k', 'a_bitrate': '128k', 'bandwidth': 2800000},
        {'name': '1080p', 'width': 1920, 'height': 1080, 'v_bitrate': '5000k', 'maxrate': '5350k', 'bufsize': '7500k', 'a_bitrate': '192k', 'bandwidth': 5500000},
    ]

    def __init__(self, movie_id: str, episode_number: int = 1, enable_aes128: bool = True):
        self.movie_id = str(movie_id)
        self.episode_number = int(episode_number)
        self.enable_aes128 = enable_aes128
        self.output_dir = Path(settings.HLS_OUTPUT_ROOT) / self.movie_id / f"ep_{self.episode_number}"
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def _validate_input_video_path(self, input_video_path: str) -> str:
        raw = str(input_video_path or '').strip()
        if not raw or raw.startswith('-'):
            raise ValueError("Invalid input_video_path.")
        media_root = Path(settings.MEDIA_ROOT)
        allowed_roots = [
            media_root.resolve(),
            (media_root / 'private_uploads').resolve(),
            (media_root / 'uploads').resolve(),
        ]
        resolved = Path(raw).resolve()
        if not any(resolved.is_relative_to(root) for root in allowed_roots) or not resolved.is_file():
            raise ValueError("input_video_path must be an existing file inside MEDIA_ROOT.")
        return str(resolved)

    def _prepare_aes128_keyinfo(self, key_uri: str, key_dir: Path):
        key_hex, iv_hex = generate_aes128_key_and_iv()
        key_file = key_dir / 'enc.key'
        keyinfo_file = key_dir / 'enc.keyinfo'
        with open(key_file, 'wb') as f:
            f.write(bytes.fromhex(key_hex))
        keyinfo_text = f"{key_uri}\n{key_file}\n{iv_hex}\n"
        with open(keyinfo_file, 'w', encoding='utf-8') as f:
            f.write(keyinfo_text)
        return key_hex, iv_hex, str(keyinfo_file)

    def _transcode_single_pass(self, input_video_path: str, keyinfo_path: str, master_path: Path):
        """Single-Pass Multi-bitrate HLS: Chỉ giải mã video gốc 1 lần duy nhất, giảm 50% thời gian & I/O."""
        for rung in self.LADDER:
            (self.output_dir / rung['name']).mkdir(parents=True, exist_ok=True)

        num_rungs = len(self.LADDER)
        filter_splits = f"[0:v]split={num_rungs}" + "".join(f"[v{i}]" for i in range(num_rungs)) + "; "
        filter_scales = "; ".join(
            f"[v{i}]scale=w={rung['width']}:h={rung['height']}:force_original_aspect_ratio=decrease,pad={rung['width']}:{rung['height']}:(ow-iw)/2:(oh-ih)/2[v{i}out]"
            for i, rung in enumerate(self.LADDER)
        )
        filter_complex = filter_splits + filter_scales

        cmd = [
            'ffmpeg', '-y', '-protocol_whitelist', 'file', '-threads', TRANSCODE_THREADS, '-i', str(input_video_path),
            '-filter_complex', filter_complex,
        ]

        var_stream_maps = []
        for i, rung in enumerate(self.LADDER):
            cmd.extend([
                '-map', f"[v{i}out]",
                f"-c:v:{i}", 'libx264',
                f"-preset:{i}", 'veryfast',
                f"-crf:{i}", '21',
                f"-profile:v:{i}", 'main',
                f"-b:v:{i}", rung['v_bitrate'],
                f"-maxrate:{i}", rung['maxrate'],
                f"-bufsize:{i}", rung['bufsize'],
                f"-g:{i}", '48',
                f"-keyint_min:{i}", '48',
                f"-sc_threshold:{i}", '0',
                '-map', '0:a:0?',
                f"-c:a:{i}", 'aac',
                f"-ar:{i}", '48000',
                f"-b:a:{i}", rung['a_bitrate'],
            ])
            var_stream_maps.append(f"v:{i},a:{i},name:{rung['name']}")

        cmd.extend([
            '-f', 'hls',
            '-hls_time', '4',
            '-hls_playlist_type', 'vod',
            '-hls_flags', 'independent_segments',
            '-master_pl_name', 'master.m3u8',
            '-var_stream_map', " ".join(var_stream_maps),
        ])

        if keyinfo_path:
            cmd.extend(['-hls_key_info_file', keyinfo_path])

        cmd.extend([
            '-hls_segment_filename', str(self.output_dir / '%v' / 'seg_%04d.ts'),
            str(self.output_dir / '%v' / 'index.m3u8'),
        ])

        result = subprocess.run(
            _wrap_linux_nice(cmd),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=TRANSCODE_TIMEOUT_SEC,
        )
        if result.returncode != 0:
            raise RuntimeError(f"FFmpeg single-pass error: {result.stderr.decode('utf-8', errors='ignore')}")

    def _transcode_per_rung(self, input_video_path: str, keyinfo_path: str, master_path: Path):
        """Fallback tuần tự theo từng tầng phân giải nếu single-pass gặp lỗi cấu hình luồng audio/video."""
        master_lines = ["#EXTM3U", "#EXT-X-VERSION:3"]

        for rung in self.LADDER:
            rung_dir = self.output_dir / rung['name']
            rung_dir.mkdir(parents=True, exist_ok=True)
            playlist_path = rung_dir / "index.m3u8"
            segment_pattern = str(rung_dir / "seg_%04d.ts")

            cmd = [
                'ffmpeg', '-y', '-protocol_whitelist', 'file', '-threads', TRANSCODE_THREADS, '-i', str(input_video_path),
                '-vf', f"scale=w={rung['width']}:h={rung['height']}:force_original_aspect_ratio=decrease,pad={rung['width']}:{rung['height']}:(ow-iw)/2:(oh-ih)/2",
                '-c:a', 'aac', '-ar', '48000', '-b:a', rung['a_bitrate'],
                '-c:v', 'libx264', '-preset', 'veryfast', '-profile:v', 'main', '-crf', '21',
                '-sc_threshold', '0', '-g', '48', '-keyint_min', '48',
                '-b:v', rung['v_bitrate'], '-maxrate', rung['maxrate'], '-bufsize', rung['bufsize'],
                '-hls_time', '4',
                '-hls_playlist_type', 'vod',
                '-hls_flags', 'independent_segments',
                '-hls_segment_filename', segment_pattern,
            ]
            if keyinfo_path:
                cmd.extend(['-hls_key_info_file', keyinfo_path])
            cmd.append(str(playlist_path))

            result = subprocess.run(
                _wrap_linux_nice(cmd),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=TRANSCODE_TIMEOUT_SEC,
            )
            if result.returncode != 0:
                raise RuntimeError(f"FFmpeg error for rung {rung['name']}: {result.stderr.decode('utf-8', errors='ignore')}")

            master_lines.append(
                f'#EXT-X-STREAM-INF:BANDWIDTH={rung["bandwidth"]},RESOLUTION={rung["width"]}x{rung["height"]},NAME="{rung["name"]}"'
            )
            master_lines.append(f"{rung['name']}/index.m3u8")

        with open(master_path, 'w', encoding='utf-8') as f:
            f.write("\n".join(master_lines) + "\n")

    def transcode(self, input_video_path: str, base_api_url: str = 'http://localhost:8000') -> dict:
        safe_input_path = self._validate_input_video_path(input_video_path)
        key_hex, iv_hex, keyinfo_path = None, None, None
        master_path = self.output_dir / "master.m3u8"

        tmp_key_ctx = tempfile.TemporaryDirectory(prefix='meophim_hls_key_')
        try:
            if self.enable_aes128:
                key_uri = f"{base_api_url.rstrip('/')}/api/streams/key/{self.movie_id}/"
                key_hex, iv_hex, keyinfo_path = self._prepare_aes128_keyinfo(key_uri, Path(tmp_key_ctx.name))

            try:
                self._transcode_single_pass(safe_input_path, keyinfo_path, master_path)
            except Exception:
                self._transcode_per_rung(safe_input_path, keyinfo_path, master_path)
        finally:
            tmp_key_ctx.cleanup()

        return {
            'output_dir': str(self.output_dir),
            'master_playlist': str(master_path),
            'is_encrypted': self.enable_aes128,
            'encryption_key_hex': key_hex,
            'encryption_iv_hex': iv_hex,
        }
