import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
    Dices,
    Film,
    Flame,
    Loader2,
    RefreshCw,
    Search,
    Sparkles,
    X,
} from 'lucide-react'
import { baseUrl, FALLBACK_POSTER, imageUrl } from 'utils'
import { DEFAULT_TAXONOMY, getTaxonomy, TaxonomyItem } from 'utils/taxonomyCache'

export interface SelectedRoomMovie {
    movie_id: string
    movie_slug: string
    movie_title: string
    movie_poster?: string
}

export interface RoomMoviePickerProps {
    variant?: 'inline' | 'modal'
    open?: boolean
    canPick: boolean
    currentMovieSlug?: string
    onSelectMovie: (movie: SelectedRoomMovie) => void
    onClose?: () => void
}

interface PickerMovieCard {
    _id: string
    slug: string
    name: string
    origin_name?: string
    poster_url?: string
    thumb_url?: string
    year?: number | string
    quality_status?: string
    episode_current?: string
}

type QuickTab = 'trending' | 'latest' | 'random'

const TYPE_PILLS: Array<{ key: string; label: string }> = [
    { key: '', label: 'Tất cả' },
    { key: 'series', label: 'Phim bộ' },
    { key: 'single', label: 'Phim lẻ' },
    { key: 'hoathinh', label: 'Hoạt hình' },
    { key: 'tvshows', label: 'TV Shows' },
]

