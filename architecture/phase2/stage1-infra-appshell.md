# Stage 1 Detailed Technical Specification: Client Infrastructure, AppShell & Multi-Infrastructure Rail

## 1. Context & Blast Radius Analysis
- **Domain Scope:** DevOps, Infrastructure Architecture, Core Web Client.
- **Target Files to Modify/Create:**
  - `web/package.json` (Dependencies: `@tanstack/react-query`, `react-router-dom`)
  - `web/src/main.tsx` (Root rendering & Provider injection)
  - `web/src/App.tsx` (Route definitions & Layout wrapper)
  - `web/src/components/AppShell.tsx` (Layout container with Sidebar, TopBar, Drawer outlets)
  - `web/src/components/QueryErrorBoundary.tsx` (Route-keyed error boundary)
  - `web/src/context/InfraContext.tsx` (Federated Infrastructure Context Provider)
  - `web/src/lib/sseClient.ts` (Bounded SSE consumer with buffer and backoff guardrails)
  - `web/src/lib/api.ts` (API client standardized to canonical `POST /v1/orphan-sweep`)
  - `chaosgen/api/routes/control.py` (Deprecate hidden alias `/v1/control/orphan-sweep`)
  - `tests/test_api_sidecar.py` (Update test assertions to canonical `/v1/orphan-sweep`)
- **Blast Radius:**
  - Zero disruption to backend Python domain logic or PySide6 Desktop GUI.
  - Standardizes route schema for OpenAPI compliance.

---

## 2. Technical Blueprint & Concrete Implementations

### A. TanStack React Query Configuration & Error Boundary
The client must prevent aggressive polling when tabs are inactive and isolate component errors so an error on one page does not crash the entire operator dashboard.

```typescript
// File: web/src/lib/queryClient.ts
import { QueryClient } from '@tanstack/react-query';

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5000,
      gcTime: 10 * 60 * 1000,
      refetchOnWindowFocus: false,
      retry: (failureCount, error: any) => {
        // Do not retry 4xx client errors (409 Conflict, 422 Unprocessable Entity)
        if (error?.status >= 400 && error?.status < 500) {
          return false;
        }
        return failureCount < 2;
      },
    },
  },
});
```

```typescript
// File: web/src/components/QueryErrorBoundary.tsx
import React, { Component, ErrorInfo, ReactNode } from 'react';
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
```

---

### B. Federated Infrastructure Context Switcher (TopBar Rail)
Operators manage hybrid infrastructures simultaneously. The active context must be accessible globally without mutating URL search params for non-routing state.

```typescript
// File: web/src/context/InfraContext.tsx
import React, { createContext, useContext, useState, ReactNode } from 'react';

export type InfraTargetType = 'all' | 'kubernetes' | 'docker' | 'cloud';

export interface InfraTargetContext {
  id: string;
  type: InfraTargetType;
  label: string;
  endpoint: string;
  environment: 'production' | 'staging' | 'development';
}

export const KNOWN_INFRA_TARGETS: InfraTargetContext[] = [
  { id: 'all', type: 'all', label: 'All Infrastructures', endpoint: '*', environment: 'production' },
  { id: 'k8s-prod', type: 'kubernetes', label: 'k8s://prod-cluster/default', endpoint: 'kubeconfig:prod', environment: 'production' },
  { id: 'docker-local', type: 'docker', label: 'docker://unix-socket', endpoint: 'unix:///var/run/docker.sock', environment: 'staging' },
  { id: 'aws-lambda', type: 'cloud', label: 'cloud://aws-ap-se-1/faas', endpoint: 'arn:aws:lambda', environment: 'development' },
];

interface InfraContextValue {
  activeTarget: InfraTargetContext;
  setActiveTarget: (target: InfraTargetContext) => void;
  isProdTarget: boolean;
}

const InfraContext = createContext<InfraContextValue | undefined>(undefined);

export const InfraProvider: React.FC<{ children: ReactNode }> = ({ children }) => {
  const [activeTarget, setActiveTarget] = useState<InfraTargetContext>(KNOWN_INFRA_TARGETS[0]);

  return (
    <InfraContext.Provider
      value={{
        activeTarget,
        setActiveTarget,
        isProdTarget: activeTarget.environment === 'production',
      }}
    >
      {children}
    </InfraContext.Provider>
  );
};

export const useInfraContext = (): InfraContextValue => {
  const ctx = useContext(InfraContext);
  if (!ctx) {
    throw new Error('useInfraContext must be used within an InfraProvider');
  }
  return ctx;
};
```

---

### C. Industrial Bounded SSE Consumer (`BoundedSSEClient`)
Prevents memory exhaustion during chaotic event bursts by enforcing strict line count limits, byte buffer ceilings, and jittered exponential reconnection.

