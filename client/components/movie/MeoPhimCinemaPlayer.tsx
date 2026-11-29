import React from 'react'
import dynamic from 'next/dynamic'
import { useRouter } from 'next/router'
import {
    AlertTriangle,
    Film,
    Loader2,
    Lock,
    Pause,
    Play,
    RefreshCw,
    RotateCcw,
    RotateCw,
    SkipForward,
    VolumeX,
} from 'lucide-react'
import { sanitizeHttpUrl } from 'utils'
import { useSiteConfig } from 'utils/SiteConfigContext'
import { DEVTOOLS_LOCKDOWN_EVENT, DEVTOOLS_UNLOCK_EVENT } from 'utils/antiDevtoolsCore'
import { triggerButtonPopunder, PopunderTriggerKey } from 'utils/popunderTrigger'
import { useAds } from 'contexts/AdContext'
import {
    useCinemaPlayerEngine,
    formatCinemaTime,
} from 'hooks/useCinemaPlayerEngine'
import type {
    CinemaAudioGroup,
    CinemaControlsProps,
    CinemaPlayerHandle,
    CinemaServerOption,
    CinemaSubtitleTrack,
    QualityOption,
} from 'hooks/useCinemaPlayerEngine'

export type {
    CinemaAudioGroup,
    CinemaControlsProps,
    CinemaPlayerHandle,
    CinemaServerOption,
    CinemaSubtitleTrack,
    QualityOption,
}
export { formatCinemaTime }

const CinemaControls = dynamic(() => import('./CinemaControls'), {
    ssr: false,
})

export interface MeoPhimCinemaPlayerProps {
    servers?: CinemaServerOption[]
    activeServerId?: string
    failedServerIds?: string[]
    onServerChange?: (serverId: string, currentTime: number, isAutoFailover?: boolean) => void
    onServerFailed?: (serverId: string) => void
    onResetFailedServers?: () => void
    src?: string
    movieTitle?: string
    episodeLabel?: string
    movieId?: string
    movieSlug?: string
    episodeId?: string
    episodeSlug?: string
    episodeSeason?: number
    episodeNumber?: number
    audioType?: string
    subtitles?: CinemaSubtitleTrack[]
    poster?: string
    initialSeekTime?: number
    autoPlay?: boolean
    paused?: boolean
    theaterMode?: boolean
    onToggleTheaterMode?: () => void
    hasNextEpisode?: boolean
    onNextEpisode?: () => void
    outroStart?: number
    onTimeUpdate?: (currentTime: number, duration: number) => void
    onPlayStateChange?: (isPlaying: boolean) => void
    onBufferingChange?: (isBuffering: boolean) => void
    onEnded?: () => void
    onAllServersFailed?: (lastTime: number) => void
    className?: string
    streamStatus?: string
    stream_status?: string
    movieTrailerUrl?: string
    trailerUrl?: string
    onOpenTrailer?: () => void
    /** Optional ad/monetization overlay rendered INSIDE the fullscreen containerRef */
    adOverlaySlot?: React.ReactNode
    /** Optional imperative control handle (works cleanly through next/dynamic) */
    controlRef?: React.MutableRefObject<CinemaPlayerHandle | null>
    /** True when a pre-roll ad is active, deferring main movie stream loading */
    isPrerollActive?: boolean
    /** When true (Watch Together viewer), lock play/pause & timeline scrubbing to host */
    isViewerLocked?: boolean
}

