import { api } from "../../shell/api";

export type ObjectType = "table" | "view" | "column" | "saved";
export const OBJECT_TYPES: readonly ObjectType[] = [
  "table",
  "view",
  "column",
  "saved",
];

export interface SearchHit {
  object_type: ObjectType;
  fqn: string;
  name: string;
  column_name: string | null;
  comment: string;
  reads_30d: number;
  score: number;
  updated_at: string | null;
  saved_id: string | null;
  saved: {
    sql: string | null;
    catalog: string | null;
    schema_name: string | null;
  } | null;
}

export interface SearchResponse {
  items: SearchHit[];
  total: number;
  offset?: number;
}

export interface SearchParams {
  q: string;
  types?: ObjectType[];
  limit?: number;
  offset?: number;
}

/** GET /api/v1/explorer_search/ (ranked; the server returns [] for an empty query). */
export function searchObjects({
  q,
  types,
  limit = 20,
  offset = 0,
}: SearchParams): Promise<SearchResponse> {
  return api.get<SearchResponse>("/explorer_search/", {
    q,
    types: types && types.length ? types.join(",") : undefined,
    limit,
    offset: offset || undefined,
  });
}
