import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
    Check,
    ChevronDown,
    Copy,
    Crown,
    Lock,
    Maximize2,
    MessageCircle,
    Minimize2,
    Send,
    Shield,
    Smile,
    Trash2,
    UserMinus,
    Users,
} from 'lucide-react'
import { imageUrl } from 'utils'
import type { WatchChatMessage, WatchRoomMember } from 'hooks/useWatchRoomSocket'

export interface RoomChatPanelProps {
    messages: WatchChatMessage[]
    currentUserId: number | null
    hostId: number
    coHostIds: number[]
    slowModeSeconds: number
    roomCode?: string
    hasPassword?: boolean
    viewerCount?: number
    members?: WatchRoomMember[]
    disabled?: boolean
    isCollapsed?: boolean
    onToggleCollapse?: () => void
    onKickMember?: (userId: number, username: string) => void
    onSendChat: (text: string) => void
}

const MAX_DOM_MESSAGES = 50
const MAX_CHAT_LENGTH = 200
const QUICK_EMOJIS = ['😂', '❤️', '🔥', '👏', '😮', '😢', '🎉', '👍', '🍿', '🎬', '😍', '👀']

function formatTime(ts: number): string {
    try {
        const d = new Date(ts)
        return d.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' })
    } catch {
        return ''
    }
}

