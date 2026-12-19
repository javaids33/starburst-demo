import { useMemo } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useFeatureInstalled } from "../../shell/api";
import {
  DataTable,
  ErrorState,
  EmptyState,
  PageHeader,
  Spinner,
  StatTile,
  TimeSeriesChart,
  fmtDuration,
  fmtNumber,
  type Column,
} from "../../shell/components";
import { OptionalPanels, num } from "./OptionalPanels";
import {
  RANGES,
  type Range,
  type RecentFailure,
  type TopError,
  type TopSource,
  type TopUser,
  useClusterSummary,
  useOverview,
} from "./overview";
import "./obs.css";

function parseRange(v: string | null): Range {
  return (RANGES as readonly string[]).includes(v ?? "") ? (v as Range) : "24h";
}

function pct(rate: number | null): string {
  return rate == null ? "\u2014" : `${(rate * 100).toFixed(1)}%`;
}

function hourLabel(iso: string, range: Range): string {
  const d = new Date(iso);
  return range === "7d"
    ? d.toLocaleString(undefined, {
        month: "numeric",
        day: "numeric",
        hour: "2-digit",
      })
    : d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

const ERROR_COLUMNS: Column<TopError & Record<string, unknown>>[] = [
  { key: "error_code", label: "Error code" },
  { key: "error_type", label: "Type" },
  { key: "count", label: "Failures", type: "number" },
];

const USER_COLUMNS: Column<TopUser & Record<string, unknown>>[] = [
  { key: "user_name", label: "User" },
  { key: "cpu_s", label: "CPU", type: "duration" },
  { key: "queries", label: "Queries", type: "number" },
];

const SOURCE_COLUMNS: Column<TopSource & Record<string, unknown>>[] = [
  { key: "source", label: "Source" },
  { key: "queries", label: "Queries", type: "number" },
  { key: "failed", label: "Failed", type: "number" },
];

export default function Page() {
  const [params, setParams] = useSearchParams();
  const range = parseRange(params.get("since"));
  const navigate = useNavigate();
  const clusterInstalled = useFeatureInstalled("cluster_overview");
  const excludePlatform = params.get("platform") !== "show";
  const overview = useOverview(range, excludePlatform);
  const cluster = useClusterSummary(clusterInstalled);
  const data = overview.data;

  const chartData = useMemo(
    () =>
      (data?.queries_per_hour ?? []).map((p) => ({
        label: hourLabel(p.bucket, range),
        succeeded: p.total - p.failed,
        failed: p.failed,
      })),
    [data, range],
  );

  const failureColumns: Column<RecentFailure & Record<string, unknown>>[] = [
    {
      key: "query_id",
      label: "Query",
      render: (v) => (
        <Link to={`/insights/queries/${encodeURIComponent(String(v))}`}>
          {String(v).slice(0, 12)}
        </Link>
      ),
    },
    { key: "end_time", label: "Ended", type: "time" },
    { key: "user_name", label: "User" },
    { key: "source", label: "Source" },
    { key: "error_code", label: "Error" },
    { key: "wall_s", label: "Wall", type: "duration" },
    { key: "sql", label: "SQL" },
  ];

  return (
    <div className="obs-page">
      <PageHeader
        title="Overview"
        subtitle="Query activity, failures and cluster health for the selected range. Refreshes every 30 seconds."
        actions={
          <>
            <label className="obs-toggle">
              <input
                type="checkbox"
                checked={excludePlatform}
                onChange={(e) =>
                  setParams(
                    (prev) => {
                      const next = new URLSearchParams(prev);
                      if (e.target.checked) next.delete("platform");
                      else next.set("platform", "show");
                      return next;
                    },
                    { replace: true },
                  )
                }
              />{" "}
              Exclude console-* sources
            </label>
            <div className="obs-range" role="group" aria-label="Time range">
              {RANGES.map((r) => (
                <button
                  key={r}
                  type="button"
                  aria-pressed={r === range}
                  className="obs-range-btn"
                  onClick={() =>
                    setParams(
                      (prev) => {
                        const next = new URLSearchParams(prev);
                        next.set("since", r);
                        return next;
                      },
                      { replace: true },
                    )
                  }
                >
                  {r}
                </button>
              ))}
            </div>
          </>
        }
      />

      {overview.isLoading && <Spinner label="Loading overview" />}
      {overview.error != null && (
        <ErrorState
          error={overview.error}
          onRetry={() => void overview.refetch()}
        />
      )}

      {data && (
        <>
          <div className="obs-tiles" data-testid="kpis">
            <StatTile
              label="Queries"
              value={fmtNumber(data.kpis.queries)}
              href="/insights/queries"
            />
            <StatTile
              label="Failure rate"
              value={pct(data.kpis.failure_rate)}
              href="/insights/queries"
            />
            <StatTile
              label="p95 wall time"
              value={fmtDuration(data.kpis.p95_wall_s)}
              href="/insights/queries"
            />
            <StatTile
              label="Active users"
              value={fmtNumber(data.kpis.active_users)}
              href="/insights/queries"
            />
            {clusterInstalled && (
              <StatTile
                label="Running now"
                value={fmtNumber(num(cluster.data?.running))}
                href="/cluster"
              />
            )}
          </div>

          <section className="obs-card" aria-label="Queries per hour">
            <h2>Queries per hour</h2>
            {data.queries_per_hour.length === 0 ? (
              <EmptyState title="No queries in this range" />
            ) : (
              <TimeSeriesChart
                data={chartData}
                x="label"
                kind="bar"
                stacked
                height={220}
                series={[
                  {
                    key: "succeeded",
                    label: "Succeeded",
                    color: "var(--accent)",
                  },
                  { key: "failed", label: "Failed", color: "var(--danger)" },
                ]}
              />
            )}
          </section>

          <div className="obs-grid">
            <section className="obs-card" aria-label="Top error codes">
              <h2>Top error codes</h2>
              <DataTable
                columns={ERROR_COLUMNS}
                rows={
                  data.top_error_codes as (TopError & Record<string, unknown>)[]
                }
                height={240}
                csvName="obs-top-errors"
                emptyText="No failures in this range"
              />
            </section>
            <section className="obs-card" aria-label="Top users by CPU">
              <h2>Top users by CPU</h2>
              <DataTable
                columns={USER_COLUMNS}
                rows={data.top_users as (TopUser & Record<string, unknown>)[]}
                height={240}
                csvName="obs-top-users"
                emptyText="No activity in this range"
              />
            </section>
            <section className="obs-card" aria-label="Top sources">
              <h2>Top sources</h2>
              <DataTable
                columns={SOURCE_COLUMNS}
                rows={
                  data.top_sources as (TopSource & Record<string, unknown>)[]
                }
                height={240}
                csvName="obs-top-sources"
                emptyText="No activity in this range"
              />
            </section>
          </div>

          <section className="obs-card" aria-label="Recent failed queries">
            <h2>Last 10 failed queries</h2>
            <DataTable
              columns={failureColumns}
              rows={
                data.recent_failures as (RecentFailure &
                  Record<string, unknown>)[]
              }
              height={300}
              csvName="obs-recent-failures"
              emptyText="No failed queries in this range"
              onRowClick={(row) =>
                navigate(
                  `/insights/queries/${encodeURIComponent(String(row.query_id))}`,
                )
              }
            />
          </section>

          <OptionalPanels since={range} />
        </>
      )}
    </div>
  );
}
