import { useQuery } from '@tanstack/react-query';
import { api, isNotInstalled } from '../../shell/api';
import { KeyValueList, fmtUsd } from '../../shell/components';
import type { CostRow } from './types';

/** Cost card for the query detail page.  */
export default function CostCard({ queryId }: { queryId: string }) {
  const { data, error } = useQuery({
    queryKey: ['cost_model', 'query', queryId],
    queryFn: () => api.get<CostRow>(`/cost_model/queries/${encodeURIComponent(queryId)}`),
    retry: false,
  });
  if ((error && (isNotInstalled(error) || (error as { status?: number }).status === 404)) || !data) return null;
  return (
    <div className="sk-card" data-testid="cost-card">
      <h4>Allocated cost</h4>
      <KeyValueList
        items={[
          { label: 'Total', value: fmtUsd(data.cost_total_usd) },
          { label: 'CPU', value: fmtUsd(data.cost_cpu_usd) },
          { label: 'Memory', value: fmtUsd(data.cost_mem_usd) },
          { label: 'Scan', value: fmtUsd(data.cost_scan_usd) },
        ]}
      />
      <div className="sk-muted">Allocation model estimate, not an invoice.</div>
    </div>
  );
}