const RoomChatPanel: React.FC<RoomChatPanelProps> = ({
    messages,
    currentUserId,
    hostId,
    coHostIds,
    slowModeSeconds,
    roomCode = '',
    hasPassword = false,
    viewerCount = 1,
    members = [],
    disabled = false,
    isCollapsed = false,
    onToggleCollapse,
    onKickMember,
    onSendChat,
}) => {
    const [text, setText] = useState('')
    const [cooldownLeft, setCooldownLeft] = useState(0)
    const [showEmojiPicker, setShowEmojiPicker] = useState(false)
    const [showMembersModal, setShowMembersModal] = useState(false)
    const [copiedLink, setCopiedLink] = useState(false)
    const [hasNewMessagesBelow, setHasNewMessagesBelow] = useState(false)

    const listRef = useRef<HTMLDivElement | null>(null)
    const isAtBottomRef = useRef(true)

    // Enforce rolling 50 messages in DOM
    const visibleMessages = useMemo(() => {
        return messages.slice(-MAX_DOM_MESSAGES)
    }, [messages])

    const handleScroll = useCallback(() => {
        const el = listRef.current
        if (!el) return
        const distanceToBottom = el.scrollHeight - el.scrollTop - el.clientHeight
        const isNearBottom = distanceToBottom < 48
        isAtBottomRef.current = isNearBottom
        if (isNearBottom) {
            setHasNewMessagesBelow(false)
        }
    }, [])

    // Smart Auto-Scroll: only scroll if user was already at bottom
    useEffect(() => {
        const el = listRef.current
        if (!el) return

        if (isAtBottomRef.current) {
            el.scrollTop = el.scrollHeight
            setHasNewMessagesBelow(false)
        } else {
            setHasNewMessagesBelow(true)
        }
    }, [visibleMessages])

    // Cooldown countdown timer
    useEffect(() => {
        if (cooldownLeft <= 0) return
        const t = setTimeout(() => setCooldownLeft((c) => Math.max(0, c - 1)), 1000)
        return () => clearTimeout(t)
    }, [cooldownLeft])

    const scrollToBottom = () => {
        const el = listRef.current
        if (el) {
            el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
            isAtBottomRef.current = true
            setHasNewMessagesBelow(false)
        }
    }

    const handleCopyRoomLink = () => {
        if (typeof window !== 'undefined') {
            const inviteUrl = window.location.href
            navigator.clipboard.writeText(inviteUrl).then(() => {
                setCopiedLink(true)
                setTimeout(() => setCopiedLink(false), 2000)
            })
        }
    }

    const handleSubmit = (e?: React.FormEvent) => {
        if (e) e.preventDefault()
        // Clean: trim, collapse consecutive whitespace & newlines into 1 clean line
        const clean = text
            .replace(/[\r\n\t]+/g, ' ')
            .trim()
            .slice(0, MAX_CHAT_LENGTH)

        if (!clean || disabled || cooldownLeft > 0) return

        onSendChat(clean)
        setText('')
        setShowEmojiPicker(false)

        // 1.5s client rate limit / slowMode
        const cd = Math.max(1, slowModeSeconds || 0)
        setCooldownLeft(cd)

        // Ensure we scroll to bottom when we send
        isAtBottomRef.current = true
        setTimeout(scrollToBottom, 50)
    }

    const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault()
            handleSubmit()
        }
    }

    const addEmoji = (emoji: string) => {
        setText((prev) => (prev + emoji).slice(0, MAX_CHAT_LENGTH))
    }

    const isHost = currentUserId === hostId

    return (
        <div className="flex flex-col h-full min-h-[280px] md:min-h-[420px] max-h-[640px] rounded-2xl bg-[#0E1118] border border-white/[0.08] shadow-2xl overflow-hidden relative select-none">
            {/* Header: Room Code, Lock, Viewers, Copy Link, Admin Action */}
            <div className="px-3.5 py-2.5 border-b border-white/[0.08] bg-[#141822]/90 flex items-center justify-between gap-2 shrink-0">
                <div className="flex items-center gap-2 min-w-0">
                    <div className="flex items-center gap-1.5 font-mono text-xs font-bold text-white tracking-wider">
                        <span className="text-[#FF5500]">#</span>
                        <span>{roomCode || 'WATCH'}</span>
                        {hasPassword && (
                            <span title="Phòng có mật khẩu bảo vệ" className="text-amber-400">
                                <Lock className="w-3 h-3 inline" />
                            </span>
                        )}
                    </div>

                    <div className="flex items-center gap-1.5 pl-2 border-l border-white/10 text-[11px] text-gray-300">
                        <span className="relative flex h-2 w-2">
                            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
                            <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500" />
                        </span>
                        <span className="font-semibold">{viewerCount}</span>
                    </div>
                </div>

                <div className="flex items-center gap-1">
                    {/* Copy Link Button */}
                    <button
                        type="button"
                        onClick={handleCopyRoomLink}
                        title="Sao chép liên kết phòng"
                        className="p-1.5 rounded-lg bg-white/[0.04] hover:bg-white/[0.08] text-gray-300 hover:text-white transition active:scale-95"
                    >
                        {copiedLink ? (
                            <Check className="w-3.5 h-3.5 text-emerald-400" />
                        ) : (
                            <Copy className="w-3.5 h-3.5" />
                        )}
                    </button>

                    {/* Host Kick/Members Management Button */}
                    {isHost && members.length > 0 && (
                        <button
                            type="button"
                            onClick={() => setShowMembersModal((v) => !v)}
                            title="Quản lý thành viên phòng"
                            className="p-1.5 rounded-lg bg-white/[0.04] hover:bg-white/[0.08] text-gray-300 hover:text-white transition active:scale-95"
                        >
                            <Users className="w-3.5 h-3.5" />
                        </button>
                    )}

                    {/* Collapse Button (Desktop) */}
                    {onToggleCollapse && (
                        <button
                            type="button"
                            onClick={onToggleCollapse}
                            title={isCollapsed ? 'Mở rộng khung chat' : 'Thu gọn khung chat'}
                            className="p-1.5 rounded-lg bg-white/[0.04] hover:bg-white/[0.08] text-gray-300 hover:text-white transition active:scale-95 hidden lg:inline-flex"
                        >
                            {isCollapsed ? (
                                <Maximize2 className="w-3.5 h-3.5" />
                            ) : (
                                <Minimize2 className="w-3.5 h-3.5" />
                            )}
                        </button>
                    )}
                </div>
            </div>

            {/* Host Kick Drawer / Overlay */}
            {showMembersModal && isHost && (
                <div className="absolute inset-x-0 top-11 z-30 bg-[#12151E] border-b border-white/10 p-3 shadow-xl space-y-2 animate-fadeIn">
                    <div className="flex items-center justify-between text-xs font-bold text-gray-300">
                        <span>Thành viên trong phòng ({members.length})</span>
                        <button
                            type="button"
                            onClick={() => setShowMembersModal(false)}
                            className="text-gray-400 hover:text-white text-[11px]"
                        >
                            Đóng ✕
                        </button>
                    </div>
                    <div className="max-h-40 overflow-y-auto space-y-1.5">
                        {members.map((m) => {
                            const isMemberHost = m.user_id === hostId
                            return (
                                <div
                                    key={m.user_id}
                                    className="flex items-center justify-between p-1.5 rounded-lg bg-white/[0.03] text-xs text-gray-200"
                                >
                                    <div className="flex items-center gap-2 truncate">
                                        <div className="w-5 h-5 rounded-full bg-[#FF5500]/20 flex items-center justify-center text-[10px] text-[#FF5500] font-bold">
                                            {m.username.charAt(0).toUpperCase()}
                                        </div>
                                        <span className="truncate">{m.username}</span>
                                        {isMemberHost && (
                                            <span className="text-[9px] px-1 rounded bg-amber-500/20 text-amber-300 font-bold">
                                                Chủ
                                            </span>
                                        )}
                                    </div>
                                    {!isMemberHost && onKickMember && (
                                        <button
                                            type="button"
                                            onClick={() => onKickMember(m.user_id, m.username)}
                                            className="px-2 py-0.5 rounded bg-rose-500/15 hover:bg-rose-500/25 text-rose-400 text-[10px] font-semibold transition"
                                        >
                                            Mời ra
                                        </button>
                                    )}
                                </div>
                            )
                        })}
                    </div>
                </div>
            )}

            {/* Message Feed (Strictly rolling 50 items in DOM) */}
            <div
                ref={listRef}
                onScroll={handleScroll}
                className="flex-1 overflow-y-auto px-3.5 py-3 space-y-2.5 text-xs select-text"
            >
                {visibleMessages.length === 0 ? (
                    <div className="h-full flex flex-col items-center justify-center text-center py-10 text-gray-500 text-xs">
                        <MessageCircle className="w-7 h-7 mb-2 opacity-30 text-[#FF5500]" />
                        <p className="text-gray-400 font-medium">Chưa có tin nhắn nào</p>
                        <p className="text-[11px] text-gray-500 mt-0.5">
                            Gửi lời chào để bắt đầu xem chung!
                        </p>
                    </div>
                ) : (
                    visibleMessages.map((msg) => {
                        // System Message: Centered, small, delicate
                        if (msg.isSystem || msg.user_id === 0) {
                            return (
                                <div
                                    key={msg.id}
                                    className="my-1.5 flex items-center justify-center text-center"
                                >
                                    <span className="px-2.5 py-1 rounded-full bg-white/[0.04] border border-white/[0.06] text-[10.5px] text-gray-400 font-normal">
                                        {msg.text}
                                    </span>
                                </div>
                            )
                        }

                        const isMe = currentUserId === msg.user_id
                        const isMsgHost = msg.user_id === hostId
                        const isMsgCoHost = coHostIds.includes(msg.user_id)

                        return (
                            <div key={msg.id} className="flex items-start gap-2.5 group">
                                <div className="w-6 h-6 rounded-full overflow-hidden shrink-0 bg-white/10 mt-0.5">
                                    {msg.avatar ? (
                                        <img
                                            src={imageUrl(msg.avatar)}
                                            alt={msg.username}
                                            className="w-full h-full object-cover"
                                            onError={(e) => {
                                                e.currentTarget.style.display = 'none'
                                            }}
                                        />
                                    ) : (
                                        <div className="w-full h-full bg-gradient-to-br from-[#FF5500] to-[#FF7315] flex items-center justify-center text-[10px] font-bold text-white uppercase">
                                            {(msg.username || 'U').charAt(0)}
                                        </div>
                                    )}
                                </div>

                                <div className="min-w-0 flex-1">
                                    <div className="flex items-center gap-1.5 flex-wrap leading-tight">
                                        <span
                                            className={`font-semibold text-xs truncate ${
                                                isMe ? 'text-[#FF5500]' : 'text-gray-200'
                                            }`}
                                        >
                                            {msg.username}
                                        </span>

                                        {isMsgHost && (
                                            <span className="inline-flex items-center gap-0.5 px-1.5 py-0.2 rounded bg-[#FF5500]/15 text-[#FF5500] border border-[#FF5500]/30 text-[9px] font-extrabold uppercase tracking-tight">
                                                <Crown className="w-2.5 h-2.5" /> Chủ phòng
                                            </span>
                                        )}

                                        {!isMsgHost && isMsgCoHost && (
                                            <span className="inline-flex items-center gap-0.5 px-1.5 py-0.2 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30 text-[9px] font-extrabold uppercase tracking-tight">
                                                <Shield className="w-2.5 h-2.5" /> Phó phòng
                                            </span>
                                        )}

                                        <span className="text-[10px] text-gray-500 ml-auto font-mono">
                                            {formatTime(msg.timestamp)}
                                        </span>
                                    </div>

                                    {/* Text is rendered strictly as plain text (no dangerouslySetInnerHTML, zero XSS) */}
                                    <p className="text-xs text-gray-100 break-words leading-relaxed mt-1 select-text">
                                        {msg.text}
                                    </p>
                                </div>
                            </div>
                        )
                    })
                )}
            </div>

            {/* Smart Scroll Indicator (shown when user scrolled up and new message arrives) */}
            {hasNewMessagesBelow && (
                <button
                    type="button"
                    onClick={scrollToBottom}
                    className="absolute bottom-16 right-4 z-20 flex items-center gap-1 px-2.5 py-1 rounded-full bg-[#FF5500] hover:bg-[#FF6A1A] text-white text-xs font-semibold shadow-lg shadow-black/50 transition-transform active:scale-95 animate-bounce"
                >
                    <ChevronDown className="w-3.5 h-3.5" />
                    <span>Tin nhắn mới</span>
                </button>
            )}

            {/* Native Lightweight Emoji Bar */}
            {showEmojiPicker && (
                <div className="px-3 py-1.5 bg-[#12151E] border-t border-white/[0.06] flex items-center gap-1.5 overflow-x-auto shrink-0 animate-fadeIn">
                    {QUICK_EMOJIS.map((emoji) => (
                        <button
                            key={emoji}
                            type="button"
                            onClick={() => addEmoji(emoji)}
                            className="p-1 rounded hover:bg-white/10 text-base active:scale-125 transition-transform"
                        >
                            {emoji}
                        </button>
                    ))}
                </div>
            )}

            {/* Composer Bar */}
            <form
                onSubmit={handleSubmit}
                className="p-2.5 border-t border-white/[0.08] bg-[#0A0C11] flex flex-col gap-1.5 shrink-0"
            >
                <div className="flex items-center gap-1.5">
                    {/* Emoji Bar Toggle */}
                    <button
                        type="button"
                        onClick={() => setShowEmojiPicker((v) => !v)}
                        title="Biểu tượng cảm xúc"
                        className={`p-2 rounded-xl transition ${
                            showEmojiPicker
                                ? 'bg-[#FF5500]/20 text-[#FF5500]'
                                : 'bg-white/[0.04] text-gray-400 hover:text-white hover:bg-white/[0.08]'
                        }`}
                    >
                        <Smile className="w-4 h-4" />
                    </button>

                    <div className="flex-1 relative flex items-center">
                        <input
                            type="text"
                            value={text}
                            onChange={(e) => setText(e.target.value.slice(0, MAX_CHAT_LENGTH))}
                            onKeyDown={handleKeyDown}
                            maxLength={MAX_CHAT_LENGTH}
                            disabled={disabled}
                            placeholder={
                                cooldownLeft > 0
                                    ? `Chờ ${cooldownLeft}s để gửi tiếp...`
                                    : 'Nhập tin nhắn (tối đa 200 ký tự)...'
                            }
                            className="w-full bg-white/[0.05] border border-white/10 rounded-xl pl-3 pr-14 py-2 text-base md:text-xs text-white placeholder:text-gray-500 focus:outline-none focus:border-[#FF5500]/70 disabled:opacity-50 transition"
                        />

                        {/* Subtle Character Counter */}
                        <span
                            className={`absolute right-2.5 text-[10px] font-mono pointer-events-none select-none ${
                                text.length >= 195
                                    ? 'text-rose-400 font-bold'
                                    : text.length >= 180
                                    ? 'text-amber-400'
                                    : 'text-gray-500'
                            }`}
                        >
                            {text.length}/{MAX_CHAT_LENGTH}
                        </span>
                    </div>

                    <button
                        type="submit"
                        disabled={disabled || !text.trim() || cooldownLeft > 0}
                        className="p-2 rounded-xl bg-gradient-to-r from-[#FF5500] to-[#FF7315] text-white hover:brightness-110 disabled:opacity-30 disabled:cursor-not-allowed transition active:scale-95 shrink-0"
                        aria-label="Gửi tin nhắn"
                    >
                        <Send className="w-4 h-4" />
                    </button>
                </div>
            </form>
        </div>
    )
}

export default RoomChatPanel
