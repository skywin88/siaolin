import React, { ReactNode, useState, useEffect, useRef, useMemo, useCallback } from 'react'
import {
  FaChartPie,
  FaFilm,
  FaPaintBrush,
  FaBullhorn,
  FaRobot,
  FaUsersCog,
  FaUserFriends,
  FaCrown,
  FaCog,
  FaEye,
  FaSearch,
  FaSun,
  FaMoon,
  FaChevronDown,
  FaChevronRight,
  FaStar,
  FaRegStar,
  FaExternalLinkAlt,
  FaSignOutAlt,
  FaShieldAlt,
  FaBars,
  FaTimes,
} from 'react-icons/fa'
import { useSiteConfig } from 'utils/SiteConfigContext'
import { avatarUrl } from 'utils'
import { cdnAssetUrl } from 'lib/cdn'
import {
  ADMIN_NAV_GROUPS,
  AdminGroupId,
  AdminPageId,
  findAdminGroup,
  findAdminPage,
  isValidAdminPageId,
  searchAdminPages,
} from 'components/admin/nav/adminNavConfig'

// Retained for backwards compatibility with legacy imports
export type AdminTab =
  | 'dashboard'
  | 'content'
  | 'appearance'
  | 'crawler'
  | 'users'
  | 'system'

export type AdminTheme = 'light' | 'dark'

const THEME_STORAGE_KEY = 'meophim_admin_theme_v1'
const PINS_STORAGE_KEY = 'meophim_admin_pins_v1'

export function useAdminTheme(): { theme: AdminTheme; toggleTheme: () => void; setTheme: (t: AdminTheme) => void } {
  const [theme, setThemeState] = useState<AdminTheme>('light')

  useEffect(() => {
    if (typeof window === 'undefined') return
    try {
      const saved = window.localStorage.getItem(THEME_STORAGE_KEY)
      if (saved === 'light' || saved === 'dark') {
        setThemeState(saved)
        return
      }
      const prefersDark =
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-color-scheme: dark)').matches
      setThemeState(prefersDark ? 'dark' : 'light')
    } catch {
      setThemeState('light')
    }
  }, [])

  const setTheme = useCallback((next: AdminTheme) => {
    setThemeState(next)
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, next)
    } catch {
      // ignore storage errors
    }
  }, [])

  const toggleTheme = useCallback(() => {
    setThemeState((prev) => {
      const next: AdminTheme = prev === 'light' ? 'dark' : 'light'
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, next)
      } catch {
        // ignore storage errors
      }
      return next
    })
  }, [])

  return { theme, toggleTheme, setTheme }
}

const GROUP_ICONS: Record<AdminGroupId, React.ComponentType<{ className?: string }>> = {
  overview: FaChartPie,
  movies: FaFilm,
  homepage: FaPaintBrush,
  ads: FaBullhorn,
  crawler: FaRobot,
  users: FaUsersCog,
  watch_together: FaUserFriends,
  revenue: FaCrown,
  system: FaCog,
}

export interface AdminLayoutProps {
  currentPageId: AdminPageId
  onSelectPage: (pageId: AdminPageId) => void
  children: ReactNode
  todayViews?: number
  pendingReports?: number
  adminUsername?: string
  adminAvatar?: string
  onOpenPasswordModal?: () => void
  onLogout?: () => void
  theme?: AdminTheme
  onToggleTheme?: () => void
}

