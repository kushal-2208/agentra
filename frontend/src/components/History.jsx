import { useCallback, useEffect, useState } from 'react'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import {
  STATUS_META,
  buildChartData,
  computeRowDurationSeconds,
  formatDuration,
  formatLocalTime,
  formatUptimePercent,
} from './historyHelpers'

const API_BASE = (import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000').replace(/\/+$/, '')

function getStatusMeta(status) {
  return STATUS_META[status] || STATUS_META.inactive
}

function ChartTooltip({ active, payload }) {
  if (!active || !payload || payload.length === 0) {
    return null
  }
  const entry = payload[0]?.payload
  if (!entry) {
    return null
  }
  return (
    <div className="rounded-lg border border-white/15 bg-slate-950/90 px-3 py-2 text-xs text-slate-100 shadow-lg backdrop-blur-md">
      <div className="font-medium">{entry.name}</div>
      <div className="text-slate-300">{formatDuration(entry.value)}</div>
    </div>
  )
}

export default function History({ agentId, refreshKey }) {
  const [data, setData] = useState(null)
  const [loadedAgentId, setLoadedAgentId] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [retryCount, setRetryCount] = useState(0)

  const hasAgentId = agentId !== null && agentId !== undefined && agentId !== ''

  const handleRetry = useCallback(() => {
    setRetryCount((prev) => prev + 1)
  }, [])

  useEffect(() => {
    if (!hasAgentId) {
      return undefined
    }

    const controller = new AbortController()
    let cancelled = false

    async function fetchHistory() {
      setLoading(true)
      setError(null)

      try {
        const response = await fetch(`${API_BASE}/agents/${encodeURIComponent(agentId)}/history`, {
          signal: controller.signal,
        })

        if (!response.ok) {
          if (response.status === 404) {
            throw new Error('This agent could not be found.')
          }
          throw new Error('Could not load history right now. Please try again.')
        }

        const payload = await response.json()
        if (!cancelled) {
          setData(payload)
          setLoadedAgentId(agentId)
          setNowMs(Date.now())
        }
      } catch (err) {
        if (cancelled || err?.name === 'AbortError') {
          return
        }
        const message =
          err instanceof Error && err.message && !err.message.includes('Failed to fetch')
            ? err.message
            : 'Unable to reach the backend. Make sure the server is running and try again.'
        setError(message)
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    fetchHistory()

    return () => {
      cancelled = true
      controller.abort()
    }
  }, [agentId, refreshKey, retryCount, hasAgentId])

  const activeData = data && loadedAgentId === agentId ? data : null
  const rows = Array.isArray(activeData?.rows) ? activeData.rows : []
  const hasOngoingRow = rows.some((row) => row.ended_at === null)

  useEffect(() => {
    if (!hasOngoingRow) {
      return undefined
    }
    const timer = setInterval(() => {
      setNowMs(Date.now())
    }, 1000)
    return () => clearInterval(timer)
  }, [hasOngoingRow])

  if (!hasAgentId) {
    return (
      <section className="rounded-2xl border border-white/10 bg-white/5 p-6 text-sm text-slate-300 shadow-xl backdrop-blur-md">
        Select an agent to view its status history and uptime.
      </section>
    )
  }

  if (loading && !activeData) {
    return (
      <section className="rounded-2xl border border-white/10 bg-white/5 p-6 text-sm text-slate-300 shadow-xl backdrop-blur-md">
        <div className="flex items-center gap-3">
          <span className="h-4 w-4 animate-spin rounded-full border-2 border-slate-400 border-t-white" />
          <span>Loading status history...</span>
        </div>
      </section>
    )
  }

  if (error) {
    return (
      <section className="rounded-2xl border border-rose-500/30 bg-rose-500/10 p-6 text-sm text-rose-100 shadow-xl backdrop-blur-md">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="font-semibold text-white">History unavailable</h2>
            <p className="mt-1 text-rose-200/90">{error}</p>
          </div>
          <button
            type="button"
            onClick={handleRetry}
            className="inline-flex shrink-0 cursor-pointer items-center justify-center rounded-lg border border-white/20 bg-white/10 px-4 py-2 text-xs font-semibold text-white transition hover:bg-white/20"
          >
            Retry
          </button>
        </div>
      </section>
    )
  }

  const chartData = buildChartData(activeData?.seconds_by_status)
  const totalSeconds = chartData.reduce((sum, item) => sum + item.value, 0)
  const uptimeDisplay = formatUptimePercent(activeData?.uptime_percent)

  return (
    <section className="rounded-2xl border border-white/10 bg-white/5 p-5 text-slate-100 shadow-xl backdrop-blur-md sm:p-6">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-4">
        <div>
          <h2 className="text-lg font-semibold text-white">Status History</h2>
          <p className="text-xs text-slate-400">
            Agent #{agentId} &middot; Total tracked: {formatDuration(totalSeconds)}
          </p>
        </div>
        {loading && (
          <span className="rounded-full border border-white/10 bg-white/10 px-2.5 py-0.5 text-xs text-slate-300">
            Refreshing...
          </span>
        )}
      </header>

      <div className="mt-5 grid grid-cols-1 items-center gap-6 md:grid-cols-[220px_1fr]">
        <div className="relative mx-auto h-48 w-48">
          {totalSeconds > 0 ? (
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={chartData}
                  dataKey="value"
                  nameKey="name"
                  cx="50%"
                  cy="50%"
                  innerRadius={58}
                  outerRadius={82}
                  paddingAngle={2}
                  stroke="none"
                  isAnimationActive={false}
                >
                  {chartData.map((entry) => (
                    <Cell key={entry.key} fill={entry.color} />
                  ))}
                </Pie>
                <Tooltip content={<ChartTooltip />} />
              </PieChart>
            </ResponsiveContainer>
          ) : (
            <div className="flex h-full w-full items-center justify-center">
              <div className="h-40 w-40 rounded-full border-[14px] border-slate-500/30" />
            </div>
          )}

          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
            <span className="text-3xl font-bold tracking-tight text-white">{uptimeDisplay}</span>
            <span className="text-[11px] uppercase tracking-wider text-slate-400">Uptime</span>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3 md:grid-cols-1">
          {chartData.map((item) => {
            const meta = getStatusMeta(item.key)
            return (
              <div
                key={item.key}
                className="flex items-center justify-between rounded-xl border border-white/10 bg-white/[0.03] px-3.5 py-2.5"
              >
                <div className="flex items-center gap-2.5">
                  <span className={`h-2.5 w-2.5 rounded-full ${meta.dotClass}`} />
                  <span className="text-sm font-medium text-slate-200">{item.name}</span>
                </div>
                <span className="text-sm font-semibold tabular-nums text-white">
                  {formatDuration(item.value)}
                </span>
              </div>
            )
          })}
        </div>
      </div>

      <div className="mt-6">
        {rows.length === 0 ? (
          <div className="rounded-xl border border-white/10 bg-white/[0.03] p-6 text-center text-sm text-slate-400">
            No status history recorded for this agent yet.
          </div>
        ) : (
          <div className="max-h-72 overflow-auto rounded-xl border border-white/10 bg-slate-950/30">
            <table className="w-full min-w-[520px] border-collapse text-left text-xs sm:text-sm">
              <thead className="sticky top-0 bg-slate-900/95 text-[11px] uppercase tracking-wider text-slate-400 backdrop-blur-sm">
                <tr className="border-b border-white/10">
                  <th className="px-4 py-2.5 font-medium">Status</th>
                  <th className="px-4 py-2.5 font-medium">Started</th>
                  <th className="px-4 py-2.5 font-medium">Ended</th>
                  <th className="px-4 py-2.5 text-right font-medium">Duration</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/5">
                {rows.map((row) => {
                  const meta = getStatusMeta(row.status)
                  const isOngoing = row.ended_at === null
                  const durationSeconds = computeRowDurationSeconds(
                    row.started_at,
                    row.ended_at,
                    nowMs,
                  )

                  return (
                    <tr key={row.id} className="transition hover:bg-white/[0.03]">
                      <td className="px-4 py-2.5">
                        <span
                          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${meta.badgeClass}`}
                        >
                          <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} />
                          {meta.label}
                        </span>
                      </td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-slate-300">
                        {formatLocalTime(row.started_at)}
                      </td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-slate-300">
                        {isOngoing ? (
                          <span className="font-medium text-emerald-300">Now (ongoing)</span>
                        ) : (
                          formatLocalTime(row.ended_at)
                        )}
                      </td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-right font-medium tabular-nums text-white">
                        {formatDuration(durationSeconds)}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  )
}
