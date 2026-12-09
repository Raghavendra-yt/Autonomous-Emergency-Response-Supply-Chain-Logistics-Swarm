import React, { useCallback, useEffect, useState } from 'react'
import { AlertCircle } from 'lucide-react'

import { apiClient } from './api/client'
import { KpiStrip } from './components/KpiStrip'
import { MapErrorBoundary } from './components/MapErrorBoundary'
import { SwarmPanel } from './components/SwarmPanel'
import { TacticalMap } from './components/TacticalMap'
import { TopControlBar } from './components/TopControlBar'

/**
 * Root command center dashboard orchestrating SSE/HTTP telemetry streams, scenario simulation,
 * autonomous monitor state, KPI metrics, tactical Leaflet map, and 5-agent swarm HITL controls.
 */
export function App() {
  const [health, setHealth] = useState(null)
  const [snapshot, setSnapshot] = useState(null)
  const [lastSwarm, setLastSwarm] = useState(null)
  const [monitorStatus, setMonitorStatus] = useState(null)
  const [sseConnected, setSseConnected] = useState(false)
  const [loadingAction, setLoadingAction] = useState(null)
  const [errorBanner, setErrorBanner] = useState(null)

  const loadInitialState = useCallback(async () => {
    try {
      const [healthRes, stateRes] = await Promise.all([apiClient.getHealth(), apiClient.getState()])
      setHealth(healthRes)
      setSnapshot(stateRes.snapshot)
      setLastSwarm(stateRes.last_swarm || null)
      if (stateRes.monitor) {
        setMonitorStatus(stateRes.monitor)
      }
      setErrorBanner(null)
    } catch (err) {
      setErrorBanner(
        `Unable to reach AegisSwarm backend API (${err.message}). Start FastAPI via uvicorn on port 8000.`
      )
    }
  }, [])

  useEffect(() => {
    loadInitialState()
  }, [loadInitialState])

  // Subscribe to Server-Sent Events (SSE) for autonomous monitor updates & fleet telemetry
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.EventSource === 'undefined') {
      return undefined
    }

    const source = new EventSource(apiClient.getEventsStreamUrl())

    source.onopen = () => {
      setSseConnected(true)
    }

    source.addEventListener('snapshot', (event) => {
      try {
        const data = JSON.parse(event.data)
        if (data.snapshot) setSnapshot(data.snapshot)
        if (Object.prototype.hasOwnProperty.call(data, 'last_swarm')) {
          setLastSwarm(data.last_swarm)
        }
        if (data.monitor) setMonitorStatus(data.monitor)
        setSseConnected(true)
      } catch {
        // Ignore malformed SSE payload
      }
    })

    source.addEventListener('swarm', (event) => {
      try {
        const data = JSON.parse(event.data)
        if (data.swarm) {
          setLastSwarm(data.swarm)
          if (data.swarm.snapshot) setSnapshot(data.swarm.snapshot)
        }
        if (data.monitor) setMonitorStatus(data.monitor)
        setSseConnected(true)
      } catch {
        // Ignore malformed SSE payload
      }
    })

    source.addEventListener('monitor', (event) => {
      try {
        const data = JSON.parse(event.data)
        if (data.monitor) setMonitorStatus(data.monitor)
      } catch {
        // Ignore malformed SSE payload
      }
    })

    source.onerror = () => {
      setSseConnected(false)
    }

    return () => {
      source.close()
    }
  }, [])

  // Read-only polling fallback only when SSE stream is disconnected
  useEffect(() => {
    if (sseConnected) return undefined
    const timer = setInterval(async () => {
      if (loadingAction) return
      try {
        const stateRes = await apiClient.getState()
        setSnapshot(stateRes.snapshot)
        if (stateRes.last_swarm) setLastSwarm(stateRes.last_swarm)
        if (stateRes.monitor) setMonitorStatus(stateRes.monitor)
      } catch {
        // Ignore transient polling failures
      }
    }, 8000)
    return () => clearInterval(timer)
  }, [sseConnected, loadingAction])

  /**
   * Execute a mutating dashboard API action with unified loading and error-banner state.
   *
   * @param {string} actionKey Unique busy-state identifier.
   * @param {string} errorPrefix Human-readable prefix shown on API error.
   * @param {() => Promise<void>} work Async API operation to execute.
   */
  const runAction = async (actionKey, errorPrefix, work) => {
    setLoadingAction(actionKey)
    setErrorBanner(null)
    try {
      await work()
    } catch (err) {
      setErrorBanner(`${errorPrefix}: ${err.message}`)
    } finally {
      setLoadingAction(null)
    }
  }

  /**
   * Shared HITL governance handler for approving, overriding, or rejecting a dispatch.
   *
   * @param {string} actionPrefix Action token prefix (APPROVE | OVERRIDE | REJECT).
   * @param {string} dispatchId Target dispatch order identifier.
   * @param {string} errorPrefix Error banner prefix when call fails.
   * @param {(id: string) => Promise<object>} apiFn Backend governance client call.
   */
  const runGovernanceAction = (actionPrefix, dispatchId, errorPrefix, apiFn) =>
    runAction(`${actionPrefix}-${dispatchId}`, errorPrefix, async () => {
      const res = await apiFn(dispatchId)
      setSnapshot(res.snapshot)
      setLastSwarm((prev) =>
        prev ? { ...prev, snapshot: res.snapshot, dispatches: res.snapshot.dispatches } : prev
      )
    })

  const handleTriggerDisruption = (disruptionType) =>
    runAction(disruptionType, 'Disruption simulation failed', async () => {
      const res = await apiClient.triggerDisruption(disruptionType)
      setSnapshot(res.snapshot)
      setLastSwarm(res)
    })

  const handleRunSwarm = () =>
    runAction('SWARM', 'Swarm cycle failed', async () => {
      const res = await apiClient.runSwarmDispatch('Manual Command Center Swarm Cycle')
      setSnapshot(res.snapshot)
      setLastSwarm(res)
    })

  const handleReset = () =>
    runAction('RESET', 'Reset failed', async () => {
      const res = await apiClient.resetSimulation()
      setSnapshot(res.snapshot)
      setLastSwarm(null)
      if (res.monitor) setMonitorStatus(res.monitor)
    })

  const handleToggleMonitor = () =>
    runAction('MONITOR', 'Auto-Monitor toggle failed', async () => {
      const updated = await apiClient.toggleMonitor()
      setMonitorStatus(updated)
    })

  const handleStepTick = async () => {
    try {
      const res = await apiClient.tickSimulation(15)
      setSnapshot(res.snapshot)
      if (res.last_swarm) {
        setLastSwarm(res.last_swarm)
      }
    } catch (err) {
      setErrorBanner(`Telemetry tick failed: ${err.message}`)
    }
  }

  const handleApproveDispatch = (dispatchId) =>
    runGovernanceAction(
      'APPROVE',
      dispatchId,
      'Dispatch approval failed',
      apiClient.approveDispatch
    )

  const handleOverrideRoute = (dispatchId) =>
    runGovernanceAction(
      'OVERRIDE',
      dispatchId,
      'Route override failed',
      apiClient.overrideDispatchRoute
    )

  const handleRejectDispatch = (dispatchId) =>
    runGovernanceAction('REJECT', dispatchId, 'Dispatch rejection failed', apiClient.rejectDispatch)

  return (
    <div className="min-h-screen flex flex-col bg-[#F8F9FA] text-[#202124] overflow-x-hidden">
      <TopControlBar
        health={health}
        weather={snapshot?.weather}
        activeDisruption={snapshot?.active_disruption}
        monitorStatus={monitorStatus}
        sseConnected={sseConnected}
        loadingAction={loadingAction}
        executionMode={lastSwarm?.execution_mode}
        onTriggerDisruption={handleTriggerDisruption}
        onReset={handleReset}
        onRunSwarm={handleRunSwarm}
        onToggleMonitor={handleToggleMonitor}
      />

      {errorBanner && (
        <div role="alert" className="max-w-[1680px] mx-auto w-full px-4 lg:px-6 pt-3">
          <div className="bg-[#FCE8E6] border border-[#FAD2CF] text-[#C5221F] rounded-xl px-4 py-2.5 text-xs font-medium flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" aria-hidden="true" />
            <span>{errorBanner}</span>
          </div>
        </div>
      )}

      <KpiStrip
        kpis={snapshot?.kpis}
        vehicles={snapshot?.vehicles}
        loading={snapshot === null && !errorBanner}
      />

      <div className="max-w-[1680px] mx-auto w-full px-4 lg:px-6 py-4 flex-1 flex flex-col lg:flex-row gap-4">
        {/* Center-Left Tactical Map (60% width on desktop) */}
        <main className="w-full lg:w-[60%]" aria-label="Tactical Logistics Map Workspace">
          <MapErrorBoundary>
            <TacticalMap
              snapshot={snapshot}
              monitorStatus={monitorStatus}
              sseConnected={sseConnected}
              onStepTick={handleStepTick}
            />
          </MapErrorBoundary>
        </main>

        {/* Right Live Swarm Reasoning & HITL Panel (40% width on desktop) */}
        <div className="w-full lg:w-[40%]">
          <SwarmPanel
            snapshot={snapshot}
            lastSwarm={lastSwarm}
            monitorStatus={monitorStatus}
            loadingAction={loadingAction}
            onApproveDispatch={handleApproveDispatch}
            onOverrideRoute={handleOverrideRoute}
            onRejectDispatch={handleRejectDispatch}
            onRunSwarm={handleRunSwarm}
          />
        </div>
      </div>
    </div>
  )
}

export default App
