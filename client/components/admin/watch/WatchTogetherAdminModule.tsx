import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
    FaBan,
    FaBell,
    FaEye,
    FaGavel,
    FaSave,
    FaSearch,
    FaSyncAlt,
    FaTimes,
    FaTrash,
    FaUsers,
    FaVideo,
} from 'react-icons/fa'
import api, { extractApiError, formatDateTimeVN } from 'utils/api'
import {
    AdmBadge,
    AdmButton,
    AdmCard,
    AdmField,
    AdmPageHeader,
    AdmStatCard,
    AdmTable,
    AdmTableColumn,
    AdmToggle,
} from 'components/admin/ui'

export type WatchTogetherAdminSection = 'rooms' | 'moderation' | 'settings'

export interface WatchTogetherAdminModuleProps {
    section: WatchTogetherAdminSection
}

interface AdminRoomMember {
    user_id: number
    username: string
    avatar?: string
    joined_at?: number
    voice_active?: boolean
    is_muted?: boolean
}

interface AdminActiveRoom {
    code: string
    host_id: number
    host_username: string
    movie_id?: string
    movie_slug?: string
    movie_title?: string
    episode_id?: string
    episode_name?: string
    privacy: 'public' | 'private' | 'whitelist'
    is_playing?: boolean
    video_time?: number
    member_count: number
    voice_count: number
    chat_count?: number
    stroke_count?: number
    members?: AdminRoomMember[]
    created_at?: number
}

interface SpyChatMessage {
    id: string
    user_id: number
    username: string
    text: string
    timestamp: number
    isSystem?: boolean
}

type ModerationActionType = 'MUTE_CHAT' | 'BAN_ROOM'

interface ModerationRecord {
    id: number
    user_id: number
    action_type: ModerationActionType
    reason: string
    expires_at: string | null
    created_by_admin_id: number | null
    is_active: boolean
    is_currently_active: boolean
    created_at: string
}

interface WatchTogetherSettingsData {
    is_enabled: boolean
    enable_fun_interactions: boolean
    max_rooms_per_user: number
    max_users_per_room: number
    default_slow_mode_seconds: number
    banned_keywords: string
    updated_at?: string | null
}

const INPUT_CLASS =
    'w-full rounded border border-[var(--adm-border)] bg-[var(--adm-surface)] px-3 py-1.5 text-xs text-[var(--adm-text)] placeholder:text-[var(--adm-text-muted)] focus:outline-none focus:border-[var(--adm-accent)]'

const PRIVACY_META: Record<string, { label: string; tone: 'success' | 'warning' | 'accent' | 'default' }> = {
    public: { label: 'Công khai', tone: 'success' },
    private: { label: 'Riêng tư', tone: 'default' },
    whitelist: { label: 'Danh sách', tone: 'warning' },
}

const ACTION_META: Record<ModerationActionType, { label: string; tone: 'warning' | 'accent' | 'danger' }> = {
    MUTE_CHAT: { label: 'Cấm Chat', tone: 'warning' },
    BAN_ROOM: { label: 'Cấm vào phòng', tone: 'danger' },
}

function buildSpyWebSocketUrl(roomCode: string, ticket: string): string {
    const customBase = (process.env.NEXT_PUBLIC_WT_WS_URL || '').trim().replace(/\/+$/, '')
    const path = `/ws/watch-together/${encodeURIComponent(roomCode)}/?ticket=${encodeURIComponent(
        ticket
    )}&mode=admin_spy`
    if (customBase) {
        return `${customBase}${path}`
    }
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    return `${proto}//${window.location.host}${path}`
}

const StatusBanner: React.FC<{
    feedback: { type: 'success' | 'error'; text: string } | null
    onDismiss: () => void
}> = ({ feedback, onDismiss }) => {
    if (!feedback) return null
    const isError = feedback.type === 'error'
    return (
        <div
            className={`rounded border px-3.5 py-2.5 text-xs flex items-center justify-between gap-3 ${
                isError
                    ? 'bg-[var(--adm-danger-soft)] border-[var(--adm-danger)] text-[var(--adm-danger)]'
                    : 'bg-[var(--adm-success-soft)] border-[var(--adm-success)] text-[var(--adm-success)]'
            }`}
        >
            <span className="font-medium">{feedback.text}</span>
            <button
                type="button"
                onClick={onDismiss}
                className="p-1 cursor-pointer hover:opacity-80"
                aria-label="Đóng thông báo"
            >
                <FaTimes size={11} />
            </button>
        </div>
    )
}

/* ============================================================================
   1. ACTIVE ROOMS & LIVE SPY SECTION
   ============================================================================ */
