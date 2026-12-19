import { useNavigate } from 'react-router-dom';
import { DataTable, StatusBadge, type Column } from '../../shell/components';
import { useCheckSummary, useSlaStatus, useSlas, useTopUsage } from './api';
import { joinFocus, prefillHref, tableHref, type FocusRow } from './lib';
import { QState } from './ui';

export function Focus({ slaOn, checksOn }: { slaOn: boolean; checksOn: boolean }) {
  const nav = useNavigate();
  const top = useTopUsage();
  const status = useSlaStatus(slaOn);
  const slas = useSlas(slaOn);
  const summary = useCheckSummary(undefined, checksOn);
  const rows = joinFocus(
    top.data?.items ?? [],
    status.data?.items ?? [],
    summary.data?.items ?? [],
    new Set((slas.data?.items ?? []).map((s) => s.fqn)),
  );
  const cols: Column<FocusRow>[] = [
    { key: 'fqn', label: 'Table', width: 300 },
    { key: 'queries', label: 'Queries (30d)', type: 'number', width: 110 },
    { key: 'distinct_users', label: 'Users', type: 'number', width: 70 },
    {
      key: 'sla',
      label: 'SLA',
      width: 150,
      render: (v, r) =>
        v ? (
          <StatusBadge state={String(v)} />
        ) : slaOn ? (
          <button className="sk-btn" onClick={(e) => { e.stopPropagation(); nav(prefillHref('slas', r.fqn)); }}>
            Add SLA
          </button>
        ) : (
          <span className="sk-muted">n/a</span>
        ),
    },
    {
      key: 'checks',
      label: 'Checks',
      width: 150,
      render: (v, r) =>
        Number(v) > 0 ? (
          <span className="sk-badge" data-tone={r.failing > 0 ? 'danger' : 'success'}>
            {String(v)}
            {r.failing > 0 ? ` (${r.failing} failing)` : ''}
          </span>
        ) : checksOn ? (
          <button className="sk-btn" onClick={(e) => { e.stopPropagation(); nav(prefillHref('checks', r.fqn)); }}>
            Add check
          </button>
        ) : (
          <span className="sk-muted">n/a</span>
        ),
    },
  ];
  return (
    <QState q={top} empty="No usage data yet" isEmpty={!rows.length}>
      <DataTable columns={cols} rows={rows} height={420} csvName="usage-focus" onRowClick={(r) => nav(tableHref(r.fqn))} />
    </QState>
  );
}
