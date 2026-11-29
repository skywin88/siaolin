declare global {
    interface Window {
        __MEOPHIM_DEVTOOLS_LOCKED__?: boolean
        __MEOPHIM_DEVTOOLS_LOCK_REASON__?: string | null
        __MEOPHIM_ON_DEVTOOL_OPEN__?: ((type: unknown) => void) | null
        __MEOPHIM_ON_DEVTOOL_CLOSE__?: (() => void) | null
    }
}

export const DEVTOOLS_LOCKED_STORAGE_KEY = 'antidevtools_locked'
export const DEVTOOLS_BYPASS_STORAGE_KEY = 'meophim_devtools_bypass'
export const ADMIN_TOKEN_STORAGE_KEY = 'meophim_admin_token'
export const DEVTOOLS_LOCKDOWN_EVENT = 'antidevtools:lockdown'
export const DEVTOOLS_UNLOCK_EVENT = 'antidevtools:unlock'

export const BOT_USER_AGENTS =
    /googlebot|bingbot|yandexbot|duckduckbot|slurp|baiduspider|facebookexternalhit|twitterbot|rogerbot|linkedinbot|embedly|quora link preview|showyoubot|outbrain|pinterest|slackbot|vkshare|w3c_validator|whatsapp|flipboard|tumblr|bitlybot|skypeuripreview|nuzzel|discordbot|google-inspectiontool|adsbot-google|zalo/i

export function isBotOrCrawler(): boolean {
    if (typeof navigator === 'undefined') return false
    return BOT_USER_AGENTS.test(navigator.userAgent || '')
}

export function isSmartTVBrowser(): boolean {
    if (typeof navigator === 'undefined') return false
    const ua = navigator.userAgent || ''
    return /smart-?tv|tizen|web0s|webos|googletv|android\s*tv|appletv|hbbtv|netcast|viera|bravia|hisense|philips.*tv|roku|crkey|aft[a-z0-9]+|xbox|playstation/i.test(
        ua
    )
}

export const SENSITIVE_COPY_SELECTOR =
    '[data-player-stage], .meophim-player-root, [data-episode-selector], [data-server-selector], [data-protected-zone]'

/**
 * Pure deterministic hash used to validate sessionStorage bypass tokens without
 * exposing raw secret keys inside SSR HTML scripts.
 */
export function computeBypassToken(rawKey: string): string {
    const input = `${String(rawKey || '').trim()}::meophim_bypass_v1`
    let h1 = 0x811c9dc5
    let h2 = 0x9e3779b9
    for (let i = 0; i < input.length; i += 1) {
        const ch = input.charCodeAt(i)
        h1 ^= ch
        h1 = Math.imul(h1, 0x01000193)
        h2 ^= ch + (i << 5)
        h2 = Math.imul(h2, 0x85ebca6b)
    }
    return `${(h1 >>> 0).toString(16).padStart(8, '0')}${(h2 >>> 0).toString(16).padStart(8, '0')}`
}

export function getConfiguredBypassKey(): string {
    return (process.env.NEXT_PUBLIC_DEVTOOLS_BYPASS_KEY || '').trim()
}

export function getConfiguredBypassToken(): string {
    const key = getConfiguredBypassKey()
    return key ? computeBypassToken(key) : ''
}

export function shouldRedirectToBlankOnLockdown(): boolean {
    return process.env.NEXT_PUBLIC_ANTIDEVTOOLS_BLANK_REDIRECT === 'true'
}

export function isAdminContext(routerPath?: string): boolean {
    try {
        const locPath = typeof window !== 'undefined' ? window.location?.pathname || '' : ''
        const path = (locPath || routerPath || '').toLowerCase()
        // Only exempt dedicated Admin CMS routes. Never exempt public pages via localStorage
        // because an attacker (or logged-in admin testing the storefront) would bypass protection.
        if (path.startsWith('/admin') || path.startsWith('/mralex')) {
            return true
        }
    } catch {
        // ignore location access errors
    }
    return false
}

/**
 * Validates secret URL query bypass (`?mp_debug=<key>`) or persisted session bypass.
 * Never accepts an empty configured key.
 */
