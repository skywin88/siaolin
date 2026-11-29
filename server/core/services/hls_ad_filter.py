"""
Bộ lọc quảng cáo HLS "bảo toàn nội dung phim" (content-preserving HLS ad filter).

Nguyên tắc:
  1. KHÔNG BAO GIỜ xóa một phân đoạn chỉ vì tên file thông dụng (segment_001.ts, v1/, convert...)
     hay vì nó rơi vào một "khung giờ vàng". Bản cũ làm vậy và đã cắt mất ~45s phim ở phút thứ 3.
  2. Chỉ xóa khi có bằng chứng rõ ràng:
     a) URI chứa chữ ký nhà cái / mạng quảng cáo (so khớp theo ranh giới token, tránh trúng nhầm
        chuỗi hex ngẫu nhiên như "...fb88..." hay "alphabet").
     b) Hoặc cả một nhóm phân đoạn kẹp giữa #EXT-X-DISCONTINUITY:
          - ngắn (<= MAX_AD_GROUP_SECONDS),
          - KHÔNG có phân đoạn nào nằm cùng thư mục với nội dung phim chính,
          - và thư mục phim chính chiếm áp đảo (>= DOMINANT_RATIO tổng thời lượng).
  3. Chốt an toàn: nếu tổng thời lượng bị loại theo heuristic (b) vượt MAX_REMOVED_RATIO,
     bỏ heuristic (b) và chỉ giữ lọc theo chữ ký (a). Nếu kết quả rỗng, trả về playlist gốc.
  4. Giữ đúng ngữ nghĩa #EXT-X-KEY: chỉ phát lại thẻ KEY khi trạng thái mã hóa thay đổi so với
     phân đoạn được giữ trước đó, để phần phim sau khối quảng cáo vẫn giải mã đúng.
"""
import re
from posixpath import dirname
from urllib.parse import urljoin, urlparse

MAX_AD_GROUP_SECONDS = 120.0
MAX_AD_GROUP_SEGMENTS = 60
DOMINANT_RATIO = 0.6
MAX_REMOVED_RATIO = 0.45

# Chữ ký quảng cáo mạnh: so khớp theo token (không có chữ/số dính liền hai bên).
_STRONG_AD_TOKENS = (
    'adjump', 'adsegment', 'adsegments', 'adserv', 'quangcao', 'quang-cao', 'nhacai', 'nha-cai',
    'gamebai', 'taixiu', 'casino', 'shbet', 'fb88', 'w88', 'jun88', '789bet', 'hi88', 'okvip',
    'new88', 'bk8', 'mb66', 'kufun', 'ku777', 'thabet', 'kubet', 'go88', 'sunwin', 'rikvip',
    'sv388', 'soc88', 'bet88', 'vip88', 'nohu', 'doubleclick', 'googlesyndication', 'preroll',
    'midroll', 'outstream', 'sponsor', 'bumper', '9922', '789club', 'b52', 'hitclub', 'iwin',
    'gemwin', 'manclub', 'yo88', 'sun52', 'f8bet', 'ae888', 'mot88', 'mu9', 'red88', 'debet',
    'dabet', 'five88', 'sin88', 'zbet', 'may88', 'oxbet', 'sky88', 'ta88', 'luck8', 'vn88',
    'fun88', '12bet', 'm88', '188bet', 'v9bet', 'dafabet', 'ku888', '8xbet', 'rik88', 'vn138',
    'qh88', 'mu88', 'tk88', 'sodo66', 'k8cc', 'bong88', 'sbotop', 'cmd368', 'ee88', 'onbet',
    'vwin', 'win88', 'cwin', 'uu88', 'ku11', 'j88', 'gk88', 'abc8', 'hb88', 'alo789', 'da88',
    '33win', '78win', '88online', '99ok', 'bet365', 'i999', 'i999.ai',
)
STRONG_AD_REGEX = re.compile(
    r'(?<![a-z0-9])(?:' + '|'.join(re.escape(t) for t in _STRONG_AD_TOKENS) + r')(?![a-z0-9])',
    re.IGNORECASE,
)
# Thư mục quảng cáo tường minh trong đường dẫn (/ads/, /ad/, /qc/, /promo/, /commercial/, /adjump/)
# hoặc thư mục băm MD5/hex của cụm chèn quảng cáo (/v7/<32-hex>/, /v8/<32-hex>/...).
AD_DIR_REGEX = re.compile(
    r'/(?:ads?|ad_?seg(?:ments?)?|qc|promo|commercial(?:_network)?|quang-?cao|adjump|preroll|midroll|sponsor)/|/v\d+/[0-9a-f]{24,40}/',
    re.IGNORECASE,
)


