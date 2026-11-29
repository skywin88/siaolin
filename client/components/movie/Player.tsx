import React, { FunctionComponent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useRouter } from 'next/router'
import { baseUrl, FALLBACK_POSTER, useSiteConfig } from 'utils'
import { cdnAssetUrl, cdnStreamUrl } from 'lib/cdn'
import {
    CheckCircle2,
    Crown,
    X,
} from 'lucide-react'
import {
    AdItem,
    isSafeCreativeMediaType,
    sanitizeSafeAdUrl,
    useAds,
} from 'contexts/AdContext'
import AdVideoOverlay, { LinearAdKind } from 'components/shared/AdVideoOverlay'
import MeoPhimCinemaPlayer, {
    CinemaPlayerHandle,
    CinemaServerOption,
    CinemaSubtitleTrack,
    formatCinemaTime,
} from './MeoPhimCinemaPlayer'
import { isEmbedStreamUrl } from 'hooks/useCinemaPlayerEngine'
import {
    DEVTOOLS_LOCKDOWN_EVENT,
    DEVTOOLS_UNLOCK_EVENT,
    executeLockdownSideEffects,
    isDevToolsExempt,
    isDevToolsShortcutEvent,
} from 'utils/antiDevtoolsCore'

export type SubtitleTrack = CinemaSubtitleTrack

const LINEAR_AD_MEDIA_TYPES = new Set<string>([
    'vast_xml',
    'vast',
    'html',
    'custom_html',
    'script',
    'iframe',
    'lottie',
    'video',
    'image',
    'animated_image',
    'native_card',
])

export const isPlayableLinearAd = (ad?: AdItem | null): ad is AdItem => {
    if (!ad || !ad._id || ad.is_active === false) return false
    if (!isSafeCreativeMediaType(ad.media_type)) return false
    const mType = String(ad.media_type || 'image').trim().toLowerCase()
    if (!LINEAR_AD_MEDIA_TYPES.has(mType)) return false

    if (mType === 'native_card') {
        return Boolean(
            ad.title ||
                sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true }) ||
                sanitizeSafeAdUrl(ad.target_url, { allowLocalMedia: true, allowRelativePath: true })
        )
    }
    if (mType === 'vast_xml' || mType === 'vast') {
        return Boolean(
            sanitizeSafeAdUrl(ad.vast_url, { allowLocalMedia: false }) ||
                sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true }) ||
                (ad.html_content && ad.html_content.trim()) ||
                ad.title
        )
    }
    if (mType === 'html' || mType === 'custom_html' || mType === 'script') {
        return Boolean(
            (ad.html_content && ad.html_content.trim()) ||
                sanitizeSafeAdUrl(ad.script_url, { allowLocalMedia: false }) ||
                sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true }) ||
                sanitizeSafeAdUrl(ad.p_frame_url, { allowLocalMedia: true, allowRelativePath: true }) ||
                (ad.media_url && /<[a-z][\s\S]*>/i.test(ad.media_url))
        )
    }
    if (mType === 'iframe' || mType === 'lottie') {
        return Boolean(
            sanitizeSafeAdUrl(ad.p_frame_url, { allowLocalMedia: true, allowRelativePath: true }) ||
                sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true }) ||
                sanitizeSafeAdUrl(ad.target_url, { allowLocalMedia: true, allowRelativePath: true }) ||
                (ad.html_content && ad.html_content.trim())
        )
    }
    // video, image, animated_image
    return Boolean(sanitizeSafeAdUrl(ad.media_url, { allowLocalMedia: true }))
}

export interface PlayerProps {
    url?: string
    hlsUrl?: string
    streamType?: 'hls' | 'embed' | 'mp4' | string
    servers?: CinemaServerOption[]
    activeServerId?: string
    failedServerIds?: string[]
    onServerChange?: (serverId: string, currentTime: number, isAutoFailover?: boolean) => void
    onServerFailed?: (serverId: string) => void
    onResetFailedServers?: () => void
    movieTitle?: string
    episodeLabel?: string
    poster?: string
    movieId?: string
    movieSlug?: string
    episodeId?: string
    episodeSlug?: string
    episodeSeason?: number
    episodeNumber?: number
    audioType?: string
    forceResetSeek?: boolean
    token?: string
    subtitles?: SubtitleTrack[]
    useAdBlockProxy?: boolean
    initialSeekTime?: number
    outroStart?: number
    theaterMode?: boolean
    onToggleTheaterMode?: () => void
    onEndedEpisode?: () => void
    hasNextEpisode?: boolean
    onAutoSwitchServer?: (currentTime?: number) => void | boolean
    onErrorFallback?: () => void
    genres?: string | string[]
    onTimeUpdate?: (currentTime: number) => void
    streamStatus?: string
    trailerUrl?: string
    onOpenTrailer?: () => void
    /** Optional extra overlay rendered INSIDE the fullscreen player container (Phase 4 monetization slot) */
    adOverlaySlot?: React.ReactNode
    /** Optional flag to disable linear pre-roll ads (e.g., Watch Together synchronized rooms) */
    disablePreroll?: boolean
    /** Optional Watch Together sync controller (strictly opt-in; no effect on normal /movie/[id]) */
    syncController?: {
        controlRef?: React.MutableRefObject<CinemaPlayerHandle | null>
        onPlayStateChange?: (playing: boolean) => void
        disableMidroll?: boolean
        prerollOnceKey?: string
        disableResumePrompt?: boolean
        isViewerLocked?: boolean
        initialIsPlaying?: boolean
    }
}

