import Link from 'next/link'
import { useRouter } from 'next/router'
import React, { FunctionComponent, useState } from 'react'
import { FaChevronLeft, FaChevronRight } from 'react-icons/fa'

interface PaginateProps {
    pages: number
    page: number
    keyword?: string
}

const Paginate: FunctionComponent<PaginateProps> = ({ pages, page, keyword = '' }) => {
    const router = useRouter()
    const [jumpPageInput, setJumpPageInput] = useState('')

    if (!pages || pages <= 1) return null

    const getLink = (p: number) => {
        if (keyword) return `/search/${encodeURIComponent(keyword)}/page/${p}`
        return `/page/${p}`
    }

    const handleJumpSubmit = (e: React.FormEvent) => {
        e.preventDefault()
        const parsed = parseInt(jumpPageInput.trim(), 10)
        if (Number.isNaN(parsed)) return
        const target = Math.max(1, Math.min(parsed, pages))
        setJumpPageInput('')
        if (target !== page) {
            router.push(getLink(target))
        }
    }

    // Windowed page numbers: [1, ..., page-2, page-1, page, page+1, page+2, ..., pages]
    const pageNumbers: (number | string)[] = []
    const delta = 2
    const left = Math.max(2, page - delta)
    const right = Math.min(pages - 1, page + delta)

    pageNumbers.push(1)
    if (left > 2) pageNumbers.push('...')
    for (let i = left; i <= right; i++) {
        pageNumbers.push(i)
    }
    if (right < pages - 1) pageNumbers.push('...')
    if (pages > 1) pageNumbers.push(pages)

    return (
        <div className="flex flex-wrap items-center justify-center gap-1.5 my-10">
            {page > 1 && (
                <Link href={getLink(page - 1)} passHref>
                    <a className="h-10 px-3 flex items-center justify-center rounded-lg bg-[#1C1C1F] hover:bg-[#26262B] text-[#A3A3A8] hover:text-white border border-white/[0.08] text-xs font-bold transition">
                        <FaChevronLeft className="mr-1 text-[10px]" />
                        <span>Trước</span>
                    </a>
                </Link>
            )}

            {pageNumbers.map((item, idx) =>
                item === '...' ? (
                    <span key={`dots-${idx}`} className="px-2 text-[#A3A3A8] font-bold text-xs">
                        ...
                    </span>
                ) : (
                    <Link href={getLink(Number(item))} key={item} passHref>
                        <a
                            className={`h-10 min-w-[40px] px-3 flex items-center justify-center rounded-lg text-xs transition ${
                                Number(item) === page
                                    ? 'bg-[#FF6500] text-white border border-[#FF6500] font-bold shadow-lg shadow-[#FF6500]/25'
                                    : 'bg-[#1C1C1F] hover:bg-[#26262B] text-[#A3A3A8] hover:text-white border border-white/[0.08] font-medium'
                            }`}
                        >
                            {item}
                        </a>
                    </Link>
                )
            )}

            {page < pages && (
                <Link href={getLink(page + 1)} passHref>
                    <a className="h-10 px-3 flex items-center justify-center rounded-lg bg-[#1C1C1F] hover:bg-[#26262B] text-[#A3A3A8] hover:text-white border border-white/[0.08] text-xs font-bold transition">
                        <span>Tiếp</span>
                        <FaChevronRight className="ml-1 text-[10px]" />
                    </a>
                </Link>
            )}

            <form
                onSubmit={handleJumpSubmit}
                className="flex items-center gap-1.5 ml-2 pl-2.5 border-l border-white/[0.1]"
            >
                <label
                    htmlFor="paginate-jump-page"
                    className="text-xs text-[#A3A3A8] whitespace-nowrap"
                >
                    Đến trang
                </label>
                <input
                    id="paginate-jump-page"
                    type="number"
                    min={1}
                    max={pages}
                    value={jumpPageInput}
                    onChange={(e) => setJumpPageInput(e.target.value)}
                    placeholder={String(page)}
                    aria-label="Nhập số trang cần đến"
                    className="w-16 h-10 px-2.5 rounded-lg bg-[#1C1C1F] border border-white/[0.12] focus:border-[#FF6500] text-xs font-bold text-white text-center placeholder:text-white/40 focus:outline-none [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none"
                />
                <button
                    type="submit"
                    className="h-10 px-3 rounded-lg bg-[#FF6500] hover:brightness-110 text-white text-xs font-bold active:scale-95 transition cursor-pointer"
                >
                    Đi
                </button>
            </form>
        </div>
    )
}

export default Paginate
