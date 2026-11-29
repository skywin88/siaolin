/**
 * MeoPhim Client-Side Taxonomy Memory Cache (L9 Commercial Standard)
 * Cache dữ liệu thể loại, quốc gia, năm và danh mục điều hướng trong RAM trình duyệt.
 * Đảm bảo Menu 3 gạch (Drawer) và Khung tìm kiếm (Search Modal) mở tức thì (< 16ms),
 * loại bỏ hoàn toàn các request trùng lặp và triệt tiêu giật lag trên mobile.
 */

import { baseUrl, sanitizeHttpUrl } from 'utils'

export interface TaxonomyItem {
    label: string
    slug: string
}

export interface HeaderCategoryItem {
    id: string
    label: string
    href: string
    icon?: string
    badge?: string
}

export interface TaxonomyData {
    genres: TaxonomyItem[]
    countries: TaxonomyItem[]
    years: number[]
    header_categories: HeaderCategoryItem[]
    trending_keywords?: (string | { label: string; href?: string })[]
}

let cachedTaxonomy: TaxonomyData | null = null
let cachedTaxonomyTimestamp = 0
let pendingFetchPromise: Promise<TaxonomyData | null> | null = null
export const TAXONOMY_RAM_TTL_MS = 60_000

export const TAXONOMY_UPDATED_EVENT = 'meophim:taxonomy-updated'

export const DEFAULT_TAXONOMY: TaxonomyData = {
    genres: [
        { label: 'Hành Động', slug: 'hanh-dong' },
        { label: 'Cổ Trang', slug: 'co-trang' },
        { label: 'Chiến Tranh', slug: 'chien-tranh' },
        { label: 'Viễn Tưởng', slug: 'vien-tuong' },
        { label: 'Kinh Dị', slug: 'kinh-di' },
        { label: 'Tài Liệu', slug: 'tai-lieu' },
        { label: 'Tình Cảm', slug: 'tinh-cam' },
        { label: 'Hoạt Hình', slug: 'hoat-hinh' },
        { label: 'Võ Thuật', slug: 'vo-thuat' },
        { label: 'Hài Hước', slug: 'hai-huoc' },
        { label: 'Tâm Lý', slug: 'tam-ly' },
        { label: 'Phiêu Lưu', slug: 'phieu-luu' },
        { label: 'Bí Ẩn', slug: 'bi-an' },
        { label: 'Chính Kịch', slug: 'chinh-kich' },
        { label: 'Gia Đình', slug: 'gia-dinh' },
        { label: 'Hình Sự', slug: 'hinh-su' },
        { label: 'Học Đường', slug: 'hoc-duong' },
        { label: 'Khoa Học', slug: 'khoa-hoc' },
        { label: 'Kinh Điển', slug: 'kinh-dien' },
        { label: 'Lịch Sử', slug: 'lich-su' },
        { label: 'Miền Tây', slug: 'mien-tay' },
        { label: 'Phim 18+', slug: 'phim-18' },
        { label: 'Phim Ngắn', slug: 'phim-ngan' },
        { label: 'Thần Thoại', slug: 'than-thoai' },
        { label: 'Thể Thao', slug: 'the-thao' },
        { label: 'Trẻ Em', slug: 'tre-em' },
        { label: 'Âm Nhạc', slug: 'am-nhac' },
    ],
    countries: [
        { label: 'Trung Quốc', slug: 'trung-quoc' },
        { label: 'Hàn Quốc', slug: 'han-quoc' },
        { label: 'Âu Mỹ', slug: 'au-my' },
        { label: 'Việt Nam', slug: 'viet-nam' },
        { label: 'Nhật Bản', slug: 'nhat-ban' },
        { label: 'Thái Lan', slug: 'thai-lan' },
        { label: 'Đài Loan', slug: 'dai-loan' },
        { label: 'Hồng Kông', slug: 'hong-kong' },
        { label: 'Ấn Độ', slug: 'an-do' },
        { label: 'Anh', slug: 'anh' },
        { label: 'Pháp', slug: 'phap' },
        { label: 'Canada', slug: 'canada' },
        { label: 'Đức', slug: 'duc' },
        { label: 'Tây Ban Nha', slug: 'tay-ban-nha' },
        { label: 'Nga', slug: 'nga' },
        { label: 'Úc', slug: 'uc' },
    ],
    years: [2026, 2025, 2024, 2023, 2022, 2021, 2020, 2019, 2018],
    header_categories: [
        { id: 'phim-le', label: 'Phim Lẻ', href: '/loc-phim?type=single' },
        { id: 'phim-bo', label: 'Phim Bộ', href: '/loc-phim?type=series' },
        { id: 'hoat-hinh', label: 'Hoạt Hình', href: '/loc-phim?type=hoathinh' },
        { id: 'tv-shows', label: 'TV Shows', href: '/loc-phim?type=tvshows' },
    ],
}

