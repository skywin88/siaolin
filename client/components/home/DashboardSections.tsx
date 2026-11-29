import React, { useState, useEffect, FunctionComponent } from 'react'
import dynamic from 'next/dynamic'
import { motion } from 'framer-motion'
import Link from 'next/link'
import { Movie as IMovie } from 'interfaces'
import {
    baseUrl,
    heroImageUrl,
    FALLBACK_POSTER,
    getMovieBackdropAndPoster,
    getTmdbImageSrcSet,
    sanitizeHttpUrl,
} from 'utils/index'
import { useSiteConfig } from 'utils/SiteConfigContext'
import { useViewportMode } from 'hooks/useViewportMode'
import {
    ChevronRightIcon,
    PlayIcon,
    CrownIcon,
    VipShieldIcon,
} from 'components/core/Icons'
import { useMovieHover } from 'components/movie/MovieHoverContext'
import MovieCard from 'components/movie/MovieCard'
import AdSlot from 'components/shared/AdSlot'
import type { MovieRailProps } from './MovieRail'

const MovieRail = dynamic<MovieRailProps>(() => import('./MovieRail'), {
    ssr: false,
})

export const DynamicSpotlightSection = dynamic(
    () => import('./SpotlightSection').then((m) => m.SpotlightSection),
    { ssr: false }
)

export const DynamicCommunityRankingSection = dynamic(
    () => import('./CommunityRankingSection').then((m) => m.CommunityRankingSection),
    { ssr: false }
)

type RibbonType = 'MỚI' | 'HOT'

const AdaptiveMovieRail: FunctionComponent<MovieRailProps> = (props) => {
    const viewport = useViewportMode()

    // SSR & initial hydration render: pure native track container with all children intact (zero hydration mismatch)
    if (!viewport.mounted) {
        return (
            <div className="relative">
                <div className={props.trackClassName}>{props.children}</div>
            </div>
        )
    }

    return <MovieRail {...props} />
}

// ============================================================================
// SHARED HELPERS FOR VIP SHIELD, RIBBONS, HEADERS
// ============================================================================
function isVipMovie(movie: IMovie): boolean {
    return Boolean(
        (movie as any).is_vip ||
            (movie as any).chieurap ||
            Number(movie.rating || 0) >= 8.8
    )
}

function getRibbonClassName(ribbon: RibbonType): string {
    if (ribbon === 'MỚI') {
        return 'rounded-tl-xl rounded-br-lg bg-gradient-to-r from-indigo-500 to-purple-600 text-[10px] font-bold tracking-wide px-2 py-0.5 text-white shadow-sm uppercase'
    }
    return 'rounded-tl-xl rounded-br-lg bg-gradient-to-r from-[#E50914] to-[#FF5E14] text-[10px] font-bold tracking-wide px-2 py-0.5 text-white shadow-sm uppercase'
}

const SectionHeader: FunctionComponent<{
    title: string
    subtitleLink: string
    prominent?: boolean
    titleColorClass?: string
    badgeText?: string
}> = ({ title, subtitleLink, prominent = false, titleColorClass = '', badgeText }) => {
    const safeSubtitleLink = sanitizeHttpUrl(subtitleLink, true) || '/loc-phim'
    return (
        <div className="flex items-center mb-4">
            <h2
                className={`${
                    prominent ? 'text-xl md:text-2xl' : 'text-[18px] md:text-[20px]'
                } font-bold text-white tracking-tight ${titleColorClass}`}
            >
                {title}
            </h2>
            <Link href={safeSubtitleLink}>
                <motion.a
                    whileTap={{ scale: 0.95 }}
                    aria-label={`Xem tất cả ${title}`}
                    className="w-6 h-6 rounded-full bg-white/10 hover:bg-white/20 text-white/80 hover:text-white flex items-center justify-center ml-2 transition-colors shrink-0 cursor-pointer"
                >
                    <ChevronRightIcon size={14} />
                </motion.a>
            </Link>
            {badgeText && (
                <span className="ml-2.5 px-2 py-0.5 rounded bg-white/10 border border-white/15 text-[10px] font-semibold uppercase tracking-wider text-white/90">
                    {badgeText}
                </span>
            )}
        </div>
    )
}

