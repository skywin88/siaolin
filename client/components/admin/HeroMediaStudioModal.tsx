import React, { useState, useEffect, useRef } from 'react'
import { Movie as IMovie } from 'interfaces'
import api from 'utils/api'
import { imageUrl, FALLBACK_POSTER, normalizeText } from 'utils'
import {
  FaTimes,
  FaFilm,
  FaImage,
  FaMagic,
  FaImages,
  FaCrosshairs,
  FaUpload,
  FaSave,
  FaSpinner,
  FaCheckCircle,
  FaExclamationCircle,
  FaMobileAlt,
  FaArrowsAlt,
  FaUndo,
} from 'react-icons/fa'

export type HeroStudioTab = 'image' | 'gallery'

export interface HeroMediaStudioModalProps {
  isOpen: boolean
  initialTab?: HeroStudioTab
  slideId: string
  movie: IMovie
  currentBackdropUrl?: string
  currentMobileBackdropUrl?: string
  currentTitleLogoUrl?: string
  hasCustomBackdrop?: boolean
  currentPreviewUrl?: string
  initialFocalX?: number
  initialFocalY?: number
  initialTitleLogoX?: number
  initialTitleLogoY?: number
  initialTitleLogoScale?: number
  initialStartTime?: number
  initialEndTime?: number
  initialAspectRatio?: string
  onClose: () => void
  onImageSaved?: (result: {
    customBackdrop?: string
    hero_backdrop_url?: string
    mobile_backdrop_url?: string
    hero_mobile_backdrop_url?: string
    title_logo_url?: string
    title_logo_x?: number
    title_logo_y?: number
    title_logo_scale?: number
    hero_focal_x?: number
    hero_focal_y?: number
    image_focal_x: number
    image_focal_y: number
    image_scale: number
  }) => void
  onVideoSaved?: (result: any) => void
  onPreviewUpdated?: (url: string) => void
  onCustomImageDeleted?: () => void
}

interface GalleryBackdrop {
  file_path: string
  width: number
  height: number
  aspect_ratio: number
  iso_639_1?: string | null
  original_url: string
  w1280_url: string
  w780_url: string
  preview_thumb: string
  is_textless: boolean
}

interface GalleryLogo {
  file_path: string
  width: number
  height: number
  iso_639_1?: string | null
  url: string
  original_url: string
  preview_thumb: string
}

