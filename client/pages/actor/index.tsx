import React, { useEffect, useState, FunctionComponent } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/router'
import { FaSearch, FaUserTie, FaEye, FaFilm, FaChevronLeft, FaChevronRight, FaTimes } from 'react-icons/fa'
import { Meta, Loader, Message } from 'components/shared'
import { baseUrl, imageUrl, FALLBACK_POSTER } from 'utils'

interface ActorItem {
    _id: string
    id?: string
    slug?: string
    name: string
    image?: string
    avatar_url?: string
    birth?: string
    nationality?: string
    country?: string
    views?: number
    movie_count?: number
    description?: string
}

const ActorCard: React.FC<{ actor: ActorItem }> = ({ actor }) => {
    const targetId = actor.slug || actor._id || actor.id
    const rawImage = (actor.image || actor.avatar_url || '').trim()
    const resolvedImage = rawImage ? imageUrl(rawImage) : ''
    const hasValidSource = Boolean(
        rawImage &&
            resolvedImage &&
            resolvedImage !== FALLBACK_POSTER &&
            !resolvedImage.includes('placeholder.png') &&
            !resolvedImage.includes('default-avatar') &&
            !resolvedImage.startsWith('data:image/svg+xml')
    )
    const [imgFailed, setImgFailed] = useState(!hasValidSource)

    useEffect(() => {
        setImgFailed(!hasValidSource)
    }, [hasValidSource, resolvedImage])

    const viewCount = Number(actor.views || 0)
    const countLabel =
        actor.movie_count !== undefined
            ? `${actor.movie_count} phim`
            : `${viewCount.toLocaleString('vi-VN')} lượt xem`

    if (imgFailed) {
        return (
            <Link href={`/actor/${targetId}`}>
                <a className="group rounded-2xl bg-white/[0.03] hover:bg-white/[0.06] backdrop-blur-xl border border-white/[0.08] hover:border-[var(--accent)]/60 p-4 transition-all duration-300 hover:-translate-y-0.5 flex flex-col justify-between min-h-[124px]">
                    <div className="space-y-1.5">
                        <h3 className="text-sm font-bold text-white group-hover:text-[var(--accent)] transition-colors line-clamp-2 leading-snug">
                            {actor.name}
                        </h3>
                        <p className="text-[11px] text-white/55 font-medium">{countLabel}</p>
                    </div>
                    <div className="mt-3 pt-2.5 border-t border-white/[0.06] flex items-center justify-between text-[11px] font-semibold text-white/60 group-hover:text-white">
                        <span className="truncate">{actor.nationality || actor.country || 'Xem tác phẩm'}</span>
                        <span className="text-[var(--accent)] group-hover:translate-x-0.5 transition-transform shrink-0">
                            →
                        </span>
                    </div>
                </a>
            </Link>
        )
    }

    return (
        <Link href={`/actor/${targetId}`}>
            <a className="group bg-[#0E121E] rounded-2xl overflow-hidden border border-white/10 hover:border-[var(--accent)]/80 transition-all duration-300 shadow-lg hover:-translate-y-1 flex flex-col">
                <div className="relative aspect-[3/4] w-full overflow-hidden bg-gray-900">
                    <img
                        src={resolvedImage}
                        alt={actor.name}
                        loading="lazy"
                        referrerPolicy="no-referrer"
                        onError={() => setImgFailed(true)}
                        className="w-full h-full object-cover object-top group-hover:scale-105 transition-transform duration-500"
                    />
                    <div className="absolute inset-0 bg-gradient-to-t from-[#07080D] via-transparent to-transparent opacity-85" />

                    <div className="absolute top-2.5 right-2.5 px-2 py-0.5 rounded-full bg-black/75 backdrop-blur-md border border-white/15 text-[10px] font-bold text-white/90 flex items-center space-x-1">
                        <FaEye className="text-[9px] text-[var(--accent)]" />
                        <span>{viewCount.toLocaleString('vi-VN')}</span>
                    </div>

                    {(actor.nationality || actor.country) && (
                        <div className="absolute bottom-2.5 left-2.5 px-2 py-0.5 rounded-md bg-black/60 backdrop-blur-sm border border-white/15 text-[10px] font-bold text-white/90">
                            {actor.nationality || actor.country}
                        </div>
                    )}
                </div>

                <div className="p-3.5 flex-1 flex flex-col justify-between">
                    <div>
                        <h3 className="text-xs sm:text-sm font-extrabold text-white group-hover:text-[var(--accent)] transition-colors line-clamp-1">
                            {actor.name}
                        </h3>
                        <p className="text-[11px] text-white/50 mt-0.5 line-clamp-1">{countLabel}</p>
                    </div>
                    <div className="mt-2.5 pt-2 border-t border-white/5 flex items-center justify-between text-[11px] text-white/70 group-hover:text-white font-semibold">
                        <span className="flex items-center space-x-1">
                            <FaFilm className="text-[10px] text-[var(--accent)]" />
                            <span>Xem hồ sơ</span>
                        </span>
                        <span className="group-hover:translate-x-0.5 transition-transform">→</span>
                    </div>
                </div>
            </a>
        </Link>
    )
}