export const OTT_HORIZONTAL_RAIL_TRACK_CLASS =
    'grid grid-flow-col justify-start gap-3.5 sm:gap-4 overflow-x-auto scroll-smooth no-scrollbar pt-0.5 pb-1 px-0.5 -mx-0.5 auto-cols-[74%] sm:auto-cols-[44%] md:auto-cols-[calc((100%-32px)/3)] lg:auto-cols-[calc((100%-48px)/4)] xl:auto-cols-[calc((100%-64px)/5)]'

const PORTRAIT_RAIL_TRACK_CLASS = OTT_HORIZONTAL_RAIL_TRACK_CLASS

const LANDSCAPE_RAIL_TRACK_CLASS = OTT_HORIZONTAL_RAIL_TRACK_CLASS

// ============================================================================
// EXPORT 1: TopicCardsRow (preserved for backwards compatibility)
// ============================================================================
export const TopicCardsRow: FunctionComponent = () => {
    const { config: siteConfig } = useSiteConfig()
    const topics = (
        Array.isArray(siteConfig.topic_cards) && siteConfig.topic_cards.length > 0
            ? siteConfig.topic_cards
            : [
                  { title: 'Phim Bộ Hot', href: '/loc-phim?type=series&sort=views' },
                  { title: 'Phim Chiếu Rạp', href: '/loc-phim?chieurap=1' },
                  { title: 'Anime Mới', href: '/loc-phim?genre=hoat-hinh' },
                  {
                      title: 'Cổ Trang Hoa Ngữ',
                      href: '/loc-phim?country=trung-quoc&genre=co-trang',
                  },
                  { title: 'Hàn Quốc Đặc Sắc', href: '/loc-phim?country=han-quoc' },
                  { title: 'Phim Âu Mỹ', href: '/loc-phim?country=au-my' },
                  { title: 'Phim Việt Nam', href: '/loc-phim?country=viet-nam' },
                  { title: 'Đêm Kinh Hoàng', href: '/loc-phim?genre=kinh-di' },
              ]
    )
        .map((t) => ({ ...t, href: sanitizeHttpUrl(t.href, true) }))
        .filter((t) => Boolean(t.href))

    return (
        <motion.section
            initial={{ opacity: 0, y: 20 }}
            whileInView={{ opacity: 1, y: 0 }}
            viewport={{ once: true, amount: 0.12 }}
            transition={{ duration: 0.45, ease: 'easeOut' }}
            className="relative z-20 mb-10 md:mb-12"
        >
            <div className="flex items-center justify-between mb-3.5">
                <h3 className="text-sm md:text-base font-bold text-white flex items-center gap-2">
                    <span className="w-1.5 h-4 rounded-full bg-[var(--accent,#FF5500)]" />
                    <span>Bạn đang quan tâm gì?</span>
                </h3>
            </div>
            <div className="flex lg:grid lg:grid-cols-4 xl:grid-cols-8 items-center gap-3 overflow-x-auto no-scrollbar pb-1">
                {topics.map((t) => (
                    <Link key={t.title} href={t.href}>
                        <motion.a
                            whileTap={{ scale: 0.95 }}
                            className="shrink-0 bg-[var(--bg-surface,#222533)] hover:bg-[var(--bg-elevated,#2a2e40)] border border-[var(--border-subtle,rgba(255,255,255,0.1))] hover:border-white/30 rounded-lg px-4 py-3 flex items-center justify-between gap-2.5 transition-colors duration-200 cursor-pointer group"
                        >
                            <span className="text-[13px] font-semibold text-gray-100 group-hover:text-white transition-colors whitespace-nowrap">
                                {t.title}
                            </span>
                            <ChevronRightIcon
                                size={14}
                                className="text-gray-400 group-hover:text-white transition-colors shrink-0"
                            />
                        </motion.a>
                    </Link>
                ))}
                {/* Native Category Slot: insert an ad card seamlessly into the grid matching exact dimensions */}
                <AdSlot position="native_category" className="col-span-1" />
            </div>

            {/* Sponsor Strip: right below TopicCardsRow, add 'Nhà tài trợ uy tín' section */}
            <AdSlot position="sponsor_strip" />
        </motion.section>
    )
}

