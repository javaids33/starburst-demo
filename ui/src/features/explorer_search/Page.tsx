import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { DataTable, EmptyState, ErrorState, PageHeader, Spinner, type Column, type Row } from '../../shell/components';
import { openInEditor } from '../../shell/trino';
import { searchObjects, type SearchHit } from './api';
import { hitHref } from './model';

const COLUMNS: Column<Row>[] = [
  { key: 'type', label: 'Type', width: 90 },
  { key: 'name', label: 'Name', width: 220 },
  { key: 'fqn', label: 'Object', width: 320 },
  { key: 'comment', label: 'Comment' },
  { key: 'reads', label: 'Reads 30d', type: 'number', width: 100 },
  { key: 'score', label: 'Score', type: 'number', width: 90 },
];

function toRow(h: SearchHit): Row & { hit: SearchHit } {
  return {
    type: h.object_type,
    name: h.column_name ?? h.name,
    fqn: h.column_name ? `${h.fqn}.${h.column_name}` : h.fqn,
    comment: h.comment,
    reads: h.reads_30d,
    score: h.score,
    hit: h,
  };
}

/** Full-page search at /search?q=... (the topbar box is the usual entry point). */
export default function Page() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const q = (params.get('q') ?? '').trim();
  const query = useQuery({
    queryKey: ['explorer_search', 'page', q],
    queryFn: () => searchObjects({ q, limit: 100 }),
    enabled: q.length > 0,
  });
  const rows = useMemo(() => (query.data?.items ?? []).map(toRow), [query.data]);

  const open = (row: Row) => {
    const hit = (row as Row & { hit: SearchHit }).hit;
    if (hit.object_type === 'saved') {
      if (hit.saved?.sql) {
        openInEditor(navigate, hit.saved.sql, {
          catalog: hit.saved.catalog ?? undefined,
          schema: hit.saved.schema_name ?? undefined,
        });
      }
      return;
    }
    const href = hitHref(hit);
    if (href) navigate(href);
  };

  return (
    <div className="es-page">
      <PageHeader title="Search" subtitle="Tables, views, columns and saved queries, ranked by popularity" />
      <form
        className="es-page-form"
        onSubmit={(e) => {
          e.preventDefault();
          const next = String(new FormData(e.currentTarget).get('q') ?? '').trim();
          setParams(next ? { q: next } : {});
        }}
      >
        <input name="q" className="es-input" defaultValue={q} placeholder="Search objects" aria-label="Search query" />
        <button type="submit">Search</button>
      </form>
      {q.length === 0 ? (
        <EmptyState title="Type a search" description="Matches tables, views, columns and saved queries." />
      ) : query.isLoading ? (
        <Spinner label="Searching" />
      ) : query.error ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title="No matches" description={`Nothing matches "${q}".`} />
      ) : (
        <DataTable columns={COLUMNS} rows={rows} onRowClick={open} height={520} csvName="search" />
      )}
    </div>
  );
}
