import React, { useState, useEffect, useCallback, useRef } from 'react'
import api, { extractApiError } from 'utils/api'
import { imageUrl, FALLBACK_POSTER, normalizeText, sanitizeBannerCtaLink } from 'utils'
import {
  parseHeroVideoSource,
  extractStrictYouTubeId,
  isValidYouTubeId,
  normalizeHeroVideoInput,
} from 'utils/heroVideo'
import { Movie as IMovie } from 'interfaces'
import {
  FaPaintBrush,
  FaImage,
  FaStar,
  FaUsers,
  FaSignInAlt,
  FaPlus,
  FaTrash,
  FaEdit,
  FaImages,
  FaCheck,
  FaCheckCircle,
  FaExclamationTriangle,
  FaTimes,
  FaSave,
  FaSlidersH,
  FaCrown,
  FaSyncAlt,
  FaSearch,
  FaFilter,
  FaLock,
  FaMagic,
  FaThumbtack,
  FaBolt,
  FaArrowUp,
  FaArrowDown,
  FaVideo,
  FaFilm,
  FaYoutube,
  FaUpload,
} from 'react-icons/fa'
import { HeroMediaStudioModal, HeroStudioTab } from './HeroMediaStudioModal'
import { ThemeStudio } from './ThemeStudio'
import { VipPromoBannerEditor } from './VipPromoBannerEditor'

export { ThemeStudio }

export type AppearanceSubTab =
  | 'theme'
  | 'hero'
  | 'vip_promo'
  | 'spotlight'
  | 'community'
  | 'login_wall'
  | 'spotlight_community'
  | 'hd_scan'

export interface AppearanceModuleProps {
  externalSubTab?: AppearanceSubTab
  hideSubTabs?: boolean
  onOpenAdsPromo?: () => void
}

interface HeroSettingsState {
  auto_swap_slides: boolean
  swap_interval_sec: number
  auto_fill_enabled: boolean
  auto_scan_enabled: boolean
  max_hero_slides: number
}

interface HeroScanStats {
  total_movies: number
  scanned_movies: number
  eligible_movies: number
  rejected_blurry_or_ratio: number
  pending_movies: number
  is_scanning_now: boolean
}

interface EligibleMovieOption {
  _id: string
  id?: string
  name: string
  origin_name?: string
  slug?: string
  year?: number | null
  poster_url?: string
  backdrop_url?: string
  backdrop_width?: number | null
  backdrop_height?: number | null
  backdrop_aspect_ratio?: number | null
  backdrop_sharpness?: number | null
  is_hero_eligible?: boolean
  hero_excluded?: boolean
  is_pinned_in_hero?: boolean
}

interface BannerItem {
  id: string
  movie?: IMovie | null
  movie_id?: string | null
  title: string
  subtitle: string
  badge: string
  badge_text?: string
  imageUrl: string
  custom_backdrop?: string
  custom_image_url?: string
  custom_image_file?: string
  hero_backdrop_url?: string
  mobile_backdrop_url?: string
  title_logo_url?: string
  hero_focal_x?: number
  hero_focal_y?: number
  image_focal_x: number
  image_focal_y: number
  image_scale: number
  is_pinned: boolean
  videoUrl?: string
  videoStart?: number
  videoEnd?: number
  hero_video_source_url?: string
  hero_video_desktop_url?: string
  hero_video_mobile_url?: string
  hero_video_duration?: number
  hero_video_clip_start?: number
  hero_video_clip_length?: number
  hero_video_status?: 'NONE' | 'PENDING' | 'PROCESSING' | 'READY' | 'FAILED'
  hero_video_error?: string
  ctaLink: string
  isActive: boolean
  order: number
  crop_transform?: any
}

interface SpotlightItem {
  id: string
  movieId: number | string
  title: string
  badge: string
  rating: string
}

const DEFAULT_HERO_SETTINGS: HeroSettingsState = {
  auto_swap_slides: true,
  swap_interval_sec: 7,
  auto_fill_enabled: true,
  auto_scan_enabled: true,
  max_hero_slides: 5,
}

const DEFAULT_HERO_STATS: HeroScanStats = {
  total_movies: 0,
  scanned_movies: 0,
  eligible_movies: 0,
  rejected_blurry_or_ratio: 0,
  pending_movies: 0,
  is_scanning_now: false,
}

const UNSAFE_URL_SCHEME_REGEX = /^(?:javascript|data|vbscript|file|blob):/i
const UNSAFE_MEDIA_CHARS_REGEX = /[<>"'`\s\\]/

function pickFirstText(...values: unknown[]): string {
  for (const val of values) {
    if (typeof val === 'string' && val.trim()) {
      return val.trim()
    }
  }
  return ''
}

function hasUnsafeUrlScheme(raw?: string | null): boolean {
  if (typeof raw !== 'string') return false
  const compact = raw.replace(/[\u0000-\u001F\u007F\s]+/g, '')
  if (!compact) return false
  return UNSAFE_URL_SCHEME_REGEX.test(compact)
}

function isValidExternalMediaUrl(raw?: string | null): boolean {
  if (typeof raw !== 'string') return true
  const trimmed = raw.trim()
  if (!trimmed) return true
  // Nếu là mã nhúng iframe hoặc URL video được parseHeroVideoSource nhận diện an toàn thì hợp lệ
  if (/<iframe[\s>]/i.test(trimmed)) {
    return Boolean(parseHeroVideoSource(trimmed))
  }
  if (/[\u0000-\u001F\u007F]/.test(trimmed)) return false
  if (UNSAFE_MEDIA_CHARS_REGEX.test(trimmed)) return false
  if (hasUnsafeUrlScheme(trimmed)) return false
  if (trimmed.startsWith('/')) {
    if (trimmed.startsWith('//') || trimmed.startsWith('/\\')) return false
    if (trimmed.includes('..')) return false
    try {
      if (decodeURIComponent(trimmed).includes('..')) return false
    } catch {
      return false
    }
    return true
  }
  try {
    const parsed = new URL(trimmed)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:'
  } catch {
    return false
  }
}

function detectTeaserVideoFormat(raw?: string | null): {
  kind: 'empty' | 'youtube' | 'bunny' | 'hls' | 'direct' | 'embed' | 'invalid'
  label: string
} {
  const trimmed = (raw || '').trim()
  if (!trimmed) return { kind: 'empty', label: '' }
  const parsed = parseHeroVideoSource(trimmed)
  if (!parsed) {
    return { kind: 'invalid', label: 'URL / Mã nhúng không hỗ trợ' }
  }
  if (parsed.kind === 'youtube') {
    return { kind: 'youtube', label: `YouTube (${parsed.videoId})` }
  }
  if (parsed.kind === 'bunny') {
    return { kind: 'bunny', label: `Bunny Stream (${parsed.libraryId})` }
  }
  if (parsed.kind === 'hls') {
    return { kind: 'hls', label: 'HLS (.m3u8)' }
  }
  if (parsed.kind === 'embed') {
    return { kind: 'embed', label: 'Mã nhúng (Iframe Embed)' }
  }
  return { kind: 'direct', label: 'Direct MP4/WebM' }
}

function getHeroVideoBadge(urlOrBanner?: string | BannerItem | null): {
  type: 'youtube' | 'bunny' | 'direct' | 'embed' | 'none'
  label: string
} {
  let url = ''
  if (typeof urlOrBanner === 'string') {
    url = urlOrBanner.trim()
  } else if (urlOrBanner && typeof urlOrBanner === 'object') {
    url = (
      urlOrBanner.videoUrl ||
      (urlOrBanner as any).hero_video_source_url ||
      (urlOrBanner as any).hero_video_desktop_url ||
      urlOrBanner.movie?.trailer_url ||
      ''
    ).trim()
  }
  if (!url) return { type: 'none', label: 'Chưa có Video' }

  const parsed = parseHeroVideoSource(url)
  if (!parsed) return { type: 'none', label: 'Chưa có Video' }

  if (parsed.kind === 'youtube') {
    return { type: 'youtube', label: 'YouTube Direct Ready' }
  }
  if (parsed.kind === 'bunny') {
    return { type: 'bunny', label: 'Bunny Stream Ready' }
  }
  if (parsed.kind === 'hls') {
    return { type: 'direct', label: 'HLS (.m3u8) Ready' }
  }
  if (parsed.kind === 'embed') {
    return { type: 'embed', label: 'Iframe Embed Ready' }
  }
  return { type: 'direct', label: 'Direct MP4/WebM Ready' }
}

function mapApiHeroBanner(item: any, idx: number): BannerItem {
  const movieObj = item.movie || null
  const resolvedImageUrl = pickFirstText(
    item.image_url,
    item.hero_backdrop_url,
    item.custom_backdrop,
    item.custom_image_url,
    item.resolved_image_url,
    movieObj?.hero_backdrop_url,
    movieObj?.backdrop_url,
    movieObj?.poster_url
  )
  const heroBackdropUrl = pickFirstText(
    item.hero_backdrop_url,
    item.image_url,
    item.custom_backdrop,
    item.custom_image_url,
    item.resolved_image_url,
    movieObj?.hero_backdrop_url
  )
  const mobileBackdropUrl = pickFirstText(
    item.hero_mobile_backdrop_url,
    item.mobile_backdrop_url,
    movieObj?.hero_mobile_backdrop_url,
    movieObj?.mobile_backdrop_url
  )
  const titleLogoUrl = pickFirstText(item.title_logo_url, movieObj?.title_logo_url)
  const heroFocalX =
    typeof item.hero_focal_x === 'number'
      ? item.hero_focal_x
      : typeof item.image_focal_x === 'number'
      ? item.image_focal_x
      : 50
  const heroFocalY =
    typeof item.hero_focal_y === 'number'
      ? item.hero_focal_y
      : typeof item.image_focal_y === 'number'
      ? item.image_focal_y
      : 20
  const resolvedVideoUrl = pickFirstText(
    item.video_url,
    item.preview_video_url,
    item.hero_video_source_url,
    item.resolved_video_url,
    item.video_preview_url
  )
  const resolvedSubtitle = normalizeText(
    pickFirstText(
      item.resolved_description,
      item.description,
      item.subtitle,
      movieObj?.description,
      movieObj?.origin_name
    )
  )
  const resolvedCtaLink = sanitizeBannerCtaLink(
    pickFirstText(
      item.resolved_cta_link,
      item.cta_link,
      movieObj?.slug ? `/movie/${movieObj.slug}` : ''
    ),
    '/phimhay'
  )
  const resolvedTitle = normalizeText(
    pickFirstText(item.title, movieObj?.name) || 'Hero Banner'
  )
  const rawBadge =
    typeof item.badge_text === 'string'
      ? item.badge_text.trim()
      : pickFirstText(item.badge)
  const resolvedBadge = normalizeText(
    rawBadge || (item.is_pinned ? 'ĐÃ GHIM' : 'HOT')
  )
  const videoStart = Number(item.preview_start_sec ?? item.preview_start ?? 0)
  const videoDuration = Number(item.preview_duration_sec ?? 20)
  const videoEnd =
    item.preview_end !== undefined && item.preview_end !== null
      ? Number(item.preview_end)
      : videoStart + videoDuration

  return {
    id: String(item.id || item._id),
    movie: movieObj,
    movie_id: item.movie_id ? String(item.movie_id) : movieObj?._id ? String(movieObj._id) : null,
    title: resolvedTitle,
    subtitle: resolvedSubtitle,
    badge: resolvedBadge,
    badge_text: normalizeText(rawBadge),
    imageUrl: resolvedImageUrl,
    custom_backdrop: item.custom_backdrop || '',
    custom_image_url: item.custom_image_url || '',
    custom_image_file: item.custom_image_file || '',
    hero_backdrop_url: heroBackdropUrl,
    mobile_backdrop_url: mobileBackdropUrl,
    title_logo_url: titleLogoUrl,
    hero_focal_x: heroFocalX,
    hero_focal_y: heroFocalY,
    image_focal_x: typeof item.image_focal_x === 'number' ? item.image_focal_x : heroFocalX,
    image_focal_y: typeof item.image_focal_y === 'number' ? item.image_focal_y : heroFocalY,
    image_scale: typeof item.image_scale === 'number' ? item.image_scale : 1.0,
    is_pinned: Boolean(item.is_pinned),
    videoUrl: resolvedVideoUrl,
    videoStart,
    videoEnd,
    hero_video_source_url: pickFirstText(
      item.hero_video_source_url,
      item.video_url,
      item.preview_video_url,
      resolvedVideoUrl
    ),
    hero_video_desktop_url: item.hero_video_desktop_url || '',
    hero_video_mobile_url: item.hero_video_mobile_url || '',
    hero_video_duration: Number(item.hero_video_duration ?? 0),
    hero_video_clip_start: Number(item.hero_video_clip_start ?? 0),
    hero_video_clip_length: Number(item.hero_video_clip_length ?? 35),
    hero_video_status: item.hero_video_status || 'NONE',
    hero_video_error: item.hero_video_error || '',
    ctaLink: resolvedCtaLink,
    isActive: item.is_active !== false,
    order: Number(item.order ?? idx + 1),
    crop_transform: item.crop_transform || undefined,
  }
}

function generateUUID(): string {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) {
    return crypto.randomUUID()
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
    const r = (Math.random() * 16) | 0
    const v = c === 'x' ? r : (r & 0x3) | 0x8
    return v.toString(16)
  })
}

