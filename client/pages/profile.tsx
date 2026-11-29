import React, { FunctionComponent, useCallback, useEffect, useRef, useState } from 'react'
import { cdnAssetUrl } from 'lib/cdn'
import { useSelector } from 'react-redux'
import { useRouter } from 'next/router'
import Link from 'next/link'
import {
    FaClock,
    FaEdit,
    FaExclamationTriangle,
    FaQrcode,
    FaSyncAlt,
    FaUndo,
} from 'react-icons/fa'
import {
    ActivityIcon,
    BookmarkIcon,
    CalendarIcon,
    CameraIcon,
    CheckIcon,
    CoinsIcon,
    CopyIcon,
    CrownIcon,
    ExternalLinkIcon,
    FilmIcon,
    HistoryIcon,
    LockIcon,
    LogOutIcon,
    MailIcon,
    MessageSquareIcon,
    PlayIcon,
    SettingsIcon,
    SpinnerIcon,
    StarIcon,
    TrashIcon,
    TvIcon,
    UserIcon,
    XIcon,
} from 'components/core/Icons'
import { ReduxState } from 'store'
import { useAppDispatch } from 'hooks'
import { logout, userLoginSlice } from 'reducers/user'
import { Meta } from 'components/shared'
import { copyTextToClipboard } from 'components/movie/MovieHoverContext'
import { baseUrl, imageUrl, sanitizeHttpUrl } from 'utils'

type ProfileTab = 'overview' | 'bookmarks' | 'history' | 'comments' | 'vip' | 'settings'

const DEFAULT_VIP_PACKAGES = [
    {
        id: 'vip_1m',
        name: 'Gói VIP 1 Tháng',
        price_tokens: 50,
        price_vnd: 50000,
        badge: 'Cơ Bản',
        features: [
            'Tắt 100% mọi loại quảng cáo (Banner & Video)',
            'Xem phim Full HD không giới hạn',
            'Huy hiệu VIP bên cạnh tài khoản',
        ],
    },
    {
        id: 'vip_3m',
        name: 'Gói VIP 3 Tháng',
        price_tokens: 120,
        price_vnd: 120000,
        badge: 'Tiết Kiệm 20%',
        features: [
            'Tiết kiệm 20% so với từng tháng',
            'Tắt toàn bộ quảng cáo trọn vẹn 90 ngày',
            'Ưu tiên băng thông máy chủ xem cực mượt',
        ],
    },
    {
        id: 'vip_1y',
        name: 'Gói VIP 1 Năm',
        price_tokens: 450,
        price_vnd: 450000,
        badge: 'Phổ Biến Nhất',
        features: [
            'Tiết kiệm 25% chi phí (chỉ 37k/tháng)',
            'Mở khóa toàn bộ đặc quyền VIP cả năm',
            'Hỗ trợ ưu tiên kỹ thuật 24/7',
        ],
    },
    {
        id: 'vip_life',
        name: 'Gói VIP Vĩnh Viễn',
        price_tokens: 999,
        price_vnd: 999000,
        badge: 'Đẳng Cấp Nhất',
        features: [
            'Sở hữu trọn đời không bao giờ hết hạn',
            'Được xem trước các phim chiếu rạp mới nhất',
            'Huy hiệu Vàng VIP Diamond danh giá',
        ],
    },
]

const ROYAL_AVATARS = [
    '/branding/meo-avatar.webp',
    'https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=250&q=80',
    'https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?auto=format&fit=crop&w=250&q=80',
    'https://images.unsplash.com/photo-1517841905240-472988babdf9?auto=format&fit=crop&w=250&q=80',
    'https://images.unsplash.com/photo-1535713875002-d1d0cf377fde?auto=format&fit=crop&w=250&q=80',
]

const formatAvatarUrl = (url?: string) => {
    const fallback = cdnAssetUrl('/branding/meo-avatar.webp')
    if (!url || !url.trim()) return fallback
    const resolved = imageUrl(url)
    return !resolved || resolved.includes('data:image/svg') ? fallback : resolved
}

const formatDuration = (sec: number) => {
    const s = Math.max(0, Math.floor(sec || 0))
    const m = Math.floor(s / 60)
    const r = s % 60
    return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
}

const formatDateVi = (value?: string | number | Date | null) => {
    if (!value) return '—'
    const parsed = new Date(value)
    return !isNaN(parsed.getTime()) ? parsed.toLocaleDateString('vi-VN') : '—'
}

const GLASS_CARD_CLASS =
    'rounded-2xl bg-white/[0.03] backdrop-blur-xl border border-white/[0.08] p-6'

const GLASS_INPUT_CLASS =
    'h-11 w-full rounded-xl bg-black/40 border border-white/10 px-3.5 text-sm text-white placeholder:text-white/35 focus:border-[#ff5e1a] focus:ring-2 focus:ring-[#ff5e1a]/20 outline-none transition-all [&:-webkit-autofill]:[-webkit-box-shadow:0_0_0_1000px_#121216_inset] [&:-webkit-autofill]:[-webkit-text-fill-color:#ffffff]'

const PRIMARY_BTN_CLASS =
    'bg-gradient-to-r from-[#ff6a00] to-[#ff3d00] hover:brightness-110 active:scale-[0.99] text-white font-semibold shadow-lg shadow-[#ff5e1a]/25 transition-all'

