import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api } from '../../shell/api';
import {
  Drawer, ErrorState, JsonViewer, KeyValueList, RelativeTime, Spinner, StatusBadge, pushToast,
} from '../../shell/components';
import type { Incident } from './types';

export function runHref(targetType: string | null, targetId: string, runId: string): string | null {
  if (targetType === 'dag') return `/workflows/dags/${targetId}/runs/${runId}`;
  if (targetType === 'job') return `/workflows/jobs/runs/${runId}`;
  return null;
}

export function targetHref(targetType: string | null, targetId: string): string | null {
  if (targetType === 'dag') return `/workflows/dags/${targetId}`;
  if (targetType === 'job') return `/workflows/jobs/${targetId}`;
  return null;
}

export default function IncidentDrawer({ id, onClose }: { id: number | null; onClose: () => void }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ['incidents', 'one', id],
    queryFn: () => api.get<Incident>(`/incidents/${id}`),
    enabled: id != null,
  });
  const act = useMutation({
    mutationFn: (action: 'ack' | 'resolve') => api.post<Incident>(`/incidents/${id}/${action}`),
    onSuccess: (_d, action) => {
      pushToast(action === 'ack' ? 'Incident acknowledged' : 'Incident resolved', 'success');
      void qc.invalidateQueries({ queryKey: ['incidents'] });
    },
    onError: (e: Error) => pushToast(e.message, 'error'),
  });
  const [fullError, setFullError] = useState(false);
  const inc = q.data;
  const detail = inc?.detail ?? {};
  const queryId = typeof detail.query_id === 'string' ? detail.query_id : null;
  const runId = detail.run_id != null ? String(detail.run_id) : null;
  const targetType = typeof detail.target_type === 'string' ? detail.target_type : null;
  const targetId = detail.target_id != null ? String(detail.target_id) : null;
  const runLink = runId && targetId ? runHref(targetType, targetId, runId) : null;
  const targetLink = targetId ? targetHref(targetType, targetId) : null;
  const error = typeof detail.error === 'string' ? detail.error : null;
  const active = inc && inc.status !== 'resolved';
  return (
    <Drawer
      open={id != null}
      onClose={onClose}
      title={inc ? inc.title : 'Incident'}
      width={520}
      footer={
        active ? (
          <>
            {inc.status === 'open' && (
              <button className="sk-btn" disabled={act.isPending} onClick={() => act.mutate('ack')}>
                Acknowledge
              </button>
            )}
            <button className="sk-btn sk-btn-primary" disabled={act.isPending} onClick={() => act.mutate('resolve')}>
              Resolve
            </button>
          </>
        ) : undefined
      }
    >
      {q.isLoading && <Spinner />}
      {q.error && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {inc && (
        <>
          <KeyValueList
            items={[
              { label: 'Status', value: <StatusBadge state={inc.status} /> },
              { label: 'Severity', value: <StatusBadge state={inc.severity} /> },
              { label: 'Kind', value: inc.kind },
              { label: 'Object', value: inc.fqn ?? '-' },
              { label: 'Occurrences', value: inc.count },
              { label: 'Opened', value: <RelativeTime value={inc.opened_at} /> },
              { label: 'Last seen', value: <RelativeTime value={inc.last_seen_at} /> },
              { label: 'Source', value: inc.source_feature ?? '-' },
              ...(inc.resolution ? [{ label: 'Resolution', value: inc.resolution }] : []),
            ]}
          />
          {error && (
            <>
              <h4>Error</h4>
              <pre
                className="sk-error"
                data-testid="incident-error"
                style={{
                  whiteSpace: 'pre-wrap', wordBreak: 'break-word', textAlign: 'left',
                  maxHeight: fullError ? undefined : 120, overflow: 'hidden',
                }}
              >
                {error}
              </pre>
              {error.length > 300 && (
                <button className="sk-btn" onClick={() => setFullError((v) => !v)}>
                  {fullError ? 'Collapse' : 'Expand'}
                </button>
              )}
            </>
          )}
          <h4>Links</h4>
          <div className="sk-table-badges">
            {queryId && <Link to={`/insights/queries/${queryId}`}>Query {queryId}</Link>}
            {runId && (runLink ? <Link to={runLink}>Run {runId}</Link> : <span>Run {runId}</span>)}
            {targetLink && targetType && <Link to={targetLink}>{targetType} {targetId}</Link>}
            {inc.fqn && <Link to={`/observability/lineage?root=${encodeURIComponent(inc.fqn)}`}>Lineage</Link>}
            {!queryId && !runId && !targetLink && !inc.fqn && <span className="sk-muted">none</span>}
          </div>
          <h4>Downstream impact</h4>
          {inc.impact && inc.impact.length > 0 ? (
            <ul>
              {inc.impact.map((i) => (
                <li key={i.fqn}>
                  <Link to={`/observability/lineage?root=${encodeURIComponent(i.fqn)}`}>{i.fqn}</Link>{' '}
                  <span className="sk-muted">distance {i.distance ?? '?'}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="sk-muted">No downstream objects known.</p>
          )}
          {inc.related && inc.related.length > 0 && (
            <>
              <h4>Related incidents (same run)</h4>
              <ul>
                {inc.related.map((r) => (
                  <li key={r.id}>
                    <span className="sk-badge" data-tone="muted">{r.kind}</span> {r.title}{' '}
                    <span className="sk-muted">#{r.id}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
          <h4>Detail</h4>
          <JsonViewer value={inc.detail} />
        </>
      )}
    </Drawer>
  );
}
