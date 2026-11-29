import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type Hls from 'hls.js'
import { Crown, ExternalLink, Forward, Volume2, VolumeX, X } from 'lucide-react'
import {
    AdItem,
    isSafeCreativeMediaType,
    parseAdSkipDelay,
    sanitizeSafeAdUrl,
    useAds,
} from 'contexts/AdContext'
import { useSiteConfig } from 'utils'
import { triggerButtonPopunder } from 'utils/popunderTrigger'
import {
    fireVastTrackingUrls,
    resolveVastCreative,
    VastResolvedCreative,
} from 'utils/vastParser'
import CreativeMediaRenderer, { getObjectFitClass } from 'components/shared/CreativeMediaRenderer'
import { isAppleWebKitBrowser, isIOSFamilyBrowser } from 'hooks/useCinemaPlayerEngine'

export type LinearAdKind = 'preroll' | 'midroll' | 'postroll'

export interface AdVideoOverlayProps {
    linearAd: AdItem | null
    linearKind: LinearAdKind | null
    overlayAd?: AdItem | null
    pauseAd?: AdItem | null
    isMainPlaying: boolean
    mainCurrentTime: number
    /**
     * Invoked synchronously on user Skip click (so Player.tsx can call
     * `cinemaControlRef.current?.playSync()` inside the iOS user gesture),
     * or when a broken creative errors out.
     */
    onSkip: (kind: LinearAdKind) => void
    /**
     * Invoked when pre-roll/linear ad is near end (e.g. 3-4s remaining)
     * so movie stream chunks can begin warming up without causing video decoder lockup.
     */
    onNearEnd?: (kind: LinearAdKind) => void
    onDismissOverlay?: (adId: string) => void
    onDismissPause?: (adId: string) => void
}

const RING_RADIUS = 10
const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS

const isVideoUrl = (url: string, mediaType?: string | null): boolean => {
    const type = String(mediaType || '').toLowerCase()
    if (type === 'video') return true
    return /\.(mp4|webm|ogg|mov|m4v|m3u8)(?:$|\?)/i.test(url)
}

const isHlsUrl = (url: string): boolean =>
    /\.m3u8(?:$|\?)/i.test(url) || url.toLowerCase().includes('.m3u8')

export function isPlayableLinearAd(ad?: AdItem | null): ad is AdItem {
    if (!ad || !ad._id || ad.is_active === false) return false
    if (!isSafeCreativeMediaType(ad.media_type)) return false
    const mType = String(ad.media_type || 'image').toLowerCase()
    if (mType === 'native_card') return Boolean(ad.title)
    if (mType === 'vast_xml' || mType === 'vast') {
        return Boolean(
            sanitizeSafeAdUrl(ad.vast_url || ad.media_url, {
                allowLocalMedia: true,
                allowRelativePath: true,
            })
        )
    }
    if (mType === 'html' || mType === 'custom_html' || mType === 'script') {
        return Boolean(
            (ad.html_content && ad.html_content.trim()) ||
                ad.p_frame_url ||
                sanitizeSafeAdUrl(ad.script_url || ad.media_url, { allowLocalMedia: true })
        )
    }
    if (mType === 'iframe' || mType === 'lottie') {
        return Boolean(
            ad.p_frame_url ||
                sanitizeSafeAdUrl(ad.media_url || ad.target_url, {
                    allowLocalMedia: true,
                    allowRelativePath: true,
                })
        )
    }
    return Boolean(sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true }))
}

