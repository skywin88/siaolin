import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Head from 'next/head'
import Link from 'next/link'
import dynamic from 'next/dynamic'
import { useRouter } from 'next/router'
import { useSelector } from 'react-redux'
import {
    AlertTriangle,
    ArrowLeft,
    Crown,
    Eye,
    EyeOff,
    Film,
    KeyRound,
    ListVideo,
    Loader2,
    Lock,
    LogIn,
    MessageCircle,
    RefreshCw,
    Shield,
    Sparkles,
    Trash2,
    UserPlus,
    Users,
    Volume2,
    Wifi,
    WifiOff,
} from 'lucide-react'
import type { ReduxState } from 'store'
import { baseUrl, imageUrl } from 'utils'
import { normalizeAudioLabel } from 'lib/cdn'
import { DEVTOOLS_LOCKDOWN_EVENT } from 'utils/antiDevtoolsCore'
import type {
    CinemaPlayerHandle,
    CinemaServerOption,
    CinemaSubtitleTrack,
} from 'components/movie/MeoPhimCinemaPlayer'
import {
    useWatchRoomSocket,
    WatchServerEvent,
} from 'hooks/useWatchRoomSocket'
import { useRoomPlaybackSync } from 'hooks/useRoomPlaybackSync'
import RoomChatPanel from 'components/watch/RoomChatPanel'
import FunBar, { playSynthSfx } from 'components/watch/FunBar'
import DanmakuOverlay, {
    DanmakuItem,
    FloatingReactionItem,
} from 'components/watch/DanmakuOverlay'
import InviteDialog from 'components/watch/InviteDialog'
import RoomMoviePicker, { SelectedRoomMovie } from 'components/watch/RoomMoviePicker'
import RoomEpisodePanel, {
    RoomAudioGroup,
    RoomEpisodeItem,
} from 'components/watch/RoomEpisodePanel'

const Player = dynamic(() => import('components/movie/Player'), {
    ssr: false,
    loading: () => (
        <div className="w-full aspect-video bg-[#07090f] animate-pulse flex items-center justify-center text-xs text-gray-500">
            Đang tải trình phát...
        </div>
    ),
})

interface ResolvedMovieData {
    _id: string
    slug: string
    name: string
    poster_url?: string
    thumb_url?: string
    episodes_syncing?: boolean
    episodes: RoomEpisodeItem[]
    audioGroups: RoomAudioGroup[]
}

const AUDIO_ORDER = ['Vietsub', 'Lồng Tiếng', 'Thuyết Minh']

function parseSubtitles(ep: any): CinemaSubtitleTrack[] {
    const out: CinemaSubtitleTrack[] = []
    const seenUrls = new Set<string>()
    const addSub = (lang: any, label: any, url: any) => {
        const cleanUrl = String(url || '').trim()
        if (!cleanUrl || seenUrls.has(cleanUrl)) return
        seenUrls.add(cleanUrl)
        out.push({
            lang: String(lang || 'vi'),
            label: String(label || 'Phụ đề'),
            url: cleanUrl,
        })
    }

    if (Array.isArray(ep?.subtitles)) {
        ep.subtitles.forEach((s: any) => addSub(s?.lang, s?.label, s?.url))
    }
    if (typeof ep?.subtitles_json === 'string' && ep.subtitles_json.trim()) {
        try {
            const parsed = JSON.parse(ep.subtitles_json)
            if (Array.isArray(parsed)) {
                parsed.forEach((s: any) => addSub(s?.lang, s?.label, s?.url))
            }
        } catch {
            // ignore invalid json
        }
    }
    if (ep?.subtitle_vtt_url) {
        addSub('vi', 'Tiếng Việt', ep.subtitle_vtt_url)
    }
    return out
}

