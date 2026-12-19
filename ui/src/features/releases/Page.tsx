import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useFeatures } from '../../shell/api';
import { DataTable, EmptyState, ErrorState, PageHeader, RelativeTime, Spinner, type Column } from '../../shell/components';
import { FEATURE_ID, useReleases } from './api';
import Detail from './Detail';
import NewRelease from './NewRelease';
import { fmtUtc, label, riskTone, stateTone } from './model';
import { STATES, type Release } from './types';
import './releases.css';

type Row = {
  id: number;
  name: string;
  state: string;
  risk: string;
  target_env: string;
  window: string;
  steps: number;
  objects: number;
  created_by: string;
  updated_at: string;
};

const COLUMNS: Column<Row>[] = [
  { key: 'id', label: 'ID', type: 'number', width: 60 },
  { key: 'name', label: 'Release' },
  { key: 'state', label: 'State', width: 110, render: (v) => <span className="sk-badge" data-tone={stateTone(String(v))}>{label(String(v))}</span> },
  { key: 'risk', label: 'Risk', width: 90, render: (v) => (v ? <span className="sk-badge" data-tone={riskTone(String(v))}>{String(v)}</span> : <span className="sk-muted">-</span>) },
  { key: 'target_env', label: 'Env', width: 80 },
  { key: 'window', label: 'Apply window', width: 170 },
  { key: 'steps', label: 'Steps', type: 'number', width: 70 },
  { key: 'objects', label: 'Objects', type: 'number', width: 80 },
  { key: 'created_by', label: 'Owner', width: 110 },
  { key: 'updated_at', label: 'Updated', width: 100, render: (v) => <RelativeTime value={String(v)} /> },
];

function toRow(r: Release): Row {
  return {
    id: r.id,
    name: r.name,
    state: r.state,
    risk: r.risk ?? '',
    target_env: r.target_env,
    window: r.window_start ? fmtUtc(r.window_start) : '',
    steps: r.summary?.steps ?? 0,
    objects: r.summary?.objects ?? 0,
    created_by: r.created_by ?? '',
    updated_at: r.updated_at,
  };
}

export default function Page() {
  const [params, setParams] = useSearchParams();
  const features = useFeatures();
  const [state, setState] = useState('');
  const list = useReleases(state);
  const idParam = params.get('id');
  const id = idParam && /^\d+$/.test(idParam) ? Number(idParam) : null;

  if (features.isLoading) return <Spinner label="Loading" />;
  const installed = !!features.data?.some((f) => f.id === FEATURE_ID && f.status === 'ok');
  if (!installed) {
    return <EmptyState title="Releases are not installed" description="The releases API feature is disabled or failed to load." />;
  }
  const toList = () => setParams({});
  if (params.get('new') === '1') {
    return (
      <div>
        <PageHeader title="New release" subtitle="A named change set with a target environment and an apply window" />
        <NewRelease onCreated={(rid) => setParams({ id: String(rid) })} onCancel={toList} />
      </div>
    );
  }
  if (id != null) return <Detail id={id} onBack={toList} />;

  const counts = list.data?.counts ?? {};
  const upcoming = (list.data?.items ?? []).filter((r) => r.state === 'scheduled').sort((a, b) => String(a.window_start).localeCompare(String(b.window_start)));
  return (
    <div>
      <PageHeader
        title="Releases"
        subtitle="Plan catalog changes as releases: validated DDL, impact per object, an apply window, one-click rollback"
        actions={
          <button type="button" className="sk-btn sk-btn-primary" onClick={() => setParams({ new: '1' })}>
            New release
          </button>
        }
      />
      <div className="rel-chips" role="group" aria-label="Filter by state">
        <button type="button" className="rel-chip" aria-pressed={state === ''} onClick={() => setState('')}>
          all <span className="rel-n">{Object.values(counts).reduce((a, b) => a + b, 0)}</span>
        </button>
        {STATES.map((s) => (
          <button key={s} type="button" className="rel-chip" aria-pressed={state === s} onClick={() => setState(s)}>
            {label(s)} <span className="rel-n">{counts[s] ?? 0}</span>
          </button>
        ))}
      </div>
      {upcoming.length > 0 && state === '' && (
        <section className="rel-upcoming" aria-label="Upcoming releases">
          <h3>Upcoming ({upcoming.length})</h3>
          <ul>
            {upcoming.map((r) => (
              <li key={r.id}>
                <strong>{fmtUtc(r.window_start)}</strong>
                <a href={`?id=${r.id}`} onClick={(e) => { e.preventDefault(); setParams({ id: String(r.id) }); }}>{r.name}</a>
                <span className="sk-badge" data-tone={riskTone(r.risk)}>{r.risk ?? 'unplanned'}</span>
                <span className="sk-muted">{r.target_env}, {r.summary?.steps ?? 0} step(s)</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {list.isLoading && <Spinner />}
      {list.error && <ErrorState error={list.error} onRetry={() => void list.refetch()} />}
      {list.data && list.data.items.length === 0 && (
        <EmptyState title="No releases" description="Create one from DDL, an uploaded catalog JSON or a diff of two catalog versions." />
      )}
      {list.data && list.data.items.length > 0 && (
        <DataTable columns={COLUMNS} rows={list.data.items.map(toRow)} onRowClick={(r) => setParams({ id: String(r.id) })} csvName="releases" />
      )}
    </div>
  );
}
