import React, { useState, useEffect, useRef } from 'react'
import api, { extractApiError } from 'utils/api'
import {
  FaShieldAlt,
  FaBroom,
  FaSave,
  FaCheckCircle,
  FaServer,
  FaExclamationTriangle,
  FaExternalLinkAlt,
  FaGlobe,
  FaEnvelope,
  FaTelegramPlane,
  FaPhoneAlt,
  FaCommentDots,
  FaFacebookF,
  FaHeadset,
  FaHistory,
  FaSpinner,
  FaUpload,
  FaTv,
  FaBan,
  FaTrash,
  FaPlus,
  FaNetworkWired,
  FaDownload,
  FaTiktok,
  FaYoutube,
  FaMobileAlt,
  FaEye,
  FaEyeSlash,
  FaLink,
  FaLayerGroup,
} from 'react-icons/fa'
import {
  useSiteConfig,
  FooterConfig,
  FooterColumn,
  FooterLinkItem,
  DEFAULT_FOOTER_CONFIG,
  normalizeFooterConfig,
  formatDateTimeVN,
} from 'utils'
import { cdnAssetUrl } from 'lib/cdn'

const DEFAULT_EDITOR_COLUMNS: FooterColumn[] = [
  { id: 'col-1', title: 'VỀ MEOPHIM', items: [] },
  { id: 'col-2', title: 'DỊCH VỤ & THỂ LOẠI', items: [] },
  { id: 'col-3', title: 'QUY ĐỊNH & CHÍNH SÁCH', items: [] },
]

const parseBoolSetting = (val: unknown, fallback = true): boolean => {
  if (typeof val === 'boolean') return val
  if (typeof val === 'number') return val !== 0
  if (typeof val === 'string') {
    const normalized = val.trim().toLowerCase()
    if (
      normalized === 'false' ||
      normalized === '0' ||
      normalized === 'no' ||
      normalized === 'off'
    ) {
      return false
    }
    if (
      normalized === 'true' ||
      normalized === '1' ||
      normalized === 'yes' ||
      normalized === 'on'
    ) {
      return true
    }
  }
  return fallback
}

const ensureThreeColumns = (cols: FooterColumn[]): FooterColumn[] => {
  if (cols.length >= 3) return cols
  const merged = [...cols]
  for (let i = merged.length; i < 3; i += 1) {
    merged.push({ ...DEFAULT_EDITOR_COLUMNS[i], items: [] })
  }
  return merged
}

/**
 * Hydrate FooterConfig from canonical SiteFooterConfigSerializer response
 * (`social_links`, `contact_*`) while gracefully falling back to legacy keys (`socials`, `support_*`).
 */
const hydrateFooterForm = (rawData: any): FooterConfig => {
  const base = normalizeFooterConfig(rawData)
  const payload =
    rawData && typeof rawData === 'object' && !Array.isArray(rawData)
      ? rawData.footer && typeof rawData.footer === 'object'
        ? rawData.footer
        : rawData
      : {}

  const canonicalSocials =
    payload.social_links && typeof payload.social_links === 'object'
      ? payload.social_links
      : payload.socials && typeof payload.socials === 'object'
      ? payload.socials
      : {}

  const str = (v: unknown, fallback = ''): string =>
    typeof v === 'string' ? v.trim() : fallback

  return {
    ...base,
    socials: {
      facebook: str(canonicalSocials.facebook, base.socials.facebook),
      tiktok: str(canonicalSocials.tiktok, base.socials.tiktok),
      youtube: str(canonicalSocials.youtube, base.socials.youtube),
      telegram: str(canonicalSocials.telegram, base.socials.telegram),
      zalo: str(canonicalSocials.zalo, base.socials.zalo),
    },
    support_email: str(payload.contact_email ?? payload.support_email, base.support_email),
    support_telegram: str(payload.contact_telegram ?? payload.support_telegram, base.support_telegram),
    support_hotline: str(payload.contact_hotline ?? payload.support_hotline, base.support_hotline),
    support_zalo: str(payload.contact_zalo ?? payload.support_zalo, base.support_zalo),
    support_fanpage: str(
      payload.contact_facebook ?? payload.support_fanpage,
      base.support_fanpage
    ),
    columns: ensureThreeColumns(base.columns),
  }
}

export type SettingsSectionFilter =
  | 'all'
  | 'general'
  | 'branding'
  | 'player'
  | 'cdn'
  | 'footer'
  | 'security'
  | 'cache'
  | 'audit'
  | 'cache_audit'

export interface SettingsModuleProps {
  sectionFilter?: SettingsSectionFilter
  hideHeader?: boolean
}

