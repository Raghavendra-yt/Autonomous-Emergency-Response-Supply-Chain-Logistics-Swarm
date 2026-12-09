import React from 'react'

export function DepotsAndLogsView({ depots, monitorStatus, eventLog }) {
  return (
    <div className="space-y-3">
      <div className="bg-white border border-[#DADCE0] rounded-xl p-3 space-y-2.5">
        <h3 className="text-xs font-semibold text-[#202124]">Regional Depot Live Inventory</h3>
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
                        depot.inventory.trauma_kits === 0 ? 'text-[#C5221F] font-bold' : ''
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

      <div className="bg-white border border-[#DADCE0] rounded-xl p-3 space-y-2" aria-live="polite">
        <h3 className="text-xs font-semibold text-[#202124]">Autonomous Monitor Decision Feed</h3>
        {(monitorStatus?.autonomous_events || []).length === 0 ? (
          <p className="text-[11px] text-[#5F6368]">
            No autonomous triggers fired yet. Monitoring roads, weather, stock, and fleet every{' '}
            {monitorStatus?.interval_seconds ?? 10}s.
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

      <div className="bg-white border border-[#DADCE0] rounded-xl p-3 space-y-2" aria-live="polite">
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
  )
}
