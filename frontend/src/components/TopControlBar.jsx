import React from 'react'
import {
  Activity,
  AlertTriangle,
  CloudRain,
  Construction,
  Play,
  Radio,
  RotateCcw,
  ShieldCheck,
  TrendingUp,
} from 'lucide-react'

function formatShortTime(isoString) {
  if (!isoString) return 'pending'
  const dt = new Date(isoString)
  if (Number.isNaN(dt.getTime())) return 'pending'
  return dt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

function getEnginePresentation(executionMode, health) {
  const geminiReady = Boolean(health?.gemini_configured)
  if (executionMode === 'gemini') {
    return {
      label: `Gemini Live (${health?.pro_model || 'gemini-2.5-pro'})`,
      tone: 'bg-[#E8F0FE] text-[#1557B0] border-[#D2E3FC]',
      dot: 'bg-[#1A73E8]',
    }
  }
  if (executionMode === 'hybrid') {
    return {
      label: 'Gemini Hybrid + Solver',
      tone: 'bg-[#E8F0FE] text-[#1557B0] border-[#D2E3FC]',
      dot: 'bg-[#1A73E8]',
    }
  }
  if (executionMode === 'fallback') {
    return {
      label: geminiReady ? 'Deterministic Solver (Fallback)' : 'Fallback (No Key)',
      tone: 'bg-[#F1F3F4] text-[#3C4043] border-[#DADCE0]',
      dot: 'bg-[#5F6368]',
    }
  }
  if (geminiReady) {
    return {
      label: `Gemini Ready (${health?.flash_model || 'gemini-2.5-flash'})`,
      tone: 'bg-[#E8F0FE] text-[#1557B0] border-[#D2E3FC]',
      dot: 'bg-[#1A73E8]',
    }
  }
  return {
    label: 'Deterministic Solver (No Key)',
    tone: 'bg-[#F1F3F4] text-[#3C4043] border-[#DADCE0]',
    dot: 'bg-[#5F6368]',
  }
}

export function TopControlBar({
  health,
  weather,
  activeDisruption,
  monitorStatus,
  sseConnected,
  loadingAction,
  executionMode,
  onTriggerDisruption,
  onReset,
  onRunSwarm,
  onToggleMonitor,
}) {
  const isBusy = Boolean(loadingAction)
  const isHealthy = health?.status === 'healthy'
  const weatherHigh = (weather?.severity_score || 0) >= 7
  const monitorOn = monitorStatus?.enabled ?? health?.monitor_enabled ?? true
  const lastCheckLabel = formatShortTime(monitorStatus?.last_check_at)
  const lastTriggerReason = monitorStatus?.last_trigger_reason || 'No autonomous trigger yet'
  const weatherSource = (weather?.source || health?.weather_source || 'SIMULATED').toUpperCase()
  const engineInfo = getEnginePresentation(executionMode, health)

  return (
    <header
      className="bg-white border-b border-[#DADCE0] px-4 lg:px-6 py-2.5 sticky top-0 z-30 shadow-[0_1px_2px_rgba(60,64,67,0.04)]"
      aria-label="AegisSwarm Command Header and Disruption Controls"
    >
      <div className="max-w-[1680px] mx-auto flex flex-col xl:flex-row xl:items-center xl:justify-between gap-2.5">
        {/* Brand & Core System Health */}
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-lg bg-[#1A73E8] text-white flex items-center justify-center shadow-xs">
              <ShieldCheck className="w-5 h-5" aria-hidden="true" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-base sm:text-lg font-semibold tracking-tight text-[#202124]">
                  AegisSwarm
                </h1>
                <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-[#E8F0FE] text-[#1557B0] border border-[#D2E3FC]">
                  Hyderabad &amp; Telangana Grid
                </span>
              </div>
              <p className="text-xs text-[#5F6368]">
                Autonomous Emergency Response &amp; Supply Chain Logistics Swarm
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 ml-0 sm:ml-2">
            <span
              className={`inline-flex items-center gap-1.5 text-xs font-medium px-2.5 py-1 rounded-full border ${
                isHealthy
                  ? 'bg-[#E6F4EA] text-[#137333] border-[#CEEAD6]'
                  : 'bg-[#FCE8E6] text-[#C5221F] border-[#FAD2CF]'
              }`}
              role="status"
              aria-label={`System health status: ${isHealthy ? 'Operational' : 'Connecting'}`}
            >
              <span
                className={`w-2 h-2 rounded-full ${isHealthy ? 'bg-[#137333]' : 'bg-[#C5221F]'}`}
                aria-hidden="true"
              />
              {isHealthy ? 'System Operational' : 'Backend Offline'}
            </span>

            {weather && (
              <span
                className={`inline-flex items-center gap-1.5 text-xs font-medium px-2.5 py-1 rounded-full border ${
                  weatherHigh
                    ? 'bg-[#FCE8E6] text-[#C5221F] border-[#FAD2CF]'
                    : 'bg-[#FEF7E0] text-[#8C4B00] border-[#FEEFC3]'
                }`}
                aria-label={`Weather severity ${weather.severity_score} out of 10 (${weatherSource})`}
              >
                <AlertTriangle className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Weather {weather.severity_score}/10</span>
              </span>
            )}

            {onToggleMonitor && (
              <button
                type="button"
                onClick={onToggleMonitor}
                disabled={isBusy}
                title={`Last check: ${lastCheckLabel} | Last trigger: ${lastTriggerReason}`}
                aria-label={`Toggle Auto-Monitor loop (currently ${monitorOn ? 'ON' : 'OFF'})`}
                aria-pressed={monitorOn}
                className={`inline-flex items-center gap-1.5 text-xs font-medium px-2.5 py-1 rounded-full border transition-colors cursor-pointer disabled:opacity-60 ${
                  monitorOn
                    ? 'bg-[#E6F4EA] text-[#137333] border-[#CEEAD6] hover:bg-[#CEEAD6]'
                    : 'bg-[#F1F3F4] text-[#3C4043] border-[#DADCE0] hover:bg-[#E8EAED]'
                }`}
              >
                <Radio className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Auto-Monitor: {monitorOn ? 'ON' : 'OFF'}</span>
              </button>
            )}
          </div>
        </div>

        {/* One-Click Scenarios & Swarm Actions */}
        <div
          className="flex flex-wrap items-center gap-2"
          role="toolbar"
          aria-label="Simulation scenario controls"
        >
          <button
            type="button"
            disabled={isBusy}
            onClick={() => onTriggerDisruption('FLASH_FLOOD')}
            aria-label="Trigger Flash Flood"
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer disabled:opacity-60 ${
              activeDisruption === 'FLASH_FLOOD'
                ? 'bg-[#D93025] text-white border-[#D93025]'
                : 'bg-white text-[#C5221F] border-[#FAD2CF] hover:bg-[#FCE8E6]'
            }`}
          >
            <CloudRain className="w-3.5 h-3.5" aria-hidden="true" />
            {loadingAction === 'FLASH_FLOOD' ? 'Simulating...' : 'Trigger Flash Flood'}
          </button>

          <button
            type="button"
            disabled={isBusy}
            onClick={() => onTriggerDisruption('BRIDGE_COLLAPSE')}
            aria-label="Simulate Bridge Blockade"
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer disabled:opacity-60 ${
              activeDisruption === 'BRIDGE_COLLAPSE'
                ? 'bg-[#9A3412] text-white border-[#9A3412]'
                : 'bg-white text-[#8C4B00] border-[#FEEFC3] hover:bg-[#FEF7E0]'
            }`}
          >
            <Construction className="w-3.5 h-3.5" aria-hidden="true" />
            {loadingAction === 'BRIDGE_COLLAPSE' ? 'Diverting...' : 'Simulate Bridge Blockade'}
          </button>

          <button
            type="button"
            disabled={isBusy}
            onClick={() => onTriggerDisruption('CAMP_SURGE_AND_STOCKOUT')}
            aria-label="Trigger Demand Surge"
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer disabled:opacity-60 ${
              activeDisruption === 'CAMP_SURGE_AND_STOCKOUT'
                ? 'bg-[#A50E0E] text-white border-[#A50E0E]'
                : 'bg-white text-[#3C4043] border-[#DADCE0] hover:bg-[#F1F3F4]'
            }`}
          >
            <TrendingUp className="w-3.5 h-3.5 text-[#D93025]" aria-hidden="true" />
            {loadingAction === 'CAMP_SURGE_AND_STOCKOUT'
              ? 'Rebalancing...'
              : 'Trigger Demand Surge'}
          </button>

          <div className="h-5 w-px bg-[#DADCE0] hidden sm:block mx-0.5" aria-hidden="true" />

          <button
            type="button"
            disabled={isBusy}
            onClick={onReset}
            aria-label="Reset Simulation"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-white text-[#3C4043] border border-[#DADCE0] hover:bg-[#F1F3F4] transition-colors cursor-pointer disabled:opacity-60"
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            Reset Simulation
          </button>

          <button
            type="button"
            disabled={isBusy}
            onClick={onRunSwarm}
            aria-label="Run Swarm Cycle"
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-medium bg-[#1A73E8] text-white border border-[#1A73E8] hover:bg-[#1557B0] transition-colors cursor-pointer shadow-xs disabled:opacity-60"
          >
            <Play className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
            {loadingAction === 'SWARM' ? 'Running Swarm...' : 'Run Swarm Cycle'}
          </button>
        </div>
      </div>

      {/* Unified Telemetry Provenance Strip */}
      <div
        className="max-w-[1680px] mx-auto mt-2 pt-2 border-t border-[#ECEFF1] flex flex-wrap items-center justify-between gap-2 text-[11px]"
        role="region"
        aria-label="Operational Transparency Status Strip"
      >
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold text-[#5F6368] uppercase tracking-wider text-[10px]">
            Provenance
          </span>
          <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-[#F8F9FA] text-[#3C4043] border border-[#DADCE0]">
            <span className="text-[#5F6368]">Grid &amp; Fleet:</span>
            <strong className="font-mono text-[#202124]">SIMULATED</strong>
          </span>
          <span
            className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border ${
              weatherSource === 'LIVE'
                ? 'bg-[#E6F4EA] text-[#137333] border-[#CEEAD6]'
                : 'bg-[#FEF7E0] text-[#8C4B00] border-[#FEEFC3]'
            }`}
          >
            <span>Weather Feed:</span>
            <strong className="font-mono">{weatherSource}</strong>
          </span>
          <span
            className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border ${engineInfo.tone}`}
            aria-label={`Swarm execution engine: ${engineInfo.label}`}
          >
            <Activity className="w-3 h-3 shrink-0" aria-hidden="true" />
            <span>Swarm Engine:</span>
            <strong>{engineInfo.label}</strong>
          </span>
          <span
            className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border ${
              monitorOn
                ? 'bg-[#E6F4EA] text-[#137333] border-[#CEEAD6]'
                : 'bg-[#F1F3F4] text-[#3C4043] border-[#DADCE0]'
            }`}
          >
            <span>Auto-Monitor Loop:</span>
            <strong className="font-mono">{monitorOn ? 'LIVE' : 'PAUSED'}</strong>
          </span>
        </div>

        <span className="text-[11px] font-mono text-[#5F6368] hidden md:inline">
          Stream: {sseConnected ? 'SSE Connected' : 'HTTP Polling'} &bull; Checked {lastCheckLabel}
        </span>
      </div>
    </header>
  )
}
