import React, { useState } from 'react'
import { MessageSquare, Send, Sparkles, Volume2, VolumeX } from 'lucide-react'

export interface SoundboardItem {
    id: string
    label: string
    emoji: string
}

export const SOUNDBOARD_ITEMS: SoundboardItem[] = [
    { id: 'airhorn', label: 'Kèn hơi', emoji: '📣' },
    { id: 'ba_dum_tss', label: 'Trống hài', emoji: '🥁' },
    { id: 'boing', label: 'Bật lò xo', emoji: '🤪' },
    { id: 'sad_trombone', label: 'Tụt mood', emoji: '🎺' },
    { id: 'applause', label: 'Vỗ tay', emoji: '👏' },
    { id: 'wow_chime', label: 'Đỉnh cao', emoji: '✨' },
]

export const REACTION_EMOJIS = ['❤️', '😂', '🍅', '😮']

let sharedSfxCtx: AudioContext | null = null

function getSfxAudioContext(): AudioContext | null {
    if (typeof window === 'undefined') return null
    if (!sharedSfxCtx) {
        const Ctx = window.AudioContext || (window as any).webkitAudioContext
        if (Ctx) sharedSfxCtx = new Ctx()
    }
    if (sharedSfxCtx && sharedSfxCtx.state === 'suspended') {
        sharedSfxCtx.resume().catch(() => {})
    }
    return sharedSfxCtx
}

/**
 * Pure Web Audio API synthesizer for 6 fun short soundboard effects (0 KB mp3 assets).
 */
export function playSynthSfx(sfxId: string): void {
    const ctx = getSfxAudioContext()
    if (!ctx) return

    const now = ctx.currentTime
    const master = ctx.createGain()
    master.gain.setValueAtTime(0.22, now)
    master.connect(ctx.destination)

    switch (sfxId) {
        case 'airhorn': {
            const freqs = [466.16, 587.33, 698.46]
            freqs.forEach((f) => {
                const osc = ctx.createOscillator()
                const g = ctx.createGain()
                osc.type = 'sawtooth'
                osc.frequency.setValueAtTime(f * 0.94, now)
                osc.frequency.linearRampToValueAtTime(f, now + 0.05)
                osc.frequency.setValueAtTime(f, now + 0.48)
                g.gain.setValueAtTime(0.001, now)
                g.gain.linearRampToValueAtTime(0.32, now + 0.03)
                g.gain.exponentialRampToValueAtTime(0.001, now + 0.62)
                osc.connect(g)
                g.connect(master)
                osc.start(now)
                osc.stop(now + 0.65)
            })
            break
        }

        case 'ba_dum_tss': {
            // Tom 1 -> Tom 2 -> Hi-hat noise burst
            const hit = (start: number, freqStart: number, freqEnd: number) => {
                const osc = ctx.createOscillator()
                const g = ctx.createGain()
                osc.type = 'triangle'
                osc.frequency.setValueAtTime(freqStart, start)
                osc.frequency.exponentialRampToValueAtTime(freqEnd, start + 0.14)
                g.gain.setValueAtTime(0.7, start)
                g.gain.exponentialRampToValueAtTime(0.001, start + 0.16)
                osc.connect(g)
                g.connect(master)
                osc.start(start)
                osc.stop(start + 0.17)
            }
            hit(now, 190, 90)
            hit(now + 0.18, 150, 70)

            // Cymbal "tss" using white noise buffer
            const bufLen = Math.floor(ctx.sampleRate * 0.35)
            const noiseBuf = ctx.createBuffer(1, bufLen, ctx.sampleRate)
            const data = noiseBuf.getChannelData(0)
            for (let i = 0; i < bufLen; i++) data[i] = Math.random() * 2 - 1
            const noise = ctx.createBufferSource()
            noise.buffer = noiseBuf
            const hp = ctx.createBiquadFilter()
            hp.type = 'highpass'
            hp.frequency.setValueAtTime(5200, now + 0.36)
            const ng = ctx.createGain()
            ng.gain.setValueAtTime(0.45, now + 0.36)
            ng.gain.exponentialRampToValueAtTime(0.001, now + 0.72)
            noise.connect(hp)
            hp.connect(ng)
            ng.connect(master)
            noise.start(now + 0.36)
            noise.stop(now + 0.73)
            break
        }

        case 'boing': {
            const osc = ctx.createOscillator()
            const lfo = ctx.createOscillator()
            const lfoGain = ctx.createGain()
            const g = ctx.createGain()
            osc.type = 'sine'
            osc.frequency.setValueAtTime(160, now)
            osc.frequency.exponentialRampToValueAtTime(540, now + 0.35)
            lfo.frequency.setValueAtTime(22, now)
            lfoGain.gain.setValueAtTime(45, now)
            lfo.connect(lfoGain)
            lfoGain.connect(osc.frequency)
            g.gain.setValueAtTime(0.65, now)
            g.gain.exponentialRampToValueAtTime(0.001, now + 0.48)
            osc.connect(g)
            g.connect(master)
            osc.start(now)
            lfo.start(now)
            osc.stop(now + 0.5)
            lfo.stop(now + 0.5)
            break
        }

        case 'sad_trombone': {
            const notes = [
                { f: 311.13, t: 0, d: 0.24 },
                { f: 293.66, t: 0.25, d: 0.24 },
                { f: 277.18, t: 0.5, d: 0.24 },
                { f: 261.63, t: 0.75, d: 0.5 },
            ]
            notes.forEach((n, idx) => {
                const osc = ctx.createOscillator()
                const g = ctx.createGain()
                osc.type = 'sawtooth'
                osc.frequency.setValueAtTime(n.f, now + n.t)
                if (idx === notes.length - 1) {
                    osc.frequency.linearRampToValueAtTime(n.f * 0.9, now + n.t + n.d)
                }
                const lp = ctx.createBiquadFilter()
                lp.type = 'lowpass'
                lp.frequency.setValueAtTime(1200, now + n.t)
                g.gain.setValueAtTime(0.35, now + n.t)
                g.gain.exponentialRampToValueAtTime(0.001, now + n.t + n.d)
                osc.connect(lp)
                lp.connect(g)
                g.connect(master)
                osc.start(now + n.t)
                osc.stop(now + n.t + n.d + 0.02)
            })
            break
        }

        case 'applause': {
            for (let c = 0; c < 7; c++) {
                const start = now + c * 0.085 + Math.random() * 0.02
                const bufLen = Math.floor(ctx.sampleRate * 0.07)
                const noiseBuf = ctx.createBuffer(1, bufLen, ctx.sampleRate)
                const data = noiseBuf.getChannelData(0)
                for (let i = 0; i < bufLen; i++) data[i] = Math.random() * 2 - 1
                const src = ctx.createBufferSource()
                src.buffer = noiseBuf
                const bp = ctx.createBiquadFilter()
                bp.type = 'bandpass'
                bp.frequency.setValueAtTime(1400 + Math.random() * 600, start)
                const g = ctx.createGain()
                g.gain.setValueAtTime(0.45, start)
                g.gain.exponentialRampToValueAtTime(0.001, start + 0.068)
                src.connect(bp)
                bp.connect(g)
                g.connect(master)
                src.start(start)
                src.stop(start + 0.07)
            }
            break
        }

        case 'wow_chime':
        default: {
            const notes = [523.25, 659.25, 783.99, 1046.5]
            notes.forEach((f, idx) => {
                const start = now + idx * 0.07
                const osc = ctx.createOscillator()
                const g = ctx.createGain()
                osc.type = 'sine'
                osc.frequency.setValueAtTime(f, start)
                g.gain.setValueAtTime(0.4, start)
                g.gain.exponentialRampToValueAtTime(0.001, start + 0.35)
                osc.connect(g)
                g.connect(master)
                osc.start(start)
                osc.stop(start + 0.36)
            })
            break
        }
    }
}

