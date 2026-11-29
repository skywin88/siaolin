import React, {
    FunctionComponent,
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
} from 'react'
import { baseUrl, sanitizeHttpUrl } from 'utils'
import { cdnImageUrl, cdnStreamUrl } from 'lib/cdn'
import { useViewportMode } from 'hooks/useViewportMode'
import {
    fireVastTrackingUrls,
    resolveVastCreative,
    VastResolvedCreative,
} from 'utils/vastParser'

export type CreativeMediaType =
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
    | string

export type AnimationPreset =
    | 'none'
    | 'ad-glow-pulse'
    | 'ad-shimmer'
    | 'ad-shake'
    | 'ad-hover-zoom'
    | string

export type AdObjectFit = 'fill' | 'cover' | 'contain'

export interface CreativeMediaObject {
    _id?: string
    ad_id?: string
    id?: string
    title?: string
    media_type?: CreativeMediaType
    media_url?: string | null
    mobile_media_url?: string | null
    tv_media_url?: string | null
    target_url?: string | null
    html_content?: string | null
    script_url?: string | null
    vast_url?: string | null
    p_frame_url?: string | null
    open_in_new_tab?: boolean
    animation_preset?: AnimationPreset
    custom_css_class?: string
    width?: number | string
    height?: number | string
    max_width?: number | string
    max_height?: number | string
    width_px?: number | null
    height_px?: number | null
    max_width_px?: number | null
    object_fit?: AdObjectFit
    cta_text?: string | null
    badge_label?: string | null
    allow_close?: boolean
    onClose?: () => void
}

export interface CreativeMediaRendererProps {
    creative: CreativeMediaObject
    className?: string
    onClick?: () => void
    aspectRatio?: string
    showBadge?: boolean
    autoPlayVideo?: boolean
    /**
     * Defaults to true so parent slot containers (AdSlot / DynamicAdZone) own
     * single-source IAB viewability impression tracking without 2x double-counting.
     * Pass false only when mounting CreativeMediaRenderer completely standalone.
     */
    disableImpressionTracking?: boolean
    disableClickTracking?: boolean
    disableNavigation?: boolean
}

let lottieLoaderPromise: Promise<any> | null = null

function loadLottieLibrary(): Promise<any> {
    if (typeof window === 'undefined') return Promise.reject(new Error('No window'))
    if ((window as any).lottie) return Promise.resolve((window as any).lottie)
    if (lottieLoaderPromise) return lottieLoaderPromise

    const loadScript = (src: string) =>
        new Promise<any>((resolve, reject) => {
            const script = document.createElement('script')
            script.src = src
            script.async = true
            script.onload = () => {
                if ((window as any).lottie) {
                    resolve((window as any).lottie)
                } else {
                    reject(new Error('lottie global missing'))
                }
            }
            script.onerror = () => reject(new Error(`Failed to load ${src}`))
            document.head.appendChild(script)
        })

    lottieLoaderPromise = loadScript('/static/vendor/lottie.min.js')
        .catch(() =>
            loadScript('https://cdnjs.cloudflare.com/ajax/libs/lottie-web/5.12.2/lottie.min.js')
        )
        .catch((err) => {
            lottieLoaderPromise = null
            throw err
        })

    return lottieLoaderPromise
}

export function getObjectFitClass(fit?: string | null): string {
    switch ((fit || 'fill').toLowerCase()) {
        case 'cover':
            return 'object-cover'
        case 'contain':
            return 'object-contain'
        default:
            return 'object-fill'
    }
}

/**
 * Send neutral tracking beacon for impression or click without blocking UI navigation.
 */
export const sendAdTelemetryBeacon = (
    adId: string,
    event: 'impression' | 'click',
    meta?: Record<string, any>
): void => {
    if (!adId || typeof window === 'undefined') return
    const payload = JSON.stringify({
        ad_id: adId,
        id: adId,
        event,
        type: event,
        timestamp: Date.now(),
        ...(meta || {}),
    })

    const endpoint = `${baseUrl}/api/v1/telemetry/p/`

    if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
        try {
            const blob = new Blob([payload], { type: 'application/json' })
            const success = navigator.sendBeacon(endpoint, blob)
            if (success) return
        } catch {
            // fallback to fetch
        }
    }

    fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: payload,
        keepalive: true,
    }).catch(() => {})
}

