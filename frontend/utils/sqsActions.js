import { apiFetch } from './apiFetch';
const API_URL = process.env.NEXT_PUBLIC_SQS_API_URL || 'http://localhost:8000'

async function fetchJSON(path) {
  const res = await apiFetch(`${API_URL}${path}`)
  if (!res.ok) {
    const text = await res.text().catch(() => '')
    throw new Error(`SQS API error ${res.status}: ${text || res.statusText}`)
  }
  return res.json()
}

// Wrapper that returns null on failure instead of throwing
async function fetchSafe(path) {
  try {
    return await fetchJSON(path)
  } catch {
    return null
  }
}

export const fetchDashboardSummary = (hours = 24) =>
  fetchJSON(`/dashboard/summary?hours=${hours}`)

export const fetchTimeline = (hours = 24) =>
  fetchJSON(`/dashboard/timeline?hours=${hours}`)

// `hours` is not optional in practice: both recent-* tables sit directly under
// cards counted over the selected window, and querying them without it put rows
// from days ago above a "Total Alerts: 0".
export const fetchRecentAlerts = (hours = 24, size = 30) =>
  fetchJSON(`/dashboard/recent-alerts?hours=${hours}&size=${size}`)

export const fetchTopAttackers = (hours = 24, size = 10) =>
  fetchJSON(`/dashboard/top-attackers?hours=${hours}&size=${size}`)

export const fetchAlertStats = (hours = 24) =>
  fetchJSON(`/alerts/stats?hours=${hours}`)

export const fetchDdosStats = (hours = 24) =>
  fetchJSON(`/ddos/stats?hours=${hours}`)

export const fetchHttpStats = (hours = 24) =>
  fetchJSON(`/http/stats?hours=${hours}`)

export const fetchFlowStats = (hours = 24) =>
  fetchJSON(`/flows/stats?hours=${hours}`)

export const fetchEtAlertStats = (hours = 24) =>
  fetchJSON(`/et-alerts/stats?hours=${hours}`)

export const fetchRecentEtAlerts = (hours = 24, size = 30) =>
  fetchJSON(`/et-alerts/recent?hours=${hours}&size=${size}`)
