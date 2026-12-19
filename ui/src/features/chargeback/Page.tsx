import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  DataTable,
  EmptyState,
  ErrorState,
  PageHeader,
  Spinner,
  StatTile,
  fmtNumber,
  fmtUsd,
  pushToast,
  useUrlFilters,
  type Column,
} from '../../shell/components';
import './chargeback.css';
import { useFeatureInstalled, useFeatures } from '../../shell/api';
import { BudgetBar } from './BudgetBar';
import { DrillDrawer } from './DrillDrawer';
import { SnapshotsPanel } from './SnapshotsPanel';
import { useCreateSnapshot, useReport } from './hooks';
import { GROUP_BY_OPTIONS, UNALLOCATED_LABEL, currentPeriod, displayRows, fetchCsv, isGroupBy, isValidPeriod, saveBlob, type ReportRow } from './model';
const GROUP_LABEL: Record<string, string> = Object.fromEntries(GROUP_BY_OPTIONS.map((o) => [o.value, o.label]));

export default function ChargebackPage() {
  const features = useFeatures();
  const installed = useFeatureInstalled('chargeback');
  const [filters, setFilters] = useUrlFilters({ period: currentPeriod(), group_by: 'team', real_only: '1' });
  const period = isValidPeriod(filters.period) ? filters.period : currentPeriod();
  const groupBy = isGroupBy(filters.group_by) ? filters.group_by : 'team';
  const hideInternal = filters.real_only !== '0';
  const report = useReport(period, groupBy, hideInternal);
  const snapshot = useCreateSnapshot();
  const [drillTeam, setDrillTeam] = useState<string | null>(null);

  if (features.isLoading) return <Spinner label="Loading" />;
  if (!installed) {
    return <EmptyState title="Chargeback is not installed" description="Enable the chargeback feature on the control plane to see team cost reports." />;
  }

  const columns: Column<ReportRow>[] = [
    { key: 'key', label: GROUP_LABEL[groupBy] ?? 'Group' },
    { key: 'queries', label: 'Queries', type: 'number' },
    { key: 'cpu_s', label: 'CPU', type: 'duration' },
    { key: 'scan_bytes', label: 'Scanned', type: 'bytes' },
    { key: 'cost_usd', label: 'Cost', type: 'number', render: (v) => fmtUsd(v as number) },
    { key: 'share_pct', label: 'Share', type: 'number', render: (v) => `${(v as number).toFixed(1)}%` },
    { key: 'budget_used_pct', label: 'Budget', type: 'number', width: 180, render: (v) => <BudgetBar pct={v as number | null} /> },
  ];

  const download = async () => {
    try {
      saveBlob(await fetchCsv(period, groupBy, hideInternal), `chargeback-${period}-${groupBy.replace(/,/g, '-')}.csv`);
    } catch (e) {
      pushToast(e instanceof Error ? e.message : 'CSV export failed', 'error');
    }
  };

  const data = report.data;
  return (
    <div className="cb-page">
      <PageHeader
        title="Chargeback"
        subtitle="Team cost for a month, with budgets and idle capacity"
        actions={
          <div className="cb-actions">
            <button type="button" className="sk-btn" onClick={() => void download()}>
              CSV
            </button>
            <button type="button" className="sk-btn" disabled={snapshot.isPending} onClick={() => snapshot.mutate(period)}>
              {snapshot.isPending ? 'Saving...' : 'Snapshot'}
            </button>
          </div>
        }
      />

      <div className="cb-controls sk-row">
        <label>
          Month
          <input
            className="sk-input"
            type="month"
            aria-label="Month"
            value={period}
            onChange={(e) => {
              if (isValidPeriod(e.target.value)) setFilters({ period: e.target.value });
            }}
          />
        </label>
        <label>
          Group by
          <select className="sk-input" aria-label="Group by" value={groupBy} onChange={(e) => setFilters({ group_by: e.target.value })}>
            {GROUP_BY_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        <label className="sk-row">
          <input
            type="checkbox"
            aria-label="Real users only"
            checked={hideInternal}
            onChange={(e) => setFilters({ real_only: e.target.checked ? '1' : '0' })}
          />
          Real users only
        </label>
        <span className="cb-links">
          <Link to="/admin/teams">Manage teams</Link>
          <Link to="/admin/teams?tab=unmapped">Unmapped users</Link>
        </span>
      </div>

      {report.isLoading && <Spinner label="Loading report" />}
      {report.error && <ErrorState error={report.error} onRetry={() => void report.refetch()} />}
      {data && (
        <>
          <div className="cb-tiles">
            <StatTile label="Allocated" value={fmtUsd(data.totals.allocated)} />
            <StatTile label={data.allocate_idle ? 'Idle capacity (spread across teams)' : UNALLOCATED_LABEL} value={fmtUsd(data.totals.idle)} />
            <StatTile label="Cluster cost" value={fmtUsd(data.totals.cluster)} />
            <StatTile label="Queries" value={fmtNumber(data.rows.reduce((n, r) => n + r.queries, 0))} />
          </div>
          <DataTable<ReportRow>
            columns={columns}
            rows={displayRows(data)}
            csvName={false}
            height={360}
            emptyText="No cost recorded for this month"
            onRowClick={groupBy === 'team' ? (row) => setDrillTeam(row.key === UNALLOCATED_LABEL ? null : row.key) : undefined}
          />
          {hideInternal && data.hidden && data.hidden.teams.length > 0 && (
            <p className="cb-note">
              Hiding internal teams ({data.hidden.teams.join(', ')}): {fmtUsd(data.hidden.cost_usd)} and {fmtNumber(data.hidden.queries)} queries.
            </p>
          )}
          <p className="cb-note">
            {groupBy === 'team' ? 'Click a team to drill down. ' : ''}
            {data.allocate_idle
              ? 'Idle cluster capacity is spread across teams in proportion to their usage (included in each team cost).'
              : 'Idle cluster capacity is shown as Unallocated capacity and is not charged to any team.'}
          </p>
        </>
      )}

      <SnapshotsPanel />
      <DrillDrawer key={drillTeam ?? ''} team={drillTeam} period={period} onClose={() => setDrillTeam(null)} />
    </div>
  );
}
