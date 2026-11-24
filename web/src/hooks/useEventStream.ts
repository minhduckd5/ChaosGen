import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { FsmState } from '../types';
import { BoundedSSEClient } from '../lib/sseClient';
import { SYNTHETIC_DEMO } from '../demo/syntheticDemo';

export interface StreamItem {
  id: string;
  timestamp: string;
  type: string;
  state?: FsmState;
  run_id?: string;
  outcome?: string;
  raw?: unknown;
}

const MAX_BUFFER_LINES = 50;

/** Stage 4 honesty: LIVE | RECONNECTING (auto-retry) | DISCONNECTED */
export type SseConnectionStatus = 'LIVE' | 'RECONNECTING' | 'DISCONNECTED';

export function useEventStream() {
  const [connected, setConnected] = useState(false);
  const [sseStatus, setSseStatus] = useState<SseConnectionStatus>('RECONNECTING');
  const [events, setEvents] = useState<StreamItem[]>([]);
  const queryClient = useQueryClient();
  const clientRef = useRef<BoundedSSEClient | null>(null);

  useEffect(() => {
    if (SYNTHETIC_DEMO) { setSseStatus('DISCONNECTED'); return; }
    const client = new BoundedSSEClient({
      url: '/v1/events/stream',
      maxBufferLines: MAX_BUFFER_LINES,
      maxByteLength: 1024 * 1024,
      heartbeatTimeoutMs: 25000,
      // MODIFIED: Stage 4 — expose reconnecting for honesty rehearsal
      onConnectionChange: (isConnected) => {
        setConnected(isConnected);
        setSseStatus(isConnected ? 'LIVE' : 'RECONNECTING');
      },
      onEvent: (envelope) => {
        const data = envelope.data as {
          type?: string;
          state?: FsmState;
          run_id?: string;
          outcome?: string;
        };
        if (data.type === 'ping') return;

        const item: StreamItem = {
          id: Math.random().toString(36).substring(2, 9),
          timestamp: new Date().toLocaleTimeString(),
          type: data.type || 'message',
          state: data.state,
          run_id: data.run_id,
          outcome: data.outcome,
          raw: data,
        };

        setEvents((prev) => [item, ...prev.slice(0, MAX_BUFFER_LINES - 1)]);

        if (data.type === 'state_change' || data.type === 'connected') {
          queryClient.invalidateQueries({ queryKey: ['status'] });
          queryClient.invalidateQueries({ queryKey: ['pending'] });
          queryClient.invalidateQueries({ queryKey: ['history'] });
          queryClient.invalidateQueries({ queryKey: ['audit'] });
        }
      },
      onError: () => {
        setConnected(false);
        setSseStatus('RECONNECTING');
      },
    });

    clientRef.current = client;
    client.connect();

    // MODIFIED: Stage 4 — browser offline/online must surface RECONNECTING (setOffline path)
    const onOffline = () => {
      setConnected(false);
      setSseStatus('RECONNECTING');
      client.cleanup();
    };
    const onOnline = () => {
      setSseStatus('RECONNECTING');
      client.connect();
    };
    window.addEventListener('offline', onOffline);
    window.addEventListener('online', onOnline);

    return () => {
      window.removeEventListener('offline', onOffline);
      window.removeEventListener('online', onOnline);
      client.destroy();
      clientRef.current = null;
      setSseStatus('DISCONNECTED');
    };
  }, [queryClient]);

  const clearEvents = () => setEvents([]);

  return { connected, sseStatus, events, clearEvents };
}