const getDeviceCategory = (): 'mobile' | 'tablet' | 'desktop' | 'smart_tv' => {
    if (typeof window === 'undefined' || typeof navigator === 'undefined') return 'desktop'
    const ua = (navigator.userAgent || '').toLowerCase()
    if (/smart-tv|smarttv|googletv|appletv|hbbtv|netcast|viera|tizen|webos/.test(ua))
        return 'smart_tv'
    if (
        /ipad|tablet|playbook|silk/.test(ua) ||
        (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
    )
        return 'tablet'
    if (
        /mobile|android|iphone|ipod|blackberry|iemobile|opera mini/.test(ua) ||
        (window.innerWidth <= 768 && ('ontouchstart' in window || navigator.maxTouchPoints > 0))
    )
        return 'mobile'
    return 'desktop'
}

const Player: FunctionComponent<PlayerProps> = ({
    url = '',
    hlsUrl,
    streamType,
    servers,
    activeServerId,
    failedServerIds,
    onServerChange,
    onServerFailed,
    onResetFailedServers,
    movieTitle,
    episodeLabel,
    poster,
    movieId = 'default',
    movieSlug,
    episodeId,
    episodeSlug,
    episodeSeason = 1,
    episodeNumber = 1,
    audioType = '',
    forceResetSeek = false,
    token,
    subtitles = [],
    initialSeekTime = 0,
    outroStart,
    theaterMode = false,
    onToggleTheaterMode,
    onEndedEpisode,
    hasNextEpisode,
    onAutoSwitchServer,
    onErrorFallback,
    onTimeUpdate,
    streamStatus,
    trailerUrl,
    onOpenTrailer,
    adOverlaySlot: externalAdOverlaySlot,
    disablePreroll = false,
    syncController,
}) => {
    const router = useRouter()
    const { config: siteConfig } = useSiteConfig()
    const emergencyModeRef = useRef<boolean>(Boolean(siteConfig?.emergency_mode))
    emergencyModeRef.current = Boolean(siteConfig?.emergency_mode)

    const sendTelemetryBeacon = useCallback((endpoint: string, payloadObj: Record<string, any>) => {
        const payload = JSON.stringify(payloadObj)
        let sent = false
        if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
            try {
                sent = navigator.sendBeacon(
                    endpoint,
                    new Blob([payload], { type: 'application/json' })
                )
            } catch {
                sent = false
            }
        }
        if (!sent) {
            fetch(endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: payload,
                keepalive: true,
            }).catch(() => {})
        }
    }, [])

    // Imperative handle into MeoPhimCinemaPlayer so Skip Ad resumes synchronously inside user gesture
    const internalCinemaControlRef = useRef<CinemaPlayerHandle | null>(null)
    const cinemaControlRef = syncController?.controlRef || internalCinemaControlRef

    // Anti-DevTools Lockdown State
    const [isDevToolsLocked, setIsDevToolsLocked] = useState<boolean>(false)

    // Playback & Telemetry Refs
    const sessionIdRef = useRef<string>(Math.random().toString(36).substring(2))
    const watchAccumulatorRef = useRef<number>(0)
    const viewTelemetrySentRef = useRef<boolean>(false)
    const milestonesSentRef = useRef<{ [key: number]: boolean }>({})
    const lastSavedProgressRef = useRef<{ time: number; season: number; ep: number }>({
        time: -1,
        season: -1,
        ep: -1,
    })
    const lastKnownTimeRef = useRef<number>(0)
    const durationRef = useRef<number>(0)
    const movieIdRef = useRef<string>(movieId)
    movieIdRef.current = movieId
    const episodeNumberRef = useRef<number>(episodeNumber)
    episodeNumberRef.current = episodeNumber
    const exitBeaconSentRef = useRef<boolean>(false)

    const [isPlaying, setIsPlaying] = useState<boolean>(false)
    const isPlayingRef = useRef<boolean>(false)
    const [isBuffering, setIsBuffering] = useState<boolean>(false)
    const isBufferingRef = useRef<boolean>(false)
    const smartWatchSecondsRef = useRef<number>(0)
    const [currentTime, setCurrentTime] = useState<number>(0)
    const [resumePrompt, setResumePrompt] = useState<number | null>(null)
    const [manualSeekOverride, setManualSeekOverride] = useState<number | undefined>(undefined)

    // Next Episode Countdown & End-of-series notice
    const [nextEpCountdown, setNextEpCountdown] = useState<number | null>(null)
    const cancelledNextEpRef = useRef<boolean>(false)
    const [isEndOfSeriesNotice, setIsEndOfSeriesNotice] = useState<boolean>(false)

    // Batched VIP-aware Advertisements from AdContext (ZERO duplicate player ad fetches)
    const { getAdsForPosition, adsEnabled, markDismissed } = useAds()

    const hasPlayableLinearCreative = useCallback(
        (ad?: AdItem | null): ad is AdItem => isPlayableLinearAd(ad),
        []
    )

    const prerollAd = useMemo(
        () => getAdsForPosition('player_preroll').find(hasPlayableLinearCreative) || null,
        [getAdsForPosition, hasPlayableLinearCreative]
    )
    const midrollAd = useMemo(
        () => getAdsForPosition('player_midroll').find(hasPlayableLinearCreative) || null,
        [getAdsForPosition, hasPlayableLinearCreative]
    )
    const postrollAd = useMemo(
        () => getAdsForPosition('player_postroll').find(hasPlayableLinearCreative) || null,
        [getAdsForPosition, hasPlayableLinearCreative]
    )
    const overlayAd = useMemo(
        () => getAdsForPosition('player_overlay')[0] || null,
        [getAdsForPosition]
    )
    const pauseAd = useMemo(
        () => getAdsForPosition('player_pause')[0] || null,
        [getAdsForPosition]
    )

    const [activeLinearKind, setActiveLinearKind] = useState<LinearAdKind | null>(null)
    const [isPrerollWarmup, setIsPrerollWarmup] = useState<boolean>(false)
    const [pauseAdDismissed, setPauseAdDismissed] = useState<boolean>(false)
    const [overlayClosed, setOverlayClosed] = useState<boolean>(false)
    const midrollTriggeredRef = useRef<boolean>(false)
    const prerollTriggeredKeyRef = useRef<string>('')

    const isPlayingPreroll = activeLinearKind === 'preroll'
    const isPlayingMidroll = activeLinearKind === 'midroll'
    const isPlayingPostroll = activeLinearKind === 'postroll'

    const normalizedSeason = episodeSeason && episodeSeason > 0 ? episodeSeason : 1
    const storageKey =
        normalizedSeason > 1
            ? `watch_progress_${movieId}_s${normalizedSeason}_ep_${episodeNumber}`
            : `watch_progress_${movieId}_ep_${episodeNumber}`

    // Resolve servers exclusively for <MeoPhimCinemaPlayer /> (strictly active Admin ServerNodes)
    const resolvedServers = useMemo<CinemaServerOption[]>(() => {
        if (servers && servers.length > 0) {
            return servers
                .filter(
                    (s) =>
                        s &&
                        s.is_active !== false &&
                        (Boolean(s?.playback_url || s?.m3u8_url || s?.hls_url || s?.embed_url || s?.resolve_url || s?.requires_resolve) ||
                            s?.stream_type === 'external_api' ||
                            s?.server_type === 'external_api')
                )
                .map((s) => {
                    const directHls = (s.m3u8_url || s.hls_url || '').trim()
                    const rawPlayback = (s.playback_url || s.embed_url || '').trim()
                    const chosenPlayback =
                        directHls && (!rawPlayback || isEmbedStreamUrl(rawPlayback, s.stream_type))
                            ? directHls
                            : rawPlayback || directHls
                    return {
                        ...s,
                        playback_url: chosenPlayback ? cdnStreamUrl(chosenPlayback) : '',
                        m3u8_url: s.m3u8_url ? cdnStreamUrl(s.m3u8_url) : undefined,
                        hls_url: s.hls_url ? cdnStreamUrl(s.hls_url) : undefined,
                    }
                })
        }
        const fallbackUrl = (hlsUrl || url || '').trim()
        if (!fallbackUrl) return []
        return [
            {
                id: activeServerId || 'server-1',
                label: 'Server 1',
                display_badge: 'VIP',
                playback_url: cdnStreamUrl(fallbackUrl),
                stream_type: streamType,
            },
        ]
    }, [servers, hlsUrl, url, activeServerId, streamType])

    // Initial seek time from prop or localStorage
    const resolvedInitialSeek = useMemo(() => {
        if (typeof manualSeekOverride === 'number' && manualSeekOverride >= 0) {
            return manualSeekOverride
        }
        if (forceResetSeek) return 0
        if (initialSeekTime && initialSeekTime > 0) return initialSeekTime
        if (typeof window !== 'undefined' && storageKey) {
            try {
                const raw = localStorage.getItem(storageKey)
                const parsed = raw ? parseFloat(raw) : 0
                if (Number.isFinite(parsed) && parsed > 5) return parsed
            } catch {
                // ignore
            }
        }
        return 0
    }, [initialSeekTime, manualSeekOverride, forceResetSeek, storageKey])

    const getAuthToken = useCallback(() => {
        if (token) return token
        if (typeof window === 'undefined') return ''
        try {
            const u = localStorage.getItem('userInfo')
            if (u) {
                const parsed = JSON.parse(u)
                if (parsed?.token) return parsed.token
            }
            return localStorage.getItem('meophim_admin_token') || ''
        } catch {
            return ''
        }
    }, [token])

    const saveWatchProgress = useCallback(
        (cTime: number, dur: number, force = false) => {
            if (!movieId || movieId === 'default') return
            const cleanCurrent = Math.max(0, Math.floor(cTime))
            const cleanDuration = Math.max(0, Math.floor(dur))

            if (typeof window !== 'undefined' && storageKey) {
                try {
                    if (cleanCurrent > 0 || !localStorage.getItem(storageKey)) {
                        localStorage.setItem(storageKey, String(cleanCurrent))
                    }
                } catch {
                    // ignore
                }
            }

            const authTok = String(getAuthToken() || '').trim()
            if (!authTok) return

            const isCompleted = cleanDuration > 0 && cleanCurrent >= Math.max(0, cleanDuration - 5)
            const minDelta = force || isCompleted ? 2 : 15
            if (
                lastSavedProgressRef.current.season === normalizedSeason &&
                lastSavedProgressRef.current.ep === episodeNumber &&
                Math.abs(lastSavedProgressRef.current.time - cleanCurrent) < minDelta
            ) {
                return
            }
            lastSavedProgressRef.current = {
                time: cleanCurrent,
                season: normalizedSeason,
                ep: episodeNumber,
            }

            fetch(`${baseUrl}/api/movies/${movieId}/progress/`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${authTok}`,
                },
                body: JSON.stringify({
                    season: normalizedSeason,
                    episode_number: episodeNumber,
                    current_time: cleanCurrent,
                    duration: cleanDuration,
                    force: force || isCompleted,
                    completed: isCompleted,
                }),
            }).catch(() => {})
        },
        [movieId, normalizedSeason, episodeNumber, storageKey, getAuthToken]
    )

    const saveWatchProgressRef = useRef(saveWatchProgress)
    saveWatchProgressRef.current = saveWatchProgress

    const sendSmartPlaybackHeartbeat = useCallback(
        (deltaSeconds: number, useKeepalive = false) => {
            if (!movieId || movieId === 'default' || emergencyModeRef.current) return
            const authTok = String(getAuthToken() || '').trim()
            if (!authTok) return
            const clampedDelta = Math.max(1, Math.min(120, Math.round(deltaSeconds)))

            fetch(`${baseUrl}/api/movies/telemetry/playback-heartbeat/`, {
                method: 'POST',
                keepalive: useKeepalive,
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${authTok}`,
                },
                body: JSON.stringify({
                    delta_seconds: clampedDelta,
                    movie_id: movieId,
                    season: normalizedSeason,
                    episode_number: episodeNumber,
                    current_time: Math.max(0, Math.floor(lastKnownTimeRef.current)),
                    duration: Math.max(0, Math.floor(durationRef.current)),
                }),
            }).catch(() => {})
        },
        [movieId, normalizedSeason, episodeNumber, getAuthToken]
    )

    // Smart Heartbeat Loop: tích lũy giây xem thực tế (playing && !isBuffering && tab visible),
    // mỗi đủ 30 giây gửi 1 heartbeat JWT lên /api/movies/telemetry/playback-heartbeat/.
    useEffect(() => {
        if (isPlayingPreroll || isDevToolsLocked || !movieId || movieId === 'default') return
        if (typeof window === 'undefined' || typeof document === 'undefined') return

        const tickInterval = setInterval(() => {
            if (emergencyModeRef.current) return
            if (
                isPlayingRef.current &&
                !isBufferingRef.current &&
                document.visibilityState === 'visible'
            ) {
                smartWatchSecondsRef.current += 1
                if (smartWatchSecondsRef.current >= 30) {
                    const delta = smartWatchSecondsRef.current
                    smartWatchSecondsRef.current = 0
                    sendSmartPlaybackHeartbeat(delta)
                }
            }
        }, 1000)

        return () => {
            clearInterval(tickInterval)
            if (smartWatchSecondsRef.current >= 5) {
                const remaining = smartWatchSecondsRef.current
                smartWatchSecondsRef.current = 0
                sendSmartPlaybackHeartbeat(remaining, true)
            }
        }
    }, [
        movieId,
        normalizedSeason,
        episodeNumber,
        isPlayingPreroll,
        isDevToolsLocked,
        sendSmartPlaybackHeartbeat,
    ])

    // Reset per-episode state
    useEffect(() => {
        setIsPlaying(false)
        isPlayingRef.current = false
        setCurrentTime(0)
        setNextEpCountdown(null)
        cancelledNextEpRef.current = false
        setIsEndOfSeriesNotice(false)
        setResumePrompt(null)
        setManualSeekOverride(undefined)
        setActiveLinearKind(null)
        setIsPrerollWarmup(false)
        setOverlayClosed(false)
        setPauseAdDismissed(false)
        midrollTriggeredRef.current = false
        viewTelemetrySentRef.current = false
        milestonesSentRef.current = {}
        watchAccumulatorRef.current = 0
        smartWatchSecondsRef.current = 0
        lastKnownTimeRef.current = 0
        setIsBuffering(false)
        isBufferingRef.current = false
    }, [movieId, normalizedSeason, episodeNumber])

    useEffect(() => {
        isPlayingRef.current = isPlaying
    }, [isPlaying])

    useEffect(() => {
        isBufferingRef.current = isBuffering
    }, [isBuffering])

    // Fetch backend watch progress if localStorage doesn't have one
    useEffect(() => {
        if (!movieId || movieId === 'default' || initialSeekTime > 5 || forceResetSeek) return
        if (typeof window !== 'undefined' && storageKey) {
            try {
                const raw = localStorage.getItem(storageKey)
                if (raw && parseFloat(raw) > 5) return
            } catch {
                // ignore
            }
        }
        const authTok = getAuthToken()
        if (!authTok) return

        fetch(
            `${baseUrl}/api/movies/${movieId}/progress/?episode=${episodeNumber}&season=${normalizedSeason}`,
            {
                headers: { Authorization: `Bearer ${authTok}` },
            }
        )
            .then((r) => (r.ok ? r.json() : null))
            .then((d) => {
                if (d && d.current_time && d.current_time > 5) {
                    const backendTime = Number(d.current_time)
                    setResumePrompt(backendTime)
                }
            })
            .catch(() => {})
    }, [movieId, normalizedSeason, episodeNumber, initialSeekTime, forceResetSeek, storageKey, getAuthToken])

    // Anti-DevTools F12 Protection (Exempts Admin routes, admin token, or validated bypass)
    useEffect(() => {
        if (typeof window === 'undefined') return
        if (isDevToolsExempt(router?.pathname)) {
            setIsDevToolsLocked(false)
            return
        }

        const lockStream = () => {
            if (isDevToolsExempt(router?.pathname)) return
            if (document.fullscreenElement) {
                document.exitFullscreen().catch(() => {})
            }

            if (executeLockdownSideEffects('player_detected', false, router?.pathname)) {
                setIsDevToolsLocked(true)
                setIsPlaying(false)
            }
        }

        const handleLockdownEvent = () => {
            if (isDevToolsExempt(router?.pathname)) {
                setIsDevToolsLocked(false)
                return
            }
            setIsDevToolsLocked(true)
            setIsPlaying(false)
        }

        const handleUnlockEvent = () => {
            setIsDevToolsLocked(false)
        }

        const handleKey = (e: KeyboardEvent) => {
            if (isDevToolsExempt(router?.pathname)) return
            if (isDevToolsShortcutEvent(e)) {
                e.preventDefault()
                e.stopPropagation()
                lockStream()
            }
        }
        window.addEventListener('keydown', handleKey, true)
        window.addEventListener(DEVTOOLS_LOCKDOWN_EVENT, handleLockdownEvent)
        window.addEventListener(DEVTOOLS_UNLOCK_EVENT, handleUnlockEvent)

        return () => {
            window.removeEventListener('keydown', handleKey, true)
            window.removeEventListener(DEVTOOLS_LOCKDOWN_EVENT, handleLockdownEvent)
            window.removeEventListener(DEVTOOLS_UNLOCK_EVENT, handleUnlockEvent)
        }
    }, [router?.pathname, router?.asPath])

    // Real-View Telemetry, Milestones & Heartbeat
    useEffect(() => {
        if (!isPlaying || isPlayingPreroll || isDevToolsLocked || !movieId || movieId === 'default')
            return

        const secTimer = setInterval(() => {
            watchAccumulatorRef.current += 1
            if (emergencyModeRef.current) return

            if (watchAccumulatorRef.current >= 30 && !viewTelemetrySentRef.current) {
                viewTelemetrySentRef.current = true
                sendTelemetryBeacon(`${baseUrl}/api/movies/telemetry/view/`, {
                    movie_id: movieId,
                    episode_number: episodeNumber,
                    device_type: getDeviceCategory(),
                })
            }

            if (durationRef.current > 0) {
                const pct = (lastKnownTimeRef.current / durationRef.current) * 100
                ;[25, 50, 75, 90].forEach((m) => {
                    if (pct >= m && !milestonesSentRef.current[m]) {
                        milestonesSentRef.current[m] = true
                        sendTelemetryBeacon(`${baseUrl}/api/movies/telemetry/milestone/`, {
                            movie_id: movieId,
                            milestone: m,
                            session_id: sessionIdRef.current,
                        })
                    }
                })
            }
        }, 1000)

        let hbTimer: ReturnType<typeof setTimeout> | null = null
        const scheduleHeartbeat = () => {
            const jitterMs = 120000 + Math.floor((Math.random() - 0.5) * 30000)
            hbTimer = setTimeout(() => {
                const isHidden = typeof document !== 'undefined' && document.hidden === true
                if (!isHidden && !emergencyModeRef.current) {
                    sendTelemetryBeacon(`${baseUrl}/api/movies/telemetry/heartbeat/`, {
                        session_id: sessionIdRef.current,
                        movie_id: movieId,
                        episode_number: episodeNumber,
                        bitrate_kbps: 2500,
                        playing: true,
                        duration_seconds: watchAccumulatorRef.current,
                    })
                }
                scheduleHeartbeat()
            }, jitterMs)
        }
        scheduleHeartbeat()

        return () => {
            clearInterval(secTimer)
            if (hbTimer) clearTimeout(hbTimer)
        }
    }, [
        isPlaying,
        isPlayingPreroll,
        isDevToolsLocked,
        movieId,
        episodeNumber,
        siteConfig?.emergency_mode,
        sendTelemetryBeacon,
    ])

    // Save watch progress periodically & when switching episodes (NEVER fires exit telemetry)
    useEffect(() => {
        if (!movieId || movieId === 'default') return
        const saveInterval = setInterval(() => {
            if (isPlayingRef.current && lastKnownTimeRef.current > 5) {
                saveWatchProgressRef.current(lastKnownTimeRef.current, durationRef.current)
            }
        }, 60000)

        return () => {
            clearInterval(saveInterval)
            if (lastKnownTimeRef.current > 1) {
                saveWatchProgressRef.current(lastKnownTimeRef.current, durationRef.current, true)
            }
        }
    }, [movieId, normalizedSeason, episodeNumber])

    // Fire telemetry/exit/ beacon strictly on actual page unload or leaving the watch page (unmount)
    useEffect(() => {
        if (typeof window === 'undefined') return
        exitBeaconSentRef.current = false

        const sendExitTelemetry = () => {
            if (exitBeaconSentRef.current) return
            const activeMovieId = movieIdRef.current
            if (!activeMovieId || activeMovieId === 'default') return
            if (lastKnownTimeRef.current > 1) {
                saveWatchProgressRef.current(lastKnownTimeRef.current, durationRef.current, true)
            }
            if (emergencyModeRef.current) return
            const watched = watchAccumulatorRef.current
            if (watched <= 0) return
            exitBeaconSentRef.current = true
            const payload = JSON.stringify({
                session_id: sessionIdRef.current,
                movie_id: activeMovieId,
                episode_number: episodeNumberRef.current,
                duration_seconds: watched,
                device_type: getDeviceCategory(),
            })
            const exitUrl = `${baseUrl}/api/movies/telemetry/exit/`
            let sent = false
            if (typeof navigator !== 'undefined' && navigator.sendBeacon) {
                try {
                    sent = navigator.sendBeacon(
                        exitUrl,
                        new Blob([payload], { type: 'application/json' })
                    )
                } catch {
                    sent = false
                }
            }
            if (!sent) {
                fetch(exitUrl, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: payload,
                    keepalive: true,
                }).catch(() => {})
            }
        }

        const handlePageShow = () => {
            exitBeaconSentRef.current = false
        }

        const handleRouteChangeStart = (nextUrl: string) => {
            const currentPath = (window.location.pathname || '').split('?')[0]
            const nextPath = String(nextUrl || '').split('?')[0]
            if (nextPath && nextPath !== currentPath) {
                sendExitTelemetry()
            }
        }

        window.addEventListener('pagehide', sendExitTelemetry)
        window.addEventListener('beforeunload', sendExitTelemetry)
        window.addEventListener('pageshow', handlePageShow)
        router.events?.on('routeChangeStart', handleRouteChangeStart)

        return () => {
            window.removeEventListener('pagehide', sendExitTelemetry)
            window.removeEventListener('beforeunload', sendExitTelemetry)
            window.removeEventListener('pageshow', handlePageShow)
            router.events?.off('routeChangeStart', handleRouteChangeStart)
            sendExitTelemetry()
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [])

    // Trigger pre-roll overlay from batched VIP-aware AdContext — NEVER unmounts <MeoPhimCinemaPlayer>
    useEffect(() => {
        if (disablePreroll || !adsEnabled || !prerollAd) {
            if (activeLinearKind === 'preroll') {
                setActiveLinearKind(null)
            }
            return
        }
        const epKey =
            syncController?.prerollOnceKey || `${movieId}::s${normalizedSeason}::e${episodeNumber}`
        if (prerollTriggeredKeyRef.current !== epKey) {
            prerollTriggeredKeyRef.current = epKey
            setActiveLinearKind('preroll')
        }
    }, [
        disablePreroll,
        adsEnabled,
        prerollAd,
        movieId,
        normalizedSeason,
        episodeNumber,
        activeLinearKind,
        syncController?.prerollOnceKey,
    ])

    // Immediately halt any active linear ad if VIP status or master ad switch disables ads
    useEffect(() => {
        if (!adsEnabled && activeLinearKind !== null) {
            setActiveLinearKind(null)
        }
    }, [adsEnabled, activeLinearKind])

    const handlePrerollNearEnd = useCallback((kind: LinearAdKind) => {
        if (kind === 'preroll') {
            setIsPrerollWarmup(true)
            cinemaControlRef.current?.startStreamLoad?.()
        }
    }, [])

    const handleSkipAd = useCallback(
        (kind: LinearAdKind) => {
            if (kind === 'preroll') {
                setIsPrerollWarmup(true)
                cinemaControlRef.current?.startStreamLoad?.()
            }
            setActiveLinearKind(null)
            if (kind === 'postroll') {
                if (hasNextEpisode === false) {
                    setIsEndOfSeriesNotice(true)
                } else {
                    onEndedEpisode?.()
                }
            } else {
                // Preserve synchronous iOS Safari user gesture on Skip button to resume main video!
                cinemaControlRef.current?.playSync()
            }
        },
        [hasNextEpisode, onEndedEpisode]
    )

    // Next Episode Auto Countdown
    useEffect(() => {
        if (nextEpCountdown === null) return
        if (hasNextEpisode === false) {
            setNextEpCountdown(null)
            return
        }
        if (nextEpCountdown <= 0) {
            setNextEpCountdown(null)
            onEndedEpisode?.()
            return
        }
        const timer = setTimeout(() => {
            setNextEpCountdown((prev) => (prev !== null ? prev - 1 : null))
        }, 1000)
        return () => clearTimeout(timer)
    }, [nextEpCountdown, hasNextEpisode, onEndedEpisode])

    const handlePlayerTimeUpdate = useCallback(
        (cur: number, dur: number) => {
            lastKnownTimeRef.current = cur
            durationRef.current = dur
            setCurrentTime(Math.floor(cur))
            onTimeUpdate?.(cur)

            if (
                dur > 60 &&
                cur >= dur - 15 &&
                !isPlayingPreroll &&
                !isPlayingMidroll &&
                !isPlayingPostroll
            ) {
                if (hasNextEpisode === false) {
                    if (!isEndOfSeriesNotice) setIsEndOfSeriesNotice(true)
                } else if (
                    onEndedEpisode &&
                    nextEpCountdown === null &&
                    !cancelledNextEpRef.current
                ) {
                    setNextEpCountdown(12)
                }
            }

            if (
                adsEnabled &&
                !syncController?.disableMidroll &&
                midrollAd &&
                !midrollTriggeredRef.current &&
                !isPlayingPreroll &&
                !isPlayingMidroll
            ) {
                const targetSec =
                    typeof midrollAd.midroll_at_seconds === 'number' &&
                    Number.isFinite(midrollAd.midroll_at_seconds) &&
                    midrollAd.midroll_at_seconds > 0
                        ? midrollAd.midroll_at_seconds
                        : 600
                if (cur >= targetSec && cur <= targetSec + 15) {
                    midrollTriggeredRef.current = true
                    setActiveLinearKind('midroll')
                }
            }
        },
        [
            onTimeUpdate,
            adsEnabled,
            isPlayingPreroll,
            isPlayingMidroll,
            isPlayingPostroll,
            hasNextEpisode,
            isEndOfSeriesNotice,
            onEndedEpisode,
            nextEpCountdown,
            midrollAd,
            syncController?.disableMidroll,
        ]
    )

    const handlePlayerEnded = useCallback(() => {
        if (durationRef.current > 0) {
            saveWatchProgress(durationRef.current, durationRef.current, true)
        }
        if (
            !emergencyModeRef.current &&
            !milestonesSentRef.current[100] &&
            movieId &&
            movieId !== 'default'
        ) {
            milestonesSentRef.current[100] = true
            sendTelemetryBeacon(`${baseUrl}/api/movies/telemetry/milestone/`, {
                movie_id: movieId,
                milestone: 100,
                session_id: sessionIdRef.current,
            })
        }
        if (adsEnabled && !syncController?.disableMidroll && postrollAd && !isPlayingPostroll) {
            setActiveLinearKind('postroll')
        } else if (hasNextEpisode === false) {
            setIsEndOfSeriesNotice(true)
        } else {
            onEndedEpisode?.()
        }
    }, [
        saveWatchProgress,
        movieId,
        adsEnabled,
        postrollAd,
        isPlayingPostroll,
        hasNextEpisode,
        onEndedEpisode,
        sendTelemetryBeacon,
    ])

    const isPlayerAdmin = isDevToolsExempt(router?.pathname)

    // Anti-DevTools Locked Screen
    if (isDevToolsLocked && !isPlayerAdmin) {
        return (
            <div
                data-no-popunder="true"
                className="w-full aspect-video bg-[#0b0f19] flex flex-col items-center justify-center p-6 text-center select-none border border-white/10"
            >
                <img
                    src={cdnAssetUrl('/images/stop-sign.png')}
                    onError={(e: any) => {
                        e.currentTarget.onerror = null
                        e.currentTarget.src = FALLBACK_POSTER
                    }}
                    alt="Có biến rồi"
                    className="w-24 h-24 rounded-2xl object-cover mb-3 border border-white/20 shadow-2xl"
                />
                <h3 className="text-xl font-black text-white uppercase tracking-wider mb-1">
                    CÓ BIẾN RỒI
                </h3>
                <p className="text-sm text-gray-300 font-medium mb-4">
                    Đã ngắt luồng phát video do phát hiện công cụ DevTools / F12.
                </p>
                <button
                    type="button"
                    data-no-popunder="true"
                    onClick={() => window.location.reload()}
                    className="px-6 py-2 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs hover:brightness-110 transition cursor-pointer uppercase"
                >
                    Tải lại trang
                </button>
            </div>
        )
    }

    const activeAd =
        activeLinearKind === 'preroll'
            ? disablePreroll
                ? null
                : prerollAd
            : activeLinearKind === 'midroll'
            ? midrollAd
            : activeLinearKind === 'postroll'
            ? postrollAd
            : null
    const isAnyLinearAdPlaying = Boolean(activeLinearKind && activeAd)

    // Compose ALL overlays inside MeoPhimCinemaPlayer's fullscreen containerRef (adOverlaySlot)
    const composedAdOverlaySlot = (
        <>
            {/* Resume Prompt Glass Pill */}
            {resumePrompt !== null && !isPlayingPreroll && !syncController?.disableResumePrompt && (
                <div className="pointer-events-auto absolute top-14 sm:top-16 left-3 sm:left-4 z-40 rounded-full bg-[#0e1017]/95 border border-white/[0.12] px-3.5 py-2 flex items-center gap-2.5 text-xs text-white shadow-2xl">
                    <Crown className="w-3.5 h-3.5 text-[#ff9a3c] shrink-0" />
                    <span>
                        Xem tiếp từ{' '}
                        <strong className="text-[#ff9a3c] font-mono">
                            {formatCinemaTime(resumePrompt)}
                        </strong>
                        ?
                    </span>
                    <button
                        type="button"
                        data-no-popunder="true"
                        onClick={() => {
                            setManualSeekOverride(resumePrompt)
                            setResumePrompt(null)
                        }}
                        className="px-3 py-1 rounded-full bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold hover:brightness-110 transition cursor-pointer"
                    >
                        Tiếp tục
                    </button>
                    <button
                        type="button"
                        data-no-popunder="true"
                        onClick={() => setResumePrompt(null)}
                        className="text-white/60 hover:text-white transition cursor-pointer"
                        aria-label="Đóng"
                    >
                        <X className="w-3.5 h-3.5" />
                    </button>
                </div>
            )}

            {/* Next Episode Auto-Countdown Glass Pill */}
            {nextEpCountdown !== null && hasNextEpisode !== false && (
                <div className="pointer-events-auto absolute bottom-20 sm:bottom-24 right-3 sm:right-6 z-40 rounded-2xl bg-[#0e1017]/95 border border-white/[0.12] px-4 py-3 shadow-2xl flex items-center gap-3">
                    <div className="flex flex-col">
                        <span className="text-[11px] text-white/60">Tập tiếp theo sau</span>
                        <span className="text-xs sm:text-sm font-bold text-[#ff9a3c] font-mono">
                            {nextEpCountdown}s
                        </span>
                    </div>
                    <button
                        type="button"
                        data-no-popunder="true"
                        onClick={() => {
                            setNextEpCountdown(null)
                            onEndedEpisode?.()
                        }}
                        className="px-3.5 py-1.5 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs hover:brightness-110 transition cursor-pointer"
                    >
                        Phát ngay
                    </button>
                    <button
                        type="button"
                        data-no-popunder="true"
                        onClick={() => {
                            cancelledNextEpRef.current = true
                            setNextEpCountdown(null)
                        }}
                        className="px-2.5 py-1.5 rounded-xl bg-white/10 text-white/70 hover:text-white text-xs transition cursor-pointer"
                    >
                        Hủy
                    </button>
                </div>
            )}

            {/* End of Series Notice */}
            {isEndOfSeriesNotice && (
                <div className="pointer-events-auto absolute bottom-20 sm:bottom-24 right-3 sm:right-6 z-40 rounded-2xl bg-[#0e1017]/95 border border-emerald-500/40 px-4 py-3 shadow-2xl flex items-center gap-3">
                    <CheckCircle2 className="w-5 h-5 text-emerald-400 shrink-0" />
                    <div className="text-xs">
                        <div className="font-bold text-emerald-400">Đã hoàn thành</div>
                        <div className="text-white/80">Bạn đã xem hết các tập hiện có</div>
                    </div>
                    <button
                        type="button"
                        data-no-popunder="true"
                        onClick={() => setIsEndOfSeriesNotice(false)}
                        className="p-1 text-white/50 hover:text-white transition cursor-pointer"
                        aria-label="Đóng"
                    >
                        <X className="w-3.5 h-3.5" />
                    </button>
                </div>
            )}

            {/* Fullscreen-Safe Pre-roll / Mid-roll / Post-roll / Pause / Overlay Ads */}
            {adsEnabled && (
                <AdVideoOverlay
                    linearAd={activeAd}
                    linearKind={activeLinearKind}
                    overlayAd={!overlayClosed ? overlayAd : null}
                    pauseAd={!pauseAdDismissed ? pauseAd : null}
                    isMainPlaying={isPlaying}
                    mainCurrentTime={currentTime}
                    onSkip={handleSkipAd}
                    onNearEnd={handlePrerollNearEnd}
                    onDismissOverlay={(adId) => {
                        setOverlayClosed(true)
                        markDismissed(adId)
                    }}
                    onDismissPause={(adId) => {
                        setPauseAdDismissed(true)
                        markDismissed(adId)
                    }}
                />
            )}

            {/* Phase 4 External Ad Overlay Slot */}
            {externalAdOverlaySlot}
        </>
    )

    return (
        <div
            data-no-popunder="true"
            data-player-stage="true"
            className="protect-no-select relative w-full h-full aspect-video bg-black overflow-hidden"
        >
            {/* Core Exclusive MeoPhimCinemaPlayer — NEVER unmounted during pre-roll */}
            <MeoPhimCinemaPlayer
                controlRef={cinemaControlRef}
                servers={resolvedServers}
                activeServerId={activeServerId}
                failedServerIds={failedServerIds}
                onServerChange={onServerChange}
                onServerFailed={onServerFailed}
                onResetFailedServers={onResetFailedServers}
                movieTitle={movieTitle}
                episodeLabel={episodeLabel}
                movieId={movieId}
                movieSlug={movieSlug}
                episodeId={episodeId}
                episodeSlug={episodeSlug}
                episodeSeason={normalizedSeason}
                episodeNumber={episodeNumber}
                audioType={audioType}
                subtitles={subtitles}
                poster={poster}
                initialSeekTime={resolvedInitialSeek}
                autoPlay={syncController ? Boolean(syncController.initialIsPlaying) : true}
                isViewerLocked={Boolean(syncController?.isViewerLocked)}
                paused={isAnyLinearAdPlaying}
                isPrerollActive={Boolean(!disablePreroll && isPlayingPreroll && !isPrerollWarmup)}
                theaterMode={theaterMode}
                onToggleTheaterMode={onToggleTheaterMode}
                hasNextEpisode={hasNextEpisode}
                onNextEpisode={onEndedEpisode}
                outroStart={outroStart}
                onTimeUpdate={handlePlayerTimeUpdate}
                streamStatus={streamStatus}
                trailerUrl={trailerUrl}
                onOpenTrailer={onOpenTrailer}
                adOverlaySlot={composedAdOverlaySlot}
                onBufferingChange={setIsBuffering}
                onPlayStateChange={(playing) => {
                    setIsPlaying(playing)
                    syncController?.onPlayStateChange?.(playing)
                    if (!playing && lastKnownTimeRef.current > 5) {
                        saveWatchProgress(lastKnownTimeRef.current, durationRef.current, true)
                    }
                }}
                onEnded={handlePlayerEnded}
                onAllServersFailed={(lastTime) => {
                    const switched = onAutoSwitchServer?.(lastTime)
                    if (!switched) onErrorFallback?.()
                }}
            />
        </div>
    )
}

export default Player
