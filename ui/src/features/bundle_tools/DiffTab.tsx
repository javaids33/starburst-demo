import { useState } from 'react';
import { DataTable, EmptyState, ErrorState, SqlDiff, Spinner, type Column } from '../../shell/components';
import { SideEditor } from './SideEditor';
import { buildRequest, useDiff, useExportHistory, type DiffFile, type SideChoice } from './model';

const COLUMNS: Column[] = [
  { key: 'path', label: 'File', width: 320 },
  { key: 'provider', label: 'Provider', width: 120 },
  {
    key: 'status',
    label: 'Change',
    width: 90,
    render: (v) => <span className="bt-badge" data-status={String(v)}>{String(v)}</span>,
  },
];

export default function DiffTab() {
  const exportsQ = useExportHistory();
  const exportsList = exportsQ.data?.items ?? [];
  const [left, setLeft] = useState<SideChoice>({ kind: 'export', exportId: '' });
  const [right, setRight] = useState<SideChoice>({ kind: 'live', providers: [], schemas: [] });
  const [selected, setSelected] = useState<string | null>(null);
  const diff = useDiff();

  const request = buildRequest(left, right);
  const result = diff.data;
  const file: DiffFile | undefined = result?.files.find((f) => f.path === selected) ?? result?.files[0];

  return (
    <div className="bt-layout">
      <div className="bt-col">
        {exportsQ.isError ? <ErrorState error={exportsQ.error} onRetry={() => exportsQ.refetch()} /> : null}
        <SideEditor label="Left" value={left} onChange={setLeft} exports={exportsList} />
        <SideEditor label="Right" value={right} onChange={setRight} exports={exportsList} />
        <div className="bt-row">
          <button
            type="button"
            className="sk-btn sk-btn-primary"
            disabled={!request || diff.isPending}
            onClick={() => {
              if (request) {
                setSelected(null);
                diff.mutate(request);
              }
            }}
          >
            Compare
          </button>
          {!request ? <span className="bt-hint">Choose an export on each side.</span> : null}
        </div>
      </div>

      <div className="bt-col" aria-live="polite">
        {diff.isPending ? <Spinner label="Comparing" /> : null}
        {diff.isError ? <ErrorState error={diff.error} onRetry={() => request && diff.mutate(request)} /> : null}
        {!result && !diff.isPending && !diff.isError ? (
          <EmptyState title="No comparison yet" description="Pick two sides and press Compare to see added, removed and changed files." />
        ) : null}
        {result ? (
          <>
            <div className="bt-card bt-summary" data-testid="diff-summary">
              <span>
                <strong>{result.summary.added}</strong> added
              </span>
              <span>
                <strong>{result.summary.removed}</strong> removed
              </span>
              <span>
                <strong>{result.summary.changed}</strong> changed
              </span>
              <span className="bt-hint">{result.summary.unchanged} unchanged</span>
              <span className="bt-hint bt-mono">
                {result.left} vs {result.right}
              </span>
            </div>
            {result.files.length === 0 ? (
              <EmptyState title="Identical" description="The two sides have the same files and contents." />
            ) : (
              <>
                <DataTable
                  columns={COLUMNS}
                  rows={result.files.map((f) => ({ path: f.path, provider: f.provider, status: f.status, _key: f.path }))}
                  onRowClick={(row) => setSelected(String(row.path))}
                  height={240}
                  csvName="bundle-diff"
                />
                {file ? (
                  <div className="bt-card bt-col">
                    <h3 className="bt-mono">{file.path}</h3>
                    {file.truncated ? <div className="bt-warn">Content truncated for display; the unified diff may be partial.</div> : null}
                    <SqlDiff original={file.left ?? ''} modified={file.right ?? ''} height={360} />
                  </div>
                ) : null}
              </>
            )}
          </>
        ) : null}
      </div>
    </div>
  );
}
