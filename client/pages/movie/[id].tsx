import Link from 'next/link'
import { useRouter } from 'next/router'
import { GetServerSideProps } from 'next'
import React, { FunctionComponent, SyntheticEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSelector } from 'react-redux'
import dynamic from 'next/dynamic'

import Meta from 'components/shared/Meta'
import Loader from 'components/shared/Loader'
import Message from 'components/shared/Message'
import AdSlot from 'components/shared/AdSlot'
import AdBanner from 'components/shared/AdBanner'
import Rating from 'components/movie/Rating'
import MovieCard from 'components/movie/MovieCard'
import type { CinemaServerOption } from 'components/movie/MeoPhimCinemaPlayer'
import type { ServerGroupTab, ServerSectionTab, WatchStageProps } from 'components/movie/WatchStage'

const Player = dynamic(() => import('../../components/movie/Player'), {
    ssr: false,
    loading: () => (
        <div className="w-full aspect-video bg-[#07070B] animate-pulse flex items-center justify-center">
            <Loader />
        </div>
    ),
})

const WatchStage = dynamic(() => import('../../components/movie/WatchStage'), {
    ssr: true,
})

import {
    detailMovie,
    createMovieReview,
    createMovieReviewSlice,
    MovieCreateReviewState,
} from 'reducers/movie'
import { UserLoginState } from 'reducers/user'
import { ReduxState } from 'store'
import { useAppDispatch } from 'hooks'
import { baseUrl, imageUrl, FALLBACK_POSTER, useSiteConfig } from 'utils'
import { getInternalProxyHeaders } from 'utils/api'
import { cdnStreamUrl, normalizeAudioLabel, CanonicalAudioLabel } from 'lib/cdn'
import { buildAbsoluteUrl } from 'lib/siteUrl'
import { Episode, Movie as MovieType } from 'interfaces'
import {
    FaUserCircle,
    FaStar,
    FaExclamationTriangle,
    FaTimes,
    FaFilm,
} from 'react-icons/fa'

const EPISODES_PER_PAGE = 30
const AUDIO_TAB_ORDER: CanonicalAudioLabel[] = ['Vietsub', 'Lồng Tiếng', 'Thuyết Minh']

interface RawMovieServerGroup {
    server_name?: string
    audio_type?: string
    label?: string
    episodes: Episode[]
}

const isLegacyBlockedStreamUrl = (
    rawUrl?: string | null,
    options?: { allowThirdPartyEmbed?: boolean }
): boolean => {
    if (!rawUrl || typeof rawUrl !== 'string') return false
    const lower = rawUrl.toLowerCase()
    if (lower.includes('player.phimapi.com')) return true
    if (!options?.allowThirdPartyEmbed && lower.includes('streamc.xyz')) return true
    return false
}

