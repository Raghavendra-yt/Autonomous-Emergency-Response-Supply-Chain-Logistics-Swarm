import React, { useMemo, useState } from 'react'
import { AlertTriangle, Bot } from 'lucide-react'

import { DepotsAndLogsView } from './swarm/DepotsAndLogsView'
import { DispatchesAndProcurementView } from './swarm/DispatchesAndProcurementView'
import { HitlApprovalBanner } from './swarm/HitlApprovalBanner'
import { SwarmTraceView } from './swarm/SwarmTraceView'

/**
 * Right-hand 5-agent reasoning trace, HITL dispatch approval/override/reject, and depot log panel.
 *
 * @param {object} props
 * @param {object|null} props.snapshot Latest world snapshot.
 * @param {object|null} props.lastSwarm Latest 5-agent swarm cycle result.
 * @param {object|null} props.monitorStatus AutonomousMonitor status payload.
 * @param {string|null} props.loadingAction Active action identifier.
 * @param {(id: string) => void} props.onApproveDispatch Approve handler.
 * @param {(id: string) => void} props.onOverrideRoute Override route handler.
 * @param {(id: string) => void} props.onRejectDispatch Reject handler.
 * @param {() => void} props.onRunSwarm Trigger manual swarm cycle.
 */
export function SwarmPanel({
  snapshot,
  lastSwarm,
  monitorStatus,
  loadingAction,
  onApproveDispatch,
  onOverrideRoute,
  onRejectDispatch,
  onRunSwarm,
}) {
  const [activeTab, setActiveTab] = useState('reasoning')
  const [expandedStep, setExpandedStep] = useState(5)

  const dispatches = useMemo(
    () => snapshot?.dispatches ?? lastSwarm?.dispatches ?? [],
    [snapshot?.dispatches, lastSwarm?.dispatches]
  )
  const procurementOrders = snapshot?.procurement_orders || []
  const pendingApproval = useMemo(
    () => dispatches.filter((d) => d.approval_status === 'REQUIRES_HUMAN_APPROVAL'),
    [dispatches]
  )
  const activeDispatches = useMemo(
    () =>
      dispatches.filter(
        (d) => d.approval_status !== 'EXECUTED' && d.approval_status !== 'REJECTED'
      ),
    [dispatches]
  )

  const tabs = [
    { id: 'reasoning', label: 'Swarm Trace', ariaLabel: 'Swarm Reasoning Trace Tab' },
    {
      id: 'dispatches',
      label: `Dispatches (${activeDispatches.length})`,
      ariaLabel: 'Dispatch Governance Tab',
    },
    { id: 'inventory', label: 'Depots & Logs', ariaLabel: 'Depot Stock and Logs Tab' },
  ]

  return (
    <aside
      className="bg-white border border-[#DADCE0] rounded-xl flex flex-col overflow-hidden shadow-[0_1px_2px_rgba(60,64,67,0.08)] lg:h-[736px]"
      aria-label="Live Swarm Reasoning and Human-in-the-Loop Panel"
    >
      {/* Panel Header + Tabs */}
      <div className="px-4 py-2.5 border-b border-[#DADCE0] bg-white flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Bot className="w-4 h-4 text-[#1A73E8]" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-[#202124]">
            Swarm Reasoning &amp; HITL Control
          </h2>
          {pendingApproval.length > 0 && (
            <span
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#FEF7E0] text-[#8C4B00] border border-[#FEEFC3]"
              role="status"
              aria-live="polite"
            >
              <AlertTriangle className="w-3 h-3" aria-hidden="true" />
              {pendingApproval.length} Need Approval
            </span>
          )}
        </div>

        <div
          className="flex items-center gap-1 bg-[#F1F3F4] p-0.5 rounded-lg"
          role="tablist"
          aria-label="Swarm panel views"
        >
          {tabs.map((tab) => (
            <button
              key={tab.id}
              id={`tab-${tab.id}`}
              type="button"
              role="tab"
              aria-controls={`tabpanel-${tab.id}`}
              aria-selected={activeTab === tab.id}
              aria-label={tab.ariaLabel}
              onClick={() => setActiveTab(tab.id)}
              className={`px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer transition-colors ${
                activeTab === tab.id
                  ? 'bg-white text-[#1A73E8] shadow-xs'
                  : 'text-[#5F6368] hover:text-[#202124]'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {/* Scrollable Body */}
      <div className="flex-1 overflow-y-auto aegis-scroll p-4 space-y-3 bg-[#F8F9FA]">
        {!snapshot ? (
          <div className="space-y-2.5" aria-busy="true" aria-label="Loading Swarm Reasoning panel">
            {[1, 2, 3, 4].map((idx) => (
              <div
                key={idx}
                className="bg-white border border-[#DADCE0] rounded-xl p-3 space-y-2 animate-pulse"
              >
                <div className="h-3.5 bg-[#E8EAED] rounded w-2/3" />
                <div className="h-3 bg-[#F1F3F4] rounded w-1/2" />
              </div>
            ))}
          </div>
        ) : (
          <>
            <HitlApprovalBanner
              pendingApproval={pendingApproval}
              loadingAction={loadingAction}
              onApproveDispatch={onApproveDispatch}
              onOverrideRoute={onOverrideRoute}
              onRejectDispatch={onRejectDispatch}
            />

            <div
              id={`tabpanel-${activeTab}`}
              role="tabpanel"
              aria-labelledby={`tab-${activeTab}`}
              tabIndex={0}
            >
              {activeTab === 'reasoning' && (
                <SwarmTraceView
                  lastSwarm={lastSwarm}
                  traces={lastSwarm?.agent_traces || []}
                  expandedStep={expandedStep}
                  setExpandedStep={setExpandedStep}
                  loadingAction={loadingAction}
                  onRunSwarm={onRunSwarm}
                />
              )}

              {activeTab === 'dispatches' && (
                <DispatchesAndProcurementView
                  activeDispatches={activeDispatches}
                  procurementOrders={procurementOrders}
                  onApproveDispatch={onApproveDispatch}
                  onOverrideRoute={onOverrideRoute}
                  onRejectDispatch={onRejectDispatch}
                />
              )}

              {activeTab === 'inventory' && (
                <DepotsAndLogsView
                  depots={snapshot?.depots || []}
                  monitorStatus={monitorStatus}
                  eventLog={snapshot?.event_log || []}
                />
              )}
            </div>
          </>
        )}
      </div>
    </aside>
  )
}
