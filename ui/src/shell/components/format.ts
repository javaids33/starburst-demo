/** Shared value formatters. All return '-' for null/undefined/NaN. */
const DASH = '-';
const isBad = (n: number | null | undefined): n is null | undefined => n == null || Number.isNaN(n);

/** Seconds -> '123ms', '12.3s', '5m 03s', '2h 05m', '3d 4h'. */
export function fmtDuration(seconds: number | null | undefined): string {
  if (isBad(seconds)) return DASH;
  if (seconds < 0) return `-${fmtDuration(-seconds)}`;
  if (seconds === 0) return '0s';
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`;
  if (seconds < 60) return `${seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)}s`;
  const s = Math.round(seconds);
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}m`;
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`;
}

const BYTE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB', 'PB', 'EB'];
/** Bytes -> '1.5 MB' (base 1024). */
export function fmtBytes(bytes: number | null | undefined): string {
  if (isBad(bytes)) return DASH;
  if (bytes < 0) return `-${fmtBytes(-bytes)}`;
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < BYTE_UNITS.length - 1) {
    v /= 1024;
    i++;
  }
  return `${i === 0 ? v : v >= 100 ? v.toFixed(0) : v.toFixed(1)} ${BYTE_UNITS[i]}`;
}

/** Number with thousands separators; `compact` gives 1.2K / 3.4M. */
export function fmtNumber(n: number | null | undefined, opts: { compact?: boolean; digits?: number } = {}): string {
  if (isBad(n)) return DASH;
  return new Intl.NumberFormat('en-US', {
    notation: opts.compact ? 'compact' : 'standard',
    maximumFractionDigits: opts.digits ?? (opts.compact ? 1 : 2),
  }).format(n);
}

/** USD; small amounts keep more precision. */
export function fmtUsd(n: number | null | undefined): string {
  if (isBad(n)) return DASH;
  const abs = Math.abs(n);
  const digits = abs !== 0 && abs < 0.01 ? 4 : 2;
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: digits, maximumFractionDigits: digits }).format(n);
}

/** 'just now', '5m ago', 'in 2h' for a Date / ISO string / epoch ms. */
export function relativeTime(value: Date | string | number | null | undefined, now: number = Date.now()): string {
  if (value == null || value === '') return DASH;
  const t = value instanceof Date ? value.getTime() : typeof value === 'number' ? value : Date.parse(value);
  if (Number.isNaN(t)) return DASH;
  const diff = Math.round((now - t) / 1000);
  const abs = Math.abs(diff);
  if (abs < 5) return 'just now';
  let text: string;
  if (abs < 60) text = `${abs}s`;
  else if (abs < 3600) text = `${Math.floor(abs / 60)}m`;
  else if (abs < 86400) text = `${Math.floor(abs / 3600)}h`;
  else if (abs < 86400 * 60) text = `${Math.floor(abs / 86400)}d`;
  else text = `${Math.floor(abs / (86400 * 30))}mo`;
  return diff > 0 ? `${text} ago` : `in ${text}`;
}
