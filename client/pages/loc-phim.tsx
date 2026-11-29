import React, { FunctionComponent, useEffect, useMemo, useRef, useState } from 'react'
import { GetServerSideProps } from 'next'
import { useRouter } from 'next/router'
import { FaDice, FaFilter, FaSyncAlt } from 'react-icons/fa'
import { MovieCard } from 'components/movie'
import { Meta, AdBanner, PortalSelect, SelectOption } from 'components/shared'
import { CheckIcon, ChevronDownIcon, SearchIcon, XIcon } from 'components/core/Icons'
import { baseUrl } from 'utils'
import { getInternalProxyHeaders } from 'utils/api'
import { getTaxonomy, getTaxonomySync, TAXONOMY_UPDATED_EVENT, DEFAULT_TAXONOMY } from 'utils/taxonomyCache'

const normalizeTaxonomySlug = (str?: string) =>
    (str || '')
        .toLowerCase()
        .replace(/đ/g, 'd')
        .replace(/[\s\/\-]+/g, '-')
        .normalize('NFD')
        .replace(/[\u0300-\u036f]/g, '')
        .trim()

// Backward-compatibility alias pointing to production-grade PortalSelect (z-[70])
const GlassSelect = PortalSelect

const SORT_OPTIONS: SelectOption[] = [
    { value: 'latest', label: 'Mới Nhất (Cập Nhật)' },
    { value: 'oldest', label: 'Cũ Nhất (Kinh Điển)' },
    { value: 'views', label: 'Lượt Xem Nhiều Nhất' },
    { value: 'comments', label: 'Nhiều Bình Luận Nhất' },
    { value: 'rating', label: 'Điểm Đánh Giá Cao' },
]

const FORMAT_OPTIONS: SelectOption[] = [
    { value: '', label: 'Tất cả định dạng' },
    { value: 'series', label: 'Phim Bộ' },
    { value: 'single', label: 'Phim Lẻ' },
    { value: 'hoathinh', label: 'Hoạt Hình' },
    { value: 'chieurap', label: 'Phim Chiếu Rạp' },
    { value: 'tvshows', label: 'TV Shows' },
]

export interface FilterMoviesProps {
    initialMovies?: any[]
    initialTotalPages?: number
    initialTotalCount?: number
    initialFilters?: {
        genre?: string
        country?: string
        year?: string
        type?: string
        chieurap?: string
        sort?: string
        keyword?: string
        page?: number
    }
    initialError?: string | null
}

