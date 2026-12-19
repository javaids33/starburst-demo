import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  BarList,
  DataTable,
  Drawer,
  EmptyState,
  ErrorState,
  PageHeader,
  Spinner,
  StatTile,
  Tabs,
  TimeSeriesChart,
  errorMessage,
  fmtUsd,
  pushToast,
  type Column,
} from '../../shell/components';
import type { Pricing, PricingResponse, Summary, SummaryRow, TopQuery } from './types';

const WINDOWS = ['24h', '7d', '30d', '90d'];

function useSummary(since: string, groupBy: string) {
  return useQuery({
    queryKey: ['cost_model', 'summary', since, groupBy],
    queryFn: () => api.get<Summary>('/cost_model/summary', { since, group_by: groupBy }),
    refetchInterval: 30_000,
  });
}

function Tiles({ since }: { since: string }) {
  const { data, error, isLoading } = useSummary(since, 'day');
  if (isLoading) return <Spinner />;
  if (error || !data) return <ErrorState error={error} />;
  return (
    <>
      <div className="sk-tiles" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12 }}>
        <StatTile label="Total cluster cost" value={fmtUsd(data.cluster_cost)} />
        <StatTile label="Allocated to queries" value={fmtUsd(data.allocated)} />
        <div data-testid="unallocated-tile" style={{ outline: '2px solid var(--warn)', borderRadius: 6 }}>
          <StatTile label="Unallocated (idle capacity)" value={fmtUsd(data.unallocated)} />
        </div>
        <StatTile label="Avg per query" value={fmtUsd(data.avg_cost)} />
      </div>
      <h4>Daily allocated cost</h4>
      {data.rows.length === 0 ? (
        <EmptyState title="No costed queries in this window" />
      ) : (
        <TimeSeriesChart kind="bar" data={data.rows as unknown as Record<string, unknown>[]} x="key" series={[{ key: 'cost_total_usd', label: 'Allocated' }]} yFormat={(n) => fmtUsd(n)} />
      )}
    </>
  );
}

const summaryColumns = (label: string): Column<SummaryRow>[] => [
  { key: 'key', label },
  { key: 'queries', label: 'Queries', type: 'number' },
  { key: 'cost_cpu_usd', label: 'CPU', render: (v) => fmtUsd(Number(v)) },
  { key: 'cost_mem_usd', label: 'Memory', render: (v) => fmtUsd(Number(v)) },
  { key: 'cost_scan_usd', label: 'Scan', render: (v) => fmtUsd(Number(v)) },
  { key: 'cost_total_usd', label: 'Total', type: 'number', render: (v) => fmtUsd(Number(v)) },
];

function GroupTable({ since, groupBy, label }: { since: string; groupBy: string; label: string }) {
  const { data, error, isLoading } = useSummary(since, groupBy);
  if (isLoading) return <Spinner />;
  if (error || !data) return <ErrorState error={error} />;
  return (
    <div>
      <h4>By {label.toLowerCase()}</h4>
      <BarList items={data.rows.slice(0, 8).map((r) => ({ label: r.key, value: r.cost_total_usd }))} format={fmtUsd} />
      <DataTable columns={summaryColumns(label)} rows={data.rows} csvName={`cost-by-${groupBy}`} height={260} />
    </div>
  );
}

function TopQueries({ since }: { since: string }) {
  const [by, setBy] = useState('cost');
  const [open, setOpen] = useState<TopQuery | null>(null);
  const { data, error, isLoading } = useQuery({
    queryKey: ['cost_model', 'top', since, by],
    queryFn: () => api.get<{ items: TopQuery[] }>('/cost_model/queries/top', { since, by, limit: 50 }),
  });
  const columns: Column<TopQuery>[] = [
    { key: 'query_id', label: 'Query' },
    { key: 'user_name', label: 'User' },
    { key: 'end_time', label: 'Ended', type: 'time' },
    { key: 'cpu_s', label: 'CPU', type: 'duration' },
    { key: 'wall_s', label: 'Wall', type: 'duration' },
    { key: 'physical_input_bytes', label: 'Scanned', type: 'bytes' },
    { key: 'cost_total_usd', label: 'Cost', type: 'number', render: (v) => fmtUsd(Number(v)) },
  ];
  return (
    <div>
      <label>
        Rank by{' '}
        <select value={by} onChange={(e) => setBy(e.target.value)} aria-label="Rank by">
          <option value="cost">cost</option>
          <option value="cpu">cpu time</option>
          <option value="wall">wall time</option>
          <option value="scan">bytes scanned</option>
        </select>
      </label>
      {isLoading && <Spinner />}
      {error && <ErrorState error={error} />}
      {data && (
        <DataTable columns={columns} rows={data.items} onRowClick={(r) => setOpen(open?.query_id === r.query_id ? null : r)} csvName="top-queries" height={320} />
      )}
      {open && (
        <div data-testid="sql-detail">
          <div className="sk-muted">{open.query_id}</div>
          <pre style={{ whiteSpace: 'pre-wrap', fontFamily: 'var(--font-mono, monospace)' }}>{open.sql ?? '(sql not stored)'}</pre>
        </div>
      )}
    </div>
  );
}

