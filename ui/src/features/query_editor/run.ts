/** Query execution against /api/v1/query with early queryId (for Cancel) and paging. */
import { api } from '../../shell/api';
import { collectSessionProperties } from '../../shell/extensions';
import { getEnv, type Column, type SqlError } from '../../shell/trino';

export const SOURCE = 'starkey-editor';
export const CLIENT_TAGS = ['starkey', 'feature:query_editor'];
export const PAGE = 1000;

interface QueryResponse {
  query_id: string;
  state: string;
  columns?: Column[];
  rows?: unknown[][];
  next_token?: string | null;
  stats?: { elapsed_ms?: number; rows?: number };
  error?: SqlError | null;
}

export interface RunSnapshot {
  status: 'running' | 'done' | 'error' | 'cancelled';
  queryId?: string;
  state?: string;
  sql: string;
  /** offset of the statement within the editor text (for error markers) */
  stmtStart: number;
  columns: Column[];
  rows: unknown[][];
  nextToken: string | null;
  error: SqlError | null;
  startedAt: number;
  elapsedMs: number;
  loadingMore?: boolean;
}

export interface RunOpts {
  catalog?: string;
  schema?: string;
  stmtStart?: number;
}

export interface RunHandle {
  cancel(): Promise<void>;
  /** resolves with the final snapshot of the first page (or error) */
  done: Promise<RunSnapshot>;
  loadMore(): Promise<void>;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export function startRun(sql: string, opts: RunOpts, onUpdate: (s: RunSnapshot) => void): RunHandle {
  let cancelled = false;
  let snap: RunSnapshot = {
    status: 'running',
    sql,
    stmtStart: opts.stmtStart ?? 0,
    columns: [],
    rows: [],
    nextToken: null,
    error: null,
    startedAt: Date.now(),
    elapsedMs: 0,
  };
  const emit = (patch: Partial<RunSnapshot>) => {
    snap = { ...snap, ...patch, elapsedMs: Date.now() - snap.startedAt };
    onUpdate(snap);
  };
  const absorb = (r: QueryResponse) => {
    const columns = snap.columns.length ? snap.columns : (r.columns ?? []);
    emit({
      queryId: r.query_id || snap.queryId,
      state: r.state,
      columns,
      rows: snap.rows.concat(r.rows ?? []),
      nextToken: r.next_token ?? null,
      error: r.error ?? null,
    });
  };
  const finish = (): RunSnapshot => {
    const status = cancelled ? 'cancelled' : snap.error ? 'error' : 'done';
    emit({ status, loadingMore: false, ...(cancelled ? { error: null } : {}) });
    return snap;
  };

  const fetchPage = async (): Promise<QueryResponse> =>
    api.get<QueryResponse>(`/query/${encodeURIComponent(snap.queryId ?? '')}/results`, {
      token: snap.nextToken ?? '',
      max_rows: PAGE,
    });

  const done = (async () => {
    const body: Record<string, unknown> = { sql, max_rows: PAGE, source: SOURCE, client_tags: CLIENT_TAGS };
    if (opts.catalog) body.catalog = opts.catalog;
    if (opts.schema) body.schema = opts.schema;
    const env = getEnv();
    if (env) body.env = env;
    const session = collectSessionProperties();
    if (Object.keys(session).length) body.session = session;
    try {
      absorb(await api.post<QueryResponse>('/query', body));
      // the first response can be empty while Trino is still running: keep polling until rows or the end
      while (!cancelled && snap.nextToken && !snap.error && snap.rows.length === 0) {
        await sleep(250);
        if (cancelled) break;
        absorb(await fetchPage());
      }
    } catch (e) {
      if (!cancelled) emit({ error: { message: e instanceof Error ? e.message : String(e) } });
    }
    return finish();
  })();

  return {
    done,
    async cancel() {
      cancelled = true;
      try {
        if (snap.queryId) await api.del(`/query/${encodeURIComponent(snap.queryId)}`);
      } catch {
        /* already finished */
      }
      emit({ status: 'cancelled', error: null, nextToken: null });
    },
    async loadMore() {
      if (!snap.nextToken || snap.loadingMore || cancelled) return;
      emit({ loadingMore: true });
      try {
        absorb(await fetchPage());
      } catch (e) {
        emit({ error: { message: e instanceof Error ? e.message : String(e) } });
      }
      emit({ loadingMore: false, status: snap.error ? 'error' : 'done' });
    },
  };
}

export function cellText(v: unknown): string {
  if (v === null || v === undefined) return 'NULL';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}
