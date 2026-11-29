import { cdnAssetUrl, cdnImageUrl, cdnStreamUrl, CdnImageOptions } from 'lib/cdn'

const resolveClientBaseUrl = (): string => {
    const rawEnv = process.env.NEXT_PUBLIC_API_URL
        ? process.env.NEXT_PUBLIC_API_URL.trim()
              .replace(/\/+$/, '')
              .replace(/\/api$/i, '')
              .replace(/\/+$/, '')
        : ''
    if (typeof window !== 'undefined') {
        if (!rawEnv) return ''
        const host = (window.location.hostname || '').toLowerCase()
        const isLocalBrowser = host === 'localhost' || host === '127.0.0.1'
        const isLocalEnv =
            rawEnv.includes('localhost') ||
            rawEnv.includes('127.0.0.1') ||
            rawEnv.includes('0.0.0.0') ||
            rawEnv.includes('backend:')
        if (isLocalEnv && !isLocalBrowser) {
            return ''
        }
        try {
            const envUrl = new URL(rawEnv)
            if (
                envUrl.hostname.toLowerCase() !== host ||
                (window.location.protocol === 'https:' && envUrl.protocol === 'http:')
            ) {
                return ''
            }
        } catch {
            return ''
        }
        return rawEnv
    }
    return process.env.INTERNAL_API_URL || process.env.BASE_URL || 'http://127.0.0.1:8000'
}

export const baseUrl = resolveClientBaseUrl()

export function sanitizeHttpUrl(raw?: string | null, allowRelative = false): string {
    if (!raw || typeof raw !== 'string') return ''
    let trimmed = raw.trim()
    if (!trimmed) return ''
    if (trimmed.startsWith('//')) {
        trimmed = `https:${trimmed}`
    }
    if (allowRelative && trimmed.startsWith('/') && !trimmed.startsWith('//')) {
        return trimmed
    }
    try {
        const parsed = new URL(trimmed)
        if (parsed.protocol === 'https:' || parsed.protocol === 'http:') {
            return parsed.href
        }
    } catch {}
    return ''
}

export function sanitizeMediaUrl(raw: string): string {
    if (!raw || typeof raw !== 'string') return ''
    const s = raw.trim()
    if (!s) return ''

    // Nếu chứa đường dẫn ổ đĩa Windows (như C:\... hoặc \images\logo.png)
    if (/^[a-zA-Z]:[\\/]/.test(s) || s.includes(':\\') || s.includes('\\')) {
        return cdnAssetUrl('/branding/meo-avatar.webp')
    }

    // Nếu bắt đầu bằng origin nội bộ (localhost:8000, 127.0.0.1:8000, 0.0.0.0:8000, backend:8000)
    // Luôn trả về đường dẫn tương đối (/media/..., /static/..., /images/...) để SSR & client đều resolve đồng nhất
    const internalOriginRegex = /^https?:\/\/(?:localhost|127\.0\.0\.1|0\.0\.0\.0|backend)(?::\d+)?(\/.*)?$/i
    const match = s.match(internalOriginRegex)
    if (match) {
        const relPath = match[1] || '/'
        const normalizedRel = relPath.startsWith('/') ? relPath : `/${relPath}`
        return normalizedRel
    }

    return s
}

export const FALLBACK_POSTER =
    'data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="400" height="600" viewBox="0 0 400 600"><defs><linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%"><stop offset="0%" stop-color="%231a1d28"/><stop offset="100%" stop-color="%230f1118"/></linearGradient></defs><rect width="400" height="600" fill="url(%23bg)"/><rect x="16" y="16" width="368" height="568" rx="16" fill="none" stroke="%23ffffff" stroke-opacity="0.06" stroke-width="2"/><rect x="140" y="244" width="120" height="88" rx="12" fill="%23242838" stroke="%23475569" stroke-width="2.5"/><path d="M140 268 L260 268 M168 244 L156 268 M204 244 L192 268 M240 244 L228 268" stroke="%23475569" stroke-width="2.5" stroke-linecap="round"/><circle cx="200" cy="300" r="14" fill="none" stroke="%2364748b" stroke-width="2"/><polygon points="196,294 196,306 207,300" fill="%2364748b"/><text x="200" y="366" font-family="sans-serif" font-size="13" font-weight="600" fill="%2364748b" text-anchor="middle" letter-spacing="3">MEOPHIM</text></svg>'

