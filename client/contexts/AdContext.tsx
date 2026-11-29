import React, {
    createContext,
    useCallback,
    useContext,
    useEffect,
    useMemo,
    useRef,
    useState,
} from 'react'
import { useRouter } from 'next/router'
import { useSelector } from 'react-redux'
import { baseUrl, sanitizeHttpUrl } from 'utils'
import { PopunderButtonConfigs, useSiteConfig } from 'utils/SiteConfigContext'
import { useViewportMode } from 'hooks/useViewportMode'
import { ReduxState } from 'store'
import { UserLoginState } from 'reducers/user'

export type SafeAdMediaType =
    | 'image'
    | 'animated_image'
    | 'video'
    | 'lottie'
    | 'custom_html'
    | 'iframe'
    | 'vast_xml'
    | 'native_card'
    | 'html'
    | 'script'
    | 'vast'

export type AdPosition =
    | 'header_banner'
    | 'footer_banner'
    | 'catfish_bottom'
    | 'sticky_bottom'
    | 'sticky_top'
    | 'sticky_left'
    | 'sticky_right'
    | 'floating_corner'
    | 'native_infeed'
    | 'native_category'
    | 'sponsor_strip'
    | 'hero_trigger'
    | 'hero_slide'
    | 'poster_watermark'
    | 'watch_below_player'
    | 'next_ep_card'
    | 'popup_overlay'
    | 'interstitial'
    | 'popup_interstitial'
    | 'sidebar_banner'
    | 'player_preroll'
    | 'player_midroll'
    | 'player_postroll'
    | 'player_pause'
    | 'player_overlay'
    | 'popunder'
    | string

export interface AdItem {
    _id: string
    id?: string
    title: string
    placement: AdPosition
    position: AdPosition
    zone?: AdPosition
    media_type: SafeAdMediaType | string
    media_url?: string | null
    target_url?: string | null
    html_content?: string | null
    script_url?: string | null
    vast_url?: string | null
    p_frame_url?: string | null
    skip_delay_seconds?: number | null
    midroll_at_seconds?: number | null
    hide_for_vip?: boolean
    target_device?: 'all' | 'desktop' | 'mobile' | string
    device_target?: 'all' | 'desktop' | 'mobile' | string
    size_preset?: string
    width_px?: number | null
    height_px?: number | null
    max_width_px?: number | null
    object_fit?: 'fill' | 'cover' | 'contain'
    alignment?: 'left' | 'center' | 'right' | string
    corner_position?: 'bottom_right' | 'bottom_left' | string
    offset_bottom_px?: number | null
    cta_text?: string | null
    badge_label?: string | null
    priority?: number | null
    sort_order?: number | null
    slot_config?: Record<string, any> | null
    start_at?: string | null
    end_at?: string | null
    frequency_cap_per_session?: number | null
    frequency_capping_minutes?: number | null
    cooldown_minutes?: number | null
    exclude_paths?: string | string[] | null
    animation_preset?: 'none' | 'glow_pulse' | 'shimmer' | 'shake' | 'hover_zoom' | 'ad-glow-pulse' | 'ad-shimmer' | 'ad-shake' | 'ad-hover-zoom' | string
    custom_css_class?: string
    open_in_new_tab?: boolean
    allow_close?: boolean
    is_active?: boolean
    impressions?: number
    clicks?: number
    createdAt?: string
}

interface AdBundleResponse {
    enabled?: boolean
    hide_for_vip?: boolean
    is_vip?: boolean
    ads_by_position?: Record<string, AdItem[]>
    ads?: AdItem[]
    placements?: AdItem[]
    total?: number
}

interface SessionAdFreqRecord {
    count: number
    lastShownAt: number
    lastDismissedAt: number
}

export interface AdContextValue {
    ads: AdItem[]
    adsByPosition: Record<string, AdItem[]>
    eligibleAdsByPosition: Record<string, AdItem[]>
    getAdsForPosition: (position: string) => AdItem[]
    posterBadgeAd: AdItem | null
    posterBadgeMedia: string
    posterBadgeTarget: string
    trackImpression: (adId: string) => void
    trackClick: (adId: string) => void
    markDismissed: (adId: string) => void
    isVip: boolean
    adsEnabled: boolean
    loading: boolean
    popunderButtonConfigs: PopunderButtonConfigs
    refreshAds: () => void
}

const DEFAULT_AD_CONTEXT: AdContextValue = {
    ads: [],
    adsByPosition: {},
    eligibleAdsByPosition: {},
    getAdsForPosition: () => [],
    posterBadgeAd: null,
    posterBadgeMedia: '',
    posterBadgeTarget: '',
    trackImpression: () => {},
    trackClick: () => {},
    markDismissed: () => {},
    isVip: false,
    adsEnabled: false,
    loading: false,
    popunderButtonConfigs: {},
    refreshAds: () => {},
}

const AdContext = createContext<AdContextValue>(DEFAULT_AD_CONTEXT)

