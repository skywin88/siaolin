import React, {
    forwardRef,
    useCallback,
    useEffect,
    useImperativeHandle,
    useMemo,
    useRef,
    useState,
} from 'react'

declare module 'react' {
    interface VideoHTMLAttributes<T> extends HTMLAttributes<T> {
        defaultMuted?: boolean
    }
}
import Hls from 'hls.js'
import { FaPlay } from 'react-icons/fa'
import {
    clearSavedHeroVideoTime,
    getSavedHeroVideoTime,
    saveHeroVideoTime,
    extractStrictYouTubeId,
    parseHeroVideoSource,
} from 'utils/heroVideo'
import { cdnAssetUrl, cdnStreamUrl } from 'lib/cdn'
import { DEVTOOLS_LOCKDOWN_EVENT } from 'utils/antiDevtoolsCore'

export interface HeroVideoPlayerHandle {
    loadVideoById: (urlOrId: string, startSeconds?: number) => void
    stopAndHide: () => void
    seekTo: (seconds: number, allowSeekAhead?: boolean) => void
    play: () => void
    pause: () => void
    setMuted: (muted: boolean) => void
    getCurrentTime: () => number
    getDuration: () => number
}

export interface HeroVideoPlayerProps {
    videoUrl: string
    videoType?: 'direct' | 'youtube' | 'bunny' | 'embed' | 'none'
    youtubeId?: string | null
    movieId?: string
    backdropUrl?: string
    poster?: string
    isActive?: boolean
    autoAdvance?: boolean
    isPaused: boolean
    isMuted: boolean
    isScrubbing?: boolean
    hasUserInteracted?: boolean
    onReadyPlaying: () => void
    onVisibilityChange?: (visible: boolean) => void
    onProgress: (progressPct: number, currentTime: number, duration: number) => void
    onEnded: () => void
    onError: (reason: string) => void
    onAutoplayMutedFallback?: () => void
}

const WATCHDOG_TIMEOUT_MS = 4500
const PAUSE_GUARD_RETRY_DELAY_MS = 120
const MAX_PAUSE_RETRIES = 2
const PROGRESS_POLL_INTERVAL_MS = 250

let cachedHlsModule: Promise<typeof import('hls.js')> | null = null
const getHlsModule = () => {
    if (!cachedHlsModule) {
        cachedHlsModule = import('hls.js')
    }
    return cachedHlsModule
}

// Prefetch HLS module immediately in client environments so module import takes 0ms during playback
if (typeof window !== 'undefined') {
    getHlsModule().catch(() => {})
}

