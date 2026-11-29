export type AdminGroupId =
  | 'overview'
  | 'movies'
  | 'homepage'
  | 'ads'
  | 'crawler'
  | 'users'
  | 'watch_together'
  | 'revenue'
  | 'system'

export type AdminPageId =
  // 1. Tổng quan
  | 'overview.dashboard'
  | 'overview.audit'
  // 2. Kho phim
  | 'movies.list'
  | 'movies.sources'
  | 'movies.taxonomy'
  | 'movies.collections'
  | 'movies.actors'
  // 3. Trang chủ
  | 'homepage.hero'
  | 'homepage.theme'
  | 'homepage.spotlight'
  | 'homepage.footer'
  // 4. Quảng cáo
  | 'ads.page'
  | 'ads.player'
  | 'ads.video'
  | 'ads.popup'
  | 'ads.vip_promo'
  // 5. Thu thập phim
  | 'crawler.auto'
  // 6. Người dùng
  | 'users.accounts'
  | 'users.comments'
  | 'users.chat'
  | 'users.reports'
  // 7. Xem cùng nhau
  | 'wt.rooms'
  | 'wt.moderation'
  | 'wt.settings'
  // 8. Doanh thu
  | 'revenue.vip'
  // 9. Hệ thống
  | 'system.branding'
  | 'system.player'
  | 'system.cdn'
  | 'system.security'
  | 'system.cache'

export interface AdminNavPage {
  id: AdminPageId
  groupId: AdminGroupId
  label: string
  description: string
  keywords: string[]
}

export interface AdminNavGroup {
  id: AdminGroupId
  label: string
  pages: AdminNavPage[]
}

export const DEFAULT_ADMIN_PAGE_ID: AdminPageId = 'overview.dashboard'