/**
 * Xóa RAM cache Taxonomy và phát sự kiện để Header / Bộ lọc tự đồng bộ lại ngay lập tức.
 */
export function invalidateTaxonomyCache(): void {
    cachedTaxonomy = null
    cachedTaxonomyTimestamp = 0
    pendingFetchPromise = null
    if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent(TAXONOMY_UPDATED_EVENT))
    }
}

/**
 * Lấy dữ liệu Taxonomy từ RAM Cache nếu đã có; nếu chưa có sẽ gọi API duy nhất 1 lần.
 * Hỗ trợ deduplication: Nhiều component gọi cùng lúc chỉ tạo 1 request mạng duy nhất.
 */
export async function getTaxonomy(forceRefresh = false): Promise<TaxonomyData> {
    const now = Date.now()
    if (!forceRefresh && cachedTaxonomy && (now - cachedTaxonomyTimestamp < TAXONOMY_RAM_TTL_MS)) {
        return cachedTaxonomy
    }

    if (!forceRefresh && pendingFetchPromise) {
        const res = await pendingFetchPromise
        return res || DEFAULT_TAXONOMY
    }

    if (typeof window === 'undefined') {
        return DEFAULT_TAXONOMY
    }

    pendingFetchPromise = (async () => {
        try {
            const controller = new AbortController()
            const timer = setTimeout(() => controller.abort(), 5000)
            const endpoint = `${baseUrl}/api/movies/taxonomy/`
            const resp = await fetch(endpoint, {
                signal: controller.signal,
                cache: forceRefresh ? 'no-store' : 'default',
                headers: { Accept: 'application/json' },
            })
            clearTimeout(timer)

            if (!resp.ok) {
                return DEFAULT_TAXONOMY
            }

            const data = await resp.json()
            if (data && typeof data === 'object') {
                const parsed: TaxonomyData = {
                    genres: Array.isArray(data.genres) && data.genres.length > 0 ? data.genres : DEFAULT_TAXONOMY.genres,
                    countries:
                        Array.isArray(data.countries) && data.countries.length > 0
                            ? data.countries
                            : DEFAULT_TAXONOMY.countries,
                    years: Array.isArray(data.years) && data.years.length > 0 ? data.years : DEFAULT_TAXONOMY.years,
                    header_categories:
                        Array.isArray(data.header_categories) && data.header_categories.length > 0
                            ? data.header_categories.map((c: any) => ({
                                  ...c,
                                  href: sanitizeHttpUrl(c.href, true) || c.href,
                              }))
                            : DEFAULT_TAXONOMY.header_categories,
                    trending_keywords: Array.isArray(data.trending_keywords) ? data.trending_keywords : undefined,
                }
                cachedTaxonomy = parsed
                cachedTaxonomyTimestamp = Date.now()
                return parsed
            }
            return DEFAULT_TAXONOMY
        } catch {
            return DEFAULT_TAXONOMY
        } finally {
            pendingFetchPromise = null
        }
    })()

    const result = await pendingFetchPromise
    return result || DEFAULT_TAXONOMY
}

/**
 * Trả về dữ liệu cache đồng bộ nếu đã có sẵn trong RAM (0ms delay).
 */
export function getTaxonomySync(): TaxonomyData {
    if (cachedTaxonomy && Date.now() - cachedTaxonomyTimestamp < TAXONOMY_RAM_TTL_MS) {
        return cachedTaxonomy
    }
    return DEFAULT_TAXONOMY
}
