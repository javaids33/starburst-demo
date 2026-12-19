import { useMemo, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { DataTable, ErrorState, JsonViewer, Spinner, type Column as DtColumn } from '../../shell/components';
import { api } from '../../shell/api';
import { fmtNumber } from '../../shell/components';
import { cellText, type RunSnapshot } from './run';

export interface PanelDef {
  id: string;
  title: string;
  node: ReactNode;
}

export type BottomTab = 'results' | 'stats' | 'messages' | 'plan' | string;

interface Props {
  tab: BottomTab;
  onTab(t: BottomTab): void;
  run: RunSnapshot | null;
  plan: string | null;
  planBusy: boolean;
  panels: PanelDef[];
  onLoadMore(): void;
  height: number;
}

function Stats({ queryId }: { queryId: string }) {
  const q = useQuery({
    queryKey: ['qe', 'info', queryId],
    queryFn: () => api.get<Record<string, unknown>>(`/query/${encodeURIComponent(queryId)}/info`),
    retry: false,
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} />;
  return (
    <div className="qe-pad">
      <div style={{ marginBottom: 6 }}>
        <Link to={`/insights/queries/${encodeURIComponent(queryId)}`}>Open query details</Link>
        <span className="qe-muted"> {queryId}</span>
      </div>
      <JsonViewer value={q.data} />
    </div>
  );
}

export function ResultsPane({ tab, onTab, run, plan, planBusy, panels, onLoadMore, height }: Props) {
  const columns = useMemo<DtColumn[]>(
    () =>
      (run?.columns ?? []).map((c, i) => ({
        key: `c${i}`,
        label: c.name,
        render: (v: unknown) => <span title={c.type}>{cellText(v)}</span>,
      })),
    [run?.columns],
  );
  const rows = useMemo(
    () => (run?.rows ?? []).map((r) => Object.fromEntries(r.map((v, i) => [`c${i}`, v])) as Record<string, unknown>),
    [run?.rows],
  );
  const tabs: { id: string; label: string }[] = [
    { id: 'results', label: 'Results' },
    { id: 'stats', label: 'Stats' },
    { id: 'messages', label: run?.error ? 'Messages (1)' : 'Messages' },
    { id: 'plan', label: 'Plan' },
    ...panels.map((p) => ({ id: p.id, label: p.title })),
  ];
  const active = tabs.some((t) => t.id === tab) ? tab : 'results';
  const running = run?.status === 'running';

  let body: ReactNode;
  if (active === 'results') {
    if (!run) body = <div className="qe-pad qe-muted">Run a query with Ctrl+Enter.</div>;
    else if (run.error) body = <div className="qe-pad qe-err">{run.error.message}</div>;
    else
      body = (
        <>
          <div className="qe-resultbar" data-testid="result-bar">
            <span data-testid="row-count">{fmtNumber(run.rows.length)} rows{run.nextToken ? '+' : ''}</span>
            <span className="qe-muted">{(run.elapsedMs / 1000).toFixed(2)}s</span>
            {running && <Spinner label="running" />}
            {run.status === 'cancelled' && <span className="qe-warn">cancelled</span>}
            {run.nextToken && !running && (
              <button type="button" className="sk-btn" disabled={run.loadingMore} onClick={onLoadMore}>
                {run.loadingMore ? 'Loading...' : 'Load more'}
              </button>
            )}
          </div>
          {columns.length > 0 ? (
            <DataTable columns={columns} rows={rows} height={Math.max(height - 34, 100)} csvName="results" emptyText="No rows" />
          ) : (
            !running && <div className="qe-pad qe-muted">Statement completed ({run.state ?? 'FINISHED'}).</div>
          )}
        </>
      );
  } else if (active === 'stats') {
    body = run?.queryId ? <Stats queryId={run.queryId} /> : <div className="qe-pad qe-muted">No query yet.</div>;
  } else if (active === 'messages') {
    body = run?.error ? (
      <div className="qe-pad qe-err" data-testid="messages">
        {run.error.error_name && <strong>{run.error.error_name}: </strong>}
        {run.error.message}
        {run.error.line ? <span className="qe-muted"> (line {run.error.line}, column {run.error.column ?? 1})</span> : null}
      </div>
    ) : (
      <div className="qe-pad qe-muted">{run ? `${run.status}${run.queryId ? ` - ${run.queryId}` : ''}` : 'No messages.'}</div>
    );
  } else if (active === 'plan') {
    body = planBusy ? <Spinner /> : plan ? <pre className="qe-plan">{plan}</pre> : <div className="qe-pad qe-muted">Use Explain or Explain analyze.</div>;
  } else {
    body = panels.find((p) => p.id === active)?.node ?? null;
  }

  return (
    <div className="qe-results" style={{ height }}>
      <div className="qe-btabs" role="tablist">
        {tabs.map((t) => (
          <button key={t.id} type="button" role="tab" aria-selected={t.id === active} className={'sk-tab' + (t.id === active ? ' active' : '')} onClick={() => onTab(t.id)}>
            {t.label}
          </button>
        ))}
      </div>
      <div className="qe-bbody">{body}</div>
    </div>
  );
}
