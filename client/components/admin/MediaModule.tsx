import React, { useState, useEffect, useRef } from 'react'
import api, { extractApiError } from 'utils/api'
import { formatDateTimeVN } from 'utils'
import {
  FaVideo,
  FaShieldAlt,
  FaRobot,
  FaHistory,
  FaUpload,
  FaPlay,
  FaSyncAlt,
  FaLock,
  FaCheckCircle,
  FaExclamationTriangle,
  FaClock,
  FaTimes,
  FaSave,
  FaWrench,
  FaCheckDouble,
} from 'react-icons/fa'
import ServerCrawlControlPanel from './ServerCrawlControlPanel'

export type MediaSubTab = 'transcode' | 'security' | 'crawler' | 'sync' | 'logs'

const sanitizeKkphimSources = (rawSources: unknown): string[] => {
  if (!Array.isArray(rawSources)) return ['kkphim']
  const filtered = rawSources
    .map((s) => String(s || '').trim().toLowerCase())
    .filter((s) => Boolean(s) && s.length <= 64)
  return filtered.length > 0 ? filtered : ['kkphim']
}

interface MediaModuleProps {
  movies?: any[]
  externalTab?: MediaSubTab
}

export const MediaModule: React.FC<MediaModuleProps> = ({ movies = [], externalTab }) => {
  const [activeTab, setActiveTab] = useState<MediaSubTab>(externalTab || 'transcode')

  useEffect(() => {
    if (externalTab) {
      setActiveTab(externalTab)
    }
  }, [externalTab])

  // --- 1. Transcode State ---
  const [uploads, setUploads] = useState<any[]>([])
  const [jobs, setJobs] = useState<any[]>([])
  const [mediaStatus, setMediaStatus] = useState<any>(null)
  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [uploading, setUploading] = useState(false)
  const [uploadProgress, setUploadProgress] = useState(0)

  // Transcode form
  const [targetMovieId, setTargetMovieId] = useState<string>(movies[0]?._id || '')
  const [extraMovies, setExtraMovies] = useState<any[]>([])
  const [movieSearchQuery, setMovieSearchQuery] = useState('')
  const [movieSearchResults, setMovieSearchResults] = useState<any[]>([])
  const [searchingMovies, setSearchingMovies] = useState(false)
  const [targetSeason, setTargetSeason] = useState(1)
  const [targetNumber, setTargetNumber] = useState(1)
  const [selectedFilename, setSelectedFilename] = useState('')
  const [selectedLadder, setSelectedLadder] = useState<string[]>(['360p', '720p', '1080p'])
  const [enableAes, setEnableAes] = useState(true)
  const [creatingJob, setCreatingJob] = useState(false)

  // Tự động đồng bộ phim đầu tiên khi danh sách phim được nạp
  useEffect(() => {
    if (!targetMovieId && movies.length > 0) {
      setTargetMovieId(movies[0]._id)
    }
  }, [movies, targetMovieId])

  // Danh sách gộp không trùng ID
  const combinedMovieList = React.useMemo(() => {
    const map = new Map<string, any>()
    movies.forEach((m) => map.set(m._id, m))
    extraMovies.forEach((m) => map.set(m._id, m))
    return Array.from(map.values())
  }, [movies, extraMovies])

  // Debounce search phim qua API
  useEffect(() => {
    if (!movieSearchQuery.trim()) {
      setMovieSearchResults([])
      return
    }
    setSearchingMovies(true)
    const t = setTimeout(async () => {
      try {
        const res = await api.get(`/api/admin-suite/movies/?q=${encodeURIComponent(movieSearchQuery.trim())}&page_size=8`)
        setMovieSearchResults(res.data?.results || res.data?.movies || [])
      } catch (e) {
        setMovieSearchResults([])
      } finally {
        setSearchingMovies(false)
      }
    }, 300)
    return () => clearTimeout(t)
  }, [movieSearchQuery])

  // --- 2. Stream Security State ---
  const initialHost = typeof window !== 'undefined' && window.location.hostname ? window.location.hostname : 'localhost'
  const [securityConfig, setSecurityConfig] = useState<any>({
    hotlink_protection: true,
    allowed_domains: initialHost !== 'localhost' ? [initialHost, 'localhost'] : ['localhost'],
    signed_url_enabled: true,
    signed_url_ttl: 14400,
    obfuscation: true,
    aes128_default: true,
  })
  const [allowedDomainsStr, setAllowedDomainsStr] = useState(initialHost !== 'localhost' ? `${initialHost}, localhost` : 'localhost')
  const [savingSecurity, setSavingSecurity] = useState(false)

  // --- 3. Auto-Crawler Config State ---
  const [crawlerConfig, setCrawlerConfig] = useState<any>({
    enabled: true,
    interval_minutes: 10,
    pages: 3,
    sources: ['kkphim'],
    respect_locked: true,
  })
  const [manualPages, setManualPages] = useState(3)
  const [manualSlug, setManualSlug] = useState('')
  const [runningCrawler, setRunningCrawler] = useState(false)
  const [runningCrawlerMode, setRunningCrawlerMode] = useState<string | null>(null)
  const [savingCrawler, setSavingCrawler] = useState(false)

  // --- 4. Logs & Crawl Servers State ---
  const [crawlLogs, setCrawlLogs] = useState<any[]>([])
  const [crawlServers, setCrawlServers] = useState<any[]>([])

  // --- 5. Sync & Self-Healing State ---
  const [syncStats, setSyncStats] = useState<any>(null)
  const [loadingSyncStats, setLoadingSyncStats] = useState(false)
  const [repairingIncomplete, setRepairingIncomplete] = useState(false)
  const [singleRepairSlug, setSingleRepairSlug] = useState('')
  const [singleRepairing, setSingleRepairing] = useState(false)
  const [activeRepairSlug, setActiveRepairSlug] = useState<string | null>(null)
  const [feedbackBanner, setFeedbackBanner] = useState<{
    type: 'ok' | 'info' | 'err'
    text: string
  } | null>(null)
  const pollTimersRef = useRef<ReturnType<typeof setTimeout>[]>([])

  const clearScheduledPolls = () => {
    pollTimersRef.current.forEach((t) => clearTimeout(t))
    pollTimersRef.current = []
  }

  useEffect(() => {
    return () => {
      clearScheduledPolls()
    }
  }, [])

  // Load Data
  const loadTranscodeData = async () => {
    try {
      const [uRes, jRes, sRes] = await Promise.all([
        api.get('/api/admin-suite/media/uploads/'),
        api.get('/api/admin-suite/media/jobs/'),
        api.get('/api/admin-suite/media/status/'),
      ])
      setUploads(Array.isArray(uRes.data) ? uRes.data : [])
      setJobs(Array.isArray(jRes.data) ? jRes.data : [])
      setMediaStatus(sRes.data)
      if (uRes.data?.length > 0 && !selectedFilename) {
        setSelectedFilename(uRes.data[0].filename)
      }
    } catch (e: any) {
      setFeedbackBanner({ type: 'err', text: `Lỗi tải dữ liệu transcode: ${extractApiError(e)}` })
    }
  }

  const loadSecurityConfig = async () => {
    try {
      const res = await api.get('/api/admin-suite/security/stream/')
      setSecurityConfig(res.data)
      if (Array.isArray(res.data.allowed_domains)) {
        setAllowedDomainsStr(res.data.allowed_domains.join(', '))
      }
    } catch (e: any) {
      setFeedbackBanner({
        type: 'err',
        text: `Lỗi tải cấu hình bảo mật luồng: ${extractApiError(e)}`,
      })
    }
  }

  const loadCrawlerData = async (): Promise<any[]> => {
    try {
      const [cRes, lRes, sRes] = await Promise.all([
        api.get('/api/admin-suite/crawler/config/'),
        api.get('/api/admin-suite/crawler/logs/'),
        api.get('/api/admin-suite/servers/').catch(() => ({ data: [] })),
      ])
      const loadedConfig = cRes.data || {}
      setCrawlerConfig({
        enabled: true,
        ...loadedConfig,
        sources: sanitizeKkphimSources(loadedConfig.sources),
      })
      const rawServers = Array.isArray(sRes.data)
        ? sRes.data
        : Array.isArray((sRes.data as any)?.results)
        ? (sRes.data as any).results
        : Array.isArray((sRes.data as any)?.servers)
        ? (sRes.data as any).servers
        : []
      setCrawlServers(rawServers)
      const logs = Array.isArray(lRes.data) ? lRes.data : []
      setCrawlLogs(logs)
      return logs
    } catch (e: any) {
      setFeedbackBanner({ type: 'err', text: `Lỗi tải dữ liệu crawler: ${extractApiError(e)}` })
      return []
    }
  }

  const pollCrawlJobStatus = (logId?: string, attempt = 0) => {
    if (attempt >= 10) return
    const timer = setTimeout(async () => {
      const logs = await loadCrawlerData()
      if (!logId) return
      const targetLog = logs.find((item: any) => String(item?._id) === String(logId))
      if (!targetLog || targetLog.status === 'running') {
        pollCrawlJobStatus(logId, attempt + 1)
      } else if (targetLog.status === 'success') {
        setFeedbackBanner({
          type: 'ok',
          text: `Tiến trình đồng bộ hoàn tất (+${targetLog.created || 0} phim mới, ${targetLog.updated || 0} cập nhật, +${targetLog.episodes || 0} tập).`,
        })
      } else {
        setFeedbackBanner({
          type: 'err',
          text: `Tiến trình đồng bộ kết thúc với trạng thái: ${targetLog.status}.`,
        })
      }
    }, 3000)
    pollTimersRef.current.push(timer)
  }

  const loadSyncData = async () => {
    setLoadingSyncStats(true)
    try {
      const res = await api.get('/api/admin-suite/sync/stats/')
      setSyncStats(res.data)
    } catch (e: any) {
      setFeedbackBanner({
        type: 'err',
        text: `Lỗi tải thống kê đối soát KKPhim: ${extractApiError(e)}`,
      })
    } finally {
      setLoadingSyncStats(false)
    }
  }

  const scheduleSyncRefreshPolls = (delaysMs: number[]) => {
    delaysMs.forEach((delay) => {
      const t = setTimeout(() => {
        loadSyncData()
      }, delay)
      pollTimersRef.current.push(t)
    })
  }

  const handleRepairAllIncomplete = async () => {
    if (!confirm('Kích hoạt robot vá ngầm tối đa 50 phim thiếu tập?')) return
    setRepairingIncomplete(true)
    setFeedbackBanner(null)
    try {
      const res = await api.post('/api/admin-suite/sync/repair/', { mode: 'incomplete', limit: 50 })
      const queuedMsg =
        res.data?.detail ||
        'Đã đưa tiến trình robot vá ngầm (tối đa 50 phim thiếu tập) vào hàng đợi xử lý nền...'
      setFeedbackBanner({ type: 'info', text: queuedMsg })
      loadSyncData()
      scheduleSyncRefreshPolls([4000, 10000])
    } catch (err: any) {
      const msg = extractApiError(err)
      setFeedbackBanner({ type: 'err', text: `Lỗi khởi chạy robot vá ngầm: ${msg}` })
      alert('Lỗi: ' + msg)
    } finally {
      setRepairingIncomplete(false)
    }
  }

  const handleRepairSingle = async (slugToRepair?: string) => {
    const target = slugToRepair || singleRepairSlug.trim()
    if (!target) {
      alert('Vui lòng nhập slug phim cần đồng bộ lại!')
      return
    }
    setActiveRepairSlug(target)
    setFeedbackBanner(null)
    if (!slugToRepair) setSingleRepairing(true)
    try {
      const res = await api.post('/api/admin-suite/sync/repair/', { slug: target })
      const isQueued = res.data?.status === 'accepted' || Boolean(res.data?.task_id)
      const msg =
        res.data?.detail ||
        (isQueued
          ? `Đã đưa yêu cầu đồng bộ phim '${target}' vào hàng đợi xử lý nền... Hệ thống sẽ tự động cập nhật sau vài giây.`
          : `Yêu cầu đồng bộ '${target}' đã được tiếp nhận (${res.data?.sync_status || 'OK'}).`)
      setFeedbackBanner({ type: isQueued ? 'info' : 'ok', text: msg })
      if (!slugToRepair) setSingleRepairSlug('')
      loadSyncData()
      if (isQueued) {
        scheduleSyncRefreshPolls([3000, 8000])
      }
    } catch (err: any) {
      const msg = extractApiError(err)
      setFeedbackBanner({ type: 'err', text: `Lỗi đồng bộ '${target}': ${msg}` })
      alert('Lỗi: ' + msg)
    } finally {
      setActiveRepairSlug(null)
      if (!slugToRepair) setSingleRepairing(false)
    }
  }

  useEffect(() => {
    if (activeTab === 'transcode') loadTranscodeData()
    if (activeTab === 'security') loadSecurityConfig()
    if (activeTab === 'crawler' || activeTab === 'logs') loadCrawlerData()
    if (activeTab === 'sync') loadSyncData()
  }, [activeTab])

  // Tải lên tệp video qua api.ts (HttpOnly cookies + tự động làm mới 401 token)
  const handleUploadVideo = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!uploadFile) return
    setUploading(true)
    setUploadProgress(10)
    setFeedbackBanner(null)

    const formData = new FormData()
    formData.append('file', uploadFile)

    const progressTicker = setInterval(() => {
      setUploadProgress((prev) => (prev < 88 ? prev + 6 : prev))
    }, 450)

    try {
      const res = await api.post('/api/admin-suite/media/upload/', formData)
      clearInterval(progressTicker)
      setUploadProgress(100)
      const okMsg =
        res.data?.detail || `Tải lên thành công video: ${res.data?.filename || uploadFile.name}`
      setFeedbackBanner({ type: 'ok', text: okMsg })
      setUploadFile(null)
      loadTranscodeData()
    } catch (err: any) {
      clearInterval(progressTicker)
      const msg = extractApiError(err)
      setFeedbackBanner({ type: 'err', text: `Lỗi tải video: ${msg}` })
      alert('Lỗi tải video: ' + msg)
    } finally {
      clearInterval(progressTicker)
      setUploading(false)
      setTimeout(() => setUploadProgress(0), 2500)
    }
  }

  // Khởi chạy Transcode
  const handleStartTranscode = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedFilename) {
      alert('Vui lòng chọn tệp video nguồn đã tải lên.')
      return
    }

    setCreatingJob(true)
    try {
      await api.post('/api/admin-suite/media/transcode/', {
        movie_id: targetMovieId,
        season: targetSeason,
        number: targetNumber,
        filename: selectedFilename,
        ladder: selectedLadder,
        enable_aes128: enableAes,
      })
      alert('Đã đưa tiến trình Transcode vào hàng đợi xử lý ngầm!')
      loadTranscodeData()
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    } finally {
      setCreatingJob(false)
    }
  }

  // Lưu bảo mật luồng
  const handleSaveSecurity = async (e: React.FormEvent) => {
    e.preventDefault()
    setSavingSecurity(true)
    try {
      const domains = allowedDomainsStr.split(',').map((d) => d.trim()).filter(Boolean)
      await api.post('/api/admin-suite/security/stream/save/', {
        ...securityConfig,
        allowed_domains: domains,
      })
      alert('Cập nhật cấu hình bảo mật luồng phát thành công!')
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    } finally {
      setSavingSecurity(false)
    }
  }

  // Lưu Crawler Config
  const handleSaveCrawler = async (e: React.FormEvent) => {
    e.preventDefault()
    setSavingCrawler(true)
    try {
      const payload = {
        ...crawlerConfig,
        sources: sanitizeKkphimSources(crawlerConfig.sources),
      }
      setCrawlerConfig(payload)
      await api.post('/api/admin-suite/crawler/config/save/', payload)
      alert('Đã lưu cấu hình tự động cào phim từ nguồn KKPhim!')
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    } finally {
      setSavingCrawler(false)
    }
  }

  // Chạy Crawler ngay lập tức (202 Accepted async queue + status polling)
  const handleRunCrawlerNow = async () => {
    setRunningCrawler(true)
    setRunningCrawlerMode('manual')
    setFeedbackBanner(null)
    try {
      const cleanPages = Math.max(1, Math.min(10, Number(manualPages) || 1))
      const res = await api.post('/api/admin-suite/crawler/run/', {
        mode: 'fast',
        pages: cleanPages,
        slug: manualSlug.trim(),
        sources: sanitizeKkphimSources(crawlerConfig.sources),
      })
      const queuedMsg =
        res.data?.detail || 'Đã đưa tiến trình cào phim KKPhim vào hàng đợi xử lý nền...'
      setFeedbackBanner({ type: 'info', text: queuedMsg })
      loadCrawlerData()
      pollCrawlJobStatus(res.data?.log_id)
    } catch (err: any) {
      const msg = extractApiError(err)
      setFeedbackBanner({ type: 'err', text: `Lỗi khởi chạy cào phim: ${msg}` })
      alert('Lỗi: ' + msg)
    } finally {
      setRunningCrawler(false)
      setRunningCrawlerMode(null)
    }
  }

  // Kích hoạt từng chế độ đồng bộ chuyên biệt (Stream 1 Fast / Stream 2 Ongoing / Resync Active Servers)
  const handleRunCrawlerMode = async (mode: 'fast' | 'ongoing' | 'resync') => {
    if (
      mode === 'resync' &&
      !confirm(
        'Đồng bộ lại toàn bộ phim đang chiếu theo các Server đang bật và dọn sạch link nguồn cũ? Tiến trình sẽ chạy nền.'
      )
    ) {
      return
    }
    setRunningCrawler(true)
    setRunningCrawlerMode(mode)
    setFeedbackBanner(null)
    try {
      const payload: Record<string, any> = {
        mode,
        sources: sanitizeKkphimSources(crawlerConfig.sources),
      }
      if (mode === 'fast') {
        payload.pages = 3
      } else {
        // 'ongoing' and 'resync' operate on a movie count limit (default 120), not page count
        payload.limit = 120
      }
      const res = await api.post('/api/admin-suite/crawler/run/', payload)
      const queuedMsg =
        res.data?.detail || `Đã đưa tiến trình đồng bộ chế độ "${mode}" vào hàng đợi xử lý nền...`
      setFeedbackBanner({ type: 'info', text: queuedMsg })
      loadCrawlerData()
      pollCrawlJobStatus(res.data?.log_id)
    } catch (err: any) {
      const msg = extractApiError(err)
      setFeedbackBanner({ type: 'err', text: `Lỗi đồng bộ chế độ "${mode}": ${msg}` })
      alert('Lỗi: ' + msg)
    } finally {
      setRunningCrawler(false)
      setRunningCrawlerMode(null)
    }
  }

  const toggleLadder = (res: string) => {
    setSelectedLadder((prev) =>
      prev.includes(res) ? prev.filter((r) => r !== res) : [...prev, res]
    )
  }

  return (
    <div className="space-y-6">
      {/* Title */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl sm:text-2xl font-black gold-gradient-text flex items-center space-x-2">
            <span>Xử Lý Video, Bảo Mật Luồng &amp; Tự Động Cào Phim</span>
          </h2>
          <p className="text-xs sm:text-sm text-gray-400 mt-1">
            Chuyển mã HLS đa độ phân giải ABR, mã hóa AES-128, chống hotlink và cào phim $0 chi phí định kỳ.
          </p>
        </div>

        {mediaStatus && (
          <div className="flex items-center space-x-2 text-xs text-gray-400 bg-gray-900 border border-gray-800 px-3 py-1.5 rounded-xl">
            <span>FFmpeg:</span>
            <strong className={mediaStatus.ffmpeg ? 'text-emerald-400' : 'text-rose-400'}>
              {mediaStatus.ffmpeg ? 'Đã Cài Đặt ✓' : 'Chưa Có ✕'}
            </strong>
            <span>• Dung lượng trống: <strong className="text-amber-400">{mediaStatus.disk_free_gb} GB</strong></span>
          </div>
        )}
      </div>

      {feedbackBanner && (
        <div
          className={`p-3.5 rounded-xl text-xs font-bold flex items-center justify-between gap-2 border ${
            feedbackBanner.type === 'ok'
              ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
              : feedbackBanner.type === 'info'
              ? 'bg-blue-500/15 border-blue-500/40 text-blue-200'
              : 'bg-rose-500/15 border-rose-500/40 text-rose-300'
          }`}
        >
          <span>{feedbackBanner.text}</span>
          <button
            type="button"
            onClick={() => setFeedbackBanner(null)}
            className="text-current opacity-70 hover:opacity-100 cursor-pointer"
          >
            ✕
          </button>
        </div>
      )}

      {/* TABS NAVIGATION */}
      <div className="flex flex-wrap items-center gap-2 border-b border-gray-800 pb-3 text-xs">
        <button
          type="button"
          onClick={() => setActiveTab('transcode')}
          className={`px-4 py-2 rounded-xl font-bold transition flex items-center space-x-2 ${
            activeTab === 'transcode'
              ? 'bg-amber-500 text-gray-950 shadow-md'
              : 'bg-gray-900 text-gray-400 hover:text-white'
          }`}
        >
          <FaVideo />
          <span>1. Tải Lên & Transcode HLS</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('security')}
          className={`px-4 py-2 rounded-xl font-bold transition flex items-center space-x-2 ${
            activeTab === 'security'
              ? 'bg-amber-500 text-gray-950 shadow-md'
              : 'bg-gray-900 text-gray-400 hover:text-white'
          }`}
        >
          <FaShieldAlt />
          <span>2. Bảo Mật Luồng Phát (AES-128 / Hotlink)</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('crawler')}
          className={`px-4 py-2 rounded-xl font-bold transition flex items-center space-x-2 ${
            activeTab === 'crawler'
              ? 'bg-amber-500 text-gray-950 shadow-md'
              : 'bg-gray-900 text-gray-400 hover:text-white'
          }`}
        >
          <FaRobot />
          <span>3. Tự Động Cào Phim $0 Chi Phí</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('sync')}
          className={`px-4 py-2 rounded-xl font-bold transition flex items-center space-x-2 ${
            activeTab === 'sync'
              ? 'bg-amber-500 text-gray-950 shadow-md'
              : 'bg-gray-900 text-gray-400 hover:text-white'
          }`}
        >
          <FaWrench />
          <span>4. Đối Soát & Tự Chữa Lành KKPhim</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('logs')}
          className={`px-4 py-2 rounded-xl font-bold transition flex items-center space-x-2 ${
            activeTab === 'logs'
              ? 'bg-amber-500 text-gray-950 shadow-md'
              : 'bg-gray-900 text-gray-400 hover:text-white'
          }`}
        >
          <FaHistory />
          <span>5. Lịch Sử Cào Phim (Logs)</span>
        </button>
      </div>

      {/* TAB 1: TẢI LÊN & TRANSCODE */}
      {activeTab === 'transcode' && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* CỘT 1: FORM TẢI LÊN & TẠO TIẾN TRÌNH */}
          <div className="lg:col-span-1 space-y-4">
            {/* Tải lên file video gốc */}
            <div className="p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4">
              <h3 className="font-bold text-sm text-white flex items-center space-x-2">
                <FaUpload className="text-amber-400" />
                <span>Tải Lên Video Gốc</span>
              </h3>
              <form onSubmit={handleUploadVideo} className="space-y-3 text-xs">
                <input
                  type="file"
                  accept="video/*,.mkv,.mp4,.mov,.webm"
                  onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                  className="w-full text-xs text-gray-400 file:mr-3 file:py-1.5 file:px-3 file:rounded-xl file:border-0 file:bg-gray-800 file:text-amber-400 hover:file:bg-gray-700"
                />
                <button
                  type="submit"
                  disabled={uploading || !uploadFile}
                  className="w-full py-2 bg-gray-800 hover:bg-gray-700 text-amber-400 font-bold rounded-xl transition border border-amber-500/30 disabled:opacity-50"
                >
                  {uploading ? `Đang Tải Lên (${uploadProgress}%)...` : 'Tải Video Vào Bộ Nhớ Đệm'}
                </button>

                {uploading && (
                  <div className="space-y-1 pt-1 animate-fade-in">
                    <div className="flex justify-between text-[11px] text-gray-400 font-bold">
                      <span>Tiến độ tải dữ liệu:</span>
                      <span className="text-amber-400 font-mono">{uploadProgress}%</span>
                    </div>
                    <div className="w-full bg-gray-900 rounded-full h-2 overflow-hidden border border-gray-800">
                      <div
                        className="bg-gradient-to-r from-amber-500 to-amber-300 h-2 rounded-full transition-all duration-200 shadow-sm shadow-amber-500/40"
                        style={{ width: `${uploadProgress}%` }}
                      />
                    </div>
                  </div>
                )}
              </form>
            </div>

            {/* Tạo tiến trình transcode */}
            <div className="p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4">
              <h3 className="font-bold text-sm text-white flex items-center space-x-2">
                <FaVideo className="text-amber-400" />
                <span>Khởi Chạy Transcode HLS ABR</span>
              </h3>
              <form onSubmit={handleStartTranscode} className="space-y-3 text-xs">
                <div>
                  <label className="block text-gray-400 mb-1">Gắn Vào Phim</label>
                  <div className="relative mb-1.5">
                    <input
                      type="text"
                      placeholder="🔍 Tìm trong 30k+ phim..."
                      value={movieSearchQuery}
                      onChange={(e) => setMovieSearchQuery(e.target.value)}
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-1.5 text-xs text-white focus:outline-none placeholder-gray-500"
                    />
                    {searchingMovies && (
                      <span className="absolute right-2.5 top-2 text-[10px] text-amber-400 animate-pulse">Tìm...</span>
                    )}
                    {movieSearchResults.length > 0 && (
                      <div className="absolute left-0 top-full mt-1 w-full max-h-52 overflow-y-auto bg-[#0E1017] border border-amber-500/40 rounded-xl shadow-2xl z-50 divide-y divide-gray-800">
                        {movieSearchResults.map((m) => (
                          <button
                            key={m._id}
                            type="button"
                            onClick={() => {
                              setExtraMovies((prev) => [...prev, m])
                              setTargetMovieId(m._id)
                              setMovieSearchResults([])
                              setMovieSearchQuery('')
                            }}
                            className="w-full text-left px-3 py-2 text-xs hover:bg-amber-500/10 flex items-center justify-between text-gray-200 transition"
                          >
                            <span className="font-bold truncate mr-2">{m.name}</span>
                            <span className="text-[10px] text-amber-400 shrink-0 font-mono">
                              {m.isMovie ? 'Lẻ' : 'Bộ'} • {m.year || ''}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                  <select
                    value={targetMovieId}
                    onChange={(e) => setTargetMovieId(e.target.value)}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  >
                    {combinedMovieList.map((m) => (
                      <option key={m._id} value={m._id}>{m.name}</option>
                    ))}
                  </select>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="block text-gray-400 mb-1">Phần (Season)</label>
                    <input
                      type="number"
                      value={targetSeason}
                      onChange={(e) => setTargetSeason(parseInt(e.target.value) || 1)}
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-400 mb-1">Tập Số</label>
                    <input
                      type="number"
                      value={targetNumber}
                      onChange={(e) => setTargetNumber(parseInt(e.target.value) || 1)}
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-gray-400 mb-1">Chọn Tệp Nguồn</label>
                  <select
                    value={selectedFilename}
                    onChange={(e) => setSelectedFilename(e.target.value)}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  >
                    {uploads.length === 0 ? (
                      <option value="">Chưa có video nào trong bộ nhớ</option>
                    ) : (
                      uploads.map((u) => (
                        <option key={u.filename} value={u.filename}>
                          {u.filename} ({u.size_mb} MB)
                        </option>
                      ))
                    )}
                  </select>
                </div>

                <div>
                  <label className="block text-gray-400 mb-1">Bậc Độ Phân Giải (Ladder)</label>
                  <div className="flex flex-wrap gap-1.5">
                    {['360p', '480p', '720p', '1080p', '2160p'].map((r) => {
                      const sel = selectedLadder.includes(r)
                      return (
                        <button
                          key={r}
                          type="button"
                          onClick={() => toggleLadder(r)}
                          className={`px-2.5 py-1 rounded-lg font-bold border transition ${
                            sel ? 'bg-amber-500 text-gray-950 border-amber-400' : 'bg-gray-800 text-gray-400 border-gray-700'
                          }`}
                        >
                          {r}
                        </button>
                      )
                    })}
                  </div>
                </div>

                <div className="flex items-center space-x-2 pt-1">
                  <input
                    type="checkbox"
                    id="aes_toggle"
                    checked={enableAes}
                    onChange={(e) => setEnableAes(e.target.checked)}
                    className="rounded border-gray-700 text-amber-500 focus:ring-0"
                  />
                  <label htmlFor="aes_toggle" className="text-gray-300 font-bold cursor-pointer">
                    Mã hóa phân đoạn AES-128
                  </label>
                </div>

                <button
                  type="submit"
                  disabled={creatingJob || !selectedFilename}
                  className="w-full py-2.5 bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black rounded-xl transition shadow-lg shadow-amber-500/20"
                >
                  {creatingJob ? 'Đang Tạo Tiến Trình...' : 'Bắt Đầu Chuyển Mã HLS'}
                </button>
              </form>
            </div>
          </div>

          {/* CỘT 2: DANH SÁCH TIẾN TRÌNH TRANSCODE (2/3) */}
          <div className="lg:col-span-2 p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="font-bold text-sm text-white">
                Danh Sách Tiến Trình Transcode HLS ({jobs.length})
              </h3>
              <button
                type="button"
                onClick={loadTranscodeData}
                className="text-xs text-amber-400 hover:underline flex items-center space-x-1"
              >
                <FaSyncAlt />
                <span>Làm mới</span>
              </button>
            </div>

            {jobs.length === 0 ? (
              <div className="p-8 text-center text-xs text-gray-500 bg-gray-900/40 rounded-xl">
                Chưa có tiến trình transcode nào.
              </div>
            ) : (
              <div className="space-y-3">
                {jobs.map((job) => {
                  const isDone = job.status === 'completed'
                  const isProc = job.status === 'processing'
                  const isFail = job.status === 'failed'
                  return (
                    <div
                      key={job._id}
                      className="p-4 rounded-xl bg-gray-900/60 border border-gray-800 space-y-2 text-xs"
                    >
                      <div className="flex items-center justify-between">
                        <div>
                          <strong className="text-white text-sm">{job.movie_name}</strong>
                          <span className="text-gray-400 ml-2">
                            Mùa {job.season} - Tập {job.episode_number}
                          </span>
                        </div>
                        <span
                          className={`px-2 py-0.5 rounded font-black text-[10px] uppercase ${
                            isDone
                              ? 'bg-emerald-500/20 text-emerald-400'
                              : isProc
                              ? 'bg-blue-500/20 text-blue-400 animate-pulse'
                              : isFail
                              ? 'bg-rose-500/20 text-rose-400'
                              : 'bg-amber-500/20 text-amber-400'
                          }`}
                        >
                          {job.status}
                        </span>
                      </div>

                      {/* Thanh tiến độ */}
                      <div className="w-full bg-gray-800 rounded-full h-2 overflow-hidden">
                        <div
                          className="bg-amber-500 h-full transition-all duration-300"
                          style={{ width: `${job.progress || (isDone ? 100 : 0)}%` }}
                        />
                      </div>

                      <div className="flex items-center justify-between text-[11px] text-gray-500">
                        <span>Độ phân giải: {(job.ladder || []).join(', ')}</span>
                        <span>{job.output_hls_url ? 'Đã tạo HLS .m3u8' : 'Đang xử lý...'}</span>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 2: BẢO MẬT LUỒNG PHÁT */}
      {activeTab === 'security' && (
        <div className="p-6 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-6 max-w-2xl">
          <h3 className="font-bold text-sm sm:text-base text-white flex items-center space-x-2">
            <FaShieldAlt className="text-amber-400" />
            <span>Cấu Hình Bảo Mật Luồng Phát Video (Anti-Hotlink & Stream Security)</span>
          </h3>

          <form onSubmit={handleSaveSecurity} className="space-y-4 text-xs">
            <div className="p-4 rounded-xl bg-gray-900/60 border border-gray-800 space-y-2">
              <label className="flex items-center space-x-2.5 cursor-pointer font-bold text-white">
                <input
                  type="checkbox"
                  checked={securityConfig.hotlink_protection}
                  onChange={(e) => setSecurityConfig({ ...securityConfig, hotlink_protection: e.target.checked })}
                  className="rounded border-gray-700 text-amber-500 focus:ring-0"
                />
                <span>Kích hoạt tính năng Chống Hotlink (Hotlink Protection)</span>
              </label>
              <p className="text-[11px] text-gray-400 pl-6">
                Chặn các trang web khác tự ý copy link video m3u8 hoặc embed vào website của họ.
              </p>
            </div>

            <div>
              <label className="block text-gray-400 font-bold mb-1">Tên Miền Được Phép Phát (Allowed Domains)</label>
              <input
                type="text"
                value={allowedDomainsStr}
                onChange={(e) => setAllowedDomainsStr(e.target.value)}
                placeholder="meophim.vip, phimmoi.net, localhost"
                className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white"
              />
              <span className="text-[10px] text-gray-500 mt-1 block">Cách nhau bằng dấu phẩy.</span>
            </div>

            <div className="p-4 rounded-xl bg-gray-900/60 border border-gray-800 space-y-2">
              <label className="flex items-center space-x-2.5 cursor-pointer font-bold text-white">
                <input
                  type="checkbox"
                  checked={securityConfig.signed_url_enabled}
                  onChange={(e) => setSecurityConfig({ ...securityConfig, signed_url_enabled: e.target.checked })}
                  className="rounded border-gray-700 text-amber-500 focus:ring-0"
                />
                <span>Ký Chữ Ký Điện Tử Link Video (Signed URLs HMAC-SHA256)</span>
              </label>
              <p className="text-[11px] text-gray-400 pl-6">
                Mỗi link phát sẽ gắn token xác thực có thời hạn, link chia sẻ ra ngoài sẽ tự hủy sau thời gian cài đặt.
              </p>
            </div>

            <div>
              <label className="block text-gray-400 font-bold mb-1">Thời Gian Hết Hạn Của Token (Giây)</label>
              <input
                type="number"
                value={securityConfig.signed_url_ttl}
                onChange={(e) => setSecurityConfig({ ...securityConfig, signed_url_ttl: parseInt(e.target.value) || 14400 })}
                className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white"
              />
              <span className="text-[10px] text-gray-500 mt-1 block">14400 giây = 4 giờ xem liên tục.</span>
            </div>

            <button
              type="submit"
              disabled={savingSecurity}
              className="px-6 py-2.5 bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black rounded-xl transition shadow"
            >
              {savingSecurity ? 'Đang Lưu...' : 'Lưu Cấu Hình Bảo Mật'}
            </button>
          </form>
        </div>
      )}

      {/* TAB 3: TỰ ĐỘNG CÀO PHIM $0 */}
      {activeTab === 'crawler' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="col-span-1 lg:col-span-2">
            <ServerCrawlControlPanel servers={crawlServers} onJobUpdate={loadCrawlerData} />
          </div>

          {/* Cấu hình tự động */}
          <div className="p-6 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4">
            <div className="flex items-center justify-between gap-2">
              <h3 className="font-bold text-sm sm:text-base text-white flex items-center space-x-2">
                <FaRobot className="text-amber-400" />
                <span>Lịch Trình Cào Phim Tự Động (Cronjob $0)</span>
              </h3>
              <span className="px-2.5 py-1 rounded-lg bg-emerald-500/15 border border-emerald-500/30 text-emerald-400 font-black text-[10px] uppercase tracking-wider">
                Nguồn Chính Thức: KKPhim
              </span>
            </div>

            <form onSubmit={handleSaveCrawler} className="space-y-4 text-xs">
              <div className="p-3.5 rounded-xl bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-between">
                <div className="flex items-center space-x-2 text-emerald-300 font-bold">
                  <FaCheckCircle className="text-emerald-400 shrink-0" />
                  <span>Nguồn đồng bộ duy nhất: KKPhim (PhimAPI Official)</span>
                </div>
                <span className="text-[10px] font-mono text-emerald-400/90 uppercase">Single-Source</span>
              </div>
              <div className="p-4 rounded-xl bg-gray-900/60 border border-gray-800 space-y-2">
                <label className="flex items-center space-x-2.5 cursor-pointer font-bold text-white">
                  <input
                    type="checkbox"
                    checked={crawlerConfig.enabled}
                    onChange={(e) => setCrawlerConfig({ ...crawlerConfig, enabled: e.target.checked })}
                    className="rounded border-gray-700 text-amber-500 focus:ring-0"
                  />
                  <span>Bật Tự Động Cập Nhật Phim Mới Định Kỳ</span>
                </label>
                <p className="text-[11px] text-gray-400 pl-6">
                  Hệ thống tự động đồng bộ tập phim mới nhất lên VPS mỗi khi có tập mới ra mắt.
                </p>
              </div>

              <div>
                <label className="block text-gray-400 font-bold mb-1">Tần Suất Quét (Phút)</label>
                <input
                  type="number"
                  value={crawlerConfig.interval_minutes}
                  onChange={(e) => setCrawlerConfig({ ...crawlerConfig, interval_minutes: parseInt(e.target.value) || 30 })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white"
                />
              </div>

              <div>
                <label className="block text-gray-400 font-bold mb-1">Số Trang Quét Mỗi Lần</label>
                <input
                  type="number"
                  value={crawlerConfig.pages}
                  onChange={(e) => setCrawlerConfig({ ...crawlerConfig, pages: parseInt(e.target.value) || 2 })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white"
                />
              </div>

              <div className="flex items-center space-x-2 pt-1">
                <input
                  type="checkbox"
                  id="c_lock"
                  checked={crawlerConfig.respect_locked}
                  onChange={(e) => setCrawlerConfig({ ...crawlerConfig, respect_locked: e.target.checked })}
                  className="rounded border-gray-700 text-amber-500 focus:ring-0"
                />
                <label htmlFor="c_lock" className="text-gray-300 font-bold cursor-pointer">
                  Bảo vệ phim đã sửa tay: Không ghi đè các phim đã bị khóa Metadata
                </label>
              </div>

              <button
                type="submit"
                disabled={savingCrawler}
                className="px-5 py-2.5 bg-gray-800 hover:bg-gray-700 text-amber-400 font-bold rounded-xl border border-amber-500/30"
              >
                {savingCrawler ? 'Đang Lưu...' : 'Lưu Lịch Trình Cron'}
              </button>
            </form>
          </div>

          {/* Chạy ngay lập tức */}
          <div className="p-6 rounded-2xl bg-[#090A10] border border-blue-500/30 shadow-xl space-y-4">
            <h3 className="font-bold text-sm sm:text-base text-blue-400 flex items-center space-x-2">
              <FaPlay />
              <span>Kích Hoạt Cào Ngay Lập Tức (Chạy Nền)</span>
            </h3>
            <p className="text-xs text-gray-400">
              Quá trình cào diễn ra hoàn toàn trong luồng ngầm (Background Thread) trên máy chủ, không làm đơ giao diện hay gián đoạn người xem.
            </p>

            <div className="space-y-3 text-xs">
              <div>
                <label className="block text-gray-400 mb-1">Số Trang Muốn Cào Ngay</label>
                <input
                  type="number"
                  value={manualPages}
                  onChange={(e) => setManualPages(parseInt(e.target.value) || 1)}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white"
                />
              </div>

              <div>
                <label className="block text-gray-400 mb-1">HOẶC Nhập Slug 1 Phim Cụ Thể</label>
                <input
                  type="text"
                  value={manualSlug}
                  onChange={(e) => setManualSlug(e.target.value)}
                  placeholder="Ví dụ: nhat-niem-vinh-hang"
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white"
                />
              </div>

              <button
                type="button"
                disabled={runningCrawler}
                onClick={handleRunCrawlerNow}
                className="w-full py-2.5 bg-blue-600 hover:bg-blue-500 text-white font-black rounded-xl transition shadow-lg shadow-blue-600/30 disabled:opacity-50"
              >
                {runningCrawlerMode === 'manual' ? 'Đang Khởi Chạy...' : 'Chạy Quét Phim Ngay'}
              </button>

              <div className="pt-3 mt-3 border-t border-gray-800 space-y-2.5">
                <span className="block text-[11px] font-bold uppercase tracking-wider text-amber-400">
                  Kích Hoạt Nhanh Theo Luồng Đồng Bộ (2-Stream Auto-Sync)
                </span>

                <button
                  type="button"
                  disabled={runningCrawler}
                  onClick={() => handleRunCrawlerMode('fast')}
                  className="w-full py-2.5 px-3.5 bg-emerald-600/20 hover:bg-emerald-600/30 text-emerald-300 border border-emerald-500/40 font-bold rounded-xl transition flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer"
                >
                  <FaSyncAlt className={runningCrawlerMode === 'fast' ? 'animate-spin' : ''} />
                  <span>
                    {runningCrawlerMode === 'fast'
                      ? 'Đang Đồng Bộ Nhanh...'
                      : 'Đồng bộ nhanh - Trang 1-3'}
                  </span>
                </button>

                <button
                  type="button"
                  disabled={runningCrawler}
                  onClick={() => handleRunCrawlerMode('ongoing')}
                  className="w-full py-2.5 px-3.5 bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 font-bold rounded-xl transition flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer"
                >
                  <FaSyncAlt className={runningCrawlerMode === 'ongoing' ? 'animate-spin' : ''} />
                  <span>
                    {runningCrawlerMode === 'ongoing'
                      ? 'Đang Quét Bù Phim Đang Chiếu...'
                      : 'Quét bù phim đang chiếu - Lồng Tiếng/Thuyết Minh'}
                  </span>
                </button>

                <button
                  type="button"
                  disabled={runningCrawler}
                  onClick={() => handleRunCrawlerMode('resync')}
                  className="w-full py-2.5 px-3.5 bg-rose-600/20 hover:bg-rose-600/30 text-rose-300 border border-rose-500/40 font-bold rounded-xl transition flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer"
                >
                  <FaWrench className={runningCrawlerMode === 'resync' ? 'animate-spin' : ''} />
                  <span>
                    {runningCrawlerMode === 'resync'
                      ? 'Đang Đồng Bộ Lại & Dọn Link Cũ...'
                      : 'Đồng bộ lại toàn bộ theo Server đang bật & Dọn link cũ'}
                  </span>
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* TAB 4: ĐỐI SOÁT & TỰ CHỮA LÀNH KKPHIM */}
      {activeTab === 'sync' && (
        <div className="space-y-6">
          {/* HÀNG 1: 4 CHỈ SỐ TỔNG QUAN */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="p-4 rounded-2xl bg-[#090A10] border border-gray-800 shadow-lg">
              <span className="text-gray-400 text-xs font-semibold uppercase">Tổng Kho Phim</span>
              <div className="text-2xl font-black text-white mt-1">
                {loadingSyncStats ? '...' : (syncStats?.total_movies?.toLocaleString() ?? '---')}
              </div>
              <span className="text-[11px] text-gray-500 mt-1 block">Toàn bộ phim trong cơ sở dữ liệu</span>
            </div>

            <div className="p-4 rounded-2xl bg-[#090A10] border border-emerald-500/20 shadow-lg">
              <span className="text-emerald-400 text-xs font-semibold uppercase flex items-center gap-1.5">
                <FaCheckCircle className="text-xs" />
                <span>Đủ Tập Chuẩn KKPhim</span>
              </span>
              <div className="text-2xl font-black text-emerald-400 mt-1">
                {loadingSyncStats ? '...' : (syncStats?.complete_movies?.toLocaleString() ?? '---')}
              </div>
              <span className="text-[11px] text-emerald-500/80 mt-1 block">Trạng thái đồng bộ OK</span>
            </div>

            <div className="p-4 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-lg">
              <span className="text-amber-400 text-xs font-semibold uppercase flex items-center gap-1.5">
                <FaExclamationTriangle className="text-xs" />
                <span>Phim Thiếu Tập</span>
              </span>
              <div className="text-2xl font-black text-amber-400 mt-1">
                {loadingSyncStats ? '...' : (syncStats?.incomplete_movies?.toLocaleString() ?? '---')}
              </div>
              <span className="text-[11px] text-amber-500/80 mt-1 block">Cần đối soát hoặc vá bù</span>
            </div>

            <div className="p-4 rounded-2xl bg-[#090A10] border border-rose-500/20 shadow-lg">
              <span className="text-rose-400 text-xs font-semibold uppercase flex items-center gap-1.5">
                <FaTimes className="text-xs" />
                <span>Chưa Có Tập (0 Tập)</span>
              </span>
              <div className="text-2xl font-black text-rose-400 mt-1">
                {loadingSyncStats ? '...' : (syncStats?.zero_episodes_count?.toLocaleString() ?? '---')}
              </div>
              <span className="text-[11px] text-rose-500/80 mt-1 block">Trừ phim sắp chiếu / trailer</span>
            </div>
          </div>

          {/* HÀNG 2: TIẾN ĐỘ CHECKPOINT & BỘ ĐIỀU KHIỂN VÁ TẬP */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            {/* Cột 1: Tiến độ Checkpoint Quét Vét */}
            <div className="p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="font-bold text-sm text-white flex items-center gap-2">
                  <FaClock className="text-amber-400" />
                  <span>Tiến Độ Quét Vét (Backfill)</span>
                </h4>
                <button
                  type="button"
                  onClick={loadSyncData}
                  disabled={loadingSyncStats}
                  className="text-xs text-amber-400 hover:underline flex items-center gap-1"
                >
                  <FaSyncAlt className={loadingSyncStats ? 'animate-spin' : ''} />
                  <span>Làm mới</span>
                </button>
              </div>

              {syncStats?.primary_checkpoint ? (
                <div className="space-y-2 text-xs">
                  <div className="flex justify-between py-1 border-b border-gray-800">
                    <span className="text-gray-400">Tên tiến trình:</span>
                    <span className="font-mono text-amber-300 font-bold">{syncStats.primary_checkpoint.job_name}</span>
                  </div>
                  <div className="flex justify-between py-1 border-b border-gray-800">
                    <span className="text-gray-400">Trang hoàn tất:</span>
                    <span className="font-mono text-white font-black">
                      {syncStats.primary_checkpoint.current_page} / {syncStats.primary_checkpoint.total_pages || '?'}
                    </span>
                  </div>
                  <div className="flex justify-between py-1 border-b border-gray-800">
                    <span className="text-gray-400">Slug gần nhất:</span>
                    <span className="font-mono text-gray-300 truncate max-w-[180px]">
                      {syncStats.primary_checkpoint.last_slug || '---'}
                    </span>
                  </div>
                  <div className="flex justify-between py-1">
                    <span className="text-gray-400">Cập nhật lúc:</span>
                    <span className="text-gray-300 font-mono text-[11px]">
                      {formatDateTimeVN(syncStats.primary_checkpoint.updated_at)}
                    </span>
                  </div>
                </div>
              ) : (
                <div className="text-xs text-gray-500 py-3 text-center">
                  Chưa có checkpoint. Chạy lệnh <code className="text-amber-400">crawl_kkphim_backfill</code> để khởi tạo.
                </div>
              )}
            </div>

            {/* Cột 2 & 3: Thao tác Vá Tập Thiếu */}
            <div className="lg:col-span-2 p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4">
              <h4 className="font-bold text-sm text-white flex items-center gap-2">
                <FaWrench className="text-amber-400" />
                <span>Điều Khiển Robot Tự Chữa Lành</span>
              </h4>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                {/* Nút vá hàng loạt */}
                <div className="p-4 rounded-xl bg-gray-900/60 border border-gray-800 space-y-2.5">
                  <span className="text-xs font-bold text-gray-300 block">Vá Hàng Loạt Nền (Batch Repair)</span>
                  <p className="text-[11px] text-gray-400">
                    Tự động kéo tối đa 50 phim thiếu tập gần nhất và tải bù tập từ KKPhim qua thread chạy ngầm.
                  </p>
                  <button
                    type="button"
                    disabled={repairingIncomplete}
                    onClick={handleRepairAllIncomplete}
                    className="w-full py-2 bg-amber-500 hover:bg-amber-400 text-gray-950 font-black rounded-xl text-xs transition disabled:opacity-50"
                  >
                    {repairingIncomplete ? 'Đang Khởi Chạy...' : 'Vá 50 Phim Thiếu Tập'}
                  </button>
                </div>

                {/* Ô nhập slug cụ thể */}
                <div className="p-4 rounded-xl bg-gray-900/60 border border-gray-800 space-y-2.5">
                  <span className="text-xs font-bold text-gray-300 block">Vá Nóng Phim Cụ Thể (Hot Patch)</span>
                  <div className="flex gap-2">
                    <input
                      type="text"
                      value={singleRepairSlug}
                      onChange={(e) => setSingleRepairSlug(e.target.value)}
                      placeholder="Slug phim (vd: vo-tinh-nhat-duoc-tong-tai)"
                      className="flex-1 bg-gray-950 border border-gray-800 rounded-xl px-3 py-1.5 text-xs text-white focus:outline-none focus:border-amber-500"
                    />
                    <button
                      type="button"
                      disabled={singleRepairing || !singleRepairSlug.trim()}
                      onClick={() => handleRepairSingle()}
                      className="px-4 py-1.5 bg-blue-600 hover:bg-blue-500 text-white font-bold rounded-xl text-xs transition disabled:opacity-50 shrink-0"
                    >
                      {singleRepairing ? 'Đang Vá...' : 'Vá Ngay'}
                    </button>
                  </div>
                  <span className="text-[10px] text-gray-500 block">Hệ thống hỗ trợ on-demand self-healing tự động khi xem phim.</span>
                </div>
              </div>
            </div>
          </div>

          {/* HÀNG 3: BẢNG TOP 50 PHIM THIẾU TẬP */}
          <div className="p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4">
            <div className="flex items-center justify-between">
              <h4 className="font-bold text-sm text-white flex items-center gap-2">
                <FaExclamationTriangle className="text-amber-400" />
                <span>Danh Sách 50 Phim Thiếu Tập Cần Đối Soát</span>
              </h4>
              <span className="text-xs text-gray-400 font-mono">
                Tổng: {syncStats?.top_incomplete?.length || 0} phim
              </span>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-[#0D0E15] border-b border-gray-800 text-gray-400 text-[10px] uppercase font-bold">
                  <tr>
                    <th className="p-3">Tên Phim / Slug</th>
                    <th className="p-3">Tập Hiện Có / Dự Kiến</th>
                    <th className="p-3">Trạng Thái Chiếu</th>
                    <th className="p-3">Ghi Chú Đồng Bộ</th>
                    <th className="p-3">Đồng Bộ Lúc</th>
                    <th className="p-3 text-right">Thao Tác</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-800/60">
                  {syncStats?.top_incomplete?.map((item: any) => {
                    const isBusy = activeRepairSlug === item.slug
                    return (
                      <tr key={item.id} className="hover:bg-gray-900/60">
                        <td className="p-3">
                          <div className="font-bold text-gray-200">{item.name}</div>
                          <div className="text-[11px] font-mono text-gray-500">{item.slug}</div>
                        </td>
                        <td className="p-3">
                          <span className="font-mono font-bold text-amber-400">
                            {item.actual_episodes}
                          </span>
                          <span className="text-gray-500 font-mono"> / {item.expected_episodes || item.episode_total || '?'}</span>
                        </td>
                        <td className="p-3">
                          <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-gray-800 text-gray-300">
                            {item.status}
                          </span>
                        </td>
                        <td className="p-3">
                          <span className="text-[11px] text-amber-300/90 font-mono">
                            {item.sync_error || item.sync_status}
                          </span>
                        </td>
                        <td className="p-3 text-gray-400 font-mono text-[11px]">
                          {formatDateTimeVN(item.last_synced_at)}
                        </td>
                        <td className="p-3 text-right">
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => handleRepairSingle(item.slug)}
                            className="px-3 py-1 bg-amber-500 hover:bg-amber-400 text-gray-950 font-bold rounded-lg text-[11px] transition disabled:opacity-50"
                          >
                            {isBusy ? 'Đang Vá...' : 'Vá Tập'}
                          </button>
                        </td>
                      </tr>
                    )
                  })}
                  {(!syncStats?.top_incomplete || syncStats.top_incomplete.length === 0) && (
                    <tr>
                      <td colSpan={6} className="p-8 text-center text-emerald-400 font-bold">
                        <FaCheckCircle className="inline mr-2 text-base" />
                        Tuyệt vời! Không có phim nào đang ở trạng thái thiếu tập.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* TAB 5: LỊCH SỬ CÀO PHIM */}
      {activeTab === 'logs' && (
        <div className="p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="font-bold text-sm text-white">
              Nhật Ký Các Đợt Quét Phim Gần Đây
            </h3>
            <button
              type="button"
              onClick={loadCrawlerData}
              className="text-xs text-amber-400 hover:underline flex items-center space-x-1"
            >
              <FaSyncAlt />
              <span>Làm mới</span>
            </button>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-[#0D0E15] border-b border-gray-800 text-gray-400 text-[10px] uppercase font-bold">
                <tr>
                  <th className="p-3">Thời Gian</th>
                  <th className="p-3">Kiểu Kích Hoạt</th>
                  <th className="p-3">Phạm Vi (Trang / Phim)</th>
                  <th className="p-3">Phim Mới</th>
                  <th className="p-3">Phim Cập Nhật</th>
                  <th className="p-3">Tập Mới</th>
                  <th className="p-3">Trạng Thái</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-800/60">
                {crawlLogs.map((l) => {
                  const isLimitMode =
                    l.trigger === 'auto_ongoing' ||
                    l.trigger === 'manual_ongoing' ||
                    l.trigger === 'resync' ||
                    l.trigger === 'manual_resync'
                  return (
                  <tr key={l._id} className="hover:bg-gray-900/60">
                    <td className="p-3 text-gray-300 font-mono text-[11px]">
                      {formatDateTimeVN(l.started_at)}
                    </td>
                    <td className="p-3">
                      <span
                        className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                          l.trigger === 'auto_fast'
                            ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                            : l.trigger === 'auto_ongoing' || l.trigger === 'manual_ongoing'
                            ? 'bg-amber-500/15 text-amber-300 border border-amber-500/30'
                            : l.trigger === 'resync' || l.trigger === 'manual_resync'
                            ? 'bg-rose-500/15 text-rose-300 border border-rose-500/30'
                            : l.trigger === 'auto'
                            ? 'bg-cyan-500/15 text-cyan-300 border border-cyan-500/30'
                            : 'bg-gray-800 text-gray-300'
                        }`}
                      >
                        {l.trigger === 'auto_fast'
                          ? 'Tự Động Nhanh (auto_fast)'
                          : l.trigger === 'auto_ongoing'
                          ? 'Quét Bù Đang Chiếu (auto_ongoing)'
                          : l.trigger === 'manual_ongoing'
                          ? 'Quét Bù Đang Chiếu (Thủ Công)'
                          : l.trigger === 'resync' || l.trigger === 'manual_resync'
                          ? 'Đồng Bộ Lại Server (resync)'
                          : l.trigger === 'auto'
                          ? 'Tự Động (Cron)'
                          : 'Đồng Bộ Nhanh (Thủ Công)'}
                      </span>
                    </td>
                    <td className="p-3 text-gray-400 font-mono">
                      {l.pages} {isLimitMode ? 'phim' : 'trang'}
                    </td>
                    <td className="p-3 text-emerald-400 font-bold">+{l.created}</td>
                    <td className="p-3 text-blue-400 font-bold">{l.updated}</td>
                    <td className="p-3 text-amber-300 font-bold">+{l.episodes}</td>
                    <td className="p-3">
                      <span
                        className={`px-2 py-0.5 rounded text-[10px] font-black uppercase ${
                          l.status === 'success'
                            ? 'bg-emerald-500/20 text-emerald-400'
                            : l.status === 'running'
                            ? 'bg-blue-500/20 text-blue-400 animate-pulse'
                            : 'bg-rose-500/20 text-rose-400'
                        }`}
                      >
                        {l.status}
                      </span>
                    </td>
                  </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}

export default MediaModule
