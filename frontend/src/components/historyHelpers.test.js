import assert from 'node:assert/strict'
import test from 'node:test'
import {
  buildChartData,
  computeRowDurationSeconds,
  formatDuration,
  formatLocalTime,
  formatUptimePercent,
} from './historyHelpers.js'

test('formatDuration formats 0, 59, 60, 3661, and large durations', () => {
  assert.equal(formatDuration(0), '0s')
  assert.equal(formatDuration(59), '59s')
  assert.equal(formatDuration(60), '1m 0s')
  assert.equal(formatDuration(3661), '1h 1m 1s')
  assert.equal(formatDuration(90061), '1d 1h 1m 1s')
  assert.equal(formatDuration(-10), '0s')
  assert.equal(formatDuration(null), '0s')
})

test('formatLocalTime handles Z timestamps and null/empty values', () => {
  assert.equal(formatLocalTime(null), '—')
  assert.equal(formatLocalTime(undefined), '—')
  assert.equal(formatLocalTime(''), '—')
  assert.equal(formatLocalTime('not-a-date'), '—')

  const formatted = formatLocalTime('2026-12-02T10:15:30Z')
  assert.equal(typeof formatted, 'string')
  assert.notEqual(formatted, '—')
  assert.ok(formatted.includes('2026'))
})

test('buildChartData always returns all 3 statuses without skipping zero values', () => {
  const data = buildChartData({ active: 120.5, fault: 0, inactive: 45 })
  assert.equal(data.length, 3)
  assert.deepEqual(
    data.map((item) => [item.key, item.value]),
    [
      ['active', 120.5],
      ['fault', 0],
      ['inactive', 45],
    ],
  )

  const empty = buildChartData(null)
  assert.equal(empty.length, 3)
  assert.deepEqual(
    empty.map((item) => [item.key, item.value]),
    [
      ['active', 0],
      ['fault', 0],
      ['inactive', 0],
    ],
  )
})

test('formatUptimePercent rounds and clamps cleanly', () => {
  assert.equal(formatUptimePercent(0), '0%')
  assert.equal(formatUptimePercent(100), '100%')
  assert.equal(formatUptimePercent(66.76), '66.76%')
  assert.equal(formatUptimePercent(66.765), '66.77%')
  assert.equal(formatUptimePercent(120), '100%')
  assert.equal(formatUptimePercent(null), '0%')
})

test('computeRowDurationSeconds handles closed and ongoing rows', () => {
  assert.equal(
    computeRowDurationSeconds('2026-12-02T10:00:00Z', '2026-12-02T10:01:30Z', 0),
    90,
  )
  const nowMs = Date.parse('2026-12-02T10:05:00Z')
  assert.equal(computeRowDurationSeconds('2026-12-02T10:00:00Z', null, nowMs), 300)
})
