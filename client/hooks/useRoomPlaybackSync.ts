import { useCallback, useEffect, useRef, useState } from 'react'
import type { CinemaPlayerHandle } from 'components/movie/MeoPhimCinemaPlayer'
import type { WatchRoomMeta, WatchServerEvent } from './useWatchRoomSocket'

export interface UseRoomPlaybackSyncOptions {
    playerHandleRef: React.MutableRefObject<CinemaPlayerHandle | null>
    roomState: WatchRoomMeta | null
    lastSyncEvent: WatchServerEvent | null
    currentUserId: number | null
    isHostOrCohost: boolean
    isConnected: boolean
    send: (payload: Record<string, any>) => boolean
}

export interface UseRoomPlaybackSyncReturn {
    isSynced: boolean
    driftSeconds: number
    needsUnmutePrompt: boolean
    unmuteAndSync: () => void
    syncNow: () => void
    emitPlay: (videoTime?: number) => void
    emitPause: (videoTime?: number) => void
    emitSeek: (videoTime: number) => void
    emitChangeEpisode: (episodeId: string, episodeName: string) => boolean
    emitChangeMovie: (payload: {
        movie_id: string
        movie_slug: string
        movie_title: string
        movie_poster?: string
        episode_id?: string
        episode_name?: string
    }) => boolean
    handleLocalPlayStateChange: (playing: boolean) => void
}

const DRIFT_THRESHOLD_SECONDS = 1.8
const HEARTBEAT_INTERVAL_MS = 15000

export function computeExpectedTime(
    videoTime: number,
    serverTimestamp: number,
    isPlaying: boolean,
    clockOffsetMs = 0
): number {
    const base = Number.isFinite(videoTime) ? Math.max(0, videoTime) : 0
    if (!isPlaying) return base
    const estimatedServerNow = Date.now() - clockOffsetMs
    const ts =
        Number.isFinite(serverTimestamp) && serverTimestamp > 0
            ? serverTimestamp
            : estimatedServerNow
    const elapsedSec = Math.max(0, (estimatedServerNow - ts) / 1000)
    return base + elapsedSec
}

