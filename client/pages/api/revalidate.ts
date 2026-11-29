import crypto from 'crypto'
import type { NextApiRequest, NextApiResponse } from 'next'

const MAX_REVALIDATE_PATHS = 50
const MAX_REVALIDATE_SLUGS = 50
const MAX_REVALIDATE_TAGS = 20
const MAX_PATH_LENGTH = 256
const MIN_PROD_SECRET_LENGTH = 16
const VALID_TAG_REGEX = /^[a-zA-Z0-9:_-]{1,64}$/
const VALID_SLUG_REGEX = /^[a-zA-Z0-9._-]{1,180}$/
const PLACEHOLDER_SECRET_PATTERNS = [
    /change[-_]?me/i,
    /placeholder/i,
    /your[-_]?secret/i,
    /your[-_]?revalidate/i,
    /replace[-_]?with/i,
    /default[-_]?secret/i,
    /insecure/i,
    /example/i,
]
const PROTOCOL_INJECTION_REGEX = /(?:^|\/)[a-z][a-z0-9+.-]*:/i

// Routes rendered via getServerSideProps (SSR) read fresh data directly from Redis/DB;
// calling Next.js res.revalidate() on them throws in Next 12, so we acknowledge them cleanly.
const isSsrDynamicRoute = (p: string): boolean => {
    const clean = p.split('?')[0]
    if (clean === '/phimhay' || clean === '/loc-phim') return true
    if (clean.startsWith('/movie/') || clean.startsWith('/search/') || clean.startsWith('/page/')) {
        return true
    }
    return false
}

function resolveConfiguredSecret(): string | null {
    const primary = (process.env.REVALIDATE_SECRET || '').trim()
    const fallback = (process.env.INTERNAL_SYNC_SECRET || '').trim()
    const candidate = primary || fallback
    if (!candidate) return null
    if (PLACEHOLDER_SECRET_PATTERNS.some((pattern) => pattern.test(candidate))) {
        return null
    }
    if (process.env.NODE_ENV === 'production' && candidate.length < MIN_PROD_SECRET_LENGTH) {
        return null
    }
    return candidate
}

function safeEqual(a: string, b: string): boolean {
    const hashA = crypto.createHash('sha256').update(a, 'utf8').digest()
    const hashB = crypto.createHash('sha256').update(b, 'utf8').digest()
    return crypto.timingSafeEqual(hashA, hashB)
}

function isValidPath(p: unknown): p is string {
    if (typeof p !== 'string') return false
    if (p.length === 0 || p.length > MAX_PATH_LENGTH) return false
    if (!p.startsWith('/')) return false
    if (/[\u0000-\u001F\u007F\s]/.test(p)) return false
    if (p.includes('?') || p.includes('#')) return false
    if (/%25/i.test(p)) return false
    if (p.includes('//') || p.includes('\\') || p.includes('..')) return false
    if (p.includes('://') || PROTOCOL_INJECTION_REGEX.test(p)) return false

    let decoded: string
    try {
        decoded = decodeURIComponent(p)
    } catch {
        return false
    }
    if (!decoded.startsWith('/')) return false
    if (/[\u0000-\u001F\u007F\s]/.test(decoded)) return false
    if (decoded.includes('?') || decoded.includes('#')) return false
    if (decoded.includes('//') || decoded.includes('\\') || decoded.includes('..')) return false
    if (decoded.includes('://') || PROTOCOL_INJECTION_REGEX.test(decoded)) return false
    return true
}

function isValidSlug(s: unknown): s is string {
    return typeof s === 'string' && VALID_SLUG_REGEX.test(s.trim()) && !s.includes('..')
}

function isValidTag(t: unknown): t is string {
    return typeof t === 'string' && VALID_TAG_REGEX.test(t)
}

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
    if (req.method !== 'POST') {
        return res.status(405).json({ message: 'Method Not Allowed' })
    }

    const expectedSecret = resolveConfiguredSecret()
    if (!expectedSecret) {
        return res.status(503).json({ message: 'Revalidation service is not configured' })
    }

    const headerTokenRaw = req.headers['x-internal-sync-token']
    const headerToken = Array.isArray(headerTokenRaw) ? headerTokenRaw[0] : headerTokenRaw
    const body = req.body && typeof req.body === 'object' ? req.body : {}
    const { secret, paths, path, slugs, tags, type } = body

    const providedToken =
        typeof headerToken === 'string' && headerToken.trim()
            ? headerToken.trim()
            : typeof secret === 'string' && secret.trim()
            ? secret.trim()
            : ''

    if (!providedToken || !safeEqual(providedToken, expectedSecret)) {
        return res.status(401).json({ message: 'Invalid revalidation token' })
    }

    const rawPaths: string[] = []
    if (paths !== undefined) {
        if (!Array.isArray(paths) || paths.length > MAX_REVALIDATE_PATHS) {
            return res
                .status(400)
                .json({ message: `paths must be an array of at most ${MAX_REVALIDATE_PATHS} items` })
        }
        if (paths.some((p) => !isValidPath(p))) {
            return res.status(400).json({ message: 'Every path must be a relative path starting with /' })
        }
        rawPaths.push(...(paths as string[]))
    } else if (path !== undefined) {
        if (!isValidPath(path)) {
            return res.status(400).json({ message: 'path must be a relative path starting with /' })
        }
        rawPaths.push(path)
    }

    if (slugs !== undefined) {
        if (!Array.isArray(slugs) || slugs.length > MAX_REVALIDATE_SLUGS) {
            return res
                .status(400)
                .json({ message: `slugs must be an array of at most ${MAX_REVALIDATE_SLUGS} items` })
        }
        for (const rawSlug of slugs) {
            if (!isValidSlug(rawSlug)) {
                return res.status(400).json({ message: 'Every slug must contain only safe URL characters' })
            }
            rawPaths.push(`/movie/${encodeURIComponent(rawSlug.trim())}`)
        }
    }

    let acknowledgedTags: string[] = []
    if (tags !== undefined) {
        if (!Array.isArray(tags) || tags.length > MAX_REVALIDATE_TAGS || tags.some((t) => !isValidTag(t))) {
            return res.status(400).json({
                message: `tags must be an array of at most ${MAX_REVALIDATE_TAGS} valid tag strings`,
            })
        }
        acknowledgedTags = Array.from(new Set(tags))
    }

    const uniquePaths = Array.from(
        new Set(rawPaths.length > 0 ? ['/', ...rawPaths] : ['/', '/phimhay'])
    )

    const successPaths: string[] = []
    const acknowledgedSsrPaths: string[] = []
    const failedPaths: string[] = []

    for (const p of uniquePaths) {
        if (isSsrDynamicRoute(p)) {
            // SSR routes read live data from Redis/DB after backend invalidation; acknowledge without 500.
            acknowledgedSsrPaths.push(p)
            continue
        }
        try {
            if (typeof res.revalidate === 'function') {
                await res.revalidate(p)
                successPaths.push(p)
            } else {
                acknowledgedSsrPaths.push(p)
            }
        } catch (err) {
            failedPaths.push(p)
            if (process.env.NODE_ENV !== 'production') {
                console.warn(`[revalidate] Skipped or failed static path "${p}":`, err)
            }
        }
    }

    return res.status(200).json({
        revalidated: true,
        type: typeof type === 'string' ? type : 'sync',
        success: successPaths,
        acknowledged_ssr: acknowledgedSsrPaths,
        failed: failedPaths,
        tags: acknowledgedTags,
        timestamp: Date.now(),
    })
}
