import {
  BarList,
  DataTable,
  EmptyState,
  ErrorState,
  Spinner,
  StatTile,
  TimeSeriesChart,
  fmtBytes,
  fmtNumber,
} from "../../shell/components";
import type { Column } from "../../shell/components";
import type { TableCtx } from "../../shell/extensions";
import { tableFqn, useColumnUsage, useTableUsage } from "./api";

const colCols: Column[] = [
  { key: "column_name", label: "Column" },
  { key: "queries", label: "Queries", type: "number" },
  { key: "users", label: "Users", type: "number" },
  { key: "last_used", label: "Last used", type: "time" },
];

export default function TableUsageTab({ table }: { table: TableCtx }) {
  const fqn = tableFqn(table);
  const usage = useTableUsage(fqn);
  const cols = useColumnUsage(fqn);
  if (usage.isLoading) return <Spinner label="Loading usage" />;
  if (usage.error)
    return <ErrorState error={usage.error} onRetry={() => usage.refetch()} />;
  const u = usage.data;
  if (!u || u.totals.queries === 0)
    return (
      <EmptyState
        title="No recorded usage"
        description="No queries read this table in the last 90 days."
      />
    );
  return (
    <div className="sk-stack">
      <div className="sk-tiles">
        <StatTile label="Queries (90d)" value={fmtNumber(u.totals.queries)} />
        <StatTile label="Users" value={fmtNumber(u.totals.users)} />
        <StatTile label="Bytes read" value={fmtBytes(u.totals.bytes_read)} />
      </div>
      <TimeSeriesChart
        data={u.series}
        x="day"
        series={[
          { key: "queries", label: "Queries" },
          { key: "users", label: "Users" },
        ]}
        kind="bar"
        height={200}
      />
      <div className="sk-row-2">
        <div>
          <h4>Top users</h4>
          <BarList
            items={u.top_users.map((t) => ({
              label: t.user_name,
              value: t.queries,
            }))}
          />
        </div>
        {(u.by_tool?.length ?? 0) > 0 && (
          <div data-testid="usage-tools">
            <h4>Tools</h4>
            <BarList
              items={(u.by_tool ?? []).map((w) => ({
                label: w.tool,
                value: w.queries,
              }))}
            />
          </div>
        )}
        {(u.by_team?.length ?? 0) > 0 && (
          <div data-testid="usage-teams">
            <h4>Teams</h4>
            <BarList
              items={(u.by_team ?? []).map((w) => ({
                label: w.team,
                value: w.queries,
              }))}
            />
          </div>
        )}
        {u.workload_types.length > 0 && (
          <div>
            <h4>Workload types</h4>
            <BarList
              items={u.workload_types.map((w) => ({
                label: w.workload_type,
                value: w.queries,
              }))}
            />
          </div>
        )}
      </div>
      <h4>Columns</h4>
      {cols.data && (
        <DataTable
          columns={colCols}
          rows={cols.data.items as unknown as Record<string, unknown>[]}
          height={240}
          csvName={false}
          emptyText="No column usage"
        />
      )}
    </div>
  );
}
