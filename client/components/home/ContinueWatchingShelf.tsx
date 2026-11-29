import React, { useState, useEffect, useCallback } from 'react'
import dynamic from 'next/dynamic'
import Link from 'next/link'
import { useSelector } from 'react-redux'
import { ReduxState } from 'store'
import { useAppDispatch } from 'hooks'
import { useViewportMode } from 'hooks/useViewportMode'
import { logout } from 'reducers/user'
import {
    baseUrl,
    FALLBACK_POSTER,
    fetchUserDashboardCached,
    getMovieBackdropAndPoster,
    getTmdbImageSrcSet,
    invalidateUserDashboardCache,
} from 'utils/index'
import { PlayIcon, XIcon, ChevronRightIcon } from 'components/core/Icons'
import type { MovieRailProps } from './MovieRail'

const MovieRail = dynamic<MovieRailProps>(() => import('./MovieRail'), {
    ssr: false,
})

export interface WatchHistoryItem {
    _id: string
    movie_id: string
    movie_slug: string
    movie_name: string
    poster_url?: string
    thumb_url?: string
    backdrop_url?: string
    card_backdrop_url?: string
    hero_backdrop_url?: string
    image_orientation_mode?: string
    isMovie?: boolean
    episode_number: number
    current_time: number
    duration: number
    updatedAt?: string
}

export interface ContinueWatchingShelfProps {
    initialHistory?: WatchHistoryItem[] | null
}

function filterInProgressHistory(rawHistory: WatchHistoryItem[]): WatchHistoryItem[] {
    return rawHistory.filter((item) => {
        const ct = Number(item.current_time) || 0
        const dur = Number(item.duration) || 0
        if (ct <= 10) return false
        if (dur > 0 && ct >= dur - 15) return false
        return true
    })
}

const CONTINUE_TRACK_CLASS =
    'grid grid-flow-col justify-start gap-3.5 sm:gap-4 overflow-x-auto scroll-smooth no-scrollbar pt-0.5 pb-1 px-0.5 -mx-0.5 auto-cols-[74%] sm:auto-cols-[44%] md:auto-cols-[calc((100%-32px)/3)] lg:auto-cols-[calc((100%-48px)/4)] xl:auto-cols-[calc((100%-80px)/6)]'