export const HeroMediaStudioModal: React.FC<HeroMediaStudioModalProps> = ({
  isOpen,
  initialTab = 'image',
  slideId,
  movie,
  currentBackdropUrl,
  currentMobileBackdropUrl,
  currentTitleLogoUrl,
  initialFocalX,
  initialFocalY,
  initialTitleLogoX,
  initialTitleLogoY,
  initialTitleLogoScale,
  onClose,
  onImageSaved,
}) => {
  const [activeTab, setActiveTab] = useState<HeroStudioTab>(initialTab === 'gallery' ? 'gallery' : 'image')

  // Live media URLs
  const [liveBackdropUrl, setLiveBackdropUrl] = useState<string>(
    currentBackdropUrl ||
      (movie as any).hero_backdrop_url ||
      movie.custom_backdrop ||
      (movie as any).backdrop_url ||
      movie.image ||
      movie.poster_url ||
      ''
  )
  const [liveMobileBackdropUrl, setLiveMobileBackdropUrl] = useState<string>(
    currentMobileBackdropUrl ||
      (movie as any).hero_mobile_backdrop_url ||
      (movie as any).mobile_backdrop_url ||
      (movie as any).custom_mobile_backdrop ||
      ''
  )
  const [liveTitleLogoUrl, setLiveTitleLogoUrl] = useState<string>(
    currentTitleLogoUrl || (movie as any).title_logo_url || ''
  )

  // Focal point state (0 - 100%)
  const [focalX, setFocalX] = useState<number>(
    initialFocalX ??
      (movie as any).hero_focal_x ??
      (movie as any).image_focal_x ??
      50
  )
  const [focalY, setFocalY] = useState<number>(
    initialFocalY ??
      (movie as any).hero_focal_y ??
      (movie as any).image_focal_y ??
      20
  )

  // Title Logo position (-40%..+60% X, -40%..+40% Y) & scale (0.4x..2.5x)
  const [titleLogoX, setTitleLogoX] = useState<number>(
    initialTitleLogoX ?? (movie as any).title_logo_x ?? 0
  )
  const [titleLogoY, setTitleLogoY] = useState<number>(
    initialTitleLogoY ?? (movie as any).title_logo_y ?? 0
  )
  const [titleLogoScale, setTitleLogoScale] = useState<number>(
    initialTitleLogoScale ?? (movie as any).title_logo_scale ?? 1.0
  )
  const [isEditingLogoPos, setIsEditingLogoPos] = useState<boolean>(false)
  const logoDragRef = useRef<{
    active: boolean
    startClientX: number
    startClientY: number
    startLogoX: number
    startLogoY: number
  } | null>(null)
  const logoElementRef = useRef<HTMLDivElement>(null)

  // Operation states
  const [isEnriching, setIsEnriching] = useState(false)
  const [isSaving, setIsSaving] = useState(false)
  const [isUploadingBackdrop, setIsUploadingBackdrop] = useState(false)
  const [isUploadingMobileBackdrop, setIsUploadingMobileBackdrop] = useState(false)
  const [isUploadingLogo, setIsUploadingLogo] = useState(false)
  const [statusToast, setStatusToast] = useState<{
    type: 'success' | 'error' | 'info'
    message: string
  } | null>(null)

  // Gallery state
  const [galleryTab, setGalleryTab] = useState<'backdrops' | 'logos'>('backdrops')
  const [isLoadingGallery, setIsLoadingGallery] = useState(false)
  const [galleryBackdrops, setGalleryBackdrops] = useState<GalleryBackdrop[]>([])
  const [galleryLogos, setGalleryLogos] = useState<GalleryLogo[]>([])
  const [galleryLoaded, setGalleryLoaded] = useState(false)
  const [logoBroken, setLogoBroken] = useState(false)

  useEffect(() => {
    setLogoBroken(false)
  }, [liveTitleLogoUrl])

  const backdropInputRef = useRef<HTMLInputElement>(null)
  const mobileBackdropInputRef = useRef<HTMLInputElement>(null)
  const logoInputRef = useRef<HTMLInputElement>(null)
  const previewBoxRef = useRef<HTMLDivElement>(null)

  // Auto-dismiss toast after 4s
  useEffect(() => {
    if (!statusToast) return
    const timer = setTimeout(() => setStatusToast(null), 4000)
    return () => clearTimeout(timer)
  }, [statusToast])

  // Sync state when modal opens
  useEffect(() => {
    if (isOpen) {
      setActiveTab(initialTab === 'gallery' ? 'gallery' : 'image')
      setLiveBackdropUrl(
        currentBackdropUrl ||
          (movie as any).hero_backdrop_url ||
          movie.custom_backdrop ||
          (movie as any).backdrop_url ||
          movie.image ||
          movie.poster_url ||
          ''
      )
      setLiveMobileBackdropUrl(
        currentMobileBackdropUrl ||
          (movie as any).hero_mobile_backdrop_url ||
          (movie as any).mobile_backdrop_url ||
          (movie as any).custom_mobile_backdrop ||
          ''
      )
      setLiveTitleLogoUrl(
        currentTitleLogoUrl || (movie as any).title_logo_url || ''
      )
      setFocalX(
        initialFocalX ??
          (movie as any).hero_focal_x ??
          (movie as any).image_focal_x ??
          50
      )
      setFocalY(
        initialFocalY ??
          (movie as any).hero_focal_y ??
          (movie as any).image_focal_y ??
          20
      )
      setTitleLogoX(initialTitleLogoX ?? (movie as any).title_logo_x ?? 0)
      setTitleLogoY(initialTitleLogoY ?? (movie as any).title_logo_y ?? 0)
      setTitleLogoScale(initialTitleLogoScale ?? (movie as any).title_logo_scale ?? 1.0)
      setIsEditingLogoPos(false)
      setStatusToast(null)
      setGalleryLoaded(false)
    }
  }, [
    isOpen,
    initialTab,
    slideId,
    currentBackdropUrl,
    currentMobileBackdropUrl,
    currentTitleLogoUrl,
    initialFocalX,
    initialFocalY,
    initialTitleLogoX,
    initialTitleLogoY,
    initialTitleLogoScale,
    movie,
  ])

  // Close on Escape key
  useEffect(() => {
    if (!isOpen) return
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [isOpen, onClose])

  // Fetch KKPhim & TMDB Gallery data
  const fetchGallery = async () => {
    setIsLoadingGallery(true)
    try {
      const res = await api.get(`/api/admin/movies/${movie._id}/tmdb-gallery/`)
      if (res?.data) {
        setGalleryBackdrops(res.data.backdrops || [])
        setGalleryLogos(res.data.logos || [])
        setGalleryLoaded(true)
      }
    } catch (err: any) {
      setStatusToast({
        type: 'error',
        message: err?.detail || 'Không thể tải thư viện ảnh KKPhim / TMDB!',
      })
    } finally {
      setIsLoadingGallery(false)
    }
  }

  // 1-Click "Lấy ảnh nét & Logo"
  const handleEnrichTmdb = async () => {
    setIsEnriching(true)
    setStatusToast({
      type: 'info',
      message: 'Đang tự động kéo backdrop 4K & title logo PNG từ KKPhim / TMDB...',
    })
    try {
      const res = await api.post(`/api/admin/movies/${movie._id}/enrich-tmdb/`)
      const data = res?.data || {}

      if (data.hero_backdrop_url) {
        setLiveBackdropUrl(data.hero_backdrop_url)
      }
      if (data.mobile_backdrop_url) {
        setLiveMobileBackdropUrl(data.mobile_backdrop_url)
      }
      if (data.title_logo_url) {
        setLiveTitleLogoUrl(data.title_logo_url)
      }
      if (typeof data.hero_focal_x === 'number') {
        setFocalX(data.hero_focal_x)
      }
      if (typeof data.hero_focal_y === 'number') {
        setFocalY(data.hero_focal_y)
      }

      setStatusToast({
        type: 'success',
        message: '⚡ Lấy ảnh nét 4K & Title Logo PNG thành công!',
      })

      if (onImageSaved) {
        onImageSaved({
          customBackdrop: data.hero_backdrop_url || liveBackdropUrl,
          hero_backdrop_url: data.hero_backdrop_url || liveBackdropUrl,
          mobile_backdrop_url: data.mobile_backdrop_url || liveMobileBackdropUrl,
          title_logo_url: data.title_logo_url || liveTitleLogoUrl,
          hero_focal_x: data.hero_focal_x ?? focalX,
          hero_focal_y: data.hero_focal_y ?? focalY,
          image_focal_x: data.hero_focal_x ?? focalX,
          image_focal_y: data.hero_focal_y ?? focalY,
          image_scale: 1.0,
        })
      }
    } catch (err: any) {
      setStatusToast({
        type: 'error',
        message: err?.detail || 'Lỗi khi kéo media tự động!',
      })
    } finally {
      setIsEnriching(false)
    }
  }

  // Tự động tải thư viện ảnh khi mở trực tiếp vào tab Gallery
  useEffect(() => {
    if (isOpen && activeTab === 'gallery' && !galleryLoaded && !isLoadingGallery) {
      fetchGallery()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, activeTab, galleryLoaded])

  // Mở tab Gallery và tự động tải nếu chưa tải
  const handleOpenGalleryTab = () => {
    setActiveTab('gallery')
  }

  // Upload ảnh tùy chỉnh (Backdrop, Mobile Backdrop, hoặc Logo)
  const handleUploadFile = async (
    e: React.ChangeEvent<HTMLInputElement>,
    mediaKind: 'backdrop' | 'mobile_backdrop' | 'logo'
  ) => {
    const file = e.target.files?.[0]
    if (!file) return

    if (mediaKind === 'logo') {
      setIsUploadingLogo(true)
    } else if (mediaKind === 'mobile_backdrop') {
      setIsUploadingMobileBackdrop(true)
    } else {
      setIsUploadingBackdrop(true)
    }

    try {
      const prevDesktopBackdropUrl = liveBackdropUrl
      const formData = new FormData()
      formData.append('file', file)
      formData.append('media_kind', mediaKind)
      if (mediaKind === 'mobile_backdrop') {
        formData.append('target_field', 'hero_mobile_backdrop_url')
      }

      const targetId = slideId || movie._id
      const res = await api.post(
        `/api/admin/hero-banners/${targetId}/upload-custom/`,
        formData
      )
      const data = res?.data || {}
      const uploadedUrl: string =
        mediaKind === 'mobile_backdrop'
          ? data.hero_mobile_backdrop_url || data.mobile_backdrop_url || data.url || ''
          : data.url || ''

      if (uploadedUrl) {
        if (mediaKind === 'logo') {
          setLiveTitleLogoUrl(uploadedUrl)
          setStatusToast({
            type: 'success',
            message: 'Đã tải lên Title Logo PNG thành công!',
          })
          if (onImageSaved) {
            onImageSaved({
              title_logo_url: uploadedUrl,
              mobile_backdrop_url: liveMobileBackdropUrl,
              hero_mobile_backdrop_url: liveMobileBackdropUrl,
              hero_focal_x: focalX,
              hero_focal_y: focalY,
              image_focal_x: focalX,
              image_focal_y: focalY,
              image_scale: 1.0,
            })
          }
        } else if (mediaKind === 'mobile_backdrop') {
          // Write ONLY to mobile backdrop fields — NEVER overwrite Desktop hero_backdrop_url
          setLiveMobileBackdropUrl(uploadedUrl)
          if (
            data.banner?.hero_backdrop_url === uploadedUrl &&
            prevDesktopBackdropUrl &&
            prevDesktopBackdropUrl !== uploadedUrl
          ) {
            try {
              await api.patch(`/api/admin/hero-banners/${targetId}/media/`, {
                hero_backdrop_url: prevDesktopBackdropUrl,
                mobile_backdrop_url: uploadedUrl,
                hero_mobile_backdrop_url: uploadedUrl,
              })
            } catch {
              // Best-effort guard to keep desktop backdrop intact
            }
          }
          setStatusToast({
            type: 'success',
            message: 'Đã tải lên ảnh Backdrop Mobile tùy chọn thành công!',
          })
          if (onImageSaved) {
            onImageSaved({
              mobile_backdrop_url: uploadedUrl,
              hero_mobile_backdrop_url: uploadedUrl,
              title_logo_url: liveTitleLogoUrl,
              hero_focal_x: focalX,
              hero_focal_y: focalY,
              image_focal_x: focalX,
              image_focal_y: focalY,
              image_scale: 1.0,
            })
          }
        } else {
          setLiveBackdropUrl(uploadedUrl)
          setStatusToast({
            type: 'success',
            message: 'Đã tải lên ảnh Backdrop Desktop thành công!',
          })
          if (onImageSaved) {
            onImageSaved({
              customBackdrop: uploadedUrl,
              hero_backdrop_url: uploadedUrl,
              mobile_backdrop_url: liveMobileBackdropUrl,
              hero_mobile_backdrop_url: liveMobileBackdropUrl,
              title_logo_url: liveTitleLogoUrl,
              hero_focal_x: focalX,
              hero_focal_y: focalY,
              image_focal_x: focalX,
              image_focal_y: focalY,
              image_scale: 1.0,
            })
          }
        }
      }
    } catch (err: any) {
      setStatusToast({
        type: 'error',
        message: err?.detail || 'Lỗi khi tải ảnh lên máy chủ!',
      })
    } finally {
      if (mediaKind === 'logo') {
        setIsUploadingLogo(false)
        if (logoInputRef.current) logoInputRef.current.value = ''
      } else if (mediaKind === 'mobile_backdrop') {
        setIsUploadingMobileBackdrop(false)
        if (mobileBackdropInputRef.current) mobileBackdropInputRef.current.value = ''
      } else {
        setIsUploadingBackdrop(false)
        if (backdropInputRef.current) backdropInputRef.current.value = ''
      }
    }
  }

  // Click trực tiếp trên khung preview 16:9 để đặt Focal Point (khi không ở chế độ kéo Logo)
  const handlePreviewClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (isEditingLogoPos) return
    if (!previewBoxRef.current) return
    const rect = previewBoxRef.current.getBoundingClientRect()
    const x = Math.max(0, Math.min(100, Math.round(((e.clientX - rect.left) / rect.width) * 100)))
    const y = Math.max(0, Math.min(100, Math.round(((e.clientY - rect.top) / rect.height) * 100)))
    setFocalX(x)
    setFocalY(y)
  }

  // Kéo thả trực tiếp Title Logo PNG trong khung preview
  const handleLogoPointerDown = (e: React.PointerEvent<HTMLElement>) => {
    if (!liveTitleLogoUrl || logoBroken) return
    e.stopPropagation()
    e.preventDefault()
    try {
      e.currentTarget.setPointerCapture(e.pointerId)
    } catch {}
    logoDragRef.current = {
      active: true,
      startClientX: e.clientX,
      startClientY: e.clientY,
      startLogoX: titleLogoX,
      startLogoY: titleLogoY,
    }
  }

  const handleLogoPointerMove = (e: React.PointerEvent<HTMLElement>) => {
    const drag = logoDragRef.current
    if (!drag?.active) return
    e.stopPropagation()
    const el = logoElementRef.current
    const box = previewBoxRef.current?.getBoundingClientRect()
    const refWidth = Math.max(80, el?.offsetWidth || (box ? box.width * 0.35 : 160))
    const refHeight = Math.max(40, el?.offsetHeight || (box ? box.height * 0.18 : 60))
    const dxPct = Math.round(((e.clientX - drag.startClientX) / refWidth) * 100)
    const dyPct = Math.round(((e.clientY - drag.startClientY) / refHeight) * 100)
    setTitleLogoX(Math.min(60, Math.max(-40, drag.startLogoX + dxPct)))
    setTitleLogoY(Math.min(40, Math.max(-40, drag.startLogoY + dyPct)))
  }

  const handleLogoPointerUp = (e: React.PointerEvent<HTMLElement>) => {
    if (!logoDragRef.current?.active) return
    e.stopPropagation()
    try {
      e.currentTarget.releasePointerCapture(e.pointerId)
    } catch {}
    logoDragRef.current = null
  }

  // Lưu thiết lập Focal Point, Media & Title Logo Transform vĩnh viễn vào DB
  const handleSaveMediaSettings = async () => {
    setIsSaving(true)
    try {
      const targetId = slideId || movie._id
      const payload: Record<string, any> = {
        hero_backdrop_url: liveBackdropUrl,
        mobile_backdrop_url: liveMobileBackdropUrl,
        hero_mobile_backdrop_url: liveMobileBackdropUrl,
        title_logo_url: liveTitleLogoUrl,
        title_logo_x: titleLogoX,
        title_logo_y: titleLogoY,
        title_logo_scale: Number(titleLogoScale.toFixed(2)),
        hero_focal_x: focalX,
        hero_focal_y: focalY,
      }

      await api.patch(`/api/admin/hero-banners/${targetId}/media/`, payload)

      setStatusToast({
        type: 'success',
        message: 'Đã lưu thiết lập Hero Media, Logo PNG & Điểm nhìn thành công!',
      })

      if (onImageSaved) {
        onImageSaved({
          customBackdrop: liveBackdropUrl,
          hero_backdrop_url: liveBackdropUrl,
          mobile_backdrop_url: liveMobileBackdropUrl,
          hero_mobile_backdrop_url: liveMobileBackdropUrl,
          title_logo_url: liveTitleLogoUrl,
          title_logo_x: titleLogoX,
          title_logo_y: titleLogoY,
          title_logo_scale: Number(titleLogoScale.toFixed(2)),
          hero_focal_x: focalX,
          hero_focal_y: focalY,
          image_focal_x: focalX,
          image_focal_y: focalY,
          image_scale: 1.0,
        })
      }
    } catch (err: any) {
      setStatusToast({
        type: 'error',
        message: err?.detail || 'Không thể lưu thiết lập Hero Media!',
      })
    } finally {
      setIsSaving(false)
    }
  }

  if (!isOpen) return null

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="hero-media-studio-title"
      className="fixed inset-0 z-[90] bg-black/85 backdrop-blur-md flex items-center justify-center p-2 sm:p-5 overflow-y-auto animate-fadeIn select-none"
      onClick={onClose}
    >
      <div
        className="relative w-full max-w-5xl bg-[#0F1015] border border-amber-500/30 rounded-3xl shadow-[0_24px_80px_rgba(0,0,0,0.85)] overflow-hidden flex flex-col my-auto max-h-[94vh]"
        onClick={(e) => e.stopPropagation()}
      >
        {/* STUDIO HEADER */}
        <div className="bg-gradient-to-r from-[#0B0C10] via-[#141622] to-[#0B0C10] border-b border-white/10 px-5 pt-4 pb-3 flex flex-col gap-3 shrink-0">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center space-x-3 min-w-0">
              <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-amber-500/25 to-orange-500/15 border border-amber-500/40 flex items-center justify-center text-amber-400 shadow-[0_0_20px_rgba(245,158,11,0.25)] shrink-0">
                <FaFilm className="text-base" />
              </div>
              <div className="min-w-0">
                <div className="flex items-center space-x-2">
                  <h2
                    id="hero-media-studio-title"
                    className="text-sm sm:text-base font-black text-white truncate tracking-tight"
                  >
                    Hero Media Studio Điện Ảnh
                  </h2>
                  <span className="text-[10px] px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-300 font-mono font-bold border border-amber-500/40 uppercase">
                    OTT PRO
                  </span>
                </div>
                <p className="text-xs text-gray-400 truncate">
                  Phim: <strong className="text-gray-100">{normalizeText(movie.name)}</strong>
                  {movie.origin_name && (
                    <span className="text-amber-400/80 ml-1.5 font-medium">
                      ({normalizeText(movie.origin_name)})
                    </span>
                  )}
                </p>
              </div>
            </div>

            <button
              type="button"
              onClick={onClose}
              aria-label="Đóng Hero Media Studio"
              className="w-9 h-9 rounded-xl bg-white/5 hover:bg-rose-500 text-gray-400 hover:text-white flex items-center justify-center border border-white/10 transition cursor-pointer shrink-0"
            >
              <FaTimes className="text-sm" />
            </button>
          </div>

          {/* TAB BAR (EXACT 2 TABS: BACKDROP & LOGO + THƯ VIỆN ẢNH) */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5 bg-black/40 p-1.5 rounded-2xl border border-white/[0.07]">
              <button
                type="button"
                onClick={() => setActiveTab('image')}
                className={`px-3.5 py-1.5 rounded-xl text-xs sm:text-sm font-bold transition-all flex items-center space-x-1.5 cursor-pointer ${
                  activeTab === 'image'
                    ? 'bg-gradient-to-r from-amber-500 to-yellow-500 text-black shadow-[0_0_18px_rgba(245,158,11,0.45)]'
                    : 'text-gray-400 hover:text-white hover:bg-white/[0.06]'
                }`}
              >
                <FaImage className="text-xs" />
                <span>1. Thiết Lập Backdrop &amp; Logo</span>
              </button>

              <button
                type="button"
                onClick={handleOpenGalleryTab}
                className={`px-3.5 py-1.5 rounded-xl text-xs sm:text-sm font-bold transition-all flex items-center space-x-1.5 cursor-pointer ${
                  activeTab === 'gallery'
                    ? 'bg-gradient-to-r from-amber-500 to-yellow-500 text-black shadow-[0_0_18px_rgba(245,158,11,0.45)]'
                    : 'text-gray-400 hover:text-white hover:bg-white/[0.06]'
                }`}
              >
                <FaImages className="text-xs" />
                <span>2. Thư Viện Ảnh KKPhim &amp; TMDB</span>
              </button>
            </div>

            {/* 1-CLICK ENRICH BUTTON */}
            <button
              type="button"
              disabled={isEnriching}
              onClick={handleEnrichTmdb}
              className="px-3.5 py-1.5 rounded-xl text-xs sm:text-sm font-bold bg-gradient-to-r from-orange-600 to-amber-500 hover:from-orange-500 hover:to-amber-400 text-white flex items-center space-x-1.5 shadow-md transition disabled:opacity-50 cursor-pointer"
              title="Tự động tìm và gán Backdrop 4K và Title Logo PNG trong 1 click"
            >
              {isEnriching ? (
                <FaSpinner className="animate-spin text-xs" />
              ) : (
                <FaMagic className="text-xs text-yellow-200" />
              )}
              <span>Lấy ảnh nét &amp; Logo (1-Click)</span>
            </button>
          </div>
        </div>

        {/* NOTIFICATION TOAST */}
        {statusToast && (
          <div
            className={`px-4 py-2.5 text-xs font-semibold flex items-center space-x-2 border-b transition-all ${
              statusToast.type === 'success'
                ? 'bg-emerald-950/80 border-emerald-500/40 text-emerald-300'
                : statusToast.type === 'error'
                ? 'bg-rose-950/80 border-rose-500/40 text-rose-300'
                : 'bg-amber-950/80 border-amber-500/40 text-amber-300'
            }`}
          >
            {statusToast.type === 'success' ? (
              <FaCheckCircle className="text-sm shrink-0" />
            ) : statusToast.type === 'error' ? (
              <FaExclamationCircle className="text-sm shrink-0" />
            ) : (
              <FaSpinner className="animate-spin text-sm shrink-0" />
            )}
            <span>{statusToast.message}</span>
          </div>
        )}

        {/* MODAL BODY */}
        <div className="overflow-y-auto flex-1 p-4 sm:p-6">
          {/* TAB 1: THIẾT LẬP BACKDROP, FOCAL POINT & LOGO */}
          {activeTab === 'image' && (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
              {/* LEFT: 16:9 CINEMATIC REAL-TIME PREVIEW STAGE */}
              <div className="lg:col-span-7 flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center space-x-2">
                    <span className="text-xs font-bold uppercase tracking-wider text-gray-300 flex items-center gap-1.5">
                      <FaCrosshairs className="text-amber-400" />
                      {isEditingLogoPos
                        ? 'Kéo thả Logo PNG trên khung Preview'
                        : 'Khung Preview 16:9 Desktop (Click đặt điểm nhìn)'}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {liveTitleLogoUrl && !logoBroken && (
                      <button
                        type="button"
                        onClick={() => setIsEditingLogoPos((prev) => !prev)}
                        className={`px-2.5 py-1 rounded-lg text-[11px] font-bold flex items-center gap-1 border transition cursor-pointer ${
                          isEditingLogoPos
                            ? 'bg-amber-500 text-black border-amber-400 shadow'
                            : 'bg-white/5 hover:bg-white/10 text-amber-300 border-amber-500/30'
                        }`}
                      >
                        <FaArrowsAlt className="text-[10px]" />
                        <span>{isEditingLogoPos ? 'Đang chỉnh vị trí Logo' : 'Chỉnh vị trí Logo'}</span>
                      </button>
                    )}
                    <span className="text-xs font-mono font-bold text-amber-400 bg-amber-500/10 px-2 py-0.5 rounded border border-amber-500/20">
                      Focal: {focalX}%, {focalY}%
                    </span>
                  </div>
                </div>

                {/* 16:9 STAGE WITH OTT GRADIENTS AND INTERACTIVE RETICLE */}
                <div
                  ref={previewBoxRef}
                  onClick={handlePreviewClick}
                  onPointerDown={isEditingLogoPos ? handleLogoPointerDown : undefined}
                  onPointerMove={isEditingLogoPos ? handleLogoPointerMove : undefined}
                  onPointerUp={isEditingLogoPos ? handleLogoPointerUp : undefined}
                  onPointerCancel={isEditingLogoPos ? handleLogoPointerUp : undefined}
                  className={`relative aspect-video w-full rounded-2xl overflow-hidden bg-[var(--bg-page,#111111)] border border-white/15 shadow-2xl group select-none ${
                    isEditingLogoPos ? 'cursor-grab active:cursor-grabbing touch-none' : 'cursor-crosshair'
                  }`}
                >
                  {/* Backdrop Image */}
                  <img
                    key={imageUrl(liveBackdropUrl)}
                    src={imageUrl(liveBackdropUrl)}
                    alt={normalizeText(movie.name)}
                    referrerPolicy="no-referrer"
                    className="w-full h-full object-cover transition-all duration-150"
                    style={{
                      objectPosition: `${focalX}% ${focalY}%`,
                    }}
                    onError={(e) => {
                      const el = e.currentTarget
                      const fallbackCandidate = imageUrl(
                        (movie as any).backdrop_url || movie.poster_url
                      )
                      if (
                        fallbackCandidate !== FALLBACK_POSTER &&
                        el.dataset.triedMovieFallback !== '1' &&
                        el.getAttribute('src') !== fallbackCandidate
                      ) {
                        el.dataset.triedMovieFallback = '1'
                        el.src = fallbackCandidate
                        return
                      }
                      if (el.getAttribute('src') !== FALLBACK_POSTER) {
                        el.src = FALLBACK_POSTER
                      }
                    }}
                  />

                  {/* 3 OTT GRADIENTS IDENTICAL TO LIVE HERO BANNER */}
                  {/* Layer 1: Top header fade */}
                  <div
                    className="pointer-events-none absolute top-0 inset-x-0 h-16 sm:h-20 z-10"
                    style={{
                      background:
                        'linear-gradient(to bottom, rgb(var(--bg-page-rgb, 17 17 17) / 0.78) 0%, rgb(var(--bg-page-rgb, 17 17 17) / 0.32) 14%, rgb(var(--bg-page-rgb, 17 17 17) / 0) 28%)',
                    }}
                  />
                  {/* Layer 2: Bottom-left radial vignette */}
                  <div
                    className="pointer-events-none absolute inset-0 z-10"
                    style={{
                      background:
                        'radial-gradient(ellipse 58% 72% at 14% 72%, rgb(var(--bg-page-rgb, 17 17 17) / 0.82) 0%, rgb(var(--bg-page-rgb, 17 17 17) / 0.38) 52%, rgb(var(--bg-page-rgb, 17 17 17) / 0) 100%)',
                    }}
                  />
                  {/* Layer 3: Eased bottom fade */}
                  <div
                    className="pointer-events-none absolute -bottom-[2px] inset-x-0 h-[58%] z-10"
                    style={{
                      background: `linear-gradient(
                        to bottom,
                        rgb(var(--bg-page-rgb, 17 17 17) / 0) 0%,
                        rgb(var(--bg-page-rgb, 17 17 17) / 0.05) 20%,
                        rgb(var(--bg-page-rgb, 17 17 17) / 0.18) 38%,
                        rgb(var(--bg-page-rgb, 17 17 17) / 0.42) 56%,
                        rgb(var(--bg-page-rgb, 17 17 17) / 0.72) 74%,
                        rgb(var(--bg-page-rgb, 17 17 17) / 0.94) 90%,
                        rgb(var(--bg-page-rgb, 17 17 17) / 1) 100%
                      )`,
                    }}
                  />

                  {/* TITLE LOGO / TYPOGRAPHY OVERLAY AT BOTTOM-LEFT (DIRECT DRAG SUPPORTED) */}
                  <div className="absolute bottom-3 left-4 z-20 max-w-[65%] pointer-events-none">
                    {liveTitleLogoUrl && !logoBroken ? (
                      <div
                        ref={logoElementRef}
                        onClick={(e) => e.stopPropagation()}
                        onPointerDown={handleLogoPointerDown}
                        onPointerMove={handleLogoPointerMove}
                        onPointerUp={handleLogoPointerUp}
                        onPointerCancel={handleLogoPointerUp}
                        title="Kéo để di chuyển vị trí Title Logo PNG"
                        style={{
                          transform: `translate(${titleLogoX}%, ${titleLogoY}%) scale(${titleLogoScale})`,
                          transformOrigin: 'left bottom',
                        }}
                        className={`pointer-events-auto inline-block cursor-grab active:cursor-grabbing touch-none rounded-lg transition-shadow ${
                          isEditingLogoPos
                            ? 'ring-2 ring-dashed ring-amber-400 bg-black/20 p-1'
                            : 'hover:ring-1 hover:ring-amber-400/60'
                        }`}
                      >
                        <img
                          src={imageUrl(liveTitleLogoUrl)}
                          alt={normalizeText(movie.name)}
                          referrerPolicy="no-referrer"
                          draggable={false}
                          className="max-h-14 max-w-full object-contain drop-shadow-[0_4px_16px_rgba(0,0,0,0.9)] pointer-events-none"
                          onError={() => setLogoBroken(true)}
                        />
                      </div>
                    ) : (
                      <div>
                        <h3 className="text-lg font-black text-white leading-[1.22] drop-shadow-[0_4px_14px_rgba(0,0,0,0.95)]">
                          {normalizeText(movie.name)}
                        </h3>
                        {movie.origin_name && (
                          <p className="text-[10px] uppercase font-bold text-amber-300 tracking-wider">
                            {normalizeText(movie.origin_name)}
                          </p>
                        )}
                      </div>
                    )}
                  </div>

                  {/* INTERACTIVE FOCAL POINT CROSSHAIR TARGET */}
                  <div
                    className="absolute pointer-events-none z-30 transition-transform duration-75"
                    style={{
                      left: `${focalX}%`,
                      top: `${focalY}%`,
                      transform: 'translate(-50%, -50%)',
                    }}
                  >
                    <div className="w-8 h-8 rounded-full border-2 border-amber-400 bg-amber-400/20 flex items-center justify-center shadow-[0_0_12px_rgba(245,158,11,0.8)]">
                      <div className="w-2 h-2 rounded-full bg-white animate-ping" />
                    </div>
                  </div>
                </div>

                {/* QUICK FOCAL PRESETS */}
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <span className="text-[11px] font-semibold text-gray-400">
                    Vị trí nhanh:
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      setFocalX(50)
                      setFocalY(20)
                    }}
                    className="px-2.5 py-1 rounded-lg bg-white/5 hover:bg-white/10 text-[11px] text-gray-300 hover:text-white border border-white/10 transition cursor-pointer"
                  >
                    👤 Mặt nhân vật (50%, 20%)
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setFocalX(50)
                      setFocalY(50)
                    }}
                    className="px-2.5 py-1 rounded-lg bg-white/5 hover:bg-white/10 text-[11px] text-gray-300 hover:text-white border border-white/10 transition cursor-pointer"
                  >
                    🎯 Trung tâm (50%, 50%)
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setFocalX(75)
                      setFocalY(25)
                    }}
                    className="px-2.5 py-1 rounded-lg bg-white/5 hover:bg-white/10 text-[11px] text-gray-300 hover:text-white border border-white/10 transition cursor-pointer"
                  >
                    👉 Bên phải (75%, 25%)
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setFocalX(25)
                      setFocalY(25)
                    }}
                    className="px-2.5 py-1 rounded-lg bg-white/5 hover:bg-white/10 text-[11px] text-gray-300 hover:text-white border border-white/10 transition cursor-pointer"
                  >
                    👈 Bên trái (25%, 25%)
                  </button>
                </div>
              </div>

              {/* RIGHT: CONTROLS, SLIDERS & UPLOAD PANELS */}
              <div className="lg:col-span-5 flex flex-col gap-4">
                {/* 1. FOCAL SLIDERS */}
                <div className="bg-[#141620] border border-white/10 rounded-2xl p-4 flex flex-col gap-3">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-amber-400 flex items-center gap-1.5">
                    <FaCrosshairs />
                    Căn Chỉnh Điểm Nhìn (Focal Point)
                  </h3>

                  {/* Focal X Slider */}
                  <div className="flex flex-col gap-1">
                    <div className="flex justify-between text-xs text-gray-300">
                      <span>Focal X (Trái ↔ Phải)</span>
                      <span className="font-mono font-bold text-amber-400">
                        {focalX}%
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={100}
                      step={1}
                      value={focalX}
                      onChange={(e) => setFocalX(Number(e.target.value))}
                      className="w-full accent-amber-500 cursor-pointer"
                    />
                  </div>

                  {/* Focal Y Slider */}
                  <div className="flex flex-col gap-1">
                    <div className="flex justify-between text-xs text-gray-300">
                      <span>Focal Y (Trên ↕ Dưới)</span>
                      <span className="font-mono font-bold text-amber-400">
                        {focalY}%
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={100}
                      step={1}
                      value={focalY}
                      onChange={(e) => setFocalY(Number(e.target.value))}
                      className="w-full accent-amber-500 cursor-pointer"
                    />
                  </div>
                </div>

                {/* 1B. TITLE LOGO PNG POSITION & SCALE */}
                <div className="bg-[#141620] border border-white/10 rounded-2xl p-4 flex flex-col gap-3">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-amber-400 flex items-center gap-1.5">
                      <FaArrowsAlt />
                      Vị Trí &amp; Tỷ Lệ Title Logo PNG
                    </h3>
                    <button
                      type="button"
                      onClick={() => {
                        setTitleLogoX(0)
                        setTitleLogoY(0)
                        setTitleLogoScale(1.0)
                      }}
                      className="px-2 py-1 rounded-lg bg-white/5 hover:bg-white/10 border border-white/10 text-[10px] font-bold text-gray-300 hover:text-white flex items-center gap-1 transition cursor-pointer"
                    >
                      <FaUndo className="text-[9px]" />
                      <span>Đặt lại vị trí Logo</span>
                    </button>
                  </div>

                  {/* Logo X Slider (-40% to +60%) */}
                  <div className="flex flex-col gap-1">
                    <div className="flex justify-between text-xs text-gray-300">
                      <span>Vị trí Ngang (X)</span>
                      <span className="font-mono font-bold text-amber-400">
                        {titleLogoX > 0 ? `+${titleLogoX}%` : `${titleLogoX}%`}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-40}
                      max={60}
                      step={1}
                      value={titleLogoX}
                      onChange={(e) => setTitleLogoX(Number(e.target.value))}
                      className="w-full accent-amber-500 cursor-pointer"
                    />
                  </div>

                  {/* Logo Y Slider (-40% to +40%) */}
                  <div className="flex flex-col gap-1">
                    <div className="flex justify-between text-xs text-gray-300">
                      <span>Vị trí Dọc (Y)</span>
                      <span className="font-mono font-bold text-amber-400">
                        {titleLogoY > 0 ? `+${titleLogoY}%` : `${titleLogoY}%`}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-40}
                      max={40}
                      step={1}
                      value={titleLogoY}
                      onChange={(e) => setTitleLogoY(Number(e.target.value))}
                      className="w-full accent-amber-500 cursor-pointer"
                    />
                  </div>

                  {/* Logo Scale Slider (0.4x to 2.5x) */}
                  <div className="flex flex-col gap-1">
                    <div className="flex justify-between text-xs text-gray-300">
                      <span>Kích thước Logo (Scale)</span>
                      <span className="font-mono font-bold text-amber-400">
                        {titleLogoScale.toFixed(2)}x
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0.4}
                      max={2.5}
                      step={0.05}
                      value={titleLogoScale}
                      onChange={(e) => setTitleLogoScale(Number(e.target.value))}
                      className="w-full accent-amber-500 cursor-pointer"
                    />
                  </div>
                </div>

                {/* 2. UPLOAD & SELECT ACTIONS */}
                <div className="bg-[#141620] border border-white/10 rounded-2xl p-4 flex flex-col gap-3">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-gray-200 flex items-center gap-1.5">
                    <FaUpload className="text-amber-400" />
                    Tải Lên Ảnh Desktop, Mobile &amp; Logo
                  </h3>

                  {/* Upload Desktop Backdrop Button */}
                  <div className="flex items-center gap-2">
                    <input
                      type="file"
                      ref={backdropInputRef}
                      accept="image/jpeg,image/png,image/webp"
                      onChange={(e) => handleUploadFile(e, 'backdrop')}
                      className="hidden"
                    />
                    <button
                      type="button"
                      disabled={isUploadingBackdrop}
                      onClick={() => backdropInputRef.current?.click()}
                      className="flex-1 px-3 py-2 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 text-xs font-semibold text-white flex items-center justify-center gap-2 transition disabled:opacity-50 cursor-pointer"
                    >
                      {isUploadingBackdrop ? (
                        <FaSpinner className="animate-spin text-xs text-amber-400" />
                      ) : (
                        <FaImage className="text-xs text-amber-400" />
                      )}
                      <span>Tải Backdrop Desktop (JPG/WEBP)</span>
                    </button>
                  </div>

                  {/* Upload Mobile Backdrop Button */}
                  <div className="flex items-center gap-2">
                    <input
                      type="file"
                      ref={mobileBackdropInputRef}
                      accept="image/jpeg,image/png,image/webp"
                      onChange={(e) => handleUploadFile(e, 'mobile_backdrop')}
                      className="hidden"
                    />
                    <button
                      type="button"
                      disabled={isUploadingMobileBackdrop}
                      onClick={() => mobileBackdropInputRef.current?.click()}
                      className="flex-1 px-3 py-2 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 text-xs font-semibold text-white flex items-center justify-center gap-2 transition disabled:opacity-50 cursor-pointer"
                    >
                      {isUploadingMobileBackdrop ? (
                        <FaSpinner className="animate-spin text-xs text-amber-400" />
                      ) : (
                        <FaMobileAlt className="text-xs text-amber-400" />
                      )}
                      <span>Tải ảnh Mobile (Dọc 2:3 tùy chọn)</span>
                    </button>
                  </div>

                  {/* Upload Logo Button */}
                  <div className="flex items-center gap-2">
                    <input
                      type="file"
                      ref={logoInputRef}
                      accept="image/png"
                      onChange={(e) => handleUploadFile(e, 'logo')}
                      className="hidden"
                    />
                    <button
                      type="button"
                      disabled={isUploadingLogo}
                      onClick={() => logoInputRef.current?.click()}
                      className="flex-1 px-3 py-2 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 text-xs font-semibold text-white flex items-center justify-center gap-2 transition disabled:opacity-50 cursor-pointer"
                    >
                      {isUploadingLogo ? (
                        <FaSpinner className="animate-spin text-xs text-amber-400" />
                      ) : (
                        <FaFilm className="text-xs text-amber-400" />
                      )}
                      <span>Tải Title Logo (PNG trong suốt)</span>
                    </button>
                  </div>

                  {/* Open Gallery Button */}
                  <button
                    type="button"
                    onClick={handleOpenGalleryTab}
                    className="w-full px-3 py-2 rounded-xl bg-gradient-to-r from-amber-500/20 to-orange-500/20 hover:from-amber-500/30 hover:to-orange-500/30 border border-amber-500/30 text-xs font-bold text-amber-300 flex items-center justify-center gap-2 transition cursor-pointer"
                  >
                    <FaImages className="text-xs" />
                    <span>Chọn từ Thư Viện Ảnh KKPhim / TMDB...</span>
                  </button>
                </div>

                {/* 3. DIRECT URL INPUTS */}
                <div className="bg-[#141620] border border-white/10 rounded-2xl p-4 flex flex-col gap-2.5">
                  <div className="flex flex-col gap-1">
                    <label className="text-[11px] font-semibold text-gray-400">
                      Link Hero Backdrop Desktop:
                    </label>
                    <input
                      type="text"
                      value={liveBackdropUrl}
                      onChange={(e) => setLiveBackdropUrl(e.target.value)}
                      placeholder="https://... hoặc /media/..."
                      className="w-full bg-black/40 border border-white/10 rounded-xl px-3 py-1.5 text-xs text-gray-200 focus:outline-none focus:border-amber-500"
                    />
                  </div>

                  <div className="flex flex-col gap-1">
                    <label className="text-[11px] font-semibold text-gray-400">
                      Link Mobile Backdrop (tùy chọn màn hình dọc):
                    </label>
                    <input
                      type="text"
                      value={liveMobileBackdropUrl}
                      onChange={(e) => setLiveMobileBackdropUrl(e.target.value)}
                      placeholder="https://... (tùy chọn, mặc định lấy poster)"
                      className="w-full bg-black/40 border border-white/10 rounded-xl px-3 py-1.5 text-xs text-gray-200 focus:outline-none focus:border-amber-500"
                    />
                  </div>

                  <div className="flex flex-col gap-1">
                    <label className="text-[11px] font-semibold text-gray-400">
                      Link Title Logo PNG trong suốt:
                    </label>
                    <input
                      type="text"
                      value={liveTitleLogoUrl}
                      onChange={(e) => setLiveTitleLogoUrl(e.target.value)}
                      placeholder="https://... hoặc /media/...png"
                      className="w-full bg-black/40 border border-white/10 rounded-xl px-3 py-1.5 text-xs text-gray-200 focus:outline-none focus:border-amber-500"
                    />
                  </div>
                </div>

                {/* 4. SAVE BUTTON */}
                <button
                  type="button"
                  disabled={isSaving}
                  onClick={handleSaveMediaSettings}
                  className="w-full py-3 rounded-2xl bg-gradient-to-r from-amber-500 to-yellow-500 hover:from-amber-400 hover:to-yellow-400 text-black font-extrabold text-sm flex items-center justify-center gap-2 shadow-[0_0_24px_rgba(245,158,11,0.4)] transition disabled:opacity-50 cursor-pointer"
                >
                  {isSaving ? (
                    <FaSpinner className="animate-spin text-sm" />
                  ) : (
                    <FaSave className="text-sm" />
                  )}
                  <span>Lưu Thiết Lập Hero Media</span>
                </button>
              </div>
            </div>
          )}

          {/* TAB 2: THƯ VIỆN ẢNH KKPHIM & TMDB */}
          {activeTab === 'gallery' && (
            <div className="flex flex-col gap-4">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-3">
                <div className="flex items-center space-x-2">
                  <button
                    type="button"
                    onClick={() => setActiveTab('image')}
                    className="px-2.5 py-1 rounded-lg bg-white/5 hover:bg-white/10 text-xs text-gray-300 flex items-center gap-1.5 border border-white/10 transition cursor-pointer"
                  >
                    <span>← Quay lại Thiết lập</span>
                  </button>

                  <div className="flex items-center space-x-1.5 bg-black/40 p-1 rounded-xl border border-white/10 ml-2">
                    <button
                      type="button"
                      onClick={() => setGalleryTab('backdrops')}
                      className={`px-3 py-1 rounded-lg text-xs font-bold transition cursor-pointer ${
                        galleryTab === 'backdrops'
                          ? 'bg-amber-500 text-black shadow'
                          : 'text-gray-400 hover:text-white'
                      }`}
                    >
                      Backdrops ({galleryBackdrops.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setGalleryTab('logos')}
                      className={`px-3 py-1 rounded-lg text-xs font-bold transition cursor-pointer ${
                        galleryTab === 'logos'
                          ? 'bg-amber-500 text-black shadow'
                          : 'text-gray-400 hover:text-white'
                      }`}
                    >
                      Title Logos PNG ({galleryLogos.length})
                    </button>
                  </div>
                </div>

                <button
                  type="button"
                  disabled={isLoadingGallery}
                  onClick={fetchGallery}
                  className="px-3 py-1.5 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 text-xs text-gray-200 flex items-center gap-1.5 transition disabled:opacity-50 cursor-pointer"
                >
                  {isLoadingGallery && <FaSpinner className="animate-spin text-xs" />}
                  <span>Tải lại Thư viện</span>
                </button>
              </div>

              {isLoadingGallery ? (
                <div className="py-20 flex flex-col items-center justify-center gap-3 text-gray-400">
                  <FaSpinner className="animate-spin text-2xl text-amber-400" />
                  <p className="text-xs">Đang tải thư viện ảnh KKPhim &amp; TMDB...</p>
                </div>
              ) : galleryTab === 'backdrops' ? (
                <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3.5">
                  {galleryBackdrops.length === 0 ? (
                    <div className="col-span-full py-16 text-center text-gray-500 text-xs">
                      Không tìm thấy ảnh Backdrop nào từ KKPhim / TMDB. Hãy nhấn nút &quot;Lấy ảnh nét &amp; Logo (1-Click)&quot; phía trên.
                    </div>
                  ) : (
                    galleryBackdrops.map((b, idx) => {
                      const isSelected = liveBackdropUrl === b.original_url || liveBackdropUrl === b.w1280_url
                      return (
                        <div
                          key={idx}
                          className={`relative rounded-xl overflow-hidden border bg-black/40 group transition-all ${
                            isSelected
                              ? 'border-amber-500 ring-2 ring-amber-500 shadow-lg'
                              : 'border-white/10 hover:border-white/30'
                          }`}
                        >
                          <div className="aspect-video w-full overflow-hidden bg-black/60 relative">
                            <img
                              src={imageUrl(b.preview_thumb || b.w780_url)}
                              alt={`Backdrop ${idx + 1}`}
                              referrerPolicy="no-referrer"
                              onError={(e) => {
                                if (e.currentTarget.getAttribute('src') !== FALLBACK_POSTER) {
                                  e.currentTarget.src = FALLBACK_POSTER
                                }
                              }}
                              className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-200"
                            />
                            {b.is_textless && (
                              <span className="absolute top-1.5 left-1.5 px-1.5 py-0.5 rounded bg-emerald-500/80 text-[10px] font-bold text-white shadow">
                                Không Chữ (Textless)
                              </span>
                            )}
                            <span className="absolute bottom-1.5 right-1.5 px-1.5 py-0.5 rounded bg-black/70 text-[10px] font-mono text-gray-200">
                              {b.width}x{b.height}
                            </span>
                          </div>

                          <div className="p-2 flex items-center justify-between gap-1.5">
                            <span className="text-[11px] text-gray-400 truncate">
                              {b.iso_639_1 ? b.iso_639_1.toUpperCase() : 'Global'}
                            </span>
                            <div className="flex items-center gap-1">
                              <button
                                type="button"
                                onClick={() => {
                                  setLiveBackdropUrl(b.original_url || b.w1280_url)
                                  setActiveTab('image')
                                  setStatusToast({
                                    type: 'success',
                                    message: 'Đã chọn ảnh Backdrop Desktop!',
                                  })
                                }}
                                className={`px-2 py-1 rounded text-[10px] font-bold transition cursor-pointer ${
                                  isSelected
                                    ? 'bg-amber-500 text-black'
                                    : 'bg-white/10 hover:bg-amber-500 hover:text-black text-white'
                                }`}
                              >
                                {isSelected ? 'Đang chọn' : 'Desktop'}
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  setLiveMobileBackdropUrl(b.original_url || b.w1280_url)
                                  setStatusToast({
                                    type: 'success',
                                    message: 'Đã gán cho ảnh Mobile!',
                                  })
                                }}
                                className="px-2 py-1 rounded text-[10px] font-bold bg-white/10 hover:bg-cyan-500 hover:text-black text-white transition cursor-pointer"
                                title="Áp dụng làm ảnh Mobile"
                              >
                                Mobile
                              </button>
                            </div>
                          </div>
                        </div>
                      )
                    })
                  )}
                </div>
              ) : (
                <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3.5">
                  {galleryLogos.length === 0 ? (
                    <div className="col-span-full py-16 text-center text-gray-500 text-xs">
                      Không tìm thấy Title Logo PNG nào từ KKPhim / TMDB.
                    </div>
                  ) : (
                    galleryLogos.map((l, idx) => {
                      const isSelected = liveTitleLogoUrl === l.url || liveTitleLogoUrl === l.original_url
                      return (
                        <div
                          key={idx}
                          className={`relative rounded-xl overflow-hidden border bg-[#141620] group transition-all ${
                            isSelected
                              ? 'border-amber-500 ring-2 ring-amber-500 shadow-lg'
                              : 'border-white/10 hover:border-white/30'
                          }`}
                        >
                          <div className="aspect-[16/9] w-full p-4 flex items-center justify-center bg-[radial-gradient(#2a2d3e_1px,transparent_1px)] [background-size:12px_12px]">
                            <img
                              src={imageUrl(l.url || l.original_url)}
                              alt={`Logo ${idx + 1}`}
                              referrerPolicy="no-referrer"
                              onError={(e) => {
                                if (e.currentTarget.getAttribute('src') !== FALLBACK_POSTER) {
                                  e.currentTarget.src = FALLBACK_POSTER
                                }
                              }}
                              className="max-h-16 max-w-full object-contain drop-shadow-[0_4px_12px_rgba(0,0,0,0.9)]"
                            />
                          </div>

                          <div className="p-2 border-t border-white/5 flex items-center justify-between gap-2">
                            <span className="text-[11px] text-gray-400">
                              {l.iso_639_1 ? l.iso_639_1.toUpperCase() : 'PNG'} ({l.width}x{l.height})
                            </span>
                            <button
                              type="button"
                              onClick={() => {
                                setLiveTitleLogoUrl(l.url || l.original_url)
                                setActiveTab('image')
                                setStatusToast({
                                  type: 'success',
                                  message: 'Đã chọn Title Logo PNG!',
                                })
                              }}
                              className={`px-2 py-1 rounded text-[11px] font-bold transition cursor-pointer ${
                                isSelected
                                  ? 'bg-amber-500 text-black'
                                  : 'bg-white/10 hover:bg-amber-500 hover:text-black text-white'
                              }`}
                            >
                              {isSelected ? 'Đang chọn' : 'Áp dụng Logo'}
                            </button>
                          </div>
                        </div>
                      )
                    })
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

export default HeroMediaStudioModal
