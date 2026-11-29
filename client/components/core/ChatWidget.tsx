import React, { useState, useEffect, useRef, useCallback } from 'react'
import { useSelector } from 'react-redux'
import Link from 'next/link'
import { useRouter } from 'next/router'
import {
  FaComments,
  FaPaperPlane,
  FaTimes,
  FaFilm,
  FaShieldAlt,
  FaCrown,
  FaHeadset,
  FaMinus,
  FaFireAlt,
  FaKey,
  FaLock,
  FaUnlock,
} from 'react-icons/fa'
import { ReduxState } from 'store'
import { baseUrl, sanitizeHttpUrl } from 'utils'
import { cdnImageUrl } from 'lib/cdn'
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

interface ChatSender {
  id: number
  name: string
  username: string
  role: string
  tier: string
  avatar_url: string
  account_code: string
}

interface MessageItem {
  _id: string
  channel: string
  sender: ChatSender
  recipient?: any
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

export const ChatWidget: React.FC = () => {
  const router = useRouter()
  const userLogin = useSelector((state: ReduxState) => state.userLogin)
  const movieDetailState = useSelector((state: ReduxState) => state.movieDetail)
  const { userInfo } = userLogin

  const [isOpen, setIsOpen] = useState(false)
  const [activeTab, setActiveTab] = useState<'community' | 'work'>('community')

  // Community state
  const [communityMessages, setCommunityMessages] = useState<MessageItem[]>([])
  const [commInput, setCommInput] = useState('')
  const [sendingComm, setSendingComm] = useState(false)
  const [cooldown, setCooldown] = useState(0)
  const [attachMovie, setAttachMovie] = useState(false)

  // Support state
  const [supportMessages, setSupportMessages] = useState<MessageItem[]>([])
  const [supportInput, setSupportInput] = useState('')
  const [sendingSupport, setSendingSupport] = useState(false)
  const [burningThread, setBurningThread] = useState(false)
  const [securityConfig, setSecurityConfig] = useState<ChatSecurityConfig>({
    e2ee_enabled: true,
    ephemeral_ttl: 0,
    zero_audit_log: true,
    incognito_mode: false,
    allow_user_burn: true,
    anti_copy_guard: true,
  })
  const [e2eePassphrase, setE2eePassphrase] = useState<string>('')
  const [showE2eeBar, setShowE2eeBar] = useState<boolean>(false)
  const [e2eeSendLocked, setE2eeSendLocked] = useState<boolean>(true)
  const [decryptedMap, setDecryptedMap] = useState<
    Record<string, { locked: boolean; unlocked: boolean; text: string }>
  >({})

  useEffect(() => {
    let cancelled = false
    const allMsgs = [...communityMessages, ...supportMessages].filter((m) =>
      isClientE2eeLocked(m.content)
    )
    if (allMsgs.length === 0) {
      setDecryptedMap({})
      return
    }
    Promise.all(
      allMsgs.map(async (m) => {
        const dec = await decryptClientE2ee(m.content, e2eePassphrase)
        return [m._id, dec] as const
      })
    ).then((entries) => {
      if (cancelled) return
      const next: Record<string, { locked: boolean; unlocked: boolean; text: string }> = {}
      entries.forEach(([id, dec]) => {
        next[id] = dec
      })
      setDecryptedMap(next)
    })
    return () => {
      cancelled = true
    }
  }, [communityMessages, supportMessages, e2eePassphrase])

  const getDecryptedMsg = (msg: MessageItem) => {
    if (!isClientE2eeLocked(msg.content)) {
      return { locked: false, unlocked: true, text: msg.content }
    }
    return (
      decryptedMap[msg._id] || {
        locked: true,
        unlocked: false,
        text: '🔒 [Đang giải mã nội dung E2EE...]',
      }
    )
  }

  useEffect(() => {
    if (typeof window === 'undefined') return
    try {
      const savedKey = sessionStorage.getItem('meophim_chat_e2ee_key') || ''
      const savedLock = sessionStorage.getItem('meophim_chat_e2ee_send')
      if (savedKey) {
        setE2eePassphrase(savedKey)
      }
      if (savedLock !== null) {
        setE2eeSendLocked(savedLock === '1')
      }
    } catch (e) {}
  }, [])

  const handleUpdateE2eePassphrase = (val: string) => {
    setE2eePassphrase(val)
    if (typeof window !== 'undefined') {
      try {
        if (val) {
          sessionStorage.setItem('meophim_chat_e2ee_key', val)
        } else {
          sessionStorage.removeItem('meophim_chat_e2ee_key')
        }
      } catch (e) {}
    }
  }

  const handleToggleE2eeSend = () => {
    setE2eeSendLocked((prev) => {
      const next = !prev
      if (typeof window !== 'undefined') {
        try {
          sessionStorage.setItem('meophim_chat_e2ee_send', next ? '1' : '0')
        } catch (e) {}
      }
      return next
    })
  }

  // Tự động điều chỉnh khoảng cách Safe Bottom Offset chống đè lên thanh quảng cáo chân trang hoặc danh sách tập phim trên di động
  const [safeBottomOffset, setSafeBottomOffset] = useState<number>(16)

  useEffect(() => {
    const updateOffset = () => {
      if (typeof window === 'undefined') return
      const isMobile = window.innerWidth < 640
      const isWatchPage =
        router.pathname.includes('/tap-') ||
        Boolean(router.query.episode) ||
        document.querySelector('[data-episode-grid="true"]') !== null
      const baseDefault = isMobile ? (isWatchPage ? 80 : 16) : 28
      const stickyAd =
        document.getElementById('ad-banner-sticky-bottom') ||
        document.querySelector('[data-ad-position="sticky_bottom"]')

      if (stickyAd) {
        const rect = stickyAd.getBoundingClientRect()
        if (rect.height > 0 && rect.bottom > 0 && rect.top < window.innerHeight) {
          const buffer = isMobile ? 24 : 28
          setSafeBottomOffset(Math.max(baseDefault, Math.round(rect.height + buffer)))
          return
        }
      }
      setSafeBottomOffset(baseDefault)
    }

    updateOffset()
    window.addEventListener('resize', updateOffset)
    return () => {
      window.removeEventListener('resize', updateOffset)
    }
  }, [router.pathname, router.query.episode])

  const commListRef = useRef<HTMLDivElement | null>(null)
  const supportListRef = useRef<HTMLDivElement | null>(null)
  const commEndRef = useRef<HTMLDivElement | null>(null)
  const supportEndRef = useRef<HTMLDivElement | null>(null)
  const lastCommMsgIdRef = useRef<string>('')
  const lastSupportMsgIdRef = useRef<string>('')
  const forceScrollCommRef = useRef<boolean>(false)
  const forceScrollSupportRef = useRef<boolean>(false)

  const isNearBottom = (el: HTMLDivElement | null) =>
    !el || el.scrollHeight - el.scrollTop - el.clientHeight < 96

  // Detect current movie info if on /movie/[id]
  const [currentMovie, setCurrentMovie] = useState<{
    id: string
    title: string
    slug: string
    poster: string
  } | null>(null)

  useEffect(() => {
    const isMovieRoute =
      router.pathname.startsWith('/movie/') ||
      router.pathname.startsWith('/xem-phim/') ||
      router.pathname.startsWith('/phim/')
    if (!isMovieRoute) {
      setCurrentMovie(null)
      return
    }
    const rawSlug = router.query.slug || router.query.id
    const movieSlug = (Array.isArray(rawSlug) ? rawSlug[0] : (rawSlug as string))?.trim() || ''
    if (!movieSlug) {
      setCurrentMovie(null)
      return
    }

    const cleanSlug = movieSlug.replace(/-/g, '').toLowerCase()
    const reduxMovie = movieDetailState?.movie
    const reduxMatches = Boolean(
      reduxMovie &&
        (String(reduxMovie.slug || '').trim().toLowerCase() === movieSlug.toLowerCase() ||
          String(reduxMovie._id || '').replace(/-/g, '').toLowerCase() === cleanSlug)
    )

    if (reduxMatches && reduxMovie) {
      const resolvedPoster = cdnImageUrl(
        reduxMovie.poster_url || reduxMovie.thumb_url || (reduxMovie as any).image || ''
      )
      setCurrentMovie({
        id: String(reduxMovie._id || movieSlug),
        title: String(reduxMovie.name || '').trim() || movieSlug,
        slug: String(reduxMovie.slug || movieSlug),
        poster: resolvedPoster,
      })
      return
    }

    // Immediate clean fallback from document.title while fetching canonical movie metadata
    if (typeof document !== 'undefined' && document.title) {
      const cleanTitle = document.title.split('|')[0].trim()
      if (cleanTitle) {
        setCurrentMovie({
          id: movieSlug,
          title: cleanTitle,
          slug: movieSlug,
          poster: '',
        })
      }
    }

    if (!isOpen) return

    const controller = new AbortController()
    fetch(`${baseUrl}/api/movies/${encodeURIComponent(movieSlug)}/`, {
      signal: controller.signal,
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (controller.signal.aborted || !data) return
        const title = String(data.name || '').trim()
        if (!title) return
        const poster = cdnImageUrl(data.poster_url || data.thumb_url || data.image || '')
        setCurrentMovie({
          id: String(data._id || movieSlug),
          title,
          slug: String(data.slug || movieSlug),
          poster,
        })
      })
      .catch(() => {})

    return () => controller.abort()
  }, [router.pathname, router.query.slug, router.query.id, movieDetailState?.movie, isOpen])

  // Cooldown timer countdown
  useEffect(() => {
    if (cooldown <= 0) return
    const timer = setInterval(() => {
      setCooldown((c) => Math.max(0, c - 1))
    }, 1000)
    return () => clearInterval(timer)
  }, [cooldown])

  // Listen to open-chat-widget custom event
  useEffect(() => {
    const handleOpenEvent = (e: any) => {
      setIsOpen(true)
      if (e?.detail?.tab === 'work' || e?.detail?.tab === 'support' || e?.detail?.tab === 'p2p') {
        setActiveTab('work')
      } else if (e?.detail?.tab === 'community') {
        setActiveTab('community')
      }
    }
    window.addEventListener('open-chat-widget', handleOpenEvent)
    return () => window.removeEventListener('open-chat-widget', handleOpenEvent)
  }, [])

  // Polling community messages
  const fetchCommunity = useCallback(async () => {
    try {
      const res = await fetch(`${baseUrl}/api/chat/community/`)
      if (res.ok) {
        const data = await res.json()
        setCommunityMessages(data.results || [])
      }
    } catch (e) {
      // ignore
    }
  }, [])

  // Polling support messages
  const fetchSupport = useCallback(async () => {
    if (!userInfo?.token) return
    try {
      const res = await fetch(`${baseUrl}/api/chat/support/`, {
        headers: { Authorization: `Bearer ${userInfo.token}` },
      })
      if (res.ok) {
        const data = await res.json()
        setSupportMessages(data.results || [])
        const sec = data.security_config || data.security
        if (sec) {
          setSecurityConfig((prev) => ({ ...prev, ...sec }))
        }
      }
    } catch (e) {
      // ignore
    }
  }, [userInfo?.token])

  // Initial & adaptive polling (relaxed to 5000ms, no P2P polling)
  useEffect(() => {
    if (!isOpen) return
    if (activeTab === 'community') {
      fetchCommunity()
      const iv = setInterval(fetchCommunity, 5000)
      return () => clearInterval(iv)
    } else if (activeTab === 'work') {
      fetchSupport()
      const iv = setInterval(fetchSupport, 5000)
      return () => clearInterval(iv)
    }
  }, [isOpen, activeTab, fetchCommunity, fetchSupport])

  // Auto-scroll only when last message ID changes AND user is near bottom (or just sent a message)
  useEffect(() => {
    if (activeTab !== 'community' || communityMessages.length === 0) return
    const lastId = communityMessages[communityMessages.length - 1]?._id || ''
    if (!lastId || lastId === lastCommMsgIdRef.current) return
    const shouldScroll =
      forceScrollCommRef.current ||
      !lastCommMsgIdRef.current ||
      isNearBottom(commListRef.current)
    lastCommMsgIdRef.current = lastId
    forceScrollCommRef.current = false
    if (shouldScroll) {
      commEndRef.current?.scrollIntoView({ behavior: 'smooth' })
    }
  }, [communityMessages, activeTab])

  useEffect(() => {
    if (activeTab !== 'work' || supportMessages.length === 0) return
    const lastId = supportMessages[supportMessages.length - 1]?._id || ''
    if (!lastId || lastId === lastSupportMsgIdRef.current) return
    const shouldScroll =
      forceScrollSupportRef.current ||
      !lastSupportMsgIdRef.current ||
      isNearBottom(supportListRef.current)
    lastSupportMsgIdRef.current = lastId
    forceScrollSupportRef.current = false
    if (shouldScroll) {
      supportEndRef.current?.scrollIntoView({ behavior: 'smooth' })
    }
  }, [supportMessages, activeTab])

  // Post Community
  const handleSendCommunity = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!userInfo?.token) {
      router.push('/login')
      return
    }
    const content = commInput.trim()
    if ((!content && !attachMovie) || sendingComm || cooldown > 0) return

