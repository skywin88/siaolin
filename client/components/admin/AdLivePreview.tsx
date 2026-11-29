import React, { useState, useEffect, useMemo } from 'react'
import { sanitizeHttpUrl } from 'utils'
import CreativeMediaRenderer from 'components/shared/CreativeMediaRenderer'
import {
  FaDesktop,
  FaMobileAlt,
  FaPlay,
  FaPause,
  FaTimes,
  FaVolumeUp,
  FaExpand,
  FaRedo,
  FaExternalLinkAlt,
  FaCrown,
  FaShieldAlt,
  FaImage,
  FaVideo,
  FaLayerGroup,
  FaFilm,
  FaInfoCircle,
} from 'react-icons/fa'

export type AdPosition =
  | 'header_banner'
  | 'banner'
  | 'footer_banner'
  | 'footer'
  | 'catfish_bottom'
  | 'floating_corner'
  | 'native_infeed'
  | 'native_category'
  | 'native_card'
  | 'sponsor_strip'
  | 'watch_below_player'
  | 'player_preroll'
  | 'player_midroll'
  | 'player_postroll'
  | 'player_pause'
  | 'player_overlay'
  | 'popup_overlay'
  | 'popup'
  | 'sticky_bottom'
  | 'sticky_top'
  | 'sticky_left'
  | 'sticky_right'
  | 'hero_trigger'
  | 'hero_slide'
  | 'hero_takeover'
  | 'poster_badge'
  | 'poster_watermark'
  | 'popunder'
  | 'next_ep_card'
  | 'sidebar_banner'
  | 'sidebar'
  | 'interstitial'

export type AdMediaType =
  | 'image'
  | 'animated_image'
  | 'video'
  | 'lottie'
  | 'custom_html'
  | 'iframe'
  | 'vast_xml'
  | 'native_card'
  | 'html'
  | 'script'
  | 'vast'

export type AdDeviceTarget = 'all' | 'desktop' | 'mobile' | 'tv'
export type AdSizePreset =
  | 'auto'
  | 'leaderboard_728x90'
  | 'billboard_970x250'
  | 'mobile_320x50'
  | 'mobile_320x100'
  | 'rectangle_300x250'
  | 'custom'
export type AdAlignment = 'left' | 'center' | 'right'
export type AdCornerPosition = 'bottom_right' | 'bottom_left'

export type AdObjectFit = 'fill' | 'cover' | 'contain'

export interface AdFormDraft {
  title: string
  position: AdPosition | string
  media_type: AdMediaType | string
  media_url: string
  mobile_media_url?: string
  tv_media_url?: string
  target_url: string
  html_content?: string
  script_url?: string
  vast_url?: string
  skip_delay_seconds: number
  midroll_at_seconds: number
  hide_for_vip: boolean
  device_target: AdDeviceTarget | string
  size_preset: AdSizePreset | string
  width_px: number | null
  height_px: number | null
  max_width_px: number | null
  object_fit?: AdObjectFit
  alignment: AdAlignment | string
  corner_position: AdCornerPosition | string
  offset_bottom_px: number
  cta_text: string
  badge_label: string
  priority: number
  start_at: string
  end_at: string
  frequency_cap_per_session: number
  cooldown_minutes: number
  frequency_capping_minutes?: number
  exclude_paths: string
  is_active: boolean
  animation_preset?: string
  custom_css_class?: string
  open_in_new_tab?: boolean
  allow_close?: boolean
}

export interface AdSizePresetSpec {
  id: AdSizePreset
  label: string
  shortLabel: string
  width?: number
  height?: number
}

export const AD_SIZE_PRESETS: Record<AdSizePreset, AdSizePresetSpec> = {
  auto: {
    id: 'auto',
    label: 'Tự động theo khung hiển thị',
    shortLabel: 'Tự động',
  },
  leaderboard_728x90: {
    id: 'leaderboard_728x90',
    label: '728 × 90 px — Biểu ngữ ngang Máy tính',
    shortLabel: '728×90',
    width: 728,
    height: 90,
  },
  billboard_970x250: {
    id: 'billboard_970x250',
    label: '970 × 250 px — Biểu ngữ lớn nổi bật',
    shortLabel: '970×250',
    width: 970,
    height: 250,
  },
  mobile_320x50: {
    id: 'mobile_320x50',
    label: '320 × 50 px — Thanh ngang Điện thoại',
    shortLabel: '320×50',
    width: 320,
    height: 50,
  },
  mobile_320x100: {
    id: 'mobile_320x100',
    label: '320 × 100 px — Biểu ngữ lớn Điện thoại',
    shortLabel: '320×100',
    width: 320,
    height: 100,
  },
  rectangle_300x250: {
    id: 'rectangle_300x250',
    label: '300 × 250 px — Khung chữ nhật trung bình',
    shortLabel: '300×250',
    width: 300,
    height: 250,
  },
  custom: {
    id: 'custom',
    label: 'Tùy chỉnh kích thước (px)',
    shortLabel: 'Tùy chỉnh',
  },
}

/**
 * Chuẩn hóa đường dẫn đích quảng cáo: chỉ chấp nhận https:// an toàn hoặc đường dẫn nội bộ /...
 * Từ chối http:// không mã hóa, javascript:, data:, // và path traversal.
 */