const SAFE_CREATIVE_MEDIA_TYPES = new Set<string>([
    'image',
    'animated_image',
    'video',
    'lottie',
    'custom_html',
    'iframe',
    'vast_xml',
    'native_card',
    'html',
    'script',
    'vast',
])
const DEFAULT_PROTECTED_PATHS = ['/login', '/register', '/profile', '/mralex', '/admin']
const OVERLAY_PROTECTED_POSITIONS = new Set<string>([
    'popup_overlay',
    'interstitial',
    'popup_interstitial',
    'catfish_bottom',
    'sticky_bottom',
    'floating_corner',
    'popunder',
])

const POSITION_LOOKUP_MAP: Record<string, string[]> = {
    header_banner: ['header_banner', 'banner'],
    banner: ['header_banner', 'banner'],
    footer_banner: ['footer_banner', 'footer'],
    footer: ['footer_banner', 'footer'],
    sidebar_banner: ['sidebar_banner', 'sidebar'],
    sidebar: ['sidebar_banner', 'sidebar'],
    catfish_bottom: ['catfish_bottom', 'sticky_bottom'],
    sticky_bottom: ['catfish_bottom', 'sticky_bottom'],
    watch_below_player: ['watch_below_player', 'next_ep_card'],
    next_ep_card: ['watch_below_player', 'next_ep_card'],
    popup_overlay: ['popup_overlay', 'popup', 'interstitial', 'popup_interstitial'],
    popup: ['popup_overlay', 'popup', 'interstitial', 'popup_interstitial'],
    interstitial: ['popup_overlay', 'popup', 'interstitial', 'popup_interstitial'],
    popup_interstitial: ['popup_overlay', 'popup', 'interstitial', 'popup_interstitial'],
    poster_badge: ['poster_badge', 'poster_watermark'],
    poster_watermark: ['poster_badge', 'poster_watermark'],
    hero_slide: ['hero_slide', 'hero_takeover'],
    hero_takeover: ['hero_slide', 'hero_takeover'],
}

