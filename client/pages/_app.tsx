import 'styles/global.css'
import 'styles/admin-theme.css'
import Router, { useRouter } from 'next/router'
import dynamic from 'next/dynamic'
import Head from 'next/head'
import NProgress from 'nprogress'
import { AppProps } from 'next/app'
import React, { useState, useEffect, useLayoutEffect } from 'react'
import { MotionConfig } from 'framer-motion'
import { useStore } from 'react-redux'
import { Persistor } from 'redux-persist'
import { PersistGate } from 'redux-persist/integration/react'

import Header from 'components/core/Header'
import Footer from 'components/core/Footer'
import { MovieHoverProvider } from 'components/movie/MovieHoverContext'
import PopunderAd from 'components/shared/PopunderAd'
import AdSlot from 'components/shared/AdSlot'
import { AdProvider } from 'contexts/AdContext'
import { wrapper } from 'store'
import { SiteConfigProvider } from 'utils/SiteConfigContext'
import { useViewportMode } from 'hooks/useViewportMode'
import { useSpatialNavigation } from 'hooks/useSpatialNavigation'
import {
    DEVTOOLS_LOCKDOWN_EVENT,
    DEVTOOLS_UNLOCK_EVENT,
    isAdminContext,
    isDevToolsExempt,
    isOuterInnerDeltaTriggered,
} from 'utils/antiDevtoolsCore'

const ChatWidget = dynamic(() => import('components/core/ChatWidget'), { ssr: false })
const AntiDevTools = dynamic(() => import('components/shared/AntiDevTools'), { ssr: false })

