import React, { useMemo, useState } from 'react'
import L from 'leaflet'
import { MapContainer, Marker, Polyline, TileLayer, Tooltip } from 'react-leaflet'
import {
  FastForward,
  Layers,
  MapPin,
  Package,
  ShieldAlert,
  Truck,
  Warehouse,
  X,
} from 'lucide-react'

const HYDERABAD_CENTER = [17.405, 78.53]

function createDepotIcon(depot, isSelected) {
  const shortId = depot.id.replace('DEP-', '')
  const ring = isSelected
    ? 'box-shadow: 0 0 0 3px #1A73E8;'
    : 'box-shadow: 0 2px 6px rgba(32,33,36,0.28);'
  return L.divIcon({
    className: 'aegis-div-icon',
    iconSize: [74, 28],
    iconAnchor: [37, 14],
    html: `<div role="button" tabindex="0" aria-label="Depot ${depot.name}" style="display:flex;align-items:center;gap:4px;background:#1557B0;color:#FFFFFF;border:2px solid #FFFFFF;border-radius:8px;padding:3px 7px;font-size:11px;font-weight:600;white-space:nowrap;${ring}">
      <span aria-hidden="true" style="display:inline-block;width:7px;height:7px;border-radius:2px;background:#E8F0FE;"></span>
      <span>${shortId}</span>
    </div>`,
  })
}

function createCampIcon(camp, isSelected) {
  const palette = {
    CRITICAL: { bg: '#C5221F', border: '#FFFFFF', text: '#FFFFFF' },
    HIGH: { bg: '#F9AB00', border: '#FFFFFF', text: '#202124' },
    MODERATE: { bg: '#1557B0', border: '#FFFFFF', text: '#FFFFFF' },
  }[camp.severity] || { bg: '#5F6368', border: '#FFFFFF', text: '#FFFFFF' }

  const shortId = camp.id.replace('CAMP-', '')
  const ring = isSelected
    ? 'box-shadow: 0 0 0 3px #202124;'
    : 'box-shadow: 0 2px 6px rgba(32,33,36,0.28);'
  return L.divIcon({
    className: 'aegis-div-icon',
    iconSize: [80, 28],
    iconAnchor: [40, 14],
    html: `<div role="button" tabindex="0" aria-label="Relief Camp ${camp.name} severity ${camp.severity}" style="display:flex;align-items:center;gap:4px;background:${palette.bg};color:${palette.text};border:2px solid ${palette.border};border-radius:999px;padding:3px 8px;font-size:11px;font-weight:700;white-space:nowrap;${ring}">
      <span aria-hidden="true">+</span>
      <span>${shortId}</span>
    </div>`,
  })
}

function createSupplierIcon(supplier, isSelected) {
  const shortId = supplier.id.replace('SUP-', '')
  const ring = isSelected
    ? 'box-shadow: 0 0 0 3px #202124;'
    : 'box-shadow: 0 2px 6px rgba(32,33,36,0.28);'
  return L.divIcon({
    className: 'aegis-div-icon',
    iconSize: [74, 26],
    iconAnchor: [37, 13],
    html: `<div role="button" tabindex="0" aria-label="Supplier ${supplier.name}" style="display:flex;align-items:center;gap:4px;background:#7B1FA2;color:#FFFFFF;border:2px solid #FFFFFF;border-radius:6px;padding:2px 7px;font-size:10px;font-weight:700;white-space:nowrap;${ring}">
      <span aria-hidden="true" style="display:inline-block;width:6px;height:6px;transform:rotate(45deg);background:#F3E5F5;"></span>
      <span>SUP-${shortId}</span>
    </div>`,
  })
}

