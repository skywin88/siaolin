import React, { FunctionComponent } from 'react'
import { GetServerSideProps } from 'next'
import MovieDetailScreen from 'components/movie-detail/MovieDetailScreen'
import { Movie as MovieType } from 'interfaces'
import { getInternalProxyHeaders } from 'utils/api'

interface PhimPageProps {
    movie: MovieType | null
    error?: string | null
}

const PhimDetailPage: FunctionComponent<PhimPageProps> = ({ movie, error }) => {
    if (!movie) {
        return (
            <div className="min-h-[70vh] flex flex-col items-center justify-center text-center p-6 text-slate-300">
                <h1 className="text-xl font-bold text-white mb-2">Không tìm thấy thông tin phim</h1>
                <p className="text-sm text-slate-400">{error || 'Bộ phim này có thể đã bị gỡ hoặc đường dẫn không hợp lệ.'}</p>
            </div>
        )
    }

    return <MovieDetailScreen movie={movie} />
}

export const getServerSideProps: GetServerSideProps = async (context) => {
    const { slug } = context.params || {}
    if (!slug || typeof slug !== 'string' || slug.includes('..')) {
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
        const timeoutId = setTimeout(() => controller.abort(), 6000)
        const res = await fetch(`${backendUrl}/api/movies/${encodeURIComponent(slug)}/`, {
            signal: controller.signal as any,
            headers: ssrHeaders,
        })
        clearTimeout(timeoutId)

        if (!res.ok) {
            if (res.status === 404) {
                return { notFound: true }
            }
            return {
                props: {
                    movie: null,
                    error: 'Hệ thống tạm thời bận, vui lòng thử lại sau giây lát.',
                },
            }
        }

        const movie = await res.json()
        if (!movie || (!movie._id && !movie.name && !movie.slug)) {
            return { notFound: true }
        }

        if (context.res) {
            context.res.setHeader(
                'Cache-Control',
                'public, s-maxage=120, stale-while-revalidate=600'
            )
            context.res.setHeader(
                'CDN-Cache-Control',
                'public, s-maxage=300, stale-while-revalidate=86400'
            )
        }

        // Canonical 301 Redirect: If slug doesn't match canonical slug
        if (movie.slug && slug !== movie.slug) {
            return {
                redirect: {
                    destination: `/phim/${encodeURIComponent(movie.slug)}`,
                    permanent: true,
                },
            }
        }

        return {
            props: {
                movie,
                error: null,
            },
        }
    } catch {
        return {
            props: {
                movie: null,
                error: 'Không thể kết nối đến máy chủ phim.',
            },
        }
    }
}

export default PhimDetailPage
