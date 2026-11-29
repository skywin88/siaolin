import React, {
    FunctionComponent,
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
} from 'react'
import { motion, LayoutGroup } from 'framer-motion'
import { useSelector } from 'react-redux'
import Link from 'next/link'
import Head from 'next/head'

import { listMovies, MovieListState } from 'reducers/movie'
import { ReduxState } from 'store'
import { useAppDispatch } from 'hooks'
import { Movie as IMovie } from 'interfaces'
import { baseUrl, useSiteConfig } from 'utils'
import { parseHeroVideoSource } from 'utils/heroVideo'
import { cdnStreamUrl } from 'lib/cdn'

import { Meta, Message, Paginate, SkeletonGrid, PortalSelect, SelectOption } from 'components/shared'
import AdSlot from 'components/shared/AdSlot'
import { MovieCard, TopMovie } from 'components/movie'
import {
    LandscapeSplitSection,
    PortraitCarouselSection,
    Top10RankSection,
    MidPagePromoBanner,
    DynamicSpotlightSection,
    DynamicCommunityRankingSection,
} from './DashboardSections'
import { ContinueWatchingShelf } from './ContinueWatchingShelf'
import {
    CrownIcon,
    FlameIcon,
    ChevronRightIcon,
    SlidersIcon,
} from 'components/core/Icons'

export interface CuratedDashboardData {
    rotationSlot?: number
    hero: IMovie[]
    hero_banners?: {
        settings?: any
        items?: any[]
    }
    recent_reviews?: any[]
    korean: IMovie[]
    chinese: IMovie[]
    thai: IMovie[]
    usUk: IMovie[]
    bilingualLatest: IMovie[]
    cinemaLatest: IMovie[]
    vietnamese: IMovie[]
    horror: IMovie[]
    japanese: IMovie[]
    seriesCompleted: IMovie[]
    action: IMovie[]
    mystery: IMovie[]
    hongKong: IMovie[]
    top10Today: IMovie[]
}

export interface HomeProps {
    keyword?: string
    pageNumber?: number
    initialCuratedData?: CuratedDashboardData | null
    initialHeroData?: {
        settings?: any
        items?: any[]
    } | null
    initialError?: string | null
    canonical?: string
    canonicalUrl?: string
}

export interface ExploreCategoryPill {
    id: string
    label: string
    query: string
}

const EMPTY_MOVIES: IMovie[] = []

export function hasAnyCuratedMovies(data?: CuratedDashboardData | null): boolean {
    if (!data) return false
    const arrays: Array<IMovie[] | undefined> = [
        data.hero,
        data.bilingualLatest,
        data.cinemaLatest,
        data.top10Today,
        data.korean,
        data.chinese,
        data.thai,
        data.vietnamese,
        data.usUk,
        data.japanese,
        data.seriesCompleted,
        data.horror,
        data.action,
        data.mystery,
        data.hongKong,
    ]
    return arrays.some((arr) => Array.isArray(arr) && arr.length > 0)
}

const DEFAULT_EXPLORE_CATEGORY_PILLS: ExploreCategoryPill[] = [
    { id: 'discover', label: 'Phim Mới Cập Nhật', query: '' },
    { id: 'series', label: 'Phim Bộ', query: 'type=series' },
    { id: 'single', label: 'Phim Lẻ', query: 'type=single' },
    { id: 'action', label: 'Hành Động', query: 'genre=Hành Động' },
    { id: 'scifi', label: 'Viễn Tưởng', query: 'genre=Viễn Tưởng' },
]

const HOME_SORT_OPTIONS: SelectOption[] = [
    { value: 'latest', label: 'Mới cập nhật' },
    { value: 'rating', label: 'Điểm đánh giá' },
    { value: 'views', label: 'Xem nhiều nhất' },
]

/**
 * Mounts heavy below-the-fold dynamic sections (Spotlight, CommunityRanking)
 * only once they scroll near the viewport, preventing duplicate taxonomy/ranking API bursts on initial paint.
 */
export const LazySectionOnVisible: FunctionComponent<{
    minHeightClass?: string
    children: React.ReactNode
}> = ({ minHeightClass = 'min-h-[260px]', children }) => {
    const sentinelRef = useRef<HTMLDivElement | null>(null)
    const [visible, setVisible] = useState(false)

    useEffect(() => {
        if (visible) return undefined
        if (typeof IntersectionObserver === 'undefined') {
            setVisible(true)
            return undefined
        }
        const el = sentinelRef.current
        if (!el) return undefined

        const observer = new IntersectionObserver(
            (entries) => {
                if (entries.some((entry) => entry.isIntersecting)) {
                    setVisible(true)
                    observer.disconnect()
                }
            },
            { rootMargin: '450px 0px' }
        )
        observer.observe(el)
        return () => observer.disconnect()
    }, [visible])

    if (visible) {
        return <>{children}</>
    }
    return <div ref={sentinelRef} className={minHeightClass} aria-hidden="true" />
}

