import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ExternalLink, X } from 'lucide-react'
import {
    AdItem,
    isSafeCreativeMediaType,
    sanitizeSafeAdUrl,
    useAds,
} from 'contexts/AdContext'
import { useViewportMode } from 'hooks/useViewportMode'
import CreativeMediaRenderer, { AdObjectFit, getObjectFitClass } from './CreativeMediaRenderer'

export interface AdSlotProps {
    position:
        | 'header_banner'
        | 'footer_banner'
        | 'between_shelves'
        | 'catfish_bottom'
        | 'sticky_bottom'
        | 'sticky_top'
        | 'sticky_left'
        | 'sticky_right'
        | 'floating_corner'
        | 'native_infeed'
        | 'native_category'
        | 'sponsor_strip'
        | 'watch_below_player'
        | 'next_ep_card'
        | 'popup_overlay'
        | 'interstitial'
        | 'popup_interstitial'
        | 'sidebar_banner'
        | string
    className?: string
    maxItems?: number
}

type CanonicalSlotPosition =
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
    | 'watch_below_player'
    | 'popup_overlay'
    | 'sidebar_banner'

const normalizeSlotPosition = (pos: string): CanonicalSlotPosition => {
    switch (pos) {
        case 'sticky_left':
            return 'sticky_left'
        case 'sticky_right':
            return 'sticky_right'
        case 'sticky_top':
            return 'sticky_top'
        case 'sticky_bottom':
        case 'catfish_bottom':
            return 'catfish_bottom'
        case 'native_category':
            return 'native_category'
        case 'sponsor_strip':
            return 'sponsor_strip'
        case 'next_ep_card':
        case 'watch_below_player':
            return 'watch_below_player'
        case 'interstitial':
        case 'popup_interstitial':
        case 'popup_overlay':
            return 'popup_overlay'
        case 'footer_banner':
            return 'footer_banner'
        case 'floating_corner':
            return 'floating_corner'
        case 'native_infeed':
            return 'native_infeed'
        case 'sidebar_banner':
            return 'sidebar_banner'
        case 'between_shelves':
        case 'header_banner':
        default:
            return 'header_banner'
    }
}

const getAlignmentFlexClass = (alignment?: string | null): string => {
    switch ((alignment || 'center').toLowerCase()) {
        case 'left':
            return 'justify-start'
        case 'right':
            return 'justify-end'
        default:
            return 'justify-center'
    }
}

interface PresetDimension {
    maxWidth?: number
    maxHeight?: number
}

const SIZE_PRESET_DIMENSIONS: Record<string, PresetDimension> = {
    leaderboard_728x90: { maxWidth: 728, maxHeight: 90 },
    billboard_970x250: { maxWidth: 970, maxHeight: 250 },
    wide_970x90: { maxWidth: 970, maxHeight: 90 },
    mobile_320x50: { maxWidth: 320, maxHeight: 50 },
    mobile_320x100: { maxWidth: 320, maxHeight: 100 },
    rectangle_300x250: { maxWidth: 300, maxHeight: 250 },
    compact: { maxWidth: 728, maxHeight: 90 },
    standard: { maxWidth: 970, maxHeight: 140 },
    large: { maxWidth: 1140, maxHeight: 220 },
}

const computeContainerStyle = (
    ad: AdItem,
    isMobile: boolean,
    caps: { defaultMaxWidth?: number; mobileMaxHeight?: number; desktopMaxHeight?: number }
): React.CSSProperties => {
    const presetKey = String(ad.size_preset || 'auto').toLowerCase()
    const preset = SIZE_PRESET_DIMENSIONS[presetKey] || {}

    const explicitWidth =
        typeof ad.width_px === 'number' && ad.width_px > 0 ? ad.width_px : undefined
    const explicitMaxWidth =
        typeof ad.max_width_px === 'number' && ad.max_width_px > 0 ? ad.max_width_px : undefined
    const explicitHeight =
        typeof ad.height_px === 'number' && ad.height_px > 0 ? ad.height_px : undefined

    const style: React.CSSProperties = {
        width: explicitWidth ? `${explicitWidth}px` : '100%',
        maxWidth: explicitMaxWidth ? `min(100%, ${explicitMaxWidth}px)` : '100%',
    }

    if (!explicitWidth) {
        const mw = explicitMaxWidth || preset.maxWidth || caps.defaultMaxWidth
        if (mw) {
            style.maxWidth = `${mw}px`
        }
    }

    if (explicitHeight) {
        style.height = `${explicitHeight}px`
    } else {
        const rawMaxHeight = preset.maxHeight
        const hardHeightCap = isMobile ? caps.mobileMaxHeight : caps.desktopMaxHeight
        const effectiveMaxHeight =
            rawMaxHeight && hardHeightCap
                ? Math.min(rawMaxHeight, hardHeightCap)
                : rawMaxHeight || hardHeightCap
        if (effectiveMaxHeight) {
            style.maxHeight = `${effectiveMaxHeight}px`
        }
    }
    return style
}

/**
 * Fires `trackImpression(adId)` ONLY when the element is >= 50% visible
 * in the viewport continuously for at least 1,000ms (IAB viewability standard).
 */
const ImpressionViewableBox: React.FC<{
    adId: string
    onViewable: (adId: string) => void
    className?: string
    style?: React.CSSProperties
    children: React.ReactNode
}> = ({ adId, onViewable, className = '', style, children }) => {
    const containerRef = useRef<HTMLDivElement | null>(null)
    const firedRef = useRef<boolean>(false)

    useEffect(() => {
        firedRef.current = false
        const el = containerRef.current
        if (!el || typeof window === 'undefined') return

        let timer: ReturnType<typeof setTimeout> | null = null

        const clearTimer = () => {
            if (timer) {
                clearTimeout(timer)
                timer = null
            }
        }

        const scheduleTrack = () => {
            if (firedRef.current || timer) return
            timer = setTimeout(() => {
                timer = null
                if (firedRef.current) return
                if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
                firedRef.current = true
                onViewable(adId)
            }, 1000)
        }

        if (typeof IntersectionObserver === 'undefined') {
            scheduleTrack()
            return () => clearTimer()
        }

        const observer = new IntersectionObserver(
            (entries) => {
                const entry = entries[0]
                if (!entry) return
                if (entry.isIntersecting && entry.intersectionRatio >= 0.5) {
                    scheduleTrack()
                } else {
                    clearTimer()
                }
            },
            { threshold: [0, 0.5, 0.75] }
        )

        observer.observe(el)

        return () => {
            clearTimer()
            observer.disconnect()
        }
    }, [adId, onViewable])

    return (
        <div ref={containerRef} className={className} style={style}>
            {children}
        </div>
    )
}

const extractDomain = (rawUrl?: string | null): string => {
    if (!rawUrl || typeof rawUrl !== 'string') return 'Đối tác tài trợ'
    const trimmed = rawUrl.trim()
    if (!trimmed) return 'Đối tác tài trợ'
    if (trimmed.startsWith('/')) return 'MeoPhim VIP'
    try {
        const parsed = new URL(trimmed.startsWith('http') ? trimmed : `https://${trimmed}`)
        return parsed.hostname.replace(/^www\./i, '') || 'Đối tác tài trợ'
    } catch {
        return 'Đối tác tài trợ'
    }
}

/**
 * Executable HTML / <script> ad renderer.
 * Safely executes ad creatives inside an isolated sandboxed iframe
 * with sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms"
 * WITHOUT allow-same-origin to prevent XSS access to localStorage and cookies.
 */
