import Link from 'next/link'
import { useRouter } from 'next/router'
import React, { FunctionComponent, SyntheticEvent, useCallback, useEffect, useState } from 'react'
import { Loader, Message, Meta } from 'components/shared'
import { MeoPhimLogo } from 'components/core/Icons'
import { FaKey, FaEnvelope, FaLock, FaShieldAlt, FaArrowRight, FaRedoAlt } from 'react-icons/fa'
import { baseUrl } from 'utils'
import { cdnAssetUrl } from 'lib/cdn'

const INPUT_BASE_CLASS =
    'h-12 w-full rounded-xl bg-[#0d1017]/80 border border-white/10 px-4 pl-11 text-sm text-white placeholder:text-gray-500 focus:border-[#FFA726] focus:ring-2 focus:ring-[#FFA726]/25 outline-none transition-all [&:-webkit-autofill]:[-webkit-box-shadow:0_0_0_1000px_#0d1017_inset] [&:-webkit-autofill]:[-webkit-text-fill-color:#ffffff] disabled:opacity-60'

const ForgotPasswordScreen: FunctionComponent = () => {
    const router = useRouter()

    const [step, setStep] = useState<1 | 2>(1)
    const [email, setEmail] = useState('')
    const [otp, setOtp] = useState('')
    const [newPassword, setNewPassword] = useState('')
    const [confirmPassword, setConfirmPassword] = useState('')

    const [loading, setLoading] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [successMessage, setSuccessMessage] = useState<string | null>(null)
    const [cooldown, setCooldown] = useState<number>(0)

    // Cooldown countdown timer for OTP resend
    useEffect(() => {
        if (cooldown <= 0) return
        const timer = setInterval(() => {
            setCooldown((prev) => (prev > 0 ? prev - 1 : 0))
        }, 1000)
        return () => clearInterval(timer)
    }, [cooldown])

    // Step 1: Request OTP
    const handleRequestOtp = useCallback(
        async (e?: SyntheticEvent) => {
            if (e) e.preventDefault()
            const cleanEmail = email.trim().toLowerCase()
            if (!cleanEmail || !cleanEmail.includes('@')) {
                setError('Vui lòng nhập địa chỉ email hợp lệ.')
                return
            }

            setLoading(true)
            setError(null)

            try {
                const res = await fetch(`${baseUrl}/api/users/forgot-password/`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ email: cleanEmail }),
                })
                const data = await res.json()

                if (!res.ok) {
                    throw new Error(data?.detail || data?.message || 'Không thể gửi mã xác thực. Vui lòng thử lại.')
                }

                setSuccessMessage(data?.detail || 'Mã xác thực OTP đã được gửi về email của bạn!')
                setStep(2)
                setCooldown(60) // 60s cooldown matching server rate limit
            } catch (err: any) {
                setError(err?.message || 'Có lỗi xảy ra khi kết nối máy chủ.')
            } finally {
                setLoading(false)
            }
        },
        [email]
    )

    // Step 2: Reset Password with OTP
    const handleResetPassword = useCallback(
        async (e: SyntheticEvent<HTMLFormElement>) => {
            e.preventDefault()
            const cleanEmail = email.trim().toLowerCase()
            const cleanOtp = otp.trim()

            if (!cleanOtp || cleanOtp.length < 4) {
                setError('Vui lòng nhập đúng mã OTP được gửi về email.')
                return
            }

            if (newPassword.length < 6) {
                setError('Mật khẩu mới phải có độ dài ít nhất 6 ký tự.')
                return
            }

            if (newPassword !== confirmPassword) {
                setError('Mật khẩu xác nhận không trùng khớp!')
                return
            }

            setLoading(true)
            setError(null)

            try {
                const res = await fetch(`${baseUrl}/api/users/reset-password/`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        email: cleanEmail,
                        otp: cleanOtp,
                        new_password: newPassword,
                    }),
                })
                const data = await res.json()

                if (!res.ok) {
                    throw new Error(data?.detail || data?.message || 'Không thể đặt lại mật khẩu.')
                }

                setSuccessMessage('Mật khẩu đã được đặt lại thành công! Đang chuyển hướng về trang Đăng nhập...')
                setTimeout(() => {
                    router.push('/login')
                }, 2000)
            } catch (err: any) {
                setError(err?.message || 'Có lỗi xảy ra khi đặt lại mật khẩu.')
            } finally {
                setLoading(false)
            }
        },
        [email, otp, newPassword, confirmPassword, router]
    )

    return (
        <div className="relative min-h-screen w-full bg-[#0d1017] flex items-center justify-center pt-24 pb-12 px-4 sm:px-6 overflow-hidden">
            <Meta title="Quên Mật Khẩu | Khôi Phục Tài Khoản MeoPhim" />

            {/* Ambient Auth Backdrop with /branding/auth-bg.webp */}
            <div
                aria-hidden="true"
                className="fixed inset-0 pointer-events-none select-none z-0 overflow-hidden"
            >
                <img
                    src={cdnAssetUrl('/branding/auth-bg.webp')}
                    alt="Authentication Background"
                    className="w-full h-full object-cover object-top pointer-events-none select-none"
                />
                <div
                    className="absolute inset-0"
                    style={{
                        background:
                            'linear-gradient(to bottom, rgba(13,16,23,0.35) 0%, rgba(13,16,23,0.75) 45%, #0d1017 75%)',
                    }}
                />
                <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[520px] h-[520px] rounded-full bg-[#FFA726]/10 blur-[130px] pointer-events-none" />
            </div>

            {/* Premium Form Card */}
            <div className="bg-[#141821]/85 backdrop-blur-xl border border-white/10 rounded-2xl shadow-2xl relative z-10 w-full max-w-[420px] p-8 sm:p-10">
                <div className="text-center mb-8">
                    <Link href="/phimhay">
                        <a className="inline-flex items-center justify-center focus:outline-none mb-4">
                            <MeoPhimLogo size="lg" />
                        </a>
                    </Link>
                    <div className="w-14 h-14 rounded-2xl bg-gradient-to-br from-[#FFA726] to-[#FF5263] flex items-center justify-center text-white shadow-lg shadow-[#FFA726]/25 mx-auto mb-4">
                        <FaKey className="text-2xl" />
                    </div>
                    <h1 className="text-2xl font-bold text-white tracking-tight">
                        {step === 1 ? 'Khôi phục mật khẩu' : 'Xác nhận & đổi mật khẩu'}
                    </h1>
                    <p className="text-white/60 text-sm mt-1.5 leading-relaxed">
                        {step === 1
                            ? 'Nhập địa chỉ email đăng ký để nhận mã OTP khôi phục bảo mật'
                            : `Nhập mã 6 chữ số gửi đến ${email} và đặt mật khẩu mới`}
                    </p>
                </div>

                {error && (
                    <div className="mb-5">
                        <Message>{error}</Message>
                    </div>
                )}

                {successMessage && (
                    <div className="mb-5 p-3 rounded-xl bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 text-xs text-center font-medium">
                        {successMessage}
                    </div>
                )}

                {loading ? (
                    <div className="py-12 flex justify-center">
                        <Loader />
                    </div>
                ) : step === 1 ? (
                    <form className="space-y-5" onSubmit={handleRequestOtp} noValidate>
                        <div>
                            <label
                                htmlFor="email-address"
                                className="block mb-2 text-xs font-medium text-white/75"
                            >
                                Địa chỉ Email
                            </label>
                            <div className="relative">
                                <FaEnvelope className="absolute left-3.5 top-1/2 -translate-y-1/2 text-white/40 pointer-events-none text-sm" />
                                <input
                                    id="email-address"
                                    name="email"
                                    type="email"
                                    autoComplete="email"
                                    required
                                    placeholder="example@gmail.com"
                                    className={INPUT_BASE_CLASS}
                                    value={email}
                                    onChange={(e) => {
                                        setEmail(e.target.value)
                                        if (error) setError(null)
                                    }}
                                />
                            </div>
                        </div>

                        <button
                            type="submit"
                            className="h-12 w-full rounded-xl bg-gradient-to-r from-[#FFA726] to-[#FF5263] text-white font-extrabold shadow-[0_0_24px_rgba(255,140,50,0.45)] hover:shadow-[0_0_36px_rgba(255,100,60,0.65)] hover:-translate-y-0.5 active:scale-95 transition-all flex items-center justify-center gap-2 cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
                        >
                            <span>Gửi mã xác nhận OTP</span>
                            <FaArrowRight className="text-xs" />
                        </button>

                        <div className="pt-5 border-t border-white/[0.08] text-center text-sm text-white/55">
                            Nhớ lại mật khẩu rồi?{' '}
                            <Link href="/login" passHref>
                                <a className="text-[#FFA726] hover:text-[#FF6B6B] font-semibold transition-colors ml-1">
                                    Quay lại Đăng nhập
                                </a>
                            </Link>
                        </div>
                    </form>
                ) : (
                    <form className="space-y-5" onSubmit={handleResetPassword} noValidate>
                        <div>
                            <label
                                htmlFor="otp-input"
                                className="block mb-2 text-xs font-medium text-white/75"
                            >
                                Mã OTP xác thực (6 số)
                            </label>
                            <div className="relative">
                                <FaShieldAlt className="absolute left-3.5 top-1/2 -translate-y-1/2 text-white/40 pointer-events-none text-sm" />
                                <input
                                    id="otp-input"
                                    name="otp"
                                    type="text"
                                    maxLength={8}
                                    required
                                    placeholder="Ví dụ: 123456"
                                    className={`${INPUT_BASE_CLASS} tracking-widest font-mono`}
                                    value={otp}
                                    onChange={(e) => {
                                        setOtp(e.target.value)
                                        if (error) setError(null)
                                    }}
                                />
                            </div>
                        </div>

                        <div>
                            <label
                                htmlFor="new-password"
                                className="block mb-2 text-xs font-medium text-white/75"
                            >
                                Mật khẩu mới
                            </label>
                            <div className="relative">
                                <FaLock className="absolute left-3.5 top-1/2 -translate-y-1/2 text-white/40 pointer-events-none text-sm" />
                                <input
                                    id="new-password"
                                    name="newPassword"
                                    type="password"
                                    autoComplete="new-password"
                                    required
                                    placeholder="Tối thiểu 6 ký tự..."
                                    className={INPUT_BASE_CLASS}
                                    value={newPassword}
                                    onChange={(e) => {
                                        setNewPassword(e.target.value)
                                        if (error) setError(null)
                                    }}
                                />
                            </div>
                        </div>

                        <div>
                            <label
                                htmlFor="confirm-password"
                                className="block mb-2 text-xs font-medium text-white/75"
                            >
                                Nhập lại mật khẩu mới
                            </label>
                            <div className="relative">
                                <FaLock className="absolute left-3.5 top-1/2 -translate-y-1/2 text-white/40 pointer-events-none text-sm" />
                                <input
                                    id="confirm-password"
                                    name="confirmPassword"
                                    type="password"
                                    autoComplete="new-password"
                                    required
                                    placeholder="••••••••"
                                    className={INPUT_BASE_CLASS}
                                    value={confirmPassword}
                                    onChange={(e) => {
                                        setConfirmPassword(e.target.value)
                                        if (error) setError(null)
                                    }}
                                />
                            </div>
                        </div>

                        <div className="flex items-center justify-between text-xs text-gray-400 pt-1">
                            <button
                                type="button"
                                disabled={cooldown > 0 || loading}
                                onClick={() => handleRequestOtp()}
                                className="flex items-center gap-1.5 text-[#FFA726] hover:text-[#FF6B6B] disabled:text-gray-600 disabled:cursor-not-allowed font-medium transition"
                            >
                                <FaRedoAlt className={`text-[10px] ${loading ? 'animate-spin' : ''}`} />
                                <span>{cooldown > 0 ? `Gửi lại mã sau ${cooldown}s` : 'Gửi lại mã OTP'}</span>
                            </button>
                            <button
                                type="button"
                                onClick={() => {
                                    setStep(1)
                                    setError(null)
                                    setSuccessMessage(null)
                                }}
                                className="hover:text-white underline transition"
                            >
                                Đổi email khác
                            </button>
                        </div>

                        <button
                            type="submit"
                            className="h-12 w-full rounded-xl bg-gradient-to-r from-[#FFA726] to-[#FF5263] text-white font-extrabold shadow-[0_0_24px_rgba(255,140,50,0.45)] hover:shadow-[0_0_36px_rgba(255,100,60,0.65)] hover:-translate-y-0.5 active:scale-95 transition-all flex items-center justify-center gap-2 cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
                        >
                            <span>Lưu mật khẩu mới</span>
                            <FaArrowRight className="text-xs" />
                        </button>

                        <div className="pt-5 border-t border-white/[0.08] text-center text-sm text-white/55">
                            <Link href="/login" passHref>
                                <a className="text-[#FFA726] hover:text-[#FF6B6B] font-semibold transition-colors">
                                    ← Quay lại Đăng nhập
                                </a>
                            </Link>
                        </div>
                    </form>
                )}
            </div>
        </div>
    )
}

export default ForgotPasswordScreen
