import React, { useState, useEffect, useRef, useMemo, useCallback } from 'react'
import api, { extractApiError } from 'utils/api'
import { PopunderButtonConfigs, useSiteConfig } from 'utils/SiteConfigContext'
import { POPUNDER_BUTTON_DEFINITIONS, PopunderButtonKey } from 'utils/popunderTrigger'
import { useAds } from 'contexts/AdContext'
import {
  AdLivePreview,
  AdFormDraft,
  AdPosition,
  AdMediaType,
  AdDeviceTarget,
  AdSizePreset,
  AdAlignment,
  AdCornerPosition,
  AdObjectFit,
  AD_SIZE_PRESETS,
  sanitizeAdTargetUrl,
  sanitizeAdMediaUrl,
} from './AdLivePreview'
import { VipPromoBannerEditor } from './VipPromoBannerEditor'
import {
  FaBullhorn,
  FaCrown,
  FaPlus,
  FaEdit,
  FaTrash,
  FaEye,
  FaMousePointer,
  FaChartLine,
  FaSyncAlt,
  FaUpload,
  FaTimes,
  FaCheckCircle,
  FaExclamationTriangle,
  FaDesktop,
  FaMobileAlt,
  FaGlobe,
  FaAlignLeft,
  FaAlignCenter,
  FaAlignRight,
  FaClock,
  FaCalendarAlt,
  FaShieldAlt,
  FaSearch,
  FaSave,
  FaImage,
  FaVideo,
  FaFilm,
  FaPlay,
  FaLayerGroup,
  FaCode,
  FaExternalLinkAlt,
  FaSpinner,
} from 'react-icons/fa'

export interface AdvertisementRecord {
  _id: string
  title: string
  placement?: string
  position: string
  media_type: string
  media_url?: string | null
  target_url?: string | null
  html_content?: string | null
  script_url?: string | null
  vast_url?: string | null
  skip_delay_seconds?: number | null
  midroll_at_seconds?: number | null
  hide_for_vip?: boolean
  target_device?: string | null
  device_target?: string | null
  size_preset?: string | null
  width_px?: number | null
  height_px?: number | null
  max_width_px?: number | null
  object_fit?: 'fill' | 'cover' | 'contain' | string | null
  alignment?: string | null
  corner_position?: string | null
  offset_bottom_px?: number | null
  cta_text?: string | null
  badge_label?: string | null
  priority?: number | null
  start_at?: string | null
  end_at?: string | null
  frequency_cap_per_session?: number | null
  frequency_capping_minutes?: number | null
  cooldown_minutes?: number | null
  exclude_paths?: string | null
  animation_preset?: string | null
  custom_css_class?: string | null
  open_in_new_tab?: boolean
  allow_close?: boolean
  is_active: boolean
  impressions?: number
  clicks?: number
  createdAt?: string
}

interface PlacementOption {
  value: AdPosition
  label: string
  shortLabel: string
  guidance: string
  recommendedPreset: AdSizePreset
  group: 'page' | 'floating' | 'player'
}

const PLACEMENT_OPTIONS: PlacementOption[] = [
  {
    value: 'header_banner',
    label: 'Banner đầu trang',
    shortLabel: 'Đầu trang',
    guidance: 'Khuyên dùng 728×90 trên Máy tính, 320×50 trên Điện thoại. Hiển thị nổi bật ngay đầu trang chủ.',
    recommendedPreset: 'leaderboard_728x90',
    group: 'page',
  },
  {
    value: 'footer_banner',
    label: 'Banner chân trang',
    shortLabel: 'Chân trang',
    guidance: 'Khuyên dùng 728×90 hoặc 970×250. Nằm gọn cuối trang, không che nội dung danh sách phim.',
    recommendedPreset: 'leaderboard_728x90',
    group: 'page',
  },
  {
    value: 'native_infeed',
    label: 'Thẻ quảng cáo tự nhiên giữa kệ phim',
    shortLabel: 'Giữa kệ phim',
    guidance: 'Hòa hợp trực quan vào lưới phim trang chủ, hiển thị mượt mà với nhãn Tài trợ rõ ràng.',
    recommendedPreset: 'auto',
    group: 'page',
  },
  {
    value: 'watch_below_player',
    label: 'Banner dưới trình phát phim',
    shortLabel: 'Dưới trình phát',
    guidance: 'Đặt ngay bên dưới khung xem phim & thanh chọn tập — khu vực người xem tập trung ánh nhìn.',
    recommendedPreset: 'leaderboard_728x90',
    group: 'player',
  },
  {
    value: 'catfish_bottom',
    label: 'Thanh dính đáy màn hình (Catfish)',
    shortLabel: 'Dính đáy Catfish',
    guidance: 'Tự thu gọn chiều cao trên điện thoại và luôn có nút đóng × để không che nút điều hướng.',
    recommendedPreset: 'leaderboard_728x90',
    group: 'floating',
  },
  {
    value: 'floating_corner',
    label: 'Thẻ nổi góc màn hình',
    shortLabel: 'Góc màn hình',
    guidance: 'Ghim nhẹ ở góc dưới trái hoặc phải, tôn trọng khoảng cách đáy (px) và nút đóng 1 chạm.',
    recommendedPreset: 'rectangle_300x250',
    group: 'floating',
  },
  {
    value: 'sticky_bottom',
    label: 'Thanh nổi chân trang tinh gọn',
    shortLabel: 'Thanh nổi đáy',
    guidance: 'Thanh nổi mảnh ở cuối màn hình, phù hợp thông báo ưu đãi ngắn gọn kèm nút hành động.',
    recommendedPreset: 'mobile_320x50',
    group: 'floating',
  },
  {
    value: 'popup_overlay',
    label: 'Hộp thoại nổi giữa màn hình (Popup)',
    shortLabel: 'Hộp thoại nổi',
    guidance: 'Nên đặt Giới hạn số lần/phiên (1–2 lần) và Thời gian nghỉ để không gây khó chịu cho người xem.',
    recommendedPreset: 'rectangle_300x250',
    group: 'floating',
  },
  {
    value: 'popunder',
    label: 'Mở trang nền khi tương tác (Popunder)',
    shortLabel: 'Trang nền',
    guidance: 'Mở đường dẫn đích ở tab mới khi người dùng tương tác. Nên bật giới hạn tần suất theo phiên.',
    recommendedPreset: 'auto',
    group: 'floating',
  },
  {
    value: 'player_preroll',
    label: 'Video trước phim (Pre-roll)',
    shortLabel: 'Trước phim',
    guidance: 'Phát trước khi vào phim, hỗ trợ đếm ngược bỏ qua (đặt 0 giây để cho phép bỏ qua ngay).',
    recommendedPreset: 'auto',
    group: 'player',
  },
  {
    value: 'player_midroll',
    label: 'Video giữa phim (Mid-roll)',
    shortLabel: 'Giữa phim',
    guidance: 'Chèn quảng cáo tại mốc giây chỉ định giữa tập phim (VD: 600 giây = phút thứ 10).',
    recommendedPreset: 'auto',
    group: 'player',
  },
  {
    value: 'player_postroll',
    label: 'Video sau phim (Post-roll)',
    shortLabel: 'Sau phim',
    guidance: 'Hiển thị sau khi người xem kết thúc tập phim, giữ trọn mạch cảm xúc khi đang xem.',
    recommendedPreset: 'auto',
    group: 'player',
  },
  {
    value: 'player_pause',
    label: 'Thẻ khi tạm dừng phim (Pause)',
    shortLabel: 'Khi tạm dừng',
    guidance: 'Chỉ xuất hiện tinh tế giữa trình phát khi người xem bấm Tạm dừng, ẩn ngay khi xem tiếp.',
    recommendedPreset: 'rectangle_300x250',
    group: 'player',
  },
  {
    value: 'player_overlay',
    label: 'Banner nổi đáy trình phát',
    shortLabel: 'Đáy trình phát',
    guidance: 'Banner nhỏ nằm sát đáy khung video kèm nút đóng ×, không làm gián đoạn quá trình phát phim.',
    recommendedPreset: 'leaderboard_728x90',
    group: 'player',
  },
  {
    value: 'sticky_top',
    label: 'Thanh dính đỉnh trang (Sticky Top Banner)',
    shortLabel: 'Dính đỉnh trang',
    guidance: 'Thanh thông báo ghim sát mép trên cùng website, có thể bật nút đóng và hẹn giờ.',
    recommendedPreset: 'leaderboard_728x90',
    group: 'floating',
  },
  {
    value: 'sticky_left',
    label: 'Thanh dính lề trái (Desktop Skyscraper)',
    shortLabel: 'Dính lề trái',
    guidance: 'Banner dọc 140x600 hoặc 160x600 cố định sát mép trái màn hình máy tính (xl trở lên).',
    recommendedPreset: 'custom',
    group: 'floating',
  },
  {
    value: 'sticky_right',
    label: 'Thanh dính lề phải (Desktop Skyscraper)',
    shortLabel: 'Dính lề phải',
    guidance: 'Banner dọc cố định sát mép phải màn hình máy tính desktop, tự ẩn trên mobile.',
    recommendedPreset: 'custom',
    group: 'floating',
  },
  {
    value: 'native_category',
    label: 'Thẻ danh mục tự nhiên ("Bạn đang quan tâm gì?")',
    shortLabel: 'Thẻ danh mục',
    guidance: 'Chèn thẻ tài trợ hòa nhập tự nhiên vào danh sách chủ đề yêu thích trang chủ.',
    recommendedPreset: 'auto',
    group: 'page',
  },
  {
    value: 'sponsor_strip',
    label: 'Dải nhà tài trợ uy tín (Sponsor Strip)',
    shortLabel: 'Nhà tài trợ',
    guidance: 'Dải logo nhà tài trợ uy tín đặt dưới hàng danh mục chủ đề, hỗ trợ hiệu ứng viền phát sáng.',
    recommendedPreset: 'auto',
    group: 'page',
  },
  {
    value: 'hero_trigger',
    label: 'Popup khi chọn phim nổi bật (Hero Trigger)',
    shortLabel: 'Hero Trigger',
    guidance: 'Tự động mở modal tài trợ khi người dùng chuyển thumbnail phim trên banner chính (kèm giãn cách phút).',
    recommendedPreset: 'rectangle_300x250',
    group: 'floating',
  },
  {
    value: 'hero_slide',
    label: 'Slide tài trợ trong banner nổi bật (Hero Slide)',
    shortLabel: 'Hero Slide',
    guidance: 'Một trong các slide xoay vòng của banner nổi bật Top Movie trang chủ.',
    recommendedPreset: 'billboard_970x250',
    group: 'page',
  },
  {
    value: 'poster_badge',
    label: 'Huy hiệu / Watermark trên Poster phim',
    shortLabel: 'Huy hiệu Poster',
    guidance: 'Gắn huy hiệu nhà tài trợ ở góc thẻ phim trên toàn trang web.',
    recommendedPreset: 'auto',
    group: 'page',
  },
]

const LEGACY_POSITION_LABELS: Record<string, string> = {
  next_ep_card: 'Banner dưới trình phát (Chuyển tập)',
  sidebar_banner: 'Banner cột bên',
  interstitial: 'Hộp thoại chuyển cảnh',
  poster_watermark: 'Huy hiệu / Watermark trên Poster phim',
  banner: 'Banner đầu trang',
  footer: 'Banner chân trang',
  sidebar: 'Banner cột bên',
  popup: 'Hộp thoại nổi giữa màn hình',
}

const SUPPORTED_AD_MEDIA_TYPES = new Set<string>([
  'image',
  'animated_image',
  'video',
  'lottie',
  'custom_html',
  'iframe',
  'vast_xml',
  'native_card',
  'html',
  'script',
  'vast',
])

const normalizeAnimationPreset = (raw?: string | null): string => {
  const val = String(raw || 'none').trim().toLowerCase()
  switch (val) {
    case 'ad-glow-pulse':
    case 'glow_pulse':
      return 'glow_pulse'
    case 'ad-shimmer':
    case 'shimmer':
      return 'shimmer'
    case 'ad-shake':
    case 'shake':
      return 'shake'
    case 'ad-hover-zoom':
    case 'hover_zoom':
      return 'hover_zoom'
    case 'custom_css':
      return 'custom_css'
    default:
      return 'none'
  }
}

const DEFAULT_EXCLUDE_PATHS = '/login,/register,/profile,/mralex'

const createEmptyDraft = (): AdFormDraft => ({
  title: '',
  position: 'header_banner',
  media_type: 'image',
  media_url: '',
  target_url: '',
  html_content: '',
  script_url: '',
  vast_url: '',
  skip_delay_seconds: 5,
  midroll_at_seconds: 600,
  hide_for_vip: true,
  device_target: 'all',
  size_preset: 'leaderboard_728x90',
  width_px: null,
  height_px: null,
  max_width_px: null,
  object_fit: 'contain',
  alignment: 'center',
  corner_position: 'bottom_right',
  offset_bottom_px: 16,
  cta_text: 'Tìm hiểu thêm',
  badge_label: 'Tài trợ',
  priority: 50,
  start_at: '',
  end_at: '',
  frequency_cap_per_session: 0,
  cooldown_minutes: 0,
  frequency_capping_minutes: 0,
  exclude_paths: DEFAULT_EXCLUDE_PATHS,
  is_active: true,
  animation_preset: 'none',
  custom_css_class: '',
  open_in_new_tab: true,
  allow_close: true,
})

