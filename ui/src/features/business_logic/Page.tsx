import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  DataTable,
  EmptyState,
  ErrorState,
  MonacoSql,
  PageHeader,
  RelativeTime,
  Spinner,
  SqlDiff,
  StatusBadge,
  pushToast,
  type Column,
} from '../../shell/components';
import {
  KIND_LABEL,
  deployState,
  nameProblem,
  routineCatalogWarning,
  toMarkers,
  type Asset,
  type Diagnostic,
  type Kind,
  type ValidateResult,
  type Version,
} from './lib';

type Row = { id: number; kind: string; fqname: string; version: number; state: string; owner: string; updated: string };

const BASE = '/business_logic/assets';

function NewAsset({ onCreated }: { onCreated: (a: Asset) => void }) {
  const [kind, setKind] = useState<Kind>('view');
  const [fqname, setFqname] = useState('');
  const [sql, setSql] = useState('');
  const create = useMutation({
    mutationFn: () => api.post<Asset>(BASE, { kind, fqname, sql }),
    onSuccess: (a) => {
      pushToast(`Created ${a.fqname}`, 'success');
      onCreated(a);
    },
  });
  const problem = nameProblem(kind, fqname);
  return (
    <div style={{ display: 'grid', gap: 8, maxWidth: 720 }} aria-label="New asset">
      <div style={{ display: 'flex', gap: 8 }}>
        <select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
          {(Object.keys(KIND_LABEL) as Kind[]).map((k) => (
            <option key={k} value={k}>
              {KIND_LABEL[k]}
            </option>
          ))}
        </select>
        <input
          className="sk-input"
          aria-label="Name"
          placeholder={kind === 'snippet' ? 'snippet_name' : 'catalog.schema.name'}
          value={fqname}
          onChange={(e) => setFqname(e.target.value)}
          style={{ flex: 1 }}
        />
      </div>
      {fqname && problem && <small style={{ color: 'var(--warn)' }}>{problem}</small>}
      {routineCatalogWarning(kind, fqname) && <small style={{ color: 'var(--warn)' }}>{routineCatalogWarning(kind, fqname)}</small>}
      <MonacoSql value={sql} onChange={setSql} height={160} />
      {create.error != null && <ErrorState error={create.error} />}
      <div>
        <button type="button" disabled={!!problem || !sql.trim() || create.isPending} onClick={() => create.mutate()}>
          Create
        </button>
      </div>
    </div>
  );
}