const FilterMoviesPage: FunctionComponent<FilterMoviesProps> = ({
    initialMovies = [],
    initialTotalPages = 1,
    initialTotalCount = 0,
    initialFilters,
    initialError = null,
}) => {
    const router = useRouter()

    const [taxonomy, setTaxonomy] = useState<any>(() => getTaxonomySync() || DEFAULT_TAXONOMY)

    const [genre, setGenre] = useState(initialFilters?.genre || '')
    const [country, setCountry] = useState(initialFilters?.country || '')
    const [year, setYear] = useState(initialFilters?.year || '')
    const [movieType, setMovieType] = useState(initialFilters?.type || '')
    const [chieurap, setChieurap] = useState(initialFilters?.chieurap || '')
    const [sortBy, setSortBy] = useState(initialFilters?.sort || 'latest')
    const [keyword, setKeyword] = useState(initialFilters?.keyword || '')
    const [page, setPage] = useState(initialFilters?.page || 1)
    const [jumpPageInput, setJumpPageInput] = useState('')

    const [movies, setMovies] = useState<any[]>(initialMovies)
    const [totalPages, setTotalPages] = useState(initialTotalPages)
    const [totalCount, setTotalCount] = useState(initialTotalCount)
    const [loading, setLoading] = useState(false)
    const [fetchError, setFetchError] = useState<string | null>(initialError)
    const [debugDetails, setDebugDetails] = useState<string | null>(null)
    const fetchIdRef = useRef<number>(0)
    const activeAbortRef = useRef<AbortController | null>(null)
    const userTypedKeywordRef = useRef<boolean>(false)
    const isInitialMountRef = useRef<boolean>(true)

    // Abort any in-flight filter/search request on unmount
    useEffect(() => {
        return () => {
            if (activeAbortRef.current) {
                activeAbortRef.current.abort()
                activeAbortRef.current = null
            }
        }
    }, [])

    const [randomLoading, setRandomLoading] = useState(false)
    const handleRandomMovie = async () => {
        setRandomLoading(true)
        try {
            const res = await fetch(`${baseUrl}/api/movies/random/`)
            if (res.ok) {
                const data = await res.json()
                if (data?._id) router.push(`/movie/${data.slug || data._id}`)
            }
        } catch (e) {
            console.error('[LocPhim] Random movie error:', e)
        } finally {
            setRandomLoading(false)
        }
    }

    // Load taxonomy from shared cache & sync immediately when Admin updates KKPhim taxonomy
    useEffect(() => {
        let isMounted = true
        const load = (force = false) => {
            getTaxonomy(force)
                .then((data) => {
                    if (!isMounted || !data) return
                    setTaxonomy((prev: any) => ({
                        genres: data.genres?.length ? data.genres : prev.genres,
                        countries: data.countries?.length ? data.countries : prev.countries,
                        years: data.years?.length ? data.years : prev.years,
                    }))
                })
                .catch((err) => {
                    console.warn('[LocPhim] Taxonomy fetch failed:', err)
                })
        }
        load(false)
        const handleUpdated = () => load(true)
        window.addEventListener(TAXONOMY_UPDATED_EVENT, handleUpdated)
        return () => {
            isMounted = false
            window.removeEventListener(TAXONOMY_UPDATED_EVENT, handleUpdated)
        }
    }, [])

    // Sync filter state from URL query params
    useEffect(() => {
        if (!router.isReady) return
        const qGenre = (router.query.genre as string) || ''
        const qCountry = (router.query.country as string) || ''
        const qYear = (router.query.year as string) || ''
        const qType = (router.query.type as string) || ''
        const qChieurap = (router.query.chieurap as string) || ''
        const qSort = (router.query.sort as string) || 'latest'
        const qKeyword = (router.query.keyword as string) || ''
        const qPage = Number(router.query.page) || 1

        setGenre(qGenre)
        setCountry(qCountry)
        setYear(qYear)
        setMovieType(qType)
        setChieurap(qChieurap)
        setSortBy(qSort)
        setKeyword(qKeyword)
        userTypedKeywordRef.current = false
        setPage(qPage)

        if (isInitialMountRef.current) {
            isInitialMountRef.current = false
            if (initialMovies.length > 0 || initialError) {
                return
            }
        }

        fetchFiltered(qGenre, qCountry, qYear, qType, qChieurap, qSort, qKeyword, qPage)
    }, [
        router.isReady,
        router.query.genre,
        router.query.country,
        router.query.year,
        router.query.type,
        router.query.chieurap,
        router.query.sort,
        router.query.keyword,
        router.query.page,
    ])

    // Debounced keyword typing search
    useEffect(() => {
        if (!router.isReady || !userTypedKeywordRef.current) return
        const currentUrlKeyword = (router.query.keyword as string) || ''
        if (keyword === currentUrlKeyword) return

        const timer = setTimeout(() => {
            userTypedKeywordRef.current = false
            applyFilterToUrl({ keyword: keyword.trim(), page: 1 })
        }, 450)
        return () => clearTimeout(timer)
    }, [keyword, router.isReady])

    const fetchFiltered = async (
        g: string,
        c: string,
        y: string,
        t: string,
        cr: string,
        s: string,
        kw: string,
        p: number
    ) => {
        const currentFetchId = ++fetchIdRef.current
        if (activeAbortRef.current) {
            activeAbortRef.current.abort()
            activeAbortRef.current = null
        }

        setLoading(true)
        setFetchError(null)
        setDebugDetails(null)

        const backoffDelays = [800, 1500, 2500]
        let lastErrorMsg: string | null = null
        let lastDebug: string | null = null

        try {
            const params = new URLSearchParams()
            if (g) params.set('genre', g)
            if (c) params.set('country', c)
            if (y) params.set('year', y)
            if (t) params.set('type', t)
            if (cr) params.set('chieurap', cr)
            if (s) params.set('sort', s)
            if (kw) params.set('keyword', kw)
            params.set('page', String(p))

            const queryString = params.toString() ? `?${params.toString()}` : ''
            const isLocal =
                typeof window !== 'undefined' &&
                (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1')
            const candidateUrls = Array.from(
                new Set([
                    `/api/movies/filter/${queryString}`,
                    ...(isLocal
                        ? [
                              `http://localhost:8000/api/movies/filter/${queryString}`,
                              `http://127.0.0.1:8000/api/movies/filter/${queryString}`,
                          ]
                        : []),
                ])
            )

            for (let attempt = 0; attempt < candidateUrls.length; attempt++) {
                if (currentFetchId !== fetchIdRef.current) return

                const targetUrl = candidateUrls[attempt]

                try {
                    const controller = new AbortController()
                    activeAbortRef.current = controller
                    const timeoutId = setTimeout(() => controller.abort(), 8000)

                    const res = await fetch(targetUrl, {
                        signal: controller.signal,
                        headers: {
                            Accept: 'application/json',
                        },
                    })
                    clearTimeout(timeoutId)
                    if (activeAbortRef.current === controller) {
                        activeAbortRef.current = null
                    }

                    if (currentFetchId !== fetchIdRef.current) return

                    if (res.ok) {
                        const data = await res.json()
                        if (currentFetchId !== fetchIdRef.current) return

                        const dataObj = data || {}
                        const movieList = Array.isArray(dataObj)
                            ? dataObj
                            : dataObj.movies || dataObj.results || []
                        const resolvedTotalPages =
                            Number(dataObj.pages) ||
                            Math.ceil((dataObj.total || dataObj.count || movieList.length) / 24) ||
                            1
                        setMovies(movieList)
                        setTotalPages(resolvedTotalPages)
                        if (dataObj.page !== undefined && dataObj.page !== null) {
                            const resolvedPage = Math.max(
                                1,
                                Math.min(Number(dataObj.page) || 1, resolvedTotalPages)
                            )
                            setPage(resolvedPage)
                        }
                        setTotalCount(
                            dataObj.total !== undefined
                                ? dataObj.total
                                : dataObj.count !== undefined
                                ? dataObj.count
                                : movieList.length
                        )
                        lastErrorMsg = null
                        lastDebug = null
                        return
                    }

                    lastDebug = `HTTP ${res.status} ${res.statusText} (${targetUrl})`
                    lastErrorMsg =
                        res.status >= 500
                            ? 'Máy chủ đang khởi động dữ liệu, vui lòng bấm Thử Lại sau giây lát...'
                            : 'Không thể kết nối máy chủ dữ liệu.'

                    if (attempt < candidateUrls.length - 1) {
                        const delay = backoffDelays[attempt] || 500
                        await new Promise((resolve) => setTimeout(resolve, delay))
                        if (currentFetchId !== fetchIdRef.current) return
                        continue
                    }
                    break
                } catch (err: any) {
                    if (currentFetchId !== fetchIdRef.current) return
                    lastDebug = `${err?.name || 'Error'}: ${
                        err?.message || 'Failed to fetch'
                    } [URL: ${targetUrl}]`
                    lastErrorMsg =
                        'Không thể kết nối máy chủ dữ liệu. Vui lòng kiểm tra lại kết nối mạng hoặc thử lại sau giây lát.'

                    if (attempt < candidateUrls.length - 1) {
                        const delay = backoffDelays[attempt] || 500
                        await new Promise((resolve) => setTimeout(resolve, delay))
                        if (currentFetchId !== fetchIdRef.current) return
                        continue
                    }
                }
            }

            if (currentFetchId === fetchIdRef.current && lastErrorMsg) {
                setFetchError(lastErrorMsg)
                setDebugDetails(lastDebug)
            }
        } finally {
            if (currentFetchId === fetchIdRef.current) {
                setLoading(false)
            }
        }
    }

    const applyFilterToUrl = (
        overrides?: Partial<{
            genre: string
            country: string
            year: string
            type: string
            chieurap: string
            sort: string
            keyword: string
            page: number
        }>
    ) => {
        const nextGenre = overrides?.genre !== undefined ? overrides.genre : genre
        const nextCountry = overrides?.country !== undefined ? overrides.country : country
        const nextYear = overrides?.year !== undefined ? overrides.year : year
        const nextType = overrides?.type !== undefined ? overrides.type : movieType
        const nextChieurap = overrides?.chieurap !== undefined ? overrides.chieurap : chieurap
        const nextSort = overrides?.sort !== undefined ? overrides.sort : sortBy
        const nextKeyword = overrides?.keyword !== undefined ? overrides.keyword : keyword
        const nextPage = overrides?.page !== undefined ? overrides.page : 1

        const query: Record<string, string> = {}
        if (nextGenre) query.genre = nextGenre
        if (nextCountry) query.country = nextCountry
        if (nextYear) query.year = nextYear
        if (nextType) query.type = nextType
        if (nextChieurap) query.chieurap = nextChieurap
        if (nextSort && nextSort !== 'latest') query.sort = nextSort
        if (nextKeyword) query.keyword = nextKeyword
        if (nextPage > 1) query.page = String(nextPage)

        router.push({ pathname: '/loc-phim', query }, undefined, { shallow: true })
    }

    const handleFormatChange = (val: string) => {
        if (val === 'chieurap') {
            applyFilterToUrl({ type: '', chieurap: '1', page: 1 })
        } else {
            applyFilterToUrl({ type: val, chieurap: '', page: 1 })
        }
    }

    const resetAllFilters = () => {
        userTypedKeywordRef.current = false
        setGenre('')
        setCountry('')
        setYear('')
        setMovieType('')
        setChieurap('')
        setSortBy('latest')
        setKeyword('')
        setPage(1)
        router.push('/loc-phim', undefined, { shallow: true })
    }

    const formatDropdownValue =
        chieurap === '1' || chieurap === 'true' ? 'chieurap' : movieType

    const genreOptions: SelectOption[] = useMemo(
        () => [
            { value: '', label: 'Tất cả thể loại' },
            ...(taxonomy.genres || []).map((g: any) => ({
                value: g.slug,
                label: g.label,
            })),
        ],
        [taxonomy.genres]
    )

    const countryOptions: SelectOption[] = useMemo(
        () => [
            { value: '', label: 'Tất cả quốc gia' },
            ...(taxonomy.countries || []).map((c: any) => ({
                value: c.slug,
                label: c.label,
            })),
        ],
        [taxonomy.countries]
    )

    const yearOptions: SelectOption[] = useMemo(
        () => [
            { value: '', label: 'Tất cả các năm' },
            ...(taxonomy.years || []).map((y: number) => ({
                value: String(y),
                label: `Năm ${y}`,
            })),
            { value: 'before_2020', label: 'Trước năm 2020' },
        ],
        [taxonomy.years]
    )

    const activeFilterChips = useMemo(() => {
        const chips: Array<{ key: string; label: string; onRemove: () => void }> = []
        if (keyword.trim()) {
            chips.push({
                key: 'keyword',
                label: `Từ khóa: "${keyword.trim()}"`,
                onRemove: () => {
                    userTypedKeywordRef.current = false
                    setKeyword('')
                    applyFilterToUrl({ keyword: '', page: 1 })
                },
            })
        }
        if (formatDropdownValue) {
            const matched = FORMAT_OPTIONS.find((o) => o.value === formatDropdownValue)
            chips.push({
                key: 'format',
                label: `Định dạng: ${matched?.label || formatDropdownValue}`,
                onRemove: () => applyFilterToUrl({ type: '', chieurap: '', page: 1 }),
            })
        }
        if (genre) {
            const matched = genreOptions.find(
                (o) =>
                    o.value === genre ||
                    normalizeTaxonomySlug(o.value) === normalizeTaxonomySlug(genre) ||
                    normalizeTaxonomySlug(o.label) === normalizeTaxonomySlug(genre)
            )
            chips.push({
                key: 'genre',
                label: `Thể loại: ${matched?.label || genre}`,
                onRemove: () => applyFilterToUrl({ genre: '', page: 1 }),
            })
        }
        if (country) {
            const matched = countryOptions.find(
                (o) =>
                    o.value === country ||
                    normalizeTaxonomySlug(o.value) === normalizeTaxonomySlug(country) ||
                    normalizeTaxonomySlug(o.label) === normalizeTaxonomySlug(country)
            )
            chips.push({
                key: 'country',
                label: `Quốc gia: ${matched?.label || country}`,
                onRemove: () => applyFilterToUrl({ country: '', page: 1 }),
            })
        }
        if (year) {
            chips.push({
                key: 'year',
                label: year === 'before_2020' ? 'Năm: Trước 2020' : `Năm: ${year}`,
                onRemove: () => applyFilterToUrl({ year: '', page: 1 }),
            })
        }
        if (sortBy && sortBy !== 'latest') {
            const matched = SORT_OPTIONS.find((o) => o.value === sortBy)
            chips.push({
                key: 'sort',
                label: `Sắp xếp: ${matched?.label || sortBy}`,
                onRemove: () => applyFilterToUrl({ sort: 'latest', page: 1 }),
            })
        }
        return chips
    }, [keyword, formatDropdownValue, genre, country, year, sortBy, genreOptions, countryOptions])

    const currentFilterHeading = useMemo(() => {
        const parts: string[] = []
        if (genre) {
            const matched = genreOptions.find(
                (o) =>
                    o.value === genre ||
                    normalizeTaxonomySlug(o.value) === normalizeTaxonomySlug(genre) ||
                    normalizeTaxonomySlug(o.label) === normalizeTaxonomySlug(genre)
            )
            parts.push(matched?.label ? `Phim ${matched.label}` : `Phim ${genre}`)
        }
        if (country) {
            const matched = countryOptions.find(
                (o) =>
                    o.value === country ||
                    normalizeTaxonomySlug(o.value) === normalizeTaxonomySlug(country) ||
                    normalizeTaxonomySlug(o.label) === normalizeTaxonomySlug(country)
            )
            parts.push(matched?.label || country)
        }
        if (year) {
            parts.push(year === 'before_2020' ? 'Trước năm 2020' : `Năm ${year}`)
        }
        if (chieurap === '1' || chieurap === 'true') parts.push('Phim Chiếu Rạp')
        if (movieType === 'series') parts.push('Phim Bộ')
        if (movieType === 'single') parts.push('Phim Lẻ')
        if (movieType === 'hoathinh') parts.push('Phim Hoạt Hình')
        if (movieType === 'tvshows') parts.push('TV Shows')
        if (keyword) parts.push(`Từ khóa "${keyword}"`)
        return parts.length > 0 ? parts.join(' - ') : 'Khám phá kho phim'
    }, [genre, country, year, chieurap, movieType, keyword, genreOptions, countryOptions])

    const dynamicFilterTitle = useMemo(() => {
        const pageSuffix = page > 1 ? ` - Trang ${page}` : ''
        return `${currentFilterHeading}${pageSuffix} | MeoPhim`
    }, [currentFilterHeading, page])

    return (
        <div className="min-h-screen bg-[var(--bg-base)] py-6 px-2 sm:px-4 space-y-6">
            <Meta
                title={dynamicFilterTitle}
                description={`Khám phá danh sách ${currentFilterHeading}${
                    page > 1 ? ` (Trang ${page})` : ''
                } với hơn ${
                    totalCount || 30000
                } bộ phim chất lượng cao Full HD, phụ đề Vietsub và Thuyết Minh mới nhất tại MeoPhim.`}
                canonical={
                    router.asPath && router.asPath.startsWith('/loc-phim')
                        ? router.asPath.split('#')[0]
                        : '/loc-phim'
                }
                type="website"
            />

            {/* Glassmorphism Filter Panel (Standard Stacking Level: z-30) */}
            <div className="relative z-30 rounded-2xl bg-[#12141d]/90 sm:bg-white/[0.03] sm:backdrop-blur-2xl border border-white/[0.08] p-4 sm:p-6 shadow-[0_16px_48px_rgba(0,0,0,0.35)] space-y-5">
                {/* Filter Header */}
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-white/[0.08] pb-4">
                    <div className="flex items-center gap-3">
                        <div className="w-10 h-10 rounded-xl bg-[var(--accent)]/15 border border-[var(--accent)]/30 flex items-center justify-center text-[var(--accent)] shrink-0">
                            <FaFilter className="text-sm" />
                        </div>
                        <div>
                            <div className="flex flex-wrap items-center gap-2.5">
                                <h1 className="text-lg sm:text-xl font-extrabold text-white tracking-tight">
                                    {currentFilterHeading}
                                </h1>
                                <span className="px-2.5 py-0.5 rounded-full bg-[var(--accent)]/15 border border-[var(--accent)]/30 text-[var(--accent)] text-xs font-bold tabular-nums">
                                    {totalCount.toLocaleString('vi-VN')} phim
                                </span>
                            </div>
                            <p className="text-xs text-white/55 mt-0.5">
                                {fetchError ? (
                                    <span className="text-rose-400 font-semibold">
                                        Lỗi kết nối máy chủ dữ liệu
                                    </span>
                                ) : (
                                    'Lọc đa chiều theo định dạng, thể loại, quốc gia, năm phát hành và từ khóa'
                                )}
                            </p>
                        </div>
                    </div>

                    <div className="flex items-center gap-2 self-start sm:self-auto">
                        <button
                            type="button"
                            onClick={handleRandomMovie}
                            disabled={randomLoading}
                            className="flex items-center gap-1.5 px-3.5 h-9 rounded-xl bg-[var(--accent)]/15 hover:bg-[var(--accent)]/25 text-[var(--accent)] border border-[var(--accent)]/30 text-xs font-bold active:scale-95 transition-all cursor-pointer whitespace-nowrap"
                        >
                            <FaDice className={randomLoading ? 'animate-spin' : ''} />
                            <span>{randomLoading ? 'Đang chọn...' : 'Phim Ngẫu Nhiên'}</span>
                        </button>

                        <button
                            type="button"
                            onClick={resetAllFilters}
                            className="flex items-center gap-1.5 px-3.5 h-9 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] text-white/75 hover:text-white border border-white/[0.08] text-xs font-semibold active:scale-95 transition-all cursor-pointer whitespace-nowrap"
                        >
                            <FaSyncAlt className="text-[10px] text-[var(--accent)]" />
                            <span>Đặt lại</span>
                        </button>
                    </div>
                </div>

                {/* Filter Controls Row */}
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-7 gap-3.5 items-end">
                    {/* Keyword Search (lg:col-span-2) */}
                    <div className="sm:col-span-2 lg:col-span-2">
                        <span className="block text-[11px] uppercase tracking-wider text-white/55 font-semibold mb-1.5">
                            Từ Khóa
                        </span>
                        <form
                            onSubmit={(e) => {
                                e.preventDefault()
                                userTypedKeywordRef.current = false
                                applyFilterToUrl({ keyword: keyword.trim(), page: 1 })
                            }}
                            className="h-11 flex items-center gap-2 rounded-xl bg-white/[0.04] border border-white/[0.08] focus-within:border-[var(--accent)]/60 pl-3.5 pr-1.5 transition-colors"
                        >
                            <SearchIcon size={15} className="text-white/45 shrink-0" />
                            <input
                                type="text"
                                value={keyword}
                                onChange={(e) => {
                                    userTypedKeywordRef.current = true
                                    setKeyword(e.target.value)
                                }}
                                placeholder="Nhập tên phim, diễn viên..."
                                className="flex-1 min-w-0 bg-transparent text-xs text-white placeholder-white/35 focus:outline-none"
                            />
                            {keyword && (
                                <button
                                    type="button"
                                    aria-label="Xóa từ khóa"
                                    onClick={() => {
                                        userTypedKeywordRef.current = false
                                        setKeyword('')
                                        applyFilterToUrl({ keyword: '', page: 1 })
                                    }}
                                    className="w-6 h-6 rounded-full hover:bg-white/10 text-white/50 hover:text-white flex items-center justify-center shrink-0 transition cursor-pointer"
                                >
                                    <XIcon size={12} />
                                </button>
                            )}
                            <button
                                type="submit"
                                className="shrink-0 h-8 px-3.5 rounded-lg bg-[var(--accent)] hover:brightness-110 text-white text-xs font-semibold whitespace-nowrap active:scale-95 transition cursor-pointer"
                            >
                                Tìm
                            </button>
                        </form>
                    </div>

                    {/* 5 Custom Portal Dropdowns (z-[70] rendered directly into document.body) */}
                    <PortalSelect
                        label="Định dạng"
                        value={formatDropdownValue}
                        options={FORMAT_OPTIONS}
                        onChange={handleFormatChange}
                    />

                    <PortalSelect
                        label="Thể loại"
                        value={genre}
                        options={genreOptions}
                        onChange={(val) => applyFilterToUrl({ genre: val, page: 1 })}
                    />

                    <PortalSelect
                        label="Quốc gia"
                        value={country}
                        options={countryOptions}
                        onChange={(val) => applyFilterToUrl({ country: val, page: 1 })}
                    />

                    <PortalSelect
                        label="Năm phát hành"
                        value={year}
                        options={yearOptions}
                        onChange={(val) => applyFilterToUrl({ year: val, page: 1 })}
                    />

                    <PortalSelect
                        label="Sắp xếp theo"
                        value={sortBy}
                        options={SORT_OPTIONS}
                        onChange={(val) => applyFilterToUrl({ sort: val, page: 1 })}
                        highlightValue
                    />
                </div>

                {/* Quick-Filter Genre Pills */}
                <div className="pt-2 border-t border-white/[0.06] flex items-center gap-2 overflow-x-auto pb-1 no-scrollbar">
                    <button
                        type="button"
                        onClick={() => applyFilterToUrl({ genre: '', page: 1 })}
                        className={`rounded-full px-3.5 py-1.5 text-xs font-medium whitespace-nowrap active:scale-95 transition-all cursor-pointer ${
                            !genre
                                ? 'bg-[var(--accent)] text-white shadow-[0_4px_14px_rgba(255,94,26,0.35)]'
                                : 'bg-white/[0.04] hover:bg-white/[0.09] text-white/70 hover:text-white border border-white/[0.08]'
                        }`}
                    >
                        Tất Cả
                    </button>
                    {taxonomy.genres?.slice(0, 12).map((g: any) => {
                        const isActive = genre === g.slug
                        return (
                            <button
                                key={g.slug}
                                type="button"
                                onClick={() =>
                                    applyFilterToUrl({ genre: isActive ? '' : g.slug, page: 1 })
                                }
                                className={`rounded-full px-3.5 py-1.5 text-xs font-medium whitespace-nowrap active:scale-95 transition-all cursor-pointer ${
                                    isActive
                                        ? 'bg-[var(--accent)] text-white shadow-[0_4px_14px_rgba(255,94,26,0.35)]'
                                        : 'bg-white/[0.04] hover:bg-white/[0.09] text-white/70 hover:text-white border border-white/[0.08]'
                                }`}
                            >
                                {g.label}
                            </button>
                        )
                    })}
                </div>

                {/* Removable Active Filter Chips */}
                {activeFilterChips.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2 pt-1">
                        <span className="text-[11px] font-semibold text-white/45">Đang lọc:</span>
                        {activeFilterChips.map((chip) => (
                            <button
                                key={chip.key}
                                type="button"
                                onClick={chip.onRemove}
                                className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-[var(--accent)]/15 hover:bg-[var(--accent)]/25 border border-[var(--accent)]/35 text-xs font-medium text-white transition cursor-pointer"
                            >
                                <span>{chip.label}</span>
                                <span aria-hidden="true" className="text-[var(--accent)] font-bold">
                                    ×
                                </span>
                            </button>
                        ))}
                    </div>
                )}
            </div>

            {/* Banner Quảng Cáo */}
            <AdBanner position="header_banner" />

            {/* Movie Results Grid */}
            {loading ? (
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3.5 sm:gap-4 md:gap-5 py-2">
                    {Array.from({ length: 20 }).map((_, idx) => (
                        <div key={idx} className="space-y-2">
                            <div className="animate-pulse bg-white/[0.05] rounded-xl aspect-[16/9]" />
                            <div className="animate-pulse bg-white/[0.05] rounded-md h-3.5 w-3/4" />
                        </div>
                    ))}
                </div>
            ) : fetchError ? (
                <div className="rounded-2xl bg-white/[0.03] backdrop-blur-xl border border-rose-500/30 p-8 sm:p-12 text-center space-y-4">
                    <div className="w-12 h-12 mx-auto rounded-full bg-rose-500/10 border border-rose-500/30 flex items-center justify-center text-rose-400 text-xl font-bold">
                        !
                    </div>
                    <p className="text-base font-bold text-rose-200">{fetchError}</p>
                    <p className="text-xs text-white/55">
                        {fetchError.includes('khởi động')
                            ? 'Dữ liệu đang được đồng bộ, vui lòng bấm nút Thử Lại sau giây lát.'
                            : 'Vui lòng kiểm tra lại kết nối mạng hoặc thử lại sau giây lát.'}
                    </p>
                    {process.env.NODE_ENV !== 'production' && debugDetails && (
                        <div className="p-3 bg-black/40 border border-white/[0.08] rounded-xl text-left max-w-xl mx-auto overflow-x-auto">
                            <p className="text-[11px] font-mono text-[var(--accent)] break-all select-all">
                                {debugDetails}
                            </p>
                        </div>
                    )}
                    <div className="flex items-center justify-center gap-3 pt-2">
                        <button
                            type="button"
                            onClick={() =>
                                fetchFiltered(
                                    genre,
                                    country,
                                    year,
                                    movieType,
                                    chieurap,
                                    sortBy,
                                    keyword,
                                    page
                                )
                            }
                            className="px-6 py-2.5 rounded-xl bg-[var(--accent)] hover:brightness-110 text-white font-bold text-xs active:scale-95 transition shadow-lg cursor-pointer"
                        >
                            Thử Lại
                        </button>
                        <button
                            type="button"
                            onClick={() => window.location.reload()}
                            className="px-4 py-2.5 rounded-xl bg-white/[0.05] hover:bg-white/[0.1] text-white/75 hover:text-white border border-white/[0.08] font-bold text-xs active:scale-95 transition cursor-pointer"
                        >
                            Tải Lại Trang (F5)
                        </button>
                    </div>
                </div>
            ) : movies.length > 0 ? (
                <>
                    <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3.5 sm:gap-4 md:gap-5">
                        {movies.map((m) => (
                            <MovieCard key={m._id} movie={m} />
                        ))}
                    </div>

                    {/* Pagination */}
                    {totalPages > 1 && (
                        <div className="pt-8 flex flex-wrap items-center justify-center gap-1.5">
                            {page > 1 && (
                                <button
                                    type="button"
                                    onClick={() => applyFilterToUrl({ page: page - 1 })}
                                    className="px-3.5 h-9 rounded-xl bg-white/[0.04] hover:bg-white/[0.09] text-white/75 hover:text-white border border-white/[0.08] text-xs font-bold active:scale-95 transition cursor-pointer"
                                >
                                    Trước
                                </button>
                            )}
                            {(() => {
                                const items: (number | string)[] = []
                                const left = Math.max(2, page - 2)
                                const right = Math.min(totalPages - 1, page + 2)
                                items.push(1)
                                if (left > 2) items.push('...')
                                for (let i = left; i <= right; i++) items.push(i)
                                if (right < totalPages - 1) items.push('...')
                                if (totalPages > 1) items.push(totalPages)
                                return items.map((item, idx) =>
                                    item === '...' ? (
                                        <span
                                            key={`d-${idx}`}
                                            className="px-2 text-white/50 text-xs font-bold"
                                        >
                                            ...
                                        </span>
                                    ) : (
                                        <button
                                            key={item}
                                            type="button"
                                            onClick={() => applyFilterToUrl({ page: Number(item) })}
                                            className={`min-w-[36px] px-2.5 h-9 rounded-xl text-xs font-bold active:scale-95 transition cursor-pointer ${
                                                Number(item) === page
                                                    ? 'bg-[var(--accent)] text-white shadow-[0_4px_14px_rgba(255,94,26,0.35)]'
                                                    : 'bg-white/[0.04] hover:bg-white/[0.09] text-white/75 hover:text-white border border-white/[0.08]'
                                            }`}
                                        >
                                            {item}
                                        </button>
                                    )
                                )
                            })()}
                            {page < totalPages && (
                                <button
                                    type="button"
                                    onClick={() => applyFilterToUrl({ page: page + 1 })}
                                    className="px-3.5 h-9 rounded-xl bg-white/[0.04] hover:bg-white/[0.09] text-white/75 hover:text-white border border-white/[0.08] text-xs font-bold active:scale-95 transition cursor-pointer"
                                >
                                    Tiếp
                                </button>
                            )}

                            <form
                                onSubmit={(e) => {
                                    e.preventDefault()
                                    const parsed = parseInt(jumpPageInput.trim(), 10)
                                    if (Number.isNaN(parsed)) return
                                    const target = Math.max(1, Math.min(parsed, totalPages))
                                    setJumpPageInput('')
                                    if (target !== page) {
                                        applyFilterToUrl({ page: target })
                                    }
                                }}
                                className="flex items-center gap-1.5 ml-2 pl-2.5 border-l border-white/[0.1]"
                            >
                                <label
                                    htmlFor="loc-phim-jump-page"
                                    className="text-xs text-white/55 whitespace-nowrap"
                                >
                                    Đến trang
                                </label>
                                <input
                                    id="loc-phim-jump-page"
                                    type="number"
                                    min={1}
                                    max={totalPages}
                                    value={jumpPageInput}
                                    onChange={(e) => setJumpPageInput(e.target.value)}
                                    placeholder={String(page)}
                                    aria-label="Nhập số trang cần đến"
                                    className="w-16 h-9 px-2.5 rounded-xl bg-white/[0.04] border border-white/[0.12] focus:border-[var(--accent)] text-xs font-bold text-white text-center placeholder:text-white/40 focus:outline-none [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none"
                                />
                                <button
                                    type="submit"
                                    className="h-9 px-3 rounded-xl bg-[var(--accent)] hover:brightness-110 text-white text-xs font-bold active:scale-95 transition cursor-pointer"
                                >
                                    Đi
                                </button>
                            </form>
                        </div>
                    )}
                </>
            ) : (
                <div className="rounded-2xl bg-white/[0.03] backdrop-blur-xl border border-white/[0.08] p-12 text-center space-y-3">
                    <p className="text-base font-bold text-white">
                        Không tìm thấy bộ phim nào khớp với bộ lọc hiện tại.
                    </p>
                    <p className="text-xs text-white/55">
                        Hãy thử đổi thể loại, quốc gia hoặc bấm nút Đặt lại bên trên.
                    </p>
                    <button
                        type="button"
                        onClick={resetAllFilters}
                        className="mt-2 px-5 py-2.5 rounded-xl bg-[var(--accent)] hover:brightness-110 text-white font-bold text-xs shadow-lg active:scale-95 transition cursor-pointer"
                    >
                        Xem Toàn Bộ Kho Phim
                    </button>
                </div>
            )}
        </div>
    )
}