export function imageUrl(url?: string | null, options?: CdnImageOptions): string {
    if (!url || typeof url !== 'string' || !url.trim()) {
        return FALLBACK_POSTER
    }
    let raw = sanitizeMediaUrl(url)
    if (!raw) {
        return FALLBACK_POSTER
    }
    // Normalize protocol-relative URLs (//cdn.example.com/...) to https://
    if (raw.startsWith('//')) {
        raw = `https:${raw}`
    }
    // Allow exact FALLBACK_POSTER constant
    if (raw === FALLBACK_POSTER) {
        return FALLBACK_POSTER
    }
    // Restrict data: URIs strictly to base64 raster images (reject data:text/html, arbitrary SVG, etc.)
    if (raw.toLowerCase().startsWith('data:')) {
        if (/^data:image\/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=\s]+$/i.test(raw)) {
            return raw
        }
        return FALLBACK_POSTER
    }
    // Reject any non-http(s) URI schemes (javascript:, vbscript:, blob:, file:, etc.)
    if (/^[a-z][a-z0-9+.-]*:/i.test(raw) && !/^https?:\/\//i.test(raw)) {
        return FALLBACK_POSTER
    }
    // Nếu là ảnh nội bộ public (/images/logo.png, /branding/..., /media/..., /static/..., /favicon...)
    if (
        raw.startsWith('/images/') ||
        raw.startsWith('/branding/') ||
        raw.startsWith('/media/') ||
        raw.startsWith('/static/') ||
        raw.startsWith('/fonts/') ||
        raw.startsWith('/favicon')
    ) {
        return cdnAssetUrl(raw)
    }
    // Nếu đã là proxy path /px/i/...
    if (raw.startsWith('/px/i/')) {
        return cdnImageUrl(raw, options)
    }
    // URL tuyệt đối từ CDN ngoài -> Rewrite qua Dynamic Single CDN (/px/i/...)
    if (/^https?:\/\//i.test(raw)) {
        const safe = sanitizeHttpUrl(raw)
        if (!safe) {
            return FALLBACK_POSTER
        }
        const isLocalHostUrl = /^http:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?(?:\/|$)/i.test(safe)
        const normalized = isLocalHostUrl ? safe : safe.replace(/^http:\/\//i, 'https://')
        return cdnImageUrl(normalized, options) || FALLBACK_POSTER
    }
    const resolvedRelative = cdnImageUrl(raw, options)
    if (resolvedRelative && resolvedRelative !== raw) {
        return resolvedRelative
    }
    const cleanUrl = raw.startsWith('/') ? raw : `/${raw}`
    return cdnAssetUrl(cleanUrl)
}

export type TmdbImageSize =
    | 'w185'
    | 'w300'
    | 'w342'
    | 'w500'
    | 'w780'
    | 'w1280'
    | 'original'

const TMDB_SIZE_PATH_REGEX = /\/t\/p\/(?:w\d+|original)\//

function isTmdbImagePath(url?: string | null): boolean {
    if (!url || typeof url !== 'string') return false
    return url.includes('image.tmdb.org') || url.includes('/px/i/t1/')
}

export function resizeTmdbImageUrl(url: string, size: TmdbImageSize): string {
    if (!url) return url
    if (!isTmdbImagePath(url)) {
        return cdnImageUrl(url) || url
    }
    const resized = url.replace(TMDB_SIZE_PATH_REGEX, `/t/p/${size}/`)
    return cdnImageUrl(resized) || resized
}

