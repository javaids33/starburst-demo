import type { ReactNode } from 'react';
import { EmptyState, ErrorState, Spinner } from '../../shell/components';
import { scoreTone } from './lib';

/** Loading / error / empty wrapper shared by every tab. */
export function QState({
  q,
  empty,
  isEmpty,
  children,
}: {
  q: { isLoading: boolean; error: unknown; refetch: () => unknown };
  empty: string;
  isEmpty: boolean;
  children: ReactNode;
}) {
  if (q.isLoading) return <Spinner label="Loading" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (isEmpty) return <EmptyState title={empty} />;
  return <>{children}</>;
}

export function ScoreBadge({ score }: { score: number | null | undefined }) {
  if (score == null) return <span className="sk-badge">n/a</span>;
  return (
    <span className="sk-badge" data-tone={scoreTone(score)} data-testid="score-badge">
      {Math.round(score)}
    </span>
  );
}

export function Gauge({ score }: { score: number }) {
  const tone = scoreTone(score);
  return (
    <div data-testid="gauge" data-tone={tone} style={{ width: 160 }}>
      <div style={{ fontSize: 32, fontWeight: 600, color: `var(--${tone})` }}>{Math.round(score)}</div>
      <div style={{ height: 8, background: 'var(--border)', borderRadius: 4 }}>
        <div style={{ width: `${Math.max(0, Math.min(100, score))}%`, height: 8, borderRadius: 4, background: `var(--${tone})` }} />
      </div>
    </div>
  );
}
