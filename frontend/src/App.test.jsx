import React from 'react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import axe from 'axe-core'
import App from './App'
import { MapErrorBoundary } from './components/MapErrorBoundary'
import { escapeHtml } from './components/map/mapIcons'
import { apiClient } from './api/client'

const mockSnapshot = {
  timestamp: '2026-12-09T12:00:00Z',
  active_disruption: null,
  weather: {
    region: 'Hyderabad & Musi River Basin',
    severity_score: 3,
    rainfall_mm_hr: 14.0,
    wind_kph: 22.0,
    flood_warning: false,
    advisory: 'All primary corridors passable.',
    source: 'SIMULATED',
  },
  depots: [
    {
      id: 'DEP-SEC',
      name: 'Secunderabad Depot',
      region: 'Trimulgherry',
      node_id: 'DEP-SEC',
      lat: 17.4695,
      lng: 78.513,
      inventory: {
        water_liters: 7500,
        trauma_kits: 350,
        food_rations: 5200,
        portable_generators: 28,
      },
      reserved: {
        water_liters: 0,
        trauma_kits: 0,
        food_rations: 0,
        portable_generators: 0,
      },
    },
  ],
  suppliers: [
    {
      id: 'SUP-MED',
      name: 'Medchal Pharma & Relief Corp',
      region: 'North Telangana',
      lat: 17.624,
      lng: 78.481,
      node_id: 'SUP-MED',
      catalogue: {
        water_liters: 14000,
        trauma_kits: 950,
        food_rations: 6500,
        portable_generators: 28,
      },
      reliability: 0.96,
    },
  ],
  vehicles: [
    {
      id: 'TRK-01',
      name: 'Deccan Heavy Rig 01',
      vehicle_type: 'Heavy Relief Rig',
      lat: 17.415,
      lng: 78.53,
      position: [17.415, 78.53],
      max_payload_kg: 6200,
      current_load_kg: 2500,
      fuel_range_km: 420,
      assigned_depot: 'DEP-SEC',
      current_node_id: 'JCT-TKR',
      status: 'EN_ROUTE',
      assigned_camp_id: 'CAMP-MUSI',
      eta_minutes: 17,
      route_risk_score: 5.2,
    },
  ],
  camps: [
    {
      id: 'CAMP-MUSI',
      name: 'Musi Riverfront Camp',
      region: 'Malakpet',
      node_id: 'CAMP-MUSI',
      lat: 17.372,
      lng: 78.4985,
      severity: 'CRITICAL',
      population: 2450,
      demands: {
        water_liters: 3200,
        trauma_kits: 180,
        food_rations: 2100,
        portable_generators: 12,
      },
      fulfilled: {
        water_liters: 1200,
        trauma_kits: 60,
        food_rations: 700,
        portable_generators: 4,
      },
      notes: 'Critical flood shelter.',
    },
  ],
  nodes: [],
  edges: [],
  dispatches: [
    {
      dispatch_id: 'DSP-TEST-1',
      vehicle_id: 'TRK-01',
      depot_id: 'DEP-SEC',
      depot_name: 'Secunderabad Depot',
      camp_id: 'CAMP-MUSI',
      camp_name: 'Musi Riverfront Camp',
      cargo_weight_kg: 2500,
      primary_route: {
        node_ids: ['DEP-SEC', 'CAMP-MUSI'],
        edge_ids: ['EDGE-LBN-MUSI'],
        coordinates: [
          [17.4695, 78.513],
          [17.372, 78.4985],
        ],
        distance_km: 15.0,
        eta_minutes: 25.0,
        route_risk_score: 8.1,
        uses_flooded_segments: false,
      },
      backup_route: {
        node_ids: ['DEP-SEC', 'JCT-LBN', 'CAMP-MUSI'],
        edge_ids: ['EDGE-LBN-MUSI'],
        coordinates: [
          [17.4695, 78.513],
          [17.372, 78.4985],
        ],
        distance_km: 18.0,
        eta_minutes: 30.0,
        route_risk_score: 6.4,
        uses_flooded_segments: false,
      },
      route_risk_score: 8.1,
      requires_human_approval: true,
      approval_status: 'REQUIRES_HUMAN_APPROVAL',
      alternatives_rejected: ['Direct river link'],
      rationale: 'High risk riverfront dispatch requiring human review.',
    },
  ],
  procurement_orders: [],
  kpis: {
    active_relief_orders: 3,
    avg_delivery_eta_min: 24.5,
    fleet_utilization_pct: 50.0,
    blocked_hazards_avoided: 2,
    swarm_decision_latency_ms: 85,
  },
  event_log: ['System initialized.'],
}

