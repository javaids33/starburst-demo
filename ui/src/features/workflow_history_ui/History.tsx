import { lazy, Suspense, useMemo, useState } from 'react';
import { ApiError, isNotInstalled } from '../../shell/api';
import { EmptyState, ErrorState, RelativeTime, Spinner, errorMessage } from '../../shell/components';
import {
  useIcebergStatus,
  useRestoreVersion,
  useWorkflowHistory,
  type WorkflowVersion,
} from './api';
import { diffStats, extractSql, lineDiff, stableJson, type DiffOp } from './diff';

// Monaco is heavy: load the SQL diff only when a version pair has SQL to compare.
const SqlDiff = lazy(() => import('../../shell/components/monaco').then((m) => ({ default: m.SqlDiff })));

export type HistoryProps = {
  workflowId: string;
  workflowType?: string;
};

/** ISO string for a datetime-local value (local time), or undefined when empty/invalid. */
export function toIsoOrUndefined(local: string): string | undefined {
  if (!local) return undefined;
  const d = new Date(local);
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString();
}

const shortHash = (h: string | null) => (h ? h.slice(0, 12) : '-');

function DiffView({ ops }: { ops: DiffOp[] }) {
  return (
    <pre className="wh-diff" aria-label="JSON diff">
      {ops.map((o, i) => (
        <div key={i} className={`wh-diff-line wh-${o.kind}`}>
          {o.kind === 'add' ? '+ ' : o.kind === 'del' ? '- ' : '  '}
          {o.text}
        </div>
      ))}
    </pre>
  );
}

