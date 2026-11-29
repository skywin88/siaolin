import React from 'react'

export interface DanmakuItem {
    id: string
    username: string
    text: string
    color: string
    lane: number
    durationSec: number
}

export interface FloatingReactionItem {
    id: string
    emoji: string
    username: string
    leftPct: number
}

export interface DanmakuOverlayProps {
    items: DanmakuItem[]
    reactions: FloatingReactionItem[]
    enabled: boolean
}

const DanmakuOverlay: React.FC<DanmakuOverlayProps> = ({ items, reactions, enabled }) => {
    return (
        <div
            className="wt-danmaku-container pointer-events-none absolute inset-0 z-10 overflow-hidden select-none"
            aria-hidden="true"
        >
            {/* Danmaku horizontal scrolling bullets */}
            {enabled &&
                items.map((item) => (
                    <div
                        key={item.id}
                        className="wt-danmaku-item absolute whitespace-nowrap font-bold text-xs sm:text-base drop-shadow-[0_2px_4px_rgba(0,0,0,0.95)]"
                        style={
                            {
                                ['--item-lane' as any]: item.lane,
                                ['--item-lane-mobile' as any]: item.lane % 4,
                                ['--item-lane-desktop' as any]: item.lane % 7,
                                color: item.color || '#ffffff',
                                animation: `wtDanmakuScroll ${item.durationSec}s linear forwards`,
                            } as React.CSSProperties
                        }
                    >
                        <span className="opacity-75 text-[10px] sm:text-xs mr-1.5">{item.username}:</span>
                        <span>{item.text}</span>
                    </div>
                ))}

            {/* Floating Reactions (❤️ 😂 🍅 😮) */}
            {reactions.map((r) => (
                <div
                    key={r.id}
                    className="wt-reaction-item absolute flex flex-col items-center"
                    style={{
                        left: `${r.leftPct}%`,
                        animation: 'wtReactionFloat 2.4s ease-out forwards',
                    }}
                >
                    <span className="text-xl sm:text-3xl drop-shadow-[0_4px_8px_rgba(0,0,0,0.7)]">
                        {r.emoji}
                    </span>
                    <span className="text-[10px] font-semibold text-white/90 bg-black/50 px-1.5 py-0.5 rounded-full -mt-1 max-w-[90px] truncate">
                        {r.username}
                    </span>
                </div>
            ))}

            <style jsx global>{`
                .wt-danmaku-container {
                    --danmaku-max-lanes: 4;
                    --danmaku-lane-step: 19%;
                }
                @media (min-width: 640px) {
                    .wt-danmaku-container {
                        --danmaku-max-lanes: 7;
                        --danmaku-lane-step: 11%;
                    }
                }
                .wt-danmaku-item {
                    top: calc(8% + var(--item-lane-mobile, 0) * var(--danmaku-lane-step, 19%));
                }
                @media (min-width: 640px) {
                    .wt-danmaku-item {
                        top: calc(8% + var(--item-lane-desktop, 0) * var(--danmaku-lane-step, 11%));
                    }
                }
                @supports (top: mod(1, 1)) {
                    .wt-danmaku-item {
                        top: calc(8% + mod(var(--item-lane, 0), var(--danmaku-max-lanes, 4)) * var(--danmaku-lane-step, 19%));
                    }
                }
                @keyframes wtDanmakuScroll {
                    0% {
                        left: 102%;
                        transform: translateX(0);
                    }
                    100% {
                        left: -2%;
                        transform: translateX(-100%);
                    }
                }
                @keyframes wtReactionFloat {
                    0% {
                        opacity: 0;
                        bottom: 8%;
                        transform: translateX(-50%) scale(0.7);
                    }
                    15% {
                        opacity: 1;
                        bottom: 24%;
                        transform: translateX(-50%) scale(1.15);
                    }
                    80% {
                        opacity: 0.95;
                        bottom: 70%;
                        transform: translateX(-50%) scale(1);
                    }
                    100% {
                        opacity: 0;
                        bottom: 84%;
                        transform: translateX(-50%) scale(0.85);
                    }
                }
            `}</style>
        </div>
    )
}

export default DanmakuOverlay
