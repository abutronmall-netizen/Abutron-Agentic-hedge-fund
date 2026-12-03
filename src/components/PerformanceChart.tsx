import { Area, AreaChart, CartesianGrid, ReferenceArea, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

interface ChartPoint {
  date: string
  strategy: number
  benchmark: number
  phase?: string
}

function ChartTooltip({ active, payload, label }: { active?: boolean; payload?: { name: string; value: number; color: string }[]; label?: string }) {
  if (!active || !payload?.length) return null
  return (
    <div className="chart-tooltip">
      <span>{label}</span>
      {payload.map((item) => (
        <div key={item.name}><i style={{ background: item.color }} />{item.name}<strong>{item.value.toFixed(1)}</strong></div>
      ))}
    </div>
  )
}

export function PerformanceChart({ data, height = 260, compact = false, showPhases = true }: { data: ChartPoint[]; height?: number; compact?: boolean; showPhases?: boolean }) {
  const firstTest = data.find((point) => point.phase === 'Test')?.date
  const firstValidation = data.find((point) => point.phase === 'Validation')?.date
  const lastDate = data.at(-1)?.date
  const values = data.flatMap((point) => [point.strategy, point.benchmark])
  const min = Math.floor(Math.min(...values) - 3)
  const max = Math.ceil(Math.max(...values) + 3)
  return (
    <div className="performance-chart" style={{ height }} aria-label="Strategy and benchmark equity chart">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 12, right: compact ? 4 : 10, left: compact ? -28 : -16, bottom: 0 }}>
          <defs>
            <linearGradient id="strategyFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#3e6b54" stopOpacity={0.2} />
              <stop offset="100%" stopColor="#3e6b54" stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid vertical={false} stroke="#e7e9e3" strokeDasharray="3 4" />
          {showPhases && firstValidation && <ReferenceArea x1={firstValidation} x2={firstTest} fill="#eef0e9" fillOpacity={0.55} />}
          {showPhases && firstTest && <ReferenceArea x1={firstTest} x2={lastDate} fill="#e7eee5" fillOpacity={0.65} />}
          <XAxis dataKey="date" axisLine={false} tickLine={false} tick={{ fill: '#8a918b', fontSize: 10, fontFamily: 'IBM Plex Mono' }} interval="preserveStartEnd" minTickGap={50} dy={8} />
          <YAxis domain={[min, max]} axisLine={false} tickLine={false} tick={{ fill: '#8a918b', fontSize: 10, fontFamily: 'IBM Plex Mono' }} tickCount={5} />
          <Tooltip content={<ChartTooltip />} cursor={{ stroke: '#a4aaa3', strokeDasharray: '3 3' }} />
          <Area isAnimationActive={false} type="monotone" dataKey="benchmark" name="Benchmark" stroke="#a2aaa3" strokeWidth={1.5} fill="transparent" strokeDasharray="4 4" dot={false} activeDot={{ r: 3, fill: '#a2aaa3', strokeWidth: 0 }} />
          <Area isAnimationActive={false} type="monotone" dataKey="strategy" name="Strategy" stroke="#315e4b" strokeWidth={2.2} fill="url(#strategyFill)" dot={false} activeDot={{ r: 4, fill: '#315e4b', stroke: '#fff', strokeWidth: 2 }} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}
