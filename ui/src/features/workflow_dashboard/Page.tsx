import { useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  DataTable,
  EmptyState,
  ErrorState,
  PageHeader,
  RelativeTime,
  Spinner,
  StatTile,
  TimeSeriesChart,
  fmtDuration,
  fmtNumber,
  fmtUsd,
  type ChartSeries,
  type Column,
} from '../../shell/components';
import { isNotInstalled } from '../../shell/api';
import {
  WINDOWS,
  type FailingJob,
  type HeldNode,
  type HeldWorkflow,
  type JobDuration,
  type ScheduleMiss,
  type WorkflowCost,
  type WorkflowWindow,
  REFRESH_MS,
  useWorkflowSummary,
} from './api';
import './workflow_dashboard.css';

const STATE_SERIES: ChartSeries[] = [
  { key: 'succeeded', label: 'Succeeded', color: 'var(--success)' },
  { key: 'failed', label: 'Failed', color: 'var(--danger)' },
  { key: 'held', label: 'Held', color: 'var(--warn)' },
  { key: 'active', label: 'Queued / running', color: 'var(--info)' },
  { key: 'cancelled', label: 'Cancelled', color: 'var(--text-muted)' },
];

function parseWindow(v: string | null): WorkflowWindow {
  return (WINDOWS as readonly string[]).includes(v ?? '') ? (v as WorkflowWindow) : '24h';
}

