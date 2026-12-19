import { useSearchParams } from 'react-router-dom';
import { useState } from 'react';
import { PageHeader } from '../../shell/components';
import { useFeatureInstalled } from '../../shell/api';
import { WorkflowHistory } from './History';
import { WORKFLOW_TYPES, type WorkflowType } from './api';
import './workflow_history_ui.css';

/** Mounted at workflows/history. The workflow is chosen with ?id=&type= so links can point here. */
export default function HistoryPage() {
  const [params, setParams] = useSearchParams();
  const installed = useFeatureInstalled('workflow_state_iceberg');
  const id = params.get('id') ?? '';
  const type = (params.get('type') ?? '') as WorkflowType | '';
  const [draft, setDraft] = useState(id);

  return (
    <div className="wh-page">
      <PageHeader title="Workflow history" subtitle="Iceberg-backed version timeline, diff and restore" />
      {!installed && <p className="sk-muted">workflow_state_iceberg is not running on this cluster, so history is unavailable.</p>}
      <form
        className="wh-picker"
        onSubmit={(e) => {
          e.preventDefault();
          const next = new URLSearchParams(params);
          if (draft.trim()) next.set('id', draft.trim());
          else next.delete('id');
          setParams(next);
        }}
      >
        <label>
          Workflow id
          <input aria-label="Workflow id" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="e.g. nightly_load" />
        </label>
        <label>
          Type
          <select
            aria-label="Workflow type"
            value={type}
            onChange={(e) => {
              const next = new URLSearchParams(params);
              if (e.target.value) next.set('type', e.target.value);
              else next.delete('type');
              setParams(next);
            }}
          >
            <option value="">any</option>
            {WORKFLOW_TYPES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" className="sk-btn">
          Show history
        </button>
      </form>
      {id ? <WorkflowHistory key={`${id}|${type}`} workflowId={id} workflowType={type || undefined} /> : <p className="sk-muted">Enter a workflow id to see its versions.</p>}
    </div>
  );
}
