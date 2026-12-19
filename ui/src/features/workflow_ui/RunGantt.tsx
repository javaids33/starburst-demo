import { useMemo } from 'react';
import { fmtDuration, statusTone } from '../../shell/components';
import { ganttLayout, toneState, topoOrder, type Edge } from './graph';
import type { NodeRun } from './api';

/** Gantt in dependency order, with a time axis, duration labels and collapsed idle gaps. */
export function RunGantt({ nodes, edges, onSelect }: { nodes: NodeRun[]; edges: Edge[]; onSelect?: (key: string) => void }) {
  const rows = useMemo(() => {
    const now = Date.now();
    const timed = nodes.filter((n) => n.started_at);
    const order = topoOrder(
      timed.map((n) => n.node_key),
      edges,
    );
    const byKey = new Map(timed.map((n) => [n.node_key, n]));
    return order.map((k) => {
      const n = byKey.get(k) as NodeRun;
      const s = Date.parse(n.started_at as string);
      return { n, s, e: n.finished_at ? Date.parse(n.finished_at) : now };
    });
  }, [nodes, edges]);
  const layout = useMemo(() => ganttLayout(rows.map((r) => ({ id: r.n.node_key, start: r.s, end: r.e }))), [rows]);
  if (rows.length === 0) return <div className="sk-empty">No nodes have started yet</div>;
  const bar = new Map(layout.bars.map((b) => [b.id, b]));
  return (
    <div className="wf-gantt" role="list" aria-label="Run Gantt">
      <div className="wf-gantt-row wf-gantt-axis">
        <span />
        <div className="wf-gantt-lane">
          {layout.ticks.map((t) => (
            <span key={t.pos} className="wf-gantt-tick" style={{ left: `${t.pos}%` }}>
              {t.label}
            </span>
          ))}
        </div>
      </div>
      {rows.map(({ n, s, e }) => {
        const b = bar.get(n.node_key);
        if (!b) return null;
        const label = n.state === 'held' ? 'held' : fmtDuration((e - s) / 1000);
        return (
          <div className="wf-gantt-row" key={n.node_key} role="listitem">
            <button type="button" className="wf-gantt-label" title={n.node_key} onClick={() => onSelect?.(n.node_key)}>
              {n.node_key}
            </button>
            <div className="wf-gantt-lane">
              {layout.breaks.map((br) => (
                <span key={br.pos} className="wf-gantt-break" style={{ left: `${br.pos}%` }} title={`${fmtDuration(br.skippedS)} idle (collapsed)`} />
              ))}
              <div
                className="wf-gantt-bar"
                data-tone={statusTone(toneState(n.state))}
                data-testid={`gantt-bar-${n.node_key}`}
                title={`${n.node_key} (${n.state}): ${n.started_at} to ${n.finished_at ?? 'running'}, ${fmtDuration((e - s) / 1000)}`}
                style={{ left: `${b.left}%`, width: `${b.width}%` }}
              />
              <span className="wf-gantt-dur" style={{ left: `${Math.min(b.left + b.width, 88)}%` }}>
                {label}
              </span>
            </div>
          </div>
        );
      })}
      {layout.breaks.length > 0 && <div className="wf-muted">Idle gaps are collapsed (marked with a dashed line); hover the marker for the skipped time.</div>}
    </div>
  );
}