const mockSwarmResponse = {
  swarm_id: 'SWARM-TEST01',
  timestamp: '2026-12-09T12:00:05Z',
  trigger_reason: 'Emergency Disruption: FLASH_FLOOD',
  execution_mode: 'fallback',
  total_latency_ms: 42,
  parallel_stage_ms: 15,
  cache_hit: false,
  negotiation_log: [
    {
      round_number: 1,
      from_agent: 'Coordinator',
      to_agent: 'Inventory',
      issue_summary: 'TRK-05 overloaded',
      resolution_summary: 'Scaled allocation under 3200 kg',
    },
  ],
  agent_traces: [
    {
      step_index: 1,
      agent_name: 'Weather & Hazard Sentinel',
      role: 'Sentinel',
      model_used: 'gemini-2.5-flash',
      execution_mode: 'fallback',
      inspection_mode: 'deterministic_engine_read',
      fallback_reason: 'GEMINI_API_KEY not configured',
      latency_ms: 4,
      tools_called: [],
      engine_reads: ['engine.weather', 'engine.edges'],
      decision_badges: ['Weather 9/10'],
      rationale: 'Flash flood active on Musi basin.',
      structured_output: {},
    },
    {
      step_index: 5,
      agent_name: 'Swarm Coordinator & Dispatcher',
      role: 'Coordinator',
      model_used: 'gemini-2.5-pro',
      execution_mode: 'gemini',
      inspection_mode: 'llm_function_calling',
      fallback_reason: null,
      latency_ms: 25,
      tools_called: ['get_world_operational_summary()'],
      engine_reads: [],
      decision_badges: ['1 Dispatches'],
      rationale: 'Synthesized safe routes.',
      structured_output: { conflicts_resolved: ['[Round 1] Scaled payload'] },
    },
  ],
  dispatches: mockSnapshot.dispatches,
  coordinator_rationale: 'Prioritized CRITICAL camps via safe ORR bypasses.',
  snapshot: mockSnapshot,
}

