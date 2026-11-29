import React, { useEffect, useState, FunctionComponent } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/router'
import {
    FaUserTie,
    FaCalendarAlt,
    FaGlobeAsia,
    FaEye,
    FaFilm,
    FaArrowLeft,
    FaVenusMars,
} from 'react-icons/fa'
import { Meta, Loader, Message } from 'components/shared'
import { MovieCard } from 'components/movie'
import { Movie as IMovie } from 'interfaces'
import { baseUrl, imageUrl, FALLBACK_POSTER } from 'utils'

interface ActorDetailData {
    _id: string
    slug?: string
    name: string
    birth?: string
    sex?: boolean
    nationality?: string
    country?: string
    image?: string
    avatar_url?: string
    description?: string
    bio?: string
    views?: number
    movies?: IMovie[]
}

const ActorScreen: FunctionComponent = () => {
    const router = useRouter()
    const { id } = router.query
    const actorId = typeof id === 'string' ? id.trim() : ''

    const [actor, setActor] = useState<ActorDetailData | null>(null)
    const [loading, setLoading] = useState<boolean>(true)
    const [error, setError] = useState<string | null>(null)

    useEffect(() => {
        if (!router.isReady || !actorId) return
        let isMounted = true
        setLoading(true)
        setError(null)

        fetch(`${baseUrl}/api/actors/${encodeURIComponent(actorId)}/`)
            .then(async (res) => {
                if (!res.ok) {
                    const errData = await res.json().catch(() => ({}))
                    throw new Error(errData?.detail || 'Không tìm thấy thông tin diễn viên.')
                }
                return res.json()
            })
            .then((data) => {
                if (!isMounted) return
                setActor(data)
            })
            .catch((err: any) => {
                if (!isMounted) return
                setError(err?.message || 'Không thể tải thông tin diễn viên lúc này.')
            })
            .finally(() => {
                if (isMounted) setLoading(false)
            })

        return () => {
            isMounted = false
        }
    }, [router.isReady, actorId])

    const movies: IMovie[] = actor?.movies || []
    const rawImage = (actor?.image || actor?.avatar_url || '').trim()
    const avatar = rawImage ? imageUrl(rawImage) : ''
    const hasValidImage = Boolean(
        rawImage &&
            avatar &&
            avatar !== FALLBACK_POSTER &&
            !avatar.includes('placeholder.png') &&
            !avatar.includes('default-avatar') &&
            !avatar.startsWith('data:image/svg+xml')
    )
    const [imgFailed, setImgFailed] = useState<boolean>(!hasValidImage)

    useEffect(() => {
        setImgFailed(!hasValidImage)
    }, [hasValidImage, avatar])

    const bioText =
        actor?.description?.trim() ||
        actor?.bio?.trim() ||
        'Thông tin tiểu sử và sự nghiệp điện ảnh của diễn viên đang được cập nhật.'
    const nationality = actor?.nationality || actor?.country || 'Quốc tế'
    const birthDate = actor?.birth || 'Đang cập nhật'
    const viewCount = Number(actor?.views || 0)

    return (
        <div className="min-h-screen bg-[#07080D] text-gray-100 rounded-3xl p-4 sm:p-6 lg:p-8 border border-amber-500/20 shadow-2xl">
            <Meta
                title={
                    actor
                        ? `Diễn Viên ${actor.name} - Tiểu Sử & Phim Mới Nhất | MeoPhim`
                        : 'Thông Tin Diễn Viên | MeoPhim Royal Cinema'
                }
                description={
                    actor
                        ? `Xem tiểu sử, ngày sinh, quốc tịch và danh sách phim hay nhất của diễn viên ${actor.name} chất lượng Full HD Vietsub tại MeoPhim.`
                        : undefined
                }
                image={actor ? avatar : undefined}
            />

            {/* Breadcrumbs */}
            <nav className="flex flex-wrap items-center justify-between gap-2 text-xs sm:text-sm text-gray-400 mb-6 pb-3 border-b border-amber-500/15">
                <div className="flex items-center flex-wrap">
                    <Link href="/phimhay">
                        <a className="hover:text-[#F59E0B] transition font-semibold">Trang Chủ</a>
                    </Link>
                    <span className="mx-2 text-gray-600">/</span>
                    <Link href="/actor">
                        <a className="hover:text-[#F59E0B] transition font-semibold">Diễn Viên</a>
                    </Link>
                    {actor && (
                        <>
                            <span className="mx-2 text-gray-600">/</span>
                            <span className="text-[#F59E0B] font-bold">{actor.name}</span>
                        </>
                    )}
                </div>

                <Link href="/actor">
                    <a className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-xl bg-[#111625] border border-amber-500/30 text-xs font-bold text-amber-300 hover:border-[#F59E0B] transition">
                        <FaArrowLeft className="text-[10px]" />
                        <span>Danh sách diễn viên</span>
                    </a>
                </Link>
            </nav>

            {loading ? (
                <div className="py-20 flex justify-center">
                    <Loader />
                </div>
            ) : error || !actor ? (
                <div className="my-8 space-y-4">
                    <Message variant="danger">{error || 'Không tìm thấy diễn viên.'}</Message>
                    <Link href="/actor">
                        <a className="inline-block px-5 py-2.5 rounded-xl bg-[#F59E0B] text-black font-black text-xs hover:brightness-110 transition">
                            Quay Lại Danh Sách Diễn Viên
                        </a>
                    </Link>
                </div>
            ) : (
                <div className="space-y-10">
                    {/* Actor Profile Hero Card */}
                    <div className="bg-gradient-to-br from-[#0E121E] via-[#0B0E17] to-[#07080D] rounded-3xl border border-amber-500/30 p-6 sm:p-8 shadow-2xl">
                        <div className="flex flex-col md:flex-row gap-6 lg:gap-10 items-center md:items-start">
                            {/* Portrait (only rendered when actor has a real photo, never poster placeholder) */}
                            {hasValidImage && !imgFailed && (
                                <div className="w-48 sm:w-56 md:w-64 shrink-0">
                                    <div className="relative aspect-[3/4] rounded-2xl overflow-hidden border-2 border-[#F59E0B]/50 shadow-2xl shadow-amber-500/15 bg-gray-900">
                                        <img
                                            src={avatar}
                                            alt={actor.name}
                                            onError={() => setImgFailed(true)}
                                            className="w-full h-full object-cover"
                                        />
                                    </div>
                                </div>
                            )}

                            {/* Bio & Metadata */}
                            <div className="flex-1 space-y-5 text-center md:text-left">
                                <div>
                                    <div className="inline-flex items-center space-x-1.5 px-3 py-1 rounded-full bg-amber-500/15 border border-amber-500/30 text-[#F59E0B] text-[11px] font-black uppercase tracking-wider mb-2">
                                        <FaUserTie />
                                        <span>Hồ Sơ Ngôi Sao Điện Ảnh</span>
                                    </div>
                                    <h1 className="text-2xl sm:text-4xl font-black text-white tracking-wide">
                                        {actor.name}
                                    </h1>
                                </div>

                                {/* Metadata Badges Grid */}
                                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                                    <div className="p-3.5 rounded-2xl bg-[#07080D]/90 border border-white/10">
                                        <span className="text-gray-400 flex items-center justify-center md:justify-start space-x-1.5 mb-1">
                                            <FaCalendarAlt className="text-[#F59E0B]" />
                                            <span>Ngày Sinh</span>
                                        </span>
                                        <span className="font-extrabold text-gray-100 block">{birthDate}</span>
                                    </div>

                                    <div className="p-3.5 rounded-2xl bg-[#07080D]/90 border border-white/10">
                                        <span className="text-gray-400 flex items-center justify-center md:justify-start space-x-1.5 mb-1">
                                            <FaGlobeAsia className="text-[#F59E0B]" />
                                            <span>Quốc Tịch</span>
                                        </span>
                                        <span className="font-extrabold text-amber-300 block">{nationality}</span>
                                    </div>

                                    <div className="p-3.5 rounded-2xl bg-[#07080D]/90 border border-white/10">
                                        <span className="text-gray-400 flex items-center justify-center md:justify-start space-x-1.5 mb-1">
                                            <FaEye className="text-[#F59E0B]" />
                                            <span>Lượt Quan Tâm</span>
                                        </span>
                                        <span className="font-extrabold text-emerald-400 font-mono block">
                                            {viewCount.toLocaleString('vi-VN')} lượt xem
                                        </span>
                                    </div>

                                    <div className="p-3.5 rounded-2xl bg-[#07080D]/90 border border-white/10">
                                        <span className="text-gray-400 flex items-center justify-center md:justify-start space-x-1.5 mb-1">
                                            {actor.sex !== undefined ? (
                                                <>
                                                    <FaVenusMars className="text-[#F59E0B]" />
                                                    <span>Giới Tính / Phim</span>
                                                </>
                                            ) : (
                                                <>
                                                    <FaFilm className="text-[#F59E0B]" />
                                                    <span>Tác Phẩm</span>
                                                </>
                                            )}
                                        </span>
                                        <span className="font-extrabold text-gray-100 block">
                                            {actor.sex !== undefined
                                                ? `${actor.sex ? 'Nam' : 'Nữ'} • ${movies.length} phim`
                                                : `${movies.length} bộ phim`}
                                        </span>
                                    </div>
                                </div>

                                {/* Biography */}
                                <div className="p-4 sm:p-5 rounded-2xl bg-[#07080D]/80 border border-amber-500/20 text-left">
                                    <h2 className="text-xs sm:text-sm font-black uppercase tracking-wider text-[#F59E0B] mb-2">
                                        Tiểu Sử & Sự Nghiệp
                                    </h2>
                                    <p className="text-xs sm:text-sm text-gray-300 leading-relaxed whitespace-pre-line">
                                        {bioText}
                                    </p>
                                </div>
                            </div>
                        </div>
                    </div>

                    {/* Filmography Section */}
                    <div>
                        <div className="flex items-center justify-between mb-5">
                            <div className="flex items-center space-x-2.5">
                                <FaFilm className="text-[#F59E0B] text-lg" />
                                <h2 className="text-lg sm:text-2xl font-black uppercase tracking-wide text-white">
                                    Các Bộ Phim Của <span className="text-[#F59E0B]">{actor.name}</span>
                                </h2>
                            </div>
                            <span className="px-3 py-1 rounded-full bg-amber-500/15 border border-amber-500/30 text-xs font-extrabold text-amber-300">
                                {movies.length} Phim
                            </span>
                        </div>

                        {movies.length === 0 ? (
                            <div className="p-10 rounded-3xl bg-[#0E121E] border border-white/10 text-center space-y-3">
                                <p className="text-sm text-gray-400">
                                    Hiện chưa có bộ phim nào được liên kết với diễn viên này.
                                </p>
                                <Link href="/loc-phim">
                                    <a className="inline-block px-5 py-2 rounded-xl bg-[#F59E0B] text-black font-black text-xs hover:brightness-110 transition">
                                        Khám Phá Kho Phim
                                    </a>
                                </Link>
                            </div>
                        ) : (
                            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3.5 sm:gap-4 md:gap-5">
                                {movies.map((movie) => (
                                    <MovieCard key={movie._id} movie={movie} />
                                ))}
                            </div>
                        )}
                    </div>
                </div>
            )}
        </div>
    )
}

export default ActorScreen
