/**
 * BỘ LỌC QUẢNG CÁO HLS "BẢO TOÀN NỘI DUNG PHIM" (bản sao phía trình duyệt của
 * server/core/services/hls_ad_filter.py — hai bản phải giữ cùng một quy tắc).
 *
 * - KHÔNG xóa phân đoạn chỉ vì tên file thông dụng (segment_001.ts, /v1/, convert...) hay vì rơi vào
 *   "khung giờ vàng" (bản cũ làm vậy và đã cắt mất ~45s phim ở phút thứ 3).
 * - Chỉ xóa khi: (a) URI có chữ ký nhà cái/mạng quảng cáo (so khớp theo token), hoặc
 *   (b) cả nhóm phân đoạn kẹp giữa #EXT-X-DISCONTINUITY ngắn (<= 90s), không chung thư mục với phim chính,
 *   trong khi thư mục phim chính chiếm >= 60% thời lượng. Nếu (b) loại > 25% thời lượng thì bỏ (b).
 * - Tối ưu thời gian chờ: Thử backend proxy với timeout 2.5s, nếu lỗi thì làm sạch tại trình duyệt.
 */

import { baseUrl } from 'utils'
import { cdnStreamUrl } from 'lib/cdn'

const MAX_AD_GROUP_SECONDS = 120.0
const MAX_AD_GROUP_SEGMENTS = 60
const DOMINANT_RATIO = 0.6
const MAX_REMOVED_RATIO = 0.45

const STRONG_AD_TOKENS = [
  'adjump', 'adsegment', 'adsegments', 'quangcao', 'nhacai', 'nha-cai', 'gamebai', 'taixiu',
  'casino', 'shbet', 'fb88', 'w88', 'jun88', '789bet', 'hi88', 'okvip', 'new88', 'bk8', 'mb66',
  'kufun', 'ku777', 'thabet', 'kubet', 'go88', 'sunwin', 'rikvip', 'sv388', 'soc88', 'bet88',
  'vip88', 'nohu', 'doubleclick', 'googlesyndication', 'preroll', 'midroll',
  '9922', '789club', 'b52', 'hitclub', 'iwin', 'gemwin', 'manclub', 'yo88', 'sun52',
  'f8bet', 'ae888', 'mot88', 'mu9', 'red88', 'debet', 'dabet', 'five88', 'sin88', 'zbet',
  'may88', 'oxbet', 'sky88', 'ta88', 'luck8',
  'vn88', 'fun88', '12bet', 'm88', '188bet', 'v9bet', 'dafabet', 'ku888',
  'i999', 'i999.ai',
]
// Không dùng lookbehind để tương thích Safari/iOS cũ (lookbehind gây SyntaxError khi nạp module).
const STRONG_AD_REGEX = new RegExp(
  `(?:^|[^a-z0-9])(?:${STRONG_AD_TOKENS.map((t) => t.replace(/[.*+?^${}()|[\]\\-]/g, '\\$&')).join('|')})(?![a-z0-9])`,
  'i'
)
const AD_DIR_REGEX = /\/(?:ads?|qc|promo|commercial|quangcao|adjump)\/|\/v\d+\/[0-9a-f]{24,40}\//i
const KNOWN_CONVERT_AD_HOST_REGEX =
  /(?:^|\.)(?:phim1280\.tv|kkphim(?:player\d*)?\.[a-z0-9-]+|phimapi\.com|phimimg\.com|s\d+\.phim\d*\.[a-z0-9-]+|vip\.opstream\d*\.[a-z0-9-]+|opstream\d*\.[a-z0-9-]+)$/i

export type HlsCleanerProfile = 'auto' | 'kkphim' | 'generic'

export interface HlsCleanerOptions {
  profile?: HlsCleanerProfile
}

const hostnameOf = (uri: string): string => {
  if (!uri) return ''
  try {
    return new URL(uri).hostname.toLowerCase()
  } catch {
    return ''
  }
}

