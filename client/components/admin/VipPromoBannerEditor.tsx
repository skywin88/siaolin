import React, { useState, useEffect, useCallback, useRef } from 'react'
import api, { extractApiError } from 'utils/api'
import { baseUrl, heroImageUrl, FALLBACK_POSTER } from 'utils'
import {
  FaCrown,
  FaFilm,
  FaPlus,
  FaTrash,
  FaCheck,
  FaCheckCircle,
  FaTimes,
  FaSave,
  FaSearch,
  FaPlay,
  FaEye,
  FaSpinner,
} from 'react-icons/fa'

export interface VipPromoBannerConfig {
  is_active: boolean
  badge_text: string
  title: string
  perks: string[]
  primary_cta_text: string
  primary_cta_url: string
  secondary_cta_text: string
  secondary_cta_url: string
  image_url: string
}

const DEFAULT_BANNER_CONFIG: VipPromoBannerConfig = {
  is_active: true,
  badge_text: 'MeoPhim VIP Max',
  title: 'Trải nghiệm điện ảnh đỉnh cao không giới hạn cùng MeoPhim VIP',
  perks: [
    'Chất lượng 4K HDR sắc nét',
    'Không quảng cáo làm phiền',
    'Xem đồng thời 5 thiết bị',
  ],
  primary_cta_text: 'Nâng cấp VIP ngay',
  primary_cta_url: '/profile?tab=vip',
  secondary_cta_text: 'Xem quyền lợi VIP',
  secondary_cta_url: '/profile?tab=vip',
  image_url: '',
}

const normalizeVipCtaUrl = (raw?: string | null, fallback = '/profile?tab=vip'): string => {
  const trimmed = (raw || '').trim()
  if (!trimmed || trimmed === '/upgrade' || trimmed === '/vip-benefits') {
    return fallback
  }
  return trimmed
}

