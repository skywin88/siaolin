import { useEffect, useMemo, useRef, useState } from 'react'
import { Movie as IMovie } from 'interfaces'
import { parseHeroVideoSource } from 'utils/heroVideo'
import { imageUrl, FALLBACK_POSTER } from 'utils'
import { cdnStreamUrl } from 'lib/cdn'

export interface AdaptiveVideoDecision {
    videoUrl: string
    videoType: 'direct' | 'youtube' | 'bunny' | 'embed' | 'none'
    youtubeId?: string
    isVideoAllowed: boolean
    isMobileQuality: boolean
    reason: 'ok' | 'save-data' | 'slow-connection' | 'no-video' | 'disabled'
}

interface NetworkInformation extends EventTarget {
    saveData?: boolean
    effectiveType?: 'slow-2g' | '2g' | '3g' | '4g'
    addEventListener(type: 'change', listener: EventListener): void
    removeEventListener(type: 'change', listener: EventListener): void
}

function classifyCandidateSource(raw?: string | null): {
    url: string
    videoType: 'direct' | 'youtube' | 'bunny' | 'embed' | 'none'
    youtubeId?: string
} {
    if (!raw || typeof raw !== 'string') {
        return { url: '', videoType: 'none' }
    }
    const trimmed = raw.trim()
    if (!trimmed) {
        return { url: '', videoType: 'none' }
    }

    const parsed = parseHeroVideoSource(trimmed)
    if (!parsed) {
        return { url: '', videoType: 'none' }
    }

    // Support direct MP4/WebM/HLS via CDN, YouTube, and Bunny Stream on Hero stage
    if (parsed.kind === 'hls' || parsed.kind === 'video') {
        return {
            url: cdnStreamUrl(parsed.url),
            videoType: 'direct',
        }
    }
    if (parsed.kind === 'youtube') {
        return {
            url: parsed.url,
            videoType: 'youtube',
            youtubeId: parsed.videoId,
        }
    }
    if (parsed.kind === 'bunny') {
        return {
            url: parsed.embedUrl,
            videoType: 'bunny',
        }
    }

    return { url: '', videoType: 'none' }
}

/**
 * Evaluates device constraints and network metrics to intelligently pick between
 * high-efficiency mobile video or desktop video, supporting both direct MP4/HLS and YouTube sources.
 */
