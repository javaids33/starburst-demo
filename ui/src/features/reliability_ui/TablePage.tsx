import { useMutation } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api } from '../../shell/api';
import { DataTable, KeyValueList, PageHeader, StatusBadge, errorMessage, pushToast, type Column } from '../../shell/components';
import { useBreaches, useChecks, useImpact, useSlaStatus, useTableHealth } from './api';
import type { Avail } from './Overview';
import { breakdown, filterImpact } from './lib';
import { Gauge, QState } from './ui';

export function TablePage({ fqn, on }: { fqn: string; on: Avail }) {
  const health = useTableHealth(fqn, on.health);
  const status = useSlaStatus(on.sla);
  const breaches = useBreaches(false, fqn, on.sla);
  const checks = useChecks(fqn, on.checks);
  const impact = useImpact(fqn, on.impact);
  const sub = useMutation({
    mutationFn: () => api.post('/subscriptions/subs', { subject_fqn: fqn, include_upstream: true }),
    onSuccess: () => pushToast('Subscribed', 'success'),
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });
  const sla = (status.data?.items ?? []).find((s) => s.fqn === fqn);
  const h = health.data;
  const imp = impact.data ? filterImpact(impact.data.downstream, impact.data.consumers) : null;
  const downCols: Column[] = [
    { key: 'fqn', label: 'Downstream', width: 300 },
    { key: 'kind', label: 'Kind', width: 80 },
    { key: 'distance', label: 'Dist', type: 'number', width: 60 },
    { key: 'owner', label: 'Owner', width: 120 },
    { key: 'queries_7d', label: 'Queries 7d', type: 'number', width: 90 },
  ];
  const consCols: Column[] = [
    { key: 'name', label: 'Consumer', width: 220 },
    { key: 'kind', label: 'Type', width: 90, render: (v) => (v === 'app' ? 'prod app' : String(v)) },
    { key: 'owner', label: 'Owner / team', width: 140, render: (v) => (v ? String(v) : 'unowned') },
    { key: 'last_seen', label: 'Last seen', type: 'time', width: 160 },
    { key: 'url', label: 'Link', render: (v) => (v ? <a href={String(v)} target="_blank" rel="noreferrer">open</a> : '') },
  ];
  return (
    <div data-testid="table-page">
      <PageHeader
        title={fqn}
        subtitle={<Link to="/reliability">Reliability</Link>}
        actions={
          on.subs ? (
            <button className="sk-btn" disabled={sub.isPending} onClick={() => sub.mutate()}>
              Subscribe
            </button>
          ) : undefined
        }
      />
      {on.health && (
        <section>
          <h3>Health</h3>
          <QState q={health} empty="No health score for this table" isEmpty={!h}>
            {h && (
              <div className="sk-row" style={{ gap: 24, alignItems: 'flex-start' }}>
                <Gauge score={h.score} />
                <table data-testid="breakdown">
                  <thead>
                    <tr>
                      <th>Component</th>
                      <th>Score</th>
                      <th>Weight</th>
                      <th>Contribution</th>
                    </tr>
                  </thead>
                  <tbody>
                    {breakdown(h).map((r) => (
                      <tr key={r.name}>
                        <td>{r.name}</td>
                        <td>{Math.round(r.score)}</td>
                        <td>{r.weight}</td>
                        <td>{r.contribution}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {h.flags.length > 0 && <div>Flags: {h.flags.join(', ')}</div>}
              </div>
            )}
          </QState>
        </section>
      )}
      {on.sla && (
        <section>
          <h3>SLA</h3>
          <KeyValueList
            items={[
              { label: 'State', value: <StatusBadge state={sla?.state ?? 'unknown'} /> },
              { label: 'Last updated', value: sla?.last_updated_at ?? '-' },
              { label: 'Due', value: sla?.due_at ?? '-' },
              { label: 'Open breaches', value: (breaches.data?.items ?? []).filter((b) => !b.resolved_at).length },
              { label: 'Total breaches', value: breaches.data?.total ?? 0 },
            ]}
          />
        </section>
      )}
      {on.checks && (
        <section>
          <h3>Checks</h3>
          <QState q={checks} empty="No checks" isEmpty={!checks.data?.items.length}>
            <ul>
              {(checks.data?.items ?? []).map((c) => (
                <li key={c.id}>
                  {c.name} ({c.kind})
                </li>
              ))}
            </ul>
          </QState>
        </section>
      )}
      {on.impact && (
        <section>
          <h3>Impact</h3>
          <QState q={impact} empty="Nothing downstream" isEmpty={!imp?.downstream.length && !imp?.consumers.length}>
            <DataTable columns={downCols} rows={(imp?.downstream ?? []) as unknown as Record<string, unknown>[]} height={220} csvName="impact" />
            {imp && imp.consumers.length > 0 && (
              <>
                <h4>Consumers</h4>
                <DataTable columns={consCols} rows={imp.consumers as unknown as Record<string, unknown>[]} height={180} csvName="consumers" />
              </>
            )}
          </QState>
        </section>
      )}
    </div>
  );
}