function extractEpisodesFromMoviePayload(movie: any): {
    episodes: RoomEpisodeItem[]
    audioGroups: RoomAudioGroup[]
} {
    if (!movie || typeof movie !== 'object') {
        return { episodes: [], audioGroups: [] }
    }

    const flatOut: RoomEpisodeItem[] = []
    const seenFlat = new Set<string>()
    const groupMap = new Map<string, RoomEpisodeItem[]>()
    const seenGroupKeys = new Map<string, Set<string>>()

    const pushEp = (ep: any, fallbackIdx: number, fallbackAudio?: string) => {
        if (!ep || typeof ep !== 'object') return
        const audioLabel = normalizeAudioLabel(
            ep.audio_type || ep.audio_label || fallbackAudio || ep.server_name || 'Vietsub'
        )
        const id = String(ep._id || ep.id || ep.slug || `ep-${fallbackIdx}`)
        const seasonNum = Number(ep.season) || 1
        const epNum = Number(ep.number || ep.episode_number) || fallbackIdx + 1

        const rawServers: CinemaServerOption[] = []
        if (Array.isArray(ep.servers)) {
            ep.servers.forEach((s: any, sIdx: number) => {
                const playback = String(
                    s?.playback_url ||
                        s?.signed_hls_url ||
                        s?.m3u8_url ||
                        s?.hls_url ||
                        s?.embed_url ||
                        ''
                ).trim()
                if (!playback && !s?.requires_resolve && !s?.resolve_url) return
                rawServers.push({
                    id: String(s.id || s.server_id || s._id || `srv-${sIdx}`),
                    label: String(s.label || s.name || `Server ${sIdx + 1}`),
                    code: s.code,
                    playback_url: playback,
                    m3u8_url: s.m3u8_url,
                    hls_url: s.hls_url,
                    embed_url: s.embed_url,
                    stream_type: s.stream_type,
                    display_badge: s.display_badge,
                    server_type: s.server_type,
                    requires_resolve: s.requires_resolve,
                    resolve_url: s.resolve_url,
                    is_active: s.is_active !== false,
                })
            })
        }

        const directUrl = String(
            ep.playback_url ||
                ep.signed_hls_url ||
                ep.hls_url ||
                ep.m3u8_url ||
                ep.video_url ||
                ep.link_m3u8 ||
                ''
        ).trim()
        const embedUrl = String(ep.embed_url || ep.link_embed || '').trim()
        if (rawServers.length === 0 && (directUrl || embedUrl)) {
            rawServers.push({
                id: 'default-1',
                label: 'Server 1',
                playback_url: directUrl || embedUrl,
                m3u8_url: directUrl || undefined,
                embed_url: embedUrl || undefined,
            })
        }

        const subtitles = parseSubtitles(ep)
        const normalizedEp: RoomEpisodeItem = {
            _id: id,
            name: String(ep.name || `Tập ${epNum}`),
            slug: ep.slug,
            season: seasonNum,
            number: epNum,
            audio_type: audioLabel,
            video_url: directUrl || embedUrl,
            hls_url: directUrl || undefined,
            embed_url: embedUrl || undefined,
            subtitles,
            servers: rawServers,
        }

        const flatKey = `${id}::${audioLabel}`
        if (!seenFlat.has(flatKey)) {
            seenFlat.add(flatKey)
            flatOut.push(normalizedEp)
        }

        if (!groupMap.has(audioLabel)) {
            groupMap.set(audioLabel, [])
            seenGroupKeys.set(audioLabel, new Set())
        }
        const gSeen = seenGroupKeys.get(audioLabel)!
        const gEpKey = `${id}::${seasonNum}::${epNum}`
        if (!gSeen.has(gEpKey)) {
            gSeen.add(gEpKey)
            groupMap.get(audioLabel)!.push(normalizedEp)
        }
    }

    // 1. Server Sections -> audioGroups / server_groups / episodes_by_audio + episodes
    if (Array.isArray(movie.server_sections)) {
        movie.server_sections.forEach((sec: any, sIdx: number) => {
            if (!sec || typeof sec !== 'object') return
            if (Array.isArray(sec.server_groups)) {
                sec.server_groups.forEach((grp: any, gIdx: number) => {
                    const grpAudio = grp?.audio_type || grp?.label || grp?.server_name
                    if (Array.isArray(grp?.episodes)) {
                        grp.episodes.forEach((ep: any, eIdx: number) =>
                            pushEp(ep, sIdx * 1000 + gIdx * 100 + eIdx, grpAudio)
                        )
                    }
                })
            }
            if (Array.isArray(sec.audioGroups)) {
                sec.audioGroups.forEach((grp: any, gIdx: number) => {
                    const grpAudio = grp?.label || grp?.key || grp?.audio_type
                    if (Array.isArray(grp?.episodes)) {
                        grp.episodes.forEach((ep: any, eIdx: number) =>
                            pushEp(ep, sIdx * 1000 + gIdx * 100 + eIdx, grpAudio)
                        )
                    }
                })
            }
            if (sec.episodes_by_audio && typeof sec.episodes_by_audio === 'object') {
                Object.entries(sec.episodes_by_audio).forEach(([audioKey, eps]) => {
                    if (Array.isArray(eps)) {
                        eps.forEach((ep: any, eIdx: number) =>
                            pushEp(ep, sIdx * 1000 + eIdx, audioKey)
                        )
                    }
                })
            }
            if (Array.isArray(sec.episodes)) {
                sec.episodes.forEach((ep: any, eIdx: number) =>
                    pushEp(ep, sIdx * 1000 + eIdx)
                )
            }
        })
    }

    // 2. Top-level server_groups
    if (Array.isArray(movie.server_groups)) {
        movie.server_groups.forEach((grp: any, gIdx: number) => {
            const grpAudio = grp?.audio_type || grp?.label || grp?.server_name
            if (Array.isArray(grp?.episodes)) {
                grp.episodes.forEach((ep: any, eIdx: number) =>
                    pushEp(ep, gIdx * 100 + eIdx, grpAudio)
                )
            }
        })
    }

    // 3. Flat episodes (or legacy server_data)
    if (Array.isArray(movie.episodes)) {
        movie.episodes.forEach((ep: any, idx: number) => {
            if (Array.isArray(ep?.server_data)) {
                const srvAudio = ep?.server_name || ep?.audio_type
                ep.server_data.forEach((sd: any, sIdx: number) =>
                    pushEp(sd, idx * 100 + sIdx, srvAudio)
                )
            } else {
                pushEp(ep, idx)
            }
        })
    }

    // 4. Top-level movie playback_url fallback
    if (flatOut.length === 0) {
        const topPlayback = String(
            movie.playback_url ||
                movie.signed_hls_url ||
                movie.hls_url ||
                movie.url ||
                ''
        ).trim()
        if (topPlayback) {
            pushEp(
                {
                    _id: String(movie._id || movie.id || movie.slug || 'main'),
                    name: 'Full',
                    slug: 'full',
                    season: 1,
                    number: 1,
                    playback_url: topPlayback,
                    hls_url: topPlayback,
                    subtitles: movie.subtitles,
                    subtitles_json: movie.subtitles_json,
                    servers: Array.isArray(movie.servers) ? movie.servers : undefined,
                },
                0,
                'Vietsub'
            )
        }
    }

    const audioGroups: RoomAudioGroup[] = []
    AUDIO_ORDER.forEach((label) => {
        const eps = groupMap.get(label)
        if (eps && eps.length > 0) {
            eps.sort(
                (a, b) =>
                    (Number(a.season) || 1) - (Number(b.season) || 1) ||
                    (Number(a.number) || 0) - (Number(b.number) || 0)
            )
            audioGroups.push({ key: label, label, episodes: eps })
            groupMap.delete(label)
        }
    })
    groupMap.forEach((eps, label) => {
        if (eps.length > 0) {
            eps.sort(
                (a, b) =>
                    (Number(a.season) || 1) - (Number(b.season) || 1) ||
                    (Number(a.number) || 0) - (Number(b.number) || 0)
            )
            audioGroups.push({ key: label, label, episodes: eps })
        }
    })

    return { episodes: flatOut, audioGroups }
}

type MobileTabKey = 'chat' | 'episodes' | 'fun'

