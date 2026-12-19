import { useState } from 'react';
import { ApiError } from '../../shell/api';
import { Tabs, errorMessage, pushToast } from '../../shell/components';
import { exportCatalog, useCreateRelease, useMeta } from './api';
import type { CreateBody } from './types';

type Kind = CreateBody['source_kind'];
const ENVS = ['dev', 'staging', 'prod'];

function parseJson(text: string): { ok: true; value: Record<string, unknown> } | { ok: false; error: string } {
  try {
    const v = JSON.parse(text) as unknown;
    if (v && typeof v === 'object' && !Array.isArray(v)) return { ok: true, value: v as Record<string, unknown> };
    return { ok: false, error: 'must be a JSON object' };
  } catch (e) {
    return { ok: false, error: (e as Error).message };
  }
}

export default function NewRelease({ onCreated, onCancel }: { onCreated: (id: number) => void; onCancel: () => void }) {
  const create = useCreateRelease();
  const meta = useMeta();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [env, setEnv] = useState('prod');
  const [catalog, setCatalog] = useState('iceberg');
  const [kind, setKind] = useState<Kind>('ddl');
  const [ddlText, setDdlText] = useState('');
  const [json, setJson] = useState('');
  const [allowDrops, setAllowDrops] = useState(false);
  const [from, setFrom] = useState('live');
  const [fromVersion, setFromVersion] = useState('');
  const [to, setTo] = useState('json');
  const [toVersion, setToVersion] = useState('');
  const [exportSchemas, setExportSchemas] = useState('');
  const [error, setError] = useState<string | null>(null);
  const hasVersions = !!meta.data?.services.catalog_as_code;

  const ref = (which: string, version: string): unknown => {
    if (which === 'live') return 'live';
    if (which === 'version') return { version: /^\d+$/.test(version) ? Number(version) : version };
    const p = parseJson(json);
    return p.ok ? { catalog: p.value } : null;
  };

  function submit() {
    setError(null);
    if (!name.trim()) return setError('Name is required');
    let source: Record<string, unknown>;
    if (kind === 'ddl') {
      if (!ddlText.trim()) return setError('Add at least one statement');
      source = { text: ddlText };
    } else if (kind === 'catalog_json') {
      const p = parseJson(json);
      if (!p.ok) return setError(`Catalog JSON: ${p.error}`);
      source = { catalog: p.value, allow_drops: allowDrops };
    } else {
      const a = ref(from, fromVersion);
      const b = ref(to, toVersion);
      if (!a || !b) return setError('Catalog JSON is missing or invalid');
      source = { from: a, to: b, allow_drops: allowDrops };
    }
    create.mutate(
      { name: name.trim(), description, target_env: env, catalog: catalog.trim() || null, source_kind: kind, source },
      {
        onSuccess: (rel) => {
          if (rel.plan_error) pushToast(`Created, but planning failed: ${rel.plan_error}`, 'error', 9000);
          else pushToast(`Release planned: ${rel.summary?.steps ?? 0} step(s), risk ${rel.risk}`, 'success');
          onCreated(rel.id);
        },
        onError: (e) => setError(e instanceof ApiError ? e.message : errorMessage(e)),
      },
    );
  }

  async function loadExport() {
    try {
      const doc = await exportCatalog(catalog.trim(), exportSchemas.trim());
      setJson(JSON.stringify(doc, null, 2));
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  const jsonBox = (
    <>
      <label>
        <span>Catalog JSON (trino-console-catalog/1)</span>
        <textarea className="sk-input" aria-label="Catalog JSON" value={json} onChange={(e) => setJson(e.target.value)} spellCheck={false} />
      </label>
      <div className="rel-row">
        <label>
          <span>Load from a file</span>
          <input type="file" accept=".json,application/json" aria-label="Catalog JSON file" onChange={(e) => void e.target.files?.[0]?.text().then(setJson)} />
        </label>
        <label>
          <span>or export live schemas (comma-separated, blank = all)</span>
          <input className="sk-input" aria-label="Schemas to export" value={exportSchemas} onChange={(e) => setExportSchemas(e.target.value)} placeholder="finance_mart,supply_mart" />
        </label>
        <button type="button" className="sk-btn" onClick={() => void loadExport()}>Export live catalog</button>
      </div>
      <label><span><input type="checkbox" checked={allowDrops} onChange={(e) => setAllowDrops(e.target.checked)} /> Drop what the JSON omits (within the schemas it lists)</span></label>
    </>
  );

  const tabs = [
    {
      id: 'ddl',
      label: 'DDL statements',
      content: (
        <label>
          <span>Statements, separated by semicolons. They run in this order.</span>
          <textarea className="sk-input" aria-label="DDL statements" value={ddlText} onChange={(e) => setDdlText(e.target.value)} spellCheck={false}
            placeholder={'ALTER TABLE iceberg.finance_mart.customer_balance_buckets_snapshot ADD COLUMN reviewed_by varchar;'} />
        </label>
      ),
    },
    { id: 'catalog_json', label: 'Catalog JSON vs live', content: <div className="rel-form">{jsonBox}</div> },
    {
      id: 'diff',
      label: 'Diff two versions',
      content: (
        <div className="rel-form">
          <div className="rel-row">
            <label><span>From</span>
              <select className="sk-input" aria-label="From" value={from} onChange={(e) => setFrom(e.target.value)}>
                <option value="live">live catalog</option>
                <option value="version" disabled={!hasVersions}>catalog_as_code version</option>
                <option value="json">pasted JSON</option>
              </select>
            </label>
            {from === 'version' && <label><span>Version</span><input className="sk-input" aria-label="From version" value={fromVersion} onChange={(e) => setFromVersion(e.target.value)} /></label>}
            <label><span>To</span>
              <select className="sk-input" aria-label="To" value={to} onChange={(e) => setTo(e.target.value)}>
                <option value="live">live catalog</option>
                <option value="version" disabled={!hasVersions}>catalog_as_code version</option>
                <option value="json">pasted JSON</option>
              </select>
            </label>
            {to === 'version' && <label><span>Version</span><input className="sk-input" aria-label="To version" value={toVersion} onChange={(e) => setToVersion(e.target.value)} /></label>}
          </div>
          {!hasVersions && <span className="sk-muted">Versions need the catalog_as_code feature; paste or upload JSON instead.</span>}
          {(from === 'json' || to === 'json') && jsonBox}
        </div>
      ),
    },
  ];

  return (
    <div className="rel-form">
      <div className="rel-row">
        <label style={{ flex: 1, minWidth: 240 }}><span>Name</span>
          <input className="sk-input" aria-label="Name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Add reviewed_by to finance marts" />
        </label>
        <label><span>Target environment</span>
          <select className="sk-input" aria-label="Target environment" value={env} onChange={(e) => setEnv(e.target.value)}>
            {ENVS.map((x) => <option key={x}>{x}</option>)}
          </select>
        </label>
        <label><span>Default catalog</span>
          <input className="sk-input" aria-label="Default catalog" value={catalog} onChange={(e) => setCatalog(e.target.value)} style={{ width: 120 }} />
        </label>
      </div>
      <label><span>Description</span>
        <input className="sk-input" aria-label="Description" value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      <Tabs tabs={tabs} value={kind} onChange={(id) => setKind(id as Kind)} />
      {error && <div className="sk-error" role="alert">{error}</div>}
      <div className="rel-actions">
        <button type="button" className="sk-btn sk-btn-primary" disabled={create.isPending} onClick={submit}>
          {create.isPending ? 'Planning...' : 'Create and plan'}
        </button>
        <button type="button" className="sk-btn" onClick={onCancel}>Cancel</button>
        <span className="sk-muted">Planning validates with EXPLAIN only; nothing is executed.</span>
      </div>
    </div>
  );
}
