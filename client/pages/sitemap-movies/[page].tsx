import { GetServerSideProps } from 'next'
import { getSiteOrigin } from '../../lib/siteUrl'

function escapeXml(unsafe: string): string {
    return unsafe
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&apos;')
}

const SitemapMoviesChunk = () => null

export const getServerSideProps: GetServerSideProps = async ({ req, res, params }) => {
    const rawPage = params?.page
    const pageStr = Array.isArray(rawPage) ? rawPage[0] : (rawPage || '')
    const cleanPageStr = pageStr.replace(/\.xml$/i, '')
    const pageNum = parseInt(cleanPageStr, 10)

    if (Number.isNaN(pageNum) || pageNum < 1) {
        res.statusCode = 404
        res.end()
        return {
            props: {},
        }
    }

    const siteUrl = getSiteOrigin(req) || 'http://localhost:3000'
    const backendUrl = process.env.INTERNAL_API_URL || process.env.BASE_URL || 'http://127.0.0.1:8000'

    let movies: any[] = []
    let totalPages = 1
    try {
        const apiRes = await fetch(`${backendUrl}/api/movies/sitemap-data/?page=${pageNum}&page_size=5000`)
        if (apiRes.ok) {
            const data = await apiRes.json()
            totalPages = Number(data.pages || data.total_pages) || 1
            movies = data.movies || []
        } else {
            if (apiRes.status >= 500) {
                res.statusCode = 503
                res.setHeader('Retry-After', '60')
                res.end()
                return { props: {} }
            }
            res.statusCode = 404
            res.end()
            return { props: {} }
        }
    } catch {
        res.statusCode = 503
        res.setHeader('Retry-After', '60')
        res.end()
        return { props: {} }
    }

    if (pageNum > totalPages || movies.length === 0) {
        res.statusCode = 404
        res.end()
        return {
            props: {},
        }
    }

    const fallbackIso = new Date().toISOString().slice(0, 10) + 'T00:00:00.000Z'
    const xml = `<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${movies
    .map((m) => {
        const slug = String(m.slug || m._id)
        const d = m.updatedAt ? new Date(m.updatedAt) : null
        const lastMod = d && !Number.isNaN(d.getTime()) ? d.toISOString() : fallbackIso
        return `  <url>
    <loc>${escapeXml(`${siteUrl}/movie/${slug}`)}</loc>
    <lastmod>${lastMod}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>0.8</priority>
  </url>`
    })
    .join('\n')}
</urlset>`

    res.setHeader('Content-Type', 'text/xml; charset=utf-8')
    res.setHeader('Cache-Control', 'public, s-maxage=3600, stale-while-revalidate=7200')
    res.write(xml)
    res.end()

    return {
        props: {},
    }
}

export default SitemapMoviesChunk
