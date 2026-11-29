import React, { FunctionComponent, useState, useEffect } from 'react'
import Link from 'next/link'
import { Movie as IMovie } from 'interfaces'
import { baseUrl, getMovieBackdropAndPoster, FALLBACK_POSTER, DEFAULT_AVATAR } from 'utils'
import { getTaxonomy } from 'utils/taxonomyCache'
import {
    FlameIcon,
    TrophyIcon,
    HeartIcon,
    MessageSquareIcon,
    StarIcon,
    ChevronRightIcon,
    SparklesIcon,
    UserIcon,
} from 'components/core/Icons'

interface CommunityRankingProps {
    fallbackMovies?: IMovie[]
    recentReviews?: any[]
}

interface ReviewItem {
    id: string
    userName: string
    userAvatar?: string
    movieTitle: string
    movieSlug: string
    rating: number
    content: string
    timeAgo: string
}

interface TrendingGenreItem {
    name: string
    count: string
    hot: boolean
    query: string
}

const mapRawReview = (item: any, idx: number): ReviewItem => ({
    id: String(item.id || item._id || `rev-${idx}`),
    userName: item.userName || item.user_name || item.name || 'Khán giả MeoPhim',
    userAvatar: item.userAvatar || item.user_avatar || item.avatar_url || DEFAULT_AVATAR,
    movieTitle: item.movieTitle || item.movie_title || item.movie_name || 'Phim nổi bật',
    movieSlug: item.movieSlug || item.movie_slug || item.movie_id || '',
    rating: Number(item.rating || 5),
    content: item.content || item.comment || '',
    timeAgo: item.timeAgo || item.time_ago || item.created_at || 'Mới đây',
})

