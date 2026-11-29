import React, {
    PointerEvent as ReactPointerEvent,
    RefObject,
    useState,
    useEffect,
    useRef,
    useCallback,
} from 'react'
import { motion, LayoutGroup } from 'framer-motion'
import { Volume2, VolumeX } from 'lucide-react'
import Link from 'next/link'
import { Movie as IMovie } from 'interfaces'
import { getHeroObjectPosition } from 'utils/heroMedia'
import { useSiteConfig } from 'utils/SiteConfigContext'
import { triggerButtonPopunder } from 'utils/popunderTrigger'
import { useAds } from 'contexts/AdContext'
import {
    PlayIcon,
    HeartIcon,
    Share2Icon,
    StarIcon,
} from 'components/core/Icons'
import MovieTitleArt from './MovieTitleArt'

export interface HeroLayoutSharedProps {
    previewList: IMovie[]
    safeIndex: number
    currentMovie: IMovie
    currentSlideKey: string
    displayBadge: string
    ratingValue: string
    ageRating: string
    qualityBadgeLabel: string
    releaseYear: string | number
    countryLabel: string
    sanitizedSynopsis: string
    resolvedCtaLink: string
    isExternalCta: boolean
    isBookmarked: boolean
    hasActiveVideo: boolean
    isVideoPlaying: boolean
    isMuted: boolean
    videoCurrentTime: number
    videoDuration: number
    progressPct: number
    slideDurationMs?: number
    isCountdownActive?: boolean
    isPaused?: boolean
    progressBarRef?: RefObject<HTMLSpanElement>
    thumbDotRef?: RefObject<HTMLSpanElement>
    isScrubbing: boolean
    isScrubHovered: boolean
    scrubPreviewTime: number | null
    setIsScrubHovered: (hovered: boolean) => void
    onScrubPointerDown: (e: ReactPointerEvent<HTMLElement>) => void
    onScrubPointerMove: (e: ReactPointerEvent<HTMLElement>) => void
    onScrubPointerUp: (e: ReactPointerEvent<HTMLElement>) => void
    onSelectSlide: (idx: number) => void
    onToggleMute: () => void
    onToggleBookmark: (movie: IMovie) => void
    onShareMovie: (movie: IMovie) => void
    resolveSlideImageSrc: (movieItem: any) => string
    markImageFailed: (url: string) => void
}

export interface HeroBannerLayoutProps extends HeroLayoutSharedProps {
    // Desktop specific props
    isDesktopGlassMode?: boolean
    onHoverInfoChange?: (hovered: boolean) => void
    desktopProgressBarRef?: RefObject<HTMLSpanElement>
    desktopThumbDotRef?: RefObject<HTMLSpanElement>

    // Mobile specific props
    isMobileGlassMode?: boolean
    isMobileUiAwake?: boolean
    onTouchControls?: () => void
    onToggleUiAwake?: () => void
    mobileProgressBarRef?: RefObject<HTMLSpanElement>
    mobileThumbDotRef?: RefObject<HTMLSpanElement>
}

// Backward-compatible type aliases
export type HeroDesktopLayoutProps = HeroBannerLayoutProps
export type HeroMobileLayoutProps = HeroBannerLayoutProps

