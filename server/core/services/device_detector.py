"""
Zero-Dependency Device, OS & Browser Telemetry Detector (Pure Python stdlib).

Combines HTTP Client Hints (`Sec-CH-UA*`) with `User-Agent` parsing, prioritized
for Vietnamese traffic (`Cốc Cốc` #1, `Edge`, `Opera`, `Samsung Internet`,
`Chrome`, `Firefox`, `Safari`) and honest Apple iOS identification without
fabricating chip names or iPhone/iPad generation numbers.
"""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from typing import Any

# Pre-compiled regex patterns (module-level for zero per-request compilation cost)
_CH_BRAND_RE = re.compile(r'"([^"]+)"\s*;\s*v="([^"]*)"')
_GREASE_BRAND_RE = re.compile(r'not[_\s()/?;-]*a[_\s()/?;-]*brand', re.IGNORECASE)

_UA_COC_COC_RE = re.compile(r'(?:coc_coc_browser|coccoc)[/ ]?([\d.]+)?', re.IGNORECASE)
_UA_EDGE_RE = re.compile(r'(?:EdgA|EdgiOS|Edge|Edg)/([\d.]+)', re.IGNORECASE)
_UA_OPERA_RE = re.compile(r'(?:OPR|OPiOS|OPT|Opera)/([\d.]+)', re.IGNORECASE)
_UA_OPERA_ALT_RE = re.compile(r'\bOpera\b.*?Version/([\d.]+)', re.IGNORECASE)
_UA_SAMSUNG_RE = re.compile(r'SamsungBrowser/([\d.]+)', re.IGNORECASE)
_UA_CHROME_RE = re.compile(r'(?:Chrome|CriOS)/([\d.]+)', re.IGNORECASE)
_UA_FIREFOX_RE = re.compile(r'(?:Firefox|FxiOS)/([\d.]+)', re.IGNORECASE)
_UA_SAFARI_RE = re.compile(r'Safari/([\d.]+)', re.IGNORECASE)
_UA_SAFARI_VER_RE = re.compile(r'Version/([\d.]+)', re.IGNORECASE)

_UA_IOS_VER_RE = re.compile(r'(?:iPhone|CPU|iPad|iPod)\s+(?:OS\s+)?([\d_]+)\s+like Mac OS X', re.IGNORECASE)
_UA_ANDROID_VER_RE = re.compile(r'Android\s+([\d.]+)', re.IGNORECASE)
_UA_ANDROID_MODEL_RE = re.compile(r'Android[^;)]*;\s*([^;)]+?)\s+Build/', re.IGNORECASE)
_UA_WINDOWS_NT_RE = re.compile(r'Windows NT\s+([\d.]+)', re.IGNORECASE)
_UA_MAC_VER_RE = re.compile(r'Mac OS X\s+([\d_.]+)', re.IGNORECASE)
_UA_TIZEN_VER_RE = re.compile(r'Tizen[/ ]([\d.]+)', re.IGNORECASE)
_UA_WEBOS_VER_RE = re.compile(r'(?:web0S|webOS).*?(?:Linux|SmartTV|Version)?[/ ]*([\d.]+)?', re.IGNORECASE)

_SMART_TV_KEYWORDS = (
    'smart-tv',
    'smarttv',
    'googletv',
    'google tv',
    'appletv',
    'hbbtv',
    'netcast',
    'viera',
    'tizen',
    'webos',
    'web0s',
    'bravia',
    'mibox',
    'android tv',
    'crkey',
)
_FIRE_TV_RE = re.compile(r'\bAFT[A-Z0-9]{1,8}\b')

_WINDOWS_NT_MAP = {
    '10.0': '10',
    '6.3': '8.1',
    '6.2': '8',
    '6.1': '7',
    '6.0': 'Vista',
    '5.1': 'XP',
}


def _clean_header_str(value: Any, max_len: int = 256) -> str:
    if value is None:
        return ''
    text = str(value).strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        text = text[1:-1].strip()
    return text[:max_len]


def _read_request_header(request: Any, header_name: str, meta_key: str, max_len: int = 256) -> str:
    if request is None:
        return ''
    headers = getattr(request, 'headers', None)
    if headers is not None:
        try:
            val = headers.get(header_name)
            if val:
                return _clean_header_str(val, max_len=max_len)
        except Exception:
            pass
    meta = getattr(request, 'META', None)
    if isinstance(meta, dict):
        val = meta.get(meta_key)
        if val:
            return _clean_header_str(val, max_len=max_len)
    return ''


