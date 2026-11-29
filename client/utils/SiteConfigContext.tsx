import React, { createContext, useContext, useEffect, useState, useMemo, useCallback, useRef } from 'react'
import { baseUrl, imageUrl, sanitizeMediaUrl, sanitizeHttpUrl, FALLBACK_POSTER } from 'utils'
import { cdnAssetUrl, setRuntimeCdnConfig } from 'lib/cdn'

export interface FooterLinkItem {
    label: string
    href: string
    is_visible: boolean
}

export interface FooterColumn {
    id?: string
    title: string
    items: FooterLinkItem[]
}

export interface FooterConfig {
    tagline: string
    socials: {
        facebook: string
        tiktok: string
        youtube: string
        telegram: string
        zalo: string
    }
    columns: FooterColumn[]
    apps_enabled: boolean
    apps_title: string
    apps_description: string
    app_store_url: string
    google_play_url: string
    smart_tv_url: string
    support_title: string
    support_subtitle: string
    support_email: string
    support_telegram: string
    support_hotline: string
    support_zalo: string
    support_fanpage: string
    copyright_text: string
    dmca_text: string
}

export const DEFAULT_FOOTER_CONFIG: FooterConfig = {
    tagline: '',
    socials: {
        facebook: '',
        tiktok: '',
        youtube: '',
        telegram: '',
        zalo: '',
    },
    columns: [],
    apps_enabled: false,
    apps_title: '',
    apps_description: '',
    app_store_url: '',
    google_play_url: '',
    smart_tv_url: '',
    support_title: '',
    support_subtitle: '',
    support_email: '',
    support_telegram: '',
    support_hotline: '',
    support_zalo: '',
    support_fanpage: '',
    copyright_text: '',
    dmca_text: '',
}

export interface HeaderCategoryItem {
    id: string
    label: string
    href: string
    icon?: string
    badge?: string
}

export interface ExplorePillItem {
    id: string
    label: string
    query: string
}

export interface TopicCardItem {
    title: string
    href: string
}

export interface TrendingKeywordItem {
    label: string
    href: string
}

export interface StreamingServerConfigItem {
    id: string
    name: string
    stream_type?: string
    priority?: number
    is_active?: boolean
}

export interface PopunderButtonRule {
    enabled: boolean
    url?: string
    cooldown_sec?: number
}

export type PopunderButtonConfigs = Record<string, PopunderButtonRule>

export interface SiteConfig {
    site_name: string
    site_title?: string
    site_slogan: string
    site_url?: string
    site_logo: string
    site_favicon: string
    site_favicon_url?: string
    custom_banner_image?: string
    theme_preset: string
    theme_primary_color: string
    theme_bg_style: string
    theme_bg_surface?: string
    theme_bg_elevated?: string
    theme_border_subtle?: string
    theme_text_primary?: string
    accent?: string
    theme_ambient_glow?: boolean
    theme_surface_brightness?: string
    theme_card_glow?: boolean
    theme_hero_spotlight?: boolean
    header_announcement_enabled: boolean
    header_announcement_text: string
    header_announcement_link: string
    footer_contact_email: string
    footer_contact_telegram: string
    footer_contact_hotline: string
    footer_contact_zalo: string
    footer_contact_facebook: string
    footer_contact_address: string
    footer_copyright_text: string
    footer_dmca_text: string
    custom_css: string
    watch_vpn_notice?: string
    watch_server_notice?: string
    watch_custom_banner?: string
    ads_master_enabled?: boolean
    ads_hide_for_vip?: boolean
    popunder_enabled?: boolean
    popunder_frequency_per_day?: number
    popunder_delay_sec?: number
    popunder_cooldown_sec?: number
    popunder_cooldown_minutes?: number
    popunder_triggers?: Record<string, boolean | { enabled?: boolean; cooldown_sec?: number }> | string[]
    popunder_button_configs?: PopunderButtonConfigs
    header_categories?: HeaderCategoryItem[]
    explore_pills?: ExplorePillItem[]
    topic_cards?: TopicCardItem[]
    trending_keywords?: (TrendingKeywordItem | string)[]
    streaming_servers?: StreamingServerConfigItem[]
    promo_banner?: Record<string, any> | null
    cdn_base_url?: string
    cdn_proxy_images?: boolean
    cdn_proxy_hls?: boolean
    cdn_hls_segment_mode?: 'direct' | 'proxy'
    cdn_allowed_image_domains?: string
    emergency_mode?: boolean
}