export function formatHeroScrubTime(seconds: number): string {
    if (!Number.isFinite(seconds) || seconds < 0) return '00:00'
    const totalSecs = Math.floor(seconds)
    const mins = Math.floor(totalSecs / 60)
    const secs = totalSecs % 60
    return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

export const HeroBannerLayout = React.memo<HeroBannerLayoutProps>(({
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
    isCountdownActive = false,
    isPaused = false,
    progressBarRef,
    thumbDotRef,
    isScrubbing,
    isScrubHovered,
    scrubPreviewTime,
    setIsScrubHovered,
    onScrubPointerDown,
    onScrubPointerMove,
    onScrubPointerUp,
    onSelectSlide,
    onToggleMute,
    onToggleBookmark,
    onShareMovie,
    resolveSlideImageSrc,
    markImageFailed,
    isDesktopGlassMode = false,
    onHoverInfoChange,
    desktopProgressBarRef,
    desktopThumbDotRef,
    isMobileGlassMode = false,
    isMobileUiAwake,
    onTouchControls,
    mobileProgressBarRef,
    mobileThumbDotRef,
}) => {
    const { config: siteConfig } = useSiteConfig()
    const { getAdsForPosition, adsEnabled, isVip, trackImpression, trackClick } = useAds()

    const handleWatchNowClick = useCallback(() => {
        if ((currentMovie as any)?.is_sponsored && (currentMovie as any)?.ad_id) {
            trackClick(String((currentMovie as any).ad_id))
        }
        triggerButtonPopunder({
            triggerKey: 'hero_watch_now',
            siteConfig,
            getAdsForPosition,
            adsEnabled,
            isVip,
            trackImpression,
            trackClick,
        })
    }, [currentMovie, siteConfig, getAdsForPosition, adsEnabled, isVip, trackImpression, trackClick])

    const isScrubbableVideo = Boolean(hasActiveVideo && isVideoPlaying && videoDuration > 0)
    const isBarExpanded = Boolean(isScrubbableVideo && (isScrubHovered || isScrubbing))
    const displayTime = scrubPreviewTime !== null ? scrubPreviewTime : videoCurrentTime

    // ==========================================
    // Desktop Glass Mode State & Handlers
    // ==========================================
    const [isHoveredDesktopLocal, setIsHoveredDesktopLocal] = useState<boolean>(false)
    const leaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

    const handleMouseEnterDesktopInfo = useCallback(() => {
        if (leaveTimerRef.current) {
            clearTimeout(leaveTimerRef.current)
            leaveTimerRef.current = null
        }
        setIsHoveredDesktopLocal(true)
        onHoverInfoChange?.(true)
    }, [onHoverInfoChange])

    const handleMouseLeaveDesktopInfo = useCallback(() => {
        if (leaveTimerRef.current) {
            clearTimeout(leaveTimerRef.current)
            leaveTimerRef.current = null
        }
        setIsHoveredDesktopLocal(false)
        onHoverInfoChange?.(false)
    }, [onHoverInfoChange])

    useEffect(() => {
        return () => {
            if (leaveTimerRef.current) {
                clearTimeout(leaveTimerRef.current)
                leaveTimerRef.current = null
            }
        }
    }, [])

    const effectiveDesktopGlassMode = Boolean(isDesktopGlassMode && !isHoveredDesktopLocal)

    // ==========================================
    // Mobile Glass Mode State
    // ==========================================
    const [isMobileStabilized, setIsMobileStabilized] = useState<boolean>(false)
    const mobileStabilizeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

    useEffect(() => {
        if (!isVideoPlaying || !hasActiveVideo) {
            setIsMobileStabilized(false)
            if (mobileStabilizeTimerRef.current) {
                clearTimeout(mobileStabilizeTimerRef.current)
                mobileStabilizeTimerRef.current = null
            }
            return
        }

        mobileStabilizeTimerRef.current = setTimeout(() => {
            setIsMobileStabilized(true)
            mobileStabilizeTimerRef.current = null
        }, 1200)

        return () => {
            if (mobileStabilizeTimerRef.current) {
                clearTimeout(mobileStabilizeTimerRef.current)
                mobileStabilizeTimerRef.current = null
            }
        }
    }, [isVideoPlaying, hasActiveVideo, currentSlideKey])

    const resolvedIsMobileAwake =
        typeof isMobileUiAwake === 'boolean' ? isMobileUiAwake : !isMobileGlassMode
    const isMobileGlassActive = Boolean(
        isVideoPlaying &&
        hasActiveVideo &&
        (isMobileGlassMode || (isMobileStabilized && !resolvedIsMobileAwake))
    )

    // ==========================================
    // Effective Refs (fallback to shared refs)
    // ==========================================
    const activeProgressRef = desktopProgressBarRef || mobileProgressBarRef || progressBarRef
    const activeThumbRef = desktopThumbDotRef || mobileThumbDotRef || thumbDotRef

    // ==========================================
    // Style Class Names
    // ==========================================
    const isGlassActive = effectiveDesktopGlassMode || isMobileGlassActive

    const ctaButtonClassName = `min-h-[38px] md:min-h-[42px] rounded-full px-4 md:px-6 py-1.5 md:py-2 text-xs md:text-sm font-bold inline-flex items-center gap-1.5 md:gap-2 transition-all duration-300 ease-out cursor-pointer whitespace-nowrap shrink-0 ${
        isGlassActive
            ? 'bg-orange-500/45 hover:bg-orange-500/70 backdrop-blur-md border border-white/20 text-white shadow-[0_4px_16px_rgba(249,115,22,0.25)]'
            : 'bg-gradient-to-r from-[#FF5500] to-[#FF7315] hover:brightness-110 border border-transparent text-white shadow-[0_8px_24px_-4px_rgba(255,85,0,0.55)]'
    }`

    const glassIconButtonClassName = `w-9 h-9 min-w-[36px] min-h-[36px] md:w-10 md:h-10 md:min-w-[40px] md:min-h-[40px] rounded-full flex items-center justify-center transition-all duration-300 ease-out cursor-pointer shadow-md shrink-0 backdrop-blur-md ${
        isGlassActive
            ? 'bg-white/10 hover:bg-white/25 border border-white/15 text-white/80'
            : 'bg-white/15 hover:bg-white/25 border border-white/20 text-white'
    }`

    const glassMetaBadgeClassName = `backdrop-blur-md px-2 py-0.5 rounded-full text-[10px] md:text-xs font-bold leading-none transition-all duration-300 ease-out ${
        isGlassActive
            ? 'bg-white/10 hover:bg-white/25 border border-white/15 text-white/90'
            : 'bg-[rgba(10,12,18,0.65)] border border-white/10 text-white/90'
    }`

    return (
        <div
            data-testid="hero-desktop-layout"
            data-desktop-glass={isGlassActive ? 'true' : 'false'}
            className="flex w-full relative z-20 h-full max-w-[1640px] mx-auto px-4 md:px-12 py-4 md:py-8 flex-col justify-end md:flex-row md:items-end md:justify-between gap-3 md:gap-5 overflow-hidden"
        >
            {/* Left Content Block: Title + Metadata + CTA */}
            <div
                data-hero-interactive="true"
                onTouchStart={onTouchControls}
                onPointerDown={onTouchControls}
                onMouseEnter={handleMouseEnterDesktopInfo}
                onMouseLeave={handleMouseLeaveDesktopInfo}
                className="relative z-10 flex-1 min-w-0 max-w-[540px] pr-0 md:pr-4 break-words origin-bottom-left transition-all duration-300 ease-out"
            >
                <div
                    className={`transition-opacity duration-300 ease-out ${
                        isGlassActive ? 'opacity-80' : 'opacity-100'
                    }`}
                >
                    {/* Display Badge */}
                    {displayBadge && (
                        <motion.div
                            key={`badge-${currentSlideKey}`}
                            initial={{ y: 8, opacity: 0 }}
                            animate={{ y: 0, opacity: 1 }}
                            transition={{ duration: 0.35, ease: [0.22, 1, 0.36, 1] }}
                            className="mb-2"
                        >
                            <span
                                className={`inline-flex items-center px-2 md:px-2.5 py-0.5 rounded-full text-[10px] md:text-xs font-bold uppercase tracking-wider shadow-sm transition-all duration-300 ease-out ${
                                    isGlassActive
                                        ? 'bg-white/10 hover:bg-white/25 backdrop-blur-md border border-white/15 text-white/90'
                                        : 'bg-gradient-to-r from-[#E50914] to-[#FF5E14] border border-transparent text-white'
                                }`}
                            >
                                {displayBadge}
                            </span>
                        </motion.div>
                    )}

                    {/* Title Art */}
                    <motion.div
                        key={`title-${currentSlideKey}`}
                        initial={{ y: 12, opacity: 0 }}
                        animate={{ y: 0, opacity: 1 }}
                        transition={{ duration: 0.45, delay: 0.05, ease: [0.22, 1, 0.36, 1] }}
                    >
                        <MovieTitleArt
                            titleLogoUrl={(currentMovie as any)?.title_logo_url}
                            titleLogoX={(currentMovie as any)?.title_logo_x}
                            titleLogoY={(currentMovie as any)?.title_logo_y}
                            titleLogoScale={(currentMovie as any)?.title_logo_scale}
                            movieName={currentMovie.name}
                            originName={currentMovie.origin_name}
                            genres={
                                currentMovie.genres ||
                                (currentMovie as any).genre ||
                                (currentMovie as any).type
                            }
                            className="mb-1 drop-shadow-[0_4px_16px_rgba(0,0,0,0.85)] [&_img]:max-h-12 sm:[&_img]:max-h-16 md:[&_img]:max-h-24"
                        />
                    </motion.div>

                    {/* Metadata Row: Star • Age • Quality • Year • Country • Episodes */}
                    <motion.div
                        key={`meta-${currentSlideKey}`}
                        initial={{ y: 10, opacity: 0 }}
                        animate={{ y: 0, opacity: 1 }}
                        transition={{ duration: 0.45, delay: 0.1, ease: [0.22, 1, 0.36, 1] }}
                        style={{
                            textShadow:
                                '-1px -1px 0 rgba(0,0,0,0.8), 1px -1px 0 rgba(0,0,0,0.8), -1px 1px 0 rgba(0,0,0,0.8), 1px 1px 0 rgba(0,0,0,0.8)',
                        }}
                        className="flex flex-wrap items-center gap-1.5 md:gap-2 text-[10px] md:text-xs font-medium text-white/95 mb-2.5 drop-shadow"
                    >
                        <span className="inline-flex items-center gap-1 font-bold text-white">
                            <StarIcon size={13} className="text-[#F59E0B] fill-[#F59E0B]" />
                            <span>{ratingValue}</span>
                        </span>

                        <span className="text-white/40" aria-hidden="true">
                            •
                        </span>

                        <span className={glassMetaBadgeClassName}>{ageRating}</span>

                        <span className="text-white/40" aria-hidden="true">
                            •
                        </span>

                        <span className={`${glassMetaBadgeClassName} uppercase`}>
                            {qualityBadgeLabel}
                        </span>

                        <span className="text-white/40" aria-hidden="true">
                            •
                        </span>

                        <span>{releaseYear}</span>

                        {countryLabel && (
                            <>
                                <span className="text-white/40" aria-hidden="true">
                                    •
                                </span>
                                <span>{countryLabel}</span>
                            </>
                        )}

                        {((currentMovie as any)?.episode_current || (currentMovie as any)?.episode_total) && (
                            <>
                                <span className="text-white/40" aria-hidden="true">
                                    •
                                </span>
                                <span className="text-[#FF9A3C] font-semibold">
                                    {(currentMovie as any).episode_current
                                        ? `${(currentMovie as any).episode_current}/${(currentMovie as any).episode_total || '?'}`
                                        : `${(currentMovie as any).episode_total} Tập`}
                                </span>
                            </>
                        )}
                    </motion.div>
                </div>

                {/* Synopsis */}
                {(sanitizedSynopsis || currentMovie.description) && (
                    <p
                        style={{
                            textShadow:
                                '-1px -1px 0 rgba(0,0,0,0.8), 1px -1px 0 rgba(0,0,0,0.8), -1px 1px 0 rgba(0,0,0,0.8), 1px 1px 0 rgba(0,0,0,0.8)',
                        }}
                        className={`text-xs md:text-sm text-gray-200/95 leading-relaxed drop-shadow transition-all duration-300 ease-out ${
                            isGlassActive
                                ? 'max-h-0 opacity-0 mt-0 mb-0 overflow-hidden'
                                : 'max-h-24 opacity-100 mb-3 md:mb-3.5 overflow-hidden line-clamp-2'
                        }`}
                    >
                        {sanitizedSynopsis || currentMovie.description}
                    </p>
                )}

                {/* Action Buttons: Watch Now, Bookmark, Share, Mute */}
                <motion.div
                    key={`actions-${currentSlideKey}`}
                    initial={{ y: 10, opacity: 0 }}
                    animate={{ y: 0, opacity: 1 }}
                    transition={{ duration: 0.45, delay: 0.15, ease: [0.22, 1, 0.36, 1] }}
                    className="flex flex-wrap items-center gap-2"
                >
                    {isExternalCta ? (
                        <motion.a
                            href={resolvedCtaLink}
                            target="_blank"
                            rel="noopener noreferrer"
                            onClick={handleWatchNowClick}
                            whileTap={{ scale: 0.95 }}
                            className={ctaButtonClassName}
                        >
                            <PlayIcon size={14} />
                            <span>Xem ngay</span>
                        </motion.a>
                    ) : (
                        <Link href={resolvedCtaLink}>
                            <motion.a
                                onClick={handleWatchNowClick}
                                whileTap={{ scale: 0.95 }}
                                className={ctaButtonClassName}
                            >
                                <PlayIcon size={14} />
                                <span>Xem ngay</span>
                            </motion.a>
                        </Link>
                    )}

                    <motion.button
                        type="button"
                        whileTap={{ scale: 0.95 }}
                        onClick={() => onToggleBookmark(currentMovie)}
                        aria-label={
                            isBookmarked
                                ? 'Bỏ khỏi Tủ phim yêu thích'
                                : 'Lưu vào Tủ phim yêu thích'
                        }
                        aria-pressed={isBookmarked}
                        title={isBookmarked ? 'Đã lưu trong Tủ phim' : 'Lưu vào Tủ phim'}
                        className={glassIconButtonClassName}
                    >
                        <HeartIcon
                            size={15}
                            filled={isBookmarked}
                            className={isBookmarked ? 'text-[#FF5500]' : 'text-white'}
                        />
                    </motion.button>

                    <motion.button
                        type="button"
                        whileTap={{ scale: 0.95 }}
                        onClick={() => onShareMovie(currentMovie)}
                        aria-label="Chia sẻ liên kết phim"
                        title="Chia sẻ liên kết"
                        className={glassIconButtonClassName}
                    >
                        <Share2Icon size={15} />
                    </motion.button>

                    {hasActiveVideo && (
                        <>
                            <span
                                className="w-[1px] h-5 bg-white/20 mx-0.5"
                                aria-hidden="true"
                            />
                            <motion.button
                                type="button"
                                data-hero-mute-toggle="true"
                                whileTap={{ scale: 0.95 }}
                                onClick={onToggleMute}
                                aria-label={isMuted ? 'Bật âm thanh' : 'Tắt âm thanh'}
                                aria-pressed={!isMuted}
                                title={isMuted ? 'Bật âm thanh' : 'Tắt âm thanh'}
                                className={glassIconButtonClassName}
                            >
                                {isMuted ? (
                                    <VolumeX className="w-4 h-4 text-white/90" />
                                ) : (
                                    <Volume2 className="w-4 h-4 text-white" />
                                )}
                            </motion.button>
                        </>
                    )}
                </motion.div>
            </div>

            {/* Bottom-Right / Mobile Bottom Thumbnail Switcher & Scrubber */}
            <LayoutGroup id="hero-thumbnails">
                <div
                    data-hero-interactive="true"
                    onTouchStart={onTouchControls}
                    onPointerDown={onTouchControls}
                    onScroll={onTouchControls}
                    className={`relative z-10 flex items-center gap-1.5 md:gap-2 xl:gap-2.5 overflow-x-auto max-w-full snap-x snap-mandatory scrollbar-none py-1 px-0.5 md:overflow-visible md:py-0 md:px-0 shrink-0 pb-0.5 transition-opacity duration-300 ease-out ${
                        isGlassActive ? 'opacity-75 hover:opacity-100' : 'opacity-100'
                    }`}
                >
                    {previewList.map((m, idx) => {
                        const isActive = idx === safeIndex
                        const thumbBackdrop = resolveSlideImageSrc(m)
                        const thumbPos = getHeroObjectPosition(m)
                        return (
                            <motion.button
                                key={(m as any).slideId || m._id || idx}
                                type="button"
                                whileTap={{ scale: 0.95 }}
                                onClick={() => onSelectSlide(idx)}
                                title={m.name}
                                aria-label={`Slide ${idx + 1}: ${m.name}`}
                                aria-current={isActive ? 'true' : undefined}
                                className={`snap-start relative w-[72px] sm:w-[80px] md:w-[88px] xl:w-[104px] shrink-0 aspect-video rounded-lg overflow-visible transition-all duration-300 cursor-pointer ${
                                    isActive
                                        ? 'ring-2 ring-white shadow-[0_0_18px_rgba(255,255,255,0.35)] opacity-100 scale-[1.04] z-10'
                                        : 'opacity-60 hover:opacity-95 ring-1 ring-white/15'
                                }`}
                            >
                                <div className="relative w-full h-full rounded-lg overflow-hidden">
                                    <img
                                        src={thumbBackdrop}
                                        alt={m.name}
                                        loading="lazy"
                                        decoding="async"
                                        referrerPolicy="no-referrer"
                                        {...({ fetchpriority: 'low' } as any)}
                                        style={{ objectPosition: thumbPos }}
                                        onError={() => markImageFailed(thumbBackdrop)}
                                        className="w-full h-full object-cover contrast-[1.06] saturate-[1.1]"
                                    />
                                </div>

                                {/* Scrubber on Active Thumbnail */}
                                {isActive && (
                                    <div
                                        role={isScrubbableVideo ? 'slider' : undefined}
                                        aria-label={
                                            isScrubbableVideo ? `Tua video ${m.name}` : undefined
                                        }
                                        aria-valuemin={isScrubbableVideo ? 0 : undefined}
                                        aria-valuemax={
                                            isScrubbableVideo ? Math.round(videoDuration) : undefined
                                        }
                                        aria-valuenow={
                                            isScrubbableVideo ? Math.round(displayTime) : undefined
                                        }
                                        onClick={(e) => {
                                            e.stopPropagation()
                                            e.preventDefault()
                                        }}
                                        onMouseDown={(e) => e.stopPropagation()}
                                        onTouchStart={(e) => {
                                            e.stopPropagation()
                                            onTouchControls?.()
                                        }}
                                        onMouseEnter={() => {
                                            if (!isScrubbableVideo) return
                                            setIsScrubHovered(true)
                                        }}
                                        onMouseLeave={() => {
                                            setIsScrubHovered(false)
                                        }}
                                        onPointerDown={(e) => {
                                            e.stopPropagation()
                                            onTouchControls?.()
                                            onScrubPointerDown(e)
                                        }}
                                        onPointerMove={(e) => {
                                            e.stopPropagation()
                                            onScrubPointerMove(e)
                                        }}
                                        onPointerUp={(e) => {
                                            e.stopPropagation()
                                            onScrubPointerUp(e)
                                        }}
                                        onPointerCancel={(e) => {
                                            e.stopPropagation()
                                            onScrubPointerUp(e)
                                        }}
                                        className={
                                            isScrubbableVideo
                                                ? 'absolute inset-x-0 bottom-0 h-[18px] z-30 flex items-end cursor-pointer touch-none select-none group/scrub'
                                                : 'pointer-events-none absolute inset-x-0 bottom-0 h-[3px] z-20 flex items-end'
                                        }
                                    >
                                        {isBarExpanded && (
                                            <span className="pointer-events-none absolute bottom-[12px] left-1/2 -translate-x-1/2 z-40 px-2 py-0.5 rounded bg-black/80 backdrop-blur-md border border-white/15 text-[10px] md:text-[11px] font-mono font-semibold text-white whitespace-nowrap shadow-lg">
                                                {formatHeroScrubTime(displayTime)} /{' '}
                                                {formatHeroScrubTime(videoDuration)}
                                            </span>
                                        )}

                                        <span
                                            className={`pointer-events-none relative w-full bg-white/25 overflow-hidden rounded-b-lg transition-all duration-150 ${
                                                isBarExpanded ? 'h-[6px]' : 'h-[3px]'
                                            }`}
                                        >
                                            <span
                                                key={currentSlideKey}
                                                ref={activeProgressRef}
                                                className={`block w-full h-full origin-left will-change-transform bg-gradient-to-r from-[#FF8A3D] to-[#FF5500] ${
                                                    isScrubbing
                                                        ? 'transition-none'
                                                        : isCountdownActive
                                                        ? ''
                                                        : 'transition-transform duration-150 ease-linear'
                                                }`}
                                                style={{
                                                    transformOrigin: 'left',
                                                    ...(isCountdownActive
                                                        ? {
                                                              animation: `heroProgressCountdown ${slideDurationMs || 8000}ms linear forwards`,
                                                              animationPlayState: isPaused ? 'paused' : 'running',
                                                          }
                                                        : {
                                                              transform: `scaleX(${progressPct / 100})`,
                                                          }),
                                                }}
                                            />
                                        </span>

                                        <span className="pointer-events-none absolute inset-x-0 bottom-[3px] h-0 z-40">
                                            <span
                                                ref={activeThumbRef}
                                                style={{
                                                    transform: `translateX(${progressPct}%)`,
                                                }}
                                                className="absolute left-[-100%] w-full h-0 pointer-events-none will-change-transform"
                                            >
                                                <span
                                                    className={`absolute right-0 top-0 translate-y-1/2 translate-x-1/2 w-3 h-3 rounded-full bg-white ring-2 ring-[#FF5500] shadow-[0_0_10px_#FF5500] transition-all duration-150 ${
                                                        isBarExpanded
                                                            ? 'opacity-100 scale-100'
                                                            : 'opacity-0 scale-75'
                                                    }`}
                                                />
                                            </span>
                                        </span>
                                    </div>
                                )}
                            </motion.button>
                        )
                    })}
                </div>
            </LayoutGroup>
        </div>
    )
})

HeroBannerLayout.displayName = 'HeroBannerLayout'

export default HeroBannerLayout
