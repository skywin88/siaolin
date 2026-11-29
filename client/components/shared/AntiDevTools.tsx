import React, { useEffect, useRef } from 'react'
import { useRouter } from 'next/router'
import disableDevtool from 'disable-devtool'
import {
    clearLockdownState,
    executeLockdownSideEffects,
    getConfiguredBypassKey,
    isBotOrCrawler,
    isDevToolsExempt,
    isDevToolsShortcutEvent,
    isEditableField,
    isMobileOrCoarseViewport,
    isOuterInnerDeltaTriggered,
    isSensitiveCopyTarget,
    isSmartTVBrowser,
    killAllMediaElements,
    shouldRedirectToBlankOnLockdown,
} from 'utils/antiDevtoolsCore'

const BOT_USER_AGENTS =
    /googlebot|bingbot|yandexbot|duckduckbot|slurp|baiduspider|facebookexternalhit|twitterbot|rogerbot|linkedinbot|embedly|quora link preview|showyoubot|outbrain|pinterest|slackbot|vkshare|w3c_validator|whatsapp|flipboard|tumblr|bitlybot|skypeuripreview|nuzzel|discordbot|google-inspectiontool|adsbot-google|zalo/i

/**
 * Industrial multi-layer Anti-DevTools lockdown guard.
 *
 * - Exempts bots, crawlers, `/mralex`, `/admin`, or validated secret bypass (`?mp_debug=<key>`).
 * - Combines `disable-devtool` (detectors: [0, 1, 3, 4, 7] -> RegToString, DefineId, DateToString,
 *   FuncToString, DebugLib — excluding Debugger (5), Size (2), and Performance (6) to eliminate
 *   CPU/hydration spikes and split-screen/mobile false positives)
 *   with custom keyboard/contextmenu/copy/Responsive-mode guards.
 * - Unlocks cleanly via maybeUnlockIfClosed() when DevTools is closed or reloaded without DevTools open.
 */