export const CommunityRankingSection: FunctionComponent<CommunityRankingProps> = ({
    fallbackMovies = [],
    recentReviews = [],
}) => {
    const [reviews, setReviews] = useState<ReviewItem[]>(() =>
        Array.isArray(recentReviews) && recentReviews.length > 0
            ? recentReviews.map(mapRawReview).filter((r) => Boolean(r.content))
            : []
    )
    const [trendingGenres, setTrendingGenres] = useState<TrendingGenreItem[]>([])
    const [apiTopCommented, setApiTopCommented] = useState<IMovie[]>([])
    const [apiTopFavorited, setApiTopFavorited] = useState<IMovie[]>([])
    const [activeReviewIdx, setActiveReviewIdx] = useState(0)

    useEffect(() => {
        if (Array.isArray(recentReviews) && recentReviews.length > 0) {
            const mapped = recentReviews.map(mapRawReview).filter((r) => Boolean(r.content))
            if (mapped.length > 0) setReviews(mapped)
        }
    }, [recentReviews])

    useEffect(() => {
        let isMounted = true
        Promise.allSettled([
            fetch(`${baseUrl}/api/appearance/community-ranking/`).then((r) =>
                r.ok ? r.json() : null
            ),
            getTaxonomy(),
        ]).then(([commRes, taxRes]) => {
            if (!isMounted) return
            if (commRes.status === 'fulfilled' && commRes.value) {
                const data = commRes.value
                const rawRevs = Array.isArray(data.reviews)
                    ? data.reviews
                    : Array.isArray(data.recent_reviews)
                    ? data.recent_reviews
                    : []
                if (rawRevs.length > 0) {
                    setReviews(rawRevs.map(mapRawReview).filter((r: ReviewItem) => Boolean(r.content)))
                }
                if (Array.isArray(data.top_commented) && data.top_commented.length > 0) {
                    setApiTopCommented(data.top_commented)
                }
                const rawFavorited = Array.isArray(data.top_favorited)
                    ? data.top_favorited
                    : Array.isArray(data.top_bookmarked)
                    ? data.top_bookmarked
                    : []
                if (rawFavorited.length > 0) {
                    setApiTopFavorited(rawFavorited)
                }
                if (Array.isArray(data.trending_genres) && data.trending_genres.length > 0) {
                    const mappedGenres: TrendingGenreItem[] = data.trending_genres
                        .map((g: any, i: number) => {
                            const label = String(g?.name || g?.genre || g?.label || '').trim()
                            if (!label) return null
                            const rawCount = g?.count
                            const countText =
                                typeof rawCount === 'number'
                                    ? `${rawCount.toLocaleString('vi-VN')} phim`
                                    : typeof rawCount === 'string' && rawCount.trim()
                                    ? rawCount.trim()
                                    : 'Kho phim chuẩn HD'
                            return {
                                name: label,
                                count: countText,
                                hot: typeof g?.hot === 'boolean' ? g.hot : i < 2,
                                query: String(g?.query || g?.slug || label),
                            }
                        })
                        .filter((x: TrendingGenreItem | null): x is TrendingGenreItem => Boolean(x))
                    if (mappedGenres.length > 0) {
                        setTrendingGenres(mappedGenres)
                    }
                }
            }
            if (taxRes.status === 'fulfilled' && taxRes.value) {
                const tax = taxRes.value
                if (Array.isArray(tax.genres) && tax.genres.length > 0) {
                    setTrendingGenres((prev) =>
                        prev.length > 0
                            ? prev
                            : tax.genres.slice(0, 4).map((g: any, i: number) => ({
                                  name: g.label,
                                  count:
                                      typeof g.count === 'number'
                                          ? `${g.count.toLocaleString('vi-VN')} phim`
                                          : 'Kho phim chuẩn HD',
                                  hot: i < 2,
                                  query: g.slug || g.label,
                              }))
                    )
                }
            }
        })

        return () => {
            isMounted = false
        }
    }, [])

    const safeIdx = reviews.length ? activeReviewIdx % reviews.length : 0
    const activeReview = reviews[safeIdx]

    const topCommented =
        apiTopCommented.length > 0 ? apiTopCommented.slice(0, 4) : fallbackMovies.slice(0, 4)
    const topFavorited =
        apiTopFavorited.length > 0
            ? apiTopFavorited.slice(0, 4)
            : fallbackMovies.slice(4, 8).length > 0
            ? fallbackMovies.slice(4, 8)
            : fallbackMovies.slice(0, 4)

    return (
        <section className="w-full my-12 sm:my-16 space-y-8">
            {/* 1. Community Header */}
            <div className="flex items-center justify-between">
                <div className="flex items-center gap-3">
                    <span className="w-10 h-10 rounded-xl bg-gradient-to-br from-amber-500/20 to-orange-500/20 border border-amber-500/30 flex items-center justify-center text-amber-400 shadow-md">
                        <FlameIcon size={20} />
                    </span>
                    <div>
                        <h2 className="text-xl sm:text-2xl font-bold text-white tracking-tight flex items-center gap-2">
                            Cộng Đồng & Bảng Xếp Hạng
                        </h2>
                        <p className="text-xs sm:text-sm text-white/55 mt-0.5">
                            Cập nhật xu hướng thảo luận, đánh giá chân thực từ cộng đồng MeoPhim
                        </p>
                    </div>
                </div>
            </div>

            {/* 2. Top Review Slider Banner (rendered only when real reviews exist) */}
            {reviews.length > 0 && (
                <div className="p-6 sm:p-8 rounded-2xl bg-gradient-to-r from-[var(--bg-surface)] via-[var(--bg-elevated)] to-[var(--bg-surface)] border border-[var(--border-subtle)] relative overflow-hidden shadow-xl">
                    <div
                        aria-hidden="true"
                        className="absolute -top-16 -right-16 w-64 h-64 rounded-full bg-[var(--accent)]/10 blur-[90px] pointer-events-none"
                    />

                    <div className="flex flex-col md:flex-row items-start md:items-center justify-between gap-6 relative z-10">
                        <div className="flex items-start gap-4 max-w-3xl">
                            <div className="w-12 h-12 rounded-full overflow-hidden border-2 border-[var(--accent)]/50 shrink-0 bg-white/10">
                                <img
                                    src={activeReview?.userAvatar || DEFAULT_AVATAR}
                                    alt="Avatar"
                                    referrerPolicy="no-referrer"
                                    onError={(e) => {
                                        const target = e.currentTarget
                                        target.onerror = null
                                        target.src = DEFAULT_AVATAR
                                    }}
                                    className="w-full h-full object-cover"
                                />
                            </div>
                            <div className="space-y-1.5">
                                <div className="flex flex-wrap items-center gap-2">
                                    <span className="font-semibold text-white text-sm">
                                        {activeReview?.userName}
                                    </span>
                                    <span className="text-xs text-white/40">•</span>
                                    <span className="text-xs text-white/50">
                                        {activeReview?.timeAgo}
                                    </span>
                                    <span className="text-xs px-2 py-0.5 rounded-full bg-[var(--accent)]/15 text-[var(--accent)] font-medium border border-[var(--accent)]/30">
                                        {activeReview?.movieTitle}
                                    </span>
                                    <span className="flex items-center gap-0.5 text-amber-400 text-xs font-bold">
                                        <StarIcon size={12} className="fill-amber-400" />
                                        {activeReview?.rating}
                                    </span>
                                </div>
                                <p className="text-white/80 text-sm italic leading-relaxed line-clamp-2">
                                    &ldquo;{activeReview?.content}&rdquo;
                                </p>
                            </div>
                        </div>

                        {/* Review switcher dots */}
                        <div className="flex items-center gap-1.5 self-end md:self-center shrink-0">
                            {reviews.map((_, i) => (
                                <button
                                    key={i}
                                    type="button"
                                    aria-label={`Bình luận ${i + 1}`}
                                    onClick={() => setActiveReviewIdx(i)}
                                    className={`h-2 rounded-full transition-all cursor-pointer ${
                                        i === safeIdx
                                            ? 'w-6 bg-[var(--accent)] shadow-sm shadow-[var(--accent)]/50'
                                            : 'w-2 bg-white/20 hover:bg-white/40'
                                    }`}
                                />
                            ))}
                        </div>
                    </div>
                </div>
            )}

            {/* 3. 4-Column Bento Grid */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-5">
                {/* Column 1: Sôi Nổi Nhất */}
                <div className="p-5 rounded-2xl bg-[var(--bg-surface)] border border-[var(--border-subtle)] space-y-4 hover:border-white/15 transition-all">
                    <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                        <div className="flex items-center gap-2">
                            <span className="w-7 h-7 rounded-lg bg-orange-500/15 text-orange-400 flex items-center justify-center">
                                <FlameIcon size={15} />
                            </span>
                            <h3 className="text-sm font-bold text-white tracking-tight">Sôi Nổi Nhất</h3>
                        </div>
                        <span className="text-[11px] text-white/40 font-medium">Thảo luận</span>
                    </div>

                    <div className="space-y-3">
                        {topCommented.length === 0 ? (
                            <div className="p-4 rounded-xl bg-white/[0.03] border border-white/[0.06] text-center text-xs text-white/50">
                                Chưa có dữ liệu phim nổi bật.
                            </div>
                        ) : (
                            topCommented.map((movie, idx) => {
                                const { poster, backdrop } = getMovieBackdropAndPoster(movie)
                                const thumbnail = backdrop || (movie as any).thumb_url || poster || FALLBACK_POSTER
                                const slug = (movie as any).slug || movie._id || ''
                                const viewCount = Number((movie as any).view_total || movie.views || 0)
                                return (
                                    <Link key={movie._id || idx} href={`/phim/${encodeURIComponent(String(slug))}`}>
                                        <a className="group flex items-center gap-3 p-1.5 rounded-xl hover:bg-white/[0.04] transition-all">
                                            <span className={`w-5 text-center font-bold text-xs ${
                                                idx === 0 ? 'text-amber-400' : idx === 1 ? 'text-slate-300' : idx === 2 ? 'text-amber-600' : 'text-white/40'
                                            }`}>
                                                0{idx + 1}
                                            </span>
                                            <img
                                                src={thumbnail}
                                                alt={movie.name}
                                                loading="lazy"
                                                decoding="async"
                                                referrerPolicy="no-referrer"
                                                onError={(e) => {
                                                    const target = e.currentTarget
                                                    target.onerror = null
                                                    target.src = FALLBACK_POSTER
                                                }}
                                                className="w-16 h-9 sm:w-20 sm:h-11 aspect-[16/9] object-cover object-center rounded-lg shrink-0 border border-white/10 group-hover:border-[var(--accent)]/50 transition-all shadow-sm"
                                            />
                                            <div className="min-w-0 flex-1">
                                                <p className="text-xs font-semibold text-white/90 group-hover:text-[var(--accent)] transition-colors line-clamp-1">
                                                    {movie.name}
                                                </p>
                                                <p className="text-[11px] text-white/40 mt-0.5 flex items-center gap-1">
                                                    <MessageSquareIcon size={10} />
                                                    {Number(movie.numReviews || 0) > 0
                                                        ? `${Number(movie.numReviews).toLocaleString('vi-VN')} thảo luận`
                                                        : `${viewCount.toLocaleString('vi-VN')} lượt xem`}
                                                </p>
                                            </div>
                                        </a>
                                    </Link>
                                )
                            })
                        )}
                    </div>
                </div>

                {/* Column 2: Yêu Thích Nhất */}
                <div className="p-5 rounded-2xl bg-[var(--bg-surface)] border border-[var(--border-subtle)] space-y-4 hover:border-white/15 transition-all">
                    <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                        <div className="flex items-center gap-2">
                            <span className="w-7 h-7 rounded-lg bg-rose-500/15 text-rose-400 flex items-center justify-center">
                                <HeartIcon size={15} filled />
                            </span>
                            <h3 className="text-sm font-bold text-white tracking-tight">Yêu Thích Nhất</h3>
                        </div>
                        <span className="text-[11px] text-white/40 font-medium">Tủ phim</span>
                    </div>

                    <div className="space-y-3">
                        {topFavorited.length === 0 ? (
                            <div className="p-4 rounded-xl bg-white/[0.03] border border-white/[0.06] text-center text-xs text-white/50">
                                Chưa có dữ liệu phim nổi bật.
                            </div>
                        ) : (
                            topFavorited.map((movie, idx) => {
                                const { poster, backdrop } = getMovieBackdropAndPoster(movie)
                                const thumbnail = backdrop || (movie as any).thumb_url || poster || FALLBACK_POSTER
                                const slug = (movie as any).slug || movie._id || ''
                                const viewCount = Number((movie as any).view_total || movie.views || 0)
                                return (
                                    <Link key={movie._id || idx} href={`/phim/${encodeURIComponent(String(slug))}`}>
                                        <a className="group flex items-center gap-3 p-1.5 rounded-xl hover:bg-white/[0.04] transition-all">
                                            <span className={`w-5 text-center font-bold text-xs ${
                                                idx === 0 ? 'text-amber-400' : idx === 1 ? 'text-slate-300' : idx === 2 ? 'text-amber-600' : 'text-white/40'
                                            }`}>
                                                0{idx + 1}
                                            </span>
                                            <img
                                                src={thumbnail}
                                                alt={movie.name}
                                                loading="lazy"
                                                decoding="async"
                                                referrerPolicy="no-referrer"
                                                onError={(e) => {
                                                    const target = e.currentTarget
                                                    target.onerror = null
                                                    target.src = FALLBACK_POSTER
                                                }}
                                                className="w-16 h-9 sm:w-20 sm:h-11 aspect-[16/9] object-cover object-center rounded-lg shrink-0 border border-white/10 group-hover:border-[var(--accent)]/50 transition-all shadow-sm"
                                            />
                                            <div className="min-w-0 flex-1">
                                                <p className="text-xs font-semibold text-white/90 group-hover:text-rose-400 transition-colors line-clamp-1">
                                                    {movie.name}
                                                </p>
                                                <p className="text-[11px] text-white/40 mt-0.5 flex items-center gap-1">
                                                    <HeartIcon size={10} filled className="text-rose-500" />
                                                    {viewCount > 0
                                                        ? `${viewCount.toLocaleString('vi-VN')} lượt xem`
                                                        : `★ ${Number(movie.rating || 5).toFixed(1)}`}
                                                </p>
                                            </div>
                                        </a>
                                    </Link>
                                )
                            })
                        )}
                    </div>
                </div>

                {/* Column 3: Thể Loại Hot */}
                <div className="p-5 rounded-2xl bg-[var(--bg-surface)] border border-[var(--border-subtle)] space-y-4 hover:border-white/15 transition-all">
                    <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                        <div className="flex items-center gap-2">
                            <span className="w-7 h-7 rounded-lg bg-indigo-500/15 text-indigo-400 flex items-center justify-center">
                                <SparklesIcon size={15} />
                            </span>
                            <h3 className="text-sm font-bold text-white tracking-tight">Thể Loại Hot</h3>
                        </div>
                        <span className="text-[11px] text-white/40 font-medium">Xu hướng</span>
                    </div>

                    <div className="space-y-2.5">
                        {trendingGenres.length === 0 ? (
                            <div className="p-4 rounded-xl bg-white/[0.03] border border-white/[0.06] text-center text-xs text-white/50">
                                Chưa có dữ liệu thể loại nổi bật.
                            </div>
                        ) : (
                            trendingGenres.map((genre, idx) => (
                                <Link key={idx} href={`/loc-phim?genre=${encodeURIComponent(genre.query)}`}>
                                    <a className="group flex items-center justify-between p-2.5 rounded-xl bg-white/[0.03] hover:bg-white/[0.08] border border-white/[0.06] transition-all">
                                        <div>
                                            <p className="text-xs font-semibold text-white/90 group-hover:text-[var(--accent)] transition-colors">
                                                {genre.name}
                                            </p>
                                            <p className="text-[11px] text-white/40 mt-0.5">{genre.count}</p>
                                        </div>
                                        <div className="flex items-center gap-1.5">
                                            {genre.hot && (
                                                <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-red-500/20 text-red-400 border border-red-500/30">
                                                    HOT
                                                </span>
                                            )}
                                            <ChevronRightIcon size={13} className="text-white/30 group-hover:text-white group-hover:translate-x-0.5 transition-all" />
                                        </div>
                                    </a>
                                </Link>
                            ))
                        )}
                    </div>
                </div>

                {/* Column 4: Đánh Giá Mới */}
                <div className="p-5 rounded-2xl bg-[var(--bg-surface)] border border-[var(--border-subtle)] space-y-4 hover:border-white/15 transition-all">
                    <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                        <div className="flex items-center gap-2">
                            <span className="w-7 h-7 rounded-lg bg-emerald-500/15 text-emerald-400 flex items-center justify-center">
                                <StarIcon size={15} className="fill-emerald-400 text-emerald-400" />
                            </span>
                            <h3 className="text-sm font-bold text-white tracking-tight">Bình Luận Mới</h3>
                        </div>
                        <span className="text-[11px] text-white/40 font-medium">Trực tiếp</span>
                    </div>

                    <div className="space-y-2.5">
                        {reviews.length === 0 ? (
                            <div className="p-4 rounded-xl bg-white/[0.03] border border-white/[0.06] text-center text-xs text-white/50">
                                Hãy là người đầu tiên gửi bình luận và đánh giá cho các bộ phim mới nhất!
                            </div>
                        ) : (
                            reviews.slice(0, 3).map((rev, idx) => (
                                <div key={rev.id || idx} className="p-2.5 rounded-xl bg-white/[0.03] border border-white/[0.06] space-y-1">
                                    <div className="flex items-center justify-between">
                                        <span className="text-xs font-semibold text-white/90 truncate max-w-[130px]">
                                            {rev.userName}
                                        </span>
                                        <span className="flex items-center gap-0.5 text-amber-400 text-[11px] font-bold">
                                            <StarIcon size={10} className="fill-amber-400" />
                                            {rev.rating}
                                        </span>
                                    </div>
                                    <p className="text-[11px] text-white/60 line-clamp-2 leading-tight">
                                        {rev.content}
                                    </p>
                                </div>
                            ))
                        )}
                    </div>
                </div>
            </div>
        </section>
    )
}