export const CreativeMediaRenderer: FunctionComponent<CreativeMediaRendererProps> = ({
    creative,
    className = '',
    onClick,
    aspectRatio,
    showBadge = true,
    autoPlayVideo = true,
    disableImpressionTracking = true,
    disableClickTracking = false,
    disableNavigation = false,
}) => {
    const containerRef = useRef<HTMLDivElement | null>(null)
    const videoRef = useRef<HTMLVideoElement | null>(null)
    const lottieContainerRef = useRef<HTMLDivElement | null>(null)
    const [hasError, setHasError] = useState(false)
    const [, setMediaLoaded] = useState(false)
    const impressionTrackedRef = useRef(false)
    const vastImpressionFiredRef = useRef(false)
    const [vastResolved, setVastResolved] = useState<VastResolvedCreative | null>(null)
    const [vastLoading, setVastLoading] = useState(false)

    // Hardware decoder cleanup on unmount
    useEffect(() => {
        return () => {
            if (videoRef.current) {
                try {
                    videoRef.current.pause()
                    videoRef.current.removeAttribute('src')
                    videoRef.current.load()
                } catch {
                    // ignore cleanup error
                }
            }
        }
    }, [])

    const viewport = useViewportMode()
    const adId = creative.ad_id || creative._id || creative.id || ''
    const rawMediaType = (creative.media_type || 'image').trim().toLowerCase()
    const resolvedObjectFit: AdObjectFit =
        creative.object_fit === 'cover' || creative.object_fit === 'fill'
            ? creative.object_fit
            : 'contain'
    const objectFitClass = getObjectFitClass(resolvedObjectFit)

    const responsiveRawMediaUrl = viewport.isMobile
        ? creative.mobile_media_url || creative.media_url
        : viewport.isTV
        ? creative.tv_media_url || creative.media_url
        : creative.media_url

    const mediaUrl = useMemo(() => {
        if (!responsiveRawMediaUrl) return ''
        const safe = sanitizeHttpUrl(responsiveRawMediaUrl, true) || ''
        if (!safe) return ''
        if (rawMediaType === 'video') {
            return cdnStreamUrl(safe) || safe
        }
        if (
            rawMediaType === 'image' ||
            rawMediaType === 'animated_image' ||
            rawMediaType === 'native_card'
        ) {
            return cdnImageUrl(safe) || safe
        }
        return safe
    }, [responsiveRawMediaUrl, rawMediaType])

    const vastTagUrl = useMemo(() => {
        if (rawMediaType !== 'vast_xml' && rawMediaType !== 'vast') return ''
        const raw = creative.vast_url || creative.media_url || ''
        return sanitizeHttpUrl(raw, true) || ''
    }, [rawMediaType, creative.vast_url, creative.media_url])

    const targetUrl = useMemo(() => {
        const raw = creative.target_url || vastResolved?.clickThroughUrl || ''
        if (!raw) return ''
        return sanitizeHttpUrl(raw, true) || ''
    }, [creative.target_url, vastResolved?.clickThroughUrl])

    const safeScriptUrl = useMemo(() => {
        if (!creative.script_url) return ''
        return sanitizeHttpUrl(creative.script_url, false) || ''
    }, [creative.script_url])

    const safePFrameUrl = useMemo(() => {
        const raw = typeof creative.p_frame_url === 'string' ? creative.p_frame_url.trim() : ''
        if (!raw) return ''
        if (
            raw.startsWith('/p-frame/') &&
            !raw.startsWith('//') &&
            !raw.includes('..') &&
            !raw.includes('\\') &&
            !/[\s"'<>]/.test(raw)
        ) {
            return raw
        }
        if (/^https?:\/\//i.test(raw)) {
            const safe = sanitizeHttpUrl(raw, false)
            if (safe) {
                try {
                    if (new URL(safe).pathname.startsWith('/p-frame/')) return safe
                } catch {
                    return ''
                }
            }
        }
        return ''
    }, [creative.p_frame_url])

    useEffect(() => {
        setHasError(false)
    }, [mediaUrl, rawMediaType, creative.html_content, safeScriptUrl, safePFrameUrl, vastTagUrl])

    // Resolve VAST XML tag when media_type is vast_xml / vast
    useEffect(() => {
        if (rawMediaType !== 'vast_xml' && rawMediaType !== 'vast') {
            setVastResolved(null)
            setVastLoading(false)
            return
        }
        if (!vastTagUrl) {
            setVastResolved(null)
            setHasError(true)
            return
        }

        const controller = new AbortController()
        let cancelled = false
        vastImpressionFiredRef.current = false
        setVastLoading(true)

        resolveVastCreative(vastTagUrl, controller.signal)
            .then((resolved) => {
                if (cancelled) return
                setVastResolved(resolved)
                setVastLoading(false)
                if (!resolved) {
                    setHasError(true)
                }
            })
            .catch((err) => {
                if (cancelled || err?.name === 'AbortError') return
                setVastLoading(false)
                setVastResolved(null)
                setHasError(true)
            })

        return () => {
            cancelled = true
            controller.abort()
        }
    }, [rawMediaType, vastTagUrl])

    // Attach HLS.js if VAST resolved an .m3u8 media file
    useEffect(() => {
        const vastMedia = vastResolved?.mediaFileUrl || ''
        if ((rawMediaType !== 'vast_xml' && rawMediaType !== 'vast') || !vastMedia) return
        if (!/\.m3u8(?:$|\?)/i.test(vastMedia)) return
        const videoEl = videoRef.current
        if (!videoEl) return

        const supportsNative =
            typeof videoEl.canPlayType === 'function' &&
            (videoEl.canPlayType('application/vnd.apple.mpegurl') !== '' ||
                videoEl.canPlayType('application/x-mpegURL') !== '')
        if (supportsNative) {
            videoEl.src = vastMedia
            if (autoPlayVideo) videoEl.play().catch(() => {})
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
                    hlsInstance.loadSource(vastMedia)
                    hlsInstance.attachMedia(videoEl)
                    hlsInstance.on(HlsCtor.Events.MANIFEST_PARSED, () => {
                        if (!cancelled && autoPlayVideo) videoEl.play().catch(() => {})
                    })
                }
            } catch {
                if (!cancelled) setHasError(true)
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
    }, [rawMediaType, vastResolved?.mediaFileUrl, autoPlayVideo])

    // Render Lottie JSON directly using lottie-web (with CDN fallback)
    const isDirectLottieJson =
        rawMediaType === 'lottie' &&
        Boolean(mediaUrl) &&
        !mediaUrl.startsWith('/p-frame/') &&
        !safePFrameUrl

    useEffect(() => {
        if (!isDirectLottieJson || !mediaUrl) return
        const container = lottieContainerRef.current
        if (!container) return

        let cancelled = false
        let animInstance: any = null

        loadLottieLibrary()
            .then((lottie) => {
                if (cancelled || !lottieContainerRef.current) return
                const preserveAspectRatio =
                    resolvedObjectFit === 'fill'
                        ? 'none'
                        : resolvedObjectFit === 'cover'
                        ? 'xMidYMid slice'
                        : 'xMidYMid meet'
                animInstance = lottie.loadAnimation({
                    container: lottieContainerRef.current,
                    renderer: 'svg',
                    loop: true,
                    autoplay: true,
                    path: mediaUrl,
                    rendererSettings: { preserveAspectRatio },
                })
                animInstance.addEventListener?.('data_failed', () => {
                    if (!cancelled) setHasError(true)
                })
            })
            .catch(() => {
                if (!cancelled) setHasError(true)
            })

        return () => {
            cancelled = true
            if (animInstance) {
                try {
                    animInstance.destroy()
                } catch {
                    // ignore
                }
            }
        }
    }, [isDirectLottieJson, mediaUrl, resolvedObjectFit])

    const animationClass = useMemo(() => {
        const preset = (creative.animation_preset || 'none').toLowerCase()
        switch (preset) {
            case 'ad-glow-pulse':
            case 'glow_pulse':
                return 'ad-glow-pulse'
            case 'ad-shimmer':
            case 'shimmer':
                return 'ad-shimmer'
            case 'ad-shake':
            case 'shake':
                return 'ad-shake'
            case 'ad-hover-zoom':
            case 'hover_zoom':
                return 'ad-hover-zoom'
            default:
                return ''
        }
    }, [creative.animation_preset])

    // Optional standalone impression beacon (disabled by default to avoid 2x counting with AdSlot)
    useEffect(() => {
        if (disableImpressionTracking) return
        if (!containerRef.current || !adId || impressionTrackedRef.current) return
        if (typeof window === 'undefined' || !('IntersectionObserver' in window)) return

        const observer = new IntersectionObserver(
            (entries) => {
                const entry = entries[0]
                if (entry && entry.isIntersecting && !impressionTrackedRef.current) {
                    impressionTrackedRef.current = true
                    sendAdTelemetryBeacon(adId, 'impression')
                    observer.disconnect()
                }
            },
            { threshold: 0.5 }
        )

        observer.observe(containerRef.current)
        return () => observer.disconnect()
    }, [adId, disableImpressionTracking])

    const handleClick = useCallback(
        (e: React.MouseEvent) => {
            if (!disableClickTracking && adId) {
                sendAdTelemetryBeacon(adId, 'click')
            }
            if (vastResolved?.clickTrackingUrls?.length) {
                fireVastTrackingUrls(vastResolved.clickTrackingUrls)
            }
            onClick?.()

            if (!disableNavigation && targetUrl) {
                e.stopPropagation()
                if (creative.open_in_new_tab !== false) {
                    window.open(targetUrl, '_blank', 'noopener,noreferrer')
                } else {
                    window.location.href = targetUrl
                }
            }
        },
        [
            adId,
            onClick,
            targetUrl,
            creative.open_in_new_tab,
            disableClickTracking,
            disableNavigation,
            vastResolved?.clickTrackingUrls,
        ]
    )

    const sponsorDomain = useMemo(() => {
        const raw = targetUrl || mediaUrl
        if (!raw) return 'Đối tác tài trợ'
        if (raw.startsWith('/')) return 'MeoPhim'
        try {
            return new URL(raw).hostname.replace(/^www\./i, '') || 'Đối tác tài trợ'
        } catch {
            return 'Đối tác tài trợ'
        }
    }, [targetUrl, mediaUrl])

    const containerStyle = useMemo<React.CSSProperties>(() => {
        const resolvedWidth =
            creative.width !== undefined
                ? creative.width
                : creative.width_px && creative.width_px > 0
                ? `${creative.width_px}px`
                : undefined
        const resolvedHeight =
            creative.height !== undefined
                ? creative.height
                : creative.height_px && creative.height_px > 0
                ? `${creative.height_px}px`
                : undefined
        const resolvedMaxWidth =
            creative.max_width !== undefined
                ? creative.max_width
                : creative.max_width_px && creative.max_width_px > 0
                ? `${creative.max_width_px}px`
                : '100%'

        return {
            aspectRatio,
            width: resolvedWidth,
            height: resolvedHeight,
            maxWidth: resolvedMaxWidth,
            maxHeight: creative.max_height,
        }
    }, [
        aspectRatio,
        creative.width,
        creative.height,
        creative.max_width,
        creative.max_height,
        creative.width_px,
        creative.height_px,
        creative.max_width_px,
    ])

    // Render media based on type
    const renderMediaContent = () => {
        if (hasError) {
            return (
                <div className="w-full h-full min-h-[60px] bg-white/[0.04] border border-white/[0.08] rounded-xl flex items-center justify-center p-3 text-center">
                    <span className="text-xs text-slate-400 font-medium">
                        {creative.title || 'MeoPhim Quảng Cáo'}
                    </span>
                </div>
            )
        }

        switch (rawMediaType) {
            case 'native_card': {
                const badgeText = (creative.badge_label || 'Tài trợ').trim()
                const ctaText = (creative.cta_text || 'Khám phá ngay').trim()
                const cardTitle = (creative.title || 'Ưu đãi đối tác tài trợ').trim()
                return (
                    <div className="w-full h-full flex flex-col justify-between bg-gradient-to-br from-[#1b1f31] via-[#151827] to-[#101320] rounded-[inherit] overflow-hidden border border-white/[0.08] group-hover:border-amber-400/40 transition-colors">
                        {mediaUrl ? (
                            <div className="relative w-full aspect-video max-h-[140px] bg-black/60 overflow-hidden shrink-0">
                                <img
                                    src={mediaUrl}
                                    alt={cardTitle}
                                    loading="lazy"
                                    decoding="async"
                                    referrerPolicy="no-referrer"
                                    onLoad={() => setMediaLoaded(true)}
                                    onError={() => setHasError(true)}
                                    className={`w-full h-full ${objectFitClass} transition-transform duration-300 group-hover:scale-105`}
                                />
                            </div>
                        ) : null}
                        <div className="p-3 flex-1 flex flex-col justify-between gap-2 min-w-0">
                            <div className="min-w-0">
                                <div className="flex items-center gap-1.5 mb-1">
                                    <span className="px-1.5 py-0.5 rounded bg-amber-500/20 border border-amber-500/35 text-[9px] font-bold uppercase tracking-wider text-amber-300 shrink-0">
                                        {badgeText}
                                    </span>
                                    <span className="text-[10px] text-slate-400 truncate">
                                        {sponsorDomain}
                                    </span>
                                </div>
                                <p className="text-xs sm:text-sm font-bold text-white group-hover:text-amber-300 line-clamp-2 leading-snug transition-colors">
                                    {cardTitle}
                                </p>
                            </div>
                            <div className="flex items-center justify-between gap-2 pt-1">
                                <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-gradient-to-r from-[#ff5e1a] to-[#ff8533] text-white text-[11px] font-bold shadow-sm">
                                    {ctaText}
                                </span>
                            </div>
                        </div>
                    </div>
                )
            }

            case 'video':
                return (
                    <video
                        ref={videoRef}
                        src={mediaUrl}
                        autoPlay={autoPlayVideo}
                        muted
                        loop
                        playsInline
                        preload="metadata"
                        onLoadedData={() => setMediaLoaded(true)}
                        onError={() => setHasError(true)}
                        className={`w-full h-full ${objectFitClass} rounded-[inherit] pointer-events-none block`}
                    />
                )

            case 'lottie': {
                if (isDirectLottieJson) {
                    return (
                        <div
                            ref={lottieContainerRef}
                            aria-label={creative.title || 'Lottie Animation'}
                            className="w-full h-full overflow-hidden rounded-[inherit] pointer-events-none"
                        />
                    )
                }
                const lottieFrameSrc =
                    safePFrameUrl ||
                    (mediaUrl.startsWith('/p-frame/') ? mediaUrl : '') ||
                    (adId ? `/p-frame/${encodeURIComponent(adId)}/` : '')
                const isRasterFallback =
                    Boolean(mediaUrl) &&
                    !mediaUrl.toLowerCase().endsWith('.json') &&
                    !mediaUrl.toLowerCase().includes('lottie')
                return (
                    <div className="w-full h-full flex items-center justify-center relative overflow-hidden">
                        {lottieFrameSrc ? (
                            <iframe
                                src={lottieFrameSrc}
                                title={creative.title || 'Lottie Animation'}
                                className="w-full h-full border-0 pointer-events-none"
                                sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms"
                                referrerPolicy="no-referrer"
                                onError={() => setHasError(true)}
                            />
                        ) : isRasterFallback ? (
                            <img
                                src={cdnImageUrl(mediaUrl) || mediaUrl}
                                alt={creative.title || 'Animation'}
                                loading="lazy"
                                decoding="async"
                                referrerPolicy="no-referrer"
                                onError={() => setHasError(true)}
                                className={`w-full h-full ${objectFitClass}`}
                            />
                        ) : (
                            <div className="w-full h-full min-h-[60px] flex items-center justify-center text-xs text-amber-300 font-semibold">
                                {creative.title || 'Lottie Animation'}
                            </div>
                        )}
                    </div>
                )
            }

            case 'iframe': {
                const iframeSrc =
                    safePFrameUrl ||
                    (mediaUrl.startsWith('/p-frame/') ? mediaUrl : '') ||
                    (adId ? `/p-frame/${encodeURIComponent(adId)}/` : '') ||
                    mediaUrl ||
                    targetUrl
                if (!iframeSrc) {
                    return (
                        <div className="w-full h-full min-h-[60px] bg-white/[0.04] rounded-xl flex items-center justify-center p-3 text-center">
                            <span className="text-xs text-slate-400 font-medium">
                                {creative.title || 'Sponsor Frame'}
                            </span>
                        </div>
                    )
                }
                return (
                    <iframe
                        src={iframeSrc}
                        title={creative.title || 'Sponsor Frame'}
                        className="w-full h-full border-0 rounded-[inherit] block"
                        sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms"
                        referrerPolicy="no-referrer"
                        allow="autoplay; encrypted-media; fullscreen"
                        onError={() => setHasError(true)}
                    />
                )
            }

            case 'custom_html':
            case 'html':
            case 'script': {
                const inlineHtml =
                    typeof creative.html_content === 'string' ? creative.html_content.trim() : ''
                if (!inlineHtml && !safeScriptUrl && safePFrameUrl) {
                    return (
                        <iframe
                            src={safePFrameUrl}
                            title={creative.title || 'Sponsored HTML'}
                            className="w-full h-full min-h-[60px] border-0 rounded-[inherit] pointer-events-auto block"
                            sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms"
                            referrerPolicy="no-referrer"
                            onError={() => setHasError(true)}
                        />
                    )
                }
                if (!inlineHtml && !safeScriptUrl) {
                    return null
                }
                const scriptTag = safeScriptUrl
                    ? `<script src="${encodeURI(safeScriptUrl)}" async></script>`
                    : ''
                return (
                    <iframe
                        srcDoc={`
                            <!DOCTYPE html>
                            <html>
                            <head>
                                <meta charset="utf-8">
                                <meta name="viewport" content="width=device-width,initial-scale=1">
                                <base target="_blank">
                                <style>
                                    html, body { margin: 0; padding: 0; width: 100%; height: 100%; overflow: hidden; background: transparent; font-family: sans-serif; display: flex; align-items: center; justify-content: center; }
                                    img, video, iframe { width: 100%; height: 100%; object-fit: ${resolvedObjectFit}; display: block; }
                                </style>
                            </head>
                            <body>
                                ${inlineHtml}
                                ${scriptTag}
                            </body>
                            </html>
                        `}
                        title={creative.title || 'Sponsored HTML'}
                        className="w-full h-full border-0 rounded-[inherit] pointer-events-auto block"
                        sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms"
                        referrerPolicy="no-referrer"
                        onError={() => setHasError(true)}
                    />
                )
            }

            case 'vast_xml':
            case 'vast': {
                if (vastLoading) {
                    return (
                        <div className="w-full h-full min-h-[60px] bg-slate-900/80 border border-amber-500/20 rounded-[inherit] flex items-center justify-center p-3 text-center">
                            <span className="text-xs text-amber-300 font-semibold animate-pulse">
                                Đang tải VAST stream...
                            </span>
                        </div>
                    )
                }
                if (vastResolved?.mediaFileUrl) {
                    const isVastHls = /\.m3u8(?:$|\?)/i.test(vastResolved.mediaFileUrl)
                    return (
                        <video
                            ref={videoRef}
                            src={isVastHls ? undefined : vastResolved.mediaFileUrl}
                            autoPlay={autoPlayVideo}
                            muted
                            loop
                            playsInline
                            preload="metadata"
                            onPlay={() => {
                                if (!vastImpressionFiredRef.current && vastResolved.impressionUrls.length > 0) {
                                    vastImpressionFiredRef.current = true
                                    fireVastTrackingUrls(vastResolved.impressionUrls)
                                }
                            }}
                            onLoadedData={() => setMediaLoaded(true)}
                            onError={() => setHasError(true)}
                            className={`w-full h-full ${objectFitClass} rounded-[inherit] pointer-events-none block`}
                        />
                    )
                }
                return (
                    <div className="w-full h-full min-h-[60px] bg-slate-900 border border-amber-500/30 rounded-xl flex items-center justify-center p-3 text-center">
                        <span className="text-xs text-amber-400 font-bold uppercase tracking-wider">
                            VAST Stream: {creative.title || 'Quảng Cáo'}
                        </span>
                    </div>
                )
            }

            case 'animated_image':
            case 'image':
            default:
                if (!mediaUrl) {
                    return (
                        <div className="w-full h-full min-h-[60px] bg-gradient-to-r from-[#181c2e] via-[#131726] to-[#1d1829] rounded-[inherit] flex items-center justify-center p-3 text-center">
                            <span className="text-xs text-white font-semibold truncate">
                                {creative.title || 'Quảng Cáo Tài Trợ'}
                            </span>
                        </div>
                    )
                }
                return (
                    <img
                        src={mediaUrl}
                        alt={creative.title || 'Quảng Cáo Tài Trợ'}
                        loading="lazy"
                        decoding="async"
                        referrerPolicy="no-referrer"
                        onLoad={() => setMediaLoaded(true)}
                        onError={() => setHasError(true)}
                        className={`w-full h-full ${objectFitClass} rounded-[inherit] block transition-opacity duration-300`}
                    />
                )
        }
    }

    const customClass = creative.custom_css_class || ''

    return (
        <div
            ref={containerRef}
            data-ad-id={adId}
            onClick={targetUrl ? handleClick : onClick}
            style={containerStyle}
            className={`creative-media-container relative group overflow-hidden ${
                targetUrl ? 'cursor-pointer' : ''
            } ${animationClass} ${customClass} ${className}`}
        >
            {/* Media Content */}
            {renderMediaContent()}

            {/* Sponsor Badge Label (native_card renders its own inline badge) */}
            {showBadge && rawMediaType !== 'native_card' && creative.badge_label && (
                <span className="absolute top-2 left-2 z-10 px-2 py-0.5 rounded bg-black/60 backdrop-blur-md text-[9px] font-bold uppercase tracking-wider text-amber-300 border border-white/10 shadow-sm pointer-events-none">
                    {creative.badge_label}
                </span>
            )}
        </div>
    )
}

export default CreativeMediaRenderer
