import Link from 'next/link'
import { useRouter } from 'next/router'
import React, {
    FunctionComponent,
    SyntheticEvent,
    useCallback,
    useEffect,
    useRef,
    useState,
} from 'react'
import { useSelector } from 'react-redux'
import {
    CheckIcon,
    EyeIcon,
    EyeOffIcon,
    LockIcon,
    MailIcon,
    MeoPhimLogo,
    SpinnerIcon,
    UserIcon,
} from 'components/core/Icons'
import { Message, Meta, TurnstileWidget, TurnstileWidgetHandle } from 'components/shared'
import { registerUser, userRegisterSlice } from 'reducers/user'
import { ReduxState } from 'store'
import { useAppDispatch } from 'hooks'
import { cdnAssetUrl } from 'lib/cdn'
import { FALLBACK_POSTER, imageUrl, sanitizeHttpUrl, useSiteConfig } from 'utils'

const TURNSTILE_SITE_KEY = process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY || ''

export interface RegisterScreenProps {
    redirect?: string
}

const INPUT_BASE_CLASS =
    'h-12 w-full rounded-xl bg-[#0d1017]/80 border border-white/10 px-4 pl-11 text-sm text-white placeholder:text-gray-500 focus:border-[#FFA726] focus:ring-2 focus:ring-[#FFA726]/25 outline-none transition-all [&:-webkit-autofill]:[-webkit-box-shadow:0_0_0_1000px_#0d1017_inset] [&:-webkit-autofill]:[-webkit-text-fill-color:#ffffff] disabled:opacity-60'

