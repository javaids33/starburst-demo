import { useState } from 'react';
import { EmptyState, ErrorState, Spinner, DataTable, type Column } from '../../shell/components';
import { checklistMarkdown, downloadText, useChecklist, useExportHistory } from './model';

const ITEM_COLUMNS: Column[] = [
  { key: 'provider', label: 'Provider', width: 200 },
  { key: 'files', label: 'Files', type: 'number', width: 100 },
];

export default function ChecklistTab() {
  const exportsQ = useExportHistory();
  const [exportId, setExportId] = useState('');
  const exportsList = exportsQ.data?.items ?? [];
  const choice = exportId || exportsList[0]?.id || '';
  const cl = useChecklist(choice);

  return (
    <div className="bt-col">
      <div className="bt-row">
        <label className="bt-field">
          Export
          <select aria-label="checklist export" value={choice} onChange={(e) => setExportId(e.target.value)}>
            {exportsList.length === 0 ? <option value="">No exports yet</option> : null}
            {exportsList.map((x) => (
              <option key={x.id} value={x.id}>
                {`${x.created_at.slice(0, 19).replace('T', ' ')} ${x.sha256.slice(0, 12)} ${x.actor}`}
              </option>
            ))}
          </select>
        </label>
      </div>
      {!choice ? <EmptyState title="No export selected" description="Create an export first, then its checklist appears here." /> : null}
      {choice && cl.isLoading ? <Spinner label="Loading checklist" /> : null}
      {cl.isError ? <ErrorState error={cl.error} onRetry={() => cl.refetch()} /> : null}
      {cl.data ? (
        <>
          <div className="bt-card bt-summary">
            <span>
              <strong>{cl.data.total_items}</strong> file(s)
            </span>
            <span className="bt-hint">
              from {cl.data.source_env ?? 'unknown'} at {cl.data.created_at ?? 'unknown'}
            </span>
            <span className="bt-hint">{cl.data.signed ? 'signed' : 'unsigned'}</span>
            <button
              type="button"
              className="sk-btn"
              onClick={() => downloadText(`checklist-${cl.data.export_id}.md`, checklistMarkdown(cl.data))}
            >
              Download checklist
            </button>
          </div>
          <DataTable columns={ITEM_COLUMNS} rows={cl.data.items.map((i) => ({ provider: i.provider, files: i.files }))} height={200} csvName="bundle-items" />
          <div className="bt-card">
            <h3>Secrets to supply on the target</h3>
            {cl.data.secrets.length === 0 ? (
              <span className="bt-hint">None. The bundle references no secrets.</span>
            ) : (
              <ul className="bt-secrets" aria-label="required secrets">
                {cl.data.secrets.map((s) => (
                  <li key={s.ref}>
                    <span className="bt-mono">{s.ref}</span>
                    {s.files.length ? <span className="bt-hint"> used by {s.files.join(', ')}</span> : null}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}
