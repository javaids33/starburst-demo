export interface Pricing {
  id: number;
  effective_from: string;
  model: 'vcpu_hour' | 'node_hour';
  vcpu_hour_usd: number;
  node_hour_usd: number;
  vcpus_per_node: number;
  mem_gb_hour_usd: number;
  scan_tb_usd: number;
  cluster_nodes: number;
  currency: string;
}
export interface PricingResponse {
  items: Pricing[];
  total: number;
  current: Pricing | null;
}
export type SummaryRow = {
  key: string;
  queries: number;
  cost_total_usd: number;
  cost_cpu_usd: number;
  cost_mem_usd: number;
  cost_scan_usd: number;
};
export interface Summary {
  rows: SummaryRow[];
  allocated: number;
  cluster_cost: number;
  unallocated: number;
  queries: number;
  avg_cost: number;
  since: string;
  hours: number;
  group_by: string;
}
export type TopQuery = {
  query_id: string;
  end_time: string | null;
  user_name: string | null;
  source: string | null;
  catalogs: string[];
  resource_group: string | null;
  cost_cpu_usd: number;
  cost_mem_usd: number;
  cost_scan_usd: number;
  cost_total_usd: number;
  cpu_s: number | null;
  wall_s: number | null;
  physical_input_bytes: number | null;
  sql: string | null;
  [k: string]: unknown;
};
export interface CostRow {
  query_id: string;
  cost_cpu_usd: number;
  cost_mem_usd: number;
  cost_scan_usd: number;
  cost_total_usd: number;
}
