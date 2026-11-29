import { useCallback, useEffect, useRef, useState } from 'react'
import { baseUrl } from 'utils'

export type WatchSocketStatus = 'idle' | 'connecting' | 'open' | 'closed' | 'error'

export interface WatchRoomMeta {
    code: string
    host_id: number
    co_host_ids: number[]
    movie_id: string
    movie_slug: string
    movie_title: string
    movie_poster: string
    episode_id: string
    episode_name: string
    privacy: 'public' | 'private' | 'whitelist' | string
    has_password?: boolean
    whitelist_ids?: number[]
    banned_ids?: number[]
    is_playing: boolean
    video_time: number
    server_timestamp: number
    slow_mode: number
    allow_guest_voice: boolean
    created_at?: number
}

export interface WatchRoomMember {
    user_id: number
    username: string
    avatar?: string
    joined_at?: number
    voice_active?: boolean
    is_muted?: boolean
    speaking?: boolean
}

export interface WatchChatMessage {
    id: string
    user_id: number
    username: string
    avatar?: string
    text: string
    timestamp: number
    isSystem?: boolean
}

export interface WatchPublicConfig {
    is_enabled: boolean
    enable_voice_chat: boolean
    enable_fun_interactions: boolean
    max_users_per_room: number
    max_voice_speakers_per_room: number
    default_slow_mode_seconds: number
}

export interface WatchServerEvent {
    type: string
    [key: string]: any
}

export type WatchEventListener = (event: WatchServerEvent) => void

export interface UseWatchRoomSocketOptions {
    roomCode: string
    token?: string
    roomAccessToken?: string
    enabled?: boolean
    onEvent?: WatchEventListener
}

export interface UseWatchRoomSocketReturn {
    status: WatchSocketStatus
    errorMessage: string | null
    terminalReason: string | null
    closedReason: string | null
    roomState: WatchRoomMeta | null
    members: WatchRoomMember[]
    messages: WatchChatMessage[]
    voicePeers: number[]
    config: WatchPublicConfig | null
    iceServers: RTCIceServer[]
    lastSyncEvent: WatchServerEvent | null
    send: (payload: Record<string, any>) => boolean
    subscribe: (listener: WatchEventListener) => () => void
    disconnect: (reason?: string) => void
    reconnect: () => void
    clearLocalError: () => void
}

const MAX_CHAT_DOM_MESSAGES = 50
const BASE_BACKOFF_MS = 1000
const MAX_BACKOFF_MS = 15000

function buildWsUrl(roomCode: string, ticket: string, roomAccessToken?: string): string {
    const cleanCode = encodeURIComponent(roomCode.trim().toUpperCase())
    const cleanTicket = encodeURIComponent(ticket)
    let qs = `ticket=${cleanTicket}`
    if (roomAccessToken) {
        qs += `&room_access_token=${encodeURIComponent(roomAccessToken)}`
    }
    const configured = (process.env.NEXT_PUBLIC_WT_WS_URL || '').trim().replace(/\/+$/, '')

    if (configured) {
        if (/^wss?:\/\//i.test(configured)) {
            return `${configured}/ws/watch-together/${cleanCode}/?${qs}`
        }
        if (/^https?:\/\//i.test(configured)) {
            const wsOrigin = configured.replace(/^http/i, 'ws')
            return `${wsOrigin}/ws/watch-together/${cleanCode}/?${qs}`
        }
    }

    if (typeof window !== 'undefined') {
        const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
        return `${proto}//${window.location.host}/ws/watch-together/${cleanCode}/?${qs}`
    }

    return `ws://127.0.0.1:8000/ws/watch-together/${cleanCode}/?${qs}`
}

