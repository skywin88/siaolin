import React, { useState, useEffect } from 'react'
import api, { extractApiError } from 'utils/api'
import { cdnAssetUrl, cdnImageUrl } from 'lib/cdn'
import { AdminPagination } from './AdminPagination'
import {
  FaPlus,
  FaSearch,
  FaEdit,
  FaTrash,
  FaFilm,
  FaTv,
  FaTimes,
  FaCheck,
  FaLock,
  FaUnlock,
  FaSyncAlt,
  FaCloudDownloadAlt,
  FaTag,
  FaCalendarAlt,
  FaClock,
  FaExternalLinkAlt,
  FaCopy,
  FaUpload,
  FaSpinner,
} from 'react-icons/fa'

const STANDARD_LABELS = ['FHD', 'HD', '4K', 'CAM', 'Vietsub', 'Thuyết minh', 'Lồng tiếng']
const AGE_RATINGS = [
  { value: 'P', label: 'P - Mọi lứa tuổi' },
  { value: 'K', label: 'K - Dưới 13 tuổi có giám hộ' },
  { value: 'T13', label: 'T13 - Khán giả từ 13 tuổi' },
  { value: 'T16', label: 'T16 - Khán giả từ 16 tuổi' },
  { value: 'T18', label: 'T18 - Khán giả từ 18 tuổi' },
]
const WEEKDAYS = [
  { id: 0, label: 'Thứ 2' },
  { id: 1, label: 'Thứ 3' },
  { id: 2, label: 'Thứ 4' },
  { id: 3, label: 'Thứ 5' },
  { id: 4, label: 'Thứ 6' },
  { id: 5, label: 'Thứ 7' },
  { id: 6, label: 'Chủ nhật' },
]

interface MoviesModuleProps {
  movies?: any[]
  onRefresh?: () => void
}

