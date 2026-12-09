import React from 'react'

/**
 * Overlay legend for tactical map routes, hazards, and entity markers.
 *
 * @param {object} props
 * @param {number} props.tileErrors Number of consecutive tile load failures.
 */
export function TacticalLegend({ tileErrors }) {
  return (
    <div
      role="region"
      aria-label="Map tactical legend"
      className="absolute top-3 right-3 z-[400] max-w-[175px] sm:max-w-none bg-white/95 backdrop-blur-xs border border-[#DADCE0] rounded-lg px-3 py-2 text-[10px] sm:text-[11px] text-[#3C4043] shadow-sm space-y-1.5"
    >
      <div className="flex items-center justify-between gap-2 mb-1">
        <span className="font-semibold text-[#202124]">Tactical Legend</span>
        {tileErrors > 0 && (
          <span
            className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-[#FEF7E0] text-[#8C4B00] border border-[#FEEFC3]"
            role="status"
            aria-label="Offline map grid fallback active"
          >
            Grid Fallback
          </span>
        )}
      </div>
      <div className="flex items-center gap-2">
        <span className="w-4 h-1 bg-[#1E8E3E] rounded-full inline-block" aria-hidden="true" />
        <span>Safe Route (Risk &le; 7)</span>
      </div>
      <div className="flex items-center gap-2">
        <span
          className="w-4 h-0.5 border-t-2 border-dashed border-[#F9AB00] inline-block"
          aria-hidden="true"
        />
        <span>Caution / Review Route</span>
      </div>
      <div className="flex items-center gap-2">
        <span
          className="w-4 h-0.5 border-t-2 border-dashed border-[#D93025] inline-block"
          aria-hidden="true"
        />
        <span>Flooded / Blocked Road</span>
      </div>
      <div className="flex flex-wrap items-center gap-2 pt-0.5 border-t border-[#ECEFF1]">
        <span className="w-2.5 h-2.5 rounded-xs bg-[#1557B0] inline-block" aria-hidden="true" />
        <span>Depot</span>
        <span
          className="w-2.5 h-2.5 rounded-xs bg-[#7B1FA2] inline-block ml-1"
          aria-hidden="true"
        />
        <span>Supplier</span>
        <span
          className="w-2.5 h-2.5 rounded-full bg-[#C5221F] inline-block ml-1"
          aria-hidden="true"
        />
        <span>Critical Camp</span>
      </div>
    </div>
  )
}