export const ExecutableAdCodeRenderer: React.FC<{
    htmlContent?: string | null
    scriptUrl?: string | null
    pFrameUrl?: string | null
    mediaUrl?: string | null
    rawMediaUrl?: string | null
    title?: string | null
    className?: string
}> = ({ htmlContent, scriptUrl, pFrameUrl, mediaUrl, rawMediaUrl, title, className = '' }) => {
    const safePFrameUrl = useMemo(() => {
        if (typeof pFrameUrl !== 'string') return ''
        const trimmed = pFrameUrl.trim()
        if (!trimmed) return ''
        if (
            trimmed.startsWith('/p-frame/') &&
            !trimmed.startsWith('//') &&
            !trimmed.includes('..') &&
            !trimmed.includes('\\') &&
            !/[\s"'<>]/.test(trimmed)
        ) {
            return trimmed
        }
        const safeAbs = sanitizeSafeAdUrl(trimmed, { allowLocalMedia: false })
        if (safeAbs) {
            try {
                if (new URL(safeAbs).pathname.startsWith('/p-frame/')) {
                    return safeAbs
                }
            } catch {
                return ''
            }
        }
        return ''
    }, [pFrameUrl])

    const effectiveHtml = useMemo(() => {
        if (typeof htmlContent === 'string' && htmlContent.trim()) {
            return htmlContent.trim()
        }
        if (typeof rawMediaUrl === 'string' && /<[a-z][\s\S]*>/i.test(rawMediaUrl)) {
            return rawMediaUrl.trim()
        }
        return ''
    }, [htmlContent, rawMediaUrl])

    const explicitScriptUrl = useMemo(() => {
        const raw = (scriptUrl || '').trim()
        if (!raw || /<[a-z][\s\S]*>/i.test(raw)) return ''
        return sanitizeSafeAdUrl(raw, { allowLocalMedia: false })
    }, [scriptUrl])

    const effectiveScriptUrl = useMemo(() => {
        if (explicitScriptUrl) return explicitScriptUrl
        if (effectiveHtml || safePFrameUrl) return ''
        const raw = (mediaUrl || rawMediaUrl || '').trim()
        if (!raw || /<[a-z][\s\S]*>/i.test(raw)) return ''
        // Script URL must be strict HTTPS, no local media fallback for external script execution
        return sanitizeSafeAdUrl(raw, { allowLocalMedia: false })
    }, [explicitScriptUrl, effectiveHtml, safePFrameUrl, mediaUrl, rawMediaUrl])

    const srcDoc = useMemo(() => {
        if (!effectiveHtml && !effectiveScriptUrl) return ''
        const scriptTag = effectiveScriptUrl
            ? `<script src="${encodeURI(effectiveScriptUrl)}" async></script>`
            : ''
        return `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<base target="_blank">
<style>
  html, body {
    margin: 0;
    padding: 0;
    width: 100%;
    height: 100%;
    background: transparent;
    overflow: hidden;
    display: flex;
    justify-content: center;
    align-items: center;
  }
  img, iframe, video {
    max-width: 100%;
    height: auto;
  }
</style>
</head>
<body>
${effectiveHtml || ''}
${scriptTag}
</body>
</html>`
    }, [effectiveHtml, effectiveScriptUrl])

    if (!effectiveHtml && !explicitScriptUrl && safePFrameUrl) {
        return (
            <iframe
                src={safePFrameUrl}
                title={title || 'Sponsored Ad Content'}
                sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms"
                referrerPolicy="no-referrer"
                className={`w-full min-h-[60px] border-0 overflow-hidden bg-transparent ${className}`}
            />
        )
    }

    if (!srcDoc) {
        return null
    }

    return (
        <iframe
            srcDoc={srcDoc}
            title={title || 'Sponsored Ad Content'}
            sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms"
            referrerPolicy="no-referrer"
            className={`w-full min-h-[60px] border-0 overflow-hidden bg-transparent ${className}`}
        />
    )
}

/**
 * Safe image/video/code renderer with automatic attractive fallback card
 * when mediaUrl is a non-direct image webpage (e.g. Canva link) or fails to load.
 */
const SafeCreativeMedia: React.FC<{
    ad: AdItem
    mediaUrl: string
    className?: string
    objectFit?: AdObjectFit
    videoObjectFit?: 'fill' | 'cover' | 'contain'
    compactThumbnail?: boolean
}> = ({
    ad,
    mediaUrl,
    className = 'w-full h-full',
    objectFit,
    videoObjectFit,
    compactThumbnail = false,
}) => {
    const [mediaFailed, setMediaFailed] = useState(false)
    const videoRef = useRef<HTMLVideoElement | null>(null)
    const resolvedObjectFit: AdObjectFit =
        objectFit || ad.object_fit || videoObjectFit || 'fill'
    const objectFitClass =
        resolvedObjectFit === 'fill'
            ? 'object-fill w-full h-full'
            : resolvedObjectFit === 'cover'
            ? 'object-cover w-full h-full'
            : getObjectFitClass(resolvedObjectFit)

    const mediaTypeLower = String(ad.media_type || 'image').toLowerCase()
    const isCodeCreative =
        mediaTypeLower === 'html' ||
        mediaTypeLower === 'custom_html' ||
        mediaTypeLower === 'script'
    const isRichDelegatedCreative =
        mediaTypeLower === 'iframe' ||
        mediaTypeLower === 'lottie' ||
        mediaTypeLower === 'vast_xml' ||
        mediaTypeLower === 'vast'

    const isVideoCreative = useMemo(() => {
        if (isCodeCreative || isRichDelegatedCreative) return false
        if (mediaTypeLower === 'video') return true
        return /\.(mp4|webm|ogg|m4v|m3u8)(?:$|\?)/i.test(mediaUrl)
    }, [isCodeCreative, isRichDelegatedCreative, mediaTypeLower, mediaUrl])

    const isHls = useMemo(() => /\.m3u8(?:$|\?)/i.test(mediaUrl), [mediaUrl])

    useEffect(() => {
        setMediaFailed(false)
    }, [mediaUrl])

    useEffect(() => {
        if (!isVideoCreative || !isHls || !mediaUrl) return
        const videoEl = videoRef.current
        if (!videoEl) return

        const supportsNative =
            typeof videoEl.canPlayType === 'function' &&
            (videoEl.canPlayType('application/vnd.apple.mpegurl') !== '' ||
                videoEl.canPlayType('application/x-mpegURL') !== '')

        if (supportsNative) {
            videoEl.src = mediaUrl
            videoEl.play().catch(() => {})
            return
        }

        let cancelled = false
        let hlsInstance: any = null

        ;(async () => {
            try {
                const mod = await import('hls.js')
                if (cancelled) return
                const HlsCtor = mod.default
                if (HlsCtor && HlsCtor.isSupported()) {
                    hlsInstance = new HlsCtor({ enableWorker: typeof Worker !== 'undefined' })
                    hlsInstance.loadSource(mediaUrl)
                    hlsInstance.attachMedia(videoEl)
                    hlsInstance.on(HlsCtor.Events.MANIFEST_PARSED, () => {
                        if (!cancelled) videoEl.play().catch(() => {})
                    })
                    hlsInstance.on(HlsCtor.Events.ERROR, (_ev: any, data: any) => {
                        if (data?.fatal && !cancelled) {
                            setMediaFailed(true)
                        }
                    })
                } else {
                    setMediaFailed(true)
                }
            } catch {
                if (!cancelled) setMediaFailed(true)
            }
        })()

        return () => {
            cancelled = true
            if (hlsInstance) {
                try {
                    hlsInstance.destroy()
                } catch {
                    // ignore
                }
            }
        }
    }, [isVideoCreative, isHls, mediaUrl])

    if (isCodeCreative) {
        return (
            <ExecutableAdCodeRenderer
                htmlContent={ad.html_content}
                scriptUrl={ad.script_url}
                pFrameUrl={ad.p_frame_url}
                mediaUrl={mediaUrl}
                rawMediaUrl={ad.media_url}
                title={ad.title}
                className={className}
            />
        )
    }

    if (isRichDelegatedCreative) {
        return (
            <CreativeMediaRenderer
                creative={{
                    ...ad,
                    ad_id: ad._id,
                    media_url: mediaUrl || ad.media_url,
                    object_fit: resolvedObjectFit,
                }}
                showBadge={false}
                disableImpressionTracking={true}
                disableClickTracking={true}
                disableNavigation={true}
                className={className}
            />
        )
    }

    if (!mediaUrl || mediaFailed) {
        const sponsorDomain = extractDomain(ad.target_url || mediaUrl || ad.media_url)
        if (compactThumbnail) {
            return (
                <div className="w-full h-full min-h-[42px] bg-gradient-to-br from-[#1e243b] via-[#15192b] to-[#251b30] flex flex-col items-center justify-center p-1.5 text-center">
                    <span className="text-[9px] font-extrabold text-amber-300 uppercase tracking-wider truncate max-w-full">
                        {sponsorDomain}
                    </span>
                </div>
            )
        }
        const ctaText = (ad.cta_text || 'Truy cập ngay').trim()
        const campaignTitle = (ad.title || 'Ưu đãi đối tác tài trợ').trim()
        return (
            <div className="w-full min-h-[76px] sm:min-h-[92px] px-4 py-3 bg-gradient-to-r from-[#181c2e] via-[#131726] to-[#1d1829] flex items-center justify-between gap-3">
                <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 mb-1">
                        <span className="px-2 py-0.5 rounded bg-amber-500/20 border border-amber-500/40 text-[10px] font-bold text-amber-300 uppercase tracking-wider">
                            {(ad.badge_label || 'Tài trợ').trim()}
                        </span>
                        <span className="text-[11px] text-slate-400 truncate font-medium">
                            {sponsorDomain}
                        </span>
                    </div>
                    <p className="text-xs sm:text-sm md:text-base font-bold text-white group-hover:text-[#ff9a3c] truncate transition-colors">
                        {campaignTitle}
                    </p>
                </div>
                <span className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff8533] text-white text-xs font-bold shrink-0 shadow-md shadow-[#ff5e1a]/25">
                    <span>{ctaText}</span>
                    <ExternalLink className="w-3.5 h-3.5" />
                </span>
            </div>
        )
    }

    if (isVideoCreative) {
        return (
            <video
                ref={videoRef}
                src={isHls ? undefined : mediaUrl}
                autoPlay
                muted
                loop
                playsInline
                preload="metadata"
                onError={() => setMediaFailed(true)}
                className={`${className} ${objectFitClass} block`}
            />
        )
    }

    return (
        <img
            src={mediaUrl}
            alt={ad.title || 'Quảng cáo tài trợ'}
            loading="lazy"
            decoding="async"
            referrerPolicy="no-referrer"
            onError={() => setMediaFailed(true)}
            className={`${className} ${objectFitClass} block`}
        />
    )
}

interface SafeAdLinkProps {
    href: string
    onTrackClick: () => void
    className?: string
    ariaLabel?: string
    disabled?: boolean
    children: React.ReactNode
}

const isCodeCreativeAd = (ad: AdItem): boolean => {
    const m = String(ad.media_type || '').toLowerCase()
    return m === 'html' || m === 'custom_html' || m === 'script' || m === 'iframe'
}

const isEmbeddableRichAd = (ad: AdItem): boolean => {
    const m = String(ad.media_type || '').toLowerCase()
    return isCodeCreativeAd(ad) || m === 'lottie'
}

const SafeAdLink: React.FC<SafeAdLinkProps> = ({
    href,
    onTrackClick,
    className = '',
    ariaLabel,
    disabled = false,
    children,
}) => {
    if (disabled || !href) {
        return <div className={className}>{children}</div>
    }
    return (
        <a
            href={href}
            target="_blank"
            rel="noopener noreferrer sponsored"
            onClick={onTrackClick}
            aria-label={ariaLabel}
            className={className}
        >
            {children}
        </a>
    )
}

const AdSlot: React.FC<AdSlotProps> = ({ position, className = '', maxItems }) => {
    const { getAdsForPosition, trackImpression, trackClick, markDismissed, adsEnabled } = useAds()
    const viewport = useViewportMode()
    const canonicalPosition = normalizeSlotPosition(position)

    const [entered, setEntered] = useState(false)
    const [closingIds, setClosingIds] = useState<Record<string, boolean>>({})

    useEffect(() => {
        if (typeof window === 'undefined') return
        const raf = window.requestAnimationFrame(() => setEntered(true))
        return () => window.cancelAnimationFrame(raf)
    }, [canonicalPosition])

    const eligibleAds = useMemo(() => {
        if (!adsEnabled) return []
        const raw = getAdsForPosition(position)
        const filtered = raw.filter((ad) => {
            if (!ad || !ad._id) return false
            if (!isSafeCreativeMediaType(ad.media_type)) return false
            const safeMedia = sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true })
            const safeTarget = sanitizeSafeAdUrl(ad.target_url, {
                allowLocalMedia: true,
                allowRelativePath: true,
            })
            const mType = String(ad.media_type || 'image').toLowerCase()
            if (mType === 'html' || mType === 'custom_html' || mType === 'script') {
                const hasHtml =
                    Boolean(ad.html_content && ad.html_content.trim()) ||
                    Boolean(ad.media_url && /<[a-z][\s\S]*>/i.test(ad.media_url)) ||
                    Boolean(ad.p_frame_url)
                const hasScript = Boolean(
                    sanitizeSafeAdUrl(ad.script_url || ad.media_url, { allowLocalMedia: true })
                )
                return hasHtml || hasScript
            }
            if (mType === 'iframe' || mType === 'lottie') {
                return Boolean(ad.p_frame_url || safeMedia || safeTarget || ad._id)
            }
            if (mType === 'vast_xml' || mType === 'vast') {
                return Boolean(ad.vast_url || safeMedia || ad.title)
            }
            if (mType === 'native_card') {
                return Boolean(safeMedia || safeTarget || ad.title)
            }
            return Boolean(safeMedia || safeTarget || ad.title)
        })
        return typeof maxItems === 'number' && maxItems > 0
            ? filtered.slice(0, maxItems)
            : filtered
    }, [adsEnabled, getAdsForPosition, position, maxItems])

    const handleSmoothDismiss = useCallback(
        (adId: string, e?: React.MouseEvent) => {
            if (e) {
                e.preventDefault()
                e.stopPropagation()
            }
            setClosingIds((prev) => ({ ...prev, [adId]: true }))
            window.setTimeout(() => {
                markDismissed(adId)
            }, 200)
        },
        [markDismissed]
    )

    // Allow Escape key to dismiss popup_overlay cleanly
    useEffect(() => {
        if (canonicalPosition !== 'popup_overlay' || eligibleAds.length === 0) return
        const topAd = eligibleAds[0]
        const onKeyDown = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                handleSmoothDismiss(topAd._id)
            }
        }
        window.addEventListener('keydown', onKeyDown)
        return () => window.removeEventListener('keydown', onKeyDown)
    }, [canonicalPosition, eligibleAds, handleSmoothDismiss])

    if (!adsEnabled || eligibleAds.length === 0) return null

    // =========================================================================
    // 0. STICKY LEFT & STICKY RIGHT (Desktop Fixed Sidebars)
    // =========================================================================
    if (canonicalPosition === 'sticky_left' || canonicalPosition === 'sticky_right') {
        const ad = eligibleAds[0]
        const isClosing = Boolean(closingIds[ad._id])
        const isLeft = canonicalPosition === 'sticky_left'
        const allowClose = ad.allow_close !== false

        return (
            <aside
                data-no-popunder="true"
                aria-label={ad.title || 'Quảng cáo đối tác'}
                className={`hidden xl:block fixed top-24 ${isLeft ? 'left-2' : 'right-2'} z-40 w-[140px] 2xl:w-[160px] transform transition-[transform,opacity] duration-200 ease-out motion-reduce:transition-none ${
                    entered && !isClosing
                        ? 'opacity-100 translate-y-0'
                        : 'opacity-0 translate-y-3 pointer-events-none'
                } ${className}`}
            >
                <ImpressionViewableBox
                    adId={ad._id}
                    onViewable={trackImpression}
                    className="relative rounded-xl overflow-hidden bg-[#141722]/95 backdrop-blur-xl border border-white/[0.12] shadow-2xl"
                >
                    {allowClose && (
                        <button
                            type="button"
                            data-no-popunder="true"
                            onClick={(e) => handleSmoothDismiss(ad._id, e)}
                            aria-label="Đóng quảng cáo"
                            title="Đóng quảng cáo"
                            className="absolute top-1 right-1 z-20 w-7 h-7 rounded-full bg-black/80 hover:bg-black text-slate-300 hover:text-white flex items-center justify-center transition cursor-pointer"
                        >
                            <X className="w-3.5 h-3.5" />
                        </button>
                    )}
                    <CreativeMediaRenderer
                        creative={{
                            ...ad,
                            ad_id: ad._id,
                            open_in_new_tab: ad.open_in_new_tab !== false,
                        }}
                        showBadge={true}
                        disableImpressionTracking={true}
                    />
                </ImpressionViewableBox>
            </aside>
        )
    }

    // =========================================================================
    // 0.1 STICKY TOP BANNER
    // =========================================================================
    if (canonicalPosition === 'sticky_top') {
        const ad = eligibleAds[0]
        const isClosing = Boolean(closingIds[ad._id])
        const allowClose = ad.allow_close !== false

        return (
            <div
                data-no-popunder="true"
                role="banner"
                aria-label={ad.title || 'Quảng cáo tài trợ'}
                className={`fixed top-[calc(60px+env(safe-area-inset-top,0px))] inset-x-0 z-30 bg-[#0c0e15]/95 backdrop-blur-md border-b border-white/[0.1] shadow-xl flex items-center justify-center transition-[transform,opacity] duration-200 ease-out ${
                    entered && !isClosing ? 'opacity-100 translate-y-0' : 'opacity-0 -translate-y-full pointer-events-none'
                } ${className}`}
            >
                <ImpressionViewableBox
                    adId={ad._id}
                    onViewable={trackImpression}
                    className="w-full max-w-[1400px] mx-auto px-4 py-1.5 flex items-center justify-between gap-3 min-h-[44px]"
                >
                    <div className="flex-1 min-w-0 flex items-center justify-center">
                        <CreativeMediaRenderer
                            creative={{
                                ...ad,
                                ad_id: ad._id,
                                max_height: ad.height_px || 64,
                                open_in_new_tab: ad.open_in_new_tab !== false,
                            }}
                            showBadge={false}
                            disableImpressionTracking={true}
                        />
                    </div>
                    {allowClose && (
                        <button
                            type="button"
                            data-no-popunder="true"
                            onClick={(e) => handleSmoothDismiss(ad._id, e)}
                            aria-label="Đóng quảng cáo"
                            className="p-1 rounded-lg bg-white/[0.08] hover:bg-white/[0.16] text-slate-300 hover:text-white shrink-0 transition cursor-pointer"
                        >
                            <X className="w-4 h-4" />
                        </button>
                    )}
                </ImpressionViewableBox>
            </div>
        )
    }

    // =========================================================================
    // 0.3 NATIVE CATEGORY SLOT (for "Bạn đang quan tâm gì?" grid)
    // =========================================================================
    if (canonicalPosition === 'native_category') {
        const ad = eligibleAds[0]
        return (
            <ImpressionViewableBox
                adId={ad._id}
                onViewable={trackImpression}
                className={`shrink-0 bg-[#222533] hover:bg-[#2a2e40] border border-white/10 hover:border-amber-400/40 rounded-lg px-4 py-3 flex items-center justify-between gap-2.5 transition-colors duration-200 cursor-pointer group ${
                    ad.animation_preset || ''
                } ${className}`}
            >
                <CreativeMediaRenderer
                    creative={{
                        ...ad,
                        ad_id: ad._id,
                        open_in_new_tab: ad.open_in_new_tab !== false,
                    }}
                    showBadge={false}
                    disableImpressionTracking={true}
                    className="w-full flex items-center justify-between gap-2"
                />
            </ImpressionViewableBox>
        )
    }

    // =========================================================================
    // 0.4 SPONSOR STRIP (Nhà tài trợ uy tín)
    // =========================================================================
    if (canonicalPosition === 'sponsor_strip') {
        const sponsors = eligibleAds.slice(0, 6)
        const isTwoOnly = sponsors.length === 2
        return (
            <div className={`w-full my-6 p-4 rounded-2xl bg-white/[0.03] border border-white/[0.06] ${className}`}>
                <div className="flex items-center gap-2 mb-3">
                    <span className="w-2 h-2 rounded-full bg-[#ff5e1a] animate-pulse" />
                    <h4 className="text-xs font-bold uppercase tracking-wider text-slate-300">
                        Nhà tài trợ uy tín
                    </h4>
                </div>
                <div className={isTwoOnly ? 'grid grid-cols-1 sm:grid-cols-2 gap-3.5 items-stretch' : 'grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-3'}>
                    {sponsors.map((sp) => (
                        <ImpressionViewableBox
                            key={sp._id}
                            adId={sp._id}
                            onViewable={trackImpression}
                            className="rounded-xl overflow-hidden bg-black/40 border border-white/[0.08] hover:border-amber-400/50 transition-all hover:-translate-y-0.5"
                        >
                            <CreativeMediaRenderer
                                creative={{
                                    ...sp,
                                    ad_id: sp._id,
                                    open_in_new_tab: sp.open_in_new_tab !== false,
                                }}
                                showBadge={false}
                                disableImpressionTracking={true}
                                className="w-full h-16 object-contain p-2"
                            />
                        </ImpressionViewableBox>
                    ))}
                </div>
            </div>
        )
    }

    // =========================================================================
    // 1. POPUP OVERLAY (centered modal, GPU scale/opacity, Escape/backdrop close)
    // =========================================================================
    if (canonicalPosition === 'popup_overlay') {
        const ad = eligibleAds[0]
        const isClosing = Boolean(closingIds[ad._id])
        const safeMedia = sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true })
        const safeTarget = sanitizeSafeAdUrl(ad.target_url, {
            allowLocalMedia: true,
            allowRelativePath: true,
        })
        const badgeLabel = (ad.badge_label || 'Tài trợ').trim()
        const ctaText = (ad.cta_text || 'Xem chi tiết').trim()

        return (
            <div
                data-no-popunder="true"
                role="dialog"
                aria-modal="true"
                aria-label={ad.title || 'Quảng cáo tài trợ'}
                onClick={() => handleSmoothDismiss(ad._id)}
                className={`fixed inset-0 z-[120] bg-black/75 backdrop-blur-sm flex items-center justify-center p-3 sm:p-6 transition-opacity duration-200 ease-out motion-reduce:transition-none ${
                    entered && !isClosing ? 'opacity-100' : 'opacity-0 pointer-events-none'
                }`}
            >
                <ImpressionViewableBox
                    adId={ad._id}
                    onViewable={trackImpression}
                    className={`relative w-full max-w-[92vw] sm:max-w-lg md:max-w-xl max-h-[85vh] rounded-2xl overflow-hidden bg-[#141722] border border-white/[0.12] shadow-[0_24px_80px_rgba(0,0,0,0.85)] flex flex-col transform transition-[transform,opacity] duration-200 ease-out motion-reduce:transition-none ${
                        entered && !isClosing ? 'scale-100 opacity-100' : 'scale-95 opacity-0'
                    }`}
                >
                    <div onClick={(e) => e.stopPropagation()} className="flex flex-col max-h-[85vh]">
                        {/* Header Bar */}
                        <div className="flex items-center justify-between gap-2 px-4 py-2.5 bg-[#0e1018] border-b border-white/[0.08]">
                            <div className="flex items-center gap-2 min-w-0">
                                <span className="px-2 py-0.5 rounded-md bg-white/[0.08] border border-white/10 text-[10px] font-semibold text-amber-300 uppercase tracking-wider shrink-0">
                                    {badgeLabel}
                                </span>
                                <span className="text-xs sm:text-sm font-semibold text-white truncate">
                                    {ad.title}
                                </span>
                            </div>
                            <button
                                type="button"
                                data-no-popunder="true"
                                onClick={(e) => handleSmoothDismiss(ad._id, e)}
                                aria-label="Đóng quảng cáo"
                                className="w-9 h-9 min-w-[36px] min-h-[36px] rounded-xl bg-white/[0.08] hover:bg-white/[0.16] text-slate-200 hover:text-white flex items-center justify-center transition-colors cursor-pointer shrink-0"
                            >
                                <X className="w-4 h-4" />
                            </button>
                        </div>

                        {/* Creative Body */}
                        <SafeAdLink
                            href={safeTarget}
                            disabled={isCodeCreativeAd(ad)}
                            onTrackClick={() => trackClick(ad._id)}
                            ariaLabel={ad.title}
                            className="block relative bg-black/90 overflow-hidden group"
                        >
                            <div className="w-full max-h-[55vh] flex items-center justify-center overflow-hidden">
                                <SafeCreativeMedia
                                    ad={ad}
                                    mediaUrl={safeMedia}
                                    videoObjectFit="contain"
                                    className="w-full max-h-[55vh] object-contain transition-transform duration-200 ease-out group-hover:scale-[1.01] motion-reduce:transition-none"
                                />
                            </div>
                        </SafeAdLink>

                        {/* Footer Actions */}
                        <div className="px-4 py-3 bg-[#0e1018] border-t border-white/[0.08] flex items-center justify-end gap-2.5">
                            <button
                                type="button"
                                data-no-popunder="true"
                                onClick={(e) => handleSmoothDismiss(ad._id, e)}
                                className="px-3.5 py-2 rounded-xl bg-white/[0.06] hover:bg-white/[0.12] text-xs font-medium text-slate-300 hover:text-white transition-colors cursor-pointer"
                            >
                                Đóng
                            </button>
                            {safeTarget && (
                                <SafeAdLink
                                    href={safeTarget}
                                    onTrackClick={() => trackClick(ad._id)}
                                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff8533] hover:brightness-110 text-xs font-bold text-white shadow-lg shadow-[#ff5e1a]/25 transition-opacity cursor-pointer"
                                >
                                    <span>{ctaText}</span>
                                    <ExternalLink className="w-3.5 h-3.5" />
                                </SafeAdLink>
                            )}
                        </div>
                    </div>
                </ImpressionViewableBox>
            </div>
        )
    }

    // =========================================================================
    // 2. CATFISH BOTTOM & STICKY BOTTOM (Unified, respects width_px/height_px/object_fit/cta_text)
    // =========================================================================
    if (canonicalPosition === 'catfish_bottom') {
        const ad = eligibleAds[0]
        const isClosing = Boolean(closingIds[ad._id])
        const safeMedia = sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true })
        const safeTarget = sanitizeSafeAdUrl(ad.target_url, {
            allowLocalMedia: true,
            allowRelativePath: true,
        })
        const badgeLabel = (ad.badge_label || 'Tài trợ').trim()
        const rawCtaText = (ad.cta_text || '').trim()
        const ctaText = rawCtaText || 'Xem ngay'
        const mType = String(ad.media_type || 'image').toLowerCase()
        const isNativeCard = mType === 'native_card'
        const resolvedFit: AdObjectFit = ad.object_fit || 'fill'
        const desktopBottomPx =
            !viewport.isMobile && typeof ad.offset_bottom_px === 'number'
                ? Math.min(120, Math.max(0, ad.offset_bottom_px))
                : 0
        const hasExplicitWidth = typeof ad.width_px === 'number' && ad.width_px > 0
        const hasExplicitHeight = typeof ad.height_px === 'number' && ad.height_px > 0
        const boxStyle = computeContainerStyle(ad, viewport.isMobile, {
            defaultMaxWidth: 960,
            mobileMaxHeight: 60,
            desktopMaxHeight: 90,
        })
        const isPureMediaBanner =
            !isNativeCard &&
            Boolean(safeMedia) &&
            (mType === 'image' || mType === 'animated_image' || mType === 'video') &&
            !rawCtaText

        return (
            <div
                data-no-popunder="true"
                style={{
                    bottom: viewport.isMobile ? 0 : desktopBottomPx,
                    paddingBottom: viewport.isMobile ? 'env(safe-area-inset-bottom)' : undefined,
                }}
                className={`fixed inset-x-0 z-40 pointer-events-none flex ${getAlignmentFlexClass(
                    ad.alignment
                )} md:px-4 transform transition-[transform,opacity] duration-200 ease-out motion-reduce:transition-none ${
                    entered && !isClosing
                        ? 'opacity-100 translate-y-0'
                        : 'opacity-0 translate-y-4'
                } ${className}`}
            >
                <ImpressionViewableBox
                    adId={ad._id}
                    onViewable={trackImpression}
                    style={{
                        width: hasExplicitWidth ? boxStyle.width : '100%',
                        maxWidth: viewport.isMobile && !hasExplicitWidth ? '100%' : boxStyle.maxWidth,
                        height: hasExplicitHeight ? boxStyle.height : undefined,
                    }}
                    className={`pointer-events-auto relative ${
                        hasExplicitHeight
                            ? ''
                            : 'h-[56px] max-h-[60px] md:h-auto md:max-h-[90px]'
                    } bg-[#12141d]/95 backdrop-blur-md border-t md:border border-white/[0.12] md:rounded-2xl shadow-[0_-8px_32px_rgba(0,0,0,0.65)] overflow-hidden flex items-center`}
                >
                    <SafeAdLink
                        href={safeTarget}
                        disabled={isCodeCreativeAd(ad)}
                        onTrackClick={() => trackClick(ad._id)}
                        ariaLabel={ad.title}
                        className={`flex-1 min-w-0 h-full flex items-center group ${
                            isPureMediaBanner || isEmbeddableRichAd(ad)
                                ? 'p-0'
                                : 'gap-2.5 sm:gap-3.5 px-2.5 sm:px-4 py-1.5'
                        }`}
                    >
                        {isEmbeddableRichAd(ad) ? (
                            <div className="w-full h-full flex items-center justify-center overflow-hidden">
                                <SafeCreativeMedia ad={ad} mediaUrl={safeMedia} objectFit={resolvedFit} className="w-full h-full" />
                            </div>
                        ) : isPureMediaBanner ? (
                            <div className="w-full h-full flex items-center justify-center overflow-hidden">
                                <SafeCreativeMedia
                                    ad={ad}
                                    mediaUrl={safeMedia}
                                    objectFit={resolvedFit}
                                    className="w-full h-full"
                                />
                            </div>
                        ) : (
                            <>
                                {safeMedia && (
                                    <div
                                        className={`w-16 sm:w-24 md:w-28 h-[42px] md:h-[62px] rounded-lg overflow-hidden border border-white/10 shrink-0 ${
                                            resolvedFit === 'contain' ? 'bg-black/60' : ''
                                        }`}
                                    >
                                        <SafeCreativeMedia
                                            ad={ad}
                                            mediaUrl={safeMedia}
                                            objectFit={resolvedFit}
                                            compactThumbnail
                                            className="w-full h-full"
                                        />
                                    </div>
                                )}
                                <div className="flex-1 min-w-0">
                                    <div className="flex items-center gap-1.5">
                                        <span className="px-1.5 py-0.5 rounded bg-white/[0.08] text-[9px] sm:text-[10px] font-semibold text-amber-300 uppercase tracking-wide shrink-0">
                                            {badgeLabel}
                                        </span>
                                        <p className="text-xs sm:text-sm font-semibold text-white group-hover:text-[#ff9a3c] truncate transition-colors">
                                            {ad.title}
                                        </p>
                                    </div>
                                </div>
                                {safeTarget && (
                                    <span className="hidden sm:inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-[#ff5e1a] group-hover:bg-[#ff7315] text-[11px] font-bold text-white shrink-0 transition-colors">
                                        <span>{ctaText}</span>
                                        <ExternalLink className="w-3 h-3" />
                                    </span>
                                )}
                            </>
                        )}
                    </SafeAdLink>

                    {ad.allow_close !== false && (
                        <button
                            type="button"
                            data-no-popunder="true"
                            onClick={(e) => handleSmoothDismiss(ad._id, e)}
                            aria-label="Đóng quảng cáo"
                            title="Đóng quảng cáo"
                            className={`${
                                isPureMediaBanner
                                    ? 'absolute top-1.5 right-1.5 z-20 bg-black/70 hover:bg-black/90'
                                    : 'mr-1.5 sm:mr-2.5 bg-white/[0.08] hover:bg-white/[0.16]'
                            } w-9 h-9 min-w-[36px] min-h-[36px] rounded-xl text-slate-300 hover:text-white flex items-center justify-center transition-colors cursor-pointer shrink-0`}
                        >
                            <X className="w-4 h-4" />
                        </button>
                    )}
                </ImpressionViewableBox>
            </div>
        )
    }

    // =========================================================================
    // 3. FLOATING CORNER (bottom_right | bottom_left + offset_bottom_px)
    // =========================================================================
    if (canonicalPosition === 'floating_corner') {
        const ad = eligibleAds[0]
        const isClosing = Boolean(closingIds[ad._id])
        const safeMedia = sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true })
        const safeTarget = sanitizeSafeAdUrl(ad.target_url, {
            allowLocalMedia: true,
            allowRelativePath: true,
        })
        const badgeLabel = (ad.badge_label || 'Tài trợ').trim()
        const ctaText = (ad.cta_text || 'Khám phá').trim()
        const resolvedFit: AdObjectFit = ad.object_fit || 'fill'
        const hasExplicitWidth = typeof ad.width_px === 'number' && ad.width_px > 0
        const hasExplicitHeight = typeof ad.height_px === 'number' && ad.height_px > 0
        const isLeft = String(ad.corner_position || 'bottom_right').toLowerCase() === 'bottom_left'
        const rawOffset =
            typeof ad.offset_bottom_px === 'number' && Number.isFinite(ad.offset_bottom_px)
                ? ad.offset_bottom_px
                : 16
        const clampedBottom = viewport.isMobile
            ? Math.min(84, Math.max(12, rawOffset))
            : Math.min(120, Math.max(16, rawOffset))

        return (
            <div
                data-no-popunder="true"
                style={{
                    bottom: `${clampedBottom}px`,
                    width: hasExplicitWidth ? `${ad.width_px}px` : undefined,
                }}
                className={`fixed z-40 ${
                    isLeft ? 'left-3 sm:left-5' : 'right-3 sm:right-5'
                } ${
                    hasExplicitWidth ? 'max-w-[calc(100vw-24px)]' : 'w-[240px] sm:w-[290px] max-w-[calc(100vw-24px)]'
                } transform transition-[transform,opacity] duration-200 ease-out motion-reduce:transition-none ${
                    entered && !isClosing
                        ? 'opacity-100 translate-y-0'
                        : 'opacity-0 translate-y-3 pointer-events-none'
                } ${className}`}
            >
                <ImpressionViewableBox
                    adId={ad._id}
                    onViewable={trackImpression}
                    style={{
                        height: hasExplicitHeight ? `${ad.height_px}px` : undefined,
                    }}
                    className="relative rounded-2xl overflow-hidden bg-[#141722]/95 backdrop-blur-xl border border-white/[0.12] shadow-[0_16px_48px_rgba(0,0,0,0.75)] flex flex-col"
                >
                    <button
                        type="button"
                        data-no-popunder="true"
                        onClick={(e) => handleSmoothDismiss(ad._id, e)}
                        aria-label="Đóng quảng cáo"
                        title="Đóng quảng cáo"
                        className="absolute top-1.5 right-1.5 z-20 w-9 h-9 min-w-[36px] min-h-[36px] rounded-full bg-black/75 hover:bg-black text-slate-200 hover:text-white border border-white/15 flex items-center justify-center transition-colors cursor-pointer"
                    >
                        <X className="w-4 h-4" />
                    </button>

                    <SafeAdLink
                        href={safeTarget}
                        disabled={isCodeCreativeAd(ad)}
                        onTrackClick={() => trackClick(ad._id)}
                        ariaLabel={ad.title}
                        className="block group flex-1 min-h-0 flex flex-col"
                    >
                        {(safeMedia || isEmbeddableRichAd(ad)) && (
                            <div
                                className={`relative w-full overflow-hidden ${
                                    hasExplicitHeight
                                        ? 'flex-1 min-h-0'
                                        : 'aspect-video max-h-[145px]'
                                } ${resolvedFit === 'contain' ? 'bg-black' : ''}`}
                            >
                                <SafeCreativeMedia
                                    ad={ad}
                                    mediaUrl={safeMedia}
                                    objectFit={resolvedFit}
                                    compactThumbnail
                                    className="w-full h-full transition-transform duration-200 ease-out group-hover:scale-[1.03] motion-reduce:transition-none"
                                />
                                <span className="absolute top-2 left-2 px-2 py-0.5 rounded-md bg-black/75 backdrop-blur-sm border border-white/10 text-[10px] font-semibold text-amber-300">
                                    {badgeLabel}
                                </span>
                            </div>
                        )}
                        <div className="p-2.5 sm:p-3 flex items-center justify-between gap-2 shrink-0">
                            <div className="min-w-0 flex-1">
                                {!safeMedia && (
                                    <span className="inline-block mb-1 px-1.5 py-0.5 rounded bg-white/[0.08] text-[9px] font-semibold text-amber-300">
                                        {badgeLabel}
                                    </span>
                                )}
                                <p className="text-xs font-semibold text-white group-hover:text-[#ff9a3c] line-clamp-2 transition-colors">
                                    {ad.title}
                                </p>
                            </div>
                            {safeTarget && (
                                <span className="shrink-0 px-2.5 py-1 rounded-lg bg-[#ff5e1a]/90 group-hover:bg-[#ff5e1a] text-[11px] font-bold text-white transition-colors">
                                    {ctaText}
                                </span>
                            )}
                        </div>
                    </SafeAdLink>
                </ImpressionViewableBox>
            </div>
        )
    }

    // =========================================================================
    // 4. WATCH BELOW PLAYER (also maps legacy next_ep_card)
    // =========================================================================
    if (canonicalPosition === 'watch_below_player') {
        const displayAds = eligibleAds.slice(0, typeof maxItems === 'number' && maxItems > 0 ? maxItems : 2)
        const isMulti = displayAds.length >= 2

        return (
            <div
                data-no-popunder="true"
                className={`w-full my-4 ${
                    isMulti ? 'grid grid-cols-1 sm:grid-cols-2 gap-3.5 items-stretch' : 'flex flex-col gap-3'
                } ${className}`}
            >
                {displayAds.map((ad) => {
                    const isClosing = Boolean(closingIds[ad._id])
                    const safeMedia = sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true })
                    const safeTarget = sanitizeSafeAdUrl(ad.target_url, {
                        allowLocalMedia: true,
                        allowRelativePath: true,
                    })
                    const badgeLabel = (ad.badge_label || 'Tài trợ').trim()
                    const ctaText = (ad.cta_text || 'Xem ưu đãi').trim()
                    const resolvedFit: AdObjectFit = ad.object_fit || 'fill'
                    const hasExplicitHeight = typeof ad.height_px === 'number' && ad.height_px > 0
                    const boxStyle = computeContainerStyle(ad, viewport.isMobile, {
                        defaultMaxWidth: 1200,
                        mobileMaxHeight: 160,
                        desktopMaxHeight: 180,
                    })
                    const effectiveStyle: React.CSSProperties = isMulti
                        ? { ...boxStyle, width: '100%', maxWidth: '100%' }
                        : boxStyle

                    return (
                        <div
                            key={ad._id}
                            className={`w-full min-w-0 flex ${getAlignmentFlexClass(ad.alignment)}`}
                        >
                            <ImpressionViewableBox
                                adId={ad._id}
                                onViewable={trackImpression}
                                style={effectiveStyle}
                                className={`relative rounded-2xl bg-[#151824]/90 border border-white/[0.09] hover:border-white/[0.18] overflow-hidden shadow-lg transform transition-[transform,opacity] duration-200 ease-out motion-reduce:transition-none ${
                                    entered && !isClosing
                                        ? 'opacity-100 translate-y-0'
                                        : 'opacity-0 translate-y-2'
                                }`}
                            >
                                {hasExplicitHeight && safeMedia && !isEmbeddableRichAd(ad) ? (
                                    <>
                                        <span className="pointer-events-none absolute top-1.5 left-2 z-20 px-1.5 py-0.5 rounded bg-black/70 backdrop-blur-sm border border-white/10 text-[9px] sm:text-[10px] font-semibold text-amber-300/95">
                                            {badgeLabel}
                                        </span>
                                        <button
                                            type="button"
                                            data-no-popunder="true"
                                            onClick={(e) => handleSmoothDismiss(ad._id, e)}
                                            aria-label="Đóng quảng cáo"
                                            title="Đóng quảng cáo"
                                            className="absolute top-1.5 right-1.5 z-20 w-9 h-9 min-w-[36px] min-h-[36px] rounded-xl bg-black/65 hover:bg-black/85 text-slate-300 hover:text-white border border-white/10 flex items-center justify-center transition-colors cursor-pointer"
                                        >
                                            <X className="w-4 h-4" />
                                        </button>
                                        <SafeAdLink
                                            href={safeTarget}
                                            disabled={isCodeCreativeAd(ad)}
                                            onTrackClick={() => trackClick(ad._id)}
                                            ariaLabel={ad.title}
                                            className="block w-full h-full group"
                                        >
                                            <SafeCreativeMedia
                                                ad={ad}
                                                mediaUrl={safeMedia}
                                                objectFit={resolvedFit}
                                                className="w-full h-full"
                                            />
                                        </SafeAdLink>
                                    </>
                                ) : (
                                    <div className="flex items-center justify-between gap-3 p-3 sm:p-3.5 h-full">
                                        <SafeAdLink
                                            href={safeTarget}
                                            disabled={isCodeCreativeAd(ad)}
                                            onTrackClick={() => trackClick(ad._id)}
                                            ariaLabel={ad.title}
                                            className="flex-1 min-w-0 flex items-center gap-3 sm:gap-4 group"
                                        >
                                            {isEmbeddableRichAd(ad) ? (
                                                <div className="w-full">
                                                    <SafeCreativeMedia ad={ad} mediaUrl={safeMedia} objectFit={resolvedFit} />
                                                </div>
                                            ) : (
                                                <>
                                                    {safeMedia && (
                                                        <div
                                                            className={`w-24 sm:w-40 aspect-video rounded-xl overflow-hidden border border-white/[0.08] shrink-0 ${
                                                                resolvedFit === 'contain' ? 'bg-black/70' : ''
                                                            }`}
                                                        >
                                                            <SafeCreativeMedia
                                                                ad={ad}
                                                                mediaUrl={safeMedia}
                                                                objectFit={resolvedFit}
                                                                compactThumbnail
                                                                className="w-full h-full transition-transform duration-200 ease-out group-hover:scale-[1.03] motion-reduce:transition-none"
                                                            />
                                                        </div>
                                                    )}
                                                    <div className="flex-1 min-w-0">
                                                        <span className="inline-block px-2 py-0.5 rounded-md bg-white/[0.07] text-[10px] font-semibold text-amber-300 uppercase tracking-wider mb-1">
                                                            {badgeLabel}
                                                        </span>
                                                        <h4 className="text-xs sm:text-sm md:text-base font-bold text-white group-hover:text-[#ff9a3c] line-clamp-2 transition-colors">
                                                            {ad.title}
                                                        </h4>
                                                    </div>
                                                    {safeTarget && (
                                                        <span className="hidden sm:inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff8533] text-white text-xs font-bold shrink-0 shadow-md shadow-[#ff5e1a]/20">
                                                            <span>{ctaText}</span>
                                                            <ExternalLink className="w-3.5 h-3.5" />
                                                        </span>
                                                    )}
                                                </>
                                            )}
                                        </SafeAdLink>

                                        <button
                                            type="button"
                                            data-no-popunder="true"
                                            onClick={(e) => handleSmoothDismiss(ad._id, e)}
                                            aria-label="Đóng quảng cáo"
                                            title="Đóng quảng cáo"
                                            className="w-9 h-9 min-w-[36px] min-h-[36px] rounded-xl bg-white/[0.06] hover:bg-white/[0.14] text-slate-400 hover:text-white flex items-center justify-center transition-colors cursor-pointer shrink-0"
                                        >
                                            <X className="w-4 h-4" />
                                        </button>
                                    </div>
                                )}
                            </ImpressionViewableBox>
                        </div>
                    )
                })}
            </div>
        )
    }

    // =========================================================================
    // 5. NATIVE IN-FEED (clean OTT shelf card, 1-2 items)
    // =========================================================================
    if (canonicalPosition === 'native_infeed') {
        const displayAds = eligibleAds.slice(0, 2)
        const isMulti = displayAds.length >= 2
        return (
            <div
                data-no-popunder="true"
                className={`my-6 ${
                    isMulti ? 'grid grid-cols-1 sm:grid-cols-2 gap-3.5 items-stretch' : 'grid grid-cols-1 gap-4'
                } ${className}`}
            >
                {displayAds.map((ad) => {
                    const isClosing = Boolean(closingIds[ad._id])
                    const safeMedia = sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true })
                    const safeTarget = sanitizeSafeAdUrl(ad.target_url, {
            allowLocalMedia: true,
            allowRelativePath: true,
        })
                    const badgeLabel = (ad.badge_label || 'Tài trợ').trim()
                    const ctaText = (ad.cta_text || 'Tìm hiểu thêm').trim()

                    return (
                        <ImpressionViewableBox
                            key={ad._id}
                            adId={ad._id}
                            onViewable={trackImpression}
                            className={`relative rounded-2xl bg-[#161923]/90 border border-white/[0.08] hover:border-white/[0.16] overflow-hidden shadow-lg transform transition-[transform,opacity] duration-200 ease-out motion-reduce:transition-none ${
                                entered && !isClosing
                                    ? 'opacity-100 translate-y-0'
                                    : 'opacity-0 translate-y-2'
                            }`}
                        >
                            <button
                                type="button"
                                data-no-popunder="true"
                                onClick={(e) => handleSmoothDismiss(ad._id, e)}
                                aria-label="Đóng quảng cáo"
                                title="Đóng quảng cáo"
                                className="absolute top-2.5 right-2.5 z-20 w-9 h-9 min-w-[36px] min-h-[36px] rounded-xl bg-black/65 hover:bg-black/85 text-slate-300 hover:text-white border border-white/10 flex items-center justify-center transition-colors cursor-pointer"
                            >
                                <X className="w-4 h-4" />
                            </button>

                            <SafeAdLink
                                href={safeTarget}
                                disabled={isCodeCreativeAd(ad)}
                                onTrackClick={() => trackClick(ad._id)}
                                ariaLabel={ad.title}
                                className="flex flex-col sm:flex-row items-stretch sm:items-center gap-3.5 sm:gap-5 p-3.5 sm:p-4 group"
                            >
                                {(safeMedia || isEmbeddableRichAd(ad)) && (
                                    <div className="w-full sm:w-56 md:w-64 aspect-video rounded-xl overflow-hidden bg-black/70 border border-white/[0.08] shrink-0 relative">
                                        <SafeCreativeMedia
                                            ad={ad}
                                            mediaUrl={safeMedia}
                                            compactThumbnail
                                            className="w-full h-full object-cover transition-transform duration-200 ease-out group-hover:scale-[1.03] motion-reduce:transition-none"
                                        />
                                        <span className="absolute top-2 left-2 px-2 py-0.5 rounded-md bg-black/75 backdrop-blur-sm text-[10px] font-semibold text-amber-300 border border-white/10">
                                            {badgeLabel}
                                        </span>
                                    </div>
                                )}

                                <div className="flex-1 min-w-0 pr-8 sm:pr-10">
                                    {!safeMedia && (
                                        <span className="inline-block px-2 py-0.5 rounded-md bg-white/[0.08] text-[10px] font-semibold text-amber-300 uppercase tracking-wider mb-1.5">
                                            {badgeLabel}
                                        </span>
                                    )}
                                    <h4 className="text-sm sm:text-base md:text-lg font-bold text-white group-hover:text-[#ff9a3c] line-clamp-2 transition-colors">
                                        {ad.title}
                                    </h4>
                                    {safeTarget && (
                                        <div className="mt-3">
                                            <span className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-white/[0.08] group-hover:bg-[#ff5e1a] text-xs font-semibold text-white transition-colors">
                                                <span>{ctaText}</span>
                                                <ExternalLink className="w-3 h-3" />
                                            </span>
                                        </div>
                                    )}
                                </div>
                            </SafeAdLink>
                        </ImpressionViewableBox>
                    )
                })}
            </div>
        )
    }

    // =========================================================================
    // 6. SIDEBAR BANNER
    // =========================================================================
    if (canonicalPosition === 'sidebar_banner') {
        const ad = eligibleAds[0]
        const isClosing = Boolean(closingIds[ad._id])
        const safeMedia = sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true })
        const safeTarget = sanitizeSafeAdUrl(ad.target_url, {
            allowLocalMedia: true,
            allowRelativePath: true,
        })
        const badgeLabel = (ad.badge_label || 'Tài trợ').trim()
        const resolvedFit: AdObjectFit = ad.object_fit || 'fill'
        const hasExplicitHeight = typeof ad.height_px === 'number' && ad.height_px > 0
        const sidebarStyle = computeContainerStyle(ad, viewport.isMobile, {
            defaultMaxWidth: 320,
            mobileMaxHeight: 260,
            desktopMaxHeight: 320,
        })

        return (
            <div
                data-no-popunder="true"
                className={`w-full flex ${getAlignmentFlexClass(ad.alignment)} my-4 ${className}`}
            >
                <ImpressionViewableBox
                    adId={ad._id}
                    onViewable={trackImpression}
                    style={sidebarStyle}
                    className={`relative rounded-2xl overflow-hidden bg-[#141722] border border-white/[0.08] shadow-lg flex flex-col transform transition-[transform,opacity] duration-200 ease-out motion-reduce:transition-none ${
                        entered && !isClosing
                            ? 'opacity-100 translate-y-0'
                            : 'opacity-0 translate-y-2'
                    }`}
                >
                    <button
                        type="button"
                        data-no-popunder="true"
                        onClick={(e) => handleSmoothDismiss(ad._id, e)}
                        aria-label="Đóng quảng cáo"
                        className="absolute top-2 right-2 z-20 w-9 h-9 min-w-[36px] min-h-[36px] rounded-full bg-black/70 hover:bg-black text-slate-200 hover:text-white flex items-center justify-center transition-colors cursor-pointer"
                    >
                        <X className="w-4 h-4" />
                    </button>
                    <SafeAdLink
                        href={safeTarget}
                        disabled={isCodeCreativeAd(ad)}
                        onTrackClick={() => trackClick(ad._id)}
                        ariaLabel={ad.title}
                        className="block group flex-1 min-h-0 flex flex-col"
                    >
                        <div className={hasExplicitHeight ? 'flex-1 min-h-0 overflow-hidden' : 'overflow-hidden'}>
                            <SafeCreativeMedia
                                ad={ad}
                                mediaUrl={safeMedia}
                                objectFit={resolvedFit}
                                className={`w-full ${hasExplicitHeight ? 'h-full' : 'max-h-[250px]'}`}
                            />
                        </div>
                        <div className="px-3 py-2 flex items-center justify-between gap-2 bg-[#0f121b] shrink-0">
                            <span className="text-[10px] font-semibold text-amber-300 shrink-0">
                                {badgeLabel}
                            </span>
                            <span className="text-xs font-medium text-slate-200 group-hover:text-white truncate">
                                {ad.title}
                            </span>
                        </div>
                    </SafeAdLink>
                </ImpressionViewableBox>
            </div>
        )
    }

    // =========================================================================
    // 7. HEADER BANNER, FOOTER BANNER & BETWEEN SHELVES (2+ Banners Horizontal Grid + Exact Size + Full Stretch)
    // =========================================================================
    const bannerAds = eligibleAds.slice(
        0,
        typeof maxItems === 'number' && maxItems > 0 ? maxItems : 4
    )
    const isHorizontalMultiBanner = bannerAds.length >= 2

    return (
        <div
            data-no-popunder="true"
            className={`w-full my-4 sm:my-5 ${
                isHorizontalMultiBanner
                    ? 'grid grid-cols-1 sm:grid-cols-2 gap-3.5 items-stretch'
                    : 'flex flex-col gap-3'
            } ${className}`}
        >
            {bannerAds.map((ad) => {
                const isClosing = Boolean(closingIds[ad._id])
                const safeMedia = sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true })
                const safeTarget = sanitizeSafeAdUrl(ad.target_url, {
                    allowLocalMedia: true,
                    allowRelativePath: true,
                })
                const badgeLabel = (ad.badge_label || 'Tài trợ').trim()
                const ctaText = (ad.cta_text || 'Xem ngay').trim()
                const isNativeCard = String(ad.media_type || '').toLowerCase() === 'native_card'
                const resolvedFit: AdObjectFit = ad.object_fit || 'fill'
                const hasExplicitHeight = typeof ad.height_px === 'number' && ad.height_px > 0
                const style = computeContainerStyle(ad, viewport.isMobile, {
                    defaultMaxWidth: 970,
                    mobileMaxHeight: 110,
                    desktopMaxHeight: 160,
                })
                const boxStyle: React.CSSProperties = isHorizontalMultiBanner
                    ? {
                          width: '100%',
                          maxWidth: '100%',
                          height: style.height,
                      }
                    : {
                          width: style.width,
                          maxWidth: style.maxWidth,
                          height: style.height,
                      }

                return (
                    <div
                        key={ad._id}
                        className={`w-full min-w-0 flex ${getAlignmentFlexClass(ad.alignment)}`}
                    >
                        <ImpressionViewableBox
                            adId={ad._id}
                            onViewable={trackImpression}
                            style={boxStyle}
                            className={`relative rounded-2xl overflow-hidden bg-[#141722]/90 border border-white/[0.08] hover:border-white/[0.16] shadow-lg transform transition-[transform,opacity] duration-200 ease-out motion-reduce:transition-none ${
                                entered && !isClosing
                                    ? 'opacity-100 translate-y-0'
                                    : 'opacity-0 translate-y-2'
                            }`}
                        >
                            {/* Subtle corner badge & close button */}
                            <span className="pointer-events-none absolute top-1.5 left-2 z-20 px-1.5 py-0.5 rounded bg-black/70 backdrop-blur-sm border border-white/10 text-[9px] sm:text-[10px] font-semibold text-amber-300/95">
                                {badgeLabel}
                            </span>

                            <button
                                type="button"
                                data-no-popunder="true"
                                onClick={(e) => handleSmoothDismiss(ad._id, e)}
                                aria-label="Đóng quảng cáo"
                                title="Đóng quảng cáo"
                                className="absolute top-1.5 right-1.5 z-20 w-9 h-9 min-w-[36px] min-h-[36px] rounded-xl bg-black/65 hover:bg-black/85 text-slate-300 hover:text-white border border-white/10 flex items-center justify-center transition-colors cursor-pointer"
                            >
                                <X className="w-4 h-4" />
                            </button>

                            <SafeAdLink
                                href={safeTarget}
                                disabled={isCodeCreativeAd(ad)}
                                onTrackClick={() => trackClick(ad._id)}
                                ariaLabel={ad.title}
                                className={`block w-full group ${hasExplicitHeight ? 'h-full' : ''}`}
                            >
                                {isNativeCard ? (
                                    <div className="flex items-center justify-between gap-3 px-4 py-3.5 pt-7 sm:pt-3.5 sm:pl-20 pr-12 h-full">
                                        <div className="flex items-center gap-3 min-w-0">
                                            {safeMedia && (
                                                <div className="w-14 sm:w-20 aspect-video rounded-lg overflow-hidden bg-black/70 shrink-0">
                                                    <SafeCreativeMedia
                                                        ad={ad}
                                                        mediaUrl={safeMedia}
                                                        objectFit={resolvedFit}
                                                        className="w-full h-full"
                                                    />
                                                </div>
                                            )}
                                            <span className="text-xs sm:text-sm font-semibold text-white group-hover:text-[#ff9a3c] line-clamp-2 transition-colors">
                                                {ad.title}
                                            </span>
                                        </div>
                                        {safeTarget && (
                                            <span className="hidden sm:inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-[#ff5e1a] text-white text-xs font-bold shrink-0">
                                                <span>{ctaText}</span>
                                                <ExternalLink className="w-3 h-3" />
                                            </span>
                                        )}
                                    </div>
                                ) : (
                                    <div
                                        style={{
                                            height: style.height || undefined,
                                            maxHeight: hasExplicitHeight ? undefined : style.maxHeight,
                                        }}
                                        className={`w-full ${hasExplicitHeight || style.maxHeight ? 'h-full' : ''} flex items-center justify-center overflow-hidden ${
                                            resolvedFit === 'contain' ? 'bg-black/40' : ''
                                        }`}
                                    >
                                        <SafeCreativeMedia
                                            ad={ad}
                                            mediaUrl={safeMedia}
                                            objectFit={resolvedFit}
                                            className={`w-full ${
                                                resolvedFit === 'fill'
                                                    ? 'object-fill w-full h-full'
                                                    : resolvedFit === 'cover'
                                                    ? 'object-cover w-full h-full'
                                                    : hasExplicitHeight || style.maxHeight
                                                    ? 'h-full object-contain'
                                                    : 'h-auto max-h-[100px] sm:max-h-[150px] object-contain'
                                            } transition-transform duration-200 ease-out group-hover:scale-[1.01] motion-reduce:transition-none`}
                                        />
                                    </div>
                                )}
                            </SafeAdLink>
                        </ImpressionViewableBox>
                    </div>
                )
            })}
        </div>
    )
}

export default AdSlot
