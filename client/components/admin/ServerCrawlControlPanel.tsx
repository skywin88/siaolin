import React, { useState, useEffect, useRef } from 'react'
import api, { extractApiError } from 'utils/api'
import {
  FaCloudDownloadAlt,
  FaSyncAlt,
  FaPause,
  FaPlay,
  FaStop,
  FaCheckCircle,
  FaExclamationTriangle,
  FaTimesCircle,
  FaServer,
  FaInfoCircle,
} from 'react-icons/fa'

export interface ServerCrawlControlPanelProps {
  nodeId?: string
  nodeName?: string
  servers?: any[]
  compact?: boolean
  onJobUpdate?: () => void
}

export interface CrawlJobInfo {
  id: number | string
  node_id: string
  node_name: string
  crawl_mode: string
  status: 'pending' | 'running' | 'paused' | 'completed' | 'failed' | 'cancelled'
  current_page: number
  total_pages: number
  items_processed: number
  items_success: number
  items_failed: number
  error_log?: Array<{ time: string; error: string }>
  checkpoint_data?: any
  created_at?: string
  updated_at?: string
  completed_at?: string
}

export const ServerCrawlControlPanel: React.FC<ServerCrawlControlPanelProps> = ({
  nodeId,
  nodeName,
  servers = [],
  compact = false,
  onJobUpdate,
}) => {
  const [selectedNodeId, setSelectedNodeId] = useState<string>(nodeId || '')
  const [activeJob, setActiveJob] = useState<CrawlJobInfo | null>(null)
  const [startingMode, setStartingMode] = useState<string | null>(null)
  const [actionLoading, setActionLoading] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [showErrors, setShowErrors] = useState<boolean>(false)

  const pollingTimerRef = useRef<NodeJS.Timeout | null>(null)

  const normalizeCrawlJob = (raw: any): CrawlJobInfo | null => {
    if (!raw || typeof raw !== 'object') return null
    const resolvedId = raw.id ?? raw.job_id
    if (resolvedId === undefined || resolvedId === null) return null
    return {
      ...raw,
      id: resolvedId,
    } as CrawlJobInfo
  }

  const formatCrawlError = (err: any, fallback: string): string => {
    const status = Number(err?.status || err?.response?.status || 0)
    const rawDetail =
      (typeof err?.detail === 'string' && err.detail.trim()) ||
      (typeof err?.response?.data?.detail === 'string' && err.response.data.detail.trim()) ||
      (typeof err?.message === 'string' && err.message.trim()) ||
      ''

    const looksLikeHtml = /<(?:!doctype|html|head|body|title|h1|div|p)\b/i.test(rawDetail)
    if (looksLikeHtml) {
      if (status === 502 || status === 503 || status === 504) {
        return `Máy chủ tạm thời quá tải hoặc đang khởi động lại (HTTP ${status}). Vui lòng thử lại sau giây lát.`
      }
      if (status === 404) {
        return 'Không tìm thấy endpoint API cào dữ liệu (HTTP 404). Vui lòng kiểm tra cấu hình backend.'
      }
      if (status === 401 || status === 403) {
        return `Phiên quản trị đã hết hạn hoặc không đủ quyền thực hiện (HTTP ${status}).`
      }
      if (status >= 500) {
        return `Máy chủ gặp lỗi nội bộ (HTTP ${status}). Vui lòng kiểm tra log backend.`
      }
      return 'Máy chủ trả về phản hồi lỗi dạng HTML thay vì JSON. Vui lòng kiểm tra kết nối backend.'
    }

    const extracted = extractApiError(err)
    if (extracted && !/<(?:!doctype|html|head|body|title|h1)\b/i.test(extracted)) {
      return extracted
    }
    return status ? `${fallback} (HTTP ${status})` : fallback
  }

  // Initialize selected node
  useEffect(() => {
    if (nodeId) {
      setSelectedNodeId(nodeId)
    } else if (servers && servers.length > 0 && !selectedNodeId) {
      const primary = servers.find((s) => s.is_primary_metadata) || servers[0]
      if (primary) {
        setSelectedNodeId(primary._id || primary.code || '')
      }
    }
  }, [nodeId, servers, selectedNodeId])

  // Fetch recent active job for selected node
  const fetchActiveJob = async () => {
    try {
      const targetParam = selectedNodeId ? `?node_id=${encodeURIComponent(selectedNodeId)}&limit=1` : '?limit=1'
      const res = await api.get(`/api/admin/servers/crawl-jobs/${targetParam}`)
      if (Array.isArray(res.data) && res.data.length > 0) {
        const latest = normalizeCrawlJob(res.data[0])
        if (latest) setActiveJob(latest)
      }
    } catch {
      // Quiet fail on initial poll
    }
  }

  // Poll status of active job
  const pollJobStatus = async (jobId: string | number) => {
    try {
      const res = await api.get(`/api/admin/servers/crawl-jobs/${jobId}/status/`)
      const normalized = normalizeCrawlJob(res.data)
      if (normalized) {
        setActiveJob(normalized)
        if (onJobUpdate) onJobUpdate()
        if (normalized.status === 'completed' || normalized.status === 'failed' || normalized.status === 'cancelled') {
          if (pollingTimerRef.current) {
            clearInterval(pollingTimerRef.current)
            pollingTimerRef.current = null
          }
        }
      }
    } catch (err: any) {
      const status = Number(err?.status || 0)
      if (status === 401 || status === 403 || status === 404) {
        setErrorMsg(formatCrawlError(err, 'Không thể theo dõi tiến độ tác vụ cào.'))
        if (pollingTimerRef.current) {
          clearInterval(pollingTimerRef.current)
          pollingTimerRef.current = null
        }
      }
    }
  }

  // Start polling effect
  useEffect(() => {
    fetchActiveJob()
  }, [selectedNodeId])

  const activeJobId = activeJob?.id ?? (activeJob as any)?.job_id
  useEffect(() => {
    if (activeJob && activeJobId && (activeJob.status === 'running' || activeJob.status === 'pending')) {
      if (!pollingTimerRef.current) {
        pollingTimerRef.current = setInterval(() => {
          pollJobStatus(activeJobId)
        }, 2000)
      }
    } else {
      if (pollingTimerRef.current) {
        clearInterval(pollingTimerRef.current)
        pollingTimerRef.current = null
      }
    }

    return () => {
      if (pollingTimerRef.current) {
        clearInterval(pollingTimerRef.current)
        pollingTimerRef.current = null
      }
    }
  }, [activeJob?.status, activeJobId])

  // Trigger crawl job (handles 201 Created & 202 Accepted smoothly)
  const handleStartCrawl = async (mode: 'full' | 'missing_episodes') => {
    setErrorMsg(null)
    const target = selectedNodeId || nodeId
    if (!target) {
      setErrorMsg('Vui lòng chọn hoặc cấu hình một máy chủ trước khi bắt đầu cào.')
      return
    }

    setStartingMode(mode)
    try {
      const payload = {
        mode,
        reverse: mode === 'full',
      }
      const res = await api.post(`/api/admin/servers/${target}/crawl/`, payload)
      const createdJobId = res.data?.job_id ?? res.data?.id
      if (createdJobId !== undefined && createdJobId !== null) {
        const nextJob: CrawlJobInfo = {
          id: createdJobId,
          node_id: res.data?.node_id || target,
          node_name: res.data?.node_name || nodeName || '',
          crawl_mode: res.data?.crawl_mode || mode,
          status: (res.data?.status as CrawlJobInfo['status']) || 'pending',
          current_page: res.data?.current_page || 1,
          total_pages: res.data?.total_pages || 1,
          items_processed: res.data?.items_processed || 0,
          items_success: res.data?.items_success || 0,
          items_failed: res.data?.items_failed || 0,
        }
        setActiveJob(nextJob)
        if (onJobUpdate) onJobUpdate()
        // Immediate poll kick-off for 201/202 async jobs
        setTimeout(() => {
          pollJobStatus(createdJobId)
        }, 600)
      } else {
        await fetchActiveJob()
        if (onJobUpdate) onJobUpdate()
      }
    } catch (err: any) {
      setErrorMsg(formatCrawlError(err, 'Không thể khởi chạy tác vụ cào.'))
    } finally {
      setStartingMode(null)
    }
  }

  // Control crawl job (pause / resume / cancel)
  const handleControl = async (action: 'pause' | 'resume' | 'cancel') => {
    if (!activeJob) return
    const jId = activeJob.id || (activeJob as any).job_id
    setActionLoading(action)
    try {
      const res = await api.post(`/api/admin/servers/crawl-jobs/${jId}/control/`, { action })
      if (res.data) {
        setActiveJob((prev) =>
          prev
            ? {
                ...prev,
                id: prev.id ?? (prev as any).job_id ?? jId,
                status: res.data.status || prev.status,
              }
            : null
        )
        if (onJobUpdate) onJobUpdate()
      }
    } catch (err: any) {
      setErrorMsg(formatCrawlError(err, `Thao tác ${action} thất bại.`))
    } finally {
      setActionLoading(null)
    }
  }

  const isJobActive = activeJob && (activeJob.status === 'running' || activeJob.status === 'pending')
  const isJobPaused = activeJob && activeJob.status === 'paused'

  // Progress percentage calculation
  const totalPages = Math.max(1, activeJob?.total_pages || 1)
  const currentPage = Math.max(1, activeJob?.current_page || 1)
  let progressPercent = 0
  if (activeJob) {
    if (activeJob.crawl_mode === 'missing_episodes') {
      progressPercent = activeJob.status === 'completed' ? 100 : Math.min(95, (activeJob.items_processed * 2))
    } else {
      progressPercent = Math.min(100, Math.round((currentPage / totalPages) * 100))
    }
  }

  return (
    <div className={`p-4 rounded-2xl bg-[#090A10] border border-amber-500/30 shadow-xl space-y-4 ${compact ? 'text-xs' : ''}`}>
      {/* Header and Server Selector */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-gray-800">
        <div className="flex items-center space-x-2">
          <FaServer className="text-amber-400 text-lg" />
          <div>
            <h4 className="font-black text-sm text-white">
              Điều Khiển Cào Toàn Bộ Kho Phim & Quét Bù Tập
            </h4>
            <p className="text-[11px] text-gray-400">
              Quét vét đảo chiều (reverse pagination), tự động bù tập mọi luồng âm thanh không gián đoạn
            </p>
          </div>
        </div>

        {servers.length > 1 && !nodeId && (
          <div className="flex items-center space-x-2">
            <span className="text-gray-400 text-xs font-semibold">Máy chủ:</span>
            <select
              value={selectedNodeId}
              onChange={(e) => setSelectedNodeId(e.target.value)}
              disabled={isJobActive || isJobPaused}
              className="bg-gray-900 border border-gray-700 rounded-lg px-2.5 py-1 text-xs text-white focus:outline-none focus:border-amber-400"
            >
              {servers.map((s: any) => (
                <option key={s._id} value={s._id}>
                  {s.name} {s.is_primary_metadata ? '(Chính)' : ''}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      {/* Error alert if any */}
      {errorMsg && (
        <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-rose-300 text-xs flex items-center justify-between">
          <div className="flex items-center space-x-2">
            <FaExclamationTriangle className="shrink-0 text-rose-400" />
            <span>{errorMsg}</span>
          </div>
          <button
            type="button"
            onClick={() => setErrorMsg(null)}
            className="text-gray-400 hover:text-white"
          >
            ×
          </button>
        </div>
      )}

      {/* Action Buttons: Full Catalog & Sync Missing Episodes */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <button
          type="button"
          disabled={isJobActive || Boolean(startingMode)}
          onClick={() => handleStartCrawl('full')}
          className="py-2.5 px-4 rounded-xl bg-gradient-to-r from-amber-500 to-amber-600 hover:from-amber-400 hover:to-amber-500 text-gray-950 font-black text-xs transition shadow-lg shadow-amber-500/20 flex items-center justify-center space-x-2 disabled:opacity-50 cursor-pointer"
        >
          {startingMode === 'full' ? (
            <FaSyncAlt className="animate-spin text-sm" />
          ) : (
            <FaCloudDownloadAlt className="text-sm" />
          )}
          <span>Cào toàn bộ phim (Full Catalog)</span>
        </button>

        <button
          type="button"
          disabled={isJobActive || Boolean(startingMode)}
          onClick={() => handleStartCrawl('missing_episodes')}
          title="Quét bù tập thiếu và cào lại các phim bị lệch bản Lồng Tiếng / Thuyết Minh"
          className="py-2.5 px-4 rounded-xl bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white font-black text-xs transition shadow-lg shadow-blue-500/20 flex items-center justify-center space-x-2 disabled:opacity-50 cursor-pointer"
        >
          {startingMode === 'missing_episodes' ? (
            <FaSyncAlt className="animate-spin text-sm" />
          ) : (
            <FaSyncAlt className="text-sm" />
          )}
          <span>Quét bù tập thiếu (Cào lại cả phim lệch Lồng Tiếng / Thuyết Minh)</span>
        </button>
      </div>

      {/* Realtime Progress Bar & Status Indicator */}
      {activeJob && (
        <div className="p-4 rounded-xl bg-gray-900/80 border border-gray-800 space-y-3 mt-3">
          <div className="flex items-center justify-between text-xs">
            <div className="flex items-center space-x-2">
              <span className="text-gray-400 font-semibold">Trạng thái:</span>
              <span
                className={`px-2 py-0.5 rounded-full text-[11px] font-black uppercase flex items-center space-x-1 ${
                  activeJob.status === 'running'
                    ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 animate-pulse'
                    : activeJob.status === 'paused'
                    ? 'bg-amber-500/20 text-amber-300 border border-amber-500/40'
                    : activeJob.status === 'completed'
                    ? 'bg-blue-500/20 text-blue-300 border border-blue-500/40'
                    : activeJob.status === 'cancelled'
                    ? 'bg-gray-700 text-gray-300'
                    : 'bg-rose-500/20 text-rose-300 border border-rose-500/40'
                }`}
              >
                {activeJob.status === 'running' && <FaSyncAlt className="animate-spin text-[10px]" />}
                {activeJob.status === 'paused' && <FaPause className="text-[10px]" />}
                {activeJob.status === 'completed' && <FaCheckCircle className="text-[10px]" />}
                {activeJob.status === 'cancelled' && <FaTimesCircle className="text-[10px]" />}
                <span>
                  {activeJob.status === 'running'
                    ? 'Đang Cào'
                    : activeJob.status === 'paused'
                    ? 'Tạm Dừng'
                    : activeJob.status === 'completed'
                    ? 'Hoàn Thành'
                    : activeJob.status === 'cancelled'
                    ? 'Đã Hủy'
                    : 'Thất Bại'}
                </span>
              </span>
              <span className="text-gray-500 text-[11px]">
                (Job #{activeJob.id || (activeJob as any).job_id} - {activeJob.crawl_mode})
              </span>
            </div>

            {/* Control Buttons (Pause / Resume / Cancel) */}
            <div className="flex items-center space-x-2">
              {activeJob.status === 'running' && (
                <button
                  type="button"
                  disabled={actionLoading === 'pause'}
                  onClick={() => handleControl('pause')}
                  className="px-2.5 py-1 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 text-[11px] font-bold flex items-center space-x-1 transition disabled:opacity-50"
                  title="Tạm dừng cào"
                >
                  <FaPause className="text-[10px]" />
                  <span>Tạm dừng</span>
                </button>
              )}

              {activeJob.status === 'paused' && (
                <button
                  type="button"
                  disabled={actionLoading === 'resume'}
                  onClick={() => handleControl('resume')}
                  className="px-2.5 py-1 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-300 border border-emerald-500/40 text-[11px] font-bold flex items-center space-x-1 transition disabled:opacity-50"
                  title="Tiếp tục cào"
                >
                  <FaPlay className="text-[10px]" />
                  <span>Tiếp tục</span>
                </button>
              )}

              {(activeJob.status === 'running' || activeJob.status === 'paused') && (
                <button
                  type="button"
                  disabled={actionLoading === 'cancel'}
                  onClick={() => handleControl('cancel')}
                  className="px-2.5 py-1 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 text-rose-300 border border-rose-500/40 text-[11px] font-bold flex items-center space-x-1 transition disabled:opacity-50"
                  title="Hủy bỏ tác vụ"
                >
                  <FaStop className="text-[10px]" />
                  <span>Hủy bỏ</span>
                </button>
              )}
            </div>
          </div>

          {/* Progress Bar Visual */}
          <div className="w-full bg-gray-950 rounded-full h-3 overflow-hidden border border-gray-800 p-0.5">
            <div
              className={`h-full rounded-full transition-all duration-500 ${
                activeJob.status === 'completed'
                  ? 'bg-blue-500'
                  : activeJob.status === 'paused'
                  ? 'bg-amber-500'
                  : 'bg-gradient-to-r from-amber-400 to-emerald-400'
              }`}
              style={{ width: `${Math.max(3, progressPercent)}%` }}
            />
          </div>

          {/* Detailed Counts */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px] pt-1">
            <div className="flex flex-col">
              <span className="text-gray-400">Trang hiện tại:</span>
              <span className="text-white font-mono font-bold">
                {activeJob.current_page} / {activeJob.total_pages || '?'}
              </span>
            </div>
            <div className="flex flex-col">
              <span className="text-gray-400">Đã xử lý:</span>
              <span className="text-white font-mono font-bold">
                {activeJob.items_processed} phim
              </span>
            </div>
            <div className="flex flex-col">
              <span className="text-gray-400">Thành công:</span>
              <span className="text-emerald-400 font-mono font-bold">
                {activeJob.items_success} phim
              </span>
            </div>
            <div className="flex flex-col">
              <span className="text-gray-400">Lỗi / Bỏ qua:</span>
              <span className="text-rose-400 font-mono font-bold">
                {activeJob.items_failed}
              </span>
            </div>
          </div>

          {/* Error log toggle if errors present */}
          {activeJob.error_log && activeJob.error_log.length > 0 && (
            <div className="pt-2 border-t border-gray-800">
              <button
                type="button"
                onClick={() => setShowErrors(!showErrors)}
                className="text-[11px] text-amber-400 hover:underline flex items-center space-x-1"
              >
                <FaInfoCircle />
                <span>
                  {showErrors ? 'Ẩn nhật ký lỗi' : `Xem ${activeJob.error_log.length} lỗi phát sinh gần đây`}
                </span>
              </button>

              {showErrors && (
                <div className="mt-2 p-2 bg-gray-950 rounded-lg max-h-32 overflow-y-auto space-y-1 font-mono text-[10px] text-rose-300">
                  {activeJob.error_log.map((e, idx) => (
                    <div key={idx} className="truncate">
                      [{new Date(e.time).toLocaleTimeString()}]: {e.error}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export default ServerCrawlControlPanel
