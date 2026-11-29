import React from 'react'

const Loader = () => {
    return (
        <div className="inline-flex items-center px-4 py-2 rounded-xl bg-amber-500/15 border border-amber-500/40 text-amber-400 text-xs sm:text-sm font-extrabold">
            <svg
                className="animate-spin h-5 w-5 mr-2.5 text-amber-400"
                xmlns="http://www.w3.org/2000/svg"
                fill="none"
                viewBox="0 0 24 24"
            >
                <circle
                    className="opacity-25"
                    cx="12"
                    cy="12"
                    r="10"
                    stroke="currentColor"
                    strokeWidth="4"
                />
                <path
                    className="opacity-90"
                    fill="currentColor"
                    d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                />
            </svg>
            <span>Đang tải...</span>
        </div>
    )
}

export default Loader
