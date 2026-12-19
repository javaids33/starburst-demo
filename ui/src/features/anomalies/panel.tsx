import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api } from '../../shell/api';
import Evidence from './Evidence';
import type { AnomalyDetail } from './types';

/** query.detail panel: shows the anomaly verdict for this query, renders nothing when the query was normal. */
export function AnomalyPanel(props: Record<string, unknown>) {
  const raw = props.queryId ?? props.query_id ?? props.id;
  const id = typeof raw === 'string' && raw ? raw : null;
  const q = useQuery({
    queryKey: ['anomalies', 'one', id],
    queryFn: () => api.get<AnomalyDetail>(`/anomalies/${id}`),
    enabled: id != null,
    retry: false,
  });
  const a = q.data?.anomaly;
  if (!a) return null;
  return (
    <section className="sk-card" data-testid="anomaly-panel">
      <h3>
        Runtime anomaly: {a.ratio.toFixed(1)}x {a.direction} than usual
      </h3>
      <Evidence a={a} />
      <Link to="/insights/anomalies">All anomalies</Link>
    </section>
  );
}
