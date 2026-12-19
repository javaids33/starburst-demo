import { useMutation, useQuery } from '@tanstack/react-query';
import { api } from '../../shell/api';

/** A side of the comparison: a stored export, or a fresh in-memory export of this environment. */
export type SideChoice =
  | { kind: 'export'; exportId: string }
  | { kind: 'live'; providers: string[]; schemas: string[] };

export interface DiffSide {
  export_id?: string;
  live?: { catalogs: string[]; schemas: string[]; providers: string[] };
}
export interface DiffRequest {
  left: DiffSide;
  right: DiffSide;
}

export type FileStatus = 'added' | 'removed' | 'changed';

export type DiffFile = {
  path: string;
  provider: string;
  status: FileStatus;
  left_size: number | null;
  right_size: number | null;
  diff: string;
  left: string | null;
  right: string | null;
  truncated: boolean;
};

export type DiffResult = {
  left: string;
  right: string;
  summary: { added: number; removed: number; changed: number; unchanged: number };
  files: DiffFile[];
};

export type ChecklistItem = { provider: string; files: number };
export type ChecklistSecret = { ref: string; scope: string; key: string; files: string[]; in_manifest: boolean };
export type Checklist = {
  export_id: string;
  source_env: string | null;
  created_at: string | null;
  trino_version: string | null;
  signed: boolean;
  total_items: number;
  items: ChecklistItem[];
  required_secrets: string[];
  secrets: ChecklistSecret[];
};

export type ExportHistoryItem = {
  id: string;
  created_at: string;
  sha256: string;
  size: number;
  signed: boolean;
  actor: string;
};

/** Comma, space or newline separated list to unique, non-empty entries. */
export function parseList(text: string): string[] {
  return Array.from(new Set(text.split(/[\s,]+/).map((s) => s.trim()).filter(Boolean)));
}

export function toDiffSide(c: SideChoice): DiffSide | null {
  if (c.kind === 'export') return c.exportId ? { export_id: c.exportId } : null;
  return { live: { catalogs: [], schemas: c.schemas, providers: c.providers } };
}

export function buildRequest(left: SideChoice, right: SideChoice): DiffRequest | null {
  const l = toDiffSide(left);
  const r = toDiffSide(right);
  return l && r ? { left: l, right: r } : null;
}

/** Markdown checklist for the media that carries a bundle to another environment. */
export function checklistMarkdown(cl: Checklist): string {
  const lines: string[] = [
    `# Promotion checklist for export ${cl.export_id}`,
    '',
    `- Source environment: ${cl.source_env ?? 'unknown'}`,
    `- Created: ${cl.created_at ?? 'unknown'}`,
    `- Trino: ${cl.trino_version ?? 'unknown'}`,
    `- Signed: ${cl.signed ? 'yes' : 'no'}`,
    '',
    '## Items',
    ...(cl.items.length ? cl.items.map((i) => `- [ ] ${i.provider}: ${i.files} file(s)`) : ['- (none)']),
    '',
    '## Secrets to supply on the target (never shipped in the bundle)',
    ...(cl.secrets.length
      ? cl.secrets.map((s) => `- [ ] ${s.ref}${s.files.length ? ` (used by ${s.files.join(', ')})` : ''}`)
      : ['- (none)']),
    '',
  ];
  return lines.join('\n');
}

export function downloadText(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/markdown' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

const KEY = ['bundle_tools'] as const;

export function useExportHistory() {
  return useQuery({
    queryKey: ['bundle_export', 'exports'],
    queryFn: () => api.get<{ items: ExportHistoryItem[]; total: number }>('/bundle_export/exports'),
    staleTime: 15_000,
  });
}

export function useDiff() {
  return useMutation({
    mutationFn: (req: DiffRequest) => api.post<DiffResult>('/bundle_tools/diff', req),
  });
}

export function useChecklist(exportId: string) {
  return useQuery({
    queryKey: [...KEY, 'checklist', exportId],
    queryFn: () => api.get<Checklist>(`/bundle_tools/checklist/${encodeURIComponent(exportId)}`),
    enabled: !!exportId,
  });
}
