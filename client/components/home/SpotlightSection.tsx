import React, { FunctionComponent, useState, useEffect, useMemo } from 'react'
import Link from 'next/link'
import { Movie as IMovie } from 'interfaces'
import { getMovieBackdropAndPoster, FALLBACK_POSTER } from 'utils'
import {
    PlayIcon,
    HeartIcon,
    StarIcon,
    SparklesIcon,
    ChevronLeftIcon,
    ChevronRightIcon,
} from 'components/core/Icons'
import { useMovieHover } from 'components/movie/MovieHoverContext'

interface SpotlightSectionProps {
    movies?: IMovie[]
    title?: string
    subtitle?: string
}

export const SpotlightSection: FunctionComponent<SpotlightSectionProps> = ({
    movies = [],
    title = 'Tiêu Điểm Điện Ảnh',
    subtitle = 'Những siêu phẩm điện ảnh được tinh chọn kỹ lưỡng, chất lượng 4K đỉnh cao',
}) => {
    const { toggleBookmark } = useMovieHover()
    const spotlightList = useMemo(() => {
        if (!movies || movies.length === 0) return []
        return movies.slice(0, 8)
    }, [movies])

    const [activeIndex, setActiveIndex] = useState(0)

    useEffect(() => {
        if (activeIndex >= spotlightList.length && spotlightList.length > 0) {
            setActiveIndex(0)
        }
    }, [spotlightList.length, activeIndex])

    if (spotlightList.length === 0) return null

    const currentMovie = spotlightList[activeIndex] || spotlightList[0]
    const { poster, backdrop } = getMovieBackdropAndPoster(currentMovie)
    const displayBackdrop = backdrop || poster || FALLBACK_POSTER
    const slug = (currentMovie as any).slug || currentMovie._id || ''
    const year = (currentMovie as any).year || (currentMovie as any).release_year || '2025'
    const rating = Number(currentMovie.rating || 9.2).toFixed(1)
    const rawGenres: any = (currentMovie as any).genres
    const genres: string[] = Array.isArray(rawGenres)
        ? rawGenres.slice(0, 3).map((g: any) => (typeof g === 'string' ? g : g?.name || ''))
        : typeof rawGenres === 'string' && rawGenres
        ? rawGenres.split(',').slice(0, 3).map((g: string) => g.trim())
        : []

    const handlePrev = () => {
        setActiveIndex((prev) => (prev > 0 ? prev - 1 : spotlightList.length - 1))
    }

    const handleNext = () => {
        setActiveIndex((prev) => (prev < spotlightList.length - 1 ? prev + 1 : 0))
    }

    return (
        <section className="w-full my-10 sm:my-14 relative overflow-hidden rounded-3xl bg-[var(--bg-surface)] border border-[var(--border-subtle)] shadow-2xl">
            {/* Ambient Lighting Glow */}
            <div
                aria-hidden="true"
                className="absolute top-0 right-1/4 w-[450px] h-[450px] rounded-full bg-[var(--accent)]/[0.08] blur-[130px] pointer-events-none"
            />

            {/* Section Header */}
            <div className="flex items-center justify-between px-6 sm:px-10 pt-8 pb-4">
                <div className="flex items-center gap-3">
                    <span className="w-10 h-10 rounded-xl bg-[var(--accent)]/15 border border-[var(--accent)]/30 flex items-center justify-center text-[var(--accent)] shadow-md">
                        <SparklesIcon size={20} />
                    </span>
                    <div>
                        <h2 className="text-xl sm:text-2xl font-bold text-white tracking-tight flex items-center gap-2">
                            {title}
                        </h2>
                        <p className="text-xs sm:text-sm text-white/55 mt-0.5 line-clamp-1">
                            {subtitle}
                        </p>
                    </div>
                </div>

                {/* Arrow Controls */}
                <div className="hidden sm:flex items-center gap-2">
                    <button
                        type="button"
                        onClick={handlePrev}
                        aria-label="Tiêu điểm trước"
                        className="w-9 h-9 rounded-full bg-white/[0.06] hover:bg-white/[0.14] border border-white/10 text-white flex items-center justify-center transition-all cursor-pointer"
                    >
                        <ChevronLeftIcon size={16} />
                    </button>
                    <button
                        type="button"
                        onClick={handleNext}
                        aria-label="Tiêu điểm kế tiếp"
                        className="w-9 h-9 rounded-full bg-white/[0.06] hover:bg-white/[0.14] border border-white/10 text-white flex items-center justify-center transition-all cursor-pointer"
                    >
                        <ChevronRightIcon size={16} />
                    </button>
                </div>
            </div>

            {/* Main Spotlight Split Stage (45% Text / 55% Backdrop) */}
            <div className="grid grid-cols-1 lg:grid-cols-12 min-h-[380px] sm:min-h-[440px] relative items-center">
                {/* Left Column: Metadata & CTAs (45% on Desktop) */}
                <div className="lg:col-span-5 px-6 sm:px-10 py-6 sm:py-8 z-10 flex flex-col justify-center">
                    <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-[var(--accent)]/15 border border-[var(--accent)]/30 text-[var(--accent)] text-xs font-semibold uppercase tracking-wider mb-3 w-fit">
                        <SparklesIcon size={13} />
                        <span>Tiêu điểm tuần</span>
                    </div>

                    <h3 className="text-2xl sm:text-4xl font-extrabold text-white tracking-tight leading-tight line-clamp-2">
                        {currentMovie.name}
                    </h3>
                    {(currentMovie as any).origin_name && (
                        <p className="text-sm text-white/50 italic mt-1 line-clamp-1">
                            {(currentMovie as any).origin_name}
                        </p>
                    )}

                    {/* Metadata Pills */}
                    <div className="flex flex-wrap items-center gap-2.5 my-4 text-xs font-medium text-white/70">
                        <span className="flex items-center gap-1 text-amber-400 font-bold bg-amber-400/10 px-2 py-0.5 rounded-md border border-amber-400/20">
                            <StarIcon size={12} className="fill-amber-400 text-amber-400" />
                            {rating}
                        </span>
                        <span className="px-2 py-0.5 rounded-md bg-white/[0.08] text-white/90">
                            {year}
                        </span>
                        <span className="px-2 py-0.5 rounded-md bg-[var(--accent)]/20 text-[var(--accent)] font-semibold border border-[var(--accent)]/30">
                            4K ULTRA HD
                        </span>
                        {genres.map((g, i) => (
                            <span key={i} className="px-2 py-0.5 rounded-md bg-white/[0.06] text-white/60">
                                {g}
                            </span>
                        ))}
                    </div>

                    {/* Synopsis */}
                    <p className="text-sm text-white/70 line-clamp-3 leading-relaxed mb-6">
                        {currentMovie.description
                            ? currentMovie.description.replace(/<[^>]+>/g, '')
                            : 'Trải nghiệm siêu phẩm điện ảnh với hình ảnh sắc nét và âm thanh vòm sống động trên MeoPhim.'}
                    </p>

                    {/* Action Buttons */}
                    <div className="flex items-center gap-3">
                        <Link href={`/xem-phim/${encodeURIComponent(String(slug))}`}>
                            <a className="inline-flex items-center justify-center gap-2 px-6 py-3 rounded-xl bg-gradient-to-r from-[var(--accent)] to-[#ff7315] hover:brightness-110 active:scale-[0.98] text-white font-semibold text-sm shadow-[0_8px_24px_-4px_rgba(255,94,26,0.55)] transition-all cursor-pointer">
                                <PlayIcon size={16} />
                                <span>Xem Ngay</span>
                            </a>
                        </Link>

                        <button
                            type="button"
                            onClick={() => toggleBookmark(currentMovie)}
                            className="inline-flex items-center justify-center gap-2 px-4 py-3 rounded-xl bg-white/[0.07] hover:bg-white/[0.14] border border-white/10 text-white font-medium text-sm transition-all cursor-pointer"
                        >
                            <HeartIcon size={16} />
                            <span>Lưu Phim</span>
                        </button>
                    </div>
                </div>

                {/* Right Column: Hero Backdrop with Vignette Blend (55% on Desktop) */}
                <div className="lg:col-span-7 h-full min-h-[300px] lg:min-h-[440px] relative overflow-hidden">
                    <img
                        key={currentMovie._id}
                        src={displayBackdrop}
                        alt={currentMovie.name}
                        loading="lazy"
                        referrerPolicy="no-referrer"
                        onError={(e) => {
                            const target = e.currentTarget
                            if (poster && target.src !== poster && !target.dataset.triedFallback) {
                                target.dataset.triedFallback = '1'
                                target.src = poster
                            } else {
                                target.onerror = null
                                target.src = FALLBACK_POSTER
                            }
                        }}
                        className="w-full h-full object-cover object-center transition-all duration-700 ease-out transform scale-100 animate-fadeIn"
                    />

                    {/* Multi-Directional Gradient Blend to Background Canvas */}
                    <div className="absolute inset-0 bg-gradient-to-t lg:bg-gradient-to-r from-[var(--bg-surface)] via-[var(--bg-surface)]/60 to-transparent pointer-events-none" />
                    <div className="absolute inset-0 bg-gradient-to-t from-[var(--bg-surface)] via-transparent to-transparent pointer-events-none" />
                </div>
            </div>

            {/* Bottom Interactive Thumbnail Selector Strip */}
            <div className="px-6 sm:px-10 py-4 bg-black/25 border-t border-[var(--border-subtle)] flex items-center gap-3 overflow-x-auto no-scrollbar">
                <span className="text-xs font-semibold text-white/50 uppercase tracking-wider shrink-0 mr-2">
                    Danh Sách:
                </span>
                {spotlightList.map((movie, idx) => {
                    const isSelected = idx === activeIndex
                    const { poster: itemPoster, backdrop: itemBackdrop } = getMovieBackdropAndPoster(movie)
                    const thumb = itemBackdrop || itemPoster || FALLBACK_POSTER

                    return (
                        <button
                            key={movie._id || idx}
                            type="button"
                            onClick={() => setActiveIndex(idx)}
                            className={`group relative shrink-0 w-28 sm:w-36 h-16 rounded-xl overflow-hidden transition-all duration-300 border cursor-pointer ${
                                isSelected
                                    ? 'ring-2 ring-[var(--accent)] border-[var(--accent)] scale-[1.03] shadow-lg shadow-[var(--accent)]/20'
                                    : 'border-white/10 opacity-60 hover:opacity-100 hover:scale-[1.01]'
                            }`}
                        >
                            <img
                                src={thumb}
                                alt={movie.name}
                                loading="lazy"
                                referrerPolicy="no-referrer"
                                onError={(e) => {
                                    const target = e.currentTarget
                                    if (
                                        itemPoster &&
                                        target.src !== itemPoster &&
                                        !target.dataset.triedFallback
                                    ) {
                                        target.dataset.triedFallback = '1'
                                        target.src = itemPoster
                                    } else {
                                        target.onerror = null
                                        target.src = FALLBACK_POSTER
                                    }
                                }}
                                className="w-full h-full object-cover"
                            />
                            <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/20 to-transparent flex items-end p-1.5">
                                <p className="text-[11px] font-medium text-white line-clamp-1 text-left">
                                    {movie.name}
                                </p>
                            </div>
                        </button>
                    )
                })}
            </div>
        </section>
    )
}
