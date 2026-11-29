import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type Hls from 'hls.js'
import { sanitizeHttpUrl } from 'utils'
import { cdnStreamUrl } from 'lib/cdn'
import {
    extractM3u8FromUrl,
    sanitizeDirectHlsUrl,
    cleanM3u8ManifestClientSide,
} from 'utils/hlsCleaner'
import { createDirectCleanM3u8Loader } from 'utils/DirectCleanM3u8Loader'

export interface CinemaServerOption {
    id: string
    label: string
    code?: string
    playback_url: string
    m3u8_url?: string
    hls_url?: string
    embed_url?: string
    stream_type?:
        | 'direct_hls'
        | 'direct_mp4'
        | 'embed_iframe'
        | 'external_api'
        | 'hls'
        | 'embed'
        | 'mp4'
        | string
    display_badge?: string
    server_type?: string
    requires_resolve?: boolean
    resolve_url?: string
    priority?: number
    is_active?: boolean
    config_json?: any
}

export interface CinemaSubtitleTrack {
    lang: string
    label: string
    url: string
}

export interface QualityOption {
    index: number
    label: string
    height: number
}

export interface CinemaAudioGroup {
    id: string
    label: string
}

export interface CinemaPlayerHandle {
    playSync: () => void
    pauseSync: () => void
    getVideoElement: () => HTMLVideoElement | null
    startStreamLoad?: () => void
}

export interface CinemaControlsProps {
    controlsVisible: boolean
    isPlaying: boolean
    isMuted: boolean
    volume: number
    displayTime: number
    duration: number
    bufferedPct: number
    progressPct: number
    isScrubbing: boolean
    scrubTime: number
    isHoveringTimeline: boolean
    hoverTime: number
    tooltipPct: number
    isFullscreen: boolean
    theaterMode: boolean
    hasNextEpisode: boolean
    showSettings: boolean
    qualities: QualityOption[]
    currentQuality: number
    activeLevelHeight: number
    playbackRate: number
    subtitles: CinemaSubtitleTrack[]
    activeSubtitleIdx: number
    timelineRef: React.RefObject<HTMLDivElement>
    videoRef?: React.RefObject<HTMLVideoElement>
    audioGroups?: CinemaAudioGroup[]
    activeAudioGroup?: string
    onSelectAudioGroup?: (groupId: string) => void
    onTogglePlay: () => void
    onSeekRelative: (deltaSeconds: number) => void
    onToggleMute: () => void
    onUpdateVolume: (nextVol: number) => void
    onToggleFullscreen: () => void
    onTogglePiP: () => void
    onToggleTheaterMode?: () => void
    onNextEpisode?: () => void
    onToggleSettings: () => void
    onCloseSettings: () => void
    onSelectQuality: (levelIdx: number) => void
    onSelectSpeed: (rate: number) => void
    onSelectSubtitle: (idx: number) => void
    onStartScrubbing: (clientX: number, pointerIdOrTouch?: number | boolean) => void
    onTimelineMouseMove: (e: React.MouseEvent<HTMLDivElement>) => void
    onTimelineMouseLeave: () => void
    onDockMouseEnter: () => void
    onDockMouseLeave: () => void
}

export const CONTROLS_HIDE_DELAY_MS = 2800
export const PLAYBACK_RATES = [0.5, 0.75, 1, 1.25, 1.5, 2]

export const formatCinemaTime = (sec: number): string => {
    if (!Number.isFinite(sec) || sec <= 0) return '00:00'
    const total = Math.floor(sec)
    const h = Math.floor(total / 3600)
    const m = Math.floor((total % 3600) / 60)
    const s = total % 60
    const mm = m < 10 ? `0${m}` : `${m}`
    const ss = s < 10 ? `0${s}` : `${s}`
    if (h > 0) return `${h}:${mm}:${ss}`
    return `${mm}:${ss}`
}

export const isInternalCleanStream = (url: string): boolean => {
    if (!url) return false
    return (
        url.startsWith('blob:') ||
        url.includes('/px/hls/') ||
        url.includes('/api/v1/stream/') ||
        url.includes('/api/streams/play/') ||
        url.includes('/api/clean-m3u8')
    )
}

export const isDirectMediaFile = (url: string): boolean => {
    if (!url) return false
    const clean = url.split('?')[0].toLowerCase()
    return (
        clean.endsWith('.mp4') ||
        clean.endsWith('.webm') ||
        clean.endsWith('.mov') ||
        clean.endsWith('.m4v')
    )
}

export const isNativeHlsOrMp4Url = (url: string): boolean => {
    if (!url) return false
    if (isInternalCleanStream(url) || isDirectMediaFile(url)) return true
    const clean = url.split('?')[0].toLowerCase()
    const lower = url.toLowerCase()
    return clean.endsWith('.m3u8') || lower.includes('.m3u8') || lower.includes('/px/hls/m/')
}

export const isEmbedStreamUrl = (url: string, explicitStreamType?: string): boolean => {
    if (!url) return false
    if (isNativeHlsOrMp4Url(url)) return false
    const sType = String(explicitStreamType || '').toLowerCase()
    if (sType === 'mp4' || sType === 'direct_mp4' || sType === 'hls' || sType === 'direct_hls') return false
    if (sType === 'embed' || sType === 'embed_iframe') return true
    if (sType === 'external_api') return false
    const lower = url.toLowerCase()
    return (
        lower.includes('/player/?url=') ||
        lower.includes('embed.') ||
        lower.includes('/embed/') ||
        lower.includes('/share/')
    )
}

export const isIOSFamilyBrowser = (): boolean => {
    if (typeof window === 'undefined' || typeof navigator === 'undefined') return false
    const ua = navigator.userAgent || ''
    const isIOS = /iPhone|iPad|iPod/i.test(ua)
    const isIPadOS = navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1
    const isIOSAltBrowser = /CriOS|FxiOS|EdgiOS/i.test(ua)
    return isIOS || isIPadOS || isIOSAltBrowser
}

export const isAppleWebKitBrowser = (): boolean => {
    if (typeof window === 'undefined' || typeof navigator === 'undefined') return false
    if (isIOSFamilyBrowser()) return true
    const ua = navigator.userAgent || ''
    return (
        /Safari/i.test(ua) &&
        !/Chrome|Chromium|CriOS|Edg|OPR|Firefox|FxiOS|Android/i.test(ua)
    )
}

export interface UseCinemaPlayerEngineParams {
    servers?: CinemaServerOption[]
    activeServerId?: string
    failedServerIds?: string[]
    onServerChange?: (serverId: string, currentTime: number, isAutoFailover?: boolean) => void
    onServerFailed?: (serverId: string) => void
    onResetFailedServers?: () => void
    src?: string
    movieId?: string
    movieSlug?: string
    episodeId?: string
    episodeSlug?: string
    episodeSeason?: number
    episodeNumber?: number
    audioType?: string
    subtitles?: CinemaSubtitleTrack[]
    initialSeekTime?: number
    autoPlay?: boolean
    externalPaused?: boolean
    onPlayStateChange?: (isPlaying: boolean) => void
    onBufferingChange?: (isBuffering: boolean) => void
    onAllServersFailed?: (lastTime: number) => void
    isTrailerOnly: boolean
    resolvedTrailerUrl: string
    controlRef?: React.MutableRefObject<CinemaPlayerHandle | null>
    isPrerollActive?: boolean
    isViewerLocked?: boolean
}