export function useAdaptiveVideoSource(
    slide: IMovie | any | null,
    nextSlide?: IMovie | any | null
): AdaptiveVideoDecision {
    // Synchronously compute hardware capability on client (with desktop-friendly SSR defaults so isLowCapability defaults to false)
    const [networkState, setNetworkState] = useState<{
        saveData: boolean
        effectiveType: string
    }>({ saveData: false, effectiveType: '4g' })

    const [deviceCapability, setDeviceCapability] = useState<{
        hardwareConcurrency: number
        deviceMemory: number
    }>(() => {
        if (typeof navigator !== 'undefined') {
            return {
                hardwareConcurrency: Number(navigator.hardwareConcurrency) || 8,
                deviceMemory: Number((navigator as any).deviceMemory) || 8,
            }
        }
        return { hardwareConcurrency: 8, deviceMemory: 8 }
    })

    const lockedDecisionRef = useRef<{
        slideKey: string
        decision: AdaptiveVideoDecision
    } | null>(null)

    // Hydrate client network & hardware capability after mount
    useEffect(() => {
        if (typeof window === 'undefined' || typeof navigator === 'undefined') return

        const hc = Number(navigator.hardwareConcurrency) || 8
        const dm = Number((navigator as any).deviceMemory) || 8
        setDeviceCapability((prev) =>
            prev.hardwareConcurrency === hc && prev.deviceMemory === dm
                ? prev
                : { hardwareConcurrency: hc, deviceMemory: dm }
        )

        const conn = (navigator as any).connection as NetworkInformation | undefined
        if (!conn) return

        const handleConnChange = () => {
            const nextSaveData = Boolean(conn.saveData)
            const nextType = conn.effectiveType || '4g'
            setNetworkState((prev) =>
                prev.saveData === nextSaveData && prev.effectiveType === nextType
                    ? prev
                    : { saveData: nextSaveData, effectiveType: nextType }
            )
        }

        handleConnChange()
        if (typeof conn.addEventListener !== 'function') return
        conn.addEventListener('change', handleConnChange)
        return () => {
            conn.removeEventListener('change', handleConnChange)
        }
    }, [])

    // Preload next slide's backdrop image silently
    useEffect(() => {
        if (!nextSlide || typeof window === 'undefined') return

        const targetSrc =
            nextSlide.hero_backdrop_url ||
            nextSlide.custom_backdrop ||
            nextSlide.card_backdrop_url ||
            nextSlide.poster_url ||
            nextSlide.thumb_url ||
            nextSlide.image

        if (targetSrc && typeof targetSrc === 'string') {
            const proxied = imageUrl(targetSrc)
            if (proxied && proxied !== FALLBACK_POSTER) {
                const preloader = new Image()
                preloader.referrerPolicy = 'no-referrer'
                preloader.src = proxied
            }
        }
    }, [nextSlide])

    return useMemo((): AdaptiveVideoDecision => {
        if (!slide) {
            lockedDecisionRef.current = null
            return {
                videoUrl: '',
                videoType: 'none',
                isVideoAllowed: false,
                isMobileQuality: false,
                reason: 'no-video',
            }
        }

        // 1. Check data saver & extreme low-bandwidth connections (slow-2g, 2g)
        if (networkState.saveData) {
            return {
                videoUrl: '',
                videoType: 'none',
                isVideoAllowed: false,
                isMobileQuality: false,
                reason: 'save-data',
            }
        }

        if (networkState.effectiveType === 'slow-2g' || networkState.effectiveType === '2g') {
            return {
                videoUrl: '',
                videoType: 'none',
                isVideoAllowed: false,
                isMobileQuality: false,
                reason: 'slow-connection',
            }
        }

        // Extract available video candidates in priority order
        const mobileCandidate = String(slide.hero_video_mobile_url || '').trim()
        const desktopCandidate = String(slide.hero_video_desktop_url || '').trim()
        const videoCandidate = String(slide.video_url || '').trim()
        const previewCandidate = String(slide.preview_video_url || '').trim()
        const sourceCandidate = String(slide.hero_video_source_url || '').trim()
        const trailerCandidate = String(slide.trailer_url || '').trim()

        const slideKey = [
            slide._id || slide.slideId || '',
            mobileCandidate,
            desktopCandidate,
            videoCandidate,
            previewCandidate,
            sourceCandidate,
            trailerCandidate,
        ].join('|')

        // Keep the active slide's video URL stable once selected
        if (
            lockedDecisionRef.current &&
            lockedDecisionRef.current.slideKey === slideKey &&
            lockedDecisionRef.current.decision.reason === 'ok'
        ) {
            return lockedDecisionRef.current.decision
        }

        // Always prioritize the highest quality source (desktop 1080p / high-res / HLS adaptive stream)
        // HLS streams (.m3u8) automatically adapt resolution based on network & buffer metrics
        const candidatesWithMeta = [
            { raw: desktopCandidate, isMobile: false },
            { raw: videoCandidate, isMobile: false },
            { raw: sourceCandidate, isMobile: false },
            { raw: previewCandidate, isMobile: false },
            { raw: mobileCandidate, isMobile: false },
            { raw: trailerCandidate, isMobile: false },
        ]

        for (const item of candidatesWithMeta) {
            if (!item.raw) continue
            const classified = classifyCandidateSource(item.raw)
            if (classified.videoType !== 'none') {
                const decision: AdaptiveVideoDecision = {
                    videoUrl: classified.url,
                    videoType: classified.videoType,
                    youtubeId: classified.youtubeId,
                    isVideoAllowed: true,
                    isMobileQuality: item.isMobile,
                    reason: 'ok',
                }
                lockedDecisionRef.current = { slideKey, decision }
                return decision
            }
        }

        return {
            videoUrl: '',
            videoType: 'none',
            isVideoAllowed: false,
            isMobileQuality: false,
            reason: 'no-video',
        }
    }, [slide, networkState, deviceCapability])
}
