import React from 'react'
import { AlertTriangle, RotateCcw } from 'lucide-react'

export class MapErrorBoundary extends React.Component {
  constructor(props) {
    super(props)
    this.state = { hasError: false, errorMessage: '' }
  }

  static getDerivedStateFromError(error) {
    return {
      hasError: true,
      errorMessage: error?.message || 'Unexpected tactical map failure.',
    }
  }

  componentDidCatch(error, info) {
    if (this.props.onError) {
      this.props.onError(error, info)
    }
  }

  handleRetry = () => {
    this.setState({ hasError: false, errorMessage: '' })
  }

  render() {
    if (this.state.hasError) {
      return (
        <section
          role="alert"
          aria-label="Tactical Map Fallback"
          className="bg-white border border-[#FAD2CF] rounded-xl p-6 h-[380px] sm:h-[520px] lg:h-[640px] flex flex-col items-center justify-center text-center gap-3 shadow-[0_1px_2px_rgba(60,64,67,0.08)]"
        >
          <div className="w-11 h-11 rounded-full bg-[#FCE8E6] text-[#C5221F] flex items-center justify-center">
            <AlertTriangle className="w-5 h-5" aria-hidden="true" />
          </div>
          <div className="space-y-1 max-w-md">
            <h2 className="text-sm font-semibold text-[#202124]">
              Tactical Map Temporarily Unavailable
            </h2>
            <p className="text-xs text-[#5F6368]">
              {this.state.errorMessage} The autonomous logistics swarm and dispatch panel remain
              active.
            </p>
          </div>
          <button
            type="button"
            onClick={this.handleRetry}
            aria-label="Reload Tactical Map"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-[#1A73E8] text-white hover:bg-[#1557B0] transition-colors cursor-pointer"
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            Reload Map
          </button>
        </section>
      )
    }

    return this.props.children
  }
}