const MeoPhimCinemaPlayer: React.FC<MeoPhimCinemaPlayerProps> = ({
    servers = [],
    activeServerId,
    failedServerIds,
    onServerChange,
    onServerFailed,
    onResetFailedServers,
    src,
    movieTitle = 'MeoPhim Cinema',
    episodeLabel,
    movieId = 'default',
    movieSlug,
    episodeId,
    episodeSlug,
    episodeSeason = 1,
    episodeNumber = 1,
    audioType = '',
    subtitles = [],
    poster,
    initialSeekTime = 0,
    autoPlay = true,
    paused: externalPaused = false,
    theaterMode = false,
    onToggleTheaterMode,
    hasNextEpisode = false,
    onNextEpisode,
    outroStart,
    onTimeUpdate,
    onPlayStateChange,
    onBufferingChange,
    onEnded,
    onAllServersFailed,
    className = '',
    streamStatus,
    stream_status,
    movieTrailerUrl,
    trailerUrl,
    onOpenTrailer,
    adOverlaySlot,
    controlRef,
    isPrerollActive = false,
    isViewerLocked = false,
}) => {
    const router = useRouter()
    const { config: siteConfig } = useSiteConfig()
    const { getAdsForPosition, adsEnabled, isVip, trackImpression, trackClick } = useAds()
    const resolvedStreamStatus = streamStatus || stream_status || ''
    const resolvedTrailerUrl = trailerUrl || movieTrailerUrl || ''
    const isTrailerOnly = resolvedStreamStatus === 'TRAILER_ONLY'

    const firePopunder = React.useCallback(
        (triggerKey: PopunderTriggerKey) => {
            triggerButtonPopunder({
                triggerKey,
                siteConfig,
                getAdsForPosition,
                adsEnabled,
                isVip,
                pathname: router?.pathname,
                trackImpression,
                trackClick,
            })
        },
        [siteConfig, getAdsForPosition, adsEnabled, isVip, router?.pathname, trackImpression, trackClick]
    )

    const engine = useCinemaPlayerEngine({
        servers,
        activeServerId,
        failedServerIds,
        onServerChange,
        onServerFailed,
        onResetFailedServers,
        src,
        movieId,
        movieSlug,
        episodeId,
        episodeSlug,
        episodeSeason,
        episodeNumber,
        audioType,
        subtitles,
        initialSeekTime,
        autoPlay,
        externalPaused,
        onPlayStateChange,
        onBufferingChange,
        onAllServersFailed,
        isTrailerOnly,
        resolvedTrailerUrl,
        controlRef,
        isPrerollActive,
        isViewerLocked,
    })

    const devtoolsLockStateRef = React.useRef<{ wasPlaying: boolean; wasMuted: boolean } | null>(null)

    // Cleanly pause/mute active <video> on Anti-DevTools lockdown and resume/unmute on unlock
    React.useEffect(() => {
        if (typeof window === 'undefined') return
        const handleLockdown = () => {
            try {
                engine.clearWatchdogRef.current?.()
            } catch {
                // ignore
            }
            const video = engine.videoRef.current
            if (video) {
                if (!devtoolsLockStateRef.current) {
                    devtoolsLockStateRef.current = {
                        wasPlaying: !video.paused && !video.ended,
                        wasMuted: Boolean(video.muted),
                    }
                }
                try {
                    video.pause()
                    video.muted = true
                } catch {
                    // ignore
                }
            }
        }
        const handleUnlock = () => {
            const video = engine.videoRef.current
            const prev = devtoolsLockStateRef.current
            devtoolsLockStateRef.current = null
            if (!video || !prev) return
            try {
                video.muted = prev.wasMuted
                if (
                    prev.wasPlaying &&
                    !engine.userPausedRef.current &&
                    !engine.externalPausedRef.current
                ) {
                    video.play().catch(() => {})
                }
            } catch {
                // ignore
            }
        }
        window.addEventListener(DEVTOOLS_LOCKDOWN_EVENT, handleLockdown)
        window.addEventListener(DEVTOOLS_UNLOCK_EVENT, handleUnlock)
        return () => {
            window.removeEventListener(DEVTOOLS_LOCKDOWN_EVENT, handleLockdown)
            window.removeEventListener(DEVTOOLS_UNLOCK_EVENT, handleUnlock)
        }
    }, [engine.clearWatchdogRef, engine.videoRef, engine.userPausedRef, engine.externalPausedRef])

    const isSameOriginOrProxyStream = React.useMemo(() => {
        const target = (engine.activePlaybackTarget || '').trim()
        if (!target) return true
        if (
            target.startsWith('/') ||
            target.startsWith('blob:') ||
            target.includes('/px/hls/') ||
            target.includes('/api/v1/stream/') ||
            target.includes('/api/streams/') ||
            target.includes('/api/clean-m3u8')
        ) {
            return true
        }
        if (typeof window !== 'undefined') {
            try {
                const parsed = new URL(target, window.location.origin)
                if (parsed.origin === window.location.origin) return true
            } catch {
                // ignore
            }
        }
        return false
    }, [engine.activePlaybackTarget])

    const displayTime = engine.isScrubbing ? engine.scrubTime : engine.currentTime
    const progressPct =
        engine.duration > 0
            ? Math.min(100, Math.max(0, (displayTime / engine.duration) * 100))
            : 0
    const bufferedPct =
        engine.duration > 0
            ? Math.min(100, Math.max(0, (engine.bufferedEnd / engine.duration) * 100))
            : 0
    const tooltipPct = Math.min(
        95,
        Math.max(5, engine.isScrubbing ? progressPct : engine.hoverPercent)
    )

    const controlsVisible = engine.showControls || !engine.isPlaying || engine.showSettings

    const showSkipOutro =
        hasNextEpisode &&
        Boolean(onNextEpisode) &&
        typeof outroStart === 'number' &&
        outroStart > 0 &&
        engine.currentTime >= outroStart

    const pointerStartRef = React.useRef<{ x: number; y: number; time: number }>({
        x: 0,
        y: 0,
        time: 0,
    })
    const lastPointerTapRef = React.useRef<{ time: number; x: number }>({ time: 0, x: 0 })
    const pointerTapTimerRef = React.useRef<NodeJS.Timeout | null>(null)

    const handleStagePointerDown = React.useCallback(
        (e: React.PointerEvent<HTMLDivElement>) => {
            if (engine.isEmbedActive || isViewerLocked) return
            pointerStartRef.current = {
                x: e.clientX,
                y: e.clientY,
                time: Date.now(),
            }
        },
        [engine.isEmbedActive, isViewerLocked]
    )

    const handleStagePointerUp = React.useCallback(
        (e: React.PointerEvent<HTMLDivElement>) => {
            if (engine.isEmbedActive) return
            if (isViewerLocked) {
                engine.revealControls()
                return
            }

            const dx = Math.abs(e.clientX - pointerStartRef.current.x)
            const dy = Math.abs(e.clientY - pointerStartRef.current.y)
            if (dx > 20 || dy > 20) return

            if (engine.showSettingsRef.current) {
                engine.setShowSettings(false)
                return
            }

            const box = engine.containerRef.current
            if (!box) return
            const rect = box.getBoundingClientRect()
            const relX = (e.clientX - rect.left) / Math.max(1, rect.width)
            const isLeft = relX < 0.20
            const isRight = relX > 0.80
            const isCenter = !isLeft && !isRight
            const now = Date.now()

            // Double tap / double click detection (interval < 300ms)
            if (now - lastPointerTapRef.current.time < 300) {
                if (pointerTapTimerRef.current) {
                    clearTimeout(pointerTapTimerRef.current)
                    pointerTapTimerRef.current = null
                }
                lastPointerTapRef.current = { time: 0, x: 0 }
                if (isLeft) {
                    engine.seekRelative(-10, true)
                } else if (isRight) {
                    engine.seekRelative(10, true)
                } else {
                    engine.toggleFullscreen()
                    firePopunder('player_fullscreen')
                }
                return
            }

            lastPointerTapRef.current = { time: now, x: relX }

            // Direct play gesture on center tap when paused (instant synchronous user gesture!)
            const v = engine.videoRef.current
            if (
                (!engine.isPlayingRef.current || (v && v.paused)) &&
                isCenter &&
                !engine.streamError
            ) {
                if (pointerTapTimerRef.current) {
                    clearTimeout(pointerTapTimerRef.current)
                    pointerTapTimerRef.current = null
                }
                engine.togglePlay(true)
                firePopunder('player_play_pause')
                return
            }

            if (e.pointerType === 'mouse') {
                engine.togglePlay(true)
                firePopunder('player_play_pause')
            } else {
                if (pointerTapTimerRef.current) clearTimeout(pointerTapTimerRef.current)
                pointerTapTimerRef.current = setTimeout(() => {
                    pointerTapTimerRef.current = null
                    engine.setShowControls((prev) => {
                        const next = !prev
                        if (next) engine.scheduleControlsHide()
                        else engine.clearHideTimer()
                        return next
                    })
                }, 220)
            }
        },
        [engine, firePopunder, isViewerLocked]
    )

    const handleStagePointerMove = React.useCallback(() => {
        engine.revealControls()
    }, [engine])

    const handleStagePointerEnter = React.useCallback(() => {
        engine.revealControls()
    }, [engine])

    const handleStagePointerLeave = React.useCallback(() => {
        if (
            engine.isPlayingRef.current &&
            !engine.isScrubbingRef.current &&
            !engine.showSettingsRef.current
        ) {
            engine.setShowControls(false)
        }
    }, [engine])

    const sharedControlProps: CinemaControlsProps = {
        controlsVisible,
        isPlaying: engine.isPlaying,
        isMuted: engine.isMuted,
        volume: engine.volume,
        displayTime,
        duration: engine.duration,
        bufferedPct,
        progressPct,
        isScrubbing: engine.isScrubbing,
        scrubTime: engine.scrubTime,
        isHoveringTimeline: engine.isHoveringTimeline,
        hoverTime: engine.hoverTime,
        tooltipPct,
        isFullscreen: engine.isFullscreen,
        theaterMode,
        hasNextEpisode,
        showSettings: engine.showSettings,
        qualities: engine.qualities,
        currentQuality: engine.currentQuality,
        activeLevelHeight: engine.activeLevelHeight,
        playbackRate: engine.playbackRate,
        subtitles: engine.safeSubtitles,
        activeSubtitleIdx: engine.activeSubtitleIdx,
        timelineRef: engine.timelineRef,
        videoRef: engine.videoRef,
        audioGroups:
            engine.normalizedServers && engine.normalizedServers.length > 1
                ? engine.normalizedServers.map((s) => ({ id: s.id, label: s.label }))
                : undefined,
        activeAudioGroup: engine.activeServer?.id,
        onSelectAudioGroup: engine.handleSelectServer,
        onTogglePlay: () => {
            if (isViewerLocked) return
            engine.togglePlay(true)
            firePopunder('player_play_pause')
        },
        onSeekRelative: (delta) => {
            if (isViewerLocked) return
            engine.seekRelative(delta, true)
        },
        onToggleMute: engine.toggleMute,
        onUpdateVolume: engine.updateVolume,
        onToggleFullscreen: () => {
            engine.toggleFullscreen()
            firePopunder('player_fullscreen')
        },
        onTogglePiP: engine.togglePiP,
        onToggleTheaterMode,
        onNextEpisode: onNextEpisode
            ? () => {
                  onNextEpisode()
                  firePopunder('player_next_episode')
              }
            : undefined,
        onToggleSettings: () => {
            engine.setShowSettings((prev) => !prev)
            firePopunder('player_settings')
        },
        onCloseSettings: () => engine.setShowSettings(false),
        onSelectQuality: (levelIdx) => {
            engine.handleQualitySelect(levelIdx)
            firePopunder('player_settings')
        },
        onSelectSpeed: (rate) => {
            if (isViewerLocked) return
            engine.handleSpeedSelect(rate)
            firePopunder('player_settings')
        },
        onSelectSubtitle: engine.handleSubtitleSelect,
        onStartScrubbing: (clientX, pointerIdOrTouch) => {
            if (isViewerLocked) return
            engine.startScrubbing(clientX, pointerIdOrTouch)
        },
        onTimelineMouseMove: engine.handleTimelineMouseMove,
        onTimelineMouseLeave: () => engine.setIsHoveringTimeline(false),
        onDockMouseEnter: () => {
            engine.setIsHoveringDock(true)
            engine.clearHideTimer()
        },
        onDockMouseLeave: () => {
            engine.setIsHoveringDock(false)
            engine.scheduleControlsHide()
        },
    }

    return (
        <div
            ref={engine.containerRef}
            data-no-popunder="true"
            data-player-stage="true"
            onPointerDown={handleStagePointerDown}
            onPointerUp={handleStagePointerUp}
            onPointerMove={handleStagePointerMove}
            onPointerEnter={handleStagePointerEnter}
            onPointerLeave={handleStagePointerLeave}
            className={`meophim-player-root protect-no-select relative w-full h-full bg-black overflow-hidden select-none group/cinema ${
                !engine.isEmbedActive && engine.isPlaying && !controlsVisible
                    ? 'cursor-none'
                    : 'cursor-default'
            } ${engine.isPseudoFullscreen ? 'fixed inset-0 z-[999999] w-screen h-screen bg-black' : ''} ${className}`}
        >
            <style jsx>{`
                @keyframes cinemaPulseOut {
                    0% {
                        opacity: 0.95;
                        transform: scale(0.72);
                    }
                    55% {
                        opacity: 0.78;
                        transform: scale(1.12);
                    }
                    100% {
                        opacity: 0;
                        transform: scale(1.45);
                    }
                }
                .animate-cinema-pulse {
                    animation: cinemaPulseOut 0.48s cubic-bezier(0.22, 1, 0.36, 1) forwards;
                }
                .animate-cinema-seek {
                    animation: cinemaPulseOut 0.55s cubic-bezier(0.22, 1, 0.36, 1) forwards;
                }
                input[type='range'].meophim-vol-slider::-webkit-slider-thumb {
                    -webkit-appearance: none;
                    appearance: none;
                    width: 12px;
                    height: 12px;
                    border-radius: 9999px;
                    background: #ffffff;
                    box-shadow: 0 0 8px rgba(255, 94, 26, 0.85);
                    cursor: pointer;
                }
                input[type='range'].meophim-vol-slider::-moz-range-thumb {
                    width: 12px;
                    height: 12px;
                    border: none;
                    border-radius: 9999px;
                    background: #ffffff;
                    box-shadow: 0 0 8px rgba(255, 94, 26, 0.85);
                    cursor: pointer;
                }
            `}</style>

            {/* Video Element — Always iOS inline-safe */}
            <video
                ref={engine.videoRef}
                poster={poster}
                playsInline
                autoPictureInPicture
                preload="metadata"
                referrerPolicy={isSameOriginOrProxyStream ? undefined : 'no-referrer'}
                {...({
                    'webkit-playsinline': 'true',
                    'x-webkit-airplay': 'allow',
                    'x5-playsinline': 'true',
                } as any)}
                onLoadedMetadata={() => {
                    const v = engine.videoRef.current
                    if (v && Number.isFinite(v.duration)) {
                        engine.setDuration(v.duration)
                        engine.durationRef.current = v.duration
                    }
                }}
                onDurationChange={() => {
                    const v = engine.videoRef.current
                    if (v && Number.isFinite(v.duration)) {
                        engine.setDuration(v.duration)
                        engine.durationRef.current = v.duration
                    }
                }}
                onProgress={() => {
                    const v = engine.videoRef.current
                    if (!v) return
                    const cur = v.currentTime
                    const buf = v.buffered
                    for (let i = buf.length - 1; i >= 0; i--) {
                        if (buf.start(i) <= cur && cur <= buf.end(i)) {
                            engine.setBufferedEnd(buf.end(i))
                            break
                        }
                    }
                }}
                onPlay={() => {
                    if (engine.externalPausedRef.current) {
                        engine.videoRef.current?.pause()
                        return
                    }
                    engine.userPausedRef.current = false
                    engine.setIsPlaying(true)
                    engine.setIsBuffering(false)
                    engine.setStreamError(null)
                }}
                onPlaying={() => {
                    if (engine.externalPausedRef.current) {
                        engine.videoRef.current?.pause()
                        return
                    }
                    engine.clearWatchdogRef.current?.()
                    engine.userPausedRef.current = false
                    engine.setIsPlaying(true)
                    engine.setIsBuffering(false)
                }}
                onPause={() => {
                    engine.setIsPlaying(false)
                }}
                onWaiting={() => {
                    if (!engine.userPausedRef.current) engine.setIsBuffering(true)
                }}
                onLoadedData={() => {
                    engine.clearWatchdogRef.current?.()
                    engine.setIsBuffering(false)
                }}
                onCanPlay={() => {
                    engine.clearWatchdogRef.current?.()
                    engine.setIsBuffering(false)
                }}
                onVolumeChange={() => {
                    const v = engine.videoRef.current
                    if (!v) return
                    engine.setIsMuted(v.muted)
                    engine.setVolume(v.volume)
                    engine.mutedRef.current = v.muted
                    engine.volumeRef.current = v.volume
                }}
                onTimeUpdate={() => {
                    const v = engine.videoRef.current
                    if (!v) return
                    const cur = v.currentTime
                    const dur = Number.isFinite(v.duration)
                        ? v.duration
                        : engine.durationRef.current
                    engine.currentTimeRef.current = cur
                    if (!engine.isScrubbingRef.current) {
                        engine.setCurrentTime(cur)
                    }
                    if (dur > 0 && dur !== engine.durationRef.current) {
                        engine.setDuration(dur)
                        engine.durationRef.current = dur
                    }
                    const buf = v.buffered
                    for (let i = buf.length - 1; i >= 0; i--) {
                        if (buf.start(i) <= cur && cur <= buf.end(i)) {
                            engine.setBufferedEnd(buf.end(i))
                            break
                        }
                    }
                    onTimeUpdate?.(cur, dur || 0)
                }}
                onEnded={() => {
                    engine.setIsPlaying(false)
                    onEnded?.()
                }}
                onError={() => {
                    if (engine.isEmbedActive) return
                    if (engine.hlsRef.current !== null) return
                    const v = engine.videoRef.current
                    if (!v || (!v.getAttribute('src') && !v.currentSrc)) return
                    if (engine.nativeDirectFallbackRef.current && v) {
                        const directUrl = engine.nativeDirectFallbackRef.current
                        engine.nativeDirectFallbackRef.current = null
                        v.src = directUrl
                        v.load()
                        return
                    }
                    console.error('[MeoPhimPlayer StreamError]', {
                        serverId: engine.activeServer?.id,
                        serverLabel: engine.activeServer?.label,
                        url: engine.activePlaybackTarget,
                        type: 'VIDEO_ELEMENT_ERROR',
                        details:
                            engine.videoRef.current?.error?.message || 'HTMLVideoElement onError',
                        fatal: true,
                        statusCode: engine.videoRef.current?.error?.code,
                    })
                    engine.setIsBuffering(false)
                    const switched = engine.attemptServerFailover()
                    if (!switched) {
                        engine.setStreamError(
                            engine.normalizedServers.length > 1
                                ? 'Luồng phát gặp sự cố. Vui lòng thử lại hoặc đổi máy chủ.'
                                : 'Luồng phát gặp sự cố. Vui lòng bấm Thử lại.'
                        )
                        onAllServersFailed?.(engine.currentTimeRef.current)
                    }
                }}
                className={`w-full h-full object-contain bg-black ${
                    engine.isEmbedActive ? 'hidden' : ''
                }`}
            >
                {engine.safeSubtitles.map((sub, idx) => (
                    <track
                        key={`${sub.lang}-${idx}`}
                        kind="subtitles"
                        srcLang={sub.lang}
                        label={sub.label}
                        src={sub.url}
                    />
                ))}
            </video>

            {/* Embed Fallback Iframe Stage (Only renders when NO HLS/MP4 URL exists) */}
            {engine.isEmbedActive && !engine.hasDirectNativeStream && engine.safeEmbedPlaybackUrl && !engine.streamError && (
                <iframe
                    src={engine.safeEmbedPlaybackUrl}
                    title={movieTitle || 'MeoPhim Embed Player'}
                    className="w-full h-full border-0 bg-black"
                    sandbox="allow-scripts allow-same-origin allow-presentation allow-forms"
                    allow="autoplay; fullscreen; encrypted-media; picture-in-picture"
                    referrerPolicy="no-referrer"
                    allowFullScreen
                />
            )}

            {/* Subtle top & bottom cinema edge vignette when controls are visible */}
            <div
                className={`pointer-events-none absolute inset-x-0 top-0 h-24 sm:h-28 bg-gradient-to-b from-black/70 via-black/25 to-transparent z-10 transition-opacity duration-300 ${
                    controlsVisible ? 'opacity-100' : 'opacity-0'
                }`}
            />
            <div
                className={`pointer-events-none absolute inset-x-0 bottom-0 h-28 sm:h-36 bg-gradient-to-t from-black/75 via-black/30 to-transparent z-10 transition-opacity duration-300 ${
                    controlsVisible ? 'opacity-100' : 'opacity-0'
                }`}
            />

            {/* Floating Top Bar */}
            <div
                data-no-popunder="true"
                onClick={(e) => e.stopPropagation()}
                onTouchStart={(e) => e.stopPropagation()}
                onTouchEnd={(e) => e.stopPropagation()}
                onMouseEnter={() => {
                    engine.setIsHoveringDock(true)
                    engine.clearHideTimer()
                }}
                onMouseLeave={() => {
                    engine.setIsHoveringDock(false)
                    engine.scheduleControlsHide()
                }}
                className={`absolute top-2.5 sm:top-3.5 inset-x-2.5 sm:inset-x-5 z-30 flex items-center justify-between gap-3 transition-all duration-300 ${
                    controlsVisible
                        ? 'opacity-100 translate-y-0 pointer-events-auto'
                        : 'opacity-0 -translate-y-2 pointer-events-none'
                }`}
            >
                <div className="min-w-0 max-w-[85%] flex items-center gap-2 px-3 py-1 sm:px-3.5 sm:py-1.5 rounded-full bg-[#0e1017]/75 backdrop-blur-2xl border border-white/[0.1] shadow-[0_8px_24px_rgba(0,0,0,0.45)]">
                    <span className="text-[11px] sm:text-sm font-semibold text-white truncate">
                        {movieTitle}
                    </span>
                    {episodeLabel && (
                        <>
                            <span className="text-white/30 text-xs shrink-0">•</span>
                            <span className="text-[10px] sm:text-xs font-semibold text-[#ff9a3c] shrink-0 whitespace-nowrap">
                                {episodeLabel}
                            </span>
                        </>
                    )}
                </div>
            </div>

            {/* Floating "Chạm để bật tiếng" Pill Banner when autoplay falls back to muted=true */}
            {engine.showUnmuteBanner && (
                <div
                    data-no-popunder="true"
                    onClick={(e) => e.stopPropagation()}
                    onDoubleClick={(e) => e.stopPropagation()}
                    onTouchStart={(e) => e.stopPropagation()}
                    onTouchEnd={(e) => e.stopPropagation()}
                    className="absolute top-12 sm:top-14 left-1/2 -translate-x-1/2 sm:left-5 sm:translate-x-0 z-30"
                >
                    <button
                        type="button"
                        data-no-popunder="true"
                        onClick={(e) => {
                            e.stopPropagation()
                            engine.unmuteFromBanner()
                        }}
                        className="px-3.5 py-2 rounded-full bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white text-xs font-bold shadow-[0_8px_24px_rgba(255,94,26,0.55)] border border-white/25 flex items-center gap-2 active:scale-95 transition cursor-pointer whitespace-nowrap"
                    >
                        <VolumeX className="w-3.5 h-3.5 shrink-0" />
                        <span>Chạm để bật tiếng</span>
                    </button>
                </div>
            )}

            {/* Server Switch Glass Notification Toast (Top Corner) */}
            {engine.serverToast && (
                <div className="pointer-events-none absolute top-14 sm:top-16 right-3 sm:right-5 z-40 px-3.5 py-2 rounded-full bg-[#0e1017]/[0.88] backdrop-blur-2xl border border-[#ff5e1a]/40 shadow-[0_12px_36px_rgba(0,0,0,0.65)] flex items-center gap-2 text-xs font-medium text-white animate-fadeIn">
                    <span className="w-2 h-2 rounded-full bg-[#ff9a3c] shadow-[0_0_10px_#ff5e1a] animate-pulse shrink-0" />
                    <span>
                        Đang phát trên{' '}
                        <strong className="text-[#ff9a3c] font-semibold">
                            {engine.serverToast.serverLabel}
                        </strong>{' '}
                        •{' '}
                        <span className="font-mono tabular-nums">
                            {engine.serverToast.timeLabel}
                        </span>
                    </span>
                </div>
            )}

            {/* Center Play/Pause Expanding & Fading Circle Animation */}
            {engine.centerPulse && (
                <div
                    key={engine.centerPulse.id}
                    className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center"
                >
                    <div className="w-20 h-20 rounded-full bg-[#0e1017]/[0.65] backdrop-blur-xl border border-white/25 flex items-center justify-center text-white shadow-[0_0_40px_rgba(255,94,26,0.4)] animate-cinema-pulse">
                        {engine.centerPulse.kind === 'play' ? (
                            <Play className="w-8 h-8 ml-0.5 fill-white" />
                        ) : (
                            <Pause className="w-8 h-8 fill-white" />
                        )}
                    </div>
                </div>
            )}

            {/* Left / Right Double-Tap / Double-Click Seek ±10s Animation */}
            {engine.seekPulse && (
                <div
                    key={engine.seekPulse.id}
                    className={`pointer-events-none absolute top-1/2 -translate-y-1/2 z-20 ${
                        engine.seekPulse.side === 'left'
                            ? 'left-[12%] sm:left-[16%]'
                            : 'right-[12%] sm:right-[16%]'
                    }`}
                >
                    <div className="w-20 h-20 sm:w-24 sm:h-24 rounded-full bg-[#0e1017]/[0.65] backdrop-blur-xl border border-[#ff9a3c]/40 flex flex-col items-center justify-center text-white shadow-[0_0_36px_rgba(255,94,26,0.35)] animate-cinema-seek">
                        {engine.seekPulse.side === 'left' ? (
                            <RotateCcw className="w-6 h-6 sm:w-7 sm:h-7 text-[#ff9a3c]" />
                        ) : (
                            <RotateCw className="w-6 h-6 sm:w-7 sm:h-7 text-[#ff9a3c]" />
                        )}
                        <span className="mt-1 text-xs font-mono font-bold tabular-nums">
                            {engine.seekPulse.side === 'left'
                                ? `-${engine.seekPulse.seconds}s`
                                : `+${engine.seekPulse.seconds}s`}
                        </span>
                    </div>
                </div>
            )}

            {/* Paused Center Glass Play Button — Direct Synchronous Touch & Click Play (iOS-safe!) */}
            {!isViewerLocked &&
                !engine.isEmbedActive &&
                !engine.isPlaying &&
                !engine.isBuffering &&
                !engine.streamError &&
                !engine.centerPulse && (
                    <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center">
                        <button
                            type="button"
                            data-no-popunder="true"
                            onClick={(e) => {
                                e.stopPropagation()
                                engine.togglePlay(true)
                                firePopunder('player_play_pause')
                            }}
                            aria-label="Phát phim"
                            className="pointer-events-auto w-14 h-14 sm:w-20 sm:h-20 rounded-full bg-[#0e1017]/75 hover:bg-[var(--accent)] active:bg-[var(--accent)] backdrop-blur-2xl border border-white/25 text-white flex items-center justify-center shadow-[0_16px_48px_rgba(0,0,0,0.65)] hover:scale-110 active:scale-95 transition-all duration-200 cursor-pointer"
                        >
                            <Play className="w-6 h-6 sm:w-8 sm:h-8 ml-0.5 fill-current" />
                        </button>
                    </div>
                )}

            {/* Viewer Sync Lock Indicator when controls are visible or paused */}
            {isViewerLocked &&
                !engine.isEmbedActive &&
                !engine.streamError &&
                (controlsVisible || !engine.isPlaying) && (
                    <div className="pointer-events-none absolute bottom-16 sm:bottom-20 left-3 sm:left-5 z-20 inline-flex items-center gap-1.5 rounded-full bg-black/75 border border-white/15 px-3 py-1 text-[11px] font-semibold text-white/90 backdrop-blur-sm shadow-lg">
                        <Lock className="w-3 h-3 text-[#ff9a3c]" />
                        <span>Đồng bộ theo chủ phòng</span>
                    </div>
                )}

            {/* Buffering Spinner */}
            {engine.isBuffering && !engine.streamError && (
                <div className="pointer-events-none absolute inset-0 z-20 flex flex-col items-center justify-center">
                    <div className="w-12 h-12 rounded-full bg-[#0e1017]/75 backdrop-blur-xl border border-white/[0.15] flex items-center justify-center shadow-2xl">
                        <Loader2 className="w-6 h-6 text-[#ff5e1a] animate-spin" />
                    </div>
                </div>
            )}

            {/* Stream Error Glass Overlay */}
            {engine.streamError && (
                <div
                    data-no-popunder="true"
                    onClick={(e) => e.stopPropagation()}
                    onTouchStart={(e) => e.stopPropagation()}
                    onTouchEnd={(e) => e.stopPropagation()}
                    className="absolute inset-0 z-40 bg-black/[0.85] backdrop-blur-md flex flex-col items-center justify-center p-4 sm:p-6 text-center"
                >
                    <div className="max-w-md w-full rounded-2xl bg-[#0e1017]/90 border border-white/[0.1] p-4 sm:p-6 shadow-2xl space-y-3 sm:space-y-4">
                        <div className="w-10 h-10 sm:w-12 sm:h-12 mx-auto rounded-full bg-[#ff5e1a]/[0.15] border border-[#ff5e1a]/30 flex items-center justify-center text-[#ff9a3c]">
                            {engine.streamError === 'TRAILER_ONLY' ? (
                                <Film className="w-5 h-5 sm:w-6 sm:h-6" />
                            ) : (
                                <AlertTriangle className="w-5 h-5 sm:w-6 sm:h-6" />
                            )}
                        </div>
                        <div className="space-y-1">
                            <h3 className="text-xs sm:text-sm font-bold text-white/95 leading-relaxed">
                                {engine.streamError === 'TRAILER_ONLY'
                                    ? 'Phim chỉ có bản Trailer'
                                    : engine.streamError}
                            </h3>
                            {engine.streamError === 'TRAILER_ONLY' && (
                                <p className="text-[11px] sm:text-xs text-white/60 leading-relaxed">
                                    Phim hiện chưa có bản phát sóng chính thức từ máy chủ. Quý khán giả có thể xem bản Trailer chính thức trong khi chờ đợi!
                                </p>
                            )}
                        </div>
                        <div className="flex flex-wrap items-center justify-center gap-2">
                            {engine.streamError === 'TRAILER_ONLY' ? (
                                <button
                                    type="button"
                                    data-no-popunder="true"
                                    onClick={() => {
                                        if (onOpenTrailer) {
                                            onOpenTrailer()
                                        } else if (resolvedTrailerUrl) {
                                            const safeUrl = sanitizeHttpUrl(resolvedTrailerUrl)
                                            if (safeUrl) {
                                                window.open(safeUrl, '_blank', 'noopener,noreferrer')
                                            }
                                        }
                                    }}
                                    className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white text-xs font-bold shadow-[0_0_20px_rgba(255,94,26,0.4)] hover:brightness-110 transition cursor-pointer"
                                >
                                    <Film className="w-3.5 h-3.5" />
                                    <span>Xem Trailer</span>
                                </button>
                            ) : (
                                <button
                                    type="button"
                                    data-no-popunder="true"
                                    onClick={engine.retryPlayback}
                                    className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white text-xs font-bold shadow-[0_0_20px_rgba(255,94,26,0.4)] hover:brightness-110 transition cursor-pointer"
                                >
                                    <RefreshCw className="w-3.5 h-3.5" />
                                    <span>Thử lại</span>
                                </button>
                            )}
                            {engine.normalizedServers.length > 1 &&
                                engine.normalizedServers
                                    .filter((s) => s.id !== engine.activeServer?.id)
                                    .map((sv) => {
                                        return (
                                            <button
                                                key={sv.id}
                                                type="button"
                                                data-no-popunder="true"
                                                onClick={() => {
                                                    engine.handleSelectServer(sv.id)
                                                }}
                                                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white/[0.08] hover:bg-white/[0.14] border border-white/[0.12] text-xs font-semibold text-white transition cursor-pointer"
                                            >
                                                <span>Chuyển sang {sv.label}</span>
                                                {sv.display_badge && (
                                                    <span className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 text-[10px] font-bold uppercase">
                                                        {sv.display_badge}
                                                    </span>
                                                )}
                                            </button>
                                        )
                                    })}
                        </div>
                    </div>
                </div>
            )}

            {/* Subtitles Overlay */}
            {engine.activeCueText && engine.activeSubtitleIdx >= 0 && (
                <div
                    className={`pointer-events-none absolute inset-x-4 z-20 flex justify-center transition-all duration-300 ${
                        controlsVisible ? 'bottom-20 sm:bottom-32' : 'bottom-4 sm:bottom-8'
                    }`}
                >
                    <span className="px-3 py-1 sm:px-3.5 sm:py-1.5 rounded-xl bg-black/75 backdrop-blur-md border border-white/10 text-white text-xs sm:text-base font-medium text-center whitespace-pre-line shadow-2xl max-w-[88%]">
                        {engine.activeCueText}
                    </span>
                </div>
            )}

            {/* Skip Outro Floating Glass Pill */}
            {showSkipOutro && onNextEpisode && !engine.streamError && (
                <div
                    data-no-popunder="true"
                    onClick={(e) => e.stopPropagation()}
                    onTouchStart={(e) => e.stopPropagation()}
                    onTouchEnd={(e) => e.stopPropagation()}
                    className={`absolute right-3 sm:right-6 z-30 flex items-center gap-2 transition-all duration-300 ${
                        controlsVisible ? 'bottom-20 sm:bottom-32' : 'bottom-5 sm:bottom-6'
                    }`}
                >
                    <button
                        type="button"
                        data-no-popunder="true"
                        onClick={() => {
                            onNextEpisode()
                            firePopunder('player_next_episode')
                        }}
                        className="px-3.5 py-2 rounded-full bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white text-xs font-bold shadow-[0_0_20px_rgba(255,94,26,0.45)] hover:brightness-110 transition cursor-pointer flex items-center gap-1.5"
                    >
                        <span>Tập tiếp theo</span>
                        <SkipForward className="w-3.5 h-3.5" />
                    </button>
                </div>
            )}

            {/* Unified Responsive Cinema Controls */}
            {!engine.streamError && !engine.isEmbedActive && (
                <CinemaControls {...sharedControlProps} />
            )}

            {/* Ad / Monetization Overlay Slot rendered INSIDE fullscreen containerRef */}
            {adOverlaySlot && (
                <div
                    data-no-popunder="true"
                    onClick={(e) => e.stopPropagation()}
                    onDoubleClick={(e) => e.stopPropagation()}
                    onTouchStart={(e) => e.stopPropagation()}
                    onTouchEnd={(e) => e.stopPropagation()}
                    className="pointer-events-none absolute inset-0 z-50"
                >
                    {adOverlaySlot}
                </div>
            )}
        </div>
    )
}

export default MeoPhimCinemaPlayer
