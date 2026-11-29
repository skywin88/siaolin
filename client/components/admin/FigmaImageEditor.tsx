import React, { useState, useRef, useEffect, useCallback } from 'react'
import api from 'utils/api'
import {
  FaCrop,
  FaSearchPlus,
  FaSearchMinus,
  FaUndo,
  FaDownload,
  FaCheck,
  FaTimes,
  FaUpload,
  FaExpandArrowsAlt,
  FaTh,
  FaShieldAlt,
  FaEye,
  FaLink,
  FaTrash,
  FaCheckCircle,
  FaExclamationTriangle,
  FaCloudUploadAlt,
} from 'react-icons/fa'

export type AspectRatioType = '16:9' | '2:3' | '21:9'

export interface ImageEditorMeta {
  scale: number
  offsetX: number
  offsetY: number
  aspectRatio: AspectRatioType
  cropBox: { x: number; y: number; width: number; height: number }
  canvasWidth: number
  canvasHeight: number
  sourceResolution?: { width: number; height: number }
  exportResolution?: { width: number; height: number }
  uploadedUrl?: string
}

export interface SampleImageOption {
  name: string
  url: string
}

export interface FigmaImageEditorProps {
  imageUrl?: string
  initialAspectRatio?: AspectRatioType
  title?: string
  movieTitle?: string
  heroItemId?: string
  slideId?: string
  sampleImages?: SampleImageOption[]
  hasCustomBackdrop?: boolean
  embedded?: boolean
  onExport?: (dataUrl: string, meta: ImageEditorMeta, blob?: Blob) => void | Promise<void>
  onCustomImageDeleted?: () => void
  onCancel?: () => void
}

const ASPECT_RATIO_PRESETS: {
  id: AspectRatioType
  label: string
  sublabel: string
  ratio: number
  exportWidth: number
  exportHeight: number
}[] = [
  { id: '16:9', label: '16:9', sublabel: 'Banner / Rail', ratio: 16 / 9, exportWidth: 1920, exportHeight: 1080 },
  { id: '2:3', label: '2:3', sublabel: 'Portrait Poster', ratio: 2 / 3, exportWidth: 1200, exportHeight: 1800 },
  { id: '21:9', label: '21:9', sublabel: 'Ultrawide Hero', ratio: 21 / 9, exportWidth: 2560, exportHeight: 1097 },
]

const DEFAULT_SAMPLE_IMAGES: SampleImageOption[] = [
  {
    name: 'Cyber Hero (16:9)',
    url: 'https://images.unsplash.com/photo-1578632767115-351597cf2477?auto=format&fit=crop&w=1920&q=80',
  },
  {
    name: 'Dark Cinema (21:9)',
    url: 'https://images.unsplash.com/photo-1536440136628-849c177e76a1?auto=format&fit=crop&w=2560&q=80',
  },
  {
    name: 'Action Poster (2:3)',
    url: 'https://images.unsplash.com/photo-1534447677768-be436bb09401?auto=format&fit=crop&w=1200&q=80',
  },
]

function isLocalOrInlineImageUrl(url: string): boolean {
  const trimmed = (url || '').trim()
  if (!trimmed) return true
  if (trimmed.startsWith('data:') || trimmed.startsWith('blob:')) return true
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) return true
  if (typeof window !== 'undefined') {
    try {
      const parsed = new URL(trimmed, window.location.origin)
      return parsed.origin === window.location.origin
    } catch {
      return false
    }
  }
  return false
}

function buildAdminAuthHeaders(): Record<string, string> {
  const headers: Record<string, string> = {}
  if (typeof window !== 'undefined') {
    const adminToken = localStorage.getItem('meophim_admin_token')
    if (adminToken) {
      headers['Authorization'] = `Bearer ${adminToken}`
    } else {
      try {
        const rawUser = localStorage.getItem('userInfo')
        if (rawUser) {
          const parsed = JSON.parse(rawUser)
          if (parsed?.token) {
            headers['Authorization'] = `Bearer ${parsed.token}`
          }
        }
      } catch {}
    }
  }
  return headers
}

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        resolve(reader.result)
      } else {
        reject(new Error('Không thể đọc dữ liệu ảnh WebP'))
      }
    }
    reader.onerror = () => reject(new Error('Lỗi chuyển đổi ảnh WebP'))
    reader.readAsDataURL(blob)
  })
}

