import React, {
    FunctionComponent,
    useEffect,
    useState,
    useRef,
    useCallback,
    useMemo,
} from 'react'
import dynamic from 'next/dynamic'
import { motion, AnimatePresence } from 'framer-motion'
import { Volume2, VolumeX, X, ExternalLink } from 'lucide-react'
import { MovieTopRatedState } from 'reducers/movie'
import { ReduxState } from 'store'
import { useSelector } from 'react-redux'
import { baseUrl, FALLBACK_POSTER, useSiteConfig } from 'utils/index'
import {
    getHeroBackdropUrl,
    getHeroFallbackBackdropUrl,
    getHeroObjectPosition,
} from 'utils/heroMedia'
import { normalizeText, sanitizeBannerCtaLink } from 'utils/text'
import { Movie as IMovie } from 'interfaces'
import { useHeroVideoPlayer } from 'hooks/useHeroVideoPlayer'
import { useViewportMode } from 'hooks/useViewportMode'
import { useAds } from 'contexts/AdContext'
import CreativeMediaRenderer, { sendAdTelemetryBeacon } from 'components/shared/CreativeMediaRenderer'
import HeroVideoPlayer from './HeroVideoPlayer'
import type { HeroBannerLayoutProps, HeroLayoutSharedProps } from './HeroBannerLayout'
import {
    useMovieHover,
    useMovieBookmarked,
    copyTextToClipboard,
} from './MovieHoverContext'

const HeroBannerLayout = dynamic<HeroBannerLayoutProps>(
    () => import('./HeroBannerLayout'),
    { ssr: false }
)

function clampImageScale(val: unknown): number {
    const rawScale = typeof val === 'number' ? val : Number(val)
    return Number.isFinite(rawScale) ? Math.min(2.2, Math.max(1.0, rawScale)) : 1.0
}

