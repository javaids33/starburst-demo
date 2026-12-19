import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../shell/api';
import { EmptyState, ErrorState, KeyValueList, PageHeader, RelativeTime, Spinner, StatusBadge, useUrlFilters } from '../../shell/components';
import { LineageGraph } from './LineageGraph';
import {
  NODE_CAP, analyzeBroken, catalogHref, definitionHref, editorHref, freshTone, neighbours, shortName,
  type ColumnEdge, type LEdge, type LGraph, type LNode,
} from './lib';

export function useDecorated(root: string, direction: string, depth: number, columns: boolean, versions = false) {
  return useQuery({
    queryKey: ['lineage_ui', 'decorated', root, direction, depth, columns, versions],
    queryFn: () => api.get<LGraph>('/lineage_ui/decorated', { root, direction, depth, columns, versions }),
    enabled: !!root,
    refetchInterval: 30_000,
    retry: false,
  });
}

function NodeList({ title, items, onPick, testId }: { title: string; items: LNode[]; onPick: (id: string) => void; testId: string }) {
  return (
    <section data-testid={testId}>
      <h4>{title}</h4>
      {items.length === 0 ? (
        <span className="sk-muted">none in view</span>
      ) : (
        <ul className="lin-nb">
          {items.map((n) => (
            <li key={n.id}>
              <button className="sk-btn" onClick={() => onPick(n.id)} title={n.id}>
                {shortName(n.id)}
              </button>{' '}
              <span className="sk-badge" data-tone={freshTone(n.last_refreshed_at)}>
                {n.last_refreshed_at ? <RelativeTime value={n.last_refreshed_at} /> : 'unknown'}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function SidePanel({ node, nodes, edges, onPick, onClose }: { node: LNode; nodes: LNode[]; edges: LEdge[]; onPick: (id: string) => void; onClose: () => void }) {
  const { builtFrom, usedBy } = neighbours(node.id, nodes, edges);
  const cols = useQuery({
    queryKey: ['lineage_ui', 'columns', node.id],
    queryFn: () => api.get<{ items?: { column?: string; name?: string }[] } | unknown>('/lineage/columns', { fqn: node.id }),
    retry: false,
  });
  const colRows = (cols.data as { items?: { src_col?: string; dst_col?: string }[] } | undefined)?.items;
  return (
    <aside className="sk-card lin-side" data-testid="lineage-side">
      <button className="sk-btn" style={{ float: 'right' }} onClick={onClose} aria-label="Close panel">
        x
      </button>
      <h3>{node.id}</h3>
      <KeyValueList
        items={[
          { label: 'Kind', value: node.kind },
          { label: 'Owner', value: node.owner ?? '-' },
          { label: 'Team', value: node.team ?? '-' },
          {
            label: 'Freshness',
            value: (
              <span className="sk-badge" data-tone={freshTone(node.last_refreshed_at)}>
                {node.last_refreshed_at ? <RelativeTime value={node.last_refreshed_at} /> : 'unknown'}
              </span>
            ),
          },
          { label: 'Health', value: node.health_score ?? '-' },
          ...(node.serving_version ? [{ label: 'Serving', value: `v${node.serving_version}` }] : []),
        ]}
      />
      <NodeList title="Built from" items={builtFrom} onPick={onPick} testId="lin-built-from" />
      <NodeList title="Used by" items={usedBy} onPick={onPick} testId="lin-used-by" />
      <section>
        <h4>Recent runs</h4>
        {node.last_run ? (
          <div>
            <StatusBadge state={node.last_run.state} /> {node.last_run.name} <RelativeTime value={node.last_run.at} />
            {node.last_run.error && <div className="sk-muted">{node.last_run.error}</div>}
          </div>
        ) : (
          <span className="sk-muted">none</span>
        )}
      </section>
      <section>
        <h4>Open incidents</h4>
        {node.open_incidents.length === 0 ? (
          <span className="sk-muted">none</span>
        ) : (
          <ul>
            {node.open_incidents.map((i) => (
              <li key={i.id}>
                <StatusBadge state={i.severity} /> {i.title}
              </li>
            ))}
          </ul>
        )}
      </section>
      <section>
        <h4>Columns</h4>
        {colRows && colRows.length > 0 ? (
          <ul>
            {[...new Set(colRows.map((c) => c.dst_col ?? c.src_col ?? ''))].filter(Boolean).map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        ) : (
          <span className="sk-muted">no column lineage</span>
        )}
      </section>
      <section style={{ display: 'flex', gap: 8 }}>
        <Link className="sk-btn" to={catalogHref(node.id)}>
          Open in catalog
        </Link>
        <Link className="sk-btn" to={editorHref(node.id)}>
          Open in editor
        </Link>
        <Link className="sk-btn" to={definitionHref(node.id)}>
          View definition
        </Link>
      </section>
    </aside>
  );
}

function columnView(g: LGraph): { nodes: LNode[]; edges: LEdge[] } {
  const ce: ColumnEdge[] = g.column_edges ?? [];
  const ids = new Set<string>();
  ce.forEach((c) => (ids.add(`${c.src_table}.${c.src_col}`), ids.add(`${c.dst_table}.${c.dst_col}`)));
  const base = (id: string): LNode => {
    const t = g.nodes.find((n) => id.startsWith(n.id + '.'));
    return { ...(t ?? ({} as LNode)), id, kind: 'column', open_incidents: [], last_run_state: null, last_run: null, health_score: null, owner: null, team: null, last_refreshed_at: t?.last_refreshed_at ?? null, last_write_at: null };
  };
  return {
    nodes: [...ids].sort().map(base),
    edges: ce.map((c) => ({ src: `${c.src_table}.${c.src_col}`, dst: `${c.dst_table}.${c.dst_col}`, edge_type: c.transform, run_count: 0, last_query_id: null, stale: false })),
  };
}

export default function Page() {
  const [f, setF] = useUrlFilters({ root: '', direction: 'both', up: '4', down: '3', columns: '', broken: '', versions: '' });
  const [rootInput, setRootInput] = useState(f.root);
  const [selected, setSelected] = useState<string | null>(f.root || null);
  const [hover, setHover] = useState<LEdge | null>(null);
  const up = f.up === '0' ? 0 : Number(f.up) || 4;
  const down = f.down === '0' ? 0 : Number(f.down) || 3;
  const versions = f.versions === '1';
  const columns = f.columns === '1';
  const brokenOnly = f.broken === '1';
  const depth = Math.max(up, down);
  const direction = up > 0 && down > 0 ? 'both' : up > 0 ? 'up' : 'down';
  const sugg = useQuery({
    queryKey: ['lineage_ui', 'suggest', rootInput.trim().toLowerCase()],
    queryFn: () => api.get<{ items?: { fqn: string }[] }>('/explorer_search/', { q: rootInput.trim(), limit: 20 }),
    enabled: rootInput.trim().length >= 2 && rootInput.trim() !== f.root,
    retry: false,
    staleTime: 30_000,
  });
  const suggestions = useMemo(
    () => [...new Set((sugg.data?.items ?? []).map((i) => i.fqn).filter((x) => x && (versions || !/__v\d+$/.test(x))))],
    [sugg.data, versions],
  );
  const q = useDecorated(f.root, direction, depth, columns, versions);
  useEffect(() => setRootInput(f.root), [f.root]);
  useEffect(() => {
    if (f.root) setSelected(f.root);
  }, [f.root]);

  const g = q.data;
  const nodes = useMemo(() => g?.nodes ?? [], [g]);
  const edges = useMemo(() => g?.edges ?? [], [g]);
  const broken = useMemo(() => (brokenOnly && g ? analyzeBroken(nodes, edges) : null), [brokenOnly, g, nodes, edges]);
  const col = useMemo(() => (columns && g ? columnView(g) : null), [columns, g]);
  const sel = nodes.find((n) => n.id === selected) ?? null;

  return (
    <div className="lin-page">
      <PageHeader title="Lineage map" subtitle="Dependencies with freshness, failures and owners" />
      <form
        className="lin-controls"
        onSubmit={(e) => {
          e.preventDefault();
          setF({ root: rootInput.trim().toLowerCase() });
        }}
      >
        <input
          className="sk-input"
          list="lin-suggest"
          style={{ minWidth: 280 }}
          placeholder="catalog.schema.table"
          aria-label="Root table"
          value={rootInput}
          onChange={(e) => setRootInput(e.target.value)}
        />
        <datalist id="lin-suggest">
          {suggestions.map((s) => (
            <option key={s} value={s} />
          ))}
        </datalist>
        <button className="sk-btn sk-btn-primary" type="submit">
          Show
        </button>
        <label>
          Upstream {up}
          <input type="range" min={0} max={6} value={up} aria-label="Upstream depth" onChange={(e) => setF({ up: e.target.value })} />
        </label>
        <label>
          Downstream {down}
          <input type="range" min={0} max={6} value={down} aria-label="Downstream depth" onChange={(e) => setF({ down: e.target.value })} />
        </label>
        <label>
          <input type="checkbox" checked={columns} onChange={(e) => setF({ columns: e.target.checked ? '1' : '' })} /> Column mode
        </label>
        <label>
          <input type="checkbox" checked={versions} onChange={(e) => setF({ versions: e.target.checked ? '1' : '' })} /> Show MV versions
        </label>
        <label>
          <input type="checkbox" checked={brokenOnly} onChange={(e) => setF({ broken: e.target.checked ? '1' : '' })} /> Broken flows only
        </label>
      </form>
      {!f.root && <EmptyState title="Pick a table" description="Enter a fully qualified table name to draw its lineage." />}
      {f.root && q.isLoading && <Spinner label="Loading lineage" />}
      {f.root && q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {g && (
        <>
          {(g.truncated || nodes.length >= NODE_CAP) && (
            <div className="sk-card" role="alert" data-testid="cap-warning">
              Graph truncated at {NODE_CAP} nodes. Reduce the depth to see everything.
            </div>
          )}
          {broken && (
            <div data-testid="root-causes">
              <strong>Root causes</strong>
              {broken.causes.length === 0 ? (
                <span className="sk-muted"> none, everything looks healthy</span>
              ) : (
                <ul className="lin-causes">
                  {broken.causes.map((c) => (
                    <li key={c}>
                      <button className="sk-btn lin-cause" onClick={() => setSelected(c)} data-root-cause={broken.rootCauses.has(c)}>
                        {c}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          <div className="lin-body">
            <div className="lin-main">
              <LineageGraph
                nodes={col ? col.nodes : nodes}
                edges={col ? col.edges : edges}
                root={f.root}
                selected={selected}
                broken={col ? null : broken}
                onSelect={setSelected}
                onEdgeHover={setHover}
              />
              <div className="lin-edge-tip" data-testid="edge-tip">
                {hover ? `${hover.src} -> ${hover.dst}: ${hover.run_count} runs, last query ${hover.last_query_id ?? '-'}` : ' '}
              </div>
            </div>
            {sel && <SidePanel node={sel} nodes={nodes} edges={edges} onPick={setSelected} onClose={() => setSelected(null)} />}
          </div>
        </>
      )}
    </div>
  );
}
