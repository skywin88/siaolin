import React from 'react'
import Link from 'next/link'
import { useRouter } from 'next/router'
import { useSelector } from 'react-redux'
import {
    FaChevronRight,
    FaCompress,
    FaExclamationTriangle,
    FaExpand,
    FaFilm,
    FaHeadphones,
    FaHeart,
    FaLightbulb,
    FaPlay,
    FaServer,
    FaShareAlt,
    FaStepBackward,
    FaStepForward,
    FaSyncAlt,
    FaUsers,
} from 'react-icons/fa'
import type { ReduxState } from 'store'
import WatchTogetherPopover from 'components/watch/WatchTogetherPopover'
import { FALLBACK_POSTER, imageUrl } from 'utils'
import { useSiteConfig } from 'utils/SiteConfigContext'
import { triggerButtonPopunder, PopunderTriggerKey } from 'utils/popunderTrigger'
import { useAds } from 'contexts/AdContext'
import type { Episode } from 'interfaces'
import type { CinemaServerOption } from './MeoPhimCinemaPlayer'

export interface ServerGroupTab {
    key: string
    label: string
    episodes: Episode[]
}

export interface ServerSectionTab {
    id: string
    name: string
    code?: string
    server_type?: string
    display_badge?: string
    priority?: number
    episodeCount: number
    audioGroups: ServerGroupTab[]
}

export interface EpisodeRangeTab {
    label: string
    start: number
    end: number
}

export interface WatchStageProps {
    movie: any
    poster?: string
    backdropImg?: string
    movieYear: string | number
    breadcrumbCategoryLabel: string
    breadcrumbCategoryHref: string
    isSingleMovie: boolean
    isSeriesMovie: boolean
    showPlayer: boolean
    theaterMode: boolean
    lightsOff: boolean
    autoNext: boolean
    isBookmarked: boolean
    hasNoEpisodes: boolean
    isEpisodesSyncing: boolean
    hasTrailer: boolean
    showTrailerNotice: boolean
    activeEpisode: Episode | null
    currentEpisodes: Episode[]
    visibleEpisodes: Episode[]
    episodeRangeTabs: EpisodeRangeTab[]
    activeRangeIndex: number
    serverSections?: ServerSectionTab[]
    activeServerSectionId?: string
    serverGroupTabs: ServerGroupTab[]
    selectedServerGroup: string
    activeEpisodeServers: CinemaServerOption[]
    activeServerId: string
    hasPrevEp: boolean
    hasNextEp: boolean
    watchServerNotice?: string
    playerNode: React.ReactNode
    onPlayMovieDirect: () => void
    onPlayEpisode: (ep: Episode) => void
    onSelectServerSection?: (sectionId: string) => void
    onSelectServerGroup: (groupKey: string) => void
    onSwitchServer: (serverId: string) => void
    onSelectRangeIndex: (idx: number) => void
    onPrevEpisode: () => void
    onNextEpisode: () => void
    onToggleAutoNext: () => void
    onToggleBookmark: () => void
    onShare: () => void
    onToggleLightsOff: () => void
    onToggleTheaterMode: () => void
    onOpenReportModal: () => void
    onOpenTrailerModal: () => void
    onRetryFetchEpisodes: () => void
}

const getEpisodeSeason = (ep?: Episode | null): number => {
    const s = Number(ep?.season)
    return Number.isFinite(s) && s > 0 ? s : 1
}

const isSameEpisode = (a?: Episode | null, b?: Episode | null): boolean => {
    if (!a || !b) return false
    if (a._id && b._id && a._id !== 'main' && b._id !== 'main') {
        return String(a._id) === String(b._id)
    }
    const slugA = String((a as any).slug || '').trim()
    const slugB = String((b as any).slug || '').trim()
    if (slugA && slugB) {
        return slugA === slugB && getEpisodeSeason(a) === getEpisodeSeason(b)
    }
    return getEpisodeSeason(a) === getEpisodeSeason(b) && Number(a.number) === Number(b.number)
}

