import React from 'react'
import { CheckCircle2, GitBranch, ShieldAlert, XCircle } from 'lucide-react'

export function HitlApprovalBanner({
  pendingApproval,
  loadingAction,
  onApproveDispatch,
  onOverrideRoute,
  onRejectDispatch,
}) {
  if (!pendingApproval.length) return null

  return (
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
  )
}
