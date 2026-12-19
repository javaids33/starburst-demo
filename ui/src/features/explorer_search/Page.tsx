import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  DataTable,
  EmptyState,
  ErrorState,
  PageHeader,
  Spinner,
  type Column,
  type Row,
} from "../../shell/components";
import { openInEditor } from "../../shell/trino";
import {
  OBJECT_TYPES,
  searchObjects,
  type ObjectType,
  type SearchHit,
} from "./api";
import { GROUP_LABEL, hitHref, parseTypes } from "./model";

export const PAGE_SIZE = 50;

const COLUMNS: Column<Row>[] = [
  { key: "type", label: "Type", width: 90 },
  { key: "name", label: "Name", width: 220 },
  { key: "fqn", label: "Object", width: 320 },
  { key: "comment", label: "Comment" },
  { key: "reads", label: "Reads 30d", type: "number", width: 100 },
  { key: "score", label: "Score", type: "number", width: 90 },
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
  const q = (params.get("q") ?? "").trim();
  const types = parseTypes(params.get("types"));
  const offset = Math.max(0, Number(params.get("offset") ?? 0) || 0);
  const typesKey = types.join(",");
  const query = useQuery({
    queryKey: ["explorer_search", "page", q, typesKey, offset],
    queryFn: () => searchObjects({ q, types, limit: PAGE_SIZE, offset }),
    enabled: q.length > 0,
  });
  const rows = useMemo(
    () => (query.data?.items ?? []).map(toRow),
    [query.data],
  );

  const update = (next: {
    q?: string;
    types?: ObjectType[];
    offset?: number;
  }) => {
    const nq = next.q ?? q;
    const nt = next.types ?? types;
    const out: Record<string, string> = {};
    if (nq) out.q = nq;
    if (nt.length) out.types = nt.join(",");
    if (next.offset) out.offset = String(next.offset);
    setParams(out);
  };
  const toggle = (t: ObjectType) =>
    update({
      types: types.includes(t) ? types.filter((x) => x !== t) : [...types, t],
      offset: 0,
    });
  const total = query.data?.total ?? 0;

  const open = (row: Row) => {
    const hit = (row as Row & { hit: SearchHit }).hit;
    if (hit.object_type === "saved") {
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
      <PageHeader
        title="Search"
        subtitle="Tables, views, columns and saved queries, ranked by popularity"
      />
      <form
        className="es-page-form"
        onSubmit={(e) => {
          e.preventDefault();
          const next = String(
            new FormData(e.currentTarget).get("q") ?? "",
          ).trim();
          update({ q: next, offset: 0 });
        }}
      >
        <input
          name="q"
          className="es-input"
          defaultValue={q}
          placeholder="Search objects"
          aria-label="Search query"
        />
        <button type="submit">Search</button>
      </form>
      <div className="es-chips" role="group" aria-label="Filter by type">
        <button
          type="button"
          className={`es-chip${types.length === 0 ? " es-chip-on" : ""}`}
          onClick={() => update({ types: [], offset: 0 })}
        >
          All
        </button>
        {OBJECT_TYPES.map((t) => (
          <button
            key={t}
            type="button"
            aria-pressed={types.includes(t)}
            className={`es-chip${types.includes(t) ? " es-chip-on" : ""}`}
            onClick={() => toggle(t)}
          >
            {GROUP_LABEL[t]}
          </button>
        ))}
        <span className="es-hint">
          Tokens: tag:pii owner:alice team:data-eng domain:sales
        </span>
      </div>
      {q.length === 0 ? (
        <EmptyState
          title="Type a search"
          description="Matches tables, views, columns and saved queries."
        />
      ) : query.isLoading ? (
        <Spinner label="Searching" />
      ) : query.error ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState
          title="No matches"
          description={`Nothing matches "${q}".`}
        />
      ) : (
        <>
          <DataTable
            columns={COLUMNS}
            rows={rows}
            onRowClick={open}
            height={520}
            csvName="search"
          />
          <div className="es-pager">
            <button
              type="button"
              disabled={offset === 0}
              onClick={() =>
                update({ offset: Math.max(0, offset - PAGE_SIZE) })
              }
            >
              Previous
            </button>
            <span>
              {offset + 1}-{offset + rows.length} of {total}
            </span>
            <button
              type="button"
              disabled={offset + rows.length >= total}
              onClick={() => update({ offset: offset + PAGE_SIZE })}
            >
              Next
            </button>
          </div>
        </>
      )}
    </div>
  );
}