export function useRoomPlaybackSync({
    playerHandleRef,
    roomState,
    lastSyncEvent,
    currentUserId,
    isHostOrCohost,
    isConnected,
    send,
}: UseRoomPlaybackSyncOptions): UseRoomPlaybackSyncReturn {
    const [isSynced, setIsSynced] = useState<boolean>(true)
    const [driftSeconds, setDriftSeconds] = useState<number>(0)
    const [needsUnmutePrompt, setNeedsUnmutePrompt] = useState<boolean>(false)

    const applyingRemoteRef = useRef<boolean>(false)
    const applyReleaseTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
    const pendingForceSeekRef = useRef<boolean>(false)
    const clockOffsetMsRef = useRef<number>(0)
    const roomStateRef = useRef<WatchRoomMeta | null>(roomState)
    roomStateRef.current = roomState
    const isHostRef = useRef<boolean>(isHostOrCohost)
    isHostRef.current = isHostOrCohost

    const markApplyingRemote = useCallback(() => {
        applyingRemoteRef.current = true
        if (applyReleaseTimerRef.current) {
            clearTimeout(applyReleaseTimerRef.current)
        }
        applyReleaseTimerRef.current = setTimeout(() => {
            applyingRemoteRef.current = false
        }, 1500)
    }, [])

    const getVideo = useCallback((): HTMLVideoElement | null => {
        return playerHandleRef.current?.getVideoElement?.() || null
    }, [playerHandleRef])

    const applyRoomSyncToVideo = useCallback(
        (forceSeek = false) => {
            const meta = roomStateRef.current
            const video = getVideo()
            if (!meta || !video) return

            const expected = computeExpectedTime(
                meta.video_time,
                meta.server_timestamp,
                Boolean(meta.is_playing),
                clockOffsetMsRef.current
            )
            const current = Number.isFinite(video.currentTime) ? video.currentTime : 0
            const drift = Math.abs(expected - current)
            setDriftSeconds(Number(drift.toFixed(2)))

            const needSeek = forceSeek || drift > DRIFT_THRESHOLD_SECONDS
            const needPlayToggle =
                (meta.is_playing && video.paused) || (!meta.is_playing && !video.paused)

            if (!needSeek && !needPlayToggle) {
                setIsSynced(true)
                return
            }

            markApplyingRemote()

            if (needSeek && video.readyState >= 1) {
                try {
                    const maxDur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : expected
                    video.currentTime = Math.min(Math.max(0, expected), maxDur)
                } catch {
                    // ignore seek errors before metadata ready
                }
            }

            if (meta.is_playing && video.paused) {
                const playPromise = video.play()
                if (playPromise && typeof playPromise.catch === 'function') {
                    playPromise.catch((err: any) => {
                        const errName = String(err?.name || '')
                        const errMsg = String(err?.message || '')
                        if (
                            errName === 'NotAllowedError' ||
                            /notallowed|interact|gesture|autoplay/i.test(errMsg)
                        ) {
                            try {
                                video.muted = true
                                setNeedsUnmutePrompt(true)
                                const mutedRetry = video.play()
                                if (mutedRetry && typeof mutedRetry.catch === 'function') {
                                    mutedRetry.catch(() => {})
                                }
                            } catch {
                                setNeedsUnmutePrompt(true)
                            }
                        }
                    })
                }
            } else if (!meta.is_playing && !video.paused) {
                try {
                    video.pause()
                } catch {
                    // ignore
                }
            }

            setIsSynced(drift <= DRIFT_THRESHOLD_SECONDS)
        },
        [getVideo, markApplyingRemote]
    )

    // React to incoming WS sync events
    useEffect(() => {
        if (!lastSyncEvent) return
        const evType = String(lastSyncEvent.type || '').toUpperCase()
        const senderId = Number(lastSyncEvent.user_id || 0)

        // Update client-server clock offset from authoritative server_timestamp
        const rawServerTs =
            evType === 'ROOM_SNAPSHOT'
                ? lastSyncEvent.room?.server_timestamp ?? lastSyncEvent.server_timestamp
                : lastSyncEvent.server_timestamp ?? lastSyncEvent.room?.server_timestamp
        const serverTs = Number(rawServerTs)
        if (Number.isFinite(serverTs) && serverTs > 0) {
            clockOffsetMsRef.current = Date.now() - serverTs
        }

        // Ignore our own echo if we are Host/Co-host (except snapshot or episode/movie change)
        if (
            isHostRef.current &&
            currentUserId &&
            senderId === currentUserId &&
            (evType === 'PLAY' || evType === 'PAUSE' || evType === 'SEEK' || evType === 'HEARTBEAT')
        ) {
            return
        }

        if (
            evType === 'ROOM_SNAPSHOT' ||
            evType === 'PLAY' ||
            evType === 'PAUSE' ||
            evType === 'SEEK' ||
            evType === 'HEARTBEAT' ||
            evType === 'CHANGE_EPISODE' ||
            evType === 'CHANGE_MOVIE'
        ) {
            const isResetEvent =
                evType === 'SEEK' ||
                evType === 'ROOM_SNAPSHOT' ||
                evType === 'CHANGE_EPISODE' ||
                evType === 'CHANGE_MOVIE'
            if (evType === 'ROOM_SNAPSHOT' || evType === 'CHANGE_EPISODE' || evType === 'CHANGE_MOVIE') {
                const v = getVideo()
                if (!v || v.readyState < 1) {
                    pendingForceSeekRef.current = true
                }
            }
            applyRoomSyncToVideo(isResetEvent)
        }
    }, [lastSyncEvent, currentUserId, applyRoomSyncToVideo, getVideo])

    // Host/Co-host: send HEARTBEAT every 15s
    useEffect(() => {
        if (!isConnected || !isHostOrCohost) return
        const timer = setInterval(() => {
            const video = getVideo()
            if (!video) return
            const cur = Number.isFinite(video.currentTime) ? video.currentTime : 0
            send({
                type: 'HEARTBEAT',
                video_time: Number(cur.toFixed(2)),
                is_playing: !video.paused,
            })
        }, HEARTBEAT_INTERVAL_MS)

        return () => clearInterval(timer)
    }, [isConnected, isHostOrCohost, getVideo, send])

    // Attach listeners to underlying <video> element for:
    // 1. Host/Co-host: broadcast SEEK on user seeked event
    // 2. Viewer: lock timeline/play state to room state ("Đồng bộ theo chủ phòng")
    useEffect(() => {
        if (!isConnected) return

        let attachedVideo: HTMLVideoElement | null = null
        let lastHostSeekEmit = 0

        const handleSeeked = () => {
            if (applyingRemoteRef.current || !attachedVideo) return
            if (isHostRef.current) {
                const now = Date.now()
                if (now - lastHostSeekEmit < 250) return
                lastHostSeekEmit = now
                send({
                    type: 'SEEK',
                    video_time: Number((attachedVideo.currentTime || 0).toFixed(2)),
                })
            } else {
                // Viewer tried to scrub -> snap back to host timeline
                applyRoomSyncToVideo(true)
            }
        }

        const handleViewerPlayPause = () => {
            if (applyingRemoteRef.current || isHostRef.current || !attachedVideo) return
            const meta = roomStateRef.current
            if (!meta) return
            const expectedPlaying = Boolean(meta.is_playing)
            if (expectedPlaying && attachedVideo.paused) {
                applyRoomSyncToVideo(false)
            } else if (!expectedPlaying && !attachedVideo.paused) {
                applyRoomSyncToVideo(false)
            }
        }

        const handleLoadedMetadata = () => {
            if (pendingForceSeekRef.current || !isHostRef.current) {
                pendingForceSeekRef.current = false
                applyRoomSyncToVideo(true)
            }
        }

        const handleVolumeChange = () => {
            if (attachedVideo && !attachedVideo.muted) {
                setNeedsUnmutePrompt(false)
            }
        }

        const attachIfReady = () => {
            const v = getVideo()
            if (v && v !== attachedVideo) {
                if (attachedVideo) {
                    attachedVideo.removeEventListener('seeked', handleSeeked)
                    attachedVideo.removeEventListener('play', handleViewerPlayPause)
                    attachedVideo.removeEventListener('pause', handleViewerPlayPause)
                    attachedVideo.removeEventListener('loadedmetadata', handleLoadedMetadata)
                    attachedVideo.removeEventListener('volumechange', handleVolumeChange)
                }
                attachedVideo = v
                attachedVideo.addEventListener('seeked', handleSeeked)
                attachedVideo.addEventListener('play', handleViewerPlayPause)
                attachedVideo.addEventListener('pause', handleViewerPlayPause)
                attachedVideo.addEventListener('loadedmetadata', handleLoadedMetadata)
                attachedVideo.addEventListener('volumechange', handleVolumeChange)
                if ((pendingForceSeekRef.current || !isHostRef.current) && attachedVideo.readyState >= 1) {
                    pendingForceSeekRef.current = false
                    applyRoomSyncToVideo(true)
                }
            }
        }

        attachIfReady()
        const pollTimer = setInterval(() => {
            attachIfReady()
            // Periodic drift check for viewers
            if (!isHostRef.current && attachedVideo && roomStateRef.current) {
                const expected = computeExpectedTime(
                    roomStateRef.current.video_time,
                    roomStateRef.current.server_timestamp,
                    Boolean(roomStateRef.current.is_playing),
                    clockOffsetMsRef.current
                )
                const drift = Math.abs(expected - (attachedVideo.currentTime || 0))
                setDriftSeconds(Number(drift.toFixed(2)))
                if (drift > DRIFT_THRESHOLD_SECONDS) {
                    applyRoomSyncToVideo(false)
                } else {
                    setIsSynced(true)
                }
            }
        }, 2000)

        return () => {
            clearInterval(pollTimer)
            if (attachedVideo) {
                attachedVideo.removeEventListener('seeked', handleSeeked)
                attachedVideo.removeEventListener('play', handleViewerPlayPause)
                attachedVideo.removeEventListener('pause', handleViewerPlayPause)
                attachedVideo.removeEventListener('loadedmetadata', handleLoadedMetadata)
                attachedVideo.removeEventListener('volumechange', handleVolumeChange)
            }
            if (applyReleaseTimerRef.current) {
                clearTimeout(applyReleaseTimerRef.current)
            }
        }
    }, [isConnected, getVideo, send, applyRoomSyncToVideo])

    const emitPlay = useCallback(
        (videoTime?: number) => {
            if (!isHostRef.current) return
            const v = getVideo()
            const t = typeof videoTime === 'number' ? videoTime : v?.currentTime || 0
            send({ type: 'PLAY', video_time: Number(t.toFixed(2)) })
        },
        [getVideo, send]
    )

    const emitPause = useCallback(
        (videoTime?: number) => {
            if (!isHostRef.current) return
            const v = getVideo()
            const t = typeof videoTime === 'number' ? videoTime : v?.currentTime || 0
            send({ type: 'PAUSE', video_time: Number(t.toFixed(2)) })
        },
        [getVideo, send]
    )

    const emitSeek = useCallback(
        (videoTime: number) => {
            if (!isHostRef.current) return
            send({ type: 'SEEK', video_time: Number(Math.max(0, videoTime).toFixed(2)) })
        },
        [send]
    )

    const emitChangeEpisode = useCallback(
        (episodeId: string, episodeName: string): boolean => {
            if (!isHostRef.current) return false
            pendingForceSeekRef.current = true
            return send({
                type: 'CHANGE_EPISODE',
                episode_id: episodeId,
                episode_name: episodeName,
            })
        },
        [send]
    )

    const emitChangeMovie = useCallback(
        (payload: {
            movie_id: string
            movie_slug: string
            movie_title: string
            movie_poster?: string
            episode_id?: string
            episode_name?: string
        }): boolean => {
            if (!isHostRef.current) return false
            pendingForceSeekRef.current = true
            return send({
                type: 'CHANGE_MOVIE',
                ...payload,
            })
        },
        [send]
    )

    const handleLocalPlayStateChange = useCallback(
        (playing: boolean) => {
            if (applyingRemoteRef.current) return
            const v = getVideo()
            const t = v && Number.isFinite(v.currentTime) ? v.currentTime : 0
            if (isHostRef.current) {
                send({
                    type: playing ? 'PLAY' : 'PAUSE',
                    video_time: Number(t.toFixed(2)),
                })
            } else {
                // Viewer attempted to play/pause independently -> re-sync
                applyRoomSyncToVideo(false)
            }
        },
        [getVideo, send, applyRoomSyncToVideo]
    )

    const syncNow = useCallback(() => {
        applyRoomSyncToVideo(true)
    }, [applyRoomSyncToVideo])

    const unmuteAndSync = useCallback(() => {
        const video = getVideo()
        if (video) {
            try {
                video.muted = false
                if (roomStateRef.current?.is_playing && video.paused) {
                    const p = video.play()
                    if (p && typeof p.catch === 'function') p.catch(() => {})
                }
            } catch {
                // ignore
            }
        }
        setNeedsUnmutePrompt(false)
        applyRoomSyncToVideo(true)
    }, [getVideo, applyRoomSyncToVideo])

    return {
        isSynced,
        driftSeconds,
        needsUnmutePrompt,
        unmuteAndSync,
        syncNow,
        emitPlay,
        emitPause,
        emitSeek,
        emitChangeEpisode,
        emitChangeMovie,
        handleLocalPlayStateChange,
    }
}
