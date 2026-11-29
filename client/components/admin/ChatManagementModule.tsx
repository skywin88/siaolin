import React, { useState, useEffect, useRef } from 'react'
import api, { extractApiError } from 'utils/api'
import { formatDateTimeVN } from 'utils'
import {
  FaCommentDots,
  FaComments,
  FaUserShield,
  FaUser,
  FaSearch,
  FaPaperPlane,
  FaTrash,
  FaSyncAlt,
  FaExternalLinkAlt,
  FaFilm,
  FaCheckCircle,
  FaClock,
  FaShieldAlt,
  FaLock,
  FaFireAlt,
  FaKey,
  FaUserSecret,
  FaExclamationTriangle,
} from 'react-icons/fa'
import {
  encryptClientE2ee,
  decryptClientE2ee,
  isClientE2eeLocked,
  formatEphemeralTtlLabel,
} from 'utils/chatCrypto'

interface ChatSecurityConfig {
  e2ee_enabled: boolean
  ephemeral_ttl: number
  zero_audit_log: boolean
  incognito_mode: boolean
  allow_user_burn: boolean
  anti_copy_guard: boolean
}

interface SupportThread {
  user_id: number
  username: string
  name: string
  account_code: string
  tier: string
  unread_count: number
  last_message: string
  last_message_at: string | null
  is_last_reply_from_staff: boolean
  is_encrypted?: boolean
  ephemeral_ttl?: number
}

interface ChatMessageItem {
  _id: string
  channel: string
  sender: {
    id: number
    name: string
    username: string
    role: string
    tier: string
    avatar_url: string
    account_code: string
  }
  recipient?: any
  thread_user_id?: number
  is_staff_reply: boolean
  content: string
  is_encrypted?: boolean
  ephemeral_ttl?: number
  metadata?: {
    type?: string
    movie_id?: string
    movie_title?: string
    movie_slug?: string
    movie_poster?: string
    e2ee_client?: boolean
  }
  is_read: boolean
  createdAt: string
  timestamp: number
}

