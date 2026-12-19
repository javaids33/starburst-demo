import { lagTone, podStatusTone } from './lib';

/** Pod status (online / stale / offline) as a themed badge. */
export function PodStatusBadge({ status }: { status: string | null | undefined }) {
  const label = status ?? 'unknown';
  return (
    <span className="sk-badge" data-tone={podStatusTone(status)} data-state={label}>
      {label}
    </span>
  );
}

/** Freshness state (fresh / lagging / stale / unknown) as a themed badge. */
export function LagBadge({ state }: { state: string | null | undefined }) {
  const label = state ?? 'no data';
  return (
    <span className="sk-badge" data-tone={lagTone(state)} data-state={label}>
      {label}
    </span>
  );
}