const ProfilePage: FunctionComponent = () => {
    const router = useRouter()
    const dispatch = useAppDispatch()
    const userLogin = useSelector((state: ReduxState) => state.userLogin)
    const { userInfo } = userLogin
    const isRehydrated = Boolean((userLogin as any)?._persist?.rehydrated)
    const token = userInfo?.token || ''

    const [mounted, setMounted] = useState(false)
    const [activeTab, setActiveTab] = useState<ProfileTab>('overview')
    const [loading, setLoading] = useState(true)
    const [dashboard, setDashboard] = useState<any>({
        user: null,
        bookmarks: [],
        history: [],
        comments: [],
    })

    // Bookmark filter: all | movie | series
    const [bookmarkFilter, setBookmarkFilter] = useState<'all' | 'movie' | 'series'>('all')

    // Edit comment state
    const [editingCommentId, setEditingCommentId] = useState<string | null>(null)
    const [editCommentText, setEditCommentText] = useState('')
    const [editCommentRating, setEditCommentRating] = useState(5)

    // Settings form state
    const [name, setName] = useState('')
    const [email, setEmail] = useState('')
    const [password, setPassword] = useState('')
    const [confirmPassword, setConfirmPassword] = useState('')
    const [avatarUrl, setAvatarUrl] = useState('')
    const [previousAvatarUrl, setPreviousAvatarUrl] = useState('')
    const [settingsMsg, setSettingsMsg] = useState<{ type: 'success' | 'error'; text: string } | null>(
        null
    )
    const [savingSettings, setSavingSettings] = useState(false)

    // Ví Token & Gói VIP state
    const [walletData, setWalletData] = useState<any>(null)
    const [depositAmount, setDepositAmount] = useState(50000)
    const [depositOrder, setDepositOrder] = useState<any>(null)
    const [depositLoading, setDepositLoading] = useState(false)
    const [buyingVip, setBuyingVip] = useState(false)
    const [vipMsg, setVipMsg] = useState<{ type: 'success' | 'error'; text: string } | null>(null)
    const [copiedMemo, setCopiedMemo] = useState(false)
    const [depositMethod, setDepositMethod] = useState<'bank' | 'crypto'>('bank')
    const [cryptoAmount, setCryptoAmount] = useState(5)
    const [cryptoTxid, setCryptoTxid] = useState('')
    const [copiedAddress, setCopiedAddress] = useState(false)

    const userInfoRef = useRef(userInfo)
    userInfoRef.current = userInfo
    const formDirtyRef = useRef(false)
    const hasLoadedFormRef = useRef(false)
    const memoTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const addrTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const isMountedRef = useRef(true)

    useEffect(() => {
        setMounted(true)
        isMountedRef.current = true
        return () => {
            isMountedRef.current = false
            if (memoTimerRef.current) clearTimeout(memoTimerRef.current)
            if (addrTimerRef.current) clearTimeout(addrTimerRef.current)
        }
    }, [])

    const handleCopyMemo = async (text?: string) => {
        if (!text) return
        const ok = await copyTextToClipboard(text)
        if (!ok || !isMountedRef.current) return
        setCopiedMemo(true)
        if (memoTimerRef.current) clearTimeout(memoTimerRef.current)
        memoTimerRef.current = setTimeout(() => {
            setCopiedMemo(false)
            memoTimerRef.current = null
        }, 2000)
    }

    const handleCopyAddress = async (text?: string) => {
        if (!text) return
        const ok = await copyTextToClipboard(text)
        if (!ok || !isMountedRef.current) return
        setCopiedAddress(true)
        if (addrTimerRef.current) clearTimeout(addrTimerRef.current)
        addrTimerRef.current = setTimeout(() => {
            setCopiedAddress(false)
            addrTimerRef.current = null
        }, 2000)
    }

    // Sync activeTab with URL query ?tab=
    useEffect(() => {
        if (!router.isReady) return
        const rawTab = Array.isArray(router.query.tab) ? router.query.tab[0] : router.query.tab
        const validTabs: ProfileTab[] = [
            'overview',
            'bookmarks',
            'history',
            'comments',
            'vip',
            'settings',
        ]
        if (rawTab && validTabs.includes(rawTab as ProfileTab)) {
            setActiveTab(rawTab as ProfileTab)
        } else {
            setActiveTab('overview')
        }
    }, [router.isReady, router.query.tab])

    const handleSwitchTab = (tab: ProfileTab) => {
        setActiveTab(tab)
        router.push(`/profile?tab=${tab}`, undefined, { shallow: true })
    }

    const fetchWalletData = useCallback(
        async (signal?: AbortSignal) => {
            if (!token) return
            try {
                const res = await fetch(`${baseUrl}/api/users/wallet/`, {
                    headers: { Authorization: `Bearer ${token}` },
                    signal,
                })
                if (signal?.aborted) return
                if (res.ok) {
                    const data = await res.json()
                    if (signal?.aborted) return
                    setWalletData(data)
                }
            } catch (e: any) {
                if (e?.name === 'AbortError') return
            }
        },
        [token]
    )

    const handleCreateDeposit = async (amt?: number) => {
        if (depositLoading) return
        const finalAmt = amt || depositAmount
        if (!token || finalAmt < 10000) return
        setDepositLoading(true)
        setVipMsg(null)
        try {
            const res = await fetch(`${baseUrl}/api/users/wallet/deposit/`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${token}`,
                },
                body: JSON.stringify({ amount_vnd: finalAmt }),
            })
            const data = await res.json()
            if (res.ok && data.order) {
                setDepositOrder(data.order)
                fetchWalletData()
            } else {
                setVipMsg({ type: 'error', text: data.detail || 'Không thể tạo mã nạp lúc này.' })
            }
        } catch (e: any) {
            setVipMsg({ type: 'error', text: 'Lỗi kết nối khi tạo mã nạp token.' })
        } finally {
            setDepositLoading(false)
        }
    }

    const handleCreateCryptoDeposit = async (e: React.FormEvent) => {
        e.preventDefault()
        if (depositLoading) return
        if (!token || !cryptoTxid.trim()) {
            setVipMsg({
                type: 'error',
                text: 'Vui lòng nhập mã băm giao dịch (TXID) từ ví Crypto / Trust Wallet.',
            })
            return
        }
        if (cryptoAmount < 1) {
            setVipMsg({ type: 'error', text: 'Số lượng nạp tối thiểu là 1 USDT.' })
            return
        }
        setDepositLoading(true)
        setVipMsg(null)
        try {
            const res = await fetch(`${baseUrl}/api/users/wallet/deposit/`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${token}`,
                },
                body: JSON.stringify({
                    payment_method: 'crypto',
                    amount_crypto: cryptoAmount,
                    crypto_network: walletData?.crypto_info?.network || 'USDT (BEP-20)',
                    txid: cryptoTxid.trim(),
                }),
            })
            const data = await res.json()
            if (res.ok) {
                setVipMsg({
                    type: 'success',
                    text:
                        data.detail ||
                        'Đã gửi lệnh nạp USDT thành công! BQT sẽ xác minh Blockchain và duyệt Token.',
                })
                setCryptoTxid('')
                fetchWalletData()
            } else {
                setVipMsg({ type: 'error', text: data.detail || 'Không thể tạo đơn nạp crypto.' })
            }
        } catch (e) {
            setVipMsg({ type: 'error', text: 'Lỗi kết nối khi gửi đơn nạp crypto.' })
        } finally {
            setDepositLoading(false)
        }
    }

    const fetchDashboardData = useCallback(
        async (signal?: AbortSignal) => {
            if (!token) return
            setLoading(true)
            try {
                const res = await fetch(`${baseUrl}/api/users/dashboard/`, {
                    headers: {
                        Authorization: `Bearer ${token}`,
                    },
                    signal,
                })
                if (signal?.aborted) return
                if (res.ok) {
                    const data = await res.json()
                    if (signal?.aborted) return
                    setDashboard(data)
                    if (!hasLoadedFormRef.current || !formDirtyRef.current) {
                        setName(data.user?.name || userInfoRef.current?.name || '')
                        setEmail(data.user?.email || userInfoRef.current?.email || '')
                        hasLoadedFormRef.current = true
                    }
                    setAvatarUrl(data.user?.avatar_url || ROYAL_AVATARS[0])
                    setPreviousAvatarUrl(data.user?.previous_avatar_url || '')
                }
            } catch (err: any) {
                if (err?.name === 'AbortError') return
                console.error('Error loading user dashboard:', err)
            } finally {
                if (!signal?.aborted) {
                    setLoading(false)
                }
            }
        },
        [token]
    )

    const handleBuyVip = async (packageId: string) => {
        if (!token) return
        setBuyingVip(true)
        setVipMsg(null)
        try {
            const res = await fetch(`${baseUrl}/api/users/wallet/buy-vip/`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${token}`,
                },
                body: JSON.stringify({ package_id: packageId }),
            })
            const data = await res.json()
            if (res.ok) {
                setVipMsg({ type: 'success', text: data.detail || 'Kích hoạt gói VIP thành công!' })
                fetchWalletData()
                fetchDashboardData()
            } else {
                setVipMsg({ type: 'error', text: data.detail || 'Không thể mua gói VIP lúc này.' })
            }
        } catch (e) {
            setVipMsg({ type: 'error', text: 'Lỗi kết nối khi mua gói VIP.' })
        } finally {
            setBuyingVip(false)
        }
    }

    // Reset form dirty tracking when auth token changes
    useEffect(() => {
        hasLoadedFormRef.current = false
        formDirtyRef.current = false
    }, [token])

    // Auth redirect ONLY after client mount + redux-persist rehydration
    useEffect(() => {
        if (mounted && isRehydrated && !token) {
            router.push('/login?redirect=/profile')
        }
    }, [mounted, isRehydrated, token, router])

    // Data fetch effect decoupled from router & userInfo reference mutations
    useEffect(() => {
        if (!mounted || !isRehydrated || !token) return
        const controller = new AbortController()
        fetchDashboardData(controller.signal)
        fetchWalletData(controller.signal)
        return () => {
            controller.abort()
        }
    }, [mounted, isRehydrated, token, fetchDashboardData, fetchWalletData])

    const handleLogout = async () => {
        try {
            await fetch(`${baseUrl}/api/users/logout/`, {
                method: 'POST',
                credentials: 'include',
                headers: userInfo?.token ? { Authorization: `Bearer ${userInfo.token}` } : {},
            })
        } catch (err) {
            // ignore
        }
        if (typeof window !== 'undefined') {
            try {
                localStorage.removeItem('userInfo')
                localStorage.removeItem('token')
            } catch (e) {}
        }
        dispatch(logout())
        router.push('/phimhay')
    }

    const handleRemoveBookmark = async (movieId: string) => {
        if (!userInfo?.token) return
        try {
            const res = await fetch(`${baseUrl}/api/users/bookmarks/${movieId}/`, {
                method: 'POST',
                headers: {
                    Authorization: `Bearer ${userInfo.token}`,
                },
            })
            if (res.ok) {
                fetchDashboardData()
            }
        } catch (err) {
            console.error(err)
        }
    }

    const handleSaveCommentEdit = async (reviewId: string) => {
        if (!userInfo?.token) return
        try {
            const res = await fetch(`${baseUrl}/api/users/comments/${reviewId}/`, {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${userInfo.token}`,
                },
                body: JSON.stringify({
                    rating: editCommentRating,
                    comment: editCommentText,
                }),
            })
            if (res.ok) {
                setEditingCommentId(null)
                fetchDashboardData()
            }
        } catch (err) {
            console.error(err)
        }
    }

    const handleDeleteMyComment = async (reviewId: string) => {
        if (!userInfo?.token) return
        if (!window.confirm('Bạn có chắc muốn xóa bình luận này không?')) return
        try {
            const res = await fetch(`${baseUrl}/api/users/comments/${reviewId}/`, {
                method: 'DELETE',
                headers: {
                    Authorization: `Bearer ${userInfo.token}`,
                },
            })
            if (res.ok) {
                fetchDashboardData()
            }
        } catch (err) {
            console.error(err)
        }
    }

    const handleDeleteHistoryItem = async (historyId: string) => {
        if (!userInfo?.token) return
        try {
            const res = await fetch(`${baseUrl}/api/users/history/${historyId}/delete/`, {
                method: 'DELETE',
                headers: {
                    Authorization: `Bearer ${userInfo.token}`,
                },
            })
            if (res.ok) {
                setDashboard((prev: any) => ({
                    ...prev,
                    history: (prev.history || []).filter((h: any) => h._id !== historyId),
                }))
            }
        } catch (err) {
            console.error(err)
        }
    }

    const handleClearAllHistory = async () => {
        if (!userInfo?.token) return
        if (!window.confirm('Bạn có chắc chắn muốn xóa toàn bộ lịch sử xem không?')) return
        try {
            const res = await fetch(`${baseUrl}/api/users/history/clear/`, {
                method: 'DELETE',
                headers: {
                    Authorization: `Bearer ${userInfo.token}`,
                },
            })
            if (res.ok) {
                setDashboard((prev: any) => ({
                    ...prev,
                    history: [],
                }))
            }
        } catch (err) {
            console.error(err)
        }
    }

    const syncReduxUser = useCallback(
        (patch: Record<string, any>) => {
            if (!userInfo) return
            const nextUser = {
                ...userInfo,
                ...patch,
                token: patch?.token || userInfo.token,
            }
            dispatch(userLoginSlice.actions.loginSuccess(nextUser as any))
            if (typeof window !== 'undefined') {
                try {
                    localStorage.setItem('userInfo', JSON.stringify(nextUser))
                } catch (e) {}
            }
        },
        [dispatch, userInfo]
    )

    const handleUpdateSettings = async (e: React.FormEvent) => {
        e.preventDefault()
        setSettingsMsg(null)
        if (password && password !== confirmPassword) {
            setSettingsMsg({ type: 'error', text: 'Mật khẩu xác nhận không khớp!' })
            return
        }
        if (!userInfo?.token) return

        setSavingSettings(true)
        try {
            const res = await fetch(`${baseUrl}/api/users/profile/update/`, {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${userInfo.token}`,
                },
                body: JSON.stringify({
                    name,
                    email,
                    password,
                    avatar_url: avatarUrl,
                }),
            })
            const data = await res.json().catch(() => ({}))
            if (res.ok) {
                formDirtyRef.current = false
                syncReduxUser({
                    ...data,
                    name: data.name || name,
                    email: data.email || email,
                    avatar_url: data.avatar_url || avatarUrl,
                })
                setPassword('')
                setConfirmPassword('')
                setSettingsMsg({
                    type: 'success',
                    text: 'Đã cập nhật thông tin tài khoản thành công!',
                })
                fetchDashboardData()
            } else {
                setSettingsMsg({
                    type: 'error',
                    text: data?.detail || 'Có lỗi xảy ra khi cập nhật tài khoản.',
                })
            }
        } catch (err) {
            setSettingsMsg({ type: 'error', text: 'Không thể kết nối máy chủ.' })
        } finally {
            setSavingSettings(false)
        }
    }

    const handleRestoreProfileAvatar = async () => {
        if (!userInfo?.token || !previousAvatarUrl) return
        setSavingSettings(true)
        setSettingsMsg(null)
        try {
            const res = await fetch(`${baseUrl}/api/users/profile/update/`, {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${userInfo.token}`,
                },
                body: JSON.stringify({ avatar_action: 'restore' }),
            })
            const data = await res.json()
            if (res.ok) {
                const newAvatar = data.avatar_url || ROYAL_AVATARS[0]
                setAvatarUrl(newAvatar)
                setPreviousAvatarUrl(data.previous_avatar_url || '')
                syncReduxUser({
                    avatar_url: newAvatar,
                    previous_avatar_url: data.previous_avatar_url || '',
                })
                setSettingsMsg({ type: 'success', text: 'Đã khôi phục avatar cũ thành công!' })
                fetchDashboardData()
            } else {
                setSettingsMsg({ type: 'error', text: data.detail || 'Không thể khôi phục avatar.' })
            }
        } catch (err) {
            setSettingsMsg({ type: 'error', text: 'Lỗi kết nối khi khôi phục avatar.' })
        } finally {
            setSavingSettings(false)
        }
    }

    const handleResetDefaultProfileAvatar = async () => {
        if (!userInfo?.token) return
        if (!window.confirm('Khôi phục về avatar mặc định của hệ thống?')) return
        setSavingSettings(true)
        setSettingsMsg(null)
        try {
            const res = await fetch(`${baseUrl}/api/users/profile/update/`, {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${userInfo.token}`,
                },
                body: JSON.stringify({ avatar_action: 'reset_default' }),
            })
            const data = await res.json()
            if (res.ok) {
                setAvatarUrl(ROYAL_AVATARS[0])
                setPreviousAvatarUrl(data.previous_avatar_url || '')
                syncReduxUser({
                    avatar_url: ROYAL_AVATARS[0],
                    previous_avatar_url: data.previous_avatar_url || '',
                })
                setSettingsMsg({ type: 'success', text: 'Đã đưa về avatar mặc định!' })
                fetchDashboardData()
            } else {
                setSettingsMsg({ type: 'error', text: data.detail || 'Không thể đặt lại avatar.' })
            }
        } catch (err) {
            setSettingsMsg({ type: 'error', text: 'Lỗi kết nối khi đặt lại avatar.' })
        } finally {
            setSavingSettings(false)
        }
    }

    const handleSelectPresetAvatar = async (av: string) => {
        setAvatarUrl(av)
        if (!userInfo?.token) return
        try {
            const res = await fetch(`${baseUrl}/api/users/profile/update/`, {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${userInfo.token}`,
                },
                body: JSON.stringify({ avatar_url: av }),
            })
            const data = await res.json().catch(() => ({}))
            if (res.ok) {
                const newAv = data.avatar_url || av
                setAvatarUrl(newAv)
                if (data.previous_avatar_url !== undefined) {
                    setPreviousAvatarUrl(data.previous_avatar_url || '')
                }
                syncReduxUser({
                    avatar_url: newAv,
                    previous_avatar_url: data.previous_avatar_url || previousAvatarUrl,
                })
                fetchDashboardData()
            }
        } catch (err) {}
    }

    const resolvePoster = (url: string) => {
        return imageUrl(url)
    }

    if (!mounted || !isRehydrated || !userInfo?.token) {
        return <div className="min-h-screen w-full bg-[#09090b]" />
    }

    const profileUser = dashboard.user || userInfo
    const isVip =
        profileUser.tier === 'vip' || profileUser.tier === 'premium' || profileUser.isAdmin
    const joinedDate = formatDateVi(profileUser.date_joined)
    const isInitialLoading = loading && !dashboard.user

    const filteredBookmarks = (dashboard.bookmarks || []).filter((b: any) => {
        if (bookmarkFilter === 'movie') return b.isMovie
        if (bookmarkFilter === 'series') return !b.isMovie
        return true
    })

    const getNavItemClass = (tab: ProfileTab) =>
        `w-full flex items-center justify-between gap-2.5 px-3 py-2.5 text-[13px] transition-all cursor-pointer ${
            activeTab === tab
                ? 'bg-gradient-to-r from-[#ff5e1a]/20 to-transparent text-[#ff6a00] border-l-2 border-[#ff5e1a] font-medium rounded-r-xl rounded-l-[2px]'
                : 'text-white/70 hover:text-white hover:bg-white/[0.05] font-normal rounded-xl border-l-2 border-transparent'
        }`

    const getNavBadgeClass = (tab: ProfileTab) =>
        `text-[11px] px-2 py-0.5 rounded-full font-medium tabular-nums shrink-0 ${
            activeTab === tab
                ? 'bg-[#ff5e1a]/15 text-[#ff6a00]'
                : 'bg-white/[0.06] text-white/60'
        }`

    const getFilterPillClass = (active: boolean) =>
        `inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border transition-all cursor-pointer ${
            active
                ? 'bg-[#ff5e1a]/15 text-[#ff6a00] border-[#ff5e1a]/30'
                : 'bg-white/[0.04] text-white/65 hover:text-white border-white/[0.07]'
        }`

    return (
        <div className="relative min-h-screen w-full bg-[#09090b] overflow-hidden">
            <Meta title={`Hồ sơ cá nhân: ${profileUser.name} | MeoPhim`} />

            {/* Ambient Cinematic Glass Glow */}
            <div
                aria-hidden="true"
                className="pointer-events-none select-none absolute -top-28 -left-28 w-[520px] h-[520px] rounded-full bg-[#ff5e1a]/[0.07] blur-[140px]"
            />

            <div className="relative z-10 max-w-6xl mx-auto px-4 sm:px-6 pt-24 pb-16">
                <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
                    {/* LEFT SIDEBAR */}
                    <aside className="lg:col-span-4 xl:col-span-3 space-y-4">
                        {/* Profile Identity Card */}
                        <div className="rounded-2xl bg-white/[0.03] backdrop-blur-xl border border-white/[0.08] p-6 text-center">
                            <div className="w-20 h-20 mx-auto relative group">
                                <img
                                    src={formatAvatarUrl(avatarUrl || profileUser.avatar_url)}
                                    alt={profileUser.name}
                                    referrerPolicy="no-referrer"
                                    className="w-20 h-20 rounded-full object-cover bg-[#141419] ring-2 ring-[#ff5e1a]/70 ring-offset-4 ring-offset-[#09090b]"
                                    onError={(e) => {
                                        e.currentTarget.onerror = null
                                        e.currentTarget.src = ROYAL_AVATARS[0]
                                    }}
                                />
                                <button
                                    type="button"
                                    onClick={() => handleSwitchTab('settings')}
                                    aria-label="Đổi ảnh đại diện"
                                    title="Đổi ảnh đại diện"
                                    className="absolute -bottom-0.5 -right-0.5 w-7 h-7 rounded-full bg-[#18181f]/95 hover:bg-[#ff5e1a] border border-white/20 text-white flex items-center justify-center shadow-lg opacity-0 group-hover:opacity-100 focus:opacity-100 transition-all cursor-pointer"
                                >
                                    <CameraIcon size={13} />
                                </button>
                            </div>

                            <h2 className="mt-4 text-base font-semibold text-white truncate">
                                {profileUser.name}
                            </h2>
                            <p className="text-xs text-white/50 mt-0.5 truncate">
                                {profileUser.email}
                            </p>

                            {isVip ? (
                                <div className="mt-3.5 inline-flex items-center gap-1.5 bg-gradient-to-r from-amber-500/20 to-orange-500/20 border border-amber-500/30 text-amber-400 text-xs font-medium px-3 py-1 rounded-full">
                                    <CrownIcon size={13} />
                                    <span>Hội Viên VIP</span>
                                </div>
                            ) : (
                                <div className="mt-3.5 inline-flex items-center gap-1.5 bg-white/[0.05] border border-white/[0.1] text-white/75 text-xs font-medium px-3 py-1 rounded-full">
                                    <CrownIcon size={13} className="text-white/45" />
                                    <span>Hội Viên Tiêu Chuẩn</span>
                                </div>
                            )}
                        </div>

                        {/* Navigation Menu */}
                        <nav
                            aria-label="Điều hướng hồ sơ cá nhân"
                            className="rounded-2xl bg-white/[0.03] backdrop-blur-xl border border-white/[0.08] p-2.5 space-y-1"
                        >
                            <button
                                type="button"
                                onClick={() => handleSwitchTab('overview')}
                                aria-current={activeTab === 'overview' ? 'page' : undefined}
                                className={getNavItemClass('overview')}
                            >
                                <span className="flex items-center gap-2.5 min-w-0">
                                    <UserIcon size={17} className="shrink-0" />
                                    <span className="truncate">Tổng quan</span>
                                </span>
                            </button>

                            <button
                                type="button"
                                onClick={() => handleSwitchTab('bookmarks')}
                                aria-current={activeTab === 'bookmarks' ? 'page' : undefined}
                                className={getNavItemClass('bookmarks')}
                            >
                                <span className="flex items-center gap-2.5 min-w-0">
                                    <BookmarkIcon size={17} className="shrink-0" />
                                    <span className="truncate">Tủ phim yêu thích</span>
                                </span>
                                <span className={getNavBadgeClass('bookmarks')}>
                                    {dashboard.bookmarks?.length || 0}
                                </span>
                            </button>

                            <button
                                type="button"
                                onClick={() => handleSwitchTab('history')}
                                aria-current={activeTab === 'history' ? 'page' : undefined}
                                className={getNavItemClass('history')}
                            >
                                <span className="flex items-center gap-2.5 min-w-0">
                                    <HistoryIcon size={17} className="shrink-0" />
                                    <span className="truncate">Lịch sử xem</span>
                                </span>
                                <span className={getNavBadgeClass('history')}>
                                    {dashboard.history?.length || 0}
                                </span>
                            </button>

                            <button
                                type="button"
                                onClick={() => handleSwitchTab('comments')}
                                aria-current={activeTab === 'comments' ? 'page' : undefined}
                                className={getNavItemClass('comments')}
                            >
                                <span className="flex items-center gap-2.5 min-w-0">
                                    <MessageSquareIcon size={17} className="shrink-0" />
                                    <span className="truncate">Bình luận của tôi</span>
                                </span>
                                <span className={getNavBadgeClass('comments')}>
                                    {dashboard.comments?.length || 0}
                                </span>
                            </button>

                            <button
                                type="button"
                                onClick={() => handleSwitchTab('vip')}
                                aria-current={activeTab === 'vip' ? 'page' : undefined}
                                className={getNavItemClass('vip')}
                            >
                                <span className="flex items-center gap-2.5 min-w-0">
                                    <CoinsIcon size={17} className="shrink-0" />
                                    <span className="truncate">Nạp Token &amp; Gói VIP</span>
                                </span>
                                <span
                                    className={getNavBadgeClass('vip')}
                                    title={`${walletData?.tokens ?? 0} Token`}
                                >
                                    {walletData?.tokens ?? 0} T
                                </span>
                            </button>

                            <button
                                type="button"
                                onClick={() => handleSwitchTab('settings')}
                                aria-current={activeTab === 'settings' ? 'page' : undefined}
                                className={getNavItemClass('settings')}
                            >
                                <span className="flex items-center gap-2.5 min-w-0">
                                    <SettingsIcon size={17} className="shrink-0" />
                                    <span className="truncate">Cài đặt tài khoản</span>
                                </span>
                            </button>

                            <div className="border-t border-white/[0.06] pt-3 mt-3">
                                <button
                                    type="button"
                                    onClick={handleLogout}
                                    className="w-full flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-[13px] font-medium text-rose-400/90 hover:text-rose-300 hover:bg-rose-500/10 transition-all cursor-pointer"
                                >
                                    <LogOutIcon size={17} className="shrink-0" />
                                    <span>Đăng xuất</span>
                                </button>
                            </div>
                        </nav>
                    </aside>

                    {/* RIGHT MAIN CONTENT */}
                    <section className="lg:col-span-8 xl:col-span-9 space-y-6 min-w-0">
                        {/* TAB 1: OVERVIEW */}
                        {activeTab === 'overview' && (
                            <div className="space-y-6">
                                {/* Card 1: Tổng quan hồ sơ */}
                                <div className={GLASS_CARD_CLASS}>
                                    <h1 className="text-lg font-semibold text-white mb-5">
                                        Tổng quan hồ sơ
                                    </h1>

                                    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3.5">
                                        <div className="rounded-xl bg-white/[0.025] border border-white/[0.06] p-4 hover:bg-white/[0.04] transition-colors min-w-0">
                                            <div className="flex items-center gap-1.5 text-xs text-white/50 font-medium">
                                                <MailIcon size={14} className="text-white/40 shrink-0" />
                                                <span>Email</span>
                                            </div>
                                            <p
                                                className="text-sm font-semibold text-white mt-1.5 truncate"
                                                title={profileUser.email}
                                            >
                                                {profileUser.email}
                                            </p>
                                        </div>

                                        <div className="rounded-xl bg-white/[0.025] border border-white/[0.06] p-4 hover:bg-white/[0.04] transition-colors min-w-0">
                                            <div className="flex items-center gap-1.5 text-xs text-white/50 font-medium">
                                                <CrownIcon size={14} className="text-white/40 shrink-0" />
                                                <span>Hạng thành viên</span>
                                            </div>
                                            <p
                                                className={`text-sm font-semibold mt-1.5 truncate ${
                                                    isVip ? 'text-amber-400' : 'text-white'
                                                }`}
                                            >
                                                {isVip ? 'Gói VIP (Không QC)' : 'Tiêu chuẩn (Free)'}
                                            </p>
                                        </div>

                                        <div className="rounded-xl bg-white/[0.025] border border-white/[0.06] p-4 hover:bg-white/[0.04] transition-colors min-w-0">
                                            <div className="flex items-center gap-1.5 text-xs text-white/50 font-medium">
                                                <CalendarIcon
                                                    size={14}
                                                    className="text-white/40 shrink-0"
                                                />
                                                <span>Ngày tham gia</span>
                                            </div>
                                            <p className="text-sm font-semibold text-white mt-1.5 truncate tabular-nums">
                                                {joinedDate}
                                            </p>
                                        </div>

                                        <div className="rounded-xl bg-white/[0.025] border border-white/[0.06] p-4 hover:bg-white/[0.04] transition-colors min-w-0">
                                            <div className="flex items-center gap-1.5 text-xs text-white/50 font-medium">
                                                <ActivityIcon
                                                    size={14}
                                                    className="text-white/40 shrink-0"
                                                />
                                                <span>Hoạt động</span>
                                            </div>
                                            <p className="text-sm font-semibold text-white mt-1.5 truncate">
                                                {dashboard.bookmarks?.length || 0} lưu •{' '}
                                                {dashboard.history?.length || 0} đã xem
                                            </p>
                                        </div>
                                    </div>
                                </div>

                                {/* Card 2: Tiếp tục xem gần đây */}
                                <div className={GLASS_CARD_CLASS}>
                                    <div className="flex items-center justify-between gap-3 mb-5">
                                        <h2 className="text-lg font-semibold text-white">
                                            Tiếp tục xem gần đây
                                        </h2>
                                        {dashboard.history?.length > 0 && (
                                            <button
                                                type="button"
                                                onClick={() => handleSwitchTab('history')}
                                                className="text-xs font-medium text-white/60 hover:text-[#ff6a00] transition-colors cursor-pointer"
                                            >
                                                Xem tất cả →
                                            </button>
                                        )}
                                    </div>

                                    {isInitialLoading ? (
                                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
                                            {[0, 1].map((item) => (
                                                <div
                                                    key={item}
                                                    className="rounded-xl bg-white/[0.025] border border-white/[0.06] p-3.5 flex items-center gap-3.5 animate-pulse"
                                                >
                                                    <div className="w-14 h-20 rounded-lg bg-white/[0.06] shrink-0" />
                                                    <div className="flex-1 space-y-2.5">
                                                        <div className="h-3.5 w-3/4 rounded bg-white/[0.07]" />
                                                        <div className="h-2.5 w-1/2 rounded bg-white/[0.05]" />
                                                        <div className="h-1 w-full rounded-full bg-white/[0.06]" />
                                                        <div className="h-3 w-20 rounded bg-white/[0.06]" />
                                                    </div>
                                                </div>
                                            ))}
                                        </div>
                                    ) : dashboard.history?.length > 0 ? (
                                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
                                            {dashboard.history.slice(0, 4).map((h: any) => {
                                                const pct =
                                                    h.duration > 0
                                                        ? Math.min(
                                                              100,
                                                              Math.round(
                                                                  ((Number(h.current_time) || 0) /
                                                                      h.duration) *
                                                                      100
                                                              )
                                                          )
                                                        : 20
                                                const recentTargetUrl = `/movie/${encodeURIComponent(
                                                    String(h.movie_slug || h.movie_id)
                                                )}?ep=${Math.max(
                                                    1,
                                                    Number(h.episode_number) || 1
                                                )}&t=${Math.max(
                                                    0,
                                                    Math.floor(Number(h.current_time) || 0)
                                                )}`
                                                return (
                                                    <div
                                                        key={h._id}
                                                        className="rounded-xl bg-white/[0.025] border border-white/[0.06] hover:bg-white/[0.045] hover:border-white/[0.12] p-3.5 transition-all flex items-center gap-3.5"
                                                    >
                                                        <img
                                                            src={resolvePoster(h.poster_url)}
                                                            alt={h.movie_name}
                                                            className="w-14 h-20 object-cover rounded-lg border border-white/[0.08] bg-white/[0.04] shrink-0"
                                                        />
                                                        <div className="flex-1 min-w-0">
                                                            <h3 className="text-sm font-semibold text-white truncate">
                                                                {h.movie_name}
                                                            </h3>
                                                            <p className="text-xs text-white/55 mt-0.5 tabular-nums truncate">
                                                                Tập {h.episode_number} • Đã xem{' '}
                                                                {formatDuration(h.current_time)}
                                                                {h.duration > 0
                                                                    ? ` / ${formatDuration(h.duration)}`
                                                                    : ''}
                                                            </p>
                                                            <div className="w-full bg-white/[0.08] h-1 rounded-full overflow-hidden my-2.5">
                                                                <div
                                                                    className="bg-[#ff5e1a] h-full rounded-full transition-all duration-300"
                                                                    style={{ width: `${pct}%` }}
                                                                />
                                                            </div>
                                                            <Link href={recentTargetUrl}>
                                                                <a className="inline-flex items-center gap-1.5 text-xs font-medium text-[#ff6a00] hover:text-[#ff8533] transition-colors">
                                                                    <PlayIcon size={11} />
                                                                    <span>Xem tiếp</span>
                                                                </a>
                                                            </Link>
                                                        </div>
                                                    </div>
                                                )
                                            })}
                                        </div>
                                    ) : (
                                        <div className="py-10 px-4 flex flex-col items-center justify-center text-center">
                                            <FilmIcon
                                                size={40}
                                                strokeWidth={1.35}
                                                className="w-10 h-10 text-white/20 mb-3"
                                            />
                                            <p className="text-sm font-medium text-white/75">
                                                Chưa có lịch sử xem phim nào
                                            </p>
                                            <p className="text-xs text-white/45 mt-1 max-w-xs">
                                                Tiến độ xem phim của bạn sẽ tự động được lưu và đồng bộ
                                                trên mọi thiết bị.
                                            </p>
                                            <Link href="/loc-phim">
                                                <a className="mt-4 px-5 py-2 rounded-full bg-white/[0.08] hover:bg-[#ff5e1a] text-white text-xs font-medium transition-all">
                                                    Khám phá phim ngay
                                                </a>
                                            </Link>
                                        </div>
                                    )}
                                </div>
                            </div>
                        )}

                        {/* TAB 2: BOOKMARKS */}
                        {activeTab === 'bookmarks' && (
                            <div className={`${GLASS_CARD_CLASS} space-y-6`}>
                                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-white/[0.06] pb-5">
                                    <div>
                                        <h1 className="text-lg font-semibold text-white">
                                            Tủ phim yêu thích
                                        </h1>
                                        <p className="text-xs text-white/50 mt-1">
                                            Danh sách các bộ phim bạn đã đánh dấu lưu lại để theo dõi.
                                        </p>
                                    </div>

                                    <div className="flex flex-wrap items-center gap-2">
                                        <Link href="/tu-phim">
                                            <a className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.08] text-white/80 hover:text-white text-xs font-medium transition-all">
                                                <ExternalLinkIcon size={13} />
                                                <span>Mở toàn màn hình</span>
                                            </a>
                                        </Link>
                                        <button
                                            type="button"
                                            onClick={() => setBookmarkFilter('all')}
                                            className={getFilterPillClass(bookmarkFilter === 'all')}
                                        >
                                            <span>Tất cả ({dashboard.bookmarks?.length || 0})</span>
                                        </button>
                                        <button
                                            type="button"
                                            onClick={() => setBookmarkFilter('movie')}
                                            className={getFilterPillClass(bookmarkFilter === 'movie')}
                                        >
                                            <FilmIcon size={13} />
                                            <span>Phim lẻ</span>
                                        </button>
                                        <button
                                            type="button"
                                            onClick={() => setBookmarkFilter('series')}
                                            className={getFilterPillClass(bookmarkFilter === 'series')}
                                        >
                                            <TvIcon size={13} />
                                            <span>Phim bộ</span>
                                        </button>
                                    </div>
                                </div>

                                {isInitialLoading ? (
                                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-4">
                                        {[0, 1, 2, 3].map((item) => (
                                            <div
                                                key={item}
                                                className="rounded-xl bg-white/[0.025] border border-white/[0.06] overflow-hidden animate-pulse"
                                            >
                                                <div className="aspect-[2/3] bg-white/[0.06]" />
                                                <div className="p-3 space-y-2">
                                                    <div className="h-3.5 w-3/4 rounded bg-white/[0.07]" />
                                                    <div className="h-2.5 w-1/2 rounded bg-white/[0.05]" />
                                                </div>
                                            </div>
                                        ))}
                                    </div>
                                ) : filteredBookmarks.length > 0 ? (
                                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-4">
                                        {filteredBookmarks.map((b: any) => {
                                            const bookmarkTargetUrl = `/movie/${encodeURIComponent(
                                                String(b.movie_slug || b.movie_id)
                                            )}`
                                            return (
                                                <div
                                                    key={b._id}
                                                    className="rounded-xl bg-white/[0.025] border border-white/[0.06] hover:bg-white/[0.04] hover:border-white/[0.12] overflow-hidden flex flex-col group transition-all"
                                                >
                                                    <Link href={bookmarkTargetUrl}>
                                                        <a className="relative aspect-[2/3] overflow-hidden block bg-white/[0.03]">
                                                            <img
                                                                src={resolvePoster(b.poster_url)}
                                                                alt={b.name}
                                                                className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                                                            />
                                                            <span className="absolute top-2.5 left-2.5 px-2 py-0.5 rounded-md bg-black/75 backdrop-blur-md text-white/90 text-[10px] font-medium border border-white/10">
                                                                {b.isMovie ? 'Phim lẻ' : 'Phim bộ'}
                                                            </span>
                                                        </a>
                                                    </Link>
                                                    <div className="p-3 flex-1 flex flex-col justify-between">
                                                        <div>
                                                            <Link href={bookmarkTargetUrl}>
                                                                <a className="text-xs font-semibold text-white hover:text-[#ff6a00] line-clamp-1 transition-colors">
                                                                    {b.name}
                                                                </a>
                                                            </Link>
                                                            <p className="text-[11px] text-white/50 mt-1 flex items-center gap-1 tabular-nums">
                                                                <span>{b.year}</span>
                                                                <span>•</span>
                                                                <StarIcon
                                                                    size={11}
                                                                    className="text-amber-400 shrink-0"
                                                                />
                                                                <span>{b.rating}</span>
                                                            </p>
                                                        </div>
                                                        <div className="mt-3 pt-2.5 border-t border-white/[0.06] flex items-center justify-between">
                                                            <Link href={bookmarkTargetUrl}>
                                                                <a className="text-xs font-medium text-[#ff6a00] hover:text-[#ff8533] transition-colors">
                                                                    Xem ngay
                                                                </a>
                                                            </Link>
                                                            <button
                                                                type="button"
                                                                onClick={() =>
                                                                    handleRemoveBookmark(b.movie_id)
                                                                }
                                                                aria-label="Xóa khỏi tủ phim"
                                                                title="Xóa khỏi tủ phim"
                                                                className="p-1.5 rounded-lg text-white/45 hover:text-rose-400 hover:bg-rose-500/10 transition-all cursor-pointer"
                                                            >
                                                                <TrashIcon size={14} />
                                                            </button>
                                                        </div>
                                                    </div>
                                                </div>
                                            )
                                        })}
                                    </div>
                                ) : (
                                    <div className="py-10 px-4 flex flex-col items-center justify-center text-center">
                                        <BookmarkIcon
                                            size={40}
                                            strokeWidth={1.35}
                                            className="w-10 h-10 text-white/20 mb-3"
                                        />
                                        <p className="text-sm font-medium text-white/75">
                                            Chưa có bộ phim nào trong danh mục này
                                        </p>
                                        <p className="text-xs text-white/45 mt-1 max-w-xs">
                                            Nhấn nút &ldquo;Lưu tủ phim&rdquo; ở trang xem phim để thêm vào
                                            bộ sưu tập của bạn.
                                        </p>
                                        <Link href="/loc-phim">
                                            <a className="mt-4 px-5 py-2 rounded-full bg-white/[0.08] hover:bg-[#ff5e1a] text-white text-xs font-medium transition-all">
                                                Khám phá phim ngay
                                            </a>
                                        </Link>
                                    </div>
                                )}
                            </div>
                        )}

                        {/* TAB 3: WATCH HISTORY */}
                        {activeTab === 'history' && (
                            <div className={`${GLASS_CARD_CLASS} space-y-5`}>
                                <div className="border-b border-white/[0.06] pb-5 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                                    <div>
                                        <h1 className="text-lg font-semibold text-white">
                                            Lịch sử xem phim
                                        </h1>
                                        <p className="text-xs text-white/50 mt-1">
                                            Hệ thống tự động lưu vị trí đang xem để bạn phát tiếp ngay lập
                                            tức trên mọi thiết bị.
                                        </p>
                                    </div>
                                    {dashboard.history?.length > 0 && (
                                        <button
                                            type="button"
                                            onClick={handleClearAllHistory}
                                            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white/[0.04] hover:bg-rose-500/15 border border-white/[0.08] hover:border-rose-500/30 text-white/70 hover:text-rose-300 text-xs font-medium transition-all self-start sm:self-auto shrink-0 cursor-pointer"
                                        >
                                            <TrashIcon size={13} />
                                            <span>Xóa tất cả lịch sử</span>
                                        </button>
                                    )}
                                </div>

                                {isInitialLoading ? (
                                    <div className="space-y-3">
                                        {[0, 1, 2].map((item) => (
                                            <div
                                                key={item}
                                                className="rounded-xl bg-white/[0.025] border border-white/[0.06] p-4 flex items-center justify-between gap-4 animate-pulse"
                                            >
                                                <div className="flex items-center gap-3.5 flex-1">
                                                    <div className="w-14 h-20 rounded-lg bg-white/[0.06] shrink-0" />
                                                    <div className="flex-1 space-y-2.5 max-w-sm">
                                                        <div className="h-4 w-2/3 rounded bg-white/[0.07]" />
                                                        <div className="h-3 w-1/2 rounded bg-white/[0.05]" />
                                                        <div className="h-1 w-full rounded-full bg-white/[0.06]" />
                                                    </div>
                                                </div>
                                                <div className="h-9 w-24 rounded-xl bg-white/[0.06]" />
                                            </div>
                                        ))}
                                    </div>
                                ) : dashboard.history?.length > 0 ? (
                                    <div className="space-y-3">
                                        {dashboard.history.map((h: any) => {
                                            const pct =
                                                h.duration > 0
                                                    ? Math.min(
                                                          100,
                                                          Math.round(
                                                              ((Number(h.current_time) || 0) /
                                                                  h.duration) *
                                                                  100
                                                          )
                                                      )
                                                    : 100
                                            const movieTargetUrl = `/movie/${encodeURIComponent(
                                                String(h.movie_slug || h.movie_id)
                                            )}?ep=${Math.max(
                                                1,
                                                Number(h.episode_number) || 1
                                            )}&t=${Math.max(
                                                0,
                                                Math.floor(Number(h.current_time) || 0)
                                            )}`
                                            return (
                                                <div
                                                    key={h._id}
                                                    className="rounded-xl bg-white/[0.025] border border-white/[0.06] hover:bg-white/[0.04] hover:border-white/[0.12] p-4 transition-all flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4"
                                                >
                                                    <div className="flex items-center gap-3.5 min-w-0 flex-1">
                                                        <img
                                                            src={resolvePoster(h.poster_url)}
                                                            alt={h.movie_name}
                                                            className="w-14 h-20 object-cover rounded-lg border border-white/[0.08] bg-white/[0.04] shrink-0"
                                                        />
                                                        <div className="min-w-0 flex-1">
                                                            <Link href={movieTargetUrl}>
                                                                <a className="text-sm font-semibold text-white hover:text-[#ff6a00] truncate block transition-colors">
                                                                    {h.movie_name}
                                                                </a>
                                                            </Link>
                                                            <div className="flex items-center gap-1.5 text-xs text-white/60 mt-1 tabular-nums">
                                                                <FaClock className="text-[11px] text-[#ff6a00] shrink-0" />
                                                                <span className="truncate">
                                                                    Tập {h.episode_number} —{' '}
                                                                    {h.duration > 0
                                                                        ? `${formatDuration(
                                                                              h.current_time
                                                                          )} / ${formatDuration(
                                                                              h.duration
                                                                          )} (${pct}%)`
                                                                        : `Đã xem ${formatDuration(
                                                                              h.current_time
                                                                          )}`}
                                                                </span>
                                                            </div>
                                                            <div className="w-full max-w-xs bg-white/[0.08] h-1 rounded-full overflow-hidden mt-2.5">
                                                                <div
                                                                    className="bg-[#ff5e1a] h-full rounded-full transition-all duration-300"
                                                                    style={{ width: `${pct}%` }}
                                                                />
                                                            </div>
                                                        </div>
                                                    </div>

                                                    <div className="flex items-center gap-2 shrink-0 self-end sm:self-center">
                                                        <Link href={movieTargetUrl}>
                                                            <a
                                                                className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs ${PRIMARY_BTN_CLASS}`}
                                                            >
                                                                <PlayIcon size={11} />
                                                                <span>Xem tiếp</span>
                                                            </a>
                                                        </Link>
                                                        <button
                                                            type="button"
                                                            onClick={() => handleDeleteHistoryItem(h._id)}
                                                            aria-label="Xóa khỏi lịch sử"
                                                            title="Xóa khỏi lịch sử"
                                                            className="p-2 rounded-xl bg-white/[0.04] hover:bg-rose-500/15 border border-white/[0.08] hover:border-rose-500/30 text-white/55 hover:text-rose-300 transition-all cursor-pointer"
                                                        >
                                                            <TrashIcon size={14} />
                                                        </button>
                                                    </div>
                                                </div>
                                            )
                                        })}
                                    </div>
                                ) : (
                                    <div className="py-10 px-4 flex flex-col items-center justify-center text-center">
                                        <HistoryIcon
                                            size={40}
                                            strokeWidth={1.35}
                                            className="w-10 h-10 text-white/20 mb-3"
                                        />
                                        <p className="text-sm font-medium text-white/75">
                                            Chưa có lịch sử xem phim nào
                                        </p>
                                        <p className="text-xs text-white/45 mt-1 max-w-xs">
                                            Tiến độ xem phim của bạn sẽ tự động được lưu và đồng bộ trên
                                            mọi thiết bị.
                                        </p>
                                        <Link href="/loc-phim">
                                            <a className="mt-4 px-5 py-2 rounded-full bg-white/[0.08] hover:bg-[#ff5e1a] text-white text-xs font-medium transition-all">
                                                Khám phá phim ngay
                                            </a>
                                        </Link>
                                    </div>
                                )}
                            </div>
                        )}

                        {/* TAB 4: MY COMMENTS */}
                        {activeTab === 'comments' && (
                            <div className={`${GLASS_CARD_CLASS} space-y-5`}>
                                <div className="border-b border-white/[0.06] pb-5">
                                    <h1 className="text-lg font-semibold text-white">
                                        Bình luận của tôi
                                    </h1>
                                    <p className="text-xs text-white/50 mt-1">
                                        Xem lại, chỉnh sửa hoặc xóa các bình luận và đánh giá bạn đã đăng
                                        trên các bộ phim.
                                    </p>
                                </div>

                                {isInitialLoading ? (
                                    <div className="space-y-3">
                                        {[0, 1].map((item) => (
                                            <div
                                                key={item}
                                                className="rounded-xl bg-white/[0.025] border border-white/[0.06] p-4 space-y-3 animate-pulse"
                                            >
                                                <div className="flex justify-between items-center">
                                                    <div className="h-4 w-44 rounded bg-white/[0.07]" />
                                                    <div className="h-6 w-20 rounded-full bg-white/[0.06]" />
                                                </div>
                                                <div className="h-3.5 w-full rounded bg-white/[0.05]" />
                                            </div>
                                        ))}
                                    </div>
                                ) : dashboard.comments?.length > 0 ? (
                                    <div className="space-y-3">
                                        {dashboard.comments.map((c: any) => (
                                            <div
                                                key={c._id}
                                                className="rounded-xl bg-white/[0.025] border border-white/[0.06] hover:bg-white/[0.04] p-4 space-y-3 transition-colors"
                                            >
                                                <div className="flex flex-wrap items-center justify-between gap-2">
                                                    <Link
                                                        href={`/movie/${encodeURIComponent(
                                                            String(c.movie_slug || c.movie_id)
                                                        )}`}
                                                    >
                                                        <a className="inline-flex items-center gap-2 text-sm font-semibold text-white hover:text-[#ff6a00] transition-colors min-w-0">
                                                            <FilmIcon
                                                                size={14}
                                                                className="text-white/45 shrink-0"
                                                            />
                                                            <span className="truncate">{c.movie_name}</span>
                                                        </a>
                                                    </Link>
                                                    <div className="flex items-center gap-2 shrink-0">
                                                        <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-amber-500/10 border border-amber-500/20 text-amber-400 text-xs font-medium tabular-nums">
                                                            <StarIcon size={11} />
                                                            <span>{c.rating} / 5</span>
                                                        </span>
                                                        <button
                                                            type="button"
                                                            onClick={() => {
                                                                setEditingCommentId(c._id)
                                                                setEditCommentText(c.comment)
                                                                setEditCommentRating(c.rating)
                                                            }}
                                                            aria-label="Sửa bình luận"
                                                            title="Sửa bình luận"
                                                            className="p-2 rounded-lg bg-white/[0.04] hover:bg-[#ff5e1a]/20 border border-white/[0.06] text-white/55 hover:text-[#ff6a00] text-xs transition-all cursor-pointer"
                                                        >
                                                            <FaEdit />
                                                        </button>
                                                        <button
                                                            type="button"
                                                            onClick={() => handleDeleteMyComment(c._id)}
                                                            aria-label="Xóa bình luận"
                                                            title="Xóa bình luận"
                                                            className="p-2 rounded-lg bg-white/[0.04] hover:bg-rose-500/15 border border-white/[0.06] text-white/55 hover:text-rose-300 transition-all cursor-pointer"
                                                        >
                                                            <TrashIcon size={13} />
                                                        </button>
                                                    </div>
                                                </div>

                                                {editingCommentId === c._id ? (
                                                    <div className="space-y-3 pt-3 border-t border-white/[0.06]">
                                                        <div className="flex items-center gap-2.5">
                                                            <label
                                                                htmlFor={`edit-comment-rating-${c._id}`}
                                                                className="text-xs text-white/55 font-medium"
                                                            >
                                                                Đánh giá:
                                                            </label>
                                                            <select
                                                                id={`edit-comment-rating-${c._id}`}
                                                                value={editCommentRating}
                                                                onChange={(e) =>
                                                                    setEditCommentRating(
                                                                        Number(e.target.value)
                                                                    )
                                                                }
                                                                className="h-9 rounded-xl bg-black/50 border border-white/10 px-3 text-xs text-amber-400 font-medium focus:border-[#ff5e1a] focus:ring-2 focus:ring-[#ff5e1a]/20 outline-none transition-all"
                                                            >
                                                                <option value={5}>
                                                                    5 Sao - Tuyệt phẩm
                                                                </option>
                                                                <option value={4}>4 Sao - Rất hay</option>
                                                                <option value={3}>3 Sao - Khá ổn</option>
                                                                <option value={2}>
                                                                    2 Sao - Tạm được
                                                                </option>
                                                                <option value={1}>1 Sao - Kém</option>
                                                            </select>
                                                        </div>
                                                        <div>
                                                            <label
                                                                htmlFor={`edit-comment-text-${c._id}`}
                                                                className="sr-only"
                                                            >
                                                                Nội dung bình luận
                                                            </label>
                                                            <textarea
                                                                id={`edit-comment-text-${c._id}`}
                                                                rows={3}
                                                                value={editCommentText}
                                                                onChange={(e) =>
                                                                    setEditCommentText(e.target.value)
                                                                }
                                                                className="w-full rounded-xl bg-black/40 border border-white/10 p-3 text-sm text-white placeholder:text-white/35 focus:border-[#ff5e1a] focus:ring-2 focus:ring-[#ff5e1a]/20 outline-none transition-all"
                                                            />
                                                        </div>
                                                        <div className="flex justify-end gap-2">
                                                            <button
                                                                type="button"
                                                                onClick={() => setEditingCommentId(null)}
                                                                className="px-3.5 py-2 rounded-xl bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.08] text-xs font-medium text-white/75 hover:text-white transition-all cursor-pointer"
                                                            >
                                                                Hủy
                                                            </button>
                                                            <button
                                                                type="button"
                                                                onClick={() =>
                                                                    handleSaveCommentEdit(c._id)
                                                                }
                                                                className={`px-4 py-2 rounded-xl text-xs cursor-pointer ${PRIMARY_BTN_CLASS}`}
                                                            >
                                                                Lưu thay đổi
                                                            </button>
                                                        </div>
                                                    </div>
                                                ) : (
                                                    <p className="text-sm text-white/70 leading-relaxed">
                                                        {c.comment || 'Không có nội dung bình luận.'}
                                                    </p>
                                                )}
                                            </div>
                                        ))}
                                    </div>
                                ) : (
                                    <div className="py-10 px-4 flex flex-col items-center justify-center text-center">
                                        <MessageSquareIcon
                                            size={40}
                                            strokeWidth={1.35}
                                            className="w-10 h-10 text-white/20 mb-3"
                                        />
                                        <p className="text-sm font-medium text-white/75">
                                            Bạn chưa viết bình luận nào
                                        </p>
                                        <p className="text-xs text-white/45 mt-1 max-w-xs">
                                            Chia sẻ cảm nhận và đánh giá của bạn sau khi thưởng thức các
                                            bộ phim yêu thích.
                                        </p>
                                        <Link href="/loc-phim">
                                            <a className="mt-4 px-5 py-2 rounded-full bg-white/[0.08] hover:bg-[#ff5e1a] text-white text-xs font-medium transition-all">
                                                Khám phá phim ngay
                                            </a>
                                        </Link>
                                    </div>
                                )}
                            </div>
                        )}

                        {/* TAB 5: NẠP TOKEN & MUA GÓI VIP */}
                        {activeTab === 'vip' && (
                            <div className="space-y-6">
                                {/* Alert thông báo */}
                                {vipMsg && (
                                    <div
                                        role="status"
                                        className={`p-4 rounded-2xl text-xs font-medium border backdrop-blur-xl flex items-center gap-2.5 ${
                                            vipMsg.type === 'success'
                                                ? 'bg-emerald-500/10 border-emerald-500/25 text-emerald-300'
                                                : 'bg-rose-500/10 border-rose-500/25 text-rose-300'
                                        }`}
                                    >
                                        {vipMsg.type === 'success' ? (
                                            <CheckIcon size={16} className="shrink-0" />
                                        ) : (
                                            <XIcon size={16} className="shrink-0" />
                                        )}
                                        <span>{vipMsg.text}</span>
                                    </div>
                                )}

                                {/* Khung Số dư & Trạng thái VIP */}
                                <div className={GLASS_CARD_CLASS}>
                                    <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 pb-5 border-b border-white/[0.06]">
                                        <div className="flex items-center gap-3.5">
                                            <div className="w-12 h-12 rounded-xl bg-[#ff5e1a]/15 border border-[#ff5e1a]/25 flex items-center justify-center text-[#ff6a00] shrink-0">
                                                <CoinsIcon size={22} />
                                            </div>
                                            <div>
                                                <span className="text-xs font-medium text-white/50 block">
                                                    Số dư ví Token
                                                </span>
                                                <div className="text-3xl font-bold text-white tabular-nums leading-tight mt-0.5">
                                                    {walletData?.tokens ?? 0}
                                                    <span className="text-xs font-medium text-white/50 ml-2">
                                                        Token
                                                    </span>
                                                </div>
                                            </div>
                                        </div>

                                        <div className="flex flex-col items-start sm:items-end">
                                            <span className="text-xs font-medium text-white/50 block">
                                                Trạng thái hội viên
                                            </span>
                                            <div className="mt-1.5">
                                                {walletData?.vip_status?.is_vip ? (
                                                    <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-medium bg-gradient-to-r from-amber-500/20 to-orange-500/20 border border-amber-500/30 text-amber-400">
                                                        <CrownIcon size={13} />
                                                        <span>VIP Diamond</span>
                                                    </span>
                                                ) : (
                                                    <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-medium bg-white/[0.05] border border-white/[0.1] text-white/75">
                                                        <CrownIcon
                                                            size={13}
                                                            className="text-white/45"
                                                        />
                                                        <span>Hội viên miễn phí</span>
                                                    </span>
                                                )}
                                            </div>
                                            {walletData?.vip_status?.expires_at && (
                                                <span className="text-xs text-white/45 mt-1.5 tabular-nums">
                                                    Hạn dùng đến:{' '}
                                                    {formatDateVi(walletData.vip_status.expires_at)}
                                                </span>
                                            )}
                                        </div>
                                    </div>

                                    <div className="pt-4 grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs text-white/60">
                                        <div className="flex items-center gap-2">
                                            <CheckIcon size={14} className="text-[#ff6a00] shrink-0" />
                                            <span>Tỉ giá: 1.000 VNĐ = 1 Token</span>
                                        </div>
                                        <div className="flex items-center gap-2">
                                            <CheckIcon size={14} className="text-[#ff6a00] shrink-0" />
                                            <span>Duyệt nạp tự động qua QR 24/7</span>
                                        </div>
                                        <div className="flex items-center gap-2">
                                            <CheckIcon size={14} className="text-[#ff6a00] shrink-0" />
                                            <span>Kích hoạt gói VIP tức thì không chờ đợi</span>
                                        </div>
                                    </div>
                                </div>

                                {/* Nạp Token vào tài khoản */}
                                <div className={`${GLASS_CARD_CLASS} space-y-5`}>
                                    <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3">
                                        <h1 className="text-lg font-semibold text-white flex items-center gap-2.5">
                                            <FaQrcode className="text-[#ff6a00] text-base shrink-0" />
                                            <span>Nạp Token vào tài khoản</span>
                                        </h1>

                                        {walletData?.bank_info?.token_deposit_master_enabled !==
                                            false &&
                                            walletData?.bank_info?.deposit_enabled !== false && (
                                                <div className="flex items-center gap-2">
                                                    <button
                                                        type="button"
                                                        onClick={() => setDepositMethod('bank')}
                                                        className={getFilterPillClass(
                                                            depositMethod === 'bank'
                                                        )}
                                                    >
                                                        <FaQrcode className="text-xs" />
                                                        <span>VietQR Ngân hàng</span>
                                                    </button>
                                                    <button
                                                        type="button"
                                                        onClick={() => setDepositMethod('crypto')}
                                                        className={getFilterPillClass(
                                                            depositMethod === 'crypto'
                                                        )}
                                                    >
                                                        <CoinsIcon size={13} />
                                                        <span>Ví Crypto (USDT)</span>
                                                    </button>
                                                </div>
                                            )}
                                    </div>

                                    {walletData?.bank_info?.token_deposit_master_enabled === false ||
                                    walletData?.bank_info?.deposit_enabled === false ? (
                                        <div className="p-8 rounded-xl bg-white/[0.025] border border-amber-500/20 text-center space-y-2.5">
                                            <div className="w-11 h-11 rounded-full bg-amber-500/10 border border-amber-500/25 text-amber-400 flex items-center justify-center mx-auto text-lg">
                                                <FaExclamationTriangle />
                                            </div>
                                            <h2 className="text-sm font-semibold text-white">
                                                Cổng nạp Token đang tạm bảo trì
                                            </h2>
                                            <p className="text-xs text-white/50 max-w-md mx-auto leading-relaxed">
                                                Hệ thống nạp Token tự động hiện đang được Ban Quản Trị tạm
                                                đóng để nâng cấp định kỳ. Quý khách vui lòng quay lại sau
                                                ít phút hoặc liên hệ bộ phận hỗ trợ.
                                            </p>
                                        </div>
                                    ) : (
                                        <>
                                            {/* KÊNH 1: VIETQR NGÂN HÀNG */}
                                            {depositMethod === 'bank' && (
                                                <div className="space-y-4">
                                                    <div>
                                                        <p className="block text-xs font-medium text-white/60 mb-2.5">
                                                            Chọn mệnh giá nạp nhanh (VNĐ)
                                                        </p>
                                                        <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                                                            {[
                                                                20000, 50000, 100000, 200000, 500000,
                                                                1000000,
                                                            ].map((amt) => (
                                                                <button
                                                                    key={amt}
                                                                    type="button"
                                                                    disabled={depositLoading}
                                                                    onClick={() => setDepositAmount(amt)}
                                                                    className={`p-3.5 rounded-xl border text-center transition-all cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed ${
                                                                        depositAmount === amt
                                                                            ? 'bg-[#ff5e1a]/15 border-[#ff5e1a]/45 text-white'
                                                                            : 'bg-white/[0.025] border-white/[0.06] text-white/85 hover:bg-white/[0.05] hover:border-white/[0.12]'
                                                                    }`}
                                                                >
                                                                    <div className="font-semibold text-sm tabular-nums">
                                                                        {amt.toLocaleString('vi-VN')} ₫
                                                                    </div>
                                                                    <div
                                                                        className={`text-xs mt-0.5 tabular-nums ${
                                                                            depositAmount === amt
                                                                                ? 'text-[#ff6a00]'
                                                                                : 'text-white/45'
                                                                        }`}
                                                                    >
                                                                        = {amt / 1000} Token
                                                                    </div>
                                                                </button>
                                                            ))}
                                                        </div>
                                                    </div>

                                                    <button
                                                        type="button"
                                                        disabled={depositLoading}
                                                        onClick={() => handleCreateDeposit()}
                                                        className={`w-full h-11 rounded-xl text-sm flex items-center justify-center gap-2 disabled:opacity-60 disabled:cursor-not-allowed cursor-pointer ${PRIMARY_BTN_CLASS}`}
                                                    >
                                                        {depositLoading ? (
                                                            <SpinnerIcon size={16} />
                                                        ) : (
                                                            <FaQrcode className="text-sm" />
                                                        )}
                                                        <span>
                                                            {depositLoading
                                                                ? 'Đang tạo mã VietQR...'
                                                                : `Tạo mã VietQR nạp ${depositAmount.toLocaleString(
                                                                      'vi-VN'
                                                                  )} ₫`}
                                                        </span>
                                                    </button>

                                                    {/* Hiển thị thông tin QR khi tạo thành công */}
                                                    {depositOrder && (
                                                        <div className="p-5 rounded-xl bg-white/[0.025] border border-white/[0.08] grid grid-cols-1 md:grid-cols-12 gap-6 items-center">
                                                            <div className="md:col-span-5 flex flex-col items-center justify-center p-3.5 rounded-xl bg-white text-center">
                                                                {sanitizeHttpUrl(depositOrder.qr_url) && (
                                                                    <img
                                                                        src={sanitizeHttpUrl(depositOrder.qr_url)}
                                                                        alt="Mã QR chuyển khoản nạp Token"
                                                                        className="w-48 h-48 object-contain"
                                                                    />
                                                                )}
                                                                <span className="text-[11px] font-medium text-zinc-700 mt-2">
                                                                    Mở App Ngân hàng để quét mã tự động
                                                                </span>
                                                            </div>

                                                            <div className="md:col-span-7 space-y-3 text-xs">
                                                                <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-[#ff5e1a]/15 border border-[#ff5e1a]/30 text-[#ff6a00] font-medium">
                                                                    <span className="w-2 h-2 rounded-full bg-[#ff5e1a] animate-ping" />
                                                                    <span>
                                                                        Lệnh nạp: #{depositOrder.code}{' '}
                                                                        (Chờ xác nhận)
                                                                    </span>
                                                                </div>

                                                                <div className="space-y-2 p-4 rounded-xl bg-black/35 border border-white/[0.06] font-mono">
                                                                    <div className="flex justify-between items-center py-1 border-b border-white/[0.06]">
                                                                        <span className="text-white/50">
                                                                            Ngân hàng:
                                                                        </span>
                                                                        <span className="font-semibold text-white">
                                                                            {
                                                                                depositOrder.bank_info
                                                                                    ?.bank_name
                                                                            }
                                                                        </span>
                                                                    </div>
                                                                    <div className="flex justify-between items-center py-1 border-b border-white/[0.06]">
                                                                        <span className="text-white/50">
                                                                            Số tài khoản:
                                                                        </span>
                                                                        <span className="font-semibold text-[#ff6a00] text-sm select-all">
                                                                            {
                                                                                depositOrder.bank_info
                                                                                    ?.account_number
                                                                            }
                                                                        </span>
                                                                    </div>
                                                                    <div className="flex justify-between items-center py-1 border-b border-white/[0.06]">
                                                                        <span className="text-white/50">
                                                                            Chủ tài khoản:
                                                                        </span>
                                                                        <span className="font-semibold text-white uppercase">
                                                                            {
                                                                                depositOrder.bank_info
                                                                                    ?.account_holder
                                                                            }
                                                                        </span>
                                                                    </div>
                                                                    <div className="flex justify-between items-center py-1 border-b border-white/[0.06]">
                                                                        <span className="text-white/50">
                                                                            Số tiền:
                                                                        </span>
                                                                        <span className="font-semibold text-[#ff6a00] text-sm tabular-nums">
                                                                            {depositOrder.amount_vnd?.toLocaleString(
                                                                                'vi-VN'
                                                                            )}{' '}
                                                                            ₫
                                                                        </span>
                                                                    </div>
                                                                    <div className="flex justify-between items-center pt-1 gap-2">
                                                                        <span className="text-white/50 shrink-0">
                                                                            Nội dung CK:
                                                                        </span>
                                                                        <div className="flex items-center gap-2 min-w-0">
                                                                            <span className="font-semibold text-rose-300 bg-rose-500/10 px-2 py-0.5 rounded-md border border-rose-500/20 select-all truncate">
                                                                                {depositOrder.memo}
                                                                            </span>
                                                                            <button
                                                                                type="button"
                                                                                onClick={() =>
                                                                                    handleCopyMemo(
                                                                                        depositOrder.memo
                                                                                    )
                                                                                }
                                                                                aria-label="Sao chép nội dung chuyển khoản"
                                                                                title="Sao chép nội dung chuyển khoản"
                                                                                className="p-1.5 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] text-white/70 hover:text-white transition-colors shrink-0 cursor-pointer"
                                                                            >
                                                                                {copiedMemo ? (
                                                                                    <CheckIcon
                                                                                        size={13}
                                                                                        className="text-emerald-400"
                                                                                    />
                                                                                ) : (
                                                                                    <CopyIcon size={13} />
                                                                                )}
                                                                            </button>
                                                                        </div>
                                                                    </div>
                                                                </div>
                                                            </div>
                                                        </div>
                                                    )}
                                                </div>
                                            )}

                                            {/* KÊNH 2: VÍ CRYPTO */}
                                            {depositMethod === 'crypto' && (
                                                <div className="space-y-4">
                                                    {walletData?.crypto_info?.address && (
                                                        <div className="p-4 rounded-xl bg-white/[0.025] border border-white/[0.06] space-y-2 text-xs">
                                                            <div className="flex items-center justify-between text-white/50">
                                                                <span>Mạng lưới hỗ trợ:</span>
                                                                <span className="font-medium text-white">
                                                                    {walletData.crypto_info.network ||
                                                                        'USDT (BEP-20)'}
                                                                </span>
                                                            </div>
                                                            <div className="flex items-center justify-between gap-2 pt-2 border-t border-white/[0.06]">
                                                                <span className="font-mono text-white/85 truncate select-all">
                                                                    {walletData.crypto_info.address}
                                                                </span>
                                                                <button
                                                                    type="button"
                                                                    onClick={() =>
                                                                        handleCopyAddress(
                                                                            walletData.crypto_info
                                                                                .address
                                                                        )
                                                                    }
                                                                    aria-label="Sao chép địa chỉ ví"
                                                                    title="Sao chép địa chỉ ví"
                                                                    className="p-1.5 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] text-white/70 hover:text-white transition-colors shrink-0 cursor-pointer"
                                                                >
                                                                    {copiedAddress ? (
                                                                        <CheckIcon
                                                                            size={13}
                                                                            className="text-emerald-400"
                                                                        />
                                                                    ) : (
                                                                        <CopyIcon size={13} />
                                                                    )}
                                                                </button>
                                                            </div>
                                                        </div>
                                                    )}

                                                    <form
                                                        onSubmit={handleCreateCryptoDeposit}
                                                        className="space-y-4"
                                                    >
                                                        <div>
                                                            <label
                                                                htmlFor="crypto-deposit-amount"
                                                                className="block text-xs font-medium text-white/60 mb-2"
                                                            >
                                                                Số lượng USDT nạp (tối thiểu 1 USDT)
                                                            </label>
                                                            <input
                                                                id="crypto-deposit-amount"
                                                                type="number"
                                                                min={1}
                                                                step="any"
                                                                required
                                                                value={cryptoAmount}
                                                                onChange={(e) =>
                                                                    setCryptoAmount(
                                                                        Number(e.target.value)
                                                                    )
                                                                }
                                                                className={GLASS_INPUT_CLASS}
                                                            />
                                                        </div>

                                                        <div>
                                                            <label
                                                                htmlFor="crypto-deposit-txid"
                                                                className="block text-xs font-medium text-white/60 mb-2"
                                                            >
                                                                Mã giao dịch Blockchain (TXID)
                                                            </label>
                                                            <input
                                                                id="crypto-deposit-txid"
                                                                type="text"
                                                                required
                                                                value={cryptoTxid}
                                                                onChange={(e) =>
                                                                    setCryptoTxid(e.target.value)
                                                                }
                                                                placeholder="Dán mã giao dịch (TxID / Hash) từ ví Crypto..."
                                                                className={GLASS_INPUT_CLASS}
                                                            />
                                                        </div>

                                                        <button
                                                            type="submit"
                                                            disabled={
                                                                depositLoading || !cryptoTxid.trim()
                                                            }
                                                            className={`w-full h-11 rounded-xl text-sm flex items-center justify-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer ${PRIMARY_BTN_CLASS}`}
                                                        >
                                                            {depositLoading ? (
                                                                <SpinnerIcon size={16} />
                                                            ) : (
                                                                <CheckIcon size={16} />
                                                            )}
                                                            <span>
                                                                {depositLoading
                                                                    ? 'Đang gửi...'
                                                                    : 'Xác nhận đã chuyển tiền & gửi đơn nạp'}
                                                            </span>
                                                        </button>
                                                    </form>
                                                </div>
                                            )}
                                        </>
                                    )}
                                </div>

                                {/* Danh sách gói VIP */}
                                <div className={`${GLASS_CARD_CLASS} space-y-5`}>
                                    <div className="flex items-center justify-between gap-3">
                                        <h2 className="text-lg font-semibold text-white flex items-center gap-2.5">
                                            <CrownIcon
                                                size={18}
                                                className="text-amber-400 shrink-0"
                                            />
                                            <span>Gói hội viên VIP</span>
                                        </h2>
                                        <span className="text-xs text-white/45">
                                            Kích hoạt bằng Token
                                        </span>
                                    </div>

                                    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
                                        {(walletData?.vip_packages || DEFAULT_VIP_PACKAGES).map(
                                            (pkg: any) => {
                                                const userTokens = walletData?.tokens ?? 0
                                                const canAfford = userTokens >= pkg.price_tokens
                                                const isPopular = pkg.badge === 'Phổ Biến Nhất'
                                                return (
                                                    <div
                                                        key={pkg.id}
                                                        className={`p-5 rounded-xl flex flex-col justify-between transition-all ${
                                                            isPopular
                                                                ? 'bg-gradient-to-b from-[#ff5e1a]/[0.12] to-white/[0.02] border border-[#ff5e1a]/40'
                                                                : 'bg-white/[0.025] border border-white/[0.06] hover:bg-white/[0.04]'
                                                        }`}
                                                    >
                                                        <div className="space-y-3.5">
                                                            <div className="flex items-start justify-between gap-2">
                                                                <span className="font-semibold text-sm text-white leading-snug">
                                                                    {pkg.name}
                                                                </span>
                                                                {pkg.badge && (
                                                                    <span
                                                                        className={`px-2 py-0.5 rounded-full text-[10px] font-medium shrink-0 ${
                                                                            isPopular
                                                                                ? 'bg-[#ff5e1a]/20 text-[#ff6a00] border border-[#ff5e1a]/35'
                                                                                : 'bg-white/[0.07] text-white/70'
                                                                        }`}
                                                                    >
                                                                        {pkg.badge}
                                                                    </span>
                                                                )}
                                                            </div>

                                                            <div className="flex items-baseline flex-wrap gap-x-1.5 gap-y-0.5">
                                                                <span className="text-2xl font-bold text-white tabular-nums">
                                                                    {pkg.price_tokens}
                                                                </span>
                                                                <span className="text-xs font-medium text-[#ff6a00]">
                                                                    Token
                                                                </span>
                                                                <span className="text-[11px] text-white/40 line-through tabular-nums">
                                                                    {pkg.price_vnd?.toLocaleString(
                                                                        'vi-VN'
                                                                    )}{' '}
                                                                    ₫
                                                                </span>
                                                            </div>

                                                            <ul className="space-y-2 text-xs text-white/60 pt-3 border-t border-white/[0.06]">
                                                                {pkg.features?.map(
                                                                    (f: string, idx: number) => (
                                                                        <li
                                                                            key={idx}
                                                                            className="flex items-start gap-2"
                                                                        >
                                                                            <CheckIcon
                                                                                size={13}
                                                                                className="text-[#ff6a00] shrink-0 mt-0.5"
                                                                            />
                                                                            <span className="leading-relaxed">
                                                                                {f}
                                                                            </span>
                                                                        </li>
                                                                    )
                                                                )}
                                                            </ul>
                                                        </div>

                                                        <div className="pt-5">
                                                            <button
                                                                type="button"
                                                                onClick={() => handleBuyVip(pkg.id)}
                                                                disabled={buyingVip || !canAfford}
                                                                className={`w-full h-10 rounded-xl text-xs flex items-center justify-center gap-1.5 transition-all ${
                                                                    canAfford
                                                                        ? `${PRIMARY_BTN_CLASS} cursor-pointer`
                                                                        : 'bg-white/[0.05] border border-white/[0.06] text-white/40 font-medium cursor-not-allowed'
                                                                }`}
                                                            >
                                                                {buyingVip && canAfford && (
                                                                    <SpinnerIcon size={13} />
                                                                )}
                                                                <span>
                                                                    {canAfford
                                                                        ? 'Kích hoạt ngay'
                                                                        : 'Không đủ Token'}
                                                                </span>
                                                            </button>
                                                        </div>
                                                    </div>
                                                )
                                            }
                                        )}
                                    </div>
                                </div>
                            </div>
                        )}

                        {/* TAB 6: ACCOUNT SETTINGS */}
                        {activeTab === 'settings' && (
                            <div className={`${GLASS_CARD_CLASS} space-y-6`}>
                                <div className="border-b border-white/[0.06] pb-5">
                                    <h1 className="text-lg font-semibold text-white">
                                        Cài đặt tài khoản
                                    </h1>
                                    <p className="text-xs text-white/50 mt-1">
                                        Cập nhật thông tin cá nhân, ảnh đại diện, đổi mật khẩu và quản lý
                                        bảo mật tài khoản.
                                    </p>
                                </div>

                                {settingsMsg && (
                                    <div
                                        role="status"
                                        className={`p-3.5 rounded-xl text-xs font-medium border flex items-center gap-2.5 ${
                                            settingsMsg.type === 'success'
                                                ? 'bg-emerald-500/10 border-emerald-500/25 text-emerald-300'
                                                : 'bg-rose-500/10 border-rose-500/25 text-rose-300'
                                        }`}
                                    >
                                        {settingsMsg.type === 'success' ? (
                                            <CheckIcon size={15} className="shrink-0" />
                                        ) : (
                                            <XIcon size={15} className="shrink-0" />
                                        )}
                                        <span>{settingsMsg.text}</span>
                                    </div>
                                )}

                                <form onSubmit={handleUpdateSettings} className="space-y-6">
                                    {/* Quản lý ảnh đại diện */}
                                    <div className="p-5 rounded-xl bg-white/[0.025] border border-white/[0.06] space-y-5">
                                        <div className="flex flex-col sm:flex-row items-center sm:items-start gap-5">
                                            <div className="shrink-0">
                                                <img
                                                    src={formatAvatarUrl(
                                                        avatarUrl || profileUser.avatar_url
                                                    )}
                                                    alt="Ảnh đại diện"
                                                    referrerPolicy="no-referrer"
                                                    onError={(e) => {
                                                        e.currentTarget.onerror = null
                                                        e.currentTarget.src = ROYAL_AVATARS[0]
                                                    }}
                                                    className="w-20 h-20 rounded-full object-cover bg-[#141419] ring-2 ring-[#ff5e1a]/70 ring-offset-4 ring-offset-[#09090b]"
                                                />
                                            </div>

                                            <div className="space-y-2 flex-1 text-center sm:text-left">
                                                <h2 className="text-sm font-semibold text-white">
                                                    Ảnh đại diện của bạn
                                                </h2>
                                                <p className="text-xs text-white/50">
                                                    Chọn từ bộ sưu tập có sẵn hoặc dán trực tiếp đường dẫn
                                                    ảnh bên dưới.
                                                </p>

                                                <div className="flex flex-wrap items-center justify-center sm:justify-start gap-2 pt-1.5">
                                                    <button
                                                        type="button"
                                                        disabled={savingSettings || !previousAvatarUrl}
                                                        onClick={handleRestoreProfileAvatar}
                                                        className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs font-medium transition-all ${
                                                            previousAvatarUrl
                                                                ? 'bg-[#ff5e1a]/15 border-[#ff5e1a]/30 text-[#ff6a00] hover:bg-[#ff5e1a]/25 cursor-pointer'
                                                                : 'bg-white/[0.03] border-white/[0.06] text-white/35 cursor-not-allowed'
                                                        }`}
                                                    >
                                                        <FaUndo className="text-[11px]" />
                                                        <span>Khôi phục ảnh cũ</span>
                                                    </button>

                                                    <button
                                                        type="button"
                                                        disabled={savingSettings}
                                                        onClick={handleResetDefaultProfileAvatar}
                                                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] text-white/70 hover:text-white text-xs font-medium transition-all cursor-pointer"
                                                    >
                                                        <FaSyncAlt className="text-[11px]" />
                                                        <span>Đặt lại mặc định</span>
                                                    </button>
                                                </div>
                                            </div>
                                        </div>

                                        {/* Mẫu có sẵn */}
                                        <div className="border-t border-white/[0.06] pt-4 space-y-3">
                                            <p className="block text-xs font-medium text-white/60">
                                                Ảnh đại diện gợi ý
                                            </p>
                                            <div className="flex items-center gap-3 overflow-x-auto py-1">
                                                {ROYAL_AVATARS.map((av, idx) => (
                                                    <button
                                                        key={idx}
                                                        type="button"
                                                        onClick={() => handleSelectPresetAvatar(av)}
                                                        aria-label={`Chọn ảnh đại diện mẫu ${idx + 1}`}
                                                        className={`w-11 h-11 rounded-full overflow-hidden transition-all shrink-0 cursor-pointer ${
                                                            avatarUrl === av
                                                                ? 'ring-2 ring-[#ff5e1a] ring-offset-2 ring-offset-[#09090b] opacity-100'
                                                                : 'ring-1 ring-white/15 opacity-60 hover:opacity-100'
                                                        }`}
                                                    >
                                                        <img
                                                            src={av}
                                                            alt={`Avatar mẫu ${idx + 1}`}
                                                            referrerPolicy="no-referrer"
                                                            className="w-full h-full object-cover"
                                                        />
                                                    </button>
                                                ))}
                                            </div>
                                            <div>
                                                <label
                                                    htmlFor="profile-avatar-url"
                                                    className="sr-only"
                                                >
                                                    Đường dẫn ảnh đại diện
                                                </label>
                                                <input
                                                    id="profile-avatar-url"
                                                    type="text"
                                                    value={avatarUrl}
                                                    onChange={(e) => setAvatarUrl(e.target.value)}
                                                    placeholder="Hoặc dán URL ảnh trực tiếp: https://.../avatar.jpg"
                                                    className={GLASS_INPUT_CLASS}
                                                />
                                            </div>
                                        </div>
                                    </div>

                                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                                        <div>
                                            <label
                                                htmlFor="profile-name"
                                                className="block text-xs font-medium text-white/65 mb-2"
                                            >
                                                Tên hiển thị
                                            </label>
                                            <input
                                                id="profile-name"
                                                type="text"
                                                required
                                                value={name}
                                                onChange={(e) => {
                                                    formDirtyRef.current = true
                                                    setName(e.target.value)
                                                }}
                                                className={GLASS_INPUT_CLASS}
                                            />
                                        </div>
                                        <div>
                                            <label
                                                htmlFor="profile-email"
                                                className="block text-xs font-medium text-white/65 mb-2"
                                            >
                                                Địa chỉ Email
                                            </label>
                                            <input
                                                id="profile-email"
                                                type="email"
                                                required
                                                value={email}
                                                onChange={(e) => {
                                                    formDirtyRef.current = true
                                                    setEmail(e.target.value)
                                                }}
                                                className={GLASS_INPUT_CLASS}
                                            />
                                        </div>
                                    </div>

                                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-5 border-t border-white/[0.06]">
                                        <div>
                                            <label
                                                htmlFor="profile-password"
                                                className="block text-xs font-medium text-white/65 mb-2"
                                            >
                                                Mật khẩu mới (bỏ trống nếu giữ nguyên)
                                            </label>
                                            <input
                                                id="profile-password"
                                                type="password"
                                                value={password}
                                                onChange={(e) => setPassword(e.target.value)}
                                                placeholder="Nhập mật khẩu mới..."
                                                className={GLASS_INPUT_CLASS}
                                            />
                                        </div>
                                        <div>
                                            <label
                                                htmlFor="profile-confirm-password"
                                                className="block text-xs font-medium text-white/65 mb-2"
                                            >
                                                Xác nhận mật khẩu mới
                                            </label>
                                            <input
                                                id="profile-confirm-password"
                                                type="password"
                                                value={confirmPassword}
                                                onChange={(e) => setConfirmPassword(e.target.value)}
                                                placeholder="Nhập lại mật khẩu mới..."
                                                className={GLASS_INPUT_CLASS}
                                            />
                                        </div>
                                    </div>

                                    {/* Trạng thái xác thực & bảo mật */}
                                    <div className="pt-5 border-t border-white/[0.06] space-y-2.5">
                                        <span className="block text-xs font-medium text-white/65">
                                            Trạng thái xác thực &amp; bảo mật
                                        </span>
                                        <div className="flex flex-wrap gap-3">
                                            <div className="inline-flex items-center gap-2 px-3.5 py-2.5 rounded-xl bg-white/[0.025] border border-white/[0.06] text-xs text-white/80">
                                                <MailIcon
                                                    size={14}
                                                    className="text-[#ff6a00] shrink-0"
                                                />
                                                <span>
                                                    Email đã xác thực:{' '}
                                                    {dashboard?.profile?.email ||
                                                        dashboard?.user?.email ||
                                                        email}
                                                </span>
                                                <CheckIcon
                                                    size={13}
                                                    className="text-emerald-400 shrink-0"
                                                />
                                            </div>
                                            <div className="inline-flex items-center gap-2 px-3.5 py-2.5 rounded-xl bg-emerald-500/[0.06] border border-emerald-500/20 text-xs text-emerald-300">
                                                <LockIcon size={14} className="shrink-0" />
                                                <span>Bảo mật: PBKDF2-SHA256 + JWT HttpOnly</span>
                                                <CheckIcon size={13} className="shrink-0" />
                                            </div>
                                        </div>
                                    </div>

                                    <div className="pt-2">
                                        <button
                                            type="submit"
                                            disabled={savingSettings}
                                            className={`inline-flex items-center justify-center gap-2 h-11 px-6 rounded-xl text-sm disabled:opacity-60 cursor-pointer ${PRIMARY_BTN_CLASS}`}
                                        >
                                            {savingSettings && <SpinnerIcon size={15} />}
                                            <span>
                                                {savingSettings
                                                    ? 'Đang lưu...'
                                                    : 'Lưu cài đặt tài khoản'}
                                            </span>
                                        </button>
                                    </div>
                                </form>
                            </div>
                        )}
                    </section>
                </div>
            </div>
        </div>
    )
}

export default ProfilePage