const RoomMoviePicker: React.FC<RoomMoviePickerProps> = ({
    variant = 'inline',
    open = true,
    canPick,
    currentMovieSlug,
    onSelectMovie,
    onClose,
}) => {
    const [query, setQuery] = useState('')
    const [debouncedQuery, setDebouncedQuery] = useState('')
    const [quickTab, setQuickTab] = useState<QuickTab>('trending')
    const [selectedType, setSelectedType] = useState('')
    const [selectedGenre, setSelectedGenre] = useState('')
    const [genres, setGenres] = useState<TaxonomyItem[]>(DEFAULT_TAXONOMY.genres)
    const [page, setPage] = useState(1)
    const [totalPages, setTotalPages] = useState(1)

    const [movies, setMovies] = useState<PickerMovieCard[]>([])
    const [suggestions, setSuggestions] = useState<PickerMovieCard[]>([])
    const [randomPick, setRandomPick] = useState<PickerMovieCard | null>(null)
    const [loading, setLoading] = useState(false)
    const [randomLoading, setRandomLoading] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [reloadNonce, setReloadNonce] = useState(0)

    const gridRef = useRef<HTMLDivElement | null>(null)
    const searchInputRef = useRef<HTMLInputElement | null>(null)

    const isVisible = variant === 'inline' || open

    // Load taxonomy genres from cache
    useEffect(() => {
        if (!isVisible) return
        let mounted = true
        getTaxonomy().then((tax) => {
            if (mounted && Array.isArray(tax?.genres) && tax.genres.length > 0) {
                setGenres(tax.genres)
            }
        })
        return () => {
            mounted = false
        }
    }, [isVisible])

    // Focus search input when modal opens on desktop
    useEffect(() => {
        if (variant === 'modal' && open) {
            const t = setTimeout(() => {
                searchInputRef.current?.focus()
            }, 60)
            return () => clearTimeout(t)
        }
    }, [variant, open])

    // Escape closes modal
    useEffect(() => {
        if (variant !== 'modal' || !open || !onClose) return
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                onClose()
            }
        }
        window.addEventListener('keydown', onKey)
        return () => window.removeEventListener('keydown', onKey)
    }, [variant, open, onClose])

    // 300ms debounced search
    useEffect(() => {
        const timer = setTimeout(() => {
            setDebouncedQuery(query.trim())
            setPage(1)
        }, 300)
        return () => clearTimeout(timer)
    }, [query])

    // Instant search suggestions
    useEffect(() => {
        if (!isVisible) return
        if (!debouncedQuery) {
            setSuggestions([])
            return
        }
        const controller = new AbortController()
        fetch(`${baseUrl}/api/movies/search-suggest/?q=${encodeURIComponent(debouncedQuery)}`, {
            signal: controller.signal,
        })
            .then((r) => (r.ok ? r.json() : []))
            .then((data) => {
                if (Array.isArray(data)) {
                    setSuggestions(data.slice(0, 6))
                } else {
                    setSuggestions([])
                }
            })
            .catch(() => {})
        return () => controller.abort()
    }, [debouncedQuery, isVisible])

    const fetchRandomMovie = useCallback(async () => {
        setRandomLoading(true)
        setError(null)
        try {
            const res = await fetch(`${baseUrl}/api/movies/random/`, { cache: 'no-store' })
            if (!res.ok) throw new Error('Không thể tải phim ngẫu nhiên.')
            const data = await res.json()
            if (data && (data._id || data.slug)) {
                setRandomPick(data)
            }
        } catch (err: any) {
            setError(err?.message || 'Không thể tải phim ngẫu nhiên.')
        } finally {
            setRandomLoading(false)
        }
    }, [])

    // Fetch filtered movie list
    useEffect(() => {
        if (!isVisible) return
        if (quickTab === 'random' && !debouncedQuery && !selectedGenre && !selectedType) {
            if (!randomPick) {
                fetchRandomMovie()
            }
            return
        }

        const controller = new AbortController()
        setLoading(true)
        setError(null)

        const params = new URLSearchParams()
        if (debouncedQuery) params.set('q', debouncedQuery)
        if (selectedGenre) params.set('genre', selectedGenre)
        if (selectedType) params.set('type', selectedType)
        params.set('sort', quickTab === 'latest' ? 'latest' : 'views')
        params.set('page', String(page))
        params.set('limit', '24')

        fetch(`${baseUrl}/api/movies/filter/?${params.toString()}`, {
            signal: controller.signal,
        })
            .then(async (r) => {
                if (!r.ok) throw new Error(`Lỗi máy chủ (${r.status})`)
                return r.json()
            })
            .then((data) => {
                const list = Array.isArray(data?.movies) ? data.movies : []
                setMovies(list)
                setTotalPages(Math.max(1, Number(data?.pages || 1)))
            })
            .catch((err: any) => {
                if (err?.name === 'AbortError') return
                setError('Không thể tải danh sách phim. Vui lòng thử lại.')
                setMovies([])
            })
            .finally(() => {
                setLoading(false)
            })

        return () => controller.abort()
    }, [
        isVisible,
        quickTab,
        debouncedQuery,
        selectedGenre,
        selectedType,
        page,
        reloadNonce,
        randomPick,
        fetchRandomMovie,
    ])

    const handlePick = useCallback(
        (m: PickerMovieCard) => {
            if (!canPick) return
            onSelectMovie({
                movie_id: String(m._id || ''),
                movie_slug: String(m.slug || m._id || ''),
                movie_title: String(m.name || ''),
                movie_poster: m.poster_url || m.thumb_url || '',
            })
            if (variant === 'modal') {
                onClose?.()
            }
        },
        [canPick, onSelectMovie, variant, onClose]
    )

    // Smart TV D-pad Arrow navigation inside the card grid
    const handleGridKeyDown = useCallback((e: React.KeyboardEvent<HTMLDivElement>) => {
        if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return
        const container = gridRef.current
        if (!container) return
        const cards = Array.from(
            container.querySelectorAll<HTMLButtonElement>('button[data-picker-card]')
        )
        if (cards.length === 0) return

        const activeEl = document.activeElement as HTMLButtonElement | null
        const curIdx = activeEl ? cards.indexOf(activeEl) : -1
        if (curIdx < 0) return

        e.preventDefault()
        // Estimate columns per row dynamically by offsetTop
        const firstTop = cards[0].offsetTop
        let cols = 0
        for (let i = 0; i < cards.length; i++) {
            if (cards[i].offsetTop === firstTop) cols++
            else break
        }
        cols = Math.max(1, cols)

        let nextIdx = curIdx
        if (e.key === 'ArrowRight') nextIdx = Math.min(cards.length - 1, curIdx + 1)
        else if (e.key === 'ArrowLeft') nextIdx = Math.max(0, curIdx - 1)
        else if (e.key === 'ArrowDown') nextIdx = Math.min(cards.length - 1, curIdx + cols)
        else if (e.key === 'ArrowUp') nextIdx = Math.max(0, curIdx - cols)

        cards[nextIdx]?.focus()
    }, [])

    const topGenres = useMemo(() => genres.slice(0, 18), [genres])

    if (!isVisible) return null

    const bodyContent = (
        <div
            className={`flex flex-col ${
                variant === 'modal'
                    ? 'max-h-[85vh] overflow-hidden'
                    : 'w-full h-full min-h-[340px]'
            }`}
        >
            {/* Header */}
            <div className="flex items-center justify-between gap-2 pb-3 border-b border-white/10 shrink-0">
                <div className="flex items-center gap-2 min-w-0">
                    <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-[#ff5e1a] to-[#ff9a3c] flex items-center justify-center shrink-0">
                        <Film className="w-4 h-4 text-white" />
                    </div>
                    <div className="min-w-0">
                        <h3 className="text-sm sm:text-base font-bold text-white truncate">
                            Chọn phim để chiếu cùng nhau
                        </h3>
                        <p className="text-[11px] text-gray-400 truncate">
                            Tìm kiếm, lọc thể loại hoặc chọn phim thịnh hành ngay trong phòng
                        </p>
                    </div>
                </div>
                {variant === 'modal' && onClose && (
                    <button
                        type="button"
                        onClick={onClose}
                        aria-label="Đóng"
                        className="min-h-[40px] min-w-[40px] rounded-xl bg-white/[0.06] hover:bg-white/15 text-gray-300 hover:text-white flex items-center justify-center transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                    >
                        <X className="w-4 h-4" />
                    </button>
                )}
            </div>

            {/* Search + Recommendation Tabs */}
            <div className="pt-3 space-y-2.5 shrink-0">
                <div className="flex flex-col sm:flex-row gap-2">
                    <div className="relative flex-1">
                        <Search className="w-4 h-4 text-gray-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                        <input
                            ref={searchInputRef}
                            type="text"
                            value={query}
                            onChange={(e) => setQuery(e.target.value)}
                            placeholder="Tìm tên phim, anime, diễn viên..."
                            className="w-full min-h-[40px] rounded-xl bg-white/[0.07] border border-white/15 pl-9 pr-9 py-2 text-xs sm:text-sm text-white placeholder:text-gray-400 focus:outline-none focus:border-[#ff9a3c] focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                        />
                        {query && (
                            <button
                                type="button"
                                onClick={() => setQuery('')}
                                aria-label="Xóa từ khóa"
                                className="absolute right-2 top-1/2 -translate-y-1/2 p-1.5 rounded-lg text-gray-400 hover:text-white cursor-pointer"
                            >
                                <X className="w-3.5 h-3.5" />
                            </button>
                        )}
                    </div>

                    {/* Quick Recommendation Tabs */}
                    <div className="flex items-center gap-1.5 shrink-0 overflow-x-auto">
                        <button
                            type="button"
                            onClick={() => setQuickTab('trending')}
                            className={`inline-flex items-center gap-1.5 min-h-[40px] px-3 py-1.5 rounded-xl text-xs font-bold transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                quickTab === 'trending'
                                    ? 'bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white'
                                    : 'bg-white/[0.06] text-gray-300 hover:bg-white/[0.12]'
                            }`}
                        >
                            <Flame className="w-3.5 h-3.5" />
                            <span>Thịnh hành</span>
                        </button>
                        <button
                            type="button"
                            onClick={() => setQuickTab('latest')}
                            className={`inline-flex items-center gap-1.5 min-h-[40px] px-3 py-1.5 rounded-xl text-xs font-bold transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                quickTab === 'latest'
                                    ? 'bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white'
                                    : 'bg-white/[0.06] text-gray-300 hover:bg-white/[0.12]'
                            }`}
                        >
                            <Sparkles className="w-3.5 h-3.5" />
                            <span>Mới cập nhật</span>
                        </button>
                        <button
                            type="button"
                            onClick={() => {
                                setQuickTab('random')
                                fetchRandomMovie()
                            }}
                            className={`inline-flex items-center gap-1.5 min-h-[40px] px-3 py-1.5 rounded-xl text-xs font-bold transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                quickTab === 'random'
                                    ? 'bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white'
                                    : 'bg-white/[0.06] text-gray-300 hover:bg-white/[0.12]'
                            }`}
                        >
                            <Dices className="w-3.5 h-3.5" />
                            <span>Ngẫu nhiên</span>
                        </button>
                    </div>
                </div>

                {/* Instant Search Suggest Chips */}
                {suggestions.length > 0 && (
                    <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
                        <span className="text-[11px] text-gray-400 shrink-0">Gợi ý:</span>
                        {suggestions.map((s) => (
                            <button
                                key={s._id}
                                type="button"
                                disabled={!canPick}
                                onClick={() => handlePick(s)}
                                className="shrink-0 inline-flex items-center gap-1.5 min-h-[34px] px-2.5 py-1 rounded-lg bg-[#ff5e1a]/15 hover:bg-[#ff5e1a]/30 border border-[#ff5e1a]/35 text-xs text-white font-medium transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                            >
                                <span className="truncate max-w-[180px]">{s.name}</span>
                                {s.year && <span className="text-[10px] text-orange-200/80">{s.year}</span>}
                            </button>
                        ))}
                    </div>
                )}

                {/* Type Pills */}
                <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
                    {TYPE_PILLS.map((tp) => {
                        const active = selectedType === tp.key
                        return (
                            <button
                                key={tp.key || 'all-types'}
                                type="button"
                                onClick={() => {
                                    setSelectedType(tp.key)
                                    setPage(1)
                                    if (quickTab === 'random') setQuickTab('trending')
                                }}
                                className={`shrink-0 min-h-[36px] px-3 py-1 rounded-xl text-xs font-semibold transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                    active
                                        ? 'bg-white text-black font-bold'
                                        : 'bg-white/[0.06] text-gray-300 hover:bg-white/[0.12]'
                                }`}
                            >
                                {tp.label}
                            </button>
                        )
                    })}
                </div>

                {/* Genre Chips */}
                <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
                    <button
                        type="button"
                        onClick={() => {
                            setSelectedGenre('')
                            setPage(1)
                            if (quickTab === 'random') setQuickTab('trending')
                        }}
                        className={`shrink-0 min-h-[32px] px-2.5 py-1 rounded-lg text-[11px] font-semibold transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                            !selectedGenre
                                ? 'bg-orange-500/25 border border-[#ff9a3c] text-[#ff9a3c]'
                                : 'bg-white/[0.04] border border-white/10 text-gray-300 hover:text-white'
                        }`}
                    >
                        Mọi thể loại
                    </button>
                    {topGenres.map((g) => {
                        const active = selectedGenre === g.slug
                        return (
                            <button
                                key={g.slug}
                                type="button"
                                onClick={() => {
                                    setSelectedGenre(active ? '' : g.slug)
                                    setPage(1)
                                    if (quickTab === 'random') setQuickTab('trending')
                                }}
                                className={`shrink-0 min-h-[32px] px-2.5 py-1 rounded-lg text-[11px] font-semibold transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                    active
                                        ? 'bg-orange-500/25 border border-[#ff9a3c] text-[#ff9a3c]'
                                        : 'bg-white/[0.04] border border-white/10 text-gray-300 hover:text-white'
                                }`}
                            >
                                {g.label}
                            </button>
                        )
                    })}
                </div>
            </div>

            {/* Body Grid / Random Spotlight */}
            <div className="flex-1 overflow-y-auto pt-3 pr-1 min-h-[220px]">
                {quickTab === 'random' && !debouncedQuery && !selectedGenre && !selectedType ? (
                    <div className="py-4 flex flex-col items-center justify-center">
                        {randomLoading ? (
                            <div className="py-10 flex items-center gap-2 text-xs text-gray-400">
                                <Loader2 className="w-4 h-4 animate-spin text-[#ff9a3c]" />
                                <span>Đang chọn phim ngẫu nhiên...</span>
                            </div>
                        ) : randomPick ? (
                            <div className="w-full max-w-md rounded-2xl bg-white/[0.05] border border-white/10 p-4 flex items-center gap-4">
                                <img
                                    src={imageUrl(randomPick.thumb_url || (randomPick as any).backdrop_url || randomPick.poster_url)}
                                    alt={randomPick.name}
                                    referrerPolicy="no-referrer"
                                    onError={(e: any) => {
                                        e.currentTarget.src = FALLBACK_POSTER
                                    }}
                                    className="w-28 sm:w-36 aspect-[16/9] rounded-xl object-cover object-center shrink-0 bg-black/40"
                                />
                                <div className="min-w-0 flex-1 space-y-2">
                                    <h4 className="text-sm font-bold text-white line-clamp-2">
                                        {randomPick.name}
                                    </h4>
                                    {randomPick.origin_name && (
                                        <p className="text-xs text-gray-400 truncate">
                                            {randomPick.origin_name}
                                        </p>
                                    )}
                                    <div className="flex flex-wrap items-center gap-2 pt-1">
                                        <button
                                            type="button"
                                            disabled={!canPick}
                                            onClick={() => handlePick(randomPick)}
                                            className="min-h-[40px] px-4 py-2 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs hover:brightness-110 transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                                        >
                                            Chiếu phim này
                                        </button>
                                        <button
                                            type="button"
                                            onClick={fetchRandomMovie}
                                            className="min-h-[40px] px-3 py-2 rounded-xl bg-white/[0.08] hover:bg-white/[0.15] text-gray-200 font-semibold text-xs inline-flex items-center gap-1.5 transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                                        >
                                            <Dices className="w-3.5 h-3.5" />
                                            <span>Đổi phim khác</span>
                                        </button>
                                    </div>
                                </div>
                            </div>
                        ) : null}
                    </div>
                ) : loading ? (
                    <div className="py-12 flex items-center justify-center gap-2 text-xs text-gray-400">
                        <Loader2 className="w-4 h-4 animate-spin text-[#ff9a3c]" />
                        <span>Đang tải danh sách phim...</span>
                    </div>
                ) : error ? (
                    <div className="py-10 text-center space-y-3">
                        <p className="text-xs text-rose-400">{error}</p>
                        <button
                            type="button"
                            onClick={() => setReloadNonce((n) => n + 1)}
                            className="min-h-[40px] px-4 py-2 rounded-xl bg-white/10 hover:bg-white/15 text-xs font-semibold text-white inline-flex items-center gap-1.5 cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                        >
                            <RefreshCw className="w-3.5 h-3.5" />
                            <span>Thử lại</span>
                        </button>
                    </div>
                ) : movies.length === 0 ? (
                    <div className="py-10 text-center text-xs text-gray-400">
                        Không tìm thấy phim phù hợp. Thử từ khóa hoặc bộ lọc khác nhé!
                    </div>
                ) : (
                    <>
                        <div
                            ref={gridRef}
                            onKeyDown={handleGridKeyDown}
                            className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-2.5 sm:gap-3"
                        >
                            {movies.map((m) => {
                                const isCurrent =
                                    Boolean(currentMovieSlug) &&
                                    (m.slug === currentMovieSlug || String(m._id) === currentMovieSlug)
                                return (
                                    <button
                                        key={m._id}
                                        type="button"
                                        data-picker-card="true"
                                        disabled={!canPick}
                                        onClick={() => handlePick(m)}
                                        className={`group text-left rounded-xl overflow-hidden bg-white/[0.04] hover:bg-white/[0.1] border transition p-1.5 flex flex-col cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                            isCurrent
                                                ? 'border-[#ff9a3c] ring-1 ring-[#ff9a3c]/50'
                                                : 'border-white/10 hover:border-white/25'
                                        }`}
                                    >
                                        <div className="relative w-full aspect-[16/9] rounded-lg overflow-hidden bg-black/50 mb-1.5">
                                            <img
                                                src={imageUrl(m.thumb_url || (m as any).backdrop_url || m.poster_url)}
                                                alt={m.name}
                                                loading="lazy"
                                                referrerPolicy="no-referrer"
                                                onError={(e: any) => {
                                                    const target = e.currentTarget
                                                    const fallback = m.poster_url ? imageUrl(m.poster_url) : ''
                                                    if (fallback && target.src !== fallback && !target.dataset.triedPoster) {
                                                        target.dataset.triedPoster = '1'
                                                        target.src = fallback
                                                    } else {
                                                        target.onerror = null
                                                        target.src = FALLBACK_POSTER
                                                    }
                                                }}
                                                className="w-full h-full object-cover object-center group-hover:scale-105 transition-transform duration-300"
                                            />
                                            {m.episode_current && (
                                                <span className="absolute top-1.5 left-1.5 px-1.5 py-0.5 rounded bg-black/75 text-[10px] font-bold text-[#ff9a3c]">
                                                    {m.episode_current}
                                                </span>
                                            )}
                                            {isCurrent && (
                                                <span className="absolute bottom-1.5 right-1.5 px-1.5 py-0.5 rounded bg-[#ff5e1a] text-[10px] font-bold text-white">
                                                    Đang chiếu
                                                </span>
                                            )}
                                        </div>
                                        <p className="text-xs font-semibold text-white line-clamp-2 leading-snug">
                                            {m.name}
                                        </p>
                                        {m.year && (
                                            <p className="text-[10px] text-gray-400 mt-auto pt-0.5">
                                                {m.year}
                                            </p>
                                        )}
                                    </button>
                                )
                            })}
                        </div>

                        {totalPages > 1 && (
                            <div className="flex items-center justify-center gap-2 pt-4 pb-1">
                                <button
                                    type="button"
                                    disabled={page <= 1}
                                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                                    className="min-h-[40px] px-3 py-1.5 rounded-xl bg-white/[0.06] hover:bg-white/[0.12] disabled:opacity-40 text-xs font-semibold text-white cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                                >
                                    Trang trước
                                </button>
                                <span className="text-xs text-gray-400 font-mono">
                                    {page} / {totalPages}
                                </span>
                                <button
                                    type="button"
                                    disabled={page >= totalPages}
                                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                                    className="min-h-[40px] px-3 py-1.5 rounded-xl bg-white/[0.06] hover:bg-white/[0.12] disabled:opacity-40 text-xs font-semibold text-white cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                                >
                                    Trang sau
                                </button>
                            </div>
                        )}
                    </>
                )}
            </div>
        </div>
    )

    if (variant === 'modal') {
        return (
            <div
                className="fixed inset-0 z-[100] bg-black/80 backdrop-blur-sm flex items-center justify-center p-3 sm:p-6"
                onClick={onClose}
            >
                <div
                    className="w-full max-w-5xl rounded-2xl bg-[#111521] border border-white/15 shadow-2xl p-4 sm:p-5"
                    onClick={(e) => e.stopPropagation()}
                >
                    {bodyContent}
                </div>
            </div>
        )
    }

    return (
        <div className="w-full bg-[#0d111d] p-3 sm:p-5">
            {bodyContent}
        </div>
    )
}

export default RoomMoviePicker
