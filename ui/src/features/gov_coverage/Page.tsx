import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api, isNotInstalled, useFeatureInstalled } from '../../shell/api';
import {
  BarList,
  DataTable,
  EmptyState,
  ErrorState,
  FilterBar,
  PageHeader,
  Spinner,
  StatTile,
  errorMessage,
  pushToast,
  useUrlFilters,
  type Column,
} from '../../shell/components';
import {
  COVERAGE_FIELDS,
  FIELD_LABELS,
  FILL_FEATURES,
  useGaps,
  useSummary,
  type CoverageField,
  type FillResult,
  type GapItem,
  type SchemaAggregate,
} from './hooks';
import './gov_coverage.css';

const PAGE_SIZE = 100;
const FILL_LIMIT = 200;

const pct = (n: number) => `${n.toFixed(1)}%`;

const FILTER_DEFAULTS = { catalog: '', schema: '', missing: 'owner' };

function SchemaCoverage({ items }: { items: SchemaAggregate[] }) {
  const columns: Column<SchemaAggregate>[] = [
    { key: 'schema_fqn', label: 'Schema' },
    { key: 'tables', label: 'Tables', type: 'number' },
    ...COVERAGE_FIELDS.map((f) => ({
      key: f,
      label: FIELD_LABELS[f],
      type: 'number' as const,
      render: (_: unknown, row: SchemaAggregate) => pct(row.pct[f]),
    })),
    { key: 'overall_pct', label: 'Overall', type: 'number', render: (v) => pct(Number(v)) },
  ];
  return (
    <>
      <h3>Overall coverage per schema</h3>
      <BarList
        items={items.map((i) => ({ label: i.schema_fqn, value: i.overall_pct }))}
        format={(n) => pct(n)}
      />
      <DataTable columns={columns} rows={items} csvName="gov-coverage-schemas" emptyText="No tables in scope" />
    </>
  );
}

function GapTable({ rows }: { rows: GapItem[] }) {
  const columns: Column<GapItem>[] = [
    { key: 'fqn', label: 'Table' },
    { key: 'catalog', label: 'Catalog' },
    { key: 'schema_name', label: 'Schema' },
    { key: 'table_name', label: 'Table name' },
  ];
  return <DataTable columns={columns} rows={rows} csvName="gov-coverage-gaps" emptyText="No gaps for this filter" />;
}

export default function Page() {
  const qc = useQueryClient();
  const [filters, setFilters] = useUrlFilters(FILTER_DEFAULTS);
  const [lastFill, setLastFill] = useState<FillResult | null>(null);
  const missing = (COVERAGE_FIELDS as readonly string[]).includes(filters.missing)
    ? (filters.missing as CoverageField)
    : 'owner';

  const summary = useSummary(filters.catalog.trim().toLowerCase());
  const gaps = useGaps(missing, filters.schema.trim().toLowerCase(), filters.catalog.trim().toLowerCase(), PAGE_SIZE);

  const ownerInstalled = useFeatureInstalled(FILL_FEATURES[0]);
  const aiInstalled = useFeatureInstalled(FILL_FEATURES[1]);
  const anyFillInstalled = ownerInstalled || aiInstalled;

  const fill = useMutation({
    mutationFn: (fqns: string[]) => api.post<FillResult>('/gov_coverage/gaps/fill', { fqns }),
    onSuccess: (res) => {
      setLastFill(res);
      const statuses = Object.entries(res.features)
        .map(([id, f]) => `${id}: ${f.status}`)
        .join(', ');
      pushToast(`Fill requested for ${res.fqns.length} table(s). ${statuses}`, 'success');
      qc.invalidateQueries({ queryKey: ['gov_coverage'] });
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  if (summary.error && isNotInstalled(summary.error)) {
    return (
      <>
        <PageHeader title="Metadata coverage" />
        <EmptyState title="Coverage is not available" description="The governance inventory feature is not installed." />
      </>
    );
  }

  const visible = gaps.data?.items ?? [];
  const fillFqns = visible.slice(0, FILL_LIMIT).map((g) => g.fqn);

  return (
    <>
      <PageHeader
        title="Metadata coverage"
        subtitle="Share of tables with an owner, team, on-call, support channel, description and sensitivity decision (effective, with inheritance)."
      />

      <FilterBar
        fields={[
          { key: 'catalog', label: 'Catalog', type: 'text', placeholder: 'all catalogs' },
          { key: 'schema', label: 'Schema (catalog.schema)', type: 'text', placeholder: 'all schemas' },
          {
            key: 'missing',
            label: 'Gap field',
            type: 'select',
            options: COVERAGE_FIELDS.map((f) => ({ value: f, label: FIELD_LABELS[f] })),
          },
        ]}
        value={filters}
        onChange={(v) => setFilters(v)}
      />

      {summary.isLoading && <Spinner label="Loading coverage" />}
      {summary.error && !isNotInstalled(summary.error) && (
        <ErrorState error={summary.error} onRetry={() => summary.refetch()} />
      )}
      {summary.data && (
        <section aria-label="coverage summary">
          <div className="gov-coverage-tiles">
            <StatTile label="Overall" value={pct(summary.data.total.overall_pct)} />
            <StatTile label="Tables" value={summary.data.total.tables} />
            <StatTile label={FIELD_LABELS.owner} value={pct(summary.data.total.pct.owner)} />
            <StatTile label={FIELD_LABELS.sensitivity} value={pct(summary.data.total.pct.sensitivity)} />
          </div>
          {summary.data.total.tables === 0 ? (
            <EmptyState title="No tables in scope" description="Run the inventory refresh to crawl catalogs." />
          ) : (
            <SchemaCoverage items={summary.data.items} />
          )}
        </section>
      )}

      <section aria-label="coverage gaps">
        <h3>
          Gaps: tables missing {FIELD_LABELS[missing]} {gaps.data ? `(${gaps.data.total})` : ''}
        </h3>
        <div className="gov-coverage-bulk">
          <button
            type="button"
            disabled={!anyFillInstalled || fillFqns.length === 0 || fill.isPending}
            onClick={() => fill.mutate(fillFqns)}
          >
            Fill metadata for {fillFqns.length} table(s) shown
          </button>
          {!anyFillInstalled && (
            <span className="gov-coverage-note">
              Fill features not installed ({FILL_FEATURES.join(', ')}). Coverage is read-only.
            </span>
          )}
          <span className="gov-coverage-note">
            gov_owner_inference: {ownerInstalled ? 'installed' : 'not installed'} | gov_ai_fill:{' '}
            {aiInstalled ? 'installed' : 'not installed'}
          </span>
        </div>
        {lastFill && (
          <p className="gov-coverage-note" data-testid="gov-coverage-last-fill">
            Last fill: {Object.entries(lastFill.features).map(([id, f]) => `${id} ${f.status}`).join(', ')}
          </p>
        )}
        {gaps.isLoading && <Spinner label="Loading gaps" />}
        {gaps.error && <ErrorState error={gaps.error} onRetry={() => gaps.refetch()} />}
        {gaps.data && <GapTable rows={visible} />}
        {gaps.data && gaps.data.total > visible.length && (
          <p className="gov-coverage-note">Showing the first {visible.length} of {gaps.data.total} gaps.</p>
        )}
      </section>
    </>
  );
}
