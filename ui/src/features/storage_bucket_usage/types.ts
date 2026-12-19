export type BucketItem = {
  bucket: string;
  sampled_at: string;
  object_count: number;
  total_bytes: number;
  truncated: boolean;
};

export type BucketsResponse = { items: BucketItem[]; total: number };

export type SeriesPoint = {
  sampled_at: string;
  object_count: number;
  total_bytes: number;
  truncated: boolean;
  prefixes: number;
};

export type SeriesResponse = { bucket: string; prefix: string | null; days: number; points: SeriesPoint[] };

export type OrphanItem = {
  bucket: string;
  prefix: string;
  fqn: string | null;
  kind: 'table' | 'unmapped';
  object_count: number;
  bytes_under_location: number;
  table_bytes: number | null;
  orphan_bytes: number;
  truncated: boolean;
  sql: string | null;
  sampled_at: string;
};

export type OrphansResponse = {
  items: OrphanItem[];
  total: number;
  total_orphan_bytes: number;
  executed: boolean;
};