const ActiveRoomsSection: React.FC = () => {
    const [rooms, setRooms] = useState<AdminActiveRoom[]>([])
    const [loading, setLoading] = useState(false)
    const [searchQuery, setSearchQuery] = useState('')
    const [lastUpdated, setLastUpdated] = useState<number | null>(null)
    const [feedback, setFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(null)

    // Inline quick announce modal/bar for table row
    const [announceTargetCode, setAnnounceTargetCode] = useState<string | null>(null)
    const [announceText, setAnnounceText] = useState('')
    const [submittingAction, setSubmittingAction] = useState(false)

    // Live Spy Drawer state
    const [spyRoomCode, setSpyRoomCode] = useState<string | null>(null)
    const [spyRoomMeta, setSpyRoomMeta] = useState<AdminActiveRoom | null>(null)
    const [spyStatus, setSpyStatus] = useState<'idle' | 'connecting' | 'connected' | 'closed' | 'error'>('idle')
    const [spyError, setSpyError] = useState<string | null>(null)
    const [spyMembers, setSpyMembers] = useState<AdminRoomMember[]>([])
    const [spyMessages, setSpyMessages] = useState<SpyChatMessage[]>([])
    const [spyNoticeInput, setSpyNoticeInput] = useState('')
    const spyWsRef = useRef<WebSocket | null>(null)

    const fetchActiveRooms = useCallback(async (silent = false) => {
        if (!silent) setLoading(true)
        try {
            const res = await api.get('/api/admin/watch-together/rooms/active/')
            const list: AdminActiveRoom[] = Array.isArray(res.data?.results) ? res.data.results : []
            setRooms(list)
            setLastUpdated(Date.now())
        } catch (err: any) {
            if (!silent) {
                setFeedback({ type: 'error', text: extractApiError(err) })
            }
        } finally {
            if (!silent) setLoading(false)
        }
    }, [])

    useEffect(() => {
        fetchActiveRooms(false)
        const timer = window.setInterval(() => {
            if (!document.hidden) {
                fetchActiveRooms(true)
            }
        }, 10_000)
        return () => window.clearInterval(timer)
    }, [fetchActiveRooms])

    // Close WebSocket cleanly
    const closeSpySocket = useCallback(() => {
        if (spyWsRef.current) {
            try {
                spyWsRef.current.onopen = null
                spyWsRef.current.onmessage = null
                spyWsRef.current.onerror = null
                spyWsRef.current.onclose = null
                spyWsRef.current.close()
            } catch {
                // Ignore close error
            }
            spyWsRef.current = null
        }
    }, [])

    useEffect(() => {
        return () => closeSpySocket()
    }, [closeSpySocket])

    const openLiveSpy = async (room: AdminActiveRoom) => {
        closeSpySocket()
        setSpyRoomCode(room.code)
        setSpyRoomMeta(room)
        setSpyMembers(Array.isArray(room.members) ? room.members : [])
        setSpyMessages([])
        setSpyError(null)
        setSpyNoticeInput('')
        setSpyStatus('connecting')

        try {
            const ticketRes = await api.post('/api/watch-together/ws-ticket/', {})
            const ticket = ticketRes.data?.ticket
            if (!ticket) {
                throw new Error('Không lấy được vé WebSocket (ws-ticket).')
            }

            const wsUrl = buildSpyWebSocketUrl(room.code, ticket)
            const ws = new WebSocket(wsUrl)
            spyWsRef.current = ws

            ws.onopen = () => {
                setSpyStatus('connected')
            }

            ws.onerror = () => {
                setSpyStatus('error')
                setSpyError('Lỗi kết nối WebSocket Live Spy.')
            }

            ws.onclose = (ev) => {
                setSpyStatus('closed')
                if (ev.code === 4004 || ev.code === 4010) {
                    setSpyError('Phòng đã đóng hoặc đã bị giải tán.')
                } else if (ev.code === 4001 || ev.code === 4003) {
                    setSpyError('Không đủ quyền hoặc phiên đăng nhập đã hết hạn.')
                }
            }

            ws.onmessage = (event) => {
                let data: any
                try {
                    data = JSON.parse(event.data)
                } catch {
                    return
                }
                const evType = String(data?.type || '').toUpperCase()

                if (evType === 'ROOM_SNAPSHOT') {
                    if (data.room) {
                        setSpyRoomMeta((prev) => ({
                            ...(prev || room),
                            ...data.room,
                        }))
                    }
                    if (Array.isArray(data.members)) {
                        setSpyMembers(data.members)
                    }
                    if (Array.isArray(data.recent_chat)) {
                        setSpyMessages(
                            data.recent_chat.map((m: any) => ({
                                id: String(m.id),
                                user_id: Number(m.user_id),
                                username: String(m.username || `#${m.user_id}`),
                                text: String(m.text || ''),
                                timestamp: Number(m.timestamp || Date.now()),
                            }))
                        )
                    }
                    return
                }

                if (evType === 'CHAT_MESSAGE' && data.message) {
                    const m = data.message
                    const nextMsg: SpyChatMessage = {
                        id: String(m.id),
                        user_id: Number(m.user_id),
                        username: String(m.username || `#${m.user_id}`),
                        text: String(m.text || ''),
                        timestamp: Number(m.timestamp || Date.now()),
                    }
                    setSpyMessages((prev) =>
                        prev.some((x) => x.id === nextMsg.id) ? prev : [...prev.slice(-149), nextMsg]
                    )
                    return
                }

                if (evType === 'ADMIN_DELETE_MESSAGE' && data.message_id) {
                    setSpyMessages((prev) => prev.filter((m) => m.id !== String(data.message_id)))
                    return
                }

                if (evType === 'CHAT_PURGE_USER' && data.user_id !== undefined) {
                    const targetUid = Number(data.user_id)
                    setSpyMessages((prev) => prev.filter((m) => m.isSystem || m.user_id !== targetUid))
                    return
                }

                if (evType === 'MEMBER_JOIN' && data.member) {
                    const joined: AdminRoomMember = data.member
                    setSpyMembers((prev) => {
                        const filtered = prev.filter((m) => Number(m.user_id) !== Number(joined.user_id))
                        return [...filtered, joined]
                    })
                    return
                }

                if (evType === 'MEMBER_LEAVE' && data.user_id !== undefined) {
                    const leftId = Number(data.user_id)
                    setSpyMembers((prev) => prev.filter((m) => Number(m.user_id) !== leftId))
                    return
                }

                if (evType === 'ADMIN_SYSTEM_NOTICE' && data.message) {
                    setSpyMessages((prev) => [
                        ...prev.slice(-149),
                        {
                            id: `sys-${Date.now()}-${Math.random()}`,
                            user_id: 0,
                            username: 'HỆ THỐNG',
                            text: String(data.message),
                            timestamp: Number(data.timestamp || Date.now()),
                            isSystem: true,
                        },
                    ])
                    return
                }

                if (evType === 'ADMIN_FORCE_CLOSE_ROOM') {
                    setSpyStatus('closed')
                    setSpyError(data.reason || 'Phòng đã bị giải tán.')
                    return
                }

                if (evType === 'ROOM_UPDATED' && data.room) {
                    setSpyRoomMeta((prev) => (prev ? { ...prev, ...data.room } : prev))
                    return
                }

                if (evType === 'CHANGE_MOVIE' || evType === 'CHANGE_EPISODE') {
                    setSpyRoomMeta((prev) =>
                        prev
                            ? {
                                  ...prev,
                                  movie_title: data.movie_title ?? prev.movie_title,
                                  episode_name: data.episode_name ?? prev.episode_name,
                              }
                            : prev
                    )
                }
            }
        } catch (err: any) {
            setSpyStatus('error')
            setSpyError(extractApiError(err))
        }
    }

    const handleCloseSpyDrawer = () => {
        closeSpySocket()
        setSpyRoomCode(null)
        setSpyRoomMeta(null)
        setSpyStatus('idle')
        setSpyError(null)
    }

    const handleSendAnnounce = async (roomCode: string, text: string) => {
        const trimmed = text.trim()
        if (!trimmed) {
            setFeedback({ type: 'error', text: 'Nội dung cảnh báo không được trống.' })
            return
        }
        setSubmittingAction(true)
        try {
            const res = await api.post(
                `/api/admin/watch-together/rooms/${encodeURIComponent(roomCode)}/announce/`,
                { message: trimmed }
            )
            setFeedback({ type: 'success', text: res.data?.detail || `Đã gửi thông báo đến phòng ${roomCode}.` })
            setAnnounceText('')
            setAnnounceTargetCode(null)
            setSpyNoticeInput('')
        } catch (err: any) {
            setFeedback({ type: 'error', text: extractApiError(err) })
        } finally {
            setSubmittingAction(false)
        }
    }

    const handleCloseRoom = async (roomCode: string) => {
        if (!window.confirm(`Xác nhận GIẢI TÁN phòng ${roomCode}? Toàn bộ người xem sẽ bị ngắt kết nối ngay lập tức.`)) {
            return
        }
        setSubmittingAction(true)
        try {
            const res = await api.post(
                `/api/admin/watch-together/rooms/${encodeURIComponent(roomCode)}/close/`,
                { reason: 'Phòng đã bị giải tán bởi quản trị viên.' }
            )
            setFeedback({ type: 'success', text: res.data?.detail || `Đã giải tán phòng ${roomCode}.` })
            if (spyRoomCode === roomCode) {
                handleCloseSpyDrawer()
            }
            fetchActiveRooms(true)
        } catch (err: any) {
            setFeedback({ type: 'error', text: extractApiError(err) })
        } finally {
            setSubmittingAction(false)
        }
    }

    const handleDeleteSpyMessage = async (roomCode: string, msgId: string) => {
        try {
            await api.delete(
                `/api/admin/watch-together/rooms/${encodeURIComponent(roomCode)}/messages/${encodeURIComponent(msgId)}/`
            )
            setSpyMessages((prev) => prev.filter((m) => m.id !== msgId))
            setFeedback({ type: 'success', text: 'Đã xóa tin nhắn.' })
        } catch (err: any) {
            setFeedback({ type: 'error', text: extractApiError(err) })
        }
    }

    const handleQuickModerateUser = async (
        targetUserId: number,
        username: string,
        actionType: ModerationActionType
    ) => {
        const actionLabel = ACTION_META[actionType].label
        const reason = `${actionLabel} từ Live Spy (phòng ${spyRoomCode || ''})`
        try {
            await api.post('/api/admin/watch-together/moderations/', {
                user_id: targetUserId,
                action_type: actionType,
                reason,
                expires_at: null,
            })
            setFeedback({
                type: 'success',
                text: `Đã áp dụng "${actionLabel}" cho #${targetUserId} (${username}).`,
            })
        } catch (err: any) {
            setFeedback({ type: 'error', text: extractApiError(err) })
        }
    }

    const stats = useMemo(() => {
        let totalViewers = 0
        rooms.forEach((r) => {
            totalViewers += Number(r.member_count || 0)
        })
        return {
            totalRooms: rooms.length,
            totalViewers,
        }
    }, [rooms])

    const filteredRooms = useMemo(() => {
        const q = searchQuery.trim().toLowerCase()
        if (!q) return rooms
        return rooms.filter((r) => {
            if (r.code.toLowerCase().includes(q)) return true
            if ((r.movie_title || '').toLowerCase().includes(q)) return true
            if ((r.host_username || '').toLowerCase().includes(q)) return true
            if (String(r.host_id).includes(q)) return true
            if (
                Array.isArray(r.members) &&
                r.members.some(
                    (m) =>
                        String(m.user_id).includes(q) ||
                        (m.username || '').toLowerCase().includes(q)
                )
            ) {
                return true
            }
            return false
        })
    }, [rooms, searchQuery])

    const columns: AdmTableColumn<AdminActiveRoom>[] = [
        {
            key: 'code',
            label: 'Mã phòng',
            render: (row) => (
                <div className="space-y-1">
                    <div className="font-mono font-bold text-[var(--adm-accent)]">{row.code}</div>
                    <AdmBadge tone={row.is_playing ? 'success' : 'default'}>
                        {row.is_playing ? 'Đang phát' : 'Tạm dừng'}
                    </AdmBadge>
                </div>
            ),
        },
        {
            key: 'host',
            label: 'Chủ phòng',
            render: (row) => (
                <div>
                    <div className="font-semibold text-[var(--adm-text)]">
                        {row.host_username || 'Chưa rõ'}
                    </div>
                    <div className="text-[11px] font-mono text-[var(--adm-text-muted)]">
                        #{row.host_id}
                    </div>
                </div>
            ),
        },
        {
            key: 'movie',
            label: 'Phim & Tập đang xem',
            render: (row) => (
                <div className="max-w-[240px]">
                    <div className="font-medium text-[var(--adm-text)] truncate">
                        {row.movie_title || 'Chưa chọn phim'}
                    </div>
                    <div className="text-[11px] text-[var(--adm-text-muted)] truncate">
                        {row.episode_name || '—'}
                    </div>
                </div>
            ),
        },
        {
            key: 'counts',
            label: 'Người xem',
            align: 'center',
            render: (row) => (
                <div className="inline-flex items-center gap-1.5">
                    <AdmBadge tone="accent">{row.member_count || 0} xem</AdmBadge>
                </div>
            ),
        },
        {
            key: 'privacy',
            label: 'Chế độ phòng',
            align: 'center',
            render: (row) => {
                const meta = PRIVACY_META[row.privacy] || { label: row.privacy, tone: 'default' as const }
                return <AdmBadge tone={meta.tone}>{meta.label}</AdmBadge>
            },
        },
        {
            key: 'actions',
            label: 'Thao tác nhanh',
            align: 'right',
            render: (row) => (
                <div className="inline-flex items-center justify-end gap-1.5 flex-wrap">
                    <AdmButton
                        size="sm"
                        variant="primary"
                        icon={<FaEye size={11} />}
                        onClick={() => openLiveSpy(row)}
                    >
                        Live Spy
                    </AdmButton>
                    <AdmButton
                        size="sm"
                        variant="secondary"
                        icon={<FaBell size={11} />}
                        onClick={() => {
                            setAnnounceTargetCode(row.code)
                            setAnnounceText('')
                        }}
                    >
                        Cảnh báo
                    </AdmButton>
                    <AdmButton
                        size="sm"
                        variant="danger"
                        icon={<FaBan size={11} />}
                        disabled={submittingAction}
                        onClick={() => handleCloseRoom(row.code)}
                    >
                        Giải tán
                    </AdmButton>
                </div>
            ),
        },
    ]

    return (
        <div className="space-y-5">
            <AdmPageHeader
                title="Phòng Xem Cùng Nhau đang hoạt động"
                subtitle="Giám sát trực tiếp các phòng đang mở, theo dõi ẩn danh (Live Spy) và can thiệp tức thì."
                badge={<AdmBadge tone="accent">Tự làm mới mỗi 10s</AdmBadge>}
                actions={
                    <AdmButton
                        variant="secondary"
                        icon={<FaSyncAlt size={11} />}
                        loading={loading}
                        onClick={() => fetchActiveRooms(false)}
                    >
                        Làm mới
                    </AdmButton>
                }
            />

            <StatusBanner feedback={feedback} onDismiss={() => setFeedback(null)} />

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <AdmStatCard
                    label="Tổng phòng đang mở"
                    value={stats.totalRooms}
                    sub={lastUpdated ? `Cập nhật: ${formatDateTimeVN(lastUpdated)}` : 'Đang đồng bộ...'}
                    icon={<FaVideo />}
                    tone="accent"
                />
                <AdmStatCard
                    label="Tổng người xem chung"
                    value={stats.totalViewers}
                    sub="Tổng thành viên kết nối WebSocket"
                    icon={<FaUsers />}
                    tone="success"
                />
            </div>

            {announceTargetCode && (
                <AdmCard
                    title={`Gửi thông báo cảnh báo tới phòng ${announceTargetCode}`}
                    actions={
                        <AdmButton size="sm" variant="ghost" onClick={() => setAnnounceTargetCode(null)}>
                            Đóng
                        </AdmButton>
                    }
                >
                    <form
                        onSubmit={(e) => {
                            e.preventDefault()
                            handleSendAnnounce(announceTargetCode, announceText)
                        }}
                        className="flex flex-col sm:flex-row gap-2"
                    >
                        <input
                            type="text"
                            value={announceText}
                            onChange={(e) => setAnnounceText(e.target.value)}
                            placeholder="Nhập nội dung thông báo hệ thống / cảnh báo..."
                            className={INPUT_CLASS}
                            maxLength={500}
                        />
                        <AdmButton
                            type="submit"
                            variant="primary"
                            loading={submittingAction}
                            icon={<FaBell size={11} />}
                        >
                            Gửi ngay
                        </AdmButton>
                    </form>
                </AdmCard>
            )}

            <AdmCard
                title={`Danh sách phòng (${filteredRooms.length})`}
                subtitle="Lọc theo tên phim, mã phòng hoặc User ID của chủ phòng / thành viên."
                actions={
                    <div className="relative w-64 max-w-full">
                        <FaSearch
                            size={11}
                            className="absolute left-3 top-1/2 -translate-y-1/2 text-[var(--adm-text-muted)] pointer-events-none"
                        />
                        <input
                            type="text"
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            placeholder="Tìm phim, mã phòng, User ID..."
                            className={`${INPUT_CLASS} pl-8`}
                        />
                    </div>
                }
                padded={false}
            >
                <AdmTable
                    columns={columns}
                    data={filteredRooms}
                    rowKey={(row) => row.code}
                    emptyText={
                        loading
                            ? 'Đang tải danh sách phòng đang hoạt động...'
                            : 'Hiện không có phòng Xem Cùng Nhau nào đang mở.'
                    }
                    className="border-0 rounded-none"
                />
            </AdmCard>

            {/* Live Spy Drawer (No Animations, Light + Dark Compatible) */}
            {spyRoomCode && (
                <div
                    role="dialog"
                    aria-modal="true"
                    aria-label={`Live Spy phòng ${spyRoomCode}`}
                    className="fixed inset-0 z-50 flex justify-end bg-black/50"
                >
                    <div className="flex-1" onClick={handleCloseSpyDrawer} />
                    <aside className="w-full max-w-2xl h-full bg-[var(--adm-surface)] border-l border-[var(--adm-border)] flex flex-col overflow-hidden">
                        {/* Drawer Header */}
                        <div className="px-5 py-3.5 border-b border-[var(--adm-border)] bg-[var(--adm-surface-alt)] flex items-center justify-between gap-3 shrink-0">
                            <div className="min-w-0">
                                <div className="flex items-center gap-2 flex-wrap">
                                    <h2 className="adm-serif text-base font-bold text-[var(--adm-text)]">
                                        Live Spy — Phòng{' '}
                                        <span className="font-mono text-[var(--adm-accent)]">
                                            {spyRoomCode}
                                        </span>
                                    </h2>
                                    <AdmBadge
                                        tone={
                                            spyStatus === 'connected'
                                                ? 'success'
                                                : spyStatus === 'connecting'
                                                ? 'warning'
                                                : 'danger'
                                        }
                                    >
                                        {spyStatus === 'connected'
                                            ? 'Đang theo dõi ẩn danh'
                                            : spyStatus === 'connecting'
                                            ? 'Đang kết nối...'
                                            : spyStatus === 'closed'
                                            ? 'Đã ngắt kết nối'
                                            : 'Lỗi kết nối'}
                                    </AdmBadge>
                                </div>
                                <p className="text-[11px] text-[var(--adm-text-muted)] truncate mt-0.5">
                                    {spyRoomMeta?.movie_title || 'Chưa chọn phim'}
                                    {spyRoomMeta?.episode_name ? ` • ${spyRoomMeta.episode_name}` : ''}
                                </p>
                            </div>
                            <AdmButton
                                size="sm"
                                variant="secondary"
                                icon={<FaTimes size={11} />}
                                onClick={handleCloseSpyDrawer}
                            >
                                Đóng
                            </AdmButton>
                        </div>

                        {spyError && (
                            <div className="px-5 py-2 bg-[var(--adm-danger-soft)] border-b border-[var(--adm-danger)] text-xs text-[var(--adm-danger)] font-medium shrink-0">
                                {spyError}
                            </div>
                        )}

                        {/* Quick Actions inside Drawer */}
                        <div className="px-5 py-3 border-b border-[var(--adm-border)] space-y-2.5 shrink-0">
                            <form
                                onSubmit={(e) => {
                                    e.preventDefault()
                                    handleSendAnnounce(spyRoomCode, spyNoticeInput)
                                }}
                                className="flex items-center gap-2"
                            >
                                <input
                                    type="text"
                                    value={spyNoticeInput}
                                    onChange={(e) => setSpyNoticeInput(e.target.value)}
                                    placeholder="Gửi thông báo hệ thống vào phòng này..."
                                    className={INPUT_CLASS}
                                    maxLength={500}
                                />
                                <AdmButton
                                    type="submit"
                                    size="sm"
                                    variant="primary"
                                    icon={<FaBell size={11} />}
                                    loading={submittingAction}
                                >
                                    Gửi TB
                                </AdmButton>
                            </form>
                            <div className="flex items-center gap-2 flex-wrap">
                                <AdmButton
                                    size="sm"
                                    variant="danger"
                                    icon={<FaBan size={11} />}
                                    disabled={submittingAction}
                                    onClick={() => handleCloseRoom(spyRoomCode)}
                                >
                                    Giải tán phòng
                                </AdmButton>
                            </div>
                        </div>

                        {/* Drawer Body: Members + Live Chat */}
                        <div className="flex-1 overflow-y-auto p-5 space-y-4">
                            {/* Members */}
                            <div className="rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] p-3.5">
                                <div className="flex items-center justify-between mb-2.5">
                                    <span className="text-xs font-bold text-[var(--adm-text)]">
                                        Thành viên đang xem ({spyMembers.length})
                                    </span>
                                </div>
                                {spyMembers.length === 0 ? (
                                    <p className="text-[11px] text-[var(--adm-text-muted)] italic">
                                        Chưa có thành viên nào trong phòng.
                                    </p>
                                ) : (
                                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                                        {spyMembers.map((member) => (
                                            <div
                                                key={member.user_id}
                                                className="rounded border border-[var(--adm-border)] bg-[var(--adm-surface)] px-2.5 py-2 flex items-center justify-between gap-2"
                                            >
                                                <div className="min-w-0">
                                                    <div className="text-xs font-semibold text-[var(--adm-text)] truncate">
                                                        {member.username}
                                                    </div>
                                                    <div className="text-[10px] font-mono text-[var(--adm-text-muted)]">
                                                        #{member.user_id}
                                                    </div>
                                                </div>
                                                <div className="flex items-center gap-1 shrink-0">
                                                    <button
                                                        type="button"
                                                        onClick={() =>
                                                            handleQuickModerateUser(
                                                                member.user_id,
                                                                member.username,
                                                                'BAN_ROOM'
                                                            )
                                                        }
                                                        className="px-1.5 py-0.5 rounded border border-[var(--adm-danger)]/50 text-[10px] text-[var(--adm-danger)] hover:bg-[var(--adm-danger-soft)] cursor-pointer"
                                                        title="Cấm vào phòng"
                                                    >
                                                        Cấm phòng
                                                    </button>
                                                </div>
                                            </div>
                                        ))}
                                    </div>
                                )}
                            </div>

                            {/* Live Chat Stream */}
                            <div className="rounded border border-[var(--adm-border)] bg-[var(--adm-surface)]">
                                <div className="px-3.5 py-2.5 border-b border-[var(--adm-border)] bg-[var(--adm-table-head)] flex items-center justify-between">
                                    <span className="text-xs font-bold text-[var(--adm-text)]">
                                        Luồng tin nhắn trực tiếp ({spyMessages.length})
                                    </span>
                                    <span className="text-[11px] text-[var(--adm-text-muted)]">
                                        Thao tác 1 chạm trên từng tin nhắn
                                    </span>
                                </div>
                                <div className="divide-y divide-[var(--adm-border)] max-h-[380px] overflow-y-auto">
                                    {spyMessages.length === 0 ? (
                                        <div className="p-6 text-center text-xs text-[var(--adm-text-muted)] italic">
                                            Chưa có tin nhắn nào trong phòng.
                                        </div>
                                    ) : (
                                        spyMessages.map((msg) => (
                                            <div key={msg.id} className="p-3 space-y-1.5">
                                                <div className="flex items-center justify-between gap-2 text-[11px]">
                                                    <div className="flex items-center gap-1.5 min-w-0">
                                                        <span
                                                            className={`font-bold truncate ${
                                                                msg.isSystem
                                                                    ? 'text-[var(--adm-accent)]'
                                                                    : 'text-[var(--adm-text)]'
                                                            }`}
                                                        >
                                                            {msg.username}
                                                        </span>
                                                        {!msg.isSystem && (
                                                            <span className="font-mono text-[10px] text-[var(--adm-text-muted)]">
                                                                #{msg.user_id}
                                                            </span>
                                                        )}
                                                    </div>
                                                    <span className="text-[10px] text-[var(--adm-text-muted)] shrink-0">
                                                        {formatDateTimeVN(msg.timestamp)}
                                                    </span>
                                                </div>
                                                <p className="text-xs text-[var(--adm-text)] break-words leading-relaxed">
                                                    {msg.text}
                                                </p>
                                                {!msg.isSystem && (
                                                    <div className="flex items-center gap-1.5 flex-wrap pt-0.5">
                                                        <button
                                                            type="button"
                                                            onClick={() => handleDeleteSpyMessage(spyRoomCode, msg.id)}
                                                            className="px-2 py-0.5 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] text-[10px] font-semibold text-[var(--adm-text)] hover:bg-[var(--adm-hover)] cursor-pointer"
                                                        >
                                                            [Xóa tin]
                                                        </button>
                                                        <button
                                                            type="button"
                                                            onClick={() =>
                                                                handleQuickModerateUser(
                                                                    msg.user_id,
                                                                    msg.username,
                                                                    'MUTE_CHAT'
                                                                )
                                                            }
                                                            className="px-2 py-0.5 rounded border border-[var(--adm-warning)]/50 bg-[var(--adm-warning-soft)] text-[10px] font-semibold text-[var(--adm-warning)] cursor-pointer"
                                                        >
                                                            [Cấm Chat]
                                                        </button>
                                                        <button
                                                            type="button"
                                                            onClick={() =>
                                                                handleQuickModerateUser(
                                                                    msg.user_id,
                                                                    msg.username,
                                                                    'BAN_ROOM'
                                                                )
                                                            }
                                                            className="px-2 py-0.5 rounded border border-[var(--adm-danger)]/50 bg-[var(--adm-danger-soft)] text-[10px] font-semibold text-[var(--adm-danger)] cursor-pointer"
                                                        >
                                                            [Cấm vào phòng]
                                                        </button>
                                                    </div>
                                                )}
                                            </div>
                                        ))
                                    )}
                                </div>
                            </div>
                        </div>
                    </aside>
                </div>
            )}
        </div>
    )
}

/* ============================================================================
   2. MODERATION SECTION
   ============================================================================ */
const ModerationSection: React.FC = () => {
    const [records, setRecords] = useState<ModerationRecord[]>([])
    const [loading, setLoading] = useState(false)
    const [feedback, setFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(null)

    // Filter state
    const [filterUserId, setFilterUserId] = useState('')
    const [filterAction, setFilterAction] = useState<string>('')
    const [activeOnly, setActiveOnly] = useState(true)

    // Create moderation form state
    const [targetUserId, setTargetUserId] = useState('')
    const [actionType, setActionType] = useState<ModerationActionType>('MUTE_CHAT')
    const [durationPreset, setDurationPreset] = useState<string>('60') // 'permanent' | 'custom' | minutes
    const [customMinutes, setCustomMinutes] = useState('30')
    const [reason, setReason] = useState('')
    const [submitting, setSubmitting] = useState(false)

    const fetchModerations = useCallback(async () => {
        setLoading(true)
        try {
            const params = new URLSearchParams()
            if (filterUserId.trim()) params.set('user_id', filterUserId.trim())
            if (filterAction) params.set('action_type', filterAction)
            if (activeOnly) params.set('active_only', 'true')
            const qs = params.toString()
            const res = await api.get(`/api/admin/watch-together/moderations/${qs ? `?${qs}` : ''}`)
            setRecords(Array.isArray(res.data?.results) ? res.data.results : [])
        } catch (err: any) {
            setFeedback({ type: 'error', text: extractApiError(err) })
        } finally {
            setLoading(false)
        }
    }, [filterUserId, filterAction, activeOnly])

    useEffect(() => {
        fetchModerations()
    }, [fetchModerations])

    const handleCreateModeration = async (e: React.FormEvent) => {
        e.preventDefault()
        const uid = parseInt(targetUserId.trim(), 10)
        if (!Number.isFinite(uid) || uid <= 0) {
            setFeedback({ type: 'error', text: 'Vui lòng nhập User ID hợp lệ (số nguyên dương).' })
            return
        }

        let expiresAt: string | null = null
        if (durationPreset !== 'permanent') {
            const mins =
                durationPreset === 'custom'
                    ? parseInt(customMinutes.trim(), 10)
                    : parseInt(durationPreset, 10)
            if (!Number.isFinite(mins) || mins <= 0) {
                setFeedback({ type: 'error', text: 'Thời hạn (phút) phải là số nguyên dương.' })
                return
            }
            expiresAt = new Date(Date.now() + mins * 60_000).toISOString()
        }

        setSubmitting(true)
        setFeedback(null)
        try {
            await api.post('/api/admin/watch-together/moderations/', {
                user_id: uid,
                action_type: actionType,
                reason: reason.trim(),
                expires_at: expiresAt,
            })
            setFeedback({
                type: 'success',
                text: `Đã áp dụng "${ACTION_META[actionType].label}" cho User #${uid}.`,
            })
            setTargetUserId('')
            setReason('')
            fetchModerations()
        } catch (err: any) {
            setFeedback({ type: 'error', text: extractApiError(err) })
        } finally {
            setSubmitting(false)
        }
    }

    const handleRevoke = async (record: ModerationRecord) => {
        if (!window.confirm(`Gỡ phạt "${ACTION_META[record.action_type]?.label || record.action_type}" cho User #${record.user_id}?`)) {
            return
        }
        try {
            await api.delete(`/api/admin/watch-together/moderations/${record.id}/`)
            setFeedback({ type: 'success', text: `Đã gỡ phạt #${record.id} cho User #${record.user_id}.` })
            fetchModerations()
        } catch (err: any) {
            setFeedback({ type: 'error', text: extractApiError(err) })
        }
    }

    const columns: AdmTableColumn<ModerationRecord>[] = [
        {
            key: 'id',
            label: 'ID',
            render: (row) => <span className="font-mono text-[var(--adm-text-muted)]">#{row.id}</span>,
        },
        {
            key: 'user_id',
            label: 'User ID',
            render: (row) => <span className="font-mono font-bold text-[var(--adm-text)]">#{row.user_id}</span>,
        },
        {
            key: 'action_type',
            label: 'Loại phạt',
            render: (row) => {
                const meta = ACTION_META[row.action_type] || { label: row.action_type, tone: 'default' as const }
                return <AdmBadge tone={meta.tone}>{meta.label}</AdmBadge>
            },
        },
        {
            key: 'reason',
            label: 'Lý do',
            render: (row) => (
                <span className="text-[var(--adm-text)] max-w-[260px] block truncate">
                    {row.reason || '—'}
                </span>
            ),
        },
        {
            key: 'expires_at',
            label: 'Thời hạn',
            render: (row) =>
                row.expires_at ? (
                    <span className="text-[var(--adm-text)]">{formatDateTimeVN(row.expires_at)}</span>
                ) : (
                    <AdmBadge tone="danger">Vĩnh viễn</AdmBadge>
                ),
        },
        {
            key: 'status',
            label: 'Trạng thái',
            align: 'center',
            render: (row) =>
                row.is_currently_active ? (
                    <AdmBadge tone="danger">Đang hiệu lực</AdmBadge>
                ) : (
                    <AdmBadge tone="default">Đã gỡ / Hết hạn</AdmBadge>
                ),
        },
        {
            key: 'created_at',
            label: 'Ngày tạo',
            render: (row) => (
                <span className="text-[var(--adm-text-muted)]">{formatDateTimeVN(row.created_at)}</span>
            ),
        },
        {
            key: 'actions',
            label: 'Thao tác',
            align: 'right',
            render: (row) =>
                row.is_currently_active ? (
                    <AdmButton
                        size="sm"
                        variant="secondary"
                        icon={<FaTrash size={10} />}
                        onClick={() => handleRevoke(row)}
                    >
                        Gỡ phạt
                    </AdmButton>
                ) : (
                    <span className="text-[11px] text-[var(--adm-text-muted)]">—</span>
                ),
        },
    ]

    return (
        <div className="space-y-5">
            <AdmPageHeader
                title="Xử phạt & Kiểm duyệt Xem Cùng Nhau"
                subtitle="Quản lý danh sách cấm Chat và cấm tham gia phòng toàn hệ thống."
                badge={<AdmBadge tone="warning">Kiểm duyệt</AdmBadge>}
                actions={
                    <AdmButton
                        variant="secondary"
                        icon={<FaSyncAlt size={11} />}
                        loading={loading}
                        onClick={fetchModerations}
                    >
                        Làm mới
                    </AdmButton>
                }
            />

            <StatusBanner feedback={feedback} onDismiss={() => setFeedback(null)} />

            <AdmCard
                title="Thêm xử phạt nhanh"
                subtitle="Lệnh phạt được đồng bộ tức thì vào Redis và áp dụng ngay cho các phòng đang mở."
            >
                <form onSubmit={handleCreateModeration} className="grid grid-cols-1 md:grid-cols-12 gap-3.5 items-end">
                    <AdmField label="User ID" required className="md:col-span-2">
                        <input
                            type="number"
                            min={1}
                            value={targetUserId}
                            onChange={(e) => setTargetUserId(e.target.value)}
                            placeholder="VD: 1024"
                            className={INPUT_CLASS}
                            required
                        />
                    </AdmField>

                    <AdmField label="Loại xử phạt" required className="md:col-span-2">
                        <select
                            value={actionType}
                            onChange={(e) => setActionType(e.target.value as ModerationActionType)}
                            className={INPUT_CLASS}
                        >
                            <option value="MUTE_CHAT">Cấm Chat (MUTE_CHAT)</option>
                            <option value="BAN_ROOM">Cấm vào phòng (BAN_ROOM)</option>
                        </select>
                    </AdmField>

                    <AdmField label="Thời hạn" className="md:col-span-2">
                        <select
                            value={durationPreset}
                            onChange={(e) => setDurationPreset(e.target.value)}
                            className={INPUT_CLASS}
                        >
                            <option value="15">15 phút</option>
                            <option value="60">60 phút (1 giờ)</option>
                            <option value="1440">24 giờ (1 ngày)</option>
                            <option value="10080">7 ngày</option>
                            <option value="custom">Tùy chỉnh (phút)</option>
                            <option value="permanent">Vĩnh viễn</option>
                        </select>
                    </AdmField>

                    {durationPreset === 'custom' && (
                        <AdmField label="Số phút" className="md:col-span-1">
                            <input
                                type="number"
                                min={1}
                                value={customMinutes}
                                onChange={(e) => setCustomMinutes(e.target.value)}
                                className={INPUT_CLASS}
                            />
                        </AdmField>
                    )}

                    <AdmField
                        label="Lý do xử phạt"
                        className={durationPreset === 'custom' ? 'md:col-span-3' : 'md:col-span-4'}
                    >
                        <input
                            type="text"
                            value={reason}
                            onChange={(e) => setReason(e.target.value)}
                            placeholder="Spam chat, quấy rối phòng xem chung..."
                            maxLength={300}
                            className={INPUT_CLASS}
                        />
                    </AdmField>

                    <div className="md:col-span-2">
                        <AdmButton
                            type="submit"
                            variant="danger"
                            loading={submitting}
                            icon={<FaGavel size={11} />}
                            className="w-full"
                        >
                            Áp dụng phạt
                        </AdmButton>
                    </div>
                </form>
            </AdmCard>

            <AdmCard
                title={`Danh sách xử phạt (${records.length})`}
                actions={
                    <div className="flex items-center gap-2 flex-wrap">
                        <input
                            type="number"
                            min={1}
                            value={filterUserId}
                            onChange={(e) => setFilterUserId(e.target.value)}
                            placeholder="Lọc User ID..."
                            className={`${INPUT_CLASS} w-32`}
                        />
                        <select
                            value={filterAction}
                            onChange={(e) => setFilterAction(e.target.value)}
                            className={`${INPUT_CLASS} w-40`}
                        >
                            <option value="">Tất cả loại phạt</option>
                            <option value="MUTE_CHAT">Cấm Chat</option>
                            <option value="BAN_ROOM">Cấm vào phòng</option>
                        </select>
                        <label className="inline-flex items-center gap-1.5 text-xs text-[var(--adm-text)] cursor-pointer select-none">
                            <input
                                type="checkbox"
                                checked={activeOnly}
                                onChange={(e) => setActiveOnly(e.target.checked)}
                            />
                            <span>Chỉ hiện đang hiệu lực</span>
                        </label>
                    </div>
                }
                padded={false}
            >
                <AdmTable
                    columns={columns}
                    data={records}
                    rowKey={(row) => row.id}
                    emptyText={loading ? 'Đang tải danh sách xử phạt...' : 'Không có bản ghi xử phạt nào.'}
                    className="border-0 rounded-none"
                />
            </AdmCard>
        </div>
    )
}

/* ============================================================================
   3. SETTINGS SECTION
   ============================================================================ */
const DEFAULT_SETTINGS: WatchTogetherSettingsData = {
    is_enabled: true,
    enable_fun_interactions: true,
    max_rooms_per_user: 1,
    max_users_per_room: 30,
    default_slow_mode_seconds: 2,
    banned_keywords: '',
    updated_at: null,
}

const SettingsSection: React.FC = () => {
    const [form, setForm] = useState<WatchTogetherSettingsData>(DEFAULT_SETTINGS)
    const [loading, setLoading] = useState(true)
    const [saving, setSaving] = useState(false)
    const [feedback, setFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(null)

    const loadSettings = useCallback(async () => {
        setLoading(true)
        try {
            const res = await api.get('/api/admin/watch-together/settings/')
            if (res.data) {
                setForm({
                    is_enabled: Boolean(res.data.is_enabled),
                    enable_fun_interactions: Boolean(res.data.enable_fun_interactions),
                    max_rooms_per_user: Number(res.data.max_rooms_per_user ?? 1),
                    max_users_per_room: Number(res.data.max_users_per_room ?? 30),
                    default_slow_mode_seconds: Number(res.data.default_slow_mode_seconds ?? 2),
                    banned_keywords: String(res.data.banned_keywords ?? ''),
                    updated_at: res.data.updated_at || null,
                })
            }
        } catch (err: any) {
            setFeedback({ type: 'error', text: extractApiError(err) })
        } finally {
            setLoading(false)
        }
    }, [])

    useEffect(() => {
        loadSettings()
    }, [loadSettings])

    const handleSave = async (e: React.FormEvent) => {
        e.preventDefault()
        setSaving(true)
        setFeedback(null)
        try {
            const payload = {
                is_enabled: form.is_enabled,
                enable_fun_interactions: form.enable_fun_interactions,
                max_rooms_per_user: Math.max(1, Number(form.max_rooms_per_user) || 1),
                max_users_per_room: Math.max(2, Number(form.max_users_per_room) || 30),
                default_slow_mode_seconds: Math.max(0, Number(form.default_slow_mode_seconds) || 0),
                banned_keywords: form.banned_keywords,
            }
            const res = await api.patch('/api/admin/watch-together/settings/', payload)
            if (res.data) {
                setForm((prev) => ({ ...prev, ...res.data }))
            }
            setFeedback({
                type: 'success',
                text: 'Đã lưu cấu hình và áp dụng tức thì cho toàn hệ thống Xem Cùng Nhau!',
            })
        } catch (err: any) {
            setFeedback({ type: 'error', text: extractApiError(err) })
        } finally {
            setSaving(false)
        }
    }

    return (
        <div className="space-y-5">
            <AdmPageHeader
                title="Cấu hình tính năng Xem Cùng Nhau"
                subtitle="Bật/tắt toàn bộ tính năng, giới hạn sức chứa phòng, chống spam chat và lọc từ cấm."
                badge={
                    <AdmBadge tone={form.is_enabled ? 'success' : 'danger'}>
                        {form.is_enabled ? 'Đang bật' : 'Đang tắt'}
                    </AdmBadge>
                }
                actions={
                    <AdmButton
                        variant="secondary"
                        icon={<FaSyncAlt size={11} />}
                        loading={loading}
                        onClick={loadSettings}
                    >
                        Tải lại
                    </AdmButton>
                }
            />

            <StatusBanner feedback={feedback} onDismiss={() => setFeedback(null)} />

            <form onSubmit={handleSave} className="space-y-5">
                <AdmCard
                    title="Công tắc tính năng (Feature Flags)"
                    subtitle="Thay đổi có hiệu lực ngay lập tức sau khi lưu."
                >
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                        <AdmToggle
                            checked={form.is_enabled}
                            onChange={(v) => setForm((p) => ({ ...p, is_enabled: v }))}
                            label="Bật toàn bộ tính năng Xem Cùng Nhau"
                            description="Khi tắt, nút Xem Cùng Nhau trên Header sẽ tự động ẩn và người dùng không thể tạo/vào phòng."
                            disabled={loading}
                        />
                        <AdmToggle
                            checked={form.enable_fun_interactions}
                            onChange={(v) => setForm((p) => ({ ...p, enable_fun_interactions: v }))}
                            label="Bật Giải trí (Soundboard / Reaction / Danmaku)"
                            description="Cho phép thả biểu cảm, phát hiệu ứng âm thanh và chữ chạy ngang màn hình."
                            disabled={loading}
                        />
                    </div>
                </AdmCard>

                <AdmCard
                    title="Giới hạn phòng & Chống Spam"
                    subtitle="Kiểm soát tải máy chủ WebSocket và giới hạn phòng."
                >
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                        <AdmField
                            label="Giới hạn phòng / User"
                            hint="Số phòng tối đa mỗi tài khoản được làm chủ cùng lúc."
                        >
                            <input
                                type="number"
                                min={1}
                                max={20}
                                value={form.max_rooms_per_user}
                                onChange={(e) =>
                                    setForm((p) => ({
                                        ...p,
                                        max_rooms_per_user: parseInt(e.target.value, 10) || 1,
                                    }))
                                }
                                className={INPUT_CLASS}
                                disabled={loading}
                            />
                        </AdmField>

                        <AdmField
                            label="Giới hạn người / Phòng"
                            hint="Sức chứa thành viên tối đa trong 1 phòng."
                        >
                            <input
                                type="number"
                                min={2}
                                max={500}
                                value={form.max_users_per_room}
                                onChange={(e) =>
                                    setForm((p) => ({
                                        ...p,
                                        max_users_per_room: parseInt(e.target.value, 10) || 2,
                                    }))
                                }
                                className={INPUT_CLASS}
                                disabled={loading}
                            />
                        </AdmField>

                        <AdmField
                            label="Slow Mode mặc định (giây)"
                            hint="Khoảng chờ giữa 2 tin nhắn chat (0 = tắt)."
                        >
                            <input
                                type="number"
                                min={0}
                                max={120}
                                value={form.default_slow_mode_seconds}
                                onChange={(e) =>
                                    setForm((p) => ({
                                        ...p,
                                        default_slow_mode_seconds: Math.max(0, parseInt(e.target.value, 10) || 0),
                                    }))
                                }
                                className={INPUT_CLASS}
                                disabled={loading}
                            />
                        </AdmField>
                    </div>
                </AdmCard>

                <AdmCard
                    title="Bộ lọc từ cấm (Chat & Danmaku)"
                    subtitle="Các từ khóa vi phạm sẽ tự động bị che thành *** trước khi phát tới phòng."
                >
                    <AdmField
                        label="Danh sách từ cấm"
                        hint="Mỗi từ khóa một dòng hoặc ngăn cách bằng dấu phẩy (,)."
                    >
                        <textarea
                            rows={5}
                            value={form.banned_keywords}
                            onChange={(e) => setForm((p) => ({ ...p, banned_keywords: e.target.value }))}
                            placeholder="VD:&#10;từ_cấm_1&#10;từ_cấm_2"
                            className={INPUT_CLASS}
                            disabled={loading}
                        />
                    </AdmField>

                    <div className="mt-4 pt-3.5 border-t border-[var(--adm-border)] flex flex-wrap items-center justify-between gap-3">
                        <span className="text-[11px] text-[var(--adm-text-muted)]">
                            {form.updated_at
                                ? `Cập nhật gần nhất: ${formatDateTimeVN(form.updated_at)}`
                                : 'Chưa có lịch sử cập nhật'}
                        </span>
                        <AdmButton
                            type="submit"
                            variant="primary"
                            size="md"
                            loading={saving}
                            disabled={loading}
                            icon={<FaSave size={12} />}
                        >
                            Lưu &amp; Áp dụng tức thì
                        </AdmButton>
                    </div>
                </AdmCard>
            </form>
        </div>
    )
}

/* ============================================================================
   MAIN MODULE DISPATCHER
   ============================================================================ */
export const WatchTogetherAdminModule: React.FC<WatchTogetherAdminModuleProps> = ({ section }) => {
    if (section === 'moderation') {
        return <ModerationSection />
    }
    if (section === 'settings') {
        return <SettingsSection />
    }
    return <ActiveRoomsSection />
}

export default WatchTogetherAdminModule
