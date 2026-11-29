import React, { FunctionComponent } from 'react'
import { GetServerSideProps } from 'next'
import HomeComponent, { CuratedDashboardData, HomeProps } from 'components/home'
import { getInternalProxyHeaders } from 'utils/api'
import { getSiteOrigin } from 'lib/siteUrl'

export interface PhimHayProps extends HomeProps {}

export type { CuratedDashboardData }

const PhimHay: FunctionComponent<PhimHayProps> = (props) => {
    return <HomeComponent {...props} />
}

export const getServerSideProps: GetServerSideProps = async (ctx) => {
    ctx.res.setHeader('Cache-Control', 'public, s-maxage=2, stale-while-revalidate=10')
    const backendUrl =
        process.env.INTERNAL_API_URL || process.env.BACKEND_URL || 'http://127.0.0.1:8000'
    const curatedUrl = `${backendUrl}/api/movies/dashboard-curated/`
    const heroUrl = `${backendUrl}/api/hero-banners/`
    const siteUrl = getSiteOrigin(ctx.req) || 'http://localhost:3000'
    const canonicalUrl = `${siteUrl}/phimhay`

    const proxySecret =
        process.env.INTERNAL_SYNC_SECRET ||
        process.env.REVALIDATE_SECRET ||
        process.env.INTERNAL_PROXY_SECRET ||
        ''
    const rawForwardedFor = ctx.req.headers['x-forwarded-for']
    const forwardedFor = Array.isArray(rawForwardedFor)
        ? rawForwardedFor.join(', ')
        : (rawForwardedFor as string) || ctx.req.socket?.remoteAddress || ''
    const ssrHeaders: Record<string, string> = {
        Accept: 'application/json',
        ...(proxySecret ? { 'X-Internal-Proxy-Secret': proxySecret } : {}),
        ...(forwardedFor ? { 'X-Forwarded-For': forwardedFor } : {}),
        ...getInternalProxyHeaders(ctx.req),
    }

    try {
        const controller = new AbortController()
        const timeoutId = setTimeout(() => controller.abort(), 6000)

        let initialCuratedData: any = null
        let initialHeroData: any = null
        let initialError: string | null = null

        // 1. Fetch curated dashboard first. Backend getCuratedDashboard includes hero_banners by default.
        try {
            const curatedRes = await fetch(curatedUrl, {
                signal: controller.signal as any,
                headers: ssrHeaders,
                cache: 'no-store',
            })
            if (curatedRes.ok) {
                initialCuratedData = await curatedRes.json().catch(() => null)
            } else {
                console.error(
                    `[SSR /phimhay] Fetch failed (${curatedRes.status}) for ${curatedUrl}`
                )
                if (curatedRes.status >= 500) {
                    initialError =
                        'Không thể tải danh sách phim từ máy chủ. Vui lòng kiểm tra kết nối Backend/Database hoặc thử lại.'
                }
            }
        } catch (curatedErr: any) {
            console.error(
                `[SSR /phimhay] Fetch error for ${curatedUrl}:`,
                curatedErr?.message || curatedErr
            )
            initialError =
                'Không thể tải danh sách phim từ máy chủ. Vui lòng kiểm tra kết nối Backend/Database hoặc thử lại.'
        }

        // Check if /api/movies/dashboard-curated/ already returned hero_banners
        if (initialCuratedData?.hero_banners) {
            initialHeroData = initialCuratedData.hero_banners
        } else {
            // Only fetch separate hero banners as fallback if curated dashboard did not supply it
            try {
                const heroRes = await fetch(heroUrl, {
                    signal: controller.signal as any,
                    headers: ssrHeaders,
                    cache: 'no-store',
                })
                if (heroRes.ok) {
                    initialHeroData = await heroRes.json().catch(() => null)
                } else {
                    console.error(
                        `[SSR /phimhay] Fallback hero fetch failed (${heroRes.status}) for ${heroUrl}`
                    )
                }
            } catch (heroErr: any) {
                console.error(
                    `[SSR /phimhay] Fallback hero fetch error for ${heroUrl}:`,
                    heroErr?.message || heroErr
                )
            }
        }
        clearTimeout(timeoutId)

        if (!initialCuratedData) {
            // Never let Nginx/Cloudflare cache a degraded/error SSR page
            ctx.res.setHeader('Cache-Control', 'private, no-cache, no-store, must-revalidate')
        }

        return {
            props: {
                initialCuratedData: initialCuratedData || null,
                initialHeroData: initialHeroData || null,
                initialError: initialCuratedData ? null : initialError,
                canonicalUrl,
            },
        }
    } catch (err: any) {
        console.error('[SSR /phimhay] Unexpected SSR error:', err?.message || err)
    }

    ctx.res.setHeader('Cache-Control', 'private, no-cache, no-store, must-revalidate')
    return {
        props: {
            initialCuratedData: null,
            initialHeroData: null,
            initialError:
                'Không thể tải danh sách phim từ máy chủ. Vui lòng kiểm tra kết nối Backend/Database hoặc thử lại.',
            canonicalUrl,
        },
    }
}

export default PhimHay