def _parse_ch_brands(sec_ch_ua: str) -> list[tuple[str, str]]:
    """Extract real (non-GREASE) brand/version pairs from `Sec-CH-UA*`."""
    if not sec_ch_ua:
        return []
    brands: list[tuple[str, str]] = []
    for raw_brand, raw_ver in _CH_BRAND_RE.findall(sec_ch_ua):
        brand = raw_brand.strip()
        if not brand or _GREASE_BRAND_RE.search(brand):
            continue
        brands.append((brand, raw_ver.strip()[:30]))
    return brands


def _find_ch_brand(ch_brands: list[tuple[str, str]], *needles: str) -> tuple[bool, str]:
    for brand, ver in ch_brands:
        b_low = brand.lower()
        for needle in needles:
            if needle in b_low:
                return True, ver
    return False, ''


def _norm_ver(ver: str, max_len: int = 30) -> str:
    cleaned = ver.strip().replace('_', '.')
    return cleaned[:max_len]


def _detect_browser(ua: str, ch_brands: list[tuple[str, str]]) -> tuple[str, str]:
    """
    Detect browser & version using strict priority order:
    Cốc Cốc (#1 VN) -> Edge -> Opera -> Samsung Internet -> Chrome -> Firefox -> Safari.
    Checks BOTH Client Hints and User-Agent per priority tier before moving lower.
    """
    # 1. Cốc Cốc (#1 VN browser — must precede Chrome/Chromium checks)
    ch_match, ch_ver = _find_ch_brand(ch_brands, 'cốc cốc', 'coc coc', 'coccoc')
    ua_m = _UA_COC_COC_RE.search(ua)
    if ua_m or ch_match:
        ver = _norm_ver((ua_m.group(1) if ua_m and ua_m.group(1) else '') or ch_ver)
        return 'Cốc Cốc', ver

    # 2. Microsoft Edge
    ch_match, ch_ver = _find_ch_brand(ch_brands, 'microsoft edge', 'edge')
    ua_m = _UA_EDGE_RE.search(ua)
    if ua_m or ch_match:
        ver = _norm_ver((ua_m.group(1) if ua_m else '') or ch_ver)
        return 'Edge', ver

    # 3. Opera
    ch_match, ch_ver = _find_ch_brand(ch_brands, 'opera')
    ua_m = _UA_OPERA_RE.search(ua) or _UA_OPERA_ALT_RE.search(ua)
    if ua_m or ch_match:
        ver = _norm_ver((ua_m.group(1) if ua_m else '') or ch_ver)
        return 'Opera', ver

    # 4. Samsung Internet
    ch_match, ch_ver = _find_ch_brand(ch_brands, 'samsung internet')
    ua_m = _UA_SAMSUNG_RE.search(ua)
    if ua_m or ch_match:
        ver = _norm_ver((ua_m.group(1) if ua_m else '') or ch_ver)
        return 'Samsung Internet', ver

    # 5. Google Chrome / Chromium
    ch_match, ch_ver = _find_ch_brand(ch_brands, 'google chrome', 'chromium')
    ua_m = _UA_CHROME_RE.search(ua)
    if ua_m or ch_match:
        ver = _norm_ver((ua_m.group(1) if ua_m else '') or ch_ver)
        return 'Chrome', ver

    # 6. Mozilla Firefox
    ch_match, ch_ver = _find_ch_brand(ch_brands, 'firefox')
    ua_m = _UA_FIREFOX_RE.search(ua)
    if ua_m or ch_match:
        ver = _norm_ver((ua_m.group(1) if ua_m else '') or ch_ver)
        return 'Firefox', ver

    # 7. Apple Safari (keep honest Version/X.Y rather than WebKit build number)
    ch_match, ch_ver = _find_ch_brand(ch_brands, 'safari')
    ua_m = _UA_SAFARI_RE.search(ua)
    if ua_m or ch_match or (('iphone' in ua.lower() or 'ipad' in ua.lower()) and 'applewebkit' in ua.lower()):
        ver_m = _UA_SAFARI_VER_RE.search(ua)
        ver = _norm_ver((ver_m.group(1) if ver_m else '') or ch_ver)
        return 'Safari', ver

    return ('Unknown' if not ua and not ch_brands else 'Other'), ''