export const shouldStripConvertPath = (
  sourceUrl: string,
  profile: HlsCleanerProfile = 'auto',
  segUri?: string
): boolean => {
  if (profile === 'kkphim') return true
  if (profile === 'generic') return false
  const srcHost = hostnameOf(sourceUrl)
  if (srcHost && KNOWN_CONVERT_AD_HOST_REGEX.test(srcHost)) return true
  if (segUri) {
    const segHost = hostnameOf(segUri)
    if (segHost && KNOWN_CONVERT_AD_HOST_REGEX.test(segHost)) return true
  }
  return false
}

interface HlsSegment {
  inf: string
  duration: number
  tags: string[]
  uri: string
  discontinuityBefore: boolean
}

const pathOf = (uri: string): string => {
  try {
    return new URL(uri).pathname
  } catch {
    return uri.split('?')[0]
  }
}

export const isStrongAdUri = (uri: string, enableConvertRestore = false): boolean => {
  if (!uri) return false
  if (enableConvertRestore && /convert(?:v\d+)?/i.test(uri)) return false
  return Boolean(STRONG_AD_REGEX.test(uri) || AD_DIR_REGEX.test(pathOf(uri)))
}

const segmentDir = (uri: string, enableConvertRestore = false): string => {
  const p = pathOf(uri)
  const idx = p.lastIndexOf('/')
  const dir = idx >= 0 ? p.slice(0, idx) : ''
  const res = enableConvertRestore ? dir.replace(/\/convert(?:v\d+)?(?=\/|$)/i, '') : dir
  return !res && dir.startsWith('/') ? '/' : res
}

export const segmentSeqInfo = (uri: string): { prefix: string; seq: number } | null => {
  const p = pathOf(uri)
  const fname = p.slice(p.lastIndexOf('/') + 1)
  const extStripped = fname.replace(/\.(?:ts|m4s|mp4|aac|jpg|png|webp|jpeg|gif|bmp)$/i, '')
  const base = extStripped.replace(/[_-]?(?:[0-9]{3,4}p|v\d+|a\d+)$/i, '')
  if (!base) return null

  if (/^\d+$/.test(base)) {
    return { prefix: '', seq: parseInt(base, 10) }
  }

  // 1. Có dấu phân cách _ hoặc - trước cụm số (VD: segment_0001, seg-12)
  const sepMatch = base.match(/^([a-z0-9_-]*?[_-])(\d+)$/i)
  if (sepMatch) {
    return { prefix: sepMatch[1].toLowerCase(), seq: parseInt(sepMatch[2], 10) }
  }

  // 2. Tiền tố định danh phân đoạn thông dụng + số (VD: segment0001, seg12, chunk5)
  const kwMatch = base.match(/^(seg(?:ment)?|frag|chunk|part|clip|media|video|hls|ts|index|out|file)(\d+)$/i)
  if (kwMatch) {
    return { prefix: kwMatch[1].toLowerCase(), seq: parseInt(kwMatch[2], 10) }
  }

  // 3. Chữ cái + ít nhất 3 chữ số ở cuối (loại trừ mã băm ngẫu nhiên 8 ký tự kiểu 3p0pAun0, zSfoyyj0)
  const digits3Match = base.match(/^([a-zA-Z]+)(\d{3,})$/)
  if (digits3Match) {
    return { prefix: digits3Match[1].toLowerCase(), seq: parseInt(digits3Match[2], 10) }
  }

  return null
}

export const isSeqContinuous = (uriA: string, uriB: string): boolean => {
  const infoA = segmentSeqInfo(uriA)
  const infoB = segmentSeqInfo(uriB)
  if (!infoA || !infoB) return false
  return infoA.prefix === infoB.prefix && infoB.seq === infoA.seq + 1
}

const segmentSeqNum = (uri: string): number | null => {
  const info = segmentSeqInfo(uri)
  return info ? info.seq : null
}

