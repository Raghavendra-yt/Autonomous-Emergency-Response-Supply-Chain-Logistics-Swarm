import React from 'react'
import { MapPin, Package, Truck, Warehouse, X } from 'lucide-react'

const BADGE_CLASSES = {
  neutral: 'bg-[#F1F3F4] text-[#3C4043] border-[#DADCE0]',
  safe: 'bg-[#E6F4EA] text-[#137333] border-[#CEEAD6]',
  warn: 'bg-[#FEF7E0] text-[#8C4B00] border-[#FEEFC3]',
  danger: 'bg-[#FCE8E6] text-[#C5221F] border-[#FAD2CF]',
  blue: 'bg-[#E8F0FE] text-[#1557B0] border-[#D2E3FC]',
}

export function DetailBadge({ children, tone = 'neutral' }) {
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-medium border ${BADGE_CLASSES[tone]}`}
    >
      {children}
    </span>
  )
}

function SupplyBundleGrid({ bundle, highlightZeroTrauma = false }) {
  const tiles = [
    { label: 'Water (L)', value: bundle.water_liters.toLocaleString(), zeroRed: false },
    {
      label: 'Trauma Kits',
      value: bundle.trauma_kits.toLocaleString(),
      zeroRed: highlightZeroTrauma && bundle.trauma_kits === 0,
    },
    { label: 'Food Rations', value: bundle.food_rations.toLocaleString(), zeroRed: false },
    { label: 'Generators', value: bundle.portable_generators, zeroRed: false },
  ]
  return (
    <div className="grid grid-cols-2 gap-1.5 pt-1 font-mono text-[11px]">
      {tiles.map((t) => (
        <div
          key={t.label}
          className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2.5 py-1.5"
        >
          <div className="text-[10px] text-[#5F6368] font-sans">{t.label}</div>
          <div className={`font-semibold ${t.zeroRed ? 'text-[#C5221F]' : 'text-[#202124]'}`}>
            {t.value}
          </div>
        </div>
      ))}
    </div>
  )
}

const ENTITY_ICON = {
  depot: <Warehouse className="w-4 h-4 text-[#1A73E8] shrink-0" aria-hidden="true" />,
  camp: <MapPin className="w-4 h-4 text-[#D93025] shrink-0" aria-hidden="true" />,
  vehicle: <Truck className="w-4 h-4 text-[#1E8E3E] shrink-0" aria-hidden="true" />,
  supplier: <Package className="w-4 h-4 text-[#7B1FA2] shrink-0" aria-hidden="true" />,
}

export function EntityDetailCard({ selectedEntity, onClose }) {
  if (!selectedEntity) return null
  const { type, item } = selectedEntity

  return (
    <div
      className="absolute bottom-3 left-3 z-[400] w-[340px] max-w-[calc(100%-24px)] bg-white border border-[#DADCE0] rounded-xl shadow-md p-3.5"
      role="dialog"
      aria-label="Selected map entity details"
    >
      <div className="flex items-start justify-between gap-2 pb-2 border-b border-[#ECEFF1]">
        <div className="flex items-center gap-2 min-w-0">
          {ENTITY_ICON[type]}
          <div className="min-w-0">
            <div className="text-xs font-semibold text-[#202124] truncate">{item.name}</div>
            <div className="text-[11px] text-[#5F6368] font-mono">
              {item.id} &bull; {item.lat.toFixed(4)}, {item.lng.toFixed(4)}
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close entity details"
          className="p-1 rounded-md text-[#5F6368] hover:bg-[#F1F3F4] cursor-pointer"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      {type === 'depot' && (
        <div className="pt-2.5 space-y-2 text-xs">
          <div className="flex items-center justify-between">
            <span className="text-[#5F6368]">Region</span>
            <span className="font-medium text-[#202124]">{item.region}</span>
          </div>
          <SupplyBundleGrid bundle={item.inventory} highlightZeroTrauma />
        </div>
      )}

      {type === 'supplier' && (
        <div className="pt-2.5 space-y-2 text-xs">
          <div className="flex items-center justify-between">
            <DetailBadge tone="blue">Reliability {Math.round(item.reliability * 100)}%</DetailBadge>
            <span className="text-[11px] text-[#5F6368]">{item.region}</span>
          </div>
          <SupplyBundleGrid bundle={item.catalogue} />
        </div>
      )}

      {type === 'camp' && (
        <div className="pt-2.5 space-y-2 text-xs">
          <div className="flex items-center justify-between">
            <DetailBadge
              tone={
                item.severity === 'CRITICAL' ? 'danger' : item.severity === 'HIGH' ? 'warn' : 'blue'
              }
            >
              {item.severity} PRIORITY
            </DetailBadge>
            <span className="text-[#5F6368] font-mono">
              Pop: {item.population.toLocaleString()}
            </span>
          </div>
          <p className="text-[11px] text-[#5F6368]">{item.notes}</p>
          <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg p-2 space-y-1 font-mono text-[11px]">
            {[
              ['Water', item.fulfilled.water_liters, `${item.demands.water_liters} L`],
              ['Trauma Kits', item.fulfilled.trauma_kits, item.demands.trauma_kits],
              ['Food Rations', item.fulfilled.food_rations, item.demands.food_rations],
              ['Generators', item.fulfilled.portable_generators, item.demands.portable_generators],
            ].map(([label, fulfilled, demand]) => (
              <div key={label} className="flex justify-between">
                <span className="text-[#5F6368]">{label}</span>
                <span>
                  {fulfilled} / {demand}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {type === 'vehicle' && (
        <div className="pt-2.5 space-y-2 text-xs">
          <div className="flex items-center justify-between">
            <DetailBadge
              tone={
                item.status === 'EN_ROUTE'
                  ? 'safe'
                  : item.status === 'REROUTING'
                    ? 'warn'
                    : item.status === 'DELIVERED'
                      ? 'blue'
                      : 'neutral'
              }
            >
              {item.status}
            </DetailBadge>
            <span className="font-mono text-[11px] text-[#5F6368]">
              Home: {item.assigned_depot}
            </span>
          </div>
          <div className="grid grid-cols-3 gap-1.5 font-mono text-[11px]">
            <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2 py-1.5">
              <div className="text-[10px] text-[#5F6368] font-sans">Payload</div>
              <div className="font-semibold">
                {Math.round(item.current_load_kg)}/{item.max_payload_kg} kg
              </div>
            </div>
            <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2 py-1.5">
              <div className="text-[10px] text-[#5F6368] font-sans">Fuel Range</div>
              <div className="font-semibold">{item.fuel_range_km} km</div>
            </div>
            <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2 py-1.5">
              <div className="text-[10px] text-[#5F6368] font-sans">ETA</div>
              <div className="font-semibold">{item.eta_minutes} min</div>
            </div>
          </div>
          {item.assigned_camp_id && (
            <div className="text-[11px] text-[#3C4043] flex items-center justify-between bg-[#E8F0FE] border border-[#D2E3FC] rounded-lg px-2.5 py-1.5">
              <span>
                Target: <strong>{item.assigned_camp_id}</strong>
              </span>
              <span className="font-mono">Risk {item.route_risk_score}/10</span>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
