import { useQuery } from '@tanstack/react-query';
import { ApiError, api, useFeatureInstalled } from '../../shell/api';
import { relativeTime } from '../../shell/components/format';
import type { TableCtx } from '../../shell/extensions';
import { ageMinutesOf, ageTone, slaTone, type FreshnessItem } from './lib';

interface SlaRow {
  fqn: string;
  state?: string | null;
}

export function FreshnessBadge({ table }: { table: TableCtx }) {
  const fqn = `${table.catalog}.${table.schema}.${table.table}`.toLowerCase();
  const slaInstalled = useFeatureInstalled('freshness_sla');
  const { data } = useQuery({
    queryKey: ['freshness', 'one', fqn],
    queryFn: async () => {
      try {
        return await api.get<FreshnessItem>(`/freshness/${table.catalog}/${table.schema}/${table.table}`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null;
        throw e;
      }
    },
    staleTime: 30_000,
    retry: false,
  });
  const sla = useQuery({
    queryKey: ['freshness_sla', 'status'],
    enabled: slaInstalled,
    queryFn: async () => {
      const r = await api.get<SlaRow[] | { items: SlaRow[] }>('/freshness_sla/status');
      return Array.isArray(r) ? r : r.items;
    },
    staleTime: 30_000,
    retry: false,
  });
  if (!data) return null;
  const when = data.last_data_change_at;
  const state = slaInstalled ? sla.data?.find((r) => r.fqn === fqn)?.state : null;
  const tone = slaTone(state) ?? ageTone(ageMinutesOf(when));
  const text = when ? `refreshed ${relativeTime(when)}` : 'never refreshed';
  return (
    <span
      className="sk-badge"
      data-tone={tone}
      data-testid="freshness-badge"
      title={when ? `${new Date(when).toLocaleString()}${data.last_writer ? ` by ${data.last_writer}` : ''}` : 'no data change recorded'}
    >
      {text}
    </span>
  );
}