const WatchStage: React.FC<WatchStageProps> = ({
    movie,
    poster,
    backdropImg,
    movieYear,
    breadcrumbCategoryLabel,
    breadcrumbCategoryHref,
    isSingleMovie,
    showPlayer,
    theaterMode,
    lightsOff,
    autoNext,
    isBookmarked,
    hasNoEpisodes,
    isEpisodesSyncing,
    hasTrailer,
    showTrailerNotice,
    activeEpisode,
    currentEpisodes,
    visibleEpisodes,
    episodeRangeTabs,
    activeRangeIndex,
    serverSections = [],
    activeServerSectionId,
    serverGroupTabs,
    selectedServerGroup,
    activeEpisodeServers,
    activeServerId,
    hasPrevEp,
    hasNextEp,
    watchServerNotice,
    playerNode,
    onPlayMovieDirect,
    onPlayEpisode,
    onSelectServerSection,
    onSelectServerGroup,
    onSwitchServer,
    onSelectRangeIndex,
    onPrevEpisode,
    onNextEpisode,
    onToggleAutoNext,
    onToggleBookmark,
    onShare,
    onToggleLightsOff,
    onToggleTheaterMode,
    onOpenReportModal,
    onOpenTrailerModal,
    onRetryFetchEpisodes,
}) => {
    const router = useRouter()
    const { config: siteConfig } = useSiteConfig()
    const { getAdsForPosition, adsEnabled, isVip, trackImpression, trackClick } = useAds()
    const userInfo = useSelector((state: ReduxState) => state.userLogin?.userInfo)
    const [wtOpen, setWtOpen] = React.useState<boolean>(false)
    const wtPopoverRef = React.useRef<HTMLDivElement>(null)

    React.useEffect(() => {
        if (!wtOpen) return
        const handleOutside = (e: MouseEvent) => {
            const targetNode = e.target as Node
            if (wtPopoverRef.current && !wtPopoverRef.current.contains(targetNode)) {
                setWtOpen(false)
            }
        }
        document.addEventListener('mousedown', handleOutside)
        return () => document.removeEventListener('mousedown', handleOutside)
    }, [wtOpen])

    const wtMovieContext = React.useMemo(
        () => ({
            movie_id: movie?._id ? String(movie._id) : '',
            movie_slug: movie?.slug ? String(movie.slug) : '',
            movie_title: movie?.name ? String(movie.name) : '',
            movie_poster: poster || movie?.poster_url || movie?.thumb_url || '',
            episode_id: activeEpisode?._id ? String(activeEpisode._id) : '',
            episode_name: activeEpisode?.name ? String(activeEpisode.name) : '',
        }),
        [
            movie?._id,
            movie?.slug,
            movie?.name,
            movie?.poster_url,
            movie?.thumb_url,
            poster,
            activeEpisode?._id,
            activeEpisode?.name,
        ]
    )

    const firePopunder = React.useCallback(
        (triggerKey: PopunderTriggerKey) => {
            triggerButtonPopunder({
                triggerKey,
                siteConfig,
                getAdsForPosition,
                adsEnabled,
                isVip,
                pathname: router?.pathname,
                trackImpression,
                trackClick,
            })
        },
        [siteConfig, getAdsForPosition, adsEnabled, isVip, router?.pathname, trackImpression, trackClick]
    )

    const showDesktopRightSidebar = (!isSingleMovie || hasNoEpisodes) && !theaterMode
    const showBelowStagePanel = !isSingleMovie || hasNoEpisodes
    const hasMultipleSeasons = React.useMemo(() => {
        const seasons = new Set<number>()
        currentEpisodes.forEach((ep) => seasons.add(getEpisodeSeason(ep)))
        return seasons.size > 1
    }, [currentEpisodes])

    const floatingServerPills = React.useMemo(() => {
        if (serverSections && serverSections.length > 1 && onSelectServerSection) {
            return serverSections.map((sec) => ({
                id: sec.id,
                label: sec.name,
                display_badge: sec.display_badge,
                isSection: true,
            }))
        }
        return activeEpisodeServers.map((sv) => ({
            id: sv.id,
            label: sv.label,
            display_badge: sv.display_badge,
            isSection: false,
        }))
    }, [serverSections, onSelectServerSection, activeEpisodeServers])

    const handleFloatingServerPillClick = React.useCallback(
        (pill: { id: string; isSection: boolean }) => {
            if (pill.isSection && onSelectServerSection) {
                onSelectServerSection(pill.id)
            } else {
                onSwitchServer(pill.id)
            }
        },
        [onSelectServerSection, onSwitchServer]
    )

    const renderServerSectionTabs = (compact = false) => {
        if (!serverSections || serverSections.length === 0) return null
        if (serverSections.length === 1) {
            const onlySec = serverSections[0]
            return (
                <div
                    data-no-popunder="true"
                    data-server-selector="true"
                    className={`flex flex-wrap items-center gap-1.5 ${compact ? 'mb-2' : 'mb-2.5'}`}
                >
                    <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-white/[0.06] border border-white/[0.1] text-white text-[11px] font-bold">
                        <FaServer className="text-[#FF5500] text-[10px] shrink-0" />
                        <span>{onlySec.name}</span>
                        {onlySec.display_badge && (
                            <span className="px-1.5 py-0.2 rounded bg-amber-500/20 text-amber-300 text-[9px] font-extrabold uppercase">
                                {onlySec.display_badge}
                            </span>
                        )}
                        <span className="text-[10px] text-slate-300 font-semibold">
                            ({onlySec.episodeCount} tập)
                        </span>
                    </span>
                </div>
            )
        }
        return (
            <div
                data-no-popunder="true"
                data-server-selector="true"
                className={`flex flex-wrap items-center gap-1.5 ${
                    compact ? 'pb-2.5 mb-2.5 border-b border-white/[0.06]' : 'pb-3 mb-3 border-b border-white/[0.06]'
                }`}
            >
                <span className="text-[11px] text-slate-400 font-semibold inline-flex items-center gap-1 mr-0.5 shrink-0">
                    <FaServer className="text-[#FF5500] text-[10px]" />
                    <span>Máy chủ:</span>
                </span>
                {serverSections.map((section) => {
                    const isSelected = (activeServerSectionId || serverSections[0]?.id) === section.id
                    return (
                        <button
                            key={section.id}
                            type="button"
                            data-no-popunder="true"
                            data-server-selector="true"
                            onClick={() => {
                                onSelectServerSection?.(section.id)
                            }}
                            className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-[11px] font-bold transition-all cursor-pointer ${
                                isSelected
                                    ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-[0_4px_12px_rgba(255,85,0,0.4)]'
                                    : 'bg-[#1A1A24] hover:bg-[#252534] text-slate-300 hover:text-white border border-white/[0.06]'
                            }`}
                        >
                            <span>{section.name}</span>
                            {section.display_badge && (
                                <span className="px-1.5 py-0.2 rounded bg-black/35 text-[9px] font-extrabold uppercase tracking-wide text-amber-300 border border-white/10">
                                    {section.display_badge}
                                </span>
                            )}
                            <span className="text-[10px] opacity-80">({section.episodeCount} tập)</span>
                        </button>
                    )
                })}
            </div>
        )
    }

    const renderAudioGroupTabs = (compact = false) => {
        const realAudioTabs = serverGroupTabs.filter(
            (group) => Array.isArray(group.episodes) && group.episodes.length > 0
        )
        if (realAudioTabs.length === 0) return null
        if (realAudioTabs.length === 1) {
            return (
                <div
                    data-no-popunder="true"
                    data-server-selector="true"
                    className={`flex items-center gap-1.5 ${compact ? 'mb-2.5' : 'mb-3'}`}
                >
                    <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#FF5500]/15 border border-[#FF5500]/35 text-[#ff9a3c] text-[11px] font-bold">
                        <FaHeadphones className="text-[10px]" />
                        <span>{realAudioTabs[0].label}</span>
                        <span className="text-[10px] opacity-80">({realAudioTabs[0].episodes.length})</span>
                    </span>
                </div>
            )
        }
        return (
            <div
                data-no-popunder="true"
                data-server-selector="true"
                className={`flex flex-wrap items-center gap-1.5 ${compact ? 'pb-2.5 mb-2.5 border-b border-white/[0.06]' : 'pb-3 mb-3 border-b border-white/[0.06]'}`}
            >
                {realAudioTabs.map((group) => {
                    const isSelected = selectedServerGroup === group.key
                    return (
                        <button
                            key={group.key}
                            type="button"
                            data-no-popunder="true"
                            data-server-selector="true"
                            onClick={() => {
                                onSelectServerGroup(group.key)
                            }}
                            className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-[11px] font-bold transition-all cursor-pointer ${
                                isSelected
                                    ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-[0_4px_12px_rgba(255,85,0,0.4)]'
                                    : 'bg-[#1A1A24] hover:bg-[#252534] text-slate-300 hover:text-white border border-white/[0.06]'
                            }`}
                        >
                            <FaHeadphones className="text-[10px] shrink-0" />
                            <span>{group.label}</span>
                            <span className="text-[10px] opacity-75">({group.episodes.length})</span>
                        </button>
                    )
                })}
            </div>
        )
    }

    const renderEmptyStateBox = () => (
        <div
            data-no-popunder="true"
            className="py-6 px-3 text-center space-y-3"
        >
            <div className="w-10 h-10 mx-auto rounded-full bg-white/[0.05] border border-white/10 flex items-center justify-center text-[#FF5500]">
                {isEpisodesSyncing ? (
                    <FaSyncAlt className="text-base animate-spin" />
                ) : (
                    <FaFilm className="text-base" />
                )}
            </div>
            <p className="text-xs font-semibold text-white/90 leading-relaxed">
                {isEpisodesSyncing
                    ? 'Đang đồng bộ danh sách tập từ máy chủ...'
                    : hasTrailer && showTrailerNotice
                    ? 'Phim hiện chỉ có bản Trailer / Sắp khởi chiếu'
                    : 'Phim hiện chưa có nguồn phát khả dụng'}
            </p>
            <div className="flex flex-wrap items-center justify-center gap-2">
                <button
                    type="button"
                    data-no-popunder="true"
                    onClick={onRetryFetchEpisodes}
                    className="px-3.5 py-2 rounded-xl bg-white/[0.08] hover:bg-white/[0.15] text-white text-xs font-bold transition cursor-pointer border border-white/15 inline-flex items-center gap-1.5"
                >
                    <FaSyncAlt className={`text-[11px] ${isEpisodesSyncing ? 'animate-spin' : ''}`} />
                    <span>Thử tải lại tập</span>
                </button>
                {hasTrailer && (
                    <button
                        type="button"
                        data-no-popunder="true"
                        onClick={onOpenTrailerModal}
                        className="px-3.5 py-2 rounded-xl bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white text-xs font-bold shadow-md hover:brightness-110 transition cursor-pointer inline-flex items-center gap-1.5"
                    >
                        <FaFilm className="text-[11px]" />
                        <span>Xem Trailer</span>
                    </button>
                )}
            </div>
        </div>
    )

    return (
        <div className="max-w-[1680px] mx-auto pt-[60px] md:pt-[84px] pb-6 sm:pb-8 px-0 sm:px-6 lg:px-12 xl:px-16 relative z-10">
            {/* Unified Breadcrumb Navigation */}
            <nav className="flex items-center gap-1.5 sm:gap-2 px-3 sm:px-0 pb-2 sm:pb-0 mb-0 sm:mb-4 text-[11px] sm:text-xs text-slate-400 overflow-hidden">
                <Link href="/phimhay">
                    <a className="hover:text-white transition-colors shrink-0">Trang Chủ</a>
                </Link>
                <FaChevronRight className="text-[8px] sm:text-[9px] text-slate-600 shrink-0" />
                <Link href={breadcrumbCategoryHref}>
                    <a className="hover:text-white transition-colors shrink-0">
                        {breadcrumbCategoryLabel}
                    </a>
                </Link>
                <FaChevronRight className="text-[8px] sm:text-[9px] text-slate-600 shrink-0" />
                <span className="text-white font-medium truncate max-w-xs sm:max-w-md">
                    {movie.name}
                </span>
            </nav>

            {/* Cinema Player Stage with Ambient Theater Backlight */}
            <div className="relative isolate w-full">
                {/* Ambient Theater Backlight */}
                <div className="absolute -inset-6 bg-gradient-to-tr from-[#FF5500]/20 via-amber-500/5 to-transparent blur-[110px] -z-10 pointer-events-none transition-opacity duration-700" />

                {/* Smart Unified Responsive Stage Grid: Player, Single Episode List & Single Floating Control Bar */}
                <div
                    className={
                        showDesktopRightSidebar
                            ? 'grid grid-cols-1 lg:grid-cols-[minmax(0,3fr)_minmax(0,1fr)] gap-y-3 sm:gap-y-4 lg:gap-4'
                            : 'grid grid-cols-1 gap-y-3 sm:gap-y-4'
                    }
                >
                    {/* Video Player Stage - Persistent Single Container */}
                    <div
                        data-no-popunder="true"
                        data-player-stage="true"
                        className={`protect-no-select w-full aspect-video sm:rounded-2xl overflow-hidden bg-black shadow-2xl relative border-y sm:border border-white/[0.08] ${
                            showDesktopRightSidebar
                                ? 'col-span-full lg:col-span-1 order-1 lg:order-1'
                                : 'col-span-full order-1 lg:order-1'
                        }`}
                    >
                        {showPlayer && activeEpisode ? (
                            playerNode
                        ) : (
                            <div className="w-full h-full relative overflow-hidden group">
                                <img
                                    src={imageUrl(backdropImg)}
                                    alt={movie.name}
                                    referrerPolicy="no-referrer"
                                    onError={(e: any) => {
                                        const target = e.currentTarget
                                        const fallbackPoster = poster ? imageUrl(poster) : ''
                                        if (
                                            fallbackPoster &&
                                            target.src !== fallbackPoster &&
                                            !target.dataset.triedPoster
                                        ) {
                                            target.dataset.triedPoster = 'true'
                                            target.src = fallbackPoster
                                        } else {
                                            target.src = FALLBACK_POSTER
                                        }
                                    }}
                                    className="w-full h-full object-cover opacity-50 group-hover:scale-105 transition-transform duration-700"
                                />
                                <div className="absolute inset-0 bg-gradient-to-t from-[#07070B] via-black/40 to-black/70 pointer-events-none" />
                                <div className="absolute inset-0 bg-[radial-gradient(circle_at_center,transparent_20%,rgba(0,0,0,0.85)_100%)] pointer-events-none" />

                                {/* Unified Responsive Play/CTA Overlay on Poster */}
                                <div className="absolute inset-0 flex flex-col items-center justify-center p-3 sm:p-4 text-center z-10">
                                    {showTrailerNotice ? (
                                        <>
                                            <div className="mb-2 sm:mb-3">
                                                <span className="px-2.5 sm:px-3 py-0.5 sm:py-1 rounded-full bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white text-[10px] sm:text-[11px] font-bold uppercase tracking-wider shadow-md">
                                                    {hasTrailer
                                                        ? 'PHIM SẮP KHỞI CHIẾU • BẢN TRAILER'
                                                        : 'CHƯA CÓ NGUỒN PHÁT'}
                                                </span>
                                            </div>
                                            <h2 className="text-base sm:text-xl md:text-3xl font-extrabold text-white drop-shadow-md mb-1 sm:mb-2 max-w-xl line-clamp-1 sm:line-clamp-none">
                                                {movie.name}
                                            </h2>
                                            {movie.origin_name && (
                                                <p className="text-[10px] sm:text-xs md:text-sm text-slate-300/80 drop-shadow mb-2 sm:mb-3 hidden xs:block">
                                                    {movie.origin_name} ({movieYear})
                                                </p>
                                            )}
                                            <p className="text-[11px] sm:text-xs md:text-sm text-slate-300/90 max-w-md mx-auto mb-3 sm:mb-6 line-clamp-2 sm:line-clamp-none">
                                                {isEpisodesSyncing
                                                    ? 'Hệ thống đang đồng bộ danh sách tập phát sóng...'
                                                    : hasTrailer
                                                    ? 'Phim hiện chỉ có bản Trailer / Sắp khởi chiếu'
                                                    : 'Phim hiện chưa có nguồn phát khả dụng'}
                                            </p>
                                            <div className="flex items-center gap-2 sm:gap-3">
                                                {hasTrailer && (
                                                    <button
                                                        type="button"
                                                        data-no-popunder="true"
                                                        onClick={onOpenTrailerModal}
                                                        className="px-4 sm:px-6 py-2 sm:py-2.5 rounded-xl bg-gradient-to-r from-[#FF5500] to-[#E50914] hover:brightness-110 text-white font-bold text-xs sm:text-sm shadow-[0_8px_25px_rgba(255,85,0,0.4)] transition-all duration-300 hover:-translate-y-0.5 active:scale-95 uppercase tracking-wide flex items-center gap-1.5 sm:gap-2 cursor-pointer"
                                                    >
                                                        <FaFilm className="text-[10px] sm:text-xs" />
                                                        <span>XEM TRAILER</span>
                                                    </button>
                                                )}
                                                <button
                                                    type="button"
                                                    data-no-popunder="true"
                                                    onClick={onRetryFetchEpisodes}
                                                    className="px-4 sm:px-6 py-2 sm:py-2.5 rounded-xl bg-white/[0.1] hover:bg-white/[0.18] text-white font-bold text-xs sm:text-sm border border-white/15 transition-all duration-300 hover:-translate-y-0.5 active:scale-95 uppercase tracking-wide flex items-center gap-1.5 sm:gap-2 cursor-pointer"
                                                >
                                                    <FaSyncAlt
                                                        className={`text-[10px] sm:text-xs ${
                                                            isEpisodesSyncing ? 'animate-spin' : ''
                                                        }`}
                                                    />
                                                    <span>THỬ TẢI LẠI TẬP</span>
                                                </button>
                                            </div>
                                        </>
                                    ) : (
                                        <>
                                            <div className="relative mb-2 sm:mb-5 flex items-center justify-center">
                                                <span className="absolute inset-0 rounded-full bg-[#FF5500] animate-ping opacity-35 pointer-events-none" />
                                                <span className="absolute -inset-2 sm:-inset-2.5 rounded-full border border-[#FF5500]/40 animate-pulse pointer-events-none" />
                                                <button
                                                    type="button"
                                                    data-no-popunder="true"
                                                    onClick={() => {
                                                        onPlayMovieDirect()
                                                        firePopunder('player_play_pause')
                                                    }}
                                                    className="relative w-14 h-14 sm:w-16 sm:h-16 md:w-20 md:h-20 rounded-full bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-[0_8px_30px_rgba(255,85,0,0.6)] flex items-center justify-center hover:scale-110 active:scale-95 transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] cursor-pointer"
                                                    title="Xem Phim Ngay"
                                                    aria-label="Xem Phim Ngay"
                                                >
                                                    <FaPlay className="text-lg sm:text-xl md:text-2xl ml-0.5 sm:ml-1" />
                                                </button>
                                            </div>

                                            <h2 className="text-sm sm:text-xl md:text-3xl font-extrabold text-white drop-shadow-md mb-1 sm:mb-2 max-w-xl line-clamp-1 sm:line-clamp-none">
                                                {movie.name}
                                            </h2>
                                            {movie.origin_name && (
                                                <p className="text-[10px] sm:text-xs md:text-sm text-slate-300/80 drop-shadow mb-2 sm:mb-5 hidden xs:block">
                                                    {movie.origin_name} ({movieYear})
                                                </p>
                                            )}

                                            <button
                                                type="button"
                                                data-no-popunder="true"
                                                onClick={() => {
                                                    onPlayMovieDirect()
                                                    firePopunder('player_play_pause')
                                                }}
                                                className="px-4 sm:px-6 py-2 sm:py-2.5 rounded-xl bg-gradient-to-r from-[#FF5500] to-[#E50914] hover:brightness-110 text-white font-bold text-xs sm:text-sm shadow-[0_8px_25px_rgba(255,85,0,0.4)] transition-all duration-300 hover:-translate-y-0.5 active:scale-95 uppercase tracking-wide flex items-center gap-1.5 sm:gap-2 cursor-pointer"
                                            >
                                                <FaPlay className="text-[10px] sm:text-xs" />
                                                <span>XEM PHIM NGAY</span>
                                            </button>
                                        </>
                                    )}
                                </div>
                            </div>
                        )}
                    </div>

                    {/* Single Source of Truth Episode Selector Component (Desktop: Right Column / Mobile: Below Stage) */}
                    {showBelowStagePanel && (
                        <section
                            data-no-popunder="true"
                            data-episode-selector="true"
                            className={`bg-[#13131A]/95 backdrop-blur-2xl border border-white/[0.08] rounded-2xl p-4 sm:p-5 flex flex-col mx-3 sm:mx-0 ${
                                showDesktopRightSidebar
                                    ? 'col-span-full lg:col-span-1 order-3 lg:order-2 max-h-[480px] lg:max-h-none lg:h-full overflow-hidden'
                                    : 'col-span-full order-3 lg:order-3'
                            }`}
                        >
                            {/* Panel Header */}
                            <div className="flex flex-wrap items-center justify-between gap-2 pb-3 mb-3 border-b border-white/[0.08] shrink-0">
                                <div className="flex items-center gap-2">
                                    <h3 className="text-sm sm:text-base font-bold text-white">Danh sách tập</h3>
                                    <span className="bg-white/[0.05] text-slate-300 text-xs px-2.5 py-0.5 rounded-lg font-medium border border-white/[0.06]">
                                        {currentEpisodes.length} tập
                                    </span>
                                </div>

                                {episodeRangeTabs.length > 0 && (
                                    <div
                                        className={`flex flex-wrap items-center gap-1.5 ${
                                            showDesktopRightSidebar ? 'lg:w-full lg:mt-2' : ''
                                        }`}
                                    >
                                        {episodeRangeTabs.map((tab, idx) => (
                                            <button
                                                key={tab.label}
                                                type="button"
                                                data-no-popunder="true"
                                                data-episode-selector="true"
                                                onClick={() => onSelectRangeIndex(idx)}
                                                className={`px-2.5 py-1 rounded-lg text-[11px] font-semibold transition-all cursor-pointer ${
                                                    activeRangeIndex === idx
                                                        ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-sm'
                                                        : 'bg-[#1A1A24] text-slate-400 hover:text-white hover:bg-[#252534]'
                                                }`}
                                            >
                                                {tab.label}
                                            </button>
                                        ))}
                                    </div>
                                )}
                            </div>

                            {/* Server sections & audio tabs */}
                            {renderServerSectionTabs(showDesktopRightSidebar)}
                            {renderAudioGroupTabs(showDesktopRightSidebar)}

                            {hasNoEpisodes ? (
                                renderEmptyStateBox()
                            ) : !isSingleMovie ? (
                                <div
                                    data-episode-grid="true"
                                    className={`overflow-y-auto pr-1 pb-16 lg:pb-2 ${
                                        showDesktopRightSidebar
                                            ? 'grid grid-cols-5 sm:grid-cols-6 md:grid-cols-8 lg:grid-cols-4 gap-2 flex-1 min-h-0'
                                            : 'grid grid-cols-5 sm:grid-cols-6 md:grid-cols-8 lg:grid-cols-10 xl:grid-cols-12 gap-2.5 pt-2'
                                    }`}
                                >
                                    {visibleEpisodes.map((ep) => {
                                        const epSeason = getEpisodeSeason(ep)
                                        const isActive = showPlayer && isSameEpisode(activeEpisode, ep)
                                        const epKey = ep._id || `s${epSeason}-e${ep.number}`
                                        const epButtonLabel = hasMultipleSeasons
                                            ? `S${epSeason}·${ep.number}`
                                            : String(ep.number)
                                        return (
                                            <button
                                                key={epKey}
                                                type="button"
                                                data-no-popunder="true"
                                                data-episode-selector="true"
                                                onClick={() => {
                                                    onPlayEpisode(ep)
                                                }}
                                                className={
                                                    isActive
                                                        ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white font-bold shadow-[0_4px_15px_rgba(255,85,0,0.5)] rounded-xl transition-all duration-200 active:scale-95 h-10 flex items-center justify-center text-sm cursor-pointer px-1'
                                                        : 'bg-[#1A1A24] hover:bg-[#252534] text-slate-300 hover:text-white rounded-xl transition-all duration-200 hover:-translate-y-0.5 active:scale-95 h-10 flex items-center justify-center font-medium text-sm cursor-pointer px-1'
                                                }
                                                title={
                                                    hasMultipleSeasons
                                                        ? `Mùa ${epSeason} - ${ep.name || `Tập ${ep.number}`}`
                                                        : ep.name || `Tập ${ep.number}`
                                                }
                                            >
                                                {isActive && (
                                                    <span
                                                        className="inline-flex items-end gap-[2px] h-3 mr-1"
                                                        aria-hidden="true"
                                                    >
                                                        <span className="w-[2.5px] bg-white rounded-full eq-bar-1" />
                                                        <span className="w-[2.5px] bg-white rounded-full eq-bar-2" />
                                                        <span className="w-[2.5px] bg-white rounded-full eq-bar-3" />
                                                    </span>
                                                )}
                                                <span className="truncate">{epButtonLabel}</span>
                                            </button>
                                        )
                                    })}
                                </div>
                            ) : null}
                        </section>
                    )}

                    {/* Single Unified Floating Control Bar (100% of devices: Mobile wrap / Desktop bar) */}
                    <div
                        data-no-popunder="true"
                        className="col-span-full order-2 lg:order-3 bg-[#13131A]/90 backdrop-blur-xl border border-white/[0.08] rounded-2xl p-3 sm:p-4 lg:px-5 lg:py-3.5 mx-3 sm:mx-0 shadow-xl flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3 lg:gap-4"
                    >
                        {/* Left: Server Pills + Audio Groups + Prev/Next/Auto-next */}
                        <div className="flex flex-wrap items-center gap-2 sm:gap-2.5">
                            {/* Server Pills */}
                            {floatingServerPills.length > 1 ? (
                                <div
                                    data-no-popunder="true"
                                    data-server-selector="true"
                                    className="flex items-center gap-1.5 overflow-x-auto max-w-full pb-0.5 sm:pb-0 scrollbar-none"
                                >
                                    <span className="text-[11px] sm:text-xs text-slate-400 flex items-center gap-1 shrink-0 mr-0.5">
                                        <FaServer className="text-[#FF5500] text-[10px] sm:text-xs" />
                                        <span className="font-medium">Server:</span>
                                    </span>
                                    {floatingServerPills.map((sv) => {
                                        const isSelected = sv.isSection
                                            ? (activeServerSectionId || serverSections[0]?.id) === sv.id
                                            : activeServerId === sv.id
                                        return (
                                            <button
                                                key={sv.id}
                                                type="button"
                                                data-no-popunder="true"
                                                data-server-selector="true"
                                                onClick={() => handleFloatingServerPillClick(sv)}
                                                className={`shrink-0 px-2.5 sm:px-3 py-1.5 rounded-xl text-xs font-bold transition cursor-pointer inline-flex items-center gap-1.5 ${
                                                    isSelected
                                                        ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-sm'
                                                        : 'bg-white/[0.06] hover:bg-white/[0.1] text-slate-300'
                                                }`}
                                            >
                                                <span>{sv.label}</span>
                                                {sv.display_badge && (
                                                    <span className="px-1.5 py-0.2 rounded bg-black/40 text-[9px] font-extrabold uppercase tracking-wide text-amber-300 border border-white/10">
                                                        {sv.display_badge}
                                                    </span>
                                                )}
                                            </button>
                                        )
                                    })}
                                </div>
                            ) : floatingServerPills.length === 1 ? (
                                <div
                                    data-no-popunder="true"
                                    data-server-selector="true"
                                    className="flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-xl bg-white/[0.04] border border-white/[0.08] text-xs text-slate-300"
                                >
                                    <FaServer className="text-[#FF5500] text-[10px] sm:text-xs" />
                                    <span className="font-semibold text-white">
                                        {floatingServerPills[0].label}
                                    </span>
                                    {floatingServerPills[0].display_badge && (
                                        <span className="ml-1 px-1.5 py-0.2 rounded bg-amber-500/20 text-amber-300 text-[9px] font-extrabold uppercase">
                                            {floatingServerPills[0].display_badge}
                                        </span>
                                    )}
                                </div>
                            ) : null}

                            {/* Multi-server Audio Switcher */}
                            {serverGroupTabs.length > 1 && (
                                <div
                                    data-no-popunder="true"
                                    data-server-selector="true"
                                    className="flex items-center gap-1.5 overflow-x-auto max-w-full pb-0.5 sm:pb-0 scrollbar-none"
                                >
                                    <span className="text-[11px] sm:text-xs text-slate-400 flex items-center gap-1 shrink-0 mr-0.5">
                                        <FaHeadphones className="text-[#FF5500] text-[10px] sm:text-xs" />
                                        <span className="font-medium">Âm thanh:</span>
                                    </span>
                                    {serverGroupTabs.map((group) => {
                                        const isSelected = selectedServerGroup === group.key
                                        return (
                                            <button
                                                key={group.key}
                                                type="button"
                                                data-no-popunder="true"
                                                data-server-selector="true"
                                                onClick={() => onSelectServerGroup(group.key)}
                                                className={`shrink-0 inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-xl text-xs font-bold transition-all cursor-pointer ${
                                                    isSelected
                                                        ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-sm'
                                                        : 'bg-white/[0.06] hover:bg-white/[0.1] text-slate-300'
                                                }`}
                                            >
                                                <FaHeadphones className="text-[10px]" />
                                                <span>{group.label}</span>
                                            </button>
                                        )
                                    })}
                                </div>
                            )}

                            {/* Prev / Next / Auto-next for Series */}
                            {!isSingleMovie && (
                                <div className="flex items-center gap-1.5 shrink-0">
                                    <button
                                        type="button"
                                        data-no-popunder="true"
                                        disabled={!hasPrevEp}
                                        onClick={onPrevEpisode}
                                        className={`h-9 px-2.5 sm:px-3 rounded-xl text-xs font-medium flex items-center gap-1.5 transition ${
                                            hasPrevEp
                                                ? 'bg-white/[0.06] hover:bg-white/[0.12] text-slate-200 active:scale-95 cursor-pointer'
                                                : 'bg-white/[0.02] text-slate-600 cursor-not-allowed'
                                        }`}
                                        title="Tập trước"
                                    >
                                        <FaStepBackward className="text-[10px]" />
                                        <span>Trước</span>
                                    </button>

                                    <button
                                        type="button"
                                        data-no-popunder="true"
                                        disabled={!hasNextEp}
                                        onClick={() => {
                                            onNextEpisode()
                                            firePopunder('player_next_episode')
                                        }}
                                        className={`h-9 px-2.5 sm:px-3 rounded-xl text-xs font-medium flex items-center gap-1.5 transition ${
                                            hasNextEp
                                                ? 'bg-white/[0.06] hover:bg-white/[0.12] text-slate-200 active:scale-95 cursor-pointer'
                                                : 'bg-white/[0.02] text-slate-600 cursor-not-allowed'
                                        }`}
                                        title="Tập sau"
                                    >
                                        <span>Sau</span>
                                        <FaStepForward className="text-[10px]" />
                                    </button>

                                    <button
                                        type="button"
                                        data-no-popunder="true"
                                        onClick={onToggleAutoNext}
                                        className={`h-9 px-2.5 sm:px-3 rounded-xl text-xs transition cursor-pointer ${
                                            autoNext
                                                ? 'bg-[#FF5500]/20 text-[#FF5500] border border-[#FF5500]/40 font-bold'
                                                : 'bg-white/[0.05] hover:bg-white/[0.1] text-slate-400 font-medium'
                                        }`}
                                        title="Tự động chuyển tiếp khi hết tập"
                                    >
                                        Auto: {autoNext ? 'BẬT' : 'TẮT'}
                                    </button>
                                </div>
                            )}
                        </div>

                        {/* Right: Actions Row (Thích, Chia sẻ, Xem chung, Tắt đèn, Rạp phim, Báo lỗi) */}
                        <div className="flex items-center flex-wrap sm:flex-nowrap gap-1.5 sm:gap-2 lg:gap-3.5 overflow-x-auto lg:overflow-visible pb-1 lg:pb-0 scrollbar-none pt-2 lg:pt-0 border-t lg:border-t-0 border-white/[0.06] text-xs md:text-sm text-slate-300">
                            {/* Like Button */}
                            <button
                                type="button"
                                data-no-popunder="true"
                                onClick={onToggleBookmark}
                                aria-label="Yêu thích"
                                className={`group shrink-0 h-9 px-2.5 sm:px-3 rounded-xl text-xs flex items-center gap-1.5 transition cursor-pointer ${
                                    isBookmarked
                                        ? 'bg-[#FF5500]/20 text-[#FF5500] font-semibold'
                                        : 'bg-white/[0.05] hover:bg-white/[0.1] text-slate-300 hover:text-white'
                                }`}
                                title="Thêm vào danh sách yêu thích"
                            >
                                <FaHeart
                                    className={`text-xs transition-transform duration-300 group-hover:scale-125 ${
                                        isBookmarked ? 'text-[#FF5500]' : ''
                                    }`}
                                />
                                <span>{isBookmarked ? 'Đã thích' : 'Thích'}</span>
                            </button>

                            {/* Share Button */}
                            <button
                                type="button"
                                data-no-popunder="true"
                                onClick={onShare}
                                aria-label="Chia sẻ"
                                className="group shrink-0 h-9 px-2.5 sm:px-3 rounded-xl bg-white/[0.05] hover:bg-white/[0.1] text-slate-300 hover:text-white text-xs flex items-center gap-1.5 transition cursor-pointer"
                                title="Sao chép đường dẫn chia sẻ phim"
                            >
                                <FaShareAlt className="text-xs transition-transform duration-300 group-hover:-rotate-12" />
                                <span>Chia sẻ</span>
                            </button>

                            {/* Watch Together Popover */}
                            <div ref={wtPopoverRef} data-no-popunder="true" className="relative shrink-0">
                                <WatchTogetherPopover
                                    isOpen={wtOpen}
                                    onToggle={() => setWtOpen((prev) => !prev)}
                                    onClose={() => setWtOpen(false)}
                                    userInfo={userInfo}
                                    movieContext={wtMovieContext}
                                    defaultShowCreate
                                    renderTrigger={({ onClick }) => (
                                        <button
                                            type="button"
                                            data-no-popunder="true"
                                            onClick={onClick}
                                            aria-label="Xem cùng nhau"
                                            className="group shrink-0 h-9 px-2.5 sm:px-3 rounded-xl bg-[#FF5500]/15 hover:bg-[#FF5500]/25 border border-[#FF5500]/35 text-[#ff9a3c] hover:text-white text-xs font-semibold flex items-center gap-1.5 transition cursor-pointer"
                                            title="Tạo phòng Xem cùng nhau cho phim này"
                                        >
                                            <FaUsers className="text-xs transition-transform duration-300 group-hover:scale-110" />
                                            <span>Xem cùng nhau</span>
                                        </button>
                                    )}
                                />
                            </div>

                            {/* Lights Off */}
                            <button
                                type="button"
                                data-no-popunder="true"
                                onClick={onToggleLightsOff}
                                aria-label="Bật/Tắt đèn"
                                className={`group shrink-0 h-9 px-2.5 sm:px-3 rounded-xl text-xs flex items-center gap-1.5 transition cursor-pointer ${
                                    lightsOff
                                        ? 'bg-amber-400/20 text-amber-400 font-semibold'
                                        : 'bg-white/[0.05] hover:bg-white/[0.1] text-slate-300 hover:text-white'
                                }`}
                                title="Bật/Tắt đèn rạp chiếu"
                            >
                                <FaLightbulb
                                    className={`text-xs transition-all duration-300 group-hover:text-amber-400 ${
                                        lightsOff
                                            ? 'text-amber-400 drop-shadow-[0_0_8px_rgba(251,191,36,0.8)]'
                                            : ''
                                    }`}
                                />
                                <span>{lightsOff ? 'Bật đèn' : 'Tắt đèn'}</span>
                            </button>

                            {/* Theater Mode (Desktop only) */}
                            <button
                                type="button"
                                data-no-popunder="true"
                                onClick={onToggleTheaterMode}
                                aria-label="Chế độ rạp phim"
                                className={`group hidden sm:flex shrink-0 h-9 px-2.5 sm:px-3 rounded-xl text-xs items-center gap-1.5 transition cursor-pointer ${
                                    theaterMode
                                        ? 'bg-[#FF5500]/20 text-[#FF5500] font-semibold'
                                        : 'bg-white/[0.05] hover:bg-white/[0.1] text-slate-300 hover:text-white'
                                }`}
                                title="Chế độ rạp phim"
                            >
                                {theaterMode ? (
                                    <FaCompress className="text-xs transition-transform duration-300 group-hover:scale-110 text-[#FF5500]" />
                                ) : (
                                    <FaExpand className="text-xs transition-transform duration-300 group-hover:scale-110" />
                                )}
                                <span>{theaterMode ? 'Thu nhỏ' : 'Rạp phim'}</span>
                            </button>

                            {/* Report */}
                            <button
                                type="button"
                                data-no-popunder="true"
                                onClick={onOpenReportModal}
                                aria-label="Báo lỗi"
                                className="group shrink-0 h-9 px-2.5 sm:px-3 rounded-xl bg-rose-500/15 hover:bg-rose-500/25 text-rose-400 hover:text-rose-300 text-xs flex items-center gap-1.5 transition cursor-pointer"
                                title="Báo cáo lỗi phát video"
                            >
                                <FaExclamationTriangle className="text-xs transition-transform duration-300 group-hover:scale-110" />
                                <span>Báo lỗi</span>
                            </button>
                        </div>
                    </div>

                    {/* Server Notice */}
                    {watchServerNotice && activeEpisodeServers.length > 1 && (
                        <p className="col-span-full order-4 mt-1 text-[11px] text-slate-400 flex items-center space-x-1.5 px-3 sm:px-2">
                            <span className="text-[#FF5500] shrink-0">💡</span>
                            <span className="leading-snug">{watchServerNotice}</span>
                        </p>
                    )}
                </div>
            </div>
        </div>
    )
}

export default WatchStage
