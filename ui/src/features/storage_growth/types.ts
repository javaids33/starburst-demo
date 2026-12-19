export type Level = 'catalog' | 'schema' | 'table';

export type SeriesPoint = {
  sampled_at: string;
  total_bytes: number;
  file_count: number;
  record_count: number;
  snapshot_count: number;
  small_file_count: number;
  tables: number;
};

export type SeriesResponse = {
  level: Level;
  catalog: string | null;
  schema: string | null;
  table: string | null;
  days: number;
  points: SeriesPoint[];
};

export type TopItem = {
  catalog: string;
  schema: string;
  table: string;
  fqn: string;
  sampled_at: string;
  total_bytes: number;
  file_count: number;
  record_count: number;
  snapshot_count: number;
  small_file_count: number;
  small_file_ratio: number | null;
  location: string | null;
  growth_7d_bytes: number | null;
};

export type TopResponse = {
  items: TopItem[];
  total: number;
  by: 'bytes' | 'growth_7d';
  limit: number;
};