export function getTmdbImageSrcSet(
    url?: string | null,
    sizes: TmdbImageSize[] = ['w342', 'w500']
): string | undefined {
    if (!url || !isTmdbImagePath(url) || !TMDB_SIZE_PATH_REGEX.test(url)) {
        return undefined
    }
    const entries = sizes
        .filter((s): s is Exclude<TmdbImageSize, 'original'> => s !== 'original')
        .map((s) => `${resizeTmdbImageUrl(url, s)} ${s.slice(1)}w`)
    return entries.length > 0 ? entries.join(', ') : undefined
}

export function posterImageUrl(
    url?: string | null,
    size: TmdbImageSize = 'w342'
): string {
    const resolved = imageUrl(url)
    if (!resolved || resolved === FALLBACK_POSTER) {
        return FALLBACK_POSTER
    }
    return resizeTmdbImageUrl(resolved, size)
}

export function cardImageUrl(
    url?: string | null,
    variant: 'portrait' | 'landscape' = 'portrait',
    isMobile = false
): string {
    const targetSize: TmdbImageSize =
        variant === 'landscape'
            ? isMobile
                ? 'w500'
                : 'w780'
            : isMobile
            ? 'w342'
            : 'w500'
    return posterImageUrl(url, targetSize)
}

export function heroImageUrl(
    url?: string | null,
    options?: { isMobile?: boolean }
): string {
    if (!url || typeof url !== 'string' || !url.trim()) {
        return FALLBACK_POSTER
    }
    const resolved = imageUrl(url)
    if (!resolved || resolved === FALLBACK_POSTER) {
        return FALLBACK_POSTER
    }

    // TMDB backdrops: use w780 on mobile / w1280 on desktop instead of /original/ to save Hero LCP bandwidth
    if (isTmdbImagePath(resolved)) {
        return resizeTmdbImageUrl(resolved, options?.isMobile ? 'w780' : 'w1280')
    }

    return resolved
}

export function avatarUrl(url?: string | null): string {
    const defaultAvatar = cdnAssetUrl('/branding/meo-avatar.webp')
    if (!url || typeof url !== 'string' || !url.trim()) {
        return defaultAvatar
    }
    let raw = sanitizeMediaUrl(url)
    if (!raw || raw === '/images/logo.png') {
        return defaultAvatar
    }
    if (raw.startsWith('//')) {
        raw = `https:${raw}`
    }
    if (raw.toLowerCase().startsWith('data:')) {
        if (/^data:image\/(png|jpe?g|webp|gif);base64,[A-Za-z0-9+/=\s]+$/i.test(raw)) {
            return raw
        }
        return defaultAvatar
    }
    if (/^[a-z][a-z0-9+.-]*:/i.test(raw) && !/^https?:\/\//i.test(raw)) {
        return defaultAvatar
    }
    if (raw.startsWith('/px/i/')) {
        return cdnImageUrl(raw) || defaultAvatar
    }
    if (/^https?:\/\//i.test(raw)) {
        const safe = sanitizeHttpUrl(raw)
        return (safe ? cdnImageUrl(safe) : '') || defaultAvatar
    }
    const cleanUrl = raw.startsWith('/') ? raw : `/${raw}`
    if (
        cleanUrl.startsWith('/images/') ||
        cleanUrl.startsWith('/branding/') ||
        cleanUrl.startsWith('/favicon') ||
        cleanUrl.startsWith('/media/') ||
        cleanUrl.startsWith('/static/')
    ) {
        return cdnAssetUrl(cleanUrl)
    }
    return baseUrl + cleanUrl
}

const asCleanString = (val: unknown): string => (typeof val === 'string' ? val.trim() : '')

export type ImageOrientationMode = 'auto' | 'standard' | 'kkphim_inverted'

const pickFirstValidImage = (candidates: unknown[], imgOptions?: CdnImageOptions): string => {
    for (const candidate of candidates) {
        const str = asCleanString(candidate)
        if (!str) continue
        const resolved = imageUrl(str, imgOptions)
        if (resolved && resolved !== FALLBACK_POSTER) {
            return resolved
        }
    }
    return FALLBACK_POSTER
}

