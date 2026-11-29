import { useEffect, useState } from 'react'

export type ViewportTier = 'mobile' | 'tablet' | 'desktop' | 'tv'
export type InputMode = 'touch' | 'pointer' | 'dpad'

export interface ViewportMode {
  mounted: boolean
  isMobile: boolean
  isTablet: boolean
  isDesktop: boolean
  isTV: boolean
  isFinePointer: boolean
  viewportTier: ViewportTier
  inputMode: InputMode
}

const DEFAULT_STATE: ViewportMode = {
  mounted: false,
  isMobile: false,
  isTablet: false,
  isDesktop: true,
  isTV: false,
  isFinePointer: true,
  viewportTier: 'desktop',
  inputMode: 'pointer',
}

const TV_UA_REGEX = /tizen|web0s|webos|smart-?tv|smarttv|googletv|android\s*tv|appletv|hbbtv|netcast|viera|bravia|roku|firetv|aft[a-z0-9]/i

export function detectSmartTV(): boolean {
  if (typeof window === 'undefined' || typeof navigator === 'undefined') return false
  const ua = String(navigator.userAgent || '')
  if (TV_UA_REGEX.test(ua)) return true

  // Check hardware/OS vendor globals injected by Smart TV web runtimes (Tizen, webOS, Android TV)
  try {
    const win = window as unknown as Record<string, unknown>
    if (win.tizen || win.webOS || win.webOSDev || win.HbbTV || win.operaTvStore) {
      return true
    }
  } catch {
    // ignore
  }

  return false
}

type Listener = (state: ViewportMode) => void
const listeners = new Set<Listener>()
let sharedState: ViewportMode = DEFAULT_STATE
let initialized = false

function computeViewportMode(): ViewportMode {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return DEFAULT_STATE
  }
  const isTV = detectSmartTV()
  const rawMobile = window.matchMedia('(max-width: 767px)').matches
  const rawTablet = window.matchMedia('(min-width: 768px) and (max-width: 1023px)').matches
  // Never collapse a Smart TV (even DPR-scaled 960x540 CSS viewport) into mobile/tablet drawer mode
  const isMobile = !isTV && rawMobile
  const isTablet = !isTV && rawTablet
  const isDesktop = !isMobile
  const isFinePointer = !isTV && window.matchMedia('(hover: hover) and (pointer: fine)').matches
  const viewportTier: ViewportTier = isTV ? 'tv' : isMobile ? 'mobile' : isTablet ? 'tablet' : 'desktop'
  const inputMode: InputMode = isTV ? 'dpad' : isFinePointer ? 'pointer' : 'touch'
  return {
    mounted: true,
    isMobile,
    isTablet,
    isDesktop,
    isTV,
    isFinePointer,
    viewportTier,
    inputMode,
  }
}

function notifyAll() {
  const next = computeViewportMode()
  if (
    next.mounted === sharedState.mounted &&
    next.isMobile === sharedState.isMobile &&
    next.isTablet === sharedState.isTablet &&
    next.isDesktop === sharedState.isDesktop &&
    next.isTV === sharedState.isTV &&
    next.isFinePointer === sharedState.isFinePointer &&
    next.viewportTier === sharedState.viewportTier &&
    next.inputMode === sharedState.inputMode
  ) {
    return
  }
  sharedState = next
  listeners.forEach((fn) => fn(sharedState))
}

function ensureGlobalMediaListeners() {
  if (initialized || typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return
  }
  initialized = true
  sharedState = computeViewportMode()

  const queries = [
    window.matchMedia('(max-width: 767px)'),
    window.matchMedia('(min-width: 768px) and (max-width: 1023px)'),
    window.matchMedia('(min-width: 1920px)'),
    window.matchMedia('(hover: hover) and (pointer: fine)'),
  ]
  queries.forEach((mq) => {
    if (typeof mq.addEventListener === 'function') {
      mq.addEventListener('change', notifyAll)
    } else if (typeof mq.addListener === 'function') {
      mq.addListener(notifyAll)
    }
  })
}

export function useViewportMode(): ViewportMode {
  const [state, setState] = useState<ViewportMode>(DEFAULT_STATE)

  useEffect(() => {
    ensureGlobalMediaListeners()
    setState(sharedState)
    const onChange: Listener = (next) => setState(next)
    listeners.add(onChange)
    return () => {
      listeners.delete(onChange)
    }
  }, [])

  return state
}

export default useViewportMode
