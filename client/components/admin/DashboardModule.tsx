import React, { useState, useEffect, useCallback, useRef } from 'react'
import dynamic from 'next/dynamic'
import Link from 'next/link'
import api, { extractApiError } from 'utils/api'
import { cdnAssetUrl, cdnImageUrl } from 'lib/cdn'
import {
  FaUsers,
  FaEye,
  FaNetworkWired,
  FaExclamationCircle,
  FaServer,
  FaCheckCircle,
  FaArrowUp,
  FaArrowDown,
  FaFilm,
  FaBan,
  FaSyncAlt,
  FaBolt,
  FaHeartbeat,
  FaTv,
  FaClock,
  FaPlus,
  FaEdit,
  FaTrash,
  FaTimes,
  FaToggleOn,
  FaToggleOff,
  FaFlask,
  FaSearch,
  FaChartLine,
  FaChartPie,
  FaFilter,
  FaMobileAlt,
  FaDesktop,
  FaTabletAlt,
  FaTrophy,
  FaMedal,
} from 'react-icons/fa'
import ServerCrawlControlPanel from './ServerCrawlControlPanel'

// Nạp động Recharts components với { ssr: false } để đảm bảo an toàn tuyệt đối khi Next.js build SSR
const TimeseriesChart = dynamic(
  () => import('./analytics/AnalyticsCharts').then((m) => m.TimeseriesChart),
  {
    ssr: false,
    loading: () => (
      <div className="h-72 flex flex-col items-center justify-center text-gray-500 text-xs space-y-2">
        <FaSyncAlt className="animate-spin text-amber-500 text-lg" />
        <span>Đang nạp biểu đồ xu hướng...</span>
      </div>
    ),
  }
)

const RetentionFunnelChart = dynamic(
  () => import('./analytics/AnalyticsCharts').then((m) => m.RetentionFunnelChart),
  {
    ssr: false,
    loading: () => (
      <div className="h-64 flex flex-col items-center justify-center text-gray-500 text-xs space-y-2">
        <FaSyncAlt className="animate-spin text-amber-500 text-lg" />
        <span>Đang nạp phễu giữ chân khán giả...</span>
      </div>
    ),
  }
)

const DimensionPieChart = dynamic(
  () => import('./analytics/AnalyticsCharts').then((m) => m.DimensionPieChart),
  {
    ssr: false,
    loading: () => (
      <div className="h-56 flex flex-col items-center justify-center text-gray-500 text-xs space-y-2">
        <FaSyncAlt className="animate-spin text-amber-500 text-lg" />
        <span>Đang nạp phân bố thiết bị...</span>
      </div>
    ),
  }
)

type TimeRange = 'today' | 'yesterday' | '7d' | '30d' | 'this_month'
type RankingPeriod = 'day' | 'week' | 'month'
type RankingType = 'movies' | 'episodes'
type DimensionType = 'device' | 'os' | 'browser' | 'country'

const DEFAULT_PROVIDER_CONFIG_TEMPLATE = `{
  "recent_endpoint": "/api/v1/movies?page={page}",
  "detail_endpoint": "/api/v1/movies/{slug}",
  "items_path": "data.items",
  "movie_path": "data.item",
  "slug_path": "slug",
  "name_path": "name",
  "origin_name_path": "origin_name",
  "poster_path": "poster_url",
  "thumb_path": "thumb_url",
  "episodes_path": "data.item.episodes",
  "ep_m3u8_path": "link_m3u8",
  "ep_embed_path": "link_embed"
}`

const ADAPTER_TYPE_LABELS: Record<string, string> = {
  auto: 'Tự nhận diện',
  kkphim_v3: 'KKPhim v3',
  ophim_v1: 'OPhim v1',
  nguonc_v1: 'NguonC v1',
  generic_json: 'Custom JSON',
  manual: 'Thủ công',
}

interface DashboardModuleProps {
  overviewData?: any
  onSwitchTab: (tab: any) => void
}

