import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useRouter } from 'next/router'
import { useSelector } from 'react-redux'
import { Eye, EyeOff, Lock } from 'lucide-react'
import type { ReduxState } from 'store'
import api, { extractApiError } from 'utils/api'

export interface WatchTogetherPublicConfig {
    is_enabled: boolean
    enable_voice_chat: boolean
    enable_fun_interactions: boolean
    max_rooms_per_user: number
    max_users_per_room: number
    max_voice_speakers_per_room: number
    default_slow_mode_seconds: number
}

export interface WatchRoomSummary {
    code: string
    host_id: number
    host_username?: string
    movie_id?: string
    movie_slug?: string
    movie_title?: string
    movie_poster?: string
    episode_id?: string
    episode_name?: string
    privacy: 'public' | 'private' | 'whitelist'
    has_password?: boolean
    member_count: number
    voice_count: number
    is_playing?: boolean
    can_join?: boolean
    created_at?: number
}

export interface WatchTogetherInvite {
    id: string
    room_code: string
    movie_title?: string
    movie_poster?: string
    from_user_id: number
    from_username: string
    message?: string
    created_at?: number
}

// Module + sessionStorage cache for /api/watch-together/config/
const CONFIG_STORAGE_KEY = 'meophim_wt_public_config_v1'
const CONFIG_TTL_MS = 5 * 60 * 1000

let cachedConfig: WatchTogetherPublicConfig | null = null
let cachedConfigAt = 0
let inflightConfigPromise: Promise<WatchTogetherPublicConfig | null> | null = null

function readSessionCachedConfig(): WatchTogetherPublicConfig | null {
    if (typeof window === 'undefined') return null
    try {
        const raw = window.sessionStorage.getItem(CONFIG_STORAGE_KEY)
        if (!raw) return null
        const parsed = JSON.parse(raw)
        if (parsed && parsed.data && typeof parsed.ts === 'number' && Date.now() - parsed.ts < CONFIG_TTL_MS) {
            return parsed.data as WatchTogetherPublicConfig
        }
    } catch {
        // Ignore storage errors
    }
    return null
}

function writeSessionCachedConfig(data: WatchTogetherPublicConfig) {
    if (typeof window === 'undefined') return
    try {
        window.sessionStorage.setItem(
            CONFIG_STORAGE_KEY,
            JSON.stringify({ ts: Date.now(), data })
        )
    } catch {
        // Ignore storage errors
    }
}

export async function fetchWatchTogetherConfig(): Promise<WatchTogetherPublicConfig | null> {
    if (cachedConfig && Date.now() - cachedConfigAt < CONFIG_TTL_MS) {
        return cachedConfig
    }
    const fromSession = readSessionCachedConfig()
    if (fromSession) {
        cachedConfig = fromSession
        cachedConfigAt = Date.now()
        return fromSession
    }
    if (inflightConfigPromise) {
        return inflightConfigPromise
    }
    inflightConfigPromise = api
        .get('/api/watch-together/config/')
        .then((res) => {
            const data = res.data as WatchTogetherPublicConfig
            if (data && typeof data.is_enabled === 'boolean') {
                cachedConfig = data
                cachedConfigAt = Date.now()
                writeSessionCachedConfig(data)
                return data
            }
            return null
        })
        .catch(() => null)
        .finally(() => {
            inflightConfigPromise = null
        })
    return inflightConfigPromise
}

export function getUserTokenHeaders(userInfo?: any): Record<string, string> | undefined {
    const token = userInfo?.token
    if (typeof token === 'string' && token.trim()) {
        return { Authorization: `Bearer ${token.trim()}` }
    }
    return undefined
}

/**
 * Lightweight hook used by HeaderDesktop & HeaderMobile Notification Bell
 * to poll Watch Together invites every 60s (only when tab is visible).
 */
export function useWatchTogetherInvites(userInfo: any) {
    const [invites, setInvites] = useState<WatchTogetherInvite[]>([])
    const [loading, setLoading] = useState(false)
    const [seenIds, setSeenIds] = useState<string[]>([])
    const userId = userInfo?.id ?? userInfo?._id ?? null
    const token = userInfo?.token ?? ''

    const fetchInvites = useCallback(async () => {
        if (!userId) {
            setInvites([])
            return
        }
        setLoading(true)
        try {
            const res = await api.get('/api/watch-together/invites/', {
                headers: token ? { Authorization: `Bearer ${token}` } : undefined,
            })
            const list: WatchTogetherInvite[] = Array.isArray(res.data?.results)
                ? res.data.results
                : []
            setInvites(list)
        } catch {
            // Silent fail for background poll
        } finally {
            setLoading(false)
        }
    }, [userId, token])

    const dismissInvite = useCallback(
        async (inviteId: string) => {
            setInvites((prev) => prev.filter((item) => item.id !== inviteId))
            try {
                await api.delete(`/api/watch-together/invites/${encodeURIComponent(inviteId)}/`, undefined, {
                    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
                })
            } catch {
                // Re-sync if failed
                fetchInvites()
            }
        },
        [token, fetchInvites]
    )

    const markInvitesSeen = useCallback(() => {
        setSeenIds((prev) => {
            const merged = new Set(prev)
            invites.forEach((inv) => merged.add(inv.id))
            return Array.from(merged)
        })
    }, [invites])

    useEffect(() => {
        if (!userId) {
            setInvites([])
            setSeenIds([])
            return
        }

        let cancelled = false
        const run = () => {
            if (cancelled) return
            if (typeof document !== 'undefined' && document.hidden) return
            fetchInvites()
        }

        run()
        const interval = window.setInterval(run, 60_000)

        const handleVisibility = () => {
            if (!document.hidden && !cancelled) {
                fetchInvites()
            }
        }
        document.addEventListener('visibilitychange', handleVisibility)

        return () => {
            cancelled = true
            window.clearInterval(interval)
            document.removeEventListener('visibilitychange', handleVisibility)
        }
    }, [userId, fetchInvites])

    const hasUnreadInvites = useMemo(() => {
        if (invites.length === 0) return false
        const seenSet = new Set(seenIds)
        return invites.some((inv) => !seenSet.has(inv.id))
    }, [invites, seenIds])

    return {
        invites,
        loadingInvites: loading,
        hasUnreadInvites,
        refreshInvites: fetchInvites,
        dismissInvite,
        markInvitesSeen,
    }
}