const RegisterScreen: FunctionComponent<RegisterScreenProps> = () => {
    const [name, setName] = useState('')
    const [email, setEmail] = useState('')
    const [password, setPassword] = useState('')
    const [confirmPassword, setConfirmPassword] = useState('')
    const [showPassword, setShowPassword] = useState(false)
    const [showConfirmPassword, setShowConfirmPassword] = useState(false)
    const [clientMessage, setClientMessage] = useState('')
    const [isSuccess, setIsSuccess] = useState(false)
    const [turnstileToken, setTurnstileToken] = useState('')
    const turnstileRef = useRef<TurnstileWidgetHandle>(null)

    const router = useRouter()
    const rawRedirect = Array.isArray(router.query.redirect)
        ? router.query.redirect[0]
        : router.query.redirect
    const redirect =
        typeof rawRedirect === 'string' &&
        rawRedirect.startsWith('/') &&
        !rawRedirect.startsWith('//') &&
        !rawRedirect.includes('\\')
            ? rawRedirect
            : '/phimhay'
    const dispatch = useAppDispatch()

    const userRegister = useSelector((state: ReduxState) => state.userRegister)
    const userLogin = useSelector((state: ReduxState) => state.userLogin)
    const { loading, userInfo, error } = userRegister
    const activeUserInfo = userInfo || userLogin?.userInfo
    const { config: siteConfig } = useSiteConfig()

    const rawBackdrop = (siteConfig as any)?.login_backdrop_url
    const safeCustomBackdrop =
        (siteConfig as any)?.login_mode === 'custom_backdrop' && rawBackdrop
            ? (() => {
                  const safe = sanitizeHttpUrl(rawBackdrop, true)
                  const resolved = safe ? imageUrl(safe) : ''
                  return resolved && resolved !== FALLBACK_POSTER ? resolved : ''
              })()
            : ''
    const overlayDarkness =
        typeof (siteConfig as any)?.login_overlay_darkness === 'number'
            ? Math.max(0.4, Math.min((siteConfig as any).login_overlay_darkness, 0.85))
            : 0.65

    // Xóa lỗi cũ khi mount trang
    useEffect(() => {
        dispatch(userRegisterSlice.actions.resetRegisterError())
    }, [dispatch])

    useEffect(() => {
        if (activeUserInfo) {
            setIsSuccess(true)
            const timer = setTimeout(() => {
                router.push(redirect)
            }, 600)
            return () => clearTimeout(timer)
        }
    }, [activeUserInfo, router, redirect])

    const resetTurnstile = useCallback(() => {
        setTurnstileToken('')
        turnstileRef.current?.reset()
    }, [])

    const handleTurnstileSuccess = useCallback((token: string) => {
        setTurnstileToken(token)
        setClientMessage((prev) =>
            prev.includes('Cloudflare') || prev.includes('xác thực bảo mật') ? '' : prev
        )
    }, [])

    const handleTurnstileExpire = useCallback(() => {
        setTurnstileToken('')
    }, [])

    const handleTurnstileError = useCallback(() => {
        setTurnstileToken('')
        setClientMessage('Xác thực bảo mật Cloudflare thất bại. Vui lòng thử lại!')
    }, [])

    const submitHandler = useCallback(
        async (e: SyntheticEvent<HTMLFormElement>) => {
            e.preventDefault()
            if (loading) return
            setClientMessage('')

            if (!name.trim()) {
                setClientMessage('Vui lòng nhập tên hiển thị của bạn!')
                return
            }
            if (!email.trim() || !email.includes('@')) {
                setClientMessage('Địa chỉ email không hợp lệ. Vui lòng kiểm tra lại!')
                return
            }
            if (!password) {
                setClientMessage('Vui lòng nhập mật khẩu tài khoản!')
                return
            }
            if (password.length < 6) {
                setClientMessage(
                    'Mật khẩu chưa đủ ký tự! Mật khẩu phải có độ dài tối thiểu 6 ký tự.'
                )
                return
            }
            if (confirmPassword !== password) {
                setClientMessage('Mật khẩu xác nhận không trùng khớp!')
                return
            }
            const trimmedToken = turnstileToken.trim()
            if (!trimmedToken) {
                setClientMessage(
                    'Vui lòng hoàn thành xác thực bảo mật Cloudflare trước khi tiếp tục!'
                )
                return
            }

            try {
                const result = await dispatch(
                    registerUser({
                        name: name.trim(),
                        email: email.trim(),
                        password,
                        cf_turnstile_token: trimmedToken,
                    })
                )
                if (registerUser.rejected.match(result)) {
                    resetTurnstile()
                }
            } catch {
                resetTurnstile()
            }
        },
        [dispatch, name, email, password, confirmPassword, turnstileToken, loading, resetTurnstile]
    )

    const loginHref =
        redirect && redirect !== '/phimhay'
            ? `/login?redirect=${encodeURIComponent(redirect)}`
            : '/login'

    return (
        <div className="relative min-h-screen w-full bg-[#0d1017] flex items-center justify-center pt-24 pb-12 px-4 sm:px-6 overflow-hidden">
            <Meta title="Đăng Ký Thành Viên | MeoPhim" />

            {/* Ambient Auth Backdrop with /branding/auth-bg.webp */}
            <div
                aria-hidden="true"
                className="fixed inset-0 pointer-events-none select-none z-0 overflow-hidden"
            >
                <img
                    src={safeCustomBackdrop || cdnAssetUrl('/branding/auth-bg.webp')}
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
                {/* Brand Header */}
                <div className="text-center mb-8">
                    <Link href="/phimhay">
                        <a className="inline-flex items-center justify-center focus:outline-none">
                            <MeoPhimLogo size="lg" />
                        </a>
                    </Link>
                    <h1 className="text-2xl font-bold text-white tracking-tight mt-6">
                        Đăng ký tài khoản
                    </h1>
                    <p className="text-white/60 text-sm mt-1.5 leading-relaxed">
                        Đồng bộ tủ phim yêu thích, lịch sử xem và bình luận trên mọi thiết bị
                    </p>
                </div>

                {isSuccess && (
                    <div
                        role="status"
                        className="mb-5 p-3.5 rounded-xl bg-emerald-500/15 border border-emerald-500/35 flex items-center gap-2.5 text-emerald-300 text-sm font-medium"
                    >
                        <CheckIcon size={18} className="shrink-0 text-emerald-400" />
                        <span>Đăng ký thành công! Đang đăng nhập và chuyển hướng...</span>
                    </div>
                )}

                {(clientMessage || error) && !isSuccess && (
                    <div className="mb-5">
                        <Message variant="error">{clientMessage || error}</Message>
                    </div>
                )}

                <form className="space-y-5" onSubmit={submitHandler} noValidate>
                    <div>
                        <label
                            htmlFor="name"
                            className="block mb-2 text-xs font-medium text-white/75"
                        >
                            Tên hiển thị
                        </label>
                        <div className="relative">
                            <UserIcon
                                size={17}
                                className="absolute left-3.5 top-1/2 -translate-y-1/2 text-white/40 pointer-events-none"
                            />
                            <input
                                id="name"
                                name="name"
                                type="text"
                                autoComplete="name"
                                required
                                disabled={loading || isSuccess}
                                placeholder="Nhập tên hiển thị của bạn"
                                className={INPUT_BASE_CLASS}
                                value={name}
                                onChange={(e) => {
                                    setName(e.target.value)
                                    if (clientMessage) setClientMessage('')
                                    if (error)
                                        dispatch(userRegisterSlice.actions.resetRegisterError())
                                }}
                            />
                        </div>
                    </div>

                    <div>
                        <label
                            htmlFor="email-address"
                            className="block mb-2 text-xs font-medium text-white/75"
                        >
                            Địa chỉ email
                        </label>
                        <div className="relative">
                            <MailIcon
                                size={17}
                                className="absolute left-3.5 top-1/2 -translate-y-1/2 text-white/40 pointer-events-none"
                            />
                            <input
                                id="email-address"
                                name="email"
                                type="email"
                                autoComplete="email"
                                required
                                disabled={loading || isSuccess}
                                placeholder="name@example.com"
                                className={INPUT_BASE_CLASS}
                                value={email}
                                onChange={(e) => {
                                    setEmail(e.target.value)
                                    if (clientMessage) setClientMessage('')
                                    if (error)
                                        dispatch(userRegisterSlice.actions.resetRegisterError())
                                }}
                            />
                        </div>
                    </div>

                    <div>
                        <label
                            htmlFor="password"
                            className="block mb-2 text-xs font-medium text-white/75"
                        >
                            Mật khẩu (tối thiểu 6 ký tự)
                        </label>
                        <div className="relative">
                            <LockIcon
                                size={17}
                                className="absolute left-3.5 top-1/2 -translate-y-1/2 text-white/40 pointer-events-none"
                            />
                            <input
                                id="password"
                                name="password"
                                type={showPassword ? 'text' : 'password'}
                                autoComplete="new-password"
                                required
                                disabled={loading || isSuccess}
                                placeholder="••••••••"
                                className={`${INPUT_BASE_CLASS} pr-11`}
                                value={password}
                                onChange={(e) => {
                                    setPassword(e.target.value)
                                    if (clientMessage) setClientMessage('')
                                    if (error)
                                        dispatch(userRegisterSlice.actions.resetRegisterError())
                                }}
                            />
                            <button
                                type="button"
                                onClick={() => setShowPassword((prev) => !prev)}
                                disabled={loading || isSuccess}
                                aria-label={showPassword ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'}
                                className="absolute right-3 top-1/2 -translate-y-1/2 p-1 text-white/40 hover:text-white/80 focus:outline-none focus-visible:text-white transition-colors disabled:opacity-50"
                            >
                                {showPassword ? <EyeOffIcon size={17} /> : <EyeIcon size={17} />}
                            </button>
                        </div>
                    </div>

                    <div>
                        <label
                            htmlFor="confirm-password"
                            className="block mb-2 text-xs font-medium text-white/75"
                        >
                            Xác nhận mật khẩu
                        </label>
                        <div className="relative">
                            <LockIcon
                                size={17}
                                className="absolute left-3.5 top-1/2 -translate-y-1/2 text-white/40 pointer-events-none"
                            />
                            <input
                                id="confirm-password"
                                name="confirm-password"
                                type={showConfirmPassword ? 'text' : 'password'}
                                autoComplete="new-password"
                                required
                                disabled={loading || isSuccess}
                                placeholder="••••••••"
                                className={`${INPUT_BASE_CLASS} pr-11`}
                                value={confirmPassword}
                                onChange={(e) => {
                                    setConfirmPassword(e.target.value)
                                    if (clientMessage) setClientMessage('')
                                    if (error)
                                        dispatch(userRegisterSlice.actions.resetRegisterError())
                                }}
                            />
                            <button
                                type="button"
                                onClick={() => setShowConfirmPassword((prev) => !prev)}
                                disabled={loading || isSuccess}
                                aria-label={showConfirmPassword ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'}
                                className="absolute right-3 top-1/2 -translate-y-1/2 p-1 text-white/40 hover:text-white/80 focus:outline-none focus-visible:text-white transition-colors disabled:opacity-50"
                            >
                                {showConfirmPassword ? (
                                    <EyeOffIcon size={17} />
                                ) : (
                                    <EyeIcon size={17} />
                                )}
                            </button>
                        </div>
                    </div>

                    {/* Cloudflare Turnstile Verification */}
                    <TurnstileWidget
                        ref={turnstileRef}
                        siteKey={TURNSTILE_SITE_KEY}
                        theme="dark"
                        onSuccess={handleTurnstileSuccess}
                        onExpire={handleTurnstileExpire}
                        onError={handleTurnstileError}
                    />

                    {/* Primary CTA Button */}
                    <button
                        type="submit"
                        disabled={loading || isSuccess || !turnstileToken}
                        className="h-12 w-full rounded-xl bg-gradient-to-r from-[#FFA726] to-[#FF5263] text-white font-extrabold shadow-[0_0_24px_rgba(255,140,50,0.45)] hover:shadow-[0_0_36px_rgba(255,100,60,0.65)] hover:-translate-y-0.5 active:scale-95 transition-all flex items-center justify-center gap-2 disabled:opacity-60 disabled:cursor-not-allowed cursor-pointer"
                    >
                        {loading ? (
                            <>
                                <SpinnerIcon size={17} />
                                <span>Đang khởi tạo tài khoản...</span>
                            </>
                        ) : isSuccess ? (
                            <>
                                <CheckIcon size={17} />
                                <span>Đăng ký thành công</span>
                            </>
                        ) : (
                            <span>Tạo tài khoản</span>
                        )}
                    </button>

                    <div className="pt-5 border-t border-white/[0.08] text-center text-sm text-white/55">
                        Đã có tài khoản?{' '}
                        <Link href={loginHref}>
                            <a className="text-[#FFA726] hover:text-[#FF6B6B] font-semibold transition-colors">
                                Đăng nhập ngay
                            </a>
                        </Link>
                    </div>
                </form>
            </div>
        </div>
    )
}

export default RegisterScreen
