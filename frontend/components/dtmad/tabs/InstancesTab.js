'use client'

import React, { useState } from 'react'
import { Server, Power, PowerOff, Activity, Loader2, ChevronDown, ChevronRight, Play, Square, Shield, Wifi, Plus, Trash2, X } from 'lucide-react'
import { toggleDTMInstance, deleteDTMInstance, saveInstance, fetchTsharkProcesses, enableTsharkProcess, disableTsharkProcess } from '@/utils/dtmadActions'

export default function InstancesTab({ instances, onRefresh }) {
  const [expandedInstance, setExpandedInstance] = useState(null)
  const [processes, setProcesses] = useState({})
  const [actionLoading, setActionLoading] = useState(null)
  const [showForm, setShowForm] = useState(false)
  const [processError, setProcessError] = useState(null)
  const [form, setForm] = useState({ name: '', key: '', description: '', url: '', hasTshark: false, hasSuricata: false, isMaster: false })

  const handleToggle = async (id) => {
    setActionLoading(`toggle-${id}`)
    try {
      await toggleDTMInstance(id)
      onRefresh()
    } catch (err) {
      console.error('Toggle failed:', err)
    } finally {
      setActionLoading(null)
    }
  }

  const handleSaveInstance = async () => {
    if (!form.name || !form.url) return
    setActionLoading('save-instance')
    try {
      await saveInstance(form)
      setShowForm(false)
      setForm({ name: '', key: '', description: '', url: '', hasTshark: false, hasSuricata: false, isMaster: false })
      onRefresh()
    } catch (err) {
      console.error('Save instance failed:', err)
    } finally {
      setActionLoading(null)
    }
  }

  const handleDelete = async (id) => {
    if (!confirm('Delete this instance?')) return
    setActionLoading(`delete-${id}`)
    try {
      await deleteDTMInstance(id)
      onRefresh()
    } catch (err) {
      console.error('Delete failed:', err)
    } finally {
      setActionLoading(null)
    }
  }

  const loadProcesses = async (instanceId) => {
    try {
      const procs = await fetchTsharkProcesses(instanceId)
      setProcesses(prev => ({ ...prev, [instanceId]: Array.isArray(procs) ? procs : [] }))
    } catch (err) {
      console.error('Load tshark processes failed:', err)
      setProcessError(`Could not load tshark processes: ${err.message}`)
      setProcesses(prev => ({ ...prev, [instanceId]: [] }))
    }
  }

  const handleExpand = async (instance) => {
    const id = instance.id
    if (expandedInstance === id) {
      setExpandedInstance(null)
      return
    }
    setExpandedInstance(id)
    setProcessError(null)
    if (!processes[id]) {
      await loadProcesses(id)
    }
  }

  // Tshark is a one-process tool (DtmTools.TSHARK.oneProcess): a single OS process covers every
  // configured interface, and the per-interface pids are not keys in the tool manager's process
  // map. /tshark/start|stop/{pid} therefore answers "invalid pid" for them - enable/disable are
  // the per-interface operations (they restart the single capture with that interface on or off).
  const handleToggleCaptureInterface = async (captureInterface, instanceId) => {
    const enable = captureInterface.enabled === false
    const label = captureInterface.interfaceName || captureInterface.interfaceFullName || captureInterface.pid
    setActionLoading(`interface-${captureInterface.pid}`)
    setProcessError(null)
    try {
      if (enable) {
        await enableTsharkProcess(captureInterface.pid, instanceId)
      } else {
        await disableTsharkProcess(captureInterface.pid, instanceId)
      }
      await loadProcesses(instanceId)
    } catch (err) {
      console.error('Tshark enable/disable failed:', err)
      setProcessError(`${enable ? 'Enable' : 'Disable'} ${label} failed: ${err.message}`)
    } finally {
      setActionLoading(null)
    }
  }

  if (!instances?.length && !showForm) {
    return (
      <div className="text-center py-12">
        <Server className="w-12 h-12 text-slate-300 mx-auto mb-4" />
        <p className="text-slate-500">No instances found</p>
        <p className="text-xs text-slate-400 mt-1">Make sure the DTM backend is running</p>
        <button onClick={() => setShowForm(true)} className="mt-4 px-4 py-2 bg-teal-600 text-white text-sm rounded-lg hover:bg-teal-700 inline-flex items-center gap-2">
          <Plus className="w-4 h-4" /> Add Instance
        </button>
      </div>
    )
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between mb-4">
        <h3 className="font-semibold text-slate-900">DTM Instances ({instances?.length || 0})</h3>
        <button onClick={() => setShowForm(!showForm)} className="px-3 py-1.5 bg-teal-600 text-white text-xs rounded-lg hover:bg-teal-700 inline-flex items-center gap-1.5">
          {showForm ? <X className="w-3.5 h-3.5" /> : <Plus className="w-3.5 h-3.5" />}
          {showForm ? 'Cancel' : 'Add Instance'}
        </button>
      </div>

      {showForm && (
        <div className="bg-white border border-teal-200 rounded-xl p-4 mb-4 space-y-3">
          <div className="grid grid-cols-2 gap-3">
            <input value={form.name} onChange={e => setForm(f => ({ ...f, name: e.target.value }))} placeholder="Name *" className="px-3 py-2 border border-slate-200 rounded-lg text-sm" />
            <input value={form.key} onChange={e => setForm(f => ({ ...f, key: e.target.value }))} placeholder="Key (e.g. local-001)" className="px-3 py-2 border border-slate-200 rounded-lg text-sm" />
            <input value={form.url} onChange={e => setForm(f => ({ ...f, url: e.target.value }))} placeholder="URL * (e.g. http://localhost:8087)" className="px-3 py-2 border border-slate-200 rounded-lg text-sm" />
            <input value={form.description} onChange={e => setForm(f => ({ ...f, description: e.target.value }))} placeholder="Description" className="px-3 py-2 border border-slate-200 rounded-lg text-sm" />
          </div>
          <div className="flex items-center gap-4">
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input type="checkbox" checked={form.hasTshark} onChange={e => setForm(f => ({ ...f, hasTshark: e.target.checked }))} className="rounded" /> Tshark
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input type="checkbox" checked={form.hasSuricata} onChange={e => setForm(f => ({ ...f, hasSuricata: e.target.checked }))} className="rounded" /> Suricata
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input type="checkbox" checked={form.isMaster} onChange={e => setForm(f => ({ ...f, isMaster: e.target.checked }))} className="rounded" /> Master
            </label>
            <button onClick={handleSaveInstance} disabled={actionLoading === 'save-instance' || !form.name || !form.url} className="ml-auto px-4 py-2 bg-teal-600 text-white text-sm rounded-lg hover:bg-teal-700 disabled:opacity-50 inline-flex items-center gap-2">
              {actionLoading === 'save-instance' ? <Loader2 className="w-4 h-4 animate-spin" /> : <Plus className="w-4 h-4" />} Save
            </button>
          </div>
        </div>
      )}

      <div className="space-y-3">
        {instances.map((instance) => (
          <div key={instance.id} className="bg-white border border-slate-200 rounded-xl overflow-hidden">
            <div
              className="flex items-center justify-between p-4 cursor-pointer hover:bg-slate-50"
              onClick={() => handleExpand(instance)}
            >
              <div className="flex items-center gap-3">
                {expandedInstance === instance.id ? (
                  <ChevronDown className="w-4 h-4 text-slate-400" />
                ) : (
                  <ChevronRight className="w-4 h-4 text-slate-400" />
                )}
                {/* Up/down indicator */}
                <div className={`w-3 h-3 rounded-full ${instance.up ? 'bg-emerald-500' : instance.enabled ? 'bg-amber-400' : 'bg-slate-300'}`} />
                <div>
                  <div className="flex items-center gap-2">
                    <p className="font-medium text-slate-900">{instance.name || `Instance ${instance.id}`}</p>
                    {instance.isMaster && (
                      <span className="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-teal-100 text-teal-700 uppercase">Master</span>
                    )}
                  </div>
                  <p className="text-xs text-slate-500">{instance.description || instance.url || 'No description'}</p>
                  <div className="flex items-center gap-2 mt-1">
                    <span className="text-[10px] font-mono text-slate-400">{instance.key || ''}</span>
                    <span className="text-[10px] text-slate-400">{instance.url || ''}</span>
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-2">
                {/* Capability badges */}
                {instance.hasSuricata && (
                  <span className="flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium bg-purple-100 text-purple-700">
                    <Shield className="w-3 h-3" /> Suricata
                  </span>
                )}
                {instance.hasTshark && (
                  <span className="flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium bg-blue-100 text-blue-700">
                    <Wifi className="w-3 h-3" /> Tshark
                  </span>
                )}

                {/* Status */}
                <span className={`px-2 py-1 rounded text-xs font-medium ${
                  instance.up ? 'bg-emerald-100 text-emerald-800'
                    : instance.enabled ? 'bg-amber-100 text-amber-800'
                    : 'bg-slate-100 text-slate-600'
                }`}>
                  {instance.up ? 'Online' : instance.enabled ? 'Enabled' : 'Disabled'}
                </span>

                <button
                  onClick={(e) => { e.stopPropagation(); handleToggle(instance.id); }}
                  disabled={actionLoading === `toggle-${instance.id}`}
                  className={`p-2 rounded-lg transition-colors ${
                    instance.enabled
                      ? 'text-red-600 hover:bg-red-50'
                      : 'text-emerald-600 hover:bg-emerald-50'
                  }`}
                >
                  {actionLoading === `toggle-${instance.id}` ? (
                    <Loader2 className="w-4 h-4 animate-spin" />
                  ) : instance.enabled ? (
                    <PowerOff className="w-4 h-4" />
                  ) : (
                    <Power className="w-4 h-4" />
                  )}
                </button>
                <button
                  onClick={(e) => { e.stopPropagation(); handleDelete(instance.id); }}
                  disabled={actionLoading === `delete-${instance.id}`}
                  className="p-2 rounded-lg text-slate-400 hover:text-red-600 hover:bg-red-50 transition-colors"
                >
                  {actionLoading === `delete-${instance.id}` ? (
                    <Loader2 className="w-4 h-4 animate-spin" />
                  ) : (
                    <Trash2 className="w-4 h-4" />
                  )}
                </button>
              </div>
            </div>

            {/* Expanded: Show processes */}
            {expandedInstance === instance.id && (
              <div className="border-t border-slate-200 bg-slate-50 p-4">
                <h4 className="text-sm font-semibold text-slate-700 mb-3 flex items-center gap-2">
                  <Activity className="w-4 h-4" />
                  Tshark Capture
                </h4>
                {processError && (
                  <p className="text-xs text-red-600 mb-2">{processError}</p>
                )}
                {processes[instance.id]?.length > 0 ? (
                  <div className="space-y-2">
                    {/* The endpoint returns ToolProcessStatusModel: liveness (alive/starting/info/
                        noPcap) on the status itself, and one ProcessModel per capture interface in
                        processModelList (processModel for the non one-process tools). */}
                    {processes[instance.id].map((status, statusIdx) => {
                      const captureInterfaces = status.processModelList?.length
                        ? status.processModelList
                        : (status.processModel ? [status.processModel] : [])
                      const stateLabel = status.starting ? 'Starting' : status.alive ? 'Running' : 'Stopped'
                      const stateStyle = status.starting
                        ? 'bg-amber-100 text-amber-700'
                        : status.alive ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-100 text-slate-600'
                      return (
                        <div key={statusIdx} className="bg-white rounded-lg border border-slate-200">
                          <div className="flex items-center justify-between p-3">
                            <div>
                              <p className="text-sm font-medium text-slate-800">Capture process</p>
                              <p className="text-xs text-slate-500">
                                {status.alive
                                  ? `${status.noPcap || 0} pcap file(s) written`
                                  : (status.info || 'not running')}
                              </p>
                            </div>
                            <span className={`px-2 py-0.5 rounded text-xs ${stateStyle}`}>{stateLabel}</span>
                          </div>
                          {captureInterfaces.length === 0 ? (
                            <p className="text-xs text-slate-500 px-3 pb-3">No capture interface configured</p>
                          ) : captureInterfaces.map((captureInterface, idx) => (
                            <div key={captureInterface.pid || idx} className="flex items-center justify-between px-3 py-2 border-t border-slate-100">
                              <div>
                                <p className="text-sm text-slate-700">
                                  {captureInterface.interfaceDisplayName || captureInterface.interfaceName || captureInterface.interfaceFullName || `Process ${captureInterface.pid}`}
                                </p>
                                <p className="text-xs text-slate-500">
                                  {captureInterface.interfaceName && `Interface: ${captureInterface.interfaceName}`}
                                  {captureInterface.filterName && ` | Filter: ${captureInterface.filterName}`}
                                </p>
                              </div>
                              <div className="flex items-center gap-2">
                                <span className={`px-2 py-0.5 rounded text-xs ${
                                  captureInterface.enabled === false
                                    ? 'bg-slate-100 text-slate-600'
                                    : captureInterface.active ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'
                                }`}>
                                  {captureInterface.enabled === false ? 'Disabled' : captureInterface.active ? 'Active' : 'Idle'}
                                </span>
                                <button
                                  onClick={() => handleToggleCaptureInterface(captureInterface, instance.id)}
                                  disabled={actionLoading === `interface-${captureInterface.pid}` || captureInterface.pid == null}
                                  title={captureInterface.enabled === false ? 'Enable this interface' : 'Disable this interface'}
                                  className={`p-1.5 rounded ${captureInterface.enabled === false ? 'text-emerald-600 hover:bg-emerald-50' : 'text-red-600 hover:bg-red-50'}`}
                                >
                                  {actionLoading === `interface-${captureInterface.pid}`
                                    ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                    : captureInterface.enabled === false ? <Play className="w-3.5 h-3.5" /> : <Square className="w-3.5 h-3.5" />}
                                </button>
                              </div>
                            </div>
                          ))}
                        </div>
                      )
                    })}
                  </div>
                ) : (
                  <p className="text-sm text-slate-500">No processes configured</p>
                )}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}
