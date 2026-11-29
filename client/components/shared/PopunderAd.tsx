import React, { useEffect, useMemo } from 'react'
import { useRouter } from 'next/router'
import { useSiteConfig } from 'utils'
import { useAds } from 'contexts/AdContext'
import {
    getPopunderQuota,
    incrementPopunderQuota,
    isPopunderInCooldown,
    isProtectedPopunderPath,
    recordPopunderTrigger,
    resolvePopunderAdUrl,
} from 'utils/popunderTrigger'

export const PopunderAd: React.FC = () => {
    const router = useRouter()
    const { config: siteConfig } = useSiteConfig()
    const { getAdsForPosition, adsEnabled, isVip, trackImpression, trackClick } = useAds()

    const popunderAds = useMemo(
        () => getAdsForPosition('popunder'),
        [getAdsForPosition]
    )

    useEffect(() => {
        if (typeof window === 'undefined') return
        if (isProtectedPopunderPath(router?.pathname)) {
            return
        }
        if (
            !adsEnabled ||
            siteConfig.ads_master_enabled === false ||
            siteConfig.popunder_enabled === false
        ) {
            return
        }

        // Strict VIP safeguard + https:// or internal /... URL validation
        const eligibleAds = popunderAds.filter((ad) => {
            if (!ad || !ad._id || ad.is_active === false) return false
            if (isVip && ad.hide_for_vip !== false) return false
            return Boolean(resolvePopunderAdUrl(ad))
        })
        if (eligibleAds.length === 0) return

        const maxFrequency = Math.max(1, Number(siteConfig.popunder_frequency_per_day) || 3)
        const delayMs = Math.max(0, (Number(siteConfig.popunder_delay_sec) || 0) * 1000)

        if (getPopunderQuota().count >= maxFrequency) return

        let cancelled = false
        let cleanupListener: (() => void) | null = null
        let delayTimer: ReturnType<typeof setTimeout> | null = null

        const handleUserClick = (e: MouseEvent) => {
            // Preserve Phase 1B fullscreen & player/control protection 100% intact
            if (
                typeof document !== 'undefined' &&
                (document.fullscreenElement || (document as any).webkitFullscreenElement)
            ) {
                return
            }
            const rawTarget = e.target as Node | null
            const targetEl =
                rawTarget && rawTarget.nodeType === 1
                    ? (rawTarget as Element)
                    : rawTarget?.parentElement || null
            if (
                targetEl?.closest(
                    '[data-no-popunder], video, [role="slider"], [data-player-stage], [data-episode-selector], [data-server-selector], [data-preroll-skip], [data-preroll-mute], [data-player-volume], [data-player-server], [data-player-episode], .meophim-player-root, .vjs-control-bar, button[aria-label*="mute" i], button[aria-label*="volume" i], button[aria-label*="skip" i]'
                )
            ) {
                return
            }

            const quota = getPopunderQuota()
            if (quota.count >= maxFrequency) {
                window.removeEventListener('click', handleUserClick, true)
                return
            }

            // Unified cooldown state shared with button popunders
            if (isPopunderInCooldown(siteConfig)) {
                return
            }

            const ad = eligibleAds[quota.count % eligibleAds.length]
            const targetUrl = resolvePopunderAdUrl(ad)
            if (!targetUrl) return

            try {
                const win = window.open(targetUrl, '_blank', 'noopener,noreferrer')
                if (win) {
                    win.blur()
                    window.focus()
                }
                trackImpression(ad._id)
                trackClick(ad._id)

                recordPopunderTrigger('global_window_click')
                const nextQuota = incrementPopunderQuota(quota)
                if (nextQuota.count >= maxFrequency) {
                    window.removeEventListener('click', handleUserClick, true)
                }
            } catch {
                // ignore popup blocker/storage errors
            }
        }

        delayTimer = setTimeout(() => {
            if (cancelled) return
            window.addEventListener('click', handleUserClick, true)
            cleanupListener = () => window.removeEventListener('click', handleUserClick, true)
        }, delayMs)

        return () => {
            cancelled = true
            if (delayTimer) clearTimeout(delayTimer)
            if (cleanupListener) cleanupListener()
        }
    }, [
        router?.pathname,
        adsEnabled,
        isVip,
        popunderAds,
        trackImpression,
        trackClick,
        siteConfig.ads_master_enabled,
        siteConfig.popunder_enabled,
        siteConfig.popunder_frequency_per_day,
        siteConfig.popunder_delay_sec,
        siteConfig.popunder_cooldown_sec,
        siteConfig.popunder_cooldown_minutes,
    ])

    return null
}

export default PopunderAd
