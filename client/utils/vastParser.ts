import { sanitizeSafeAdUrl } from 'contexts/AdContext'

export interface VastResolvedCreative {
    mediaFileUrl: string
    mimeType: string
    clickThroughUrl: string
    impressionUrls: string[]
    clickTrackingUrls: string[]
    durationSec: number | null
}

function parseVastDuration(raw?: string | null): number | null {
    if (!raw || typeof raw !== 'string') return null
    const parts = raw.trim().split(':').map((p) => Number(p))
    if (parts.length !== 3 || parts.some((n) => !Number.isFinite(n))) return null
    return Math.max(0, Math.round(parts[0] * 3600 + parts[1] * 60 + parts[2]))
}

function collectNodeTextUrls(doc: Document, tagName: string): string[] {
    const nodes = Array.from(doc.getElementsByTagName(tagName))
    const urls: string[] = []
    for (const node of nodes) {
        const raw = (node.textContent || '').trim()
        const safe = sanitizeSafeAdUrl(raw, { allowLocalMedia: true, allowRelativePath: true })
        if (safe) urls.push(safe)
    }
    return urls
}

function scoreMediaFile(mime: string, url: string): number {
    const m = mime.toLowerCase()
    const u = url.toLowerCase()
    if (m.includes('flash') || m.includes('flv') || u.endsWith('.swf')) return -1
    if (m.includes('mp4') || /\.mp4(?:$|\?)/i.test(u)) return 100
    if (m.includes('webm') || /\.webm(?:$|\?)/i.test(u)) return 90
    if (m.includes('mpegurl') || /\.m3u8(?:$|\?)/i.test(u)) return 80
    if (m.startsWith('video/')) return 60
    return 10
}

export async function resolveVastCreative(
    vastUrl: string,
    signal?: AbortSignal,
    depth = 0
): Promise<VastResolvedCreative | null> {
    if (depth > 3) return null
    const safeVastUrl = sanitizeSafeAdUrl(vastUrl, {
        allowLocalMedia: true,
        allowRelativePath: true,
    })
    if (!safeVastUrl || typeof window === 'undefined' || typeof DOMParser === 'undefined') {
        return null
    }

    const res = await fetch(safeVastUrl, {
        method: 'GET',
        signal,
        credentials: 'omit',
    })
    if (!res.ok) return null
    const xmlText = await res.text()
    if (!xmlText || !xmlText.trim()) return null

    const parser = new DOMParser()
    const doc = parser.parseFromString(xmlText, 'text/xml')
    if (doc.getElementsByTagName('parsererror').length > 0) {
        return null
    }

    const impressionUrls = collectNodeTextUrls(doc, 'Impression')
    const clickTrackingUrls = collectNodeTextUrls(doc, 'ClickTracking')

    // Handle VAST Wrapper redirect (<VASTAdTagURI>)
    const wrapperTagNodes = doc.getElementsByTagName('VASTAdTagURI')
    if (wrapperTagNodes.length > 0) {
        const nextUrl = (wrapperTagNodes[0].textContent || '').trim()
        if (nextUrl) {
            const nested = await resolveVastCreative(nextUrl, signal, depth + 1)
            if (nested) {
                return {
                    ...nested,
                    impressionUrls: Array.from(
                        new Set([...impressionUrls, ...nested.impressionUrls])
                    ),
                    clickTrackingUrls: Array.from(
                        new Set([...clickTrackingUrls, ...nested.clickTrackingUrls])
                    ),
                }
            }
        }
    }

    const mediaNodes = Array.from(doc.getElementsByTagName('MediaFile'))
    const candidates = mediaNodes
        .map((node) => {
            const rawUrl = (node.textContent || '').trim()
            const safeUrl = sanitizeSafeAdUrl(rawUrl, {
                allowLocalMedia: true,
                allowRelativePath: true,
            })
            const mime = (node.getAttribute('type') || '').trim()
            return {
                url: safeUrl,
                mime,
                score: safeUrl ? scoreMediaFile(mime, safeUrl) : -1,
            }
        })
        .filter((c) => c.score >= 0 && Boolean(c.url))
        .sort((a, b) => b.score - a.score)

    if (candidates.length === 0) return null

    const clickThroughNodes = doc.getElementsByTagName('ClickThrough')
    const clickThroughRaw =
        clickThroughNodes.length > 0 ? (clickThroughNodes[0].textContent || '').trim() : ''
    const clickThroughUrl = sanitizeSafeAdUrl(clickThroughRaw, {
        allowLocalMedia: true,
        allowRelativePath: true,
    })

    const durationNodes = doc.getElementsByTagName('Duration')
    const durationSec =
        durationNodes.length > 0 ? parseVastDuration(durationNodes[0].textContent) : null

    return {
        mediaFileUrl: candidates[0].url,
        mimeType: candidates[0].mime,
        clickThroughUrl,
        impressionUrls: Array.from(new Set(impressionUrls)),
        clickTrackingUrls: Array.from(new Set(clickTrackingUrls)),
        durationSec,
    }
}

export function fireVastTrackingUrls(urls: string[]): void {
    if (typeof window === 'undefined' || !Array.isArray(urls) || urls.length === 0) return
    for (const raw of urls) {
        const safe = sanitizeSafeAdUrl(raw, { allowLocalMedia: true, allowRelativePath: true })
        if (!safe) continue
        try {
            const img = new Image()
            img.referrerPolicy = 'no-referrer'
            img.src = safe
        } catch {
            fetch(safe, { mode: 'no-cors', keepalive: true }).catch(() => {})
        }
    }
}
