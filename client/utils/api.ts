// Standard native fetch wrapper for Enterprise Admin & Client APIs with JWT Admin Auth & Production URL rewriting
const INTERNAL_HOST_RE = /^https?:\/\/(?:127\.0\.0\.1|localhost|0\.0\.0\.0|backend)(?::\d+)?/i

function resolveApiUrl(url: string): string {
  if (typeof window !== 'undefined') {
    // In browser: Strip hardcoded internal/localhost origins so calls go through current origin proxy
    if (INTERNAL_HOST_RE.test(url)) {
      return url.replace(INTERNAL_HOST_RE, '') || '/'
    }
    // Only rewrite same-host http->relative when on https (never strip external host origins)
    if (/^http:\/\//i.test(url) && window.location.protocol === 'https:') {
      try {
        const parsed = new URL(url)
        const currentHost = (window.location.hostname || '').toLowerCase()
        if (parsed.hostname.toLowerCase() === currentHost) {
          return `${parsed.pathname}${parsed.search}${parsed.hash}`
        }
      } catch {}
    }
    return url
  }
  // On SSR (Node.js):
  const serverBase = process.env.INTERNAL_API_URL || process.env.BASE_URL || 'http://127.0.0.1:8000'
  if (INTERNAL_HOST_RE.test(url)) {
    return url.replace(INTERNAL_HOST_RE, serverBase.replace(/\/+$/, ''))
  }
  if (url.startsWith('/')) {
    return `${serverBase.replace(/\/+$/, '')}${url}`
  }
  return url
}

async function parseResponseBody(res: Response): Promise<any> {
  if (res.status === 204 || res.status === 205) return null
  const text = await res.text()
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch {
    return text
  }
}

async function parseErrorBody(res: Response, fallbackMsg: string): Promise<Record<string, any>> {
  const parsed = await parseResponseBody(res).catch(() => null)
  if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
    return { ...parsed, status: res.status }
  }
  return {
    detail: (typeof parsed === 'string' && parsed.trim()) || res.statusText || fallbackMsg,
    status: res.status,
  }
}

function getAuthHeaders(includeJson = false): Record<string, string> {
  const headers: Record<string, string> = {}
  if (includeJson) {
    headers['Content-Type'] = 'application/json'
  }
  if (typeof window !== 'undefined') {
    const adminToken = localStorage.getItem('meophim_admin_token')
    if (adminToken && adminToken.trim()) {
      headers['Authorization'] = `Bearer ${adminToken.trim()}`
    } else {
      try {
        const rawUser = localStorage.getItem('userInfo')
        if (rawUser) {
          const parsed = JSON.parse(rawUser)
          if (parsed?.token) {
            headers['Authorization'] = `Bearer ${parsed.token}`
          }
        }
      } catch (e) {}
    }
  } else {
    // SSR (Node.js): Tự động đính kèm X-Internal-Proxy-Secret để bypass 600 req/min (10 req/s) bottleneck
    const internalSecret =
      process.env.INTERNAL_SYNC_SECRET ||
      process.env.REVALIDATE_SECRET ||
      process.env.INTERNAL_PROXY_SECRET ||
      ''
    if (internalSecret) {
      headers['X-Internal-Proxy-Secret'] = internalSecret
    }
  }
  return headers
}

/**
 * Trả về headers dành riêng cho SSR / Server-side fetch calls đến Backend.
 * Tự động gắn X-Internal-Proxy-Secret và chuyển tiếp X-Forwarded-For / X-Client-IP từ request của client.
 */
