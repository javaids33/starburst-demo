import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, useFeatureInstalled } from '../../shell/api';
import {
  DataTable,
  EmptyState,
  ErrorState,
  PageHeader,
  Spinner,
  StatTile,
  StatusBadge,
  type Column,
} from '../../shell/components';
import { compareRuns, isRunning, pct, type CaseComparison, type EvalResult, type EvalRun, type EvalRunDetail, scored } from './model';

interface RunPage {
  items: EvalRun[];
  total: number;
}

interface ProviderStatus {
  configured: boolean;
  provider: string | null;
  model: string | null;
  message: string | null;
}

const KEY = ['nl2sql_eval'] as const;

export default function NL2SQLEvalPage() {
  const installed = useFeatureInstalled('nl2sql_eval');
  if (!installed) {
    return (
      <div>
        <PageHeader title="NL2SQL eval" subtitle="Scores the NL-to-SQL assistant against tpch gold queries" />
        <EmptyState
          title="NL2SQL evaluation is not available"
          description="Enable the nl2sql_eval feature on the API (it requires nl2sql_assistant)."
        />
      </div>
    );
  }
  return <EvalView />;
}

function EvalView() {
  const qc = useQueryClient();
  const [aId, setAId] = useState<string>('');
  const [bId, setBId] = useState<string>('');

  const runs = useQuery({
    queryKey: [...KEY, 'runs'],
    queryFn: () => api.get<RunPage>('/nl2sql_eval/runs', { limit: 100 }),
    refetchInterval: (q) => (q.state.data?.items.some((r) => isRunning(r.state)) ? 2000 : false),
  });

  const provider = useQuery({
    queryKey: [...KEY, 'status'],
    queryFn: () => api.get<ProviderStatus>('/nl2sql_eval/status'),
  });
  const noProvider = provider.data !== undefined && !provider.data.configured;

  const items = useMemo(() => runs.data?.items ?? [], [runs.data]);

  // default selection: newest run as A, the one before it as B
  useEffect(() => {
    if (!aId && items.length) setAId(items[0].id);
    if (!bId && items.length > 1) setBId(items[1].id);
  }, [items, aId, bId]);

  const anyRunning = items.some((r) => isRunning(r.state));

  const start = useMutation({
    mutationFn: () => api.post<{ id: string }>('/nl2sql_eval/runs', {}),
    onSuccess: (r) => {
      setAId(r.id);
      void qc.invalidateQueries({ queryKey: KEY });
    },
  });

  return (
    <div>
      <PageHeader
        title="NL2SQL eval"
        subtitle="Asks the assistant every seeded question, runs gold and generated SQL read-only on tpch.tiny, and compares results"
        actions={
          <button type="button" onClick={() => start.mutate()} disabled={start.isPending || anyRunning || noProvider}>
            {anyRunning ? 'Run in progress\u2026' : 'Start run'}
          </button>
        }
      />
      {noProvider && (
        <p role="alert">
          No LLM provider is configured, so runs cannot be started. {provider.data?.message ?? 'Set CONSOLE_LLM_PROVIDER.'}
        </p>
      )}
      {start.isError && <ErrorState error={start.error} />}
      {runs.isLoading && <Spinner label="Loading runs" />}
      {runs.isError && <ErrorState error={runs.error} onRetry={() => void runs.refetch()} />}
      {runs.data && items.length === 0 && (
        <EmptyState title="No runs yet" description="Start a run to score the assistant on the 30 seeded cases." />
      )}
      {items.length > 0 && (
        <>
          <RunPickers items={items} aId={aId} bId={bId} onA={setAId} onB={setBId} />
          <RunsTable items={items} onPick={setAId} />
          <Compare aId={aId} bId={bId} />
        </>
      )}
    </div>
  );
}

