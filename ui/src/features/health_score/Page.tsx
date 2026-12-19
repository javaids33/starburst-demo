import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../../shell/api';
import {
  DataTable, Drawer, ErrorState, KeyValueList, PageHeader, RelativeTime, Sparkline, Spinner, pushToast,
  type Column, type Row,
} from '../../shell/components';
import { FLAG_HELP, scoreTone, type HealthSnapshot } from './lib';

type Weights = Record<'freshness' | 'quality' | 'reliability', number>;

function WeightsPanel() {
  const qc = useQueryClient();
  const { data } = useQuery({
    queryKey: ['health_score', 'settings'],
    queryFn: () => api.get<{ weights: Weights }>('/health_score/settings'),
    retry: false,
  });
  const [draft, setDraft] = useState<Partial<Weights>>({});
  const save = useMutation({
    mutationFn: (w: Partial<Weights>) => api.put('/health_score/settings', w),
    onSuccess: () => {
      setDraft({});
      qc.invalidateQueries({ queryKey: ['health_score'] });
      pushToast('Weights saved', 'success');
    },
    onError: (e: Error) => pushToast(e.message, 'error'),
  });
  if (!data) return null;
  const keys = ['freshness', 'quality', 'reliability'] as const;
  return (
    <details className="sk-card" style={{ margin: '8px 0' }}>
      <summary>Weights</summary>
      <div className="sk-row">
        {keys.map((k) => (
          <label key={k}>
            {k}{' '}
            <input
              className="sk-input"
              type="number"
              min={0}
              step={0.05}
              style={{ width: 70 }}
              value={draft[k] ?? data.weights[k]}
              onChange={(e) => setDraft({ ...draft, [k]: Number(e.target.value) })}
            />
          </label>
        ))}
        <button className="sk-btn" disabled={save.isPending || !Object.keys(draft).length} onClick={() => save.mutate(draft)}>
          Save
        </button>
      </div>
    </details>
  );
}

function ScoreDrawer({ fqn, onClose }: { fqn: string | null; onClose: () => void }) {
  const one = useQuery({
    queryKey: ['health_score', 'table', fqn],
    queryFn: () => api.get<HealthSnapshot>(`/health_score/tables/${fqn}`),
    enabled: fqn != null,
  });
  const hist = useQuery({
    queryKey: ['health_score', 'history', fqn],
    queryFn: () => api.get<{ items: HealthSnapshot[] }>(`/health_score/tables/${fqn}/history`, { days: 30 }),
    enabled: fqn != null,
  });
  const s = one.data;
  const d = s?.details;
  const points = hist.data?.items ?? [];
  const scores = points.map((p) => p.score);
  return (
    <Drawer open={fqn != null} onClose={onClose} title={fqn ?? 'Health score'} width={520}>
      {one.isLoading && <Spinner />}
      {one.error && <ErrorState error={one.error} onRetry={() => void one.refetch()} />}
      {s && (
        <div data-testid="health-drawer">
          <p>
            <span className="sk-badge" data-tone={scoreTone(s.score)}>{Math.round(s.score)}</span>{' '}
            computed <RelativeTime value={s.computed_at} />
          </p>
          <h4>History (30 days)</h4>
          {scores.length > 1 ? (
            <div data-testid="health-history">
              <Sparkline values={scores} width={460} height={48} area />
              <div>
                {scores.length} snapshots: {Math.round(scores[0])} {'->'} {Math.round(scores[scores.length - 1])}
                {' '}(min {Math.round(Math.min(...scores))}, max {Math.round(Math.max(...scores))})
              </div>
            </div>
          ) : (
            <div>Not enough history yet</div>
          )}
          <h4>Factors</h4>
          <KeyValueList
            items={[
              { label: 'Freshness', value: `${Math.round(s.freshness_score)} (SLA ${d?.sla_state ?? 'none'})` },
              { label: 'Quality', value: `${Math.round(s.quality_score)} (${d?.checks ?? 0} checks, pass rate ${d?.pass_rate == null ? 'n/a' : `${Math.round(d.pass_rate)}%`})` },
              { label: 'Reliability', value: `${Math.round(s.reliability_score)} (${d?.failed_writes_7d ?? 0} failed of ${d?.writes_7d ?? 0} writes in 7d)` },
              { label: 'Open incident', value: d?.open_incident ? 'yes' : 'no' },
              { label: 'Upstream breached', value: d?.upstream_breached?.length ? d.upstream_breached.join(', ') : 'none' },
              { label: 'Held by upstream', value: d?.held ? 'yes' : 'no' },
            ]}
          />
          <h4>Flags</h4>
          {s.flags.length === 0 ? (
            <div>None</div>
          ) : (
            <ul>
              {s.flags.map((f) => (
                <li key={f}><code>{f}</code> {FLAG_HELP[f] ?? ''}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Drawer>
  );
}

export default function Page() {
  const [worst, setWorst] = useState(true);
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<string | null>(null);
  const q = search.trim();
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['health_score', 'leaderboard', worst, q],
    queryFn: () => api.get<{ items: HealthSnapshot[]; total: number }>('/health_score/leaderboard', { worst, limit: 200, ...(q ? { q } : {}) }),
    refetchInterval: 60_000,
  });
  const columns: Column[] = [
    { key: 'fqn', label: 'Table', width: 320 },
    {
      key: 'score',
      label: 'Score',
      type: 'number',
      width: 90,
      render: (v) => (
        <span className="sk-badge" data-tone={scoreTone(Number(v))}>
          {Math.round(Number(v))}
        </span>
      ),
    },
    { key: 'freshness_score', label: 'Freshness', type: 'number', width: 90 },
    { key: 'quality_score', label: 'Quality', type: 'number', width: 90 },
    { key: 'reliability_score', label: 'Reliability', type: 'number', width: 90 },
    { key: 'flags', label: 'Flags', render: (v) => (Array.isArray(v) ? v.join(', ') : '') },
    { key: 'computed_at', label: 'Computed', type: 'time', width: 140, render: (v) => <RelativeTime value={String(v)} /> },
  ];
  return (
    <div>
      <PageHeader
        title="Health score"
        subtitle="Freshness, quality and reliability combined into one score per table"
        actions={
          <>
            <input
              className="sk-input"
              type="search"
              placeholder="Filter by table or schema"
              aria-label="Filter tables"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={{ width: 240 }}
            />
            <button className="sk-btn" aria-label="Toggle sort order" onClick={() => setWorst(!worst)}>
              Sort: {worst ? 'worst first' : 'best first'} (switch)
            </button>
          </>
        }
      />
      <WeightsPanel />
      {isLoading && <Spinner />}
      {error && <ErrorState error={error} onRetry={() => refetch()} />}
      {data && (
        <DataTable
          columns={columns}
          rows={data.items as unknown as Row[]}
          csvName="health_score"
          emptyText={q ? `No tables match "${q}"` : 'No scores computed yet'}
          onRowClick={(r) => setSelected(String(r.fqn))}
        />
      )}
      <ScoreDrawer fqn={selected} onClose={() => setSelected(null)} />
    </div>
  );
}