const WatchTogetherIcon: React.FC<{ size?: number; className?: string }> = ({
    size = 18,
    className = '',
}) => (
    <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.9"
        strokeLinecap="round"
        strokeLinejoin="round"
        className={className}
        aria-hidden="true"
    >
        <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
        <circle cx="9" cy="7" r="3.5" />
        <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
        <path d="M16 3.13a3.5 3.5 0 0 1 0 6.75" />
    </svg>
)

const PRIVACY_LABEL: Record<string, string> = {
    public: 'Công khai',
    private: 'Riêng tư',
    whitelist: 'Danh sách',
}

export interface WatchTogetherMovieContext {
    movie_id?: string
    movie_slug?: string
    movie_title?: string
    movie_poster?: string
    episode_id?: string
    episode_name?: string
}

export interface WatchTogetherPopoverProps {
    isOpen: boolean
    onToggle: () => void
    onClose: () => void
    userInfo?: any
    mobile?: boolean
    externalInvitesCount?: number
    movieContext?: WatchTogetherMovieContext | null
    defaultShowCreate?: boolean
    renderTrigger?: (opts: {
        onClick: () => void
        hasGreenDot: boolean
        isOpen: boolean
    }) => React.ReactNode
}

const UUID_OR_ID_RE =
    /^(?:[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}|[0-9a-f]{24}|\d+)$/i

