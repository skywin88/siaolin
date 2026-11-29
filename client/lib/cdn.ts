/**
 * Centralized Dynamic Single-CDN Resolver for MeoPhim.
 *
 * Single Source of Truth for:
 * - Runtime CDN config hydrated from Admin SystemSettings:
 *   `cdn_base_url` (> `NEXT_PUBLIC_CDN_URL` > same-origin `""`),
 *   `cdn_proxy_images`, `cdn_proxy_hls`, `cdn_allowed_image_domains`
 * - Deterministic opaque image proxy paths (`/px/i/<alias>/...`, `/px/i/w/<b64url>`)
 * - Relative TMDB poster/backdrop paths (`/abc123.jpg`, `/t/p/...`) -> `/px/i/t1/...`
 * - Provider-scoped `imageBaseUrl` for relative `upload/` / `uploads/` paths
 * - Static & branding asset URLs (`/branding/...`, `/images/...`, `/fonts/...`, `/media/...`, `/static/...`)
 * - HLS / media stream URLs (`/px/hls/...`, `/api/v1/stream/...`, `/media/...`)
 * - Canonical 2-tier Audio Track normalization (`Vietsub` | `Lồng Tiếng` | `Thuyết Minh`)
 */

export const IMAGE_HOST_ALIASES: Record<string, string> = {
    'phimimg.com': 'p1',
    'img.phimapi.com': 'p2',
    'img.ophim.live': 'o1',
    'image.tmdb.org': 't1',
    'img.nguonc.com': 'n1',
    'cdn2.tuoitre.vn': 'c2',
    'images.unsplash.com': 'u1',
}

export const ALLOWED_IMAGE_PROXY_DOMAINS: ReadonlySet<string> = new Set([
    ...Object.keys(IMAGE_HOST_ALIASES),
    'ophim1.com',
    'img.ophim1.com',
    'ophim17.cc',
    'ophim18.cc',
])

const PLACEHOLDER_CDN_REGEX = /cdn\.yourdomain\.com/i
const INTERNAL_ORIGIN_REGEX = /^https?:\/\/(?:localhost|127\.0\.0\.1|0\.0\.0\.0|backend)(?::\d+)?(\/.*)?$/i
const STATIC_ASSET_PREFIXES = ['/branding/', '/images/', '/fonts/', '/media/', '/static/', '/favicon']
const STREAM_PATH_PREFIXES = ['/px/hls/', '/api/v1/stream/', '/api/streams/', '/media/', '/static/hls/']
const LOCAL_ROOT_ASSET_FILES = new Set([
    '/apple-touch-icon.png',
    '/favicon-16x16.png',
    '/favicon-32x32.png',
    '/favicon.ico',
    '/icon-192.png',
    '/icon-512.png',
    '/manifest.json',
    '/robots.txt',
    '/placeholder.png',
    '/logo.png',
    '/stop-sign.png',
])
const TMDB_RELATIVE_TP_REGEX = /^\/?t\/p\/(?:w\d+|original)\//i
const TMDB_BARE_FILE_REGEX = /^\/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)$/i
const VALID_DOMAIN_REGEX = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$/i
const IPV4_REGEX = /^\d{1,3}(?:\.\d{1,3}){3}$/

export interface RuntimeCdnConfig {
    cdnBaseUrl?: string | null
    proxyImages?: boolean | string | null
    proxyHls?: boolean | string | null
    allowedImageDomains?: string | string[] | null
}

export interface CdnImageOptions {
    imageBaseUrl?: string | null
    tmdbSize?: string
}

function parseBooleanFlag(val: boolean | string | null | undefined, fallback: boolean): boolean {
    if (typeof val === 'boolean') return val
    if (typeof val === 'string') {
        const lower = val.trim().toLowerCase()
        if (lower === 'false' || lower === '0' || lower === 'no' || lower === 'off') return false
        if (lower === 'true' || lower === '1' || lower === 'yes' || lower === 'on') return true
    }
    return fallback
}

let runtimeCdnBaseUrl = ''
let runtimeProxyImages: boolean | null = null
let runtimeProxyHls: boolean | null = null
let runtimeAllowedImageDomains: Set<string> = new Set()

function getDefaultProxyImages(): boolean {
    return parseBooleanFlag(process.env.NEXT_PUBLIC_CDN_PROXY_IMAGES, true)
}

function getDefaultProxyHls(): boolean {
    return parseBooleanFlag(process.env.NEXT_PUBLIC_CDN_PROXY_HLS, true)
}