/**
 * Nhận biết ảnh có đặc điểm tỉ lệ ngang 16:9 (Backdrop / Banner / Landscape):
 * - Filename chứa `-thumb.` (quy ước đặt tên của KKPhim/OPhim cho ảnh ngang 16:9)
 * - URL chứa các từ khóa đặc trưng: `backdrop`, `banner`, `landscape`, `horizontal`
 */
export function isHorizontalImageUrl(url?: string | null): boolean {
    if (!url || typeof url !== 'string') return false
    const clean = url.trim().toLowerCase()
    return (
        /-thumb\.(jpe?g|webp|png|avif)/i.test(clean) ||
        clean.endsWith('-thumb') ||
        clean.includes('backdrop') ||
        clean.includes('banner') ||
        clean.includes('landscape') ||
        clean.includes('horizontal')
    )
}

/**
 * Nhận biết ảnh có đặc điểm tỉ lệ dọc 2:3 (Poster / Portrait):
 * - Filename chứa `-poster.` (quy ước đặt tên của KKPhim/OPhim cho ảnh dọc 2:3)
 * - URL chứa các từ khóa đặc trưng: `portrait`, `vertical`, `cover_vertical`
 */
export function isVerticalImageUrl(url?: string | null): boolean {
    if (!url || typeof url !== 'string') return false
    const clean = url.trim().toLowerCase()
    return (
        /-poster\.(jpe?g|webp|png|avif)/i.test(clean) ||
        clean.endsWith('-poster') ||
        clean.includes('portrait') ||
        clean.includes('vertical') ||
        clean.includes('cover_vertical')
    )
}

/**
 * Phân biệt chính xác ảnh ngang 16:9 (Backdrop) và ảnh dọc 2:3 (Poster) theo chuẩn KKPhim & TMDB:
 * - Nguồn KKPhim/OPhim:
 *   + File `-thumb.` thực chất là ảnh NGANG 16:9 (nằm ở `thumb_url`).
 *   + File `-poster.` thực chất là ảnh DỌC 2:3 (nằm ở `poster_url`).
 * - Phân giải Backdrop (16:9): Ưu tiên các trường backdrop ngang: rawCardBackdrop, rawHeroBackdrop,
 *   rawCustomBackdrop, rawBackdrop, rawThumb (nếu có -thumb. hoặc horizontal), sau đó mới fallback rawPoster.
 * - Phân giải Poster (2:3): Ưu tiên rawPoster (nếu có -poster. hoặc vertical), sau đó mới fallback rawThumb.
 * - Nhận biết nếu phim chỉ có ảnh dọc (như `co-dau-ma` không có `thumb_url`), trả về `needsBlurredBackdrop: true`.
 */
