import React from 'react'
import { FaChevronLeft, FaChevronRight } from 'react-icons/fa'

export interface AdminPaginationProps {
  currentPage: number
  totalPages: number
  totalItems?: number
  currentCount?: number
  itemName?: string
  onPageChange: (page: number) => void
}

export const AdminPagination: React.FC<AdminPaginationProps> = ({
  currentPage,
  totalPages,
  totalItems,
  currentCount,
  itemName = 'mục',
  onPageChange,
}) => {
  if (totalPages <= 1) return null

  // Generate page numbers with ellipses
  const getPageNumbers = () => {
    const pages: (number | string)[] = []
    if (totalPages <= 7) {
      for (let i = 1; i <= totalPages; i++) {
        pages.push(i)
      }
    } else {
      if (currentPage <= 4) {
        pages.push(1, 2, 3, 4, 5, '...', totalPages)
      } else if (currentPage >= totalPages - 3) {
        pages.push(1, '...', totalPages - 4, totalPages - 3, totalPages - 2, totalPages - 1, totalPages)
      } else {
        pages.push(1, '...', currentPage - 1, currentPage, currentPage + 1, '...', totalPages)
      }
    }
    return pages
  }

  const pages = getPageNumbers()

  return (
    <div className="p-3.5 border-t border-gray-800 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-gray-400 bg-[#0D0E15]">
      <div>
        {totalItems !== undefined ? (
          <span>
            Hiển thị <span className="text-white font-semibold">{currentCount ?? 0}</span> /{' '}
            <span className="text-white font-semibold">{totalItems}</span> {itemName} (Trang {currentPage}/{totalPages})
          </span>
        ) : (
          <span>
            Trang <span className="text-white font-semibold">{currentPage}</span> /{' '}
            <span className="text-white font-semibold">{totalPages}</span>
          </span>
        )}
      </div>

      <div className="flex items-center space-x-1">
        <button
          type="button"
          disabled={currentPage <= 1}
          onClick={() => onPageChange(currentPage - 1)}
          aria-label="Trang trước"
          className="w-7 h-7 flex items-center justify-center rounded-lg bg-gray-800/80 text-gray-400 hover:text-white hover:bg-gray-700 transition disabled:opacity-30 disabled:cursor-not-allowed"
        >
          <FaChevronLeft className="text-[10px]" />
        </button>

        {pages.map((p, idx) => {
          if (p === '...') {
            return (
              <span key={`dots-${idx}`} className="w-7 h-7 flex items-center justify-center text-gray-500 font-bold">
                ...
              </span>
            )
          }

          const pageNum = Number(p)
          const isActive = pageNum === currentPage

          return (
            <button
              key={`page-${pageNum}`}
              type="button"
              onClick={() => onPageChange(pageNum)}
              className={`w-7 h-7 rounded-lg font-bold text-xs transition ${
                isActive
                  ? 'bg-amber-500 text-gray-950 shadow-md shadow-amber-500/20'
                  : 'bg-gray-800/80 text-gray-300 hover:bg-gray-700 hover:text-white'
              }`}
            >
              {pageNum}
            </button>
          )
        })}

        <button
          type="button"
          disabled={currentPage >= totalPages}
          onClick={() => onPageChange(currentPage + 1)}
          aria-label="Trang sau"
          className="w-7 h-7 flex items-center justify-center rounded-lg bg-gray-800/80 text-gray-400 hover:text-white hover:bg-gray-700 transition disabled:opacity-30 disabled:cursor-not-allowed"
        >
          <FaChevronRight className="text-[10px]" />
        </button>
      </div>
    </div>
  )
}