export function getInternalProxyHeaders(req?: any): Record<string, string> {
  const headers: Record<string, string> = {}
  if (typeof window === 'undefined') {
    const internalSecret =
      process.env.INTERNAL_SYNC_SECRET ||
      process.env.REVALIDATE_SECRET ||
      process.env.INTERNAL_PROXY_SECRET ||
      ''
    if (internalSecret) {
      headers['X-Internal-Proxy-Secret'] = internalSecret
    }
    if (req) {
      const rawXff = req.headers?.['x-forwarded-for']
      const forwardedFor = Array.isArray(rawXff)
        ? rawXff.join(', ')
        : (rawXff as string) || req.socket?.remoteAddress || ''
      if (forwardedFor) {
        headers['X-Forwarded-For'] = forwardedFor
      }
      const rawClientIp = req.headers?.['x-client-ip'] || req.headers?.['cf-connecting-ip']
      const clientIp =
        (Array.isArray(rawClientIp) ? rawClientIp[0] : (rawClientIp as string)) ||
        (forwardedFor ? forwardedFor.split(',')[0].trim() : '')
      if (clientIp) {
        headers['X-Client-IP'] = clientIp
      }
    }
  }
  return headers
}

// Mutex & Auto Refresh Token Handler for Admin Suite
let isRefreshing = false
let refreshPromise: Promise<string | null> | null = null

async function requestTokenRefresh(): Promise<string | null> {
  if (typeof window === 'undefined') return null

  // Mutex: If a refresh is already underway, wait on the active promise
  if (isRefreshing && refreshPromise) {
    return refreshPromise
  }

  isRefreshing = true
  refreshPromise = (async () => {
    try {
      const refreshToken = localStorage.getItem('meophim_admin_refresh_token') || ''
      const refreshPayload: Record<string, any> = {}
      if (refreshToken) {
        refreshPayload.refresh = refreshToken
      }

      const refreshRes = await fetch(resolveApiUrl('/api/admin-suite/auth/refresh/'), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(refreshPayload),
        credentials: 'include',
      })

      if (!refreshRes.ok) {
        throw new Error(`Refresh failed with status ${refreshRes.status}`)
      }

      const resData = await parseResponseBody(refreshRes)
      const newToken = resData?.token || resData?.access || resData?.access_token
      if (!newToken) {
        throw new Error('Refresh response missing token')
      }

      localStorage.setItem('meophim_admin_token', newToken)
      const newRefreshToken = resData?.refresh || resData?.refresh_token
      if (newRefreshToken) {
        localStorage.setItem('meophim_admin_refresh_token', newRefreshToken)
      }

      return newToken as string
    } catch (err) {
      localStorage.removeItem('meophim_admin_token')
      localStorage.removeItem('meophim_admin_refresh_token')
      if (typeof window !== 'undefined') {
        window.dispatchEvent(
          new CustomEvent('admin_session_expired', {
            detail: { message: 'Phiên làm việc quản trị đã hết hạn, vui lòng đăng nhập lại.' },
          })
        )
      }
      return null
    } finally {
      isRefreshing = false
      refreshPromise = null
    }
  })()

  return refreshPromise
}

interface FetchOptions {
  method?: string
  headers?: Record<string, string>
  body?: any
  isJson?: boolean
}

async function fetchWithAutoRefresh(
  url: string,
  options: FetchOptions = {},
  isRetry = false
): Promise<Response> {
  const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData
  const resolvedUrl = resolveApiUrl(url)
  const authHeaders = getAuthHeaders(options.isJson && !isFormData)
  const headers: Record<string, string> = {
    ...authHeaders,
    ...(options.headers || {}),
  }
  if (isFormData && headers['Content-Type']) {
    delete headers['Content-Type']
  }
  if (typeof window === 'undefined') {
    const internalSecret =
      process.env.INTERNAL_SYNC_SECRET ||
      process.env.REVALIDATE_SECRET ||
      process.env.INTERNAL_PROXY_SECRET ||
      ''
    if (internalSecret && !headers['X-Internal-Proxy-Secret']) {
      headers['X-Internal-Proxy-Secret'] = internalSecret
    }
  }

  let requestBody: any = undefined
  if (options.body !== undefined) {
    if (isFormData || typeof options.body === 'string') {
      requestBody = options.body
    } else {
      requestBody = JSON.stringify(options.body)
    }
  }

  const res = await fetch(resolvedUrl, {
    method: options.method || 'GET',
    headers,
    body: requestBody,
    credentials: 'include',
  })

  // Check 401 and auto refresh token if possible (HttpOnly refresh cookies are invisible to document.cookie)
  const isAuthEndpoint =
    url.includes('/api/admin-suite/auth/refresh/') ||
    url.includes('/api/admin-suite/auth/login/') ||
    url.includes('/api/admin/auth/refresh/') ||
    url.includes('/api/admin/auth/login/') ||
    url.includes('/api/users/login/') ||
    url.includes('/api/users/token/refresh/') ||
    url.includes('/api/auth/login/')

  if (res.status === 401 && !isRetry && !isAuthEndpoint && typeof window !== 'undefined') {
    const newToken = await requestTokenRefresh()
    if (newToken) {
      // Automatically retry original request once with refreshed token / HttpOnly cookie
      return fetchWithAutoRefresh(url, options, true)
    }
  }

  return res
}

