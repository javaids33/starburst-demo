import { Suspense } from 'react';
import { Link, useParams } from 'react-router-dom';
import { getFeaturePanels } from '../../shell/extensions';
import { useFeatureInstalled } from '../../shell/api';
import {
  DataTable,
  EmptyState,
  ErrorState,
  KeyValueList,
  PageHeader,
  RelativeTime,
  Sparkline,
  Spinner,
  StatusBadge,
  SqlBlock,
  Tabs,
  fmtDuration,
  useToast,
  type Column,
} from '../../shell/components';
import { durationSeries, failureSummary, freshnessOf, mvFqn, REFRESH_MODE_LABEL, type Mv, type Refresh, type StalenessSource } from './lib';
import { useMv, useRefreshNow, useRefreshes, useStaleness } from './api';
import { ScheduleTab } from './ScheduleTab';
import { TrustSummary } from './TrustBadge';

export function MvDetail() {
  const { id = '' } = useParams();
  const mvId = Number(id);
  const mv = useMv(mvId);
  if (!Number.isInteger(mvId) || mvId <= 0) return <EmptyState title="Materialized view not found" />;
  if (mv.isLoading) return <Spinner label="Loading materialized view" />;
  if (mv.error) {
    const status = (mv.error as { status?: number }).status;
    if (status === 404) return <EmptyState title="Materialized view not found" description={<Link to="/workflows/mvs">Back to the list</Link>} />;
    return <ErrorState error={mv.error} onRetry={() => void mv.refetch()} />;
  }
  if (!mv.data) return <EmptyState title="Materialized view not found" />;
  return <MvDetailView mv={mv.data} />;
}

