import type { Tone } from '../../shell/components';

/** Catalog names: lowercase, digits and underscores, starting with a letter (server rule). */
export const NAME_RE = /^[a-z][a-z0-9_]*$/;
/** Value the API returns for secret properties. Never sent back. */
export const MASK = '****';
export const READ_ONLY_CATALOGS = ['system', 'jmx'];

export const EDIT_WARNING = 'Edit = drop + create (brief outage). The catalog is dropped and recreated, so queries against it fail for a short time.';
export const PLAINTEXT_WARNING = 'Credentials are stored in plaintext in the Trino catalog store.';
export const SECRET_REENTER_HINT = 'Secrets are never returned by the API. Re-enter them to keep or change them.';

export interface ConnectorField {
  key: string;
  label: string;
  type: string;
  secret: boolean;
  required: boolean;
  default?: string | number | boolean | null;
}

export type ConnectorTemplate = {
  connector: string;
  label: string;
  fields: ConnectorField[];
};

export type Drift = 'in_sync' | 'unmanaged' | 'missing';

export type CatalogRow = {
  name: string;
  connector?: string | null;
  managed?: boolean;
  drift?: Drift | string;
  desired_state?: 'active' | 'disabled' | string | null;
  current_version?: number | null;
};

export type CatalogVersion = {
  version: number;
  properties: Record<string, unknown>;
  created_by?: string | null;
  created_at?: string | null;
  note?: string | null;
};

export type HistoryEntry = {
  id?: number;
  name?: string;
  action: string;
  version?: number | null;
  outcome: string;
  error?: string | null;
  actor?: string | null;
  ts: string;
};

export type TestResult = {
  ok?: boolean;
  latency_ms?: number | null;
  schemas?: string[];
  error?: string | null;
};

/** Read-only: system and jmx, and anything unmanaged (adopt it first). */
export function isReadOnly(c: Pick<CatalogRow, 'name' | 'managed' | 'drift'>): boolean {
  return READ_ONLY_CATALOGS.includes(c.name) || c.managed === false || c.drift === 'unmanaged';
}

export function canAdopt(c: Pick<CatalogRow, 'name' | 'managed' | 'drift'>): boolean {
  return !READ_ONLY_CATALOGS.includes(c.name) && (c.managed === false || c.drift === 'unmanaged');
}

export function validateName(name: string): string | null {
  if (!name) return 'Catalog name is required';
  if (!NAME_RE.test(name)) return 'Use lowercase letters, digits and _, starting with a letter';
  if (READ_ONLY_CATALOGS.includes(name)) return `"${name}" is a built-in catalog and cannot be managed`;
  return null;
}

export function driftTone(drift: string | null | undefined): Tone {
  if (drift === 'in_sync') return 'success';
  if (drift === 'unmanaged') return 'warn';
  if (drift === 'missing') return 'danger';
  return 'muted';
}

export function outcomeTone(outcome: string): Tone {
  if (outcome === 'ok') return 'success';
  if (outcome === 'failed') return 'danger';
  if (outcome === 'rolled_back') return 'warn';
  return 'muted';
}

export function defaultValues(fields: ConnectorField[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const f of fields) out[f.key] = f.default == null ? '' : String(f.default);
  return out;
}

/**
 * Edit form starting values: non-secret fields from the current properties, secrets always blank
 * (the API never returns them, so they must be re-entered).
 */
export function valuesFromProperties(fields: ConnectorField[], props: Record<string, unknown>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const f of fields) {
    const v = props[f.key];
    out[f.key] = f.secret || v == null || v === MASK ? '' : String(v);
  }
  return out;
}

/**
 * Turn form values into Trino properties. Secret values are sent verbatim (no trimming).
 * `extra` carries existing properties the form does not show, so an edit never drops them.
 * Returns field errors keyed by property key (the empty key '' is not used).
 */
export function buildProperties(
  fields: ConnectorField[],
  values: Record<string, string>,
  extra: Record<string, unknown> = {},
): { properties: Record<string, string>; errors: Record<string, string> } {
  const properties: Record<string, string> = {};
  const errors: Record<string, string> = {};
  const keys = new Set(fields.map((f) => f.key));
  for (const f of fields) {
    const raw = values[f.key] ?? '';
    const v = f.secret ? raw : raw.trim();
    if (!v.trim()) {
      if (f.required) errors[f.key] = f.secret ? 'Enter this secret value' : `${f.label} is required`;
      continue;
    }
    properties[f.key] = v;
  }
  for (const [k, v] of Object.entries(extra)) {
    if (keys.has(k) || v == null) continue;
    if (v === MASK) {
      errors[k] = 'Re-enter this value (the API does not return secrets)';
      continue;
    }
    properties[k] = String(v);
  }
  return { properties, errors };
}

/** Pretty JSON with sorted keys, so two definitions diff line by line. */
export function sortedJson(obj: unknown): string {
  const sort = (v: unknown): unknown => {
    if (Array.isArray(v)) return v.map(sort);
    if (v && typeof v === 'object') {
      return Object.keys(v as Record<string, unknown>)
        .sort()
        .reduce<Record<string, unknown>>((acc, k) => {
          acc[k] = sort((v as Record<string, unknown>)[k]);
          return acc;
        }, {});
    }
    return v;
  };
  return JSON.stringify(sort(obj ?? {}), null, 2);
}

/** The version that is live now: current_version, else the highest version number. */
export function currentVersion(versions: CatalogVersion[], current?: number | null): CatalogVersion | undefined {
  if (current != null) {
    const hit = versions.find((v) => v.version === current);
    if (hit) return hit;
  }
  return versions.reduce<CatalogVersion | undefined>((best, v) => (!best || v.version > best.version ? v : best), undefined);
}

export type CatalogHealth = {
  probe_ok?: boolean | null;
  probe_ts?: string | null;
  latency_ms?: number | null;
  failure_rate?: number | null;
  p95_wall_s?: number | null;
  queries?: number;
  bytes_pulled?: number;
  pushdown_suspect?: boolean;
};

export function probeTone(h?: CatalogHealth): Tone {
  if (!h || h.probe_ok == null) return 'muted';
  return h.probe_ok ? 'success' : 'danger';
}

/** Query history filtered to statements that mention the catalog (the events API has no catalog filter). */
export function historyHref(catalog: string): string {
  return `/insights/queries?since=1h&text=${encodeURIComponent(`${catalog}.`)}`;
}
