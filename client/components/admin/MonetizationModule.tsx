import React, { useState, useEffect, useRef } from 'react'
import api from 'utils/api'
import { sanitizeHttpUrl } from 'utils'
import { AdsManagerModule } from './AdsManagerModule'
import {
  FaCoins,
  FaEye,
  FaCrown,
  FaShieldAlt,
  FaBan,
  FaCheckCircle,
  FaSearch,
  FaShareAlt,
  FaGoogle,
  FaCopy,
  FaExternalLinkAlt,
  FaCheck,
  FaSyncAlt,
  FaToggleOn,
  FaToggleOff,
  FaFileCode,
} from 'react-icons/fa'

export interface MonetizationModuleProps {
  initialTab?: 'ads' | 'seo' | 'vip'
}

export const MonetizationModule: React.FC<MonetizationModuleProps> = ({
  initialTab = 'ads',
}) => {
  const [activeTab, setActiveTab] = useState<'ads' | 'seo' | 'vip'>(initialTab)
  const [statusBanner, setStatusBanner] = useState<string | null>(null)

  useEffect(() => {
    setActiveTab(initialTab)
  }, [initialTab])

  // Token Orders & Bank Settings (KHÔNG hardcode STK/ví mẫu)
  const [tokenOrders, setTokenOrders] = useState<any[]>([])
  const [bankConfig, setBankConfig] = useState({
    deposit_enabled: 'true',
    token_deposit_master_enabled: 'true',
    bank_qr_mode: 'vietqr',
    bank_code: 'MB',
    bank_name: 'MBBank (Quân Đội)',
    bank_account: '',
    bank_holder: '',
    bank_custom_qr_url: '',
    bank_memo_prefix: 'MEOPHIM {code}',
    bank_note:
      'Vui lòng điền chính xác Nội dung chuyển khoản ở trên để hệ thống tự động cộng Token vào tài khoản của bạn ngay khi nhận được tiền.',
    token_rate_vnd: '1000',
    crypto_deposit_enabled: 'true',
    crypto_network: 'USDT (BEP-20)',
    crypto_wallet_address: '',
    crypto_qr_image: '',
    crypto_rate_usdt: '25',
    crypto_instructions:
      'Vui lòng chuyển USDT theo đúng Mạng Lưới hiển thị ở trên. Sau khi hoàn tất giao dịch trên Trust Wallet/ví Crypto, hãy dán Mã giao dịch (TXID) vào bên dưới để Admin kiểm tra và cộng Token.',
  })
  const [uploadingCryptoQr, setUploadingCryptoQr] = useState(false)
  const cryptoQrInputRef = useRef<HTMLInputElement>(null)
  const [savingBank, setSavingBank] = useState(false)
  const [copiedTxid, setCopiedTxid] = useState<string | null>(null)

  const handleCopyTxid = (txid: string) => {
    const cleanTx = (txid || '').trim()
    if (!cleanTx) return
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(cleanTx).then(() => {
        setCopiedTxid(txid)
        setTimeout(() => setCopiedTxid(null), 2000)
      }).catch(() => {})
    } else if (typeof document !== 'undefined') {
      try {
        const textarea = document.createElement('textarea')
        textarea.value = cleanTx
        textarea.style.position = 'fixed'
        textarea.style.opacity = '0'
        document.body.appendChild(textarea)
        textarea.select()
        document.execCommand('copy')
        document.body.removeChild(textarea)
        setCopiedTxid(txid)
        setTimeout(() => setCopiedTxid(null), 2000)
      } catch (e) {}
    }
  }

  // SEO Config state
  const fallbackOrigin = typeof window !== 'undefined' ? window.location.origin : ''
  const fallbackSitemap = fallbackOrigin ? `${fallbackOrigin}/sitemap.xml` : '/sitemap.xml'

  const [seoConfig, setSeoConfig] = useState({
    site_name: 'MeoPhim',
    site_url: fallbackOrigin,
    title_template: 'Xem Phim {name} ({year}) {quality} {labels} | {site_name}',
    description_template: 'Xem phim {name} ({origin_name}) trọn bộ Full HD vietsub thuyết minh. {description}',
    episode_title_template: 'Xem Phim {name} {episode} Vietsub Full HD | {site_name}',
    keywords_template: '{name}, xem phim {name}, {origin_name}, phim {year}, {genres}',
    og_image_default: '/branding/meo-avatar.webp',
    google_verification: '',
  })
  const [savingSeo, setSavingSeo] = useState(false)
  const [seoPreview, setSeoPreview] = useState<any>(null)
  const [sitemapInfo, setSitemapInfo] = useState<any>({
    total_movies: 0,
    sitemap_url: fallbackSitemap,
    last_modified: new Date().toISOString(),
  })
  const [copiedSitemap, setCopiedSitemap] = useState(false)

  useEffect(() => {
    fetchSeoData()
    fetchTokenData()
  }, [])

  const BANK_PRESETS = [
    { code: 'MB', name: 'MBBank (Quân Đội)' },
    { code: 'VCB', name: 'Vietcombank (Ngoại Thương)' },
    { code: 'TCB', name: 'Techcombank (Kỹ Thương)' },
    { code: 'ACB', name: 'ACB (Á Châu)' },
    { code: 'BIDV', name: 'BIDV (Đầu Tư & Phát Triển)' },
    { code: 'ICB', name: 'VietinBank (Công Thương)' },
    { code: 'VPB', name: 'VPBank (Việt Nam Thịnh Vượng)' },
    { code: 'TPB', name: 'TPBank (Tiên Phong)' },
    { code: 'MSB', name: 'MSB (Hàng Hải)' },
    { code: 'SHB', name: 'SHB (Sài Gòn - Hà Nội)' },
    { code: 'STB', name: 'Sacombank (Sài Gòn Thương Tín)' },
    { code: 'VIB', name: 'VIB (Quốc Tế)' },
    { code: 'HDB', name: 'HDBank (Phát Triển TP.HCM)' },
    { code: 'LPB', name: 'LPBank (Lộc Phát)' },
    { code: 'OCB', name: 'OCB (Phương Đông)' },
  ]

  const buildPreviewMemo = (rawPrefix: string, sampleCode = 'TP888999') => {
    const clean = (rawPrefix || 'NAP')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .replace(/đ/g, 'd')
      .replace(/Đ/g, 'D')
      .replace(/[^A-Za-z0-9\s\{\}]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
    const base = clean || 'NAP'
    const withCode = /\{code\}/i.test(base)
      ? base.replace(/\{code\}/gi, sampleCode)
      : `${base} ${sampleCode}`
    return withCode
      .replace(/[^A-Za-z0-9\s]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .toUpperCase()
  }

  const handleQrFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    if (file.size > 3 * 1024 * 1024) {
      setStatusBanner('❌ Ảnh QR quá lớn! Vui lòng chọn ảnh dưới 3MB.')
      return
    }
    try {
      const formData = new FormData()
      formData.append('file', file)
      formData.append('folder', 'uploads')
      const res: any = await api.post('/api/admin-suite/media/upload-image/', formData)
      const data = res?.data || res || {}
      const uploadedUrl = data?.url || data?.media_url || data?.image_url || ''
      if (!uploadedUrl) {
        throw new Error('Server không trả về URL ảnh QR.')
      }
      setBankConfig((prev) => ({
        ...prev,
        bank_qr_mode: 'custom',
        bank_custom_qr_url: uploadedUrl,
      }))
      setStatusBanner('✅ Đã tải ảnh QR ngân hàng lên VPS thành công. Hãy bấm Lưu cài đặt.')
    } catch (err: any) {
      setStatusBanner('❌ ' + (err?.detail || err?.message || 'Tải ảnh QR ngân hàng thất bại.'))
    }
  }

  const handleResetBankPrivacy = async () => {
    const safeDefaults = {
      ...bankConfig,
      bank_code: 'MB',
      bank_name: 'MBBank (Quân Đội)',
      bank_account: '',
      bank_holder: '',
      bank_custom_qr_url: '',
      bank_memo_prefix: 'MEOPHIM {code}',
      crypto_wallet_address: '',
      crypto_qr_image: '',
    }
    setBankConfig(safeDefaults)
    setSavingBank(true)
    try {
      await api.post('/api/admin-suite/settings/save/', safeDefaults)
      setStatusBanner('Đã xóa thông tin tài khoản/ví và đặt lại trạng thái trống an toàn!')
      setTimeout(() => setStatusBanner(null), 3500)
    } catch (err: any) {
      alert(err?.detail || err?.message || 'Lỗi đặt lại thông tin')
    } finally {
      setSavingBank(false)
    }
  }

  const fetchTokenData = async () => {
    try {
      const [ordRes, setRes] = await Promise.all([
        api.get('/api/admin-suite/tokens/orders/').catch(() => ({ data: [] })),
        api.get('/api/admin-suite/settings/').catch(() => ({ data: null })),
      ])
      if (Array.isArray(ordRes.data)) setTokenOrders(ordRes.data)
      if (setRes.data) {
        setBankConfig({
          deposit_enabled: setRes.data.deposit_enabled || 'true',
          token_deposit_master_enabled:
            setRes.data.token_deposit_master_enabled !== undefined
              ? setRes.data.token_deposit_master_enabled
              : setRes.data.deposit_enabled || 'true',
          bank_qr_mode: setRes.data.bank_qr_mode || 'vietqr',
          bank_code: setRes.data.bank_code || 'MB',
          bank_name: setRes.data.bank_name || 'MBBank (Quân Đội)',
          bank_account: setRes.data.bank_account || '',
          bank_holder: setRes.data.bank_holder || '',
          bank_custom_qr_url: setRes.data.bank_custom_qr_url || '',
          bank_memo_prefix: setRes.data.bank_memo_prefix || 'MEOPHIM {code}',
          bank_note:
            setRes.data.bank_note ||
            'Vui lòng điền chính xác Nội dung chuyển khoản ở trên để hệ thống tự động cộng Token vào tài khoản của bạn ngay khi nhận được tiền.',
          token_rate_vnd: setRes.data.token_rate_vnd || '1000',
          crypto_deposit_enabled: setRes.data.crypto_deposit_enabled || 'true',
          crypto_network: setRes.data.crypto_network || 'USDT (BEP-20)',
          crypto_wallet_address: setRes.data.crypto_wallet_address || '',
          crypto_qr_image: setRes.data.crypto_qr_image || '',
          crypto_rate_usdt: setRes.data.crypto_rate_usdt || '25',
          crypto_instructions:
            setRes.data.crypto_instructions ||
            'Vui lòng chuyển USDT theo đúng Mạng Lưới hiển thị ở trên. Sau khi hoàn tất giao dịch trên Trust Wallet/ví Crypto, hãy dán Mã giao dịch (TXID) vào bên dưới để Admin kiểm tra và cộng Token.',
        })
      }
    } catch (e) {}
  }

  const handleApproveOrder = async (orderId: string) => {
    try {
      const res = await api.post(`/api/admin-suite/tokens/orders/${orderId}/approve/`)
      setStatusBanner(res.data?.detail || 'Đã duyệt lệnh nạp token thành công!')
      fetchTokenData()
      setTimeout(() => setStatusBanner(null), 3500)
    } catch (err: any) {
      alert(err?.detail || err?.message || 'Lỗi khi duyệt lệnh nạp token')
    }
  }

  const handleRejectOrder = async (orderId: string) => {
    try {
      const res = await api.post(`/api/admin-suite/tokens/orders/${orderId}/reject/`)
      setStatusBanner('Đã từ chối lệnh nạp token.')
      fetchTokenData()
      setTimeout(() => setStatusBanner(null), 3500)
    } catch (err: any) {
      alert(err?.detail || err?.message || 'Lỗi khi từ chối lệnh')
    }
  }

  const handleToggleMasterDeposit = async () => {
    const prevDeposit = bankConfig.deposit_enabled
    const prevMaster = bankConfig.token_deposit_master_enabled
    const nextVal =
      prevDeposit === 'false' || prevMaster === 'false' ? 'true' : 'false'
    setBankConfig((prev) => ({
      ...prev,
      deposit_enabled: nextVal,
      token_deposit_master_enabled: nextVal,
    }))
    try {
      await api.post('/api/admin-suite/settings/save/', {
        deposit_enabled: nextVal,
        token_deposit_master_enabled: nextVal,
      })
      setStatusBanner(
        nextVal === 'true'
          ? 'Đã MỞ lại cổng nạp Token toàn hệ thống!'
          : 'Đã TẠM ĐÓNG (bảo trì) cổng nạp Token toàn hệ thống!'
      )
      setTimeout(() => setStatusBanner(null), 3500)
    } catch (err: any) {
      setBankConfig((prev) => ({
        ...prev,
        deposit_enabled: prevDeposit,
        token_deposit_master_enabled: prevMaster,
      }))
      alert(err?.detail || err?.message || 'Lỗi khi cập nhật trạng thái cổng nạp')
    }
  }

  const handleSaveBankConfig = async (e: React.FormEvent) => {
    e.preventDefault()
    setSavingBank(true)
    try {
      await api.post('/api/admin-suite/settings/save/', bankConfig)
      setStatusBanner('Đã lưu thông tin tài khoản ngân hàng và tỷ lệ Token thành công!')
      setTimeout(() => setStatusBanner(null), 3500)
    } catch (err: any) {
      alert(err?.detail || err?.message || 'Lỗi lưu thông tin')
    } finally {
      setSavingBank(false)
    }
  }

  const fetchSeoData = async () => {
    try {
      const [cfgRes, prevRes, smRes] = await Promise.all([
        api.get('/api/admin-suite/seo/config/').catch(() => ({ data: null })),
        api.get('/api/admin-suite/seo/preview/').catch(() => ({ data: null })),
        api.get('/api/admin-suite/seo/sitemap-info/').catch(() => ({ data: null })),
      ])
      if (cfgRes.data) setSeoConfig((prev) => ({ ...prev, ...cfgRes.data }))
      if (prevRes.data) setSeoPreview(prevRes.data)
      if (smRes.data) setSitemapInfo(smRes.data)
    } catch (err) {
      console.error(err)
    }
  }

  // Save SEO templates
  const handleSaveSeo = async (e: React.FormEvent) => {
    e.preventDefault()
    setSavingSeo(true)
    try {
      await api.post('/api/admin-suite/seo/config/save/', seoConfig)
      setStatusBanner('Đã lưu cấu hình mẫu SEO động và cập nhật thẻ Meta/OpenGraph!')
      setTimeout(() => setStatusBanner(null), 4000)
      fetchSeoData()
    } catch (err: any) {
      alert('Lỗi lưu SEO: ' + (err.detail || err.message))
    } finally {
      setSavingSeo(false)
    }
  }

  const handleCopySitemap = async () => {
    const url = sitemapInfo?.sitemap_url || fallbackSitemap
    let copied = false
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(url)
        copied = true
      }
    } catch {
      copied = false
    }
    if (!copied && typeof document !== 'undefined') {
      try {
        const ta = document.createElement('textarea')
        ta.value = url
        ta.style.position = 'fixed'
        ta.style.opacity = '0'
        document.body.appendChild(ta)
        ta.select()
        copied = document.execCommand('copy')
        document.body.removeChild(ta)
      } catch {
        copied = false
      }
    }
    if (copied) {
      setCopiedSitemap(true)
      setTimeout(() => setCopiedSitemap(false), 2000)
    }
  }

  return (
    <div className="space-y-8">
      {/* Header Title & Subtabs */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl sm:text-2xl font-black gold-gradient-text uppercase tracking-wide">
            Doanh Thu, Quảng Cáo & SEO Tự Động
          </h2>
          <p className="text-xs sm:text-sm text-gray-400 mt-1">
            Quản lý hệ thống quảng cáo trực quan, tối ưu SEO động, XML Sitemap, đơn nạp Token và gói hội viên VIP.
          </p>
        </div>

        {/* Subtabs Switcher */}
        <div className="flex items-center space-x-1.5 p-1 rounded-2xl bg-[#0b0c13] border border-amber-500/20 shrink-0">
          <button
            type="button"
            onClick={() => setActiveTab('ads')}
            className={`px-4 py-2 rounded-xl text-xs font-bold transition flex items-center space-x-2 cursor-pointer ${
              activeTab === 'ads'
                ? 'bg-amber-500 text-black shadow-md shadow-amber-500/30'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <FaCoins />
            <span>Quảng Cáo & Tài Trợ</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('seo')}
            className={`px-4 py-2 rounded-xl text-xs font-bold transition flex items-center space-x-2 cursor-pointer ${
              activeTab === 'seo'
                ? 'bg-amber-500 text-black shadow-md shadow-amber-500/30'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <FaSearch />
            <span>Tối Ưu SEO & Sitemap</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('vip')}
            className={`px-4 py-2 rounded-xl text-xs font-bold transition flex items-center space-x-2 cursor-pointer ${
              activeTab === 'vip'
                ? 'bg-amber-500 text-black shadow-md shadow-amber-500/30'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <FaCrown />
            <span>Gói Nạp & Hội Viên VIP</span>
          </button>
        </div>
      </div>

      {statusBanner && (
        <div className="p-4 rounded-2xl bg-emerald-500/15 border border-emerald-500/40 text-emerald-300 text-xs font-bold flex items-center space-x-2.5 shadow-lg animate-fade-in">
          <FaCheckCircle className="text-emerald-400 text-base shrink-0" />
          <span>{statusBanner}</span>
        </div>
      )}

      {/* ==================== TAB 1: ADS & VIP PROMO STUDIO ==================== */}
      {activeTab === 'ads' && <AdsManagerModule />}

      {/* ==================== TAB 2: SEO & SITEMAP ==================== */}
      {activeTab === 'seo' && (
        <div className="space-y-6">
          {/* SEO TEMPLATE CONFIGURATION */}
          <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-6">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div>
                <h3 className="text-base font-bold text-gray-100 flex items-center space-x-2">
                  <FaSearch className="text-amber-400" />
                  <span>Cấu Hình Mẫu SEO Tự Động (Dynamic Meta Tags & Structured Data)</span>
                </h3>
                <p className="text-xs text-gray-400 mt-0.5">
                  Tự động chèn thẻ Meta Title, Meta Description, Open Graph và Schema.org cho hàng nghìn phim.
                </p>
              </div>

              <button
                type="button"
                onClick={fetchSeoData}
                className="px-3 py-1.5 rounded-xl bg-gray-900 border border-gray-800 hover:border-amber-500 text-xs font-bold text-gray-300 hover:text-white flex items-center space-x-2 transition"
              >
                <FaSyncAlt />
                <span>Làm Mới</span>
              </button>
            </div>

            <form onSubmit={handleSaveSeo} className="space-y-4 text-xs">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label className="block text-gray-300 font-bold mb-1">Tên Website (Site Name)</label>
                  <input
                    type="text"
                    value={seoConfig.site_name}
                    onChange={(e) => setSeoConfig({ ...seoConfig, site_name: e.target.value })}
                    className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-gray-200 focus:outline-none focus:border-amber-500"
                  />
                </div>
                <div>
                  <label className="block text-gray-300 font-bold mb-1">URL Website Gốc (Site URL)</label>
                  <input
                    type="text"
                    value={seoConfig.site_url}
                    onChange={(e) => setSeoConfig({ ...seoConfig, site_url: e.target.value })}
                    className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-gray-200 focus:outline-none focus:border-amber-500"
                  />
                </div>
              </div>

              <div>
                <label className="block text-gray-300 font-bold mb-1">
                  Mẫu Tiêu Đề Phim Lẻ / Phim Bộ (Meta Title Template)
                </label>
                <input
                  type="text"
                  value={seoConfig.title_template}
                  onChange={(e) => setSeoConfig({ ...seoConfig, title_template: e.target.value })}
                  placeholder="Xem Phim {name} ({year}) {quality} {labels} | {site_name}"
                  className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-amber-300 font-mono focus:outline-none focus:border-amber-500"
                />
              </div>

              <div>
                <label className="block text-gray-300 font-bold mb-1">
                  Mẫu Tiêu Đề Tập Phim Xem Phim (Episode Meta Title Template)
                </label>
                <input
                  type="text"
                  value={seoConfig.episode_title_template}
                  onChange={(e) =>
                    setSeoConfig({ ...seoConfig, episode_title_template: e.target.value })
                  }
                  placeholder="Xem Phim {name} {episode} Vietsub Full HD | {site_name}"
                  className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-amber-300 font-mono focus:outline-none focus:border-amber-500"
                />
              </div>

              <div>
                <label className="block text-gray-300 font-bold mb-1">
                  Mẫu Mô Tả Tìm Kiếm (Meta Description Template)
                </label>
                <textarea
                  rows={2}
                  value={seoConfig.description_template}
                  onChange={(e) =>
                    setSeoConfig({ ...seoConfig, description_template: e.target.value })
                  }
                  placeholder="Xem phim {name} ({origin_name}) trọn bộ Full HD vietsub thuyết minh. {description}"
                  className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-gray-200 focus:outline-none focus:border-amber-500"
                />
              </div>

              <div>
                <label className="block text-gray-300 font-bold mb-1">
                  Mẫu Từ Khóa Tìm Kiếm (Meta Keywords Template)
                </label>
                <input
                  type="text"
                  value={seoConfig.keywords_template}
                  onChange={(e) =>
                    setSeoConfig({ ...seoConfig, keywords_template: e.target.value })
                  }
                  placeholder="{name}, xem phim {name}, {origin_name}, phim {year}, {genres}"
                  className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-gray-200 focus:outline-none focus:border-amber-500"
                />
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label className="block text-gray-300 font-bold mb-1">
                    Ảnh OpenGraph Mặc Định (Social Share Thumbnail)
                  </label>
                  <input
                    type="text"
                    value={seoConfig.og_image_default}
                    onChange={(e) =>
                      setSeoConfig({ ...seoConfig, og_image_default: e.target.value })
                    }
                    placeholder="/branding/meo-avatar.webp"
                    className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-gray-200 focus:outline-none focus:border-amber-500"
                  />
                </div>
                <div>
                  <label className="block text-gray-300 font-bold mb-1">
                    Google Search Console Verification Tag
                  </label>
                  <input
                    type="text"
                    value={seoConfig.google_verification}
                    onChange={(e) =>
                      setSeoConfig({ ...seoConfig, google_verification: e.target.value })
                    }
                    placeholder="google-site-verification=xxxxxxxx"
                    className="w-full bg-gray-950 border border-gray-800 rounded-xl px-3.5 py-2.5 text-gray-200 focus:outline-none focus:border-amber-500"
                  />
                </div>
              </div>

              {/* Variable Cheatsheet */}
              <div className="p-3.5 rounded-xl bg-amber-500/5 border border-amber-500/20 text-[11px] text-gray-300 space-y-1">
                <div className="font-bold text-amber-300">Biến động hỗ trợ chèn vào mẫu SEO:</div>
                <div className="flex flex-wrap gap-2 text-[10px] font-mono">
                  <span className="px-1.5 py-0.5 rounded bg-gray-900 text-amber-400">{"{name}"} (Tên tiếng Việt)</span>
                  <span className="px-1.5 py-0.5 rounded bg-gray-900 text-amber-400">{"{origin_name}"} (Tên gốc)</span>
                  <span className="px-1.5 py-0.5 rounded bg-gray-900 text-amber-400">{"{year}"} (Năm phát hành)</span>
                  <span className="px-1.5 py-0.5 rounded bg-gray-900 text-amber-400">{"{quality}"} (FHD / 4K)</span>
                  <span className="px-1.5 py-0.5 rounded bg-gray-900 text-amber-400">{"{labels}"} (Vietsub / Thuyết minh)</span>
                  <span className="px-1.5 py-0.5 rounded bg-gray-900 text-amber-400">{"{genres}"} (Thể loại)</span>
                  <span className="px-1.5 py-0.5 rounded bg-gray-900 text-amber-400">{"{episode}"} (Tập 1, Tập 2...)</span>
                  <span className="px-1.5 py-0.5 rounded bg-gray-900 text-amber-400">{"{site_name}"} (Tên trang web)</span>
                </div>
              </div>

              <div className="flex justify-end pt-2">
                <button
                  type="submit"
                  disabled={savingSeo}
                  className="px-6 py-2.5 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:from-amber-400 hover:to-amber-500 text-black font-extrabold text-xs shadow-lg shadow-amber-500/20 transition"
                >
                  {savingSeo ? 'Đang Lưu Mẫu...' : 'Lưu Mẫu SEO Động'}
                </button>
              </div>
            </form>
          </div>

          {/* REALTIME GOOGLE SERP & SOCIAL CARD PREVIEW */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            {/* Google SERP Card */}
            <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-4">
              <div className="flex items-center space-x-2 text-gray-200 font-bold text-xs">
                <FaGoogle className="text-amber-400" />
                <span>Xem Trước Kết Quả Tìm Kiếm Google (Google SERP Snippet)</span>
              </div>

              <div className="p-4 rounded-xl bg-white text-gray-900 space-y-1.5 shadow">
                <div className="text-[11px] text-gray-600 flex items-center space-x-1 truncate font-sans">
                  <span>{seoConfig.site_url}</span>
                  <span>›</span>
                  <span className="text-gray-500">phim › {seoPreview?.slug || 'em-trong-khung-anh'}</span>
                </div>
                <div className="text-base text-[#1a0dab] hover:underline font-medium cursor-pointer line-clamp-1">
                  {seoPreview?.title || `${seoConfig.site_name} - Xem Phim Online Full HD`}
                </div>
                <div className="text-xs text-[#4d5156] line-clamp-2 leading-relaxed">
                  {seoPreview?.description ||
                    'Xem phim chất lượng cao Full HD vietsub thuyết minh không gián đoạn.'}
                </div>
              </div>
            </div>

            {/* Social Share Card (Open Graph) */}
            <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-4">
              <div className="flex items-center space-x-2 text-gray-200 font-bold text-xs">
                <FaShareAlt className="text-amber-400" />
                <span>Thẻ Xem Trước Khi Chia Sẻ Mạng Xã Hội (Facebook / Zalo OpenGraph)</span>
              </div>

              <div className="rounded-xl border border-gray-800 bg-[#0d0e15] overflow-hidden">
                <div className="h-28 bg-gray-900 flex items-center justify-center overflow-hidden">
                  {seoPreview?.poster_url ? (
                    <img
                      src={seoPreview.poster_url}
                      alt="OG Preview"
                      className="w-full h-full object-cover"
                    />
                  ) : (
                    <div className="text-gray-500 text-xs">Chưa có ảnh đại diện</div>
                  )}
                </div>
                <div className="p-3 space-y-1">
                  <div className="text-[10px] uppercase text-gray-400 font-bold tracking-wider">
                    {seoConfig.site_name}
                  </div>
                  <div className="text-xs font-black text-white line-clamp-1">
                    {seoPreview?.title || 'Xem Phim Full HD Vietsub'}
                  </div>
                  <div className="text-[11px] text-gray-400 line-clamp-2">
                    {seoPreview?.description || 'Nền tảng xem phim chất lượng cao hàng đầu.'}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* DYNAMIC XML SITEMAP */}
          <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="flex items-center space-x-2">
                <FaFileCode className="text-amber-400 text-lg" />
                <div>
                  <h4 className="text-base font-bold text-gray-100">
                    Sơ Đồ Trang Web Động (Dynamic XML Sitemap)
                  </h4>
                  <p className="text-xs text-gray-400 mt-0.5">
                    Tự động tạo URL chuẩn cho Googlebot thu thập dữ liệu ngay khi có phim hoặc tập mới.
                  </p>
                </div>
              </div>

              <span className="px-3 py-1 rounded-full bg-emerald-500/10 text-emerald-400 border border-emerald-500/30 text-xs font-bold font-mono">
                {sitemapInfo?.total_movies || 0} Phim Trong Sitemap
              </span>
            </div>

            <div className="flex flex-col sm:flex-row items-center gap-3">
              <div className="flex-1 w-full p-2.5 rounded-xl bg-gray-950 border border-gray-800 font-mono text-xs text-amber-300 truncate">
                {sitemapInfo?.sitemap_url || fallbackSitemap}
              </div>

              <div className="flex items-center space-x-2 shrink-0">
                <button
                  type="button"
                  onClick={handleCopySitemap}
                  className="px-4 py-2.5 rounded-xl bg-gray-900 border border-gray-800 hover:border-amber-500 text-xs font-bold text-gray-200 hover:text-white flex items-center space-x-2 transition"
                >
                  {copiedSitemap ? <FaCheck className="text-emerald-400" /> : <FaCopy />}
                  <span>{copiedSitemap ? 'Đã Sao Chép' : 'Sao Chép Link'}</span>
                </button>

                <a
                  href="/sitemap.xml"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="px-4 py-2.5 rounded-xl bg-amber-500 hover:bg-amber-400 text-black text-xs font-bold flex items-center space-x-2 transition"
                >
                  <FaExternalLinkAlt />
                  <span>Mở XML</span>
                </a>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ==================== TAB 3: VIP TIERS & TOKEN DEPOSIT ==================== */}
      {activeTab === 'vip' && (
        <div className="space-y-6">
          {/* CẤU HÌNH TÀI KHOẢN NGÂN HÀNG NHẬN TIỀN, MÃ QR & NỘI DUNG CHUYỂN KHOẢN */}
          <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-5">
            <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 border-b border-gray-800/80 pb-4">
              <div className="flex items-center space-x-3">
                <span className="p-2.5 rounded-xl bg-amber-500/20 text-amber-400 border border-amber-500/40 text-lg">
                  <FaCoins />
                </span>
                <div>
                  <h3 className="text-base font-bold text-gray-100">
                    Cấu Hình Cổng Nạp Token, Mã QR & Nội Dung Chuyển Khoản
                  </h3>
                  <p className="text-xs text-gray-400 mt-0.5">
                    Kiểm soát hoàn toàn thông tin ngân hàng, tự động tạo VietQR hoặc tải ảnh QR riêng, tùy chỉnh cú pháp nội dung CK bảo mật (không lộ email).
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2.5">
                {/* Công tắc Bật / Tắt cổng nạp */}
                <button
                  type="button"
                  onClick={handleToggleMasterDeposit}
                  disabled={savingBank}
                  className={`px-3.5 py-2 rounded-xl border text-xs font-extrabold flex items-center space-x-2 transition ${
                    bankConfig.deposit_enabled !== 'false' && bankConfig.token_deposit_master_enabled !== 'false'
                      ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                      : 'bg-rose-500/15 border-rose-500/40 text-rose-300'
                  }`}
                >
                  {bankConfig.deposit_enabled !== 'false' && bankConfig.token_deposit_master_enabled !== 'false' ? (
                    <>
                      <FaToggleOn className="text-base text-emerald-400" />
                      <span>Cổng Nạp: ĐANG MỞ</span>
                    </>
                  ) : (
                    <>
                      <FaToggleOff className="text-base text-rose-400" />
                      <span>Cổng Nạp: TẠM ĐÓNG (Bảo trì toàn bộ)</span>
                    </>
                  )}
                </button>

                {/* Nút xóa nhanh thông tin cá nhân */}
                <button
                  type="button"
                  onClick={handleResetBankPrivacy}
                  disabled={savingBank}
                  className="px-3.5 py-2 rounded-xl bg-gray-900 hover:bg-rose-500/20 border border-gray-800 hover:border-rose-500/40 text-gray-300 hover:text-rose-300 text-xs font-bold flex items-center space-x-1.5 transition"
                  title="Xóa thông tin cá nhân và đặt về tài khoản mặc định an toàn"
                >
                  <FaShieldAlt className="text-amber-400" />
                  <span>Đặt Lại Mặc Định An Toàn</span>
                </button>
              </div>
            </div>

            <form onSubmit={handleSaveBankConfig} className="grid grid-cols-1 lg:grid-cols-12 gap-6 text-xs">
              {/* CỘT TRÁI (7/12): CÁC TRƯỜNG CẤU HÌNH CHI TIẾT */}
              <div className="lg:col-span-7 space-y-4">
                {/* 1. Chế độ hiển thị Mã QR */}
                <div className="p-4 rounded-xl bg-gray-950/90 border border-gray-800 space-y-3">
                  <label className="block text-amber-400 font-extrabold uppercase tracking-wider text-[11px]">
                    1. Chế Độ Hiển Thị Mã QR Thanh Toán
                  </label>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <button
                      type="button"
                      onClick={() => setBankConfig({ ...bankConfig, bank_qr_mode: 'vietqr' })}
                      className={`p-3 rounded-xl border text-left transition ${
                        bankConfig.bank_qr_mode !== 'custom'
                          ? 'bg-amber-500/15 border-amber-500 text-amber-200 shadow-md shadow-amber-500/10'
                          : 'bg-gray-900/60 border-gray-800 text-gray-400 hover:text-gray-200'
                      }`}
                    >
                      <div className="font-extrabold text-xs flex items-center justify-between">
                        <span>⚡ VietQR Tự Động (Napas247)</span>
                        {bankConfig.bank_qr_mode !== 'custom' && <FaCheckCircle className="text-amber-400" />}
                      </div>
                      <p className="text-[11px] text-gray-400 mt-1">
                        Tự sinh mã QR động khớp đúng Số tiền & Nội dung CK của từng đơn nạp.
                      </p>
                    </button>

                    <button
                      type="button"
                      onClick={() => setBankConfig({ ...bankConfig, bank_qr_mode: 'custom' })}
                      className={`p-3 rounded-xl border text-left transition ${
                        bankConfig.bank_qr_mode === 'custom'
                          ? 'bg-amber-500/15 border-amber-500 text-amber-200 shadow-md shadow-amber-500/10'
                          : 'bg-gray-900/60 border-gray-800 text-gray-400 hover:text-gray-200'
                      }`}
                    >
                      <div className="font-extrabold text-xs flex items-center justify-between">
                        <span>🖼️ Ảnh QR Tùy Chỉnh (Tải Ảnh Riêng)</span>
                        {bankConfig.bank_qr_mode === 'custom' && <FaCheckCircle className="text-amber-400" />}
                      </div>
                      <p className="text-[11px] text-gray-400 mt-1">
                        Hiển thị ảnh QR tĩnh do bạn tự tải lên từ máy hoặc dán đường dẫn ảnh.
                      </p>
                    </button>
                  </div>

                  {/* Nếu chọn Ảnh QR Tùy Chỉnh -> Hiện khung Upload / Dán URL */}
                  {bankConfig.bank_qr_mode === 'custom' && (
                    <div className="pt-2 space-y-2 border-t border-gray-800/80">
                      <label className="block text-gray-300 font-bold">
                        Đường Dẫn Ảnh QR Hoặc Tải Ảnh Từ Máy Tính
                      </label>
                      <div className="flex flex-col sm:flex-row gap-2">
                        <input
                          type="text"
                          value={bankConfig.bank_custom_qr_url}
                          onChange={(e) =>
                            setBankConfig({ ...bankConfig, bank_custom_qr_url: e.target.value })
                          }
                          placeholder="Dán link ảnh QR (https://...) hoặc bấm nút Tải Ảnh QR bên cạnh"
                          className="flex-1 bg-gray-900 border border-gray-700 rounded-xl px-3.5 py-2 text-white font-mono text-[11px] focus:outline-none focus:border-amber-500"
                        />
                        <label className="px-4 py-2 rounded-xl bg-amber-500/20 hover:bg-amber-500/30 border border-amber-500/40 text-amber-300 font-bold cursor-pointer text-center shrink-0 transition">
                          <span>📤 Tải Ảnh QR Lên</span>
                          <input
                            type="file"
                            accept="image/*"
                            onChange={handleQrFileUpload}
                            className="hidden"
                          />
                        </label>
                        {bankConfig.bank_custom_qr_url && (
                          <button
                            type="button"
                            onClick={() => setBankConfig({ ...bankConfig, bank_custom_qr_url: '' })}
                            className="px-3 py-2 rounded-xl bg-rose-500/20 border border-rose-500/30 text-rose-300 hover:bg-rose-500 hover:text-white font-bold transition"
                          >
                            Xóa Ảnh
                          </button>
                        )}
                      </div>
                    </div>
                  )}
                </div>

                {/* 2. Thông tin Ngân hàng & Số tài khoản */}
                <div className="p-4 rounded-xl bg-gray-950/90 border border-gray-800 space-y-3">
                  <label className="block text-amber-400 font-extrabold uppercase tracking-wider text-[11px]">
                    2. Thông Tin Tài Khoản Nhận Tiền & Tỷ Giá Token
                  </label>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                    <div>
                      <label className="block text-gray-300 font-bold mb-1">
                        Chọn Ngân Hàng (Chuẩn Mã VietQR)
                      </label>
                      <select
                        value={bankConfig.bank_code}
                        onChange={(e) => {
                          const code = e.target.value
                          const found = BANK_PRESETS.find((b) => b.code === code)
                          setBankConfig({
                            ...bankConfig,
                            bank_code: code,
                            bank_name: found ? found.name : bankConfig.bank_name,
                          })
                        }}
                        className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-amber-500"
                      >
                        {BANK_PRESETS.map((b) => (
                          <option key={b.code} value={b.code}>
                            [{b.code}] {b.name}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label className="block text-gray-300 font-bold mb-1">
                        Tên Hiển Thị Ngân Hàng / Ví
                      </label>
                      <input
                        type="text"
                        required
                        value={bankConfig.bank_name}
                        onChange={(e) => setBankConfig({ ...bankConfig, bank_name: e.target.value })}
                        placeholder="VD: MBBank (Quân Đội)"
                        className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-amber-500"
                      />
                    </div>

                    <div>
                      <label className="block text-gray-300 font-bold mb-1">Số Tài Khoản Nhận</label>
                      <input
                        type="text"
                        required
                        value={bankConfig.bank_account}
                        onChange={(e) => setBankConfig({ ...bankConfig, bank_account: e.target.value })}
                        placeholder="Nhập số tài khoản từ Cài đặt hệ thống..."
                        className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-amber-400 font-mono font-bold focus:outline-none focus:border-amber-500"
                      />
                    </div>

                    <div>
                      <label className="block text-gray-300 font-bold mb-1">
                        Chủ Tài Khoản (In Hoa Không Dấu)
                      </label>
                      <input
                        type="text"
                        required
                        value={bankConfig.bank_holder}
                        onChange={(e) =>
                          setBankConfig({ ...bankConfig, bank_holder: e.target.value.toUpperCase() })
                        }
                        placeholder="Nhập tên chủ tài khoản in hoa không dấu..."
                        className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white uppercase font-mono focus:outline-none focus:border-amber-500"
                      />
                    </div>
                  </div>
                </div>

                {/* 3. Cấu hình Cú pháp Nội dung chuyển khoản & Ghi chú */}
                <div className="p-4 rounded-xl bg-gray-950/90 border border-gray-800 space-y-3">
                  <label className="block text-amber-400 font-extrabold uppercase tracking-wider text-[11px]">
                    3. Cú Pháp Nội Dung Chuyển Khoản (Bảo Mật & Chuẩn Napas247)
                  </label>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3.5">
                    <div className="sm:col-span-2">
                      <label className="block text-gray-300 font-bold mb-1">
                        Mẫu Nội Dung CK (Dùng <code className="text-amber-400">{'{code}'}</code> cho mã đơn)
                      </label>
                      <input
                        type="text"
                        required
                        value={bankConfig.bank_memo_prefix}
                        onChange={(e) =>
                          setBankConfig({ ...bankConfig, bank_memo_prefix: e.target.value })
                        }
                        placeholder="VD: MEOPHIM {code} hoặc NAP {code}"
                        className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white font-mono focus:outline-none focus:border-amber-500"
                      />
                      <div className="flex flex-wrap items-center gap-1.5 mt-2">
                        <span className="text-[10px] text-gray-400">Chọn mẫu nhanh:</span>
                        {['MEOPHIM {code}', 'NAP {code}', 'VIP {code}'].map((tpl) => (
                          <button
                            key={tpl}
                            type="button"
                            onClick={() => setBankConfig({ ...bankConfig, bank_memo_prefix: tpl })}
                            className="px-2 py-0.5 rounded bg-gray-900 hover:bg-amber-500/20 border border-gray-700 hover:border-amber-500/40 text-[10px] font-mono text-gray-300 hover:text-amber-300 transition"
                          >
                            {tpl}
                          </button>
                        ))}
                      </div>
                    </div>

                    <div>
                      <label className="block text-gray-300 font-bold mb-1">
                        Tỷ Giá (VND / 1 Token)
                      </label>
                      <input
                        type="number"
                        min={100}
                        required
                        value={bankConfig.token_rate_vnd}
                        onChange={(e) =>
                          setBankConfig({ ...bankConfig, token_rate_vnd: e.target.value })
                        }
                        placeholder="1000"
                        className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-emerald-400 font-mono font-bold focus:outline-none focus:border-amber-500"
                      />
                      <span className="text-[10px] text-gray-400 block mt-1">
                        VD: 1000 ₫ = 1 Token
                      </span>
                    </div>
                  </div>

                  <div>
                    <label className="block text-gray-300 font-bold mb-1">
                      Lời Nhắc / Hướng Dẫn Dưới Khung Chuyển Khoản
                    </label>
                    <input
                      type="text"
                      value={bankConfig.bank_note}
                      onChange={(e) => setBankConfig({ ...bankConfig, bank_note: e.target.value })}
                      placeholder="Vui lòng điền chính xác Nội dung chuyển khoản..."
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-gray-200 focus:outline-none focus:border-amber-500"
                    />
                  </div>
                </div>

                {/* 4. Cấu hình Ví Điện Tử Crypto (Trust Wallet / USDT BEP-20 & TRC-20) */}
                <div className="p-4 rounded-xl bg-gray-950/90 border border-amber-500/30 space-y-3">
                  <div className="flex items-center justify-between border-b border-gray-800 pb-2">
                    <label className="text-amber-400 font-extrabold uppercase tracking-wider text-[11px] flex items-center space-x-1.5">
                      <FaCoins />
                      <span>4. Cổng Ví Điện Tử Crypto (Trust Wallet / USDT)</span>
                    </label>
                    <div className="flex items-center space-x-2">
                      <span className="text-[11px] text-gray-400">Trạng thái cổng:</span>
                      <select
                        value={bankConfig.crypto_deposit_enabled}
                        onChange={(e) => setBankConfig({ ...bankConfig, crypto_deposit_enabled: e.target.value })}
                        className={`px-2.5 py-1 rounded-lg text-xs font-bold border ${
                          bankConfig.crypto_deposit_enabled === 'true'
                            ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-400'
                            : 'bg-rose-500/15 border-rose-500/40 text-rose-400'
                        }`}
                      >
                        <option value="true">🟢 Đang Bật</option>
                        <option value="false">🔴 Tạm Tắt</option>
                      </select>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                    <div>
                      <label className="block text-gray-300 font-bold mb-1">Mạng Lưới Chuyển Tiền (Network)</label>
                      <select
                        value={bankConfig.crypto_network}
                        onChange={(e) => setBankConfig({ ...bankConfig, crypto_network: e.target.value })}
                        className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white font-bold"
                      >
                        <option value="USDT (BEP-20)">USDT (BEP-20 / BNB Smart Chain - Phí Rẻ Nhất)</option>
                        <option value="USDT (TRC-20)">USDT (TRC-20 / Tron)</option>
                        <option value="USDT (ERC-20)">USDT (ERC-20 / Ethereum)</option>
                      </select>
                    </div>

                    <div>
                      <label className="block text-gray-300 font-bold mb-1">Tỷ Giá Quy Đổi (1 USDT = ? Token)</label>
                      <input
                        type="number"
                        value={bankConfig.crypto_rate_usdt}
                        onChange={(e) => setBankConfig({ ...bankConfig, crypto_rate_usdt: e.target.value })}
                        placeholder="25"
                        className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-emerald-400 font-mono font-bold"
                      />
                      <span className="text-[10px] text-gray-500 mt-1 block">VD: 1 USDT = 25 Token (tương đương 25.000 ₫).</span>
                    </div>
                  </div>

                  <div>
                    <label className="block text-gray-300 font-bold mb-1">Địa Chỉ Ví Nhận Tiền (USDT Wallet Address)</label>
                    <input
                      type="text"
                      value={bankConfig.crypto_wallet_address}
                      onChange={(e) => setBankConfig({ ...bankConfig, crypto_wallet_address: e.target.value })}
                      placeholder="Nhập địa chỉ ví USDT từ Cài đặt hệ thống..."
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-amber-300 font-mono text-xs focus:border-amber-500"
                    />
                  </div>

                  <div>
                    <label className="block text-gray-300 font-bold mb-1">Ảnh Mã QR Ví Trust Wallet</label>
                    <div className="flex items-center space-x-2">
                      <input
                        type="text"
                        value={bankConfig.crypto_qr_image || ''}
                        onChange={(e) => setBankConfig({ ...bankConfig, crypto_qr_image: e.target.value })}
                        placeholder="URL ảnh QR hoặc bấm nút Tải Lên"
                        className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white text-xs font-mono"
                      />
                      <input
                        type="file"
                        ref={cryptoQrInputRef}
                        accept="image/*"
                        className="hidden"
                        onChange={async (e) => {
                          const file = e.target.files?.[0]
                          if (!file) return
                          setUploadingCryptoQr(true)
                          try {
                            const fd = new FormData()
                            fd.append('file', file)
                            const upRes = await api.post('/api/admin-suite/media/upload-image/', fd, {
                              headers: { 'Content-Type': 'multipart/form-data' },
                            })
                            if (upRes.data?.url) {
                              setBankConfig((prev) => ({ ...prev, crypto_qr_image: upRes.data.url }))
                            }
                          } catch (err: any) {
                            alert('Lỗi tải ảnh: ' + (err.detail || err.message))
                          } finally {
                            setUploadingCryptoQr(false)
                            e.target.value = ''
                          }
                        }}
                      />
                      <button
                        type="button"
                        disabled={uploadingCryptoQr}
                        onClick={() => cryptoQrInputRef.current?.click()}
                        className="px-3.5 py-2 rounded-xl bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 text-xs font-bold whitespace-nowrap shrink-0 transition"
                      >
                        {uploadingCryptoQr ? 'Đang tải...' : 'Tải Ảnh QR'}
                      </button>
                    </div>
                  </div>

                  <div>
                    <label className="block text-gray-300 font-bold mb-1">Hướng Dẫn Khách Nạp Ví Crypto</label>
                    <textarea
                      rows={2}
                      value={bankConfig.crypto_instructions}
                      onChange={(e) => setBankConfig({ ...bankConfig, crypto_instructions: e.target.value })}
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl p-3 text-white text-xs"
                    />
                  </div>
                </div>

                <div className="flex justify-end pt-1">
                  <button
                    type="submit"
                    disabled={savingBank}
                    className="px-6 py-3 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:from-amber-400 hover:to-amber-500 text-black font-extrabold text-xs shadow-lg shadow-amber-500/20 transition"
                  >
                    {savingBank ? 'Đang Lưu Cấu Hình...' : '💾 Lưu Cấu Hình Ngân Hàng, Ví Crypto & QR'}
                  </button>
                </div>
              </div>

              {/* CỘT PHẢI (5/12): KHUNG XEM TRƯỚC TRỰC QUAN (LIVE PREVIEW) */}
              <div className="lg:col-span-5 flex flex-col justify-between p-5 rounded-2xl bg-[#080A12] border-2 border-amber-500/30 space-y-4">
                <div className="flex items-center justify-between border-b border-gray-800 pb-3">
                  <span className="text-xs font-extrabold uppercase tracking-wider text-amber-400 flex items-center space-x-1.5">
                    <FaEye />
                    <span>Xem Trước Giao Diện Khách Hàng</span>
                  </span>
                  <span className="px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/15 text-amber-300 border border-amber-500/30">
                    {bankConfig.bank_qr_mode === 'custom' ? 'Chế độ: QR Tùy Chỉnh' : `VietQR: ${bankConfig.bank_code}`}
                  </span>
                </div>

                {bankConfig.deposit_enabled === 'false' ? (
                  <div className="my-auto py-12 text-center space-y-2">
                    <FaBan className="text-3xl text-rose-400 mx-auto" />
                    <p className="text-sm font-bold text-rose-300">Cổng Nạp Đang Tạm Đóng</p>
                    <p className="text-xs text-gray-400 max-w-xs mx-auto">
                      Số tài khoản và mã QR hiện đang được ẩn hoàn toàn khỏi trang người dùng.
                    </p>
                  </div>
                ) : (
                  (() => {
                    const previewMemo = buildPreviewMemo(bankConfig.bank_memo_prefix, 'TP888999')
                    const cleanAccount = bankConfig.bank_account.trim()
                    const cleanHolder = bankConfig.bank_holder.trim()
                    const safeCustomQr =
                      bankConfig.bank_qr_mode === 'custom' && bankConfig.bank_custom_qr_url
                        ? bankConfig.bank_custom_qr_url.startsWith('data:image/')
                          ? bankConfig.bank_custom_qr_url
                          : sanitizeHttpUrl(bankConfig.bank_custom_qr_url, true)
                        : ''
                    const previewQrUrl =
                      safeCustomQr ||
                      (cleanAccount
                        ? `https://img.vietqr.io/image/${encodeURIComponent(
                            bankConfig.bank_code || 'MB'
                          )}-${encodeURIComponent(
                            cleanAccount
                          )}-compact2.png?amount=100000&addInfo=${encodeURIComponent(
                            previewMemo
                          )}&accountName=${encodeURIComponent(cleanHolder)}`
                        : '')

                    return (
                      <div className="space-y-4">
                        <div className="flex flex-col items-center justify-center p-3 rounded-xl bg-white text-gray-950 shadow-xl mx-auto max-w-[210px] min-h-[200px]">
                          {previewQrUrl ? (
                            <>
                              <img
                                src={previewQrUrl}
                                alt="QR Preview"
                                className="w-44 h-44 object-contain"
                              />
                              <span className="text-[10px] font-bold text-gray-600 mt-1.5 text-center">
                                Quét mã thanh toán tự động
                              </span>
                            </>
                          ) : (
                            <span className="text-[11px] font-semibold text-gray-500 text-center px-3">
                              Nhập số tài khoản ngân hàng để hiển thị mã VietQR xem trước
                            </span>
                          )}
                        </div>

                        <div className="space-y-2 p-3.5 rounded-xl bg-gray-950 border border-gray-800 font-mono text-xs">
                          <div className="flex justify-between items-center py-1 border-b border-gray-900">
                            <span className="text-gray-400">Ngân hàng:</span>
                            <span className="font-bold text-gray-100">{bankConfig.bank_name}</span>
                          </div>
                          <div className="flex justify-between items-center py-1 border-b border-gray-900">
                            <span className="text-gray-400">Số tài khoản:</span>
                            <span className="font-bold text-amber-400">
                              {cleanAccount || 'Chưa cấu hình'}
                            </span>
                          </div>
                          <div className="flex justify-between items-center py-1 border-b border-gray-900">
                            <span className="text-gray-400">Chủ tài khoản:</span>
                            <span className="font-bold text-gray-100 uppercase">
                              {cleanHolder || 'Chưa cấu hình'}
                            </span>
                          </div>
                          <div className="flex justify-between items-center py-1 border-b border-gray-900">
                            <span className="text-gray-400">Số tiền mẫu:</span>
                            <span className="font-black text-amber-300">100.000 ₫</span>
                          </div>
                          <div className="flex justify-between items-center pt-1">
                            <span className="text-gray-400">Nội dung CK:</span>
                            <span className="font-bold text-emerald-400 bg-emerald-500/10 px-2.5 py-0.5 rounded border border-emerald-500/30">
                              {previewMemo}
                            </span>
                          </div>
                        </div>

                        <p className="text-[11px] text-gray-400 leading-relaxed">
                          ⚠️ <strong>Lưu ý:</strong> {bankConfig.bank_note}
                        </p>
                      </div>
                    )
                  })()
                )}
              </div>
            </form>
          </div>

          {/* BẢNG QUẢN LÝ DUYỆT ĐƠN NẠP TOKEN */}
          <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center space-x-3">
                <span className="p-2.5 rounded-xl bg-amber-500/20 text-amber-400 border border-amber-500/40 text-lg">
                  <FaCoins />
                </span>
                <div>
                  <h3 className="text-base font-bold text-gray-100">
                    Danh Sách Yêu Cầu Nạp Token ({tokenOrders.length} Lệnh Gần Nhất)
                  </h3>
                  <p className="text-xs text-gray-400 mt-0.5">
                    Kiểm tra sao kê tài khoản ngân hàng và bấm "Duyệt Nạp" để cộng Token tự động cho người dùng.
                  </p>
                </div>
              </div>

              <button
                type="button"
                onClick={fetchTokenData}
                className="px-3 py-1.5 rounded-xl bg-gray-900 border border-gray-800 text-gray-300 hover:text-white flex items-center space-x-1.5 text-xs font-semibold"
              >
                <FaSyncAlt className="text-xs text-amber-400" />
                <span>Làm Mới</span>
              </button>
            </div>

            <div className="overflow-x-auto rounded-xl border border-gray-800 bg-gray-950">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-gray-800 text-gray-400 uppercase text-[10px] tracking-wider bg-gray-900/60">
                    <th className="p-3">Thời Gian</th>
                    <th className="p-3">Người Dùng</th>
                    <th className="p-3">Mã Nạp & Phương Thức</th>
                    <th className="p-3">Số Tiền</th>
                    <th className="p-3">Token</th>
                    <th className="p-3">TXID / Blockchain</th>
                    <th className="p-3">Trạng Thái</th>
                    <th className="p-3 text-right">Hành Động</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-800/60 font-mono">
                  {tokenOrders.length === 0 ? (
                    <tr>
                      <td colSpan={8} className="p-8 text-center text-gray-500 font-sans">
                        Chưa có yêu cầu nạp token nào.
                      </td>
                    </tr>
                  ) : (
                    tokenOrders.map((ord: any) => {
                      const isCrypto = ord.payment_method === 'crypto' || Boolean(ord.txid)
                      const cleanTxid = (ord.txid || '').trim()
                      const netUpper = (ord.crypto_network || '').toUpperCase()
                      const isTron =
                        netUpper.includes('TRC') ||
                        (!cleanTxid.startsWith('0x') && cleanTxid.length === 64)
                      const isErc20 = netUpper.includes('ERC') || netUpper.includes('ETH')
                      const encodedTxid = encodeURIComponent(cleanTxid)
                      const explorerUrl = cleanTxid
                        ? isTron
                          ? `https://tronscan.org/#/transaction/${encodedTxid}`
                          : isErc20
                          ? `https://etherscan.io/tx/${encodedTxid}`
                          : `https://bscscan.com/tx/${encodedTxid}`
                        : null
                      const explorerName = isTron ? 'TronScan' : isErc20 ? 'Etherscan' : 'BscScan'

                      return (
                        <tr key={ord._id} className="hover:bg-gray-900/40 transition">
                          <td className="p-3 text-gray-400 text-[11px]">{ord.createdAt}</td>
                          <td className="p-3 font-bold text-gray-200">
                            {ord.username}
                            <span className="block text-[10px] text-gray-500 font-sans">{ord.email}</span>
                          </td>
                          <td className="p-3">
                            <span className="px-2 py-0.5 rounded bg-amber-500/10 text-amber-300 border border-amber-500/20 font-bold block w-fit">
                              {ord.code}
                            </span>
                            <span className={`inline-block mt-1 text-[9px] font-sans px-1.5 py-0.2 rounded font-bold ${
                              isCrypto ? 'bg-cyan-500/15 text-cyan-300 border border-cyan-500/30' : 'bg-gray-800 text-gray-400'
                            }`}>
                              {isCrypto ? `💎 ${ord.crypto_network || 'Trust Wallet'}` : '🏦 VietQR'}
                            </span>
                          </td>
                          <td className="p-3 text-amber-300 font-bold">
                            {ord.amount_crypto ? (
                              <div>
                                <span className="text-cyan-300 font-black">{ord.amount_crypto} USDT</span>
                                <span className="block text-[10px] text-gray-500">~{ord.amount_vnd?.toLocaleString('vi-VN')} ₫</span>
                              </div>
                            ) : (
                              `${ord.amount_vnd?.toLocaleString('vi-VN')} ₫`
                            )}
                          </td>
                          <td className="p-3 font-black text-emerald-400">
                            +{ord.tokens}
                          </td>
                          <td className="p-3 font-sans">
                            {ord.txid ? (
                              <div className="space-y-1.5">
                                <div className="flex items-center space-x-1.5">
                                  <span className="font-mono text-[10px] text-cyan-300 truncate max-w-[110px]" title={ord.txid}>
                                    {ord.txid.slice(0, 8)}...{ord.txid.slice(-6)}
                                  </span>
                                  <button
                                    type="button"
                                    onClick={() => handleCopyTxid(ord.txid)}
                                    className="p-1 rounded bg-gray-800 hover:bg-cyan-500 hover:text-black text-gray-300 text-[10px] transition shrink-0"
                                    title="Sao chép TXID (1-chạm)"
                                  >
                                    {copiedTxid === ord.txid ? (
                                      <FaCheck className="text-emerald-400 text-[10px]" />
                                    ) : (
                                      <FaCopy className="text-[10px]" />
                                    )}
                                  </button>
                                </div>
                                {explorerUrl && (
                                  <a
                                    href={explorerUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="inline-flex items-center space-x-1 px-2 py-0.5 rounded bg-cyan-500/15 hover:bg-cyan-500/30 text-cyan-300 border border-cyan-500/30 text-[10px] font-bold transition whitespace-nowrap"
                                    title={`Kiểm tra giao dịch trên ${explorerName}`}
                                  >
                                    <span>🔍 {explorerName}</span>
                                    <FaExternalLinkAlt className="text-[8px]" />
                                  </a>
                                )}
                              </div>
                            ) : (
                              <span className="text-[10px] text-gray-500 font-mono">VietQR Bank</span>
                            )}
                          </td>
                          <td className="p-3 font-sans">
                            {ord.status === 'completed' && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30">
                                Đã cộng Token
                              </span>
                            )}
                            {ord.status === 'pending' && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/15 text-amber-300 border border-amber-500/30 animate-pulse">
                                ⏳ Chờ duyệt
                              </span>
                            )}
                            {ord.status === 'rejected' && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-500/15 text-rose-400 border border-rose-500/30">
                                Từ chối
                              </span>
                            )}
                          </td>
                        <td className="p-3 text-right space-x-2 font-sans">
                          {ord.status === 'pending' ? (
                            <>
                              <button
                                type="button"
                                onClick={() => handleApproveOrder(ord._id)}
                                className="px-3 py-1 rounded-lg bg-emerald-500 hover:bg-emerald-400 text-black font-extrabold text-[11px] shadow-sm transition"
                              >
                                Duyệt Nạp
                              </button>
                              <button
                                type="button"
                                onClick={() => handleRejectOrder(ord._id)}
                                className="px-2.5 py-1 rounded-lg bg-rose-500/20 hover:bg-rose-500 text-rose-300 hover:text-white font-bold text-[11px] border border-rose-500/30 transition"
                              >
                                Từ Chối
                              </button>
                            </>
                          ) : (
                            <span className="text-[11px] text-gray-500">Đã xử lý</span>
                          )}
                        </td>
                      </tr>
                    )
                  })
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* CÁC GÓI VIP ĐANG ÁP DỤNG */}
          <div className="royal-glass p-6 rounded-2xl border border-amber-500/20 space-y-6">
            <div className="flex items-center space-x-3">
              <span className="p-2.5 rounded-xl bg-amber-500/20 text-amber-400 border border-amber-500/40 text-lg">
                <FaCrown />
              </span>
              <div>
                <h3 className="text-base font-bold text-gray-100">
                  Quản Lý Gói Hội Viên VIP (VIP Membership Packages)
                </h3>
                <p className="text-xs text-gray-400 mt-0.5">
                  Đặc quyền: Tắt 100% mọi loại quảng cáo, mở khóa chất lượng 4K UHD, luồng phát CDN 60fps siêu tốc.
                </p>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
              <div className="p-5 rounded-2xl bg-gray-950/80 border border-gray-800 space-y-3">
                <span className="text-xs font-bold text-amber-400 uppercase tracking-wider">
                  Gói 1 Tháng (VIP Basic)
                </span>
                <div className="text-3xl font-black text-gray-100 font-mono">50 Token <span className="text-xs font-normal text-gray-400">(50.000 ₫)</span></div>
                <ul className="text-xs text-gray-400 space-y-1.5 list-disc list-inside">
                  <li>Tắt 100% mọi banner & video 5s</li>
                  <li>Xem phim Full HD mượt mà, không giật lag</li>
                  <li>Mở khóa xem trước tập mới</li>
                </ul>
              </div>

              <div className="p-5 rounded-2xl bg-gradient-to-b from-amber-500/10 to-amber-600/5 border-2 border-amber-500/40 space-y-3 relative overflow-hidden shadow-xl">
                <span className="text-[10px] absolute right-3 top-3 px-2.5 py-0.5 rounded-full bg-amber-500 text-black font-black uppercase">
                  Phổ Biến Nhất
                </span>
                <span className="text-xs font-bold text-amber-300 uppercase tracking-wider">
                  Gói 3 Tháng (VIP Pro)
                </span>
                <div className="text-3xl font-black text-amber-300 font-mono">120 Token <span className="text-xs font-normal text-gray-300">(120.000 ₫)</span></div>
                <ul className="text-xs text-gray-300 space-y-1.5 list-disc list-inside">
                  <li>Tiết kiệm 20% so với từng tháng</li>
                  <li>Không quảng cáo trọn đời gói</li>
                  <li>Ưu tiên băng thông CDN 60fps</li>
                </ul>
              </div>

              <div className="p-5 rounded-2xl bg-gray-950/80 border border-gray-800 space-y-3">
                <span className="text-xs font-bold text-amber-400 uppercase tracking-wider">
                  Gói 1 Năm (VIP Diamond)
                </span>
                <div className="text-3xl font-black text-gray-100 font-mono">450 Token <span className="text-xs font-normal text-gray-400">(450.000 ₫)</span></div>
                <ul className="text-xs text-gray-400 space-y-1.5 list-disc list-inside">
                  <li>Mở khóa độ phân giải 4K Ultra HD</li>
                  <li>Hỗ trợ 4 thiết bị cùng lúc</li>
                  <li>Huy hiệu VIP cạnh tên bình luận</li>
                </ul>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
export default MonetizationModule
