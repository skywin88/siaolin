/**
 * Scroll Lock Counter (Reference Counting)
 * Prevents multiple overlay components (e.g. Mobile Drawer + Search Modal)
 * from conflicting or leaving `document.body.style.overflow = 'hidden'` stuck.
 */

let lockCount = 0

export function lockBodyScroll(): void {
    if (typeof document === 'undefined') return
    lockCount++
    if (lockCount === 1) {
        document.body.style.overflow = 'hidden'
    }
}

export function unlockBodyScroll(): void {
    if (typeof document === 'undefined') return
    lockCount = Math.max(0, lockCount - 1)
    if (lockCount === 0) {
        document.body.style.overflow = ''
    }
}

export function resetBodyScroll(): void {
    if (typeof document === 'undefined') return
    lockCount = 0
    document.body.style.overflow = ''
}