const isDirectTrailerVideoUrl = (rawUrl?: string | null): boolean => {
    if (!rawUrl || typeof rawUrl !== 'string') return false
    const trimmed = rawUrl.trim()
    if (!trimmed) return false
    const lower = trimmed.toLowerCase()
    if (
        lower.includes('youtube.com') ||
        lower.includes('youtu.be') ||
        lower.includes('youtube-nocookie.com')
    ) {
        return false
    }
    return (
        trimmed.startsWith('/media/') ||
        trimmed.startsWith('/px/hls/') ||
        /\.(?:mp4|webm|mov|m4v|m3u8)(?:$|[?#&])/i.test(lower)
    )
}

const formatServerLabel = (name: string, fallbackIdx: number = 1): string => {
    const trimmed = typeof name === 'string' ? name.trim() : ''
    if (!trimmed) return `Server ${fallbackIdx}`
    return trimmed
}

const toSameOriginResolveUrl = (raw?: string | null): string => {
    if (!raw || typeof raw !== 'string') return ''
    const trimmed = raw.trim()
    if (!trimmed) return ''
    if (trimmed.startsWith('/api/v1/stream/resolve-node/')) return trimmed
    if (/^https?:\/\//i.test(trimmed)) {
        try {
            const parsed = new URL(trimmed)
            if (parsed.pathname.startsWith('/api/v1/stream/resolve-node/')) {
                return `${parsed.pathname}${parsed.search}`
            }
        } catch {
            return trimmed
        }
    }
    return trimmed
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

const isExternalResolveServer = (s: any): boolean => {
    if (!s) return false
    const rawPlayback = String(s.playback_url || s.url || '').trim()
    return (
        s.stream_type === 'external_api' ||
        s.server_type === 'external_api' ||
        Boolean(s.requires_resolve) ||
        Boolean(s.resolve_url) ||
        rawPlayback.includes('/api/v1/stream/resolve-node/')
    )
}

const buildParameterizedResolveUrl = (
    rawUrl: string,
    nodeId: string,
    params: { slug?: string; ep: number; season: number; audioType?: string }
): string => {
    const normalized = toSameOriginResolveUrl(rawUrl)
    let basePath = `/api/v1/stream/resolve-node/${encodeURIComponent(nodeId)}/`
    const qs = new URLSearchParams()

    if (normalized && normalized.includes('/api/v1/stream/resolve-node/')) {
        const qIdx = normalized.indexOf('?')
        if (qIdx >= 0) {
            basePath = normalized.slice(0, qIdx)
            new URLSearchParams(normalized.slice(qIdx + 1)).forEach((v, k) => qs.set(k, v))
        } else {
            basePath = normalized
        }
    }

    if (params.slug) qs.set('slug', params.slug)
    qs.set('ep', String(params.ep > 0 ? params.ep : 1))
    qs.set('season', String(params.season > 0 ? params.season : 1))
    if (params.audioType) {
        qs.set('audio_type', params.audioType)
    } else {
        qs.delete('audio_type')
    }
    return `${basePath}?${qs.toString()}`
}

const sanitizeEpisodeEntry = (
    ep: Episode,
    fallbackAudioLabel: CanonicalAudioLabel,
    hasActiveMovieServerNodes: boolean = false
): Episode | null => {
    if (!ep) return null
    const cleanServers = Array.isArray(ep.servers)
        ? ep.servers
              .filter(
                  (s: any) =>
                      s &&
                      s.is_active !== false &&
                      (Boolean(s?.playback_url || s?.url || s?.resolve_url || s?.requires_resolve) ||
                          s?.stream_type === 'external_api' ||
                          s?.server_type === 'external_api') &&
                      !isLegacyBlockedStreamUrl(s?.playback_url, { allowThirdPartyEmbed: true }) &&
                      !isLegacyBlockedStreamUrl(s?.url, { allowThirdPartyEmbed: true })
              )
              .map((s: any) => {
                  const rawPlayback = String(s.playback_url || s.url || '').trim()
                  const isResolveEndpoint = rawPlayback.includes('/api/v1/stream/resolve-node/')
                  return {
                      ...s,
                      playback_url: isResolveEndpoint
                          ? toSameOriginResolveUrl(rawPlayback)
                          : cdnStreamUrl(rawPlayback),
                      ...(s.resolve_url
                          ? { resolve_url: toSameOriginResolveUrl(s.resolve_url) }
                          : {}),
                  }
              })
        : undefined
    const allowThirdPartyEmbed =
        hasActiveMovieServerNodes || Boolean(cleanServers && cleanServers.length > 0)
    const epPlaybackBlocked = isLegacyBlockedStreamUrl(ep.playback_url, { allowThirdPartyEmbed })
    const epUrlBlocked = isLegacyBlockedStreamUrl(ep.url, { allowThirdPartyEmbed })
    const epHlsBlocked = isLegacyBlockedStreamUrl(ep.hls_url, { allowThirdPartyEmbed })
    const epSignedHlsBlocked = isLegacyBlockedStreamUrl((ep as any).signed_hls_url, {
        allowThirdPartyEmbed,
    })

    const hasDirectFallbackUrl = Boolean(
        (!epPlaybackBlocked && ep.playback_url) ||
            (!epSignedHlsBlocked && (ep as any).signed_hls_url) ||
            (!epHlsBlocked && ep.hls_url) ||
            (!epUrlBlocked && ep.url)
    )
    if (!cleanServers?.length && (epPlaybackBlocked || epUrlBlocked || epHlsBlocked || epSignedHlsBlocked) && !hasDirectFallbackUrl) {
        return null
    }
    if (
        Array.isArray(ep.servers) &&
        ep.servers.length > 0 &&
        (!cleanServers || cleanServers.length === 0) &&
        !hasDirectFallbackUrl
    ) {
        return null
    }
    return {
        ...ep,
        server_name: fallbackAudioLabel,
        url: epUrlBlocked ? '' : ep.url,
        playback_url: epPlaybackBlocked
            ? ''
            : ep.playback_url
            ? cdnStreamUrl(ep.playback_url)
            : ep.playback_url,
        signed_hls_url: epSignedHlsBlocked
            ? undefined
            : ep.signed_hls_url
            ? cdnStreamUrl(ep.signed_hls_url)
            : ep.signed_hls_url,
        hls_url: epHlsBlocked ? '' : ep.hls_url ? cdnStreamUrl(ep.hls_url) : ep.hls_url,
        ...(cleanServers ? { servers: cleanServers } : {}),
    }
}

const mergeEpisodeServers = (existing: Episode, incoming: Episode): Episode => {
    const existingList = Array.isArray(existing.servers) ? existing.servers : []
    const incomingList = Array.isArray(incoming.servers) ? incoming.servers : []
    if (incomingList.length === 0) return existing
    const byId = new Map<string, any>()
    existingList.forEach((s: any, idx: number) => {
        const key = String(s.id || s._id || s.code || `sv_${idx}`)
        byId.set(key, s)
    })
    incomingList.forEach((s: any, idx: number) => {
        const key = String(s.id || s._id || s.code || `sv_in_${idx}`)
        if (!byId.has(key)) {
            byId.set(key, s)
        }
    })
    return {
        ...existing,
        servers: Array.from(byId.values()),
    }
}

const stripHtmlAndSanitize = (raw: string): string => {
    if (!raw) return 'Nội dung đang được cập nhật...'
    return raw
        .replace(/<br\s*\/?>/gi, ' ')
        .replace(/<\/p>/gi, ' ')
        .replace(/<[^>]*>/g, '')
        .replace(/&nbsp;/gi, ' ')
        .replace(/trumphim/gi, 'MeoPhim')
        .replace(/\s+/g, ' ')
        .trim()
}

const CastActorItem: React.FC<{ actor: any }> = ({ actor }) => {
    const actorName = typeof actor === 'string' ? actor : actor?.name || ''
    const actorSlugOrId = typeof actor === 'object' ? actor?.slug || actor?._id : ''
    const actorHref = actorSlugOrId
        ? `/actor/${actorSlugOrId}`
        : `/loc-phim?keyword=${encodeURIComponent(actorName)}`

    return (
        <Link href={actorHref}>
            <a
                className="group inline-flex items-center justify-center px-4 py-2 rounded-full bg-white/[0.05] hover:bg-white/[0.12] border border-white/[0.08] hover:border-[var(--accent)]/50 transition-all"
                title={`Xem hồ sơ và phim của ${actorName}`}
            >
                <span className="text-xs sm:text-sm font-medium text-white/90 group-hover:text-[var(--accent)] transition-colors">
                    {actorName}
                </span>
            </a>
        </Link>
    )
}

interface MovieScreenProps {
    initialMovie?: any
    initialError?: string | null
}

const MovieScreen: FunctionComponent<MovieScreenProps> = ({
    initialMovie,
    initialError,
}) => {
    const router = useRouter()
    const { config: siteConfig } = useSiteConfig()
    const rawQueryId = router.query.slug || router.query.id
    const currentId =
        typeof rawQueryId === 'string'
            ? rawQueryId.trim()
            : Array.isArray(rawQueryId)
            ? rawQueryId[0]?.trim() || ''
            : ''
    const id = currentId
    const dispatch = useAppDispatch()
    const movieDetail = useSelector((state: ReduxState) => state.movieDetail)

    // Preload Player chunk gently after mount so tapping "XEM PHIM NGAY" on iOS has zero async chunk delay
    useEffect(() => {
        if (typeof window === 'undefined') return
        const timer = setTimeout(() => {
            import('../../components/movie/Player').catch(() => {})
        }, 300)
        return () => clearTimeout(timer)
    }, [])

    // Xác thực movie khớp chính xác với ID/Slug trên URL hiện tại (hỗ trợ cả UUID có/không dấu gạch nối)
    const currentMovie = useMemo(() => {
        if (!currentId) {
            return initialMovie || null
        }
        const cleanReq = currentId.replace(/-/g, '').toLowerCase()
        if (movieDetail.movie) {
            const mId = String(movieDetail.movie._id || '').replace(/-/g, '').toLowerCase()
            const mSlug = String((movieDetail.movie as any).slug || '').toLowerCase()
            if (mId === cleanReq || mSlug === currentId.toLowerCase()) {
                return movieDetail.movie
            }
        }
        if (initialMovie) {
            const iId = String(initialMovie._id || '').replace(/-/g, '').toLowerCase()
            const iSlug = String(initialMovie.slug || '').toLowerCase()
            if (iId === cleanReq || iSlug === currentId.toLowerCase()) {
                return initialMovie
            }
        }
        return null
    }, [movieDetail.movie, initialMovie, currentId])

    const movie = currentMovie
    const [loadingTimedOut, setLoadingTimedOut] = useState(false)
    const loading = !movie && (movieDetail.loading || !router.isReady)
    const error = movieDetail.error || initialError

    useEffect(() => {
        if (loading && !movie) {
            const t = setTimeout(() => setLoadingTimedOut(true), 8000)
            return () => clearTimeout(t)
        } else {
            setLoadingTimedOut(false)
        }
    }, [loading, movie])

    // Pageview Telemetry Ingestion (GA4 Realtime Tracking)
    const pageviewTrackedRef = useRef<string>('')
    useEffect(() => {
        if (!movie || !movie._id) return
        if (siteConfig?.emergency_mode) return
        const mid = String(movie._id)
        if (pageviewTrackedRef.current === mid) return
        pageviewTrackedRef.current = mid

        const deviceType =
            typeof window !== 'undefined'
                ? window.innerWidth <= 768
                    ? 'mobile'
                    : window.innerWidth <= 1024
                    ? 'tablet'
                    : 'desktop'
                : 'desktop'

        const pageviewUrl = `${baseUrl}/api/movies/telemetry/pageview/`
        const payload = JSON.stringify({
            movie_id: mid,
            slug: movie.slug || '',
            referrer: typeof document !== 'undefined' ? document.referrer : '',
            device_type: deviceType,
        })
        let sent = false
        if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
            try {
                sent = navigator.sendBeacon(
                    pageviewUrl,
                    new Blob([payload], { type: 'application/json' })
                )
            } catch {
                sent = false
            }
        }
        if (!sent) {
            fetch(pageviewUrl, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: payload,
                keepalive: true,
            }).catch(() => {})
        }
    }, [movie, siteConfig?.emergency_mode])

    const movieCreateReview = useSelector(
        (state: ReduxState) => state.movieCreateReview as MovieCreateReviewState
    )
    const { success: successMovieReview, error: errorMovieReview } = movieCreateReview

    const userLogin = useSelector((state: ReduxState) => state.userLogin as UserLoginState)
    const { userInfo } = userLogin

    const playerSectionRef = useRef<HTMLDivElement>(null)
    const reviewFormRef = useRef<HTMLDivElement>(null)

    // Shared Watch Page & Player State (100% centralized in movie/[id].tsx)
    const [showPlayer, setShowPlayer] = useState(false)
    const [theaterMode, setTheaterMode] = useState(false)
    const [lightsOff, setLightsOff] = useState(false)
    const [autoNext, setAutoNext] = useState(true)
    const [initialSeekTime, setInitialSeekTime] = useState(0)
    const [forceResetSeek, setForceResetSeek] = useState(false)
    const currentPlaybackTimeRef = useRef<number>(0)

    const [rating, setRating] = useState(5)
    const [comment, setComment] = useState('')
    const [selectedServer, setSelectedServer] = useState<string>('')
    const [activeServerSectionId, setActiveServerSectionId] = useState<string>('')
    const [activeServerId, setActiveServerId] = useState<string>('')
    const [failedServerIds, setFailedServerIds] = useState<string[]>([])
    const failedServersRef = useRef<Set<string>>(new Set())
    const [activeEpisode, setActiveEpisode] = useState<Episode | null>(null)

    const markServerFailed = useCallback((serverId: string) => {
        if (!serverId) return
        if (!failedServersRef.current.has(serverId)) {
            failedServersRef.current.add(serverId)
            setFailedServerIds(Array.from(failedServersRef.current))
        }
    }, [])

    const clearFailedServer = useCallback((serverId: string) => {
        if (!serverId) return
        if (failedServersRef.current.delete(serverId)) {
            setFailedServerIds(Array.from(failedServersRef.current))
        }
    }, [])

    const resetFailedServers = useCallback(() => {
        if (failedServersRef.current.size > 0) {
            failedServersRef.current.clear()
            setFailedServerIds([])
        }
    }, [])
    const [expandDesc, setExpandDesc] = useState(false)
    const [activeRangeIndex, setActiveRangeIndex] = useState(0)

    // Bookmark state
    const [isBookmarked, setIsBookmarked] = useState(false)
    const [bookmarkMsg, setBookmarkMsg] = useState<string | null>(null)

    // Report Broken Link modal state
    const [showReportModal, setShowReportModal] = useState(false)
    const [reportIssueType, setReportIssueType] = useState('broken_link')
    const [reportDesc, setReportDesc] = useState('')
    const [submittingReport, setSubmittingReport] = useState(false)
    const [isTrailerModalOpen, setIsTrailerModalOpen] = useState(false)
    const [isSyncPollExhausted, setIsSyncPollExhausted] = useState(false)
    const syncPollCountRef = useRef<number>(0)
    const appliedDeepLinkRef = useRef<string>('')

    // Related / Recommended Movies state
    const [relatedMovies, setRelatedMovies] = useState<MovieType[]>([])

    // Reset trạng thái trình phát khi chuyển sang bộ phim khác
    useEffect(() => {
        setShowPlayer(false)
        setActiveEpisode(null)
        setSelectedServer('')
        setActiveServerSectionId('')
        setActiveServerId('')
        setInitialSeekTime(0)
        setForceResetSeek(false)
        currentPlaybackTimeRef.current = 0
        failedServersRef.current.clear()
        setFailedServerIds([])
        setLightsOff(false)
        setTheaterMode(false)
        setActiveRangeIndex(0)
        setIsBookmarked(false)
        setIsSyncPollExhausted(false)
        syncPollCountRef.current = 0
        appliedDeepLinkRef.current = ''
    }, [currentId])

    useEffect(() => {
        if (successMovieReview) {
            dispatch(createMovieReviewSlice.actions.reset())
            alert('Đánh giá của bạn đã được gửi thành công!')
            setRating(5)
            setComment('')
            if (currentId) {
                dispatch(detailMovie(currentId))
            }
            return
        }
        if (currentId && !movie) {
            dispatch(detailMovie(currentId))
        }
    }, [currentId, dispatch, successMovieReview, movie])

    // Check bookmark status when logged in
    useEffect(() => {
        if (!id || !userInfo?.token) return
        fetch(`${baseUrl}/api/users/bookmarks/${id}/`, {
            headers: { Authorization: `Bearer ${userInfo.token}` },
        })
            .then((r) => (r.ok ? r.json() : null))
            .then((d) => {
                if (d) setIsBookmarked(Boolean(d.bookmarked))
            })
            .catch(() => {})
    }, [id, userInfo])

    // Fetch up to 6 related movies client-side
    useEffect(() => {
        if (!movie || !movie._id) return
        let isMounted = true
        const currentMovieId = String(movie._id)
        const firstGenre = movie.genres ? movie.genres.split(',')[0].trim() : ''

        const loadRelated = async () => {
            try {
                let list: MovieType[] = []
                if (firstGenre) {
                    const res = await fetch(
                        `${baseUrl}/api/movies/filter/?genre=${encodeURIComponent(firstGenre)}&page=1`
                    )
                    if (res.ok) {
                        const data = await res.json()
                        const moviesArr: MovieType[] = Array.isArray(data)
                            ? data
                            : data.movies || []
                        list = moviesArr.filter((m) => String(m._id) !== currentMovieId)
                    }
                }
                if (list.length < 6) {
                    const fallbackRes = await fetch(
                        `${baseUrl}/api/movies/filter/?sort=views&page=1`
                    )
                    if (fallbackRes.ok) {
                        const fallbackData = await fallbackRes.json()
                        const fallbackArr: MovieType[] = Array.isArray(fallbackData)
                            ? fallbackData
                            : fallbackData.movies || []
                        const existingIds = new Set(list.map((m) => String(m._id)))
                        existingIds.add(currentMovieId)
                        for (const item of fallbackArr) {
                            if (!existingIds.has(String(item._id))) {
                                list.push(item)
                                existingIds.add(String(item._id))
                            }
                            if (list.length >= 6) break
                        }
                    }
                }
                if (isMounted) {
                    setRelatedMovies(list.slice(0, 6))
                }
            } catch {
                // ignore
            }
        }

        loadRelated()
        return () => {
            isMounted = false
        }
    }, [movie])

    // Tier 1 (Server Sections) + Tier 2 (Audio Language Tabs: Vietsub | Lồng Tiếng | Thuyết Minh)
    // Consumes movie.server_sections when present (falling back cleanly to server_groups on older payloads)
    const hasActiveMovieServerNodes = useMemo(
        () =>
            Array.isArray(movie?.servers) &&
            movie.servers.some((s: any) => s && s.is_active !== false),
        [movie]
    )

    const buildAudioGroupTabs = useCallback(
        (rawGroups?: RawMovieServerGroup[], fallbackEpisodes?: Episode[]): ServerGroupTab[] => {
            const byAudio = new Map<CanonicalAudioLabel, Map<string, Episode>>()

            const pushEpisode = (audioLabel: CanonicalAudioLabel, ep: Episode) => {
                const normalized = sanitizeEpisodeEntry(ep, audioLabel, hasActiveMovieServerNodes)
                if (!normalized) return
                let epMap = byAudio.get(audioLabel)
                if (!epMap) {
                    epMap = new Map<string, Episode>()
                    byAudio.set(audioLabel, epMap)
                }
                const epKey = `${normalized.season || 1}:${Number(normalized.number) || 0}`
                const existing = epMap.get(epKey)
                if (existing) {
                    epMap.set(epKey, mergeEpisodeServers(existing, normalized))
                } else {
                    epMap.set(epKey, normalized)
                }
            }

            if (Array.isArray(rawGroups) && rawGroups.length > 0) {
                rawGroups.forEach((grp) => {
                    if (!grp || !Array.isArray(grp.episodes)) return
                    const groupAudio = normalizeAudioLabel(
                        grp.audio_type || grp.label || grp.server_name
                    )
                    grp.episodes.forEach((ep) => {
                        const epAudio = normalizeAudioLabel(
                            (ep as any)?.audio_type ||
                                grp.audio_type ||
                                grp.label ||
                                grp.server_name ||
                                ep?.server_name
                        )
                        pushEpisode(epAudio || groupAudio, ep)
                    })
                })
            } else if (Array.isArray(fallbackEpisodes) && fallbackEpisodes.length > 0) {
                fallbackEpisodes.forEach((ep: Episode) => {
                    const epAudio = normalizeAudioLabel((ep as any)?.audio_type || ep?.server_name)
                    pushEpisode(epAudio, ep)
                })
            }

            const orderedTabs: ServerGroupTab[] = []
            AUDIO_TAB_ORDER.forEach((audioLabel) => {
                const epMap = byAudio.get(audioLabel)
                if (!epMap || epMap.size === 0) return
                const sortedEps = Array.from(epMap.values()).sort(
                    (a, b) =>
                        (Number(a.season) || 1) - (Number(b.season) || 1) ||
                        (Number(a.number) || 0) - (Number(b.number) || 0)
                )
                orderedTabs.push({
                    key: audioLabel,
                    label: audioLabel,
                    episodes: sortedEps,
                })
            })
            return orderedTabs
        },
        [hasActiveMovieServerNodes]
    )

    const countUniqueEpisodes = (groups: ServerGroupTab[]): number => {
        const seen = new Set<string>()
        groups.forEach((g) => {
            g.episodes.forEach((ep) => {
                seen.add(`${getEpisodeSeason(ep)}:${Number(ep.number) || 0}`)
            })
        })
        return seen.size
    }

    const serverSections = useMemo<ServerSectionTab[]>(() => {
        if (!movie) return []
        const rawSections: any[] | undefined = Array.isArray((movie as any)?.server_sections)
            ? (movie as any).server_sections
            : undefined

        if (rawSections && rawSections.length > 0) {
            const builtSections: ServerSectionTab[] = []
            rawSections.forEach((sec, idx) => {
                if (!sec) return
                const secId = String(
                    sec.id || sec.server_id || sec.node_id || sec.code || sec.key || `server-${idx + 1}`
                )
                const secName = formatServerLabel(
                    sec.name || sec.label || sec.server_name || sec.code,
                    idx + 1
                )
                const secBadge =
                    typeof sec.display_badge === 'string'
                        ? sec.display_badge
                        : typeof sec.badge === 'string'
                        ? sec.badge
                        : ''
                const secPriority = Number(sec.priority ?? idx + 1) || idx + 1

                let secRawGroups: RawMovieServerGroup[] | undefined = Array.isArray(sec.server_groups)
                    ? sec.server_groups
                    : undefined
                if (!secRawGroups && sec.episodes_by_audio && typeof sec.episodes_by_audio === 'object') {
                    secRawGroups = Object.entries(sec.episodes_by_audio).map(([audioKey, eps]) => ({
                        audio_type: audioKey,
                        label: audioKey,
                        episodes: Array.isArray(eps) ? (eps as Episode[]) : [],
                    }))
                }

                const audioGroups = buildAudioGroupTabs(
                    secRawGroups,
                    Array.isArray(sec.episodes) ? (sec.episodes as Episode[]) : undefined
                )
                if (audioGroups.length === 0) return

                const uniqueCount = countUniqueEpisodes(audioGroups)
                const explicitCount =
                    typeof sec.episode_count === 'number' && sec.episode_count > 0
                        ? sec.episode_count
                        : 0
                builtSections.push({
                    id: secId,
                    name: secName,
                    code: String(sec.code || ''),
                    server_type: sec.server_type,
                    display_badge: secBadge,
                    priority: secPriority,
                    episodeCount: uniqueCount > 0 ? uniqueCount : explicitCount,
                    audioGroups,
                })
            })
            if (builtSections.length > 0) {
                builtSections.sort((a, b) => (a.priority ?? 99) - (b.priority ?? 99))
                return builtSections
            }
        }

        // Fallback for older cached payloads without server_sections: derive cleanly from server_groups + servers
        const rawGroups: RawMovieServerGroup[] | undefined = Array.isArray(
            (movie as any)?.server_groups
        )
            ? ((movie as any).server_groups as RawMovieServerGroup[])
            : undefined
        const fallbackAudioGroups = buildAudioGroupTabs(rawGroups, movie?.episodes)
        if (fallbackAudioGroups.length === 0) return []

        const activeMovieNodes = Array.isArray(movie?.servers)
            ? movie.servers.filter((s: any) => s && s.is_active !== false)
            : []

        if (activeMovieNodes.length > 1) {
            const derivedSections: ServerSectionTab[] = []
            activeMovieNodes.forEach((node: any, idx: number) => {
                const nodeId = String(node.id || node.server_id || node.node_id || node._id || node.code || `server-${idx + 1}`)
                const nodeCode = String(node.code || '').trim()
                const scopedAudioGroups: ServerGroupTab[] = []

                fallbackAudioGroups.forEach((grp) => {
                    const matchedEps = grp.episodes
                        .map((ep): Episode | null => {
                            const epSvs = Array.isArray(ep.servers) ? ep.servers : []
                            const matchingSv = epSvs.find(
                                (sv: any) =>
                                    String(sv.id || sv.server_id || sv.node_id || sv._id || '') === nodeId ||
                                    (nodeCode && String(sv.code || '') === nodeCode)
                            )
                            if (matchingSv) {
                                return {
                                    ...ep,
                                    playback_url: matchingSv.playback_url || ep.playback_url,
                                    stream_type: matchingSv.stream_type || ep.stream_type,
                                    servers: [matchingSv, ...epSvs.filter((sv: any) => sv !== matchingSv)],
                                }
                            }
                            return null
                        })
                        .filter((ep): ep is Episode => ep !== null)

                    if (matchedEps.length > 0) {
                        scopedAudioGroups.push({
                            key: grp.key,
                            label: grp.label,
                            episodes: matchedEps,
                        })
                    }
                })

                if (scopedAudioGroups.length > 0) {
                    derivedSections.push({
                        id: nodeId,
                        name: formatServerLabel(node.name || node.label || node.code, idx + 1),
                        code: String(node.code || ''),
                        server_type: node.server_type,
                        display_badge:
                            typeof node.display_badge === 'string'
                                ? node.display_badge
                                : typeof node.badge === 'string'
                                ? node.badge
                                : '',
                        priority: Number(node.priority ?? idx + 1) || idx + 1,
                        episodeCount: countUniqueEpisodes(scopedAudioGroups),
                        audioGroups: scopedAudioGroups,
                    })
                }
            })

            if (derivedSections.length > 0) {
                derivedSections.sort((a, b) => (a.priority ?? 99) - (b.priority ?? 99))
                return derivedSections
            }
        }

        const primaryNode = activeMovieNodes[0]
        return [
            {
                id: String(primaryNode?.id || primaryNode?.server_id || primaryNode?._id || primaryNode?.code || 'server-1'),
                name: formatServerLabel(primaryNode?.name || primaryNode?.label || 'Server 1', 1),
                code: String(primaryNode?.code || ''),
                server_type: primaryNode?.server_type,
                display_badge:
                    typeof primaryNode?.display_badge === 'string'
                        ? primaryNode.display_badge
                        : typeof primaryNode?.badge === 'string'
                        ? primaryNode.badge
                        : 'VIP',
                priority: Number(primaryNode?.priority ?? 1) || 1,
                episodeCount: countUniqueEpisodes(fallbackAudioGroups),
                audioGroups: fallbackAudioGroups,
            },
        ]
    }, [movie, buildAudioGroupTabs])

    useEffect(() => {
        if (serverSections.length > 0) {
            if (!activeServerSectionId || !serverSections.some((s) => s.id === activeServerSectionId)) {
                setActiveServerSectionId(serverSections[0].id)
            }
        }
    }, [serverSections, activeServerSectionId])

    const activeServerSection = useMemo<ServerSectionTab | null>(() => {
        if (serverSections.length === 0) return null
        return (
            serverSections.find((s) => s.id === activeServerSectionId) ||
            serverSections[0]
        )
    }, [serverSections, activeServerSectionId])

    const serverGroupTabs = useMemo<ServerGroupTab[]>(() => {
        if (activeServerSection) {
            return activeServerSection.audioGroups
        }
        return []
    }, [activeServerSection])

    const serverGroups = useMemo(() => {
        const map: { [server: string]: Episode[] } = {}
        serverGroupTabs.forEach((tab) => {
            map[tab.key] = tab.episodes
        })
        return map
    }, [serverGroupTabs])

    const serverNames = useMemo(() => serverGroupTabs.map((t) => t.key), [serverGroupTabs])

    useEffect(() => {
        if (serverNames.length > 0) {
            if (!selectedServer || !serverGroups[selectedServer]) {
                setSelectedServer(serverNames[0])
            }
        }
    }, [serverNames, selectedServer, serverGroups])

    const currentEpisodes = useMemo(() => {
        if (!selectedServer || !serverGroups[selectedServer]) {
            const firstGroupKey = serverNames[0]
            if (firstGroupKey && serverGroups[firstGroupKey]) {
                return serverGroups[firstGroupKey]
            }
            return (movie?.episodes || [])
                .map((ep: Episode) =>
                    sanitizeEpisodeEntry(
                        ep,
                        normalizeAudioLabel((ep as any)?.audio_type || ep.server_name),
                        hasActiveMovieServerNodes
                    )
                )
                .filter((ep: Episode | null): ep is Episode => ep !== null)
        }
        return serverGroups[selectedServer]
    }, [selectedServer, serverGroups, serverNames, movie, hasActiveMovieServerNodes])

    // Robust Series vs Single Movie Classification (Fixes misclassified series/anime like Cyberpunk Edgerunners)
    const movieTypeRaw = String((movie as any)?.type || '').toLowerCase()
    const totalEpisodesAcrossGroups = useMemo(
        () =>
            serverSections.reduce(
                (max, sec) =>
                    Math.max(
                        max,
                        sec.episodeCount,
                        sec.audioGroups.reduce((m, g) => Math.max(m, g.episodes.length), 0)
                    ),
                currentEpisodes.length
            ),
        [serverSections, currentEpisodes.length]
    )

    const isSeriesMovie = useMemo(() => {
        if (!movie) return false
        if (currentEpisodes.length > 1 || totalEpisodesAcrossGroups > 1) return true
        if (Number((movie as any)?.total_episodes || (movie as any)?.episode_total_num || 0) > 1) {
            return true
        }
        if (['series', 'tvshows', 'hoathinh'].includes(movieTypeRaw)) return true
        const statusText = String((movie as any)?.episode_current || movie?.quality_status || '')
        if (/hoàn tất\s*\(\s*\d+\s*\/\s*([2-9]|\d{2,})\s*\)|tập\s*([2-9]|\d{2,})/i.test(statusText)) {
            return true
        }
        if (!movie.isMovie) return true
        return false
    }, [movie, currentEpisodes.length, totalEpisodesAcrossGroups, movieTypeRaw])

    const isSingleMovie = useMemo(
        () => !isSeriesMovie && currentEpisodes.length <= 1,
        [isSeriesMovie, currentEpisodes.length]
    )

    const isAnimationMovie = movieTypeRaw === 'hoathinh'
    const breadcrumbCategoryLabel = !isSeriesMovie
        ? 'Phim Lẻ'
        : isAnimationMovie
        ? 'Hoạt Hình'
        : 'Phim Bộ'
    const breadcrumbCategoryHref = !isSeriesMovie
        ? '/loc-phim?type=single'
        : isAnimationMovie
        ? '/loc-phim?genre=hoat-hinh'
        : '/loc-phim?type=series'

    // Tabs range khi số tập > 30
    const episodeRangeTabs = useMemo(() => {
        if (currentEpisodes.length <= EPISODES_PER_PAGE) return []
        const tabs: { label: string; start: number; end: number }[] = []
        for (let i = 0; i < currentEpisodes.length; i += EPISODES_PER_PAGE) {
            const start = i + 1
            const end = Math.min(i + EPISODES_PER_PAGE, currentEpisodes.length)
            tabs.push({ label: `${start} - ${end}`, start, end })
        }
        return tabs
    }, [currentEpisodes])

    // Tự động chuyển range tab khi activeEpisode thay đổi
    useEffect(() => {
        if (!activeEpisode || episodeRangeTabs.length === 0) return
        const epIdx = currentEpisodes.findIndex((e) => isSameEpisode(e, activeEpisode))
        if (epIdx >= 0) {
            const tabIdx = Math.floor(epIdx / EPISODES_PER_PAGE)
            if (tabIdx >= 0 && tabIdx < episodeRangeTabs.length) {
                setActiveRangeIndex(tabIdx)
            }
        }
    }, [activeEpisode, currentEpisodes, episodeRangeTabs])

    const visibleEpisodes = useMemo(() => {
        if (episodeRangeTabs.length === 0) return currentEpisodes
        const tab = episodeRangeTabs[activeRangeIndex] || episodeRangeTabs[0]
        return currentEpisodes.slice(tab.start - 1, tab.end)
    }, [currentEpisodes, episodeRangeTabs, activeRangeIndex])

    // Tự động lấy lại danh sách tập khi phim mới đang đồng bộ (episodes_syncing hoặc chưa có tập)
    useEffect(() => {
        if (!currentId || !movie) return
        const streamStatus = (movie as any).stream_status || ''
        const isTrailerOnly = streamStatus === 'TRAILER_ONLY'
        if (isTrailerOnly) {
            syncPollCountRef.current = 0
            setIsSyncPollExhausted(false)
            return
        }
        const hasPlaybackSources = Boolean(
            currentEpisodes.length > 0 ||
                movie.playback_url ||
                movie.hls_url ||
                movie.url ||
                (movie as any).signed_hls_url
        )
        const isSyncing = Boolean((movie as any).episodes_syncing) || !hasPlaybackSources
        if (!isSyncing) {
            syncPollCountRef.current = 0
            setIsSyncPollExhausted(false)
            return
        }
        const MAX_POLLS = 6
        if (syncPollCountRef.current >= MAX_POLLS) {
            setIsSyncPollExhausted(true)
            return
        }

        const timer = setTimeout(() => {
            syncPollCountRef.current += 1
            if (syncPollCountRef.current >= MAX_POLLS) {
                setIsSyncPollExhausted(true)
            }
            dispatch(detailMovie(currentId) as any)
        }, 2000)

        return () => clearTimeout(timer)
    }, [currentId, movie, currentEpisodes.length, dispatch])

    // Tự động nạp ngay Tập 1 vào Player khi quá trình đồng bộ tập phim hoàn tất
    useEffect(() => {
        if (currentEpisodes.length === 0) return
        const hasValidUrl = Boolean(
            activeEpisode &&
                ((activeEpisode.servers && activeEpisode.servers.length > 0) ||
                    activeEpisode.playback_url ||
                    activeEpisode.url ||
                    activeEpisode.hls_url ||
                    (activeEpisode as any).signed_hls_url)
        )
        if (!activeEpisode || !hasValidUrl) {
            const firstEp = currentEpisodes[0]
            setActiveEpisode(firstEp)
            setSelectedServer(normalizeAudioLabel((firstEp as any)?.audio_type || firstEp.server_name || serverNames[0]))
        }
    }, [currentEpisodes, showPlayer, activeEpisode, serverNames])

    const buildFallbackDirectEpisode = useCallback(
        (epNumber: number, audioLabel: string): Episode => ({
            _id: movie?._id || 'main',
            number: epNumber,
            name: `Tập ${epNumber}`,
            server_name: normalizeAudioLabel(audioLabel),
            stream_type: movie?.stream_type || 'hls',
            url: cdnStreamUrl(movie?.url || ''),
            hls_url: cdnStreamUrl(movie?.hls_url || movie?.url || ''),
            signed_hls_url: movie?.signed_hls_url ? cdnStreamUrl(movie.signed_hls_url) : undefined,
            playback_url: cdnStreamUrl(
                movie?.playback_url ||
                    movie?.signed_hls_url ||
                    movie?.hls_url ||
                    movie?.url ||
                    ''
            ),
            servers: Array.isArray(movie?.servers) ? movie.servers : undefined,
            subtitles: movie?.subtitles || [],
        }),
        [movie]
    )

    // Handle deep link from Watch History (?ep=2&t=125 or ?season=2&ep=2&t=125) — apply strictly once per deep link
    useEffect(() => {
        if (!movie || !router.isReady) return
        const qEp = Number(router.query.ep)
        const qSeason = Number(router.query.season) || 0
        const qTime = Number(router.query.t) || 0

        if (qEp > 0) {
            const deepLinkKey = `${currentId}:s${qSeason}:e${qEp}:${qTime}`
            if (appliedDeepLinkRef.current === deepLinkKey) return
            appliedDeepLinkRef.current = deepLinkKey

            setForceResetSeek(false)
            setInitialSeekTime(qTime)
            const matchBySeasonAndEp = (list?: Episode[]) => {
                if (!Array.isArray(list)) return undefined
                if (qSeason > 0) {
                    const exact = list.find(
                        (e) => getEpisodeSeason(e) === qSeason && Number(e.number) === qEp
                    )
                    if (exact) return exact
                }
                return list.find((e) => Number(e.number) === qEp)
            }
            const matchedEp =
                matchBySeasonAndEp(currentEpisodes) || matchBySeasonAndEp(movie.episodes)
            if (matchedEp) {
                setActiveEpisode(matchedEp)
                setShowPlayer(true)
            } else {
                setActiveEpisode(buildFallbackDirectEpisode(qEp, 'VIP Direct'))
                setShowPlayer(true)
            }
        }
    }, [
        currentId,
        movie,
        router.isReady,
        router.query.ep,
        router.query.season,
        router.query.t,
        currentEpisodes,
        buildFallbackDirectEpisode,
    ])

    const scrollToPlayer = () => {
        setTimeout(() => {
            playerSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
        }, 120)
    }

    const playEpisode = (ep: Episode) => {
        resetFailedServers()
        currentPlaybackTimeRef.current = 0
        setForceResetSeek(false)
        setInitialSeekTime(0)
        setActiveEpisode(ep)
        setShowPlayer(true)
        scrollToPlayer()
    }

    const playMovieDirect = () => {
        resetFailedServers()
        currentPlaybackTimeRef.current = 0
        setForceResetSeek(false)
        setInitialSeekTime(0)
        const isTrailerOnly = (movie as any)?.stream_status === 'TRAILER_ONLY'
        const hasDirectStream = Boolean(
            movie?.playback_url ||
                movie?.hls_url ||
                movie?.url ||
                (movie as any)?.signed_hls_url
        )
        if (currentEpisodes.length === 0 && (isTrailerOnly || !hasDirectStream)) {
            if (movie?.trailer_url) {
                setIsTrailerModalOpen(true)
                return
            }
        }
        if (currentEpisodes.length > 0) {
            const alreadyInGroup =
                activeEpisode && currentEpisodes.some((e) => isSameEpisode(e, activeEpisode))
            setActiveEpisode(alreadyInGroup && activeEpisode ? activeEpisode : currentEpisodes[0])
        } else {
            setActiveEpisode(buildFallbackDirectEpisode(1, 'VIP Direct'))
        }
        setShowPlayer(true)
        scrollToPlayer()
    }

    // Tier 1: Switch Server Section (Server 1, Server 2 - OPhim, ...) cleanly to that server's own episode list
    const handleSelectServerSection = useCallback(
        (sectionId: string, resumeTime?: number, isAutoFailover = false) => {
            const targetSection = serverSections.find((s) => s.id === sectionId)
            if (!targetSection) return
            if (!isAutoFailover) {
                resetFailedServers()
            }
            setActiveServerSectionId(targetSection.id)
            setActiveServerId(targetSection.id)

            const preferredAudio =
                targetSection.audioGroups.find((g) => g.key === selectedServer) ||
                targetSection.audioGroups[0]
            if (preferredAudio) {
                setSelectedServer(preferredAudio.key)
            }

            const nextList = preferredAudio?.episodes || []
            if (nextList.length > 0) {
                const refEp = activeEpisode || currentEpisodes[0]
                const targetSeason = getEpisodeSeason(refEp)
                const targetNum = Number(refEp?.number ?? 1)
                const exactMatch = nextList.find(
                    (e) => getEpisodeSeason(e) === targetSeason && Number(e.number) === targetNum
                )
                const targetResume =
                    typeof resumeTime === 'number' && resumeTime > 0
                        ? resumeTime
                        : showPlayer && currentPlaybackTimeRef.current > 0
                        ? currentPlaybackTimeRef.current
                        : 0

                if (exactMatch) {
                    setForceResetSeek(false)
                    if (targetResume > 0) {
                        setInitialSeekTime(targetResume)
                    }
                    setActiveEpisode(exactMatch)
                } else {
                    currentPlaybackTimeRef.current = 0
                    setInitialSeekTime(0)
                    setForceResetSeek(true)
                    setActiveEpisode(nextList[0])
                }
            }
        },
        [serverSections, selectedServer, activeEpisode, currentEpisodes, showPlayer, resetFailedServers]
    )

    // Tier 2: Switch Audio Language Tab (Vietsub / Lồng Tiếng / Thuyết Minh) without resetting Tier 1 Server SSOT
    const handleSelectServerGroup = useCallback(
        (groupKey: string) => {
            if (!serverGroups[groupKey]) return
            resetFailedServers()
            setSelectedServer(groupKey)

            const nextList = serverGroups[groupKey] || []
            if (nextList.length > 0) {
                const refEp = activeEpisode || currentEpisodes[0]
                const targetSeason = getEpisodeSeason(refEp)
                const targetNum = Number(refEp?.number ?? 1)
                const exactMatch = nextList.find(
                    (e) => getEpisodeSeason(e) === targetSeason && Number(e.number) === targetNum
                )
                if (exactMatch) {
                    setForceResetSeek(false)
                    if (showPlayer && currentPlaybackTimeRef.current > 0) {
                        setInitialSeekTime(currentPlaybackTimeRef.current)
                    }
                    setActiveEpisode(exactMatch)
                } else {
                    // Fallback to Episode 1 when (season, number) doesn't exist in target audio track — reset seek to 0!
                    currentPlaybackTimeRef.current = 0
                    setInitialSeekTime(0)
                    setForceResetSeek(true)
                    setActiveEpisode(nextList[0])
                }
            }
        },
        [serverGroups, activeEpisode, currentEpisodes, showPlayer, resetFailedServers]
    )

    // Tier 1: Strictly active Admin ServerNode SSOT (NEVER synthesizes Server #2 EMBED or audio tabs as servers)
    const targetEpisodeForServers = activeEpisode || currentEpisodes[0] || null
    const activeAudioType = useMemo(() => {
        const raw =
            selectedServer ||
            (targetEpisodeForServers as any)?.audio_type ||
            targetEpisodeForServers?.server_name ||
            ''
        return raw ? normalizeAudioLabel(raw) : ''
    }, [selectedServer, targetEpisodeForServers])

    const activeEpisodeServers = useMemo<CinemaServerOption[]>(() => {
        const epServersRaw = Array.isArray(targetEpisodeForServers?.servers)
            ? targetEpisodeForServers.servers
            : []
        const movieServersRaw = Array.isArray(movie?.servers) ? movie.servers : []
        const epOwnDirectUrl = cdnStreamUrl(
            targetEpisodeForServers?.playback_url ||
                (targetEpisodeForServers as any)?.signed_hls_url ||
                targetEpisodeForServers?.hls_url ||
                targetEpisodeForServers?.url ||
                ''
        )
        const movieFallbackDirectUrl = cdnStreamUrl(
            movie?.playback_url ||
                (movie as any)?.signed_hls_url ||
                movie?.hls_url ||
                movie?.url ||
                ''
        )
        const epDirectUrl =
            epOwnDirectUrl ||
            (!targetEpisodeForServers || isSingleMovie ? movieFallbackDirectUrl : '')

        const resolveParams = {
            slug: String((movie as any)?.slug || movie?._id || '').trim(),
            ep: Number(targetEpisodeForServers?.number) || 1,
            season: getEpisodeSeason(targetEpisodeForServers),
            audioType: activeAudioType,
        }

        const mapAdminServer = (
            s: any,
            idx: number,
            overrideDirectUrl?: string
        ): CinemaServerOption => {
            const nodeId = String(s.server_id || s.node_id || s.id || s._id || s.code || `server-${idx + 1}`)
            const serverOptionId = String(s.id || s._id || s.server_id || s.code || `server-${idx + 1}`)
            const isResolve = isExternalResolveServer(s)

            if (isResolve) {
                const candidateResolve = String(s.resolve_url || s.playback_url || s.url || '').trim()
                const parameterizedResolveUrl = buildParameterizedResolveUrl(
                    candidateResolve,
                    nodeId,
                    resolveParams
                )
                return {
                    id: serverOptionId,
                    label: s.name || s.label || formatServerLabel(s.code || s.id, idx + 1),
                    code: s.code || '',
                    playback_url: parameterizedResolveUrl,
                    stream_type: s.stream_type || s.server_type || 'external_api',
                    server_type: s.server_type || 'external_api',
                    requires_resolve: true,
                    resolve_url: parameterizedResolveUrl,
                    display_badge:
                        typeof s.display_badge === 'string'
                            ? s.display_badge
                            : typeof s.badge === 'string'
                            ? s.badge
                            : 'VIP',
                    priority: Number(s.priority) || idx + 1,
                    is_active: s.is_active !== false,
                    config_json: s.config_json,
                }
            }

            const rawPlayback = String(
                overrideDirectUrl !== undefined
                    ? overrideDirectUrl
                    : s.playback_url || s.url || ''
            ).trim()

            return {
                id: serverOptionId,
                label: s.name || s.label || formatServerLabel(s.code || s.id, idx + 1),
                code: s.code || '',
                playback_url: cdnStreamUrl(rawPlayback),
                stream_type: s.stream_type || s.server_type || 'direct_hls',
                server_type: s.server_type,
                requires_resolve: false,
                resolve_url: undefined,
                display_badge:
                    typeof s.display_badge === 'string'
                        ? s.display_badge
                        : typeof s.badge === 'string'
                        ? s.badge
                        : 'VIP',
                priority: Number(s.priority) || idx + 1,
                is_active: s.is_active !== false,
                config_json: s.config_json,
            }
        }

        let builtServers: CinemaServerOption[] = []

        // Priority 1: Active Admin ServerNode entries defined on the target episode from API
        if (epServersRaw.length > 0) {
            builtServers = epServersRaw
                .filter(
                    (s: any) =>
                        s &&
                        s.is_active !== false &&
                        (Boolean(s?.playback_url || s?.url || s?.resolve_url || s?.requires_resolve) ||
                            s?.stream_type === 'external_api' ||
                            s?.server_type === 'external_api') &&
                        !isLegacyBlockedStreamUrl(s?.playback_url, { allowThirdPartyEmbed: true }) &&
                        !isLegacyBlockedStreamUrl(s?.url, { allowThirdPartyEmbed: true })
                )
                .map((s: any, idx: number) => mapAdminServer(s, idx))
        } else if (movieServersRaw.length > 0) {
            // Priority 2: Active Admin ServerNode entries defined on the movie from API.
            // CRITICAL [F-C8]: NEVER let movie-level s.playback_url (Episode 1's URL) override the
            // currently selected episode's own epOwnDirectUrl!
            const activeMovieNodes = movieServersRaw.filter(
                (s: any) =>
                    s &&
                    s.is_active !== false &&
                    !isLegacyBlockedStreamUrl(s?.playback_url, { allowThirdPartyEmbed: true }) &&
                    !isLegacyBlockedStreamUrl(s?.url, { allowThirdPartyEmbed: true })
            )
            let directNodeMappedForEpisode = false
            activeMovieNodes.forEach((s: any, idx: number) => {
                if (isExternalResolveServer(s)) {
                    builtServers.push(mapAdminServer(s, idx))
                    return
                }
                if (targetEpisodeForServers && !isSingleMovie) {
                    // For multi-episode series without per-episode servers, map this episode's own direct URL
                    // to the active ServerSection node (or primary direct server node) — never leak Episode 1's playback_url!
                    if (
                        epOwnDirectUrl &&
                        !isLegacyBlockedStreamUrl(epOwnDirectUrl, { allowThirdPartyEmbed: true }) &&
                        !directNodeMappedForEpisode
                    ) {
                        const nodeIdStr = String(s.id || s._id || s.server_id || s.code || '')
                        const matchesActiveSection =
                            !activeServerSection ||
                            nodeIdStr === activeServerSection.id ||
                            !activeMovieNodes.some(
                                (n: any) =>
                                    String(n.id || n._id || n.server_id || n.code || '') ===
                                    activeServerSection.id
                            )
                        if (matchesActiveSection) {
                            directNodeMappedForEpisode = true
                            builtServers.push(mapAdminServer(s, idx, epOwnDirectUrl))
                        }
                    }
                    return
                }
                // Single movie or no episode list: prefer epOwnDirectUrl if present, else movie-level server URL
                const chosenUrl = epOwnDirectUrl || String(s.playback_url || s.url || epDirectUrl || '').trim()
                if (chosenUrl && !isLegacyBlockedStreamUrl(chosenUrl, { allowThirdPartyEmbed: true })) {
                    builtServers.push(mapAdminServer(s, idx, chosenUrl))
                }
            })
        } else if (epDirectUrl && !isLegacyBlockedStreamUrl(epDirectUrl)) {
            // Priority 3: Minimal legacy fallback — single Server using direct HLS/MP4 only
            builtServers = [
                {
                    id: activeServerSection?.id || 'server-1',
                    label: activeServerSection?.name || 'Server 1',
                    playback_url: epDirectUrl,
                    stream_type:
                        targetEpisodeForServers?.stream_type || movie?.stream_type || 'direct_hls',
                    display_badge: activeServerSection?.display_badge || 'VIP',
                    priority: activeServerSection?.priority || 1,
                    is_active: true,
                },
            ]
        }

        // Ensure secondary serverSections (Server 2, etc.) are available in activeEpisodeServers
        // so player failover and in-player server switching can seamlessly target them
        if (serverSections && serverSections.length > 1) {
            serverSections.forEach((sec, idx) => {
                if (builtServers.some((s) => s.id === sec.id)) return
                const secMatchingEp =
                    sec.audioGroups
                        .flatMap((g) => g.episodes)
                        .find(
                            (e) =>
                                getEpisodeSeason(e) === resolveParams.season &&
                                Number(e.number) === resolveParams.ep
                        ) || sec.audioGroups[0]?.episodes[0]

                const secOwnUrl =
                    secMatchingEp?.playback_url ||
                    (secMatchingEp as any)?.signed_hls_url ||
                    secMatchingEp?.hls_url ||
                    secMatchingEp?.url ||
                    ''

                builtServers.push({
                    id: sec.id,
                    label: sec.name || formatServerLabel(sec.code || sec.id, idx + 1),
                    code: sec.code || '',
                    playback_url: cdnStreamUrl(secOwnUrl),
                    stream_type: secMatchingEp?.stream_type || 'direct_hls',
                    server_type: sec.server_type,
                    display_badge: sec.display_badge || 'VIP',
                    priority: sec.priority || idx + 1,
                    is_active: true,
                })
            })
        }

        // Deduplicate by id and sort strictly by Admin priority
        const seenIds = new Set<string>()
        const deduped = builtServers.filter((sv) => {
            if (seenIds.has(sv.id)) return false
            seenIds.add(sv.id)
            return true
        })
        deduped.sort((a, b) => (Number(a.priority) || 99) - (Number(b.priority) || 99))
        return deduped
    }, [targetEpisodeForServers, movie, activeAudioType, isSingleMovie, activeServerSection, serverSections])

    useEffect(() => {
        if (activeEpisodeServers.length === 0) return
        const preferredId =
            activeServerId && activeEpisodeServers.some((s) => s.id === activeServerId)
                ? activeServerId
                : activeServerSection?.id &&
                  activeEpisodeServers.some((s) => s.id === activeServerSection.id)
                ? activeServerSection.id
                : activeEpisodeServers[0].id
        if (preferredId && preferredId !== activeServerId) {
            setActiveServerId(preferredId)
        }
    }, [activeEpisodeServers, activeServerId, activeServerSection])

    // Tier 1: Switch active Admin ServerNode cleanly without mutating Tier 2 Audio Tab
    const handleSwitchServer = useCallback(
        (serverId: string, resumeTime?: number, isAutoFailover = false) => {
            if (!isAutoFailover) {
                clearFailedServer(serverId)
            }
            const effectiveResumeTime =
                typeof resumeTime === 'number' && resumeTime > 0
                    ? resumeTime
                    : currentPlaybackTimeRef.current > 0
                    ? currentPlaybackTimeRef.current
                    : undefined

            if (
                serverId !== activeServerSectionId &&
                serverSections.some((sec) => sec.id === serverId)
            ) {
                setShowPlayer(true)
                handleSelectServerSection(serverId, effectiveResumeTime, isAutoFailover)
                return
            }

            setActiveServerId(serverId)
            setShowPlayer(true)

            if (typeof effectiveResumeTime === 'number' && effectiveResumeTime > 0) {
                setForceResetSeek(false)
                setInitialSeekTime(effectiveResumeTime)
            }

            if (!activeEpisode) {
                if (currentEpisodes.length > 0) {
                    setActiveEpisode(currentEpisodes[0])
                } else if (movie) {
                    setActiveEpisode(buildFallbackDirectEpisode(1, selectedServer || 'Vietsub'))
                }
            }
        },
        [
            activeEpisode,
            currentEpisodes,
            movie,
            buildFallbackDirectEpisode,
            selectedServer,
            clearFailedServer,
            activeServerSectionId,
            serverSections,
            handleSelectServerSection,
        ]
    )

    // Tự động chuyển sang server dự phòng tiếp theo khi server hiện tại lỗi (unified failed set — zero ping-pong)
    const handleAutoSwitchServer = useCallback(
        (curTime?: number): boolean => {
            if (activeEpisodeServers.length > 1) {
                const currentIdKey = activeServerId || activeEpisodeServers[0]?.id || ''
                if (currentIdKey) {
                    markServerFailed(currentIdKey)
                }
                const curIdx = activeEpisodeServers.findIndex((s) => s.id === currentIdKey)
                for (let i = 1; i < activeEpisodeServers.length; i++) {
                    const nextIdx = (Math.max(0, curIdx) + i) % activeEpisodeServers.length
                    const candidate = activeEpisodeServers[nextIdx]
                    if (candidate && !failedServersRef.current.has(candidate.id)) {
                        handleSwitchServer(candidate.id, curTime, true)
                        return true
                    }
                }
            }
            return false
        },
        [activeEpisodeServers, activeServerId, markServerFailed, handleSwitchServer]
    )

    // Next & Prev Episode navigation (multi-season safe via isSameEpisode)
    const hasMultipleSeasons = useMemo(() => {
        const seasons = new Set<number>()
        currentEpisodes.forEach((ep) => seasons.add(getEpisodeSeason(ep)))
        return seasons.size > 1
    }, [currentEpisodes])

    const currentEpIndex = useMemo(() => {
        if (!activeEpisode || currentEpisodes.length === 0) return -1
        return currentEpisodes.findIndex((e) => isSameEpisode(e, activeEpisode))
    }, [activeEpisode, currentEpisodes])

    const hasPrevEp = currentEpIndex > 0
    const hasNextEp = currentEpIndex >= 0 && currentEpIndex < currentEpisodes.length - 1

    const handlePrevEpisode = () => {
        if (hasPrevEp) {
            playEpisode(currentEpisodes[currentEpIndex - 1])
        }
    }

    const handleNextEpisode = () => {
        if (hasNextEp) {
            playEpisode(currentEpisodes[currentEpIndex + 1])
        }
    }

    const handleToggleBookmark = async () => {
        const targetId = currentId || (movie as any)?.slug || movie?._id || ''
        if (!userInfo?.token) {
            router.push(`/login?redirect=${encodeURIComponent(router.asPath || `/xem-phim/${targetId}`)}`)
            return
        }
        try {
            const res = await fetch(`${baseUrl}/api/users/bookmarks/${encodeURIComponent(targetId)}/`, {
                method: 'POST',
                headers: { Authorization: `Bearer ${userInfo.token}` },
            })
            if (res.ok) {
                const data = await res.json()
                setIsBookmarked(Boolean(data.bookmarked))
                setBookmarkMsg(data.detail)
                setTimeout(() => setBookmarkMsg(null), 3000)
            }
        } catch (err) {
            console.error(err)
        }
    }

    const handleShare = () => {
        if (typeof window !== 'undefined') {
            navigator.clipboard?.writeText(window.location.href)
            setBookmarkMsg('Đã sao chép đường dẫn chia sẻ phim!')
            setTimeout(() => setBookmarkMsg(null), 3000)
        }
    }

    const handleRetryFetchEpisodes = () => {
        syncPollCountRef.current = 0
        setIsSyncPollExhausted(false)
        if (currentId) {
            dispatch(detailMovie(currentId, { retry: true }) as any)
        }
    }

    const handleSubmitReport = async (e: React.FormEvent) => {
        e.preventDefault()
        if (!id) return
        setSubmittingReport(true)
        try {
            const res = await fetch(`${baseUrl}/api/movies/${id}/report/`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    episode_id: activeEpisode?._id !== 'main' ? activeEpisode?._id : null,
                    issue_type: reportIssueType,
                    description: reportDesc,
                    reported_server:
                        activeEpisodeServers.find((s) => s.id === activeServerId)?.label ||
                        activeEpisode?.server_name ||
                        selectedServer ||
                        'Server 1',
                }),
            })
            if (res.ok) {
                const data = await res.json()
                alert(data.detail || 'Đã gửi báo lỗi thành công!')
                setShowReportModal(false)
                setReportDesc('')
            }
        } catch (err) {
            alert('Không thể gửi báo cáo lúc này.')
        } finally {
            setSubmittingReport(false)
        }
    }

    const submitHandler = useCallback(
        (e: SyntheticEvent<HTMLFormElement>) => {
            e.preventDefault()
            dispatch(createMovieReview({ movieId: id as string, comment, rating }))
        },
        [dispatch, id, comment, rating]
    )

    const poster = movie?.poster_url || movie?.thumb_url || movie?.image
    const backdropImg = (movie as any)?.thumb_url || poster
    const cleanDesc = useMemo(
        () => stripHtmlAndSanitize(movie?.description || 'Nội dung đang được cập nhật...'),
        [movie?.description]
    )
    const isLongDesc = cleanDesc.length > 260

    // SEO Data Construction chuẩn SEO Rich Snippet Google (using robust !isSeriesMovie classification!)
    const movieYear =
        (movie as any)?.year ||
        (movie?.releasedAt ? String(movie.releasedAt).substring(0, 4) : '2026')
    const movieQuality = (movie as any)?.quality_status || 'Full HD Vietsub'
    const movieTypeLabel = !isSeriesMovie
        ? 'Phim Chiếu Rạp'
        : isAnimationMovie
        ? 'Phim Hoạt Hình'
        : 'Phim Bộ'
    const fullSeoTitle = `${movie?.name || ''} ${
        movie?.origin_name ? `(${movie.origin_name})` : ''
    } [${movieQuality}] - Xem ${movieTypeLabel} Mới Nhất | MeoPhim`
    const fullSeoDesc = `Xem phim ${movie?.name || ''} ${
        movie?.origin_name ? `(${movie.origin_name})` : ''
    } năm ${movieYear} chất lượng cao ${movieQuality}. ${cleanDesc.substring(
        0,
        140
    )}... Xem phim online miễn phí tốc độ cao tại MeoPhim.`
    const movieKeywords = `${movie?.name || ''}, xem phim ${movie?.name || ''}, ${
        movie?.origin_name || ''
    }, ${movie?.name || ''} vietsub, ${movie?.name || ''} thuyet minh, ${
        movie?.name || ''
    } full hd, phim ${movie?.genres || ''}, phim ${movieYear}`
    const movieSlugPath = `/xem-phim/${(movie as any)?.slug || movie?._id || currentId}`
    const canonicalSlugUrl = buildAbsoluteUrl(movieSlugPath)

    // Schema.org: Movie or TVSeries Rich Snippet
    const movieSchema = movie
        ? {
              '@context': 'https://schema.org',
              '@type': !isSeriesMovie ? 'Movie' : 'TVSeries',
              name: movie.name,
              alternateName: movie.origin_name || undefined,
              url: canonicalSlugUrl,
              image: imageUrl(poster),
              description: cleanDesc,
              datePublished: movie.releasedAt || `${movieYear}-01-01`,
              countryOfOrigin: (movie as any)?.country || 'Âu Mỹ',
              genre: movie.genres
                  ? movie.genres.split(',').map((g: string) => g.trim())
                  : ['Phim'],
              director: (movie as any)?.director
                  ? {
                        '@type': 'Person',
                        name: (movie as any).director,
                    }
                  : undefined,
              actor:
                  movie.actors && movie.actors.length > 0
                      ? movie.actors.map((a: any) => ({
                            '@type': 'Person',
                            name: typeof a === 'string' ? a : a.name,
                        }))
                      : undefined,
              ...(Number((movie as any)?.numReviews) > 0
                  ? {
                        aggregateRating: {
                            '@type': 'AggregateRating',
                            ratingValue: movie.rating ? Number(movie.rating).toFixed(1) : '5.0',
                            bestRating: '5.0',
                            worstRating: '1.0',
                            ratingCount: Number((movie as any).numReviews),
                        },
                    }
                  : {}),
          }
        : null

    const breadcrumbsSchema = movie
        ? {
              '@context': 'https://schema.org',
              '@type': 'BreadcrumbList',
              itemListElement: [
                  {
                      '@type': 'ListItem',
                      position: 1,
                      name: 'Trang Chủ',
                      item: buildAbsoluteUrl('/phimhay'),
                  },
                  {
                      '@type': 'ListItem',
                      position: 2,
                      name: breadcrumbCategoryLabel,
                      item: buildAbsoluteUrl(breadcrumbCategoryHref),
                  },
                  {
                      '@type': 'ListItem',
                      position: 3,
                      name: movie.name,
                      item: canonicalSlugUrl,
                  },
              ],
          }
        : null

    const seoSchemas = [movieSchema, breadcrumbsSchema].filter(Boolean) as Record<string, any>[]

    const validActors = useMemo(() => {
        if (!movie?.actors || !Array.isArray(movie.actors)) return []
        return movie.actors.filter(
            (a: any) => a && (typeof a === 'string' ? a.trim() : a.name?.trim())
        )
    }, [movie])

    const movieGenres = useMemo(() => {
        if (!movie?.genres) return []
        return movie.genres
            .split(',')
            .map((g: string) => g.trim())
            .filter(Boolean)
    }, [movie?.genres])

    const hasDirectStream = Boolean(
        movie?.playback_url ||
            movie?.hls_url ||
            movie?.url ||
            (movie as any)?.signed_hls_url
    )
    const isStreamTrailerOnly = (movie as any)?.stream_status === 'TRAILER_ONLY'
    const isEpisodesSyncing = Boolean((movie as any)?.episodes_syncing) && !isSyncPollExhausted
    const hasNoEpisodes = currentEpisodes.length === 0
    const hasTrailer = Boolean(movie?.trailer_url && movie.trailer_url.trim())
    const showTrailerNotice = hasNoEpisodes && (isStreamTrailerOnly || !hasDirectStream)

    // Render Player node once in movie/[id].tsx and pass to active Watch Stage (Desktop/Mobile)
    const activeEpisodeSeason = getEpisodeSeason(activeEpisode)
    const activeEpisodeLabel = useMemo(() => {
        if (!activeEpisode) return ''
        if (isSingleMovie) return 'Full HD'
        const rawName = String(activeEpisode.name || '').trim()
        if (hasMultipleSeasons) {
            if (rawName && /mùa|season|phần|\bs\d+/i.test(rawName)) {
                return rawName
            }
            return `Mùa ${activeEpisodeSeason} • ${rawName || `Tập ${activeEpisode.number}`}`
        }
        return rawName || `Tập ${activeEpisode.number}`
    }, [activeEpisode, isSingleMovie, hasMultipleSeasons, activeEpisodeSeason])

    const playerNode =
        movie && showPlayer && activeEpisode ? (
            <Player
                url={cdnStreamUrl(activeEpisode.url)}
                hlsUrl={cdnStreamUrl(
                    activeEpisode.playback_url ||
                        activeEpisode.signed_hls_url ||
                        activeEpisode.hls_url
                )}
                streamType={activeEpisode.stream_type as any}
                servers={activeEpisodeServers}
                activeServerId={activeServerId}
                failedServerIds={failedServerIds}
                onServerChange={(svId, curTime, isAutoFailover) =>
                    handleSwitchServer(svId, curTime, Boolean(isAutoFailover))
                }
                onServerFailed={markServerFailed}
                onResetFailedServers={resetFailedServers}
                onAutoSwitchServer={handleAutoSwitchServer}
                movieTitle={movie.name}
                episodeLabel={activeEpisodeLabel}
                poster={imageUrl(backdropImg)}
                movieId={String(movie._id || movie.slug || id)}
                movieSlug={String(movie.slug || movie._id || id)}
                episodeId={String(activeEpisode._id || '')}
                episodeSlug={String((activeEpisode as any).slug || '')}
                episodeSeason={activeEpisodeSeason}
                episodeNumber={activeEpisode.number}
                audioType={activeAudioType}
                forceResetSeek={forceResetSeek}
                token={userInfo?.token}
                subtitles={activeEpisode.subtitles || movie.subtitles || []}
                useAdBlockProxy={false}
                initialSeekTime={initialSeekTime}
                outroStart={(activeEpisode as any).outro_start}
                theaterMode={theaterMode}
                onToggleTheaterMode={() => setTheaterMode((prev) => !prev)}
                onEndedEpisode={() => {
                    if (autoNext && hasNextEp) {
                        handleNextEpisode()
                    }
                }}
                hasNextEpisode={hasNextEp}
                genres={movie?.genres}
                onTimeUpdate={(t) => {
                    currentPlaybackTimeRef.current = t
                }}
                streamStatus={(movie as any).stream_status}
                trailerUrl={movie.trailer_url}
                onOpenTrailer={() => setIsTrailerModalOpen(true)}
            />
        ) : null

    const watchStageProps: WatchStageProps | null = movie
        ? {
              movie,
              poster,
              backdropImg,
              movieYear,
              breadcrumbCategoryLabel,
              breadcrumbCategoryHref,
              isSingleMovie,
              isSeriesMovie,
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
              serverSections,
              activeServerSectionId: activeServerSection?.id || activeServerSectionId,
              serverGroupTabs,
              selectedServerGroup: selectedServer,
              activeEpisodeServers,
              activeServerId,
              hasPrevEp,
              hasNextEp,
              watchServerNotice: siteConfig.watch_server_notice,
              playerNode,
              onPlayMovieDirect: playMovieDirect,
              onPlayEpisode: playEpisode,
              onSelectServerSection: (secId) =>
                  handleSelectServerSection(secId, currentPlaybackTimeRef.current),
              onSelectServerGroup: handleSelectServerGroup,
              onSwitchServer: (svId) => handleSwitchServer(svId, currentPlaybackTimeRef.current),
              onSelectRangeIndex: setActiveRangeIndex,
              onPrevEpisode: handlePrevEpisode,
              onNextEpisode: handleNextEpisode,
              onToggleAutoNext: () => setAutoNext((prev) => !prev),
              onToggleBookmark: handleToggleBookmark,
              onShare: handleShare,
              onToggleLightsOff: () => setLightsOff((prev) => !prev),
              onToggleTheaterMode: () => setTheaterMode((prev) => !prev),
              onOpenReportModal: () => setShowReportModal(true),
              onOpenTrailerModal: () => setIsTrailerModalOpen(true),
              onRetryFetchEpisodes: handleRetryFetchEpisodes,
          }
        : null

    return (
        <div className="min-h-screen bg-[var(--bg-base)] text-slate-200">
            {loading && !movie && !loadingTimedOut ? (
                <div className="py-24 flex justify-center">
                    <Loader />
                </div>
            ) : (error || loadingTimedOut) && !movie ? (
                <div className="w-full max-w-[1600px] mx-auto px-4 sm:px-8 py-16 text-center">
                    <Message>
                        {error ||
                            'Hệ thống đang tải dữ liệu phim lâu hơn bình thường. Vui lòng bấm thử lại để kết nối lại.'}
                    </Message>
                    <button
                        type="button"
                        onClick={() => currentId && dispatch(detailMovie(currentId))}
                        className="mt-4 px-6 py-2.5 rounded-xl bg-gradient-to-r from-[#FF5500] to-[#E50914] hover:brightness-110 text-white font-bold transition shadow-lg shadow-[#FF5500]/25"
                    >
                        Tải lại dữ liệu
                    </button>
                </div>
            ) : movie && watchStageProps ? (
                <>
                    <Meta
                        title={fullSeoTitle}
                        description={fullSeoDesc}
                        keywords={movieKeywords}
                        image={imageUrl(poster)}
                        canonical={canonicalSlugUrl}
                        type={!isSeriesMovie ? 'video.movie' : 'video.tv_show'}
                        schemaData={seoSchemas}
                    />

                    {/* Notification Toast (Standard Stacking Level: z-[100]) */}
                    {bookmarkMsg && (
                        <div className="fixed bottom-6 right-6 z-[100] px-5 py-3 rounded-2xl bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white font-bold text-xs shadow-2xl shadow-[#FF5500]/40 border border-white/20 animate-bounce">
                            {bookmarkMsg}
                        </div>
                    )}

                    {/* Lights Off Dimming Overlay */}
                    {lightsOff && (
                        <div
                            className="fixed inset-0 bg-black/90 z-30 transition-opacity duration-500 cursor-pointer"
                            onClick={() => setLightsOff(false)}
                            title="Bấm vào khoảng tối để bật đèn"
                        />
                    )}

                    {/* ========================================================================= */}
                    {/* 1. PERSISTENT WATCH STAGE (RESPONSIVE DESKTOP & MOBILE, ZERO UNMOUNT)     */}
                    {/* ========================================================================= */}
                    <div
                        ref={playerSectionRef}
                        className={`w-full bg-[#07070B] border-b border-white/[0.06] relative ${
                            lightsOff ? 'z-40' : 'z-10'
                        }`}
                    >
                        <WatchStage {...watchStageProps} />
                    </div>

                    {/* ========================================================================= */}
                    {/* 2. MAIN CONTENT CONTAINER                                                 */}
                    {/* ========================================================================= */}
                    <main className="max-w-[1680px] mx-auto px-4 sm:px-6 lg:px-12 xl:px-16 py-6 sm:py-8">
                        {/* Header Ad Slot */}
                        <div className="mb-6">
                            <AdSlot position="header_banner" />
                        </div>

                        {/* Watch Custom Banner Notice */}
                        {siteConfig.watch_custom_banner && (
                            <div className="mb-6 p-4 rounded-2xl bg-[#13131A] border border-[#FF5500]/30 text-center text-xs font-bold text-[#FF5500] shadow-lg">
                                📢 {siteConfig.watch_custom_banner}
                            </div>
                        )}

                        {/* Watch Below Player Ad Slot (maps legacy next_ep_card cleanly) */}
                        <div className="mb-6">
                            <AdSlot position="watch_below_player" />
                        </div>

                        {/* --------------------------------------------------------------------- */}
                        {/* 2.1 MOVIE DETAILS, BORDERLESS CAST STRIP & HOT RANKING SIDEBAR        */}
                        {/* --------------------------------------------------------------------- */}
                        <div className="grid lg:grid-cols-[1fr_360px] gap-10 mt-6">
                            {/* Left Main Column */}
                            <div className="space-y-8">
                                {/* Poster + Info Header */}
                                <div className="flex flex-col sm:flex-row gap-6">
                                    {/* 2:3 Poster */}
                                    <div className="w-36 sm:w-44 shrink-0 aspect-[2/3] rounded-2xl overflow-hidden bg-[#13131A] border border-white/[0.08] shadow-2xl relative">
                                        <img
                                            src={imageUrl(poster)}
                                            alt={movie.name}
                                            referrerPolicy="no-referrer"
                                            onError={(e: any) => {
                                                e.currentTarget.src = FALLBACK_POSTER
                                            }}
                                            className="w-full h-full object-cover"
                                        />
                                    </div>

                                    {/* Metadata & Clean Description */}
                                    <div className="flex-1 min-w-0">
                                        <h1 className="text-2xl md:text-3xl font-extrabold text-white tracking-tight">
                                            {movie.name}
                                        </h1>
                                        {movie.origin_name && (
                                            <p className="text-sm text-slate-400 mt-1 font-medium">
                                                {movie.origin_name}
                                            </p>
                                        )}

                                        {/* Metadata Badges Row */}
                                        <div className="flex flex-wrap items-center gap-2.5 mt-3.5 text-xs md:text-sm text-slate-300">
                                            <span className="inline-flex items-center gap-1 text-[#FF5500] font-bold">
                                                <FaStar className="text-amber-400" />
                                                <span>
                                                    {movie.rating
                                                        ? Number(movie.rating).toFixed(1)
                                                        : '5.0'}
                                                </span>
                                            </span>
                                            <span className="text-slate-600">•</span>
                                            <span>{movieYear}</span>
                                            <span className="text-slate-600">•</span>
                                            <span>{(movie as any)?.country || 'Quốc tế'}</span>
                                            <span className="text-slate-600">•</span>
                                            <span className="bg-white/[0.08] px-2 py-0.5 rounded-lg text-xs font-bold text-white">
                                                T16
                                            </span>
                                            <span className="text-slate-600">•</span>
                                            <span className="bg-gradient-to-r from-[#FF5500]/20 to-[#E50914]/20 border border-[#FF5500]/40 text-[#FF5500] px-2 py-0.5 rounded-lg text-xs font-bold">
                                                {movieQuality}
                                            </span>
                                            <span className="text-slate-600">•</span>
                                            <span>
                                                {Number(movie.views || 0).toLocaleString()} lượt xem
                                            </span>
                                        </div>

                                        {/* Genre Pills */}
                                        {movieGenres.length > 0 && (
                                            <div className="flex flex-wrap gap-2 mt-4">
                                                {movieGenres.map((g: string) => (
                                                    <Link
                                                        key={g}
                                                        href={`/loc-phim?genre=${encodeURIComponent(
                                                            g
                                                        )}`}
                                                    >
                                                        <a className="bg-white/[0.05] hover:bg-white/[0.1] hover:text-[#FF5500] text-slate-300 text-xs px-3.5 py-1.5 rounded-full transition-all duration-200 hover:-translate-y-0.5 font-medium">
                                                            {g}
                                                        </a>
                                                    </Link>
                                                ))}
                                            </div>
                                        )}

                                        {/* Sanitized Synopsis with Clean Expandable Toggle */}
                                        <div className="text-slate-300/90 leading-relaxed text-sm md:text-[15px] mt-4">
                                            <p className={expandDesc ? '' : 'line-clamp-3'}>
                                                {cleanDesc}
                                            </p>
                                            {isLongDesc && (
                                                <button
                                                    type="button"
                                                    onClick={() => setExpandDesc(!expandDesc)}
                                                    className="text-[#FF5500] hover:text-[#ff7733] font-semibold text-xs mt-2 transition-colors inline-flex items-center gap-1 cursor-pointer"
                                                >
                                                    <span>
                                                        {expandDesc ? 'Thu gọn' : 'Xem thêm'}
                                                    </span>
                                                </button>
                                            )}
                                        </div>
                                    </div>
                                </div>

                                {/* Native In-Feed Ad Slot */}
                                <div className="my-6">
                                    <AdSlot position="native_infeed" />
                                </div>

                                {/* Khu vực Bình luận & Đánh giá */}
                                <section className="pt-2">
                                    <div className="flex flex-wrap items-center justify-between gap-4 mb-6">
                                        <h3 className="text-xl font-bold text-white flex items-center gap-2">
                                            <span>Bình luận & Đánh giá</span>
                                            <span className="text-xs text-slate-400 font-normal">
                                                ({movie.numReviews || 0} lượt)
                                            </span>
                                        </h3>
                                        <button
                                            type="button"
                                            onClick={() =>
                                                reviewFormRef.current?.scrollIntoView({
                                                    behavior: 'smooth',
                                                    block: 'center',
                                                })
                                            }
                                            className="px-4 py-2 rounded-xl bg-white/[0.05] hover:bg-white/[0.1] text-xs font-semibold text-[#FF5500] border border-[#FF5500]/30 transition-all hover:-translate-y-0.5"
                                        >
                                            + Viết Đánh Giá
                                        </button>
                                    </div>

                                    {/* Form gửi đánh giá */}
                                    <div
                                        ref={reviewFormRef}
                                        className="bg-[#13131A]/80 backdrop-blur-xl border border-white/[0.07] rounded-2xl p-5 mb-6"
                                    >
                                        {userInfo ? (
                                            <form onSubmit={submitHandler} className="space-y-4">
                                                <div>
                                                    <label className="block text-xs font-semibold text-slate-400 mb-2">
                                                        Chấm điểm phim
                                                    </label>
                                                    <div className="flex items-center gap-2">
                                                        {[1, 2, 3, 4, 5].map((star) => (
                                                            <button
                                                                key={star}
                                                                type="button"
                                                                onClick={() => setRating(star)}
                                                                className={`text-lg transition-transform hover:scale-110 ${
                                                                    star <= rating
                                                                        ? 'text-[#FF5500]'
                                                                        : 'text-slate-600'
                                                                }`}
                                                            >
                                                                <FaStar />
                                                            </button>
                                                        ))}
                                                        <span className="text-xs text-slate-300 font-semibold ml-2">
                                                            {rating}/5 Sao (
                                                            {rating === 5
                                                                ? 'Tuyệt vời'
                                                                : rating === 4
                                                                ? 'Rất hay'
                                                                : rating === 3
                                                                ? 'Bình thường'
                                                                : rating === 2
                                                                ? 'Tạm được'
                                                                : 'Kém'}
                                                            )
                                                        </span>
                                                    </div>
                                                </div>

                                                <div>
                                                    <label className="block text-xs font-semibold text-slate-400 mb-1.5">
                                                        Bình luận của bạn
                                                    </label>
                                                    <textarea
                                                        rows={3}
                                                        required
                                                        value={comment}
                                                        onChange={(e) => setComment(e.target.value)}
                                                        placeholder="Chia sẻ cảm nhận của bạn về bộ phim này..."
                                                        className="w-full bg-[#0A0A0F] border border-white/[0.08] rounded-xl p-3.5 text-sm text-slate-200 focus:outline-none focus:border-[#FF5500] resize-none transition"
                                                    />
                                                </div>

                                                {errorMovieReview && (
                                                    <div className="text-rose-400 text-xs font-medium">
                                                        {errorMovieReview}
                                                    </div>
                                                )}

                                                <div className="flex justify-end">
                                                    <button
                                                        type="submit"
                                                        className="bg-gradient-to-r from-[#FF5500] to-[#E50914] hover:brightness-110 text-white font-semibold px-6 py-2.5 rounded-xl text-sm transition-all shadow-lg shadow-[#FF5500]/25 hover:-translate-y-0.5 active:scale-95"
                                                    >
                                                        Gửi Đánh Giá
                                                    </button>
                                                </div>
                                            </form>
                                        ) : (
                                            <div className="text-center py-6 text-sm text-slate-400">
                                                <span>Vui lòng </span>
                                                <Link href={`/login?redirect=${encodeURIComponent(router.asPath || `/xem-phim/${currentId}`)}`}>
                                                    <a className="text-[#FF5500] font-bold hover:underline">
                                                        đăng nhập
                                                    </a>
                                                </Link>
                                                <span>
                                                    {' '}
                                                    để gửi bình luận và đánh giá phim.
                                                </span>
                                            </div>
                                        )}
                                    </div>

                                    {/* Danh sách đánh giá */}
                                    <div className="space-y-4">
                                        {movie.reviews && movie.reviews.length > 0 ? (
                                            movie.reviews.map((rev: any) => (
                                                <div
                                                    key={rev._id}
                                                    className="bg-[#13131A]/60 border border-white/[0.06] rounded-2xl p-4"
                                                >
                                                    <div className="flex flex-wrap items-center justify-between gap-3 mb-2">
                                                        <div className="flex items-center gap-3">
                                                            <div className="w-9 h-9 rounded-full bg-[#1A1A24] border border-white/10 flex items-center justify-center text-sm font-bold text-[#FF5500]">
                                                                {rev.name ? (
                                                                    rev.name.charAt(0).toUpperCase()
                                                                ) : (
                                                                    <FaUserCircle />
                                                                )}
                                                            </div>
                                                            <div>
                                                                <h5 className="font-semibold text-sm text-white">
                                                                    {rev.name}
                                                                </h5>
                                                                <p className="text-[11px] text-slate-400">
                                                                    {rev.createdAt
                                                                        ? rev.createdAt.substring(
                                                                              0,
                                                                              10
                                                                          )
                                                                        : 'Khán giả'}
                                                                </p>
                                                            </div>
                                                        </div>
                                                        <div className="flex items-center gap-1.5 bg-black/40 px-2.5 py-1 rounded-lg border border-white/5">
                                                            <Rating
                                                                value={rev.rating}
                                                                color="#FF5500"
                                                            />
                                                            <span className="text-xs font-bold text-[#FF5500] ml-1">
                                                                {rev.rating}.0
                                                            </span>
                                                        </div>
                                                    </div>
                                                    <p className="text-sm text-slate-300 leading-relaxed mt-2">
                                                        {rev.comment}
                                                    </p>
                                                </div>
                                            ))
                                        ) : (
                                            <div className="text-center py-8 text-sm text-slate-400 bg-[#13131A]/40 border border-white/[0.05] rounded-2xl">
                                                Chưa có bình luận nào cho bộ phim này. Hãy là người
                                                đầu tiên để lại đánh giá!
                                            </div>
                                        )}
                                    </div>
                                </section>

                                {/* Bottom Recommended Movies (6-column MovieCard grid) */}
                                {relatedMovies.length > 0 && (
                                    <section className="pt-4">
                                        <h3 className="text-xl font-bold text-white mb-5 flex items-center gap-2.5">
                                            <span className="w-1.5 h-5 bg-gradient-to-b from-[#FF5500] to-[#E50914] rounded-full" />
                                            <span>Phim Đề Xuất Liên Quan</span>
                                        </h3>
                                        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3.5 sm:gap-4 md:gap-5">
                                            {relatedMovies.map((rel) => (
                                                <MovieCard key={rel._id} movie={rel} />
                                            ))}
                                        </div>
                                    </section>
                                )}
                            </div>

                            {/* Right Sidebar Column (360px): Borderless Cast Strip & Hot Ranking Sidebar */}
                            <div className="space-y-8">
                                {/* Borderless Cast Strip */}
                                <div>
                                    <div className="mb-4 text-xs text-slate-400 pb-3 border-b border-white/[0.06]">
                                        <span>Đạo diễn: </span>
                                        <span className="text-white font-semibold ml-1">
                                            {(movie as any)?.director || 'Đang cập nhật'}
                                        </span>
                                    </div>

                                    <h4 className="text-sm font-bold text-white uppercase tracking-wider mb-4 flex items-center gap-2">
                                        <span className="w-1.5 h-4 bg-gradient-to-b from-[#FF5500] to-[#E50914] rounded-full" />
                                        <span>Diễn viên chính</span>
                                    </h4>

                                    {validActors.length > 0 ? (
                                        <div className="flex flex-wrap items-center gap-2.5">
                                            {validActors.map((actor: any, idx: number) => {
                                                const actorName =
                                                    typeof actor === 'string'
                                                        ? actor
                                                        : actor?.name || ''
                                                return (
                                                    <CastActorItem
                                                        key={
                                                            (typeof actor === 'object' &&
                                                                actor?._id) ||
                                                            `${actorName}-${idx}`
                                                        }
                                                        actor={actor}
                                                    />
                                                )
                                            })}
                                        </div>
                                    ) : (
                                        <p className="text-xs text-slate-400">
                                            Thông tin diễn viên đang được cập nhật.
                                        </p>
                                    )}
                                </div>

                                {/* Sidebar Banner Ad Slot */}
                                <AdBanner position="sidebar_banner" className="my-4" />

                                {/* Borderless Hot Ranking Sidebar */}
                                {relatedMovies.length > 0 && (
                                    <div>
                                        <h4 className="text-sm font-bold text-white uppercase tracking-wider mb-4 flex items-center gap-2">
                                            <span className="w-1.5 h-4 bg-gradient-to-b from-[#FF5500] to-[#E50914] rounded-full" />
                                            <span>Bảng Xếp Hạng Phim Hot</span>
                                        </h4>

                                        <div className="space-y-1.5">
                                            {relatedMovies.slice(0, 5).map((hotMovie, index) => {
                                                const rank = index + 1
                                                const rankBadgeClass =
                                                    rank <= 3
                                                        ? 'bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white shadow-md font-black'
                                                        : 'bg-white/[0.06] text-slate-400 font-bold'
                                                const hotSlug =
                                                    (hotMovie as any).slug || hotMovie._id
                                                const hotPoster =
                                                    hotMovie.poster_url ||
                                                    hotMovie.thumb_url ||
                                                    hotMovie.image
                                                const hotYear =
                                                    (hotMovie as any).year ||
                                                    (hotMovie.releasedAt
                                                        ? hotMovie.releasedAt.substring(0, 4)
                                                        : '2026')

                                                return (
                                                    <Link
                                                        key={hotMovie._id}
                                                        href={`/movie/${hotSlug}`}
                                                    >
                                                        <a className="group hover:bg-white/[0.04] p-2.5 rounded-2xl transition-all duration-300 hover:translate-x-1.5 flex items-center gap-3">
                                                            <span
                                                                className={`w-6 h-6 rounded-lg flex items-center justify-center text-xs shrink-0 ${rankBadgeClass}`}
                                                            >
                                                                {rank}
                                                            </span>
                                                            <img
                                                                src={imageUrl(hotPoster)}
                                                                alt={hotMovie.name}
                                                                loading="lazy"
                                                                decoding="async"
                                                                referrerPolicy="no-referrer"
                                                                onError={(e: any) => {
                                                                    e.currentTarget.src =
                                                                        FALLBACK_POSTER
                                                                }}
                                                                className="w-12 h-16 rounded-xl object-cover shrink-0 bg-[#13131A]"
                                                            />
                                                            <div className="min-w-0 flex-1">
                                                                <h5 className="text-sm font-semibold text-white group-hover:text-[#FF5500] line-clamp-1 transition-colors">
                                                                    {hotMovie.name}
                                                                </h5>
                                                                <p className="text-xs text-slate-400 mt-1 flex items-center gap-2">
                                                                    <span>{hotYear}</span>
                                                                    <span>•</span>
                                                                    <span>
                                                                        {(
                                                                            hotMovie.views || 0
                                                                        ).toLocaleString()}{' '}
                                                                        lượt
                                                                    </span>
                                                                </p>
                                                            </div>
                                                        </a>
                                                    </Link>
                                                )
                                            })}
                                        </div>
                                    </div>
                                )}
                            </div>
                        </div>

                        {/* Footer Ad Slot */}
                        <div className="mt-10">
                            <AdSlot position="footer_banner" />
                        </div>

                        {/* ===================================================================== */}
                        {/* 3. REPORT BROKEN LINK MODAL (LUCIAN GLASS & SHIMMER SUBMIT)           */}
                        {/* ===================================================================== */}
                        {showReportModal && (
                            <div className="fixed inset-0 z-[90] flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm">
                                <div className="bg-[#13131A] backdrop-blur-2xl border border-white/[0.1] rounded-2xl p-6 sm:p-8 max-w-lg w-full text-white shadow-2xl relative">
                                    <button
                                        type="button"
                                        onClick={() => setShowReportModal(false)}
                                        className="absolute top-5 right-5 w-8 h-8 rounded-full bg-white/[0.05] hover:bg-white/[0.1] text-slate-400 hover:text-white flex items-center justify-center transition"
                                        title="Đóng"
                                    >
                                        <FaTimes />
                                    </button>

                                    <div className="flex items-center space-x-3 mb-6">
                                        <div className="w-11 h-11 rounded-xl bg-gradient-to-br from-[#FF5500]/20 to-[#E50914]/20 border border-[#FF5500]/30 text-[#FF5500] flex items-center justify-center">
                                            <FaExclamationTriangle className="text-lg" />
                                        </div>
                                        <div>
                                            <h3 className="text-lg font-bold">
                                                Báo Cáo Sự Cố Phát Phim
                                            </h3>
                                            <p className="text-xs text-slate-400">
                                                Hỗ trợ kỹ thuật sẽ kiểm tra và sửa đổi trong giây
                                                lát
                                            </p>
                                        </div>
                                    </div>

                                    <form onSubmit={handleSubmitReport} className="space-y-4">
                                        <div>
                                            <label className="block text-xs font-semibold text-slate-400 mb-1.5">
                                                Loại Sự Cố
                                            </label>
                                            <select
                                                value={reportIssueType}
                                                onChange={(e) => setReportIssueType(e.target.value)}
                                                className="w-full bg-[#0A0A0F] border border-white/[0.1] rounded-xl p-3 text-sm text-slate-200 focus:outline-none focus:border-[#FF5500]"
                                            >
                                                <option value="broken_link">
                                                    Video bị hỏng / Không thể tải
                                                </option>
                                                <option value="wrong_episode">
                                                    Sai tập / Lệch nội dung
                                                </option>
                                                <option value="audio_sync">
                                                    Lệch tiếng / Mất âm thanh
                                                </option>
                                                <option value="subtitle_issue">
                                                    Lỗi phụ đề / Lệch sub
                                                </option>
                                                <option value="buffering">
                                                    Tốc độ chậm / Giật lag liên tục
                                                </option>
                                                <option value="other">Vấn đề khác</option>
                                            </select>
                                        </div>

                                        <div>
                                            <label className="block text-xs font-semibold text-slate-400 mb-1.5">
                                                Chi Tiết Sự Cố (Tùy chọn)
                                            </label>
                                            <textarea
                                                rows={3}
                                                value={reportDesc}
                                                onChange={(e) => setReportDesc(e.target.value)}
                                                placeholder="Mô tả chi tiết lỗi (VD: Phút 15 bị đứng hình...)"
                                                className="w-full bg-[#0A0A0F] border border-white/[0.1] rounded-xl p-3 text-sm text-slate-200 focus:outline-none focus:border-[#FF5500] resize-none"
                                            />
                                        </div>

                                        <div className="flex justify-end space-x-3 pt-3 border-t border-white/[0.08]">
                                            <button
                                                type="button"
                                                onClick={() => setShowReportModal(false)}
                                                className="px-5 py-2.5 rounded-xl bg-white/[0.05] hover:bg-white/[0.1] text-slate-300 hover:text-white font-medium text-sm transition"
                                            >
                                                Hủy
                                            </button>
                                            <button
                                                type="submit"
                                                disabled={submittingReport}
                                                className="relative overflow-hidden group px-6 py-2.5 rounded-xl bg-gradient-to-r from-[#FF5500] to-[#E50914] text-white font-bold text-sm shadow-[0_6px_20px_rgba(255,85,0,0.4)] transition-all duration-300 hover:-translate-y-0.5 active:scale-95 disabled:opacity-50"
                                            >
                                                <span className="absolute inset-0 -translate-x-full group-hover:translate-x-full transition-transform duration-700 bg-gradient-to-r from-transparent via-white/25 to-transparent pointer-events-none" />
                                                <span className="relative z-10">
                                                    {submittingReport
                                                        ? 'Đang Gửi...'
                                                        : 'Gửi Báo Lỗi'}
                                                </span>
                                            </button>
                                        </div>
                                    </form>
                                </div>
                            </div>
                        )}

                        {/* --------------------------------------------------------------------- */}
                        {/* 2.6 HIGH-DEF TRAILER MODAL DIALOG                                     */}
                        {/* --------------------------------------------------------------------- */}
                        {isTrailerModalOpen && (
                            <div
                                className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/85 backdrop-blur-md animate-in fade-in duration-200"
                                onClick={() => setIsTrailerModalOpen(false)}
                            >
                                <div
                                    className="relative w-full max-w-4xl bg-[#111111] border border-white/10 rounded-2xl overflow-hidden shadow-2xl"
                                    onClick={(e) => e.stopPropagation()}
                                >
                                    <div className="flex items-center justify-between px-5 py-3.5 border-b border-white/[0.08] bg-[#16161F]">
                                        <div className="flex items-center gap-2.5">
                                            <div className="w-8 h-8 rounded-lg bg-gradient-to-r from-[#FF5500] to-[#E50914] flex items-center justify-center text-white">
                                                <FaFilm className="text-xs" />
                                            </div>
                                            <div>
                                                <h3 className="text-sm font-bold text-white">
                                                    Trailer Chính Thức
                                                </h3>
                                                <p className="text-xs text-slate-400 truncate max-w-md">
                                                    {movie.name}
                                                </p>
                                            </div>
                                        </div>
                                        <button
                                            type="button"
                                            onClick={() => setIsTrailerModalOpen(false)}
                                            className="w-8 h-8 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] text-slate-400 hover:text-white flex items-center justify-center transition"
                                            aria-label="Đóng"
                                        >
                                            <FaTimes className="text-sm" />
                                        </button>
                                    </div>
                                    <div className="relative aspect-video w-full bg-black">
                                        {movie?.trailer_url && isDirectTrailerVideoUrl(movie.trailer_url) ? (
                                            <video
                                                src={cdnStreamUrl(movie.trailer_url)}
                                                controls
                                                autoPlay
                                                playsInline
                                                className="w-full h-full object-contain bg-black"
                                            />
                                        ) : (
                                            <div className="w-full h-full flex flex-col items-center justify-center text-slate-400 p-6 text-center space-y-2">
                                                <FaFilm className="text-3xl text-slate-600 mb-1" />
                                                <p className="text-sm font-semibold text-white/90">
                                                    Trailer trực tiếp chưa khả dụng trên trình phát nội bộ.
                                                </p>
                                                <p className="text-xs text-slate-400 max-w-md">
                                                    Hệ thống không nhúng trình phát bên thứ ba để bảo vệ tốc độ tải và quyền riêng tư của bạn.
                                                </p>
                                            </div>
                                        )}
                                    </div>
                                </div>
                            </div>
                        )}
                    </main>
                </>
            ) : null}
        </div>
    )
}

