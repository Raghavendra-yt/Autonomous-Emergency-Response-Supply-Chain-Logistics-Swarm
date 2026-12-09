import React from 'react'
import { CloudRain, Construction, Play, RotateCcw, TrendingUp } from 'lucide-react'

const SCENARIO_BUTTONS = [
  {
    type: 'FLASH_FLOOD',
    label: 'Trigger Flash Flood',
    busyLabel: 'Simulating...',
    icon: CloudRain,
    activeClass: 'bg-[#D93025] text-white border-[#D93025]',
    idleClass: 'bg-white text-[#C5221F] border-[#FAD2CF] hover:bg-[#FCE8E6]',
  },
  {
    type: 'BRIDGE_COLLAPSE',
    label: 'Simulate Bridge Blockade',
    busyLabel: 'Diverting...',
    icon: Construction,
    activeClass: 'bg-[#9A3412] text-white border-[#9A3412]',
    idleClass: 'bg-white text-[#8C4B00] border-[#FEEFC3] hover:bg-[#FEF7E0]',
  },
  {
    type: 'CAMP_SURGE_AND_STOCKOUT',
    label: 'Trigger Demand Surge',
    busyLabel: 'Rebalancing...',
    icon: TrendingUp,
    activeClass: 'bg-[#A50E0E] text-white border-[#A50E0E]',
    idleClass: 'bg-white text-[#3C4043] border-[#DADCE0] hover:bg-[#F1F3F4]',
    iconClass: 'text-[#D93025]',
  },
]

/**
 * Scenario simulation and manual swarm cycle action toolbar.
 *
 * @param {object} props
 * @param {string|null} props.activeDisruption Currently active simulated scenario ID.
 * @param {string|null} props.loadingAction Currently executing action token.
 * @param {boolean} props.isBusy True when an API request is in flight.
 * @param {(disruptionType: string) => void} props.onTriggerDisruption Scenario click callback.
 * @param {() => void} props.onReset Simulation reset callback.
 * @param {() => void} props.onRunSwarm Manual swarm execution callback.
 */
export function ScenarioToolbar({
  activeDisruption,
  loadingAction,
  isBusy,
  onTriggerDisruption,
  onReset,
  onRunSwarm,
}) {
  return (
    <div
      className="flex flex-wrap items-center gap-2"
      role="toolbar"
      aria-label="Simulation scenario controls"
    >
      {SCENARIO_BUTTONS.map((scenario) => {
        const Icon = scenario.icon
        const isActive = activeDisruption === scenario.type
        const isLoading = loadingAction === scenario.type
        return (
          <button
            key={scenario.type}
            type="button"
            disabled={isBusy}
            aria-pressed={isActive}
            onClick={() => onTriggerDisruption(scenario.type)}
            aria-label={scenario.label}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer disabled:opacity-60 ${
              isActive ? scenario.activeClass : scenario.idleClass
            }`}
          >
            <Icon
              className={`w-3.5 h-3.5 ${!isActive && scenario.iconClass ? scenario.iconClass : ''}`}
              aria-hidden="true"
            />
            {isLoading ? scenario.busyLabel : scenario.label}
          </button>
        )
      })}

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
  )
}
