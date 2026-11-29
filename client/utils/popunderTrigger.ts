import { AdItem, sanitizeSafeAdUrl } from 'contexts/AdContext'
import type { PopunderButtonConfigs, PopunderButtonRule, SiteConfig } from 'utils/SiteConfigContext'

export type PopunderButtonKey =
    | 'hero_watch_now'
    | 'movie_card_click'
    | 'player_play_pause'
    | 'player_fullscreen'
    | 'player_next_episode'
    | 'player_settings'
    // Preserved for type compatibility but strictly blocked from firing:
    | 'preroll_mute'
    | 'preroll_skip'
    | 'episode_select'
    | 'server_audio_switch'

export type PopunderTriggerKey = PopunderButtonKey | string

export interface PopunderButtonDefinition {
    key: PopunderButtonKey
    label: string
    description: string
}

/**
 * Essential player operations that MUST NEVER trigger popunder ads
 * to protect uninterrupted playback and core navigation UX.
 */
export const ESSENTIAL_PLAYER_OPERATIONS = new Set<string>([
    'server_audio_switch',
    'episode_select',
    'preroll_mute',
    'preroll_skip',
    'volume_toggle',
    'mute_toggle',
    'server_switch',
    'source_switch',
    'change_server',
    'change_episode',
    'player_mute',
    'player_volume',
])

export function isEssentialPlayerOperation(triggerKey?: string): boolean {
    if (!triggerKey) return false
    return ESSENTIAL_PLAYER_OPERATIONS.has(triggerKey.toLowerCase().trim())
}

export const POPUNDER_BUTTON_DEFINITIONS: PopunderButtonDefinition[] = [
    {
        key: 'hero_watch_now',
        label: 'Nút "Xem Ngay" trên Hero Banner',
        description: 'Kích hoạt khi người dùng bấm nút Xem Ngay ở banner nổi bật trang chủ.',
    },
    {
        key: 'movie_card_click',
        label: 'Click Thẻ Phim (Movie Card)',
        description: 'Kích hoạt khi người dùng bấm mở trang xem phim từ danh sách phim.',
    },
    {
        key: 'player_play_pause',
        label: 'Nút Phát / Tạm Dừng (Play / Pause)',
        description: 'Kích hoạt khi bấm nút Xem Phim Ngay, nút Play giữa màn hình hoặc Play/Pause.',
    },
    {
        key: 'player_fullscreen',
        label: 'Nút Toàn Màn Hình (Fullscreen)',
        description: 'Kích hoạt khi người dùng bật/tắt chế độ toàn màn hình trên trình phát.',
    },
    {
        key: 'player_next_episode',
        label: 'Nút Tập Tiếp Theo (Next Episode)',
        description: 'Kích hoạt khi người dùng bấm chuyển sang tập tiếp theo.',
    },
    {
        key: 'player_settings',
        label: 'Nút Cài Đặt Trình Phát (Settings)',
        description: 'Kích hoạt khi mở menu cài đặt chất lượng / tốc độ hoặc chọn cấu hình phát.',
    },
]

export interface TriggerButtonPopunderOptions {
    triggerKey: PopunderTriggerKey
    siteConfig?: (Partial<SiteConfig> & Record<string, any>) | null
    ads?: AdItem[]
    getAdsForPosition?: (position: string) => AdItem[]
    adsEnabled?: boolean
    isVip?: boolean
    pathname?: string
    trackImpression?: (adId: string) => void
    trackClick?: (adId: string) => void
}

export interface PopunderQuotaRecord {
    count: number
    resetAt: number
}

export const POPUNDER_QUOTA_KEY = 'meophim_popunder_quota_v2'
export const POPUNDER_LAST_TRIGGER_KEY = 'meophim_popunder_last_trigger_ts_v1'
export const POPUNDER_PER_TRIGGER_PREFIX = 'meophim_popunder_trigger_ts_'
export const MIN_DEBOUNCE_MS = 1500
export const DEFAULT_BUTTON_COOLDOWN_MS = 15000

export const PROTECTED_POPUNDER_PATHS = [
    '/mralex',
    '/admin',
    '/login',
    '/register',
    '/forgot-password',
    '/profile',
    '/tai-khoan',
]

export function isProtectedPopunderPath(pathname?: string): boolean {
    const clean = String(
        pathname || (typeof window !== 'undefined' ? window.location.pathname : '') || ''
    ).toLowerCase()
    return PROTECTED_POPUNDER_PATHS.some(
        (prefix) => clean === prefix || clean.startsWith(`${prefix}/`)
    )
}

export function resolvePopunderAdUrl(ad?: AdItem | null): string {
    if (!ad || ad.is_active === false) return ''
    return sanitizeSafeAdUrl(ad.target_url, {
        allowLocalMedia: false,
        allowRelativePath: true,
    })
}

