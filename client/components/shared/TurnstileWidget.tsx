import React, {
    forwardRef,
    useEffect,
    useImperativeHandle,
    useRef,
    useState,
} from 'react'

const TURNSTILE_SCRIPT_SRC =
    'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'

interface TurnstileRenderOptions {
    sitekey: string
    theme?: 'dark' | 'light' | 'auto'
    callback?: (token: string) => void
    'expired-callback'?: () => void
    'error-callback'?: (errorCode?: string | number) => void
}

interface TurnstileApi {
    render: (container: HTMLElement | string, options: TurnstileRenderOptions) => string
    reset: (widgetId?: string) => void
    remove: (widgetId?: string) => void
}

declare global {
    interface Window {
        turnstile?: TurnstileApi
    }
}

export interface TurnstileWidgetHandle {
    reset: () => void
}

export interface TurnstileWidgetProps {
    siteKey?: string
    theme?: 'dark' | 'light' | 'auto'
    onSuccess: (token: string) => void
    onExpire?: () => void
    onError?: () => void
    className?: string
}

let turnstileScriptPromise: Promise<TurnstileApi> | null = null

function loadTurnstileScript(): Promise<TurnstileApi> {
    if (typeof window === 'undefined') {
        return Promise.reject(new Error('Turnstile can only be loaded in the browser'))
    }
    if (window.turnstile) {
        return Promise.resolve(window.turnstile)
    }
    if (turnstileScriptPromise) {
        return turnstileScriptPromise
    }

    turnstileScriptPromise = new Promise<TurnstileApi>((resolve, reject) => {
        const existingScript = document.querySelector<HTMLScriptElement>(
            `script[src="${TURNSTILE_SCRIPT_SRC}"]`
        )
        const targetScript = existingScript || document.createElement('script')

        const handleLoad = () => {
            if (window.turnstile) {
                resolve(window.turnstile)
            } else {
                turnstileScriptPromise = null
                reject(new Error('Cloudflare Turnstile API failed to initialize'))
            }
        }

        const handleError = () => {
            turnstileScriptPromise = null
            if (targetScript.parentNode) {
                targetScript.parentNode.removeChild(targetScript)
            }
            reject(new Error('Failed to load Cloudflare Turnstile script'))
        }

        targetScript.addEventListener('load', handleLoad, { once: true })
        targetScript.addEventListener('error', handleError, { once: true })

        if (!existingScript) {
            targetScript.src = TURNSTILE_SCRIPT_SRC
            targetScript.async = true
            targetScript.defer = true
            document.head.appendChild(targetScript)
        }
    })

    return turnstileScriptPromise
}

type WidgetStatus = 'loading' | 'ready' | 'missing-key' | 'error'

