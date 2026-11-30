'use client'

import React, { useState, useEffect, useCallback } from 'react'
import {
  Shield,
  AlertTriangle,
  ChevronDown,
  Download,
  Trash2,
  Save,
  RefreshCw,
  Info,
  ChevronLeft,
  ChevronRight,
  Calculator
} from 'lucide-react'
import { apiFetch } from '@/utils/apiFetch';

// CVSS Calculator utility functions
//
// The metric tokens below are the canonical vocabulary for the whole tool:
// they are the classes the encoders in backend/vsp/static/*.pkl were trained
// on, which is also what the CVSS 3.1 JSON schema uses. In particular the
// attack vector is ADJACENT_NETWORK, not ADJACENT - the short form had no
// matching <option>, no weight in this table and no class in AV_encoder.pkl,
// so it displayed one value, scored undefined and persisted a third.
const cvssWeights = {
  AV: { NETWORK: 0.85, ADJACENT_NETWORK: 0.62, LOCAL: 0.55, PHYSICAL: 0.2 },
  AC: { LOW: 0.77, HIGH: 0.44 },
  PR: {
    NONE: { UNCHANGED: 0.85, CHANGED: 0.85 },
    LOW: { UNCHANGED: 0.62, CHANGED: 0.68 },
    HIGH: { UNCHANGED: 0.27, CHANGED: 0.5 }
  },
  UI: { NONE: 0.85, REQUIRED: 0.62 },
  C: { NONE: 0, LOW: 0.22, HIGH: 0.56 },
  I: { NONE: 0, LOW: 0.22, HIGH: 0.56 },
  A: { NONE: 0, LOW: 0.22, HIGH: 0.56 }
}

const METRIC_KEYS = ['AV', 'AC', 'PR', 'UI', 'S', 'C', 'I', 'A']

const DEFAULT_METRICS = {
  AV: 'NETWORK',
  AC: 'LOW',
  PR: 'NONE',
  UI: 'NONE',
  S: 'UNCHANGED',
  C: 'HIGH',
  I: 'HIGH',
  A: 'HIGH'
}

const metricOptions = {
  AV: ['NETWORK', 'ADJACENT_NETWORK', 'LOCAL', 'PHYSICAL'],
  AC: ['LOW', 'HIGH'],
  PR: ['NONE', 'LOW', 'HIGH'],
  UI: ['NONE', 'REQUIRED'],
  S: ['UNCHANGED', 'CHANGED'],
  C: ['NONE', 'LOW', 'HIGH'],
  I: ['NONE', 'LOW', 'HIGH'],
  A: ['NONE', 'LOW', 'HIGH']
}

const metricLabels = {
  AV: 'Attack Vector',
  AC: 'Attack Complexity',
  PR: 'Privileges Required',
  UI: 'User Interaction',
  S: 'Scope',
  C: 'Confidentiality',
  I: 'Integrity',
  A: 'Availability'
}

// An unknown token used to resolve to `undefined`, which made every arithmetic
// result NaN; NaN then failed every `<` test in the band chain below and fell
// through to CRITICAL. A metric this table does not know is an error, not a
// reason to report the worst case.
const requireWeight = (table, key, metric) => {
  const weight = table?.[key]
  if (typeof weight !== 'number' || !Number.isFinite(weight)) {
    throw new Error(`Unknown ${metricLabels[metric] || metric} value: ${String(key)}`)
  }
  return weight
}

// `fetch` rejects with a bare "Failed to fetch", so the messages below are
// punctuated before being glued to the sentence that follows them.
const asSentence = (message) => {
  const text = String(message ?? '').trim() || 'The request failed.'
  return /[.!?]$/.test(text) ? text : `${text}.`
}

const requireScore = (value, label) => {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new Error(`The VSP service returned a non-numeric ${label}: ${String(value)}`)
  }
  return value
}

// CVSS 3.1 qualitative severity rating scale (specification table 14). Always
// applied to the score that is actually displayed, so the two cannot disagree.
const severityFromScore = (score) => {
  if (typeof score !== 'number' || !Number.isFinite(score)) {
    throw new Error(`Cannot derive a severity band from a non-numeric score: ${String(score)}`)
  }
  if (score === 0) return 'NONE'
  if (score < 4) return 'LOW'
  if (score < 7) return 'MEDIUM'
  if (score < 9) return 'HIGH'
  return 'CRITICAL'
}

