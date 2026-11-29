import { GetServerSideProps } from 'next'
import { getSiteOrigin } from '../lib/siteUrl'

const escapeXml = (s: string) =>
    s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&apos;')

const SitemapIndex = () => null

export const getServerSideProps: GetServerSideProps = async ({ req, res }) => {
    const siteUrl = getSiteOrigin(req) || 'http://localhost:3000'
    const backendUrl = process.env.INTERNAL_API_URL || process.env.BASE_URL || 'http://127.0.0.1:8000'

    let totalPages = 7
    let lastModIso = ''
    try {
        const metaRes = await fetch(`${backendUrl}/api/movies/sitemap-data/?page=1&page_size=5000`)
        if (metaRes.ok) {
            const data = await metaRes.json()
            if (data.pages || data.total_pages) {
                totalPages = Number(data.pages || data.total_pages)
            }
            if (Array.isArray(data.movies) && data.movies.length > 0) {
                const latestMovie = data.movies[0]
                if (latestMovie?.updatedAt) {
                    const parsed = new Date(latestMovie.updatedAt)
                    if (!Number.isNaN(parsed.getTime())) {
                        lastModIso = parsed.toISOString()
                    }
                }
            }
        }
    } catch {
        totalPages = 7
    }

    // Stable hourly timestamp fallback if backend is unavailable or latest movie date is missing
    if (!lastModIso) {
        lastModIso = new Date(Math.floor(Date.now() / 3600000) * 3600000).toISOString()
    }

    const subSitemaps = [
        `${siteUrl}/sitemap-static.xml`,
    ]

    for (let i = 1; i <= totalPages; i++) {
        subSitemaps.push(`${siteUrl}/sitemap-movies-${i}.xml`)
    }

    const xml = `<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${subSitemaps
    .map(
        (loc) => `  <sitemap>
    <loc>${escapeXml(loc)}</loc>
    <lastmod>${lastModIso}</lastmod>
  </sitemap>`
    )
    .join('\n')}
</sitemapindex>`

    res.setHeader('Content-Type', 'text/xml; charset=utf-8')
    res.setHeader('Cache-Control', 'public, s-maxage=3600, stale-while-revalidate=7200')
    res.write(xml)
    res.end()

    return {
        props: {},
    }
}

export default SitemapIndex