// ============================================================================
// EXPORT 2: Top10RankSection (Top 10 Ranked 2:3 Rail with Metallic Numbers)
// ============================================================================
export interface Top10RankSectionProps {
    title: string
    subtitleLink: string
    movies: IMovie[]
}

const Top10RankSectionBase: FunctionComponent<Top10RankSectionProps> = ({
    title,
    subtitleLink,
    movies,
}) => {
    const { closeImmediately } = useMovieHover()
    const visibleMovies = movies ? movies.slice(0, 10) : []

    if (visibleMovies.length === 0) return null

    const resolvedTitle = title || 'Top 10 Phim Thịnh Hành Hôm Nay'

    return (
        <section className="relative mb-10 md:mb-12 transition-opacity duration-300 rail-cv">
            <SectionHeader title={resolvedTitle} subtitleLink={subtitleLink} />

            <AdaptiveMovieRail
                title={resolvedTitle}
                itemCount={visibleMovies.length}
                trackClassName={OTT_HORIZONTAL_RAIL_TRACK_CLASS}
                onHoverArrow={closeImmediately}
                bottomOffsetClass="bottom-12"
            >
                {visibleMovies.map((movie, index) => {
                    const rank = index + 1
                    const ribbon: RibbonType | undefined = rank <= 3 ? 'HOT' : undefined

                    return (
                        <div
                            key={movie._id}
                            className="w-full min-w-0 snap-start flex items-center select-none"
                        >
                            {/* Cột trái: Số thứ tự 1-10 Metallic typography */}
                            <span
                                className="font-['Outfit'] font-black text-[56px] sm:text-[72px] lg:text-[84px] leading-none bg-gradient-to-b from-white via-[#FFD285] to-[#FF5500]/40 bg-clip-text text-transparent -mr-3 sm:-mr-4 z-10 shrink-0 pointer-events-none select-none"
                                style={{
                                    WebkitTextStroke: '1.5px rgba(255, 138, 0, 0.85)',
                                    filter: 'drop-shadow(0 4px 12px rgba(0,0,0,0.85))',
                                }}
                            >
                                {rank}
                            </span>

                            {/* Cột phải: Thẻ phim 16:9 đầy đủ */}
                            <div className="flex-1 min-w-0">
                                <MovieCard
                                    movie={movie}
                                    variant="landscape"
                                    badgeRibbon={ribbon}
                                />
                            </div>
                        </div>
                    )
                })}
            </AdaptiveMovieRail>
        </section>
    )
}

export const Top10RankSection = React.memo(Top10RankSectionBase)
Top10RankSection.displayName = 'Top10RankSection'

// ============================================================================
// EXPORT 3: PortraitCarouselSection (Unified 16:9 OTT Card Rail)
// ============================================================================
export interface PortraitCarouselSectionProps {
    title: string
    subtitleLink: string
    movies: IMovie[]
    badgeText?: string
    badgeRibbon?: RibbonType
}

const PortraitCarouselSectionBase: FunctionComponent<PortraitCarouselSectionProps> = ({
    title,
    subtitleLink,
    movies,
    badgeText,
    badgeRibbon,
}) => {
    const { closeImmediately } = useMovieHover()
    const itemCount = movies ? movies.length : 0

    if (!movies || movies.length === 0) return null

    const inferredSectionRibbon: RibbonType | undefined =
        badgeRibbon ||
        (badgeText && badgeText.toLowerCase().includes('hot')
            ? 'HOT'
            : badgeText && badgeText.toLowerCase().includes('mới')
            ? 'MỚI'
            : undefined)

    return (
        <section className="relative mb-10 md:mb-12 transition-opacity duration-300 rail-cv">
            <SectionHeader title={title} subtitleLink={subtitleLink} />

            <AdaptiveMovieRail
                title={title}
                itemCount={itemCount}
                trackClassName={OTT_HORIZONTAL_RAIL_TRACK_CLASS}
                onHoverArrow={closeImmediately}
                bottomOffsetClass="bottom-12"
            >
                {movies.map((movie) => (
                    <div key={movie._id} className="w-full min-w-0 snap-start">
                        <MovieCard
                            movie={movie}
                            variant="landscape"
                            badgeRibbon={inferredSectionRibbon}
                        />
                    </div>
                ))}
            </AdaptiveMovieRail>
        </section>
    )
}