export const ContinueWatchingShelf: React.FC<ContinueWatchingShelfProps> = ({
    initialHistory = null,
}) => {
    const viewport = useViewportMode()
    const dispatch = useAppDispatch()
    const userLogin = useSelector((state: ReduxState) => (state as any).userLogin)
    const token: string = userLogin?.userInfo?.token || ''
    const hasInitialHistory = Array.isArray(initialHistory)
    const [historyItems, setHistoryItems] = useState<WatchHistoryItem[]>(() =>
        hasInitialHistory ? filterInProgressHistory(initialHistory!) : []
    )

    const handleUnauthorized = useCallback(() => {
        invalidateUserDashboardCache()
        dispatch(logout())
        if (typeof window !== 'undefined') {
            try {
                localStorage.removeItem('userInfo')
                localStorage.removeItem('token')
            } catch {
                // Ignore storage errors
            }
        }
        setHistoryItems([])
    }, [dispatch])

    useEffect(() => {
        if (hasInitialHistory) {
            setHistoryItems(filterInProgressHistory(initialHistory!))
            return
        }
        if (!token) {
            setHistoryItems([])
            return
        }

        let cancelled = false

        fetchUserDashboardCached(token).then(({ status, data }) => {
            if (cancelled) return
            if (status === 401) {
                handleUnauthorized()
                return
            }
            if (data && Array.isArray(data.history)) {
                setHistoryItems(filterInProgressHistory(data.history))
            }
        })

        return () => {
            cancelled = true
        }
    }, [token, hasInitialHistory, initialHistory, handleUnauthorized])

    const handleRemoveItem = async (
        e: React.MouseEvent<HTMLButtonElement>,
        itemId: string
    ) => {
        e.preventDefault()
        e.stopPropagation()
        if (!token) return

        setHistoryItems((prev) => prev.filter((i) => i._id !== itemId))
        invalidateUserDashboardCache()
        try {
            const encodedItemId = encodeURIComponent(String(itemId))
            const res = await fetch(`${baseUrl}/api/users/history/${encodedItemId}/delete/`, {
                method: 'DELETE',
                headers: {
                    Authorization: `Bearer ${token}`,
                    Accept: 'application/json',
                },
            })
            if (res.status === 401) {
                handleUnauthorized()
            }
        } catch {
            // Ignore
        }
    }

    if (historyItems.length === 0) {
        return null
    }

    const railCards = historyItems.map((item) => {
        const ct = Math.max(0, Number(item.current_time) || 0)
        const dur = Math.max(0, Number(item.duration) || 0)
        const progressPercent =
            dur > 0 ? Math.min(100, Math.max(2, Math.round((ct / dur) * 100))) : 25
        const remainingSec = Math.max(0, dur - ct)
        const remainingMin = Math.ceil(remainingSec / 60)
        const remainingLabel =
            dur > 0 && remainingMin > 0
                ? `Còn ${remainingMin} phút`
                : `Đã xem ${Math.ceil(ct / 60)} phút`
        const safeEpisode = Math.max(1, Number(item.episode_number) || 1)
        const episodeLabel = item.isMovie ? 'Bản Full' : `Tập ${safeEpisode}`
        const safeMovieParam = encodeURIComponent(
            String(item.movie_slug || item.movie_id || '')
        )
        const movieUrl = `/xem-phim/${safeMovieParam}?ep=${safeEpisode}&t=${Math.floor(ct)}`
        const thumbSrc = getMovieBackdropAndPoster(item, { backdropSize: 'w500' }).backdrop
        const thumbSrcSet = getTmdbImageSrcSet(thumbSrc, ['w342', 'w500'])

        return (
            <div
                key={item._id}
                className="group/item relative w-full min-w-0 snap-start select-none"
            >
                <Link href={movieUrl}>
                    <a className="block w-full focus:outline-none focus-visible:ring-2 focus-visible:ring-white/60 rounded-xl">
                        {/* Zero-Clutter 16:9 Card Frame with Flush Progress Bar */}
                        <div className="aspect-[16/9] rounded-xl overflow-hidden relative bg-[#181A20] ring-1 ring-white/0 group-hover/item:ring-white/20 transition-all duration-300">
                            <img
                                src={thumbSrc}
                                srcSet={thumbSrcSet}
                                sizes={
                                    thumbSrcSet
                                        ? '(max-width: 639px) 74vw, (max-width: 1023px) 33vw, 17vw'
                                        : undefined
                                }
                                alt={item.movie_name}
                                loading="lazy"
                                decoding="async"
                                referrerPolicy="no-referrer"
                                className="w-full h-full object-cover group-hover/item:scale-[1.03] transition-transform duration-300 ease-out"
                                onError={(e) => {
                                    const target = e.currentTarget
                                    target.removeAttribute('srcset')
                                    target.onerror = null
                                    target.src = FALLBACK_POSTER
                                }}
                            />

                            {/* Subtle Center Resume Play Indicator on Hover */}
                            <div className="absolute inset-0 bg-black/25 opacity-0 group-hover/item:opacity-100 transition-opacity duration-200 flex items-center justify-center pointer-events-none">
                                <div className="w-10 h-10 rounded-full bg-[#0D0E12]/85 border border-white/25 text-white flex items-center justify-center">
                                    <PlayIcon size={16} className="ml-0.5" />
                                </div>
                            </div>

                            {/* Flush Bottom Progress Bar (GPU-composited scaleX) */}
                            <div className="absolute bottom-0 inset-x-0 h-1 bg-white/20 overflow-hidden">
                                <div
                                    className="h-full w-full origin-left bg-[#FF5500] transition-transform duration-300"
                                    style={{
                                        transform: `scaleX(${progressPercent / 100})`,
                                    }}
                                />
                            </div>
                        </div>

                        {/* Clean Title & Minimal Episode Caption Below Thumbnail */}
                        <h3
                            className="mt-2.5 text-[14px] font-medium text-white/90 group-hover/item:text-white line-clamp-1 leading-snug text-left transition-colors"
                            title={item.movie_name}
                        >
                            {item.movie_name}
                        </h3>
                        <p className="mt-0.5 text-[12px] text-white/50 line-clamp-1 text-left">
                            {episodeLabel} • {remainingLabel}
                        </p>
                    </a>
                </Link>

                {/* Top-Right Delete History Button (Accessible on mobile touch & desktop hover) */}
                <button
                    type="button"
                    onClick={(e) => handleRemoveItem(e, item._id)}
                    className="absolute top-1.5 right-1.5 z-20 w-8 h-8 sm:w-7 sm:h-7 rounded-full bg-[#0D0E12]/85 hover:bg-red-600 border border-white/20 text-white flex items-center justify-center opacity-80 sm:opacity-0 sm:group-hover/item:opacity-100 focus:opacity-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-white/60 transition-opacity duration-200 cursor-pointer"
                    title="Xóa khỏi lịch sử xem"
                    aria-label={`Xóa ${item.movie_name} khỏi lịch sử xem`}
                >
                    <XIcon size={14} />
                </button>
            </div>
        )
    })

    return (
        <section className="relative mb-10 md:mb-12 rail-cv">
            {/* Unified Section Header */}
            <div className="flex items-center mb-4">
                <h2 className="text-[18px] md:text-[20px] font-bold text-white tracking-tight">
                    Tiếp tục xem
                </h2>
                <Link href="/profile?tab=history">
                    <a
                        aria-label="Xem tất cả Tiếp tục xem"
                        className="w-6 h-6 rounded-full bg-white/10 hover:bg-white/20 text-white/80 hover:text-white flex items-center justify-center ml-2 transition-colors shrink-0"
                    >
                        <ChevronRightIcon size={14} />
                    </a>
                </Link>
            </div>

            {!viewport.mounted ? (
                <div className="relative">
                    <div className={CONTINUE_TRACK_CLASS}>{railCards}</div>
                </div>
            ) : (
                <MovieRail
                    title="Tiếp tục xem"
                    itemCount={historyItems.length}
                    trackClassName={CONTINUE_TRACK_CLASS}
                    bottomOffsetClass="bottom-12"
                >
                    {railCards}
                </MovieRail>
            )}
        </section>
    )
}

export default ContinueWatchingShelf