export function useWatchRoomSocket({
    roomCode,
    token,
    roomAccessToken,
    enabled = true,
    onEvent,
}: UseWatchRoomSocketOptions): UseWatchRoomSocketReturn {
    const [status, setStatus] = useState<WatchSocketStatus>('idle')
    const [errorMessage, setErrorMessage] = useState<string | null>(null)
    const [terminalReason, setTerminalReason] = useState<string | null>(null)
    const [closedReason, setClosedReason] = useState<string | null>(null)
    const [roomState, setRoomState] = useState<WatchRoomMeta | null>(null)
    const [members, setMembers] = useState<WatchRoomMember[]>([])
    const [messages, setMessages] = useState<WatchChatMessage[]>([])
    const [voicePeers, setVoicePeers] = useState<number[]>([])
    const [config, setConfig] = useState<WatchPublicConfig | null>(null)
    const [iceServers, setIceServers] = useState<RTCIceServer[]>([
        { urls: 'stun:stun.l.google.com:19302' },
    ])
    const [lastSyncEvent, setLastSyncEvent] = useState<WatchServerEvent | null>(null)
    const [connectNonce, setConnectNonce] = useState<number>(0)

    const wsRef = useRef<WebSocket | null>(null)
    const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const retryAttemptRef = useRef<number>(0)
    const intentionallyClosedRef = useRef<boolean>(false)
    const listenersRef = useRef<Set<WatchEventListener>>(new Set())
    const onEventRef = useRef<WatchEventListener | undefined>(onEvent)
    onEventRef.current = onEvent

    const clearRetryTimer = useCallback(() => {
        if (retryTimerRef.current) {
            clearTimeout(retryTimerRef.current)
            retryTimerRef.current = null
        }
    }, [])

    const notifyListeners = useCallback((ev: WatchServerEvent) => {
        onEventRef.current?.(ev)
        listenersRef.current.forEach((fn) => {
            try {
                fn(ev)
            } catch {
                // ignore listener errors
            }
        })
    }, [])

    const subscribe = useCallback((listener: WatchEventListener) => {
        listenersRef.current.add(listener)
        return () => {
            listenersRef.current.delete(listener)
        }
    }, [])

    const send = useCallback((payload: Record<string, any>): boolean => {
        const ws = wsRef.current
        if (!ws || ws.readyState !== WebSocket.OPEN) {
            return false
        }
        try {
            ws.send(JSON.stringify(payload))
            return true
        } catch {
            return false
        }
    }, [])

    const disconnect = useCallback(
        (reason?: string) => {
            intentionallyClosedRef.current = true
            clearRetryTimer()
            if (reason) {
                setTerminalReason(reason)
            }
            const ws = wsRef.current
            wsRef.current = null
            if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
                try {
                    ws.close(1000, reason || 'client_disconnect')
                } catch {
                    // ignore
                }
            }
            setStatus('closed')
        },
        [clearRetryTimer]
    )

    const reconnect = useCallback(() => {
        intentionallyClosedRef.current = false
        retryAttemptRef.current = 0
        setTerminalReason(null)
        setClosedReason(null)
        setErrorMessage(null)
        setConnectNonce((n) => n + 1)
    }, [])

    const clearLocalError = useCallback(() => {
        setErrorMessage(null)
    }, [])

    // Mobile screen wakeup & network recovery auto-resync
    useEffect(() => {
        if (!enabled || !roomCode || !token) return

        const handleWakeup = () => {
            if (document.visibilityState === 'visible') {
                const ws = wsRef.current
                if (
                    !intentionallyClosedRef.current &&
                    (!ws || ws.readyState === WebSocket.CLOSED || ws.readyState === WebSocket.CLOSING)
                ) {
                    reconnect()
                }
            }
        }

        const handlePageShow = () => {
            const ws = wsRef.current
            if (
                !intentionallyClosedRef.current &&
                (!ws || ws.readyState === WebSocket.CLOSED || ws.readyState === WebSocket.CLOSING)
            ) {
                reconnect()
            }
        }

        document.addEventListener('visibilitychange', handleWakeup)
        window.addEventListener('pageshow', handlePageShow)
        window.addEventListener('online', handleWakeup)

        return () => {
            document.removeEventListener('visibilitychange', handleWakeup)
            window.removeEventListener('pageshow', handlePageShow)
            window.removeEventListener('online', handleWakeup)
        }
    }, [enabled, roomCode, token, reconnect])

    useEffect(() => {
        if (!enabled || !roomCode || !token) {
            setStatus('idle')
            return
        }

        let cancelled = false
        intentionallyClosedRef.current = false

        const openSocket = async () => {
            if (cancelled || intentionallyClosedRef.current) return
            clearRetryTimer()
            setStatus('connecting')

            try {
                const res = await fetch(`${baseUrl}/api/watch-together/ws-ticket/`, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        Authorization: `Bearer ${token}`,
                    },
                    cache: 'no-store',
                })

                const data = await res.json().catch(() => ({}))
                if (cancelled || intentionallyClosedRef.current) return

                if (!res.ok || !data?.ticket) {
                    const detail =
                        data?.detail ||
                        (res.status === 401
                            ? 'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.'
                            : res.status === 403
                            ? 'Bạn không có quyền tham gia Xem Cùng Nhau.'
                            : 'Không thể xin vé kết nối phòng.')
                    setErrorMessage(detail)
                    if (res.status === 401 || res.status === 403 || res.status === 503) {
                        intentionallyClosedRef.current = true
                        setTerminalReason(detail)
                        setStatus('error')
                        return
                    }
                    throw new Error(detail)
                }

                const wsUrl = buildWsUrl(roomCode, data.ticket, roomAccessToken)
                const ws = new WebSocket(wsUrl)
                wsRef.current = ws

                ws.onopen = () => {
                    if (cancelled) {
                        ws.close(1000)
                        return
                    }
                    retryAttemptRef.current = 0
                    setStatus('open')
                    setErrorMessage(null)
                }

                ws.onmessage = (msgEv) => {
                    let dataObj: WatchServerEvent
                    try {
                        dataObj = JSON.parse(msgEv.data)
                    } catch {
                        return
                    }
                    if (!dataObj || typeof dataObj.type !== 'string') return

                    const t = dataObj.type.toUpperCase()

                    switch (t) {
                        case 'ROOM_SNAPSHOT': {
                            if (dataObj.room) setRoomState(dataObj.room)
                            if (Array.isArray(dataObj.members)) setMembers(dataObj.members)
                            if (Array.isArray(dataObj.voice_peers)) {
                                setVoicePeers(dataObj.voice_peers.map((x: any) => Number(x)))
                            }
                            if (Array.isArray(dataObj.recent_chat)) {
                                setMessages(dataObj.recent_chat.slice(-MAX_CHAT_DOM_MESSAGES))
                            }
                            if (dataObj.config) setConfig(dataObj.config)
                            if (Array.isArray(dataObj.ice_servers) && dataObj.ice_servers.length > 0) {
                                setIceServers(dataObj.ice_servers)
                            }
                            setLastSyncEvent(dataObj)
                            break
                        }

                        case 'MEMBER_JOIN': {
                            const member = dataObj.member as WatchRoomMember | undefined
                            if (member && typeof member.user_id === 'number') {
                                setMembers((prev) => {
                                    const filtered = prev.filter((m) => m.user_id !== member.user_id)
                                    return [...filtered, member]
                                })
                            }
                            break
                        }

                        case 'MEMBER_LEAVE': {
                            const uid = Number(dataObj.user_id)
                            setMembers((prev) => prev.filter((m) => m.user_id !== uid))
                            setVoicePeers((prev) => prev.filter((id) => id !== uid))
                            break
                        }

                        case 'HOST_TRANSFERRED': {
                            const newHostId = Number(dataObj.new_host_id)
                            setRoomState((prev) =>
                                prev
                                    ? {
                                          ...prev,
                                          host_id: newHostId,
                                          co_host_ids: (prev.co_host_ids || []).filter(
                                              (id) => id !== newHostId
                                          ),
                                      }
                                    : prev
                            )
                            setMessages((prev) =>
                                [
                                    ...prev,
                                    {
                                        id: `sys-${Date.now()}-${Math.random()}`,
                                        user_id: 0,
                                        username: 'Hệ thống',
                                        text: `${dataObj.new_host_username || 'Thành viên'} đã trở thành Chủ phòng mới.`,
                                        timestamp: Date.now(),
                                        isSystem: true,
                                    },
                                ].slice(-MAX_CHAT_DOM_MESSAGES)
                            )
                            break
                        }

                        case 'ROOM_UPDATED':
                        case 'ADMIN_TOGGLE_ROOM_FEATURE': {
                            if (dataObj.room) {
                                setRoomState(dataObj.room)
                            }
                            break
                        }

                        case 'CONFIG_UPDATED': {
                            if (dataObj.config) {
                                setConfig((prev) => ({ ...(prev || {}), ...dataObj.config }))
                            }
                            break
                        }

                        case 'PLAY':
                        case 'PAUSE':
                        case 'SEEK':
                        case 'HEARTBEAT': {
                            setRoomState((prev) =>
                                prev
                                    ? {
                                          ...prev,
                                          is_playing:
                                              typeof dataObj.is_playing === 'boolean'
                                                  ? dataObj.is_playing
                                                  : prev.is_playing,
                                          video_time:
                                              typeof dataObj.video_time === 'number'
                                                  ? dataObj.video_time
                                                  : prev.video_time,
                                          server_timestamp:
                                              typeof dataObj.server_timestamp === 'number'
                                                  ? dataObj.server_timestamp
                                                  : Date.now(),
                                      }
                                    : prev
                            )
                            setLastSyncEvent(dataObj)
                            break
                        }

                        case 'CHANGE_EPISODE': {
                            setRoomState((prev) =>
                                prev
                                    ? {
                                          ...prev,
                                          episode_id: String(dataObj.episode_id || ''),
                                          episode_name: String(dataObj.episode_name || ''),
                                          video_time: 0,
                                          is_playing:
                                              typeof dataObj.is_playing === 'boolean'
                                                  ? dataObj.is_playing
                                                  : true,
                                          server_timestamp: Number(dataObj.server_timestamp || Date.now()),
                                      }
                                    : prev
                            )
                            setLastSyncEvent(dataObj)
                            break
                        }

                        case 'CHANGE_MOVIE': {
                            setRoomState((prev) =>
                                prev
                                    ? {
                                          ...prev,
                                          movie_id: String(dataObj.movie_id || ''),
                                          movie_slug: String(dataObj.movie_slug || ''),
                                          movie_title: String(dataObj.movie_title || ''),
                                          movie_poster: String(dataObj.movie_poster || ''),
                                          episode_id: String(dataObj.episode_id || ''),
                                          episode_name: String(dataObj.episode_name || ''),
                                          video_time: 0,
                                          is_playing:
                                              typeof dataObj.is_playing === 'boolean'
                                                  ? dataObj.is_playing
                                                  : false,
                                          server_timestamp: Number(dataObj.server_timestamp || Date.now()),
                                      }
                                    : prev
                            )
                            setLastSyncEvent(dataObj)
                            break
                        }

                        case 'CHAT_MESSAGE': {
                            const msg = dataObj.message as WatchChatMessage | undefined
                            if (msg && msg.id) {
                                setMessages((prev) => {
                                    if (prev.some((m) => m.id === msg.id)) return prev
                                    return [...prev, msg].slice(-MAX_CHAT_DOM_MESSAGES)
                                })
                            }
                            break
                        }

                        case 'CHAT_PURGE_USER': {
                            const uid = Number(dataObj.user_id)
                            setMessages((prev) => prev.filter((m) => m.user_id !== uid))
                            break
                        }

                        case 'ADMIN_DELETE_MESSAGE': {
                            const msgId = String(dataObj.message_id || '')
                            if (msgId) {
                                setMessages((prev) => prev.filter((m) => m.id !== msgId))
                            }
                            break
                        }

                        case 'ADMIN_SYSTEM_NOTICE': {
                            const noticeText = String(dataObj.message || '').trim()
                            if (noticeText) {
                                setMessages((prev) =>
                                    [
                                        ...prev,
                                        {
                                            id: `admin-${Date.now()}-${Math.random()}`,
                                            user_id: 0,
                                            username: 'Quản trị viên',
                                            text: noticeText,
                                            timestamp: Number(dataObj.timestamp || Date.now()),
                                            isSystem: true,
                                        },
                                    ].slice(-MAX_CHAT_DOM_MESSAGES)
                                )
                            }
                            break
                        }

                        case 'CHAT_RATE_LIMITED': {
                            const rateMsg = String(dataObj.message || 'Bạn đang chat quá nhanh, chờ giây lát...')
                            setErrorMessage(rateMsg)
                            break
                        }

                        case 'VOICE_JOIN':
                        case 'VOICE_LEAVE': {
                            if (Array.isArray(dataObj.voice_peers)) {
                                const peers = dataObj.voice_peers.map((x: any) => Number(x))
                                setVoicePeers(peers)
                                setMembers((prev) =>
                                    prev.map((m) => ({
                                        ...m,
                                        voice_active: peers.includes(m.user_id),
                                    }))
                                )
                            }
                            break
                        }

                        case 'VOICE_STATE_UPDATE': {
                            const uid = Number(dataObj.user_id)
                            setMembers((prev) =>
                                prev.map((m) =>
                                    m.user_id === uid
                                        ? {
                                              ...m,
                                              is_muted: Boolean(dataObj.is_muted),
                                              speaking: Boolean(dataObj.speaking),
                                          }
                                        : m
                                )
                            )
                            break
                        }

                        case 'HOST_MUTE_USER_VOICE': {
                            const targetId = Number(dataObj.target_user_id)
                            setMembers((prev) =>
                                prev.map((m) =>
                                    m.user_id === targetId
                                        ? { ...m, is_muted: true, speaking: false }
                                        : m
                                )
                            )
                            break
                        }

                        case 'LOCK_VOICE_ALL': {
                            if (Array.isArray(dataObj.voice_peers)) {
                                setVoicePeers(dataObj.voice_peers.map((x: any) => Number(x)))
                            }
                            setRoomState((prev) =>
                                prev ? { ...prev, allow_guest_voice: false } : prev
                            )
                            break
                        }

                        case 'ROOM_CLOSED': {
                            intentionallyClosedRef.current = true
                            clearRetryTimer()
                            const reason = String(dataObj.reason || 'Chủ phòng đã đóng phòng.')
                            setClosedReason(reason)
                            setTerminalReason(reason)
                            setErrorMessage(reason)
                            setStatus('closed')
                            try {
                                ws.close(1000, 'ROOM_CLOSED')
                            } catch {
                                // ignore
                            }
                            break
                        }

                        case 'ADMIN_FORCE_CLOSE_ROOM':
                        case 'KICKED':
                        case 'KICK':
                        case 'BANNED':
                        case 'BAN_FROM_ROOM': {
                            intentionallyClosedRef.current = true
                            clearRetryTimer()
                            const fallback =
                                t === 'ADMIN_FORCE_CLOSE_ROOM'
                                    ? 'Phòng đã bị đóng bởi quản trị viên.'
                                    : t === 'BANNED' || t === 'BAN_FROM_ROOM'
                                    ? 'Bạn đã bị cấm khỏi phòng này.'
                                    : 'Bạn đã bị mời ra khỏi phòng.'
                            const reason = String(dataObj.reason || fallback)
                            setTerminalReason(reason)
                            setErrorMessage(reason)
                            setStatus('closed')
                            try {
                                ws.close(1000, t)
                            } catch {
                                // ignore
                            }
                            break
                        }

                        case 'ERROR': {
                            if (dataObj.message) {
                                setErrorMessage(String(dataObj.message))
                            }
                            break
                        }

                        default:
                            break
                    }

                    notifyListeners(dataObj)
                }

                ws.onerror = () => {
                    if (!intentionallyClosedRef.current) {
                        setStatus('error')
                    }
                }

                ws.onclose = (closeEv) => {
                    if (wsRef.current === ws) {
                        wsRef.current = null
                    }
                    if (cancelled || intentionallyClosedRef.current) {
                        setStatus('closed')
                        return
                    }

                    // Fatal server close codes -> do not auto-reconnect
                    if (closeEv.code === 4001) {
                        intentionallyClosedRef.current = true
                        setTerminalReason('Phiên đăng nhập không hợp lệ hoặc đã hết hạn.')
                        setStatus('closed')
                        return
                    }
                    if (closeEv.code === 4003) {
                        intentionallyClosedRef.current = true
                        setTerminalReason('Bạn không có quyền truy cập phòng này hoặc đã bị cấm.')
                        setStatus('closed')
                        return
                    }
                    if (closeEv.code === 4004) {
                        intentionallyClosedRef.current = true
                        setTerminalReason('Phòng xem chung không tồn tại hoặc đã đóng.')
                        setStatus('closed')
                        return
                    }
                    if (closeEv.code === 4008) {
                        intentionallyClosedRef.current = true
                        setTerminalReason('Phòng đã đạt số lượng thành viên tối đa.')
                        setStatus('closed')
                        return
                    }
                    if (closeEv.code === 4009) {
                        intentionallyClosedRef.current = true
                        const reason = closeEv.reason || 'Phòng xem chung đã bị đóng.'
                        setClosedReason(reason)
                        setTerminalReason(reason)
                        setStatus('closed')
                        return
                    }
                    if (closeEv.code === 4010) {
                        intentionallyClosedRef.current = true
                        setTerminalReason('Phòng đã bị đóng bởi quản trị viên.')
                        setStatus('closed')
                        return
                    }

                    setStatus('closed')
                    const attempt = retryAttemptRef.current
                    const delay = Math.min(MAX_BACKOFF_MS, BASE_BACKOFF_MS * Math.pow(2, attempt))
                    retryAttemptRef.current = attempt + 1
                    retryTimerRef.current = setTimeout(() => {
                        if (!cancelled && !intentionallyClosedRef.current) {
                            openSocket()
                        }
                    }, delay)
                }
            } catch (err: any) {
                if (cancelled || intentionallyClosedRef.current) return
                setStatus('error')
                setErrorMessage(err?.message || 'Mất kết nối tới phòng xem chung.')
                const attempt = retryAttemptRef.current
                const delay = Math.min(MAX_BACKOFF_MS, BASE_BACKOFF_MS * Math.pow(2, attempt))
                retryAttemptRef.current = attempt + 1
                retryTimerRef.current = setTimeout(() => {
                    if (!cancelled && !intentionallyClosedRef.current) {
                        openSocket()
                    }
                }, delay)
            }
        }

        openSocket()

        return () => {
            cancelled = true
            intentionallyClosedRef.current = true
            clearRetryTimer()
            const ws = wsRef.current
            wsRef.current = null
            if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
                try {
                    ws.close(1000, 'unmount')
                } catch {
                    // ignore
                }
            }
        }
    }, [roomCode, token, roomAccessToken, enabled, connectNonce, clearRetryTimer, notifyListeners])

    return {
        status,
        errorMessage,
        terminalReason,
        closedReason,
        roomState,
        members,
        messages,
        voicePeers,
        config,
        iceServers,
        lastSyncEvent,
        send,
        subscribe,
        disconnect,
        reconnect,
        clearLocalError,
    }
}