export function useCinemaPlayerEngine({
    servers = [],
    activeServerId,
    failedServerIds,
    onServerChange,
    onServerFailed,
    onResetFailedServers,
    src,
    movieId = 'default',
    movieSlug,
    episodeId,
    episodeSlug,
    episodeSeason = 1,
    episodeNumber = 1,
    audioType = '',
    subtitles = [],
    initialSeekTime = 0,
    autoPlay = true,
    externalPaused = false,
    onPlayStateChange,
    onBufferingChange,
    onAllServersFailed,
    isTrailerOnly,
    resolvedTrailerUrl,
    controlRef,
    isPrerollActive,
    isViewerLocked = false,
}: UseCinemaPlayerEngineParams) {
    const containerRef = useRef<HTMLDivElement | null>(null)
    const videoRef = useRef<HTMLVideoElement | null>(null)
    const hlsRef = useRef<Hls | null>(null)
    const timelineRef = useRef<HTMLDivElement | null>(null)
    const createdBlobUrlRef = useRef<string | null>(null)
    const nativeDirectFallbackRef = useRef<string | null>(null)
    const hlsProxyFallbackRef = useRef<Set<string>>(new Set())
    const isPrerollActiveRef = useRef<boolean>(Boolean(isPrerollActive))
    isPrerollActiveRef.current = Boolean(isPrerollActive)
    const isViewerLockedRef = useRef<boolean>(Boolean(isViewerLocked))
    isViewerLockedRef.current = Boolean(isViewerLocked)
    const pendingNativeUrlRef = useRef<string | null>(null)
    const startLoadCallbackRef = useRef<(() => void) | null>(null)
    const escalateProxyFallbackRef = useRef<((reason: string) => boolean) | null>(null)

    // Normalize server list (strictly active Admin ServerNode entries, routed through dynamic CDN)
    const normalizedServers = useMemo<CinemaServerOption[]>(() => {
        const valid = (servers || [])
            .filter(
                (s) =>
                    s &&
                    s.is_active !== false &&
                    (Boolean(s.playback_url || s.m3u8_url || s.hls_url || s.embed_url || s.resolve_url || s.requires_resolve) ||
                        s.stream_type === 'external_api' ||
                        s.server_type === 'external_api')
            )
            .map((s) => {
                const nativeCandidate = (s.m3u8_url || s.hls_url || '').trim()
                const rawPlayback = (s.playback_url || s.embed_url || '').trim()
                const chosenPlayback =
                    nativeCandidate && (!rawPlayback || isEmbedStreamUrl(rawPlayback, s.stream_type))
                        ? nativeCandidate
                        : rawPlayback || nativeCandidate
                return {
                    ...s,
                    playback_url: chosenPlayback ? cdnStreamUrl(chosenPlayback) : '',
                    m3u8_url: s.m3u8_url ? cdnStreamUrl(s.m3u8_url) : undefined,
                    hls_url: s.hls_url ? cdnStreamUrl(s.hls_url) : undefined,
                    resolve_url: s.resolve_url ? cdnStreamUrl(s.resolve_url) : undefined,
                }
            })
        const sorted = [...valid].sort((a, b) => (a.priority || 99) - (b.priority || 99))
        if (sorted.length > 0) return sorted
        if (src) {
            return [{ id: 'server-1', label: 'Server 1', playback_url: cdnStreamUrl(src), display_badge: 'VIP' }]
        }
        return []
    }, [servers, src])

    const [internalServerId, setInternalServerId] = useState<string>(
        activeServerId || normalizedServers[0]?.id || 'sv_1'
    )

    const externalPausedRef = useRef<boolean>(Boolean(externalPaused))
    externalPausedRef.current = Boolean(externalPaused)

    useEffect(() => {
        if (activeServerId) {
            setInternalServerId(activeServerId)
        }
    }, [activeServerId])

    useEffect(() => {
        if (
            !activeServerId &&
            normalizedServers.length > 0 &&
            !normalizedServers.some((s) => s.id === internalServerId)
        ) {
            setInternalServerId(normalizedServers[0].id)
        }
    }, [activeServerId, normalizedServers, internalServerId])

    const activeServer = useMemo<CinemaServerOption | null>(() => {
        if (normalizedServers.length === 0) return null
        return (
            normalizedServers.find((s) => s.id === internalServerId) ||
            normalizedServers[0]
        )
    }, [normalizedServers, internalServerId])

    // Playback state
    const [isPlaying, setIsPlaying] = useState<boolean>(false)
    const [isBuffering, setIsBuffering] = useState<boolean>(true)
    const [currentTime, setCurrentTime] = useState<number>(0)
    const [duration, setDuration] = useState<number>(0)
    const [bufferedEnd, setBufferedEnd] = useState<number>(0)
    const [volume, setVolume] = useState<number>(1)
    const [isMuted, setIsMuted] = useState<boolean>(false)
    const [autoplayMutedFallback, setAutoplayMutedFallback] = useState<boolean>(false)
    const [playbackRate, setPlaybackRate] = useState<number>(1)
    const [isFullscreen, setIsFullscreen] = useState<boolean>(false)
    const [isPseudoFullscreen, setIsPseudoFullscreen] = useState<boolean>(false)
    const [streamError, setStreamError] = useState<string | null>(null)
    const [retryNonce, setRetryNonce] = useState<number>(0)
    const [proxyFallbackNonce, setProxyFallbackNonce] = useState<number>(0)

    const currentResolveKey = activeServer
        ? `${movieId}::${movieSlug || ''}::${episodeId || ''}::${episodeSlug || ''}::s${episodeSeason || 1}::e${episodeNumber || 1}::${audioType || ''}::${activeServer.id}::${activeServer.resolve_url || activeServer.playback_url || ''}::${retryNonce}`
        : ''

    const [resolvedExternal, setResolvedExternal] = useState<{
        key: string
        url: string
        type: string
    }>({ key: '', url: '', type: '' })

    const resolvedExternalUrl =
        resolvedExternal.key === currentResolveKey ? resolvedExternal.url : ''
    const resolvedExternalType =
        resolvedExternal.key === currentResolveKey ? resolvedExternal.type : ''

    // Qualities & Subtitles
    const [qualities, setQualities] = useState<QualityOption[]>([
        { index: -1, label: 'Auto', height: 0 },
    ])
    const [currentQuality, setCurrentQuality] = useState<number>(-1)
    const [activeLevelHeight, setActiveLevelHeight] = useState<number>(0)
    const safeSubtitles = useMemo(
        () =>
            (subtitles || [])
                .map((sub) => ({ ...sub, url: sanitizeHttpUrl(sub.url, true) }))
                .filter((sub) => Boolean(sub.url)),
        [subtitles]
    )

    const [activeSubtitleIdx, setActiveSubtitleIdx] = useState<number>(
        safeSubtitles.length > 0 ? 0 : -1
    )
    const [activeCueText, setActiveCueText] = useState<string>('')

    useEffect(() => {
        setActiveSubtitleIdx(safeSubtitles.length > 0 ? 0 : -1)
        setActiveCueText('')
    }, [safeSubtitles])

    // UI Visibility & Popovers
    const [showControls, setShowControls] = useState<boolean>(true)
    const [showSettings, setShowSettings] = useState<boolean>(false)
    const [isHoveringDock, setIsHoveringDock] = useState<boolean>(false)

    // Scrubbing & Timeline Hover
    const [isScrubbing, setIsScrubbing] = useState<boolean>(false)
    const [scrubTime, setScrubTime] = useState<number>(0)
    const [isHoveringTimeline, setIsHoveringTimeline] = useState<boolean>(false)
    const [hoverTime, setHoverTime] = useState<number>(0)
    const [hoverPercent, setHoverPercent] = useState<number>(0)

    // Visual Animations & Notifications
    const [centerPulse, setCenterPulse] = useState<{
        id: number
        kind: 'play' | 'pause'
    } | null>(null)
    const [seekPulse, setSeekPulse] = useState<{
        id: number
        side: 'left' | 'right'
        seconds: number
    } | null>(null)
    const [serverToast, setServerToast] = useState<{
        serverLabel: string
        timeLabel: string
    } | null>(null)

    // Refs for synchronous access without stale closures
    const currentTimeRef = useRef<number>(0)
    const durationRef = useRef<number>(0)
    const volumeRef = useRef<number>(1)
    const mutedRef = useRef<boolean>(false)
    const userExplicitlyMutedRef = useRef<boolean>(false)
    const playbackRateRef = useRef<number>(1)
    const isPlayingRef = useRef<boolean>(false)
    const isScrubbingRef = useRef<boolean>(false)
    const isHoveringDockRef = useRef<boolean>(false)
    const showSettingsRef = useRef<boolean>(false)
    const userPausedRef = useRef<boolean>(false)
    const wasPlayingBeforeExternalPauseRef = useRef<boolean>(false)
    const prevExternalPausedRef = useRef<boolean>(Boolean(externalPaused))
    const wasPlayingBeforeHiddenRef = useRef<boolean>(false)
    const failedServerIdsRef = useRef<Set<string>>(new Set(failedServerIds || []))

    useEffect(() => {
        if (Array.isArray(failedServerIds)) {
            failedServerIdsRef.current = new Set(failedServerIds)
        }
    }, [failedServerIds])

    // Server sync refs
    const prevSessionKeyRef = useRef<string>('')
    const prevServerKeyRef = useRef<string>('')
    const pendingServerSyncRef = useRef<{
        time: number
        volume: number
        muted: boolean
        playbackRate: number
        shouldPlay: boolean
        serverLabel: string
    } | null>(null)

    // Timers & Gesture refs
    const hideControlsTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const serverToastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const centerPulseTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const seekPulseTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const clickDelayTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const clearWatchdogRef = useRef<(() => void) | null>(null)
    const scrubCleanupRef = useRef<(() => void) | null>(null)
    const touchStartRef = useRef<{ x: number; y: number; time: number }>({
        x: 0,
        y: 0,
        time: 0,
    })
    const lastTapRef = useRef<{ time: number; x: number }>({ time: 0, x: 0 })

    // Sync refs
    useEffect(() => {
        isHoveringDockRef.current = isHoveringDock
    }, [isHoveringDock])

    useEffect(() => {
        showSettingsRef.current = showSettings
    }, [showSettings])

    useEffect(() => {
        isPlayingRef.current = isPlaying
        onPlayStateChange?.(isPlaying)
    }, [isPlaying, onPlayStateChange])

    useEffect(() => {
        onBufferingChange?.(isBuffering)
    }, [isBuffering, onBufferingChange])

    // Restore persisted volume & mute on mount
    useEffect(() => {
        if (typeof window === 'undefined') return
        try {
            const savedVol = localStorage.getItem('meophim_volume')
            const savedMuted = localStorage.getItem('meophim_muted')
            const v = videoRef.current
            if (savedVol !== null) {
                const parsed = parseFloat(savedVol)
                if (Number.isFinite(parsed)) {
                    const clamped = Math.max(0, Math.min(1, parsed))
                    setVolume(clamped)
                    volumeRef.current = clamped
                    if (v) v.volume = clamped
                }
            }
            if (savedMuted === 'true') {
                setIsMuted(true)
                mutedRef.current = true
                if (v) v.muted = true
            }
        } catch {
            // ignore storage errors
        }
    }, [])

    // External pause support (e.g., pre-roll / mid-roll / post-roll ads) with reliable first-load auto-resume
    useEffect(() => {
        const v = videoRef.current
        const wasExternallyPaused = prevExternalPausedRef.current
        prevExternalPausedRef.current = Boolean(externalPaused)

        if (!v) {
            if (externalPaused && autoPlay && !userPausedRef.current) {
                wasPlayingBeforeExternalPauseRef.current = true
            }
            return
        }

        if (externalPaused) {
            wasPlayingBeforeExternalPauseRef.current =
                !v.paused || isPlayingRef.current || (autoPlay && !userPausedRef.current)
            if (!v.paused) {
                v.pause()
            }
            return
        }

        const shouldResume =
            wasPlayingBeforeExternalPauseRef.current ||
            (wasExternallyPaused && autoPlay && !userPausedRef.current)
        wasPlayingBeforeExternalPauseRef.current = false

        if (shouldResume && v.paused && !userPausedRef.current && !streamError) {
            if (v.readyState === 0 && !v.currentSrc && !v.getAttribute('src')) {
                userPausedRef.current = false
                return
            }
            v.play()
                .then(() => {
                    if (externalPausedRef.current) {
                        v.pause()
                        wasPlayingBeforeExternalPauseRef.current = true
                        return
                    }
                    setIsPlaying(true)
                    setIsBuffering(false)
                })
                .catch((err: any) => {
                    if (externalPausedRef.current) return
                    const isAutoplayBlocked =
                        err?.name === 'NotAllowedError' || v.readyState >= 1
                    if (!isAutoplayBlocked) return
                    v.muted = true
                    setIsMuted(true)
                    mutedRef.current = true
                    userExplicitlyMutedRef.current = false
                    setAutoplayMutedFallback(true)
                    v.play()
                        .then(() => {
                            if (externalPausedRef.current) {
                                v.pause()
                                wasPlayingBeforeExternalPauseRef.current = true
                                return
                            }
                            setIsPlaying(true)
                            setIsBuffering(false)
                        })
                        .catch(() => {
                            setIsPlaying(false)
                            setIsBuffering(false)
                        })
                })
        }
    }, [externalPaused, autoPlay, streamError])

    // React to late initialSeekTime updates (e.g. Resume button click), clamped against finite duration
    useEffect(() => {
        const v = videoRef.current
        if (!v || !(initialSeekTime > 0) || v.readyState < 1) return
        const dur = Number.isFinite(v.duration) && v.duration > 0 ? v.duration : 0
        if (!(dur > 0)) return
        const clampedTarget = initialSeekTime >= dur - 5 ? 0 : initialSeekTime
        if (!(clampedTarget > 0)) return
        try {
            if (Math.abs((v.currentTime || 0) - clampedTarget) > 1.2) {
                v.currentTime = clampedTarget
                setCurrentTime(clampedTarget)
                currentTimeRef.current = clampedTarget
            }
        } catch {
            // ignore seek errors
        }
    }, [initialSeekTime])

    // Graceful mobile/tab backgrounding: do not tear down or failover, resume smoothly on return
    useEffect(() => {
        if (typeof document === 'undefined') return

        const handleVisibilityChange = () => {
            const v = videoRef.current
            if (!v) return

            if (document.hidden) {
                // Tab minimized or screen locked: record playback state without tearing down
                wasPlayingBeforeHiddenRef.current = !v.paused && !v.ended
            } else {
                // Tab foregrounded: kickstart buffer loading and resume playback if playing previously
                if (hlsRef.current) {
                    try {
                        hlsRef.current.startLoad()
                    } catch {}
                }
                if (
                    wasPlayingBeforeHiddenRef.current &&
                    !userPausedRef.current &&
                    !externalPausedRef.current
                ) {
                    wasPlayingBeforeHiddenRef.current = false
                    if (v.paused && !v.ended) {
                        v.play()
                            .then(() => {
                                if (externalPausedRef.current) {
                                    v.pause()
                                    wasPlayingBeforeExternalPauseRef.current = true
                                    return
                                }
                                setIsPlaying(true)
                                setIsBuffering(false)
                            })
                            .catch(() => {
                                // Handled gracefully if browser policy requires user tap
                            })
                    }
                }
            }
        }

        document.addEventListener('visibilitychange', handleVisibilityChange)
        return () => {
            document.removeEventListener('visibilitychange', handleVisibilityChange)
        }
    }, [])

    // Controls auto-hide scheduler (2.8s)
    const clearHideTimer = useCallback(() => {
        if (hideControlsTimerRef.current) {
            clearTimeout(hideControlsTimerRef.current)
            hideControlsTimerRef.current = null
        }
    }, [])

    const scheduleControlsHide = useCallback(() => {
        clearHideTimer()
        if (!isPlayingRef.current) return
        hideControlsTimerRef.current = setTimeout(() => {
            if (
                isPlayingRef.current &&
                !isScrubbingRef.current &&
                !isHoveringDockRef.current &&
                !showSettingsRef.current
            ) {
                setShowControls(false)
            }
        }, CONTROLS_HIDE_DELAY_MS)
    }, [clearHideTimer])

    const revealControls = useCallback(() => {
        setShowControls(true)
        scheduleControlsHide()
    }, [scheduleControlsHide])

    useEffect(() => {
        if (isPlaying) {
            scheduleControlsHide()
        } else {
            clearHideTimer()
            setShowControls(true)
        }
        return () => clearHideTimer()
    }, [isPlaying, scheduleControlsHide, clearHideTimer])

    // Trigger animations
    const triggerCenterPulse = useCallback((kind: 'play' | 'pause') => {
        if (centerPulseTimerRef.current) clearTimeout(centerPulseTimerRef.current)
        setCenterPulse({ id: Date.now(), kind })
        centerPulseTimerRef.current = setTimeout(() => setCenterPulse(null), 480)
    }, [])

    const triggerSeekPulse = useCallback((side: 'left' | 'right', seconds = 10) => {
        if (seekPulseTimerRef.current) clearTimeout(seekPulseTimerRef.current)
        setSeekPulse({ id: Date.now(), side, seconds })
        seekPulseTimerRef.current = setTimeout(() => setSeekPulse(null), 550)
    }, [])

    const showServerSwitchToast = useCallback((serverLabel: string, timeSec: number) => {
        if (serverToastTimerRef.current) clearTimeout(serverToastTimerRef.current)
        setServerToast({
            serverLabel,
            timeLabel: formatCinemaTime(timeSec),
        })
        serverToastTimerRef.current = setTimeout(() => setServerToast(null), 3200)
    }, [])

    // Snapshot playback state before switching servers
    const snapshotForServerSwitch = useCallback((targetServerLabel: string) => {
        const v = videoRef.current
        const time =
            v && Number.isFinite(v.currentTime) && v.currentTime > 0
                ? v.currentTime
                : currentTimeRef.current > 0
                ? currentTimeRef.current
                : initialSeekTime > 0
                ? initialSeekTime
                : 0
        const vol = v ? v.volume : volumeRef.current
        const muted = v ? v.muted : mutedRef.current
        const rate = v ? v.playbackRate : playbackRateRef.current
        const shouldPlay = v ? !v.paused || isPlayingRef.current : true

        pendingServerSyncRef.current = {
            time,
            volume: vol,
            muted,
            playbackRate: rate,
            shouldPlay,
            serverLabel: targetServerLabel,
        }
        return time
    }, [initialSeekTime])

    // Switch server handler (manual server switch & error recovery)
    const handleSelectServer = useCallback(
        (serverId: string) => {
            const target = normalizedServers.find((s) => s.id === serverId)
            if (!target) return
            if (activeServer && target.id === activeServer.id && !streamError) return

            const savedTime = snapshotForServerSwitch(target.label)
            failedServerIdsRef.current.delete(target.id)
            setStreamError(null)
            setResolvedExternal({ key: '', url: '', type: '' })
            setInternalServerId(target.id)
            showServerSwitchToast(target.label, savedTime)
            onServerChange?.(target.id, savedTime, false)
        },
        [
            normalizedServers,
            activeServer,
            streamError,
            snapshotForServerSwitch,
            showServerSwitchToast,
            onServerChange,
        ]
    )

    // Auto-failover to next working server with unified failed-server tracking (zero ping-pong)
    const attemptServerFailover = useCallback(() => {
        if (!activeServer) return false
        failedServerIdsRef.current.add(activeServer.id)
        onServerFailed?.(activeServer.id)
        const curIdx = normalizedServers.findIndex((s) => s.id === activeServer.id)
        for (let i = 1; i < normalizedServers.length; i++) {
            const next = normalizedServers[(curIdx + i) % normalizedServers.length]
            if (next && !failedServerIdsRef.current.has(next.id)) {
                const savedTime = snapshotForServerSwitch(next.label)
                setStreamError(null)
                setResolvedExternal({ key: '', url: '', type: '' })
                setInternalServerId(next.id)
                showServerSwitchToast(next.label, savedTime)
                onServerChange?.(next.id, savedTime, true)
                return true
            }
        }
        return false
    }, [
        activeServer,
        normalizedServers,
        snapshotForServerSwitch,
        showServerSwitchToast,
        onServerChange,
        onServerFailed,
    ])

    // Main HLS / Native HTML5 / Embed initialization & clean teardown
    useEffect(() => {
        const video = videoRef.current
        if (!video) return

        const sessionKey = `${movieId}::${episodeId || ''}::${episodeSlug || ''}::s${episodeSeason || 1}::e${episodeNumber || 1}::${audioType || ''}`
        const serverKey = activeServer
            ? `${activeServer.id}::${activeServer.playback_url}::${activeServer.resolve_url || ''}`
            : ''

        // Immediately clear any previously resolved external stream URL so switching episodes/audio/servers NEVER leaks stale URLs
        setResolvedExternal({ key: '', url: '', type: '' })

        const isSameSession = prevSessionKeyRef.current === sessionKey
        const isServerChanged =
            isSameSession &&
            Boolean(prevServerKeyRef.current) &&
            prevServerKeyRef.current !== serverKey

        if (isServerChanged && !pendingServerSyncRef.current && activeServer) {
            const savedTime = snapshotForServerSwitch(activeServer.label)
            showServerSwitchToast(activeServer.label, savedTime)
        } else if (!isSameSession) {
            pendingServerSyncRef.current = null
            failedServerIdsRef.current.clear()
            hlsProxyFallbackRef.current.clear()
            onResetFailedServers?.()
            setCurrentTime(0)
            currentTimeRef.current = 0
            setDuration(0)
            durationRef.current = 0
            setBufferedEnd(0)
            setQualities([{ index: -1, label: 'Auto', height: 0 }])
            setCurrentQuality(-1)
            setActiveLevelHeight(0)
            setAutoplayMutedFallback(false)
        }

        prevSessionKeyRef.current = sessionKey
        prevServerKeyRef.current = serverKey

        // Cleanup any previous Hls instance & blob URL
        if (hlsRef.current) {
            try {
                hlsRef.current.destroy()
            } catch {
                // ignore
            }
            hlsRef.current = null
        }
        if (createdBlobUrlRef.current) {
            try {
                URL.revokeObjectURL(createdBlobUrlRef.current)
            } catch {
                // ignore
            }
            createdBlobUrlRef.current = null
        }

        const isExternalApi =
            Boolean(activeServer) &&
            (activeServer.stream_type === 'external_api' ||
                activeServer.server_type === 'external_api' ||
                Boolean(activeServer.requires_resolve) ||
                Boolean(activeServer.resolve_url) ||
                (Boolean(activeServer.playback_url) && activeServer.playback_url.includes('/resolve-node/')))

        if (!activeServer || (!activeServer.playback_url && !isExternalApi)) {
            setIsBuffering(false)
            if (isTrailerOnly || resolvedTrailerUrl) {
                setStreamError('TRAILER_ONLY')
            } else {
                setStreamError('Đang đồng bộ luồng phát từ máy chủ...')
            }
            return
        }

        let isCancelled = false
        const resolveAbortController =
            typeof AbortController !== 'undefined' ? new AbortController() : null
        let watchdogTimer: ReturnType<typeof setTimeout> | null = null
        let nativeWatchdogTimer: ReturnType<typeof setTimeout> | null = null
        let watchdogCleared = false
        let nativeCleanup: (() => void) | null = null
        let playAttempted = false

        const clearWatchdog = () => {
            watchdogCleared = true
            if (watchdogTimer) {
                clearTimeout(watchdogTimer)
                watchdogTimer = null
            }
            if (nativeWatchdogTimer) {
                clearTimeout(nativeWatchdogTimer)
                nativeWatchdogTimer = null
            }
        }
        clearWatchdogRef.current = clearWatchdog

        setStreamError(null)
        setIsBuffering(true)
        nativeDirectFallbackRef.current = null

        const initPlayback = async () => {
            let rawUrl = (activeServer.playback_url || '').trim()
            let currentStreamType = activeServer.stream_type || activeServer.server_type || 'direct_hls'

            if (isExternalApi) {
                setIsBuffering(true)
                try {
                    const actualNodeId =
                        (activeServer as any).server_id ||
                        (activeServer as any).node_id ||
                        activeServer.id
                    const ep = episodeNumber || 1
                    const season = episodeSeason > 0 ? episodeSeason : 1
                    const slugVal = String(movieSlug || movieId || '').trim()
                    const audioVal = String(audioType || '').trim()
                    const candidateResolveUrl = (activeServer.resolve_url || rawUrl || '').trim()

                    let baseResolvePath = `/api/v1/stream/resolve-node/${actualNodeId}/`
                    const queryParams = new URLSearchParams()
                    if (candidateResolveUrl && candidateResolveUrl.includes('/resolve-node/')) {
                        const normalizedCandidate = cdnStreamUrl(candidateResolveUrl)
                        const qIdx = normalizedCandidate.indexOf('?')
                        if (qIdx >= 0) {
                            baseResolvePath = normalizedCandidate.slice(0, qIdx)
                            const existingParams = new URLSearchParams(
                                normalizedCandidate.slice(qIdx + 1)
                            )
                            existingParams.forEach((v, k) => queryParams.set(k, v))
                        } else {
                            baseResolvePath = normalizedCandidate
                        }
                    }
                    if (slugVal) queryParams.set('slug', slugVal)
                    queryParams.set('ep', String(ep))
                    queryParams.set('season', String(season))
                    if (audioVal) queryParams.set('audio_type', audioVal)
                    const resolveUrl = `${baseResolvePath}?${queryParams.toString()}`

                    const res = await fetch(resolveUrl, {
                        headers: { Accept: 'application/json' },
                        signal: resolveAbortController?.signal,
                    })
                    if (isCancelled) return
                    if (!res.ok) {
                        throw new Error(`Resolve HTTP ${res.status}`)
                    }
                    const data = await res.json()
                    if (isCancelled) return
                    if (data && data.success) {
                        const resolvedStreamType = String(data.stream_type || '').trim().toLowerCase()
                        const resolvedMp4 = typeof data.mp4_url === 'string' ? data.mp4_url.trim() : ''
                        const resolvedM3u8 = typeof data.m3u8_url === 'string' ? data.m3u8_url.trim() : ''
                        const resolvedEmbed = typeof data.embed_url === 'string' ? data.embed_url.trim() : ''
                        const resolvedPlayback =
                            typeof data.playback_url === 'string' ? data.playback_url.trim() : ''

                        const isMp4Response =
                            resolvedStreamType === 'mp4' ||
                            resolvedStreamType === 'direct_mp4' ||
                            Boolean(resolvedMp4) ||
                            (Boolean(resolvedPlayback) && isDirectMediaFile(resolvedPlayback))

                        if (isMp4Response && (resolvedMp4 || resolvedPlayback)) {
                            rawUrl = cdnStreamUrl(resolvedMp4 || resolvedPlayback)
                            currentStreamType = 'direct_mp4'
                        } else if (
                            resolvedM3u8 ||
                            (resolvedPlayback &&
                                (resolvedStreamType === 'hls' ||
                                    resolvedStreamType === 'direct_hls' ||
                                    resolvedPlayback.toLowerCase().includes('.m3u8') ||
                                    resolvedPlayback.includes('/px/hls/')))
                        ) {
                            rawUrl = cdnStreamUrl(resolvedM3u8 || resolvedPlayback)
                            currentStreamType = 'direct_hls'
                        } else if (
                            resolvedEmbed ||
                            (resolvedPlayback &&
                                (resolvedStreamType === 'embed' || resolvedStreamType === 'embed_iframe'))
                        ) {
                            rawUrl = resolvedEmbed || resolvedPlayback
                            currentStreamType = 'embed_iframe'
                        } else if (resolvedPlayback) {
                            const isPlaybackEmbed = isEmbedStreamUrl(resolvedPlayback, resolvedStreamType)
                            rawUrl = isPlaybackEmbed ? resolvedPlayback : cdnStreamUrl(resolvedPlayback)
                            currentStreamType = isPlaybackEmbed ? 'embed_iframe' : 'direct_hls'
                        } else {
                            throw new Error('Nguồn phát không trả về URL hợp lệ')
                        }
                        setResolvedExternal({
                            key: currentResolveKey,
                            url: rawUrl,
                            type: currentStreamType,
                        })
                    } else {
                        throw new Error(data?.error || 'Không thể resolve nguồn phát')
                    }
                } catch (resolveErr: any) {
                    if (isCancelled || resolveErr?.name === 'AbortError') return
                    console.warn('[MeoPhimCinemaPlayer] External API resolve failed:', resolveErr?.message || resolveErr)
                    clearWatchdog()
                    setIsBuffering(false)
                    setIsPlaying(false)
                    const switched = attemptServerFailover()
                    if (!switched) {
                        setStreamError(
                            normalizedServers.length > 1
                                ? 'Tất cả máy chủ nguồn hiện không phản hồi. Vui lòng bấm Thử lại.'
                                : 'Máy chủ nguồn tạm thời không phản hồi. Vui lòng bấm Thử lại.'
                        )
                        onAllServersFailed?.(currentTimeRef.current)
                    }
                    return
                }
            }

            const directNativeFallback = (activeServer.m3u8_url || activeServer.hls_url || '').trim()
            if (directNativeFallback && (!rawUrl || isEmbedStreamUrl(rawUrl, currentStreamType))) {
                rawUrl = cdnStreamUrl(directNativeFallback)
                currentStreamType = isDirectMediaFile(rawUrl) ? 'direct_mp4' : 'direct_hls'
            }
            const extractedUrl = extractM3u8FromUrl(rawUrl)
            const playbackTarget = extractedUrl || rawUrl
            const isEmbedTarget = isEmbedStreamUrl(playbackTarget, currentStreamType)

            if (isEmbedTarget) {
                clearWatchdog()
                if (pendingServerSyncRef.current) {
                    const sync = pendingServerSyncRef.current
                    showServerSwitchToast(sync.serverLabel, sync.time)
                    pendingServerSyncRef.current = null
                }
                try {
                    video.pause()
                    video.removeAttribute('src')
                    video.load()
                } catch {
                    // ignore media teardown errors
                }
                const validEmbedUrl = sanitizeHttpUrl(playbackTarget, true)
                if (!validEmbedUrl) {
                    setIsBuffering(false)
                    setIsPlaying(false)
                    const switched = attemptServerFailover()
                    if (!switched) {
                        setStreamError(
                            normalizedServers.length > 1
                                ? 'Đường dẫn nguồn phát nhúng không hợp lệ. Vui lòng chọn máy chủ khác.'
                                : 'Đường dẫn nguồn phát không hợp lệ. Vui lòng bấm Thử lại.'
                        )
                        onAllServersFailed?.(currentTimeRef.current)
                    }
                    return
                }
                setIsBuffering(false)
                setIsPlaying(true)
                return
            }

            const useDirectMedia =
                (currentStreamType === 'mp4' || currentStreamType === 'direct_mp4' || isDirectMediaFile(playbackTarget)) &&
                !playbackTarget.includes('.m3u8')

        const applySeekSafely = (v: HTMLVideoElement, targetTime: number) => {
            if (!(targetTime > 0)) return
            const trySeek = () => {
                if (isCancelled) return
                const dur = Number.isFinite(v.duration) && v.duration > 0 ? v.duration : 0
                if (!(dur > 0)) return
                const clampedTarget = targetTime >= dur - 5 ? 0 : targetTime
                try {
                    if (clampedTarget > 0 && Math.abs((v.currentTime || 0) - clampedTarget) > 1.2) {
                        v.currentTime = clampedTarget
                    } else if (clampedTarget === 0 && (v.currentTime || 0) > 1.2) {
                        v.currentTime = 0
                    }
                    setCurrentTime(clampedTarget)
                    currentTimeRef.current = clampedTarget
                } catch {
                    // ignore seek error before metadata
                }
            }
            if (v.readyState >= 1 && Number.isFinite(v.duration) && v.duration > 0) {
                trySeek()
            } else {
                v.addEventListener('loadedmetadata', trySeek, { once: true })
            }
        }

        const applySyncedStateAndPlay = () => {
            if (isCancelled || !videoRef.current) return
            const v = videoRef.current
            const sync = pendingServerSyncRef.current

            if (sync) {
                v.volume = sync.volume
                v.muted = sync.muted
                v.playbackRate = sync.playbackRate
                setVolume(sync.volume)
                setIsMuted(sync.muted)
                setPlaybackRate(sync.playbackRate)
                volumeRef.current = sync.volume
                mutedRef.current = sync.muted
                playbackRateRef.current = sync.playbackRate

                if (sync.time > 0) {
                    applySeekSafely(v, sync.time)
                }

                if (sync.serverLabel) {
                    showServerSwitchToast(sync.serverLabel, sync.time)
                }
                pendingServerSyncRef.current = null

                if (externalPausedRef.current) {
                    if (sync.shouldPlay && !userPausedRef.current) {
                        wasPlayingBeforeExternalPauseRef.current = true
                    }
                    if (!v.paused) v.pause()
                } else if (sync.shouldPlay) {
                    playAttempted = true
                    v.play()
                        .then(() => {
                            if (isCancelled) return
                            if (externalPausedRef.current) {
                                v.pause()
                                wasPlayingBeforeExternalPauseRef.current = true
                                return
                            }
                            setIsPlaying(true)
                            setIsBuffering(false)
                        })
                        .catch(() => {
                            if (isCancelled || !videoRef.current || externalPausedRef.current) return
                            videoRef.current.muted = true
                            setIsMuted(true)
                            mutedRef.current = true
                            userExplicitlyMutedRef.current = false
                            setAutoplayMutedFallback(true)
                            videoRef.current
                                .play()
                                .then(() => {
                                    if (isCancelled) return
                                    if (externalPausedRef.current && videoRef.current) {
                                        videoRef.current.pause()
                                        wasPlayingBeforeExternalPauseRef.current = true
                                        return
                                    }
                                    setIsPlaying(true)
                                    setIsBuffering(false)
                                })
                                .catch(() => {
                                    if (!isCancelled) {
                                        setIsPlaying(false)
                                        setIsBuffering(false)
                                    }
                                })
                        })
                }
            } else {
                v.volume = volumeRef.current
                v.muted = mutedRef.current
                v.playbackRate = playbackRateRef.current

                if (initialSeekTime > 1) {
                    applySeekSafely(v, initialSeekTime)
                }

                if (externalPausedRef.current) {
                    if (autoPlay && !userPausedRef.current) {
                        wasPlayingBeforeExternalPauseRef.current = true
                    }
                    if (!v.paused) v.pause()
                } else if (autoPlay && !userPausedRef.current && v.paused) {
                    playAttempted = true
                    v.play()
                        .then(() => {
                            if (isCancelled) return
                            if (externalPausedRef.current) {
                                v.pause()
                                wasPlayingBeforeExternalPauseRef.current = true
                                return
                            }
                            setIsPlaying(true)
                            setIsBuffering(false)
                        })
                        .catch(() => {
                            // Autoplay blocked with sound -> retry muted and show floating unmute pill
                            if (isCancelled || !videoRef.current || externalPausedRef.current) return
                            videoRef.current.muted = true
                            setIsMuted(true)
                            mutedRef.current = true
                            userExplicitlyMutedRef.current = false
                            setAutoplayMutedFallback(true)
                            videoRef.current
                                .play()
                                .then(() => {
                                    if (isCancelled) return
                                    if (externalPausedRef.current && videoRef.current) {
                                        videoRef.current.pause()
                                        wasPlayingBeforeExternalPauseRef.current = true
                                        return
                                    }
                                    setIsPlaying(true)
                                    setIsBuffering(false)
                                })
                                .catch(() => {
                                    if (!isCancelled) {
                                        setIsPlaying(false)
                                        setIsBuffering(false)
                                    }
                                })
                        })
                }
            }
        }

        const directM3u8Url = useDirectMedia
            ? sanitizeHttpUrl(playbackTarget, true)
            : sanitizeDirectHlsUrl(playbackTarget)

        if (!directM3u8Url) {
            clearWatchdog()
            setIsBuffering(false)
            setIsPlaying(false)
            const switched = attemptServerFailover()
            if (!switched) {
                setStreamError(
                    normalizedServers.length > 1
                        ? 'Đường dẫn nguồn phát không hợp lệ hoặc không an toàn. Vui lòng chọn máy chủ khác.'
                        : 'Đường dẫn nguồn phát tạm thời không khả dụng. Vui lòng bấm Thử lại.'
                )
                onAllServersFailed?.(currentTimeRef.current)
            }
            return
        }

        const activeManifestUrl =
            hlsProxyFallbackRef.current.has(directM3u8Url) &&
            directM3u8Url.includes('/px/hls/m/') &&
            !directM3u8Url.includes('/px/hls/m/p/')
                ? directM3u8Url.replace('/px/hls/m/', '/px/hls/m/p/')
                : directM3u8Url

        const triggerDirectToProxyFallback = (reason: string): boolean => {
            if (
                !activeManifestUrl.includes('/px/hls/m/') ||
                activeManifestUrl.includes('/px/hls/m/p/') ||
                hlsProxyFallbackRef.current.has(directM3u8Url)
            ) {
                return false
            }
            console.warn('[MeoPhimPlayer ProxyFallback]', {
                serverId: activeServer?.id,
                serverLabel: activeServer?.label,
                reason,
                from: activeManifestUrl,
                to: activeManifestUrl.replace('/px/hls/m/', '/px/hls/m/p/'),
            })
            hlsProxyFallbackRef.current.add(directM3u8Url)
            const v = videoRef.current
            const resumeTime =
                v && Number.isFinite(v.currentTime) && v.currentTime > 0
                    ? v.currentTime
                    : currentTimeRef.current > 0
                    ? currentTimeRef.current
                    : 0
            const shouldPlay = v ? !v.paused || isPlayingRef.current : true
            pendingServerSyncRef.current = {
                time: resumeTime,
                volume: v ? v.volume : volumeRef.current,
                muted: v ? v.muted : mutedRef.current,
                playbackRate: v ? v.playbackRate : playbackRateRef.current,
                shouldPlay,
                serverLabel: '',
            }
            isCancelled = true
            clearWatchdog()
            if (hlsRef.current) {
                try {
                    hlsRef.current.destroy()
                } catch {
                    // ignore
                }
                hlsRef.current = null
            }
            setStreamError(null)
            setIsBuffering(true)
            setProxyFallbackNonce((n) => n + 1)
            return true
        }
        escalateProxyFallbackRef.current = triggerDirectToProxyFallback

        const startNativePlayback = (targetUrl: string) => {
            let nativeReadyHandled = false

            const onNativeMetadata = () => {
                if (isCancelled) return
                setQualities([{ index: -1, label: 'Auto', height: 1080 }])
                setCurrentQuality(-1)
                setActiveLevelHeight(1080)
                if (!playAttempted || pendingServerSyncRef.current) {
                    applySyncedStateAndPlay()
                }
                // Once metadata is loaded, stream is reachable; clear buffering spinner
                setIsBuffering(false)
            }

            const onNativeLoaded = () => {
                if (isCancelled || nativeReadyHandled) return
                if (video.readyState < 2) return
                nativeReadyHandled = true
                clearWatchdog()
                setIsBuffering(false)
                setQualities([{ index: -1, label: 'Auto', height: 1080 }])
                setCurrentQuality(-1)
                setActiveLevelHeight(1080)
                if (!playAttempted || pendingServerSyncRef.current) {
                    applySyncedStateAndPlay()
                }
            }

            video.addEventListener('loadedmetadata', onNativeMetadata, { once: true })
            video.addEventListener('loadeddata', onNativeLoaded, { once: true })
            video.addEventListener('canplay', onNativeLoaded, { once: true })
            video.addEventListener('playing', onNativeLoaded, { once: true })

            // 11-second Native HLS Watchdog: escalate /px/hls/m/ -> /px/hls/m/p/ once, then failover
            nativeWatchdogTimer = setTimeout(() => {
                nativeWatchdogTimer = null
                if (isCancelled || nativeReadyHandled) return
                if (typeof document !== 'undefined' && document.hidden) return
                if (userPausedRef.current || externalPausedRef.current || isPrerollActiveRef.current) {
                    return
                }
                // If metadata loaded (readyState >= 1), stream is reachable!
                if (video.readyState >= 1) {
                    nativeReadyHandled = true
                    setIsBuffering(false)
                    return
                }
                // If video is paused and play was attempted, it's paused by browser autoplay policy (iOS Safari)
                if (video.paused && playAttempted) {
                    nativeReadyHandled = true
                    setIsBuffering(false)
                    return
                }
                if (triggerDirectToProxyFallback('NATIVE_WATCHDOG_TIMEOUT')) {
                    return
                }
                const switched = attemptServerFailover()
                if (!switched) {
                    setIsBuffering(false)
                    setStreamError(
                        normalizedServers.length > 1
                            ? 'Nguồn phát hiện tại không phản hồi hoặc bị chặn kết nối. Vui lòng chọn Server dự phòng bên dưới.'
                            : 'Nguồn phát tạm thời không phản hồi. Vui lòng bấm Thử lại.'
                    )
                    onAllServersFailed?.(currentTimeRef.current)
                }
            }, 11000)

            nativeDirectFallbackRef.current = null
            video.src = targetUrl
            video.load()

            // Immediately attempt play so iOS Safari kicks off manifest fetch inside user activation window
            if (autoPlay && !externalPausedRef.current && !userPausedRef.current) {
                applySyncedStateAndPlay()
            } else if (externalPausedRef.current && autoPlay && !userPausedRef.current) {
                wasPlayingBeforeExternalPauseRef.current = true
            }

            nativeCleanup = () => {
                video.removeEventListener('loadedmetadata', onNativeMetadata)
                video.removeEventListener('loadeddata', onNativeLoaded)
                video.removeEventListener('canplay', onNativeLoaded)
                video.removeEventListener('playing', onNativeLoaded)
            }
        }

        // CRITICAL iOS/iPadOS/Safari PRIORITY:
        // Detect Apple WebKit / Native HLS BEFORE importing hls.js or checking Hls.isSupported()!
        // On iOS 17.1+, ManagedMediaSource makes Hls.isSupported() return true but breaks playback/AirPlay.
        const isAppleWebKit = isAppleWebKitBrowser()
        const isIOS = isIOSFamilyBrowser()
        const supportsNativeHls =
            typeof video.canPlayType === 'function' &&
            (video.canPlayType('application/vnd.apple.mpegurl') !== '' ||
                video.canPlayType('application/x-mpegURL') !== '')

        const preferNativeDirectly =
            useDirectMedia || isIOS || (isAppleWebKit && supportsNativeHls)

        if (preferNativeDirectly) {
            // Guarantee that on iOS/Safari native playback, any raw external stream is routed
            // through the server-side clean proxy (/px/hls/m/ or /api/clean-m3u8/)
            // so betting/gambling ad segments are stripped before reaching Apple AVPlayer!
            let nativeManifestUrl = activeManifestUrl
            const isAlreadyProxied =
                nativeManifestUrl.includes('/px/hls/m/') ||
                nativeManifestUrl.includes('/api/clean-m3u8/') ||
                nativeManifestUrl.includes('/api/v1/stream/m/')

            if (!isAlreadyProxied && /^https?:\/\//i.test(nativeManifestUrl)) {
                const epParam = episodeId ? `&ep_id=${encodeURIComponent(episodeId)}` : ''
                nativeManifestUrl = `/api/clean-m3u8/?url=${encodeURIComponent(nativeManifestUrl)}${epParam}`
            }

            if (isPrerollActiveRef.current) {
                pendingNativeUrlRef.current = nativeManifestUrl
                startLoadCallbackRef.current = () => {
                    if (pendingNativeUrlRef.current) {
                        const targetUrl = pendingNativeUrlRef.current
                        pendingNativeUrlRef.current = null
                        startNativePlayback(targetUrl)
                    }
                }
            } else {
                startNativePlayback(nativeManifestUrl)
            }
        } else {
            // Dynamically import hls.js on non-Apple MSE browsers (Android Chrome, Desktop Chrome/Firefox/Edge)
            try {
                const hlsModule = await import('hls.js')
                    if (isCancelled) return
                    const HlsCtor = hlsModule.default

                    if (!HlsCtor || !HlsCtor.isSupported()) {
                        if (supportsNativeHls) {
                            startNativePlayback(activeManifestUrl)
                        } else {
                            clearWatchdog()
                            setIsBuffering(false)
                            setStreamError('Trình duyệt của bạn không hỗ trợ phát luồng HLS.')
                        }
                        return
                    }

                    const startPos =
                        pendingServerSyncRef.current && pendingServerSyncRef.current.time > 0
                            ? pendingServerSyncRef.current.time
                            : -1
                    const DirectCleanM3u8Loader = createDirectCleanM3u8Loader(
                        HlsCtor,
                        activeManifestUrl,
                        playbackTarget
                    )

                    const shouldAutoStart = !isPrerollActiveRef.current

                    const hls = new HlsCtor({
                        pLoader: DirectCleanM3u8Loader as any,
                        xhrSetup: (xhr: XMLHttpRequest) => {
                            xhr.withCredentials = false
                        },
                        autoStartLoad: shouldAutoStart,
                        startLevel: -1,
                        startPosition: startPos,
                        enableWorker: typeof Worker !== 'undefined',
                        lowLatencyMode: false,
                        maxBufferLength: 30,
                        maxMaxBufferLength: 60,
                        backBufferLength: 30,
                        maxBufferHole: 0.5,
                        manifestLoadingTimeOut: 12000,
                        manifestLoadingMaxRetry: 2,
                        levelLoadingTimeOut: 12000,
                        levelLoadingMaxRetry: 2,
                        fragLoadingTimeOut: 12000,
                        fragLoadingMaxRetry: 2,
                        fragLoadingRetryDelay: 500,
                        capLevelToPlayerSize: false,
                        highBufferWatchdogPeriod: 1,
                        nudgeMaxRetry: 10,
                        nudgeOffset: 0.15,
                    })
                    hlsRef.current = hls

                    const startWatchdog = () => {
                        if (watchdogTimer) clearTimeout(watchdogTimer)
                        watchdogTimer = setTimeout(() => {
                            if (!isCancelled && !watchdogCleared) {
                                if (typeof document !== 'undefined' && document.hidden) return
                                if (
                                    userPausedRef.current ||
                                    externalPausedRef.current ||
                                    isPrerollActiveRef.current
                                ) {
                                    return
                                }
                                const v = videoRef.current
                                if (!v || v.readyState < 2) {
                                    console.error('[MeoPhimPlayer StreamError]', {
                                        serverId: activeServer?.id,
                                        serverLabel: activeServer?.label,
                                        url: activeManifestUrl,
                                        type: 'WATCHDOG_TIMEOUT',
                                        details: 'READY_STATE_TIMEOUT_12S',
                                        fatal: true,
                                        statusCode: undefined,
                                    })
                                    if (triggerDirectToProxyFallback('WATCHDOG_TIMEOUT')) {
                                        return
                                    }
                                    const switched = attemptServerFailover()
                                    if (!switched) {
                                        setIsBuffering(false)
                                        setStreamError(
                                            normalizedServers.length > 1
                                                ? 'Nguồn phát hiện tại không phản hồi hoặc bị chặn kết nối. Vui lòng chọn Server dự phòng bên dưới.'
                                                : 'Nguồn phát tạm thời không phản hồi. Vui lòng bấm Thử lại.'
                                        )
                                        onAllServersFailed?.(currentTimeRef.current)
                                    }
                                }
                            }
                        }, 12000)
                    }

                    if (shouldAutoStart) {
                        startWatchdog()
                    }

                    startLoadCallbackRef.current = () => {
                        if (hlsRef.current) {
                            try {
                                hlsRef.current.startLoad(startPos)
                            } catch {
                                // ignore
                            }
                            startWatchdog()
                        }
                    }

                    hls.loadSource(activeManifestUrl)
                    hls.attachMedia(video)

                    hls.on(HlsCtor.Events.MANIFEST_PARSED, (_event, data) => {
                        if (isCancelled) return

                        const levels = data?.levels || []
                        if (levels.length > 0) {
                            const seenHeights = new Set<number>()
                            const mapped: QualityOption[] = []
                            levels.forEach((lvl, idx) => {
                                const h = lvl.height || 0
                                if (h > 0) {
                                    if (!seenHeights.has(h)) {
                                        seenHeights.add(h)
                                        mapped.push({ index: idx, label: `${h}p`, height: h })
                                    }
                                } else {
                                    mapped.push({
                                        index: idx,
                                        label: `Level ${idx + 1}`,
                                        height: 0,
                                    })
                                }
                            })
                            mapped.sort((a, b) => b.height - a.height)
                            setQualities([{ index: -1, label: 'Auto', height: 0 }, ...mapped])
                            const highest = mapped[0]?.height || 0
                            if (highest > 0) setActiveLevelHeight(highest)
                        } else {
                            setQualities([{ index: -1, label: 'Auto', height: 0 }])
                        }
                        setCurrentQuality(-1)

                        applySyncedStateAndPlay()
                        if (!autoPlay || externalPausedRef.current || userPausedRef.current) {
                            setIsBuffering(false)
                        }
                    })

                    const clearWatchdogIfPlayable = () => {
                        if (isCancelled) return
                        const v = videoRef.current
                        if (v && v.readyState >= 2) {
                            clearWatchdog()
                            setIsBuffering(false)
                        }
                    }

                    hls.on(HlsCtor.Events.FRAG_LOADED, clearWatchdogIfPlayable)
                    hls.on(HlsCtor.Events.FRAG_BUFFERED, clearWatchdogIfPlayable)

                    hls.on(HlsCtor.Events.LEVEL_SWITCHED, (_event, data) => {
                        if (isCancelled || !hlsRef.current) return
                        const lvl = hlsRef.current.levels?.[data.level]
                        if (lvl?.height) {
                            setActiveLevelHeight(lvl.height)
                        }
                    })

                    let networkErrorCount = 0
                    let mediaErrorCount = 0
                    const MAX_NETWORK_RETRIES = 1
                    const MAX_MEDIA_RETRIES = 2

                    hls.on(HlsCtor.Events.ERROR, (_event, data) => {
                        if (isCancelled) return

                        if (
                            data.details === HlsCtor.ErrorDetails.BUFFER_STALLED_ERROR ||
                            data.details === HlsCtor.ErrorDetails.BUFFER_NUDGE_ON_STALL ||
                            data.details === HlsCtor.ErrorDetails.BUFFER_SEEK_OVER_HOLE
                        ) {
                            if (userPausedRef.current) return
                            const v = videoRef.current
                            if (v && !v.paused) {
                                const cur = v.currentTime
                                const buf = v.buffered
                                for (let i = 0; i < buf.length; i++) {
                                    const start = buf.start(i)
                                    const end = buf.end(i)
                                    if (
                                        cur >= start - 0.1 &&
                                        cur <= end + 0.15 &&
                                        i + 1 < buf.length
                                    ) {
                                        const gap = buf.start(i + 1) - end
                                        if (gap > 0 && gap <= 4.0) {
                                            v.currentTime = buf.start(i + 1) + 0.05
                                            if (!externalPausedRef.current) {
                                                v.play().catch(() => {})
                                            }
                                            return
                                        }
                                    }
                                    if (start > cur && start - cur <= 4.0) {
                                        v.currentTime = start + 0.05
                                        if (!externalPausedRef.current) {
                                            v.play().catch(() => {})
                                        }
                                        return
                                    }
                                }
                            }
                            if (!userPausedRef.current && !externalPausedRef.current) {
                                setIsBuffering(true)
                            }
                            return
                        }

                        console.error('[MeoPhimPlayer StreamError]', {
                            serverId: activeServer?.id,
                            serverLabel: activeServer?.label,
                            url: activeManifestUrl,
                            type: data?.type,
                            details: data?.details,
                            fatal: data?.fatal,
                            statusCode: data?.response?.code,
                        })

                        // Auto-fallback to full segment proxy (/px/hls/m/p/) via clean Hls re-init on any direct segment/key/level error
                        const isDirectLoadError =
                            data.details === HlsCtor.ErrorDetails.FRAG_LOAD_ERROR ||
                            data.details === HlsCtor.ErrorDetails.FRAG_LOAD_TIMEOUT ||
                            data.details === HlsCtor.ErrorDetails.KEY_LOAD_ERROR ||
                            data.details === HlsCtor.ErrorDetails.KEY_LOAD_TIMEOUT ||
                            data.details === HlsCtor.ErrorDetails.LEVEL_LOAD_ERROR

                        if (isDirectLoadError) {
                            const failedUrl = String(data?.frag?.url || data?.context?.url || '')
                            const isDirectSegmentOrKey =
                                !failedUrl || !failedUrl.includes('/px/hls/s/')
                            if (
                                isDirectSegmentOrKey &&
                                triggerDirectToProxyFallback(String(data.details))
                            ) {
                                return
                            }
                        }

                        if (!data.fatal) return
                        if (typeof document !== 'undefined' && document.hidden) {
                            // Tab is backgrounded: mobile OS throttles network; avoid treating as fatal stream error
                            return
                        }

                        if (data.type === HlsCtor.ErrorTypes.NETWORK_ERROR) {
                            networkErrorCount += 1
                            if (networkErrorCount <= MAX_NETWORK_RETRIES) {
                                hls.startLoad()
                                return
                            }

                            const switched = attemptServerFailover()
                            if (!switched) {
                                setIsBuffering(false)
                                setStreamError(
                                    normalizedServers.length > 1
                                        ? 'Nguồn phát hiện tại không phản hồi hoặc bị chặn kết nối. Vui lòng chọn Server dự phòng bên dưới.'
                                        : 'Nguồn phát tạm thời không phản hồi. Vui lòng bấm Thử lại.'
                                )
                                onAllServersFailed?.(currentTimeRef.current)
                            }
                        } else if (data.type === HlsCtor.ErrorTypes.MEDIA_ERROR) {
                            mediaErrorCount += 1
                            if (mediaErrorCount <= MAX_MEDIA_RETRIES) {
                                if (mediaErrorCount === 2) {
                                    hls.swapAudioCodec()
                                }
                                hls.recoverMediaError()
                            } else {
                                const switched = attemptServerFailover()
                                if (!switched) {
                                    setIsBuffering(false)
                                    setStreamError(
                                        'Lỗi giải mã video trên trình duyệt. Vui lòng thử lại.'
                                    )
                                    onAllServersFailed?.(currentTimeRef.current)
                                }
                            }
                        } else {
                            const switched = attemptServerFailover()
                            if (!switched) {
                                setIsBuffering(false)
                                setStreamError(
                                    normalizedServers.length > 1
                                        ? 'Nguồn phát hiện tại không phản hồi hoặc bị chặn kết nối. Vui lòng chọn Server dự phòng bên dưới.'
                                        : 'Nguồn phát tạm thời không phản hồi. Vui lòng bấm Thử lại.'
                                )
                                onAllServersFailed?.(currentTimeRef.current)
                            }
                        }
                    })
                } catch {
                    if (isCancelled) return
                    if (supportsNativeHls) {
                        startNativePlayback(activeManifestUrl)
                    } else {
                        clearWatchdog()
                        setIsBuffering(false)
                        setStreamError('Không thể khởi tạo trình phát HLS. Vui lòng thử lại.')
                    }
                }
            }
        }

        initPlayback()

        return () => {
            isCancelled = true
            resolveAbortController?.abort()
            clearWatchdog()
            escalateProxyFallbackRef.current = null
            if (nativeCleanup) {
                nativeCleanup()
                nativeCleanup = null
            }
            startLoadCallbackRef.current = null
            pendingNativeUrlRef.current = null
            nativeDirectFallbackRef.current = null
            if (hlsRef.current) {
                try {
                    hlsRef.current.destroy()
                } catch {
                    // ignore
                }
                hlsRef.current = null
            }
            try {
                video.pause()
                video.removeAttribute('src')
                video.load()
            } catch {
                // ignore media teardown errors
            }
            if (createdBlobUrlRef.current) {
                try {
                    URL.revokeObjectURL(createdBlobUrlRef.current)
                } catch {
                    // ignore
                }
                createdBlobUrlRef.current = null
            }
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [
        movieId,
        movieSlug,
        episodeId,
        episodeSlug,
        episodeSeason,
        episodeNumber,
        audioType,
        currentResolveKey,
        activeServer?.id,
        activeServer?.playback_url,
        activeServer?.resolve_url,
        activeServer?.requires_resolve,
        activeServer?.stream_type,
        activeServer?.server_type,
        retryNonce,
        proxyFallbackNonce,
    ])

    // Cleanup all global listeners & timers on unmount
    useEffect(() => {
        return () => {
            clearHideTimer()
            if (serverToastTimerRef.current) clearTimeout(serverToastTimerRef.current)
            if (centerPulseTimerRef.current) clearTimeout(centerPulseTimerRef.current)
            if (seekPulseTimerRef.current) clearTimeout(seekPulseTimerRef.current)
            if (clickDelayTimerRef.current) clearTimeout(clickDelayTimerRef.current)
            if (scrubCleanupRef.current) {
                scrubCleanupRef.current()
                scrubCleanupRef.current = null
            }
            if (hlsRef.current) {
                try {
                    hlsRef.current.destroy()
                } catch {
                    // ignore
                }
                hlsRef.current = null
            }
            if (createdBlobUrlRef.current) {
                try {
                    URL.revokeObjectURL(createdBlobUrlRef.current)
                } catch {
                    // ignore
                }
                createdBlobUrlRef.current = null
            }
        }
    }, [clearHideTimer])

    // Sync Subtitle textTracks & active cue
    useEffect(() => {
        const video = videoRef.current
        if (!video) return

        for (let i = 0; i < video.textTracks.length; i++) {
            video.textTracks[i].mode = i === activeSubtitleIdx ? 'hidden' : 'disabled'
        }

        const handleCueChange = () => {
            if (activeSubtitleIdx < 0) {
                setActiveCueText('')
                return
            }
            const track = video.textTracks[activeSubtitleIdx]
            if (
                track &&
                track.mode === 'hidden' &&
                track.activeCues &&
                track.activeCues.length > 0
            ) {
                const lines = Array.from(track.activeCues)
                    .map((c: any) => String(c.text || '').trim())
                    .filter(Boolean)
                setActiveCueText(lines.join('\n'))
            } else {
                setActiveCueText('')
            }
        }

        for (let i = 0; i < video.textTracks.length; i++) {
            video.textTracks[i].addEventListener('cuechange', handleCueChange)
        }
        return () => {
            for (let i = 0; i < video.textTracks.length; i++) {
                video.textTracks[i].removeEventListener('cuechange', handleCueChange)
            }
        }
    }, [safeSubtitles, activeSubtitleIdx])

    // Pseudo-fullscreen DOM class on containerRef & body scroll lock
    useEffect(() => {
        const box = containerRef.current
        if (isPseudoFullscreen) {
            if (typeof document !== 'undefined') {
                document.body.style.overflow = 'hidden'
            }
            if (box) {
                box.classList.add('fixed', 'inset-0', 'z-[999999]', 'w-screen', 'h-screen', 'bg-black')
            }
            setIsFullscreen(true)
        } else {
            if (typeof document !== 'undefined') {
                document.body.style.overflow = ''
            }
            if (box) {
                box.classList.remove('fixed', 'inset-0', 'z-[999999]', 'w-screen', 'h-screen')
            }
            const isNativeFs = Boolean(
                typeof document !== 'undefined' &&
                    (document.fullscreenElement || (document as any).webkitFullscreenElement)
            )
            setIsFullscreen(isNativeFs)
        }
        return () => {
            if (typeof document !== 'undefined') {
                document.body.style.overflow = ''
            }
            if (box) {
                box.classList.remove('fixed', 'inset-0', 'z-[999999]', 'w-screen', 'h-screen')
            }
        }
    }, [isPseudoFullscreen])

    // Escape key listener for Pseudo-Fullscreen
    useEffect(() => {
        if (!isPseudoFullscreen) return
        const onKeyDown = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                setIsPseudoFullscreen(false)
            }
        }
        window.addEventListener('keydown', onKeyDown)
        return () => {
            window.removeEventListener('keydown', onKeyDown)
        }
    }, [isPseudoFullscreen])

    // Fullscreen change listener
    useEffect(() => {
        const handleFsChange = () => {
            const isNativeFs = Boolean(
                document.fullscreenElement || (document as any).webkitFullscreenElement
            )
            setIsFullscreen(isNativeFs || isPseudoFullscreen)
            if (!isNativeFs && !isPseudoFullscreen && typeof document !== 'undefined') {
                document.body.style.overflow = ''
            }
        }
        document.addEventListener('fullscreenchange', handleFsChange)
        document.addEventListener('webkitfullscreenchange', handleFsChange)

        return () => {
            document.removeEventListener('fullscreenchange', handleFsChange)
            document.removeEventListener('webkitfullscreenchange', handleFsChange)
        }
    }, [isPseudoFullscreen])

    // Core Player Actions — synchronous to preserve iOS Safari user gesture chain!
    const playSync = useCallback(() => {
        const v = videoRef.current
        if (!v || streamError) return
        userPausedRef.current = false
        externalPausedRef.current = false
        if (v.readyState === 0 && !v.currentSrc && !v.getAttribute('src')) {
            return
        }
        const playPromise = v.play()
        if (playPromise && typeof playPromise.then === 'function') {
            playPromise
                .then(() => {
                    if (externalPausedRef.current) {
                        v.pause()
                        wasPlayingBeforeExternalPauseRef.current = true
                        return
                    }
                    setIsPlaying(true)
                    setIsBuffering(false)
                })
                .catch((err: any) => {
                    if (externalPausedRef.current) return
                    const isAutoplayBlocked =
                        err?.name === 'NotAllowedError' || v.readyState >= 1
                    if (!isAutoplayBlocked) return
                    v.muted = true
                    setIsMuted(true)
                    mutedRef.current = true
                    userExplicitlyMutedRef.current = false
                    setAutoplayMutedFallback(true)
                    v.play()
                        .then(() => {
                            if (externalPausedRef.current) {
                                v.pause()
                                wasPlayingBeforeExternalPauseRef.current = true
                                return
                            }
                            setIsPlaying(true)
                            setIsBuffering(false)
                        })
                        .catch(() => {
                            setIsPlaying(false)
                            setIsBuffering(false)
                        })
                })
        } else {
            setIsPlaying(true)
            setIsBuffering(false)
        }
    }, [streamError])

    const pauseSync = useCallback(() => {
        const v = videoRef.current
        if (!v) return
        userPausedRef.current = true
        v.pause()
        setIsPlaying(false)
    }, [])

    const startStreamLoad = useCallback(() => {
        if (startLoadCallbackRef.current) {
            const cb = startLoadCallbackRef.current
            startLoadCallbackRef.current = null
            cb()
        } else if (hlsRef.current) {
            try {
                hlsRef.current.startLoad()
            } catch {
                // ignore
            }
        }
    }, [])

    useEffect(() => {
        if (!isPrerollActive) {
            startStreamLoad()
        }
    }, [isPrerollActive, startStreamLoad])

    useEffect(() => {
        if (!controlRef) return
        controlRef.current = {
            playSync,
            pauseSync,
            getVideoElement: () => videoRef.current,
            startStreamLoad,
        }
        return () => {
            controlRef.current = null
        }
    }, [controlRef, playSync, pauseSync, startStreamLoad])

    const togglePlay = useCallback(
        (withPulse = true) => {
            const v = videoRef.current
            if (!v || streamError) return
            revealControls()

            if (v.ended || (v.duration && v.currentTime >= v.duration - 0.4)) {
                v.currentTime = 0
                setCurrentTime(0)
                currentTimeRef.current = 0
                userPausedRef.current = false
                if (withPulse) triggerCenterPulse('play')
                playSync()
                return
            }

            if (v.paused) {
                if (withPulse) triggerCenterPulse('play')
                playSync()
            } else {
                if (withPulse) triggerCenterPulse('pause')
                pauseSync()
            }
        },
        [streamError, revealControls, triggerCenterPulse, playSync, pauseSync]
    )

    const seekRelative = useCallback(
        (deltaSeconds: number, showRipple = true) => {
            const v = videoRef.current
            if (!v) return
            const dur =
                Number.isFinite(v.duration) && v.duration > 0 ? v.duration : durationRef.current
            const maxTime = dur > 0 ? dur : Number.MAX_SAFE_INTEGER
            const next = Math.max(0, Math.min(maxTime, (v.currentTime || 0) + deltaSeconds))
            v.currentTime = next
            setCurrentTime(next)
            currentTimeRef.current = next
            revealControls()
            if (showRipple) {
                triggerSeekPulse(deltaSeconds < 0 ? 'left' : 'right', Math.abs(deltaSeconds))
            }
        },
        [revealControls, triggerSeekPulse]
    )

    const updateVolume = useCallback(
        (nextVol: number) => {
            const v = videoRef.current
            const clamped = Math.max(0, Math.min(1, Math.round(nextVol * 100) / 100))
            setVolume(clamped)
            volumeRef.current = clamped
            if (v) {
                v.volume = clamped
                if (clamped === 0) {
                    v.muted = true
                    setIsMuted(true)
                    mutedRef.current = true
                    userExplicitlyMutedRef.current = true
                } else if (v.muted) {
                    v.muted = false
                    setIsMuted(false)
                    mutedRef.current = false
                    userExplicitlyMutedRef.current = false
                    setAutoplayMutedFallback(false)
                }
            }
            try {
                localStorage.setItem('meophim_volume', String(clamped))
                localStorage.setItem('meophim_muted', String(clamped === 0))
            } catch {
                // ignore
            }
            revealControls()
        },
        [revealControls]
    )

    const toggleMute = useCallback(() => {
        const v = videoRef.current
        if (!v) return
        const nextMuted = !(v.muted || mutedRef.current)
        v.muted = nextMuted
        setIsMuted(nextMuted)
        mutedRef.current = nextMuted
        userExplicitlyMutedRef.current = nextMuted
        if (!nextMuted) {
            setAutoplayMutedFallback(false)
            if (v.volume === 0) {
                v.volume = 0.6
                setVolume(0.6)
                volumeRef.current = 0.6
            }
        }
        try {
            localStorage.setItem('meophim_muted', String(nextMuted))
        } catch {
            // ignore
        }
        revealControls()
    }, [revealControls])

    const unmuteFromBanner = useCallback(() => {
        const v = videoRef.current
        if (!v) return
        v.muted = false
        if (v.volume === 0) {
            v.volume = 1
            setVolume(1)
            volumeRef.current = 1
        }
        setIsMuted(false)
        mutedRef.current = false
        userExplicitlyMutedRef.current = false
        setAutoplayMutedFallback(false)
        try {
            localStorage.setItem('meophim_muted', 'false')
        } catch {
            // ignore
        }
        if (v.paused && !streamError && !externalPausedRef.current) {
            v.play()
                .then(() => setIsPlaying(true))
                .catch(() => {})
        }
        revealControls()
    }, [streamError, revealControls])

    const toggleFullscreen = useCallback(() => {
        const box = containerRef.current as any
        const v = videoRef.current as any
        if (!box && !v) return

        // 1. If currently in Pseudo-Fullscreen, exit it
        if (isPseudoFullscreen) {
            setIsPseudoFullscreen(false)
            revealControls()
            return
        }

        // 2. If currently in Native Fullscreen, exit it
        if (document.fullscreenElement || (document as any).webkitFullscreenElement) {
            if (document.exitFullscreen) {
                document.exitFullscreen().catch(() => {})
            } else if ((document as any).webkitExitFullscreen) {
                ;(document as any).webkitExitFullscreen()
            }
            setIsFullscreen(false)
            revealControls()
            return
        }

        // 3. iPhone / non-container-fullscreen handling:
        // On iPhone Safari, HTMLDivElement does not support requestFullscreen/webkitRequestFullscreen.
        // Calling v.webkitEnterFullscreen() pops native iOS QuickTime and blows away custom controls,
        // episode switcher, subtitles, and watermark. Use Pseudo-Fullscreen instead!
        const isIPhone =
            typeof navigator !== 'undefined' && /iPhone|iPod/i.test(navigator.userAgent || '')
        const supportsContainerFs = Boolean(
            box &&
                (typeof box.requestFullscreen === 'function' ||
                    typeof box.webkitRequestFullscreen === 'function')
        )

        if (isIPhone || !supportsContainerFs) {
            setIsPseudoFullscreen(true)
        } else if (box?.requestFullscreen) {
            box.requestFullscreen().catch(() => {
                // If container requestFullscreen fails, fallback to Pseudo-Fullscreen!
                setIsPseudoFullscreen(true)
            })
        } else if (box?.webkitRequestFullscreen) {
            try {
                box.webkitRequestFullscreen()
            } catch {
                setIsPseudoFullscreen(true)
            }
        } else {
            setIsPseudoFullscreen(true)
        }
        revealControls()
    }, [isPseudoFullscreen, revealControls])

    const togglePiP = useCallback(async () => {
        const v = videoRef.current as any
        if (!v) return
        try {
            if (document.pictureInPictureElement) {
                await document.exitPictureInPicture()
            } else if (v.requestPictureInPicture) {
                await v.requestPictureInPicture()
            } else if (v.webkitSetPresentationMode) {
                const mode =
                    v.webkitPresentationMode === 'picture-in-picture'
                        ? 'inline'
                        : 'picture-in-picture'
                v.webkitSetPresentationMode(mode)
            }
        } catch {
            // ignore unsupported PiP
        }
        revealControls()
    }, [revealControls])

    const handleQualitySelect = useCallback(
        (levelIdx: number) => {
            setCurrentQuality(levelIdx)
            const hls = hlsRef.current
            if (hls) {
                if (levelIdx === -1) {
                    hls.currentLevel = -1
                } else if (levelIdx >= 0 && levelIdx < (hls.levels?.length || 0)) {
                    hls.currentLevel = levelIdx
                    const chosen = hls.levels[levelIdx]
                    if (chosen?.height) setActiveLevelHeight(chosen.height)
                }
            }
            revealControls()
        },
        [revealControls]
    )

    const handleSpeedSelect = useCallback(
        (rate: number) => {
            setPlaybackRate(rate)
            playbackRateRef.current = rate
            if (videoRef.current) {
                videoRef.current.playbackRate = rate
            }
            revealControls()
        },
        [revealControls]
    )

    const handleSubtitleSelect = useCallback(
        (idx: number) => {
            setActiveSubtitleIdx(idx)
            const v = videoRef.current
            if (v) {
                for (let i = 0; i < v.textTracks.length; i++) {
                    v.textTracks[i].mode = i === idx ? 'hidden' : 'disabled'
                }
            }
            if (idx < 0) setActiveCueText('')
            revealControls()
        },
        [revealControls]
    )

    const isActiveServerExternal = Boolean(
        activeServer &&
            (activeServer.stream_type === 'external_api' ||
                activeServer.server_type === 'external_api' ||
                activeServer.requires_resolve ||
                activeServer.resolve_url ||
                activeServer.playback_url?.includes('/resolve-node/'))
    )
    const activeNativeCandidate = (
        activeServer?.m3u8_url ||
        activeServer?.hls_url ||
        ''
    ).trim()
    const activeRawBase = (
        resolvedExternalUrl && isActiveServerExternal
            ? resolvedExternalUrl
            : activeServer?.playback_url || ''
    ).trim()
    const activeCurrentType =
        resolvedExternalType && isActiveServerExternal
            ? resolvedExternalType
            : activeServer?.stream_type
    const activeRawUrl =
        activeNativeCandidate && (!activeRawBase || isEmbedStreamUrl(activeRawBase, activeCurrentType))
            ? activeNativeCandidate
            : activeRawBase
    const activeExtractedUrl = extractM3u8FromUrl(activeRawUrl)
    const activePlaybackTarget = activeExtractedUrl || activeRawUrl
    const hasDirectNativeStream =
        isNativeHlsOrMp4Url(activePlaybackTarget) ||
        isNativeHlsOrMp4Url(activeNativeCandidate)
    const isEmbedActive = !hasDirectNativeStream && isEmbedStreamUrl(activePlaybackTarget, activeCurrentType)
    const safeEmbedPlaybackUrl = isEmbedActive ? sanitizeHttpUrl(activePlaybackTarget, true) : ''

    // Unified 11s buffering/stall recovery watchdog for both hls.js and native playback
    useEffect(() => {
        if (
            !isBuffering ||
            streamError ||
            isEmbedActive ||
            isPrerollActive ||
            userPausedRef.current ||
            externalPausedRef.current
        ) {
            return
        }
        const stallTimer = setTimeout(() => {
            if (typeof document !== 'undefined' && document.hidden) return
            if (
                userPausedRef.current ||
                externalPausedRef.current ||
                isPrerollActiveRef.current
            ) {
                return
            }
            const v = videoRef.current
            if (v && !v.paused && v.readyState >= 3) {
                setIsBuffering(false)
                return
            }
            // If the video is paused (e.g. autoplay was blocked by browser policy, or waiting for user tap),
            // it is NOT a network or server stall. Clear buffering spinner so the center Play button is visible.
            if (v && v.paused) {
                setIsBuffering(false)
                return
            }
            console.warn('[MeoPhimPlayer StallWatchdog]', {
                serverId: activeServer?.id,
                serverLabel: activeServer?.label,
                readyState: v?.readyState,
                currentTime: v?.currentTime,
            })
            if (escalateProxyFallbackRef.current?.('BUFFER_STALL_WATCHDOG_11S')) {
                return
            }
            const switched = attemptServerFailover()
            if (!switched) {
                setIsBuffering(false)
                setStreamError(
                    normalizedServers.length > 1
                        ? 'Luồng phát bị treo quá lâu. Vui lòng thử lại hoặc đổi máy chủ.'
                        : 'Luồng phát bị treo quá lâu. Vui lòng bấm Thử lại.'
                )
                onAllServersFailed?.(currentTimeRef.current)
            }
        }, 11000)
        return () => clearTimeout(stallTimer)
    }, [
        isBuffering,
        streamError,
        isEmbedActive,
        isPrerollActive,
        activeServer?.id,
        activeServer?.label,
        attemptServerFailover,
        normalizedServers.length,
        onAllServersFailed,
    ])

    // Keyboard shortcuts (Desktop)
    useEffect(() => {
        if (typeof window === 'undefined' || isEmbedActive) return
        const isInteractiveEl = (el: HTMLElement | null): boolean => {
            if (!el) return false
            const tag = el.tagName
            if (
                tag === 'INPUT' ||
                tag === 'TEXTAREA' ||
                tag === 'SELECT' ||
                tag === 'BUTTON' ||
                tag === 'A' ||
                el.isContentEditable
            ) {
                return true
            }
            return Boolean(el.closest && el.closest('[contenteditable="true"]'))
        }
        const onKeyDown = (e: KeyboardEvent) => {
            const target = e.target as HTMLElement | null
            const activeEl = document.activeElement as HTMLElement | null
            if (isInteractiveEl(target) || isInteractiveEl(activeEl)) {
                return
            }

            if (
                ['Space', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.code)
            ) {
                e.preventDefault()
            }

            switch (e.code) {
                case 'Space':
                case 'KeyK':
                    if (!isViewerLockedRef.current) {
                        togglePlay(true)
                    }
                    break
                case 'KeyF':
                    toggleFullscreen()
                    break
                case 'KeyM':
                    toggleMute()
                    break
                case 'ArrowLeft':
                case 'KeyJ':
                    if (!isViewerLockedRef.current) {
                        seekRelative(-10, true)
                    }
                    break
                case 'ArrowRight':
                case 'KeyL':
                    if (!isViewerLockedRef.current) {
                        seekRelative(10, true)
                    }
                    break
                case 'ArrowUp':
                    updateVolume((videoRef.current?.volume ?? volumeRef.current) + 0.1)
                    break
                case 'ArrowDown':
                    updateVolume((videoRef.current?.volume ?? volumeRef.current) - 0.1)
                    break
                case 'Escape':
                    setShowSettings(false)
                    break
                default:
                    break
            }
        }
        window.addEventListener('keydown', onKeyDown)
        return () => window.removeEventListener('keydown', onKeyDown)
    }, [isEmbedActive, togglePlay, toggleFullscreen, toggleMute, seekRelative, updateVolume])

    // Timeline scrubbing helpers
    const calcTimeAtClientX = useCallback((clientX: number): number => {
        const el = timelineRef.current
        const dur = durationRef.current
        if (!el || !Number.isFinite(dur) || dur <= 0) return 0
        const rect = el.getBoundingClientRect()
        if (!rect.width) return 0
        const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width))
        return ratio * dur
    }, [])

    const startScrubbing = useCallback(
        (initialClientX: number, pointerIdOrTouch?: number | boolean) => {
            if (
                !videoRef.current ||
                !Number.isFinite(durationRef.current) ||
                durationRef.current <= 0
            ) {
                return
            }

            if (scrubCleanupRef.current) {
                scrubCleanupRef.current()
                scrubCleanupRef.current = null
            }

            isScrubbingRef.current = true
            setIsScrubbing(true)
            const firstTime = calcTimeAtClientX(initialClientX)
            setScrubTime(firstTime)
            videoRef.current.currentTime = firstTime
            setCurrentTime(firstTime)
            currentTimeRef.current = firstTime

            let lastSeekApply = Date.now()

            const applyMove = (clientX: number) => {
                const next = calcTimeAtClientX(clientX)
                setScrubTime(next)
                const now = Date.now()
                if (now - lastSeekApply > 75 && videoRef.current) {
                    lastSeekApply = now
                    videoRef.current.currentTime = next
                    setCurrentTime(next)
                    currentTimeRef.current = next
                }
            }

            const finish = (clientX?: number) => {
                isScrubbingRef.current = false
                setIsScrubbing(false)
                if (scrubCleanupRef.current) {
                    scrubCleanupRef.current()
                    scrubCleanupRef.current = null
                }
                if (typeof clientX === 'number' && videoRef.current) {
                    const finalTime = calcTimeAtClientX(clientX)
                    videoRef.current.currentTime = finalTime
                    setCurrentTime(finalTime)
                    currentTimeRef.current = finalTime
                }
                revealControls()
            }

            // Universal Pointer Event Handlers
            const onPointerMove = (ev: PointerEvent) => {
                applyMove(ev.clientX)
            }
            const onPointerUp = (ev: PointerEvent) => {
                finish(ev.clientX)
            }
            const onCancel = () => {
                finish()
            }

            // Fallbacks for older touch/mouse event sequences
            const onTouchMove = (ev: TouchEvent) => {
                if (ev.touches?.[0]) applyMove(ev.touches[0].clientX)
            }
            const onTouchEnd = (ev: TouchEvent) => {
                finish(ev.changedTouches?.[0]?.clientX)
            }
            const onMouseMove = (ev: MouseEvent) => {
                applyMove(ev.clientX)
            }
            const onMouseUp = (ev: MouseEvent) => {
                finish(ev.clientX)
            }

            const cleanup = () => {
                window.removeEventListener('pointermove', onPointerMove)
                window.removeEventListener('pointerup', onPointerUp)
                window.removeEventListener('pointercancel', onCancel)
                window.removeEventListener('touchmove', onTouchMove)
                window.removeEventListener('touchend', onTouchEnd)
                window.removeEventListener('touchcancel', onTouchEnd)
                window.removeEventListener('mousemove', onMouseMove)
                window.removeEventListener('mouseup', onMouseUp)
                window.removeEventListener('blur', onCancel)
                document.removeEventListener('visibilitychange', onCancel)
            }
            scrubCleanupRef.current = cleanup

            // Attach Pointer Events
            window.addEventListener('pointermove', onPointerMove, { passive: true })
            window.addEventListener('pointerup', onPointerUp)
            window.addEventListener('pointercancel', onCancel)

            // Defensive fallbacks for older touch/mouse
            window.addEventListener('touchmove', onTouchMove, { passive: true })
            window.addEventListener('touchend', onTouchEnd)
            window.addEventListener('touchcancel', onTouchEnd)
            window.addEventListener('mousemove', onMouseMove)
            window.addEventListener('mouseup', onMouseUp)

            // Safety release on lost focus / tab switch
            window.addEventListener('blur', onCancel)
            document.addEventListener('visibilitychange', onCancel)
        },
        [calcTimeAtClientX, revealControls]
    )

    const handleTimelineMouseMove = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
        const el = timelineRef.current
        const dur = durationRef.current
        if (!el || !Number.isFinite(dur) || dur <= 0) return
        const rect = el.getBoundingClientRect()
        if (!rect.width) return
        const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
        setHoverPercent(ratio * 100)
        setHoverTime(ratio * dur)
        setIsHoveringTimeline(true)
    }, [])

    // Stage click (NO 200ms setTimeout — preserves synchronous user gesture!)
    const handleStageClick = useCallback(() => {
        if (showSettingsRef.current) {
            setShowSettings(false)
            return
        }

        togglePlay(true)
    }, [togglePlay])

    const handleStageDoubleClick = useCallback(
        (e: React.MouseEvent<HTMLDivElement>) => {
            const box = containerRef.current
            if (!box) return
            const rect = box.getBoundingClientRect()
            const relX = (e.clientX - rect.left) / Math.max(1, rect.width)

            if (relX < 0.20) {
                seekRelative(-10, true)
            } else if (relX > 0.80) {
                seekRelative(10, true)
            } else {
                toggleFullscreen()
            }
        },
        [seekRelative, toggleFullscreen]
    )

    // Touch gestures for mobile
    const handleStageTouchStart = useCallback((e: React.TouchEvent<HTMLDivElement>) => {
        if (e.touches?.[0]) {
            touchStartRef.current = {
                x: e.touches[0].clientX,
                y: e.touches[0].clientY,
                time: Date.now(),
            }
        }
    }, [])

    const handleStageTouchEnd = useCallback(
        (e: React.TouchEvent<HTMLDivElement>) => {
            const touch = e.changedTouches?.[0]
            const box = containerRef.current
            if (!touch || !box) return

            const dx = Math.abs(touch.clientX - touchStartRef.current.x)
            const dy = Math.abs(touch.clientY - touchStartRef.current.y)
            if (dx > 20 || dy > 20) return

            if (showSettingsRef.current) {
                setShowSettings(false)
                return
            }

            const rect = box.getBoundingClientRect()
            const relX = (touch.clientX - rect.left) / Math.max(1, rect.width)
            const isLeft = relX < 0.20
            const isRight = relX > 0.80
            const isCenter = !isLeft && !isRight
            const now = Date.now()

            // Double-tap left/right to seek ±10s
            if (now - lastTapRef.current.time < 300 && (isLeft || isRight)) {
                if (clickDelayTimerRef.current) {
                    clearTimeout(clickDelayTimerRef.current)
                    clickDelayTimerRef.current = null
                }
                lastTapRef.current = { time: 0, x: 0 }
                seekRelative(isLeft ? -10 : 10, true)
                return
            }

            lastTapRef.current = { time: now, x: relX }

            // When video is paused and user taps center stage, play DIRECTLY (synchronous iOS gesture!)
            // Note: e.preventDefault() is removed to preserve mobile browser User Activation Token chain!
            const v = videoRef.current
            if ((!isPlayingRef.current || (v && v.paused)) && isCenter && !streamError) {
                if (clickDelayTimerRef.current) {
                    clearTimeout(clickDelayTimerRef.current)
                    clickDelayTimerRef.current = null
                }
                togglePlay(true)
                return
            }

            if (isCenter) {
                setShowControls((prev) => {
                    const next = !prev
                    if (next) scheduleControlsHide()
                    else clearHideTimer()
                    return next
                })
                return
            }

            if (clickDelayTimerRef.current) clearTimeout(clickDelayTimerRef.current)
            clickDelayTimerRef.current = setTimeout(() => {
                clickDelayTimerRef.current = null
                setShowControls((prev) => {
                    const next = !prev
                    if (next) scheduleControlsHide()
                    else clearHideTimer()
                    return next
                })
            }, 230)
        },
        [seekRelative, streamError, togglePlay, scheduleControlsHide, clearHideTimer]
    )

    const retryPlayback = useCallback(() => {
        failedServerIdsRef.current.clear()
        onResetFailedServers?.()
        setStreamError(null)
        setResolvedExternal({ key: '', url: '', type: '' })
        setRetryNonce((n) => n + 1)
    }, [onResetFailedServers])

    const showUnmuteBanner =
        !isEmbedActive &&
        !streamError &&
        isPlaying &&
        isMuted &&
        (autoplayMutedFallback || !userExplicitlyMutedRef.current)

    return {
        // Refs
        containerRef,
        videoRef,
        hlsRef,
        timelineRef,
        nativeDirectFallbackRef,
        currentTimeRef,
        durationRef,
        volumeRef,
        mutedRef,
        isPlayingRef,
        isScrubbingRef,
        showSettingsRef,
        userPausedRef,
        externalPausedRef,
        clearWatchdogRef,

        // Server state
        normalizedServers,
        activeServer,
        activePlaybackTarget,
        hasDirectNativeStream,
        isEmbedActive,
        safeEmbedPlaybackUrl,
        handleSelectServer,
        attemptServerFailover,
        retryPlayback,

        // Playback state & setters
        isPlaying,
        setIsPlaying,
        isBuffering,
        setIsBuffering,
        currentTime,
        setCurrentTime,
        duration,
        setDuration,
        bufferedEnd,
        setBufferedEnd,
        volume,
        setVolume,
        isMuted,
        setIsMuted,
        autoplayMutedFallback,
        showUnmuteBanner,
        playbackRate,
        isFullscreen,
        isPseudoFullscreen,
        setIsPseudoFullscreen,
        streamError,
        setStreamError,

        // Quality & Subtitles
        qualities,
        currentQuality,
        activeLevelHeight,
        safeSubtitles,
        activeSubtitleIdx,
        activeCueText,
        handleQualitySelect,
        handleSpeedSelect,
        handleSubtitleSelect,

        // UI & Animations
        showControls,
        setShowControls,
        showSettings,
        setShowSettings,
        setIsHoveringDock,
        isScrubbing,
        scrubTime,
        isHoveringTimeline,
        setIsHoveringTimeline,
        hoverTime,
        hoverPercent,
        centerPulse,
        seekPulse,
        serverToast,

        // Actions
        clearHideTimer,
        scheduleControlsHide,
        revealControls,
        togglePlay,
        playSync,
        pauseSync,
        seekRelative,
        updateVolume,
        toggleMute,
        unmuteFromBanner,
        toggleFullscreen,
        togglePiP,
        startScrubbing,
        handleTimelineMouseMove,
        handleStageClick,
        handleStageDoubleClick,
        handleStageTouchStart,
        handleStageTouchEnd,
    }
}

export default useCinemaPlayerEngine
