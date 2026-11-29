/**
 * Zero-Hardcode Site URL & Origin Resolver
 *
 * Resolves the public site origin dynamically without hardcoding any domain.
 * Supports:
 * - SSR: Incoming request headers (`x-forwarded-host`, `host`, `x-forwarded-proto`)
 * - Browser: `window.location.origin`
 * - Fallback: `process.env.NEXT_PUBLIC_SITE_URL` (stripped of trailing slashes)
 */

export function getSiteOrigin(req?: { headers?: Record<string, string | string[] | undefined> } | null): string {
    // 1. Browser context
    if (typeof window !== 'undefined' && window.location?.origin) {
        return window.location.origin.replace(/\/+$/, '')
    }

    // 2. SSR Context with request
    if (req?.headers) {
        const rawHost = req.headers['x-forwarded-host'] || req.headers.host
        const host = Array.isArray(rawHost) ? rawHost[0] : rawHost
        if (host) {
            const rawProto = req.headers['x-forwarded-proto']
            const proto = (Array.isArray(rawProto) ? rawProto[0] : rawProto) || 'https'
            const cleanHost = host.trim().split(',')[0].trim()
            return `${proto}://${cleanHost}`.replace(/\/+$/, '')
        }
    }

    // 3. Fallback to env or empty
    const envUrl = process.env.NEXT_PUBLIC_SITE_URL || ''
    return envUrl.trim().replace(/\/+$/, '')
}

export function buildAbsoluteUrl(path: string, req?: { headers?: Record<string, string | string[] | undefined> } | null): string {
    const origin = getSiteOrigin(req)
    const cleanPath = path.startsWith('/') ? path : `/${path}`
    return origin ? `${origin}${cleanPath}` : cleanPath
}