export const AntiDevTools: React.FC = () => {
    const router = useRouter()
    const lockedRef = useRef<boolean>(false)
    const lockReasonRef = useRef<string | null>(null)
    const cleanChecksRef = useRef<number>(0)

    useEffect(() => {
        if (typeof window === 'undefined') return

        // Immediate bypass for search engine bots, crawlers, Smart TVs, and mobile/tablet/coarse viewports
        const isDeviceOrBotSkipped =
            isBotOrCrawler() ||
            isSmartTVBrowser() ||
            isMobileOrCoarseViewport() ||
            (typeof navigator !== 'undefined' && BOT_USER_AGENTS.test(navigator.userAgent))

        if (isDeviceOrBotSkipped) {
            if (disableDevtool.isRunning) {
                disableDevtool.isSuspend = true
            }
            lockedRef.current = false
            lockReasonRef.current = null
            window.__MEOPHIM_ON_DEVTOOL_OPEN__ = null
            window.__MEOPHIM_ON_DEVTOOL_CLOSE__ = null
            clearLockdownState()
            return
        }

        lockedRef.current = Boolean(window.__MEOPHIM_DEVTOOLS_LOCKED__)
        lockReasonRef.current = window.__MEOPHIM_DEVTOOLS_LOCK_REASON__ || null

        const exemptNow = isDevToolsExempt(router?.pathname)
        if (disableDevtool.isRunning) {
            disableDevtool.isSuspend = exemptNow
        }

        if (exemptNow) {
            lockedRef.current = false
            lockReasonRef.current = null
            window.__MEOPHIM_ON_DEVTOOL_OPEN__ = null
            window.__MEOPHIM_ON_DEVTOOL_CLOSE__ = null
            clearLockdownState()
            return
        }

        const isActiveDevToolOpen = () => {
            try {
                if (typeof disableDevtool.isDevToolOpened === 'function' && disableDevtool.isDevToolOpened()) {
                    return true
                }
            } catch {
                // ignore
            }
            return isOuterInnerDeltaTriggered()
        }

        const triggerLockdown = (reason: string) => {
            if (isDevToolsExempt(router?.pathname)) return
            const wasAlreadyLocked = lockedRef.current
            const didLock = executeLockdownSideEffects(reason, wasAlreadyLocked, router?.pathname)
            if (didLock) {
                lockedRef.current = true
                lockReasonRef.current = reason
                cleanChecksRef.current = 0
            }
        }

        const maybeUnlockIfClosed = () => {
            if (!lockedRef.current && !window.__MEOPHIM_DEVTOOLS_LOCKED__) return
            if (isActiveDevToolOpen()) {
                cleanChecksRef.current = 0
                return
            }
            cleanChecksRef.current += 1
            if (cleanChecksRef.current >= 2) {
                lockedRef.current = false
                lockReasonRef.current = null
                cleanChecksRef.current = 0
                clearLockdownState()
            }
        }

        window.__MEOPHIM_ON_DEVTOOL_OPEN__ = (type: unknown) => {
            triggerLockdown(`disable_devtool_${String(type)}`)
        }
        window.__MEOPHIM_ON_DEVTOOL_CLOSE__ = () => {
            maybeUnlockIfClosed()
        }

        if (!disableDevtool.isRunning) {
            try {
                const bypassKey = getConfiguredBypassKey()
                disableDevtool({
                    md5: bypassKey ? disableDevtool.md5(bypassKey) : '',
                    tkName: 'mp_debug',
                    url: '',
                    timeOutUrl: '',
                    interval: 500,
                    clearIntervalWhenDevOpenTrigger: false,
                    disableMenu: false,
                    disableSelect: false,
                    disableCopy: false,
                    disableCut: false,
                    disablePaste: false,
                    clearLog: true,
                    disableIframeParents: true,
                    // Detectors: [0, 1, 3, 4, 7] (RegToString, DefineId, DateToString, FuncToString, DebugLib)
                    // Excludes Debugger (5), Size (2), and Performance (6) to prevent false positives and UI freezes
                    detectors: [0, 1, 3, 4, 7],
                    ignore: () => isDevToolsExempt(window.location?.pathname),
                    ondevtoolopen: (type) => {
                        window.__MEOPHIM_ON_DEVTOOL_OPEN__?.(type)
                    },
                    ondevtoolclose: () => {
                        window.__MEOPHIM_ON_DEVTOOL_CLOSE__?.()
                    },
                })
            } catch {
                // fallback to native detectors below
            }
        }

        // 1. Block DevTools keyboard shortcuts (and reload keys only while DevTools stays open)
        const handleKeyDown = (e: KeyboardEvent) => {
            if (isDevToolsExempt(router?.pathname)) return

            if (isDevToolsShortcutEvent(e)) {
                e.preventDefault()
                e.stopPropagation()
                triggerLockdown('keyboard_shortcut')
                return false
            }

            if (lockedRef.current && isActiveDevToolOpen()) {
                const rawKey = typeof e.key === 'string' ? e.key.toUpperCase() : ''
                const rawCode = typeof e.code === 'string' ? e.code.toUpperCase() : ''
                const keyCode = e.keyCode || (e as any).which || 0
                const isCtrl = e.ctrlKey || e.metaKey
                const isReloadShortcut =
                    rawKey === 'F5' ||
                    rawCode === 'F5' ||
                    keyCode === 116 ||
                    (isCtrl && (rawKey === 'R' || rawCode === 'KEYR' || keyCode === 82))
                if (isReloadShortcut) {
                    e.preventDefault()
                    e.stopPropagation()
                    return false
                }
            }
        }

        // 2. Global contextmenu block across public site
        const handleContextMenu = (e: MouseEvent) => {
            if (isDevToolsExempt(router?.pathname)) return
            if (!lockedRef.current && isEditableField(e.target)) {
                return
            }
            e.preventDefault()
            e.stopPropagation()
            return false
        }

        // 2b. Copy & text selection guard on player/episode/server/protected zones
        const handleSelectOrCopy = (e: Event) => {
            if (isDevToolsExempt(router?.pathname)) return
            if (lockedRef.current || isSensitiveCopyTarget(e.target)) {
                e.preventDefault()
                e.stopPropagation()
                return false
            }
        }

        // 3. Window outer/inner dimension delta check (catches docked & Responsive 469x866 desktop mode)
        const checkDimensions = () => {
            if (isDevToolsExempt(router?.pathname)) return
            if (isOuterInnerDeltaTriggered()) {
                triggerLockdown('dimension_delta')
            } else if (lockedRef.current) {
                maybeUnlockIfClosed()
            }
        }

        // 4. Console inspection DOM getter trap (only triggers when DevTools console expands DOM element)
        const runConsoleGetterTrap = () => {
            if (lockedRef.current || isDevToolsExempt(router?.pathname)) return
            try {
                const trapEl = document.createElement('div')
                Object.defineProperty(trapEl, 'id', {
                    configurable: true,
                    get() {
                        triggerLockdown('console_trap')
                        return ''
                    },
                })
                console.debug(trapEl)
            } catch {
                // ignore
            }
        }

        // Block accidental reload prompt/navigation while DevTools stays open
        const handleBeforeUnload = (e: BeforeUnloadEvent) => {
            if (!lockedRef.current || isDevToolsExempt(router?.pathname)) return
            if (!isActiveDevToolOpen()) return
            if (shouldRedirectToBlankOnLockdown()) return
            e.preventDefault()
            e.returnValue = ''
            return ''
        }

        checkDimensions()
        runConsoleGetterTrap()

        window.addEventListener('keydown', handleKeyDown, { capture: true })
        document.addEventListener('contextmenu', handleContextMenu, { capture: true })
        document.addEventListener('selectstart', handleSelectOrCopy, { capture: true })
        document.addEventListener('copy', handleSelectOrCopy, { capture: true })
        window.addEventListener('resize', checkDimensions)
        window.addEventListener('beforeunload', handleBeforeUnload)

        const dimensionTimer = window.setInterval(() => {
            checkDimensions()
            if (lockedRef.current) {
                killAllMediaElements()
                maybeUnlockIfClosed()
            }
        }, 400)

        const inspectTimer = window.setInterval(() => {
            runConsoleGetterTrap()
        }, 900)

        return () => {
            window.removeEventListener('keydown', handleKeyDown, { capture: true } as any)
            document.removeEventListener('contextmenu', handleContextMenu, { capture: true } as any)
            document.removeEventListener('selectstart', handleSelectOrCopy, { capture: true } as any)
            document.removeEventListener('copy', handleSelectOrCopy, { capture: true } as any)
            window.removeEventListener('resize', checkDimensions)
            window.removeEventListener('beforeunload', handleBeforeUnload)
            window.clearInterval(dimensionTimer)
            window.clearInterval(inspectTimer)
            try {
                document.getElementById('antidevtools-body-guard')?.remove()
            } catch {
                // ignore
            }
        }
    }, [router?.pathname, router?.asPath])

    return null
}

export default AntiDevTools
