'use client'

import React, { useState, useEffect, useCallback } from 'react'
import Link from 'next/link'
import {
  isCompromised,
  isExploitedWithoutAccess,
  isHighRiskRank,
  isRealExploitPath,
} from '@/utils/exploitSeverity'
import {
  Shield,
  Crosshair,
  ShieldCheck,
  Brain,
  Globe,
  Lock,
  Eye,
  EyeOff,
  Search,
  Calculator,
  Flag,
  AlertTriangle,
  Activity,
  Server,
  Target,
  ChevronRight,
  TrendingUp,
  TrendingDown,
  Clock,
  CheckCircle,
  XCircle,
  AlertCircle,
  Zap,
  BarChart3,
  PieChart,
  Users,
  FileText,
  Wifi,
  WifiOff
} from 'lucide-react'
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  PieChart as RePieChart,
  Pie,
  Cell,
  BarChart,
  Bar,
  Legend
} from 'recharts'
import { timeAgo } from '@/utils/scanDate'
import { apiFetch } from '@/utils/apiFetch';

const PENTEST_API_URL = process.env.NEXT_PUBLIC_PENTEST_API_URL || 'http://localhost:3001'
const SEUXDR_PROXY = '/api/seuxdr'
// The activity feed shows at most 5 alerts, so one small page per org is plenty.
const RECENT_ALERT_SIZE = 50

