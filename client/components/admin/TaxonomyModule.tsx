import React, { useState, useEffect } from 'react'
import api, { extractApiError } from 'utils/api'
import { getTaxonomy, invalidateTaxonomyCache } from 'utils/taxonomyCache'
import {
  FaTags,
  FaUserFriends,
  FaFolderPlus,
  FaPlus,
  FaEdit,
  FaTrash,
  FaSyncAlt,
  FaFilm,
  FaStar,
  FaCheck,
  FaTimes,
  FaLayerGroup,
} from 'react-icons/fa'

export type TaxonomySubTab = 'categories' | 'people' | 'collections'

export interface TaxonomyModuleProps {
  externalSubTab?: TaxonomySubTab
  hideSubTabs?: boolean
}

export const TaxonomyModule: React.FC<TaxonomyModuleProps> = ({
  externalSubTab,
  hideSubTabs = false,
}) => {
  const [activeSubTab, setActiveSubTab] = useState<TaxonomySubTab>(externalSubTab || 'categories')

  useEffect(() => {
    if (externalSubTab) {
      setActiveSubTab(externalSubTab)
    }
  }, [externalSubTab])

  // --- 1. Thể loại & Danh mục ---
  const [categories, setCategories] = useState<any[]>([])
  const [catKind, setCatKind] = useState<'genre' | 'country' | 'all'>('genre')
  const [showCatModal, setShowCatModal] = useState(false)
  const [editingCatId, setEditingCatId] = useState<string | null>(null)
  const [catForm, setCatForm] = useState({ name: '', slug: '', kind: 'genre', order: 0, is_active: true, show_on_home: true })
  const [syncingGenres, setSyncingGenres] = useState(false)
  const [syncingKkphim, setSyncingKkphim] = useState(false)
  const [taxonomyBannerMsg, setTaxonomyBannerMsg] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)

  // --- 2. Diễn viên & Đạo diễn ---
  const [people, setPeople] = useState<any[]>([])
  const [peopleSearch, setPeopleSearch] = useState('')
  const [peopleRole, setPeopleRole] = useState('')
  const [showPersonModal, setShowPersonModal] = useState(false)
  const [editingPersonId, setEditingPersonId] = useState<string | null>(null)
  const [personForm, setPersonForm] = useState({ name: '', role: 'actor', avatar_url: '', birth: '', bio: '', tmdb_id: '' })

  // --- 3. Tuyển tập theo chủ đề ---
  const [collections, setCollections] = useState<any[]>([])
  const [showCollModal, setShowCollModal] = useState(false)
  const [editingCollId, setEditingCollId] = useState<string | null>(null)
  const [collForm, setCollForm] = useState({ name: '', slug: '', description: '', cover_url: '', is_featured: false, is_active: true, order: 0 })
  const [selectedCollMovies, setSelectedCollMovies] = useState<any[]>([])
  const [collMovieSearch, setCollMovieSearch] = useState('')
  const [collMovieSearchResults, setCollMovieSearchResults] = useState<any[]>([])

  useEffect(() => {
    if (!collMovieSearch.trim()) {
      setCollMovieSearchResults([])
      return
    }
    const t = setTimeout(async () => {
      try {
        const res = await api.get(`/api/admin-suite/movies/?q=${encodeURIComponent(collMovieSearch.trim())}&page_size=8`)
        setCollMovieSearchResults(res.data?.results || res.data?.movies || [])
      } catch (e) {
        setCollMovieSearchResults([])
      }
    }, 300)
    return () => clearTimeout(t)
  }, [collMovieSearch])

  // Load Categories
  const loadCategories = async () => {
    try {
      const url =
        catKind === 'all'
          ? '/api/admin-suite/categories/'
          : `/api/admin-suite/categories/?kind=${catKind}`
      const res = await api.get(url)
      setCategories(Array.isArray(res.data) ? res.data : [])
    } catch (e) {}
  }

  // Load People
  const loadPeople = async () => {
    try {
      const res = await api.get(`/api/admin-suite/people/?q=${encodeURIComponent(peopleSearch)}&role=${peopleRole}`)
      setPeople(res.data?.results || [])
    } catch (e) {}
  }

  // Load Collections
  const loadCollections = async () => {
    try {
      const res = await api.get('/api/admin-suite/collections/')
      setCollections(Array.isArray(res.data) ? res.data : [])
    } catch (e) {}
  }

  useEffect(() => {
    if (activeSubTab === 'categories') loadCategories()
    if (activeSubTab === 'people') loadPeople()
    if (activeSubTab === 'collections') loadCollections()
  }, [activeSubTab, catKind, peopleSearch, peopleRole])

  // Đồng bộ Thể loại & Quốc gia trực tiếp từ KKPhim (/the-loai & /quoc-gia)
  const handleSyncKkphimTaxonomy = async () => {
    setSyncingKkphim(true)
    setTaxonomyBannerMsg(null)
    try {
      const res = await api.post('/api/movies/taxonomy/sync-kkphim/')
      invalidateTaxonomyCache()
      await getTaxonomy(true)
      await loadCategories()
      const msg =
        res.data?.detail ||
        res.data?.message ||
        'Đã đồng bộ Thể loại & Quốc gia từ KKPhim (/the-loai & /quoc-gia) và làm mới toàn trang!'
      setTaxonomyBannerMsg({ type: 'ok', text: msg })
    } catch (err: any) {
      setTaxonomyBannerMsg({
        type: 'err',
        text: 'Lỗi đồng bộ KKPhim: ' + extractApiError(err),
      })
    } finally {
      setSyncingKkphim(false)
    }
  }

  // Đồng bộ thể loại tự động từ phim
  const handleSyncGenres = async () => {
    setSyncingGenres(true)
    setTaxonomyBannerMsg(null)
    try {
      const res = await api.post('/api/admin-suite/categories/sync-genres/')
      invalidateTaxonomyCache()
      await getTaxonomy(true)
      await loadCategories()
      setTaxonomyBannerMsg({
        type: 'ok',
        text: res.data?.detail || 'Đã đồng bộ thể loại từ kho phim thành công!',
      })
    } catch (err: any) {
      setTaxonomyBannerMsg({
        type: 'err',
        text: 'Lỗi: ' + extractApiError(err),
      })
    } finally {
      setSyncingGenres(false)
    }
  }

  // Lưu Category
  const handleSaveCategory = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!catForm.name.trim()) return
    try {
      const payload = {
        ...catForm,
        order: Number.isFinite(Number(catForm.order)) ? Number(catForm.order) : 0,
      }
      if (editingCatId) {
        await api.put(`/api/admin-suite/categories/${editingCatId}/`, payload)
      } else {
        await api.post('/api/admin-suite/categories/', payload)
      }
      invalidateTaxonomyCache()
      await getTaxonomy(true)
      setShowCatModal(false)
      loadCategories()
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    }
  }

  // Xóa Category
  const handleDeleteCategory = async (id: string, name: string) => {
    if (!confirm(`Bạn có chắc muốn xóa thể loại/quốc gia "${name}"?`)) return
    try {
      await api.delete(`/api/admin-suite/categories/${id}/delete/`)
      invalidateTaxonomyCache()
      await getTaxonomy(true)
      loadCategories()
    } catch (e) {}
  }

  // Lưu Person
  const handleSavePerson = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!personForm.name.trim()) return
    try {
      if (editingPersonId) {
        await api.put(`/api/admin-suite/people/${editingPersonId}/update/`, personForm)
      } else {
        await api.post('/api/admin-suite/people/', personForm)
      }
      setShowPersonModal(false)
      loadPeople()
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    }
  }

  // Xóa Person
  const handleDeletePerson = async (id: string, name: string) => {
    if (!confirm(`Bạn có chắc muốn xóa hồ sơ nghệ sĩ "${name}"?`)) return
    try {
      await api.delete(`/api/admin-suite/people/${id}/delete/`)
      loadPeople()
    } catch (e) {}
  }

  // Lưu Collection
  const handleSaveCollection = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!collForm.name.trim()) return
    const payload = {
      ...collForm,
      movie_ids: selectedCollMovies.map((m: any) => m._id),
    }
    try {
      if (editingCollId) {
        await api.put(`/api/admin-suite/collections/${editingCollId}/update/`, payload)
      } else {
        await api.post('/api/admin-suite/collections/create/', payload)
      }
      setShowCollModal(false)
      loadCollections()
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    }
  }

  // Xóa Collection
  const handleDeleteCollection = async (id: string, name: string) => {
    if (!confirm(`Bạn có chắc muốn xóa tuyển tập "${name}"?`)) return
    try {
      await api.delete(`/api/admin-suite/collections/${id}/delete/`)
      loadCollections()
    } catch (e) {}
  }

  return (
    <div className="space-y-6">
      {/* Title */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl sm:text-2xl font-black gold-gradient-text flex items-center space-x-2">
            <span>
              {hideSubTabs && activeSubTab === 'people'
                ? 'Đồng Bộ & Quản Lý Diễn Viên / Đạo Diễn'
                : 'Phân Loại & Thực Thể (Taxonomy, Cast & Collections)'}
            </span>
          </h2>
          <p className="text-xs sm:text-sm text-gray-400 mt-1">
            {hideSubTabs && activeSubTab === 'people'
              ? 'Quản lý hồ sơ nghệ sĩ, TMDB ID và đồng bộ diễn viên hiển thị trong kho phim.'
              : 'Quản lý thể loại, danh mục hiển thị, hồ sơ diễn viên/đạo diễn và các tuyển tập chủ đề (Collections).'}
          </p>
        </div>

        {/* Nút tác vụ nhanh */}
        <div className="flex flex-wrap items-center gap-2">
          {activeSubTab === 'categories' && (
            <>
              <button
                type="button"
                onClick={handleSyncKkphimTaxonomy}
                disabled={syncingKkphim}
                className="px-4 py-2 rounded-xl bg-gradient-to-r from-emerald-500 to-teal-500 hover:brightness-110 text-gray-950 font-black text-xs flex items-center space-x-1.5 shadow-lg shadow-emerald-500/20 transition disabled:opacity-60 cursor-pointer"
              >
                <FaSyncAlt className={syncingKkphim ? 'animate-spin' : ''} />
                <span>
                  {syncingKkphim
                    ? 'Đang Đồng Bộ KKPhim...'
                    : 'Đồng bộ Thể loại & Quốc gia từ KKPhim (/the-loai & /quoc-gia)'}
                </span>
              </button>
              <button
                type="button"
                onClick={handleSyncGenres}
                disabled={syncingGenres}
                className="px-3.5 py-2 rounded-xl bg-gray-800 hover:bg-gray-700 text-amber-400 font-bold text-xs flex items-center space-x-1.5 border border-amber-500/30 transition shadow disabled:opacity-60 cursor-pointer"
              >
                <FaSyncAlt className={syncingGenres ? 'animate-spin' : ''} />
                <span>{syncingGenres ? 'Đang Đồng Bộ...' : 'Đồng Bộ Từ Phim'}</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  setEditingCatId(null)
                  setCatForm({
                    name: '',
                    slug: '',
                    kind: catKind === 'country' ? 'country' : 'genre',
                    order: 0,
                    is_active: true,
                    show_on_home: true,
                  })
                  setShowCatModal(true)
                }}
                className="px-4 py-2 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black text-xs flex items-center space-x-1.5 shadow-lg shadow-amber-500/20 cursor-pointer"
              >
                <FaPlus />
                <span>{catKind === 'country' ? 'Thêm Quốc Gia' : 'Thêm Thể Loại'}</span>
              </button>
            </>
          )}

          {activeSubTab === 'people' && (
            <>
              <button
                type="button"
                onClick={loadPeople}
                className="px-3.5 py-2 rounded-xl bg-gray-800 hover:bg-gray-700 text-amber-400 font-bold text-xs flex items-center space-x-1.5 border border-amber-500/30 transition shadow"
              >
                <FaSyncAlt />
                <span>Làm Mới Danh Sách</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  setEditingPersonId(null)
                  setPersonForm({ name: '', role: 'actor', avatar_url: '', birth: '', bio: '', tmdb_id: '' })
                  setShowPersonModal(true)
                }}
                className="px-4 py-2 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black text-xs flex items-center space-x-1.5 shadow-lg shadow-amber-500/20"
              >
                <FaPlus />
                <span>Thêm Nghệ Sĩ</span>
              </button>
            </>
          )}

          {activeSubTab === 'collections' && (
            <button
              type="button"
              onClick={() => {
                setEditingCollId(null)
                setCollForm({ name: '', slug: '', description: '', cover_url: '', is_featured: false, is_active: true, order: 0 })
                setSelectedCollMovies([])
                setCollMovieSearch('')
                setShowCollModal(true)
              }}
              className="px-4 py-2 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black text-xs flex items-center space-x-1.5 shadow-lg shadow-amber-500/20"
            >
              <FaPlus />
              <span>Tạo Tuyển Tập Mới</span>
            </button>
          )}
        </div>
      </div>

      {/* SUB TABS NAVIGATION */}
      {!hideSubTabs && (
      <div className="flex items-center space-x-2 border-b border-gray-800 pb-3 text-xs">
        <button
          type="button"
          onClick={() => setActiveSubTab('categories')}
          className={`px-4 py-2 rounded-xl font-bold transition flex items-center space-x-2 ${
            activeSubTab === 'categories'
              ? 'bg-amber-500 text-gray-950 shadow-md'
              : 'bg-gray-900 text-gray-400 hover:text-white'
          }`}
        >
          <FaTags />
          <span>1. Thể Loại & Danh Mục</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveSubTab('people')}
          className={`px-4 py-2 rounded-xl font-bold transition flex items-center space-x-2 ${
            activeSubTab === 'people'
              ? 'bg-amber-500 text-gray-950 shadow-md'
              : 'bg-gray-900 text-gray-400 hover:text-white'
          }`}
        >
          <FaUserFriends />
          <span>2. Diễn Viên & Đạo Diễn</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveSubTab('collections')}
          className={`px-4 py-2 rounded-xl font-bold transition flex items-center space-x-2 ${
            activeSubTab === 'collections'
              ? 'bg-amber-500 text-gray-950 shadow-md'
              : 'bg-gray-900 text-gray-400 hover:text-white'
          }`}
        >
          <FaLayerGroup />
          <span>3. Tuyển Tập Chủ Đề (Collections)</span>
        </button>
      </div>
      )}

      {/* TAB 1: THỂ LOẠI & QUỐC GIA */}
      {activeSubTab === 'categories' && (
        <div className="space-y-4">
          {taxonomyBannerMsg && (
            <div
              className={`px-4 py-3 rounded-xl text-xs font-semibold border ${
                taxonomyBannerMsg.type === 'ok'
                  ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                  : 'bg-rose-500/15 border-rose-500/40 text-rose-300'
              }`}
            >
              {taxonomyBannerMsg.text}
            </div>
          )}

          {/* Filter Tabs: Thể loại / Quốc gia / Tất cả */}
          <div className="flex flex-wrap items-center justify-between gap-2 bg-[#090A10] border border-gray-800 rounded-xl p-2">
            <div className="flex items-center gap-1.5 text-xs">
              <button
                type="button"
                onClick={() => setCatKind('genre')}
                className={`px-3.5 py-1.5 rounded-lg font-bold transition cursor-pointer ${
                  catKind === 'genre'
                    ? 'bg-amber-500 text-gray-950 shadow'
                    : 'bg-gray-900 text-gray-400 hover:text-white'
                }`}
              >
                Thể loại (genre)
              </button>
              <button
                type="button"
                onClick={() => setCatKind('country')}
                className={`px-3.5 py-1.5 rounded-lg font-bold transition cursor-pointer ${
                  catKind === 'country'
                    ? 'bg-amber-500 text-gray-950 shadow'
                    : 'bg-gray-900 text-gray-400 hover:text-white'
                }`}
              >
                Quốc gia (country)
              </button>
              <button
                type="button"
                onClick={() => setCatKind('all')}
                className={`px-3.5 py-1.5 rounded-lg font-bold transition cursor-pointer ${
                  catKind === 'all'
                    ? 'bg-amber-500 text-gray-950 shadow'
                    : 'bg-gray-900 text-gray-400 hover:text-white'
                }`}
              >
                Tất cả
              </button>
            </div>
            <span className="text-[11px] text-gray-400 px-2">
              Tổng cộng: <strong className="text-amber-400">{categories.length}</strong> mục
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
            {categories.map((c) => (
              <div
                key={c._id}
                className="p-4 rounded-xl bg-[#090A10] border border-gray-800 hover:border-amber-500/30 transition shadow flex items-center justify-between gap-2"
              >
                <div className="min-w-0">
                  <div className="font-bold text-sm text-white flex flex-wrap items-center gap-1.5">
                    <span className="truncate">{c.name}</span>
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-gray-800 text-gray-400 font-mono font-normal">
                      {c.slug}
                    </span>
                    <span
                      className={`text-[9px] px-1.5 py-0.5 rounded font-bold uppercase ${
                        c.kind === 'country'
                          ? 'bg-cyan-500/15 text-cyan-300 border border-cyan-500/30'
                          : 'bg-amber-500/15 text-amber-300 border border-amber-500/30'
                      }`}
                    >
                      {c.kind === 'country' ? 'Quốc gia' : 'Thể loại'}
                    </span>
                  </div>
                  <div className="text-[11px] text-gray-500 mt-1 flex flex-wrap items-center gap-2">
                    <span>{c.movie_count || 0} phim • Thứ tự: {c.order ?? 0}</span>
                    <span className={c.is_active !== false ? 'text-emerald-400' : 'text-rose-400'}>
                      {c.is_active !== false ? '• Đang bật' : '• Đang ẩn'}
                    </span>
                    {c.show_on_home && <span className="text-amber-400/80">• Trang chủ</span>}
                  </div>
                </div>

                <div className="flex items-center space-x-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => {
                      setEditingCatId(c._id)
                      setCatForm({
                        name: c.name || '',
                        slug: c.slug || '',
                        kind: c.kind || 'genre',
                        order: Number(c.order ?? 0),
                        is_active: c.is_active !== false,
                        show_on_home: c.show_on_home !== false,
                      })
                      setShowCatModal(true)
                    }}
                    className="p-1.5 rounded-lg bg-gray-800 hover:bg-amber-500 hover:text-gray-950 text-gray-300 transition text-xs cursor-pointer"
                  >
                    <FaEdit />
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDeleteCategory(c._id, c.name)}
                    className="p-1.5 rounded-lg bg-gray-800 hover:bg-rose-600 text-gray-400 hover:text-white transition text-xs cursor-pointer"
                  >
                    <FaTrash />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* TAB 2: DIỄN VIÊN & ĐẠO DIỄN */}
      {activeSubTab === 'people' && (
        <div className="space-y-4">
          <div className="p-3.5 rounded-xl bg-[#090A10] border border-gray-800 flex flex-wrap items-center gap-3">
            <input
              type="text"
              value={peopleSearch}
              onChange={(e) => setPeopleSearch(e.target.value)}
              placeholder="Tìm theo tên diễn viên, đạo diễn..."
              className="px-3.5 py-1.5 bg-gray-900 border border-gray-800 rounded-xl text-xs text-white max-w-sm flex-1"
            />
            <select
              value={peopleRole}
              onChange={(e) => setPeopleRole(e.target.value)}
              className="bg-gray-900 border border-gray-800 rounded-xl px-3 py-1.5 text-xs text-white"
            >
              <option value="">-- Mọi vai trò --</option>
              <option value="actor">Diễn viên</option>
              <option value="director">Đạo diễn</option>
              <option value="both">Cả hai</option>
            </select>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            {people.map((p) => (
              <div
                key={p._id}
                className="p-3.5 rounded-xl bg-[#090A10] border border-gray-800 hover:border-amber-500/30 transition shadow flex items-center space-x-3"
              >
                {p.avatar_url ? (
                  <img
                    src={p.avatar_url}
                    alt={p.name}
                    className="w-12 h-12 object-cover rounded-full bg-gray-800 shrink-0 border border-amber-500/20"
                    onError={(e) => {
                      ;(e.target as HTMLElement).style.display = 'none'
                    }}
                  />
                ) : (
                  <div className="w-12 h-12 rounded-full bg-amber-500/10 border border-amber-500/30 flex items-center justify-center text-amber-400 font-bold text-sm shrink-0">
                    {(p.name || 'A').charAt(0).toUpperCase()}
                  </div>
                )}
                <div className="flex-1 min-w-0">
                  <div className="font-bold text-xs text-white truncate">{p.name}</div>
                  <div className="text-[10px] text-amber-400/90 font-semibold">{p.role_display}</div>
                  <div className="text-[10px] text-gray-500">{p.movie_count} phim tham gia</div>
                </div>
                <div className="flex flex-col space-y-1">
                  <button
                    type="button"
                    onClick={() => {
                      setEditingPersonId(p._id)
                      setPersonForm({
                        name: p.name,
                        role: p.role,
                        avatar_url: p.avatar_url || '',
                        birth: p.birth || '',
                        bio: p.bio || '',
                        tmdb_id: p.tmdb_id || '',
                      })
                      setShowPersonModal(true)
                    }}
                    className="p-1 rounded bg-gray-800 hover:bg-amber-500 hover:text-gray-950 text-gray-400 text-xs"
                  >
                    <FaEdit />
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDeletePerson(p._id, p.name)}
                    className="p-1 rounded bg-gray-800 hover:bg-rose-600 text-gray-400 hover:text-white text-xs"
                  >
                    <FaTrash />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* TAB 3: TUYỂN TẬP CHỦ ĐỀ (COLLECTIONS) */}
      {activeSubTab === 'collections' && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {collections.map((c) => (
              <div
                key={c._id}
                className="rounded-2xl bg-[#090A10] border border-gray-800 hover:border-amber-500/40 transition shadow-xl overflow-hidden flex flex-col"
              >
                {c.cover_url && (
                  <img
                    src={c.cover_url}
                    alt={c.name}
                    className="w-full h-32 object-cover bg-gray-800"
                  />
                )}
                <div className="p-4 flex-1 flex flex-col justify-between space-y-3">
                  <div>
                    <div className="flex items-center justify-between">
                      <h4 className="font-bold text-sm text-white line-clamp-1">{c.name}</h4>
                      {c.is_featured && (
                        <span className="text-[10px] px-2 py-0.5 rounded font-black bg-amber-500/20 text-amber-400 border border-amber-500/30">
                          NỔI BẬT
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-gray-400 mt-1 line-clamp-2">{c.description || 'Chưa có mô tả'}</p>
                    <div className="text-[11px] text-gray-500 mt-2">
                      {c.movie_count || 0} phim trong bộ sưu tập
                    </div>
                  </div>

                  <div className="flex items-center justify-end space-x-2 pt-2 border-t border-gray-800/80">
                    <button
                      type="button"
                      onClick={async () => {
                        setEditingCollId(c._id)
                        setCollForm({
                          name: c.name,
                          slug: c.slug,
                          description: c.description || '',
                          cover_url: c.cover_url || '',
                          is_featured: c.is_featured,
                          is_active: c.is_active,
                          order: c.order,
                        })
                        setCollMovieSearch('')
                        try {
                          const res = await api.get(`/api/admin-suite/collections/${c._id}/`)
                          setSelectedCollMovies(res.data?.movies || [])
                        } catch (e) {
                          setSelectedCollMovies([])
                        }
                        setShowCollModal(true)
                      }}
                      className="px-3 py-1 rounded-lg bg-gray-800 hover:bg-amber-500 hover:text-gray-950 text-gray-300 font-bold text-xs transition"
                    >
                      Sửa
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDeleteCollection(c._id, c.name)}
                      className="p-1.5 rounded-lg bg-gray-800 hover:bg-rose-600 text-gray-400 hover:text-white transition text-xs"
                    >
                      <FaTrash />
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* MODAL CATEGORY */}
      {showCatModal && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/40 rounded-2xl w-full max-w-md p-6 shadow-2xl space-y-4 text-gray-200">
            <h4 className="text-base font-black gold-gradient-text">
              {editingCatId ? 'Cập Nhật Thể Loại / Quốc Gia' : 'Thêm Thể Loại / Quốc Gia Mới'}
            </h4>
            <form onSubmit={handleSaveCategory} className="space-y-3 text-xs">
              <div>
                <label className="block text-gray-400 mb-1">Tên Hiển Thị *</label>
                <input
                  type="text"
                  required
                  value={catForm.name}
                  onChange={(e) => setCatForm({ ...catForm, name: e.target.value })}
                  placeholder="Ví dụ: Hành Động, Hàn Quốc"
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>
              <div>
                <label className="block text-gray-400 mb-1">Slug (Đường Dẫn)</label>
                <input
                  type="text"
                  value={catForm.slug}
                  onChange={(e) => setCatForm({ ...catForm, slug: e.target.value })}
                  placeholder="hanh-dong, han-quoc"
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white font-mono"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-gray-400 mb-1">Phân Loại (Kind)</label>
                  <select
                    value={catForm.kind}
                    onChange={(e) => setCatForm({ ...catForm, kind: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  >
                    <option value="genre">Thể loại (genre)</option>
                    <option value="country">Quốc gia (country)</option>
                  </select>
                </div>
                <div>
                  <label className="block text-gray-400 mb-1">Thứ Tự (Order)</label>
                  <input
                    type="number"
                    value={catForm.order}
                    onChange={(e) => setCatForm({ ...catForm, order: Number(e.target.value) || 0 })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                  />
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-4 pt-1">
                <label className="flex items-center space-x-2 text-gray-300 font-semibold cursor-pointer">
                  <input
                    type="checkbox"
                    checked={catForm.is_active}
                    onChange={(e) => setCatForm({ ...catForm, is_active: e.target.checked })}
                    className="rounded border-gray-700 accent-amber-500"
                  />
                  <span>Kích hoạt (is_active)</span>
                </label>
                <label className="flex items-center space-x-2 text-gray-300 font-semibold cursor-pointer">
                  <input
                    type="checkbox"
                    checked={catForm.show_on_home}
                    onChange={(e) => setCatForm({ ...catForm, show_on_home: e.target.checked })}
                    className="rounded border-gray-700 accent-amber-500"
                  />
                  <span>Hiện trang chủ (show_on_home)</span>
                </label>
              </div>
              <div className="flex items-center justify-end space-x-2 pt-3 border-t border-gray-800">
                <button type="button" onClick={() => setShowCatModal(false)} className="px-4 py-2 bg-gray-800 rounded-xl font-bold cursor-pointer">Hủy</button>
                <button type="submit" className="px-5 py-2 bg-amber-500 text-gray-950 font-black rounded-xl cursor-pointer">Lưu</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL PERSON */}
      {showPersonModal && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/40 rounded-2xl w-full max-w-md p-6 shadow-2xl space-y-4 text-gray-200">
            <h4 className="text-base font-black gold-gradient-text">
              {editingPersonId ? 'Cập Nhật Nghệ Sĩ' : 'Thêm Hồ Sơ Nghệ Sĩ'}
            </h4>
            <form onSubmit={handleSavePerson} className="space-y-3 text-xs">
              <div>
                <label className="block text-gray-400 mb-1">Tên Nghệ Sĩ *</label>
                <input
                  type="text"
                  required
                  value={personForm.name}
                  onChange={(e) => setPersonForm({ ...personForm, name: e.target.value })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>
              <div>
                <label className="block text-gray-400 mb-1">Vai Trò</label>
                <select
                  value={personForm.role}
                  onChange={(e) => setPersonForm({ ...personForm, role: e.target.value })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                >
                  <option value="actor">Diễn viên</option>
                  <option value="director">Đạo diễn</option>
                  <option value="both">Cả hai</option>
                </select>
              </div>
              <div>
                <label className="block text-gray-400 mb-1">Ảnh Đại Diện (URL)</label>
                <input
                  type="text"
                  value={personForm.avatar_url}
                  onChange={(e) => setPersonForm({ ...personForm, avatar_url: e.target.value })}
                  placeholder="https://..."
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>
              <div>
                <label className="block text-gray-400 mb-1">Tiểu Sử Ngắn</label>
                <textarea
                  rows={3}
                  value={personForm.bio}
                  onChange={(e) => setPersonForm({ ...personForm, bio: e.target.value })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl p-2.5 text-white"
                />
              </div>
              <div className="flex items-center justify-end space-x-2 pt-3 border-t border-gray-800">
                <button type="button" onClick={() => setShowPersonModal(false)} className="px-4 py-2 bg-gray-800 rounded-xl font-bold">Hủy</button>
                <button type="submit" className="px-5 py-2 bg-amber-500 text-gray-950 font-black rounded-xl">Lưu</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL COLLECTION */}
      {showCollModal && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/40 rounded-2xl w-full max-w-lg p-6 shadow-2xl space-y-4 text-gray-200">
            <h4 className="text-base font-black gold-gradient-text">
              {editingCollId ? 'Cập Nhật Tuyển Tập' : 'Tạo Tuyển Tập Chủ Đề'}
            </h4>
            <form onSubmit={handleSaveCollection} className="space-y-3 text-xs">
              <div>
                <label className="block text-gray-400 mb-1">Tên Tuyển Tập *</label>
                <input
                  type="text"
                  required
                  value={collForm.name}
                  onChange={(e) => setCollForm({ ...collForm, name: e.target.value })}
                  placeholder="Ví dụ: Vũ Trụ Điện Ảnh Marvel, Tuyển Tập Oscar"
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>
              <div>
                <label className="block text-gray-400 mb-1">Ảnh Bìa Nằm Ngang (Cover URL)</label>
                <input
                  type="text"
                  value={collForm.cover_url}
                  onChange={(e) => setCollForm({ ...collForm, cover_url: e.target.value })}
                  placeholder="https://..."
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>
              <div>
                <label className="block text-gray-400 mb-1">Mô Tả Chủ Đề</label>
                <textarea
                  rows={2}
                  value={collForm.description}
                  onChange={(e) => setCollForm({ ...collForm, description: e.target.value })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl p-2.5 text-white"
                />
              </div>

              {/* Bộ chọn phim trong Tuyển tập */}
              <div className="space-y-1.5">
                <label className="block text-gray-400">
                  Phim Trong Tuyển Tập ({selectedCollMovies.length} phim đã chọn)
                </label>
                <div className="relative">
                  <input
                    type="text"
                    placeholder="🔍 Tìm tên phim để thêm vào tuyển tập..."
                    value={collMovieSearch}
                    onChange={(e) => setCollMovieSearch(e.target.value)}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white placeholder-gray-500"
                  />
                  {collMovieSearchResults.length > 0 && (
                    <div className="absolute left-0 top-full mt-1 w-full max-h-48 overflow-y-auto bg-[#0E1017] border border-amber-500/40 rounded-xl shadow-2xl z-50 divide-y divide-gray-800">
                      {collMovieSearchResults.map((m) => (
                        <button
                          key={m._id}
                          type="button"
                          onClick={() => {
                            if (!selectedCollMovies.some((x: any) => x._id === m._id)) {
                              setSelectedCollMovies((prev) => [...prev, { _id: m._id, name: m.name }])
                            }
                            setCollMovieSearchResults([])
                            setCollMovieSearch('')
                          }}
                          className="w-full text-left px-3 py-2 text-xs hover:bg-amber-500/10 flex items-center justify-between text-gray-200 transition"
                        >
                          <span className="font-bold truncate mr-2">{m.name}</span>
                          <span className="text-[10px] text-amber-400 font-mono">Thêm +</span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
                {selectedCollMovies.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 max-h-32 overflow-y-auto p-2 bg-gray-950/60 rounded-xl border border-gray-800">
                    {selectedCollMovies.map((m: any) => (
                      <span
                        key={m._id}
                        className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-300 text-[11px] font-bold"
                      >
                        <span className="truncate max-w-[160px]">{m.name}</span>
                        <button
                          type="button"
                          onClick={() => setSelectedCollMovies((prev) => prev.filter((x: any) => x._id !== m._id))}
                          className="hover:text-rose-400 text-gray-400 ml-1 font-black text-xs"
                        >
                          ×
                        </button>
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div className="flex items-center space-x-2 pt-1">
                <input
                  type="checkbox"
                  id="coll_featured"
                  checked={collForm.is_featured}
                  onChange={(e) => setCollForm({ ...collForm, is_featured: e.target.checked })}
                  className="rounded border-gray-700 text-amber-500 focus:ring-0"
                />
                <label htmlFor="coll_featured" className="text-gray-300 font-bold cursor-pointer">
                  Gắn nhãn Nổi Bật hiển thị đầu trang khám phá
                </label>
              </div>
              <div className="flex items-center justify-end space-x-2 pt-3 border-t border-gray-800">
                <button type="button" onClick={() => setShowCollModal(false)} className="px-4 py-2 bg-gray-800 rounded-xl font-bold">Hủy</button>
                <button type="submit" className="px-5 py-2 bg-amber-500 text-gray-950 font-black rounded-xl">Lưu Tuyển Tập</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}

export default TaxonomyModule