export function getPopunderCooldownMs(
    siteConfig?: (Partial<SiteConfig> & Record<string, any>) | null,
    selectedAd?: AdItem | null
): number {
    const globalCfgSec = Number(siteConfig?.popunder_cooldown_sec)
    const globalCfgMin = Number(siteConfig?.popunder_cooldown_minutes)
    const adCfgMin = selectedAd
        ? Number(selectedAd.frequency_capping_minutes ?? selectedAd.cooldown_minutes)
        : NaN

    if (Number.isFinite(globalCfgSec) && globalCfgSec >= 0) {
        return Math.max(MIN_DEBOUNCE_MS, globalCfgSec * 1000)
    }
    if (Number.isFinite(globalCfgMin) && globalCfgMin > 0) {
        return Math.max(MIN_DEBOUNCE_MS, globalCfgMin * 60_000)
    }
    if (Number.isFinite(adCfgMin) && adCfgMin > 0) {
        return Math.max(MIN_DEBOUNCE_MS, adCfgMin * 60_000)
    }
    return DEFAULT_BUTTON_COOLDOWN_MS
}

export function isPopunderInCooldown(
    siteConfig?: (Partial<SiteConfig> & Record<string, any>) | null,
    selectedAd?: AdItem | null
): boolean {
    if (typeof window === 'undefined') return false
    const now = Date.now()
    const lastGlobalTs = readTimestamp(POPUNDER_LAST_TRIGGER_KEY)
    if (lastGlobalTs <= 0) return false
    const cooldownMs = getPopunderCooldownMs(siteConfig, selectedAd)
    return now - lastGlobalTs < cooldownMs
}

export function recordPopunderTrigger(triggerKey?: string): void {
    const now = Date.now()
    writeTimestamp(POPUNDER_LAST_TRIGGER_KEY, now)
    if (triggerKey) {
        writeTimestamp(`${POPUNDER_PER_TRIGGER_PREFIX}${triggerKey}`, now)
    }
}

export function getPopunderQuota(): PopunderQuotaRecord {
    const now = Date.now()
    if (typeof window === 'undefined') {
        return { count: 0, resetAt: now + 24 * 60 * 60 * 1000 }
    }
    try {
        const raw = localStorage.getItem(POPUNDER_QUOTA_KEY)
        if (raw) {
            const parsed = JSON.parse(raw)
            if (parsed && typeof parsed.resetAt === 'number' && now < parsed.resetAt) {
                return {
                    count: Math.max(0, Number(parsed.count) || 0),
                    resetAt: parsed.resetAt,
                }
            }
        }
    } catch {
        // ignore storage errors
    }
    return { count: 0, resetAt: now + 24 * 60 * 60 * 1000 }
}

export function incrementPopunderQuota(currentQuota?: PopunderQuotaRecord): PopunderQuotaRecord {
    const base = currentQuota || getPopunderQuota()
    const nextQuota: PopunderQuotaRecord = {
        count: base.count + 1,
        resetAt: base.resetAt,
    }
    if (typeof window !== 'undefined') {
        try {
            localStorage.setItem(POPUNDER_QUOTA_KEY, JSON.stringify(nextQuota))
        } catch {
            // ignore storage errors
        }
    }
    return nextQuota
}

const getTriggerConfigEntry = (
    siteConfig: (Partial<SiteConfig> & Record<string, any>) | null | undefined,
    triggerKey: string
): { enabled: boolean; cooldownMs: number | null; customUrl: string } => {
    if (!siteConfig) {
        return { enabled: true, cooldownMs: null, customUrl: '' }
    }

    const buttonConfigs: PopunderButtonConfigs | undefined = siteConfig.popunder_button_configs
    if (buttonConfigs && typeof buttonConfigs === 'object' && triggerKey in buttonConfigs) {
        const rule: PopunderButtonRule | undefined = buttonConfigs[triggerKey]
        if (!rule || rule.enabled === false) {
            return { enabled: false, cooldownMs: null, customUrl: '' }
        }
        const safeCustomUrl = rule.url
            ? sanitizeSafeAdUrl(rule.url, { allowLocalMedia: false, allowRelativePath: true })
            : ''
        const rawSec = Number(rule.cooldown_sec)
        const cooldownMs = Number.isFinite(rawSec) && rawSec >= 0 ? rawSec * 1000 : null
        return { enabled: true, cooldownMs, customUrl: safeCustomUrl }
    }

    const flatFlag = siteConfig[`popunder_trigger_${triggerKey}`]
    if (flatFlag === false) {
        return { enabled: false, cooldownMs: null, customUrl: '' }
    }

    const triggersMap = siteConfig.popunder_triggers ?? siteConfig.popunder_button_triggers
    if (Array.isArray(triggersMap)) {
        return {
            enabled: triggersMap.includes(triggerKey),
            cooldownMs: null,
            customUrl: '',
        }
    }

    if (triggersMap && typeof triggersMap === 'object' && triggerKey in triggersMap) {
        const entry = (triggersMap as Record<string, any>)[triggerKey]
        if (entry === false) {
            return { enabled: false, cooldownMs: null, customUrl: '' }
        }
        if (entry && typeof entry === 'object') {
            if (entry.enabled === false) {
                return { enabled: false, cooldownMs: null, customUrl: '' }
            }
            const rawSec = Number(entry.cooldown_sec ?? entry.cooldownSeconds)
            const rawMin = Number(entry.cooldown_minutes ?? entry.cooldownMinutes)
            const cooldownMs =
                Number.isFinite(rawSec) && rawSec >= 0
                    ? rawSec * 1000
                    : Number.isFinite(rawMin) && rawMin >= 0
                    ? rawMin * 60_000
                    : null
            return { enabled: true, cooldownMs, customUrl: '' }
        }
    }

    return { enabled: true, cooldownMs: null, customUrl: '' }
}