function Detail({ id, onDeleted }: { id: number; onDeleted: () => void }) {
  const qc = useQueryClient();
  const asset = useQuery({ queryKey: ['business_logic', 'asset', id], queryFn: () => api.get<Asset & { versions: Version[] }>(`${BASE}/${id}`) });
  const deps = useQuery({
    queryKey: ['business_logic', 'deps', id, asset.data?.current_version],
    queryFn: () => api.get<{ reads: string[]; writes: string | null }>(`${BASE}/${id}/dependencies`),
    enabled: !!asset.data && asset.data.kind !== 'snippet',
    retry: false,
  });
  const [draft, setDraft] = useState<string | null>(null);
  const [diags, setDiags] = useState<Diagnostic[]>([]);
  const [cmp, setCmp] = useState<number | null>(null);

  const refresh = () => qc.invalidateQueries({ queryKey: ['business_logic'] });
  const a = asset.data;
  const sql = draft ?? a?.sql ?? '';
  const dirty = !!a && draft !== null && draft.trim() !== a.sql.trim();

  const save = useMutation({
    mutationFn: () => api.put<Asset>(`${BASE}/${id}`, { sql }),
    onSuccess: () => {
      setDraft(null);
      pushToast('Saved a new version', 'success');
      refresh();
    },
  });
  const validate = useMutation({
    mutationFn: async () => {
      if (dirty) await api.put(`${BASE}/${id}`, { sql });
      setDraft(null);
      return api.post<ValidateResult>(`${BASE}/${id}/validate`);
    },
    onSuccess: (r) => {
      setDiags(r.diagnostics);
      pushToast(r.ok ? 'No errors found' : 'Validation found errors', r.ok ? 'success' : 'warn');
      refresh();
    },
  });
  const deploy = useMutation({
    mutationFn: async () => {
      if (dirty) await api.put(`${BASE}/${id}`, { sql });
      setDraft(null);
      return api.post<Asset>(`${BASE}/${id}/deploy`);
    },
    onSuccess: () => {
      setDiags([]);
      pushToast('Deployed', 'success');
      refresh();
    },
  });
  const del = useMutation({
    mutationFn: () => api.del(`${BASE}/${id}`),
    onSuccess: () => {
      refresh();
      onDeleted();
    },
  });

  const versions = a?.versions ?? [];
  const other = versions.find((v) => v.version === cmp);

  if (asset.isLoading) return <Spinner label="Loading" />;
  if (asset.error || !a) return <ErrorState error={asset.error} onRetry={() => asset.refetch()} />;
  const err = [save.error, validate.error, deploy.error, del.error].find((e) => e != null);

  return (
    <div style={{ display: 'grid', gap: 8 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <strong>{a.fqname}</strong>
        <StatusBadge state={a.kind} />
        <span>
          v{a.current_version} {a.kind !== 'snippet' && <>({deployState(a)})</>}
        </span>
        <span style={{ flex: 1 }} />
        <button type="button" onClick={() => save.mutate()} disabled={!dirty || save.isPending}>
          Save
        </button>
        <button type="button" onClick={() => validate.mutate()} disabled={validate.isPending}>
          Validate
        </button>
        {a.kind !== 'snippet' && (
          <button type="button" onClick={() => deploy.mutate()} disabled={deploy.isPending}>
            Deploy
          </button>
        )}
        <button type="button" onClick={() => window.confirm(`Delete ${a.fqname}?`) && del.mutate()}>
          Delete
        </button>
      </div>
      {routineCatalogWarning(a.kind, a.fqname) && <small style={{ color: 'var(--warn)' }}>{routineCatalogWarning(a.kind, a.fqname)}</small>}
      <MonacoSql value={sql} onChange={setDraft} markers={toMarkers(diags, a.kind)} height={240} />
      {err != null && <ErrorState error={err} />}
      {diags.length > 0 && (
        <ul aria-label="Diagnostics" style={{ margin: 0, paddingLeft: 16 }}>
          {diags.map((d, i) => (
            <li key={i} style={{ color: d.severity === 'error' ? 'var(--danger)' : 'var(--warn)' }}>
              {d.severity}: {d.message}
            </li>
          ))}
        </ul>
      )}
      {a.kind !== 'snippet' && deps.data && (
        <div aria-label="Dependencies">
          <strong>Reads</strong>
          {deps.data.reads.length === 0 ? (
            <span> none</span>
          ) : (
            <ul style={{ margin: 0, paddingLeft: 16 }}>
              {deps.data.reads.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      <div>
        <strong>Versions</strong>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <select aria-label="Compare with version" value={cmp ?? ''} onChange={(e) => setCmp(e.target.value ? Number(e.target.value) : null)}>
            <option value="">Compare current with...</option>
            {versions.map((v) => (
              <option key={v.version} value={v.version}>
                v{v.version} by {v.author ?? 'unknown'}
                {v.note ? ` - ${v.note}` : ''}
              </option>
            ))}
          </select>
        </div>
        {other && <SqlDiff original={other.sql} modified={a.sql} height={240} />}
      </div>
    </div>
  );
}

export default function Page() {
  const [kind, setKind] = useState('');
  const [q, setQ] = useState('');
  const [selected, setSelected] = useState<number | 'new' | null>(null);
  const list = useQuery({
    queryKey: ['business_logic', 'list', kind],
    queryFn: () => api.get<{ items: Asset[]; total: number }>(BASE, kind ? { kind } : undefined),
  });
  const qc = useQueryClient();

  const rows = useMemo<Row[]>(() => {
    const needle = q.trim().toLowerCase();
    return (list.data?.items ?? [])
      .filter((a) => !needle || a.fqname.includes(needle))
      .map((a) => ({
        id: a.id,
        kind: a.kind,
        fqname: a.fqname,
        version: a.current_version,
        state: deployState(a),
        owner: a.owner ?? '',
        updated: a.created_at,
      }));
  }, [list.data, q]);

  const columns: Column<Row>[] = [
    { key: 'fqname', label: 'Name' },
    { key: 'kind', label: 'Kind' },
    { key: 'version', label: 'Version', type: 'number' },
    { key: 'state', label: 'State' },
    { key: 'owner', label: 'Owner' },
    { key: 'updated', label: 'Created', type: 'time', render: (v) => <RelativeTime value={String(v)} /> },
  ];

  return (
    <div>
      <PageHeader
        title="Business logic"
        subtitle="Versioned views, routines and snippets that travel with environment bundles."
        actions={
          <div style={{ display: 'flex', gap: 8 }}>
            <select aria-label="Filter by kind" value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="">All kinds</option>
              {(Object.keys(KIND_LABEL) as Kind[]).map((k) => (
                <option key={k} value={k}>
                  {KIND_LABEL[k]}
                </option>
              ))}
            </select>
            <input className="sk-input" aria-label="Search" placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} />
            <button type="button" onClick={() => setSelected('new')}>
              New asset
            </button>
          </div>
        }
      />
      {list.isLoading ? (
        <Spinner label="Loading" />
      ) : list.error ? (
        <ErrorState error={list.error} onRetry={() => list.refetch()} />
      ) : rows.length === 0 && selected !== 'new' ? (
        <EmptyState title="No business logic yet" description="Create a view, routine or snippet to manage it here." />
      ) : (
        <DataTable<Row> columns={columns} rows={rows} height={260} onRowClick={(r) => setSelected(r.id)} csvName="business_logic" />
      )}
      <div style={{ marginTop: 16 }}>
        {selected === 'new' && (
          <NewAsset
            onCreated={(a) => {
              qc.invalidateQueries({ queryKey: ['business_logic'] });
              setSelected(a.id);
            }}
          />
        )}
        {typeof selected === 'number' && <Detail key={selected} id={selected} onDeleted={() => setSelected(null)} />}
      </div>
    </div>
  );
}