function RunPickers(props: {
  items: EvalRun[];
  aId: string;
  bId: string;
  onA: (id: string) => void;
  onB: (id: string) => void;
}) {
  const label = (r: EvalRun) => `${new Date(r.started_at ?? '').toLocaleString()} (${r.state})`;
  return (
    <div style={{ display: 'flex', gap: 16, alignItems: 'center', margin: '8px 0', flexWrap: 'wrap' }}>
      <label>
        Run A (baseline){' '}
        <select aria-label="Run A" value={props.aId} onChange={(e) => props.onA(e.target.value)}>
          {props.items.map((r) => (
            <option key={r.id} value={r.id}>
              {label(r)}
            </option>
          ))}
        </select>
      </label>
      <label>
        Run B (compare){' '}
        <select aria-label="Run B" value={props.bId} onChange={(e) => props.onB(e.target.value)}>
          <option value="">none</option>
          {props.items.map((r) => (
            <option key={r.id} value={r.id}>
              {label(r)}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}

const RUN_COLUMNS: Column<EvalRun & Record<string, unknown>>[] = [
  { key: 'started_at', label: 'Started', type: 'time' },
  { key: 'state', label: 'State', render: (v) => <StatusBadge state={String(v)} /> },
  { key: 'provider', label: 'Provider' },
  { key: 'model', label: 'Model' },
  { key: 'total', label: 'Cases', type: 'number' },
  { key: 'accuracy', label: 'Accuracy', type: 'number', render: (v, row) => pct(scored(row as unknown as EvalRun) ? (v as number | null) : null) },
  { key: 'validated_rate', label: 'Validated', type: 'number', render: (v, row) => pct(scored(row as unknown as EvalRun) ? (v as number | null) : null) },
  { key: 'avg_latency_ms', label: 'Avg latency (ms)', type: 'number', render: (v) => (v == null ? '\u2014' : Math.round(v as number)) },
  { key: 'run_as', label: 'Run as' },
];

function RunsTable({ items, onPick }: { items: EvalRun[]; onPick: (id: string) => void }) {
  return (
    <DataTable
      columns={RUN_COLUMNS as Column[]}
      rows={items as unknown as Record<string, unknown>[]}
      onRowClick={(row) => onPick(String((row as unknown as EvalRun).id))}
      height={220}
      csvName="nl2sql-eval-runs"
      emptyText="No runs"
    />
  );
}

function Compare({ aId, bId }: { aId: string; bId: string }) {
  const a = useRun(aId);
  const b = useRun(bId);
  if (!aId) return null;
  if (a.isLoading) return <Spinner label="Loading run" />;
  if (a.isError) return <ErrorState error={a.error} />;
  if (!a.data) return null;
  return (
    <div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: 12, margin: '12px 0' }}>
        <StatTile label="A accuracy" value={pct(scored(a.data) ? a.data.accuracy : null)} />
        <StatTile label="A validated" value={pct(scored(a.data) ? a.data.validated_rate : null)} />
        {bId && b.data && (
          <>
            <StatTile label="B accuracy" value={pct(scored(b.data) ? b.data.accuracy : null)} delta={delta(a.data.accuracy, b.data.accuracy)} />
            <StatTile label="B validated" value={pct(scored(b.data) ? b.data.validated_rate : null)} />
          </>
        )}
      </div>
      {a.data.error && <p role="alert">Run A failed: {a.data.error}</p>}
      {bId && b.data ? <CompareTable a={a.data.results} b={b.data.results} /> : <ResultsTable results={a.data.results} />}
    </div>
  );
}

function delta(a: number | null, b: number | null): number | undefined {
  if (a == null || b == null) return undefined;
  return Math.round((b - a) * 1000) / 10;
}

function useRun(id: string) {
  return useQuery({
    queryKey: [...KEY, 'run', id],
    queryFn: () => api.get<EvalRunDetail>(`/nl2sql_eval/runs/${encodeURIComponent(id)}`),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data && isRunning(q.state.data.state) ? 2000 : false),
  });
}

const RESULT_COLUMNS: Column<Record<string, unknown>>[] = [
  { key: 'case_id', label: 'Case', width: 90 },
  { key: 'question', label: 'Question', width: 320 },
  { key: 'match', label: 'Match', render: (v) => (v ? 'yes' : 'no') },
  { key: 'validated', label: 'Validated', render: (v) => (v ? 'yes' : 'no') },
  { key: 'generated_sql', label: 'Generated SQL', width: 420 },
  { key: 'error', label: 'Error', width: 260 },
];

function ResultsTable({ results }: { results: EvalResult[] }) {
  return (
    <DataTable
      columns={RESULT_COLUMNS}
      rows={results as unknown as Record<string, unknown>[]}
      height={420}
      csvName="nl2sql-eval-results"
      emptyText="No results yet"
    />
  );
}

const COMPARE_COLUMNS: Column<Record<string, unknown>>[] = [
  { key: 'case_id', label: 'Case', width: 90 },
  { key: 'question', label: 'Question', width: 300 },
  { key: 'verdict', label: 'Change' },
  { key: 'aMatch', label: 'A match', render: (v) => (v === null ? '\u2014' : v ? 'yes' : 'no') },
  { key: 'bMatch', label: 'B match', render: (v) => (v === null ? '\u2014' : v ? 'yes' : 'no') },
  { key: 'bSql', label: 'B generated SQL', width: 380 },
];

function CompareTable({ a, b }: { a: EvalResult[]; b: EvalResult[] }) {
  const rows = useMemo(
    () =>
      compareRuns(a, b).map((c: CaseComparison) => ({
        case_id: c.case_id,
        question: c.question,
        verdict: c.verdict,
        aMatch: c.a ? c.a.match : null,
        bMatch: c.b ? c.b.match : null,
        bSql: c.b?.generated_sql ?? c.b?.error ?? '',
      })),
    [a, b],
  );
  return (
    <DataTable columns={COMPARE_COLUMNS} rows={rows} height={420} csvName="nl2sql-eval-compare" emptyText="No cases" />
  );
}
