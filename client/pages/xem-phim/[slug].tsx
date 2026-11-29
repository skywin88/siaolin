import React from 'react'
import { GetServerSideProps } from 'next'
import MovieScreen from '../movie/[id]'
import { getInternalProxyHeaders } from 'utils/api'

export const getServerSideProps: GetServerSideProps = async (context) => {
    const rawSlug = context.params?.slug || context.params?.id
    const slug = typeof rawSlug === 'string' ? rawSlug.trim() : Array.isArray(rawSlug) ? rawSlug[0]?.trim() : ''
    
    if (!slug || !/^[a-zA-Z0-9._-]+$/.test(slug) || slug.includes('..')) {
        return { notFound: true }
    }

    const backendUrl =
        process.env.INTERNAL_API_URL || process.env.BACKEND_URL || 'http://127.0.0.1:8000'
    const proxySecret =
        process.env.INTERNAL_SYNC_SECRET ||
        process.env.REVALIDATE_SECRET ||
        process.env.INTERNAL_PROXY_SECRET ||
        ''
    const rawForwardedFor = context.req.headers['x-forwarded-for']
    const forwardedFor = Array.isArray(rawForwardedFor)
        ? rawForwardedFor.join(', ')
        : (rawForwardedFor as string) || context.req.socket?.remoteAddress || ''
    const ssrHeaders: Record<string, string> = {
        Accept: 'application/json',
        ...(proxySecret ? { 'X-Internal-Proxy-Secret': proxySecret } : {}),
        ...(forwardedFor ? { 'X-Forwarded-For': forwardedFor } : {}),
        ...getInternalProxyHeaders(context.req),
    }

    try {
        const controller = new AbortController()
        const timeoutId = setTimeout(() => controller.abort(), 8000)
        const res = await fetch(`${backendUrl}/api/movies/${encodeURIComponent(slug)}/`, {
            signal: controller.signal as any,
            headers: ssrHeaders,
        })
        clearTimeout(timeoutId)

        if (!res.ok) {
            if (res.status === 404) {
                return { notFound: true }
            }
            if (context.res) {
                context.res.statusCode = 503
                context.res.setHeader('Retry-After', '60')
                context.res.setHeader('Cache-Control', 'no-store, no-cache, must-revalidate')
            }
            return {
                props: {
                    initialMovie: null,
                    initialError: 'Máy chủ tạm thời bận, vui lòng thử lại sau giây lát.',
                },
            }
        }

        const initialMovie = await res.json()
        if (!initialMovie || (!initialMovie._id && !initialMovie.name && !initialMovie.slug)) {
            return { notFound: true }
        }

        // Canonical 301 Redirect: If accessed via UUID or non-canonical slug, redirect to canonical slug
        if (initialMovie.slug && slug !== initialMovie.slug) {
            const extraParams = new URLSearchParams()
            Object.entries(context.query || {}).forEach(([k, v]) => {
                if (k !== 'slug' && k !== 'id' && v !== undefined) {
                    extraParams.set(k, Array.isArray(v) ? v[0] : String(v))
                }
            })
            const qs = extraParams.toString()
            return {
                redirect: {
                    destination: `/xem-phim/${encodeURIComponent(initialMovie.slug)}${qs ? `?${qs}` : ''}`,
                    permanent: true,
                },
            }
        }

        // Cache-Control headers for OTT video watch stage
        if (context.res) {
            context.res.setHeader('Cache-Control', 'public, s-maxage=60, stale-while-revalidate=300')
            context.res.setHeader('CDN-Cache-Control', 'public, s-maxage=120, stale-while-revalidate=600')
        }

        return {
            props: {
                initialMovie,
                initialError: null,
            },
        }
    } catch {
        if (context.res) {
            context.res.statusCode = 503
            context.res.setHeader('Retry-After', '60')
            context.res.setHeader('Cache-Control', 'no-store, no-cache, must-revalidate')
        }
        return {
            props: {
                initialMovie: null,
                initialError: 'Máy chủ tạm thời bận, vui lòng thử lại sau giây lát.',
            },
        }
    }
}

export default MovieScreen