const AdVideoOverlay: React.FC<AdVideoOverlayProps> = ({
    linearAd,
    linearKind,
    overlayAd = null,
    pauseAd = null,
    isMainPlaying,
    mainCurrentTime,
    onSkip,
    onNearEnd,
    onDismissOverlay,
    onDismissPause,
}) => {
    const { config: siteConfig } = useSiteConfig()
    const { getAdsForPosition, trackImpression, trackClick } = useAds()

    const onSkipRef = useRef(onSkip)
    onSkipRef.current = onSkip

    const onNearEndRef = useRef(onNearEnd)
    onNearEndRef.current = onNearEnd

    const trackImpressionRef = useRef(trackImpression)
    trackImpressionRef.current = trackImpression

    const adVideoRef = useRef<HTMLVideoElement | null>(null)
    const adHlsRef = useRef<Hls | null>(null)
    const errorSkipTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const vastImpressionFiredRef = useRef<boolean>(false)

    const [adMuted, setAdMuted] = useState<boolean>(false)
    const [linearMounted, setLinearMounted] = useState<boolean>(false)
    const [linearImageFailed, setLinearImageFailed] = useState<boolean>(false)
    const [adEnded, setAdEnded] = useState<boolean>(false)
    const [vastResolved, setVastResolved] = useState<VastResolvedCreative | null>(null)
    const [vastLoading, setVastLoading] = useState<boolean>(false)

    const adSessionKey = linearAd && linearKind ? `${linearKind}::${linearAd._id}` : ''
    const effectiveSkipDelay = linearAd ? parseAdSkipDelay(linearAd.skip_delay_seconds) : 0
    const [countdownState, setCountdownState] = useState<{
        key: string
        remaining: number
        initial: number
    }>({ key: '', remaining: 0, initial: 0 })

    const remainingSec =
        countdownState.key === adSessionKey ? countdownState.remaining : effectiveSkipDelay
    const initialSkipDelay =
        countdownState.key === adSessionKey ? countdownState.initial : effectiveSkipDelay
    const canSkip = adEnded || remainingSec <= 0

    const linearMediaType = String(linearAd?.media_type || 'image').trim().toLowerCase()
    const isVastLinear = linearMediaType === 'vast_xml' || linearMediaType === 'vast'
    const isRichEmbedLinear =
        linearMediaType === 'html' ||
        linearMediaType === 'custom_html' ||
        linearMediaType === 'script' ||
        linearMediaType === 'iframe' ||
        linearMediaType === 'lottie'

    const linearObjectFit = linearAd?.object_fit || 'fill'
    const linearObjectFitClass = getObjectFitClass(linearObjectFit)

    // Strict Zero-XSS creative sanitization
    const linearSafeMedia = useMemo(() => {
        if (!linearAd || !isSafeCreativeMediaType(linearAd.media_type)) return ''
        return sanitizeSafeAdUrl(linearAd.media_url, { allowLocalMedia: true })
    }, [linearAd])

    const linearVastTagUrl = useMemo(() => {
        if (!linearAd || !isVastLinear) return ''
        return sanitizeSafeAdUrl(linearAd.vast_url || linearAd.media_url, {
            allowLocalMedia: true,
            allowRelativePath: true,
        })
    }, [linearAd, isVastLinear])

    useEffect(() => {
        setLinearImageFailed(false)
        setAdEnded(false)
    }, [linearSafeMedia, adSessionKey])

    // Always start each ad session (preroll / midroll / postroll) with audio ON
    useEffect(() => {
        if (adSessionKey) {
            setAdMuted(false)
        }
    }, [adSessionKey])

    const linearSafeTarget = useMemo(() => {
        if (!linearAd) return ''
        const explicit = sanitizeSafeAdUrl(linearAd.target_url, {
            allowLocalMedia: true,
            allowRelativePath: true,
        })
        return explicit || vastResolved?.clickThroughUrl || ''
    }, [linearAd, vastResolved?.clickThroughUrl])

    const activeVideoSrc = useMemo(() => {
        if (isVastLinear) return vastResolved?.mediaFileUrl || ''
        if (linearSafeMedia && isVideoUrl(linearSafeMedia, linearAd?.media_type)) {
            return linearSafeMedia
        }
        return ''
    }, [isVastLinear, vastResolved?.mediaFileUrl, linearSafeMedia, linearAd?.media_type])

    const linearIsVideo = Boolean(activeVideoSrc)
    const linearIsHls = Boolean(linearIsVideo && isHlsUrl(activeVideoSrc))

    const overlaySafeMedia = useMemo(() => {
        if (!overlayAd || !isSafeCreativeMediaType(overlayAd.media_type)) return ''
        return sanitizeSafeAdUrl(overlayAd.media_url, { allowLocalMedia: true })
    }, [overlayAd])

    const overlaySafeTarget = useMemo(() => {
        if (!overlayAd) return ''
        return sanitizeSafeAdUrl(overlayAd.target_url, {
            allowLocalMedia: true,
            allowRelativePath: true,
        })
    }, [overlayAd])

    const pauseSafeMedia = useMemo(() => {
        if (!pauseAd || !isSafeCreativeMediaType(pauseAd.media_type)) return ''
        return sanitizeSafeAdUrl(pauseAd.media_url, { allowLocalMedia: true })
    }, [pauseAd])

    const pauseSafeTarget = useMemo(() => {
        if (!pauseAd) return ''
        return sanitizeSafeAdUrl(pauseAd.target_url, {
            allowLocalMedia: true,
            allowRelativePath: true,
        })
    }, [pauseAd])

    const teardownLinearMedia = useCallback(() => {
        if (errorSkipTimerRef.current) {
            clearTimeout(errorSkipTimerRef.current)
            errorSkipTimerRef.current = null
        }
        if (adHlsRef.current) {
            try {
                adHlsRef.current.destroy()
            } catch {
                // ignore
            }
            adHlsRef.current = null
        }
        const videoEl = adVideoRef.current
        if (videoEl) {
            try {
                videoEl.pause()
                videoEl.removeAttribute('src')
                videoEl.load()
            } catch {
                // ignore
            }
        }
    }, [])

    // Synchronously complete/skip linear ad (preserves iOS user gesture for main video playSync!)
    const triggerSkipSync = useCallback(() => {
        if (!linearKind) return
        onNearEndRef.current?.(linearKind)
        teardownLinearMedia()
        onSkipRef.current(linearKind)
    }, [linearKind, teardownLinearMedia])

    // Resolve VAST XML tag when linear ad is vast_xml / vast
    useEffect(() => {
        if (!linearAd || !linearKind || !isVastLinear) {
            setVastResolved(null)
            setVastLoading(false)
            return
        }
        if (!linearVastTagUrl) {
            setVastResolved(null)
            setVastLoading(false)
            onSkipRef.current(linearKind)
            return
        }

        const controller = new AbortController()
        let cancelled = false
        vastImpressionFiredRef.current = false
        setVastLoading(true)

        resolveVastCreative(linearVastTagUrl, controller.signal)
            .then((resolved) => {
                if (cancelled) return
                setVastLoading(false)
                if (resolved?.mediaFileUrl) {
                    setVastResolved(resolved)
                } else {
                    setVastResolved(null)
                    errorSkipTimerRef.current = setTimeout(() => {
                        errorSkipTimerRef.current = null
                        if (!cancelled) onSkipRef.current(linearKind)
                    }, 1200)
                }
            })
            .catch((err) => {
                if (cancelled || err?.name === 'AbortError') return
                setVastLoading(false)
                setVastResolved(null)
                errorSkipTimerRef.current = setTimeout(() => {
                    errorSkipTimerRef.current = null
                    if (!cancelled) onSkipRef.current(linearKind)
                }, 1200)
            })

        return () => {
            cancelled = true
            controller.abort()
        }
    }, [adSessionKey, linearAd, linearKind, isVastLinear, linearVastTagUrl])

    // Initialize linear ad session, skip timer & static/rich creative impression
    // Uses onSkipRef / trackImpressionRef so unstable parent callbacks NEVER reset countdown mid-ad!
    useEffect(() => {
        if (!linearAd || !linearKind || !adSessionKey) {
            setLinearMounted(false)
            return
        }

        if (!isPlayableLinearAd(linearAd)) {
            onSkipRef.current(linearKind)
            return
        }

        setCountdownState({
            key: adSessionKey,
            remaining: effectiveSkipDelay,
            initial: effectiveSkipDelay,
        })

        const raf =
            typeof window !== 'undefined'
                ? window.requestAnimationFrame(() => setLinearMounted(true))
                : 0

        // Track impression immediately for static image / native_card / rich HTML/iframe/lottie linear ads
        if (!linearIsVideo && !isVastLinear && linearAd._id) {
            trackImpressionRef.current(linearAd._id)
        }

        let countdownTimer: ReturnType<typeof setInterval> | null = null
        if (effectiveSkipDelay > 0) {
            countdownTimer = setInterval(() => {
                setCountdownState((prev) => {
                    if (prev.key !== adSessionKey) return prev
                    const nextRemaining = prev.remaining - 1
                    if (nextRemaining <= 4 && linearKind) {
                        onNearEndRef.current?.(linearKind)
                    }
                    if (prev.remaining <= 1) {
                        if (countdownTimer) {
                            clearInterval(countdownTimer)
                            countdownTimer = null
                        }
                        return { ...prev, remaining: 0 }
                    }
                    return { ...prev, remaining: nextRemaining }
                })
            }, 1000)
        }

        return () => {
            if (raf && typeof window !== 'undefined') {
                window.cancelAnimationFrame(raf)
            }
            if (countdownTimer) {
                clearInterval(countdownTimer)
            }
        }
    }, [adSessionKey, effectiveSkipDelay, linearAd, linearKind, linearIsVideo, isVastLinear])

    // Attach video / HLS playback for linear video / VAST ads
    useEffect(() => {
        if (!linearAd || !linearKind || !linearIsVideo || !activeVideoSrc) return
        const videoEl = adVideoRef.current
        if (!videoEl) return

        let cancelled = false
        let unlockCleanup: (() => void) | null = null

        const attachGestureUnmute = () => {
            if (cancelled || unlockCleanup) return
            const handleUnlock = (ev: Event) => {
                if (unlockCleanup) {
                    unlockCleanup()
                    unlockCleanup = null
                }
                if (cancelled) return
                const target = ev.target as Element | null
                if (
                    target &&
                    typeof target.closest === 'function' &&
                    target.closest('[data-ad-mute-toggle="true"]')
                ) {
                    return
                }
                try {
                    videoEl.muted = false
                    videoEl.volume = 1
                } catch {
                    // ignore
                }
                setAdMuted(false)
            }
            document.addEventListener('pointerdown', handleUnlock, { capture: true, once: true })
            document.addEventListener('keydown', handleUnlock, { capture: true, once: true })
            unlockCleanup = () => {
                document.removeEventListener('pointerdown', handleUnlock, { capture: true } as any)
                document.removeEventListener('keydown', handleUnlock, { capture: true } as any)
            }
        }

        const attemptUnmutedPlay = () => {
            if (cancelled) return
            try {
                videoEl.muted = false
                videoEl.volume = 1
            } catch {
                // ignore
            }
            const playPromise = videoEl.play()
            if (playPromise && typeof playPromise.catch === 'function') {
                playPromise.catch((err: any) => {
                    if (cancelled) return
                    const errName = String(err?.name || '')
                    const errMsg = String(err?.message || '')
                    if (
                        errName === 'NotAllowedError' ||
                        /not\s*allowed|user\s*gesture|interact/i.test(errMsg)
                    ) {
                        try {
                            videoEl.muted = true
                            setAdMuted(true)
                            videoEl.play().catch(() => {})
                        } catch {
                            // ignore
                        }
                        attachGestureUnmute()
                    }
                })
            }
        }

        const scheduleErrorRecoverySkip = (delayMs = 1800) => {
            if (cancelled || errorSkipTimerRef.current) return
            errorSkipTimerRef.current = setTimeout(() => {
                errorSkipTimerRef.current = null
                if (!cancelled) {
                    onSkipRef.current(linearKind)
                }
            }, delayMs)
        }

        const isApple = isIOSFamilyBrowser() || isAppleWebKitBrowser()
        const supportsNativeHls =
            typeof videoEl.canPlayType === 'function' &&
            (videoEl.canPlayType('application/vnd.apple.mpegurl') !== '' ||
                videoEl.canPlayType('application/x-mpegURL') !== '')

        if (linearIsHls && !(isApple && supportsNativeHls)) {
            ;(async () => {
                try {
                    const mod = await import('hls.js')
                    if (cancelled) return
                    const HlsCtor = mod.default
                    if (HlsCtor && HlsCtor.isSupported()) {
                        const hls = new HlsCtor({
                            enableWorker: typeof Worker !== 'undefined',
                        })
                        adHlsRef.current = hls
                        hls.loadSource(activeVideoSrc)
                        hls.attachMedia(videoEl)
                        hls.on(HlsCtor.Events.MANIFEST_PARSED, () => {
                            if (!cancelled) {
                                attemptUnmutedPlay()
                            }
                        })
                        hls.on(HlsCtor.Events.ERROR, (_ev, data) => {
                            if (data?.fatal && !cancelled) {
                                scheduleErrorRecoverySkip(1800)
                            }
                        })
                    } else if (supportsNativeHls) {
                        videoEl.src = activeVideoSrc
                        attemptUnmutedPlay()
                    } else {
                        scheduleErrorRecoverySkip(1200)
                    }
                } catch {
                    scheduleErrorRecoverySkip(1200)
                }
            })()
        } else {
            videoEl.src = activeVideoSrc
            attemptUnmutedPlay()
        }

        return () => {
            cancelled = true
            if (unlockCleanup) {
                unlockCleanup()
                unlockCleanup = null
            }
            teardownLinearMedia()
        }
    }, [adSessionKey, linearAd, linearKind, linearIsVideo, linearIsHls, activeVideoSrc, teardownLinearMedia])

    // Sync mute state & full volume cleanly onto ad video element
    useEffect(() => {
        if (adVideoRef.current) {
            adVideoRef.current.muted = adMuted
            adVideoRef.current.volume = 1
        }
    }, [adMuted, adSessionKey, activeVideoSrc, vastLoading])

    const isLinearActive = Boolean(linearAd && linearKind)
    const showOverlayAd = Boolean(
        !isLinearActive &&
            overlayAd &&
            isSafeCreativeMediaType(overlayAd.media_type) &&
            (overlaySafeMedia || overlayAd.title)
    )
    const showPauseAd = Boolean(
        !isLinearActive &&
            !isMainPlaying &&
            mainCurrentTime > 2 &&
            pauseAd &&
            isSafeCreativeMediaType(pauseAd.media_type) &&
            (pauseSafeMedia || pauseAd.title)
    )

    // Real impression tracking when Overlay Ad actually becomes visible
    useEffect(() => {
        if (showOverlayAd && overlayAd?._id) {
            trackImpressionRef.current(overlayAd._id)
        }
    }, [showOverlayAd, overlayAd?._id])

    // Real impression tracking when Pause Ad actually becomes visible
    useEffect(() => {
        if (showPauseAd && pauseAd?._id) {
            trackImpressionRef.current(pauseAd._id)
        }
    }, [showPauseAd, pauseAd?._id])

    const handleLinearMediaClick = useCallback(() => {
        if (!linearAd) return
        trackClick(linearAd._id)
        if (vastResolved?.clickTrackingUrls?.length) {
            fireVastTrackingUrls(vastResolved.clickTrackingUrls)
        }
        if (linearSafeTarget) {
            window.open(linearSafeTarget, '_blank', 'noopener,noreferrer')
        }
    }, [linearAd, linearSafeTarget, trackClick, vastResolved?.clickTrackingUrls])

    const handleVideoEnded = useCallback(
        (e: React.SyntheticEvent<HTMLVideoElement>) => {
            // CRITICAL: Do NOT call triggerSkipSync() or start the movie automatically!
            // Pause video on last frame, keep overlay visible and require explicit click on "Bỏ qua quảng cáo".
            try {
                const videoEl = adVideoRef.current || e.currentTarget
                if (videoEl) {
                    videoEl.pause()
                }
            } catch {
                // ignore
            }
            if (linearKind) {
                onNearEndRef.current?.(linearKind)
            }
            setAdEnded(true)
            setCountdownState((prev) =>
                prev.key === adSessionKey
                    ? { ...prev, remaining: 0 }
                    : { key: adSessionKey, remaining: 0, initial: effectiveSkipDelay }
            )
        },
        [adSessionKey, effectiveSkipDelay, linearKind]
    )

    const ringProgress =
        initialSkipDelay > 0 ? Math.min(1, Math.max(0, remainingSec / initialSkipDelay)) : 0
    const ringDashOffset = RING_CIRCUMFERENCE * (1 - ringProgress)

    const linearModeLabel =
        linearAd?.badge_label?.trim() ||
        (linearKind === 'midroll'
            ? 'Quảng cáo giữa phim'
            : linearKind === 'postroll'
            ? 'Quảng cáo sau phim'
            : 'Quảng cáo tài trợ')

    return (
        <>
            {/* 1. NON-LINEAR BOTTOM OVERLAY AD (INSIDE FULLSCREEN STAGE) */}
            {showOverlayAd && overlayAd && (
                <div
                    data-no-popunder="true"
                    className="pointer-events-auto absolute bottom-14 sm:bottom-20 left-1/2 -translate-x-1/2 z-30 max-w-sm w-[88%] transition-[transform,opacity] duration-200 ease-out motion-reduce:transition-none"
                >
                    <div className="relative rounded-xl bg-black/90 border border-white/[0.14] px-2.5 py-2 shadow-2xl flex items-center gap-2.5">
                        {overlaySafeTarget ? (
                            <a
                                href={overlaySafeTarget}
                                target="_blank"
                                rel="noopener noreferrer sponsored"
                                onClick={() => trackClick(overlayAd._id)}
                                className="flex-1 min-w-0 flex items-center gap-2.5 group"
                            >
                                {overlaySafeMedia && (
                                    <img
                                        src={overlaySafeMedia}
                                        alt={overlayAd.title}
                                        referrerPolicy="no-referrer"
                                        className="w-14 h-9 object-cover rounded-lg shrink-0 bg-black"
                                    />
                                )}
                                <div className="min-w-0 flex-1">
                                    <span className="block text-[9px] font-semibold uppercase tracking-wider text-amber-300">
                                        {overlayAd.badge_label || 'Tài trợ'}
                                    </span>
                                    <span className="text-xs font-medium text-white group-hover:text-[#ff9a3c] line-clamp-1 transition-colors">
                                        {overlayAd.title}
                                    </span>
                                </div>
                            </a>
                        ) : (
                            <div className="flex-1 min-w-0 flex items-center gap-2.5">
                                {overlaySafeMedia && (
                                    <img
                                        src={overlaySafeMedia}
                                        alt={overlayAd.title}
                                        referrerPolicy="no-referrer"
                                        className="w-14 h-9 object-cover rounded-lg shrink-0 bg-black"
                                    />
                                )}
                                <div className="min-w-0 flex-1">
                                    <span className="block text-[9px] font-semibold uppercase tracking-wider text-amber-300">
                                        {overlayAd.badge_label || 'Tài trợ'}
                                    </span>
                                    <span className="text-xs font-medium text-white line-clamp-1">
                                        {overlayAd.title}
                                    </span>
                                </div>
                            </div>
                        )}

                        <button
                            type="button"
                            data-no-popunder="true"
                            onClick={(e) => {
                                e.stopPropagation()
                                onDismissOverlay?.(overlayAd._id)
                            }}
                            aria-label="Đóng quảng cáo"
                            className="w-8 h-8 min-w-[32px] min-h-[32px] rounded-lg bg-white/[0.08] hover:bg-white/[0.16] text-slate-300 hover:text-white flex items-center justify-center transition-colors cursor-pointer shrink-0"
                        >
                            <X className="w-3.5 h-3.5" />
                        </button>
                    </div>
                </div>
            )}

            {/* 2. PAUSE AD CARD (INSIDE FULLSCREEN STAGE WHEN PAUSED > 2s) */}
            {showPauseAd && pauseAd && (
                <div
                    data-no-popunder="true"
                    className="pointer-events-auto absolute top-14 sm:top-16 left-3 sm:left-4 z-30 w-[230px] sm:w-[270px] max-w-[calc(100%-24px)] rounded-2xl bg-[#0e1017]/95 border border-white/[0.14] p-2.5 sm:p-3 shadow-2xl transition-[transform,opacity] duration-200 ease-out motion-reduce:transition-none"
                >
                    <div className="flex items-center justify-between gap-2 mb-2">
                        <span className="px-2 py-0.5 rounded bg-white/[0.08] text-[10px] font-semibold uppercase tracking-wider text-amber-300">
                            {pauseAd.badge_label || 'Tài trợ'}
                        </span>
                        <button
                            type="button"
                            data-no-popunder="true"
                            onClick={(e) => {
                                e.stopPropagation()
                                onDismissPause?.(pauseAd._id)
                            }}
                            aria-label="Đóng quảng cáo"
                            className="w-8 h-8 min-w-[32px] min-h-[32px] rounded-lg bg-white/[0.06] hover:bg-white/[0.15] text-slate-300 hover:text-white flex items-center justify-center transition-colors cursor-pointer"
                        >
                            <X className="w-3.5 h-3.5" />
                        </button>
                    </div>

                    {pauseSafeTarget ? (
                        <a
                            href={pauseSafeTarget}
                            target="_blank"
                            rel="noopener noreferrer sponsored"
                            onClick={() => trackClick(pauseAd._id)}
                            className="block space-y-2 group"
                        >
                            {pauseSafeMedia && (
                                <img
                                    src={pauseSafeMedia}
                                    alt={pauseAd.title}
                                    referrerPolicy="no-referrer"
                                    className="w-full h-24 sm:h-28 object-cover rounded-xl bg-black"
                                />
                            )}
                            <p className="text-xs font-semibold text-white group-hover:text-[#ff9a3c] line-clamp-2 transition-colors">
                                {pauseAd.title}
                            </p>
                            <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#ff9a3c]">
                                <span>{pauseAd.cta_text || 'Xem thêm'}</span>
                                <ExternalLink className="w-3 h-3" />
                            </span>
                        </a>
                    ) : (
                        <div className="space-y-2">
                            {pauseSafeMedia && (
                                <img
                                    src={pauseSafeMedia}
                                    alt={pauseAd.title}
                                    referrerPolicy="no-referrer"
                                    className="w-full h-24 sm:h-28 object-cover rounded-xl bg-black"
                                />
                            )}
                            <p className="text-xs font-semibold text-white line-clamp-2">
                                {pauseAd.title}
                            </p>
                        </div>
                    )}
                </div>
            )}

            {/* 3. FULLSCREEN-SAFE LINEAR AD LAYER (PRE-ROLL / MID-ROLL / POST-ROLL) */}
            {isLinearActive && linearAd && linearKind && (
                <div
                    data-no-popunder="true"
                    className={`pointer-events-auto absolute inset-0 z-50 bg-black flex flex-col justify-between transition-opacity duration-200 ease-out motion-reduce:transition-none ${
                        linearMounted ? 'opacity-100' : 'opacity-0'
                    }`}
                >
                    {/* Creative Stage (Video MP4/WebM/HLS, VAST XML, HTML/Script/Iframe/Lottie, Image or Native Card) */}
                    {isVastLinear && vastLoading ? (
                        <div className="w-full h-full flex items-center justify-center bg-[#090b12]">
                            <span className="text-xs sm:text-sm font-semibold text-amber-300 animate-pulse">
                                Đang tải quảng cáo tài trợ...
                            </span>
                        </div>
                    ) : linearIsVideo ? (
                        <video
                            ref={adVideoRef}
                            src={linearIsHls ? undefined : activeVideoSrc}
                            autoPlay
                            muted={adMuted}
                            playsInline
                            {...({
                                'webkit-playsinline': 'true',
                                'x5-playsinline': 'true',
                            } as any)}
                            onPlay={() => {
                                if (linearAd._id) trackImpressionRef.current(linearAd._id)
                                if (
                                    isVastLinear &&
                                    !vastImpressionFiredRef.current &&
                                    vastResolved?.impressionUrls?.length
                                ) {
                                    vastImpressionFiredRef.current = true
                                    fireVastTrackingUrls(vastResolved.impressionUrls)
                                }
                            }}
                            onPlaying={() => {
                                if (linearAd._id) trackImpressionRef.current(linearAd._id)
                            }}
                            onTimeUpdate={() => {
                                const v = adVideoRef.current
                                if (v && v.duration > 0 && v.duration - v.currentTime <= 4 && linearKind) {
                                    onNearEndRef.current?.(linearKind)
                                }
                            }}
                            onEnded={handleVideoEnded}
                            onError={() => {
                                if (errorSkipTimerRef.current) {
                                    clearTimeout(errorSkipTimerRef.current)
                                }
                                errorSkipTimerRef.current = setTimeout(() => {
                                    errorSkipTimerRef.current = null
                                    onSkipRef.current(linearKind)
                                }, 1800)
                            }}
                            onClick={adEnded ? triggerSkipSync : handleLinearMediaClick}
                            className={`w-full h-full ${linearObjectFitClass} bg-black ${
                                adEnded || linearSafeTarget ? 'cursor-pointer' : 'cursor-default'
                            }`}
                        />
                    ) : isRichEmbedLinear ? (
                        <div className="w-full h-full relative overflow-hidden">
                            <CreativeMediaRenderer
                                creative={{
                                    ...linearAd,
                                    ad_id: linearAd._id,
                                    object_fit: linearObjectFit,
                                }}
                                showBadge={false}
                                disableImpressionTracking={true}
                                disableClickTracking={true}
                                className="w-full h-full"
                            />
                        </div>
                    ) : linearSafeMedia && !linearImageFailed ? (
                        <div
                            onClick={handleLinearMediaClick}
                            className={`w-full h-full flex items-center justify-center overflow-hidden ${
                                linearObjectFit === 'contain' ? 'p-4 bg-black' : ''
                            } ${linearSafeTarget ? 'cursor-pointer' : 'cursor-default'}`}
                        >
                            <img
                                src={linearSafeMedia}
                                alt={linearAd.title}
                                referrerPolicy="no-referrer"
                                onError={() => {
                                    setLinearImageFailed(true)
                                }}
                                className={
                                    linearObjectFit === 'contain'
                                        ? 'max-w-full max-h-full object-contain rounded-xl'
                                        : `w-full h-full ${linearObjectFitClass}`
                                }
                            />
                        </div>
                    ) : (
                        <div className="w-full h-full flex flex-col items-center justify-center p-6 text-center bg-[#0e1017]">
                            <span className="px-2.5 py-1 rounded-md bg-white/[0.08] text-xs font-semibold text-amber-300 mb-3">
                                {linearModeLabel}
                            </span>
                            <h3 className="text-base sm:text-xl font-bold text-white max-w-md mb-4">
                                {linearAd.title}
                            </h3>
                            {linearSafeTarget && (
                                <a
                                    href={linearSafeTarget}
                                    target="_blank"
                                    rel="noopener noreferrer sponsored"
                                    onClick={() => trackClick(linearAd._id)}
                                    className="inline-flex items-center gap-1.5 px-5 py-2.5 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff8533] text-white text-xs sm:text-sm font-bold shadow-lg"
                                >
                                    <span>{linearAd.cta_text || 'Tìm hiểu thêm'}</span>
                                    <ExternalLink className="w-4 h-4" />
                                </a>
                            )}
                        </div>
                    )}

                    {/* Central interactive prompt when video ad freezes on completion */}
                    {adEnded && (
                        <div
                            data-no-popunder="true"
                            onClick={(e) => {
                                e.stopPropagation()
                                triggerButtonPopunder('preroll_skip', {
                                    siteConfig,
                                    getAdsForPosition,
                                    trackImpression,
                                    trackClick,
                                })
                                triggerSkipSync()
                            }}
                            className="absolute inset-0 z-30 flex flex-col items-center justify-center bg-black/45 backdrop-blur-[2px] cursor-pointer group"
                        >
                            <button
                                type="button"
                                className="px-6 py-3.5 rounded-2xl bg-gradient-to-r from-amber-500 via-orange-500 to-[#ff5e1a] hover:brightness-110 text-white font-black text-sm sm:text-base flex items-center gap-2.5 shadow-[0_10px_35px_rgba(255,94,26,0.65)] group-hover:scale-105 transition-transform duration-200 animate-pulse cursor-pointer"
                            >
                                <Forward className="w-5 h-5 shrink-0" />
                                <span>Bỏ qua để xem phim →</span>
                            </button>
                            <p className="text-amber-200 text-xs mt-2.5 font-semibold bg-black/75 px-3.5 py-1.5 rounded-full border border-amber-500/30">
                                Quảng cáo đã phát xong. Nhấp vào đây để xem phim!
                            </p>
                        </div>
                    )}

                    {/* Top Controls Bar: Sponsor Badge + Audio Toggle (left) & Skip / Countdown Ring (right) */}
                    <div className="absolute top-2.5 sm:top-4 left-2.5 sm:left-4 right-2.5 sm:right-4 flex items-center justify-between gap-2 pointer-events-none z-20">
                        <div className="flex items-center gap-2 pointer-events-auto min-w-0">
                            <div className="px-2.5 sm:px-3 py-1.5 rounded-full bg-black/85 border border-white/[0.15] text-[11px] sm:text-xs font-semibold text-[#ff9a3c] flex items-center gap-1.5 max-w-[180px] sm:max-w-xs truncate">
                                <Crown className="w-3.5 h-3.5 shrink-0" />
                                <span className="truncate">{linearModeLabel}</span>
                            </div>

                            {linearIsVideo && (
                                <button
                                    type="button"
                                    data-no-popunder="true"
                                    data-ad-mute-toggle="true"
                                    onClick={(e) => {
                                        e.stopPropagation()
                                        setAdMuted((m) => !m)
                                    }}
                                    aria-label={adMuted ? 'Bật âm quảng cáo' : 'Tắt âm quảng cáo'}
                                    className="w-9 h-9 min-w-[36px] min-h-[36px] rounded-full bg-black/85 hover:bg-[#1a1d2a] border border-white/[0.15] text-white flex items-center justify-center transition-colors cursor-pointer shrink-0"
                                >
                                    {adMuted ? (
                                        <VolumeX className="w-4 h-4 text-[#ff5e1a]" />
                                    ) : (
                                        <Volume2 className="w-4 h-4 text-emerald-400" />
                                    )}
                                </button>
                            )}
                        </div>

                        <div className="pointer-events-auto shrink-0 flex flex-col items-end gap-1.5">
                            {canSkip ? (
                                <button
                                    type="button"
                                    data-no-popunder="true"
                                    onClick={(e) => {
                                        e.stopPropagation()
                                        triggerButtonPopunder('preroll_skip', {
                                            siteConfig,
                                            getAdsForPosition,
                                            trackImpression,
                                            trackClick,
                                        })
                                        triggerSkipSync()
                                    }}
                                    className={`px-4 sm:px-5 py-2.5 rounded-full text-white font-black text-xs sm:text-sm flex items-center gap-2 shadow-xl transition-all duration-200 cursor-pointer ${
                                        adEnded
                                            ? 'ring-4 ring-amber-400 bg-gradient-to-r from-amber-500 via-orange-500 to-[#ff5e1a] hover:brightness-110 active:scale-95 animate-pulse shadow-[0_0_30px_rgba(255,154,60,0.85)] scale-105'
                                            : 'bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] hover:brightness-110 active:scale-95 shadow-[0_8px_24px_rgba(255,94,26,0.45)]'
                                    }`}
                                >
                                    <span>{adEnded ? 'Bỏ qua để xem phim →' : 'Bỏ qua quảng cáo'}</span>
                                    <Forward className="w-4 h-4 shrink-0" />
                                </button>
                            ) : (
                                <div className="pl-2 pr-3 sm:pr-3.5 py-1.5 rounded-full bg-black/90 border border-white/[0.16] text-[11px] sm:text-xs font-medium text-white/90 flex items-center gap-2">
                                    <svg
                                        width="24"
                                        height="24"
                                        viewBox="0 0 24 24"
                                        className="-rotate-90 shrink-0"
                                        aria-hidden="true"
                                    >
                                        <circle
                                            cx="12"
                                            cy="12"
                                            r={RING_RADIUS}
                                            fill="none"
                                            stroke="rgba(255,255,255,0.18)"
                                            strokeWidth="2.2"
                                        />
                                        <circle
                                            cx="12"
                                            cy="12"
                                            r={RING_RADIUS}
                                            fill="none"
                                            stroke="#ff7a29"
                                            strokeWidth="2.2"
                                            strokeLinecap="round"
                                            strokeDasharray={RING_CIRCUMFERENCE}
                                            strokeDashoffset={ringDashOffset}
                                            className="transition-[stroke-dashoffset] duration-1000 linear motion-reduce:transition-none"
                                        />
                                    </svg>
                                    <span className="tabular-nums whitespace-nowrap">
                                        Bỏ qua sau {remainingSec}s
                                    </span>
                                </div>
                            )}
                            {adEnded && (
                                <div className="px-3.5 py-1.5 rounded-full bg-black/90 border border-amber-400 text-[11px] sm:text-xs font-bold text-amber-200 shadow-2xl whitespace-nowrap animate-pulse flex items-center gap-1.5">
                                    <span className="w-2 h-2 rounded-full bg-amber-400 animate-ping" />
                                    <span>Quảng cáo đã kết thúc — Bấm &quot;Bỏ qua để xem phim →&quot; để bắt đầu xem phim</span>
                                </div>
                            )}
                        </div>
                    </div>

                    {/* Bottom CTA Pill (only when safe https:// target_url exists) */}
                    {linearSafeTarget && (
                        <div className="absolute bottom-3 sm:bottom-5 left-3 sm:left-5 pointer-events-auto z-20">
                            <a
                                href={linearSafeTarget}
                                target="_blank"
                                rel="noopener noreferrer sponsored"
                                onClick={(e) => {
                                    e.stopPropagation()
                                    trackClick(linearAd._id)
                                    if (vastResolved?.clickTrackingUrls?.length) {
                                        fireVastTrackingUrls(vastResolved.clickTrackingUrls)
                                    }
                                }}
                                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-full bg-black/90 hover:bg-[#1a1d2a] border border-white/[0.18] text-xs font-semibold text-white transition-colors shadow-xl"
                            >
                                <span className="max-w-[180px] sm:max-w-[260px] truncate">
                                    {linearAd.cta_text || linearAd.title || 'Tìm hiểu thêm'}
                                </span>
                                <ExternalLink className="w-3.5 h-3.5 text-[#ff9a3c] shrink-0" />
                            </a>
                        </div>
                    )}
                </div>
            )}
        </>
    )
}

export default AdVideoOverlay
