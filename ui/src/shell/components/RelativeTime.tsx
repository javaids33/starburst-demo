import { useEffect, useState } from 'react';
import { relativeTime } from './format';

export interface RelativeTimeProps {
  value: Date | string | number | null | undefined;
  /** re-render interval in ms (default 30s); 0 disables */
  refreshMs?: number;
}

/** '5m ago' with the absolute timestamp in the tooltip. */
export function RelativeTime({ value, refreshMs = 30000 }: RelativeTimeProps) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!refreshMs) return;
    const id = setInterval(() => setNow(Date.now()), refreshMs);
    return () => clearInterval(id);
  }, [refreshMs]);
  const d = value == null || value === '' ? null : new Date(value);
  const valid = d && !Number.isNaN(d.getTime());
  return (
    <time className="sk-reltime" dateTime={valid ? d.toISOString() : undefined} title={valid ? d.toLocaleString() : undefined}>
      {relativeTime(value, now)}
    </time>
  );
}
