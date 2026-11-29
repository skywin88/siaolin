import React from 'react'
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  BarChart,
  Bar,
  PieChart,
  Pie,
  Cell,
} from 'recharts'

const PIE_COLORS = ['#F59E0B', '#3B82F6', '#10B981', '#8B5CF6', '#EC4899', '#06B6D4', '#F97316']

interface TimeseriesPoint {
  time?: string
  date?: string
  label?: string
  hour?: number
  plays: number
  uv: number
  peak_ccu: number
}

interface TimeseriesChartProps {
  data: TimeseriesPoint[]
  interval: 'hour' | 'day'
}

const CustomTimeseriesTooltip = ({ active, payload, label }: any) => {
  if (active && payload && payload.length) {
    return (
      <div className="bg-[#0E1017]/95 border border-amber-500/40 rounded-xl p-3 shadow-2xl backdrop-blur-md text-xs space-y-1.5 z-50">
        <div className="font-bold text-gray-200 border-b border-gray-800 pb-1 flex items-center justify-between gap-4">
          <span>Thời gian:</span>
          <span className="text-amber-400 font-mono">{label}</span>
        </div>
        {payload.map((entry: any, index: number) => (
          <div key={`item-${index}`} className="flex items-center justify-between gap-4">
            <span className="flex items-center space-x-1.5" style={{ color: entry.color }}>
              <span className="w-2 h-2 rounded-full" style={{ backgroundColor: entry.color }} />
              <span>{entry.name}:</span>
            </span>
            <span className="font-bold font-mono text-white">
              {Number(entry.value).toLocaleString()}
            </span>
          </div>
        ))}
      </div>
    )
  }
  return null
}

export const TimeseriesChart: React.FC<TimeseriesChartProps> = ({ data, interval }) => {
  if (!data || data.length === 0) {
    return (
      <div className="h-64 flex items-center justify-center text-xs text-gray-500">
        Chưa có dữ liệu xu hướng cho khoảng thời gian này
      </div>
    )
  }

  const xDataKey = interval === 'hour' ? 'time' : 'label'

  return (
    <div className="w-full h-72 text-xs">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 10, right: 15, left: -15, bottom: 0 }}>
          <defs>
            <linearGradient id="playsGradient" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#F59E0B" stopOpacity={0.8} />
              <stop offset="95%" stopColor="#F59E0B" stopOpacity={0.1} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" vertical={false} />
          <XAxis
            dataKey={xDataKey}
            stroke="#6B7280"
            fontSize={11}
            tickLine={false}
            dy={8}
          />
          <YAxis
            stroke="#6B7280"
            fontSize={11}
            tickLine={false}
            dx={-5}
            tickFormatter={(val) => (val >= 1000 ? `${(val / 1000).toFixed(1)}k` : val)}
          />
          <Tooltip content={<CustomTimeseriesTooltip />} />
          <Legend
            verticalAlign="top"
            align="right"
            height={36}
            iconType="circle"
            formatter={(value) => <span className="text-gray-300 text-xs font-bold">{value}</span>}
          />
          <Line
            type="monotone"
            name="Lượt phát"
            dataKey="plays"
            stroke="#F59E0B"
            strokeWidth={2.5}
            dot={{ r: 3, fill: '#F59E0B' }}
            activeDot={{ r: 6, stroke: '#FFF', strokeWidth: 2 }}
          />
          <Line
            type="monotone"
            name="Khán giả (UV)"
            dataKey="uv"
            stroke="#10B981"
            strokeWidth={2}
            strokeDasharray="4 2"
            dot={{ r: 2.5, fill: '#10B981' }}
            activeDot={{ r: 5, stroke: '#FFF', strokeWidth: 2 }}
          />
          <Line
            type="monotone"
            name="Đỉnh CCU"
            dataKey="peak_ccu"
            stroke="#8B5CF6"
            strokeWidth={2}
            dot={{ r: 2.5, fill: '#8B5CF6' }}
            activeDot={{ r: 5, stroke: '#FFF', strokeWidth: 2 }}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}

interface FunnelStep {
  step: string
  label: string
  count: number
  percentage: number
  dropoff: number
}

interface RetentionFunnelChartProps {
  steps: FunnelStep[]
  completionRate?: number
}

const CustomFunnelTooltip = ({ active, payload }: any) => {
  if (active && payload && payload.length) {
    const data = payload[0].payload as FunnelStep
    return (
      <div className="bg-[#0E1017]/95 border border-amber-500/40 rounded-xl p-3 shadow-2xl backdrop-blur-md text-xs space-y-1.5 z-50">
        <div className="font-bold text-amber-400 border-b border-gray-800 pb-1">
          {data.label} ({data.step})
        </div>
        <div className="flex justify-between gap-4 text-gray-300">
          <span>Lượt người xem:</span>
          <span className="font-bold font-mono text-white">{data.count.toLocaleString()}</span>
        </div>
        <div className="flex justify-between gap-4 text-emerald-400">
          <span>Giữ chân so với ban đầu:</span>
          <span className="font-bold font-mono">{data.percentage}%</span>
        </div>
        {data.dropoff > 0 && (
          <div className="flex justify-between gap-4 text-rose-400">
            <span>Tỷ lệ rời bỏ (Drop-off):</span>
            <span className="font-bold font-mono">-{data.dropoff}%</span>
          </div>
        )}
      </div>
    )
  }
  return null
}