const readTimestamp = (key: string): number => {
    try {
        const raw = sessionStorage.getItem(key) || localStorage.getItem(key)
        const parsed = raw ? Number(raw) : 0
        return Number.isFinite(parsed) && parsed > 0 ? parsed : 0
    } catch {
        return 0
    }
}

const writeTimestamp = (key: string, ts: number) => {
    try {
        sessionStorage.setItem(key, String(ts))
    } catch {
        // ignore
    }
    try {
        localStorage.setItem(key, String(ts))
    } catch {
        // ignore
    }
}

export function triggerButtonPopunder(options: TriggerButtonPopunderOptions): boolean
export function triggerButtonPopunder(
    triggerKey: PopunderTriggerKey,
    options: Omit<TriggerButtonPopunderOptions, 'triggerKey'>
): boolean
/**
 * Trigger a popunder ad on explicit player/watch-stage/catalog button interactions.
 * Respects Admin toggles, VIP exemption, daily frequency cap, and cooldowns,
 * and never blocks or interrupts the user's primary UI action.
 */
export function triggerButtonPopunder(
    arg1: TriggerButtonPopunderOptions | PopunderTriggerKey,
    arg2?: Omit<TriggerButtonPopunderOptions, 'triggerKey'>
): boolean {
    if (typeof window === 'undefined') return false

    const options: TriggerButtonPopunderOptions =
        typeof arg1 === 'string'
            ? { ...(arg2 || {}), triggerKey: arg1 }
            : arg1

    try {
        const {
            triggerKey,
            siteConfig,
            ads,
            getAdsForPosition,
            adsEnabled,
            isVip = false,
            pathname,
            trackImpression,
            trackClick,
        } = options

        if (!triggerKey) return false
        // Essential player operations MUST NEVER trigger popunders
        if (isEssentialPlayerOperation(triggerKey)) return false
        if (isProtectedPopunderPath(pathname)) return false

        if (
            adsEnabled === false ||
            siteConfig?.ads_master_enabled === false ||
            siteConfig?.popunder_enabled !== true
        ) {
            return false
        }

        const triggerCfg = getTriggerConfigEntry(siteConfig, triggerKey)
        if (!triggerCfg.enabled) {
            return false
        }

        const candidateAds = Array.isArray(ads)
            ? ads
            : typeof getAdsForPosition === 'function'
            ? getAdsForPosition('popunder')
            : []

        const eligibleAds = candidateAds.filter((ad) => {
            if (!ad || !ad._id || ad.is_active === false) return false
            if (isVip && siteConfig?.ads_hide_for_vip !== false && ad.hide_for_vip !== false) {
                return false
            }
            return Boolean(resolvePopunderAdUrl(ad))
        })

        const quota = getPopunderQuota()
        const maxFrequency = Math.max(1, Number(siteConfig?.popunder_frequency_per_day) || 3)
        if (quota.count >= maxFrequency) return false

        const selectedAd = eligibleAds.length > 0 ? eligibleAds[quota.count % eligibleAds.length] : null
        const targetUrl = triggerCfg.customUrl || (selectedAd ? resolvePopunderAdUrl(selectedAd) : '')
        if (!targetUrl) return false

        if (isVip && siteConfig?.ads_hide_for_vip !== false && (!selectedAd || selectedAd.hide_for_vip !== false)) {
            return false
        }

        // Unified global anti-spam & admin cooldown guard shared across window and button clicks
        if (isPopunderInCooldown(siteConfig, selectedAd)) {
            return false
        }

        const now = Date.now()

        // Per-trigger cooldown if configured
        if (triggerCfg.cooldownMs !== null && triggerCfg.cooldownMs > 0) {
            const lastTriggerTs = readTimestamp(`${POPUNDER_PER_TRIGGER_PREFIX}${triggerKey}`)
            if (lastTriggerTs > 0 && now - lastTriggerTs < triggerCfg.cooldownMs) {
                return false
            }
        }

        const win = window.open(targetUrl, '_blank', 'noopener,noreferrer')
        if (win) {
            try {
                win.blur()
                window.focus()
            } catch {
                // ignore focus errors
            }
        }

        recordPopunderTrigger(triggerKey)
        incrementPopunderQuota(quota)

        if (selectedAd?._id) {
            try {
                trackImpression?.(selectedAd._id)
                trackClick?.(selectedAd._id)
            } catch {
                // ignore telemetry errors
            }
        }

        return true
    } catch {
        return false
    }
}

export default triggerButtonPopunder
