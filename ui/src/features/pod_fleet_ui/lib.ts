import type { Tone } from '../../shell/components';

/** Refresh interval for the fleet table and the drawer (ms). */
export const REFRESH_MS = 10_000;

/** GET /api/v1/pod_registry (list) item. */
export type PodSummary = {
  pod_id: string;
  tenant: string;
  name: string;
  version: string | null;
  endpoint: string | null;
  owner: string | null;
  heartbeat_interval_s: number;
  registered_at: string | null;
  last_heartbeat: string | null;
  status: string;
  table_count?: number;
};

/** One served table of a pod (GET /api/v1/pod_registry/{pod_id} -> tables[]). */
export type PodTableState = {
  schema: string;
  table: string;
  alias: string | null;
  row_filter: string | null;
  policy_version: string | null;
  served_snapshot_id: number | null;
  loaded_rows: number | null;
  loaded_at: string | null;
};

export type PodDetail = PodSummary & { tables: PodTableState[] };

/** GET /api/v1/pod_freshness/current and /history item. */
export type FreshnessSample = {
  pod_id: string;
  schema: string;
  table: string;
  head_snapshot_id: number | null;
  served_snapshot_id: number | null;
  lag_snapshots: number | null;
  lag_seconds: number | null;
  state: string;
  sampled_at: string;
};

export type ListResult<T> = { items: T[]; total: number };

/** One row of the fleet table (flat, so DataTable can sort it). */
export type FleetRow = {
  pod_id: string;
  name: string;
  tenant: string;
  version: string | null;
  status: string;
  last_heartbeat: string | null;
  tables: number;
  lag_state: string | null;
  lag_snapshots: number | null;
  lag_seconds: number | null;
};

/** One served table of a pod in the drawer, served vs head (flat for DataTable). */
export type AliasRow = {
  fqn: string;
  alias: string;
  served_snapshot_id: number | null;
  head_snapshot_id: number | null;
  lag_snapshots: number | null;
  lag_seconds: number | null;
  state: string;
  loaded_rows: number | null;
  row_filter: string | null;
  policy_version: string | null;
};

const LAG_RANK: Record<string, number> = { fresh: 0, unknown: 1, lagging: 2, stale: 3 };

/** Higher is worse. Unrecognised states count as unknown. */
export function lagRank(state: string | null | undefined): number {
  return LAG_RANK[state ?? ''] ?? LAG_RANK.unknown;
}

/** Badge tone for a pod status (online / stale / offline). */
export function podStatusTone(status: string | null | undefined): Tone {
  switch (status) {
    case 'online':
      return 'success';
    case 'stale':
      return 'warn';
    case 'offline':
      return 'danger';
    default:
      return 'muted';
  }
}

/** Badge tone for a freshness state (fresh / lagging / stale / unknown). */
export function lagTone(state: string | null | undefined): Tone {
  switch (state) {
    case 'fresh':
      return 'success';
    case 'lagging':
      return 'warn';
    case 'stale':
      return 'danger';
    default:
      return 'muted';
  }
}

/** The worst sample: highest state rank, then largest lag_seconds, then largest lag_snapshots. */
export function worstSample(items: FreshnessSample[]): FreshnessSample | undefined {
  let worst: FreshnessSample | undefined;
  for (const it of items) {
    if (!worst || compareLag(it, worst) > 0) worst = it;
  }
  return worst;
}

function compareLag(a: FreshnessSample, b: FreshnessSample): number {
  const r = lagRank(a.state) - lagRank(b.state);
  if (r !== 0) return r;
  const s = (a.lag_seconds ?? -1) - (b.lag_seconds ?? -1);
  if (s !== 0) return s;
  return (a.lag_snapshots ?? -1) - (b.lag_snapshots ?? -1);
}

/** Joins the pod list with the latest freshness samples: one row per pod. */
export function fleetRows(pods: PodSummary[], samples: FreshnessSample[]): FleetRow[] {
  const byPod = new Map<string, FreshnessSample[]>();
  for (const s of samples) {
    const list = byPod.get(s.pod_id);
    if (list) list.push(s);
    else byPod.set(s.pod_id, [s]);
  }
  return pods.map((p) => {
    const mine = byPod.get(p.pod_id) ?? [];
    const worst = worstSample(mine);
    return {
      pod_id: p.pod_id,
      name: p.name,
      tenant: p.tenant,
      version: p.version,
      status: p.status,
      last_heartbeat: p.last_heartbeat,
      tables: p.table_count ?? mine.length,
      lag_state: worst?.state ?? null,
      lag_snapshots: worst?.lag_snapshots ?? null,
      lag_seconds: worst?.lag_seconds ?? null,
    };
  });
}

export function tableFqn(schema: string, table: string): string {
  return `${schema}.${table}`;
}

/** Per served table: registry's served snapshot vs the head seen by the freshness worker. */
export function aliasRows(tables: PodTableState[], samples: FreshnessSample[]): AliasRow[] {
  const byFqn = new Map<string, FreshnessSample>();
  for (const s of samples) byFqn.set(tableFqn(s.schema, s.table), s);
  return tables.map((t) => {
    const fqn = tableFqn(t.schema, t.table);
    const sample = byFqn.get(fqn);
    return {
      fqn,
      alias: t.alias ?? fqn,
      served_snapshot_id: t.served_snapshot_id ?? sample?.served_snapshot_id ?? null,
      head_snapshot_id: sample?.head_snapshot_id ?? null,
      lag_snapshots: sample?.lag_snapshots ?? null,
      lag_seconds: sample?.lag_seconds ?? null,
      state: sample?.state ?? 'unknown',
      loaded_rows: t.loaded_rows,
      row_filter: t.row_filter,
      policy_version: t.policy_version,
    };
  });
}

/** Points for the lag chart: x is a short clock label, lag_seconds may be null (gap). */
export function lagChartData(history: FreshnessSample[]): Record<string, unknown>[] {
  return history.map((s) => ({
    t: new Date(s.sampled_at).toLocaleTimeString(),
    lag_seconds: s.lag_seconds,
    lag_snapshots: s.lag_snapshots,
  }));
}

/** Human label for the worst lag cell. */
export function lagLabel(state: string | null, snapshots: number | null, seconds: number | null): string {
  if (state == null) return '-';
  if (state === 'unknown') return 'unknown';
  if (state === 'fresh') return 'fresh';
  const snaps = snapshots == null ? '?' : String(snapshots);
  const secs = seconds == null ? '?' : `${Math.round(seconds)}s`;
  return `${snaps} snap / ${secs}`;
}