export const ADMIN_NAV_GROUPS: AdminNavGroup[] = [
  {
    id: 'overview',
    label: 'Tổng quan',
    pages: [
      {
        id: 'overview.dashboard',
        groupId: 'overview',
        label: 'Bảng điều khiển',
        description: 'Tổng hợp chỉ số vận hành, biểu đồ lượt xem, bảng xếp hạng phim và tình trạng hệ thống.',
        keywords: ['dashboard', 'tong quan', 'bang dieu khien', 'ccu', 'home', 'analytics', 'thong ke', 'luot xem', 'views', 'bieu do', 'ranking'],
      },
      {
        id: 'overview.audit',
        groupId: 'overview',
        label: 'Nhật ký quản trị',
        description: 'Theo dõi lịch sử thao tác quản trị và kiểm toán an ninh.',
        keywords: ['audit', 'nhat ky', 'log', 'kiem toan', 'lich su'],
      },
    ],
  },
  {
    id: 'movies',
    label: 'Kho phim',
    pages: [
      {
        id: 'movies.list',
        groupId: 'movies',
        label: 'Danh sách phim',
        description: 'Thêm, sửa, xóa và xuất bản phim lẻ, phim bộ, hoạt hình.',
        keywords: ['phim', 'movies', 'danh sach phim', 'them phim', 'sua phim'],
      },
      {
        id: 'movies.sources',
        groupId: 'movies',
        label: 'Tập phim & nguồn phát',
        description: 'Quản lý danh sách tập, link m3u8/embed và máy chủ phát.',
        keywords: ['tap phim', 'episodes', 'sources', 'nguon phat', 'm3u8', 'embed'],
      },
      {
        id: 'movies.taxonomy',
        groupId: 'movies',
        label: 'Thể loại & quốc gia',
        description: 'Danh mục thể loại, quốc gia và thứ tự hiển thị.',
        keywords: ['the loai', 'quoc gia', 'genre', 'country', 'taxonomy', 'danh muc'],
      },
      {
        id: 'movies.collections',
        groupId: 'movies',
        label: 'Tuyển tập chủ đề',
        description: 'Tạo và sắp xếp các tuyển tập phim theo chủ đề nổi bật.',
        keywords: ['tuyen tap', 'chu de', 'collections', 'bo suu tap', 'playlist'],
      },
      {
        id: 'movies.actors',
        groupId: 'movies',
        label: 'Diễn viên',
        description: 'Hồ sơ diễn viên, đạo diễn, ảnh đại diện, tiểu sử và đồng bộ dữ liệu.',
        keywords: ['dien vien', 'dao dien', 'actors', 'people', 'cast', 'dong bo dien vien', 'people sync', 'cast sync'],
      },
    ],
  },
  {
    id: 'homepage',
    label: 'Trang chủ',
    pages: [
      {
        id: 'homepage.hero',
        groupId: 'homepage',
        label: 'Hero banner',
        description: 'Cấu hình phim nổi bật, ảnh bìa, quét ảnh nét HD và bố cục đầu trang chủ.',
        keywords: ['hero', 'banner', 'slide', 'trang chu', 'noi bat', 'hd scan', 'quet anh', 'poster', 'backdrop', 'tmdb'],
      },
      {
        id: 'homepage.theme',
        groupId: 'homepage',
        label: 'Màu sắc & theme',
        description: 'Tùy chỉnh bảng màu, phông chữ và phong cách hiển thị người xem.',
        keywords: ['theme', 'mau sac', 'giao dien', 'color', 'appearance'],
      },
      {
        id: 'homepage.spotlight',
        groupId: 'homepage',
        label: 'Spotlight & cộng đồng',
        description: 'Cấu hình mục đề cử nổi bật và khu vực cộng đồng trang chủ.',
        keywords: ['spotlight', 'cong dong', 'community', 'de cu'],
      },
      {
        id: 'homepage.footer',
        groupId: 'homepage',
        label: 'Chân trang',
        description: 'Quản lý cột liên kết, mạng xã hội, hotline hỗ trợ và bản quyền.',
        keywords: ['footer', 'chan trang', 'lien he', 'dmca', 'social'],
      },
    ],
  },
  {
    id: 'ads',
    label: 'Quảng cáo',
    pages: [
      {
        id: 'ads.page',
        groupId: 'ads',
        label: 'Banner trên trang',
        description: 'Banner đầu trang, chân trang, giữa kệ phim và thanh dính lề.',
        keywords: ['banner', 'quang cao', 'ads', 'header', 'footer', 'sticky', 'catfish'],
      },
      {
        id: 'ads.player',
        groupId: 'ads',
        label: 'Banner trong trình phát',
        description: 'Thẻ khi tạm dừng, banner đáy khung phát và dưới trình phát.',
        keywords: ['player ad', 'pause', 'overlay', 'trinh phat', 'banner player'],
      },
      {
        id: 'ads.video',
        groupId: 'ads',
        label: 'Video quảng cáo',
        description: 'Quảng cáo video trước phim (Pre-roll), giữa phim (Mid-roll) và sau phim.',
        keywords: ['video ad', 'preroll', 'midroll', 'postroll', 'vast'],
      },
      {
        id: 'ads.popup',
        groupId: 'ads',
        label: 'Popup & popunder',
        description: 'Hộp thoại nổi, popunder mở trang nền và cấu hình 10 nút tương tác.',
        keywords: ['popup', 'popunder', 'modal', '10 nut', 'hero trigger'],
      },
      {
        id: 'ads.vip_promo',
        groupId: 'ads',
        label: 'Banner khuyến mãi VIP',
        description: 'Thiết kế banner kêu gọi nâng cấp VIP trên toàn trang.',
        keywords: ['vip promo', 'khuyen mai vip', 'nang cap vip'],
      },
    ],
  },
  {
    id: 'crawler',
    label: 'Thu thập phim',
    pages: [
      {
        id: 'crawler.auto',
        groupId: 'crawler',
        label: 'Cào phim & Máy chủ nguồn',
        description: 'Lập lịch thu thập phim tự động và điều khiển tiến trình từng máy chủ nguồn.',
        keywords: ['crawler', 'cao phim', 'tu dong', 'kkphim', 'ophim', 'sync', 'server', 'may chu nguon', 'node', 'crawl job'],
      },
    ],
  },
  {
    id: 'users',
    label: 'Người dùng',
    pages: [
      {
        id: 'users.accounts',
        groupId: 'users',
        label: 'Tài khoản & phân quyền',
        description: 'Quản lý thành viên, khóa tài khoản, cấp quyền quản trị và VIP.',
        keywords: ['users', 'tai khoan', 'phan quyen', 'member', 'role'],
      },
      {
        id: 'users.comments',
        groupId: 'users',
        label: 'Bình luận',
        description: 'Kiểm duyệt, ẩn hoặc xóa bình luận của khán giả trên phim.',
        keywords: ['comments', 'binh luan', 'kiem duyet'],
      },
      {
        id: 'users.chat',
        groupId: 'users',
        label: 'Hỗ trợ trực tuyến',
        description: 'Trả lời tin nhắn hỗ trợ và quản lý kênh trò chuyện cộng đồng.',
        keywords: ['chat', 'ho tro', 'tin nhan', 'support'],
      },
      {
        id: 'users.reports',
        groupId: 'users',
        label: 'Báo lỗi phim',
        description: 'Tiếp nhận và xử lý báo cáo lỗi link phim, phụ đề, âm thanh.',
        keywords: ['reports', 'bao loi', 'feedback', 'loi phim'],
      },
    ],
  },
  {
    id: 'watch_together',
    label: 'Xem cùng nhau',
    pages: [
      {
        id: 'wt.rooms',
        groupId: 'watch_together',
        label: 'Phòng đang hoạt động',
        description: 'Giám sát trực tiếp các phòng Xem Cùng Nhau đang mở.',
        keywords: ['watch together', 'xem cung nhau', 'phong', 'rooms', 'live'],
      },
      {
        id: 'wt.moderation',
        groupId: 'watch_together',
        label: 'Xử phạt',
        description: 'Cấm chat, khóa phòng và danh sách vi phạm trong Xem Cùng Nhau.',
        keywords: ['moderation', 'xu phat', 'cam chat', 'ban', 'kick'],
      },
      {
        id: 'wt.settings',
        groupId: 'watch_together',
        label: 'Cấu hình',
        description: 'Giới hạn số phòng, số người tham gia và quy tắc đồng bộ phát.',
        keywords: ['watch together settings', 'cau hinh xem cung nhau', 'room limit'],
      },
    ],
  },
  {
    id: 'revenue',
    label: 'Doanh thu',
    pages: [
      {
        id: 'revenue.vip',
        groupId: 'revenue',
        label: 'Gói VIP & thanh toán',
        description: 'Cấu hình gói thành viên VIP, giao dịch nạp và doanh thu.',
        keywords: ['vip', 'doanh thu', 'thanh toan', 'monetization', 'billing', 'payment'],
      },
    ],
  },
  {
    id: 'system',
    label: 'Hệ thống',
    pages: [
      {
        id: 'system.branding',
        groupId: 'system',
        label: 'Thương hiệu website',
        description: 'Tên website, khẩu hiệu slogan, logo và biểu tượng favicon.',
        keywords: ['branding', 'thuong hieu', 'logo', 'favicon', 'site name'],
      },
      {
        id: 'system.player',
        groupId: 'system',
        label: 'Trang xem phim & trình phát',
        description: 'Thông báo VPN/DNS, hướng dẫn đổi server và banner đầu khung phát.',
        keywords: ['player', 'trinh phat', 'vpn notice', 'watch page'],
      },
      {
        id: 'system.cdn',
        groupId: 'system',
        label: 'CDN & phát video',
        description: 'Cấu hình Dynamic Single CDN, proxy ảnh/HLS và chế độ khẩn cấp.',
        keywords: ['cdn', 'hls', 'proxy', 'video', 'emergency'],
      },
      {
        id: 'system.security',
        groupId: 'system',
        label: 'Bảo mật & chặn IP',
        description: 'Giám sát luồng truy cập và danh sách IP bị chặn (Blacklist).',
        keywords: ['security', 'bao mat', 'chan ip', 'ip blacklist', 'firewall'],
      },
      {
        id: 'system.cache',
        groupId: 'system',
        label: 'Cache & sao lưu',
        description: 'Xóa bộ nhớ đệm theo phân vùng và tải bản sao lưu cơ sở dữ liệu.',
        keywords: ['cache', 'sao luu', 'backup', 'sqlite', 'purge'],
      },
    ],
  },
]