export const RetentionFunnelChart: React.FC<RetentionFunnelChartProps> = ({ steps }) => {
  if (!steps || steps.length === 0) {
    return (
      <div className="h-64 flex items-center justify-center text-xs text-gray-500">
        Chưa có số liệu phễu giữ chân
      </div>
    )
  }

  return (
    <div className="w-full space-y-4">
      <div className="w-full h-56 text-xs">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={steps} margin={{ top: 10, right: 15, left: -15, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" vertical={false} />
            <XAxis dataKey="step" stroke="#6B7280" fontSize={11} tickLine={false} dy={5} />
            <YAxis
              stroke="#6B7280"
              fontSize={11}
              tickLine={false}
              tickFormatter={(v) => `${v}%`}
              domain={[0, 100]}
            />
            <Tooltip content={<CustomFunnelTooltip />} />
            <Bar dataKey="percentage" radius={[6, 6, 0, 0]}>
              {steps.map((entry, index) => {
                // Gradient chuyển từ vàng sáng (100%) sang tím (kết phim)
                const colors = ['#F59E0B', '#FBBF24', '#34D399', '#10B981', '#6366F1', '#8B5CF6']
                return <Cell key={`cell-${index}`} fill={colors[index % colors.length]} />
              })}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>

      {/* Funnel Dropoff Step Cards */}
      <div className="grid grid-cols-3 sm:grid-cols-6 gap-2">
        {steps.map((st, i) => (
          <div
            key={st.step}
            className="p-2.5 rounded-xl bg-gray-900/60 border border-gray-800 text-center flex flex-col justify-between"
          >
            <div className="text-[10px] text-gray-400 font-bold truncate">{st.step}</div>
            <div className="text-sm font-black text-white mt-0.5">{st.percentage}%</div>
            <div className="text-[10px] text-gray-500 font-mono mt-0.5">{st.count.toLocaleString()} lượt</div>
            {i > 0 && st.dropoff > 0 && (
              <div className="text-[9px] font-bold text-rose-400 mt-1 bg-rose-500/10 rounded py-0.5">
                -{st.dropoff}%
              </div>
            )}
            {i === 0 && (
              <div className="text-[9px] font-bold text-emerald-400 mt-1 bg-emerald-500/10 rounded py-0.5">
                Gốc 100%
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}

interface DimensionItem {
  name: string
  value: number
  uv?: number
  percentage: number
}

interface DimensionPieChartProps {
  items: DimensionItem[]
  totalViews: number
}

const CustomPieTooltip = ({ active, payload }: any) => {
  if (active && payload && payload.length) {
    const data = payload[0].payload as DimensionItem
    return (
      <div className="bg-[#0E1017]/95 border border-amber-500/40 rounded-xl p-3 shadow-2xl backdrop-blur-md text-xs space-y-1 z-50">
        <div className="font-bold text-white border-b border-gray-800 pb-1">{data.name}</div>
        <div className="flex justify-between gap-4 text-amber-400">
          <span>Lượt xem:</span>
          <span className="font-bold font-mono">{data.value.toLocaleString()}</span>
        </div>
        <div className="flex justify-between gap-4 text-emerald-400">
          <span>Tỷ lệ:</span>
          <span className="font-bold font-mono">{data.percentage}%</span>
        </div>
      </div>
    )
  }
  return null
}

export const DimensionPieChart: React.FC<DimensionPieChartProps> = ({ items, totalViews }) => {
  if (!items || items.length === 0) {
    return (
      <div className="h-64 flex items-center justify-center text-xs text-gray-500">
        Chưa có dữ liệu phân loại
      </div>
    )
  }

  return (
    <div className="flex flex-col h-full justify-between space-y-3">
      <div className="w-full h-44 text-xs">
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Tooltip content={<CustomPieTooltip />} />
            <Pie
              data={items}
              dataKey="value"
              nameKey="name"
              cx="50%"
              cy="50%"
              innerRadius={45}
              outerRadius={68}
              paddingAngle={4}
            >
              {items.map((entry, index) => (
                <Cell key={`cell-${index}`} fill={PIE_COLORS[index % PIE_COLORS.length]} stroke="#0A0B10" strokeWidth={2} />
              ))}
            </Pie>
          </PieChart>
        </ResponsiveContainer>
      </div>

      {/* Custom Clean Legend with percentages */}
      <div className="space-y-1.5 pt-2 border-t border-gray-800/80">
        {items.map((item, idx) => (
          <div key={item.name} className="flex items-center justify-between text-xs">
            <div className="flex items-center space-x-2 truncate">
              <span
                className="w-2.5 h-2.5 rounded-full flex-shrink-0"
                style={{ backgroundColor: PIE_COLORS[idx % PIE_COLORS.length] }}
              />
              <span className="text-gray-300 truncate max-w-[130px]">{item.name}</span>
            </div>
            <div className="flex items-center space-x-2 font-mono flex-shrink-0">
              <span className="text-white font-bold">{item.percentage}%</span>
              <span className="text-gray-500 text-[11px]">({item.value.toLocaleString()})</span>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
