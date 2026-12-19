import type { StatusNode } from './api';

const GLYPH: Record<StatusNode['icon'], string> = {
  ok: '\u2714', running: '\u25B6', pending: '\u25CB', failed: '\u2716', held: '\u23F8', skipped: '\u21B7', idle: '\u00B7',
};
const TONE: Record<StatusNode['icon'], string> = {
  ok: 'success', running: 'info', pending: 'muted', failed: 'danger', held: 'warn', skipped: 'muted', idle: 'muted',
};

function freshness(n: StatusNode): string {
  if (n.stale == null && !n.last_refreshed_at) return '';
  const when = n.last_refreshed_at ? `refreshed ${new Date(n.last_refreshed_at).toLocaleString()}` : 'never refreshed';
  return `${n.stale ? 'stale' : 'fresh'} · ${when}`;
}

/** Depth of each node below the target (target = 0), following parent links. */
export function depths(nodes: StatusNode[]): Record<string, number> {
  const by = new Map(nodes.map((n) => [n.mv, n]));
  const out: Record<string, number> = {};
  const visit = (k: string, d: number) => {
    if (out[k] !== undefined && out[k] >= d) return;
    out[k] = d;
    for (const p of by.get(k)?.parents ?? []) visit(p, d + 1);
  };
  for (const n of nodes) if (n.is_target) visit(n.mv, 0);
  return out;
}

/** Upstream tree: target first, its upstream MVs indented below with a status icon each. */
export function StatusTree({ nodes, highlight }: { nodes: StatusNode[]; highlight?: string }) {
  const d = depths(nodes);
  const sorted = [...nodes].sort((a, b) => (d[a.mv] ?? 0) - (d[b.mv] ?? 0) || a.mv.localeCompare(b.mv));
  return (
    <ul className="sk-list" data-testid="mvg-tree" style={{ listStyle: 'none', margin: 0, padding: 0 }}>
      {sorted.map((n) => (
        <li key={n.mv} style={{ paddingLeft: (d[n.mv] ?? 0) * 18, display: 'flex', gap: 8, alignItems: 'center' }}>
          <span className="sk-badge" data-tone={TONE[n.icon]} data-icon={n.icon} aria-label={n.icon} title={n.state ?? 'no run yet'}>
            {GLYPH[n.icon]}
          </span>
          <span style={n.mv === highlight ? { fontWeight: 600 } : undefined}>{n.mv}</span>
          {n.is_target && <span className="sk-muted">target</span>}
          {freshness(n) && <span className="sk-muted" data-testid="mvg-fresh">{freshness(n)}</span>}
          {n.last_refresh_state === 'failed' && (
            <span className="sk-badge" data-tone="danger" title={n.last_refresh_error ?? undefined}>last refresh failed</span>
          )}
        </li>
      ))}
    </ul>
  );
}
