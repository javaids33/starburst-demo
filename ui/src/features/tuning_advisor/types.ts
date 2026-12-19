export const STATUSES = ['open', 'dismissed', 'applied'] as const;
export type FindingStatus = (typeof STATUSES)[number];

export type Severity = 'critical' | 'warning' | 'info' | (string & {});

export type SuggestedChange = {
  kind: string;
  name?: string | null;
  from?: unknown;
  to?: unknown;
  sql?: string | null;
};

export type EvidenceItem = {
  query_id: string;
  [key: string]: unknown;
};

export type Finding = {
  id: number;
  rule_id: string;
  severity: Severity;
  scope_type: string;
  scope_name: string;
  title: string;
  recommendation: string;
  evidence: EvidenceItem[];
  suggested_change: SuggestedChange | null;
  status: FindingStatus;
  first_seen: string;
  last_seen: string;
};

export type FindingList = {
  items: Finding[];
  total: number;
};

/** Body of a 400/502 from POST /findings/{id}/apply (ApiError.body.detail). */
export type ApplyDetail = {
  message?: string;
  sql?: string | null;
};