const LOCAL_MEDIA_ORIGIN_RE =
    /^https?:\/\/(?:localhost|127\.0\.0\.1|0\.0\.0\.0|backend)(?::\d+)?(\/(?:media|images)\/[^\s"'<>]+)$/i

/**
 * Strict Zero-XSS URL validator for all viewer advertisements.
 * Allows ONLY:
 *   - Explicit `https://` or `http://` URLs (verified via URL parser + sanitizeHttpUrl)
 *   - Local `/media/...` or `/images/...` paths (when `allowLocalMedia` is true, without traversal or backslashes)
 *   - Internal relative paths `/...` (when `allowRelativePath` is true, without traversal or backslashes)
 * Rejects `javascript:`, `vbscript:`, `data:`, `blob:`, `file:`, and `//`.
 */
export function sanitizeSafeAdUrl(
    raw?: string | null,
    options?: { allowLocalMedia?: boolean; allowRelativePath?: boolean }
): string {
    if (!raw || typeof raw !== 'string') return ''
    const allowLocalMedia = options?.allowLocalMedia !== false
    const allowRelativePath = Boolean(options?.allowRelativePath)
    const trimmed = raw.trim().replace(/[\u0000-\u001F\u007F]/g, '')
    if (!trimmed) return ''

    // Normalize local dev backend media URLs strictly into relative /media/ or /images/ paths
    if (allowLocalMedia) {
        const localMatch = trimmed.match(LOCAL_MEDIA_ORIGIN_RE)
        if (localMatch && localMatch[1]) {
            const rel = localMatch[1]
            if (!rel.includes('..') && !rel.includes('\\') && !rel.startsWith('//')) {
                return rel
            }
            return ''
        }
        if (trimmed.startsWith('/media/') || trimmed.startsWith('/images/')) {
            if (
                trimmed.includes('..') ||
                trimmed.includes('\\') ||
                trimmed.startsWith('//') ||
                /[\s"'<>]/.test(trimmed)
            ) {
                return ''
            }
            return trimmed
        }
    }

    if (allowRelativePath && trimmed.startsWith('/') && !trimmed.startsWith('//')) {
        if (
            trimmed.includes('..') ||
            trimmed.includes('\\') ||
            /[\s"'<>]/.test(trimmed)
        ) {
            return ''
        }
        return trimmed
    }

    // Reject protocol-relative or non-http(s) schemes
    if (trimmed.startsWith('//') || !/^https?:\/\//i.test(trimmed)) {
        return ''
    }

    const sanitized = sanitizeHttpUrl(trimmed, false)
    if (!sanitized) return ''

    try {
        const parsed = new URL(sanitized)
        if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return ''
        return parsed.href
    } catch {
        return ''
    }
}

function sanitizePFrameUrl(raw?: unknown): string {
    if (typeof raw !== 'string') return ''
    const trimmed = raw.trim().replace(/[\u0000-\u001F\u007F]/g, '')
    if (!trimmed) return ''
    if (trimmed.startsWith('/p-frame/') && !trimmed.startsWith('//')) {
        if (trimmed.includes('..') || trimmed.includes('\\') || /[\s"'<>]/.test(trimmed)) {
            return ''
        }
        return trimmed
    }
    if (/^https?:\/\//i.test(trimmed)) {
        const safe = sanitizeSafeAdUrl(trimmed, { allowLocalMedia: false })
        if (safe) {
            try {
                const parsed = new URL(safe)
                if (parsed.pathname.startsWith('/p-frame/')) {
                    return parsed.href
                }
            } catch {
                return ''
            }
        }
    }
    return ''
}

function parseNullableInt(val: unknown, min = 0): number | null {
    if (val === null || val === undefined || val === '') return null
    const parsed = typeof val === 'number' ? val : Number(val)
    if (!Number.isFinite(parsed)) return null
    return Math.max(min, Math.floor(parsed))
}

function parseOptionalString(val: unknown): string | undefined {
    if (typeof val !== 'string') return undefined
    const trimmed = val.trim()
    return trimmed || undefined
}

export function sanitizeAdRecord(raw: any): AdItem | null {
    if (!raw || typeof raw !== 'object') return null
    const id = String(raw._id || raw.id || '').trim()
    if (!id) return null
    if (raw.is_active === false) return null

    const canonicalPlacement = String(raw.placement || raw.zone || raw.position || '').trim()
    if (!canonicalPlacement) return null

    const slotCfg =
        raw.slot_config && typeof raw.slot_config === 'object' && !Array.isArray(raw.slot_config)
            ? raw.slot_config
            : {}

    const canonicalDevice = String(raw.target_device || raw.device_target || 'all')
        .trim()
        .toLowerCase()
    const parsedFreqCapMin = parseNullableInt(
        raw.frequency_capping_minutes ?? slotCfg.frequency_capping_minutes,
        0
    )
    const parsedCooldownMin = parseNullableInt(
        raw.cooldown_minutes ?? slotCfg.cooldown_minutes,
        0
    )
    const canonicalFreqCapMinutes =
        parsedFreqCapMin !== null && parsedFreqCapMin > 0
            ? parsedFreqCapMin
            : parsedCooldownMin ?? parsedFreqCapMin ?? 0
    const canonicalCooldownMinutes =
        parsedCooldownMin !== null && parsedCooldownMin > 0
            ? parsedCooldownMin
            : parsedFreqCapMin ?? parsedCooldownMin ?? 0
    const canonicalFreqCapPerSession = parseNullableInt(
        raw.frequency_cap_per_session ?? slotCfg.frequency_cap_per_session,
        0
    )
    const canonicalMidrollAtSeconds = parseNullableInt(
        raw.midroll_at_seconds ?? slotCfg.midroll_at_seconds,
        0
    )
    const canonicalWidthPx = parseNullableInt(
        raw.width_px ?? slotCfg.width_px,
        1
    )
    const canonicalHeightPx = parseNullableInt(
        raw.height_px ?? slotCfg.height_px,
        1
    )
    const canonicalMaxWidthPx = parseNullableInt(
        raw.max_width_px ?? slotCfg.max_width_px,
        1
    )
    const rawObjectFit = String(raw.object_fit ?? slotCfg.object_fit ?? 'contain').trim().toLowerCase()
    const canonicalObjectFit: 'fill' | 'cover' | 'contain' =
        rawObjectFit === 'cover' || rawObjectFit === 'fill' ? rawObjectFit : 'contain'
    const canonicalOffsetBottomPx = parseNullableInt(
        raw.offset_bottom_px ?? slotCfg.offset_bottom_px,
        0
    )
    const canonicalSizePreset = parseOptionalString(raw.size_preset ?? slotCfg.size_preset)
    const canonicalAlignment = parseOptionalString(raw.alignment ?? slotCfg.alignment)
    const canonicalCornerPosition = parseOptionalString(
        raw.corner_position ?? slotCfg.corner_position
    )

    const mediaType = String(raw.media_type || 'image').trim().toLowerCase()
    const rawMediaStr = typeof raw.media_url === 'string' ? raw.media_url.trim() : ''
    const rawVastStr =
        typeof raw.vast_url === 'string' && raw.vast_url.trim()
            ? raw.vast_url.trim()
            : typeof slotCfg.vast_url === 'string' && slotCfg.vast_url.trim()
            ? slotCfg.vast_url.trim()
            : mediaType === 'vast_xml' || mediaType === 'vast'
            ? rawMediaStr
            : ''
    const isCodeType = mediaType === 'html' || mediaType === 'custom_html' || mediaType === 'script'
    const rawHtmlContent =
        typeof raw.html_content === 'string' && raw.html_content.trim()
            ? raw.html_content.trim()
            : isCodeType && /<[a-z][\s\S]*>/i.test(rawMediaStr)
            ? rawMediaStr
            : ''
    const safeScriptUrl = isCodeType
        ? sanitizeSafeAdUrl(
              raw.script_url ||
                  (!rawHtmlContent && !/<[a-z][\s\S]*>/i.test(rawMediaStr) ? rawMediaStr : ''),
              {
                  allowLocalMedia: false,
              }
          )
        : ''
    const safePFrameUrl = sanitizePFrameUrl(raw.p_frame_url ?? slotCfg.p_frame_url)
    const safeMediaUrl = sanitizeSafeAdUrl(rawMediaStr, { allowLocalMedia: true })
    const safeVastUrl = sanitizeSafeAdUrl(rawVastStr, {
        allowLocalMedia: true,
        allowRelativePath: true,
    })
    const safeTargetUrl = sanitizeSafeAdUrl(raw.target_url, {
        allowLocalMedia: true,
        allowRelativePath: true,
    })

    const posLower = canonicalPlacement.toLowerCase()
    if (posLower !== 'popunder' && mediaType !== 'native_card') {
        if (isCodeType || mediaType === 'iframe' || mediaType === 'lottie') {
            if (!rawHtmlContent && !safeScriptUrl && !safeMediaUrl && !safePFrameUrl && !safeTargetUrl) {
                return null
            }
        } else if (mediaType === 'vast_xml' || mediaType === 'vast') {
            if (!safeVastUrl && !safeMediaUrl && !raw.title) return null
        } else if (!safeMediaUrl && !safeTargetUrl && !raw.title) {
            return null
        }
    }

    return {
        ...raw,
        _id: id,
        id,
        placement: canonicalPlacement,
        position: canonicalPlacement,
        zone: canonicalPlacement,
        target_device: canonicalDevice,
        device_target: canonicalDevice,
        frequency_cap_per_session: canonicalFreqCapPerSession,
        frequency_capping_minutes: canonicalFreqCapMinutes,
        cooldown_minutes: canonicalCooldownMinutes,
        midroll_at_seconds: canonicalMidrollAtSeconds,
        size_preset: canonicalSizePreset,
        width_px: canonicalWidthPx,
        height_px: canonicalHeightPx,
        max_width_px: canonicalMaxWidthPx,
        object_fit: canonicalObjectFit,
        alignment: canonicalAlignment,
        corner_position: canonicalCornerPosition,
        offset_bottom_px: canonicalOffsetBottomPx,
        media_type: mediaType,
        media_url: safeMediaUrl,
        target_url: safeTargetUrl,
        html_content: rawHtmlContent,
        script_url: safeScriptUrl,
        vast_url: safeVastUrl || null,
        p_frame_url: safePFrameUrl || null,
    } as AdItem
}

export function isSafeCreativeMediaType(mediaType?: string | null): boolean {
    if (!mediaType || typeof mediaType !== 'string') return true
    return SAFE_CREATIVE_MEDIA_TYPES.has(mediaType.trim().toLowerCase())
}

export function parseAdSkipDelay(raw: unknown): number {
    if (typeof raw === 'number' && Number.isFinite(raw)) {
        return Math.max(0, Math.floor(raw))
    }
    if (typeof raw === 'string' && raw.trim() !== '') {
        const parsed = Number(raw)
        if (Number.isFinite(parsed)) {
            return Math.max(0, Math.floor(parsed))
        }
    }
    return 5
}

const getFreqStorageKey = (adId: string) => `meophim_ad_freq_${adId}`

const readSessionFreq = (adId: string): SessionAdFreqRecord => {
    if (typeof window === 'undefined') {
        return { count: 0, lastShownAt: 0, lastDismissedAt: 0 }
    }
    try {
        const raw = sessionStorage.getItem(getFreqStorageKey(adId))
        if (!raw) return { count: 0, lastShownAt: 0, lastDismissedAt: 0 }
        const parsed = JSON.parse(raw)
        return {
            count: Math.max(0, Number(parsed?.count) || 0),
            lastShownAt: Math.max(0, Number(parsed?.lastShownAt) || 0),
            lastDismissedAt: Math.max(0, Number(parsed?.lastDismissedAt) || 0),
        }
    } catch {
        return { count: 0, lastShownAt: 0, lastDismissedAt: 0 }
    }
}

const writeSessionFreq = (adId: string, record: SessionAdFreqRecord): void => {
    if (typeof window === 'undefined') return
    try {
        sessionStorage.setItem(getFreqStorageKey(adId), JSON.stringify(record))
    } catch {
        // Ignore storage quota/privacy mode errors
    }
}

const parseExcludePaths = (raw?: string | string[] | null): string[] => {
    if (!raw) return []
    if (Array.isArray(raw)) {
        return raw
            .map((p) => (typeof p === 'string' ? p.trim().toLowerCase() : ''))
            .filter(Boolean)
    }
    if (typeof raw === 'string') {
        return raw
            .split(/[\n,;]+/)
            .map((p) => p.trim().toLowerCase())
            .filter(Boolean)
    }
    return []
}

const isPathMatched = (currentPaths: string[], pattern: string): boolean => {
    const cleanPattern = pattern.trim().toLowerCase()
    if (!cleanPattern) return false
    return currentPaths.some((p) => {
        if (!p) return false
        if (cleanPattern === '/') return p === '/'
        const normalizedPattern = cleanPattern.replace(/\/+$/, '')
        return p === normalizedPattern || p.startsWith(`${normalizedPattern}/`)
    })
}

const sortAdsByPriority = (list: AdItem[]): AdItem[] => {
    return [...list].sort((a, b) => {
        const pa = typeof a.priority === 'number' && Number.isFinite(a.priority) ? a.priority : 50
        const pb = typeof b.priority === 'number' && Number.isFinite(b.priority) ? b.priority : 50
        if (pb !== pa) return pb - pa
        const ta = a.createdAt ? Date.parse(a.createdAt) || 0 : 0
        const tb = b.createdAt ? Date.parse(b.createdAt) || 0 : 0
        return tb - ta
    })
}

const buildAdsByPosition = (ads: AdItem[]): Record<string, AdItem[]> => {
    const map: Record<string, AdItem[]> = {}
    ads.forEach((ad) => {
        const pos = String(ad?.placement || ad?.position || ad?.zone || '').trim()
        if (!ad || !ad._id || !pos) return
        if (!map[pos]) map[pos] = []
        map[pos].push(ad)
    })
    Object.keys(map).forEach((k) => {
        map[k] = sortAdsByPriority(map[k])
    })
    return map
}

const resolveRoutePage = (pathname: string): 'home' | 'watch' | 'all' => {
    if (pathname === '/' || pathname === '/phimhay') return 'home'
    if (pathname.startsWith('/movie')) return 'watch'
    return 'all'
}

const readFallbackUserToken = (): string => {
    if (typeof window === 'undefined') return ''
    try {
        const raw = localStorage.getItem('userInfo')
        if (!raw) return ''
        const parsed = JSON.parse(raw)
        return typeof parsed?.token === 'string' ? parsed.token.trim() : ''
    } catch {
        return ''
    }
}

export const AdProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
    const router = useRouter()
    const viewport = useViewportMode()
    const { config: siteConfig } = useSiteConfig()
    const userLogin = useSelector((state: ReduxState) => state.userLogin as UserLoginState)
    const userInfo = userLogin?.userInfo

    const pathname = router?.pathname || ''
    const asPathClean = useMemo(() => {
        const raw = router?.asPath || pathname || ''
        return raw.split('?')[0].split('#')[0].toLowerCase()
    }, [router?.asPath, pathname])

    const isAdminRoute =
        pathname.startsWith('/mralex') ||
        pathname.startsWith('/admin') ||
        asPathClean.startsWith('/mralex') ||
        asPathClean.startsWith('/admin')

    const pageKey = useMemo(() => resolveRoutePage(pathname), [pathname])
    const deviceKey: 'desktop' | 'mobile' | 'tv' = viewport.isMobile
        ? 'mobile'
        : viewport.isTV
        ? 'tv'
        : 'desktop'

    const [rawAds, setRawAds] = useState<AdItem[]>([])
    const [rawAdsByPosition, setRawAdsByPosition] = useState<Record<string, AdItem[]>>({})
    const [serverEnabled, setServerEnabled] = useState<boolean>(true)
    const [serverHideForVip, setServerHideForVip] = useState<boolean>(true)
    const [serverIsVip, setServerIsVip] = useState<boolean | null>(null)
    const [loading, setLoading] = useState<boolean>(false)
    const [dismissedIds, setDismissedIds] = useState<Record<string, boolean>>({})
    const [refreshNonce, setRefreshNonce] = useState<number>(0)

    // Per-page-visit impression dedupe & frequency-cap snapshot (so visible ads don't vanish mid-view)
    const routeVisitKey = `${pathname}::${asPathClean}`
    const trackedImpressionsRef = useRef<Set<string>>(new Set())
    const freqSnapshotRef = useRef<Map<string, SessionAdFreqRecord>>(new Map())
    const lastVisitKeyRef = useRef<string>('')

    if (lastVisitKeyRef.current !== routeVisitKey) {
        lastVisitKeyRef.current = routeVisitKey
        freqSnapshotRef.current = new Map()
    }

    const authToken = useMemo(() => {
        const reduxToken = typeof userInfo?.token === 'string' ? userInfo.token.trim() : ''
        if (reduxToken) return reduxToken
        return readFallbackUserToken()
    }, [userInfo?.token])

    const fallbackClientIsVip = useMemo(() => {
        if (!userInfo) return false
        if (userInfo.isAdmin) return false
        const tier = String(userInfo.tier || '').toLowerCase()
        return tier === 'vip' || tier === 'premium'
    }, [userInfo])

    const isVip = serverIsVip !== null ? serverIsVip : fallbackClientIsVip
    const hideForVip =
        siteConfig.ads_hide_for_vip === false ? false : serverHideForVip
    const adsEnabled =
        !isAdminRoute &&
        siteConfig.ads_master_enabled !== false &&
        serverEnabled

    const buildAuthHeaders = useCallback(
        (json = false): Record<string, string> => {
            const headers: Record<string, string> = {
                Accept: 'application/json',
            }
            if (json) {
                headers['Content-Type'] = 'application/json'
            }
            if (authToken) {
                headers.Authorization = `Bearer ${authToken}`
            }
            return headers
        },
        [authToken]
    )

    // Single batched fetch per route/device/auth state
    useEffect(() => {
        if (typeof window === 'undefined') return
        if (isAdminRoute || !viewport.mounted) return
        if (siteConfig.ads_master_enabled === false) {
            setRawAds([])
            setRawAdsByPosition({})
            setLoading(false)
            return
        }

        const controller = new AbortController()
        const { signal } = controller
        let cancelled = false

        const fetchAdsBundle = async () => {
            setLoading(true)
            const headers = buildAuthHeaders(false)
            // Neutral Anti-AdBlock endpoint (avoids EasyList '/api/ads/*' rules)
            const placementsUrl = `${baseUrl}/api/v1/layout/placements/?page=${encodeURIComponent(
                pageKey
            )}&device=${encodeURIComponent(deviceKey)}`

            try {
                const res = await fetch(placementsUrl, {
                    method: 'GET',
                    credentials: 'include',
                    headers,
                    signal,
                })

                if (cancelled || signal.aborted) return

                if (!res.ok) {
                    setRawAds([])
                    setRawAdsByPosition({})
                    return
                }

                const data: AdBundleResponse | AdItem[] = await res.json()
                if (cancelled || signal.aborted) return

                if (Array.isArray(data)) {
                    const activeList = sortAdsByPriority(
                        data
                            .map((item) => sanitizeAdRecord(item))
                            .filter((item): item is AdItem => Boolean(item))
                    )
                    setServerEnabled(true)
                    setServerHideForVip(siteConfig.ads_hide_for_vip !== false)
                    setServerIsVip(null)
                    setRawAds(activeList)
                    setRawAdsByPosition(buildAdsByPosition(activeList))
                } else if (data && typeof data === 'object') {
                    const enabled = data.enabled !== false
                    const hideVip =
                        typeof data.hide_for_vip === 'boolean'
                            ? data.hide_for_vip
                            : siteConfig.ads_hide_for_vip !== false
                    const vipFlag = typeof data.is_vip === 'boolean' ? data.is_vip : null

                    const sourceFlatList = Array.isArray(data.placements)
                        ? data.placements
                        : Array.isArray(data.ads)
                        ? data.ads
                        : []

                    const flatAds: AdItem[] = sourceFlatList
                        .map((item) => sanitizeAdRecord(item))
                        .filter((item): item is AdItem => Boolean(item))

                    let byPos: Record<string, AdItem[]> = {}
                    if (data.ads_by_position && typeof data.ads_by_position === 'object') {
                        Object.entries(data.ads_by_position).forEach(([pos, list]) => {
                            if (Array.isArray(list)) {
                                byPos[pos] = sortAdsByPriority(
                                    list
                                        .map((item) => sanitizeAdRecord(item))
                                        .filter((item): item is AdItem => Boolean(item))
                                )
                            }
                        })
                    }

                    // Reconcile flatAds <-> byPos if backend only populated one
                    let resolvedFlat = flatAds
                    if (resolvedFlat.length === 0 && Object.keys(byPos).length > 0) {
                        const seen = new Set<string>()
                        Object.values(byPos).forEach((arr) => {
                            arr.forEach((ad) => {
                                if (!seen.has(ad._id)) {
                                    seen.add(ad._id)
                                    resolvedFlat.push(ad)
                                }
                            })
                        })
                    } else if (Object.keys(byPos).length === 0 && resolvedFlat.length > 0) {
                        byPos = buildAdsByPosition(resolvedFlat)
                    }

                    setServerEnabled(enabled)
                    setServerHideForVip(hideVip)
                    setServerIsVip(vipFlag)
                    setRawAds(enabled ? sortAdsByPriority(resolvedFlat) : [])
                    setRawAdsByPosition(enabled ? byPos : {})
                }
            } catch (err: any) {
                if (err?.name === 'AbortError' || signal.aborted || cancelled) return
                setRawAds([])
                setRawAdsByPosition({})
            } finally {
                if (!cancelled && !signal.aborted) {
                    setLoading(false)
                }
            }
        }

        fetchAdsBundle()

        return () => {
            cancelled = true
            controller.abort()
        }
    }, [
        isAdminRoute,
        viewport.mounted,
        pageKey,
        deviceKey,
        authToken,
        userInfo?._id,
        userInfo?.tier,
        userInfo?.isAdmin,
        siteConfig.ads_master_enabled,
        siteConfig.ads_hide_for_vip,
        buildAuthHeaders,
        refreshNonce,
    ])

    const getSnapshotFreq = useCallback((adId: string): SessionAdFreqRecord => {
        const existing = freqSnapshotRef.current.get(adId)
        if (existing) return existing
        const loaded = readSessionFreq(adId)
        freqSnapshotRef.current.set(adId, loaded)
        return loaded
    }, [])

    const isAdEligible = useCallback(
        (ad: AdItem, requestedPosition: string): boolean => {
            if (!adsEnabled || !ad || !ad._id) return false
            if (ad.is_active === false) return false
            if (dismissedIds[ad._id]) return false

            // VIP exclusion
            if (isVip && hideForVip && ad.hide_for_vip !== false) {
                return false
            }

            // Device target filter (canonical target_device with fallback device_target)
            const targetDevice = String(ad.target_device || ad.device_target || 'all').toLowerCase()
            if (targetDevice === 'mobile' && !viewport.isMobile) return false
            if (targetDevice === 'desktop' && viewport.isMobile) return false

            // Creative media type safety (popunder uses target_url only)
            const posLower = String(ad.placement || ad.position || requestedPosition || '').toLowerCase()
            if (posLower !== 'popunder' && !isSafeCreativeMediaType(ad.media_type)) {
                return false
            }

            // Schedule window check
            const now = Date.now()
            if (ad.start_at) {
                const startTs = Date.parse(ad.start_at)
                if (Number.isFinite(startTs) && now < startTs) return false
            }
            if (ad.end_at) {
                const endTs = Date.parse(ad.end_at)
                if (Number.isFinite(endTs) && now > endTs) return false
            }

            // Path exclusion check
            const currentPaths = [pathname.toLowerCase(), asPathClean].filter(Boolean)
            const configuredExcludes = parseExcludePaths(ad.exclude_paths)
            const effectiveExcludes = OVERLAY_PROTECTED_POSITIONS.has(posLower)
                ? Array.from(new Set([...DEFAULT_PROTECTED_PATHS, ...configuredExcludes]))
                : configuredExcludes
            if (effectiveExcludes.some((pat) => isPathMatched(currentPaths, pat))) {
                return false
            }

            // Session frequency cap & cooldown check (canonical frequency_capping_minutes with fallback cooldown_minutes)
            const freqCap =
                typeof ad.frequency_cap_per_session === 'number' &&
                Number.isFinite(ad.frequency_cap_per_session)
                    ? Math.max(0, Math.floor(ad.frequency_cap_per_session))
                    : 0
            const rawCooldown =
                (typeof ad.frequency_capping_minutes === 'number' && ad.frequency_capping_minutes > 0
                    ? ad.frequency_capping_minutes
                    : ad.cooldown_minutes) ?? 0
            const cooldownMin =
                typeof rawCooldown === 'number' && Number.isFinite(rawCooldown)
                    ? Math.max(0, rawCooldown)
                    : 0

            if (freqCap > 0 || cooldownMin > 0) {
                const snap = getSnapshotFreq(ad._id)
                if (freqCap > 0 && snap.count >= freqCap) {
                    return false
                }
                if (cooldownMin > 0) {
                    const lastTs = Math.max(snap.lastShownAt, snap.lastDismissedAt)
                    if (lastTs > 0 && now - lastTs < cooldownMin * 60_000) {
                        return false
                    }
                }
            }

            return true
        },
        [
            adsEnabled,
            dismissedIds,
            isVip,
            hideForVip,
            viewport.isMobile,
            pathname,
            asPathClean,
            getSnapshotFreq,
        ]
    )

    // Pre-computed, memoized lookup map of eligible ads by position
    const eligibleAdsByPosition = useMemo<Record<string, AdItem[]>>(() => {
        if (!adsEnabled) return {}
        const result: Record<string, AdItem[]> = {}
        const allPositions = new Set([
            ...Object.keys(POSITION_LOOKUP_MAP),
            ...Object.keys(rawAdsByPosition),
            'poster_badge',
            'poster_watermark',
        ])
        allPositions.forEach((pos) => {
            const keys = POSITION_LOOKUP_MAP[pos] || [pos]
            const seen = new Set<string>()
            const combined: AdItem[] = []
            keys.forEach((k) => {
                const bucket = rawAdsByPosition[k]
                if (Array.isArray(bucket)) {
                    bucket.forEach((ad) => {
                        if (ad && ad._id && !seen.has(ad._id)) {
                            seen.add(ad._id)
                            combined.push(ad)
                        }
                    })
                }
            })
            result[pos] = sortAdsByPriority(combined).filter((ad) => isAdEligible(ad, pos))
        })
        return result
    }, [adsEnabled, rawAdsByPosition, isAdEligible])

    const getAdsForPosition = useCallback(
        (position: string): AdItem[] => {
            if (!adsEnabled || !position) return []
            const cached = eligibleAdsByPosition[position]
            if (cached) return cached

            const keys = POSITION_LOOKUP_MAP[position] || [position]
            const seen = new Set<string>()
            const combined: AdItem[] = []

            keys.forEach((k) => {
                const bucket = rawAdsByPosition[k]
                if (Array.isArray(bucket)) {
                    bucket.forEach((ad) => {
                        if (ad && ad._id && !seen.has(ad._id)) {
                            seen.add(ad._id)
                            combined.push(ad)
                        }
                    })
                }
            })

            return sortAdsByPriority(combined).filter((ad) => isAdEligible(ad, position))
        },
        [adsEnabled, eligibleAdsByPosition, rawAdsByPosition, isAdEligible]
    )

    // Pre-computed and memoized poster badge & watermark ad configuration
    const posterBadgeAd = useMemo<AdItem | null>(() => {
        if (!adsEnabled) return null
        return (
            eligibleAdsByPosition['poster_badge']?.[0] ||
            eligibleAdsByPosition['poster_watermark']?.[0] ||
            null
        )
    }, [adsEnabled, eligibleAdsByPosition])

    const posterBadgeMedia = useMemo<string>(() => {
        return posterBadgeAd
            ? sanitizeSafeAdUrl(posterBadgeAd.media_url, { allowLocalMedia: true })
            : ''
    }, [posterBadgeAd])

    const posterBadgeTarget = useMemo<string>(() => {
        return posterBadgeAd
            ? sanitizeSafeAdUrl(posterBadgeAd.target_url, {
                  allowLocalMedia: true,
                  allowRelativePath: true,
              })
            : ''
    }, [posterBadgeAd])

    const trackImpression = useCallback(
        (adId: string) => {
            if (!adId || typeof window === 'undefined') return
            const dedupeKey = `${routeVisitKey}::${adId}`
            if (trackedImpressionsRef.current.has(dedupeKey)) return
            trackedImpressionsRef.current.add(dedupeKey)

            // Update session frequency / cooldown ledger for subsequent views
            const prev = readSessionFreq(adId)
            writeSessionFreq(adId, {
                count: prev.count + 1,
                lastShownAt: Date.now(),
                lastDismissedAt: prev.lastDismissedAt,
            })

            const url = `${baseUrl}/api/v1/telemetry/p/`
            const payload = JSON.stringify({
                id: adId,
                ad_id: adId,
                event: 'impression',
                type: 'impression',
                ts: Date.now(),
            })
            if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
                try {
                    if (navigator.sendBeacon(url, new Blob([payload], { type: 'application/json' }))) {
                        return
                    }
                } catch {
                    // fallback to fetch
                }
            }
            fetch(url, {
                method: 'POST',
                credentials: 'include',
                keepalive: true,
                headers: buildAuthHeaders(true),
                body: payload,
            }).catch(() => {})
        },
        [routeVisitKey, buildAuthHeaders]
    )

    const trackClick = useCallback(
        (adId: string) => {
            if (!adId || typeof window === 'undefined') return
            const url = `${baseUrl}/api/v1/telemetry/p/`
            const payload = JSON.stringify({
                id: adId,
                ad_id: adId,
                event: 'click',
                type: 'click',
                ts: Date.now(),
            })
            if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
                try {
                    if (navigator.sendBeacon(url, new Blob([payload], { type: 'application/json' }))) {
                        return
                    }
                } catch {
                    // fallback to fetch
                }
            }
            try {
                fetch(url, {
                    method: 'POST',
                    credentials: 'include',
                    keepalive: true,
                    headers: buildAuthHeaders(true),
                    body: payload,
                }).catch(() => {})
            } catch {
                // Ignore telemetry failure
            }
        },
        [buildAuthHeaders]
    )

    const markDismissed = useCallback((adId: string) => {
        if (!adId) return
        setDismissedIds((prev) => (prev[adId] ? prev : { ...prev, [adId]: true }))
        const prevFreq = readSessionFreq(adId)
        const updated: SessionAdFreqRecord = {
            count: prevFreq.count,
            lastShownAt: prevFreq.lastShownAt,
            lastDismissedAt: Date.now(),
        }
        writeSessionFreq(adId, updated)
        freqSnapshotRef.current.set(adId, updated)
    }, [])

    const refreshAds = useCallback(() => {
        setRefreshNonce((n) => n + 1)
    }, [])

    const popunderButtonConfigs = useMemo(
        () => siteConfig.popunder_button_configs || {},
        [siteConfig.popunder_button_configs]
    )

    const value = useMemo<AdContextValue>(
        () => ({
            ads: rawAds,
            adsByPosition: rawAdsByPosition,
            eligibleAdsByPosition,
            getAdsForPosition,
            posterBadgeAd,
            posterBadgeMedia,
            posterBadgeTarget,
            trackImpression,
            trackClick,
            markDismissed,
            isVip,
            adsEnabled,
            loading,
            popunderButtonConfigs,
            refreshAds,
        }),
        [
            rawAds,
            rawAdsByPosition,
            eligibleAdsByPosition,
            getAdsForPosition,
            posterBadgeAd,
            posterBadgeMedia,
            posterBadgeTarget,
            trackImpression,
            trackClick,
            markDismissed,
            isVip,
            adsEnabled,
            loading,
            popunderButtonConfigs,
            refreshAds,
        ]
    )

    return <AdContext.Provider value={value}>{children}</AdContext.Provider>
}

export const useAds = (): AdContextValue => useContext(AdContext)

export default AdContext
