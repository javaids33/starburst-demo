import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { applyImport, previewFiles, type ApplyResult, type ImportDag, type Preview } from './api';
import { isNotInstalled } from '../../shell/api';
import { EmptyState, ErrorState, PageHeader, Spinner, errorMessage } from '../../shell/components/basic';
import './import_airflow.css';

/** Mounted at workflows/import/airflow. Upload DAG .py (+ .sql) files, review the static-analysis preview, apply. */
export default function ImportAirflowPage() {
  const [files, setFiles] = useState<File[]>([]);
  const [team, setTeam] = useState('');
  const [prefix, setPrefix] = useState('');
  const [skipped, setSkipped] = useState<Set<string>>(new Set());
  const [result, setResult] = useState<ApplyResult | null>(null);

  const preview = useMutation<Preview, Error, File[]>({
    mutationFn: previewFiles,
    onSuccess: () => {
      setSkipped(new Set());
      setResult(null);
    },
  });
  const apply = useMutation<ApplyResult, Error, ImportDag[]>({
    mutationFn: (dags) => applyImport({ dags, team: team.trim() || null, name_prefix: prefix.trim() || undefined }),
    onSuccess: setResult,
  });

  if (preview.error && isNotInstalled(preview.error)) {
    return (
      <EmptyState
        title="Airflow import is not installed"
        description="Enable the import_airflow feature on the control plane to use this page."
      />
    );
  }

  const data = preview.data;
  const selected = data ? data.dags.filter((d) => !skipped.has(d.name)) : [];
  const toggle = (name: string) =>
    setSkipped((s) => {
      const n = new Set(s);
      if (n.has(name)) n.delete(name);
      else n.add(name);
      return n;
    });

  return (
    <div className="ia-page">
      <PageHeader
        title="Import Airflow DAGs"
        subtitle="Upload DAG files (.py) and any referenced .sql files. They are analysed statically; no uploaded code is ever run."
      />

      <section className="ia-card">
        <label className="ia-field">
          <span>DAG files</span>
          <input
            type="file"
            multiple
            accept=".py,.sql"
            aria-label="DAG files"
            onChange={(e) => setFiles(Array.from(e.target.files ?? []))}
          />
        </label>
        <button
          type="button"
          className="sk-btn sk-btn-primary"
          disabled={files.length === 0 || preview.isPending}
          onClick={() => preview.mutate(files)}
        >
          Preview import
        </button>
        {preview.isPending && <Spinner label="Analysing files" />}
        {preview.error && !isNotInstalled(preview.error) && <ErrorState error={preview.error} />}
      </section>

      {data && (
        <>
          <section className="ia-summary" aria-label="Summary">
            <span>{data.summary.dags} DAGs</span>
            <span>{data.summary.jobs} jobs</span>
            <span>{data.summary.edges} edges</span>
            <span>{data.summary.stubs} stubs</span>
            <span>{data.summary.warnings} warnings</span>
          </section>
          {data.warnings.length > 0 && (
            <ul className="ia-warnings" aria-label="File warnings">
              {data.warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          )}
          {data.dags.length === 0 && <EmptyState title="No DAGs found" description="Check the warnings above." />}

          {data.dags.map((d) => (
            <article className="ia-card" key={`${d.file}:${d.name}`} aria-label={`DAG ${d.name}`}>
              <header className="ia-dag-head">
                <label>
                  <input type="checkbox" checked={!skipped.has(d.name)} onChange={() => toggle(d.name)} /> <b>{d.name}</b>
                </label>
                <span className="sk-muted">{d.file}</span>
                <span className="sk-mono">{d.cron ? `schedule ${d.cron}` : 'no schedule'}</span>
              </header>
              {d.warnings.map((w, i) => (
                <div className="ia-warn" key={i}>{w}</div>
              ))}
              <table className="ia-table">
                <thead>
                  <tr><th>Job</th><th>Operator</th><th>SQL</th><th>Notes</th></tr>
                </thead>
                <tbody>
                  {d.jobs.map((j) => (
                    <tr key={j.task_id}>
                      <td className="sk-mono">{j.name}</td>
                      <td>{j.operator}{j.stub ? ' (stub)' : ''}</td>
                      <td><pre className="ia-sql">{j.statements.map((s) => s.sql).join(';\n')}</pre></td>
                      <td>{j.warnings.map((w, i) => <div className="ia-warn" key={i}>{w}</div>)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {d.edges.length > 0 && (
                <div className="ia-edges sk-mono">{d.edges.map((e) => `${e.from} \u2192 ${e.to}`).join('   ')}</div>
              )}
            </article>
          ))}

          {data.dags.length > 0 && (
            <section className="ia-card ia-apply">
              <label className="ia-field">
                <span>Team</span>
                <input className="sk-input" aria-label="Team" value={team} onChange={(e) => setTeam(e.target.value)} />
              </label>
              <label className="ia-field">
                <span>Name prefix</span>
                <input className="sk-input" aria-label="Name prefix" value={prefix} onChange={(e) => setPrefix(e.target.value)} />
              </label>
              <button
                type="button"
                className="sk-btn sk-btn-primary"
                disabled={selected.length === 0 || apply.isPending}
                onClick={() => apply.mutate(selected)}
              >
                Create {selected.length} DAG{selected.length === 1 ? '' : 's'}
              </button>
              {apply.error && <div role="alert" className="ia-error">{errorMessage(apply.error)}</div>}
              {result && (
                <div role="status" className="ia-ok">
                  Created {result.jobs} jobs, {result.dags.length} DAGs and {result.schedules} schedules.
                </div>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
