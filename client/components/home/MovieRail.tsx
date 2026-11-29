import React, { FunctionComponent, useCallback, useEffect, useRef, useState } from 'react'
import { motion } from 'framer-motion'
import { ChevronLeftIcon, ChevronRightIcon } from 'components/core/Icons'

export interface MovieRailProps {
    title: string
    itemCount: number
    trackClassName: string
    onHoverArrow?: () => void
    bottomOffsetClass?: string
    edgeFadeFromColor?: string
    children: React.ReactNode
}

function useRailScroll(ref: React.RefObject<HTMLDivElement>, itemCount: number) {
    const [scrollEdges, setScrollEdges] = useState<{ left: boolean; right: boolean }>({
        left: false,
        right: false,
    })

    useEffect(() => {
        const el = ref.current
        if (!el) return

        let rafId: number | null = null

        const measure = () => {
            rafId = null
            const node = ref.current
            if (!node) return
            const maxScroll = node.scrollWidth - node.clientWidth
            const nextLeft = node.scrollLeft > 4
            const nextRight = maxScroll - node.scrollLeft > 4
            setScrollEdges((prev) =>
                prev.left === nextLeft && prev.right === nextRight
                    ? prev
                    : { left: nextLeft, right: nextRight }
            )
        }

        const scheduleMeasure = () => {
            if (rafId !== null || typeof window === 'undefined') return
            rafId = window.requestAnimationFrame(measure)
        }

        scheduleMeasure()
        el.addEventListener('scroll', scheduleMeasure, { passive: true })

        let observer: ResizeObserver | null = null
        if (typeof ResizeObserver !== 'undefined') {
            observer = new ResizeObserver(scheduleMeasure)
            observer.observe(el)
        } else {
            window.addEventListener('resize', scheduleMeasure)
        }

        return () => {
            if (rafId !== null && typeof window !== 'undefined') {
                window.cancelAnimationFrame(rafId)
            }
            el.removeEventListener('scroll', scheduleMeasure)
            if (observer) {
                observer.disconnect()
            } else {
                window.removeEventListener('resize', scheduleMeasure)
            }
        }
    }, [ref, itemCount])

    const scrollRail = useCallback(
        (direction: 'left' | 'right') => {
            const el = ref.current
            if (!el) return
            const step = Math.max(320, Math.round(el.clientWidth * 0.84))
            el.scrollBy({
                left: direction === 'left' ? -step : step,
                behavior: 'smooth',
            })
        },
        [ref]
    )

    return {
        canScrollLeft: scrollEdges.left,
        canScrollRight: scrollEdges.right,
        scrollRail,
    }
}

const MovieRail: FunctionComponent<MovieRailProps> = ({
    title,
    itemCount,
    trackClassName,
    onHoverArrow,
    bottomOffsetClass = 'bottom-12',
    children,
}) => {
    const scrollRef = useRef<HTMLDivElement>(null)
    const { canScrollLeft, canScrollRight, scrollRail } = useRailScroll(scrollRef, itemCount)

    return (
        <div className="relative group/rail">
            {canScrollLeft && (
                <div
                    className={`hidden md:flex [@media(hover:hover)]:flex absolute top-0 ${bottomOffsetClass} left-0 w-12 items-center justify-start pl-0.5 z-20 pointer-events-none`}
                >
                    <div className="absolute inset-0 bg-gradient-to-r from-[#111111]/85 via-[#111111]/30 to-transparent opacity-0 group-hover/rail:opacity-100 transition-opacity duration-200 pointer-events-none" />
                    <motion.button
                        type="button"
                        whileTap={{ scale: 0.95 }}
                        aria-label={`Cuộn trái ${title}`}
                        onClick={() => scrollRail('left')}
                        onMouseEnter={onHoverArrow}
                        className="relative pointer-events-auto w-9 h-14 flex items-center justify-center text-white/70 hover:text-white hover:scale-110 transition-all cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-white/60 rounded-lg"
                    >
                        <ChevronLeftIcon size={24} strokeWidth={2} />
                    </motion.button>
                </div>
            )}

            {canScrollRight && (
                <div
                    className={`hidden md:flex [@media(hover:hover)]:flex absolute top-0 ${bottomOffsetClass} right-0 w-12 items-center justify-end pr-0.5 z-20 pointer-events-none`}
                >
                    <div className="absolute inset-0 bg-gradient-to-l from-[#111111]/85 via-[#111111]/30 to-transparent opacity-0 group-hover/rail:opacity-100 transition-opacity duration-200 pointer-events-none" />
                    <motion.button
                        type="button"
                        whileTap={{ scale: 0.95 }}
                        aria-label={`Cuộn phải ${title}`}
                        onClick={() => scrollRail('right')}
                        onMouseEnter={onHoverArrow}
                        className="relative pointer-events-auto w-9 h-14 flex items-center justify-center text-white/70 hover:text-white hover:scale-110 transition-all cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-white/60 rounded-lg"
                    >
                        <ChevronRightIcon size={24} strokeWidth={2} />
                    </motion.button>
                </div>
            )}

            <div
                ref={scrollRef}
                style={{ WebkitOverflowScrolling: 'touch' }}
                className={`${trackClassName} snap-x snap-mandatory overscroll-x-contain`}
            >
                {children}
            </div>
        </div>
    )
}

export default MovieRail