export const api = {
  get: async (url: string, config?: { headers?: Record<string, string> }) => {
    try {
      const res = await fetchWithAutoRefresh(url, {
        method: 'GET',
        headers: config?.headers,
        isJson: false,
      })
      if (!res.ok) {
        throw await parseErrorBody(res, 'Lỗi phản hồi máy chủ')
      }
      const data = await parseResponseBody(res)
      return { data }
    } catch (e: any) {
      if (e?.status) throw e
      throw { detail: e?.message || 'Không thể kết nối đến máy chủ Backend!', status: 0 }
    }
  },

  post: async (url: string, body?: any, config?: { headers?: Record<string, string> }) => {
    try {
      const res = await fetchWithAutoRefresh(url, {
        method: 'POST',
        headers: config?.headers,
        body,
        isJson: true,
      })
      if (!res.ok) {
        throw await parseErrorBody(res, 'Lỗi phản hồi máy chủ')
      }
      const data = await parseResponseBody(res)
      return { data }
    } catch (e: any) {
      if (e?.status) throw e
      throw { detail: e?.message || 'Không thể kết nối đến máy chủ Backend!', status: 0 }
    }
  },

  put: async (url: string, body?: any, config?: { headers?: Record<string, string> }) => {
    try {
      const res = await fetchWithAutoRefresh(url, {
        method: 'PUT',
        headers: config?.headers,
        body,
        isJson: true,
      })
      if (!res.ok) {
        throw await parseErrorBody(res, 'Lỗi phản hồi máy chủ')
      }
      const data = await parseResponseBody(res)
      return { data }
    } catch (e: any) {
      if (e?.status) throw e
      throw { detail: e?.message || 'Không thể kết nối đến máy chủ Backend!', status: 0 }
    }
  },

  delete: async (url: string, body?: any, config?: { headers?: Record<string, string> }) => {
    try {
      const res = await fetchWithAutoRefresh(url, {
        method: 'DELETE',
        headers: config?.headers,
        body,
        isJson: body !== undefined,
      })
      if (!res.ok) {
        throw await parseErrorBody(res, 'Lỗi phản hồi máy chủ')
      }
      const data = (await parseResponseBody(res)) ?? { detail: 'Success' }
      return { data }
    } catch (e: any) {
      if (e?.status) throw e
      throw { detail: e?.message || 'Không thể kết nối đến máy chủ Backend!', status: 0 }
    }
  },

  patch: async (url: string, body?: any, config?: { headers?: Record<string, string> }) => {
    try {
      const res = await fetchWithAutoRefresh(url, {
        method: 'PATCH',
        headers: config?.headers,
        body,
        isJson: true,
      })
      if (!res.ok) {
        throw await parseErrorBody(res, 'Lỗi phản hồi máy chủ')
      }
      const data = (await parseResponseBody(res)) ?? { detail: 'Success' }
      return { data }
    } catch (e: any) {
      if (e?.status) throw e
      throw { detail: e?.message || 'Không thể kết nối đến máy chủ Backend!', status: 0 }
    }
  },

  download: async (url: string, config?: { headers?: Record<string, string> }) => {
    try {
      const res = await fetchWithAutoRefresh(url, {
        method: 'GET',
        headers: config?.headers,
        isJson: false,
      })
      if (!res.ok) {
        throw await parseErrorBody(res, 'Lỗi tải tệp tin')
      }
      return await res.blob()
    } catch (e: any) {
      if (e?.status) throw e
      throw { detail: e?.message || 'Không thể kết nối đến máy chủ Backend!', status: 0 }
    }
  },
}

