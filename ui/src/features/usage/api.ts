import { useQuery } from "@tanstack/react-query";
import { api } from "../../shell/api";

export interface TopTable {
  fqn: string;
  queries: number;
  distinct_users: number;
  bytes_read: number;
  rows_read: number;
  failed: number;
  last_used: string;
  score: number;
}
export interface TrendingRow {
  fqn: string;
  current: number;
  previous: number;
  trend_pct: number;
  spark?: number[];
}
export interface UnusedRow {
  fqn: string;
  last_used: string | null;
  days_unused: number | null;
  first_seen?: string | null;
}
export interface GroupRow {
  group: string;
  queries: number;
  users: number;
  bytes_read: number;
  last_used: string | null;
}
export interface ProductSummary {
  id: number;
  name: string;
  description: string | null;
  owner: string | null;
  tag: string | null;
  member_count: number;
}
export interface Product extends Omit<ProductSummary, "member_count"> {
  members: string[];
}
export interface ProductUsage {
  product: Product;
  days: number;
  queries: number;
  users: number;
  series: { day: string; queries: number; users: number }[];
  members: { fqn: string; queries: number; users: number }[];
}
export interface TableUsage {
  fqn: string;
  days: number;
  series: {
    day: string;
    queries: number;
    users: number;
    bytes_read: number;
    failed: number;
  }[];
  top_users: { user_name: string; queries: number; last_used: string }[];
  workload_types: { workload_type: string; queries: number }[];
  by_source?: { source: string; queries: number; users: number }[];
  by_tool?: {
    tool: string;
    queries: number;
    users: number;
    sources: string[];
  }[];
  by_team?: { team: string; queries: number; users: number }[];
  totals: { queries: number; users: number; bytes_read: number };
}
export interface ColumnUsage {
  column_name: string;
  queries: number;
  users: number;
  last_used: string;
}
interface Page<T> {
  items: T[];
  total: number;
}

const get = <T>(
  path: string,
  params?: Record<string, string | number | undefined>,
) => api.get<T>(`/usage/${path}`, params);

export const useTopTables = (by: string, days: number) =>
  useQuery({
    queryKey: ["usage", "top", by, days],
    queryFn: () =>
      get<Page<TopTable>>("tables/top", { by, since: `${days}d`, limit: 50 }),
  });
export const useTopGroups = (
  groupBy: "source" | "team" | "tool",
  by: string,
  days: number,
) =>
  useQuery({
    queryKey: ["usage", "top-groups", groupBy, by, days],
    queryFn: () =>
      get<Page<GroupRow>>("tables/top", {
        group_by: groupBy,
        by,
        since: `${days}d`,
        limit: 50,
      }),
  });
export const useTrending = (window: number) =>
  useQuery({
    queryKey: ["usage", "trending", window],
    queryFn: () =>
      get<Page<TrendingRow> & { window: number }>("trending", { window }),
  });
export interface UnusedFilter {
  catalog?: string;
  schema?: string;
  min_age_days?: number;
}
export const useUnused = (days: number, f: UnusedFilter = {}) =>
  useQuery({
    queryKey: ["usage", "unused", days, f],
    queryFn: () =>
      get<Page<UnusedRow>>("unused", {
        days,
        catalog: f.catalog || undefined,
        schema: f.schema || undefined,
        min_age_days: f.min_age_days || undefined,
      }),
  });
export const useProducts = () =>
  useQuery({
    queryKey: ["usage", "products"],
    queryFn: () => get<Page<ProductSummary>>("products"),
  });
export const useProductUsage = (id: number | null) =>
  useQuery({
    queryKey: ["usage", "product", id],
    enabled: id != null,
    queryFn: () => get<ProductUsage>(`products/${id}/usage`),
  });
export const useTableUsage = (fqn: string, days = 90) =>
  useQuery({
    queryKey: ["usage", "table", fqn, days],
    queryFn: () => get<TableUsage>(`tables/${fqn}/usage`, { days }),
  });
export const useColumnUsage = (fqn: string) =>
  useQuery({
    queryKey: ["usage", "columns", fqn],
    queryFn: () => get<Page<ColumnUsage>>("columns", { table: fqn }),
  });

export const tableFqn = (t: {
  catalog: string;
  schema: string;
  table: string;
}) => `${t.catalog}.${t.schema}.${t.table}`.toLowerCase();
