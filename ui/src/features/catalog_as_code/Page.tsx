import { useEffect, useMemo, useState } from 'react';
import { EmptyState, ErrorState, PageHeader, RelativeTime, Spinner, errorMessage, useToast } from '../../shell/components';
import {
  LIVE,
  buildScope,
  downloadZip,
  toRows,
  useCatalogs,
  useDiff,
  useDrift,
  useExport,
  useHistory,
  useSchemas,
  type Change,
  type Commit,
  type DiffItem,
} from './model';

type Layout = 'unified' | 'split';

function Counts({ s }: { s: { added: number; removed: number; changed: number } }) {
  return (
    <span className="cac-counts">
      <span className="cac-add" title="added">+{s.added}</span>
      <span className="cac-chg" title="changed">~{s.changed}</span>
      <span className="cac-del" title="removed">-{s.removed}</span>
    </span>
  );
}

function DriftBanner({ onCompare }: { onCompare: (head: string) => void }) {
  const drift = useDrift();
  if (drift.isLoading) return <div className="cac-banner" data-tone="muted"><Spinner label="Checking for drift" /></div>;
  if (drift.error != null) return <ErrorState error={drift.error} onRetry={() => void drift.refetch()} />;
  const d = drift.data;
  if (!d) return null;
  if (!d.has_baseline)
    return (
      <div className="cac-banner" data-tone="info" role="status">
        No export yet. Export the catalog below to create the baseline commit.
      </div>
    );
  if (!d.drifted)
    return (
      <div className="cac-banner" data-tone="ok" role="status">
        Live catalog matches the last commit <code>{d.head?.slice(0, 8)}</code> ({d.summary.total} differences).
        <button type="button" className="sk-btn cac-push" onClick={() => void drift.refetch()}>Recheck</button>
      </div>
    );
  return (
    <div className="cac-banner" data-tone="warn" role="alert">
      <strong>Drift:</strong> the live catalog differs from <code>{d.head?.slice(0, 8)}</code> in {d.summary.total} object
      {d.summary.total === 1 ? '' : 's'}
      <Counts s={d.summary} />
      <span className="cac-hint">{d.items.slice(0, 3).map((i) => i.name).join(', ')}{d.items.length > 3 ? ', ...' : ''}</span>
      <button type="button" className="sk-btn cac-push" onClick={() => d.head && onCompare(d.head)}>Review changes</button>
      <button type="button" className="sk-btn" onClick={() => void drift.refetch()}>Recheck</button>
    </div>
  );
}

function ExportCard() {
  const catalogs = useCatalogs();
  const toast = useToast();
  const exp = useExport();
  const [catalog, setCatalog] = useState('iceberg');
  const [whole, setWhole] = useState(true);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [message, setMessage] = useState('');
  const schemas = useSchemas(catalog);
  const list = catalogs.data?.items.map((c) => c.name) ?? [];

  const run = () =>
    exp.mutate(
      { scope: buildScope(catalog, whole, picked), message },
      {
        onSuccess: (r) => {
          setMessage('');
          if (r.committed)
            toast.success(`Committed ${r.short}: +${r.stats.added} ~${r.stats.changed} -${r.stats.removed}`);
          else toast.toast('No changes since the last commit; nothing committed');
        },
        onError: (e) => toast.error(errorMessage(e)),
      },
    );
  const nothing = !whole && picked.size === 0;
  return (
    <section className="cac-card" aria-label="Export catalog">
      <h3>Export to git</h3>
      <label className="cac-field">
        <span>Catalog</span>
        <select value={catalog} onChange={(e) => { setCatalog(e.target.value); setPicked(new Set()); }} aria-label="Catalog">
          {(list.length ? list : ['iceberg']).map((c) => <option key={c}>{c}</option>)}
        </select>
      </label>
      <div className="cac-scope" role="radiogroup" aria-label="Scope">
        <label><input type="radio" name="scope" checked={whole} onChange={() => setWhole(true)} /> Entire catalog</label>
        <label><input type="radio" name="scope" checked={!whole} onChange={() => setWhole(false)} /> Selected schemas</label>
      </div>
      {!whole && (
        <ul className="cac-schemas" aria-label="Schemas">
          {schemas.isLoading && <li><Spinner label="Loading schemas" /></li>}
          {schemas.data?.items.map((s) => (
            <li key={s.name}>
              <label>
                <input
                  type="checkbox"
                  checked={picked.has(s.name)}
                  aria-label={`schema ${s.name}`}
                  onChange={() => {
                    const n = new Set(picked);
                    if (!n.delete(s.name)) n.add(s.name);
                    setPicked(n);
                  }}
                />{' '}
                <span className="cac-mono">{s.name}</span>
              </label>
            </li>
          ))}
        </ul>
      )}
      <label className="cac-field">
        <span>Commit message</span>
        <input type="text" value={message} placeholder="what changed and why (optional)" onChange={(e) => setMessage(e.target.value)} aria-label="Commit message" />
      </label>
      <button type="button" className="sk-btn sk-btn-primary" disabled={nothing || exp.isPending} onClick={run}>
        {exp.isPending ? 'Exporting...' : 'Export and commit'}
      </button>
      {exp.data?.warnings && exp.data.warnings.length > 0 && (
        <p className="cac-hint">{exp.data.warnings.length} object(s) skipped: {exp.data.warnings[0]}</p>
      )}
    </section>
  );
}

