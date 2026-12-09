import React from 'react'
import { ChevronDown, ChevronRight, Database, Play, Sparkles, Wrench } from 'lucide-react'

const AGENT_LABELS = [
  { role: 'Sentinel', title: '1. Weather & Hazard Sentinel', model: 'gemini-2.5-flash' },
  { role: 'Inventory', title: '2. Inventory & Supplier Matcher', model: 'gemini-2.5-flash' },
  { role: 'Fleet', title: '3. Fleet & Telemetry Tracker', model: 'gemini-2.5-flash' },
  { role: 'Router', title: '4. Safe Route & Risk Optimizer', model: 'gemini-2.5-flash' },
  { role: 'Coordinator', title: '5. Swarm Coordinator & Dispatcher', model: 'gemini-2.5-pro' },
]

/**
 * Ordered 5-agent reasoning accordion, negotiation timeline, and tool audit view.
 *
 * @param {object} props
 * @param {object|null} props.lastSwarm Latest swarm execution response.
 * @param {Array<object>} props.traces Ordered 5-agent trace list.
 * @param {number|null} props.expandedStep Currently expanded step index.
 * @param {(step: number|null) => void} props.setExpandedStep Accordion setter.
 * @param {string|null} props.loadingAction Active action identifier.
 * @param {() => void} props.onRunSwarm Callback to invoke a manual swarm cycle.
 */
export function SwarmTraceView({
  lastSwarm,
  traces,
  expandedStep,
  setExpandedStep,
  loadingAction,
  onRunSwarm,
}) {
  if (traces.length === 0) {
    return (
      <div className="bg-white border border-[#DADCE0] rounded-xl p-4 space-y-3">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-xs font-semibold text-[#202124]">
              5-Agent Structured Collaboration Ready
            </h3>
            <p className="text-xs text-[#5F6368] mt-1">
              Trigger a disaster scenario above or run a manual swarm cycle to inspect live Function
              Calling tool audits and Pydantic-validated reasoning across all 5 agents.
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
    )
  }

  return (
    <div className="space-y-3">
      {/* Coordinator Executive Summary */}
      <div
        className="bg-white border border-[#D2E3FC] rounded-xl p-3.5 space-y-2 shadow-[0_1px_2px_rgba(60,64,67,0.05)]"
        aria-live="polite"
        role="region"
        aria-label="Swarm coordinator execution summary"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-[#1557B0]">
            <Sparkles className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Coordinator Decision Rationale</span>
          </div>
          <span className="font-mono text-[11px] px-2 py-0.5 rounded-full bg-[#F8F9FA] border border-[#DADCE0] text-[#3C4043]">
            {lastSwarm.total_latency_ms} ms &bull;{' '}
            {lastSwarm.execution_mode === 'fallback'
              ? 'Deterministic Solver'
              : lastSwarm.execution_mode === 'gemini'
                ? 'Gemini AI'
                : 'Gemini Hybrid'}
          </span>
        </div>
        <p className="text-xs text-[#3C4043] leading-relaxed">{lastSwarm.coordinator_rationale}</p>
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
      <div className="space-y-2" role="region" aria-label="Ordered 5-agent execution traces">
        <h3 className="sr-only">Ordered 5-Agent Execution Trace</h3>
        {traces.map((step) => {
          const isOpen = expandedStep === step.step_index
          const contentId = `trace-step-panel-${step.step_index}`
          return (
            <div
              key={step.step_index}
              className="bg-white border border-[#DADCE0] rounded-xl overflow-hidden"
            >
              <button
                type="button"
                onClick={() => setExpandedStep(isOpen ? null : step.step_index)}
                aria-expanded={isOpen}
                aria-controls={contentId}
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
                  <span className="font-mono text-[11px] text-[#5F6368]">{step.latency_ms} ms</span>
                  {isOpen ? (
                    <ChevronDown className="w-4 h-4 text-[#5F6368]" aria-hidden="true" />
                  ) : (
                    <ChevronRight className="w-4 h-4 text-[#5F6368]" aria-hidden="true" />
                  )}
                </div>
              </button>

              {isOpen && (
                <div
                  id={contentId}
                  className="px-3 pb-3 pt-1 border-t border-[#ECEFF1] space-y-2 text-xs"
                >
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
    </div>
  )
}
