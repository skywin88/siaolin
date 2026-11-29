import React, {
    createContext,
    FunctionComponent,
    useCallback,
    useContext,
    useEffect,
    useMemo,
    useRef,
    useState,
} from 'react'
import { createPortal } from 'react-dom'
import dynamic from 'next/dynamic'
import Router from 'next/router'
import { useSelector } from 'react-redux'
import { Movie as IMovie } from 'interfaces'
import { ReduxState } from 'store'
import { useAppDispatch } from 'hooks'
import { logout } from 'reducers/user'
import { baseUrl, fetchUserDashboardCached, invalidateUserDashboardCache } from 'utils'
import { CheckIcon, XIcon } from 'components/core/Icons'
import type { MovieHoverPortalProps } from './MovieHoverPortal'

const MovieHoverPortal = dynamic<MovieHoverPortalProps>(() => import('./MovieHoverPortal'), {
    ssr: false,
})

export interface HoverAnchorRect {
    top: number
    left: number
    right: number
    bottom: number
    width: number
    height: number
}

export interface HoverPreviewPayload {
    movie: IMovie
    rect: HoverAnchorRect
    badgeRibbon?: 'MỚI' | 'HOT' | string
}

export interface MovieHoverContextValue {
    scheduleOpen: (movie: IMovie, anchorEl: HTMLElement, badgeRibbon?: 'MỚI' | 'HOT' | string) => void
    scheduleClose: () => void
    cancelClose: () => void
    closeImmediately: () => void
    toggleBookmark: (movie: IMovie) => Promise<void>
    showToast: (text: string, tone?: 'default' | 'success' | 'error') => void
    subscribeBookmark: (movieId: string, listener: () => void) => () => void
    getIsBookmarked: (movieId: string, fallback?: boolean) => boolean
}

interface ToastState {
    id: number
    text: string
    tone: 'default' | 'success' | 'error'
}

const OPEN_INTENT_DELAY_MS = 320
const CLOSE_GRACE_DELAY_MS = 100
const TOAST_DURATION_MS = 2600

const NOOP_CONTEXT: MovieHoverContextValue = {
    scheduleOpen: () => {},
    scheduleClose: () => {},
    cancelClose: () => {},
    closeImmediately: () => {},
    toggleBookmark: async () => {},
    showToast: () => {},
    subscribeBookmark: () => () => {},
    getIsBookmarked: (_movieId: string, fallback = false) => Boolean(fallback),
}

const MovieHoverActionsContext = createContext<MovieHoverContextValue>(NOOP_CONTEXT)

let finePointerMediaQuery: MediaQueryList | null = null

function canUseFinePointerHover(): boolean {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
        return false
    }
    if (!finePointerMediaQuery) {
        finePointerMediaQuery = window.matchMedia('(hover: hover) and (pointer: fine)')
    }
    return finePointerMediaQuery.matches
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
    if (typeof window === 'undefined' || typeof document === 'undefined') return false
    try {
        if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
            await navigator.clipboard.writeText(text)
            return true
        }
    } catch {
        // Fallback to textarea copy below
    }

    const prevActive = document.activeElement as HTMLElement | null
    let textarea: HTMLTextAreaElement | null = null
    try {
        textarea = document.createElement('textarea')
        textarea.value = text
        textarea.setAttribute('readonly', '')
        textarea.style.position = 'fixed'
        textarea.style.top = '-9999px'
        textarea.style.left = '-9999px'
        textarea.style.opacity = '0'
        document.body.appendChild(textarea)
        textarea.focus()
        textarea.select()
        return document.execCommand('copy')
    } catch {
        return false
    } finally {
        if (textarea) {
            textarea.value = ''
            textarea.parentNode?.removeChild(textarea)
        }
        try {
            window.getSelection()?.removeAllRanges()
        } catch {
            // Ignore selection cleanup errors
        }
        if (prevActive && typeof prevActive.focus === 'function') {
            try {
                prevActive.focus({ preventScroll: true })
            } catch {
                try {
                    prevActive.focus()
                } catch {
                    // Ignore focus restoration errors
                }
            }
        }
    }
}

interface MovieHoverProviderProps {
    children: React.ReactNode
}

