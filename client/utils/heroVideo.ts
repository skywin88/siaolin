export type HeroVideoSource =
    | { kind: 'youtube'; videoId: string; url: string }
    | { kind: 'bunny'; libraryId: string; videoId: string; url: string; embedUrl: string }
    | { kind: 'hls'; url: string }
    | { kind: 'video'; url: string }
    | { kind: 'embed'; url: string; embedUrl: string }

export const YOUTUBE_ID_REGEX = /^[a-zA-Z0-9_-]{11}$/
const HERO_TIME_STORAGE_PREFIX = 'hero_time_'
const BLOCKED_SCHEME_REGEX = /^(?:javascript|data|vbscript|file|blob):/i
const UNSAFE_URL_CHARS_REGEX = /[\u0000-\u001F\u007F<>"'`\s\\]/
const DIRECT_VIDEO_EXT_REGEX = /\.(?:mp4|webm|mov|m4v)$/i
const DIRECT_VIDEO_PATTERN_REGEX = /\.(?:mp4|webm|mov|m4v)(?:$|[/?#&])/i
const HLS_PATTERN_REGEX = /\.m3u8(?:$|[/?#&])/i
const INTERNAL_DEV_HOSTS = new Set(['localhost', '127.0.0.1', '0.0.0.0', 'backend'])
const LOCALHOST_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]'])

const BUNNY_HOSTS = new Set([
    'player.mediadelivery.net',
    'iframe.mediadelivery.net',
    'video.bunnycdn.com',
])

/**
 * Trích xuất an toàn URL nguồn phát src="..." từ mã nhúng <iframe ...></iframe>
 * Chặn hoàn toàn script, javascript:, data:, vbscript: và srcdoc
 */
export function extractSafeIframeSrc(raw?: string | null): string | null {
    if (!raw || typeof raw !== 'string') return null
    const trimmed = raw.trim()
    if (!trimmed) return null

    // Nếu không chứa thẻ iframe thì trả về null (để xử lý như URL thông thường)
    if (!/<iframe[\s>]/i.test(trimmed)) {
        return null
    }

    // Chặn tiêm mã độc nguy hiểm
    if (
        /<script[\s>]/i.test(trimmed) ||
        /\b(?:javascript|data|vbscript):/i.test(trimmed) ||
        /\bsrcdoc\s*=/i.test(trimmed)
    ) {
        return null
    }

    const match = trimmed.match(/<iframe\b[^>]*?(?:^|\s)src\s*=\s*(?:"([^"]+)"|'([^']+)')[^>]*>/i)
    const src = match ? (match[1] || match[2] || '').trim() : ''
    if (!src) return null

    // Unescape basic HTML entities
    const unescaped = src
        .replace(/&amp;/g, '&')
        .replace(/&#38;/g, '&')
        .replace(/&quot;/g, '"')
        .replace(/&#34;/g, '"')
        .replace(/&apos;/g, "'")
        .replace(/&#39;/g, "'")
        .trim()

    if (BLOCKED_SCHEME_REGEX.test(unescaped) || UNSAFE_URL_CHARS_REGEX.test(unescaped)) {
        return null
    }

    return unescaped
}

/**
 * Nhận diện và chuẩn hóa URL video Bunny.net (Bunny Stream)
 * Tự động chuyển đổi dạng /play/{libraryId}/{videoId} thành /embed/{libraryId}/{videoId}
 * kèm các query parameters tối ưu cho Hero Banner (autoplay=true, loop=true, preload=true, responsive=true)
 */
export function parseBunnyStreamUrl(rawUrl?: string | null): {
    libraryId: string
    videoId: string
    url: string
    embedUrl: string
} | null {
    if (!rawUrl || typeof rawUrl !== 'string') return null
    let trimmed = rawUrl.trim()
    if (!trimmed || BLOCKED_SCHEME_REGEX.test(trimmed) || UNSAFE_URL_CHARS_REGEX.test(trimmed)) {
        return null
    }

    if (trimmed.startsWith('//')) {
        trimmed = `https:${trimmed}`
    } else if (!/^https?:\/\//i.test(trimmed)) {
        if (trimmed.includes('mediadelivery.net') || trimmed.includes('video.bunnycdn.com')) {
            trimmed = `https://${trimmed}`
        } else {
            return null
        }
    }

    let parsed: URL
    try {
        parsed = new URL(trimmed)
    } catch {
        return null
    }

    const host = parsed.hostname.toLowerCase()
    if (!BUNNY_HOSTS.has(host) && !host.endsWith('.mediadelivery.net')) {
        return null
    }

    // Pattern: /(?:play|embed)/{libraryId}/{videoId}
    const match = parsed.pathname.match(/^\/(?:play|embed)\/([0-9a-zA-Z_-]+)\/([0-9a-fA-F-]+)/i)
    if (!match) return null

    const libraryId = match[1]
    const videoId = match[2]

    // Chuẩn hóa sang host iframe.mediadelivery.net với path /embed/...
    const canonicalHost = host === 'video.bunnycdn.com' ? 'iframe.mediadelivery.net' : host
    const embedBase = `https://${canonicalHost}/embed/${libraryId}/${videoId}`

    // Giữ hoặc bổ sung các query tối ưu cho banner
    const searchParams = new URLSearchParams(parsed.search)
    if (!searchParams.has('autoplay')) searchParams.set('autoplay', 'true')
    if (!searchParams.has('loop')) searchParams.set('loop', 'true')
    if (!searchParams.has('preload')) searchParams.set('preload', 'true')
    if (!searchParams.has('responsive')) searchParams.set('responsive', 'true')

    const embedUrl = `${embedBase}?${searchParams.toString()}`

    return {
        libraryId,
        videoId,
        url: embedUrl,
        embedUrl,
    }
}

const YOUTUBE_STANDARD_HOSTS = new Set([
    'youtube.com',
    'www.youtube.com',
    'm.youtube.com',
    'music.youtube.com',
])
const YOUTUBE_SHORT_HOSTS = new Set(['youtu.be', 'www.youtu.be'])
const YOUTUBE_NOCOOKIE_HOSTS = new Set(['youtube-nocookie.com', 'www.youtube-nocookie.com'])

export function isValidYouTubeId(id?: string | null): boolean {
    if (!id || typeof id !== 'string') return false
    return YOUTUBE_ID_REGEX.test(id.trim())
}

function isSafeLocalMediaPath(pathWithQuery: string): boolean {
    if (!pathWithQuery.startsWith('/media/') || pathWithQuery.startsWith('//')) {
        return false
    }
    const pathOnly = pathWithQuery.split(/[?#]/)[0]
    let decodedPath = pathOnly
    try {
        decodedPath = decodeURIComponent(pathOnly)
    } catch {
        return false
    }
    if (decodedPath.includes('..') || decodedPath.includes('\\')) {
        return false
    }
    return true
}

function classifySafeMediaPath(mediaUrl: string): HeroVideoSource | null {
    const lower = mediaUrl.toLowerCase()
    const pathOnly = lower.split(/[?#]/)[0]
    if (lower.includes('.m3u8')) {
        return { kind: 'hls', url: mediaUrl }
    }
    if (
        DIRECT_VIDEO_EXT_REGEX.test(pathOnly) ||
        (pathOnly.startsWith('/media/hero_previews/') &&
            pathOnly.length > '/media/hero_previews/'.length) ||
        (pathOnly.startsWith('/media/uploads/hero_videos/') &&
            pathOnly.length > '/media/uploads/hero_videos/'.length)
    ) {
        return { kind: 'video', url: mediaUrl }
    }
    return null
}

/**
 * Strictly extracts and validates an 11-character YouTube video ID from supported YouTube URLs or bare IDs.
 * Supports:
 * - https://youtu.be/{ID}?si=...
 * - https://www.youtube.com/watch?v={ID}&...
 * - https://www.youtube.com/shorts/{ID}
 * - https://www.youtube.com/embed/{ID}
 * - https://www.youtube-nocookie.com/embed/{ID}
 * - Protocol-less versions: youtu.be/{ID}?si=..., www.youtube.com/...
 * - Direct 11-char IDs: e.g. "OiR_lMNlJko" (^[a-zA-Z0-9_-]{11}$)
 * - Completely strips query params (?si=..., &t=...) and fragment identifiers
 * - Strictly validates with regex ^[a-zA-Z0-9_-]{11}$
 */
export function extractStrictYouTubeId(rawUrl?: string | null): string | null {
    if (!rawUrl || typeof rawUrl !== 'string') return null
    const trimmed = rawUrl.trim()
    if (!trimmed) return null

    // 1. Direct 11-character YouTube ID check (^[a-zA-Z0-9_-]{11}$)
    if (YOUTUBE_ID_REGEX.test(trimmed)) {
        return trimmed
    }

    // 2. Reject blocked schemes and dangerous characters (XSS/injection mitigation)
    if (BLOCKED_SCHEME_REGEX.test(trimmed) || UNSAFE_URL_CHARS_REGEX.test(trimmed)) {
        return null
    }

    // 3. Auto-normalize protocol if missing
    let urlToParse = trimmed
    if (urlToParse.startsWith('//')) {
        urlToParse = `https:${urlToParse}`
    } else if (/^(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be|youtube-nocookie\.com)\//i.test(urlToParse)) {
        urlToParse = `https://${urlToParse}`
    }

    if (!/^https?:\/\//i.test(urlToParse)) {
        return null
    }

    let parsed: URL
    try {
        parsed = new URL(urlToParse)
    } catch {
        return null
    }

    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        return null
    }

    const host = parsed.hostname.toLowerCase()
    const pathname = parsed.pathname
    let candidate: string | null = null

    if (YOUTUBE_SHORT_HOSTS.has(host)) {
        // e.g. youtu.be/{ID} or youtu.be/{ID}?si=...
        const segments = pathname.split('/').filter(Boolean)
        candidate = segments[0] || null
    } else if (YOUTUBE_STANDARD_HOSTS.has(host) || YOUTUBE_NOCOOKIE_HOSTS.has(host)) {
        if (pathname === '/watch' || pathname === '/watch/') {
            candidate = parsed.searchParams.get('v')
        } else {
            // e.g. /embed/{ID}, /shorts/{ID}, /v/{ID}, /live/{ID}
            const match = pathname.match(/^\/(?:embed|shorts|v|live)\/([^/?#]+)/i)
            candidate = match && match[1] ? match[1] : null
        }
    }

    if (!candidate) return null

    // 4. Strip any lingering query params, fragment identifiers, or whitespaces
    const cleanCandidate = candidate.trim().split(/[?#&]/)[0]
    return YOUTUBE_ID_REGEX.test(cleanCandidate) ? cleanCandidate : null
}

/**
 * Zero-Trust Hero video source parser.
 * Supports:
 * - Mã nhúng <iframe src="..."></iframe> (an toàn, lọc XSS)
 * - Bunny.net Stream (player.mediadelivery.net / iframe.mediadelivery.net / video.bunnycdn.com)
 * - YouTube videos (standard URLs, shorts, embeds, youtu.be, or direct IDs)
 * - Safe local /media/ paths
 * - Luồng HLS (.m3u8, bao gồm query tokens/CDN)
 * - Direct videos (.mp4, .webm, .mov, .m4v, bao gồm query tokens/CDN)
 * - Iframe Embed URL an toàn (https://.../embed/... hoặc https://.../player/...)
 * Strictly blocks javascript:, data:, vbscript:, file:, blob:, and invalid schemes.
 */
export function parseHeroVideoSource(rawUrl?: string | null): HeroVideoSource | null {
    if (!rawUrl || typeof rawUrl !== 'string') return null
    let trimmed = rawUrl.trim()
    if (!trimmed) return null

    let wasIframeInput = false
    // 0. Kiểm tra mã nhúng HTML <iframe ...>
    if (/<iframe[\s>]/i.test(trimmed)) {
        const extractedSrc = extractSafeIframeSrc(trimmed)
        if (!extractedSrc) return null
        trimmed = extractedSrc
        wasIframeInput = true
    }

    if (BLOCKED_SCHEME_REGEX.test(trimmed) || UNSAFE_URL_CHARS_REGEX.test(trimmed)) {
        return null
    }

    // 1. Bunny.net Stream check (/play/ hoặc /embed/)
    const bunny = parseBunnyStreamUrl(trimmed)
    if (bunny) {
        return {
            kind: 'bunny',
            libraryId: bunny.libraryId,
            videoId: bunny.videoId,
            url: bunny.embedUrl,
            embedUrl: bunny.embedUrl,
        }
    }

    // 2. YouTube check (supports bare 11-char ID and all YouTube URL formats)
    const ytVideoId = extractStrictYouTubeId(trimmed)
    if (ytVideoId) {
        return {
            kind: 'youtube',
            videoId: ytVideoId,
            url: `https://www.youtube.com/watch?v=${ytVideoId}`,
        }
    }

    // 3. Safe local /media/ path
    if (trimmed.startsWith('/media/')) {
        if (!isSafeLocalMediaPath(trimmed)) {
            return null
        }
        return classifySafeMediaPath(trimmed)
    }

    // 4. Normalize external URLs (auto-normalize protocol if missing)
    let normalized = trimmed
    if (normalized.startsWith('//')) {
        normalized = `https:${normalized}`
    } else if (!/^https?:\/\//i.test(normalized)) {
        if (normalized.includes('/') || normalized.includes('.')) {
            normalized = `https://${normalized}`
        } else {
            return null
        }
    }

    let parsed: URL
    try {
        parsed = new URL(normalized)
    } catch {
        return null
    }

    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        return null
    }

    const host = parsed.hostname.toLowerCase()

    // Normalize internal backend/localhost /media/ URLs to relative /media/ paths
    if (INTERNAL_DEV_HOSTS.has(host) && parsed.pathname.startsWith('/media/')) {
        const relMediaUrl = `${parsed.pathname}${parsed.search}`
        if (!isSafeLocalMediaPath(relMediaUrl)) {
            return null
        }
        return classifySafeMediaPath(relMediaUrl)
    }

    // 5. HLS (.m3u8 in path or query / CDN signed URLs) — upgrade external http:// to https://
    const lowerPath = parsed.pathname.toLowerCase()
    const searchValLower = parsed.search.toLowerCase()
    const searchParams = parsed.searchParams
    const isHls =
        HLS_PATTERN_REGEX.test(lowerPath) ||
        lowerPath.includes('.m3u8') ||
        searchParams.get('format') === 'm3u8' ||
        searchParams.get('type') === 'm3u8' ||
        (searchValLower.includes('.m3u8') &&
            (searchValLower.includes('token') ||
                searchValLower.includes('sign') ||
                searchValLower.includes('auth') ||
                searchValLower.includes('expires')))

    if (isHls) {
        if (parsed.protocol === 'http:' && !LOCALHOST_HOSTS.has(host)) {
            parsed.protocol = 'https:'
        }
        return {
            kind: 'hls',
            url: parsed.href,
        }
    }

    // 6. Direct Video (.mp4, .webm, .mov, .m4v, bao gồm CDN có token query)
    const isDirectVideo =
        DIRECT_VIDEO_PATTERN_REGEX.test(lowerPath) ||
        DIRECT_VIDEO_EXT_REGEX.test(lowerPath) ||
        searchParams.get('format') === 'mp4' ||
        searchParams.get('format') === 'webm' ||
        (DIRECT_VIDEO_PATTERN_REGEX.test(searchValLower) &&
            (searchValLower.includes('token') ||
                searchValLower.includes('sign') ||
                searchValLower.includes('auth') ||
                searchValLower.includes('expires')))

    if (isDirectVideo) {
        if (parsed.protocol === 'http:' && !LOCALHOST_HOSTS.has(host)) {
            parsed.protocol = 'https:'
        }
        return {
            kind: 'video',
            url: parsed.href,
        }
    }

    // 7. Generic Embed Iframe URL (nếu nhập từ <iframe src="...">, URL có /embed/, /player/, hoặc các video hosts uy tín)
    const KNOWN_EMBED_HOSTS = new Set([
        'player.vimeo.com',
        'vimeo.com',
        'dailymotion.com',
        'www.dailymotion.com',
        'streamable.com',
    ])

    if (
        wasIframeInput ||
        parsed.pathname.includes('/embed/') ||
        parsed.pathname.includes('/player/') ||
        (KNOWN_EMBED_HOSTS.has(host) && parsed.pathname.length > 2)
    ) {
        if (parsed.protocol === 'http:' && !LOCALHOST_HOSTS.has(host)) {
            parsed.protocol = 'https:'
        }
        return {
            kind: 'embed',
            url: parsed.href,
            embedUrl: parsed.href,
        }
    }

    return null
}

/**
 * Chuẩn hóa giá trị nhập vào ô Teaser Video (nếu nhập mã nhúng iframe hoặc Bunny /play/ thì lấy URL đã chuẩn hóa)
 */
export function normalizeHeroVideoInput(raw?: string | null): string {
    if (!raw || typeof raw !== 'string') return ''
    const trimmed = raw.trim()
    if (!trimmed) return ''
    const parsed = parseHeroVideoSource(trimmed)
    if (parsed) {
        return parsed.url
    }
    return trimmed
}

/**
 * YouTube IFrame Player API is intentionally disabled to keep 100% of assets/streams
 * self-hosted on the Dynamic Single CDN without 3rd-party iframe/script leaks.
 */
export function loadYouTubeIframeApi(): Promise<any> {
    return Promise.reject(new Error('YT_API_DISABLED'))
}

/**
 * Formats seconds as MM:SS (e.g. 01:24), returning '00:00' for NaN, negative, or infinite values.
 */
export function formatHeroVideoTime(seconds: number): string {
    if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) {
        return '00:00'
    }
    const totalSeconds = Math.floor(seconds)
    const mins = Math.floor(totalSeconds / 60)
    const secs = totalSeconds % 60
    return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

/**
 * Safely reads the saved hero playback position from sessionStorage ('hero_time_' + movieId).
 */
export function getSavedHeroVideoTime(movieId?: string | null): number {
    if (typeof window === 'undefined' || !movieId || typeof movieId !== 'string') {
        return 0
    }
    const cleanId = movieId.trim()
    if (!cleanId) return 0
    try {
        const raw = window.sessionStorage.getItem(`${HERO_TIME_STORAGE_PREFIX}${cleanId}`)
        if (!raw) return 0
        const parsed = Number.parseFloat(raw)
        return Number.isFinite(parsed) && parsed > 0 ? parsed : 0
    } catch {
        return 0
    }
}

/**
 * Safely saves the hero playback position to sessionStorage ('hero_time_' + movieId).
 */
export function saveHeroVideoTime(movieId?: string | null, seconds?: number): void {
    if (
        typeof window === 'undefined' ||
        !movieId ||
        typeof movieId !== 'string' ||
        typeof seconds !== 'number' ||
        !Number.isFinite(seconds) ||
        seconds <= 0
    ) {
        return
    }
    const cleanId = movieId.trim()
    if (!cleanId) return
    try {
        window.sessionStorage.setItem(`${HERO_TIME_STORAGE_PREFIX}${cleanId}`, String(seconds))
    } catch {
        // Ignore sessionStorage errors (e.g. private browsing / quota exceeded)
    }
}

/**
 * Safely removes the saved hero playback position from sessionStorage ('hero_time_' + movieId).
 */
export function clearSavedHeroVideoTime(movieId?: string | null): void {
    if (typeof window === 'undefined' || !movieId || typeof movieId !== 'string') {
        return
    }
    const cleanId = movieId.trim()
    if (!cleanId) return
    try {
        window.sessionStorage.removeItem(`${HERO_TIME_STORAGE_PREFIX}${cleanId}`)
    } catch {
        // Ignore sessionStorage errors
    }
}
