import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { errorMessage } from '../../shell/components';
import { CHILD_LIMIT, childNodes, childRequests, nodeFromRow, rootNodes, type TreeNode } from './model';
import { listObjects, qk } from './api';
import type { InventoryRow, Items } from './types';

const GLYPH: Record<TreeNode['kind'], string> = { catalog: '▦', schema: '▤', table: '▦', view: '◎', column: '•' };

/** Load the direct children of a node (one or more inventory queries, filtered client side). */
export async function loadChildren(node: TreeNode, untagged: boolean): Promise<TreeNode[]> {
  const reqs = childRequests(node);
  if (reqs.length === 0) return [];
  const pages = await Promise.all(
    reqs.map((r) => listObjects({ level: r.level, catalog: r.catalog, q: r.q, untagged, limit: CHILD_LIMIT })),
  );
  return childNodes(node, pages.flatMap((p: Items<InventoryRow>) => p.items));
}

interface SelectProps {
  untagged: boolean;
  selected: string;
  onSelect: (n: TreeNode) => void;
}

/** Lazy object tree: catalogs, then schemas, tables/views, columns. Each level loads on expand. */
export function ObjectTree({ untagged, selected, onSelect }: SelectProps) {
  const roots = useQuery({
    queryKey: qk.roots(untagged),
    queryFn: async () => rootNodes((await listObjects({ level: 'catalog', untagged, limit: CHILD_LIMIT })).items),
    retry: false,
  });
  if (roots.isLoading) return <div className="gm-muted">Loading objects…</div>;
  if (roots.error) return <div className="gm-error">{errorMessage(roots.error)}</div>;
  const nodes = roots.data ?? [];
  if (nodes.length === 0) {
    return (
      <div className="gm-muted" data-testid="gm-tree-empty">
        {untagged ? 'Every catalog has tags or contacts.' : 'No catalogs in the inventory yet.'}
      </div>
    );
  }
  return (
    <ul className="gm-tree" data-testid="gm-tree">
      {nodes.map((n) => (
        <TreeItem key={n.id} node={n} depth={0} untagged={untagged} selected={selected} onSelect={onSelect} />
      ))}
    </ul>
  );
}

function TreeItem({ node, depth, untagged, selected, onSelect }: SelectProps & { node: TreeNode; depth: number }) {
  const [open, setOpen] = useState(false);
  const expandable = childRequests(node).length > 0;
  const kids = useQuery({
    queryKey: qk.children(node.id, untagged),
    queryFn: () => loadChildren(node, untagged),
    enabled: open && expandable,
    retry: false,
  });
  const indent = { paddingLeft: depth * 14 + 4 };
  const childIndent = { paddingLeft: (depth + 1) * 14 + 22 };
  const cls = ['gm-node', selected === node.id ? 'is-selected' : '', node.dropped ? 'is-dropped' : ''].filter(Boolean).join(' ');
  return (
    <li>
      <div className={cls} style={indent} data-testid={`gm-node-${node.id}`}>
        {expandable ? (
          <button
            type="button"
            className="gm-toggle"
            aria-expanded={open}
            aria-label={`${open ? 'Collapse' : 'Expand'} ${node.label}`}
            onClick={() => setOpen((o) => !o)}
          >
            {open ? '▾' : '▸'}
          </button>
        ) : (
          <span className="gm-toggle-spacer" />
        )}
        <button type="button" className="gm-label" onClick={() => onSelect(node)} title={node.id}>
          <span className="gm-kind" aria-hidden="true">{GLYPH[node.kind]}</span>
          <span className="gm-name">{node.label}</span>
        </button>
      </div>
      {open && expandable && (
        <div>
          {kids.isLoading && <div className="gm-muted" style={childIndent}>Loading…</div>}
          {kids.error && <div className="gm-error" style={childIndent}>{errorMessage(kids.error)}</div>}
          {kids.data && kids.data.length === 0 && <div className="gm-muted" style={childIndent}>Empty</div>}
          {kids.data && kids.data.length > 0 && (
            <ul>
              {kids.data.map((c) => (
                <TreeItem key={c.id} node={c} depth={depth + 1} untagged={untagged} selected={selected} onSelect={onSelect} />
              ))}
            </ul>
          )}
        </div>
      )}
    </li>
  );
}

/** Flat search over every level; replaces the tree while a query is typed. */
export function SearchResults({ q, untagged, selected, onSelect }: SelectProps & { q: string }) {
  const hits = useQuery({
    queryKey: qk.search(q, untagged),
    queryFn: () => listObjects({ q, untagged, limit: 200 }),
    retry: false,
  });
  if (hits.isLoading) return <div className="gm-muted">Searching…</div>;
  if (hits.error) return <div className="gm-error">{errorMessage(hits.error)}</div>;
  const data = hits.data;
  if (!data || data.items.length === 0) return <div className="gm-muted">No matches.</div>;
  return (
    <div data-testid="gm-search-results">
      <div className="gm-muted">
        {data.items.length} of {data.total} shown
      </div>
      <ul className="gm-tree">
        {data.items.map((r) => {
          const n = nodeFromRow(r);
          return (
            <li key={r.fqn}>
              <button
                type="button"
                className={`gm-hit${selected === n.id ? ' is-selected' : ''}`}
                data-testid={`gm-hit-${r.fqn}`}
                onClick={() => onSelect(n)}
              >
                <span className="gm-kind" aria-hidden="true">{GLYPH[r.level]}</span>
                <span className="sk-mono">{r.fqn}</span>
                <span className="gm-pill">{r.level}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
