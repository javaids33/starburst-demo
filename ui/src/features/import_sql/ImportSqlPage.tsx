import { useMemo, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { applyBatch, previewFiles, previewZip, type Defaults, type Preview, type SqlFile } from './api';
import { ApiError } from '../../shell/api';
import { EmptyState, PageHeader, errorMessage } from '../../shell/components/basic';
import { DagView } from '../../shell/components/DagView';
import { pushToast } from '../../shell/components/Toast';
import './import_sql.css';

const STEPS = ['Upload', 'Review and rename', 'Done'] as const;

function readText(f: File): Promise<string> {
  if (typeof f.text === 'function') return f.text();
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result ?? ''));
    r.onerror = () => reject(r.error);
    r.readAsText(f);
  });
}

async function readSql(files: File[]): Promise<SqlFile[]> {
  const sqls = files.filter((f) => f.name.toLowerCase().endsWith('.sql'));
  return Promise.all(
    sqls.map(async (f) => ({
      path: (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name,
      sql: await readText(f),
    })),
  );
}

/** Mounted at workflows/import/sql: upload SQL files, review the inferred DAG, rename, apply. */
export default function ImportSqlPage() {
  const [step, setStep] = useState(0);
  const [picked, setPicked] = useState<File[]>([]);
  const [catalog, setCatalog] = useState('');
  const [schema, setSchema] = useState('');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [renames, setRenames] = useState<Record<string, string>>({});

  const defaults: Defaults = {
    ...(catalog.trim() ? { default_catalog: catalog.trim() } : {}),
    ...(schema.trim() ? { default_schema: schema.trim() } : {}),
  };
  const zip = picked.length === 1 && picked[0].name.toLowerCase().endsWith('.zip') ? picked[0] : null;

  const previewM = useMutation({
    mutationFn: async () => (zip ? previewZip(zip, defaults) : previewFiles(await readSql(picked), defaults)),
    onSuccess: (p) => {
      setPreview(p);
      setRenames({});
      setStep(1);
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const applyM = useMutation({
    mutationFn: () => {
      const r: Record<string, string> = {};
      for (const [k, v] of Object.entries(renames)) if (v.trim() && v.trim() !== k) r[k] = v.trim();
      return applyBatch(preview!.batch_id, r);
    },
    onSuccess: () => setStep(2),
    onError: (e) => {
      const already = e instanceof ApiError && e.status === 409;
      pushToast(already ? `Cannot apply: ${errorMessage(e)}` : errorMessage(e), 'error');
    },
  });

  const nameOf = (n: string) => (renames[n]?.trim() ? renames[n].trim() : n);
  const graph = useMemo(
    () => ({
      nodes: (preview?.jobs ?? []).map((j) => ({ id: j.name, label: nameOf(j.name), kind: j.writes.length ? 'writes' : undefined })),
      edges: (preview?.edges ?? []).map((e) => ({
        source: e.from,
        target: e.to,
        label: e.source === 'header' ? 'depends_on' : e.via[0],
        dashed: e.source === 'header',
      })),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [preview, renames],
  );

  const reset = () => {
    setStep(0);
    setPicked([]);
    setPreview(null);
    setRenames({});
    applyM.reset();
  };

  return (
    <div className="isql-page">
      <PageHeader title="Import SQL" subtitle="Turn SQL files into jobs and infer the DAG from the tables they read and write." />
      <ol className="isql-steps" aria-label="Steps" style={{ listStyle: 'none', padding: 0, margin: 0 }}>
        {STEPS.map((s, i) => (
          <li key={s} aria-current={i === step ? 'step' : undefined}>
            {i + 1}. {s}
          </li>
        ))}
      </ol>

      {step === 0 && (
        <section className="isql-panel" aria-label="Upload">
          <div className="isql-row">
            <label className="isql-field">
              SQL files or a .zip
              <input
                type="file"
                multiple
                accept=".sql,.zip"
                aria-label="SQL files"
                onChange={(e) => setPicked(Array.from(e.target.files ?? []))}
              />
            </label>
            <label className="isql-field">
              Or a folder
              <input
                type="file"
                aria-label="SQL folder"
                {...({ webkitdirectory: '', directory: '' } as Record<string, string>)}
                onChange={(e) => setPicked(Array.from(e.target.files ?? []))}
              />
            </label>
          </div>
          <div className="isql-row">
            <label className="isql-field">
              Default catalog
              <input className="sk-input" aria-label="Default catalog" value={catalog} onChange={(e) => setCatalog(e.target.value)} />
            </label>
            <label className="isql-field">
              Default schema
              <input className="sk-input" aria-label="Default schema" value={schema} onChange={(e) => setSchema(e.target.value)} />
            </label>
          </div>
          <div className="sk-muted">
            {picked.length} file{picked.length === 1 ? '' : 's'} selected. Add a header such as <code>-- depends_on: a.sql</code> to
            force an edge.
          </div>
          <div className="isql-actions">
            <button
              type="button"
              className="sk-btn sk-btn-primary"
              disabled={picked.length === 0 || previewM.isPending}
              onClick={() => previewM.mutate()}
            >
              {previewM.isPending ? 'Analysing...' : 'Preview'}
            </button>
          </div>
        </section>
      )}

      {step === 1 && preview && (
        <>
          {preview.warnings.length > 0 && (
            <section className="isql-panel" aria-label="Warnings">
              <strong>Warnings</strong>
              <ul className="isql-warnings">
                {preview.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </section>
          )}
          {preview.jobs.length === 0 ? (
            <EmptyState title="Nothing to import" description="No usable SQL statements were found." />
          ) : (
            <>
              <section className="isql-panel" aria-label="Inferred DAG">
                <DagView nodes={graph.nodes} edges={graph.edges} height={320} />
              </section>
              <section className="isql-panel" aria-label="Jobs">
                <table className="isql-table">
                  <thead>
                    <tr>
                      <th>File</th>
                      <th>Job name</th>
                      <th>Statements</th>
                      <th>Writes</th>
                      <th>Reads</th>
                    </tr>
                  </thead>
                  <tbody>
                    {preview.jobs.map((j) => (
                      <tr key={j.name}>
                        <td className="sk-mono">{j.path}</td>
                        <td>
                          <input
                            className="sk-input"
                            aria-label={`Name for ${j.path}`}
                            value={renames[j.name] ?? j.name}
                            onChange={(e) => setRenames({ ...renames, [j.name]: e.target.value })}
                          />
                        </td>
                        <td>{j.statements.length}</td>
                        <td className="sk-mono">{j.writes.join(', ')}</td>
                        <td className="sk-mono">{j.reads.join(', ')}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            </>
          )}
          <div className="isql-actions">
            <button type="button" className="sk-btn" onClick={reset}>
              Back
            </button>
            <button
              type="button"
              className="sk-btn sk-btn-primary"
              disabled={preview.jobs.length === 0 || applyM.isPending}
              onClick={() => applyM.mutate()}
            >
              {applyM.isPending ? 'Applying...' : `Create ${preview.jobs.length} job${preview.jobs.length === 1 ? '' : 's'}`}
            </button>
          </div>
        </>
      )}

      {step === 2 && applyM.data && (
        <section className="isql-panel" aria-label="Result">
          <strong>
            Created {applyM.data.jobs.length} job{applyM.data.jobs.length === 1 ? '' : 's'}
            {applyM.data.dag ? ` and DAG ${applyM.data.dag.name}` : ''}.
          </strong>
          <ul>
            {applyM.data.jobs.map((j) => (
              <li key={j.job_id}>
                <Link to={`/workflows/jobs/${j.job_id}`}>{j.name}</Link>
              </li>
            ))}
          </ul>
          <div className="isql-actions">
            <button type="button" className="sk-btn" onClick={reset}>
              Import more
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
