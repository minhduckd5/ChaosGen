/** Session output log for Telemetry tab (legacy OUTPUT pane parity). */

export const TELEMETRY_OUTPUT_LOG_KEY = ['telemetry-output-log'] as const;

export type OutputLogLine = {
  id: string;
  ts: string;
  level: 'info' | 'ok' | 'warn' | 'error';
  message: string;
};

export const MAX_OUTPUT_LINES = 200;

export function appendOutputLine(
  prev: OutputLogLine[] | undefined,
  message: string,
  level: OutputLogLine['level'] = 'info'
): OutputLogLine[] {
  const line: OutputLogLine = {
    id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    ts: new Date().toLocaleTimeString(),
    level,
    message,
  };
  return [line, ...(prev || [])].slice(0, MAX_OUTPUT_LINES);
}
