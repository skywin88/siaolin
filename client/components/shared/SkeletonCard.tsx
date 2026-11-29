import React, { FunctionComponent } from 'react'

export const SkeletonCard: FunctionComponent = () => {
    return (
        <div className="relative animate-pulse select-none">
            {/* 16:9 Thumbnail Shimmer Box in #1C1C1F with rounded-lg md:rounded-[10px] */}
            <div className="relative rounded-lg md:rounded-[10px] overflow-hidden aspect-[16/9] bg-[#1C1C1F] border border-white/5">
                {/* Simulated Top-Left Quality Badge */}
                <div className="absolute top-2 left-2 w-9 h-4 bg-black/60 rounded-[4px] border border-white/10" />

                {/* Simulated Top-Right Corner VIP Badge */}
                <div className="absolute top-0 right-0 w-11 h-4 bg-[#FF6500]/20 rounded-bl-[8px]" />

                {/* Simulated Bottom Episode Bar */}
                <div className="absolute bottom-2 left-2 w-20 h-3.5 bg-black/60 rounded-[3px]" />
                <div className="absolute bottom-2 right-2 w-7 h-3.5 bg-black/60 rounded-[3px]" />
            </div>

            {/* Simulated Title & Sub-Info */}
            <div className="mt-2.5 px-0.5 space-y-1.5">
                <div className="h-4 bg-[#1C1C1F] rounded w-4/5" />
                <div className="h-3 bg-[#141416] rounded w-1/2" />
            </div>
        </div>
    )
}

export const SkeletonGrid: FunctionComponent<{ count?: number }> = ({ count = 12 }) => {
    return (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3.5 sm:gap-4 md:gap-5 my-4">
            {Array.from({ length: count }).map((_, idx) => (
                <SkeletonCard key={idx} />
            ))}
        </div>
    )
}

export default SkeletonCard