export const SettingsModule: React.FC<SettingsModuleProps> = ({
  sectionFilter = 'all',
  hideHeader = false,
}) => {
  const showSystemInfo =
    sectionFilter === 'all' || sectionFilter === 'cache_audit' || sectionFilter === 'cache'
  const showBranding =
    sectionFilter === 'all' || sectionFilter === 'general' || sectionFilter === 'branding'
  const showPlayer =
    sectionFilter === 'all' || sectionFilter === 'general' || sectionFilter === 'player'
  const showCdn =
    sectionFilter === 'all' || sectionFilter === 'general' || sectionFilter === 'cdn'
  const showFooter = sectionFilter === 'all' || sectionFilter === 'footer'
  const showSecurity = sectionFilter === 'all' || sectionFilter === 'security'
  const showCache =
    sectionFilter === 'all' || sectionFilter === 'cache_audit' || sectionFilter === 'cache'
  const showAudit =
    sectionFilter === 'all' || sectionFilter === 'cache_audit' || sectionFilter === 'audit'
  const showStickySubmit = showBranding || showPlayer || showCdn || showFooter
  const { refreshConfig } = useSiteConfig()
  const [settings, setSettings] = useState<any>({
    // 1. Tên website & thương hiệu
    site_name: 'MeoPhim',
    site_slogan: 'Xem Phim HD Vietsub Miễn Phí Tốc Độ Cao',
    site_description: 'Nền tảng xem phim trực tuyến chất lượng cao hàng đầu.',
    site_logo: '',
    site_favicon: '',

    // 2. Tùy biến Trang Xem Phim & Player
    watch_vpn_notice:
      'Lưu ý: Không bật VPN hoặc DNS khi xem phim để tránh bị giảm tốc độ và gián đoạn đường truyền.',
    watch_server_notice:
      'Nếu xem bị giật hoặc đứng hình, hãy bấm đổi sang Server khác bên dưới.',
    watch_custom_banner: '',

    // 3. Cấu hình Dynamic Single CDN
    cdn_base_url: '',
    cdn_proxy_images: true,
    cdn_proxy_hls: true,
    cdn_hls_segment_mode: 'direct',
    emergency_mode: false,
  })

  // 3. Live Footer Manager state
  const [footerForm, setFooterForm] = useState<FooterConfig>({
    ...DEFAULT_FOOTER_CONFIG,
    columns: DEFAULT_EDITOR_COLUMNS.map((col) => ({ ...col, items: [] })),
  })
  const [loadingFooter, setLoadingFooter] = useState(false)
  const [savingFooter, setSavingFooter] = useState(false)

  const [uploadingTarget, setUploadingTarget] = useState<string | null>(null)
  const logoFileInputRef = useRef<HTMLInputElement>(null)
  const faviconFileInputRef = useRef<HTMLInputElement>(null)

  const [systemInfo, setSystemInfo] = useState<any>(null)
  const [adminRole, setAdminRole] = useState<string>('')
  const isSuperAdmin = adminRole === 'superadmin'
  const [loading, setLoading] = useState(false)
  const [purgingCache, setPurgingCache] = useState(false)
  const [downloadingBackup, setDownloadingBackup] = useState(false)
  const [auditLogs, setAuditLogs] = useState<any[]>([])
  const [loadingLogs, setLoadingLogs] = useState(false)
  const [purgingLogs, setPurgingLogs] = useState(false)
  const [statusMsg, setStatusMsg] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)

  // Blacklist & Access Control
  const [blacklistedIps, setBlacklistedIps] = useState<string[]>([])
  const [loadingIps, setLoadingIps] = useState(false)
  const [newIpToBlock, setNewIpToBlock] = useState('')
  const [blockingIp, setBlockingIp] = useState(false)

  // Stream Health Telemetry
  const [streamHealth, setStreamHealth] = useState<any>(null)
  const [loadingStreamHealth, setLoadingStreamHealth] = useState(false)

  const showToast = (type: 'ok' | 'err', text: string, duration = 4500) => {
    setStatusMsg({ type, text })
    if (duration > 0) {
      setTimeout(() => setStatusMsg(null), duration)
    }
  }

  useEffect(() => {
    const needsAuthRole = showBranding || showPlayer || showCdn || showCache || showAudit
    if (needsAuthRole) {
      api
        .get('/api/admin-suite/auth/verify/')
        .then((res) => {
          const role = String(res.data?.role || '').trim().toLowerCase()
          setAdminRole(role)
        })
        .catch(() => {
          setAdminRole('')
        })
    }
    if (showBranding || showPlayer || showCdn) {
      fetchSettings()
    }
    if (showFooter) {
      fetchFooterConfig()
    }
    if (showSystemInfo) {
      fetchSystemInfo()
    }
    if (showAudit) {
      fetchAuditLogs()
    }
    if (showSecurity) {
      fetchBlacklistedIps()
      fetchStreamHealth()
    }
  }, [sectionFilter])

  const fetchSettings = async () => {
    try {
      const res = await api.get('/api/admin-suite/settings/')
      const data = res.data && typeof res.data === 'object' ? res.data : {}
      setSettings((prev: any) => ({
        ...prev,
        ...data,
        cdn_proxy_images: parseBoolSetting(
          data.cdn_proxy_images,
          parseBoolSetting(prev.cdn_proxy_images, true)
        ),
        cdn_proxy_hls: parseBoolSetting(
          data.cdn_proxy_hls,
          parseBoolSetting(prev.cdn_proxy_hls, true)
        ),
        cdn_hls_segment_mode:
          String(data.cdn_hls_segment_mode || prev.cdn_hls_segment_mode || 'direct')
            .trim()
            .toLowerCase() === 'proxy'
            ? 'proxy'
            : 'direct',
        emergency_mode: parseBoolSetting(
          data.emergency_mode,
          parseBoolSetting(prev.emergency_mode, false)
        ),
      }))
    } catch (err) {
      console.error(err)
    }
  }

  const fetchFooterConfig = async () => {
    setLoadingFooter(true)
    try {
      let rawData: any = null
      try {
        const res = await api.get('/api/admin-suite/site-config/footer/')
        rawData = res.data
      } catch {
        const fallbackRes = await api.get('/api/site-config/footer/')
        rawData = fallbackRes.data
      }
      setFooterForm(hydrateFooterForm(rawData))
    } catch (err) {
      console.error(err)
    } finally {
      setLoadingFooter(false)
    }
  }

  const buildFooterPayload = (form: FooterConfig) => ({
    tagline: form.tagline,
    social_links: {
      facebook: form.socials.facebook,
      tiktok: form.socials.tiktok,
      youtube: form.socials.youtube,
      telegram: form.socials.telegram,
      zalo: form.socials.zalo,
    },
    columns: form.columns.map((col, idx) => ({
      id: col.id || `col-${idx + 1}`,
      title: col.title,
      items: col.items.filter((item) => item.label.trim() || item.href.trim()),
    })),
    apps_enabled: form.apps_enabled,
    apps_title: form.apps_title,
    apps_description: form.apps_description,
    app_store_url: form.app_store_url,
    google_play_url: form.google_play_url,
    smart_tv_url: form.smart_tv_url,
    support_title: form.support_title,
    support_subtitle: form.support_subtitle,
    contact_email: form.support_email,
    contact_telegram: form.support_telegram,
    contact_hotline: form.support_hotline,
    contact_zalo: form.support_zalo,
    contact_facebook: form.support_fanpage,
    copyright_text: form.copyright_text,
    dmca_text: form.dmca_text,
  })

  const handleSaveFooterOnly = async () => {
    setSavingFooter(true)
    try {
      const payload = buildFooterPayload(footerForm)
      const res = await api.patch('/api/admin-suite/site-config/footer/', payload)
      if (res.data) {
        setFooterForm(hydrateFooterForm(res.data))
      }
      if (refreshConfig) {
        await refreshConfig()
      }
      showToast('ok', 'Đã lưu và đồng bộ cấu hình Chân Trang (Footer) thành công!')
    } catch (err: any) {
      showToast('err', 'Lỗi lưu cấu hình Chân Trang: ' + extractApiError(err))
    } finally {
      setSavingFooter(false)
    }
  }

  const handleUploadImageFile = async (e: React.ChangeEvent<HTMLInputElement>, targetKey: string) => {
    const file = e.target.files?.[0]
    if (!file) return
    setUploadingTarget(targetKey)
    try {
      const formData = new FormData()
      formData.append('file', file)
      const res = await api.post('/api/admin-suite/media/upload-image/', formData)
      if (res.data?.url) {
        setSettings((prev: any) => ({ ...prev, [targetKey]: res.data.url }))
        showToast('ok', `Tải ảnh lên thành công cho ${targetKey}!`, 3000)
      }
    } catch (err: any) {
      showToast('err', 'Lỗi tải ảnh lên: ' + extractApiError(err))
    } finally {
      setUploadingTarget(null)
      e.target.value = ''
    }
  }

  const fetchAuditLogs = async () => {
    setLoadingLogs(true)
    try {
      const res = await api.get('/api/admin-suite/audit-logs/')
      setAuditLogs(Array.isArray(res.data) ? res.data : res.data?.logs || [])
    } catch (err) {
      console.error(err)
    } finally {
      setLoadingLogs(false)
    }
  }

  const handlePurgeLogs = async () => {
    if (
      !confirm(
        'Bạn có chắc chắn muốn dọn dẹp các bản ghi nhật ký hệ thống cũ hơn 30 ngày? Thao tác này không thể hoàn tác.'
      )
    ) {
      return
    }
    setPurgingLogs(true)
    try {
      const res = await api.post('/api/admin-suite/audit-logs/purge/', { days: 30 })
      showToast('ok', res.data?.detail || 'Đã dọn dẹp nhật ký kiểm toán thành công!')
      fetchAuditLogs()
    } catch (err: any) {
      showToast('err', 'Lỗi dọn dẹp nhật ký: ' + extractApiError(err))
    } finally {
      setPurgingLogs(false)
    }
  }

  const handleDownloadBackup = async () => {
    setDownloadingBackup(true)
    try {
      const blob = await api.download('/api/admin-suite/backup/download/')
      const url = window.URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.setAttribute('download', `meophim_backup_${new Date().toISOString().slice(0, 10)}.sqlite3`)
      document.body.appendChild(link)
      link.click()
      link.parentNode?.removeChild(link)
      window.URL.revokeObjectURL(url)
      showToast('ok', 'Tải bản sao lưu CSDL thành công!')
    } catch (err: any) {
      showToast('err', 'Lỗi tải bản sao lưu CSDL: ' + extractApiError(err))
    } finally {
      setDownloadingBackup(false)
    }
  }

  const fetchSystemInfo = async () => {
    try {
      const res = await api.get('/api/admin-suite/system/info/')
      setSystemInfo(res.data)
    } catch (err) {
      console.error(err)
    }
  }

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault()
    setLoading(true)
    try {
      if (sectionFilter === 'footer') {
        const res = await api.patch(
          '/api/admin-suite/site-config/footer/',
          buildFooterPayload(footerForm)
        )
        if (res.data) {
          setFooterForm(hydrateFooterForm(res.data))
        }
        if (refreshConfig) {
          await refreshConfig()
        }
        showToast('ok', 'Đã lưu và đồng bộ cấu hình Chân Trang (Footer) thành công!', 5000)
        return
      }
      const settingsPayload: Record<string, any> = {
        site_name: settings.site_name,
        site_slogan: settings.site_slogan,
        site_description: settings.site_description,
        site_logo: settings.site_logo,
        site_favicon: settings.site_favicon,
        watch_vpn_notice: settings.watch_vpn_notice,
        watch_server_notice: settings.watch_server_notice,
        watch_custom_banner: settings.watch_custom_banner,
      }
      // Only include SuperAdmin-only setting keys when the active user is a superadmin
      // so regular admins never trigger HTTP 403 when saving general branding settings.
      if (isSuperAdmin) {
        settingsPayload.cdn_base_url =
          typeof settings.cdn_base_url === 'string'
            ? settings.cdn_base_url.trim().replace(/\/+$/, '')
            : ''
        settingsPayload.cdn_proxy_images = parseBoolSetting(settings.cdn_proxy_images, true)
        settingsPayload.cdn_proxy_hls = parseBoolSetting(settings.cdn_proxy_hls, true)
        settingsPayload.cdn_hls_segment_mode =
          String(settings.cdn_hls_segment_mode || 'direct').trim().toLowerCase() === 'proxy'
            ? 'proxy'
            : 'direct'
        settingsPayload.emergency_mode = parseBoolSetting(settings.emergency_mode, false)
      }
      await api.post('/api/admin-suite/settings/save/', settingsPayload)
      if (sectionFilter === 'all') {
        try {
          await api.patch('/api/admin-suite/site-config/footer/', footerForm)
        } catch (footerErr: any) {
          showToast('err', 'Đã lưu cài đặt chung nhưng lỗi lưu Chân Trang: ' + extractApiError(footerErr))
          return
        }
      }
      if (refreshConfig) {
        await refreshConfig()
      }
      showToast('ok', 'Đã lưu và đồng bộ cấu hình hệ thống thành công!', 5000)
    } catch (err: any) {
      showToast('err', 'Lỗi lưu cài đặt: ' + extractApiError(err))
    } finally {
      setLoading(false)
    }
  }

  const fetchBlacklistedIps = async () => {
    setLoadingIps(true)
    try {
      const res = await api.get('/api/admin-suite/security/ip-blacklist/')
      setBlacklistedIps(res.data?.blacklisted_ips || res.data?.ips || [])
    } catch (err) {
      console.error(err)
    } finally {
      setLoadingIps(false)
    }
  }

  const fetchStreamHealth = async () => {
    setLoadingStreamHealth(true)
    try {
      const res = await api.get('/api/admin-suite/security/stream-health/')
      setStreamHealth(res.data)
    } catch (err) {
      console.error(err)
    } finally {
      setLoadingStreamHealth(false)
    }
  }

  const handleAddIp = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newIpToBlock.trim()) return
    setBlockingIp(true)
    try {
      const res = await api.post('/api/admin-suite/security/ip-blacklist/add/', {
        ip: newIpToBlock.trim(),
      })
      showToast('ok', res.data?.detail || 'Đã thêm IP vào danh sách đen thành công!')
      setNewIpToBlock('')
      fetchBlacklistedIps()
      fetchStreamHealth()
    } catch (err: any) {
      showToast('err', 'Lỗi chặn IP: ' + extractApiError(err))
    } finally {
      setBlockingIp(false)
    }
  }

  const handleRemoveIp = async (ipToRemove: string) => {
    if (!confirm(`Bạn có chắc muốn bỏ chặn IP ${ipToRemove}?`)) return
    try {
      const res = await api.post('/api/admin-suite/security/ip-blacklist/remove/', { ip: ipToRemove })
      showToast('ok', res.data?.detail || 'Đã xóa IP khỏi danh sách đen!')
      fetchBlacklistedIps()
      fetchStreamHealth()
    } catch (err: any) {
      showToast('err', 'Lỗi gỡ chặn IP: ' + extractApiError(err))
    }
  }

  const handlePurgeCache = async (scope: string = 'all') => {
    const scopeNames: Record<string, string> = {
      all: 'toàn bộ bộ nhớ đệm',
      movies: 'bộ nhớ đệm Phim & Tập phim',
      ads: 'bộ nhớ đệm Quảng cáo',
      taxonomy: 'bộ nhớ đệm Thể loại & Quốc gia',
      settings: 'bộ nhớ đệm Cấu hình & Thương hiệu',
    }
    const label = scopeNames[scope] || scope
    if (!window.confirm(`Bạn có chắc muốn dọn sạch ${label} (Redis / In-memory)?`)) return
    setPurgingCache(true)
    try {
      const res = await api.post('/api/admin-suite/settings/purge-cache/', { scope })
      showToast('ok', res.data.detail || `Đã dọn dẹp sạch ${label} thành công!`)
      if (refreshConfig) {
        await refreshConfig()
      }
    } catch (err: any) {
      showToast('err', 'Lỗi dọn cache: ' + extractApiError(err))
    } finally {
      setPurgingCache(false)
    }
  }

  // Helpers for Live Footer Manager Columns
  const updateColumnTitle = (colIdx: number, title: string) => {
    setFooterForm((prev) => ({
      ...prev,
      columns: prev.columns.map((col, idx) => (idx === colIdx ? { ...col, title } : col)),
    }))
  }

  const addColumnLink = (colIdx: number) => {
    setFooterForm((prev) => ({
      ...prev,
      columns: prev.columns.map((col, idx) =>
        idx === colIdx
          ? {
              ...col,
              items: [...col.items, { label: '', href: '/phimhay', is_visible: true }],
            }
          : col
      ),
    }))
  }

  const updateColumnLink = (
    colIdx: number,
    itemIdx: number,
    patch: Partial<FooterLinkItem>
  ) => {
    setFooterForm((prev) => ({
      ...prev,
      columns: prev.columns.map((col, idx) =>
        idx === colIdx
          ? {
              ...col,
              items: col.items.map((item, i) => (i === itemIdx ? { ...item, ...patch } : item)),
            }
          : col
      ),
    }))
  }

  const removeColumnLink = (colIdx: number, itemIdx: number) => {
    setFooterForm((prev) => ({
      ...prev,
      columns: prev.columns.map((col, idx) =>
        idx === colIdx
          ? {
              ...col,
              items: col.items.filter((_, i) => i !== itemIdx),
            }
          : col
      ),
    }))
  }

  return (
    <div className="space-y-8">
      {/* Title */}
      {!hideHeader && (
        <div>
          <h2 className="text-xl sm:text-2xl font-black gold-gradient-text uppercase tracking-wide">
            {sectionFilter === 'footer'
              ? 'Quản Lý Chân Trang (Live Footer Manager)'
              : sectionFilter === 'security'
              ? 'Chặn IP & Bảo Mật Luồng Phát'
              : sectionFilter === 'cache_audit'
              ? 'Cache, Sao Lưu DB & Nhật Ký Kiểm Toán'
              : sectionFilter === 'general'
              ? 'Cài Đặt Chung & Thương Hiệu'
              : 'Cài Đặt Hệ Thống & Quản Lý Chân Trang'}
          </h2>
          <p className="text-xs sm:text-sm text-gray-400 mt-1">
            Điều chỉnh thương hiệu, thông báo trang xem phim, cấu hình chân trang đồng bộ 100%, kiểm soát truy cập, sao lưu và nhật ký quản trị.
          </p>
        </div>
      )}

      {/* Inline Status Banner */}
      {statusMsg && (
        <div
          className={`p-4 rounded-2xl text-xs font-bold flex items-center space-x-2.5 shadow-lg ${
            statusMsg.type === 'ok'
              ? 'bg-emerald-500/15 border border-emerald-500/40 text-emerald-300'
              : 'bg-rose-500/15 border border-rose-500/40 text-rose-300'
          }`}
        >
          {statusMsg.type === 'ok' ? (
            <FaCheckCircle className="text-emerald-400 text-base shrink-0" />
          ) : (
            <FaExclamationTriangle className="text-rose-400 text-base shrink-0" />
          )}
          <span>{statusMsg.text}</span>
        </div>
      )}

      {/* Floating Toast */}
      {statusMsg && (
        <div
          role="status"
          className={`fixed top-5 right-5 z-50 max-w-sm px-4 py-3 rounded-2xl text-xs font-bold flex items-center gap-2.5 shadow-2xl backdrop-blur-xl border ${
            statusMsg.type === 'ok'
              ? 'bg-emerald-950/90 border-emerald-500/40 text-emerald-200'
              : 'bg-rose-950/90 border-rose-500/40 text-rose-200'
          }`}
        >
          {statusMsg.type === 'ok' ? (
            <FaCheckCircle className="text-emerald-400 text-sm shrink-0" />
          ) : (
            <FaExclamationTriangle className="text-rose-400 text-sm shrink-0" />
          )}
          <span>{statusMsg.text}</span>
        </div>
      )}

      {/* SYSTEM HARDWARE & STACK METRICS */}
      {showSystemInfo && systemInfo && (
        <div className="royal-glass p-5 rounded-2xl border border-amber-500/20">
          <div className="flex items-center space-x-2 mb-3">
            <FaServer className="text-amber-400" />
            <h3 className="text-xs font-black uppercase text-gray-200 tracking-wider">
              Trạng Thái Hệ Thống & Môi Trường Máy Chủ (Infrastructure Telemetry)
            </h3>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 text-xs">
            <div className="p-3 rounded-xl bg-gray-950/80 border border-gray-800">
              <span className="text-[10px] text-gray-500 block">Phiên Bản CMS</span>
              <span className="font-bold text-amber-300">{systemInfo.version || 'v3.0 Pro'}</span>
            </div>
            <div className="p-3 rounded-xl bg-gray-950/80 border border-gray-800">
              <span className="text-[10px] text-gray-500 block">Python Runtime</span>
              <span className="font-bold text-emerald-400 font-mono">
                Python {systemInfo.python || '3.x'}
              </span>
            </div>
            <div className="p-3 rounded-xl bg-gray-950/80 border border-gray-800">
              <span className="text-[10px] text-gray-500 block">Django Backend</span>
              <span className="font-bold text-emerald-400 font-mono">
                Django {systemInfo.django || '4.x'}
              </span>
            </div>
            <div className="p-3 rounded-xl bg-gray-950/80 border border-gray-800">
              <span className="text-[10px] text-gray-500 block">Hệ Quản Trị CSDL</span>
              <span className="font-bold text-gray-200 font-mono uppercase">
                {systemInfo.db_engine || 'SQLite'}
              </span>
            </div>
            <div className="p-3 rounded-xl bg-gray-950/80 border border-gray-800">
              <span className="text-[10px] text-gray-500 block">FFmpeg Transcoder</span>
              <span
                className={`font-bold flex items-center space-x-1 ${
                  systemInfo.ffmpeg ? 'text-emerald-400' : 'text-amber-400'
                }`}
              >
                <span>{systemInfo.ffmpeg ? 'Sẵn sàng' : 'Chưa cài đặt'}</span>
              </span>
            </div>
            <div className="p-3 rounded-xl bg-gray-950/80 border border-gray-800">
              <span className="text-[10px] text-gray-500 block">Dung Lượng Trống</span>
              <span className="font-bold text-gray-200 font-mono">
                {systemInfo.disk_free_gb || 0} GB
              </span>
            </div>
          </div>
        </div>
      )}

      <form onSubmit={handleSaveSettings} className="space-y-6 text-xs">
        {showBranding && (
          <>
            {/* ============================================================================== */}
            {/* 1. TÙY BIẾN TÊN WEBSITE & THƯƠNG HIỆU                                          */}
            {/* ============================================================================== */}
            <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-4 shadow-xl">
          <div className="flex items-center space-x-2.5 pb-2 border-b border-white/5">
            <div className="w-8 h-8 rounded-lg bg-amber-500/15 border border-amber-500/30 flex items-center justify-center text-amber-400">
              <FaGlobe />
            </div>
            <div>
              <h3 className="text-base font-bold text-gray-100">
                1. Tùy Biến Tên Website & Thương Hiệu (Website Branding)
              </h3>
              <p className="text-[11px] text-gray-400">
                Đổi tên website, khẩu hiệu slogan, logo ảnh và favicon hiển thị trên toàn bộ trang web.
              </p>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-gray-300 font-bold mb-1">
                Tên Trang Web (Website Name) <span className="text-amber-400">*</span>
              </label>
              <input
                type="text"
                value={settings.site_name || ''}
                onChange={(e) => setSettings({ ...settings, site_name: e.target.value })}
                placeholder="VD: MeoPhim, VuaPhim, PhimHay..."
                className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-amber-300 font-bold text-sm focus:outline-none focus:border-amber-500 transition"
                required
              />
              <p className="text-[10px] text-gray-500 mt-1">
                Hiển thị trên Header, Footer, Thẻ Meta SEO và tiêu đề tab trình duyệt.
              </p>
            </div>

            <div>
              <label className="block text-gray-300 font-bold mb-1">
                Khẩu Hiệu / Slogan Thương Hiệu
              </label>
              <input
                type="text"
                value={settings.site_slogan || ''}
                onChange={(e) => setSettings({ ...settings, site_slogan: e.target.value })}
                placeholder="VD: Xem Phim HD Vietsub Miễn Phí Tốc Độ Cao..."
                className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-gray-200 text-xs focus:outline-none focus:border-amber-500 transition"
              />
              <p className="text-[10px] text-gray-500 mt-1">
                Dòng chữ nhỏ tinh tế hiển thị dưới logo Header và thẻ mô tả SEO.
              </p>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-1">
            <div>
              <label className="block text-gray-300 font-bold mb-1 flex items-center justify-between">
                <span>Đường Dẫn Logo Website (Logo Image URL)</span>
                {settings.site_logo && (
                  <span className="text-[10px] text-emerald-400 font-normal">Đã cấu hình</span>
                )}
              </label>
              <div className="flex items-center space-x-2">
                <input
                  type="text"
                  value={settings.site_logo || ''}
                  onChange={(e) => setSettings({ ...settings, site_logo: e.target.value })}
                  placeholder="https://... hoặc bấm nút Tải Lên"
                  className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 text-xs focus:outline-none focus:border-amber-500 font-mono"
                />
                <input
                  type="file"
                  ref={logoFileInputRef}
                  accept="image/*,.ico,.svg"
                  className="hidden"
                  onChange={(e) => handleUploadImageFile(e, 'site_logo')}
                />
                <button
                  type="button"
                  disabled={uploadingTarget === 'site_logo'}
                  onClick={() => logoFileInputRef.current?.click()}
                  className="px-3 py-2 rounded-xl bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 text-xs font-bold whitespace-nowrap flex items-center space-x-1.5 shrink-0 transition"
                  title="Tải logo trực tiếp từ máy tính/điện thoại"
                >
                  <FaUpload className={uploadingTarget === 'site_logo' ? 'animate-spin' : ''} />
                  <span>{uploadingTarget === 'site_logo' ? 'Đang tải...' : 'Tải File'}</span>
                </button>
                <div className="w-10 h-10 rounded-xl bg-gray-900 border border-gray-800 flex items-center justify-center shrink-0 p-1">
                  <img
                    src={
                      settings.site_logo && settings.site_logo.trim()
                        ? cdnAssetUrl(settings.site_logo)
                        : cdnAssetUrl('/branding/meo-avatar.webp')
                    }
                    alt="Logo Preview"
                    className="max-w-full max-h-full object-contain"
                    onError={(e) => {
                      e.currentTarget.onerror = null
                      e.currentTarget.src = cdnAssetUrl('/branding/meo-avatar.webp')
                    }}
                  />
                </div>
              </div>
              <p className="text-[10px] text-gray-500 mt-1">
                Hỗ trợ tải lên ảnh PNG, SVG, WebP. Tự động lưu trữ an toàn trên máy chủ.
              </p>
            </div>

            <div>
              <label className="block text-gray-300 font-bold mb-1 flex items-center justify-between">
                <span>Đường Dẫn Favicon (Browser Tab Icon URL)</span>
                {settings.site_favicon && (
                  <span className="text-[10px] text-emerald-400 font-normal">Đã cấu hình</span>
                )}
              </label>
              <div className="flex items-center space-x-2">
                <input
                  type="text"
                  value={settings.site_favicon || ''}
                  onChange={(e) => setSettings({ ...settings, site_favicon: e.target.value })}
                  placeholder="https://... hoặc bấm nút Tải Lên"
                  className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 text-xs focus:outline-none focus:border-amber-500 font-mono"
                />
                <input
                  type="file"
                  ref={faviconFileInputRef}
                  accept="image/*,.ico,.svg"
                  className="hidden"
                  onChange={(e) => handleUploadImageFile(e, 'site_favicon')}
                />
                <button
                  type="button"
                  disabled={uploadingTarget === 'site_favicon'}
                  onClick={() => faviconFileInputRef.current?.click()}
                  className="px-3 py-2 rounded-xl bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 text-xs font-bold whitespace-nowrap flex items-center space-x-1.5 shrink-0 transition"
                  title="Tải favicon trực tiếp từ máy tính/điện thoại"
                >
                  <FaUpload className={uploadingTarget === 'site_favicon' ? 'animate-spin' : ''} />
                  <span>{uploadingTarget === 'site_favicon' ? 'Đang tải...' : 'Tải File'}</span>
                </button>
                <div className="w-10 h-10 rounded-xl bg-gray-900 border border-gray-800 flex items-center justify-center shrink-0 p-1">
                  <img
                    src={
                      settings.site_favicon && settings.site_favicon.trim()
                        ? settings.site_favicon
                        : '/favicon.ico'
                    }
                    alt="Favicon Preview"
                    className="w-5 h-5 object-contain"
                    onError={(e) => {
                      e.currentTarget.onerror = null
                      e.currentTarget.src = '/favicon.ico'
                    }}
                  />
                </div>
              </div>
              <p className="text-[10px] text-gray-500 mt-1">
                Biểu tượng hiển thị trên tab trình duyệt (định dạng .ico, .png, .svg).
              </p>
            </div>
          </div>
        </div>
          </>
        )}

        {/* ============================================================================== */}
        {/* 2. TÙY BIẾN THÔNG BÁO TRANG XEM PHIM                                           */}
        {/* ============================================================================== */}
        {showPlayer && (
        <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-4 shadow-xl">
          <div className="flex items-center space-x-2.5 pb-2 border-b border-white/5">
            <div className="w-8 h-8 rounded-lg bg-amber-500/15 border border-amber-500/30 flex items-center justify-center text-amber-400">
              <FaTv />
            </div>
            <div>
              <h3 className="text-base font-bold text-gray-100">
                2. Tùy Biến Thông Báo Trang Xem Phim (Watch Page & Player Customizer)
              </h3>
              <p className="text-[11px] text-gray-400">
                Chỉnh sửa các câu nhắc nhở ghim trên trình phát phim (như thông báo VPN/DNS, hướng dẫn chuyển server).
              </p>
            </div>
          </div>

          <div className="space-y-4">
            <div>
              <label className="block text-gray-300 font-bold mb-1">
                Thông Báo Lưu Ý VPN / DNS Trên Khung Phát
              </label>
              <input
                type="text"
                value={settings.watch_vpn_notice || ''}
                onChange={(e) => setSettings({ ...settings, watch_vpn_notice: e.target.value })}
                placeholder="VD: Lưu ý: Không bật VPN hoặc DNS khi xem phim để tránh bị giảm tốc độ..."
                className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-gray-200 text-xs focus:outline-none focus:border-amber-500"
              />
              <p className="text-[10px] text-gray-500 mt-1">
                Dòng thông báo này sẽ hiển thị trực tiếp bên dưới trình phát phim cho khán giả.
              </p>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div>
                <label className="block text-gray-300 font-bold mb-1">
                  Thông Báo Đổi Máy Chủ Khi Lag / Đứng Hình
                </label>
                <input
                  type="text"
                  value={settings.watch_server_notice || ''}
                  onChange={(e) => setSettings({ ...settings, watch_server_notice: e.target.value })}
                  placeholder="VD: Nếu xem bị giật hoặc đứng hình, hãy bấm đổi sang Server khác bên dưới."
                  className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-gray-200 text-xs focus:outline-none focus:border-amber-500"
                />
              </div>

              <div>
                <label className="block text-gray-300 font-bold mb-1">
                  Banner / Chữ Chạy Bổ Sung Đầu Trang Xem Phim (Tùy chọn)
                </label>
                <input
                  type="text"
                  value={settings.watch_custom_banner || ''}
                  onChange={(e) => setSettings({ ...settings, watch_custom_banner: e.target.value })}
                  placeholder="Để trống nếu không dùng"
                  className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-gray-200 text-xs focus:outline-none focus:border-amber-500"
                />
              </div>
            </div>
          </div>
        </div>
        )}

        {/* ============================================================================== */}
        {/* 2B. CẤU HÌNH DYNAMIC SINGLE CDN (ẢNH, FONT, STATIC & HLS) — SUPERADMIN ONLY    */}
        {/* ============================================================================== */}
        {showCdn && (
        <div
          className={`royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-4 shadow-xl ${
            !isSuperAdmin ? 'opacity-70' : ''
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-white/5">
            <div className="flex items-center space-x-2.5">
              <div className="w-8 h-8 rounded-lg bg-amber-500/15 border border-amber-500/30 flex items-center justify-center text-amber-400">
                <FaNetworkWired />
              </div>
              <div>
                <h3 className="text-base font-bold text-gray-100">
                  2B. Cấu Hình CDN Động (Dynamic Single CDN)
                </h3>
                <p className="text-[11px] text-gray-400">
                  Định tuyến 100% ảnh, font, tài nguyên tĩnh và luồng HLS qua một tên miền CDN duy nhất (không lưu cứng trong CSDL).
                </p>
              </div>
            </div>
            {!isSuperAdmin && (
              <span className="px-2.5 py-1 rounded-lg bg-amber-500/15 border border-amber-500/35 text-amber-300 text-[10px] font-black uppercase tracking-wider">
                Chỉ dành cho Super Admin
              </span>
            )}
          </div>

          <div className="space-y-4">
            <div>
              <label className="block text-gray-300 font-bold mb-1">
                Dynamic CDN URL (<code className="text-amber-400 font-mono">cdn_base_url</code>)
              </label>
              <input
                type="url"
                disabled={!isSuperAdmin}
                value={settings.cdn_base_url || ''}
                onChange={(e) => setSettings({ ...settings, cdn_base_url: e.target.value })}
                placeholder="https://cdn.example.com"
                className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-amber-300 font-mono text-xs focus:outline-none focus:border-amber-500 transition disabled:opacity-50 disabled:cursor-not-allowed"
              />
              <p className="text-[10px] text-gray-500 mt-1">
                Nếu để trống, hệ thống tự động sử dụng biến môi trường <code className="text-gray-300">NEXT_PUBLIC_CDN_URL</code> (hoặc same-origin <code className="text-gray-300">/px/...</code> ở môi trường local). Không nhập dấu <code className="text-gray-300">/</code> ở cuối.
              </p>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <label
                className={`flex items-start gap-2.5 p-3.5 rounded-xl bg-gray-950/70 border border-gray-800 transition ${
                  isSuperAdmin ? 'cursor-pointer hover:border-amber-500/30' : 'cursor-not-allowed opacity-60'
                }`}
              >
                <input
                  type="checkbox"
                  disabled={!isSuperAdmin}
                  checked={parseBoolSetting(settings.cdn_proxy_images, true)}
                  onChange={(e) => setSettings({ ...settings, cdn_proxy_images: e.target.checked })}
                  className="mt-0.5 rounded border-gray-700 text-amber-500 focus:ring-0 disabled:cursor-not-allowed"
                />
                <div>
                  <span className="block text-xs font-bold text-gray-200">
                    Bật Proxy Ảnh qua CDN (<code className="text-amber-400 font-mono">/px/i/...</code>)
                  </span>
                  <span className="block text-[10px] text-gray-500 mt-0.5">
                    Ẩn toàn bộ tên miền nguồn ảnh bên ngoài và tận dụng bộ đệm CDN.
                  </span>
                </div>
              </label>

              <label
                className={`flex items-start gap-2.5 p-3.5 rounded-xl bg-gray-950/70 border border-gray-800 transition ${
                  isSuperAdmin ? 'cursor-pointer hover:border-amber-500/30' : 'cursor-not-allowed opacity-60'
                }`}
              >
                <input
                  type="checkbox"
                  disabled={!isSuperAdmin}
                  checked={parseBoolSetting(settings.cdn_proxy_hls, true)}
                  onChange={(e) => setSettings({ ...settings, cdn_proxy_hls: e.target.checked })}
                  className="mt-0.5 rounded border-gray-700 text-amber-500 focus:ring-0 disabled:cursor-not-allowed"
                />
                <div>
                  <span className="block text-xs font-bold text-gray-200">
                    Bật Proxy Luồng HLS qua CDN (<code className="text-amber-400 font-mono">/px/hls/...</code>)
                  </span>
                  <span className="block text-[10px] text-gray-500 mt-0.5">
                    Ký HMAC manifest &amp; phân đoạn .ts xác định để Nginx/CDN cache mượt mà.
                  </span>
                </div>
              </label>
            </div>

            {/* Chế độ phân đoạn HLS (.ts) */}
            <div className="p-4 rounded-xl bg-gray-950/70 border border-gray-800 space-y-2.5">
              <div>
                <span className="block text-xs font-bold text-gray-200">
                  Chế độ tải phân đoạn HLS .ts (<code className="text-amber-400 font-mono">cdn_hls_segment_mode</code>)
                </span>
                <span className="block text-[10px] text-gray-500 mt-0.5">
                  Chọn cách trình phát tải các file <code className="text-gray-300">.ts</code> sau khi đã làm sạch manifest <code className="text-gray-300">.m3u8</code>.
                </span>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                <label
                  className={`flex items-start gap-2.5 p-3 rounded-xl border transition ${
                    (settings.cdn_hls_segment_mode || 'direct') === 'direct'
                      ? 'bg-emerald-500/10 border-emerald-500/40'
                      : 'bg-gray-900/60 border-gray-800'
                  } ${isSuperAdmin ? 'cursor-pointer hover:border-emerald-500/50' : 'cursor-not-allowed opacity-60'}`}
                >
                  <input
                    type="radio"
                    name="cdn_hls_segment_mode"
                    value="direct"
                    disabled={!isSuperAdmin}
                    checked={(settings.cdn_hls_segment_mode || 'direct') === 'direct'}
                    onChange={() => setSettings({ ...settings, cdn_hls_segment_mode: 'direct' })}
                    className="mt-0.5 text-emerald-500 focus:ring-0 disabled:cursor-not-allowed"
                  />
                  <div>
                    <span className="block text-xs font-bold text-emerald-300">
                      Direct (Trực tiếp)
                    </span>
                    <span className="block text-[10px] text-gray-400 mt-0.5">
                      Tải phân đoạn .ts trực tiếp từ nguồn (Khuyên dùng — Tiết kiệm 99% băng thông VPS/GCP)
                    </span>
                  </div>
                </label>

                <label
                  className={`flex items-start gap-2.5 p-3 rounded-xl border transition ${
                    settings.cdn_hls_segment_mode === 'proxy'
                      ? 'bg-amber-500/10 border-amber-500/40'
                      : 'bg-gray-900/60 border-gray-800'
                  } ${isSuperAdmin ? 'cursor-pointer hover:border-amber-500/50' : 'cursor-not-allowed opacity-60'}`}
                >
                  <input
                    type="radio"
                    name="cdn_hls_segment_mode"
                    value="proxy"
                    disabled={!isSuperAdmin}
                    checked={settings.cdn_hls_segment_mode === 'proxy'}
                    onChange={() => setSettings({ ...settings, cdn_hls_segment_mode: 'proxy' })}
                    className="mt-0.5 text-amber-500 focus:ring-0 disabled:cursor-not-allowed"
                  />
                  <div>
                    <span className="block text-xs font-bold text-amber-300">
                      Proxy (Qua VPS)
                    </span>
                    <span className="block text-[10px] text-gray-400 mt-0.5">
                      Proxy toàn bộ .ts qua VPS (Tốn băng thông cao)
                    </span>
                  </div>
                </label>
              </div>
            </div>

            {/* Chế độ khẩn cấp (Emergency Mode) */}
            <label
              className={`flex items-center justify-between gap-4 p-4 rounded-xl border transition ${
                parseBoolSetting(settings.emergency_mode, false)
                  ? 'bg-rose-500/15 border-rose-500/50 shadow-[0_0_20px_rgba(244,63,94,0.15)]'
                  : 'bg-rose-950/20 border-rose-500/25'
              } ${isSuperAdmin ? 'cursor-pointer hover:border-rose-500/60' : 'cursor-not-allowed opacity-60'}`}
            >
              <div className="space-y-0.5">
                <div className="flex items-center gap-2">
                  <span className="inline-block w-2 h-2 rounded-full bg-rose-500 animate-pulse" />
                  <span className="text-xs font-extrabold text-rose-200">
                    Chế độ khẩn cấp — Tắt telemetry khi dồn tải đột biến (<code className="text-rose-400 font-mono">emergency_mode</code>)
                  </span>
                </div>
                <span className="block text-[10px] text-rose-200/70">
                  Khi bật, toàn bộ trình phát và trang xem phim sẽ tạm ngưng gửi heartbeat, view, milestone &amp; pageview telemetry để giải phóng 100% tài nguyên Backend/DB.
                </span>
              </div>
              <div className="relative inline-flex items-center shrink-0">
                <input
                  type="checkbox"
                  disabled={!isSuperAdmin}
                  checked={parseBoolSetting(settings.emergency_mode, false)}
                  onChange={(e) => setSettings({ ...settings, emergency_mode: e.target.checked })}
                  className="sr-only peer"
                />
                <div className="w-11 h-6 bg-gray-800 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-rose-500 border border-white/10" />
              </div>
            </label>
          </div>
        </div>
        )}

        {/* ============================================================================== */}
        {/* 3. CẤU HÌNH & QUẢN LÝ CHÂN TRANG (LIVE FOOTER MANAGER)                        */}
        {/* ============================================================================== */}
        {showFooter && (
        <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-6 shadow-xl">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-white/5">
            <div className="flex items-center space-x-2.5">
              <div className="w-8 h-8 rounded-lg bg-amber-500/15 border border-amber-500/30 flex items-center justify-center text-amber-400">
                <FaLayerGroup />
              </div>
              <div>
                <h3 className="text-base font-bold text-gray-100">
                  3. Cấu Hình & Quản Lý Chân Trang (Live Footer Manager)
                </h3>
                <p className="text-[11px] text-gray-400">
                  Đồng bộ 100% với chân trang công khai. Mọi trường để trống sẽ tự động ẩn biểu tượng/liên kết ngoài giao diện người dùng.
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2 shrink-0">
              <a
                href="/phimhay#site-footer"
                target="_blank"
                rel="noopener noreferrer"
                className="px-3.5 py-2 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 text-gray-200 font-bold text-xs flex items-center gap-1.5 transition"
              >
                <FaExternalLinkAlt className="text-[10px] text-amber-400" />
                <span>Xem thử chân trang</span>
              </a>
              <button
                type="button"
                onClick={handleSaveFooterOnly}
                disabled={savingFooter || loadingFooter}
                className="px-4 py-2 rounded-xl bg-amber-500 hover:bg-amber-400 disabled:opacity-50 text-gray-950 font-black text-xs flex items-center gap-1.5 shadow-lg shadow-amber-500/20 transition cursor-pointer"
              >
                {savingFooter ? <FaSpinner className="animate-spin" /> : <FaSave />}
                <span>{savingFooter ? 'Đang lưu...' : 'Lưu Chân Trang'}</span>
              </button>
            </div>
          </div>

          {loadingFooter ? (
            <div className="py-8 text-center text-gray-400 flex items-center justify-center gap-2">
              <FaSpinner className="animate-spin text-amber-400" />
              <span>Đang tải cấu hình chân trang từ máy chủ...</span>
            </div>
          ) : (
            <div className="space-y-6">
              {/* 3A. Tagline & Social Links */}
              <div className="p-4 rounded-xl bg-gray-950/60 border border-gray-800/80 space-y-4">
                <h4 className="text-xs font-black uppercase tracking-wider text-amber-300">
                  A. Giới Thiệu Dưới Logo & Mạng Xã Hội (Social Links)
                </h4>

                <div>
                  <label className="block text-gray-300 font-bold mb-1">
                    Mô tả / Tagline dưới Logo Footer
                  </label>
                  <textarea
                    rows={2}
                    value={footerForm.tagline}
                    onChange={(e) => setFooterForm({ ...footerForm, tagline: e.target.value })}
                    placeholder="VD: Nền tảng giải trí trực tuyến hàng đầu với kho phim bom tấn 4K... (để trống để ẩn)"
                    className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2 text-gray-200 text-xs focus:outline-none focus:border-amber-500"
                  />
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
                  <div>
                    <label className="block text-gray-300 font-bold mb-1 flex items-center gap-1.5">
                      <FaFacebookF className="text-indigo-400 text-[11px]" />
                      <span>Facebook URL</span>
                    </label>
                    <input
                      type="text"
                      value={footerForm.socials.facebook}
                      onChange={(e) =>
                        setFooterForm({
                          ...footerForm,
                          socials: { ...footerForm.socials, facebook: e.target.value },
                        })
                      }
                      placeholder="Để trống = ẩn"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1 flex items-center gap-1.5">
                      <FaTiktok className="text-white text-[11px]" />
                      <span>TikTok URL</span>
                    </label>
                    <input
                      type="text"
                      value={footerForm.socials.tiktok}
                      onChange={(e) =>
                        setFooterForm({
                          ...footerForm,
                          socials: { ...footerForm.socials, tiktok: e.target.value },
                        })
                      }
                      placeholder="Để trống = ẩn"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1 flex items-center gap-1.5">
                      <FaYoutube className="text-rose-500 text-[11px]" />
                      <span>YouTube URL</span>
                    </label>
                    <input
                      type="text"
                      value={footerForm.socials.youtube}
                      onChange={(e) =>
                        setFooterForm({
                          ...footerForm,
                          socials: { ...footerForm.socials, youtube: e.target.value },
                        })
                      }
                      placeholder="Để trống = ẩn"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1 flex items-center gap-1.5">
                      <FaTelegramPlane className="text-sky-400 text-[11px]" />
                      <span>Telegram URL / @User</span>
                    </label>
                    <input
                      type="text"
                      value={footerForm.socials.telegram}
                      onChange={(e) =>
                        setFooterForm({
                          ...footerForm,
                          socials: { ...footerForm.socials, telegram: e.target.value },
                        })
                      }
                      placeholder="Để trống = ẩn"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1 flex items-center gap-1.5">
                      <FaCommentDots className="text-blue-400 text-[11px]" />
                      <span>Zalo URL / SĐT</span>
                    </label>
                    <input
                      type="text"
                      value={footerForm.socials.zalo}
                      onChange={(e) =>
                        setFooterForm({
                          ...footerForm,
                          socials: { ...footerForm.socials, zalo: e.target.value },
                        })
                      }
                      placeholder="Để trống = ẩn"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                </div>
              </div>

              {/* 3B. 3 Link Columns */}
              <div className="p-4 rounded-xl bg-gray-950/60 border border-gray-800/80 space-y-4">
                <div className="flex items-center justify-between">
                  <h4 className="text-xs font-black uppercase tracking-wider text-amber-300 flex items-center gap-1.5">
                    <FaLink />
                    <span>B. Quản Lý 3 Cột Liên Kết (Link Columns)</span>
                  </h4>
                  <span className="text-[10px] text-gray-400">
                    Thêm, sửa, xóa hoặc ẩn/hiện từng liên kết trong 3 cột
                  </span>
                </div>

                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                  {footerForm.columns.map((col, colIdx) => (
                    <div
                      key={col.id || colIdx}
                      className="p-3.5 rounded-xl bg-black/40 border border-gray-800 flex flex-col gap-3"
                    >
                      <div>
                        <label className="block text-[10px] uppercase tracking-wider text-gray-400 font-bold mb-1">
                          Tiêu đề Cột {colIdx + 1}
                        </label>
                        <input
                          type="text"
                          value={col.title}
                          onChange={(e) => updateColumnTitle(colIdx, e.target.value)}
                          placeholder={DEFAULT_EDITOR_COLUMNS[colIdx]?.title || `Cột ${colIdx + 1}`}
                          className="w-full bg-gray-950 border border-gray-800 rounded-lg px-3 py-1.5 text-white font-bold text-xs focus:outline-none focus:border-amber-500"
                        />
                      </div>

                      <div className="space-y-2 flex-1">
                        {col.items.length === 0 ? (
                          <div className="py-4 text-center text-[11px] text-gray-500 border border-dashed border-gray-800 rounded-lg">
                            Chưa có liên kết nào trong cột này
                          </div>
                        ) : (
                          col.items.map((item, itemIdx) => (
                            <div
                              key={itemIdx}
                              className={`p-2.5 rounded-lg border space-y-1.5 ${
                                item.is_visible
                                  ? 'bg-gray-950/80 border-gray-800'
                                  : 'bg-gray-950/30 border-gray-800/50 opacity-60'
                              }`}
                            >
                              <div className="flex items-center gap-1.5">
                                <input
                                  type="text"
                                  value={item.label}
                                  onChange={(e) =>
                                    updateColumnLink(colIdx, itemIdx, { label: e.target.value })
                                  }
                                  placeholder="Nhãn hiển thị (VD: Phim Bộ)"
                                  className="flex-1 min-w-0 bg-gray-900 border border-gray-800 rounded px-2 py-1 text-[11px] text-gray-100 focus:outline-none focus:border-amber-500"
                                />
                                <button
                                  type="button"
                                  onClick={() =>
                                    updateColumnLink(colIdx, itemIdx, {
                                      is_visible: !item.is_visible,
                                    })
                                  }
                                  title={item.is_visible ? 'Đang hiện — bấm để ẩn' : 'Đang ẩn — bấm để hiện'}
                                  className={`p-1.5 rounded border text-[11px] transition cursor-pointer ${
                                    item.is_visible
                                      ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-400'
                                      : 'border-gray-700 bg-gray-900 text-gray-500'
                                  }`}
                                >
                                  {item.is_visible ? <FaEye /> : <FaEyeSlash />}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => removeColumnLink(colIdx, itemIdx)}
                                  title="Xóa liên kết"
                                  className="p-1.5 rounded border border-rose-500/20 bg-rose-500/10 text-rose-400 hover:bg-rose-500/20 text-[11px] transition cursor-pointer"
                                >
                                  <FaTrash />
                                </button>
                              </div>
                              <input
                                type="text"
                                value={item.href}
                                onChange={(e) =>
                                  updateColumnLink(colIdx, itemIdx, { href: e.target.value })
                                }
                                placeholder="Đường dẫn (/loc-phim?type=series hoặc https://...)"
                                className="w-full bg-gray-900 border border-gray-800 rounded px-2 py-1 text-[10px] font-mono text-gray-300 focus:outline-none focus:border-amber-500"
                              />
                            </div>
                          ))
                        )}
                      </div>

                      <button
                        type="button"
                        onClick={() => addColumnLink(colIdx)}
                        className="w-full py-1.5 rounded-lg bg-white/5 hover:bg-amber-500/15 border border-white/10 hover:border-amber-500/40 text-amber-300 text-[11px] font-bold flex items-center justify-center gap-1.5 transition cursor-pointer"
                      >
                        <FaPlus className="text-[10px]" />
                        <span>Thêm Liên Kết</span>
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              {/* 3C. App Platforms */}
              <div className="p-4 rounded-xl bg-gray-950/60 border border-gray-800/80 space-y-4">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                  <h4 className="text-xs font-black uppercase tracking-wider text-amber-300 flex items-center gap-1.5">
                    <FaMobileAlt />
                    <span>C. Khối Tải Ứng Dụng (App Platforms)</span>
                  </h4>
                  <label className="inline-flex items-center gap-2 cursor-pointer select-none px-3 py-1.5 rounded-lg bg-black/40 border border-gray-800">
                    <input
                      type="checkbox"
                      checked={footerForm.apps_enabled}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, apps_enabled: e.target.checked })
                      }
                      className="w-4 h-4 accent-amber-500 rounded"
                    />
                    <span className="text-xs font-bold text-gray-200">
                      {footerForm.apps_enabled ? 'Đang bật khối Ứng dụng' : 'Đang tắt khối Ứng dụng'}
                    </span>
                  </label>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-gray-300 font-bold mb-1">Tiêu đề khối Ứng dụng</label>
                    <input
                      type="text"
                      value={footerForm.apps_title}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, apps_title: e.target.value })
                      }
                      placeholder="VD: Ứng dụng MeoPhim"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 text-xs focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1">Mô tả ngắn</label>
                    <input
                      type="text"
                      value={footerForm.apps_description}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, apps_description: e.target.value })
                      }
                      placeholder="VD: Tận hưởng trải nghiệm điện ảnh mọi lúc mọi nơi."
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 text-xs focus:outline-none focus:border-amber-500"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  <div>
                    <label className="block text-gray-300 font-bold mb-1">App Store URL</label>
                    <input
                      type="text"
                      value={footerForm.app_store_url}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, app_store_url: e.target.value })
                      }
                      placeholder="https://apps.apple.com/... (để trống = ẩn)"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1">Google Play URL</label>
                    <input
                      type="text"
                      value={footerForm.google_play_url}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, google_play_url: e.target.value })
                      }
                      placeholder="https://play.google.com/... (để trống = ẩn)"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1">Smart TV URL</label>
                    <input
                      type="text"
                      value={footerForm.smart_tv_url}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, smart_tv_url: e.target.value })
                      }
                      placeholder="https://... (để trống = ẩn)"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                </div>
              </div>

              {/* 3D. Support & Hotline Bar */}
              <div className="p-4 rounded-xl bg-gray-950/60 border border-gray-800/80 space-y-4">
                <h4 className="text-xs font-black uppercase tracking-wider text-amber-300 flex items-center gap-1.5">
                  <FaHeadset />
                  <span>D. Thanh Hỗ Trợ & Hotline (Support & Hotline Bar)</span>
                </h4>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-gray-300 font-bold mb-1">Tiêu đề thanh hỗ trợ</label>
                    <input
                      type="text"
                      value={footerForm.support_title}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, support_title: e.target.value })
                      }
                      placeholder="VD: Tổng đài Chăm sóc Khách hàng & Hỗ trợ kỹ thuật"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 text-xs focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1">Mô tả phụ / Địa chỉ</label>
                    <input
                      type="text"
                      value={footerForm.support_subtitle}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, support_subtitle: e.target.value })
                      }
                      placeholder="VD: Giải đáp khiếu nại, báo lỗi luồng chiếu 24/7"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 text-xs focus:outline-none focus:border-amber-500"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
                  <div>
                    <label className="block text-gray-300 font-bold mb-1 flex items-center gap-1.5">
                      <FaEnvelope className="text-amber-400 text-[11px]" />
                      <span>Email Hỗ Trợ</span>
                    </label>
                    <input
                      type="email"
                      value={footerForm.support_email}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, support_email: e.target.value })
                      }
                      placeholder="Để trống = ẩn"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 text-xs focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1 flex items-center gap-1.5">
                      <FaTelegramPlane className="text-sky-400 text-[11px]" />
                      <span>Telegram CSKH</span>
                    </label>
                    <input
                      type="text"
                      value={footerForm.support_telegram}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, support_telegram: e.target.value })
                      }
                      placeholder="Để trống = ẩn"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1 flex items-center gap-1.5">
                      <FaPhoneAlt className="text-emerald-400 text-[11px]" />
                      <span>Hotline</span>
                    </label>
                    <input
                      type="text"
                      value={footerForm.support_hotline}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, support_hotline: e.target.value })
                      }
                      placeholder="Để trống = ẩn"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1 flex items-center gap-1.5">
                      <FaCommentDots className="text-blue-400 text-[11px]" />
                      <span>Zalo CSKH</span>
                    </label>
                    <input
                      type="text"
                      value={footerForm.support_zalo}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, support_zalo: e.target.value })
                      }
                      placeholder="Để trống = ẩn"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1 flex items-center gap-1.5">
                      <FaFacebookF className="text-indigo-400 text-[11px]" />
                      <span>Fanpage URL</span>
                    </label>
                    <input
                      type="text"
                      value={footerForm.support_fanpage}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, support_fanpage: e.target.value })
                      }
                      placeholder="Để trống = ẩn"
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-[11px] focus:outline-none focus:border-amber-500"
                    />
                  </div>
                </div>
              </div>

              {/* 3E. Copyright & DMCA */}
              <div className="p-4 rounded-xl bg-gray-950/60 border border-gray-800/80 space-y-3">
                <h4 className="text-xs font-black uppercase tracking-wider text-amber-300 flex items-center gap-1.5">
                  <FaShieldAlt />
                  <span>E. Bản Quyền & Tuyên Bố DMCA (Bottom Copyright & DMCA)</span>
                </h4>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-gray-300 font-bold mb-1">
                      Dòng Chữ Bản Quyền Chân Trang (Copyright Text)
                    </label>
                    <input
                      type="text"
                      value={footerForm.copyright_text}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, copyright_text: e.target.value })
                      }
                      placeholder={`VD: © 2026 ${settings.site_name || 'MeoPhim'}. All rights reserved.`}
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 text-xs focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-300 font-bold mb-1">
                      Tuyên Bố Miễn Trừ Trách Nhiệm DMCA
                    </label>
                    <input
                      type="text"
                      value={footerForm.dmca_text}
                      onChange={(e) =>
                        setFooterForm({ ...footerForm, dmca_text: e.target.value })
                      }
                      placeholder="VD: Miễn trừ trách nhiệm nội dung từ bên thứ ba (DMCA Compliance)."
                      className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 text-xs focus:outline-none focus:border-amber-500"
                    />
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
        )}

        {/* ============================================================================== */}
        {/* 4. GIÁM SÁT LUỒNG & QUẢN LÝ IP BLACKLIST                                       */}
        {/* ============================================================================== */}
        {showSecurity && (
        <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-5">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between pb-3 border-b border-white/5 gap-3">
            <div className="flex items-center space-x-2.5">
              <div className="w-8 h-8 rounded-lg bg-rose-500/15 border border-rose-500/30 flex items-center justify-center text-rose-400">
                <FaBan />
              </div>
              <div>
                <h3 className="text-base font-bold text-gray-100">
                  4. Giám Sát Luồng & Quản Lý IP Blacklist (Access Control & Stream Health)
                </h3>
                <p className="text-[11px] text-gray-400">
                  Chặn các địa chỉ IP phá hoại, spam hoặc leech trái phép và theo dõi thời gian thực an toàn luồng video.
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => {
                fetchStreamHealth()
                fetchBlacklistedIps()
              }}
              disabled={loadingStreamHealth || loadingIps}
              className="px-3 py-1.5 rounded-lg bg-gray-900 border border-gray-700 hover:border-amber-500/50 text-gray-300 text-xs font-semibold flex items-center space-x-1.5 transition self-start sm:self-auto cursor-pointer"
            >
              <FaNetworkWired
                className={loadingStreamHealth ? 'animate-pulse text-amber-400' : 'text-gray-400'}
              />
              <span>{loadingStreamHealth ? 'Đang Kiểm Tra...' : 'Làm Mới Telemetry'}</span>
            </button>
          </div>

          {/* Stream Telemetry Cards */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="p-3 bg-gray-950/70 border border-gray-800 rounded-xl">
              <div className="text-[10px] text-gray-400 uppercase font-semibold">Hotlink & WAF</div>
              <div className="text-sm font-bold text-emerald-400 mt-1 flex items-center space-x-1">
                <FaCheckCircle className="text-xs" />
                <span>{streamHealth?.hotlink_protection || 'Hoạt Động'}</span>
              </div>
            </div>
            <div className="p-3 bg-gray-950/70 border border-gray-800 rounded-xl">
              <div className="text-[10px] text-gray-400 uppercase font-semibold">Tên Miền Hợp Lệ</div>
              <div className="text-sm font-bold text-amber-300 mt-1">
                {streamHealth?.cors_allowed_count ?? 2} Domain
              </div>
            </div>
            <div className="p-3 bg-gray-950/70 border border-gray-800 rounded-xl">
              <div className="text-[10px] text-gray-400 uppercase font-semibold">IP Bị Chặn (Blacklist)</div>
              <div className="text-sm font-bold text-rose-400 mt-1">
                {blacklistedIps.length} IP
              </div>
            </div>
            <div className="p-3 bg-gray-950/70 border border-gray-800 rounded-xl">
              <div className="text-[10px] text-gray-400 uppercase font-semibold">Báo Cáo Lỗi Luồng</div>
              <div className="text-sm font-bold text-cyan-400 mt-1">
                {streamHealth?.unresolved_broken_reports ?? 0} Đang Chờ
              </div>
            </div>
          </div>

          {/* Add IP Form */}
          <div className="flex flex-col sm:flex-row gap-2 pt-2">
            <input
              type="text"
              value={newIpToBlock}
              onChange={(e) => setNewIpToBlock(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  handleAddIp(e)
                }
              }}
              placeholder="Nhập địa chỉ IPv4/IPv6 cần chặn (ví dụ: 203.0.113.195)..."
              className="flex-1 bg-gray-950 border border-gray-800 rounded-xl px-3 py-2 text-gray-200 font-mono text-xs focus:outline-none focus:border-rose-500"
            />
            <button
              type="button"
              onClick={handleAddIp}
              disabled={blockingIp || !newIpToBlock.trim()}
              className="px-4 py-2 bg-rose-600 hover:bg-rose-500 disabled:opacity-50 text-white rounded-xl text-xs font-bold flex items-center justify-center space-x-1.5 transition cursor-pointer shrink-0 shadow-lg"
            >
              <FaPlus />
              <span>{blockingIp ? 'Đang Chặn...' : 'Chặn IP Này'}</span>
            </button>
          </div>

          {/* IP List */}
          <div className="space-y-2">
            <div className="text-xs font-semibold text-gray-300">
              Danh Sách IP Đang Bị Chặn Toàn Hệ Thống ({blacklistedIps.length})
            </div>
            {loadingIps ? (
              <div className="py-4 text-center text-xs text-gray-500 flex items-center justify-center space-x-2">
                <FaSpinner className="animate-spin text-amber-400" />
                <span>Đang tải danh sách IP...</span>
              </div>
            ) : blacklistedIps.length === 0 ? (
              <div className="py-4 text-center text-xs text-gray-500 bg-gray-950/40 rounded-xl border border-gray-800/60">
                Chưa có địa chỉ IP nào nằm trong danh sách đen. Hệ thống cho phép tất cả các IP hợp lệ.
              </div>
            ) : (
              <div className="max-h-48 overflow-y-auto space-y-1.5 pr-1">
                {blacklistedIps.map((ip) => (
                  <div
                    key={ip}
                    className="flex items-center justify-between p-2.5 bg-gray-950/80 border border-rose-500/20 rounded-xl text-xs font-mono text-gray-200"
                  >
                    <div className="flex items-center space-x-2">
                      <FaBan className="text-rose-400 shrink-0" />
                      <span className="font-semibold text-rose-300">{ip}</span>
                      <span className="text-[10px] text-gray-500 font-sans">(Chặn 403 Forbidden)</span>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleRemoveIp(ip)}
                      title="Gỡ bỏ khỏi danh sách đen"
                      className="p-1.5 hover:bg-rose-500/20 text-gray-400 hover:text-rose-300 rounded-lg transition cursor-pointer"
                    >
                      <FaTrash className="text-xs" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
        )}

        {/* ============================================================================== */}
        {/* 5. QUẢN LÝ BỘ NHỚ ĐỆM & SAO LƯU DỮ LIỆU                                       */}
        {/* ============================================================================== */}
        {showCache && (
        <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="flex items-center space-x-2">
              <FaBroom className="text-amber-400 text-lg" />
              <div>
                <h3 className="text-base font-bold text-gray-100">
                  5. Quản Lý Bộ Nhớ Đệm & Sao Lưu Dữ Liệu
                </h3>
                <p className="text-[11px] text-gray-400">
                  Dọn dẹp bộ nhớ đệm cache tức thì hoặc tải bản snapshot cơ sở dữ liệu SQLite về máy tính an toàn.
                </p>
              </div>
            </div>

            <div className="flex items-center space-x-2">
              {isSuperAdmin ? (
                <button
                  type="button"
                  onClick={handleDownloadBackup}
                  disabled={downloadingBackup}
                  className="px-4 py-2.5 rounded-xl bg-amber-500/20 hover:bg-amber-500 hover:text-gray-950 text-amber-400 border border-amber-500/40 font-bold text-xs shadow transition flex items-center space-x-2 shrink-0 cursor-pointer disabled:opacity-50"
                >
                  <FaDownload className={downloadingBackup ? 'animate-bounce' : ''} />
                  <span>{downloadingBackup ? 'Đang Đóng Gói...' : 'Tải Bản Sao Lưu (.sqlite3)'}</span>
                </button>
              ) : (
                <span
                  title="Chức năng tải bản sao lưu CSDL chỉ dành cho Super Admin"
                  className="px-3.5 py-2 rounded-xl bg-gray-900 border border-gray-800 text-gray-500 font-bold text-xs flex items-center space-x-2 shrink-0 cursor-not-allowed"
                >
                  <FaDownload />
                  <span>Sao lưu DB (Super Admin)</span>
                </span>
              )}

              <button
                type="button"
                onClick={() => handlePurgeCache('all')}
                disabled={purgingCache}
                className="px-4 py-2.5 rounded-xl bg-rose-500/20 hover:bg-rose-500 hover:text-white text-rose-400 border border-rose-500/30 font-bold text-xs shadow transition flex items-center space-x-2 shrink-0 cursor-pointer"
              >
                <FaBroom />
                <span>{purgingCache ? 'Đang Xóa Cache...' : 'Xóa Toàn Bộ Cache'}</span>
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-3 border-t border-white/5">
            <span className="text-[11px] font-semibold text-gray-400 mr-1">
              Dọn Dẹp Nhanh Theo Phân Vùng:
            </span>
            <button
              type="button"
              onClick={() => handlePurgeCache('movies')}
              disabled={purgingCache}
              className="px-3 py-1.5 rounded-lg bg-gray-900 hover:bg-gray-800 border border-amber-500/30 text-amber-300 text-xs font-medium transition cursor-pointer"
            >
              Cache Phim & Tập
            </button>
            <button
              type="button"
              onClick={() => handlePurgeCache('ads')}
              disabled={purgingCache}
              className="px-3 py-1.5 rounded-lg bg-gray-900 hover:bg-gray-800 border border-amber-500/30 text-amber-300 text-xs font-medium transition cursor-pointer"
            >
              Cache Quảng Cáo
            </button>
            <button
              type="button"
              onClick={() => handlePurgeCache('taxonomy')}
              disabled={purgingCache}
              className="px-3 py-1.5 rounded-lg bg-gray-900 hover:bg-gray-800 border border-amber-500/30 text-amber-300 text-xs font-medium transition cursor-pointer"
            >
              Cache Thể Loại & Menu
            </button>
            <button
              type="button"
              onClick={() => handlePurgeCache('settings')}
              disabled={purgingCache}
              className="px-3 py-1.5 rounded-lg bg-gray-900 hover:bg-gray-800 border border-amber-500/30 text-amber-300 text-xs font-medium transition cursor-pointer"
            >
              Cache Cài Đặt Hệ Thống
            </button>
          </div>
        </div>
        )}

        {/* ============================================================================== */}
        {/* 6. NHẬT KÝ KIỂM TOÁN THAO TÁC QUẢN TRỊ                                         */}
        {/* ============================================================================== */}
        {showAudit && (
        <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center space-x-2">
              <FaHistory className="text-amber-400 text-lg" />
              <div>
                <h3 className="text-base font-bold text-gray-100">
                  6. Nhật Ký Kiểm Toán Thao Tác Quản Trị (Admin Audit Trail)
                </h3>
                <p className="text-[11px] text-gray-400">
                  Lưu vết toàn bộ thao tác sửa, xóa, duyệt quảng cáo, transcode hoặc thay đổi nhạy cảm để kiểm toán an ninh.
                </p>
              </div>
            </div>
            <div className="flex items-center space-x-2">
              {isSuperAdmin && (
                <button
                  type="button"
                  onClick={handlePurgeLogs}
                  disabled={purgingLogs}
                  className="text-xs text-rose-400 hover:text-rose-300 font-bold px-3 py-1.5 rounded-lg bg-gray-900 border border-rose-500/30 hover:bg-rose-500/10 transition cursor-pointer disabled:opacity-50"
                >
                  {purgingLogs ? 'Đang Dọn Dẹp...' : 'Dọn Dẹp Logs (> 30 Ngày)'}
                </button>
              )}
              <button
                type="button"
                onClick={fetchAuditLogs}
                disabled={loadingLogs}
                className="text-xs text-amber-400 hover:text-amber-300 font-bold px-3 py-1.5 rounded-lg bg-gray-900 border border-amber-500/30"
              >
                {loadingLogs ? 'Đang Tải...' : 'Làm Mới Log'}
              </button>
            </div>
          </div>

          <div className="overflow-x-auto max-h-72 overflow-y-auto border border-gray-800 rounded-xl">
            <table className="w-full text-left text-xs text-gray-300">
              <thead className="bg-[#090A10] text-gray-400 uppercase text-[10px] sticky top-0 border-b border-gray-800">
                <tr>
                  <th className="py-2.5 px-3">Thời Gian</th>
                  <th className="py-2.5 px-3">Quản Trị Viên</th>
                  <th className="py-2.5 px-3">Hành Động</th>
                  <th className="py-2.5 px-3">Đối Tượng</th>
                  <th className="py-2.5 px-3">Địa Chỉ IP</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-800/60 bg-gray-950/40 font-mono text-[11px]">
                {auditLogs.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-4 text-center text-gray-500 italic font-sans">
                      Chưa ghi nhận thao tác kiểm toán nào.
                    </td>
                  </tr>
                ) : (
                  auditLogs.map((log) => (
                    <tr key={log.id} className="hover:bg-amber-500/5 transition">
                      <td className="py-2 px-3 text-gray-400 whitespace-nowrap">
                        {formatDateTimeVN(log.created_at || log.timestamp)}
                      </td>
                      <td className="py-2 px-3 font-bold text-amber-300">{log.username}</td>
                      <td className="py-2 px-3 font-sans font-bold text-white">{log.action}</td>
                      <td
                        className="py-2 px-3 text-gray-300 font-sans truncate max-w-xs"
                        title={log.target_id || ''}
                      >
                        {log.target_model ? `[${log.target_model}] ` : ''}
                        {log.target_id || '-'}
                      </td>
                      <td className="py-2 px-3 text-gray-400">{log.ip_address || '-'}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
        )}

        {/* ============================================================================== */}
        {/* SUBMIT BUTTON                                                                  */}
        {/* ============================================================================== */}
        {showStickySubmit && (
        <div className="sticky bottom-4 z-40 bg-gray-950/90 backdrop-blur-md p-4 rounded-2xl border border-amber-500/30 shadow-2xl flex items-center justify-between">
          <div className="text-xs text-gray-400 hidden sm:block">
            Mọi thay đổi thương hiệu, thông báo player và chân trang sẽ lập tức đồng bộ sau khi lưu.
          </div>
          <button
            type="submit"
            disabled={loading}
            className="w-full sm:w-auto flex items-center justify-center space-x-2 px-8 py-3 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:from-amber-400 hover:to-amber-500 text-gray-950 font-black text-sm shadow-xl shadow-amber-500/25 transition hover:scale-105 active:scale-95 cursor-pointer"
          >
            <FaSave className="text-base" />
            <span>
              {loading
                ? 'Đang Lưu...'
                : sectionFilter === 'footer'
                ? 'Lưu Cấu Hình Chân Trang'
                : 'Lưu Toàn Bộ Cài Đặt'}
            </span>
          </button>
        </div>
        )}
      </form>
    </div>
  )
}

export default SettingsModule
