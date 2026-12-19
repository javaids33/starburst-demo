import type { ReactElement, ReactNode } from 'react';

export const SECTIONS = ['Query', 'Data', 'Workflows', 'Observability', 'Insights', 'Governance', 'Admin'] as const;
export type Section = (typeof SECTIONS)[number];

export interface FeatureModule {
  id: string;
  title: string;
  section: Section;
  /** No leading slash; may end with '/*'. */
  path: string;
  icon: string | ReactNode;
  /** Use React.lazy pages. */
  element: ReactElement;
  order?: number;
  hidden?: boolean;
  /** Id of the nav entry this one nests under (shown as a sub-item, not top-level). */
  parent?: string;
}

export interface TableRef {
  catalog: string;
  schema: string;
  table: string;
}

export type AuthMode = 'header' | 'session';

export interface PublicSettings {
  env: string;
  public_trino_url: string;
  trino_version?: string;
  auth_mode: AuthMode;
}

export interface FeatureStatus {
  id: string;
  title: string;
  status: 'ok' | 'failed' | 'disabled';
  error?: string | null;
  requires?: string[];
}