export const AppearanceModule: React.FC<AppearanceModuleProps> = ({
  externalSubTab,
  hideSubTabs = false,
  onOpenAdsPromo,
}) => {
  const [activeSubTab, setActiveSubTab] = useState<AppearanceSubTab>(externalSubTab || 'theme')

  useEffect(() => {
    if (externalSubTab) {
      setActiveSubTab(externalSubTab)
    }
  }, [externalSubTab])
  const [loading, setLoading] = useState<boolean>(true)
  const [saving, setSaving] = useState<boolean>(false)
  const [saveToast, setSaveToast] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)

  // 1. Hero Banners State & Quality Gate Controls
  const [banners, setBanners] = useState<BannerItem[]>([])
  const [heroSettings, setHeroSettings] = useState<HeroSettingsState>(DEFAULT_HERO_SETTINGS)
  const [heroStats, setHeroStats] = useState<HeroScanStats>(DEFAULT_HERO_STATS)
  const [savingSettings, setSavingSettings] = useState<boolean>(false)
  const [isScanningBatch, setIsScanningBatch] = useState<boolean>(false)
  const [isAutoPicking, setIsAutoPicking] = useState<boolean>(false)

  // Eligible Movies Finder State
  const [movieSearchQuery, setMovieSearchQuery] = useState<string>('')
  const [onlySharpFilter, setOnlySharpFilter] = useState<boolean>(false)
  const [eligibleMovies, setEligibleMovies] = useState<EligibleMovieOption[]>([])
  const [eligiblePage, setEligiblePage] = useState<number>(1)
  const [eligibleTotal, setEligibleTotal] = useState<number>(0)
  const [eligibleHasMore, setEligibleHasMore] = useState<boolean>(false)
  const [isSearchingMovies, setIsSearchingMovies] = useState<boolean>(false)
  const [isLoadingMoreMovies, setIsLoadingMoreMovies] = useState<boolean>(false)
  const [isSearchOpen, setIsSearchOpen] = useState<boolean>(true)
  const [addingMovieId, setAddingMovieId] = useState<string | null>(null)

  const settingsDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const searchDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  // Modals for Banner Edit, Cropper & Video Trimmer
  const [editingBanner, setEditingBanner] = useState<BannerItem | null>(null)
  const [isBannerModalOpen, setIsBannerModalOpen] = useState<boolean>(false)
  const [isSavingBanner, setIsSavingBanner] = useState<boolean>(false)
  const [bannerPreviewError, setBannerPreviewError] = useState<boolean>(false)
  const [bannerPreviewLoaded, setBannerPreviewLoaded] = useState<boolean>(false)
  const [bannerModalError, setBannerModalError] = useState<string | null>(null)
  const [isUploadingVideo, setIsUploadingVideo] = useState<boolean>(false)
  const [videoUploadSuccessMsg, setVideoUploadSuccessMsg] = useState<string | null>(null)
  const videoFileInputRef = useRef<HTMLInputElement | null>(null)
  const [studioModal, setStudioModal] = useState<{
    banner: BannerItem
    tab: HeroStudioTab
  } | null>(null)

  useEffect(() => {
    setBannerPreviewError(false)
    setBannerPreviewLoaded(false)
  }, [editingBanner?.imageUrl, isBannerModalOpen])

  useEffect(() => {
    if (!isBannerModalOpen) {
      setBannerModalError(null)
      setVideoUploadSuccessMsg(null)
      setIsUploadingVideo(false)
    }
  }, [isBannerModalOpen])

  // 2. Spotlight Section State
  const [spotlightConfig, setSpotlightConfig] = useState({
    enabled: true,
    title: 'Tiêu Điểm Điện Ảnh',
    subtitle: 'Những siêu phẩm điện ảnh được tinh chọn kỹ lưỡng, chất lượng 4K đỉnh cao',
    autoCycleSeconds: 8,
    ambientGlow: true,
    showRating: true,
    items: [] as SpotlightItem[],
  })
  const [newSpotlightTitle, setNewSpotlightTitle] = useState('')
  const [newSpotlightBadge, setNewSpotlightBadge] = useState('HOT')

  // 3. Community & Ranking State
  const [communityConfig, setCommunityConfig] = useState({
    enabled: true,
    showReviewsTicker: true,
    showLeaderboard: true,
    rankingCriteria: 'views' as 'views' | 'rating' | 'bookmarks',
    maxItems: 10,
    sectionTitle: 'Cộng Đồng & Bảng Xếp Hạng Tuần',
  })

  // 4. Login Wall State
  const [loginWallConfig, setLoginWallConfig] = useState({
    mode: 'backdrop' as 'backdrop' | 'mosaic',
    backdropUrl: '',
    darkness: 65, // 40% - 85%
    blur: 4, // 0 - 20px
    mosaicSpeed: 'normal' as 'slow' | 'normal' | 'fast',
  })

  // Fetch Hero Settings & Quality Gate Stats
  const fetchHeroSettingsAndStats = useCallback(async () => {
    try {
      const res = await api.get('/api/admin-suite/hero-banners/settings/')
      if (res?.data?.settings) {
        setHeroSettings((prev) => ({
          ...prev,
          ...res.data.settings,
        }))
      }
      if (res?.data?.stats) {
        setHeroStats((prev) => ({
          ...prev,
          ...res.data.stats,
        }))
      }
    } catch {
      // Silent fallback if backend unavailable
    }
  }, [])

  // Fetch Hero Banners List
  const fetchHeroBanners = useCallback(async () => {
    try {
      const res = await api.get(`/api/admin-suite/hero-banners/?_t=${Date.now()}`)
      const rawList = Array.isArray(res?.data)
        ? res.data
        : Array.isArray(res?.data?.items)
        ? res.data.items
        : Array.isArray(res?.data?.results)
        ? res.data.results
        : null
      if (rawList) {
        setBanners(rawList.map(mapApiHeroBanner))
      }
    } catch {
      try {
        const fallbackRes = await api.get(`/api/appearance/hero-banners/?all=true&_t=${Date.now()}`)
        const rawFallback = Array.isArray(fallbackRes?.data)
          ? fallbackRes.data
          : Array.isArray(fallbackRes?.data?.items)
          ? fallbackRes.data.items
          : Array.isArray(fallbackRes?.data?.results)
          ? fallbackRes.data.results
          : null
        if (rawFallback) {
          setBanners(rawFallback.map(mapApiHeroBanner))
        }
      } catch {
        // Keep current list on offline fallback
      }
    }
  }, [])

  // Load Initial Appearance Config + Hero Admin Data
  useEffect(() => {
    const fetchConfig = async () => {
      try {
        setLoading(true)
        const [res, settingsRes, bannersRes] = await Promise.allSettled([
          api.get('/api/appearance/config/'),
          api.get('/api/admin-suite/hero-banners/settings/'),
          api.get(`/api/admin-suite/hero-banners/?_t=${Date.now()}`),
        ])
        if (res.status === 'fulfilled' && res.value?.data) {
          const d = res.value.data
          if (d.spotlight) setSpotlightConfig((prev) => ({ ...prev, ...d.spotlight }))
          if (d.community) setCommunityConfig((prev) => ({ ...prev, ...d.community }))
          if (d.loginWall) setLoginWallConfig((prev) => ({ ...prev, ...d.loginWall }))
        }
        if (settingsRes.status === 'fulfilled' && settingsRes.value?.data) {
          if (settingsRes.value.data.settings) {
            setHeroSettings((prev) => ({ ...prev, ...settingsRes.value.data.settings }))
          }
          if (settingsRes.value.data.stats) {
            setHeroStats((prev) => ({ ...prev, ...settingsRes.value.data.stats }))
          }
        }
        if (bannersRes.status === 'fulfilled' && bannersRes.value?.data) {
          const bData = bannersRes.value.data
          const rawBanners = Array.isArray(bData)
            ? bData
            : Array.isArray(bData?.items)
            ? bData.items
            : Array.isArray(bData?.results)
            ? bData.results
            : null
          if (rawBanners) {
            setBanners(rawBanners.map(mapApiHeroBanner))
          }
        }
      } catch {
        // Fallback to defaults
      } finally {
        setLoading(false)
      }
    }
    fetchConfig()

    return () => {
      if (settingsDebounceRef.current) clearTimeout(settingsDebounceRef.current)
      if (searchDebounceRef.current) clearTimeout(searchDebounceRef.current)
    }
  }, [])

  // Refresh Hero data whenever user switches to Hero or HD Scan tab
  useEffect(() => {
    if (activeSubTab === 'hero' || activeSubTab === 'hd_scan') {
      fetchHeroSettingsAndStats()
      fetchHeroBanners()
    }
  }, [activeSubTab, fetchHeroSettingsAndStats, fetchHeroBanners])

  // Eligible Movies Autocomplete Search & Full Catalog Pagination
  const searchEligibleMovies = useCallback(
    async (query: string, onlySharp: boolean, page = 1, append = false) => {
      if (append) {
        setIsLoadingMoreMovies(true)
      } else {
        setIsSearchingMovies(true)
      }
      try {
        const q = encodeURIComponent(query.trim())
        const sharpParam = onlySharp ? '1' : '0'
        const res = await api.get(
          `/api/admin-suite/hero-banners/eligible-movies/?q=${q}&only_sharp=${sharpParam}&page=${page}&page_size=24&paginated=1`
        )
        const d = res?.data
        const list: EligibleMovieOption[] = Array.isArray(d)
          ? d
          : Array.isArray(d?.items)
          ? d.items
          : Array.isArray(d?.results)
          ? d.results
          : []
        const total =
          typeof d?.total === 'number'
            ? d.total
            : typeof d?.count === 'number'
            ? d.count
            : list.length
        const hasMore =
          typeof d?.has_more === 'boolean'
            ? d.has_more
            : typeof d?.pages === 'number'
            ? page < d.pages
            : list.length >= 24

        setEligibleMovies((prev) => {
          if (!append) return list
          const seen = new Set(prev.map((m) => String(m._id || m.id)))
          const uniqueNext = list.filter((m) => !seen.has(String(m._id || m.id)))
          return [...prev, ...uniqueNext]
        })
        setEligiblePage(page)
        setEligibleTotal(total)
        setEligibleHasMore(hasMore)
      } catch {
        if (!append) {
          setEligibleMovies([])
          setEligibleTotal(0)
          setEligibleHasMore(false)
        }
      } finally {
        setIsSearchingMovies(false)
        setIsLoadingMoreMovies(false)
      }
    },
    []
  )

  useEffect(() => {
    if (activeSubTab !== 'hero' && activeSubTab !== 'hd_scan') return
    if (!isSearchOpen && !movieSearchQuery.trim()) return

    if (searchDebounceRef.current) clearTimeout(searchDebounceRef.current)
    searchDebounceRef.current = setTimeout(() => {
      searchEligibleMovies(movieSearchQuery, onlySharpFilter, 1, false)
    }, 250)

    return () => {
      if (searchDebounceRef.current) clearTimeout(searchDebounceRef.current)
    }
  }, [activeSubTab, isSearchOpen, movieSearchQuery, onlySharpFilter, searchEligibleMovies])

  // Patch Hero Settings helper
  const commitHeroSettingsPatch = async (partial: Partial<HeroSettingsState>) => {
    setSavingSettings(true)
    try {
      const res = await api.patch('/api/admin-suite/hero-banners/settings/', partial)
      const nextSettings = res?.data?.settings ?? res?.data
      if (nextSettings && typeof nextSettings === 'object') {
        setHeroSettings((prev) => ({ ...prev, ...nextSettings }))
      }
      setSaveToast({ type: 'ok', text: 'Đã cập nhật cấu hình điều phối Hero Banner!' })
      return true
    } catch (err: any) {
      setSaveToast({
        type: 'err',
        text: extractApiError(err),
      })
      return false
    } finally {
      setSavingSettings(false)
    }
  }

  const handleToggleHeroSetting = async (
    key: 'auto_swap_slides' | 'auto_fill_enabled' | 'auto_scan_enabled'
  ) => {
    const prevVal = heroSettings[key]
    const nextVal = !prevVal
    setHeroSettings((prev) => ({ ...prev, [key]: nextVal }))
    const ok = await commitHeroSettingsPatch({ [key]: nextVal })
    if (!ok) {
      setHeroSettings((prev) => ({ ...prev, [key]: prevVal }))
    }
  }

  const handleNumericHeroSettingChange = (
    key: 'swap_interval_sec' | 'max_hero_slides',
    rawValue: number,
    min: number,
    max: number
  ) => {
    const clamped = Math.min(max, Math.max(min, Number.isNaN(rawValue) ? min : rawValue))
    setHeroSettings((prev) => ({ ...prev, [key]: clamped }))

    if (settingsDebounceRef.current) clearTimeout(settingsDebounceRef.current)
    settingsDebounceRef.current = setTimeout(() => {
      commitHeroSettingsPatch({ [key]: clamped })
    }, 500)
  }

  // Trigger 40-Movie Batch Scan
  const handleTriggerScanBatch = async () => {
    if (isScanningBatch) return
    setIsScanningBatch(true)
    setSaveToast(null)
    try {
      const res = await api.post('/api/admin-suite/hero-banners/scan-batch/', { batch_size: 40 })
      await fetchHeroSettingsAndStats()
      const scannedCount = res?.data?.scanned ?? res?.data?.processed ?? 40
      const eligibleCount = res?.data?.eligible
      setSaveToast({
        type: 'ok',
        text:
          eligibleCount !== undefined
            ? `Đã quét xong ${scannedCount} phim (${eligibleCount} phim đạt chuẩn HD)!`
            : 'Đã hoàn tất đợt quét chất lượng 40 phim tiếp theo!',
      })
    } catch (err: any) {
      setSaveToast({
        type: 'err',
        text: extractApiError(err),
      })
    } finally {
      setIsScanningBatch(false)
    }
  }

  // Add Eligible Movie to Hero Banners
  const handleAddEligibleMovie = async (movieItem: EligibleMovieOption) => {
    const targetId = String(movieItem._id || movieItem.id || '')
    if (!targetId) return
    setAddingMovieId(targetId)
    try {
      const movieImage = movieItem.backdrop_url || movieItem.poster_url || ''
      const postRes = await api.post('/api/admin-suite/hero-banners/', {
        movie_id: targetId,
        title: normalizeText(movieItem.name),
        badge_text: '',
        image_url: movieImage,
        custom_backdrop: movieImage,
        hero_backdrop_url: movieImage,
        is_pinned: true,
        is_active: true,
        order: banners.length + 1,
      })
      if (postRes?.data && (postRes.data.id || postRes.data._id)) {
        const mapped = mapApiHeroBanner(postRes.data, banners.length)
        setBanners((prev) => {
          const exists = prev.some((b) => b.id === mapped.id)
          return exists ? prev.map((b) => (b.id === mapped.id ? mapped : b)) : [...prev, mapped]
        })
      }
      setEligibleMovies((prev) =>
        prev.map((m) =>
          String(m._id || m.id) === targetId ? { ...m, is_pinned_in_hero: true } : m
        )
      )
      await fetchHeroBanners()
      setSaveToast({
        type: 'ok',
        text: `Đã thêm phim "${movieItem.name}" vào danh sách Hero Banner!`,
      })
    } catch (err: any) {
      setSaveToast({
        type: 'err',
        text: extractApiError(err),
      })
    } finally {
      setAddingMovieId(null)
    }
  }

  // Reorder Hero Banners (Up / Down)
  const handleMoveBannerOrder = async (bannerId: string, direction: 'up' | 'down') => {
    const idx = banners.findIndex((b) => b.id === bannerId)
    if (idx < 0) return
    const targetIdx = direction === 'up' ? idx - 1 : idx + 1
    if (targetIdx < 0 || targetIdx >= banners.length) return

    const prevBanners = banners
    const reordered = [...banners]
    const [moved] = reordered.splice(idx, 1)
    reordered.splice(targetIdx, 0, moved)
    const normalized = reordered.map((b, i) => ({ ...b, order: i + 1 }))
    setBanners(normalized)

    try {
      await api.post('/api/admin-suite/hero-banners/reorder/', {
        order_ids: normalized.map((b) => b.id),
        ordered_ids: normalized.map((b) => b.id),
      })
      setSaveToast({ type: 'ok', text: 'Đã cập nhật thứ tự slide Hero Banner!' })
    } catch {
      try {
        await Promise.all(
          normalized.map((b) =>
            api.patch(`/api/admin-suite/hero-banners/${b.id}/`, { order: b.order })
          )
        )
        setSaveToast({ type: 'ok', text: 'Đã cập nhật thứ tự slide Hero Banner!' })
      } catch (err: any) {
        setBanners(prevBanners)
        setSaveToast({
          type: 'err',
          text: extractApiError(err) || 'Không thể cập nhật thứ tự slide Hero Banner!',
        })
      }
    }
  }

  // Quick Action: Auto-Pick 5 Sharpest Movies
  const handleAutoPickSharpest = async () => {
    if (isAutoPicking) return
    setIsAutoPicking(true)
    setSaveToast(null)
    try {
      await api.post('/api/admin-suite/hero-banners/', {
        action: 'random_sharp',
        count: 5,
      })
      await fetchHeroBanners()
      setSaveToast({
        type: 'ok',
        text: 'Đã tự động chọn 5 phim có điểm nét HD cao nhất vào Hero Banner!',
      })
    } catch (err: any) {
      setSaveToast({
        type: 'err',
        text: extractApiError(err),
      })
    } finally {
      setIsAutoPicking(false)
    }
  }

  // Save full configuration
  const handleSaveAllConfig = async () => {
    setSaving(true)
    setSaveToast(null)
    const payload = {
      heroBanners: banners,
      hero_banners: banners.map((b) => ({
        title: b.title,
        custom_backdrop: b.imageUrl,
        preview_video_url: b.videoUrl,
        preview_start: b.videoStart || 0,
        preview_end: b.videoEnd || 15,
        is_active: b.isActive,
        order: b.order,
      })),
      spotlight: {
        ...spotlightConfig,
        is_active: spotlightConfig.enabled,
        section_title: spotlightConfig.title,
      },
      community: {
        ...communityConfig,
        is_enabled: communityConfig.enabled,
        section_title: communityConfig.sectionTitle,
      },
      loginWall: loginWallConfig,
      login_mode: loginWallConfig.mode === 'backdrop' ? 'custom_backdrop' : 'poster_mosaic',
      login_backdrop_url: loginWallConfig.backdropUrl,
      login_overlay_darkness: loginWallConfig.darkness / 100,
      updatedAt: new Date().toISOString(),
    }

    try {
      await api.put('/api/appearance/config/', payload)
      setSaveToast({ type: 'ok', text: 'Đã lưu toàn bộ cấu hình Appearance Studio thành công!' })
    } catch (err: any) {
      setSaveToast({
        type: 'err',
        text: extractApiError(err),
      })
    } finally {
      setSaving(false)
    }
  }

  // --- Hero Banner Handlers ---
  const handleOpenAddBanner = () => {
    setEditingBanner({
      id: generateUUID(),
      title: '',
      subtitle: '',
      badge: 'MỚI CẬP NHẬT',
      badge_text: 'MỚI CẬP NHẬT',
      imageUrl: '',
      image_focal_x: 50,
      image_focal_y: 50,
      image_scale: 1.0,
      is_pinned: true,
      videoUrl: '',
      videoStart: 0,
      videoEnd: 15,
      hero_video_source_url: '',
      hero_video_clip_start: 0,
      hero_video_clip_length: 35,
      hero_video_status: 'NONE',
      ctaLink: '/phimhay',
      isActive: true,
      order: banners.length + 1,
    })
    setIsBannerModalOpen(true)
  }

  const handleVideoFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file || !editingBanner) return
    e.target.value = ''

    const isSavedBanner = banners.some((b) => String(b.id) === String(editingBanner.id))
    if (!isSavedBanner) {
      setBannerModalError('Vui lòng bấm "Lưu thay đổi" để tạo Banner trên máy chủ trước khi tải Video lên.')
      return
    }

    setIsUploadingVideo(true)
    setBannerModalError(null)
    setVideoUploadSuccessMsg(null)

    const formData = new FormData()
    formData.append('video', file)
    formData.append('file', file)

    const adminToken =
      typeof window !== 'undefined' ? localStorage.getItem('meophim_admin_token') || '' : ''
    const customHeaders: Record<string, string> = {}
    if (adminToken) {
      customHeaders['Authorization'] = `Bearer ${adminToken}`
    }

    try {
      const res = await api.post(
        `/api/admin-suite/hero-banners/${editingBanner.id}/upload-video/`,
        formData,
        { headers: customHeaders }
      )
      const resData: any = res?.data

      const uploadedUrl =
        resData?.video_url ||
        resData?.url ||
        resData?.hero_video_source_url ||
        (resData?.item && (resData.item.video_url || resData.item.hero_video_source_url))
      if (!uploadedUrl) {
        throw new Error(resData?.detail || 'Máy chủ không phản hồi đường dẫn video sau khi tải lên!')
      }

      // Update editing banner form inputs
      setEditingBanner((prev) => {
        if (!prev) return null
        return {
          ...prev,
          videoUrl: uploadedUrl,
          hero_video_source_url: uploadedUrl,
          hero_video_status: 'READY',
        }
      })

      // Update local banner list state so video plays immediately
      setBanners((prev) =>
        prev.map((b) =>
          b.id === editingBanner.id
            ? {
                ...b,
                videoUrl: uploadedUrl,
                hero_video_source_url: uploadedUrl,
                hero_video_status: 'READY',
              }
            : b
        )
      )

      setVideoUploadSuccessMsg(
        '✓ Video tải lên trực tiếp (Tối ưu 0ms, không quảng cáo/control YouTube)'
      )
      setSaveToast({
        type: 'ok',
        text: 'Tải file video teaser thành công!',
      })
    } catch (err: any) {
      const msg = extractApiError(err) || err?.message || 'Tải video lên máy chủ thất bại!'
      setBannerModalError(msg)
      setSaveToast({
        type: 'err',
        text: msg,
      })
    } finally {
      setIsUploadingVideo(false)
    }
  }

  const handleSaveBannerModal = async () => {
    if (!editingBanner || isSavingBanner) return
    const cleanTitle = normalizeText(editingBanner.title || '').trim()
    if (!cleanTitle) {
      const msg = 'Vui lòng nhập tiêu đề cho Hero Banner!'
      setBannerModalError(msg)
      setSaveToast({ type: 'err', text: msg })
      return
    }

    const cleanImageUrl = (editingBanner.imageUrl || '').trim()
    const cleanVideoUrl = (editingBanner.videoUrl || '').trim()
    const rawCtaLink = (editingBanner.ctaLink || '').trim()

    if (cleanImageUrl && !isValidExternalMediaUrl(cleanImageUrl)) {
      const msg =
        'URL hình ảnh không hợp lệ! Chỉ chấp nhận http://, https:// hoặc đường dẫn nội bộ (/...), không chấp nhận javascript:, data: hoặc blob:.'
      setBannerModalError(msg)
      setSaveToast({ type: 'err', text: msg })
      return
    }

    const normalizedVideoUrl = cleanVideoUrl ? normalizeHeroVideoInput(cleanVideoUrl) : ''
    const parsedHeroSource = cleanVideoUrl ? parseHeroVideoSource(cleanVideoUrl) : null

    if (cleanVideoUrl && (!isValidExternalMediaUrl(cleanVideoUrl) || !parsedHeroSource)) {
      const msg =
        'URL video teaser không hợp lệ hoặc không được hỗ trợ! Hệ thống hỗ trợ YouTube, Bunny.net (/play/ hoặc /embed/), link CDN (.mp4, .webm, .m3u8 kèm token) và mã nhúng <iframe ...></iframe>.'
      setBannerModalError(msg)
      setSaveToast({ type: 'err', text: msg })
      return
    }

    if (
      rawCtaLink &&
      (hasUnsafeUrlScheme(rawCtaLink) ||
        sanitizeBannerCtaLink(rawCtaLink, '__INVALID_CTA__') === '__INVALID_CTA__')
    ) {
      const msg =
        'Đường dẫn CTA không hợp lệ! Chỉ chấp nhận đường dẫn nội bộ (/...) hoặc http(s)://, không chấp nhận javascript:, data: hoặc blob:.'
      setBannerModalError(msg)
      setSaveToast({ type: 'err', text: msg })
      return
    }

    setBannerModalError(null)
    setIsSavingBanner(true)

    const existsInState = banners.some((b) => b.id === editingBanner.id)
    const cleanSubtitle = normalizeText(editingBanner.subtitle || '').trim()
    const cleanCtaLink = rawCtaLink ? sanitizeBannerCtaLink(rawCtaLink, '/phimhay') : '/phimhay'
    const apiPayload = {
      title: cleanTitle,
      subtitle: cleanSubtitle.slice(0, 500),
      description: cleanSubtitle,
      badge_text: normalizeText(editingBanner.badge_text || '').trim(),
      cta_link: cleanCtaLink,
      image_url: cleanImageUrl,
      custom_backdrop: cleanImageUrl,
      hero_backdrop_url: cleanImageUrl,
      video_url: normalizedVideoUrl,
      preview_video_url: normalizedVideoUrl,
      hero_video_source_url: normalizedVideoUrl,
      hero_video_clip_start: editingBanner.hero_video_clip_start ?? 0,
      hero_video_clip_length: editingBanner.hero_video_clip_length ?? 35,
      is_active: editingBanner.isActive,
      is_pinned: editingBanner.is_pinned,
      order: editingBanner.order,
    }

    try {
      const savedRes = existsInState
        ? await api.patch(`/api/admin-suite/hero-banners/${editingBanner.id}/`, apiPayload)
        : await api.post('/api/admin-suite/hero-banners/', apiPayload)

      const savedItem = savedRes?.data?.item || savedRes?.data?.banner || savedRes?.data
      if (savedItem && (savedItem.id || savedItem._id)) {
        const mapped = mapApiHeroBanner(savedItem, Math.max(0, (editingBanner.order || 1) - 1))
        setBanners((prev) => {
          const found = prev.some((b) => b.id === mapped.id || b.id === editingBanner.id)
          if (found) {
            return prev.map((b) => (b.id === mapped.id || b.id === editingBanner.id ? mapped : b))
          }
          return [...prev, mapped]
        })
      } else {
        const fallbackBanner: BannerItem = {
          ...editingBanner,
          title: cleanTitle,
          subtitle: cleanSubtitle,
          badge: normalizeText(editingBanner.badge_text || '') || (editingBanner.is_pinned ? 'ĐÃ GHIM' : 'HOT'),
          badge_text: normalizeText(editingBanner.badge_text || ''),
          imageUrl: cleanImageUrl,
          custom_backdrop: cleanImageUrl,
          hero_backdrop_url: cleanImageUrl,
          videoUrl: normalizedVideoUrl,
          hero_video_source_url: normalizedVideoUrl,
          ctaLink: cleanCtaLink,
        }
        setBanners((prev) => {
          const found = prev.some((b) => b.id === fallbackBanner.id)
          if (found) {
            return prev.map((b) => (b.id === fallbackBanner.id ? fallbackBanner : b))
          }
          return [...prev, fallbackBanner]
        })
      }

      await fetchHeroBanners()
      setSaveToast({ type: 'ok', text: 'Đã lưu thông tin Hero Banner!' })
      setIsBannerModalOpen(false)
      setEditingBanner(null)
    } catch (err: any) {
      const msg = extractApiError(err) || 'Không thể lưu thông tin Hero Banner!'
      setBannerModalError(msg)
      setSaveToast({
        type: 'err',
        text: msg,
      })
    } finally {
      setIsSavingBanner(false)
    }
  }

  const handleDeleteBanner = async (id: string) => {
    try {
      await api.delete(`/api/admin-suite/hero-banners/${id}/`)
      setBanners((prev) => prev.filter((b) => b.id !== id))
      setSaveToast({ type: 'ok', text: 'Đã xóa slide Hero Banner!' })
    } catch (err: any) {
      setSaveToast({
        type: 'err',
        text: extractApiError(err) || 'Không thể xóa slide Hero Banner!',
      })
    }
  }

  const handleToggleBannerActive = async (id: string) => {
    const target = banners.find((b) => b.id === id)
    if (!target) return
    const nextActive = !target.isActive

    setBanners((prev) =>
      prev.map((b) => (b.id === id ? { ...b, isActive: nextActive } : b))
    )

    try {
      await api.patch(`/api/admin-suite/hero-banners/${id}/`, { is_active: nextActive })
    } catch {
      // Revert if server rejects
      setBanners((prev) =>
        prev.map((b) => (b.id === id ? { ...b, isActive: target.isActive } : b))
      )
      setSaveToast({ type: 'err', text: 'Không thể cập nhật trạng thái hiển thị slide!' })
    }
  }

  // --- Spotlight Handlers ---
  const handleAddSpotlightItem = () => {
    if (!newSpotlightTitle.trim()) return
    const newItem: SpotlightItem = {
      id: `spot-${Date.now()}`,
      movieId: Date.now(),
      title: newSpotlightTitle.trim(),
      badge: newSpotlightBadge || 'HOT',
      rating: '9.2',
    }
    setSpotlightConfig((prev) => ({
      ...prev,
      items: [...prev.items, newItem],
    }))
    setNewSpotlightTitle('')
  }

  const handleRemoveSpotlightItem = (id: string) => {
    setSpotlightConfig((prev) => ({
      ...prev,
      items: prev.items.filter((i) => i.id !== id),
    }))
  }

  return (
    <div className="w-full space-y-6 text-gray-200">
      {/* 1. TOP NAVIGATION HEADER */}
      {!hideSubTabs ? (
        <div className="p-6 rounded-3xl bg-[var(--bg-surface)] border border-amber-500/25 shadow-2xl flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="text-xl sm:text-2xl font-black text-white flex items-center space-x-2.5">
              <span className="p-2 rounded-2xl bg-amber-500/10 border border-amber-500/30 text-amber-400">
                <FaPaintBrush />
              </span>
              <span>Studio Giao Diện & Trải Nghiệm (Appearance Studio)</span>
            </h2>
            <p className="text-xs sm:text-sm text-gray-400 mt-1">
              Điều phối Theme màu sắc, Hero Banners 4K, Tiêu Điểm Spotlight, Cộng Đồng & Màn hình Đăng nhập
            </p>
          </div>

          {/* Global Save Button */}
          <button
            type="button"
            disabled={saving}
            onClick={handleSaveAllConfig}
            className="px-6 py-2.5 rounded-2xl bg-gradient-to-r from-amber-500 via-amber-400 to-yellow-500 hover:from-amber-400 hover:to-yellow-400 text-black font-extrabold text-xs uppercase tracking-wider shadow-[0_0_20px_rgba(245,158,11,0.4)] transition flex items-center space-x-2"
          >
            {saving ? (
              <>
                <div className="w-3.5 h-3.5 border-2 border-black border-t-transparent rounded-full animate-spin" />
                <span>Đang Lưu Cấu Hình...</span>
              </>
            ) : (
              <>
                <FaSave />
                <span>Lưu Toàn Bộ Studio</span>
              </>
            )}
          </button>
        </div>
      ) : (activeSubTab === 'spotlight' ||
          activeSubTab === 'community' ||
          activeSubTab === 'login_wall' ||
          activeSubTab === 'spotlight_community') && (
        <div className="flex flex-wrap items-center justify-between gap-3 p-4 rounded-2xl bg-[var(--bg-surface)] border border-amber-500/25 shadow-lg">
          <div>
            <h3 className="text-sm font-black text-white">Spotlight, Cộng Đồng & Màn Hình Đăng Nhập</h3>
            <p className="text-[11px] text-gray-400">
              Cấu hình khối Tiêu Điểm, Xếp Hạng Cộng Đồng và Login Wall hiển thị trên trang chủ
            </p>
          </div>
          <button
            type="button"
            disabled={saving}
            onClick={handleSaveAllConfig}
            className="px-5 py-2 rounded-xl bg-gradient-to-r from-amber-500 to-yellow-500 hover:brightness-110 text-black font-extrabold text-xs uppercase tracking-wider shadow-md transition flex items-center space-x-2"
          >
            <FaSave />
            <span>{saving ? 'Đang lưu...' : 'Lưu Cấu Hình Giao Diện'}</span>
          </button>
        </div>
      )}

      {/* ALERT NOTIFICATION */}
      {saveToast && (
        <div
          className={`p-4 rounded-2xl text-xs flex items-center space-x-3 animate-fade-in ${
            saveToast.type === 'ok'
              ? 'bg-emerald-500/15 border border-emerald-500/40 text-emerald-300'
              : 'bg-rose-500/15 border border-rose-500/40 text-rose-300'
          }`}
        >
          <FaCheckCircle className="text-base shrink-0" />
          <span className="font-semibold">{saveToast.text}</span>
        </div>
      )}

      {/* 2. SUB-TABS SELECTOR */}
      {!hideSubTabs ? (
        <div className="flex items-center space-x-2 overflow-x-auto pb-2 border-b border-gray-800">
          {[
            { id: 'theme' as AppearanceSubTab, label: 'Giao diện & Theme', icon: FaPaintBrush },
            { id: 'hero' as AppearanceSubTab, label: 'Hero Banners Điện Ảnh', icon: FaImage },
            { id: 'vip_promo' as AppearanceSubTab, label: 'Banner Khuyến Mãi VIP', icon: FaCrown },
            { id: 'spotlight' as AppearanceSubTab, label: 'Tiêu Điểm & Spotlight', icon: FaStar },
            { id: 'community' as AppearanceSubTab, label: 'Cộng Đồng & Xếp Hạng', icon: FaUsers },
            { id: 'login_wall' as AppearanceSubTab, label: 'Màn hình Đăng nhập', icon: FaSignInAlt },
          ].map((tab) => {
            const isSelected = activeSubTab === tab.id
            const Icon = tab.icon
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveSubTab(tab.id)}
                className={`px-4 py-2.5 rounded-2xl text-xs font-bold whitespace-nowrap transition-all flex items-center space-x-2 border ${
                  isSelected
                    ? 'bg-amber-500 text-black border-amber-400 shadow-[0_0_15px_rgba(245,158,11,0.35)]'
                    : 'bg-gray-900/60 border-gray-800 text-gray-400 hover:text-white hover:bg-gray-800'
                }`}
              >
                <Icon className={isSelected ? 'text-black' : 'text-amber-400'} />
                <span>{tab.label}</span>
              </button>
            )
          })}
        </div>
      ) : (
        activeSubTab !== 'vip_promo' &&
        activeSubTab !== 'hd_scan' && (
          <div className="p-3.5 rounded-2xl bg-amber-500/8 border border-amber-500/25 flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="flex items-center gap-2.5">
              <span className="w-8 h-8 rounded-xl bg-amber-500/20 text-amber-400 flex items-center justify-center shrink-0">
                <FaCrown />
              </span>
              <div>
                <p className="font-bold text-white">Cần chỉnh sửa Banner Khuyến Mãi VIP hoặc Quảng Cáo?</p>
                <p className="text-[11px] text-gray-400">
                  Mở nhanh mục Quản Lý Quảng Cáo & Banner VIP với xem trước trực tiếp Máy tính / Điện thoại.
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => {
                if (onOpenAdsPromo) {
                  onOpenAdsPromo()
                } else {
                  setActiveSubTab('vip_promo')
                }
              }}
              className="px-4 py-2 rounded-xl bg-amber-500/20 hover:bg-amber-500 text-amber-300 hover:text-black border border-amber-500/40 font-extrabold text-xs transition cursor-pointer shrink-0"
            >
              Mở Quảng Cáo & Banner VIP →
            </button>
          </div>
        )
      )}

      {/* 3. SUB-TAB CONTENT */}

      {/* SUB-TAB 1: THEME STUDIO */}
      {activeSubTab === 'theme' && (
        <div className="animate-fade-in">
          <ThemeStudio />
        </div>
      )}

      {/* SUB-TAB: VIP PROMO BANNER */}
      {activeSubTab === 'vip_promo' && (
        <div className="animate-fade-in">
          <VipPromoBannerEditor />
        </div>
      )}

      {/* SUB-TAB 2: HERO BANNERS & HD SCAN */}
      {(activeSubTab === 'hero' || activeSubTab === 'hd_scan') && (
        <div className="space-y-6 animate-fade-in">
          {/* 2A. AUTO-SWAP & QUALITY GATE CONTROL BAR */}
          {(() => {
            const scanPct =
              heroStats.total_movies > 0
                ? Math.min(100, Math.round((heroStats.scanned_movies / heroStats.total_movies) * 100))
                : 0
            const scanningActive = isScanningBatch || heroStats.is_scanning_now

            return (
              <div className="rounded-3xl bg-[var(--bg-surface)]/80 backdrop-blur-xl border border-[var(--border-subtle)] p-5 sm:p-6 shadow-2xl space-y-5">
                {/* Control Bar Header */}
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
                  <div>
                    <h3 className="text-base sm:text-lg font-black text-white flex items-center space-x-2.5">
                      <span className="p-2 rounded-xl bg-[var(--accent)]/15 border border-[var(--accent)]/35 text-[var(--accent)]">
                        <FaSlidersH className="text-sm" />
                      </span>
                      <span>Điều Phối Auto-Swap & Bộ Lọc Chất Lượng HD</span>
                    </h3>
                    <p className="text-xs text-gray-400 mt-1">
                      Kiểm soát cơ chế tự trượt slide, chế độ lấp đầy thông minh và tiến độ quét điểm nét backdrop tự động
                    </p>
                  </div>

                  <div className="flex items-center space-x-2">
                    {savingSettings && (
                      <span className="px-3 py-1 rounded-full bg-[var(--bg-elevated)] border border-[var(--border-subtle)] text-[11px] font-semibold text-amber-300 flex items-center space-x-1.5">
                        <FaSyncAlt className="animate-spin text-[10px]" />
                        <span>Đang lưu...</span>
                      </span>
                    )}
                    <button
                      type="button"
                      disabled={scanningActive}
                      onClick={handleTriggerScanBatch}
                      className="px-4 py-2 rounded-2xl bg-[var(--accent)] hover:brightness-110 disabled:opacity-60 text-white font-bold text-xs transition flex items-center space-x-2 shadow-lg cursor-pointer"
                    >
                      <FaSyncAlt className={scanningActive ? 'animate-spin' : ''} />
                      <span>
                        {scanningActive ? 'Đang quét 40 phim...' : 'Quét ngay 40 phim tiếp theo'}
                      </span>
                    </button>
                  </div>
                </div>

                {/* Settings Toggles & Numeric Controls */}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                  {/* Card 1: Auto-Swap + Interval */}
                  <div className="p-4 rounded-2xl bg-[var(--bg-elevated)]/70 border border-[var(--border-subtle)] space-y-3">
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <span className="text-xs font-bold text-white block">
                          Tự động trượt slide (Auto-Swap)
                        </span>
                        <span className="text-[11px] text-gray-400">
                          Chuyển slide tự động trên Trang chủ
                        </span>
                      </div>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={heroSettings.auto_swap_slides}
                        onClick={() => handleToggleHeroSetting('auto_swap_slides')}
                        className={`relative w-11 h-6 rounded-full transition-colors shrink-0 border ${
                          heroSettings.auto_swap_slides
                            ? 'bg-emerald-500 border-emerald-400'
                            : 'bg-[var(--bg-base)] border-[var(--border-subtle)]'
                        }`}
                      >
                        <span
                          className={`block w-4 h-4 rounded-full bg-white shadow transform transition-transform ${
                            heroSettings.auto_swap_slides ? 'translate-x-6' : 'translate-x-1'
                          }`}
                        />
                      </button>
                    </div>

                    <div className="grid grid-cols-2 gap-2.5 pt-2 border-t border-[var(--border-subtle)]">
                      <div>
                        <label className="text-[11px] font-semibold text-gray-300 block mb-1">
                          Khoảng thời gian (giây)
                        </label>
                        <input
                          type="number"
                          min={3}
                          max={30}
                          value={heroSettings.swap_interval_sec}
                          onChange={(e) =>
                            handleNumericHeroSettingChange(
                              'swap_interval_sec',
                              parseInt(e.target.value, 10),
                              3,
                              30
                            )
                          }
                          className="w-full px-3 py-1.5 rounded-xl bg-[var(--bg-base)] border border-[var(--border-subtle)] text-white text-xs font-mono focus:outline-none focus:border-[var(--accent)]"
                        />
                      </div>
                      <div>
                        <label className="text-[11px] font-semibold text-gray-300 block mb-1">
                          Số slide tối đa (3-10)
                        </label>
                        <input
                          type="number"
                          min={3}
                          max={10}
                          value={heroSettings.max_hero_slides}
                          onChange={(e) =>
                            handleNumericHeroSettingChange(
                              'max_hero_slides',
                              parseInt(e.target.value, 10),
                              3,
                              10
                            )
                          }
                          className="w-full px-3 py-1.5 rounded-xl bg-[var(--bg-base)] border border-[var(--border-subtle)] text-white text-xs font-mono focus:outline-none focus:border-[var(--accent)]"
                        />
                      </div>
                    </div>
                  </div>

                  {/* Card 2: Auto-Fill vs Manual Lock */}
                  <div className="p-4 rounded-2xl bg-[var(--bg-elevated)]/70 border border-[var(--border-subtle)] flex flex-col justify-between space-y-3">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <span className="text-xs font-bold text-white flex items-center space-x-1.5">
                          {!heroSettings.auto_fill_enabled && (
                            <FaLock className="text-amber-400 text-[11px]" />
                          )}
                          <span>Chế độ lấp đầy tự động (Auto-Fill)</span>
                        </span>
                      </div>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={heroSettings.auto_fill_enabled}
                        onClick={() => handleToggleHeroSetting('auto_fill_enabled')}
                        className={`relative w-11 h-6 rounded-full transition-colors shrink-0 border ${
                          heroSettings.auto_fill_enabled
                            ? 'bg-emerald-500 border-emerald-400'
                            : 'bg-amber-500/30 border-amber-500/50'
                        }`}
                      >
                        <span
                          className={`block w-4 h-4 rounded-full bg-white shadow transform transition-transform ${
                            heroSettings.auto_fill_enabled ? 'translate-x-6' : 'translate-x-1'
                          }`}
                        />
                      </button>
                    </div>

                    <div
                      className={`p-2.5 rounded-xl text-[11px] leading-relaxed border ${
                        heroSettings.auto_fill_enabled
                          ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-200'
                          : 'bg-amber-500/10 border-amber-500/30 text-amber-200'
                      }`}
                    >
                      {heroSettings.auto_fill_enabled
                        ? 'Bật: Trang chủ tự động lấp đầy các vị trí trống bằng phim có điểm nét cao'
                        : 'Khoá thủ công: Chỉ hiển thị các slide admin đã ghim/thêm thủ công'}
                    </div>
                  </div>

                  {/* Card 3: Auto-Scan */}
                  <div className="p-4 rounded-2xl bg-[var(--bg-elevated)]/70 border border-[var(--border-subtle)] flex flex-col justify-between space-y-3">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <span className="text-xs font-bold text-white block">
                          Tự động quét nền (Auto-Scan)
                        </span>
                        <span className="text-[11px] text-gray-400">
                          Tự động phân tích độ nét & tỉ lệ 16:9 cho phim mới
                        </span>
                      </div>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={heroSettings.auto_scan_enabled}
                        onClick={() => handleToggleHeroSetting('auto_scan_enabled')}
                        className={`relative w-11 h-6 rounded-full transition-colors shrink-0 border ${
                          heroSettings.auto_scan_enabled
                            ? 'bg-emerald-500 border-emerald-400'
                            : 'bg-[var(--bg-base)] border-[var(--border-subtle)]'
                        }`}
                      >
                        <span
                          className={`block w-4 h-4 rounded-full bg-white shadow transform transition-transform ${
                            heroSettings.auto_scan_enabled ? 'translate-x-6' : 'translate-x-1'
                          }`}
                        />
                      </button>
                    </div>

                    <div className="p-2.5 rounded-xl bg-[var(--bg-base)]/70 border border-[var(--border-subtle)] text-[11px] text-gray-300 flex items-center justify-between">
                      <span>Trạng thái Worker:</span>
                      <span
                        className={`font-bold flex items-center space-x-1.5 ${
                          scanningActive
                            ? 'text-cyan-300'
                            : heroSettings.auto_scan_enabled
                            ? 'text-emerald-300'
                            : 'text-gray-400'
                        }`}
                      >
                        <span
                          className={`w-2 h-2 rounded-full ${
                            scanningActive
                              ? 'bg-cyan-400 animate-ping'
                              : heroSettings.auto_scan_enabled
                              ? 'bg-emerald-400'
                              : 'bg-gray-500'
                          }`}
                        />
                        <span>
                          {scanningActive
                            ? 'Đang quét...'
                            : heroSettings.auto_scan_enabled
                            ? 'Sẵn sàng quét nền'
                            : 'Tạm dừng'}
                        </span>
                      </span>
                    </div>
                  </div>
                </div>

                {/* Scanning Progress & Quality Gate Metrics */}
                <div className="p-4 rounded-2xl bg-[var(--bg-base)]/75 border border-[var(--border-subtle)] space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="font-bold text-gray-200 flex items-center space-x-2">
                      <FaBolt className="text-[var(--accent)]" />
                      <span>Tiến Độ Quét Chất Lượng Backdrop (HD Quality Gate)</span>
                    </span>
                    <span className="font-mono font-bold text-[var(--accent)]">{scanPct}%</span>
                  </div>

                  {/* Visual Progress Bar */}
                  <div className="w-full h-2.5 rounded-full bg-[var(--bg-elevated)] overflow-hidden border border-[var(--border-subtle)]">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-emerald-500 via-cyan-400 to-[var(--accent)] transition-all duration-500"
                      style={{ width: `${scanPct}%` }}
                    />
                  </div>

                  {/* Metrics Badges + Quick Scan Button */}
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                    <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold">
                      <span className="px-2.5 py-1 rounded-xl bg-[var(--bg-elevated)] border border-[var(--border-subtle)] text-gray-200 font-mono">
                        Đã quét: {heroStats.scanned_movies} / {heroStats.total_movies}
                      </span>
                      <span className="px-2.5 py-1 rounded-xl bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 font-mono">
                        Đạt chuẩn HD: {heroStats.eligible_movies}
                      </span>
                      <span className="px-2.5 py-1 rounded-xl bg-amber-500/15 border border-amber-500/35 text-amber-300 font-mono">
                        Loại do mờ/sai tỉ lệ: {heroStats.rejected_blurry_or_ratio}
                      </span>
                      <span className="px-2.5 py-1 rounded-xl bg-slate-500/15 border border-slate-500/35 text-slate-300 font-mono">
                        Đang chờ quét: {heroStats.pending_movies}
                      </span>
                    </div>

                    <button
                      type="button"
                      disabled={scanningActive}
                      onClick={handleTriggerScanBatch}
                      className="px-3 py-1.5 rounded-xl bg-[var(--bg-elevated)] hover:bg-white/10 border border-[var(--border-subtle)] text-xs font-bold text-gray-200 transition flex items-center space-x-1.5 disabled:opacity-60"
                    >
                      <FaSyncAlt className={`text-[11px] ${scanningActive ? 'animate-spin text-cyan-400' : ''}`} />
                      <span>Quét ngay 40 phim</span>
                    </button>
                  </div>
                </div>
              </div>
            )
          })()}

          {/* 2B. ELIGIBLE MOVIES FINDER & QUICK AUTO-PICK */}
          <div className="rounded-3xl bg-[var(--bg-surface)]/80 backdrop-blur-xl border border-[var(--border-subtle)] p-5 shadow-xl space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h4 className="text-sm font-extrabold text-white flex items-center space-x-2">
                  <FaSearch className="text-[var(--accent)] text-xs" />
                  <span>Tìm Kiếm Phim Đạt Chuẩn & Ghim Vào Hero</span>
                </h4>
                <p className="text-[11px] text-gray-400 mt-0.5">
                  Tìm nhanh phim theo tên, kiểm tra điểm nét và thêm trực tiếp vào danh sách trình chiếu
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {eligibleTotal > 0 && (
                  <span className="px-3 py-1.5 rounded-2xl bg-[var(--bg-elevated)] border border-[var(--border-subtle)] text-[11px] font-mono font-bold text-cyan-300">
                    Kho phim: {eligibleTotal.toLocaleString('vi-VN')} phim
                  </span>
                )}
                <button
                  type="button"
                  disabled={isAutoPicking}
                  onClick={handleAutoPickSharpest}
                  className="px-4 py-2 rounded-2xl bg-gradient-to-r from-emerald-500 to-teal-400 hover:brightness-110 disabled:opacity-60 text-black font-extrabold text-xs transition flex items-center space-x-1.5 shadow-md cursor-pointer"
                >
                  {isAutoPicking ? (
                    <FaSyncAlt className="animate-spin text-xs" />
                  ) : (
                    <FaMagic className="text-xs" />
                  )}
                  <span>Tự chọn 5 phim nét nhất</span>
                </button>
              </div>
            </div>

            <div className="flex flex-col md:flex-row items-stretch md:items-center gap-3">
              {/* Autocomplete Search Input */}
              <div className="relative flex-1">
                <FaSearch className="absolute left-3.5 top-1/2 -translate-y-1/2 text-gray-400 text-xs pointer-events-none" />
                <input
                  type="text"
                  value={movieSearchQuery}
                  onFocus={() => setIsSearchOpen(true)}
                  onChange={(e) => {
                    setMovieSearchQuery(e.target.value)
                    setIsSearchOpen(true)
                  }}
                  placeholder="Tìm kiếm phim để thêm hoặc đổi banner..."
                  className="w-full pl-9 pr-9 py-2.5 rounded-2xl bg-[var(--bg-base)] border border-[var(--border-subtle)] text-white text-xs focus:outline-none focus:border-[var(--accent)]"
                />
                {movieSearchQuery && (
                  <button
                    type="button"
                    onClick={() => {
                      setMovieSearchQuery('')
                      setIsSearchOpen(true)
                    }}
                    className="absolute right-3 top-1/2 -translate-y-1/2 text-gray-400 hover:text-white"
                    title="Xoá từ khoá tìm kiếm"
                  >
                    <FaTimes className="text-xs" />
                  </button>
                )}
              </div>

              {/* Filter Toggle: Only Sharp HD */}
              <button
                type="button"
                onClick={() => {
                  const next = !onlySharpFilter
                  setOnlySharpFilter(next)
                  setIsSearchOpen(true)
                }}
                className={`px-4 py-2.5 rounded-2xl text-xs font-bold border transition flex items-center justify-center space-x-2 shrink-0 ${
                  onlySharpFilter
                    ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                    : 'bg-[var(--bg-elevated)] border-[var(--border-subtle)] text-gray-400 hover:text-white'
                }`}
              >
                <FaFilter className="text-[11px]" />
                <span>Chỉ hiện phim đạt chuẩn nét HD</span>
              </button>
            </div>

            {/* Search Results Dropdown / List */}
            {isSearchOpen && (
              <div className="rounded-2xl bg-[var(--bg-base)]/95 border border-[var(--border-subtle)] p-3 max-h-96 overflow-y-auto space-y-2 shadow-inner">
                {isSearchingMovies ? (
                  <div className="py-6 text-center text-xs text-gray-400 flex items-center justify-center space-x-2">
                    <FaSyncAlt className="animate-spin text-[var(--accent)]" />
                    <span>Đang tải danh sách phim từ kho...</span>
                  </div>
                ) : eligibleMovies.length === 0 ? (
                  <div className="py-6 text-center text-xs text-gray-400">
                    Không tìm thấy phim phù hợp. Thử từ khóa khác hoặc tắt bộ lọc chỉ hiện phim HD.
                  </div>
                ) : (
                  <>
                    {eligibleMovies.map((m) => {
                      const mId = String(m._id || m.id || '')
                      const thumb = imageUrl(m.backdrop_url || m.poster_url)
                      const normalizedName = normalizeText(m.name)
                      const normalizedOrigin = normalizeText(m.origin_name)
                      const resText =
                        m.backdrop_width && m.backdrop_height
                          ? `${m.backdrop_width}×${m.backdrop_height}`
                          : 'Chưa đo'
                      const sharpnessScore =
                        m.backdrop_sharpness !== null && m.backdrop_sharpness !== undefined
                          ? Math.round(m.backdrop_sharpness)
                          : null
                      const isAlreadyPinned =
                        Boolean(m.is_pinned_in_hero) ||
                        banners.some(
                          (b) => String(b.movie_id || b.movie?._id || '') === mId
                        )

                      return (
                        <div
                          key={mId}
                          className="p-2.5 rounded-xl bg-[var(--bg-surface)]/80 hover:bg-[var(--bg-elevated)] border border-[var(--border-subtle)] flex flex-wrap sm:flex-nowrap items-center justify-between gap-3 transition"
                        >
                          <div className="flex items-center space-x-3 min-w-0 flex-1">
                            <img
                              src={thumb}
                              alt={normalizedName}
                              referrerPolicy="no-referrer"
                              onError={(e) => {
                                if (e.currentTarget.getAttribute('src') !== FALLBACK_POSTER) {
                                  e.currentTarget.src = FALLBACK_POSTER
                                }
                              }}
                              className="w-20 h-12 rounded-lg object-cover border border-[var(--border-subtle)] shrink-0 bg-black"
                            />
                            <div className="min-w-0">
                              <h5 className="text-xs font-bold text-white truncate">{normalizedName}</h5>
                              <p className="text-[11px] text-gray-400 truncate">
                                {normalizedOrigin || 'Phim điện ảnh'} {m.year ? `• ${m.year}` : ''}
                              </p>
                              <div className="flex flex-wrap items-center gap-1.5 mt-1">
                                <span
                                  className={`px-2 py-0.5 rounded-md text-[10px] font-mono font-bold border ${
                                    m.is_hero_eligible
                                      ? 'bg-emerald-500/15 border-emerald-500/35 text-emerald-300'
                                      : 'bg-amber-500/15 border-amber-500/35 text-amber-300'
                                  }`}
                                >
                                  Điểm nét: {sharpnessScore !== null ? sharpnessScore : '0 / Chưa đo'}
                                </span>
                                <span className="px-2 py-0.5 rounded-md text-[10px] font-mono bg-[var(--bg-base)] border border-[var(--border-subtle)] text-gray-300">
                                  {resText}
                                </span>
                              </div>
                            </div>
                          </div>

                          <button
                            type="button"
                            disabled={addingMovieId === mId}
                            onClick={() => handleAddEligibleMovie(m)}
                            className={`px-3.5 py-2 rounded-xl font-bold text-xs transition flex items-center space-x-1.5 shrink-0 cursor-pointer ${
                              isAlreadyPinned
                                ? 'bg-emerald-500/20 border border-emerald-500/40 text-emerald-300 hover:bg-emerald-500/30'
                                : 'bg-[var(--accent)] hover:brightness-110 disabled:opacity-60 text-white'
                            }`}
                          >
                            {addingMovieId === mId ? (
                              <>
                                <FaSyncAlt className="animate-spin text-[11px]" />
                                <span>Đang lưu...</span>
                              </>
                            ) : isAlreadyPinned ? (
                              <>
                                <FaCheck className="text-[10px]" />
                                <span>Đã ghim</span>
                              </>
                            ) : (
                              <>
                                <FaPlus className="text-[10px]" />
                                <span>Thêm vào Hero</span>
                              </>
                            )}
                          </button>
                        </div>
                      )
                    })}

                    {eligibleHasMore && (
                      <div className="pt-2 text-center">
                        <button
                          type="button"
                          disabled={isLoadingMoreMovies}
                          onClick={() =>
                            searchEligibleMovies(
                              movieSearchQuery,
                              onlySharpFilter,
                              eligiblePage + 1,
                              true
                            )
                          }
                          className="px-5 py-2 rounded-xl bg-[var(--bg-elevated)] hover:bg-white/10 border border-[var(--border-subtle)] text-xs font-bold text-cyan-300 transition inline-flex items-center space-x-2 cursor-pointer disabled:opacity-60"
                        >
                          {isLoadingMoreMovies ? (
                            <>
                              <FaSyncAlt className="animate-spin text-xs" />
                              <span>Đang tải thêm phim...</span>
                            </>
                          ) : (
                            <span>
                              Tải thêm phim từ kho ({eligibleMovies.length} /{' '}
                              {eligibleTotal.toLocaleString('vi-VN')})...
                            </span>
                          )}
                        </button>
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
          </div>

          {/* Section Bar & Banners Grid (Visible in both Hero and HD Scan tabs) */}
          {(activeSubTab === 'hero' || activeSubTab === 'hd_scan') && (
            <>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h3 className="text-base font-bold text-white flex items-center space-x-2">
                    <span>Quản Lý Danh Sách Hero Banners ({banners.length})</span>
                    <span className="text-[10px] px-2 py-0.5 rounded-full bg-cyan-500/20 text-cyan-300 font-mono border border-cyan-500/40">
                      CROP 16:9 + VIDEO TRIMMER
                    </span>
                  </h3>
                  <p className="text-xs text-gray-400">
                    Cắt ảnh Hero tỷ lệ chuẩn 16:9 / 21:9, tải ảnh tùy chỉnh hoặc cắt video teaser 5-30s cho từng Banner
                  </p>
                </div>

                <button
                  type="button"
                  onClick={handleOpenAddBanner}
                  className="px-4 py-2 rounded-2xl bg-[var(--accent)] hover:brightness-110 text-white font-bold text-xs transition flex items-center space-x-1.5 shadow-md"
                >
                  <FaPlus />
                  <span>Thêm Banner Mới</span>
                </button>
              </div>

              {/* 2C. BANNERS GRID */}
              {banners.length === 0 ? (
                <div className="rounded-3xl border border-dashed border-[var(--border-subtle)] bg-[var(--bg-surface)]/50 backdrop-blur-xl p-10 text-center space-y-3">
                  <p className="text-sm font-bold text-gray-200">
                    Chưa có Hero Banner nào được thiết lập
                  </p>
                  <p className="text-xs text-gray-400">
                    Sử dụng thanh tìm kiếm phía trên hoặc nhấn &quot;Tự chọn 5 phim nét nhất&quot; để nhanh chóng tạo danh sách Hero Banner HD.
                  </p>
                </div>
              ) : (
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                  {banners.map((banner, index) => (
                    <div
                      key={banner.id}
                      className={`rounded-3xl border p-5 space-y-4 transition-all duration-300 bg-[var(--bg-surface)]/85 backdrop-blur-xl shadow-lg ${
                        banner.isActive
                          ? 'border-[var(--border-subtle)] hover:border-[var(--accent)]/50'
                          : 'border-[var(--border-subtle)] opacity-60'
                      }`}
                    >
                      {/* Banner Header & Action */}
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="w-6 h-6 rounded-lg bg-[var(--bg-elevated)] border border-[var(--border-subtle)] flex items-center justify-center font-mono text-xs font-bold text-[var(--accent)]">
                            #{index + 1}
                          </span>

                          <span
                            className={`px-2 py-0.5 rounded-md font-extrabold text-[10px] uppercase border flex items-center space-x-1 ${
                              banner.is_pinned
                                ? 'bg-emerald-500/15 border-emerald-500/35 text-emerald-300'
                                : 'bg-cyan-500/15 border-cyan-500/35 text-cyan-300'
                            }`}
                          >
                            {banner.is_pinned && <FaThumbtack className="text-[9px]" />}
                            <span>{banner.is_pinned ? 'ĐÃ GHIM' : 'TỰ ĐỘNG'}</span>
                          </span>

                          {banner.badge && (
                            <span className="px-2 py-0.5 rounded-md bg-amber-500/15 text-amber-300 font-extrabold text-[10px] uppercase border border-amber-500/30">
                              {banner.badge}
                            </span>
                          )}
                        </div>

                        <div className="flex items-center space-x-1.5">
                          {/* Reorder Up / Down */}
                          <button
                            type="button"
                            disabled={index === 0}
                            onClick={() => handleMoveBannerOrder(banner.id, 'up')}
                            className="p-1.5 rounded-lg bg-[var(--bg-elevated)] hover:bg-white/10 disabled:opacity-35 border border-[var(--border-subtle)] text-gray-300 transition"
                            title="Đưa lên trước"
                          >
                            <FaArrowUp className="text-[11px]" />
                          </button>

                          <button
                            type="button"
                            disabled={index === banners.length - 1}
                            onClick={() => handleMoveBannerOrder(banner.id, 'down')}
                            className="p-1.5 rounded-lg bg-[var(--bg-elevated)] hover:bg-white/10 disabled:opacity-35 border border-[var(--border-subtle)] text-gray-300 transition"
                            title="Đưa xuống sau"
                          >
                            <FaArrowDown className="text-[11px]" />
                          </button>

                          {/* Toggle Active */}
                          <button
                            type="button"
                            onClick={() => handleToggleBannerActive(banner.id)}
                            className={`px-2.5 py-1 rounded-xl text-[10px] font-bold transition border ${
                              banner.isActive
                                ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                                : 'bg-[var(--bg-elevated)] border-[var(--border-subtle)] text-gray-400'
                            }`}
                          >
                            {banner.isActive ? 'ĐANG HIỂN THỊ' : 'TẠM ẨN'}
                          </button>

                          <button
                            type="button"
                            onClick={() => {
                              setEditingBanner(banner)
                              setIsBannerModalOpen(true)
                            }}
                            className="p-1.5 rounded-lg bg-[var(--bg-elevated)] hover:bg-white/10 border border-[var(--border-subtle)] text-gray-300"
                            title="Sửa thông tin"
                          >
                            <FaEdit className="text-xs" />
                          </button>

                          <button
                            type="button"
                            onClick={() => handleDeleteBanner(banner.id)}
                            className="p-1.5 rounded-lg bg-[var(--bg-elevated)] hover:bg-rose-500 hover:text-white border border-[var(--border-subtle)] text-gray-400 transition"
                            title="Xóa Banner"
                          >
                            <FaTrash className="text-xs" />
                          </button>
                        </div>
                      </div>

                      {/* Banner Thumbnail & Visual Container */}
                      <div className="w-full h-44 rounded-2xl overflow-hidden relative border border-[var(--border-subtle)] bg-black group">
                        <img
                          key={imageUrl(banner.imageUrl)}
                          src={imageUrl(banner.imageUrl)}
                          alt={banner.title}
                          referrerPolicy="no-referrer"
                          onError={(e) => {
                            if (e.currentTarget.getAttribute('src') !== FALLBACK_POSTER) {
                              e.currentTarget.src = FALLBACK_POSTER
                            }
                          }}
                          className="w-full h-full object-cover transition-transform duration-500"
                          style={{
                            objectPosition: `${banner.image_focal_x}% ${banner.image_focal_y}%`,
                            transform: `scale(${banner.image_scale || 1})`,
                            transformOrigin: `${banner.image_focal_x}% ${banner.image_focal_y}%`,
                          }}
                        />
                        <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/20 to-transparent flex flex-col justify-end p-4">
                          <h4 className="font-extrabold text-sm sm:text-base text-white">{banner.title}</h4>
                          <p className="text-xs text-gray-300 line-clamp-1">{banner.subtitle}</p>
                        </div>

                        {/* Focal Point Indicator */}
                        <div className="absolute top-3 left-3 px-2.5 py-0.5 rounded-md bg-black/75 backdrop-blur-md text-[10px] font-mono text-amber-300 border border-amber-500/30">
                          Focal: ({Math.round(banner.image_focal_x)}%, {Math.round(banner.image_focal_y)}%) • Scale: {(banner.image_scale || 1).toFixed(1)}x
                        </div>

                        {/* Video Direct Ready Indicator */}
                        <div className="absolute top-3 right-3">
                          {(() => {
                            const badgeInfo = getHeroVideoBadge(banner)
                            if (badgeInfo.type === 'youtube') {
                              return (
                                <span className="px-2 py-0.5 rounded-md bg-rose-950/80 backdrop-blur-md text-[10px] font-bold text-rose-300 border border-rose-500/40 flex items-center space-x-1 shadow-sm">
                                  <FaYoutube className="text-[11px] text-rose-400" />
                                  <span>YouTube Direct Ready</span>
                                </span>
                              )
                            }
                            if (badgeInfo.type === 'direct') {
                              return (
                                <span className="px-2 py-0.5 rounded-md bg-emerald-950/80 backdrop-blur-md text-[10px] font-bold text-emerald-300 border border-emerald-500/40 flex items-center space-x-1 shadow-sm">
                                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                                  <span>Direct MP4/HLS Ready</span>
                                </span>
                              )
                            }
                            return (
                              <span className="px-2 py-0.5 rounded-md bg-black/70 backdrop-blur-md text-[10px] font-mono text-gray-400 border border-gray-700">
                                Chưa có Video
                              </span>
                            )
                          })()}
                        </div>
                      </div>

                      {/* Dedicated Studio Action Buttons */}
                      <div className="grid grid-cols-2 gap-3 pt-1">
                        <button
                          type="button"
                          onClick={() => setStudioModal({ banner, tab: 'image' })}
                          className="px-3 py-2.5 rounded-xl bg-amber-500/15 hover:bg-amber-500/25 text-amber-300 border border-amber-500/40 text-xs font-extrabold transition flex items-center justify-center space-x-1.5 shadow-sm cursor-pointer"
                        >
                          <FaImage className="text-xs" />
                          <span>Thiết Lập Backdrop &amp; Logo</span>
                        </button>

                        <button
                          type="button"
                          onClick={() => setStudioModal({ banner, tab: 'gallery' })}
                          className="px-3 py-2.5 rounded-xl bg-cyan-500/15 hover:bg-cyan-500/25 text-cyan-300 border border-cyan-500/40 text-xs font-extrabold transition flex items-center justify-center space-x-1.5 shadow-sm cursor-pointer"
                        >
                          <FaImages className="text-xs" />
                          <span>Thư Viện Ảnh (1-Click)</span>
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}

          {/* UNIFIED HERO MEDIA STUDIO MODAL (2-TAB: BACKDROP & LOGO + THƯ VIỆN ẢNH) */}
          {studioModal && (
            <HeroMediaStudioModal
              isOpen={Boolean(studioModal)}
              initialTab={studioModal.tab}
              slideId={studioModal.banner.id}
              movie={
                studioModal.banner.movie ||
                ({
                  _id: studioModal.banner.movie_id || '',
                  name: studioModal.banner.title,
                  image: studioModal.banner.imageUrl,
                  custom_backdrop:
                    studioModal.banner.custom_backdrop || studioModal.banner.custom_image_url,
                } as any)
              }
              currentBackdropUrl={
                (studioModal.banner as any).hero_backdrop_url ||
                studioModal.banner.imageUrl
              }
              currentMobileBackdropUrl={
                (studioModal.banner as any).hero_mobile_backdrop_url ||
                (studioModal.banner as any).mobile_backdrop_url ||
                ''
              }
              currentTitleLogoUrl={
                (studioModal.banner as any).title_logo_url ||
                (studioModal.banner.movie as any)?.title_logo_url ||
                ''
              }
              initialFocalX={
                (studioModal.banner as any).hero_focal_x ??
                studioModal.banner.image_focal_x ??
                50
              }
              initialFocalY={
                (studioModal.banner as any).hero_focal_y ??
                studioModal.banner.image_focal_y ??
                20
              }
              hasCustomBackdrop={Boolean(
                studioModal.banner.custom_image_url || studioModal.banner.custom_backdrop
              )}
              onClose={() => setStudioModal(null)}
              onImageSaved={(res) => {
                const targetId = studioModal.banner.id
                const targetTitle = studioModal.banner.title
                const hasDesktopUpdate = Boolean(res.hero_backdrop_url || res.customBackdrop)
                const nextImg = hasDesktopUpdate
                  ? res.hero_backdrop_url || res.customBackdrop || studioModal.banner.imageUrl
                  : studioModal.banner.imageUrl
                const nextMobileImg =
                  res.hero_mobile_backdrop_url || res.mobile_backdrop_url
                setBanners((prev) =>
                  prev.map((b) =>
                    b.id === targetId
                      ? {
                          ...b,
                          ...(hasDesktopUpdate
                            ? {
                                imageUrl: nextImg,
                                custom_backdrop: nextImg,
                                custom_image_url: nextImg,
                                hero_backdrop_url: res.hero_backdrop_url || nextImg,
                              }
                            : {}),
                          mobile_backdrop_url: nextMobileImg || (b as any).mobile_backdrop_url,
                          title_logo_url: res.title_logo_url || (b as any).title_logo_url,
                          hero_focal_x: res.hero_focal_x ?? res.image_focal_x,
                          hero_focal_y: res.hero_focal_y ?? res.image_focal_y,
                          image_focal_x: res.image_focal_x,
                          image_focal_y: res.image_focal_y,
                          image_scale: res.image_scale,
                        }
                      : b
                  )
                )
                setSaveToast({
                  type: 'ok',
                  text: `Đã lưu thiết lập ảnh Hero & Logo cho "${targetTitle}" thành công!`,
                })
                fetchHeroBanners()
                setStudioModal(null)
              }}
              onCustomImageDeleted={() => {
                const targetTitle = studioModal.banner.title
                setSaveToast({
                  type: 'ok',
                  text: `Đã xóa ảnh tùy chỉnh của "${targetTitle}" và quay về ảnh gốc!`,
                })
                fetchHeroBanners()
                setStudioModal(null)
              }}
            />
          )}

          {/* EDIT BANNER MODAL */}
          {isBannerModalOpen && editingBanner && (() => {
            const rawImageInput = (editingBanner.imageUrl || '').trim()
            const hasInvalidImageUrl = Boolean(rawImageInput && !isValidExternalMediaUrl(rawImageInput))
            const normalizedPreviewSrc =
              rawImageInput && !hasInvalidImageUrl ? imageUrl(rawImageInput) : ''
            const videoFormat = detectTeaserVideoFormat(editingBanner.videoUrl)

            return (
              <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 overflow-y-auto">
                <div className="bg-[var(--bg-elevated)] border border-amber-500/40 rounded-3xl max-w-lg w-full p-6 space-y-4 shadow-2xl my-auto max-h-[92vh] overflow-y-auto custom-scrollbar">
                  <div className="flex items-center justify-between border-b border-gray-800 pb-3">
                    <h4 className="font-bold text-sm text-white">Chỉnh Sửa Thông Tin Hero Banner</h4>
                    <button
                      type="button"
                      disabled={isSavingBanner}
                      onClick={() => setIsBannerModalOpen(false)}
                      className="text-gray-400 hover:text-white disabled:opacity-50"
                    >
                      <FaTimes />
                    </button>
                  </div>

                  {bannerModalError && (
                    <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-rose-300 text-xs flex items-start space-x-2">
                      <FaExclamationTriangle className="text-sm shrink-0 mt-0.5" />
                      <span>{bannerModalError}</span>
                    </div>
                  )}

                  <div className="space-y-3 text-xs">
                    <div>
                      <label className="text-gray-300 font-bold block mb-1">Tiêu Đề Phim / Banner</label>
                      <input
                        type="text"
                        value={editingBanner.title}
                        onChange={(e) => setEditingBanner({ ...editingBanner, title: e.target.value })}
                        placeholder="VD: AVATAR: DÒNG CHẢY CỦA NƯỚC"
                        className="w-full px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white focus:outline-none focus:border-amber-400"
                      />
                    </div>

                    <div>
                      <label className="text-gray-300 font-bold block mb-1">Mô Tả Ngắn</label>
                      <input
                        type="text"
                        value={editingBanner.subtitle}
                        onChange={(e) => setEditingBanner({ ...editingBanner, subtitle: e.target.value })}
                        placeholder="VD: Siêu phẩm điện ảnh 4K..."
                        className="w-full px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white focus:outline-none focus:border-amber-400"
                      />
                    </div>

                    <div className="grid grid-cols-2 gap-3">
                      <div>
                        <label className="text-gray-300 font-bold block mb-1">Huy Hiệu (Badge)</label>
                        <input
                          type="text"
                          value={editingBanner.badge_text ?? ''}
                          onChange={(e) =>
                            setEditingBanner({ ...editingBanner, badge_text: e.target.value })
                          }
                          placeholder="VD: TOP 1 XU HƯỚNG"
                          className="w-full px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white focus:outline-none focus:border-amber-400"
                        />
                      </div>
                      <div>
                        <label className="text-gray-300 font-bold block mb-1">Đường Dẫn CTA (Link)</label>
                        <input
                          type="text"
                          value={editingBanner.ctaLink}
                          onChange={(e) => setEditingBanner({ ...editingBanner, ctaLink: e.target.value })}
                          placeholder="VD: /movie/oppenheimer"
                          className="w-full px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white focus:outline-none focus:border-amber-400"
                        />
                      </div>
                    </div>

                    <div className="space-y-2">
                      <label className="text-gray-300 font-bold block">URL Hình Ảnh</label>
                      <input
                        type="text"
                        value={editingBanner.imageUrl}
                        onChange={(e) => setEditingBanner({ ...editingBanner, imageUrl: e.target.value })}
                        placeholder="https://... hoặc /media/..."
                        className="w-full px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white focus:outline-none focus:border-amber-400"
                      />

                      {/* Live External Image Preview */}
                      {rawImageInput && (
                        <div className="rounded-xl overflow-hidden border border-gray-700/80 bg-black/80 relative">
                          {hasInvalidImageUrl ? (
                            <div className="p-3 flex items-center space-x-2 text-[11px] text-rose-300 bg-rose-500/10">
                              <FaExclamationTriangle className="shrink-0" />
                              <span>
                                URL hình ảnh không hợp lệ (chỉ chấp nhận http://, https:// hoặc đường dẫn nội bộ /...).
                              </span>
                            </div>
                          ) : bannerPreviewError ? (
                            <div className="p-3 flex items-center space-x-2 text-[11px] text-rose-300 bg-rose-500/10">
                              <FaExclamationTriangle className="shrink-0" />
                              <span>
                                Không thể tải ảnh xem trước từ URL này. Vui lòng kiểm tra lại liên kết hoặc quyền truy cập ảnh.
                              </span>
                            </div>
                          ) : (
                            <div className="aspect-video w-full max-h-40 relative bg-black">
                              <img
                                key={normalizedPreviewSrc}
                                src={normalizedPreviewSrc}
                                alt={normalizeText(editingBanner.title) || 'Xem trước Hero Banner'}
                                referrerPolicy="no-referrer"
                                onLoad={() => {
                                  setBannerPreviewLoaded(true)
                                  setBannerPreviewError(false)
                                }}
                                onError={() => {
                                  setBannerPreviewLoaded(false)
                                  setBannerPreviewError(true)
                                }}
                                className="w-full h-full object-cover"
                              />
                              <span
                                className={`absolute top-2 right-2 px-2 py-0.5 rounded-md text-[10px] font-bold backdrop-blur-md border ${
                                  bannerPreviewLoaded
                                    ? 'bg-emerald-500/20 border-emerald-500/40 text-emerald-300'
                                    : 'bg-black/70 border-white/15 text-gray-300'
                                }`}
                              >
                                {bannerPreviewLoaded ? 'Xem trước trực tiếp' : 'Đang tải xem trước...'}
                              </span>
                            </div>
                          )}
                        </div>
                      )}
                    </div>

                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <label className="text-gray-300 font-bold block">URL Video Teaser (Tùy chọn)</label>
                        {videoFormat.kind !== 'empty' && (
                          <span
                            className={`px-2 py-0.5 rounded-md text-[10px] font-bold border inline-flex items-center space-x-1 ${
                              videoFormat.kind === 'youtube'
                                ? 'bg-rose-500/15 border-rose-500/40 text-rose-300'
                                : videoFormat.kind === 'bunny'
                                ? 'bg-sky-500/15 border-sky-500/40 text-sky-300'
                                : videoFormat.kind === 'hls'
                                ? 'bg-cyan-500/15 border-cyan-500/40 text-cyan-300'
                                : videoFormat.kind === 'direct'
                                ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                                : videoFormat.kind === 'embed'
                                ? 'bg-purple-500/15 border-purple-500/40 text-purple-300'
                                : 'bg-rose-500/20 border-rose-500/50 text-rose-300'
                            }`}
                          >
                            {videoFormat.kind === 'invalid' ? (
                              <FaExclamationTriangle className="text-[9px]" />
                            ) : (
                              <FaVideo className="text-[9px]" />
                            )}
                            <span>{videoFormat.label}</span>
                          </span>
                        )}
                      </div>
                      <textarea
                        rows={2}
                        value={editingBanner.videoUrl || ''}
                        onChange={(e) => {
                          const nextUrl = e.target.value
                          const normalized = normalizeHeroVideoInput(nextUrl)
                          setEditingBanner({
                            ...editingBanner,
                            videoUrl: nextUrl,
                            hero_video_source_url: normalized || nextUrl.trim(),
                          })
                        }}
                        placeholder="Link YouTube, Bunny.net (/play/ hoặc /embed/), link CDN (.mp4, .webm, .m3u8 kèm token) hoặc mã nhúng <iframe ...></iframe>..."
                        className="w-full px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white focus:outline-none focus:border-amber-400 text-xs sm:text-sm font-mono resize-y"
                      />

                      {/* Video File Upload Button */}
                      <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-2 pt-1">
                        <input
                          ref={videoFileInputRef}
                          type="file"
                          accept="video/mp4,video/webm,video/quicktime"
                          onChange={handleVideoFileUpload}
                          className="hidden"
                        />
                        <button
                          type="button"
                          disabled={isUploadingVideo || isSavingBanner}
                          onClick={() => videoFileInputRef.current?.click()}
                          className="px-3.5 py-2 rounded-xl bg-gradient-to-r from-amber-500/20 to-amber-600/20 hover:from-amber-500/30 hover:to-amber-600/30 border border-amber-500/40 text-amber-300 hover:text-amber-200 text-xs font-semibold inline-flex items-center justify-center space-x-2 transition disabled:opacity-50 cursor-pointer shadow-sm"
                        >
                          {isUploadingVideo ? (
                            <>
                              <FaSyncAlt className="animate-spin text-xs text-amber-400" />
                              <span>Đang tải video lên máy chủ...</span>
                            </>
                          ) : (
                            <>
                              <FaUpload className="text-xs text-amber-400" />
                              <span>Tải file video lên (MP4/WebM)</span>
                            </>
                          )}
                        </button>
                        <span className="text-[11px] text-gray-400 italic">
                          Hỗ trợ định dạng .mp4, .webm, .mov
                        </span>
                      </div>

                      {/* Direct Uploaded Video Success Badge */}
                      {(videoUploadSuccessMsg ||
                        (editingBanner.videoUrl &&
                          (editingBanner.videoUrl.includes('/media/uploads/hero_videos/') ||
                            editingBanner.videoUrl.includes('/media/hero_previews/')))) && (
                        <div className="p-2.5 rounded-xl bg-emerald-500/15 border border-emerald-500/40 text-emerald-300 text-xs flex items-center space-x-2 font-medium">
                          <FaCheckCircle className="shrink-0 text-emerald-400 text-sm" />
                          <span>✓ Video tải lên trực tiếp (Tối ưu 0ms, không quảng cáo/control YouTube)</span>
                        </div>
                      )}
                    </div>

                    {/* Direct Video Player Status (YouTube, Bunny, Direct MP4/HLS & Embed Ready) */}
                    <div className="p-3.5 rounded-2xl bg-black/40 border border-gray-800 space-y-3">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-bold text-gray-200 flex items-center space-x-1.5">
                          <FaFilm className="text-amber-400 text-xs" />
                          <span>Trạng Thái Nguồn Phát Video (Client-First)</span>
                        </span>
                        {(() => {
                          const badge = getHeroVideoBadge(editingBanner)
                          if (badge.type === 'youtube') {
                            return (
                              <span className="px-2 py-0.5 rounded-md bg-rose-500/20 text-rose-300 border border-rose-500/40 text-[10px] font-bold inline-flex items-center space-x-1">
                                <FaYoutube className="text-[10px]" />
                                <span>YouTube Direct Ready</span>
                              </span>
                            )
                          }
                          if (badge.type === 'bunny') {
                            return (
                              <span className="px-2 py-0.5 rounded-md bg-sky-500/20 text-sky-300 border border-sky-500/40 text-[10px] font-bold inline-flex items-center space-x-1">
                                <span className="w-1.5 h-1.5 rounded-full bg-sky-400 animate-pulse" />
                                <span>Bunny Stream Ready</span>
                              </span>
                            )
                          }
                          if (badge.type === 'direct') {
                            return (
                              <span className="px-2 py-0.5 rounded-md bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 text-[10px] font-bold inline-flex items-center space-x-1">
                                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                                <span>Direct MP4/HLS Ready</span>
                              </span>
                            )
                          }
                          if (badge.type === 'embed') {
                            return (
                              <span className="px-2 py-0.5 rounded-md bg-purple-500/20 text-purple-300 border border-purple-500/40 text-[10px] font-bold inline-flex items-center space-x-1">
                                <span className="w-1.5 h-1.5 rounded-full bg-purple-400 animate-pulse" />
                                <span>Iframe Embed Ready</span>
                              </span>
                            )
                          }
                          return (
                            <span className="px-2 py-0.5 rounded-md bg-gray-800 text-gray-400 text-[10px]">
                              Chưa có nguồn phát video
                            </span>
                          )
                        })()}
                      </div>
                      <p className="text-[11px] text-gray-400 leading-relaxed">
                        Hệ thống hỗ trợ phát trực tiếp từ YouTube, Bunny.net (tự chuẩn hóa /play/ sang /embed/), file MP4/WebM/HLS (có token CDN) và mã nhúng &lt;iframe&gt; an toàn với độ trễ 0ms.
                      </p>
                    </div>
                  </div>

                  <div className="flex items-center justify-end space-x-2 pt-2 border-t border-gray-800">
                    <button
                      type="button"
                      disabled={isSavingBanner}
                      onClick={() => setIsBannerModalOpen(false)}
                      className="px-4 py-2 rounded-xl bg-gray-800 hover:bg-gray-700 disabled:opacity-50 text-gray-300 text-xs font-bold transition"
                    >
                      Hủy
                    </button>
                    <button
                      type="button"
                      disabled={isSavingBanner}
                      onClick={handleSaveBannerModal}
                      className="px-5 py-2 rounded-xl bg-amber-500 hover:bg-amber-400 disabled:opacity-60 text-black text-xs font-bold inline-flex items-center space-x-1.5 transition cursor-pointer"
                    >
                      {isSavingBanner && <FaSyncAlt className="animate-spin text-[11px]" />}
                      <span>{isSavingBanner ? 'Đang lưu...' : 'Lưu Banner'}</span>
                    </button>
                  </div>
                </div>
              </div>
            )
          })()}
        </div>
      )}

      {/* SUB-TAB 3: SPOTLIGHT CONFIG */}
      {(activeSubTab === 'spotlight' || activeSubTab === 'spotlight_community') && (
        <div className="p-6 bg-[var(--bg-surface)] border border-gray-800 rounded-3xl space-y-6 animate-fade-in">
          <div className="flex items-center justify-between border-b border-gray-800 pb-4">
            <div>
              <h3 className="text-base font-bold text-white flex items-center space-x-2">
                <FaStar className="text-amber-400" />
                <span>Cấu Hình Khối Tiêu Điểm & Spotlight Trang Chủ</span>
              </h3>
              <p className="text-xs text-gray-400">
                Hiển thị nổi bật những siêu phẩm điện ảnh chọn lọc có backdrop rực rỡ và hiệu ứng ánh sáng
              </p>
            </div>

            {/* Toggle Enable */}
            <button
              type="button"
              onClick={() => setSpotlightConfig({ ...spotlightConfig, enabled: !spotlightConfig.enabled })}
              className={`px-4 py-2 rounded-2xl text-xs font-bold transition border ${
                spotlightConfig.enabled
                  ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                  : 'bg-gray-800 border-gray-700 text-gray-400'
              }`}
            >
              {spotlightConfig.enabled ? 'ĐANG KÍCH HOẠT' : 'ĐÃ TẮT'}
            </button>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
            <div>
              <label className="text-gray-300 font-bold block mb-1">Tiêu Đề Khối</label>
              <input
                type="text"
                value={spotlightConfig.title}
                onChange={(e) => setSpotlightConfig({ ...spotlightConfig, title: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white focus:outline-none focus:border-amber-400"
              />
            </div>
            <div>
              <label className="text-gray-300 font-bold block mb-1">Phụ Đề Khối</label>
              <input
                type="text"
                value={spotlightConfig.subtitle}
                onChange={(e) => setSpotlightConfig({ ...spotlightConfig, subtitle: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white focus:outline-none focus:border-amber-400"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 pt-2">
            <div className="p-3 rounded-2xl bg-gray-900/60 border border-gray-800">
              <label className="text-xs font-bold text-gray-300 block mb-1">Thời Gian Tự Chuyển ({spotlightConfig.autoCycleSeconds}s)</label>
              <input
                type="range"
                min="4"
                max="15"
                step="1"
                value={spotlightConfig.autoCycleSeconds}
                onChange={(e) => setSpotlightConfig({ ...spotlightConfig, autoCycleSeconds: parseInt(e.target.value) })}
                className="w-full accent-amber-500 cursor-pointer"
              />
            </div>

            <div className="p-3 rounded-2xl bg-gray-900/60 border border-gray-800 flex items-center justify-between">
              <div>
                <span className="text-xs font-bold text-gray-300 block">Hiệu Ứng Ánh Sáng Glow</span>
                <span className="text-[10px] text-gray-500">Chiếu đèn Ambient vàng/cam</span>
              </div>
              <input
                type="checkbox"
                checked={spotlightConfig.ambientGlow}
                onChange={(e) => setSpotlightConfig({ ...spotlightConfig, ambientGlow: e.target.checked })}
                className="w-4 h-4 accent-amber-500"
              />
            </div>

            <div className="p-3 rounded-2xl bg-gray-900/60 border border-gray-800 flex items-center justify-between">
              <div>
                <span className="text-xs font-bold text-gray-300 block">Hiển Thị Điểm Rating IMDb</span>
                <span className="text-[10px] text-gray-500">Badge sao vàng</span>
              </div>
              <input
                type="checkbox"
                checked={spotlightConfig.showRating}
                onChange={(e) => setSpotlightConfig({ ...spotlightConfig, showRating: e.target.checked })}
                className="w-4 h-4 accent-amber-500"
              />
            </div>
          </div>

          {/* Spotlight Movies List */}
          <div className="space-y-3 pt-2">
            <h4 className="text-xs font-bold text-gray-300 uppercase tracking-wider">
              Danh Sách Phim Tiêu Điểm ({spotlightConfig.items.length})
            </h4>

            <div className="flex items-center space-x-2">
              <input
                type="text"
                placeholder="Nhập tên phim tiêu điểm mới..."
                value={newSpotlightTitle}
                onChange={(e) => setNewSpotlightTitle(e.target.value)}
                className="flex-1 px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white text-xs focus:outline-none focus:border-amber-400"
              />
              <input
                type="text"
                placeholder="Huy hiệu (VD: ĐỘC QUYỀN)"
                value={newSpotlightBadge}
                onChange={(e) => setNewSpotlightBadge(e.target.value)}
                className="w-36 px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-amber-400 text-xs font-bold focus:outline-none focus:border-amber-400"
              />
              <button
                type="button"
                onClick={handleAddSpotlightItem}
                className="px-4 py-2 rounded-xl bg-amber-500 hover:bg-amber-400 text-black font-bold text-xs transition"
              >
                Thêm
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 pt-2">
              {spotlightConfig.items.map((item) => (
                <div
                  key={item.id}
                  className="p-3 rounded-2xl bg-[#0F111A] border border-gray-800 flex items-center justify-between"
                >
                  <div>
                    <h5 className="font-bold text-xs text-white">{item.title}</h5>
                    <span className="px-2 py-0.5 rounded text-[9px] bg-amber-500/20 text-amber-300 font-bold border border-amber-500/30">
                      {item.badge}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleRemoveSpotlightItem(item.id)}
                    className="p-1 text-gray-500 hover:text-rose-400"
                  >
                    <FaTimes className="text-xs" />
                  </button>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* SUB-TAB 4: COMMUNITY & RANKING */}
      {(activeSubTab === 'community' || activeSubTab === 'spotlight_community') && (
        <div className="p-6 bg-[var(--bg-surface)] border border-gray-800 rounded-3xl space-y-6 animate-fade-in">
          <div className="flex items-center justify-between border-b border-gray-800 pb-4">
            <div>
              <h3 className="text-base font-bold text-white flex items-center space-x-2">
                <FaUsers className="text-amber-400" />
                <span>Cấu Hình Khu Vực Cộng Đồng & Xếp Hạng Tuần</span>
              </h3>
              <p className="text-xs text-gray-400">
                Bảng xếp hạng Top 10 phim thịnh hành và luồng đánh giá bình luận trực tiếp
              </p>
            </div>

            <button
              type="button"
              onClick={() => setCommunityConfig({ ...communityConfig, enabled: !communityConfig.enabled })}
              className={`px-4 py-2 rounded-2xl text-xs font-bold transition border ${
                communityConfig.enabled
                  ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                  : 'bg-gray-800 border-gray-700 text-gray-400'
              }`}
            >
              {communityConfig.enabled ? 'ĐANG KÍCH HOẠT' : 'ĐÃ TẮT'}
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
            <div>
              <label className="text-gray-300 font-bold block mb-1">Tiêu Đề Khu Vực</label>
              <input
                type="text"
                value={communityConfig.sectionTitle}
                onChange={(e) => setCommunityConfig({ ...communityConfig, sectionTitle: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white focus:outline-none focus:border-amber-400"
              />
            </div>

            <div>
              <label className="text-gray-300 font-bold block mb-1">Tiêu Chí Xếp Hạng Top</label>
              <select
                value={communityConfig.rankingCriteria}
                onChange={(e) => setCommunityConfig({ ...communityConfig, rankingCriteria: e.target.value as any })}
                className="w-full px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white focus:outline-none focus:border-amber-400"
              >
                <option value="views">Lượt Xem Tuần Cao Nhất (Weekly Views)</option>
                <option value="rating">Điểm Đánh Giá IMDb/User Cao Nhất (Top Rated)</option>
                <option value="bookmarks">Lượt Lưu Yêu Thích Nhiều Nhất (Most Bookmarked)</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="p-4 rounded-2xl bg-gray-900/60 border border-gray-800 flex items-center justify-between">
              <div>
                <span className="text-xs font-bold text-gray-300 block">Dải Băng Đánh Giá Trực Tuyến</span>
                <span className="text-[10px] text-gray-500">Ticker bình luận real-time của khán giả</span>
              </div>
              <input
                type="checkbox"
                checked={communityConfig.showReviewsTicker}
                onChange={(e) => setCommunityConfig({ ...communityConfig, showReviewsTicker: e.target.checked })}
                className="w-4 h-4 accent-amber-500"
              />
            </div>

            <div className="p-4 rounded-2xl bg-gray-900/60 border border-gray-800 flex items-center justify-between">
              <div>
                <span className="text-xs font-bold text-gray-300 block">Bảng Vàng Xếp Hạng Top 10</span>
                <span className="text-[10px] text-gray-500">Hiển thị huy chương vàng/bạc/đồng</span>
              </div>
              <input
                type="checkbox"
                checked={communityConfig.showLeaderboard}
                onChange={(e) => setCommunityConfig({ ...communityConfig, showLeaderboard: e.target.checked })}
                className="w-4 h-4 accent-amber-500"
              />
            </div>
          </div>
        </div>
      )}

      {/* SUB-TAB 5: LOGIN WALL */}
      {(activeSubTab === 'login_wall' || activeSubTab === 'spotlight_community') && (
        <div className="p-6 bg-[var(--bg-surface)] border border-gray-800 rounded-3xl space-y-6 animate-fade-in">
          <div className="flex items-center justify-between border-b border-gray-800 pb-4">
            <div>
              <h3 className="text-base font-bold text-white flex items-center space-x-2">
                <FaSignInAlt className="text-amber-400" />
                <span>Cấu Hình Màn Hình Đăng Nhập (Login Wall Studio)</span>
              </h3>
              <p className="text-xs text-gray-400">
                Lựa chọn giữa Hình Nền Tùy Biến + Thanh trượt Độ Tối (40%-85%) hoặc Ma Trận Poster 6 Cột
              </p>
            </div>
          </div>

          {/* Mode Selector: Mode A vs Mode B */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div
              onClick={() => setLoginWallConfig({ ...loginWallConfig, mode: 'backdrop' })}
              className={`p-5 rounded-3xl border cursor-pointer transition-all ${
                loginWallConfig.mode === 'backdrop'
                  ? 'bg-amber-500/10 border-amber-500 text-white shadow-[0_0_20px_rgba(245,158,11,0.2)]'
                  : 'bg-gray-900/50 border-gray-800 text-gray-400 hover:border-gray-700'
              }`}
            >
              <div className="flex items-center space-x-2 mb-2">
                <div className={`w-3 h-3 rounded-full ${loginWallConfig.mode === 'backdrop' ? 'bg-amber-400' : 'bg-gray-600'}`} />
                <h4 className="font-extrabold text-sm text-white">Chế Độ A: Backdrop Đơn Sắc Cảnh Phim</h4>
              </div>
              <p className="text-xs text-gray-400">
                1 ảnh nền 4K điện ảnh tùy chọn với thanh trượt độ tối 40% - 85% và hiệu ứng mờ nhạt (Blur).
              </p>
            </div>

            <div
              onClick={() => setLoginWallConfig({ ...loginWallConfig, mode: 'mosaic' })}
              className={`p-5 rounded-3xl border cursor-pointer transition-all ${
                loginWallConfig.mode === 'mosaic'
                  ? 'bg-amber-500/10 border-amber-500 text-white shadow-[0_0_20px_rgba(245,158,11,0.2)]'
                  : 'bg-gray-900/50 border-gray-800 text-gray-400 hover:border-gray-700'
              }`}
            >
              <div className="flex items-center space-x-2 mb-2">
                <div className={`w-3 h-3 rounded-full ${loginWallConfig.mode === 'mosaic' ? 'bg-amber-400' : 'bg-gray-600'}`} />
                <h4 className="font-extrabold text-sm text-white">Chế Độ B: Ma Trận 6 Cột Poster Phim</h4>
              </div>
              <p className="text-xs text-gray-400">
                6 cột poster phim chuyển động cuộn mềm mại (infinite vertical scroll) phong cách Netflix đỉnh cao.
              </p>
            </div>
          </div>

          {/* Controls for Mode A */}
          {loginWallConfig.mode === 'backdrop' && (
            <div className="p-5 rounded-2xl bg-gray-900/40 border border-gray-800 space-y-4 text-xs animate-fade-in">
              <div>
                <label className="text-gray-300 font-bold block mb-1">URL Hình Nền Backdrop 4K</label>
                <input
                  type="text"
                  value={loginWallConfig.backdropUrl}
                  onChange={(e) => setLoginWallConfig({ ...loginWallConfig, backdropUrl: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl bg-gray-900 border border-gray-700 text-white focus:outline-none focus:border-amber-400"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                {/* Darkness Slider: 40% - 85% */}
                <div className="p-3 rounded-xl bg-[var(--bg-elevated)] border border-gray-800 space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-gray-300">Độ Tối Lớp Phủ (Darkness Overlay)</span>
                    <span className="font-mono text-amber-400 font-bold">{loginWallConfig.darkness}%</span>
                  </div>
                  <input
                    type="range"
                    min="40"
                    max="85"
                    step="1"
                    value={loginWallConfig.darkness}
                    onChange={(e) => setLoginWallConfig({ ...loginWallConfig, darkness: parseInt(e.target.value) })}
                    className="w-full accent-amber-500 cursor-pointer"
                  />
                  <span className="text-[10px] text-gray-500">Giới hạn tiêu chuẩn an toàn đọc chữ: 40% - 85%</span>
                </div>

                {/* Blur Slider: 0 - 20px */}
                <div className="p-3 rounded-xl bg-[var(--bg-elevated)] border border-gray-800 space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-gray-300">Độ Mờ Nền (Backdrop Blur)</span>
                    <span className="font-mono text-cyan-400 font-bold">{loginWallConfig.blur}px</span>
                  </div>
                  <input
                    type="range"
                    min="0"
                    max="20"
                    step="1"
                    value={loginWallConfig.blur}
                    onChange={(e) => setLoginWallConfig({ ...loginWallConfig, blur: parseInt(e.target.value) })}
                    className="w-full accent-cyan-500 cursor-pointer"
                  />
                  <span className="text-[10px] text-gray-500">Tạo chiều sâu điện ảnh phía sau hộp đăng nhập</span>
                </div>
              </div>
            </div>
          )}

          {/* Controls for Mode B */}
          {loginWallConfig.mode === 'mosaic' && (
            <div className="p-5 rounded-2xl bg-gray-900/40 border border-gray-800 space-y-4 text-xs animate-fade-in">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div className="p-3 rounded-xl bg-[var(--bg-elevated)] border border-gray-800 space-y-1">
                  <span className="font-bold text-gray-300 block">Tốc Độ Cuộn 6 Cột Poster</span>
                  <div className="flex items-center space-x-2 pt-1">
                    {(['slow', 'normal', 'fast'] as const).map((spd) => (
                      <button
                        key={spd}
                        type="button"
                        onClick={() => setLoginWallConfig({ ...loginWallConfig, mosaicSpeed: spd })}
                        className={`px-3 py-1.5 rounded-xl font-bold uppercase text-[10px] transition ${
                          loginWallConfig.mosaicSpeed === spd
                            ? 'bg-amber-500 text-black'
                            : 'bg-gray-800 text-gray-300 hover:bg-gray-700'
                        }`}
                      >
                        {spd === 'slow' ? 'Chậm' : spd === 'normal' ? 'Chuẩn' : 'Nhanh'}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="p-3 rounded-xl bg-[var(--bg-elevated)] border border-gray-800 space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-gray-300">Độ Tối Lớp Phủ (Darkness)</span>
                    <span className="font-mono text-amber-400 font-bold">{loginWallConfig.darkness}%</span>
                  </div>
                  <input
                    type="range"
                    min="40"
                    max="85"
                    step="1"
                    value={loginWallConfig.darkness}
                    onChange={(e) => setLoginWallConfig({ ...loginWallConfig, darkness: parseInt(e.target.value) })}
                    className="w-full accent-amber-500 cursor-pointer"
                  />
                </div>
              </div>
            </div>
          )}

          {/* LIVE MINI PREVIEW OF LOGIN WALL */}
          <div className="space-y-2 pt-2">
            <h4 className="text-xs font-bold text-gray-300 uppercase tracking-wider">
              Xem Trước Trực Quan Màn Hình Đăng Nhập
            </h4>

            <div className="w-full h-80 rounded-3xl overflow-hidden relative border border-gray-800 flex items-center justify-center bg-black">
              {/* Background Render */}
              {loginWallConfig.mode === 'backdrop' ? (
                <img
                  src={imageUrl(loginWallConfig.backdropUrl)}
                  referrerPolicy="no-referrer"
                  alt="Login backdrop preview"
                  className="absolute inset-0 w-full h-full object-cover transition-all duration-300"
                  style={{ filter: `blur(${loginWallConfig.blur}px)` }}
                  onError={(e) => {
                    e.currentTarget.onerror = null
                    e.currentTarget.src = FALLBACK_POSTER
                  }}
                />
              ) : (
                /* 6-Column Vertical Poster Mosaic */
                <div className="absolute inset-0 grid grid-cols-6 gap-2 p-2 opacity-50 overflow-hidden pointer-events-none">
                  {Array.from({ length: 6 }).map((_, col) => (
                    <div key={col} className="space-y-2">
                      {Array.from({ length: 4 }).map((__, row) => (
                        <div
                          key={row}
                          className="w-full h-24 rounded-lg bg-gradient-to-t from-gray-800 to-gray-700 shadow-md"
                        />
                      ))}
                    </div>
                  ))}
                </div>
              )}

              {/* Darkness Overlay */}
              <div
                className="absolute inset-0 pointer-events-none transition-all duration-300"
                style={{ backgroundColor: `rgba(0, 0, 0, ${loginWallConfig.darkness / 100})` }}
              />

              {/* Miniature Login Card */}
              <div className="relative z-10 w-72 p-5 rounded-2xl bg-[var(--bg-elevated)]/90 border border-amber-500/40 shadow-2xl space-y-3 backdrop-blur-md">
                <div className="text-center space-y-0.5">
                  <div className="w-6 h-6 rounded-lg bg-amber-500 text-black font-black text-xs mx-auto flex items-center justify-center shadow-md">
                    M
                  </div>
                  <h5 className="font-extrabold text-sm text-white">Đăng Nhập MeoPhim</h5>
                  <p className="text-[10px] text-gray-400">Xem hàng ngàn bộ phim 4K miễn phí</p>
                </div>

                <div className="space-y-1.5">
                  <div className="h-7 rounded-lg bg-gray-900 border border-gray-700 px-2 flex items-center text-[10px] text-gray-500">
                    Email hoặc Tên đăng nhập...
                  </div>
                  <div className="h-7 rounded-lg bg-gray-900 border border-gray-700 px-2 flex items-center text-[10px] text-gray-500">
                    ••••••••••••
                  </div>
                </div>

                <button
                  type="button"
                  className="w-full py-1.5 rounded-lg bg-amber-500 text-black font-bold text-xs uppercase tracking-wider"
                >
                  Đăng Nhập Ngay
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