function History({ from, to, onPick }: { from: string | null; to: string | null; onPick: (c: Commit, index: number, items: Commit[]) => void }) {
  const h = useHistory();
  const toast = useToast();
  if (h.isLoading) return <Spinner label="Loading history" />;
  if (h.error != null) return <ErrorState error={h.error} onRetry={() => void h.refetch()} />;
  const items = h.data?.items ?? [];
  if (!items.length) return <EmptyState title="No commits yet" description="Export the catalog to create the first commit." />;
  return (
    <section className="cac-card" aria-label="Commit history">
      <h3>History <span className="cac-hint">{h.data?.repo}</span></h3>
      <ul className="cac-history">
        {items.map((c, i) => (
          <li key={c.sha} data-selected={c.sha === to || c.sha === from}>
            <button type="button" className="cac-commit" onClick={() => onPick(c, i, items)} aria-label={`Compare ${c.short}`}>
              <span className="cac-mono cac-sha">{c.short}</span>
              <span className="cac-msg">{c.message.split('\n')[0]}</span>
              <span className="cac-hint">{c.author} <RelativeTime value={c.time * 1000} /></span>
              {c.stats && <Counts s={c.stats} />}
            </button>
            <button
              type="button"
              className="sk-btn"
              aria-label={`Download ${c.short}`}
              onClick={() => downloadZip(c.sha).catch((e) => toast.error(errorMessage(e)))}
            >
              zip
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function DiffBody({ item, layout }: { item: DiffItem; layout: Layout }) {
  const rows = useMemo(() => (item.diff ? toRows(item.diff) : []), [item.diff]);
  if (!item.diff) return <p className="cac-hint">No diff text.</p>;
  if (layout === 'unified')
    return <pre className="cac-unified" aria-label="Unified diff">{item.diff.split('\n').map((l, i) => (
      <span key={i} className={l.startsWith('+') && !l.startsWith('+++') ? 'cac-l-add' : l.startsWith('-') && !l.startsWith('---') ? 'cac-l-del' : l.startsWith('@@') ? 'cac-l-hunk' : undefined}>{l + '\n'}</span>
    ))}</pre>;
  return (
    <div className="cac-split" aria-label="Side-by-side diff">
      {rows.map((r, i) =>
        r.kind === 'hunk' ? (
          <div key={i} className="cac-row cac-l-hunk"><span className="cac-cell cac-full">{r.left}</span></div>
        ) : (
          <div key={i} className="cac-row">
            <span className={`cac-cell ${r.kind === 'del' || r.kind === 'chg' ? 'cac-l-del' : ''}`}>{r.left}</span>
            <span className={`cac-cell ${r.kind === 'add' || r.kind === 'chg' ? 'cac-l-add' : ''}`}>{r.right}</span>
          </div>
        ),
      )}
    </div>
  );
}

function DiffViewer({ from, to, setFrom, setTo, commits }: { from: string | null; to: string | null; setFrom: (s: string) => void; setTo: (s: string) => void; commits: Commit[] }) {
  const diff = useDiff(from, to);
  const [layout, setLayout] = useState<Layout>('unified');
  const [filter, setFilter] = useState<Change | 'all'>('all');
  const [q, setQ] = useState('');
  const [sel, setSel] = useState<string | null>(null);
  const items = useMemo(
    () => (diff.data?.items ?? []).filter((i) => (filter === 'all' || i.change === filter) && i.name.includes(q.trim())),
    [diff.data, filter, q],
  );
  useEffect(() => {
    if (!items.some((i) => i.path === sel)) setSel(items[0]?.path ?? null);
  }, [items, sel]);
  const cur = items.find((i) => i.path === sel);
  return (
    <section className="cac-card cac-diff" aria-label="Diff viewer">
      <div className="cac-row-ctl">
        <label>From <select value={from ?? ''} onChange={(e) => setFrom(e.target.value)} aria-label="From version">
          {commits.map((c) => <option key={c.sha} value={c.sha}>{c.short} {c.message.split('\n')[0].slice(0, 40)}</option>)}
        </select></label>
        <label>To <select value={to ?? ''} onChange={(e) => setTo(e.target.value)} aria-label="To version">
          <option value={LIVE}>live catalog</option>
          {commits.map((c) => <option key={c.sha} value={c.sha}>{c.short} {c.message.split('\n')[0].slice(0, 40)}</option>)}
        </select></label>
        <span className="cac-push" />
        <div className="cac-toggle" role="group" aria-label="Layout">
          <button type="button" className="sk-btn" aria-pressed={layout === 'unified'} onClick={() => setLayout('unified')}>Unified</button>
          <button type="button" className="sk-btn" aria-pressed={layout === 'split'} onClick={() => setLayout('split')}>Side by side</button>
        </div>
      </div>
      {!from || !to ? <EmptyState title="Pick two versions" description="Select a commit from the history, or compare against the live catalog." /> : null}
      {from && to && diff.isLoading && <Spinner label="Computing diff" />}
      {diff.error != null && <ErrorState error={diff.error} onRetry={() => void diff.refetch()} />}
      {diff.data && (
        <>
          <div className="cac-row-ctl">
            <strong>{diff.data.summary.total} object{diff.data.summary.total === 1 ? '' : 's'} differ</strong>
            <Counts s={diff.data.summary} />
            <select value={filter} onChange={(e) => setFilter(e.target.value as Change | 'all')} aria-label="Filter by change">
              <option value="all">all changes</option><option value="added">added</option><option value="changed">changed</option><option value="removed">removed</option>
            </select>
            <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="filter objects" aria-label="Filter objects" />
          </div>
          {diff.data.summary.total === 0 ? (
            <EmptyState title="Identical" description="These two versions have no differences." />
          ) : (
            <div className="cac-diff-grid">
              <ul className="cac-files" aria-label="Changed objects">
                {items.map((i) => (
                  <li key={i.path}>
                    <button type="button" className="cac-file" aria-pressed={i.path === sel} onClick={() => setSel(i.path)}>
                      <span className="cac-badge" data-change={i.change}>{i.change}</span>
                      <span className="cac-mono">{i.name}</span>
                      <span className="cac-hint">{i.kind}{i.fields.length ? ` · ${i.fields.join(', ')}` : ''}</span>
                    </button>
                  </li>
                ))}
              </ul>
              <div className="cac-body">
                {cur ? <DiffBody item={cur} layout={layout} /> : <p className="cac-hint">No object matches the filter.</p>}
                {cur?.truncated && <p className="cac-hint">Diff truncated.</p>}
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}

export default function CatalogAsCodePage() {
  const history = useHistory();
  const commits = useMemo(() => history.data?.items ?? [], [history.data]);
  const [from, setFrom] = useState<string | null>(null);
  const [to, setTo] = useState<string | null>(null);

  // Default: last commit vs the live catalog.
  useEffect(() => {
    if (!from && !to && commits.length) {
      setFrom(commits[0].sha);
      setTo(LIVE);
    }
  }, [commits, from, to]);

  const pick = (c: Commit, i: number, items: Commit[]) => {
    setTo(c.sha);
    setFrom(items[i + 1]?.sha ?? c.sha);
  };
  return (
    <div>
      <PageHeader
        title="Catalog as code"
        subtitle="Export the Iceberg catalog (schemas, tables, views, managed MVs, tags, contacts) as a deterministic JSON tree in a git repository, and see exactly what changed between versions or against live."
      />
      <DriftBanner onCompare={(head) => { setFrom(head); setTo(LIVE); }} />
      <div className="cac-layout">
        <div className="cac-col">
          <ExportCard />
          <History from={from} to={to} onPick={pick} />
        </div>
        <DiffViewer from={from} to={to} setFrom={setFrom} setTo={setTo} commits={commits} />
      </div>
    </div>
  );
}
