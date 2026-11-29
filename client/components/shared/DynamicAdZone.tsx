import React, { useEffect, useRef, useState } from 'react'
import api from 'utils/api'
import { resolveAdMedia, baseUrl, sanitizeHttpUrl } from 'utils'
import { FaTimes, FaExternalLinkAlt } from 'react-icons/fa'

const buildSandboxedAdHtml = (html?: string): string =>
  `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>html,body{margin:0;padding:0;width:100%;height:100%;background:transparent;overflow:hidden;display:flex;justify-content:center;align-items:center;}img,iframe{max-width:100%;}</style></head><body>${html || ''}</body></html>`

const getAdIframeHeightClass = (position: string): string => {
  switch (position) {
    case 'sticky_bottom':
    case 'header_banner':
      return 'h-[90px] sm:h-[100px]'
    case 'sidebar_banner':
      return 'min-h-[250px]'
    case 'player_overlay':
    case 'interstitial':
      return 'min-h-[250px] sm:min-h-[360px]'
    default:
      return 'min-h-[120px]'
  }
}

export interface AdItem {
  _id: string
  id?: string
  title: string
  position: string
  placement?: string
  media_type: 'image' | 'animated_image' | 'video' | 'lottie' | 'custom_html' | 'iframe' | 'vast_xml' | 'native_card' | 'html' | 'script' | 'vast' | string
  media_url?: string
  target_url?: string
  html_content?: string
  script_url?: string
  vast_url?: string
  skip_delay_seconds?: number
  hide_for_vip?: boolean
  is_active?: boolean
}

interface DynamicAdZoneProps {
  position:
    | 'header_banner'
    | 'sticky_bottom'
    | 'sidebar_banner'
    | 'player_overlay'
    | 'interstitial'
    | string
  className?: string
  showCloseButton?: boolean
  onClose?: () => void
}

