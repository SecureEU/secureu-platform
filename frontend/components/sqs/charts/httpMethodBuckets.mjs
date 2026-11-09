// Pure bucketing logic for the HTTP Methods chart, kept separate so it can be
// unit-tested without rendering.
//
// Suricata stores the first token of a request line as http_method. Anything that
// is not really HTTP - port scans, RAT beacons (e.g. the Gh0st magic header),
// exploit payloads, RDP/WebLogic handshakes - therefore lands in this field as raw
// bytes. Rendering those verbatim broke the legend (multi-line binary soup, and
// control bytes drawn as glyph boxes), so they are collapsed into one slice.
// Keeping them as a single bucket is also more useful: the number of malformed
// requests is itself the security signal, not each individual byte sequence.
//
// That count cannot be recovered from the buckets alone. The backend sends a
// top-10 terms aggregation, and each distinct piece of garbage has a doc_count
// near 1, so malformed requests almost never make the top 10: summing the
// malformed buckets structurally undercounted the very signal this slice exists
// to show. `malformedCount` is a filter aggregation over the whole window
// (/http/stats -> malformed_methods) and is authoritative; the buckets are then
// used only to label a few examples. `otherCount` is sum_other_doc_count, the
// documents outside the top-10 altogether, so the slices add up to the total.

export const MALFORMED_LABEL = 'Malformed / non-HTTP'
export const OTHER_LABEL = 'Other'

// RFC 9110 methods plus the WebDAV set - all genuinely valid HTTP methods, so
// they must not be mislabelled as malformed even though scanners probe them.
// Duplicated as STANDARD_HTTP_METHODS in backend/sqs/app/routers/http_logs.py,
// which needs it for the malformed_methods filter aggregation. Keep in step.
export const STANDARD_METHODS = new Set([
  'GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS', 'TRACE', 'CONNECT',
  'PROPFIND', 'PROPPATCH', 'MKCOL', 'COPY', 'MOVE', 'LOCK', 'UNLOCK',
])

const COLORS = {
  GET: '#4338ca', POST: '#0891b2', PUT: '#6366f1', DELETE: '#2563eb', PATCH: '#4f46e5',
  HEAD: '#94a3b8', OPTIONS: '#a5b4fc', TRACE: '#818cf8', CONNECT: '#7c3aed',
}

export function sanitizeLabel(raw) {
  const cleaned = String(raw ?? '')
    .replace(/\\x[0-9a-fA-F]{2}/g, '') // literal "\xNN" text as stored by Suricata
    .replace(/[^\x20-\x7E]/g, '') // real control / non-printable bytes
    .trim()
  if (!cleaned) return '(binary)'
  return cleaned.length > 24 ? `${cleaned.slice(0, 24)}…` : cleaned
}

export function buildMethodChartData(data, { topN = 5, otherCount = 0, malformedCount = null } = {}) {
  if (!data?.length) return []

  const sorted = [...data].sort((a, b) => b.doc_count - a.doc_count)

  const standard = []
  let malformedInBuckets = 0
  const malformedSamples = []

  for (const item of sorted) {
    const key = String(item.key ?? '').toUpperCase()
    if (STANDARD_METHODS.has(key)) {
      standard.push({ key, doc_count: item.doc_count })
    } else {
      malformedInBuckets += item.doc_count
      if (malformedSamples.length < 3) malformedSamples.push(sanitizeLabel(item.key))
    }
  }

  // Prefer the backend's window-wide count; fall back to the buckets when the
  // response predates it (and say nothing it cannot support).
  const malformedTotal = Number.isFinite(malformedCount) && malformedCount !== null
    ? malformedCount
    : malformedInBuckets

  const chartData = standard.slice(0, topN).map(item => ({
    name: item.key,
    value: item.doc_count,
    color: COLORS[item.key] || '#6b7280',
  }))

  // Standard methods ranked below topN, plus the documents outside the top-N
  // buckets that are not already counted as malformed. Clamped: the two
  // aggregations come from one response and should agree, but a negative slice
  // would be worse than a slightly low one.
  const malformedOutsideBuckets = Math.max(malformedTotal - malformedInBuckets, 0)
  const standardRest =
    standard.slice(topN).reduce((sum, item) => sum + item.doc_count, 0) +
    Math.max((otherCount || 0) - malformedOutsideBuckets, 0)

  if (standardRest > 0) chartData.push({ name: OTHER_LABEL, value: standardRest, color: '#9ca3af' })

  // Red so it reads as a finding rather than just another method.
  if (malformedTotal > 0) {
    chartData.push({ name: MALFORMED_LABEL, value: malformedTotal, color: '#dc2626', samples: malformedSamples })
  }

  return chartData
}
