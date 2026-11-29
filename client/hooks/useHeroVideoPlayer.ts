import {
    MutableRefObject,
    PointerEvent as ReactPointerEvent,
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
} from 'react'
import { Movie as IMovie } from 'interfaces'
import { useAdaptiveVideoSource } from './useAdaptiveVideoSource'
import {
    clearSavedHeroVideoTime,
    extractStrictYouTubeId,
    isValidYouTubeId,
    parseHeroVideoSource,
} from 'utils/heroVideo'

export interface HeroVideoPlayerImperativeHandle {
    loadVideoById: (videoId: string, startSeconds?: number) => void
    stopAndHide: () => void
    seekTo: (seconds: number, allowSeekAhead?: boolean) => void
    play: () => void
    pause: () => void
    setMuted: (muted: boolean) => void
    getCurrentTime: () => number
    getDuration: () => number
}

export interface UseHeroVideoPlayerOptions {
    slides: IMovie[]
    autoSwapEnabled?: boolean
    swapIntervalSec?: number
    isModalOpen?: boolean
    isPaused?: boolean
}

export interface UseHeroVideoPlayerReturn {
    activeIndex: number
    currentMovie: IMovie | null
    currentSlideKey: string
    currentMovieId: string
    currentVideoUrl: string
    currentVideoType: 'direct' | 'youtube' | 'bunny' | 'embed' | 'none'
    currentYoutubeId: string | null
    hasActiveVideo: boolean
    isVideoVisible: boolean
    isVideoPlaying: boolean
    isMuted: boolean
    videoCurrentTime: number
    videoDuration: number
    progressPct: number
    slideDurationMs: number
    isCountdownActive: boolean

    // Unified Glass Mode & Mobile Touch Wake-Up states
    isGlassMode: boolean
    isDesktopGlassMode: boolean
    isMobileGlassMode: boolean
    isMobileUiAwake: boolean
    setIsHoveringDesktopInfo: (hovering: boolean) => void
    wakeMobileUi: () => void
    toggleMobileUiAwake: () => void
    notifyMobileControlTouch: () => void

    // Scrubber state & handlers
    isScrubbing: boolean
    isScrubHovered: boolean
    scrubPreviewTime: number | null
    setIsScrubHovered: (hovered: boolean) => void
    handleScrubPointerDown: (e: ReactPointerEvent<HTMLElement>) => void
    handleScrubPointerMove: (e: ReactPointerEvent<HTMLElement>) => void
    handleScrubPointerUp: (e: ReactPointerEvent<HTMLElement>) => void

    // Actions & Player callbacks
    playerRef: MutableRefObject<HeroVideoPlayerImperativeHandle | null>
    selectSlide: (index: number) => void
    advanceToNextSlide: () => void
    toggleMute: () => void
    setMutedExplicitly: (muted: boolean) => void
    handlePlayerReadyPlaying: () => void
    handlePlayerVisibilityChange: (visible: boolean) => void
    handlePlayerProgress: (pct: number, currentTime: number, duration: number) => void
    handlePlayerEnded: () => void
    handlePlayerError: (reason: string) => void
}

const SLIDE_SWITCH_DEBOUNCE_MS = 300
const TRANSITION_LOCK_MS = 350
const WATCHDOG_TIMEOUT_MS = 12000
const ERROR_FALLBACK_DURATION_MS = 4000
const STATIC_IMAGE_DURATION_MS = 6000
// Replaced 100ms ticker with GPU-accelerated CSS keyframe scaleX and single setTimeout
const MOBILE_TOUCH_HOLD_MS = 4000
const SCRUB_SEEK_THROTTLE_MS = 100
const GLASS_MODE_DELAY_MS = 3000

const MIN_SWAP_INTERVAL_SEC = 3
const MAX_SWAP_INTERVAL_SEC = 60
const DEFAULT_SWAP_INTERVAL_SEC = 8

