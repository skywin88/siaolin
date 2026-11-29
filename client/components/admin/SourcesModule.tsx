import React, { useState, useEffect, useRef } from 'react'
import api, { extractApiError } from 'utils/api'
import { sanitizeHttpUrl } from 'utils'
import Hls from 'hls.js'
import {
  FaServer,
  FaPlay,
  FaPlus,
  FaTrash,
  FaEdit,
  FaClosedCaptioning,
  FaForward,
  FaCheck,
  FaFilm,
  FaUpload,
  FaListOl,
  FaTv,
  FaExternalLinkAlt,
} from 'react-icons/fa'

interface SourcesModuleProps {
  movies?: any[]
  onRefresh?: () => void
}

const PROVIDER_TAG_LABELS: Record<string, string> = {
  kkphim: 'KKPhim',
  kkphim_v3: 'KKPhim',
  ophim: 'OPhim',
  ophim_v1: 'OPhim',
  nguonc: 'NguonC',
  nguonc_v1: 'NguonC',
  generic_json: 'Custom API',
  manual: 'Thủ công',
  embed: 'Dự phòng',
  vip: 'VIP',
  hls: 'HLS',
  mp4: 'MP4',
  cdn: 'CDN',
  local: 'Local',
}

const formatProviderTag = (src: any): { label: string; className: string } => {
  const raw = String(src?.provider_code || src?.adapter_type || src?.server_kind || '').trim().toLowerCase()
  const label = PROVIDER_TAG_LABELS[raw] || (raw ? raw.toUpperCase() : 'Chính')
  if (raw === 'ophim' || raw === 'ophim_v1') {
    return { label, className: 'bg-sky-500/15 text-sky-300 border border-sky-500/30' }
  }
  if (raw === 'nguonc' || raw === 'nguonc_v1') {
    return { label, className: 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30' }
  }
  if (raw === 'generic_json') {
    return { label, className: 'bg-purple-500/15 text-purple-300 border border-purple-500/30' }
  }
  if (raw === 'kkphim' || raw === 'kkphim_v3') {
    return { label, className: 'bg-amber-500/15 text-amber-300 border border-amber-500/30' }
  }
  if (raw === 'embed') {
    return { label, className: 'bg-gray-800 text-gray-400 border border-gray-700' }
  }
  return { label, className: 'bg-gray-800 text-gray-300 border border-gray-700' }
}

const getSafeHttpsEmbedUrl = (url: string): string => {
  if (!url || typeof url !== 'string') return ''
  const sanitized = sanitizeHttpUrl(url.trim(), false)
  if (!sanitized || !/^https:\/\//i.test(sanitized)) return ''
  return sanitized
}

export const SourcesModule: React.FC<SourcesModuleProps> = ({ movies = [], onRefresh }) => {
  const [selectedMovieId, setSelectedMovieId] = useState<string>(movies[0]?._id || '')
  const [extraMovies, setExtraMovies] = useState<any[]>([])
  const [movieSearchQuery, setMovieSearchQuery] = useState('')
  const [movieSearchResults, setMovieSearchResults] = useState<any[]>([])
  const [searchingMovies, setSearchingMovies] = useState(false)
  const [seasonsData, setSeasonsData] = useState<any[]>([])
  const [selectedSeason, setSelectedSeason] = useState<number>(1)
  const [loadingEpisodes, setLoadingEpisodes] = useState(false)
  const [apiFeedback, setApiFeedback] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)

  // Tự động đồng bộ phim đầu tiên khi danh sách phim được nạp
  useEffect(() => {
    if (!selectedMovieId && movies.length > 0) {
      setSelectedMovieId(movies[0]._id)
    }
  }, [movies, selectedMovieId])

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

  const [serverNodes, setServerNodes] = useState<any[]>([])

  // Fetch active/configured ServerNodes for explicit server_node_id binding in Add/Bulk modals
  useEffect(() => {
    let mounted = true
    api
      .get('/api/admin-suite/servers/')
      .then((res) => {
        if (!mounted) return
        const list = Array.isArray(res.data) ? res.data : res.data?.servers || []
        setServerNodes(list)
      })
      .catch(() => {})
    return () => {
      mounted = false
    }
  }, [])

  const defaultServerNodeId = React.useMemo(() => {
    if (!serverNodes || serverNodes.length === 0) return ''
    const primary =
      serverNodes.find((s) => s.code === 'server-1' || s.is_primary_metadata) ||
      serverNodes.find((s) => s.is_active !== false) ||
      serverNodes[0]
    return String(primary?._id || primary?.id || '')
  }, [serverNodes])

  // Form Thêm Tập / Nguồn Đơn Lẻ
  const [showAddModal, setShowAddModal] = useState(false)
  const [addForm, setAddForm] = useState({
    season: 1,
    number: 1,
    name: 'Tập 1',
    thumbnail_url: '',
    outro_start: '',
    server_node_id: '',
    audio_type: 'Vietsub',
    server_name: 'Vietsub #1',
    server_kind: 'vip',
    url: '',
    hls_url: '',
    priority: 1,
  })

  // Modal Nhập Hàng Loạt (Bulk Add)
  const [showBulkModal, setShowBulkModal] = useState(false)
  const [bulkSeason, setBulkSeason] = useState(1)
  const [bulkServerNodeId, setBulkServerNodeId] = useState('')
  const [bulkAudioType, setBulkAudioType] = useState('Vietsub')
  const [bulkServerName, setBulkServerName] = useState('Vietsub #1')
  const [bulkServerKind, setBulkServerKind] = useState('vip')
  const [bulkLines, setBulkLines] = useState('')
  const [bulkSubmitting, setBulkSubmitting] = useState(false)

  // Modal Sửa Metadata Tập Phim (Outro, Thumbnail)
  const [showMetaModal, setShowMetaModal] = useState(false)
  const [metaForm, setMetaForm] = useState<any>({
    season: 1,
    number: 1,
    name: '',
    thumbnail_url: '',
    outro_start: '',
    duration: '',
  })

  // Modal Phụ Đề
  const [showSubModal, setShowSubModal] = useState(false)
  const [subSourceId, setSubSourceId] = useState<string | null>(null)
  const [subLang, setSubLang] = useState('vi')
  const [subLabel, setSubLabel] = useState('Tiếng Việt')
  const [subApplyAll, setSubApplyAll] = useState(true)
  const [subFile, setSubFile] = useState<File | null>(null)
  const [subUrl, setSubUrl] = useState('')
  const [uploadingSub, setUploadingSub] = useState(false)
  const [currentSubs, setCurrentSubs] = useState<any[]>([])

  // Live Stream Preview Player (Dual Player: HLS/MP4 + Embed)
  const [previewUrl, setPreviewUrl] = useState('')
  const [forceEmbed, setForceEmbed] = useState(false)
  const [streamError, setStreamError] = useState<string | null>(null)
  const videoRef = useRef<HTMLVideoElement>(null)
  const hlsRef = useRef<Hls | null>(null)

  const isEmbed = Boolean(
    forceEmbed ||
    (previewUrl && (
      previewUrl.toLowerCase().includes('embed') ||
      previewUrl.toLowerCase().includes('share') ||
      previewUrl.toLowerCase().includes('iframe') ||
      previewUrl.toLowerCase().includes('player.') ||
      (!previewUrl.toLowerCase().includes('.m3u8') && !previewUrl.toLowerCase().includes('.mp4'))
    ))
  )

  const getProxyM3u8Url = (url: string) => {
    if (!url) return ''
    return url
  }

  const handleDeleteSubtitle = async (url: string) => {
    if (!subSourceId || !confirm('Bạn có chắc chắn muốn xóa phụ đề này khỏi nguồn phát?')) return
    setApiFeedback(null)
    try {
      const res = await api.delete(
        `/api/admin-suite/sources/${subSourceId}/subtitles/delete/?url=${encodeURIComponent(url)}`
      )
      setCurrentSubs(res.data?.subtitles || currentSubs.filter((s) => s.url !== url))
      loadEpisodes()
      if (onRefresh) onRefresh()
    } catch (err: any) {
      const msg = extractApiError(err)
      setApiFeedback({ type: 'err', text: `Lỗi xóa phụ đề: ${msg}` })
      alert('Lỗi xóa phụ đề: ' + msg)
    }
  }

  // Tải danh sách tập của phim đã chọn
  const loadEpisodes = async (movieId = selectedMovieId) => {
    if (!movieId) return
    setLoadingEpisodes(true)
    try {
      const res = await api.get(`/api/admin-suite/movies/${movieId}/episodes/`)
      const rawSeasons = Array.isArray(res.data?.seasons) ? res.data.seasons : []
      const seasons = rawSeasons
        .map((seasonItem: any) => ({
          ...seasonItem,
          episodes: (Array.isArray(seasonItem.episodes) ? seasonItem.episodes : []).map((ep: any) => ({
            ...ep,
            sources: Array.isArray(ep.sources) ? ep.sources : [],
          })),
        }))
        .filter((seasonItem: any) => seasonItem.episodes.length > 0)
      setSeasonsData(seasons)
      if (seasons.length > 0 && !seasons.some((s: any) => s.season === selectedSeason)) {
        setSelectedSeason(seasons[0].season)
      }
    } catch (e: any) {
      setApiFeedback({ type: 'err', text: `Lỗi tải danh sách tập phim: ${extractApiError(e)}` })
    } finally {
      setLoadingEpisodes(false)
    }
  }

  useEffect(() => {
    if (selectedMovieId) {
      loadEpisodes(selectedMovieId)
    }
  }, [selectedMovieId])

  // Live Preview Video player HLS / Direct Stream (Dual Player Client-First)
  useEffect(() => {
    setStreamError(null)
    if (isEmbed) {
      if (hlsRef.current) {
        hlsRef.current.destroy()
        hlsRef.current = null
      }
      return
    }

    const video = videoRef.current
    if (!video || !previewUrl) return

    const isM3u8 = previewUrl.toLowerCase().includes('.m3u8')
    const finalStreamUrl = previewUrl

    if (isM3u8 && Hls.isSupported()) {
      if (hlsRef.current) hlsRef.current.destroy()
      const hls = new Hls({
        enableWorker: true,
        lowLatencyMode: true,
      })
      hlsRef.current = hls
      hls.loadSource(finalStreamUrl)
      hls.attachMedia(video)
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        video.play().catch(() => {})
      })
      hls.on(Hls.Events.ERROR, (_evt, data) => {
        if (data.fatal) {
          switch (data.type) {
            case Hls.ErrorTypes.NETWORK_ERROR:
              setStreamError('Nguồn phát chặn kết nối CORS trực tiếp. Bạn hãy bấm "Chuyển sang Trình phát Nhúng (Embed)" bên dưới.')
              break
            case Hls.ErrorTypes.MEDIA_ERROR:
              hls.recoverMediaError()
              break
            default:
              hls.destroy()
              setStreamError('Không thể giải mã luồng phát. Hãy bấm "Chuyển sang Trình phát Nhúng (Embed)".')
              break
          }
        }
      })
    } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = finalStreamUrl
      video.play().catch(() => {})
    } else {
      video.src = finalStreamUrl
      video.play().catch(() => {})
    }

    return () => {
      if (hlsRef.current) {
        hlsRef.current.destroy()
        hlsRef.current = null
      }
      if (video) {
        try {
          video.pause()
          video.removeAttribute('src')
          video.load()
        } catch {}
      }
    }
  }, [previewUrl, isEmbed])

  // Xử lý tạo tập mới
  const handleCreateEpisode = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!addForm.url.trim()) {
      alert('Vui lòng nhập đường dẫn luồng phát hoặc embed.')
      return
    }

    const resolvedNodeId = addForm.server_node_id || defaultServerNodeId || null
    const resolvedAudioType = addForm.audio_type || 'Vietsub'
    try {
      await api.post(`/api/admin-suite/movies/${selectedMovieId}/episodes/`, {
        season: addForm.season,
        number: addForm.number,
        name: addForm.name,
        thumbnail_url: addForm.thumbnail_url,
        outro_start: addForm.outro_start ? parseFloat(addForm.outro_start) : null,
        server_node_id: resolvedNodeId,
        audio_type: resolvedAudioType,
        server_name: addForm.server_name,
        server_kind: addForm.server_kind,
        url: addForm.url,
        hls_url: addForm.hls_url || (addForm.url.includes('.m3u8') ? addForm.url : ''),
        priority: addForm.priority,
      })
      setShowAddModal(false)
      setApiFeedback({ type: 'ok', text: 'Đã thêm tập/nguồn phát mới thành công!' })
      loadEpisodes()
    } catch (err: any) {
      const msg = extractApiError(err)
      setApiFeedback({ type: 'err', text: `Lỗi thêm tập: ${msg}` })
      alert('Lỗi thêm tập: ' + msg)
    }
  }

  // Xử lý lưu metadata tập (Outro)
  const handleSaveMeta = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await api.put(`/api/admin-suite/movies/${selectedMovieId}/episodes/meta/`, {
        season: metaForm.season,
        number: metaForm.number,
        name: metaForm.name,
        thumbnail_url: metaForm.thumbnail_url,
        outro_start: metaForm.outro_start !== '' ? parseFloat(metaForm.outro_start) : null,
      })
      setShowMetaModal(false)
      setApiFeedback({ type: 'ok', text: 'Đã cập nhật metadata tập phim!' })
      loadEpisodes()
    } catch (err: any) {
      const msg = extractApiError(err)
      setApiFeedback({ type: 'err', text: `Lỗi cập nhật metadata: ${msg}` })
      alert('Lỗi cập nhật metadata: ' + msg)
    }
  }

  // Xử lý nhập hàng loạt
  const handleBulkSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!bulkLines.trim()) return
    setBulkSubmitting(true)
    const resolvedNodeId = bulkServerNodeId || defaultServerNodeId || null
    const resolvedAudioType = bulkAudioType || 'Vietsub'
    try {
      const res = await api.post(`/api/admin-suite/movies/${selectedMovieId}/episodes/bulk/`, {
        season: bulkSeason,
        server_node_id: resolvedNodeId,
        audio_type: resolvedAudioType,
        server_name: bulkServerName,
        server_kind: bulkServerKind,
        lines: bulkLines,
      })
      const okMsg = res.data?.detail || 'Nhập hàng loạt thành công!'
      setApiFeedback({ type: 'ok', text: okMsg })
      alert(okMsg)
      setShowBulkModal(false)
      setBulkLines('')
      loadEpisodes()
    } catch (err: any) {
      const msg = extractApiError(err)
      setApiFeedback({ type: 'err', text: `Lỗi nhập hàng loạt: ${msg}` })
      alert('Lỗi: ' + msg)
    } finally {
      setBulkSubmitting(false)
    }
  }

  // Xóa toàn bộ nguồn của 1 tập
  const handleDeleteEpisodeGroup = async (season: number, number: number) => {
    if (!confirm(`Bạn có chắc muốn xóa vĩnh viễn Tập ${number} (Phần ${season}) cùng mọi nguồn phát?`)) return
    try {
      await api.delete(`/api/admin-suite/movies/${selectedMovieId}/episodes/remove/?season=${season}&number=${number}`)
      setApiFeedback({ type: 'ok', text: `Đã xóa Tập ${number} (Phần ${season}).` })
      loadEpisodes()
    } catch (err: any) {
      const msg = extractApiError(err)
      setApiFeedback({ type: 'err', text: `Lỗi xóa tập: ${msg}` })
      alert('Lỗi: ' + msg)
    }
  }

  // Bật/tắt nguồn phát
  const handleToggleSourceActive = async (sourceId: string, currentActive: boolean) => {
    try {
      await api.put(`/api/admin-suite/sources/${sourceId}/`, {
        is_active: !currentActive,
      })
      setApiFeedback({
        type: 'ok',
        text: !currentActive ? 'Đã bật nguồn phát.' : 'Đã tạm tắt nguồn phát.',
      })
      loadEpisodes()
    } catch (e: any) {
      const msg = extractApiError(e)
      setApiFeedback({ type: 'err', text: `Lỗi cập nhật trạng thái nguồn phát: ${msg}` })
      alert('Lỗi cập nhật trạng thái nguồn phát: ' + msg)
    }
  }

  // Xóa 1 nguồn phát đơn lẻ
  const handleDeleteSource = async (sourceId: string) => {
    if (!confirm('Bạn có chắc muốn xóa nguồn phát này?')) return
    try {
      await api.delete(`/api/admin-suite/sources/${sourceId}/delete/`)
      setApiFeedback({ type: 'ok', text: 'Đã xóa nguồn phát thành công.' })
      loadEpisodes()
    } catch (e: any) {
      const msg = extractApiError(e)
      setApiFeedback({ type: 'err', text: `Lỗi xóa nguồn phát: ${msg}` })
      alert('Lỗi xóa nguồn phát: ' + msg)
    }
  }

  // Xử lý tải phụ đề lên (sử dụng api.ts với HttpOnly cookies & auto 401 refresh)
  const handleUploadSubtitle = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!subSourceId) return
    setUploadingSub(true)
    setApiFeedback(null)

    try {
      if (subFile) {
        const formData = new FormData()
        formData.append('file', subFile)
        formData.append('lang', subLang)
        formData.append('label', subLabel)
        formData.append('apply_all', subApplyAll ? '1' : '0')

        await api.post(`/api/admin-suite/sources/${subSourceId}/subtitles/`, formData)
      } else if (subUrl) {
        await api.post(`/api/admin-suite/sources/${subSourceId}/subtitles/`, {
          url: subUrl,
          lang: subLang,
          label: subLabel,
          apply_all: subApplyAll,
        })
      } else {
        alert('Vui lòng chọn file .srt / .vtt hoặc nhập link phụ đề.')
        setUploadingSub(false)
        return
      }

      setApiFeedback({ type: 'ok', text: 'Đã cập nhật phụ đề cho nguồn phát!' })
      setShowSubModal(false)
      setSubFile(null)
      setSubUrl('')
      loadEpisodes()
    } catch (err: any) {
      const msg = extractApiError(err)
      setApiFeedback({ type: 'err', text: `Lỗi tải phụ đề: ${msg}` })
      alert('Lỗi tải phụ đề: ' + msg)
    } finally {
      setUploadingSub(false)
    }
  }

  const activeSeasonData = seasonsData.find((s) => s.season === selectedSeason) || seasonsData[0]
  const episodesList = activeSeasonData?.episodes || []
  const currentMovie = combinedMovieList.find((m) => m._id === selectedMovieId)

  return (
    <div className="space-y-6">
      {apiFeedback && (
        <div
          className={`p-3.5 rounded-xl text-xs font-bold flex items-center justify-between gap-2 border ${
            apiFeedback.type === 'ok'
              ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
              : 'bg-rose-500/15 border-rose-500/40 text-rose-300'
          }`}
        >
          <span>{apiFeedback.text}</span>
          <button
            type="button"
            onClick={() => setApiFeedback(null)}
            className="text-current opacity-70 hover:opacity-100 cursor-pointer"
          >
            ✕
          </button>
        </div>
      )}

      {/* Header & Movie Selector */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="text-xl sm:text-2xl font-black gold-gradient-text flex items-center space-x-2">
              <span>3. Quản Lý Tập Phim & Nguồn Phát</span>
            </h2>
            <span className="px-2.5 py-0.5 rounded-lg bg-emerald-500/15 border border-emerald-500/30 text-emerald-400 font-black text-[10px] uppercase tracking-wider">
              Đa Nguồn Phát (Pluggable Providers)
            </span>
          </div>
          <p className="text-xs sm:text-sm text-gray-400 mt-1">
            Cấu trúc phân cấp Phim → Phần (Season) → Tập → Nguồn phát đa nhà cung cấp (KKPhim, OPhim, NguonC, Custom API, Local/CDN), phụ đề SRT/VTT và mốc chuyển tập (Outro).
          </p>
        </div>

        {/* CHỌN PHIM ĐỂ QUẢN LÝ */}
        <div className="flex flex-col sm:flex-row items-start sm:items-center gap-2">
          <div className="relative">
            <input
              type="text"
              placeholder="🔍 Tìm nhanh trong 30k+ phim..."
              value={movieSearchQuery}
              onChange={(e) => setMovieSearchQuery(e.target.value)}
              className="bg-gray-900 border border-amber-500/40 rounded-xl px-3 py-2 text-xs text-white focus:outline-none w-56 placeholder-gray-500"
            />
            {searchingMovies && (
              <span className="absolute right-2.5 top-2.5 text-[10px] text-amber-400 animate-pulse">Đang tìm...</span>
            )}
            {movieSearchResults.length > 0 && (
              <div className="absolute left-0 top-full mt-1 w-72 max-h-60 overflow-y-auto bg-[#0E1017] border border-amber-500/40 rounded-xl shadow-2xl z-50 divide-y divide-gray-800">
                {movieSearchResults.map((m) => (
                  <button
                    key={m._id}
                    type="button"
                    onClick={() => {
                      setExtraMovies((prev) => [...prev, m])
                      setSelectedMovieId(m._id)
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
            value={selectedMovieId}
            onChange={(e) => setSelectedMovieId(e.target.value)}
            className="bg-gray-900 border border-amber-500/40 rounded-xl px-3.5 py-2 text-xs font-bold text-amber-300 focus:outline-none max-w-xs"
          >
            {combinedMovieList.map((m) => (
              <option key={m._id} value={m._id}>
                {m.name} ({m.isMovie ? 'Phim Lẻ' : 'Phim Bộ'})
              </option>
            ))}
          </select>

          {currentMovie && (
            <a
              href={`/movie/${encodeURIComponent(String(currentMovie.slug || currentMovie._id))}`}
              target="_blank"
              rel="noopener noreferrer"
              className="px-3.5 py-2 rounded-xl bg-blue-600/20 hover:bg-blue-600 border border-blue-500/30 text-blue-300 hover:text-white font-bold text-xs flex items-center space-x-1.5 transition shrink-0 shadow-sm"
              title="Mở trang xem phim thực tế của khách hàng"
            >
              <FaExternalLinkAlt className="text-[11px]" />
              <span className="hidden sm:inline">Xem trực tiếp trên Web khách hàng</span>
              <span className="sm:hidden">Xem web</span>
            </a>
          )}
        </div>
      </div>

      {/* TÙY CHỌN PHẦN (SEASON) & NÚT THAO TÁC */}
      <div className="p-4 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl flex flex-wrap items-center justify-between gap-3">
        {/* Danh sách Season Tabs */}
        <div className="flex items-center space-x-2">
          <span className="text-xs font-bold text-gray-400">Phần (Season):</span>
          {seasonsData.length === 0 ? (
            <span className="text-xs text-gray-500 italic">Chưa có tập phim</span>
          ) : (
            seasonsData.map((s) => (
              <button
                key={s.season}
                type="button"
                onClick={() => setSelectedSeason(s.season)}
                className={`px-3 py-1 rounded-xl text-xs font-black transition ${
                  selectedSeason === s.season
                    ? 'bg-amber-500 text-gray-950 shadow-md'
                    : 'bg-gray-800 text-gray-400 hover:text-white'
                }`}
              >
                Mùa {s.season} ({s.episodes.length} tập)
              </button>
            ))
          )}
        </div>

        {/* Cụm nút Thêm Tập & Nhập Hàng Loạt */}
        <div className="flex items-center space-x-2">
          <button
            type="button"
            onClick={() => {
              setBulkSeason(selectedSeason)
              setBulkServerNodeId((prev) => prev || defaultServerNodeId)
              setBulkAudioType((prev) => prev || 'Vietsub')
              setShowBulkModal(true)
            }}
            className="px-3 py-1.5 rounded-xl bg-gray-800 hover:bg-gray-700 text-amber-400 font-bold text-xs flex items-center space-x-1.5 border border-amber-500/30 transition shadow"
          >
            <FaListOl />
            <span>Nhập Hàng Loạt</span>
          </button>

          <button
            type="button"
            onClick={() => {
              const nextNum = episodesList.length + 1
              setAddForm((prev) => ({
                ...prev,
                season: selectedSeason,
                number: nextNum,
                name: `Tập ${nextNum}`,
                server_node_id: prev.server_node_id || defaultServerNodeId,
                audio_type: prev.audio_type || 'Vietsub',
                url: '',
                hls_url: '',
              }))
              setShowAddModal(true)
            }}
            className="px-3.5 py-1.5 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black text-xs flex items-center space-x-1.5 shadow-lg shadow-amber-500/20 transition"
          >
            <FaPlus />
            <span>Thêm Tập Mới</span>
          </button>
        </div>
      </div>

      {/* DANH SÁCH TẬP & NGUỒN PHÁT */}
      {loadingEpisodes ? (
        <div className="p-12 text-center text-gray-400">Đang tải danh sách tập phim...</div>
      ) : episodesList.length === 0 ? (
        <div className="p-12 text-center text-gray-500 rounded-2xl bg-[#090A10] border border-gray-800">
          Phim này chưa có tập nào. Bạn hãy bấm <strong>"Thêm Tập Mới"</strong> hoặc <strong>"Nhập Hàng Loạt"</strong> ở trên.
        </div>
      ) : (
        <div className="space-y-4">
          {episodesList.map((ep: any) => {
            const hasSkipOutro = ep.outro_start != null && ep.outro_start !== ''
            return (
              <div
                key={ep.key}
                className="p-4 sm:p-5 rounded-2xl bg-[#090A10] border border-gray-800 hover:border-amber-500/30 transition shadow-xl space-y-3"
              >
                {/* Header của tập */}
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-gray-800/80 pb-3">
                  <div className="flex items-center space-x-3">
                    <span className="w-8 h-8 rounded-lg bg-amber-500/20 text-amber-400 font-black text-xs flex items-center justify-center shrink-0 border border-amber-500/30">
                      {ep.number}
                    </span>
                    <div>
                      <h4 className="font-bold text-sm text-white flex items-center space-x-2">
                        <span>{ep.name}</span>
                        {hasSkipOutro && (
                          <span className="px-2 py-0.5 rounded text-[9px] font-bold bg-purple-500/20 text-purple-400 border border-purple-500/30 flex items-center space-x-1">
                            <FaForward className="text-[8px]" />
                            <span>Outro: {ep.outro_start}s</span>
                          </span>
                        )}
                      </h4>
                    </div>
                  </div>

                  <div className="flex items-center space-x-2 self-end sm:self-auto">
                    {/* Sửa Metadata & Outro */}
                    <button
                      type="button"
                      onClick={() => {
                        setMetaForm({
                          season: ep.season,
                          number: ep.number,
                          name: ep.name,
                          thumbnail_url: ep.thumbnail_url || '',
                          outro_start: ep.outro_start != null ? ep.outro_start : '',
                        })
                        setShowMetaModal(true)
                      }}
                      className="px-2.5 py-1 rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-300 font-bold text-xs flex items-center space-x-1 transition"
                    >
                      <FaEdit />
                      <span>Cài Đặt Tập & Outro</span>
                    </button>

                    {/* Thêm Nguồn Cho Tập Này */}
                    <button
                      type="button"
                      onClick={() => {
                        setAddForm((prev) => ({
                          ...prev,
                          season: ep.season,
                          number: ep.number,
                          name: ep.name,
                          server_node_id: prev.server_node_id || defaultServerNodeId,
                          audio_type: prev.audio_type || 'Vietsub',
                          url: '',
                          hls_url: '',
                        }))
                        setShowAddModal(true)
                      }}
                      className="px-2.5 py-1 rounded-lg bg-amber-500/10 hover:bg-amber-500 text-amber-400 hover:text-gray-950 font-bold text-xs flex items-center space-x-1 transition"
                    >
                      <FaPlus />
                      <span>Thêm Nguồn</span>
                    </button>

                    {/* Xóa Tập */}
                    <button
                      type="button"
                      onClick={() => handleDeleteEpisodeGroup(ep.season, ep.number)}
                      className="p-1.5 rounded-lg bg-gray-800 hover:bg-rose-600 text-gray-400 hover:text-white transition text-xs"
                      title="Xóa toàn bộ tập này"
                    >
                      <FaTrash />
                    </button>
                  </div>
                </div>

                {/* DANH SÁCH CÁC NGUỒN PHÁT CỦA TẬP (SERVERS) */}
                <div className="space-y-2">
                  {ep.sources.map((src: any) => {
                    const subs = src.subtitles || []
                    const providerTag = formatProviderTag(src)
                    return (
                      <div
                        key={src._id}
                        className={`p-3 rounded-xl border flex flex-col md:flex-row md:items-center justify-between gap-3 text-xs transition ${
                          src.is_active ? 'bg-gray-900/60 border-gray-800' : 'bg-rose-950/10 border-rose-900/40 opacity-70'
                        }`}
                      >
                        <div className="flex items-center space-x-3">
                          <span className="font-bold text-amber-300 shrink-0">
                            P{src.priority || 1} • {src.server_name}
                          </span>
                          <span className={`text-[10px] px-1.5 py-0.5 rounded uppercase font-bold shrink-0 ${providerTag.className}`}>
                            {providerTag.label}
                          </span>
                          <span className="text-gray-500 truncate max-w-xs md:max-w-md" title={src.url || src.hls_url}>
                            {src.url || src.hls_url}
                          </span>
                        </div>

                        <div className="flex items-center space-x-2 shrink-0 self-end md:self-auto">
                          {/* Phụ đề */}
                          <button
                            type="button"
                            onClick={() => {
                              setSubSourceId(src._id)
                              setCurrentSubs(src.subtitles || [])
                              setShowSubModal(true)
                            }}
                            className="px-2 py-1 rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-300 flex items-center space-x-1"
                            title="Quản lý phụ đề"
                          >
                            <FaClosedCaptioning className="text-amber-400" />
                            <span>Sub ({subs.length})</span>
                          </button>

                          {/* Test phát thử HLS & Embed */}
                          {src.hls_url && (
                            <button
                              type="button"
                              onClick={() => {
                                setForceEmbed(false)
                                setPreviewUrl(src.hls_url)
                              }}
                              className="px-2 py-1 rounded-lg bg-blue-600/20 hover:bg-blue-600 text-blue-400 hover:text-white flex items-center space-x-1"
                              title="Xem thử luồng HLS trực tiếp"
                            >
                              <FaPlay className="text-[10px]" />
                              <span>HLS</span>
                            </button>
                          )}
                          {src.url && (
                            <button
                              type="button"
                              onClick={() => {
                                setForceEmbed(true)
                                setPreviewUrl(src.url)
                              }}
                              className="px-2 py-1 rounded-lg bg-purple-600/20 hover:bg-purple-600 text-purple-300 hover:text-white flex items-center space-x-1"
                              title="Xem thử trình phát nhúng Embed Iframe"
                            >
                              <FaPlay className="text-[10px]" />
                              <span>Embed</span>
                            </button>
                          )}

                          {/* Bật/Tắt nguồn */}
                          <button
                            type="button"
                            onClick={() => handleToggleSourceActive(src._id, src.is_active)}
                            className={`px-2 py-1 rounded-lg font-bold text-[10px] uppercase transition ${
                              src.is_active
                                ? 'bg-emerald-500/20 text-emerald-400 hover:bg-rose-500/20 hover:text-rose-400'
                                : 'bg-rose-500/20 text-rose-400 hover:bg-emerald-500/20 hover:text-emerald-400'
                            }`}
                          >
                            {src.is_active ? 'BẬT' : 'TẮT'}
                          </button>

                          {/* Xóa nguồn */}
                          <button
                            type="button"
                            onClick={() => handleDeleteSource(src._id)}
                            className="p-1.5 rounded-lg bg-gray-800 hover:bg-rose-600 text-gray-400 hover:text-white text-[11px]"
                            title="Xóa nguồn này"
                          >
                            <FaTrash />
                          </button>
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>
            )
          })}
        </div>
      )}

      {/* TRÌNH PHÁT TEST VIDEO PREVIEW (DUAL PLAYER) */}
      {previewUrl && (
        <div className="p-5 rounded-2xl bg-[#090A10] border border-blue-500/30 shadow-2xl space-y-3 animate-fade-in">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="text-xs font-black text-blue-400 flex items-center space-x-2">
              <FaPlay />
              <span>
                {isEmbed
                  ? 'Trình Phát Nhúng Dự Phòng (Embed Player Preview)'
                  : 'Trình Phát Luồng Trực Tiếp HLS/MP4 (Client-First)'}
              </span>
            </h4>
            <div className="flex items-center space-x-2">
              <button
                type="button"
                onClick={() => setForceEmbed(!isEmbed)}
                className="px-2.5 py-1.5 text-xs text-amber-300 hover:text-white bg-amber-500/20 hover:bg-amber-500 border border-amber-500/30 rounded-lg transition font-bold"
              >
                {isEmbed ? 'Chuyển sang luồng HLS' : 'Chuyển sang Embed Iframe'}
              </button>
              {currentMovie && (
                <a
                  href={`/movie/${encodeURIComponent(String(currentMovie.slug || currentMovie._id))}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="px-3 py-1.5 rounded-lg bg-blue-600/20 hover:bg-blue-600 text-blue-300 hover:text-white font-bold text-xs flex items-center space-x-1.5 transition border border-blue-500/30"
                >
                  <FaExternalLinkAlt className="text-[10px]" />
                  <span>Xem trực tiếp trên Web khách hàng</span>
                </a>
              )}
              <button
                type="button"
                onClick={() => {
                  setPreviewUrl('')
                  setForceEmbed(false)
                  setStreamError(null)
                }}
                className="px-2.5 py-1.5 text-xs text-gray-400 hover:text-white bg-gray-800/80 hover:bg-gray-800 rounded-lg transition"
              >
                ✕ Đóng Trình Phát
              </button>
            </div>
          </div>

          {streamError && !isEmbed && (
            <div className="p-3 bg-amber-500/10 border border-amber-500/30 text-amber-300 text-xs rounded-xl flex items-center justify-between">
              <span>⚠️ {streamError}</span>
              <button
                type="button"
                onClick={() => setForceEmbed(true)}
                className="px-3 py-1 bg-amber-500 hover:bg-amber-400 text-black font-bold rounded-lg transition text-xs ml-2 shrink-0"
              >
                Chuyển sang Embed ngay
              </button>
            </div>
          )}

          <div className="w-full aspect-video bg-black rounded-xl overflow-hidden shadow-2xl relative">
            {isEmbed ? (
              (() => {
                const safeEmbedUrl = getSafeHttpsEmbedUrl(previewUrl)
                return safeEmbedUrl ? (
                  <iframe
                    src={safeEmbedUrl}
                    className="w-full aspect-video rounded-xl border border-blue-500/30"
                    allowFullScreen
                    allow="autoplay; encrypted-media"
                    sandbox="allow-scripts allow-forms"
                    referrerPolicy="strict-origin-when-cross-origin"
                    title="Preview Embed Player"
                  />
                ) : (
                  <div className="flex items-center justify-center h-full text-rose-400 text-xs p-4 text-center">
                    ⚠️ Đường dẫn Embed không an toàn hoặc chưa dùng giao thức HTTPS (chỉ chấp nhận https://).
                  </div>
                )
              })()
            ) : (
              <video
                ref={videoRef}
                controls
                playsInline
                className="w-full h-full object-contain"
              />
            )}
          </div>
          <div className="flex items-center justify-between text-[11px] text-gray-500">
            <span className="truncate max-w-xl">
              Nguồn phát:{' '}
              <span className="text-gray-400 font-mono">
                {previewUrl}
              </span>
            </span>
            <span className="shrink-0 px-2 py-0.5 rounded bg-blue-500/10 text-blue-400 font-mono text-[10px]">
              {isEmbed ? 'EMBED IFRAME' : previewUrl.toLowerCase().includes('.m3u8') ? 'HLS DIRECT' : 'MP4 DIRECT'}
            </span>
          </div>
        </div>
      )}

      {/* MODAL THÊM TẬP / THÊM NGUỒN */}
      {showAddModal && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/40 rounded-2xl w-full max-w-lg p-6 shadow-2xl space-y-4 text-gray-200">
            <div className="flex items-center justify-between border-b border-gray-800 pb-3">
              <h4 className="text-base font-black gold-gradient-text">
                Thêm Tập Phim / Nguồn Phát
              </h4>
              <button onClick={() => setShowAddModal(false)} className="text-gray-400 hover:text-white">✕</button>
            </div>

            <form onSubmit={handleCreateEpisode} className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-gray-400 mb-1">Mùa (Season)</label>
                  <input
                    type="number"
                    value={addForm.season}
                    onChange={(e) => setAddForm({ ...addForm, season: parseInt(e.target.value) || 1 })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  />
                </div>
                <div>
                  <label className="block text-gray-400 mb-1">Số Tập (Number)</label>
                  <input
                    type="number"
                    value={addForm.number}
                    onChange={(e) => setAddForm({ ...addForm, number: parseInt(e.target.value) || 1 })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  />
                </div>
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Tên Tập</label>
                <input
                  type="text"
                  value={addForm.name}
                  onChange={(e) => setAddForm({ ...addForm, name: e.target.value })}
                  placeholder="Tập 1 - Khởi Đầu"
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-gray-400 mb-1">Máy Chủ Đích (ServerNode) *</label>
                  <select
                    value={addForm.server_node_id || defaultServerNodeId}
                    onChange={(e) => setAddForm({ ...addForm, server_node_id: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  >
                    {serverNodes.length === 0 && (
                      <option value="">Mặc định (Server chính)</option>
                    )}
                    {serverNodes.map((node: any) => {
                      const nid = String(node._id || node.id || '')
                      return (
                        <option key={nid} value={nid}>
                          {node.name} {node.display_badge ? `[${node.display_badge}]` : ''} {node.is_active === false ? '(Đang tắt)' : ''}
                        </option>
                      )
                    })}
                  </select>
                </div>
                <div>
                  <label className="block text-gray-400 mb-1">Bản Âm Thanh (Audio Type) *</label>
                  <select
                    value={addForm.audio_type}
                    onChange={(e) => setAddForm({ ...addForm, audio_type: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  >
                    <option value="Vietsub">Vietsub</option>
                    <option value="Thuyết Minh">Thuyết Minh</option>
                    <option value="Lồng Tiếng">Lồng Tiếng</option>
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-gray-400 mb-1">Tên Máy Chủ (Server Name)</label>
                  <input
                    type="text"
                    value={addForm.server_name}
                    onChange={(e) => setAddForm({ ...addForm, server_name: e.target.value })}
                    placeholder="Vietsub #1"
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  />
                </div>
                <div>
                  <label className="block text-gray-400 mb-1">Loại Nguồn</label>
                  <select
                    value={addForm.server_kind}
                    onChange={(e) => setAddForm({ ...addForm, server_kind: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  >
                    <option value="vip">Máy Chủ Chính (VIP)</option>
                    <option value="hls">HLS Direct (.m3u8)</option>
                    <option value="embed">Máy Chủ Dự Phòng (Embed)</option>
                    <option value="mp4">Video Trực Tiếp (MP4)</option>
                    <option value="cdn">CDN Tự Host</option>
                    <option value="local">Local Storage</option>
                    <option value="kkphim">KKPhim</option>
                    <option value="ophim">OPhim</option>
                    <option value="nguonc">NguonC</option>
                    <option value="generic_json">API JSON Tùy chỉnh</option>
                  </select>
                </div>
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Đường Dẫn Luồng Video (Link phát phim) *</label>
                <input
                  type="text"
                  required
                  value={addForm.url}
                  onChange={(e) => setAddForm({ ...addForm, url: e.target.value })}
                  placeholder="https://...m3u8 hoặc https://player..."
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white font-mono"
                />
              </div>

              <div className="flex items-center justify-end space-x-2 pt-3">
                <button
                  type="button"
                  onClick={() => setShowAddModal(false)}
                  className="px-4 py-2 bg-gray-800 hover:bg-gray-700 rounded-xl font-bold"
                >
                  Hủy
                </button>
                <button
                  type="submit"
                  className="px-5 py-2 bg-amber-500 hover:bg-amber-400 text-gray-950 font-black rounded-xl"
                >
                  Lưu Tập Mới
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL CÀI ĐẶT METADATA TẬP (OUTRO) */}
      {showMetaModal && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/40 rounded-2xl w-full max-w-md p-6 shadow-2xl space-y-4 text-gray-200">
            <div className="flex items-center justify-between border-b border-gray-800 pb-3">
              <h4 className="text-base font-black text-amber-400">
                Cài Đặt Metadata Tập & Chuyển Tập (Outro)
              </h4>
              <button onClick={() => setShowMetaModal(false)} className="text-gray-400 hover:text-white">✕</button>
            </div>

            <form onSubmit={handleSaveMeta} className="space-y-3 text-xs">
              <div>
                <label className="block text-gray-400 mb-1">Tên Tập</label>
                <input
                  type="text"
                  value={metaForm.name}
                  onChange={(e) => setMetaForm({ ...metaForm, name: e.target.value })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Ảnh Bìa Tập (Thumbnail URL)</label>
                <input
                  type="text"
                  value={metaForm.thumbnail_url}
                  onChange={(e) => setMetaForm({ ...metaForm, thumbnail_url: e.target.value })}
                  placeholder="https://..."
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Outro Bắt Đầu (Giây - Hiện nút chuyển tập)</label>
                <input
                  type="number"
                  value={metaForm.outro_start}
                  onChange={(e) => setMetaForm({ ...metaForm, outro_start: e.target.value })}
                  placeholder="2400"
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>

              <div className="flex items-center justify-end space-x-2 pt-3">
                <button
                  type="button"
                  onClick={() => setShowMetaModal(false)}
                  className="px-4 py-2 bg-gray-800 hover:bg-gray-700 rounded-xl font-bold"
                >
                  Hủy
                </button>
                <button
                  type="submit"
                  className="px-5 py-2 bg-amber-500 hover:bg-amber-400 text-gray-950 font-black rounded-xl"
                >
                  Cập Nhật Mốc Thời Gian
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL NHẬP HÀNG LOẠT (BULK ADD) */}
      {showBulkModal && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/40 rounded-2xl w-full max-w-lg p-6 shadow-2xl space-y-4 text-gray-200">
            <div className="flex items-center justify-between border-b border-gray-800 pb-3">
              <h4 className="text-base font-black gold-gradient-text">
                Nhập Danh Sách Tập Phim Hàng Loạt
              </h4>
              <button onClick={() => setShowBulkModal(false)} className="text-gray-400 hover:text-white">✕</button>
            </div>

            <form onSubmit={handleBulkSubmit} className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-gray-400 mb-1">Máy Chủ Đích (ServerNode) *</label>
                  <select
                    value={bulkServerNodeId || defaultServerNodeId}
                    onChange={(e) => setBulkServerNodeId(e.target.value)}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  >
                    {serverNodes.length === 0 && (
                      <option value="">Mặc định (Server chính)</option>
                    )}
                    {serverNodes.map((node: any) => {
                      const nid = String(node._id || node.id || '')
                      return (
                        <option key={nid} value={nid}>
                          {node.name} {node.display_badge ? `[${node.display_badge}]` : ''} {node.is_active === false ? '(Đang tắt)' : ''}
                        </option>
                      )
                    })}
                  </select>
                </div>
                <div>
                  <label className="block text-gray-400 mb-1">Bản Âm Thanh (Audio Type) *</label>
                  <select
                    value={bulkAudioType}
                    onChange={(e) => setBulkAudioType(e.target.value)}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  >
                    <option value="Vietsub">Vietsub</option>
                    <option value="Thuyết Minh">Thuyết Minh</option>
                    <option value="Lồng Tiếng">Lồng Tiếng</option>
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-3 gap-3">
                <div>
                  <label className="block text-gray-400 mb-1">Mùa (Season)</label>
                  <input
                    type="number"
                    value={bulkSeason}
                    onChange={(e) => setBulkSeason(parseInt(e.target.value) || 1)}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  />
                </div>
                <div className="col-span-2">
                  <label className="block text-gray-400 mb-1">Tên Máy Chủ</label>
                  <input
                    type="text"
                    value={bulkServerName}
                    onChange={(e) => setBulkServerName(e.target.value)}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  />
                </div>
              </div>

              <div>
                <label className="block text-gray-400 mb-1">
                  Danh Sách Tập (Mỗi dòng 1 tập: <strong>Số_tập|URL</strong> hoặc <strong>Tên_tập|URL</strong>)
                </label>
                <textarea
                  rows={8}
                  required
                  value={bulkLines}
                  onChange={(e) => setBulkLines(e.target.value)}
                  placeholder={`1|https://cdn.example.com/tap1/index.m3u8\n2|https://cdn.example.com/tap2/index.m3u8\n3|https://cdn.example.com/tap3/index.m3u8`}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl p-3 text-white font-mono text-[11px] focus:border-amber-500 focus:outline-none"
                />
              </div>

              <div className="flex items-center justify-end space-x-2 pt-3">
                <button
                  type="button"
                  onClick={() => setShowBulkModal(false)}
                  className="px-4 py-2 bg-gray-800 hover:bg-gray-700 rounded-xl font-bold"
                >
                  Hủy
                </button>
                <button
                  type="submit"
                  disabled={bulkSubmitting}
                  className="px-5 py-2 bg-amber-500 hover:bg-amber-400 text-gray-950 font-black rounded-xl"
                >
                  {bulkSubmitting ? 'Đang Nhập...' : 'Nhập Hàng Loạt'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL TẢI PHỤ ĐỀ (.SRT / .VTT) */}
      {showSubModal && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/40 rounded-2xl w-full max-w-md p-6 shadow-2xl space-y-4 text-gray-200">
            <div className="flex items-center justify-between border-b border-gray-800 pb-3">
              <h4 className="text-base font-black text-amber-400 flex items-center space-x-2">
                <FaClosedCaptioning />
                <span>Quản Lý Phụ Đề Cho Nguồn Phát</span>
              </h4>
              <button onClick={() => setShowSubModal(false)} className="text-gray-400 hover:text-white">✕</button>
            </div>

            {/* Danh sách phụ đề hiện tại */}
            {currentSubs.length > 0 ? (
              <div className="space-y-2 pb-3 border-b border-gray-800/80">
                <div className="text-[11px] font-bold text-gray-400 uppercase tracking-wider">
                  Phụ đề đang gắn ({currentSubs.length}):
                </div>
                <div className="space-y-1.5 max-h-36 overflow-y-auto pr-1">
                  {currentSubs.map((sub: any, idx: number) => (
                    <div
                      key={idx}
                      className="p-2 rounded-xl bg-gray-950 border border-gray-800 flex items-center justify-between text-xs hover:border-gray-700 transition"
                    >
                      <div className="truncate mr-2">
                        <span className="font-bold text-amber-400">
                          [{sub.lang || 'vi'}] {sub.label || 'Phụ đề'}
                        </span>
                        <span className="text-gray-500 text-[10px] block truncate font-mono" title={sub.url}>
                          {sub.url}
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={() => handleDeleteSubtitle(sub.url)}
                        className="p-1.5 rounded-lg text-rose-400 hover:text-rose-300 hover:bg-rose-500/10 transition shrink-0"
                        title="Xóa phụ đề này"
                      >
                        <FaTrash className="text-xs" />
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              <div className="text-[11px] text-gray-500 italic pb-2">
                Chưa có phụ đề nào được gắn cho nguồn phát này.
              </div>
            )}

            <div className="text-[11px] font-bold text-gray-300 uppercase tracking-wider pt-1">
              + Thêm Phụ Đề Mới:
            </div>

            <form onSubmit={handleUploadSubtitle} className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-gray-400 mb-1">Mã Ngôn Ngữ</label>
                  <select
                    value={subLang}
                    onChange={(e) => setSubLang(e.target.value)}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  >
                    <option value="vi">vi (Tiếng Việt)</option>
                    <option value="en">en (English)</option>
                    <option value="zh">zh (Trung Quốc)</option>
                    <option value="ko">ko (Hàn Quốc)</option>
                  </select>
                </div>
                <div>
                  <label className="block text-gray-400 mb-1">Nhãn Hiển Thị</label>
                  <input
                    type="text"
                    value={subLabel}
                    onChange={(e) => setSubLabel(e.target.value)}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  />
                </div>
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Tải Lên Tệp (.srt hoặc .vtt - Tự động đổi sang WebVTT)</label>
                <input
                  type="file"
                  accept=".srt,.vtt"
                  onChange={(e) => setSubFile(e.target.files?.[0] || null)}
                  className="w-full text-xs text-gray-400 file:mr-3 file:py-1.5 file:px-3 file:rounded-xl file:border-0 file:bg-gray-800 file:text-amber-400 hover:file:bg-gray-700"
                />
              </div>

              <div>
                <label className="block text-gray-400 mb-1">HOẶC Đường Dẫn Phụ Đề Trực Tuyến (.vtt)</label>
                <input
                  type="text"
                  value={subUrl}
                  onChange={(e) => setSubUrl(e.target.value)}
                  placeholder="https://..."
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>

              <div className="flex items-center space-x-2 pt-1">
                <input
                  type="checkbox"
                  id="sub_all"
                  checked={subApplyAll}
                  onChange={(e) => setSubApplyAll(e.target.checked)}
                  className="rounded border-gray-700 text-amber-500 focus:ring-0"
                />
                <label htmlFor="sub_all" className="text-gray-300 font-bold cursor-pointer">
                  Áp dụng phụ đề này cho toàn bộ các nguồn phát của tập này
                </label>
              </div>

              <div className="flex items-center justify-end space-x-2 pt-3 border-t border-gray-800">
                <button
                  type="button"
                  onClick={() => setShowSubModal(false)}
                  className="px-4 py-2 bg-gray-800 hover:bg-gray-700 rounded-xl font-bold"
                >
                  Hủy
                </button>
                <button
                  type="submit"
                  disabled={uploadingSub}
                  className="px-5 py-2 bg-amber-500 hover:bg-amber-400 text-gray-950 font-black rounded-xl"
                >
                  {uploadingSub ? 'Đang Tải...' : 'Lưu Phụ Đề'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}

export default SourcesModule