const WatchTogetherPopover: React.FC<WatchTogetherPopoverProps> = ({
    isOpen,
    onToggle,
    onClose,
    userInfo,
    mobile = false,
    externalInvitesCount = 0,
    movieContext,
    defaultShowCreate = false,
    renderTrigger,
}) => {
    const router = useRouter()
    const reduxMovie = useSelector((state: ReduxState) => state.movieDetail?.movie)
    const [config, setConfig] = useState<WatchTogetherPublicConfig | null>(cachedConfig)
    const [configLoaded, setConfigLoaded] = useState<boolean>(cachedConfig !== null)

    const [activeTab, setActiveTab] = useState<'mine' | 'invites' | 'public'>('mine')
    const [quickCode, setQuickCode] = useState('')
    const [quickError, setQuickError] = useState<string | null>(null)
    const [joiningQuick, setJoiningQuick] = useState(false)

    const [myActiveRoom, setMyActiveRoom] = useState<WatchRoomSummary | null>(null)
    const [myHostedRooms, setMyHostedRooms] = useState<WatchRoomSummary[]>([])
    const [invites, setInvites] = useState<WatchTogetherInvite[]>([])
    const [publicRooms, setPublicRooms] = useState<WatchRoomSummary[]>([])
    const [loadingList, setLoadingList] = useState(false)

    // Create room mini form
    const [showCreateForm, setShowCreateForm] = useState(defaultShowCreate)
    const [privacy, setPrivacy] = useState<'public' | 'private' | 'whitelist'>('public')
    const [roomPassword, setRoomPassword] = useState('')
    const [showRoomPassword, setShowRoomPassword] = useState(false)
    const [whitelistInput, setWhitelistInput] = useState('')
    const [creating, setCreating] = useState(false)
    const [switchingRoom, setSwitchingRoom] = useState(false)
    const [createError, setCreateError] = useState<string | null>(null)
    const [conflictRoomCode, setConflictRoomCode] = useState<string | null>(null)
    const [deletingCode, setDeletingCode] = useState<string | null>(null)

    const quickInputRef = useRef<HTMLInputElement>(null)
    const isLoggedIn = Boolean(userInfo && (userInfo.id || userInfo._id || userInfo.token))
    const currentUserId = Number(userInfo?.id ?? userInfo?._id ?? 0)

    // Load global Watch Together config (cached)
    useEffect(() => {
        let mounted = true
        fetchWatchTogetherConfig().then((cfg) => {
            if (!mounted) return
            setConfig(cfg)
            setConfigLoaded(true)
        })
        return () => {
            mounted = false
        }
    }, [])

    // Detect if user is currently on a movie page (/movie/[id]) or explicit movieContext was passed
    const currentMovieContext = useMemo<WatchTogetherMovieContext | null>(() => {
        const path = router.pathname || ''
        const onMoviePage =
            path.startsWith('/movie/') ||
            path.startsWith('/xem-phim/') ||
            path.startsWith('/phim/')
        const rawSlugOrId = router.query.slug || router.query.id
        const rawId = Array.isArray(rawSlugOrId) ? rawSlugOrId[0] : rawSlugOrId
        const rawEp = Array.isArray(router.query.ep)
            ? router.query.ep[0]
            : router.query.ep ||
              (Array.isArray(router.query.episode) ? router.query.episode[0] : router.query.episode) ||
              ''

        const explicitHasMovie = Boolean(
            movieContext && (movieContext.movie_id || movieContext.movie_slug)
        )
        if (!explicitHasMovie && (!onMoviePage || !rawId)) {
            return null
        }

        const slugOrId = rawId ? String(rawId).trim() : ''
        const isUuidOrNumeric = slugOrId ? UUID_OR_ID_RE.test(slugOrId) : false

        // Match reduxMovie to current route if on /movie/[id]
        const matchesReduxMovie = Boolean(
            reduxMovie &&
                (!slugOrId ||
                    String(reduxMovie._id || '') === slugOrId ||
                    String(reduxMovie.slug || '') === slugOrId)
        )
        const fallbackMovie = matchesReduxMovie ? reduxMovie : undefined

        const movie_id =
            String(movieContext?.movie_id || '').trim() ||
            (fallbackMovie?._id ? String(fallbackMovie._id).trim() : '') ||
            (isUuidOrNumeric ? slugOrId : '')

        const movie_slug =
            String(movieContext?.movie_slug || '').trim() ||
            (fallbackMovie?.slug ? String(fallbackMovie.slug).trim() : '') ||
            (!isUuidOrNumeric ? slugOrId : '')

        const movie_title =
            String(movieContext?.movie_title || '').trim() ||
            String(fallbackMovie?.name || '').trim()

        const movie_poster =
            String(movieContext?.movie_poster || '').trim() ||
            String(fallbackMovie?.poster_url || fallbackMovie?.thumb_url || '').trim()

        let episode_id =
            String(movieContext?.episode_id || '').trim() ||
            (rawEp ? String(rawEp).trim() : '')

        let episode_name = String(movieContext?.episode_name || '').trim()
        if (!episode_name && fallbackMovie && Array.isArray(fallbackMovie.episodes)) {
            const epList = fallbackMovie.episodes
            const matchedEp = episode_id
                ? epList.find(
                      (ep: any) =>
                          String(ep?._id || '') === episode_id ||
                          String(ep?.slug || '') === episode_id ||
                          String(ep?.number || '') === episode_id
                  )
                : epList[0]
            if (matchedEp) {
                if (!episode_id && matchedEp._id) {
                    episode_id = String(matchedEp._id)
                }
                episode_name = String(matchedEp.name || (matchedEp.number ? `Tập ${matchedEp.number}` : ''))
            }
        }

        if (!movie_id && !movie_slug) return null
        return {
            movie_id,
            movie_slug,
            movie_title,
            movie_poster,
            episode_id,
            episode_name,
        }
    }, [movieContext, router.pathname, router.query, reduxMovie])

    // Fetch summary badge info lightly when logged in (for green dot)
    const fetchMyAndInvitesSummary = useCallback(async () => {
        if (!isLoggedIn) {
            setMyActiveRoom(null)
            setMyHostedRooms([])
            setInvites([])
            return
        }
        const headers = getUserTokenHeaders(userInfo)
        try {
            const [mineRes, invRes] = await Promise.all([
                api.get('/api/watch-together/rooms/mine/', { headers }).catch(() => null),
                api.get('/api/watch-together/invites/', { headers }).catch(() => null),
            ])
            if (mineRes?.data) {
                setMyActiveRoom(mineRes.data.active_room || null)
                setMyHostedRooms(
                    Array.isArray(mineRes.data.hosted_rooms) ? mineRes.data.hosted_rooms : []
                )
            }
            if (invRes?.data) {
                setInvites(Array.isArray(invRes.data.results) ? invRes.data.results : [])
            }
        } catch {
            // Ignore background errors
        }
    }, [isLoggedIn, userInfo])

    useEffect(() => {
        if (!configLoaded || config?.is_enabled === false) return
        if (!isLoggedIn) {
            setMyActiveRoom(null)
            setMyHostedRooms([])
            setInvites([])
            return
        }
        fetchMyAndInvitesSummary()
    }, [configLoaded, config?.is_enabled, isLoggedIn, fetchMyAndInvitesSummary])

    // Load active tab data whenever popover opens or tab changes
    const loadTabData = useCallback(
        async (tab: 'mine' | 'invites' | 'public') => {
            const headers = getUserTokenHeaders(userInfo)
            if (tab === 'public') {
                setLoadingList(true)
                try {
                    const res = await api.get('/api/watch-together/rooms/public/')
                    setPublicRooms(Array.isArray(res.data?.results) ? res.data.results : [])
                } catch {
                    setPublicRooms([])
                } finally {
                    setLoadingList(false)
                }
                return
            }

            if (!isLoggedIn) {
                setLoadingList(false)
                return
            }

            setLoadingList(true)
            try {
                if (tab === 'mine') {
                    const res = await api.get('/api/watch-together/rooms/mine/', { headers })
                    setMyActiveRoom(res.data?.active_room || null)
                    setMyHostedRooms(
                        Array.isArray(res.data?.hosted_rooms) ? res.data.hosted_rooms : []
                    )
                } else if (tab === 'invites') {
                    const res = await api.get('/api/watch-together/invites/', { headers })
                    setInvites(Array.isArray(res.data?.results) ? res.data.results : [])
                }
            } catch {
                // Keep existing state
            } finally {
                setLoadingList(false)
            }
        },
        [isLoggedIn, userInfo]
    )

    useEffect(() => {
        if (!isOpen) {
            setQuickError(null)
            setCreateError(null)
            setConflictRoomCode(null)
            return
        }
        if (defaultShowCreate && isLoggedIn) {
            setShowCreateForm(true)
        }
        if (!isLoggedIn && activeTab !== 'public') {
            setActiveTab('public')
            loadTabData('public')
            return
        }
        loadTabData(activeTab)
    }, [isOpen, activeTab, isLoggedIn, loadTabData, defaultShowCreate])

    // Hide completely if feature is globally disabled
    if (configLoaded && config && config.is_enabled === false) {
        return null
    }

    const myRoomsMerged: WatchRoomSummary[] = (() => {
        const map = new Map<string, WatchRoomSummary>()
        if (myActiveRoom) map.set(myActiveRoom.code, myActiveRoom)
        myHostedRooms.forEach((r) => {
            if (!map.has(r.code)) map.set(r.code, r)
        })
        return Array.from(map.values())
    })()

    const totalInvitesCount = Math.max(invites.length, externalInvitesCount)
    const hasGreenDot = isLoggedIn && (myRoomsMerged.length > 0 || totalInvitesCount > 0)

    const navigateToRoom = (roomCode: string) => {
        onClose()
        router.push(`/watch-together/${encodeURIComponent(roomCode.toUpperCase())}`)
    }

    const handleQuickJoin = async (e: React.FormEvent) => {
        e.preventDefault()
        const query = quickCode.trim()
        if (!query) {
            setQuickError('Vui lòng nhập mã phòng hoặc User ID.')
            quickInputRef.current?.focus()
            return
        }
        if (!isLoggedIn) {
            onClose()
            router.push('/login')
            return
        }

        setJoiningQuick(true)
        setQuickError(null)
        try {
            const res = await api.get(
                `/api/watch-together/rooms/lookup/?q=${encodeURIComponent(query)}`,
                { headers: getUserTokenHeaders(userInfo) }
            )
            const room = res.data as WatchRoomSummary
            if (!room?.code) {
                setQuickError('Không tìm thấy phòng phù hợp.')
                return
            }
            if (room.can_join === false) {
                setQuickError('Bạn không có quyền vào phòng này (chế độ Danh sách hoặc đã bị chặn).')
                return
            }
            setQuickCode('')
            navigateToRoom(room.code)
        } catch (err: any) {
            setQuickError(extractApiError(err) || 'Không tìm thấy phòng phù hợp.')
        } finally {
            setJoiningQuick(false)
        }
    }

    const handleDeleteInvite = async (inviteId: string) => {
        setInvites((prev) => prev.filter((item) => item.id !== inviteId))
        try {
            await api.delete(`/api/watch-together/invites/${encodeURIComponent(inviteId)}/`, undefined, {
                headers: getUserTokenHeaders(userInfo),
            })
        } catch {
            loadTabData('invites')
        }
    }

    const buildCreatePayload = useCallback(() => {
        const parsedWhitelist =
            privacy === 'whitelist'
                ? whitelistInput
                      .split(/[\s,;]+/)
                      .map((s) => parseInt(s.trim(), 10))
                      .filter((n) => Number.isFinite(n) && n > 0)
                : []

        const payload: Record<string, any> = {
            privacy,
            whitelist_ids: parsedWhitelist,
        }
        if (roomPassword.trim()) {
            payload.password = roomPassword.trim()
        }
        if (currentMovieContext) {
            if (currentMovieContext.movie_id) payload.movie_id = currentMovieContext.movie_id
            if (currentMovieContext.movie_slug) payload.movie_slug = currentMovieContext.movie_slug
            if (currentMovieContext.movie_title) payload.movie_title = currentMovieContext.movie_title
            if (currentMovieContext.movie_poster) payload.movie_poster = currentMovieContext.movie_poster
            if (currentMovieContext.episode_id) payload.episode_id = currentMovieContext.episode_id
            if (currentMovieContext.episode_name) payload.episode_name = currentMovieContext.episode_name
        }
        return payload
    }, [privacy, roomPassword, whitelistInput, currentMovieContext])

    const handleCreateRoom = async (e: React.FormEvent) => {
        e.preventDefault()
        if (!isLoggedIn) {
            onClose()
            router.push('/login')
            return
        }

        setCreating(true)
        setCreateError(null)
        setConflictRoomCode(null)
        try {
            const payload = buildCreatePayload()
            const res = await api.post('/api/watch-together/rooms/', payload, {
                headers: getUserTokenHeaders(userInfo),
            })
            const created = res.data as WatchRoomSummary
            if (created?.code) {
                setShowCreateForm(false)
                setRoomPassword('')
                navigateToRoom(created.code)
            } else {
                setCreateError('Không nhận được mã phòng từ máy chủ.')
            }
        } catch (err: any) {
            const errMsg = extractApiError(err)
            setCreateError(errMsg)
            const existingCode =
                err?.existing_room_code ||
                err?.response?.data?.existing_room_code ||
                myRoomsMerged.find((r) => Number(r.host_id) === currentUserId)?.code ||
                myRoomsMerged[0]?.code ||
                ''
            if (err?.status === 400 && existingCode) {
                setConflictRoomCode(String(existingCode).toUpperCase())
            }
        } finally {
            setCreating(false)
        }
    }

    const handleSwitchExistingRoomToMovie = async (targetCode: string) => {
        if (!targetCode || !currentMovieContext) return
        setSwitchingRoom(true)
        setCreateError(null)
        try {
            const payload: Record<string, any> = {
                movie_id: currentMovieContext.movie_id || '',
                movie_slug: currentMovieContext.movie_slug || '',
                movie_title: currentMovieContext.movie_title || '',
                movie_poster: currentMovieContext.movie_poster || '',
                episode_id: currentMovieContext.episode_id || '',
                episode_name: currentMovieContext.episode_name || '',
            }
            await api.patch(
                `/api/watch-together/rooms/${encodeURIComponent(targetCode)}/`,
                payload,
                { headers: getUserTokenHeaders(userInfo) }
            )
            setShowCreateForm(false)
            setConflictRoomCode(null)
            navigateToRoom(targetCode)
        } catch (err: any) {
            setCreateError(extractApiError(err) || 'Không thể cập nhật phim cho phòng hiện tại.')
        } finally {
            setSwitchingRoom(false)
        }
    }

    const handleReplaceExistingRoom = async (targetCode: string) => {
        if (!targetCode) return
        setSwitchingRoom(true)
        setCreateError(null)
        try {
            await api.delete(
                `/api/watch-together/rooms/${encodeURIComponent(targetCode)}/`,
                undefined,
                { headers: getUserTokenHeaders(userInfo) }
            )
            const res = await api.post('/api/watch-together/rooms/', buildCreatePayload(), {
                headers: getUserTokenHeaders(userInfo),
            })
            const created = res.data as WatchRoomSummary
            if (created?.code) {
                setShowCreateForm(false)
                setConflictRoomCode(null)
                navigateToRoom(created.code)
            }
        } catch (err: any) {
            setCreateError(extractApiError(err) || 'Không thể đóng phòng cũ để tạo phòng mới.')
        } finally {
            setSwitchingRoom(false)
        }
    }

    const handleDeleteHostedRoom = async (roomCode: string) => {
        if (
            !window.confirm(
                `Xác nhận xóa phòng ${roomCode}? Tất cả thành viên trong phòng sẽ bị ngắt kết nối.`
            )
        ) {
            return
        }
        setDeletingCode(roomCode)
        try {
            await api.delete(
                `/api/watch-together/rooms/${encodeURIComponent(roomCode)}/`,
                undefined,
                { headers: getUserTokenHeaders(userInfo) }
            )
            await Promise.all([loadTabData('mine'), fetchMyAndInvitesSummary()])
        } catch (err: any) {
            setQuickError(extractApiError(err) || 'Không thể xóa phòng.')
        } finally {
            setDeletingCode(null)
        }
    }

    const renderRoomCard = (room: WatchRoomSummary, allowDelete = false) => {
        const isOwner = allowDelete && currentUserId > 0 && Number(room.host_id) === currentUserId
        return (
            <div
                key={room.code}
                className="w-full p-2.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.09] border border-white/[0.07] hover:border-white/[0.14] transition flex items-center justify-between gap-2"
            >
                <button
                    type="button"
                    onClick={() => {
                        if (!isLoggedIn) {
                            onClose()
                            router.push('/login')
                            return
                        }
                        navigateToRoom(room.code)
                    }}
                    className="min-w-0 flex-1 text-left flex items-center justify-between gap-2.5 cursor-pointer"
                >
                    <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5 mb-0.5">
                            <span className="font-mono text-[11px] font-bold text-[#FF5500] bg-[#FF5500]/15 px-1.5 py-0.5 rounded">
                                {room.code}
                            </span>
                            <span className="text-[10px] px-1.5 py-0.5 rounded bg-white/[0.06] text-white/65">
                                {PRIVACY_LABEL[room.privacy] || room.privacy}
                            </span>
                            {room.has_password && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 border border-amber-500/30 text-amber-300 flex items-center gap-1 font-semibold">
                                    <Lock className="w-2.5 h-2.5" /> Khóa
                                </span>
                            )}
                        </div>
                        <p className="text-xs font-semibold text-white truncate">
                            {room.movie_title || 'Chưa chọn phim'}
                        </p>
                        <p className="text-[11px] text-white/50 truncate">
                            {room.host_username
                                ? `Chủ phòng: ${room.host_username}`
                                : `Host #${room.host_id}`}
                            {room.episode_name ? ` • ${room.episode_name}` : ''}
                        </p>
                    </div>
                    <div className="shrink-0 text-right">
                        <div className="text-[11px] font-semibold text-white/85">
                            {room.member_count || 0} xem
                        </div>
                    </div>
                </button>
                {isOwner && (
                    <button
                        type="button"
                        disabled={deletingCode === room.code}
                        onClick={() => handleDeleteHostedRoom(room.code)}
                        className="shrink-0 px-2 py-1 rounded-lg bg-red-500/15 hover:bg-red-500/30 border border-red-500/35 text-red-300 text-[11px] font-semibold transition disabled:opacity-50 cursor-pointer"
                        title="Xóa phòng"
                    >
                        {deletingCode === room.code ? '...' : 'Xóa'}
                    </button>
                )}
            </div>
        )
    }

    return (
        <div className="relative">
            {renderTrigger ? (
                renderTrigger({ onClick: onToggle, hasGreenDot, isOpen })
            ) : (
                <button
                    type="button"
                    onClick={onToggle}
                    aria-label="Xem cùng nhau"
                    aria-expanded={isOpen}
                    aria-haspopup="true"
                    title="Xem cùng nhau"
                    className="w-9 h-9 rounded-full hover:bg-white/10 text-white/90 hover:text-white relative flex items-center justify-center transition-colors active:scale-95 touch-manipulation cursor-pointer"
                >
                    <WatchTogetherIcon size={18} />
                    {hasGreenDot && (
                        <span
                            aria-hidden="true"
                            className="w-2 h-2 rounded-full bg-emerald-400 absolute top-2 right-2 ring-2 ring-[#0D0E12]"
                        />
                    )}
                </button>
            )}

            {isOpen && (
                <div
                    className="fixed inset-x-3 sm:inset-x-auto sm:right-0 sm:absolute top-[68px] sm:top-full sm:mt-2.5 w-auto sm:w-[356px] max-w-[calc(100vw-24px)] rounded-2xl bg-[var(--bg-surface,#161822)] border border-[var(--border-subtle,rgba(255,255,255,0.15))] shadow-[0_24px_64px_rgba(0,0,0,0.85)] p-4 z-[70] text-xs animate-fadeIn"
                >
                    {/* Header */}
                    <div className="flex items-center gap-2.5 pb-3 mb-3 border-b border-white/[0.08]">
                        <span className="w-8 h-8 rounded-xl bg-gradient-to-br from-[#FF5500]/25 to-[#FF7315]/10 border border-[#FF5500]/30 flex items-center justify-center text-[#FF5500] shrink-0">
                            <WatchTogetherIcon size={17} />
                        </span>
                        <div className="min-w-0 flex-1">
                            <p className="font-bold text-white text-sm leading-tight">
                                Xem cùng nhau
                            </p>
                            <p className="text-[11px] text-white/55 truncate">
                                Xem phim &amp; trò chuyện trực tiếp cùng bạn bè
                            </p>
                        </div>
                    </div>

                    {/* Quick Join */}
                    <form onSubmit={handleQuickJoin} className="mb-3">
                        <div className="flex items-center gap-1.5">
                            <input
                                ref={quickInputRef}
                                type="text"
                                value={quickCode}
                                onChange={(e) => {
                                    setQuickCode(e.target.value)
                                    if (quickError) setQuickError(null)
                                }}
                                placeholder="Nhập Mã phòng hoặc User ID..."
                                className="flex-1 min-w-0 px-3 py-2 rounded-xl bg-white/[0.06] border border-white/[0.10] text-white placeholder:text-white/40 text-xs focus:outline-none focus:border-[#FF5500]/70"
                            />
                            <button
                                type="submit"
                                disabled={joiningQuick}
                                className="px-3.5 py-2 rounded-xl bg-white/[0.12] hover:bg-white/[0.20] border border-white/[0.12] text-white font-semibold shrink-0 transition active:scale-95 disabled:opacity-50 cursor-pointer"
                            >
                                {joiningQuick ? '...' : 'Vào'}
                            </button>
                        </div>
                        {quickError && (
                            <p className="mt-1.5 text-[11px] text-rose-400">{quickError}</p>
                        )}
                    </form>

                    {/* 3 Tabs */}
                    <div className="grid grid-cols-3 gap-1 p-1 rounded-xl bg-white/[0.04] border border-white/[0.06] mb-3">
                        <button
                            type="button"
                            onClick={() => setActiveTab('mine')}
                            className={`py-1.5 px-2 rounded-lg text-[11px] font-semibold transition cursor-pointer ${
                                activeTab === 'mine'
                                    ? 'bg-gradient-to-r from-[#FF5500] to-[#FF7315] text-white shadow-sm'
                                    : 'text-white/65 hover:text-white hover:bg-white/[0.05]'
                            }`}
                        >
                            Phòng của tôi
                        </button>
                        <button
                            type="button"
                            onClick={() => setActiveTab('invites')}
                            className={`py-1.5 px-2 rounded-lg text-[11px] font-semibold transition flex items-center justify-center gap-1 cursor-pointer ${
                                activeTab === 'invites'
                                    ? 'bg-gradient-to-r from-[#FF5500] to-[#FF7315] text-white shadow-sm'
                                    : 'text-white/65 hover:text-white hover:bg-white/[0.05]'
                            }`}
                        >
                            <span>Lời mời</span>
                            {invites.length > 0 && (
                                <span className="px-1.5 py-0.2 rounded-full text-[10px] bg-emerald-500/25 text-emerald-300 font-bold">
                                    {invites.length}
                                </span>
                            )}
                        </button>
                        <button
                            type="button"
                            onClick={() => setActiveTab('public')}
                            className={`py-1.5 px-2 rounded-lg text-[11px] font-semibold transition cursor-pointer ${
                                activeTab === 'public'
                                    ? 'bg-gradient-to-r from-[#FF5500] to-[#FF7315] text-white shadow-sm'
                                    : 'text-white/65 hover:text-white hover:bg-white/[0.05]'
                            }`}
                        >
                            Công khai
                        </button>
                    </div>

                    {/* Tab Body */}
                    <div className="max-h-52 overflow-y-auto space-y-2 pr-0.5 mb-3">
                        {loadingList ? (
                            <div className="py-6 text-center text-white/50 text-[11px]">
                                Đang tải danh sách phòng...
                            </div>
                        ) : activeTab === 'mine' ? (
                            !isLoggedIn ? (
                                <div className="py-5 px-3 text-center rounded-xl bg-white/[0.03] border border-white/[0.06] text-white/60">
                                    Đăng nhập để xem hoặc tạo phòng xem chung của bạn.
                                </div>
                            ) : myRoomsMerged.length === 0 ? (
                                <div className="py-5 px-3 text-center rounded-xl bg-white/[0.03] border border-white/[0.06] text-white/55">
                                    Bạn chưa tham gia hoặc tạo phòng nào.
                                </div>
                            ) : (
                                myRoomsMerged.map((room) => renderRoomCard(room, true))
                            )
                        ) : activeTab === 'invites' ? (
                            !isLoggedIn ? (
                                <div className="py-5 px-3 text-center rounded-xl bg-white/[0.03] border border-white/[0.06] text-white/60">
                                    Đăng nhập để xem lời mời từ bạn bè.
                                </div>
                            ) : invites.length === 0 ? (
                                <div className="py-5 px-3 text-center rounded-xl bg-white/[0.03] border border-white/[0.06] text-white/55">
                                    Chưa có lời mời xem chung nào.
                                </div>
                            ) : (
                                invites.map((inv) => (
                                    <div
                                        key={inv.id}
                                        className="p-2.5 rounded-xl bg-white/[0.04] border border-white/[0.08] space-y-2"
                                    >
                                        <div className="flex items-start justify-between gap-2">
                                            <div className="min-w-0">
                                                <p className="text-white font-semibold truncate">
                                                    {inv.from_username}{' '}
                                                    <span className="font-normal text-white/60">
                                                        mời vào phòng
                                                    </span>{' '}
                                                    <span className="font-mono text-[#FF5500]">
                                                        {inv.room_code}
                                                    </span>
                                                </p>
                                                {inv.movie_title && (
                                                    <p className="text-[11px] text-white/60 truncate mt-0.5">
                                                        Phim: {inv.movie_title}
                                                    </p>
                                                )}
                                                {inv.message && (
                                                    <p className="text-[11px] text-white/50 italic mt-0.5 line-clamp-2">
                                                        &ldquo;{inv.message}&rdquo;
                                                    </p>
                                                )}
                                            </div>
                                        </div>
                                        <div className="flex items-center gap-1.5">
                                            <button
                                                type="button"
                                                onClick={() => navigateToRoom(inv.room_code)}
                                                className="flex-1 py-1.5 px-2.5 rounded-lg bg-[#FF5500] hover:bg-[#FF6A1A] text-white font-semibold text-[11px] transition cursor-pointer"
                                            >
                                                Vào phòng
                                            </button>
                                            <button
                                                type="button"
                                                onClick={() => handleDeleteInvite(inv.id)}
                                                className="py-1.5 px-2.5 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] text-white/70 hover:text-white text-[11px] transition cursor-pointer"
                                            >
                                                Xóa
                                            </button>
                                        </div>
                                    </div>
                                ))
                            )
                        ) : publicRooms.length === 0 ? (
                            <div className="py-5 px-3 text-center rounded-xl bg-white/[0.03] border border-white/[0.06] text-white/55">
                                Hiện chưa có phòng công khai nào đang mở.
                            </div>
                        ) : (
                            publicRooms.map((room) => renderRoomCard(room, false))
                        )}
                    </div>

                    {/* Mini Create Room Form */}
                    {showCreateForm ? (
                        <form
                            onSubmit={handleCreateRoom}
                            className="p-3 rounded-xl bg-white/[0.04] border border-white/[0.10] space-y-2.5"
                        >
                            <div className="flex items-center justify-between">
                                <span className="font-semibold text-white text-xs">
                                    Tạo phòng xem chung
                                </span>
                                <button
                                    type="button"
                                    onClick={() => {
                                        setShowCreateForm(false)
                                        setCreateError(null)
                                    }}
                                    className="text-[11px] text-white/55 hover:text-white cursor-pointer"
                                >
                                    Hủy
                                </button>
                            </div>

                            {currentMovieContext && (
                                <div className="px-2.5 py-1.5 rounded-lg bg-emerald-500/10 border border-emerald-500/25 text-[11px] text-emerald-300">
                                    <span className="font-semibold">Phim đã chọn:</span>{' '}
                                    {currentMovieContext.movie_title || currentMovieContext.movie_slug}
                                    {currentMovieContext.episode_name
                                        ? ` (${currentMovieContext.episode_name})`
                                        : ''}
                                </div>
                            )}

                            <div className="grid grid-cols-3 gap-1.5">
                                {(['public', 'private', 'whitelist'] as const).map((mode) => (
                                    <button
                                        key={mode}
                                        type="button"
                                        onClick={() => setPrivacy(mode)}
                                        className={`py-1.5 px-2 rounded-lg text-[11px] font-semibold border transition cursor-pointer ${
                                            privacy === mode
                                                ? 'bg-[#FF5500]/20 border-[#FF5500] text-white'
                                                : 'bg-white/[0.04] border-white/[0.08] text-white/65 hover:text-white'
                                        }`}
                                    >
                                        {PRIVACY_LABEL[mode]}
                                    </button>
                                ))}
                            </div>

                            {privacy === 'whitelist' && (
                                <input
                                    type="text"
                                    value={whitelistInput}
                                    onChange={(e) => setWhitelistInput(e.target.value)}
                                    placeholder="User ID được phép (vd: 12, 45)..."
                                    className="w-full px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-white/[0.10] text-white placeholder:text-white/40 text-[11px] focus:outline-none focus:border-[#FF5500]"
                                />
                            )}

                            {/* Optional Room Password */}
                            <div className="space-y-1">
                                <div className="flex items-center justify-between text-[11px] text-white/70">
                                    <span className="font-semibold flex items-center gap-1">
                                        <Lock className="w-3 h-3 text-[#FF5500]" />
                                        Mật khẩu phòng (tùy chọn)
                                    </span>
                                    <span className="text-[10px] text-white/40">4–32 ký tự</span>
                                </div>
                                <div className="relative">
                                    <input
                                        type={showRoomPassword ? 'text' : 'password'}
                                        value={roomPassword}
                                        onChange={(e) => setRoomPassword(e.target.value)}
                                        placeholder="Để trống nếu không đặt mật khẩu..."
                                        maxLength={32}
                                        className="w-full px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-white/[0.10] text-white placeholder:text-white/40 text-[11px] focus:outline-none focus:border-[#FF5500] pr-8"
                                    />
                                    <button
                                        type="button"
                                        onClick={() => setShowRoomPassword((v) => !v)}
                                        className="absolute right-2 top-1/2 -translate-y-1/2 text-white/40 hover:text-white transition cursor-pointer"
                                    >
                                        {showRoomPassword ? (
                                            <EyeOff className="w-3.5 h-3.5" />
                                        ) : (
                                            <Eye className="w-3.5 h-3.5" />
                                        )}
                                    </button>
                                </div>
                            </div>

                            {createError && (
                                <div className="space-y-1.5">
                                    <p className="text-[11px] text-rose-400">{createError}</p>
                                    {conflictRoomCode && (
                                        <div className="flex flex-col gap-1.5 pt-0.5">
                                            {currentMovieContext && (
                                                <button
                                                    type="button"
                                                    disabled={switchingRoom}
                                                    onClick={() =>
                                                        handleSwitchExistingRoomToMovie(
                                                            conflictRoomCode
                                                        )
                                                    }
                                                    className="w-full py-1.5 px-2.5 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-500/40 text-emerald-200 font-semibold text-[11px] transition disabled:opacity-50 cursor-pointer"
                                                >
                                                    {switchingRoom
                                                        ? 'Đang cập nhật...'
                                                        : `Cập nhật phòng #${conflictRoomCode} sang phim này`}
                                                </button>
                                            )}
                                            <button
                                                type="button"
                                                disabled={switchingRoom}
                                                onClick={() =>
                                                    handleReplaceExistingRoom(conflictRoomCode)
                                                }
                                                className="w-full py-1.5 px-2.5 rounded-lg bg-rose-500/15 hover:bg-rose-500/25 border border-rose-500/35 text-rose-200 font-semibold text-[11px] transition disabled:opacity-50 cursor-pointer"
                                            >
                                                Đóng phòng #{conflictRoomCode} &amp; tạo phòng mới
                                            </button>
                                        </div>
                                    )}
                                </div>
                            )}

                            <button
                                type="submit"
                                disabled={creating}
                                className="w-full py-2 px-3 rounded-xl bg-gradient-to-r from-[#FF5500] to-[#FF7315] hover:opacity-95 text-white font-bold text-xs transition active:scale-[0.98] disabled:opacity-50 cursor-pointer"
                            >
                                {creating ? 'Đang tạo phòng...' : 'Bắt đầu phòng xem chung'}
                            </button>
                        </form>
                    ) : (
                        <button
                            type="button"
                            onClick={() => {
                                if (!isLoggedIn) {
                                    onClose()
                                    router.push('/login')
                                    return
                                }
                                setShowCreateForm(true)
                                setCreateError(null)
                            }}
                            className="w-full py-2.5 px-3 rounded-xl bg-gradient-to-r from-[#FF5500] to-[#FF7315] hover:opacity-95 text-white font-bold flex items-center justify-center gap-1.5 shadow-[0_6px_20px_rgba(255,85,0,0.3)] transition active:scale-[0.98] cursor-pointer"
                        >
                            <span>Tạo phòng xem chung</span>
                            <span aria-hidden="true">&gt;</span>
                        </button>
                    )}
                </div>
            )}
        </div>
    )
}

export default WatchTogetherPopover
