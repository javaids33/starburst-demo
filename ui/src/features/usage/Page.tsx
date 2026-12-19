import { useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { api } from "../../shell/api";
import {
  BarList,
  ConfirmDialog,
  DataTable,
  Drawer,
  EmptyState,
  ErrorState,
  Modal,
  PageHeader,
  Sparkline,
  Spinner,
  StatTile,
  Tabs,
  TimeSeriesChart,
  fmtBytes,
  fmtNumber,
  pushToast,
} from "../../shell/components";
import type { Column, Row } from "../../shell/components";
import {
  useProductUsage,
  useProducts,
  useTopTables,
  useTrending,
  useTopGroups,
  useUnused,
  type ProductSummary,
  type Product,
} from "./api";

const asRows = (x: unknown) => x as Row[];

function Async({
  q,
  children,
}: {
  q: { isLoading: boolean; error: unknown; refetch: () => unknown };
  children: ReactNode;
}) {
  if (q.isLoading) return <Spinner label="Loading" />;
  if (q.error)
    return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  return <>{children}</>;
}

function TopTables() {
  const [by, setBy] = useState("queries");
  const [days, setDays] = useState(30);
  const [groupBy, setGroupBy] = useState<"table" | "tool" | "team" | "source">(
    "table",
  );
  const q = useTopTables(by, days);
  const g = useTopGroups(groupBy === "table" ? "tool" : groupBy, by, days);
  const items = q.data?.items ?? [];
  const cols: Column[] = [
    { key: "fqn", label: "Table" },
    { key: "queries", label: "Queries", type: "number", width: 90 },
    { key: "distinct_users", label: "Users", type: "number", width: 70 },
    { key: "bytes_read", label: "Bytes read", type: "bytes", width: 100 },
    { key: "failed", label: "Failed", type: "number", width: 70 },
    { key: "last_used", label: "Last used", type: "time", width: 120 },
  ];
  const groupCols: Column[] = [
    {
      key: "group",
      label:
        groupBy === "team" ? "Team" : groupBy === "source" ? "Source" : "Tool",
    },
    { key: "queries", label: "Queries", type: "number", width: 90 },
    { key: "users", label: "Users", type: "number", width: 70 },
    { key: "bytes_read", label: "Bytes read", type: "bytes", width: 100 },
    { key: "last_used", label: "Last used", type: "time", width: 120 },
  ];
  return (
    <div className="sk-stack">
      <div className="sk-toolbar">
        <label>
          Group by{" "}
          <select
            value={groupBy}
            onChange={(e) => setGroupBy(e.target.value as typeof groupBy)}
            aria-label="Group by"
          >
            <option value="table">Table</option>
            <option value="tool">Tool</option>
            <option value="team">Team</option>
            <option value="source">Raw source</option>
          </select>
        </label>
        <label>
          Rank by{" "}
          <select
            value={by}
            onChange={(e) => setBy(e.target.value)}
            aria-label="Rank by"
          >
            <option value="queries">Queries</option>
            <option value="users">Users</option>
            <option value="bytes">Bytes read</option>
          </select>
        </label>
        <label>
          Window{" "}
          <select
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            aria-label="Window"
          >
            {[7, 30, 90].map((d) => (
              <option key={d} value={d}>
                {d} days
              </option>
            ))}
          </select>
        </label>
      </div>
      {groupBy !== "table" ? (
        <Async q={g}>
          <BarList
            items={(g.data?.items ?? []).slice(0, 8).map((r) => ({
              label: r.group,
              value:
                r[
                  by === "bytes"
                    ? "bytes_read"
                    : by === "users"
                      ? "users"
                      : "queries"
                ],
            }))}
          />
          <DataTable
            columns={groupCols}
            rows={asRows(g.data?.items ?? [])}
            csvName={`usage-by-${groupBy}`}
            emptyText="No usage recorded yet"
          />
        </Async>
      ) : (
        <Async q={q}>
          <div className="sk-row-2">
            <div>
              <h4>Bestsellers</h4>
              <BarList
                items={[...items]
                  .sort((a, b) => b.score - a.score)
                  .slice(0, 5)
                  .map((t) => ({ label: t.fqn, value: t.score }))}
              />
              <p className="sk-muted">Score = queries + 3 x distinct users</p>
            </div>
            <div className="sk-tiles">
              <StatTile label="Tables read" value={fmtNumber(items.length)} />
              <StatTile
                label="Queries"
                value={fmtNumber(items.reduce((s, t) => s + t.queries, 0))}
              />
              <StatTile
                label="Bytes read"
                value={fmtBytes(items.reduce((s, t) => s + t.bytes_read, 0))}
              />
            </div>
          </div>
          <DataTable
            columns={cols}
            rows={asRows(items)}
            csvName="top-tables"
            emptyText="No usage recorded yet"
          />
        </Async>
      )}
    </div>
  );
}

function Trending() {
  const [window, setWindow] = useState(7);
  const q = useTrending(window);
  const cols: Column[] = [
    { key: "fqn", label: "Table" },
    { key: "current", label: `Last ${window}d`, type: "number", width: 90 },
    { key: "previous", label: "Prior", type: "number", width: 80 },
    {
      key: "trend_pct",
      label: "Change",
      type: "number",
      width: 90,
      render: (v) => (
        <span
          style={{ color: Number(v) >= 0 ? "var(--success)" : "var(--danger)" }}
        >{`${Number(v) > 0 ? "+" : ""}${v}%`}</span>
      ),
    },
    {
      key: "spark",
      label: "Trend",
      width: 120,
      render: (v) => <Sparkline values={(v as number[]) ?? []} area />,
    },
  ];
  return (
    <div className="sk-stack">
      <label>
        Window{" "}
        <select
          value={window}
          onChange={(e) => setWindow(Number(e.target.value))}
          aria-label="Trend window"
        >
          {[7, 14, 30].map((d) => (
            <option key={d} value={d}>
              {d} days
            </option>
          ))}
        </select>
      </label>
      <Async q={q}>
        <DataTable
          columns={cols}
          rows={asRows(q.data?.items ?? [])}
          csvName="trending"
          emptyText="Nothing trending"
        />
      </Async>
    </div>
  );
}

function Unused() {
  const [days, setDays] = useState(30);
  const [schema, setSchema] = useState("");
  const [minAge, setMinAge] = useState(0);
  const q = useUnused(days, { schema: schema.trim(), min_age_days: minAge });
  const cols: Column[] = [
    { key: "fqn", label: "Table" },
    {
      key: "last_used",
      label: "Last used",
      type: "time",
      width: 140,
      render: (v) => (v ? String(v) : "never read"),
    },
    { key: "days_unused", label: "Days unused", type: "number", width: 110 },
  ];
  return (
    <div className="sk-stack">
      <label>
        Unused for{" "}
        <select
          value={days}
          onChange={(e) => setDays(Number(e.target.value))}
          aria-label="Unused for"
        >
          {[30, 60, 90, 180].map((d) => (
            <option key={d} value={d}>
              {d} days
            </option>
          ))}
        </select>
      </label>
      <div className="sk-toolbar">
        <label>
          Schema{" "}
          <input
            value={schema}
            onChange={(e) => setSchema(e.target.value)}
            placeholder="any"
            aria-label="Schema filter"
          />
        </label>
        <label>
          Created more than{" "}
          <select
            value={minAge}
            onChange={(e) => setMinAge(Number(e.target.value))}
            aria-label="Minimum age"
          >
            {[0, 7, 30, 90].map((d) => (
              <option key={d} value={d}>
                {d === 0 ? "any age" : `${d} days ago`}
              </option>
            ))}
          </select>
        </label>
        <span className="sk-muted">
          Longest idle first; never-read tables last
        </span>
      </div>
      <Async q={q}>
        <DataTable
          columns={cols}
          rows={asRows(q.data?.items ?? [])}
          csvName="unused-tables"
          emptyText="Every known table was read"
        />
      </Async>
    </div>
  );
}

function ProductForm({
  initial,
  onClose,
  onSaved,
}: {
  initial?: Product;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(initial?.name ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [owner, setOwner] = useState(initial?.owner ?? "");
  const [tag, setTag] = useState(initial?.tag ?? "");
  const [members, setMembers] = useState((initial?.members ?? []).join("\n"));
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    const body = {
      name: name.trim(),
      description: description || null,
      owner: owner || null,
      tag: tag || null,
      members: members.split(/[\s,]+/).filter(Boolean),
    };
    try {
      if (initial) await api.put(`/usage/products/${initial.id}`, body);
      else await api.post("/usage/products", body);
      pushToast("Product saved", "success");
      onSaved();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : "Save failed", "error");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      open
      onClose={onClose}
      title={initial ? "Edit data product" : "New data product"}
      footer={
        <>
          <button type="button" className="sk-btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="sk-btn sk-btn-primary"
            disabled={busy || !name.trim()}
            onClick={save}
          >
            Save
          </button>
        </>
      }
    >
      <div className="sk-stack">
        <label>
          Name{" "}
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            aria-label="Name"
          />
        </label>
        <label>
          Description{" "}
          <input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            aria-label="Description"
          />
        </label>
        <label>
          Owner{" "}
          <input
            value={owner}
            onChange={(e) => setOwner(e.target.value)}
            aria-label="Owner"
          />
        </label>
        <label>
          Tag{" "}
          <input
            value={tag}
            onChange={(e) => setTag(e.target.value)}
            aria-label="Tag"
          />
        </label>
        <label>
          Member tables (catalog.schema.table, one per line)
          <textarea
            rows={6}
            value={members}
            onChange={(e) => setMembers(e.target.value)}
            aria-label="Members"
          />
        </label>
      </div>
    </Modal>
  );
}

function ProductDrawer({
  id,
  onClose,
  onEdit,
}: {
  id: number;
  onClose: () => void;
  onEdit: (p: Product) => void;
}) {
  const q = useProductUsage(id);
  const d = q.data;
  return (
    <Drawer
      open
      onClose={onClose}
      title={d?.product.name ?? "Data product"}
      footer={
        d && (
          <button
            type="button"
            className="sk-btn"
            onClick={() => onEdit(d.product)}
          >
            Edit
          </button>
        )
      }
    >
      <Async q={q}>
        {d && (
          <div className="sk-stack">
            <div className="sk-tiles">
              <StatTile
                label={`Queries (${d.days}d)`}
                value={fmtNumber(d.queries)}
              />
              <StatTile label="Distinct users" value={fmtNumber(d.users)} />
            </div>
            <TimeSeriesChart
              data={d.series}
              x="day"
              series={[{ key: "queries", label: "Queries" }]}
              kind="bar"
              height={160}
            />
            <h4>Members</h4>
            <BarList
              items={d.members.map((m) => ({ label: m.fqn, value: m.queries }))}
            />
          </div>
        )}
      </Async>
    </Drawer>
  );
}

function Products() {
  const qc = useQueryClient();
  const q = useProducts();
  const [open, setOpen] = useState<number | null>(null);
  const [edit, setEdit] = useState<Product | "new" | null>(null);
  const [del, setDel] = useState<ProductSummary | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["usage"] });
  const cols: Column[] = [
    { key: "name", label: "Product" },
    { key: "owner", label: "Owner", width: 140 },
    { key: "tag", label: "Tag", width: 120 },
    { key: "member_count", label: "Tables", type: "number", width: 80 },
    {
      key: "id",
      label: "",
      width: 80,
      render: (_v, r) => (
        <button
          type="button"
          className="sk-btn"
          onClick={(e) => {
            e.stopPropagation();
            setDel(r as unknown as ProductSummary);
          }}
        >
          Delete
        </button>
      ),
    },
  ];
  const items = q.data?.items ?? [];
  return (
    <div className="sk-stack">
      <div>
        <button
          type="button"
          className="sk-btn sk-btn-primary"
          onClick={() => setEdit("new")}
        >
          New data product
        </button>
      </div>
      <Async q={q}>
        {items.length === 0 ? (
          <EmptyState
            title="No data products"
            description="Group tables into a product to see de-duplicated usage."
          />
        ) : (
          <DataTable
            columns={cols}
            rows={asRows(items)}
            onRowClick={(r) => setOpen(Number(r.id))}
            csvName={false}
          />
        )}
      </Async>
      {open != null && (
        <ProductDrawer
          id={open}
          onClose={() => setOpen(null)}
          onEdit={(p) => {
            setOpen(null);
            setEdit(p);
          }}
        />
      )}
      {edit && (
        <ProductForm
          initial={edit === "new" ? undefined : edit}
          onClose={() => setEdit(null)}
          onSaved={() => {
            setEdit(null);
            refresh();
          }}
        />
      )}
      <ConfirmDialog
        open={del != null}
        title="Delete data product"
        body={`Delete ${del?.name ?? ""}? Usage history of its tables is kept.`}
        confirmText="Delete"
        danger
        onCancel={() => setDel(null)}
        onConfirm={async () => {
          try {
            if (del) await api.del(`/usage/products/${del.id}`);
            pushToast("Product deleted", "success");
            refresh();
          } catch (e) {
            pushToast(
              e instanceof Error ? e.message : "Delete failed (admin only)",
              "error",
            );
          }
          setDel(null);
        }}
      />
    </div>
  );
}

export default function UsagePage() {
  return (
    <div>
      <PageHeader
        title="Usage"
        subtitle="Which tables and columns are read, by whom, and what is going unused"
      />
      <Tabs
        urlParam="tab"
        tabs={[
          { id: "top", label: "Top tables", content: <TopTables /> },
          { id: "trending", label: "Trending", content: <Trending /> },
          { id: "unused", label: "Unused", content: <Unused /> },
          { id: "products", label: "Data products", content: <Products /> },
        ]}
      />
    </div>
  );
}