/** Version timeline, diff between two versions, as-of picker and restore for one workflow. */
export function WorkflowHistory({ workflowId, workflowType }: HistoryProps) {
  const [asOfLocal, setAsOfLocal] = useState('');
  const asOf = toIsoOrUndefined(asOfLocal);
  const history = useWorkflowHistory(workflowId, workflowType, asOf);
  const status = useIcebergStatus(!!workflowId);
  const restore = useRestoreVersion();
  const [fromV, setFromV] = useState<number | null>(null);
  const [toV, setToV] = useState<number | null>(null);
  const [mode, setMode] = useState<'json' | 'sql'>('json');
  const [confirming, setConfirming] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const items: WorkflowVersion[] = useMemo(
    () => [...(history.data?.items ?? [])].sort((a, b) => b.version - a.version),
    [history.data],
  );
  const byVersion = useMemo(() => new Map(items.map((v) => [v.version, v])), [items]);
  // Defaults: compare the newest version against the one before it.
  const to = toV ?? items[0]?.version ?? null;
  const from = fromV ?? items[1]?.version ?? null;
  const fromDef = from != null ? byVersion.get(from) : undefined;
  const toDef = to != null ? byVersion.get(to) : undefined;

  const clusterId = items[0]?.cluster_id ?? status.data?.cluster_id ?? null;
  const jsonOps = useMemo(
    () => (fromDef && toDef ? lineDiff(stableJson(fromDef.definition), stableJson(toDef.definition)) : []),
    [fromDef, toDef],
  );
  const sqlFrom = fromDef ? extractSql(fromDef.definition) : null;
  const sqlTo = toDef ? extractSql(toDef.definition) : null;
  const hasSql = sqlFrom != null && sqlTo != null;
  const stats = diffStats(jsonOps);

  if (history.error && isNotInstalled(history.error)) {
    return <EmptyState title="Iceberg workflow state is not installed" description="Enable workflow_state_iceberg to see version history." />;
  }
  if (history.error) {
    const forbidden = history.error instanceof ApiError && history.error.status === 503;
    return (
      <div>
        <ErrorState error={history.error} onRetry={() => void history.refetch()} />
        {forbidden && <p className="sk-muted">Trino is unavailable, so the Iceberg mirror cannot be read right now.</p>}
      </div>
    );
  }

  const onRestore = async () => {
    if (to == null) return;
    setNotice(null);
    try {
      const r = await restore.mutateAsync({ workflowId, version: to, workflowType: toDef?.workflow_type ?? workflowType });
      setNotice(`Restored v${r.restored_version} as new version v${r.new_version} (${r.action}).`);
    } catch (e) {
      setNotice(
        e instanceof ApiError && e.status === 403
          ? 'Restore needs an admin account.'
          : errorMessage(e),
      );
    } finally {
      setConfirming(false);
    }
  };

  return (
    <div className="wh-root">
      <div className="wh-toolbar">
        {clusterId && (
          <span className="sk-badge wh-cluster" title="Cluster that wrote this mirror">
            cluster: {clusterId}
          </span>
        )}
        <label className="wh-asof">
          View as of
          <input
            type="datetime-local"
            aria-label="View as of"
            value={asOfLocal}
            onChange={(e) => {
              setAsOfLocal(e.target.value);
              setFromV(null);
              setToV(null);
            }}
          />
        </label>
        {asOfLocal && (
          <button type="button" className="sk-btn" onClick={() => setAsOfLocal('')}>
            Clear
          </button>
        )}
      </div>
      {asOf && <p className="sk-muted wh-banner">Showing the definitions as they were at {new Date(asOf).toLocaleString()}.</p>}

      {history.isLoading && <Spinner label="Loading history" />}
      {!history.isLoading && items.length === 0 && (
        <EmptyState title="No versions yet" description="The sync worker mirrors new versions into Iceberg within about 30 seconds." />
      )}

      {items.length > 0 && (
        <div className="wh-grid">
          <ol className="wh-timeline" aria-label="Version timeline">
            {items.map((v) => (
              <li key={v.version} className={'wh-version' + (v.version === to ? ' wh-to' : '') + (v.version === from ? ' wh-from' : '')}>
                <div className="wh-version-head">
                  <strong>v{v.version}</strong>
                  {v.name && <span className="wh-name">{v.name}</span>}
                </div>
                <div className="sk-muted wh-meta">
                  {v.author ?? 'unknown'} · {v.created_at ? <RelativeTime value={v.created_at} /> : '-'} · <code>{shortHash(v.content_hash)}</code>
                </div>
                <div className="wh-pick">
                  <button
                    type="button"
                    className="sk-btn"
                    aria-pressed={v.version === from}
                    onClick={() => setFromV(v.version)}
                  >
                    From
                  </button>
                  <button
                    type="button"
                    className="sk-btn"
                    aria-pressed={v.version === to}
                    onClick={() => {
                      setToV(v.version);
                      setConfirming(false);
                    }}
                  >
                    To
                  </button>
                </div>
              </li>
            ))}
          </ol>

          <div className="wh-detail">
            {fromDef && toDef && from !== to ? (
              <>
                <div className="wh-diff-head">
                  <span>
                    v{from} → v{to}
                  </span>
                  <span className="wh-added">+{stats.added}</span>
                  <span className="wh-removed">−{stats.removed}</span>
                  {hasSql && (
                    <span className="wh-modes">
                      <button type="button" className="sk-btn" aria-pressed={mode === 'sql'} onClick={() => setMode('sql')}>
                        SQL
                      </button>
                      <button type="button" className="sk-btn" aria-pressed={mode === 'json'} onClick={() => setMode('json')}>
                        JSON
                      </button>
                    </span>
                  )}
                </div>
                {sqlFrom != null && sqlTo != null && mode === 'sql' ? (
                  <Suspense fallback={<Spinner label="Loading diff" />}>
                    <SqlDiff original={sqlFrom} modified={sqlTo} height={320} />
                  </Suspense>
                ) : (
                  <DiffView ops={jsonOps} />
                )}
              </>
            ) : (
              <p className="sk-muted">Pick two versions (From and To) to compare them.</p>
            )}

            {toDef && (
              <div className="wh-restore">
                {!confirming ? (
                  <button type="button" className="sk-btn" onClick={() => setConfirming(true)} disabled={restore.isPending}>
                    Restore v{to}
                  </button>
                ) : (
                  <span>
                    Restore v{to} as a new version?{' '}
                    <button type="button" className="sk-btn" onClick={() => void onRestore()} disabled={restore.isPending}>
                      Confirm restore
                    </button>{' '}
                    <button type="button" className="sk-btn" onClick={() => setConfirming(false)}>
                      Cancel
                    </button>
                  </span>
                )}
              </div>
            )}
            {notice && (
              <p role="status" className="wh-notice">
                {notice}
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
