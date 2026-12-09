import React, { useMemo, useState } from 'react'
import { MapContainer, Marker, Polyline, TileLayer, Tooltip } from 'react-leaflet'
import { FastForward, Layers, ShieldAlert } from 'lucide-react'

import { DetailBadge, EntityDetailCard } from './map/EntityDetailCard'
import {
  createCampIcon,
  createDepotIcon,
  createSupplierIcon,
  createVehicleIcon,
} from './map/mapIcons'

const HYDERABAD_CENTER = [17.405, 78.53]

const OFFLINE_GRID_TILE =
  'data:image/svg+xml;utf8,' +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256">' +
      '<rect width="256" height="256" fill="#F1F3F4"/>' +
      '<path d="M 256 0 L 0 0 0 256" fill="none" stroke="#DADCE0" stroke-width="1"/>' +
      '<path d="M 128 0 L 128 256 M 0 128 L 256 128" fill="none" stroke="#E8EAED" stroke-width="1" stroke-dasharray="4 4"/>' +
      '</svg>'
  )

export function TacticalMap({ snapshot, monitorStatus, sseConnected, onStepTick }) {
  const [selected, setSelected] = useState(null)
  const [tileErrors, setTileErrors] = useState(0)

  const selectedEntity = useMemo(() => {
    if (!selected || !snapshot) return null
    const collections = {
      depot: snapshot.depots,
      camp: snapshot.camps,
      vehicle: snapshot.vehicles,
      supplier: snapshot.suppliers || [],
    }
    const item = collections[selected.type]?.find((entry) => entry.id === selected.id)
    return item ? { type: selected.type, item } : null
  }, [selected, snapshot])

  const edges = snapshot?.edges || []
  const depots = snapshot?.depots || []
  const suppliers = snapshot?.suppliers || []
  const camps = snapshot?.camps || []
  const vehicles = snapshot?.vehicles || []
  const visibleDispatches = useMemo(
    () =>
      (snapshot?.dispatches || []).filter(
        (d) =>
          d.approval_status !== 'EXECUTED' &&
          d.approval_status !== 'REJECTED' &&
          d.primary_route?.coordinates?.length > 1
      ),
    [snapshot?.dispatches]
  )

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
              attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
              url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
              errorTileUrl={OFFLINE_GRID_TILE}
              eventHandlers={{
                tileerror: () => setTileErrors((count) => Math.min(99, count + 1)),
                tileload: () => setTileErrors(0),
              }}
            />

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

            {visibleDispatches.map((order) => {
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
                eventHandlers={{ click: () => setSelected({ type: 'depot', id: depot.id }) }}
              >
                <Tooltip direction="top" offset={[0, -12]}>
                  <span className="text-xs font-medium">{depot.name} (Click for inventory)</span>
                </Tooltip>
              </Marker>
            ))}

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
                eventHandlers={{ click: () => setSelected({ type: 'supplier', id: supplier.id }) }}
              >
                <Tooltip direction="top" offset={[0, -12]}>
                  <span className="text-xs font-medium">
                    {supplier.name} (Reliability {Math.round(supplier.reliability * 100)}%)
                  </span>
                </Tooltip>
              </Marker>
            ))}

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
                eventHandlers={{ click: () => setSelected({ type: 'camp', id: camp.id }) }}
              >
                <Tooltip direction="top" offset={[0, -12]}>
                  <span className="text-xs font-medium">
                    {camp.name} [{camp.severity}]
                  </span>
                </Tooltip>
              </Marker>
            ))}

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
                eventHandlers={{ click: () => setSelected({ type: 'vehicle', id: vehicle.id }) }}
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

        <EntityDetailCard selectedEntity={selectedEntity} onClose={() => setSelected(null)} />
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