function resolveStaticSlideDurationMs(swapIntervalSec?: number): number {
    const parsed = Number(swapIntervalSec)
    if (!Number.isFinite(parsed) || parsed <= 0) {
        return DEFAULT_SWAP_INTERVAL_SEC * 1000
    }
    const clampedSec = Math.min(MAX_SWAP_INTERVAL_SEC, Math.max(MIN_SWAP_INTERVAL_SEC, parsed))
    return Math.round(clampedSec * 1000)
}

export function useHeroVideoPlayer({
    slides,
    autoSwapEnabled = true,
    swapIntervalSec,
    isModalOpen = false,
    isPaused = false,
}: UseHeroVideoPlayerOptions): UseHeroVideoPlayerReturn {
    const playerRef = useRef<HeroVideoPlayerImperativeHandle | null>(null)
    const configuredSlideDurationMs = resolveStaticSlideDurationMs(swapIntervalSec)

    const [activeIndex, setActiveIndex] = useState<number>(0)
    const [isVideoVisible, setIsVideoVisible] = useState<boolean>(false)
    const [isVideoPlaying, setIsVideoPlaying] = useState<boolean>(false)
    const [videoFailed, setVideoFailed] = useState<boolean>(false)
    const [isMuted, setIsMuted] = useState<boolean>(true)
    const [videoCurrentTime, setVideoCurrentTime] = useState<number>(0)
    const [videoDuration, setVideoDuration] = useState<number>(0)
    const [progressPct, setProgressPct] = useState<number>(0)
    const [fallbackDurationMs, setFallbackDurationMs] = useState<number>(configuredSlideDurationMs)

    // Keep static slide duration synced when Admin's swap_interval_sec config updates
    useEffect(() => {
        if (!videoFailed) {
            setFallbackDurationMs(configuredSlideDurationMs)
        }
    }, [configuredSlideDurationMs, videoFailed])

    // Unified Glass Mode & Mobile Wake-Up states
    const [isHoveringDesktopInfo, setIsHoveringDesktopInfoState] = useState<boolean>(false)
    const [isGlassMode, setIsGlassMode] = useState<boolean>(false)
    const [isMobileUiAwake, setIsMobileUiAwake] = useState<boolean>(false)

    // Scrubber states
    const [isScrubbing, setIsScrubbing] = useState<boolean>(false)
    const [isScrubHovered, setIsScrubHoveredState] = useState<boolean>(false)
    const [scrubPreviewTime, setScrubPreviewTime] = useState<number | null>(null)

    // Tab visibility state (SSR-safe default; actual document.hidden read in useEffect)
    const [isTabVisible, setIsTabVisible] = useState<boolean>(true)

    // Internal refs for timers & locks
    const isTransitioningRef = useRef<boolean>(false)
    const transitionTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const slideDebounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const mobileTouchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const isMobileUiAwakeRef = useRef<boolean>(false)
    const imageElapsedMsRef = useRef<number>(0)
    const isScrubbingRef = useRef<boolean>(false)
    const lastScrubSeekTsRef = useRef<number>(0)
    const scrubRectRef = useRef<{ left: number; width: number } | null>(null)
    const scrubRafIdRef = useRef<number | null>(null)
    const glassTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

    // Track document visibility so timers pause when browser tab is hidden
    useEffect(() => {
        if (typeof document === 'undefined') return
        const handleVisibilityChange = () => {
            setIsTabVisible(!document.hidden)
        }
        handleVisibilityChange()
        document.addEventListener('visibilitychange', handleVisibilityChange)
        return () => {
            document.removeEventListener('visibilitychange', handleVisibilityChange)
        }
    }, [])

    // 2. Slide & Video Source Resolution
    const slideCount = Array.isArray(slides) ? slides.length : 0
    const safeIndex =
        slideCount > 0 && activeIndex >= 0 && activeIndex < slideCount ? activeIndex : 0
    const currentMovie = slideCount > 0 ? slides[safeIndex] || slides[0] : null
    const currentSlideKey = currentMovie
        ? `${safeIndex}-${(currentMovie as any).slideId || currentMovie._id}`
        : ''
    const currentMovieId = currentMovie
        ? String(currentMovie._id || (currentMovie as any).slideId || safeIndex)
        : ''
    const nextMovie =
        slideCount > 0 ? slides[(safeIndex + 1) % slideCount] || null : null
    const adaptiveDecision = useAdaptiveVideoSource(currentMovie, nextMovie)
    const rawVideoUrl = adaptiveDecision.videoUrl

    const parsedImmediateVideo = useMemo(() => parseHeroVideoSource(rawVideoUrl), [rawVideoUrl])
    const immediateYoutubeId = useMemo(() => {
        const extracted = extractStrictYouTubeId(rawVideoUrl)
        return extracted && isValidYouTubeId(extracted) ? extracted : null
    }, [rawVideoUrl])

    // 0ms Initial Start & 300ms Debounced Manual Thumbnail Switch
    const hasInitializedFirstSlideRef = useRef<boolean>(true)
    const lastAppliedSlideKeyRef = useRef<string>(currentSlideKey)
    const isManualSelectRef = useRef<boolean>(false)
    const [debouncedVideoUrl, setDebouncedVideoUrl] = useState<string>(() =>
        parsedImmediateVideo || adaptiveDecision.videoType !== 'none' ? rawVideoUrl : ''
    )
    const [debouncedVideoType, setDebouncedVideoType] = useState<
        'direct' | 'youtube' | 'bunny' | 'embed' | 'none'
    >(() => adaptiveDecision.videoType)
    const [debouncedYoutubeId, setDebouncedYoutubeId] = useState<string | null>(
        () => immediateYoutubeId || adaptiveDecision.youtubeId || null
    )

    useEffect(() => {
        if (slideDebounceTimerRef.current) {
            clearTimeout(slideDebounceTimerRef.current)
            slideDebounceTimerRef.current = null
        }

        if (!currentSlideKey) {
            setDebouncedVideoUrl('')
            setDebouncedVideoType('none')
            setDebouncedYoutubeId(null)
            return
        }

        const isValidVideo = Boolean(parsedImmediateVideo || adaptiveDecision.videoType !== 'none')
        const nextValidVideoUrl = isValidVideo ? rawVideoUrl : ''
        const nextValidVideoType = isValidVideo ? adaptiveDecision.videoType : 'none'
        const nextValidYoutubeId = isValidVideo ? (immediateYoutubeId || adaptiveDecision.youtubeId || null) : null

        // 0ms immediate activation for the very first slide or automatic playlist advance (onEnded)
        if (!hasInitializedFirstSlideRef.current || !isManualSelectRef.current) {
            hasInitializedFirstSlideRef.current = true
            lastAppliedSlideKeyRef.current = currentSlideKey
            setDebouncedVideoUrl(nextValidVideoUrl)
            setDebouncedVideoType(nextValidVideoType)
            setDebouncedYoutubeId(nextValidYoutubeId)
            return
        }

        // If still on the same slide key (e.g. initial mount or video_url updated in-place), sync immediately
        if (lastAppliedSlideKeyRef.current === currentSlideKey) {
            setDebouncedVideoUrl(nextValidVideoUrl)
            setDebouncedVideoType(nextValidVideoType)
            setDebouncedYoutubeId(nextValidYoutubeId)
            return
        }

        lastAppliedSlideKeyRef.current = currentSlideKey
        isManualSelectRef.current = false

        if (!isValidVideo) {
            setDebouncedVideoUrl('')
            setDebouncedVideoType('none')
            setDebouncedYoutubeId(null)
            return
        }

        // Clear active video ID during the 300ms manual click debounce window so old video hides & stops immediately
        setDebouncedVideoUrl('')
        setDebouncedVideoType('none')
        setDebouncedYoutubeId(null)

        // 300ms debounce on manual thumbnail click so rapid clicking across thumbnails never spams loadVideoById
        slideDebounceTimerRef.current = setTimeout(() => {
            setDebouncedVideoUrl(nextValidVideoUrl)
            setDebouncedVideoType(nextValidVideoType)
            setDebouncedYoutubeId(nextValidYoutubeId)
            slideDebounceTimerRef.current = null
        }, SLIDE_SWITCH_DEBOUNCE_MS)

        return () => {
            if (slideDebounceTimerRef.current) {
                clearTimeout(slideDebounceTimerRef.current)
                slideDebounceTimerRef.current = null
            }
        }
    }, [currentSlideKey, rawVideoUrl, parsedImmediateVideo, immediateYoutubeId, adaptiveDecision])

    const hasActiveVideo = Boolean(
        adaptiveDecision.isVideoAllowed &&
        (parsedImmediateVideo || adaptiveDecision.videoType !== 'none') &&
        !videoFailed
    )
    const currentVideoUrl = !videoFailed ? debouncedVideoUrl : ''
    const currentVideoType = !videoFailed ? debouncedVideoType : 'none'
    const currentYoutubeId = !videoFailed ? debouncedYoutubeId : null

    // One-time mobile touch & click gesture unlocker
    useEffect(() => {
        if (typeof window === 'undefined') return
        const handleUnlock = () => {
            if (playerRef.current && hasActiveVideo) {
                playerRef.current.play()
            }
        }
        window.addEventListener('touchstart', handleUnlock, { once: true, passive: true })
        window.addEventListener('click', handleUnlock, { once: true, passive: true })
        return () => {
            window.removeEventListener('touchstart', handleUnlock)
            window.removeEventListener('click', handleUnlock)
        }
    }, [hasActiveVideo])

    const getSlideMovieId = useCallback(
        (idx: number): string => {
            if (slideCount <= 0 || idx < 0 || idx >= slideCount) return ''
            const target = slides[idx]
            if (!target) return ''
            return String(target._id || (target as any).slideId || idx)
        },
        [slides, slideCount]
    )

    const clearMobileTouchTimer = useCallback(() => {
        if (mobileTouchTimerRef.current) {
            clearTimeout(mobileTouchTimerRef.current)
            mobileTouchTimerRef.current = null
        }
    }, [])

    const resetPerSlideStates = useCallback(() => {
        imageElapsedMsRef.current = 0
        isScrubbingRef.current = false
        clearMobileTouchTimer()
        if (glassTimerRef.current) {
            clearTimeout(glassTimerRef.current)
            glassTimerRef.current = null
        }
        isMobileUiAwakeRef.current = false
        setIsMobileUiAwake(false)
        setIsVideoVisible(false)
        setIsVideoPlaying(false)
        setVideoFailed(false)
        setFallbackDurationMs(configuredSlideDurationMs)
        setProgressPct(0)
        setVideoCurrentTime(0)
        setVideoDuration(0)
        setIsGlassMode(false)
        setIsScrubbing(false)
        setScrubPreviewTime(null)
    }, [clearMobileTouchTimer, configuredSlideDurationMs])

    // 3. Infinite Auto-Advance Loop (advanceToNextSlide)
    const advanceToNextSlide = useCallback(() => {
        if (isTransitioningRef.current) return
        isTransitioningRef.current = true
        if (transitionTimerRef.current) {
            clearTimeout(transitionTimerRef.current)
        }
        transitionTimerRef.current = setTimeout(() => {
            isTransitioningRef.current = false
            transitionTimerRef.current = null
        }, TRANSITION_LOCK_MS)

        clearSavedHeroVideoTime(currentMovieId)

        if (slideCount <= 1) {
            imageElapsedMsRef.current = 0
            setProgressPct(0)
            setVideoCurrentTime(0)
            if (hasActiveVideo) {
                playerRef.current?.seekTo(0, true)
                playerRef.current?.play()
            }
            return
        }

        const nextIndex = (safeIndex + 1) % slideCount
        const nextMovieId = getSlideMovieId(nextIndex)
        if (nextMovieId) {
            clearSavedHeroVideoTime(nextMovieId)
        }

        isManualSelectRef.current = false
        resetPerSlideStates()
        setActiveIndex(nextIndex)
    }, [
        currentMovieId,
        slideCount,
        hasActiveVideo,
        safeIndex,
        getSlideMovieId,
        resetPerSlideStates,
    ])

    // 4. Manual Thumbnail Selection (selectSlide)
    const selectSlide = useCallback(
        (index: number) => {
            if (slideCount <= 0 || index < 0 || index >= slideCount) return
            if (index === safeIndex && !videoFailed) return

            clearSavedHeroVideoTime(currentMovieId)
            const targetMovieId = getSlideMovieId(index)
            if (targetMovieId) {
                clearSavedHeroVideoTime(targetMovieId)
            }

            isManualSelectRef.current = true
            playerRef.current?.stopAndHide()
            resetPerSlideStates()
            setActiveIndex(index)
        },
        [slideCount, safeIndex, videoFailed, currentMovieId, getSlideMovieId, resetPerSlideStates]
    )

    // 5. Player Error Handler & Rescue Watchdog (4500ms), Error Fallback (4000ms), Static Image Timer (6000ms)
    const handlePlayerError = useCallback(
        (_reason: string) => {
            clearMobileTouchTimer()
            isMobileUiAwakeRef.current = false
            setIsMobileUiAwake(false)
            setIsVideoVisible(false)
            setIsVideoPlaying(false)
            setVideoFailed(true)
            setFallbackDurationMs(ERROR_FALLBACK_DURATION_MS)
            imageElapsedMsRef.current = 0
            setProgressPct(0)
            setIsGlassMode(false)
            isScrubbingRef.current = false
            setIsScrubbing(false)
            setScrubPreviewTime(null)
        },
        [clearMobileTouchTimer]
    )

    // 7200ms Rescue Watchdog for active video slides that have not yet entered PLAYING state
    useEffect(() => {
        if (!currentMovie || !hasActiveVideo || videoFailed || isVideoPlaying) {
            return
        }
        if (!isTabVisible || isModalOpen || isPaused) {
            return
        }

        const watchdogTimer = setTimeout(() => {
            handlePlayerError('WATCHDOG_TIMEOUT')
        }, WATCHDOG_TIMEOUT_MS)

        return () => {
            clearTimeout(watchdogTimer)
        }
    }, [
        currentMovie,
        currentSlideKey,
        hasActiveVideo,
        videoFailed,
        isVideoPlaying,
        isTabVisible,
        isModalOpen,
        isPaused,
        handlePlayerError,
    ])

    // Static Image Slide & Error Fallback Hold Countdown Timer
    // Replaced 100ms interval ticker (10 re-renders/sec) with single timer & CSS keyframe animation
    useEffect(() => {
        const isImageOrFallbackMode = Boolean(
            currentMovie && (!hasActiveVideo || videoFailed)
        )
        if (!isImageOrFallbackMode) {
            return
        }
        if (!autoSwapEnabled || !isTabVisible || isModalOpen || isPaused || isScrubbing) {
            return
        }
        if (slideCount <= 1) {
            return
        }

        const targetDuration = videoFailed ? ERROR_FALLBACK_DURATION_MS : fallbackDurationMs
        const remainingMs = Math.max(0, targetDuration - imageElapsedMsRef.current)
        const startTs = Date.now()

        const timer = setTimeout(() => {
            imageElapsedMsRef.current = 0
            advanceToNextSlide()
        }, remainingMs)

        return () => {
            clearTimeout(timer)
            const elapsed = Date.now() - startTs
            imageElapsedMsRef.current = Math.min(targetDuration, imageElapsedMsRef.current + elapsed)
        }
    }, [
        currentMovie,
        currentSlideKey,
        hasActiveVideo,
        videoFailed,
        fallbackDurationMs,
        autoSwapEnabled,
        isTabVisible,
        isModalOpen,
        isPaused,
        isScrubbing,
        slideCount,
        advanceToNextSlide,
    ])

    // 6. Unified Glass Mode: 3000ms delay when user is inactive, instant recovery upon interaction
    const setIsHoveringDesktopInfo = useCallback((hovering: boolean) => {
        setIsHoveringDesktopInfoState(hovering)
        if (hovering) {
            if (glassTimerRef.current) {
                clearTimeout(glassTimerRef.current)
                glassTimerRef.current = null
            }
            setIsGlassMode(false)
        }
    }, [])

    // Part 3.3 — Mobile Touch Wake-Up (isMobileUiAwake with 3000ms Auto-Dim Timer)
    const wakeMobileUi = useCallback(() => {
        isMobileUiAwakeRef.current = true
        setIsMobileUiAwake(true)
        if (glassTimerRef.current) {
            clearTimeout(glassTimerRef.current)
            glassTimerRef.current = null
        }
        setIsGlassMode(false)
        clearMobileTouchTimer()
        mobileTouchTimerRef.current = setTimeout(() => {
            isMobileUiAwakeRef.current = false
            setIsMobileUiAwake(false)
            mobileTouchTimerRef.current = null
        }, GLASS_MODE_DELAY_MS)
    }, [clearMobileTouchTimer])

    const toggleMobileUiAwake = useCallback(() => {
        if (isMobileUiAwakeRef.current) {
            clearMobileTouchTimer()
            isMobileUiAwakeRef.current = false
            setIsMobileUiAwake(false)
        } else {
            wakeMobileUi()
        }
    }, [clearMobileTouchTimer, wakeMobileUi])

    const notifyMobileControlTouch = wakeMobileUi

    // Unified Glass Mode State Machine: Automatically triggers after 3000ms of user inactivity on all devices
    useEffect(() => {
        const canActivateGlass =
            isVideoPlaying &&
            isVideoVisible &&
            !isHoveringDesktopInfo &&
            !isMobileUiAwake &&
            !isScrubbing &&
            !isModalOpen &&
            isTabVisible

        if (glassTimerRef.current) {
            clearTimeout(glassTimerRef.current)
            glassTimerRef.current = null
        }

        if (canActivateGlass) {
            glassTimerRef.current = setTimeout(() => {
                setIsGlassMode(true)
                glassTimerRef.current = null
            }, GLASS_MODE_DELAY_MS)
        } else {
            setIsGlassMode(false)
        }

        return () => {
            if (glassTimerRef.current) {
                clearTimeout(glassTimerRef.current)
                glassTimerRef.current = null
            }
        }
    }, [
        isVideoPlaying,
        isVideoVisible,
        isHoveringDesktopInfo,
        isMobileUiAwake,
        isScrubbing,
        isModalOpen,
        isTabVisible,
    ])

    // 7. Direct Video Scrubber Handlers
    const setIsScrubHovered = useCallback((hovered: boolean) => {
        setIsScrubHoveredState(hovered)
        if (!hovered && !isScrubbingRef.current) {
            setScrubPreviewTime(null)
        }
    }, [])

    const computeScrubPosition = useCallback(
        (e: ReactPointerEvent<HTMLElement>): { ratio: number; targetTime: number } => {
            const rect = e.currentTarget.getBoundingClientRect()
            const ratio = Math.min(
                1,
                Math.max(0, (e.clientX - rect.left) / Math.max(1, rect.width))
            )
            const targetTime = ratio * videoDuration
            return { ratio, targetTime }
        },
        [videoDuration]
    )

    const handleScrubPointerDown = useCallback(
        (e: ReactPointerEvent<HTMLElement>) => {
            e.stopPropagation()
            e.preventDefault()
            if (!hasActiveVideo || !isVideoPlaying || videoDuration <= 0) {
                return
            }

            try {
                e.currentTarget.setPointerCapture(e.pointerId)
            } catch {
                // Ignore pointer capture errors on synthetic events
            }

            const rect = e.currentTarget.getBoundingClientRect()
            scrubRectRef.current = { left: rect.left, width: Math.max(1, rect.width) }

            isScrubbingRef.current = true
            setIsScrubbing(true)

            const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / Math.max(1, rect.width)))
            const targetTime = ratio * videoDuration
            setProgressPct(ratio * 100)
            setVideoCurrentTime(targetTime)
            setScrubPreviewTime(targetTime)

            lastScrubSeekTsRef.current = Date.now()
            playerRef.current?.seekTo(targetTime, true)
        },
        [hasActiveVideo, isVideoPlaying, videoDuration]
    )

    const handleScrubPointerMove = useCallback(
        (e: ReactPointerEvent<HTMLElement>) => {
            e.stopPropagation()
            if (!hasActiveVideo || !isVideoPlaying || videoDuration <= 0) {
                return
            }

            const clientX = e.clientX

            if (!isScrubbingRef.current) {
                const rect = scrubRectRef.current || e.currentTarget.getBoundingClientRect()
                const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / Math.max(1, rect.width)))
                const targetTime = ratio * videoDuration
                setScrubPreviewTime((prev) => (prev !== null && Math.floor(prev) === Math.floor(targetTime) ? prev : targetTime))
                return
            }

            if (scrubRafIdRef.current !== null) return

            scrubRafIdRef.current = requestAnimationFrame(() => {
                scrubRafIdRef.current = null
                if (!isScrubbingRef.current || !scrubRectRef.current) return

                const { left, width } = scrubRectRef.current
                const ratio = Math.min(1, Math.max(0, (clientX - left) / width))
                const targetTime = ratio * videoDuration

                setProgressPct(ratio * 100)
                setVideoCurrentTime(targetTime)
                setScrubPreviewTime(targetTime)

                const now = Date.now()
                if (now - lastScrubSeekTsRef.current >= SCRUB_SEEK_THROTTLE_MS) {
                    lastScrubSeekTsRef.current = now
                    playerRef.current?.seekTo(targetTime, true)
                }
            })
        },
        [hasActiveVideo, isVideoPlaying, videoDuration]
    )

    const handleScrubPointerUp = useCallback(
        (e: ReactPointerEvent<HTMLElement>) => {
            e.stopPropagation()
            if (scrubRafIdRef.current !== null) {
                cancelAnimationFrame(scrubRafIdRef.current)
                scrubRafIdRef.current = null
            }
            if (!isScrubbingRef.current) {
                return
            }

            try {
                if (e.currentTarget.hasPointerCapture?.(e.pointerId)) {
                    e.currentTarget.releasePointerCapture(e.pointerId)
                }
            } catch {
                // Ignore pointer capture release errors
            }

            isScrubbingRef.current = false
            setIsScrubbing(false)

            if (!hasActiveVideo || !isVideoPlaying || videoDuration <= 0) {
                setScrubPreviewTime(null)
                scrubRectRef.current = null
                return
            }

            const rect = scrubRectRef.current || e.currentTarget.getBoundingClientRect()
            const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / Math.max(1, rect.width)))
            const targetTime = ratio * videoDuration
            setProgressPct(ratio * 100)
            setVideoCurrentTime(targetTime)
            setScrubPreviewTime(isScrubHovered ? targetTime : null)
            scrubRectRef.current = null

            playerRef.current?.seekTo(targetTime, true)
            playerRef.current?.play()
        },
        [hasActiveVideo, isVideoPlaying, videoDuration, isScrubHovered]
    )

    // 8. Player Action & Lifecycle Callbacks
    const toggleMute = useCallback(() => {
        setIsMuted((prev) => {
            const next = !prev
            playerRef.current?.setMuted(next)
            return next
        })
    }, [])

    const setMutedExplicitly = useCallback((muted: boolean) => {
        setIsMuted(muted)
        playerRef.current?.setMuted(muted)
    }, [])

    const handlePlayerReadyPlaying = useCallback(() => {
        setVideoFailed(false)
        setIsVideoPlaying(true)
    }, [])

    const handlePlayerVisibilityChange = useCallback((visible: boolean) => {
        setIsVideoVisible(visible)
        if (visible) {
            setVideoFailed(false)
            setIsVideoPlaying(true)
        } else {
            setIsVideoPlaying(false)
        }
    }, [])

    const handlePlayerProgress = useCallback(
        (pct: number, currentTime: number, duration: number) => {
            if (Number.isFinite(duration) && duration > 0) {
                setVideoDuration((prev) => (Math.abs(prev - duration) < 0.05 ? prev : duration))
            }
            if (isScrubbingRef.current) {
                return
            }
            if (Number.isFinite(currentTime) && currentTime >= 0) {
                setVideoCurrentTime((prev) =>
                    Math.floor(prev) === Math.floor(currentTime) ? prev : currentTime
                )
            }
            if (Number.isFinite(pct)) {
                const clamped = Math.min(100, Math.max(0, pct))
                setProgressPct((prev) => (Math.abs(prev - clamped) < 0.25 ? prev : clamped))
            }
        },
        []
    )

    const handlePlayerEnded = useCallback(() => {
        clearSavedHeroVideoTime(currentMovieId)
        advanceToNextSlide()
    }, [currentMovieId, advanceToNextSlide])

    // Cleanup all timers on unmount
    useEffect(() => {
        return () => {
            if (scrubRafIdRef.current !== null) {
                cancelAnimationFrame(scrubRafIdRef.current)
                scrubRafIdRef.current = null
            }
            scrubRectRef.current = null
            if (transitionTimerRef.current) {
                clearTimeout(transitionTimerRef.current)
                transitionTimerRef.current = null
            }
            if (slideDebounceTimerRef.current) {
                clearTimeout(slideDebounceTimerRef.current)
                slideDebounceTimerRef.current = null
            }
            if (mobileTouchTimerRef.current) {
                clearTimeout(mobileTouchTimerRef.current)
                mobileTouchTimerRef.current = null
            }
            if (glassTimerRef.current) {
                clearTimeout(glassTimerRef.current)
                glassTimerRef.current = null
            }
        }
    }, [])

    const currentSlideDurationMs = videoFailed ? ERROR_FALLBACK_DURATION_MS : fallbackDurationMs
    const isCountdownActive = Boolean(
        currentMovie &&
        (!hasActiveVideo || videoFailed || !isVideoPlaying) &&
        autoSwapEnabled &&
        slideCount > 1
    )

    return {
        activeIndex: safeIndex,
        currentMovie,
        currentSlideKey,
        currentMovieId,
        currentVideoUrl,
        currentVideoType,
        currentYoutubeId,
        hasActiveVideo,
        isVideoVisible,
        isVideoPlaying,
        isMuted,
        videoCurrentTime,
        videoDuration,
        progressPct,
        slideDurationMs: currentSlideDurationMs,
        isCountdownActive,

        isGlassMode,
        isDesktopGlassMode: isGlassMode,
        isMobileGlassMode: isGlassMode,
        isMobileUiAwake,
        setIsHoveringDesktopInfo,
        wakeMobileUi,
        toggleMobileUiAwake,
        notifyMobileControlTouch,

        isScrubbing,
        isScrubHovered,
        scrubPreviewTime,
        setIsScrubHovered,
        handleScrubPointerDown,
        handleScrubPointerMove,
        handleScrubPointerUp,

        playerRef,
        selectSlide,
        advanceToNextSlide,
        toggleMute,
        setMutedExplicitly,
        handlePlayerReadyPlaying,
        handlePlayerVisibilityChange,
        handlePlayerProgress,
        handlePlayerEnded,
        handlePlayerError,
    }
}
