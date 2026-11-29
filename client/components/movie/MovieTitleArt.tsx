import React, { FunctionComponent, useState, useEffect, useMemo } from 'react'
import { imageUrl, normalizeText } from 'utils'

export interface MovieTitleArtProps {
    titleLogoUrl?: string
    titleLogoX?: number
    titleLogoY?: number
    titleLogoScale?: number
    movieName: string
    originName?: string
    genres?: string | string[]
    compact?: boolean
    hideOriginName?: boolean
    className?: string
}

function clampTitleLogoX(val?: number): number {
    const n = Number(val)
    return Number.isFinite(n) ? Math.min(60, Math.max(-40, n)) : 0
}

function clampTitleLogoY(val?: number): number {
    const n = Number(val)
    return Number.isFinite(n) ? Math.min(40, Math.max(-40, n)) : 0
}

function clampTitleLogoScale(val?: number): number {
    const n = Number(val)
    return Number.isFinite(n) ? Math.min(2.5, Math.max(0.4, n)) : 1
}

const MovieTitleArtComponent: FunctionComponent<MovieTitleArtProps> = ({
    titleLogoUrl,
    titleLogoX = 0,
    titleLogoY = 0,
    titleLogoScale = 1,
    movieName,
    originName,
    genres,
    compact = false,
    hideOriginName = false,
    className = '',
}) => {
    const [logoLoadError, setLogoLoadError] = useState(false)

    // Reset error when logo URL changes
    useEffect(() => {
        setLogoLoadError(false)
    }, [titleLogoUrl])

    const normalizedMovieName = useMemo(() => normalizeText(movieName), [movieName])
    const normalizedOriginName = useMemo(() => normalizeText(originName), [originName])

    // Chuẩn hóa danh sách thể loại để phân hóa phong cách chữ điện ảnh
    const genreText = useMemo(() => {
        if (!genres) return ''
        if (Array.isArray(genres)) return normalizeText(genres.join(' ')).toLowerCase()
        return normalizeText(String(genres)).toLowerCase()
    }, [genres])

    // Typography điện ảnh phân hóa theo thể loại (genres) khi không có logo
    // Luôn giữ tracking-normal để không làm lệch dấu ghép tiếng Việt
    const typographyClass = useMemo(() => {
        // 1. Phim Cổ Trang, Tình Cảm, Tâm Lý, Chính Kịch
        if (
            genreText.includes('cổ trang') ||
            genreText.includes('co trang') ||
            genreText.includes('tình cảm') ||
            genreText.includes('tinh cam') ||
            genreText.includes('tâm lý') ||
            genreText.includes('tam ly') ||
            genreText.includes('chính kịch') ||
            genreText.includes('chinh kich') ||
            genreText.includes('drama') ||
            genreText.includes('romance')
        ) {
            return 'font-serif font-bold tracking-normal text-white drop-shadow-[0_2px_12px_rgba(0,0,0,0.9)]'
        }

        // 2. Phim Hành Động, Viễn Tưởng, Hình Sự, Kinh Dị
        if (
            genreText.includes('hành động') ||
            genreText.includes('hanh dong') ||
            genreText.includes('viễn tưởng') ||
            genreText.includes('vien tuong') ||
            genreText.includes('sci-fi') ||
            genreText.includes('hình sự') ||
            genreText.includes('hinh su') ||
            genreText.includes('kinh dị') ||
            genreText.includes('kinh di') ||
            genreText.includes('horror') ||
            genreText.includes('action') ||
            genreText.includes('crime') ||
            genreText.includes('thriller')
        ) {
            return 'font-sans font-black uppercase tracking-normal bg-gradient-to-r from-white via-neutral-100 to-neutral-300 bg-clip-text text-transparent drop-shadow-[0_4px_14px_rgba(0,0,0,0.95)]'
        }

        // 3. Phim Hoạt Hình, Anime, Hài Hước, Gia Đình
        if (
            genreText.includes('hoạt hình') ||
            genreText.includes('hoat hinh') ||
            genreText.includes('anime') ||
            genreText.includes('animation') ||
            genreText.includes('hài hước') ||
            genreText.includes('hai huoc') ||
            genreText.includes('comedy') ||
            genreText.includes('gia đình') ||
            genreText.includes('gia dinh') ||
            genreText.includes('family')
        ) {
            return 'font-sans font-extrabold tracking-normal text-white drop-shadow-[0_3px_10px_rgba(0,0,0,0.85)]'
        }

        // 4. Mặc định
        return 'font-sans font-black tracking-normal text-white drop-shadow-[0_4px_14px_rgba(0,0,0,0.9)]'
    }, [genreText])

    const hasValidLogo = Boolean(titleLogoUrl && titleLogoUrl.trim() && !logoLoadError)
    const resolvedLogoSrc = hasValidLogo ? imageUrl(titleLogoUrl) : ''
    const safeLogoX = clampTitleLogoX(titleLogoX)
    const safeLogoY = clampTitleLogoY(titleLogoY)
    const safeLogoScale = clampTitleLogoScale(titleLogoScale)

    return (
        <div className={`flex flex-col items-start justify-end ${className}`}>
            {hasValidLogo ? (
                <div
                    className={`relative select-none flex items-end ${
                        compact ? 'mb-1.5 min-h-[40px]' : 'mb-2.5 min-h-[48px] sm:min-h-[60px] md:min-h-[84px]'
                    }`}
                >
                    <img
                        src={resolvedLogoSrc}
                        alt={normalizedMovieName}
                        loading="eager"
                        decoding="async"
                        referrerPolicy="no-referrer"
                        onError={() => setLogoLoadError(true)}
                        style={{
                            transform: `translate(${safeLogoX}%, ${safeLogoY}%) scale(${safeLogoScale})`,
                            transformOrigin: 'left bottom',
                        }}
                        className={`${
                            compact
                                ? 'max-h-[68px] max-w-[260px]'
                                : 'max-h-12 sm:max-h-16 md:max-h-24 max-w-[260px] md:max-w-[420px]'
                        } object-contain drop-shadow-[0_4px_16px_rgba(0,0,0,0.85)] will-change-transform`}
                    />
                </div>
            ) : compact ? (
                <h1 className="text-xl font-bold leading-snug line-clamp-2 text-white drop-shadow-[0_2px_8px_rgba(0,0,0,0.85)] select-none">
                    {normalizedMovieName}
                </h1>
            ) : (
                <div className="mb-2 select-none">
                    <h1
                        className={`text-2xl sm:text-4xl lg:text-5xl leading-[1.22] py-1 line-clamp-2 ${typographyClass}`}
                    >
                        {normalizedMovieName}
                    </h1>
                </div>
            )}

            {!hideOriginName && normalizedOriginName && normalizedOriginName.trim() && (
                <p className="text-xs uppercase tracking-wide text-amber-300/80 font-medium truncate mb-2.5">
                    {normalizedOriginName}
                </p>
            )}
        </div>
    )
}

export const MovieTitleArt = React.memo(MovieTitleArtComponent)
MovieTitleArt.displayName = 'MovieTitleArt'

export default MovieTitleArt
