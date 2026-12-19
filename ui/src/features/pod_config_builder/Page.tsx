import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  ErrorState,
  FqnPicker,
  PageHeader,
  Spinner,
  Tabs,
  childrenSql,
  errorMessage,
  fmtBytes,
  pushToast,
  type TabDef,
} from '../../shell/components';
import { runSql } from '../../shell/trino';
import {
  CATALOG,
  DEFAULT_POD,
  DEFAULT_REFRESH_SECONDS,
  FORMATS,
  TENANT_RE,
  copyText,
  generateBody,
  isChecked,
  newDraft,
  parseFqn,
  toggleColumn,
  type GenerateBody,
  type OutputFormat,
  type PodOptions,
  type TableDraft,
} from './lib';

interface GenerateResult {
  output: string;
  size_estimate_bytes: number;
  warnings: string[];
}

interface SavedConfig {
  id: number;
  tenant: string;
  yaml: string;
  created_by: string;
  created_at: string;
}

const PATH = '/pod_config_builder';

function ColumnChecklist({ draft, onChange }: { draft: TableDraft; onChange: (columns: string[] | null) => void }) {
  const parsed = parseFqn(draft.fqn);
  const { data, error, isLoading } = useQuery({
    queryKey: ['pod_config_builder', 'columns', draft.fqn],
    queryFn: async () => {
      const r = await runSql(childrenSql('column', [parsed!.catalog, parsed!.schema, parsed!.table]), {
        source: 'console-ui',
        maxRows: 1000,
      });
      if (r.error) throw new Error(r.error.message);
      return r.rows.map((row) => String(row[0]));
    },
    enabled: parsed !== null,
    retry: false,
  });
  if (!parsed) return null;
  if (isLoading) return <Spinner label="Loading columns" />;
  if (error || !data) return <ErrorState error={error ?? new Error('No columns')} />;
  return (
    <fieldset className="sk-cols" aria-label={`Columns of ${draft.fqn}`} style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
      {data.map((c) => (
        <label key={c} className="sk-mono" style={{ display: 'inline-flex', gap: 4 }}>
          <input type="checkbox" checked={isChecked(draft.columns, c)} onChange={() => onChange(toggleColumn(draft.columns, data, c))} />
          {c}
        </label>
      ))}
      <span className="sk-muted">{draft.columns === null ? 'All columns' : `${draft.columns.length} of ${data.length} selected`}</span>
    </fieldset>
  );
}