/** Resolve whether image proxy rewriting is active (API runtime config overrides NEXT_PUBLIC_CDN_PROXY_IMAGES). */
export function isProxyImagesEnabled(): boolean {
    if (runtimeProxyImages !== null) return runtimeProxyImages
    return getDefaultProxyImages()
}

/** Resolve whether HLS proxy rewriting is active (API runtime config overrides NEXT_PUBLIC_CDN_PROXY_HLS). */
export function isProxyHlsEnabled(): boolean {
    if (runtimeProxyHls !== null) return runtimeProxyHls
    return getDefaultProxyHls()
}

function normalizeCdnBaseUrl(raw?: string | null): string {
    if (!raw || typeof raw !== 'string') return ''
    const trimmed = raw.trim().replace(/\/+$/, '')
    if (!trimmed || PLACEHOLDER_CDN_REGEX.test(trimmed)) return ''
    try {
        const parsed = new URL(trimmed)
        if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return ''
        if (PLACEHOLDER_CDN_REGEX.test(parsed.hostname)) return ''
        return `${parsed.protocol}//${parsed.host}${parsed.pathname.replace(/\/+$/, '')}`
    } catch {
        return ''
    }
}

function normalizeAllowedDomains(raw?: string | string[] | null): Set<string> {
    const out = new Set<string>()
    if (!raw) return out
    const items = Array.isArray(raw)
        ? raw
        : typeof raw === 'string'
        ? raw.split(/[\s,;]+/)
        : []
    for (const item of items) {
        if (typeof item !== 'string') continue
        let candidate = item.trim().toLowerCase()
        if (!candidate) continue
        if (/^https?:\/\//i.test(candidate)) {
            try {
                candidate = new URL(candidate).hostname.toLowerCase()
            } catch {
                continue
            }
        }
        candidate = candidate.replace(/^\*\./, '').replace(/\/.*$/, '').replace(/:\d+$/, '')
        if (!candidate || candidate === 'localhost' || candidate.endsWith('.local') || IPV4_REGEX.test(candidate)) {
            continue
        }
        if (VALID_DOMAIN_REGEX.test(candidate)) {
            out.add(candidate)
        }
    }
    return out
}

export function setRuntimeCdnBaseUrl(url?: string | null): void {
    runtimeCdnBaseUrl = normalizeCdnBaseUrl(url)
}

export function setRuntimeCdnConfig(cfg: RuntimeCdnConfig): void {
    if (!cfg || typeof cfg !== 'object') return
    if (cfg.cdnBaseUrl !== undefined) {
        runtimeCdnBaseUrl = normalizeCdnBaseUrl(cfg.cdnBaseUrl)
    }
    if (cfg.proxyImages !== undefined) {
        runtimeProxyImages =
            cfg.proxyImages === null ? null : parseBooleanFlag(cfg.proxyImages, getDefaultProxyImages())
    }
    if (cfg.proxyHls !== undefined) {
        runtimeProxyHls =
            cfg.proxyHls === null ? null : parseBooleanFlag(cfg.proxyHls, getDefaultProxyHls())
    }
    if (cfg.allowedImageDomains !== undefined) {
        runtimeAllowedImageDomains = normalizeAllowedDomains(cfg.allowedImageDomains)
    }
}

export function getRuntimeCdnConfig(): {
    cdnBaseUrl: string
    proxyImages: boolean
    proxyHls: boolean
    allowedImageDomains: string[]
} {
    return {
        cdnBaseUrl: getCdnBaseUrl(),
        proxyImages: isProxyImagesEnabled(),
        proxyHls: isProxyHlsEnabled(),
        allowedImageDomains: Array.from(runtimeAllowedImageDomains),
    }
}

export function isAllowedImageHost(host: string): boolean {
    const normalized = host.trim().toLowerCase()
    if (!normalized) return false
    for (const d of ALLOWED_IMAGE_PROXY_DOMAINS) {
        if (normalized === d || normalized.endsWith(`.${d}`)) {
            return true
        }
    }
    for (const d of runtimeAllowedImageDomains) {
        if (normalized === d || normalized.endsWith(`.${d}`)) {
            return true
        }
    }
    return false
}

export function getCdnBaseUrl(): string {
    if (runtimeCdnBaseUrl) return runtimeCdnBaseUrl
    return normalizeCdnBaseUrl(process.env.NEXT_PUBLIC_CDN_URL)
}

