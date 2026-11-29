import React, { useEffect, useState } from 'react'
import Head from 'next/head'
import Link from 'next/link'
import { useRouter } from 'next/router'
import { useSelector } from 'react-redux'
import { AlertTriangle, ArrowLeft, Loader2, LogIn } from 'lucide-react'
import type { ReduxState } from 'store'
import { baseUrl } from 'utils'

const WatchTogetherByUserPage: React.FC = () => {
    const router = useRouter()
    const rawUserId = Array.isArray(router.query.userId)
        ? router.query.userId[0]
        : router.query.userId
    const targetQuery = (rawUserId || '').trim()

    const reduxUserInfo = useSelector((state: ReduxState) => state.userLogin?.userInfo)
    const [hydrated, setHydrated] = useState(false)
    const [storedUser, setStoredUser] = useState<any>(null)
    const [status, setStatus] = useState<'loading' | 'error'>('loading')
    const [errorText, setErrorText] = useState<string>('')

    useEffect(() => {
        setHydrated(true)
        try {
            const raw = localStorage.getItem('userInfo')
            if (raw) setStoredUser(JSON.parse(raw))
        } catch {
            // ignore
        }
    }, [])

    const userInfo = reduxUserInfo || storedUser
    const authToken: string = userInfo?.token || ''

    useEffect(() => {
        if (!hydrated || !router.isReady || !targetQuery || !authToken) return

        let cancelled = false
        setStatus('loading')
        setErrorText('')

        fetch(`${baseUrl}/api/watch-together/rooms/lookup/?q=${encodeURIComponent(targetQuery)}`, {
            headers: {
                Authorization: `Bearer ${authToken}`,
            },
            cache: 'no-store',
        })
            .then(async (res) => {
                const data = await res.json().catch(() => ({}))
                if (cancelled) return
                if (!res.ok || !data?.code) {
                    setStatus('error')
                    setErrorText(
                        data?.detail ||
                            'Người dùng này hiện không có phòng Xem Cùng Nhau đang hoạt động.'
                    )
                    return
                }
                if (data.can_join === false) {
                    setStatus('error')
                    setErrorText('Phòng này đang ở chế độ riêng tư hoặc bạn không có quyền tham gia.')
                    return
                }
                router.replace(`/watch-together/${encodeURIComponent(data.code)}`)
            })
            .catch(() => {
                if (cancelled) return
                setStatus('error')
                setErrorText('Không thể kết nối máy chủ để tìm phòng.')
            })

        return () => {
            cancelled = true
        }
    }, [hydrated, router.isReady, targetQuery, authToken, router])

    const loginRedirectUrl = `/login?redirect=${encodeURIComponent(
        router.asPath || `/watch-together/u/${targetQuery}`
    )}&next=${encodeURIComponent(router.asPath || `/watch-together/u/${targetQuery}`)}`

    if (hydrated && !authToken) {
        return (
            <>
                <Head>
                    <title>Tìm phòng Xem Cùng Nhau | MeoPhim</title>
                    <meta name="robots" content="noindex, nofollow" />
                </Head>
                <div className="min-h-screen bg-[#07090f] flex items-center justify-center p-4">
                    <div className="w-full max-w-md rounded-2xl bg-[#111521] border border-white/10 p-6 text-center space-y-4 shadow-2xl">
                        <div className="w-12 h-12 mx-auto rounded-2xl bg-gradient-to-br from-[#ff5e1a] to-[#ff9a3c] flex items-center justify-center">
                            <LogIn className="w-6 h-6 text-white" />
                        </div>
                        <h1 className="text-lg font-bold text-white">
                            Đăng nhập để tham gia phòng bạn bè
                        </h1>
                        <p className="text-xs text-gray-400 leading-relaxed">
                            Vui lòng đăng nhập tài khoản MeoPhim để tìm và tham gia phòng của{' '}
                            <span className="font-semibold text-[#ff9a3c]">{targetQuery}</span>.
                        </p>
                        <div className="flex flex-col sm:flex-row gap-2 pt-2">
                            <Link href={loginRedirectUrl}>
                                <a className="flex-1 inline-flex items-center justify-center gap-2 py-2.5 px-4 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs hover:brightness-110 transition">
                                    <LogIn className="w-4 h-4" />
                                    Đăng nhập ngay
                                </a>
                            </Link>
                            <Link href="/phimhay">
                                <a className="inline-flex items-center justify-center gap-1.5 py-2.5 px-4 rounded-xl bg-white/10 hover:bg-white/15 text-gray-200 font-semibold text-xs transition">
                                    Về trang chủ
                                </a>
                            </Link>
                        </div>
                    </div>
                </div>
            </>
        )
    }

    return (
        <>
            <Head>
                <title>Đang tìm phòng... | Xem Cùng Nhau</title>
                <meta name="robots" content="noindex, nofollow" />
            </Head>
            <div className="min-h-screen bg-[#07090f] flex items-center justify-center p-4">
                <div className="w-full max-w-md rounded-2xl bg-[#111521] border border-white/10 p-6 text-center space-y-4 shadow-2xl">
                    {status === 'loading' ? (
                        <>
                            <Loader2 className="w-9 h-9 text-[#ff9a3c] animate-spin mx-auto" />
                            <h1 className="text-base font-bold text-white">
                                Đang tìm phòng của {targetQuery || '...'}
                            </h1>
                            <p className="text-xs text-gray-400">
                                Vui lòng đợi trong giây lát, hệ thống sẽ chuyển bạn vào phòng ngay.
                            </p>
                        </>
                    ) : (
                        <>
                            <div className="w-12 h-12 mx-auto rounded-2xl bg-amber-500/15 border border-amber-500/30 flex items-center justify-center">
                                <AlertTriangle className="w-6 h-6 text-amber-400" />
                            </div>
                            <h1 className="text-base font-bold text-white">Không tìm thấy phòng</h1>
                            <p className="text-xs text-gray-300 leading-relaxed">{errorText}</p>
                            <div className="pt-2">
                                <Link href="/phimhay">
                                    <a className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold text-xs hover:brightness-110 transition">
                                        <ArrowLeft className="w-3.5 h-3.5" />
                                        Về trang chủ
                                    </a>
                                </Link>
                            </div>
                        </>
                    )}
                </div>
            </div>
        </>
    )
}

export default WatchTogetherByUserPage