export function hasActiveSecretBypass(): boolean {
    if (typeof window === 'undefined') return false
    const expectedKey = getConfiguredBypassKey()
    if (!expectedKey) return false

    const expectedToken = computeBypassToken(expectedKey)

    try {
        const search = window.location?.search || ''
        if (search) {
            const params = new URLSearchParams(search)
            const candidate = (params.get('mp_debug') || '').trim()
            if (candidate && candidate === expectedKey) {
                try {
                    window.sessionStorage?.setItem(DEVTOOLS_BYPASS_STORAGE_KEY, expectedToken)
                    window.sessionStorage?.removeItem(DEVTOOLS_LOCKED_STORAGE_KEY)
                } catch {
                    // ignore storage write errors
                }
                window.__MEOPHIM_DEVTOOLS_LOCKED__ = false
                return true
            }
        }
    } catch {
        // ignore URL parsing errors
    }

    try {
        const storedToken = window.sessionStorage?.getItem(DEVTOOLS_BYPASS_STORAGE_KEY)
        return Boolean(storedToken && storedToken === expectedToken)
    } catch {
        return false
    }
}

export function isDevToolsExempt(routerPath?: string): boolean {
    if (isBotOrCrawler()) return true
    if (isSmartTVBrowser() || isMobileOrCoarseViewport()) return true
    return isAdminContext(routerPath) || hasActiveSecretBypass()
}

