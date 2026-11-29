import React, { useState, useEffect, useRef } from 'react'
import api, { extractApiError } from 'utils/api'
import { useSiteConfig, hexToRgbTuple } from 'utils/SiteConfigContext'
import {
  FaPalette,
  FaCheckCircle,
  FaEye,
  FaUndo,
  FaSave,
  FaPlay,
  FaStar,
  FaSearch,
  FaTv,
  FaBrush,
  FaSlidersH,
  FaCheck,
  FaInfoCircle,
} from 'react-icons/fa'

export interface ThemePreset {
  id: string
  name: string
  tagline: string
  background: string
  surface: string
  elevated: string
  border: string
  accent: string
  textPrimary?: string
  description: string
  badgeText: string
}

export const MEOPHIM_DEFAULT_THEME = {
  id: 'meophim_default',
  backendPresetId: 'midnight_slate',
  name: '1. MeoPhim Cinema (Mặc định)',
  tagline: 'Màu sắc nguyên bản chuẩn thương hiệu MeoPhim HD',
  background: '#0B0E17',
  surface: '#141724',
  elevated: '#1C2033',
  border: 'rgba(255, 255, 255, 0.1)',
  accent: '#FF5500',
  textPrimary: '#FFFFFF',
  description: 'Nền đen sâu #0B0E17, bề mặt thẻ #141724, viền mờ 10% và điểm nhấn Cam Neon #FF5500 chuẩn bản quyền thương hiệu.',
  badgeText: 'DEFAULT BRAND',
}

export const THEME_PRESETS: ThemePreset[] = [
  {
    id: MEOPHIM_DEFAULT_THEME.id,
    name: '1. MeoPhim Cinema (Mặc định)',
    tagline: MEOPHIM_DEFAULT_THEME.tagline,
    background: MEOPHIM_DEFAULT_THEME.background,
    surface: MEOPHIM_DEFAULT_THEME.surface,
    elevated: MEOPHIM_DEFAULT_THEME.elevated,
    border: MEOPHIM_DEFAULT_THEME.border,
    accent: MEOPHIM_DEFAULT_THEME.accent,
    textPrimary: MEOPHIM_DEFAULT_THEME.textPrimary,
    description: MEOPHIM_DEFAULT_THEME.description,
    badgeText: MEOPHIM_DEFAULT_THEME.badgeText,
  },
  {
    id: 'midnight_slate',
    name: '2. Midnight Slate',
    tagline: 'Phong cách Slate huyền bí, sâu thẳm & hiện đại',
    background: '#191b24',
    surface: '#222533',
    elevated: '#2a2e40',
    border: 'rgba(255, 255, 255, 0.08)',
    accent: '#ff5e1a',
    textPrimary: '#F8FAFC',
    description: 'Tone than đá xám xanh trung tính, giảm thiểu ánh sáng chói, phù hợp phiên xem phim kéo dài.',
    badgeText: 'POPULAR CHOICE',
  },
  {
    id: 'obsidian_cinema',
    name: '3. Obsidian Cinema',
    tagline: 'Tối ưu tương phản tuyệt đối cho rạp chiếu IMAX',
    background: '#0d0e12',
    surface: '#15171e',
    elevated: '#1d202a',
    border: 'rgba(255, 255, 255, 0.06)',
    accent: '#e50914',
    textPrimary: '#FFFFFF',
    description: 'Nền đen sâu thẳm Obsidian giúp hình ảnh phim 4K nổi bật sống động nhất trên màn hình OLED.',
    badgeText: 'OLED OPTIMIZED',
  },
  {
    id: 'deep_indigo',
    name: '4. Deep Indigo',
    tagline: 'Sắc chàm hoàng gia huyền ảo kết hợp tím Neon',
    background: '#0b0f19',
    surface: '#121829',
    elevated: '#1c2438',
    border: 'rgba(255, 255, 255, 0.08)',
    accent: '#6366f1',
    textPrimary: '#FFFFFF',
    description: 'Tone tím chàm Cyberpunk quyến rũ, mang phong cách rạp chiếu tương lai và điện ảnh phương Tây.',
    badgeText: 'CYBER INDIGO',
  },
  {
    id: 'warm_charcoal',
    name: '5. Warm Charcoal',
    tagline: 'Than ấm dịu mắt, chống mỏi điều tiết khi xem đêm',
    background: '#171514',
    surface: '#211e1c',
    elevated: '#2c2825',
    border: 'rgba(255, 255, 255, 0.07)',
    accent: '#f59e0b',
    textPrimary: '#FFFFFF',
    description: 'Ánh than ấm pha sắc hổ phách Amber bảo vệ thị lực tối đa trong không gian phòng ngủ tối.',
    badgeText: 'EYE COMFORT',
  },
  {
    id: 'nordic_graphite',
    name: '6. Nordic Graphite',
    tagline: 'Tối giản Bắc Âu thanh khiết với sắc xanh Cyan',
    background: '#14181d',
    surface: '#1b2229',
    elevated: '#252e37',
    border: 'rgba(255, 255, 255, 0.08)',
    accent: '#06b6d4',
    textPrimary: '#FFFFFF',
    description: 'Sự pha trộn tinh tế giữa Graphite xám lạnh và Cyan tươi mát mang phong cách Scandinavia hiện đại.',
    badgeText: 'SCANDI FRESH',
  },
]