_PROFILE_ALIASES = {
    'auto': 'auto',
    'kk': 'kkphim',
    'kkphim': 'kkphim',
    'ks': 'kkphim_strict',
    'kkphim_strict': 'kkphim_strict',
    'ag': 'aggressive',
    'aggressive': 'aggressive',
    'no': 'none',
    'none': 'none',
}

_COMPACT_PROFILE_CODES = {
    'auto': '',
    'kkphim': 'kk',
    'kkphim_strict': 'ks',
    'aggressive': 'ag',
    'none': 'no',
}


def normalize_hls_ad_filter_profile(profile: str | None) -> str:
    """Normalize full or compact HLS ad filter profile codes to canonical names."""
    key = str(profile or 'auto').strip().lower()
    return _PROFILE_ALIASES.get(key, 'auto')


def compact_hls_ad_filter_profile(profile: str | None) -> str:
    """Convert canonical/alias HLS ad filter profile to compact token code ('' for auto)."""
    norm = normalize_hls_ad_filter_profile(profile)
    return _COMPACT_PROFILE_CODES.get(norm, '')


def is_strong_ad_uri(uri: str) -> bool:
    if not uri:
        return False
    return bool(STRONG_AD_REGEX.search(uri) or AD_DIR_REGEX.search(urlparse(uri).path or ''))


def _segment_dir(uri: str) -> str:
    """Thư mục chứa phân đoạn (bỏ host để chịu được CDN cân bằng tải nhiều host)."""
    try:
        p = dirname(urlparse(uri).path or '')
        res = re.sub(r'/convert(?:v\d+)?(?=/|$)', '', p, flags=re.IGNORECASE)
        return (res or '/') if p.startswith('/') else res
    except Exception:
        return ''


def _segment_seq_info(uri: str):
    """
    Trích xuất (prefix, seq_num) của tên file segment hợp lệ để nhận diện mạch phim liên tục.
    Loại trừ các tên file băm ngẫu nhiên 7-10 ký tự kết thúc bằng 1-2 chữ số (VD: 3p0pAun0.ts, zSfoyyj0.ts)
    để tránh khớp nhầm 0 + 1 == 1 với segment_0001.ts của quảng cáo.
    """
    try:
        path = urlparse(uri).path or ''
        fname = path.rsplit('/', 1)[-1]
        ext_stripped = re.sub(
            r'\.(?:ts|m4s|mp4|aac|jpg|png|webp|jpeg|gif|bmp)$',
            '',
            fname,
            flags=re.IGNORECASE,
        )
        base = re.sub(r'[_-]?(?:[0-9]{3,4}p|v\d+|a\d+)$', '', ext_stripped, flags=re.IGNORECASE)
        if not base:
            return None

        # a) Tên file chỉ gồm chữ số (VD: 0001.ts, 123.ts)
        if base.isdigit():
            return ('', int(base))

        # b1) Có dấu phân cách _ hoặc - trước cụm số (VD: segment_0001.ts, seg-12.ts)
        sep_match = re.match(r'^([a-z0-9_-]*?[_-])(\d+)$', base, re.IGNORECASE)
        if sep_match:
            return (sep_match.group(1).lower(), int(sep_match.group(2)))

        # b2) Tiền tố định danh phân đoạn thông dụng + số (VD: segment0001.ts, chunk5.ts, index001.ts)
        kw_match = re.match(
            r'^(seg(?:ment)?|frag|chunk|part|clip|media|video|hls|ts|index|out|file)(\d+)$',
            base,
            re.IGNORECASE,
        )
        if kw_match:
            return (kw_match.group(1).lower(), int(kw_match.group(2)))

        # b3) Chữ cái thuần + ít nhất 3 chữ số ở cuối (VD: abc001.ts, s012.ts; loại trừ hash kiểu 3p0pAun0)
        digits3_match = re.match(r'^([a-zA-Z]+)(\d{3,})$', base)
        if digits3_match:
            return (digits3_match.group(1).lower(), int(digits3_match.group(2)))

        # b4) Chữ cái ngắn (1-3 ký tự) + số thứ tự (VD: s1.ts, p12.ts) dùng trong phân đoạn ngắn
        short_alpha_match = re.match(r'^([a-zA-Z]{1,3})(\d+)$', base)
        if short_alpha_match:
            return (short_alpha_match.group(1).lower(), int(short_alpha_match.group(2)))

        return None
    except Exception:
        return None


