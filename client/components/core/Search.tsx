import { useRouter } from 'next/router'
import Link from 'next/link'
import React, { FormEvent, FunctionComponent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { baseUrl, FALLBACK_POSTER, imageUrl, sanitizeHttpUrl, useSiteConfig } from 'utils'
import { lockBodyScroll, unlockBodyScroll } from 'utils/scrollLock'
import { getTaxonomy } from 'utils/taxonomyCache'
import {
    FlameIcon,
    SearchIcon,
    SpinnerIcon,
    StarIcon,
    XIcon,
} from './Icons'

interface SearchSuggestion {
    _id: string
    name: string
    origin_name: string
    slug: string
    poster_url: string
    thumb_url?: string
    backdrop_url?: string
    year: number
    isMovie: boolean
    rating: string
    quality_status: string
    country: string
}

interface SearchTagItem {
    label: string
    href: string
}

const Search: FunctionComponent = () => {
    const { config: siteConfig } = useSiteConfig()
    const [keyword, setKeyword] = useState('')
    const [suggestions, setSuggestions] = useState<SearchSuggestion[]>([])
    const [taxonomyTags, setTaxonomyTags] = useState<SearchTagItem[]>([])
    const [loading, setLoading] = useState(false)
    const [isOpen, setIsOpen] = useState(false)
    const [visible, setVisible] = useState(false)
    const [mounted, setMounted] = useState(false)

    const router = useRouter()
    const inputRef = useRef<HTMLInputElement>(null)
    const isOpenRef = useRef(isOpen)

    const trendingTags = useMemo<SearchTagItem[]>(() => {
        if (Array.isArray(siteConfig.trending_keywords) && siteConfig.trending_keywords.length > 0) {
            return siteConfig.trending_keywords
                .map((item) => {
                    if (typeof item === 'string') {
                        const lbl = item.trim()
                        return lbl
                            ? { label: lbl, href: `/loc-phim?keyword=${encodeURIComponent(lbl)}` }
                            : null
                    }
                    if (item && typeof item === 'object' && item.label) {
                        const safeHref = sanitizeHttpUrl(item.href, true)
                        return {
                            label: item.label,
                            href:
                                safeHref ||
                                `/loc-phim?keyword=${encodeURIComponent(item.label)}`,
                        }
                    }
                    return null
                })
                .filter((x): x is SearchTagItem => Boolean(x))
        }
        return taxonomyTags
    }, [siteConfig.trending_keywords, taxonomyTags])

    useEffect(() => {
        if (!isOpen || trendingTags.length > 0) return
        let isMounted = true
        getTaxonomy()
            .then((data) => {
                if (!isMounted || !data) return
                if (Array.isArray(data.trending_keywords) && data.trending_keywords.length > 0) {
                    setTaxonomyTags(
                        data.trending_keywords.map((item: any) =>
                            typeof item === 'string'
                                ? { label: item, href: `/loc-phim?keyword=${encodeURIComponent(item)}` }
                                : {
                                      label: item.label,
                                      href:
                                          sanitizeHttpUrl(item.href, true) ||
                                          `/loc-phim?keyword=${encodeURIComponent(item.label)}`,
                                  }
                        )
                    )
                } else if (Array.isArray(data.genres) && data.genres.length > 0) {
                    setTaxonomyTags(
                        data.genres.slice(0, 8).map((g: any) => ({
                            label: g.label,
                            href: `/loc-phim?genre=${encodeURIComponent(g.slug || g.label)}`,
                        }))
                    )
                }
            })
            .catch(() => {})
        return () => {
            isMounted = false
        }
    }, [isOpen, trendingTags.length])

    useEffect(() => {
        setMounted(true)
    }, [])

    useEffect(() => {
        isOpenRef.current = isOpen
    }, [isOpen])

    // Close modal on route change
    useEffect(() => {
        setIsOpen(false)
    }, [router.asPath])

    // Global Ctrl+K / Cmd+K shortcut & Escape close (mounted once)
    useEffect(() => {
        const handleKeyDown = (e: KeyboardEvent) => {
            if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
                e.preventDefault()
                setIsOpen((prev) => !prev)
            } else if (e.key === 'Escape' && isOpenRef.current) {
                e.preventDefault()
                setIsOpen(false)
            }
        }
        window.addEventListener('keydown', handleKeyDown)
        return () => window.removeEventListener('keydown', handleKeyDown)
    }, [])

    // Lock body scroll + smooth entry animation + focus input when modal opens (Deferred for iOS virtual keyboard)
    useEffect(() => {
        if (!isOpen) {
            setVisible(false)
            return
        }

        lockBodyScroll()

        const rafId = window.requestAnimationFrame(() => {
            setVisible(true)
        })
        const focusTimer = window.setTimeout(() => {
            inputRef.current?.focus()
        }, 220)

        return () => {
            window.cancelAnimationFrame(rafId)
            window.clearTimeout(focusTimer)
            unlockBodyScroll()
        }
    }, [isOpen])

    // 300ms Debounce Search API call with AbortController
    useEffect(() => {
        const q = keyword.trim()
        if (!q) {
            setSuggestions([])
            setLoading(false)
            return
        }

        setLoading(true)
        const controller = new AbortController()

        const timer = setTimeout(async () => {
            try {
                const res = await fetch(`${baseUrl}/api/movies/search-suggest/?q=${encodeURIComponent(q)}`, {
                    signal: controller.signal,
                })
                if (controller.signal.aborted) return
                if (res.ok) {
                    const data = await res.json()
                    if (!controller.signal.aborted) {
                        setSuggestions(Array.isArray(data) ? data : [])
                    }
                } else {
                    setSuggestions([])
                }
            } catch (err: any) {
                if (err?.name === 'AbortError' || controller.signal.aborted) return
                setSuggestions([])
            } finally {
                if (!controller.signal.aborted) {
                    setLoading(false)
                }
            }
        }, 300)

        return () => {
            clearTimeout(timer)
            controller.abort()
        }
    }, [keyword])

    const closeModal = useCallback(() => {
        setIsOpen(false)
    }, [])

    const submitHandler = useCallback(
        (e: FormEvent<HTMLFormElement>) => {
            e.preventDefault()
            setIsOpen(false)
            if (keyword.trim()) {
                router.push(`/loc-phim?keyword=${encodeURIComponent(keyword.trim())}`)
            } else {
                router.push('/loc-phim')
            }
        },
        [router, keyword]
    )

    const handleSelectTag = useCallback(
        (item: { label: string; href: string }) => {
            const safeHref = sanitizeHttpUrl(item.href, true)
            closeModal()
            if (!safeHref) return
            if (/^https?:\/\//i.test(safeHref)) {
                window.open(safeHref, '_blank', 'noopener,noreferrer')
            } else {
                router.push(safeHref)
            }
        },
        [closeModal, router]
    )

    const resolvePoster = (url?: string, thumb?: string, backdrop?: string) => {
        if (thumb && thumb.trim()) return imageUrl(thumb)
        if (backdrop && backdrop.trim()) return imageUrl(backdrop)
        if (url && url.trim()) return imageUrl(url)
        return FALLBACK_POSTER
    }

    return (
        <>
            {/* Minimal Trigger Icon Button on ALL screen sizes */}
            <button
                type="button"
                onClick={() => setIsOpen(true)}
                aria-label="Tìm kiếm phim"
                title="Tìm kiếm (Ctrl+K)"
                className="w-9 h-9 rounded-full hover:bg-white/10 text-white/90 hover:text-white flex items-center justify-center transition-colors shrink-0 active:scale-95 touch-manipulation cursor-pointer"
            >
                <SearchIcon size={18} />
            </button>

            {/* Portal Search Modal (Desktop Command Palette + Mobile Full-Screen Overlay) */}
            {mounted &&
                isOpen &&
                typeof document !== 'undefined' &&
                createPortal(
                    <div
                        role="dialog"
                        aria-modal="true"
                        aria-label="Tìm kiếm phim"
                        onClick={(e) => {
                            if (e.target === e.currentTarget) {
                                closeModal()
                            }
                        }}
                        className={`fixed inset-0 z-[90] bg-black/85 sm:bg-black/75 sm:backdrop-blur-md flex items-start justify-center sm:pt-20 sm:px-4 transition-opacity duration-200 ${
                            visible ? 'opacity-100' : 'opacity-0'
                        }`}
                    >
                        <div
                            className={`w-full h-full sm:h-auto sm:max-h-[78vh] sm:max-w-2xl bg-[#0D0E12] sm:bg-[#181A20]/95 sm:backdrop-blur-2xl sm:border sm:border-white/[0.12] sm:rounded-2xl sm:shadow-[0_24px_64px_rgba(0,0,0,0.9)] flex flex-col overflow-hidden transition-transform duration-200 ease-out will-change-transform ${
                                visible ? 'opacity-100 scale-100 translate-y-0' : 'opacity-0 sm:scale-95 sm:-translate-y-2'
                            }`}
                        >
                            {/* Search Input Header */}
                            <div className="flex items-center gap-2.5 px-4 py-3.5 sm:px-5 sm:py-4 border-b border-white/[0.08] shrink-0">
                                <form
                                    onSubmit={submitHandler}
                                    className="flex-1 flex items-center gap-3 min-w-0 bg-white/[0.06] rounded-full px-3.5 sm:px-4 py-2 border border-white/[0.08] focus-within:border-[#FF5500]/60 transition-colors"
                                >
                                    <button
                                        type="submit"
                                        aria-label="Thực hiện tìm kiếm"
                                        className="text-white/60 hover:text-[#FF5500] transition-colors shrink-0 flex items-center justify-center cursor-pointer"
                                    >
                                        {loading ? (
                                            <SpinnerIcon size={18} className="text-[#FF5500]" />
                                        ) : (
                                            <SearchIcon size={18} />
                                        )}
                                    </button>

                                    <input
                                        ref={inputRef}
                                        type="text"
                                        value={keyword}
                                        onChange={(e) => setKeyword(e.currentTarget.value)}
                                        placeholder="Tìm tên phim, diễn viên, thể loại..."
                                        className="flex-1 min-w-0 bg-transparent text-sm sm:text-base text-white placeholder-white/40 focus:outline-none"
                                    />

                                    {keyword && (
                                        <button
                                            type="button"
                                            onClick={() => {
                                                setKeyword('')
                                                setSuggestions([])
                                                inputRef.current?.focus()
                                            }}
                                            aria-label="Xoá từ khoá"
                                            className="w-7 h-7 rounded-full hover:bg-white/10 text-white/60 hover:text-white flex items-center justify-center transition-colors shrink-0 cursor-pointer"
                                        >
                                            <XIcon size={15} />
                                        </button>
                                    )}
                                </form>

                                <div className="flex items-center gap-2 shrink-0">
                                    <kbd className="hidden md:inline-block px-2 py-0.5 rounded-md bg-white/[0.06] border border-white/[0.1] text-[11px] font-medium text-white/50">
                                        ESC
                                    </kbd>
                                    <button
                                        type="button"
                                        onClick={closeModal}
                                        aria-label="Đóng tìm kiếm"
                                        className="w-9 h-9 rounded-full bg-white/[0.06] hover:bg-white/10 border border-white/[0.08] text-white/70 hover:text-white flex items-center justify-center transition-colors active:scale-95 cursor-pointer"
                                    >
                                        <XIcon size={17} />
                                    </button>
                                </div>
                            </div>

                            {/* Modal Body */}
                            <div className="flex-1 overflow-y-auto overscroll-contain">
                                {!keyword.trim() ? (
                                    <div className="p-5 sm:p-6 space-y-5">
                                        {trendingTags.length > 0 && (
                                            <div>
                                                <div className="flex items-center gap-2 text-xs font-bold text-white/90 uppercase tracking-wider mb-3.5">
                                                    <FlameIcon size={15} className="text-[#FF5500]" />
                                                    <span>Từ khóa thịnh hành</span>
                                                </div>
                                                <div className="flex flex-wrap gap-2">
                                                    {trendingTags.map((tag) => (
                                                        <button
                                                            key={tag.label}
                                                            type="button"
                                                            onClick={() => handleSelectTag(tag)}
                                                            className="px-3.5 py-1.5 rounded-full bg-white/[0.06] hover:bg-white/[0.14] border border-white/[0.10] hover:border-white/25 text-white/85 hover:text-white text-xs font-medium transition-all active:scale-95 cursor-pointer"
                                                        >
                                                            {tag.label}
                                                        </button>
                                                    ))}
                                                </div>
                                            </div>
                                        )}

                                        <div className="pt-4 border-t border-white/[0.06] flex items-center justify-between text-xs text-white/45">
                                            <span>Nhập tên phim hoặc nhấn Enter để mở bộ lọc đầy đủ</span>
                                            <Link href="/loc-phim">
                                                <a
                                                    onClick={closeModal}
                                                    className="text-[#FF5500] hover:text-[#FF7315] font-semibold transition-colors whitespace-nowrap ml-3"
                                                >
                                                    Bộ lọc phim →
                                                </a>
                                            </Link>
                                        </div>
                                    </div>
                                ) : (
                                    <>
                                        <div className="px-5 py-2.5 bg-white/[0.02] border-b border-white/[0.06] flex items-center justify-between text-xs">
                                            <span className="font-medium text-white/60">Gợi ý tìm kiếm</span>
                                            <span className="text-[#FF5500] font-semibold bg-[#FF5500]/15 px-2.5 py-0.5 rounded-full text-[11px]">
                                                {loading ? 'Đang tìm...' : `${suggestions.length} kết quả`}
                                            </span>
                                        </div>

                                        {loading && suggestions.length === 0 ? (
                                            <div className="flex flex-col items-center justify-center py-14 text-xs text-white/60 gap-3">
                                                <SpinnerIcon size={24} className="text-[#FF5500]" />
                                                <span>Đang tìm phim phù hợp...</span>
                                            </div>
                                        ) : suggestions.length > 0 ? (
                                            <div className="divide-y divide-white/[0.05]">
                                                {suggestions.map((item) => (
                                                    <Link
                                                        key={item._id}
                                                        href={`/phim/${encodeURIComponent(String(item.slug || item._id))}`}
                                                    >
                                                        <a
                                                            onClick={closeModal}
                                                            className="flex items-center gap-3.5 px-5 py-3 hover:bg-white/[0.05] transition-colors group"
                                                        >
                                                            <div className="w-20 h-11 sm:w-24 sm:h-[54px] aspect-[16/9] rounded-lg overflow-hidden border border-white/[0.08] bg-[#0D0E12] shrink-0 group-hover:border-[#FF5500]/60 transition-all relative">
                                                                <img
                                                                    src={resolvePoster(item.poster_url, item.thumb_url, item.backdrop_url)}
                                                                    alt={item.name}
                                                                    loading="lazy"
                                                                    decoding="async"
                                                                    referrerPolicy="no-referrer"
                                                                    className="w-full h-full object-cover object-center group-hover:scale-105 transition-transform duration-300"
                                                                    onError={(e: any) => {
                                                                        const target = e.currentTarget
                                                                        const fallback = item.poster_url
                                                                            ? imageUrl(item.poster_url)
                                                                            : ''
                                                                        if (
                                                                            fallback &&
                                                                            target.src !== fallback &&
                                                                            !target.dataset.triedPoster
                                                                        ) {
                                                                            target.dataset.triedPoster = '1'
                                                                            target.src = fallback
                                                                        } else {
                                                                            target.onerror = null
                                                                            target.src = FALLBACK_POSTER
                                                                        }
                                                                    }}
                                                                />
                                                            </div>
                                                            <div className="flex-1 min-w-0">
                                                                <h4 className="text-sm font-semibold text-white group-hover:text-[#FF5500] truncate transition-colors">
                                                                    {item.name}
                                                                </h4>
                                                                {item.origin_name && (
                                                                    <p className="text-xs text-white/50 truncate mt-0.5">
                                                                        {item.origin_name}
                                                                    </p>
                                                                )}
                                                                <div className="flex items-center flex-wrap gap-x-2 gap-y-1 mt-1.5 text-[11px] text-white/55">
                                                                    <span className="px-1.5 py-0.5 rounded bg-[#FF5500]/15 text-[#FF5500] font-bold text-[10px] leading-none">
                                                                        {item.quality_status || 'FHD'}
                                                                    </span>
                                                                    <span className="inline-flex items-center gap-1 text-[#F59E0B] font-semibold">
                                                                        <StarIcon size={11} />
                                                                        <span>{Number(item.rating || 8.5).toFixed(1)}</span>
                                                                    </span>
                                                                    <span>•</span>
                                                                    <span>{item.year}</span>
                                                                    <span>•</span>
                                                                    <span>{item.isMovie ? 'Phim lẻ' : 'Phim bộ'}</span>
                                                                </div>
                                                            </div>
                                                        </a>
                                                    </Link>
                                                ))}
                                            </div>
                                        ) : (
                                            !loading && (
                                                <div className="px-6 py-14 text-center text-xs text-white/55 space-y-1.5">
                                                    <p className="text-sm text-white font-semibold">
                                                        Không tìm thấy phim khớp với &ldquo;
                                                        <span className="text-[#FF5500]">{keyword}</span>
                                                        &rdquo;
                                                    </p>
                                                    <p className="text-white/45">
                                                        Thử kiểm tra lại chính tả hoặc tìm theo thể loại, diễn
                                                        viên.
                                                    </p>
                                                </div>
                                            )
                                        )}

                                        <div className="p-3.5 bg-white/[0.02] border-t border-white/[0.08] text-center">
                                            <Link href={`/loc-phim?keyword=${encodeURIComponent(keyword.trim())}`}>
                                                <a
                                                    onClick={closeModal}
                                                    className="inline-flex items-center justify-center w-full sm:w-auto px-5 py-2.5 sm:py-1.5 rounded-xl sm:rounded-lg bg-gradient-to-r from-[#FF5500] to-[#FF7315] sm:bg-none text-white sm:text-[#FF5500] hover:underline text-xs font-semibold transition-colors"
                                                >
                                                    Xem tất cả kết quả cho &ldquo;{keyword.trim()}&rdquo; →
                                                </a>
                                            </Link>
                                        </div>
                                    </>
                                )}
                            </div>
                        </div>
                    </div>,
                    document.body
                )}
        </>
    )
}

export default Search
