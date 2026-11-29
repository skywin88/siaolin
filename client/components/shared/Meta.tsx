import React, { FunctionComponent } from 'react'
import Head from 'next/head'
import { useRouter } from 'next/router'
import { useSiteConfig } from 'utils/SiteConfigContext'
import { cdnAssetUrl, cdnImageUrl, getCdnBaseUrl } from 'lib/cdn'

export interface MetaProps {
    title?: string
    description?: string
    keywords?: string
    image?: string
    canonical?: string
    robots?: string
    type?: 'website' | 'video.movie' | 'video.tv_show' | 'video.other' | string
    schemaData?: Record<string, any> | Array<Record<string, any>>
}

const DEFAULT_OG_IMAGE_PATH = '/branding/meo-avatar.webp'

function normalizeSiteOrigin(raw?: string | null): string {
    if (!raw || typeof raw !== 'string') return ''
    const trimmed = raw.trim().replace(/\/+$/, '')
    if (!trimmed) return ''
    try {
        const parsed = new URL(trimmed)
        if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return ''
        const cleanPath = parsed.pathname.replace(/\/+$/, '')
        return cleanPath ? `${parsed.origin}${cleanPath}` : parsed.origin
    } catch {
        return ''
    }
}

function toAbsoluteUrl(raw: string | undefined, siteOrigin: string): string {
    const candidate = (raw || '').trim()
    if (!candidate) return siteOrigin
    if (/^https?:\/\//i.test(candidate)) {
        return candidate.split('#')[0]
    }
    const withoutHash = candidate.split('#')[0]
    const cleanPath = withoutHash.startsWith('/') ? withoutHash : `/${withoutHash}`
    return `${siteOrigin}${cleanPath}`
}

const Meta: FunctionComponent<MetaProps> = ({
    title,
    description,
    keywords,
    image = DEFAULT_OG_IMAGE_PATH,
    canonical,
    robots = 'index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1',
    type = 'video.movie',
    schemaData,
}) => {
    const router = useRouter()
    const { config: siteConfig } = useSiteConfig()
    const siteName = siteConfig.site_name || 'MeoPhim'
    const siteSlogan = siteConfig.site_slogan || 'Xem Phim HD Vietsub Miễn Phí Tốc Độ Cao'

    const resolvedTitle = title
        ? title.includes(siteName)
            ? title
            : `${title} | ${siteName}`
        : `${siteName} - ${siteSlogan}`

    const resolvedDescription = description
        ? description
        : `Trải nghiệm xem phim trực tuyến chất lượng cao tại ${siteName}. Phim chiếu rạp, phim bộ mới cập nhật nhanh nhất với chất lượng Full HD sắc nét.`

    const resolvedKeywords = keywords
        ? keywords
        : `${siteName.toLowerCase()}, xem phim online, phim hd, phim vietsub, phim bộ mới, phim chiếu rạp`

    // Always resolve canonical & og:url to absolute URLs using NEXT_PUBLIC_SITE_URL
    const defaultSiteOrigin =
        normalizeSiteOrigin(process.env.NEXT_PUBLIC_SITE_URL) ||
        normalizeSiteOrigin(siteConfig.site_url) ||
        (typeof window !== 'undefined' ? window.location.origin.replace(/\/+$/, '') : '')

    const rawPathOnly = (router.asPath || '/').split('?')[0].split('#')[0] || '/'
    const resolvedCanonical = canonical
        ? toAbsoluteUrl(canonical, defaultSiteOrigin)
        : toAbsoluteUrl(rawPathOnly, defaultSiteOrigin)

    const rawResolvedImage =
        cdnImageUrl(image) || cdnAssetUrl(DEFAULT_OG_IMAGE_PATH) || DEFAULT_OG_IMAGE_PATH
    const resolvedImage = /^https?:\/\//i.test(rawResolvedImage)
        ? rawResolvedImage
        : toAbsoluteUrl(rawResolvedImage, defaultSiteOrigin)

    const faviconHref =
        siteConfig.site_favicon && siteConfig.site_favicon.trim()
            ? cdnAssetUrl(siteConfig.site_favicon)
            : cdnAssetUrl('/favicon.ico')
    const cdnBase = getCdnBaseUrl()

    // JSON-LD mặc định nếu không truyền schema chuyên biệt (WebSite Schema + SearchAction)
    const defaultWebSiteSchema = {
        '@context': 'https://schema.org',
        '@type': 'WebSite',
        name: siteName,
        alternateName: ['MeoPhim', 'MeoPhim VIP', 'MeoPhim Cinema'],
        url: defaultSiteOrigin,
        description: resolvedDescription,
        potentialAction: {
            '@type': 'SearchAction',
            target: {
                '@type': 'EntryPoint',
                urlTemplate: `${defaultSiteOrigin}/loc-phim?keyword={search_term_string}`,
            },
            'query-input': 'required name=search_term_string',
        },
    }

    const finalSchemas = schemaData
        ? Array.isArray(schemaData)
            ? schemaData
            : [schemaData]
        : [defaultWebSiteSchema]

    return (
        <Head>
            {/* Primary SEO Meta */}
            <title>{resolvedTitle}</title>
            <meta name="referrer" content="strict-origin-when-cross-origin" />
            <meta name="description" content={resolvedDescription} />
            <meta name="keywords" content={resolvedKeywords} />
            <meta name="robots" content={robots} />
            <link rel="canonical" href={resolvedCanonical} />

            {/* Open Graph / Facebook */}
            <meta property="og:type" content={type} />
            <meta property="og:site_name" content={siteName} />
            <meta property="og:title" content={resolvedTitle} />
            <meta property="og:description" content={resolvedDescription} />
            <meta property="og:image" content={resolvedImage} />
            <meta property="og:url" content={resolvedCanonical} />
            <meta property="og:locale" content="vi_VN" />

            {/* Twitter Card */}
            <meta name="twitter:card" content="summary_large_image" />
            <meta name="twitter:title" content={resolvedTitle} />
            <meta name="twitter:description" content={resolvedDescription} />
            <meta name="twitter:image" content={resolvedImage} />

            {/* Preconnect & Favicon */}
            {cdnBase && <link rel="preconnect" href={cdnBase} crossOrigin="anonymous" />}
            <link rel="icon" type="image/x-icon" href={faviconHref} />
            <link rel="apple-touch-icon" sizes="180x180" href={cdnAssetUrl('/branding/apple-touch-icon.png')} />
            <link rel="manifest" href="/manifest.json" />

            {/* Schema.org Structured Data (JSON-LD Rich Snippets) */}
            {finalSchemas.map((schema, idx) => (
                <script
                    key={idx}
                    type="application/ld+json"
                    dangerouslySetInnerHTML={{ __html: JSON.stringify(schema).replace(/</g, '\\u003c') }}
                />
            ))}
        </Head>
    )
}

export default Meta
