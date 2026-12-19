import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api } from '../../shell/api';
import { Drawer, ErrorState, KeyValueList, RelativeTime, Spinner, StatusBadge, fmtDuration, pushToast } from '../../shell/components';
import Evidence from './Evidence';
import RunChart from './RunChart';
import type { AnomalyDetail } from './types';

export default function AnomalyDrawer({ queryId, onClose }: { queryId: string | null; onClose: () => void }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ['anomalies', 'one', queryId],
    queryFn: () => api.get<AnomalyDetail>(`/anomalies/${queryId}`),
    enabled: queryId != null,
  });
  const ack = useMutation({
    mutationFn: (id: number) => api.post(`/anomalies/${id}/ack`),
    onSuccess: () => {
      pushToast('Anomaly acknowledged', 'success');
      void qc.invalidateQueries({ queryKey: ['anomalies'] });
    },
    onError: (e: Error) => pushToast(e.message, 'error'),
  });
  const a = q.data?.anomaly;
  return (
    <Drawer
      open={queryId != null}
      onClose={onClose}
      title={a ? `${a.direction === 'slower' ? 'Slower' : 'Faster'} than usual: ${a.ratio.toFixed(1)}x` : 'Anomaly'}
      width={560}
      footer={
        a && !a.acknowledged_at ? (
          <button className="sk-btn" disabled={ack.isPending} onClick={() => ack.mutate(a.id)}>Acknowledge</button>
        ) : null
      }
    >
      {q.isLoading && <Spinner />}
      {q.error && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {a && q.data && (
        <>
          <KeyValueList
            items={[
              { label: 'Severity', value: <StatusBadge state={a.severity} /> },
              { label: 'Query', value: <Link to={`/insights/queries/${a.query_id}`}>{a.query_id}</Link> },
              { label: 'User', value: a.user_name ?? '-' },
              { label: 'Wall time', value: fmtDuration(a.wall_s) },
              { label: 'Baseline median', value: fmtDuration(a.baseline_median) },
              { label: 'Robust z', value: a.zscore.toFixed(1) },
              { label: 'Detected', value: <RelativeTime value={a.detected_at} /> },
              ...(a.acknowledged_at ? [{ label: 'Acknowledged', value: `${a.acknowledged_by ?? ''}` }] : []),
            ]}
          />
          <h4>Run history</h4>
          <RunChart runs={q.data.runs} outlierId={a.query_id} median={q.data.baseline?.median_wall ?? a.baseline_median} />
          <h4>Likely cause</h4>
          <Evidence a={a} />
        </>
      )}
    </Drawer>
  );
}
