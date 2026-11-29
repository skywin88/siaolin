import React, { useState, useEffect } from 'react'
import api, { extractApiError } from 'utils/api'
import { formatDateTimeVN } from 'utils'
import {
  FaExclamationTriangle,
  FaCheckCircle,
  FaTrash,
  FaCommentDots,
  FaExchangeAlt,
  FaShieldAlt,
  FaStar,
  FaBan,
  FaEyeSlash,
  FaEye,
  FaCog,
  FaTimes,
  FaFilter,
  FaSearch,
} from 'react-icons/fa'

export type FeedbackSubTab = 'reports' | 'comments'

export interface FeedbackModuleProps {
  externalSubTab?: FeedbackSubTab
  hideSubTabs?: boolean
}

export const FeedbackModule: React.FC<FeedbackModuleProps> = ({
  externalSubTab,
  hideSubTabs = false,
}) => {
  const [activeSubTab, setActiveSubTab] = useState<FeedbackSubTab>(externalSubTab || 'reports')

  useEffect(() => {
    if (externalSubTab) {
      setActiveSubTab(externalSubTab)
    }
  }, [externalSubTab])

  // --- Reports State ---
  const [reports, setReports] = useState<any[]>([])
  const [reportStatusFilter, setReportStatusFilter] = useState('pending')
  const [reportSearch, setReportSearch] = useState('')
  const [issueTypeFilter, setIssueTypeFilter] = useState('all')
  const [reportCounts, setReportCounts] = useState({ pending: 0, in_progress: 0, resolved: 0, ignored: 0 })
  const [selectedReport, setSelectedReport] = useState<any>(null)
  const [newUrlInput, setNewUrlInput] = useState('')
  const [adminNoteInput, setAdminNoteInput] = useState('')
  const [resolvingReport, setResolvingReport] = useState(false)
  const [autoHealing, setAutoHealing] = useState(false)

  // --- Comments State ---
  const [comments, setComments] = useState<any[]>([])
  const [commentSearch, setCommentSearch] = useState('')
  const [flaggedOnly, setFlaggedOnly] = useState(false)
  const [selectedCommentIds, setSelectedCommentIds] = useState<string[]>([])
  const [showKeywordsModal, setShowKeywordsModal] = useState(false)
  const [keywordsList, setKeywordsList] = useState<string[]>([])
  const [keywordsText, setKeywordsText] = useState('')
  const [autoHideBadWords, setAutoHideBadWords] = useState(true)

  const fetchReports = async () => {
    try {
      const qParam = reportSearch ? `&q=${encodeURIComponent(reportSearch)}` : ''
      const typeParam = issueTypeFilter && issueTypeFilter !== 'all' ? `&issue_type=${issueTypeFilter}` : ''
      const res = await api.get(`/api/admin-suite/reports/?status=${reportStatusFilter}${qParam}${typeParam}`)
      setReports(res.data?.results || (Array.isArray(res.data) ? res.data : []))
      if (res.data?.counts) setReportCounts(res.data.counts)
    } catch (err) {
      console.error(err)
    }
  }

  const fetchComments = async () => {
    try {
      const flagQuery = flaggedOnly ? '&flagged=1' : ''
      const res = await api.get(`/api/admin-suite/comments/?q=${encodeURIComponent(commentSearch)}${flagQuery}`)
      setComments(res.data?.results || (Array.isArray(res.data) ? res.data : []))
    } catch (err) {
      console.error(err)
    }
  }

  const loadKeywords = async () => {
    try {
      const res = await api.get('/api/admin-suite/comments/keywords/')
      const kw = res.data?.keywords || []
      setKeywordsList(kw)
      setKeywordsText(kw.join(', '))
      setAutoHideBadWords(res.data?.auto_hide ?? true)
    } catch (e) {}
  }

  useEffect(() => {
    if (activeSubTab === 'reports') fetchReports()
    if (activeSubTab === 'comments') {
      fetchComments()
      loadKeywords()
    }
  }, [activeSubTab, reportStatusFilter, reportSearch, issueTypeFilter, commentSearch, flaggedOnly])

  // Xử lý báo lỗi
  const handleResolveReport = async (status: string) => {
    if (!selectedReport) return
    setResolvingReport(true)
    try {
      await api.post(`/api/admin-suite/reports/${selectedReport._id}/resolve/`, {
        status,
        admin_note: adminNoteInput,
        new_url: newUrlInput.trim() || undefined,
      })
      alert('Đã cập nhật vé báo lỗi thành công!')
      setSelectedReport(null)
      setNewUrlInput('')
      setAdminNoteInput('')
      fetchReports()
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    } finally {
      setResolvingReport(false)
    }
  }

  // 1-Click Auto-healing Re-crawl
  const handleAutoHealReport = async () => {
    if (!selectedReport) return
    setAutoHealing(true)
    try {
      const res = await api.post(`/api/admin-suite/reports/${selectedReport._id}/auto-heal/`)
      alert(res.data?.detail || 'Đã tự động cào lại nguồn và hồi phục thành công link phim!')
      setSelectedReport(null)
      setNewUrlInput('')
      setAdminNoteInput('')
      fetchReports()
    } catch (err: any) {
      alert('Lỗi re-crawl tự động: ' + extractApiError(err))
    } finally {
      setAutoHealing(false)
    }
  }

  // Ẩn/Hiện bình luận
  const handleToggleHideComment = async (cId: string, currentHidden: boolean) => {
    try {
      await api.post(`/api/admin-suite/comments/${cId}/hide/`, { hidden: !currentHidden })
      fetchComments()
    } catch (e) {}
  }

  // Xóa bình luận
  const handleDeleteComment = async (cId: string) => {
    if (!confirm('Bạn có chắc muốn xóa bình luận này?')) return
    try {
      await api.delete(`/api/admin-suite/comments/${cId}/delete/`)
      fetchComments()
    } catch (e) {}
  }

  // Cấm tác giả bình luận
  const handleBanAuthor = async (cId: string, authorName: string) => {
    if (!confirm(`Bạn có chắc muốn CẤM tài khoản của "${authorName}" và dọn dẹp toàn bộ bình luận của người này?`)) return
    try {
      const res = await api.post(`/api/admin-suite/comments/${cId}/ban-author/`, {
        reason: 'Spam / Bình luận từ ngữ phản cảm',
        purge: true,
      })
      alert(res.data?.detail || 'Đã cấm tài khoản thành công!')
      fetchComments()
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    }
  }

  // Xóa hàng loạt bình luận đã chọn
  const handleBulkDeleteComments = async () => {
    if (selectedCommentIds.length === 0) return
    if (!confirm(`Bạn có chắc muốn xóa ${selectedCommentIds.length} bình luận đã chọn?`)) return
    try {
      await api.post('/api/admin-suite/comments/bulk-delete/', { ids: selectedCommentIds })
      setSelectedCommentIds([])
      fetchComments()
    } catch (e) {}
  }

  // Lưu từ khóa kiểm duyệt
  const handleSaveKeywords = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const kwArray = keywordsText.split(',').map((k) => k.trim()).filter(Boolean)
      await api.post('/api/admin-suite/comments/keywords/save/', {
        keywords: kwArray,
        auto_hide: autoHideBadWords,
      })
      alert('Đã cập nhật danh sách từ khóa kiểm duyệt!')
      setShowKeywordsModal(false)
      loadKeywords()
      fetchComments()
    } catch (e) {}
  }

  return (
    <div className="space-y-6">
      {/* Title */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl sm:text-2xl font-black gold-gradient-text flex items-center space-x-2">
            <span>
              {hideSubTabs
                ? activeSubTab === 'reports'
                  ? 'Báo Lỗi Tập Phim Từ Người Xem'
                  : 'Kiểm Duyệt Bình Luận & Bộ Lọc Từ Khóa'
                : 'Báo Lỗi Phim & Kiểm Duyệt Bình Luận'}
            </span>
          </h2>
          <p className="text-xs sm:text-sm text-gray-400 mt-1">
            Xử lý kịp thời phản hồi link hỏng từ người xem và dọn dẹp các bình luận spam, cờ bạc, phản cảm.
          </p>
        </div>

        {activeSubTab === 'comments' && (
          <button
            type="button"
            onClick={() => setShowKeywordsModal(true)}
            className="px-3.5 py-2 rounded-xl bg-gray-800 hover:bg-gray-700 text-amber-400 font-bold text-xs flex items-center space-x-1.5 border border-amber-500/30 transition shadow"
          >
            <FaCog />
            <span>Bộ Lọc Từ Khóa Nhạy Cảm</span>
          </button>
        )}
      </div>

      {/* TABS NAVIGATION */}
      {!hideSubTabs && (
      <div className="flex items-center space-x-2 border-b border-gray-800 pb-3 text-xs">
        <button
          type="button"
          onClick={() => setActiveSubTab('reports')}
          className={`px-4 py-2 rounded-xl font-bold transition flex items-center space-x-2 ${
            activeSubTab === 'reports'
              ? 'bg-amber-500 text-gray-950 shadow-md'
              : 'bg-gray-900 text-gray-400 hover:text-white'
          }`}
        >
          <FaExclamationTriangle />
          <span>1. Báo Lỗi Tập Phim</span>
          {reportCounts.pending > 0 && (
            <span className="px-1.5 py-0.2 rounded-full text-[10px] font-black bg-rose-600 text-white">
              {reportCounts.pending}
            </span>
          )}
        </button>

        <button
          type="button"
          onClick={() => setActiveSubTab('comments')}
          className={`px-4 py-2 rounded-xl font-bold transition flex items-center space-x-2 ${
            activeSubTab === 'comments'
              ? 'bg-amber-500 text-gray-950 shadow-md'
              : 'bg-gray-900 text-gray-400 hover:text-white'
          }`}
        >
          <FaCommentDots />
          <span>2. Kiểm Duyệt Bình Luận</span>
        </button>
      </div>
      )}

      {/* SUBTAB 1: BÁO LỖI PHIM */}
      {activeSubTab === 'reports' && (
        <div className="space-y-4">
          {/* Lọc trạng thái vé lỗi & Tìm kiếm */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              {['pending', 'in_progress', 'resolved', 'ignored'].map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setReportStatusFilter(st)}
                  className={`px-3 py-1.5 rounded-xl font-bold transition ${
                    reportStatusFilter === st
                      ? 'bg-amber-500 text-gray-950 shadow'
                      : 'bg-gray-900 text-gray-400 hover:text-white'
                  }`}
                >
                  {st === 'pending'
                    ? `Chờ xử lý (${reportCounts.pending})`
                    : st === 'in_progress'
                    ? 'Đang sửa'
                    : st === 'resolved'
                    ? 'Đã khắc phục'
                    : 'Bỏ qua'}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {/* Lọc loại sự cố */}
              <select
                value={issueTypeFilter}
                onChange={(e) => setIssueTypeFilter(e.target.value)}
                className="bg-gray-900 border border-gray-800 rounded-xl px-3 py-1.5 text-xs text-gray-300 focus:border-amber-500 focus:outline-none"
              >
                <option value="all">Mọi loại sự cố</option>
                <option value="broken_link">Link hỏng / Không tải</option>
                <option value="wrong_episode">Sai tập / Lộn phim</option>
                <option value="bad_audio">Âm thanh rè / Mất tiếng</option>
                <option value="subtitles_desync">Phụ đề lệch / Lỗi chữ</option>
                <option value="other">Sự cố khác</option>
              </select>

              {/* Ô tìm kiếm vé lỗi */}
              <div className="relative">
                <FaSearch className="absolute left-3 top-2.5 text-gray-500 text-xs" />
                <input
                  type="text"
                  placeholder="Tìm phim, lỗi, server, IP..."
                  value={reportSearch}
                  onChange={(e) => setReportSearch(e.target.value)}
                  className="bg-gray-900 border border-gray-800 rounded-xl pl-8 pr-3 py-1.5 text-xs text-gray-200 placeholder-gray-500 focus:border-amber-500 focus:outline-none w-48 sm:w-60"
                />
              </div>
            </div>
          </div>

          {/* Bảng báo lỗi */}
          <div className="rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-[#0D0E15] border-b border-gray-800 text-gray-400 text-[10px] uppercase font-bold">
                  <tr>
                    <th className="p-3.5">Phim & Tập</th>
                    <th className="p-3.5">Loại Lỗi</th>
                    <th className="p-3.5">Chi Tiết Báo Cáo</th>
                    <th className="p-3.5">Máy Chủ Gặp Sự Cố</th>
                    <th className="p-3.5">Thời Gian</th>
                    <th className="p-3.5 text-right">Xử Lý</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-800/60">
                  {reports.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="p-8 text-center text-gray-500">
                        Không có báo lỗi nào ở trạng thái này.
                      </td>
                    </tr>
                  ) : (
                    reports.map((r) => (
                      <tr key={r._id} className="hover:bg-gray-900/60 transition">
                        <td className="p-3.5">
                          <div className="font-bold text-white">{r.movie_name}</div>
                          <div className="text-[11px] text-amber-400">{r.episode_name}</div>
                        </td>
                        <td className="p-3.5">
                          <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-rose-500/20 text-rose-400 border border-rose-500/30">
                            {r.issue_type_display}
                          </span>
                        </td>
                        <td className="p-3.5 text-gray-300 max-w-xs truncate">
                          {r.description || 'Khán giả không phát được video'}
                        </td>
                        <td className="p-3.5 text-gray-400 font-mono text-[11px]">
                          {r.reported_server || 'Vietsub #1'}
                        </td>
                        <td className="p-3.5 text-gray-500 text-[11px]">
                          {formatDateTimeVN(r.createdAt)}
                        </td>
                        <td className="p-3.5 text-right space-x-1.5 whitespace-nowrap">
                          <button
                            type="button"
                            onClick={() => {
                              setSelectedReport(r)
                              setNewUrlInput(r.current_url || '')
                              setAdminNoteInput(r.admin_note || '')
                            }}
                            className="px-3 py-1.5 rounded-lg bg-gradient-to-r from-amber-500 to-amber-600 text-gray-950 font-black text-xs hover:brightness-110 shadow"
                          >
                            Xử Lý & Thay Link
                          </button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* SUBTAB 2: KIỂM DUYỆT BÌNH LUẬN */}
      {activeSubTab === 'comments' && (
        <div className="space-y-4">
          <div className="p-4 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl flex flex-wrap items-center justify-between gap-3 text-xs">
            <input
              type="text"
              value={commentSearch}
              onChange={(e) => setCommentSearch(e.target.value)}
              placeholder="Tìm theo nội dung bình luận, người gửi..."
              className="px-3.5 py-2 bg-gray-900 border border-gray-800 rounded-xl text-white placeholder-gray-500 focus:border-amber-500 focus:outline-none flex-1 max-w-sm"
            />

            <div className="flex items-center space-x-2">
              <label className="flex items-center space-x-1.5 text-rose-400 font-bold cursor-pointer">
                <input
                  type="checkbox"
                  checked={flaggedOnly}
                  onChange={(e) => setFlaggedOnly(e.target.checked)}
                  className="rounded border-gray-700 text-rose-500 focus:ring-0"
                />
                <span>Chỉ hiển thị bình luận Bị Gắn Cờ Vi Phạm</span>
              </label>

              {selectedCommentIds.length > 0 && (
                <button
                  type="button"
                  onClick={handleBulkDeleteComments}
                  className="px-3 py-1.5 bg-rose-600 hover:bg-rose-500 text-white font-bold rounded-xl transition"
                >
                  Xóa {selectedCommentIds.length} mục đã chọn
                </button>
              )}
            </div>
          </div>

          {/* Danh sách bình luận */}
          <div className="rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl overflow-hidden">
            <div className="divide-y divide-gray-800/60 text-xs">
              {comments.length === 0 ? (
                <div className="p-8 text-center text-gray-500">Không tìm thấy bình luận nào.</div>
              ) : (
                comments.map((c) => (
                  <div
                    key={c._id}
                    className={`p-4 flex flex-col sm:flex-row sm:items-start justify-between gap-3 hover:bg-gray-900/60 transition ${
                      c.is_flagged ? 'bg-rose-950/15' : ''
                    }`}
                  >
                    <div className="flex items-start space-x-3">
                      <input
                        type="checkbox"
                        checked={selectedCommentIds.includes(c._id)}
                        onChange={(e) => {
                          if (e.target.checked) setSelectedCommentIds((prev) => [...prev, c._id])
                          else setSelectedCommentIds((prev) => prev.filter((id) => id !== c._id))
                        }}
                        className="rounded border-gray-700 text-amber-500 focus:ring-0 mt-1"
                      />

                      <div className="space-y-1">
                        <div className="flex items-center space-x-2">
                          <strong className="text-white">{c.user_name}</strong>
                          <span className="text-gray-500">• Phim: <strong className="text-amber-400">{c.movie_name}</strong></span>
                          {c.is_flagged && (
                            <span className="px-2 py-0.5 rounded text-[9px] font-black uppercase bg-rose-500/20 text-rose-400 border border-rose-500/30">
                              GẮN CỜ VI PHẠM ({c.matched_flags?.join(', ') || 'Từ cấm'})
                            </span>
                          )}
                          {c.is_hidden && (
                            <span className="px-2 py-0.5 rounded text-[9px] font-black uppercase bg-gray-800 text-gray-400">
                              ĐÃ ẨN
                            </span>
                          )}
                        </div>

                        <p className="text-gray-300 leading-relaxed max-w-2xl">{c.comment}</p>

                        <div className="text-[10px] text-gray-500">
                          {formatDateTimeVN(c.createdAt)}
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center space-x-1.5 self-end sm:self-auto shrink-0">
                      <button
                        type="button"
                        onClick={() => handleToggleHideComment(c._id, c.is_hidden)}
                        className="p-1.5 rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-300 transition"
                        title={c.is_hidden ? 'Bỏ ẩn bình luận' : 'Ẩn bình luận khỏi trang'}
                      >
                        {c.is_hidden ? <FaEye /> : <FaEyeSlash />}
                      </button>

                      {c.user_id && (
                        <button
                          type="button"
                          onClick={() => handleBanAuthor(c._id, c.user_name)}
                          className="px-2 py-1 rounded-lg bg-rose-600/20 hover:bg-rose-600 text-rose-400 hover:text-white transition text-[11px] font-bold flex items-center space-x-1"
                          title="Cấm tài khoản & dọn sạch comment"
                        >
                          <FaBan className="text-[10px]" />
                          <span>Cấm Tác Giả</span>
                        </button>
                      )}

                      <button
                        type="button"
                        onClick={() => handleDeleteComment(c._id)}
                        className="p-1.5 rounded-lg bg-gray-800 hover:bg-rose-600 text-gray-400 hover:text-white transition"
                        title="Xóa bình luận"
                      >
                        <FaTrash />
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* MODAL XỬ LÝ BÁO LỖI & THAY LINK MỚI */}
      {selectedReport && (
        <div className="fixed inset-0 z-50 bg-black/85 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/40 rounded-2xl w-full max-w-lg p-6 shadow-2xl space-y-4 text-gray-200 text-xs">
            <div className="flex items-center justify-between border-b border-gray-800 pb-3">
              <h4 className="text-base font-black text-amber-400">
                Xử Lý Báo Lỗi: {selectedReport.movie_name}
              </h4>
              <button onClick={() => setSelectedReport(null)} className="text-gray-400 hover:text-white">✕</button>
            </div>

            <div className="p-3 rounded-xl bg-gray-900 border border-gray-800 space-y-1">
              <div>Tập: <strong className="text-white">{selectedReport.episode_name}</strong></div>
              <div>Loại lỗi: <strong className="text-rose-400">{selectedReport.issue_type_display}</strong></div>
              <div>Mô tả từ khán giả: <span className="text-gray-300 italic">{selectedReport.description || 'Không có mô tả'}</span></div>
            </div>

            <div>
              <label className="block text-gray-400 mb-1 font-bold">Thay Bằng Đường Dẫn Luồng Phát Mới (Tùy chọn):</label>
              <input
                type="text"
                value={newUrlInput}
                onChange={(e) => setNewUrlInput(e.target.value)}
                placeholder="https://...m3u8 hoặc https://player..."
                className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white font-mono text-[11px]"
              />
              <span className="text-[10px] text-gray-500 mt-1 block">
                Nếu nhập link mới, hệ thống sẽ tự động cập nhật ngay lập tức vào tập phim này.
              </span>
            </div>

            <div>
              <label className="block text-gray-400 mb-1 font-bold">Ghi Chú Của Quản Trị Viên:</label>
              <input
                type="text"
                value={adminNoteInput}
                onChange={(e) => setAdminNoteInput(e.target.value)}
                placeholder="Đã sửa link nguồn, phim xem bình thường..."
                className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-3 border-t border-gray-800">
              <button
                type="button"
                disabled={autoHealing}
                onClick={handleAutoHealReport}
                className="px-4 py-2 bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black rounded-xl shadow flex items-center space-x-1.5 transition"
                title="Tự động crawl lại phim từ nguồn và thay thế link hỏng"
              >
                <FaExchangeAlt className={autoHealing ? 'animate-spin' : ''} />
                <span>{autoHealing ? 'Đang Re-crawl...' : '⚡ Sửa Tự Động 1-Chạm (Re-crawl)'}</span>
              </button>

              <div className="flex items-center space-x-2">
                <button
                  type="button"
                  onClick={() => handleResolveReport('ignored')}
                  className="px-3.5 py-2 bg-gray-800 hover:bg-gray-700 text-gray-300 font-bold rounded-xl"
                >
                  Bỏ Qua (Link Bình Thường)
                </button>
                <button
                  type="button"
                  onClick={() => handleResolveReport('resolved')}
                  disabled={resolvingReport}
                  className="px-5 py-2 bg-emerald-600 hover:bg-emerald-500 text-white font-black rounded-xl shadow"
                >
                  {resolvingReport ? 'Đang Lưu...' : 'Xác Nhận Đã Khắc Phục Xong'}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* MODAL CẤU HÌNH TỪ KHÓA NHẠY CẢM */}
      {showKeywordsModal && (
        <div className="fixed inset-0 z-50 bg-black/85 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/40 rounded-2xl w-full max-w-md p-6 shadow-2xl space-y-4 text-gray-200 text-xs">
            <div className="flex items-center justify-between border-b border-gray-800 pb-3">
              <h4 className="text-base font-black text-amber-400 flex items-center space-x-2">
                <FaShieldAlt />
                <span>Cài Đặt Bộ Lọc Từ Khóa Nhạy Cảm</span>
              </h4>
              <button onClick={() => setShowKeywordsModal(false)} className="text-gray-400 hover:text-white">✕</button>
            </div>

            <form onSubmit={handleSaveKeywords} className="space-y-3">
              <div>
                <label className="block text-gray-400 mb-1 font-bold">Danh Sách Từ Khóa Cấm (Cách nhau bằng dấu phẩy):</label>
                <textarea
                  rows={6}
                  value={keywordsText}
                  onChange={(e) => setKeywordsText(e.target.value)}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl p-3 text-white text-xs"
                />
              </div>

              <div className="flex items-center space-x-2 pt-1">
                <input
                  type="checkbox"
                  id="auto_hide_cb"
                  checked={autoHideBadWords}
                  onChange={(e) => setAutoHideBadWords(e.target.checked)}
                  className="rounded border-gray-700 text-amber-500 focus:ring-0"
                />
                <label htmlFor="auto_hide_cb" className="cursor-pointer text-gray-300 font-bold">
                  Tự động ẩn bình luận vi phạm khỏi website ngay khi người dùng đăng
                </label>
              </div>

              <div className="flex items-center justify-end space-x-2 pt-3 border-t border-gray-800">
                <button type="button" onClick={() => setShowKeywordsModal(false)} className="px-4 py-2 bg-gray-800 rounded-xl font-bold">Hủy</button>
                <button type="submit" className="px-5 py-2 bg-amber-500 text-gray-950 font-black rounded-xl">Lưu Cài Đặt</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}

export default FeedbackModule