// CVSS reports one decimal place; band and display must come from the same
// number, or 6.96 prints as "7.0" and bands as MEDIUM.
const toReportedScore = (value, label) => Number(requireScore(value, label).toFixed(1))

const calculateCVSS = (metrics) => {
  const { AV, AC, PR, UI, S, C, I, A } = metrics

  const avWeight = requireWeight(cvssWeights.AV, AV, 'AV')
  const acWeight = requireWeight(cvssWeights.AC, AC, 'AC')
  if (!cvssWeights.PR[PR]) {
    throw new Error(`Unknown ${metricLabels.PR} value: ${String(PR)}`)
  }
  const prWeight = requireWeight(cvssWeights.PR[PR], S, 'S')
  const uiWeight = requireWeight(cvssWeights.UI, UI, 'UI')

  const exploitability = 8.22 * avWeight * acWeight * prWeight * uiWeight

  const cWeight = requireWeight(cvssWeights.C, C, 'C')
  const iWeight = requireWeight(cvssWeights.I, I, 'I')
  const aWeight = requireWeight(cvssWeights.A, A, 'A')

  const iscBase = 1 - ((1 - cWeight) * (1 - iWeight) * (1 - aWeight))
  let impact

  if (S === 'UNCHANGED') {
    impact = 6.42 * iscBase
  } else {
    impact = 7.52 * (iscBase - 0.029) - 3.25 * Math.pow(iscBase - 0.02, 15)
  }

  let baseScore
  if (impact <= 0) {
    baseScore = 0
  } else if (S === 'UNCHANGED') {
    baseScore = Math.min(impact + exploitability, 10)
  } else {
    baseScore = Math.min(1.08 * (impact + exploitability), 10)
  }

  baseScore = Math.ceil(baseScore * 10) / 10

  return {
    cvssScore: baseScore.toFixed(1),
    exploitabilityScore: Math.min(exploitability, 3.89).toFixed(2),
    impactScore: Math.max(0, impact).toFixed(2),
    severity: severityFromScore(baseScore)
  }
}

// The /predict response, validated. A TypeError on `pv.AV` used to be caught by
// the same handler as a network failure and turned into a fabricated score, so
// every field the UI reads is checked before any of it is rendered.
const parsePrediction = (data, description) => {
  if (!data || typeof data !== 'object') {
    throw new Error('The VSP service returned a response that was not a JSON object.')
  }
  const pv = data.predicted_vector
  if (!pv || typeof pv !== 'object') {
    throw new Error('The VSP service returned no predicted_vector.')
  }

  const metrics = {}
  for (const key of METRIC_KEYS) {
    const value = pv[key]
    if (!metricOptions[key].includes(value)) {
      throw new Error(`The VSP service returned an unknown ${metricLabels[key]} value: ${String(value)}`)
    }
    metrics[key] = value
  }

  const score = toReportedScore(data.cvss_score, 'CVSS score')

  return {
    metrics,
    results: {
      description,
      ...metrics,
      cvssScore: score.toFixed(1),
      exploitabilityScore: requireScore(data.exploitability_score, 'exploitability score').toFixed(2),
      impactScore: requireScore(data.impact_score, 'impact score').toFixed(2),
      // Banded here rather than taken from data.base_severity: the score and
      // the band the reader sees then come from one number by construction.
      severity: severityFromScore(score),
      vector: typeof data.cvss_vector === 'string' ? data.cvss_vector : generateCVSSVector(metrics),
      source: 'model'
    }
  }
}

const generateCVSSVector = (metrics) => {
  return `CVSS:3.1/AV:${metrics.AV[0]}/AC:${metrics.AC[0]}/PR:${metrics.PR[0]}/UI:${metrics.UI[0]}/S:${metrics.S[0]}/C:${metrics.C[0]}/I:${metrics.I[0]}/A:${metrics.A[0]}`
}

const getSeverityColor = (severity) => {
  switch (severity?.toUpperCase()) {
    case 'CRITICAL': return 'bg-red-500 text-white'
    case 'HIGH': return 'bg-orange-500 text-white'
    case 'MEDIUM': return 'bg-yellow-500 text-black'
    case 'LOW': return 'bg-green-500 text-white'
    default: return 'bg-gray-500 text-white'
  }
}

const getSeverityBorder = (severity) => {
  switch (severity?.toUpperCase()) {
    case 'CRITICAL': return 'border-red-500'
    case 'HIGH': return 'border-orange-500'
    case 'MEDIUM': return 'border-yellow-500'
    case 'LOW': return 'border-green-500'
    default: return 'border-gray-500'
  }
}