function encodeBase64UrlUtf8(input: string): string {
    let base64 = ''
    if (typeof Buffer !== 'undefined') {
        base64 = Buffer.from(input, 'utf8').toString('base64')
    } else if (typeof TextEncoder !== 'undefined' && typeof btoa === 'function') {
        const bytes = new TextEncoder().encode(input)
        let binary = ''
        for (let i = 0; i < bytes.length; i += 1) {
            binary += String.fromCharCode(bytes[i])
        }
        base64 = btoa(binary)
    } else if (typeof btoa === 'function') {
        base64 = btoa(unescape(encodeURIComponent(input)))
    }
    return base64.replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '')
}

function stripInternalOrigin(raw: string): string {
    const match = raw.match(INTERNAL_ORIGIN_REGEX)
    if (!match) return raw
    const rel = match[1] || '/'
    return rel.startsWith('/') ? rel : `/${rel}`
}

function joinCdnPath(path: string): string {
    const cleanPath = path.startsWith('/') ? path : `/${path}`
    const cdnBase = getCdnBaseUrl()
    return cdnBase ? `${cdnBase}${cleanPath}` : cleanPath
}

function shouldCdnServeMedia(): boolean {
    return parseBooleanFlag(process.env.NEXT_PUBLIC_CDN_SERVES_MEDIA, false)
}

