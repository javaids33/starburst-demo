import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { listCatalogs, listColumns, listSchemas, listTables } from './metadata';

interface Props {
  onInsert(fqn: string): void;
}

function useList<T>(key: unknown[], fn: () => Promise<T[]>, enabled: boolean) {
  return useQuery({ queryKey: ['qe', ...key], queryFn: fn, enabled, staleTime: 60_000, retry: false });
}

function Node({ label, depth, open, onToggle, onDouble, hint, leaf }: {
  label: string;
  depth: number;
  open?: boolean;
  onToggle?: () => void;
  onDouble?: () => void;
  hint?: string;
  leaf?: boolean;
}) {
  return (
    <div
      className="qe-node"
      style={{ paddingLeft: 6 + depth * 12 }}
      onClick={onToggle}
      onDoubleClick={onDouble}
      title={onDouble ? 'Double-click to insert' : undefined}
    >
      <span className="qe-caret">{leaf ? '' : open ? '\u25BE' : '\u25B8'}</span>
      <span className="qe-node-label">{label}</span>
      {hint && <span className="qe-node-hint">{hint}</span>}
    </div>
  );
}

function Columns({ c, s, t, depth, onInsert }: { c: string; s: string; t: string; depth: number; onInsert(x: string): void }) {
  const q = useList(['cols', c, s, t], () => listColumns(c, s, t), true);
  if (q.isLoading) return <div className="qe-node qe-muted" style={{ paddingLeft: 6 + depth * 12 }}>loading...</div>;
  return (
    <>
      {(q.data ?? []).map((x) => (
        <Node key={x.name} label={x.name} hint={x.type} depth={depth} leaf onDouble={() => onInsert(x.name)} />
      ))}
    </>
  );
}

function Tables({ c, s, onInsert }: { c: string; s: string; onInsert(x: string): void }) {
  const q = useList(['tables', c, s], () => listTables(c, s), true);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  if (q.isLoading) return <div className="qe-node qe-muted" style={{ paddingLeft: 42 }}>loading...</div>;
  if (q.error) return <div className="qe-node qe-muted" style={{ paddingLeft: 42 }}>unavailable</div>;
  return (
    <>
      {(q.data ?? []).map((t) => (
        <div key={t}>
          <Node
            label={t}
            depth={3}
            open={open[t]}
            onToggle={() => setOpen((o) => ({ ...o, [t]: !o[t] }))}
            onDouble={() => onInsert(`${c}.${s}.${t}`)}
          />
          {open[t] && <Columns c={c} s={s} t={t} depth={4} onInsert={onInsert} />}
        </div>
      ))}
    </>
  );
}

function Schemas({ c, onInsert }: { c: string; onInsert(x: string): void }) {
  const q = useList(['schemas', c], () => listSchemas(c), true);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  if (q.isLoading) return <div className="qe-node qe-muted" style={{ paddingLeft: 30 }}>loading...</div>;
  if (q.error) return <div className="qe-node qe-muted" style={{ paddingLeft: 30 }}>unavailable</div>;
  return (
    <>
      {(q.data ?? []).map((s) => (
        <div key={s}>
          <Node
            label={s}
            depth={2}
            open={open[s]}
            onToggle={() => setOpen((o) => ({ ...o, [s]: !o[s] }))}
            onDouble={() => onInsert(`${c}.${s}`)}
          />
          {open[s] && <Tables c={c} s={s} onInsert={onInsert} />}
        </div>
      ))}
    </>
  );
}

export function SchemaTree({ onInsert }: Props) {
  const q = useList(['catalogs'], listCatalogs, true);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  return (
    <div className="qe-tree" data-testid="schema-tree">
      {q.isLoading && <div className="qe-node qe-muted">loading...</div>}
      {q.error && <div className="qe-node qe-muted">catalogs unavailable</div>}
      {(q.data ?? []).map((c) => (
        <div key={c}>
          <Node
            label={c}
            depth={0}
            open={open[c]}
            onToggle={() => setOpen((o) => ({ ...o, [c]: !o[c] }))}
            onDouble={() => onInsert(c)}
          />
          {open[c] && <Schemas c={c} onInsert={onInsert} />}
        </div>
      ))}
    </div>
  );
}
