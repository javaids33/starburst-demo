import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ApiError, api, useFeatureInstalled } from '../../shell/api';
import type { TableCtx } from '../../shell/extensions';
import { mvHref, TRUST_TONE, type Mv } from './lib';

/** Catalog table page badge: shows the trust verdict when the table is a managed MV (renders nothing otherwise). */
export function TableTrustBadge({ table }: { table: TableCtx }) {
  const installed = useFeatureInstalled('managed_mv');
  const fqn = `${table.catalog}.${table.schema}.${table.table}`.toLowerCase();
  const { data } = useQuery({
    queryKey: ['managed_mv', 'table-badge', fqn],
    enabled: installed,
    queryFn: async () => {
      try {
        return await api.get<Mv>(`/managed_mv/mvs/${encodeURIComponent(fqn)}`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null;
        throw e;
      }
    },
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: false,
  });
  const t = data?.trust;
  if (!data || !t) return null;
  return (
    <Link to={mvHref(data.id)} className="sk-badge" data-tone={TRUST_TONE[t.verdict]} data-testid="mv-table-badge" data-verdict={t.verdict} title={t.summary}>
      MV: {t.label}
      {t.next_refresh_at ? '' : ' (manual)'}
    </Link>
  );
}