async function seuxdrPost(endpoint, body = {}) {
  const res = await apiFetch(`${SEUXDR_PROXY}?endpoint=${encodeURIComponent(endpoint)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) return null
  return res.json()
}

const getColorClass = (color) => {
  const colors = {
    blue: 'bg-slate-50 text-slate-400',
    red: 'bg-rose-50/70 text-rose-400',
    yellow: 'bg-amber-50/70 text-amber-400',
    green: 'bg-emerald-50/70 text-emerald-400',
    purple: 'bg-violet-50/70 text-violet-400',
    cyan: 'bg-cyan-50/70 text-cyan-400',
    indigo: 'bg-indigo-50/70 text-indigo-400',
    orange: 'bg-orange-50/70 text-orange-400'
  }
  return colors[color] || colors.blue
}

export default function UnifiedDashboard() {
  const [stats, setStats] = useState(null)
  const [activities, setActivities] = useState([])
  const [trendData, setTrendData] = useState([])
  const [vulnDistribution, setVulnDistribution] = useState([])
  const [loading, setLoading] = useState(true)

  const fetchDashboardData = useCallback(async () => {
    setLoading(true)
    try {
      // Fetch pentest scans, SIEM agents, and SIEM alerts in parallel
      const [scansRes, overviewRes, exploitRes, orgsData, agentsData] = await Promise.all([
        apiFetch(`${PENTEST_API_URL}/scans`, { headers: { 'ngrok-skip-browser-warning': 'true' } })
          .then(r => r.ok ? r.json() : []).catch(() => []),
        // The severity split comes from the pentest overview, which counts the
        // nmap/vulners findings by CVSS band alongside ZAP's riskdesc. Counting
        // ZAP here instead - which is what this did - left every vulners finding
        // out of the chart: on the clone-1 install that was 4,738 of 4,827
        // findings, so the pie showed 93 and put Critical at 1% while the
        // pentest page showed 4,827 and Critical at 19%.
        apiFetch(`${PENTEST_API_URL}/overview`, { headers: { 'ngrok-skip-browser-warning': 'true' } })
          .then(r => r.ok ? r.json() : null).catch(() => null),
        // Exploitation results used to be left out of the vulnerability count
        // entirely, so a target with several excellent-rated exploits available
        // still showed "Critical 0, High 0".
        apiFetch(`${PENTEST_API_URL}/metasploit/results`, { headers: { 'ngrok-skip-browser-warning': 'true' } })
          .then(r => r.ok ? r.json() : []).catch(() => []),
        seuxdrPost('orgs', {}).catch(() => []),
        seuxdrPost('view/agents', {}).catch(() => []),
      ])

      const scans = Array.isArray(scansRes) ? scansRes : []
      const exploitScans = Array.isArray(exploitRes) ? exploitRes : []
      const agents = Array.isArray(agentsData) ? agentsData : []
      const orgs = Array.isArray(orgsData) ? orgsData : []

      // SIEM alerts: counts come from the aggregation endpoint (size 0, a few KB)
      // instead of downloading every alert in the window and counting in the
      // browser - on a busy deployment that was tens of MB per refresh.
      const now = new Date()
      const dayAgo = new Date(now.getTime() - 24 * 60 * 60 * 1000)
      const weekAgo = new Date(now.getTime() - 7 * 86400000)

      const perOrg = await Promise.all(orgs.map(async org => {
        const range = { org_id: String(org.id), group_id: '' }
        const [day, week, recent] = await Promise.all([
          seuxdrPost('view/alerts/stats', {
            query: { ...range, gte: dayAgo.toISOString(), lte: now.toISOString(), interval: '1h' }
          }).catch(() => null),
          seuxdrPost('view/alerts/stats', {
            query: { ...range, gte: weekAgo.toISOString(), lte: now.toISOString(), interval: '1d' }
          }).catch(() => null),
          seuxdrPost('view/alerts', {
            query: { ...range, gte: dayAgo.toISOString(), lte: now.toISOString(), size: RECENT_ALERT_SIZE }
          }).catch(() => null),
        ])
        return {
          day,
          week,
          recent: recent?.data || (Array.isArray(recent) ? recent : []),
        }
      }))

      // The activity feed only ever shows a handful of alerts, so we pull the
      // most recent page per org rather than the whole window.
      const recentAlerts = perOrg.flatMap(o => Array.isArray(o.recent) ? o.recent : [])

      // --- Compute offensive stats from scans ---
      const activeScans = scans.filter(s => s.status === 'running').length
      let vulnCounts = { critical: 0, high: 0, medium: 0, low: 0, info: 0 }

      // Severity bands straight from the overview document, which already sums
      // the nmap/vulners findings (by CVSS band) and the ZAP alerts (by
      // riskdesc). Re-counting either of them here would double them.
      const overviewDoc = Array.isArray(overviewRes) ? overviewRes[0] : overviewRes
      ;(overviewDoc?.graphs?.vulnerabilities || []).forEach(bucket => {
        const band = bucket.riskdesc?.toLowerCase()
        const count = Number(bucket.count) || 0
        if (band === 'informational') vulnCounts.info += count
        else if (vulnCounts[band] !== undefined) vulnCounts[band] += count
        // "Unknown" (an unparseable CVSS) is deliberately not plotted: it is a
        // data-quality signal, not a severity.
      })

      // ZAP's riskdesc only ever says High/Medium/Low/Informational, so with
      // web scans as the only source the Critical figure was structurally
      // always 0. Exploitation results are where genuinely critical findings
      // come from, so they feed the same counters. The severity rules live in
      // utils/exploitSeverity, which is the one place new code should read
      // them from; the four components/exploitation/* screens still inline
      // their own denylist and have not been migrated.
      exploitScans.forEach(scan => {
        const logs = Array.isArray(scan.exploit_logs) ? scan.exploit_logs : []
        const owned = new Set()
        logs.filter(log => isRealExploitPath(log.path)).forEach(log => {
          if (isCompromised(log)) {
            vulnCounts.critical++
            owned.add(log.path)
          } else if (isExploitedWithoutAccess(log)) {
            vulnCounts.high++
            owned.add(log.path)
          }
        })

        const found = Array.isArray(scan.exploits) ? scan.exploits : []
        found.filter(e => isRealExploitPath(e.path) && !owned.has(e.path))
          .forEach(e => { if (isHighRiskRank(e.rank)) vulnCounts.high++ })
      })

      // --- Compute defensive stats from SIEM ---
      const activeAgents = agents.filter(a => a.active).length
      const offlineAgents = agents.length - activeAgents
      // Severity bands come straight from the trend sub-aggregation; the bands
      // match the SIEM page (critical >= 12, high >= 8, medium >= 4, rest low).
      const alertsBySeverity = { critical: 0, high: 0, medium: 0, low: 0, info: 0 }
      let totalAlerts = 0
      perOrg.forEach(({ day }) => {
        if (!day) return
        totalAlerts += day.total || 0
        ;(day.trend || []).forEach(b => {
          alertsBySeverity.critical += b.critical || 0
          alertsBySeverity.high += b.high || 0
          alertsBySeverity.medium += b.medium || 0
          alertsBySeverity.low += b.low || 0
        })
      })

      // --- Build stats object ---
      setStats({
        offensive: {
          totalScans: scans.length,
          activeScans,
          vulnerabilities: vulnCounts,
        },
        defensive: {
          totalAlerts,
          activeAgents,
          offlineAgents,
          alertsBySeverity,
        },
        cti: {
          orgsCount: orgs.length,
          agentsTotal: agents.length,
        }
      })

      // --- Build vulnerability distribution chart ---
      setVulnDistribution([
        { name: 'Critical', value: vulnCounts.critical, color: '#fca5a5' },
        { name: 'High', value: vulnCounts.high, color: '#fdba74' },
        { name: 'Medium', value: vulnCounts.medium, color: '#fcd34d' },
        { name: 'Low', value: vulnCounts.low, color: '#93c5fd' },
      ].filter(d => d.value > 0))

      // --- Build activity timeline from real scans + alerts ---
      const activityItems = []
      // Recent scans
      const sortedScans = [...scans].sort((a, b) => (b.start_time || '').localeCompare(a.start_time || '')).slice(0, 5)
      sortedScans.forEach(scan => {
        activityItems.push({
          icon: scan.type === 'web' ? Zap : scan.type === 'multi' ? Globe : Search,
          color: scan.status === 'running' ? 'blue' : scan.status === 'finished' ? 'green' : 'orange',
          message: `${scan.type === 'web' ? 'ZAP' : scan.type === 'network' ? 'Nmap' : 'Multi'} scan "${scan.scan_name}" on ${scan.target} — ${scan.status}`,
          time: timeAgo(scan.start_time),
          timestamp: scan.start_time,
        })
      })
      // Recent SIEM alerts (top 5 by severity)
      const topAlerts = recentAlerts
        .map(a => ({ ...(a._source || a), _id: a._id }))
        .sort((a, b) => (b.rule?.level || 0) - (a.rule?.level || 0))
        .slice(0, 5)
      topAlerts.forEach(alert => {
        const level = alert.rule?.level || 0
        activityItems.push({
          icon: level >= 12 ? AlertTriangle : level >= 8 ? AlertCircle : Eye,
          color: level >= 12 ? 'red' : level >= 8 ? 'orange' : 'green',
          message: `[Level ${level}] ${alert.rule?.description || 'Alert'}`,
          time: timeAgo(alert['@timestamp'] || alert.timestamp),
          timestamp: alert['@timestamp'] || alert.timestamp,
        })
      })
      // Sort by recency
      activityItems.sort((a, b) => (b.timestamp || '').localeCompare(a.timestamp || ''))
      setActivities(activityItems.slice(0, 10))

      // --- Build trend data from scan dates (last 7 days) ---
      const dayNames = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
      const trend = []
      for (let i = 6; i >= 0; i--) {
        const d = new Date(now.getTime() - i * 86400000)
        const dayKey = d.toISOString().split('T')[0]
        const dayScans = scans.filter(s => (s.start_time || '').startsWith(dayKey.replace(/-/g, '-'))).length
        const dayAlerts = perOrg.reduce((sum, { week }) => sum + (week?.trend || [])
          .filter(b => (b.key || '').startsWith(dayKey))
          .reduce((n, b) => n + (b.count || 0), 0), 0)
        trend.push({ name: dayNames[d.getDay()], scans: dayScans, alerts: dayAlerts })
      }
      setTrendData(trend)

    } catch (err) {
      console.error('Dashboard fetch error:', err)
      // Set empty stats so the page still renders
      setStats({
        offensive: { totalScans: 0, activeScans: 0, vulnerabilities: { critical: 0, high: 0, medium: 0, low: 0, info: 0 } },
        defensive: { totalAlerts: 0, activeAgents: 0, offlineAgents: 0, alertsBySeverity: { critical: 0, high: 0, medium: 0, low: 0, info: 0 } },
        cti: { orgsCount: 0, agentsTotal: 0 },
      })
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchDashboardData()
  }, [fetchDashboardData])

  if (loading || !stats) {
    return (
      <div className="flex items-center justify-center min-h-[400px]">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-600"></div>
      </div>
    )
  }

  const totalVulnerabilities =
    stats.offensive.vulnerabilities.critical +
    stats.offensive.vulnerabilities.high +
    stats.offensive.vulnerabilities.medium +
    stats.offensive.vulnerabilities.low

  const totalAlerts = stats.defensive.totalAlerts
  const criticalItems = stats.offensive.vulnerabilities.critical + stats.defensive.alertsBySeverity.critical

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Security Overview</h1>
          <p className="text-gray-600 mt-1">Real-time security posture across all platforms</p>
        </div>
        <div className="flex items-center gap-3">
          <div className={`flex items-center gap-2 px-3 py-1.5 border rounded-full text-sm font-medium ${
            stats.defensive.activeAgents > 0
              ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
              : 'bg-gray-50 text-gray-500 border-gray-200'
          }`}>
            <Activity className="h-4 w-4" />
            {stats.defensive.activeAgents > 0 ? `${stats.defensive.activeAgents} Agents Online` : 'No Agents Connected'}
          </div>
          <div className="text-sm text-gray-400">
            Last updated: {new Date().toLocaleTimeString()}
          </div>
        </div>
      </div>

      {/* Critical Summary Bar */}
      {criticalItems > 0 && (
        <div className="bg-gradient-to-r from-orange-50/70 to-amber-50/70 border border-orange-100 rounded-xl p-4 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="p-2 bg-orange-100/60 rounded-lg">
              <AlertTriangle className="h-6 w-6 text-orange-400" />
            </div>
            <div>
              <p className="font-semibold text-gray-700">{criticalItems} Critical Issues Require Attention</p>
              <p className="text-sm text-gray-500">
                {stats.offensive.vulnerabilities.critical} vulnerabilities, {stats.defensive.alertsBySeverity.critical} security alerts
              </p>
            </div>
          </div>
          <Link
            href="/offsec/pentest/dashboard"
            className="px-4 py-2 bg-orange-400 text-white rounded-lg font-medium hover:bg-orange-500 transition-colors flex items-center gap-2"
          >
            View Details
            <ChevronRight className="h-4 w-4" />
          </Link>
        </div>
      )}

      {/* Category Overview Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
        {/* Offensive Solutions Card */}
        <div className="bg-white rounded-xl border border-gray-200 overflow-hidden shadow-sm hover:shadow-md transition-shadow">
          <div
            className="px-6 py-4"
            style={{ background: 'linear-gradient(to right, oklch(70.4% 0.191 22.216), oklch(65% 0.18 22))' }}
          >
            <div className="flex items-center justify-between text-white">
              <div className="flex items-center gap-3">
                <div className="p-1.5 bg-white/20 rounded-lg">
                  <Crosshair className="h-5 w-5" />
                </div>
                <h2 className="text-lg font-semibold">Offensive Solutions</h2>
              </div>
              <Link href="/offsec/pentest/dashboard" className="text-white/60 hover:text-white transition-colors">
                <ChevronRight className="h-5 w-5" />
              </Link>
            </div>
          </div>
          <div className="p-6 space-y-4">
            <div className="grid grid-cols-2 gap-4">
              <div className="text-center p-3 bg-gray-50 rounded-lg">
                <p className="text-2xl font-bold text-gray-900">{stats.offensive.totalScans}</p>
                <p className="text-xs text-gray-500">Total Scans</p>
              </div>
              <div className="text-center p-3 bg-gray-50 rounded-lg">
                <p className="text-2xl font-bold text-gray-900">{totalVulnerabilities}</p>
                <p className="text-xs text-gray-500">Vulnerabilities</p>
              </div>
            </div>
            <div className="space-y-2">
              <div className="flex items-center justify-between text-sm">
                <span className="text-gray-500">Critical</span>
                <span className="font-medium text-rose-400">{stats.offensive.vulnerabilities.critical}</span>
              </div>
              <div className="flex items-center justify-between text-sm">
                <span className="text-gray-500">High</span>
                <span className="font-medium text-orange-400">{stats.offensive.vulnerabilities.high}</span>
              </div>
              <div className="flex items-center justify-between text-sm">
                <span className="text-gray-500">Active Scans</span>
                <span className="font-medium text-slate-500">{stats.offensive.activeScans}</span>
              </div>
            </div>
            <div className="pt-3 border-t border-gray-100 grid grid-cols-2 gap-2">
              <Link href="/offsec/pentest/scans" className="flex items-center gap-2 text-sm text-gray-600 hover:text-slate-900 transition-colors">
                <Globe className="h-4 w-4" /> Scans
              </Link>
              <Link href="/offsec/ssl" className="flex items-center gap-2 text-sm text-gray-600 hover:text-slate-900 transition-colors">
                <Lock className="h-4 w-4" /> SSL Check
              </Link>
              <Link href="/offsec/darkweb/monitor" className="flex items-center gap-2 text-sm text-gray-600 hover:text-slate-900 transition-colors">
                <EyeOff className="h-4 w-4" /> Darkweb
              </Link>
              <Link href="/offsec/pentest/assets" className="flex items-center gap-2 text-sm text-gray-600 hover:text-slate-900 transition-colors">
                <Server className="h-4 w-4" /> Assets
              </Link>
            </div>
          </div>
        </div>

        {/* Defensive Solutions Card */}
        <div className="bg-white rounded-xl border border-gray-200 overflow-hidden shadow-sm hover:shadow-md transition-shadow">
          <div
            className="px-6 py-4"
            style={{ background: 'linear-gradient(to right, oklch(72% 0.15 160), oklch(68% 0.14 170))' }}
          >
            <div className="flex items-center justify-between text-white">
              <div className="flex items-center gap-3">
                <div className="p-1.5 bg-white/20 rounded-lg">
                  <ShieldCheck className="h-5 w-5" />
                </div>
                <h2 className="text-lg font-semibold">Defensive Solutions</h2>
              </div>
              <Link href="/defsec/siem" className="text-white/60 hover:text-white transition-colors">
                <ChevronRight className="h-5 w-5" />
              </Link>
            </div>
          </div>
          <div className="p-6 space-y-4">
            <div className="grid grid-cols-2 gap-4">
              <div className="text-center p-3 bg-gray-50 rounded-lg">
                <p className="text-2xl font-bold text-gray-900">{stats.defensive.totalAlerts}</p>
                <p className="text-xs text-gray-500">Alerts (24h)</p>
              </div>
              <div className="text-center p-3 bg-gray-50 rounded-lg">
                <p className="text-2xl font-bold text-gray-900">{stats.defensive.activeAgents}</p>
                <p className="text-xs text-gray-500">Active Agents</p>
              </div>
            </div>
            <div className="space-y-2">
              <div className="flex items-center justify-between text-sm">
                <span className="text-gray-500">Critical Alerts</span>
                <span className="font-medium text-rose-400">{stats.defensive.alertsBySeverity.critical}</span>
              </div>
              <div className="flex items-center justify-between text-sm">
                <span className="text-gray-500">High Alerts</span>
                <span className="font-medium text-orange-400">{stats.defensive.alertsBySeverity.high}</span>
              </div>
              <div className="flex items-center justify-between text-sm">
                <span className="text-gray-500">Medium Alerts</span>
                <span className="font-medium text-amber-400">{stats.defensive.alertsBySeverity.medium}</span>
              </div>
            </div>
            <div className="pt-3 border-t border-gray-100">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Wifi className="h-4 w-4 text-emerald-400" />
                  <span className="text-sm text-gray-500">{stats.defensive.activeAgents} Online</span>
                </div>
                <div className="flex items-center gap-2">
                  <WifiOff className="h-4 w-4 text-gray-300" />
                  <span className="text-sm text-gray-500">{stats.defensive.offlineAgents} Offline</span>
                </div>
              </div>
              <Link href="/defsec/siem" className="mt-3 flex items-center gap-2 text-sm text-gray-500 hover:text-teal-500 transition-colors">
                <Eye className="h-4 w-4" /> SIEM Dashboard
              </Link>
            </div>
          </div>
        </div>

        {/* CTI Tools Card */}
        <div className="bg-white rounded-xl border border-gray-200 overflow-hidden shadow-sm hover:shadow-md transition-shadow">
          <div
            className="px-6 py-4"
            style={{ background: 'linear-gradient(to right, oklch(65% 0.18 280), oklch(60% 0.17 290))' }}
          >
            <div className="flex items-center justify-between text-white">
              <div className="flex items-center gap-3">
                <div className="p-1.5 bg-white/20 rounded-lg">
                  <Brain className="h-5 w-5" />
                </div>
                <h2 className="text-lg font-semibold">CTI Tools</h2>
              </div>
              <Link href="/cti/vsp" className="text-white/60 hover:text-white transition-colors">
                <ChevronRight className="h-5 w-5" />
              </Link>
            </div>
          </div>
          <div className="p-6 space-y-4">
            <div className="grid grid-cols-2 gap-4">
              <div className="text-center p-3 bg-gray-50 rounded-lg">
                <p className="text-2xl font-bold text-gray-900">{stats.cti.orgsCount}</p>
                <p className="text-xs text-gray-500">Organizations</p>
              </div>
              <div className="text-center p-3 bg-gray-50 rounded-lg">
                <p className="text-2xl font-bold text-gray-900">{stats.cti.agentsTotal}</p>
                <p className="text-xs text-gray-500">Total Agents</p>
              </div>
            </div>
            <div className="space-y-2">
              <div className="flex items-center justify-between text-sm">
                <span className="text-gray-500">Total Scans</span>
                <span className="font-medium text-violet-400">{stats.offensive.totalScans}</span>
              </div>
              <div className="flex items-center justify-between text-sm">
                <span className="text-gray-500">Total Vulnerabilities</span>
                <span className="font-medium text-orange-400">{totalVulnerabilities}</span>
              </div>
              <div className="flex items-center justify-between text-sm">
                <span className="text-gray-500">SIEM Alerts (24h)</span>
                <span className="font-medium text-rose-400">{stats.defensive.totalAlerts}</span>
              </div>
            </div>
            <div className="pt-3 border-t border-gray-100 grid grid-cols-2 gap-2">
              <Link href="/cti/vsp" className="flex items-center gap-2 text-sm text-gray-600 hover:text-purple-600 transition-colors">
                <Calculator className="h-4 w-4" /> VSP Predictor
              </Link>
              <Link href="/cti/redflags" className="flex items-center gap-2 text-sm text-gray-600 hover:text-purple-600 transition-colors">
                <Flag className="h-4 w-4" /> Red Flags
              </Link>
            </div>
          </div>
        </div>
      </div>

      {/* Charts Row */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Activity Trend Chart */}
        <div className="bg-white rounded-xl border border-gray-200 p-6 shadow-sm">
          <h3 className="text-lg font-semibold text-gray-900 mb-4 flex items-center gap-2">
            <BarChart3 className="h-5 w-5 text-slate-500" />
            Weekly Activity Trend
          </h3>
          <div className="h-64">
            {trendData.some(d => d.scans > 0 || d.alerts > 0) ? (
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={trendData}>
                  <defs>
                    <linearGradient id="colorScans" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#3b82f6" stopOpacity={0.3}/>
                      <stop offset="95%" stopColor="#3b82f6" stopOpacity={0}/>
                    </linearGradient>
                    <linearGradient id="colorAlerts" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#10b981" stopOpacity={0.3}/>
                      <stop offset="95%" stopColor="#10b981" stopOpacity={0}/>
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
                  <XAxis dataKey="name" tick={{ fill: '#6b7280', fontSize: 12 }} />
                  <YAxis tick={{ fill: '#6b7280', fontSize: 12 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: 'white',
                      border: '1px solid #e5e7eb',
                      borderRadius: '8px',
                      boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.1)'
                    }}
                  />
                  <Legend />
                  <Area type="monotone" dataKey="scans" stroke="#3b82f6" fillOpacity={1} fill="url(#colorScans)" name="Scans" />
                  <Area type="monotone" dataKey="alerts" stroke="#10b981" fillOpacity={1} fill="url(#colorAlerts)" name="Alerts" />
                </AreaChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center text-gray-400">No activity data in the last 7 days</div>
            )}
          </div>
        </div>

        {/* Vulnerability Distribution Chart */}
        <div className="bg-white rounded-xl border border-gray-200 p-6 shadow-sm">
          <h3 className="text-lg font-semibold text-gray-900 mb-4 flex items-center gap-2">
            <PieChart className="h-5 w-5 text-slate-500" />
            Vulnerability Distribution
          </h3>
          <div className="h-64">
            {vulnDistribution.length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <RePieChart>
                  <Pie
                    data={vulnDistribution}
                    cx="50%"
                    cy="50%"
                    innerRadius={60}
                    outerRadius={90}
                    paddingAngle={5}
                    dataKey="value"
                    label={({ name, percent }) => `${name} ${(percent * 100).toFixed(0)}%`}
                  >
                    {vulnDistribution.map((entry, index) => (
                      <Cell key={`cell-${index}`} fill={entry.color} />
                    ))}
                  </Pie>
                  <Tooltip />
                  <Legend />
                </RePieChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center text-gray-400">No vulnerabilities found in scans</div>
            )}
          </div>
        </div>
      </div>

      {/* Recent Activity & Quick Stats */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Recent Activity Timeline */}
        <div className="lg:col-span-2 bg-white rounded-xl border border-gray-200 p-6 shadow-sm">
          <div className="flex items-center justify-between mb-4">
            <h3 className="text-lg font-semibold text-gray-900 flex items-center gap-2">
              <Activity className="h-5 w-5 text-slate-500" />
              Recent Activity
            </h3>
            <span className="text-xs text-gray-400 bg-gray-100 px-2 py-1 rounded-full">Live data</span>
          </div>
          <div className="space-y-3 max-h-[350px] overflow-y-auto">
            {activities.length > 0 ? activities.map((activity, index) => {
              const IconComponent = activity.icon
              return (
                <div key={index} className="flex items-start gap-3 p-3 rounded-lg hover:bg-gray-50 transition-colors">
                  <div className={`p-2 rounded-lg ${getColorClass(activity.color)}`}>
                    <IconComponent className="h-4 w-4" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="text-sm text-gray-900">{activity.message}</p>
                    <p className="text-xs text-gray-500 mt-1 flex items-center gap-1">
                      <Clock className="h-3 w-3" /> {activity.time}
                    </p>
                  </div>
                </div>
              )
            }) : (
              <div className="text-center text-gray-400 py-8">No recent activity</div>
            )}
          </div>
        </div>

        {/* Quick Stats */}
        <div className="space-y-4">
          {/* Alert Severity Breakdown */}
          <div className="bg-white rounded-xl border border-gray-200 p-4 shadow-sm">
            <h4 className="text-sm font-semibold text-gray-700 mb-3 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 text-slate-500" />
              Alert Severity (24h)
            </h4>
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <XCircle className="h-4 w-4 text-rose-400" />
                  <span className="text-sm text-gray-500">Critical</span>
                </div>
                <span className="font-medium text-rose-400">{stats.defensive.alertsBySeverity.critical}</span>
              </div>
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <AlertCircle className="h-4 w-4 text-orange-400" />
                  <span className="text-sm text-gray-500">High</span>
                </div>
                <span className="font-medium text-orange-400">{stats.defensive.alertsBySeverity.high}</span>
              </div>
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 text-amber-400" />
                  <span className="text-sm text-gray-500">Medium</span>
                </div>
                <span className="font-medium text-amber-400">{stats.defensive.alertsBySeverity.medium}</span>
              </div>
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <CheckCircle className="h-4 w-4 text-blue-300" />
                  <span className="text-sm text-gray-500">Low / Info</span>
                </div>
                <span className="font-medium text-blue-400">{stats.defensive.alertsBySeverity.low + stats.defensive.alertsBySeverity.info}</span>
              </div>
            </div>
          </div>

          {/* Assets Overview */}
          <div className="bg-white rounded-xl border border-gray-200 p-4 shadow-sm">
            <h4 className="text-sm font-semibold text-gray-700 mb-3 flex items-center gap-2">
              <Server className="h-4 w-4 text-slate-500" />
              Platform Overview
            </h4>
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-sm text-gray-500">Scans Run</span>
                <span className="font-semibold text-gray-800">{stats.offensive.totalScans}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-sm text-gray-500">Agents Deployed</span>
                <span className="font-semibold text-gray-800">{stats.cti.agentsTotal}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-sm text-gray-500">Organizations</span>
                <span className="font-semibold text-gray-800">{stats.cti.orgsCount}</span>
              </div>
            </div>
          </div>

          {/* Security Score */}
          <div
            className="rounded-xl p-4"
            style={{ background: 'linear-gradient(to bottom right, oklch(86.5% 0.127 207.078), oklch(80% 0.12 210))' }}
          >
            <h4 className="text-sm font-semibold mb-3 flex items-center gap-2 text-slate-700">
              <Zap className="h-4 w-4" />
              Security Score
            </h4>
            {(() => {
              // Simple score: penalize for critical/high vulns and alerts
              const vulnPenalty = stats.offensive.vulnerabilities.critical * 10 + stats.offensive.vulnerabilities.high * 5 + stats.offensive.vulnerabilities.medium * 2
              const alertPenalty = stats.defensive.alertsBySeverity.critical * 8 + stats.defensive.alertsBySeverity.high * 3
              const agentBonus = stats.defensive.activeAgents > 0 ? 10 : 0
              const score = Math.max(0, Math.min(100, 100 - vulnPenalty - alertPenalty + agentBonus))
              return (
                <div>
                  <div className="flex items-end justify-between">
                    <div>
                      <p className="text-4xl font-bold text-slate-800">{score}</p>
                      <p className="text-xs text-slate-600">out of 100</p>
                    </div>
                    <div className="text-right">
                      <p className="text-xs text-slate-600">
                        {score >= 80 ? 'Good' : score >= 50 ? 'Needs Attention' : 'Critical'}
                      </p>
                    </div>
                  </div>
                  <div className="mt-3 w-full bg-white/50 rounded-full h-2">
                    <div
                      className={`h-2 rounded-full ${score >= 80 ? 'bg-emerald-500' : score >= 50 ? 'bg-amber-500' : 'bg-rose-500'}`}
                      style={{ width: `${score}%` }}
                    />
                  </div>
                </div>
              )
            })()}
          </div>
        </div>
      </div>

      {/* Quick Access Grid */}
      <div className="bg-white rounded-xl border border-gray-200 p-6">
        <h3 className="text-lg font-semibold text-gray-900 mb-4">Quick Access</h3>
        <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-8 gap-3">
          {[
            { name: 'Scans', icon: Globe, href: '/offsec/pentest/scans', bgColor: 'bg-slate-100', textColor: 'text-slate-600' },
            { name: 'Assets', icon: Server, href: '/offsec/pentest/assets', bgColor: 'bg-slate-100', textColor: 'text-slate-600' },
            { name: 'Exploits', icon: Target, href: '/offsec/pentest/exploitation', bgColor: 'bg-slate-100', textColor: 'text-slate-600' },
            { name: 'SSL Check', icon: Lock, href: '/offsec/ssl', bgColor: 'bg-slate-100', textColor: 'text-slate-600' },
            { name: 'Darkweb', icon: EyeOff, href: '/offsec/darkweb/monitor', bgColor: 'bg-slate-100', textColor: 'text-slate-600' },
            { name: 'SIEM', icon: Eye, href: '/defsec/siem', bgColor: 'bg-emerald-50', textColor: 'text-emerald-600' },
            { name: 'VSP', icon: Calculator, href: '/cti/vsp', bgColor: 'bg-violet-50', textColor: 'text-violet-600' },
            { name: 'Red Flags', icon: Flag, href: '/cti/redflags', bgColor: 'bg-violet-50', textColor: 'text-violet-600' }
          ].map((item) => (
            <Link
              key={item.name}
              href={item.href}
              className="flex flex-col items-center gap-2 p-4 rounded-xl border border-gray-100 hover:border-gray-200 hover:shadow-sm hover:bg-gray-50/50 transition-all group"
            >
              <div className={`p-3 rounded-lg ${item.bgColor} ${item.textColor} group-hover:scale-105 transition-transform`}>
                <item.icon className="h-5 w-5" />
              </div>
              <span className="text-sm font-medium text-gray-600">{item.name}</span>
            </Link>
          ))}
        </div>
      </div>
    </div>
  )
}