export const getServerSideProps: GetServerSideProps<FilterMoviesProps> = async (context) => {
    const {
        genre = '',
        country = '',
        year = '',
        type = '',
        chieurap = '',
        sort = 'latest',
        keyword = '',
        page = '1',
    } = context.query

    const qGenre = typeof genre === 'string' ? genre.trim() : ''
    const qCountry = typeof country === 'string' ? country.trim() : ''
    const qYear = typeof year === 'string' ? year.trim() : ''
    const qType = typeof type === 'string' ? type.trim() : ''
    const qChieurap = typeof chieurap === 'string' ? chieurap.trim() : ''
    const qSort = typeof sort === 'string' ? sort.trim() : 'latest'
    const qKeyword = typeof keyword === 'string' ? keyword.trim() : ''
    const rawPageNum = typeof page === 'string' ? parseInt(page, 10) : 1
    const qPage = Number.isFinite(rawPageNum) && rawPageNum > 0 ? rawPageNum : 1

    const backendUrl =
        process.env.INTERNAL_API_URL ||
        process.env.BACKEND_URL ||
        'http://127.0.0.1:8000'
    const proxySecret =
        process.env.INTERNAL_SYNC_SECRET ||
        process.env.REVALIDATE_SECRET ||
        process.env.INTERNAL_PROXY_SECRET ||
        ''
    const rawForwardedFor = context.req.headers['x-forwarded-for']
    const forwardedFor = Array.isArray(rawForwardedFor)
        ? rawForwardedFor.join(', ')
        : (rawForwardedFor as string) || context.req.socket?.remoteAddress || ''
    const ssrHeaders: Record<string, string> = {
        Accept: 'application/json',
        ...(proxySecret ? { 'X-Internal-Proxy-Secret': proxySecret } : {}),
        ...(forwardedFor ? { 'X-Forwarded-For': forwardedFor } : {}),
        ...getInternalProxyHeaders(context.req),
    }

    const params = new URLSearchParams()
    if (qGenre) params.set('genre', qGenre)
    if (qCountry) params.set('country', qCountry)
    if (qYear) params.set('year', qYear)
    if (qType) params.set('type', qType)
    if (qChieurap) params.set('chieurap', qChieurap)
    if (qSort) params.set('sort', qSort)
    if (qKeyword) params.set('keyword', qKeyword)
    params.set('page', String(qPage))

    let initialMovies: any[] = []
    let initialTotalPages = 1
    let initialTotalCount = 0
    let initialError: string | null = null

    try {
        const controller = new AbortController()
        const timeoutId = setTimeout(() => controller.abort(), 6000)
        const res = await fetch(
            `${backendUrl}/api/movies/filter/?${params.toString()}`,
            {
                signal: controller.signal as any,
                headers: ssrHeaders,
            }
        )
        clearTimeout(timeoutId)
        if (res.ok) {
            const data = await res.json()
            const dataObj = data || {}
            initialMovies = Array.isArray(dataObj)
                ? dataObj
                : dataObj.movies || dataObj.results || []
            initialTotalPages =
                Number(dataObj.pages) ||
                Math.ceil((dataObj.total || dataObj.count || initialMovies.length) / 24) ||
                1
            initialTotalCount =
                dataObj.total !== undefined
                    ? dataObj.total
                    : dataObj.count !== undefined
                    ? dataObj.count
                    : initialMovies.length
        } else {
            if (res.status >= 500) {
                initialError =
                    'Máy chủ đang khởi động dữ liệu, vui lòng bấm Thử Lại sau giây lát...'
            }
        }
    } catch {
        initialError = 'Không thể kết nối máy chủ dữ liệu.'
    }

    if (context.res) {
        context.res.setHeader(
            'Cache-Control',
            initialError
                ? 'no-store, no-cache, must-revalidate, max-age=0'
                : 'public, s-maxage=60, stale-while-revalidate=600'
        )
    }

    return {
        props: {
            initialMovies,
            initialTotalPages,
            initialTotalCount,
            initialFilters: {
                genre: qGenre,
                country: qCountry,
                year: qYear,
                type: qType,
                chieurap: qChieurap,
                sort: qSort,
                keyword: qKeyword,
                page: qPage,
            },
            initialError,
        },
    }
}

export default FilterMoviesPage
