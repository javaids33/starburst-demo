import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api, getUser } from '../../shell/api';
import type { PublicSettings } from '../../shell/types';
import { Modal } from '../../shell/components/overlays';
import { Tabs, type TabDef } from '../../shell/components/Tabs';
import { pushToast } from '../../shell/components/Toast';
import { GENERATORS, type ConnInfo, type SnippetFile } from './generators';
import './code_snippets.css';

export interface SnippetInput {
  sql: string;
  catalog?: string;
  schema?: string;
}

/** Host, port and scheme from the public Trino URL; falls back to the local dev stack. */
export function connFromTrinoUrl(raw: string | undefined, user: string, catalog: string, schema: string): ConnInfo {
  const fallback: ConnInfo = { host: 'localhost', port: 8080, user, catalog, schema, scheme: 'http' };
  if (!raw) return fallback;
  try {
    const u = new URL(raw);
    const https = u.protocol === 'https:';
    return {
      host: u.hostname || 'localhost',
      port: u.port ? Number(u.port) : https ? 443 : 8080,
      user,
      catalog,
      schema,
      scheme: https ? 'https' : 'http',
    };
  } catch {
    return fallback;
  }
}

export function useConnInfo(catalog: string, schema: string): ConnInfo {
  const settings = useQuery({
    queryKey: ['shell', 'settings-public'],
    queryFn: () => api.get<PublicSettings>('/settings/public'),
    retry: false,
    staleTime: 5 * 60_000,
  });
  const trinoUrl = settings.data?.public_trino_url;
  return useMemo(
    () => connFromTrinoUrl(trinoUrl, getUser() || 'your_user', catalog, schema),
    [trinoUrl, catalog, schema],
  );
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

function downloadText(filename: string, text: string) {
  try {
    const blob = new Blob([text], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  } catch {
    pushToast('Download is not available in this browser', 'warn');
  }
}

function FileBlock({ file }: { file: SnippetFile }) {
  return (
    <div className="sk-snippet-file">
      <div className="sk-snippet-head">
        <span className="sk-mono sk-snippet-name">{file.filename}</span>
        <span className="sk-snippet-actions">
          <button
            type="button"
            className="sk-btn"
            onClick={async () => {
              const ok = await copyText(file.code);
              pushToast(ok ? `Copied ${file.filename}` : 'Copy failed', ok ? 'success' : 'error');
            }}
          >
            Copy
          </button>
          <button type="button" className="sk-btn" onClick={() => downloadText(file.filename, file.code)}>
            Download
          </button>
        </span>
      </div>
      <pre className="sk-mono sk-snippet-code" aria-label={`${file.filename} code`}>
        {file.code}
      </pre>
    </div>
  );
}

/** Language tabs over the generators, with Copy and Download per file. */
export function SnippetsBody({ sql, catalog, schema }: SnippetInput) {
  const conn = useConnInfo(catalog ?? '', schema ?? '');
  const tabs: TabDef[] = useMemo(
    () =>
      GENERATORS.map((g) => {
        const snippet = g.gen(sql, conn);
        const files: SnippetFile[] = [snippet, ...(snippet.companions ?? [])];
        return { id: g.id, label: g.label, content: <div>{files.map((f) => <FileBlock key={f.filename} file={f} />)}</div> };
      }),
    [sql, conn],
  );
  if (!sql.trim()) return <div className="sk-muted">Write a query first, then choose Get code.</div>;
  return <Tabs tabs={tabs} />;
}

/** The editor action's surface: a modal over the editor's SQL. Reopen after closing. */
export function SnippetsPanel({ sql, catalog, schema }: SnippetInput) {
  const [open, setOpen] = useState(true);
  return (
    <>
      <Modal open={open} onClose={() => setOpen(false)} title="Get code" width={900}>
        <SnippetsBody sql={sql} catalog={catalog} schema={schema} />
      </Modal>
      {!open && (
        <div className="sk-muted">
          Code snippets closed.{' '}
          <button type="button" className="sk-btn" onClick={() => setOpen(true)}>
            Reopen
          </button>
        </div>
      )}
    </>
  );
}