export const DEFAULT_SITE_CONFIG: SiteConfig = {
    site_name: 'MeoPhim',
    site_title: 'MeoPhim - Thế Giới Phim Điện Ảnh Chuẩn HD',
    site_slogan: 'Xem Phim HD Vietsub Miễn Phí Tốc Độ Cao',
    site_url: process.env.NEXT_PUBLIC_SITE_URL || '',
    site_logo: cdnAssetUrl('/branding/meo-avatar.webp'),
    site_favicon: cdnAssetUrl('/favicon.ico'),
    cdn_base_url: '',
    cdn_proxy_images: true,
    cdn_proxy_hls: true,
    cdn_hls_segment_mode: 'direct',
    cdn_allowed_image_domains: '',
    emergency_mode: false,
    theme_preset: 'midnight-slate',
    theme_primary_color: '#FF5500',
    theme_bg_style: '#0B0E17',
    theme_bg_surface: '#141724',
    theme_bg_elevated: '#1C2033',
    theme_border_subtle: 'rgba(255, 255, 255, 0.1)',
    theme_text_primary: '#FFFFFF',
    accent: '#FF5500',
    theme_ambient_glow: true,
    theme_surface_brightness: 'comfortable',
    theme_card_glow: true,
    theme_hero_spotlight: true,
    header_announcement_enabled: false,
    header_announcement_text: '',
    header_announcement_link: '',
    footer_contact_email: '',
    footer_contact_telegram: '',
    footer_contact_hotline: '',
    footer_contact_zalo: '',
    footer_contact_facebook: '',
    footer_contact_address: '',
    footer_copyright_text: '',
    footer_dmca_text: '',
    custom_css: '',
    watch_vpn_notice: 'Lưu ý: Không bật VPN hoặc DNS khi xem phim để tránh bị giảm tốc độ và gián đoạn đường truyền.',
    watch_server_notice: 'Nếu xem bị giật hoặc đứng hình, hãy bấm đổi sang Server khác bên dưới.',
    watch_custom_banner: '',
    ads_master_enabled: true,
    ads_hide_for_vip: true,
    popunder_enabled: false,
    popunder_frequency_per_day: 3,
    popunder_delay_sec: 10,
    popunder_button_configs: {},
}

interface SiteConfigContextType {
    config: SiteConfig
    footerConfig: FooterConfig
    loading: boolean
    refreshConfig: () => Promise<void>
    eyeComfortMode: boolean
    toggleEyeComfortMode: () => void
    resetThemeToDefault?: () => Promise<void>
}

const SiteConfigContext = createContext<SiteConfigContextType>({
    config: DEFAULT_SITE_CONFIG,
    footerConfig: DEFAULT_FOOTER_CONFIG,
    loading: false,
    refreshConfig: async () => {},
    eyeComfortMode: false,
    toggleEyeComfortMode: () => {},
    resetThemeToDefault: async () => {},
})

const STORAGE_KEY = 'meophim_site_config_v5'
const FOOTER_STORAGE_KEY = 'meophim_footer_config_v1'
const EYE_COMFORT_KEY = 'meophim_eye_comfort_mode'

const HEX_COLOR_RE = /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/

const sanitizeHexColor = (val?: string | null, fallback = '#ff5e1a'): string => {
    if (!val || typeof val !== 'string') return fallback
    const trimmed = val.trim()
    if (!HEX_COLOR_RE.test(trimmed)) return fallback
    if (trimmed.length === 4) {
        const [, r, g, b] = trimmed
        return `#${r}${r}${g}${g}${b}${b}`
    }
    return trimmed
}

export const hexToRgbTuple = (hex: string, fallback = '17 17 17'): string => {
    const clean = sanitizeHexColor(hex, '')
    if (!clean) return fallback
    const raw = clean.slice(1)
    const r = parseInt(raw.slice(0, 2), 16)
    const g = parseInt(raw.slice(2, 4), 16)
    const b = parseInt(raw.slice(4, 6), 16)
    if (!Number.isFinite(r) || !Number.isFinite(g) || !Number.isFinite(b)) {
        return fallback
    }
    return `${r} ${g} ${b}`
}

