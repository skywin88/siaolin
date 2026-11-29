import React, { FunctionComponent, useCallback, useEffect, useMemo, useState } from 'react'
import { useSelector } from 'react-redux'
import Link from 'next/link'
import {
    FaBookmark,
    FaExclamationTriangle,
    FaList,
    FaPlay,
    FaPlus,
    FaRedo,
    FaSignInAlt,
    FaStar,
    FaThLarge,
    FaTrash,
} from 'react-icons/fa'
import { ReduxState } from 'store'
import { Meta, PortalSelect, SelectOption } from 'components/shared'
import { baseUrl, FALLBACK_POSTER, imageUrl } from 'utils'

type WatchStatus = 'completed' | 'watching' | 'unwatched'
type FilterMode = 'all' | WatchStatus
type SortMode = 'recent' | 'rating' | 'year'
type ViewMode = 'grid' | 'list'

const TU_PHIM_SORT_OPTIONS: SelectOption[] = [
    { value: 'recent', label: 'Ngày Thêm' },
    { value: 'rating', label: 'Đánh Giá' },
    { value: 'year', label: 'Năm Phát Hành' },
]

interface WatchlistItem {
    movie_id: string
    movie_slug: string
    name: string
    origin_name: string
    poster_url: string
    thumb_url?: string
    isMovie: boolean
    year: number
    rating: number
    progressPercent: number
    episode_number: number
    current_time: number
    duration: number
    status: WatchStatus
    isBookmarked: boolean
    historyIds: string[]
    timestamp: number
}

const parseTimestamp = (raw?: string | number | null): number => {
    if (!raw) return 0
    const parsed = new Date(raw).getTime()
    return Number.isNaN(parsed) ? 0 : parsed
}