export function sanitizeAdTargetUrl(raw?: string | null): string {
  if (!raw || typeof raw !== 'string') return ''
  const trimmed = raw.trim()
  if (!trimmed) return ''
  if (
    trimmed.startsWith('/') &&
    !trimmed.startsWith('//') &&
    !trimmed.includes('..') &&
    !trimmed.includes('\\')
  ) {
    return sanitizeHttpUrl(trimmed, true)
  }
  const sanitized = sanitizeHttpUrl(trimmed, false)
  if (!sanitized || !/^https:\/\//i.test(sanitized)) return ''
  return sanitized
}

/**
 * Chuẩn hóa đường dẫn ảnh/video quảng cáo: chấp nhận http(s):// hoặc tệp nội bộ /media/... hoặc /images/...
 */
export function sanitizeAdMediaUrl(raw?: string | null): string {
  if (!raw || typeof raw !== 'string') return ''
  const trimmed = raw.trim()
  if (!trimmed) return ''
  if (
    (trimmed.startsWith('/media/') || trimmed.startsWith('/images/')) &&
    !trimmed.startsWith('//') &&
    !trimmed.includes('..') &&
    !trimmed.includes('\\')
  ) {
    return sanitizeHttpUrl(trimmed, true)
  }
  const sanitized = sanitizeHttpUrl(trimmed, false)
  if (!sanitized || !/^https?:\/\//i.test(sanitized)) return ''
  return sanitized
}

function formatSecondsToClock(sec: number): string {
  const safe = Math.max(0, Math.floor(Number(sec) || 0))
  const m = Math.floor(safe / 60)
  const s = safe % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

function getAlignmentFlexClass(alignment?: string): string {
  if (alignment === 'left') return 'justify-start'
  if (alignment === 'right') return 'justify-end'
  return 'justify-center'
}

interface AdLivePreviewProps {
  draft: AdFormDraft
}

const MOCK_MOVIES = [
  { title: 'Đào, Phở và Piano', tag: '4K Vietsub', year: '2024', gradient: 'from-amber-900/70 to-slate-900' },
  { title: 'Lật Mặt 7: Một Điều Ước', tag: 'FHD', year: '2024', gradient: 'from-sky-900/70 to-slate-900' },
  { title: 'Địa Đạo: Mặt Trời Trong Bóng Tối', tag: 'Chiếu Rạp', year: '2025', gradient: 'from-emerald-900/70 to-slate-900' },
  { title: 'Quỷ Cẩu', tag: 'Kinh Dị', year: '2024', gradient: 'from-rose-900/70 to-slate-900' },
]

export const AdLivePreview: React.FC<AdLivePreviewProps> = ({ draft }) => {
  const [viewport, setViewport] = useState<'desktop' | 'mobile'>('desktop')
  const [dismissed, setDismissed] = useState(false)

  // Video player ad interactive countdown state
  const isVideoPlayerSlot =
    draft.position === 'player_preroll' ||
    draft.position === 'player_midroll' ||
    draft.position === 'player_postroll'

  const skipDelay = Math.max(0, Math.floor(Number(draft.skip_delay_seconds) || 0))
  const [countdown, setCountdown] = useState<number>(skipDelay)
  const [skippedToMovie, setSkippedToMovie] = useState<boolean>(false)
  const [simRunId, setSimRunId] = useState<number>(0)

  // Reset interactive dismiss / countdown whenever key placement settings change
  useEffect(() => {
    setDismissed(false)
    setSkippedToMovie(false)
    setCountdown(skipDelay)
  }, [draft.position, skipDelay, simRunId])

  useEffect(() => {
    if (!isVideoPlayerSlot || skippedToMovie || countdown <= 0) return
    const timer = setTimeout(() => {
      setCountdown((prev) => Math.max(0, prev - 1))
    }, 1000)
    return () => clearTimeout(timer)
  }, [isVideoPlayerSlot, skippedToMovie, countdown])

  const safeMediaUrl = useMemo(() => sanitizeAdMediaUrl(draft.media_url), [draft.media_url])
  const safeTargetUrl = useMemo(() => sanitizeAdTargetUrl(draft.target_url), [draft.target_url])
  const badgeText = (draft.badge_label || '').trim() || 'Tài trợ'
  const ctaText = (draft.cta_text || '').trim() || 'Tìm hiểu thêm'
  const displayTitle = (draft.title || '').trim() || 'Tiêu đề chiến dịch quảng cáo mẫu'
  const mediaType: AdMediaType =
    draft.media_type === 'video' ||
    draft.media_type === 'animated_image' ||
    draft.media_type === 'lottie' ||
    draft.media_type === 'custom_html' ||
    draft.media_type === 'iframe' ||
    draft.media_type === 'vast_xml' ||
    draft.media_type === 'vast' ||
    draft.media_type === 'native_card' ||
    draft.media_type === 'html' ||
    draft.media_type === 'script'
      ? draft.media_type
      : 'image'

  const resolvedObjectFit: AdObjectFit =
    draft.object_fit === 'cover' || draft.object_fit === 'contain' ? draft.object_fit : 'fill'
  const objectFitClass =
    resolvedObjectFit === 'cover'
      ? 'object-cover'
      : resolvedObjectFit === 'contain'
      ? 'object-contain'
      : 'object-fill'

  // Compute simulated pixel scale inside preview frame
  // Desktop simulated viewport width = 1280px inside ~440px preview container
  // Mobile simulated viewport width = 390px inside ~228px preview container
  const previewBoxStyle = useMemo<React.CSSProperties>(() => {
    const isMobile = viewport === 'mobile'
    const simViewportPx = isMobile ? 390 : 1280
    const containerPx = isMobile ? 228 : 440
    const scale = containerPx / simViewportPx

    const preset = AD_SIZE_PRESETS[(draft.size_preset as AdSizePreset) || 'auto']
    let targetW: number | null = preset?.width ?? null
    let targetH: number | null = preset?.height ?? null

    const hasExplicitW = typeof draft.width_px === 'number' && draft.width_px > 0
    const hasExplicitH = typeof draft.height_px === 'number' && draft.height_px > 0

    if (draft.size_preset === 'custom' || hasExplicitW || hasExplicitH) {
      targetW = hasExplicitW ? draft.width_px : targetW ?? 728
      targetH = hasExplicitH ? draft.height_px : targetH ?? 90
    }

    if (draft.max_width_px && draft.max_width_px > 0) {
      targetW = targetW ? Math.min(targetW, draft.max_width_px) : draft.max_width_px
    }

    // Clamp width to simulated viewport while preserving aspect scaling
    const effectiveW = targetW ? Math.min(targetW, simViewportPx - 24) : null

    if (draft.position === 'catfish_bottom' || draft.position === 'sticky_bottom') {
      const resolvedH = hasExplicitH
        ? Math.round((targetH || 90) * (isMobile ? 0.42 : 0.34))
        : Math.max(
            34,
            Math.round(
              (isMobile ? Math.min(targetH || 56, 68) : Math.min(targetH || 90, 100)) *
                (isMobile ? 0.68 : 0.52)
            )
          )
      return {
        width: effectiveW ? `${Math.max(120, Math.round(effectiveW * scale))}px` : '100%',
        maxWidth: '100%',
        height: `${Math.max(34, resolvedH)}px`,
      }
    }

    if (draft.position === 'floating_corner') {
      const w = effectiveW ? Math.min(effectiveW, isMobile ? 180 : 320) : isMobile ? 165 : 280
      const h = hasExplicitH
        ? targetH || 165
        : targetH
        ? Math.min(targetH, isMobile ? 110 : 210)
        : isMobile
        ? 96
        : 165
      return {
        width: `${Math.max(108, Math.round(w * (isMobile ? 0.72 : 0.56)))}px`,
        height: hasExplicitH ? `${Math.max(60, Math.round(h * (isMobile ? 0.52 : 0.42)))}px` : undefined,
        minHeight: hasExplicitH ? undefined : `${Math.max(60, Math.round(h * (isMobile ? 0.72 : 0.56)))}px`,
      }
    }

    if (effectiveW || targetH) {
      return {
        width: effectiveW ? `${Math.max(110, Math.round(effectiveW * scale))}px` : '100%',
        maxWidth: '100%',
        height: targetH ? `${Math.max(34, Math.round(targetH * (isMobile ? 0.48 : 0.34)))}px` : undefined,
        minHeight: targetH ? undefined : isMobile ? '44px' : '56px',
      }
    }

    return {
      width: '100%',
      maxWidth: '100%',
      minHeight: isMobile ? '44px' : '54px',
    }
  }, [
    viewport,
    draft.size_preset,
    draft.width_px,
    draft.height_px,
    draft.max_width_px,
    draft.position,
  ])

  const dimensionLabel = useMemo(() => {
    const hasExplicitW = typeof draft.width_px === 'number' && draft.width_px > 0
    const hasExplicitH = typeof draft.height_px === 'number' && draft.height_px > 0
    if (draft.size_preset === 'custom' || hasExplicitW || hasExplicitH) {
      const w = draft.width_px || 'Tự động'
      const h = draft.height_px || 'Tự động'
      return `${w} × ${h} px`
    }
    const preset = AD_SIZE_PRESETS[(draft.size_preset as AdSizePreset) || 'auto']
    return preset ? preset.shortLabel : 'Tự động'
  }, [draft.size_preset, draft.width_px, draft.height_px])

  const isHiddenOnCurrentViewport =
    (draft.device_target === 'desktop' && viewport === 'mobile') ||
    (draft.device_target === 'mobile' && viewport === 'desktop')

  const scaledOffsetBottom = Math.min(
    42,
    Math.max(4, Math.round((Number(draft.offset_bottom_px) || 0) * (viewport === 'mobile' ? 0.45 : 0.35)))
  )

  // Shared safe creative renderer
  const renderCreativeContent = (opts?: {
    compact?: boolean
    isVideoStage?: boolean
    isNativeCard?: boolean
  }) => {
    const compact = Boolean(opts?.compact)
    const isVideoStage = Boolean(opts?.isVideoStage)
    const isNativeCard = Boolean(opts?.isNativeCard) || mediaType === 'native_card'

    if (
      (draft.animation_preset && draft.animation_preset !== 'none') ||
      draft.media_type === 'lottie' ||
      draft.media_type === 'iframe' ||
      draft.media_type === 'custom_html' ||
      draft.media_type === 'vast_xml' ||
      draft.media_type === 'vast' ||
      draft.media_type === 'animated_image'
    ) {
      return (
        <CreativeMediaRenderer
          creative={{
            title: displayTitle,
            media_type: draft.media_type,
            media_url: safeMediaUrl,
            target_url: safeTargetUrl,
            html_content: draft.html_content,
            script_url: draft.script_url,
            vast_url: draft.vast_url,
            object_fit: resolvedObjectFit,
            animation_preset: draft.animation_preset,
            custom_css_class: draft.custom_css_class,
            badge_label: badgeText,
            cta_text: ctaText,
          }}
          className="w-full h-full rounded-lg"
          showBadge={!compact}
          disableImpressionTracking={true}
          disableClickTracking={true}
          disableNavigation={true}
        />
      )
    }

    if (mediaType === 'html' || mediaType === 'script') {
      const codeSnippet = (draft.html_content || draft.script_url || draft.media_url || '').trim()
      return (
        <div className="relative w-full h-full bg-gradient-to-br from-[#171c2d] via-[#101422] to-[#080a11] overflow-hidden rounded-lg border border-amber-500/40 flex flex-col items-center justify-center p-2 text-center gap-1">
          <span className="px-1.5 py-0.5 rounded bg-amber-500/20 border border-amber-500/40 text-amber-300 text-[8px] font-bold uppercase tracking-wider">
            {mediaType === 'script' ? 'Mã Script (<script>)' : 'Mã HTML / Embed'}
          </span>
          <span className="text-[10px] font-bold text-white line-clamp-1">{displayTitle}</span>
          {codeSnippet && !compact && (
            <span className="text-[8px] font-mono text-emerald-300/90 max-w-full truncate px-2">
              {codeSnippet.slice(0, 72)}
            </span>
          )}
        </div>
      )
    }

    if (isNativeCard) {
      return (
        <div
          className={`w-full h-full flex ${
            compact ? 'flex-row items-center gap-2 p-1.5' : 'flex-col justify-between p-2.5 gap-2'
          } bg-gradient-to-br from-[#191d2e] via-[#131726] to-[#0d101b] border border-amber-500/35 rounded-lg overflow-hidden`}
        >
          <div className={`flex ${compact ? 'items-center gap-2 min-w-0 flex-1' : 'flex-col gap-1.5'}`}>
            {safeMediaUrl ? (
              <img
                src={safeMediaUrl}
                alt={displayTitle}
                className={
                  compact
                    ? `w-10 h-8 rounded ${objectFitClass} shrink-0 border border-white/10`
                    : `w-full h-20 rounded-md ${objectFitClass} border border-white/10`
                }
              />
            ) : (
              <div
                className={`${
                  compact ? 'w-9 h-7' : 'w-full h-16'
                } rounded-md bg-amber-500/10 border border-amber-500/20 flex items-center justify-center text-amber-400/70 shrink-0`}
              >
                <FaLayerGroup className={compact ? 'text-xs' : 'text-lg'} />
              </div>
            )}
            <div className="min-w-0">
              <div className="flex items-center gap-1 mb-0.5">
                <span className="px-1.5 py-0.2 rounded bg-amber-500/20 border border-amber-500/40 text-amber-300 text-[8px] font-bold uppercase tracking-wider">
                  {badgeText}
                </span>
              </div>
              <p className="text-[10px] font-bold text-white line-clamp-2 leading-tight">
                {displayTitle}
              </p>
            </div>
          </div>

          <div className="flex items-center justify-between gap-1 shrink-0">
            {safeTargetUrl ? (
              <a
                href={safeTargetUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="px-2 py-1 rounded-md bg-amber-500 hover:bg-amber-400 text-black font-black text-[9px] inline-flex items-center gap-1 transition whitespace-nowrap"
              >
                <span>{ctaText}</span>
                <FaExternalLinkAlt className="text-[7px]" />
              </a>
            ) : (
              <span className="px-2 py-1 rounded-md bg-amber-500 text-black font-black text-[9px] inline-flex items-center gap-1 whitespace-nowrap">
                <span>{ctaText}</span>
              </span>
            )}
          </div>
        </div>
      )
    }

    if (mediaType === 'video') {
      return (
        <div
          className={`relative w-full h-full overflow-hidden rounded-lg border border-amber-500/35 flex items-center justify-center ${
            resolvedObjectFit === 'contain' ? 'bg-black' : ''
          }`}
        >
          {safeMediaUrl ? (
            <video
              key={safeMediaUrl}
              src={safeMediaUrl}
              muted
              loop
              autoPlay
              playsInline
              className={`w-full h-full ${objectFitClass}`}
            />
          ) : (
            <div className="w-full h-full bg-gradient-to-br from-[#171c2d] via-[#101422] to-[#080a11] flex flex-col items-center justify-center p-2 text-center gap-1">
              <div className="w-8 h-8 rounded-full bg-amber-500/20 border border-amber-500/40 flex items-center justify-center text-amber-400">
                <FaVideo className="text-xs" />
              </div>
              <span className="text-[10px] font-bold text-gray-200 line-clamp-1">{displayTitle}</span>
              {!compact && (
                <span className="text-[8px] text-gray-400">
                  Tải lên hoặc dán đường dẫn Video MP4 (https://)
                </span>
              )}
            </div>
          )}

          {/* Badge */}
          <span className="absolute top-1.5 left-1.5 px-1.5 py-0.5 rounded bg-black/75 border border-amber-500/40 text-amber-300 text-[8px] font-bold uppercase tracking-wider">
            {badgeText}
          </span>

          {/* CTA overlay for video */}
          {!isVideoStage && (
            <span className="absolute bottom-1.5 right-1.5 px-2 py-0.5 rounded bg-amber-500 text-black font-black text-[8px] shadow">
              {ctaText}
            </span>
          )}
        </div>
      )
    }

    // Default: image banner
    return (
      <div
        className={`relative w-full h-full overflow-hidden rounded-lg border border-amber-500/35 flex items-center justify-center group ${
          resolvedObjectFit === 'contain' || !safeMediaUrl
            ? 'bg-gradient-to-r from-[#1a1f33] via-[#141827] to-[#1a1f33]'
            : ''
        }`}
      >
        {safeMediaUrl ? (
          <img
            src={safeMediaUrl}
            alt={displayTitle}
            className={`w-full h-full ${objectFitClass}`}
          />
        ) : (
          <div className="w-full h-full px-3 py-1.5 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <div className="w-7 h-7 rounded-lg bg-amber-500/15 border border-amber-500/30 flex items-center justify-center text-amber-400 shrink-0">
                <FaImage className="text-xs" />
              </div>
              <div className="min-w-0">
                <p className="text-[10px] font-extrabold text-white truncate">{displayTitle}</p>
                {!compact && (
                  <p className="text-[8px] text-gray-400 truncate">
                    Kích thước: {dimensionLabel} • Chưa chọn ảnh
                  </p>
                )}
              </div>
            </div>
            <span className="px-2 py-1 rounded-md bg-amber-500 text-black font-black text-[8px] shrink-0">
              {ctaText}
            </span>
          </div>
        )}

        {/* Sponsor badge */}
        <span className="absolute top-1 left-1 px-1.5 py-0.2 rounded bg-black/75 border border-white/15 text-amber-300 text-[8px] font-bold uppercase tracking-wider">
          {badgeText}
        </span>

        {/* CTA chip when image is present */}
        {safeMediaUrl && !compact && (
          <span className="absolute bottom-1.5 right-1.5 px-2 py-0.5 rounded bg-amber-500/95 text-black font-black text-[8px] shadow">
            {ctaText}
          </span>
        )}
      </div>
    )
  }

  // Mock Dark Cinema Top Nav
  const renderMockNavbar = () => (
    <div className="px-2.5 py-1.5 bg-[#0b0d16]/95 border-b border-white/10 flex items-center justify-between shrink-0">
      <div className="flex items-center gap-1.5">
        <span className="w-4 h-4 rounded-full bg-gradient-to-tr from-amber-500 to-yellow-300 flex items-center justify-center text-[8px] font-black text-black">
          M
        </span>
        <span className="text-[10px] font-black text-amber-300 tracking-wide">MEOPHIM</span>
      </div>
      {viewport === 'desktop' ? (
        <div className="flex items-center gap-2.5 text-[8px] text-gray-400 font-semibold">
          <span className="text-white">Trang chủ</span>
          <span>Phim lẻ</span>
          <span>Phim bộ</span>
          <span>Chiếu rạp</span>
          <span className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300">VIP</span>
        </div>
      ) : (
        <div className="flex items-center gap-1.5 text-[8px] text-gray-400">
          <span className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 font-bold">VIP</span>
          <span className="w-4 h-3 flex flex-col justify-between">
            <span className="h-0.5 bg-gray-400 rounded" />
            <span className="h-0.5 bg-gray-400 rounded" />
            <span className="h-0.5 bg-gray-400 rounded" />
          </span>
        </div>
      )}
    </div>
  )

  // Mock Hero Section (supports hero_slide / hero_takeover and hero_trigger preview)
  const renderMockHero = () => {
    const isHeroTakeover = draft.position === 'hero_slide' || draft.position === 'hero_takeover'
    const isHeroTrigger = draft.position === 'hero_trigger'

    if (isHeroTakeover) {
      return (
        <div className="mx-2.5 mt-2 rounded-lg border border-amber-500/50 relative overflow-hidden h-[112px] bg-[#0d101b]">
          {renderCreativeContent({ compact: false })}
          <span className="absolute bottom-1.5 left-2 z-20 px-1.5 py-0.5 rounded bg-black/75 border border-amber-500/40 text-[7px] font-bold text-amber-300 uppercase">
            Hero Slide / Takeover
          </span>
        </div>
      )
    }

    return (
      <div className="mx-2.5 mt-2 rounded-lg bg-gradient-to-r from-[#171c2d] via-[#121625] to-[#23192c] border border-white/10 p-2.5 relative overflow-hidden">
        <div className="relative z-10 max-w-[75%] space-y-1">
          <span className="inline-block px-1.5 py-0.2 rounded bg-amber-500/20 text-amber-300 text-[7px] font-bold uppercase">
            Phim Đề Cử Hôm Nay
          </span>
          <div className="text-[11px] font-black text-white leading-tight">
            Hành Trình Điện Ảnh 4K
          </div>
          <div className="flex items-center gap-1.5 pt-0.5">
            <span className="px-2 py-0.5 rounded-full bg-amber-500 text-black text-[8px] font-black inline-flex items-center gap-1">
              <FaPlay className="text-[6px]" /> Xem ngay
            </span>
            <span className="px-2 py-0.5 rounded-full bg-white/10 text-gray-300 text-[8px] font-semibold">
              Chi tiết
            </span>
            {isHeroTrigger && (
              <span className="px-2 py-0.5 rounded-full bg-amber-500/20 border border-amber-400/50 text-amber-300 text-[7px] font-black animate-pulse">
                ★ Hero Trigger Active
              </span>
            )}
          </div>
        </div>
      </div>
    )
  }

  // Mock Native Category Strip ("Bạn đang quan tâm gì?")
  const renderMockCategoryStrip = () => {
    const categories = ['Hành Động', 'Viễn Tưởng', 'Kinh Dị', 'Hoạt Hình']
    return (
      <div className="px-2.5 pt-2 space-y-1.5">
        <span className="text-[9px] font-extrabold text-gray-200 uppercase tracking-wider block">
          Bạn Đang Quan Tâm Gì?
        </span>
        <div className={`grid gap-1.5 ${viewport === 'mobile' ? 'grid-cols-2' : 'grid-cols-4'}`}>
          {categories.slice(0, viewport === 'mobile' ? 1 : 3).map((cat) => (
            <div
              key={cat}
              className="rounded-lg bg-[#191d2e] border border-white/10 px-2 py-2.5 text-[8px] font-bold text-gray-200 flex items-center justify-between"
            >
              <span>{cat}</span>
              <span className="text-[7px] text-gray-500">→</span>
            </div>
          ))}
          <div className="rounded-lg border border-amber-500/45 overflow-hidden min-h-[42px]">
            {renderCreativeContent({ compact: true })}
          </div>
        </div>
      </div>
    )
  }

  // Mock Sponsor Strip ("Nhà tài trợ uy tín")
  const renderMockSponsorStrip = () => (
    <div className="mx-2.5 mt-2 p-2 rounded-xl bg-white/[0.03] border border-amber-500/30 space-y-1.5">
      <div className="flex items-center gap-1.5">
        <span className="w-1.5 h-1.5 rounded-full bg-[#ff5e1a] animate-pulse" />
        <span className="text-[8px] font-black uppercase tracking-wider text-amber-300">
          Nhà Tài Trợ Uy Tín (Sponsor Strip)
        </span>
      </div>
      <div className={`grid gap-1.5 ${viewport === 'mobile' ? 'grid-cols-2' : 'grid-cols-4'}`}>
        <div className="h-11 rounded-lg overflow-hidden border border-amber-400/50 bg-black/50">
          {renderCreativeContent({ compact: true })}
        </div>
        {[1, 2, 3].slice(0, viewport === 'mobile' ? 1 : 3).map((n) => (
          <div
            key={n}
            className="h-11 rounded-lg bg-white/[0.04] border border-white/10 flex items-center justify-center text-[7px] text-gray-500 font-semibold"
          >
            Đối tác #{n + 1}
          </div>
        ))}
      </div>
    </div>
  )

  // Mock Movie Shelf (with optional native_infeed / native_card slot or poster_badge watermark)
  const renderMockMovieShelf = (includeNativeAd = false, includePosterBadge = false) => {
    const cards = viewport === 'mobile' ? MOCK_MOVIES.slice(0, 2) : MOCK_MOVIES.slice(0, 3)
    return (
      <div className="px-2.5 py-2 space-y-1.5">
        <div className="flex items-center justify-between">
          <span className="text-[9px] font-extrabold text-gray-200 uppercase tracking-wider">
            Phim Mới Cập Nhật
          </span>
          <span className="text-[8px] text-amber-400">Xem tất cả →</span>
        </div>
        <div
          className={`grid gap-2 ${
            viewport === 'mobile'
              ? 'grid-cols-2'
              : includeNativeAd
              ? 'grid-cols-4'
              : 'grid-cols-3'
          }`}
        >
          {cards.slice(0, 1).map((m) => (
            <div
              key={m.title}
              className="rounded-lg bg-[#111420] border border-white/10 overflow-hidden"
            >
              <div className={`relative h-16 bg-gradient-to-br ${m.gradient} p-1.5 flex items-end`}>
                {includePosterBadge && (
                  <span className="absolute top-1 right-1 px-1.5 py-0.5 rounded bg-amber-500 text-black text-[6px] font-black uppercase shadow flex items-center gap-0.5 max-w-[85%] truncate">
                    {safeMediaUrl && (
                      <img src={safeMediaUrl} alt="" className="w-2.5 h-2.5 rounded-sm object-cover shrink-0" />
                    )}
                    <span className="truncate">{badgeText}</span>
                  </span>
                )}
                <span className="px-1 py-0.2 rounded bg-black/70 text-[7px] text-amber-300 font-bold">
                  {m.tag}
                </span>
              </div>
              <div className="p-1.5">
                <div className="text-[8px] font-bold text-gray-200 truncate">{m.title}</div>
                <div className="text-[7px] text-gray-500">{m.year}</div>
              </div>
            </div>
          ))}

          {includeNativeAd && (
            <div className="min-h-[96px]">{renderCreativeContent({ isNativeCard: true })}</div>
          )}

          {cards.slice(1).map((m) => (
            <div
              key={m.title}
              className="rounded-lg bg-[#111420] border border-white/10 overflow-hidden"
            >
              <div className={`relative h-16 bg-gradient-to-br ${m.gradient} p-1.5 flex items-end`}>
                {includePosterBadge && (
                  <span className="absolute top-1 right-1 px-1.5 py-0.5 rounded bg-amber-500 text-black text-[6px] font-black uppercase shadow flex items-center gap-0.5 max-w-[85%] truncate">
                    {safeMediaUrl && (
                      <img src={safeMediaUrl} alt="" className="w-2.5 h-2.5 rounded-sm object-cover shrink-0" />
                    )}
                    <span className="truncate">{badgeText}</span>
                  </span>
                )}
                <span className="px-1 py-0.2 rounded bg-black/70 text-[7px] text-amber-300 font-bold">
                  {m.tag}
                </span>
              </div>
              <div className="p-1.5">
                <div className="text-[8px] font-bold text-gray-200 truncate">{m.title}</div>
                <div className="text-[7px] text-gray-500">{m.year}</div>
              </div>
            </div>
          ))}
        </div>
      </div>
    )
  }

  // Mock Video Player Stage for player_* and watch_below_player positions
  const renderMockVideoPlayerScene = () => {
    const isPause = draft.position === 'player_pause'
    const isOverlay = draft.position === 'player_overlay'
    const isMidroll = draft.position === 'player_midroll'
    const isPostroll = draft.position === 'player_postroll'
    const isBelow = draft.position === 'watch_below_player' || draft.position === 'next_ep_card'

    return (
      <div className="px-2.5 py-2 space-y-2">
        {/* Movie breadcrumb */}
        <div className="flex items-center justify-between text-[8px] text-gray-400">
          <span className="truncate font-semibold text-gray-300">
            Trang chủ / Phim Bộ / Tập 1 — Full HD Vietsub
          </span>
          <span className="px-1.5 py-0.2 rounded bg-white/10 text-amber-300 font-bold shrink-0">
            Server VIP #1
          </span>
        </div>

        {/* 16:9 Cinema Video Player */}
        <div className="relative w-full aspect-video rounded-xl overflow-hidden bg-black border border-white/15 shadow-inner">
          {/* Underlying Movie Background */}
          <div className="absolute inset-0 bg-gradient-to-br from-[#111829] via-[#090d16] to-[#1a1324] flex flex-col items-center justify-center">
            <FaFilm className="text-white/15 text-3xl mb-1" />
            <span className="text-[9px] text-gray-400 font-semibold">
              {isVideoPlayerSlot && skippedToMovie
                ? 'Đang phát nội dung phim chính...'
                : isPause
                ? 'Trình phát đang Tạm dừng (Pause)'
                : isPostroll
                ? 'Tập phim vừa kết thúc'
                : 'Khung trình phát phim 16:9'}
            </span>
            {isVideoPlayerSlot && skippedToMovie && (
              <button
                type="button"
                onClick={() => setSimRunId((n) => n + 1)}
                className="mt-2 px-2.5 py-1 rounded-lg bg-amber-500 hover:bg-amber-400 text-black font-black text-[9px] inline-flex items-center gap-1 transition cursor-pointer"
              >
                <FaRedo className="text-[8px]" />
                <span>Phát lại mô phỏng quảng cáo</span>
              </button>
            )}
          </div>

          {/* PRE-ROLL / MID-ROLL / POST-ROLL AD OVERLAY */}
          {isVideoPlayerSlot && !skippedToMovie && (
            <div className="absolute inset-0 z-20 bg-black/95 flex flex-col">
              <div className="flex-1 relative overflow-hidden">
                {renderCreativeContent({ isVideoStage: true })}

                {/* Midroll / Postroll context pill */}
                {(isMidroll || isPostroll) && (
                  <div className="absolute top-1.5 right-1.5 px-2 py-0.5 rounded bg-black/75 border border-white/15 text-[8px] text-gray-200 font-semibold">
                    {isMidroll
                      ? `Mốc giữa phim: ${formatSecondsToClock(draft.midroll_at_seconds)}`
                      : 'Phát sau khi kết thúc phim'}
                  </div>
                )}

                {/* Bottom Action Strip inside Player Ad */}
                <div className="absolute bottom-2 inset-x-2 flex items-center justify-between gap-2">
                  {safeTargetUrl ? (
                    <a
                      href={safeTargetUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="px-2.5 py-1 rounded-lg bg-amber-500 hover:bg-amber-400 text-black font-black text-[9px] inline-flex items-center gap-1 shadow-lg transition"
                    >
                      <span>{ctaText}</span>
                      <FaExternalLinkAlt className="text-[7px]" />
                    </a>
                  ) : (
                    <span className="px-2.5 py-1 rounded-lg bg-amber-500 text-black font-black text-[9px] shadow-lg">
                      {ctaText}
                    </span>
                  )}

                  {/* Interactive Live Skip Countdown Button */}
                  {skipDelay === 0 ? (
                    <button
                      type="button"
                      onClick={() => setSkippedToMovie(true)}
                      className="px-2.5 py-1 rounded-lg bg-white/95 hover:bg-white text-black font-black text-[9px] shadow-lg transition cursor-pointer"
                    >
                      Bỏ qua ngay →
                    </button>
                  ) : countdown > 0 ? (
                    <span className="px-2.5 py-1 rounded-lg bg-black/80 border border-white/25 text-white font-bold text-[9px] tabular-nums">
                      Bỏ qua sau {countdown}s
                    </span>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setSkippedToMovie(true)}
                      className="px-2.5 py-1 rounded-lg bg-white/95 hover:bg-white text-black font-black text-[9px] shadow-lg transition cursor-pointer"
                    >
                      Bỏ qua quảng cáo →
                    </button>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* PLAYER PAUSE AD */}
          {isPause && !dismissed && (
            <div className="absolute inset-0 z-20 bg-black/65 backdrop-blur-[2px] flex items-center justify-center p-3">
              <div className="relative w-full max-w-[230px] rounded-xl bg-[#10131e]/95 border border-amber-500/40 shadow-2xl p-2 space-y-1.5">
                <button
                  type="button"
                  onClick={() => setDismissed(true)}
                  aria-label="Đóng quảng cáo tạm dừng"
                  className="absolute -top-2 -right-2 w-5 h-5 rounded-full bg-gray-900 border border-white/25 text-gray-300 hover:text-white flex items-center justify-center text-[9px] cursor-pointer shadow"
                >
                  <FaTimes />
                </button>
                <div className="h-24">{renderCreativeContent({ compact: false })}</div>
              </div>
            </div>
          )}

          {/* PLAYER OVERLAY AD (Bottom bar inside player) */}
          {isOverlay && !dismissed && (
            <div
              className={`absolute bottom-7 inset-x-2 z-20 flex ${getAlignmentFlexClass(
                draft.alignment
              )}`}
            >
              <div
                className="relative"
                style={{
                  width: previewBoxStyle.width,
                  maxWidth: '94%',
                  height: viewport === 'mobile' ? '36px' : '44px',
                }}
              >
                <button
                  type="button"
                  onClick={() => setDismissed(true)}
                  aria-label="Đóng banner trong trình phát"
                  className="absolute -top-2 -right-2 z-30 w-4 h-4 rounded-full bg-black/90 border border-white/30 text-white flex items-center justify-center text-[8px] cursor-pointer"
                >
                  <FaTimes />
                </button>
                {renderCreativeContent({ compact: true })}
              </div>
            </div>
          )}

          {/* Mock Player Controls Bar */}
          {(!isVideoPlayerSlot || skippedToMovie) && (
            <div className="absolute bottom-0 inset-x-0 z-10 px-2.5 py-1.5 bg-gradient-to-t from-black/90 to-transparent space-y-1">
              {/* Timeline with Midroll indicator */}
              <div className="relative h-1 bg-white/20 rounded-full overflow-hidden">
                <div className="h-full w-1/3 bg-amber-500 rounded-full" />
                {isMidroll && (
                  <span
                    className="absolute top-0 bottom-0 w-1.5 bg-yellow-300 rounded-full"
                    style={{ left: '52%' }}
                    title={`Mốc giữa phim: ${formatSecondsToClock(draft.midroll_at_seconds)}`}
                  />
                )}
              </div>
              <div className="flex items-center justify-between text-[8px] text-gray-300">
                <div className="flex items-center gap-2">
                  {isPause ? <FaPlay className="text-amber-400" /> : <FaPause />}
                  <FaVolumeUp />
                  <span className="font-mono">12:04 / 45:00</span>
                </div>
                <FaExpand />
              </div>
            </div>
          )}
        </div>

        {/* Episode Picker Strip */}
        <div className="flex items-center gap-1.5 flex-wrap">
          {['Tập 1', 'Tập 2', 'Tập 3', 'Tập 4'].map((ep, idx) => (
            <span
              key={ep}
              className={`px-2 py-0.5 rounded text-[8px] font-bold border ${
                idx === 0
                  ? 'bg-amber-500 text-black border-amber-400'
                  : 'bg-[#121521] text-gray-400 border-white/10'
              }`}
            >
              {ep}
            </span>
          ))}
        </div>

        {/* WATCH BELOW PLAYER SLOT */}
        {isBelow && (
          <div className={`w-full flex pt-1 ${getAlignmentFlexClass(draft.alignment)}`}>
            <div style={previewBoxStyle}>{renderCreativeContent({ compact: viewport === 'mobile' })}</div>
          </div>
        )}
      </div>
    )
  }

  const isWatchContext =
    isVideoPlayerSlot ||
    draft.position === 'player_pause' ||
    draft.position === 'player_overlay' ||
    draft.position === 'watch_below_player' ||
    draft.position === 'next_ep_card'

  const isCatfishOrSticky =
    draft.position === 'catfish_bottom' || draft.position === 'sticky_bottom'
  const isStickyTop = draft.position === 'sticky_top'
  const isStickyLeft = draft.position === 'sticky_left'
  const isStickyRight = draft.position === 'sticky_right'
  const isFloatingCorner = draft.position === 'floating_corner'
  const isPopup =
    draft.position === 'popup_overlay' ||
    draft.position === 'popup' ||
    draft.position === 'interstitial' ||
    draft.position === 'hero_trigger'
  const isPopunder = draft.position === 'popunder'
  const isHeaderBanner = draft.position === 'header_banner' || draft.position === 'banner'
  const isFooterBanner = draft.position === 'footer_banner' || draft.position === 'footer'
  const isSidebarBanner = draft.position === 'sidebar_banner' || draft.position === 'sidebar'
  const isNativeInfeed = draft.position === 'native_infeed' || draft.position === 'native_card'
  const isNativeCategory = draft.position === 'native_category'
  const isSponsorStrip = draft.position === 'sponsor_strip'
  const isPosterBadge = draft.position === 'poster_badge' || draft.position === 'poster_watermark'

  return (
    <div className="rounded-3xl bg-[#0c0e17] border border-amber-500/25 p-4 space-y-3.5 shadow-2xl">
      {/* Header + Viewport Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-gray-800">
        <div>
          <h4 className="text-xs font-black text-white uppercase tracking-wider flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
            <span>Xem Trước Trực Tiếp</span>
          </h4>
          <p className="text-[11px] text-gray-400 mt-0.5">
            Cập nhật tức thì theo kích thước, căn lề & vị trí bạn chọn
          </p>
        </div>

        <div className="flex items-center p-1 rounded-xl bg-gray-950 border border-gray-800">
          <button
            type="button"
            onClick={() => setViewport('desktop')}
            className={`px-2.5 py-1.5 rounded-lg text-[11px] font-bold flex items-center gap-1.5 transition cursor-pointer ${
              viewport === 'desktop'
                ? 'bg-amber-500 text-black shadow'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <FaDesktop />
            <span>Máy tính (16:9)</span>
          </button>
          <button
            type="button"
            onClick={() => setViewport('mobile')}
            className={`px-2.5 py-1.5 rounded-lg text-[11px] font-bold flex items-center gap-1.5 transition cursor-pointer ${
              viewport === 'mobile'
                ? 'bg-amber-500 text-black shadow'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <FaMobileAlt />
            <span>Điện thoại (9:16)</span>
          </button>
        </div>
      </div>

      {/* Device target mismatch notice */}
      {isHiddenOnCurrentViewport && (
        <div className="p-2.5 rounded-xl bg-amber-500/10 border border-amber-500/35 text-[11px] text-amber-200 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <FaInfoCircle className="text-amber-400 shrink-0" />
            <span>
              Quảng cáo đang chỉ định hiển thị trên{' '}
              <strong>{draft.device_target === 'desktop' ? 'Máy tính' : 'Điện thoại'}</strong> (sẽ tự
              ẩn trên khung xem hiện tại).
            </span>
          </div>
          <button
            type="button"
            onClick={() =>
              setViewport(draft.device_target === 'desktop' ? 'desktop' : 'mobile')
            }
            className="px-2 py-1 rounded-lg bg-amber-500 text-black font-bold text-[10px] shrink-0 cursor-pointer"
          >
            Chuyển khung
          </button>
        </div>
      )}

      {/* Interactive Mockup Canvas */}
      <div className="flex justify-center py-1">
        <div
          className={`relative rounded-2xl bg-[#070910] border-2 border-gray-800 shadow-2xl overflow-hidden flex flex-col transition-all duration-300 ${
            viewport === 'desktop'
              ? 'w-full aspect-video min-h-[300px]'
              : 'w-[250px] aspect-[9/16] min-h-[430px]'
          }`}
        >
          {/* Browser / Phone Status Bar */}
          <div className="px-3 py-1.5 bg-[#05060b] border-b border-white/10 flex items-center justify-between shrink-0">
            <div className="flex items-center gap-1">
              <span className="w-2 h-2 rounded-full bg-rose-500/70" />
              <span className="w-2 h-2 rounded-full bg-amber-500/70" />
              <span className="w-2 h-2 rounded-full bg-emerald-500/70" />
            </div>
            <div className="px-2.5 py-0.5 rounded-full bg-white/[0.06] text-[8px] font-mono text-gray-400 truncate max-w-[160px]">
              {isWatchContext ? 'meophim.vip/movie/phim-hot' : 'meophim.vip/phimhay'}
            </div>
            <span className="text-[8px] font-mono text-gray-500">
              {viewport === 'desktop' ? '16:9' : '9:16'}
            </span>
          </div>

          {/* Scrollable Page Mock Content */}
          <div className="relative flex-1 overflow-y-auto overflow-x-hidden flex flex-col justify-between bg-[#080a12]">
            {/* STICKY TOP OVERLAY BAR */}
            {isStickyTop && !dismissed && (
              <div className="sticky top-0 z-30 px-2.5 py-1.5 bg-[#0c0e17]/95 border-b border-amber-500/40 flex items-center justify-between gap-2 shadow-lg">
                <div className="flex-1 min-w-0 h-9 overflow-hidden">
                  {renderCreativeContent({ compact: true })}
                </div>
                {draft.allow_close !== false && (
                  <button
                    type="button"
                    onClick={() => setDismissed(true)}
                    aria-label="Đóng thanh dính đỉnh trang"
                    className="w-4 h-4 rounded-full bg-white/10 hover:bg-rose-600 text-white flex items-center justify-center text-[8px] shrink-0 cursor-pointer"
                  >
                    <FaTimes />
                  </button>
                )}
              </div>
            )}

            <div className={`flex-1 ${(isStickyLeft || isStickyRight) && viewport === 'desktop' ? (isStickyLeft ? 'pl-16' : 'pr-16') : ''}`}>
              {/* HEADER BANNER: Above Navbar & Hero */}
              {isHeaderBanner && (
                <div
                  className={`px-2.5 pt-2 pb-1.5 bg-[#0a0c15] border-b border-white/5 flex ${getAlignmentFlexClass(
                    draft.alignment
                  )}`}
                >
                  <div style={previewBoxStyle}>
                    {renderCreativeContent({ compact: viewport === 'mobile' })}
                  </div>
                </div>
              )}

              {renderMockNavbar()}

              {isWatchContext ? (
                renderMockVideoPlayerScene()
              ) : (
                <>
                  {renderMockHero()}
                  {isNativeCategory && renderMockCategoryStrip()}
                  {isSponsorStrip && renderMockSponsorStrip()}
                  {renderMockMovieShelf(isNativeInfeed, isPosterBadge)}

                  {/* Sidebar banner placement visual */}
                  {isSidebarBanner && (
                    <div className={`px-2.5 pb-2 flex ${getAlignmentFlexClass(draft.alignment)}`}>
                      <div style={previewBoxStyle}>{renderCreativeContent()}</div>
                    </div>
                  )}
                </>
              )}

              {/* POPUNDER SIMULATION CARD */}
              {isPopunder && (
                <div className="mx-2.5 my-2 p-2.5 rounded-xl bg-amber-500/10 border border-amber-500/35 space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="text-[9px] font-black text-amber-300 uppercase">
                      Mô Phỏng Tab Nền (Popunder)
                    </span>
                    <span className="px-1.5 py-0.2 rounded bg-black/50 text-[8px] text-gray-300 font-mono">
                      {draft.frequency_cap_per_session > 0
                        ? `Tối đa ${draft.frequency_cap_per_session} lần/phiên`
                        : 'Chưa giới hạn phiên'}
                    </span>
                  </div>
                  <p className="text-[9px] text-gray-300 leading-relaxed">
                    Mở trang đích trong tab mới khi người xem chạm lần đầu vào trang phim.
                  </p>
                  <div className="text-[8px] font-mono text-amber-400 truncate">
                    Đích: {safeTargetUrl || 'Chưa cấu hình URL https:// hợp lệ'}
                  </div>
                </div>
              )}
            </div>

            {/* FOOTER BANNER: Bottom of page */}
            {isFooterBanner && (
              <div
                className={`px-2.5 py-2 bg-[#0a0c15] border-t border-white/10 flex ${getAlignmentFlexClass(
                  draft.alignment
                )}`}
              >
                <div style={previewBoxStyle}>
                  {renderCreativeContent({ compact: viewport === 'mobile' })}
                </div>
              </div>
            )}

            {/* STICKY LEFT / STICKY RIGHT SKYSCRAPER SIDEBAR */}
            {(isStickyLeft || isStickyRight) && !dismissed && (
              viewport === 'desktop' ? (
                <div
                  className={`absolute top-12 bottom-8 z-30 w-14 p-1 flex flex-col ${
                    isStickyLeft ? 'left-1' : 'right-1'
                  }`}
                >
                  <div className="relative flex-1 rounded-lg overflow-hidden border border-amber-500/50 bg-[#121523] shadow-2xl">
                    {draft.allow_close !== false && (
                      <button
                        type="button"
                        onClick={() => setDismissed(true)}
                        aria-label="Đóng banner dọc"
                        className="absolute top-0.5 right-0.5 z-40 w-4 h-4 rounded-full bg-black/85 hover:bg-rose-600 text-white flex items-center justify-center text-[7px] cursor-pointer"
                      >
                        <FaTimes />
                      </button>
                    )}
                    {renderCreativeContent({ compact: true })}
                  </div>
                </div>
              ) : (
                <div className="mx-2 mb-2 px-2 py-1.5 rounded-lg bg-amber-500/10 border border-amber-500/30 text-[8px] text-amber-200 text-center">
                  Banner dính lề {isStickyLeft ? 'trái' : 'phải'} tự động ẩn trên Điện thoại để tối ưu không gian xem.
                </div>
              )
            )}

            {/* Mock Site Footer */}
            <div className="px-2.5 py-2 bg-[#05060b] border-t border-white/5 flex items-center justify-between text-[7px] text-gray-500 shrink-0">
              <span>© MeoPhim — Rạp Chiếu Phim Trực Tuyến</span>
              <span>Điều khoản • Bảo mật</span>
            </div>

            {/* CATFISH BOTTOM / STICKY BOTTOM OVERLAY */}
            {isCatfishOrSticky && !dismissed && (
              <div
                className={`absolute inset-x-2 z-30 flex pointer-events-auto ${getAlignmentFlexClass(
                  draft.alignment
                )}`}
                style={{ bottom: `${scaledOffsetBottom}px` }}
              >
                <div className="relative" style={previewBoxStyle}>
                  <button
                    type="button"
                    onClick={() => setDismissed(true)}
                    aria-label="Đóng thanh dính đáy"
                    className="absolute -top-2 -right-2 z-40 w-5 h-5 rounded-full bg-gray-900 border border-white/30 text-white hover:bg-rose-600 flex items-center justify-center text-[9px] shadow cursor-pointer transition"
                  >
                    <FaTimes />
                  </button>
                  {renderCreativeContent({ compact: true })}
                </div>
              </div>
            )}

            {/* FLOATING CORNER OVERLAY */}
            {isFloatingCorner && !dismissed && (
              <div
                className="absolute z-30 pointer-events-auto"
                style={{
                  bottom: `${scaledOffsetBottom}px`,
                  ...(draft.corner_position === 'bottom_left' ? { left: '8px' } : { right: '8px' }),
                }}
              >
                <div className="relative shadow-2xl" style={previewBoxStyle}>
                  <button
                    type="button"
                    onClick={() => setDismissed(true)}
                    aria-label="Đóng thẻ góc màn hình"
                    className="absolute -top-2 -right-2 z-40 w-5 h-5 rounded-full bg-gray-900 border border-white/30 text-white hover:bg-rose-600 flex items-center justify-center text-[9px] shadow cursor-pointer transition"
                  >
                    <FaTimes />
                  </button>
                  {renderCreativeContent({ compact: viewport === 'mobile' })}
                </div>
              </div>
            )}

            {/* POPUP OVERLAY MODAL */}
            {isPopup && !dismissed && (
              <div className="absolute inset-0 z-30 bg-black/75 backdrop-blur-[2px] flex items-center justify-center p-4">
                <div className="relative w-full max-w-[260px] rounded-2xl bg-[#111522] border border-amber-500/45 p-2.5 shadow-2xl space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-300 text-[8px] font-bold uppercase">
                      {badgeText}
                    </span>
                    <button
                      type="button"
                      onClick={() => setDismissed(true)}
                      aria-label="Đóng hộp thoại quảng cáo"
                      className="w-5 h-5 rounded-full bg-white/10 hover:bg-rose-500 text-gray-200 hover:text-white flex items-center justify-center text-[9px] transition cursor-pointer"
                    >
                      <FaTimes />
                    </button>
                  </div>
                  <div className="h-28">{renderCreativeContent({ compact: false })}</div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Preview Interactive Controls & Spec Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-gray-800/80 text-[11px]">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="px-2 py-0.5 rounded-lg bg-gray-900 border border-gray-800 text-gray-300 font-semibold">
            Kích thước: <strong className="text-amber-300">{dimensionLabel}</strong>
          </span>
          {draft.hide_for_vip && (
            <span className="px-2 py-0.5 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-300 font-semibold inline-flex items-center gap-1">
              <FaCrown className="text-[10px]" />
              <span>Ẩn với VIP</span>
            </span>
          )}
          <span
            className={`px-2 py-0.5 rounded-lg border font-semibold inline-flex items-center gap-1 ${
              !draft.target_url.trim()
                ? 'bg-gray-900 border-gray-800 text-gray-400'
                : safeTargetUrl
                ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-300'
                : 'bg-rose-500/10 border-rose-500/35 text-rose-300'
            }`}
          >
            <FaShieldAlt className="text-[10px]" />
            <span>
              {!draft.target_url.trim()
                ? 'Chưa nhập link đích'
                : safeTargetUrl
                ? 'Link HTTPS an toàn'
                : 'Link đích chưa hợp lệ'}
            </span>
          </span>
        </div>

        <div className="flex items-center gap-1.5">
          {dismissed && (
            <button
              type="button"
              onClick={() => setDismissed(false)}
              className="px-2.5 py-1 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 border border-amber-500/40 text-amber-300 font-bold text-[10px] inline-flex items-center gap-1 cursor-pointer transition"
            >
              <FaRedo className="text-[9px]" />
              <span>Hiện lại quảng cáo</span>
            </button>
          )}
          {isVideoPlayerSlot && (
            <button
              type="button"
              onClick={() => setSimRunId((n) => n + 1)}
              className="px-2.5 py-1 rounded-lg bg-white/10 hover:bg-white/15 border border-white/15 text-gray-200 font-bold text-[10px] inline-flex items-center gap-1 cursor-pointer transition"
            >
              <FaRedo className="text-[9px]" />
              <span>Chạy lại đếm ngược</span>
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

export default AdLivePreview
