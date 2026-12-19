import { useQuery } from '@tanstack/react-query';
import { ApiError, api } from '../../shell/api';
import type { TableCtx } from '../../shell/extensions';
import { describeScore, scoreTone, tableFqn, type HealthSnapshot } from './lib';

export function HealthBadge({ table }: { table: TableCtx }) {
  const fqn = tableFqn(table);
  const { data } = useQuery({
    queryKey: ['health_score', 'table', fqn],
    queryFn: async () => {
      try {
        return await api.get<HealthSnapshot>(`/health_score/tables/${fqn}`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null;
        throw e;
      }
    },
    staleTime: 60_000,
    retry: false,
  });
  if (!data) return null;
  return (
    <span className="sk-badge" data-tone={scoreTone(data.score)} data-testid="health-badge" title={describeScore(data)}>
      health {Math.round(data.score)}
    </span>
  );
}