def _map_windows_ch_version(platform_version: str) -> str:
    if not platform_version:
        return ''
    parts = platform_version.split('.')
    try:
        major = int(parts[0])
    except (ValueError, IndexError):
        return ''
    if major >= 13:
        return '11'
    if 1 <= major <= 12:
        return '10'
    if major == 0 and len(parts) > 1:
        try:
            minor = int(parts[1])
        except ValueError:
            return ''
        if minor >= 3:
            return '8.1'
        if minor == 2:
            return '8'
        if minor == 1:
            return '7'
    return ''


def _detect_os_and_device(
    ua: str,
    ch_platform: str,
    ch_platform_version: str,
    ch_model: str,
    ch_mobile: str,
) -> tuple[str, str, str, str]:
    """Return `(os_name, os_version, device_type, device_model)` cleanly and honestly."""
    if not ua and not ch_platform and not ch_model and not ch_mobile:
        return 'Unknown', '', 'unknown', ''

    ua_low = ua.lower()
    plat_low = ch_platform.lower()

    # --- 1. Apple iOS (iPhone / iPad / iPod) - honest detection only ---
    if 'iphone' in ua_low or 'ipad' in ua_low or 'ipod' in ua_low or plat_low in ('ios', 'ipados'):
        ver_m = _UA_IOS_VER_RE.search(ua)
        ios_ver = _norm_ver(ver_m.group(1) if ver_m else _norm_ver(ch_platform_version))
        # Shorten e.g. 17.5.1 or keep clean major.minor(.patch) up to 30 chars
        if 'ipad' in ua_low or plat_low == 'ipados':
            return 'iOS', ios_ver, 'tablet', 'iPad'
        if 'ipod' in ua_low:
            return 'iOS', ios_ver, 'mobile', 'iPod touch'
        return 'iOS', ios_ver, 'mobile', 'iPhone'

    # --- 2. Smart TVs (check before generic Android/Linux) ---
    is_fire_tv = bool(_FIRE_TV_RE.search(ua))
    is_smart_tv = is_fire_tv or any(kw in ua_low for kw in _SMART_TV_KEYWORDS)
    if is_smart_tv:
        model = ch_model[:100] if ch_model else ''
        if 'tizen' in ua_low:
            m = _UA_TIZEN_VER_RE.search(ua)
            return 'Tizen', _norm_ver(m.group(1) if m and m.group(1) else ''), 'smart_tv', model or 'Samsung Smart TV'
        if 'webos' in ua_low or 'web0s' in ua_low:
            m = _UA_WEBOS_VER_RE.search(ua)
            return 'webOS', _norm_ver(m.group(1) if m and m.group(1) else ''), 'smart_tv', model or 'LG Smart TV'
        if 'appletv' in ua_low:
            return 'tvOS', '', 'smart_tv', model or 'Apple TV'
        if is_fire_tv or 'googletv' in ua_low or 'google tv' in ua_low or 'android tv' in ua_low or 'bravia' in ua_low or 'mibox' in ua_low or 'crkey' in ua_low:
            if not model:
                ftv_m = _FIRE_TV_RE.search(ua)
                if ftv_m:
                    model = ftv_m.group(0)[:100]
                elif 'bravia' in ua_low:
                    model = 'Sony BRAVIA'
                elif 'mibox' in ua_low:
                    model = 'Xiaomi Mi Box'
                elif 'crkey' in ua_low:
                    model = 'Chromecast'
            and_m = _UA_ANDROID_VER_RE.search(ua)
            return 'Android TV', _norm_ver(and_m.group(1) if and_m else ''), 'smart_tv', model[:100]
        return 'SmartTV OS', '', 'smart_tv', model[:100]

    # --- 3. Android (Mobile vs Tablet, honoring Client Hints Model without UA 'K' placeholder) ---
    if plat_low == 'android' or 'android' in ua_low:
        and_ver_m = _UA_ANDROID_VER_RE.search(ua)
        os_ver = _norm_ver(ch_platform_version or (and_ver_m.group(1) if and_ver_m else ''))
        model = ch_model.strip()[:100] if ch_model else ''
        if not model:
            mod_m = _UA_ANDROID_MODEL_RE.search(ua)
            if mod_m:
                cand = mod_m.group(1).strip()
                # Ignore Android 13+ UA-reduction placeholder 'K' and WebView marker 'wv'
                if cand and cand.upper() != 'K' and cand.lower() != 'wv':
                    model = cand[:100]

        is_mobile_ch = ch_mobile == '?1'
        is_non_mobile_ch = ch_mobile == '?0'
        if 'tablet' in ua_low or 'silk' in ua_low or 'playbook' in ua_low:
            dev_type = 'tablet'
        elif 'mobile' in ua_low or is_mobile_ch:
            dev_type = 'mobile'
        elif is_non_mobile_ch or 'android' in ua_low:
            # Android without "Mobile" token or explicitly Sec-CH-UA-Mobile: ?0 is Tablet
            dev_type = 'tablet'
        else:
            dev_type = 'mobile'

        return 'Android', os_ver, dev_type, model

    # --- 4. Windows ---
    if plat_low == 'windows' or 'windows' in ua_low:
        os_ver = _map_windows_ch_version(ch_platform_version)
        if not os_ver:
            nt_m = _UA_WINDOWS_NT_RE.search(ua)
            if nt_m:
                os_ver = _WINDOWS_NT_MAP.get(nt_m.group(1), nt_m.group(1))
        dev_type = 'tablet' if ('tablet' in ua_low) else ('mobile' if ('windows phone' in ua_low or ch_mobile == '?1') else 'desktop')
        return 'Windows', _norm_ver(os_ver), dev_type, ch_model[:100]

    # --- 5. macOS ---
    if plat_low == 'macos' or 'mac os x' in ua_low or 'macintosh' in ua_low:
        mac_m = _UA_MAC_VER_RE.search(ua)
        os_ver = _norm_ver(ch_platform_version or (mac_m.group(1) if mac_m else ''))
        return 'macOS', os_ver, 'desktop', ch_model[:100]

    # --- 6. ChromeOS / Linux ---
    if plat_low == 'chrome os' or plat_low == 'chromeos' or 'cros' in ua_low:
        return 'ChromeOS', _norm_ver(ch_platform_version), 'desktop', ch_model[:100]

    if plat_low == 'linux' or 'linux' in ua_low or 'x11' in ua_low:
        if 'ubuntu' in ua_low:
            os_name = 'Ubuntu'
        elif 'fedora' in ua_low:
            os_name = 'Fedora'
        else:
            os_name = 'Linux'
        dev_type = 'mobile' if (ch_mobile == '?1' or 'mobile' in ua_low) else 'desktop'
        return os_name, _norm_ver(ch_platform_version), dev_type, ch_model[:100]

    # --- 7. Generic Mobile / Tablet fallback ---
    if 'tablet' in ua_low or 'playbook' in ua_low or 'silk' in ua_low:
        return ch_platform or 'Other', _norm_ver(ch_platform_version), 'tablet', ch_model[:100]
    if 'mobile' in ua_low or 'blackberry' in ua_low or 'iemobile' in ua_low or ch_mobile == '?1':
        return ch_platform or 'Other', _norm_ver(ch_platform_version), 'mobile', ch_model[:100]

    return (ch_platform or 'Other')[:50], _norm_ver(ch_platform_version), 'unknown', ch_model[:100]


