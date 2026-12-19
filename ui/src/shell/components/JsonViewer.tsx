import type { ReactNode } from 'react';

function Node({ k, v, depth, collapseAt }: { k?: string; v: unknown; depth: number; collapseAt: number }): ReactNode {
  const key = k != null ? <span className="sk-json-key">{k}: </span> : null;
  if (v === null || v === undefined) return <div className="sk-json-leaf">{key}<span className="sk-json-null">null</span></div>;
  if (typeof v === 'string') return <div className="sk-json-leaf">{key}<span className="sk-json-string">{JSON.stringify(v)}</span></div>;
  if (typeof v !== 'object') return <div className="sk-json-leaf">{key}<span className="sk-json-number">{String(v)}</span></div>;
  const isArr = Array.isArray(v);
  const entries: [string, unknown][] = isArr ? (v as unknown[]).map((x, i) => [String(i), x]) : Object.entries(v as object);
  const label = isArr ? `[${entries.length}]` : `{${entries.length}}`;
  return (
    <details open={depth < collapseAt}>
      <summary>
        {key}
        <span className="sk-muted">{label}</span>
      </summary>
      {entries.map(([ek, ev]) => (
        <Node key={ek} k={ek} v={ev} depth={depth + 1} collapseAt={collapseAt} />
      ))}
    </details>
  );
}

/** Collapsible JSON tree. `expandDepth` levels are open initially (default 2). */
export function JsonViewer({ value, expandDepth = 2 }: { value: unknown; expandDepth?: number }) {
  return (
    <div className="sk-json">
      <Node v={value} depth={0} collapseAt={expandDepth} />
    </div>
  );
}