const WatchTogetherRoomPage: React.FC = () => {
    const router = useRouter()
    const rawCode = Array.isArray(router.query.code) ? router.query.code[0] : router.query.code
    const roomCode = (rawCode || '').trim().toUpperCase()

    const reduxUserInfo = useSelector((state: ReduxState) => state.userLogin?.userInfo)
    const [hydrated, setHydrated] = useState(false)
    const [storedUser, setStoredUser] = useState<any>(null)

    // Password Access Gate State
    const [roomAccessToken, setRoomAccessToken] = useState<string | null>(null)
    const [roomMeta, setRoomMeta] = useState<any | null>(null)
    const [roomNotFound, setRoomNotFound] = useState<boolean>(false)
    const [passwordInput, setPasswordInput] = useState<string>('')
    const [showPassword, setShowPassword] = useState<boolean>(false)
    const [verifyingPassword, setVerifyingPassword] = useState<boolean>(false)
    const [passwordError, setPasswordError] = useState<string | null>(null)
    const [passwordCooldown, setPasswordCooldown] = useState<number>(0)

    useEffect(() => {
        setHydrated(true)
        try {
            const raw = localStorage.getItem('userInfo')
            if (raw) setStoredUser(JSON.parse(raw))
        } catch {
            // ignore
        }
        if (roomCode) {
            try {
                const cachedToken = sessionStorage.getItem(`wt_access_${roomCode}`)
                if (cachedToken) setRoomAccessToken(cachedToken)
            } catch {
                // ignore
            }
        }
    }, [roomCode])

    const userInfo = reduxUserInfo || storedUser
    const authToken: string = userInfo?.token || ''
    const currentUserId: number | null = useMemo(() => {
        const rawId = userInfo?._id ?? userInfo?.id
        const num = Number(rawId)
        return Number.isFinite(num) && num > 0 ? num : null
    }, [userInfo])

    // Fetch room meta upfront to check password requirement & room status
    useEffect(() => {
        if (!roomCode || !authToken) return
        let cancelled = false
        fetch(`${baseUrl}/api/watch-together/rooms/${encodeURIComponent(roomCode)}/`, {
            headers: { Authorization: `Bearer ${authToken}` },
        })
            .then(async (res) => {
                if (res.status === 404) {
                    if (!cancelled) setRoomNotFound(true)
                    return null
                }
                if (!res.ok) {
                    const err = await res.json().catch(() => ({}))
                    throw new Error(err?.detail || 'Không thể tải thông tin phòng.')
                }
                return res.json()
            })
            .then((data) => {
                if (cancelled || !data) return
                setRoomMeta(data)
            })
            .catch(() => {
                // Ignore initial meta error; fallback to socket handshake
            })

        return () => {
            cancelled = true
        }
    }, [roomCode, authToken])

    // Password lockout countdown
    useEffect(() => {
        if (passwordCooldown <= 0) return
        const timer = setInterval(() => {
            setPasswordCooldown((c) => {
                if (c <= 1) {
                    clearInterval(timer)
                    return 0
                }
                return c - 1
            })
        }, 1000)
        return () => clearInterval(timer)
    }, [passwordCooldown])

    // AntiDevTools lockdown state
    const [devtoolsLocked, setDevtoolsLocked] = useState(false)

    // Fun interactions UI state
    const [sfxMuted, setSfxMuted] = useState<boolean>(false)
    const sfxMutedRef = useRef<boolean>(false)
    sfxMutedRef.current = sfxMuted
    const [danmakuEnabled, setDanmakuEnabled] = useState<boolean>(true)
    const [danmakuList, setDanmakuList] = useState<DanmakuItem[]>([])
    const [floatingReactions, setFloatingReactions] = useState<FloatingReactionItem[]>([])

    // Dialogs, mobile tabs & room actions
    const [inviteOpen, setInviteOpen] = useState<boolean>(false)
    const [moviePickerOpen, setMoviePickerOpen] = useState<boolean>(false)
    const [mobileTab, setMobileTab] = useState<MobileTabKey>('chat')
    const [deletingRoom, setDeletingRoom] = useState<boolean>(false)

    // Movie data fetched locally per user
    const [movieData, setMovieData] = useState<ResolvedMovieData | null>(null)
    const [movieLoading, setMovieLoading] = useState<boolean>(false)
    const [movieError, setMovieError] = useState<string | null>(null)
    const [movieRetryNonce, setMovieRetryNonce] = useState<number>(0)
    const [activeServerId, setActiveServerId] = useState<string | undefined>(undefined)

    const syncPollCountRef = useRef<number>(0)
    const playerHandleRef = useRef<CinemaPlayerHandle | null>(null)

    // Check if password gate is needed
    const isHostPreliminary = Boolean(
        currentUserId && roomMeta && Number(roomMeta.host_id) === currentUserId
    )
    const roomHasPassword = Boolean(roomMeta?.has_password)
    const isPasswordGated = Boolean(roomHasPassword && !isHostPreliminary && !roomAccessToken)

    const socket = useWatchRoomSocket({
        roomCode,
        token: authToken,
        roomAccessToken: roomAccessToken || undefined,
        enabled: hydrated && Boolean(roomCode && authToken) && !devtoolsLocked && !isPasswordGated && !roomNotFound,
    })

    const { roomState, members, messages, config } = socket

    const isHost = Boolean(
        currentUserId &&
            ((roomState && roomState.host_id === currentUserId) ||
                (roomMeta && Number(roomMeta.host_id) === currentUserId))
    )
    const isHostOrCohost = Boolean(
        currentUserId &&
            ((roomState &&
                (roomState.host_id === currentUserId ||
                    (roomState.co_host_ids || []).includes(currentUserId))) ||
                (roomMeta && Number(roomMeta.host_id) === currentUserId))
    )

    // Playback sync controller
    const sync = useRoomPlaybackSync({
        playerHandleRef,
        roomState,
        lastSyncEvent: socket.lastSyncEvent,
        currentUserId,
        isHostOrCohost,
        isConnected: socket.status === 'open',
        send: socket.send,
    })

    const patchRoomFallback = useCallback(
        async (patchBody: Record<string, any>) => {
            if (!roomCode || !authToken) return
            try {
                await fetch(
                    `${baseUrl}/api/watch-together/rooms/${encodeURIComponent(roomCode)}/`,
                    {
                        method: 'PATCH',
                        headers: {
                            'Content-Type': 'application/json',
                            Authorization: `Bearer ${authToken}`,
                        },
                        body: JSON.stringify(patchBody),
                    }
                )
            } catch {
                // ignore network error
            }
        },
        [roomCode, authToken]
    )

    const handleSelectMovie = useCallback(
        (movie: SelectedRoomMovie) => {
            if (!isHostOrCohost) return
            const sent = sync.emitChangeMovie({
                movie_id: movie.movie_id,
                movie_slug: movie.movie_slug,
                movie_title: movie.movie_title,
                movie_poster: movie.movie_poster || '',
            })
            if (!sent) {
                patchRoomFallback({
                    movie_id: movie.movie_id,
                    movie_slug: movie.movie_slug,
                    movie_title: movie.movie_title,
                    movie_poster: movie.movie_poster || '',
                })
            }
            setMoviePickerOpen(false)
        },
        [isHostOrCohost, sync, patchRoomFallback]
    )

    const handleSelectEpisode = useCallback(
        (ep: RoomEpisodeItem) => {
            if (!isHostOrCohost) return
            const sent = sync.emitChangeEpisode(ep._id, ep.name)
            if (!sent) {
                patchRoomFallback({
                    episode_id: ep._id,
                    episode_name: ep.name,
                })
            }
        },
        [isHostOrCohost, sync, patchRoomFallback]
    )

    const handleDeleteRoom = useCallback(async () => {
        if (!roomCode || !authToken || deletingRoom) return
        if (
            !window.confirm(
                `Bạn có chắc chắn muốn xóa phòng #${roomCode}? Tất cả thành viên sẽ bị ngắt kết nối ngay lập tức.`
            )
        ) {
            return
        }
        setDeletingRoom(true)
        try {
            const res = await fetch(
                `${baseUrl}/api/watch-together/rooms/${encodeURIComponent(roomCode)}/`,
                {
                    method: 'DELETE',
                    headers: {
                        Authorization: `Bearer ${authToken}`,
                    },
                }
            )
            if (!res.ok) {
                const errData = await res.json().catch(() => ({}))
                window.alert(errData?.detail || 'Không thể xóa phòng. Vui lòng thử lại.')
                setDeletingRoom(false)
                return
            }
            socket.disconnect()
            router.push('/phimhay')
        } catch {
            window.alert('Lỗi kết nối khi xóa phòng. Vui lòng thử lại.')
            setDeletingRoom(false)
        }
    }, [roomCode, authToken, deletingRoom, socket, router])

    const handleKickMember = useCallback(
        (userId: number, username: string) => {
            if (!isHost) return
            if (window.confirm(`Mời thành viên ${username} ra khỏi phòng?`)) {
                socket.send({
                    type: 'KICK',
                    target_user_id: userId,
                    reason: 'Bị mời ra khỏi phòng bởi chủ phòng',
                })
            }
        },
        [isHost, socket]
    )

    const handleVerifyPassword = async (e?: React.FormEvent) => {
        if (e) e.preventDefault()
        const trimmed = passwordInput.trim()
        if (!trimmed) {
            setPasswordError('Vui lòng nhập mật khẩu phòng.')
            return
        }
        setVerifyingPassword(true)
        setPasswordError(null)
        try {
            const res = await fetch(
                `${baseUrl}/api/watch-together/rooms/${encodeURIComponent(roomCode)}/verify-password/`,
                {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        Authorization: `Bearer ${authToken}`,
                    },
                    body: JSON.stringify({ password: trimmed }),
                }
            )
            const data = await res.json().catch(() => ({}))
            if (res.status === 429) {
                setPasswordCooldown(60)
                setPasswordError(data.detail || 'Quá nhiều lần thử sai. Vui lòng đợi 60 giây.')
                return
            }
            if (!res.ok) {
                const remaining = data.remaining_attempts
                const msg =
                    remaining !== undefined
                        ? `${data.detail || 'Mật khẩu không đúng.'} (Còn lại ${remaining} lần thử)`
                        : data.detail || 'Mật khẩu không đúng.'
                setPasswordError(msg)
                return
            }
            if (data.ok && data.room_access_token) {
                setRoomAccessToken(data.room_access_token)
                try {
                    sessionStorage.setItem(`wt_access_${roomCode}`, data.room_access_token)
                } catch {
                    // ignore
                }
                setPasswordError(null)
            } else {
                setPasswordError('Xác thực thất bại. Vui lòng thử lại.')
            }
        } catch {
            setPasswordError('Lỗi kết nối khi kiểm tra mật khẩu. Vui lòng thử lại.')
        } finally {
            setVerifyingPassword(false)
        }
    }

    // AntiDevTools lockdown listener -> immediately disconnect WS
    useEffect(() => {
        if (typeof window === 'undefined') return
        const onLockdown = () => {
            setDevtoolsLocked(true)
            socket.disconnect('Phát hiện DevTools / F12 — đã ngắt kết nối phòng.')
        }
        window.addEventListener(DEVTOOLS_LOCKDOWN_EVENT, onLockdown)
        return () => window.removeEventListener(DEVTOOLS_LOCKDOWN_EVENT, onLockdown)
    }, [socket.disconnect])

    // Subscribe to transient WS events (Reaction, Soundboard, Danmaku)
    useEffect(() => {
        return socket.subscribe((ev: WatchServerEvent) => {
            const t = String(ev.type || '').toUpperCase()

            if (t === 'REACTION_BURST') {
                const id = `rx-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
                const item: FloatingReactionItem = {
                    id,
                    emoji: String(ev.emoji || '❤️'),
                    username: String(ev.username || ''),
                    leftPct: 12 + Math.floor(Math.random() * 76),
                }
                setFloatingReactions((prev) => [...prev.slice(-18), item])
                setTimeout(() => {
                    setFloatingReactions((prev) => prev.filter((r) => r.id !== id))
                }, 2500)
                return
            }

            if (t === 'SOUNDBOARD_PLAY') {
                if (!sfxMutedRef.current && ev.sfx_id) {
                    playSynthSfx(String(ev.sfx_id))
                }
                return
            }

            if (t === 'DANMAKU') {
                const id = `dm-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
                const durationSec = 7 + Math.floor(Math.random() * 3)
                const item: DanmakuItem = {
                    id,
                    username: String(ev.username || ''),
                    text: String(ev.text || ''),
                    color: String(ev.color || '#ffffff'),
                    lane: Math.floor(Math.random() * 7),
                    durationSec,
                }
                setDanmakuList((prev) => [...prev.slice(-24), item])
                setTimeout(() => {
                    setDanmakuList((prev) => prev.filter((d) => d.id !== id))
                }, durationSec * 1000 + 300)
            }
        })
    }, [socket.subscribe])

    // Fetch movie metadata & playback servers locally for the current user
    const targetMovieSlug = roomState?.movie_slug || roomState?.movie_id || ''

    useEffect(() => {
        syncPollCountRef.current = 0
    }, [targetMovieSlug])

    useEffect(() => {
        if (!targetMovieSlug) {
            setMovieData(null)
            setMovieError(null)
            setMovieLoading(false)
            return
        }
        let cancelled = false
        setMovieLoading(true)
        setMovieError(null)
        const headers: Record<string, string> = {}
        if (authToken) headers['Authorization'] = `Bearer ${authToken}`

        fetch(`${baseUrl}/api/movies/${encodeURIComponent(targetMovieSlug)}/`, {
            headers,
            cache: 'no-store',
        })
            .then(async (r) => {
                if (!r.ok) {
                    const errBody = await r.json().catch(() => ({}))
                    throw new Error(
                        errBody?.detail || `Không thể tải dữ liệu phim (${r.status}).`
                    )
                }
                return r.json()
            })
            .then((data) => {
                if (cancelled || !data) return
                const { episodes, audioGroups } = extractEpisodesFromMoviePayload(data)
                setMovieData({
                    _id: String(data._id || data.id || targetMovieSlug),
                    slug: String(data.slug || targetMovieSlug),
                    name: String(data.name || data.title || roomState?.movie_title || ''),
                    poster_url: data.poster_url || data.thumb_url || roomState?.movie_poster,
                    episodes_syncing: Boolean(data.episodes_syncing),
                    episodes,
                    audioGroups,
                })
                setActiveServerId(undefined)
            })
            .catch((err: any) => {
                if (!cancelled) {
                    setMovieError(err?.message || 'Lỗi kết nối khi tải phim.')
                }
            })
            .finally(() => {
                if (!cancelled) setMovieLoading(false)
            })

        return () => {
            cancelled = true
        }
    }, [
        targetMovieSlug,
        authToken,
        roomState?.movie_title,
        roomState?.movie_poster,
        movieRetryNonce,
    ])

    // Auto short poll retry while backend reports episodes_syncing: true and no episodes yet
    useEffect(() => {
        if (
            !targetMovieSlug ||
            movieLoading ||
            movieError ||
            !movieData?.episodes_syncing ||
            movieData.episodes.length > 0 ||
            syncPollCountRef.current >= 8
        ) {
            return
        }
        const timer = setTimeout(() => {
            syncPollCountRef.current += 1
            setMovieRetryNonce((n) => n + 1)
        }, 3500)
        return () => clearTimeout(timer)
    }, [targetMovieSlug, movieLoading, movieError, movieData])

    const activeEpisode = useMemo<RoomEpisodeItem | null>(() => {
        const eps = movieData?.episodes || []
        if (eps.length === 0) return null
        if (roomState?.episode_id) {
            const matched = eps.find(
                (e) =>
                    String(e._id) === String(roomState.episode_id) ||
                    String(e.slug || '') === String(roomState.episode_id)
            )
            if (matched) return matched
        }
        return eps[0]
    }, [movieData, roomState?.episode_id])

    const loginRedirectUrl = `/login?redirect=${encodeURIComponent(
        router.asPath || `/watch-together/${roomCode}`
    )}&next=${encodeURIComponent(router.asPath || `/watch-together/${roomCode}`)}`

    const playerSyncController = useMemo(
        () => ({
            controlRef: playerHandleRef,
            onPlayStateChange: sync.handleLocalPlayStateChange,
            disableMidroll: true,
            prerollOnceKey: `wt_room_${roomCode}`,
            disableResumePrompt: true,
            isViewerLocked: !isHostOrCohost,
            initialIsPlaying: Boolean(roomState?.is_playing),
        }),
        [sync.handleLocalPlayStateChange, roomCode, isHostOrCohost, roomState?.is_playing]
    )

    // Render auth gate if not logged in
    if (hydrated && !authToken) {
        return (
            <>
                <Head>
                    <title>Xem Cùng Nhau | MeoPhim</title>
                    <meta name="robots" content="noindex, nofollow" />
                </Head>
                <div className="min-h-screen bg-[#07090f] flex items-center justify-center p-4">
                    <div className="w-full max-w-md rounded-2xl bg-[#111521] border border-white/10 p-6 text-center space-y-4 shadow-2xl">
                        <div className="w-12 h-12 mx-auto rounded-2xl bg-gradient-to-br from-[#ff5e1a] to-[#ff9a3c] flex items-center justify-center">
                            <LogIn className="w-6 h-6 text-white" />
                        </div>
                        <h1 className="text-lg font-bold text-white">
                            Đăng nhập để vào phòng Xem Cùng Nhau
                        </h1>
                        <p className="text-xs text-gray-400 leading-relaxed">
                            Bạn cần đăng nhập tài khoản MeoPhim để tham gia phòng{' '}
                            <span className="font-mono font-bold text-[#ff9a3c]">{roomCode}</span> và trò chuyện cùng bạn bè.
                        </p>
                        <div className="flex flex-col sm:flex-row gap-2 pt-2">
                            <Link href={loginRedirectUrl}>
                                <a className="flex-1 inline-flex items-center justify-center gap-2 min-h-[40px] py-2.5 px-4 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs hover:brightness-110 transition">
                                    <LogIn className="w-4 h-4" />
                                    Đăng nhập ngay
                                </a>
                            </Link>
                            <Link href="/phimhay">
                                <a className="inline-flex items-center justify-center gap-1.5 min-h-[40px] py-2.5 px-4 rounded-xl bg-white/10 hover:bg-white/15 text-gray-200 font-semibold text-xs transition">
                                    Về trang chủ
                                </a>
                            </Link>
                        </div>
                    </div>
                </div>
            </>
        )
    }

    // Render Password Gate Modal if room requires password and user hasn't unlocked
    if (isPasswordGated || (socket.terminalReason && socket.terminalReason.includes('mật khẩu'))) {
        return (
            <>
                <Head>
                    <title>Phòng #{roomCode} — Yêu cầu mật khẩu | MeoPhim</title>
                    <meta name="robots" content="noindex, nofollow" />
                </Head>
                <div className="min-h-screen bg-[#07090f] flex items-center justify-center p-4">
                    <div className="w-full max-w-md rounded-2xl bg-[#111521] border border-white/15 p-6 sm:p-8 space-y-5 shadow-2xl relative overflow-hidden">
                        <div className="absolute top-0 right-0 w-32 h-32 bg-gradient-to-br from-[#ff5e1a]/20 to-transparent rounded-full blur-2xl pointer-events-none" />

                        <div className="w-14 h-14 mx-auto rounded-2xl bg-[#ff5e1a]/15 border border-[#ff5e1a]/30 flex items-center justify-center text-[#ff9a3c] shadow-lg">
                            <KeyRound className="w-7 h-7" />
                        </div>

                        <div className="text-center space-y-1.5">
                            <h1 className="text-lg font-bold text-white">
                                Phòng được bảo vệ bằng mật khẩu
                            </h1>
                            <p className="text-xs text-gray-300 leading-relaxed">
                                Phòng <span className="font-mono font-bold text-[#ff9a3c]">#{roomCode}</span> yêu cầu mật khẩu truy cập. Vui lòng nhập mật khẩu do chủ phòng chia sẻ.
                            </p>
                        </div>

                        <form onSubmit={handleVerifyPassword} className="space-y-4">
                            <div className="space-y-1.5">
                                <label className="text-[11px] font-semibold text-gray-300 uppercase tracking-wider block">
                                    Mật khẩu phòng
                                </label>
                                <div className="relative">
                                    <input
                                        type={showPassword ? 'text' : 'password'}
                                        value={passwordInput}
                                        onChange={(e) => setPasswordInput(e.target.value)}
                                        placeholder="Nhập mật khẩu (4–32 ký tự)..."
                                        maxLength={32}
                                        disabled={verifyingPassword || passwordCooldown > 0}
                                        autoFocus
                                        className="w-full px-3.5 py-2.5 rounded-xl bg-white/[0.07] border border-white/15 text-white placeholder:text-gray-500 text-sm focus:outline-none focus:border-[#ff5e1a] focus:ring-1 focus:ring-[#ff5e1a] transition pr-10"
                                    />
                                    <button
                                        type="button"
                                        onClick={() => setShowPassword((v) => !v)}
                                        className="absolute right-3 top-1/2 -translate-y-1/2 text-gray-400 hover:text-white transition cursor-pointer"
                                    >
                                        {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                                    </button>
                                </div>
                            </div>

                            {passwordError && (
                                <div className="rounded-xl bg-rose-500/15 border border-rose-500/30 p-2.5 text-xs text-rose-300 flex items-center gap-2">
                                    <AlertTriangle className="w-4 h-4 shrink-0" />
                                    <span>{passwordError}</span>
                                </div>
                            )}

                            <div className="flex flex-col sm:flex-row gap-2 pt-1">
                                <button
                                    type="submit"
                                    disabled={verifyingPassword || passwordCooldown > 0 || !passwordInput.trim()}
                                    className="flex-1 inline-flex items-center justify-center gap-2 min-h-[42px] py-2.5 px-4 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs hover:brightness-110 active:scale-95 transition disabled:opacity-50 cursor-pointer shadow-lg shadow-[#ff5e1a]/20"
                                >
                                    {verifyingPassword ? (
                                        <>
                                            <Loader2 className="w-4 h-4 animate-spin" />
                                            <span>Đang kiểm tra...</span>
                                        </>
                                    ) : passwordCooldown > 0 ? (
                                        <span>Thử lại sau {passwordCooldown}s</span>
                                    ) : (
                                        <>
                                            <Lock className="w-4 h-4" />
                                            <span>Mở khóa vào phòng</span>
                                        </>
                                    )}
                                </button>
                                <Link href="/phimhay">
                                    <a className="inline-flex items-center justify-center gap-1.5 min-h-[42px] py-2.5 px-4 rounded-xl bg-white/10 hover:bg-white/15 text-gray-200 font-semibold text-xs transition">
                                        Quay lại
                                    </a>
                                </Link>
                            </div>
                        </form>
                    </div>
                </div>
            </>
        )
    }

    // Render room closed / 15s auto-destroyed / not found screen
    if (roomNotFound || socket.closedReason || socket.terminalReason || devtoolsLocked) {
        const isClosed = Boolean(socket.closedReason || roomNotFound)
        const reasonText =
            roomNotFound
                ? 'Phòng xem chung đã đóng hoặc không tồn tại.'
                : socket.closedReason ||
                  socket.terminalReason ||
                  'Phiên xem chung đã kết thúc do bảo mật Anti-DevTools.'

        return (
            <>
                <Head>
                    <title>Phòng #{roomCode} | MeoPhim</title>
                    <meta name="robots" content="noindex, nofollow" />
                </Head>
                <div className="min-h-screen bg-[#07090f] flex items-center justify-center p-4">
                    <div className="w-full max-w-md rounded-2xl bg-[#111521] border border-orange-500/30 p-6 sm:p-8 text-center space-y-4 shadow-2xl">
                        <div className="w-14 h-14 mx-auto rounded-2xl bg-orange-500/15 border border-orange-500/30 flex items-center justify-center text-[#ff9a3c]">
                            <AlertTriangle className="w-7 h-7" />
                        </div>
                        <h1 className="text-base sm:text-lg font-bold text-white">
                            {isClosed ? 'Phòng xem chung đã đóng hoặc không tồn tại' : 'Đã ngắt kết nối khỏi phòng'}
                        </h1>
                        <p className="text-xs text-gray-300 leading-relaxed">
                            {reasonText}
                        </p>
                        <div className="flex flex-col sm:flex-row items-center justify-center gap-2 pt-2">
                            <Link href="/phimhay">
                                <a className="w-full sm:w-auto inline-flex items-center justify-center gap-1.5 min-h-[42px] px-5 py-2.5 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs hover:brightness-110 transition shadow-lg shadow-[#ff5e1a]/20">
                                    <ArrowLeft className="w-4 h-4" />
                                    <span>Quay về trang phim</span>
                                </a>
                            </Link>
                            <Link href="/phimhay">
                                <a className="w-full sm:w-auto inline-flex items-center justify-center gap-1.5 min-h-[42px] px-5 py-2.5 rounded-xl bg-white/10 hover:bg-white/15 text-gray-200 font-semibold text-xs transition">
                                    <span>Tạo phòng mới</span>
                                </a>
                            </Link>
                            {!devtoolsLocked && !isClosed && !roomNotFound && (
                                <button
                                    type="button"
                                    onClick={socket.reconnect}
                                    className="w-full sm:w-auto inline-flex items-center justify-center gap-1.5 min-h-[42px] px-4 py-2.5 rounded-xl bg-white/10 hover:bg-white/15 text-gray-200 font-semibold text-xs transition cursor-pointer"
                                >
                                    <RefreshCw className="w-3.5 h-3.5" />
                                    <span>Thử kết nối lại</span>
                                </button>
                            )}
                        </div>
                    </div>
                </div>
            </>
        )
    }

    const isSyncingEpisodes = Boolean(
        targetMovieSlug && movieData?.episodes_syncing && (movieData?.episodes?.length || 0) === 0
    )

    const renderPlayerStageContent = () => {
        if (!targetMovieSlug) {
            if (isHostOrCohost) {
                return (
                    <RoomMoviePicker
                        variant="inline"
                        canPick={isHostOrCohost}
                        currentMovieSlug={targetMovieSlug}
                        onSelectMovie={handleSelectMovie}
                    />
                )
            }
            return (
                <div className="w-full aspect-video bg-[#0c101b] flex flex-col items-center justify-center p-6 text-center space-y-2.5">
                    <div className="w-12 h-12 rounded-2xl bg-white/[0.05] border border-white/10 flex items-center justify-center">
                        <Film className="w-6 h-6 text-[#ff9a3c]" />
                    </div>
                    <p className="text-sm font-bold text-white">
                        Đang chờ chủ phòng chọn phim...
                    </p>
                    <p className="text-xs text-gray-400 max-w-md">
                        Phòng <span className="font-mono text-[#ff9a3c]">#{roomCode}</span> đang mở.
                        Ngay khi chủ phòng chọn phim, trình phát sẽ tự động đồng bộ!
                    </p>
                </div>
            )
        }

        if (movieLoading || isSyncingEpisodes) {
            return (
                <div className="w-full aspect-video bg-[#0c101b] flex flex-col items-center justify-center p-6 text-center space-y-2.5">
                    <Loader2 className="w-7 h-7 animate-spin text-[#ff9a3c]" />
                    <p className="text-xs sm:text-sm font-semibold text-gray-200">
                        {isSyncingEpisodes
                            ? 'Đang đồng bộ danh sách tập phim từ máy chủ...'
                            : 'Đang tải nguồn phim...'}
                    </p>
                </div>
            )
        }

        if (movieError) {
            return (
                <div className="w-full aspect-video bg-[#0c101b] flex flex-col items-center justify-center p-6 text-center space-y-3">
                    <AlertTriangle className="w-8 h-8 text-amber-400" />
                    <p className="text-xs sm:text-sm font-semibold text-gray-200">{movieError}</p>
                    <div className="flex flex-wrap items-center justify-center gap-2">
                        <button
                            type="button"
                            onClick={() => setMovieRetryNonce((n) => n + 1)}
                            className="inline-flex items-center gap-1.5 min-h-[40px] px-4 py-2 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                        >
                            <RefreshCw className="w-3.5 h-3.5" />
                            <span>Thử tải lại</span>
                        </button>
                        {isHostOrCohost && (
                            <button
                                type="button"
                                onClick={() => setMoviePickerOpen(true)}
                                className="inline-flex items-center gap-1.5 min-h-[40px] px-4 py-2 rounded-xl bg-white/10 hover:bg-white/15 text-white font-semibold text-xs cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                            >
                                <Film className="w-3.5 h-3.5" />
                                <span>Chọn phim khác</span>
                            </button>
                        )}
                    </div>
                </div>
            )
        }

        if (!activeEpisode) {
            return (
                <div className="w-full aspect-video bg-[#0c101b] flex flex-col items-center justify-center p-6 text-center space-y-3">
                    <Film className="w-9 h-9 text-gray-500" />
                    <p className="text-xs sm:text-sm font-semibold text-gray-200">
                        Phim hiện chưa có nguồn phát khả dụng
                    </p>
                    <div className="flex flex-wrap items-center justify-center gap-2">
                        <button
                            type="button"
                            onClick={() => setMovieRetryNonce((n) => n + 1)}
                            className="inline-flex items-center gap-1.5 min-h-[40px] px-4 py-2 rounded-xl bg-white/10 hover:bg-white/15 text-white font-semibold text-xs cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                        >
                            <RefreshCw className="w-3.5 h-3.5" />
                            <span>Thử tải lại</span>
                        </button>
                        {isHostOrCohost && (
                            <button
                                type="button"
                                onClick={() => setMoviePickerOpen(true)}
                                className="inline-flex items-center gap-1.5 min-h-[40px] px-4 py-2 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                            >
                                <Film className="w-3.5 h-3.5" />
                                <span>Chọn phim khác</span>
                            </button>
                        )}
                    </div>
                </div>
            )
        }

        return (
            <Player
                key={`${movieData?.slug || 'm'}-${activeEpisode._id}`}
                url={activeEpisode.video_url || ''}
                hlsUrl={activeEpisode.hls_url}
                servers={activeEpisode.servers}
                activeServerId={activeServerId}
                onServerChange={(srvId) => setActiveServerId(srvId)}
                movieTitle={movieData?.name || roomState?.movie_title}
                episodeLabel={activeEpisode.name || roomState?.episode_name}
                poster={imageUrl(movieData?.poster_url || roomState?.movie_poster)}
                movieId={movieData?._id || roomState?.movie_id}
                movieSlug={movieData?.slug || roomState?.movie_slug}
                episodeId={activeEpisode._id}
                episodeSlug={activeEpisode.slug}
                episodeSeason={activeEpisode.season || 1}
                episodeNumber={activeEpisode.number || 1}
                audioType={activeEpisode.audio_type}
                subtitles={activeEpisode.subtitles}
                token={authToken}
                forceResetSeek
                syncController={playerSyncController}
                {...({ disablePreroll: true } as Record<string, unknown>)}
                adOverlaySlot={
                    <>
                        {/* Viewer Sync Lock Indicator */}
                        {!isHostOrCohost && (
                            <div className="pointer-events-none absolute top-3 right-3 z-30 inline-flex items-center gap-1.5 rounded-full bg-black/70 border border-white/15 px-3 py-1 text-[11px] font-semibold text-white/90 backdrop-blur-sm">
                                <Lock className="w-3 h-3 text-[#ff9a3c]" />
                                <span>Đồng bộ theo chủ phòng</span>
                            </div>
                        )}

                        {/* Autoplay Muted Fallback Prompt */}
                        {sync.needsUnmutePrompt && (
                            <div className="pointer-events-auto absolute inset-x-0 bottom-14 sm:bottom-16 z-40 flex justify-center px-3">
                                <button
                                    type="button"
                                    data-no-popunder="true"
                                    onClick={sync.unmuteAndSync}
                                    className="inline-flex items-center gap-2 min-h-[44px] px-4 py-2 rounded-full bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs sm:text-sm shadow-[0_8px_28px_rgba(255,94,26,0.6)] border border-white/25 hover:brightness-110 active:scale-95 transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
                                >
                                    <Volume2 className="w-4 h-4 animate-pulse" />
                                    <span>Chạm để bật âm thanh</span>
                                </button>
                            </div>
                        )}

                        {/* Danmaku & Floating Reactions */}
                        <DanmakuOverlay
                            items={danmakuList}
                            reactions={floatingReactions}
                            enabled={danmakuEnabled}
                        />
                    </>
                }
            />
        )
    }

    return (
        <>
            <Head>
                <title>
                    {roomState?.movie_title
                        ? `${roomState.movie_title} — Phòng #${roomCode} | Xem Cùng Nhau`
                        : `Phòng #${roomCode} | Xem Cùng Nhau`}
                </title>
                <meta name="robots" content="noindex, nofollow" />
            </Head>

            <div className="min-h-screen bg-[#07090f] text-white pb-10">
                {/* Room Header Bar */}
                <header className="bg-[#0b0e17]/95 border-b border-white/10 px-3 sm:px-6 py-2.5">
                    <div className="max-w-[1600px] mx-auto flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2.5 min-w-0">
                            <Link href="/phimhay">
                                <a
                                    aria-label="Quay lại"
                                    className="min-h-[40px] min-w-[40px] p-2 rounded-xl bg-white/[0.06] hover:bg-white/15 text-gray-300 transition shrink-0 flex items-center justify-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                                >
                                    <ArrowLeft className="w-4 h-4" />
                                </a>
                            </Link>
                            <div className="min-w-0">
                                <div className="flex items-center gap-2 flex-wrap">
                                    <span className="px-2 py-0.5 rounded-md bg-orange-500/20 border border-orange-500/35 text-[#ff9a3c] font-mono text-xs font-bold tracking-wider">
                                        #{roomCode}
                                    </span>
                                    {Boolean(roomState?.has_password || roomMeta?.has_password) && (
                                        <span className="px-2 py-0.5 rounded-md bg-amber-500/15 border border-amber-500/30 text-amber-300 text-[11px] font-semibold flex items-center gap-1">
                                            <Lock className="w-3 h-3" /> Có mật khẩu
                                        </span>
                                    )}
                                    <h1 className="text-sm sm:text-base font-bold text-white truncate max-w-[190px] sm:max-w-[420px]">
                                        {roomState?.movie_title ||
                                            movieData?.name ||
                                            'Phòng Xem Cùng Nhau'}
                                    </h1>
                                    {(roomState?.episode_name || activeEpisode?.name) && (
                                        <span className="text-xs text-gray-400 hidden sm:inline">
                                            • {roomState?.episode_name || activeEpisode?.name}
                                        </span>
                                    )}
                                </div>
                                <div className="flex flex-wrap items-center gap-2.5 text-[11px] text-gray-400 mt-0.5">
                                    <span className="inline-flex items-center gap-1">
                                        {socket.status === 'open' ? (
                                            <>
                                                <Wifi className="w-3 h-3 text-emerald-400" />
                                                <span className="text-emerald-400">Đã kết nối</span>
                                            </>
                                        ) : socket.status === 'connecting' ? (
                                            <>
                                                <RefreshCw className="w-3 h-3 text-amber-400 animate-spin" />
                                                <span className="text-amber-400">Đang kết nối...</span>
                                            </>
                                        ) : (
                                            <>
                                                <WifiOff className="w-3 h-3 text-red-400" />
                                                <span className="text-red-400">Đang thử lại...</span>
                                            </>
                                        )}
                                    </span>
                                    <span className="inline-flex items-center gap-1">
                                        <Users className="w-3 h-3" />
                                        {members.length} người
                                    </span>
                                    {isHost ? (
                                        <span className="inline-flex items-center gap-1 text-amber-300 font-semibold">
                                            <Crown className="w-3 h-3" /> Chủ phòng
                                        </span>
                                    ) : isHostOrCohost ? (
                                        <span className="inline-flex items-center gap-1 text-sky-300 font-semibold">
                                            <Shield className="w-3 h-3" /> Phó phòng
                                        </span>
                                    ) : (
                                        <span className="inline-flex items-center gap-1 text-gray-400">
                                            <Lock className="w-3 h-3" /> Đồng bộ theo chủ phòng
                                        </span>
                                    )}
                                </div>
                            </div>
                        </div>

                        {/* Quick Actions Bar */}
                        <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
                            {isHostOrCohost && (
                                <button
                                    type="button"
                                    onClick={() => setMoviePickerOpen(true)}
                                    className="inline-flex items-center gap-1.5 min-h-[40px] px-3 py-1.5 rounded-xl bg-white/[0.08] hover:bg-white/[0.15] border border-white/15 text-xs font-bold text-white transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                                    title="Chọn hoặc đổi phim đang chiếu"
                                >
                                    <Film className="w-3.5 h-3.5 text-[#ff9a3c]" />
                                    <span>{targetMovieSlug ? 'Đổi phim' : 'Chọn phim'}</span>
                                </button>
                            )}

                            {!isHostOrCohost && (
                                <button
                                    type="button"
                                    onClick={sync.syncNow}
                                    className="inline-flex items-center gap-1.5 min-h-[40px] px-3 py-1.5 rounded-xl bg-white/[0.06] hover:bg-white/15 border border-white/10 text-xs font-semibold text-gray-200 transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                                    title="Đồng bộ lại thời gian video theo chủ phòng"
                                >
                                    <RefreshCw className="w-3.5 h-3.5 text-emerald-400" />
                                    <span className="hidden sm:inline">Đồng bộ ngay</span>
                                </button>
                            )}

                            <button
                                type="button"
                                onClick={() => setInviteOpen(true)}
                                className="inline-flex items-center gap-1.5 min-h-[40px] px-3.5 py-1.5 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs hover:brightness-110 transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
                            >
                                <UserPlus className="w-3.5 h-3.5" />
                                <span>Mời bạn</span>
                            </button>

                            {isHost && (
                                <button
                                    type="button"
                                    disabled={deletingRoom}
                                    onClick={handleDeleteRoom}
                                    className="inline-flex items-center gap-1.5 min-h-[40px] px-3 py-1.5 rounded-xl bg-red-600/90 hover:bg-red-600 border border-red-400/40 text-white font-bold text-xs transition disabled:opacity-50 cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
                                    title="Xóa phòng xem chung"
                                >
                                    <Trash2 className="w-3.5 h-3.5" />
                                    <span className="hidden sm:inline">
                                        {deletingRoom ? 'Đang xóa...' : 'Xóa phòng'}
                                    </span>
                                </button>
                            )}
                        </div>
                    </div>
                </header>

                {/* Non-fatal Error Toast */}
                {socket.errorMessage && (
                    <div className="max-w-[1600px] mx-auto px-3 sm:px-6 pt-3">
                        <div className="rounded-xl bg-amber-500/15 border border-amber-500/30 px-3.5 py-2 flex items-center justify-between text-xs text-amber-200">
                            <span>{socket.errorMessage}</span>
                            <button
                                type="button"
                                onClick={socket.clearLocalError}
                                className="text-amber-300 hover:text-white font-bold ml-3 cursor-pointer"
                            >
                                Đóng
                            </button>
                        </div>
                    </div>
                )}

                {/* Main Responsive Grid: Stage (Left) + Chat (Right) */}
                <main className="max-w-[1600px] mx-auto px-0 sm:px-6 lg:pt-4 grid grid-cols-1 lg:grid-cols-12 gap-3 lg:gap-4">
                    {/* Left Column: Player Stage + Tools */}
                    <div className="lg:col-span-8 space-y-3">
                        <div className="sticky top-0 z-30 lg:static bg-[#07090f] lg:bg-transparent">
                            <div className="relative sm:rounded-2xl overflow-hidden border-y sm:border border-white/10 bg-black shadow-2xl">
                                {renderPlayerStageContent()}
                            </div>
                        </div>

                        {/* Mobile Portrait Tab Switcher (< lg) */}
                        <div className="lg:hidden px-3 pt-1">
                            <div className="grid grid-cols-3 gap-1 p-1 rounded-xl bg-[#111521] border border-white/10">
                                <button
                                    type="button"
                                    onClick={() => setMobileTab('chat')}
                                    className={`min-h-[40px] px-2 py-1.5 rounded-lg text-xs font-bold inline-flex items-center justify-center gap-1.5 transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                        mobileTab === 'chat'
                                            ? 'bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white'
                                            : 'text-gray-300 hover:text-white'
                                    }`}
                                >
                                    <MessageCircle className="w-3.5 h-3.5" />
                                    <span>Chat ({messages.length})</span>
                                </button>
                                <button
                                    type="button"
                                    onClick={() => setMobileTab('episodes')}
                                    className={`min-h-[40px] px-2 py-1.5 rounded-lg text-xs font-bold inline-flex items-center justify-center gap-1.5 transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                        mobileTab === 'episodes'
                                            ? 'bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white'
                                            : 'text-gray-300 hover:text-white'
                                    }`}
                                >
                                    <ListVideo className="w-3.5 h-3.5" />
                                    <span>Tập phim</span>
                                </button>
                                <button
                                    type="button"
                                    onClick={() => setMobileTab('fun')}
                                    className={`min-h-[40px] px-2 py-1.5 rounded-lg text-xs font-bold inline-flex items-center justify-center gap-1.5 transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                        mobileTab === 'fun'
                                            ? 'bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white'
                                            : 'text-gray-300 hover:text-white'
                                    }`}
                                >
                                    <Sparkles className="w-3.5 h-3.5" />
                                    <span>Tương tác</span>
                                </button>
                            </div>
                        </div>

                        {/* FunBar (Soundboard, Reactions, Danmaku) */}
                        <div
                            className={`px-3 sm:px-0 space-y-3 ${
                                mobileTab === 'fun' ? 'block' : 'hidden lg:block'
                            }`}
                        >
                            <FunBar
                                enabled={config?.enable_fun_interactions !== false}
                                sfxMuted={sfxMuted}
                                onToggleSfxMute={() => setSfxMuted((v) => !v)}
                                danmakuEnabled={danmakuEnabled}
                                onToggleDanmaku={() => setDanmakuEnabled((v) => !v)}
                                onSendReaction={(emoji) =>
                                    socket.send({ type: 'REACTION_BURST', emoji })
                                }
                                onPlaySoundboard={(sfxId) =>
                                    socket.send({ type: 'SOUNDBOARD_PLAY', sfx_id: sfxId })
                                }
                                onSendDanmaku={(text, color) =>
                                    socket.send({ type: 'DANMAKU', text, color })
                                }
                            />
                        </div>

                        {/* Episode & Audio Switcher */}
                        <div
                            className={`px-3 sm:px-0 space-y-3 ${
                                mobileTab === 'episodes' ? 'block' : 'hidden lg:block'
                            }`}
                        >
                            {(movieData?.episodes?.length || 0) > 0 && (
                                <RoomEpisodePanel
                                    movieTitle={movieData?.name || roomState?.movie_title}
                                    episodes={movieData?.episodes || []}
                                    audioGroups={movieData?.audioGroups || []}
                                    activeEpisodeId={activeEpisode?._id || roomState?.episode_id}
                                    canControl={isHostOrCohost}
                                    onSelectEpisode={handleSelectEpisode}
                                    onOpenMoviePicker={
                                        isHostOrCohost
                                            ? () => setMoviePickerOpen(true)
                                            : undefined
                                    }
                                />
                            )}
                        </div>
                    </div>

                    {/* Right Column: Live Chat Panel with Rolling 50-Message Cap */}
                    <div
                        className={`lg:col-span-4 px-3 sm:px-0 space-y-3 ${
                            mobileTab === 'chat' ? 'block' : 'hidden lg:block'
                        }`}
                    >
                        <RoomChatPanel
                            messages={messages}
                            currentUserId={currentUserId}
                            hostId={roomState?.host_id || (roomMeta ? Number(roomMeta.host_id) : 0)}
                            coHostIds={roomState?.co_host_ids || []}
                            slowModeSeconds={Number(roomState?.slow_mode || 0)}
                            roomCode={roomCode}
                            hasPassword={Boolean(roomState?.has_password || roomMeta?.has_password)}
                            viewerCount={members.length}
                            members={members}
                            disabled={socket.status !== 'open'}
                            onKickMember={handleKickMember}
                            onSendChat={(text) => socket.send({ type: 'CHAT_SEND', text })}
                        />
                    </div>
                </main>
            </div>

            <InviteDialog
                open={inviteOpen}
                roomCode={roomCode}
                token={authToken}
                onClose={() => setInviteOpen(false)}
            />

            <RoomMoviePicker
                variant="modal"
                open={moviePickerOpen}
                canPick={isHostOrCohost}
                currentMovieSlug={targetMovieSlug}
                onSelectMovie={handleSelectMovie}
                onClose={() => setMoviePickerOpen(false)}
            />
        </>
    )
}

export default WatchTogetherRoomPage