export const MovieHoverProvider: FunctionComponent<MovieHoverProviderProps> = ({ children }) => {
    const dispatch = useAppDispatch()
    const userLogin = useSelector((state: ReduxState) => (state as any).userLogin)
    const reduxToken: string = userLogin?.userInfo?.token || ''

    const dispatchRef = useRef(dispatch)
    dispatchRef.current = dispatch

    const reduxTokenRef = useRef<string>(reduxToken)
    reduxTokenRef.current = reduxToken

    // Hover portal & toast state stay strictly local inside Provider — NEVER exposed in Context
    const [mounted, setMounted] = useState(false)
    const [activePreview, setActivePreview] = useState<HoverPreviewPayload | null>(null)
    const [toast, setToast] = useState<ToastState | null>(null)
    const [portalBookmarkVersion, setPortalBookmarkVersion] = useState(0)

    const activePreviewRef = useRef<HoverPreviewPayload | null>(null)
    const activeAnchorRef = useRef<HTMLElement | null>(null)
    const bookmarkedMapRef = useRef<Record<string, boolean>>({})
    const bookmarkListenersRef = useRef<Map<string, Set<() => void>>>(new Map())
    const pendingBookmarksRef = useRef<Set<string>>(new Set())
    const openTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

    useEffect(() => {
        setMounted(true)
    }, [])

    const notifyMovieListeners = useCallback((movieId: string) => {
        const listeners = bookmarkListenersRef.current.get(movieId)
        if (!listeners || listeners.size === 0) return
        Array.from(listeners).forEach((listener) => {
            try {
                listener()
            } catch {
                // Isolate subscriber callback errors
            }
        })
    }, [])

    const notifyAllBookmarkListeners = useCallback(() => {
        bookmarkListenersRef.current.forEach((listeners) => {
            Array.from(listeners).forEach((listener) => {
                try {
                    listener()
                } catch {
                    // Isolate subscriber callback errors
                }
            })
        })
    }, [])

    const subscribeBookmark = useCallback((movieId: string, listener: () => void) => {
        const key = String(movieId || '').trim()
        if (!key) return () => {}
        let listeners = bookmarkListenersRef.current.get(key)
        if (!listeners) {
            listeners = new Set()
            bookmarkListenersRef.current.set(key, listeners)
        }
        listeners.add(listener)

        return () => {
            const current = bookmarkListenersRef.current.get(key)
            if (!current) return
            current.delete(listener)
            if (current.size === 0) {
                bookmarkListenersRef.current.delete(key)
            }
        }
    }, [])

    const getIsBookmarked = useCallback((movieId: string, fallback = false): boolean => {
        const key = String(movieId || '').trim()
        if (!key || !reduxTokenRef.current) return false
        const map = bookmarkedMapRef.current
        if (Object.prototype.hasOwnProperty.call(map, key)) {
            return Boolean(map[key])
        }
        return Boolean(fallback)
    }, [])

    const setBookmarkValue = useCallback(
        (movieId: string, nextValue: boolean) => {
            bookmarkedMapRef.current[movieId] = nextValue
            notifyMovieListeners(movieId)
            if (
                activePreviewRef.current &&
                String(activePreviewRef.current.movie._id || '') === movieId
            ) {
                setPortalBookmarkVersion((v) => v + 1)
            }
        },
        [notifyMovieListeners]
    )

    const clearAuthAndBookmarks = useCallback(() => {
        invalidateUserDashboardCache()
        reduxTokenRef.current = ''
        bookmarkedMapRef.current = {}
        notifyAllBookmarkListeners()
        if (activePreviewRef.current !== null) {
            setPortalBookmarkVersion((v) => v + 1)
        }
        if (typeof window !== 'undefined') {
            try {
                localStorage.removeItem('userInfo')
                localStorage.removeItem('token')
            } catch {
                // Ignore storage cleanup errors
            }
        }
        dispatchRef.current(logout())
    }, [notifyAllBookmarkListeners])

    // Hydrate user bookmarks on login and wipe immediately on logout / account switch
    useEffect(() => {
        bookmarkedMapRef.current = {}
        notifyAllBookmarkListeners()
        if (activePreviewRef.current !== null) {
            setPortalBookmarkVersion((v) => v + 1)
        }

        if (!reduxToken) {
            return undefined
        }

        let cancelled = false

        const hydrateBookmarks = async () => {
            try {
                const { status, data } = await fetchUserDashboardCached(reduxToken)

                if (cancelled) return

                if (status === 401) {
                    clearAuthAndBookmarks()
                    return
                }

                if (!data) return

                const rawBookmarks: any[] = Array.isArray(data?.bookmarks) ? data.bookmarks : []
                const hydratedMap: Record<string, boolean> = {}
                for (const item of rawBookmarks) {
                    const id = String(item?.movie_id || item?._id || '').trim()
                    if (id) {
                        hydratedMap[id] = true
                    }
                }

                bookmarkedMapRef.current = hydratedMap
                notifyAllBookmarkListeners()
                if (activePreviewRef.current !== null) {
                    setPortalBookmarkVersion((v) => v + 1)
                }
            } catch (err: any) {
                // Ignore transient network errors during background hydration
            }
        }

        hydrateBookmarks()

        return () => {
            cancelled = true
        }
    }, [reduxToken, notifyAllBookmarkListeners, clearAuthAndBookmarks])

    const clearOpenTimer = useCallback(() => {
        if (openTimerRef.current) {
            clearTimeout(openTimerRef.current)
            openTimerRef.current = null
        }
    }, [])

    const clearCloseTimer = useCallback(() => {
        if (closeTimerRef.current) {
            clearTimeout(closeTimerRef.current)
            closeTimerRef.current = null
        }
    }, [])

    const closeImmediately = useCallback(() => {
        if (!openTimerRef.current && !closeTimerRef.current && !activePreviewRef.current) {
            return
        }
        clearOpenTimer()
        clearCloseTimer()
        activeAnchorRef.current = null
        if (activePreviewRef.current !== null) {
            activePreviewRef.current = null
            setActivePreview(null)
        }
    }, [clearOpenTimer, clearCloseTimer])

    const cancelClose = useCallback(() => {
        clearCloseTimer()
    }, [clearCloseTimer])

    const scheduleClose = useCallback(() => {
        clearOpenTimer()
        clearCloseTimer()
        closeTimerRef.current = setTimeout(() => {
            closeTimerRef.current = null
            activeAnchorRef.current = null
            activePreviewRef.current = null
            setActivePreview(null)
        }, CLOSE_GRACE_DELAY_MS)
    }, [clearOpenTimer, clearCloseTimer])

    const scheduleOpen = useCallback(
        (movie: IMovie, anchorEl: HTMLElement, badgeRibbon?: 'MỚI' | 'HOT' | string) => {
            if (!movie || !anchorEl) return
            if (!canUseFinePointerHover()) return

            clearOpenTimer()
            clearCloseTimer()

            // Keep existing portal open without flicker if hovering back onto the exact same card
            if (
                activePreviewRef.current &&
                activeAnchorRef.current === anchorEl &&
                activePreviewRef.current.movie._id === movie._id
            ) {
                return
            }

            openTimerRef.current = setTimeout(() => {
                openTimerRef.current = null
                if (!anchorEl || !anchorEl.isConnected) return

                const domRect = anchorEl.getBoundingClientRect()
                const isVisible =
                    domRect.width > 0 &&
                    domRect.height > 0 &&
                    domRect.bottom > 0 &&
                    domRect.top < window.innerHeight &&
                    domRect.right > 0 &&
                    domRect.left < window.innerWidth

                if (!isVisible) return

                const nextPayload: HoverPreviewPayload = {
                    movie,
                    rect: {
                        top: domRect.top,
                        left: domRect.left,
                        right: domRect.right,
                        bottom: domRect.bottom,
                        width: domRect.width,
                        height: domRect.height,
                    },
                    badgeRibbon,
                }
                activeAnchorRef.current = anchorEl
                activePreviewRef.current = nextPayload
                setActivePreview(nextPayload)
            }, OPEN_INTENT_DELAY_MS)
        },
        [clearOpenTimer, clearCloseTimer]
    )

    const showToast = useCallback(
        (text: string, tone: 'default' | 'success' | 'error' = 'default') => {
            if (!text) return
            if (toastTimerRef.current) {
                clearTimeout(toastTimerRef.current)
                toastTimerRef.current = null
            }
            setToast({ id: Date.now(), text, tone })
            toastTimerRef.current = setTimeout(() => {
                toastTimerRef.current = null
                setToast(null)
            }, TOAST_DURATION_MS)
        },
        []
    )

    const toggleBookmark = useCallback(
        async (movie: IMovie) => {
            if (!movie || !movie._id) return

            const token = reduxTokenRef.current
            if (!token) {
                showToast('Vui lòng đăng nhập để lưu phim yêu thích', 'default')
                closeImmediately()
                Router.push('/login')
                return
            }

            const movieId = String(movie._id).trim()
            if (!movieId) return
            if (pendingBookmarksRef.current.has(movieId)) return
            pendingBookmarksRef.current.add(movieId)

            const currentBookmarked = Object.prototype.hasOwnProperty.call(
                bookmarkedMapRef.current,
                movieId
            )
                ? Boolean(bookmarkedMapRef.current[movieId])
                : Boolean((movie as any).is_bookmarked)
            const optimisticNext = !currentBookmarked

            setBookmarkValue(movieId, optimisticNext)

            try {
                const encodedId = encodeURIComponent(String(movieId))
                const res = await fetch(`${baseUrl}/api/users/bookmarks/${encodedId}/`, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        Authorization: `Bearer ${token}`,
                    },
                })

                if (res.ok) {
                    invalidateUserDashboardCache()
                    const data = await res.json().catch(() => ({}))
                    const syncedValue =
                        typeof data?.bookmarked === 'boolean' ? data.bookmarked : optimisticNext
                    setBookmarkValue(movieId, syncedValue)
                    showToast(
                        syncedValue ? 'Đã thêm vào Tủ phim yêu thích' : 'Đã bỏ khỏi Tủ phim',
                        syncedValue ? 'success' : 'default'
                    )
                } else if (res.status === 401) {
                    clearAuthAndBookmarks()
                    showToast('Vui lòng đăng nhập để lưu phim yêu thích', 'default')
                    closeImmediately()
                    Router.push('/login')
                } else {
                    setBookmarkValue(movieId, currentBookmarked)
                    showToast('Không thể cập nhật Tủ phim, vui lòng thử lại', 'error')
                }
            } catch {
                setBookmarkValue(movieId, currentBookmarked)
                showToast('Không thể cập nhật Tủ phim, vui lòng thử lại', 'error')
            } finally {
                pendingBookmarksRef.current.delete(movieId)
            }
        },
        [showToast, closeImmediately, setBookmarkValue, clearAuthAndBookmarks]
    )

    const handleCopyMovieLink = useCallback(
        async (movie: IMovie) => {
            const encodedSlug = encodeURIComponent(String(movie.slug || movie._id || ''))
            const url =
                typeof window !== 'undefined'
                    ? `${window.location.origin}/movie/${encodedSlug}`
                    : `/movie/${encodedSlug}`
            const copied = await copyTextToClipboard(url)
            if (copied) {
                showToast('Đã sao chép liên kết', 'success')
            } else {
                showToast('Không thể sao chép liên kết', 'error')
            }
        },
        [showToast]
    )

    // Global immediate-close listeners: scroll (capture), resize, Escape, route change
    useEffect(() => {
        if (typeof window === 'undefined') return undefined

        const handleKeyDown = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                closeImmediately()
            }
        }

        window.addEventListener('scroll', closeImmediately, { passive: true, capture: true })
        window.addEventListener('resize', closeImmediately, { passive: true })
        window.addEventListener('keydown', handleKeyDown)
        Router.events?.on('routeChangeStart', closeImmediately)

        return () => {
            window.removeEventListener('scroll', closeImmediately, { capture: true })
            window.removeEventListener('resize', closeImmediately)
            window.removeEventListener('keydown', handleKeyDown)
            Router.events?.off('routeChangeStart', closeImmediately)
            clearOpenTimer()
            clearCloseTimer()
            if (toastTimerRef.current) {
                clearTimeout(toastTimerRef.current)
                toastTimerRef.current = null
            }
        }
    }, [closeImmediately, clearOpenTimer, clearCloseTimer])

    // Referentially eternal actions value — NEVER changes after initial mount
    const actionsValue = useMemo<MovieHoverContextValue>(
        () => ({
            scheduleOpen,
            scheduleClose,
            cancelClose,
            closeImmediately,
            toggleBookmark,
            showToast,
            subscribeBookmark,
            getIsBookmarked,
        }),
        [
            scheduleOpen,
            scheduleClose,
            cancelClose,
            closeImmediately,
            toggleBookmark,
            showToast,
            subscribeBookmark,
            getIsBookmarked,
        ]
    )

    // Re-evaluates whenever activePreview changes or portalBookmarkVersion bumps
    void portalBookmarkVersion
    const portalBookmarked = activePreview
        ? getIsBookmarked(
              String(activePreview.movie._id || ''),
              Boolean((activePreview.movie as any).is_bookmarked)
          )
        : false

    return (
        <MovieHoverActionsContext.Provider value={actionsValue}>
            {children}

            {mounted && activePreview && (
                <MovieHoverPortal
                    key={activePreview.movie._id}
                    preview={activePreview}
                    isBookmarked={portalBookmarked}
                    onCancelClose={cancelClose}
                    onScheduleClose={scheduleClose}
                    onClose={closeImmediately}
                    onToggleBookmark={toggleBookmark}
                    onCopyLink={handleCopyMovieLink}
                />
            )}

            {mounted &&
                toast &&
                typeof document !== 'undefined' &&
                createPortal(
                    <div
                        role="status"
                        aria-live="polite"
                        className="fixed bottom-20 md:bottom-6 left-1/2 -translate-x-1/2 z-[70] pointer-events-none px-4 w-max max-w-[92vw]"
                    >
                        <div
                            key={toast.id}
                            className={`flex items-center gap-2.5 px-4 py-2.5 rounded-full backdrop-blur-xl border shadow-[0_14px_40px_rgba(0,0,0,0.8)] text-[13px] font-semibold animate-[fadeInUp_220ms_cubic-bezier(0.22,1,0.36,1)_forwards] ${
                                toast.tone === 'success'
                                    ? 'bg-[#181A20]/95 border-[#FF5500]/45 text-white'
                                    : toast.tone === 'error'
                                    ? 'bg-[#261419]/95 border-red-500/45 text-red-100'
                                    : 'bg-[#181A20]/95 border-white/15 text-white'
                            }`}
                        >
                            {toast.tone === 'success' && (
                                <span className="w-5 h-5 rounded-full bg-gradient-to-r from-[#FF5500] to-[#FF7315] text-white flex items-center justify-center shrink-0">
                                    <CheckIcon size={12} />
                                </span>
                            )}
                            {toast.tone === 'error' && (
                                <span className="w-5 h-5 rounded-full bg-red-500/25 text-red-400 flex items-center justify-center shrink-0">
                                    <XIcon size={12} />
                                </span>
                            )}
                            <span>{toast.text}</span>
                        </div>
                    </div>,
                    document.body
                )}
        </MovieHoverActionsContext.Provider>
    )
}

export function useMovieHover(): MovieHoverContextValue {
    return useContext(MovieHoverActionsContext)
}

export function useMovieBookmarked(movieId: string, initialValue = false): boolean {
    const { subscribeBookmark, getIsBookmarked } = useContext(MovieHoverActionsContext)
    const normalizedId = movieId ? String(movieId).trim() : ''

    const [bookmarked, setBookmarked] = useState<boolean>(() =>
        normalizedId ? getIsBookmarked(normalizedId, initialValue) : Boolean(initialValue)
    )

    useEffect(() => {
        const sync = () => {
            const next = normalizedId
                ? getIsBookmarked(normalizedId, initialValue)
                : Boolean(initialValue)
            setBookmarked((prev) => (prev === next ? prev : next))
        }

        sync()
        if (!normalizedId) return undefined

        return subscribeBookmark(normalizedId, sync)
    }, [normalizedId, initialValue, subscribeBookmark, getIsBookmarked])

    return normalizedId ? getIsBookmarked(normalizedId, initialValue) : bookmarked
}
