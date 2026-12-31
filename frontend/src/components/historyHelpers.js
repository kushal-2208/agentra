export const STATUS_META = {
  active: {
    label: 'Active',
    color: '#22c55e',
    badgeClass: 'border-emerald-500/30 bg-emerald-500/15 text-emerald-300',
    dotClass: 'bg-emerald-400',
  },
  fault: {
    label: 'Fault',
    color: '#ef4444',
    badgeClass: 'border-rose-500/30 bg-rose-500/15 text-rose-300',
    dotClass: 'bg-rose-400',
  },
  inactive: {
    label: 'Inactive',
    color: '#94a3b8',
    badgeClass: 'border-slate-400/30 bg-slate-400/15 text-slate-300',
    dotClass: 'bg-slate-400',
  },
}

const STATUS_ORDER = ['active', 'fault', 'inactive']

/**
 * Format a duration in seconds as human-readable text (e.g. "2h 5m 10s").
 */
export function formatDuration(seconds) {
  const numeric = Number(seconds)
  if (!Number.isFinite(numeric) || numeric <= 0) {
    return '0s'
  }

  const total = Math.floor(numeric)
  const days = Math.floor(total / 86400)
  const hours = Math.floor((total % 86400) / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60

  if (days > 0) {
    return `${days}d ${hours}h ${minutes}m ${secs}s`
  }
  if (hours > 0) {
    return `${hours}h ${minutes}m ${secs}s`
  }
  if (minutes > 0) {
    return `${minutes}m ${secs}s`
  }
  return `${secs}s`
}

/**
 * Format an ISO-8601 UTC ("Z") timestamp into the viewer's local date/time string.
 */
export function formatLocalTime(isoTimestamp) {
  if (!isoTimestamp) {
    return '—'
  }
  const date = new Date(isoTimestamp)
  if (Number.isNaN(date.getTime())) {
    return '—'
  }
  return date.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

/**
 * Compute elapsed seconds for a history row, using nowMs when endedAt is null.
 */
export function computeRowDurationSeconds(startedAt, endedAt, nowMs = Date.now()) {
  if (!startedAt) {
    return 0
  }
  const startMs = Date.parse(startedAt)
  if (Number.isNaN(startMs)) {
    return 0
  }
  const endMs = endedAt ? Date.parse(endedAt) : nowMs
  if (Number.isNaN(endMs)) {
    return 0
  }
  return Math.max(0, (endMs - startMs) / 1000)
}

/**
 * Build Recharts pie/donut data containing all 3 statuses in a fixed order.
 */
export function buildChartData(secondsByStatus) {
  const source = secondsByStatus && typeof secondsByStatus === 'object' ? secondsByStatus : {}
  return STATUS_ORDER.map((status) => {
    const raw = Number(source[status])
    const value = Number.isFinite(raw) && raw > 0 ? Math.round(raw * 100) / 100 : 0
    const meta = STATUS_META[status]
    return {
      key: status,
      name: meta.label,
      value,
      color: meta.color,
    }
  })
}

/**
 * Format uptime percentage cleanly with up to 2 decimal places.
 */
export function formatUptimePercent(uptimePercent) {
  const raw = Number(uptimePercent)
  if (!Number.isFinite(raw) || raw <= 0) {
    return '0%'
  }
  const clamped = Math.min(100, raw)
  const rounded = Math.round(clamped * 100) / 100
  return `${rounded}%`
}