describe('AegisSwarm Command Center Dashboard', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(apiClient, 'getHealth').mockResolvedValue({
      status: 'healthy',
      gemini_configured: false,
      flash_model: 'gemini-2.5-flash',
      pro_model: 'gemini-2.5-pro',
      weather_source: 'SIMULATED',
      monitor_enabled: true,
    })
    vi.spyOn(apiClient, 'getState').mockResolvedValue({
      snapshot: mockSnapshot,
      last_swarm: mockSwarmResponse,
      monitor: {
        enabled: true,
        running: true,
        interval_seconds: 10,
        last_check_at: '2026-12-09T12:00:00Z',
        last_trigger_reason: null,
        autonomous_events: [],
      },
    })
  })

  it('renders KPI strip, honest trace labels, negotiation timeline, and HITL controls', async () => {
    render(<App />)

    await waitFor(() => {
      expect(screen.getByText('AegisSwarm')).toBeInTheDocument()
    })

    // KPI strip values
    expect(screen.getByText('Active Relief Orders')).toBeInTheDocument()
    expect(screen.getByText('24.5')).toBeInTheDocument()
    expect(screen.getByText('50%')).toBeInTheDocument()
    expect(screen.getByText('85 ms')).toBeInTheDocument()

    // Honest trace & negotiation UI
    expect(screen.getByText('LLM Function Calling')).toBeInTheDocument()
    expect(screen.getByText('get_world_operational_summary()')).toBeInTheDocument()
    expect(screen.getByText('Negotiation & Revision Rounds')).toBeInTheDocument()

    // Verify keyless OpenStreetMap tiles (no API KEY watermarked basemaps)
    const tileLayer = screen.getByTestId('tile-layer')
    expect(tileLayer.getAttribute('data-url')).toBe(
      'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
    )

    // Verify Dispatches tab renders active orders and stays in sync
    fireEvent.click(screen.getByLabelText('Dispatch Governance Tab'))
    expect(screen.getByText(/Route: DEP-SEC -> CAMP-MUSI/)).toBeInTheDocument()
    fireEvent.click(screen.getByLabelText('Swarm Reasoning Trace Tab'))

    // Expand step 1 to verify deterministic engine read display
    fireEvent.click(screen.getByLabelText('Toggle details for Weather & Hazard Sentinel'))
    expect(screen.getByText('Deterministic Engine Read')).toBeInTheDocument()
    expect(screen.getByText('engine.weather')).toBeInTheDocument()

    // High-risk HITL buttons (Approve, Override, Reject)
    const approveSpy = vi
      .spyOn(apiClient, 'approveDispatch')
      .mockResolvedValue({ dispatch: mockSnapshot.dispatches[0], snapshot: mockSnapshot })
    const overrideSpy = vi
      .spyOn(apiClient, 'overrideDispatchRoute')
      .mockResolvedValue({ dispatch: mockSnapshot.dispatches[0], snapshot: mockSnapshot })
    const rejectSpy = vi
      .spyOn(apiClient, 'rejectDispatch')
      .mockResolvedValue({ dispatch: mockSnapshot.dispatches[0], snapshot: mockSnapshot })

    fireEvent.click(screen.getByLabelText('Approve Dispatch for TRK-01'))
    await waitFor(() => expect(approveSpy).toHaveBeenCalledWith('DSP-TEST-1'))

    fireEvent.click(screen.getByLabelText('Override Route for TRK-01'))
    await waitFor(() => expect(overrideSpy).toHaveBeenCalledWith('DSP-TEST-1'))

    fireEvent.click(screen.getByLabelText('Reject Dispatch for TRK-01'))
    await waitFor(() => expect(rejectSpy).toHaveBeenCalledWith('DSP-TEST-1'))
  })

  it('triggers emergency disruption buttons and displays error banner on API failure', async () => {
    const floodSpy = vi
      .spyOn(apiClient, 'triggerDisruption')
      .mockResolvedValue({ ...mockSwarmResponse, snapshot: mockSnapshot })

    render(<App />)
    await waitFor(() => expect(screen.getByText('Trigger Flash Flood')).toBeInTheDocument())

    fireEvent.click(screen.getByLabelText('Trigger Flash Flood'))
    await waitFor(() => expect(floodSpy).toHaveBeenCalledWith('FLASH_FLOOD'))

    // Simulate API failure -> error banner renders
    vi.spyOn(apiClient, 'runSwarmDispatch').mockRejectedValue(new Error('Network down'))
    fireEvent.click(screen.getByLabelText('Run Swarm Cycle'))
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Network down')
    })
  })

  it('passes axe accessibility audit and exposes provenance strip & skeleton states', async () => {
    const { container } = render(<App />)

    // Initial skeleton loading state before data settles
    expect(screen.getByLabelText('Live Operational KPI Strip Loading')).toHaveAttribute(
      'aria-busy',
      'true'
    )

    await waitFor(() => {
      expect(screen.getByText('AegisSwarm')).toBeInTheDocument()
    })

    // Telemetry Provenance status strip clearly communicates simulated vs live layers cleanly
    const provenance = screen.getByRole('region', {
      name: 'Operational Transparency Status Strip',
    })
    expect(provenance).toHaveTextContent('SIMULATED')
    expect(provenance).toHaveTextContent(/Fallback \(No Key\)|Deterministic Solver/)
    expect(provenance).toHaveTextContent('LIVE')

    const audit = await axe.run(container, {
      rules: {
        // jsdom does not implement CSS layout / canvas text metrics for color-contrast calculation
        'color-contrast': { enabled: false },
      },
    })
    expect(audit.violations).toEqual([])
  })

  it('renders MapErrorBoundary fallback when TacticalMap crashes and supports retry', () => {
    const consoleErr = vi.spyOn(console, 'error').mockImplementation(() => {})
    function BrokenMap() {
      throw new Error('Leaflet tile failure')
    }

    render(
      <MapErrorBoundary>
        <BrokenMap />
      </MapErrorBoundary>
    )

    expect(screen.getByRole('alert')).toHaveTextContent('Tactical Map Temporarily Unavailable')
    expect(screen.getByRole('alert')).toHaveTextContent('Leaflet tile failure')
    expect(screen.getByLabelText('Reload Tactical Map')).toBeInTheDocument()
    consoleErr.mockRestore()
  })

  it('escapes HTML entities in Leaflet marker icon strings', () => {
    const escaped = escapeHtml('<img src=x onerror="alert(1)">\'&')
    expect(escaped).toBe('&lt;img src=x onerror=&quot;alert(1)&quot;&gt;&#39;&amp;')
  })

  it('exposes complete WAI-ARIA tabpanel wiring and scenario button accessibility labels', async () => {
    render(<App />)
    await waitFor(() => expect(screen.getByText('AegisSwarm')).toBeInTheDocument())

    const requiredButtons = [
      'Trigger Flash Flood',
      'Simulate Bridge Blockade',
      'Trigger Demand Surge',
      'Reset Simulation',
      'Run Swarm Cycle',
      'Advance fleet telemetry',
    ]
    for (const label of requiredButtons) {
      expect(screen.getByRole('button', { name: label })).toBeInTheDocument()
    }

    const fleetCard = screen.getByLabelText(/Fleet Utilization \(%\): 50%/i)
    expect(fleetCard).toHaveTextContent('1 / 1 active')

    const dispatchesTab = screen.getByRole('tab', { name: 'Dispatch Governance Tab' })
    fireEvent.click(dispatchesTab)
    expect(dispatchesTab).toHaveAttribute('aria-selected', 'true')
    const activePanel = screen.getByRole('tabpanel')
    expect(activePanel).toHaveAttribute('aria-labelledby', 'tab-dispatches')
  })
})
