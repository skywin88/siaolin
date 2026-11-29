import type Hls from 'hls.js'
import { cleanM3u8ManifestClientSide } from './hlsCleaner'

export interface CreateDirectCleanLoaderOptions {
    HlsCtor: typeof Hls
    directM3u8Url?: string
    playbackTarget?: string
}

/**
 * Custom Hls.js playlist loader that intercepts M3U8 manifest loading:
 * - If the playlist URL already passed through the backend clean proxy (/px/hls/m/),
 *   heavy regex parsing on the Main Thread is skipped entirely to prevent micro-stutters.
 * - Otherwise, performs client-side fail-safe ad cleaning via cleanM3u8ManifestClientSide.
 */
export function createDirectCleanM3u8Loader(
    HlsCtor: typeof Hls,
    directM3u8Url?: string,
    playbackTarget?: string
) {
    const BaseLoader = HlsCtor.DefaultConfig.loader as any

    return class DirectCleanM3u8Loader extends BaseLoader {
        load(context: any, config: any, callbacks: any) {
            const origSuccess = callbacks.onSuccess
            callbacks.onSuccess = (
                response: any,
                stats: any,
                ctx: any,
                networkDetails: any
            ) => {
                if (
                    (ctx?.type === 'manifest' ||
                        ctx?.type === 'level' ||
                        context?.type === 'manifest' ||
                        context?.type === 'level' ||
                        typeof response?.data === 'string') &&
                    typeof response?.data === 'string' &&
                    response.data.includes('#EXTM3U')
                ) {
                    try {
                        const sourceBaseUrl =
                            response.url ||
                            ctx?.url ||
                            context?.url ||
                            directM3u8Url ||
                            playbackTarget ||
                            ''

                        // Skip running hlsCleaner.ts regex parsing on Main Thread if the playlist URL
                        // already passed through the backend clean proxy (/px/hls/m/)
                        if (
                            typeof sourceBaseUrl === 'string' &&
                            sourceBaseUrl.includes('/px/hls/m/')
                        ) {
                            // Proxy already stripped advertisements server-side; pass through unparsed
                        } else {
                            response.data = cleanM3u8ManifestClientSide(
                                response.data,
                                sourceBaseUrl
                            )
                        }
                    } catch {
                        // Fail-safe: keep original response.data if cleaning throws
                    }
                }
                origSuccess(response, stats, ctx, networkDetails)
            }
            super.load(context, config, callbacks)
        }
    }
}

export default createDirectCleanM3u8Loader