export function getMovieBackdropAndPoster(
    movie: any,
    options?: {
        posterSize?: TmdbImageSize
        backdropSize?: TmdbImageSize
        orientationMode?: ImageOrientationMode
        imageBaseUrl?: string | null
    }
): { backdrop: string; poster: string; needsBlurredBackdrop: boolean } {
    if (!movie || typeof movie !== 'object') {
        return { backdrop: FALLBACK_POSTER, poster: FALLBACK_POSTER, needsBlurredBackdrop: false }
    }
    const posterSize: TmdbImageSize = options?.posterSize || 'w342'
    const backdropSize: TmdbImageSize = options?.backdropSize || 'w780'
    const imgOptions: CdnImageOptions | undefined =
        options?.imageBaseUrl || movie.image_base_url
            ? { imageBaseUrl: options?.imageBaseUrl || movie.image_base_url }
            : undefined

    const rawCardBackdrop = asCleanString(movie.card_backdrop_url)
    const rawHeroBackdrop = asCleanString(movie.hero_backdrop_url)
    const rawCustomBackdrop = asCleanString(movie.custom_backdrop)
    const rawBackdrop = asCleanString(movie.backdrop_url)
    const rawPoster = asCleanString(movie.poster_url)
    const rawThumb = asCleanString(movie.thumb_url)
    const rawImage = asCleanString(movie.image)

    const thumbIsHorizontal = isHorizontalImageUrl(rawThumb)
    const thumbIsVertical = isVerticalImageUrl(rawThumb)
    const posterIsHorizontal = isHorizontalImageUrl(rawPoster)
    const posterIsVertical = isVerticalImageUrl(rawPoster)

    // 1. Phân giải BACKDROP (Khung ngang 16:9):
    // Ưu tiên rawCardBackdrop, rawHeroBackdrop, rawCustomBackdrop, rawBackdrop,
    // rawThumb (nếu có -thumb. hoặc horizontal), sau đó mới fallback rawPoster.
    const backdropCandidates: string[] = [
        rawCardBackdrop,
        rawHeroBackdrop,
        rawCustomBackdrop,
        rawBackdrop,
    ]

    if (thumbIsHorizontal || (rawThumb && !thumbIsVertical)) {
        backdropCandidates.push(rawThumb)
    }
    if (posterIsHorizontal) {
        backdropCandidates.push(rawPoster)
    }

    // Fallback cho backdrop nếu không có ảnh ngang chuyên dụng
    backdropCandidates.push(rawThumb, rawPoster, rawImage)

    // 2. Phân giải POSTER (Khung dọc 2:3):
    // Ưu tiên rawPoster (nếu có -poster. hoặc vertical), sau đó mới fallback rawThumb.
    const posterCandidates: string[] = []

    if (posterIsVertical || (rawPoster && !posterIsHorizontal)) {
        posterCandidates.push(rawPoster)
    }
    if (thumbIsVertical) {
        posterCandidates.push(rawThumb)
    }
    if (rawImage && !isHorizontalImageUrl(rawImage)) {
        posterCandidates.push(rawImage)
    }

    // Fallback cho poster
    posterCandidates.push(rawPoster, rawThumb, rawImage, rawBackdrop)

    const rawResolvedBackdrop = pickFirstValidImage(backdropCandidates, imgOptions)
    const rawResolvedPoster = pickFirstValidImage(posterCandidates, imgOptions)

    // Cờ nhận biết nếu phim chỉ có ảnh dọc (như co-dau-ma không có thumb_url ngang)
    const hasExplicitHorizontal = Boolean(
        rawCardBackdrop ||
        rawHeroBackdrop ||
        rawCustomBackdrop ||
        rawBackdrop ||
        (rawThumb && (thumbIsHorizontal || !thumbIsVertical))
    )

    const isBackdropVertical =
        isVerticalImageUrl(rawResolvedBackdrop) ||
        (!hasExplicitHorizontal && Boolean(rawPoster) && isVerticalImageUrl(rawPoster))

    const needsBlurredBackdrop = Boolean(
        movie.needs_blurred_backdrop ||
        movie.needsBlurredBackdrop ||
        isBackdropVertical ||
        (!hasExplicitHorizontal && rawResolvedBackdrop && rawResolvedBackdrop === imageUrl(rawPoster, imgOptions))
    )

    return {
        backdrop: resizeTmdbImageUrl(rawResolvedBackdrop, backdropSize),
        poster: resizeTmdbImageUrl(rawResolvedPoster, posterSize),
        needsBlurredBackdrop,
    }
}

export interface ResolvedAdMedia {
    kind: 'youtube' | 'embed' | 'hls' | 'video' | 'image' | 'html'
    url: string
    youtubeId?: string
}

/**
 * BỘ PHÂN GIẢI ĐA ĐỊNH DẠNG QUẢNG CÁO THÔNG MINH
 * Tự động nhận diện chính xác kể cả khi Admin chọn sai loại trong danh sách:
 * - Hỗ trợ link video .m3u8 (HLS)
 * - Hỗ trợ link YouTube (Watch, Shorts, Embed)
 * - Hỗ trợ link trang player nhúng (player.phimapi.com, iframe)
 * - Hỗ trợ link video MP4, WebM
 * - Hỗ trợ link ảnh JPG, PNG, GIF, WebP (tự động bóc tách cả link Google Search)
 */