def _segment_seq_num(uri: str):
    """Tương thích ngược: trả về chỉ số thứ tự (int) nếu tên file có cấu trúc tuần tự hợp lệ."""
    info = _segment_seq_info(uri)
    return info[1] if info is not None else None


def _is_seq_continuous(uri_a: str, uri_b: str) -> bool:
    """Hai phân đoạn chỉ liên tiếp khi có cùng tiền tố định danh và số thứ tự tăng đúng 1."""
    info_a = _segment_seq_info(uri_a)
    info_b = _segment_seq_info(uri_b)
    if not info_a or not info_b:
        return False
    return info_a[0].lower() == info_b[0].lower() and info_b[1] == info_a[1] + 1


def parse_media_playlist(content: str, source_url: str):
    """Tách playlist thành header, danh sách segment (kèm tags & cờ discontinuity) và footer."""
    abs_lines = []
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith('#'):
            abs_lines.append(urljoin(source_url, stripped))
        else:
            abs_lines.append(stripped)

    header_lines, segments, footer_lines = [], [], []
    current_tags = []
    pending_discontinuity = False
    in_body = False
    i = 0
    while i < len(abs_lines):
        line = abs_lines[i]
        if line == '#EXT-X-DISCONTINUITY':
            pending_discontinuity = True
            in_body = True
            i += 1
            continue
        if line == '#EXT-X-ENDLIST':
            footer_lines.append(line)
            i += 1
            continue
        if line.startswith('#EXTINF:'):
            in_body = True
            match = re.search(r'#EXTINF:\s*([0-9.]+)', line)
            try:
                duration = float(match.group(1)) if match else 0.0
            except ValueError:
                duration = 0.0
            seg_tags = list(current_tags)
            current_tags = []
            j = i + 1
            while (
                j < len(abs_lines)
                and abs_lines[j].startswith('#')
                and abs_lines[j] != '#EXT-X-DISCONTINUITY'
                and not abs_lines[j].startswith('#EXTINF:')
            ):
                seg_tags.append(abs_lines[j])
                j += 1
            if j < len(abs_lines) and not abs_lines[j].startswith('#'):
                segments.append({
                    'inf': line,
                    'duration': duration,
                    'tags': seg_tags,
                    'uri': abs_lines[j],
                    'discontinuity_before': pending_discontinuity,
                })
                pending_discontinuity = False
                i = j + 1
            else:
                current_tags = seg_tags
                i = j
            continue
        # Thẻ KEY/MAP xuất hiện trước segment đầu tiên phải đi cùng segment để giữ trạng thái mã hóa
        if not in_body and not line.startswith('#EXT-X-KEY') and not line.startswith('#EXT-X-MAP'):
            header_lines.append(line)
        else:
            current_tags.append(line)
        i += 1
    return header_lines, segments, footer_lines


