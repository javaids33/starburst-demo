import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../../shell/api';
import { DataTable, ErrorState, PageHeader, Spinner, pushToast, type Column, type Row } from '../../shell/components';
import { scoreTone, type HealthSnapshot } from './lib';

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

export default function Page() {
  const [worst, setWorst] = useState(true);
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['health_score', 'leaderboard', worst],
    queryFn: () => api.get<{ items: HealthSnapshot[]; total: number }>('/health_score/leaderboard', { worst, limit: 200 }),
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
    { key: 'computed_at', label: 'Computed', type: 'time', width: 140 },
  ];
  return (
    <div>
      <PageHeader
        title="Health score"
        subtitle="Freshness, quality and reliability combined into one score per table"
        actions={
          <button className="sk-btn" onClick={() => setWorst(!worst)}>
            {worst ? 'Showing worst first' : 'Showing best first'}
          </button>
        }
      />
      <WeightsPanel />
      {isLoading && <Spinner />}
      {error && <ErrorState error={error} onRetry={() => refetch()} />}
      {data && (
        <DataTable columns={columns} rows={data.items as unknown as Row[]} csvName="health_score" emptyText="No scores computed yet" />
      )}
    </div>
  );
}
