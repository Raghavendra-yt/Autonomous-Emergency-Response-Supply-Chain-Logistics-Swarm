import React, { useCallback, useEffect, useState } from 'react'
import { AlertCircle } from 'lucide-react'

import { apiClient } from './api/client'
import { KpiStrip } from './components/KpiStrip'
import { SwarmPanel } from './components/SwarmPanel'
import { TacticalMap } from './components/TacticalMap'
import { TopControlBar } from './components/TopControlBar'

export function App() {
  const [health, setHealth] = useState(null)
  const [snapshot, setSnapshot] = useState(null)
  const [lastSwarm, setLastSwarm] = useState(null)
  const [loadingAction, setLoadingAction] = useState(null)
  const [errorBanner, setErrorBanner] = useState(null)
  const [autoTick, setAutoTick] = useState(true)

  const loadInitialState = useCallback(async () => {
    try {
      const [healthRes, stateRes] = await Promise.all([
        apiClient.getHealth(),
        apiClient.getState(),
      ])
      setHealth(healthRes)
      setSnapshot(stateRes.snapshot)
      setLastSwarm(stateRes.last_swarm || null)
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

  useEffect(() => {
    if (!autoTick) return undefined
    const timer = setInterval(async () => {
      if (loadingAction) return
      try {
        const res = await apiClient.tickSimulation(8)
        setSnapshot(res.snapshot)
        if (res.last_swarm) {
          setLastSwarm(res.last_swarm)
        }
      } catch {
        // Ignore transient polling failures
      }
    }, 3500)
    return () => clearInterval(timer)
  }, [autoTick, loadingAction])

  const handleTriggerDisruption = async (disruptionType) => {
    setLoadingAction(disruptionType)
    setErrorBanner(null)
    try {
      const res = await apiClient.triggerDisruption(disruptionType)
      setSnapshot(res.snapshot)
      setLastSwarm(res)
    } catch (err) {
      setErrorBanner(`Disruption simulation failed: ${err.message}`)
    } finally {
      setLoadingAction(null)
    }
  }

  const handleRunSwarm = async () => {
    setLoadingAction('SWARM')
    setErrorBanner(null)
    try {
      const res = await apiClient.runSwarmDispatch('Manual Command Center Swarm Cycle')
      setSnapshot(res.snapshot)
      setLastSwarm(res)
    } catch (err) {
      setErrorBanner(`Swarm cycle failed: ${err.message}`)
    } finally {
      setLoadingAction(null)
    }
  }

  const handleReset = async () => {
    setLoadingAction('RESET')
    setErrorBanner(null)
    try {
      const res = await apiClient.resetSimulation()
      setSnapshot(res.snapshot)
      setLastSwarm(null)
    } catch (err) {
      setErrorBanner(`Reset failed: ${err.message}`)
    } finally {
      setLoadingAction(null)
    }
  }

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

  const handleApproveDispatch = async (dispatchId) => {
    setLoadingAction(`APPROVE-${dispatchId}`)
    setErrorBanner(null)
    try {
      const res = await apiClient.approveDispatch(dispatchId)
      setSnapshot(res.snapshot)
    } catch (err) {
      setErrorBanner(`Dispatch approval failed: ${err.message}`)
    } finally {
      setLoadingAction(null)
    }
  }

  const handleOverrideRoute = async (dispatchId) => {
    setLoadingAction(`OVERRIDE-${dispatchId}`)
    setErrorBanner(null)
    try {
      const res = await apiClient.overrideDispatchRoute(dispatchId)
      setSnapshot(res.snapshot)
    } catch (err) {
      setErrorBanner(`Route override failed: ${err.message}`)
    } finally {
      setLoadingAction(null)
    }
  }

  const handleRejectDispatch = async (dispatchId) => {
    setLoadingAction(`REJECT-${dispatchId}`)
    setErrorBanner(null)
    try {
      const res = await apiClient.rejectDispatch(dispatchId)
      setSnapshot(res.snapshot)
    } catch (err) {
      setErrorBanner(`Dispatch rejection failed: ${err.message}`)
    } finally {
      setLoadingAction(null)
    }
  }

  return (
    <div className="min-h-screen flex flex-col bg-[#F8F9FA] text-[#202124]">
      <TopControlBar
        health={health}
        weather={snapshot?.weather}
        activeDisruption={snapshot?.active_disruption}
        loadingAction={loadingAction}
        executionMode={lastSwarm?.execution_mode}
        onTriggerDisruption={handleTriggerDisruption}
        onReset={handleReset}
        onRunSwarm={handleRunSwarm}
      />

      {errorBanner && (
        <div
          role="alert"
          className="max-w-[1680px] mx-auto w-full px-4 lg:px-6 pt-3"
        >
          <div className="bg-[#FCE8E6] border border-[#FAD2CF] text-[#C5221F] rounded-xl px-4 py-2.5 text-xs font-medium flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" aria-hidden="true" />
            <span>{errorBanner}</span>
          </div>
        </div>
      )}

      <KpiStrip kpis={snapshot?.kpis} />

      <div className="max-w-[1680px] mx-auto w-full px-4 lg:px-6 py-4 flex-1 flex flex-col lg:flex-row gap-4">
        {/* Center-Left Tactical Map (60% width on desktop) */}
        <main className="w-full lg:w-[60%]" aria-label="Tactical Logistics Map Workspace">
          <TacticalMap
            snapshot={snapshot}
            autoTick={autoTick}
            onToggleAutoTick={() => setAutoTick((prev) => !prev)}
            onStepTick={handleStepTick}
          />
        </main>

        {/* Right Live Swarm Reasoning & HITL Panel (40% width on desktop) */}
        <div className="w-full lg:w-[40%]">
          <SwarmPanel
            snapshot={snapshot}
            lastSwarm={lastSwarm}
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