const TuPhimPage: FunctionComponent = () => {
    const userLogin = useSelector((state: ReduxState) => state.userLogin)
    const reduxUserInfo = userLogin?.userInfo

    const [mounted, setMounted] = useState(false)
    const [token, setToken] = useState<string | null>(null)
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState<string | null>(null)
    const [items, setItems] = useState<WatchlistItem[]>([])

    const [filterMode, setFilterMode] = useState<FilterMode>('all')
    const [sortMode, setSortMode] = useState<SortMode>('recent')
    const [viewMode, setViewMode] = useState<ViewMode>('grid')
    const [removingIds, setRemovingIds] = useState<Record<string, boolean>>({})

    useEffect(() => {
        setMounted(true)
        if (reduxUserInfo?.token) {
            setToken(reduxUserInfo.token)
            return
        }
        if (typeof window !== 'undefined') {
            try {
                const raw = localStorage.getItem('userInfo')
                if (raw) {
                    const parsed = JSON.parse(raw)
                    if (parsed?.token) {
                        setToken(parsed.token)
                        return
                    }
                }
            } catch (e) {
                // ignore storage parse issues
            }
        }
        setToken(null)
    }, [reduxUserInfo])

    const fetchWatchlist = useCallback(async () => {
        if (!token) {
            setLoading(false)
            return
        }
        setLoading(true)
        setError(null)
        try {
            const res = await fetch(`${baseUrl}/api/users/dashboard/`, {
                headers: {
                    Authorization: `Bearer ${token}`,
                },
            })
            if (!res.ok) {
                throw new Error('Không thể tải dữ liệu Tủ Phim. Vui lòng thử lại.')
            }
            const data = await res.json()
            const rawBookmarks: any[] = Array.isArray(data?.bookmarks) ? data.bookmarks : []
            const rawHistory: any[] = Array.isArray(data?.history) ? data.history : []

            const mergedMap = new Map<string, WatchlistItem>()

            // 1. Index bookmarks first
            rawBookmarks.forEach((b) => {
                const movieId = String(b.movie_id || b._id || '').trim()
                if (!movieId) return
                const parsedRating = parseFloat(String(b.rating ?? '5.0'))
                const parsedYear = parseInt(String(b.year ?? '2026'), 10)
                mergedMap.set(movieId, {
                    movie_id: movieId,
                    movie_slug: String(b.movie_slug || movieId),
                    name: String(b.name || 'Phim Đã Lưu'),
                    origin_name: String(b.origin_name || ''),
                    poster_url: String(b.poster_url || ''),
                    thumb_url: String(b.thumb_url || b.backdrop_url || ''),
                    isMovie: Boolean(b.isMovie),
                    year: Number.isNaN(parsedYear) ? 2026 : parsedYear,
                    rating: Number.isNaN(parsedRating) ? 5.0 : parsedRating,
                    progressPercent: 0,
                    episode_number: 1,
                    current_time: 0,
                    duration: 0,
                    status: 'unwatched',
                    isBookmarked: true,
                    historyIds: [],
                    timestamp: parseTimestamp(b.createdAt),
                })
            })

            // 2. Merge watch history by movie_id
            rawHistory.forEach((h) => {
                const movieId = String(h.movie_id || '').trim()
                if (!movieId) return

                const historyId = String(h._id || '').trim()
                const curTime = Math.max(0, Number(h.current_time) || 0)
                const dur = Math.max(0, Number(h.duration) || 0)
                const epNum = Math.max(1, Number(h.episode_number) || 1)
                const histTime = parseTimestamp(h.updatedAt)

                let rawPct = 0
                if (dur > 0) {
                    rawPct = Math.min(100, Math.max(0, Math.round((curTime / dur) * 100)))
                } else if (curTime > 0) {
                    rawPct = 20
                }

                let status: WatchStatus = 'unwatched'
                let progressPercent = rawPct
                if (rawPct >= 90) {
                    status = 'completed'
                    progressPercent = 100
                } else if (rawPct > 0 || curTime > 0) {
                    status = 'watching'
                    progressPercent = Math.max(1, rawPct)
                }

                const existing = mergedMap.get(movieId)
                if (existing) {
                    if (historyId && !existing.historyIds.includes(historyId)) {
                        existing.historyIds.push(historyId)
                    }
                    // Keep the most recent episode progress
                    if (existing.historyIds.length === 1 || histTime > existing.timestamp) {
                        existing.progressPercent = progressPercent
                        existing.episode_number = epNum
                        existing.current_time = curTime
                        existing.duration = dur
                        existing.status = status
                        existing.timestamp = Math.max(existing.timestamp, histTime)
                        if (!existing.poster_url && h.poster_url) {
                            existing.poster_url = String(h.poster_url)
                        }
                        if (!existing.thumb_url && (h.thumb_url || h.backdrop_url)) {
                            existing.thumb_url = String(h.thumb_url || h.backdrop_url)
                        }
                    }
                } else {
                    mergedMap.set(movieId, {
                        movie_id: movieId,
                        movie_slug: String(h.movie_slug || movieId),
                        name: String(h.movie_name || h.name || 'Phim Đang Xem'),
                        origin_name: String(h.origin_name || ''),
                        poster_url: String(h.poster_url || ''),
                        thumb_url: String(h.thumb_url || h.backdrop_url || ''),
                        isMovie: Boolean(h.isMovie),
                        year: parseInt(String(h.year ?? '2026'), 10) || 2026,
                        rating: parseFloat(String(h.rating ?? '5.0')) || 5.0,
                        progressPercent,
                        episode_number: epNum,
                        current_time: curTime,
                        duration: dur,
                        status,
                        isBookmarked: false,
                        historyIds: historyId ? [historyId] : [],
                        timestamp: histTime,
                    })
                }
            })

            setItems(Array.from(mergedMap.values()))
        } catch (err: any) {
            setError(err?.message || 'Đã xảy ra lỗi khi tải Tủ Phim.')
        } finally {
            setLoading(false)
        }
    }, [token])

    useEffect(() => {
        if (!mounted) return
        if (!token) {
            setLoading(false)
            return
        }
        fetchWatchlist()
    }, [mounted, token, fetchWatchlist])

    const handleRemoveItem = async (item: WatchlistItem) => {
        if (!token || removingIds[item.movie_id]) return

        const previousItems = items
        setRemovingIds((prev) => ({ ...prev, [item.movie_id]: true }))
        setItems((prev) => prev.filter((x) => x.movie_id !== item.movie_id))

        try {
            const requests: Promise<Response>[] = []
            const encodedMovieId = encodeURIComponent(item.movie_id)

            if (item.isBookmarked) {
                requests.push(
                    fetch(`${baseUrl}/api/users/bookmarks/${encodedMovieId}/`, {
                        method: 'POST',
                        headers: {
                            Authorization: `Bearer ${token}`,
                        },
                    }).then((res) => {
                        if (res.status === 405) {
                            return fetch(`${baseUrl}/api/users/bookmarks/${encodedMovieId}/`, {
                                method: 'DELETE',
                                headers: {
                                    Authorization: `Bearer ${token}`,
                                },
                            })
                        }
                        return res
                    })
                )
            }

            if (item.historyIds.length > 0) {
                item.historyIds.forEach((hid) => {
                    requests.push(
                        fetch(`${baseUrl}/api/users/history/${encodeURIComponent(hid)}/delete/`, {
                            method: 'DELETE',
                            headers: {
                                Authorization: `Bearer ${token}`,
                            },
                        })
                    )
                })
            }

            const responses = await Promise.all(requests)
            if (responses.some((r) => !r.ok)) {
                throw new Error('Failed to remove item')
            }
        } catch (err) {
            setItems(previousItems)
        } finally {
            setRemovingIds((prev) => {
                const next = { ...prev }
                delete next[item.movie_id]
                return next
            })
        }
    }

    const filteredItems = useMemo(() => {
        const filtered = items.filter((item) => {
            if (filterMode === 'all') return true
            return item.status === filterMode
        })

        return [...filtered].sort((a, b) => {
            if (sortMode === 'rating') {
                return b.rating - a.rating
            }
            if (sortMode === 'year') {
                return b.year - a.year
            }
            return b.timestamp - a.timestamp
        })
    }, [items, filterMode, sortMode])

    const buildTargetUrl = (item: WatchlistItem): string => {
        const slugOrId = encodeURIComponent(String(item.movie_slug || item.movie_id || ''))
        if (item.status === 'watching' && item.current_time > 0) {
            return `/xem-phim/${slugOrId}?ep=${item.episode_number || 1}&t=${Math.floor(item.current_time)}`
        }
        return `/phim/${slugOrId}`
    }

    return (
        <div className="min-h-screen bg-[#0B0B0F] py-8 md:py-12 px-2 sm:px-4 space-y-8">
            <Meta
                title="Tủ Phim Của Tôi - MeoPhim"
                description="Tiếp tục xem các tập đang dở hoặc khám phá danh sách phim yêu thích đã lưu tại MeoPhim."
            />

            {/* Header Section (FPT Play Signature Gradient & Lucian Labs) */}
            <div className="flex flex-col md:flex-row md:items-end justify-between gap-6 border-b border-white/[0.08] pb-8">
                <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-3">
                        <h1 className="font-extrabold text-2xl md:text-3xl tracking-tight bg-gradient-to-r from-[#FF5500] via-[#FF3300] to-[#E50914] bg-clip-text text-transparent">
                            Tủ Phim Của Tôi
                        </h1>
                        <span className="bg-[#FF5500]/15 text-[#FF5500] border border-[#FF5500]/30 rounded-lg px-2.5 py-0.5 text-xs font-bold">
                            {filteredItems.length} PHIM
                        </span>
                    </div>
                    <p className="text-[#A3A3A8] text-sm font-normal">
                        Tiếp tục xem các tập đang dở hoặc khám phá danh sách yêu thích đã lưu.
                    </p>
                </div>

                {/* View Mode Toggle (Grid / List) */}
                <div className="flex flex-wrap items-center gap-3 self-start md:self-end">
                    <div className="flex items-center gap-1.5 bg-[#13131A] border border-white/[0.08] p-1.5 rounded-xl">
                        <button
                            type="button"
                            onClick={() => setViewMode('grid')}
                            aria-label="Chế độ lưới"
                            className={`p-2 rounded-lg transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] active:scale-95 ${
                                viewMode === 'grid'
                                    ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-md shadow-[#FF5500]/30'
                                    : 'text-[#A3A3A8] hover:text-white hover:bg-[#1E1E2A]'
                            }`}
                        >
                            <FaThLarge className="w-3.5 h-3.5" />
                        </button>
                        <button
                            type="button"
                            onClick={() => setViewMode('list')}
                            aria-label="Chế độ danh sách"
                            className={`p-2 rounded-lg transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] active:scale-95 ${
                                viewMode === 'list'
                                    ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-md shadow-[#FF5500]/30'
                                    : 'text-[#A3A3A8] hover:text-white hover:bg-[#1E1E2A]'
                            }`}
                        >
                            <FaList className="w-3.5 h-3.5" />
                        </button>
                    </div>
                </div>
            </div>

            {/* Filters & Sorting Controls */}
            <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-center gap-2 overflow-x-auto pb-2 sm:pb-0 no-scrollbar">
                    <button
                        type="button"
                        onClick={() => setFilterMode('all')}
                        className={`px-4 py-2 text-xs font-semibold whitespace-nowrap rounded-xl active:scale-95 transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                            filterMode === 'all'
                                ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-lg shadow-[#FF5500]/30'
                                : 'bg-[#13131A] hover:bg-[#1E1E2A] text-[#A3A3A8] hover:text-white border border-white/[0.08]'
                        }`}
                    >
                        Tất cả
                    </button>
                    <button
                        type="button"
                        onClick={() => setFilterMode('watching')}
                        className={`px-4 py-2 text-xs font-semibold whitespace-nowrap rounded-xl active:scale-95 transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                            filterMode === 'watching'
                                ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-lg shadow-[#FF5500]/30'
                                : 'bg-[#13131A] hover:bg-[#1E1E2A] text-[#A3A3A8] hover:text-white border border-white/[0.08]'
                        }`}
                    >
                        Đang xem dở
                    </button>
                    <button
                        type="button"
                        onClick={() => setFilterMode('completed')}
                        className={`px-4 py-2 text-xs font-semibold whitespace-nowrap rounded-xl active:scale-95 transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                            filterMode === 'completed'
                                ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-lg shadow-[#FF5500]/30'
                                : 'bg-[#13131A] hover:bg-[#1E1E2A] text-[#A3A3A8] hover:text-white border border-white/[0.08]'
                        }`}
                    >
                        Đã xem xong
                    </button>
                    <button
                        type="button"
                        onClick={() => setFilterMode('unwatched')}
                        className={`px-4 py-2 text-xs font-semibold whitespace-nowrap rounded-xl active:scale-95 transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                            filterMode === 'unwatched'
                                ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-lg shadow-[#FF5500]/30'
                                : 'bg-[#13131A] hover:bg-[#1E1E2A] text-[#A3A3A8] hover:text-white border border-white/[0.08]'
                        }`}
                    >
                        Chưa xem
                    </button>
                </div>

                <div className="flex items-center gap-2.5">
                    <span className="text-xs font-medium text-[#A3A3A8]">Xếp theo:</span>
                    <PortalSelect
                        value={sortMode}
                        options={TU_PHIM_SORT_OPTIONS}
                        onChange={(val) => setSortMode(val as SortMode)}
                        className="w-40"
                        buttonClassName="!h-9 !rounded-xl !bg-[#13131A] hover:!bg-[#1E1E2A] !border-white/[0.08]"
                        ariaLabel="Sắp xếp phim trong tủ"
                    />
                </div>
            </div>

            {/* State 1: Loading Skeleton */}
            {(!mounted || loading) && (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4 md:gap-6">
                    {Array.from({ length: 8 }).map((_, idx) => (
                        <div
                            key={idx}
                            className="bg-[#13131A] border border-white/[0.06] p-3.5 rounded-2xl overflow-hidden animate-pulse"
                        >
                            <div className="flex gap-4 h-full">
                                <div className="w-36 sm:w-44 shrink-0 aspect-[16/9] rounded-xl bg-white/[0.06]" />
                                <div className="flex flex-col justify-between flex-grow py-1 space-y-3">
                                    <div className="space-y-2">
                                        <div className="h-4 w-4/5 bg-white/[0.06] rounded" />
                                        <div className="h-3 w-1/2 bg-white/[0.06] rounded" />
                                        <div className="h-3 w-1/3 bg-white/[0.06] rounded" />
                                    </div>
                                    <div className="space-y-2.5 pt-2">
                                        <div className="h-1.5 w-full bg-white/[0.06] rounded-full" />
                                        <div className="flex items-center gap-2">
                                            <div className="h-8 flex-1 bg-white/[0.06] rounded-xl" />
                                            <div className="h-8 w-8 bg-white/[0.06] rounded-xl" />
                                        </div>
                                    </div>
                                </div>
                            </div>
                        </div>
                    ))}
                </div>
            )}

            {/* State 2: Guest / Not Logged In */}
            {mounted && !loading && !token && (
                <div className="py-12 flex flex-col items-center justify-center">
                    <div className="bg-[#13131A] border border-white/[0.08] p-8 md:p-10 rounded-2xl text-center max-w-md space-y-6">
                        <div className="w-16 h-16 bg-[#FF5500]/15 rounded-full flex items-center justify-center mx-auto text-[#FF5500] border border-[#FF5500]/30">
                            <FaBookmark className="w-7 h-7" />
                        </div>
                        <div className="space-y-2">
                            <h3 className="text-xl font-bold text-white">
                                Đăng Nhập Để Mở Tủ Phim
                            </h3>
                            <p className="text-[#A3A3A8] text-xs leading-relaxed">
                                Lưu lại danh sách phim yêu thích và đồng bộ tiến trình xem phim tự động trên mọi thiết bị của bạn.
                            </p>
                        </div>
                        <div className="flex flex-col sm:flex-row items-center justify-center gap-3">
                            <Link href="/login?redirect=/tu-phim">
                                <a className="relative overflow-hidden group w-full sm:w-auto inline-flex items-center justify-center gap-2 bg-gradient-to-r from-[#FF5500] via-[#FF3300] to-[#E50914] text-white px-6 py-3 rounded-xl font-bold text-xs uppercase tracking-wider shadow-lg shadow-[#FF5500]/30 active:scale-95 transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]">
                                    <span className="absolute inset-0 -translate-x-full group-hover:translate-x-full transition-transform duration-700 ease-in-out bg-gradient-to-r from-transparent via-white/25 to-transparent pointer-events-none" />
                                    <FaSignInAlt className="relative z-10" />
                                    <span className="relative z-10">Đăng Nhập Ngay</span>
                                </a>
                            </Link>
                            <Link href="/loc-phim">
                                <a className="w-full sm:w-auto inline-flex items-center justify-center gap-2 bg-[#1A1A24] hover:bg-[#1E1E2A] text-[#A3A3A8] hover:text-white px-5 py-3 rounded-xl font-bold text-xs uppercase tracking-wider border border-white/[0.08] active:scale-95 transition-all duration-300">
                                    <span>Khám Phá Kho Phim</span>
                                </a>
                            </Link>
                        </div>
                    </div>
                </div>
            )}

            {/* State 3: Error State */}
            {mounted && !loading && token && error && (
                <div className="py-12 flex flex-col items-center justify-center">
                    <div className="bg-[#13131A] border border-red-500/30 p-8 md:p-10 rounded-2xl text-center max-w-md space-y-6">
                        <div className="w-16 h-16 bg-red-500/10 rounded-full flex items-center justify-center mx-auto text-red-400 border border-red-500/20">
                            <FaExclamationTriangle className="w-7 h-7" />
                        </div>
                        <div className="space-y-2">
                            <h3 className="text-xl font-bold text-white">
                                Không Thể Tải Tủ Phim
                            </h3>
                            <p className="text-[#A3A3A8] text-xs leading-relaxed">{error}</p>
                        </div>
                        <button
                            type="button"
                            onClick={fetchWatchlist}
                            className="relative overflow-hidden group inline-flex items-center gap-2 bg-gradient-to-r from-[#FF5500] via-[#FF3300] to-[#E50914] text-white px-6 py-3 rounded-xl font-bold text-xs uppercase tracking-wider shadow-lg shadow-[#FF5500]/30 active:scale-95 transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]"
                        >
                            <span className="absolute inset-0 -translate-x-full group-hover:translate-x-full transition-transform duration-700 ease-in-out bg-gradient-to-r from-transparent via-white/25 to-transparent pointer-events-none" />
                            <FaRedo className="relative z-10" />
                            <span className="relative z-10">Thử Lại</span>
                        </button>
                    </div>
                </div>
            )}

            {/* State 4: Empty State */}
            {mounted && !loading && token && !error && filteredItems.length === 0 && (
                <div className="py-12 flex flex-col items-center justify-center">
                    <div className="bg-[#13131A] border border-white/[0.08] p-8 md:p-10 rounded-2xl text-center max-w-md space-y-6">
                        <div className="w-16 h-16 bg-[#1A1A24] rounded-full flex items-center justify-center mx-auto text-[#A3A3A8]">
                            <FaPlus className="w-7 h-7" />
                        </div>
                        <div className="space-y-2">
                            <h3 className="text-xl font-bold text-white">
                                Tủ phim của bạn đang trống
                            </h3>
                            <p className="text-[#A3A3A8] text-xs leading-relaxed">
                                {filterMode === 'all'
                                    ? 'Hãy khám phá thêm hàng ngàn bộ phim hấp dẫn và lưu lại những bộ phim bạn yêu thích nhé!'
                                    : 'Không có bộ phim nào thuộc bộ lọc này. Hãy chuyển sang danh mục khác hoặc khám phá thêm phim mới!'}
                            </p>
                        </div>
                        <div className="flex flex-wrap items-center justify-center gap-3">
                            {filterMode !== 'all' && (
                                <button
                                    type="button"
                                    onClick={() => setFilterMode('all')}
                                    className="bg-[#1A1A24] hover:bg-[#1E1E2A] text-[#A3A3A8] hover:text-white px-5 py-3 rounded-xl font-bold text-xs uppercase tracking-wider border border-white/[0.08] active:scale-95 transition-all duration-300"
                                >
                                    Xem Tất Cả ({items.length})
                                </button>
                            )}
                            <Link href="/loc-phim">
                                <a className="relative overflow-hidden group inline-block bg-gradient-to-r from-[#FF5500] via-[#FF3300] to-[#E50914] text-white px-6 py-3 rounded-xl font-bold text-xs uppercase tracking-wider shadow-lg shadow-[#FF5500]/30 active:scale-95 transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]">
                                    <span className="absolute inset-0 -translate-x-full group-hover:translate-x-full transition-transform duration-700 ease-in-out bg-gradient-to-r from-transparent via-white/25 to-transparent pointer-events-none" />
                                    <span className="relative z-10">Khám Phá Kho Phim</span>
                                </a>
                            </Link>
                        </div>
                    </div>
                </div>
            )}

            {/* State 5: Watchlist Cards Grid / List (Lucian Labs Tactile Motion) */}
            {mounted && !loading && token && !error && filteredItems.length > 0 && (
                <div
                    className={
                        viewMode === 'grid'
                            ? 'grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4 md:gap-5'
                            : 'flex flex-col gap-3.5 max-w-4xl'
                    }
                >
                    {filteredItems.map((item) => {
                        const targetUrl = buildTargetUrl(item)
                        return (
                            <div
                                key={item.movie_id}
                                className="watchlist-item group relative bg-[#13131A] hover:bg-[#1A1A24] border border-white/[0.06] hover:border-[#FF5500]/50 rounded-2xl p-3.5 hover:-translate-y-1.5 transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]"
                            >
                                <div className="flex gap-4 h-full">
                                    {/* Left 16:9 Thumbnail Card */}
                                    <div className="relative w-36 sm:w-44 shrink-0 aspect-[16/9] rounded-xl overflow-hidden bg-black/40">
                                        <img
                                            src={imageUrl(item.thumb_url || item.poster_url)}
                                            alt={item.name}
                                            className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                                            onError={(e: any) => {
                                                const target = e.currentTarget
                                                const fallback = item.poster_url ? imageUrl(item.poster_url) : ''
                                                if (fallback && target.src !== fallback && !target.dataset.triedPoster) {
                                                    target.dataset.triedPoster = '1'
                                                    target.src = fallback
                                                } else {
                                                    target.onerror = null
                                                    target.src = FALLBACK_POSTER
                                                }
                                            }}
                                        />
                                        <div className="absolute inset-0 bg-black/40 opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center">
                                            <Link href={targetUrl}>
                                                <a
                                                    aria-label={`Phát ${item.name}`}
                                                    className="w-9 h-9 bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white rounded-full flex items-center justify-center shadow-lg shadow-[#FF5500]/50 hover:scale-110 transition-transform"
                                                >
                                                    <FaPlay className="w-3.5 h-3.5 ml-0.5" />
                                                </a>
                                            </Link>
                                        </div>
                                        {/* Progress bar at bottom of 16:9 card */}
                                        {item.progressPercent > 0 && (
                                            <div className="absolute bottom-0 left-0 right-0 h-1 bg-black/50 overflow-hidden z-10">
                                                <div
                                                    className={`h-full transition-all duration-500 ${
                                                        item.status === 'completed'
                                                            ? 'bg-emerald-500 shadow-[0_0_8px_rgba(16,185,129,0.8)]'
                                                            : 'bg-[#FF5500] shadow-[0_0_10px_rgba(255,85,0,0.9)]'
                                                    }`}
                                                    style={{ width: `${item.progressPercent}%` }}
                                                />
                                            </div>
                                        )}
                                    </div>

                                    {/* Right Content */}
                                    <div className="flex flex-col justify-between flex-grow py-0.5 min-w-0">
                                        <div className="space-y-1.5">
                                            <div className="flex justify-between items-start gap-2">
                                                <Link href={targetUrl}>
                                                    <a className="block min-w-0">
                                                        <h3
                                                            title={item.name}
                                                            className="font-bold text-sm sm:text-base leading-snug tracking-tight text-white group-hover:text-[#FF5500] transition-colors line-clamp-2"
                                                        >
                                                            {item.name}
                                                        </h3>
                                                    </a>
                                                </Link>
                                            </div>
                                            <div className="flex items-center gap-2 text-[11px] font-medium text-[#A3A3A8]">
                                                <span>{item.isMovie ? 'Phim Lẻ' : 'Phim Bộ'}</span>
                                                <span>•</span>
                                                <span>{item.year}</span>
                                                {!item.isMovie && item.status !== 'unwatched' && (
                                                    <>
                                                        <span>•</span>
                                                        <span className="text-[#FF5500]">Tập {item.episode_number}</span>
                                                    </>
                                                )}
                                            </div>
                                            <div className="flex items-center gap-1 text-amber-400 text-xs font-bold pt-0.5">
                                                <FaStar className="w-3 h-3 fill-current" />
                                                <span>{Number(item.rating || 5).toFixed(1)}</span>
                                            </div>
                                        </div>

                                        {/* Watch Progress & Actions */}
                                        <div className="space-y-2.5 pt-2">
                                            <div className="space-y-1">
                                                <div className="flex justify-between text-[10px] font-bold">
                                                    {item.status === 'watching' && (
                                                        <span className="text-[#FF5500]">Đang Xem</span>
                                                    )}
                                                    {item.status === 'completed' && (
                                                        <span className="text-emerald-400">Hoàn Thành</span>
                                                    )}
                                                    {item.status === 'unwatched' && (
                                                        <span className="text-[#A3A3A8]">Chưa Xem</span>
                                                    )}
                                                    <span className="text-[#A3A3A8]">{item.progressPercent}%</span>
                                                </div>
                                                {/* Glowing Progress Bar in #FF5500 */}
                                                <div className="h-1.5 w-full bg-white/10 rounded-full overflow-hidden">
                                                    <div
                                                        className={`h-full rounded-full transition-all duration-500 ${
                                                            item.status === 'completed'
                                                                ? 'bg-emerald-500 shadow-[0_0_10px_rgba(16,185,129,0.6)]'
                                                                : 'bg-[#FF5500] shadow-[0_0_12px_rgba(255,85,0,0.85)]'
                                                        }`}
                                                        style={{ width: `${item.progressPercent}%` }}
                                                    />
                                                </div>
                                            </div>

                                            <div className="flex items-center gap-2">
                                                <Link href={targetUrl}>
                                                    <a className="relative overflow-hidden group/btn flex-1 bg-gradient-to-r from-[#FF5500] via-[#FF3300] to-[#E50914] text-white py-1.5 rounded-xl text-xs font-semibold uppercase tracking-wider text-center shadow-[0_6px_18px_-5px_rgba(255,85,0,0.5)] hover:shadow-[0_10px_25px_-5px_rgba(255,85,0,0.75)] active:scale-95 transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]">
                                                        <span className="absolute inset-0 -translate-x-full group-hover/btn:translate-x-full transition-transform duration-700 ease-in-out bg-gradient-to-r from-transparent via-white/25 to-transparent pointer-events-none" />
                                                        <span className="relative z-10">
                                                            {item.status === 'watching'
                                                                ? 'Xem Tiếp'
                                                                : item.status === 'completed'
                                                                ? 'Xem Lại'
                                                                : 'Xem Ngay'}
                                                        </span>
                                                    </a>
                                                </Link>
                                                <button
                                                    type="button"
                                                    onClick={() => handleRemoveItem(item)}
                                                    disabled={Boolean(removingIds[item.movie_id])}
                                                    title="Xóa khỏi tủ phim"
                                                    className="remove-btn p-2 border border-white/[0.08] hover:border-red-500/40 rounded-xl text-[#A3A3A8] hover:text-red-400 active:scale-95 transition-all duration-300 bg-[#0B0B0F]"
                                                >
                                                    <FaTrash className="w-3 h-3" />
                                                </button>
                                            </div>
                                        </div>
                                    </div>
                                </div>
                            </div>
                        )
                    })}
                </div>
            )}
        </div>
    )
}

export default TuPhimPage