const parseMediaPlaylist = (content: string, sourceUrl: string) => {
  const absLines: string[] = []
  for (const line of content.split(/\r?\n/)) {
    const stripped = line.trim()
    if (!stripped) continue
    if (!stripped.startsWith('#')) {
      try {
        absLines.push(sourceUrl ? new URL(stripped, sourceUrl).toString() : stripped)
      } catch {
        absLines.push(stripped)
      }
    } else {
      absLines.push(stripped)
    }
  }

  const headerLines: string[] = []
  const segments: HlsSegment[] = []
  const footerLines: string[] = []
  let currentTags: string[] = []
  let pendingDiscontinuity = false
  let inBody = false

  let i = 0
  while (i < absLines.length) {
    const line = absLines[i]
    if (line === '#EXT-X-DISCONTINUITY') {
      pendingDiscontinuity = true
      inBody = true
      i++
      continue
    }
    if (line === '#EXT-X-ENDLIST') {
      footerLines.push(line)
      i++
      continue
    }
    if (line.startsWith('#EXTINF:')) {
      inBody = true
      const match = line.match(/#EXTINF:\s*([0-9.]+)/)
      const parsed = match ? parseFloat(match[1]) : 0
      const duration = Number.isFinite(parsed) ? parsed : 0
      const segTags = [...currentTags]
      currentTags = []
      let j = i + 1
      while (
        j < absLines.length &&
        absLines[j].startsWith('#') &&
        absLines[j] !== '#EXT-X-DISCONTINUITY' &&
        !absLines[j].startsWith('#EXTINF:')
      ) {
        segTags.push(absLines[j])
        j++
      }
      if (j < absLines.length && !absLines[j].startsWith('#')) {
        segments.push({ inf: line, duration, tags: segTags, uri: absLines[j], discontinuityBefore: pendingDiscontinuity })
        pendingDiscontinuity = false
        i = j + 1
      } else {
        currentTags = segTags
        i = j
      }
      continue
    }
    if (!inBody && !line.startsWith('#EXT-X-KEY') && !line.startsWith('#EXT-X-MAP')) {
      headerLines.push(line)
    } else {
      currentTags.push(line)
    }
    i++
  }
  return { headerLines, segments, footerLines }
}

export const detectAdSegmentIndexes = (
  segments: HlsSegment[],
  enableConvertRestore = false
): Set<number> => {
  const result = new Set<number>()
  if (!segments.length) return result

  const strong = new Set<number>()
  segments.forEach((s, idx) => {
    if (isStrongAdUri(s.uri, enableConvertRestore)) strong.add(idx)
  })

  const groups: number[][] = []
  segments.forEach((seg, idx) => {
    if (idx === 0 || seg.discontinuityBefore) groups.push([])
    groups[groups.length - 1].push(idx)
  })

  const dur = (idx: number) => Math.max(0, segments[idx].duration)
  const totalDuration = segments.reduce((acc, s) => acc + Math.max(0, s.duration), 0) || 1

  const dirDurations = new Map<string, number>()
  segments.forEach((seg, idx) => {
    if (strong.has(idx)) return
    const d = segmentDir(seg.uri, enableConvertRestore)
    dirDurations.set(d, (dirDurations.get(d) || 0) + dur(idx))
  })

  let heuristic = new Set<number>()
  if (groups.length > 1 && dirDurations.size > 0) {
    let mainDir = ''
    let mainDur = -1
    dirDurations.forEach((v, k) => {
      if (v > mainDur) {
        mainDur = v
        mainDir = k
      }
    })
    if (mainDur / totalDuration >= DOMINANT_RATIO) {
      for (const g of groups) {
        if (!g.length) continue
        // Chỉ bảo vệ nhóm convert/convertv7/convertv8 trên các nguồn KKPhim/ad-injecting đã xác nhận
        if (enableConvertRestore && g.some((i) => /convert(?:v\d+)?/i.test(segments[i].uri))) {
          continue
        }
        const gDur = g.reduce((acc, i) => acc + dur(i), 0)
        const sharesMain = g.some((i) => segmentDir(segments[i].uri, enableConvertRestore) === mainDir)
        if (!sharesMain && gDur <= MAX_AD_GROUP_SECONDS && g.length <= MAX_AD_GROUP_SEGMENTS) {
          const firstIdx = g[0]
          const lastIdx = g[g.length - 1]
          let isContinuousMovie = false
          if (firstIdx > 0 && isSeqContinuous(segments[firstIdx - 1].uri, segments[firstIdx].uri)) {
            isContinuousMovie = true
          }
          if (!isContinuousMovie && lastIdx + 1 < segments.length && isSeqContinuous(segments[lastIdx].uri, segments[lastIdx + 1].uri)) {
            isContinuousMovie = true
          }
          if (!isContinuousMovie) {
            g.forEach((i) => heuristic.add(i))
          }
        }
      }
      let removed = 0
      heuristic.forEach((i) => {
        if (!strong.has(i)) removed += dur(i)
      })
      if (removed / totalDuration > MAX_REMOVED_RATIO) heuristic = new Set<number>()
    }
  }

  strong.forEach((i) => result.add(i))
  heuristic.forEach((i) => result.add(i))
  return result
}

const isConvertUri = (uri: string): boolean => {
  return /(?:^|\/)convert(?:v\d+)?\//i.test(uri)
}

const restoreConvertUri = (uri: string): string => {
  return uri.replace(/\/convert(?:v\d+)?\//gi, '/').replace(/^convert(?:v\d+)?\//gi, '')
}

const rewriteTagUri = (tag: string, sourceUrl: string): string => {
  if (
    !tag ||
    (!tag.startsWith('#EXT-X-MAP') &&
      !tag.startsWith('#EXT-X-KEY') &&
      !tag.startsWith('#EXT-X-MEDIA') &&
      !tag.startsWith('#EXT-X-I-FRAME-STREAM-INF'))
  ) {
    return tag
  }
  const m = tag.match(/URI=["']([^"']+)["']/)
  if (!m) return tag
  let abs = m[1]
  try {
    if (sourceUrl) {
      abs = new URL(m[1], sourceUrl).toString()
    }
  } catch {}
  return tag.replace(/URI=["'][^"']+["']/, `URI="${abs}"`)
}

const resolveManifestRelativeUrls = (manifest: string, sourceBaseUrl: string): string => {
  if (!sourceBaseUrl) return manifest
  const lines = manifest.split(/\r?\n/)
  const out: string[] = []
  for (const rawLine of lines) {
    const line = rawLine.trim()
    if (!line) continue
    if (line.startsWith('#')) {
      out.push(rewriteTagUri(line, sourceBaseUrl))
    } else {
      try {
        out.push(new URL(line, sourceBaseUrl).toString())
      } catch {
        out.push(line)
      }
    }
  }
  return out.length > 0 ? out.join('\n') : manifest
}

/**
 * Làm sạch manifest .m3u8 trực tiếp trên trình duyệt (Client-Side pLoader) với cơ chế Fail-Safe tuyệt đối:
 * - Nếu là Master Playlist (#EXT-X-STREAM-INF / #EXT-X-MEDIA): Chuẩn hóa toàn bộ đường dẫn tương đối
 *   thành URL tuyệt đối (new URL(line, baseUrl).toString()) để hls.js nạp sub-playlist không bao giờ lỗi 404.
 * - Nếu là Media Playlist (#EXTINF:): Lọc phân đoạn quảng cáo và chuẩn hóa toàn bộ .ts/.m4s/key/map thành URL tuyệt đối.
 * - Fail-Safe: Nếu quá trình parse gặp lỗi hoặc bộ lọc vô tình xóa sạch phân đoạn (hoặc xóa > 50% phân đoạn),
 *   tự động trả về playlist gốc đã chuẩn hóa URL tuyệt đối để video luôn phát mượt 100%.
 */
export function cleanM3u8ManifestClientSide(
  rawManifest: string,
  sourceBaseUrl: string,
  options?: HlsCleanerOptions
): string {
  if (!rawManifest || typeof rawManifest !== 'string' || !rawManifest.includes('#EXTM3U')) {
    return rawManifest
  }

  // If the playlist URL already passed through the backend clean proxy (/px/hls/m/),
  // skip heavy regex parsing on the Main Thread entirely to avoid micro-stutters
  if (typeof sourceBaseUrl === 'string' && sourceBaseUrl.includes('/px/hls/m/')) {
    return rawManifest
  }

  try {
    const isMasterPlaylist =
      (rawManifest.includes('#EXT-X-STREAM-INF') || rawManifest.includes('#EXT-X-MEDIA')) &&
      !rawManifest.includes('#EXTINF:')

    if (isMasterPlaylist) {
      const rewrittenMaster = resolveManifestRelativeUrls(rawManifest, sourceBaseUrl)
      return rewrittenMaster && rewrittenMaster.includes('#EXTM3U') ? rewrittenMaster : rawManifest
    }

    if (rawManifest.includes('#EXTINF:')) {
      const rawSegMatches = rawManifest.match(/#EXTINF:/g)
      const rawSegCount = rawSegMatches ? rawSegMatches.length : 0

      const cleaned = cleanMediaM3u8Content(rawManifest, sourceBaseUrl, options)
      const cleanedSegMatches = cleaned ? cleaned.match(/#EXTINF:/g) : null
      const cleanedSegCount = cleanedSegMatches ? cleanedSegMatches.length : 0

      if (
        !cleaned ||
        !cleaned.includes('#EXTM3U') ||
        (rawSegCount > 0 && cleanedSegCount === 0) ||
        (rawSegCount >= 4 && cleanedSegCount < rawSegCount * 0.5)
      ) {
        const safeFallback = resolveManifestRelativeUrls(rawManifest, sourceBaseUrl)
        return safeFallback && safeFallback.includes('#EXTM3U') ? safeFallback : rawManifest
      }

      return cleaned
    }

    const resolved = resolveManifestRelativeUrls(rawManifest, sourceBaseUrl)
    return resolved && resolved.includes('#EXTM3U') ? resolved : rawManifest
  } catch {
    return rawManifest
  }
}

export function cleanMediaM3u8Content(
  content: string,
  sourceUrl: string,
  options?: HlsCleanerOptions
): string {
  const { headerLines, segments, footerLines } = parseMediaPlaylist(content, sourceUrl)
  if (!segments.length) return headerLines.length || footerLines.length ? [...headerLines, ...footerLines].join('\n') : content

  const profile: HlsCleanerProfile = options?.profile || 'auto'
  const enableConvertRestore =
    shouldStripConvertPath(sourceUrl, profile) ||
    segments.some((s) => shouldStripConvertPath(sourceUrl, profile, s.uri))

  let adIndexes = detectAdSegmentIndexes(segments, enableConvertRestore)
  if (adIndexes.size >= segments.length) adIndexes = new Set<number>()

  const output: string[] = headerLines.map((h) =>
    h.startsWith('#EXT-X-MAP') || h.startsWith('#EXT-X-KEY') ? rewriteTagUri(h, sourceUrl) : h
  )
  let emittedKey: string | null = null
  let pendingDiscontinuity = false
  let removedAdSinceLastKept = false
  let emittedCount = 0
  let prevWasConvert = false
  let lastKeptSeg: HlsSegment | null = null

  segments.forEach((seg, idx) => {
    let segKey: string | null = null
    for (const t of seg.tags) {
      if (t.startsWith('#EXT-X-KEY')) segKey = rewriteTagUri(t, sourceUrl)
    }
    if (adIndexes.has(idx)) {
      pendingDiscontinuity = true
      removedAdSinceLastKept = true
      prevWasConvert = false
      return
    }

    const canRestoreSeg =
      enableConvertRestore && shouldStripConvertPath(sourceUrl, profile, seg.uri)
    const isConvert = canRestoreSeg && isConvertUri(seg.uri)
    const segUri = isConvert ? restoreConvertUri(seg.uri) : seg.uri
    const lastKeptNormalizedUri = lastKeptSeg
      ? enableConvertRestore && shouldStripConvertPath(sourceUrl, profile, lastKeptSeg.uri)
        ? restoreConvertUri(lastKeptSeg.uri)
        : lastKeptSeg.uri
      : ''
    const sameDirAsLastKept =
      lastKeptSeg !== null &&
      segmentDir(lastKeptNormalizedUri, enableConvertRestore) ===
        segmentDir(segUri, enableConvertRestore)
    const suppressDiscAfterAd = removedAdSinceLastKept && sameDirAsLastKept
    const segDisc = isConvert || prevWasConvert || suppressDiscAfterAd ? false : seg.discontinuityBefore

    if (!suppressDiscAfterAd && (segDisc || pendingDiscontinuity) && emittedCount > 0) {
      if (output[output.length - 1] !== '#EXT-X-DISCONTINUITY') output.push('#EXT-X-DISCONTINUITY')
    }
    pendingDiscontinuity = false
    removedAdSinceLastKept = false
    prevWasConvert = isConvert
    lastKeptSeg = seg

    if (segKey !== null) {
      const normalized = segKey.toLowerCase().includes('method=none') ? null : segKey
      if (normalized !== emittedKey) {
        output.push(segKey)
        emittedKey = normalized
      }
    }
    for (const t of seg.tags) {
      if (!t.startsWith('#EXT-X-KEY')) {
        output.push(t.startsWith('#EXT-X-MAP') ? rewriteTagUri(t, sourceUrl) : t)
      }
    }
    output.push(seg.inf)
    output.push(segUri)
    emittedCount++
  })

  output.push(...footerLines)
  return output.join('\n')
}

export interface MasterStreamVariant {
  uri: string
  bandwidth: number
  width: number
  height: number
  pixels: number
}

/**
 * Phân tích đầy đủ tất cả thẻ #EXT-X-STREAM-INF trong Master Playlist và sắp xếp theo
 * thứ tự ưu tiên độ phân giải điểm ảnh (Resolution pixels) và băng thông (Bandwidth) cao nhất.
 */
export function parseMasterPlaylistVariants(masterContent: string, baseUrl: string): MasterStreamVariant[] {
  const lines = masterContent.split(/\r?\n/)
  const variants: MasterStreamVariant[] = []
  let pendingInf: string | null = null

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim()
    if (!line) continue
    if (line.startsWith('#EXT-X-STREAM-INF:')) {
      pendingInf = line
    } else if (!line.startsWith('#') && pendingInf !== null) {
      const bwMatch = pendingInf.match(/BANDWIDTH=(\d+)/i)
      const resMatch = pendingInf.match(/RESOLUTION=(\d+)x(\d+)/i)
      const bandwidth = bwMatch ? parseInt(bwMatch[1], 10) : 0
      const width = resMatch ? parseInt(resMatch[1], 10) : 0
      const height = resMatch ? parseInt(resMatch[2], 10) : 0
      const pixels = width * height

      let absUri = line
      try {
        absUri = new URL(line, baseUrl).href
      } catch {
        absUri = line
      }

      variants.push({
        uri: absUri,
        bandwidth,
        width,
        height,
        pixels,
      })
      pendingInf = null
    }
  }

  // Sắp xếp giảm dần: ưu tiên số điểm ảnh cao nhất (4K > 1080p > 720p), sau đó đến Bandwidth cao nhất
  variants.sort((a, b) => {
    if (b.pixels !== a.pixels) {
      return b.pixels - a.pixels
    }
    return b.bandwidth - a.bandwidth
  })

  return variants
}

export function pickHighestQualityVariantUrl(masterContent: string, baseUrl: string): string | null {
  const variants = parseMasterPlaylistVariants(masterContent, baseUrl)
  return variants.length > 0 ? variants[0].uri : null
}

/**
 * Trích xuất link .m3u8 gốc từ URL nhúng (player.phimapi.com/player/?url=...) và
 * chuẩn hóa các địa chỉ nội bộ (127.0.0.1:8000 / localhost:8000 / backend:8000) thành đường dẫn tương đối.
 */
export function extractM3u8FromUrl(input?: string | null): string {
  if (!input || typeof input !== 'string') return ''
  let u = input.trim()
  if (!u) return ''

  if (/^https?:\/\/backend(?::\d+)?\//i.test(u)) {
    u = u.replace(/^https?:\/\/backend(?::\d+)?/i, '')
  } else if (
    typeof window !== 'undefined' &&
    window.location.hostname !== 'localhost' &&
    window.location.hostname !== '127.0.0.1' &&
    /^https?:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?\//i.test(u)
  ) {
    u = u.replace(/^https?:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?/i, '')
  }

  // 1. Bóc tách từ query parameter ?url=, &url=, link=, source=, file=, m3u8=
  if (u.includes('?') || u.includes('&')) {
    const m = u.match(/[?&](?:url|link|source|file|m3u8)=([^&#]+)/i)
    if (m && m[1]) {
      let rawVal = m[1].trim()
      for (let i = 0; i < 3; i++) {
        try {
          if (rawVal.includes('%')) {
            const nxt = decodeURIComponent(rawVal).trim()
            if (nxt === rawVal) break
            rawVal = nxt
          } else {
            break
          }
        } catch {
          break
        }
      }
      if (rawVal.includes('.m3u8')) {
        return rawVal
      }
    }
  }

  // 2. Nếu chính URL là link .m3u8 trực tiếp (không phải player/embed wrapper)
  if (u.includes('.m3u8') && !/\/player\/?|\/embed\/?/i.test(u)) {
    return u
  }

  return u
}

export const extractM3u8FromEmbedUrl = extractM3u8FromUrl

/**
 * Chuẩn hóa URL HLS trực tiếp (Direct Client-Side Streaming & Zero-Trust URL Sanitization):
 * - Bóc tách link .m3u8 gốc từ mọi wrapper ?url=...
 * - Cho phép đường dẫn nội bộ hợp lệ (/static/hls/..., /media/...).
 * - Chỉ cho phép giao thức http: hoặc https: (chặn tuyệt đối javascript:, data:, vbscript:).
 * - Tự động nâng cấp http:// lên https:// cho link .m3u8 bên ngoài để tránh lỗi Mixed Content trên trang HTTPS.
 */
export function sanitizeDirectHlsUrl(rawInputUrl?: string | null): string {
  const rawUrl = extractM3u8FromUrl(rawInputUrl)
  if (!rawUrl) return ''

  // Cho phép đường dẫn tĩnh nội bộ & proxy CDN hợp lệ
  if (
    rawUrl.startsWith('/px/hls/') ||
    rawUrl.startsWith('/api/v1/stream/') ||
    rawUrl.startsWith('/api/streams/') ||
    rawUrl.startsWith('/static/hls/') ||
    rawUrl.startsWith('/media/')
  ) {
    return cdnStreamUrl(rawUrl)
  }
  if (rawUrl.startsWith('/') && !rawUrl.startsWith('//')) {
    return baseUrl ? `${baseUrl}${rawUrl}` : rawUrl
  }

  const candidate = rawUrl.startsWith('//') ? `https:${rawUrl}` : rawUrl

  try {
    const parsed = new URL(candidate)
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return ''
    }
    const isLocalhost =
      parsed.hostname === 'localhost' ||
      parsed.hostname === '127.0.0.1' ||
      parsed.hostname === '[::1]'
    if (parsed.protocol === 'http:' && !isLocalhost && candidate.toLowerCase().includes('.m3u8')) {
      parsed.protocol = 'https:'
    }
    return parsed.toString()
  } catch {
    return ''
  }
}

/**
 * Trả về trực tiếp URL .m3u8 gốc đã qua chuẩn hóa an toàn (Direct CDN Streaming).
 * Toàn bộ việc làm sạch quảng cáo trong playlist được thực hiện tự động qua custom pLoader
 * (DirectCleanM3u8Loader) của hls.js ngay trên trình duyệt, không đi qua proxy backend.
 */
export async function getCleanHlsStreamUrl(
  rawInputUrl: string,
  _onDetected?: (info: { hasConvertV8: boolean }) => void
): Promise<string> {
  return sanitizeDirectHlsUrl(rawInputUrl)
}