def _segment_host_root(uri: str) -> str:
    """Trích xuất tên miền gốc (eTLD+1 gần đúng) để phát hiện segment chèn từ domain bên thứ ba."""
    try:
        host = (urlparse(uri).hostname or '').strip().lower().rstrip('.')
        if not host:
            return ''
        parts = host.split('.')
        if len(parts) >= 2:
            return '.'.join(parts[-2:])
        return host
    except Exception:
        return ''


def detect_ad_segment_indexes(segments, profile: str = 'auto') -> set:
    """Trả về tập chỉ số segment cần loại bỏ (chỉ những đoạn có bằng chứng quảng cáo xác thực)."""
    if not segments:
        return set()

    clean_profile = normalize_hls_ad_filter_profile(profile)
    is_aggressive = clean_profile in ('aggressive', 'kkphim_strict')
    strong = {idx for idx, s in enumerate(segments) if is_strong_ad_uri(s['uri'])}

    # Nhóm theo DISCONTINUITY hoặc ranh giới đổi thư mục (phòng trường hợp upstream đã xóa thẻ DISCONTINUITY)
    groups = []
    for idx, seg in enumerate(segments):
        if (
            idx == 0
            or seg['discontinuity_before']
            or _segment_dir(seg['uri']) != _segment_dir(segments[idx - 1]['uri'])
            or (
                is_aggressive
                and _segment_host_root(seg['uri'])
                and _segment_host_root(segments[idx - 1]['uri'])
                and _segment_host_root(seg['uri']) != _segment_host_root(segments[idx - 1]['uri'])
            )
        ):
            groups.append([])
        groups[-1].append(idx)

    total_duration = sum(max(0.0, s['duration']) for s in segments) or 1.0

    # Thư mục phim chính = thư mục có tổng thời lượng lớn nhất (không tính đoạn đã chắc chắn là QC)
    dir_durations = {}
    host_durations = {}
    for idx, seg in enumerate(segments):
        if idx in strong:
            continue
        d = _segment_dir(seg['uri'])
        dir_durations[d] = dir_durations.get(d, 0.0) + max(0.0, seg['duration'])
        hr = _segment_host_root(seg['uri'])
        if hr:
            host_durations[hr] = host_durations.get(hr, 0.0) + max(0.0, seg['duration'])

    heuristic = set()
    dominant_threshold = 0.5 if clean_profile == 'aggressive' else DOMINANT_RATIO
    if len(groups) > 1 and dir_durations:
        main_dir, main_dur = max(dir_durations.items(), key=lambda kv: kv[1])
        main_host = max(host_durations.items(), key=lambda kv: kv[1])[0] if host_durations else ''
        if main_dur / total_duration >= dominant_threshold:
            for g in groups:
                if not g:
                    continue
                # Không cắt bỏ các phân đoạn convertv8/convertv7/convert mang nội dung phim gốc (mốc 2:57...)
                if any(re.search(r'convert(?:v\d+)?', segments[i]['uri'], re.IGNORECASE) for i in g):
                    continue
                g_dur = sum(max(0.0, segments[i]['duration']) for i in g)
                shares_main_dir = any(_segment_dir(segments[i]['uri']) == main_dir for i in g)
                foreign_host = bool(
                    main_host
                    and all(
                        (_segment_host_root(segments[i]['uri']) or main_host) != main_host
                        for i in g
                    )
                )
                is_suspicious_location = (not shares_main_dir) or (
                    foreign_host and any(segments[i].get('discontinuity_before') for i in g)
                )
                if (
                    is_suspicious_location
                    and len(g) <= MAX_AD_GROUP_SEGMENTS
                    and g_dur <= MAX_AD_GROUP_SECONDS
                    and g_dur / total_duration < 0.30
                ):
                    # Kiểm tra tính liên tục 2 chiều của (prefix, seq_num) segment:
                    # Chỉ coi là mạch phim liên tục nếu cùng prefix định danh và số thứ tự nối tiếp (+1).
                    first_idx = g[0]
                    last_idx = g[-1]
                    is_continuous_movie = False
                    if first_idx > 0 and _is_seq_continuous(
                        segments[first_idx - 1]['uri'], segments[first_idx]['uri']
                    ):
                        is_continuous_movie = True
                    if not is_continuous_movie and last_idx + 1 < len(segments) and _is_seq_continuous(
                        segments[last_idx]['uri'], segments[last_idx + 1]['uri']
                    ):
                        is_continuous_movie = True
                    if not is_continuous_movie:
                        heuristic.update(g)
            removed = sum(max(0.0, segments[i]['duration']) for i in heuristic - strong)
            if removed / total_duration > MAX_REMOVED_RATIO:
                heuristic = set()

    return strong | heuristic


