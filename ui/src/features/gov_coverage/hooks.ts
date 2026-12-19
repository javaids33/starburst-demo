import { useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';

export const COVERAGE_FIELDS = ['owner', 'team', 'oncall', 'support_channel', 'description', 'sensitivity'] as const;
export type CoverageField = (typeof COVERAGE_FIELDS)[number];

export const FIELD_LABELS: Record<CoverageField, string> = {
  owner: 'Owner',
  team: 'Team',
  oncall: 'On-call',
  support_channel: 'Support channel',
  description: 'Description',
  sensitivity: 'Sensitivity',
};

export type Aggregate = {
  tables: number;
  covered: Record<CoverageField, number>;
  pct: Record<CoverageField, number>;
  overall_pct: number;
}
export type SchemaAggregate = Aggregate & {
  catalog: string;
  schema: string;
  schema_fqn: string;
}
export type CatalogAggregate = Aggregate & {
  catalog: string;
}
export type Summary = {
  fields: CoverageField[];
  total: Aggregate;
  catalogs: CatalogAggregate[];
  items: SchemaAggregate[];
}
export type GapItem = {
  fqn: string;
  catalog: string;
  schema_name: string;
  table_name: string;
  missing: CoverageField;
  values: Record<CoverageField, string | null>;
}
export type GapList = {
  items: GapItem[];
  total: number;
  limit: number;
  offset: number;
  missing: CoverageField;
}
export type FillResult = {
  fqns: string[];
  features: Record<string, { status: string; [k: string]: unknown }>;
}

export const FILL_FEATURES = ['gov_owner_inference', 'gov_ai_fill'] as const;

export function useSummary(catalog: string) {
  return useQuery({
    queryKey: ['gov_coverage', 'summary', catalog],
    queryFn: () => api.get<Summary>('/gov_coverage/summary', catalog ? { catalog } : undefined),
  });
}

export function useGaps(missing: CoverageField, schema: string, catalog: string, limit: number) {
  return useQuery({
    queryKey: ['gov_coverage', 'gaps', missing, schema, catalog, limit],
    queryFn: () =>
      api.get<GapList>('/gov_coverage/gaps', {
        missing,
        limit,
        schema: schema || undefined,
        catalog: catalog || undefined,
      }),
  });
}