const FIELDS: { key: keyof Pricing; label: string; step?: string }[] = [
  { key: 'vcpu_hour_usd', label: 'USD per vCPU-hour', step: '0.001' },
  { key: 'node_hour_usd', label: 'USD per node-hour', step: '0.01' },
  { key: 'vcpus_per_node', label: 'vCPUs per node', step: '1' },
  { key: 'mem_gb_hour_usd', label: 'USD per GB-hour memory', step: '0.001' },
  { key: 'scan_tb_usd', label: 'USD per TB scanned', step: '0.1' },
  { key: 'cluster_nodes', label: 'Cluster nodes', step: '1' },
];

function PricingDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ['cost_model', 'pricing'], queryFn: () => api.get<PricingResponse>('/cost_model/pricing'), enabled: open });
  const [draft, setDraft] = useState<Partial<Record<keyof Pricing, string>>>({});
  const cur = data?.current;
  const val = (k: keyof Pricing) => draft[k] ?? String(cur?.[k] ?? '');
  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = { model: draft.model ?? cur?.model ?? 'vcpu_hour' };
      for (const f of FIELDS) body[f.key] = Number(val(f.key));
      return api.put('/cost_model/pricing', body);
    },
    onSuccess: () => {
      setDraft({});
      void qc.invalidateQueries({ queryKey: ['cost_model'] });
      pushToast('Pricing saved (effective now). Use Recompute to restate history.', 'success');
    },
  });
  const recompute = useMutation({
    mutationFn: () => api.post<{ recomputed: number }>('/cost_model/recompute', undefined, { since: '30d' }),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ['cost_model'] });
      pushToast(`Recomputed ${r.recomputed} queries`, 'success');
    },
  });
  return (
    <Drawer open={open} onClose={onClose} title="Pricing">
      {!cur ? (
        <Spinner />
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <label>
            Model{' '}
            <select value={draft.model ?? cur.model} onChange={(e) => setDraft({ ...draft, model: e.target.value })} aria-label="Model">
              <option value="vcpu_hour">vCPU-hour</option>
              <option value="node_hour">node-hour</option>
            </select>
          </label>
          {FIELDS.map((f) => (
            <label key={f.key} style={{ display: 'block', marginTop: 8 }}>
              {f.label}
              <input type="number" min={0} step={f.step} value={val(f.key)} onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })} style={{ display: 'block' }} />
            </label>
          ))}
          <div style={{ marginTop: 12, display: 'flex', gap: 8 }}>
            <button type="submit" className="sk-btn" disabled={save.isPending}>
              Save new pricing
            </button>
            <button type="button" className="sk-btn" disabled={recompute.isPending} onClick={() => recompute.mutate()}>
              Recompute 30d
            </button>
          </div>
          {save.error && <div className="sk-error">{errorMessage(save.error)}</div>}
          {recompute.error && <div className="sk-error">{errorMessage(recompute.error)}</div>}
          <p className="sk-muted">Saving inserts a new row effective now; past queries keep the pricing in force when they ended. Saving needs an admin.</p>
        </form>
      )}
    </Drawer>
  );
}

export default function CostPage() {
  const [since, setSince] = useState('7d');
  const [pricingOpen, setPricingOpen] = useState(false);
  return (
    <div>
      <PageHeader
        title="Query cost"
        subtitle="An allocation model: cluster cost is split across queries by CPU, memory and scan; the remainder is unallocated idle capacity. It is an estimate, not an invoice."
        actions={
          <>
            <select value={since} onChange={(e) => setSince(e.target.value)} aria-label="Window">
              {WINDOWS.map((w) => (
                <option key={w} value={w}>
                  {w}
                </option>
              ))}
            </select>{' '}
            <button type="button" className="sk-btn" onClick={() => setPricingOpen(true)}>
              Pricing
            </button>
          </>
        }
      />
      <Tabs
        urlParam="tab"
        tabs={[
          {
            id: 'overview',
            label: 'Overview',
            content: (
              <>
                <Tiles since={since} />
                <GroupTable since={since} groupBy="user" label="User" />
              </>
            ),
          },
          { id: 'top', label: 'Top queries', content: <TopQueries since={since} /> },
          {
            id: 'compute',
            label: 'By compute',
            content: (
              <>
                <GroupTable since={since} groupBy="catalog" label="Catalog" />
                <GroupTable since={since} groupBy="resource_group" label="Resource group" />
              </>
            ),
          },
        ]}
      />
      <PricingDrawer open={pricingOpen} onClose={() => setPricingOpen(false)} />
    </div>
  );
}