def _key_tag_of(tags):
    last = None
    for t in tags:
        if t.startswith('#EXT-X-KEY'):
            last = t
    return last


# Known KKPhim / ad-injecting upstream HLS host fragments where `/convertv\d+/` stripping applies automatically
_KKPHIM_HLS_HOST_MARKERS = (
    'phim1280',
    'phimapi',
    'kkphim',
    'phimimg',
    'opstream',
    'streamc',
)


def _is_kkphim_hls_host(url: str) -> bool:
    try:
        host = (urlparse(str(url or '')).hostname or '').strip().lower()
        return any(marker in host for marker in _KKPHIM_HLS_HOST_MARKERS)
    except Exception:
        return False


def _should_strip_convert(source_m3u8_url: str, segments: list[dict], profile: str = 'auto') -> bool:
    """
    Determine whether `/convert(?:v\\d+)?/` path restoration should run:
    - `profile == 'none'` -> ALWAYS False (never mutate non-KKPhim segment URLs).
    - `profile == 'kkphim'` -> ALWAYS True.
    - `profile == 'auto'`:
      * True for known KKPhim/ad-injecting HLS hosts.
      * False if `source_m3u8_url` itself legitimately lives under `/convert/` (e.g. `.../convert/index.m3u8`).
      * True if the playlist contains versioned KKPhim `/convertv\\d+/` segments OR a minority
        discontinuity-flanked `/convert/` block while the dominant movie lives outside `/convert/`.
      * False for non-KKPhim hosts whose normal segments legitimately use `/convert/` in their path!
    """
    prof = normalize_hls_ad_filter_profile(profile)
    if prof == 'none':
        return False
    if prof in ('kkphim', 'kkphim_strict', 'aggressive'):
        return True

    if _is_kkphim_hls_host(source_m3u8_url):
        return True

    src_path = (urlparse(str(source_m3u8_url or '')).path or '').lower()
    if re.search(r'/convert(?:v\d+)?/', src_path):
        return False

    if not segments:
        return False

    has_versioned_convert = any(
        re.search(r'(?:^|/)convertv\d+/', s.get('uri', ''), re.IGNORECASE)
        for s in segments
    )
    if has_versioned_convert:
        return True

    convert_count = sum(1 for s in segments if _is_convert_uri(s.get('uri', '')))
    if convert_count == 0:
        return False

    # Minority discontinuity-flanked /convert/ block inside a larger non-convert movie (KKPhim pattern)
    non_convert_count = len(segments) - convert_count
    has_discontinuity = any(bool(s.get('discontinuity_before')) for s in segments)
    return bool(has_discontinuity and non_convert_count > convert_count)


def _is_convert_uri(uri: str) -> bool:
    return bool(re.search(r'(?:^|/)convert(?:v\d+)?/', uri, re.IGNORECASE))