export function resolveAdMedia(
    inputUrl?: string | null,
    mediaType?: string | null,
    htmlContent?: string | null
): ResolvedAdMedia {
    if (htmlContent && htmlContent.trim()) {
        return { kind: 'html', url: '', youtubeId: undefined }
    }
    if (!inputUrl || !inputUrl.trim()) {
        return { kind: 'image', url: '/images/stop-sign.png' }
    }
    let url = sanitizeMediaUrl(inputUrl.trim())
    if (!url) {
        return { kind: 'image', url: '/images/stop-sign.png' }
    }

    // 1. Trích xuất link nếu dán toàn bộ thẻ <iframe src="...">
    const iframeMatch = url.match(/src=["']([^"']+)["']/i)
    if (iframeMatch) {
        url = iframeMatch[1].trim()
    }

    // Chặn mọi URI scheme không an toàn (javascript:, vbscript:, data:text/html, ...)
    if (url.toLowerCase().startsWith('data:')) {
        if (/^data:image\/(png|jpe?g|webp|gif);base64,[A-Za-z0-9+/=\s]+$/i.test(url)) {
            return { kind: 'image', url }
        }
        return { kind: 'image', url: '/images/stop-sign.png' }
    }
    if (/^[a-z][a-z0-9+.-]*:/i.test(url) && !/^https?:\/\//i.test(url)) {
        return { kind: 'image', url: '/images/stop-sign.png' }
    }

    // Tự động thêm https:// nếu người dùng quên nhập giao thức
    if (!/^https?:\/\//i.test(url) && !url.startsWith('/')) {
        if (url.startsWith('//')) {
            return { kind: 'image', url: '/images/stop-sign.png' }
        }
        url = 'https://' + url
    }

    const sanitizedInitial = sanitizeHttpUrl(url, true)
    if (!sanitizedInitial) {
        return { kind: 'image', url: '/images/stop-sign.png' }
    }
    url = sanitizedInitial

    // 2. Trích xuất link ảnh thực tế nếu dán nhầm link Google Search / Google Images
    if (url.includes('google.') && (url.includes('/search') || url.includes('/imgres'))) {
        const imgMatch = url.match(/[?&]imgurl=([^&]+)/i)
        if (imgMatch) {
            try {
                const decodedImg = decodeURIComponent(imgMatch[1])
                const safeImg = sanitizeHttpUrl(decodedImg, true)
                if (!safeImg) {
                    return { kind: 'image', url: '/images/stop-sign.png' }
                }
                url = safeImg
            } catch (err) {
                if (process.env.NODE_ENV !== 'production') {
                    console.warn('[resolveAdMedia] Invalid encoded imgurl:', err)
                }
                return { kind: 'image', url: '/images/stop-sign.png' }
            }
        } else {
            return { kind: 'image', url: '/images/stop-sign.png' }
        }
    }

    // 3. YouTube (Watch, Shorts, Embed)
    const ytReg =
        /(?:youtu\.be\/|(?:www\.|m\.)?youtube(?:-nocookie)?\.com\/(?:embed\/|v\/|u\/\w\/|watch\?v=|watch\?.+&v=|shorts\/))([\w-]{11})(?:[?&#/]|$)/i
    const ytMatch = url.match(ytReg)
    if (ytMatch && ytMatch[1]) {
        return { kind: 'youtube', url, youtubeId: ytMatch[1] }
    }

    // 4. Trích xuất stream .m3u8 nếu URL được bọc qua cổng nhúng player (VD: player.phimapi.com/player/?url=.../index.m3u8)
    if (url.includes('?url=')) {
        const splitUrl = url.split('?url=')[1]
        if (splitUrl) {
            const rawParam = splitUrl.split('&')[0]
            try {
                const decoded = decodeURIComponent(rawParam)
                const safeDecoded = sanitizeHttpUrl(decoded, true)
                if (safeDecoded && safeDecoded.toLowerCase().includes('.m3u8')) {
                    return { kind: 'hls', url: cdnStreamUrl(safeDecoded) }
                }
            } catch (err) {
                if (process.env.NODE_ENV !== 'production') {
                    console.warn('[resolveAdMedia] Invalid encoded stream url:', err)
                }
            }
        }
    }

    const safeFinalUrl = sanitizeHttpUrl(url, true)
    if (!safeFinalUrl) {
        return { kind: 'image', url: cdnAssetUrl('/images/stop-sign.png') }
    }
    url = safeFinalUrl

    const urlLower = url.toLowerCase()

    // 5. Iframe Embed Player Webpage:
    if (
        urlLower.includes('player.phimapi.com') ||
        urlLower.includes('/player/?url=') ||
        urlLower.includes('/embed/') ||
        urlLower.includes('kkphimplayer.com/player') ||
        urlLower.includes('/player/')
    ) {
        return { kind: 'embed', url }
    }

    // 6. Luồng HLS (.m3u8) trực tiếp
    if (urlLower.includes('.m3u8')) {
        return { kind: 'hls', url: cdnStreamUrl(url) }
    }

    // 7. Tệp Video trực tiếp (.mp4, .webm, .ogg, .mov, .m4v) hoặc được khai báo type 'video'
    if (/\.(mp4|webm|ogg|mov|m4v)($|\?)/i.test(urlLower) || mediaType === 'video') {
        if (urlLower.includes('.m3u8')) {
            return { kind: 'hls', url: cdnStreamUrl(url) }
        }
        return { kind: 'video', url: cdnStreamUrl(url) }
    }

    // 8. Định dạng ảnh (.jpg, .jpeg, .png, .gif, .webp, .svg, .avif, .bmp) hoặc mặc định
    return { kind: 'image', url: cdnImageUrl(url) || cdnAssetUrl(url) }
}

export const DEFAULT_AVATAR = cdnAssetUrl('/branding/meo-avatar.webp')

export interface UserDashboardCacheResult {
    status: number
    data: any | null
}

let cachedUserDashboard: {
    token: string
    ts: number
    result: UserDashboardCacheResult
} | null = null
let pendingUserDashboard: {
    token: string
    promise: Promise<UserDashboardCacheResult>
} | null = null
const USER_DASHBOARD_CACHE_TTL_MS = 30000

export function invalidateUserDashboardCache(): void {
    cachedUserDashboard = null
}

export async function fetchUserDashboardCached(
    token: string
): Promise<UserDashboardCacheResult> {
    const cleanToken = (token || '').trim()
    if (!cleanToken || typeof window === 'undefined') {
        return { status: 0, data: null }
    }

    const now = Date.now()
    if (
        cachedUserDashboard &&
        cachedUserDashboard.token === cleanToken &&
        now - cachedUserDashboard.ts < USER_DASHBOARD_CACHE_TTL_MS
    ) {
        return cachedUserDashboard.result
    }

    if (pendingUserDashboard && pendingUserDashboard.token === cleanToken) {
        return pendingUserDashboard.promise
    }

    const promise = (async (): Promise<UserDashboardCacheResult> => {
        try {
            const res = await fetch(`${baseUrl}/api/users/dashboard/`, {
                headers: {
                    Authorization: `Bearer ${cleanToken}`,
                    Accept: 'application/json',
                },
            })
            if (res.status === 401) {
                cachedUserDashboard = null
                return { status: 401, data: null }
            }
            if (!res.ok) {
                return { status: res.status, data: null }
            }
            const data = await res.json().catch(() => null)
            const result: UserDashboardCacheResult = { status: res.status, data }
            cachedUserDashboard = { token: cleanToken, ts: Date.now(), result }
            return result
        } catch {
            return { status: 0, data: null }
        } finally {
            if (pendingUserDashboard && pendingUserDashboard.token === cleanToken) {
                pendingUserDashboard = null
            }
        }
    })()

    pendingUserDashboard = { token: cleanToken, promise }
    return promise
}

export * from './SiteConfigContext'
export * from './syncHistory'
export * from './heroMedia'
export { extractApiError, formatDateTimeVN } from './api'
export * from './text'