@lru_cache(maxsize=8192)
def _parse_device_cached(
    ua: str,
    sec_ch_ua: str,
    sec_ch_ua_platform: str,
    sec_ch_ua_platform_version: str,
    sec_ch_ua_model: str,
    sec_ch_ua_mobile: str,
) -> tuple[str, str, str, str, str, str, str]:
    """
    LRU-cached core parser returning an immutable tuple so callers cannot mutate cached state.
    Fields: (browser, browser_version, os, os_version, device_type, device_model, summary)
    """
    ch_brands = _parse_ch_brands(sec_ch_ua)
    browser, browser_version = _detect_browser(ua, ch_brands)
    os_name, os_version, device_type, device_model = _detect_os_and_device(
        ua=ua,
        ch_platform=sec_ch_ua_platform,
        ch_platform_version=sec_ch_ua_platform_version,
        ch_model=sec_ch_ua_model,
        ch_mobile=sec_ch_ua_mobile,
    )
    info = {
        'browser': browser[:50],
        'browser_version': browser_version[:30],
        'os': os_name[:50],
        'os_version': os_version[:30],
        'device_type': device_type[:20],
        'device_model': device_model[:100],
    }
    summary = format_device_summary(info)
    return (
        info['browser'],
        info['browser_version'],
        info['os'],
        info['os_version'],
        info['device_type'],
        info['device_model'],
        summary,
    )


