import React from 'react'
import { CheckCircle2, Route, XCircle } from 'lucide-react'

export function DispatchesAndProcurementView({
  activeDispatches,
  procurementOrders,
  onApproveDispatch,
  onOverrideRoute,
  onRejectDispatch,
}) {
  return (
    <div className="space-y-2.5">
      {activeDispatches.length === 0 ? (
        <div className="bg-white border border-[#DADCE0] rounded-xl p-4 text-xs text-[#5F6368]">
          No active dispatch orders. Click <strong>Run Swarm Cycle</strong> to generate coordinated
          relief dispatches.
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

            {order.primary_route?.node_ids?.length > 0 && (
              <div className="text-[10px] font-mono text-[#1557B0] bg-[#E8F0FE] border border-[#D2E3FC] rounded-md px-2 py-1 truncate">
                Route: {order.primary_route.node_ids.join(' -> ')}
              </div>
            )}

            {order.cargo && (
              <div className="flex flex-wrap gap-1.5 text-[10px] font-mono text-[#3C4043]">
                <span className="px-1.5 py-0.5 rounded bg-[#F8F9FA] border border-[#E8EAED]">
                  Water: {order.cargo.water_liters ?? 0}L
                </span>
                <span className="px-1.5 py-0.5 rounded bg-[#F8F9FA] border border-[#E8EAED]">
                  Trauma: {order.cargo.trauma_kits ?? 0}
                </span>
                <span className="px-1.5 py-0.5 rounded bg-[#F8F9FA] border border-[#E8EAED]">
                  Food: {order.cargo.food_rations ?? 0}
                </span>
                <span className="px-1.5 py-0.5 rounded bg-[#F8F9FA] border border-[#E8EAED]">
                  Gen: {order.cargo.portable_generators ?? 0}
                </span>
              </div>
            )}

            <div className="text-[11px] text-[#3C4043] leading-relaxed">{order.rationale}</div>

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
          <span className="text-[10px] font-mono text-[#7B1FA2]">Supplier Replenishment</span>
        </div>
        {procurementOrders.length === 0 ? (
          <p className="text-[11px] text-[#5F6368]">
            No supplier procurement orders active. Shortfalls during demand surges automatically
            trigger supplier procurement.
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
                  {po.order_id} &bull; Qty: {po.quantity.toLocaleString()} units &bull; ETA:{' '}
                  {po.eta_minutes}m
                </div>
                <p className="text-[11px] text-[#3C4043]">{po.rationale}</p>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