export const PortraitCarouselSection = React.memo(PortraitCarouselSectionBase)
PortraitCarouselSection.displayName = 'PortraitCarouselSection'

// ============================================================================
// EXPORT 4: LandscapeSplitSection (Primary 16:9 OTT Card Row — Exact 6 Cards Desktop)
// ============================================================================
export interface LandscapeSplitSectionProps {
    title: string
    subtitleLink: string
    movies: IMovie[]
    titleColorClass?: string
    overlapHero?: boolean
    isHeroVideoPlaying?: boolean
    badgeRibbon?: RibbonType
}

const LandscapeSplitSectionBase: FunctionComponent<LandscapeSplitSectionProps> = ({
    title,
    subtitleLink,
    movies,
    titleColorClass,
    overlapHero = false,
    isHeroVideoPlaying = false,
    badgeRibbon,
}) => {
    const { closeImmediately } = useMovieHover()
    const itemCount = movies ? movies.length : 0

    const [isRowHovered, setIsRowHovered] = useState<boolean>(false)
    // SSR-safe initial state; actual window.scrollY is read in useEffect below (zero hydration mismatch)
    const [isAtTop, setIsAtTop] = useState<boolean>(true)

    useEffect(() => {
        if (!overlapHero || typeof window === 'undefined') return undefined

        const handleScroll = () => {
            const nextAtTop = window.scrollY < 40
            setIsAtTop((prev) => (prev === nextAtTop ? prev : nextAtTop))
        }

        handleScroll()
        window.addEventListener('scroll', handleScroll, { passive: true })
        return () => {
            window.removeEventListener('scroll', handleScroll)
        }
    }, [overlapHero])

    if (!movies || movies.length === 0) return null

    const isCinemaGlassRowDimmed = Boolean(
        overlapHero && isHeroVideoPlaying && isAtTop && !isRowHovered
    )

    return (
        <section
            onMouseEnter={overlapHero ? () => setIsRowHovered(true) : undefined}
            onMouseLeave={overlapHero ? () => setIsRowHovered(false) : undefined}
            className={
                overlapHero
                    ? `relative z-20 bg-transparent mt-2 md:mt-4 lg:mt-6 xl:mt-8 mb-10 md:mb-12 transition-opacity duration-500 ease-out ${
                          isCinemaGlassRowDimmed
                              ? 'lg:opacity-25'
                              : 'opacity-100'
                      }`
                    : 'relative mb-10 md:mb-12 transition-opacity duration-300 rail-cv'
            }
        >
            <SectionHeader
                title={title}
                subtitleLink={subtitleLink}
                prominent={overlapHero}
                titleColorClass={titleColorClass}
            />

            <AdaptiveMovieRail
                title={title}
                itemCount={itemCount}
                trackClassName={LANDSCAPE_RAIL_TRACK_CLASS}
                onHoverArrow={closeImmediately}
                bottomOffsetClass="bottom-12"
            >
                {movies.map((movie, idx) => (
                    <div key={movie._id} className="w-full min-w-0 snap-start">
                        <MovieCard
                            movie={movie}
                            variant="landscape"
                            badgeRibbon={badgeRibbon}
                            eager={overlapHero && idx < 4}
                        />
                    </div>
                ))}
            </AdaptiveMovieRail>
        </section>
    )
}

export const LandscapeSplitSection = React.memo(LandscapeSplitSectionBase)
LandscapeSplitSection.displayName = 'LandscapeSplitSection'

// ============================================================================
// EXPORT 5: MidPagePromoBanner (VIP Spotlight Banner — Dynamic / Fallback)
// ============================================================================
export interface VipPromoBannerData {
    badge_text?: string
    title?: string
    perks?: string[] | string
    primary_cta_text?: string
    primary_cta_url?: string
    secondary_cta_text?: string
    secondary_cta_url?: string
    image_url?: string
    is_active?: boolean
}

