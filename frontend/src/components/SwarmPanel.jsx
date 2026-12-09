import React, { useState } from 'react'
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Database,
  GitBranch,
  Play,
  Route,
  ShieldAlert,
  Sparkles,
  Wrench,
  XCircle,
} from 'lucide-react'

const AGENT_LABELS = [
  { role: 'Sentinel', title: '1. Weather & Hazard Sentinel', model: 'gemini-2.5-flash' },
  { role: 'Inventory', title: '2. Inventory & Supplier Matcher', model: 'gemini-2.5-flash' },
  { role: 'Fleet', title: '3. Fleet & Telemetry Tracker', model: 'gemini-2.5-flash' },
  { role: 'Router', title: '4. Safe Route & Risk Optimizer', model: 'gemini-2.5-flash' },
  { role: 'Coordinator', title: '5. Swarm Coordinator & Dispatcher', model: 'gemini-2.5-pro' },
]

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

  const dispatches = snapshot?.dispatches || []
  const procurementOrders = snapshot?.procurement_orders || []
  const pendingApproval = dispatches.filter((d) => d.approval_status === 'REQUIRES_HUMAN_APPROVAL')
  const activeDispatches = dispatches.filter(
    (d) => d.approval_status !== 'EXECUTED' && d.approval_status !== 'REJECTED'
  )
  const traces = lastSwarm?.agent_traces || []
  const depots = snapshot?.depots || []
  const eventLog = snapshot?.event_log || []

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
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'reasoning'}
            aria-label="Swarm Reasoning Trace Tab"
            onClick={() => setActiveTab('reasoning')}
            className={`px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer transition-colors ${
              activeTab === 'reasoning'
                ? 'bg-white text-[#1A73E8] shadow-xs'
                : 'text-[#5F6368] hover:text-[#202124]'
            }`}
          >
            Swarm Trace
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'dispatches'}
            aria-label="Dispatch Governance Tab"
            onClick={() => setActiveTab('dispatches')}
            className={`px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer transition-colors ${
              activeTab === 'dispatches'
                ? 'bg-white text-[#1A73E8] shadow-xs'
                : 'text-[#5F6368] hover:text-[#202124]'
            }`}
          >
            Dispatches ({activeDispatches.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'inventory'}
            aria-label="Depot Stock and Logs Tab"
            onClick={() => setActiveTab('inventory')}
            className={`px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer transition-colors ${
              activeTab === 'inventory'
                ? 'bg-white text-[#1A73E8] shadow-xs'
                : 'text-[#5F6368] hover:text-[#202124]'
            }`}
          >
            Depots &amp; Logs
          </button>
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
            {/* Always surface urgent Human-in-the-Loop approvals prominently at the top */}
            {pendingApproval.length > 0 && (
              <div
                className="bg-[#FEF7E0] border border-[#F9AB00] rounded-xl p-3 space-y-2.5"
                role="region"
                aria-live="polite"
                aria-label="High-risk dispatches requiring human approval"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-[#8C4B00]">
                    <ShieldAlert className="w-4 h-4 shrink-0" aria-hidden="true" />
                    <span>High-Risk Dispatch Governance (Risk &gt; 7.0)</span>
                  </div>
                  <span className="text-[10px] font-mono font-semibold px-2 py-0.5 rounded-full bg-white text-[#8C4B00] border border-[#FEEFC3]">
                    REQUIRES_HUMAN_APPROVAL
                  </span>
                </div>

                {pendingApproval.map((order) => (
                  <div
                    key={order.dispatch_id}
                    className="bg-white border border-[#FEEFC3] rounded-lg p-2.5 space-y-2"
                  >
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <div className="font-semibold text-[#202124]">
                        {order.vehicle_id}: {order.depot_name} &rarr; {order.camp_name}
                      </div>
                      <span className="font-mono text-[11px] font-semibold text-[#C5221F] bg-[#FCE8E6] px-2 py-0.5 rounded-full">
                        Risk {order.route_risk_score}/10
                      </span>
                    </div>
                    <p className="text-[11px] text-[#5F6368] leading-relaxed">{order.rationale}</p>
                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <button
                        type="button"
                        disabled={Boolean(loadingAction)}
                        onClick={() => onApproveDispatch(order.dispatch_id)}
                        aria-label={`Approve Dispatch for ${order.vehicle_id}`}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium bg-[#137333] text-white hover:bg-[#0D652D] transition-colors cursor-pointer disabled:opacity-60"
                      >
                        <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                        Approve Dispatch
                      </button>
                      <button
                        type="button"
                        disabled={Boolean(loadingAction)}
                        onClick={() => onOverrideRoute(order.dispatch_id)}
                        aria-label={`Override Route for ${order.vehicle_id}`}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium bg-white text-[#1A73E8] border border-[#1A73E8] hover:bg-[#E8F0FE] transition-colors cursor-pointer disabled:opacity-60"
                      >
                        <GitBranch className="w-3.5 h-3.5" aria-hidden="true" />
                        Override Route
                      </button>
                      {onRejectDispatch && (
                        <button
                          type="button"
                          disabled={Boolean(loadingAction)}
                          onClick={() => onRejectDispatch(order.dispatch_id)}
                          aria-label={`Reject Dispatch for ${order.vehicle_id}`}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium bg-white text-[#C5221F] border border-[#FAD2CF] hover:bg-[#FCE8E6] transition-colors cursor-pointer disabled:opacity-60"
                        >
                          <XCircle className="w-3.5 h-3.5" aria-hidden="true" />
                          Reject Dispatch
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* TAB 1: 5-AGENT SWARM REASONING TRACE */}
            {activeTab === 'reasoning' && (
              <div className="space-y-3">
                {traces.length === 0 ? (
                  <div className="bg-white border border-[#DADCE0] rounded-xl p-4 space-y-3">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <h3 className="text-xs font-semibold text-[#202124]">
                          5-Agent Structured Collaboration Ready
                        </h3>
                        <p className="text-xs text-[#5F6368] mt-1">
                          Trigger a disaster scenario above or run a manual swarm cycle to inspect
                          live Function Calling tool audits and Pydantic-validated reasoning across
                          all 5 agents.
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={onRunSwarm}
                        disabled={Boolean(loadingAction)}
                        aria-label="Run Swarm Cycle from Reasoning Panel"
                        className="shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-[#1A73E8] text-white hover:bg-[#1557B0] cursor-pointer"
                      >
                        <Play className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
                        Run Now
                      </button>
                    </div>
                    <div className="space-y-1.5 pt-1">
                      {AGENT_LABELS.map((item) => (
                        <div
                          key={item.role}
                          className="flex items-center justify-between text-xs bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-3 py-2"
                        >
                          <span className="font-medium text-[#3C4043]">{item.title}</span>
                          <span className="font-mono text-[10px] px-2 py-0.5 rounded-full bg-white border border-[#DADCE0] text-[#5F6368]">
                            {item.model}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : (
                  <>
                    {/* Coordinator Executive Summary */}
                    <div
                      className="bg-white border border-[#D2E3FC] rounded-xl p-3 space-y-1.5"
                      aria-live="polite"
                      role="region"
                      aria-label="Swarm coordinator execution summary"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 text-xs font-semibold text-[#1557B0]">
                          <Sparkles className="w-3.5 h-3.5" aria-hidden="true" />
                          <span>Coordinator Decision Rationale</span>
                        </div>
                        <span className="font-mono text-[11px] text-[#5F6368]">
                          {lastSwarm.total_latency_ms} ms &bull;{' '}
                          {lastSwarm.execution_mode.toUpperCase()}
                        </span>
                      </div>
                      <p className="text-xs text-[#3C4043] leading-relaxed">
                        {lastSwarm.coordinator_rationale}
                      </p>
                    </div>

                    {/* Multi-Agent Negotiation Timeline */}
                    {lastSwarm.negotiation_log?.length > 0 && (
                      <div
                        className="bg-white border border-[#CEEAD6] rounded-xl p-3 space-y-2"
                        aria-label="Multi-Agent Negotiation Timeline"
                      >
                        <div className="flex items-center justify-between text-xs font-semibold text-[#137333]">
                          <span>Negotiation &amp; Revision Rounds</span>
                          <span className="font-mono text-[10px] px-2 py-0.5 rounded-full bg-[#E6F4EA] border border-[#CEEAD6]">
                            {lastSwarm.negotiation_log.length} Revision(s)
                          </span>
                        </div>
                        <ol className="space-y-1.5 text-[11px]">
                          {lastSwarm.negotiation_log.map((neg, idx) => (
                            <li
                              key={`${neg.round_number}-${neg.to_agent}-${idx}`}
                              className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2.5 py-2 space-y-0.5"
                            >
                              <div className="flex items-center justify-between font-mono text-[10px] text-[#1967D2]">
                                <span>
                                  Round {neg.round_number}: {neg.from_agent} &rarr; {neg.to_agent}
                                </span>
                              </div>
                              <div className="text-[#C5221F] font-medium">{neg.issue_summary}</div>
                              <div className="text-[#137333]">{neg.resolution_summary}</div>
                            </li>
                          ))}
                        </ol>
                      </div>
                    )}

                    {/* Step-by-step trace cards */}
                    <div className="space-y-2">
                      {traces.map((step) => {
                        const isOpen = expandedStep === step.step_index
                        return (
                          <div
                            key={step.step_index}
                            className="bg-white border border-[#DADCE0] rounded-xl overflow-hidden"
                          >
                            <button
                              type="button"
                              onClick={() => setExpandedStep(isOpen ? null : step.step_index)}
                              aria-expanded={isOpen}
                              aria-label={`Toggle details for ${step.agent_name}`}
                              className="w-full px-3 py-2.5 flex items-center justify-between gap-2 text-left hover:bg-[#F8F9FA] cursor-pointer transition-colors"
                            >
                              <div className="min-w-0">
                                <div className="flex items-center gap-2">
                                  <span className="w-5 h-5 rounded-full bg-[#E8F0FE] text-[#1967D2] font-mono text-[11px] font-semibold flex items-center justify-center shrink-0">
                                    {step.step_index}
                                  </span>
                                  <span className="text-xs font-semibold text-[#202124] truncate">
                                    {step.agent_name}
                                  </span>
                                  <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-[#F1F3F4] text-[#5F6368]">
                                    {step.model_used}
                                  </span>
                                </div>
                                <div className="flex flex-wrap gap-1.5 mt-1.5 ml-7">
                                  {step.decision_badges.map((badge) => (
                                    <span
                                      key={badge}
                                      className="text-[10px] font-medium px-2 py-0.5 rounded-full bg-[#F8F9FA] text-[#3C4043] border border-[#E8EAED]"
                                    >
                                      {badge}
                                    </span>
                                  ))}
                                </div>
                              </div>
                              <div className="flex items-center gap-2 shrink-0">
                                <span className="font-mono text-[11px] text-[#5F6368]">
                                  {step.latency_ms} ms
                                </span>
                                {isOpen ? (
                                  <ChevronDown className="w-4 h-4 text-[#5F6368]" />
                                ) : (
                                  <ChevronRight className="w-4 h-4 text-[#5F6368]" />
                                )}
                              </div>
                            </button>

                            {isOpen && (
                              <div className="px-3 pb-3 pt-1 border-t border-[#ECEFF1] space-y-2 text-xs">
                                <div className="flex flex-wrap items-center gap-1.5 pt-1">
                                  <span
                                    className={`text-[10px] font-semibold px-2 py-0.5 rounded-full border ${
                                      step.inspection_mode === 'llm_function_calling'
                                        ? 'bg-[#E6F4EA] text-[#137333] border-[#CEEAD6]'
                                        : 'bg-[#F1F3F4] text-[#3C4043] border-[#DADCE0]'
                                    }`}
                                  >
                                    {step.inspection_mode === 'llm_function_calling'
                                      ? 'LLM Function Calling'
                                      : 'Deterministic Engine Read'}
                                  </span>
                                  {step.fallback_reason && (
                                    <span className="text-[10px] text-[#8C4B00] bg-[#FEF7E0] border border-[#FEEFC3] px-2 py-0.5 rounded-full">
                                      Fallback: {step.fallback_reason}
                                    </span>
                                  )}
                                </div>
                                <p className="text-[#3C4043] leading-relaxed">{step.rationale}</p>
                                {step.tools_called?.length > 0 && (
                                  <div className="flex flex-wrap items-center gap-1.5">
                                    <span className="inline-flex items-center gap-1 text-[10px] font-medium text-[#137333]">
                                      <Wrench className="w-3 h-3" aria-hidden="true" />
                                      LLM Tools Called:
                                    </span>
                                    {step.tools_called.map((tool) => (
                                      <code
                                        key={tool}
                                        className="text-[10px] bg-[#E6F4EA] text-[#137333] px-1.5 py-0.5 rounded border border-[#CEEAD6]"
                                      >
                                        {tool}
                                      </code>
                                    ))}
                                  </div>
                                )}
                                {step.engine_reads?.length > 0 && (
                                  <div className="flex flex-wrap items-center gap-1.5">
                                    <span className="inline-flex items-center gap-1 text-[10px] font-medium text-[#5F6368]">
                                      <Database className="w-3 h-3" aria-hidden="true" />
                                      Engine Reads:
                                    </span>
                                    {step.engine_reads.map((readItem) => (
                                      <code
                                        key={readItem}
                                        className="text-[10px] bg-[#F1F3F4] text-[#3C4043] px-1.5 py-0.5 rounded border border-[#E8EAED]"
                                      >
                                        {readItem}
                                      </code>
                                    ))}
                                  </div>
                                )}
                                {step.role === 'Coordinator' &&
                                  step.structured_output?.conflicts_resolved?.length > 0 && (
                                    <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg p-2 space-y-1">
                                      <div className="text-[10px] font-semibold text-[#5F6368] uppercase tracking-wider">
                                        Conflicts Resolved
                                      </div>
                                      {step.structured_output.conflicts_resolved.map((c) => (
                                        <div key={c} className="text-[11px] text-[#3C4043]">
                                          &bull; {c}
                                        </div>
                                      ))}
                                    </div>
                                  )}
                              </div>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </>
                )}
              </div>
            )}

            {/* TAB 2: ACTIVE DISPATCHES & OVERRIDES */}
            {activeTab === 'dispatches' && (
              <div className="space-y-2.5">
                {activeDispatches.length === 0 ? (
                  <div className="bg-white border border-[#DADCE0] rounded-xl p-4 text-xs text-[#5F6368]">
                    No active dispatch orders. Click <strong>Run Swarm Cycle</strong> to generate
                    coordinated relief dispatches.
                  </div>
                ) : (
                  activeDispatches.map((order) => (
                    <div
                      key={order.dispatch_id}
                      className="bg-white border border-[#DADCE0] rounded-xl p-3 space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="font-mono text-xs font-semibold text-[#1A73E8]">
                            {order.vehicle_id}
                          </span>
                          <span className="text-xs font-medium text-[#202124] truncate">
                            {order.depot_id} &rarr; {order.camp_name}
                          </span>
                        </div>
                        <span
                          className={`text-[10px] font-semibold px-2 py-0.5 rounded-full border ${
                            order.approval_status === 'REQUIRES_HUMAN_APPROVAL'
                              ? 'bg-[#FEF7E0] text-[#8C4B00] border-[#FEEFC3]'
                              : order.approval_status === 'OVERRIDDEN'
                                ? 'bg-[#E8F0FE] text-[#1557B0] border-[#D2E3FC]'
                                : 'bg-[#E6F4EA] text-[#137333] border-[#CEEAD6]'
                          }`}
                        >
                          {order.approval_status}
                        </span>
                      </div>

                      <div className="flex flex-wrap gap-2 text-[11px] font-mono text-[#5F6368]">
                        <span>ETA: {order.primary_route?.eta_minutes}m</span>
                        <span>&bull;</span>
                        <span>Dist: {order.primary_route?.distance_km} km</span>
                        <span>&bull;</span>
                        <span>Risk: {order.route_risk_score}/10</span>
                        <span>&bull;</span>
                        <span>Load: {Math.round(order.cargo_weight_kg)} kg</span>
                      </div>

                      <div className="text-[11px] text-[#3C4043] leading-relaxed">
                        {order.rationale}
                      </div>

                      {order.alternatives_rejected?.length > 0 && (
                        <div className="text-[10px] text-[#5F6368] bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2.5 py-1.5">
                          <span className="font-semibold">Rejected alternatives: </span>
                          {order.alternatives_rejected.join(' | ')}
                        </div>
                      )}

                      <div className="flex flex-wrap items-center gap-2 pt-0.5">
                        {order.approval_status === 'REQUIRES_HUMAN_APPROVAL' && (
                          <button
                            type="button"
                            onClick={() => onApproveDispatch(order.dispatch_id)}
                            aria-label={`Approve Dispatch ${order.dispatch_id}`}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium bg-[#137333] text-white hover:bg-[#0D652D] cursor-pointer"
                          >
                            <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                            Approve Dispatch
                          </button>
                        )}
                        {order.backup_route && (
                          <button
                            type="button"
                            onClick={() => onOverrideRoute(order.dispatch_id)}
                            aria-label={`Override Route ${order.dispatch_id}`}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium bg-white text-[#1A73E8] border border-[#DADCE0] hover:bg-[#E8F0FE] cursor-pointer"
                          >
                            <Route className="w-3.5 h-3.5" aria-hidden="true" />
                            Override Route
                          </button>
                        )}
                        {onRejectDispatch && (
                          <button
                            type="button"
                            onClick={() => onRejectDispatch(order.dispatch_id)}
                            aria-label={`Reject Dispatch ${order.dispatch_id}`}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium bg-white text-[#C5221F] border border-[#FAD2CF] hover:bg-[#FCE8E6] cursor-pointer"
                          >
                            <XCircle className="w-3.5 h-3.5" aria-hidden="true" />
                            Reject Dispatch
                          </button>
                        )}
                      </div>
                    </div>
                  ))
                )}

                {/* Procurement Orders Section */}
                <div
                  className="bg-white border border-[#DADCE0] rounded-xl p-3 space-y-2"
                  aria-label="Procurement Orders"
                >
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-semibold text-[#202124]">
                      Procurement Orders ({procurementOrders.length})
                    </h3>
                    <span className="text-[10px] font-mono text-[#7B1FA2]">
                      Supplier Replenishment
                    </span>
                  </div>
                  {procurementOrders.length === 0 ? (
                    <p className="text-[11px] text-[#5F6368]">
                      No supplier procurement orders active. Shortfalls during demand surges
                      automatically trigger supplier procurement.
                    </p>
                  ) : (
                    <div className="space-y-2">
                      {procurementOrders.map((po) => (
                        <div
                          key={po.order_id}
                          className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg p-2.5 space-y-1.5 text-xs"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-[#202124] truncate">
                              {po.supplier_name} &rarr; {po.destination_name}
                            </span>
                            <span
                              className={`text-[10px] font-semibold px-2 py-0.5 rounded-full border ${
                                po.status === 'RECEIVED'
                                  ? 'bg-[#E6F4EA] text-[#137333] border-[#CEEAD6]'
                                  : 'bg-[#F3E5F5] text-[#6A1B9A] border-[#E1BEE7]'
                              }`}
                            >
                              {po.status}
                            </span>
                          </div>
                          <div className="font-mono text-[10px] text-[#5F6368]">
                            {po.order_id} &bull; Qty: {po.quantity.toLocaleString()} units &bull;
                            ETA: {po.eta_minutes}m
                          </div>
                          <p className="text-[11px] text-[#3C4043]">{po.rationale}</p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* TAB 3: DEPOT STOCK & EVENT LOG */}
            {activeTab === 'inventory' && (
              <div className="space-y-3">
                <div className="bg-white border border-[#DADCE0] rounded-xl p-3 space-y-2.5">
                  <h3 className="text-xs font-semibold text-[#202124]">
                    Regional Depot Live Inventory
                  </h3>
                  <div className="space-y-2">
                    {depots.length === 0 ? (
                      <p className="text-[11px] text-[#5F6368]">No regional depots loaded.</p>
                    ) : (
                      depots.map((depot) => (
                        <div
                          key={depot.id}
                          className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg p-2.5 text-xs"
                        >
                          <div className="flex items-center justify-between font-semibold text-[#202124] mb-1">
                            <span>{depot.name}</span>
                            <span className="font-mono text-[10px] text-[#5F6368]">{depot.id}</span>
                          </div>
                          <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5 font-mono text-[11px]">
                            <div>
                              <span className="text-[#5F6368] block text-[10px]">Water</span>
                              {depot.inventory.water_liters}
                            </div>
                            <div>
                              <span className="text-[#5F6368] block text-[10px]">Trauma</span>
                              <span
                                className={
                                  depot.inventory.trauma_kits === 0
                                    ? 'text-[#C5221F] font-bold'
                                    : ''
                                }
                              >
                                {depot.inventory.trauma_kits}
                              </span>
                            </div>
                            <div>
                              <span className="text-[#5F6368] block text-[10px]">Food</span>
                              {depot.inventory.food_rations}
                            </div>
                            <div>
                              <span className="text-[#5F6368] block text-[10px]">Gen</span>
                              {depot.inventory.portable_generators}
                            </div>
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </div>

                <div
                  className="bg-white border border-[#DADCE0] rounded-xl p-3 space-y-2"
                  aria-live="polite"
                >
                  <h3 className="text-xs font-semibold text-[#202124]">
                    Autonomous Monitor Decision Feed
                  </h3>
                  {(monitorStatus?.autonomous_events || []).length === 0 ? (
                    <p className="text-[11px] text-[#5F6368]">
                      No autonomous triggers fired yet. Monitoring roads, weather, stock, and fleet
                      every {monitorStatus?.interval_seconds ?? 10}s.
                    </p>
                  ) : (
                    <ul className="space-y-1.5 text-[11px]">
                      {monitorStatus.autonomous_events.map((evt) => (
                        <li
                          key={evt.swarm_id}
                          className="bg-[#E6F4EA] border border-[#CEEAD6] rounded-lg px-2.5 py-1.5 space-y-0.5"
                        >
                          <div className="flex items-center justify-between font-mono text-[10px] text-[#137333]">
                            <span>{evt.swarm_id}</span>
                            <span>{evt.dispatches_count} dispatch(es)</span>
                          </div>
                          <div className="text-[#202124] font-medium">{evt.trigger_reason}</div>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                <div
                  className="bg-white border border-[#DADCE0] rounded-xl p-3 space-y-2"
                  aria-live="polite"
                >
                  <h3 className="text-xs font-semibold text-[#202124]">
                    Telemetry &amp; Governance Event Log
                  </h3>
                  {eventLog.length === 0 ? (
                    <p className="text-[11px] text-[#5F6368]">No telemetry events recorded yet.</p>
                  ) : (
                    <ul className="space-y-1.5 text-[11px] font-mono text-[#3C4043]">
                      {eventLog.map((entry, idx) => (
                        <li
                          key={`${idx}-${entry.slice(0, 20)}`}
                          className="bg-[#F8F9FA] border border-[#E8EAED] rounded px-2 py-1.5"
                        >
                          {entry}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </aside>
  )
}