const HomeComponent: FunctionComponent<HomeProps> = ({
    keyword = '',
    pageNumber = 1,
    initialCuratedData = null,
    initialHeroData = null,
    initialError = null,
    canonical,
    canonicalUrl,
}) => {
    const { config: siteConfig } = useSiteConfig()
    const canonicalTarget =
        canonicalUrl ||
        canonical ||
        (typeof window !== 'undefined' ? `${window.location.origin}/phimhay` : '/phimhay')

    const explorePills = useMemo<ExploreCategoryPill[]>(() => {
        if (Array.isArray(siteConfig.explore_pills) && siteConfig.explore_pills.length > 0) {
            return siteConfig.explore_pills.map((p: any) => {
                const query =
                    p.query || (p.href && p.href.includes('?') ? p.href.split('?')[1] : '')
                return {
                    id: String(p.id || p.label || ''),
                    label: String(p.label || ''),
                    query: query || '',
                }
            })
        }
        return DEFAULT_EXPLORE_CATEGORY_PILLS
    }, [siteConfig.explore_pills])

    const dispatch = useAppDispatch()
    const movieList = useSelector((state: ReduxState) => state.movieList as MovieListState)
    const { loading, movies, error, page, pages } = movieList

    const [curatedData, setCuratedData] = useState<CuratedDashboardData | null>(
        initialCuratedData || null
    )
    const [curatedLoading, setCuratedLoading] = useState<boolean>(
        () => !keyword && pageNumber === 1 && !hasAnyCuratedMovies(initialCuratedData) && !initialError
    )
    const [curatedError, setCuratedError] = useState<string | null>(() =>
        !hasAnyCuratedMovies(initialCuratedData) ? initialError || null : null
    )

    const lastFetchRef = useRef<number>(initialCuratedData ? Date.now() : 0)
    const curatedAbortRef = useRef<AbortController | null>(null)
    const exploreAbortRef = useRef<AbortController | null>(null)
    const moviesRef = useRef<IMovie[] | undefined>(movies)
    const curatedDataRef = useRef<CuratedDashboardData | null>(curatedData)
    moviesRef.current = movies
    curatedDataRef.current = curatedData

    // Interactive Explore & Filter state
    const [activeCategory, setActiveCategory] = useState<string>(() => explorePills[0]?.id || 'discover')

    useEffect(() => {
        if (explorePills.length > 0 && !explorePills.some((p) => p.id === activeCategory)) {
            setActiveCategory(explorePills[0].id)
        }
    }, [explorePills, activeCategory])

    const [sortBy, setSortBy] = useState<'latest' | 'rating' | 'views'>('latest')
    const [exploreMovies, setExploreMovies] = useState<IMovie[]>(() => {
        const seed =
            initialCuratedData?.bilingualLatest && initialCuratedData.bilingualLatest.length > 0
                ? initialCuratedData.bilingualLatest
                : initialCuratedData?.cinemaLatest || []
        return seed.slice(0, 12)
    })
    const [explorePage, setExplorePage] = useState<number>(1)
    const [exploreHasMore, setExploreHasMore] = useState<boolean>(true)
    const [loadingExplore, setLoadingExplore] = useState<boolean>(false)
    const [exploreError, setExploreError] = useState<string | null>(null)
    const [isHeroVideoPlaying, setIsHeroVideoPlaying] = useState<boolean>(false)

    useEffect(() => {
        if (keyword || pageNumber > 1 || !hasAnyCuratedMovies(initialCuratedData)) {
            dispatch(listMovies({ keyword, pageNumber }))
        }
    }, [dispatch, keyword, pageNumber, initialCuratedData])

    // Curated data fetching with error handling
    const fetchCuratedData = useCallback(async (isInitial = false, forceRefresh = false) => {
        if (curatedAbortRef.current) {
            curatedAbortRef.current.abort()
        }
        const controller = new AbortController()
        curatedAbortRef.current = controller
        const { signal } = controller

        lastFetchRef.current = Date.now()
        if (isInitial) {
            setCuratedLoading(true)
            setCuratedError(null)
        }

        const url = forceRefresh
            ? `${baseUrl}/api/movies/dashboard-curated/?refresh=1`
            : `${baseUrl}/api/movies/dashboard-curated/`

        try {
            const res = await fetch(url, { signal, cache: 'no-store' })
            if (!res.ok) {
                throw new Error(`HTTP ${res.status}`)
            }
            const data: CuratedDashboardData = await res.json()
            if (signal.aborted) return
            if (data) {
                setCuratedData(data)
                setCuratedError(null)
            }
        } catch (err: any) {
            if (err?.name === 'AbortError' || signal.aborted) return
            if (isInitial) {
                setCuratedError(
                    'Không thể tải danh sách phim từ máy chủ. Vui lòng kiểm tra kết nối Backend/Database hoặc thử lại.'
                )
            }
        } finally {
            if (curatedAbortRef.current === controller) {
                curatedAbortRef.current = null
                if (isInitial) {
                    setCuratedLoading(false)
                }
            }
        }
    }, [])

    // Hydrate client when SSR did not supply curated movies, with background rotation
    useEffect(() => {
        if (keyword) return

        const currentSlot = Math.floor(Date.now() / 180000)
        if (!hasAnyCuratedMovies(initialCuratedData)) {
            fetchCuratedData(true)
        } else if (
            (initialCuratedData as any)?.rotationSlot !== undefined &&
            (initialCuratedData as any)?.rotationSlot !== currentSlot
        ) {
            fetchCuratedData(false, false)
        }

        const ROTATION_INTERVAL_MS = 180 * 1000
        const intervalId = setInterval(() => {
            if (typeof document === 'undefined' || document.visibilityState === 'visible') {
                fetchCuratedData(false, true)
            }
        }, ROTATION_INTERVAL_MS)

        const handleVisibilityChange = () => {
            if (
                document.visibilityState === 'visible' &&
                Date.now() - lastFetchRef.current > 180000
            ) {
                fetchCuratedData(false, true)
            }
        }
        document.addEventListener('visibilitychange', handleVisibilityChange)

        return () => {
            clearInterval(intervalId)
            document.removeEventListener('visibilitychange', handleVisibilityChange)
            if (curatedAbortRef.current) {
                curatedAbortRef.current.abort()
                curatedAbortRef.current = null
            }
        }
    }, [keyword, fetchCuratedData, initialCuratedData])

    // Interactive Explore Grid fetch
    const fetchExploreGrid = useCallback(
        async (
            categoryId: string,
            sortOption: 'latest' | 'rating' | 'views',
            targetPage: number,
            append = false
        ) => {
            if (exploreAbortRef.current) {
                exploreAbortRef.current.abort()
            }
            const controller = new AbortController()
            exploreAbortRef.current = controller
            const { signal } = controller

            setLoadingExplore(true)
            setExploreError(null)
            try {
                const pill = explorePills.find((p) => p.id === categoryId)
                const params = new URLSearchParams(pill?.query || '')
                if (!params.has('sort') || sortOption !== 'latest') {
                    params.set('sort', sortOption)
                }
                params.set('page', String(targetPage))

                const res = await fetch(`${baseUrl}/api/movies/filter/?${params.toString()}`, {
                    signal,
                    cache: 'no-store',
                })
                if (signal.aborted) return
                if (res.ok) {
                    const data = await res.json()
                    if (signal.aborted) return
                    const list: IMovie[] = Array.isArray(data) ? data : data.movies || []
                    setExploreMovies((prev) => {
                        if (!append) return list
                        const seen = new Set(prev.map((m) => String(m._id)))
                        const uniqueNext = list.filter((m) => !seen.has(String(m._id)))
                        return [...prev, ...uniqueNext]
                    })
                    const totalPages = data.pages || 10
                    setExploreHasMore(targetPage < totalPages && list.length > 0)
                    setExploreError(null)
                } else {
                    if (!append) {
                        setExploreMovies([])
                        setExploreHasMore(false)
                    }
                    setExploreError('Không thể tải danh sách phim khám phá. Vui lòng thử lại.')
                }
            } catch (err: any) {
                if (err?.name === 'AbortError' || signal.aborted) return
                if (!append) {
                    setExploreMovies([])
                    setExploreHasMore(false)
                }
                setExploreError(
                    'Không thể kết nối đến máy chủ để tải danh sách phim. Vui lòng thử lại.'
                )
            } finally {
                if (exploreAbortRef.current === controller) {
                    exploreAbortRef.current = null
                    setLoadingExplore(false)
                }
            }
        },
        [explorePills]
    )

    // Single source of truth for page 1 explore grid when category/sort/keyword changes
    useEffect(() => {
        if (!keyword) {
            const currentMovies = moviesRef.current
            const currentCurated = curatedDataRef.current
            const isDefaultDiscover = activeCategory === 'discover' && sortBy === 'latest'
            const defaultPool = isDefaultDiscover
                ? currentCurated?.bilingualLatest && currentCurated.bilingualLatest.length > 0
                    ? currentCurated.bilingualLatest
                    : currentCurated?.cinemaLatest && currentCurated.cinemaLatest.length > 0
                    ? currentCurated.cinemaLatest
                    : currentMovies && currentMovies.length > 0
                    ? currentMovies
                    : []
                : []

            if (isDefaultDiscover && defaultPool.length > 0) {
                if (exploreAbortRef.current) {
                    exploreAbortRef.current.abort()
                    exploreAbortRef.current = null
                    setLoadingExplore(false)
                }
                setExploreMovies(defaultPool.slice(0, 12))
                setExploreHasMore(true)
                setExploreError(null)
            } else {
                fetchExploreGrid(activeCategory, sortBy, 1, false)
            }
        }

        return () => {
            if (exploreAbortRef.current) {
                exploreAbortRef.current.abort()
                exploreAbortRef.current = null
            }
        }
    }, [activeCategory, sortBy, keyword, fetchExploreGrid])

    const handleSelectCategory = (id: string) => {
        setActiveCategory(id)
        setExplorePage(1)
    }

    const handleChangeSort = (newSort: 'latest' | 'rating' | 'views') => {
        setSortBy(newSort)
        setExplorePage(1)
    }

    const handleLoadMoreExplore = () => {
        if (loadingExplore) return
        const nextPage = explorePage + 1
        setExplorePage(nextPage)
        fetchExploreGrid(activeCategory, sortBy, nextPage, true)
    }

    const isCuratedHome = !keyword && pageNumber === 1
    const hasCuratedMovies = hasAnyCuratedMovies(curatedData)
    const hasHeroContent = Boolean(
        (initialHeroData?.items && initialHeroData.items.length > 0) ||
            (curatedData?.hero_banners?.items && curatedData.hero_banners.items.length > 0) ||
            (curatedData?.hero && curatedData.hero.length > 0)
    )

    const handleRetryCurated = () => {
        fetchCuratedData(true, false)
        if (keyword || pageNumber > 1) {
            dispatch(listMovies({ keyword, pageNumber }))
        }
    }

    // Above-the-fold first row ("Mới ra mắt")
    const hasBilingual = Boolean(
        curatedData?.bilingualLatest && curatedData.bilingualLatest.length > 0
    )
    const hasCinema = Boolean(
        curatedData?.cinemaLatest && curatedData.cinemaLatest.length > 0
    )

    const newlyReleasedMovies: IMovie[] = useMemo(() => {
        if (hasBilingual) return curatedData!.bilingualLatest
        if (hasCinema) return curatedData!.cinemaLatest
        if (curatedData?.hero && curatedData.hero.length > 0) return curatedData.hero
        if (curatedData?.top10Today && curatedData.top10Today.length > 0)
            return curatedData.top10Today
        if (movies && movies.length > 0) return movies
        if (exploreMovies && exploreMovies.length > 0) return exploreMovies
        return EMPTY_MOVIES
    }, [hasBilingual, hasCinema, curatedData, movies, exploreMovies])

    // Avoid showing the exact same cinemaLatest array twice when bilingualLatest was empty
    const cinemaFeaturedMovies: IMovie[] = useMemo(
        () => (hasBilingual ? curatedData?.cinemaLatest || EMPTY_MOVIES : EMPTY_MOVIES),
        [hasBilingual, curatedData]
    )

    const isDefaultDiscoverGrid = activeCategory === 'discover' && sortBy === 'latest'
    const displayedExploreMovies =
        exploreMovies.length > 0
            ? exploreMovies
            : isDefaultDiscoverGrid && !exploreError
            ? (curatedData?.bilingualLatest || movies || []).slice(0, 12)
            : EMPTY_MOVIES

    const siteName = siteConfig.site_name || 'MeoPhim'
    const siteTitle =
        siteConfig.site_title ||
        `${siteName} - Web Xem Phim Online Miễn Phí Full HD | Phim Chiếu Rạp & Phim Bộ Mới Nhất`

    const firstHeroVideoHints = useMemo(() => {
        const heroItems = initialHeroData?.items || curatedData?.hero_banners?.items
        const firstItem =
            Array.isArray(heroItems) && heroItems.length > 0
                ? heroItems[0]
                : Array.isArray(curatedData?.hero) && curatedData.hero.length > 0
                ? curatedData.hero[0]
                : null
        if (!firstItem) {
            return { preloadVideoHref: '', preconnectOrigin: '' }
        }
        const movieObj = (firstItem as any).movie || {}
        const candidates = [
            (firstItem as any).hero_video_desktop_url,
            movieObj.hero_video_desktop_url,
            (firstItem as any).resolved_video_url,
            (firstItem as any).video_url,
            movieObj.resolved_video_url,
            movieObj.video_url,
            (firstItem as any).preview_video_url,
            (firstItem as any).teaser_url,
            movieObj.preview_video_url,
            (firstItem as any).hero_video_source_url,
            (firstItem as any).trailer_url,
            movieObj.trailer_url,
        ]
        for (const raw of candidates) {
            if (!raw || typeof raw !== 'string') continue
            const parsed = parseHeroVideoSource(raw)
            if (!parsed || (parsed.kind !== 'video' && parsed.kind !== 'hls')) continue
            const resolvedUrl = cdnStreamUrl(parsed.url)
            if (!resolvedUrl) continue
            let preconnectOrigin = ''
            if (/^https?:\/\//i.test(resolvedUrl)) {
                try {
                    preconnectOrigin = new URL(resolvedUrl).origin
                } catch {
                    preconnectOrigin = ''
                }
            }
            return {
                preloadVideoHref: parsed.kind === 'video' ? resolvedUrl : '',
                preconnectOrigin,
            }
        }
        return { preloadVideoHref: '', preconnectOrigin: '' }
    }, [initialHeroData, curatedData])

    return (
        <div className="bg-transparent min-h-screen text-white pb-14 w-full">
            <Meta
                title={siteTitle}
                description={
                    siteConfig.site_slogan ||
                    `${siteName} - Nền tảng xem phim trực tuyến hàng đầu Việt Nam. Hơn 30.000 bộ phim chiếu rạp, phim bộ Hàn Quốc, Trung Quốc, Âu Mỹ Vietsub + Thuyết Minh cập nhật nhanh nhất.`
                }
                keywords={`xem phim online, phim moi, phim chieu rap, ${siteName.toLowerCase()}, phim bo, phim thuyet minh, phim vietsub, phim full hd`}
                canonical={canonicalTarget}
                type="website"
            />
            {(firstHeroVideoHints.preconnectOrigin || firstHeroVideoHints.preloadVideoHref) && (
                <Head>
                    {firstHeroVideoHints.preconnectOrigin && (
                        <link
                            rel="preconnect"
                            href={firstHeroVideoHints.preconnectOrigin}
                            crossOrigin="anonymous"
                        />
                    )}
                    {firstHeroVideoHints.preloadVideoHref && (
                        <link
                            rel="preload"
                            as="video"
                            href={firstHeroVideoHints.preloadVideoHref}
                        />
                    )}
                </Head>
            )}

            {/* 1. FULL-BLEED CINEMATIC HERO */}
            {!keyword && (
                <TopMovie
                    featuredMovies={curatedData?.hero}
                    initialHeroData={initialHeroData || curatedData?.hero_banners || null}
                    onVideoPlayingChange={setIsHeroVideoPlaying}
                />
            )}

            {/* 2. UNIFIED CONTENT CONTAINER */}
            <div
                className={`w-full max-w-[1640px] mx-auto px-5 sm:px-8 lg:px-12 relative z-20 ${
                    keyword ? 'pt-[84px]' : ''
                }`}
            >
                {isCuratedHome ? (
                    curatedLoading && !hasCuratedMovies ? (
                        <div className={hasHeroContent ? 'py-8 md:py-10' : 'pt-28 pb-10'}>
                            <div className="mb-5 flex items-center gap-3">
                                <div className="h-6 w-48 rounded-lg bg-white/10 animate-pulse" />
                                <div className="h-4 w-32 rounded-lg bg-white/5 animate-pulse" />
                            </div>
                            <SkeletonGrid count={12} />
                        </div>
                    ) : (curatedError || error) && !hasCuratedMovies ? (
                        <div className={hasHeroContent ? 'py-10 md:py-14' : 'pt-28 pb-12'}>
                            <div className="max-w-xl mx-auto rounded-2xl bg-[var(--bg-surface,#181A20)] border border-[var(--border-subtle,rgba(255,255,255,0.1))] p-8 sm:p-10 text-center shadow-2xl">
                                <div className="w-12 h-12 rounded-full bg-red-500/15 border border-red-500/30 text-red-400 flex items-center justify-center mx-auto mb-4">
                                    <svg
                                        width="22"
                                        height="22"
                                        viewBox="0 0 24 24"
                                        fill="none"
                                        stroke="currentColor"
                                        strokeWidth="2"
                                        strokeLinecap="round"
                                        strokeLinejoin="round"
                                        aria-hidden="true"
                                    >
                                        <circle cx="12" cy="12" r="10" />
                                        <line x1="12" y1="8" x2="12" y2="12" />
                                        <line x1="12" y1="16" x2="12.01" y2="16" />
                                    </svg>
                                </div>
                                <h2 className="text-lg sm:text-xl font-bold text-white mb-2">
                                    Không thể tải danh sách phim
                                </h2>
                                <p className="text-sm text-gray-400 leading-relaxed mb-6">
                                    {curatedError ||
                                        error ||
                                        'Không thể tải danh sách phim từ máy chủ. Vui lòng kiểm tra kết nối Backend/Database hoặc thử lại.'}
                                </p>
                                <button
                                    type="button"
                                    onClick={handleRetryCurated}
                                    className="px-6 py-2.5 rounded-full bg-white text-[#0D0E12] hover:bg-white/90 font-semibold text-sm transition-colors shadow-lg cursor-pointer"
                                >
                                    Thử tải lại
                                </button>
                            </div>
                        </div>
                    ) : (
                        <>
                            {/* ABOVE-THE-FOLD FIRST ROW: "Mới ra mắt" directly overlapping Hero bottom fade */}
                            <LandscapeSplitSection
                                title="Mới ra mắt"
                                subtitleLink="/loc-phim?sort=latest"
                                movies={newlyReleasedMovies}
                                overlapHero={hasHeroContent}
                                isHeroVideoPlaying={isHeroVideoPlaying}
                                badgeRibbon="MỚI"
                            />

                            {/* CONTINUE WATCHING SHELF */}
                            <ContinueWatchingShelf />

                            {/* HEADER AD SLOT */}
                            <AdSlot position="header_banner" />

                            {/* SPONSOR STRIP */}
                            <AdSlot position="sponsor_strip" />

                            {/* TOP 10 TRENDING */}
                            <Top10RankSection
                                title="Top 10 Phim Thịnh Hành Hôm Nay"
                                subtitleLink="/loc-phim?sort=views"
                                movies={curatedData?.top10Today || EMPTY_MOVIES}
                            />

                            {/* CINEMA FEATURED 16:9 ROW */}
                            <LandscapeSplitSection
                                title="Phim Chiếu Rạp Đặc Sắc"
                                subtitleLink="/loc-phim?type=single&sort=latest"
                                movies={cinemaFeaturedMovies}
                                badgeRibbon="HOT"
                            />

                            {/* REMAINING CURATED OTT RAILS */}
                            <LazySectionOnVisible minHeightClass="min-h-[300px]">
                                <LandscapeSplitSection
                                    title="Điện Ảnh Hàn Quốc"
                                    subtitleLink="/loc-phim?country=Hàn Quốc"
                                    movies={curatedData?.korean || EMPTY_MOVIES}
                                />
                            </LazySectionOnVisible>

                            {/* Native In-Feed Sponsored Spotlight */}
                            <AdSlot position="native_infeed" />

                            {/* DYNAMIC SPOTLIGHT SHOWCASE SECTION */}
                            <LazySectionOnVisible minHeightClass="min-h-[320px]">
                                <DynamicSpotlightSection
                                    movies={curatedData?.hero || cinemaFeaturedMovies}
                                />
                            </LazySectionOnVisible>

                            <LazySectionOnVisible minHeightClass="min-h-[300px]">
                                <LandscapeSplitSection
                                    title="Mọt Phim Hoa Ngữ"
                                    subtitleLink="/loc-phim?country=Trung Quốc"
                                    movies={curatedData?.chinese || EMPTY_MOVIES}
                                />
                            </LazySectionOnVisible>

                            <LazySectionOnVisible minHeightClass="min-h-[300px]">
                                <LandscapeSplitSection
                                    title="Dấu Ấn Điện Ảnh Việt"
                                    subtitleLink="/loc-phim?country=Việt Nam"
                                    movies={curatedData?.vietnamese || EMPTY_MOVIES}
                                    badgeRibbon="HOT"
                                />
                            </LazySectionOnVisible>

                            <LazySectionOnVisible minHeightClass="min-h-[300px]">
                                <LandscapeSplitSection
                                    title="Anime & Hoạt Hình Đỉnh Cao"
                                    subtitleLink="/loc-phim?country=Nhật Bản"
                                    movies={curatedData?.japanese || EMPTY_MOVIES}
                                />
                            </LazySectionOnVisible>

                            <LazySectionOnVisible minHeightClass="min-h-[300px]">
                                <LandscapeSplitSection
                                    title="Phim US-UK Mới"
                                    subtitleLink="/loc-phim?country=Âu Mỹ"
                                    movies={curatedData?.usUk || EMPTY_MOVIES}
                                />
                            </LazySectionOnVisible>

                            <LazySectionOnVisible minHeightClass="min-h-[300px]">
                                <LandscapeSplitSection
                                    title="Thiên Đường Phim Thái"
                                    subtitleLink="/loc-phim?country=Thái Lan"
                                    movies={curatedData?.thai || EMPTY_MOVIES}
                                />
                            </LazySectionOnVisible>

                            <LazySectionOnVisible minHeightClass="min-h-[300px]">
                                <LandscapeSplitSection
                                    title="Phim Bộ Đã Hoàn Thành"
                                    subtitleLink="/loc-phim?type=series"
                                    movies={curatedData?.seriesCompleted || EMPTY_MOVIES}
                                />
                            </LazySectionOnVisible>

                            <LazySectionOnVisible minHeightClass="min-h-[300px]">
                                <LandscapeSplitSection
                                    title="Hành Động Nghẹt Thở"
                                    subtitleLink="/loc-phim?genre=Hành Động"
                                    movies={curatedData?.action || EMPTY_MOVIES}
                                />
                            </LazySectionOnVisible>

                            <LazySectionOnVisible minHeightClass="min-h-[300px]">
                                <LandscapeSplitSection
                                    title="Đêm Kinh Hoàng"
                                    subtitleLink="/loc-phim?genre=Kinh Dị"
                                    movies={curatedData?.horror || EMPTY_MOVIES}
                                />
                            </LazySectionOnVisible>

                            <LazySectionOnVisible minHeightClass="min-h-[300px]">
                                <LandscapeSplitSection
                                    title="Trinh Thám & Bí Ẩn"
                                    subtitleLink="/loc-phim?genre=Bí Ẩn"
                                    movies={curatedData?.mystery || EMPTY_MOVIES}
                                />
                            </LazySectionOnVisible>

                            <LazySectionOnVisible minHeightClass="min-h-[300px]">
                                <LandscapeSplitSection
                                    title="Tinh Hoa Điện Ảnh Hồng Kông"
                                    subtitleLink="/loc-phim?country=Hồng Kông"
                                    movies={curatedData?.hongKong || EMPTY_MOVIES}
                                />
                            </LazySectionOnVisible>

                            {/* DYNAMIC COMMUNITY & RANKING BENTO SECTION (Deferred until near viewport) */}
                            <LazySectionOnVisible minHeightClass="min-h-[380px]">
                                <DynamicCommunityRankingSection
                                    fallbackMovies={newlyReleasedMovies}
                                    recentReviews={curatedData?.recent_reviews}
                                />
                            </LazySectionOnVisible>
                        </>
                    )
                ) : (
                    /* FILTERED CATALOG GRID (When searching or paginating) */
                    <div className="mb-10 md:mb-12 pt-4">
                        {!keyword && <ContinueWatchingShelf />}
                        <AdSlot position="header_banner" />

                        <div className="mb-6 flex items-center gap-3 pb-3 border-b border-white/10">
                            <div className="w-9 h-9 rounded-lg bg-[var(--bg-surface,#181A20)] border border-white/15 text-white flex items-center justify-center shrink-0">
                                {keyword ? (
                                    <svg
                                        width="16"
                                        height="16"
                                        viewBox="0 0 24 24"
                                        fill="none"
                                        stroke="currentColor"
                                        strokeWidth="2"
                                        strokeLinecap="round"
                                        strokeLinejoin="round"
                                        aria-hidden="true"
                                    >
                                        <rect x="3" y="3" width="7" height="7" />
                                        <rect x="14" y="3" width="7" height="7" />
                                        <rect x="14" y="14" width="7" height="7" />
                                        <rect x="3" y="14" width="7" height="7" />
                                    </svg>
                                ) : (
                                    <FlameIcon size={17} />
                                )}
                            </div>
                            <div>
                                <h2 className="text-xl md:text-2xl font-bold text-white tracking-tight">
                                    {keyword
                                        ? `Kết quả tìm kiếm: "${keyword}"`
                                        : `Danh sách phim (Trang ${pageNumber})`}
                                </h2>
                                <p className="text-xs text-gray-400">
                                    Hiển thị phim chất lượng cao, phụ đề chuẩn Vietsub.
                                </p>
                            </div>
                        </div>

                        {loading ? (
                            <div className="py-4">
                                <SkeletonGrid count={12} />
                            </div>
                        ) : error ? (
                            <div className="py-12">
                                <Message>{error}</Message>
                            </div>
                        ) : !movies || movies.length === 0 ? (
                            <div className="text-center py-16 bg-[var(--bg-surface,#181A20)] rounded-xl border border-[var(--border-subtle,rgba(255,255,255,0.1))]">
                                <div className="w-12 h-12 rounded-full bg-white/10 text-white/70 flex items-center justify-center mx-auto mb-3">
                                    <CrownIcon size={22} />
                                </div>
                                <p className="text-gray-400 text-sm">
                                    Chưa có phim phù hợp với từ khóa tìm kiếm này.
                                </p>
                            </div>
                        ) : (
                            <>
                                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3.5 sm:gap-4 md:gap-5">
                                    {movies.map((movie) => (
                                        <MovieCard key={movie._id} movie={movie} variant="landscape" />
                                    ))}
                                </div>

                                <div className="mt-10 flex justify-center">
                                    <Paginate pages={pages} page={page} keyword={keyword} />
                                </div>
                            </>
                        )}
                    </div>
                )}

                {/* INTERACTIVE CATEGORY EXPLORE GRID */}
                {!keyword && (
                    <section className="mb-10 md:mb-12 rail-cv">
                        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 mb-5">
                            {/* Category Filter Pills — Crisp White Active Pill */}
                            <LayoutGroup id="explore-category-pills">
                                <div className="flex items-center gap-2 overflow-x-auto no-scrollbar pb-1">
                                    {explorePills.map((pill) => {
                                        const isActive = activeCategory === pill.id
                                        return (
                                            <motion.button
                                                key={pill.id}
                                                type="button"
                                                whileTap={{ scale: 0.95 }}
                                                onClick={() => handleSelectCategory(pill.id)}
                                                className={`relative px-4 py-2 rounded-full text-xs sm:text-sm whitespace-nowrap transition-colors duration-200 cursor-pointer ${
                                                    isActive
                                                        ? 'text-[#0D0E12] font-semibold border border-white'
                                                        : 'bg-[var(--bg-surface,#181A20)] hover:bg-[var(--bg-elevated,#22252F)] text-gray-300 hover:text-white font-medium border border-[var(--border-subtle,rgba(255,255,255,0.1))] hover:border-white/25'
                                                }`}
                                            >
                                                {isActive && (
                                                    <motion.span
                                                        layoutId="active-category-pill"
                                                        transition={{
                                                            type: 'spring',
                                                            stiffness: 420,
                                                            damping: 32,
                                                        }}
                                                        className="absolute inset-0 rounded-full bg-white shadow-sm"
                                                    />
                                                )}
                                                <span className="relative z-10">{pill.label}</span>
                                            </motion.button>
                                        )
                                    })}
                                </div>
                            </LayoutGroup>

                            {/* Sort Dropdown (PortalSelect z-[70]) + Advanced Filter Link */}
                            <div className="flex items-center gap-2.5 self-start lg:self-auto">
                                <PortalSelect
                                    value={sortBy}
                                    options={HOME_SORT_OPTIONS}
                                    onChange={(val) =>
                                        handleChangeSort(
                                            val as 'latest' | 'rating' | 'views'
                                        )
                                    }
                                    className="w-36 sm:w-40"
                                    buttonClassName="!h-9 !rounded-full !bg-[var(--bg-surface,#181A20)] hover:!bg-[var(--bg-elevated,#22252F)] !border-white/10 hover:!border-white/25 !font-semibold !px-3.5"
                                    ariaLabel="Sắp xếp phim"
                                />

                                <Link href="/loc-phim">
                                    <a className="bg-[var(--bg-surface,#181A20)] hover:bg-[var(--bg-elevated,#22252F)] px-4 py-2 rounded-full border border-[var(--border-subtle,rgba(255,255,255,0.1))] hover:border-white/30 text-xs font-semibold text-gray-200 hover:text-white inline-flex items-center gap-2 transition-colors">
                                        <SlidersIcon size={13} strokeWidth={2} />
                                        <span>Bộ lọc nâng cao</span>
                                    </a>
                                </Link>
                            </div>
                        </div>

                        {/* Responsive 6-Column Movie Grid */}
                        {loadingExplore && displayedExploreMovies.length === 0 ? (
                            <div className="py-4">
                                <SkeletonGrid count={12} />
                            </div>
                        ) : displayedExploreMovies.length > 0 ? (
                            <>
                                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3.5 sm:gap-4 md:gap-5">
                                    {displayedExploreMovies.map((movie) => (
                                        <MovieCard key={`explore-${movie._id}`} movie={movie} variant="landscape" />
                                    ))}
                                </div>

                                {/* Load More / Explore Full Catalog */}
                                <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
                                    {exploreHasMore && (
                                        <motion.button
                                            type="button"
                                            whileTap={{ scale: 0.95 }}
                                            onClick={handleLoadMoreExplore}
                                            disabled={loadingExplore}
                                            className="px-6 py-2.5 bg-[var(--bg-surface,#181A20)] hover:bg-[var(--bg-elevated,#22252F)] rounded-full border border-white/15 hover:border-white/35 text-xs sm:text-sm font-semibold text-white transition-colors cursor-pointer disabled:opacity-60"
                                        >
                                            {loadingExplore ? 'Đang tải phim...' : 'Xem thêm phim'}
                                        </motion.button>
                                    )}
                                    <Link href="/loc-phim">
                                        <motion.a
                                            whileTap={{ scale: 0.95 }}
                                            className="px-6 py-2.5 bg-white text-[#0D0E12] hover:bg-white/90 rounded-full text-xs sm:text-sm font-semibold inline-flex items-center gap-1.5 transition-colors shadow-lg cursor-pointer"
                                        >
                                            <span>Khám phá kho 30.000+ phim</span>
                                            <ChevronRightIcon size={14} />
                                        </motion.a>
                                    </Link>
                                </div>
                            </>
                        ) : (
                            <div className="rounded-2xl bg-[var(--bg-surface,#181A20)] border border-[var(--border-subtle,rgba(255,255,255,0.1))] py-12 px-6 text-center">
                                {exploreError ? (
                                    <>
                                        <p className="text-sm text-gray-300 mb-4">{exploreError}</p>
                                        <button
                                            type="button"
                                            onClick={() =>
                                                fetchExploreGrid(activeCategory, sortBy, 1, false)
                                            }
                                            className="px-5 py-2 rounded-full bg-white text-[#0D0E12] hover:bg-white/90 text-xs sm:text-sm font-semibold transition-colors shadow-md cursor-pointer"
                                        >
                                            Thử tải lại
                                        </button>
                                    </>
                                ) : (
                                    <p className="text-sm text-gray-400">
                                        Chưa có phim nào trong danh mục này.
                                    </p>
                                )}
                            </div>
                        )}
                    </section>
                )}

                {/* BOTTOM VIP PROMO BANNER */}
                {!keyword && (
                    <MidPagePromoBanner
                        featuredMovie={curatedData?.hero?.[2] || curatedData?.hero?.[0]}
                    />
                )}

                {/* FOOTER AD SLOT */}
                <AdSlot position="footer_banner" className="mt-6" />
            </div>
        </div>
    )
}

export default HomeComponent
