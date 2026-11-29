import { useEffect } from 'react'

const FOCUSABLE_SELECTOR = [
    'a[href]',
    'button:not([disabled])',
    'input:not([disabled])',
    'select:not([disabled])',
    'textarea:not([disabled])',
    '[tabindex]:not([tabindex="-1"])',
    '[role="slider"]',
].join(',')

function isElementVisible(el: HTMLElement): boolean {
    if (!el || el.offsetParent === null) {
        const style = typeof window !== 'undefined' ? window.getComputedStyle(el) : null
        if (!style || style.position !== 'fixed' || style.display === 'none' || style.visibility === 'hidden') {
            return false
        }
    }
    const rect = el.getBoundingClientRect()
    return rect.width > 0 && rect.height > 0
}

/**
 * Lightweight Smart TV D-pad spatial navigation hook.
 * Handles ArrowUp / ArrowDown / ArrowLeft / ArrowRight focus movement,
 * smooth centering inside horizontal rails, and TV Back keys (Tizen 10009, WebOS 461, Escape).
 */
export function useSpatialNavigation(enabled: boolean): void {
    useEffect(() => {
        if (!enabled || typeof window === 'undefined' || typeof document === 'undefined') {
            return
        }

        const handleKeyDown = (e: KeyboardEvent) => {
            const key = e.key
            const keyCode = e.keyCode || (e as any).which || 0

            // Samsung Tizen Back (10009) / LG WebOS Back (461)
            if (keyCode === 10009 || keyCode === 461) {
                e.preventDefault()
                window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
                return
            }

            if (key !== 'ArrowUp' && key !== 'ArrowDown' && key !== 'ArrowLeft' && key !== 'ArrowRight') {
                return
            }

            const active = document.activeElement as HTMLElement | null
            if (active) {
                const tag = active.tagName.toUpperCase()
                if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || active.getAttribute('role') === 'slider') {
                    return
                }
            }

            const candidates = Array.from(document.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
                (el) => el !== active && isElementVisible(el)
            )
            if (candidates.length === 0) return

            if (!active || active === document.body || active === document.documentElement) {
                e.preventDefault()
                candidates[0].focus()
                candidates[0].scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'center' })
                return
            }

            const origin = active.getBoundingClientRect()
            const ox = origin.left + origin.width / 2
            const oy = origin.top + origin.height / 2

            let bestEl: HTMLElement | null = null
            let bestScore = Infinity

            for (const cand of candidates) {
                const rect = cand.getBoundingClientRect()
                const cx = rect.left + rect.width / 2
                const cy = rect.top + rect.height / 2
                const dx = cx - ox
                const dy = cy - oy

                let primary = 0
                let secondary = 0
                if (key === 'ArrowRight') {
                    if (dx <= 4) continue
                    primary = dx
                    secondary = Math.abs(dy)
                } else if (key === 'ArrowLeft') {
                    if (dx >= -4) continue
                    primary = -dx
                    secondary = Math.abs(dy)
                } else if (key === 'ArrowDown') {
                    if (dy <= 4) continue
                    primary = dy
                    secondary = Math.abs(dx)
                } else if (key === 'ArrowUp') {
                    if (dy >= -4) continue
                    primary = -dy
                    secondary = Math.abs(dx)
                }

                const score = primary + secondary * 2.5
                if (score < bestScore) {
                    bestScore = score
                    bestEl = cand
                }
            }

            if (bestEl) {
                e.preventDefault()
                bestEl.focus({ preventScroll: true })
                bestEl.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'center' })
            }
        }

        window.addEventListener('keydown', handleKeyDown)
        return () => window.removeEventListener('keydown', handleKeyDown)
    }, [enabled])
}

export default useSpatialNavigation
