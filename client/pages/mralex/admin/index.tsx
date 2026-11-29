import React, { useState, useEffect, useCallback, useRef } from 'react'
import Head from 'next/head'
import { useRouter } from 'next/router'
import Link from 'next/link'
import dynamic from 'next/dynamic'
import api, { extractApiError } from 'utils/api'
import { avatarUrl } from 'utils'
import { cdnAssetUrl } from 'lib/cdn'
import { AdminLayout, useAdminTheme } from 'components/admin/AdminLayout'
import {
  AdminPageId,
  DEFAULT_ADMIN_PAGE_ID,
  findAdminPage,
  isValidAdminPageId,
  resolveLegacyTabToPageId,
} from 'components/admin/nav/adminNavConfig'
import { AdmPageHeader } from 'components/admin/ui'
import {
  FaLock,
  FaUserShield,
  FaEye,
  FaEyeSlash,
  FaKey,
  FaTimes,
  FaCheckCircle,
  FaUpload,
  FaUndo,
  FaSyncAlt,
  FaCamera,
  FaSun,
  FaMoon,
} from 'react-icons/fa'

const AdminModuleSkeleton: React.FC = () => (
  <div className="space-y-4">
    <div className="h-9 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] w-1/3" />
    <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
      <div className="h-28 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)]" />
      <div className="h-28 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)]" />
      <div className="h-28 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)]" />
    </div>
    <div className="h-64 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)]" />
  </div>
)

