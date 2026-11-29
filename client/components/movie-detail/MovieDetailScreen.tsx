import React, { FunctionComponent, useCallback, useMemo, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/router'
import { useSelector } from 'react-redux'
import Meta from 'components/shared/Meta'
import AdSlot from 'components/shared/AdSlot'
import { Episode, Movie as MovieType } from 'interfaces'
import { ReduxState } from 'store'
import { baseUrl, FALLBACK_POSTER, getMovieBackdropAndPoster, getTmdbImageSrcSet, imageUrl, useSiteConfig } from 'utils'
import { normalizeAudioLabel } from 'lib/cdn'
import { HeartIcon } from 'components/core/Icons'
import { FaPlay, FaFilm, FaShareAlt, FaStar, FaTimes, FaCheck, FaInfoCircle, FaCalendarAlt, FaClock, FaGlobeAsia } from 'react-icons/fa'

export interface MovieDetailScreenProps {
    movie: MovieType
    initialEpisodes?: Episode[]
}

const MovieDetailScreen: FunctionComponent<MovieDetailScreenProps> = ({ movie }) => {
    const router = useRouter()
    const { config: siteConfig } = useSiteConfig()
    const userLogin = useSelector((state: ReduxState) => state.userLogin)
    const { userInfo } = userLogin

    const [activeTab, setActiveTab] = useState<'episodes' | 'cast' | 'related'>('episodes')
    const [selectedAudioTab, setSelectedAudioTab] = useState<string>('Vietsub')
    const [isBookmarked, setIsBookmarked] = useState(false)
    const [bookmarkToast, setBookmarkToast] = useState<string | null>(null)
    const [isTrailerOpen, setIsTrailerOpen] = useState(false)
    const [copiedShare, setCopiedShare] = useState(false)
    const [expandDesc, setExpandDesc] = useState(false)

    // Optimized Images
    const { poster: optimizedPoster, backdrop: optimizedBackdrop } = useMemo(() => {
        return getMovieBackdropAndPoster(movie, {
            posterSize: 'w500',
            backdropSize: 'w1280',
        })
    }, [movie])

    const backdropSrcSet = useMemo(() => {
        if (!optimizedBackdrop || !optimizedBackdrop.includes('image.tmdb.org')) return undefined
        return getTmdbImageSrcSet(optimizedBackdrop, ['w780', 'w1280'])
    }, [optimizedBackdrop])

    // Clean description text
    const cleanDesc = useMemo(() => {
        const raw = (movie.description || (movie as any).content || '').trim()
        if (!raw) return 'Nội dung đang được cập nhật...'
        return raw
            .replace(/<br\s*\/?>/gi, ' ')
            .replace(/<\/p>/gi, ' ')
            .replace(/<[^>]*>/g, '')
            .replace(/&nbsp;/gi, ' ')
            .replace(/trumphim/gi, 'MeoPhim')
            .replace(/\s+/g, ' ')
            .trim()
    }, [movie])

    // Episodes Grouping by Audio (Vietsub, Thuyết minh, Lồng tiếng)
    const episodesByAudio = useMemo(() => {
        const rawEpisodes: Episode[] = Array.isArray(movie.episodes) ? movie.episodes : []
        const groups: Record<string, Episode[]> = {
            Vietsub: [],
            'Thuyết Minh': [],
            'Lồng Tiếng': [],
        }

        rawEpisodes.forEach((ep) => {
            const label = normalizeAudioLabel(ep.server_name || (ep as any).audio_type || 'Vietsub')
            if (!groups[label]) groups[label] = []
            groups[label].push(ep)
        })

        // Sort episodes by number ascending
        Object.keys(groups).forEach((key) => {
            groups[key].sort((a, b) => (Number(a.number) || 0) - (Number(b.number) || 0))
        })

        // If Vietsub is empty, fallback to first non-empty group
        return groups
    }, [movie.episodes])

    const availableAudioTabs = useMemo(() => {
        return Object.keys(episodesByAudio).filter((k) => episodesByAudio[k].length > 0)
    }, [episodesByAudio])

    const effectiveAudioTab = availableAudioTabs.includes(selectedAudioTab)
        ? selectedAudioTab
        : availableAudioTabs[0] || 'Vietsub'

    const currentEpisodeList = episodesByAudio[effectiveAudioTab] || []

    const firstEpisodeNumber = currentEpisodeList[0]?.number || 1
    const totalEpisodesCount = currentEpisodeList.length || movie.total_episodes || 1

    // Safe Trailer Embed URL with privacy-enhanced YouTube domain
    const safeTrailerEmbedUrl = useMemo(() => {
        if (!movie.trailer_url) return null
        const raw = String(movie.trailer_url).trim()
        const ytMatch = raw.match(
            /(?:youtube\.com\/(?:watch\?v=|embed\/|shorts\/)|youtu\.be\/)([a-zA-Z0-9_-]{11})/i
        )
        if (ytMatch && ytMatch[1]) {
            return `https://www.youtube-nocookie.com/embed/${ytMatch[1]}?autoplay=1&rel=0`
        }
        if (/^https:\/\/[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\//.test(raw)) {
            return raw
        }
        return null
    }, [movie.trailer_url])

    // Handlers
    const handleToggleBookmark = useCallback(async () => {
        if (!userInfo?.token) {
            router.push('/login?redirect=' + encodeURIComponent(router.asPath))
            return
        }
        try {
            const nextState = !isBookmarked
            setIsBookmarked(nextState)
            setBookmarkToast(nextState ? 'Đã thêm vào Tủ Phim của bạn' : 'Đã bỏ khỏi Tủ Phim')
            setTimeout(() => setBookmarkToast(null), 2500)

            const bookmarkSlug = encodeURIComponent(String(movie._id || movie.slug || ''))
            await fetch(`${baseUrl}/api/users/bookmarks/${bookmarkSlug}/`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${userInfo.token}`,
                },
                body: JSON.stringify({ bookmarked: nextState }),
            })
        } catch {
            // Revert on network failure
            setIsBookmarked((prev) => !prev)
        }
    }, [userInfo, isBookmarked, movie, router])

    const handleShare = useCallback(() => {
        if (typeof window !== 'undefined') {
            const shareUrl = window.location.href
            if (navigator.clipboard) {
                navigator.clipboard.writeText(shareUrl).then(() => {
                    setCopiedShare(true)
                    setTimeout(() => setCopiedShare(false), 2000)
                })
            }
        }
    }, [])

    const movieRating = Number(movie.rating || 9.2).toFixed(1)
    const releaseYear = movie.year || (movie as any).publish_year || 2026
    const duration = (movie as any).time || (movie as any).duration || 'Đang cập nhật'
    const country = (movie as any).country || 'Quốc tế'
    const isSingle = (movie as any).type === 'single' || totalEpisodesCount === 1

    return (
        <div className="relative min-h-screen bg-[var(--bg-page,#0d1017)] text-[#F8FAFC] selection:bg-[var(--accent,#FF5500)] selection:text-white">
            <Meta
                title={`${movie.name} (${releaseYear}) - Xem Phim Chuẩn 4K Vietsub`}
                description={cleanDesc.slice(0, 160)}
                image={optimizedBackdrop || optimizedPoster}
                canonical={`${siteConfig?.site_url || 'https://meophim.net'}/phim/${movie.slug}`}
            />

            {/* Toast Notification */}
            {bookmarkToast && (
                <div className="fixed bottom-6 right-6 z-[100] px-4 py-2.5 rounded-xl bg-black/90 border border-white/20 text-white text-xs font-semibold shadow-2xl flex items-center gap-2 animate-fadeIn">
                    <span className="w-2 h-2 rounded-full bg-[#FF5500]" />
                    <span>{bookmarkToast}</span>
                </div>
            )}

            {/* ================================================================= */}
            {/* 1. HERO BACKDROP WIDESCREEN SECTION                               */}
            {/* ================================================================= */}
            <div className="relative w-full h-[65vh] min-h-[440px] max-h-[720px] overflow-hidden select-none">
                {/* Backdrop Image */}
                <img
                    src={imageUrl(optimizedBackdrop)}
                    srcSet={backdropSrcSet}
                    sizes="100vw"
                    alt={movie.name}
                    className="w-full h-full object-cover object-center filter brightness-[0.75] contrast-[1.05]"
                    decoding="async"
                />

                {/* Ambient Cinematic Vignette Overlays */}
                <div className="absolute inset-0 bg-gradient-to-t from-[var(--bg-page,#0d1017)] via-[var(--bg-page,#0d1017)]/50 to-transparent" />
                <div className="absolute inset-0 bg-gradient-to-r from-[var(--bg-page,#0d1017)]/90 via-[var(--bg-page,#0d1017)]/30 to-transparent" />
                <div className="absolute top-0 left-0 right-0 h-32 bg-gradient-to-b from-black/80 to-transparent pointer-events-none" />
            </div>

            {/* ================================================================= */}
            {/* 2. MAIN CONTENT STAGE (OVERLAYS BACKDROP BOTTOM)                  */}
            {/* ================================================================= */}
            <div className="relative -mt-44 md:-mt-56 max-w-[1520px] mx-auto px-4 sm:px-6 lg:px-10 pb-20">
                <div className="flex flex-col lg:flex-row gap-8 lg:gap-12 items-start">
                    
                    {/* ------------------------------------------------------------- */}
                    {/* LEFT COLUMN: POSTER & EXPANDED METADATA                       */}
                    {/* ------------------------------------------------------------- */}
                    <div className="w-full lg:w-[340px] xl:w-[380px] shrink-0 flex flex-col items-center lg:items-start">
                        {/* Poster Frame (Aspect 2:3) */}
                        <div className="w-56 sm:w-64 lg:w-full aspect-[2/3] rounded-2xl overflow-hidden relative shadow-[0_20px_50px_rgba(0,0,0,0.85)] border border-white/15 bg-[#181a24] shrink-0">
                            <img
                                src={imageUrl(optimizedPoster)}
                                alt={movie.name}
                                className="w-full h-full object-cover"
                                onError={(e) => {
                                    e.currentTarget.onerror = null
                                    e.currentTarget.src = FALLBACK_POSTER
                                }}
                            />
                            {/* VIP / Hot Ribbon Badge */}
                            {(movie as any).is_vip && (
                                <div className="absolute top-3 left-3 z-10 px-2.5 py-1 rounded-md bg-gradient-to-r from-amber-500 to-amber-700 text-black font-extrabold text-[10px] tracking-wider uppercase shadow-lg">
                                    VIP PREMIER
                                </div>
                            )}
                        </div>


                        {/* Specs Pills (Desktop / Mobile unified) */}
                        <div className="mt-5 w-full bg-white/[0.03] border border-white/[0.08] rounded-2xl p-4 space-y-3 text-xs text-slate-300">
                            <div className="flex items-center justify-between pb-2.5 border-b border-white/[0.06]">
                                <span className="text-slate-400 flex items-center gap-1.5"><FaCalendarAlt className="text-[#FF5500]" /> Năm phát hành</span>
                                <span className="font-semibold text-white">{releaseYear}</span>
                            </div>
                            <div className="flex items-center justify-between pb-2.5 border-b border-white/[0.06]">
                                <span className="text-slate-400 flex items-center gap-1.5"><FaClock className="text-[#FF5500]" /> Thời lượng</span>
                                <span className="font-semibold text-white">{duration}</span>
                            </div>
                            <div className="flex items-center justify-between pb-2.5 border-b border-white/[0.06]">
                                <span className="text-slate-400 flex items-center gap-1.5"><FaGlobeAsia className="text-[#FF5500]" /> Quốc gia</span>
                                <span className="font-semibold text-white">{country}</span>
                            </div>
                            <div className="flex items-center justify-between">
                                <span className="text-slate-400 flex items-center gap-1.5"><FaInfoCircle className="text-[#FF5500]" /> Trạng thái</span>
                                <span className="font-semibold text-emerald-400">
                                    {isSingle
                                        ? 'Phim Hoàn Tất'
                                        : /hoàn tất|full/i.test(movie.episode_current || '')
                                        ? movie.episode_current
                                        : movie.total_episodes && Number(movie.total_episodes) > 0
                                        ? currentEpisodeList.length >= Number(movie.total_episodes)
                                            ? `Hoàn Tất (${currentEpisodeList.length}/${movie.total_episodes})`
                                            : `Tập ${currentEpisodeList.length} / ${movie.total_episodes}`
                                        : currentEpisodeList.length > 0
                                        ? `Tập ${currentEpisodeList.length}`
                                        : movie.episode_current || 'Đang cập nhật'}
                                </span>
                            </div>
                        </div>

                        {/* Genres Tag Cloud */}
                        {movie.genres && (
                            <div className="flex flex-wrap gap-2 mt-4 justify-center lg:justify-start">
                                {movie.genres.split(',').map((g) => (
                                    <Link key={g} href={`/loc-phim?genre=${encodeURIComponent(g.trim())}`}>
                                        <a className="px-3 py-1 rounded-full bg-white/[0.06] hover:bg-[#FF5500]/20 hover:text-[#FF5500] border border-white/10 text-slate-300 text-xs font-medium transition-colors">
                                            {g.trim()}
                                        </a>
                                    </Link>
                                ))}
                            </div>
                        )}
                    </div>

                    {/* ------------------------------------------------------------- */}
                    {/* RIGHT COLUMN: ACTION HUD, SYNOPSIS & TABMED EPISODE RAILS     */}
                    {/* ------------------------------------------------------------- */}
                    <div className="flex-1 w-full min-w-0">
                        {/* Title Header (Single Source of Truth H1 for SEO) */}
                        <div className="mb-6 text-center lg:text-left">
                            <h1 className="text-2xl sm:text-3xl xl:text-4xl font-black text-white tracking-tight">
                                {movie.name}
                            </h1>
                            <p className="text-xs sm:text-sm xl:text-base font-medium text-slate-400 mt-1">
                                {(movie as any).origin_name || (movie as any).english_name || ''}
                            </p>
                        </div>

                        {/* ========================================================= */}
                        {/* 2.1 PROMINENT CTA ACTION BAR (XEM NGAY + BUTTONS + RATING)*/}
                        {/* ========================================================= */}
                        <div className="w-full bg-[#13151f]/80 backdrop-blur-xl border border-white/[0.1] rounded-2xl p-4 sm:p-5 mb-8 flex flex-col sm:flex-row items-center justify-between gap-4 shadow-xl">
                            {/* Primary Action Button ("▶ XEM NGAY") */}
                            <Link href={`/xem-phim/${encodeURIComponent(String(movie.slug || movie._id))}?ep=${firstEpisodeNumber}`}>
                                <a className="w-full sm:w-auto min-h-[44px] px-8 py-3.5 rounded-xl bg-gradient-to-r from-[#FF5500] via-[#FF6A00] to-[#E50914] hover:brightness-110 text-white font-extrabold text-sm sm:text-base flex items-center justify-center gap-2.5 shadow-[0_10px_25px_rgba(255,85,0,0.45)] transition-transform active:scale-95 touch-manipulation cursor-pointer">
                                    <FaPlay className="text-xs" />
                                    <span>XEM NGAY {isSingle ? '' : `TẬP ${firstEpisodeNumber}`}</span>
                                </a>
                            </Link>

                            {/* Secondary Action Cluster */}
                            <div className="flex items-center gap-2 w-full sm:w-auto justify-center">
                                {/* Bookmark */}
                                <button
                                    type="button"
                                    onClick={handleToggleBookmark}
                                    title={isBookmarked ? 'Đã lưu trong Tủ Phim' : 'Thêm vào Tủ Phim'}
                                    className={`min-h-[44px] min-w-[44px] px-4 py-2.5 rounded-xl border flex items-center justify-center gap-2 text-xs font-semibold transition-colors active:scale-95 touch-manipulation ${
                                        isBookmarked
                                            ? 'bg-[#FF5500]/15 border-[#FF5500]/40 text-[#FF5500]'
                                            : 'bg-white/[0.06] hover:bg-white/[0.1] border-white/10 text-white/90'
                                    }`}
                                >
                                    <HeartIcon size={14} filled={isBookmarked} />
                                    <span className="hidden sm:inline">{isBookmarked ? 'Đã Lưu' : 'Tủ Phim'}</span>
                                </button>

                                {/* Trailer Popup */}
                                {safeTrailerEmbedUrl && (
                                    <button
                                        type="button"
                                        onClick={() => setIsTrailerOpen(true)}
                                        className="min-h-[44px] min-w-[44px] px-4 py-2.5 rounded-xl bg-white/[0.06] hover:bg-white/[0.1] border border-white/10 text-white/90 flex items-center justify-center gap-2 text-xs font-semibold transition-colors active:scale-95 touch-manipulation"
                                    >
                                        <FaFilm size={12} />
                                        <span className="hidden sm:inline">Trailer</span>
                                    </button>
                                )}

                                {/* Share */}
                                <button
                                    type="button"
                                    onClick={handleShare}
                                    className="min-h-[44px] min-w-[44px] px-4 py-2.5 rounded-xl bg-white/[0.06] hover:bg-white/[0.1] border border-white/10 text-white/90 flex items-center justify-center gap-2 text-xs font-semibold transition-colors active:scale-95 touch-manipulation"
                                >
                                    {copiedShare ? <FaCheck className="text-emerald-400" /> : <FaShareAlt size={12} />}
                                    <span className="hidden sm:inline">{copiedShare ? 'Đã Chép' : 'Chia Sẻ'}</span>
                                </button>
                            </div>

                            {/* Star Rating Badge (Responsive for both Mobile & Desktop) */}
                            <div className="flex items-center gap-2 sm:pl-4 sm:border-l border-white/10">
                                <div className="w-10 h-10 rounded-xl bg-amber-500/10 border border-amber-500/30 flex items-center justify-center text-amber-400">
                                    <FaStar size={16} />
                                </div>
                                <div>
                                    <div className="text-base font-black text-white leading-none">{movieRating} <span className="text-[10px] text-slate-400 font-normal">/ 10</span></div>
                                    <div className="text-[10px] text-slate-400 mt-0.5">{movie.numReviews || 128} lượt bình chọn</div>
                                </div>
                            </div>
                        </div>

                        {/* Synopsis Paragraph */}
                        <div className="mb-8">
                            <h2 className="text-sm font-bold uppercase tracking-wider text-slate-400 mb-2">Cốt Truyện Phim</h2>
                            <p className={`text-slate-300 text-sm leading-relaxed ${expandDesc ? '' : 'line-clamp-3 sm:line-clamp-4'}`}>
                                {cleanDesc}
                            </p>
                            {cleanDesc.length > 200 && (
                                <button
                                    type="button"
                                    onClick={() => setExpandDesc(!expandDesc)}
                                    className="text-[#FF5500] hover:text-[#ff7838] text-xs font-semibold mt-2 inline-flex items-center gap-1 cursor-pointer"
                                >
                                    {expandDesc ? 'Thu gọn' : 'Xem toàn bộ cốt truyện'}
                                </button>
                            )}
                        </div>

                        {/* Ad In-feed Banner */}
                        <div className="mb-8">
                            <AdSlot position="native_infeed" />
                        </div>

                        {/* ========================================================= */}
                        {/* 2.2 TABMED SECTION: EPISODES | CAST | RELATED             */}
                        {/* ========================================================= */}
                        <div className="border-b border-white/[0.08] flex items-center gap-6 mb-6">
                            <button
                                type="button"
                                onClick={() => setActiveTab('episodes')}
                                className={`pb-3 text-sm font-bold transition-colors relative ${
                                    activeTab === 'episodes'
                                        ? 'text-[#FF5500]'
                                        : 'text-slate-400 hover:text-white'
                                }`}
                            >
                                <span>Tập Phim ({currentEpisodeList.length})</span>
                                {activeTab === 'episodes' && (
                                    <span className="absolute bottom-0 left-0 right-0 h-0.5 bg-[#FF5500] rounded-full" />
                                )}
                            </button>

                            <button
                                type="button"
                                onClick={() => setActiveTab('cast')}
                                className={`pb-3 text-sm font-bold transition-colors relative ${
                                    activeTab === 'cast'
                                        ? 'text-[#FF5500]'
                                        : 'text-slate-400 hover:text-white'
                                }`}
                            >
                                <span>Diễn Viên</span>
                                {activeTab === 'cast' && (
                                    <span className="absolute bottom-0 left-0 right-0 h-0.5 bg-[#FF5500] rounded-full" />
                                )}
                            </button>

                            <button
                                type="button"
                                onClick={() => setActiveTab('related')}
                                className={`pb-3 text-sm font-bold transition-colors relative ${
                                    activeTab === 'related'
                                        ? 'text-[#FF5500]'
                                        : 'text-slate-400 hover:text-white'
                                }`}
                            >
                                <span>Đề Xuất Tương Tự</span>
                                {activeTab === 'related' && (
                                    <span className="absolute bottom-0 left-0 right-0 h-0.5 bg-[#FF5500] rounded-full" />
                                )}
                            </button>
                        </div>

                        {/* Tab Content 1: Episodes Grid */}
                        {activeTab === 'episodes' && (
                            <div>
                                {/* Audio Language Selection Tabs */}
                                {availableAudioTabs.length > 1 && (
                                    <div className="flex items-center gap-2 mb-4">
                                        <span className="text-xs text-slate-400 mr-1">Bản phát:</span>
                                        {availableAudioTabs.map((tab) => (
                                            <button
                                                key={tab}
                                                type="button"
                                                onClick={() => setSelectedAudioTab(tab)}
                                                className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-all ${
                                                    effectiveAudioTab === tab
                                                        ? 'bg-[#FF5500] text-white shadow-md'
                                                        : 'bg-white/[0.06] hover:bg-white/[0.1] text-slate-300'
                                                }`}
                                            >
                                                {tab}
                                            </button>
                                        ))}
                                    </div>
                                )}

                                {/* Episode Grid Buttons */}
                                {currentEpisodeList.length > 0 ? (
                                    <div className="grid grid-cols-4 sm:grid-cols-6 md:grid-cols-8 lg:grid-cols-10 gap-2 sm:gap-2.5">
                                        {currentEpisodeList.map((ep, idx) => {
                                            const epNum = ep.number || idx + 1
                                            return (
                                                <Link
                                                    key={ep._id || `ep_${idx}`}
                                                    href={`/xem-phim/${encodeURIComponent(String(movie.slug || movie._id))}?ep=${epNum}`}
                                                >
                                                    <a className="py-2.5 px-1 rounded-xl bg-white/[0.05] hover:bg-[#FF5500] hover:text-white border border-white/[0.08] hover:border-[#FF5500] text-slate-200 text-xs sm:text-sm font-bold text-center transition-all duration-200 active:scale-95 touch-manipulation">
                                                        {isSingle ? 'Bản Full' : `Tập ${epNum}`}
                                                    </a>
                                                </Link>
                                            )
                                        })}
                                    </div>
                                ) : (
                                    <div className="p-8 rounded-2xl bg-white/[0.02] border border-white/[0.06] text-center text-slate-400 text-sm">
                                        Đang cập nhật danh sách tập phim cho bản phát này...
                                    </div>
                                )}
                            </div>
                        )}

                        {/* Tab Content 2: Cast & Crew */}
                        {activeTab === 'cast' && (
                            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
                                {Array.isArray(movie.actors) && movie.actors.length > 0 ? (
                                    movie.actors.map((actor: any) => {
                                        const actorName = typeof actor === 'string' ? actor : actor.name || 'Diễn viên'
                                        return (
                                            <div key={actorName} className="p-3 rounded-xl bg-white/[0.03] border border-white/[0.06] flex items-center gap-3">
                                                <div className="w-10 h-10 rounded-full bg-white/10 flex items-center justify-center font-bold text-slate-300 shrink-0">
                                                    {actorName.charAt(0)}
                                                </div>
                                                <div className="min-w-0">
                                                    <div className="text-xs font-semibold text-white truncate">{actorName}</div>
                                                    <div className="text-[10px] text-slate-400">Diễn viên chính</div>
                                                </div>
                                            </div>
                                        )
                                    })
                                ) : (
                                    <div className="col-span-full p-6 text-center text-slate-400 text-xs">
                                        Danh sách diễn viên đang được cập nhật...
                                    </div>
                                )}
                            </div>
                        )}

                        {/* Tab Content 3: Related Recommendations */}
                        {activeTab === 'related' && (
                            <div className="p-6 text-center text-slate-400 text-xs bg-white/[0.02] rounded-xl border border-white/[0.06]">
                                Bạn có thể khám phá thêm các bộ phim cùng thể loại tại mục <Link href={`/loc-phim?genre=${encodeURIComponent(movie.genres?.split(',')[0] || '')}`}><a className="text-[#FF5500] font-bold underline ml-1">Lọc Phim</a></Link>.
                            </div>
                        )}
                    </div>
                </div>
            </div>

            {/* ================================================================= */}
            {/* 3. MODAL TRAILER POPUP                                            */}
            {/* ================================================================= */}
            {isTrailerOpen && safeTrailerEmbedUrl && (
                <div
                    className="fixed inset-0 z-[100] flex items-center justify-center p-4 bg-black/85 backdrop-blur-md animate-fadeIn"
                    onClick={() => setIsTrailerOpen(false)}
                >
                    <div
                        className="relative w-full max-w-4xl bg-[#111111] border border-white/15 rounded-2xl overflow-hidden shadow-2xl"
                        onClick={(e) => e.stopPropagation()}
                    >
                        <div className="flex items-center justify-between px-5 py-3.5 border-b border-white/[0.08] bg-[#16161F]">
                            <h3 className="text-sm font-bold text-white flex items-center gap-2">
                                <FaFilm className="text-[#FF5500]" /> Trailer Chính Thức - {movie.name}
                            </h3>
                            <button
                                type="button"
                                onClick={() => setIsTrailerOpen(false)}
                                className="w-8 h-8 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] text-slate-400 hover:text-white flex items-center justify-center transition"
                            >
                                <FaTimes className="text-sm" />
                            </button>
                        </div>
                        <div className="aspect-video w-full bg-black">
                            <iframe
                                src={safeTrailerEmbedUrl}
                                title="Trailer"
                                className="w-full h-full border-0"
                                allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                                allowFullScreen
                            />
                        </div>
                    </div>
                </div>
            )}
        </div>
    )
}

export default MovieDetailScreen
