import React, { useEffect, useMemo, useState } from 'react'
import { ChevronLeft, ChevronRight, Film, Headphones, ListVideo, Lock } from 'lucide-react'

export interface RoomEpisodeItem {
    _id: string
    name: string
    slug?: string
    season?: number
    number?: number
    audio_type?: string
    video_url?: string
    hls_url?: string
    embed_url?: string
    subtitles?: Array<{ lang: string; label: string; url: string }>
    servers?: any[]
}

export interface RoomAudioGroup {
    key: string
    label: string
    episodes: RoomEpisodeItem[]
}

export interface RoomEpisodePanelProps {
    movieTitle?: string
    episodes: RoomEpisodeItem[]
    audioGroups?: RoomAudioGroup[]
    activeEpisodeId?: string
    canControl: boolean
    onSelectEpisode: (ep: RoomEpisodeItem) => void
    onOpenMoviePicker?: () => void
}

const EPISODES_PER_PAGE = 30

const RoomEpisodePanel: React.FC<RoomEpisodePanelProps> = ({
    movieTitle,
    episodes,
    audioGroups = [],
    activeEpisodeId,
    canControl,
    onSelectEpisode,
    onOpenMoviePicker,
}) => {
    const resolvedGroups = useMemo<RoomAudioGroup[]>(() => {
        if (audioGroups.length > 0) {
            return audioGroups.filter((g) => Array.isArray(g.episodes) && g.episodes.length > 0)
        }
        if (episodes.length === 0) return []
        return [{ key: 'Vietsub', label: 'Vietsub', episodes }]
    }, [audioGroups, episodes])

    const [selectedAudioKey, setSelectedAudioKey] = useState<string>(
        resolvedGroups[0]?.key || 'Vietsub'
    )
    const [activeRangeIdx, setActiveRangeIdx] = useState<number>(0)

    // Keep selected audio group synced with activeEpisodeId if it belongs to a specific group
    useEffect(() => {
        if (resolvedGroups.length === 0) return
        if (activeEpisodeId) {
            const ownerGroup = resolvedGroups.find((g) =>
                g.episodes.some(
                    (ep) =>
                        String(ep._id) === String(activeEpisodeId) ||
                        String(ep.slug || '') === String(activeEpisodeId)
                )
            )
            if (ownerGroup && ownerGroup.key !== selectedAudioKey) {
                setSelectedAudioKey(ownerGroup.key)
                return
            }
        }
        if (!resolvedGroups.some((g) => g.key === selectedAudioKey)) {
            setSelectedAudioKey(resolvedGroups[0].key)
        }
    }, [resolvedGroups, activeEpisodeId, selectedAudioKey])

    const activeGroupEpisodes = useMemo(() => {
        const grp =
            resolvedGroups.find((g) => g.key === selectedAudioKey) || resolvedGroups[0]
        return grp?.episodes || episodes
    }, [resolvedGroups, selectedAudioKey, episodes])

    const rangeTabs = useMemo(() => {
        if (activeGroupEpisodes.length <= EPISODES_PER_PAGE) return []
        const tabs: Array<{ label: string; start: number; end: number }> = []
        for (let i = 0; i < activeGroupEpisodes.length; i += EPISODES_PER_PAGE) {
            const start = i
            const end = Math.min(i + EPISODES_PER_PAGE, activeGroupEpisodes.length)
            tabs.push({
                label: `${start + 1}-${end}`,
                start,
                end,
            })
        }
        return tabs
    }, [activeGroupEpisodes])

    const activeEpIndex = useMemo(() => {
        if (!activeEpisodeId) return 0
        const idx = activeGroupEpisodes.findIndex(
            (ep) =>
                String(ep._id) === String(activeEpisodeId) ||
                String(ep.slug || '') === String(activeEpisodeId)
        )
        return idx >= 0 ? idx : 0
    }, [activeGroupEpisodes, activeEpisodeId])

    // Sync range tab to the page containing the active episode
    useEffect(() => {
        if (rangeTabs.length === 0) {
            setActiveRangeIdx(0)
            return
        }
        const targetIdx = Math.floor(activeEpIndex / EPISODES_PER_PAGE)
        if (targetIdx >= 0 && targetIdx < rangeTabs.length) {
            setActiveRangeIdx(targetIdx)
        }
    }, [activeEpIndex, rangeTabs.length])

    const visibleEpisodes = useMemo(() => {
        if (rangeTabs.length === 0) return activeGroupEpisodes
        const tab = rangeTabs[activeRangeIdx] || rangeTabs[0]
        return activeGroupEpisodes.slice(tab.start, tab.end)
    }, [activeGroupEpisodes, rangeTabs, activeRangeIdx])

    const hasPrev = activeEpIndex > 0
    const hasNext = activeEpIndex >= 0 && activeEpIndex < activeGroupEpisodes.length - 1

    const handleAudioSwitch = (groupKey: string) => {
        setSelectedAudioKey(groupKey)
        const targetGrp = resolvedGroups.find((g) => g.key === groupKey)
        if (!targetGrp || targetGrp.episodes.length === 0) return
        if (canControl) {
            const currentEp = activeGroupEpisodes[activeEpIndex]
            const matchByNum = currentEp
                ? targetGrp.episodes.find(
                      (ep) =>
                          Number(ep.season || 1) === Number(currentEp.season || 1) &&
                          Number(ep.number || 0) === Number(currentEp.number || 0)
                  )
                : null
            onSelectEpisode(matchByNum || targetGrp.episodes[0])
        }
    }

    return (
        <div className="rounded-2xl bg-[#111521]/95 border border-white/10 p-3.5 space-y-3">
            {/* Header */}
            <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                    <ListVideo className="w-4 h-4 text-[#ff9a3c] shrink-0" />
                    <h3 className="text-xs sm:text-sm font-bold text-white truncate">
                        Danh sách tập {movieTitle ? `• ${movieTitle}` : ''}
                    </h3>
                    <span className="text-[11px] text-gray-400 shrink-0">
                        ({activeGroupEpisodes.length} tập)
                    </span>
                </div>

                <div className="flex items-center gap-1.5">
                    {canControl ? (
                        <>
                            {activeGroupEpisodes.length > 1 && (
                                <>
                                    <button
                                        type="button"
                                        disabled={!hasPrev}
                                        onClick={() =>
                                            hasPrev &&
                                            onSelectEpisode(activeGroupEpisodes[activeEpIndex - 1])
                                        }
                                        className="inline-flex items-center gap-1 min-h-[40px] px-2.5 py-1.5 rounded-xl bg-white/[0.06] hover:bg-white/[0.14] disabled:opacity-40 text-xs font-semibold text-white transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                                        title="Tập trước"
                                    >
                                        <ChevronLeft className="w-3.5 h-3.5" />
                                        <span>Trước</span>
                                    </button>
                                    <button
                                        type="button"
                                        disabled={!hasNext}
                                        onClick={() =>
                                            hasNext &&
                                            onSelectEpisode(activeGroupEpisodes[activeEpIndex + 1])
                                        }
                                        className="inline-flex items-center gap-1 min-h-[40px] px-2.5 py-1.5 rounded-xl bg-white/[0.06] hover:bg-white/[0.14] disabled:opacity-40 text-xs font-semibold text-white transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                                        title="Tập sau"
                                    >
                                        <span>Sau</span>
                                        <ChevronRight className="w-3.5 h-3.5" />
                                    </button>
                                </>
                            )}
                            {onOpenMoviePicker && (
                                <button
                                    type="button"
                                    onClick={onOpenMoviePicker}
                                    className="inline-flex items-center gap-1.5 min-h-[40px] px-3 py-1.5 rounded-xl bg-[#ff5e1a]/20 hover:bg-[#ff5e1a]/30 border border-[#ff5e1a]/40 text-[#ff9a3c] text-xs font-bold transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                                >
                                    <Film className="w-3.5 h-3.5" />
                                    <span>Đổi phim</span>
                                </button>
                            )}
                        </>
                    ) : (
                        <span className="inline-flex items-center gap-1 text-[11px] text-gray-400 bg-white/[0.04] px-2.5 py-1 rounded-lg">
                            <Lock className="w-3 h-3 text-[#ff9a3c]" />
                            Chỉ chủ phòng đổi tập
                        </span>
                    )}
                </div>
            </div>

            {/* Audio Track Tabs (Vietsub / Lồng Tiếng / Thuyết Minh) */}
            {resolvedGroups.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                    {resolvedGroups.map((grp) => {
                        const isActive = grp.key === selectedAudioKey
                        return (
                            <button
                                key={grp.key}
                                type="button"
                                onClick={() => handleAudioSwitch(grp.key)}
                                className={`inline-flex items-center gap-1.5 min-h-[40px] px-3 py-1.5 rounded-xl text-xs font-bold transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                    isActive
                                        ? 'bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white shadow'
                                        : 'bg-white/[0.06] text-gray-300 hover:bg-white/[0.12]'
                                }`}
                            >
                                <Headphones className="w-3.5 h-3.5" />
                                <span>{grp.label}</span>
                                <span className="text-[10px] opacity-80">
                                    ({grp.episodes.length})
                                </span>
                            </button>
                        )
                    })}
                </div>
            )}

            {/* 30-Episode Range Tabs */}
            {rangeTabs.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-white/10">
                    {rangeTabs.map((tab, idx) => (
                        <button
                            key={tab.label}
                            type="button"
                            onClick={() => setActiveRangeIdx(idx)}
                            className={`min-h-[36px] px-2.5 py-1 rounded-lg text-[11px] font-semibold transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                activeRangeIdx === idx
                                    ? 'bg-[#ff5e1a] text-white'
                                    : 'bg-white/[0.05] text-gray-400 hover:text-white'
                            }`}
                        >
                            Tập {tab.label}
                        </button>
                    ))}
                </div>
            )}

            {/* Episode Grid */}
            {visibleEpisodes.length === 0 ? (
                <p className="text-xs text-gray-400 py-2">Chưa có danh sách tập khả dụng.</p>
            ) : (
                <div className="grid grid-cols-4 sm:grid-cols-6 md:grid-cols-8 lg:grid-cols-6 xl:grid-cols-8 gap-2 max-h-60 overflow-y-auto pr-1">
                    {visibleEpisodes.map((ep) => {
                        const isActive =
                            Boolean(activeEpisodeId) &&
                            (String(ep._id) === String(activeEpisodeId) ||
                                String(ep.slug || '') === String(activeEpisodeId))
                        const label =
                            ep.name && ep.name.length <= 14
                                ? ep.name
                                : `Tập ${ep.number || 1}`
                        return (
                            <button
                                key={`${ep._id}-${ep.audio_type || 'v'}`}
                                type="button"
                                disabled={!canControl}
                                onClick={() => canControl && onSelectEpisode(ep)}
                                title={ep.name || label}
                                className={`min-h-[40px] px-2 py-1.5 rounded-xl text-xs font-semibold truncate transition flex items-center justify-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                    isActive
                                        ? 'bg-gradient-to-r from-[#ff5e1a] to-[#ff9a3c] text-white font-bold shadow'
                                        : canControl
                                        ? 'bg-white/[0.06] hover:bg-white/[0.14] text-gray-200 cursor-pointer'
                                        : 'bg-white/[0.04] text-gray-400 cursor-default'
                                }`}
                            >
                                <span className="truncate">{label}</span>
                            </button>
                        )
                    })}
                </div>
            )}
        </div>
    )
}

export default RoomEpisodePanel
