const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');
const ADMIN_API_KEY = (import.meta.env.VITE_ADMIN_API_KEY || '').trim();

async function request(path, options = {}) {
  const url = `${API_BASE}${path}`;
  const adminHeaders = ADMIN_API_KEY ? { 'X-Admin-Key': ADMIN_API_KEY } : {};
  const response = await fetch(url, {
    headers: {
      'Content-Type': 'application/json',
      ...adminHeaders,
      ...(options.headers || {}),
    },
    ...options,
  });

  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try {
      const errBody = await response.json();
      if (errBody?.detail) {
        message = errBody.detail;
      }
    } catch {
      // Ignore parse failure
    }
    throw new Error(message);
  }
  return response.json();
}

export const apiClient = {
  getHealth: () => request('/api/health'),
  getState: () => request('/api/state'),
  runSwarmDispatch: (triggerReason = 'Manual Swarm Dispatch Cycle') =>
    request('/api/swarm/dispatch', {
      method: 'POST',
      body: JSON.stringify({ trigger_reason: triggerReason }),
    }),
  triggerDisruption: (disruptionType) =>
    request('/api/simulate/disruption', {
      method: 'POST',
      body: JSON.stringify({ disruption_type: disruptionType }),
    }),
  resetSimulation: () =>
    request('/api/simulate/reset', {
      method: 'POST',
    }),
  tickSimulation: (stepPct = 10) =>
    request('/api/simulate/tick', {
      method: 'POST',
      body: JSON.stringify({ step_pct: stepPct }),
    }),
  approveDispatch: (dispatchId) =>
    request(`/api/dispatches/${encodeURIComponent(dispatchId)}/approve`, {
      method: 'POST',
    }),
  overrideDispatchRoute: (dispatchId) =>
    request(`/api/dispatches/${encodeURIComponent(dispatchId)}/override`, {
      method: 'POST',
    }),
  rejectDispatch: (dispatchId) =>
    request(`/api/dispatches/${encodeURIComponent(dispatchId)}/reject`, {
      method: 'POST',
    }),
  getMonitorStatus: () => request('/api/monitor/status'),
  toggleMonitor: (enabled) =>
    request('/api/monitor/toggle', {
      method: 'POST',
      body: JSON.stringify(enabled === undefined ? {} : { enabled }),
    }),
  getEventsStreamUrl: () => `${API_BASE}/api/events/stream`,
  getSuppliers: () => request('/api/suppliers'),
  getProcurement: () => request('/api/procurement'),
};