export const DynamicAdZone: React.FC<DynamicAdZoneProps> = ({
  position,
  className = '',
  showCloseButton = false,
  onClose,
}) => {
  const [ads, setAds] = useState<AdItem[]>([])
  const [closed, setClosed] = useState(false)
  const containerRef = useRef<HTMLDivElement | null>(null)
  const trackedImpIdRef = useRef<string | null>(null)

  useEffect(() => {
    let isMounted = true
    const fetchAds = async () => {
      try {
        const res = await api.get(`/api/v1/layout/placements/?zone=${encodeURIComponent(position)}`)
        const rawList = Array.isArray(res.data?.placements)
          ? res.data.placements
          : Array.isArray(res.data)
          ? res.data
          : []
        if (isMounted) {
          const normalized: AdItem[] = rawList
            .map((item: any) => ({
              ...item,
              _id: String(item?._id || item?.id || '').trim(),
              position: String(item?.placement || item?.zone || item?.position || position).trim(),
            }))
            .filter((item: AdItem) => Boolean(item._id))
          setAds(normalized)
        }
      } catch (err) {
        if (process.env.NODE_ENV !== 'production') {
          console.warn(`[DynamicAdZone] Failed to load placements for zone "${position}":`, err)
        }
      }
    }
    fetchAds()
    return () => {
      isMounted = false
    }
  }, [position])

  const sendNeutralTelemetry = (adId: string, event: 'impression' | 'click') => {
    if (!adId) return
    const endpoint = '/api/v1/telemetry/p/'
    const body = { id: adId, ad_id: adId, event, type: event, ts: Date.now() }
    let beaconSent = false
    if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
      try {
        const fullUrl = `${baseUrl}${endpoint}`
        const blob = new Blob([JSON.stringify(body)], { type: 'application/json' })
        beaconSent = navigator.sendBeacon(fullUrl, blob)
      } catch {
        beaconSent = false
      }
    }
    if (!beaconSent) {
      api.post(endpoint, body).catch((err) => {
        if (process.env.NODE_ENV !== 'production') {
          console.warn(`Ad ${event} tracking failed:`, err)
        }
      })
    }
  }

  const activeAdId = ads[0]?._id || ''

  useEffect(() => {
    if (!activeAdId || closed || !containerRef.current) return
    if (trackedImpIdRef.current === activeAdId) return
    if (typeof window === 'undefined') return

    let timer: ReturnType<typeof setTimeout> | null = null
    const clearTimer = () => {
      if (timer) {
        clearTimeout(timer)
        timer = null
      }
    }
    const schedule = () => {
      if (trackedImpIdRef.current === activeAdId || timer) return
      timer = setTimeout(() => {
        timer = null
        if (trackedImpIdRef.current === activeAdId) return
        trackedImpIdRef.current = activeAdId
        sendNeutralTelemetry(activeAdId, 'impression')
      }, 1000)
    }

    if (typeof IntersectionObserver === 'undefined') {
      schedule()
      return () => clearTimer()
    }

    const observer = new IntersectionObserver(
      (entries) => {
        const entry = entries[0]
        if (entry && entry.isIntersecting && entry.intersectionRatio >= 0.5) {
          schedule()
        } else {
          clearTimer()
        }
      },
      { threshold: [0, 0.5] }
    )
    observer.observe(containerRef.current)
    return () => {
      clearTimer()
      observer.disconnect()
    }
  }, [activeAdId, closed])

  const handleClick = (adId: string) => {
    sendNeutralTelemetry(adId, 'click')
  }

  if (closed || ads.length === 0) return null

  const activeAd = ads[0]
  const resolved = resolveAdMedia(activeAd.media_url, activeAd.media_type, activeAd.html_content)
  const safeTargetUrl = sanitizeHttpUrl(activeAd.target_url)
  const safeScriptUrl = sanitizeHttpUrl(activeAd.script_url, false)
  const safeEmbedUrl = resolved.kind === 'embed' ? sanitizeHttpUrl(resolved.url) : ''
  const iframeHeightClass = getAdIframeHeightClass(position)

  return (
    <div
      ref={containerRef}
      id={position === 'sticky_bottom' ? 'ad-banner-sticky-bottom' : undefined}
      className={`relative overflow-hidden transition-all duration-300 ${className}`}
      data-ad-position={position}
    >
      {/* Badge QUẢNG CÁO */}
      <div className="absolute top-1 left-1 z-10 px-1.5 py-0.5 rounded text-[9px] font-black tracking-wider uppercase bg-black/70 text-amber-400 border border-amber-500/30 backdrop-blur-sm pointer-events-none">
        QC
      </div>

      {/* Nút đóng (cho sticky hoặc popup overlay) */}
      {(showCloseButton || position === 'sticky_bottom' || position === 'player_overlay') && (
        <button
          type="button"
          onClick={() => {
            setClosed(true)
            if (onClose) onClose()
          }}
          className="absolute top-1 right-1 z-20 w-5 h-5 rounded-full bg-black/80 hover:bg-rose-600 text-gray-300 hover:text-white flex items-center justify-center text-[10px] transition border border-gray-700 shadow-lg"
          title="Đóng quảng cáo"
          aria-label="Đóng"
        >
          <FaTimes />
        </button>
      )}

      {/* Render thông minh tự động thích ứng */}
      {activeAd.media_type !== 'script' && resolved.kind === 'image' && resolved.url && (
        safeTargetUrl ? (
          <a
            href={safeTargetUrl}
            target="_blank"
            rel="noopener noreferrer sponsored"
            onClick={() => handleClick(activeAd._id)}
            className="block w-full h-full group"
          >
            <img
              src={resolved.url}
              alt={activeAd.title || 'Quảng cáo tài trợ'}
              onError={(e) => {
                ;(e.target as any).src = '/images/placeholder.png'
              }}
              className="w-full h-auto object-cover rounded-lg group-hover:opacity-95 transition"
              loading="lazy"
            />
          </a>
        ) : (
          <div className="block w-full h-full group">
            <img
              src={resolved.url}
              alt={activeAd.title || 'Quảng cáo tài trợ'}
              onError={(e) => {
                ;(e.target as any).src = '/images/placeholder.png'
              }}
              className="w-full h-auto object-cover rounded-lg"
              loading="lazy"
            />
          </div>
        )
      )}

      {resolved.kind === 'html' && activeAd.media_type !== 'script' && (
        <div className="w-full flex justify-center items-center overflow-hidden">
          <iframe
            srcDoc={buildSandboxedAdHtml(activeAd.html_content)}
            title={activeAd.title || 'Quảng cáo'}
            className={`w-full border-0 overflow-hidden ${iframeHeightClass}`}
            loading="lazy"
            referrerPolicy="no-referrer"
            sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"
          />
        </div>
      )}

      {activeAd.media_type === 'script' && (
        <div className="w-full flex justify-center items-center overflow-hidden">
          {safeScriptUrl ? (
            <iframe
              src={safeScriptUrl}
              title={activeAd.title || 'Quảng cáo'}
              className={`w-full border-0 overflow-hidden ${iframeHeightClass}`}
              loading="lazy"
              referrerPolicy="no-referrer"
              sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"
            />
          ) : activeAd.html_content ? (
            <iframe
              srcDoc={buildSandboxedAdHtml(activeAd.html_content)}
              title={activeAd.title || 'Quảng cáo'}
              className={`w-full border-0 overflow-hidden ${iframeHeightClass}`}
              loading="lazy"
              referrerPolicy="no-referrer"
              sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"
            />
          ) : null}
        </div>
      )}

      {(resolved.kind === 'video' || resolved.kind === 'hls') && resolved.url && (
        <div className="relative w-full rounded-lg overflow-hidden bg-black">
          <video
            src={resolved.url}
            autoPlay
            muted
            loop
            playsInline
            className="w-full h-auto object-cover"
          />
          {safeTargetUrl && (
            <a
              href={safeTargetUrl}
              target="_blank"
              rel="noopener noreferrer sponsored"
              onClick={() => handleClick(activeAd._id)}
              className="absolute bottom-2 right-2 px-3 py-1 bg-amber-500 hover:bg-amber-400 text-gray-950 font-bold text-xs rounded-md shadow-lg flex items-center space-x-1.5 transition"
            >
              <span>Xem Ngay</span>
              <FaExternalLinkAlt className="text-[10px]" />
            </a>
          )}
        </div>
      )}

      {resolved.kind === 'embed' && safeEmbedUrl && (
        <div className="relative w-full aspect-video rounded-lg overflow-hidden bg-black">
          <iframe
            src={safeEmbedUrl}
            title={activeAd.title || 'Quảng cáo'}
            className="w-full h-full border-0"
            loading="lazy"
            referrerPolicy="no-referrer"
            sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"
            allow="autoplay; encrypted-media; fullscreen"
          />
        </div>
      )}
    </div>
  )
}

export default DynamicAdZone