export const ALL_ADMIN_PAGES: AdminNavPage[] = ADMIN_NAV_GROUPS.flatMap((g) => g.pages)

const PAGE_MAP = new Map<AdminPageId, AdminNavPage>(ALL_ADMIN_PAGES.map((p) => [p.id, p]))
const GROUP_MAP = new Map<AdminGroupId, AdminNavGroup>(ADMIN_NAV_GROUPS.map((g) => [g.id, g]))

export function isValidAdminPageId(value: string | undefined | null): value is AdminPageId {
  if (!value) return false
  return PAGE_MAP.has(value as AdminPageId)
}

export function findAdminPage(id: AdminPageId): AdminNavPage {
  return PAGE_MAP.get(id) || ALL_ADMIN_PAGES[0]
}

export function findAdminGroup(groupId: AdminGroupId): AdminNavGroup {
  return GROUP_MAP.get(groupId) || ADMIN_NAV_GROUPS[0]
}

function normalizeSearchText(str: string): string {
  return str
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/đ/g, 'd')
    .trim()
}

export function searchAdminPages(query: string): Array<AdminNavPage & { groupLabel: string }> {
  const q = normalizeSearchText(query)
  const enriched = ALL_ADMIN_PAGES.map((p) => ({
    ...p,
    groupLabel: findAdminGroup(p.groupId).label,
  }))
  if (!q) return enriched
  return enriched.filter((p) => {
    const haystack = normalizeSearchText(
      `${p.label} ${p.description} ${p.groupLabel} ${p.keywords.join(' ')} ${p.id}`
    )
    return haystack.includes(q)
  })
}

