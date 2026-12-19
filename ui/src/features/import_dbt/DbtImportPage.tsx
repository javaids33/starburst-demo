import { useMemo, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { applyImport, previewImport, type ApplyResult, type PreviewResult } from './api';
import { actionLabel, buildOptions, dagGraph } from './lib';
import { DagView } from '../../shell/components/DagView';
import { PageHeader, errorMessage } from '../../shell/components/basic';
import { pushToast } from '../../shell/components/Toast';
import './dbt.css';

/** Mounted at workflows/import/dbt: upload manifest.json, review the mapping and DAG, then apply. */
export default function DbtImportPage() {
  const [text, setText] = useState('');
  const [fileName, setFileName] = useState('');
  const [overrides, setOverrides] = useState('');
  const [catalog, setCatalog] = useState('');
  const [dagName, setDagName] = useState('');
  const [team, setTeam] = useState('');
  const [tests, setTests] = useState(true);
  const [parseError, setParseError] = useState<string | null>(null);
  const [preview, setPreview] = useState<PreviewResult | null>(null);
  const [applied, setApplied] = useState<ApplyResult | null>(null);

  const form = { overrides, catalog, dag: dagName, team, tests };
  const built = useMemo(() => buildOptions(form), [overrides, catalog, dagName, team, tests]); // eslint-disable-line react-hooks/exhaustive-deps

  const parse = (): unknown | null => {
    try {
      const m = JSON.parse(text);
      setParseError(null);
      return m;
    } catch (e) {
      setParseError(`manifest.json is not valid JSON: ${(e as Error).message}`);
      return null;
    }
  };

  const previewMut = useMutation({
    mutationFn: async () => {
      const m = parse();
      if (m == null) throw new Error('invalid manifest');
      return previewImport(m, built.options);
    },
    onSuccess: (p) => {
      setPreview(p);
      setApplied(null);
    },
  });
  const applyMut = useMutation({
    mutationFn: async () => applyImport(JSON.parse(text), built.options),
    onSuccess: (r) => {
      setApplied(r);
      pushToast(`Imported ${r.project}: DAG ${r.dag_name}`, 'success');
    },
  });

  const onFile = async (f: File | undefined) => {
    if (!f) return;
    setFileName(f.name);
    setText(await f.text());
    setPreview(null);
    setApplied(null);
  };

  const graph = useMemo(() => (preview ? dagGraph(preview) : null), [preview]);
  const blocked = !preview || preview.conflicts.length > 0 || !!built.error;

  return (
    <div className="dbt-page">
      <PageHeader
        title="Import a dbt project"
        subtitle="Upload target/manifest.json from `dbt compile`. Tables become managed MVs, views become jobs, tests become check jobs, all wired into a DAG. Jinja and macros are not evaluated."
      />

      <section className="dbt-card" aria-label="Manifest and options">
        <div className="dbt-row">
          <label className="dbt-field">
            <span>manifest.json</span>
            <input type="file" accept=".json,application/json" aria-label="manifest file" onChange={(e) => void onFile(e.target.files?.[0])} />
            {fileName && <span className="sk-muted">{fileName}</span>}
          </label>
          <label className="dbt-field">
            <span>Default catalog</span>
            <input className="sk-input" aria-label="default catalog" value={catalog} onChange={(e) => setCatalog(e.target.value)} placeholder="when the manifest has no database" />
          </label>
          <label className="dbt-field">
            <span>DAG name</span>
            <input className="sk-input" aria-label="dag name" value={dagName} onChange={(e) => setDagName(e.target.value)} placeholder="dbt_<project>" />
          </label>
          <label className="dbt-field">
            <span>Team</span>
            <input className="sk-input" aria-label="team" value={team} onChange={(e) => setTeam(e.target.value)} />
          </label>
        </div>
        <label className="dbt-field">
          <span>Or paste the manifest</span>
          <textarea className="sk-input dbt-paste sk-mono" aria-label="manifest json" rows={4} value={text} onChange={(e) => { setText(e.target.value); setPreview(null); setApplied(null); }} />
        </label>
        <label className="dbt-field">
          <span>Target overrides (one per line: dbt schema or database.schema = catalog.schema)</span>
          <textarea className="sk-input sk-mono" aria-label="target overrides" rows={3} value={overrides} onChange={(e) => setOverrides(e.target.value)} placeholder="analytics=iceberg.marts" />
        </label>
        <label className="dbt-check">
          <input type="checkbox" checked={tests} onChange={(e) => setTests(e.target.checked)} /> Import dbt tests as check jobs
        </label>
        {(parseError || built.error) && <div className="sk-error" role="alert">{parseError ?? built.error}</div>}
        <div className="dbt-actions">
          <button type="button" className="sk-btn sk-btn-primary" disabled={!text.trim() || previewMut.isPending} onClick={() => previewMut.mutate()}>
            {previewMut.isPending ? 'Planning...' : 'Preview import'}
          </button>
        </div>
        {previewMut.error && previewMut.error.message !== 'invalid manifest' && (
          <div className="sk-error" role="alert">{errorMessage(previewMut.error)}</div>
        )}
      </section>

      {preview && graph && (
        <>
          <section className="dbt-card" aria-label="Summary">
            <div className="dbt-summary">
              <span><b>{preview.project}</b> {preview.schema_version && <span className="sk-badge" data-tone="muted">{preview.schema_version}</span>}</span>
              <span>{preview.summary.managed_mvs} managed MVs</span>
              <span>{preview.summary.jobs} jobs</span>
              <span>{preview.summary.dag_nodes} DAG nodes / {preview.summary.dag_edges} edges</span>
            </div>
            {preview.warnings.length > 0 && (
              <ul className="dbt-warnings" aria-label="Warnings">
                {preview.warnings.map((w) => <li key={w}>{w}</li>)}
              </ul>
            )}
            {preview.conflicts.length > 0 && (
              <div className="sk-error" role="alert">Already exists: {preview.conflicts.join('; ')}. Rename the DAG or remove the existing objects.</div>
            )}
          </section>

          <section className="dbt-card" aria-label="Mapping">
            <h3>Mapping</h3>
            <div className="dbt-scroll">
              <table className="sk-table dbt-table" data-testid="dbt-mapping">
                <thead>
                  <tr><th>dbt node</th><th>Type</th><th>Materialization</th><th>Becomes</th><th>Target</th><th>Notes</th></tr>
                </thead>
                <tbody>
                  {preview.nodes.map((n) => (
                    <tr key={n.unique_id}>
                      <td className="sk-mono">{n.key}</td>
                      <td>{n.resource_type}</td>
                      <td>{n.materialization}</td>
                      <td><span className="sk-badge" data-tone={n.action === 'check' ? 'info' : 'muted'}>{actionLabel(n.action)}</span></td>
                      <td className="sk-mono">{n.fqn ?? n.job_name ?? ''}</td>
                      <td>{[n.severity === 'warn' ? 'severity warn' : '', ...n.flags].filter(Boolean).join('; ')}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="dbt-card" aria-label="DAG preview">
            <h3>DAG preview</h3>
            <DagView nodes={graph.nodes} edges={graph.edges} height={380} />
          </section>

          <div className="dbt-actions">
            <button type="button" className="sk-btn sk-btn-primary" disabled={blocked || applyMut.isPending || !!applied} onClick={() => applyMut.mutate()}>
              {applyMut.isPending ? 'Importing...' : 'Apply import'}
            </button>
          </div>
          {applyMut.error && <div className="sk-error" role="alert">{errorMessage(applyMut.error)}</div>}
        </>
      )}

      {applied && (
        <section className="dbt-card" aria-label="Result" data-testid="dbt-result">
          <h3>Imported</h3>
          <p>
            Created {applied.created.mvs.length} managed MVs, {applied.created.jobs.length} jobs and DAG{' '}
            <Link to="/workflows/jobs">{applied.dag_name}</Link>.
          </p>
        </section>
      )}
    </div>
  );
}
