import React, {
    FunctionComponent,
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
} from 'react'
import { createPortal } from 'react-dom'
import { CheckIcon, ChevronDownIcon } from 'components/core/Icons'

export interface SelectOption {
    value: string
    label: string
}

export interface PortalSelectProps {
    label?: string
    value: string
    options: SelectOption[]
    onChange: (value: string) => void
    highlightValue?: boolean
    placeholder?: string
    className?: string
    buttonClassName?: string
    menuClassName?: string
    id?: string
    disabled?: boolean
    ariaLabel?: string
}

const normalizeTaxonomySlug = (str?: string): string =>
    (str || '')
        .toLowerCase()
        .replace(/đ/g, 'd')
        .replace(/[\s\/\-]+/g, '-')
        .normalize('NFD')
        .replace(/[\u0300-\u036f]/g, '')
        .trim()

export const PortalSelect: FunctionComponent<PortalSelectProps> = ({
    label,
    value,
    options,
    onChange,
    highlightValue = false,
    placeholder,
    className = '',
    buttonClassName = '',
    menuClassName = '',
    id,
    disabled = false,
    ariaLabel,
}) => {
    const [mounted, setMounted] = useState(false)
    const [open, setOpen] = useState(false)
    const [coords, setCoords] = useState<{
        top: number
        left: number
        width: number
        isFlipped: boolean
        maxHeight?: number
    }>({
        top: 0,
        left: 0,
        width: 0,
        isFlipped: false,
    })

    const triggerRef = useRef<HTMLButtonElement>(null)
    const menuRef = useRef<HTMLDivElement>(null)
    const instanceId = useRef<string>(
        id || `portal-select-${Math.random().toString(36).slice(2, 9)}`
    ).current

    useEffect(() => {
        setMounted(true)
    }, [])

    const selectedOption = useMemo(() => {
        return (
            options.find(
                (opt) =>
                    opt.value === value ||
                    (value &&
                        opt.value &&
                        normalizeTaxonomySlug(opt.value) === normalizeTaxonomySlug(value)) ||
                    (value &&
                        opt.label &&
                        normalizeTaxonomySlug(opt.label) === normalizeTaxonomySlug(value))
            ) || options[0]
        )
    }, [options, value])

    // Calculate position with auto-flip and viewport safety
    const updateCoords = useCallback(() => {
        if (!triggerRef.current) return
        const rect = triggerRef.current.getBoundingClientRect()

        // Hide/close if trigger was removed or scrolled out of visible viewport
        if (rect.width === 0 && rect.height === 0) {
            setOpen(false)
            return
        }
        if (rect.bottom < 0 || rect.top > window.innerHeight) {
            setOpen(false)
            return
        }

        const scrollY = window.scrollY || window.pageYOffset || 0
        const scrollX = window.scrollX || window.pageXOffset || 0
        const viewportHeight = window.innerHeight
        const viewportWidth = window.innerWidth

        // Estimate or measure menu height (~280px standard)
        const estimatedMenuHeight =
            menuRef.current?.offsetHeight ||
            Math.min(288, Math.max(80, options.length * 36 + 14))

        // Distance from bottom of trigger to bottom of viewport
        const spaceBelow = viewportHeight - rect.bottom
        const spaceAbove = rect.top

        // Auto-Flip when space below is less than 280px and space above has more room
        const shouldFlip = spaceBelow < 280 && spaceAbove > spaceBelow

        let top = 0
        if (shouldFlip) {
            top = rect.top + scrollY - estimatedMenuHeight - 6
        } else {
            top = rect.bottom + scrollY + 6
        }

        const width = Math.max(rect.width, 140)
        let left = rect.left + scrollX

        // Prevent horizontal overflow off the right/left viewport edge
        const maxLeft = scrollX + viewportWidth - width - 8
        if (left > maxLeft) {
            left = Math.max(scrollX + 8, maxLeft)
        }
        if (left < scrollX + 8) {
            left = scrollX + 8
        }

        const availableHeight = shouldFlip
            ? Math.max(120, Math.min(288, rect.top - 16))
            : Math.max(120, Math.min(288, spaceBelow - 16))

        setCoords({
            top: Math.round(top),
            left: Math.round(left),
            width: Math.round(width),
            isFlipped: shouldFlip,
            maxHeight: Math.round(availableHeight),
        })
    }, [options.length])

    // Listen for events when open
    useEffect(() => {
        if (!open) return

        // Compute initial coordinates immediately
        updateCoords()

        // Double check coordinates after DOM paint for precise menu height
        const raf = requestAnimationFrame(() => {
            updateCoords()
            if (menuRef.current) {
                const activeEl = menuRef.current.querySelector<HTMLElement>('[aria-selected="true"]')
                if (activeEl) {
                    activeEl.scrollIntoView({ block: 'nearest' })
                }
            }
        })

        const handleOutside = (e: MouseEvent | TouchEvent) => {
            const target = e.target as Node | null
            if (!target) return
            if (triggerRef.current && triggerRef.current.contains(target)) return
            if (menuRef.current && menuRef.current.contains(target)) return
            setOpen(false)
        }

        const handleKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                setOpen(false)
                triggerRef.current?.focus()
            }
        }

        const handleScrollOrResize = () => {
            updateCoords()
        }

        document.addEventListener('mousedown', handleOutside)
        document.addEventListener('touchstart', handleOutside)
        window.addEventListener('keydown', handleKey)
        // Capture mode for scroll so internal scroll containers also trigger update
        window.addEventListener('scroll', handleScrollOrResize, true)
        window.addEventListener('resize', handleScrollOrResize)

        return () => {
            cancelAnimationFrame(raf)
            document.removeEventListener('mousedown', handleOutside)
            document.removeEventListener('touchstart', handleOutside)
            window.removeEventListener('keydown', handleKey)
            window.removeEventListener('scroll', handleScrollOrResize, true)
            window.removeEventListener('resize', handleScrollOrResize)
        }
    }, [open, updateCoords])

    // Listen for other dropdowns opening to auto-close self
    useEffect(() => {
        const handleOtherOpened = (e: Event) => {
            const custom = e as CustomEvent<{ id: string }>
            if (custom.detail?.id && custom.detail.id !== instanceId) {
                setOpen(false)
            }
        }
        window.addEventListener('meophim:portal-select-opened', handleOtherOpened)
        return () => {
            window.removeEventListener('meophim:portal-select-opened', handleOtherOpened)
        }
    }, [instanceId])

    const handleToggle = () => {
        if (disabled) return
        setOpen((prev) => {
            const next = !prev
            if (next && typeof window !== 'undefined') {
                window.dispatchEvent(
                    new CustomEvent('meophim:portal-select-opened', {
                        detail: { id: instanceId },
                    })
                )
            }
            return next
        })
    }

    return (
        <div className={`relative ${className}`}>
            {label && (
                <span className="block text-[11px] uppercase tracking-wider text-white/55 font-semibold mb-1.5">
                    {label}
                </span>
            )}

            <button
                ref={triggerRef}
                type="button"
                id={instanceId}
                aria-haspopup="listbox"
                aria-expanded={open}
                aria-label={ariaLabel || label || 'Chọn danh mục'}
                disabled={disabled}
                onClick={handleToggle}
                className={`w-full h-11 px-3.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.07] border transition-colors flex items-center justify-between gap-2 text-xs cursor-pointer select-none ${
                    disabled
                        ? 'opacity-50 cursor-not-allowed'
                        : open
                        ? 'border-[var(--accent)]/70 bg-white/[0.07]'
                        : 'border-white/[0.08]'
                } ${buttonClassName}`}
            >
                <span
                    className={`truncate font-medium ${
                        highlightValue || value ? 'text-white' : 'text-white/75'
                    }`}
                >
                    {selectedOption?.label || placeholder || ''}
                </span>
                <ChevronDownIcon
                    size={14}
                    className={`text-white/50 shrink-0 transition-transform duration-200 ${
                        open ? 'rotate-180 text-[var(--accent)]' : ''
                    }`}
                />
            </button>

            {/* Portal Dropdown Menu rendered directly into document.body */}
            {mounted &&
                open &&
                typeof document !== 'undefined' &&
                createPortal(
                    <div
                        ref={menuRef}
                        role="listbox"
                        aria-label={ariaLabel || label || 'Tùy chọn'}
                        tabIndex={-1}
                        style={{
                            position: 'absolute',
                            top: coords.top,
                            left: coords.left,
                            width: coords.width,
                            minWidth: coords.width,
                            maxHeight: coords.maxHeight || 288,
                        }}
                        className={`z-[70] bg-[#161822] border border-white/15 rounded-xl shadow-2xl shadow-black/80 overflow-y-auto custom-scrollbar py-1.5 animate-fadeIn select-none ${menuClassName}`}
                    >
                        {options.map((opt) => {
                            const isSelected =
                                opt.value === value ||
                                (value &&
                                    normalizeTaxonomySlug(opt.value) ===
                                        normalizeTaxonomySlug(value))
                            return (
                                <button
                                    key={opt.value}
                                    type="button"
                                    role="option"
                                    aria-selected={isSelected}
                                    onClick={() => {
                                        onChange(opt.value)
                                        setOpen(false)
                                        triggerRef.current?.focus()
                                    }}
                                    className={`w-full px-3.5 py-2 text-left text-xs flex items-center justify-between gap-2 transition-colors cursor-pointer select-none ${
                                        isSelected
                                            ? 'bg-[var(--accent)]/15 text-white font-semibold'
                                            : 'text-white/75 hover:text-white hover:bg-white/[0.06]'
                                    }`}
                                >
                                    <span className="truncate">{opt.label}</span>
                                    {isSelected && (
                                        <CheckIcon
                                            size={14}
                                            className="text-[var(--accent)] shrink-0"
                                        />
                                    )}
                                </button>
                            )
                        })}
                    </div>,
                    document.body
                )}
        </div>
    )
}

export default PortalSelect