export function isMobileOrCoarseViewport(): boolean {
    if (typeof window === 'undefined') return false
    // A real mobile/tablet device has outerWidth matching its small viewport (< 768).
    // Desktop Chrome DevTools Responsive Mode (e.g. 469x866) keeps outerWidth >= 768
    // while shrinking innerWidth, so outerWidth >= 768 must STILL be checked!
    if (window.outerWidth > 0 && window.outerWidth < 768) return true
    try {
        if (
            typeof window.matchMedia === 'function' &&
            window.matchMedia('(pointer: coarse)').matches &&
            window.outerWidth > 0 &&
            Math.abs(window.outerWidth - window.innerWidth) < 80
        ) {
            return true
        }
    } catch {
        // ignore matchMedia errors
    }
    if (typeof navigator !== 'undefined' && window.outerWidth === 0) {
        const ua = navigator.userAgent || ''
        if (
            /mobile|android|iphone|ipod|ipad|tablet|playbook|silk|blackberry|iemobile|opera mini/i.test(
                ua
            ) ||
            (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
        ) {
            return true
        }
    }
    return false
}

export function isOuterInnerDeltaTriggered(): boolean {
    // Disabled: browser sidebars (Edge Copilot, Opera, Vivaldi, Arc), tiled windows,
    // and Smart TV overscan cause outerWidth/innerWidth deltas that must never trigger lockdown.
    return false
}

export function isDevToolsShortcutEvent(e: KeyboardEvent): boolean {
    const rawKey = typeof e.key === 'string' ? e.key.toUpperCase() : ''
    const rawCode = typeof e.code === 'string' ? e.code.toUpperCase() : ''
    const keyCode = e.keyCode || (e as any).which || 0
    const isCtrlOrCmd = Boolean(e.ctrlKey || e.metaKey)
    const isShift = Boolean(e.shiftKey)
    const isMacOptionCmd = Boolean((e.metaKey || e.ctrlKey) && e.altKey)

    const isF12 = rawKey === 'F12' || rawCode === 'F12' || keyCode === 123
    if (isF12) return true

    // Windows/Linux Ctrl+Shift+I/J/C/K and macOS Cmd+Shift+I/J/C/K
    if (
        isCtrlOrCmd &&
        isShift &&
        (rawKey === 'I' ||
            rawKey === 'J' ||
            rawKey === 'C' ||
            rawKey === 'K' ||
            rawCode === 'KEYI' ||
            rawCode === 'KEYJ' ||
            rawCode === 'KEYC' ||
            rawCode === 'KEYK' ||
            keyCode === 73 ||
            keyCode === 74 ||
            keyCode === 67 ||
            keyCode === 75)
    ) {
        return true
    }

    // View source / Save page: Ctrl/Cmd+U, Ctrl/Cmd+S (without Alt)
    if (
        isCtrlOrCmd &&
        !e.altKey &&
        (rawKey === 'U' ||
            rawKey === 'S' ||
            rawCode === 'KEYU' ||
            rawCode === 'KEYS' ||
            keyCode === 85 ||
            keyCode === 83)
    ) {
        return true
    }

    // macOS Cmd+Option+I/J/C/U (Option alters e.key on macOS, so check e.code & keyCode too)
    if (
        isMacOptionCmd &&
        (rawKey === 'I' ||
            rawKey === 'J' ||
            rawKey === 'C' ||
            rawKey === 'U' ||
            rawCode === 'KEYI' ||
            rawCode === 'KEYJ' ||
            rawCode === 'KEYC' ||
            rawCode === 'KEYU' ||
            keyCode === 73 ||
            keyCode === 74 ||
            keyCode === 67 ||
            keyCode === 85)
    ) {
        return true
    }

    return false
}

export function isEditableField(target: EventTarget | null): boolean {
    const node = target as HTMLElement | null
    if (!node) return false
    const el = node.nodeType === 1 ? node : node.parentElement
    if (!el) return false
    const tag = el.tagName?.toLowerCase()
    return tag === 'input' || tag === 'textarea' || Boolean(el.isContentEditable)
}

export function isSensitiveCopyTarget(target: EventTarget | null): boolean {
    const node = target as HTMLElement | null
    if (!node) return false
    const el = node.nodeType === 1 ? node : node.parentElement
    if (!el) return false
    if (isEditableField(el)) return false
    try {
        return Boolean(el.closest && el.closest(SENSITIVE_COPY_SELECTOR))
    } catch {
        return false
    }
}

export function killAllMediaElements(): void {
    try {
        document.querySelectorAll('video, audio').forEach((node) => {
            try {
                const media = node as HTMLMediaElement
                media.pause()
                media.muted = true
            } catch {
                // ignore media pause error
            }
        })
    } catch {
        // ignore DOM query error
    }
}

export function isPersistedDevToolsLocked(): boolean {
    if (typeof window === 'undefined') return false
    try {
        window.sessionStorage?.removeItem(DEVTOOLS_LOCKED_STORAGE_KEY)
    } catch {
        // ignore storage errors
    }
    return Boolean(window.__MEOPHIM_DEVTOOLS_LOCKED__)
}

export function clearLockdownState(): void {
    if (typeof window === 'undefined') return
    window.__MEOPHIM_DEVTOOLS_LOCKED__ = false
    window.__MEOPHIM_DEVTOOLS_LOCK_REASON__ = null
    try {
        window.sessionStorage?.removeItem(DEVTOOLS_LOCKED_STORAGE_KEY)
    } catch {
        // ignore storage errors
    }
    try {
        document.getElementById('antidevtools-preload-hide')?.remove()
    } catch {
        // ignore DOM error
    }
    try {
        window.dispatchEvent(new CustomEvent(DEVTOOLS_UNLOCK_EVENT))
    } catch {
        // ignore event dispatch error
    }
}

export function executeLockdownSideEffects(
    reason: string,
    alreadyLocked: boolean,
    routerPath?: string
): boolean {
    if (typeof window === 'undefined') return false
    if (isDevToolsExempt(routerPath)) return false

    killAllMediaElements()

    try {
        window.sessionStorage?.removeItem(DEVTOOLS_LOCKED_STORAGE_KEY)
    } catch {
        // ignore
    }

    window.__MEOPHIM_DEVTOOLS_LOCKED__ = true
    window.__MEOPHIM_DEVTOOLS_LOCK_REASON__ = reason

    try {
        console.clear()
    } catch {
        // ignore
    }

    if (!alreadyLocked) {
        try {
            window.dispatchEvent(
                new CustomEvent(DEVTOOLS_LOCKDOWN_EVENT, { detail: { reason } })
            )
        } catch {
            // ignore
        }
    }

    if (shouldRedirectToBlankOnLockdown()) {
        try {
            window.location.replace('about:blank')
        } catch {
            // ignore
        }
    }

    return true
}