export const getServerSideProps: GetServerSideProps = async (context) => {
    const { id } = context.params || {}
    if (!id || typeof id !== 'string' || !/^[a-zA-Z0-9._-]+$/.test(id) || id.includes('..')) {
        return { notFound: true }
    }

    if (context.res) {
        context.res.setHeader('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
    }

    const backendUrl =
        process.env.INTERNAL_API_URL || process.env.BACKEND_URL || 'http://127.0.0.1:8000'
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

    try {
        const controller = new AbortController()
        const timeoutId = setTimeout(() => controller.abort(), 8000)
        const res = await fetch(`${backendUrl}/api/movies/${encodeURIComponent(id)}/`, {
            signal: controller.signal as any,
            headers: ssrHeaders,
        })
        clearTimeout(timeoutId)
        if (!res.ok) {
            if (res.status === 404) {
                return { notFound: true }
            }
            if (res.status === 429 || res.status >= 500) {
                if (context.res) {
                    context.res.statusCode = 503
                    context.res.setHeader('Retry-After', '60')
                    context.res.setHeader('Cache-Control', 'no-store, no-cache, must-revalidate')
                }
                return {
                    props: {
                        initialMovie: null,
                        initialError: 'Máy chủ tạm thời bận, vui lòng thử lại sau giây lát.',
                    },
                }
            }
            return {
                props: {
                    initialMovie: null,
                    initialError: 'Máy chủ tạm thời bận, vui lòng thử lại sau giây lát.',
                },
            }
        }
        const initialMovie = await res.json()
        if (!initialMovie || (!initialMovie._id && !initialMovie.name && !initialMovie.slug)) {
            return { notFound: true }
        }

        // Allow short edge/CDN micro-caching for playable movies while keeping syncing/error responses uncached
        const hasEpisodes =
            (Array.isArray(initialMovie?.episodes) && initialMovie.episodes.length > 0) ||
            (Array.isArray(initialMovie?.server_sections) &&
                initialMovie.server_sections.some(
                    (s: any) =>
                        (Array.isArray(s?.episodes) && s.episodes.length > 0) ||
                        (Array.isArray(s?.server_groups) &&
                            s.server_groups.some(
                                (g: any) => Array.isArray(g?.episodes) && g.episodes.length > 0
                            ))
                )) ||
            (Array.isArray(initialMovie?.server_groups) &&
                initialMovie.server_groups.some(
                    (g: any) => Array.isArray(g?.episodes) && g.episodes.length > 0
                ))
        const hasDirectSource = Boolean(
            initialMovie?.playback_url ||
                initialMovie?.signed_hls_url ||
                initialMovie?.hls_url ||
                initialMovie?.url
        )
        const isPlayable =
            !Boolean(initialMovie?.episodes_syncing) &&
            (hasEpisodes || hasDirectSource || initialMovie?.stream_status === 'TRAILER_ONLY')

        if (context.res) {
            context.res.setHeader(
                'Cache-Control',
                isPlayable
                    ? 'public, s-maxage=60, stale-while-revalidate=300'
                    : 'no-store, no-cache, must-revalidate, max-age=0'
            )
        }

        // 301 Permanent Redirect: Chuyển hướng sạch sẽ sang kiến trúc OTT 2 bước (/phim/[slug] và /xem-phim/[slug])
        const targetSlug = initialMovie?.slug || id
        const extraParams = new URLSearchParams()
        Object.entries(context.query || {}).forEach(([k, v]) => {
            if (k !== 'id' && v !== undefined) {
                extraParams.set(k, Array.isArray(v) ? v[0] : String(v))
            }
        })
        const hasEpisode = Boolean(context.query?.ep)
        const qs = extraParams.toString()
        const targetPath = hasEpisode
            ? `/xem-phim/${encodeURIComponent(targetSlug)}`
            : `/phim/${encodeURIComponent(targetSlug)}`
        return {
            redirect: {
                destination: `${targetPath}${qs ? `?${qs}` : ''}`,
                permanent: true,
            },
        }

        return {
            props: {
                initialMovie,
                initialError: null,
            },
        }
    } catch (err: any) {
        if (context.res) {
            context.res.statusCode = 503
            context.res.setHeader('Retry-After', '60')
            context.res.setHeader('Cache-Control', 'no-store, no-cache, must-revalidate')
        }
        return {
            props: {
                initialMovie: null,
                initialError: 'Máy chủ tạm thời bận, vui lòng thử lại sau giây lát.',
            },
        }
    }
}

export default MovieScreen