function createVehicleIcon(vehicle, isSelected) {
  const styleByStatus = {
    EN_ROUTE: { bg: '#137333', text: '#FFFFFF', border: '#FFFFFF' },
    REROUTING: { bg: '#F9AB00', text: '#202124', border: '#FFFFFF' },
    IDLE: { bg: '#FFFFFF', text: '#3C4043', border: '#5F6368' },
    DELIVERED: { bg: '#1557B0', text: '#FFFFFF', border: '#FFFFFF' },
  }[vehicle.status] || { bg: '#FFFFFF', text: '#3C4043', border: '#5F6368' }

  const ring = isSelected
    ? 'box-shadow: 0 0 0 3px #1A73E8;'
    : 'box-shadow: 0 2px 5px rgba(32,33,36,0.3);'
  return L.divIcon({
    className: 'aegis-div-icon',
    iconSize: [68, 24],
    iconAnchor: [34, 12],
    html: `<div role="button" tabindex="0" aria-label="Vehicle ${vehicle.id} status ${vehicle.status}" style="display:flex;align-items:center;justify-content:center;gap:4px;background:${styleByStatus.bg};color:${styleByStatus.text};border:2px solid ${styleByStatus.border};border-radius:6px;padding:2px 6px;font-size:10px;font-weight:700;font-family:'JetBrains Mono',monospace;white-space:nowrap;${ring}">
      <span>${vehicle.id}</span>
    </div>`,
  })
}