function MyApp({ Component, pageProps }: AppProps) {
    const store: any = useStore()
    const persistor: Persistor = store?.__persistor
    const router = useRouter()
    const viewport = useViewportMode()
    const pathname = router?.pathname || ''
    const isAdmin = isAdminContext(pathname)
    const isDevToolsBypassed = isDevToolsExempt(pathname)
    const isDedicatedAdminRoute = pathname.startsWith('/admin') || pathname.startsWith('/mralex')
    useSpatialNavigation(viewport.mounted && viewport.isTV)
    const useIsomorphicLayoutEffect = typeof window !== 'undefined' ? useLayoutEffect : useEffect

    const [isDevToolsLocked, setIsDevToolsLocked] = useState<boolean>(false)

    // Register NProgress route listeners with proper cleanup
    useEffect(() => {
        const handleStart = () => NProgress.start()
        const handleDone = () => NProgress.done()
        Router.events.on('routeChangeStart', handleStart)
        Router.events.on('routeChangeComplete', handleDone)
        Router.events.on('routeChangeError', handleDone)
        return () => {
            Router.events.off('routeChangeStart', handleStart)
            Router.events.off('routeChangeComplete', handleDone)
            Router.events.off('routeChangeError', handleDone)
        }
    }, [])

    useIsomorphicLayoutEffect(() => {
        if (typeof window === 'undefined') return

        try {
            const preloadStyle = document.getElementById('antidevtools-preload-hide')
            if (preloadStyle) {
                preloadStyle.remove()
            }
        } catch (e) {}

        if (isDevToolsExempt(pathname)) {
            setIsDevToolsLocked(false)
            return
        }

        if (Boolean(window.__MEOPHIM_DEVTOOLS_LOCKED__) || isOuterInnerDeltaTriggered()) {
            setIsDevToolsLocked(true)
        } else {
            setIsDevToolsLocked(false)
        }

        const handleLockdown = () => {
            if (isDevToolsExempt(pathname)) {
                setIsDevToolsLocked(false)
                return
            }
            setIsDevToolsLocked(true)
        }
        const handleUnlock = () => {
            setIsDevToolsLocked(false)
        }
        window.addEventListener(DEVTOOLS_LOCKDOWN_EVENT, handleLockdown)
        window.addEventListener(DEVTOOLS_UNLOCK_EVENT, handleUnlock)
        return () => {
            window.removeEventListener(DEVTOOLS_LOCKDOWN_EVENT, handleLockdown)
            window.removeEventListener(DEVTOOLS_UNLOCK_EVENT, handleUnlock)
        }
    }, [isAdmin, isDevToolsBypassed, pathname, router?.asPath])

    // Block browser keyboard zoom (Ctrl+/-/0) without blocking smooth scrolling compositor.
    // Gesture/pinch zoom prevention is handled natively via CSS touch-action: pan-y on containers.
    useEffect(() => {
        if (typeof window === 'undefined') return

        const ZOOM_KEYS = new Set([
            '+',
            '-',
            '=',
            '_',
            '0',
            'NumpadAdd',
            'NumpadSubtract',
            'Numpad0',
        ])

        const handleZoomKeyDown = (e: KeyboardEvent) => {
            if ((e.ctrlKey || e.metaKey) && (ZOOM_KEYS.has(e.key) || ZOOM_KEYS.has(e.code))) {
                e.preventDefault()
            }
        }

        window.addEventListener('keydown', handleZoomKeyDown, { capture: true })

        return () => {
            window.removeEventListener('keydown', handleZoomKeyDown, { capture: true } as any)
        }
    }, [])

    const isGateway = pathname === '/'
    const isWatchTogetherRoom = pathname.startsWith('/watch-together/')
    const shouldRenderChatWidget = !isGateway && !isWatchTogetherRoom && viewport.mounted
    const isAuthPage = pathname === '/login' || pathname === '/register' || pathname === '/forgot-password'
    const isProfilePage = pathname.startsWith('/profile') || pathname === '/tai-khoan'
    const isGlobalAdExcluded =
        isAdmin ||
        isGateway ||
        isWatchTogetherRoom ||
        isAuthPage ||
        isProfilePage ||
        pathname.startsWith('/mralex') ||
        pathname.startsWith('/admin')

    const isFullBleed =
        pathname === '/' ||
        pathname === '/phimhay' ||
        pathname === '/movie/[id]' ||
        pathname === '/phim/[slug]' ||
        pathname === '/xem-phim/[slug]' ||
        pathname === '/page/[pageNumber]' ||
        pathname === '/search/[keyword]' ||
        pathname === '/search/[keyword]/page/[pageNumber]' ||
        isWatchTogetherRoom ||
        isAuthPage ||
        isProfilePage

    const showTier2 =
        !isDedicatedAdminRoute &&
        !isGateway &&
        pathname !== '/movie/[id]' &&
        !isAuthPage &&
        !isProfilePage

    const content = isDedicatedAdminRoute ? (
        <main className="w-full min-h-screen" style={{ touchAction: 'pan-y pinch-zoom' }}>
            <Component {...pageProps} />
        </main>
    ) : isGateway ? (
        <main className="w-full min-h-[100dvh] bg-[var(--bg-page,#0d1017)]" style={{ touchAction: 'pan-y pinch-zoom' }}>
            <Component {...pageProps} />
        </main>
    ) : (
        <MovieHoverProvider>
                <div
                    data-fine-pointer={viewport.mounted && viewport.isFinePointer ? 'true' : 'false'}
                    data-tv={viewport.mounted && viewport.isTV ? 'true' : 'false'}
                    className="min-h-screen flex flex-col text-[#F8FAFC] font-sans relative bg-[var(--bg-page)]"
                    style={{ touchAction: 'pan-y pinch-zoom' }}
                >
                    {!isAuthPage && !isProfilePage && !isWatchTogetherRoom && <div className="bg-mesh" />}
                    {!isWatchTogetherRoom && <Header />}
                    {isFullBleed ? (
                        <main className="w-full flex-1">
                            <Component {...pageProps} />
                        </main>
                    ) : (
                        <main className="w-full max-w-[1640px] mx-auto px-5 sm:px-8 lg:px-12 flex-1 pb-12 pt-[84px]">
                            <Component {...pageProps} />
                        </main>
                    )}
                    {!isAuthPage && !isWatchTogetherRoom && (
                        <div className={isProfilePage ? '[&>footer]:mt-0' : ''}>
                            <Footer />
                        </div>
                    )}
                    {shouldRenderChatWidget && <ChatWidget />}
                    {!isGlobalAdExcluded && (
                        <>
                            <AdSlot position="sticky_top" />
                            <AdSlot position="sticky_left" />
                            <AdSlot position="sticky_right" />
                            <AdSlot position="popup_overlay" />
                            <AdSlot position="sticky_bottom" />
                            <AdSlot position="floating_corner" />
                        </>
                    )}
                </div>
        </MovieHoverProvider>
    )

    if (isDevToolsLocked && !isDevToolsBypassed) {
        return (
            <>
                <Head>
                    <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
                    <link rel="preload" as="image" href="/branding/stop-devtools.gif" />
                    <link rel="preload" as="image" href="/branding/stop-devtools.webp" type="image/webp" />
                </Head>
                <AntiDevTools />
                <div
                    key="antidevtools-lockdown"
                    id="antidevtools-root-lockdown"
                    className="fixed inset-0 z-[999999] bg-[#0a0b10] flex flex-col items-center justify-center p-6 text-center select-none"
                >
                    <img
                        src="/branding/stop-devtools.gif"
                        alt="Stop"
                        onError={(e) => {
                            const img = e.currentTarget
                            if (!img.dataset.fallback) {
                                img.dataset.fallback = '1'
                                img.src = '/branding/stop-devtools.webp'
                            } else if (img.dataset.fallback === '1') {
                                img.dataset.fallback = '2'
                                img.src = '/images/Stop%20Man%20With%20Beard%20GIF.gif'
                            } else {
                                img.onerror = null
                            }
                        }}
                        className="w-64 max-w-[80vw] h-auto object-contain rounded-2xl shadow-2xl mb-6 border border-white/10 pointer-events-none"
                        draggable={false}
                    />
                    <p className="text-xl sm:text-2xl font-bold text-white tracking-wide mb-2">
                        Chúc bạn 1 ngày tốt lành
                    </p>
                    <p className="text-base sm:text-lg font-semibold text-amber-400">
                        Đừng nghịch nữa bạn yêu
                    </p>
                </div>
            </>
        )
    }

    return (
        <MotionConfig reducedMotion="user">
            <Head>
                <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
                <link rel="preload" as="image" href="/branding/stop-devtools.gif" />
                <link rel="preload" as="image" href="/branding/stop-devtools.webp" type="image/webp" />
            </Head>
            <SiteConfigProvider>
            <AdProvider>
            <AntiDevTools />
            <React.Fragment key="app-shell">
                {!isGateway && <PopunderAd />}
                {persistor ? (
                    <PersistGate persistor={persistor} loading={content}>
                        {content}
                    </PersistGate>
                ) : (
                    content
                )}
            </React.Fragment>
            </AdProvider>
            </SiteConfigProvider>
        </MotionConfig>
    )
}

export default wrapper.withRedux(MyApp)