function isoToDatetimeLocal(iso?: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(
    d.getHours()
  )}:${pad(d.getMinutes())}`
}

function datetimeLocalToIso(val?: string | null): string | null {
  if (!val || !val.trim()) return null
  const d = new Date(val)
  if (Number.isNaN(d.getTime())) return null
  return d.toISOString()
}

function formatClock(seconds: number): string {
  const safe = Math.max(0, Math.floor(Number(seconds) || 0))
  const m = Math.floor(safe / 60)
  const s = safe % 60
  return `${m} phút ${String(s).padStart(2, '0')} giây`
}

function getScheduleStatus(startAt?: string | null, endAt?: string | null): {
  label: string
  tone: 'emerald' | 'amber' | 'rose' | 'slate'
} {
  const now = Date.now()
  const startMs = startAt ? new Date(startAt).getTime() : null
  const endMs = endAt ? new Date(endAt).getTime() : null
  if (!startMs && !endMs) {
    return { label: 'Luôn chạy', tone: 'slate' }
  }
  if (startMs && !Number.isNaN(startMs) && now < startMs) {
    return { label: 'Chờ đến lịch', tone: 'amber' }
  }
  if (endMs && !Number.isNaN(endMs) && now > endMs) {
    return { label: 'Đã hết hạn', tone: 'rose' }
  }
  return { label: 'Đang trong lịch', tone: 'emerald' }
}

function getPositionLabel(pos: string): string {
  const found = PLACEMENT_OPTIONS.find((p) => p.value === pos)
  if (found) return found.label
  return LEGACY_POSITION_LABELS[pos] || pos
}

function getMediaTypeLabel(mt: string): string {
  switch (String(mt || '').trim().toLowerCase()) {
    case 'image':
      return 'Hình ảnh'
    case 'animated_image':
      return 'Ảnh động GIF/WebP'
    case 'video':
      return 'Video MP4/WebM'
    case 'lottie':
      return 'Lottie JSON'
    case 'native_card':
      return 'Thẻ tự nhiên'
    case 'custom_html':
      return 'HTML Tùy chỉnh'
    case 'html':
      return 'Mã HTML / Embed'
    case 'iframe':
      return 'Iframe Sandbox'
    case 'vast_xml':
    case 'vast':
      return 'VAST XML'
    case 'script':
      return 'Mã Script'
    default:
      return mt || 'Chưa xác định'
  }
}

const buildDefaultPopunderButtonConfigs = (
  raw?: unknown
): PopunderButtonConfigs => {
  let parsedObj: Record<string, any> = {}
  if (typeof raw === 'string') {
    try {
      const parsed = JSON.parse(raw)
      if (parsed && typeof parsed === 'object') parsedObj = parsed
    } catch {
      parsedObj = {}
    }
  } else if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    parsedObj = raw as Record<string, any>
  }
  const result: PopunderButtonConfigs = {}
  for (const def of POPUNDER_BUTTON_DEFINITIONS) {
    const existing = parsedObj[def.key]
    result[def.key] = {
      enabled: Boolean(existing?.enabled),
      url: typeof existing?.url === 'string' ? existing.url : '',
      cooldown_sec:
        existing?.cooldown_sec !== undefined && Number.isFinite(Number(existing.cooldown_sec))
          ? Math.max(0, Math.floor(Number(existing.cooldown_sec)))
          : 0,
    }
  }
  return result
}

export type AdPlacementGroupFilter = 'page' | 'player' | 'video' | 'popup'

const PLACEMENT_GROUP_POSITIONS: Record<AdPlacementGroupFilter, Set<string>> = {
  page: new Set([
    'header_banner',
    'footer_banner',
    'native_infeed',
    'native_category',
    'sponsor_strip',
    'hero_slide',
    'poster_badge',
    'sticky_top',
    'sticky_left',
    'sticky_right',
    'catfish_bottom',
    'floating_corner',
    'sticky_bottom',
    'banner',
    'footer',
    'sidebar',
    'sidebar_banner',
    'poster_watermark',
  ]),
  player: new Set(['player_pause', 'player_overlay', 'watch_below_player', 'next_ep_card']),
  video: new Set(['player_preroll', 'player_midroll', 'player_postroll']),
  popup: new Set(['popup_overlay', 'popunder', 'hero_trigger', 'popup', 'interstitial']),
}

export interface AdsManagerModuleProps {
  initialSubTab?: 'ads' | 'vip_promo' | 'popunder_10'
  onSubTabChange?: (tab: 'ads' | 'vip_promo' | 'popunder_10') => void
  placementGroup?: AdPlacementGroupFilter
}

export const AdsManagerModule: React.FC<AdsManagerModuleProps> = ({
  initialSubTab = 'ads',
  onSubTabChange,
  placementGroup,
}) => {
  const { config: siteConfig, refreshConfig } = useSiteConfig()
  const { refreshAds } = useAds()
  const [moduleTab, setModuleTab] = useState<'ads' | 'vip_promo' | 'popunder_10'>(initialSubTab)
  const [ads, setAds] = useState<AdvertisementRecord[]>([])
  const [loadingList, setLoadingList] = useState(true)
  const [toast, setToast] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)

  // Master Switch
  const [masterSwitch, setMasterSwitch] = useState({
    enabled: true,
    hide_for_vip: true,
  })
  const [savingMaster, setSavingMaster] = useState(false)

  // Popunder 10-Button High-CTR Settings
  const [popunderEnabled, setPopunderEnabled] = useState<boolean>(
    siteConfig.popunder_enabled !== false
  )
  const [popunderFreqPerDay, setPopunderFreqPerDay] = useState<number>(
    Math.max(1, Number(siteConfig.popunder_frequency_per_day) || 3)
  )
  const [popunderDelaySec, setPopunderDelaySec] = useState<number>(
    Math.max(0, Number(siteConfig.popunder_delay_sec) || 10)
  )
  const [popunderButtonConfigs, setPopunderButtonConfigs] = useState<PopunderButtonConfigs>(() =>
    buildDefaultPopunderButtonConfigs(siteConfig.popunder_button_configs)
  )
  const [savingPopunderConfig, setSavingPopunderConfig] = useState(false)

  // Filters
  const [searchQuery, setSearchQuery] = useState('')
  const [positionFilter, setPositionFilter] = useState('all')
  const [deviceFilter, setDeviceFilter] = useState<'all' | 'desktop' | 'mobile'>('all')
  const [statusFilter, setStatusFilter] = useState<'all' | 'active' | 'inactive'>('all')

  // Visual Builder Drawer / Panel
  const [builderOpen, setBuilderOpen] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [legacyMediaNotice, setLegacyMediaNotice] = useState(false)
  const [draft, setDraft] = useState<AdFormDraft>(createEmptyDraft())
  const [savingAd, setSavingAd] = useState(false)
  const [uploadingMedia, setUploadingMedia] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    setModuleTab(initialSubTab)
  }, [initialSubTab])

  const handleSwitchModuleTab = (next: 'ads' | 'vip_promo' | 'popunder_10') => {
    setModuleTab(next)
    onSubTabChange?.(next)
  }

  const showToast = useCallback((type: 'ok' | 'err', text: string) => {
    setToast({ type, text })
  }, [])

  useEffect(() => {
    if (!toast) return
    const timer = setTimeout(() => setToast(null), 4500)
    return () => clearTimeout(timer)
  }, [toast])

  const fetchAds = useCallback(async () => {
    setLoadingList(true)
    try {
      const res = await api.get('/api/admin-suite/ads/manage/')
      const list = Array.isArray(res.data)
        ? res.data
        : Array.isArray(res.data?.results)
        ? res.data.results
        : []
      setAds(list)
    } catch (err: any) {
      showToast('err', extractApiError(err) || 'Không thể tải danh sách quảng cáo.')
    } finally {
      setLoadingList(false)
    }
  }, [showToast])

  const fetchMasterSwitch = useCallback(async () => {
    try {
      const res = await api.get('/api/admin-suite/ads/manage/master/')
      if (res.data) {
        setMasterSwitch({
          enabled: res.data.enabled !== false,
          hide_for_vip: res.data.hide_for_vip !== false,
        })
      }
    } catch {
      // keep defaults
    }
  }, [])

  const fetchPopunderSettings = useCallback(async () => {
    try {
      const res = await api.get('/api/admin-suite/settings/')
      if (res.data && typeof res.data === 'object') {
        const d = res.data
        if (d.popunder_enabled !== undefined) {
          setPopunderEnabled(
            typeof d.popunder_enabled === 'string'
              ? !['false', '0', 'no', 'off'].includes(d.popunder_enabled.trim().toLowerCase())
              : Boolean(d.popunder_enabled)
          )
        }
        if (d.popunder_frequency_per_day !== undefined) {
          const f = Number(d.popunder_frequency_per_day)
          if (Number.isFinite(f) && f > 0) setPopunderFreqPerDay(Math.floor(f))
        }
        if (d.popunder_delay_sec !== undefined) {
          const dl = Number(d.popunder_delay_sec)
          if (Number.isFinite(dl) && dl >= 0) setPopunderDelaySec(Math.floor(dl))
        }
        if (d.popunder_button_configs !== undefined) {
          setPopunderButtonConfigs(buildDefaultPopunderButtonConfigs(d.popunder_button_configs))
        }
      }
    } catch {
      // keep SiteConfigContext defaults
    }
  }, [])

  useEffect(() => {
    fetchAds()
    fetchMasterSwitch()
    fetchPopunderSettings()
  }, [fetchAds, fetchMasterSwitch, fetchPopunderSettings])

  const handleSavePopunderConfig = async (e?: React.FormEvent) => {
    e?.preventDefault()
    setSavingPopunderConfig(true)
    try {
      // Validate custom URLs per button if entered
      const cleanedConfigs: PopunderButtonConfigs = {}
      for (const def of POPUNDER_BUTTON_DEFINITIONS) {
        const rule = popunderButtonConfigs[def.key] || { enabled: false, url: '', cooldown_sec: 0 }
        const rawUrl = (rule.url || '').trim()
        let safeRuleUrl = ''
        if (rawUrl) {
          safeRuleUrl = sanitizeAdTargetUrl(rawUrl)
          if (!safeRuleUrl) {
            showToast(
              'err',
              `Link đích cho "${def.label}" không hợp lệ (chỉ chấp nhận https:// hoặc /...).`
            )
            setSavingPopunderConfig(false)
            return
          }
        }
        cleanedConfigs[def.key] = {
          enabled: Boolean(rule.enabled),
          url: safeRuleUrl,
          cooldown_sec: Math.max(0, Math.floor(Number(rule.cooldown_sec) || 0)),
        }
      }

      const payload = {
        popunder_enabled: Boolean(popunderEnabled),
        popunder_frequency_per_day: Math.max(1, Math.min(50, Math.floor(Number(popunderFreqPerDay) || 3))),
        popunder_delay_sec: Math.max(0, Math.min(300, Math.floor(Number(popunderDelaySec) || 0))),
        popunder_button_configs: cleanedConfigs,
      }
      await api.post('/api/admin-suite/settings/save/', payload)
      setPopunderButtonConfigs(cleanedConfigs)
      await refreshConfig()
      refreshAds()
      showToast('ok', 'Đã lưu cấu hình Popunder 10 Nút Tương Tác & đồng bộ hệ thống!')
    } catch (err: any) {
      showToast('err', extractApiError(err) || 'Không thể lưu cấu hình Popunder.')
    } finally {
      setSavingPopunderConfig(false)
    }
  }

  const handleToggleMaster = async (field: 'enabled' | 'hide_for_vip', value: boolean) => {
    setSavingMaster(true)
    const previous = masterSwitch
    const updated = { ...masterSwitch, [field]: value }
    setMasterSwitch(updated)
    try {
      await api.post('/api/admin-suite/ads/manage/master/', updated)
      showToast(
        'ok',
        field === 'enabled'
          ? value
            ? 'Đã bật hệ thống quảng cáo toàn trang!'
            : 'Đã tạm tắt toàn bộ quảng cáo trên website!'
          : value
          ? 'Đã bật tự động miễn quảng cáo cho hội viên VIP!'
          : 'Đã tắt chế độ miễn quảng cáo cho hội viên VIP!'
      )
    } catch (err: any) {
      setMasterSwitch(previous)
      showToast('err', extractApiError(err) || 'Không thể lưu cấu hình công tắc tổng.')
    } finally {
      setSavingMaster(false)
    }
  }

  const allowedPositionsSet = useMemo(
    () => (placementGroup ? PLACEMENT_GROUP_POSITIONS[placementGroup] : null),
    [placementGroup]
  )

  const visiblePlacementOptions = useMemo(() => {
    if (!allowedPositionsSet) return PLACEMENT_OPTIONS
    return PLACEMENT_OPTIONS.filter((opt) => allowedPositionsSet.has(opt.value))
  }, [allowedPositionsSet])

  useEffect(() => {
    setPositionFilter('all')
  }, [placementGroup])

  const openCreateBuilder = () => {
    setEditingId(null)
    setLegacyMediaNotice(false)
    setFormError(null)
    const baseDraft = createEmptyDraft()
    const firstOpt = visiblePlacementOptions[0]
    if (placementGroup && firstOpt) {
      baseDraft.position = firstOpt.value
      baseDraft.size_preset = firstOpt.recommendedPreset
      if (placementGroup === 'video') {
        baseDraft.media_type = 'video'
      }
    }
    setDraft(baseDraft)
    setBuilderOpen(true)
  }

  const openEditBuilder = (ad: AdvertisementRecord) => {
    setEditingId(ad._id)
    setFormError(null)
    const rawMt = String(ad.media_type || 'image').trim().toLowerCase()
    const isKnownMediaType = SUPPORTED_AD_MEDIA_TYPES.has(rawMt)
    setLegacyMediaNotice(!isKnownMediaType)

    const resolvedPlacement = ad.placement || ad.position || 'header_banner'
    const normalizedPosition =
      resolvedPlacement === 'poster_watermark' ? 'poster_badge' : resolvedPlacement
    const resolvedDevice = (ad.target_device || ad.device_target || 'all') as AdDeviceTarget
    const resolvedFreqCapMin = Math.max(
      0,
      Number(ad.frequency_capping_minutes ?? ad.cooldown_minutes ?? 0) || 0
    )
    const isCodeType = rawMt === 'html' || rawMt === 'custom_html' || rawMt === 'script'
    const isVastType = rawMt === 'vast_xml' || rawMt === 'vast'
    const hasCustomDims =
      (ad.width_px !== null && ad.width_px !== undefined && Number(ad.width_px) > 0) ||
      (ad.height_px !== null && ad.height_px !== undefined && Number(ad.height_px) > 0)
    const resolvedSizePreset: AdSizePreset = hasCustomDims
      ? 'custom'
      : ((ad.size_preset as AdSizePreset) || 'auto')
    const rawFit = String(ad.object_fit || 'fill').trim().toLowerCase()
    const resolvedObjectFit: AdObjectFit =
      rawFit === 'cover' || rawFit === 'contain' ? rawFit : 'fill'

    setDraft({
      title: ad.title || '',
      position: normalizedPosition,
      media_type: isKnownMediaType ? (rawMt as AdMediaType) : 'image',
      media_url: ad.media_url || ad.vast_url || '',
      target_url: ad.target_url || '',
      html_content:
        ad.html_content ||
        (isCodeType && ad.media_url && /<[a-z][\s\S]*>/i.test(ad.media_url)
          ? ad.media_url
          : ''),
      script_url:
        ad.script_url ||
        (isCodeType && ad.media_url && !/<[a-z][\s\S]*>/i.test(ad.media_url)
          ? ad.media_url
          : ''),
      vast_url: ad.vast_url || (isVastType ? ad.media_url || '' : ''),
      skip_delay_seconds:
        ad.skip_delay_seconds !== undefined && ad.skip_delay_seconds !== null
          ? Number(ad.skip_delay_seconds)
          : 5,
      midroll_at_seconds:
        ad.midroll_at_seconds !== undefined && ad.midroll_at_seconds !== null
          ? Number(ad.midroll_at_seconds)
          : 600,
      hide_for_vip: ad.hide_for_vip !== false,
      device_target: resolvedDevice,
      size_preset: resolvedSizePreset,
      width_px: ad.width_px !== null && ad.width_px !== undefined ? Number(ad.width_px) : null,
      height_px: ad.height_px !== null && ad.height_px !== undefined ? Number(ad.height_px) : null,
      max_width_px:
        ad.max_width_px !== null && ad.max_width_px !== undefined ? Number(ad.max_width_px) : null,
      object_fit: resolvedObjectFit,
      alignment: (ad.alignment as AdAlignment) || 'center',
      corner_position: (ad.corner_position as AdCornerPosition) || 'bottom_right',
      offset_bottom_px:
        ad.offset_bottom_px !== undefined && ad.offset_bottom_px !== null
          ? Number(ad.offset_bottom_px)
          : 16,
      cta_text: ad.cta_text || '',
      badge_label: ad.badge_label || 'Tài trợ',
      priority: ad.priority !== undefined && ad.priority !== null ? Number(ad.priority) : 50,
      start_at: isoToDatetimeLocal(ad.start_at),
      end_at: isoToDatetimeLocal(ad.end_at),
      frequency_cap_per_session: Number(ad.frequency_cap_per_session) || 0,
      cooldown_minutes: resolvedFreqCapMin,
      frequency_capping_minutes: resolvedFreqCapMin,
      exclude_paths: ad.exclude_paths ?? DEFAULT_EXCLUDE_PATHS,
      is_active: ad.is_active !== false,
      animation_preset: normalizeAnimationPreset(ad.animation_preset),
      custom_css_class: ad.custom_css_class || '',
      open_in_new_tab: ad.open_in_new_tab !== false,
      allow_close: ad.allow_close !== false,
    })
    setBuilderOpen(true)
  }

  const handleUploadMediaFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return

    const isVideoUpload = draft.media_type === 'video'
    const isLottieUpload = draft.media_type === 'lottie'
    setUploadingMedia(true)
    setFormError(null)
    try {
      const fd = new FormData()
      fd.append('file', file)
      fd.append('folder', 'ads')
      // Always upload ad creatives (images, animated GIF/WebP, MP4/WebM videos, Lottie JSON)
      // to public ad media storage (/media/ads/... or /media/assets/...), never /media/private_uploads/.
      const res = await api.post('/api/admin-suite/media/upload-image/', fd)
      const uploadedUrl: string = typeof res.data?.url === 'string' ? res.data.url.trim() : ''

      if (uploadedUrl) {
        setDraft((prev) => ({ ...prev, media_url: uploadedUrl }))
        showToast(
          'ok',
          isVideoUpload
            ? 'Đã tải video quảng cáo lên kho lưu trữ công khai!'
            : isLottieUpload
            ? 'Đã tải tệp Lottie JSON quảng cáo lên máy chủ!'
            : 'Đã tải ảnh quảng cáo lên máy chủ!'
        )
      } else {
        setFormError('Máy chủ không trả về đường dẫn tệp sau khi tải lên.')
      }
    } catch (err: any) {
      setFormError(extractApiError(err) || 'Lỗi khi tải tệp lên máy chủ.')
    } finally {
      setUploadingMedia(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const handleSaveAd = async (e: React.FormEvent) => {
    e.preventDefault()
    setFormError(null)

    const cleanTitle = draft.title.trim()
    if (!cleanTitle) {
      setFormError('Vui lòng nhập tiêu đề chiến dịch quảng cáo.')
      return
    }

    const rawTarget = draft.target_url.trim()
    let safeTarget = ''
    if (rawTarget) {
      safeTarget = sanitizeAdTargetUrl(rawTarget)
      if (!safeTarget) {
        setFormError(
          'Đường dẫn đích phải bắt đầu bằng https:// hoặc đường dẫn nội bộ /... hợp lệ (không chấp nhận http://, javascript: hoặc liên kết không an toàn).'
        )
        return
      }
    }

    const rawMediaType = String(draft.media_type || 'image').trim().toLowerCase()
    const safeMediaType: AdMediaType = SUPPORTED_AD_MEDIA_TYPES.has(rawMediaType)
      ? (rawMediaType as AdMediaType)
      : 'image'

    const isCodeMedia =
      safeMediaType === 'html' || safeMediaType === 'custom_html' || safeMediaType === 'script'
    const isVastMedia = safeMediaType === 'vast_xml' || safeMediaType === 'vast'
    const cleanHtmlContent = (draft.html_content || '').trim()
    const rawScriptUrl = (draft.script_url || '').trim()
    let safeScriptUrl = ''
    if (rawScriptUrl) {
      safeScriptUrl = sanitizeAdMediaUrl(rawScriptUrl)
      if (!safeScriptUrl) {
        setFormError('Đường dẫn Script URL phải bắt đầu bằng https://, http:// hoặc /media/...')
        return
      }
    }

    const rawMedia = draft.media_url.trim()
    const rawVast = (draft.vast_url || '').trim()
    let safeMedia = ''
    let safeVastUrl = ''
    if (isVastMedia) {
      const effectiveVast = rawVast || rawMedia
      if (!effectiveVast) {
        setFormError('Vui lòng nhập đường dẫn VAST XML Tag (https://...).')
        return
      }
      safeVastUrl = sanitizeAdMediaUrl(effectiveVast)
      if (!safeVastUrl) {
        setFormError('Đường dẫn VAST XML phải bắt đầu bằng https://, http:// hoặc /media/...')
        return
      }
      safeMedia = safeVastUrl
    } else if (isCodeMedia) {
      if (rawMedia && !/<[a-z][\s\S]*>/i.test(rawMedia)) {
        safeMedia = sanitizeAdMediaUrl(rawMedia)
      }
      if (!cleanHtmlContent && !safeScriptUrl && !safeMedia) {
        setFormError('Vui lòng nhập Mã HTML / <script> hoặc đường dẫn Script URL hợp lệ.')
        return
      }
      if (!safeMedia && safeScriptUrl) {
        safeMedia = safeScriptUrl
      }
    } else if (rawMedia) {
      safeMedia = sanitizeAdMediaUrl(rawMedia)
      if (!safeMedia) {
        setFormError(
          'Đường dẫn media phải bắt đầu bằng https://, http:// hoặc là tệp tải trực tiếp (/media/... hoặc /images/...).'
        )
        return
      }
    } else if (
      safeMediaType !== 'native_card' &&
      safeMediaType !== 'iframe' &&
      draft.position !== 'popunder'
    ) {
      setFormError('Vui lòng tải media trực tiếp hoặc dán đường dẫn https:// cho quảng cáo.')
      return
    } else if (safeMediaType === 'iframe' && !safeTarget) {
      setFormError('Vui lòng nhập URL Iframe (media_url) hoặc Đường dẫn đích (target_url) hợp lệ.')
      return
    }

    const midrollSec = Math.max(0, Math.floor(Number(draft.midroll_at_seconds) || 0))
    if (draft.position === 'player_midroll' && midrollSec > 0 && midrollSec < 5) {
      setFormError('Mốc chèn quảng cáo giữa phim (Mid-roll) phải là 0 (tắt) hoặc tối thiểu 5 giây.')
      return
    }

    if (draft.start_at && draft.end_at) {
      const startMs = new Date(draft.start_at).getTime()
      const endMs = new Date(draft.end_at).getTime()
      if (!Number.isNaN(startMs) && !Number.isNaN(endMs) && endMs <= startMs) {
        setFormError('Thời điểm kết thúc lịch chạy phải sau thời điểm bắt đầu.')
        return
      }
    }

    const canonicalDevice = draft.device_target || 'all'
    const canonicalFreqCapMinutes = Math.max(
      0,
      Math.min(10080, Math.floor(Number(draft.frequency_capping_minutes ?? draft.cooldown_minutes) || 0))
    )
    const clampDim = (val: unknown): number | null => {
      if (val === null || val === undefined || val === '') return null
      const num = Number(val)
      if (!Number.isFinite(num) || num <= 0) return null
      return Math.min(4096, Math.max(1, Math.floor(num)))
    }
    const resolvedWidthPx = clampDim(draft.width_px)
    const resolvedHeightPx = clampDim(draft.height_px)
    const resolvedMaxWidthPx = clampDim(draft.max_width_px)
    const resolvedObjectFit: AdObjectFit =
      draft.object_fit === 'cover' || draft.object_fit === 'contain' ? draft.object_fit : 'fill'

    const isCustomPreset =
      draft.size_preset === 'custom' || (!draft.size_preset && (resolvedWidthPx || resolvedHeightPx))
    const resolvedSizePreset = isCustomPreset
      ? 'custom'
      : (draft.size_preset as AdSizePreset) || (resolvedWidthPx || resolvedHeightPx ? 'custom' : 'auto')

    const payload = {
      title: cleanTitle,
      placement: draft.position,
      position: draft.position,
      media_type: safeMediaType,
      media_url: safeMedia,
      target_url: safeTarget,
      html_content: isCodeMedia ? cleanHtmlContent : '',
      script_url: isCodeMedia ? safeScriptUrl : '',
      vast_url: isVastMedia ? safeVastUrl : '',
      skip_delay_seconds: Math.max(0, Math.min(60, Math.floor(Number(draft.skip_delay_seconds) || 0))),
      midroll_at_seconds: draft.position === 'player_midroll' ? midrollSec : 0,
      hide_for_vip: Boolean(draft.hide_for_vip),
      target_device: canonicalDevice,
      device_target: canonicalDevice,
      size_preset: resolvedSizePreset,
      width_px: resolvedWidthPx,
      height_px: resolvedHeightPx,
      max_width_px: resolvedMaxWidthPx,
      object_fit: resolvedObjectFit,
      alignment: draft.alignment || 'center',
      corner_position: draft.corner_position || 'bottom_right',
      offset_bottom_px: Math.max(0, Math.min(300, Math.floor(Number(draft.offset_bottom_px) || 0))),
      cta_text: draft.cta_text.trim().slice(0, 80),
      badge_label: (draft.badge_label.trim() || 'Tài trợ').slice(0, 40),
      priority: Math.max(1, Math.min(100, Math.floor(Number(draft.priority) || 50))),
      start_at: datetimeLocalToIso(draft.start_at),
      end_at: datetimeLocalToIso(draft.end_at),
      frequency_cap_per_session: Math.max(
        0,
        Math.min(100, Math.floor(Number(draft.frequency_cap_per_session) || 0))
      ),
      frequency_capping_minutes: canonicalFreqCapMinutes,
      cooldown_minutes: canonicalFreqCapMinutes,
      exclude_paths: draft.exclude_paths.trim(),
      is_active: Boolean(draft.is_active),
      animation_preset: normalizeAnimationPreset(draft.animation_preset),
      custom_css_class: draft.custom_css_class?.trim() || '',
      open_in_new_tab: Boolean(draft.open_in_new_tab),
      allow_close: Boolean(draft.allow_close),
    }

    setSavingAd(true)
    try {
      if (editingId) {
        await api.put(`/api/admin-suite/ads/manage/${editingId}/update/`, payload)
        showToast('ok', `Đã cập nhật chiến dịch "${cleanTitle}" thành công!`)
      } else {
        await api.post('/api/admin-suite/ads/manage/create/', payload)
        showToast('ok', `Đã tạo mới chiến dịch "${cleanTitle}" thành công!`)
      }
      setBuilderOpen(false)
      setEditingId(null)
      await fetchAds()
      refreshAds()
    } catch (err: any) {
      setFormError(extractApiError(err) || 'Không thể lưu chiến dịch quảng cáo.')
    } finally {
      setSavingAd(false)
    }
  }

  const handleToggleActive = async (ad: AdvertisementRecord) => {
    const nextState = !ad.is_active
    setAds((prev) =>
      prev.map((item) => (item._id === ad._id ? { ...item, is_active: nextState } : item))
    )
    try {
      await api.patch(`/api/admin-suite/ads/manage/${ad._id}/update/`, {
        is_active: nextState,
      })
      showToast(
        'ok',
        nextState
          ? `Đã bật hiển thị "${ad.title}".`
          : `Đã tạm tắt "${ad.title}".`
      )
    } catch (err: any) {
      setAds((prev) =>
        prev.map((item) => (item._id === ad._id ? { ...item, is_active: ad.is_active } : item))
      )
      showToast('err', extractApiError(err) || 'Không thể đổi trạng thái quảng cáo.')
    }
  }

  const handleDeleteAd = async (ad: AdvertisementRecord) => {
    if (!window.confirm(`Bạn có chắc muốn xóa vĩnh viễn quảng cáo "${ad.title}"?`)) return
    try {
      await api.delete(`/api/admin-suite/ads/manage/${ad._id}/delete/`)
      showToast('ok', `Đã xóa chiến dịch "${ad.title}".`)
      if (editingId === ad._id) {
        setBuilderOpen(false)
        setEditingId(null)
      }
      await fetchAds()
    } catch (err: any) {
      showToast('err', extractApiError(err) || 'Không thể xóa chiến dịch quảng cáo.')
    }
  }

  const filteredAds = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    return ads.filter((ad) => {
      if (allowedPositionsSet) {
        const pos = String(ad.placement || ad.position || '')
        if (!allowedPositionsSet.has(pos)) return false
      }
      if (q && !String(ad.title || '').toLowerCase().includes(q)) return false
      if (positionFilter !== 'all' && ad.position !== positionFilter) return false
      if (deviceFilter !== 'all' && (ad.device_target || 'all') !== deviceFilter) return false
      if (statusFilter === 'active' && !ad.is_active) return false
      if (statusFilter === 'inactive' && ad.is_active) return false
      return true
    })
  }, [ads, allowedPositionsSet, searchQuery, positionFilter, deviceFilter, statusFilter])

  // Real KPIs strictly from database counters (NO fake CTR!)
  const kpiSourceAds = placementGroup ? filteredAds : ads
  const kpiStats = useMemo(() => {
    let totalImpressions = 0
    let totalClicks = 0
    let activeCount = 0
    for (const ad of kpiSourceAds) {
      totalImpressions += Math.max(0, Number(ad.impressions) || 0)
      totalClicks += Math.max(0, Number(ad.clicks) || 0)
      if (ad.is_active) activeCount += 1
    }
    const realCtr = totalImpressions > 0 ? (totalClicks / totalImpressions) * 100 : 0
    return {
      totalImpressions,
      totalClicks,
      realCtr: realCtr.toFixed(2),
      activeCount,
      totalCount: kpiSourceAds.length,
    }
  }, [kpiSourceAds])

  const selectedPlacementMeta = useMemo(
    () => PLACEMENT_OPTIONS.find((p) => p.value === draft.position),
    [draft.position]
  )

  const isPlayerPosition =
    draft.position === 'player_preroll' ||
    draft.position === 'player_midroll' ||
    draft.position === 'player_postroll' ||
    draft.position === 'player_pause' ||
    draft.position === 'player_overlay'

  const isSkipDelayRelevant =
    draft.position === 'player_preroll' ||
    draft.position === 'player_midroll' ||
    draft.position === 'player_postroll'

  const isFloatingOffsetRelevant =
    draft.position === 'floating_corner' ||
    draft.position === 'catfish_bottom' ||
    draft.position === 'sticky_bottom'

  const targetUrlInvalid =
    Boolean(draft.target_url.trim()) && !sanitizeAdTargetUrl(draft.target_url)
  const isCodeDraft =
    draft.media_type === 'html' ||
    draft.media_type === 'custom_html' ||
    draft.media_type === 'script'
  const isVastDraft = draft.media_type === 'vast_xml' || draft.media_type === 'vast'
  const mediaUrlInvalid = isCodeDraft
    ? Boolean(draft.script_url?.trim()) && !sanitizeAdMediaUrl(draft.script_url)
    : isVastDraft
    ? Boolean((draft.vast_url || draft.media_url).trim()) &&
      !sanitizeAdMediaUrl(draft.vast_url || draft.media_url)
    : Boolean(draft.media_url.trim()) && !sanitizeAdMediaUrl(draft.media_url)

  const enabledButtonsCount = POPUNDER_BUTTON_DEFINITIONS.filter(
    (def) => popunderButtonConfigs[def.key]?.enabled
  ).length

  return (
    <div className="space-y-6">
      {/* TOP MODULE HEADER WITH 3 CLEAN TABS */}
      <div className="p-5 sm:p-6 rounded-3xl bg-[#0d101b] border border-amber-500/25 shadow-2xl flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div className="flex items-center gap-3.5">
          <div className="w-12 h-12 rounded-2xl bg-gradient-to-tr from-amber-500 to-yellow-300 text-black flex items-center justify-center shadow-lg shadow-amber-500/25 shrink-0">
            <FaBullhorn className="text-xl" />
          </div>
          <div>
            <h2 className="text-lg sm:text-xl font-black text-white tracking-tight">
              Trung Tâm Quảng Cáo & Khuyến Mãi VIP
            </h2>
            <p className="text-xs text-gray-400 mt-0.5">
              Thiết lập vị trí hiển thị, kích thước tùy chỉnh, popunder 10 nút tương tác, lịch chạy & xem trước trực tiếp.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center p-1.5 rounded-2xl bg-gray-950 border border-gray-800 w-fit shrink-0 gap-1">
          <button
            type="button"
            onClick={() => handleSwitchModuleTab('ads')}
            className={`px-4 py-2 rounded-xl text-xs font-extrabold flex items-center gap-2 transition cursor-pointer ${
              moduleTab === 'ads'
                ? 'bg-gradient-to-r from-amber-500 to-amber-600 text-black shadow-md shadow-amber-500/25'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <FaBullhorn />
            <span>Quản Lý Quảng Cáo</span>
            <span
              className={`px-1.5 py-0.2 rounded-full text-[10px] font-mono ${
                moduleTab === 'ads' ? 'bg-black/20 text-black' : 'bg-white/10 text-gray-300'
              }`}
            >
              {kpiStats.totalCount}
            </span>
          </button>

          <button
            type="button"
            onClick={() => handleSwitchModuleTab('popunder_10')}
            className={`px-4 py-2 rounded-xl text-xs font-extrabold flex items-center gap-2 transition cursor-pointer ${
              moduleTab === 'popunder_10'
                ? 'bg-gradient-to-r from-amber-500 to-amber-600 text-black shadow-md shadow-amber-500/25'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <FaMousePointer />
            <span>Popunder 10 Nút</span>
            <span
              className={`px-1.5 py-0.2 rounded-full text-[10px] font-mono ${
                moduleTab === 'popunder_10' ? 'bg-black/20 text-black' : 'bg-white/10 text-amber-300'
              }`}
            >
              {enabledButtonsCount}/10
            </span>
          </button>

          <button
            type="button"
            onClick={() => handleSwitchModuleTab('vip_promo')}
            className={`px-4 py-2 rounded-xl text-xs font-extrabold flex items-center gap-2 transition cursor-pointer ${
              moduleTab === 'vip_promo'
                ? 'bg-gradient-to-r from-amber-500 to-amber-600 text-black shadow-md shadow-amber-500/25'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <FaCrown />
            <span>Banner Khuyến Mãi VIP</span>
          </button>
        </div>
      </div>

      {/* TOAST FEEDBACK */}
      {toast && (
        <div
          className={`p-4 rounded-2xl text-xs font-bold flex items-center justify-between gap-3 border shadow-lg ${
            toast.type === 'ok'
              ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
              : 'bg-rose-500/15 border-rose-500/40 text-rose-300'
          }`}
        >
          <div className="flex items-center gap-2.5">
            {toast.type === 'ok' ? (
              <FaCheckCircle className="text-base shrink-0 text-emerald-400" />
            ) : (
              <FaExclamationTriangle className="text-base shrink-0 text-rose-400" />
            )}
            <span>{toast.text}</span>
          </div>
          <button
            type="button"
            onClick={() => setToast(null)}
            className="text-current opacity-70 hover:opacity-100 cursor-pointer"
          >
            <FaTimes />
          </button>
        </div>
      )}

      {/* TAB 2: BANNER KHUYẾN MÃI VIP */}
      {moduleTab === 'vip_promo' && <VipPromoBannerEditor />}

      {/* TAB 3: CẤU HÌNH POPUNDER 10 NÚT TƯƠNG TÁC */}
      {moduleTab === 'popunder_10' && (
        <form onSubmit={handleSavePopunderConfig} className="space-y-5">
          <div className="p-5 sm:p-6 rounded-3xl bg-[#0d101b] border border-amber-500/25 shadow-2xl space-y-5">
            <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-4 border-b border-gray-800">
              <div>
                <h3 className="text-base sm:text-lg font-black text-white flex items-center gap-2">
                  <FaMousePointer className="text-amber-400" />
                  <span>Cấu Hình Popunder &amp; 10 Nút Tương Tác CTR Cao</span>
                </h3>
                <p className="text-xs text-gray-400 mt-1">
                  Khi bật, các nút tương tác được kích hoạt sẽ mở tab nền theo giới hạn ngày và thời gian nghỉ riêng của từng nút. Nếu để trống URL riêng, hệ thống dùng URL từ chiến dịch Popunder đang chạy.
                </p>
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  onClick={() => {
                    const next: PopunderButtonConfigs = {}
                    for (const def of POPUNDER_BUTTON_DEFINITIONS) {
                      next[def.key] = { ...popunderButtonConfigs[def.key], enabled: true }
                    }
                    setPopunderButtonConfigs(next)
                  }}
                  className="px-3 py-2 rounded-xl bg-emerald-500/15 hover:bg-emerald-500/25 border border-emerald-500/35 text-emerald-300 text-xs font-bold cursor-pointer transition"
                >
                  Bật tất cả 10 nút
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const next: PopunderButtonConfigs = {}
                    for (const def of POPUNDER_BUTTON_DEFINITIONS) {
                      next[def.key] = { ...popunderButtonConfigs[def.key], enabled: false }
                    }
                    setPopunderButtonConfigs(next)
                  }}
                  className="px-3 py-2 rounded-xl bg-gray-900 hover:bg-gray-800 border border-gray-700 text-gray-300 text-xs font-bold cursor-pointer transition"
                >
                  Tắt tất cả
                </button>
              </div>
            </div>

            {/* Global Popunder Parameters */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div className="p-4 rounded-2xl bg-[#090b13] border border-gray-800 flex items-center justify-between gap-3">
                <div>
                  <div className="text-xs font-black text-white">Bật hệ thống Popunder</div>
                  <div className="text-[11px] text-gray-400 mt-0.5">
                    Công tắc tổng cho Popunder toàn trang &amp; 10 nút
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={popunderEnabled}
                  onClick={() => setPopunderEnabled((v) => !v)}
                  className={`relative inline-flex h-7 w-13 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ${
                    popunderEnabled ? 'bg-emerald-500' : 'bg-gray-700'
                  }`}
                >
                  <span
                    className={`pointer-events-none inline-block h-6 w-6 transform rounded-full bg-white shadow transition duration-200 ${
                      popunderEnabled ? 'translate-x-6' : 'translate-x-0'
                    }`}
                  />
                </button>
              </div>

              <div className="p-4 rounded-2xl bg-[#090b13] border border-gray-800">
                <label className="block text-xs font-black text-white mb-1">
                  Giới hạn tổng lượt Popunder / ngày
                </label>
                <input
                  type="number"
                  min={1}
                  max={50}
                  value={popunderFreqPerDay}
                  onChange={(e) =>
                    setPopunderFreqPerDay(Math.max(1, Math.min(50, parseInt(e.target.value, 10) || 1)))
                  }
                  className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-2 text-amber-300 font-mono font-bold text-xs focus:outline-none"
                />
                <span className="text-[10px] text-gray-500 mt-1 block">
                  Áp dụng chung qua bộ đếm ngày (popunder_frequency_per_day).
                </span>
              </div>

              <div className="p-4 rounded-2xl bg-[#090b13] border border-gray-800">
                <label className="block text-xs font-black text-white mb-1">
                  Độ trễ kích hoạt Popunder nền (giây)
                </label>
                <input
                  type="number"
                  min={0}
                  max={300}
                  value={popunderDelaySec}
                  onChange={(e) =>
                    setPopunderDelaySec(Math.max(0, Math.min(300, parseInt(e.target.value, 10) || 0)))
                  }
                  className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-2 text-white font-mono font-bold text-xs focus:outline-none"
                />
                <span className="text-[10px] text-gray-500 mt-1 block">
                  Thời gian chờ trước khi lắng nghe click toàn trang (popunder_delay_sec).
                </span>
              </div>
            </div>

            {/* 10 Button Rules Grid */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3.5">
              {POPUNDER_BUTTON_DEFINITIONS.map((def, idx) => {
                const rule = popunderButtonConfigs[def.key] || {
                  enabled: false,
                  url: '',
                  cooldown_sec: 0,
                }
                const updateRule = (patch: Partial<{ enabled: boolean; url: string; cooldown_sec: number }>) => {
                  setPopunderButtonConfigs((prev) => ({
                    ...prev,
                    [def.key]: {
                      enabled: Boolean(prev[def.key]?.enabled),
                      url: prev[def.key]?.url || '',
                      cooldown_sec: Number(prev[def.key]?.cooldown_sec) || 0,
                      ...patch,
                    },
                  }))
                }

                return (
                  <div
                    key={def.key}
                    className={`p-4 rounded-2xl border transition ${
                      rule.enabled
                        ? 'bg-[#101423] border-amber-500/40'
                        : 'bg-[#090b13] border-gray-800/90'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-3 mb-3">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 font-mono text-[10px] font-black">
                            #{idx + 1}
                          </span>
                          <span className="text-xs font-black text-white truncate">
                            {def.label}
                          </span>
                        </div>
                        <p className="text-[11px] text-gray-400 mt-1 leading-snug">
                          {def.description}
                        </p>
                      </div>

                      <button
                        type="button"
                        role="switch"
                        aria-checked={Boolean(rule.enabled)}
                        onClick={() => updateRule({ enabled: !rule.enabled })}
                        className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ${
                          rule.enabled ? 'bg-amber-500' : 'bg-gray-700'
                        }`}
                      >
                        <span
                          className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow transition duration-200 ${
                            rule.enabled ? 'translate-x-5' : 'translate-x-0'
                          }`}
                        />
                      </button>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-12 gap-2.5 text-xs">
                      <div className="sm:col-span-8">
                        <label className="block text-[10px] font-bold text-gray-400 mb-1">
                          URL đích riêng (tùy chọn — để trống dùng Popunder mặc định)
                        </label>
                        <input
                          type="text"
                          value={rule.url || ''}
                          onChange={(e) => updateRule({ url: e.target.value })}
                          placeholder="https://doitac.vn/... hoặc để trống"
                          className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-1.5 text-white font-mono text-[11px] focus:outline-none"
                        />
                      </div>
                      <div className="sm:col-span-4">
                        <label className="block text-[10px] font-bold text-gray-400 mb-1">
                          Nghỉ giữa 2 lần (giây)
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={86400}
                          value={rule.cooldown_sec ?? 0}
                          onChange={(e) =>
                            updateRule({
                              cooldown_sec: Math.max(0, parseInt(e.target.value, 10) || 0),
                            })
                          }
                          className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-1.5 text-amber-300 font-mono text-[11px] font-bold focus:outline-none"
                        />
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>

            <div className="flex items-center justify-end gap-3 pt-2 border-t border-gray-800">
              <button
                type="submit"
                disabled={savingPopunderConfig}
                className="px-6 py-2.5 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-black font-black text-xs uppercase tracking-wide shadow-lg shadow-amber-500/25 inline-flex items-center gap-2 cursor-pointer transition disabled:opacity-50"
              >
                {savingPopunderConfig ? <FaSpinner className="animate-spin" /> : <FaSave />}
                <span>
                  {savingPopunderConfig ? 'Đang lưu...' : 'Lưu Cấu Hình Popunder 10 Nút'}
                </span>
              </button>
            </div>
          </div>
        </form>
      )}

      {/* TAB 1: QUẢN LÝ QUẢNG CÁO */}
      {moduleTab === 'ads' && (
        <div className="space-y-6">
          {/* MASTER SWITCH CARD + REAL KPI METRICS */}
          <div className="p-5 sm:p-6 rounded-3xl bg-gradient-to-br from-[#131524] via-[#0f1220] to-[#0b0e18] border border-amber-500/30 shadow-2xl space-y-5">
            <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-5">
              {/* Two Master Toggles */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5 flex-1">
                {/* Toggle 1: System-wide Ads Switch */}
                <div className="p-4 rounded-2xl bg-black/35 border border-gray-800 flex items-center justify-between gap-4">
                  <div className="space-y-0.5">
                    <div className="flex items-center gap-2">
                      <span className="text-xs sm:text-sm font-black text-white">
                        Bật hệ thống quảng cáo toàn trang
                      </span>
                      <span
                        className={`text-[10px] px-2 py-0.5 rounded-full font-extrabold ${
                          masterSwitch.enabled
                            ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/35'
                            : 'bg-rose-500/20 text-rose-300 border border-rose-500/35'
                        }`}
                      >
                        {masterSwitch.enabled ? 'Đang bật' : 'Đã tắt toàn bộ'}
                      </span>
                    </div>
                    <p className="text-[11px] text-gray-400">
                      Công tắc tổng cho phép bật hoặc tạm dừng ngay mọi vị trí quảng cáo trên toàn website.
                    </p>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={masterSwitch.enabled}
                    disabled={savingMaster}
                    onClick={() => handleToggleMaster('enabled', !masterSwitch.enabled)}
                    className={`relative inline-flex h-7 w-13 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 disabled:opacity-50 ${
                      masterSwitch.enabled ? 'bg-emerald-500' : 'bg-gray-700'
                    }`}
                  >
                    <span
                      className={`pointer-events-none inline-block h-6 w-6 transform rounded-full bg-white shadow transition duration-200 ${
                        masterSwitch.enabled ? 'translate-x-6' : 'translate-x-0'
                      }`}
                    />
                  </button>
                </div>

                {/* Toggle 2: Auto VIP Ad-Free */}
                <div className="p-4 rounded-2xl bg-black/35 border border-gray-800 flex items-center justify-between gap-4">
                  <div className="space-y-0.5">
                    <div className="flex items-center gap-2">
                      <FaCrown className="text-amber-400 text-xs shrink-0" />
                      <span className="text-xs sm:text-sm font-black text-white">
                        Tự động miễn quảng cáo cho hội viên VIP
                      </span>
                    </div>
                    <p className="text-[11px] text-gray-400">
                      Tài khoản hội viên VIP sẽ được trải nghiệm xem phim liền mạch không hiện quảng cáo.
                    </p>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={masterSwitch.hide_for_vip}
                    disabled={savingMaster}
                    onClick={() => handleToggleMaster('hide_for_vip', !masterSwitch.hide_for_vip)}
                    className={`relative inline-flex h-7 w-13 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 disabled:opacity-50 ${
                      masterSwitch.hide_for_vip ? 'bg-amber-500' : 'bg-gray-700'
                    }`}
                  >
                    <span
                      className={`pointer-events-none inline-block h-6 w-6 transform rounded-full bg-white shadow transition duration-200 ${
                        masterSwitch.hide_for_vip ? 'translate-x-6' : 'translate-x-0'
                      }`}
                    />
                  </button>
                </div>
              </div>

              {/* Primary CTA: Create New Campaign */}
              <div className="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  onClick={fetchAds}
                  className="px-3.5 py-3 rounded-2xl bg-gray-900 hover:bg-gray-800 border border-gray-800 text-gray-300 hover:text-white text-xs font-bold inline-flex items-center gap-2 cursor-pointer transition"
                  title="Tải lại số liệu mới nhất"
                >
                  <FaSyncAlt className={loadingList ? 'animate-spin text-amber-400' : 'text-amber-400'} />
                  <span>Làm mới</span>
                </button>
                <button
                  type="button"
                  onClick={openCreateBuilder}
                  className="px-5 py-3 rounded-2xl bg-gradient-to-r from-amber-500 via-amber-400 to-yellow-500 hover:brightness-110 text-black font-black text-xs uppercase tracking-wide shadow-lg shadow-amber-500/25 inline-flex items-center gap-2 cursor-pointer transition active:scale-95"
                >
                  <FaPlus />
                  <span>Tạo Quảng Cáo Mới</span>
                </button>
              </div>
            </div>

            {/* REAL KPI METRICS ROW */}
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
              <div className="p-3.5 rounded-2xl bg-gray-950/75 border border-gray-800/80">
                <div className="flex items-center justify-between text-[11px] text-gray-400 font-semibold">
                  <span>Tổng lượt hiển thị</span>
                  <FaEye className="text-sky-400" />
                </div>
                <div className="text-xl sm:text-2xl font-black text-white font-mono mt-1">
                  {kpiStats.totalImpressions.toLocaleString('vi-VN')}
                </div>
              </div>

              <div className="p-3.5 rounded-2xl bg-gray-950/75 border border-gray-800/80">
                <div className="flex items-center justify-between text-[11px] text-gray-400 font-semibold">
                  <span>Tổng lượt nhấp</span>
                  <FaMousePointer className="text-amber-400" />
                </div>
                <div className="text-xl sm:text-2xl font-black text-amber-300 font-mono mt-1">
                  {kpiStats.totalClicks.toLocaleString('vi-VN')}
                </div>
              </div>

              <div className="p-3.5 rounded-2xl bg-gray-950/75 border border-gray-800/80">
                <div className="flex items-center justify-between text-[11px] text-gray-400 font-semibold">
                  <span>Tỷ lệ nhấp thực tế (CTR)</span>
                  <FaChartLine className="text-emerald-400" />
                </div>
                <div className="text-xl sm:text-2xl font-black text-emerald-400 font-mono mt-1">
                  {kpiStats.realCtr}%
                </div>
              </div>

              <div className="p-3.5 rounded-2xl bg-gray-950/75 border border-gray-800/80">
                <div className="flex items-center justify-between text-[11px] text-gray-400 font-semibold">
                  <span>Chiến dịch đang chạy</span>
                  <FaBullhorn className="text-amber-400" />
                </div>
                <div className="text-xl sm:text-2xl font-black text-white font-mono mt-1">
                  {kpiStats.activeCount}{' '}
                  <span className="text-xs font-semibold text-gray-500">
                    / {kpiStats.totalCount}
                  </span>
                </div>
              </div>
            </div>
          </div>

          {/* 2-COLUMN VISUAL BUILDER DRAWER / PANEL */}
          {builderOpen && (
            <div className="rounded-3xl bg-[#0d101a] border-2 border-amber-500/40 shadow-2xl overflow-hidden">
              {/* Builder Top Bar */}
              <div className="px-5 py-4 bg-gradient-to-r from-amber-500/15 via-[#131726] to-[#0d101a] border-b border-gray-800 flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <span className="w-9 h-9 rounded-xl bg-amber-500/20 border border-amber-500/40 text-amber-300 flex items-center justify-center">
                    {editingId ? <FaEdit /> : <FaPlus />}
                  </span>
                  <div>
                    <h3 className="text-sm sm:text-base font-black text-white">
                      {editingId
                        ? 'Chỉnh Sửa Chiến Dịch Quảng Cáo'
                        : 'Thiết Kế Chiến Dịch Quảng Cáo Mới'}
                    </h3>
                    <p className="text-[11px] text-gray-400">
                      Mọi thay đổi được phản chiếu ngay trên khung Xem trước trực tiếp bên phải.
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setBuilderOpen(false)
                    setEditingId(null)
                    setFormError(null)
                  }}
                  className="px-3 py-1.5 rounded-xl bg-gray-900 hover:bg-gray-800 border border-gray-700 text-gray-300 hover:text-white text-xs font-bold inline-flex items-center gap-1.5 cursor-pointer transition"
                >
                  <FaTimes />
                  <span>Đóng trình thiết kế</span>
                </button>
              </div>

              <form onSubmit={handleSaveAd} className="p-5 sm:p-6">
                {formError && (
                  <div className="mb-5 p-3.5 rounded-2xl bg-rose-500/15 border border-rose-500/40 text-rose-200 text-xs font-bold flex items-center gap-2.5">
                    <FaExclamationTriangle className="text-rose-400 shrink-0 text-sm" />
                    <span>{formError}</span>
                  </div>
                )}

                {legacyMediaNotice && (
                  <div className="mb-5 p-3.5 rounded-2xl bg-amber-500/15 border border-amber-500/40 text-amber-200 text-xs font-semibold flex items-center gap-2.5">
                    <FaShieldAlt className="text-amber-400 shrink-0 text-sm" />
                    <span>
                      Chiến dịch cũ này từng dùng mã HTML/Script đã bị vô hiệu hóa để chống XSS. Vui
                      lòng chọn định dạng an toàn (Hình ảnh, Video MP4 hoặc Thẻ tự nhiên) trước khi
                      lưu.
                    </span>
                  </div>
                )}

                <div className="grid grid-cols-1 xl:grid-cols-12 gap-6 items-start">
                  {/* LEFT COLUMN: FORM CONTROLS (7 cols) */}
                  <div className="xl:col-span-7 space-y-5 text-xs">
                    {/* SECTION 1: THÔNG TIN CƠ BẢN & VỊ TRÍ */}
                    <div className="p-4 rounded-2xl bg-[#090b13] border border-gray-800 space-y-4">
                      <div className="text-[11px] font-black uppercase tracking-wider text-amber-400">
                        1. Thông Tin Chiến Dịch & Vị Trí Hiển Thị
                      </div>

                      <div>
                        <label className="block text-gray-200 font-bold mb-1.5">
                          Tiêu đề quảng cáo <span className="text-rose-400">*</span>
                        </label>
                        <input
                          type="text"
                          required
                          maxLength={200}
                          value={draft.title}
                          onChange={(e) => setDraft({ ...draft, title: e.target.value })}
                          placeholder="VD: Ưu đãi gói giải trí mùa hè — Giảm 50%"
                          className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3.5 py-2.5 text-white placeholder-gray-500 focus:outline-none transition"
                        />
                      </div>

                      <div>
                        <label className="block text-gray-200 font-bold mb-1.5">
                          Vị trí hiển thị trên website
                        </label>
                        <select
                          value={draft.position}
                          onChange={(e) => {
                            const nextPos = e.target.value as AdPosition
                            const meta = PLACEMENT_OPTIONS.find((p) => p.value === nextPos)
                            setDraft((prev) => {
                              const hasUserCustom =
                                prev.size_preset === 'custom' ||
                                (prev.width_px !== null && prev.width_px > 0) ||
                                (prev.height_px !== null && prev.height_px > 0)
                              return {
                                ...prev,
                                position: nextPos,
                                size_preset: hasUserCustom
                                  ? prev.size_preset
                                  : meta?.recommendedPreset || prev.size_preset,
                              }
                            })
                          }}
                          className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3.5 py-2.5 text-white font-semibold focus:outline-none transition"
                        >
                          {visiblePlacementOptions.filter((p) => p.group === 'page').length > 0 && (
                            <optgroup label="Vị trí trong trang (Trang chủ & Xem phim)">
                              {visiblePlacementOptions.filter((p) => p.group === 'page').map((opt) => (
                                <option key={opt.value} value={opt.value}>
                                  {opt.label}
                                </option>
                              ))}
                            </optgroup>
                          )}
                          {visiblePlacementOptions.filter((p) => p.group === 'floating').length > 0 && (
                            <optgroup label="Vị trí nổi & Chạm tương tác">
                              {visiblePlacementOptions.filter((p) => p.group === 'floating').map((opt) => (
                                <option key={opt.value} value={opt.value}>
                                  {opt.label}
                                </option>
                              ))}
                            </optgroup>
                          )}
                          {visiblePlacementOptions.filter((p) => p.group === 'player').length > 0 && (
                            <optgroup label="Vị trí trong trình phát Video">
                              {visiblePlacementOptions.filter((p) => p.group === 'player').map((opt) => (
                                <option key={opt.value} value={opt.value}>
                                  {opt.label}
                                </option>
                              ))}
                            </optgroup>
                          )}
                        </select>
                        {selectedPlacementMeta && (
                          <p className="mt-1.5 px-3 py-2 rounded-xl bg-amber-500/8 border border-amber-500/20 text-[11px] text-amber-200/90 leading-relaxed">
                            <strong className="text-amber-300">Gợi ý:</strong>{' '}
                            {selectedPlacementMeta.guidance}
                          </p>
                        )}
                      </div>

                      {/* Media Type Selector (including HTML, Script, Lottie, Iframe, VAST) */}
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        <div>
                          <label className="block text-gray-200 font-bold mb-1.5">
                            Định dạng hiển thị quảng cáo
                          </label>
                          <div className="grid grid-cols-3 sm:grid-cols-4 gap-1.5">
                            {(
                              [
                                { id: 'image', label: 'Hình ảnh', icon: FaImage },
                                { id: 'animated_image', label: 'Ảnh GIF/WebP', icon: FaImage },
                                { id: 'video', label: 'Video MP4', icon: FaVideo },
                                { id: 'lottie', label: 'Lottie JSON', icon: FaFilm },
                                { id: 'native_card', label: 'Thẻ tự nhiên', icon: FaLayerGroup },
                                { id: 'custom_html', label: 'HTML Tùy chỉnh', icon: FaCode },
                                { id: 'html', label: 'HTML / Embed', icon: FaCode },
                                { id: 'iframe', label: 'Iframe Sandbox', icon: FaExternalLinkAlt },
                                { id: 'vast_xml', label: 'VAST XML', icon: FaPlay },
                                { id: 'script', label: 'Mã Script', icon: FaCode },
                              ] as const
                            ).map((item) => {
                              const Icon = item.icon
                              const active = draft.media_type === item.id
                              return (
                                <button
                                  key={item.id}
                                  type="button"
                                  onClick={() =>
                                    setDraft((prev) => ({ ...prev, media_type: item.id }))
                                  }
                                  className={`px-2 py-2 rounded-xl border text-[11px] font-bold flex flex-col items-center gap-1 transition cursor-pointer ${
                                    active
                                      ? 'bg-amber-500/20 border-amber-400 text-amber-200'
                                      : 'bg-gray-950 border-gray-800 text-gray-400 hover:text-white'
                                  }`}
                                >
                                  <Icon className="text-xs" />
                                  <span className="truncate">{item.label}</span>
                                </button>
                              )
                            })}
                          </div>
                        </div>

                        <div>
                          <label className="block text-gray-200 font-bold mb-1.5">
                            Thiết bị hiển thị
                          </label>
                          <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5">
                            {(
                              [
                                { id: 'all', label: 'Tất cả', icon: FaGlobe },
                                { id: 'desktop', label: 'Máy tính', icon: FaDesktop },
                                { id: 'mobile', label: 'Điện thoại', icon: FaMobileAlt },
                                { id: 'tv', label: 'Smart TV', icon: FaDesktop },
                              ] as const
                            ).map((dev) => {
                              const Icon = dev.icon
                              const active = draft.device_target === dev.id
                              return (
                                <button
                                  key={dev.id}
                                  type="button"
                                  onClick={() =>
                                    setDraft((prev) => ({ ...prev, device_target: dev.id }))
                                  }
                                  className={`px-2 py-2.5 rounded-xl border text-[11px] font-bold flex flex-col items-center gap-1 transition cursor-pointer ${
                                    active
                                      ? 'bg-amber-500/20 border-amber-400 text-amber-200'
                                      : 'bg-gray-950 border-gray-800 text-gray-400 hover:text-white'
                                  }`}
                                >
                                  <Icon className="text-xs" />
                                  <span className="truncate">{dev.label}</span>
                                </button>
                              )
                            })}
                          </div>
                        </div>

                        {/* Animation Preset Selector */}
                        <div className="sm:col-span-2 pt-2 border-t border-gray-800/60">
                          <label className="block text-gray-200 font-bold mb-1.5">
                            Hiệu ứng thị giác (CSS Animation Preset)
                          </label>
                          <div className="grid grid-cols-2 sm:grid-cols-5 gap-1.5">
                            {[
                              { id: 'none', label: 'Không hiệu ứng' },
                              { id: 'glow_pulse', label: 'Neon viền thở (Glow)' },
                              { id: 'shimmer', label: 'Vệt kim loại (Shimmer)' },
                              { id: 'shake', label: 'Rung nhẹ chu kỳ (Shake)' },
                              { id: 'hover_zoom', label: 'Phóng to rê chuột (Zoom)' },
                            ].map((preset) => {
                              const active = normalizeAnimationPreset(draft.animation_preset) === preset.id
                              return (
                                <button
                                  key={preset.id}
                                  type="button"
                                  onClick={() =>
                                    setDraft((prev) => ({ ...prev, animation_preset: preset.id }))
                                  }
                                  className={`px-2.5 py-2 rounded-xl border text-[11px] font-bold text-center transition cursor-pointer ${
                                    active
                                      ? 'bg-amber-500/20 border-amber-400 text-amber-200'
                                      : 'bg-gray-950 border-gray-800 text-gray-400 hover:text-white'
                                  }`}
                                >
                                  {preset.label}
                                </button>
                              )
                            })}
                          </div>
                        </div>
                      </div>
                    </div>

                    {/* SECTION 2: NỘI DUNG MEDIA & ĐƯỜNG DẪN ĐÍCH */}
                    <div className="p-4 rounded-2xl bg-[#090b13] border border-gray-800 space-y-4">
                      <div className="text-[11px] font-black uppercase tracking-wider text-amber-400">
                        2. Nội Dung Quảng Cáo & Đường Dẫn Đích (HTTPS)
                      </div>

                      {isCodeDraft ? (
                        <div className="space-y-3">
                          <div>
                            <label className="block text-gray-200 font-bold mb-1.5">
                              Mã HTML / Mã Nhúng / &lt;script&gt;...&lt;/script&gt;
                            </label>
                            <textarea
                              rows={4}
                              value={draft.html_content || ''}
                              onChange={(e) =>
                                setDraft({ ...draft, html_content: e.target.value })
                              }
                              placeholder={'<div id="ad-zone"></div>\n<script src="https://cdn.partner.com/ad.js" async></script>'}
                              className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3.5 py-2.5 text-emerald-300 font-mono text-xs focus:outline-none transition"
                            />
                          </div>
                          <div>
                            <label className="block text-gray-200 font-bold mb-1.5">
                              Đường dẫn Script URL bên ngoài (Tùy chọn)
                            </label>
                            <input
                              type="text"
                              value={draft.script_url || ''}
                              onChange={(e) =>
                                setDraft({ ...draft, script_url: e.target.value })
                              }
                              placeholder="https://cdn.partner.com/invoke.js"
                              className={`w-full bg-gray-950 border rounded-xl px-3.5 py-2.5 text-white font-mono text-xs focus:outline-none transition ${
                                mediaUrlInvalid
                                  ? 'border-rose-500 focus:border-rose-400'
                                  : 'border-gray-800 focus:border-amber-500'
                              }`}
                            />
                          </div>
                        </div>
                      ) : (
                      <div>
                        <label className="block text-gray-200 font-bold mb-1.5">
                          {draft.media_type === 'video'
                            ? 'Tải Video MP4/WebM công khai hoặc dán đường dẫn https://'
                            : draft.media_type === 'lottie'
                            ? 'Tải tệp Lottie JSON hoặc dán đường dẫn https://'
                            : draft.media_type === 'iframe'
                            ? 'Đường dẫn nhúng Iframe (https:// hoặc /p-frame/...)'
                            : draft.media_type === 'vast_xml' || draft.media_type === 'vast'
                            ? 'Đường dẫn VAST XML Tag (https://...)'
                            : 'Tải Ảnh / GIF / WebP trực tiếp hoặc dán đường dẫn https://'}
                        </label>
                        <div className="flex flex-col sm:flex-row gap-2">
                          <input
                            type="text"
                            value={isVastDraft ? draft.vast_url || draft.media_url : draft.media_url}
                            onChange={(e) => {
                              const val = e.target.value
                              setDraft((prev) =>
                                isVastDraft
                                  ? { ...prev, vast_url: val, media_url: val }
                                  : { ...prev, media_url: val }
                              )
                            }}
                            placeholder={
                              draft.media_type === 'video'
                                ? 'https://cdn.example.com/quang-cao.mp4'
                                : draft.media_type === 'lottie'
                                ? 'https://cdn.example.com/animation.json'
                                : draft.media_type === 'vast_xml' || draft.media_type === 'vast'
                                ? 'https://ads.partner.com/vast.xml'
                                : 'https://cdn.example.com/banner-728x90.webp'
                            }
                            className={`flex-1 bg-gray-950 border rounded-xl px-3.5 py-2.5 text-white font-mono text-xs focus:outline-none transition ${
                              mediaUrlInvalid
                                ? 'border-rose-500 focus:border-rose-400'
                                : 'border-gray-800 focus:border-amber-500'
                            }`}
                          />
                          <input
                            ref={fileInputRef}
                            type="file"
                            accept={
                              draft.media_type === 'video'
                                ? 'video/mp4,video/webm,.mp4,.webm'
                                : draft.media_type === 'lottie'
                                ? 'application/json,.json'
                                : 'image/jpeg,image/png,image/webp,image/gif'
                            }
                            onChange={handleUploadMediaFile}
                            className="hidden"
                          />
                          <button
                            type="button"
                            disabled={uploadingMedia}
                            onClick={() => fileInputRef.current?.click()}
                            className="px-4 py-2.5 rounded-xl bg-amber-500/15 hover:bg-amber-500/25 border border-amber-500/40 text-amber-300 font-extrabold inline-flex items-center justify-center gap-2 shrink-0 cursor-pointer transition disabled:opacity-50"
                          >
                            {uploadingMedia ? (
                              <FaSpinner className="animate-spin" />
                            ) : (
                              <FaUpload />
                            )}
                            <span>
                              {uploadingMedia
                                ? 'Đang tải lên...'
                                : draft.media_type === 'video'
                                ? 'Tải Video Lên'
                                : draft.media_type === 'lottie'
                                ? 'Tải Lottie JSON'
                                : 'Tải Ảnh Lên'}
                            </span>
                          </button>
                        </div>
                        {mediaUrlInvalid && (
                          <p className="text-[11px] text-rose-400 mt-1 font-semibold">
                            Chỉ chấp nhận đường dẫn http(s):// hoặc tệp tải lên từ hệ thống (/media/... hoặc /images/...).
                          </p>
                        )}
                      </div>
                      )}

                      <div>
                        <label className="block text-gray-200 font-bold mb-1.5">
                          Đường dẫn đích khi người xem nhấp vào (Target URL)
                        </label>
                        <input
                          type="text"
                          value={draft.target_url}
                          onChange={(e) => setDraft({ ...draft, target_url: e.target.value })}
                          placeholder="https://doitac.vn/uu-dai-doc-quyen hoặc /vip"
                          className={`w-full bg-gray-950 border rounded-xl px-3.5 py-2.5 text-white font-mono text-xs focus:outline-none transition ${
                            targetUrlInvalid
                              ? 'border-rose-500 focus:border-rose-400'
                              : 'border-gray-800 focus:border-amber-500'
                          }`}
                        />
                        {targetUrlInvalid ? (
                          <p className="text-[11px] text-rose-400 mt-1 font-semibold">
                            Đường dẫn đích bắt buộc dùng giao thức https:// để đảm bảo an toàn bảo mật.
                          </p>
                        ) : (
                          <p className="text-[11px] text-gray-500 mt-1">
                            Mọi liên kết đều được mở trong tab mới kèm thuộc tính chống giả mạo (noopener noreferrer).
                          </p>
                        )}
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                        <div>
                          <label className="block text-gray-200 font-bold mb-1.5">
                            Nhãn tài trợ hiển thị trên góc
                          </label>
                          <input
                            type="text"
                            maxLength={40}
                            value={draft.badge_label}
                            onChange={(e) => setDraft({ ...draft, badge_label: e.target.value })}
                            placeholder="Tài trợ"
                            className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3.5 py-2 text-white focus:outline-none"
                          />
                        </div>
                        <div>
                          <label className="block text-gray-200 font-bold mb-1.5">
                            Chữ nút hành động (CTA)
                          </label>
                          <input
                            type="text"
                            maxLength={80}
                            value={draft.cta_text}
                            onChange={(e) => setDraft({ ...draft, cta_text: e.target.value })}
                            placeholder="VD: Tìm hiểu thêm, Nhận ưu đãi..."
                            className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3.5 py-2 text-white focus:outline-none"
                          />
                        </div>
                      </div>
                    </div>

                    {/* SECTION 3: KÍCH THƯỚC, CĂN LỀ & VỊ TRÍ GÓC */}
                    <div className="p-4 rounded-2xl bg-[#090b13] border border-gray-800 space-y-4">
                      <div className="text-[11px] font-black uppercase tracking-wider text-amber-400">
                        3. Kích Thước, Căn Lề & Khoảng Cách
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                        <div>
                          <label className="block text-gray-200 font-bold mb-1.5">
                            Kích thước chuẩn
                          </label>
                          <select
                            value={draft.size_preset}
                            onChange={(e) => {
                              const nextVal = e.target.value as AdSizePreset
                              setDraft((prev) => {
                                if (nextVal === 'custom') {
                                  return {
                                    ...prev,
                                    size_preset: 'custom',
                                  }
                                }
                                const presetSpec = AD_SIZE_PRESETS[nextVal]
                                return {
                                  ...prev,
                                  size_preset: nextVal,
                                  width_px: presetSpec?.width ?? prev.width_px,
                                  height_px: presetSpec?.height ?? prev.height_px,
                                }
                              })
                            }}
                            className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-2.5 text-white focus:outline-none"
                          >
                            {Object.values(AD_SIZE_PRESETS).map((preset) => (
                              <option key={preset.id} value={preset.id}>
                                {preset.label}
                              </option>
                            ))}
                          </select>
                        </div>

                        <div>
                          <label className="block text-gray-200 font-bold mb-1.5">Căn lề ngang</label>
                          <div className="grid grid-cols-3 gap-1.5">
                            {(
                              [
                                { id: 'left', label: 'Trái', icon: FaAlignLeft },
                                { id: 'center', label: 'Giữa', icon: FaAlignCenter },
                                { id: 'right', label: 'Phải', icon: FaAlignRight },
                              ] as const
                            ).map((al) => {
                              const Icon = al.icon
                              const active = draft.alignment === al.id
                              return (
                                <button
                                  key={al.id}
                                  type="button"
                                  onClick={() => setDraft({ ...draft, alignment: al.id })}
                                  className={`py-2.5 rounded-xl border text-[11px] font-bold flex items-center justify-center gap-1.5 cursor-pointer transition ${
                                    active
                                      ? 'bg-amber-500/20 border-amber-400 text-amber-200'
                                      : 'bg-gray-950 border-gray-800 text-gray-400 hover:text-white'
                                  }`}
                                >
                                  <Icon />
                                  <span>{al.label}</span>
                                </button>
                              )
                            })}
                          </div>
                        </div>
                      </div>

                      {/* Custom dimensions & max-width: Always display whenever size_preset === 'custom' OR width_px/height_px has a value */}
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                        {(draft.size_preset === 'custom' ||
                          (draft.width_px !== null && draft.width_px !== undefined && draft.width_px > 0) ||
                          (draft.height_px !== null && draft.height_px !== undefined && draft.height_px > 0)) && (
                          <>
                            <div>
                              <label className="block text-gray-300 font-bold mb-1">
                                Chiều rộng (px)
                              </label>
                              <input
                                type="number"
                                min={1}
                                max={4096}
                                value={draft.width_px ?? ''}
                                onChange={(e) => {
                                  const val = e.target.value ? Number(e.target.value) : null
                                  setDraft((prev) => ({
                                    ...prev,
                                    size_preset: 'custom',
                                    width_px: val,
                                  }))
                                }}
                                placeholder="VD: 1980"
                                className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-2 text-white font-mono focus:outline-none"
                              />
                            </div>
                            <div>
                              <label className="block text-gray-300 font-bold mb-1">
                                Chiều cao (px)
                              </label>
                              <input
                                type="number"
                                min={1}
                                max={4096}
                                value={draft.height_px ?? ''}
                                onChange={(e) => {
                                  const val = e.target.value ? Number(e.target.value) : null
                                  setDraft((prev) => ({
                                    ...prev,
                                    size_preset: 'custom',
                                    height_px: val,
                                  }))
                                }}
                                placeholder="VD: 1000"
                                className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-2 text-white font-mono focus:outline-none"
                              />
                            </div>
                          </>
                        )}
                        <div
                          className={
                            draft.size_preset === 'custom' ||
                            (draft.width_px !== null && draft.width_px !== undefined && draft.width_px > 0) ||
                            (draft.height_px !== null && draft.height_px !== undefined && draft.height_px > 0)
                              ? ''
                              : 'sm:col-span-3'
                          }
                        >
                          <label className="block text-gray-300 font-bold mb-1">
                            Chiều rộng tối đa (px) — Tùy chọn
                          </label>
                          <input
                            type="number"
                            min={1}
                            max={4096}
                            value={draft.max_width_px ?? ''}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                max_width_px: e.target.value ? Number(e.target.value) : null,
                              })
                            }
                            placeholder="Để trống để tự co giãn theo khung chuẩn (1 – 4096)"
                            className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-2 text-white font-mono focus:outline-none"
                          />
                        </div>
                      </div>

                      {/* Object Fit Selector: fill (full khung), cover (cắt vừa), contain (giữ tỉ lệ) */}
                      <div className="pt-2 border-t border-gray-800/80">
                        <div className="flex items-center justify-between mb-1.5">
                          <label className="block text-gray-200 font-bold">
                            Kiểu khớp khung hình (Object Fit)
                          </label>
                          <span className="text-[11px] text-amber-300 font-mono">
                            {(draft.object_fit || 'fill') === 'fill'
                              ? 'Fill (Kéo giãn full khung - Không viền đen)'
                              : (draft.object_fit || 'fill') === 'cover'
                              ? 'Cover (Cắt vừa khung - Giữ chuẩn tỉ lệ)'
                              : 'Contain (Giữ nguyên tỉ lệ - Có dải viền)'}
                          </span>
                        </div>
                        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                          {(
                            [
                              {
                                id: 'fill',
                                label: 'Kéo giãn full khung (Fill)',
                                desc: 'Kéo dãn vừa khít 100% khung, không để lại khoảng đen viền',
                              },
                              {
                                id: 'cover',
                                label: 'Cắt vừa khung (Cover)',
                                desc: 'Phủ kín khung hình và cắt nhẹ viền thừa, giữ tỉ lệ chuẩn',
                              },
                              {
                                id: 'contain',
                                label: 'Giữ tỉ lệ (Contain)',
                                desc: 'Giữ nguyên hình ảnh gốc 100%, có thể có khoảng dải nền hai bên',
                              },
                            ] as const
                          ).map((fitOpt) => {
                            const active = (draft.object_fit || 'fill') === fitOpt.id
                            return (
                              <button
                                key={fitOpt.id}
                                type="button"
                                onClick={() =>
                                  setDraft((prev) => ({ ...prev, object_fit: fitOpt.id }))
                                }
                                className={`p-2.5 rounded-xl border text-left transition cursor-pointer ${
                                  active
                                    ? 'bg-amber-500/20 border-amber-400 text-amber-200 shadow-md shadow-amber-500/10'
                                    : 'bg-gray-950 border-gray-800 text-gray-400 hover:text-white'
                                }`}
                              >
                                <div className="text-[11px] font-black">{fitOpt.label}</div>
                                <div className="text-[10px] text-gray-400 mt-0.5 leading-snug">
                                  {fitOpt.desc}
                                </div>
                              </button>
                            )
                          })}
                        </div>
                      </div>

                      {/* Corner position & bottom offset */}
                      {isFloatingOffsetRelevant && (
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5 pt-2 border-t border-gray-800/80">
                          {draft.position === 'floating_corner' && (
                            <div>
                              <label className="block text-gray-200 font-bold mb-1.5">
                                Vị trí góc ghim
                              </label>
                              <div className="grid grid-cols-2 gap-2">
                                {(
                                  [
                                    { id: 'bottom_right', label: 'Góc dưới phải' },
                                    { id: 'bottom_left', label: 'Góc dưới trái' },
                                  ] as const
                                ).map((c) => (
                                  <button
                                    key={c.id}
                                    type="button"
                                    onClick={() => setDraft({ ...draft, corner_position: c.id })}
                                    className={`py-2 px-3 rounded-xl border text-[11px] font-bold cursor-pointer transition ${
                                      draft.corner_position === c.id
                                        ? 'bg-amber-500/20 border-amber-400 text-amber-200'
                                        : 'bg-gray-950 border-gray-800 text-gray-400 hover:text-white'
                                    }`}
                                  >
                                    {c.label}
                                  </button>
                                ))}
                              </div>
                            </div>
                          )}

                          <div
                            className={
                              draft.position === 'floating_corner' ? '' : 'sm:col-span-2'
                            }
                          >
                            <div className="flex items-center justify-between mb-1.5">
                              <label className="text-gray-200 font-bold">
                                Khoảng cách đáy màn hình (px)
                              </label>
                              <span className="font-mono font-bold text-amber-300">
                                {draft.offset_bottom_px} px
                              </span>
                            </div>
                            <input
                              type="range"
                              min={0}
                              max={120}
                              step={2}
                              value={draft.offset_bottom_px}
                              onChange={(e) =>
                                setDraft({ ...draft, offset_bottom_px: Number(e.target.value) })
                              }
                              className="w-full accent-amber-500 cursor-pointer"
                            />
                          </div>
                        </div>
                      )}
                    </div>

                    {/* SECTION 4: ĐIỀU KHIỂN TRÌNH PHÁT VIDEO */}
                    {isPlayerPosition && (
                      <div className="p-4 rounded-2xl bg-[#090b13] border border-amber-500/25 space-y-4">
                        <div className="text-[11px] font-black uppercase tracking-wider text-amber-400 flex items-center gap-1.5">
                          <FaClock />
                          <span>4. Điều Khiển Trình Phát Video</span>
                        </div>

                        {isSkipDelayRelevant && (
                          <div className="space-y-2">
                            <div className="flex items-center justify-between">
                              <label className="text-gray-200 font-bold">
                                Thời gian chờ trước khi được bỏ qua (giây)
                              </label>
                              <span className="font-mono font-black text-amber-300">
                                {draft.skip_delay_seconds === 0
                                  ? '0 giây (Bỏ qua ngay)'
                                  : `${draft.skip_delay_seconds} giây`}
                              </span>
                            </div>
                            <div className="flex flex-wrap gap-1.5">
                              {[0, 3, 5, 10, 15, 30].map((sec) => (
                                <button
                                  key={sec}
                                  type="button"
                                  onClick={() =>
                                    setDraft({ ...draft, skip_delay_seconds: sec })
                                  }
                                  className={`px-2.5 py-1 rounded-lg text-[11px] font-bold border cursor-pointer transition ${
                                    draft.skip_delay_seconds === sec
                                      ? 'bg-amber-500 text-black border-amber-400'
                                      : 'bg-gray-950 text-gray-300 border-gray-800 hover:border-amber-500/40'
                                  }`}
                                >
                                  {sec === 0 ? '0s — Bỏ qua ngay' : `${sec} giây`}
                                </button>
                              ))}
                            </div>
                            <input
                              type="number"
                              min={0}
                              max={30}
                              value={draft.skip_delay_seconds}
                              onChange={(e) =>
                                setDraft({
                                  ...draft,
                                  skip_delay_seconds: Math.max(
                                    0,
                                    Math.min(30, parseInt(e.target.value, 10) || 0)
                                  ),
                                })
                              }
                              className="w-32 bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-1.5 text-amber-300 font-mono font-bold focus:outline-none"
                            />
                            <p className="text-[11px] text-gray-400">
                              {draft.skip_delay_seconds === 0
                                ? 'Đặt 0 giây: Nút "Bỏ qua ngay" hiển thị tức thì ngay khi quảng cáo bắt đầu.'
                                : `Người xem thấy đồng hồ đếm ngược ${draft.skip_delay_seconds} giây rồi bấm "Bỏ qua quảng cáo".`}
                            </p>
                          </div>
                        )}

                        {draft.position === 'player_midroll' && (
                          <div className="pt-2 border-t border-gray-800/80">
                            <div className="flex items-center justify-between mb-1.5">
                              <label className="text-gray-200 font-bold">
                                Mốc chèn quảng cáo giữa phim (giây)
                              </label>
                              <span className="text-[11px] font-mono text-amber-300 font-bold">
                                {draft.midroll_at_seconds === 0
                                  ? 'Đã tắt (0s)'
                                  : `= ${formatClock(draft.midroll_at_seconds)}`}
                              </span>
                            </div>
                            <input
                              type="number"
                              min={0}
                              max={21600}
                              value={draft.midroll_at_seconds}
                              onChange={(e) =>
                                setDraft({
                                  ...draft,
                                  midroll_at_seconds: Math.max(0, parseInt(e.target.value, 10) || 0),
                                })
                              }
                              className="w-full sm:w-52 bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3.5 py-2 text-white font-mono focus:outline-none"
                            />
                            <p className="text-[10px] text-gray-500 mt-1">
                              Nhập 0 để tạm tắt Mid-roll, hoặc tối thiểu 5 giây khi kích hoạt.
                            </p>
                          </div>
                        )}
                      </div>
                    )}

                    {/* SECTION 5: PHÂN PHỐI, TẦN SUẤT & LỊCH CHẠY */}
                    <div className="p-4 rounded-2xl bg-[#090b13] border border-gray-800 space-y-4">
                      <div className="text-[11px] font-black uppercase tracking-wider text-amber-400 flex items-center gap-1.5">
                        <FaCalendarAlt />
                        <span>
                          {isPlayerPosition ? '5' : '4'}. Độ Ưu Tiên, Tần Suất & Lịch Chạy
                        </span>
                      </div>

                      {/* Single Canonical Priority Control (Slider + Synced Numeric Input) */}
                      <div>
                        <div className="flex items-center justify-between gap-2 mb-1">
                          <label className="text-gray-200 font-bold">
                            Độ ưu tiên hiển thị (1 – 100)
                          </label>
                          <input
                            type="number"
                            min={1}
                            max={100}
                            aria-label="Độ ưu tiên hiển thị"
                            value={draft.priority}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                priority: Math.max(1, Math.min(100, parseInt(e.target.value, 10) || 1)),
                              })
                            }
                            className="w-20 bg-gray-950 border border-amber-500/40 focus:border-amber-400 rounded-lg px-2 py-0.5 text-center text-amber-300 font-mono font-black focus:outline-none"
                          />
                        </div>
                        <input
                          type="range"
                          min={1}
                          max={100}
                          value={draft.priority}
                          onChange={(e) =>
                            setDraft({ ...draft, priority: Number(e.target.value) })
                          }
                          className="w-full accent-amber-500 cursor-pointer"
                        />
                        <p className="text-[11px] text-gray-500">
                          Số cao hơn sẽ được ưu tiên hiển thị trước khi có nhiều quảng cáo chung vị trí.
                        </p>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                        <div>
                          <label className="block text-gray-200 font-bold mb-1">
                            Giới hạn số lần hiện / phiên
                          </label>
                          <input
                            type="number"
                            min={0}
                            max={100}
                            value={draft.frequency_cap_per_session}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                frequency_cap_per_session: Math.max(
                                  0,
                                  parseInt(e.target.value, 10) || 0
                                ),
                              })
                            }
                            className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3.5 py-2 text-white font-mono focus:outline-none"
                          />
                          <span className="text-[10px] text-gray-500 mt-1 block">
                            Nhập 0 = không giới hạn số lần trong phiên.
                          </span>
                        </div>

                        <div>
                          <label className="block text-gray-200 font-bold mb-1">
                            Giãn cách giữa các lần hiện (Frequency Capping - phút)
                          </label>
                          <input
                            type="number"
                            min={0}
                            max={10080}
                            value={draft.frequency_capping_minutes ?? 0}
                            onChange={(e) => {
                              const mins = Math.max(0, Math.min(10080, parseInt(e.target.value, 10) || 0))
                              setDraft({
                                ...draft,
                                frequency_capping_minutes: mins,
                                cooldown_minutes: mins,
                              })
                            }}
                            placeholder="0 = Không giãn cách"
                            className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3.5 py-2 text-white font-mono focus:outline-none"
                          />
                          <span className="text-[10px] text-gray-500 mt-1 block">
                            Nhập 0 = không giãn cách. Dùng cho Popup, Hero Trigger, Catfish, Popunder (VD: 15–30 phút).
                          </span>
                        </div>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                        <div>
                          <label className="block text-gray-200 font-bold mb-1">
                            Lịch bắt đầu chạy (tùy chọn)
                          </label>
                          <input
                            type="datetime-local"
                            value={draft.start_at}
                            onChange={(e) => setDraft({ ...draft, start_at: e.target.value })}
                            className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-2 text-white text-xs focus:outline-none"
                          />
                        </div>
                        <div>
                          <label className="block text-gray-200 font-bold mb-1">
                            Lịch kết thúc (tùy chọn)
                          </label>
                          <input
                            type="datetime-local"
                            value={draft.end_at}
                            onChange={(e) => setDraft({ ...draft, end_at: e.target.value })}
                            className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-2 text-white text-xs focus:outline-none"
                          />
                        </div>
                      </div>

                      <div>
                        <label className="block text-gray-200 font-bold mb-1">
                          Đường dẫn trang loại trừ (cách nhau bởi dấu phẩy)
                        </label>
                        <input
                          type="text"
                          value={draft.exclude_paths}
                          onChange={(e) => setDraft({ ...draft, exclude_paths: e.target.value })}
                          placeholder="/login,/register,/profile,/mralex"
                          className="w-full bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3.5 py-2 text-gray-200 font-mono text-xs focus:outline-none"
                        />
                      </div>

                      <div className="flex flex-wrap items-center gap-6 pt-2 border-t border-gray-800/80">
                        <label className="flex items-center gap-2 text-gray-200 font-bold cursor-pointer">
                          <input
                            type="checkbox"
                            checked={draft.hide_for_vip}
                            onChange={(e) =>
                              setDraft({ ...draft, hide_for_vip: e.target.checked })
                            }
                            className="w-4 h-4 rounded accent-amber-500"
                          />
                          <span>Tự động ẩn với hội viên VIP</span>
                        </label>
                        <label className="flex items-center gap-2 text-gray-200 font-bold cursor-pointer">
                          <input
                            type="checkbox"
                            checked={draft.open_in_new_tab !== false}
                            onChange={(e) =>
                              setDraft({ ...draft, open_in_new_tab: e.target.checked })
                            }
                            className="w-4 h-4 rounded accent-amber-500"
                          />
                          <span>Mở liên kết trong tab mới</span>
                        </label>
                        <label className="flex items-center gap-2 text-gray-200 font-bold cursor-pointer">
                          <input
                            type="checkbox"
                            checked={draft.allow_close !== false}
                            onChange={(e) =>
                              setDraft({ ...draft, allow_close: e.target.checked })
                            }
                            className="w-4 h-4 rounded accent-amber-500"
                          />
                          <span>Cho phép người xem đóng [×]</span>
                        </label>
                        <label className="flex items-center gap-2 text-gray-200 font-bold cursor-pointer">
                          <input
                            type="checkbox"
                            checked={draft.is_active}
                            onChange={(e) =>
                              setDraft({ ...draft, is_active: e.target.checked })
                            }
                            className="w-4 h-4 rounded accent-emerald-500"
                          />
                          <span>Kích hoạt hiển thị ngay</span>
                        </label>
                      </div>
                    </div>

                    {/* SUBMIT ACTIONS */}
                    <div className="flex items-center justify-end gap-3 pt-2">
                      <button
                        type="button"
                        onClick={() => {
                          setBuilderOpen(false)
                          setEditingId(null)
                          setFormError(null)
                        }}
                        className="px-5 py-2.5 rounded-xl bg-gray-900 hover:bg-gray-800 border border-gray-800 text-gray-300 font-bold cursor-pointer transition"
                      >
                        Hủy bỏ
                      </button>
                      <button
                        type="submit"
                        disabled={savingAd || targetUrlInvalid || mediaUrlInvalid}
                        className="px-6 py-2.5 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-black font-black uppercase tracking-wide shadow-lg shadow-amber-500/25 inline-flex items-center gap-2 cursor-pointer transition disabled:opacity-50"
                      >
                        {savingAd ? <FaSpinner className="animate-spin" /> : <FaSave />}
                        <span>
                          {savingAd
                            ? 'Đang lưu...'
                            : editingId
                            ? 'Cập Nhật Chiến Dịch'
                            : 'Lưu & Khởi Chạy'}
                        </span>
                      </button>
                    </div>
                  </div>

                  {/* RIGHT COLUMN: STICKY LIVE PREVIEW (5 cols) */}
                  <div className="xl:col-span-5 xl:sticky xl:top-24">
                    <AdLivePreview draft={draft} />
                  </div>
                </div>
              </form>
            </div>
          )}

          {/* AD CAMPAIGNS LIST TABLE */}
          <div className="rounded-3xl bg-[#0d101b] border border-gray-800 p-5 sm:p-6 space-y-4 shadow-xl">
            <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
              <h3 className="text-base font-black text-white flex items-center gap-2">
                <FaBullhorn className="text-amber-400" />
                <span>Danh Sách Chiến Dịch Quảng Cáo ({filteredAds.length})</span>
              </h3>

              {/* Filter Bar */}
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <div className="relative">
                  <FaSearch className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-500 text-[11px]" />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Tìm tên chiến dịch..."
                    className="bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl pl-8 pr-3 py-1.5 text-white placeholder-gray-500 focus:outline-none w-48"
                  />
                </div>

                <select
                  value={positionFilter}
                  onChange={(e) => setPositionFilter(e.target.value)}
                  className="bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-1.5 text-gray-200 focus:outline-none"
                >
                  <option value="all">Tất cả vị trí</option>
                  {visiblePlacementOptions.map((p) => (
                    <option key={p.value} value={p.value}>
                      {p.label}
                    </option>
                  ))}
                </select>

                <select
                  value={deviceFilter}
                  onChange={(e) => setDeviceFilter(e.target.value as any)}
                  className="bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-1.5 text-gray-200 focus:outline-none"
                >
                  <option value="all">Mọi thiết bị</option>
                  <option value="desktop">Chỉ Máy tính</option>
                  <option value="mobile">Chỉ Điện thoại</option>
                </select>

                <select
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value as any)}
                  className="bg-gray-950 border border-gray-800 focus:border-amber-500 rounded-xl px-3 py-1.5 text-gray-200 focus:outline-none"
                >
                  <option value="all">Mọi trạng thái</option>
                  <option value="active">Đang chạy</option>
                  <option value="inactive">Đang tắt</option>
                </select>
              </div>
            </div>

            <div className="overflow-x-auto rounded-2xl border border-gray-800/80">
              <table className="w-full text-left text-xs">
                <thead className="bg-gray-950 text-gray-400 uppercase text-[10px] tracking-wider border-b border-gray-800">
                  <tr>
                    <th className="py-3 px-4">Chiến Dịch & Đường Dẫn</th>
                    <th className="py-3 px-4">Vị Trí & Kích Thước</th>
                    <th className="py-3 px-4 text-center">Thiết Bị</th>
                    <th className="py-3 px-4 text-center">Hiệu Quả Thực Tế</th>
                    <th className="py-3 px-4 text-center">Lịch Chạy & Ưu Tiên</th>
                    <th className="py-3 px-4 text-center">Trạng Thái</th>
                    <th className="py-3 px-4 text-right">Thao Tác</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-800/70">
                  {loadingList ? (
                    <tr>
                      <td colSpan={7} className="py-10 text-center text-gray-400">
                        <FaSpinner className="inline animate-spin text-amber-400 mr-2" />
                        Đang tải danh sách chiến dịch quảng cáo...
                      </td>
                    </tr>
                  ) : filteredAds.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="py-10 text-center text-gray-500">
                        Chưa có chiến dịch nào khớp bộ lọc. Bấm{' '}
                        <button
                          type="button"
                          onClick={openCreateBuilder}
                          className="text-amber-400 font-bold hover:underline cursor-pointer"
                        >
                          &quot;Tạo Quảng Cáo Mới&quot;
                        </button>{' '}
                        để bắt đầu.
                      </td>
                    </tr>
                  ) : (
                    filteredAds.map((ad) => {
                      const safeTargetUrl = sanitizeAdTargetUrl(ad.target_url)
                      const hasUnsafeTarget = Boolean(ad.target_url && ad.target_url.trim()) && !safeTargetUrl
                      const safeThumbUrl = sanitizeAdMediaUrl(ad.media_url)
                      const impressions = Math.max(0, Number(ad.impressions) || 0)
                      const clicks = Math.max(0, Number(ad.clicks) || 0)
                      const ctr =
                        impressions > 0 ? ((clicks / impressions) * 100).toFixed(2) : '0.00'
                      const schedule = getScheduleStatus(ad.start_at, ad.end_at)
                      const devTarget = ad.device_target || 'all'
                      const presetMeta =
                        AD_SIZE_PRESETS[(ad.size_preset as AdSizePreset) || 'auto']

                      return (
                        <tr key={ad._id} className="hover:bg-white/[0.02] transition">
                          {/* Campaign & Safe Target URL */}
                          <td className="py-3.5 px-4 max-w-xs">
                            <div className="flex items-center gap-3">
                              <div className="relative w-12 h-9 rounded-lg bg-gray-900 border border-gray-800 overflow-hidden flex items-center justify-center shrink-0">
                                {(ad.media_type === 'image' || ad.media_type === 'animated_image' || ad.media_type === 'native_card') &&
                                safeThumbUrl ? (
                                  <>
                                    <img
                                      src={safeThumbUrl}
                                      alt={ad.title}
                                      className="w-full h-full object-cover"
                                    />
                                    {ad.media_type === 'animated_image' && (
                                      <span className="absolute bottom-0 right-0 px-1 bg-black/80 text-[8px] font-black text-emerald-300">
                                        GIF
                                      </span>
                                    )}
                                    {ad.media_type === 'native_card' && (
                                      <span className="absolute bottom-0 right-0 px-1 bg-black/80 text-[8px] font-black text-amber-300">
                                        CARD
                                      </span>
                                    )}
                                  </>
                                ) : ad.media_type === 'video' ? (
                                  <div className="flex flex-col items-center justify-center text-sky-400">
                                    <FaVideo className="text-xs" />
                                    <span className="text-[7px] font-black uppercase mt-0.5">MP4</span>
                                  </div>
                                ) : ad.media_type === 'lottie' ? (
                                  <div className="flex flex-col items-center justify-center text-purple-400">
                                    <FaFilm className="text-xs" />
                                    <span className="text-[7px] font-black uppercase mt-0.5">JSON</span>
                                  </div>
                                ) : ad.media_type === 'iframe' ? (
                                  <div className="flex flex-col items-center justify-center text-cyan-400">
                                    <FaExternalLinkAlt className="text-[11px]" />
                                    <span className="text-[7px] font-black uppercase mt-0.5">IFRAME</span>
                                  </div>
                                ) : ad.media_type === 'custom_html' ||
                                  ad.media_type === 'html' ||
                                  ad.media_type === 'script' ? (
                                  <div className="flex flex-col items-center justify-center text-emerald-400">
                                    <FaCode className="text-xs" />
                                    <span className="text-[7px] font-black uppercase mt-0.5">
                                      {ad.media_type === 'script' ? 'JS' : 'HTML'}
                                    </span>
                                  </div>
                                ) : ad.media_type === 'vast_xml' || ad.media_type === 'vast' ? (
                                  <div className="flex flex-col items-center justify-center text-amber-400">
                                    <FaPlay className="text-[11px]" />
                                    <span className="text-[7px] font-black uppercase mt-0.5">VAST</span>
                                  </div>
                                ) : ad.media_type === 'native_card' ? (
                                  <div className="flex flex-col items-center justify-center text-amber-300">
                                    <FaLayerGroup className="text-xs" />
                                    <span className="text-[7px] font-black uppercase mt-0.5">CARD</span>
                                  </div>
                                ) : (
                                  <FaImage className="text-gray-500 text-sm" />
                                )}
                              </div>
                              <div className="min-w-0">
                                <div className="font-bold text-white truncate">{ad.title}</div>
                                <div className="flex items-center gap-1.5 mt-0.5">
                                  <span className="px-1.5 py-0.2 rounded bg-white/[0.06] text-gray-300 text-[10px] font-semibold">
                                    {getMediaTypeLabel(ad.media_type)}
                                  </span>
                                  {ad.hide_for_vip !== false && (
                                    <span className="px-1.5 py-0.2 rounded bg-amber-500/15 text-amber-300 text-[10px] font-bold">
                                      Ẩn VIP
                                    </span>
                                  )}
                                </div>
                                {safeTargetUrl ? (
                                  <a
                                    href={safeTargetUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="mt-1 text-[10px] text-amber-400 hover:underline inline-flex items-center gap-1 max-w-[220px] truncate"
                                  >
                                    <span className="truncate">{safeTargetUrl}</span>
                                    <FaExternalLinkAlt className="text-[8px] shrink-0" />
                                  </a>
                                ) : hasUnsafeTarget ? (
                                  <span className="mt-1 inline-flex items-center gap-1 text-[10px] text-rose-400 font-bold">
                                    <FaShieldAlt className="text-[9px]" />
                                    <span>Đường dẫn không an toàn (đã chặn)</span>
                                  </span>
                                ) : null}
                              </div>
                            </div>
                          </td>

                          {/* Placement & Size */}
                          <td className="py-3.5 px-4">
                            <div className="font-bold text-amber-200">
                              {getPositionLabel(ad.position)}
                            </div>
                            <div className="text-[10px] text-gray-400 mt-0.5 font-mono">
                              {ad.size_preset === 'custom' ||
                              (ad.width_px && ad.width_px > 0) ||
                              (ad.height_px && ad.height_px > 0)
                                ? `${ad.width_px || '?'}×${ad.height_px || '?'} px`
                                : presetMeta?.shortLabel || 'Tự động'}
                              {(ad.position === 'player_preroll' ||
                                ad.position === 'player_midroll' ||
                                ad.position === 'player_postroll') && (
                                <span className="ml-1.5 text-amber-300">
                                  •{' '}
                                  {(ad.skip_delay_seconds ?? 5) === 0
                                    ? 'Bỏ qua ngay'
                                    : `Bỏ qua ${ad.skip_delay_seconds ?? 5}s`}
                                </span>
                              )}
                            </div>
                          </td>

                          {/* Device Badge */}
                          <td className="py-3.5 px-4 text-center">
                            <span
                              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[10px] font-bold border ${
                                devTarget === 'desktop'
                                  ? 'bg-sky-500/10 text-sky-300 border-sky-500/30'
                                  : devTarget === 'mobile'
                                  ? 'bg-purple-500/10 text-purple-300 border-purple-500/30'
                                  : 'bg-gray-900 text-gray-300 border-gray-700'
                              }`}
                            >
                              {devTarget === 'desktop' ? (
                                <>
                                  <FaDesktop />
                                  <span>Máy tính</span>
                                </>
                              ) : devTarget === 'mobile' ? (
                                <>
                                  <FaMobileAlt />
                                  <span>Điện thoại</span>
                                </>
                              ) : (
                                <>
                                  <FaGlobe />
                                  <span>Tất cả</span>
                                </>
                              )}
                            </span>
                          </td>

                          {/* Real Metrics & Real CTR */}
                          <td className="py-3.5 px-4 text-center">
                            <div className="font-mono text-[11px] text-gray-200">
                              <span title="Lượt hiển thị">
                                {impressions.toLocaleString('vi-VN')} xem
                              </span>
                              <span className="mx-1 text-gray-600">/</span>
                              <span className="text-amber-300" title="Lượt nhấp">
                                {clicks.toLocaleString('vi-VN')} nhấp
                              </span>
                            </div>
                            <div className="mt-0.5 text-[11px] font-mono font-black text-emerald-400">
                              CTR {ctr}%
                            </div>
                          </td>

                          {/* Schedule & Priority */}
                          <td className="py-3.5 px-4 text-center">
                            <span
                              className={`inline-block px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                                schedule.tone === 'emerald'
                                  ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                                  : schedule.tone === 'amber'
                                  ? 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                                  : schedule.tone === 'rose'
                                  ? 'bg-rose-500/15 text-rose-300 border-rose-500/35'
                                  : 'bg-gray-900 text-gray-400 border-gray-700'
                              }`}
                            >
                              {schedule.label}
                            </span>
                            <div className="text-[10px] text-gray-400 font-mono mt-1">
                              Ưu tiên: {ad.priority ?? 50}
                            </div>
                          </td>

                          {/* Active Quick Toggle */}
                          <td className="py-3.5 px-4 text-center">
                            <button
                              type="button"
                              onClick={() => handleToggleActive(ad)}
                              className={`px-3 py-1 rounded-xl text-[10px] font-black border cursor-pointer transition ${
                                ad.is_active
                                  ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40 hover:bg-rose-500/20 hover:text-rose-300 hover:border-rose-500/40'
                                  : 'bg-gray-900 text-gray-400 border-gray-700 hover:bg-emerald-500/15 hover:text-emerald-300'
                              }`}
                            >
                              {ad.is_active ? 'Đang chạy' : 'Tạm tắt'}
                            </button>
                          </td>

                          {/* Actions */}
                          <td className="py-3.5 px-4 text-right whitespace-nowrap space-x-1.5">
                            <button
                              type="button"
                              onClick={() => openEditBuilder(ad)}
                              title="Chỉnh sửa & Xem trước"
                              className="p-2 rounded-xl bg-gray-900 hover:bg-amber-500 text-gray-300 hover:text-black border border-gray-800 cursor-pointer transition"
                            >
                              <FaEdit />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDeleteAd(ad)}
                              title="Xóa chiến dịch"
                              className="p-2 rounded-xl bg-gray-900 hover:bg-rose-600 text-gray-300 hover:text-white border border-gray-800 cursor-pointer transition"
                            >
                              <FaTrash />
                            </button>
                          </td>
                        </tr>
                      )
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default AdsManagerModule