export const DashboardModule: React.FC<DashboardModuleProps> = ({ overviewData, onSwitchTab }) => {
  // GA4 Analytics Filters & States
  const [timeRange, setTimeRange] = useState<TimeRange>('today')
  const [compareEnabled, setCompareEnabled] = useState(true)
  const [analyticsLoading, setAnalyticsLoading] = useState(false)

  const [kpiData, setKpiData] = useState<any>(null)
  const [kpiError, setKpiError] = useState<string | null>(null)
  const [timeseriesData, setTimeseriesData] = useState<any>(null)
  const [timeseriesError, setTimeseriesError] = useState<string | null>(null)
  const [timeseriesInterval, setTimeseriesInterval] = useState<'hour' | 'day'>('hour')

  const [retentionData, setRetentionData] = useState<any>(null)
  const [retentionError, setRetentionError] = useState<string | null>(null)
  const [dimensionType, setDimensionType] = useState<DimensionType>('device')
  const [dimensionData, setDimensionData] = useState<any>(null)

  // Rankings Table States
  const [rankingPeriod, setRankingPeriod] = useState<RankingPeriod>('day')
  const [rankingType, setRankingType] = useState<RankingType>('movies')
  const [rankingSearch, setRankingSearch] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [rankingPage, setRankingPage] = useState(1)
  const [rankingsData, setRankingsData] = useState<any>(null)
  const [rankingsLoading, setRankingsLoading] = useState(false)

  // Realtime Streaming & Server Health States
  const [adminRole, setAdminRole] = useState<string>('')
  const isSuperAdmin = adminRole === 'superadmin'
  const [realtimeData, setRealtimeData] = useState<any>(null)
  const [contentData, setContentData] = useState<any>(null)
  const [pingingServers, setPingingServers] = useState(false)
  const [quickMsg, setQuickMsg] = useState<string | null>(null)
  const pingTimersRef = useRef<ReturnType<typeof setTimeout>[]>([])
  const [showServerModal, setShowServerModal] = useState(false)
  const [editingServer, setEditingServer] = useState<any>(null)
  const [serverForm, setServerForm] = useState({
    name: '',
    code: '',
    server_type: 'direct_hls',
    display_badge: 'VIP',
    base_url: '',
    priority: 1,
    is_active: true,
    status: 'online',
    config_json_raw: '{\n  "endpoint": "",\n  "slug_param": "slug",\n  "episode_param": "ep"\n}',
    adapter_type: 'auto',
    image_base_url: '',
    image_orientation_mode: 'auto',
    hls_ad_filter_profile: 'auto',
    is_primary_metadata: false,
    provider_config_raw: DEFAULT_PROVIDER_CONFIG_TEMPLATE,
  })
  const [testResult, setTestResult] = useState<{
    success: boolean
    message: string
    latencyMs?: number
  } | null>(null)
  const [testingConnection, setTestingConnection] = useState(false)
  const [savingServer, setSavingServer] = useState(false)

  // ==========================================
  // API FETCHERS
  // ==========================================
  const fetchKPI = useCallback(async (range: TimeRange, compare: boolean) => {
    try {
      setKpiError(null)
      const res = await api.get(`/api/admin-suite/analytics/kpi/?range=${range}&compare=${compare ? 1 : 0}`)
      setKpiData(res.data)
    } catch (e: any) {
      setKpiError(extractApiError(e) || 'Không thể tải chỉ số KPI tổng hợp')
    }
  }, [])

  const fetchTimeseries = useCallback(async (range: TimeRange, interval: 'hour' | 'day') => {
    try {
      setTimeseriesError(null)
      const res = await api.get(`/api/admin-suite/analytics/chart/timeseries/?range=${range}&interval=${interval}`)
      setTimeseriesData(res.data)
    } catch (e: any) {
      setTimeseriesError(extractApiError(e) || 'Không thể tải biểu đồ xu hướng lượt xem')
    }
  }, [])

  const fetchRetention = useCallback(async (movieId: string = '') => {
    try {
      setRetentionError(null)
      const res = await api.get(`/api/admin-suite/analytics/chart/retention/?movie_id=${encodeURIComponent(movieId)}`)
      setRetentionData(res.data)
    } catch (e: any) {
      setRetentionError(extractApiError(e) || 'Không thể tải phễu giữ chân người xem')
    }
  }, [])

  const fetchDimensions = useCallback(async (type: DimensionType, range: TimeRange) => {
    try {
      const res = await api.get(`/api/admin-suite/analytics/chart/dimensions/?type=${type}&range=${range}`)
      setDimensionData(res.data)
    } catch (e) {}
  }, [])

  const fetchRankings = useCallback(async (period: RankingPeriod, type: RankingType, q: string, page: number) => {
    setRankingsLoading(true)
    try {
      const res = await api.get(
        `/api/admin-suite/analytics/rankings/?period=${period}&type=${type}&q=${encodeURIComponent(q)}&page=${page}&page_size=10`
      )
      setRankingsData(res.data)
    } catch (e) {
    } finally {
      setRankingsLoading(false)
    }
  }, [])

  const fetchRealtime = async () => {
    try {
      const res = await api.get('/api/admin-suite/dashboard/realtime/')
      setRealtimeData(res.data)
    } catch (e) {}
  }

  const fetchContent = async () => {
    try {
      const res = await api.get('/api/admin-suite/dashboard/content/')
      setContentData(res.data)
    } catch (e) {}
  }

  // Reload toàn bộ Analytics khi đổi TimeRange hoặc Checkbox So sánh
  const refreshAllAnalytics = async () => {
    setAnalyticsLoading(true)
    const targetInterval = (timeRange === 'today' || timeRange === 'yesterday') ? 'hour' : 'day'
    setTimeseriesInterval(targetInterval)
    await Promise.all([
      fetchKPI(timeRange, compareEnabled),
      fetchTimeseries(timeRange, targetInterval),
      fetchRetention(),
      fetchDimensions(dimensionType, timeRange),
    ])
    setAnalyticsLoading(false)
  }

  useEffect(() => {
    refreshAllAnalytics()
  }, [timeRange, compareEnabled])

  useEffect(() => {
    fetchDimensions(dimensionType, timeRange)
  }, [dimensionType])

  useEffect(() => {
    const timer = setTimeout(() => {
      setRankingPage(1)
      setDebouncedSearch(rankingSearch)
    }, 350)
    return () => clearTimeout(timer)
  }, [rankingSearch])

  useEffect(() => {
    fetchRankings(rankingPeriod, rankingType, debouncedSearch, rankingPage)
  }, [rankingPeriod, rankingType, debouncedSearch, rankingPage])

  useEffect(() => {
    api
      .get('/api/admin-suite/auth/verify/')
      .then((res) => {
        setAdminRole(String(res.data?.role || '').trim().toLowerCase())
      })
      .catch(() => {
        setAdminRole('')
      })
    fetchRealtime()
    fetchContent()
    const timer = setInterval(fetchRealtime, 10000)
    return () => {
      clearInterval(timer)
      pingTimersRef.current.forEach((t) => clearTimeout(t))
      pingTimersRef.current = []
    }
  }, [])

  // ==========================================
  // SERVER MANAGEMENT HANDLERS
  // ==========================================
  const handlePingServers = async () => {
    setPingingServers(true)
    try {
      const res = await api.post('/api/admin-suite/servers/check/')
      if (Array.isArray(res.data?.servers)) {
        setRealtimeData((prev: any) => ({ ...(prev || {}), servers: res.data.servers }))
        setQuickMsg('Đã kiểm tra ping sống/chết của toàn bộ máy chủ!')
      } else {
        // Async 202 Accepted queued in Celery worker
        setQuickMsg(
          res.data?.detail || 'Đang kiểm tra máy chủ trong nền... Trạng thái sẽ tự động cập nhật.'
        )
        pingTimersRef.current.forEach((t) => clearTimeout(t))
        pingTimersRef.current = [
          setTimeout(() => {
            fetchRealtime()
          }, 3000),
          setTimeout(() => {
            fetchRealtime()
          }, 7000),
        ]
      }
      const clearMsgTimer = setTimeout(() => setQuickMsg(null), 5000)
      pingTimersRef.current.push(clearMsgTimer)
    } catch (err: any) {
      alert('Lỗi kiểm tra máy chủ: ' + extractApiError(err))
    } finally {
      setPingingServers(false)
    }
  }

  const handleQuickDisablePreroll = async () => {
    try {
      const res = await api.post('/api/admin-suite/ads/manage/master/', { ads_master_enabled: false })
      setQuickMsg(res.data?.detail || 'Đã tắt khẩn cấp toàn bộ quảng cáo thành công!')
      setTimeout(() => setQuickMsg(null), 4000)
    } catch (err: any) {
      alert('Lỗi: ' + extractApiError(err))
    }
  }

  const getPrimaryServer1AdFilterProfile = (): string => {
    const primaryNode =
      servers.find((item: any) => item.code === 'server-1' || item.is_primary_metadata || item.priority === 1) ||
      servers[0]
    const profile = String(primaryNode?.hls_ad_filter_profile || '').trim().toLowerCase()
    if (profile === 'kkphim' || profile === 'none' || profile === 'auto') {
      return profile
    }
    return 'kkphim'
  }

  const openAddServerModal = () => {
    setEditingServer(null)
    setTestResult(null)
    const clonedProfile = getPrimaryServer1AdFilterProfile()
    setServerForm({
      name: '',
      code: '',
      server_type: 'direct_hls',
      display_badge: 'VIP',
      base_url: '',
      priority: (servers.length || 0) + 1,
      is_active: true,
      status: 'online',
      config_json_raw: '{\n  "endpoint": "",\n  "slug_param": "slug",\n  "episode_param": "ep"\n}',
      adapter_type: 'auto',
      image_base_url: '',
      image_orientation_mode: 'auto',
      hls_ad_filter_profile: clonedProfile,
      is_primary_metadata: false,
      provider_config_raw: DEFAULT_PROVIDER_CONFIG_TEMPLATE,
    })
    setShowServerModal(true)
  }

  const openEditServerModal = (s: any) => {
    setEditingServer(s)
    setTestResult(null)
    let jsonStr = '{\n  "endpoint": "",\n  "slug_param": "slug",\n  "episode_param": "ep"\n}'
    if (s.config_json && typeof s.config_json === 'object') {
      try {
        jsonStr = JSON.stringify(s.config_json, null, 2)
      } catch {
        // ignore
      }
    }
    let providerCfgStr = DEFAULT_PROVIDER_CONFIG_TEMPLATE
    if (s.provider_config && typeof s.provider_config === 'object' && Object.keys(s.provider_config).length > 0) {
      try {
        providerCfgStr = JSON.stringify(s.provider_config, null, 2)
      } catch {
        // ignore
      }
    }
    setServerForm({
      name: s.name || '',
      code: s.code || '',
      server_type: s.server_type || 'direct_hls',
      display_badge:
        s.display_badge ||
        (s.server_type === 'direct_hls'
          ? 'HLS'
          : s.server_type === 'direct_mp4'
          ? 'MP4'
          : s.server_type === 'embed_iframe'
          ? 'Embed'
          : s.server_type === 'external_api'
          ? 'API'
          : 'VIP'),
      base_url: s.base_url || '',
      priority: s.priority || 1,
      is_active: s.is_active !== false,
      status: s.status || 'online',
      config_json_raw: jsonStr,
      adapter_type: s.adapter_type || 'auto',
      image_base_url: s.image_base_url || '',
      image_orientation_mode: s.image_orientation_mode || 'auto',
      hls_ad_filter_profile: s.hls_ad_filter_profile || getPrimaryServer1AdFilterProfile(),
      is_primary_metadata: Boolean(s.is_primary_metadata),
      provider_config_raw: providerCfgStr,
    })
    setShowServerModal(true)
  }

  const handleTestConnection = async () => {
    setTestingConnection(true)
    setTestResult(null)
    const startTime = Date.now()
    try {
      let parsedConfig: Record<string, any> | undefined = undefined
      let parsedProviderConfig: Record<string, any> | undefined = undefined
      let apiEndpointTemplate = ''

      if (serverForm.server_type === 'external_api') {
        try {
          parsedConfig = JSON.parse(serverForm.config_json_raw)
        } catch {
          throw new Error('Config JSON không hợp lệ! Vui lòng kiểm tra lại cú pháp JSON.')
        }
        apiEndpointTemplate = String(parsedConfig?.endpoint || '').trim()
        if (!apiEndpointTemplate && !serverForm.base_url.trim()) {
          throw new Error('Chưa cung cấp endpoint URL trong Config JSON hoặc Base URL.')
        }
      } else {
        const urlToTest = serverForm.base_url.trim()
        if (!urlToTest) {
          throw new Error('Vui lòng nhập Base URL / Endpoint để kiểm tra.')
        }
      }

      if (serverForm.adapter_type === 'generic_json' && serverForm.provider_config_raw.trim()) {
        try {
          parsedProviderConfig = JSON.parse(serverForm.provider_config_raw)
        } catch {
          throw new Error('Provider Config JSON không hợp lệ! Vui lòng kiểm tra lại cú pháp JSON.')
        }
      }

      const payload = {
        base_url: serverForm.base_url.trim(),
        server_type: serverForm.server_type,
        adapter_type: serverForm.adapter_type || 'auto',
        image_base_url: serverForm.image_base_url.trim(),
        image_orientation_mode: serverForm.image_orientation_mode || 'auto',
        hls_ad_filter_profile: serverForm.hls_ad_filter_profile || 'auto',
        is_primary_metadata: Boolean(serverForm.is_primary_metadata),
        api_endpoint_template: apiEndpointTemplate,
        node_id: editingServer?._id || undefined,
        ...(parsedConfig ? { config_json: parsedConfig } : {}),
        ...(parsedProviderConfig ? { provider_config: parsedProviderConfig } : {}),
      }

      const res = await api.post('/api/admin-suite/servers/test/', payload)
      const latency =
        typeof res.data?.latency_ms === 'number' && Number.isFinite(res.data.latency_ms)
          ? Math.round(res.data.latency_ms)
          : Date.now() - startTime
      const isOk = Boolean(res.data?.ok ?? res.data?.success ?? true)
      const statusSuffix = res.data?.status_code ? ` [HTTP ${res.data.status_code}]` : ''
      const resolvedUrl = res.data?.m3u8_url || res.data?.embed_url || res.data?.tested_url || ''
      const msg =
        res.data?.detail ||
        res.data?.message ||
        (isOk
          ? `Kết nối máy chủ thành công${statusSuffix} (${latency}ms)${resolvedUrl ? ` — ${resolvedUrl}` : ''}`
          : res.data?.error || `Máy chủ phản hồi lỗi${statusSuffix}`)

      setTestResult({
        success: isOk,
        message: msg,
        latencyMs: latency,
      })
    } catch (err: any) {
      const latency = Date.now() - startTime
      setTestResult({
        success: false,
        message: extractApiError(err) || err?.message || 'Lỗi kiểm tra kết nối máy chủ',
        latencyMs: latency,
      })
    } finally {
      setTestingConnection(false)
    }
  }

  const handleToggleServerActive = async (s: any) => {
    try {
      const nextActive = !s.is_active
      await api.post('/api/admin-suite/servers/save/', {
        _id: s._id,
        name: s.name,
        code: s.code,
        server_type: s.server_type,
        display_badge: s.display_badge,
        base_url: s.base_url,
        priority: s.priority,
        is_active: nextActive,
        status: s.status,
        config_json: s.config_json,
        adapter_type: s.adapter_type || 'auto',
        image_base_url: s.image_base_url || '',
        image_orientation_mode: s.image_orientation_mode || 'auto',
        hls_ad_filter_profile: s.hls_ad_filter_profile || 'auto',
        is_primary_metadata: Boolean(s.is_primary_metadata),
        provider_config: s.provider_config || {},
      })
      setRealtimeData((prev: any) => {
        if (!prev || !prev.servers) return prev
        return {
          ...prev,
          servers: prev.servers.map((item: any) =>
            item._id === s._id ? { ...item, is_active: nextActive } : item
          ),
        }
      })
      setQuickMsg(`Đã ${nextActive ? 'bật' : 'tắt'} máy chủ ${s.name}!`)
      setTimeout(() => setQuickMsg(null), 2500)
    } catch (err: any) {
      alert('Lỗi cập nhật trạng thái: ' + extractApiError(err))
    }
  }

  const handleReorderPriority = async (s: any, delta: number) => {
    const nextPriority = Math.max(1, Math.min(99, (s.priority || 1) + delta))
    if (nextPriority === s.priority) return
    try {
      await api.post('/api/admin-suite/servers/save/', {
        _id: s._id,
        name: s.name,
        code: s.code,
        server_type: s.server_type,
        display_badge: s.display_badge,
        base_url: s.base_url,
        priority: nextPriority,
        is_active: s.is_active,
        status: s.status,
        config_json: s.config_json,
        adapter_type: s.adapter_type || 'auto',
        image_base_url: s.image_base_url || '',
        image_orientation_mode: s.image_orientation_mode || 'auto',
        hls_ad_filter_profile: s.hls_ad_filter_profile || 'auto',
        is_primary_metadata: Boolean(s.is_primary_metadata),
        provider_config: s.provider_config || {},
      })
      fetchRealtime()
      setQuickMsg(`Đã cập nhật thứ tự ưu tiên ${s.name} thành #${nextPriority}!`)
      setTimeout(() => setQuickMsg(null), 2500)
    } catch (err: any) {
      alert('Lỗi cập nhật độ ưu tiên: ' + extractApiError(err))
    }
  }

  const handleSaveServer = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!serverForm.name.trim()) {
      alert('Vui lòng nhập tên máy chủ.')
      return
    }
    let configJson: any = null
    if (serverForm.server_type === 'external_api' || serverForm.config_json_raw.trim()) {
      try {
        configJson = JSON.parse(serverForm.config_json_raw)
      } catch {
        alert('Config JSON không hợp lệ! Vui lòng kiểm tra lại cú pháp JSON.')
        return
      }
    }
    let providerConfig: Record<string, any> = {}
    if (serverForm.adapter_type === 'generic_json') {
      const rawProv = serverForm.provider_config_raw.trim()
      if (rawProv) {
        try {
          providerConfig = JSON.parse(rawProv)
        } catch {
          alert('Provider Config JSON không hợp lệ! Vui lòng kiểm tra lại cú pháp JSON.')
          return
        }
      }
    }
    setSavingServer(true)
    try {
      await api.post('/api/admin-suite/servers/save/', {
        _id: editingServer?._id || undefined,
        name: serverForm.name.trim(),
        code: serverForm.code.trim(),
        server_type: serverForm.server_type,
        display_badge: serverForm.display_badge.trim() || 'VIP',
        base_url: serverForm.base_url.trim(),
        priority: serverForm.priority,
        is_active: serverForm.is_active,
        status: serverForm.status,
        config_json: configJson,
        adapter_type: serverForm.adapter_type || 'auto',
        image_base_url: serverForm.image_base_url.trim(),
        image_orientation_mode: serverForm.image_orientation_mode || 'auto',
        hls_ad_filter_profile: serverForm.hls_ad_filter_profile || 'auto',
        is_primary_metadata: Boolean(serverForm.is_primary_metadata),
        provider_config: providerConfig,
      })
      setShowServerModal(false)
      fetchRealtime()
      setQuickMsg(editingServer ? 'Đã cập nhật máy chủ!' : 'Đã thêm máy chủ mới!')
      setTimeout(() => setQuickMsg(null), 3000)
    } catch (err: any) {
      alert('Lỗi lưu máy chủ: ' + extractApiError(err))
    } finally {
      setSavingServer(false)
    }
  }

  const handleDeleteServer = async (s: any) => {
    if (!confirm(`Bạn có chắc muốn xóa máy chủ "${s.name}"?`)) return
    try {
      await api.delete(`/api/admin-suite/servers/${s._id}/delete/`)
      fetchRealtime()
      setQuickMsg('Đã xóa máy chủ thành công!')
      setTimeout(() => setQuickMsg(null), 3000)
    } catch (err: any) {
      alert('Lỗi xóa máy chủ: ' + extractApiError(err))
    }
  }

  // ==========================================
  // DATA PREPARATION
  // ==========================================
  const viewsToday = realtimeData?.views_today ?? overviewData?.metrics?.today_views ?? kpiData?.kpi?.plays?.value ?? 0
  const plays = kpiData?.kpi?.plays?.value ?? viewsToday
  const playsDiff = kpiData?.kpi?.plays?.diff_percent ?? 0
  const uv = kpiData?.kpi?.unique_viewers?.value ?? 0
  const uvDiff = kpiData?.kpi?.unique_viewers?.diff_percent ?? 0
  const engagement = kpiData?.kpi?.engagement ?? {
    formatted_duration: '—',
    completion_rate: 0,
    formatted_completion: '—',
    diff_duration_percent: 0,
    diff_completion_percent: 0,
  }

  const bandwidthMbps = realtimeData?.bandwidth_mbps ?? 0
  const bandwidthGbToday = realtimeData?.bandwidth_gb_today ?? overviewData?.metrics?.bandwidth_gb ?? 0
  const servers = realtimeData?.servers || overviewData?.server_nodes || []

  const totals = contentData?.totals || {
    movies: overviewData?.metrics?.total_movies || 0,
    single: 0,
    series: 0,
    episodes: overviewData?.metrics?.total_episodes || 0,
    users: overviewData?.metrics?.total_users || 0,
    episodes_today: 0,
    movies_today: 0,
    views_total: overviewData?.metrics?.total_views || 0,
  }

  const urgentReports = contentData?.urgent_reports || []
  const pendingReportsCount = contentData?.pending_reports ?? overviewData?.metrics?.pending_reports ?? 0

  return (
    <div className="space-y-6">
      {/* ======================================================== */}
      {/* 1. HEADER & GA4 TIME RANGE FILTER BAR                     */}
      {/* ======================================================== */}
      <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-4 p-5 rounded-2xl bg-gradient-to-r from-[#0C0E14] via-[#10131B] to-[#0A0B10] border border-amber-500/25 shadow-2xl">
        <div>
          <div className="flex items-center space-x-2.5">
            <span className="px-2.5 py-1 rounded-md bg-amber-500/15 border border-amber-500/30 text-amber-400 text-[10px] font-black uppercase tracking-wider">
              GA4 / Realtime Engine
            </span>
            <span className="text-xs text-emerald-400 font-bold flex items-center">
              <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse mr-1.5" />
              Múi giờ GMT+7 (Asia/Ho_Chi_Minh)
            </span>
          </div>
          <h2 className="text-xl sm:text-2xl font-black gold-gradient-text mt-1.5">
            Bảng Điều Khiển & Thống Kê Chuyên Sâu (GA4 VIP Analytics)
          </h2>
          <p className="text-xs text-gray-400 mt-1">
            Đo lường lượt xem thực tế trong ngày, xu hướng lượt phát, phễu giữ chân video, phân bố thiết bị và bảng xếp hạng phim.
          </p>
        </div>

        {/* TIME RANGE SELECTOR BAR */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center bg-gray-900/90 p-1 rounded-xl border border-gray-800 shadow-inner">
            {[
              { id: 'today', label: 'Hôm nay' },
              { id: 'yesterday', label: 'Hôm qua' },
              { id: '7d', label: '7 ngày qua' },
              { id: '30d', label: '30 ngày qua' },
              { id: 'this_month', label: 'Tháng này' },
            ].map((btn) => (
              <button
                key={btn.id}
                type="button"
                onClick={() => setTimeRange(btn.id as TimeRange)}
                className={`px-3 py-1.5 rounded-lg text-xs font-black transition-all ${
                  timeRange === btn.id
                    ? 'bg-amber-500 text-gray-950 shadow-md shadow-amber-500/30'
                    : 'text-gray-400 hover:text-white hover:bg-gray-800/60'
                }`}
              >
                {btn.label}
              </button>
            ))}
          </div>

          {/* CHECKBOX SO SÁNH CÙNG KỲ */}
          <label className="flex items-center space-x-2 px-3 py-2 rounded-xl bg-gray-900/80 border border-gray-800 text-xs font-bold text-gray-300 cursor-pointer hover:border-amber-500/30 transition">
            <input
              type="checkbox"
              checked={compareEnabled}
              onChange={(e) => setCompareEnabled(e.target.checked)}
              className="rounded border-gray-700 text-amber-500 focus:ring-0"
            />
            <span>So sánh cùng kỳ</span>
          </label>

          <button
            type="button"
            disabled={analyticsLoading}
            onClick={refreshAllAnalytics}
            className="p-2.5 rounded-xl bg-gray-800 hover:bg-gray-700 text-amber-400 text-xs border border-amber-500/30 transition shadow-md"
            title="Làm mới chỉ số phân tích"
          >
            <FaSyncAlt className={analyticsLoading ? 'animate-spin' : ''} />
          </button>

          <button
            type="button"
            disabled={pingingServers}
            onClick={handlePingServers}
            className="px-3 py-2 rounded-xl bg-gray-800 hover:bg-gray-700 text-amber-400 text-xs font-black flex items-center space-x-1.5 border border-amber-500/30 transition shadow-md"
          >
            <FaHeartbeat className={pingingServers ? 'animate-spin' : ''} />
            <span>{pingingServers ? 'Đang Ping...' : 'Ping Cụm CDN'}</span>
          </button>

          {isSuperAdmin && (
            <button
              type="button"
              onClick={handleQuickDisablePreroll}
              className="px-3 py-2 rounded-xl bg-rose-600 hover:bg-rose-500 text-white text-xs font-black flex items-center space-x-1.5 shadow-lg shadow-rose-600/25 transition cursor-pointer"
            >
              <FaBan />
              <span>Gỡ QC 5s</span>
            </button>
          )}
        </div>
      </div>

      {quickMsg && (
        <div className="p-3 bg-amber-500/10 border border-amber-500/30 text-amber-300 text-xs font-bold rounded-xl animate-fade-in flex items-center justify-between">
          <span>{quickMsg}</span>
          <button onClick={() => setQuickMsg(null)} className="text-gray-400 hover:text-white">✕</button>
        </div>
      )}

      {/* ======================================================== */}
      {/* 2. 4 THẺ KPI LỚN PHONG CÁCH GA4 (VÀNG / ĐEN VIP)        */}
      {/* ======================================================== */}
      {kpiError && (
        <div className="p-3.5 rounded-xl bg-rose-500/15 border border-rose-500/40 text-rose-300 text-xs font-semibold flex items-center justify-between animate-fade-in shadow-md">
          <div className="flex items-center space-x-2">
            <FaExclamationCircle className="text-rose-400 shrink-0" />
            <span>Lỗi tải chỉ số KPI: {kpiError}</span>
          </div>
          <button
            type="button"
            onClick={() => fetchKPI(timeRange, compareEnabled)}
            className="px-3 py-1 bg-rose-600 hover:bg-rose-500 text-white rounded-lg font-bold text-xs transition"
          >
            Thử lại
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* KPI 1: LƯỢT XEM HÔM NAY (DB REAL METRIC) */}
        <div className="p-5 rounded-2xl bg-gradient-to-br from-[#0E1017] via-[#0D0F15] to-[#0A0B10] border border-amber-500/30 relative overflow-hidden group shadow-xl">
          <div className="absolute top-0 right-0 w-28 h-28 bg-amber-500/10 rounded-full blur-2xl pointer-events-none group-hover:bg-amber-500/20 transition-all" />
          <div className="flex items-center justify-between">
            <span className="text-[11px] uppercase tracking-wider text-gray-400 font-bold">Lượt Xem Hôm Nay</span>
            <div className="w-8 h-8 rounded-lg bg-amber-500/20 text-amber-400 flex items-center justify-center text-sm shadow-md">
              <FaEye />
            </div>
          </div>
          <div className="mt-3 flex items-baseline space-x-2">
            <span className="text-3xl sm:text-4xl font-black text-amber-300">{Number(viewsToday || 0).toLocaleString()}</span>
            <span className="text-xs text-emerald-400 flex items-center font-bold">
              <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse mr-1" /> Dữ liệu thực
            </span>
          </div>
          <p className="text-[11px] text-gray-500 mt-2 truncate">
            {totals.views_total > 0
              ? `Tổng tích lũy: ${Number(totals.views_total).toLocaleString()} lượt xem`
              : 'Thống kê trực tiếp từ cơ sở dữ liệu'}
          </p>
        </div>

        {/* KPI 2: LƯỢT PHÁT (PLAYS) */}
        <div className="p-5 rounded-2xl bg-gradient-to-br from-[#0E1017] via-[#0D0F15] to-[#0A0B10] border border-amber-500/20 relative overflow-hidden group shadow-xl">
          <div className="flex items-center justify-between">
            <span className="text-[11px] uppercase tracking-wider text-gray-400 font-bold">Tổng Lượt Phát</span>
            <div className="w-8 h-8 rounded-lg bg-blue-500/20 text-blue-400 flex items-center justify-center text-sm shadow-md">
              <FaEye />
            </div>
          </div>
          <div className="mt-3 flex items-baseline space-x-2">
            <span className="text-3xl sm:text-4xl font-black text-white">{plays.toLocaleString()}</span>
            {compareEnabled && (
              <span
                className={`text-xs font-bold flex items-center px-1.5 py-0.5 rounded ${
                  playsDiff >= 0 ? 'text-emerald-400 bg-emerald-500/10' : 'text-rose-400 bg-rose-500/10'
                }`}
              >
                {playsDiff >= 0 ? <FaArrowUp className="mr-0.5 text-[9px]" /> : <FaArrowDown className="mr-0.5 text-[9px]" />}
                {Math.abs(playsDiff)}%
              </span>
            )}
          </div>
          <p className="text-[11px] text-gray-500 mt-2">
            {compareEnabled ? 'So với cùng kỳ trước đó' : 'Lượt phát luồng video'}
          </p>
        </div>

        {/* KPI 3: KHÁN GIẢ DUY NHẤT (UV) */}
        <div className="p-5 rounded-2xl bg-gradient-to-br from-[#0E1017] via-[#0D0F15] to-[#0A0B10] border border-amber-500/20 relative overflow-hidden group shadow-xl">
          <div className="flex items-center justify-between">
            <span className="text-[11px] uppercase tracking-wider text-gray-400 font-bold">Khán Giả Duy Nhất (UV)</span>
            <div className="w-8 h-8 rounded-lg bg-emerald-500/20 text-emerald-400 flex items-center justify-center text-sm shadow-md">
              <FaUsers />
            </div>
          </div>
          <div className="mt-3 flex items-baseline space-x-2">
            <span className="text-3xl sm:text-4xl font-black text-white">{uv.toLocaleString()}</span>
            {compareEnabled && (
              <span
                className={`text-xs font-bold flex items-center px-1.5 py-0.5 rounded ${
                  uvDiff >= 0 ? 'text-emerald-400 bg-emerald-500/10' : 'text-rose-400 bg-rose-500/10'
                }`}
              >
                {uvDiff >= 0 ? <FaArrowUp className="mr-0.5 text-[9px]" /> : <FaArrowDown className="mr-0.5 text-[9px]" />}
                {Math.abs(uvDiff)}%
              </span>
            )}
          </div>
          <p className="text-[11px] text-gray-500 mt-2 truncate">
            Redis HyperLogLog (PFADD siêu nhẹ 12KB)
          </p>
        </div>

        {/* KPI 4: THỜI LƯỢNG TB & TỶ LỆ HOÀN THÀNH */}
        <div className="p-5 rounded-2xl bg-gradient-to-br from-[#0E1017] via-[#0D0F15] to-[#0A0B10] border border-amber-500/20 relative overflow-hidden group shadow-xl">
          <div className="flex items-center justify-between">
            <span className="text-[11px] uppercase tracking-wider text-gray-400 font-bold">Thời Lượng TB / Tỷ Lệ</span>
            <div className="w-8 h-8 rounded-lg bg-purple-500/20 text-purple-400 flex items-center justify-center text-sm shadow-md">
              <FaClock />
            </div>
          </div>
          <div className="mt-3 flex items-baseline space-x-2">
            <span className="text-2xl sm:text-3xl font-black text-amber-300">
              {engagement.formatted_duration || '0p 00s'}
            </span>
            <span className="text-xs text-purple-300 font-bold bg-purple-500/20 px-2 py-0.5 rounded">
              {engagement.formatted_completion || '0%'}
            </span>
          </div>
          <div className="mt-2 flex items-center justify-between text-[11px] text-gray-500">
            <span>Tỷ lệ hoàn thành hết phim</span>
            <span className="text-gray-400 font-bold font-mono">{engagement.completion_rate}%</span>
          </div>
        </div>
      </div>

      {/* ======================================================== */}
      {/* 3. ROW 2: BIỂU ĐỒ XU HƯỚNG & PHÂN BỐ THIẾT BỊ             */}
      {/* ======================================================== */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* BIỂU ĐỒ ĐƯỜNG XU HƯỚNG (8 COLS) */}
        <div className="lg:col-span-8 p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4 flex flex-col justify-between">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-gray-800">
            <div className="flex items-center space-x-2">
              <div className="w-7 h-7 rounded-lg bg-amber-500/10 text-amber-400 flex items-center justify-center text-sm">
                <FaChartLine />
              </div>
              <div>
                <h3 className="font-bold text-sm sm:text-base text-white">
                  Biểu Đồ Xu Hướng Lượt Xem (Timeseries Trends)
                </h3>
                <p className="text-[11px] text-gray-400">
                  Lượt phát (Vàng), Khán giả duy nhất (Xanh), Đỉnh CCU (Tím)
                </p>
              </div>
            </div>

            {/* INTERVAL SWITCHER */}
            <div className="flex items-center space-x-1 bg-gray-900 p-1 rounded-xl border border-gray-800 text-xs">
              <button
                type="button"
                onClick={() => {
                  setTimeseriesInterval('hour')
                  fetchTimeseries(timeRange, 'hour')
                }}
                className={`px-3 py-1 rounded-lg font-bold transition ${
                  timeseriesInterval === 'hour'
                    ? 'bg-amber-500 text-gray-950 font-black'
                    : 'text-gray-400 hover:text-white'
                }`}
              >
                Theo Giờ (0h-23h)
              </button>
              <button
                type="button"
                onClick={() => {
                  setTimeseriesInterval('day')
                  fetchTimeseries(timeRange, 'day')
                }}
                className={`px-3 py-1 rounded-lg font-bold transition ${
                  timeseriesInterval === 'day'
                    ? 'bg-amber-500 text-gray-950 font-black'
                    : 'text-gray-400 hover:text-white'
                }`}
              >
                Theo Ngày
              </button>
            </div>
          </div>

          {timeseriesError ? (
            <div className="h-72 flex flex-col items-center justify-center text-center p-6 space-y-3 bg-gray-900/40 rounded-xl border border-rose-500/30">
              <div className="p-3 rounded-full bg-rose-500/10 text-rose-400">
                <FaExclamationCircle className="text-xl" />
              </div>
              <p className="text-rose-300 text-xs font-semibold max-w-sm">{timeseriesError}</p>
              <button
                type="button"
                onClick={() => fetchTimeseries(timeRange, timeseriesInterval)}
                className="px-4 py-2 bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black text-xs rounded-xl transition shadow-lg shadow-amber-500/20"
              >
                Thử lại biểu đồ
              </button>
            </div>
          ) : (
            <TimeseriesChart
              data={timeseriesData?.points || []}
              interval={timeseriesInterval}
            />
          )}
        </div>

        {/* PHÂN BỐ THIẾT BỊ / OS / QUỐC GIA (4 COLS) */}
        <div className="lg:col-span-4 p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4 flex flex-col justify-between">
          <div className="flex items-center justify-between pb-3 border-b border-gray-800">
            <div className="flex items-center space-x-2">
              <div className="w-7 h-7 rounded-lg bg-blue-500/10 text-blue-400 flex items-center justify-center text-sm">
                <FaChartPie />
              </div>
              <h3 className="font-bold text-sm sm:text-base text-white">Phân Bố Khán Giả</h3>
            </div>

            <div className="flex items-center space-x-1 bg-gray-900 p-1 rounded-xl border border-gray-800 text-[11px]">
              <button
                type="button"
                onClick={() => setDimensionType('device')}
                className={`px-2 py-0.5 rounded-lg font-bold transition ${
                  dimensionType === 'device' ? 'bg-amber-500 text-gray-950 font-black' : 'text-gray-400'
                }`}
              >
                Thiết bị
              </button>
              <button
                type="button"
                onClick={() => setDimensionType('os')}
                className={`px-2 py-0.5 rounded-lg font-bold transition ${
                  dimensionType === 'os' ? 'bg-amber-500 text-gray-950 font-black' : 'text-gray-400'
                }`}
              >
                Hệ điều hành
              </button>
              <button
                type="button"
                onClick={() => setDimensionType('browser')}
                className={`px-2 py-0.5 rounded-lg font-bold transition ${
                  dimensionType === 'browser' ? 'bg-amber-500 text-gray-950 font-black' : 'text-gray-400'
                }`}
              >
                Trình duyệt
              </button>
              <button
                type="button"
                onClick={() => setDimensionType('country')}
                className={`px-2 py-0.5 rounded-lg font-bold transition ${
                  dimensionType === 'country' ? 'bg-amber-500 text-gray-950 font-black' : 'text-gray-400'
                }`}
              >
                Quốc gia
              </button>
            </div>
          </div>

          <DimensionPieChart
            items={dimensionData?.items || []}
            totalViews={dimensionData?.total_views || 0}
          />
        </div>
      </div>

      {/* ======================================================== */}
      {/* 4. ROW 3: PHỄU GIỮ CHÂN KHÁN GIẢ (RETENTION FUNNEL)      */}
      {/* ======================================================== */}
      <div className="p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-3 border-b border-gray-800">
          <div>
            <h3 className="font-bold text-sm sm:text-base text-white flex items-center space-x-2">
              <span className="w-2.5 h-2.5 rounded-full bg-amber-500" />
              <span>Phễu Giữ Chân Khán Giả (Video Milestones Retention Funnel)</span>
            </h3>
            <p className="text-[11px] text-gray-400 mt-0.5">
              Tỷ lệ khán giả tiếp tục xem qua các mốc 0%, 25%, 50%, 75%, 90% và hoàn tất 100%.
            </p>
          </div>

          <div className="flex items-center space-x-2">
            <span className="text-xs text-gray-400">Tỷ lệ xem hết:</span>
            <span className="px-3 py-1 rounded-lg bg-emerald-500/20 text-emerald-400 font-black text-xs border border-emerald-500/30">
              {retentionData?.completion_rate ?? 0}%
            </span>
          </div>
        </div>

        {retentionError ? (
          <div className="h-64 flex flex-col items-center justify-center text-center p-6 space-y-3 bg-gray-900/40 rounded-xl border border-rose-500/30">
            <div className="p-3 rounded-full bg-rose-500/10 text-rose-400">
              <FaExclamationCircle className="text-xl" />
            </div>
            <p className="text-rose-300 text-xs font-semibold max-w-sm">{retentionError}</p>
            <button
              type="button"
              onClick={() => fetchRetention()}
              className="px-4 py-2 bg-gradient-to-r from-amber-500 to-amber-600 hover:brightness-110 text-gray-950 font-black text-xs rounded-xl transition shadow-lg shadow-amber-500/20"
            >
              Thử lại phễu giữ chân
            </button>
          </div>
        ) : (
          <RetentionFunnelChart
            steps={retentionData?.funnel || []}
            completionRate={retentionData?.completion_rate}
          />
        )}
      </div>

      {/* ======================================================== */}
      {/* 5. ROW 4: BẢNG XẾP HẠNG TOP PHIM & TOP TẬP PHIM THỰC TẾ   */}
      {/* ======================================================== */}
      <div className="p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-3 border-b border-gray-800">
          <div className="flex items-center space-x-3">
            <div className="w-8 h-8 rounded-lg bg-amber-500/10 text-amber-400 flex items-center justify-center text-sm shadow-md">
              <FaTrophy />
            </div>
            <div>
              <h3 className="font-bold text-sm sm:text-base text-white">
                Bảng Xếp Hạng Lượt Xem Thực Tế (DailyStats Verified)
              </h3>
              <p className="text-[11px] text-gray-400">
                100% số liệu thực tế tổng hợp từ bảng CSDL DailyStats, không dùng số liệu ảo.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* TYPE SWITCHER: MOVIES VS EPISODES */}
            <div className="flex items-center bg-gray-900 p-1 rounded-xl border border-gray-800 text-xs">
              <button
                type="button"
                onClick={() => {
                  setRankingType('movies')
                  setRankingPage(1)
                }}
                className={`px-3 py-1.5 rounded-lg font-black transition ${
                  rankingType === 'movies' ? 'bg-amber-500 text-gray-950' : 'text-gray-400 hover:text-white'
                }`}
              >
                🎬 Top Phim
              </button>
              <button
                type="button"
                onClick={() => {
                  setRankingType('episodes')
                  setRankingPage(1)
                }}
                className={`px-3 py-1.5 rounded-lg font-black transition ${
                  rankingType === 'episodes' ? 'bg-amber-500 text-gray-950' : 'text-gray-400 hover:text-white'
                }`}
              >
                📺 Top Tập Phim
              </button>
            </div>

            {/* PERIOD SWITCHER: DAY / WEEK / MONTH */}
            <div className="flex items-center bg-gray-900 p-1 rounded-xl border border-gray-800 text-xs">
              {[
                { id: 'day', label: 'Hôm nay' },
                { id: 'week', label: '7 ngày' },
                { id: 'month', label: '30 ngày' },
              ].map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => {
                    setRankingPeriod(p.id as RankingPeriod)
                    setRankingPage(1)
                  }}
                  className={`px-2.5 py-1.5 rounded-lg font-bold transition ${
                    rankingPeriod === p.id ? 'bg-gray-700 text-amber-400' : 'text-gray-400 hover:text-white'
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>

            {/* SEARCH INPUT */}
            <div className="relative flex items-center">
              <input
                type="text"
                placeholder="Tìm tên phim..."
                value={rankingSearch}
                onChange={(e) => setRankingSearch(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    setRankingPage(1)
                    setDebouncedSearch(rankingSearch)
                  }
                }}
                className="bg-gray-900 border border-gray-800 rounded-xl pl-8 pr-7 py-1.5 text-xs text-white focus:outline-none focus:border-amber-500 w-44"
              />
              <FaSearch className="absolute left-2.5 text-gray-500 text-xs pointer-events-none" />
              {rankingSearch && (
                <button
                  type="button"
                  onClick={() => {
                    setRankingSearch('')
                    setDebouncedSearch('')
                    setRankingPage(1)
                  }}
                  className="absolute right-2 text-gray-400 hover:text-white text-xs"
                >
                  ✕
                </button>
              )}
            </div>
          </div>
        </div>

        {/* RANKINGS TABLE */}
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs text-gray-300">
            <thead>
              <tr className="border-b border-gray-800/80 text-[11px] uppercase tracking-wider text-gray-400 font-bold bg-gray-900/40">
                <th className="py-3 px-3 w-16 text-center">Hạng</th>
                <th className="py-3 px-3">Nội Dung</th>
                <th className="py-3 px-3 text-right">Lượt Phát</th>
                <th className="py-3 px-3 text-right">Khán Giả (UV)</th>
                <th className="py-3 px-3 text-right">Thời Lượng Xem</th>
                {rankingType === 'movies' && <th className="py-3 px-3 text-right">Tỷ Lệ Hoàn Thành</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-800/50">
              {rankingsLoading ? (
                <tr>
                  <td colSpan={6} className="py-8 text-center text-gray-500">
                    <FaSyncAlt className="animate-spin inline-block mr-2 text-amber-500" />
                    Đang tải bảng xếp hạng...
                  </td>
                </tr>
              ) : !rankingsData?.items || rankingsData.items.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-8 text-center text-gray-500">
                    Chưa có dữ liệu xếp hạng trong kỳ đã chọn
                  </td>
                </tr>
              ) : (
                rankingsData.items.map((row: any) => (
                  <tr key={`${row.movie_id}-${row.episode_number || ''}`} className="hover:bg-gray-800/30 transition">
                    <td className="py-3 px-3 text-center">
                      {row.rank === 1 ? (
                        <span className="w-6 h-6 rounded-full bg-amber-500/20 text-amber-400 font-black inline-flex items-center justify-center border border-amber-500/40">
                          1
                        </span>
                      ) : row.rank === 2 ? (
                        <span className="w-6 h-6 rounded-full bg-slate-300/20 text-slate-200 font-black inline-flex items-center justify-center border border-slate-300/40">
                          2
                        </span>
                      ) : row.rank === 3 ? (
                        <span className="w-6 h-6 rounded-full bg-amber-700/20 text-amber-600 font-black inline-flex items-center justify-center border border-amber-700/40">
                          3
                        </span>
                      ) : (
                        <span className="text-gray-500 font-mono">{row.rank}</span>
                      )}
                    </td>

                    <td className="py-3 px-3">
                      <div className="flex items-center space-x-3">
                        <img
                          src={cdnImageUrl(row.thumb_url) || cdnAssetUrl('/images/placeholder.png')}
                          alt={row.movie_name}
                          className="w-10 h-14 object-cover rounded-lg border border-gray-800 shadow-sm flex-shrink-0"
                          onError={(e: any) => {
                            e.currentTarget.onerror = null
                            e.currentTarget.src = cdnAssetUrl('/images/placeholder.png')
                          }}
                        />
                        <div className="truncate max-w-[280px] sm:max-w-[360px]">
                          <Link href={`/movie/${encodeURIComponent(String(row.movie_slug || row.movie_id))}`}>
                            <a
                              target="_blank"
                              rel="noopener noreferrer"
                              className="font-bold text-white hover:text-amber-400 transition truncate block"
                            >
                              {row.movie_name}
                            </a>
                          </Link>
                          {row.episode_number ? (
                            <span className="text-[11px] text-amber-400 font-bold bg-amber-500/10 px-2 py-0.5 rounded mt-1 inline-block">
                              Tập {row.episode_number}
                            </span>
                          ) : (
                            <span className="text-[10px] text-gray-500 block truncate">
                              Slug: {row.movie_slug || row.movie_id}
                            </span>
                          )}
                        </div>
                      </div>
                    </td>

                    <td className="py-3 px-3 text-right font-mono font-bold text-amber-300">
                      {(row.views || 0).toLocaleString()}
                    </td>

                    <td className="py-3 px-3 text-right font-mono text-emerald-400 font-bold">
                      {(row.unique_viewers || 0).toLocaleString()}
                    </td>

                    <td className="py-3 px-3 text-right font-mono text-gray-300">
                      {row.duration_minutes ? `${row.duration_minutes} phút` : 'Chưa ghi nhận'}
                    </td>

                    {rankingType === 'movies' && (
                      <td className="py-3 px-3 text-right">
                        <div className="flex items-center justify-end space-x-2">
                          <div className="w-16 bg-gray-800 rounded-full h-1.5 overflow-hidden">
                            <div
                              className="bg-amber-500 h-1.5 rounded-full"
                              style={{ width: `${Math.min(row.completion_rate || 0, 100)}%` }}
                            />
                          </div>
                          <span className="font-mono text-gray-300 text-[11px] font-bold">
                            {row.completion_rate || 0}%
                          </span>
                        </div>
                      </td>
                    )}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* PAGINATION CONTROLS */}
        {rankingsData && rankingsData.total_pages > 1 && (
          <div className="flex items-center justify-between pt-3 border-t border-gray-800 text-xs">
            <span className="text-gray-400">
              Trang {rankingPage} / {rankingsData.total_pages} (Tổng {rankingsData.total_items} mục)
            </span>
            <div className="flex items-center space-x-2">
              <button
                type="button"
                disabled={rankingPage <= 1}
                onClick={() => setRankingPage((p) => Math.max(1, p - 1))}
                className="px-3 py-1.5 rounded-lg bg-gray-800 hover:bg-gray-700 disabled:opacity-40 text-gray-300 transition"
              >
                Trang Trước
              </button>
              <button
                type="button"
                disabled={rankingPage >= rankingsData.total_pages}
                onClick={() => setRankingPage((p) => p + 1)}
                className="px-3 py-1.5 rounded-lg bg-gray-800 hover:bg-gray-700 disabled:opacity-40 text-gray-300 transition"
              >
                Trang Sau
              </button>
            </div>
          </div>
        )}
      </div>

      {/* ======================================================== */}
      {/* 6. CỤM MÁY CHỦ STREAMING & CDN NODES                      */}
      {/* ======================================================== */}
      <div className="p-5 rounded-2xl bg-[#090A10] border border-amber-500/20 shadow-xl space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div className="flex items-center space-x-2">
            <FaServer className="text-amber-400" />
            <h3 className="font-bold text-sm sm:text-base text-white">
              Trạng Thái Cụm Máy Chủ Phát (CDN & Streaming Nodes)
            </h3>
          </div>
          <div className="flex items-center space-x-2">
            <button
              type="button"
              onClick={openAddServerModal}
              className="px-3 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 text-gray-950 text-xs font-black flex items-center space-x-1.5 shadow-md transition"
            >
              <FaPlus />
              <span>Thêm Máy Chủ</span>
            </button>
          </div>
        </div>

        <ServerCrawlControlPanel servers={servers} onJobUpdate={() => {}} />

        {servers.length === 0 ? (
          <div className="p-6 text-center text-xs text-gray-500 bg-gray-900/40 rounded-xl border border-gray-800">
            Chưa cấu hình máy chủ phụ. Mặc định phát qua máy chủ chính nội bộ.
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
            {servers.map((s: any) => (
              <div
                key={s._id}
                className="p-3.5 rounded-xl bg-gray-900/60 border border-gray-800 hover:border-amber-500/40 transition flex flex-col justify-between space-y-2.5 text-xs shadow-md"
              >
                <div className="flex items-center justify-between">
                  <div className="flex items-center space-x-2 font-bold text-white min-w-0">
                    <span
                      className={`w-2 h-2 rounded-full shrink-0 ${
                        s.status === 'online'
                          ? 'bg-emerald-500 animate-pulse'
                          : s.status === 'degraded'
                          ? 'bg-amber-500'
                          : 'bg-rose-500'
                      }`}
                    />
                    <span className="truncate">{s.name}</span>
                  </div>
                  <div className="flex items-center space-x-1.5 shrink-0">
                    {s.is_primary_metadata && (
                      <span className="text-[10px] text-emerald-300 font-extrabold px-1.5 py-0.5 rounded bg-emerald-500/20 border border-emerald-500/30">
                        Nguồn chính
                      </span>
                    )}
                    {s.adapter_type && s.adapter_type !== 'auto' && (
                      <span className="text-[10px] text-sky-300 font-bold px-1.5 py-0.5 rounded bg-sky-500/15 border border-sky-500/30">
                        {ADAPTER_TYPE_LABELS[s.adapter_type] || s.adapter_type}
                      </span>
                    )}
                    {s.display_badge && (
                      <span className="text-[10px] text-amber-300 font-extrabold px-1.5 py-0.5 rounded bg-amber-500/20 border border-amber-500/30">
                        {s.display_badge}
                      </span>
                    )}
                    <span className="text-[10px] text-gray-400 uppercase font-mono px-1.5 py-0.5 rounded bg-gray-800">
                      {s.server_type}
                    </span>
                  </div>
                </div>

                <div className="text-[11px] text-gray-400 font-mono truncate">
                  {s.code && (
                    <span className="text-amber-400/80 mr-1.5 font-semibold">[{s.code}]</span>
                  )}
                  {s.base_url || (s.config_json?.endpoint ? s.config_json.endpoint : 'Đường dẫn cục bộ')}
                </div>

                <div className="flex items-center justify-between pt-2 border-t border-gray-800 text-[11px]">
                  <div className="flex items-center space-x-1 text-gray-400">
                    <span>Ưu tiên:</span>
                    <strong className="text-white font-mono">#{s.priority}</strong>
                    <div className="flex items-center ml-1 space-x-0.5">
                      <button
                        type="button"
                        onClick={() => handleReorderPriority(s, -1)}
                        disabled={s.priority <= 1}
                        className="p-1 rounded hover:bg-gray-800 text-gray-400 hover:text-white disabled:opacity-30 disabled:cursor-not-allowed transition"
                        title="Tăng mức ưu tiên"
                      >
                        <FaArrowUp className="text-[9px]" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleReorderPriority(s, 1)}
                        className="p-1 rounded hover:bg-gray-800 text-gray-400 hover:text-white transition"
                        title="Giảm mức ưu tiên"
                      >
                        <FaArrowDown className="text-[9px]" />
                      </button>
                    </div>
                  </div>

                  <div className="flex items-center space-x-2">
                    <button
                      type="button"
                      onClick={() => handleToggleServerActive(s)}
                      className="flex items-center space-x-1 px-1.5 py-0.5 rounded hover:bg-gray-800 transition"
                      title={s.is_active !== false ? 'Nhấn để tắt máy chủ' : 'Nhấn để bật máy chủ'}
                    >
                      {s.is_active !== false ? (
                        <>
                          <FaToggleOn className="text-emerald-400 text-base" />
                          <span className="text-emerald-400 text-[10px] font-bold">Bật</span>
                        </>
                      ) : (
                        <>
                          <FaToggleOff className="text-gray-500 text-base" />
                          <span className="text-gray-500 text-[10px] font-semibold">Tắt</span>
                        </>
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={() => openEditServerModal(s)}
                      className="p-1 text-gray-400 hover:text-amber-400 transition"
                      title="Chỉnh sửa"
                    >
                      <FaEdit />
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDeleteServer(s)}
                      className="p-1 text-gray-400 hover:text-rose-400 transition"
                      title="Xóa máy chủ"
                    >
                      <FaTrash />
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* ======================================================== */}
      {/* 7. ROW 6: CHỈ SỐ NỘI DUNG & BÁO LỖI KHẨN CẤP             */}
      {/* ======================================================== */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-8 grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div className="p-3.5 rounded-xl bg-gray-900/60 border border-gray-800 flex items-center space-x-3">
            <div className="w-9 h-9 rounded-lg bg-amber-500/10 text-amber-400 flex items-center justify-center text-base">
              <FaFilm />
            </div>
            <div>
              <div className="text-xs text-gray-400">Phim Lẻ (Single)</div>
              <div className="text-base font-black text-white">{totals.single} bộ</div>
            </div>
          </div>

          <div className="p-3.5 rounded-xl bg-gray-900/60 border border-gray-800 flex items-center space-x-3">
            <div className="w-9 h-9 rounded-lg bg-blue-500/10 text-blue-400 flex items-center justify-center text-base">
              <FaTv />
            </div>
            <div>
              <div className="text-xs text-gray-400">Phim Bộ (Series)</div>
              <div className="text-base font-black text-white">{totals.series} bộ</div>
            </div>
          </div>

          <div className="p-3.5 rounded-xl bg-gray-900/60 border border-gray-800 flex items-center space-x-3">
            <div className="w-9 h-9 rounded-lg bg-emerald-500/10 text-emerald-400 flex items-center justify-center text-base">
              <FaBolt />
            </div>
            <div>
              <div className="text-xs text-gray-400">Tập Mới Hôm Nay</div>
              <div className="text-base font-black text-emerald-400">+{totals.episodes_today} tập</div>
            </div>
          </div>

          <div className="p-3.5 rounded-xl bg-gray-900/60 border border-gray-800 flex items-center space-x-3">
            <div className="w-9 h-9 rounded-lg bg-purple-500/10 text-purple-400 flex items-center justify-center text-base">
              <FaUsers />
            </div>
            <div>
              <div className="text-xs text-gray-400">Tổng Thành Viên</div>
              <div className="text-base font-black text-white">{totals.users} tài khoản</div>
            </div>
          </div>
        </div>

        {/* BÁO LỖI KHẨN CẤP (4 COLS) */}
        <div className="lg:col-span-4 p-4 rounded-xl bg-[#090A10] border border-rose-500/25 shadow-xl space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="font-bold text-xs text-rose-300 flex items-center space-x-1.5">
              <FaExclamationCircle className="text-rose-500" />
              <span>Báo Lỗi Chờ Xử Lý ({pendingReportsCount})</span>
            </h3>
            <button
              onClick={() => onSwitchTab('feedback')}
              className="text-[11px] text-rose-400 hover:underline"
            >
              Xem tất cả
            </button>
          </div>

          {urgentReports.length === 0 ? (
            <div className="p-4 text-center text-xs text-gray-400 bg-gray-900/30 rounded-xl border border-gray-800">
              <FaCheckCircle className="text-emerald-400 text-lg mx-auto mb-1" />
              <span>Không có báo lỗi tồn đọng!</span>
            </div>
          ) : (
            <div className="space-y-2">
              {urgentReports.slice(0, 2).map((r: any) => (
                <div
                  key={r._id}
                  onClick={() => onSwitchTab('feedback')}
                  className="p-2.5 rounded-xl bg-rose-950/20 border border-rose-500/30 hover:border-rose-500 cursor-pointer transition text-xs space-y-1"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-white truncate max-w-[150px]">{r.movie_name}</span>
                    <span className="text-[9px] text-rose-400 bg-rose-500/20 px-1.5 py-0.5 rounded font-black">
                      {r.issue_type_display || 'Lỗi phát'}
                    </span>
                  </div>
                  <div className="text-gray-400 text-[10px] truncate">
                    {r.episode_name} - {r.description || 'Không phát được video'}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* ======================================================== */}
      {/* MODAL CẤU HÌNH MÁY CHỦ (SERVER NODE)                    */}
      {/* ======================================================== */}
      {showServerModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm animate-fade-in">
          <div className="w-full max-w-xl max-h-[90vh] overflow-y-auto bg-[#0E1017] border border-amber-500/30 rounded-2xl shadow-2xl p-6 space-y-5 text-gray-200">
            <div className="flex items-center justify-between pb-3 border-b border-gray-800">
              <div className="flex items-center space-x-2">
                <FaServer className="text-amber-400" />
                <h3 className="font-bold text-base text-white">
                  {editingServer ? 'Chỉnh Sửa Máy Chủ Phát' : 'Thêm Cụm Máy Chủ Mới'}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setShowServerModal(false)}
                className="text-gray-400 hover:text-white p-1 rounded-lg hover:bg-gray-800 transition"
              >
                <FaTimes />
              </button>
            </div>

            <form onSubmit={handleSaveServer} className="space-y-4 text-xs">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Tên Máy Chủ *</label>
                  <input
                    type="text"
                    required
                    placeholder="VD: MeoPhim VIP HLS hoặc CDN Singapore"
                    value={serverForm.name}
                    onChange={(e) => setServerForm({ ...serverForm, name: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-amber-500 transition"
                  />
                </div>
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Mã Định Danh (Slug/Code)</label>
                  <input
                    type="text"
                    placeholder="VD: vip_hls_01 hoặc embed_backup"
                    value={serverForm.code}
                    onChange={(e) => setServerForm({ ...serverForm, code: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-amber-500 transition font-mono"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Loại Máy Chủ (Server Type) *</label>
                  <select
                    value={serverForm.server_type}
                    onChange={(e) => {
                      const nextType = e.target.value
                      const badgeMap: { [key: string]: string } = {
                        direct_hls: 'HLS',
                        direct_mp4: 'MP4',
                        embed_iframe: 'Embed',
                        external_api: 'API',
                      }
                      setServerForm({
                        ...serverForm,
                        server_type: nextType,
                        display_badge: badgeMap[nextType] || serverForm.display_badge,
                      })
                    }}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-amber-500 transition"
                  >
                    <option value="direct_hls">Direct HLS (.m3u8 CDN)</option>
                    <option value="direct_mp4">Direct MP4 / Fast Storage</option>
                    <option value="embed_iframe">Embed Iframe Gateway</option>
                    <option value="external_api">3rd-Party API (SSRF Protected)</option>
                  </select>
                </div>

                <div>
                  <label className="block text-gray-400 font-bold mb-1">Display Badge (Huy Hiệu)</label>
                  <div className="space-y-1.5">
                    <input
                      type="text"
                      placeholder="VD: VIP, HLS, Dự Phòng, Nhanh..."
                      value={serverForm.display_badge}
                      onChange={(e) => setServerForm({ ...serverForm, display_badge: e.target.value })}
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:outline-none focus:border-amber-500 transition text-xs font-bold"
                    />
                    <div className="flex flex-wrap gap-1">
                      {['VIP', 'HLS', 'Dự Phòng', 'Nhanh', 'MP4', 'Embed', 'API'].map((badge) => (
                        <button
                          key={badge}
                          type="button"
                          onClick={() => setServerForm({ ...serverForm, display_badge: badge })}
                          className={`px-1.5 py-0.5 rounded text-[10px] font-bold transition ${
                            serverForm.display_badge === badge
                              ? 'bg-amber-500 text-gray-950 font-black'
                              : 'bg-gray-800 hover:bg-gray-700 text-gray-300'
                          }`}
                        >
                          {badge}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              </div>

              <div>
                <label className="block text-gray-400 font-bold mb-1">Base URL / Endpoint gốc</label>
                <input
                  type="text"
                  placeholder="VD: https://stream.meophim.vip/ hoặc https://api.source.com/resolve"
                  value={serverForm.base_url}
                  onChange={(e) => setServerForm({ ...serverForm, base_url: e.target.value })}
                  className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-amber-500 transition font-mono text-[11px]"
                />
                <p className="text-[10px] text-gray-500 mt-1">
                  Đường dẫn prefix CDN hoặc URL endpoint của nhà cung cấp luồng phát.
                </p>
              </div>

              {serverForm.server_type === 'external_api' && (
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="text-gray-400 font-bold">Cấu Hình External API (Config JSON)</label>
                    <span className="text-[10px] text-amber-400 font-mono">SSRF Protected</span>
                  </div>
                  <textarea
                    rows={4}
                    value={serverForm.config_json_raw}
                    onChange={(e) => setServerForm({ ...serverForm, config_json_raw: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl p-3 text-white font-mono text-[11px] focus:outline-none focus:border-amber-500 transition"
                    placeholder='{\n  "endpoint": "https://api.partner.com/stream",\n  "slug_param": "slug",\n  "episode_param": "ep"\n}'
                  />
                  <p className="text-[10px] text-gray-500 mt-1">
                    Hỗ trợ tham số <code>endpoint</code>, <code>slug_param</code>, <code>episode_param</code>, và template <code>{'{slug}'}</code>, <code>{'{ep}'}</code>.
                  </p>
                </div>
              )}

              {/* PLUGGABLE PROVIDER ADAPTER SETTINGS */}
              <div className="p-3.5 rounded-xl bg-gray-900/50 border border-amber-500/20 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-black uppercase tracking-wider text-amber-400">
                    Cấu Hình Provider Adapter &amp; Metadata
                  </span>
                  <span className="text-[10px] text-gray-500">Pluggable Multi-Source</span>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-gray-400 font-bold mb-1">Bộ Chuyển Đổi (Adapter Type)</label>
                    <select
                      value={serverForm.adapter_type}
                      onChange={(e) => setServerForm({ ...serverForm, adapter_type: e.target.value })}
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-amber-500 transition"
                    >
                      <option value="auto">Tự nhận diện (Auto)</option>
                      <option value="kkphim_v3">KKPhim v3</option>
                      <option value="ophim_v1">OPhim v1</option>
                      <option value="nguonc_v1">NguonC v1</option>
                      <option value="generic_json">API JSON Tùy chỉnh (Generic JSON)</option>
                      <option value="manual">Thủ công / Tự host (Manual)</option>
                    </select>
                  </div>

                  <div>
                    <label className="block text-gray-400 font-bold mb-1">Chế Độ Khổ Ảnh (Orientation Mode)</label>
                    <select
                      value={serverForm.image_orientation_mode}
                      onChange={(e) => setServerForm({ ...serverForm, image_orientation_mode: e.target.value })}
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-amber-500 transition"
                    >
                      <option value="auto">Tự động (Auto)</option>
                      <option value="standard">Poster dọc / Thumb ngang chuẩn (Standard)</option>
                      <option value="kkphim_inverted">KKPhim đảo ngược (Inverted)</option>
                    </select>
                  </div>
                </div>

                <div>
                  <label className="block text-gray-400 font-bold mb-1">
                    Image Base URL (Tùy chọn cho đường dẫn ảnh tương đối)
                  </label>
                  <input
                    type="text"
                    placeholder="VD: https://img.ophim.live/uploads/movies/"
                    value={serverForm.image_base_url}
                    onChange={(e) => setServerForm({ ...serverForm, image_base_url: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2 text-white focus:outline-none focus:border-amber-500 transition font-mono text-[11px]"
                  />
                  <p className="text-[10px] text-gray-500 mt-1">
                    Prefix CDN ảnh cho nhà cung cấp này nếu API chỉ trả về đường dẫn tương đối.
                  </p>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-gray-400 font-bold mb-1">Bộ Lọc Xóa Quảng Cáo HLS (Ad Filter Profile)</label>
                    <select
                      value={serverForm.hls_ad_filter_profile}
                      onChange={(e) => setServerForm({ ...serverForm, hls_ad_filter_profile: e.target.value })}
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-amber-500 transition"
                    >
                      <option value="kkphim">Bộ lọc QC KKPhim (Clone chuẩn Server 1)</option>
                      <option value="auto">Tự động theo Adapter (Auto)</option>
                      <option value="none">Không lọc (Nguyên bản)</option>
                    </select>
                  </div>

                  <div className="flex items-end pb-1">
                    <div className="w-full p-2.5 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-[11px] text-emerald-300 leading-snug">
                      <span className="font-bold block">
                        ✓ Tự động đồng bộ Control Video &amp; Clone bộ lọc xóa quảng cáo từ Server 1 (Server chính)
                      </span>
                      <span className="text-[10px] text-emerald-200/80">
                        Profile Server 1 hiện tại: <code className="font-mono font-bold">{getPrimaryServer1AdFilterProfile()}</code> • Mọi server đều dùng chung trình phát MeoPhimCinemaPlayer.
                      </span>
                    </div>
                  </div>
                </div>

                <label className="inline-flex items-center space-x-2 cursor-pointer pt-0.5">
                  <input
                    type="checkbox"
                    checked={serverForm.is_primary_metadata}
                    onChange={(e) => setServerForm({ ...serverForm, is_primary_metadata: e.target.checked })}
                    className="rounded border-gray-700 text-amber-500 focus:ring-0"
                  />
                  <span className="font-bold text-gray-200">
                    Nguồn chính cập nhật thông tin &amp; ảnh phim
                  </span>
                </label>

                {serverForm.adapter_type === 'generic_json' && (
                  <div>
                    <div className="flex items-center justify-between mb-1">
                      <label className="text-gray-400 font-bold">Provider Config (JSON Schema Mapping)</label>
                      <span className="text-[10px] text-sky-400 font-mono">generic_json</span>
                    </div>
                    <textarea
                      rows={8}
                      value={serverForm.provider_config_raw}
                      onChange={(e) => setServerForm({ ...serverForm, provider_config_raw: e.target.value })}
                      className="w-full bg-gray-900 border border-gray-800 rounded-xl p-3 text-white font-mono text-[11px] focus:outline-none focus:border-amber-500 transition"
                      placeholder={DEFAULT_PROVIDER_CONFIG_TEMPLATE}
                    />
                    <p className="text-[10px] text-gray-500 mt-1">
                      Khai báo <code>recent_endpoint</code>, <code>detail_endpoint</code>, <code>items_path</code>, <code>movie_path</code>, <code>slug_path</code>, <code>name_path</code>, <code>origin_name_path</code>, <code>poster_path</code>, <code>thumb_path</code>, <code>episodes_path</code>, <code>ep_m3u8_path</code>, <code>ep_embed_path</code>.
                    </p>
                  </div>
                )}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-center">
                <div>
                  <label className="block text-gray-400 font-bold mb-1">Độ Ưu Tiên (1 = Cao nhất)</label>
                  <input
                    type="number"
                    min="1"
                    max="99"
                    value={serverForm.priority}
                    onChange={(e) => setServerForm({ ...serverForm, priority: parseInt(e.target.value) || 1 })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-amber-500 transition"
                  />
                </div>

                <div>
                  <label className="block text-gray-400 font-bold mb-1">Trạng Thái Ban Đầu</label>
                  <select
                    value={serverForm.status}
                    onChange={(e) => setServerForm({ ...serverForm, status: e.target.value })}
                    className="w-full bg-gray-900 border border-gray-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-amber-500 transition"
                  >
                    <option value="online">Online (Hoạt động tốt)</option>
                    <option value="degraded">Degraded (Tải chậm)</option>
                    <option value="offline">Offline (Bảo trì / Ngắt)</option>
                  </select>
                </div>

                <div className="pt-4 sm:pt-5">
                  <label className="inline-flex items-center space-x-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={serverForm.is_active}
                      onChange={(e) => setServerForm({ ...serverForm, is_active: e.target.checked })}
                      className="rounded border-gray-700 text-amber-500 focus:ring-0"
                    />
                    <span className="font-bold text-gray-300">Kích hoạt chuyển hướng</span>
                  </label>
                </div>
              </div>

              {/* TEST KẾT NỐI / THỬ RESOLVE */}
              <div className="pt-2 border-t border-gray-800/80">
                <div className="flex items-center justify-between">
                  <button
                    type="button"
                    disabled={testingConnection}
                    onClick={handleTestConnection}
                    className="px-3.5 py-2 rounded-xl bg-blue-600/20 hover:bg-blue-600/30 border border-blue-500/40 text-blue-300 font-bold flex items-center space-x-1.5 transition text-xs cursor-pointer disabled:opacity-50"
                  >
                    <FaFlask className={testingConnection ? 'animate-spin' : ''} />
                    <span>{testingConnection ? 'Đang Thử Kết Nối...' : 'Test Kết Nối / Thử Resolve'}</span>
                  </button>
                  {testResult && (
                    <span
                      className={`text-[11px] font-semibold px-2 py-0.5 rounded ${
                        testResult.success
                          ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                          : 'bg-rose-500/20 text-rose-300 border border-rose-500/30'
                      }`}
                    >
                      {testResult.success ? 'Thành công' : 'Thất bại'}
                    </span>
                  )}
                </div>

                {testResult && (
                  <div
                    className={`mt-2 p-2.5 rounded-xl border text-[11px] font-mono leading-relaxed break-all ${
                      testResult.success
                        ? 'bg-emerald-950/20 border-emerald-500/30 text-emerald-300'
                        : 'bg-rose-950/20 border-rose-500/30 text-rose-300'
                    }`}
                  >
                    {testResult.message}
                  </div>
                )}
              </div>

              <div className="pt-4 border-t border-gray-800 flex items-center justify-end space-x-2">
                <button
                  type="button"
                  onClick={() => setShowServerModal(false)}
                  className="px-4 py-2 rounded-xl bg-gray-800 hover:bg-gray-700 text-gray-300 font-bold transition"
                >
                  Hủy Bỏ
                </button>
                <button
                  type="submit"
                  disabled={savingServer}
                  className="px-5 py-2 rounded-xl bg-amber-500 hover:bg-amber-400 text-gray-950 font-black transition shadow-lg shadow-amber-500/25 flex items-center space-x-1.5"
                >
                  <FaCheckCircle />
                  <span>{savingServer ? 'Đang Lưu...' : editingServer ? 'Cập Nhật' : 'Thêm Máy Chủ'}</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}

export default DashboardModule