const TurnstileWidget = forwardRef<TurnstileWidgetHandle, TurnstileWidgetProps>(
    ({ siteKey, theme = 'dark', onSuccess, onExpire, onError, className = '' }, ref) => {
        const resolvedSiteKey = (
            siteKey ??
            process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY ??
            ''
        ).trim()

        const containerRef = useRef<HTMLDivElement | null>(null)
        const widgetIdRef = useRef<string | null>(null)

        const onSuccessRef = useRef(onSuccess)
        const onExpireRef = useRef(onExpire)
        const onErrorRef = useRef(onError)

        onSuccessRef.current = onSuccess
        onExpireRef.current = onExpire
        onErrorRef.current = onError

        const [status, setStatus] = useState<WidgetStatus>(
            resolvedSiteKey ? 'loading' : 'missing-key'
        )
        const [retryKey, setRetryKey] = useState(0)

        const handleRetry = () => {
            turnstileScriptPromise = null
            if (typeof window !== 'undefined' && !window.turnstile) {
                const existingScript = document.querySelector<HTMLScriptElement>(
                    `script[src="${TURNSTILE_SCRIPT_SRC}"]`
                )
                if (existingScript?.parentNode) {
                    existingScript.parentNode.removeChild(existingScript)
                }
            }
            setStatus('loading')
            setRetryKey((prev) => prev + 1)
        }

        useImperativeHandle(
            ref,
            () => ({
                reset: () => {
                    if (
                        widgetIdRef.current &&
                        typeof window !== 'undefined' &&
                        window.turnstile
                    ) {
                        try {
                            window.turnstile.reset(widgetIdRef.current)
                        } catch {
                            // Ignore reset failure if widget was already torn down
                        }
                    }
                },
            }),
            []
        )

        useEffect(() => {
            if (!resolvedSiteKey) {
                setStatus('missing-key')
                return
            }

            let cancelled = false
            setStatus('loading')

            loadTurnstileScript()
                .then((turnstile) => {
                    if (cancelled || !containerRef.current) return

                    if (widgetIdRef.current) {
                        try {
                            turnstile.remove(widgetIdRef.current)
                        } catch {
                            // Ignore cleanup error before re-render
                        }
                        widgetIdRef.current = null
                    }

                    const id = turnstile.render(containerRef.current, {
                        sitekey: resolvedSiteKey,
                        theme,
                        callback: (token: string) => {
                            onSuccessRef.current?.(token)
                        },
                        'expired-callback': () => {
                            onExpireRef.current?.()
                        },
                        'error-callback': (errorCode?: string | number) => {
                            console.warn('[Turnstile] widget error:', errorCode)
                            onErrorRef.current?.()
                        },
                    })

                    widgetIdRef.current = id
                    if (!cancelled) {
                        setStatus('ready')
                    }
                })
                .catch(() => {
                    if (!cancelled) {
                        setStatus('error')
                        onErrorRef.current?.()
                    }
                })

            return () => {
                cancelled = true
                if (
                    widgetIdRef.current &&
                    typeof window !== 'undefined' &&
                    window.turnstile
                ) {
                    try {
                        window.turnstile.remove(widgetIdRef.current)
                    } catch {
                        // Ignore cleanup error on unmount
                    }
                    widgetIdRef.current = null
                }
            }
        }, [resolvedSiteKey, theme, retryKey])

        if (status === 'missing-key') {
            return (
                <div
                    role="alert"
                    className={`w-full rounded-xl bg-amber-500/10 border border-amber-500/30 px-3.5 py-2.5 text-xs text-amber-300 text-center ${className}`}
                >
                    Chưa cấu hình khóa bảo mật Cloudflare Turnstile (NEXT_PUBLIC_TURNSTILE_SITE_KEY).
                </div>
            )
        }

        if (status === 'error') {
            return (
                <div
                    role="alert"
                    className={`w-full rounded-xl bg-red-500/10 border border-red-500/30 px-3.5 py-2.5 text-xs text-red-300 text-center space-y-2 ${className}`}
                >
                    <p>
                        Không thể tải xác thực bảo mật Cloudflare. Vui lòng tắt trình chặn quảng cáo hoặc thử lại.
                    </p>
                    <button
                        type="button"
                        onClick={handleRetry}
                        className="inline-flex items-center justify-center rounded-lg bg-red-500/20 hover:bg-red-500/30 border border-red-400/35 px-3 py-1.5 text-xs font-semibold text-red-100 transition-colors cursor-pointer"
                    >
                        Thử lại xác thực
                    </button>
                </div>
            )
        }

        return (
            <div
                className={`relative flex flex-col items-center justify-center w-full min-h-[65px] ${className}`}
            >
                {status === 'loading' && (
                    <div
                        aria-hidden="true"
                        className="absolute inset-0 flex items-center justify-center pointer-events-none"
                    >
                        <div className="w-[300px] max-w-full h-[65px] rounded-lg bg-white/[0.04] border border-white/10 animate-pulse flex items-center justify-center gap-2.5 text-xs text-white/45">
                            <span className="h-3.5 w-3.5 rounded-full border-2 border-white/25 border-t-[#FFA726] animate-spin" />
                            <span>Đang tải xác thực bảo mật...</span>
                        </div>
                    </div>
                )}
                <div ref={containerRef} className="flex justify-center" />
            </div>
        )
    }
)

TurnstileWidget.displayName = 'TurnstileWidget'

export default TurnstileWidget
