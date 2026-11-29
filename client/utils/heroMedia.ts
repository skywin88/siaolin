import { heroImageUrl, FALLBACK_POSTER } from './index'

function pickFirstHeroImage(candidates: Array<unknown>): string {
    for (const raw of candidates) {
        if (typeof raw !== 'string') continue
        const trimmed = raw.trim()
        if (!trimmed) continue
        const resolved = heroImageUrl(trimmed)
        if (resolved && resolved !== FALLBACK_POSTER) {
            return resolved
        }
    }
    return heroImageUrl(FALLBACK_POSTER)
}

/**
 * Lấy ảnh ngang độ phân giải cao sạch không chữ dùng chung cho cả
 * Desktop Hero, Mobile Hero, Desktop Thumbnail và Mobile Thumbnail (Single Source of Truth).
 *
 * Thứ tự ưu tiên (ưu tiên tuyệt đối Admin overrides trước):
 * 1. movie?.resolved_image_url
 * 2. movie?.image_url
 * 3. movie?.custom_image_url
 * 4. movie?.hero_backdrop_url
 * 5. movie?.custom_backdrop
 * 6. movie?.backdrop_url
 * 7. movie?.thumb_url
 * 8. movie?.poster_url
 * 9. FALLBACK_POSTER
 */
export type HeroDeviceMode = 'desktop' | 'mobile' | 'tv'

/**
 * Lấy ảnh nền Hero độ phân giải cao theo thiết bị (Desktop / Mobile / Smart TV).
 * Ưu tiên tuyệt đối ảnh admin upload riêng cho từng thiết bị trước khi fallback sang ảnh chung.
 */
export function getHeroBackdropUrl(movie: any, deviceMode: HeroDeviceMode = 'desktop'): string {
    if (!movie) {
        return heroImageUrl(FALLBACK_POSTER)
    }

    const desktopCandidates = [
        movie.resolved_image_url,
        movie.image_url,
        movie.custom_image_url,
        movie.hero_backdrop_url,
        movie.custom_backdrop,
        movie.backdrop_url,
        movie.thumb_url,
        movie.poster_url,
    ]

    if (deviceMode === 'mobile') {
        return pickFirstHeroImage([
            movie.hero_mobile_backdrop_url,
            movie.mobile_backdrop_url,
            ...desktopCandidates,
        ])
    }

    if (deviceMode === 'tv') {
        return pickFirstHeroImage([
            movie.hero_tv_backdrop_url,
            ...desktopCandidates,
        ])
    }

    return pickFirstHeroImage(desktopCandidates)
}

/**
 * Trả về ảnh nền dự phòng gốc của chính bộ phim cho cơ chế smart onError fallback
 * khi một URL ảnh bên ngoài thực sự tải lỗi (không bao giờ ghi đè URL hợp lệ).
 */
export function getHeroFallbackBackdropUrl(movie: any): string {
    if (!movie) {
        return heroImageUrl(FALLBACK_POSTER)
    }

    return pickFirstHeroImage([
        movie.movie_fallback_backdrop,
        movie.backdrop_url,
        movie.poster_url,
    ])
}

/**
 * Trả về tọa độ căn chỉnh ảnh (CSS object-position) cho Hero / Thumbnail.
 * - Nếu có hero_focal_x và hero_focal_y (hoặc image_focal_x, image_focal_y), trả về "${focalX}% ${focalY}%".
 * - Nếu không có hoặc mặc định, trả về '50% 20%' để luôn giữ gương mặt/phần đầu nhân vật trong khung nhìn an toàn.
 */
export function getHeroObjectPosition(movie: any): string {
    if (!movie) {
        return '50% 20%'
    }

    const rawX = movie.hero_focal_x ?? movie.image_focal_x ?? null
    const rawY = movie.hero_focal_y ?? movie.image_focal_y ?? null

    if (rawX === null && rawY === null) {
        return '50% 20%'
    }

    const focalX = rawX !== null ? (typeof rawX === 'number' ? rawX : parseFloat(rawX)) : 50
    const focalY = rawY !== null ? (typeof rawY === 'number' ? rawY : parseFloat(rawY)) : 20

    if (isNaN(focalX) || isNaN(focalY)) {
        return '50% 20%'
    }

    return `${focalX}% ${focalY}%`
}
