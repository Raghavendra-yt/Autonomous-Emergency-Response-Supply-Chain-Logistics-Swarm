import React from 'react'
import { Clock, Cpu, PackageCheck, ShieldAlert, Truck } from 'lucide-react'

export function KpiStrip({ kpis, loading = false }) {
  if (loading || !kpis) {
    return (
      <section
        className="max-w-[1680px] mx-auto w-full px-4 lg:px-6 pt-4"
        aria-label="Live Operational KPI Strip Loading"
        aria-busy="true"
      >
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-3">
          {[1, 2, 3, 4, 5].map((idx) => (
            <div
              key={idx}
              className="bg-white border border-[#DADCE0] rounded-xl px-4 py-3 flex items-center justify-between gap-3 animate-pulse"
            >
              <div className="space-y-2 flex-1">
                <div className="h-3 bg-[#E8EAED] rounded w-3/4" />
                <div className="h-6 bg-[#F1F3F4] rounded w-1/2" />
              </div>
              <div className="w-9 h-9 rounded-lg bg-[#F1F3F4] shrink-0" />
            </div>
          ))}
        </div>
      </section>
    )
  }

  const cards = [
    {
      label: 'Active Relief Orders',
      value: kpis?.active_relief_orders ?? 0,
      unit: 'missions',
      icon: PackageCheck,
      accent: 'text-[#1557B0] bg-[#E8F0FE]',
    },
    {
      label: 'Avg Delivery ETA (min)',
      value: kpis?.avg_delivery_eta_min ?? 0,
      unit: 'min',
      icon: Clock,
      accent: 'text-[#137333] bg-[#E6F4EA]',
    },
    {
      label: 'Fleet Utilization (%)',
      value: `${kpis?.fleet_utilization_pct ?? 0}%`,
      unit: 'of 6 trucks',
      icon: Truck,
      accent: 'text-[#1967D2] bg-[#E8F0FE]',
    },
    {
      label: 'Blocked Hazards Avoided',
      value: kpis?.blocked_hazards_avoided ?? 0,
      unit: 'corridors',
      icon: ShieldAlert,
      accent: 'text-[#8C4B00] bg-[#FEF7E0]',
    },
    {
      label: 'Swarm Decision Latency (ms)',
      value: `${kpis?.swarm_decision_latency_ms ?? 0} ms`,
      unit: '5-agent pipeline',
      icon: Cpu,
      accent: 'text-[#3C4043] bg-[#F1F3F4]',
    },
  ]

  return (
    <section
      className="max-w-[1680px] mx-auto w-full px-4 lg:px-6 pt-4"
      aria-label="Live Operational KPI Strip"
    >
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-3">
        {cards.map((card) => {
          const Icon = card.icon
          return (
            <div
              key={card.label}
              className="bg-white border border-[#DADCE0] rounded-xl px-4 py-3 flex items-center justify-between gap-3 shadow-[0_1px_2px_rgba(60,64,67,0.06)]"
            >
              <div className="min-w-0">
                <p className="text-[11px] font-medium text-[#5F6368] truncate">
                  {card.label}
                </p>
                <div className="flex items-baseline gap-1.5 mt-1">
                  <span className="text-xl font-semibold text-[#202124] font-mono tabular-nums">
                    {card.value}
                  </span>
                  <span className="text-[11px] text-[#5F6368]">{card.unit}</span>
                </div>
              </div>
              <div
                className={`w-9 h-9 rounded-lg flex items-center justify-center shrink-0 ${card.accent}`}
                aria-hidden="true"
              >
                <Icon className="w-4 h-4" />
              </div>
            </div>
          )
        })}
      </div>
    </section>
  )
}
