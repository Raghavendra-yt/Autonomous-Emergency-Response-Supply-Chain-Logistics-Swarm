import L from 'leaflet'

export function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;')
}

export function createDepotIcon(depot, isSelected) {
  const shortId = escapeHtml(depot.id.replace('DEP-', ''))
  const label = escapeHtml(`Depot ${depot.name}`)
  const ring = isSelected
    ? 'box-shadow: 0 0 0 3px #1A73E8;'
    : 'box-shadow: 0 2px 6px rgba(32,33,36,0.28);'
  return L.divIcon({
    className: 'aegis-div-icon',
    iconSize: [74, 28],
    iconAnchor: [37, 14],
    html: `<div role="button" tabindex="0" aria-label="${label}" style="display:flex;align-items:center;gap:4px;background:#1557B0;color:#FFFFFF;border:2px solid #FFFFFF;border-radius:8px;padding:3px 7px;font-size:11px;font-weight:600;white-space:nowrap;${ring}">
      <span aria-hidden="true" style="display:inline-block;width:7px;height:7px;border-radius:2px;background:#E8F0FE;"></span>
      <span>${shortId}</span>
    </div>`,
  })
}

export function createCampIcon(camp, isSelected) {
  const palette = {
    CRITICAL: { bg: '#C5221F', border: '#FFFFFF', text: '#FFFFFF' },
    HIGH: { bg: '#F9AB00', border: '#FFFFFF', text: '#202124' },
    MODERATE: { bg: '#1557B0', border: '#FFFFFF', text: '#FFFFFF' },
  }[camp.severity] || { bg: '#5F6368', border: '#FFFFFF', text: '#FFFFFF' }

  const shortId = escapeHtml(camp.id.replace('CAMP-', ''))
  const label = escapeHtml(`Relief Camp ${camp.name} severity ${camp.severity}`)
  const ring = isSelected
    ? 'box-shadow: 0 0 0 3px #202124;'
    : 'box-shadow: 0 2px 6px rgba(32,33,36,0.28);'
  return L.divIcon({
    className: 'aegis-div-icon',
    iconSize: [80, 28],
    iconAnchor: [40, 14],
    html: `<div role="button" tabindex="0" aria-label="${label}" style="display:flex;align-items:center;gap:4px;background:${palette.bg};color:${palette.text};border:2px solid ${palette.border};border-radius:999px;padding:3px 8px;font-size:11px;font-weight:700;white-space:nowrap;${ring}">
      <span aria-hidden="true">+</span>
      <span>${shortId}</span>
    </div>`,
  })
}

export function createSupplierIcon(supplier, isSelected) {
  const shortId = escapeHtml(supplier.id.replace('SUP-', ''))
  const label = escapeHtml(`Supplier ${supplier.name}`)
  const ring = isSelected
    ? 'box-shadow: 0 0 0 3px #202124;'
    : 'box-shadow: 0 2px 6px rgba(32,33,36,0.28);'
  return L.divIcon({
    className: 'aegis-div-icon',
    iconSize: [74, 26],
    iconAnchor: [37, 13],
    html: `<div role="button" tabindex="0" aria-label="${label}" style="display:flex;align-items:center;gap:4px;background:#7B1FA2;color:#FFFFFF;border:2px solid #FFFFFF;border-radius:6px;padding:2px 7px;font-size:10px;font-weight:700;white-space:nowrap;${ring}">
      <span aria-hidden="true" style="display:inline-block;width:6px;height:6px;transform:rotate(45deg);background:#F3E5F5;"></span>
      <span>SUP-${shortId}</span>
    </div>`,
  })
}

export function createVehicleIcon(vehicle, isSelected) {
  const styleByStatus = {
    EN_ROUTE: { bg: '#137333', text: '#FFFFFF', border: '#FFFFFF' },
    REROUTING: { bg: '#F9AB00', text: '#202124', border: '#FFFFFF' },
    IDLE: { bg: '#FFFFFF', text: '#3C4043', border: '#5F6368' },
    DELIVERED: { bg: '#1557B0', text: '#FFFFFF', border: '#FFFFFF' },
  }[vehicle.status] || { bg: '#FFFFFF', text: '#3C4043', border: '#5F6368' }

  const safeId = escapeHtml(vehicle.id)
  const label = escapeHtml(`Vehicle ${vehicle.id} status ${vehicle.status}`)
  const ring = isSelected
    ? 'box-shadow: 0 0 0 3px #1A73E8;'
    : 'box-shadow: 0 2px 5px rgba(32,33,36,0.3);'
  return L.divIcon({
    className: 'aegis-div-icon',
    iconSize: [68, 24],
    iconAnchor: [34, 12],
    html: `<div role="button" tabindex="0" aria-label="${label}" style="display:flex;align-items:center;justify-content:center;gap:4px;background:${styleByStatus.bg};color:${styleByStatus.text};border:2px solid ${styleByStatus.border};border-radius:6px;padding:2px 6px;font-size:10px;font-weight:700;font-family:'JetBrains Mono',monospace;white-space:nowrap;${ring}">
      <span>${safeId}</span>
    </div>`,
  })
}