function cleanHeroDescription(raw?: string): string {
    const defaultText =
        'Khám phá siêu phẩm điện ảnh đặc sắc với chất lượng hình ảnh 4K sắc nét, âm thanh sống động và phụ đề chuẩn tại MeoPhim.'
    if (!raw) {
        return defaultText
    }
    const cleaned = normalizeText(raw)
        .replace(/<br\s*\/?>/gi, ' ')
        .replace(/<\/p>/gi, ' ')
        .replace(/<[^>]+>/g, '')
        .replace(/&nbsp;/gi, ' ')
        .replace(/&amp;/gi, '&')
        .replace(/&quot;/gi, '"')
        .replace(/&#39;|&apos;/gi, "'")
        .replace(/&lt;/gi, '<')
        .replace(/&gt;/gi, '>')
        .replace(/trumphim(\.[a-z0-9]+)?/gi, 'MeoPhim')
        .replace(/trùm\s*phim/gi, 'MeoPhim')
        .replace(/\s+/g, ' ')
        .trim()

    return cleaned || defaultText
}

export interface TopMovieProps {
    featuredMovies?: IMovie[]
    initialHeroData?: {
        settings?: {
            auto_swap_slides?: boolean
            swap_interval_sec?: number
            auto_fill_enabled?: boolean
            max_hero_slides?: number
        }
        items?: any[]
    } | null
    isAdminInteracting?: boolean
    onVideoPlayingChange?: (isPlaying: boolean) => void
}

export const TopMovie: FunctionComponent<TopMovieProps> = ({
    featuredMovies,
    initialHeroData = null,
    isAdminInteracting = false,
    onVideoPlayingChange,
}) => {
    const viewport = useViewportMode()
    const { config: siteConfig } = useSiteConfig()
    const { toggleBookmark, showToast } = useMovieHover()
    const movieTopRated = useSelector(
        (state: ReduxState) => state.movieTopRated as MovieTopRatedState
    )
    const { loading } = movieTopRated

    const [heroSettings, setHeroSettings] = useState<{
        auto_swap_slides: boolean
        swap_interval_sec: number
        auto_fill_enabled: boolean
        max_hero_slides: number
    }>(() => ({
        auto_swap_slides: true,
        swap_interval_sec: 8,
        auto_fill_enabled: true,
        max_hero_slides: 5,
        ...(initialHeroData?.settings || {}),
    }))
    const [heroApiItems, setHeroApiItems] = useState<any[]>(() =>
        Array.isArray(initialHeroData?.items) ? initialHeroData!.items! : []
    )
    const [isHeroLoaded, setIsHeroLoaded] = useState<boolean>(() =>
        Boolean(initialHeroData && Array.isArray(initialHeroData.items))
    )

    const hasInitialHeroItems = Boolean(
        initialHeroData && Array.isArray(initialHeroData.items) && initialHeroData.items.length > 0
    )

    // Sync if initialHeroData prop arrives/updates from SSR
    useEffect(() => {
        if (initialHeroData?.settings) {
            setHeroSettings((prev) => ({ ...prev, ...initialHeroData.settings }))
        }
        if (Array.isArray(initialHeroData?.items)) {
            if (initialHeroData.items.length > 0) {
                setHeroApiItems(initialHeroData.items)
            }
            setIsHeroLoaded(true)
        }
    }, [initialHeroData])

    // Fetch public hero banners & settings from backend only when SSR did not provide hero items
    useEffect(() => {
        if (hasInitialHeroItems) {
            return undefined
        }
        let isMounted = true
        const controller =
            typeof AbortController !== 'undefined' ? new AbortController() : null
        fetch(`${baseUrl}/api/hero-banners/`, {
            signal: controller?.signal,
        })
            .then((res) => (res.ok ? res.json() : null))
            .then((data) => {
                if (!isMounted) return
                if (data) {
                    if (data.settings) {
                        setHeroSettings((prev) => ({ ...prev, ...data.settings }))
                    }
                    if (Array.isArray(data.items)) {
                        setHeroApiItems(data.items)
                    }
                }
                setIsHeroLoaded(true)
            })
            .catch((err) => {
                if (!isMounted || err?.name === 'AbortError') return
                setIsHeroLoaded(true)
            })
        return () => {
            isMounted = false
            controller?.abort()
        }
    }, [hasInitialHeroItems])

    const [hasUserInteracted, setHasUserInteracted] = useState<boolean>(false)
    const [failedImageUrls, setFailedImageUrls] = useState<Record<string, boolean>>({})

    // Tab visibility & Intersection Observer states (SSR-safe initial values)
    const [isTabVisible, setIsTabVisible] = useState<boolean>(true)
    const [isInViewport, setIsInViewport] = useState<boolean>(true)

    const heroSectionRef = useRef<HTMLElement | null>(null)
    const mobileProgressBarRef = useRef<HTMLSpanElement>(null)
    const desktopProgressBarRef = useRef<HTMLSpanElement>(null)
    const mobileThumbDotRef = useRef<HTMLSpanElement>(null)
    const desktopThumbDotRef = useRef<HTMLSpanElement>(null)

    const hasFeaturedProp = Boolean(featuredMovies && featuredMovies.length > 0)

    // Canonical field mapping: strictly prioritize Admin overrides over Movie defaults
    const baseList: IMovie[] = useMemo(() => {
        if (heroApiItems.length > 0) {
            return heroApiItems.map((item) => {
                const movieObj = item.movie || {}
                const adminTitleRaw = typeof item.title === 'string' ? item.title.trim() : ''
                const resolvedTitleRaw =
                    typeof item.resolved_title === 'string' ? item.resolved_title.trim() : ''
                const movieNameRaw = typeof movieObj.name === 'string' ? movieObj.name.trim() : ''

                const hasCustomAdminTitle = Boolean(
                    movieNameRaw &&
                        ((adminTitleRaw &&
                            normalizeText(adminTitleRaw) !== normalizeText(movieNameRaw)) ||
                            (resolvedTitleRaw &&
                                normalizeText(resolvedTitleRaw) !== normalizeText(movieNameRaw)))
                )

                const resolvedImageUrl =
                    item.resolved_image_url ||
                    item.image_url ||
                    item.custom_image_url ||
                    item.hero_backdrop_url ||
                    item.custom_backdrop ||
                    movieObj.hero_backdrop_url ||
                    movieObj.backdrop_url ||
                    movieObj.poster_url ||
                    ''

                const movieFallbackBackdrop =
                    movieObj.hero_backdrop_url ||
                    movieObj.backdrop_url ||
                    movieObj.poster_url ||
                    ''

                return {
                    ...movieObj,
                    _id: movieObj._id || item.movie_id || item.id || item._id,
                    name: normalizeText(
                        item.resolved_title || item.title || movieObj.name || 'Phim nổi bật'
                    ),
                    origin_name: normalizeText(movieObj.origin_name || ''),
                    slug: movieObj.slug || '',
                    description: normalizeText(
                        item.resolved_description ||
                            item.description ||
                            item.subtitle ||
                            movieObj.description ||
                            ''
                    ),
                    resolved_image_url: resolvedImageUrl,
                    movie_fallback_backdrop: movieFallbackBackdrop,
                    image_url: item.image_url || '',
                    custom_image_url: item.custom_image_url || '',
                    hero_backdrop_url:
                        item.hero_backdrop_url ||
                        item.custom_backdrop ||
                        movieObj.hero_backdrop_url ||
                        '',
                    custom_backdrop: item.custom_backdrop || movieObj.custom_backdrop || '',
                    mobile_backdrop_url:
                        item.hero_mobile_backdrop_url ||
                        item.mobile_backdrop_url ||
                        movieObj.hero_mobile_backdrop_url ||
                        movieObj.mobile_backdrop_url ||
                        item.custom_mobile_backdrop ||
                        '',
                    title_logo_url: hasCustomAdminTitle
                        ? ''
                        : item.title_logo_url || movieObj.title_logo_url || '',
                    title_logo_x: Number.isFinite(
                        Number(item.title_logo_x ?? item.crop_transform?.title_logo_x ?? movieObj.title_logo_x)
                    )
                        ? Number(item.title_logo_x ?? item.crop_transform?.title_logo_x ?? movieObj.title_logo_x)
                        : 0,
                    title_logo_y: Number.isFinite(
                        Number(item.title_logo_y ?? item.crop_transform?.title_logo_y ?? movieObj.title_logo_y)
                    )
                        ? Number(item.title_logo_y ?? item.crop_transform?.title_logo_y ?? movieObj.title_logo_y)
                        : 0,
                    title_logo_scale: Number.isFinite(
                        Number(item.title_logo_scale ?? item.crop_transform?.title_logo_scale ?? movieObj.title_logo_scale)
                    )
                        ? Number(item.title_logo_scale ?? item.crop_transform?.title_logo_scale ?? movieObj.title_logo_scale)
                        : 1.0,
                    card_backdrop_url:
                        item.card_backdrop_url || movieObj.card_backdrop_url || '',
                    backdrop_url: movieObj.backdrop_url || '',
                    thumb_url: movieObj.thumb_url || '',
                    poster_url: movieObj.poster_url || '',
                    image: movieObj.image || '',
                    badge_text: normalizeText(
                        item.resolved_badge || item.badge_text || item.badge || ''
                    ),
                    cta_link: item.resolved_cta_link || item.cta_link || '',
                    video_url:
                        item.resolved_video_url ||
                        item.video_url ||
                        item.teaser_url ||
                        item.preview_video_url ||
                        movieObj.resolved_video_url ||
                        movieObj.video_url ||
                        movieObj.trailer_url ||
                        movieObj.preview_video_url ||
                        '',
                    trailer_url:
                        item.trailer_url ||
                        movieObj.trailer_url ||
                        item.video_url ||
                        '',
                    preview_video_url:
                        item.preview_video_url ||
                        item.teaser_url ||
                        movieObj.preview_video_url ||
                        item.video_url ||
                        movieObj.video_url ||
                        '',
                    hero_video_desktop_url:
                        item.hero_video_desktop_url ||
                        movieObj.hero_video_desktop_url ||
                        '',
                    hero_video_mobile_url:
                        item.hero_video_mobile_url ||
                        movieObj.hero_video_mobile_url ||
                        '',
                    hero_video_source_url:
                        item.hero_video_source_url ||
                        item.video_url ||
                        movieObj.trailer_url ||
                        '',
                    hero_focal_x:
                        item.hero_focal_x ??
                        item.image_focal_x ??
                        movieObj.hero_focal_x ??
                        movieObj.image_focal_x ??
                        50,
                    hero_focal_y:
                        item.hero_focal_y ??
                        item.image_focal_y ??
                        movieObj.hero_focal_y ??
                        movieObj.image_focal_y ??
                        20,
                    image_focal_x:
                        item.hero_focal_x ??
                        item.image_focal_x ??
                        movieObj.hero_focal_x ??
                        movieObj.image_focal_x ??
                        50,
                    image_focal_y:
                        item.hero_focal_y ??
                        item.image_focal_y ??
                        movieObj.hero_focal_y ??
                        movieObj.image_focal_y ??
                        20,
                    image_scale: clampImageScale(item.image_scale ?? movieObj.image_scale ?? 1.0),
                    is_pinned: item.is_pinned,
                    slideId: item.id || item._id,
                    backdrop_sharpness:
                        item.movie_backdrop_sharpness ?? movieObj.backdrop_sharpness,
                    backdrop_width: item.movie_backdrop_width ?? movieObj.backdrop_width,
                    backdrop_height: item.movie_backdrop_height ?? movieObj.backdrop_height,
                    is_hero_eligible:
                        item.movie_is_hero_eligible ?? movieObj.is_hero_eligible,
                } as IMovie
            })
        }
        // If initialHeroData is passed or featuredMovies is available, don't return [] — render the first available slide immediately
        if (heroSettings.auto_fill_enabled !== false && hasFeaturedProp && featuredMovies && featuredMovies.length > 0) {
            return featuredMovies.map((m) => ({
                ...m,
                name: normalizeText(m.name || 'Phim nổi bật'),
                origin_name: normalizeText(m.origin_name || ''),
                description: normalizeText(m.description || ''),
                movie_fallback_backdrop:
                    m.hero_backdrop_url || (m as any).backdrop_url || m.poster_url || '',
                trailer_url: (m as any).trailer_url || '',
                preview_video_url: (m as any).preview_video_url || '',
                hero_video_desktop_url: (m as any).hero_video_desktop_url || '',
                hero_video_mobile_url: (m as any).hero_video_mobile_url || '',
                hero_video_source_url:
                    (m as any).hero_video_source_url || (m as any).trailer_url || '',
                video_url:
                    m.resolved_video_url ||
                    m.video_url ||
                    (m as any).trailer_url ||
                    m.preview_video_url ||
                    '',
            })) as IMovie[]
        }
        if (!isHeroLoaded) return []
        return []
    }, [heroApiItems, isHeroLoaded, heroSettings.auto_fill_enabled, hasFeaturedProp, featuredMovies])

    const { getAdsForPosition, trackImpression } = useAds()
    const heroSlideAds = getAdsForPosition('hero_slide')
    const heroTriggerAds = getAdsForPosition('hero_trigger')
    const [heroTriggerModalAd, setHeroTriggerModalAd] = useState<any>(null)

    const sponsoredSlides = useMemo<IMovie[]>(() => {
        if (!heroSlideAds || heroSlideAds.length === 0) return []
        return heroSlideAds.map((ad) => ({
            _id: `ad_slide_${ad._id}`,
            ad_id: ad._id,
            slideId: `ad_slide_${ad._id}`,
            name: ad.title || 'Đối Tác Tài Trợ',
            origin_name: 'Nhà Tài Trợ',
            slug: '',
            description: ad.title || 'Ưu đãi đặc biệt từ đối tác tài trợ MeoPhim',
            resolved_image_url: ad.media_url,
            hero_backdrop_url: ad.media_url,
            custom_backdrop: ad.media_url,
            badge: ad.badge_label || 'Tài Trợ',
            badge_text: ad.badge_label || 'Tài Trợ',
            is_sponsored: true,
            target_url: ad.target_url,
            cta_link: ad.target_url,
            cta_text: ad.cta_text || 'Khám phá ngay',
            video_url: '',
        } as any))
    }, [heroSlideAds])

    const maxSlides = Math.max(1, heroSettings.max_hero_slides || 5)
    const previewList = useMemo(() => {
        if (sponsoredSlides.length === 0) {
            return baseList.slice(0, maxSlides)
        }
        const editorialQuota = Math.max(0, maxSlides - sponsoredSlides.length)
        return [...baseList.slice(0, editorialQuota), ...sponsoredSlides]
    }, [baseList, sponsoredSlides, maxSlides])
    const slideCount = previewList.length

    const isHeroPlaybackPaused =
        !isInViewport ||
        !isTabVisible ||
        isAdminInteracting

    const effectiveSwapIntervalSec = useMemo(() => {
        const raw =
            heroSettings.swap_interval_sec ??
            (siteConfig as any)?.swap_interval_sec ??
            8
        const parsed = Number(raw)
        if (!Number.isFinite(parsed) || parsed <= 0) return 8
        return Math.min(60, Math.max(3, parsed))
    }, [heroSettings.swap_interval_sec, siteConfig])

    const heroPlayer = useHeroVideoPlayer({
        slides: previewList,
        autoSwapEnabled: heroSettings.auto_swap_slides,
        swapIntervalSec: effectiveSwapIntervalSec,
        isModalOpen: isAdminInteracting,
        isPaused: isHeroPlaybackPaused,
    })

    const {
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
        slideDurationMs,
        isCountdownActive,
        isDesktopGlassMode,
        isMobileGlassMode,
        setIsHoveringDesktopInfo,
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
        toggleMute,
        setMutedExplicitly,
        handlePlayerReadyPlaying,
        handlePlayerVisibilityChange,
        handlePlayerProgress,
        handlePlayerEnded,
        handlePlayerError,
    } = heroPlayer

    const rawIsMobileUiAwake = (heroPlayer as any).isMobileUiAwake
    const rawWakeMobileUi = (heroPlayer as any).wakeMobileUi
    const rawToggleMobileUiAwake = (heroPlayer as any).toggleMobileUiAwake

    const isMobileUiAwake =
        typeof rawIsMobileUiAwake === 'boolean' ? rawIsMobileUiAwake : !isMobileGlassMode

    const handleWakeMobileControls = useCallback(() => {
        if (typeof rawWakeMobileUi === 'function') {
            rawWakeMobileUi()
        }
        notifyMobileControlTouch()
    }, [rawWakeMobileUi, notifyMobileControlTouch])

    const handleMobileBackgroundTap = useCallback(
        (e: React.MouseEvent<HTMLElement>) => {
            const target = e.target as HTMLElement | null
            if (
                target &&
                target.closest(
                    'button, a, [role="slider"], [data-hero-interactive="true"]'
                )
            ) {
                return
            }
            if (typeof rawToggleMobileUiAwake === 'function') {
                rawToggleMobileUiAwake()
            } else {
                handleWakeMobileControls()
            }
        },
        [rawToggleMobileUiAwake, handleWakeMobileControls]
    )

    // Notify parent Home page when Hero video is actively visible & playing (for First Row Cinema Glass)
    const isBackdropRevealingVideo = Boolean(isVideoVisible && isVideoPlaying)
    useEffect(() => {
        onVideoPlayingChange?.(isBackdropRevealingVideo)
    }, [isBackdropRevealingVideo, onVideoPlayingChange])

    useEffect(() => {
        return () => {
            onVideoPlayingChange?.(false)
        }
    }, [onVideoPlayingChange])

    // Imperative 60fps synchronization of progress bar scaleX and glowing thumb dot across Mobile & Desktop strips
    // GPU-accelerated transform: translateX replaces style.left to prevent layout reflow during slide progress
    useEffect(() => {
        const clamped = Number.isFinite(progressPct) ? Math.min(100, Math.max(0, progressPct)) : 0
        if (!isCountdownActive) {
            const transformValue = `scaleX(${clamped / 100})`
            if (mobileProgressBarRef.current) {
                mobileProgressBarRef.current.style.transform = transformValue
            }
            if (desktopProgressBarRef.current) {
                desktopProgressBarRef.current.style.transform = transformValue
            }
        }
        const translateValue = `translateX(${clamped}%)`
        if (mobileThumbDotRef.current) {
            mobileThumbDotRef.current.style.transform = translateValue
        }
        if (desktopThumbDotRef.current) {
            desktopThumbDotRef.current.style.transform = translateValue
        }
    }, [progressPct, isCountdownActive])

    const isBookmarked = useMovieBookmarked(
        currentMovie?._id || '',
        Boolean((currentMovie as any)?.is_bookmarked)
    )

    // Pause video/countdown when browser tab is hidden (NEVER unmounts iframe)
    useEffect(() => {
        if (typeof document === 'undefined') return undefined
        const handleVisibilityChange = () => {
            setIsTabVisible(document.visibilityState !== 'hidden')
        }
        handleVisibilityChange()
        document.addEventListener('visibilitychange', handleVisibilityChange)
        return () => {
            document.removeEventListener('visibilitychange', handleVisibilityChange)
        }
    }, [])

    // Pause video/countdown when Hero section scrolls out of viewport (threshold: 0.05 for immediate initial activation)
    const hasSlides = slideCount > 0
    useEffect(() => {
        if (!hasSlides || typeof IntersectionObserver === 'undefined') return undefined
        const el = heroSectionRef.current
        if (!el) return undefined

        const observer = new IntersectionObserver(
            (entries) => {
                const entry = entries[entries.length - 1]
                if (entry) {
                    setIsInViewport(entry.isIntersecting)
                }
            },
            { threshold: 0.05 }
        )
        observer.observe(el)
        return () => observer.disconnect()
    }, [hasSlides])

    const handleSelectSlide = useCallback(
        (idx: number) => {
            setHasUserInteracted(true)
            selectSlide(idx)

            // Hero Trigger Ad check with frequency capping (honors 0 = always trigger)
            if (heroTriggerAds.length > 0) {
                const triggerAd = heroTriggerAds[0]
                const rawCap = triggerAd.frequency_capping_minutes
                const cappingMins =
                    typeof rawCap === 'number' && Number.isFinite(rawCap)
                        ? Math.max(0, rawCap)
                        : 20
                const capKey = `hero_trigger_cap_${triggerAd._id}`
                try {
                    const lastShown = parseInt(localStorage.getItem(capKey) || '0', 10)
                    const now = Date.now()
                    if (cappingMins === 0 || now - lastShown > cappingMins * 60 * 1000) {
                        localStorage.setItem(capKey, String(now))
                        setHeroTriggerModalAd(triggerAd)
                        trackImpression(triggerAd._id)
                    }
                } catch {
                    // ignore storage errors
                }
            }
        },
        [selectSlide, heroTriggerAds, trackImpression]
    )

    // Track impression whenever a sponsored hero_slide is actively displayed
    useEffect(() => {
        if ((currentMovie as any)?.is_sponsored && (currentMovie as any)?.ad_id) {
            trackImpression(String((currentMovie as any).ad_id))
        }
    }, [currentMovie, trackImpression])

    const userExplicitlyMutedRef = useRef<boolean>(false)
    const pendingAutoUnmuteRef = useRef<boolean>(false)

    const handleToggleMute = useCallback(() => {
        setHasUserInteracted(true)
        if (!isMuted) {
            // Người dùng chủ động bấm tắt tiếng -> ghi nhớ không tự động bật lại
            userExplicitlyMutedRef.current = true
            pendingAutoUnmuteRef.current = false
        } else {
            // Người dùng chủ động bật tiếng
            userExplicitlyMutedRef.current = false
            pendingAutoUnmuteRef.current = false
        }
        toggleMute()
    }, [isMuted, toggleMute])

    const handleAutoplayMutedFallback = useCallback(() => {
        // Trình duyệt chặn autoplay có tiếng -> fallback sang tắt tiếng để không đứng hình
        if (!userExplicitlyMutedRef.current) {
            pendingAutoUnmuteRef.current = true
        }
        setMutedExplicitly(true)
    }, [setMutedExplicitly])

    // Lắng nghe tương tác đầu tiên của người dùng trên trang để tự động mở tiếng lại nếu bị browser chặn ban đầu
    useEffect(() => {
        if (typeof window === 'undefined') return

        const cleanupListeners = () => {
            window.removeEventListener('click', handleFirstInteraction, true)
            window.removeEventListener('keydown', handleFirstInteraction, true)
        }

        const handleFirstInteraction = (e: Event) => {
            // Nếu người dùng click trúng nút toggle loa thì nhường cho handleToggleMute xử lý
            if ((e.target as Element)?.closest?.('[data-hero-mute-toggle="true"]')) {
                cleanupListeners()
                return
            }

            setHasUserInteracted(true)

            if (pendingAutoUnmuteRef.current && !userExplicitlyMutedRef.current) {
                pendingAutoUnmuteRef.current = false
                setMutedExplicitly(false)
                playerRef.current?.play()
            }
            cleanupListeners()
        }

        window.addEventListener('click', handleFirstInteraction, { capture: true, passive: true })
        window.addEventListener('keydown', handleFirstInteraction, { capture: true, passive: true })

        return () => {
            cleanupListeners()
        }
    }, [setMutedExplicitly, playerRef])

    // Smart image onError fallback: external URL -> movie_fallback_backdrop -> FALLBACK_POSTER
    const markImageFailed = useCallback((failedUrl: string) => {
        if (!failedUrl || failedUrl === FALLBACK_POSTER) return
        setFailedImageUrls((prev) => (prev[failedUrl] ? prev : { ...prev, [failedUrl]: true }))
    }, [])

    const heroDeviceMode: 'desktop' | 'mobile' | 'tv' = viewport.isMobile
        ? 'mobile'
        : viewport.isTV
        ? 'tv'
        : 'desktop'

    const resolveSlideImageSrc = useCallback(
        (movieItem: any): string => {
            const primary = getHeroBackdropUrl(movieItem, heroDeviceMode)
            if (primary && primary !== FALLBACK_POSTER && !failedImageUrls[primary]) {
                return primary
            }
            const fallback = getHeroFallbackBackdropUrl(movieItem)
            if (
                fallback &&
                fallback !== FALLBACK_POSTER &&
                fallback !== primary &&
                !failedImageUrls[fallback]
            ) {
                return fallback
            }
            return FALLBACK_POSTER
        },
        [failedImageUrls, heroDeviceMode]
    )

    const handleShareMovie = useCallback(
        async (movie: IMovie) => {
            const encodedSlug = encodeURIComponent(String(movie.slug || movie._id || ''))
            const shareUrl =
                typeof window !== 'undefined'
                    ? `${window.location.origin}/phim/${encodedSlug}`
                    : `/phim/${encodedSlug}`
            const copied = await copyTextToClipboard(shareUrl)
            if (copied) {
                showToast('Đã sao chép liên kết', 'success')
            } else {
                showToast('Không thể sao chép liên kết', 'error')
            }
        },
        [showToast]
    )

    const currentDescription = currentMovie?.description
    const sanitizedSynopsis = useMemo(
        () => cleanHeroDescription(currentDescription),
        [currentDescription]
    )

    const currentCtaLink = (currentMovie as any)?.cta_link
    const currentSlugOrId = currentMovie
        ? String(currentMovie.slug || currentMovie._id || '').trim()
        : ''
    const resolvedCtaLink = useMemo(() => {
        const defaultWatchHref = currentSlugOrId
            ? `/movie/${encodeURIComponent(currentSlugOrId)}`
            : '/'
        return sanitizeBannerCtaLink(currentCtaLink, defaultWatchHref)
    }, [currentCtaLink, currentSlugOrId])

    if (!isHeroLoaded || (loading && slideCount === 0)) {
        return (
            <div className="relative w-full h-[88svh] min-h-[620px] max-h-[92svh] lg:h-[96vh] lg:min-h-[680px] lg:max-h-[1080px] xl:h-[100vh] bg-[var(--bg-page)] animate-pulse" />
        )
    }

    if (!currentMovie) {
        return <div className="pt-24 sm:pt-28" />
    }

    const heroBackdrop = resolveSlideImageSrc(currentMovie)
    const heroObjectPosition = getHeroObjectPosition(currentMovie)
    const safeImageScale = clampImageScale((currentMovie as any)?.image_scale ?? 1.0)
    const ratingValue = currentMovie.rating ? Number(currentMovie.rating).toFixed(1) : '9.5'
    const releaseYear = currentMovie.releasedAt
        ? currentMovie.releasedAt.substring(0, 4)
        : currentMovie.year || 2026
    const rawQuality =
        (currentMovie as any).quality ||
        currentMovie.quality_status ||
        (currentMovie.stream_type === 'hls' ? '4K' : 'FHD')
    const upperQuality = String(rawQuality).trim().toUpperCase()
    const qualityBadgeLabel = upperQuality.includes('VIETSUB')
        ? upperQuality
        : `${upperQuality} VIETSUB`
    const ageRating = String((currentMovie as any).age_rating || 'T16').trim()
    const countryLabel = normalizeText(currentMovie.country || 'Quốc tế')
    const isExternalCta = /^https?:\/\//i.test(resolvedCtaLink)

    // Clean badge logic: eliminate 100% "GHIM THỦ CÔNG" traces
    const rawBadge = normalizeText(String((currentMovie as any)?.badge_text || '').trim())
    const isManualPin = /ghim\s*thủ\s*công/i.test(rawBadge)
    const displayBadge =
        !isManualPin && rawBadge
            ? rawBadge
            : safeIndex === 0
            ? 'TOP #1 THỊNH HÀNH'
            : 'MEOPHIM ĐỘC QUYỀN'

    const sharedLayoutProps: Omit<
        HeroLayoutSharedProps,
        'progressBarRef' | 'thumbDotRef'
    > = {
        previewList,
        safeIndex,
        currentMovie,
        currentSlideKey,
        displayBadge,
        ratingValue,
        ageRating,
        qualityBadgeLabel,
        releaseYear,
        countryLabel,
        sanitizedSynopsis,
        resolvedCtaLink,
        isExternalCta,
        isBookmarked,
        hasActiveVideo,
        isVideoPlaying,
        isMuted,
        videoCurrentTime,
        videoDuration,
        progressPct,
        slideDurationMs,
        isCountdownActive,
        isPaused: isHeroPlaybackPaused,
        isScrubbing,
        isScrubHovered,
        scrubPreviewTime,
        setIsScrubHovered,
        onScrubPointerDown: handleScrubPointerDown,
        onScrubPointerMove: handleScrubPointerMove,
        onScrubPointerUp: handleScrubPointerUp,
        onSelectSlide: handleSelectSlide,
        onToggleMute: handleToggleMute,
        onToggleBookmark: toggleBookmark,
        onShareMovie: handleShareMovie,
        resolveSlideImageSrc,
        markImageFailed,
    }

    return (
        <section
            ref={heroSectionRef}
            aria-label="Phim nổi bật"
            data-video-playing={isVideoPlaying ? 'true' : 'false'}
            data-cinema-glass={isDesktopGlassMode ? 'true' : 'false'}
            onClick={handleMobileBackgroundTap}
            className="relative w-full flex flex-col md:block bg-[var(--bg-page)] md:h-[96vh] md:min-h-[680px] md:max-h-[1080px] xl:h-[100vh] select-none overflow-hidden"
        >
            {/* FULL-BLEED SHARED CINEMA STAGE (Tầng 1 Sân khấu trên Mobile aspect-[16/10], Toàn màn hình trên Desktop) */}
            <div className="relative w-full aspect-[16/10] min-h-[230px] max-h-[44svh] md:aspect-auto md:min-h-0 md:max-h-none md:absolute md:inset-0 md:w-full md:h-full overflow-hidden bg-black shrink-0">
                {/* 1. Single Persistent <HeroVideoPlayer /> (z-[1] — NEVER unmounts & NO key={currentSlideKey}) */}
                <div className="absolute inset-0 z-[1] overflow-hidden pointer-events-none opacity-100">
                    <HeroVideoPlayer
                        ref={playerRef as any}
                        videoUrl={currentVideoUrl}
                        videoType={currentVideoType}
                        youtubeId={currentYoutubeId}
                        movieId={currentMovieId}
                        backdropUrl={resolveSlideImageSrc(currentMovie)}
                        isActive={hasActiveVideo && Boolean(currentVideoUrl || currentYoutubeId)}
                        autoAdvance={heroSettings.auto_swap_slides && slideCount > 1}
                        isPaused={isHeroPlaybackPaused}
                        isMuted={isMuted}
                        isScrubbing={isScrubbing}
                        hasUserInteracted={hasUserInteracted}
                        onReadyPlaying={handlePlayerReadyPlaying}
                        onProgress={handlePlayerProgress}
                        onEnded={handlePlayerEnded}
                        onError={handlePlayerError}
                        onAutoplayMutedFallback={handleAutoplayMutedFallback}
                        onVisibilityChange={handlePlayerVisibilityChange}
                    />
                </div>

                {/* 2. Static High-Resolution Backdrop Layer (z-[2], 150ms Crossfade to opacity-0 ONLY when video is actively playing & visible) */}
                <div
                    className={`absolute inset-0 z-[2] overflow-hidden pointer-events-none ease-out ${
                        isBackdropRevealingVideo
                            ? 'opacity-0 transition-opacity duration-150'
                            : 'opacity-100 transition-opacity duration-150'
                    }`}
                >
                    <AnimatePresence {...({ mode: 'sync' } as any)} initial={false}>
                        <motion.div
                            key={currentSlideKey}
                            initial={{ opacity: 0 }}
                            animate={{
                                opacity: 1,
                                transition: { duration: 0.75, ease: 'easeOut' },
                            }}
                            exit={{
                                opacity: 0,
                                transition: { duration: 0.65, ease: 'easeOut' },
                            }}
                            className="absolute inset-0 overflow-hidden will-change-[opacity]"
                        >
                            <img
                                src={heroBackdrop}
                                alt={currentMovie.name}
                                loading="eager"
                                decoding="sync"
                                referrerPolicy="no-referrer"
                                {...({ fetchpriority: 'high' } as any)}
                                onError={() => markImageFailed(heroBackdrop)}
                                style={{
                                    objectPosition: heroObjectPosition,
                                    transform: `scale(${safeImageScale})`,
                                    transformOrigin: heroObjectPosition,
                                }}
                                className="absolute inset-0 w-full h-full object-cover object-center brightness-100 contrast-[1.06] saturate-[1.15] transition-transform duration-300"
                            />
                        </motion.div>
                    </AnimatePresence>
                </div>

                {/* 3. Global Full-Screen Seamless Gradient Overlays (linked to Theme Studio --bg-page & --bg-page-rgb) */}
                {/* Top Vignette (20% trên Desktop) */}
                <div
                    style={{
                        backgroundImage:
                            'linear-gradient(to bottom, rgb(var(--bg-page-rgb, 17 17 17) / 0.85) 0%, rgb(var(--bg-page-rgb, 17 17 17) / 0.3) 60%, transparent 100%)',
                    }}
                    className="pointer-events-none absolute top-0 inset-x-0 h-28 md:h-[20%] z-10"
                />

                {/* Left Seamless Gentle Vignette Transition to var(--bg-page) */}
                <div
                    style={{
                        backgroundImage:
                            'linear-gradient(to right, rgb(var(--bg-page-rgb, 17 17 17) / 0.45) 0%, rgb(var(--bg-page-rgb, 17 17 17) / 0.25) 30%, rgb(var(--bg-page-rgb, 17 17 17) / 0.08) 60%, transparent 100%)',
                    }}
                    className={`hidden md:block pointer-events-none absolute inset-y-0 left-0 w-[42%] lg:w-[36%] z-10 transition-opacity duration-300 ease-out ${
                        isDesktopGlassMode ? 'opacity-35' : 'opacity-100'
                    }`}
                />

                {/* Bottom Multi-Stop Seamless Gradient Transition to var(--bg-page) */}
                <div
                    style={{
                        bottom: '-2px',
                        backgroundImage:
                            'linear-gradient(to top, var(--bg-page, #111111) 0%, rgb(var(--bg-page-rgb, 17 17 17) / 0.95) 15%, rgb(var(--bg-page-rgb, 17 17 17) / 0.75) 40%, rgb(var(--bg-page-rgb, 17 17 17) / 0.3) 70%, transparent 100%)',
                    }}
                    className="pointer-events-none absolute inset-x-0 h-[55%] md:h-[28%] z-10"
                />

                {/* Mobile Bottom 56px Subtle Gradient Fade to var(--bg-page) */}
                <div
                    style={{
                        backgroundImage:
                            'linear-gradient(to top, var(--bg-page, #111111) 0%, transparent 100%)',
                    }}
                    className="md:hidden pointer-events-none absolute bottom-0 inset-x-0 h-14 z-10"
                />

                {/* Floating Mobile Mute button removed to prevent duplicate controls with HeroBannerLayout action dock */}
            </div>

            {/* UNIFIED RESPONSIVE HERO BANNER OVERLAY */}
            {viewport.mounted ? (
                <HeroBannerLayout
                    {...sharedLayoutProps}
                    desktopProgressBarRef={desktopProgressBarRef}
                    desktopThumbDotRef={desktopThumbDotRef}
                    mobileProgressBarRef={mobileProgressBarRef}
                    mobileThumbDotRef={mobileThumbDotRef}
                    isDesktopGlassMode={isDesktopGlassMode}
                    isMobileGlassMode={isMobileGlassMode}
                    isMobileUiAwake={isMobileUiAwake}
                    onHoverInfoChange={setIsHoveringDesktopInfo}
                    onTouchControls={handleWakeMobileControls}
                    onToggleUiAwake={
                        typeof rawToggleMobileUiAwake === 'function'
                            ? rawToggleMobileUiAwake
                            : handleWakeMobileControls
                    }
                />
            ) : (
                <div className="relative z-20 w-full px-4 pt-3.5 pb-6 md:h-full md:max-w-[1640px] md:mx-auto md:px-8 lg:px-12 md:flex md:items-end md:pb-24 xl:pb-28">
                    <div className="max-w-[540px] space-y-2.5">
                        {displayBadge && (
                            <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[10px] md:text-[11px] font-bold uppercase tracking-wider bg-gradient-to-r from-[#E50914] to-[#FF5E14] text-white">
                                {displayBadge}
                            </span>
                        )}
                        <h1 className="text-xl md:text-4xl font-black leading-tight text-white drop-shadow-[0_4px_16px_rgba(0,0,0,0.85)] line-clamp-2">
                            {currentMovie.name}
                        </h1>
                        <p className="text-xs md:text-sm text-white/75 line-clamp-2">
                            {sanitizedSynopsis}
                        </p>
                        <div className="pt-1.5 flex items-center gap-2.5">
                            <a
                                href={resolvedCtaLink || '/phimhay'}
                                className="inline-flex items-center gap-2 px-5 py-2.5 rounded-full bg-gradient-to-r from-[#FF5E14] to-[#FF8A00] text-white text-sm font-bold shadow-lg"
                            >
                                Xem ngay
                            </a>
                        </div>
                    </div>
                </div>
            )}

            {/* Hero Banner Ad Trigger Takeover Modal */}
            {heroTriggerModalAd && (
                <div
                    data-no-popunder="true"
                    className="fixed inset-0 z-[150] bg-black/80 backdrop-blur-md flex items-center justify-center p-4 animate-fadeIn"
                    onClick={() => setHeroTriggerModalAd(null)}
                >
                    <div
                        className="relative w-full max-w-lg rounded-2xl overflow-hidden bg-[#13151f] border border-amber-500/40 shadow-2xl p-4 sm:p-6"
                        onClick={(e) => e.stopPropagation()}
                    >
                        <button
                            type="button"
                            onClick={() => setHeroTriggerModalAd(null)}
                            className="absolute top-3 right-3 p-1.5 rounded-full bg-white/10 hover:bg-white/20 text-white transition z-20 cursor-pointer"
                        >
                            <X className="w-4 h-4" />
                        </button>
                        <div className="flex items-center gap-2 mb-3">
                            <span className="px-2 py-0.5 rounded bg-amber-500/20 border border-amber-500/30 text-amber-300 font-bold text-[10px] uppercase">
                                {heroTriggerModalAd.badge_label || 'Tài trợ đặc biệt'}
                            </span>
                            <span className="text-white text-xs font-semibold truncate">
                                {heroTriggerModalAd.title}
                            </span>
                        </div>
                        <CreativeMediaRenderer
                            creative={{
                                ...heroTriggerModalAd,
                                ad_id: heroTriggerModalAd._id,
                                open_in_new_tab: heroTriggerModalAd.open_in_new_tab !== false,
                            }}
                            className="w-full aspect-video rounded-xl overflow-hidden mb-4"
                        />
                        {heroTriggerModalAd.target_url && (
                            <div className="flex justify-end">
                                <a
                                    href={heroTriggerModalAd.target_url}
                                    target={heroTriggerModalAd.open_in_new_tab !== false ? '_blank' : '_self'}
                                    rel="noopener noreferrer sponsored"
                                    onClick={() => {
                                        sendAdTelemetryBeacon(heroTriggerModalAd._id, 'click')
                                        setHeroTriggerModalAd(null)
                                    }}
                                    className="px-5 py-2.5 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white text-xs font-bold shadow-lg hover:brightness-110 transition flex items-center gap-2 cursor-pointer"
                                >
                                    <span>{heroTriggerModalAd.cta_text || 'Khám phá ngay'}</span>
                                    <ExternalLink className="w-3.5 h-3.5" />
                                </a>
                            </div>
                        )}
                    </div>
                </div>
            )}
        </section>
    )
}

export default TopMovie
