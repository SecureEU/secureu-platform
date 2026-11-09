// Missing data and a real zero are different answers, and these helpers used to
// give both of them as '0 B' / '0'. That turned a failed query into a confident
// "nothing happened" and bypassed StatCard's own '-' for absent values.

export function formatBytes(bytes) {
  if (bytes === null || bytes === undefined || bytes === '') return '-'
  const n = Number(bytes)
  if (!Number.isFinite(n)) return '-'
  if (n === 0) return '0 B'

  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  // Clamped at both ends: a fractional count gave a negative index and so a
  // unit of `undefined`.
  const i = Math.min(Math.max(Math.floor(Math.log(Math.abs(n)) / Math.log(k)), 0), sizes.length - 1)
  return parseFloat((n / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i]
}

export function formatNumber(num) {
  if (num === null || num === undefined || num === '') return '-'
  const n = Number(num)
  if (!Number.isFinite(n)) return '-'

  if (n >= 1e9) return (n / 1e9).toFixed(1) + 'B'
  if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M'
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'K'
  return n.toLocaleString()
}

export function formatTimestamp(ts) {
  if (!ts) return '-'
  const d = new Date(ts)
  const pad = (n) => String(n).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

export function formatShortTime(ts) {
  if (!ts) return '-'
  const d = new Date(ts)
  const pad = (n) => String(n).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}
