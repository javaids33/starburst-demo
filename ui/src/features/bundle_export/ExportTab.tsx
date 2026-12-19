import { useState } from 'react';
import { EmptyState, ErrorState, RelativeTime, Spinner, errorMessage, fmtBytes, useToast } from '../../shell/components';
import {
  buildRequest,
  downloadBundle,
  useCatalogs,
  useCreateExport,
  useFilePreview,
  useHistory,
  useProviders,
  useSchemas,
  type ExportResult,
} from './model';

function CatalogRow({
  name,
  catalogs,
  schemas,
  toggleCatalog,
  toggleSchema,
}: {
  name: string;
  catalogs: Set<string>;
  schemas: Set<string>;
  toggleCatalog: (c: string) => void;
  toggleSchema: (s: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const all = catalogs.has(name);
  const list = useSchemas(name, open);
  return (
    <li className="bx-cat">
      <div className="bx-cat-head">
        <button type="button" className="sk-btn bx-twisty" aria-expanded={open} aria-label={`Schemas of ${name}`} onClick={() => setOpen(!open)}>
          {open ? '\u25BE' : '\u25B8'}
        </button>
        <label>
          <input type="checkbox" checked={all} onChange={() => toggleCatalog(name)} aria-label={`catalog ${name}`} />
          <span className="bx-mono">{name}</span> <span className="bx-hint">all schemas</span>
        </label>
      </div>
      {open && (
        <ul className="bx-schemas">
          {list.isLoading && <li><Spinner label="Loading schemas" /></li>}
          {list.error != null && <li><ErrorState error={list.error} /></li>}
          {list.data?.items.map((s) => {
            const ref = `${name}.${s.name}`;
            return (
              <li key={ref}>
                <label>
                  <input type="checkbox" checked={all || schemas.has(ref)} disabled={all} onChange={() => toggleSchema(ref)} aria-label={`schema ${ref}`} />
                  <span className="bx-mono">{s.name}</span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
    </li>
  );
}

function toggled(set: Set<string>, v: string): Set<string> {
  const n = new Set(set);
  if (n.has(v)) n.delete(v);
  else n.add(v);
  return n;
}

function Result({ result }: { result: ExportResult }) {
  const toast = useToast();
  const [path, setPath] = useState<string | null>(null);
  const preview = useFilePreview(result.id, path);
  const download = () => downloadBundle(result.id).catch((e) => toast.error(errorMessage(e)));
  return (
    <section className="bx-card" aria-label="Export result">
      <div className="bx-row">
        <strong>{result.files.length} files</strong>
        <span className="bx-hint">{fmtBytes(result.size)}</span>
        <span className="sk-badge" data-tone={result.signed ? 'success' : 'warn'}>{result.signed ? 'signed' : 'unsigned'}</span>
        <span className="bx-mono bx-hint" title={result.sha256}>sha256 {result.sha256.slice(0, 12)}</span>
        <button type="button" className="sk-btn sk-btn-primary bx-push" onClick={() => void download()}>
          Download
        </button>
      </div>
      {!result.signed && <p className="bx-hint">Set CONSOLE_BUNDLE_KEY on the API to sign bundles.</p>}
      <h3>Required secrets</h3>
      {result.required_secrets.length === 0 ? (
        <p className="bx-hint">None. The importing environment needs no extra secrets.</p>
      ) : (
        <ul className="bx-secrets">
          {result.required_secrets.map((s) => (
            <li key={s} className="bx-mono">{s}</li>
          ))}
        </ul>
      )}
      <h3>Files</h3>
      <div className="bx-files">
        <ul className="bx-filelist">
          {result.files.map((f) => (
            <li key={f.path}>
              <button type="button" className="bx-file" aria-pressed={path === f.path} onClick={() => setPath(f.path)}>
                <span className="bx-mono">{f.path}</span>
                <span className="bx-hint">{fmtBytes(f.size)}</span>
              </button>
            </li>
          ))}
        </ul>
        <div className="bx-preview" aria-label="File preview">
          {!path && <p className="bx-hint">Select a file to preview it.</p>}
          {path && preview.isLoading && <Spinner label="Loading file" />}
          {path && preview.error != null && <ErrorState error={preview.error} />}
          {preview.data && path && (
            <pre>
              {preview.data.content}
              {preview.data.truncated ? '\n... truncated' : ''}
            </pre>
          )}
        </div>
      </div>
    </section>
  );
}

export default function ExportTab() {
  const providers = useProviders();
  const catalogs = useCatalogs();
  const history = useHistory();
  const create = useCreateExport();
  const toast = useToast();
  const [cats, setCats] = useState<Set<string>>(new Set());
  const [schemas, setSchemas] = useState<Set<string>>(new Set());
  const [picked, setPicked] = useState<Set<string> | null>(null); // null = all providers
  const [result, setResult] = useState<ExportResult | null>(null);

  const allIds = providers.data?.items.map((p) => p.id) ?? [];
  const chosen = picked ?? new Set(allIds);
  const nothing = cats.size === 0 && schemas.size === 0;

  const run = async () => {
    try {
      setResult(await create.mutateAsync(buildRequest(cats, schemas, chosen, allIds)));
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };

  return (
    <div className="bx-layout">
      <div className="bx-col">
        <section className="bx-card">
          <h3>Catalogs and schemas</h3>
          {catalogs.isLoading && <Spinner label="Loading catalogs" />}
          {catalogs.error != null && <ErrorState error={catalogs.error} onRetry={() => void catalogs.refetch()} />}
          <ul className="bx-tree">
            {catalogs.data?.items.map((c) => (
              <CatalogRow
                key={c.name}
                name={c.name}
                catalogs={cats}
                schemas={schemas}
                toggleCatalog={(n) => setCats((s) => toggled(s, n))}
                toggleSchema={(n) => setSchemas((s) => toggled(s, n))}
              />
            ))}
          </ul>
        </section>
        <section className="bx-card">
          <h3>Providers</h3>
          {providers.isLoading && <Spinner label="Loading providers" />}
          {providers.error != null && <ErrorState error={providers.error} onRetry={() => void providers.refetch()} />}
          <ul className="bx-providers">
            {providers.data?.items.map((p) => (
              <li key={p.id}>
                <label>
                  <input type="checkbox" checked={chosen.has(p.id)} onChange={() => setPicked(toggled(chosen, p.id))} aria-label={`provider ${p.id}`} />
                  <span className="bx-mono">{p.id}</span> <span className="bx-hint">order {p.order}</span>
                </label>
              </li>
            ))}
          </ul>
        </section>
        <button
          type="button"
          className="sk-btn sk-btn-primary"
          disabled={nothing || chosen.size === 0 || create.isPending}
          onClick={() => void run()}
        >
          {create.isPending ? 'Exporting...' : 'Export bundle'}
        </button>
        {nothing && <p className="bx-hint">Pick at least one catalog or schema.</p>}
      </div>
      <div className="bx-col">
        {result ? <Result result={result} /> : <EmptyState title="No export yet" description="Choose what to include and press Export bundle." />}
        <section className="bx-card">
          <h3>Previous exports</h3>
          {history.error != null && <ErrorState error={history.error} />}
          {history.data?.items.length === 0 && <p className="bx-hint">No exports yet.</p>}
          <ul className="bx-history">
            {history.data?.items.map((h) => (
              <li key={h.id}>
                <RelativeTime value={h.created_at} />
                <span className="bx-hint">{h.actor}</span>
                <span className="bx-hint">{fmtBytes(h.size)}</span>
                <span className="sk-badge" data-tone={h.signed ? 'success' : 'warn'}>{h.signed ? 'signed' : 'unsigned'}</span>
                <button type="button" className="sk-btn" onClick={() => void downloadBundle(h.id).catch((e) => toast.error(errorMessage(e)))}>
                  Download
                </button>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  );
}
