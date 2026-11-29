/**
 * Chuẩn hóa chuỗi Unicode về dạng tổ hợp chuẩn (NFC) để tránh lỗi tách dấu tiếng Việt
 * (ví dụ "Phâ ̀ n 2" do chuỗi NFD kết hợp font/letter-spacing).
 */
export function normalizeText(str?: string | null): string {
    if (typeof str !== 'string') return ''
    return typeof str.normalize === 'function' ? str.normalize('NFC') : str
}

const UNSAFE_CTA_SCHEME_REGEX = /^(?:javascript|data|vbscript|file|blob):/i
const UNSAFE_CTA_CHARS_REGEX = /[<>"'`\s\\]/

/**
 * Làm sạch đường dẫn CTA của Hero Banner:
 * - Cho phép đường dẫn nội bộ an toàn bắt đầu bằng `/` (không phải `//`, `/\` hoặc chứa `..`).
 * - Cho phép URL đầy đủ `http://` hoặc `https://`.
 * - Chặn tuyệt đối `javascript:`, `data:`, `vbscript:`, `file:`, `blob:`, ký tự XSS/whitespace/backslash và các scheme không hợp lệ.
 * - Trả về `fallback` nếu chuỗi rỗng hoặc không hợp lệ.
 */
export function sanitizeBannerCtaLink(
    raw?: string | null,
    fallback = '/phimhay'
): string {
    if (typeof raw !== 'string') return fallback
    const trimmed = raw.trim()
    if (!trimmed) return fallback

    // Chặn ký tự điều khiển (CR/LF/NUL/tab ẩn) có thể dùng để vượt kiểm tra scheme
    if (/[\u0000-\u001F\u007F]/.test(trimmed)) {
        return fallback
    }

    // Chặn ký tự XSS, khoảng trắng, backslash và path traversal
    if (UNSAFE_CTA_CHARS_REGEX.test(trimmed) || trimmed.includes('..')) {
        return fallback
    }

    // Chặn trực tiếp các URI scheme nguy hiểm (kể cả có khoảng trắng xen giữa)
    const compact = trimmed.replace(/\s+/g, '')
    if (UNSAFE_CTA_SCHEME_REGEX.test(compact)) {
        return fallback
    }

    // Cho phép đường dẫn nội bộ an toàn bắt đầu bằng `/` (từ chối protocol-relative `//`, `/\` hoặc `..` sau decode)
    if (trimmed.startsWith('/')) {
        if (trimmed.startsWith('//') || trimmed.startsWith('/\\')) {
            return fallback
        }
        try {
            if (decodeURIComponent(trimmed).includes('..')) {
                return fallback
            }
        } catch {
            return fallback
        }
        return trimmed
    }

    // Cho phép URL ngoài hợp lệ với giao thức http:// hoặc https://
    try {
        const parsed = new URL(trimmed)
        if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
            return parsed.href
        }
    } catch {
        return fallback
    }

    return fallback
}
