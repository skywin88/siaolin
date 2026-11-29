import { GetServerSideProps } from 'next'
import { getSiteOrigin } from '../lib/siteUrl'

const escapeXml = (s: string) =>
    s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&apos;')

const SitemapStaticXml = () => null

export const getServerSideProps: GetServerSideProps = async ({ req, res }) => {
    const siteUrl = getSiteOrigin(req) || 'http://localhost:3000'
    const nowIso = new Date().toISOString().slice(0, 10) + 'T00:00:00.000Z'

    const genres = [
        'Hành Động', 'Viễn Tưởng', 'Phiêu Lưu', 'Hoạt Hình', 'Kinh Dị',
        'Hài Hước', 'Tình Cảm', 'Bí Ẩn', 'Chính Kịch', 'Giả Tưởng',
    ]

    const countries = [
        'Âu Mỹ', 'Hàn Quốc', 'Nhật Bản', 'Trung Quốc', 'Việt Nam', 'Thái Lan', 'Đài Loan', 'Anh',
    ]

    const staticUrls = [
        { loc: `${siteUrl}/`, priority: '1.0', changefreq: 'hourly' },
        { loc: `${siteUrl}/phimhay`, priority: '1.0', changefreq: 'hourly' },
        { loc: `${siteUrl}/loc-phim`, priority: '0.9', changefreq: 'daily' },
        { loc: `${siteUrl}/loc-phim?type=single`, priority: '0.9', changefreq: 'daily' },
        { loc: `${siteUrl}/loc-phim?type=series`, priority: '0.9', changefreq: 'daily' },
        { loc: `${siteUrl}/about?tab=tos`, priority: '0.4', changefreq: 'monthly' },
        { loc: `${siteUrl}/about?tab=dmca`, priority: '0.4', changefreq: 'monthly' },
        { loc: `${siteUrl}/about?tab=privacy`, priority: '0.4', changefreq: 'monthly' },
    ]

    genres.forEach((g) => {
        staticUrls.push({
            loc: `${siteUrl}/loc-phim?genre=${encodeURIComponent(g)}`,
            priority: '0.8',
            changefreq: 'daily',
        })
    })

    countries.forEach((c) => {
        staticUrls.push({
            loc: `${siteUrl}/loc-phim?country=${encodeURIComponent(c)}`,
            priority: '0.8',
            changefreq: 'daily',
        })
    })

    const xml = `<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${staticUrls
    .map(
        (u) => `  <url>
    <loc>${escapeXml(u.loc)}</loc>
    <lastmod>${nowIso}</lastmod>
    <changefreq>${u.changefreq}</changefreq>
    <priority>${u.priority}</priority>
  </url>`
    )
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

export default SitemapStaticXml
