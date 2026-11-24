export interface SSEEventEnvelope {
  event: string;
  data: unknown;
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
  private heartbeatTimer: ReturnType<typeof setTimeout> | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private isDestroyed = false;
  private readonly maxByteLength: number;
  private readonly heartbeatTimeoutMs: number;

  constructor(private config: BoundedSSEConfig) {
    this.maxByteLength = config.maxByteLength ?? 1024 * 1024;
    this.heartbeatTimeoutMs = config.heartbeatTimeoutMs ?? 25000;
  }

  public connect(): void {
    if (this.isDestroyed) return;
    this.cleanupSocketOnly();

    try {
      this.eventSource = new EventSource(this.config.url);

      this.eventSource.onopen = () => {
        this.reconnectAttempts = 0;
        this.config.onConnectionChange?.(true);
        this.resetHeartbeat();
      };

      this.eventSource.onmessage = (e: MessageEvent) => {
        this.resetHeartbeat();
        if (typeof e.data === 'string' && e.data.length > this.maxByteLength) {
          console.warn('BoundedSSE: dropped oversized event frame exceeding byte ceiling');
          return;
        }

        try {
          const parsed = JSON.parse(e.data as string);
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
    this.heartbeatTimer = setTimeout(() => {
      console.warn('BoundedSSE: Heartbeat timeout detected, forcing reconnect.');
      this.connect();
    }, this.heartbeatTimeoutMs);
  }

  private scheduleReconnect(): void {
    if (this.isDestroyed) return;
    this.cleanupSocketOnly();

    const delay = Math.min(
      1000 * Math.pow(1.5, this.reconnectAttempts) + Math.random() * 500,
      30000
    );
    this.reconnectAttempts += 1;
    this.reconnectTimer = setTimeout(() => this.connect(), delay);
  }

  private cleanupSocketOnly(): void {
    if (this.heartbeatTimer) {
      clearTimeout(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.eventSource) {
      this.eventSource.close();
      this.eventSource = null;
    }
  }

  public cleanup(): void {
    this.cleanupSocketOnly();
  }

  public destroy(): void {
    this.isDestroyed = true;
    this.cleanup();
  }
}