const GENERIC_ERROR_MESSAGES = new Set([
  'undefined',
  'null',
  'error',
  'network error',
  'failed to fetch',
  'internal server error',
  'bad request',
])

const IGNORED_ERROR_KEYS = new Set([
  'status',
  'statustext',
  'headers',
  'config',
  'request',
  'response',
  'stack',
  'name',
  'code',
  'isaxioserror',
])

function cleanErrorString(val: unknown): string {
  if (typeof val !== 'string') return ''
  const trimmed = val.trim()
  if (!trimmed) return ''
  const lower = trimmed.toLowerCase()
  if (lower === 'undefined' || lower === 'null') return ''
  return trimmed
}

function collectValidationMessages(obj: any, prefix = ''): string[] {
  if (!obj || typeof obj !== 'object') return []
  const collected: string[] = []

  if (Array.isArray(obj)) {
    obj.forEach((item) => {
      const str = cleanErrorString(item)
      if (str) {
        collected.push(prefix ? `${prefix}: ${str}` : str)
      } else if (item && typeof item === 'object') {
        collected.push(...collectValidationMessages(item, prefix))
      }
    })
    return collected
  }

  Object.entries(obj).forEach(([key, value]) => {
    const lowerKey = key.toLowerCase()
    if (IGNORED_ERROR_KEYS.has(lowerKey) || lowerKey === 'message' || lowerKey === 'detail') {
      return
    }
    const label = key === 'non_field_errors' || key === 'errors' ? '' : key
    const nextPrefix = label ? (prefix ? `${prefix}.${label}` : label) : prefix

    if (typeof value === 'string') {
      const cleaned = cleanErrorString(value)
      if (cleaned) {
        collected.push(nextPrefix ? `${nextPrefix}: ${cleaned}` : cleaned)
      }
    } else if (Array.isArray(value)) {
      const msgs = value
        .map((v) => (typeof v === 'string' ? cleanErrorString(v) : collectValidationMessages(v).join(', ')))
        .filter(Boolean)
      if (msgs.length > 0) {
        collected.push(nextPrefix ? `${nextPrefix}: ${msgs.join(', ')}` : msgs.join(', '))
      }
    } else if (value && typeof value === 'object') {
      collected.push(...collectValidationMessages(value, nextPrefix))
    }
  })

  return collected
}

/**
 * Chuẩn hóa thông báo lỗi từ API / Network / Validation object.
 * Không bao giờ trả về "undefined", "null" hoặc chuỗi rỗng.
 */
export function extractApiError(error: any): string {
  const FALLBACK_MSG = 'Đã xảy ra lỗi không xác định. Vui lòng thử lại!'
  if (error === null || error === undefined) return FALLBACK_MSG

  const directString = cleanErrorString(error)
  if (directString) return directString

  const responseDetail =
    cleanErrorString(error?.response?.data?.detail) ||
    (Array.isArray(error?.response?.data?.detail)
      ? error.response.data.detail.map(cleanErrorString).filter(Boolean).join(', ')
      : '')
  if (responseDetail) return responseDetail

  const topDetail =
    cleanErrorString(error?.detail) ||
    (Array.isArray(error?.detail)
      ? error.detail.map(cleanErrorString).filter(Boolean).join(', ')
      : '')
  if (topDetail) return topDetail

  const responseDataStr = cleanErrorString(error?.response?.data)
  if (responseDataStr) return responseDataStr

  if (error?.response?.data && typeof error.response.data === 'object') {
    const respMsgs = collectValidationMessages(error.response.data)
    if (respMsgs.length > 0) return respMsgs.join(' • ')
  }

  if (typeof error === 'object') {
    const topMsgs = collectValidationMessages(error)
    if (topMsgs.length > 0) return topMsgs.join(' • ')
  }

  const msg = cleanErrorString(error?.message)
  if (
    msg &&
    !GENERIC_ERROR_MESSAGES.has(msg.toLowerCase()) &&
    !/^Request failed with status code \d+$/i.test(msg)
  ) {
    return msg
  }

  return FALLBACK_MSG
}

