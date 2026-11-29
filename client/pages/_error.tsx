import React from 'react'
import Head from 'next/head'
import Link from 'next/link'
import { NextPageContext } from 'next'
import { FaExclamationTriangle, FaHome, FaRedo } from 'react-icons/fa'

interface ErrorProps {
    statusCode?: number
}

function ErrorScreen({ statusCode }: ErrorProps) {
    return (
        <>
            <Head>
                <title>{statusCode ? `${statusCode} - MeoPhim` : 'Lỗi Hệ Thống | MeoPhim'}</title>
                <meta name="robots" content="noindex, nofollow" />
            </Head>
            <div className="min-h-[75vh] flex flex-col items-center justify-center text-center px-4">
                <div className="w-20 h-20 rounded-3xl bg-amber-500/10 border border-amber-500/30 flex items-center justify-center text-amber-400 text-3xl mb-5 shadow-xl shadow-amber-500/10">
                    <FaExclamationTriangle />
                </div>
                <h1 className="text-4xl sm:text-5xl font-black text-white tracking-wider mb-2">
                    {statusCode || 'Hệ Thống'}
                </h1>
                <h2 className="text-lg font-bold text-gray-200 mb-2">
                    {statusCode === 404
                        ? 'Trang Không Tồn Tại Hoặc Đã Bị Di Chuyển'
                        : 'Dịch Vụ Đang Đồng Bộ Hoặc Tải Lại Dữ Liệu'}
                </h2>
                <p className="text-xs text-gray-400 max-w-md mb-6 leading-relaxed">
                    Hệ thống đang phục hồi dữ liệu hoặc cập nhật phiên bản mới. Quý khách vui lòng bấm nút Tải Lại Trang hoặc trở về Trang Chủ.
                </p>
                <div className="flex items-center gap-3">
                    <button
                        onClick={() => typeof window !== 'undefined' && window.location.reload()}
                        className="inline-flex items-center space-x-2 px-5 py-2.5 rounded-xl bg-gray-800 hover:bg-gray-700 text-gray-200 font-bold text-xs border border-gray-700 transition active:scale-95"
                    >
                        <FaRedo className="text-[10px]" />
                        <span>Tải Lại Trang</span>
                    </button>
                    <Link href="/phimhay">
                        <a className="inline-flex items-center space-x-2 px-5 py-2.5 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 text-black font-bold text-xs shadow-lg shadow-amber-500/20 hover:scale-105 transition-transform">
                            <FaHome />
                            <span>Về Trang Chủ</span>
                        </a>
                    </Link>
                </div>
            </div>
        </>
    )
}

ErrorScreen.getInitialProps = ({ res, err }: NextPageContext) => {
    const statusCode = res ? res.statusCode : err ? err.statusCode : 404
    return { statusCode }
}

export default ErrorScreen
