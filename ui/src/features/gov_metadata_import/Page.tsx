import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { ApiError, getUser, useFeatureInstalled } from '../../shell/api';
import { EmptyState, Modal, PageHeader, StatTile, errorMessage, pushToast } from '../../shell/components';
import {
  changeSummary,
  exportUrl,
  formatFromFilename,
  importUrl,
  type ImportFormat,
  type ImportReport,
} from './importFormat';

async function readJson<T>(res: Response): Promise<T> {
  const text = await res.text();
  let parsed: unknown = null;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    parsed = text;
  }
  if (!res.ok) {
    const detail = parsed && typeof parsed === 'object' && 'detail' in parsed ? (parsed as { detail: unknown }).detail : null;
    const msg = typeof detail === 'string' && detail ? detail : `${res.status} ${res.statusText || 'error'}`;
    throw new ApiError(res.status, msg, parsed);
  }
  return parsed as T;
}

function headers(): Record<string, string> {
  const h: Record<string, string> = { Accept: 'application/json' };
  const user = getUser();
  if (user) h['X-Console-User'] = user;
  return h;
}

async function uploadImport(file: File, opts: { dryRun: boolean; overwrite: boolean }): Promise<ImportReport> {
  const form = new FormData();
  form.append('file', file, file.name);
  const res = await fetch(importUrl(opts), { method: 'POST', headers: headers(), body: form });
  return readJson<ImportReport>(res);
}

async function downloadExport(format: ImportFormat): Promise<void> {
  const res = await fetch(exportUrl(format), { headers: headers() });
  if (!res.ok) await readJson(res);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement('a');
  a.href = url;
  a.download = `console-tags.${format}`;
  a.click();
  URL.revokeObjectURL(url);
}

export function ReportView({ report }: { report: ImportReport }) {
  return (
    <div data-testid="gmi-report">
      <div className="sk-row" style={{ gap: 12, flexWrap: 'wrap' }}>
        <StatTile label={report.dry_run ? 'Would create' : 'Created'} value={report.created} />
        <StatTile label={report.dry_run ? 'Would update' : 'Updated'} value={report.updated} />
        <StatTile label="Skipped" value={report.skipped} />
        <StatTile label="Errors" value={report.errors.length} />
      </div>
      {report.errors.length > 0 && (
        <table className="sk-table" data-testid="gmi-errors" style={{ marginTop: 12 }}>
          <thead>
            <tr>
              <th>Line</th>
              <th>Problem</th>
            </tr>
          </thead>
          <tbody>
            {report.errors.map((e, i) => (
              <tr key={`${e.line}-${i}`}>
                <td className="sk-mono">{e.line}</td>
                <td>{e.message}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {report.rows.length > 0 && (
        <table className="sk-table" data-testid="gmi-rows" style={{ marginTop: 12 }}>
          <thead>
            <tr>
              <th>Line</th>
              <th>Object</th>
              <th>Outcome</th>
              <th>Changes</th>
              <th>Kept manual</th>
            </tr>
          </thead>
          <tbody>
            {report.rows.map((r) => (
              <tr key={`${r.line}-${r.fqn}`}>
                <td className="sk-mono">{r.line}</td>
                <td className="sk-mono">{r.fqn}</td>
                <td>{r.outcome}</td>
                <td>{changeSummary(r)}</td>
                <td>{r.protected.join(', ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export default function Page() {
  const installed = useFeatureInstalled('gov_tags');
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [overwrite, setOverwrite] = useState(false);
  const [report, setReport] = useState<ImportReport | null>(null);
  const [previewed, setPreviewed] = useState<{ file: File; overwrite: boolean } | null>(null);

  const run = useMutation({
    mutationFn: (dryRun: boolean) => uploadImport(file as File, { dryRun, overwrite }),
    onSuccess: (r, dryRun) => {
      setReport(r);
      if (dryRun) {
        setPreviewed({ file: file as File, overwrite });
      } else {
        setPreviewed(null);
        pushToast(`Imported: ${r.created} created, ${r.updated} updated, ${r.skipped} skipped`, 'success');
      }
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const exp = useMutation({
    mutationFn: (format: ImportFormat) => downloadExport(format),
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  if (!installed) {
    return (
      <>
        <PageHeader title="Import & export metadata" />
        <EmptyState title="gov_tags is not installed" description="Enable the governance tags feature to import metadata." />
      </>
    );
  }

  const format = file ? formatFromFilename(file.name) : null;
  const canPreview = !!file && !!format && !run.isPending;
  const canImport = !!previewed && previewed.file === file && previewed.overwrite === overwrite && !run.isPending;

  const chooseFile = (f: File | null) => {
    setFile(f);
    setReport(null);
    setPreviewed(null);
  };

  return (
    <>
      <PageHeader
        title="Import & export metadata"
        subtitle="Bulk tags and contacts as YAML, CSV or a data-product YAML. Imported values are marked as imported; manual values are kept unless an admin overwrites them."
        actions={
          <>
            <button className="sk-btn" onClick={() => exp.mutate('yaml')} disabled={exp.isPending}>
              Export YAML
            </button>{' '}
            <button className="sk-btn" onClick={() => exp.mutate('csv')} disabled={exp.isPending}>
              Export CSV
            </button>{' '}
            <button className="sk-btn sk-btn-primary" onClick={() => setOpen(true)}>
              Import file
            </button>
          </>
        }
      />

      <p className="sk-muted">
        YAML: a list of rows, <code>{'{rows: [...]}'}</code>, or a data product with <code>name</code>, <code>owner</code>,{' '}
        <code>team</code> and <code>tables[]</code>. CSV: an <code>fqn</code> column, optional <code>owner</code>,{' '}
        <code>team</code>, <code>oncall</code>, <code>support_channel</code> and <code>tag.&lt;key&gt;</code> columns. Empty
        cells leave existing values alone.
      </p>

      {report && !open && <ReportView report={report} />}

      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title="Import metadata"
        width={760}
        footer={
          <>
            <button className="sk-btn" onClick={() => setOpen(false)}>
              Close
            </button>{' '}
            <button className="sk-btn" onClick={() => run.mutate(true)} disabled={!canPreview}>
              Preview (dry run)
            </button>{' '}
            <button className="sk-btn sk-btn-primary" onClick={() => run.mutate(false)} disabled={!canImport}>
              Import
            </button>
          </>
        }
      >
        <div className="sk-row" style={{ gap: 12, flexWrap: 'wrap', alignItems: 'center' }}>
          <input
            type="file"
            accept=".yaml,.yml,.csv"
            aria-label="metadata file"
            onChange={(e) => chooseFile(e.target.files?.[0] ?? null)}
          />
          {file && !format && <span className="sk-muted">Use a .yaml, .yml or .csv file.</span>}
        </div>
        <label style={{ display: 'block', marginTop: 12 }}>
          <input
            type="checkbox"
            checked={overwrite}
            onChange={(e) => {
              setOverwrite(e.target.checked);
              setPreviewed(null);
            }}
          />{' '}
          Overwrite manual values (admin only)
        </label>
        {report && (
          <div style={{ marginTop: 16 }}>
            <p className="sk-muted">
              {report.dry_run ? 'Preview: nothing was written.' : 'Import complete.'} {report.total} row(s) read.
            </p>
            <ReportView report={report} />
          </div>
        )}
      </Modal>
    </>
  );
}