const DashboardModule = dynamic(
  () => import('components/admin/DashboardModule').then((m) => m.DashboardModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const MoviesModule = dynamic(
  () => import('components/admin/MoviesModule').then((m) => m.MoviesModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const SourcesModule = dynamic(
  () => import('components/admin/SourcesModule').then((m) => m.SourcesModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const TaxonomyModule = dynamic(
  () => import('components/admin/TaxonomyModule').then((m) => m.TaxonomyModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const MediaModule = dynamic(
  () => import('components/admin/MediaModule').then((m) => m.MediaModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const UsersModule = dynamic(
  () => import('components/admin/UsersModule').then((m) => m.UsersModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const FeedbackModule = dynamic(
  () => import('components/admin/FeedbackModule').then((m) => m.FeedbackModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const MonetizationModule = dynamic(
  () => import('components/admin/MonetizationModule').then((m) => m.MonetizationModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const SettingsModule = dynamic(
  () => import('components/admin/SettingsModule').then((m) => m.SettingsModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const ChatManagementModule = dynamic(
  () => import('components/admin/ChatManagementModule').then((m) => m.ChatManagementModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const AppearanceModule = dynamic(
  () => import('components/admin/AppearanceModule').then((m) => m.AppearanceModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const AdsManagerModule = dynamic(
  () => import('components/admin/AdsManagerModule').then((m) => m.AdsManagerModule),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)
const WatchTogetherAdminModule = dynamic(
  () =>
    import('components/admin/watch/WatchTogetherAdminModule').then(
      (m) => m.WatchTogetherAdminModule
    ),
  { ssr: false, loading: () => <AdminModuleSkeleton /> }
)

const ADMIN_AVATAR_PRESETS = [
  '/branding/meo-avatar.webp',
  'https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=250&q=80',
  'https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?auto=format&fit=crop&w=250&q=80',
  'https://images.unsplash.com/photo-1517841905240-472988babdf9?auto=format&fit=crop&w=250&q=80',
  'https://images.unsplash.com/photo-1535713875002-d1d0cf377fde?auto=format&fit=crop&w=250&q=80',
]

export const AdminPage: React.FC = () => {
  const router = useRouter()
  const { theme, toggleTheme } = useAdminTheme()

  const [currentPageId, setCurrentPageId] = useState<AdminPageId>(DEFAULT_ADMIN_PAGE_ID)
  const [adsSubTab, setAdsSubTab] = useState<'ads' | 'popunder_10'>('ads')
  const [overviewData, setOverviewData] = useState<any>(null)
  const [todayViews, setTodayViews] = useState<number>(0)
  const [movies, setMovies] = useState<any[]>([])

  // Admin Security Gate
  const [checkingAuth, setCheckingAuth] = useState(true)
  const [isAuthenticated, setIsAuthenticated] = useState(false)
  const [adminUser, setAdminUser] = useState<{
    username: string
    email: string
    name: string
    avatar_url?: string
    previous_avatar_url?: string
  }>({
    username: 'admin',
    email: 'admin@meophim.vip',
    name: 'Super Admin',
    avatar_url: '',
    previous_avatar_url: '',
  })

  // Admin Login Form
  const [loginUsername, setLoginUsername] = useState('')
  const [loginPassword, setLoginPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [loginError, setLoginError] = useState<string | null>(null)
  const [loggingIn, setLoggingIn] = useState(false)
  const [sessionExpiredToast, setSessionExpiredToast] = useState<string | null>(null)

  // Admin Profile, Avatar & Password Modal
  const [showPwdModal, setShowPwdModal] = useState(false)
  const [currentPassword, setCurrentPassword] = useState('')
  const [newUsername, setNewUsername] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [pwdMsg, setPwdMsg] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)
  const [savingPwd, setSavingPwd] = useState(false)

  // Avatar Management State
  const [avatarInput, setAvatarInput] = useState('')
  const [uploadingAvatar, setUploadingAvatar] = useState(false)
  const [restoringAvatar, setRestoringAvatar] = useState(false)
  const [avatarMsg, setAvatarMsg] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)
  const avatarFileRef = useRef<HTMLInputElement>(null)

  // Sync currentPageId from URL (?p=<pageId> or legacy ?tab=&sub=)
  useEffect(() => {
    if (!router.isReady) return
    const rawP = typeof router.query.p === 'string' ? router.query.p : ''
    if (isValidAdminPageId(rawP)) {
      setCurrentPageId(rawP)
      return
    }
    if (rawP) {
      const resolvedFromP = resolveLegacyTabToPageId(rawP)
      setCurrentPageId(resolvedFromP)
      router.replace(`/mralex/admin?p=${encodeURIComponent(resolvedFromP)}`, undefined, { shallow: true })
      return
    }
    const rawTab = typeof router.query.tab === 'string' ? router.query.tab : ''
    const rawSub = typeof router.query.sub === 'string' ? router.query.sub : ''
    if (rawTab) {
      const resolved = resolveLegacyTabToPageId(rawTab, rawSub)
      if (rawSub.toLowerCase() === 'popunder_10') {
        setAdsSubTab('popunder_10')
      }
      setCurrentPageId(resolved)
      router.replace(`/mralex/admin?p=${encodeURIComponent(resolved)}`, undefined, { shallow: true })
      return
    }
    setCurrentPageId(DEFAULT_ADMIN_PAGE_ID)
  }, [router, router.isReady, router.query.p, router.query.tab, router.query.sub])

  const handleSelectPage = useCallback(
    (pageId: AdminPageId) => {
      if (pageId !== 'ads.popup') {
        setAdsSubTab('ads')
      }
      setCurrentPageId(pageId)
      const targetUrl = `/mralex/admin?p=${encodeURIComponent(pageId)}`
      if (router.query.p === pageId) {
        router.replace(targetUrl, undefined, { shallow: true })
      } else {
        router.push(targetUrl, undefined, { shallow: true })
      }
    },
    [router]
  )

  const handleAdsSubTabChange = useCallback(
    (sub: 'ads' | 'vip_promo' | 'popunder_10') => {
      if (sub === 'vip_promo') {
        setAdsSubTab('ads')
        handleSelectPage('ads.vip_promo')
      } else if (sub === 'popunder_10') {
        setAdsSubTab('popunder_10')
        handleSelectPage('ads.popup')
      } else {
        setAdsSubTab('ads')
        if (currentPageId === 'ads.vip_promo') {
          handleSelectPage('ads.page')
        }
      }
    },
    [currentPageId, handleSelectPage]
  )

  const handleLegacySwitch = useCallback(
    (rawTab: string) => {
      const resolved = resolveLegacyTabToPageId(rawTab)
      handleSelectPage(resolved)
    },
    [handleSelectPage]
  )

  const loadData = useCallback(async () => {
    try {
      const [ovRes, mvRes, rtRes] = await Promise.allSettled([
        api.get('/api/admin-suite/overview/'),
        api.get('/api/admin-suite/movies/?page_size=25'),
        api.get('/api/admin-suite/dashboard/realtime/'),
      ])

      let ovData: any = null
      if (ovRes.status === 'fulfilled') {
        ovData = ovRes.value.data
        setOverviewData(ovData)
      }

      if (mvRes.status === 'fulfilled') {
        setMovies(mvRes.value.data?.results || mvRes.value.data?.movies || [])
      }

      const rtViews = rtRes.status === 'fulfilled' ? rtRes.value.data?.views_today : undefined
      setTodayViews(Number(rtViews ?? ovData?.totals?.views_total ?? ovData?.metrics?.today_views ?? 0))
    } catch (err: any) {
      if (err?.status === 401 || err?.status === 403) {
        localStorage.removeItem('meophim_admin_token')
        localStorage.removeItem('meophim_admin_refresh_token')
        setIsAuthenticated(false)
      }
    }
  }, [])

  // Listen for admin session expiry events
  useEffect(() => {
    const handleExpired = (e: any) => {
      const msg = e?.detail?.message || 'Phiên làm việc quản trị đã hết hạn, vui lòng đăng nhập lại.'
      setSessionExpiredToast(msg)
      setIsAuthenticated(false)
    }
    if (typeof window !== 'undefined') {
      window.addEventListener('admin_session_expired', handleExpired)
      return () => window.removeEventListener('admin_session_expired', handleExpired)
    }
  }, [])

  // Verify existing admin session on mount
  useEffect(() => {
    const token = typeof window !== 'undefined' ? localStorage.getItem('meophim_admin_token') : null
    if (!token) {
      setCheckingAuth(false)
      setIsAuthenticated(false)
      return
    }
    api
      .get('/api/admin-suite/auth/verify/')
      .then((res) => {
        if (res.data?.authenticated) {
          const avUrl = res.data.avatar_url || ''
          const prevAvUrl = res.data.previous_avatar_url || ''
          setAdminUser({
            username: res.data.username || 'admin',
            email: res.data.email || '',
            name: res.data.name || 'Super Admin',
            avatar_url: avUrl,
            previous_avatar_url: prevAvUrl,
          })
          setAvatarInput(avUrl)
          setNewUsername(res.data.username || 'admin')
          setIsAuthenticated(true)
          loadData()
        } else {
          localStorage.removeItem('meophim_admin_token')
          localStorage.removeItem('meophim_admin_refresh_token')
          setIsAuthenticated(false)
        }
      })
      .catch(() => {
        localStorage.removeItem('meophim_admin_token')
        localStorage.removeItem('meophim_admin_refresh_token')
        setIsAuthenticated(false)
      })
      .finally(() => {
        setCheckingAuth(false)
      })
  }, [loadData])

  const handleAdminLogin = async (e: React.FormEvent) => {
    e.preventDefault()
    setLoginError(null)
    setSessionExpiredToast(null)
    setLoggingIn(true)
    try {
      const res = await api.post('/api/admin-suite/auth/login/', {
        username: loginUsername.trim(),
        password: loginPassword,
      })
      const d = res.data
      if (d?.token) {
        localStorage.setItem('meophim_admin_token', d.token)
        const refreshToken = d.refresh || d.refresh_token
        if (refreshToken) {
          localStorage.setItem('meophim_admin_refresh_token', refreshToken)
        }

        setAdminUser({
          username: d.username || loginUsername,
          email: d.email || '',
          name: d.name || 'Super Admin',
          avatar_url: d.avatar_url || '',
          previous_avatar_url: d.previous_avatar_url || '',
        })
        setAvatarInput(d.avatar_url || '')
        setNewUsername(d.username || loginUsername)
        setIsAuthenticated(true)
        setLoginPassword('')
        loadData()
      }
    } catch (err: any) {
      const msg = extractApiError(err)
      if (msg === 'Bad Request' || err?.status === 400) {
        if (process.env.NODE_ENV === 'development') {
          setLoginError('Lỗi 400 Bad Request: Kiểm tra ALLOWED_HOSTS hoặc cấu hình Nginx.')
        } else {
          setLoginError('Yêu cầu không hợp lệ hoặc máy chủ từ chối kết nối. Vui lòng thử lại.')
        }
      } else {
        setLoginError(msg)
      }
    } finally {
      setLoggingIn(false)
    }
  }

  const handleAdminLogout = async () => {
    try {
      await fetch('/api/users/logout/', {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
      })
    } catch {
      // Clear local session even if offline
    } finally {
      if (typeof window !== 'undefined') {
        localStorage.removeItem('meophim_admin_token')
        localStorage.removeItem('meophim_admin_refresh_token')
      }
      setIsAuthenticated(false)
      setOverviewData(null)
    }
  }

  const handleChangeAdminPassword = async (e: React.FormEvent) => {
    e.preventDefault()
    setPwdMsg(null)
    setSavingPwd(true)
    try {
      const res = await api.post('/api/admin-suite/auth/change-password/', {
        current_password: currentPassword,
        new_username: newUsername.trim(),
        new_password: newPassword.trim(),
      })
      if (res.data?.token) {
        localStorage.setItem('meophim_admin_token', res.data.token)
      }
      if (res.data?.username) {
        setAdminUser((prev) => ({ ...prev, username: res.data.username }))
      }
      setCurrentPassword('')
      setNewPassword('')
      setPwdMsg({ type: 'ok', text: res.data?.detail || 'Đã cập nhật mật khẩu Admin thành công!' })
    } catch (err: any) {
      setPwdMsg({ type: 'err', text: extractApiError(err) })
    } finally {
      setSavingPwd(false)
    }
  }

  const handleUploadAvatarFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    setUploadingAvatar(true)
    setAvatarMsg(null)
    try {
      const fd = new FormData()
      fd.append('file', file)
      const uploadRes = await api.post('/api/admin-suite/media/upload-image/', fd)
      const uploadedUrl = uploadRes.data?.url
      if (uploadedUrl) {
        const updateRes = await api.post('/api/admin-suite/auth/avatar/', {
          action: 'update',
          avatar_url: uploadedUrl,
        })
        setAdminUser((prev) => ({
          ...prev,
          avatar_url: updateRes.data.avatar_url,
          previous_avatar_url: updateRes.data.previous_avatar_url,
        }))
        setAvatarInput(updateRes.data.avatar_url)
        setAvatarMsg({ type: 'ok', text: 'Tải lên & cập nhật Avatar Admin thành công!' })
      }
    } catch (err: any) {
      setAvatarMsg({ type: 'err', text: extractApiError(err) })
    } finally {
      setUploadingAvatar(false)
      if (avatarFileRef.current) avatarFileRef.current.value = ''
    }
  }

  const handleRestorePreviousAvatar = async () => {
    setRestoringAvatar(true)
    setAvatarMsg(null)
    try {
      const res = await api.post('/api/admin-suite/auth/avatar/', { action: 'restore' })
      setAdminUser((prev) => ({
        ...prev,
        avatar_url: res.data.avatar_url,
        previous_avatar_url: res.data.previous_avatar_url,
      }))
      setAvatarInput(res.data.avatar_url)
      setAvatarMsg({ type: 'ok', text: res.data?.detail || 'Đã khôi phục về ảnh avatar cũ thành công!' })
    } catch (err: any) {
      setAvatarMsg({ type: 'err', text: extractApiError(err) })
    } finally {
      setRestoringAvatar(false)
    }
  }

  const handleResetDefaultAvatar = async () => {
    setRestoringAvatar(true)
    setAvatarMsg(null)
    try {
      const res = await api.post('/api/admin-suite/auth/avatar/', { action: 'reset_default' })
      setAdminUser((prev) => ({
        ...prev,
        avatar_url: '',
        previous_avatar_url: res.data.previous_avatar_url,
      }))
      setAvatarInput('')
      setAvatarMsg({ type: 'ok', text: 'Đã khôi phục về avatar mặc định của hệ thống!' })
    } catch (err: any) {
      setAvatarMsg({ type: 'err', text: extractApiError(err) })
    } finally {
      setRestoringAvatar(false)
    }
  }

  const handleSaveAvatarUrl = async () => {
    if (!avatarInput.trim()) return
    setRestoringAvatar(true)
    setAvatarMsg(null)
    try {
      const res = await api.post('/api/admin-suite/auth/avatar/', {
        action: 'update',
        avatar_url: avatarInput.trim(),
      })
      setAdminUser((prev) => ({
        ...prev,
        avatar_url: res.data.avatar_url,
        previous_avatar_url: res.data.previous_avatar_url,
      }))
      setAvatarMsg({ type: 'ok', text: 'Đã cập nhật Avatar Admin thành công!' })
    } catch (err: any) {
      setAvatarMsg({ type: 'err', text: extractApiError(err) })
    } finally {
      setRestoringAvatar(false)
    }
  }

  const handleSelectPresetAvatar = async (url: string) => {
    setAvatarInput(url)
    setRestoringAvatar(true)
    setAvatarMsg(null)
    try {
      const res = await api.post('/api/admin-suite/auth/avatar/', {
        action: 'update',
        avatar_url: url,
      })
      setAdminUser((prev) => ({
        ...prev,
        avatar_url: res.data.avatar_url,
        previous_avatar_url: res.data.previous_avatar_url,
      }))
      setAvatarMsg({ type: 'ok', text: 'Đã chọn mẫu avatar mới!' })
    } catch (err: any) {
      setAvatarMsg({ type: 'err', text: extractApiError(err) })
    } finally {
      setRestoringAvatar(false)
    }
  }

  if (checkingAuth) {
    return (
      <div
        className="adm-root flex items-center justify-center text-sm font-semibold text-[var(--adm-accent)]"
        data-theme={theme}
      >
        Đang kiểm tra quyền truy cập Quản Trị Viên...
      </div>
    )
  }

  // ADMIN LOGIN SCREEN (CLASSIC LIGHT/DARK, NO ANIMATION)
  if (!isAuthenticated) {
    return (
      <>
        <Head>
          <title>Cổng Quản Trị Hệ Thống | MeoPhim CMS</title>
          <meta name="robots" content="noindex, nofollow" />
        </Head>
        <div
          className="adm-root flex items-center justify-center p-4 relative"
          data-theme={theme}
        >
          <button
            type="button"
            onClick={toggleTheme}
            className="fixed top-4 right-4 inline-flex items-center gap-1.5 px-3 py-1.5 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)] text-xs font-medium text-[var(--adm-text)] cursor-pointer"
          >
            {theme === 'light' ? (
              <>
                <FaMoon className="text-[var(--adm-accent)]" />
                <span>Chế độ Tối</span>
              </>
            ) : (
              <>
                <FaSun className="text-[var(--adm-accent)]" />
                <span>Chế độ Sáng</span>
              </>
            )}
          </button>

          <div className="w-full max-w-md rounded-md border border-[var(--adm-border)] bg-[var(--adm-surface)] p-7 sm:p-8">
            <div className="flex flex-col items-center text-center mb-6">
              <img
                src={cdnAssetUrl('/branding/meo-avatar.webp')}
                onError={(e: any) => {
                  e.currentTarget.onerror = null
                  e.currentTarget.src = cdnAssetUrl('/branding/meo-avatar.png')
                }}
                alt="MeoPhim Logo"
                className="w-16 h-16 rounded-full object-cover border border-[var(--adm-accent)] mb-3"
              />
              <span className="text-[10px] font-bold uppercase tracking-widest text-[var(--adm-accent)] px-2.5 py-0.5 rounded border border-[var(--adm-border)] bg-[var(--adm-accent-soft)] mb-2">
                Hệ thống quản trị nội bộ
              </span>
              <h1 className="adm-serif text-2xl font-bold text-[var(--adm-text)]">
                MeoPhim Admin Portal
              </h1>
              <p className="text-xs text-[var(--adm-text-muted)] mt-1">
                Vui lòng nhập Tài khoản &amp; Mật khẩu Quản trị viên để truy cập bảng điều khiển.
              </p>
            </div>

            {sessionExpiredToast && (
              <div className="mb-4 p-3 rounded border border-[var(--adm-warning)]/50 bg-[var(--adm-warning-soft)] text-[var(--adm-warning)] text-xs font-semibold flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <FaLock className="shrink-0" />
                  <span>{sessionExpiredToast}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setSessionExpiredToast(null)}
                  className="ml-2 cursor-pointer"
                >
                  <FaTimes />
                </button>
              </div>
            )}

            {loginError && (
              <div className="mb-4 p-3 rounded border border-[var(--adm-danger)]/50 bg-[var(--adm-danger-soft)] text-[var(--adm-danger)] text-xs font-semibold flex items-center gap-2">
                <FaLock className="shrink-0" />
                <span>{loginError}</span>
              </div>
            )}

            <form onSubmit={handleAdminLogin} className="space-y-4 text-xs">
              <div>
                <label className="block text-[var(--adm-text)] font-semibold mb-1.5">
                  Tài khoản Admin (Username / Email)
                </label>
                <div className="relative">
                  <input
                    type="text"
                    required
                    value={loginUsername}
                    onChange={(e) => setLoginUsername(e.target.value)}
                    placeholder="Nhập tên tài khoản hoặc email..."
                    className="w-full rounded border px-3.5 py-2.5 font-medium pr-9"
                  />
                  <FaUserShield className="absolute right-3 top-3 text-[var(--adm-text-muted)]" />
                </div>
              </div>

              <div>
                <label className="block text-[var(--adm-text)] font-semibold mb-1.5">
                  Mật khẩu Quản trị
                </label>
                <div className="relative">
                  <input
                    type={showPassword ? 'text' : 'password'}
                    required
                    value={loginPassword}
                    onChange={(e) => setLoginPassword(e.target.value)}
                    placeholder="Nhập mật khẩu..."
                    className="w-full rounded border px-3.5 py-2.5 font-medium pr-9"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword(!showPassword)}
                    className="absolute right-3 top-3 text-[var(--adm-text-muted)] cursor-pointer"
                  >
                    {showPassword ? <FaEyeSlash /> : <FaEye />}
                  </button>
                </div>
              </div>

              <button
                type="submit"
                disabled={loggingIn}
                className="w-full mt-2 py-2.5 px-4 rounded bg-[var(--adm-accent)] text-[var(--adm-accent-fg)] font-bold text-xs disabled:opacity-50 flex items-center justify-center gap-2 cursor-pointer"
              >
                <FaLock className="text-xs" />
                <span>{loggingIn ? 'Đang xác thực...' : 'Đăng Nhập Quản Trị'}</span>
              </button>
            </form>

            <div className="mt-6 pt-4 border-t border-[var(--adm-border)] text-center">
              <Link href="/phimhay">
                <a className="text-xs text-[var(--adm-text-muted)] hover:text-[var(--adm-accent)]">
                  &larr; Quay lại Trang Chủ Phim
                </a>
              </Link>
            </div>
          </div>
        </div>
      </>
    )
  }

  const activePageMeta = findAdminPage(currentPageId)
  const pendingReportsCount = overviewData?.metrics?.pending_reports ?? 0

  const renderPageContent = () => {
    switch (currentPageId) {
      // 1. TỔNG QUAN
      case 'overview.dashboard':
        return <DashboardModule overviewData={overviewData} onSwitchTab={handleLegacySwitch} />
      case 'overview.audit':
        return (
          <div>
            <AdmPageHeader
              title={activePageMeta.label}
              subtitle={activePageMeta.description}
            />
            <SettingsModule sectionFilter="audit" hideHeader />
          </div>
        )

      // 2. KHO PHIM
      case 'movies.list':
        return <MoviesModule movies={movies} onRefresh={loadData} />
      case 'movies.sources':
        return <SourcesModule movies={movies} onRefresh={loadData} />
      case 'movies.taxonomy':
        return <TaxonomyModule externalSubTab="categories" hideSubTabs />
      case 'movies.collections':
        return <TaxonomyModule externalSubTab="collections" hideSubTabs />
      case 'movies.actors':
        return <TaxonomyModule externalSubTab="people" hideSubTabs />

      // 3. TRANG CHỦ
      case 'homepage.hero':
        return (
          <AppearanceModule
            externalSubTab="hero"
            hideSubTabs
            onOpenAdsPromo={() => handleSelectPage('ads.vip_promo')}
          />
        )
      case 'homepage.theme':
        return (
          <AppearanceModule
            externalSubTab="theme"
            hideSubTabs
            onOpenAdsPromo={() => handleSelectPage('ads.vip_promo')}
          />
        )
      case 'homepage.spotlight':
        return (
          <AppearanceModule
            externalSubTab="spotlight_community"
            hideSubTabs
            onOpenAdsPromo={() => handleSelectPage('ads.vip_promo')}
          />
        )
      case 'homepage.footer':
        return (
          <div>
            <AdmPageHeader
              title={activePageMeta.label}
              subtitle={activePageMeta.description}
            />
            <SettingsModule sectionFilter="footer" hideHeader />
          </div>
        )

      // 4. QUẢNG CÁO
      case 'ads.page':
        return (
          <AdsManagerModule
            initialSubTab="ads"
            placementGroup="page"
            onSubTabChange={handleAdsSubTabChange}
          />
        )
      case 'ads.player':
        return (
          <AdsManagerModule
            initialSubTab="ads"
            placementGroup="player"
            onSubTabChange={handleAdsSubTabChange}
          />
        )
      case 'ads.video':
        return (
          <AdsManagerModule
            initialSubTab="ads"
            placementGroup="video"
            onSubTabChange={handleAdsSubTabChange}
          />
        )
      case 'ads.popup':
        return (
          <AdsManagerModule
            initialSubTab={adsSubTab}
            placementGroup="popup"
            onSubTabChange={handleAdsSubTabChange}
          />
        )
      case 'ads.vip_promo':
        return (
          <AdsManagerModule
            initialSubTab="vip_promo"
            onSubTabChange={handleAdsSubTabChange}
          />
        )

      // 5. THU THẬP PHIM
      case 'crawler.auto':
        return <MediaModule movies={movies} externalTab="crawler" />

      // 6. NGƯỜI DÙNG
      case 'users.accounts':
        return <UsersModule />
      case 'users.comments':
        return <FeedbackModule externalSubTab="comments" hideSubTabs />
      case 'users.chat':
        return <ChatManagementModule />
      case 'users.reports':
        return <FeedbackModule externalSubTab="reports" hideSubTabs />

      // 7. XEM CÙNG NHAU
      case 'wt.rooms':
        return <WatchTogetherAdminModule section="rooms" />
      case 'wt.moderation':
        return <WatchTogetherAdminModule section="moderation" />
      case 'wt.settings':
        return <WatchTogetherAdminModule section="settings" />

      // 8. DOANH THU
      case 'revenue.vip':
        return <MonetizationModule initialTab="vip" />

      // 9. HỆ THỐNG
      case 'system.branding':
        return (
          <div>
            <AdmPageHeader
              title={activePageMeta.label}
              subtitle={activePageMeta.description}
            />
            <SettingsModule sectionFilter="branding" hideHeader />
          </div>
        )
      case 'system.player':
        return (
          <div>
            <AdmPageHeader
              title={activePageMeta.label}
              subtitle={activePageMeta.description}
            />
            <SettingsModule sectionFilter="player" hideHeader />
          </div>
        )
      case 'system.cdn':
        return (
          <div>
            <AdmPageHeader
              title={activePageMeta.label}
              subtitle={activePageMeta.description}
            />
            <SettingsModule sectionFilter="cdn" hideHeader />
          </div>
        )
      case 'system.security':
        return (
          <div>
            <AdmPageHeader
              title={activePageMeta.label}
              subtitle={activePageMeta.description}
            />
            <SettingsModule sectionFilter="security" hideHeader />
          </div>
        )
      case 'system.cache':
        return (
          <div>
            <AdmPageHeader
              title={activePageMeta.label}
              subtitle={activePageMeta.description}
            />
            <SettingsModule sectionFilter="cache" hideHeader />
          </div>
        )
      default:
        return <DashboardModule overviewData={overviewData} onSwitchTab={handleLegacySwitch} />
    }
  }

  return (
    <>
      <Head>
        <title>{activePageMeta.label} | MeoPhim CMS</title>
        <meta
          name="description"
          content="Trang quản trị toàn diện hệ thống streaming phim, nội dung, người dùng và doanh thu."
        />
        <meta name="robots" content="noindex, nofollow" />
      </Head>

      <AdminLayout
        currentPageId={currentPageId}
        onSelectPage={handleSelectPage}
        todayViews={todayViews}
        pendingReports={pendingReportsCount}
        adminUsername={adminUser.username}
        adminAvatar={adminUser.avatar_url}
        theme={theme}
        onToggleTheme={toggleTheme}
        onOpenPasswordModal={() => {
          setPwdMsg(null)
          setAvatarMsg(null)
          setShowPwdModal(true)
        }}
        onLogout={handleAdminLogout}
      >
        {sessionExpiredToast && (
          <div className="mb-5 p-3.5 rounded border border-[var(--adm-warning)]/50 bg-[var(--adm-warning-soft)] text-[var(--adm-warning)] text-xs font-semibold flex items-center justify-between">
            <div className="flex items-center gap-2">
              <FaLock className="shrink-0" />
              <span>{sessionExpiredToast}</span>
            </div>
            <button
              type="button"
              onClick={() => setSessionExpiredToast(null)}
              className="ml-3 cursor-pointer"
            >
              <FaTimes />
            </button>
          </div>
        )}

        {renderPageContent()}

        {/* MODAL HỒ SƠ, AVATAR & BẢO MẬT ADMIN */}
        {showPwdModal && (
          <div
            className="fixed inset-0 z-50 adm-modal-backdrop flex items-center justify-center p-3 sm:p-5"
            onClick={() => setShowPwdModal(false)}
          >
            <div
              className="bg-[var(--adm-surface)] border border-[var(--adm-border)] rounded-md max-w-lg w-full max-h-[90vh] overflow-y-auto p-5 sm:p-6 space-y-5"
              onClick={(e) => e.stopPropagation()}
            >
              {/* Modal Header */}
              <div className="flex items-center justify-between border-b border-[var(--adm-border)] pb-3">
                <div className="flex items-center gap-2 text-[var(--adm-accent)] font-bold text-sm">
                  <FaUserShield className="text-base" />
                  <span className="adm-serif text-base text-[var(--adm-text)]">
                    Hồ Sơ &amp; Bảo Mật Quản Trị Viên
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setShowPwdModal(false)}
                  className="text-[var(--adm-text-muted)] hover:text-[var(--adm-text)] p-1 rounded cursor-pointer"
                >
                  <FaTimes />
                </button>
              </div>

              {avatarMsg && (
                <div
                  className={`p-3 rounded text-xs font-semibold flex items-center gap-2 border ${
                    avatarMsg.type === 'ok'
                      ? 'bg-[var(--adm-success-soft)] border-[var(--adm-success)]/40 text-[var(--adm-success)]'
                      : 'bg-[var(--adm-danger-soft)] border-[var(--adm-danger)]/40 text-[var(--adm-danger)]'
                  }`}
                >
                  {avatarMsg.type === 'ok' && <FaCheckCircle className="shrink-0" />}
                  <span>{avatarMsg.text}</span>
                </div>
              )}

              {/* PHẦN 1: QUẢN LÝ & KHÔI PHỤC AVATAR */}
              <div className="p-4 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] space-y-4">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2 text-xs font-bold text-[var(--adm-text)]">
                    <FaCamera className="text-[var(--adm-accent)]" />
                    <span>Ảnh Đại Diện (Avatar Admin)</span>
                  </div>
                  <span className="text-[10px] px-2 py-0.5 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)] text-[var(--adm-text-muted)] font-semibold">
                    {adminUser.avatar_url ? 'Ảnh tùy biến' : 'Ảnh mặc định'}
                  </span>
                </div>

                <div className="flex flex-col sm:flex-row items-center sm:items-start gap-4">
                  <img
                    src={avatarUrl(adminUser.avatar_url)}
                    alt="Admin Avatar"
                    className="w-20 h-20 rounded-full object-cover border-2 border-[var(--adm-accent)] shrink-0"
                    onError={(e) => {
                      ;(e.target as HTMLImageElement).src = cdnAssetUrl('/branding/meo-avatar.webp')
                    }}
                  />

                  <div className="flex-1 space-y-2.5 w-full">
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        type="file"
                        ref={avatarFileRef}
                        accept="image/*"
                        className="hidden"
                        onChange={handleUploadAvatarFile}
                      />
                      <button
                        type="button"
                        disabled={uploadingAvatar}
                        onClick={() => avatarFileRef.current?.click()}
                        className="px-3 py-1.5 rounded bg-[var(--adm-accent)] text-[var(--adm-accent-fg)] font-semibold text-xs flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                      >
                        <FaUpload />
                        <span>{uploadingAvatar ? 'Đang tải...' : 'Tải ảnh mới'}</span>
                      </button>

                      <button
                        type="button"
                        disabled={restoringAvatar || !adminUser.previous_avatar_url}
                        onClick={handleRestorePreviousAvatar}
                        className="px-3 py-1.5 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)] text-[var(--adm-text)] font-medium text-xs flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
                      >
                        <FaUndo />
                        <span>Khôi phục ảnh cũ</span>
                      </button>

                      <button
                        type="button"
                        disabled={restoringAvatar || !adminUser.avatar_url}
                        onClick={handleResetDefaultAvatar}
                        className="px-2.5 py-1.5 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)] text-[var(--adm-text-muted)] text-xs flex items-center gap-1 disabled:opacity-40 cursor-pointer"
                      >
                        <FaSyncAlt className="text-[10px]" />
                        <span>Mặc định</span>
                      </button>
                    </div>

                    {adminUser.previous_avatar_url && (
                      <div className="flex items-center gap-2 p-2 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)] text-[11px]">
                        <img
                          src={avatarUrl(adminUser.previous_avatar_url)}
                          alt="Avatar Cũ"
                          className="w-7 h-7 rounded-full object-cover border border-[var(--adm-border)] shrink-0"
                          onError={(e) => {
                            ;(e.target as HTMLImageElement).src = cdnAssetUrl('/branding/meo-avatar.webp')
                          }}
                        />
                        <div className="truncate">
                          <span className="text-[var(--adm-text-muted)] block text-[10px]">
                            Avatar đã lưu trước đó:
                          </span>
                          <span className="text-[var(--adm-accent)] font-mono text-[10px] truncate block max-w-[200px]">
                            {adminUser.previous_avatar_url}
                          </span>
                        </div>
                      </div>
                    )}
                  </div>
                </div>

                <div className="space-y-1.5 pt-1">
                  <label className="block text-[11px] text-[var(--adm-text-muted)] font-semibold">
                    Hoặc dán trực tiếp đường dẫn URL ảnh avatar:
                  </label>
                  <div className="flex items-center gap-2">
                    <input
                      type="text"
                      value={avatarInput}
                      onChange={(e) => setAvatarInput(e.target.value)}
                      placeholder="https://.../avatar.jpg"
                      className="flex-1 rounded border px-3 py-1.5 font-mono text-xs"
                    />
                    <button
                      type="button"
                      disabled={restoringAvatar || !avatarInput.trim()}
                      onClick={handleSaveAvatarUrl}
                      className="px-3 py-1.5 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)] text-[var(--adm-accent)] text-xs font-semibold whitespace-nowrap disabled:opacity-40 cursor-pointer"
                    >
                      Lưu URL
                    </button>
                  </div>
                </div>

                <div className="pt-1">
                  <span className="text-[10px] text-[var(--adm-text-muted)] font-semibold block mb-1.5">
                    Chọn nhanh ảnh đại diện mẫu:
                  </span>
                  <div className="flex items-center gap-2 overflow-x-auto pb-1">
                    {ADMIN_AVATAR_PRESETS.map((av, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => handleSelectPresetAvatar(av)}
                        className={`w-9 h-9 rounded-full overflow-hidden border-2 shrink-0 cursor-pointer ${
                          adminUser.avatar_url === av
                            ? 'border-[var(--adm-accent)]'
                            : 'border-[var(--adm-border)] opacity-75 hover:opacity-100'
                        }`}
                      >
                        <img src={av} alt="Preset" className="w-full h-full object-cover" />
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              {/* PHẦN 2: ĐỔI TÀI KHOẢN & MẬT KHẨU ADMIN */}
              <div className="p-4 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] space-y-3.5">
                <div className="flex items-center gap-2 text-xs font-bold text-[var(--adm-text)]">
                  <FaKey className="text-[var(--adm-accent)]" />
                  <span>Tài Khoản &amp; Mật Khẩu Quản Trị</span>
                </div>

                {pwdMsg && (
                  <div
                    className={`p-3 rounded text-xs font-semibold flex items-center gap-2 border ${
                      pwdMsg.type === 'ok'
                        ? 'bg-[var(--adm-success-soft)] border-[var(--adm-success)]/40 text-[var(--adm-success)]'
                        : 'bg-[var(--adm-danger-soft)] border-[var(--adm-danger)]/40 text-[var(--adm-danger)]'
                    }`}
                  >
                    {pwdMsg.type === 'ok' && <FaCheckCircle className="shrink-0" />}
                    <span>{pwdMsg.text}</span>
                  </div>
                )}

                <form onSubmit={handleChangeAdminPassword} className="space-y-3 text-xs">
                  <div>
                    <label className="block text-[var(--adm-text-muted)] font-semibold mb-1">
                      Tên Tài Khoản Admin (Username)
                    </label>
                    <input
                      type="text"
                      required
                      value={newUsername}
                      onChange={(e) => setNewUsername(e.target.value)}
                      className="w-full rounded border px-3 py-2 font-medium"
                    />
                  </div>

                  <div>
                    <label className="block text-[var(--adm-text-muted)] font-semibold mb-1">
                      Mật Khẩu Admin Hiện Tại *
                    </label>
                    <input
                      type="password"
                      required
                      value={currentPassword}
                      onChange={(e) => setCurrentPassword(e.target.value)}
                      placeholder="Nhập mật khẩu đang dùng..."
                      className="w-full rounded border px-3 py-2 font-medium"
                    />
                  </div>

                  <div>
                    <label className="block text-[var(--adm-text-muted)] font-semibold mb-1">
                      Mật Khẩu Mới (Tối thiểu 6 ký tự) *
                    </label>
                    <input
                      type="password"
                      required
                      value={newPassword}
                      onChange={(e) => setNewPassword(e.target.value)}
                      placeholder="Nhập mật khẩu mới..."
                      className="w-full rounded border px-3 py-2 font-medium"
                    />
                  </div>

                  <div className="flex items-center justify-end gap-2 pt-2">
                    <button
                      type="button"
                      onClick={() => setShowPwdModal(false)}
                      className="px-4 py-2 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)] text-[var(--adm-text)] font-medium text-xs cursor-pointer"
                    >
                      Đóng
                    </button>
                    <button
                      type="submit"
                      disabled={savingPwd}
                      className="px-5 py-2 rounded bg-[var(--adm-accent)] text-[var(--adm-accent-fg)] font-bold text-xs cursor-pointer disabled:opacity-50"
                    >
                      {savingPwd ? 'Đang lưu...' : 'Lưu Mật Khẩu Mới'}
                    </button>
                  </div>
                </form>
              </div>
            </div>
          </div>
        )}
      </AdminLayout>
    </>
  )
}

export default AdminPage