export const VipPromoBannerEditor: React.FC = () => {
  const [config, setConfig] = useState<VipPromoBannerConfig>(DEFAULT_BANNER_CONFIG)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [toast, setToast] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)

  // Movie Picker Modal
  const [isMoviePickerOpen, setIsMoviePickerOpen] = useState(false)
  const [movieSearchQuery, setMovieSearchQuery] = useState('')
  const [movieSearchResults, setMovieSearchResults] = useState<any[]>([])
  const [searchingMovies, setSearchingMovies] = useState(false)
  const searchDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  // Fetch current banner data from admin endpoint (preserves disabled banners!)
  useEffect(() => {
    let isMounted = true
    const fetchBanner = async () => {
      setLoading(true)
      try {
        const res = await api.get('/api/admin-suite/banners/')
        let d: any = null
        if (Array.isArray(res?.data)) {
          d = res.data.find((item: any) => item?.placement_key === 'home_vip_promo') || null
        } else if (Array.isArray(res?.data?.results)) {
          d = res.data.results.find((item: any) => item?.placement_key === 'home_vip_promo') || null
        } else if (res?.data?.placement_key === 'home_vip_promo') {
          d = res.data
        }

        if (!d) {
          const detailRes = await api.get('/api/admin-suite/banners/home_vip_promo/').catch(() => null)
          if (detailRes?.data) {
            d = detailRes.data
          }
        }

        if (isMounted && d) {
          let parsedPerks = DEFAULT_BANNER_CONFIG.perks
          if (Array.isArray(d.perks)) {
            parsedPerks = d.perks.map((p: any) => String(p).trim()).filter(Boolean)
          } else if (typeof d.perks === 'string') {
            parsedPerks = d.perks.split('\n').map((p: string) => p.trim()).filter(Boolean)
          }

          setConfig({
            is_active: d.is_active !== undefined ? Boolean(d.is_active) : true,
            badge_text: d.badge_text || DEFAULT_BANNER_CONFIG.badge_text,
            title: d.title || DEFAULT_BANNER_CONFIG.title,
            perks: parsedPerks.length > 0 ? parsedPerks : DEFAULT_BANNER_CONFIG.perks,
            primary_cta_text: d.primary_cta_text || DEFAULT_BANNER_CONFIG.primary_cta_text,
            primary_cta_url: normalizeVipCtaUrl(d.primary_cta_url, '/profile?tab=vip'),
            secondary_cta_text: d.secondary_cta_text ?? DEFAULT_BANNER_CONFIG.secondary_cta_text,
            secondary_cta_url:
              d.secondary_cta_url !== undefined
                ? normalizeVipCtaUrl(d.secondary_cta_url, '/profile?tab=vip')
                : DEFAULT_BANNER_CONFIG.secondary_cta_url,
            image_url: d.image_url || '',
          })
        }
      } catch {
        // Fallback to default if not yet created in DB
      } finally {
        if (isMounted) setLoading(false)
      }
    }

    fetchBanner()
    return () => {
      isMounted = false
    }
  }, [])

  // Auto-dismiss toast after 4s
  useEffect(() => {
    if (!toast) return
    const timer = setTimeout(() => setToast(null), 4000)
    return () => clearTimeout(timer)
  }, [toast])

  // Movie search debounced
  const performMovieSearch = useCallback(async (query: string) => {
    const q = query.trim()
    if (!q) {
      setMovieSearchResults([])
      return
    }
    setSearchingMovies(true)
    try {
      const res = await api.get(`/api/admin-suite/hero-banners/eligible-movies/?q=${encodeURIComponent(q)}&only_sharp=0`)
      if (Array.isArray(res?.data)) {
        setMovieSearchResults(res.data)
      } else {
        // Fallback search
        const fallbackRes = await api.get(`/api/admin-suite/movies/?q=${encodeURIComponent(q)}&page_size=10`)
        if (Array.isArray(fallbackRes?.data?.results)) {
          setMovieSearchResults(fallbackRes.data.results)
        } else if (Array.isArray(fallbackRes?.data)) {
          setMovieSearchResults(fallbackRes.data)
        }
      }
    } catch {
      setMovieSearchResults([])
    } finally {
      setSearchingMovies(false)
    }
  }, [])

  useEffect(() => {
    if (!isMoviePickerOpen) return
    if (searchDebounceRef.current) clearTimeout(searchDebounceRef.current)
    searchDebounceRef.current = setTimeout(() => {
      performMovieSearch(movieSearchQuery)
    }, 300)
    return () => {
      if (searchDebounceRef.current) clearTimeout(searchDebounceRef.current)
    }
  }, [movieSearchQuery, isMoviePickerOpen, performMovieSearch])

  // Select movie handler
  const handleSelectMovie = (movie: any) => {
    const backdrop = movie.backdrop_url || movie.custom_backdrop || movie.poster_url || movie.image || ''
    const slug = movie.slug || movie._id || movie.id || ''
    setConfig((prev) => ({
      ...prev,
      title: `Thưởng thức "${movie.name}" chuẩn 4K không quảng cáo`,
      image_url: backdrop,
      secondary_cta_text: 'Xem ngay',
      secondary_cta_url: `/movie/${slug}`,
    }))
    setIsMoviePickerOpen(false)
    setToast({
      type: 'ok',
      text: `Đã nạp thông tin từ phim "${movie.name}" vào VIP Promo Banner`,
    })
  }

  // Perks bullet list handlers
  const handlePerkChange = (index: number, value: string) => {
    setConfig((prev) => {
      const next = [...prev.perks]
      next[index] = value
      return { ...prev, perks: next }
    })
  }

  const handleAddPerk = () => {
    setConfig((prev) => ({
      ...prev,
      perks: [...prev.perks, 'Đặc quyền VIP mới'],
    }))
  }

  const handleRemovePerk = (index: number) => {
    setConfig((prev) => ({
      ...prev,
      perks: prev.perks.filter((_, i) => i !== index),
    }))
  }

  // Save changes handler
  const handleSave = async () => {
    setSaving(true)
    setToast(null)
    try {
      const payload = {
        is_active: config.is_active,
        badge_text: config.badge_text.trim(),
        title: config.title.trim(),
        perks: config.perks.map((p) => p.trim()).filter(Boolean),
        primary_cta_text: config.primary_cta_text.trim(),
        primary_cta_url: config.primary_cta_url.trim(),
        secondary_cta_text: config.secondary_cta_text.trim(),
        secondary_cta_url: config.secondary_cta_url.trim(),
        image_url: config.image_url.trim(),
      }

      await api.put('/api/admin-suite/banners/home_vip_promo/', payload)
      setToast({
        type: 'ok',
        text: 'Đã lưu cấu hình Banner Khuyến Mãi VIP thành công!',
      })
    } catch (err: any) {
      const errMsg = extractApiError(err) || 'Lỗi kết nối máy chủ khi lưu cấu hình VIP Promo Banner.'
      setToast({
        type: 'err',
        text: errMsg,
      })
    } finally {
      setSaving(false)
    }
  }

  const previewImage = config.image_url ? heroImageUrl(config.image_url) : FALLBACK_POSTER

  return (
    <div className="space-y-6">
      {/* Toast Alert */}
      {toast && (
        <div
          className={`p-4 rounded-2xl text-xs flex items-center space-x-3 transition-all ${
            toast.type === 'ok'
              ? 'bg-emerald-500/15 border border-emerald-500/40 text-emerald-300'
              : 'bg-rose-500/15 border border-rose-500/40 text-rose-300'
          }`}
        >
          {toast.type === 'ok' ? (
            <FaCheckCircle className="text-base shrink-0 text-emerald-400" />
          ) : (
            <FaTimes className="text-base shrink-0 text-rose-400" />
          )}
          <span className="font-semibold">{toast.text}</span>
        </div>
      )}

      {/* Header Bar */}
      <div className="p-6 rounded-3xl bg-[var(--bg-surface)] border border-amber-500/25 shadow-2xl flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center space-x-3.5">
          <div className="w-12 h-12 rounded-2xl bg-gradient-to-tr from-amber-500 to-yellow-300 text-gray-950 flex items-center justify-center font-black shadow-lg shadow-amber-500/20">
            <FaCrown className="text-xl" />
          </div>
          <div>
            <h2 className="text-lg font-black text-white flex items-center gap-2">
              <span>VIP Promo Banner (Mid-Page Spotlight)</span>
              <span className="text-[10px] px-2 py-0.5 rounded-full font-bold bg-amber-500/20 text-amber-400 border border-amber-500/30">
                CLIENT WYSIWYG
              </span>
            </h2>
            <p className="text-xs text-gray-400 mt-0.5">
              Tùy biến banner quảng bá gói VIP giữa trang chủ, kết nối kho phim và xem trước trực tiếp.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          {/* Quick Movie Picker Button */}
          <button
            type="button"
            onClick={() => setIsMoviePickerOpen(true)}
            className="px-4 py-2.5 rounded-xl bg-white/[0.08] hover:bg-white/15 text-white text-xs font-bold border border-white/10 flex items-center gap-2 transition active:scale-95 cursor-pointer"
          >
            <FaFilm className="text-amber-400" />
            <span>Chọn nhanh từ kho phim</span>
          </button>

          {/* Save Button */}
          <button
            type="button"
            onClick={handleSave}
            disabled={saving || loading}
            className="px-5 py-2.5 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 text-xs font-black flex items-center gap-2 shadow-lg shadow-amber-500/25 transition active:scale-95 disabled:opacity-50 cursor-pointer"
          >
            {saving ? <FaSpinner className="animate-spin text-sm" /> : <FaSave className="text-sm" />}
            <span>{saving ? 'Đang lưu...' : 'Lưu cài đặt'}</span>
          </button>
        </div>
      </div>

      {/* Main Split Grid: Editor (Left) & WYSIWYG Live Preview (Right) */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6 items-start">
        {/* Left Column: Form Controls (7 cols) */}
        <div className="xl:col-span-7 bg-[var(--bg-surface)] border border-gray-800 rounded-3xl p-6 space-y-6">
          {/* 1. Active Switch */}
          <div className="flex items-center justify-between pb-4 border-b border-gray-800">
            <div>
              <label className="text-sm font-bold text-white block">Trạng thái hiển thị</label>
              <p className="text-xs text-gray-400 mt-0.5">
                Bật để hiển thị banner VIP này trên trang chủ MeoPhim.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setConfig((prev) => ({ ...prev, is_active: !prev.is_active }))}
              className={`relative inline-flex h-7 w-13 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                config.is_active ? 'bg-amber-500' : 'bg-gray-700'
              }`}
            >
              <span
                className={`pointer-events-none inline-block h-6 w-6 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                  config.is_active ? 'translate-x-6' : 'translate-x-0'
                }`}
              />
            </button>
          </div>

          {/* 2. Badge & Title */}
          <div className="space-y-4">
            <div>
              <label className="text-xs font-bold text-gray-300 block mb-1.5 uppercase tracking-wide">
                VIP Badge Text
              </label>
              <input
                type="text"
                value={config.badge_text}
                onChange={(e) => setConfig((prev) => ({ ...prev, badge_text: e.target.value }))}
                placeholder="VD: MeoPhim VIP Max"
                className="w-full bg-[#10121a] border border-gray-800 rounded-xl px-3.5 py-2.5 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-amber-500 transition"
              />
            </div>

            <div>
              <label className="text-xs font-bold text-gray-300 block mb-1.5 uppercase tracking-wide">
                Tiêu đề chính (Headline)
              </label>
              <textarea
                rows={2}
                value={config.title}
                onChange={(e) => setConfig((prev) => ({ ...prev, title: e.target.value }))}
                placeholder="VD: Trải nghiệm điện ảnh đỉnh cao không giới hạn cùng MeoPhim VIP"
                className="w-full bg-[#10121a] border border-gray-800 rounded-xl px-3.5 py-2.5 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-amber-500 transition resize-none"
              />
            </div>
          </div>

          {/* 3. Perks List */}
          <div>
            <div className="flex items-center justify-between mb-2">
              <label className="text-xs font-bold text-gray-300 uppercase tracking-wide">
                Danh sách đặc quyền (Bullet items)
              </label>
              <button
                type="button"
                onClick={handleAddPerk}
                className="px-2.5 py-1 rounded-lg bg-amber-500/15 hover:bg-amber-500/25 text-amber-400 text-[11px] font-bold flex items-center gap-1 transition"
              >
                <FaPlus className="text-[10px]" />
                <span>Thêm mục</span>
              </button>
            </div>

            <div className="space-y-2">
              {config.perks.map((perk, index) => (
                <div key={index} className="flex items-center gap-2">
                  <span className="w-2 h-2 rounded-full bg-amber-400 shrink-0" />
                  <input
                    type="text"
                    value={perk}
                    onChange={(e) => handlePerkChange(index, e.target.value)}
                    placeholder={`Đặc quyền #${index + 1}`}
                    className="flex-1 bg-[#10121a] border border-gray-800 rounded-xl px-3 py-2 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-amber-500 transition"
                  />
                  <button
                    type="button"
                    onClick={() => handleRemovePerk(index)}
                    title="Xóa đặc quyền này"
                    className="w-8 h-8 rounded-lg hover:bg-rose-500/20 text-gray-400 hover:text-rose-400 flex items-center justify-center transition shrink-0"
                  >
                    <FaTrash className="text-xs" />
                  </button>
                </div>
              ))}
            </div>
          </div>

          {/* 4. CTA Buttons Configuration */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-2 border-t border-gray-800">
            <div>
              <label className="text-xs font-bold text-gray-300 block mb-1.5 uppercase tracking-wide">
                Nút chính (Primary CTA Text)
              </label>
              <input
                type="text"
                value={config.primary_cta_text}
                onChange={(e) => setConfig((prev) => ({ ...prev, primary_cta_text: e.target.value }))}
                placeholder="VD: Nâng cấp VIP ngay"
                className="w-full bg-[#10121a] border border-gray-800 rounded-xl px-3 py-2 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-amber-500 transition mb-2"
              />
              <label className="text-[11px] text-gray-400 block mb-1">Đường dẫn Nút chính</label>
              <input
                type="text"
                value={config.primary_cta_url}
                onChange={(e) => setConfig((prev) => ({ ...prev, primary_cta_url: e.target.value }))}
                placeholder="VD: /profile?tab=vip"
                className="w-full bg-[#10121a] border border-gray-800 rounded-xl px-3 py-2 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-amber-500 transition"
              />
            </div>

            <div>
              <label className="text-xs font-bold text-gray-300 block mb-1.5 uppercase tracking-wide">
                Nút phụ (Secondary CTA Text)
              </label>
              <input
                type="text"
                value={config.secondary_cta_text}
                onChange={(e) => setConfig((prev) => ({ ...prev, secondary_cta_text: e.target.value }))}
                placeholder="VD: Khám phá ngay"
                className="w-full bg-[#10121a] border border-gray-800 rounded-xl px-3 py-2 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-amber-500 transition mb-2"
              />
              <label className="text-[11px] text-gray-400 block mb-1">Đường dẫn Nút phụ</label>
              <input
                type="text"
                value={config.secondary_cta_url}
                onChange={(e) => setConfig((prev) => ({ ...prev, secondary_cta_url: e.target.value }))}
                placeholder="VD: /profile?tab=vip"
                className="w-full bg-[#10121a] border border-gray-800 rounded-xl px-3 py-2 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-amber-500 transition"
              />
            </div>
          </div>

          {/* 5. Image URL */}
          <div className="pt-2 border-t border-gray-800">
            <label className="text-xs font-bold text-gray-300 block mb-1.5 uppercase tracking-wide">
              Hình ảnh nền Banner (Backdrop Image URL)
            </label>
            <div className="flex gap-2">
              <input
                type="text"
                value={config.image_url}
                onChange={(e) => setConfig((prev) => ({ ...prev, image_url: e.target.value }))}
                placeholder="https://... hoặc /images/... (để trống sẽ dùng ảnh mặc định)"
                className="flex-1 bg-[#10121a] border border-gray-800 rounded-xl px-3.5 py-2.5 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-amber-500 transition"
              />
              <button
                type="button"
                onClick={() => setIsMoviePickerOpen(true)}
                className="px-3.5 py-2.5 rounded-xl bg-white/[0.08] hover:bg-white/15 text-xs font-bold text-white border border-white/10 shrink-0 transition"
              >
                Chọn từ kho
              </button>
            </div>
          </div>
        </div>

        {/* Right Column: WYSIWYG Live Preview (5 cols) */}
        <div className="xl:col-span-5 space-y-3 sticky top-24">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-gray-300 uppercase tracking-wider flex items-center gap-1.5">
              <FaEye className="text-amber-400" />
              <span>Xem trước trực tiếp (Live WYSIWYG)</span>
            </span>
            <span
              className={`text-[10px] font-bold px-2.5 py-0.5 rounded-full ${
                config.is_active
                  ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                  : 'bg-rose-500/20 text-rose-300 border border-rose-500/30'
              }`}
            >
              {config.is_active ? 'ĐANG BẬT' : 'ĐANG TẮT'}
            </span>
          </div>

          {/* Client-matching Card Preview */}
          <div className="rounded-xl overflow-hidden bg-gradient-to-r from-[#222533] via-[#1c1f2b] to-[#191b24] border border-white/10 relative shadow-2xl min-h-[320px] flex flex-col justify-between p-6">
            {/* Background Artwork */}
            <div className="absolute inset-y-0 right-0 w-full lg:w-[60%] pointer-events-none overflow-hidden">
              <img
                src={previewImage}
                alt={config.title}
                className="w-full h-full object-cover object-center"
                onError={(e) => {
                  const target = e.currentTarget
                  target.onerror = null
                  target.src = FALLBACK_POSTER
                }}
              />
              <div
                className="absolute inset-0"
                style={{
                  background:
                    'linear-gradient(90deg, #222533 0%, rgba(34, 37, 51, 0.92) 28%, rgba(34, 37, 51, 0.4) 62%, rgba(25, 27, 36, 0.05) 100%)',
                }}
              />
            </div>

            {/* Foreground Content */}
            <div className="relative z-10 max-w-sm space-y-3">
              {/* VIP Badge */}
              <div className="inline-flex items-center gap-1.5 bg-[#191b24]/85 border border-white/15 text-amber-300 text-[10px] font-bold px-2.5 py-0.5 rounded-full uppercase tracking-wider">
                <FaCrown className="text-[11px]" />
                <span>{config.badge_text || 'MeoPhim VIP Max'}</span>
              </div>

              {/* Title */}
              <h3 className="text-base sm:text-lg font-bold text-white tracking-tight leading-snug">
                {config.title || 'Trải nghiệm điện ảnh đỉnh cao không giới hạn cùng MeoPhim VIP'}
              </h3>

              {/* Perks */}
              <div className="space-y-1.5 text-xs text-gray-300 py-1">
                {config.perks.map((perk, idx) => (
                  <div key={idx} className="flex items-center gap-2">
                    <span className="w-1.5 h-1.5 rounded-full bg-white/80 shrink-0" />
                    <span className="line-clamp-1">{perk}</span>
                  </div>
                ))}
              </div>

              {/* Buttons */}
              <div className="flex flex-wrap items-center gap-2 pt-2">
                <span className="bg-white text-[#191b24] font-semibold text-xs px-4 py-2 rounded-full inline-flex items-center gap-1.5 shadow-md">
                  <FaCrown className="text-[11px]" />
                  <span>{config.primary_cta_text || 'Nâng cấp VIP ngay'}</span>
                </span>

                {config.secondary_cta_text && (
                  <span className="bg-[#191b24]/85 border border-white/15 text-white font-semibold text-xs px-4 py-2 rounded-full inline-flex items-center gap-1.5">
                    <FaPlay className="text-[10px]" />
                    <span>{config.secondary_cta_text}</span>
                  </span>
                )}
              </div>
            </div>

            {/* Offline watermark if inactive */}
            {!config.is_active && (
              <div className="absolute inset-0 bg-black/60 backdrop-blur-[2px] z-20 flex items-center justify-center p-4">
                <span className="px-3 py-1.5 rounded-xl bg-rose-500/30 border border-rose-500/50 text-rose-200 text-xs font-bold text-center">
                  Banner đang ở chế độ TẮT (Trang chủ sẽ dùng fallback tự động)
                </span>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Modal: Chọn nhanh từ kho phim */}
      {isMoviePickerOpen && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-fadeIn"
          onClick={() => setIsMoviePickerOpen(false)}
        >
          <div
            className="w-full max-w-2xl bg-[#14161f] border border-gray-800 rounded-3xl p-6 shadow-2xl flex flex-col max-h-[85vh] overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Modal Header */}
            <div className="flex items-center justify-between pb-4 border-b border-gray-800 shrink-0">
              <div className="flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-xl bg-amber-500/20 text-amber-400 flex items-center justify-center">
                  <FaFilm />
                </div>
                <div>
                  <h3 className="text-base font-bold text-white">Chọn nhanh từ kho phim</h3>
                  <p className="text-xs text-gray-400">
                    Bấm vào phim để tự động điền Tiêu đề, Ảnh nền và Đường dẫn phim.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setIsMoviePickerOpen(false)}
                className="w-8 h-8 rounded-full bg-white/[0.06] hover:bg-white/15 text-gray-400 hover:text-white flex items-center justify-center transition"
              >
                <FaTimes />
              </button>
            </div>

            {/* Search Input */}
            <div className="py-4 shrink-0">
              <div className="relative">
                <FaSearch className="absolute left-3.5 top-1/2 -translate-y-1/2 text-gray-400 text-xs" />
                <input
                  type="text"
                  autoFocus
                  value={movieSearchQuery}
                  onChange={(e) => setMovieSearchQuery(e.target.value)}
                  placeholder="Nhập tên phim, diễn viên hoặc từ khóa..."
                  className="w-full bg-[#0d0f17] border border-gray-800 rounded-xl pl-9 pr-4 py-2.5 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-amber-500 transition"
                />
              </div>
            </div>

            {/* Movie List */}
            <div className="flex-1 overflow-y-auto space-y-2 pr-1">
              {searchingMovies ? (
                <div className="flex items-center justify-center py-12 text-xs text-gray-400 gap-2">
                  <FaSpinner className="animate-spin text-amber-400" />
                  <span>Đang tìm phim trong kho...</span>
                </div>
              ) : movieSearchResults.length > 0 ? (
                movieSearchResults.map((m) => {
                  const poster = m.poster_url || m.backdrop_url || m.image || FALLBACK_POSTER
                  return (
                    <div
                      key={m._id || m.id}
                      onClick={() => handleSelectMovie(m)}
                      className="p-3 rounded-2xl bg-[#10121a] hover:bg-white/[0.08] border border-gray-800/80 hover:border-amber-500/40 flex items-center gap-3.5 transition cursor-pointer group"
                    >
                      <img
                        src={heroImageUrl(poster)}
                        alt={m.name}
                        className="w-12 h-16 rounded-lg object-cover bg-black shrink-0"
                        onError={(e) => {
                          const target = e.currentTarget
                          target.onerror = null
                          target.src = FALLBACK_POSTER
                        }}
                      />
                      <div className="flex-1 min-w-0">
                        <h4 className="text-sm font-bold text-white group-hover:text-amber-400 transition truncate">
                          {m.name}
                        </h4>
                        {m.origin_name && (
                          <p className="text-xs text-gray-400 truncate">{m.origin_name}</p>
                        )}
                        <div className="flex items-center gap-2 mt-1 text-[11px] text-gray-500">
                          {m.year && <span>{m.year}</span>}
                          {m.country && <span>• {m.country}</span>}
                          {m.quality_status && (
                            <span className="px-1.5 py-0.2 rounded bg-white/10 text-white/80 font-bold text-[10px]">
                              {m.quality_status}
                            </span>
                          )}
                        </div>
                      </div>
                      <span className="px-3 py-1.5 rounded-xl bg-amber-500/15 group-hover:bg-amber-500 text-amber-400 group-hover:text-black text-xs font-bold transition shrink-0">
                        Chọn phim này
                      </span>
                    </div>
                  )
                })
              ) : movieSearchQuery.trim() ? (
                <div className="text-center py-12 text-xs text-gray-400">
                  Không tìm thấy phim phù hợp với từ khóa "{movieSearchQuery}".
                </div>
              ) : (
                <div className="text-center py-12 text-xs text-gray-400">
                  Nhập từ khóa tìm kiếm để duyệt phim từ kho MeoPhim.
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default VipPromoBannerEditor