export interface FunBarProps {
    enabled: boolean
    sfxMuted: boolean
    onToggleSfxMute: () => void
    danmakuEnabled: boolean
    onToggleDanmaku: () => void
    onSendReaction: (emoji: string) => void
    onPlaySoundboard: (sfxId: string) => void
    onSendDanmaku: (text: string, color: string) => void
}

const DANMAKU_COLORS = ['#ffffff', '#facc15', '#38bdf8', '#fb7185', '#4ade80']

const FunBar: React.FC<FunBarProps> = ({
    enabled,
    sfxMuted,
    onToggleSfxMute,
    danmakuEnabled,
    onToggleDanmaku,
    onSendReaction,
    onPlaySoundboard,
    onSendDanmaku,
}) => {
    const [danmakuText, setDanmakuText] = useState('')
    const [danmakuColor, setDanmakuColor] = useState('#ffffff')
    const [sfxCooldown, setSfxCooldown] = useState(false)

    const handleSfxClick = (sfxId: string) => {
        if (!enabled || sfxCooldown) return
        onPlaySoundboard(sfxId)
        setSfxCooldown(true)
        setTimeout(() => setSfxCooldown(false), 5000)
    }

    const handleDanmakuSubmit = (e: React.FormEvent) => {
        e.preventDefault()
        const clean = danmakuText.trim()
        if (!clean || !enabled) return
        onSendDanmaku(clean, danmakuColor)
        setDanmakuText('')
    }

    if (!enabled) {
        return (
            <div className="rounded-xl bg-[#111521]/80 border border-white/10 px-3 py-2 text-xs text-gray-500">
                Tính năng tương tác vui (Reaction / Soundboard / Danmaku) hiện đang tắt.
            </div>
        )
    }

    return (
        <div className="rounded-2xl bg-[#111521]/95 border border-white/10 p-3 space-y-2.5">
            {/* Row 1: Reactions + Soundboard */}
            <div className="flex flex-wrap items-center gap-2">
                {/* Floating Reaction Bursts */}
                <div className="flex flex-wrap items-center gap-1 bg-white/[0.04] border border-white/10 rounded-xl p-1">
                    {REACTION_EMOJIS.map((emoji) => (
                        <button
                            key={emoji}
                            type="button"
                            onClick={() => onSendReaction(emoji)}
                            className="w-9 h-9 min-h-[40px] min-w-[40px] rounded-lg hover:bg-white/10 active:scale-125 text-base transition cursor-pointer flex items-center justify-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                            title={`Thả biểu cảm ${emoji}`}
                        >
                            {emoji}
                        </button>
                    ))}
                </div>

                <div className="h-5 w-px bg-white/10 hidden sm:block" />

                {/* Soundboard Effects */}
                <div className="flex flex-wrap items-center gap-1.5">
                    {SOUNDBOARD_ITEMS.map((item) => (
                        <button
                            key={item.id}
                            type="button"
                            disabled={sfxCooldown}
                            onClick={() => handleSfxClick(item.id)}
                            className="inline-flex items-center gap-1 min-h-[40px] px-2.5 py-1.5 rounded-lg bg-white/[0.06] hover:bg-white/[0.14] disabled:opacity-40 disabled:cursor-not-allowed border border-white/10 text-xs text-gray-200 transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                            title={`Phát hiệu ứng ${item.label} (chờ 5s giữa mỗi lần)`}
                        >
                            <span>{item.emoji}</span>
                            <span className="hidden md:inline">{item.label}</span>
                        </button>
                    ))}
                </div>

                {/* Local Soundboard Mute & Danmaku Toggle */}
                <div className="ml-auto flex flex-wrap items-center gap-1.5">
                    <button
                        type="button"
                        onClick={onToggleSfxMute}
                        className={`inline-flex items-center gap-1 min-h-[40px] px-2.5 py-1.5 rounded-lg text-xs font-semibold border transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                            sfxMuted
                                ? 'bg-red-500/15 text-red-300 border-red-500/30'
                                : 'bg-white/[0.06] text-gray-300 border-white/10 hover:bg-white/10'
                        }`}
                        title="Tắt/Bật âm thanh Soundboard trên máy của bạn"
                    >
                        {sfxMuted ? (
                            <VolumeX className="w-3.5 h-3.5" />
                        ) : (
                            <Volume2 className="w-3.5 h-3.5" />
                        )}
                        <span className="hidden sm:inline">{sfxMuted ? 'Tắt SFX' : 'SFX'}</span>
                    </button>

                    <button
                        type="button"
                        onClick={onToggleDanmaku}
                        className={`inline-flex items-center gap-1 min-h-[40px] px-2.5 py-1.5 rounded-lg text-xs font-semibold border transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                            danmakuEnabled
                                ? 'bg-sky-500/20 text-sky-200 border-sky-400/40'
                                : 'bg-white/[0.06] text-gray-400 border-white/10'
                        }`}
                        title="Bật/Tắt chữ chạy Danmaku trên màn hình của bạn"
                    >
                        <MessageSquare className="w-3.5 h-3.5" />
                        <span className="hidden sm:inline">
                            {danmakuEnabled ? 'Danmaku Bật' : 'Danmaku Tắt'}
                        </span>
                    </button>
                </div>
            </div>

            {/* Row 2: Danmaku Quick Composer (wraps cleanly on < 400px screens) */}
            <form onSubmit={handleDanmakuSubmit} className="flex flex-wrap items-center gap-2">
                <div className="flex items-center gap-1 shrink-0">
                    {DANMAKU_COLORS.map((hex) => (
                        <button
                            key={hex}
                            type="button"
                            onClick={() => setDanmakuColor(hex)}
                            className={`w-5 h-5 rounded-full border transition cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c] ${
                                danmakuColor === hex ? 'border-white scale-110' : 'border-white/25'
                            }`}
                            style={{ backgroundColor: hex }}
                            aria-label={`Màu Danmaku ${hex}`}
                        />
                    ))}
                </div>
                <div className="relative flex-1 min-w-[160px]">
                    <Sparkles className="w-3.5 h-3.5 text-sky-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                    <input
                        type="text"
                        value={danmakuText}
                        onChange={(e) => setDanmakuText(e.target.value)}
                        maxLength={120}
                        placeholder="Bắn chữ Danmaku chạy ngang màn hình..."
                        className="w-full min-h-[40px] bg-white/[0.06] border border-white/10 rounded-xl pl-8 pr-3 py-1.5 text-xs text-white placeholder:text-gray-500 focus:outline-none focus:border-sky-400/60"
                    />
                </div>
                <button
                    type="submit"
                    disabled={!danmakuText.trim()}
                    className="inline-flex items-center justify-center gap-1 min-h-[40px] px-3 py-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-40 disabled:cursor-not-allowed text-black font-bold text-xs transition cursor-pointer shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ff9a3c]"
                >
                    <Send className="w-3.5 h-3.5" />
                    <span>Bắn chữ</span>
                </button>
            </form>
        </div>
    )
}

export default FunBar
