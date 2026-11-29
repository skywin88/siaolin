import React, { FunctionComponent, useEffect, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/router'
import { Movie as MovieType } from 'interfaces'
import {
    FALLBACK_POSTER,
    getMovieBackdropAndPoster,
    getTmdbImageSrcSet,
    imageUrl,
    resizeTmdbImageUrl,
} from 'utils/index'
import { useSiteConfig } from 'utils/SiteConfigContext'
import { triggerButtonPopunder } from 'utils/popunderTrigger'
import { sanitizeSafeAdUrl, useAds } from 'contexts/AdContext'
import { HeartIcon, VideoCountIcon, VipShieldIcon } from 'components/core/Icons'
import { useMovieHover, useMovieBookmarked } from 'components/movie/MovieHoverContext'

type RibbonType = 'MỚI' | 'HOT'

export interface MovieProps {
    movie: MovieType
    variant?: 'portrait' | 'landscape'
    badgeRibbon?: RibbonType | string
    eager?: boolean
}

function isVipMovie(movie: MovieType): boolean {
    return Boolean(
        (movie as any).is_vip ||
            (movie as any).chieurap ||
            Number(movie.rating || 0) >= 8.8
    )
}

function resolveCardRibbon(movie: MovieType, explicit?: RibbonType | string): RibbonType | string | undefined {
    if (explicit) return explicit
    const labels = Array.isArray(movie.labels)
        ? movie.labels.map((l) => String(l).toLowerCase())
        : []
    if (labels.some((l) => l.includes('hot') || l.includes('trending'))) {
        return 'HOT'
    }
    if (labels.some((l) => l.includes('mới') || l.includes('new'))) {
        return 'MỚI'
    }
    return undefined
}

function getEpisodeCountLabel(movie: MovieType): string | null {
    const current = (movie as any).episode_current
    if (current && typeof current === 'string') {
        const clean = current.trim()
        if (clean) return clean
    }
    const total = movie.total_episodes || (movie as any).episode_total
    if (typeof total === 'number' && total > 1) {
        return `${total} tập`
    }
    if (Array.isArray(movie.episodes) && movie.episodes.length > 1) {
        return `${movie.episodes.length} tập`
    }
    return null
}

const MovieCardComponent: FunctionComponent<MovieProps> = ({
    movie,
    variant = 'landscape',
    badgeRibbon,
    eager = false,
}) => {
    const {
        scheduleOpen,
        scheduleClose,
        closeImmediately,
        toggleBookmark,
    } = useMovieHover()
    const {
        getAdsForPosition,
        posterBadgeAd: contextPosterBadgeAd,
        posterBadgeMedia: contextPosterBadgeMedia,
        posterBadgeTarget: contextPosterBadgeTarget,
        trackImpression,
        trackClick,
    } = useAds()
    const { config: siteConfig } = useSiteConfig()

    const posterBadgeAd =
        contextPosterBadgeAd !== undefined
            ? contextPosterBadgeAd
            : getAdsForPosition('poster_badge')[0] ||
              getAdsForPosition('poster_watermark')[0] ||
              null
    const posterBadgeMedia =
        contextPosterBadgeMedia !== undefined
            ? contextPosterBadgeMedia
            : posterBadgeAd
            ? sanitizeSafeAdUrl(posterBadgeAd.media_url, { allowLocalMedia: true })
            : ''
    const posterBadgeTarget =
        contextPosterBadgeTarget !== undefined
            ? contextPosterBadgeTarget
            : posterBadgeAd
            ? sanitizeSafeAdUrl(posterBadgeAd.target_url, {
                  allowLocalMedia: true,
                  allowRelativePath: true,
              })
            : ''

    useEffect(() => {
        if (posterBadgeAd?._id) {
            trackImpression(posterBadgeAd._id)
        }
    }, [posterBadgeAd?._id, trackImpression])

    const { poster, backdrop, needsBlurredBackdrop } = getMovieBackdropAndPoster(movie, {
        posterSize: 'w342',
        backdropSize: 'w500',
    })
    const activeRibbon = resolveCardRibbon(movie, badgeRibbon)
    const primarySrc =
        backdrop && backdrop !== FALLBACK_POSTER
            ? backdrop
            : poster || FALLBACK_POSTER
    const primarySrcSet = getTmdbImageSrcSet(primarySrc, ['w500', 'w780'])
    const primarySizes =
        '(max-width: 639px) 74vw, (max-width: 767px) 44vw, (max-width: 1023px) 33vw, (max-width: 1279px) 25vw, 17vw'
    const fallbackSrc =
        poster && poster !== primarySrc
            ? poster
            : backdrop && backdrop !== primarySrc
            ? backdrop
            : ''

    const [logoLoadError, setLogoLoadError] = useState(false)
    const hasValidLogo = Boolean(
        (movie as any).title_logo_url &&
        String((movie as any).title_logo_url).trim() &&
        !logoLoadError
    )

    const movieId = String(movie._id || '')
    const router = useRouter()
    const isBookmarked = useMovieBookmarked(movieId, Boolean((movie as any).is_bookmarked))
    const slug = (movie as any).slug || movie._id || ''
    const isVip = isVipMovie(movie)
    const episodeLabel = getEpisodeCountLabel(movie)

    const handleToggleFavorite = (e: React.MouseEvent<HTMLButtonElement>) => {
        e.preventDefault()
        e.stopPropagation()
        toggleBookmark(movie)
    }

    const handleCardClick = () => {
        closeImmediately()
        triggerButtonPopunder('movie_card_click', {
            siteConfig,
            getAdsForPosition,
            trackImpression,
            trackClick,
        })
    }

    const hasMovieSponsorBadge = Boolean(
        (movie as any).is_sponsored ||
            (movie as any).sponsor_badge ||
            (movie as any).watermark_badge
    )

    return (
        <div
            className="group/card relative block w-full min-w-0 cursor-pointer select-none"
            onMouseEnter={(e) => {
                scheduleOpen(
                    movie,
                    e.currentTarget,
                    typeof badgeRibbon === 'string' ? badgeRibbon : undefined
                )
                if (slug) {
                    router.prefetch(`/phim/${encodeURIComponent(String(slug))}`).catch(() => {})
                }
            }}
            onMouseLeave={scheduleClose}
        >
            <Link href={`/phim/${encodeURIComponent(String(slug))}`}>
                <a
                    onClick={handleCardClick}
                    className="block w-full focus:outline-none focus-visible:ring-2 focus-visible:ring-white/60 rounded-xl transition-transform duration-150 active:scale-[0.98] touch-manipulation"
                >
                    {/* Zero-Clutter 16:9 Landscape Frame (Chuẩn hóa 100% 16:9) */}
                    <div
                        className="aspect-[16/9] rounded-xl overflow-hidden relative bg-[#222533] after:pointer-events-none after:absolute after:inset-0 after:rounded-xl after:border after:border-white/30 after:opacity-0 [@media(hover:hover)]:group-hover/card:after:opacity-100 after:transition-opacity after:duration-250"
                        style={{ aspectRatio: '16 / 9' }}
                    >
                        {/* Smart Blurred Backdrop Fallback: Nếu ảnh chỉ có ảnh dọc 2:3 (needsBlurredBackdrop), hiển thị lớp nền mờ */}
                        {needsBlurredBackdrop && (
                            <img
                                src={primarySrc}
                                alt=""
                                aria-hidden="true"
                                tabIndex={-1}
                                loading={eager ? 'eager' : 'lazy'}
                                decoding="async"
                                referrerPolicy="no-referrer"
                                onError={(e) => {
                                    e.currentTarget.style.display = 'none'
                                }}
                                className="absolute inset-0 w-full h-full object-cover scale-125 blur-xl opacity-40 pointer-events-none select-none"
                            />
                        )}

                        {/* Khung hình chính */}
                        <img
                            src={primarySrc}
                            srcSet={primarySrcSet}
                            sizes={primarySrcSet ? primarySizes : undefined}
                            alt={movie.name}
                            loading={eager ? 'eager' : 'lazy'}
                            decoding="async"
                            referrerPolicy="no-referrer"
                            onError={(e) => {
                                const target = e.currentTarget
                                target.removeAttribute('srcset')
                                if (
                                    fallbackSrc &&
                                    target.src !== fallbackSrc &&
                                    !target.dataset.triedFallback
                                ) {
                                    target.dataset.triedFallback = '1'
                                    target.src = fallbackSrc
                                } else {
                                    target.onerror = null
                                    target.src = FALLBACK_POSTER
                                }
                            }}
                            className={`w-full h-full ${
                                needsBlurredBackdrop
                                    ? 'relative z-[1] object-contain object-center'
                                    : 'object-cover object-center'
                            } [@media(hover:hover)]:group-hover/card:scale-[1.04] transition-transform duration-300 ease-out`}
                            style={{ objectPosition: 'center' }}
                        />

                        {/* Gradient Scrim đáy */}
                        <div className="absolute inset-x-0 bottom-0 h-[45%] bg-gradient-to-t from-black/85 via-black/25 to-transparent pointer-events-none z-10" />

                        {/* Top-Left: Tối đa 1 badge (Tài Trợ / HOT / MỚI) */}
                        {hasMovieSponsorBadge ? (
                            <div className="absolute top-2 left-2 z-20 pointer-events-none flex items-center gap-1 px-2 py-0.5 rounded-md bg-black/75 border border-amber-400/40 shadow-lg text-[9px] font-bold text-amber-300 uppercase tracking-wider">
                                <span>{(movie as any).sponsor_badge || (movie as any).watermark_badge || 'Tài Trợ'}</span>
                            </div>
                        ) : posterBadgeAd && !posterBadgeTarget ? (
                            <div className="absolute top-2 left-2 z-20 pointer-events-none flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-black/75 border border-amber-400/40 shadow-lg text-[9px] font-bold text-amber-300 uppercase tracking-wider max-w-[75%]">
                                {posterBadgeMedia && (
                                    <img
                                        src={posterBadgeMedia}
                                        alt={posterBadgeAd.title || 'Tài trợ'}
                                        loading="lazy"
                                        decoding="async"
                                        referrerPolicy="no-referrer"
                                        className="w-3.5 h-3.5 rounded-sm object-cover shrink-0"
                                    />
                                )}
                                <span className="truncate">
                                    {posterBadgeAd.badge_label || posterBadgeAd.title || 'Tài Trợ'}
                                </span>
                            </div>
                        ) : !posterBadgeAd && activeRibbon ? (
                            <div
                                className={`absolute top-2 left-2 z-20 pointer-events-none px-2 py-0.5 rounded-md text-[10px] font-extrabold uppercase tracking-wider shadow-md ${
                                    activeRibbon === 'HOT'
                                        ? 'bg-gradient-to-r from-red-600 to-orange-500 text-white'
                                        : 'bg-gradient-to-r from-emerald-600 to-teal-500 text-white'
                                }`}
                            >
                                {activeRibbon}
                            </div>
                        ) : null}

                        {/* Bottom-Left mini Title Logo for 16:9 Landscape Card */}
                        {hasValidLogo && (
                            <div className="absolute bottom-2 left-2.5 z-20 pointer-events-none flex items-end max-w-[60%]">
                                <img
                                    src={imageUrl((movie as any).title_logo_url)}
                                    alt={movie.name}
                                    loading="lazy"
                                    decoding="async"
                                    referrerPolicy="no-referrer"
                                    onError={() => setLogoLoadError(true)}
                                    className="max-h-7 max-w-full object-contain drop-shadow-[0_2px_8px_rgba(0,0,0,0.85)]"
                                />
                            </div>
                        )}

                        {/* Bottom-Right: Tối đa 1 badge (Tập {n} / FHD / VIP) */}
                        {episodeLabel ? (
                            <span className="absolute bottom-2 right-2 z-20 pointer-events-none bg-black/75 text-white/90 text-[11px] font-medium px-2 py-0.5 rounded-md flex items-center gap-1 border border-white/10 shadow-sm backdrop-blur-sm">
                                <VideoCountIcon size={12} className="text-white/80" />
                                <span>{episodeLabel}</span>
                            </span>
                        ) : (movie as any).quality ? (
                            <span className="absolute bottom-2 right-2 z-20 pointer-events-none bg-black/75 text-white/90 text-[11px] font-medium px-2 py-0.5 rounded-md flex items-center gap-1 border border-white/10 shadow-sm backdrop-blur-sm">
                                <span>{String((movie as any).quality).toUpperCase()}</span>
                            </span>
                        ) : isVip ? (
                            <span className="absolute bottom-2 right-2 z-20 pointer-events-none bg-black/75 text-amber-300 text-[11px] font-semibold px-2 py-0.5 rounded-md flex items-center gap-1 border border-white/10 shadow-sm backdrop-blur-sm">
                                <VipShieldIcon size={12} />
                                <span>VIP</span>
                            </span>
                        ) : null}
                    </div>

                    {/* Crisp Title Below Frame (Replaced by mini title logo on 16:9 landscape cards) */}
                    {!hasValidLogo && (
                        <h3 className="mt-2 text-[14px] font-medium text-white/90 group-hover/card:text-white line-clamp-2 leading-snug text-left transition-colors">
                            {movie.name}
                        </h3>
                    )}
                </a>
            </Link>

            {/* Top-Left Corner: Clickable Poster Badge Ad (Sibling outside Link for valid HTML5) */}
            {!hasMovieSponsorBadge && posterBadgeAd && posterBadgeTarget && (
                <button
                    type="button"
                    data-no-popunder="true"
                    onClick={(e) => {
                        e.preventDefault()
                        e.stopPropagation()
                        trackClick(posterBadgeAd._id)
                        window.open(posterBadgeTarget, '_blank', 'noopener,noreferrer')
                    }}
                    title={posterBadgeAd.title || 'Tài trợ'}
                    className="absolute top-2 left-2 z-20 flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-black/75 hover:bg-black border border-amber-400/50 shadow-lg text-[9px] font-bold text-amber-300 uppercase tracking-wider max-w-[70%] cursor-pointer transition"
                >
                    {posterBadgeMedia && (
                        <img
                            src={posterBadgeMedia}
                            alt={posterBadgeAd.title || 'Tài trợ'}
                            loading="lazy"
                            decoding="async"
                            referrerPolicy="no-referrer"
                            className="w-3.5 h-3.5 rounded-sm object-cover shrink-0"
                        />
                    )}
                    <span className="truncate">
                        {posterBadgeAd.badge_label || posterBadgeAd.title || 'Tài Trợ'}
                    </span>
                </button>
            )}

            {/* Top-Right Corner: Dedicated Favorite Heart Button (Touch target >= 44px on mobile) */}
            <button
                type="button"
                onClick={handleToggleFavorite}
                aria-label={
                    isBookmarked
                        ? `Bỏ lưu ${movie.name} khỏi Tủ Phim`
                        : `Lưu ${movie.name} vào Tủ Phim`
                }
                aria-pressed={isBookmarked}
                title={isBookmarked ? 'Đã lưu trong Tủ Phim' : 'Thêm vào Tủ Phim'}
                className={`absolute top-1 right-1 sm:top-2 sm:right-2 z-20 min-w-[44px] min-h-[44px] w-11 h-11 sm:w-8 sm:h-8 sm:min-w-0 sm:min-h-0 rounded-full bg-[#111111]/85 hover:bg-[#111111] border border-white/15 flex items-center justify-center transition-opacity transition-transform duration-200 active:scale-[0.88] cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-white/60 touch-manipulation ${
                    isBookmarked
                        ? 'opacity-100 text-[#ff5e1a]'
                        : 'opacity-80 sm:opacity-0 [@media(hover:hover)]:group-hover/card:opacity-100 focus:opacity-100 text-white/90 hover:text-white'
                }`}
            >
                <HeartIcon size={14} filled={isBookmarked} />
            </button>
        </div>
    )
}

const MovieCard = React.memo(MovieCardComponent)
MovieCard.displayName = 'MovieCard'

export default MovieCard
