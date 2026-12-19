import type { ObjectMeta } from './lib';

const HEAT_TITLE: Record<string, string> = {
  hot: 'Hot: heavily read in the last 7 days',
  warm: 'Warm: regularly read in the last 30 days',
  cool: 'Cool: read within the last month',
  cold: 'Cold: not read recently',
  dormant: 'Dormant: not read for a long time',
};

type Tags = Pick<ObjectMeta, 'certified' | 'tier' | 'pii'> & Partial<Pick<ObjectMeta, 'domain' | 'heat'>>;

/** Certified / tier / PII (and optionally domain and heat) as compact chips. Renders nothing when there is nothing to show. */
export function TagChips({ m, compact = false }: { m: Tags; compact?: boolean }) {
  return (
    <span className="ce-chips">
      {m.certified && (
        <span className="ce-chip ce-chip-ok" title="Certified">
          {compact ? '✓' : '✓ certified'}
        </span>
      )}
      {m.tier && (
        <span className="ce-chip ce-chip-info" title={`Tier: ${m.tier}`}>
          {compact ? m.tier : `tier ${m.tier}`}
        </span>
      )}
      {m.pii && (
        <span className="ce-chip ce-chip-danger" title="Contains PII">
          PII
        </span>
      )}
      {!compact && m.domain && (
        <span className="ce-chip" title={`Domain: ${m.domain}`}>
          {m.domain}
        </span>
      )}
      {m.heat && (
        <span className={`ce-chip ce-heat-${m.heat}`} title={HEAT_TITLE[m.heat] ?? m.heat}>
          {m.heat}
        </span>
      )}
    </span>
  );
}
