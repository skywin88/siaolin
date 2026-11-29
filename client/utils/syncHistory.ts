import { baseUrl } from './index'

interface ProgressItem {
    movieId: string
    season?: number
    episodeNumber: number
    currentTime: number
    duration?: number
}

/**
 * Đồng bộ toàn bộ lịch sử xem & tiến độ xem lưu tạm trong localStorage lên Cloud Server
 * Được tự động kích hoạt ngay khi người dùng đăng nhập thành công.
 * Có cơ chế khử trùng lặp (Deduplication) và điều tiết tải (Concurrency Limiting).
 */
export const syncLocalWatchHistory = async (token?: string): Promise<void> => {
    if (typeof window === 'undefined') return
    const authToken =
        token ||
        (() => {
            try {
                const u = localStorage.getItem('userInfo')
                if (u) {
                    const parsed = JSON.parse(u)
                    if (parsed?.token) return parsed.token
                }
            } catch (err) {
                console.warn('[WatchHistory] Không thể đọc thông tin phiên đăng nhập cục bộ:', err)
            }
            return ''
        })()

    if (!authToken) return

    try {
        const itemsMap = new Map<string, ProgressItem>()

        // 1. Quét toàn bộ khóa watch_progress_* trong localStorage
        for (let i = 0; i < localStorage.length; i++) {
            const key = localStorage.key(i)
            if (!key) continue
            const match = key.match(/^watch_progress_(.+?)(?:_s(\d+))?_ep_(\d+)$/)
            if (match) {
                const movieId = match[1]
                const season = match[2] ? parseInt(match[2], 10) : 1
                const episodeNumber = parseInt(match[3], 10) || 1
                const savedTime = parseFloat(localStorage.getItem(key) || '0')
                if (savedTime > 0 && movieId && movieId !== 'default') {
                    const dedupKey = `${movieId}_s${season}_ep_${episodeNumber}`
                    const existing = itemsMap.get(dedupKey)
                    if (!existing || savedTime > existing.currentTime) {
                        itemsMap.set(dedupKey, {
                            movieId,
                            season,
                            episodeNumber,
                            currentTime: savedTime,
                        })
                    }
                }
            }
        }

        // 2. Quét danh sách JSON lưu tạm nếu có (watch_history hoặc guest_watch_history)
        const rawHistory = localStorage.getItem('watch_history') || localStorage.getItem('guest_watch_history')
        if (rawHistory) {
            try {
                const items = JSON.parse(rawHistory)
                if (Array.isArray(items)) {
                    for (const item of items) {
                        const mid = item.movieId || item.movie_id || item._id
                        const ep = item.episode_number || item.episodeNumber || 1
                        const cTime = item.current_time || item.currentTime || 0
                        const dur = item.duration || 0
                        if (mid && cTime > 0 && mid !== 'default') {
                            const dedupKey = `${mid}_ep_${ep}`
                            const existing = itemsMap.get(dedupKey)
                            if (!existing || cTime > existing.currentTime) {
                                itemsMap.set(dedupKey, {
                                    movieId: String(mid),
                                    episodeNumber: ep,
                                    currentTime: cTime,
                                    duration: dur,
                                })
                            }
                        }
                    }
                }
            } catch (err) {
                console.warn('[WatchHistory] Không thể phân tích lịch sử xem tạm từ localStorage:', err)
            }
        }

        // Giới hạn tối đa 30 bản ghi gần nhất để tránh nghẽn socket trình duyệt
        const allItems = Array.from(itemsMap.values()).slice(0, 30)
        if (allItems.length === 0) return

        // Thực hiện gửi theo đợt (chunks of 5)
        const CHUNK_SIZE = 5
        let failedCount = 0

        for (let i = 0; i < allItems.length; i += CHUNK_SIZE) {
            const chunk = allItems.slice(i, i + CHUNK_SIZE)
            const promises = chunk.map((item) =>
                fetch(`${baseUrl}/api/movies/${encodeURIComponent(item.movieId)}/progress/`, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        Authorization: `Bearer ${authToken}`,
                    },
                    body: JSON.stringify({
                        season: item.season || 1,
                        episode_number: item.episodeNumber,
                        current_time: item.currentTime,
                        duration: item.duration || 0,
                        force: true,
                    }),
                })
                    .then((res) => {
                        if (!res.ok) failedCount++
                    })
                    .catch(() => {
                        failedCount++
                    })
            )
            await Promise.allSettled(promises)
        }

        if (failedCount > 0) {
            console.warn(
                `[WatchHistory] Không thể đồng bộ ${failedCount}/${allItems.length} tiến độ xem lên đám mây.`
            )
        }
    } catch (err) {
        console.warn('Lỗi đồng bộ lịch sử xem khi đăng nhập:', err)
    }
}
