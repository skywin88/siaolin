import React, { useState } from 'react'
import { Check, Copy, Link2, Send, UserPlus, X } from 'lucide-react'
import { baseUrl } from 'utils'

export interface InviteDialogProps {
    open: boolean
    roomCode: string
    token?: string
    onClose: () => void
}

const InviteDialog: React.FC<InviteDialogProps> = ({ open, roomCode, token, onClose }) => {
    const [targetInput, setTargetInput] = useState('')
    const [message, setMessage] = useState('')
    const [submitting, setSubmitting] = useState(false)
    const [feedback, setFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(
        null
    )
    const [copiedType, setCopiedType] = useState<'code' | 'link' | null>(null)

    if (!open) return null

    const shareUrl =
        typeof window !== 'undefined'
            ? `${window.location.origin}/watch-together/${roomCode}`
            : `/watch-together/${roomCode}`

    const handleCopy = (val: string, kind: 'code' | 'link') => {
        if (typeof navigator !== 'undefined' && navigator.clipboard) {
            navigator.clipboard.writeText(val).catch(() => {})
        }
        setCopiedType(kind)
        setTimeout(() => setCopiedType(null), 1800)
    }

    const handleInviteSubmit = async (e: React.FormEvent) => {
        e.preventDefault()
        const raw = targetInput.trim()
        if (!raw || !token) return

        setSubmitting(true)
        setFeedback(null)

        const body: Record<string, any> = {}
        if (/^\d+$/.test(raw)) {
            body.target_user_id = Number(raw)
        } else {
            body.username = raw
        }
        if (message.trim()) {
            body.message = message.trim()
        }

        try {
            const res = await fetch(
                `${baseUrl}/api/watch-together/rooms/${encodeURIComponent(roomCode)}/invite/`,
                {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        Authorization: `Bearer ${token}`,
                    },
                    body: JSON.stringify(body),
                }
            )
            const data = await res.json().catch(() => ({}))
            if (!res.ok) {
                setFeedback({
                    type: 'error',
                    text: data?.detail || 'Không thể gửi lời mời. Kiểm tra lại User ID / tên tài khoản.',
                })
            } else {
                setFeedback({
                    type: 'success',
                    text: `Đã gửi lời mời xem phim đến "${raw}"!`,
                })
                setTargetInput('')
                setMessage('')
            }
        } catch {
            setFeedback({
                type: 'error',
                text: 'Lỗi kết nối khi gửi lời mời.',
            })
        } finally {
            setSubmitting(false)
        }
    }

    return (
        <div
            className="fixed inset-0 z-[100] bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
            onClick={onClose}
        >
            <div
                className="w-full max-w-md rounded-2xl bg-[#121624] border border-white/15 shadow-2xl p-5 space-y-4"
                onClick={(e) => e.stopPropagation()}
            >
                <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                        <div className="w-8 h-8 rounded-xl bg-orange-500/20 border border-orange-500/30 flex items-center justify-center">
                            <UserPlus className="w-4 h-4 text-[#ff9a3c]" />
                        </div>
                        <div>
                            <h3 className="text-sm font-bold text-white">Mời bạn bè vào phòng</h3>
                            <p className="text-[11px] text-gray-400">
                                Chia sẻ mã phòng hoặc gửi lời mời trực tiếp bằng User ID
                            </p>
                        </div>
                    </div>
                    <button
                        type="button"
                        onClick={onClose}
                        className="p-1.5 rounded-lg text-gray-400 hover:text-white hover:bg-white/10 transition cursor-pointer"
                        aria-label="Đóng"
                    >
                        <X className="w-4 h-4" />
                    </button>
                </div>

                {/* Quick Copy Room Code & Link */}
                <div className="grid grid-cols-2 gap-2">
                    <button
                        type="button"
                        onClick={() => handleCopy(roomCode, 'code')}
                        className="flex items-center justify-between gap-2 rounded-xl bg-white/[0.05] hover:bg-white/[0.1] border border-white/10 px-3 py-2 text-xs text-white transition cursor-pointer"
                    >
                        <span className="font-mono font-bold tracking-wider">{roomCode}</span>
                        {copiedType === 'code' ? (
                            <Check className="w-3.5 h-3.5 text-emerald-400" />
                        ) : (
                            <Copy className="w-3.5 h-3.5 text-gray-400" />
                        )}
                    </button>

                    <button
                        type="button"
                        onClick={() => handleCopy(shareUrl, 'link')}
                        className="flex items-center justify-between gap-2 rounded-xl bg-white/[0.05] hover:bg-white/[0.1] border border-white/10 px-3 py-2 text-xs text-white transition cursor-pointer"
                    >
                        <span className="truncate">Chép link phòng</span>
                        {copiedType === 'link' ? (
                            <Check className="w-3.5 h-3.5 text-emerald-400" />
                        ) : (
                            <Link2 className="w-3.5 h-3.5 text-gray-400" />
                        )}
                    </button>
                </div>

                {/* Direct User ID Invite Form */}
                <form onSubmit={handleInviteSubmit} className="space-y-3">
                    <div>
                        <label className="block text-xs font-semibold text-gray-300 mb-1">
                            User ID hoặc Tên tài khoản
                        </label>
                        <input
                            type="text"
                            value={targetInput}
                            onChange={(e) => setTargetInput(e.target.value)}
                            placeholder="VD: 1024 hoặc username..."
                            className="w-full rounded-xl bg-white/[0.06] border border-white/10 px-3 py-2 text-xs text-white placeholder:text-gray-500 focus:outline-none focus:border-[#ff9a3c]/60"
                        />
                    </div>

                    <div>
                        <label className="block text-xs font-semibold text-gray-300 mb-1">
                            Lời nhắn (tùy chọn)
                        </label>
                        <input
                            type="text"
                            value={message}
                            onChange={(e) => setMessage(e.target.value)}
                            maxLength={200}
                            placeholder="Vào xem chung với mình nhé!"
                            className="w-full rounded-xl bg-white/[0.06] border border-white/10 px-3 py-2 text-xs text-white placeholder:text-gray-500 focus:outline-none focus:border-[#ff9a3c]/60"
                        />
                    </div>

                    {feedback && (
                        <div
                            className={`rounded-xl px-3 py-2 text-xs border ${
                                feedback.type === 'success'
                                    ? 'bg-emerald-500/15 border-emerald-500/30 text-emerald-300'
                                    : 'bg-red-500/15 border-red-500/30 text-red-300'
                            }`}
                        >
                            {feedback.text}
                        </div>
                    )}

                    <button
                        type="submit"
                        disabled={submitting || !targetInput.trim()}
                        className="w-full inline-flex items-center justify-center gap-2 py-2.5 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs hover:brightness-110 disabled:opacity-40 disabled:cursor-not-allowed transition cursor-pointer"
                    >
                        <Send className="w-3.5 h-3.5" />
                        {submitting ? 'Đang gửi lời mời...' : 'Gửi lời mời ngay'}
                    </button>
                </form>
            </div>
        </div>
    )
}

export default InviteDialog