export const ChatManagementModule: React.FC = () => {
  const [activeTab, setActiveTab] = useState<'support' | 'community' | 'security'>('support')

  // Support state
  const [threads, setThreads] = useState<SupportThread[]>([])
  const [loadingThreads, setLoadingThreads] = useState(false)
  const [selectedUserId, setSelectedUserId] = useState<number | null>(null)
  const [threadMessages, setThreadMessages] = useState<ChatMessageItem[]>([])
  const [targetUser, setTargetUser] = useState<any>(null)
  const [replyContent, setReplyContent] = useState('')
  const [sendingReply, setSendingReply] = useState(false)
  const [supportSearch, setSupportSearch] = useState('')
  const [shreddingThread, setShreddingThread] = useState(false)
  const [purgingAll, setPurgingAll] = useState(false)
  const [e2eePassphrase, setE2eePassphrase] = useState('')
  const [decryptedMap, setDecryptedMap] = useState<
    Record<string, { locked: boolean; unlocked: boolean; text: string }>
  >({})

  useEffect(() => {
    let cancelled = false
    const jobs: Array<{ key: string; content: string }> = []
    threads.forEach((t) => {
      if (isClientE2eeLocked(t.last_message || '')) {
        jobs.push({ key: `thread:${t.user_id}`, content: t.last_message || '' })
      }
    })
    threadMessages.forEach((m) => {
      if (isClientE2eeLocked(m.content)) {
        jobs.push({ key: `msg:${m._id}`, content: m.content })
      }
    })
    if (jobs.length === 0) {
      setDecryptedMap({})
      return
    }
    Promise.all(
      jobs.map(async (job) => {
        const dec = await decryptClientE2ee(job.content, e2eePassphrase)
        return [job.key, dec] as const
      })
    ).then((entries) => {
      if (cancelled) return
      const next: Record<string, { locked: boolean; unlocked: boolean; text: string }> = {}
      entries.forEach(([k, dec]) => {
        next[k] = dec
      })
      setDecryptedMap(next)
    })
    return () => {
      cancelled = true
    }
  }, [threads, threadMessages, e2eePassphrase])

  const getDecrypted = (key: string, content: string) => {
    if (!isClientE2eeLocked(content)) {
      return { locked: false, unlocked: true, text: content }
    }
    return (
      decryptedMap[key] || {
        locked: true,
        unlocked: false,
        text: '🔒 [Đang giải mã nội dung E2EE...]',
      }
    )
  }

  // Security Config state
  const [securityConfig, setSecurityConfig] = useState<ChatSecurityConfig>({
    e2ee_enabled: true,
    ephemeral_ttl: 0,
    zero_audit_log: true,
    incognito_mode: false,
    allow_user_burn: true,
    anti_copy_guard: true,
  })
  const [savingSecurity, setSavingSecurity] = useState(false)
  const [securityToast, setSecurityToast] = useState('')

  // Community state
  const [communityMessages, setCommunityMessages] = useState<ChatMessageItem[]>([])
  const [loadingCommunity, setLoadingCommunity] = useState(false)
  const [communitySearch, setCommunitySearch] = useState('')

  const threadListRef = useRef<HTMLDivElement | null>(null)
  const messagesEndRef = useRef<HTMLDivElement | null>(null)
  const lastThreadMsgIdRef = useRef<string>('')
  const forceScrollThreadRef = useRef<boolean>(false)

  const isNearBottom = (el: HTMLDivElement | null) =>
    !el || el.scrollHeight - el.scrollTop - el.clientHeight < 96

  // Fetch security config
  const fetchSecurityConfig = async () => {
    try {
      const res = await api.get('/api/chat/security-config/')
      if (res.data) {
        setSecurityConfig((prev) => ({ ...prev, ...res.data }))
      }
    } catch (err) {
      console.error('Failed to load chat security config', err)
    }
  }

  // Save security config
  const handleSaveSecurityConfig = async (customCfg?: ChatSecurityConfig) => {
    const payload = customCfg || securityConfig
    setSavingSecurity(true)
    setSecurityToast('')
    try {
      const res = await api.post('/api/chat/security-config/', payload)
      if (res.data?.config) {
        setSecurityConfig(res.data.config)
      }
      fetchThreads()
      if (selectedUserId) {
        fetchThreadDetail(selectedUserId)
      }
      setSecurityToast(res.data?.detail || 'Đã lưu cấu hình Bảo Mật Chat Zero-Trace!')
      setTimeout(() => setSecurityToast(''), 4000)
    } catch (err: any) {
      alert('Không thể lưu cấu hình bảo mật: ' + extractApiError(err))
    } finally {
      setSavingSecurity(false)
    }
  }

  // Fetch support threads
  const fetchThreads = async () => {
    setLoadingThreads(true)
    try {
      const res = await api.get('/api/chat/admin/threads/')
      const data = Array.isArray(res.data) ? res.data : []
      setThreads(data)
      if (data.length > 0 && !selectedUserId) {
        setSelectedUserId(data[0].user_id)
      }
    } catch (err) {
      console.error('Failed to load chat threads', err)
    } finally {
      setLoadingThreads(false)
    }
  }

  // Fetch single thread messages
  const fetchThreadDetail = async (userId: number) => {
    try {
      const res = await api.get(`/api/chat/admin/threads/${userId}/`)
      setThreadMessages(res.data?.results || [])
      setTargetUser(res.data?.target_user || null)
      const sec = res.data?.security_config || res.data?.security
      if (sec) {
        setSecurityConfig((prev) => ({ ...prev, ...sec }))
      }
    } catch (err) {
      console.error('Failed to load thread detail', err)
    }
  }

  // Fetch community messages
  const fetchCommunityMessages = async () => {
    setLoadingCommunity(true)
    try {
      const res = await api.get('/api/chat/community/')
      setCommunityMessages(res.data?.results || [])
    } catch (err) {
      console.error('Failed to load community chat', err)
    } finally {
      setLoadingCommunity(false)
    }
  }

  useEffect(() => {
    fetchSecurityConfig()
  }, [])

  useEffect(() => {
    if (activeTab === 'support') {
      fetchThreads()
    } else if (activeTab === 'community') {
      fetchCommunityMessages()
    } else if (activeTab === 'security') {
      fetchSecurityConfig()
    }
  }, [activeTab])

  useEffect(() => {
    lastThreadMsgIdRef.current = ''
    if (selectedUserId && activeTab === 'support') {
      fetchThreadDetail(selectedUserId)
    }
  }, [selectedUserId, activeTab])

  useEffect(() => {
    if (activeTab !== 'support' || threadMessages.length === 0) return
    const lastId = threadMessages[threadMessages.length - 1]?._id || ''
    if (!lastId || lastId === lastThreadMsgIdRef.current) return
    const shouldScroll =
      forceScrollThreadRef.current ||
      !lastThreadMsgIdRef.current ||
      isNearBottom(threadListRef.current)
    lastThreadMsgIdRef.current = lastId
    forceScrollThreadRef.current = false
    if (shouldScroll) {
      messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
    }
  }, [threadMessages, activeTab])

  // Periodic polling for active thread
  useEffect(() => {
    if (activeTab === 'support' && selectedUserId) {
      const interval = setInterval(() => {
        fetchThreadDetail(selectedUserId)
      }, 5000)
      return () => clearInterval(interval)
    }
    if (activeTab === 'community') {
      const interval = setInterval(() => {
        fetchCommunityMessages()
      }, 5000)
      return () => clearInterval(interval)
    }
  }, [activeTab, selectedUserId])

  // Admin reply handler
  const handleSendReply = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedUserId || !replyContent.trim() || sendingReply) return

    setSendingReply(true)
    try {
      const rawText = replyContent.trim()
      const hasPassphrase = Boolean(e2eePassphrase.trim())
      const content = hasPassphrase
        ? await encryptClientE2ee(rawText, e2eePassphrase)
        : rawText

      const res = await api.post(`/api/chat/admin/threads/${selectedUserId}/reply/`, {
        content,
        metadata: hasPassphrase ? { e2ee_client: true } : {},
      })
      setReplyContent('')
      if (res.data?.message) {
        forceScrollThreadRef.current = true
        setThreadMessages((prev) => [...prev, res.data.message])
      }
      fetchThreads()
    } catch (err: any) {
      alert('Không thể gửi phản hồi: ' + extractApiError(err))
    } finally {
      setSendingReply(false)
    }
  }

  // Forensic Shred Entire Support Thread (Zero-Trace)
  const handleShredThread = async (userIdToShred?: number) => {
    const rawUid = userIdToShred ?? selectedUserId
    const uid = Number(rawUid)
    if (!uid || isNaN(uid) || shreddingThread) return
    if (
      !confirm(
        '🔥 TIÊU HỦY CUỘC TRÒ CHUYỆN (ZERO-TRACE):\nToàn bộ tin nhắn trong cuộc trò chuyện này sẽ bị ghi đè nhiễu mật mã, xóa cứng khỏi CSDL, xóa khỏi Redis Cache và xóa sạch lịch sử Audit Log liên quan.\nBạn có chắc chắn muốn tiêu hủy vĩnh viễn?'
      )
    ) {
      return
    }
    setShreddingThread(true)
    try {
      const res = await api.post(`/api/chat/admin/threads/${uid}/shred/`)
      // Ngay lập tức cập nhật state danh sách hội thoại bên trái, xóa thread khỏi màn hình
      setThreads((prev) => prev.filter((t) => Number(t.user_id) !== uid))
      if (selectedUserId && Number(selectedUserId) === uid) {
        setSelectedUserId(null)
        setThreadMessages([])
        setTargetUser(null)
      }
      alert(res.data?.detail || 'Đã tiêu hủy vĩnh viễn cuộc trò chuyện không để lại dấu vết!')
    } catch (err: any) {
      alert('Lỗi tiêu hủy cuộc trò chuyện: ' + extractApiError(err))
    } finally {
      setShreddingThread(false)
    }
  }

  // Emergency Panic Wipe All Support & P2P Threads
  const handlePurgeAllSupportThreads = async () => {
    if (purgingAll) return
    if (
      !confirm(
        '🚨 CẢNH BÁO KHẨN CẤP (PANIC WIPE):\nHành động này sẽ GHI ĐÈ NHIỄU MẬT MÃ và TIÊU HỦY VĨNH VIỄN toàn bộ hộp thư hỗ trợ Admin & P2P trên hệ thống, xóa sạch mọi dấu vết trong Database, Cache và Audit Log!\nBạn có chắc chắn muốn kích hoạt Panic Wipe?'
      )
    ) {
      return
    }
    setPurgingAll(true)
    try {
      const res = await api.post('/api/chat/admin/purge-all/', { include_p2p: true })
      setThreads([])
      setSelectedUserId(null)
      setThreadMessages([])
      setTargetUser(null)
      alert(res.data?.detail || 'Đã tiêu hủy khẩn cấp toàn bộ hộp thư không để lại dấu tích!')
    } catch (err: any) {
      alert('Lỗi Panic Wipe: ' + extractApiError(err))
    } finally {
      setPurgingAll(false)
    }
  }

  // Delete single message (Forensic hard delete)
  const handleDeleteMessage = async (msgId: string, isSupportMsg = false) => {
    if (
      !confirm(
        '🔥 Bạn có chắc muốn tiêu hủy vĩnh viễn tin nhắn này (ghi đè mật mã & xóa không dấu vết)?'
      )
    )
      return
    try {
      await api.post(`/api/chat/admin/messages/${msgId}/delete/`)
      if (isSupportMsg) {
        setThreadMessages((prev) => prev.filter((m) => m._id !== msgId))
        fetchThreads()
      } else {
        setCommunityMessages((prev) => prev.filter((m) => m._id !== msgId))
      }
    } catch (err: any) {
      alert('Lỗi xóa tin nhắn: ' + extractApiError(err))
    }
  }

  // Filter threads
  const filteredThreads = threads.filter((t) => {
    if (!supportSearch) return true
    const q = supportSearch.toLowerCase()
    return (
      t.username.toLowerCase().includes(q) ||
      (t.name && t.name.toLowerCase().includes(q)) ||
      (t.account_code && t.account_code.toLowerCase().includes(q)) ||
      (t.last_message && t.last_message.toLowerCase().includes(q))
    )
  })

  // Filter community messages
  const filteredCommunity = communityMessages.filter((m) => {
    if (!communitySearch) return true
    const q = communitySearch.toLowerCase()
    return (
      (m.content || '').toLowerCase().includes(q) ||
      (m.sender?.name || '').toLowerCase().includes(q) ||
      (m.sender?.username || '').toLowerCase().includes(q) ||
      (m.sender?.account_code || '').toLowerCase().includes(q)
    )
  })

  return (
    <div className="space-y-6">
      {/* Header and Subtab switcher */}
      <div className="flex flex-col lg:flex-row items-start lg:items-center justify-between gap-4 pb-4 border-b border-gray-800">
        <div>
          <div className="flex items-center space-x-2.5">
            <h2 className="text-xl font-black text-white flex items-center space-x-2">
              <FaCommentDots className="text-amber-400" />
              <span>Trung Tâm Tin Nhắn Bảo Mật Zero-Trace & Hỗ Trợ</span>
            </h2>
            <span className="inline-flex items-center space-x-1 text-[10px] font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 px-2.5 py-0.5 rounded-full">
              <FaLock className="text-[9px]" />
              <span>{securityConfig.e2ee_enabled ? 'AEAD AES-256-HMAC Active' : 'Standard Mode'}</span>
            </span>
          </div>
          <p className="text-xs text-gray-400 mt-1">
            Mã hóa đầu-cuối Zero-Knowledge • Tiêu hủy cuộc trò chuyện ghi đè vật lý không để lại dấu tích • Kiểm duyệt cộng đồng
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 bg-gray-900/90 p-1.5 rounded-xl border border-gray-800">
          <button
            type="button"
            onClick={() => setActiveTab('support')}
            className={`flex items-center space-x-2 px-4 py-2 rounded-lg text-xs font-bold transition-all ${
              activeTab === 'support'
                ? 'bg-gradient-to-r from-amber-500 to-amber-600 text-black shadow-md'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <FaUserShield />
            <span>Hộp Thư Bảo Mật ({threads.length})</span>
            {threads.some((t) => t.unread_count > 0) && (
              <span className="w-2 h-2 rounded-full bg-rose-500 animate-pulse ml-1" />
            )}
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('security')}
            className={`flex items-center space-x-2 px-4 py-2 rounded-lg text-xs font-bold transition-all ${
              activeTab === 'security'
                ? 'bg-gradient-to-r from-emerald-400 to-teal-500 text-black shadow-md'
                : 'text-emerald-400/80 hover:text-emerald-300'
            }`}
          >
            <FaLock />
            <span>Bảo Mật & Tiêu Hủy Zero-Trace</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('community')}
            className={`flex items-center space-x-2 px-4 py-2 rounded-lg text-xs font-bold transition-all ${
              activeTab === 'community'
                ? 'bg-gradient-to-r from-amber-500 to-amber-600 text-black shadow-md'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <FaComments />
            <span>Chat Cộng Đồng ({communityMessages.length})</span>
          </button>
        </div>
      </div>

      {/* SUBTAB 1: SUPPORT & WORK CONTACTS */}
      {activeTab === 'support' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 h-[740px]">
          {/* Threads list (Left 4 cols) */}
          <div className="lg:col-span-4 bg-[#101628] border border-gray-800/80 rounded-2xl flex flex-col overflow-hidden shadow-xl">
            <div className="p-3 border-b border-gray-800/80 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-black uppercase text-gray-300 tracking-wider">
                  Hội Thoại ({filteredThreads.length})
                </span>
                <div className="flex items-center space-x-1.5">
                  {threads.length > 0 && (
                    <button
                      type="button"
                      onClick={handlePurgeAllSupportThreads}
                      disabled={purgingAll}
                      className="px-2 py-1 rounded-lg bg-rose-500/15 hover:bg-rose-500/30 border border-rose-500/30 text-rose-300 text-[10px] font-bold flex items-center space-x-1 transition"
                      title="Panic Wipe: Tiêu hủy khẩn cấp toàn bộ hộp thư không dấu vết"
                    >
                      <FaFireAlt className="text-[9px]" />
                      <span>{purgingAll ? 'Đang hủy...' : 'Panic Wipe'}</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={fetchThreads}
                    className="text-gray-400 hover:text-amber-400 transition-colors p-1"
                    title="Làm mới danh sách"
                  >
                    <FaSyncAlt className={`text-xs ${loadingThreads ? 'animate-spin' : ''}`} />
                  </button>
                </div>
              </div>
              <div className="relative">
                <FaSearch className="absolute left-3 top-2.5 text-gray-500 text-xs" />
                <input
                  type="text"
                  placeholder="Tìm theo tên, mã abcd#1234..."
                  value={supportSearch}
                  onChange={(e) => setSupportSearch(e.target.value)}
                  className="w-full bg-black/60 border border-gray-800 rounded-xl pl-8 pr-3 py-1.5 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-amber-500"
                />
              </div>
            </div>

            <div className="flex-1 overflow-y-auto divide-y divide-gray-800/50">
              {filteredThreads.length === 0 ? (
                <div className="p-8 text-center text-xs text-gray-500">
                  {loadingThreads ? 'Đang tải danh sách...' : 'Hộp thư trống (Không có dấu vết hội thoại).'}
                </div>
              ) : (
                filteredThreads.map((thread) => {
                  const isSelected = selectedUserId === thread.user_id
                  const decPreview = getDecrypted(`thread:${thread.user_id}`, thread.last_message || '')
                  return (
                    <div
                      key={thread.user_id}
                      onClick={() => setSelectedUserId(thread.user_id)}
                      className={`p-3 cursor-pointer transition-colors flex items-start space-x-3 group ${
                        isSelected
                          ? 'bg-amber-500/10 border-l-4 border-amber-500'
                          : 'hover:bg-white/[0.03]'
                      }`}
                    >
                      <div className="w-10 h-10 rounded-full bg-gradient-to-br from-amber-500/30 to-purple-600/30 border border-amber-500/20 flex items-center justify-center font-black text-xs text-amber-300 shrink-0 uppercase">
                        {thread.name?.charAt(0) || thread.username?.charAt(0) || 'U'}
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center justify-between">
                          <span className="font-bold text-xs text-white truncate max-w-[120px] flex items-center space-x-1">
                            <span>{thread.name || thread.username}</span>
                            {thread.is_encrypted && (
                              <FaLock className="text-emerald-400 text-[9px] shrink-0" title="Đã mã hóa E2EE" />
                            )}
                          </span>
                          <div className="flex items-center space-x-1.5">
                            <span className="text-[10px] text-gray-500">
                              {thread.last_message_at
                                ? new Date(thread.last_message_at).toLocaleTimeString([], {
                                    hour: '2-digit',
                                    minute: '2-digit',
                                  })
                                : ''}
                            </span>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation()
                                handleShredThread(thread.user_id)
                              }}
                              className="opacity-0 group-hover:opacity-100 text-rose-400 hover:text-rose-300 p-1 rounded hover:bg-rose-500/20 transition"
                              title="Tiêu hủy vĩnh viễn hội thoại này (Zero-Trace)"
                            >
                              <FaFireAlt className="text-[10px]" />
                            </button>
                          </div>
                        </div>
                        <div className="flex items-center space-x-2 mt-0.5">
                          {thread.account_code && (
                            <span className="text-[10px] font-mono text-amber-400/90 font-bold bg-amber-500/10 px-1 rounded">
                              {thread.account_code}
                            </span>
                          )}
                          <span
                            className={`text-[9px] px-1 rounded font-bold uppercase ${
                              thread.tier === 'vip'
                                ? 'bg-amber-400 text-black'
                                : thread.tier === 'premium'
                                ? 'bg-purple-500 text-white'
                                : 'bg-gray-800 text-gray-400'
                            }`}
                          >
                            {thread.tier}
                          </span>
                        </div>
                        <p className="text-[11px] text-gray-400 truncate mt-1">
                          {thread.is_last_reply_from_staff && (
                            <span className="text-amber-400 font-semibold mr-1">[BQT]:</span>
                          )}
                          {decPreview.text || '...'}
                        </p>
                      </div>
                      {thread.unread_count > 0 && (
                        <span className="bg-rose-500 text-white font-black text-[10px] rounded-full h-5 min-w-[20px] px-1.5 flex items-center justify-center shrink-0">
                          {thread.unread_count}
                        </span>
                      )}
                    </div>
                  )
                })
              )}
            </div>
          </div>

          {/* Chat Messages Panel (Right 8 cols) */}
          <div className="lg:col-span-8 bg-[#101628] border border-gray-800/80 rounded-2xl flex flex-col overflow-hidden shadow-xl">
            {selectedUserId && targetUser ? (
              <>
                {/* Chat Header */}
                <div className="p-4 border-b border-gray-800 flex flex-wrap items-center justify-between gap-3 bg-black/40">
                  <div className="flex items-center space-x-3">
                    <div className="w-10 h-10 rounded-full bg-amber-500/20 border border-amber-500/40 flex items-center justify-center text-amber-400 font-black text-sm">
                      {securityConfig.incognito_mode ? <FaUserSecret /> : <FaUser />}
                    </div>
                    <div>
                      <div className="flex items-center flex-wrap gap-2">
                        <span className="font-bold text-white text-sm">
                          {targetUser.name || targetUser.username}
                        </span>
                        <span className="text-xs font-mono font-bold text-amber-400 bg-amber-500/10 px-1.5 py-0.5 rounded border border-amber-500/20">
                          {targetUser.account_code || 'Chưa tạo mã'}
                        </span>
                        <span
                          className={`text-[10px] px-1.5 py-0.5 rounded font-bold uppercase ${
                            targetUser.tier === 'vip'
                              ? 'bg-amber-400 text-black'
                              : 'bg-gray-800 text-gray-300'
                          }`}
                        >
                          {targetUser.tier}
                        </span>
                      </div>
                      <p className="text-[11px] text-gray-400 mt-0.5">
                        @{targetUser.username} · ID #{targetUser.id} ·{' '}
                        {formatEphemeralTtlLabel(securityConfig.ephemeral_ttl)}
                      </p>
                    </div>
                  </div>

                  <div className="flex items-center space-x-2">
                    <div className="relative flex items-center">
                      <FaKey className="absolute left-2.5 text-amber-400 text-[10px] pointer-events-none" />
                      <input
                        type="password"
                        value={e2eePassphrase}
                        onChange={(e) => setE2eePassphrase(e.target.value)}
                        placeholder="Khóa E2EE..."
                        title="Nhập khóa mật mã E2EE để giải mã và gửi tin nhắn mã hóa"
                        className="w-32 sm:w-40 bg-black/60 border border-amber-500/30 focus:border-amber-400 rounded-xl pl-7 pr-2.5 py-1.5 text-[11px] text-white placeholder-gray-500 focus:outline-none"
                      />
                    </div>
                    <button
                      type="button"
                      onClick={() => handleShredThread(selectedUserId)}
                      disabled={shreddingThread}
                      className="px-3 py-1.5 rounded-xl bg-rose-500/15 hover:bg-rose-600 text-rose-300 hover:text-white border border-rose-500/40 text-xs font-black flex items-center space-x-1.5 transition shadow-md"
                      title="Xóa toàn bộ cuộc trò chuyện này"
                    >
                      <FaFireAlt className="text-xs" />
                      <span>
                        {shreddingThread
                          ? 'Đang xóa...'
                          : 'Xóa Cuộc Trò Chuyện'}
                      </span>
                    </button>
                    <button
                      type="button"
                      onClick={() => fetchThreadDetail(selectedUserId)}
                      className="p-2 text-gray-400 hover:text-white transition-colors rounded-lg hover:bg-white/5"
                      title="Cập nhật tin nhắn"
                    >
                      <FaSyncAlt className="text-xs" />
                    </button>
                  </div>
                </div>

                {/* Messages stream */}
                <div ref={threadListRef} className="flex-1 overflow-y-auto p-4 space-y-4">
                  {threadMessages.length === 0 ? (
                    <div className="h-full flex flex-col items-center justify-center text-xs text-gray-500 space-y-2">
                      <FaLock className="text-2xl text-emerald-500/40" />
                      <span>Chưa có tin nhắn hoặc cuộc trò chuyện đã được tiêu hủy Zero-Trace.</span>
                    </div>
                  ) : (
                    threadMessages.map((msg) => {
                      const isStaff = msg.is_staff_reply
                      const dec = getDecrypted(`msg:${msg._id}`, msg.content)
                      return (
                        <div
                          key={msg._id}
                          className={`flex flex-col group ${isStaff ? 'items-end' : 'items-start'}`}
                        >
                          <div className="flex items-center space-x-1.5 mb-1 text-[10px] text-gray-400">
                            {isStaff ? (
                              <>
                                <button
                                  type="button"
                                  onClick={() => handleDeleteMessage(msg._id, true)}
                                  className="opacity-0 group-hover:opacity-100 text-rose-400 hover:text-rose-300 mr-1 transition"
                                  title="Tiêu hủy tin nhắn này (Zero-Trace)"
                                >
                                  <FaFireAlt className="text-[9px]" />
                                </button>
                                <span className="text-amber-400 font-bold flex items-center space-x-1">
                                  <FaShieldAlt className="text-[9px]" />
                                  <span>{msg.sender?.name || msg.sender?.username || 'Ban Quản Trị'}</span>
                                </span>
                                <span>·</span>
                                <span>
                                  {new Date(msg.createdAt).toLocaleTimeString([], {
                                    hour: '2-digit',
                                    minute: '2-digit',
                                  })}
                                </span>
                              </>
                            ) : (
                              <>
                                <span className="text-gray-300 font-bold">
                                  {msg.sender?.name || msg.sender?.username || 'Người dùng'}
                                </span>
                                <span>·</span>
                                <span>
                                  {new Date(msg.createdAt).toLocaleTimeString([], {
                                    hour: '2-digit',
                                    minute: '2-digit',
                                  })}
                                </span>
                                <button
                                  type="button"
                                  onClick={() => handleDeleteMessage(msg._id, true)}
                                  className="opacity-0 group-hover:opacity-100 text-rose-400 hover:text-rose-300 ml-1 transition"
                                  title="Tiêu hủy tin nhắn này (Zero-Trace)"
                                >
                                  <FaFireAlt className="text-[9px]" />
                                </button>
                              </>
                            )}
                            {(msg.is_encrypted || dec.locked) && (
                              <span
                                className="text-emerald-400 inline-flex items-center"
                                title="Tin nhắn được mã hóa xác thực AEAD"
                              >
                                <FaLock className="text-[8px]" />
                              </span>
                            )}
                          </div>
                          <div
                            className={`max-w-[75%] rounded-2xl px-4 py-2.5 text-xs font-medium leading-relaxed break-words shadow-md ${
                              isStaff
                                ? 'bg-gradient-to-r from-amber-500 to-amber-600 text-black font-semibold'
                                : 'bg-[#18223C] text-gray-100 border border-gray-700/70'
                            }`}
                          >
                            {dec.text}
                          </div>
                        </div>
                      )
                    })
                  )}
                  <div ref={messagesEndRef} />
                </div>

                {/* Reply Form */}
                <form
                  onSubmit={handleSendReply}
                  className="p-3 border-t border-gray-800 bg-black/50 flex items-center space-x-2"
                >
                  <input
                    type="text"
                    value={replyContent}
                    onChange={(e) => setReplyContent(e.target.value)}
                    placeholder={
                      e2eePassphrase.trim()
                        ? `🔒 Phản hồi khóa E2EE riêng tới ${targetUser.name || targetUser.username}...`
                        : `Phản hồi bảo mật tư cách BQT tới ${targetUser.name || targetUser.username}...`
                    }
                    className="flex-1 bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-4 py-2.5 text-xs text-white placeholder-gray-500 focus:outline-none"
                    disabled={sendingReply}
                  />
                  <button
                    type="submit"
                    disabled={sendingReply || !replyContent.trim()}
                    className="px-5 py-2.5 rounded-xl bg-gradient-to-r from-amber-400 to-amber-600 text-black font-bold text-xs flex items-center space-x-2 shadow-lg hover:brightness-110 disabled:opacity-50 transition-all shrink-0"
                  >
                    <FaPaperPlane />
                    <span>{sendingReply ? 'Đang gửi...' : 'Gửi Bảo Mật'}</span>
                  </button>
                </form>
              </>
            ) : (
              <div className="h-full flex flex-col items-center justify-center text-xs text-gray-400 space-y-2 p-6 text-center">
                <FaShieldAlt className="text-3xl text-amber-400/40" />
                <p className="font-semibold text-gray-300">
                  Chọn một hội thoại bên trái để xem nội dung giải mã và phản hồi
                </p>
                <p className="text-[11px] text-gray-500 max-w-md">
                  Mọi tin nhắn giữa Người dùng và Admin đều được bảo vệ bằng thuật toán mã hóa xác thực{' '}
                  <code>AES-256-CTR-HMAC-SHA256</code> và hỗ trợ tiêu hủy vật lý không để lại dấu tích.
                </p>
              </div>
            )}
          </div>
        </div>
      )}

      {/* SUBTAB 3: SECURITY & ZERO-TRACE CONTROL CENTER */}
      {activeTab === 'security' && (
        <div className="bg-[#101628] border border-emerald-500/30 rounded-2xl p-6 shadow-2xl space-y-6">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-4 border-b border-gray-800">
            <div>
              <h3 className="text-lg font-black text-white flex items-center space-x-2">
                <FaLock className="text-emerald-400" />
                <span>Cấu Hình Bảo Mật Tuyệt Đối & Tiêu Hủy Zero-Trace</span>
              </h3>
              <p className="text-xs text-gray-400 mt-1">
                Kiểm soát toàn diện cơ chế mã hóa E2EE, tự hủy tin nhắn theo thời gian thực (TTL) và xóa dấu vết pháp y kỹ thuật số.
              </p>
            </div>
            <div className="flex items-center space-x-3">
              <button
                type="button"
                onClick={() => handleSaveSecurityConfig()}
                disabled={savingSecurity}
                className="px-5 py-2.5 rounded-xl bg-gradient-to-r from-emerald-400 to-teal-500 text-black font-black text-xs shadow-lg hover:brightness-110 transition disabled:opacity-50"
              >
                {savingSecurity ? 'Đang Lưu...' : '💾 Lưu Cấu Hình Bảo Mật'}
              </button>
            </div>
          </div>

          {securityToast && (
            <div className="p-3 rounded-xl bg-emerald-500/15 border border-emerald-500/40 text-emerald-300 text-xs font-bold flex items-center space-x-2">
              <FaCheckCircle />
              <span>{securityToast}</span>
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Toggle 1: AEAD E2EE Encryption at rest */}
            <div className="p-4 rounded-2xl bg-black/40 border border-gray-800 flex items-start justify-between gap-4">
              <div>
                <div className="flex items-center space-x-2">
                  <span className="text-sm font-bold text-white">
                    Mã Hóa Xác Thực Đầu-Cuối (AEAD AES-256-HMAC)
                  </span>
                  <span className="text-[10px] font-black uppercase px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300">
                    Khuyên Dùng
                  </span>
                </div>
                <p className="text-xs text-gray-400 mt-1 leading-relaxed">
                  Mọi tin nhắn Support & P2P được mã hóa bằng khóa dẫn xuất <code>HKDF-SHA256</code> kèm Nonce ngẫu nhiên 128-bit trước khi chạm vào CSDL. Ngay cả khi bị lộ file backup DB, hacker chỉ thấy chuỗi mật mã <code>ENCv1$...</code> vô nghĩa.
                </p>
              </div>
              <input
                type="checkbox"
                checked={securityConfig.e2ee_enabled}
                onChange={(e) =>
                  setSecurityConfig({ ...securityConfig, e2ee_enabled: e.target.checked })
                }
                className="w-5 h-5 accent-emerald-500 rounded cursor-pointer mt-1 shrink-0"
              />
            </div>

            {/* Toggle 2: Zero Audit Log */}
            <div className="p-4 rounded-2xl bg-black/40 border border-gray-800 flex items-start justify-between gap-4">
              <div>
                <div className="flex items-center space-x-2">
                  <span className="text-sm font-bold text-white">
                    Chế Độ Không Lưu Vết Nhật Ký (Zero-Audit Log)
                  </span>
                  <span className="text-[10px] font-black uppercase px-2 py-0.5 rounded bg-amber-500/20 text-amber-300">
                    Zero-Trace
                  </span>
                </div>
                <p className="text-xs text-gray-400 mt-1 leading-relaxed">
                  Tuyệt đối không ghi nội dung phản hồi tin nhắn của Admin hoặc sự kiện tiêu hủy hội thoại vào bảng <code>AdminAuditLog</code>. Đồng thời tự động quét sạch các bản ghi Audit Log cũ khi tiêu hủy cuộc trò chuyện.
                </p>
              </div>
              <input
                type="checkbox"
                checked={securityConfig.zero_audit_log}
                onChange={(e) =>
                  setSecurityConfig({ ...securityConfig, zero_audit_log: e.target.checked })
                }
                className="w-5 h-5 accent-emerald-500 rounded cursor-pointer mt-1 shrink-0"
              />
            </div>

            {/* Toggle 3: Incognito Identity Masking */}
            <div className="p-4 rounded-2xl bg-black/40 border border-gray-800 flex items-start justify-between gap-4">
              <div>
                <div className="flex items-center space-x-2">
                  <span className="text-sm font-bold text-white">
                    Chế Độ Ẩn Danh Danh Tính (Incognito Masking)
                  </span>
                </div>
                <p className="text-xs text-gray-400 mt-1 leading-relaxed">
                  Ẩn tên thật, username và avatar của cả Người dùng lẫn Admin trong luồng chat bảo mật — chỉ hiển thị mã định danh ẩn danh (VD: <code>abcd#1234</code> và <code>BQT Bảo Mật</code>).
                </p>
              </div>
              <input
                type="checkbox"
                checked={securityConfig.incognito_mode}
                onChange={(e) =>
                  setSecurityConfig({ ...securityConfig, incognito_mode: e.target.checked })
                }
                className="w-5 h-5 accent-emerald-500 rounded cursor-pointer mt-1 shrink-0"
              />
            </div>

            {/* Toggle 4: Allow User Self-Burn */}
            <div className="p-4 rounded-2xl bg-black/40 border border-gray-800 flex items-start justify-between gap-4">
              <div>
                <div className="flex items-center space-x-2">
                  <span className="text-sm font-bold text-white">
                    Cho Phép Người Dùng Tự Hủy Hội Thoại (2-Way Burn)
                  </span>
                </div>
                <p className="text-xs text-gray-400 mt-1 leading-relaxed">
                  Hiển thị nút <strong>&ldquo;🔥 Tự Hủy&rdquo;</strong> trên khung chat của người dùng để họ cũng có thể chủ động tiêu hủy toàn bộ cuộc trò chuyện hai chiều bất cứ lúc nào.
                </p>
              </div>
              <input
                type="checkbox"
                checked={securityConfig.allow_user_burn}
                onChange={(e) =>
                  setSecurityConfig({ ...securityConfig, allow_user_burn: e.target.checked })
                }
                className="w-5 h-5 accent-emerald-500 rounded cursor-pointer mt-1 shrink-0"
              />
            </div>

            {/* Toggle 5: Ephemeral Auto-Destruct Timer */}
            <div className="p-4 rounded-2xl bg-black/40 border border-gray-800 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-sm font-bold text-white">
                  ⏳ Hẹn Giờ Tự Hủy Tin Nhắn Tự Động (Ephemeral TTL)
                </span>
                <span className="text-xs font-mono font-bold text-amber-400">
                  {formatEphemeralTtlLabel(securityConfig.ephemeral_ttl)}
                </span>
              </div>
              <p className="text-xs text-gray-400 leading-relaxed">
                Tin nhắn quá thời hạn sẽ tự động bị ghi đè nhiễu mật mã và xóa cứng khỏi CSDL mỗi khi truy vấn.
              </p>
              <div className="grid grid-cols-5 gap-2 pt-1">
                {[
                  { label: 'Tắt (Lưu)', val: 0 },
                  { label: '5 Phút', val: 300 },
                  { label: '1 Giờ', val: 3600 },
                  { label: '24 Giờ', val: 86400 },
                  { label: '7 Ngày', val: 604800 },
                ].map((opt) => (
                  <button
                    key={opt.val}
                    type="button"
                    onClick={() =>
                      setSecurityConfig({ ...securityConfig, ephemeral_ttl: opt.val })
                    }
                    className={`py-2 px-2 rounded-xl text-xs font-bold border transition ${
                      securityConfig.ephemeral_ttl === opt.val
                        ? 'bg-amber-500 text-black border-amber-400 shadow'
                        : 'bg-gray-900 text-gray-400 border-gray-800 hover:text-white'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Toggle 6: Anti-Copy Guard & Emergency Panic Wipe */}
            <div className="p-4 rounded-2xl bg-rose-950/20 border border-rose-500/30 space-y-3 flex flex-col justify-between">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <span className="text-sm font-bold text-rose-300 flex items-center space-x-1.5">
                    <FaExclamationTriangle className="text-rose-400" />
                    <span>Chống Sao Chép & Tiêu Hủy Khẩn Cấp (Panic Wipe)</span>
                  </span>
                  <p className="text-xs text-gray-400 mt-1 leading-relaxed">
                    Chặn bôi đen/copy văn bản trong cửa sổ chat và cung cấp công tắc đỏ xóa sạch toàn bộ hộp thư hỗ trợ & P2P trong 1 giây khi có sự cố khẩn cấp.
                  </p>
                </div>
                <input
                  type="checkbox"
                  checked={securityConfig.anti_copy_guard}
                  onChange={(e) =>
                    setSecurityConfig({ ...securityConfig, anti_copy_guard: e.target.checked })
                  }
                  className="w-5 h-5 accent-rose-500 rounded cursor-pointer mt-1 shrink-0"
                  title="Bật/tắt chống copy nội dung chat"
                />
              </div>

              <button
                type="button"
                onClick={handlePurgeAllSupportThreads}
                disabled={purgingAll}
                className="w-full py-2.5 px-4 rounded-xl bg-gradient-to-r from-rose-600 to-red-700 hover:from-rose-500 hover:to-red-600 text-white font-black text-xs shadow-lg flex items-center justify-center space-x-2 transition disabled:opacity-50"
              >
                <FaFireAlt />
                <span>
                  {purgingAll
                    ? 'Đang ghi đè mật mã & xóa sạch...'
                    : '🚨 KÍCH HOẠT PANIC WIPE — TIÊU HỦY TOÀN BỘ HỘP THƯ NGAY'}
                </span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* SUBTAB 2: COMMUNITY CHAT MODERATION */}
      {activeTab === 'community' && (
        <div className="bg-[#0D0E15] border border-gray-800/80 rounded-2xl p-5 shadow-xl space-y-4">
          <div className="flex flex-col sm:flex-row items-center justify-between gap-3">
            <div className="relative w-full sm:w-80">
              <FaSearch className="absolute left-3 top-2.5 text-gray-500 text-xs" />
              <input
                type="text"
                placeholder="Tìm lọc tin nhắn / người gửi..."
                value={communitySearch}
                onChange={(e) => setCommunitySearch(e.target.value)}
                className="w-full bg-black/60 border border-gray-800 rounded-xl pl-8 pr-3 py-2 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-amber-500"
              />
            </div>
            <div className="flex items-center space-x-2 w-full sm:w-auto justify-end">
              <button
                type="button"
                onClick={fetchCommunityMessages}
                className="px-3.5 py-2 rounded-xl bg-gray-800 text-xs font-bold text-gray-200 hover:text-white flex items-center space-x-1.5 transition-colors"
              >
                <FaSyncAlt className={loadingCommunity ? 'animate-spin' : ''} />
                <span>Làm Mới</span>
              </button>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-black/60 text-gray-400 uppercase text-[10px] tracking-wider border-b border-gray-800">
                <tr>
                  <th className="py-3 px-4">Người Gửi</th>
                  <th className="py-3 px-4">Mã Định Danh</th>
                  <th className="py-3 px-4">Cấp Bậc</th>
                  <th className="py-3 px-4">Nội Dung Tin Nhắn</th>
                  <th className="py-3 px-4">Thời Gian</th>
                  <th className="py-3 px-4 text-right">Thao Tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-800/60">
                {filteredCommunity.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-8 text-center text-gray-500">
                      {loadingCommunity ? 'Đang tải tin nhắn...' : 'Chưa có tin nhắn cộng đồng nào.'}
                    </td>
                  </tr>
                ) : (
                  filteredCommunity.map((msg) => (
                    <tr key={msg._id} className="hover:bg-white/[0.02] transition-colors">
                      <td className="py-3 px-4 font-bold text-white flex items-center space-x-2">
                        <span>{msg.sender?.name || msg.sender?.username || 'Thành viên'}</span>
                        {msg.sender?.role === 'superadmin' && (
                          <span className="text-[9px] bg-rose-500/20 text-rose-400 border border-rose-500/30 px-1 py-0.5 rounded font-black">
                            ADMIN
                          </span>
                        )}
                      </td>
                      <td className="py-3 px-4 font-mono text-amber-400 font-bold">
                        {msg.sender?.account_code || '---'}
                      </td>
                      <td className="py-3 px-4">
                        <span
                          className={`text-[9px] px-1.5 py-0.5 rounded font-bold uppercase ${
                            msg.sender?.tier === 'vip'
                              ? 'bg-amber-400 text-black'
                              : msg.sender?.tier === 'premium'
                              ? 'bg-purple-500 text-white'
                              : 'bg-gray-800 text-gray-400'
                          }`}
                        >
                          {msg.sender?.tier || 'free'}
                        </span>
                      </td>
                      <td className="py-3 px-4 max-w-md">
                        <p className="text-gray-200 break-words leading-relaxed">{msg.content}</p>
                        {msg.metadata && msg.metadata.movie_title && (
                          <div className="mt-1 flex items-center space-x-2 bg-black/40 border border-amber-500/30 rounded-lg p-1.5 text-[11px] text-amber-300">
                            <FaFilm className="text-amber-400 shrink-0" />
                            <span className="font-semibold truncate">
                              Chia sẻ phim: {msg.metadata.movie_title}
                            </span>
                          </div>
                        )}
                      </td>
                      <td className="py-3 px-4 text-gray-400 text-[11px]">
                        {formatDateTimeVN(msg.createdAt)}
                      </td>
                      <td className="py-3 px-4 text-right">
                        <button
                          type="button"
                          onClick={() => handleDeleteMessage(msg._id)}
                          className="px-2.5 py-1.5 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-400 hover:bg-rose-500 hover:text-white transition-all text-xs font-bold inline-flex items-center space-x-1"
                          title="Xóa tin nhắn vi phạm"
                        >
                          <FaTrash className="text-[10px]" />
                          <span>Xóa</span>
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}

export default ChatManagementModule