export const FigmaImageEditor: React.FC<FigmaImageEditorProps> = ({
  imageUrl = DEFAULT_SAMPLE_IMAGES[1].url,
  initialAspectRatio = '16:9',
  title = 'Figma-Style Canvas Image Editor',
  movieTitle = 'AVATAR: DÒNG CHẢY CỦA NƯỚC (2026)',
  heroItemId,
  slideId,
  sampleImages,
  hasCustomBackdrop = false,
  embedded = false,
  onExport,
  onCustomImageDeleted,
  onCancel,
}) => {
  const targetBannerId = heroItemId || slideId || ''
  const resolvedSamples =
    sampleImages && sampleImages.length > 0 ? sampleImages.slice(0, 3) : DEFAULT_SAMPLE_IMAGES

  // Current source URL requested by user & safe CORS-clean display URL (blob/data/same-origin)
  const [currentImageSrc, setCurrentImageSrc] = useState<string>(imageUrl || DEFAULT_SAMPLE_IMAGES[1].url)
  const [safeDisplaySrc, setSafeDisplaySrc] = useState<string>('')
  const [aspectRatio, setAspectRatio] = useState<AspectRatioType>(initialAspectRatio)

  // Sync incoming imageUrl prop when banner/slide changes
  useEffect(() => {
    if (imageUrl && imageUrl.trim()) {
      setCurrentImageSrc(imageUrl)
      setExportedResult(null)
    }
  }, [imageUrl])

  // Canvas Workspace Dimensions
  const containerRef = useRef<HTMLDivElement>(null)
  const [workspaceSize, setWorkspaceSize] = useState<{ width: number; height: number }>({
    width: 800,
    height: 460,
  })

  // Image Loaded state and natural dimensions
  const [imageLoaded, setImageLoaded] = useState<boolean>(false)
  const [imageLoading, setImageLoading] = useState<boolean>(true)
  const [isCanvasTainted, setIsCanvasTainted] = useState<boolean>(false)
  const [imageLoadError, setImageLoadError] = useState<string | null>(null)
  const [imageNaturalSize, setImageNaturalSize] = useState<{ width: number; height: number }>({
    width: 1920,
    height: 1080,
  })
  const imageElementRef = useRef<HTMLImageElement | null>(null)
  const activeObjectUrlRef = useRef<string | null>(null)

  // Zoom & Pan state
  const [scale, setScale] = useState<number>(1)
  const [offsetX, setOffsetX] = useState<number>(0)
  const [offsetY, setOffsetY] = useState<number>(0)

  // Crop Bounding Box: { x, y, width, height } relative to workspace
  const [cropBox, setCropBox] = useState<{ x: number; y: number; width: number; height: number }>({
    x: 100,
    y: 50,
    width: 600,
    height: 337.5,
  })

  // Overlays
  const [showRuleOfThirds, setShowRuleOfThirds] = useState<boolean>(true)
  const [showSafeZone, setShowSafeZone] = useState<boolean>(true)
  const [showLivePreview, setShowLivePreview] = useState<boolean>(false)

  // URL paste input & Drag-Drop state
  const [showUrlBar, setShowUrlBar] = useState<boolean>(false)
  const [urlInput, setUrlInput] = useState<string>('')
  const [isDraggingFileOver, setIsDraggingFileOver] = useState<boolean>(false)

  // Interaction cursor state
  const [isInteracting, setIsInteracting] = useState<boolean>(false)

  // Export & Toast state
  const [exporting, setExporting] = useState<boolean>(false)
  const [deletingCustom, setDeletingCustom] = useState<boolean>(false)
  const [toast, setToast] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)
  const [exportedResult, setExportedResult] = useState<{
    dataUrl: string
    sizeKb: number
    width: number
    height: number
  } | null>(null)

  const fileInputRef = useRef<HTMLInputElement>(null)

  // Mutable refs for 60fps pointer interactions without stale closures
  const dragSessionRef = useRef<
    | {
        mode: 'pan'
        startClientX: number
        startClientY: number
        startOffsetX: number
        startOffsetY: number
      }
    | {
        mode: 'resize'
        handle: 'nw' | 'ne' | 'se' | 'sw'
        startClientX: number
        startClientY: number
        startBox: { x: number; y: number; width: number; height: number }
      }
    | null
  >(null)

  const offsetRef = useRef({ x: offsetX, y: offsetY })
  offsetRef.current = { x: offsetX, y: offsetY }

  const cropBoxRef = useRef(cropBox)
  cropBoxRef.current = cropBox

  const workspaceSizeRef = useRef(workspaceSize)
  workspaceSizeRef.current = workspaceSize

  const activePreset =
    ASPECT_RATIO_PRESETS.find((p) => p.id === aspectRatio) || ASPECT_RATIO_PRESETS[0]
  const activeRatioRef = useRef(activePreset.ratio)
  activeRatioRef.current = activePreset.ratio

  // Auto-dismiss toast
  useEffect(() => {
    if (!toast) return
    const t = setTimeout(() => setToast(null), 4000)
    return () => clearTimeout(t)
  }, [toast])

  // Calculate centered crop box inside workspace
  const initCropBox = useCallback((wsWidth: number, wsHeight: number, ratio: number) => {
    if (wsWidth <= 0 || wsHeight <= 0) return
    const padding = 36
    const availWidth = Math.max(180, wsWidth - padding * 2)
    const availHeight = Math.max(140, wsHeight - padding * 2)

    let w = availWidth
    let h = w / ratio

    if (h > availHeight) {
      h = availHeight
      w = h * ratio
    }

    const x = Math.round((wsWidth - w) / 2)
    const y = Math.round((wsHeight - h) / 2)

    setCropBox({
      x,
      y,
      width: Math.round(w),
      height: Math.round(h),
    })
  }, [])

  // Observe workspace container size via ResizeObserver + window resize
  useEffect(() => {
    const el = containerRef.current
    if (!el) return

    const updateSize = () => {
      const rect = el.getBoundingClientRect()
      const w = Math.floor(rect.width)
      if (w <= 0) return
      const h = Math.max(380, Math.min(520, Math.floor(window.innerHeight * 0.52)))
      setWorkspaceSize((prev) => {
        if (prev.width === w && prev.height === h) return prev
        return { width: w, height: h }
      })
      initCropBox(w, h, activeRatioRef.current)
    }

    updateSize()

    let ro: ResizeObserver | null = null
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(() => updateSize())
      ro.observe(el)
    }
    window.addEventListener('resize', updateSize)

    return () => {
      if (ro) ro.disconnect()
      window.removeEventListener('resize', updateSize)
    }
  }, [initCropBox])

  // Switch Aspect Ratio Preset
  const handleSelectPreset = (presetId: AspectRatioType) => {
    setAspectRatio(presetId)
    const targetPreset =
      ASPECT_RATIO_PRESETS.find((p) => p.id === presetId) || ASPECT_RATIO_PRESETS[0]
    initCropBox(workspaceSize.width, workspaceSize.height, targetPreset.ratio)
  }

  // Load Image via Admin Image Proxy for external URLs to avoid CORS-tainted canvas
  useEffect(() => {
    let cancelled = false

    const cleanupObjectUrl = () => {
      if (activeObjectUrlRef.current) {
        URL.revokeObjectURL(activeObjectUrlRef.current)
        activeObjectUrlRef.current = null
      }
    }

    const loadImageIntoCanvas = (src: string, useCrossOrigin: boolean, tainted: boolean) => {
      const img = new Image()
      if (useCrossOrigin) {
        img.crossOrigin = 'anonymous'
      }
      img.onload = () => {
        if (cancelled) return
        imageElementRef.current = img
        setImageNaturalSize({
          width: img.naturalWidth || 1920,
          height: img.naturalHeight || 1080,
        })
        setSafeDisplaySrc(src)
        setIsCanvasTainted(tainted)
        setImageLoadError(null)
        setImageLoaded(true)
        setImageLoading(false)
        setScale(1)
        setOffsetX(0)
        setOffsetY(0)
      }
      img.onerror = () => {
        if (cancelled) return
        if (useCrossOrigin && src !== currentImageSrc) {
          // Fallback to direct source
          loadImageIntoCanvas(currentImageSrc, true, false)
        } else if (useCrossOrigin) {
          // Last-resort preview without CORS (tainted fallback)
          loadImageIntoCanvas(currentImageSrc, false, true)
        } else {
          setImageLoading(false)
          setImageLoaded(false)
          setImageLoadError('Không thể tải ảnh này. Hãy thử tải file lên hoặc dán URL khác.')
        }
      }
      img.src = src
    }

    const resolveAndLoad = async () => {
      cleanupObjectUrl()
      setImageLoading(true)
      setImageLoaded(false)
      setImageLoadError(null)
      setIsCanvasTainted(false)

      const raw = (currentImageSrc || '').trim()
      if (!raw) {
        setImageLoading(false)
        setImageLoadError('Chưa có đường dẫn ảnh.')
        return
      }

      if (isLocalOrInlineImageUrl(raw)) {
        loadImageIntoCanvas(raw, true, false)
        return
      }

      // External URL: fetch through admin proxy first to guarantee CORS-safe Blob URL
      const proxyEndpoint = `/api/admin-suite/media/image-proxy/?url=${encodeURIComponent(raw)}`
      try {
        const res = await fetch(proxyEndpoint, {
          headers: buildAdminAuthHeaders(),
          credentials: 'include',
        })
        if (res.ok) {
          const blob = await res.blob()
          if (cancelled) return
          if (blob.size > 0 && blob.type.startsWith('image/')) {
            const objUrl = URL.createObjectURL(blob)
            activeObjectUrlRef.current = objUrl
            loadImageIntoCanvas(objUrl, true, false)
            return
          }
        }
      } catch {
        // Proxy unavailable -> fall through to direct CORS load
      }

      if (!cancelled) {
        loadImageIntoCanvas(raw, true, false)
      }
    }

    resolveAndLoad()

    return () => {
      cancelled = true
      cleanupObjectUrl()
    }
  }, [currentImageSrc])

  // Native non-passive Wheel Zoom listener (prevents page scroll & syncs with slider)
  useEffect(() => {
    const el = containerRef.current
    if (!el) return

    const handleNativeWheel = (e: globalThis.WheelEvent) => {
      e.preventDefault()
      e.stopPropagation()
      const delta = e.deltaY < 0 ? 0.08 : -0.08
      setScale((prev) => {
        const next = Math.max(0.5, Math.min(3.0, prev + delta))
        return Math.round(next * 100) / 100
      })
    }

    el.addEventListener('wheel', handleNativeWheel, { passive: false })
    return () => {
      el.removeEventListener('wheel', handleNativeWheel)
    }
  }, [])

  // Unified Global Pointer Move / Up handlers (window-level so fast drags never drop)
  const handleWindowPointerMove = useCallback((e: PointerEvent) => {
    const session = dragSessionRef.current
    if (!session) return

    if (session.mode === 'pan') {
      const dx = e.clientX - session.startClientX
      const dy = e.clientY - session.startClientY
      setOffsetX(Math.round(session.startOffsetX + dx))
      setOffsetY(Math.round(session.startOffsetY + dy))
      return
    }

    if (session.mode === 'resize') {
      const dx = e.clientX - session.startClientX
      const dy = e.clientY - session.startClientY
      const initialBox = session.startBox
      const ratio = activeRatioRef.current
      const ws = workspaceSizeRef.current
      const minWidth = 140
      const edgePad = 10

      // Use dominant axis delta for smooth corner feel regardless of aspect ratio
      const signedDeltaX =
        Math.abs(dx) >= Math.abs(dy * ratio)
          ? dx
          : (session.handle === 'ne' || session.handle === 'sw' ? -dy : dy) * ratio

      let newWidth = initialBox.width
      let newHeight = initialBox.height
      let newX = initialBox.x
      let newY = initialBox.y

      switch (session.handle) {
        case 'se': {
          newWidth = Math.max(minWidth, initialBox.width + signedDeltaX)
          newHeight = newWidth / ratio
          if (newX + newWidth > ws.width - edgePad) {
            newWidth = Math.max(minWidth, ws.width - edgePad - newX)
            newHeight = newWidth / ratio
          }
          if (newY + newHeight > ws.height - edgePad) {
            newHeight = Math.max(minWidth / ratio, ws.height - edgePad - newY)
            newWidth = newHeight * ratio
          }
          break
        }
        case 'sw': {
          newWidth = Math.max(minWidth, initialBox.width - signedDeltaX)
          newHeight = newWidth / ratio
          newX = initialBox.x + (initialBox.width - newWidth)
          if (newX < edgePad) {
            newX = edgePad
            newWidth = Math.max(minWidth, initialBox.x + initialBox.width - edgePad)
            newHeight = newWidth / ratio
          }
          if (newY + newHeight > ws.height - edgePad) {
            newHeight = Math.max(minWidth / ratio, ws.height - edgePad - newY)
            newWidth = newHeight * ratio
            newX = initialBox.x + (initialBox.width - newWidth)
          }
          break
        }
        case 'ne': {
          newWidth = Math.max(minWidth, initialBox.width + signedDeltaX)
          newHeight = newWidth / ratio
          newY = initialBox.y + (initialBox.height - newHeight)
          if (newX + newWidth > ws.width - edgePad) {
            newWidth = Math.max(minWidth, ws.width - edgePad - newX)
            newHeight = newWidth / ratio
            newY = initialBox.y + (initialBox.height - newHeight)
          }
          if (newY < edgePad) {
            newY = edgePad
            newHeight = Math.max(minWidth / ratio, initialBox.y + initialBox.height - edgePad)
            newWidth = newHeight * ratio
          }
          break
        }
        case 'nw': {
          newWidth = Math.max(minWidth, initialBox.width - signedDeltaX)
          newHeight = newWidth / ratio
          newX = initialBox.x + (initialBox.width - newWidth)
          newY = initialBox.y + (initialBox.height - newHeight)
          if (newX < edgePad) {
            newX = edgePad
            newWidth = Math.max(minWidth, initialBox.x + initialBox.width - edgePad)
            newHeight = newWidth / ratio
            newY = initialBox.y + (initialBox.height - newHeight)
          }
          if (newY < edgePad) {
            newY = edgePad
            newHeight = Math.max(minWidth / ratio, initialBox.y + initialBox.height - edgePad)
            newWidth = newHeight * ratio
            newX = initialBox.x + (initialBox.width - newWidth)
          }
          break
        }
      }

      setCropBox({
        x: Math.round(newX),
        y: Math.round(newY),
        width: Math.round(newWidth),
        height: Math.round(newHeight),
      })
    }
  }, [])

  const stopDragSession = useCallback(() => {
    if (!dragSessionRef.current) return
    dragSessionRef.current = null
    setIsInteracting(false)
    window.removeEventListener('pointermove', handleWindowPointerMove)
    window.removeEventListener('pointerup', stopDragSession)
    window.removeEventListener('pointercancel', stopDragSession)
  }, [handleWindowPointerMove])

  useEffect(() => {
    return () => {
      window.removeEventListener('pointermove', handleWindowPointerMove)
      window.removeEventListener('pointerup', stopDragSession)
      window.removeEventListener('pointercancel', stopDragSession)
    }
  }, [handleWindowPointerMove, stopDragSession])

  const beginDragSession = (
    session: NonNullable<typeof dragSessionRef.current>
  ) => {
    dragSessionRef.current = session
    setIsInteracting(true)
    window.addEventListener('pointermove', handleWindowPointerMove)
    window.addEventListener('pointerup', stopDragSession)
    window.addEventListener('pointercancel', stopDragSession)
  }

  // Workspace Pan Start
  const handleWorkspacePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 && e.pointerType === 'mouse') return
    if ((e.target as HTMLElement).closest('.resize-handle')) return
    e.preventDefault()
    beginDragSession({
      mode: 'pan',
      startClientX: e.clientX,
      startClientY: e.clientY,
      startOffsetX: offsetRef.current.x,
      startOffsetY: offsetRef.current.y,
    })
  }

  // 4-Corner Resize Handle Start
  const handleResizePointerDown = (
    e: React.PointerEvent<HTMLDivElement>,
    handle: 'nw' | 'ne' | 'se' | 'sw'
  ) => {
    e.stopPropagation()
    e.preventDefault()
    beginDragSession({
      mode: 'resize',
      handle,
      startClientX: e.clientX,
      startClientY: e.clientY,
      startBox: { ...cropBoxRef.current },
    })
  }

  // File Selection & Drag-and-Drop Upload Handler
  const loadLocalImageFile = (file: File) => {
    if (!file.type.startsWith('image/')) {
      setToast({ type: 'err', text: 'Vui lòng chọn tệp hình ảnh hợp lệ (JPG, PNG, WebP).' })
      return
    }
    if (file.size > 15 * 1024 * 1024) {
      setToast({ type: 'err', text: 'Dung lượng ảnh vượt quá 15MB.' })
      return
    }
    const reader = new FileReader()
    reader.onload = (loadEvent) => {
      const result = loadEvent.target?.result
      if (typeof result === 'string') {
        setCurrentImageSrc(result)
        setExportedResult(null)
        setToast({ type: 'ok', text: `Đã nạp ảnh "${file.name}" vào khung canvas.` })
      }
    }
    reader.readAsDataURL(file)
  }

  const handleFileUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    loadLocalImageFile(file)
  }

  const handleApplyPastedUrl = () => {
    const trimmed = urlInput.trim()
    if (!trimmed) return
    if (!/^https?:\/\/.+/i.test(trimmed) && !trimmed.startsWith('/')) {
      setToast({ type: 'err', text: 'URL ảnh phải bắt đầu bằng http://, https:// hoặc /' })
      return
    }
    setCurrentImageSrc(trimmed)
    setExportedResult(null)
    setShowUrlBar(false)
    setUrlInput('')
  }

  // Delete Custom Image (reset to movie original)
  const handleDeleteCustomImage = async () => {
    if (!targetBannerId) return
    setDeletingCustom(true)
    setToast(null)
    try {
      try {
        await api.delete(`/api/admin-suite/hero-banners/${targetBannerId}/custom-image/`)
      } catch (err: any) {
        if (err?.status === 404 || err?.status === 405) {
          await api.delete(`/api/appearance/hero-banners/${targetBannerId}/custom-image/`)
        } else {
          throw err
        }
      }
      setToast({ type: 'ok', text: 'Đã xóa ảnh tùy chỉnh và khôi phục ảnh gốc!' })
      if (onCustomImageDeleted) onCustomImageDeleted()
    } catch (err: any) {
      setToast({ type: 'err', text: err?.detail || 'Không thể xóa ảnh tùy chỉnh!' })
    } finally {
      setDeletingCustom(false)
    }
  }

  // Compute displayed image metrics (shared identically between DOM render and WebP Canvas export)
  const natW = imageNaturalSize.width || 1920
  const natH = imageNaturalSize.height || 1080
  const baseFitScale =
    workspaceSize.width > 0 && workspaceSize.height > 0
      ? Math.min((workspaceSize.width * 0.92) / natW, (workspaceSize.height * 0.92) / natH)
      : 1
  const baseFitW = Math.max(1, natW * baseFitScale)
  const baseFitH = Math.max(1, natH * baseFitScale)
  const displayedW = baseFitW * scale
  const displayedH = baseFitH * scale
  const displayedX = (workspaceSize.width - displayedW) / 2 + offsetX
  const displayedY = (workspaceSize.height - displayedH) / 2 + offsetY

  // High-Resolution HTML5 Canvas WebP Export (toBlob + optional direct Hero upload)
  const handleExportWebP = async () => {
    if (!imageElementRef.current || !imageLoaded) return

    if (isCanvasTainted) {
      setToast({
        type: 'err',
        text: 'Ảnh đang bị chặn CORS từ nguồn ngoài và chưa qua được proxy. Hãy thử tải ảnh từ máy tính hoặc kiểm tra endpoint image-proxy.',
      })
      return
    }

    setExporting(true)
    setToast(null)
    try {
      const img = imageElementRef.current
      const imgNatW = img.naturalWidth || natW
      const imgNatH = img.naturalHeight || natH

      const targetW = activePreset.exportWidth
      const targetH = activePreset.exportHeight

      const offscreenCanvas = document.createElement('canvas')
      offscreenCanvas.width = targetW
      offscreenCanvas.height = targetH
      const ctx = offscreenCanvas.getContext('2d')

      if (!ctx) {
        throw new Error('Trình duyệt không hỗ trợ Canvas 2D.')
      }

      ctx.imageSmoothingEnabled = true
      ctx.imageSmoothingQuality = 'high'

      // Fill cinema dark matte background
      ctx.fillStyle = '#06070B'
      ctx.fillRect(0, 0, targetW, targetH)

      // Exact affine mapping from workspace cropBox -> destination canvas (targetW x targetH)
      const destScaleX = targetW / Math.max(1, cropBox.width)
      const destScaleY = targetH / Math.max(1, cropBox.height)

      const dx = (displayedX - cropBox.x) * destScaleX
      const dy = (displayedY - cropBox.y) * destScaleY
      const dw = displayedW * destScaleX
      const dh = displayedH * destScaleY

      ctx.drawImage(img, 0, 0, imgNatW, imgNatH, dx, dy, dw, dh)

      const blob = await new Promise<Blob>((resolve, reject) => {
        try {
          offscreenCanvas.toBlob(
            (b) => {
              if (b) resolve(b)
              else reject(new Error('Không thể tạo file WebP từ Canvas.'))
            },
            'image/webp',
            0.92
          )
        } catch (err) {
          reject(err)
        }
      })

      const webpDataUrl = await blobToDataUrl(blob)
      const sizeKb = Math.max(1, Math.round(blob.size / 1024))

      let finalUrl = webpDataUrl
      const canUploadDirect = Boolean(targetBannerId && !targetBannerId.startsWith('auto-'))

      if (canUploadDirect) {
        const formData = new FormData()
        const webpFile = new File([blob], `hero-${targetBannerId}-${Date.now()}.webp`, {
          type: 'image/webp',
        })
        formData.append('image', webpFile)
        formData.append('image_focal_x', '50')
        formData.append('image_focal_y', '50')
        formData.append('image_scale', '1')

        try {
          const res: any = await api.post(
            `/api/admin-suite/hero-banners/${targetBannerId}/upload-image/`,
            formData
          )
          finalUrl =
            res?.data?.custom_image_url ||
            res?.data?.custom_backdrop ||
            res?.data?.banner?.custom_image_url ||
            res?.data?.banner?.custom_backdrop ||
            res?.data?.image_url ||
            webpDataUrl
        } catch (uploadErr: any) {
          throw uploadErr
        }
      }

      const meta: ImageEditorMeta = {
        scale,
        offsetX,
        offsetY,
        aspectRatio,
        cropBox: { ...cropBox },
        canvasWidth: workspaceSize.width,
        canvasHeight: workspaceSize.height,
        sourceResolution: { width: imgNatW, height: imgNatH },
        exportResolution: { width: targetW, height: targetH },
        uploadedUrl: finalUrl,
      }

      setExportedResult({
        dataUrl: webpDataUrl,
        sizeKb,
        width: targetW,
        height: targetH,
      })

      setToast({
        type: 'ok',
        text: canUploadDirect
          ? `Đã cắt & lưu ảnh chuẩn WebP (${targetW}×${targetH}px • ${sizeKb} KB) lên Hero Banner!`
          : `Đã xuất ảnh WebP (${targetW}×${targetH}px • ${sizeKb} KB) thành công!`,
      })

      if (onExport) {
        await onExport(finalUrl, meta, blob)
      }
    } catch (err: any) {
      console.error('Export WebP error:', err)
      setToast({
        type: 'err',
        text: err?.detail || err?.message || 'Xuất ảnh WebP thất bại (kiểm tra CORS hoặc kết nối).',
      })
    } finally {
      setExporting(false)
    }
  }

  // Direct Download Button
  const handleDownload = () => {
    if (!exportedResult) return
    const link = document.createElement('a')
    link.download = `meophim-${aspectRatio.replace(':', 'x')}-${Date.now()}.webp`
    link.href = exportedResult.dataUrl
    link.click()
  }

  return (
    <div
      className={`w-full bg-[#0D0E15] ${
        embedded ? '' : 'border border-amber-500/30 rounded-3xl shadow-2xl'
      } overflow-hidden flex flex-col text-gray-200 select-none`}
    >
      {/* 1. TOP TOOLBAR (Hidden header brand when embedded in HeroMediaStudioModal, keeping Aspect Presets) */}
      <div className="px-5 py-3.5 bg-[#090A10] border-b border-gray-800 flex flex-wrap items-center justify-between gap-3">
        {!embedded ? (
          <div className="flex items-center space-x-3">
            <div className="w-10 h-10 rounded-2xl bg-amber-500/10 border border-amber-500/30 flex items-center justify-center text-amber-400 shadow-[0_0_15px_rgba(245,158,11,0.2)]">
              <FaCrop className="text-lg" />
            </div>
            <div>
              <h3 className="font-bold text-sm sm:text-base text-gray-100 flex items-center space-x-2">
                <span>{title}</span>
                <span className="text-[10px] px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-300 font-mono border border-amber-500/40">
                  PRO CANVAS
                </span>
              </h3>
              <p className="text-xs text-gray-400">
                Cắt ảnh theo chuẩn MeoPhim, khóa tỉ lệ, zoom kéo thả &amp; xuất chuẩn WebP 4K
              </p>
            </div>
          </div>
        ) : (
          <div className="flex items-center space-x-2 text-xs text-gray-400">
            <FaCrop className="text-amber-400" />
            <span className="font-semibold text-gray-200">Khung Tỉ Lệ Chuẩn:</span>
          </div>
        )}

        {/* Aspect Ratio Presets */}
        <div className="flex items-center bg-[#131520] p-1 rounded-2xl border border-gray-800">
          {ASPECT_RATIO_PRESETS.map((p) => {
            const isSelected = aspectRatio === p.id
            return (
              <button
                key={p.id}
                type="button"
                onClick={() => handleSelectPreset(p.id)}
                className={`px-3 py-1.5 rounded-xl text-xs font-bold transition-all flex items-center space-x-1.5 cursor-pointer ${
                  isSelected
                    ? 'bg-amber-500 text-black shadow-[0_0_12px_rgba(245,158,11,0.4)]'
                    : 'text-gray-400 hover:text-white hover:bg-white/5'
                }`}
              >
                <span>{p.label}</span>
                <span
                  className={`text-[10px] opacity-75 hidden sm:inline ${
                    isSelected ? 'text-black' : 'text-gray-500'
                  }`}
                >
                  ({p.sublabel})
                </span>
              </button>
            )
          })}
        </div>
      </div>

      {/* 2. SECONDARY CONTROLS BAR: Overlays, Zoom, Upload, URL & Presets */}
      <div className="px-5 py-2.5 bg-[#0C0D14] border-b border-gray-800/80 flex flex-wrap items-center justify-between gap-2.5 text-xs">
        {/* Toggle Overlays */}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setShowRuleOfThirds((prev) => !prev)}
            className={`px-2.5 py-1.5 rounded-xl border font-medium flex items-center space-x-1.5 transition cursor-pointer ${
              showRuleOfThirds
                ? 'bg-cyan-500/15 border-cyan-500/50 text-cyan-300 shadow-[0_0_10px_rgba(6,182,212,0.2)]'
                : 'bg-gray-900/60 border-gray-800 text-gray-400 hover:text-white'
            }`}
            title="Bật/Tắt Lưới bố cục 1/3 (Rule of Thirds)"
          >
            <FaTh className="text-xs" />
            <span>Lưới 1/3</span>
          </button>

          <button
            type="button"
            onClick={() => setShowSafeZone((prev) => !prev)}
            className={`px-2.5 py-1.5 rounded-xl border font-medium flex items-center space-x-1.5 transition cursor-pointer ${
              showSafeZone
                ? 'bg-amber-500/15 border-amber-500/50 text-amber-300 shadow-[0_0_10px_rgba(245,158,11,0.2)]'
                : 'bg-gray-900/60 border-gray-800 text-gray-400 hover:text-white'
            }`}
            title="Bật/Tắt Vùng An Toàn Tiêu Đề 10% (Title Safe Zone)"
          >
            <FaShieldAlt className="text-xs" />
            <span>Vùng An Toàn (10%)</span>
          </button>

          <button
            type="button"
            onClick={() => setShowLivePreview((prev) => !prev)}
            className={`px-2.5 py-1.5 rounded-xl border font-medium flex items-center space-x-1.5 transition cursor-pointer ${
              showLivePreview
                ? 'bg-purple-500/15 border-purple-500/50 text-purple-300 shadow-[0_0_10px_rgba(168,85,247,0.2)]'
                : 'bg-gray-900/60 border-gray-800 text-gray-400 hover:text-white'
            }`}
            title="Xem trước giao diện thực tế của ảnh sau khi cắt"
          >
            <FaEye className="text-xs" />
            <span>Live Preview UI</span>
          </button>
        </div>

        {/* Zoom Controls */}
        <div className="flex items-center space-x-2 bg-[#12141F] px-3 py-1.5 rounded-xl border border-gray-800">
          <button
            type="button"
            onClick={() =>
              setScale((prev) => Math.max(0.5, Math.round((prev - 0.1) * 100) / 100))
            }
            className="text-gray-400 hover:text-white p-1 cursor-pointer"
            title="Thu nhỏ (-)"
          >
            <FaSearchMinus className="text-xs" />
          </button>

          <input
            type="range"
            min="0.5"
            max="3.0"
            step="0.05"
            value={scale}
            onChange={(e) => setScale(parseFloat(e.target.value))}
            aria-label="Zoom slider"
            className="w-24 sm:w-32 accent-amber-500 h-1.5 bg-gray-700 rounded-lg cursor-pointer"
          />

          <button
            type="button"
            onClick={() =>
              setScale((prev) => Math.min(3.0, Math.round((prev + 0.1) * 100) / 100))
            }
            className="text-gray-400 hover:text-white p-1 cursor-pointer"
            title="Phóng to (+)"
          >
            <FaSearchPlus className="text-xs" />
          </button>

          <span className="font-mono text-amber-400 font-bold min-w-[42px] text-right">
            {Math.round(scale * 100)}%
          </span>

          <button
            type="button"
            onClick={() => {
              setScale(1)
              setOffsetX(0)
              setOffsetY(0)
              initCropBox(workspaceSize.width, workspaceSize.height, activePreset.ratio)
            }}
            className="text-gray-400 hover:text-amber-300 ml-1 p-1 cursor-pointer"
            title="Reset Zoom, Pan & Khung Crop (100%)"
          >
            <FaUndo className="text-[10px]" />
          </button>
        </div>

        {/* Upload, URL Paste & Sample Presets */}
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={fileInputRef}
            type="file"
            accept="image/*"
            className="hidden"
            onChange={handleFileUpload}
          />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="px-2.5 py-1.5 rounded-xl bg-gray-800 hover:bg-gray-700 text-gray-200 border border-gray-700 font-medium flex items-center space-x-1.5 transition cursor-pointer"
          >
            <FaUpload className="text-xs text-amber-400" />
            <span>Tải Ảnh Lên</span>
          </button>

          <button
            type="button"
            onClick={() => setShowUrlBar((prev) => !prev)}
            className={`px-2.5 py-1.5 rounded-xl border font-medium flex items-center space-x-1.5 transition cursor-pointer ${
              showUrlBar
                ? 'bg-amber-500/15 border-amber-500/40 text-amber-300'
                : 'bg-gray-800 hover:bg-gray-700 text-gray-200 border-gray-700'
            }`}
            title="Dán link ảnh trực tiếp"
          >
            <FaLink className="text-xs text-cyan-400" />
            <span className="hidden sm:inline">Dán URL</span>
          </button>

          {/* Quick Samples Pills */}
          <div className="flex items-center space-x-1 bg-black/40 p-1 rounded-xl border border-gray-800">
            {resolvedSamples.map((sample, idx) => (
              <button
                key={idx}
                type="button"
                onClick={() => {
                  setCurrentImageSrc(sample.url)
                  setExportedResult(null)
                }}
                title={sample.name}
                className={`px-2 py-1 text-[10px] rounded-lg transition cursor-pointer ${
                  currentImageSrc === sample.url
                    ? 'bg-amber-500/20 text-amber-300 font-bold border border-amber-500/40'
                    : 'text-gray-400 hover:text-amber-300 hover:bg-white/5'
                }`}
              >
                Mẫu {idx + 1}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Optional URL Paste Bar */}
      {showUrlBar && (
        <div className="px-5 py-2.5 bg-[#090A10] border-b border-gray-800 flex items-center gap-2 text-xs">
          <input
            type="url"
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') handleApplyPastedUrl()
            }}
            placeholder="Dán đường dẫn ảnh 4K (https://...) rồi nhấn Áp dụng"
            className="flex-1 px-3 py-1.5 rounded-xl bg-black/50 border border-gray-700 text-white focus:outline-none focus:border-amber-400"
          />
          <button
            type="button"
            onClick={handleApplyPastedUrl}
            className="px-3.5 py-1.5 rounded-xl bg-amber-500 hover:bg-amber-400 text-black font-bold transition cursor-pointer"
          >
            Áp dụng
          </button>
        </div>
      )}

      {/* Toast Notification Banner */}
      {toast && (
        <div
          className={`mx-5 mt-3 p-3 rounded-2xl text-xs font-semibold flex items-center space-x-2 ${
            toast.type === 'ok'
              ? 'bg-emerald-500/15 border border-emerald-500/40 text-emerald-300'
              : 'bg-rose-500/15 border border-rose-500/40 text-rose-300'
          }`}
        >
          {toast.type === 'ok' ? (
            <FaCheckCircle className="shrink-0" />
          ) : (
            <FaExclamationTriangle className="shrink-0" />
          )}
          <span>{toast.text}</span>
        </div>
      )}

      {/* 3. MAIN WORKSPACE / CANVAS VIEW */}
      <div
        ref={containerRef}
        onPointerDown={handleWorkspacePointerDown}
        onDragEnter={(e) => {
          e.preventDefault()
          e.stopPropagation()
          setIsDraggingFileOver(true)
        }}
        onDragOver={(e) => {
          e.preventDefault()
          e.stopPropagation()
          if (!isDraggingFileOver) setIsDraggingFileOver(true)
        }}
        onDragLeave={(e) => {
          e.preventDefault()
          e.stopPropagation()
          if (e.currentTarget.contains(e.relatedTarget as Node)) return
          setIsDraggingFileOver(false)
        }}
        onDrop={(e) => {
          e.preventDefault()
          e.stopPropagation()
          setIsDraggingFileOver(false)
          const file = e.dataTransfer.files?.[0]
          if (file) {
            loadLocalImageFile(file)
          }
        }}
        className={`relative w-full bg-[#07080D] overflow-hidden select-none touch-none border-b border-gray-800 ${
          isInteracting ? 'cursor-grabbing' : 'cursor-grab'
        }`}
        style={{
          height: `${workspaceSize.height}px`,
          backgroundImage: `
            linear-gradient(45deg, #0e1017 25%, transparent 25%),
            linear-gradient(-45deg, #0e1017 25%, transparent 25%),
            linear-gradient(45deg, transparent 75%, #0e1017 75%),
            linear-gradient(-45deg, transparent 75%, #0e1017 75%)
          `,
          backgroundSize: '24px 24px',
          backgroundPosition: '0 0, 0 12px, 12px -12px, -12px 0px',
        }}
      >
        {/* Loading / Error State */}
        {imageLoading && (
          <div className="absolute inset-0 flex items-center justify-center z-30 pointer-events-none select-none">
            <div className="px-4 py-2.5 rounded-2xl bg-black/80 border border-amber-500/30 text-xs text-amber-300 flex items-center space-x-2.5 shadow-xl">
              <div className="w-4 h-4 border-2 border-amber-400 border-t-transparent rounded-full animate-spin" />
              <span>Đang tải ảnh an toàn qua Proxy...</span>
            </div>
          </div>
        )}

        {imageLoadError && !imageLoading && (
          <div className="absolute inset-0 flex items-center justify-center z-30 pointer-events-none select-none">
            <div className="px-4 py-3 rounded-2xl bg-rose-950/80 border border-rose-500/40 text-xs text-rose-200 flex items-center space-x-2 shadow-xl max-w-md text-center">
              <FaExclamationTriangle className="shrink-0 text-rose-400" />
              <span>{imageLoadError}</span>
            </div>
          </div>
        )}

        {/* Drag-and-Drop Overlay */}
        {isDraggingFileOver && (
          <div className="absolute inset-0 z-40 bg-amber-500/15 border-2 border-dashed border-amber-400 backdrop-blur-[2px] flex flex-col items-center justify-center pointer-events-none select-none">
            <FaCloudUploadAlt className="text-4xl text-amber-400 mb-2 animate-bounce" />
            <p className="text-sm font-extrabold text-amber-200">
              Thả file ảnh vào đây để nạp vào khung Canvas
            </p>
          </div>
        )}

        {/* Render Source Image */}
        {imageLoaded && safeDisplaySrc && (
          <img
            src={safeDisplaySrc}
            alt="Workspace Canvas"
            draggable={false}
            className="absolute max-w-none transition-none pointer-events-none select-none"
            style={{
              width: `${displayedW}px`,
              height: `${displayedH}px`,
              left: 0,
              top: 0,
              transform: `translate3d(${displayedX}px, ${displayedY}px, 0)`,
              willChange: 'transform',
              opacity: 0.92,
            }}
          />
        )}

        {/* DARK VIGNETTE / DIMMED MATTE OUTSIDE CROP BOX */}
        <div
          className="absolute bg-black/75 pointer-events-none select-none backdrop-blur-[1px]"
          style={{ top: 0, left: 0, width: '100%', height: `${Math.max(0, cropBox.y)}px` }}
        />
        <div
          className="absolute bg-black/75 pointer-events-none select-none backdrop-blur-[1px]"
          style={{
            top: `${cropBox.y + cropBox.height}px`,
            left: 0,
            width: '100%',
            height: `${Math.max(0, workspaceSize.height - (cropBox.y + cropBox.height))}px`,
          }}
        />
        <div
          className="absolute bg-black/75 pointer-events-none select-none backdrop-blur-[1px]"
          style={{
            top: `${cropBox.y}px`,
            left: 0,
            width: `${Math.max(0, cropBox.x)}px`,
            height: `${cropBox.height}px`,
          }}
        />
        <div
          className="absolute bg-black/75 pointer-events-none select-none backdrop-blur-[1px]"
          style={{
            top: `${cropBox.y}px`,
            left: `${cropBox.x + cropBox.width}px`,
            width: `${Math.max(0, workspaceSize.width - (cropBox.x + cropBox.width))}px`,
            height: `${cropBox.height}px`,
          }}
        />

        {/* 4. ACTIVE CROP BOUNDING BOX (Outer box is pointer-events-none; 4 corner handles are pointer-events-auto) */}
        <div
          className="absolute pointer-events-none select-none border-2 border-amber-400 shadow-[0_0_20px_rgba(245,158,11,0.35)] transition-none"
          style={{
            left: `${cropBox.x}px`,
            top: `${cropBox.y}px`,
            width: `${cropBox.width}px`,
            height: `${cropBox.height}px`,
          }}
        >
          {/* Dimension Tag */}
          <div className="pointer-events-none select-none absolute -top-7 left-0 px-2 py-0.5 rounded-md bg-amber-500 text-black font-black text-[10px] tracking-wider uppercase shadow-md flex items-center space-x-1">
            <span>{aspectRatio}</span>
            <span>•</span>
            <span>
              {activePreset.exportWidth}x{activePreset.exportHeight}
            </span>
          </div>

          {/* OVERLAY: RULE OF THIRDS (3x3 grid lines) */}
          {showRuleOfThirds && (
            <div className="absolute inset-0 pointer-events-none select-none">
              <div className="absolute top-0 bottom-0 left-1/3 w-[1px] bg-white/40 border-r border-black/30" />
              <div className="absolute top-0 bottom-0 left-2/3 w-[1px] bg-white/40 border-r border-black/30" />
              <div className="absolute left-0 right-0 top-1/3 h-[1px] bg-white/40 border-b border-black/30" />
              <div className="absolute left-0 right-0 top-2/3 h-[1px] bg-white/40 border-b border-black/30" />
              <div className="absolute left-1/3 top-1/3 -ml-1 -mt-1 w-2 h-2 rounded-full bg-cyan-400 shadow-[0_0_6px_#06b6d4]" />
              <div className="absolute left-2/3 top-1/3 -ml-1 -mt-1 w-2 h-2 rounded-full bg-cyan-400 shadow-[0_0_6px_#06b6d4]" />
              <div className="absolute left-1/3 top-2/3 -ml-1 -mt-1 w-2 h-2 rounded-full bg-cyan-400 shadow-[0_0_6px_#06b6d4]" />
              <div className="absolute left-2/3 top-2/3 -ml-1 -mt-1 w-2 h-2 rounded-full bg-cyan-400 shadow-[0_0_6px_#06b6d4]" />
            </div>
          )}

          {/* OVERLAY: SAFE TITLE ZONE (90% inner frame / 10% padding) */}
          {showSafeZone && (
            <div
              className="absolute pointer-events-none select-none border border-dashed border-amber-400/70"
              style={{
                top: '10%',
                bottom: '10%',
                left: '10%',
                right: '10%',
              }}
            >
              <div className="pointer-events-none select-none absolute bottom-1 right-2 px-1.5 py-0.5 rounded bg-black/70 text-[9px] text-amber-300 font-mono tracking-widest uppercase border border-amber-500/30">
                Safe Title Zone (90%)
              </div>
            </div>
          )}

          {/* 4 CORNER RESIZE HANDLES: nw, ne, se, sw */}
          <div
            className="resize-handle pointer-events-auto absolute -top-2.5 -left-2.5 w-5 h-5 bg-white border-2 border-amber-500 rounded-full shadow-lg cursor-nwse-resize hover:scale-125 transition-transform touch-none"
            onPointerDown={(e) => handleResizePointerDown(e, 'nw')}
            title="Kéo chỉnh góc Tây Bắc (NW)"
          />
          <div
            className="resize-handle pointer-events-auto absolute -top-2.5 -right-2.5 w-5 h-5 bg-white border-2 border-amber-500 rounded-full shadow-lg cursor-nesw-resize hover:scale-125 transition-transform touch-none"
            onPointerDown={(e) => handleResizePointerDown(e, 'ne')}
            title="Kéo chỉnh góc Đông Bắc (NE)"
          />
          <div
            className="resize-handle pointer-events-auto absolute -bottom-2.5 -left-2.5 w-5 h-5 bg-white border-2 border-amber-500 rounded-full shadow-lg cursor-nesw-resize hover:scale-125 transition-transform touch-none"
            onPointerDown={(e) => handleResizePointerDown(e, 'sw')}
            title="Kéo chỉnh góc Tây Nam (SW)"
          />
          <div
            className="resize-handle pointer-events-auto absolute -bottom-2.5 -right-2.5 w-5 h-5 bg-white border-2 border-amber-500 rounded-full shadow-lg cursor-nwse-resize hover:scale-125 transition-transform touch-none"
            onPointerDown={(e) => handleResizePointerDown(e, 'se')}
            title="Kéo chỉnh góc Đông Nam (SE)"
          />
        </div>

        {/* Pan Helper Badge */}
        <div className="absolute bottom-3 left-4 pointer-events-none select-none bg-black/65 backdrop-blur-md px-3 py-1.5 rounded-xl border border-white/10 text-[11px] text-gray-300 flex items-center space-x-2">
          <FaExpandArrowsAlt className="text-amber-400" />
          <span>
            Kéo ảnh để di chuyển • Cuộn chuột để phóng to/thu nhỏ • Kéo 4 góc để resize • Hoặc kéo thả file ảnh vào đây
          </span>
        </div>
      </div>

      {/* 5. LIVE PREVIEW DRAWER (When toggled) */}
      {showLivePreview && (
        <div className="p-5 bg-[#090A10] border-b border-gray-800 animate-fade-in select-none">
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center space-x-2 text-xs font-bold text-purple-400 uppercase tracking-wider">
              <FaEye />
              <span>Giao Diện Xem Trước Thực Tế (Live Preview Mockup)</span>
            </div>
            <span className="text-[11px] text-gray-400">
              Mô phỏng hiển thị trên Website MeoPhim ({aspectRatio})
            </span>
          </div>

          <div className="max-w-xl mx-auto rounded-2xl overflow-hidden border border-gray-700/80 shadow-2xl relative bg-black pointer-events-none select-none">
            {/* Mock Header overlay on Banner */}
            <div className="absolute top-0 inset-x-0 p-3 bg-gradient-to-b from-black/80 to-transparent flex items-center justify-between z-10 pointer-events-none select-none">
              <div className="flex items-center space-x-2">
                <div className="w-2.5 h-2.5 rounded-full bg-amber-500" />
                <span className="font-extrabold text-xs text-amber-400 tracking-wider">
                  MEOPHIM PREVIEW
                </span>
              </div>
              <div className="px-2 py-0.5 rounded-md bg-amber-500 text-black font-black text-[10px]">
                4K ULTRA HD
              </div>
            </div>

            {/* Cropped Window Simulation */}
            <div
              className="w-full relative overflow-hidden pointer-events-none select-none"
              style={{
                aspectRatio: `${activePreset.ratio}`,
              }}
            >
              {imageLoaded && safeDisplaySrc && (
                <div className="w-full h-full relative overflow-hidden pointer-events-none select-none">
                  <img
                    src={safeDisplaySrc}
                    alt="Preview Render"
                    draggable={false}
                    className="absolute max-w-none pointer-events-none select-none"
                    style={{
                      width: `${(displayedW / Math.max(1, cropBox.width)) * 100}%`,
                      height: `${(displayedH / Math.max(1, cropBox.height)) * 100}%`,
                      left: `${((displayedX - cropBox.x) / Math.max(1, cropBox.width)) * 100}%`,
                      top: `${((displayedY - cropBox.y) / Math.max(1, cropBox.height)) * 100}%`,
                    }}
                  />
                </div>
              )}

              {/* Mock Movie Title inside Safe Zone */}
              <div className="absolute bottom-4 left-6 z-10 space-y-1 pointer-events-none select-none">
                <span className="px-2 py-0.5 rounded bg-amber-500/90 text-black text-[10px] font-black uppercase">
                  Bom Tấn Thịnh Hành
                </span>
                <h4 className="font-black text-sm sm:text-lg text-white drop-shadow-[0_2px_8px_rgba(0,0,0,0.8)]">
                  {movieTitle}
                </h4>
                <p className="text-[11px] text-gray-300 drop-shadow max-w-md hidden sm:block">
                  Trải nghiệm hình ảnh sắc nét, màu sắc rực rỡ đúng chuẩn điện ảnh với tỉ lệ{' '}
                  {aspectRatio}.
                </p>
              </div>

              <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-black/30 pointer-events-none select-none" />
            </div>
          </div>
        </div>
      )}

      {/* 6. BOTTOM ACTION BAR: EXPORT & DOWNLOAD */}
      <div className="px-5 py-4 bg-[#0A0B12] flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5 text-xs text-gray-400">
          <div className="flex items-center space-x-1.5">
            <span
              className={`w-2 h-2 rounded-full ${
                isCanvasTainted ? 'bg-amber-400' : 'bg-emerald-400'
              }`}
            />
            <span>
              Nguồn: {imageNaturalSize.width} × {imageNaturalSize.height} px
            </span>
          </div>
          <span>•</span>
          <div className="flex items-center space-x-1.5 text-amber-300">
            <span>
              Đích: {activePreset.exportWidth} × {activePreset.exportHeight} px (WebP 92%)
            </span>
          </div>
          {exportedResult && (
            <>
              <span>•</span>
              <span className="text-emerald-400 font-bold">
                Dung lượng: ~{exportedResult.sizeKb} KB
              </span>
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {hasCustomBackdrop && targetBannerId && !targetBannerId.startsWith('auto-') && (
            <button
              type="button"
              disabled={deletingCustom || exporting}
              onClick={handleDeleteCustomImage}
              className="px-3.5 py-2 rounded-2xl bg-rose-500/10 hover:bg-rose-500/20 text-rose-300 border border-rose-500/30 text-xs font-bold transition flex items-center space-x-1.5 cursor-pointer disabled:opacity-50"
            >
              <FaTrash className="text-xs" />
              <span>{deletingCustom ? 'Đang xóa...' : 'Xóa ảnh tùy chỉnh'}</span>
            </button>
          )}

          {onCancel && !embedded && (
            <button
              type="button"
              onClick={onCancel}
              className="px-4 py-2 rounded-2xl bg-gray-800 hover:bg-gray-700 text-gray-300 text-xs font-bold transition flex items-center space-x-1.5 cursor-pointer"
            >
              <FaTimes />
              <span>Đóng</span>
            </button>
          )}

          {exportedResult && (
            <button
              type="button"
              onClick={handleDownload}
              className="px-4 py-2 rounded-2xl bg-cyan-600/30 hover:bg-cyan-600/50 text-cyan-300 border border-cyan-500/40 text-xs font-bold transition flex items-center space-x-1.5 shadow-[0_0_15px_rgba(6,182,212,0.2)] cursor-pointer"
            >
              <FaDownload />
              <span>Tải File .WebP</span>
            </button>
          )}

          <button
            type="button"
            disabled={exporting || !imageLoaded}
            onClick={handleExportWebP}
            className={`px-5 py-2.5 rounded-2xl text-xs font-extrabold uppercase tracking-wider transition flex items-center space-x-2 ${
              exporting || !imageLoaded
                ? 'bg-gray-800 text-gray-500 cursor-not-allowed'
                : 'bg-gradient-to-r from-amber-500 via-amber-400 to-yellow-500 hover:from-amber-400 hover:to-yellow-400 text-black shadow-[0_0_20px_rgba(245,158,11,0.4)] cursor-pointer'
            }`}
          >
            {exporting ? (
              <>
                <div className="w-3.5 h-3.5 border-2 border-black border-t-transparent rounded-full animate-spin" />
                <span>Đang Render Canvas...</span>
              </>
            ) : (
              <>
                <FaCheck />
                <span>Xuất &amp; Cắt Ảnh Chuẩn WebP</span>
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  )
}