def format_device_summary(device_info: dict[str, Any]) -> str:
    """Build a concise human-readable device summary (<=160 chars) for UserProfile/Admin UI."""
    browser = str(device_info.get('browser') or 'Unknown').strip()
    browser_ver = str(device_info.get('browser_version') or '').strip()
    os_name = str(device_info.get('os') or 'Unknown').strip()
    os_ver = str(device_info.get('os_version') or '').strip()
    device_type = str(device_info.get('device_type') or 'unknown').strip()
    device_model = str(device_info.get('device_model') or '').strip()

    major_bver = browser_ver.split('.')[0] if browser_ver else ''
    browser_part = f"{browser} {major_bver}".strip() if major_bver else browser

    if os_name == 'iOS' and device_model in ('iPhone', 'iPad', 'iPod touch'):
        os_label = f"iOS {os_ver}".strip() if os_ver else 'iOS'
        device_part = f"{device_model} ({os_label})"
    else:
        os_label = f"{os_name} {os_ver}".strip() if os_ver else os_name
        type_label = {
            'desktop': 'Desktop',
            'mobile': 'Mobile',
            'tablet': 'Tablet',
            'smart_tv': 'Smart TV',
        }.get(device_type, 'Device')
        if device_model:
            device_part = f"{device_model} ({os_label})" if os_label else device_model
        else:
            device_part = f"{type_label} ({os_label})" if os_label else type_label

    return f"{browser_part} · {device_part}"[:160]


def parse_device_telemetry(
    request: Any = None,
    *,
    user_agent: str = '',
    sec_ch_ua: str = '',
    sec_ch_ua_platform: str = '',
    sec_ch_ua_platform_version: str = '',
    sec_ch_ua_model: str = '',
    sec_ch_ua_mobile: str = '',
) -> dict[str, str]:
    """
    Parse device, OS, and browser telemetry from a Django/DRF request or explicit headers.
    Uses bounded `@lru_cache(maxsize=8192)` and always returns a fresh dict copy.
    """
    ua = _clean_header_str(user_agent, max_len=512) or _read_request_header(
        request, 'User-Agent', 'HTTP_USER_AGENT', max_len=512
    )
    ch_full = _read_request_header(
        request, 'Sec-CH-UA-Full-Version-List', 'HTTP_SEC_CH_UA_FULL_VERSION_LIST', max_len=256
    )
    ch_ua = _clean_header_str(sec_ch_ua, max_len=256) or ch_full or _read_request_header(
        request, 'Sec-CH-UA', 'HTTP_SEC_CH_UA', max_len=256
    )
    ch_plat = _clean_header_str(sec_ch_ua_platform, max_len=64) or _read_request_header(
        request, 'Sec-CH-UA-Platform', 'HTTP_SEC_CH_UA_PLATFORM', max_len=64
    )
    ch_plat_ver = _clean_header_str(sec_ch_ua_platform_version, max_len=64) or _read_request_header(
        request, 'Sec-CH-UA-Platform-Version', 'HTTP_SEC_CH_UA_PLATFORM_VERSION', max_len=64
    )
    ch_model = _clean_header_str(sec_ch_ua_model, max_len=100) or _read_request_header(
        request, 'Sec-CH-UA-Model', 'HTTP_SEC_CH_UA_MODEL', max_len=100
    )
    ch_mobile = _clean_header_str(sec_ch_ua_mobile, max_len=16) or _read_request_header(
        request, 'Sec-CH-UA-Mobile', 'HTTP_SEC_CH_UA_MOBILE', max_len=16
    )

    browser, browser_version, os_name, os_version, device_type, device_model, summary = _parse_device_cached(
        ua,
        ch_ua,
        ch_plat,
        ch_plat_ver,
        ch_model,
        ch_mobile,
    )
    return {
        'browser': browser,
        'browser_version': browser_version,
        'os': os_name,
        'os_version': os_version,
        'device_type': device_type,
        'device_model': device_model,
        'summary': summary,
    }


def build_session_fingerprint(user_id: Any, ip_address: str, device_info: dict[str, Any]) -> str:
    """Build deterministic 64-char SHA-256 session fingerprint for UserDeviceSession deduplication."""
    raw = '|'.join([
        str(user_id),
        str(ip_address or '').strip(),
        str(device_info.get('device_type') or ''),
        str(device_info.get('os') or ''),
        str(device_info.get('os_version') or ''),
        str(device_info.get('browser') or ''),
        str(device_info.get('device_model') or ''),
    ])
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


# Convenience alias exposing cache diagnostics directly on parse_device_telemetry if inspected
parse_device_telemetry.cache_info = _parse_device_cached.cache_info  # type: ignore[attr-defined]
parse_device_telemetry.cache_clear = _parse_device_cached.cache_clear  # type: ignore[attr-defined]
