import { api } from '../../shell/api';

/** Shapes follow docs/features/workflow_templates.md (API /api/v1/workflow_templates). */
export type Page<T> = { items: T[]; total: number };

export type ParamType = 'identifier' | 'table' | 'string' | 'int' | 'date';
export type ParamValue = string | number;

export type TemplateParam = {
  name: string;
  type: ParamType;
  default?: ParamValue;
  required: boolean;
};

export type TemplateStatement = { kind: 'sql'; sql: string };

export type Template = {
  id: string;
  name: string;
  description: string | null;
  kind: 'job';
  parameters: TemplateParam[];
  statements: TemplateStatement[];
  version: number;
  created_by: string | null;
  created_at: string;
  updated_at: string;
};

export type PreviewResult = {
  template_id: string;
  params: Record<string, ParamValue>;
  statements: TemplateStatement[];
  sql: string;
};

export type InstantiateBody = { name: string; team: string | null; params: Record<string, ParamValue> };

export type InstantiateResult = {
  id: string;
  job_id: string;
  name: string;
  template_id: string;
  template_version: number;
  params: Record<string, ParamValue>;
};

const BASE = '/workflow_templates';

export const listTemplates = (q?: string) =>
  api.get<Page<Template>>(`${BASE}/templates`, { q: q || undefined });

export const previewTemplate = (id: string, params: Record<string, ParamValue>) =>
  api.post<PreviewResult>(`${BASE}/templates/${encodeURIComponent(id)}/preview`, { params });

export const instantiateTemplate = (id: string, body: InstantiateBody) =>
  api.post<InstantiateResult>(`${BASE}/templates/${encodeURIComponent(id)}/instantiate`, body);