function DetailBadge({ children, tone = 'neutral' }) {
  const cls = {
    neutral: 'bg-[#F1F3F4] text-[#3C4043] border-[#DADCE0]',
    safe: 'bg-[#E6F4EA] text-[#137333] border-[#CEEAD6]',
    warn: 'bg-[#FEF7E0] text-[#8C4B00] border-[#FEEFC3]',
    danger: 'bg-[#FCE8E6] text-[#C5221F] border-[#FAD2CF]',
    blue: 'bg-[#E8F0FE] text-[#1557B0] border-[#D2E3FC]',
  }[tone]
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-medium border ${cls}`}
    >
      {children}
    </span>
  )
}

export function TacticalMap({ snapshot, monitorStatus, sseConnected, onStepTick }) {
  const [selected, setSelected] = useState(null)

  const selectedEntity = useMemo(() => {
    if (!selected || !snapshot) return null
    if (selected.type === 'depot') {
      const item = snapshot.depots.find((d) => d.id === selected.id)
      return item ? { type: 'depot', item } : null
    }
    if (selected.type === 'camp') {
      const item = snapshot.camps.find((c) => c.id === selected.id)
      return item ? { type: 'camp', item } : null
    }
    if (selected.type === 'vehicle') {
      const item = snapshot.vehicles.find((v) => v.id === selected.id)
      return item ? { type: 'vehicle', item } : null
    }
    if (selected.type === 'supplier') {
      const item = (snapshot.suppliers || []).find((s) => s.id === selected.id)
      return item ? { type: 'supplier', item } : null
    }
    return null
  }, [selected, snapshot])

  const edges = snapshot?.edges || []
  const depots = snapshot?.depots || []
  const suppliers = snapshot?.suppliers || []
  const camps = snapshot?.camps || []
  const vehicles = snapshot?.vehicles || []
  const dispatches = snapshot?.dispatches || []

  return (
    <section
      className="bg-white border border-[#DADCE0] rounded-xl overflow-hidden flex flex-col shadow-[0_1px_2px_rgba(60,64,67,0.08)]"
      aria-label="Interactive Tactical Logistics Map"
    >
      {/* Map Header Bar */}
      <div className="px-4 py-2.5 border-b border-[#DADCE0] bg-white flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Layers className="w-4 h-4 text-[#1A73E8]" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-[#202124]">
            Regional Tactical Grid &amp; Safe Routing Network
          </h2>
          {snapshot?.active_disruption && (
            <DetailBadge tone="danger">
              Active Alert: {snapshot.active_disruption.replaceAll('_', ' ')}
            </DetailBadge>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium border ${
              sseConnected
                ? 'bg-[#E6F4EA] text-[#137333] border-[#CEEAD6]'
                : 'bg-[#F8F9FA] text-[#5F6368] border-[#DADCE0]'
            }`}
            aria-label={`Telemetry stream mode: ${sseConnected ? 'SSE Live Stream' : 'Read Polling Fallback'}`}
          >
            <span
              className={`w-2 h-2 rounded-full ${sseConnected ? 'bg-[#137333]' : 'bg-[#5F6368]'}`}
              aria-hidden="true"
            />
            {monitorStatus?.enabled ? 'Autonomous Fleet Stream' : 'Manual Fleet View'}
          </span>

          <button
            type="button"
            onClick={onStepTick}
            disabled={!snapshot}
            aria-label="Advance fleet telemetry"
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium bg-white text-[#3C4043] border border-[#DADCE0] hover:bg-[#F1F3F4] cursor-pointer transition-colors disabled:opacity-60"
          >
            <FastForward className="w-3.5 h-3.5 text-[#1557B0]" aria-hidden="true" />
            Step Fleet
          </button>
        </div>
      </div>

      {/* Leaflet Canvas */}
      <div className="relative h-[380px] sm:h-[520px] lg:h-[640px] w-full">
        {!snapshot ? (
          <div
            className="h-full w-full bg-[#F1F3F4] animate-pulse flex flex-col items-center justify-center gap-2 p-6 text-center"
            aria-busy="true"
            aria-label="Loading tactical logistics map"
          >
            <div className="w-10 h-10 rounded-full bg-[#E8EAED]" />
            <div className="h-3.5 w-48 bg-[#DADCE0] rounded" />
            <div className="h-3 w-64 bg-[#E8EAED] rounded" />
          </div>
        ) : (
          <MapContainer
            center={HYDERABAD_CENTER}
            zoom={11}
            className="h-full w-full z-0"
            scrollWheelZoom={true}
          >
            <TileLayer
              attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attributions">CARTO</a>'
              url="https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png"
            />

            {/* Base Road Graph Segments */}
            {edges.map((edge) => {
              const isHazard = edge.status === 'FLOODED' || edge.status === 'BLOCKED'
              return (
                <Polyline
                  key={edge.id}
                  positions={edge.coordinates}
                  pathOptions={{
                    color: isHazard ? '#D93025' : '#9AA0A6',
                    weight: isHazard ? 4.5 : 2,
                    opacity: isHazard ? 0.92 : 0.45,
                    dashArray: isHazard ? '7, 6' : undefined,
                  }}
                >
                  <Tooltip sticky>
                    <div className="text-xs">
                      <div className="font-semibold">{edge.name}</div>
                      <div>
                        {edge.id} &bull; {edge.distance_km} km &bull; Status:{' '}
                        <strong className={isHazard ? 'text-[#D93025]' : 'text-[#1E8E3E]'}>
                          {edge.status}
                        </strong>
                      </div>
                    </div>
                  </Tooltip>
                </Polyline>
              )
            })}

            {/* Active Dispatch Corridors (Safe = Emerald #1E8E3E, Caution = Amber #F9AB00) */}
            {dispatches
              .filter(
                (d) =>
                  d.approval_status !== 'EXECUTED' &&
                  d.approval_status !== 'REJECTED' &&
                  d.primary_route?.coordinates?.length > 1
              )
              .map((order) => {
                const isCaution =
                  order.route_risk_score > 7.0 ||
                  order.primary_route.uses_flooded_segments ||
                  order.approval_status === 'REQUIRES_HUMAN_APPROVAL'
                return (
                  <Polyline
                    key={order.dispatch_id}
                    positions={order.primary_route.coordinates}
                    pathOptions={{
                      color: isCaution ? '#F9AB00' : '#1E8E3E',
                      weight: 5,
                      opacity: 0.92,
                      dashArray: isCaution ? '10, 5' : undefined,
                    }}
                  >
                    <Tooltip sticky>
                      <div className="text-xs">
                        <div className="font-semibold">
                          {order.vehicle_id}: {order.depot_id} &rarr; {order.camp_id}
                        </div>
                        <div>
                          ETA: {order.primary_route.eta_minutes} min &bull; Risk:{' '}
                          {order.route_risk_score}/10
                        </div>
                        <div>Status: {order.approval_status}</div>
                      </div>
                    </Tooltip>
                  </Polyline>
                )
              })}

            {/* 4 Regional Supply Depots */}
            {depots.map((depot) => (
              <Marker
                key={depot.id}
                position={[depot.lat, depot.lng]}
                alt={`Supply Depot: ${depot.name}`}
                title={`Supply Depot: ${depot.name}`}
                icon={createDepotIcon(
                  depot,
                  selectedEntity?.type === 'depot' && selectedEntity.item.id === depot.id
                )}
                eventHandlers={{
                  click: () => setSelected({ type: 'depot', id: depot.id }),
                }}
              >
                <Tooltip direction="top" offset={[0, -12]}>
                  <span className="text-xs font-medium">{depot.name} (Click for inventory)</span>
                </Tooltip>
              </Marker>
            ))}

            {/* 4 Regional Telangana Suppliers */}
            {suppliers.map((supplier) => (
              <Marker
                key={supplier.id}
                position={[supplier.lat, supplier.lng]}
                alt={`Regional Supplier: ${supplier.name}`}
                title={`Regional Supplier: ${supplier.name}`}
                icon={createSupplierIcon(
                  supplier,
                  selectedEntity?.type === 'supplier' && selectedEntity.item.id === supplier.id
                )}
                eventHandlers={{
                  click: () => setSelected({ type: 'supplier', id: supplier.id }),
                }}
              >
                <Tooltip direction="top" offset={[0, -12]}>
                  <span className="text-xs font-medium">
                    {supplier.name} (Reliability {Math.round(supplier.reliability * 100)}%)
                  </span>
                </Tooltip>
              </Marker>
            ))}

            {/* 5 Disaster Relief Camps */}
            {camps.map((camp) => (
              <Marker
                key={camp.id}
                position={[camp.lat, camp.lng]}
                alt={`Relief Camp: ${camp.name} (${camp.severity})`}
                title={`Relief Camp: ${camp.name} (${camp.severity})`}
                icon={createCampIcon(
                  camp,
                  selectedEntity?.type === 'camp' && selectedEntity.item.id === camp.id
                )}
                eventHandlers={{
                  click: () => setSelected({ type: 'camp', id: camp.id }),
                }}
              >
                <Tooltip direction="top" offset={[0, -12]}>
                  <span className="text-xs font-medium">
                    {camp.name} [{camp.severity}]
                  </span>
                </Tooltip>
              </Marker>
            ))}

            {/* 6 Fleet Vehicles */}
            {vehicles.map((vehicle) => (
              <Marker
                key={vehicle.id}
                position={[vehicle.lat, vehicle.lng]}
                alt={`Fleet Vehicle: ${vehicle.id} (${vehicle.status})`}
                title={`Fleet Vehicle: ${vehicle.id} (${vehicle.status})`}
                icon={createVehicleIcon(
                  vehicle,
                  selectedEntity?.type === 'vehicle' && selectedEntity.item.id === vehicle.id
                )}
                zIndexOffset={600}
                eventHandlers={{
                  click: () => setSelected({ type: 'vehicle', id: vehicle.id }),
                }}
              >
                <Tooltip direction="top" offset={[0, -10]}>
                  <span className="text-xs font-medium">
                    {vehicle.id} ({vehicle.status})
                  </span>
                </Tooltip>
              </Marker>
            ))}
          </MapContainer>
        )}

        {/* Map Legend Overlay */}
        <div
          role="region"
          aria-label="Map tactical legend"
          className="absolute top-3 right-3 z-[400] max-w-[175px] sm:max-w-none bg-white/95 backdrop-blur-xs border border-[#DADCE0] rounded-lg px-3 py-2 text-[10px] sm:text-[11px] text-[#3C4043] shadow-sm space-y-1.5"
        >
          <div className="font-semibold text-[#202124] mb-1">Tactical Legend</div>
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

        {/* Selected Entity Detail Card Overlay */}
        {selectedEntity && (
          <div
            className="absolute bottom-3 left-3 z-[400] w-[340px] max-w-[calc(100%-24px)] bg-white border border-[#DADCE0] rounded-xl shadow-md p-3.5"
            role="dialog"
            aria-label="Selected map entity details"
          >
            <div className="flex items-start justify-between gap-2 pb-2 border-b border-[#ECEFF1]">
              <div className="flex items-center gap-2 min-w-0">
                {selectedEntity.type === 'depot' && (
                  <Warehouse className="w-4 h-4 text-[#1A73E8] shrink-0" aria-hidden="true" />
                )}
                {selectedEntity.type === 'camp' && (
                  <MapPin className="w-4 h-4 text-[#D93025] shrink-0" aria-hidden="true" />
                )}
                {selectedEntity.type === 'vehicle' && (
                  <Truck className="w-4 h-4 text-[#1E8E3E] shrink-0" aria-hidden="true" />
                )}
                {selectedEntity.type === 'supplier' && (
                  <Package className="w-4 h-4 text-[#7B1FA2] shrink-0" aria-hidden="true" />
                )}
                <div className="min-w-0">
                  <div className="text-xs font-semibold text-[#202124] truncate">
                    {selectedEntity.item.name}
                  </div>
                  <div className="text-[11px] text-[#5F6368] font-mono">
                    {selectedEntity.item.id} &bull; {selectedEntity.item.lat.toFixed(4)},{' '}
                    {selectedEntity.item.lng.toFixed(4)}
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setSelected(null)}
                aria-label="Close entity details"
                className="p-1 rounded-md text-[#5F6368] hover:bg-[#F1F3F4] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {selectedEntity.type === 'depot' && (
              <div className="pt-2.5 space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <span className="text-[#5F6368]">Region</span>
                  <span className="font-medium text-[#202124]">{selectedEntity.item.region}</span>
                </div>
                <div className="grid grid-cols-2 gap-1.5 pt-1">
                  <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2.5 py-1.5">
                    <div className="text-[10px] text-[#5F6368]">Water (L)</div>
                    <div className="font-mono font-semibold text-[#202124]">
                      {selectedEntity.item.inventory.water_liters.toLocaleString()}
                    </div>
                  </div>
                  <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2.5 py-1.5">
                    <div className="text-[10px] text-[#5F6368]">Trauma Kits</div>
                    <div
                      className={`font-mono font-semibold ${
                        selectedEntity.item.inventory.trauma_kits === 0
                          ? 'text-[#D93025]'
                          : 'text-[#202124]'
                      }`}
                    >
                      {selectedEntity.item.inventory.trauma_kits.toLocaleString()}
                    </div>
                  </div>
                  <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2.5 py-1.5">
                    <div className="text-[10px] text-[#5F6368]">Food Rations</div>
                    <div className="font-mono font-semibold text-[#202124]">
                      {selectedEntity.item.inventory.food_rations.toLocaleString()}
                    </div>
                  </div>
                  <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2.5 py-1.5">
                    <div className="text-[10px] text-[#5F6368]">Generators</div>
                    <div className="font-mono font-semibold text-[#202124]">
                      {selectedEntity.item.inventory.portable_generators}
                    </div>
                  </div>
                </div>
              </div>
            )}

            {selectedEntity.type === 'supplier' && (
              <div className="pt-2.5 space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <DetailBadge tone="blue">
                    Reliability {Math.round(selectedEntity.item.reliability * 100)}%
                  </DetailBadge>
                  <span className="text-[11px] text-[#5F6368]">{selectedEntity.item.region}</span>
                </div>
                <div className="grid grid-cols-2 gap-1.5 pt-1 font-mono text-[11px]">
                  <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2.5 py-1.5">
                    <div className="text-[10px] text-[#5F6368] font-sans">Water (L)</div>
                    <div className="font-semibold text-[#202124]">
                      {selectedEntity.item.catalogue.water_liters.toLocaleString()}
                    </div>
                  </div>
                  <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2.5 py-1.5">
                    <div className="text-[10px] text-[#5F6368] font-sans">Trauma Kits</div>
                    <div className="font-semibold text-[#202124]">
                      {selectedEntity.item.catalogue.trauma_kits.toLocaleString()}
                    </div>
                  </div>
                  <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2.5 py-1.5">
                    <div className="text-[10px] text-[#5F6368] font-sans">Food Rations</div>
                    <div className="font-semibold text-[#202124]">
                      {selectedEntity.item.catalogue.food_rations.toLocaleString()}
                    </div>
                  </div>
                  <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2.5 py-1.5">
                    <div className="text-[10px] text-[#5F6368] font-sans">Generators</div>
                    <div className="font-semibold text-[#202124]">
                      {selectedEntity.item.catalogue.portable_generators}
                    </div>
                  </div>
                </div>
              </div>
            )}

            {selectedEntity.type === 'camp' && (
              <div className="pt-2.5 space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <DetailBadge
                    tone={
                      selectedEntity.item.severity === 'CRITICAL'
                        ? 'danger'
                        : selectedEntity.item.severity === 'HIGH'
                          ? 'warn'
                          : 'blue'
                    }
                  >
                    {selectedEntity.item.severity} PRIORITY
                  </DetailBadge>
                  <span className="text-[#5F6368] font-mono">
                    Pop: {selectedEntity.item.population.toLocaleString()}
                  </span>
                </div>
                <p className="text-[11px] text-[#5F6368]">{selectedEntity.item.notes}</p>
                <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg p-2 space-y-1 font-mono text-[11px]">
                  <div className="flex justify-between">
                    <span className="text-[#5F6368]">Water</span>
                    <span>
                      {selectedEntity.item.fulfilled.water_liters} /{' '}
                      {selectedEntity.item.demands.water_liters} L
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-[#5F6368]">Trauma Kits</span>
                    <span>
                      {selectedEntity.item.fulfilled.trauma_kits} /{' '}
                      {selectedEntity.item.demands.trauma_kits}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-[#5F6368]">Food Rations</span>
                    <span>
                      {selectedEntity.item.fulfilled.food_rations} /{' '}
                      {selectedEntity.item.demands.food_rations}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-[#5F6368]">Generators</span>
                    <span>
                      {selectedEntity.item.fulfilled.portable_generators} /{' '}
                      {selectedEntity.item.demands.portable_generators}
                    </span>
                  </div>
                </div>
              </div>
            )}

            {selectedEntity.type === 'vehicle' && (
              <div className="pt-2.5 space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <DetailBadge
                    tone={
                      selectedEntity.item.status === 'EN_ROUTE'
                        ? 'safe'
                        : selectedEntity.item.status === 'REROUTING'
                          ? 'warn'
                          : selectedEntity.item.status === 'DELIVERED'
                            ? 'blue'
                            : 'neutral'
                    }
                  >
                    {selectedEntity.item.status}
                  </DetailBadge>
                  <span className="font-mono text-[11px] text-[#5F6368]">
                    Home: {selectedEntity.item.assigned_depot}
                  </span>
                </div>

                <div className="grid grid-cols-3 gap-1.5 font-mono text-[11px]">
                  <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2 py-1.5">
                    <div className="text-[10px] text-[#5F6368] font-sans">Payload</div>
                    <div className="font-semibold">
                      {Math.round(selectedEntity.item.current_load_kg)}/
                      {selectedEntity.item.max_payload_kg} kg
                    </div>
                  </div>
                  <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2 py-1.5">
                    <div className="text-[10px] text-[#5F6368] font-sans">Fuel Range</div>
                    <div className="font-semibold">{selectedEntity.item.fuel_range_km} km</div>
                  </div>
                  <div className="bg-[#F8F9FA] border border-[#E8EAED] rounded-lg px-2 py-1.5">
                    <div className="text-[10px] text-[#5F6368] font-sans">ETA</div>
                    <div className="font-semibold">{selectedEntity.item.eta_minutes} min</div>
                  </div>
                </div>

                {selectedEntity.item.assigned_camp_id && (
                  <div className="text-[11px] text-[#3C4043] flex items-center justify-between bg-[#E8F0FE] border border-[#D2E3FC] rounded-lg px-2.5 py-1.5">
                    <span>
                      Target: <strong>{selectedEntity.item.assigned_camp_id}</strong>
                    </span>
                    <span className="font-mono">
                      Risk {selectedEntity.item.route_risk_score}/10
                    </span>
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Weather Advisory Footer Strip */}
      <div className="px-4 py-2 bg-[#F8F9FA] border-t border-[#DADCE0] flex flex-wrap items-center justify-between gap-2 text-xs text-[#5F6368]">
        <div className="flex items-center gap-2">
          <ShieldAlert
            className={`w-3.5 h-3.5 ${
              (snapshot?.weather?.severity_score || 0) >= 7 ? 'text-[#D93025]' : 'text-[#1A73E8]'
            }`}
            aria-hidden="true"
          />
          <span>{snapshot?.weather?.advisory || 'Loading regional telemetry...'}</span>
        </div>
        <span className="font-mono text-[11px]">
          Rain: {snapshot?.weather?.rainfall_mm_hr ?? 0} mm/hr &bull; Wind:{' '}
          {snapshot?.weather?.wind_kph ?? 0} km/h
        </span>
      </div>
    </section>
  )
}