def _restore_convert_uri(uri: str) -> str:
    cleaned = re.sub(r'/convert(?:v\d+)?/', '/', uri, flags=re.IGNORECASE)
    return re.sub(r'^convert(?:v\d+)?/', '', cleaned, flags=re.IGNORECASE)


def _rewrite_key_tag(key_tag: str, source_m3u8_url: str, rewrite_to_proxy: bool = True) -> str:
    """Viết lại URI trong thẻ #EXT-X-KEY qua /api/clean-m3u8/key/?token=... (chỉ ký sau khi kiểm tra is_safe_public_url)."""
    if not key_tag or not key_tag.startswith('#EXT-X-KEY'):
        return key_tag
    m = re.search(r'URI=["\']([^"\']+)["\']', key_tag)
    if not m:
        return key_tag
    raw_key_uri = m.group(1)
    abs_key_url = urljoin(source_m3u8_url, raw_key_uri)
    if rewrite_to_proxy:
        try:
            from core.services.security import encrypt_stream_url, is_safe_public_url
            if is_safe_public_url(abs_key_url):
                enc = encrypt_stream_url(abs_key_url)
                new_uri = f"/api/clean-m3u8/key/?token={enc}"
            else:
                new_uri = abs_key_url
        except Exception:
            new_uri = abs_key_url
    else:
        new_uri = abs_key_url
    return re.sub(r'URI=["\'][^"\']+["\']', lambda _: f'URI="{new_uri}"', key_tag)


def _rewrite_map_tag(map_tag: str, source_m3u8_url: str) -> str:
    """Viết lại URI tương đối trong thẻ #EXT-X-MAP thành đường dẫn tuyệt đối."""
    if not map_tag or not map_tag.startswith('#EXT-X-MAP'):
        return map_tag
    m = re.search(r'URI=["\']([^"\']+)["\']', map_tag)
    if not m:
        return map_tag
    raw_map_uri = m.group(1)
    abs_map_url = urljoin(source_m3u8_url, raw_map_uri)
    return re.sub(r'URI=["\'][^"\']+["\']', lambda _: f'URI="{abs_map_url}"', map_tag)


