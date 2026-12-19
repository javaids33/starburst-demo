import { Link, useNavigate } from 'react-router-dom';
import { DataTable, StatTile, StatusBadge, type Column } from '../../shell/components';
import { useActiveIncidents, useBreaches, useLeaderboard, useSlaStatus, useTopUsage, type Incident, type Health } from './api';
import { useState } from 'react';
import { incidentTable, matchesScope, tableHref } from './lib';
import { QState, ScoreBadge } from './ui';

export interface Avail {
  health: boolean;
  sla: boolean;
  checks: boolean;
  usage: boolean;
  incidents: boolean;
  impact: boolean;
  subs: boolean;
}

export function Overview({ on }: { on: Avail }) {
  const nav = useNavigate();
  const lb = useLeaderboard(true, on.health);
  const inc = useActiveIncidents(on.incidents);
  const breaches = useBreaches(true, undefined, on.sla);
  const status = useSlaStatus(on.sla);
  const top = useTopUsage(on.usage);

  const [scope, setScope] = useState('');
  const today = new Date().toISOString().slice(0, 10);
  const breachesToday = (breaches.data?.items ?? []).filter((b) => b.detected_at.slice(0, 10) === today || !b.resolved_at);
  // coverage gaps: most-used tables with no SLA status
  const slaFqns = new Set((status.data?.items ?? []).map((s) => s.fqn));
  const gaps = (top.data?.items ?? []).filter((t) => !slaFqns.has(t.fqn)).slice(0, 10);

  const cols: Column<Health & Record<string, unknown>>[] = [
    { key: 'fqn', label: 'Table', width: 320 },
    { key: 'score', label: 'Score', type: 'number', width: 80, render: (v) => <ScoreBadge score={Number(v)} /> },
    { key: 'freshness_score', label: 'Freshness', type: 'number', width: 90 },
    { key: 'quality_score', label: 'Quality', type: 'number', width: 90 },
    { key: 'reliability_score', label: 'Reliability', type: 'number', width: 90 },
    { key: 'flags', label: 'Flags', render: (v) => (Array.isArray(v) ? v.join(', ') : '') },
  ];
  const incCols: Column<Incident & Record<string, unknown>>[] = [
    { key: 'kind', label: 'Kind', width: 120 },
    { key: 'fqn', label: 'Table / job', width: 300, render: (_v, r) => incidentTable(r) },
    { key: 'title', label: 'Title', width: 260 },
    { key: 'severity', label: 'Severity', width: 90, render: (v) => <StatusBadge state={String(v)} /> },
    { key: 'status', label: 'Status', width: 90, render: (v) => <StatusBadge state={String(v)} /> },
    { key: 'last_seen_at', label: 'Last seen', type: 'time' },
  ];

  return (
    <div data-testid="overview">
      <div className="sk-row" style={{ marginBottom: 8 }}>
        <input className="sk-input" placeholder="Scope to schema / table / job (e.g. iceberg.acme)" aria-label="Scope" value={scope} onChange={(e) => setScope(e.target.value.trim())} style={{ width: 360 }} />
      </div>
      <div className="sk-row" style={{ gap: 12, marginBottom: 12 }}>
        <StatTile label="Open incidents" value={on.incidents ? inc.data?.total ?? '-' : 'n/a'} />
        <StatTile label="SLA breaches today" value={on.sla ? breachesToday.length : 'n/a'} />
        <StatTile label="Coverage gaps" value={on.usage && on.sla ? gaps.length : 'n/a'} />
      </div>
      {on.health && (
        <section>
          <h3>Health leaderboard (worst first)</h3>
          <QState q={lb} empty="No health scores yet" isEmpty={!lb.data?.items.length}>
            <DataTable columns={cols} rows={(lb.data?.items ?? []).filter((h) => matchesScope(h.fqn, scope)) as (Health & Record<string, unknown>)[]} height={260} csvName="health" onRowClick={(r) => nav(tableHref(r.fqn))} />
          </QState>
        </section>
      )}
      {on.incidents && (
        <section>
          <h3>Open incidents</h3>
          <QState q={inc} empty="No open incidents" isEmpty={!inc.data?.items.length}>
            <DataTable columns={incCols} rows={(inc.data?.items ?? []).filter((i) => matchesScope(incidentTable(i), scope)) as (Incident & Record<string, unknown>)[]} height={200} csvName="incidents" />
          </QState>
        </section>
      )}
      {on.sla && (
        <section>
          <h3>SLA breaches</h3>
          <QState q={breaches} empty="No breaches" isEmpty={!breachesToday.length}>
            <ul>
              {breachesToday.map((b) => (
                <li key={b.id}>
                  <Link to={tableHref(b.fqn)}>{b.fqn}</Link> breached since {b.detected_at}
                </li>
              ))}
            </ul>
          </QState>
        </section>
      )}
      {on.sla && on.usage && (
        <section>
          <h3>Coverage gaps (used tables without an SLA)</h3>
          <QState q={top} empty="No usage data" isEmpty={!gaps.length}>
            <ul>
              {gaps.map((g) => (
                <li key={g.fqn}>
                  <Link to={tableHref(g.fqn)}>{g.fqn}</Link> ({g.queries} queries)
                </li>
              ))}
            </ul>
          </QState>
        </section>
      )}
    </div>
  );
}