    setSendingComm(true)
    try {
      const bodyPayload: any = { content }
      if (attachMovie && currentMovie) {
        bodyPayload.metadata = {
          type: 'movie_share',
          movie_id: currentMovie.id,
          movie_title: currentMovie.title,
          movie_slug: currentMovie.slug,
          movie_poster: currentMovie.poster,
        }
      }

      const res = await fetch(`${baseUrl}/api/chat/community/post/`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${userInfo.token}`,
        },
        body: JSON.stringify(bodyPayload),
      })
      const data = await res.json()
      if (res.ok && data.message) {
        forceScrollCommRef.current = true
        setCommunityMessages((prev) => [...prev, data.message])
        setCommInput('')
        setAttachMovie(false)
        // If not privileged, apply 10s cooldown
        const isPrivileged = (userInfo as any).tier === 'vip' || (userInfo as any).tier === 'premium' || userInfo.isAdmin
        if (!isPrivileged) {
          setCooldown(10)
        }
      } else {
        alert(data.detail || 'Không thể gửi tin nhắn.')
      }
    } catch (err: any) {
      alert('Lỗi kết nối khi gửi tin nhắn.')
    } finally {
      setSendingComm(false)
    }
  }

  // Post Support
  const handleSendSupport = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!userInfo?.token) return
    const rawContent = supportInput.trim()
    if (!rawContent || sendingSupport) return

    const useClientE2ee = Boolean(
      securityConfig.e2ee_enabled && e2eePassphrase.trim() && e2eeSendLocked
    )

    setSendingSupport(true)
    try {
      const finalContent = useClientE2ee
        ? await encryptClientE2ee(rawContent, e2eePassphrase.trim())
        : rawContent
      const res = await fetch(`${baseUrl}/api/chat/support/post/`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${userInfo.token}`,
        },
        body: JSON.stringify({
          content: finalContent,
          metadata: useClientE2ee ? { e2ee_client: true } : {},
        }),
      })
      const data = await res.json()
      if (res.ok && data.message) {
        forceScrollSupportRef.current = true
        setSupportMessages((prev) => [...prev, data.message])
        setSupportInput('')
      } else {
        alert(data.detail || 'Không thể gửi yêu cầu hỗ trợ.')
      }
    } catch (err) {
      alert('Lỗi kết nối khi gửi hỗ trợ.')
    } finally {
      setSendingSupport(false)
    }
  }

  // Self-Burn Support Thread
  const handleBurnSupportThread = async () => {
    if (!userInfo?.token || burningThread) return
    if (!confirm('Bạn có chắc chắn muốn xóa toàn bộ lịch sử cuộc trò chuyện với BQT không?')) {
      return
    }
    setBurningThread(true)
    try {
      const res = await fetch(`${baseUrl}/api/chat/support/burn/`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${userInfo.token}`,
        },
      })
      const data = await res.json()
      if (res.ok) {
        setSupportMessages([])
      } else {
        alert(data.detail || 'Không thể xóa cuộc trò chuyện.')
      }
    } catch {
      alert('Lỗi kết nối khi xóa cuộc trò chuyện.')
    } finally {
      setBurningThread(false)
    }
  }

  return (
    <>
      {/* Floating Toggle Button */}
      <div
        className="flex fixed bottom-4 right-4 sm:right-7 z-40 transition-all duration-300 ease-out"
        style={safeBottomOffset > 16 ? { bottom: `${safeBottomOffset}px` } : undefined}
      >
        <button
          type="button"
          onClick={() => setIsOpen(!isOpen)}
          aria-label="Mở khung chat"
          className="relative group w-11 h-11 sm:w-14 sm:h-14 rounded-full bg-gradient-to-tr from-amber-500 via-amber-400 to-yellow-300 text-gray-950 font-black shadow-2xl shadow-amber-500/40 hover:scale-110 active:scale-95 transition-all duration-300 border border-amber-300/80 flex items-center justify-center"
        >
          {isOpen ? (
            <FaTimes className="text-lg sm:text-2xl" />
          ) : (
            <>
              <FaComments className="text-lg sm:text-2xl" />
              <span className="absolute -top-0.5 -right-0.5 sm:-top-1 sm:-right-1 w-3 h-3 sm:w-3.5 sm:h-3.5 bg-rose-500 rounded-full border-2 border-black animate-ping" />
              <span className="absolute -top-0.5 -right-0.5 sm:-top-1 sm:-right-1 w-3 h-3 sm:w-3.5 sm:h-3.5 bg-rose-500 rounded-full border-2 border-black" />
            </>
          )}
        </button>
      </div>

      {/* Floating Chat Drawer / Popover */}
      {isOpen && (
        <div
          className="fixed right-3 sm:right-6 w-[94vw] sm:w-[420px] max-w-[440px] h-[580px] max-h-[82vh] bg-[#0C0F1D]/95 border border-amber-500/40 rounded-3xl shadow-2xl shadow-black ring-1 ring-amber-500/20 backdrop-blur-xl z-40 flex flex-col overflow-hidden animate-fadeInUp transition-all duration-300"
          style={{ bottom: `${safeBottomOffset + 60}px` }}
        >
          {/* Header */}
          <div className="bg-gradient-to-r from-[#11162B] via-[#161D38] to-[#11162B] border-b border-amber-500/25 px-4 py-3 flex items-center justify-between">
            {/* 2 Tabs */}
            <div className="flex items-center space-x-1 bg-black/40 p-1 rounded-2xl border border-gray-800">
              <button
                type="button"
                onClick={() => setActiveTab('community')}
                className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-xl text-xs font-black transition-all ${
                  activeTab === 'community'
                    ? 'bg-gradient-to-r from-amber-500 to-amber-600 text-black shadow-md'
                    : 'text-gray-400 hover:text-white'
                }`}
              >
                <FaComments className="text-xs" />
                <span>Cộng Đồng</span>
              </button>
              <button
                type="button"
                onClick={() => setActiveTab('work')}
                className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-xl text-xs font-black transition-all ${
                  activeTab === 'work'
                    ? 'bg-gradient-to-r from-amber-500 to-amber-600 text-black shadow-md'
                    : 'text-gray-400 hover:text-white'
                }`}
              >
                <FaHeadset className="text-xs" />
                <span>HỖ TRỢ BAN QUẢN TRỊ</span>
              </button>
            </div>

            {/* Close Button */}
            <button
              type="button"
              onClick={() => setIsOpen(false)}
              className="text-gray-400 hover:text-white p-2 rounded-xl hover:bg-white/10 transition"
              title="Thu nhỏ chat"
            >
              <FaMinus className="text-xs" />
            </button>
          </div>

          {/* TAB 1: CỘNG ĐỒNG */}
          {activeTab === 'community' && (
            <div className="flex-1 flex flex-col min-h-0">
              {/* Messages Feed */}
              <div ref={commListRef} className="flex-1 overflow-y-auto p-3.5 space-y-3">
                {communityMessages.length === 0 ? (
                  <div className="h-full flex flex-col items-center justify-center text-center p-6 text-gray-500 text-xs">
                    <FaComments className="text-3xl text-amber-500/30 mb-2" />
                    <span>Chào mừng bạn đến với Phòng Chat Cộng Đồng! Hãy là người đầu tiên bắt đầu cuộc trò chuyện.</span>
                  </div>
                ) : (
                  communityMessages.map((msg) => {
                    const isSelf = userInfo && msg.sender?.id === (userInfo as any).id
                    const isAdmin = msg.sender?.role === 'superadmin' || msg.sender?.role === 'admin'
                    const isVip = msg.sender?.tier === 'vip' || msg.sender?.tier === 'premium'
                    const rawSafePoster = sanitizeHttpUrl(msg.metadata?.movie_poster, true)
                    const safeMoviePoster = rawSafePoster ? cdnImageUrl(rawSafePoster) || rawSafePoster : ''
                    const safeMovieSlug = encodeURIComponent(
                      String(msg.metadata?.movie_slug || msg.metadata?.movie_id || '')
                    )

                    return (
                      <div
                        key={msg._id}
                        className={`flex flex-col ${isSelf ? 'items-end' : 'items-start'}`}
                      >
                        {/* Sender info */}
                        <div className="flex items-center space-x-1.5 mb-0.5 text-[10px]">
                          <span
                            className={`font-black ${
                              isAdmin
                                ? 'text-rose-400'
                                : isVip
                                ? 'text-amber-400'
                                : 'text-gray-300'
                            }`}
                          >
                            {msg.sender?.name || msg.sender?.username || 'Thành viên'}
                          </span>
                          {isAdmin && (
                            <span className="bg-rose-500/20 text-rose-400 border border-rose-500/30 font-black px-1 rounded text-[8px] uppercase">
                              ADMIN
                            </span>
                          )}
                          {isVip && !isAdmin && (
                            <span className="bg-amber-400 text-black font-black px-1 rounded text-[8px] uppercase">
                              VIP
                            </span>
                          )}
                          {msg.sender?.account_code && (
                            <span className="font-mono text-gray-500 text-[9px]">
                              {msg.sender.account_code}
                            </span>
                          )}
                          <span className="text-gray-600">
                            {new Date(msg.createdAt).toLocaleTimeString([], {
                              hour: '2-digit',
                              minute: '2-digit',
                            })}
                          </span>
                        </div>

                        {/* Bubble */}
                        <div
                          className={`max-w-[85%] rounded-2xl px-3.5 py-2 text-xs leading-relaxed break-words shadow ${
                            isSelf
                              ? 'bg-gradient-to-r from-amber-500 to-amber-600 text-black font-semibold rounded-tr-none'
                              : 'bg-[#151A2E] text-gray-200 border border-gray-800 rounded-tl-none'
                          }`}
                        >
                          {getDecryptedMsg(msg).text}

                          {/* Movie Share Card */}
                          {msg.metadata && msg.metadata.movie_title && safeMovieSlug && (
                            <Link href={`/movie/${safeMovieSlug}`}>
                              <a
                                target="_blank"
                                rel="noopener noreferrer"
                                className="mt-2 block bg-black/40 border border-amber-500/40 hover:border-amber-400 rounded-xl p-2 transition group"
                              >
                                <div className="flex items-center space-x-2">
                                  {safeMoviePoster && (
                                    <img
                                      src={safeMoviePoster}
                                      alt={msg.metadata.movie_title}
                                      className="w-10 h-14 object-cover rounded-lg border border-amber-500/30 shrink-0"
                                    />
                                  )}
                                  <div className="flex-1 min-w-0 text-left">
                                    <span className="text-[10px] font-black uppercase text-amber-400 flex items-center space-x-1">
                                      <FaFilm className="text-[9px]" />
                                      <span>Đang Cùng Xem</span>
                                    </span>
                                    <p className="text-xs font-bold text-white group-hover:text-amber-300 truncate mt-0.5">
                                      {msg.metadata.movie_title}
                                    </p>
                                    <span className="text-[10px] text-amber-400/90 underline font-semibold mt-1 inline-block">
                                      Xem phim ngay →
                                    </span>
                                  </div>
                                </div>
                              </a>
                            </Link>
                          )}
                        </div>
                      </div>
                    )
                  })
                )}
                <div ref={commEndRef} />
              </div>

              {/* Bottom bar */}
              {!userInfo ? (
                <div className="p-3 bg-black/60 border-t border-gray-800 text-center space-y-1.5">
                  <p className="text-xs text-gray-400">
                    Đăng nhập để tham gia thảo luận cùng hàng ngàn mọt phim
                  </p>
                  <Link href="/login">
                    <a className="inline-block px-4 py-1.5 rounded-xl bg-gradient-to-r from-amber-400 to-amber-600 text-black font-black text-xs">
                      Đăng Nhập Ngay
                    </a>
                  </Link>
                </div>
              ) : (
                <form
                  onSubmit={handleSendCommunity}
                  className="p-2.5 bg-black/60 border-t border-gray-800/80 space-y-1.5"
                >
                  {/* Movie attach button if on movie page */}
                  {currentMovie && (
                    <div className="flex items-center justify-between bg-amber-500/10 border border-amber-500/30 rounded-xl px-2.5 py-1 text-[11px] text-amber-300">
                      <span className="truncate max-w-[240px]">
                        🎬 {attachMovie ? 'Đính kèm: ' : 'Chia sẻ: '}
                        <strong>{currentMovie.title}</strong>
                      </span>
                      <button
                        type="button"
                        onClick={() => setAttachMovie(!attachMovie)}
                        className={`px-2 py-0.5 rounded text-[10px] font-black uppercase ${
                          attachMovie
                            ? 'bg-amber-400 text-black'
                            : 'bg-gray-800 text-gray-300 hover:text-white'
                        }`}
                      >
                        {attachMovie ? 'Hủy' : 'Đính Kèm'}
                      </button>
                    </div>
                  )}

                  <div className="flex items-center space-x-2">
                    <input
                      type="text"
                      value={commInput}
                      onChange={(e) => setCommInput(e.target.value)}
                      placeholder={
                        cooldown > 0
                          ? `Chờ ${cooldown}s để chống spam...`
                          : 'Nhập tin nhắn cộng đồng...'
                      }
                      disabled={sendingComm || cooldown > 0}
                      className="flex-1 bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3.5 py-2 text-xs text-white placeholder-gray-500 focus:outline-none disabled:opacity-50"
                    />
                    <button
                      type="submit"
                      disabled={sendingComm || cooldown > 0 || (!commInput.trim() && !attachMovie)}
                      className="px-4 py-2 rounded-xl bg-gradient-to-r from-amber-400 to-amber-600 text-black font-black text-xs flex items-center space-x-1.5 disabled:opacity-40 hover:brightness-110 transition shadow-md shrink-0"
                    >
                      <FaPaperPlane />
                      <span>{cooldown > 0 ? `${cooldown}s` : 'Gửi'}</span>
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}

          {/* TAB 2: HỖ TRỢ BAN QUẢN TRỊ */}
          {activeTab === 'work' && (
            <div className="flex-1 flex flex-col min-h-0">
              {!userInfo ? (
                <div className="flex-1 flex flex-col items-center justify-center p-6 text-center space-y-3">
                  <FaHeadset className="text-4xl text-amber-500/40" />
                  <p className="text-xs text-gray-300 max-w-xs">
                    Đăng nhập tài khoản để gửi yêu cầu hỗ trợ kỹ thuật hoặc liên hệ trực tiếp với Ban Quản Trị MeoPhim.
                  </p>
                  <Link href="/login">
                    <a className="px-5 py-2 rounded-xl bg-gradient-to-r from-amber-400 to-amber-600 text-black font-black text-xs">
                      Đăng Nhập Để Tiếp Tục
                    </a>
                  </Link>
                </div>
              ) : (
                <div className="flex-1 flex flex-col min-h-0">
                  <div className="px-3 py-1.5 bg-black/40 border-b border-gray-800/60 flex flex-col gap-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => setShowE2eeBar((prev) => !prev)}
                        className={`px-2.5 py-1 rounded-lg text-[10px] font-bold transition flex items-center space-x-1.5 border cursor-pointer ${
                          e2eePassphrase.trim()
                            ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                            : 'bg-gray-900 text-gray-300 border-gray-700 hover:border-amber-500/40 hover:text-amber-300'
                        }`}
                        title="Thiết lập khóa mã hóa đầu-cuối (E2EE)"
                      >
                        {e2eePassphrase.trim() ? (
                          <FaLock className="text-[9px] text-emerald-400" />
                        ) : (
                          <FaKey className="text-[9px] text-amber-400" />
                        )}
                        <span>
                          {e2eePassphrase.trim()
                            ? e2eeSendLocked
                              ? 'E2EE: Đang Mã Hóa'
                              : 'E2EE: Chỉ Giải Mã'
                            : 'Khóa Mật Mã E2EE'}
                        </span>
                      </button>

                      {securityConfig.allow_user_burn && supportMessages.length > 0 && (
                        <button
                          type="button"
                          onClick={handleBurnSupportThread}
                          disabled={burningThread}
                          className="px-2.5 py-1 rounded-lg text-[10px] font-bold bg-rose-500/15 hover:bg-rose-500/30 text-rose-300 border border-rose-500/30 transition flex items-center space-x-1 cursor-pointer"
                          title="Xóa lịch sử trò chuyện"
                        >
                          <FaFireAlt className="text-[8px]" />
                          <span>{burningThread ? 'Đang xóa...' : 'Xóa Cuộc Trò Chuyện'}</span>
                        </button>
                      )}
                    </div>

                    {showE2eeBar && (
                      <div className="p-2 rounded-xl bg-gray-950/90 border border-amber-500/30 space-y-1.5 text-[11px]">
                        <div className="flex items-center space-x-1.5">
                          <FaKey className="text-amber-400 shrink-0 text-xs" />
                          <input
                            type="password"
                            value={e2eePassphrase}
                            onChange={(e) => handleUpdateE2eePassphrase(e.target.value)}
                            placeholder="Nhập khóa mật mã E2EE chung với Admin..."
                            className="flex-1 bg-gray-900 border border-gray-800 focus:border-amber-500 rounded-lg px-2.5 py-1 text-[11px] text-white placeholder-gray-500 focus:outline-none"
                          />
                          {e2eePassphrase && (
                            <button
                              type="button"
                              onClick={() => handleUpdateE2eePassphrase('')}
                              className="px-2 py-1 rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-300 text-[10px] font-bold"
                            >
                              Xóa
                            </button>
                          )}
                        </div>
                        <div className="flex items-center justify-between text-[10px] text-gray-400">
                          <span>Tự động giải mã tin nhắn E2EE_LOCK::v1</span>
                          <button
                            type="button"
                            onClick={handleToggleE2eeSend}
                            className={`flex items-center space-x-1 px-2 py-0.5 rounded font-bold border ${
                              e2eeSendLocked
                                ? 'bg-amber-500/20 text-amber-300 border-amber-500/40'
                                : 'bg-gray-900 text-gray-400 border-gray-800'
                            }`}
                          >
                            {e2eeSendLocked ? <FaLock className="text-[8px]" /> : <FaUnlock className="text-[8px]" />}
                            <span>{e2eeSendLocked ? 'Gửi mã hóa: BẬT' : 'Gửi mã hóa: TẮT'}</span>
                          </button>
                        </div>
                      </div>
                    )}
                  </div>

                  <div ref={supportListRef} className="flex-1 overflow-y-auto p-3.5 space-y-3">
                    {supportMessages.length === 0 ? (
                      <div className="h-44 flex items-center justify-center text-xs text-gray-400 text-center px-6">
                        Gửi tin nhắn bên dưới để liên hệ trực tiếp với Ban Quản Trị MeoPhim.
                      </div>
                    ) : (
                      supportMessages.map((msg) => {
                        const isStaff = msg.is_staff_reply
                        const dec = getDecryptedMsg(msg)
                        return (
                          <div
                            key={msg._id}
                            className={`flex flex-col ${isStaff ? 'items-start' : 'items-end'}`}
                          >
                            <div className="flex items-center space-x-1 text-[10px] text-gray-400 mb-0.5">
                              {isStaff ? (
                                <span className="text-amber-400 font-bold flex items-center space-x-1">
                                  <FaShieldAlt className="text-[9px]" />
                                  <span>BQT MeoPhim</span>
                                </span>
                              ) : (
                                <span>Bạn</span>
                              )}
                              <span>·</span>
                              <span>
                                {new Date(msg.createdAt).toLocaleTimeString([], {
                                  hour: '2-digit',
                                  minute: '2-digit',
                                })}
                              </span>
                            </div>
                            <div
                              className={`max-w-[85%] rounded-2xl px-3.5 py-2 text-xs leading-relaxed break-words shadow ${
                                isStaff
                                  ? 'bg-gradient-to-r from-amber-500 to-amber-600 text-black font-semibold rounded-tl-none'
                                  : 'bg-[#18223C] text-gray-100 border border-amber-500/30 rounded-tr-none'
                              }`}
                            >
                              {dec.text}
                            </div>
                          </div>
                        )
                      })
                    )}
                    <div ref={supportEndRef} />
                  </div>

                  {/* Support Input Form */}
                  <form
                    onSubmit={handleSendSupport}
                    className="p-2.5 bg-black/60 border-t border-gray-800/80 flex items-center space-x-2"
                  >
                    <input
                      type="text"
                      value={supportInput}
                      onChange={(e) => setSupportInput(e.target.value)}
                      placeholder="Nhập nội dung trao đổi với Ban Quản Trị..."
                      disabled={sendingSupport}
                      className="flex-1 bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3.5 py-2 text-xs text-white placeholder-gray-500 focus:outline-none"
                    />
                    <button
                      type="submit"
                      disabled={sendingSupport || !supportInput.trim()}
                      className="px-4 py-2 rounded-xl bg-gradient-to-r from-amber-400 to-amber-600 text-black font-black text-xs flex items-center space-x-1.5 disabled:opacity-40 hover:brightness-110 transition shadow-md shrink-0 cursor-pointer"
                    >
                      <FaPaperPlane />
                      <span>Gửi</span>
                    </button>
                  </form>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </>
  )
}

export default ChatWidget
