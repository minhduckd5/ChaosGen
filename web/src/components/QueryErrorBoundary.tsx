import { Component, ErrorInfo, ReactNode } from 'react';
import { QueryErrorResetBoundary } from '@tanstack/react-query';

interface Props {
  children: ReactNode;
  resetKey: string;
}

interface State {
  hasError: boolean;
  error: Error | null;
}

export class QueryErrorBoundary extends Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    console.error('QueryErrorBoundary caught unhandled error:', error, errorInfo);
  }

  componentDidUpdate(prevProps: Props) {
    if (prevProps.resetKey !== this.props.resetKey && this.state.hasError) {
      this.setState({ hasError: false, error: null });
    }
  }

  render() {
    if (this.state.hasError) {
      return (
        <QueryErrorResetBoundary>
          {({ reset }) => (
            <div className="p-6 m-4 bg-red-950/40 border border-red-800 rounded-lg text-red-200">
              <h2 className="text-lg font-bold flex items-center gap-2">
                <span className="w-2.5 h-2.5 rounded-full bg-red-500 animate-pulse" />
                Workstation Route Exception
              </h2>
              <p className="mt-2 text-sm text-red-300 font-mono">
                {this.state.error?.message || 'An unexpected rendering error occurred.'}
              </p>
              <button
                type="button"
                onClick={() => {
                  reset();
                  this.setState({ hasError: false, error: null });
                }}
                className="mt-4 px-4 py-2 bg-red-800 hover:bg-red-700 text-white rounded text-sm font-semibold transition-colors"
              >
                Reset Page State
              </button>
            </div>
          )}
        </QueryErrorResetBoundary>
      );
    }
    return this.props.children;
  }
}
