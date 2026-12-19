import { useState } from 'react';

const DOW = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const pad = (n: number | string) => String(n).padStart(2, '0');

/** Human description of a 5-field cron expression (best effort; falls back to the raw text). */
export function describeCron(expr: string, timezone?: string): string {
  const parts = expr.trim().split(/\s+/);
  if (parts.length !== 5) return 'Invalid cron expression (expected 5 fields)';
  const [min, hour, dom, mon, dow] = parts;
  const tz = timezone ? ` ${timezone}` : '';
  const num = (s: string) => /^\d+$/.test(s);
  if (expr.trim() === '* * * * *') return 'Every minute';
  let m = /^\*\/(\d+)$/.exec(min);
  if (m && hour === '*' && dom === '*' && mon === '*' && dow === '*') return `Every ${m[1]} minutes`;
  m = /^\*\/(\d+)$/.exec(hour);
  if (m && num(min) && dom === '*' && mon === '*' && dow === '*') return `Every ${m[1]} hours at minute ${min}`;
  if (num(min) && hour === '*' && dom === '*' && mon === '*' && dow === '*') return min === '0' ? 'Hourly, on the hour' : `Hourly at minute ${min}`;
  if (num(min) && num(hour) && mon === '*') {
    const at = `${pad(hour)}:${pad(min)}${tz}`;
    if (dom === '*' && dow === '*') return `Daily at ${at}`;
    if (dom === '*' && num(dow)) return `Weekly on ${DOW[Number(dow) % 7]} at ${at}`;
    if (dom === '*' && dow === '1-5') return `Weekdays at ${at}`;
    if (num(dom) && dow === '*') return `Monthly on day ${dom} at ${at}`;
  }
  return `Custom schedule: ${expr.trim()}`;
}

type Mode = 'hourly' | 'daily' | 'weekly' | 'custom';

function parse(value: string): { mode: Mode; hour: number; dow: number } {
  const p = value.trim().split(/\s+/);
  const ok = p.length === 5;
  if (ok && p[0] === '0' && p[1] === '*' && p[2] === '*' && p[3] === '*' && p[4] === '*') return { mode: 'hourly', hour: 0, dow: 1 };
  if (ok && p[0] === '0' && /^\d+$/.test(p[1]) && p[2] === '*' && p[3] === '*' && p[4] === '*') return { mode: 'daily', hour: Number(p[1]), dow: 1 };
  if (ok && p[0] === '0' && /^\d+$/.test(p[1]) && p[2] === '*' && p[3] === '*' && /^[0-6]$/.test(p[4])) return { mode: 'weekly', hour: Number(p[1]), dow: Number(p[4]) };
  return { mode: 'custom', hour: 0, dow: 1 };
}

export interface CronInputProps {
  value: string;
  onChange: (value: string) => void;
  timezone?: string;
}

export function CronInput({ value, onChange, timezone }: CronInputProps) {
  const init = parse(value);
  const [mode, setMode] = useState<Mode>(init.mode);
  const [hour, setHour] = useState(init.hour);
  const [dow, setDow] = useState(init.dow);

  const build = (m: Mode, h: number, d: number): string | null =>
    m === 'hourly' ? '0 * * * *' : m === 'daily' ? `0 ${h} * * *` : m === 'weekly' ? `0 ${h} * * ${d}` : null;
  const apply = (m: Mode, h: number, d: number) => {
    setMode(m);
    setHour(h);
    setDow(d);
    const next = build(m, h, d);
    if (next) onChange(next);
  };

  return (
    <div className="sk-cron">
      <div className="sk-cron-row">
        <select className="sk-input" aria-label="Schedule type" value={mode} onChange={(e) => apply(e.target.value as Mode, hour, dow)}>
          <option value="hourly">Hourly</option>
          <option value="daily">Daily</option>
          <option value="weekly">Weekly</option>
          <option value="custom">Custom</option>
        </select>
        {mode === 'weekly' && (
          <select className="sk-input" aria-label="Day of week" value={dow} onChange={(e) => apply(mode, hour, Number(e.target.value))}>
            {DOW.map((d, i) => (
              <option key={d} value={i}>
                {d}
              </option>
            ))}
          </select>
        )}
        {(mode === 'daily' || mode === 'weekly') && (
          <select className="sk-input" aria-label="Hour" value={hour} onChange={(e) => apply(mode, Number(e.target.value), dow)}>
            {Array.from({ length: 24 }, (_, h) => (
              <option key={h} value={h}>
                {pad(h)}:00
              </option>
            ))}
          </select>
        )}
        <input className="sk-input sk-mono" aria-label="Cron expression" value={value} readOnly={mode !== 'custom'} onChange={(e) => onChange(e.target.value)} />
      </div>
      <div className="sk-muted" data-testid="cron-description">
        {describeCron(value, timezone)}
      </div>
    </div>
  );
}