export function MvDetailView({ mv }: { mv: Mv }) {
  const fqn = mvFqn(mv);
  const staleness = useStaleness(mv.id);
  const refreshNow = useRefreshNow(mv.id);
  const toast = useToast();
  const schedulesOn = useFeatureInstalled('schedules');
  const panels = getFeaturePanels('mv.detail');
  const freshness = freshnessOf(staleness.data);
  const failure = failureSummary(staleness.data, mv.live_version);

  const onRefresh = () =>
    refreshNow.mutate(undefined, {
      onSuccess: () => toast.success(`Refresh started for ${fqn}`),
      onError: (e) => toast.error(`Refresh failed to start: ${(e as Error).message}`),
    });

  const tabs = [
    { id: 'overview', label: 'Overview', content: <Overview mv={mv} sources={staleness.data?.sources} sourcesError={staleness.error} /> },
    { id: 'definition', label: 'Definition', content: <SqlBlock sql={mv.definition_sql} height={320} /> },
    { id: 'refreshes', label: 'Refresh history', content: <RefreshHistory mvId={mv.id} /> },
    {
      id: 'schedule',
      label: 'Schedule',
      content: schedulesOn ? <ScheduleTab mvId={mv.id} fqn={fqn} /> : <EmptyState title="Schedules are not installed" description="Install the schedules feature to run this MV on a cron." />,
    },
  ];

  return (
    <div>
      <PageHeader
        title={fqn}
        subtitle={mv.description ?? 'Managed materialized view'}
        actions={
          <>
            <Link className="sk-btn" to="/workflows/mvs">
              All MVs
            </Link>
            <button type="button" className="sk-btn" onClick={onRefresh} disabled={refreshNow.isPending}>
              {refreshNow.isPending ? 'Starting...' : 'Refresh now'}
            </button>
          </>
        }
      />
      {mv.trust && (
        <div style={{ margin: '0 0 12px', padding: '8px 12px', border: '1px solid var(--sk-border, #ccc)', borderRadius: 4 }}>
          <TrustSummary trust={mv.trust} />
        </div>
      )}
      <div style={{ display: 'flex', gap: 12, alignItems: 'center', marginBottom: 12, flexWrap: 'wrap' }}>
        {staleness.isLoading ? <Spinner label="Checking freshness" /> : <StatusBadge state={freshness} />}
        <span className="sk-muted">live v{mv.live_version ?? '-'}</span>
        <span className="sk-muted">
          updated <RelativeTime value={mv.updated_at} />
        </span>
      </div>
      {failure && (
        <div role="alert" className="sk-banner-error" style={{ margin: '0 0 12px', padding: '8px 12px', border: '1px solid var(--sk-danger, #c0392b)', borderRadius: 4, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
          {failure}
          {staleness.data?.last_failure?.at && (
            <>
              {' '}
              (<RelativeTime value={staleness.data.last_failure.at} />)
            </>
          )}
        </div>
      )}
      <Tabs urlParam="tab" tabs={tabs} />
      {panels.map((p) => (
        <section key={p.id} style={{ marginTop: 16 }}>
          <Suspense fallback={<Spinner />}>
            <p.Component mvId={mv.id} mvFqn={fqn} mv={mv} />
          </Suspense>
        </section>
      ))}
    </div>
  );
}

function Overview({ mv, sources, sourcesError }: { mv: Mv; sources?: StalenessSource[]; sourcesError: unknown }) {
  const sourceCols: Column<StalenessSource>[] = [
    { key: 'fqn', label: 'Source', render: (v) => <span style={{ overflowWrap: 'anywhere' }}>{String(v)}</span> },
    { key: 'stored', label: 'Stored snapshot' },
    { key: 'head', label: 'Head snapshot' },
  ];
  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <KeyValueList
        items={[
          { label: 'Refresh mode', value: REFRESH_MODE_LABEL[mv.refresh_mode] ?? mv.refresh_mode },
          { label: 'Incremental key', value: mv.incremental_key },
          { label: 'Created by', value: mv.owner },
          { label: 'Team', value: mv.team },
          { label: 'Live version', value: mv.live_version },
          { label: 'Versions kept', value: mv.keep_versions },
          { label: 'Job', value: mv.job_id },
          { label: 'Depends on', value: mv.depends_on?.length ? mv.depends_on.join(', ') : null },
          { label: 'Created', value: <RelativeTime value={mv.created_at} /> },
          { label: 'Updated', value: <RelativeTime value={mv.updated_at} /> },
        ]}
      />
      <div>
        <h3>Source snapshots</h3>
        {sourcesError ? (
          <ErrorState error={sourcesError} />
        ) : sources && sources.length > 0 ? (
          <DataTable<StalenessSource> columns={sourceCols} rows={sources} csvName={false} />
        ) : (
          <span className="sk-muted">No source snapshots recorded yet.</span>
        )}
      </div>
    </div>
  );
}

function RefreshHistory({ mvId }: { mvId: number }) {
  const refreshes = useRefreshes(mvId);
  if (refreshes.isLoading) return <Spinner label="Loading refresh history" />;
  if (refreshes.error) return <ErrorState error={refreshes.error} onRetry={() => void refreshes.refetch()} />;
  const items: Refresh[] = refreshes.data?.items ?? [];
  const series = durationSeries(items);
  const cols: Column<Refresh>[] = [
    { key: 'started_at', label: 'Started', type: 'time', render: (v) => (v ? <RelativeTime value={String(v)} /> : '-') },
    { key: 'state', label: 'State', render: (v) => <StatusBadge state={String(v)} /> },
    { key: 'duration_s', label: 'Duration', type: 'duration', render: (v) => fmtDuration(typeof v === 'number' ? v : null) },
    { key: 'rows_written', label: 'Rows written', type: 'number' },
    { key: 'physical_table', label: 'Physical table' },
    { key: 'error', label: 'Error', render: (v) => (v ? <span title={String(v)} style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', minWidth: 280, display: 'inline-block' }}>{String(v)}</span> : '') },
  ];
  return (
    <div style={{ display: 'grid', gap: 12 }}>
      <div className="sk-muted" style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        Duration trend
        {series.length > 1 ? <Sparkline values={series} width={160} height={24} area /> : <span>not enough finished refreshes</span>}
      </div>
      {items.length === 0 ? (
        <EmptyState title="No refreshes yet" description="Use Refresh now to build the first version." />
      ) : (
        <DataTable columns={cols} rows={items} csvName="mv-refreshes" />
      )}
    </div>
  );
}