export const AdminLayout: React.FC<AdminLayoutProps> = ({
  currentPageId,
  onSelectPage,
  children,
  todayViews = 0,
  pendingReports = 0,
  adminUsername = 'admin',
  adminAvatar,
  onOpenPasswordModal,
  onLogout,
  theme: controlledTheme,
  onToggleTheme: controlledToggleTheme,
}) => {
  const { config: siteConfig } = useSiteConfig()
  const internalTheme = useAdminTheme()
  const activeTheme = controlledTheme ?? internalTheme.theme
  const handleToggleTheme = controlledToggleTheme ?? internalTheme.toggleTheme

  const activePage = findAdminPage(currentPageId)
  const activeGroup = findAdminGroup(activePage.groupId)

  const [expandedGroups, setExpandedGroups] = useState<Record<AdminGroupId, boolean>>(() => {
    const init = {} as Record<AdminGroupId, boolean>
    ADMIN_NAV_GROUPS.forEach((g) => {
      init[g.id] = g.id === activePage.groupId
    })
    return init
  })

  // Ensure the group of the active page is expanded whenever navigation changes
  useEffect(() => {
    setExpandedGroups((prev) => {
      if (prev[activePage.groupId]) return prev
      return { ...prev, [activePage.groupId]: true }
    })
  }, [activePage.groupId])

  // Pinned favorite pages
  const [pinnedIds, setPinnedIds] = useState<AdminPageId[]>([])
  useEffect(() => {
    if (typeof window === 'undefined') return
    try {
      const raw = window.localStorage.getItem(PINS_STORAGE_KEY)
      if (!raw) return
      const parsed = JSON.parse(raw)
      if (Array.isArray(parsed)) {
        setPinnedIds(parsed.filter((id): id is AdminPageId => isValidAdminPageId(id)))
      }
    } catch {
      // ignore invalid JSON
    }
  }, [])

  const togglePin = useCallback((pageId: AdminPageId) => {
    setPinnedIds((prev) => {
      const exists = prev.includes(pageId)
      const next = exists ? prev.filter((id) => id !== pageId) : [...prev, pageId]
      try {
        window.localStorage.setItem(PINS_STORAGE_KEY, JSON.stringify(next))
      } catch {
        // ignore storage errors
      }
      return next
    })
  }, [])

  // Mobile sidebar drawer
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)

  // Quick Search modal (Ctrl + K)
  const [searchOpen, setSearchOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [selectedSearchIdx, setSelectedSearchIdx] = useState(0)
  const searchInputRef = useRef<HTMLInputElement>(null)

  const searchResults = useMemo(() => searchAdminPages(searchQuery), [searchQuery])

  useEffect(() => {
    setSelectedSearchIdx(0)
  }, [searchQuery, searchOpen])

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setSearchOpen((prev) => !prev)
      } else if (e.key === 'Escape' && searchOpen) {
        e.preventDefault()
        setSearchOpen(false)
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [searchOpen])

  useEffect(() => {
    if (searchOpen) {
      setSearchQuery('')
      window.setTimeout(() => searchInputRef.current?.focus(), 0)
    }
  }, [searchOpen])

  const handleNavigate = (pageId: AdminPageId) => {
    onSelectPage(pageId)
    setMobileMenuOpen(false)
    setSearchOpen(false)
  }

  const handleSearchKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setSelectedSearchIdx((prev) => Math.min(prev + 1, Math.max(0, searchResults.length - 1)))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setSelectedSearchIdx((prev) => Math.max(prev - 1, 0))
    } else if (e.key === 'Enter' && searchResults[selectedSearchIdx]) {
      e.preventDefault()
      handleNavigate(searchResults[selectedSearchIdx].id)
    }
  }

  const toggleGroup = (groupId: AdminGroupId) => {
    setExpandedGroups((prev) => ({ ...prev, [groupId]: !prev[groupId] }))
  }

  const currentLogo =
    siteConfig?.site_logo && siteConfig.site_logo.trim()
      ? cdnAssetUrl(siteConfig.site_logo)
      : cdnAssetUrl('/branding/meo-avatar.webp')

  const siteName = siteConfig?.site_name || 'MeoPhim'

  const sidebarContent = (
    <div className="flex flex-col h-full bg-[var(--adm-surface)] border-r border-[var(--adm-border)]">
      {/* Brand Header */}
      <div className="px-4 py-3.5 border-b border-[var(--adm-border)] flex items-center justify-between gap-2">
        <a
          href="/phimhay?bypass_cache=1"
          target="_blank"
          rel="noopener noreferrer"
          className="flex items-center gap-2.5 min-w-0"
        >
          <img
            src={currentLogo}
            alt={`${siteName} Logo`}
            className="w-8 h-8 rounded object-contain shrink-0 border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] p-0.5"
            onError={(e) => {
              e.currentTarget.onerror = null
              e.currentTarget.src = cdnAssetUrl('/branding/meo-avatar.webp')
            }}
          />
          <div className="min-w-0">
            <div className="adm-serif font-bold text-sm text-[var(--adm-text)] truncate leading-tight">
              {siteName} CMS
            </div>
            <div className="text-[10px] text-[var(--adm-text-muted)] uppercase tracking-wider truncate">
              Quản trị nội dung
            </div>
          </div>
        </a>
        <button
          type="button"
          onClick={() => setMobileMenuOpen(false)}
          className="md:hidden p-1.5 rounded border border-[var(--adm-border)] text-[var(--adm-text-muted)]"
          aria-label="Đóng menu"
        >
          <FaTimes className="text-xs" />
        </button>
      </div>

      {/* Today Views Strip */}
      <div className="mx-3 mt-3 px-3 py-2 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] flex items-center justify-between text-xs">
        <span className="flex items-center gap-1.5 text-[var(--adm-text-muted)]">
          <FaEye className="text-[var(--adm-accent)] text-[11px]" />
          <span>Lượt xem hôm nay</span>
        </span>
        <strong className="font-mono text-[var(--adm-text)]">
          {Number(todayViews || 0).toLocaleString()}
        </strong>
      </div>

      {/* Quick Search Trigger */}
      <div className="px-3 pt-2.5 pb-2">
        <button
          type="button"
          onClick={() => setSearchOpen(true)}
          className="w-full px-3 py-2 rounded border border-[var(--adm-border)] bg-[var(--adm-input-bg)] hover:bg-[var(--adm-hover)] flex items-center justify-between text-xs text-[var(--adm-text-muted)] cursor-pointer"
        >
          <span className="flex items-center gap-2 truncate">
            <FaSearch className="text-[11px] shrink-0" />
            <span className="truncate">Tìm nhanh trang...</span>
          </span>
          <kbd className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] text-[var(--adm-text-muted)] shrink-0">
            Ctrl+K
          </kbd>
        </button>
      </div>

      {/* Navigation Tree */}
      <nav className="flex-1 overflow-y-auto px-3 py-1.5 space-y-3">
        {/* Pinned Pages */}
        {pinnedIds.length > 0 && (
          <div className="pb-2 border-b border-[var(--adm-border)]">
            <div className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--adm-text-muted)] flex items-center gap-1.5">
              <FaStar className="text-[var(--adm-accent)] text-[10px]" />
              <span>Đã ghim</span>
            </div>
            <div className="space-y-0.5">
              {pinnedIds.map((pid) => {
                const page = findAdminPage(pid)
                const isActive = currentPageId === pid
                return (
                  <div
                    key={pid}
                    className={`group flex items-center justify-between rounded text-xs ${
                      isActive
                        ? 'bg-[var(--adm-accent-soft)] text-[var(--adm-accent)] font-semibold border border-[var(--adm-accent)]/40'
                        : 'text-[var(--adm-text)] hover:bg-[var(--adm-hover)] border border-transparent'
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => handleNavigate(pid)}
                      className="flex-1 text-left px-2.5 py-1.5 truncate cursor-pointer"
                    >
                      {page.label}
                    </button>
                    <button
                      type="button"
                      onClick={() => togglePin(pid)}
                      title="Bỏ ghim"
                      className="px-2 py-1.5 text-[var(--adm-accent)] cursor-pointer"
                    >
                      <FaStar className="text-[10px]" />
                    </button>
                  </div>
                )
              })}
            </div>
          </div>
        )}

        {/* 9 Collapsible Groups */}
        <div className="space-y-1">
          {ADMIN_NAV_GROUPS.map((group) => {
            const Icon = GROUP_ICONS[group.id]
            const isExpanded = Boolean(expandedGroups[group.id])
            const hasActiveChild = group.id === activePage.groupId
            const showGroupReportBadge = group.id === 'users' && pendingReports > 0

            return (
              <div key={group.id}>
                <button
                  type="button"
                  onClick={() => toggleGroup(group.id)}
                  className={`w-full flex items-center justify-between px-2.5 py-2 rounded text-xs font-semibold cursor-pointer ${
                    hasActiveChild
                      ? 'text-[var(--adm-accent)] bg-[var(--adm-surface-alt)]'
                      : 'text-[var(--adm-text)] hover:bg-[var(--adm-hover)]'
                  }`}
                >
                  <span className="flex items-center gap-2.5 min-w-0">
                    <Icon
                      className={`text-xs shrink-0 ${
                        hasActiveChild ? 'text-[var(--adm-accent)]' : 'text-[var(--adm-text-muted)]'
                      }`}
                    />
                    <span className="truncate">{group.label}</span>
                  </span>
                  <span className="flex items-center gap-1.5 shrink-0">
                    {showGroupReportBadge && (
                      <span className="px-1.5 py-0.2 rounded bg-[var(--adm-danger-soft)] text-[var(--adm-danger)] border border-[var(--adm-danger)]/40 text-[10px] font-bold">
                        {pendingReports}
                      </span>
                    )}
                    {isExpanded ? (
                      <FaChevronDown className="text-[10px] text-[var(--adm-text-muted)]" />
                    ) : (
                      <FaChevronRight className="text-[10px] text-[var(--adm-text-muted)]" />
                    )}
                  </span>
                </button>

                {isExpanded && (
                  <div className="mt-0.5 ml-3 pl-2.5 border-l border-[var(--adm-border)] space-y-0.5">
                    {group.pages.map((page) => {
                      const isActive = currentPageId === page.id
                      const isPinned = pinnedIds.includes(page.id)
                      const showItemBadge = page.id === 'users.reports' && pendingReports > 0

                      return (
                        <div
                          key={page.id}
                          className={`group flex items-center justify-between rounded text-xs ${
                            isActive
                              ? 'bg-[var(--adm-accent-soft)] text-[var(--adm-accent)] font-semibold border border-[var(--adm-accent)]/40'
                              : 'text-[var(--adm-text-muted)] hover:text-[var(--adm-text)] hover:bg-[var(--adm-hover)] border border-transparent'
                          }`}
                        >
                          <button
                            type="button"
                            onClick={() => handleNavigate(page.id)}
                            className="flex-1 text-left px-2.5 py-1.5 truncate cursor-pointer flex items-center justify-between gap-2"
                          >
                            <span className="truncate">{page.label}</span>
                            {showItemBadge && (
                              <span className="px-1.5 py-0.2 rounded bg-[var(--adm-danger-soft)] text-[var(--adm-danger)] border border-[var(--adm-danger)]/40 text-[10px] font-bold shrink-0">
                                {pendingReports}
                              </span>
                            )}
                          </button>
                          <button
                            type="button"
                            onClick={() => togglePin(page.id)}
                            title={isPinned ? 'Bỏ ghim trang này' : 'Ghim trang này'}
                            className={`px-1.5 py-1.5 cursor-pointer ${
                              isPinned
                                ? 'text-[var(--adm-accent)]'
                                : 'text-[var(--adm-text-muted)] opacity-0 group-hover:opacity-100'
                            }`}
                          >
                            {isPinned ? (
                              <FaStar className="text-[10px]" />
                            ) : (
                              <FaRegStar className="text-[10px]" />
                            )}
                          </button>
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      </nav>

      {/* Bottom Utility */}
      <div className="p-3 border-t border-[var(--adm-border)] space-y-2">
        {onOpenPasswordModal && (
          <button
            type="button"
            onClick={onOpenPasswordModal}
            className="w-full p-2 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] hover:bg-[var(--adm-hover)] flex items-center gap-2.5 text-left cursor-pointer"
            title="Đổi Avatar hoặc Mật khẩu Admin"
          >
            <img
              src={avatarUrl(adminAvatar)}
              alt={adminUsername}
              className="w-8 h-8 rounded-full object-cover border border-[var(--adm-accent)] shrink-0"
              onError={(e) => {
                e.currentTarget.onerror = null
                e.currentTarget.src = cdnAssetUrl('/branding/meo-avatar.webp')
              }}
            />
            <div className="min-w-0 flex-1">
              <div className="text-xs font-bold text-[var(--adm-text)] truncate">
                {adminUsername}
              </div>
              <div className="text-[10px] text-[var(--adm-text-muted)] truncate flex items-center gap-1">
                <FaShieldAlt className="text-[9px] text-[var(--adm-accent)]" />
                <span>Hồ sơ &amp; Đổi mật khẩu</span>
              </div>
            </div>
          </button>
        )}

        <div className="grid grid-cols-2 gap-1.5">
          <a
            href="/phimhay?bypass_cache=1"
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center justify-center gap-1.5 py-1.5 px-2 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)] hover:bg-[var(--adm-hover)] text-[11px] font-medium text-[var(--adm-text)]"
          >
            <FaExternalLinkAlt className="text-[10px] text-[var(--adm-accent)]" />
            <span>Xem Web</span>
          </a>
          {onLogout && (
            <button
              type="button"
              onClick={onLogout}
              className="flex items-center justify-center gap-1.5 py-1.5 px-2 rounded border border-[var(--adm-danger)]/50 bg-[var(--adm-danger-soft)] text-[11px] font-semibold text-[var(--adm-danger)] cursor-pointer"
            >
              <FaSignOutAlt className="text-[10px]" />
              <span>Đăng xuất</span>
            </button>
          )}
        </div>
      </div>
    </div>
  )

  return (
    <div className="adm-root flex min-h-screen" data-theme={activeTheme}>
      {/* Mobile Backdrop */}
      {mobileMenuOpen && (
        <button
          type="button"
          aria-label="Đóng nền"
          onClick={() => setMobileMenuOpen(false)}
          className="fixed inset-0 z-40 md:hidden adm-modal-backdrop cursor-pointer"
        />
      )}

      {/* Single Responsive Sidebar */}
      <aside
        className={`w-64 lg:w-72 h-screen shrink-0 fixed md:sticky top-0 z-50 md:z-auto transition-transform duration-300 ${
          mobileMenuOpen ? 'translate-x-0' : '-translate-x-full'
        } md:translate-x-0`}
      >
        {sidebarContent}
      </aside>

      {/* Main Column */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Topbar */}
        <header className="sticky top-0 z-30 bg-[var(--adm-surface)] border-b border-[var(--adm-border)] px-4 md:px-6 py-3 flex flex-wrap items-center justify-between gap-3">
          {/* Left: Mobile Menu + Breadcrumb */}
          <div className="flex items-center gap-2.5 min-w-0">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              className="md:hidden p-2 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] text-[var(--adm-text)]"
              aria-label="Mở menu điều hướng"
            >
              <FaBars className="text-xs" />
            </button>
            <nav aria-label="Breadcrumb" className="flex items-center gap-2 text-xs min-w-0">
              <span className="hidden sm:inline font-semibold text-[var(--adm-text-muted)] whitespace-nowrap">
                {activeGroup.label}
              </span>
              <span className="hidden sm:inline text-[var(--adm-border)]">/</span>
              <span className="adm-serif font-bold text-sm text-[var(--adm-text)] truncate">
                {activePage.label}
              </span>
            </nav>
          </div>

          {/* Right: Quick Search, Theme Toggle, Profile, Live Site */}
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setSearchOpen(true)}
              className="hidden sm:inline-flex items-center gap-2 px-2.5 py-1.5 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] hover:bg-[var(--adm-hover)] text-xs text-[var(--adm-text-muted)] cursor-pointer"
              title="Tìm nhanh trang (Ctrl + K)"
            >
              <FaSearch className="text-[11px]" />
              <span className="hidden lg:inline">Tìm nhanh</span>
              <kbd className="text-[10px] font-mono px-1 rounded border border-[var(--adm-border)] bg-[var(--adm-surface)]">
                Ctrl+K
              </kbd>
            </button>

            <button
              type="button"
              onClick={handleToggleTheme}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] hover:bg-[var(--adm-hover)] text-xs font-medium text-[var(--adm-text)] cursor-pointer"
              title={activeTheme === 'light' ? 'Chuyển sang giao diện Tối' : 'Chuyển sang giao diện Sáng'}
            >
              {activeTheme === 'light' ? (
                <>
                  <FaMoon className="text-[11px] text-[var(--adm-accent)]" />
                  <span className="hidden sm:inline">Tối</span>
                </>
              ) : (
                <>
                  <FaSun className="text-[11px] text-[var(--adm-accent)]" />
                  <span className="hidden sm:inline">Sáng</span>
                </>
              )}
            </button>

            {onOpenPasswordModal && (
              <button
                type="button"
                onClick={onOpenPasswordModal}
                className="inline-flex items-center gap-2 px-2.5 py-1 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] hover:bg-[var(--adm-hover)] text-xs text-[var(--adm-text)] cursor-pointer"
                title="Đổi Avatar & Mật khẩu Admin"
              >
                <img
                  src={avatarUrl(adminAvatar)}
                  alt={adminUsername}
                  className="w-5 h-5 rounded-full object-cover border border-[var(--adm-accent)]"
                  onError={(e) => {
                    e.currentTarget.onerror = null
                    e.currentTarget.src = cdnAssetUrl('/branding/meo-avatar.webp')
                  }}
                />
                <span className="hidden sm:inline font-semibold">{adminUsername}</span>
              </button>
            )}

            <a
              href="/phimhay?bypass_cache=1"
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-[var(--adm-accent)] text-[var(--adm-accent-fg)] font-semibold text-xs whitespace-nowrap"
            >
              <FaExternalLinkAlt className="text-[10px]" />
              <span className="hidden sm:inline">Xem Web Live</span>
            </a>
          </div>
        </header>

        {/* Page Content */}
        <main className="flex-1 p-4 md:p-6 lg:p-7 max-w-[1600px] w-full mx-auto">
          {children}
        </main>
      </div>

      {/* Quick Search Modal (Ctrl + K) */}
      {searchOpen && (
        <div
          className="fixed inset-0 z-50 adm-modal-backdrop flex items-start justify-center pt-[10vh] p-4"
          onClick={() => setSearchOpen(false)}
        >
          <div
            className="w-full max-w-xl rounded-md border border-[var(--adm-border)] bg-[var(--adm-surface)] overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center gap-2.5 px-4 py-3 border-b border-[var(--adm-border)]">
              <FaSearch className="text-xs text-[var(--adm-text-muted)] shrink-0" />
              <input
                ref={searchInputRef}
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                onKeyDown={handleSearchKeyDown}
                placeholder="Nhập tên trang hoặc từ khóa (VD: phim, cdn, banner, backup, vip...)"
                className="flex-1 text-sm border-0 !border-none !shadow-none !bg-transparent focus:!shadow-none"
              />
              <button
                type="button"
                onClick={() => setSearchOpen(false)}
                className="text-xs px-2 py-0.5 rounded border border-[var(--adm-border)] text-[var(--adm-text-muted)] cursor-pointer"
              >
                Esc
              </button>
            </div>

            <div className="max-h-[55vh] overflow-y-auto divide-y divide-[var(--adm-border)]">
              {searchResults.length === 0 ? (
                <div className="p-6 text-center text-xs text-[var(--adm-text-muted)]">
                  Không tìm thấy trang quản trị nào khớp với &ldquo;{searchQuery}&rdquo;.
                </div>
              ) : (
                searchResults.map((item, idx) => {
                  const isHighlighted = idx === selectedSearchIdx
                  const isPinned = pinnedIds.includes(item.id)
                  return (
                    <div
                      key={item.id}
                      onMouseEnter={() => setSelectedSearchIdx(idx)}
                      className={`flex items-center justify-between gap-3 px-4 py-2.5 ${
                        isHighlighted ? 'bg-[var(--adm-accent-soft)]' : 'bg-[var(--adm-surface)]'
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => handleNavigate(item.id)}
                        className="flex-1 text-left min-w-0 cursor-pointer"
                      >
                        <div className="flex items-center gap-2">
                          <span className="text-[10px] font-semibold uppercase tracking-wider px-1.5 py-0.5 rounded border border-[var(--adm-border)] bg-[var(--adm-surface-alt)] text-[var(--adm-text-muted)]">
                            {item.groupLabel}
                          </span>
                          <span className="text-xs font-bold text-[var(--adm-text)] truncate">
                            {item.label}
                          </span>
                        </div>
                        <p className="text-[11px] text-[var(--adm-text-muted)] truncate mt-0.5">
                          {item.description}
                        </p>
                      </button>
                      <button
                        type="button"
                        onClick={() => togglePin(item.id)}
                        title={isPinned ? 'Bỏ ghim' : 'Ghim trang này'}
                        className="p-1.5 rounded border border-[var(--adm-border)] text-[var(--adm-accent)] cursor-pointer shrink-0"
                      >
                        {isPinned ? <FaStar className="text-xs" /> : <FaRegStar className="text-xs" />}
                      </button>
                    </div>
                  )
                })
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default AdminLayout