const sanitizeCustomCss = (val?: string | null): string => {
    if (!val || typeof val !== 'string') return ''
    let clean = val.replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g, '')
    let prev = ''
    let passes = 0
    while (clean !== prev && passes < 15) {
        prev = clean
        clean = clean
            .replace(/\/\*[\s\S]*?\*\//g, '')
            .replace(/\\/g, '')
            .replace(/@import\b[^;{}\r\n]*;?/gi, '')
            .replace(/@import/gi, '')
            .replace(/url\s*\(/gi, '')
            .replace(/expression\s*\(/gi, '')
            .replace(/behavior\s*:/gi, '')
            .replace(/-moz-binding\s*:/gi, '')
            .replace(/javascript\s*:/gi, '')
            .replace(/vbscript\s*:/gi, '')
            .replace(/<\s*\/\s*style/gi, '')
            .replace(/<\s*\/?\s*(?:style|script)\b/gi, '')
        passes += 1
    }
    if (
        /@import|url\s*\(|expression\s*\(|behavior\s*:|-moz-binding\s*:|javascript\s*:|vbscript\s*:|<\s*\/\s*style/i.test(
            clean
        )
    ) {
        return ''
    }
    return clean.trim()
}

const sanitizePlainTextBanner = (raw?: string | null): string => {
    if (!raw || typeof raw !== 'string') return ''
    let clean = raw
    let prev = ''
    let passes = 0
    while (clean !== prev && passes < 10) {
        prev = clean
        clean = clean
            .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '')
            .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, '')
            .replace(/<[^>]*>/g, '')
        passes += 1
    }
    return clean
        .replace(/[<>]/g, '')
        .replace(/[\u0000-\u001F\u007F]/g, ' ')
        .replace(/\s+/g, ' ')
        .trim()
        .slice(0, 500)
}

const sanitizeZaloUrl = (val?: string | null): string => {
    if (!val || typeof val !== 'string') return ''
    const trimmed = val.trim()
    if (!trimmed) return ''
    const directUrl = sanitizeHttpUrl(trimmed)
    if (directUrl) return directUrl
    if (/^[a-z][a-z0-9+.-]*:/i.test(trimmed) || trimmed.startsWith('//')) {
        return ''
    }
    return `https://zalo.me/${encodeURIComponent(trimmed)}`
}

const cleanConfigMediaField = (val?: string | null, fallback = '/branding/meo-avatar.webp'): string => {
    const resolvedFallback = cdnAssetUrl(fallback)
    if (!val || typeof val !== 'string' || !val.trim()) return resolvedFallback
    const raw = val.trim()
    if (/^[a-zA-Z]:[\\/]/.test(raw) || raw.includes(':\\') || raw.includes('\\')) {
        return cdnAssetUrl('/branding/meo-avatar.webp')
    }
    const sanitized = sanitizeMediaUrl(raw)
    if (!sanitized) return resolvedFallback
    const resolved = imageUrl(sanitized)
    if (!resolved || resolved === FALLBACK_POSTER) return resolvedFallback
    return resolved
}

const sanitizeSiteConfigPayload = (raw: unknown): SiteConfig => {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
        return DEFAULT_SITE_CONFIG
    }
    const rawObj = raw as Record<string, any>
    const nestedTheme = rawObj.theme && typeof rawObj.theme === 'object' && !Array.isArray(rawObj.theme)
        ? (rawObj.theme as Record<string, any>)
        : {}
    const mergedRaw = { ...rawObj, ...nestedTheme }
    const resolvedProxyImages =
        typeof mergedRaw.cdn_proxy_images === 'boolean'
            ? mergedRaw.cdn_proxy_images
            : typeof mergedRaw.cdn_proxy_images === 'string'
            ? !['false', '0', 'no', 'off'].includes(mergedRaw.cdn_proxy_images.trim().toLowerCase())
            : true
    const resolvedProxyHls =
        typeof mergedRaw.cdn_proxy_hls === 'boolean'
            ? mergedRaw.cdn_proxy_hls
            : typeof mergedRaw.cdn_proxy_hls === 'string'
            ? !['false', '0', 'no', 'off'].includes(mergedRaw.cdn_proxy_hls.trim().toLowerCase())
            : true
    const resolvedAllowedDomains =
        typeof mergedRaw.cdn_allowed_image_domains === 'string'
            ? mergedRaw.cdn_allowed_image_domains.trim()
            : Array.isArray(mergedRaw.cdn_allowed_image_domains)
            ? mergedRaw.cdn_allowed_image_domains.filter((d: unknown) => typeof d === 'string').join(',')
            : ''
    const rawSegmentMode =
        typeof mergedRaw.cdn_hls_segment_mode === 'string'
            ? mergedRaw.cdn_hls_segment_mode.trim().toLowerCase()
            : ''
    const resolvedHlsSegmentMode: 'direct' | 'proxy' =
        rawSegmentMode === 'proxy' ? 'proxy' : 'direct'
    const resolvedEmergencyMode =
        typeof mergedRaw.emergency_mode === 'boolean'
            ? mergedRaw.emergency_mode
            : typeof mergedRaw.emergency_mode === 'string'
            ? ['true', '1', 'yes', 'on'].includes(mergedRaw.emergency_mode.trim().toLowerCase())
            : false

    setRuntimeCdnConfig({
        cdnBaseUrl: typeof mergedRaw.cdn_base_url === 'string' ? mergedRaw.cdn_base_url : '',
        proxyImages: resolvedProxyImages,
        proxyHls: resolvedProxyHls,
        allowedImageDomains: resolvedAllowedDomains,
    })

    const merged: SiteConfig = {
        ...DEFAULT_SITE_CONFIG,
        ...(mergedRaw as Partial<SiteConfig>),
        cdn_proxy_images: resolvedProxyImages,
        cdn_proxy_hls: resolvedProxyHls,
        cdn_hls_segment_mode: resolvedHlsSegmentMode,
        cdn_allowed_image_domains: resolvedAllowedDomains,
        emergency_mode: resolvedEmergencyMode,
    }

    // Support appearance config endpoint schema or legacy site-config
    if (mergedRaw.bg_base) merged.theme_bg_style = mergedRaw.bg_base
    if (mergedRaw.accent) merged.theme_primary_color = mergedRaw.accent
    if (mergedRaw.bg_surface) merged.theme_bg_surface = mergedRaw.bg_surface
    if (mergedRaw.bg_elevated) merged.theme_bg_elevated = mergedRaw.bg_elevated
    if (mergedRaw.border_subtle) merged.theme_border_subtle = mergedRaw.border_subtle
    if (mergedRaw.text_primary) merged.theme_text_primary = mergedRaw.text_primary
    if (mergedRaw.theme_text_primary) merged.theme_text_primary = mergedRaw.theme_text_primary

    merged.theme_bg_style = sanitizeHexColor(merged.theme_bg_style, '#0B0E17')
    merged.theme_primary_color = sanitizeHexColor(merged.theme_primary_color, '#FF5500')
    merged.theme_bg_surface = sanitizeHexColor(merged.theme_bg_surface, '#141724')
    merged.theme_bg_elevated = sanitizeHexColor(merged.theme_bg_elevated, '#1C2033')
    merged.theme_text_primary = sanitizeHexColor(merged.theme_text_primary, '#FFFFFF')

    merged.site_logo = cleanConfigMediaField(merged.site_logo, '/branding/meo-avatar.webp')
    merged.site_favicon = cleanConfigMediaField(
        merged.site_favicon || merged.site_favicon_url,
        '/favicon.ico'
    )
    if (merged.site_favicon_url) {
        merged.site_favicon_url = cleanConfigMediaField(merged.site_favicon_url, '/favicon.ico')
    }
    if (merged.custom_banner_image) {
        merged.custom_banner_image = cleanConfigMediaField(merged.custom_banner_image, '/branding/meo-avatar.webp')
    }
    if (typeof merged.watch_custom_banner === 'string') {
        merged.watch_custom_banner = sanitizePlainTextBanner(merged.watch_custom_banner)
    } else {
        merged.watch_custom_banner = ''
    }

    merged.header_announcement_link = sanitizeHttpUrl(merged.header_announcement_link, true)
    merged.footer_contact_facebook = sanitizeHttpUrl(merged.footer_contact_facebook)
    merged.footer_contact_telegram = sanitizeHttpUrl(merged.footer_contact_telegram)
    merged.footer_contact_zalo = sanitizeZaloUrl(merged.footer_contact_zalo)
    merged.custom_css = sanitizeCustomCss(merged.custom_css)

    // Normalize popunder settings & 10-button configs
    if (typeof mergedRaw.popunder_enabled === 'string') {
        merged.popunder_enabled = !['false', '0', 'no', 'off'].includes(
            mergedRaw.popunder_enabled.trim().toLowerCase()
        )
    } else if (typeof mergedRaw.popunder_enabled === 'boolean') {
        merged.popunder_enabled = mergedRaw.popunder_enabled
    }

    if (mergedRaw.popunder_frequency_per_day !== undefined) {
        const freq = Number(mergedRaw.popunder_frequency_per_day)
        merged.popunder_frequency_per_day = Number.isFinite(freq) && freq > 0 ? Math.floor(freq) : 3
    }

    if (mergedRaw.popunder_delay_sec !== undefined) {
        const delay = Number(mergedRaw.popunder_delay_sec)
        merged.popunder_delay_sec = Number.isFinite(delay) && delay >= 0 ? Math.floor(delay) : 0
    }

    let rawBtnConfigs: unknown = mergedRaw.popunder_button_configs
    if (typeof rawBtnConfigs === 'string') {
        try {
            rawBtnConfigs = JSON.parse(rawBtnConfigs)
        } catch {
            rawBtnConfigs = {}
        }
    }
    const cleanBtnConfigs: PopunderButtonConfigs = {}
    if (rawBtnConfigs && typeof rawBtnConfigs === 'object' && !Array.isArray(rawBtnConfigs)) {
        Object.entries(rawBtnConfigs as Record<string, any>).forEach(([key, rule]) => {
            if (!rule || typeof rule !== 'object') return
            const cleanKey = String(key).trim()
            if (!cleanKey) return
            const safeUrl = typeof rule.url === 'string' ? sanitizeHttpUrl(rule.url.trim(), true) : ''
            const cd = Number(rule.cooldown_sec)
            cleanBtnConfigs[cleanKey] = {
                enabled: rule.enabled === true || rule.enabled === 'true' || rule.enabled === 1,
                url: safeUrl || '',
                cooldown_sec: Number.isFinite(cd) && cd >= 0 ? Math.floor(cd) : 0,
            }
        })
    }
    merged.popunder_button_configs = cleanBtnConfigs

    return merged
}

const cleanString = (val: unknown): string => (typeof val === 'string' ? val.trim() : '')

const cleanTelegramUrlOrHandle = (val: unknown): string => {
    const trimmed = cleanString(val)
    if (!trimmed) return ''
    const direct = sanitizeHttpUrl(trimmed)
    if (direct) return direct
    if (/^[a-z][a-z0-9+.-]*:/i.test(trimmed) || trimmed.startsWith('//')) return ''
    return trimmed
}

export const normalizeFooterConfig = (
    raw: unknown,
    fallbackSiteConfig?: Partial<SiteConfig>
): FooterConfig => {
    const obj =
        raw && typeof raw === 'object' && !Array.isArray(raw)
            ? (raw as Record<string, any>)
            : {}
    const payload =
        obj.footer && typeof obj.footer === 'object' && !Array.isArray(obj.footer)
            ? (obj.footer as Record<string, any>)
            : obj.config && typeof obj.config === 'object' && !Array.isArray(obj.config)
            ? (obj.config as Record<string, any>)
            : obj

    const socialsRaw =
        payload.socials && typeof payload.socials === 'object' ? payload.socials : {}
    const appsRaw = payload.apps && typeof payload.apps === 'object' ? payload.apps : {}
    const supportRaw =
        payload.support && typeof payload.support === 'object' ? payload.support : {}

    const rawColumns = Array.isArray(payload.columns) ? payload.columns : []
    const columns: FooterColumn[] = rawColumns
        .filter((col): col is Record<string, any> => Boolean(col && typeof col === 'object'))
        .map((col, idx) => ({
            id: cleanString(col.id) || `col-${idx + 1}`,
            title: cleanString(col.title),
            items: Array.isArray(col.items)
                ? col.items
                      .filter(
                          (item): item is Record<string, any> =>
                              Boolean(item && typeof item === 'object')
                      )
                      .map((item) => ({
                          label: cleanString(item.label),
                          href: sanitizeHttpUrl(cleanString(item.href), true),
                          is_visible: item.is_visible !== false,
                      }))
                : [],
        }))

    const fb = fallbackSiteConfig || {}

    return {
        tagline: cleanString(payload.tagline ?? payload.footer_tagline ?? fb.site_slogan),
        socials: {
            facebook: sanitizeHttpUrl(
                cleanString(
                    socialsRaw.facebook ??
                        payload.facebook_url ??
                        payload.footer_contact_facebook ??
                        fb.footer_contact_facebook
                )
            ),
            tiktok: sanitizeHttpUrl(cleanString(socialsRaw.tiktok ?? payload.tiktok_url)),
            youtube: sanitizeHttpUrl(cleanString(socialsRaw.youtube ?? payload.youtube_url)),
            telegram: cleanTelegramUrlOrHandle(
                socialsRaw.telegram ??
                    payload.telegram_url ??
                    payload.footer_contact_telegram ??
                    fb.footer_contact_telegram
            ),
            zalo: sanitizeZaloUrl(
                cleanString(
                    socialsRaw.zalo ??
                        payload.zalo_url ??
                        payload.footer_contact_zalo ??
                        fb.footer_contact_zalo
                )
            ),
        },
        columns,
        apps_enabled: Boolean(payload.apps_enabled ?? appsRaw.enabled ?? false),
        apps_title: cleanString(payload.apps_title ?? appsRaw.title),
        apps_description: cleanString(payload.apps_description ?? appsRaw.description),
        app_store_url: sanitizeHttpUrl(cleanString(payload.app_store_url ?? appsRaw.app_store_url)),
        google_play_url: sanitizeHttpUrl(
            cleanString(payload.google_play_url ?? appsRaw.google_play_url)
        ),
        smart_tv_url: sanitizeHttpUrl(cleanString(payload.smart_tv_url ?? appsRaw.smart_tv_url)),
        support_title: cleanString(payload.support_title ?? supportRaw.title),
        support_subtitle: cleanString(
            payload.support_subtitle ??
                supportRaw.subtitle ??
                payload.footer_contact_address ??
                fb.footer_contact_address
        ),
        support_email: cleanString(
            payload.support_email ??
                supportRaw.email ??
                payload.footer_contact_email ??
                fb.footer_contact_email
        ),
        support_telegram: cleanTelegramUrlOrHandle(
            payload.support_telegram ??
                supportRaw.telegram ??
                payload.footer_contact_telegram ??
                fb.footer_contact_telegram
        ),
        support_hotline: cleanString(
            payload.support_hotline ??
                supportRaw.hotline ??
                payload.footer_contact_hotline ??
                fb.footer_contact_hotline
        ),
        support_zalo: sanitizeZaloUrl(
            cleanString(
                payload.support_zalo ??
                    supportRaw.zalo ??
                    payload.footer_contact_zalo ??
                    fb.footer_contact_zalo
            )
        ),
        support_fanpage: sanitizeHttpUrl(
            cleanString(
                payload.support_fanpage ??
                    supportRaw.fanpage ??
                    payload.footer_contact_facebook ??
                    fb.footer_contact_facebook
            )
        ),
        copyright_text: cleanString(
            payload.copyright_text ?? payload.footer_copyright_text ?? fb.footer_copyright_text
        ),
        dmca_text: cleanString(
            payload.dmca_text ?? payload.footer_dmca_text ?? fb.footer_dmca_text
        ),
    }
}

export const SiteConfigProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
    const [config, setConfig] = useState<SiteConfig>(DEFAULT_SITE_CONFIG)
    const [footerConfig, setFooterConfig] = useState<FooterConfig>(DEFAULT_FOOTER_CONFIG)
    const [eyeComfortMode, setEyeComfortMode] = useState<boolean>(false)
    const [loading, setLoading] = useState(false)
    const eyeComfortRef = useRef<boolean>(false)
    eyeComfortRef.current = eyeComfortMode

    const applyThemeStyles = useCallback((cfg: SiteConfig, isComfort: boolean) => {
        if (typeof document === 'undefined') return

        const rawPrimary = typeof cfg.theme_primary_color === 'string' ? cfg.theme_primary_color.trim() : ''
        const accent = sanitizeHexColor(rawPrimary, '#FF5500')

        const rawBg = typeof cfg.theme_bg_style === 'string' ? cfg.theme_bg_style.trim() : '#0B0E17'
        const safeBg = sanitizeHexColor(rawBg, '#0B0E17')
        const bgBase = isComfort ? '#0E111B' : safeBg

        const rawSurface = typeof cfg.theme_bg_surface === 'string' ? cfg.theme_bg_surface.trim() : '#141724'
        const bgSurface = isComfort ? '#171A27' : sanitizeHexColor(rawSurface, '#141724')

        const rawElevated = typeof cfg.theme_bg_elevated === 'string' ? cfg.theme_bg_elevated.trim() : '#1C2033'
        const bgElevated = isComfort ? '#1F2437' : sanitizeHexColor(rawElevated, '#1C2033')

        const rawBorderSubtle = typeof cfg.theme_border_subtle === 'string' ? cfg.theme_border_subtle.trim() : ''
        const isSafeBorder = /^(#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})|rgba?\([^)]+\)|hsla?\([^)]+\))$/.test(rawBorderSubtle)
        const borderSubtle = isSafeBorder ? rawBorderSubtle : 'rgba(255, 255, 255, 0.1)'

        const rawText = typeof cfg.theme_text_primary === 'string' ? cfg.theme_text_primary.trim() : ''
        const textPrimary = sanitizeHexColor(rawText, '#FFFFFF')

        const bgPageRgb = hexToRgbTuple(bgBase, '11 14 23')
        const accentRgb = hexToRgbTuple(accent, '255 85 0')

        // Apply theme color values directly to document.documentElement.style
        const rootStyle = document.documentElement.style
        rootStyle.backgroundColor = bgBase
        rootStyle.setProperty('--bg-page', bgBase)
        rootStyle.setProperty('--bg-page-rgb', bgPageRgb)
        rootStyle.setProperty('--bg-primary', bgBase)
        rootStyle.setProperty('--bg-base', bgBase)
        rootStyle.setProperty('--theme-bg', bgBase)
        rootStyle.setProperty('--bg-surface', bgSurface)
        rootStyle.setProperty('--theme-surface', bgSurface)
        rootStyle.setProperty('--bg-elevated', bgElevated)
        rootStyle.setProperty('--border-subtle', borderSubtle)
        rootStyle.setProperty('--theme-border', borderSubtle)
        rootStyle.setProperty('--accent', accent)
        rootStyle.setProperty('--accent-rgb', accentRgb)
        rootStyle.setProperty('--theme-primary', accent)
        rootStyle.setProperty('--accent-primary', accent)
        rootStyle.setProperty('--accent-brand', accent)
        rootStyle.setProperty('--brand-primary', accent)
        rootStyle.setProperty('--text-primary', textPrimary)

        document.body.style.backgroundColor = bgBase

        let styleTag = document.getElementById('dynamic-site-theme') as HTMLStyleElement | null
        if (!styleTag) {
            styleTag = document.createElement('style')
            styleTag.id = 'dynamic-site-theme'
            document.head.appendChild(styleTag)
        }

        styleTag.textContent = `
            :root {
                --bg-page: ${bgBase};
                --bg-page-rgb: ${bgPageRgb};
                --bg-primary: ${bgBase};
                --bg-base: ${bgBase};
                --theme-bg: ${bgBase};
                --bg-surface: ${bgSurface};
                --theme-surface: ${bgSurface};
                --bg-elevated: ${bgElevated};
                --border-subtle: ${borderSubtle};
                --theme-border: ${borderSubtle};
                --accent: ${accent};
                --accent-rgb: ${accentRgb};
                --theme-primary: ${accent};
                --accent-primary: ${accent};
                --accent-brand: ${accent};
                --brand-primary: ${accent};
                --text-primary: ${textPrimary};
            }
            body, html, #__next {
                background-color: var(--bg-page) !important;
                color: var(--text-primary, #FFFFFF) !important;
            }
            .royal-glass {
                background: var(--bg-surface) !important;
                border-color: var(--border-subtle) !important;
            }
            .dynamic-theme-border {
                border-color: ${accent}45 !important;
            }
            .dynamic-theme-bg {
                background-color: ${accent}22 !important;
                color: ${accent} !important;
            }
        `

        const safeCustomCss = sanitizeCustomCss(cfg.custom_css)
        let customCssTag = document.getElementById('dynamic-custom-css') as HTMLStyleElement | null
        if (safeCustomCss) {
            if (!customCssTag) {
                customCssTag = document.createElement('style')
                customCssTag.id = 'dynamic-custom-css'
                document.head.appendChild(customCssTag)
            }
            customCssTag.textContent = safeCustomCss
        } else if (customCssTag) {
            customCssTag.textContent = ''
        }

        const safeFavicon = sanitizeHttpUrl(cfg.site_favicon, true)
        if (safeFavicon) {
            const link = document.querySelector("link[rel*='icon']") as HTMLLinkElement | null
            if (link) {
                link.href = safeFavicon
            }
        }
    }, [])

    const toggleEyeComfortMode = useCallback(() => {
        const next = !eyeComfortRef.current
        eyeComfortRef.current = next
        setEyeComfortMode(next)
        if (typeof window !== 'undefined') {
            try {
                localStorage.setItem(EYE_COMFORT_KEY, String(next))
            } catch (e) {
                // Ignore storage errors
            }
        }
    }, [])

    const fetchConfig = useCallback(async () => {
        try {
            setLoading(true)
            let data: any = null
            let footerData: any = null

            const siteConfigPromise = (async () => {
                const [appData, siteData] = await Promise.all([
                    fetch(`${baseUrl}/api/appearance/config/`)
                        .then((r) => (r.ok ? r.json() : null))
                        .catch(() => null),
                    fetch(`${baseUrl}/api/movies/site-config/`)
                        .then((r) => (r.ok ? r.json() : null))
                        .catch(() => null),
                ])
                if (!appData && !siteData) return null
                const appTheme =
                    appData && typeof appData === 'object' && appData.theme && typeof appData.theme === 'object'
                        ? appData.theme
                        : {}
                return {
                    ...(siteData && typeof siteData === 'object' ? siteData : {}),
                    ...(appData && typeof appData === 'object' ? appData : {}),
                    ...appTheme,
                }
            })()

            const footerConfigPromise = (async () => {
                try {
                    const res = await fetch(`${baseUrl}/api/site-config/footer/`)
                    if (res.ok) {
                        return await res.json()
                    }
                } catch {
                    // Silently fallback
                }
                return null
            })()

            ;[data, footerData] = await Promise.all([siteConfigPromise, footerConfigPromise])

            let mergedSite: SiteConfig | undefined
            if (data) {
                mergedSite = sanitizeSiteConfigPayload(data)
                setConfig(mergedSite)
                if (typeof window !== 'undefined') {
                    try {
                        localStorage.setItem(STORAGE_KEY, JSON.stringify(mergedSite))
                    } catch (e) {
                        // Ignore storage errors
                    }
                }
            }

            if (footerData || mergedSite) {
                const normalizedFooter = normalizeFooterConfig(footerData || mergedSite, mergedSite)
                setFooterConfig(normalizedFooter)
                if (typeof window !== 'undefined') {
                    try {
                        localStorage.setItem(FOOTER_STORAGE_KEY, JSON.stringify(normalizedFooter))
                    } catch (e) {
                        // Ignore storage errors
                    }
                }
            }
        } catch (e) {
            // Keep existing/cached or default Midnight Slate preset on error
        } finally {
            setLoading(false)
        }
    }, [])

    // Hydrate cached client preferences strictly after mount to prevent SSR mismatch
    useEffect(() => {
        if (typeof window === 'undefined') return
        let hydratedSite: SiteConfig | undefined
        try {
            const cached = localStorage.getItem(STORAGE_KEY)
            if (cached) {
                const parsed = JSON.parse(cached)
                hydratedSite = sanitizeSiteConfigPayload(parsed)
                setConfig(hydratedSite)
            }
        } catch (e) {
            // Ignore parse/storage errors
        }
        try {
            const cachedFooter = localStorage.getItem(FOOTER_STORAGE_KEY)
            if (cachedFooter) {
                const parsedFooter = JSON.parse(cachedFooter)
                setFooterConfig(normalizeFooterConfig(parsedFooter, hydratedSite))
            }
        } catch (e) {
            // Ignore parse/storage errors
        }
        try {
            const savedComfort = localStorage.getItem(EYE_COMFORT_KEY) === 'true'
            if (savedComfort) {
                eyeComfortRef.current = true
                setEyeComfortMode(true)
            }
        } catch (e) {
            // Ignore storage errors
        }
    }, [])

    // Network config fetch runs independently on mount
    useEffect(() => {
        fetchConfig()
    }, [fetchConfig])

    // Hydrate reactive runtime CDN configuration whenever SiteConfig updates
    useEffect(() => {
        setRuntimeCdnConfig({
            cdnBaseUrl: config.cdn_base_url || '',
            proxyImages: config.cdn_proxy_images !== false,
            proxyHls: config.cdn_proxy_hls !== false,
            allowedImageDomains: config.cdn_allowed_image_domains || '',
        })
    }, [
        config.cdn_base_url,
        config.cdn_proxy_images,
        config.cdn_proxy_hls,
        config.cdn_allowed_image_domains,
    ])

    const resetThemeToDefault = useCallback(async () => {
        const defaultPalette: Partial<SiteConfig> = {
            theme_preset: 'midnight-slate',
            theme_primary_color: '#FF5500',
            theme_bg_style: '#0B0E17',
            theme_bg_surface: '#141724',
            theme_bg_elevated: '#1C2033',
            theme_border_subtle: 'rgba(255, 255, 255, 0.1)',
            theme_text_primary: '#FFFFFF',
            accent: '#FF5500',
        }
        applyThemeStyles({ ...config, ...defaultPalette }, eyeComfortRef.current)
        setConfig((prev) => ({ ...prev, ...defaultPalette }))
        if (typeof window !== 'undefined') {
            try {
                localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...config, ...defaultPalette }))
            } catch {}
        }
        try {
            await fetch(`${baseUrl}/api/appearance/config/`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    theme_preset: 'midnight_slate',
                    bg_base: '#0B0E17',
                    bg_surface: '#141724',
                    bg_elevated: '#1C2033',
                    border_subtle: 'rgba(255, 255, 255, 0.1)',
                    accent: '#FF5500',
                    text_primary: '#FFFFFF',
                    theme_bg_style: '#0B0E17',
                    theme_surface_color: '#141724',
                    theme_border_color: 'rgba(255, 255, 255, 0.1)',
                    theme_primary_color: '#FF5500',
                    theme_text_primary: '#FFFFFF',
                    updated_at: new Date().toISOString(),
                }),
            })
        } catch {}
    }, [config, applyThemeStyles])

    // Theme styles reactively apply whenever config or eyeComfortMode changes
    useEffect(() => {
        applyThemeStyles(config, eyeComfortMode)
    }, [config, eyeComfortMode, applyThemeStyles])

    const value = useMemo(
        () => ({
            config,
            footerConfig,
            loading,
            refreshConfig: fetchConfig,
            eyeComfortMode,
            toggleEyeComfortMode,
            resetThemeToDefault,
        }),
        [config, footerConfig, loading, fetchConfig, eyeComfortMode, toggleEyeComfortMode, resetThemeToDefault]
    )

    return <SiteConfigContext.Provider value={value}>{children}</SiteConfigContext.Provider>
}

export const useSiteConfig = () => useContext(SiteConfigContext)