const VSP_API_URL = process.env.NEXT_PUBLIC_VSP_API_URL || 'http://localhost:5002'
const PENTEST_API_URL = process.env.NEXT_PUBLIC_PENTEST_API_URL || 'http://localhost:3001'

export default function VSPDashboard() {
  const [description, setDescription] = useState('')
  const [predicting, setPredicting] = useState(false)
  const [results, setResults] = useState(null)
  const [history, setHistory] = useState([])
  const [currentPage, setCurrentPage] = useState(1)
  const [loadingHistory, setLoadingHistory] = useState(true)
  const [error, setError] = useState(null)
  const itemsPerPage = 5

  const fetchHistory = useCallback(async () => {
    try {
      const res = await apiFetch(`${PENTEST_API_URL}/vsp/predictions`, {
        headers: { 'ngrok-skip-browser-warning': 'true' }
      })
      if (res.ok) {
        const data = await res.json()
        setHistory(Array.isArray(data) ? data : [])
      }
    } catch (err) {
      console.error('Failed to load VSP history:', err)
    } finally {
      setLoadingHistory(false)
    }
  }, [])

  useEffect(() => {
    fetchHistory()
  }, [fetchHistory])

  // CVSS Metrics State
  const [metrics, setMetrics] = useState(DEFAULT_METRICS)

  const handlePredict = useCallback(async () => {
    if (!description.trim()) return

    setPredicting(true)
    setError(null)
    try {
      const res = await apiFetch(`${VSP_API_URL}/predict`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ description })
      })
      if (!res.ok) throw new Error(`The VSP service answered ${res.status} ${res.statusText}.`)

      const prediction = parsePrediction(await res.json(), description)
      setMetrics(prediction.metrics)
      setResults(prediction.results)
    } catch (err) {
      // There is no local substitute for a prediction: the model maps the
      // description to a metric vector and nothing in the browser can do that.
      // Scoring the component's own default metrics instead produced a
      // confident 9.8 CRITICAL for every unreachable backend, which is exactly
      // what the normal ECONNREFUSED during start-up looks like. A failed
      // prediction now shows no score at all.
      console.error('VSP prediction failed:', err)
      setResults(null)
      setError({
        title: 'No prediction was produced',
        message: `${asSentence(err.message)} Nothing has been scored. Check that the VSP service at ${VSP_API_URL} is running, then predict again.`
      })
    } finally {
      setPredicting(false)
    }
  }, [description])

  const handleMetricChange = async (metric, value) => {
    const newMetrics = { ...metrics, [metric]: value }
    setMetrics(newMetrics)

    if (!results) return

    setError(null)
    try {
      const res = await apiFetch(`${VSP_API_URL}/recalculate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(newMetrics)
      })
      if (!res.ok) throw new Error(`The VSP service answered ${res.status} ${res.statusText}.`)
      const data = await res.json()
      const score = toReportedScore(data['CVSS Score'], 'CVSS score')
      setResults({
        ...results,
        ...newMetrics,
        cvssScore: score.toFixed(1),
        exploitabilityScore: requireScore(data['Exploitability Score'], 'exploitability score').toFixed(2),
        impactScore: requireScore(data['Impact Score'], 'impact score').toFixed(2),
        severity: severityFromScore(score),
        vector: typeof data['CVSS Vector'] === 'string' ? data['CVSS Vector'] : generateCVSSVector(newMetrics),
        source: 'model'
      })
    } catch (err) {
      // Unlike a prediction, a recalculation has an honest local answer: the
      // metrics are the ones on screen and calculateCVSS is exact CVSS 3.1 for
      // them. It is used, and labelled - see the notice in the results card.
      console.warn('VSP recalculate unreachable, computing locally:', err.message)
      try {
        setResults({
          ...results,
          ...newMetrics,
          ...calculateCVSS(newMetrics),
          vector: generateCVSSVector(newMetrics),
          source: 'local'
        })
      } catch (localErr) {
        console.error('Local CVSS calculation failed:', localErr)
        setResults(null)
        setError({
          title: 'No score could be calculated',
          message: `${asSentence(localErr.message)} Nothing has been scored.`
        })
      }
    }
  }

  const handleSave = async () => {
    if (!results) return

    const entry = {
      description: results.description,
      vector: results.vector,
      cvss_score: results.cvssScore,
      exploitability_score: results.exploitabilityScore,
      impact_score: results.impactScore,
      severity: results.severity,
      metrics: { AV: metrics.AV, AC: metrics.AC, PR: metrics.PR, UI: metrics.UI, S: metrics.S, C: metrics.C, I: metrics.I, A: metrics.A },
    }

    setError(null)
    try {
      const res = await apiFetch(`${PENTEST_API_URL}/vsp/predictions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'ngrok-skip-browser-warning': 'true' },
        body: JSON.stringify(entry),
      })
      if (!res.ok) throw new Error(`The server answered ${res.status} ${res.statusText}.`)
      await fetchHistory()
      // Inside the try, and only after the save succeeded: clearing these
      // unconditionally threw the prediction away whenever the POST failed.
      setResults(null)
      setDescription('')
      setMetrics(DEFAULT_METRICS)
    } catch (err) {
      console.error('Failed to save prediction:', err)
      setError({
        title: 'The prediction was not saved',
        message: `${asSentence(err.message)} It is still on screen, so you can try again.`
      })
    }
  }

  const handleClearHistory = async () => {
    setError(null)
    try {
      const res = await apiFetch(`${PENTEST_API_URL}/vsp/predictions`, {
        method: 'DELETE',
        headers: { 'ngrok-skip-browser-warning': 'true' },
      })
      // The table used to be emptied whether or not the server agreed.
      if (!res.ok) throw new Error(`The server answered ${res.status} ${res.statusText}.`)
      setHistory([])
      setCurrentPage(1)
    } catch (err) {
      console.error('Failed to clear history:', err)
      setError({
        title: 'The history was not cleared',
        message: `${asSentence(err.message)} Nothing was removed from the table.`
      })
    }
  }

  const handleClearLast = async () => {
    if (history.length === 0) return
    const lastId = history[0]._id
    setError(null)
    try {
      const res = await apiFetch(`${PENTEST_API_URL}/vsp/predictions/${lastId}`, {
        method: 'DELETE',
        headers: { 'ngrok-skip-browser-warning': 'true' },
      })
      if (!res.ok) throw new Error(`The server answered ${res.status} ${res.statusText}.`)
      await fetchHistory()
    } catch (err) {
      console.error('Failed to delete prediction:', err)
      setError({
        title: 'The prediction was not deleted',
        message: `${asSentence(err.message)} Nothing was removed from the table.`
      })
    }
  }

  const handleDownload = () => {
    const blob = new Blob([JSON.stringify(history, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `vsp-predictions-${new Date().toISOString().split('T')[0]}.json`
    a.click()
    URL.revokeObjectURL(url)
  }

  // Pagination
  const totalPages = Math.max(1, Math.ceil(history.length / itemsPerPage))
  const paginatedHistory = history.slice((currentPage - 1) * itemsPerPage, currentPage * itemsPerPage)

  // Deleting entries used to leave the reader on "Page 3 of 2", looking at an
  // empty table that says no predictions have ever been saved.
  useEffect(() => {
    setCurrentPage((page) => Math.min(page, totalPages))
  }, [totalPages])

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">CVE Vulnerability Score Prediction</h1>
          <p className="text-gray-600 mt-1">Predict CVSS scores from vulnerability descriptions using ML models</p>
        </div>
        <div className="flex items-center gap-2">
          <div className="px-3 py-1 bg-purple-100 text-purple-700 rounded-full text-sm font-medium flex items-center gap-2">
            <Calculator className="h-4 w-4" />
            CVSS 3.1
          </div>
        </div>
      </div>

      {/* Prediction Input */}
      <div className="bg-white rounded-xl border border-gray-200 p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4">Enter Vulnerability Description</h2>
        <textarea
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="Enter vulnerability description... (e.g., 'A remote code execution vulnerability exists in Apache Log4j that allows attackers to execute arbitrary code by sending specially crafted requests...')"
          className="w-full h-32 p-4 border border-gray-300 rounded-lg focus:ring-2 focus:ring-purple-500 focus:border-purple-500 resize-none"
        />
        <div className="mt-4 flex justify-center">
          <button
            onClick={handlePredict}
            disabled={!description.trim() || predicting}
            className="px-6 py-2 bg-purple-600 text-white rounded-lg hover:bg-purple-700 disabled:bg-gray-300 disabled:cursor-not-allowed transition-colors flex items-center gap-2"
          >
            {predicting ? (
              <>
                <RefreshCw className="h-4 w-4 animate-spin" />
                Predicting...
              </>
            ) : (
              <>
                <Shield className="h-4 w-4" />
                Predict
              </>
            )}
          </button>
        </div>
      </div>

      {/* Error state. A failed request renders as a failure, never as a score. */}
      {error && (
        <div
          role="alert"
          data-testid="vsp-error"
          className="bg-red-50 border border-red-300 rounded-xl p-4 flex items-start gap-3"
        >
          <AlertTriangle className="h-5 w-5 text-red-600 shrink-0 mt-0.5" />
          <div>
            <p className="font-semibold text-red-800">{error.title}</p>
            <p className="text-sm text-red-700 mt-1">{error.message}</p>
          </div>
        </div>
      )}

      {/* Results */}
      {results && (
        <div className="bg-white rounded-xl border border-gray-200 p-6">
          {results.source === 'local' && (
            <div
              role="status"
              data-testid="vsp-local-notice"
              className="mb-6 bg-amber-50 border border-amber-300 rounded-lg p-3 flex items-start gap-2"
            >
              <Calculator className="h-4 w-4 text-amber-700 shrink-0 mt-0.5" />
              <p className="text-sm text-amber-800">
                <span className="font-semibold">Locally computed, not a model prediction.</span>{' '}
                The VSP service was unreachable, so these scores come from the built-in CVSS 3.1
                calculator applied to the metrics below.
              </p>
            </div>
          )}
          <div className="text-center mb-6">
            <h2 className="text-lg font-semibold text-gray-900 mb-2">Prediction Results (Draft) for:</h2>
            <p className="text-gray-600 italic max-w-2xl mx-auto">&ldquo;{results.description}&rdquo;</p>
            <div className="mt-4 flex justify-center">
              <div
                data-testid="vsp-score-badge"
                className={`px-6 py-3 rounded-lg font-bold text-lg ${getSeverityColor(results.severity)}`}
              >
                {results.cvssScore} - {results.severity}
              </div>
            </div>
          </div>

          <div className="grid md:grid-cols-2 gap-6">
            {/* Base Metrics Table */}
            <div>
              <h3 className="text-md font-semibold text-gray-900 mb-3 flex items-center gap-2">
                <Info className="h-4 w-4 text-purple-500" />
                Base Metrics (Editable)
              </h3>
              <div className="border border-gray-200 rounded-lg overflow-hidden">
                <table className="w-full">
                  <thead>
                    <tr className="bg-gray-50">
                      <th className="px-4 py-2 text-left text-sm font-medium text-gray-700">Metric</th>
                      <th className="px-4 py-2 text-left text-sm font-medium text-gray-700">Value</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200">
                    {['AV', 'AC', 'PR', 'UI', 'S', 'C', 'I', 'A'].map((metric) => (
                      <tr key={metric} className="hover:bg-gray-50">
                        <td className="px-4 py-2 text-sm text-gray-700">{metricLabels[metric]} ({metric})</td>
                        <td className="px-4 py-2">
                          <select
                            value={metrics[metric]}
                            onChange={(e) => handleMetricChange(metric, e.target.value)}
                            className="w-full px-2 py-1 border border-gray-300 rounded text-sm focus:ring-2 focus:ring-purple-500 focus:border-purple-500"
                          >
                            {metricOptions[metric].map((opt) => (
                              <option key={opt} value={opt}>{opt}</option>
                            ))}
                          </select>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Scores Table */}
            <div>
              <h3 className="text-md font-semibold text-gray-900 mb-3 flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 text-orange-500" />
                Calculated Scores
              </h3>
              <div className="border border-gray-200 rounded-lg overflow-hidden">
                <table className="w-full">
                  <thead>
                    <tr className="bg-gray-50">
                      <th className="px-4 py-2 text-left text-sm font-medium text-gray-700">Score</th>
                      <th className="px-4 py-2 text-left text-sm font-medium text-gray-700">Value</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200">
                    <tr className="hover:bg-gray-50">
                      <td className="px-4 py-2 text-sm text-gray-700">Base Score</td>
                      <td className="px-4 py-2">
                        <span className={`px-2 py-1 rounded font-medium ${getSeverityColor(results.severity)}`}>
                          {results.cvssScore}
                        </span>
                      </td>
                    </tr>
                    <tr className="hover:bg-gray-50">
                      <td className="px-4 py-2 text-sm text-gray-700">Severity</td>
                      <td className="px-4 py-2">
                        <span className={`px-2 py-1 rounded font-medium ${getSeverityColor(results.severity)}`}>
                          {results.severity}
                        </span>
                      </td>
                    </tr>
                    <tr className="hover:bg-gray-50">
                      <td className="px-4 py-2 text-sm text-gray-700">Exploitability Score</td>
                      <td className="px-4 py-2 text-sm font-mono">{results.exploitabilityScore}</td>
                    </tr>
                    <tr className="hover:bg-gray-50">
                      <td className="px-4 py-2 text-sm text-gray-700">Impact Score</td>
                      <td className="px-4 py-2 text-sm font-mono">{results.impactScore}</td>
                    </tr>
                    <tr className="hover:bg-gray-50">
                      <td className="px-4 py-2 text-sm text-gray-700">CVSS Vector</td>
                      <td className="px-4 py-2 text-xs font-mono text-purple-600">{results.vector}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>

          <div className="mt-6 flex justify-center">
            <button
              onClick={handleSave}
              className="px-6 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 transition-colors flex items-center gap-2"
            >
              <Save className="h-4 w-4" />
              Save to Previous Predictions
            </button>
          </div>
        </div>
      )}

      {/* History */}
      <div className="bg-white rounded-xl border border-gray-200 p-6">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold text-gray-900">Previous Predictions</h2>
          <div className="flex items-center gap-2">
            {/* Deleting predictions is disabled in the UI, as it is for scans
                (see components/scans/Scans.js). "Clear All" in particular sent
                DELETE /vsp/predictions, an unfiltered delete-everything on an
                endpoint with no authentication. */}
            <button
              onClick={handleClearLast}
              disabled
              aria-disabled="true"
              title="Deleting predictions is disabled"
              className="px-3 py-1.5 text-sm border border-gray-300 text-gray-300 rounded-lg cursor-not-allowed transition-colors flex items-center gap-1"
            >
              <Trash2 className="h-3 w-3" />
              Clear Last
            </button>
            <button
              onClick={handleClearHistory}
              disabled
              aria-disabled="true"
              title="Clearing all predictions is disabled"
              className="px-3 py-1.5 text-sm border border-gray-300 text-gray-300 rounded-lg cursor-not-allowed transition-colors flex items-center gap-1"
            >
              <Trash2 className="h-3 w-3" />
              Clear All
            </button>
            <button
              onClick={handleDownload}
              disabled={history.length === 0}
              className="px-3 py-1.5 text-sm bg-purple-600 text-white rounded-lg hover:bg-purple-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors flex items-center gap-1"
            >
              <Download className="h-3 w-3" />
              Download JSON
            </button>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="bg-gray-50 border-b border-gray-200">
                <th className="px-4 py-3 text-left text-sm font-medium text-gray-700">Description</th>
                <th className="px-4 py-3 text-left text-sm font-medium text-gray-700">CVSS Vector</th>
                <th className="px-4 py-3 text-center text-sm font-medium text-gray-700">Base Score</th>
                <th className="px-4 py-3 text-center text-sm font-medium text-gray-700">Exploitability</th>
                <th className="px-4 py-3 text-center text-sm font-medium text-gray-700">Impact</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-200">
              {paginatedHistory.length > 0 ? (
                paginatedHistory.map((entry) => (
                  <tr key={entry._id} className="hover:bg-gray-50">
                    <td className="px-4 py-3 text-sm text-gray-700 max-w-xs truncate">{entry.description}</td>
                    <td className="px-4 py-3 text-xs font-mono text-purple-600">{entry.vector}</td>
                    <td className="px-4 py-3 text-center">
                      <span className={`px-2 py-1 rounded text-sm font-medium ${getSeverityColor(entry.severity)}`}>
                        {entry.cvss_score}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-center text-sm font-mono">{entry.exploitability_score}</td>
                    <td className="px-4 py-3 text-center text-sm font-mono">{entry.impact_score}</td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={5} className="px-4 py-8 text-center text-gray-500">
                    No predictions saved yet. Make a prediction and save it to see history.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        {totalPages > 1 && (
          <div className="mt-4 flex items-center justify-center gap-4">
            <button
              onClick={() => setCurrentPage(p => Math.max(1, p - 1))}
              disabled={currentPage === 1}
              className="p-1 rounded hover:bg-gray-100 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <ChevronLeft className="h-5 w-5" />
            </button>
            <span className="text-sm text-gray-600">
              Page {currentPage} of {totalPages}
            </span>
            <button
              onClick={() => setCurrentPage(p => Math.min(totalPages, p + 1))}
              disabled={currentPage === totalPages}
              className="p-1 rounded hover:bg-gray-100 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <ChevronRight className="h-5 w-5" />
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