/**
 * Định dạng ngày giờ chuẩn Việt Nam: "HH:mm • dd/MM/yyyy".
 * Không bao giờ trả về "Invalid Date"; giá trị rỗng hoặc lỗi trả về "—".
 */
export function formatDateTimeVN(value: any): string {
  if (value === null || value === undefined || value === '') return '—'

  let date: Date | null = null

  if (value instanceof Date) {
    date = value
  } else if (typeof value === 'number') {
    if (!Number.isFinite(value)) return '—'
    date = new Date(value)
  } else if (typeof value === 'string') {
    const trimmed = value.trim()
    if (!trimmed || trimmed.toLowerCase() === 'null' || trimmed.toLowerCase() === 'undefined') {
      return '—'
    }

    // Hỗ trợ chuỗi dd/MM/yyyy HH:mm[:ss] hoặc dd-MM-yyyy HH:mm[:ss] từ backend
    const vnMatch = trimmed.match(
      /^(\d{1,2})[\/\-](\d{1,2})[\/\-](\d{4})(?:[,\sT]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?$/
    )
    if (vnMatch) {
      const day = parseInt(vnMatch[1], 10)
      const month = parseInt(vnMatch[2], 10)
      const year = parseInt(vnMatch[3], 10)
      const hour = vnMatch[4] ? parseInt(vnMatch[4], 10) : 0
      const minute = vnMatch[5] ? parseInt(vnMatch[5], 10) : 0
      const second = vnMatch[6] ? parseInt(vnMatch[6], 10) : 0
      const candidate = new Date(year, month - 1, day, hour, minute, second)
      if (
        candidate.getFullYear() === year &&
        candidate.getMonth() === month - 1 &&
        candidate.getDate() === day
      ) {
        date = candidate
      } else {
        return '—'
      }
    } else {
      const normalizedIso = trimmed.replace(
        /^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)$/,
        '$1T$2'
      )
      date = new Date(normalizedIso)
    }
  } else {
    return '—'
  }

  if (!date || Number.isNaN(date.getTime())) return '—'

  try {
    const parts = new Intl.DateTimeFormat('vi-VN', {
      hour: '2-digit',
      minute: '2-digit',
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour12: false,
    }).formatToParts(date)

    const map: Record<string, string> = {}
    parts.forEach((p) => {
      if (p.type !== 'literal') map[p.type] = p.value
    })
    if (map.hour && map.minute && map.day && map.month && map.year) {
      const hh = map.hour === '24' ? '00' : map.hour.padStart(2, '0')
      const mm = map.minute.padStart(2, '0')
      const dd = map.day.padStart(2, '0')
      const mo = map.month.padStart(2, '0')
      return `${hh}:${mm} • ${dd}/${mo}/${map.year}`
    }
  } catch {
    // Fallback below
  }

  const hh = String(date.getHours()).padStart(2, '0')
  const mm = String(date.getMinutes()).padStart(2, '0')
  const dd = String(date.getDate()).padStart(2, '0')
  const mo = String(date.getMonth() + 1).padStart(2, '0')
  const yyyy = date.getFullYear()
  return `${hh}:${mm} • ${dd}/${mo}/${yyyy}`
}

export default api