def clean_media_m3u8(
    content: str,
    source_m3u8_url: str,
    rewrite_key: bool = True,
    profile: str = 'auto',
) -> str:
    """
    Làm sạch Media Playlist: loại đúng các khối quảng cáo, ghép liền mạch phần phim trước/sau
    và KHÔNG làm mất bất kỳ giây phim nào không có dấu hiệu quảng cáo.
    - Hỗ trợ `profile` theo từng ServerNode/Adapter:
      * `'none'`: giữ nguyên playlist (chỉ chuẩn hóa URI tuyệt đối & KEY/MAP), không cắt segment hay xóa `/convert/`.
      * `'kkphim'`: áp dụng đầy đủ bộ lọc quảng cáo & khôi phục `/convert(?:v\\d+)?/` của KKPhim.
      * `'auto'`: chỉ khôi phục `/convert(?:v\\d+)?/` cho host KKPhim hoặc khi khớp mẫu chèn KKPhim,
        không làm hỏng các host HLS bên thứ 3 vốn dùng `/convert/` làm thư mục phân đoạn hợp lệ.
    """
    header_lines, segments, footer_lines = parse_media_playlist(content, source_m3u8_url)
    if not segments:
        return '\n'.join(header_lines + footer_lines) if (header_lines or footer_lines) else content

    clean_profile = normalize_hls_ad_filter_profile(profile)
    if clean_profile == 'none':
        ad_indexes = set()
        strip_convert = False
    else:
        ad_indexes = detect_ad_segment_indexes(segments, profile=clean_profile)
        if len(ad_indexes) >= len(segments):
            ad_indexes = set()
        strip_convert = _should_strip_convert(source_m3u8_url, segments, profile=clean_profile)

    output = [_rewrite_map_tag(h, source_m3u8_url) if h.startswith('#EXT-X-MAP') else h for h in header_lines]
    emitted_key = None  # Trạng thái mã hóa hiện hành của các segment đã phát ra (None == METHOD=NONE)
    active_source_key = None  # Trạng thái #EXT-X-KEY hiệu lực trên luồng nguồn (bảo toàn xuyên qua segment QC bị cắt)
    active_source_map = None  # Trạng thái #EXT-X-MAP hiệu lực (bảo toàn fMP4 init segment xuyên qua segment QC bị cắt)
    emitted_map = None
    pending_discontinuity = False
    emitted_count = 0
    prev_was_convert = False
    last_kept_seg = None
    skipped_ad_since_last_kept = False

    for idx, seg in enumerate(segments):
        seg_key = _key_tag_of(seg['tags'])
        if seg_key is not None:
            active_source_key = seg_key
        for t in seg['tags']:
            if t.startswith('#EXT-X-MAP'):
                active_source_map = t
        if idx in ad_indexes:
            pending_discontinuity = True
            prev_was_convert = False
            skipped_ad_since_last_kept = True
            continue

        is_convert = strip_convert and _is_convert_uri(seg['uri'])
        if is_convert:
            seg_uri = _restore_convert_uri(seg['uri'])
            seg_disc = False
        else:
            seg_uri = seg['uri']
            seg_disc = False if prev_was_convert else seg['discontinuity_before']

        if skipped_ad_since_last_kept and last_kept_seg is not None:
            prev_clean_uri = _restore_convert_uri(last_kept_seg['uri']) if strip_convert else last_kept_seg['uri']
            curr_clean_uri = _restore_convert_uri(seg['uri']) if strip_convert else seg['uri']
            if _segment_dir(prev_clean_uri) == _segment_dir(curr_clean_uri):
                pending_discontinuity = False
                seg_disc = False

        if (seg_disc or pending_discontinuity) and emitted_count > 0:
            if output[-1] != '#EXT-X-DISCONTINUITY':
                output.append('#EXT-X-DISCONTINUITY')
        pending_discontinuity = False
        prev_was_convert = is_convert
        last_kept_seg = seg
        skipped_ad_since_last_kept = False

        other_tags = []
        for t in seg['tags']:
            if t.startswith('#EXT-X-KEY') or t.startswith('#EXT-X-MAP'):
                continue
            else:
                other_tags.append(t)

        if active_source_map is not None:
            rewritten_map = _rewrite_map_tag(active_source_map, source_m3u8_url)
            if rewritten_map != emitted_map:
                output.append(rewritten_map)
                emitted_map = rewritten_map

        effective_key = active_source_key
        if effective_key is not None:
            rewritten_key = _rewrite_key_tag(effective_key, source_m3u8_url, rewrite_to_proxy=rewrite_key)
            normalized = None if 'method=none' in effective_key.lower() else rewritten_key
            if normalized != emitted_key:
                output.append(rewritten_key)
                emitted_key = normalized
        output.extend(other_tags)
        output.append(seg['inf'])
        output.append(seg_uri)
        emitted_count += 1

    output.extend(footer_lines)
    return '\n'.join(output)


def clean_m3u8_manifest_text(
    content: str,
    source_m3u8_url: str = '',
    rewrite_key: bool = False,
    profile: str = 'auto',
) -> str:
    """
    Helper lọc sạch các phân đoạn quảng cáo trong manifest .m3u8 cho v1_stream_manifest_proxy.
    Hỗ trợ cả profile đầy đủ (`auto`, `kkphim`, `kkphim_strict`, `aggressive`, `none`)
    và mã rút gọn (`kk`, `ks`, `ag`, `no`).
    """
    return clean_media_m3u8(
        content,
        source_m3u8_url,
        rewrite_key=rewrite_key,
        profile=normalize_hls_ad_filter_profile(profile),
    )