export const HeroVideoPlayer = forwardRef<HeroVideoPlayerHandle, HeroVideoPlayerProps>(
    (
        {
            videoUrl,
            videoType,
            youtubeId,
            movieId,
            backdropUrl,
            poster,
            isActive = true,
            autoAdvance = true,
            isPaused,
            isMuted,
            isScrubbing = false,
            onReadyPlaying,
            onVisibilityChange,
            onProgress,
            onEnded,
            onError,
            onAutoplayMutedFallback,
        },
        ref
    ) => {
        const videoRef = useRef<HTMLVideoElement | null>(null)
        const iframeRef = useRef<HTMLIFrameElement | null>(null)
        const hlsInstanceRef = useRef<Hls | null>(null)

        const [mounted, setMounted] = useState<boolean>(false)
        const [isVideoPlaying, setIsVideoPlaying] = useState<boolean>(false)
        const [isVideoLoaded, setIsVideoLoaded] = useState<boolean>(false)
        const [isFadingIn, setIsFadingIn] = useState<boolean>(false)
        const [isAutoplayRejected, setIsAutoplayRejected] = useState<boolean>(false)
        const isAutoplayRejectedRef = useRef<boolean>(false)
        isAutoplayRejectedRef.current = isAutoplayRejected

        useEffect(() => {
            setMounted(true)
        }, [])

        useEffect(() => {
            setIsAutoplayRejected(false)
        }, [videoUrl, movieId])

        // Resolve YouTube ID and Video Type
        const parsedHeroSource = useMemo(() => parseHeroVideoSource(videoUrl), [videoUrl])
        const resolvedYoutubeId =
            youtubeId ||
            (parsedHeroSource?.kind === 'youtube' ? parsedHeroSource.videoId : extractStrictYouTubeId(videoUrl))
        const effectiveVideoType: 'direct' | 'youtube' | 'bunny' | 'embed' | 'none' =
            videoType ||
            (resolvedYoutubeId
                ? 'youtube'
                : parsedHeroSource?.kind === 'bunny'
                ? 'bunny'
                : parsedHeroSource?.kind === 'embed'
                ? 'embed'
                : videoUrl
                ? 'direct'
                : 'none')

        const cleanUrl = useMemo(() => {
            const raw = String(videoUrl || '').trim()
            if (!raw) return ''
            return cdnStreamUrl(raw) || cdnAssetUrl(raw) || ''
        }, [videoUrl])

        // Live refs to avoid stale closures and prevent unnecessary source reloads
        const onAutoplayMutedFallbackRef = useRef(onAutoplayMutedFallback)
        onAutoplayMutedFallbackRef.current = onAutoplayMutedFallback
        const isMutedRef = useRef<boolean>(isMuted)
        isMutedRef.current = isMuted
        const isPausedRef = useRef<boolean>(isPaused)
        isPausedRef.current = isPaused
        const isActiveRef = useRef<boolean>(isActive)
        isActiveRef.current = isActive
        const isVideoLoadedRef = useRef<boolean>(isVideoLoaded)
        isVideoLoadedRef.current = isVideoLoaded
        const isVideoPlayingRef = useRef<boolean>(isVideoPlaying)
        isVideoPlayingRef.current = isVideoPlaying

        // Internal control flags and retry counters
        const activeUrlRef = useRef<string>('')
        const pauseRetryCountRef = useRef<number>(0)
        const pauseRetryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
        const watchdogTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
        const progressTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)
        const seekTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
        const ytHandshakeTimersRef = useRef<Array<ReturnType<typeof setTimeout>>>([])
        const hasYoutubeInfoDeliveryRef = useRef<boolean>(false)
        const ytCurrentTimeRef = useRef<number>(0)
        const ytDurationRef = useRef<number>(0)
        const isSwitchingSourceRef = useRef<boolean>(false)
        const isManuallySeekingRef = useRef<boolean>(false)
        const isTabHiddenRef = useRef<boolean>(false)

        // Clear timers safely
        const clearWatchdog = useCallback(() => {
            if (watchdogTimerRef.current) {
                clearTimeout(watchdogTimerRef.current)
                watchdogTimerRef.current = null
            }
        }, [])

        const clearYoutubeHandshakeTimers = useCallback(() => {
            if (ytHandshakeTimersRef.current.length > 0) {
                ytHandshakeTimersRef.current.forEach((timerId) => clearTimeout(timerId))
                ytHandshakeTimersRef.current = []
            }
        }, [])

        const clearPauseRetry = useCallback(() => {
            if (pauseRetryTimerRef.current) {
                clearTimeout(pauseRetryTimerRef.current)
                pauseRetryTimerRef.current = null
            }
        }, [])

        const clearProgress = useCallback(() => {
            if (progressTimerRef.current) {
                clearInterval(progressTimerRef.current)
                progressTimerRef.current = null
            }
        }, [])

        const clearSeekTimer = useCallback(() => {
            if (seekTimerRef.current) {
                clearTimeout(seekTimerRef.current)
                seekTimerRef.current = null
            }
        }, [])

        // Clean up HLS if active
        const destroyHls = useCallback(() => {
            if (hlsInstanceRef.current) {
                try {
                    hlsInstanceRef.current.destroy()
                } catch {
                    // Ignore HLS destroy error
                }
                hlsInstanceRef.current = null
            }
        }, [])

        // YouTube iframes are intentionally disabled to prevent 3rd-party leaks
        const sendYoutubeListening = useCallback(() => {}, [])
        const sendYoutubeCommand = useCallback((_func: string, _args: unknown = '') => {}, [])
        const startYoutubeWatchdog = useCallback(() => {}, [])
        const handleIframeLoaded = useCallback(() => {}, [])

        const sendBunnyCommand = useCallback((method: string, value?: any) => {
            try {
                const win = iframeRef.current?.contentWindow
                if (!win) return
                const payloadStr = JSON.stringify({
                    context: 'player.js',
                    method,
                    ...(value !== undefined ? { value } : {}),
                })
                win.postMessage(payloadStr, '*')
                win.postMessage(
                    {
                        context: 'player.js',
                        method,
                        ...(value !== undefined ? { value } : {}),
                    },
                    '*'
                )
            } catch {}
        }, [])

        const handleBunnyOrEmbedLoaded = useCallback(() => {
            clearWatchdog()
            isVideoLoadedRef.current = true
            setIsVideoLoaded(true)
            setIsVideoPlaying(true)
            setIsFadingIn(true)
            onReadyPlaying()
            onVisibilityChange?.(true)

            if (effectiveVideoType === 'bunny') {
                sendBunnyCommand(isMutedRef.current ? 'mute' : 'unmute')
                if (!isMutedRef.current) {
                    sendBunnyCommand('setVolume', 100)
                }
                if (isActiveRef.current && !isPausedRef.current) {
                    sendBunnyCommand('play')
                }
            }
        }, [effectiveVideoType, clearWatchdog, onReadyPlaying, onVisibilityChange, sendBunnyCommand])

        // Video Event Handlers for HTML5 Video
        const handlePlaying = useCallback(() => {
            clearWatchdog()
            setIsAutoplayRejected(false)
            isSwitchingSourceRef.current = false
            pauseRetryCountRef.current = 0
            isVideoLoadedRef.current = true
            setIsVideoPlaying(true)
            setIsVideoLoaded(true)
            setIsFadingIn(true)
            onReadyPlaying()
            onVisibilityChange?.(true)
        }, [clearWatchdog, onReadyPlaying, onVisibilityChange])

        const handleManualPreviewPlay = useCallback(() => {
            setIsAutoplayRejected(false)
            const video = videoRef.current
            if (video) {
                video.muted = true
                video.defaultMuted = true
                video
                    .play()
                    .then(() => {
                        setIsAutoplayRejected(false)
                        setIsVideoPlaying(true)
                        setIsFadingIn(true)
                        onReadyPlaying()
                        onVisibilityChange?.(true)
                    })
                    .catch(() => {})
            }
        }, [onReadyPlaying, onVisibilityChange])

        const handlePause = useCallback(() => {
            setIsVideoPlaying(false)
            const video = videoRef.current
            if (video && video.ended) {
                return
            }

            // Anti-pause guard: if video is paused unexpectedly
            if (
                !isTabHiddenRef.current &&
                !isPausedRef.current &&
                !isSwitchingSourceRef.current &&
                !isManuallySeekingRef.current &&
                !isScrubbing &&
                isActiveRef.current
            ) {
                if (pauseRetryCountRef.current < MAX_PAUSE_RETRIES) {
                    pauseRetryCountRef.current += 1
                    clearPauseRetry()
                    pauseRetryTimerRef.current = setTimeout(() => {
                        const v = videoRef.current
                        if (v && v.paused && !v.ended && !isPausedRef.current) {
                            v.play().catch(() => {})
                        }
                    }, PAUSE_GUARD_RETRY_DELAY_MS)
                }
            }
        }, [clearPauseRetry, isScrubbing])

        const handleEnded = useCallback(() => {
            clearPauseRetry()
            clearSavedHeroVideoTime(movieId)
            setIsVideoPlaying(false)
            onEnded()
        }, [movieId, onEnded, clearPauseRetry])

        const handleError = useCallback(() => {
            clearWatchdog()
            isVideoLoadedRef.current = false
            setIsVideoPlaying(false)
            setIsVideoLoaded(false)
            setIsFadingIn(false)
            onError('HTML5_VIDEO_PLAYBACK_ERROR')
        }, [clearWatchdog, onError])

        // Helper to attach HLS lazily using dynamic import('hls.js') so HLS is only loaded when playback triggers
        const loadHlsSource = useCallback(
            async (video: HTMLVideoElement, sourceUrl: string, startSeconds: number, isCancelled: () => boolean) => {
                destroyHls()
                if (isCancelled() || !videoRef.current || activeUrlRef.current !== sourceUrl) {
                    return
                }

                try {
                    const hlsModule = await getHlsModule()
                    const HlsClass: any = (hlsModule as any).default || hlsModule

                    if (isCancelled() || !videoRef.current || activeUrlRef.current !== sourceUrl) {
                        return
                    }

                    if (HlsClass && HlsClass.isSupported()) {
                        const hls = new HlsClass({
                            enableWorker: true,
                            lowLatencyMode: true,
                        })
                        hls.loadSource(sourceUrl)
                        hls.attachMedia(video)
                        const attemptPlayHlsWithFallback = () => {
                            if (!isPausedRef.current) {
                                video.muted = isMutedRef.current
                                video.defaultMuted = isMutedRef.current
                                const playPromise = video.play()
                                if (playPromise !== undefined) {
                                    playPromise.catch(() => {
                                        if (isCancelled()) return
                                        if (!video.muted) {
                                            video.muted = true
                                            video.defaultMuted = true
                                            onAutoplayMutedFallbackRef.current?.()
                                            const retry = video.play()
                                            if (retry !== undefined) {
                                                retry.catch(() => {
                                                    if (!isCancelled()) {
                                                        setIsAutoplayRejected(true)
                                                        setIsFadingIn(false)
                                                        setIsVideoPlaying(false)
                                                    }
                                                })
                                            }
                                        } else {
                                            setIsAutoplayRejected(true)
                                            setIsFadingIn(false)
                                            setIsVideoPlaying(false)
                                        }
                                    })
                                }
                            }
                        }

                        hls.on(HlsClass.Events.MANIFEST_PARSED, () => {
                            if (isCancelled()) return
                            if (startSeconds > 0) {
                                video.currentTime = startSeconds
                            }
                            attemptPlayHlsWithFallback()
                        })
                        hls.on(HlsClass.Events.ERROR, (_, data) => {
                            if (data.fatal && !isCancelled()) {
                                onError(`HLS_FATAL_${data.type}`)
                            }
                        })
                        hlsInstanceRef.current = hls
                    } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
                        video.src = sourceUrl
                        if (startSeconds > 0) {
                            video.currentTime = startSeconds
                        }
                        video.load()
                        if (!isPausedRef.current) {
                            video.muted = isMutedRef.current
                            video.defaultMuted = isMutedRef.current
                            const playPromise = video.play()
                            if (playPromise !== undefined) {
                                playPromise.catch(() => {
                                    if (isCancelled()) return
                                    if (!video.muted) {
                                        video.muted = true
                                        video.defaultMuted = true
                                        onAutoplayMutedFallbackRef.current?.()
                                        const retry = video.play()
                                        if (retry !== undefined) {
                                            retry.catch(() => {
                                                if (!isCancelled()) {
                                                    setIsAutoplayRejected(true)
                                                    setIsFadingIn(false)
                                                    setIsVideoPlaying(false)
                                                }
                                            })
                                        }
                                    } else {
                                        setIsAutoplayRejected(true)
                                        setIsFadingIn(false)
                                        setIsVideoPlaying(false)
                                    }
                                })
                            }
                        }
                    } else {
                        onError('HLS_UNSUPPORTED')
                    }
                } catch (loadErr) {
                    if (video.canPlayType('application/vnd.apple.mpegurl')) {
                        video.src = sourceUrl
                        if (startSeconds > 0) {
                            video.currentTime = startSeconds
                        }
                        video.load()
                    } else if (!isCancelled()) {
                        onError('HLS_LOAD_FAILED')
                    }
                }
            },
            [destroyHls, onError]
        )

        // Imperative Handle
        useImperativeHandle(
            ref,
            () => ({
                loadVideoById: (newSource: string, startSeconds = 0) => {
                    const rawSource = String(newSource || '').trim()
                    const newYtId = extractStrictYouTubeId(rawSource)
                    if (newYtId) {
                        onVisibilityChange?.(false)
                        onError('youtube-disabled')
                        return
                    }
                    const cleanUrl = rawSource ? cdnStreamUrl(rawSource) || cdnAssetUrl(rawSource) : ''

                    const video = videoRef.current
                    if (!video) return
                    if (!cleanUrl) {
                        video.pause()
                        video.removeAttribute('src')
                        video.load()
                        activeUrlRef.current = ''
                        isVideoLoadedRef.current = false
                        setIsVideoPlaying(false)
                        setIsVideoLoaded(false)
                        setIsFadingIn(false)
                        return
                    }

                    activeUrlRef.current = cleanUrl
                    isSwitchingSourceRef.current = true
                    pauseRetryCountRef.current = 0
                    clearPauseRetry()
                    isVideoLoadedRef.current = false
                    setIsVideoPlaying(false)
                    setIsVideoLoaded(false)
                    setIsFadingIn(false)

                    video.muted = isMutedRef.current
                    video.defaultMuted = isMutedRef.current

                    destroyHls()
                    if (cleanUrl.includes('.m3u8')) {
                        loadHlsSource(video, cleanUrl, startSeconds, () => activeUrlRef.current !== cleanUrl)
                    } else {
                        video.src = cleanUrl
                        if (startSeconds > 0) {
                            video.currentTime = startSeconds
                        }
                        video.load()
                        if (!isPausedRef.current) {
                            const playPromise = video.play()
                            if (playPromise !== undefined) {
                                playPromise.catch(() => {
                                    if (!video.muted) {
                                        video.muted = true
                                        video.defaultMuted = true
                                        onAutoplayMutedFallback?.()
                                        const retry = video.play()
                                        if (retry !== undefined) {
                                            retry.catch(() => {
                                                setIsAutoplayRejected(true)
                                                setIsFadingIn(false)
                                                setIsVideoPlaying(false)
                                            })
                                        }
                                    } else {
                                        setIsAutoplayRejected(true)
                                        setIsFadingIn(false)
                                        setIsVideoPlaying(false)
                                    }
                                })
                            }
                        }
                    }
                },
                stopAndHide: () => {
                    clearYoutubeHandshakeTimers()
                    if (effectiveVideoType === 'youtube') {
                        sendYoutubeCommand('stopVideo')
                    }
                    const video = videoRef.current
                    if (video) {
                        try {
                            video.pause()
                            video.currentTime = 0
                        } catch {
                            // Ignore
                        }
                    }
                    destroyHls()
                    isVideoLoadedRef.current = false
                    setIsVideoPlaying(false)
                    setIsVideoLoaded(false)
                    setIsFadingIn(false)
                    clearProgress()
                    clearWatchdog()
                    clearPauseRetry()
                    clearSeekTimer()
                },
                seekTo: (seconds: number) => {
                    if (effectiveVideoType === 'youtube') {
                        ytCurrentTimeRef.current = seconds
                        sendYoutubeCommand('seekTo', [seconds, true])
                        return
                    }
                    const video = videoRef.current
                    if (!video) return
                    const dur = video.duration
                    if (Number.isFinite(dur) && dur > 0) {
                        const clamped = Math.max(0, Math.min(seconds, dur - 0.1))
                        isManuallySeekingRef.current = true
                        video.currentTime = clamped
                        saveHeroVideoTime(movieId, clamped)
                        clearSeekTimer()
                        seekTimerRef.current = setTimeout(() => {
                            isManuallySeekingRef.current = false
                            seekTimerRef.current = null
                        }, 100)
                    }
                },
                play: () => {
                    if (effectiveVideoType === 'youtube') {
                        sendYoutubeListening()
                        sendYoutubeCommand(isMutedRef.current ? 'mute' : 'unMute')
                        sendYoutubeCommand('playVideo')
                    } else if (effectiveVideoType === 'bunny') {
                        sendBunnyCommand(isMutedRef.current ? 'mute' : 'unmute')
                        sendBunnyCommand('play')
                    } else {
                        const video = videoRef.current
                        if (video && video.paused) {
                            video.play().catch(() => {})
                        }
                    }
                },
                pause: () => {
                    if (effectiveVideoType === 'youtube') {
                        sendYoutubeCommand('pauseVideo')
                    } else if (effectiveVideoType === 'bunny') {
                        sendBunnyCommand('pause')
                    } else {
                        const video = videoRef.current
                        if (video && !video.paused) {
                            video.pause()
                        }
                    }
                },
                setMuted: (nextMuted: boolean) => {
                    if (effectiveVideoType === 'youtube') {
                        sendYoutubeCommand(nextMuted ? 'mute' : 'unMute')
                    } else if (effectiveVideoType === 'bunny') {
                        sendBunnyCommand(nextMuted ? 'mute' : 'unmute')
                        if (!nextMuted) {
                            sendBunnyCommand('setVolume', 100)
                            sendBunnyCommand('play')
                        }
                    } else {
                        const video = videoRef.current
                        if (video) {
                            video.muted = nextMuted
                            video.defaultMuted = nextMuted
                        }
                    }
                },
                getCurrentTime: () => {
                    if (effectiveVideoType === 'youtube') {
                        return ytCurrentTimeRef.current
                    }
                    return videoRef.current?.currentTime || 0
                },
                getDuration: () => {
                    if (effectiveVideoType === 'youtube') {
                        return ytDurationRef.current
                    }
                    return videoRef.current?.duration || 0
                },
            }),
            [
                movieId,
                effectiveVideoType,
                sendYoutubeListening,
                sendYoutubeCommand,
                sendBunnyCommand,
                startYoutubeWatchdog,
                loadHlsSource,
                destroyHls,
                clearProgress,
                clearWatchdog,
                clearYoutubeHandshakeTimers,
                clearPauseRetry,
                clearSeekTimer,
                onAutoplayMutedFallback,
            ]
        )

        // Dedicated tiny effect: sync HTML5 video muted state without reloading video source
        useEffect(() => {
            const video = videoRef.current
            if (video && video.muted !== isMuted) {
                video.muted = isMuted
                video.defaultMuted = isMuted
            }
        }, [isMuted])

        // Dedicated mute sync for YouTube and Bunny iframe
        useEffect(() => {
            if (effectiveVideoType === 'youtube') {
                sendYoutubeCommand(isMuted ? 'mute' : 'unMute')
            } else if (effectiveVideoType === 'bunny') {
                sendBunnyCommand(isMuted ? 'mute' : 'unmute')
                if (!isMuted) {
                    sendBunnyCommand('setVolume', 100)
                    sendBunnyCommand('play')
                }
            }
        }, [isMuted, effectiveVideoType, sendYoutubeCommand, sendBunnyCommand])

        // External Pause / Play sync (offscreen IntersectionObserver, hidden tab, admin modal)
        useEffect(() => {
            if (!isActive) return
            if (effectiveVideoType === 'youtube') {
                if (isPaused) {
                    clearWatchdog()
                    sendYoutubeCommand('pauseVideo')
                } else {
                    sendYoutubeListening()
                    sendYoutubeCommand(isMutedRef.current ? 'mute' : 'unMute')
                    sendYoutubeCommand('playVideo')
                    if (!isVideoPlayingRef.current) {
                        startYoutubeWatchdog()
                    }
                }
            } else if (effectiveVideoType === 'bunny') {
                if (isPaused) {
                    sendBunnyCommand('pause')
                } else {
                    sendBunnyCommand(isMutedRef.current ? 'mute' : 'unmute')
                    sendBunnyCommand('play')
                }
            } else {
                const video = videoRef.current
                if (!video || isSwitchingSourceRef.current) return

                if (isPaused) {
                    clearWatchdog()
                    if (!video.paused) {
                        video.pause()
                    }
                } else {
                    if (video.paused && !isTabHiddenRef.current) {
                        video.play().catch(() => {})
                    }
                }
            }
        }, [
            isPaused,
            isActive,
            effectiveVideoType,
            clearWatchdog,
            sendYoutubeListening,
            sendYoutubeCommand,
            sendBunnyCommand,
            startYoutubeWatchdog,
        ])

        // Listen to tab visibility & persist/restore playback position
        useEffect(() => {
            if (typeof document === 'undefined') return

            const handleVisibility = () => {
                const video = videoRef.current
                if (document.hidden) {
                    isTabHiddenRef.current = true
                    if (effectiveVideoType === 'youtube') {
                        sendYoutubeCommand('pauseVideo')
                    } else if (video) {
                        saveHeroVideoTime(movieId, video.currentTime)
                        video.pause()
                    }
                } else {
                    isTabHiddenRef.current = false
                    if (isActiveRef.current && !isPausedRef.current) {
                        if (effectiveVideoType === 'youtube') {
                            sendYoutubeListening()
                            sendYoutubeCommand(isMutedRef.current ? 'mute' : 'unMute')
                            sendYoutubeCommand('playVideo')
                        } else if (video) {
                            const savedTime = getSavedHeroVideoTime(movieId)
                            if (savedTime > 0 && Math.abs(video.currentTime - savedTime) > 2) {
                                video.currentTime = savedTime
                            }
                            video.play().catch(() => {})
                        }
                    }
                }
            }

            document.addEventListener('visibilitychange', handleVisibility)
            return () => {
                document.removeEventListener('visibilitychange', handleVisibility)
            }
        }, [movieId, effectiveVideoType, sendYoutubeListening, sendYoutubeCommand])

        // Gracefully reject YouTube sources and fall back to static backdrop poster
        useEffect(() => {
            if (effectiveVideoType !== 'youtube' || !mounted) return
            isVideoLoadedRef.current = false
            setIsVideoPlaying(false)
            setIsVideoLoaded(false)
            setIsFadingIn(false)
            onVisibilityChange?.(false)
            if (isActive) {
                onError('youtube-disabled')
            }
        }, [effectiveVideoType, mounted, isActive, onVisibilityChange, onError])

        // Listen to Bunny Stream / player.js postMessage events
        useEffect(() => {
            if (effectiveVideoType !== 'bunny' && effectiveVideoType !== 'embed') return

            const handleMessage = (e: MessageEvent) => {
                if (iframeRef.current && e.source !== iframeRef.current.contentWindow) {
                    return
                }
                try {
                    let data = e.data
                    if (typeof data === 'string') {
                        try {
                            data = JSON.parse(data)
                        } catch {
                            return
                        }
                    }
                    if (data?.context === 'player.js') {
                        if (data.event === 'ready') {
                            if (isActiveRef.current && !isPausedRef.current) {
                                sendBunnyCommand('play')
                            }
                            sendBunnyCommand(isMutedRef.current ? 'mute' : 'unmute')
                            if (!isMutedRef.current) {
                                sendBunnyCommand('setVolume', 100)
                            }
                        } else if (data.event === 'play') {
                            setIsVideoPlaying(true)
                            setIsVideoLoaded(true)
                            setIsFadingIn(true)
                            onReadyPlaying()
                            onVisibilityChange?.(true)
                        } else if (data.event === 'pause') {
                            setIsVideoPlaying(false)
                        } else if (data.event === 'timeupdate') {
                            const sec = Number(data.value?.seconds || 0)
                            const dur = Number(data.value?.duration || 0)
                            if (dur > 0) {
                                onProgress((sec / dur) * 100, sec, dur)
                            }
                        } else if (data.event === 'ended') {
                            setIsVideoPlaying(false)
                            onEnded()
                        }
                    }
                } catch {}
            }

            window.addEventListener('message', handleMessage)
            return () => {
                window.removeEventListener('message', handleMessage)
            }
        }, [effectiveVideoType, onReadyPlaying, onVisibilityChange, onProgress, onEnded, sendBunnyCommand])
        useEffect(() => {
            if (effectiveVideoType !== 'youtube' || !resolvedYoutubeId || !mounted) {
                return
            }

            hasYoutubeInfoDeliveryRef.current = false
            ytCurrentTimeRef.current = 0
            ytDurationRef.current = 0
            clearYoutubeHandshakeTimers()

            if (!isActive) {
                sendYoutubeCommand('stopVideo')
                isVideoLoadedRef.current = false
                setIsVideoPlaying(false)
                setIsVideoLoaded(false)
                setIsFadingIn(false)
                clearWatchdog()
                return
            }

            // Slide changed or newly active YouTube video:
            // Keep opacity strictly 0 until playerState === 1
            isVideoLoadedRef.current = false
            setIsVideoPlaying(false)
            setIsVideoLoaded(false)
            setIsFadingIn(false)

            startYoutubeWatchdog()

            return () => {
                clearWatchdog()
                clearYoutubeHandshakeTimers()
            }
        }, [
            mounted,
            resolvedYoutubeId,
            effectiveVideoType,
            isActive,
            clearWatchdog,
            clearYoutubeHandshakeTimers,
            sendYoutubeCommand,
            startYoutubeWatchdog,
        ])

        // Primary source loader for HTML5 Native video when videoUrl changes
        // CRITICAL: isMuted and isVideoLoaded are intentionally excluded from deps so muting never reloads video!
        useEffect(() => {
            if (effectiveVideoType === 'youtube') {
                return
            }

            let cancelled = false
            let cleanupMetadataListener: (() => void) | null = null

            const video = videoRef.current
            const rawCleanUrl = String(videoUrl || '').trim()
            const cleanUrl = rawCleanUrl ? cdnStreamUrl(rawCleanUrl) || cdnAssetUrl(rawCleanUrl) : ''
            if (!isActive || !cleanUrl || effectiveVideoType === 'none') {
                if (video && video.src) {
                    try {
                        video.pause()
                        video.removeAttribute('src')
                        video.load()
                    } catch {
                        // Ignore
                    }
                }
                activeUrlRef.current = ''
                destroyHls()
                isVideoLoadedRef.current = false
                setIsVideoPlaying(false)
                setIsVideoLoaded(false)
                setIsFadingIn(false)
                clearProgress()
                clearWatchdog()
                clearPauseRetry()
                return
            }

            if (!video) return

            // Prevent redundant video reload if URL has not changed and video is already loaded
            if (cleanUrl === activeUrlRef.current && isVideoLoadedRef.current) {
                return
            }

            activeUrlRef.current = cleanUrl
            isSwitchingSourceRef.current = true
            pauseRetryCountRef.current = 0
            clearPauseRetry()
            isVideoLoadedRef.current = false
            setIsVideoPlaying(false)
            setIsVideoLoaded(false)
            setIsFadingIn(false)

            // Start watchdog timer (only if not paused)
            clearWatchdog()
            if (!isPausedRef.current) {
                watchdogTimerRef.current = setTimeout(() => {
                    if (
                        !cancelled &&
                        !isPausedRef.current &&
                        !isAutoplayRejectedRef.current &&
                        (!videoRef.current || videoRef.current.currentTime === 0)
                    ) {
                        onError('VIDEO_LOAD_WATCHDOG_TIMEOUT')
                    }
                }, WATCHDOG_TIMEOUT_MS)
            }

            // Synchronously ensure muted state from ref
            video.muted = isMutedRef.current
            video.defaultMuted = isMutedRef.current

            // Check if we have a saved resume position
            const savedPos = getSavedHeroVideoTime(movieId)

            destroyHls()
            if (cleanUrl.includes('.m3u8')) {
                loadHlsSource(video, cleanUrl, savedPos, () => cancelled)
            } else {
                if (video.src !== cleanUrl) {
                    video.src = cleanUrl
                }
                const handleMetadata = () => {
                    if (
                        !cancelled &&
                        savedPos > 0 &&
                        Number.isFinite(video.duration) &&
                        savedPos < video.duration
                    ) {
                        video.currentTime = savedPos
                    }
                    video.removeEventListener('loadedmetadata', handleMetadata)
                    cleanupMetadataListener = null
                }
                video.addEventListener('loadedmetadata', handleMetadata)
                cleanupMetadataListener = () => {
                    video.removeEventListener('loadedmetadata', handleMetadata)
                }
                if (!video.src || video.src !== cleanUrl) {
                    video.load()
                }
                if (!isPausedRef.current) {
                    const playPromise = video.play()
                    if (playPromise !== undefined) {
                        playPromise.catch(() => {
                            if (cancelled) return
                            if (!video.muted) {
                                video.muted = true
                                video.defaultMuted = true
                                onAutoplayMutedFallbackRef.current?.()
                                const retry = video.play()
                                if (retry !== undefined) {
                                    retry.catch(() => {
                                        if (!cancelled) {
                                            setIsAutoplayRejected(true)
                                            setIsFadingIn(false)
                                            setIsVideoPlaying(false)
                                        }
                                    })
                                }
                            } else {
                                setIsAutoplayRejected(true)
                                setIsFadingIn(false)
                                setIsVideoPlaying(false)
                            }
                        })
                    }
                }
            }

            return () => {
                cancelled = true
                if (cleanupMetadataListener) {
                    cleanupMetadataListener()
                    cleanupMetadataListener = null
                }
                clearWatchdog()
                clearPauseRetry()
            }
        }, [
            videoUrl,
            isActive,
            movieId,
            effectiveVideoType,
            loadHlsSource,
            clearWatchdog,
            clearPauseRetry,
            clearProgress,
            destroyHls,
            onError,
        ])

        // Progress polling loop (100ms) for HTML5 native video
        useEffect(() => {
            clearProgress()

            if (effectiveVideoType === 'direct' && isVideoPlaying && !isScrubbing) {
                progressTimerRef.current = setInterval(() => {
                    const video = videoRef.current
                    if (!video) return

                    const current = video.currentTime || 0
                    const dur = video.duration || 0
                    const pct = dur > 0 ? (current / dur) * 100 : 0

                    onProgress(pct, current, dur)

                    if (current > 0 && Math.floor(current) % 2 === 0) {
                        saveHeroVideoTime(movieId, current)
                    }
                }, PROGRESS_POLL_INTERVAL_MS)
            }

            return () => {
                clearProgress()
            }
        }, [effectiveVideoType, isVideoPlaying, isScrubbing, movieId, onProgress, clearProgress])

        // Clean unmount
        useEffect(() => {
            return () => {
                clearProgress()
                clearWatchdog()
                clearYoutubeHandshakeTimers()
                clearPauseRetry()
                clearSeekTimer()
                destroyHls()
                const v = videoRef.current
                if (v) {
                    try {
                        v.pause()
                        v.removeAttribute('src')
                        v.load()
                    } catch {}
                }
            }
        }, [
            clearProgress,
            clearWatchdog,
            clearYoutubeHandshakeTimers,
            clearPauseRetry,
            clearSeekTimer,
            destroyHls,
        ])

        // Immediately tear down HLS and video media on Anti-DevTools lockdown
        useEffect(() => {
            if (typeof window === 'undefined') return
            const handleLockdown = () => {
                clearProgress()
                clearWatchdog()
                clearYoutubeHandshakeTimers()
                clearPauseRetry()
                clearSeekTimer()
                destroyHls()
                activeUrlRef.current = ''
                isVideoLoadedRef.current = false
                setIsVideoPlaying(false)
                setIsVideoLoaded(false)
                setIsFadingIn(false)
                const v = videoRef.current
                if (v) {
                    try {
                        v.pause()
                        v.removeAttribute('src')
                        v.srcObject = null
                        v.load()
                    } catch {
                        // ignore
                    }
                }
            }
            window.addEventListener(DEVTOOLS_LOCKDOWN_EVENT, handleLockdown)
            return () => {
                window.removeEventListener(DEVTOOLS_LOCKDOWN_EVENT, handleLockdown)
            }
        }, [
            clearProgress,
            clearWatchdog,
            clearYoutubeHandshakeTimers,
            clearPauseRetry,
            clearSeekTimer,
            destroyHls,
        ])

        const hasPlayablePreviewVideo = Boolean(
            isActive &&
                effectiveVideoType !== 'none' &&
                effectiveVideoType !== 'youtube' &&
                String(videoUrl || '').trim()
        )

        const bunnyOrEmbedSrc =
            mounted &&
            typeof window !== 'undefined' &&
            hasPlayablePreviewVideo &&
            (effectiveVideoType === 'bunny' || effectiveVideoType === 'embed')
                ? parseHeroVideoSource(videoUrl)?.url || videoUrl
                : ''

        // [F-M3] When a slide has no self-hosted preview video, do NOT render a redundant duplicate <img> or empty <video>
        if (!hasPlayablePreviewVideo) {
            return null
        }

        return (
            <div
                data-player-stage="true"
                className="absolute inset-0 w-full h-full overflow-hidden bg-transparent pointer-events-none select-none protect-no-select"
                style={{
                    position: 'absolute',
                    inset: 0,
                    width: '100%',
                    height: '100%',
                }}
            >
                {(effectiveVideoType === 'bunny' || effectiveVideoType === 'embed') && bunnyOrEmbedSrc ? (
                    /* 2. Bunny Stream & Embed Iframe Stage */
                    <div className="absolute inset-0 w-full h-full flex items-center justify-center overflow-hidden pointer-events-none select-none">
                        <iframe
                            ref={iframeRef}
                            src={bunnyOrEmbedSrc}
                            title="Hero Video Teaser"
                            allow="accelerometer; autoplay; encrypted-media; gyroscope; picture-in-picture; fullscreen"
                            allowFullScreen
                            scrolling="no"
                            tabIndex={-1}
                            onLoad={handleBunnyOrEmbedLoaded}
                            style={{
                                position: 'absolute',
                                top: '50%',
                                left: '50%',
                                transform: 'translate(-50%, -50%)',
                                width: '177.78vh',
                                minWidth: '100%',
                                height: '100%',
                                minHeight: '56.25vw',
                                border: 'none',
                            }}
                            className={`pointer-events-none select-none transition-opacity duration-700 ease-out ${
                                isFadingIn && isVideoPlaying ? 'opacity-100' : 'opacity-0'
                            }`}
                        />
                        <div
                            className="absolute inset-0 z-[2] pointer-events-none select-none bg-transparent"
                            aria-hidden="true"
                        />
                    </div>
                ) : (
                    /* 3. HTML5 Native Video Player (backdrop is rendered once by parent TopMovie z-[2] layer) */
                    <div className="absolute inset-0 w-full h-full overflow-hidden bg-transparent select-none">
                        <video
                            ref={videoRef}
                            src={
                                effectiveVideoType === 'direct' && cleanUrl && !cleanUrl.includes('.m3u8')
                                    ? cleanUrl
                                    : undefined
                            }
                            playsInline
                            webkit-playsinline="true"
                            x5-playsinline="true"
                            x5-video-player-type="h5-page"
                            autoPlay
                            muted={true}
                            defaultMuted={true}
                            preload="auto"
                            controls={false}
                            disablePictureInPicture
                            disableRemotePlayback
                            controlsList="nodownload noplaybackrate noremoteplayback"
                            onPlay={() => {
                                setIsFadingIn(true)
                                onReadyPlaying()
                                onVisibilityChange?.(true)
                            }}
                            onPlaying={handlePlaying}
                            onPause={handlePause}
                            onEnded={handleEnded}
                            onError={handleError}
                            onVolumeChange={(e) => {
                                const v = e.currentTarget
                                if (v.muted && !isMutedRef.current) {
                                    onAutoplayMutedFallback?.()
                                }
                            }}
                            onLoadedData={() => {
                                isVideoLoadedRef.current = true
                                setIsVideoLoaded(true)
                            }}
                            style={{
                                position: 'absolute',
                                inset: 0,
                                width: '100%',
                                height: '100%',
                                objectFit: 'cover',
                                objectPosition: 'center center',
                                filter: 'contrast(1.06) saturate(1.15) brightness(1.03)',
                            }}
                            className={`absolute inset-0 w-full h-full object-cover object-center transition-opacity duration-150 ease-out pointer-events-none ${
                                isFadingIn && isVideoPlaying ? 'opacity-100' : 'opacity-0'
                            }`}
                        >
                            {effectiveVideoType === 'direct' && cleanUrl && !cleanUrl.includes('.m3u8') && (
                                <source src={cleanUrl} type="video/mp4" />
                            )}
                        </video>

                        {/* Subtle 'Xem Preview' glass button if autoplay is rejected by browser battery-saver policy */}
                        {isAutoplayRejected && !isVideoPlaying && (
                            <div className="absolute inset-0 flex items-center justify-center z-[5] pointer-events-auto">
                                <button
                                    type="button"
                                    onClick={handleManualPreviewPlay}
                                    className="px-5 py-2.5 rounded-full bg-black/60 hover:bg-black/80 backdrop-blur-md border border-white/20 text-white font-bold text-xs sm:text-sm flex items-center gap-2.5 shadow-2xl transition-all duration-300 hover:scale-105 active:scale-95 cursor-pointer"
                                >
                                    <FaPlay className="text-xs text-[#FF5500] ml-0.5" />
                                    <span>Xem Preview</span>
                                </button>
                            </div>
                        )}

                        {/* Transparent Interactive Guard Layer (Zero Click Hijack) */}
                        <div
                            className="absolute inset-0 z-[2] pointer-events-none select-none bg-transparent"
                            aria-hidden="true"
                        />
                    </div>
                )}
            </div>
        )
    }
)

HeroVideoPlayer.displayName = 'HeroVideoPlayer'

export default HeroVideoPlayer