export function resolveLegacyTabToPageId(tab?: string, sub?: string): AdminPageId {
  const t = String(tab || '').toLowerCase()
  const s = String(sub || '').toLowerCase()

  if (isValidAdminPageId(t)) return t

  // Merged page aliases (keep old bookmarks & links working)
  if (t === 'overview.analytics') return 'overview.dashboard'
  if (t === 'crawler.people') return 'movies.actors'
  if (t === 'crawler.hd_scan') return 'homepage.hero'
  if (t === 'crawler.servers') return 'crawler.auto'

  if (t === 'dashboard' || !t) return 'overview.dashboard'
  if (t === 'movies') return 'movies.list'
  if (t === 'sources') return 'movies.sources'
  if (t === 'collections') return 'movies.collections'
  if (t === 'taxonomy') {
    if (s === 'collections') return 'movies.collections'
    if (s === 'people') return 'movies.actors'
    return 'movies.taxonomy'
  }
  if (t === 'content') {
    if (s === 'sources') return 'movies.sources'
    if (s === 'collections') return 'movies.collections'
    if (s === 'taxonomy') return 'movies.taxonomy'
    return 'movies.list'
  }
  if (t === 'appearance') {
    if (s === 'theme') return 'homepage.theme'
    if (s === 'vip_promo') return 'ads.vip_promo'
    if (s === 'spotlight_community') return 'homepage.spotlight'
    if (s === 'footer') return 'homepage.footer'
    if (s === 'hd_scan') return 'homepage.hero'
    return 'homepage.hero'
  }
  if (t === 'ads' || t === 'ads_promo' || t === 'vip_promo') {
    if (t === 'vip_promo' || s === 'vip_promo') return 'ads.vip_promo'
    if (s === 'popunder_10') return 'ads.popup'
    return 'ads.page'
  }
  if (t === 'crawler' || t === 'media') {
    if (s === 'hd_scan') return 'homepage.hero'
    if (s === 'people_sync') return 'movies.actors'
    return 'crawler.auto'
  }
  if (t === 'feedback') return 'users.reports'
  if (t === 'chat') return 'users.chat'
  if (t === 'users') {
    if (s === 'comments') return 'users.comments'
    if (s === 'reports') return 'users.reports'
    if (s === 'chat') return 'users.chat'
    return 'users.accounts'
  }
  if (t === 'monetization') return 'revenue.vip'
  if (t === 'system' || t === 'settings') {
    if (s === 'ip_blacklist' || s === 'security') return 'system.security'
    if (s === 'cache_backup' || s === 'cache') return 'system.cache'
    return 'system.branding'
  }
  return DEFAULT_ADMIN_PAGE_ID
}