export const MoviesModule: React.FC<MoviesModuleProps> = ({ movies: initialMovies = [], onRefresh }) => {
  const [filterType, setFilterType] = useState<'all' | 'single' | 'series'>('all')
  const [statusFilter, setStatusFilter] = useState('')
  const [searchTerm, setSearchTerm] = useState('')
  const [movies, setMovies] = useState<any[]>(() => (Array.isArray(initialMovies) ? initialMovies : []))
  const [error, setError] = useState<string | null>(null)
  const [currentPage, setCurrentPage] = useState(1)
  const [totalPages, setTotalPages] = useState(1)
  const [totalCount, setTotalCount] = useState(() => (Array.isArray(initialMovies) ? initialMovies.length : 0))
  const [counts, setCounts] = useState({ all: 0, single: 0, series: 0 })
  const [loading, setLoading] = useState(false)

  // Khởi tạo hiển thị ngay khi props.movies có dữ liệu, tránh màn hình trắng / 0 phim
  useEffect(() => {
    if (initialMovies && initialMovies.length > 0 && movies.length === 0) {
      setMovies(initialMovies)
      setTotalCount((prev) => (prev > 0 ? prev : initialMovies.length))
    }
  }, [initialMovies])

  // Bulk actions selection
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [bulkAction, setBulkAction] = useState('')
  const [bulkVal, setBulkVal] = useState('')

  // Modal Thêm / Sửa phim
  const [isModalOpen, setIsModalOpen] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [formData, setFormData] = useState<any>({
    name: '',
    origin_name: '',
    slug: '',
    year: 2026,
    times: 120,
    country: 'Âu Mỹ',
    age_rating: 'T16',
    status: 'completed',
    isMovie: true,
    poster_url: '',
    thumb_url: '',
    backdrop_url: '',
    trailer_url: '',
    labels: ['FHD', 'Vietsub'],
    quality_status: 'Full HD',
    description: '',
    genres: 'Hành Động, Phiêu Lưu',
    director: 'Đang cập nhật',
    actors: '',
    schedule_weekdays: [],
    schedule_time: '20:00',
    schedule_note: '',
    total_episodes: 0,
    tmdb_id: '',
    imdb_id: '',
    lock_metadata: false,
    seo_title: '',
    seo_description: '',
  })
  const [savingMovie, setSavingMovie] = useState(false)
  const [uploadingPoster, setUploadingPoster] = useState(false)
  const [uploadingBackdrop, setUploadingBackdrop] = useState(false)
  const [copyMsg, setCopyMsg] = useState<string | null>(null)

  const handleUploadImageFile = async (
    e: React.ChangeEvent<HTMLInputElement>,
    targetField: 'poster_url' | 'backdrop_url'
  ) => {
    const file = e.target.files?.[0]
    if (!file) return

    if (file.size > 15 * 1024 * 1024) {
      alert('Dung lượng ảnh tối đa là 15MB.')
      return
    }

    const isPoster = targetField === 'poster_url'
    if (isPoster) setUploadingPoster(true)
    else setUploadingBackdrop(true)

    try {
      const fd = new FormData()
      fd.append('file', file)
      const res = await api.post('/api/admin-suite/media/upload-image/', fd)
      if (res.data?.url) {
        setFormData((prev: any) => ({ ...prev, [targetField]: res.data.url }))
      }
    } catch (err: any) {
      alert('Lỗi tải ảnh: ' + (err.detail || err.message))
    } finally {
      if (isPoster) setUploadingPoster(false)
      else setUploadingBackdrop(false)
      e.target.value = ''
    }
  }

  const handleCopyMovieLink = async (m: any) => {
    const url = `${window.location.origin}/movie/${encodeURIComponent(String(m.slug || m._id))}`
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
      setCopyMsg(`Đã sao chép liên kết phim "${m.name}"`)
      setTimeout(() => setCopyMsg(null), 3000)
    }
  }

  // TMDB Sync Modal
  const [showTmdbModal, setShowTmdbModal] = useState(false)
  const [tmdbQuery, setTmdbQuery] = useState('')
  const [tmdbSearchResults, setTmdbSearchResults] = useState<any[]>([])
  const [searchingTmdb, setSearchingTmdb] = useState(false)
  const [fetchingTmdb, setFetchingTmdb] = useState(false)

  // Load danh sách phim từ backend
  const loadMovies = async (page = currentPage, type = filterType, q = searchTerm, st = statusFilter) => {
    setLoading(true)
    setError(null)
    try {
      const res = await api.get(
        `/api/admin-suite/movies/?page=${page}&page_size=25&type=${type}&q=${encodeURIComponent(q)}&status=${st}`
      )
      const data = res.data || {}
      setMovies(data.results || [])
      setTotalPages(data.pages || 1)
      setTotalCount(data.total || 0)
      if (data.counts) setCounts(data.counts)
    } catch (err: any) {
      const errorMsg =
        extractApiError(err) ||
        (err?.status === 401
          ? 'Phiên làm việc quản trị đã hết hạn hoặc không có quyền truy cập.'
          : 'Không thể kết nối đến máy chủ Backend lấy danh sách phim. Vui lòng kiểm tra lại mạng hoặc thử lại!')
      setError(errorMsg)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    const timer = setTimeout(() => {
      setSelectedIds([])
      loadMovies(1, filterType, searchTerm, statusFilter)
      setCurrentPage(1)
    }, 250)
    return () => clearTimeout(timer)
  }, [searchTerm, filterType, statusFilter])

  // Mở form tạo phim
  const handleOpenCreate = () => {
    setEditingId(null)
    setFormData({
      name: '',
      origin_name: '',
      slug: '',
      year: 2026,
      times: 120,
      country: 'Âu Mỹ',
      age_rating: 'T16',
      status: 'completed',
      isMovie: true,
      poster_url: '',
      thumb_url: '',
      backdrop_url: '',
      trailer_url: '',
      labels: ['FHD', 'Vietsub'],
      quality_status: 'Full HD',
      description: '',
      genres: 'Hành Động, Phiêu Lưu',
      director: 'Đang cập nhật',
      actors: '',
      schedule_weekdays: [],
      schedule_time: '20:00',
      schedule_note: '',
      total_episodes: 0,
      tmdb_id: '',
      imdb_id: '',
      lock_metadata: false,
      seo_title: '',
      seo_description: '',
    })
    setIsModalOpen(true)
  }

  // Mở form sửa phim
  const handleOpenEdit = async (m: any) => {
    setEditingId(m._id)
    try {
      const res = await api.get(`/api/admin-suite/movies/${m._id}/`)
      const d = res.data
      const rawActors = d.actors || []
      const actorsStr = Array.isArray(rawActors)
        ? rawActors.map((a: any) => (typeof a === 'string' ? a : a.name)).filter(Boolean).join(', ')
        : (typeof rawActors === 'string' ? rawActors : '')

      setFormData({
        name: d.name || '',
        origin_name: d.origin_name || '',
        slug: d.slug || '',
        year: d.year || 2026,
        times: d.times || 120,
        country: d.country || 'Âu Mỹ',
        age_rating: d.age_rating || 'T16',
        status: d.status || 'completed',
        isMovie: d.isMovie ?? true,
        poster_url: d.poster_url || '',
        thumb_url: d.thumb_url || '',
        backdrop_url: d.backdrop_url || '',
        trailer_url: d.trailer_url || '',
        labels: d.labels || ['FHD', 'Vietsub'],
        quality_status: d.quality_status || 'Full HD',
        description: d.description || '',
        genres: d.genres || '',
        director: d.director || '',
        actors: actorsStr,
        schedule_weekdays: d.schedule_weekdays || [],
        schedule_time: d.schedule_time || '',
        schedule_note: d.schedule_note || '',
        total_episodes: d.total_episodes || 0,
        tmdb_id: d.tmdb_id || '',
        imdb_id: d.imdb_id || '',
        lock_metadata: Boolean(d.lock_metadata),
        seo_title: d.seo_title || '',
        seo_description: d.seo_description || '',
      })
      setIsModalOpen(true)
    } catch (e) {
      alert('Không thể tải chi tiết phim.')
    }
  }

  // Lưu phim
  const handleSaveMovie = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!formData.name.trim()) {
      alert('Vui lòng nhập tên phim.')
      return
    }

    setSavingMovie(true)
    try {
      const payload = { ...formData, actor_names: formData.actors }
      if (editingId) {
        await api.put(`/api/admin-suite/movies/${editingId}/update/`, payload)
      } else {
        await api.post('/api/admin-suite/movies/create/', payload)
      }
      setIsModalOpen(false)
      loadMovies(currentPage)
      if (onRefresh) onRefresh()
    } catch (err: any) {
      alert('Lỗi lưu phim: ' + (err.detail || err.message))
    } finally {
      setSavingMovie(false)
    }
  }

  // Xóa 1 phim
  const handleDeleteMovie = async (id: string, name: string) => {
    if (!confirm(`Bạn có chắc chắn muốn xóa vĩnh viễn phim "${name}" cùng toàn bộ tập phim liên quan không?`)) {
      return
    }
    try {
      await api.delete(`/api/admin-suite/movies/${id}/delete/`)
      loadMovies(currentPage)
      if (onRefresh) onRefresh()
    } catch (err: any) {
      alert('Lỗi xóa phim: ' + (err.detail || err.message))
    }
  }

  // Thao tác hàng loạt
  const handleApplyBulk = async () => {
    if (selectedIds.length === 0) {
      alert('Chưa chọn phim nào!')
      return
    }
    if (!bulkAction) {
      alert('Vui lòng chọn hành động!')
      return
    }
    if (bulkAction === 'delete') {
      if (!confirm(`Bạn có chắc chắn muốn xóa vĩnh viễn ${selectedIds.length} bộ phim đã chọn?`)) return
    }

    try {
      const res = await api.post('/api/admin-suite/movies/bulk/', {
        ids: selectedIds,
        action: bulkAction,
        value: bulkVal,
      })
      alert(res.data?.detail || 'Thao tác thành công!')
      setSelectedIds([])
      setBulkAction('')
      loadMovies(currentPage)
      if (onRefresh) onRefresh()
    } catch (err: any) {
      alert('Lỗi: ' + (err.detail || err.message))
    }
  }

  // Toggle label trong form
  const toggleLabel = (label: string) => {
    setFormData((prev: any) => {
      const current = prev.labels || []
      const next = current.includes(label) ? current.filter((l: string) => l !== label) : [...current, label]
      return { ...prev, labels: next }
    })
  }

  // Toggle ngày chiếu trong form
  const toggleWeekday = (dayId: number) => {
    setFormData((prev: any) => {
      const current = prev.schedule_weekdays || []
      const next = current.includes(dayId) ? current.filter((d: number) => d !== dayId) : [...current, dayId]
      return { ...prev, schedule_weekdays: next }
    })
  }

  // Tìm kiếm TMDB
  const handleSearchTmdb = async () => {
    if (!tmdbQuery.trim()) return
    setSearchingTmdb(true)
    try {
      const mediaType = formData.isMovie ? 'movie' : 'tv'
      const res = await api.get(`/api/admin-suite/tmdb/search/?q=${encodeURIComponent(tmdbQuery)}&type=${mediaType}`)
      setTmdbSearchResults(Array.isArray(res.data) ? res.data : [])
    } catch (err: any) {
      alert('Lỗi tìm TMDB: ' + (err.detail || err.message))
    } finally {
      setSearchingTmdb(false)
    }
  }

  // Chọn phim từ TMDB để tự động điền form
  const handleApplyTmdbItem = async (tmdbId: string) => {
    setFetchingTmdb(true)
    try {
      const mediaType = formData.isMovie ? 'movie' : 'tv'
      const res = await api.post('/api/admin-suite/tmdb/fetch/', {
        tmdb_id: tmdbId,
        type: mediaType,
      })
      const d = res.data
      setFormData((prev: any) => ({
        ...prev,
        name: d.name || prev.name,
        origin_name: d.origin_name || prev.origin_name,
        description: d.description || prev.description,
        year: d.year || prev.year,
        times: d.times || prev.times,
        country: d.country || prev.country,
        poster_url: d.poster_url || prev.poster_url,
        backdrop_url: d.backdrop_url || prev.backdrop_url,
        trailer_url: d.trailer_url || prev.trailer_url,
        genres: Array.isArray(d.genres) ? d.genres.join(', ') : prev.genres,
        director: Array.isArray(d.directors) && d.directors.length ? d.directors.join(', ') : prev.director,
        actors: Array.isArray(d.actors)
          ? d.actors.map((a: any) => (typeof a === 'string' ? a : a.name)).filter(Boolean).join(', ')
          : (d.actors || prev.actors || ''),
        tmdb_id: d.tmdb_id || prev.tmdb_id,
        imdb_id: d.imdb_id || prev.imdb_id,
        total_episodes: d.total_episodes || prev.total_episodes,
      }))
      setShowTmdbModal(false)
    } catch (err: any) {
      alert('Lỗi lấy metadata TMDB: ' + (err.detail || err.message))
    } finally {
      setFetchingTmdb(false)
    }
  }

  return (
    <div className="space-y-6">
      {/* Title & Actions */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl sm:text-2xl font-black gold-gradient-text flex items-center space-x-2">
            <span>2. Quản Lý Kho Phim (Movies & Series)</span>
          </h2>
          <p className="text-xs sm:text-sm text-gray-400 mt-1">
            Quản lý toàn bộ phim lẻ, phim bộ, đồng bộ tự động TMDB/IMDb, nhãn chất lượng và lịch phát sóng.
          </p>
        </div>

        <button
          type="button"
          onClick={handleOpenCreate}
          className="px-4 py-2.5 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black text-xs flex items-center space-x-2 shadow-lg shadow-amber-500/20 transition self-start sm:self-auto"
        >
          <FaPlus />
          <span>Thêm Phim Mới</span>
        </button>
      </div>

      {copyMsg && (
        <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-xs font-bold rounded-xl animate-fade-in flex items-center justify-between">
          <span>{copyMsg}</span>
          <button onClick={() => setCopyMsg(null)} className="text-gray-400 hover:text-white">✕</button>
        </div>
      )}

      {/* TABS & BỘ LỌC */}
      <div className="p-4 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          {/* Tabs: Tất cả / Phim lẻ / Phim bộ */}
          <div className="flex items-center space-x-1.5 p-1 bg-gray-900 rounded-xl border border-gray-800 text-xs">
            <button
              type="button"
              onClick={() => setFilterType('all')}
              className={`px-3 py-1.5 rounded-lg font-bold transition flex items-center space-x-1.5 ${
                filterType === 'all' ? 'bg-amber-500 text-gray-950 shadow' : 'text-gray-400 hover:text-white'
              }`}
            >
              <span>Tất cả</span>
              <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-black/40 text-current">{counts.all}</span>
            </button>
            <button
              type="button"
              onClick={() => setFilterType('single')}
              className={`px-3 py-1.5 rounded-lg font-bold transition flex items-center space-x-1.5 ${
                filterType === 'single' ? 'bg-amber-500 text-gray-950 shadow' : 'text-gray-400 hover:text-white'
              }`}
            >
              <FaFilm className="text-[11px]" />
              <span>Phim Lẻ</span>
              <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-black/40 text-current">{counts.single}</span>
            </button>
            <button
              type="button"
              onClick={() => setFilterType('series')}
              className={`px-3 py-1.5 rounded-lg font-bold transition flex items-center space-x-1.5 ${
                filterType === 'series' ? 'bg-amber-500 text-gray-950 shadow' : 'text-gray-400 hover:text-white'
              }`}
            >
              <FaTv className="text-[11px]" />
              <span>Phim Bộ</span>
              <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-black/40 text-current">{counts.series}</span>
            </button>
          </div>

          {/* Lọc Trạng Thái */}
          <div className="flex items-center space-x-2">
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="bg-gray-900 border border-gray-800 rounded-xl px-3 py-1.5 text-xs text-gray-200 focus:border-amber-500 focus:outline-none"
            >
              <option value="">-- Mọi trạng thái --</option>
              <option value="ongoing">Đang chiếu</option>
              <option value="completed">Đã hoàn tất</option>
              <option value="upcoming">Sắp chiếu</option>
            </select>
          </div>
        </div>

        {/* Ô Tìm Kiếm & Bulk Action Bar */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-2 border-t border-gray-800">
          <div className="relative flex-1 max-w-md">
            <FaSearch className="absolute left-3.5 top-1/2 -translate-y-1/2 text-gray-500 text-xs" />
            <input
              type="text"
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              placeholder="Tìm theo tên phim, tên gốc, slug..."
              className="w-full pl-9 pr-4 py-2 bg-gray-900/90 border border-gray-800 rounded-xl text-xs text-gray-200 placeholder-gray-500 focus:border-amber-500 focus:outline-none transition"
            />
          </div>

          {/* Cụm thao tác hàng loạt */}
          {selectedIds.length > 0 && (
            <div className="flex items-center space-x-2 bg-amber-500/10 border border-amber-500/30 rounded-xl px-3 py-1.5 text-xs text-amber-300">
              <span className="font-bold">Đã chọn {selectedIds.length} phim:</span>
              <select
                value={bulkAction}
                onChange={(e) => setBulkAction(e.target.value)}
                className="bg-gray-900 border border-gray-700 rounded-lg px-2 py-1 text-xs text-white"
              >
                <option value="">-- Chọn hành động --</option>
                <option value="delete">Xóa vĩnh viễn</option>
                <option value="lock">Khóa bảo vệ Metadata</option>
                <option value="unlock">Mở khóa Metadata</option>
                <option value="set_status">Đổi trạng thái...</option>
                <option value="add_label">Gắn thêm nhãn...</option>
              </select>

              {bulkAction === 'set_status' && (
                <select
                  value={bulkVal}
                  onChange={(e) => setBulkVal(e.target.value)}
                  className="bg-gray-900 border border-gray-700 rounded-lg px-2 py-1 text-xs text-white"
                >
                  <option value="">-- Chọn --</option>
                  <option value="ongoing">Đang chiếu</option>
                  <option value="completed">Đã hoàn tất</option>
                  <option value="upcoming">Sắp chiếu</option>
                </select>
              )}

              {bulkAction === 'add_label' && (
                <select
                  value={bulkVal}
                  onChange={(e) => setBulkVal(e.target.value)}
                  className="bg-gray-900 border border-gray-700 rounded-lg px-2 py-1 text-xs text-white"
                >
                  <option value="">-- Nhãn --</option>
                  {STANDARD_LABELS.map((lbl) => (
                    <option key={lbl} value={lbl}>{lbl}</option>
                  ))}
                </select>
              )}

              <button
                type="button"
                onClick={handleApplyBulk}
                className="px-3 py-1 bg-amber-500 hover:bg-amber-400 text-gray-950 font-black rounded-lg transition"
              >
                Áp dụng
              </button>
            </div>
          )}
        </div>
      </div>

      {/* DANH SÁCH BẢNG PHIM */}
      <div className="rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-[#0D0E15] border-b border-gray-800 text-gray-400 uppercase text-[10px] tracking-wider font-extrabold">
              <tr>
                <th className="p-3.5 w-10 text-center">
                  <input
                    type="checkbox"
                    checked={movies.length > 0 && selectedIds.length === movies.length}
                    onChange={(e) => {
                      if (e.target.checked) setSelectedIds(movies.map((m) => m._id))
                      else setSelectedIds([])
                    }}
                    className="rounded border-gray-700 text-amber-500 focus:ring-0"
                  />
                </th>
                <th className="p-3.5">Phim</th>
                <th className="p-3.5">Năm & Thời Lượng</th>
                <th className="p-3.5">Định Dạng</th>
                <th className="p-3.5">Trạng Thái</th>
                <th className="p-3.5">Nhãn Hiển Thị</th>
                <th className="p-3.5">Lượt Xem</th>
                <th className="p-3.5 text-right">Thao Tác</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-800/60">
              {loading ? (
                <tr>
                  <td colSpan={8} className="p-8 text-center text-gray-400">
                    <FaSyncAlt className="animate-spin inline mr-2 text-amber-400" />
                    Đang tải danh sách phim...
                  </td>
                </tr>
              ) : error ? (
                <tr>
                  <td colSpan={8} className="p-8 text-center">
                    <div className="flex flex-col items-center justify-center space-y-3">
                      <div className="p-3 rounded-full bg-rose-500/15 text-rose-400 border border-rose-500/30">
                        <FaTimes className="text-lg" />
                      </div>
                      <div className="text-rose-300 font-semibold text-xs sm:text-sm max-w-md">
                        {error}
                      </div>
                      <button
                        type="button"
                        onClick={() => loadMovies(currentPage, filterType, searchTerm, statusFilter)}
                        className="px-4 py-2 bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black rounded-xl transition text-xs flex items-center space-x-1.5 shadow-lg shadow-amber-500/20"
                      >
                        <FaSyncAlt className="text-xs" />
                        <span>Thử lại</span>
                      </button>
                    </div>
                  </td>
                </tr>
              ) : movies.length === 0 ? (
                <tr>
                  <td colSpan={8} className="p-8 text-center text-gray-500">
                    Không tìm thấy bộ phim nào phù hợp với bộ lọc.
                  </td>
                </tr>
              ) : (
                movies.map((m) => {
                  const isChecked = selectedIds.includes(m._id)
                  const labels = m.labels || []
                  return (
                    <tr
                      key={m._id}
                      className={`hover:bg-gray-900/60 transition ${isChecked ? 'bg-amber-500/5' : ''}`}
                    >
                      <td className="p-3.5 text-center">
                        <input
                          type="checkbox"
                          checked={isChecked}
                          onChange={(e) => {
                            if (e.target.checked) setSelectedIds((prev) => [...prev, m._id])
                            else setSelectedIds((prev) => prev.filter((id) => id !== m._id))
                          }}
                          className="rounded border-gray-700 text-amber-500 focus:ring-0"
                        />
                      </td>

                      {/* Tên phim + Poster */}
                      <td className="p-3.5">
                        <div className="flex items-center space-x-3">
                          <img
                            src={cdnImageUrl(m.poster_url) || cdnAssetUrl('/images/placeholder.png')}
                            alt={m.name}
                            onError={(e) => {
                              e.currentTarget.onerror = null
                              e.currentTarget.src = cdnAssetUrl('/images/placeholder.png')
                            }}
                            className="w-10 h-14 object-cover rounded-md bg-gray-800 shrink-0 shadow"
                            loading="lazy"
                          />
                          <div className="max-w-[240px]">
                            <div className="font-bold text-gray-200 line-clamp-1 flex items-center space-x-1.5">
                              <span>{m.name}</span>
                              {m.lock_metadata && (
                                <FaLock className="text-amber-400 text-[10px]" title="Metadata đã khóa bảo vệ" />
                              )}
                            </div>
                            <div className="text-[11px] text-gray-500 truncate">{m.origin_name || m.slug}</div>
                            <div className="text-[10px] text-gray-600 mt-0.5">
                              Độ tuổi: <strong className="text-amber-400/90">{m.age_rating || 'T16'}</strong> • {m.country}
                            </div>
                          </div>
                        </div>
                      </td>

                      {/* Năm & Thời lượng */}
                      <td className="p-3.5 text-gray-300">
                        <div>{m.year}</div>
                        <div className="text-[10px] text-gray-500">{m.times || 120} phút</div>
                      </td>

                      {/* Định dạng */}
                      <td className="p-3.5">
                        {m.isMovie ? (
                          <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-500/10 text-amber-400 border border-amber-500/30">
                            Phim Lẻ
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-blue-500/10 text-blue-400 border border-blue-500/30">
                            Phim Bộ ({m.episodes_count || 0} tập)
                          </span>
                        )}
                      </td>

                      {/* Trạng thái */}
                      <td className="p-3.5">
                        {m.status === 'ongoing' ? (
                          <span className="text-emerald-400 font-semibold flex items-center">
                            <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 mr-1.5 animate-pulse" />
                            Đang chiếu
                          </span>
                        ) : m.status === 'upcoming' ? (
                          <span className="text-blue-400 font-semibold">Sắp chiếu</span>
                        ) : (
                          <span className="text-gray-400">Hoàn tất</span>
                        )}
                      </td>

                      {/* Nhãn */}
                      <td className="p-3.5">
                        <div className="flex flex-wrap gap-1 max-w-[150px]">
                          {labels.map((lbl: string, idx: number) => (
                            <span
                              key={idx}
                              className="px-1.5 py-0.5 rounded text-[9px] font-bold bg-gray-800 text-gray-300 border border-gray-700"
                            >
                              {lbl}
                            </span>
                          ))}
                        </div>
                      </td>

                      {/* Lượt xem */}
                      <td className="p-3.5 font-bold text-amber-300">
                        {m.views?.toLocaleString()}
                      </td>

                      {/* Thao tác */}
                      <td className="p-3.5 text-right space-x-1.5 whitespace-nowrap">
                        <a
                          href={`/movie/${m.slug || m._id}`}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="p-1.5 inline-flex rounded-lg bg-gray-800 hover:bg-blue-600 text-gray-300 hover:text-white transition"
                          title="Xem trang phim ngoài website (Tab mới)"
                        >
                          <FaExternalLinkAlt className="text-xs" />
                        </a>
                        <button
                          type="button"
                          onClick={() => handleCopyMovieLink(m)}
                          className="p-1.5 rounded-lg bg-gray-800 hover:bg-emerald-600 text-gray-300 hover:text-white transition"
                          title="Sao chép liên kết phim"
                        >
                          <FaCopy className="text-xs" />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleOpenEdit(m)}
                          className="p-1.5 rounded-lg bg-gray-800 hover:bg-amber-500 hover:text-gray-950 text-gray-300 transition"
                          title="Sửa thông tin phim"
                        >
                          <FaEdit className="text-xs" />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDeleteMovie(m._id, m.name)}
                          className="p-1.5 rounded-lg bg-gray-800 hover:bg-rose-600 text-gray-300 hover:text-white transition"
                          title="Xóa phim"
                        >
                          <FaTrash className="text-xs" />
                        </button>
                      </td>
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Phân trang */}
        <AdminPagination
          currentPage={currentPage}
          totalPages={totalPages}
          totalItems={totalCount}
          currentCount={movies.length}
          itemName="phim"
          onPageChange={(p) => {
            setSelectedIds([])
            setCurrentPage(p)
            loadMovies(p)
          }}
        />
      </div>

      {/* MODAL THÊM / SỬA PHIM */}
      {isModalOpen && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 overflow-y-auto animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/30 rounded-2xl w-full max-w-4xl max-h-[90vh] overflow-y-auto p-6 shadow-2xl space-y-5 text-gray-200">
            <div className="flex items-center justify-between border-b border-gray-800 pb-4">
              <h3 className="text-lg font-black gold-gradient-text flex items-center space-x-2">
                <span>{editingId ? 'Cập Nhật Phim' : 'Thêm Bộ Phim Mới'}</span>
              </h3>

              <div className="flex items-center space-x-2">
                <button
                  type="button"
                  onClick={() => {
                    setTmdbQuery(formData.name || formData.origin_name || '')
                    setShowTmdbModal(true)
                  }}
                  className="px-3 py-1.5 rounded-xl bg-blue-600 hover:bg-blue-500 text-white font-bold text-xs flex items-center space-x-1.5 shadow transition"
                >
                  <FaCloudDownloadAlt />
                  <span>Tìm & Đồng Bộ TMDB</span>
                </button>
                <button
                  type="button"
                  onClick={() => setIsModalOpen(false)}
                  className="w-8 h-8 rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-400 hover:text-white flex items-center justify-center"
                >
                  ✕
                </button>
              </div>
            </div>

            <form onSubmit={handleSaveMovie} className="space-y-4">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
                {/* Tên phim tiếng Việt */}
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Tên Tiếng Việt *</label>
                  <input
                    type="text"
                    required
                    value={formData.name}
                    onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                    placeholder="Ví dụ: Avatar: Dòng Chảy Của Nước"
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:border-amber-500 focus:outline-none"
                  />
                </div>

                {/* Tên gốc */}
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Tên Gốc (Origin Name)</label>
                  <input
                    type="text"
                    value={formData.origin_name}
                    onChange={(e) => setFormData({ ...formData, origin_name: e.target.value })}
                    placeholder="Ví dụ: Avatar: The Way of Water"
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:border-amber-500 focus:outline-none"
                  />
                </div>

                {/* Đường dẫn tĩnh (Slug) */}
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Đường Dẫn Tĩnh (Slug - Tự động tạo nếu trống)</label>
                  <input
                    type="text"
                    value={formData.slug}
                    onChange={(e) => setFormData({ ...formData, slug: e.target.value })}
                    placeholder="avatar-dong-chay-cua-nuoc"
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:border-amber-500 focus:outline-none"
                  />
                </div>

                {/* Định dạng: Phim lẻ / Phim bộ */}
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Định Dạng Phim</label>
                  <div className="flex items-center space-x-3 pt-1">
                    <label className="flex items-center space-x-2 cursor-pointer font-bold">
                      <input
                        type="radio"
                        checked={formData.isMovie === true}
                        onChange={() => setFormData({ ...formData, isMovie: true })}
                        className="text-amber-500 focus:ring-0"
                      />
                      <span>Phim Lẻ (1 Video Chính)</span>
                    </label>
                    <label className="flex items-center space-x-2 cursor-pointer font-bold">
                      <input
                        type="radio"
                        checked={formData.isMovie === false}
                        onChange={() => setFormData({ ...formData, isMovie: false })}
                        className="text-amber-500 focus:ring-0"
                      />
                      <span>Phim Bộ (Nhiều Tập / Mùa)</span>
                    </label>
                  </div>
                </div>

                {/* Năm phát hành */}
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Năm Phát Hành</label>
                  <input
                    type="number"
                    value={formData.year}
                    onChange={(e) => setFormData({ ...formData, year: parseInt(e.target.value) || 2026 })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:border-amber-500 focus:outline-none"
                  />
                </div>

                {/* Thời lượng */}
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Thời Lượng (Phút)</label>
                  <input
                    type="number"
                    value={formData.times}
                    onChange={(e) => setFormData({ ...formData, times: parseInt(e.target.value) || 120 })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:border-amber-500 focus:outline-none"
                  />
                </div>

                {/* Quốc gia */}
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Quốc Gia</label>
                  <input
                    type="text"
                    value={formData.country}
                    onChange={(e) => setFormData({ ...formData, country: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:border-amber-500 focus:outline-none"
                  />
                </div>

                {/* Độ tuổi giới hạn */}
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Độ Tuổi Giới Hạn</label>
                  <select
                    value={formData.age_rating}
                    onChange={(e) => setFormData({ ...formData, age_rating: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:border-amber-500 focus:outline-none"
                  >
                    {AGE_RATINGS.map((ar) => (
                      <option key={ar.value} value={ar.value}>{ar.label}</option>
                    ))}
                  </select>
                </div>

                {/* Trạng thái phát sóng */}
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Trạng Thái Chiếu</label>
                  <select
                    value={formData.status}
                    onChange={(e) => setFormData({ ...formData, status: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:border-amber-500 focus:outline-none"
                  >
                    <option value="ongoing">Đang chiếu (Ongoing)</option>
                    <option value="completed">Đã hoàn tất (Completed)</option>
                    <option value="upcoming">Sắp chiếu (Upcoming)</option>
                  </select>
                </div>

                {/* Tổng số tập dự kiến (nếu là phim bộ) */}
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Tổng Số Tập Dự Kiến</label>
                  <input
                    type="number"
                    value={formData.total_episodes}
                    onChange={(e) => setFormData({ ...formData, total_episodes: parseInt(e.target.value) || 0 })}
                    placeholder="16"
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:border-amber-500 focus:outline-none"
                  />
                </div>
              </div>

              {/* NHÃN CHẤT LƯỢNG & BẢN DỊCH */}
              <div className="space-y-2 text-xs pt-2 border-t border-gray-800">
                <label className="block text-gray-400 font-bold flex items-center space-x-1.5">
                  <FaTag className="text-amber-400" />
                  <span>Nhãn Chất Lượng & Bản Dịch Ngoài Trang Chủ:</span>
                </label>
                <div className="flex flex-wrap gap-2">
                  {STANDARD_LABELS.map((lbl) => {
                    const isSelected = (formData.labels || []).includes(lbl)
                    return (
                      <button
                        key={lbl}
                        type="button"
                        onClick={() => toggleLabel(lbl)}
                        className={`px-3 py-1 rounded-lg font-bold border transition ${
                          isSelected
                            ? 'bg-amber-500 text-gray-950 border-amber-400 shadow'
                            : 'bg-gray-900 text-gray-400 border-gray-800 hover:border-gray-700'
                        }`}
                      >
                        {lbl} {isSelected ? '✓' : ''}
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* LỊCH CHIẾU PHIM (ĐỐI VỚI PHIM BỘ HOẶC PHIM ĐANG CHIẾU) */}
              {!formData.isMovie && (
                <div className="p-4 rounded-xl bg-gray-900/60 border border-gray-800 space-y-3 text-xs">
                  <label className="block font-bold text-amber-300 flex items-center space-x-1.5">
                    <FaCalendarAlt />
                    <span>Lịch Chiếu Phim Cố Định Hàng Tuần:</span>
                  </label>
                  <div className="flex flex-wrap gap-2">
                    {WEEKDAYS.map((wd) => {
                      const isSelected = (formData.schedule_weekdays || []).includes(wd.id)
                      return (
                        <button
                          key={wd.id}
                          type="button"
                          onClick={() => toggleWeekday(wd.id)}
                          className={`px-3 py-1 rounded-lg font-bold border transition ${
                            isSelected
                              ? 'bg-blue-600 text-white border-blue-500 shadow'
                              : 'bg-gray-800 text-gray-400 border-gray-700'
                          }`}
                        >
                          {wd.label}
                        </button>
                      )
                    })}
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2">
                    <div>
                      <label className="block text-gray-400 mb-1">Giờ Chiếu</label>
                      <input
                        type="text"
                        value={formData.schedule_time}
                        onChange={(e) => setFormData({ ...formData, schedule_time: e.target.value })}
                        placeholder="20:00"
                        className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-1.5 text-white"
                      />
                    </div>
                    <div>
                      <label className="block text-gray-400 mb-1">Ghi Chú Lịch Chiếu</label>
                      <input
                        type="text"
                        value={formData.schedule_note}
                        onChange={(e) => setFormData({ ...formData, schedule_note: e.target.value })}
                        placeholder="Mỗi tối 2 tập trên MeoPhim"
                        className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-1.5 text-white"
                      />
                    </div>
                  </div>
                </div>
              )}

              {/* ẢNH POSTER, BACKDROP, TRAILER */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs pt-2 border-t border-gray-800">
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="text-gray-400 font-bold">Poster Dọc (URL)</label>
                    <label className="cursor-pointer text-[10px] text-amber-400 hover:text-amber-300 font-bold flex items-center space-x-1">
                      {uploadingPoster ? (
                        <>
                          <FaSpinner className="animate-spin text-[9px]" />
                          <span>Đang Tải...</span>
                        </>
                      ) : (
                        <>
                          <FaUpload className="text-[9px]" />
                          <span>Tải Ảnh Lên</span>
                        </>
                      )}
                      <input
                        type="file"
                        accept="image/*"
                        className="hidden"
                        disabled={uploadingPoster}
                        onChange={(e) => handleUploadImageFile(e, 'poster_url')}
                      />
                    </label>
                  </div>
                  <input
                    type="text"
                    value={formData.poster_url}
                    onChange={(e) => setFormData({ ...formData, poster_url: e.target.value })}
                    placeholder="https://... hoặc tải từ máy"
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  />
                  {formData.poster_url && (
                    <div className="mt-1.5 flex items-center space-x-2">
                      <img
                        src={cdnImageUrl(formData.poster_url) || formData.poster_url}
                        alt="Poster preview"
                        className="w-8 h-12 object-cover rounded border border-gray-700 bg-gray-950"
                        onError={(e: any) => { e.currentTarget.style.display = 'none' }}
                      />
                      <span className="text-[10px] text-gray-500 truncate max-w-[150px]">Xem trước poster</span>
                    </div>
                  )}
                </div>
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="text-gray-400 font-bold">Ảnh Bìa Ngang (Backdrop)</label>
                    <label className="cursor-pointer text-[10px] text-amber-400 hover:text-amber-300 font-bold flex items-center space-x-1">
                      {uploadingBackdrop ? (
                        <>
                          <FaSpinner className="animate-spin text-[9px]" />
                          <span>Đang Tải...</span>
                        </>
                      ) : (
                        <>
                          <FaUpload className="text-[9px]" />
                          <span>Tải Ảnh Lên</span>
                        </>
                      )}
                      <input
                        type="file"
                        accept="image/*"
                        className="hidden"
                        disabled={uploadingBackdrop}
                        onChange={(e) => handleUploadImageFile(e, 'backdrop_url')}
                      />
                    </label>
                  </div>
                  <input
                    type="text"
                    value={formData.backdrop_url}
                    onChange={(e) => setFormData({ ...formData, backdrop_url: e.target.value })}
                    placeholder="https://... hoặc tải từ máy"
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  />
                  {formData.backdrop_url && (
                    <div className="mt-1.5 flex items-center space-x-2">
                      <img
                        src={cdnImageUrl(formData.backdrop_url) || formData.backdrop_url}
                        alt="Backdrop preview"
                        className="w-16 h-9 object-cover rounded border border-gray-700 bg-gray-950"
                        onError={(e: any) => { e.currentTarget.style.display = 'none' }}
                      />
                      <span className="text-[10px] text-gray-500 truncate max-w-[150px]">Xem trước ảnh bìa</span>
                    </div>
                  )}
                </div>
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Trailer YouTube (Link video)</label>
                  <input
                    type="text"
                    value={formData.trailer_url}
                    onChange={(e) => setFormData({ ...formData, trailer_url: e.target.value })}
                    placeholder="https://www.youtube.com/embed/..."
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  />
                </div>
              </div>

              {/* THỂ LOẠI & MÔ TẢ */}
              <div className="space-y-3 text-xs pt-2">
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Thể Loại (Cách nhau bằng dấu phẩy)</label>
                  <input
                    type="text"
                    value={formData.genres}
                    onChange={(e) => setFormData({ ...formData, genres: e.target.value })}
                    placeholder="Hành Động, Viễn Tưởng, Tâm Lý"
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white"
                  />
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-gray-400 font-bold mb-1">Đạo Diễn</label>
                    <input
                      type="text"
                      value={formData.director || ''}
                      onChange={(e) => setFormData({ ...formData, director: e.target.value })}
                      placeholder="Christopher Nolan, Denis Villeneuve..."
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:border-amber-500 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-gray-400 font-bold mb-1">Diễn Viên (Cách nhau bằng dấu phẩy)</label>
                    <input
                      type="text"
                      value={formData.actors || ''}
                      onChange={(e) => setFormData({ ...formData, actors: e.target.value })}
                      placeholder="Tom Cruise, Leonardo DiCaprio, Cillian Murphy..."
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:border-amber-500 focus:outline-none"
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-gray-400 font-bold mb-1">Mô Tả Tóm Tắt Nội Dung Phim</label>
                  <textarea
                    rows={4}
                    value={formData.description}
                    onChange={(e) => setFormData({ ...formData, description: e.target.value })}
                    placeholder="Tóm tắt cốt truyện phim..."
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl p-3 text-white focus:border-amber-500 focus:outline-none"
                  />
                </div>
              </div>

              {/* KHÓA METADATA */}
              <div className="flex items-center space-x-2 text-xs pt-2 border-t border-gray-800">
                <input
                  type="checkbox"
                  id="lock_meta"
                  checked={formData.lock_metadata}
                  onChange={(e) => setFormData({ ...formData, lock_metadata: e.target.checked })}
                  className="rounded border-gray-700 text-amber-500 focus:ring-0"
                />
                <label htmlFor="lock_meta" className="cursor-pointer text-gray-300 font-bold">
                  Khóa Bảo Vệ Metadata (Tuyệt đối không để Crawler tự động ghi đè thông tin khi quét phim)
                </label>
              </div>

              {/* Nút lưu */}
              <div className="flex items-center justify-end space-x-3 pt-4 border-t border-gray-800">
                <button
                  type="button"
                  onClick={() => setIsModalOpen(false)}
                  className="px-4 py-2 rounded-xl bg-gray-800 hover:bg-gray-700 text-gray-300 font-bold text-xs"
                >
                  Hủy Bỏ
                </button>
                <button
                  type="submit"
                  disabled={savingMovie}
                  className="px-5 py-2.5 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black text-xs shadow-lg shadow-amber-500/20"
                >
                  {savingMovie ? 'Đang Lưu...' : editingId ? 'Lưu Thay Đổi' : 'Tạo Phim Mới'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL TÌM & ĐỒNG BỘ DỮ LIỆU TỰ ĐỘNG TỪ TMDB */}
      {showTmdbModal && (
        <div className="fixed inset-0 z-50 bg-black/85 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-blue-500/40 rounded-2xl w-full max-w-2xl p-6 shadow-2xl space-y-4 text-gray-200">
            <div className="flex items-center justify-between border-b border-gray-800 pb-3">
              <h4 className="text-base font-black text-blue-400 flex items-center space-x-2">
                <FaCloudDownloadAlt />
                <span>Đồng Bộ Dữ Liệu Tự Động Từ TMDB</span>
              </h4>
              <button
                type="button"
                onClick={() => setShowTmdbModal(false)}
                className="text-gray-400 hover:text-white"
              >
                ✕
              </button>
            </div>

            <p className="text-xs text-gray-400">
              Nhập tên phim hoặc mã TMDB ID để tự động lấy poster, backdrop, trailer, mô tả, diễn viên và điểm đánh giá.
            </p>

            <div className="flex items-center space-x-2">
              <input
                type="text"
                value={tmdbQuery}
                onChange={(e) => setTmdbQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') handleSearchTmdb()
                }}
                placeholder="Nhập tên phim hoặc ID (Ví dụ: Avatar, Oppenheimer, 823464)..."
                className="flex-1 bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-xs text-white focus:border-blue-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={handleSearchTmdb}
                disabled={searchingTmdb}
                className="px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white font-bold text-xs rounded-xl transition"
              >
                {searchingTmdb ? 'Đang Tìm...' : 'Tìm Kiếm'}
              </button>
            </div>

            {/* Kết quả tìm kiếm */}
            <div className="max-h-72 overflow-y-auto space-y-2">
              {tmdbSearchResults.map((item) => (
                <div
                  key={item.tmdb_id}
                  className="flex items-center justify-between p-3 rounded-xl bg-gray-900/60 hover:bg-gray-900 border border-gray-800 transition"
                >
                  <div className="flex items-center space-x-3">
                    {item.poster_url && (
                      <img
                        src={cdnImageUrl(item.poster_url) || item.poster_url}
                        alt={item.title}
                        className="w-10 h-14 object-cover rounded shadow"
                      />
                    )}
                    <div className="max-w-[340px]">
                      <div className="text-xs font-bold text-white line-clamp-1">{item.title}</div>
                      <div className="text-[11px] text-gray-500">{item.original_title} ({item.year})</div>
                      <div className="text-[10px] text-gray-400 line-clamp-1 mt-0.5">{item.overview}</div>
                    </div>
                  </div>

                  <button
                    type="button"
                    disabled={fetchingTmdb}
                    onClick={() => handleApplyTmdbItem(item.tmdb_id)}
                    className="px-3 py-1.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-bold text-xs transition shrink-0"
                  >
                    Chọn Phim Này
                  </button>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default MoviesModule
