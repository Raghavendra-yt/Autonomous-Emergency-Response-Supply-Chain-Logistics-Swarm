import '@testing-library/jest-dom/vitest'
import { vi } from 'vitest'
import React from 'react'

// Provide clean lightweight mock for Leaflet & react-leaflet under jsdom
vi.mock('react-leaflet', () => ({
  MapContainer: ({ children }) =>
    React.createElement('div', { 'data-testid': 'leaflet-map' }, children),
  TileLayer: ({ url }) =>
    React.createElement('div', { 'data-testid': 'tile-layer', 'data-url': url }),
  Polyline: ({ children }) =>
    React.createElement('div', { 'data-testid': 'map-polyline' }, children),
  Marker: ({ children, eventHandlers }) =>
    React.createElement(
      'div',
      {
        'data-testid': 'map-marker',
        onClick: () => eventHandlers?.click?.(),
      },
      children
    ),
  Tooltip: ({ children }) => React.createElement('div', { 'data-testid': 'map-tooltip' }, children),
}))

vi.mock('leaflet', () => ({
  default: {
    divIcon: (opts) => opts,
  },
}))
