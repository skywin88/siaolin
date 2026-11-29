const path = require('path')
const SecurityWebpackPlugin = require('./scripts/SecurityWebpackPlugin')

const rawCdnUrl = (process.env.NEXT_PUBLIC_CDN_URL || '').trim().replace(/\/+$/, '')
let cdnOrigin = ''
let cdnAssetPrefix = ''
if (rawCdnUrl && !/cdn\.yourdomain\.com/i.test(rawCdnUrl)) {
    try {
        const parsed = new URL(rawCdnUrl)
        if (
            (parsed.protocol === 'https:' || parsed.protocol === 'http:') &&
            !/cdn\.yourdomain\.com/i.test(parsed.hostname)
        ) {
            cdnOrigin = parsed.origin
            const cleanPath = parsed.pathname.replace(/\/+$/, '')
            cdnAssetPrefix = cleanPath ? `${parsed.origin}${cleanPath}` : parsed.origin
        }
    } catch {
        cdnOrigin = ''
        cdnAssetPrefix = ''
    }
}
const cdnDirective = cdnOrigin ? ` ${cdnOrigin}` : ''
const devLocalDirective =
    process.env.NODE_ENV !== 'production' ? ' http://127.0.0.1:8000 http://localhost:8000' : ''

const imageRemotePatterns = []
const configuredImageHosts = new Set()
const addRemotePatternFromUrl = (raw) => {
    const value = (raw || '').trim()
    if (!value || /cdn\.yourdomain\.com/i.test(value)) return
    try {
        const parsed = new URL(value)
        const protocol = parsed.protocol.replace(':', '')
        if (protocol !== 'https' && protocol !== 'http') return
        const key = `${protocol}://${parsed.hostname}:${parsed.port || ''}`
        if (configuredImageHosts.has(key)) return
        configuredImageHosts.add(key)
        const pattern = {
            protocol,
            hostname: parsed.hostname,
        }
        if (parsed.port) {
            pattern.port = parsed.port
        }
        imageRemotePatterns.push(pattern)
    } catch {
        // Ignore malformed optional env URL
    }
}

;[
    process.env.NEXT_PUBLIC_CDN_URL,
    process.env.CDN_PUBLIC_DOMAIN,
    process.env.NEXT_PUBLIC_SITE_URL,
    process.env.R2_PUBLIC_BASE_URL,
].forEach(addRemotePatternFromUrl)

module.exports = {
    output: 'standalone',
    experimental: {
        skipTrailingSlashRedirect: true,
        modularizeImports: {
            'lucide-react': {
                transform: 'lucide-react/dist/esm/icons/{{kebabCase member}}',
            },
        },
    },
    poweredByHeader: false,
    productionBrowserSourceMaps: false,
    swcMinify: true,
    compiler: {
        removeConsole: process.env.NODE_ENV === 'production' ? { exclude: ['error'] } : false,
    },
    assetPrefix: cdnAssetPrefix || undefined,
    images: {
        unoptimized: true,
        remotePatterns: imageRemotePatterns,
    },
    async rewrites() {
        const backendOrigin = (
            process.env.INTERNAL_API_URL ||
            process.env.API_INTERNAL_URL ||
            process.env.BACKEND_URL ||
            'http://127.0.0.1:8000'
        ).replace(/\/+$/, '')
        return {
            afterFiles: [
                {
                    source: '/sitemap-movies-:page.xml',
                    destination: '/sitemap-movies/:page',
                },
                {
                    source: '/px/:path*',
                    destination: `${backendOrigin}/px/:path*`,
                },
                {
                    source: '/p-frame/:path*/',
                    destination: `${backendOrigin}/p-frame/:path*/`,
                },
                {
                    source: '/p-frame/:path*',
                    destination: `${backendOrigin}/p-frame/:path*/`,
                },
                {
                    source: '/api/v1/stream/:path*',
                    destination: `${backendOrigin}/api/v1/stream/:path*`,
                },
                {
                    source: '/api/streams/:path*',
                    destination: `${backendOrigin}/api/streams/:path*`,
                },
                {
                    source: '/api/clean-m3u8',
                    destination: `${backendOrigin}/api/clean-m3u8/`,
                },
                {
                    source: '/api/clean-m3u8/',
                    destination: `${backendOrigin}/api/clean-m3u8/`,
                },
                {
                    source: '/api/:path*/',
                    destination: `${backendOrigin}/api/:path*/`,
                },
                {
                    source: '/api/:path*',
                    destination: `${backendOrigin}/api/:path*/`,
                },
                {
                    source: '/media/:path*',
                    destination: `${backendOrigin}/media/:path*`,
                },
            ],
            fallback: [
                {
                    source: '/images/:path*',
                    destination: `${backendOrigin}/images/:path*`,
                },
            ],
        }
    },
    async headers() {
        return [
            {
                source: '/',
                headers: [
                    { key: 'Cache-Control', value: 'private, no-cache, no-store, max-age=0, must-revalidate' },
                ],
            },
            {
                source: '/phimhay',
                headers: [
                    { key: 'Cache-Control', value: 'private, no-cache, no-store, max-age=0, must-revalidate' },
                ],
            },
            {
                source: '/(.*)',
                headers: [
                    { key: 'X-Frame-Options', value: 'SAMEORIGIN' },
                    { key: 'X-Content-Type-Options', value: 'nosniff' },
                    { key: 'X-XSS-Protection', value: '1; mode=block' },
                    { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
                    { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=()' },
                    {
                        key: 'Content-Security-Policy',
                        value: [
                            `default-src 'self'${cdnDirective}`,
                            `script-src 'self' 'unsafe-inline' 'unsafe-eval'${cdnDirective} https://challenges.cloudflare.com`,
                            `style-src 'self' 'unsafe-inline'${cdnDirective}`,
                            `img-src 'self'${cdnDirective} data: blob: https:${devLocalDirective}`,
                            `font-src 'self'${cdnDirective} data: https:${devLocalDirective}`,
                            `media-src 'self'${cdnDirective} blob: https:${devLocalDirective}`,
                            `connect-src 'self'${cdnDirective} https: wss:${devLocalDirective}`,
                            `frame-src 'self' https:${devLocalDirective}`,
                            "worker-src 'self' blob:",
                            "object-src 'none'",
                            "base-uri 'self'",
                            "frame-ancestors 'self'",
                        ].join('; '),
                    },
                ],
            },
        ]
    },
    webpack: (config, { dev, isServer, webpack }) => {
        config.resolve.alias = {
            ...config.resolve.alias,
            'react': path.resolve(__dirname, 'node_modules/react'),
            'react-dom': path.resolve(__dirname, 'node_modules/react-dom'),
        }

        if (!dev && !isServer) {
            config.devtool = false
            config.optimization = config.optimization || {}
            config.optimization.moduleIds = 'deterministic'
            config.optimization.chunkIds = 'deterministic'
            config.optimization.splitChunks = config.optimization.splitChunks || {}
            const existingCacheGroups = config.optimization.splitChunks.cacheGroups || {}
            config.optimization.splitChunks.cacheGroups = {
                ...existingCacheGroups,
                security: {
                    test: /[\\/](AntiDevTools|disable-devtool|pframe)[\\/]/i,
                    name: 'security',
                    chunks: 'all',
                    enforce: true,
                    priority: 50,
                },
            }
            // Preserve Next.js default chunk naming so build-manifest and page modules are found correctly
            // config.output.chunkFilename = 'static/chunks/[contenthash].js'
            config.plugins = config.plugins || []
            config.plugins.push(new SecurityWebpackPlugin({ webpack }))
        }

        return config
    }
}
