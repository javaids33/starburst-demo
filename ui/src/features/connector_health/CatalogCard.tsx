import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import {
  RelativeTime,
  Sparkline,
  StatusBadge,
  errorMessage,
  fmtDuration,
  fmtNumber,
  pushToast,
} from '../../shell/components';
import { BASE_KEY } from './keys';
import { type CatalogItem, type CatalogSeries, type ProbeRow, fmtRate, healthState, rateTone, seriesQueries } from './model';

export function CatalogCard({ item, minutes }: { item: CatalogItem; minutes: number }) {
  const qc = useQueryClient();
  const name = item.catalog;
  const series = useQuery({
    queryKey: [...BASE_KEY, 'series', name, minutes],
    queryFn: () => api.get<CatalogSeries>(`/connector_health/catalogs/${encodeURIComponent(name)}/series`, { minutes }),
    refetchInterval: 60_000,
  });
  const probe = useMutation({
    mutationFn: () => api.post<ProbeRow & { catalog: string }>(`/connector_health/catalogs/${encodeURIComponent(name)}/probe`),
    onSuccess: (res) => {
      pushToast(res.ok ? `${name}: probe ok` : `${name}: probe failed`, res.ok ? 'success' : 'error');
      void qc.invalidateQueries({ queryKey: BASE_KEY });
    },
    onError: (e) => pushToast(`${name}: ${errorMessage(e)}`, 'error'),
  });

  const w = item.window;
  const tone = rateTone(w.rate, w.queries);
  return (
    <article className="ch-card" data-catalog={name} data-health={healthState(item.probe)}>
      <header className="ch-card-head">
        <h3 className="ch-name">{name}</h3>
        <div className="ch-badges">
          <StatusBadge state={healthState(item.probe)} />
          {item.opted_out && <span className="sk-badge" data-tone="muted">opted out</span>}
        </div>
      </header>

      <div className="ch-probe">
        {item.probe ? (
          <>
            <span>
              probe {item.probe.latency_ms != null ? `${item.probe.latency_ms} ms` : ''}{' '}
              <RelativeTime value={item.probe.ts} />
            </span>
            {!item.probe.ok && item.probe.error && (
              <span className="ch-error" title={item.probe.error}>
                {item.probe.error}
              </span>
            )}
          </>
        ) : (
          <span className="ch-muted">no probe yet</span>
        )}
      </div>

      <dl className="ch-stats">
        <div>
          <dt>queries</dt>
          <dd>{fmtNumber(w.queries)}</dd>
        </div>
        <div>
          <dt>external errors</dt>
          <dd data-tone={tone}>{fmtRate(w.rate, w.queries)}</dd>
        </div>
        <div>
          <dt>user errors</dt>
          <dd>{fmtNumber(w.failures_user)}</dd>
        </div>
        <div>
          <dt>p95 wall</dt>
          <dd>{w.p95_wall_s != null ? fmtDuration(w.p95_wall_s) : '\u2014'}</dd>
        </div>
      </dl>

      <div className="ch-spark" aria-label={`${name} queries per minute`}>
        <Sparkline values={seriesQueries(series.data)} width={260} height={32} area />
      </div>

      <footer className="ch-card-foot">
        <button type="button" onClick={() => probe.mutate()} disabled={probe.isPending}>
          {probe.isPending ? 'Probing\u2026' : 'Probe now'}
        </button>
      </footer>
    </article>
  );
}
