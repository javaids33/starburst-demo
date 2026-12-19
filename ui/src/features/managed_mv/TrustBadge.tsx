import { RelativeTime } from '../../shell/components';
import { TRUST_TONE, type Trust } from './lib';

export function TrustBadge({ trust }: { trust: Trust | undefined }) {
  if (!trust) return <span className="sk-badge" data-tone="muted">unknown</span>;
  return (
    <span className="sk-badge" data-tone={TRUST_TONE[trust.verdict]} data-testid="mv-trust" data-verdict={trust.verdict} title={trust.summary}>
      {trust.label}
    </span>
  );
}

/** "06:00 UTC (in 3h 12m)" or "manual only". */
export function NextRefresh({ trust }: { trust: Trust | undefined }) {
  if (!trust) return <span className="sk-muted">-</span>;
  if (!trust.next_refresh_at) return <span className="sk-muted">manual only</span>;
  const src = trust.next_refresh_source;
  return (
    <span title={src ? `${src.type === 'dag' ? `via DAG ${src.dag ?? src.name}` : src.name}: ${src.cron} ${src.timezone}` : undefined}>
      <RelativeTime value={trust.next_refresh_at} />
      {trust.overdue && <span className="sk-badge" data-tone="warn" style={{ marginLeft: 6 }}>overdue</span>}
    </span>
  );
}

/** One-line verdict used in the MV detail header and on catalog table pages. */
export function TrustSummary({ trust }: { trust: Trust }) {
  return (
    <div data-testid="mv-trust-summary" style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
      <TrustBadge trust={trust} />
      <span>{trust.summary}</span>
    </div>
  );
}
