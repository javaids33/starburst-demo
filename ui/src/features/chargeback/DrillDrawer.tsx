import { useState } from 'react';
import { DataTable, Drawer, EmptyState, ErrorState, Spinner, fmtBytes, fmtDuration, fmtNumber, fmtUsd, type Column } from '../../shell/components';
import { ErrorBoundary } from '../../shell/layout/ErrorBoundary';
import { useDrill } from './hooks';
import type { DrillQuery, DrillUser } from './model';

const userColumns: Column<DrillUser>[] = [
  { key: 'user', label: 'User' },
  { key: 'queries', label: 'Queries', type: 'number' },
  { key: 'cpu_s', label: 'CPU', type: 'duration' },
  { key: 'scan_bytes', label: 'Scanned', type: 'bytes' },
  { key: 'cost_usd', label: 'Cost', type: 'number', render: (v) => fmtUsd(v as number) },
];

const queryColumns: Column<DrillQuery>[] = [
  { key: 'query_id', label: 'Query' },
  { key: 'end_time', label: 'Finished', type: 'time' },
  { key: 'cpu_s', label: 'CPU', type: 'duration', render: (v) => (v == null ? '-' : fmtDuration(v as number)) },
  { key: 'scan_bytes', label: 'Scanned', type: 'bytes', render: (v) => (v == null ? '-' : fmtBytes(v as number)) },
  { key: 'cost_usd', label: 'Cost', type: 'number', render: (v) => fmtUsd(v as number) },
];

/** Team -> users -> queries drill-down for one team and period. */
export function DrillDrawer(props: { team: string | null; period: string; onClose: () => void }) {
  return (
    <ErrorBoundary resetKey={`${props.team ?? ''}|${props.period}`}>
      <DrillDrawerBody {...props} />
    </ErrorBoundary>
  );
}

function DrillDrawerBody({ team, period, onClose }: { team: string | null; period: string; onClose: () => void }) {
  const drill = useDrill(team, period);
  const [user, setUser] = useState<DrillUser | null>(null);

  return (
    <Drawer open={team != null} onClose={onClose} title={team ? `Team ${team}: ${period}` : 'Team drill-down'} width={720}>
      {drill.isLoading && <Spinner label="Loading team detail" />}
      {drill.error && <ErrorState error={drill.error} onRetry={() => void drill.refetch()} />}
      {drill.data &&
        ((drill.data.users ?? []).length === 0 ? (
          <EmptyState title="No queries" description={`No cost recorded for ${team} in ${period}.`} />
        ) : (
          <div className="cb-drill">
            <DataTable<DrillUser>
              columns={userColumns}
              rows={drill.data.users}
              csvName={false}
              height={260}
              onRowClick={(row) => setUser(row)}
              emptyText="No users"
            />
            {user && (
              <section aria-label="User queries">
                <h3 className="cb-subhead">
                  {user.user}: {fmtNumber(user.queries)} queries, {fmtDuration(user.cpu_s)} CPU, {fmtBytes(user.scan_bytes)} scanned
                </h3>
                {user.items && user.items.length > 0 ? (
                  <DataTable<DrillQuery> columns={queryColumns} rows={user.items} csvName={false} height={260} emptyText="No queries" />
                ) : (
                  <EmptyState title="No query detail" description="The report did not include individual queries for this user." />
                )}
              </section>
            )}
          </div>
        ))}
    </Drawer>
  );
}
