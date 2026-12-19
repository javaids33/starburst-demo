import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { BarList, Drawer, ErrorState, KeyValueList, RelativeTime, Spinner, TimeSeriesChart, fmtBytes, fmtNumber } from '../../shell/components';
import { idleLabel } from './model';
import { BlockerBadges, RatingBadge } from './shared';
import type { DatasetDetail } from './types';

export default function Detail({ fqn, onClose }: { fqn: string | null; onClose: () => void }) {
  const q = useQuery({
    queryKey: ['dataset_heat', 'detail', fqn],
    queryFn: () => api.get<DatasetDetail>(`/dataset_heat/datasets/${fqn ?? ''}`),
    enabled: !!fqn,
  });
  const d = q.data;
  return (
    <Drawer open={!!fqn} onClose={onClose} title={fqn ?? ''} width={560}>
      {q.isLoading && <Spinner />}
      {q.error && <ErrorState error={q.error} onRetry={() => void q.refetch()} />}
      {d && (
        <div>
          <KeyValueList
            items={[
              { label: 'Heat', value: <RatingBadge rating={d.rating} limited={d.history_limited} /> },
              { label: 'Kind / origin', value: `${d.kind} / ${d.origin}` },
              { label: 'Reads 7d / 30d / 90d', value: `${fmtNumber(d.reads_7d)} / ${fmtNumber(d.reads_30d)} / ${fmtNumber(d.reads_90d)}` },
              { label: 'Distinct users / tools (30d)', value: `${d.users_30d} / ${d.tools_30d}` },
              { label: 'Last read', value: d.last_read_at ? <RelativeTime value={d.last_read_at} /> : idleLabel(d.idle_days, d.never_read) },
              { label: 'Last write', value: d.last_write_at ? <RelativeTime value={d.last_write_at} /> : '-' },
              { label: 'Storage', value: d.storage_bytes == null ? '-' : fmtBytes(d.storage_bytes) },
              { label: 'Owner / team', value: `${d.owner ?? '-'} / ${d.team ?? '-'}` },
              { label: 'Drop safety', value: <BlockerBadges blockers={d.blockers} safe={d.safe} /> },
            ]}
          />
          {d.pipeline_only && <p className="sk-muted">Only read by pipelines in the last 30 days, no BI or ad hoc consumers.</p>}
          <h4>Reads per day (90 days)</h4>
          {d.series.length === 0 ? <p className="sk-muted">No reads recorded.</p> : <TimeSeriesChart data={d.series as unknown as Record<string, unknown>[]} x="day" series={[{ key: 'reads', label: 'reads' }]} kind="bar" height={160} />}
          <h4>Who reads it</h4>
          {d.top_users.length === 0 ? <p className="sk-muted">Nobody in the last 90 days.</p> : <BarList items={d.top_users.map((u) => ({ label: u.user_name, value: u.reads }))} />}
          <h4>Through which tools</h4>
          {d.top_tools.length === 0 ? <p className="sk-muted">None.</p> : <BarList items={d.top_tools.map((t) => ({ label: t.tool, value: t.reads + t.writes }))} />}
          <h4>Downstream dependents ({d.dependents_detail.length})</h4>
          {d.dependents_detail.length === 0 ? (
            <p className="sk-muted">None known.</p>
          ) : (
            <ul>
              {d.dependents_detail.map((x) => (
                <li key={x.fqn}>
                  <code>{x.fqn}</code> {x.rating ? <RatingBadge rating={x.rating} /> : <span className="sk-muted">unknown</span>}
                </li>
              ))}
            </ul>
          )}
          {d.actions.length > 0 && (
            <>
              <h4>Recent actions</h4>
              <ul>
                {d.actions.map((a, i) => (
                  <li key={i}>{a.action} by {a.actor} <RelativeTime value={a.created_at} /></li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </Drawer>
  );
}
