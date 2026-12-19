import type { ReactNode } from 'react';

export function PageHeader({ title, subtitle, actions }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="sk-page-header">
      <div>
        <h1>{title}</h1>
        {subtitle != null && <p>{subtitle}</p>}
      </div>
      {actions != null && <div className="sk-page-header-actions">{actions}</div>}
    </header>
  );
}

export type Tone = 'success' | 'danger' | 'warn' | 'info' | 'muted';

const TONES: Record<string, Tone> = {
  FINISHED: 'success', SUCCEEDED: 'success', SUCCESS: 'success', OK: 'success', RESOLVED: 'success', ACTIVE: 'success',
  HEALTHY: 'success', FRESH: 'success', COMPLETED: 'success', ENABLED: 'success', PASSED: 'success',
  FAILED: 'danger', FAILURE: 'danger', ERROR: 'danger', CRITICAL: 'danger', OPEN: 'danger', DOWN: 'danger', TIMED_OUT: 'danger', UNHEALTHY: 'danger',
  WARN: 'warn', WARNING: 'warn', QUEUED: 'warn', PENDING: 'warn', STALE: 'warn', DEGRADED: 'warn', BLOCKED: 'warn', WAITING: 'warn',
  RUNNING: 'info', STARTING: 'info', PLANNING: 'info', DISPATCHING: 'info', ACKNOWLEDGED: 'info', FINISHING: 'info', INFO: 'info',
};

/** Map a query/run/incident state to a theme tone (unknown -> muted). */
export function statusTone(state: string | null | undefined): Tone {
  return TONES[(state ?? '').toUpperCase().replace(/[\s-]+/g, '_')] ?? 'muted';
}

export function StatusBadge({ state }: { state: string | null | undefined }) {
  return (
    <span className="sk-badge" data-tone={statusTone(state)} data-state={state ?? ''}>
      {state ?? 'UNKNOWN'}
    </span>
  );
}

export interface StatTileProps {
  label: string;
  value: ReactNode;
  /** e.g. '+12%' or 12.5 (numbers are shown with sign and %). Positive = good unless `invertDelta`. */
  delta?: number | string;
  invertDelta?: boolean;
  href?: string;
}

export function StatTile({ label, value, delta, invertDelta, href }: StatTileProps) {
  let tone: string | undefined;
  let deltaText: string | undefined;
  if (typeof delta === 'number') {
    deltaText = `${delta > 0 ? '+' : ''}${delta}%`;
    if (delta !== 0) tone = (delta > 0) !== !!invertDelta ? 'success' : 'danger';
  } else if (delta != null) {
    deltaText = delta;
  }
  const body = (
    <>
      <div className="sk-tile-label">{label}</div>
      <div className="sk-tile-value">
        {value}
        {deltaText != null && (
          <span className="sk-tile-delta" data-tone={tone}>
            {deltaText}
          </span>
        )}
      </div>
    </>
  );
  return href ? (
    <a className="sk-tile" href={href}>
      {body}
    </a>
  ) : (
    <div className="sk-tile">{body}</div>
  );
}

export function KeyValueList({ items }: { items: { label: ReactNode; value: ReactNode }[] }) {
  return (
    <dl className="sk-kv">
      {items.map((it, i) => (
        <div key={i} style={{ display: 'contents' }}>
          <dt>{it.label}</dt>
          <dd>{it.value ?? '-'}</dd>
        </div>
      ))}
    </dl>
  );
}

export function EmptyState({ title = 'Nothing here yet', description, action }: { title?: ReactNode; description?: ReactNode; action?: ReactNode }) {
  return (
    <div className="sk-empty">
      <h3>{title}</h3>
      {description != null && <div>{description}</div>}
      {action != null && <div style={{ marginTop: 8 }}>{action}</div>}
    </div>
  );
}

export function Spinner({ label }: { label?: string }) {
  return (
    <span role="status" aria-label={label ?? 'Loading'}>
      <span className="sk-spinner" />
      {label && <span className="sk-muted" style={{ marginLeft: 6 }}>{label}</span>}
    </span>
  );
}

export function errorMessage(error: unknown): string {
  if (error == null) return 'Unknown error';
  if (typeof error === 'string') return error;
  if (error instanceof Error) return error.message;
  const m = (error as { message?: unknown }).message;
  return typeof m === 'string' ? m : JSON.stringify(error);
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const status = (error as { status?: unknown } | null)?.status;
  return (
    <div className="sk-error" role="alert">
      <h3>{typeof status === 'number' ? `Error ${status}` : 'Something went wrong'}</h3>
      <pre>{errorMessage(error)}</pre>
      {onRetry && (
        <button type="button" className="sk-btn" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}
