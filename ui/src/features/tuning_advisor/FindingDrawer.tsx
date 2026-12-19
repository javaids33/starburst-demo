import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, api } from '../../shell/api';
import { ConfirmDialog, Drawer, KeyValueList, RelativeTime, StatusBadge, errorMessage, pushToast } from '../../shell/components';
import { copySql, copyText, evidenceExtras } from './copy';
import type { ApplyDetail, Finding } from './types';
import './tuning.css';

const QUERY_KEY = ['tuning_advisor', 'findings'];

interface ApplyFailure {
  kind: 'admin' | 'manual' | 'error';
  message: string;
  sql: string | null;
}

/** Map an apply error to what the operator should see. 400 carries the SQL to copy. */
export function applyFailure(e: unknown, fallbackSql: string | null): ApplyFailure {
  if (e instanceof ApiError) {
    const detail = (e.body as { detail?: ApplyDetail } | null)?.detail;
    const sql = detail?.sql ?? fallbackSql;
    if (e.status === 403) return { kind: 'admin', message: 'Applying a tuning change needs an admin.', sql };
    if (e.status === 400) {
      return { kind: 'manual', message: detail?.message ?? 'This change cannot be applied automatically; run the SQL below yourself.', sql };
    }
    return { kind: 'error', message: detail?.message ?? errorMessage(e), sql };
  }
  return { kind: 'error', message: errorMessage(e), sql: fallbackSql };
}

export function FindingDrawer({ finding, onClose }: { finding: Finding | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const [failure, setFailure] = useState<ApplyFailure | null>(null);
  const sql = finding ? copySql(finding) : null;
  const refresh = () => qc.invalidateQueries({ queryKey: QUERY_KEY });

  const dismiss = useMutation({
    mutationFn: (id: number) => api.post<Finding>(`/tuning_advisor/findings/${id}/dismiss`),
    onSuccess: () => {
      pushToast('Finding dismissed', 'success');
      void refresh();
      onClose();
    },
    onError: (e) => pushToast(errorMessage(e), 'error', 8000),
  });

  const apply = useMutation({
    mutationFn: (id: number) => api.post<Finding>(`/tuning_advisor/findings/${id}/apply`),
    onSuccess: () => {
      setFailure(null);
      pushToast('Tuning change applied', 'success');
      void refresh();
    },
    onError: (e) => setFailure(applyFailure(e, sql)),
  });

  if (!finding) return null;
  const open = finding.status === 'open';
  const evidence = finding.evidence ?? [];
  const copyOrToast = async (text: string) => {
    if (await copyText(text)) pushToast('Copied to clipboard', 'success');
    else pushToast('Copy failed; select the SQL and copy it manually', 'warn', 8000);
  };

  return (
    <>
      <Drawer
        open
        onClose={onClose}
        title={finding.title}
        width={560}
        footer={
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
            {sql && (
              <button type="button" className="sk-btn" onClick={() => void copyOrToast(sql)}>
                Copy SQL
              </button>
            )}
            {open && (
              <button type="button" className="sk-btn" disabled={dismiss.isPending} onClick={() => dismiss.mutate(finding.id)}>
                Dismiss
              </button>
            )}
            {open && (
              <button type="button" className="sk-btn sk-btn-primary" disabled={apply.isPending} onClick={() => setConfirming(true)}>
                Apply
              </button>
            )}
          </div>
        }
      >
        <KeyValueList
          items={[
            { label: 'Severity', value: <StatusBadge state={finding.severity} /> },
            { label: 'Status', value: finding.status },
            { label: 'Rule', value: finding.rule_id },
            { label: 'Scope', value: `${finding.scope_type}: ${finding.scope_name}` },
            { label: 'First seen', value: <RelativeTime value={finding.first_seen} /> },
            { label: 'Last seen', value: <RelativeTime value={finding.last_seen} /> },
          ]}
        />
        <div className="tuning-section">Recommendation</div>
        <p>{finding.recommendation}</p>

        <div className="tuning-section">Suggested change</div>
        {sql ? <pre className="tuning-sql">{sql}</pre> : <p className="sk-muted">No SQL for this change; see the recommendation.</p>}

        <div className="tuning-section">Evidence ({evidence.length} sample queries)</div>
        {evidence.length === 0 ? (
          <p className="sk-muted">No sample queries recorded.</p>
        ) : (
          <table className="tuning-evidence">
            <thead>
              <tr>
                <th>Query</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {evidence.map((e) => (
                <tr key={e.query_id}>
                  <td>
                    <Link to={`/insights/queries/${encodeURIComponent(e.query_id)}`}>{e.query_id}</Link>
                  </td>
                  <td>
                    {evidenceExtras(e).map((x) => (
                      <div key={x.key}>
                        {x.key}: {x.value}
                      </div>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {failure && (
          <div role="alert" className="tuning-error">
            <div>{failure.message}</div>
            {failure.sql && (
              <>
                <pre className="tuning-sql">{failure.sql}</pre>
                <button type="button" className="sk-btn" onClick={() => void copyOrToast(failure.sql!)}>
                  Copy SQL
                </button>
              </>
            )}
          </div>
        )}
      </Drawer>
      <ConfirmDialog
        open={confirming}
        title="Apply tuning change?"
        body={<p>This runs the change against the cluster as you. Only allowlisted maintenance statements can be applied here.</p>}
        confirmText="Apply"
        onCancel={() => setConfirming(false)}
        onConfirm={() => {
          setConfirming(false);
          apply.mutate(finding.id);
        }}
      />
    </>
  );
}
