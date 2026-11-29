import React, { FunctionComponent, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import Link from 'next/link'
import { Movie as IMovie } from 'interfaces'
import { sanitizeHttpUrl, getMovieBackdropAndPoster, FALLBACK_POSTER } from 'utils'
import { cdnStreamUrl } from 'lib/cdn'
import { PlayIcon, HeartIcon, Share2Icon, Volume2Icon, VolumeXIcon } from 'components/core/Icons'
import type { HoverAnchorRect, HoverPreviewPayload } from './MovieHoverContext'

const PORTAL_WIDTH = 336
const EDGE_MARGIN_X = 24
const EDGE_MARGIN_Y = 16
const TOP_OVERHANG = 28
const VIDEO_PREVIEW_DELAY_MS = 600

const useIsomorphicLayoutEffect = typeof window !== 'undefined' ? useLayoutEffect : useEffect

function cleanPortalSynopsis(raw?: string): string {
    if (!raw || typeof raw !== 'string') return ''
    return raw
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
}

function resolveDirectPreviewVideoUrl(movie: IMovie): string | null {
    // Only dedicated lightweight preview clips or direct trailer MP4/WebM — NEVER full-length movie.url
    const candidates = [(movie as any).preview_video_url, movie.trailer_url]
    for (const raw of candidates) {
        if (typeof raw !== 'string') continue
        const safeUrl = sanitizeHttpUrl(raw, true)
        if (
            safeUrl &&
            /\.(mp4|webm|m4v)(\?.*)?$/i.test(safeUrl) &&
            !/youtube\.com|youtu\.be|\.m3u8/i.test(safeUrl)
        ) {
            return cdnStreamUrl(safeUrl) || safeUrl
        }
    }
    return null
}

function getBadgeRibbonClass(badgeRibbon: string): string {
    const normalized = badgeRibbon.trim().toUpperCase()
    if (normalized === 'MỚI' || normalized === 'MOI' || normalized === 'NEW') {
        return 'bg-gradient-to-r from-[#7C3AED] to-[#4F46E5]'
    }
    if (normalized === 'HOT') {
        return 'bg-gradient-to-r from-[#E50914] to-[#FF5E14]'
    }
    return 'bg-gradient-to-r from-[#FF5500] to-[#FF7315]'
}

interface PortalPosition {
    left: number
    top: number
    transformOrigin: string
}

function calculatePortalPosition(rect: HoverAnchorRect, measuredHeight = 0): PortalPosition {
    const viewportW = typeof window !== 'undefined' ? window.innerWidth : 1280
    const viewportH = typeof window !== 'undefined' ? window.innerHeight : 800

    const horizontalMargin = viewportW < PORTAL_WIDTH + EDGE_MARGIN_X * 2 ? 8 : EDGE_MARGIN_X
    const maxLeft = Math.max(horizontalMargin, viewportW - PORTAL_WIDTH - horizontalMargin)
    const rawLeft = rect.left + rect.width / 2 - PORTAL_WIDTH / 2
    const left = Math.round(Math.min(Math.max(rawLeft, horizontalMargin), maxLeft))

    const topSafeMargin = 116
    let top = Math.max(topSafeMargin, rect.top - TOP_OVERHANG)
    if (measuredHeight > 0 && top + measuredHeight > viewportH - EDGE_MARGIN_Y) {
        top = Math.max(topSafeMargin, viewportH - measuredHeight - EDGE_MARGIN_Y)
    }
    top = Math.round(top)

    const anchorCenterX = rect.left + rect.width / 2
    const anchorCenterY = rect.top + rect.height / 2
    const originX = Math.round(Math.max(16, Math.min(PORTAL_WIDTH - 16, anchorCenterX - left)))
    const maxOriginY = measuredHeight > 32 ? measuredHeight - 16 : 200
    const originY = Math.round(Math.max(16, Math.min(maxOriginY, anchorCenterY - top)))

    return {
        left,
        top,
        transformOrigin: `${originX}px ${originY}px`,
    }
}

export interface MovieHoverPortalProps {
    preview: HoverPreviewPayload
    isBookmarked: boolean
    onCancelClose: () => void
    onScheduleClose: () => void
    onClose: () => void
    onToggleBookmark: (movie: IMovie) => Promise<void> | void
    onCopyLink: (movie: IMovie) => Promise<void> | void
}

const MovieHoverPortal: FunctionComponent<MovieHoverPortalProps> = ({
    preview,
    isBookmarked,
    onCancelClose,
    onScheduleClose,
    onClose,
    onToggleBookmark,
    onCopyLink,
}) => {
    const { movie, rect, badgeRibbon } = preview
    const portalRef = useRef<HTMLDivElement | null>(null)
    const videoRef = useRef<HTMLVideoElement | null>(null)

    const [position, setPosition] = useState<PortalPosition>(() => calculatePortalPosition(rect, 0))
    const [imgFallbackStep, setImgFallbackStep] = useState<0 | 1 | 2>(0)
    const [shouldMountVideo, setShouldMountVideo] = useState(false)
    const [videoReady, setVideoReady] = useState(false)
    const [videoFailed, setVideoFailed] = useState(false)
    const [isMuted, setIsMuted] = useState(true)

    // getMovieBackdropAndPoster already returns normalized URLs
    const { backdrop: backdropUrl, poster: posterUrl } = getMovieBackdropAndPoster(movie)
    const activeImgSrc =
        imgFallbackStep === 0
            ? backdropUrl
            : imgFallbackStep === 1 && posterUrl && posterUrl !== backdropUrl
            ? posterUrl
            : FALLBACK_POSTER

    const previewVideoUrl = resolveDirectPreviewVideoUrl(movie)

    // Delay video mount to ensure intentional hover
    useEffect(() => {
        setImgFallbackStep(0)
        setShouldMountVideo(false)
        setVideoReady(false)
        setVideoFailed(false)
        setIsMuted(true)

        if (!previewVideoUrl) return undefined

        const timer = setTimeout(() => {
            setShouldMountVideo(true)
        }, VIDEO_PREVIEW_DELAY_MS)

        return () => {
            clearTimeout(timer)
        }
    }, [movie._id, previewVideoUrl])

    // Explicitly synchronize muted property & start playback (fixes React 17 frozen frame-0 autoplay bug)
    useEffect(() => {
        const video = videoRef.current
        if (!video) return
        video.muted = isMuted
        if (shouldMountVideo && video.paused) {
            video.play().catch(() => {})
        }
    }, [isMuted, shouldMountVideo])

    // Unmount cleanup on <video> to immediately abort range downloads & release decoder buffers
    useEffect(() => {
        if (!shouldMountVideo || videoFailed) return undefined
        const video = videoRef.current
        return () => {
            if (video) {
                video.pause()
                video.removeAttribute('src')
                video.load()
            }
        }
    }, [shouldMountVideo, videoFailed, previewVideoUrl])

    // Measure actual rendered height and keep portal cleanly inside viewport bounds
    useIsomorphicLayoutEffect(() => {
        const el = portalRef.current
        if (!el) return undefined

        const updatePosition = (measured?: number) => {
            const rawHeight =
                typeof measured === 'number' && measured > 0
                    ? measured
                    : el.offsetHeight || Math.ceil(el.getBoundingClientRect().height)
            const measuredHeight = Math.ceil(rawHeight)
            const next = calculatePortalPosition(rect, measuredHeight)
            setPosition((prev) =>
                prev.left === next.left &&
                prev.top === next.top &&
                prev.transformOrigin === next.transformOrigin
                    ? prev
                    : next
            )
        }

        updatePosition()

        if (typeof ResizeObserver !== 'undefined') {
            const observer = new ResizeObserver((entries) => {
                const entry = entries[0] as any
                const borderBlockSize = Array.isArray(entry?.borderBoxSize)
                    ? entry.borderBoxSize[0]?.blockSize
                    : entry?.borderBoxSize?.blockSize
                const measuredHeight =
                    borderBlockSize ?? entry?.contentRect?.height ?? el.offsetHeight
                updatePosition(measuredHeight)
            })
            observer.observe(el)
            return () => observer.disconnect()
        }

        return undefined
    }, [rect, movie._id])

    if (typeof document === 'undefined') {
        return null
    }

    const encodedSlug = encodeURIComponent(String(movie.slug || movie._id || ''))
    const releaseYear = movie.year
        ? String(movie.year)
        : movie.releasedAt
        ? movie.releasedAt.substring(0, 4)
        : ''
    const ageRating = String((movie as any).age_rating || 'T16').trim()
    const rawQuality =
        (movie as any).quality ||
        movie.quality_status ||
        (movie.stream_type === 'hls' ? '4K' : 'FHD')
    const qualityLabel = String(rawQuality || '').trim().toUpperCase()

    const episodeCurrent =
        typeof (movie as any).episode_current === 'string'
            ? (movie as any).episode_current.trim()
            : ''
    const durationOrEpisode = episodeCurrent
        ? episodeCurrent
        : !movie.isMovie && movie.total_episodes && Number(movie.total_episodes) > 0
        ? `${movie.total_episodes} tập`
        : movie.times && Number(movie.times) > 0
        ? `${movie.times} phút`
        : ''

    const metadataParts = [releaseYear, ageRating, qualityLabel, durationOrEpisode].filter(Boolean)
    const cleanedDescription = cleanPortalSynopsis(movie.description)

    return createPortal(
        <div
            ref={portalRef}
            role="dialog"
            aria-label={`Xem nhanh ${movie.name}`}
            onMouseEnter={onCancelClose}
            onMouseLeave={onScheduleClose}
            style={{
                top: `${position.top}px`,
                left: `${position.left}px`,
                transformOrigin: position.transformOrigin,
            }}
            className="fixed z-[60] w-[336px] bg-[#181A20] rounded-xl overflow-hidden border border-white/[0.12] shadow-[0_24px_64px_rgba(0,0,0,0.9)] select-none animate-[hoverPortalIn_200ms_cubic-bezier(0.22,1,0.36,1)_forwards]"
        >
            {/* Part 1 — 16:9 Media Stage */}
            <div className="relative aspect-video w-full overflow-hidden bg-[#101216]">
                <Link href={`/movie/${encodedSlug}`}>
                    <a
                        onClick={onClose}
                        aria-label={`Xem phim ${movie.name}`}
                        className="block relative w-full h-full cursor-pointer"
                    >
                        <img
                            src={activeImgSrc}
                            alt={movie.name}
                            loading="eager"
                            decoding="async"
                            referrerPolicy="no-referrer"
                            onError={() => {
                                setImgFallbackStep((prev) => {
                                    if (prev === 0 && posterUrl && posterUrl !== backdropUrl) {
                                        return 1
                                    }
                                    return 2
                                })
                            }}
                            className="w-full h-full object-cover brightness-100 contrast-[1.04] saturate-[1.1]"
                        />

                        {shouldMountVideo && previewVideoUrl && !videoFailed && (
                            <video
                                ref={videoRef}
                                src={previewVideoUrl}
                                muted={isMuted}
                                autoPlay
                                loop
                                playsInline
                                preload="metadata"
                                onCanPlay={(e) => {
                                    setVideoReady(true)
                                    const video = e.currentTarget
                                    if (video.paused) {
                                        video.muted = isMuted
                                        video.play().catch(() => {})
                                    }
                                }}
                                onError={() => {
                                    setVideoFailed(true)
                                    setVideoReady(false)
                                }}
                                className={`absolute inset-0 w-full h-full object-cover transition-opacity duration-300 pointer-events-none ${
                                    videoReady ? 'opacity-100' : 'opacity-0'
                                }`}
                            />
                        )}
                    </a>
                </Link>

                {badgeRibbon && (
                    <span
                        className={`pointer-events-none absolute top-2.5 left-2.5 z-20 inline-flex items-center px-2 py-0.5 rounded text-[10px] font-extrabold uppercase tracking-wider text-white shadow-md ${getBadgeRibbonClass(
                            badgeRibbon
                        )}`}
                    >
                        {badgeRibbon}
                    </span>
                )}

                {shouldMountVideo && videoReady && !videoFailed && (
                    <button
                        type="button"
                        onClick={(e) => {
                            e.preventDefault()
                            e.stopPropagation()
                            setIsMuted((prev) => !prev)
                        }}
                        aria-label={isMuted ? 'Bật âm thanh xem trước' : 'Tắt âm thanh xem trước'}
                        title={isMuted ? 'Bật âm thanh' : 'Tắt âm thanh'}
                        className="absolute bottom-2.5 right-2.5 z-20 w-7 h-7 rounded-full bg-black/60 hover:bg-black/80 border border-white/20 text-white flex items-center justify-center transition-colors cursor-pointer"
                    >
                        {isMuted ? <VolumeXIcon size={14} /> : <Volume2Icon size={14} />}
                    </button>
                )}

                <div className="pointer-events-none absolute inset-x-0 bottom-0 h-10 bg-gradient-to-t from-[#181A20] via-[#181A20]/40 to-transparent z-10" />
            </div>

            {/* Part 2 & Part 3 — Action Row, Title, Metadata & Synopsis */}
            <div className="p-4 space-y-2.5">
                {/* Part 2 — Action Row */}
                <div className="flex items-center justify-between gap-3">
                    <Link href={`/xem-phim/${encodedSlug}`}>
                        <a
                            onClick={onClose}
                            className="inline-flex items-center justify-center gap-2 min-h-[44px] px-5 py-2.5 rounded-full bg-gradient-to-r from-[#FF5500] to-[#FF7315] hover:brightness-110 active:scale-95 text-white text-[13.5px] font-bold shadow-[0_6px_20px_-2px_rgba(255,85,0,0.55)] transition-[transform,filter] cursor-pointer touch-manipulation"
                        >
                            <PlayIcon size={14} />
                            <span>Xem ngay</span>
                        </a>
                    </Link>

                    <div className="flex items-center gap-2">
                        <button
                            type="button"
                            onClick={() => onToggleBookmark(movie)}
                            aria-label={
                                isBookmarked
                                    ? 'Bỏ khỏi Tủ phim yêu thích'
                                    : 'Thêm vào Tủ phim yêu thích'
                            }
                            aria-pressed={isBookmarked}
                            title={isBookmarked ? 'Đã lưu trong Tủ phim' : 'Lưu vào Tủ phim'}
                            className={`min-h-[44px] min-w-[44px] w-11 h-11 sm:w-9 sm:h-9 sm:min-w-0 sm:min-h-0 rounded-full bg-white/[0.08] hover:bg-white/[0.2] border border-white/15 flex items-center justify-center transition-[transform,background-color,color,border-color] active:scale-95 cursor-pointer touch-manipulation ${
                                isBookmarked ? 'text-[#FF5500] border-[#FF5500]/40' : 'text-white'
                            }`}
                        >
                            <HeartIcon
                                size={16}
                                filled={isBookmarked}
                                className={isBookmarked ? 'text-[#FF5500]' : ''}
                            />
                        </button>

                        <button
                            type="button"
                            onClick={() => onCopyLink(movie)}
                            aria-label="Sao chép liên kết phim"
                            title="Sao chép liên kết"
                            className="min-h-[44px] min-w-[44px] w-11 h-11 sm:w-9 sm:h-9 sm:min-w-0 sm:min-h-0 rounded-full bg-white/[0.08] hover:bg-white/[0.2] border border-white/15 text-white flex items-center justify-center transition-[transform,background-color] active:scale-95 cursor-pointer touch-manipulation"
                        >
                            <Share2Icon size={16} />
                        </button>
                    </div>
                </div>

                {/* Part 3 — Info & Synopsis */}
                <div className="space-y-1.5 pt-0.5">
                    <Link href={`/phim/${encodedSlug}`}>
                        <a
                            onClick={onClose}
                            title={movie.name}
                            className="block text-[15.5px] font-bold text-white leading-snug truncate hover:text-[#FF6A1A] transition-colors cursor-pointer"
                        >
                            {movie.name}
                        </a>
                    </Link>

                    {metadataParts.length > 0 && (
                        <div className="text-[12.5px] font-medium text-gray-400 flex items-center flex-wrap gap-1.5">
                            {metadataParts.map((item, index) => (
                                <React.Fragment key={`${item}-${index}`}>
                                    {index > 0 && (
                                        <span aria-hidden="true" className="text-gray-600">
                                            •
                                        </span>
                                    )}
                                    <span>{item}</span>
                                </React.Fragment>
                            ))}
                        </div>
                    )}

                    {cleanedDescription && (
                        <p className="text-[12.5px] leading-[1.5] text-gray-300/90 line-clamp-3">
                            {cleanedDescription}
                        </p>
                    )}
                </div>
            </div>
        </div>,
        document.body
    )
}

export default MovieHoverPortal