const HEX_6_RE = /^#[0-9a-fA-F]{6}$/
function toSafeHexInput(val: string, fallback = '#141724'): string {
  const trimmed = (val || '').trim()
  return HEX_6_RE.test(trimmed) ? trimmed : fallback
}

export const ThemeStudio: React.FC = () => {
  const { config: siteConfig, refreshConfig } = useSiteConfig()

  // Selected Preset or Custom
  const [selectedPresetId, setSelectedPresetId] = useState<string>(MEOPHIM_DEFAULT_THEME.id)
  const lastValidPresetRef = useRef<string>(MEOPHIM_DEFAULT_THEME.backendPresetId)

  // Colors State (Background, Surface, Elevated, Border, Accent, Text Primary)
  const [background, setBackground] = useState<string>(MEOPHIM_DEFAULT_THEME.background)
  const [surface, setSurface] = useState<string>(MEOPHIM_DEFAULT_THEME.surface)
  const [elevated, setElevated] = useState<string>(MEOPHIM_DEFAULT_THEME.elevated)
  const [border, setBorder] = useState<string>(MEOPHIM_DEFAULT_THEME.border)
  const [accent, setAccent] = useState<string>(MEOPHIM_DEFAULT_THEME.accent)
  const [textPrimary, setTextPrimary] = useState<string>(MEOPHIM_DEFAULT_THEME.textPrimary)

  // Live Page Injection Test Mode
  const [isLiveTesting, setIsLiveTesting] = useState<boolean>(false)
  const initialColorsRef = useRef<{
    bg: string
    surface: string
    elevated: string
    border: string
    accent: string
    text: string
  }>({
    bg: MEOPHIM_DEFAULT_THEME.background,
    surface: MEOPHIM_DEFAULT_THEME.surface,
    elevated: MEOPHIM_DEFAULT_THEME.elevated,
    border: MEOPHIM_DEFAULT_THEME.border,
    accent: MEOPHIM_DEFAULT_THEME.accent,
    text: MEOPHIM_DEFAULT_THEME.textPrimary,
  })

  // Save & Reset state
  const [saving, setSaving] = useState<boolean>(false)
  const [resetting, setResetting] = useState<boolean>(false)
  const [saveMessage, setSaveMessage] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)

  // Hydrate full palette (including custom hexes) from siteConfig
  useEffect(() => {
    if (!siteConfig) return
    const cfgBg = siteConfig.theme_bg_style || MEOPHIM_DEFAULT_THEME.background
    const cfgSurface = siteConfig.theme_bg_surface || MEOPHIM_DEFAULT_THEME.surface
    const cfgElevated = siteConfig.theme_bg_elevated || MEOPHIM_DEFAULT_THEME.elevated
    const cfgBorder = siteConfig.theme_border_subtle || cfgElevated || MEOPHIM_DEFAULT_THEME.border
    const cfgAccent = siteConfig.theme_primary_color || MEOPHIM_DEFAULT_THEME.accent
    const cfgText = siteConfig.theme_text_primary || MEOPHIM_DEFAULT_THEME.textPrimary

    setBackground(cfgBg)
    setSurface(cfgSurface)
    setElevated(cfgElevated)
    setBorder(cfgBorder)
    setAccent(cfgAccent)
    setTextPrimary(cfgText)

    const matched = THEME_PRESETS.find(
      (p) =>
        p.background.toLowerCase() === cfgBg.toLowerCase() &&
        p.surface.toLowerCase() === cfgSurface.toLowerCase() &&
        p.accent.toLowerCase() === cfgAccent.toLowerCase()
    )
    if (matched) {
      setSelectedPresetId(matched.id)
      lastValidPresetRef.current =
        matched.id === MEOPHIM_DEFAULT_THEME.id ? MEOPHIM_DEFAULT_THEME.backendPresetId : matched.id
    } else {
      setSelectedPresetId('custom')
      if (
        siteConfig.theme_preset &&
        THEME_PRESETS.some((p) => p.id === siteConfig.theme_preset)
      ) {
        lastValidPresetRef.current = siteConfig.theme_preset
      }
    }
  }, [siteConfig])

  // Select Preset Card
  const handleSelectPreset = (preset: ThemePreset) => {
    setSelectedPresetId(preset.id)
    lastValidPresetRef.current =
      preset.id === MEOPHIM_DEFAULT_THEME.id ? MEOPHIM_DEFAULT_THEME.backendPresetId : preset.id
    setBackground(preset.background)
    setSurface(preset.surface)
    setElevated(preset.elevated)
    setBorder(preset.border)
    setAccent(preset.accent)
    setTextPrimary(preset.textPrimary || '#FFFFFF')

    // If currently in live testing mode, update immediately
    if (isLiveTesting) {
      injectThemeToDOM(
        preset.background,
        preset.surface,
        preset.elevated,
        preset.border,
        preset.accent,
        preset.textPrimary || '#FFFFFF'
      )
    }
  }

  // Inject Theme to Actual DOM (100% synced with SiteConfigContext.applyThemeStyles)
  const injectThemeToDOM = (
    bg: string,
    surf: string,
    elev: string,
    bord: string,
    acc: string,
    txt: string = '#FFFFFF'
  ) => {
    if (typeof document === 'undefined') return

    const bgRgb = hexToRgbTuple(bg, '11 14 23')
    const accRgb = hexToRgbTuple(acc, '255 85 0')

    const rootStyle = document.documentElement.style
    rootStyle.backgroundColor = bg
    rootStyle.setProperty('--bg-page', bg)
    rootStyle.setProperty('--bg-page-rgb', bgRgb)
    rootStyle.setProperty('--bg-primary', bg)
    rootStyle.setProperty('--bg-base', bg)
    rootStyle.setProperty('--theme-bg', bg)
    rootStyle.setProperty('--bg-surface', surf)
    rootStyle.setProperty('--theme-surface', surf)
    rootStyle.setProperty('--bg-elevated', elev)
    rootStyle.setProperty('--border-subtle', bord)
    rootStyle.setProperty('--theme-border', bord)
    rootStyle.setProperty('--accent', acc)
    rootStyle.setProperty('--accent-rgb', accRgb)
    rootStyle.setProperty('--theme-primary', acc)
    rootStyle.setProperty('--accent-primary', acc)
    rootStyle.setProperty('--accent-brand', acc)
    rootStyle.setProperty('--brand-primary', acc)
    rootStyle.setProperty('--text-primary', txt)

    document.body.style.backgroundColor = bg

    let styleTag = document.getElementById('appearance-live-preview-theme') as HTMLStyleElement | null
    if (!styleTag) {
      styleTag = document.createElement('style')
      styleTag.id = 'appearance-live-preview-theme'
      document.head.appendChild(styleTag)
    }

    styleTag.textContent = `
      :root {
        --bg-page: ${bg} !important;
        --bg-page-rgb: ${bgRgb} !important;
        --bg-primary: ${bg} !important;
        --bg-base: ${bg} !important;
        --theme-bg: ${bg} !important;
        --bg-surface: ${surf} !important;
        --theme-surface: ${surf} !important;
        --bg-elevated: ${elev} !important;
        --border-subtle: ${bord} !important;
        --theme-border: ${bord} !important;
        --accent: ${acc} !important;
        --accent-rgb: ${accRgb} !important;
        --theme-primary: ${acc} !important;
        --accent-primary: ${acc} !important;
        --accent-brand: ${acc} !important;
        --brand-primary: ${acc} !important;
        --text-primary: ${txt} !important;
      }
      body, html, #__next {
        background-color: ${bg} !important;
        color: ${txt} !important;
      }
      .royal-glass {
        background: ${surf} !important;
        border-color: ${bord} !important;
      }
    `
  }

  // Remove injected live theme
  const removeThemeFromDOM = () => {
    if (typeof document === 'undefined') return
    const styleTag = document.getElementById('appearance-live-preview-theme')
    if (styleTag) {
      styleTag.remove()
    }
    if (siteConfig?.theme_bg_style) {
      document.documentElement.style.backgroundColor = siteConfig.theme_bg_style
      document.body.style.backgroundColor = siteConfig.theme_bg_style
    }
  }

  // Toggle Live Testing Mode
  const toggleLiveTest = () => {
    if (isLiveTesting) {
      removeThemeFromDOM()
      setIsLiveTesting(false)
    } else {
      initialColorsRef.current = {
        bg: siteConfig?.theme_bg_style || MEOPHIM_DEFAULT_THEME.background,
        surface: siteConfig?.theme_bg_surface || MEOPHIM_DEFAULT_THEME.surface,
        elevated: siteConfig?.theme_bg_elevated || MEOPHIM_DEFAULT_THEME.elevated,
        border: siteConfig?.theme_border_subtle || MEOPHIM_DEFAULT_THEME.border,
        accent: siteConfig?.theme_primary_color || MEOPHIM_DEFAULT_THEME.accent,
        text: siteConfig?.theme_text_primary || MEOPHIM_DEFAULT_THEME.textPrimary,
      }
      injectThemeToDOM(background, surface, elevated, border, accent, textPrimary)
      setIsLiveTesting(true)
    }
  }

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      removeThemeFromDOM()
    }
  }, [])

  // Update DOM on manual hex tweak if live testing
  useEffect(() => {
    if (isLiveTesting) {
      injectThemeToDOM(background, surface, elevated, border, accent, textPrimary)
    }
  }, [background, surface, elevated, border, accent, textPrimary, isLiveTesting])

  // Save Appearance Config: PUT /api/appearance/config/
  const handleSaveTheme = async () => {
    setSaving(true)
    setSaveMessage(null)

    const validPresetId =
      selectedPresetId !== 'custom' &&
      selectedPresetId !== MEOPHIM_DEFAULT_THEME.id &&
      THEME_PRESETS.some((p) => p.id === selectedPresetId)
        ? selectedPresetId
        : MEOPHIM_DEFAULT_THEME.backendPresetId

    const safeBg = toSafeHexInput(background, MEOPHIM_DEFAULT_THEME.background)
    const safeSurf = toSafeHexInput(surface, MEOPHIM_DEFAULT_THEME.surface)
    const safeElev = toSafeHexInput(elevated, MEOPHIM_DEFAULT_THEME.elevated)
    const safeAccent = toSafeHexInput(accent, MEOPHIM_DEFAULT_THEME.accent)
    const safeText = toSafeHexInput(textPrimary, MEOPHIM_DEFAULT_THEME.textPrimary)
    const safeBorder = (border || '').trim() || safeElev

    const payload = {
      theme_preset: validPresetId,
      bg_base: safeBg,
      bg_surface: safeSurf,
      bg_elevated: safeElev,
      border_subtle: safeBorder,
      accent: safeAccent,
      text_primary: safeText,
      // Compatibility keys for SiteConfig & Next.js fallback
      theme_bg_style: safeBg,
      theme_surface_color: safeSurf,
      theme_border_color: safeBorder,
      theme_primary_color: safeAccent,
      theme_text_primary: safeText,
      updated_at: new Date().toISOString(),
    }

    try {
      await api.put('/api/appearance/config/', payload)
      // Apply CSS variables to :root immediately in real-time
      injectThemeToDOM(safeBg, safeSurf, safeElev, safeBorder, safeAccent, safeText)
      if (refreshConfig) {
        await refreshConfig()
      }
      setSaveMessage({
        type: 'ok',
        text: 'Đã lưu cấu hình Theme Studio thành công! Toàn bộ giao diện MeoPhim đã được cập nhật.',
      })
    } catch (err: any) {
      setSaveMessage({
        type: 'err',
        text:
          extractApiError(err) ||
          'Lưu cấu hình giao diện thất bại! Vui lòng kiểm tra kết nối và thử lại.',
      })
    } finally {
      setSaving(false)
    }
  }

  // Reset to Default Theme: MeoPhim Default Palette
  const handleResetTheme = async () => {
    setResetting(true)
    setSaveMessage(null)
    try {
      const def = MEOPHIM_DEFAULT_THEME
      setSelectedPresetId(def.id)
      lastValidPresetRef.current = def.backendPresetId
      setBackground(def.background)
      setSurface(def.surface)
      setElevated(def.elevated)
      setBorder(def.border)
      setAccent(def.accent)
      setTextPrimary(def.textPrimary)

      // 1. Immediately apply CSS variables to :root & DOM in real-time
      injectThemeToDOM(
        def.background,
        def.surface,
        def.elevated,
        def.border,
        def.accent,
        def.textPrimary
      )

      // 2. Persist to API (/api/appearance/config/)
      const payload = {
        theme_preset: def.backendPresetId,
        bg_base: def.background,
        bg_surface: def.surface,
        bg_elevated: def.elevated,
        border_subtle: def.border,
        accent: def.accent,
        text_primary: def.textPrimary,
        theme_bg_style: def.background,
        theme_surface_color: def.surface,
        theme_border_color: def.border,
        theme_primary_color: def.accent,
        theme_text_primary: def.textPrimary,
        updated_at: new Date().toISOString(),
      }

      await api.put('/api/appearance/config/', payload)

      if (refreshConfig) {
        await refreshConfig()
      }

      setSaveMessage({
        type: 'ok',
        text: 'Đã khôi phục giao diện về mặc định MeoPhim (#FF5500, #0B0E17, #141724, #FFFFFF) thành công!',
      })
    } catch (err: any) {
      setSaveMessage({
        type: 'err',
        text: extractApiError(err) || 'Không thể khôi phục giao diện mặc định.',
      })
    } finally {
      setResetting(false)
    }
  }

  return (
    <div className="w-full space-y-8 text-gray-200">
      {/* 1. TOP HEADER BANNER */}
      <div className="p-6 rounded-3xl bg-gradient-to-r from-[#0C0E16] via-[#121624] to-[#0C0E16] border border-amber-500/30 shadow-2xl flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center space-x-4">
          <div className="w-12 h-12 rounded-2xl bg-gradient-to-tr from-amber-500 to-yellow-400 p-0.5 shadow-[0_0_20px_rgba(245,158,11,0.35)]">
            <div className="w-full h-full bg-[#0D0E15] rounded-[14px] flex items-center justify-center text-amber-400">
              <FaPalette className="text-xl" />
            </div>
          </div>
          <div>
            <h2 className="text-lg sm:text-xl font-black text-white flex items-center space-x-2">
              <span>Theme Studio • Quản Lý Bộ Nhận Diện MeoPhim</span>
              <span className="text-[10px] px-2.5 py-0.5 rounded-full bg-amber-500/20 text-amber-300 font-mono border border-amber-500/40">
                {THEME_PRESETS.length} PRESETS
              </span>
            </h2>
            <p className="text-xs sm:text-sm text-gray-400">
              Chọn màu chủ đạo theo chuẩn điện ảnh quốc tế hoặc tùy chỉnh mã Hex chính xác từng pixel
            </p>
          </div>
        </div>

        {/* Action Buttons: Reset to Default, Live Test & Save */}
        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            disabled={resetting || saving}
            onClick={handleResetTheme}
            className="px-4 sm:px-5 py-2.5 rounded-2xl text-xs font-black transition-all duration-200 flex items-center space-x-2 border border-rose-500/50 bg-gradient-to-r from-rose-950/70 via-red-900/40 to-amber-950/60 text-rose-200 hover:text-white hover:border-rose-400 hover:from-rose-900/90 hover:to-amber-900/80 shadow-[0_0_20px_rgba(244,63,94,0.3)] hover:shadow-[0_0_30px_rgba(244,63,94,0.5)] active:scale-95 disabled:opacity-50 cursor-pointer"
            title="Khôi phục toàn bộ bảng màu về mặc định nguyên bản của MeoPhim (#FF5500, #0B0E17, #141724, #FFFFFF)"
          >
            <FaUndo className={`text-xs ${resetting ? 'animate-spin text-amber-400' : 'text-rose-400'}`} />
            <span>{resetting ? 'Đang Khôi Phục...' : 'Khôi phục về mặc định'}</span>
          </button>

          <button
            type="button"
            onClick={toggleLiveTest}
            className={`px-4 py-2.5 rounded-2xl text-xs font-bold transition flex items-center space-x-2 border cursor-pointer ${
              isLiveTesting
                ? 'bg-purple-600/30 border-purple-500 text-purple-200 shadow-[0_0_15px_rgba(168,85,247,0.3)]'
                : 'bg-gray-800/80 border-gray-700 text-gray-300 hover:text-white hover:bg-gray-700'
            }`}
          >
            {isLiveTesting ? (
              <>
                <FaUndo className="text-xs" />
                <span>Hoàn Tác Thử Nghiệm</span>
              </>
            ) : (
              <>
                <FaEye className="text-xs text-amber-400" />
                <span>Thử Nghiệm Toàn Trang (Live Test)</span>
              </>
            )}
          </button>

          <button
            type="button"
            disabled={saving || resetting}
            onClick={handleSaveTheme}
            className="px-6 py-2.5 rounded-2xl bg-gradient-to-r from-amber-500 via-amber-400 to-yellow-500 hover:from-amber-400 hover:to-yellow-400 text-black font-extrabold text-xs uppercase tracking-wider shadow-[0_0_20px_rgba(245,158,11,0.4)] transition flex items-center space-x-2 disabled:opacity-50 cursor-pointer"
          >
            {saving ? (
              <>
                <div className="w-3.5 h-3.5 border-2 border-black border-t-transparent rounded-full animate-spin" />
                <span>Đang Lưu...</span>
              </>
            ) : (
              <>
                <FaSave />
                <span>Lưu Áp Dụng Toàn Trang</span>
              </>
            )}
          </button>
        </div>
      </div>

      {/* ALERT MESSAGE */}
      {saveMessage && (
        <div
          className={`p-4 rounded-2xl text-xs flex items-center space-x-3 animate-fade-in ${
            saveMessage.type === 'ok'
              ? 'bg-emerald-500/15 border border-emerald-500/40 text-emerald-300 shadow-[0_0_15px_rgba(16,185,129,0.15)]'
              : 'bg-rose-500/15 border border-rose-500/40 text-rose-300'
          }`}
        >
          {saveMessage.type === 'ok' ? (
            <FaCheckCircle className="text-base shrink-0" />
          ) : (
            <FaInfoCircle className="text-base shrink-0" />
          )}
          <span className="font-semibold">{saveMessage.text}</span>
        </div>
      )}

      {/* 2. VISUAL PRESET CARDS GRID */}
      <div>
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-sm font-black text-gray-200 uppercase tracking-wider flex items-center space-x-2">
            <FaBrush className="text-amber-400 text-xs" />
            <span>{THEME_PRESETS.length} Mẫu Giao Diện Thiết Kế Sẵn (Design Presets)</span>
          </h3>
          <span className="text-xs text-gray-400">
            Click vào thẻ để áp dụng ngay bộ thông số màu chuẩn
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-4">
          {THEME_PRESETS.map((preset) => {
            const isSelected = selectedPresetId === preset.id
            return (
              <div
                key={preset.id}
                onClick={() => handleSelectPreset(preset)}
                className={`relative rounded-3xl p-4 cursor-pointer transition-all duration-300 flex flex-col justify-between border ${
                  isSelected
                    ? 'ring-2 ring-amber-400 shadow-[0_0_25px_rgba(245,158,11,0.25)] border-amber-400 scale-[1.02]'
                    : 'border-gray-800 hover:border-gray-700 hover:scale-[1.01]'
                }`}
                style={{ backgroundColor: preset.background }}
              >
                {/* Active Checkmark Badge */}
                {isSelected && (
                  <div className="absolute -top-2.5 -right-2.5 w-6 h-6 rounded-full bg-amber-500 text-black flex items-center justify-center font-bold text-xs shadow-md">
                    <FaCheck className="text-[10px]" />
                  </div>
                )}

                {/* Preset Header */}
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <span className="text-[9px] font-mono font-bold px-2 py-0.5 rounded-full uppercase" style={{ backgroundColor: `${preset.accent}25`, color: preset.accent }}>
                      {preset.badgeText}
                    </span>
                  </div>
                  <h4 className="font-bold text-sm text-white mb-0.5">{preset.name}</h4>
                  <p className="text-[11px] text-gray-400 line-clamp-1 mb-3">{preset.tagline}</p>
                </div>

                {/* MINI PREVIEW MOCKUP INSIDE CARD */}
                <div
                  className="w-full rounded-2xl p-2.5 mb-3 border shadow-inner"
                  style={{ backgroundColor: preset.surface, borderColor: preset.border }}
                >
                  {/* Mini Navbar */}
                  <div className="flex items-center justify-between pb-2 mb-2 border-b" style={{ borderColor: `${preset.border}` }}>
                    <div className="flex items-center space-x-1.5">
                      <div className="w-2 h-2 rounded-full" style={{ backgroundColor: preset.accent }} />
                      <div className="w-8 h-1.5 rounded-full bg-white/30" />
                    </div>
                    <div className="flex items-center space-x-1">
                      <div className="w-3 h-1.5 rounded bg-white/20" />
                      <div className="w-3 h-1.5 rounded bg-white/20" />
                    </div>
                  </div>

                  {/* Mini Movie Card with Poster & Action */}
                  <div className="space-y-1.5">
                    <div className="w-full h-12 rounded-lg bg-gradient-to-br from-white/10 to-transparent relative overflow-hidden flex items-end p-1.5">
                      <div className="w-10 h-1.5 rounded bg-white/40" />
                      <div
                        className="absolute top-1 right-1 px-1 py-0.5 rounded text-[7px] font-bold text-black"
                        style={{ backgroundColor: preset.accent }}
                      >
                        HD
                      </div>
                    </div>

                    {/* Mini Accent Action Button */}
                    <button
                      type="button"
                      className="w-full py-1 rounded-lg text-[9px] font-bold text-black flex items-center justify-center space-x-1 shadow-sm"
                      style={{ backgroundColor: preset.accent }}
                    >
                      <FaPlay className="text-[7px]" />
                      <span>Xem Phim</span>
                    </button>
                  </div>
                </div>

                {/* Color Swatch Dots */}
                <div className="flex items-center justify-between text-[10px] text-gray-400 pt-1 border-t border-white/5">
                  <div className="flex items-center space-x-1.5">
                    <span className="w-3 h-3 rounded-full border border-black/40 shadow-sm" style={{ backgroundColor: preset.background }} title={`Background: ${preset.background}`} />
                    <span className="w-3 h-3 rounded-full border border-black/40 shadow-sm" style={{ backgroundColor: preset.surface }} title={`Surface: ${preset.surface}`} />
                    <span className="w-3 h-3 rounded-full border border-black/40 shadow-sm" style={{ backgroundColor: preset.border }} title={`Border: ${preset.border}`} />
                    <span className="w-3 h-3 rounded-full border border-black/40 shadow-sm" style={{ backgroundColor: preset.accent }} title={`Accent: ${preset.accent}`} />
                  </div>
                  <span className="font-mono text-[9px] uppercase font-bold" style={{ color: preset.accent }}>
                    {preset.accent}
                  </span>
                </div>
              </div>
            )
          })}
        </div>
      </div>

      {/* 3. CUSTOM HEX COLOR PICKERS FOR FINE-TUNING */}
      <div className="p-6 bg-[#090A10] border border-gray-800 rounded-3xl space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center space-x-2 text-sm font-black text-gray-200 uppercase tracking-wider">
            <FaSlidersH className="text-amber-400 text-xs" />
            <span>Tinh Chỉnh Màu Sắc Thủ Công (Custom Hex Pickers)</span>
          </div>
          <div className="flex items-center space-x-3">
            <button
              type="button"
              disabled={resetting || saving}
              onClick={handleResetTheme}
              className="px-3.5 py-1.5 rounded-xl text-[11px] font-bold transition-all flex items-center space-x-1.5 border border-rose-500/50 bg-rose-500/15 text-rose-300 hover:text-white hover:bg-rose-500/30 hover:border-rose-400 shadow-[0_0_15px_rgba(244,63,94,0.2)] active:scale-95 cursor-pointer"
              title="Khôi phục các thông số về mặc định MeoPhim (#FF5500, #0B0E17, #141724, #FFFFFF)"
            >
              <FaUndo className={`text-[10px] ${resetting ? 'animate-spin' : 'text-rose-400'}`} />
              <span>Khôi phục về mặc định</span>
            </button>
            <span className="text-xs text-gray-400 hidden md:inline">
              Hỗ trợ nhập mã màu HEX 6 ký tự hoặc bấm hộp màu để chọn
            </span>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-4">
          {/* 1. Primary / Accent Color Picker */}
          <div className="p-4 rounded-2xl bg-[#0F111A] border border-gray-800 space-y-2">
            <div className="flex items-center justify-between">
              <label className="text-xs font-bold text-gray-300">1. Màu Điểm Nhấn (Accent Primary)</label>
              <span className="text-[10px] text-amber-400 font-bold">Nút Xem, Huy hiệu</span>
            </div>
            <div className="flex items-center space-x-2.5">
              <input
                type="color"
                value={toSafeHexInput(accent, MEOPHIM_DEFAULT_THEME.accent)}
                onChange={(e) => {
                  setAccent(e.target.value)
                  setSelectedPresetId('custom')
                }}
                className="w-10 h-10 rounded-xl cursor-pointer bg-transparent border-0 p-0"
              />
              <input
                type="text"
                value={accent}
                onChange={(e) => {
                  setAccent(e.target.value)
                  setSelectedPresetId('custom')
                }}
                className="flex-1 px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white font-mono text-xs focus:outline-none focus:border-amber-400"
              />
            </div>
            <p className="text-[11px] text-gray-400">Màu thương hiệu MeoPhim chuẩn: #FF5500.</p>
          </div>

          {/* 2. Background Base Color Picker */}
          <div className="p-4 rounded-2xl bg-[#0F111A] border border-gray-800 space-y-2">
            <div className="flex items-center justify-between">
              <label className="text-xs font-bold text-gray-300">2. Nền Website (Background Base)</label>
              <span className="text-[10px] text-gray-500">Toàn bộ trang</span>
            </div>
            <div className="flex items-center space-x-2.5">
              <input
                type="color"
                value={toSafeHexInput(background, MEOPHIM_DEFAULT_THEME.background)}
                onChange={(e) => {
                  setBackground(e.target.value)
                  setSelectedPresetId('custom')
                }}
                className="w-10 h-10 rounded-xl cursor-pointer bg-transparent border-0 p-0"
              />
              <input
                type="text"
                value={background}
                onChange={(e) => {
                  setBackground(e.target.value)
                  setSelectedPresetId('custom')
                }}
                className="flex-1 px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white font-mono text-xs focus:outline-none focus:border-amber-400"
              />
            </div>
            <p className="text-[11px] text-gray-400">Tone đen chuẩn MeoPhim Cinema: #0B0E17.</p>
          </div>

          {/* 3. Surface / Card Color Picker */}
          <div className="p-4 rounded-2xl bg-[#0F111A] border border-gray-800 space-y-2">
            <div className="flex items-center justify-between">
              <label className="text-xs font-bold text-gray-300">3. Bề Mặt Thẻ (Card / Surface)</label>
              <span className="text-[10px] text-gray-500">Container, Modal</span>
            </div>
            <div className="flex items-center space-x-2.5">
              <input
                type="color"
                value={toSafeHexInput(surface, MEOPHIM_DEFAULT_THEME.surface)}
                onChange={(e) => {
                  setSurface(e.target.value)
                  setSelectedPresetId('custom')
                }}
                className="w-10 h-10 rounded-xl cursor-pointer bg-transparent border-0 p-0"
              />
              <input
                type="text"
                value={surface}
                onChange={(e) => {
                  setSurface(e.target.value)
                  setSelectedPresetId('custom')
                }}
                className="flex-1 px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white font-mono text-xs focus:outline-none focus:border-amber-400"
              />
            </div>
            <p className="text-[11px] text-gray-400">Tone bề mặt MeoPhim chuẩn: #141724.</p>
          </div>

          {/* 4. Text Primary Color Picker */}
          <div className="p-4 rounded-2xl bg-[#0F111A] border border-gray-800 space-y-2">
            <div className="flex items-center justify-between">
              <label className="text-xs font-bold text-gray-300">4. Màu Chữ Chính (Text Primary)</label>
              <span className="text-[10px] text-gray-400">Tiêu đề, nhãn</span>
            </div>
            <div className="flex items-center space-x-2.5">
              <input
                type="color"
                value={toSafeHexInput(textPrimary, MEOPHIM_DEFAULT_THEME.textPrimary)}
                onChange={(e) => {
                  setTextPrimary(e.target.value)
                  setSelectedPresetId('custom')
                }}
                className="w-10 h-10 rounded-xl cursor-pointer bg-transparent border-0 p-0"
              />
              <input
                type="text"
                value={textPrimary}
                onChange={(e) => {
                  setTextPrimary(e.target.value)
                  setSelectedPresetId('custom')
                }}
                className="flex-1 px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white font-mono text-xs focus:outline-none focus:border-amber-400"
              />
            </div>
            <p className="text-[11px] text-gray-400">Màu chữ mặc định MeoPhim: #FFFFFF.</p>
          </div>

          {/* 5. Border / Elevated Color Picker */}
          <div className="p-4 rounded-2xl bg-[#0F111A] border border-gray-800 space-y-2">
            <div className="flex items-center justify-between">
              <label className="text-xs font-bold text-gray-300">5. Đường Viền (Border Subtle)</label>
              <span className="text-[10px] text-gray-500">Thanh ngăn, viền thẻ</span>
            </div>
            <div className="flex items-center space-x-2.5">
              <input
                type="color"
                value={toSafeHexInput(border, toSafeHexInput(elevated, MEOPHIM_DEFAULT_THEME.elevated))}
                onChange={(e) => {
                  setBorder(e.target.value)
                  setElevated(e.target.value)
                  setSelectedPresetId('custom')
                }}
                className="w-10 h-10 rounded-xl cursor-pointer bg-transparent border-0 p-0"
              />
              <input
                type="text"
                value={border}
                onChange={(e) => {
                  const val = e.target.value
                  setBorder(val)
                  if (HEX_6_RE.test(val.trim())) {
                    setElevated(val.trim())
                  }
                  setSelectedPresetId('custom')
                }}
                className="flex-1 px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white font-mono text-xs focus:outline-none focus:border-amber-400"
              />
            </div>
            <p className="text-[11px] text-gray-400">Mặc định: rgba(255, 255, 255, 0.1).</p>
          </div>
        </div>
      </div>

      {/* 4. REAL-TIME MOCKUP HOMEPAGE PREVIEW */}
      <div className="space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-black text-gray-200 uppercase tracking-wider flex items-center space-x-2">
            <FaTv className="text-amber-400 text-xs" />
            <span>Khu Vực Xem Trước Trực Quan (Real-time MeoPhim Mockup)</span>
          </h3>
          <span className="text-xs text-gray-400">
            Phản hồi tức thì theo mã màu Background, Surface, Border, Accent và Text đang chọn
          </span>
        </div>

        {/* MOCKUP CONTAINER */}
        <div
          className="w-full rounded-3xl p-6 sm:p-8 transition-colors duration-300 border shadow-2xl relative overflow-hidden"
          style={{ backgroundColor: background, borderColor: border, color: textPrimary }}
        >
          {/* Ambient Lighting Glow from accent */}
          <div
            aria-hidden="true"
            className="absolute top-0 right-10 w-96 h-96 rounded-full blur-[140px] pointer-events-none transition-all duration-500 opacity-20"
            style={{ backgroundColor: accent }}
          />

          {/* Mock Navbar */}
          <div
            className="rounded-2xl px-5 py-3.5 mb-6 flex items-center justify-between border shadow-md transition-colors"
            style={{ backgroundColor: surface, borderColor: border }}
          >
            <div className="flex items-center space-x-3">
              <div className="w-8 h-8 rounded-xl flex items-center justify-center font-black text-black text-sm shadow-md" style={{ backgroundColor: accent }}>
                M
              </div>
              <span className="font-extrabold text-sm sm:text-base tracking-wider" style={{ color: textPrimary }}>
                MEOPHIM<span style={{ color: accent }}>.VIP</span>
              </span>
              <div className="hidden sm:flex items-center space-x-2 pl-4 text-xs text-gray-300">
                <span className="font-bold" style={{ color: accent }}>Trang Chủ</span>
                <span>Phim Lẻ</span>
                <span>Phim Bộ</span>
                <span>Chiếu Rạp</span>
              </div>
            </div>

            <div className="flex items-center space-x-2">
              <div className="px-3 py-1.5 rounded-xl bg-black/30 border border-white/10 flex items-center space-x-2 text-xs text-gray-400">
                <FaSearch className="text-[10px]" />
                <span className="hidden sm:inline">Tìm kiếm phim...</span>
              </div>
              <div className="w-8 h-8 rounded-full bg-white/10 border border-white/20" />
            </div>
          </div>

          {/* Mock Hero Spotlight Banner */}
          <div
            className="rounded-3xl p-6 sm:p-8 mb-6 relative overflow-hidden border shadow-lg"
            style={{ backgroundColor: surface, borderColor: border }}
          >
            <div className="max-w-md space-y-3 relative z-10">
              <div className="inline-flex items-center space-x-2 px-2.5 py-1 rounded-full text-[10px] font-bold text-black uppercase shadow-sm" style={{ backgroundColor: accent }}>
                <FaStar className="text-[9px]" />
                <span>SIÊU PHẨM THỊNH HÀNH 2026</span>
              </div>
              <h3 className="text-xl sm:text-2xl font-black leading-tight" style={{ color: textPrimary }}>
                DUNE: HÀNH TINH CÁT - PHẦN 3 (IMAX 4K)
              </h3>
              <p className="text-xs text-gray-300 line-clamp-2">
                Trận đại chiến định mệnh giải phóng Arrakis. Trải nghiệm âm thanh Dolby Atmos và hình ảnh đỉnh cao.
              </p>

              {/* Action CTA Buttons */}
              <div className="flex items-center space-x-3 pt-2">
                <button
                  type="button"
                  className="px-5 py-2.5 rounded-xl font-bold text-xs text-black flex items-center space-x-2 shadow-lg transition-transform hover:scale-105"
                  style={{ backgroundColor: accent }}
                >
                  <FaPlay className="text-[10px]" />
                  <span>Xem Phim Ngay</span>
                </button>

                <button
                  type="button"
                  className="px-4 py-2.5 rounded-xl font-semibold text-xs border transition hover:bg-white/5"
                  style={{ borderColor: border, color: textPrimary }}
                >
                  Chi Tiết & Trailer
                </button>
              </div>
            </div>

            {/* Gradient overlay */}
            <div className="absolute inset-0 bg-gradient-to-r from-black/80 via-black/40 to-transparent pointer-events-none" />
          </div>

          {/* Mock Movie Rail: 3 Cards */}
          <div>
            <div className="flex items-center justify-between mb-3">
              <h4 className="text-xs font-bold uppercase tracking-wider" style={{ color: textPrimary }}>
                Phim Điện Ảnh Đề Xuất
              </h4>
              <span className="text-[11px] font-bold cursor-pointer" style={{ color: accent }}>
                Xem tất cả →
              </span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              {[
                { title: 'Oppenheimer', year: '2025', badge: '4K ULTRA' },
                { title: 'Interstellar: Hố Đen', year: '2024', badge: 'THUYẾT MINH' },
                { title: 'Blade Runner 2049', year: '2026', badge: 'VIETSUB' },
              ].map((m, idx) => (
                <div
                  key={idx}
                  className="rounded-2xl p-3 border transition-all duration-300 hover:scale-[1.02] shadow-md flex flex-col justify-between"
                  style={{ backgroundColor: surface, borderColor: border }}
                >
                  <div className="w-full h-28 rounded-xl bg-white/5 relative overflow-hidden mb-2.5 flex items-center justify-center border border-white/5">
                    <span className="text-xs text-gray-500 font-mono">Poster {m.title}</span>
                    <span
                      className="absolute top-2 right-2 px-1.5 py-0.5 rounded text-[8px] font-bold text-black shadow-sm"
                      style={{ backgroundColor: accent }}
                    >
                      {m.badge}
                    </span>
                  </div>
                  <div>
                    <h5 className="font-bold text-xs line-clamp-1" style={{ color: textPrimary }}>{m.title}</h5>
                    <p className="text-[10px] text-gray-400">{m.year} • Điểm IMDb 9.4</p>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