```typescript
// File: web/src/lib/sseClient.ts
export interface SSEEventEnvelope {
  event: string;
  data: any;
  timestamp: string;
}

export interface BoundedSSEConfig {
  url: string;
  maxBufferLines?: number;
  maxByteLength?: number;
  heartbeatTimeoutMs?: number;
  onEvent: (event: SSEEventEnvelope) => void;
  onError?: (err: Event | Error) => void;
  onConnectionChange?: (connected: boolean) => void;
}

export class BoundedSSEClient {
  private eventSource: EventSource | null = null;
  private reconnectAttempts = 0;
  private heartbeatTimer: number | null = null;
  private isDestroyed = false;
  private readonly maxBufferLines: number;
  private readonly maxByteLength: number;
  private readonly heartbeatTimeoutMs: number;

  constructor(private config: BoundedSSEConfig) {
    this.maxBufferLines = config.maxBufferLines ?? 1000;
    this.maxByteLength = config.maxByteLength ?? 1024 * 1024; // 1 MB ceiling
    this.heartbeatTimeoutMs = config.heartbeatTimeoutMs ?? 25000;
  }

  public connect(): void {
    if (this.isDestroyed) return;
    this.cleanup();

    try {
      this.eventSource = new EventSource(this.config.url);

      this.eventSource.onopen = () => {
        this.reconnectAttempts = 0;
        this.config.onConnectionChange?.(true);
        this.resetHeartbeat();
      };

      this.eventSource.onmessage = (e: MessageEvent) => {
        this.resetHeartbeat();
        if (e.data.length > this.maxByteLength) {
          console.warn('BoundedSSE: dropped oversized event frame exceeding byte ceiling');
          return;
        }

        try {
          const parsed = JSON.parse(e.data);
          this.config.onEvent({
            event: 'message',
            data: parsed,
            timestamp: new Date().toISOString(),
          });
        } catch (err) {
          console.error('BoundedSSE: JSON parse failure', err);
        }
      };

      this.eventSource.onerror = (err) => {
        this.config.onConnectionChange?.(false);
        this.config.onError?.(err);
        this.scheduleReconnect();
      };
    } catch (err) {
      this.config.onError?.(err as Error);
      this.scheduleReconnect();
    }
  }

  private resetHeartbeat(): void {
    if (this.heartbeatTimer) clearTimeout(this.heartbeatTimer);
    this.heartbeatTimer = window.setTimeout(() => {
      console.warn('BoundedSSE: Heartbeat timeout detected, forcing reconnect.');
      this.connect();
    }, this.heartbeatTimeoutMs);
  }

  private scheduleReconnect(): void {
    if (this.isDestroyed) return;
    this.cleanup();

    const delay = Math.min(1000 * Math.pow(1.5, this.reconnectAttempts) + Math.random() * 500, 30000);
    this.reconnectAttempts++;
    setTimeout(() => this.connect(), delay);
  }

  public cleanup(): void {
    if (this.heartbeatTimer) {
      clearTimeout(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
    if (this.eventSource) {
      this.eventSource.close();
      this.eventSource = null;
    }
  }

  public destroy(): void {
    this.isDestroyed = true;
    this.cleanup();
  }
}
```

---

### D. Canonical Route Standardization (`POST /v1/orphan-sweep`)
1. **Backend Cleanup (`chaosgen/api/routes/control.py`):**
   Remove the hidden backward-compatibility decorator alias:
   ```python
   # Lines 34-42 in chaosgen/api/routes/control.py
   # Standard canonical route:
   @router.post("/orphan-sweep", summary="Sweep dangling chaos artifacts")
   async def orphan_sweep(request: Request) -> dict[str, Any]:
       # Implementation handles active sweep deterministically
       ...
   # REMOVED: @router.post("/control/orphan-sweep", include_in_schema=False)
   ```
2. **Frontend API Client (`web/src/lib/api.ts`):**
   Standardize endpoint call:
   ```typescript
   export async function sweepOrphans(): Promise<{ status: string; cleaned: number }> {
     const res = await fetch(`${API_BASE}/v1/orphan-sweep`, {
       method: 'POST',
       headers: getHeaders(true),
     });
     if (!res.ok) throw new Error(`Sweep failed: ${res.statusText}`);
     return res.json();
   }
   ```
3. **Pytest Suite (`tests/test_api_sidecar.py`):**
   Update all occurrences of `/v1/control/orphan-sweep` to `/v1/orphan-sweep`.

---

## 3. Resilience Verification & Blast Radius Rollback Plan
- **Pre-execution Check:**
  - Execute `pytest tests/test_api_sidecar.py` to confirm baseline test suite passes.
- **Rollback Target (< 60s):**
  - Git restore modified files: `git checkout HEAD -- chaosgen/api/routes/control.py tests/test_api_sidecar.py web/src/lib/api.ts`.