const MidPagePromoBannerBase: FunctionComponent<{
    featuredMovie?: IMovie
}> = ({ featuredMovie }) => {
    const { config: siteConfig } = useSiteConfig()
    const [dynamicBanner, setDynamicBanner] = useState<VipPromoBannerData | null>(
        (siteConfig.promo_banner as VipPromoBannerData) || null
    )

    useEffect(() => {
        if (siteConfig.promo_banner) {
            setDynamicBanner(siteConfig.promo_banner as VipPromoBannerData)
            return undefined
        }
        let isMounted = true
        fetch(`${baseUrl}/api/banners/home_vip_promo/`)
            .then((res) => (res.ok ? res.json() : null))
            .then((data) => {
                if (isMounted) {
                    if (data && data.is_active !== false) {
                        setDynamicBanner(data)
                    } else if (siteConfig.promo_banner === null) {
                        setDynamicBanner(null)
                    }
                }
            })
            .catch(() => {
                if (isMounted && siteConfig.promo_banner === null) {
                    setDynamicBanner(null)
                }
            })
        return () => {
            isMounted = false
        }
    }, [siteConfig.promo_banner])

    const { backdrop, poster } = featuredMovie
        ? getMovieBackdropAndPoster(featuredMovie)
        : { backdrop: '', poster: '' }

    const bannerImage = dynamicBanner?.image_url
        ? heroImageUrl(dynamicBanner.image_url)
        : backdrop
        ? heroImageUrl(backdrop)
        : poster || FALLBACK_POSTER

    const badgeText = dynamicBanner?.badge_text || 'MeoPhim VIP Max'
    const titleText =
        dynamicBanner?.title ||
        (featuredMovie
            ? `Thưởng thức "${featuredMovie.name}" chuẩn 4K không quảng cáo`
            : 'Trải nghiệm điện ảnh đỉnh cao không giới hạn cùng MeoPhim VIP')

    const perksList: string[] = React.useMemo(() => {
        if (!dynamicBanner?.perks) {
            return [
                'Chất lượng 4K HDR sắc nét',
                'Không quảng cáo làm phiền',
                'Xem đồng thời 5 thiết bị',
            ]
        }
        if (Array.isArray(dynamicBanner.perks)) {
            return dynamicBanner.perks.map((p) => String(p).trim()).filter(Boolean)
        }
        if (typeof dynamicBanner.perks === 'string') {
            return dynamicBanner.perks
                .split('\n')
                .map((p) => p.trim())
                .filter(Boolean)
        }
        return [
            'Chất lượng 4K HDR sắc nét',
            'Không quảng cáo làm phiền',
            'Xem đồng thời 5 thiết bị',
        ]
    }, [dynamicBanner?.perks])

    const sanitizeCtaUrl = (rawUrl?: string | null): string => {
        const cleaned = sanitizeHttpUrl(rawUrl, true)
        if (!cleaned || cleaned === '/upgrade' || cleaned === '/vip-benefits') {
            return '/profile?tab=vip'
        }
        return cleaned
    }

    const primaryCtaText = dynamicBanner?.primary_cta_text || 'Nâng cấp VIP ngay'
    const primaryCtaUrl = sanitizeCtaUrl(dynamicBanner?.primary_cta_url)
    const secondaryCtaText =
        dynamicBanner?.secondary_cta_text || (featuredMovie ? 'Khám phá ngay' : '')
    const secondaryCtaUrl =
        dynamicBanner?.secondary_cta_url &&
        dynamicBanner.secondary_cta_url !== '/upgrade' &&
        dynamicBanner.secondary_cta_url !== '/vip-benefits'
            ? sanitizeHttpUrl(dynamicBanner.secondary_cta_url, true) || ''
            : featuredMovie
            ? `/movie/${encodeURIComponent(String((featuredMovie as any).slug || featuredMovie._id))}`
            : ''

    // Respect Admin is_active=false and optional starts_at / ends_at schedule
    if (dynamicBanner && dynamicBanner.is_active === false) {
        return null
    }
    const nowMs = Date.now()
    const rawStartsAt = (dynamicBanner as any)?.starts_at
    const rawEndsAt = (dynamicBanner as any)?.ends_at
    if (rawStartsAt) {
        const startMs = Date.parse(String(rawStartsAt))
        if (Number.isFinite(startMs) && nowMs < startMs) return null
    }
    if (rawEndsAt) {
        const endMs = Date.parse(String(rawEndsAt))
        if (Number.isFinite(endMs) && nowMs > endMs) return null
    }

    return (
        <section
            style={{
                background:
                    'linear-gradient(90deg, var(--bg-surface, #222533) 0%, var(--bg-page, #191b24) 100%)',
            }}
            className="rounded-xl overflow-hidden border border-[var(--border-subtle,rgba(255,255,255,0.1))] my-10 md:my-12 relative shadow-xl transition-opacity duration-300 rail-cv"
        >
            {/* Vibrant Right Artwork with Localized Left Gradient Blend */}
            <div className="absolute inset-y-0 right-0 w-full lg:w-[58%] pointer-events-none overflow-hidden">
                <img
                    src={bannerImage}
                    alt={titleText}
                    loading="lazy"
                    decoding="async"
                    referrerPolicy="no-referrer"
                    onError={(e) => {
                        const target = e.currentTarget
                        target.onerror = null
                        target.src = FALLBACK_POSTER
                    }}
                    className="w-full h-full object-cover object-center"
                />
                {/* Localized Left/Bottom Fade (Unified Responsive SSoT Gradient) */}
                <div className="absolute inset-0 bg-gradient-to-b lg:bg-gradient-to-r from-[var(--bg-surface)] via-[var(--bg-page)]/85 to-transparent pointer-events-none" />
            </div>

            {/* Foreground Content */}
            <div className="relative z-10 p-6 sm:p-8 lg:p-10 flex flex-col lg:flex-row lg:items-center justify-between gap-6">
                <div className="max-w-xl">
                    {/* VIP Tag */}
                    <div className="inline-flex items-center gap-1.5 bg-[var(--bg-page,#191b24)]/85 border border-white/15 text-[var(--accent,#f59e0b)] text-[11px] font-bold px-3 py-1 rounded-full uppercase tracking-wider mb-3">
                        <CrownIcon size={13} />
                        <span>{badgeText}</span>
                    </div>

                    {/* Headline */}
                    <h2 className="text-xl sm:text-2xl lg:text-3xl font-bold text-white tracking-tight leading-snug mb-3">
                        {titleText}
                    </h2>

                    {/* Concise Feature Pills */}
                    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs sm:text-sm text-gray-300 mb-6">
                        {perksList.map((perk, idx) => (
                            <span key={idx} className="inline-flex items-center gap-1.5">
                                <span className="w-1.5 h-1.5 rounded-full bg-white/80" />
                                <span>{perk}</span>
                            </span>
                        ))}
                    </div>

                    {/* Action Buttons — Crisp White Pill CTA */}
                    <div className="flex flex-wrap items-center gap-3">
                        <Link href={primaryCtaUrl}>
                            <motion.a
                                whileTap={{ scale: 0.95 }}
                                className="bg-[var(--accent,#ffffff)] text-white hover:brightness-110 font-semibold text-sm px-6 py-2.5 rounded-full inline-flex items-center gap-2 transition-all shadow-lg cursor-pointer"
                            >
                                <CrownIcon size={15} />
                                <span>{primaryCtaText}</span>
                            </motion.a>
                        </Link>

                        {secondaryCtaText && secondaryCtaUrl && (
                            <Link href={secondaryCtaUrl}>
                                <motion.a
                                    whileTap={{ scale: 0.95 }}
                                    className="bg-[var(--bg-page,#191b24)]/85 hover:bg-white/20 border border-white/15 text-white font-semibold text-sm px-6 py-2.5 rounded-full inline-flex items-center gap-2 transition-colors cursor-pointer"
                                >
                                    <PlayIcon size={14} />
                                    <span>{secondaryCtaText}</span>
                                </motion.a>
                            </Link>
                        )}
                    </div>
                </div>
            </div>
        </section>
    )
}

export const MidPagePromoBanner = React.memo(MidPagePromoBannerBase)
MidPagePromoBanner.displayName = 'MidPagePromoBanner'