function resolveWithImageBaseUrl(relativePath: string, imageBaseUrl?: string | null): string {
    if (!imageBaseUrl || typeof imageBaseUrl !== 'string') return ''
    const trimmedBase = imageBaseUrl.trim()
    if (!/^https?:\/\//i.test(trimmedBase)) return ''
    try {
        const baseWithSlash = trimmedBase.endsWith('/') ? trimmedBase : `${trimmedBase}/`
        const cleanRel = relativePath.replace(/^\/+/, '')
        const parsed = new URL(cleanRel, baseWithSlash)
        if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return ''
        return parsed.href
    } catch {
        return ''
    }
}

export function cdnAssetUrl(path?: string | null): string {
    if (!path || typeof path !== 'string') return ''
    const trimmed = stripInternalOrigin(path.trim())
    if (!trimmed) return ''
    if (trimmed.startsWith('data:') || trimmed.startsWith('blob:')) return trimmed
    if (/^https?:\/\//i.test(trimmed)) return trimmed

    const normalizedPath = trimmed.startsWith('/') ? trimmed : `/${trimmed}`
    if (normalizedPath.startsWith('/media/')) {
        return shouldCdnServeMedia() ? joinCdnPath(normalizedPath) : normalizedPath
    }
    if (STATIC_ASSET_PREFIXES.some((prefix) => normalizedPath.startsWith(prefix))) {
        return joinCdnPath(normalizedPath)
    }
    return normalizedPath
}

function rewriteExternalImageUrl(raw: string, cdnBase: string): string {
    if (cdnBase && (raw === cdnBase || raw.startsWith(`${cdnBase}/`))) {
        return raw
    }
    try {
        const parsed = new URL(raw)
        if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
            return ''
        }
        if (parsed.pathname.startsWith('/px/i/')) {
            return joinCdnPath(`${parsed.pathname}${parsed.search}`)
        }
        if (!isProxyImagesEnabled()) {
            return parsed.href
        }
        const host = parsed.hostname.toLowerCase()
        const alias = IMAGE_HOST_ALIASES[host]
        if (alias) {
            const cleanPathname = parsed.pathname.replace(/^\/+/, '')
            return joinCdnPath(`/px/i/${alias}/${cleanPathname}${parsed.search}`)
        }
        if (isAllowedImageHost(host)) {
            const b64url = encodeBase64UrlUtf8(parsed.href)
            return joinCdnPath(`/px/i/w/${b64url}`)
        }
        return parsed.href
    } catch {
        return ''
    }
}

export function cdnImageUrl(rawUrl?: string | null, options?: CdnImageOptions): string {
    if (!rawUrl || typeof rawUrl !== 'string') return ''
    let raw = stripInternalOrigin(rawUrl.trim())
    if (!raw) return ''

    if (raw.startsWith('data:') || raw.startsWith('blob:')) {
        return raw
    }

    if (raw.startsWith('//')) {
        raw = `https:${raw}`
    }

    const cdnBase = getCdnBaseUrl()

    if (raw.startsWith('/px/i/')) {
        return joinCdnPath(raw)
    }

    if (STATIC_ASSET_PREFIXES.some((prefix) => raw.startsWith(prefix))) {
        return cdnAssetUrl(raw)
    }

    if (/^https?:\/\//i.test(raw)) {
        return rewriteExternalImageUrl(raw, cdnBase)
    }

    const cleanNoLeadingSlash = raw.replace(/^\/+/, '')

    // Relative TMDB paths: `/t/p/w500/abc.jpg` or bare `/abc123.jpg` -> `/px/i/t1/...`
    if (TMDB_RELATIVE_TP_REGEX.test(raw)) {
        return isProxyImagesEnabled()
            ? joinCdnPath(`/px/i/t1/${cleanNoLeadingSlash}`)
            : `https://image.tmdb.org/${cleanNoLeadingSlash}`
    }
    if (
        !options?.imageBaseUrl &&
        TMDB_BARE_FILE_REGEX.test(raw) &&
        !LOCAL_ROOT_ASSET_FILES.has(raw.toLowerCase())
    ) {
        const tmdbSize = options?.tmdbSize || 'w500'
        return isProxyImagesEnabled()
            ? joinCdnPath(`/px/i/t1/t/p/${tmdbSize}${raw}`)
            : `https://image.tmdb.org/t/p/${tmdbSize}${raw}`
    }

    // Provider-scoped imageBaseUrl takes priority over hardcoded phimimg.com fallback
    if (options?.imageBaseUrl) {
        const resolvedFromBase = resolveWithImageBaseUrl(raw, options.imageBaseUrl)
        if (resolvedFromBase) {
            return rewriteExternalImageUrl(resolvedFromBase, cdnBase)
        }
    }

    // Legacy relative upload/ paths fallback (only when no custom imageBaseUrl was provided)
    if (cleanNoLeadingSlash.startsWith('upload/') || cleanNoLeadingSlash.startsWith('uploads/')) {
        return isProxyImagesEnabled()
            ? joinCdnPath(`/px/i/p1/${cleanNoLeadingSlash}`)
            : `https://phimimg.com/${cleanNoLeadingSlash}`
    }

    if (raw.startsWith('/')) {
        return cdnAssetUrl(raw)
    }

    return raw
}

export function cdnStreamUrl(rawUrl?: string | null): string {
    if (!rawUrl || typeof rawUrl !== 'string') return ''
    const raw = stripInternalOrigin(rawUrl.trim())
    if (!raw) return ''
    if (raw.startsWith('blob:')) return raw

    // Keep JSON resolve-node API calls strictly same-origin (never CDN-prefixed)
    if (raw.startsWith('/api/v1/stream/resolve-node/')) {
        return raw
    }

    if (/^https?:\/\//i.test(raw)) {
        try {
            const parsed = new URL(raw)
            if (parsed.pathname.startsWith('/api/v1/stream/resolve-node/')) {
                return `${parsed.pathname}${parsed.search}`
            }
            if (parsed.pathname.startsWith('/px/hls/')) {
                return isProxyHlsEnabled()
                    ? joinCdnPath(`${parsed.pathname}${parsed.search}`)
                    : `${parsed.pathname}${parsed.search}`
            }
        } catch {
            return raw
        }
        return raw
    }

    const cdnBase = getCdnBaseUrl()
    if (cdnBase && (raw === cdnBase || raw.startsWith(`${cdnBase}/`))) {
        return raw
    }

    if (raw.startsWith('/px/hls/')) {
        return isProxyHlsEnabled() ? joinCdnPath(raw) : raw
    }

    if (raw.startsWith('/media/')) {
        return shouldCdnServeMedia() ? joinCdnPath(raw) : raw
    }

    if (STREAM_PATH_PREFIXES.some((prefix) => raw.startsWith(prefix))) {
        return joinCdnPath(raw)
    }

    return raw
}

export type CanonicalAudioLabel = 'Vietsub' | 'Lồng Tiếng' | 'Thuyết Minh'

export function normalizeAudioLabel(raw?: string | null): CanonicalAudioLabel {
    const text = String(raw || '').trim().toLowerCase()
    if (!text) return 'Vietsub'
    const normalized = text
        .normalize('NFD')
        .replace(/[\u0300-\u036f]/g, '')
        .replace(/đ/g, 'd')
    if (
        normalized.includes('long tieng') ||
        normalized.includes('longtieng') ||
        normalized.includes('dub')
    ) {
        return 'Lồng Tiếng'
    }
    if (
        normalized.includes('thuyet minh') ||
        normalized.includes('thuyetminh')
    ) {
        return 'Thuyết Minh'
    }
    return 'Vietsub'
}
