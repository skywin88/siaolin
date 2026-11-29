import React, { useState, useEffect } from 'react'
import api, { extractApiError } from 'utils/api'
import { AdminPagination } from './AdminPagination'
import {
  FaUsersCog,
  FaUserShield,
  FaUserEdit,
  FaBan,
  FaCrown,
  FaCheck,
  FaSearch,
  FaKey,
  FaTrash,
  FaSignOutAlt,
  FaHistory,
  FaComment,
  FaBookmark,
  FaClock,
  FaLaptop,
  FaFilm,
  FaBullhorn,
  FaPaperPlane,
} from 'react-icons/fa'

export const UsersModule: React.FC = () => {
  const [users, setUsers] = useState<any[]>([])
  const [error, setError] = useState<string | null>(null)
  const [searchTerm, setSearchTerm] = useState('')
  const [roleFilter, setRoleFilter] = useState('')
  const [tierFilter, setTierFilter] = useState('')
  const [loading, setLoading] = useState(false)
  const [currentPage, setCurrentPage] = useState(1)
  const [totalPages, setTotalPages] = useState(1)
  const [totalCount, setTotalCount] = useState(0)

  // Modal Sửa User
  const [showEditModal, setShowEditModal] = useState(false)
  const [editingUser, setEditingUser] = useState<any | null>(null)
  const [editForm, setEditForm] = useState<any>({
    name: '',
    email: '',
    account_code: '',
    role: 'user',
    tier: 'free',
    is_banned: false,
    ban_reason: '',
  })
  const [savingUser, setSavingUser] = useState(false)

  // Modal Chi Tiết User (Lịch sử, bookmarks, comments)
  const [showDetailModal, setShowDetailModal] = useState(false)
  const [detailUser, setDetailUser] = useState<any | null>(null)
  const [loadingDetail, setLoadingDetail] = useState(false)

  // Modal Đặt Lại Mật Khẩu
  const [showResetModal, setShowResetModal] = useState(false)
  const [resetTargetUser, setResetTargetUser] = useState<any | null>(null)
  const [newPassword, setNewPassword] = useState('')
  const [mustChangePwd, setMustChangePwd] = useState(true)
  const [resettingPwd, setResettingPwd] = useState(false)

  // Modal Gửi Thông Báo
  const [showNotifModal, setShowNotifModal] = useState(false)
  const [notifForm, setNotifForm] = useState({
    title: '',
    content: '',
    type: 'info',
    target_group: 'all',
    recipient_id: '',
    recipient_username: '',
    action_url: '',
  })
  const [sendingNotif, setSendingNotif] = useState(false)

  const fetchUsers = async (page = currentPage) => {
    setLoading(true)
    setError(null)
    try {
      const res = await api.get(
        `/api/admin-suite/users/?page=${page}&page_size=20&q=${encodeURIComponent(searchTerm)}&role=${roleFilter}&tier=${tierFilter}`
      )
      setUsers(res.data?.results || (Array.isArray(res.data) ? res.data : []))
      setTotalPages(res.data?.pages || 1)
      setTotalCount(res.data?.total ?? (res.data?.results?.length || 0))
    } catch (err: any) {
      console.error(err)
      const errorMsg =
        extractApiError(err) ||
        (err?.status === 401
          ? 'Phiên làm việc quản trị đã hết hạn hoặc không có quyền truy cập.'
          : 'Không thể kết nối đến máy chủ Backend lấy danh sách người dùng. Vui lòng thử lại!')
      setError(errorMsg)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    setCurrentPage(1)
    const timer = setTimeout(() => {
      fetchUsers(1)
    }, 250)
    return () => clearTimeout(timer)
  }, [searchTerm, roleFilter, tierFilter])

  // Thu hồi phiên đăng nhập tức thì
  const handleRevokeSessions = async (user: any) => {
    if (!confirm(`Bạn có chắc muốn đăng xuất tức thì toàn bộ thiết bị của "${user.username}" không?`)) return
    try {
      const res = await api.post(`/api/admin-suite/users/${user.id}/revoke-sessions/`)
      alert(res.data?.detail || 'Đã thu hồi phiên đăng nhập thành công!')
      fetchUsers()
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    }
  }

  // Xóa vĩnh viễn tài khoản
  const handleDeleteUser = async (user: any) => {
    if (!confirm(`CẢNH BÁO: Bạn có chắc muốn XÓA VĨNH VIỄN tài khoản "${user.username}" không? Toàn bộ phiên đăng nhập sẽ bị chặn ngay lập tức!`)) {
      return
    }
    try {
      const res = await api.delete(`/api/admin-suite/users/${user.id}/delete/`)
      alert(res.data?.detail || 'Đã xóa tài khoản!')
      fetchUsers()
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    }
  }

  // Xem chi tiết người dùng
  const handleOpenDetail = async (user: any) => {
    setLoadingDetail(true)
    setShowDetailModal(true)
    try {
      const res = await api.get(`/api/admin-suite/users/${user.id}/`)
      setDetailUser(res.data)
    } catch (e) {
      alert('Không thể tải chi tiết người dùng.')
      setShowDetailModal(false)
    } finally {
      setLoadingDetail(false)
    }
  }

  // Mở modal sửa
  const handleOpenEdit = (user: any) => {
    setEditingUser(user)
    setEditForm({
      name: user.name || user.first_name || '',
      email: user.email || '',
      account_code: user.account_code || '',
      role: user.role || 'user',
      tier: user.tier || 'free',
      tokens: user.tokens || 0,
      is_banned: Boolean(user.is_banned),
      ban_reason: user.ban_reason || '',
    })
    setShowEditModal(true)
  }

  // Lưu sửa
  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!editingUser) return
    setSavingUser(true)
    try {
      await api.put(`/api/admin-suite/users/${editingUser.id}/update/`, editForm)
      setShowEditModal(false)
      fetchUsers()
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    } finally {
      setSavingUser(false)
    }
  }

  const handleOpenResetPassword = (user: any) => {
    setResetTargetUser(user)
    setNewPassword('')
    setMustChangePwd(true)
    setShowResetModal(true)
  }

  const handleSaveResetPassword = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!resetTargetUser || !newPassword.trim()) return
    setResettingPwd(true)
    try {
      const res = await api.post(`/api/admin-suite/users/${resetTargetUser.id}/reset-password/`, {
        new_password: newPassword.trim(),
        must_change_password: mustChangePwd,
      })
      alert(
        (res.data?.detail || 'Đặt lại mật khẩu thành công!') +
          (res.data?.new_password ? `\nMật khẩu mới: ${res.data.new_password}` : '')
      )
      setShowResetModal(false)
      setNewPassword('')
      fetchUsers()
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    } finally {
      setResettingPwd(false)
    }
  }

  const handleOpenNotification = (user: any | null = null) => {
    setNotifForm({
      title: '',
      content: '',
      type: 'info',
      target_group: user ? 'individual' : 'all',
      recipient_id: user ? String(user.id) : '',
      recipient_username: user ? user.username : '',
      action_url: '',
    })
    setShowNotifModal(true)
  }

  const handleSendNotification = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!notifForm.title.trim() || !notifForm.content.trim()) {
      alert('Vui lòng nhập đầy đủ tiêu đề và nội dung thông báo.')
      return
    }
    setSendingNotif(true)
    try {
      const payload: any = {
        title: notifForm.title.trim(),
        content: notifForm.content.trim(),
        type: notifForm.type,
        target_group: notifForm.target_group,
        action_url: notifForm.action_url.trim(),
      }
      if (notifForm.target_group === 'individual') {
        payload.recipient_id = notifForm.recipient_id
      }
      const res = await api.post('/api/admin-suite/notifications/send/', payload)
      alert(res.data?.detail || 'Gửi thông báo thành công!')
      setShowNotifModal(false)
    } catch (err: any) {
      alert('Lỗi gửi thông báo: ' + extractApiError(err))
    } finally {
      setSendingNotif(false)
    }
  }

  return (
    <div className="space-y-6">
      {/* Title */}
      <div>
        <h2 className="text-xl sm:text-2xl font-black gold-gradient-text flex items-center space-x-2">
          <span>Quản Lý Người Dùng &amp; Phân Quyền (RBAC &amp; VIP)</span>
        </h2>
        <p className="text-xs sm:text-sm text-gray-400 mt-1">
          Hệ thống phân quyền 4 cấp (Super Admin, Editor, Moderator, User), hạng thành viên VIP và thu hồi phiên đăng nhập tức thì.
        </p>
      </div>

      {/* RBAC ROLES CARDS */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-3 text-xs">
        <div className="p-4 rounded-xl bg-[#090A10] border border-amber-500/30 space-y-1">
          <div className="flex items-center space-x-2 text-amber-400 font-bold">
            <FaUserShield />
            <span>Super Admin</span>
          </div>
          <p className="text-gray-400 text-[11px]">Toàn quyền hệ thống, bảo mật máy chủ, quảng cáo và cấu hình cốt lõi.</p>
        </div>

        <div className="p-4 rounded-xl bg-[#090A10] border border-blue-500/30 space-y-1">
          <div className="flex items-center space-x-2 text-blue-400 font-bold">
            <FaUserEdit />
            <span>Editor / Uploader</span>
          </div>
          <p className="text-gray-400 text-[11px]">Đăng phim mới, sửa thông tin, tải tập và nguồn phát HLS.</p>
        </div>

        <div className="p-4 rounded-xl bg-[#090A10] border border-purple-500/30 space-y-1">
          <div className="flex items-center space-x-2 text-purple-400 font-bold">
            <FaUsersCog />
            <span>Moderator</span>
          </div>
          <p className="text-gray-400 text-[11px]">Tiếp nhận và sửa link báo lỗi, kiểm duyệt và ẩn bình luận spam.</p>
        </div>

        <div className="p-4 rounded-xl bg-[#090A10] border border-gray-800 space-y-1">
          <div className="flex items-center space-x-2 text-gray-300 font-bold">
            <FaCrown className="text-amber-400" />
            <span>VIP / Premium Member</span>
          </div>
          <p className="text-gray-400 text-[11px]">Tài khoản khán giả nâng cao, tự động miễn toàn bộ quảng cáo video.</p>
        </div>
      </div>

      {/* BỘ LỌC & TÌM KIẾM */}
      <div className="p-4 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl flex flex-wrap items-center justify-between gap-3 text-xs">
        <div className="relative flex-1 max-w-sm">
          <FaSearch className="absolute left-3.5 top-1/2 -translate-y-1/2 text-gray-500" />
          <input
            type="text"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Tìm theo username, email, tên hiển thị..."
            className="w-full pl-9 pr-4 py-2 bg-gray-900 border border-gray-800 rounded-xl text-white placeholder-gray-500 focus:border-amber-500 focus:outline-none"
          />
        </div>

        <div className="flex items-center space-x-2">
          <select
            value={roleFilter}
            onChange={(e) => setRoleFilter(e.target.value)}
            className="bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
          >
            <option value="">-- Mọi vai trò --</option>
            <option value="superadmin">Super Admin</option>
            <option value="editor">Editor</option>
            <option value="moderator">Moderator</option>
            <option value="user">User thường</option>
          </select>

          <select
            value={tierFilter}
            onChange={(e) => setTierFilter(e.target.value)}
            className="bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
          >
            <option value="">-- Hạng thành viên --</option>
            <option value="free">Miễn phí (Có QC)</option>
            <option value="vip">Gói VIP (Không QC)</option>
            <option value="premium">4K Ultra VIP</option>
          </select>

          <button
            type="button"
            onClick={() => handleOpenNotification(null)}
            className="px-3.5 py-2 bg-gradient-to-r from-cyan-600 to-blue-600 hover:brightness-110 text-white font-bold rounded-xl transition text-xs shadow-lg flex items-center space-x-1.5"
            title="Gửi thông báo hệ thống"
          >
            <FaBullhorn />
            <span>Gửi Thông Báo</span>
          </button>
        </div>
      </div>

      {/* BẢNG NGƯỜI DÙNG */}
      <div className="rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-[#0D0E15] border-b border-gray-800 text-gray-400 text-[10px] uppercase font-bold">
              <tr>
                <th className="p-3.5">Người Dùng</th>
                <th className="p-3.5">Email</th>
                <th className="p-3.5">Vai Trò (RBAC)</th>
                <th className="p-3.5">Hạng VIP</th>
                <th className="p-3.5">Ví Token</th>
                <th className="p-3.5">Tổng Xem</th>
                <th className="p-3.5">Trạng Thái</th>
                <th className="p-3.5">Ngày Tham Gia</th>
                <th className="p-3.5 text-right">Thao Tác</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-800/60">
              {loading ? (
                <tr>
                  <td colSpan={9} className="p-8 text-center text-gray-400">Đang tải danh sách người dùng...</td>
                </tr>
              ) : error ? (
                <tr>
                  <td colSpan={9} className="p-8 text-center">
                    <div className="flex flex-col items-center justify-center space-y-3">
                      <div className="p-3 rounded-full bg-rose-500/15 text-rose-400 border border-rose-500/30">
                        <FaBan className="text-lg" />
                      </div>
                      <div className="text-rose-300 font-semibold text-xs sm:text-sm max-w-md">
                        {error}
                      </div>
                      <button
                        type="button"
                        onClick={() => fetchUsers(currentPage)}
                        className="px-4 py-2 bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black rounded-xl transition text-xs shadow-lg shadow-amber-500/20"
                      >
                        Thử lại
                      </button>
                    </div>
                  </td>
                </tr>
              ) : users.length === 0 ? (
                <tr>
                  <td colSpan={9} className="p-8 text-center text-gray-500">Không tìm thấy người dùng phù hợp.</td>
                </tr>
              ) : (
                users.map((u) => {
                  const isSuper = u.role === 'superadmin'
                  const isVip = u.tier === 'vip' || u.tier === 'premium'
                  return (
                    <tr key={u.id} className="hover:bg-gray-900/60 transition">
                      {/* Tên & Avatar */}
                      <td className="p-3.5">
                        <div className="flex items-center space-x-2.5">
                          <div className="w-8 h-8 rounded-full bg-gradient-to-tr from-amber-500 to-amber-600 text-gray-950 font-black text-xs flex items-center justify-center shrink-0">
                            {(u.username || 'U')[0].toUpperCase()}
                          </div>
                          <div>
                            <div className="font-bold text-white flex items-center space-x-1.5">
                              <span>{u.name || u.username}</span>
                              {isSuper && <FaUserShield className="text-amber-400 text-[10px]" />}
                            </div>
                            <div className="flex items-center space-x-1.5 text-[10px] text-gray-500">
                              <span>@{u.username}</span>
                              {u.account_code && (
                                <span className="px-1.5 py-0.2 rounded bg-amber-500/10 text-amber-300 font-mono text-[9px] border border-amber-500/25">
                                  {u.account_code}
                                </span>
                              )}
                            </div>
                          </div>
                        </div>
                      </td>

                      {/* Email */}
                      <td className="p-3.5 text-gray-300 font-mono text-[11px]">{u.email || '—'}</td>

                      {/* Role */}
                      <td className="p-3.5">
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                            isSuper
                              ? 'bg-amber-500/20 text-amber-400 border border-amber-500/30'
                              : u.role === 'editor'
                              ? 'bg-blue-500/20 text-blue-400 border border-blue-500/30'
                              : u.role === 'moderator'
                              ? 'bg-purple-500/20 text-purple-400 border border-purple-500/30'
                              : 'bg-gray-800 text-gray-400'
                          }`}
                        >
                          {u.role_display || u.role}
                        </span>
                      </td>

                      {/* Tier */}
                      <td className="p-3.5">
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                            isVip
                              ? 'bg-gradient-to-r from-amber-500 to-yellow-400 text-gray-950 shadow'
                              : 'bg-gray-800 text-gray-400'
                          }`}
                        >
                          {u.tier_display || u.tier}
                        </span>
                      </td>

                      {/* Token */}
                      <td className="p-3.5 font-mono text-amber-400 font-bold">
                        {u.tokens || 0} Token
                      </td>

                      {/* Tổng Xem */}
                      <td className="p-3.5">
                        <div className="font-mono font-bold text-cyan-300 flex items-center space-x-1">
                          <FaClock className="text-[10px] text-cyan-400 shrink-0" />
                          <span>{u.total_watch_display || '0 phút'}</span>
                        </div>
                        {u.last_device_summary && (
                          <div className="text-[10px] text-gray-500 truncate max-w-[170px]" title={u.last_device_summary}>
                            {u.last_device_summary}
                          </div>
                        )}
                      </td>

                      {/* Status */}
                      <td className="p-3.5 space-y-1">
                        {u.is_online ? (
                          <span className="inline-flex items-center space-x-1 text-emerald-400 font-bold">
                            <span aria-hidden="true">🟢</span>
                            <span>Online</span>
                          </span>
                        ) : (
                          <span className="inline-flex items-center space-x-1 text-gray-400 font-medium">
                            <span aria-hidden="true">⚪</span>
                            <span>Offline</span>
                          </span>
                        )}
                        {u.is_banned && (
                          <div>
                            <span className="px-2 py-0.5 rounded text-[10px] font-black bg-rose-500/20 text-rose-400">
                              ĐÃ BỊ CẤM
                            </span>
                          </div>
                        )}
                      </td>

                      {/* Ngày tham gia */}
                      <td className="p-3.5 text-gray-500 text-[11px]">
                        {u.date_joined ? new Date(u.date_joined).toLocaleDateString('vi-VN') : '—'}
                      </td>

                      {/* Thao tác */}
                      <td className="p-3.5 text-right space-x-1 whitespace-nowrap">
                        <button
                          type="button"
                          onClick={() => handleOpenDetail(u)}
                          className="px-2.5 py-1 rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-300 font-bold transition text-[11px]"
                          title="Xem lịch sử xem & hoạt động"
                        >
                          Chi Tiết
                        </button>
                        <button
                          type="button"
                          onClick={() => handleOpenEdit(u)}
                          className="p-1.5 rounded-lg bg-gray-800 hover:bg-amber-500 hover:text-gray-950 text-gray-300 transition"
                          title="Sửa quyền hạn & Hạng VIP"
                        >
                          <FaUserEdit />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleOpenResetPassword(u)}
                          className="p-1.5 rounded-lg bg-gray-800 hover:bg-emerald-600 text-emerald-400 hover:text-white transition"
                          title="Đặt lại mật khẩu (Argon2)"
                        >
                          <FaKey />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleOpenNotification(u)}
                          className="p-1.5 rounded-lg bg-gray-800 hover:bg-cyan-600 text-cyan-400 hover:text-white transition"
                          title="Gửi thông báo riêng cho người này"
                        >
                          <FaPaperPlane />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleRevokeSessions(u)}
                          className="p-1.5 rounded-lg bg-gray-800 hover:bg-amber-600 text-amber-400 hover:text-white transition"
                          title="Thu hồi phiên đăng nhập tức thì (Kick out)"
                        >
                          <FaSignOutAlt />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDeleteUser(u)}
                          className="p-1.5 rounded-lg bg-gray-800 hover:bg-rose-600 text-gray-400 hover:text-white transition"
                          title="Xóa vĩnh viễn tài khoản"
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

        {/* Phân trang */}
        <AdminPagination
          currentPage={currentPage}
          totalPages={totalPages}
          totalItems={totalCount}
          currentCount={users.length}
          itemName="người dùng"
          onPageChange={(p) => {
            setCurrentPage(p)
            fetchUsers(p)
          }}
        />
      </div>

      {/* MODAL SỬA USER */}
      {showEditModal && editingUser && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/40 rounded-2xl w-full max-w-md p-6 shadow-2xl space-y-4 text-gray-200">
            <h4 className="text-base font-black gold-gradient-text">
              Phân Quyền & Cài Đặt Tài Khoản
            </h4>

            <form onSubmit={handleSaveEdit} className="space-y-3 text-xs">
              <div>
                <label className="block text-gray-400 mb-1">Tên Hiển Thị</label>
                <input
                  type="text"
                  value={editForm.name}
                  onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Email</label>
                <input
                  type="email"
                  value={editForm.email}
                  onChange={(e) => setEditForm({ ...editForm, email: e.target.value })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                />
              </div>

              <div>
                <label className="block text-gray-400 mb-1 font-bold">Mã Định Danh Chat / Liên Hệ Công Việc (Account Code):</label>
                <input
                  type="text"
                  value={editForm.account_code || ''}
                  onChange={(e) => setEditForm({ ...editForm, account_code: e.target.value.toLowerCase().replace(/\s+/g, '') })}
                  placeholder="VD: abcd#1234"
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-amber-300 font-mono text-xs focus:border-amber-500"
                />
                <span className="text-[10px] text-gray-500 mt-1 block">
                  Định dạng: 2-12 ký tự chữ thường + # + 4 chữ số (VD: user#5678, alex#9999).
                </span>
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Vai Trò Hệ Thống (RBAC)</label>
                <select
                  value={editForm.role}
                  onChange={(e) => setEditForm({ ...editForm, role: e.target.value })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                >
                  <option value="user">Khán giả thông thường (User)</option>
                  <option value="moderator">Moderator (Duyệt báo lỗi & bình luận)</option>
                  <option value="editor">Editor (Đăng & sửa kho phim)</option>
                  <option value="admin">Admin (Quản trị viên hệ thống)</option>
                  <option value="superadmin">Super Admin (Toàn quyền hệ thống)</option>
                </select>
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Hạng Thành Viên VIP</label>
                <select
                  value={editForm.tier}
                  onChange={(e) => setEditForm({ ...editForm, tier: e.target.value })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-white"
                >
                  <option value="free">Thành viên Tiêu chuẩn (Có QC)</option>
                  <option value="vip">Gói VIP (Miễn toàn bộ QC)</option>
                  <option value="premium">4K Ultra VIP</option>
                </select>
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Số Dư Token (Xu)</label>
                <input
                  type="number"
                  value={editForm.tokens ?? 0}
                  onChange={(e) => setEditForm({ ...editForm, tokens: parseInt(e.target.value) || 0 })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3 py-2 text-amber-300 font-mono font-bold"
                />
              </div>

              <div className="p-3 rounded-xl bg-gray-900 border border-gray-800 space-y-2">
                <label className="flex items-center space-x-2 cursor-pointer font-bold text-rose-400">
                  <input
                    type="checkbox"
                    checked={editForm.is_banned}
                    onChange={(e) => setEditForm({ ...editForm, is_banned: e.target.checked })}
                    className="rounded border-gray-700 text-rose-500 focus:ring-0"
                  />
                  <span>Cấm Tài Khoản Này (Ban Account)</span>
                </label>
                {editForm.is_banned && (
                  <input
                    type="text"
                    value={editForm.ban_reason}
                    onChange={(e) => setEditForm({ ...editForm, ban_reason: e.target.value })}
                    placeholder="Lý do cấm (Spam, vi phạm cộng đồng)..."
                    className="w-full bg-black/60 border border-rose-500/40 rounded-lg px-2.5 py-1.5 text-white text-[11px]"
                  />
                )}
              </div>

              <div className="flex items-center justify-end space-x-2 pt-3 border-t border-gray-800">
                <button type="button" onClick={() => setShowEditModal(false)} className="px-4 py-2 bg-gray-800 rounded-xl font-bold">Hủy</button>
                <button type="submit" disabled={savingUser} className="px-5 py-2 bg-amber-500 text-gray-950 font-black rounded-xl">
                  {savingUser ? 'Đang Lưu...' : 'Lưu Thay Đổi'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL CHI TIẾT NGƯỜI DÙNG */}
      {showDetailModal && (
        <div className="fixed inset-0 z-50 bg-black/85 backdrop-blur-sm flex items-center justify-center p-4 animate-fade-in">
          <div className="bg-[#0D0E15] border border-amber-500/40 rounded-2xl w-full max-w-2xl max-h-[85vh] overflow-y-auto p-6 shadow-2xl space-y-4 text-gray-200 text-xs">
            <div className="flex items-center justify-between border-b border-gray-800 pb-3">
              <div className="flex items-center space-x-2.5">
                <h4 className="text-base font-black text-white">
                  Hồ Sơ &amp; Hoạt Động Của {detailUser?.username}
                </h4>
                {detailUser && (
                  detailUser.is_online ? (
                    <span className="px-2 py-0.5 rounded-full bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 text-[10px] font-bold">
                      🟢 Online
                    </span>
                  ) : (
                    <span className="px-2 py-0.5 rounded-full bg-gray-800 border border-gray-700 text-gray-400 text-[10px] font-medium">
                      ⚪ Offline
                    </span>
                  )
                )}
              </div>
              <button onClick={() => setShowDetailModal(false)} className="text-gray-400 hover:text-white">✕</button>
            </div>

            {loadingDetail ? (
              <div className="p-8 text-center text-gray-400">Đang tải lịch sử...</div>
            ) : detailUser ? (
              <div className="space-y-4">
                {/* Tổng quan thời lượng xem & thiết bị gần nhất */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                  <div className="p-3 rounded-xl bg-gray-900/90 border border-cyan-500/25">
                    <div className="text-[10px] uppercase text-gray-400 font-bold">Tổng Thời Lượng Xem</div>
                    <div className="text-sm font-black text-cyan-300 font-mono mt-0.5">
                      {detailUser.total_watch_display || '0 phút'}
                    </div>
                  </div>
                  <div className="p-3 rounded-xl bg-gray-900/90 border border-gray-800">
                    <div className="text-[10px] uppercase text-gray-400 font-bold">Thiết Bị Gần Nhất</div>
                    <div className="text-xs font-semibold text-white mt-0.5 truncate" title={detailUser.last_device_summary || ''}>
                      {detailUser.last_device_summary || 'Chưa ghi nhận'}
                    </div>
                  </div>
                  <div className="p-3 rounded-xl bg-gray-900/90 border border-gray-800">
                    <div className="text-[10px] uppercase text-gray-400 font-bold">IP / Hoạt Động Cuối</div>
                    <div className="text-xs font-mono text-amber-300 mt-0.5">
                      {detailUser.last_login_ip || '—'}
                    </div>
                    {detailUser.last_activity_at && (
                      <div className="text-[10px] text-gray-500">
                        {new Date(detailUser.last_activity_at).toLocaleString('vi-VN')}
                      </div>
                    )}
                  </div>
                </div>

                {/* Thiết bị đã đăng nhập / phát video */}
                <div className="space-y-2">
                  <h5 className="font-bold text-amber-300 flex items-center space-x-1.5">
                    <FaLaptop />
                    <span>Thiết Bị &amp; Phiên Hoạt Động ({detailUser.device_sessions?.length || 0})</span>
                  </h5>
                  <div className="space-y-1.5 max-h-36 overflow-y-auto">
                    {detailUser.device_sessions?.length ? (
                      detailUser.device_sessions.map((ds: any, idx: number) => (
                        <div key={ds._id || idx} className="p-2.5 rounded-lg bg-gray-900 border border-gray-800 flex items-center justify-between gap-2">
                          <div>
                            <div className="font-bold text-gray-100">
                              {ds.browser}{ds.browser_version ? ` ${ds.browser_version}` : ''} · {ds.device_model || ds.device_type} ({ds.os}{ds.os_version ? ` ${ds.os_version}` : ''})
                            </div>
                            <div className="text-[10px] text-gray-400 font-mono">
                              IP: {ds.ip_address} · Quốc gia: {ds.country || 'VN'}
                            </div>
                          </div>
                          <span className="text-[10px] text-gray-500 shrink-0">
                            {ds.last_activity_at ? new Date(ds.last_activity_at).toLocaleString('vi-VN') : ''}
                          </span>
                        </div>
                      ))
                    ) : (
                      <div className="p-2.5 rounded-lg bg-gray-900/50 border border-gray-800/70 text-gray-500">
                        Chưa có dữ liệu thiết bị.
                      </div>
                    )}
                  </div>
                </div>

                {/* Thời lượng thực xem từng phim */}
                <div className="space-y-2">
                  <h5 className="font-bold text-cyan-300 flex items-center space-x-1.5">
                    <FaFilm />
                    <span>Thời Lượng Thực Xem Từng Phim ({detailUser.movie_watch_stats?.length || 0})</span>
                  </h5>
                  <div className="space-y-1.5 max-h-40 overflow-y-auto">
                    {detailUser.movie_watch_stats?.length ? (
                      detailUser.movie_watch_stats.map((ms: any, idx: number) => (
                        <div key={ms.movie_id || idx} className="p-2 rounded-lg bg-gray-900 border border-gray-800 flex items-center justify-between gap-2">
                          <span className="font-bold text-gray-200 truncate">{ms.movie_name}</span>
                          <div className="flex items-center space-x-2 shrink-0">
                            <span className="font-mono font-bold text-cyan-300">{ms.watch_display}</span>
                            {ms.last_watched_at && (
                              <span className="text-[10px] text-gray-500">
                                {new Date(ms.last_watched_at).toLocaleDateString('vi-VN')}
                              </span>
                            )}
                          </div>
                        </div>
                      ))
                    ) : (
                      <div className="p-2.5 rounded-lg bg-gray-900/50 border border-gray-800/70 text-gray-500">
                        Chưa có thống kê thời lượng thực xem từng phim.
                      </div>
                    )}
                  </div>
                </div>

                {/* Lịch sử xem phim */}
                <div className="space-y-2">
                  <h5 className="font-bold text-amber-300 flex items-center space-x-1.5">
                    <FaHistory />
                    <span>Lịch Sử Xem Gần Đây ({detailUser.history?.length || 0})</span>
                  </h5>
                  <div className="space-y-1.5 max-h-36 overflow-y-auto">
                    {detailUser.history?.map((h: any, idx: number) => (
                      <div key={idx} className="p-2 rounded-lg bg-gray-900 border border-gray-800 flex items-center justify-between">
                        <span className="font-bold text-gray-200">{h.movie_name} (Tập {h.episode_number})</span>
                        <span className="text-gray-500">{Math.floor(h.current_time / 60)} phút</span>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Tủ phim yêu thích */}
                <div className="space-y-2">
                  <h5 className="font-bold text-amber-300 flex items-center space-x-1.5">
                    <FaBookmark />
                    <span>Tủ Phim Yêu Thích ({detailUser.bookmarks?.length || 0})</span>
                  </h5>
                  <div className="space-y-1.5 max-h-32 overflow-y-auto">
                    {detailUser.bookmarks?.map((b: any, idx: number) => (
                      <div key={idx} className="p-2 rounded-lg bg-gray-900 border border-gray-800">
                        {b.movie_name}
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      )}

      {/* MODAL ĐẶT LẠI MẬT KHẨU */}
      {showResetModal && resetTargetUser && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm animate-fadeIn">
          <div className="w-full max-w-md p-6 rounded-2xl bg-[#0F1017] border border-amber-500/30 shadow-2xl text-xs space-y-4">
            <div className="flex items-center justify-between border-b border-gray-800 pb-3">
              <h3 className="text-base font-bold text-white flex items-center space-x-2">
                <FaKey className="text-emerald-400" />
                <span>Đặt Lại Mật Khẩu: {resetTargetUser.username}</span>
              </h3>
              <button
                type="button"
                onClick={() => setShowResetModal(false)}
                className="text-gray-400 hover:text-white"
              >
                ✕
              </button>
            </div>

            <form onSubmit={handleSaveResetPassword} className="space-y-4">
              <div>
                <label className="block text-gray-400 mb-1">Mật khẩu mới (Tối thiểu 6 ký tự)</label>
                <div className="flex space-x-2">
                  <input
                    type="text"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    required
                    minLength={6}
                    placeholder="Nhập mật khẩu mới..."
                    className="flex-1 px-3 py-2 bg-gray-900 border border-gray-800 rounded-xl text-white focus:border-amber-500 focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => {
                      const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789!@#$%^&*'
                      let pwd = ''
                      for (let i = 0; i < 12; i++) {
                        pwd += chars.charAt(Math.floor(Math.random() * chars.length))
                      }
                      setNewPassword(pwd)
                    }}
                    className="px-3 py-2 bg-gray-800 hover:bg-gray-700 text-amber-400 rounded-xl font-bold whitespace-nowrap"
                  >
                    Tạo Ngẫu Nhiên
                  </button>
                </div>
              </div>

              <div className="flex items-center space-x-2 p-3 rounded-xl bg-gray-900/60 border border-gray-800">
                <input
                  type="checkbox"
                  id="must_change_pwd"
                  checked={mustChangePwd}
                  onChange={(e) => setMustChangePwd(e.target.checked)}
                  className="rounded border-gray-700 text-amber-500 focus:ring-amber-500"
                />
                <label htmlFor="must_change_pwd" className="text-gray-300 cursor-pointer">
                  Bắt buộc đổi mật khẩu ở lần đăng nhập tiếp theo
                </label>
              </div>

              <p className="text-[11px] text-amber-400/80 leading-relaxed">
                * Thao tác này sẽ tự động mã hóa bằng thuật toán Argon2, tăng token_version và thu hồi ngay lập tức mọi phiên đăng nhập / WebSocket đang kết nối của người dùng.
              </p>

              <div className="flex justify-end space-x-2 pt-2 border-t border-gray-800">
                <button
                  type="button"
                  onClick={() => setShowResetModal(false)}
                  className="px-4 py-2 bg-gray-800 hover:bg-gray-700 rounded-xl font-bold text-gray-300"
                >
                  Hủy
                </button>
                <button
                  type="submit"
                  disabled={resettingPwd}
                  className="px-5 py-2 bg-emerald-600 hover:bg-emerald-500 text-white rounded-xl font-bold transition disabled:opacity-50"
                >
                  {resettingPwd ? 'Đang lưu...' : 'Xác Nhận Đổi Mật Khẩu'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL GỬI THÔNG BÁO */}
      {showNotifModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm animate-fadeIn">
          <div className="w-full max-w-lg p-6 rounded-2xl bg-[#0F1017] border border-cyan-500/30 shadow-2xl text-xs space-y-4">
            <div className="flex items-center justify-between border-b border-gray-800 pb-3">
              <h3 className="text-base font-bold text-white flex items-center space-x-2">
                <FaBullhorn className="text-cyan-400" />
                <span>
                  {notifForm.target_group === 'individual'
                    ? `Gửi Thông Báo Riêng: ${notifForm.recipient_username || notifForm.recipient_id}`
                    : 'Phát Thông Báo Hệ Thống'}
                </span>
              </h3>
              <button
                type="button"
                onClick={() => setShowNotifModal(false)}
                className="text-gray-400 hover:text-white"
              >
                ✕
              </button>
            </div>

            <form onSubmit={handleSendNotification} className="space-y-3.5">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-gray-400 mb-1">Đối tượng nhận</label>
                  <select
                    value={notifForm.target_group}
                    onChange={(e) => setNotifForm({ ...notifForm, target_group: e.target.value })}
                    className="w-full px-3 py-2 bg-gray-900 border border-gray-800 rounded-xl text-white focus:border-cyan-500 focus:outline-none"
                  >
                    <option value="all">Toàn bộ thành viên (All)</option>
                    <option value="vip">Chỉ thành viên VIP / Premium</option>
                    <option value="staff">Nhân sự &amp; Quản trị viên</option>
                    <option value="individual">Cá nhân người dùng cụ thể</option>
                  </select>
                </div>

                <div>
                  <label className="block text-gray-400 mb-1">Cấp độ thông báo</label>
                  <select
                    value={notifForm.type}
                    onChange={(e) => setNotifForm({ ...notifForm, type: e.target.value })}
                    className="w-full px-3 py-2 bg-gray-900 border border-gray-800 rounded-xl text-white focus:border-cyan-500 focus:outline-none"
                  >
                    <option value="info">Thông tin (Xanh lam)</option>
                    <option value="warning">Cảnh báo (Vàng)</option>
                    <option value="urgent">Khẩn cấp / Quan trọng (Đỏ)</option>
                  </select>
                </div>
              </div>

              {notifForm.target_group === 'individual' && (
                <div>
                  <label className="block text-gray-400 mb-1">ID Người nhận</label>
                  <input
                    type="text"
                    value={notifForm.recipient_id}
                    onChange={(e) => setNotifForm({ ...notifForm, recipient_id: e.target.value })}
                    required
                    placeholder="Nhập ID người dùng..."
                    className="w-full px-3 py-2 bg-gray-900 border border-gray-800 rounded-xl text-white focus:border-cyan-500 focus:outline-none"
                  />
                </div>
              )}

              <div>
                <label className="block text-gray-400 mb-1">Tiêu đề thông báo</label>
                <input
                  type="text"
                  value={notifForm.title}
                  onChange={(e) => setNotifForm({ ...notifForm, title: e.target.value })}
                  required
                  placeholder="Nhập tiêu đề thông báo..."
                  className="w-full px-3 py-2 bg-gray-900 border border-gray-800 rounded-xl text-white focus:border-cyan-500 focus:outline-none"
                />
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Nội dung chi tiết</label>
                <textarea
                  rows={3}
                  value={notifForm.content}
                  onChange={(e) => setNotifForm({ ...notifForm, content: e.target.value })}
                  required
                  placeholder="Nhập nội dung thông báo gửi tới người dùng..."
                  className="w-full px-3 py-2 bg-gray-900 border border-gray-800 rounded-xl text-white focus:border-cyan-500 focus:outline-none resize-none"
                />
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Liên kết hành động (Tùy chọn, VD: /tai-khoan)</label>
                <input
                  type="text"
                  value={notifForm.action_url}
                  onChange={(e) => setNotifForm({ ...notifForm, action_url: e.target.value })}
                  placeholder="/tai-khoan hoặc https://..."
                  className="w-full px-3 py-2 bg-gray-900 border border-gray-800 rounded-xl text-white focus:border-cyan-500 focus:outline-none"
                />
              </div>

              <div className="flex justify-end space-x-2 pt-2 border-t border-gray-800">
                <button
                  type="button"
                  onClick={() => setShowNotifModal(false)}
                  className="px-4 py-2 bg-gray-800 hover:bg-gray-700 rounded-xl font-bold text-gray-300"
                >
                  Hủy
                </button>
                <button
                  type="submit"
                  disabled={sendingNotif}
                  className="px-5 py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-xl font-bold transition disabled:opacity-50"
                >
                  {sendingNotif ? 'Đang gửi...' : 'Gửi Thông Báo'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}

export default UsersModule
