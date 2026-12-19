import { useMemo } from 'react';
import dagre from 'dagre';
import ReactFlow, { Background, Controls, Handle, MarkerType, Position, type Connection, type Edge, type Node, type NodeProps } from 'reactflow';
import 'reactflow/dist/style.css';
import { statusTone } from './basic';

export interface DagNode {
  id: string;
  label: string;
  kind?: string;
  state?: string;
  badges?: string[];
}
export interface DagEdge {
  source: string;
  target: string;
  label?: string;
  dashed?: boolean;
}
export interface DagViewProps {
  nodes: DagNode[];
  edges: DagEdge[];
  direction?: 'LR' | 'TB';
  onNodeClick?: (id: string) => void;
  editable?: boolean;
  onConnect?: (source: string, target: string) => void;
  highlight?: Set<string>;
  height?: number | string;
}

const NODE_W = 180;
const NODE_H = 48;

/** Pure dagre layout: returns the top-left position of every node. */
export function layoutDag(nodes: { id: string }[], edges: { source: string; target: string }[], direction: 'LR' | 'TB' = 'LR'): Record<string, { x: number; y: number }> {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: direction, nodesep: 24, ranksep: 56 });
  g.setDefaultEdgeLabel(() => ({}));
  nodes.forEach((n) => g.setNode(n.id, { width: NODE_W, height: NODE_H }));
  const ids = new Set(nodes.map((n) => n.id));
  edges.forEach((e) => ids.has(e.source) && ids.has(e.target) && g.setEdge(e.source, e.target));
  dagre.layout(g);
  const out: Record<string, { x: number; y: number }> = {};
  nodes.forEach((n) => {
    const p = g.node(n.id);
    out[n.id] = { x: p.x - NODE_W / 2, y: p.y - NODE_H / 2 };
  });
  return out;
}

interface NodeData extends DagNode {
  dim: boolean;
  direction: 'LR' | 'TB';
}

function DagNodeView({ data }: NodeProps<NodeData>) {
  const horiz = data.direction === 'LR';
  return (
    <div className="sk-dag-node" data-tone={data.state ? statusTone(data.state) : undefined} data-dim={data.dim} data-testid={`dag-node-${data.id}`}>
      <Handle type="target" position={horiz ? Position.Left : Position.Top} />
      {data.kind && <div className="sk-dag-kind">{data.kind}</div>}
      <div style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={data.label}>
        {data.label}
      </div>
      {data.badges && data.badges.length > 0 && (
        <div className="sk-dag-badges">
          {data.badges.map((b) => (
            <span key={b} className="sk-badge" data-tone="muted">
              {b}
            </span>
          ))}
        </div>
      )}
      <Handle type="source" position={horiz ? Position.Right : Position.Bottom} />
    </div>
  );
}

const nodeTypes = { dag: DagNodeView };

export function DagView({ nodes, edges, direction = 'LR', onNodeClick, editable, onConnect, highlight, height = 400 }: DagViewProps) {
  const pos = useMemo(() => layoutDag(nodes, edges, direction), [nodes, edges, direction]);
  const rfNodes: Node<NodeData>[] = useMemo(
    () =>
      nodes.map((n) => ({
        id: n.id,
        type: 'dag',
        position: pos[n.id],
        data: { ...n, direction, dim: !!highlight && highlight.size > 0 && !highlight.has(n.id) },
        sourcePosition: direction === 'LR' ? Position.Right : Position.Bottom,
        targetPosition: direction === 'LR' ? Position.Left : Position.Top,
      })),
    [nodes, pos, direction, highlight],
  );
  const rfEdges: Edge[] = useMemo(
    () =>
      edges.map((e, i) => {
        const dim = !!highlight && highlight.size > 0 && !(highlight.has(e.source) && highlight.has(e.target));
        return {
          id: `${e.source}->${e.target}#${i}`,
          source: e.source,
          target: e.target,
          label: e.label,
          markerEnd: { type: MarkerType.ArrowClosed },
          style: { stroke: 'var(--text-muted)', strokeDasharray: e.dashed ? '5 4' : undefined, opacity: dim ? 0.3 : 1 },
          labelStyle: { fill: 'var(--text-muted)', fontSize: 10 },
        };
      }),
    [edges, highlight],
  );
  return (
    <div className="sk-dag" style={{ height }} data-testid="dagview">
      <ReactFlow
        nodes={rfNodes}
        edges={rfEdges}
        nodeTypes={nodeTypes}
        fitView
        nodesDraggable={!!editable}
        nodesConnectable={!!editable}
        elementsSelectable
        onNodeClick={(_, n) => onNodeClick?.(n.id)}
        onConnect={(c: Connection) => c.source && c.target && onConnect?.(c.source, c.target)}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="var(--border)" />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