const ActorListScreen: FunctionComponent = () => {
    const router = useRouter()
    const [actors, setActors] = useState<ActorItem[]>([])
    const [loading, setLoading] = useState<boolean>(true)
    const [error, setError] = useState<string | null>(null)
    const [keyword, setKeyword] = useState<string>('')
    const [searchInput, setSearchInput] = useState<string>('')
    const [page, setPage] = useState<number>(1)
    const [pages, setPages] = useState<number>(1)
    const [total, setTotal] = useState<number>(0)

    useEffect(() => {
        if (!router.isReady) return
        const qKeyword = typeof router.query.keyword === 'string' ? router.query.keyword : ''
        const qPage = Number(router.query.page) || 1
        setKeyword(qKeyword)
        setSearchInput(qKeyword)
        setPage(qPage)

        const ctrl = new AbortController()
        setLoading(true)
        setError(null)
        const params = new URLSearchParams()
        if (qKeyword.trim()) params.set('keyword', qKeyword.trim())
        params.set('page', String(qPage))

        fetch(`${baseUrl}/api/actors/?${params.toString()}`, { signal: ctrl.signal })
            .then((res) => {
                if (!res.ok) throw new Error('Không thể tải danh sách diễn viên lúc này.')
                return res.json()
            })
            .then((data) => {
                if (ctrl.signal.aborted) return
                const list = data.actors || data.results || (Array.isArray(data) ? data : [])
                setActors(list)
                setPage(Number(data.page) || qPage)
                setPages(Number(data.pages) || 1)
                setTotal(Number(data.total ?? list.length) || 0)
            })
            .catch((err: any) => {
                if (ctrl.signal.aborted || err?.name === 'AbortError') return
                setError(err?.message || 'Lỗi kết nối máy chủ khi tải danh sách diễn viên.')
            })
            .finally(() => {
                if (!ctrl.signal.aborted) setLoading(false)
            })

        return () => ctrl.abort()
    }, [router.isReady, router.query.keyword, router.query.page])

    const handleSearchSubmit = (e: React.FormEvent) => {
        e.preventDefault()
        const trimmed = searchInput.trim()
        setPage(1)
        setKeyword(trimmed)
        const query: Record<string, string> = {}
        if (trimmed) query.keyword = trimmed
        router.push({ pathname: '/actor', query }, undefined, { shallow: true })
    }

    const handleClearSearch = () => {
        setSearchInput('')
        setKeyword('')
        setPage(1)
        router.push({ pathname: '/actor' }, undefined, { shallow: true })
    }

    const handleChangePage = (nextPage: number) => {
        if (nextPage < 1 || nextPage > pages || nextPage === page) return
        setPage(nextPage)
        const query: Record<string, string> = { page: String(nextPage) }
        if (keyword.trim()) query.keyword = keyword.trim()
        router.push({ pathname: '/actor', query }, undefined, { shallow: true })
        if (typeof window !== 'undefined') {
            window.scrollTo({ top: 0, behavior: 'smooth' })
        }
    }

    return (
        <div className="min-h-screen bg-[#07080D] text-gray-100 rounded-3xl p-4 sm:p-6 lg:p-8 border border-amber-500/20 shadow-2xl">
            <Meta
                title="Danh Sách Diễn Viên Điện Ảnh Nổi Bật | MeoPhim Royal Cinema"
                description="Khám phá danh sách các ngôi sao, diễn viên điện ảnh nổi tiếng cùng toàn bộ tác phẩm phim chiếu rạp và phim bộ chất lượng Full HD tại MeoPhim."
            />

            {/* Breadcrumbs */}
            <nav className="flex items-center text-xs sm:text-sm text-gray-400 mb-6 pb-3 border-b border-amber-500/15">
                <Link href="/phimhay">
                    <a className="hover:text-[#F59E0B] transition font-semibold">Trang Chủ</a>
                </Link>
                <span className="mx-2 text-gray-600">/</span>
                <span className="text-[#F59E0B] font-bold">Diễn Viên</span>
            </nav>

            {/* Header & Search Bar */}
            <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 mb-8">
                <div>
                    <div className="inline-flex items-center space-x-2 px-3 py-1 rounded-full bg-amber-500/10 border border-amber-500/30 text-[#F59E0B] text-[11px] font-black uppercase tracking-wider mb-2">
                        <FaUserTie />
                        <span>Ngôi Sao Điện Ảnh</span>
                    </div>
                    <h1 className="text-2xl sm:text-3xl font-black uppercase tracking-wide text-white">
                        Danh Sách <span className="text-[#F59E0B]">Diễn Viên</span>
                    </h1>
                    <p className="text-xs sm:text-sm text-gray-400 mt-1">
                        Tra cứu thông tin tiểu sử và các bộ phim tiêu biểu của hơn {total.toLocaleString('vi-VN')} diễn viên.
                    </p>
                </div>

                <form onSubmit={handleSearchSubmit} className="w-full md:w-96 flex items-center space-x-2">
                    <div className="relative flex-1">
                        <input
                            type="text"
                            value={searchInput}
                            onChange={(e) => setSearchInput(e.target.value)}
                            placeholder="Tìm kiếm tên diễn viên..."
                            className="w-full bg-[#0E111B] border border-amber-500/30 focus:border-[#F59E0B] rounded-2xl pl-4 pr-9 py-2.5 text-xs sm:text-sm text-white placeholder-gray-500 focus:outline-none transition"
                        />
                        {searchInput && (
                            <button
                                type="button"
                                onClick={handleClearSearch}
                                className="absolute right-3 top-1/2 -translate-y-1/2 text-gray-400 hover:text-white"
                                title="Xóa tìm kiếm"
                            >
                                <FaTimes className="text-xs" />
                            </button>
                        )}
                    </div>
                    <button
                        type="submit"
                        className="px-4 py-2.5 rounded-2xl bg-gradient-to-r from-[#F59E0B] to-amber-600 text-black font-black text-xs sm:text-sm flex items-center space-x-1.5 shadow-lg shadow-amber-500/20 hover:brightness-110 transition shrink-0"
                    >
                        <FaSearch className="text-xs" />
                        <span>Tìm</span>
                    </button>
                </form>
            </div>

            {/* Content Area */}
            {loading ? (
                <div className="py-20 flex justify-center">
                    <Loader />
                </div>
            ) : error ? (
                <div className="my-8">
                    <Message variant="danger">{error}</Message>
                </div>
            ) : actors.length === 0 ? (
                <div className="py-16 text-center bg-[#0D101A] rounded-3xl border border-amber-500/20 p-8">
                    <FaUserTie className="mx-auto text-4xl text-amber-500/40 mb-3" />
                    <h3 className="text-base sm:text-lg font-bold text-white mb-1">
                        Không tìm thấy diễn viên phù hợp
                    </h3>
                    <p className="text-xs text-gray-400 mb-4">
                        {keyword
                            ? `Không có kết quả nào khớp với từ khóa "${keyword}".`
                            : 'Danh sách diễn viên hiện đang được cập nhật thêm.'}
                    </p>
                    {keyword && (
                        <button
                            type="button"
                            onClick={handleClearSearch}
                            className="px-5 py-2 rounded-xl bg-[#F59E0B] text-black font-black text-xs hover:brightness-110 transition"
                        >
                            Xem Tất Cả Diễn Viên
                        </button>
                    )}
                </div>
            ) : (
                <>
                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4 sm:gap-5 items-stretch">
                        {actors.map((actor) => (
                            <ActorCard key={actor._id || actor.name} actor={actor} />
                        ))}
                    </div>

                    {/* Pagination */}
                    {pages > 1 && (
                        <div className="mt-10 flex items-center justify-center space-x-2">
                            <button
                                type="button"
                                onClick={() => handleChangePage(page - 1)}
                                disabled={page <= 1}
                                className="px-3.5 py-2 rounded-xl bg-[#111625] border border-amber-500/30 text-xs font-bold text-gray-200 hover:border-[#F59E0B] hover:text-[#F59E0B] disabled:opacity-40 disabled:cursor-not-allowed flex items-center space-x-1 transition"
                            >
                                <FaChevronLeft className="text-[10px]" />
                                <span>Trước</span>
                            </button>

                            <span className="px-4 py-2 rounded-xl bg-[#F59E0B]/15 border border-[#F59E0B]/40 text-xs font-black text-[#F59E0B]">
                                Trang {page} / {pages}
                            </span>

                            <button
                                type="button"
                                onClick={() => handleChangePage(page + 1)}
                                disabled={page >= pages}
                                className="px-3.5 py-2 rounded-xl bg-[#111625] border border-amber-500/30 text-xs font-bold text-gray-200 hover:border-[#F59E0B] hover:text-[#F59E0B] disabled:opacity-40 disabled:cursor-not-allowed flex items-center space-x-1 transition"
                            >
                                <span>Sau</span>
                                <FaChevronRight className="text-[10px]" />
                            </button>
                        </div>
                    )}
                </>
            )}
        </div>
    )
}

export default ActorListScreen