function TableRow({
  index,
  draft,
  onChange,
  onRemove,
}: {
  index: number;
  draft: TableDraft;
  onChange: (next: TableDraft) => void;
  onRemove: () => void;
}) {
  const parsed = parseFqn(draft.fqn);
  return (
    <div className="sk-card" data-testid="table-row" style={{ display: 'grid', gap: 8, padding: 12 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <span className="sk-muted">Table {index + 1}</span>
        <FqnPicker
          value={draft.fqn}
          level="table"
          onChange={(fqn) => onChange({ ...draft, fqn, columns: null })}
        />
        <button type="button" className="sk-btn" onClick={onRemove}>
          Remove
        </button>
      </div>
      {draft.fqn && !parsed && <div className="sk-muted">Pick a catalog, schema and table.</div>}
      {parsed && parsed.catalog !== CATALOG && (
        <div className="sk-error">Only {CATALOG} tables are supported.</div>
      )}
      <label style={{ display: 'grid', gap: 4 }}>
        <span>Alias (name the app queries)</span>
        <input
          className="sk-input"
          value={draft.alias}
          placeholder={parsed?.table ?? 'table name'}
          onChange={(e) => onChange({ ...draft, alias: e.target.value })}
        />
      </label>
      <label style={{ display: 'grid', gap: 4 }}>
        <span>Row filter (optional SQL condition)</span>
        <input
          className="sk-input sk-mono"
          value={draft.filter}
          placeholder="city <> 'CHI'"
          onChange={(e) => onChange({ ...draft, filter: e.target.value })}
        />
      </label>
      {parsed && parsed.catalog === CATALOG && (
        <ColumnChecklist draft={draft} onChange={(columns) => onChange({ ...draft, columns })} />
      )}
    </div>
  );
}

function SavedConfigs({ tenant, enabled }: { tenant: string; enabled: boolean }) {
  const { data, error, isLoading } = useQuery({
    queryKey: ['pod_config_builder', 'configs', tenant],
    queryFn: () => api.get<{ items: SavedConfig[]; total: number }>(`${PATH}/configs`, { tenant, limit: 20 }),
    enabled,
    retry: false,
  });
  if (!enabled) return null;
  if (isLoading) return <Spinner label="Loading saved configs" />;
  if (error) return <ErrorState error={error} />;
  const items = data?.items ?? [];
  if (items.length === 0) return <p className="sk-muted">No saved configs for {tenant} yet.</p>;
  return (
    <table className="sk-table" aria-label="Saved configs">
      <thead>
        <tr>
          <th className="sk-th">Saved</th>
          <th className="sk-th">By</th>
        </tr>
      </thead>
      <tbody>
        {items.map((c) => (
          <tr key={c.id} className="sk-row">
            <td className="sk-cell">{new Date(c.created_at).toLocaleString()}</td>
            <td className="sk-cell">{c.created_by}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function OutputPanel({ text, format }: { text: string; format: OutputFormat }) {
  const [copied, setCopied] = useState(false);
  return (
    <div style={{ display: 'grid', gap: 8 }}>
      <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
        <button
          type="button"
          className="sk-btn"
          onClick={async () => {
            const ok = await copyText(text);
            setCopied(ok);
            if (!ok) pushToast('Copy failed; select the text and copy it manually.', 'warn');
          }}
        >
          {copied ? 'Copied' : `Copy ${format}`}
        </button>
      </div>
      <pre className="sk-sqlblock sk-mono" aria-label={`${format} output`} style={{ overflow: 'auto', maxHeight: 480, margin: 0 }}>
        {text}
      </pre>
    </div>
  );
}

export default function Page() {
  const qc = useQueryClient();
  const [tenant, setTenant] = useState('');
  const [refresh, setRefresh] = useState(DEFAULT_REFRESH_SECONDS);
  const [tables, setTables] = useState<TableDraft[]>([newDraft('iceberg.demo.t')]);
  const [result, setResult] = useState<{ outputs: Record<OutputFormat, string>; size: number; warnings: string[] } | null>(null);
  const [pod, setPod] = useState<PodOptions>(DEFAULT_POD);
  const patchPod = (patch: Partial<PodOptions>) => setPod((p) => ({ ...p, ...patch }));
  const [tab, setTab] = useState<OutputFormat>('yaml');

  const tenantOk = TENANT_RE.test(tenant);
  const built = useMemo(() => generateBody(tenant, tables, refresh, 'yaml', pod), [tenant, tables, refresh, pod]);

  const generate = useMutation({
    mutationFn: async () => {
      if (!('body' in built)) throw new Error(built.error);
      const yamlBody: GenerateBody = built.body;
      const first = await api.post<GenerateResult>(`${PATH}/generate`, yamlBody);
      const rest = await Promise.all(
        FORMATS.filter((f) => f.id !== 'yaml').map((f) =>
          api.post<GenerateResult>(`${PATH}/generate`, { ...yamlBody, format: f.id }),
        ),
      );
      const outputs = { yaml: first.output, compose: rest[0].output, helm: rest[1].output } as Record<OutputFormat, string>;
      return { outputs, size: first.size_estimate_bytes, warnings: first.warnings };
    },
    onSuccess: (r) => setResult(r),
    onError: (e: unknown) => {
      setResult(null);
      pushToast(errorMessage(e), 'error');
    },
  });

  const save = useMutation({
    mutationFn: () => {
      if (!result) throw new Error('Generate a config first.');
      return api.post<SavedConfig>(`${PATH}/configs`, { tenant, yaml: result.outputs.yaml });
    },
    onSuccess: () => {
      pushToast('Config saved', 'success');
      qc.invalidateQueries({ queryKey: ['pod_config_builder', 'configs', tenant] });
    },
    onError: (e: unknown) => pushToast(errorMessage(e), 'error'),
  });

  const tabs: TabDef[] = FORMATS.map((f) => ({
    id: f.id,
    label: f.label,
    content: result ? <OutputPanel text={result.outputs[f.id]} format={f.id} /> : <p className="sk-muted">Generate to see output.</p>,
  }));

  const updateTable = (key: string, next: TableDraft) => setTables((ts) => ts.map((t) => (t.key === key ? next : t)));

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <PageHeader
        title="Pod config builder"
        subtitle="Generate a tenant's Starkey sidecar config, Compose service or Helm values from live Iceberg metadata."
      />
      <section className="sk-card" style={{ display: 'grid', gap: 12, padding: 16 }}>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
          <label style={{ display: 'grid', gap: 4 }}>
            <span>Tenant</span>
            <input
              className="sk-input"
              value={tenant}
              placeholder="team-alpha"
              aria-invalid={tenant !== '' && !tenantOk}
              onChange={(e) => setTenant(e.target.value)}
            />
            {tenant !== '' && !tenantOk && (
              <span className="sk-error">Lowercase letters, digits and hyphens; start with a letter.</span>
            )}
          </label>
          <label style={{ display: 'grid', gap: 4 }}>
            <span>Refresh interval (seconds)</span>
            <input
              className="sk-input"
              type="number"
              min={1}
              max={86400}
              value={refresh}
              onChange={(e) => setRefresh(Number(e.target.value))}
            />
          </label>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
          <label style={{ display: 'grid', gap: 4 }}>
            <span>Target</span>
            <select className="sk-input" value={pod.target} onChange={(e) => patchPod({ target: e.target.value as PodOptions['target'] })}>
              <option value="starkey">Starkey sidecar (STARKEY_* config)</option>
              <option value="demo">Demo duck-sidecar (SIDECAR_CONFIG)</option>
            </select>
          </label>
          {pod.target === 'starkey' && (
            <>
              <label style={{ display: 'grid', gap: 4 }}>
                <span>Mode</span>
                <select className="sk-input" value={pod.mode} onChange={(e) => patchPod({ mode: e.target.value as PodOptions['mode'] })}>
                  <option value="read-only">Read-only</option>
                  <option value="read-write">Read-write</option>
                </select>
              </label>
              <label style={{ display: 'grid', gap: 4 }}>
                <span>Environment (STARKEY_MODE)</span>
                <select
                  className="sk-input"
                  value={pod.environment}
                  onChange={(e) => patchPod({ environment: e.target.value as PodOptions['environment'] })}
                >
                  <option value="dev">dev</option>
                  <option value="staging">staging</option>
                  <option value="prod">prod</option>
                </select>
              </label>
              <label style={{ display: 'grid', gap: 4 }}>
                <span>Owned namespaces{pod.mode === 'read-write' ? '' : ' (optional)'}</span>
                <input className="sk-input" value={pod.ownedNamespaces} placeholder="team_alpha_db" onChange={(e) => patchPod({ ownedNamespaces: e.target.value })} />
              </label>
              <label style={{ display: 'grid', gap: 4 }}>
                <span>S3 buckets{pod.mode === 'read-write' ? '' : ' (optional)'}</span>
                <input className="sk-input" value={pod.s3Buckets} placeholder="team-alpha-lake" onChange={(e) => patchPod({ s3Buckets: e.target.value })} />
              </label>
            </>
          )}
        </div>
        {pod.target === 'starkey' && pod.mode === 'read-write' && (
          <fieldset style={{ display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'center' }} aria-label="Iceberg lifecycle">
            <span className="sk-muted">Iceberg lifecycle</span>
            {(
              [
                ['compaction', 'Compaction'],
                ['snapshotExpiry', 'Snapshot expiry'],
                ['orphanCleanup', 'Orphan cleanup'],
                ['manifestRewrite', 'Manifest rewrite'],
              ] as const
            ).map(([key, label]) => (
              <label key={key} style={{ display: 'inline-flex', gap: 4 }}>
                <input type="checkbox" checked={pod[key]} onChange={(e) => patchPod({ [key]: e.target.checked })} />
                {label}
              </label>
            ))}
            {pod.environment !== 'dev' && (
              <label style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
                Starburst host
                <input className="sk-input" value={pod.starburstHost} onChange={(e) => patchPod({ starburstHost: e.target.value })} />
              </label>
            )}
          </fieldset>
        )}

        <div style={{ display: 'grid', gap: 12 }}>
          {tables.map((t, i) => (
            <TableRow
              key={t.key}
              index={i}
              draft={t}
              onChange={(next) => updateTable(t.key, next)}
              onRemove={() => setTables((ts) => (ts.length > 1 ? ts.filter((x) => x.key !== t.key) : ts))}
            />
          ))}
          <div>
            <button type="button" className="sk-btn" onClick={() => setTables((ts) => [...ts, newDraft()])}>
              Add table
            </button>
          </div>
        </div>

        <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
          <button
            type="button"
            className="sk-btn sk-btn-primary"
            disabled={generate.isPending || !('body' in built)}
            onClick={() => generate.mutate()}
          >
            {generate.isPending ? 'Generating...' : 'Generate'}
          </button>
          {!('body' in built) && tenant !== '' && <span className="sk-muted">{built.error}</span>}
          {result && (
            <span data-testid="size-estimate">
              Estimated data size: <strong>{fmtBytes(result.size)}</strong>
            </span>
          )}
        </div>

        {result?.warnings.map((w) => (
          <div key={w} className="sk-error" role="status">
            {w}
          </div>
        ))}
      </section>

      <section className="sk-card" style={{ display: 'grid', gap: 12, padding: 16 }}>
        <Tabs
          tabs={tabs}
          value={tab}
          onChange={(id) => setTab(id as OutputFormat)}
        />
        <div>
          <button
            type="button"
            className="sk-btn"
            disabled={!result || save.isPending}
            onClick={() => save.mutate()}
          >
            Save sidecar YAML
          </button>
        </div>
      </section>

      <section style={{ display: 'grid', gap: 8 }}>
        <h2 style={{ margin: 0, fontSize: 16 }}>Saved configs</h2>
        <SavedConfigs tenant={tenant} enabled={tenantOk} />
      </section>
    </div>
  );
}