function hourLabel(iso: string, range: WorkflowWindow): string {
  const d = new Date(iso);
  return range === '7d'
    ? d.toLocaleString(undefined, { month: 'numeric', day: 'numeric', hour: '2-digit' })
    : d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

function pct(rate: number | null): string {
  return rate == null ? '\u2014' : `${(rate * 100).toFixed(1)}%`;
}

const timeCell = (v: unknown) => (typeof v === 'string' && v ? <RelativeTime value={v} refreshMs={REFRESH_MS} /> : '\u2014');
const usdCell = (v: unknown) => (typeof v === 'number' ? fmtUsd(v) : '\u2014');

const FAILING_COLUMNS: Column<FailingJob & Record<string, unknown>>[] = [
  {
    key: 'job_name',
    label: 'Job',
    render: (v, r) => <Link to={`/workflows/jobs/${encodeURIComponent(String(r.job_id))}`}>{String(v)}</Link>,
  },
  { key: 'failed', label: 'Failed', type: 'number' },
  { key: 'runs', label: 'Runs', type: 'number' },
  { key: 'last_error', label: 'Last error', render: (v) => <span className="wd-mono">{v ? String(v).slice(0, 200) : '\u2014'}</span> },
  { key: 'last_failed_at', label: 'Last failure', render: timeCell },
];

const DURATION_COLUMNS: Column<JobDuration & Record<string, unknown>>[] = [
  { key: 'job_name', label: 'Job' },
  { key: 'runs', label: 'Runs', type: 'number' },
  { key: 'p50_s', label: 'p50', type: 'duration' },
  { key: 'p95_s', label: 'p95', type: 'duration' },
];

const HELD_NODE_COLUMNS: Column<HeldNode & Record<string, unknown>>[] = [
  { key: 'dag_name', label: 'Workflow' },
  { key: 'node_key', label: 'Node' },
  { key: 'job_name', label: 'Job', render: (v) => (v ? String(v) : '\u2014') },
  { key: 'hold_reason', label: 'Reason', render: (v) => <span className="wd-mono">{v ? String(v) : '\u2014'}</span> },
  { key: 'run_started_at', label: 'Run started', render: timeCell },
];

const COST_COLUMNS: Column<WorkflowCost & Record<string, unknown>>[] = [
  { key: 'name', label: 'Workflow' },
  { key: 'kind', label: 'Kind' },
  { key: 'runs', label: 'Runs', type: 'number' },
  { key: 'failed', label: 'Failed', type: 'number' },
  { key: 'queries', label: 'Queries', type: 'number' },
  { key: 'cpu_s', label: 'CPU', type: 'duration' },
  { key: 'physical_input_bytes', label: 'Input', type: 'bytes' },
  { key: 'written_bytes', label: 'Written', type: 'bytes' },
  { key: 'cost_usd', label: 'Cost', render: usdCell },
];

const MISS_COLUMNS: Column<ScheduleMiss & Record<string, unknown>>[] = [
  { key: 'schedule_name', label: 'Schedule' },
  { key: 'target_type', label: 'Target' },
  { key: 'target_name', label: 'Name' },
  { key: 'misses', label: 'Skipped', type: 'number' },
  { key: 'last_scheduled_for', label: 'Last missed', render: timeCell },
];

export default function Page() {
  const [params, setParams] = useSearchParams();
  const range = parseWindow(params.get('window'));
  const { data, error, isLoading, refetch } = useWorkflowSummary(range);

  const chartData = useMemo(
    () =>
      (data?.hourly ?? []).map((h) => {
        const s = h.by_state;
        return {
          label: hourLabel(h.bucket, range),
          succeeded: s.succeeded ?? 0,
          failed: s.failed ?? 0,
          held: s.held ?? 0,
          active: (s.queued ?? 0) + (s.running ?? 0),
          cancelled: s.cancelled ?? 0,
        };
      }),
    [data, range],
  );

  if (error) {
    if (isNotInstalled(error)) {
      return (
        <div className="wd-page">
          <EmptyState title="Workflow overview is not available" description="The jobs and dags features must be enabled on this server." />
        </div>
      );
    }
    return (
      <div className="wd-page">
        <PageHeader title="Workflows overview" />
        <ErrorState error={error} onRetry={() => void refetch()} />
      </div>
    );
  }
  if (isLoading || !data) return <Spinner label="Loading workflow overview" />;

  const t = data.totals;
  const empty = t.runs === 0;
  const heldWorkflows: HeldWorkflow[] = data.held_workflows;
  const misses = data.schedule_misses;

  return (
    <div className="wd-page">
      <PageHeader
        title="Workflows overview"
        subtitle={`Runs, failures and held workflows for the last ${range}. Refreshes every 15 seconds.`}
        actions={
          <div className="wd-window" role="group" aria-label="Time window">
            {WINDOWS.map((w) => (
              <button
                key={w}
                type="button"
                className="wd-window-btn"
                aria-pressed={w === range}
                onClick={() => setParams({ window: w })}
              >
                {w}
              </button>
            ))}
          </div>
        }
      />

      <div className="wd-tiles">
        <StatTile label="Runs" value={fmtNumber(t.runs)} href="/workflows/jobs/runs" />
        <StatTile label="Job runs" value={fmtNumber(data.by_kind.jobs.runs)} />
        <StatTile label="DAG runs" value={fmtNumber(data.by_kind.dags.runs)} />
        <StatTile label="Failed" value={fmtNumber(t.failed)} />
        <StatTile label="Failure rate" value={pct(t.failure_rate)} />
        <StatTile label="Held" value={fmtNumber(t.held)} />
      </div>

      {empty ? (
        <EmptyState title="No workflow runs in this window" description={`Nothing ran in the last ${range}. Runs from jobs and DAGs appear here.`} />
      ) : null}

      <div className="wd-panel wd-panel-wide">
        <h3>Runs per hour by state</h3>
        <TimeSeriesChart data={chartData} series={STATE_SERIES} x="label" kind="bar" stacked height={220} />
      </div>

      <div className="wd-grid">
        <div className="wd-panel">
          <h3>Failing jobs</h3>
          <DataTable<FailingJob & Record<string, unknown>>
            columns={FAILING_COLUMNS}
            rows={(data.failing_jobs ?? []) as (FailingJob & Record<string, unknown>)[]}
            height={240}
            csvName="failing-jobs"
            emptyText="No failing jobs in this window"
          />
        </div>

        <div className="wd-panel">
          <h3>Held workflows</h3>
          {heldWorkflows.length === 0 ? (
            <div className="wd-muted">No held workflows in this window.</div>
          ) : (
            <ul className="wd-link-list">
              {heldWorkflows.map((w) => (
                <li key={w.dag_id}>
                  <Link to={`/workflows/dags/${encodeURIComponent(w.dag_id)}`}>{w.dag_name}</Link>{' '}
                  <span className="wd-muted">
                    {w.held_nodes} held node{w.held_nodes === 1 ? '' : 's'} in {w.held_runs} run{w.held_runs === 1 ? '' : 's'}
                  </span>
                  {w.latest_run_id ? (
                    <>
                      {' '}
                      <span className="wd-muted">latest</span> <span className="wd-mono">{w.latest_run_id.slice(0, 8)}</span>
                    </>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="wd-panel wd-panel-wide">
          <h3>Held nodes and reasons</h3>
          <DataTable<HeldNode & Record<string, unknown>>
            columns={HELD_NODE_COLUMNS}
            rows={data.held_nodes as (HeldNode & Record<string, unknown>)[]}
            height={220}
            csvName="held-nodes"
            emptyText="No held nodes in this window"
          />
        </div>

        <div className="wd-panel">
          <h3>Job duration (succeeded and failed runs)</h3>
          <DataTable<JobDuration & Record<string, unknown>>
            columns={DURATION_COLUMNS}
            rows={data.job_durations as (JobDuration & Record<string, unknown>)[]}
            height={240}
            csvName="job-durations"
            emptyText="No finished job runs in this window"
          />
        </div>

        {misses.available ? (
          <div className="wd-panel">
            <h3>Schedule misses (skipped fires)</h3>
            <DataTable<ScheduleMiss & Record<string, unknown>>
              columns={MISS_COLUMNS}
              rows={misses.items as (ScheduleMiss & Record<string, unknown>)[]}
              height={240}
              csvName="schedule-misses"
              emptyText="No skipped schedule fires in this window"
            />
          </div>
        ) : null}

        <div className="wd-panel wd-panel-wide">
          <h3>CPU and cost per workflow{data.cost_available ? '' : ' (cost model not installed; cost shown as n/a)'}</h3>
          <DataTable<WorkflowCost & Record<string, unknown>>
            columns={COST_COLUMNS}
            rows={data.workflows as (WorkflowCost & Record<string, unknown>)[]}
            height={300}
            csvName="workflow-cost"
            emptyText="No workflow queries in this window"
          />
        </div>
      </div>

      <div className="wd-muted">
        Window {fmtDuration(Math.max(0, (Date.parse(data.to) - Date.parse(data.from)) / 1000))} ending{' '}
        <RelativeTime value={data.to} refreshMs={REFRESH_MS} />. Cost and CPU are summed from query events tagged with each run.
      </div>
    </div>
  );
}
