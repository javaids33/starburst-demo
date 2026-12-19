import { useMemo } from 'react';
import ReactFlow, { Background, Controls, Handle, MarkerType, Position, type Edge, type Node, type NodeProps } from 'reactflow';
import 'reactflow/dist/style.css';
import { RelativeTime, layoutDag } from '../../shell/components';
import { KIND_ICON, freshTone, isFailed, shortName, type Broken, type LEdge, type LNode } from './lib';
import './lineage.css';

interface NData {
  node: LNode;
  selected: boolean;
  isRoot: boolean;
  failed: boolean;
  tinted: boolean;
  cause: boolean;
  dim: boolean;
}

function LNodeView({ data }: NodeProps<NData>) {
  const { node } = data;
  const tone = freshTone(node.last_refreshed_at);
  return (
    <div
      className="lin-node"
      data-testid={`lin-node-${node.id}`}
      data-failed={data.failed}
      data-tinted={data.tinted}
      data-cause={data.cause}
      data-selected={data.selected}
      data-root={data.isRoot}
      data-dim={data.dim}
    >
      <Handle type="target" position={Position.Left} />
      <div className="lin-node-top">
        <span className="lin-kind" title={node.kind}>
          {KIND_ICON[node.kind] ?? KIND_ICON.table}
        </span>
        <span className="lin-name" title={node.id}>
          {shortName(node.id)}
        </span>
      </div>
      <div className="lin-node-meta">
        <span className="sk-badge" data-tone={tone} data-testid={`lin-fresh-${node.id}`}>
          {node.last_refreshed_at ? <RelativeTime value={node.last_refreshed_at} /> : 'unknown'}
        </span>
        {node.serving_version ? <span className="lin-owner" title="serving version">v{node.serving_version}</span> : null}
        {node.owner && <span className="lin-owner">{node.owner}</span>}
      </div>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}
const nodeTypes = { lin: LNodeView };

export interface LineageGraphProps {
  nodes: LNode[];
  edges: LEdge[];
  root: string;
  selected?: string | null;
  broken?: Broken | null;
  onSelect?: (id: string) => void;
  onEdgeHover?: (e: LEdge | null) => void;
  height?: number | string;
}

export function LineageGraph({ nodes, edges, root, selected, broken, onSelect, onEdgeHover, height = 520 }: LineageGraphProps) {
  const pos = useMemo(
    () => layoutDag(nodes, edges.map((e) => ({ source: e.src, target: e.dst })), 'LR'),
    [nodes, edges],
  );
  const rfNodes: Node<NData>[] = useMemo(
    () =>
      nodes.map((n) => ({
        id: n.id,
        type: 'lin',
        position: pos[n.id] ?? { x: 0, y: 0 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        data: {
          node: n,
          selected: selected === n.id,
          isRoot: root === n.id,
          failed: isFailed(n),
          tinted: !!broken && broken.tinted.has(n.id),
          cause: !!broken && broken.rootCauses.has(n.id),
          dim: !!broken && !broken.tinted.has(n.id) && !broken.causes.includes(n.id),
        },
      })),
    [nodes, pos, selected, root, broken],
  );
  const rfEdges: Edge[] = useMemo(
    () =>
      edges.map((e, i) => ({
        id: `${e.src}->${e.dst}#${e.edge_type}${i}`,
        source: e.src,
        target: e.dst,
        label: e.run_count > 0 ? `${e.run_count}x` : undefined,
        data: e,
        markerEnd: { type: MarkerType.ArrowClosed },
        style: { stroke: 'var(--text-muted)', strokeDasharray: e.stale || e.edge_type === 'view' ? '5 4' : undefined },
        labelStyle: { fill: 'var(--text-muted)', fontSize: 10 },
      })),
    [edges],
  );
  return (
    <div className="sk-dag lin-graph" style={{ height }} data-testid="lineage-graph">
      <ReactFlow
        nodes={rfNodes}
        edges={rfEdges}
        nodeTypes={nodeTypes}
        fitView
        nodesDraggable={false}
        nodesConnectable={false}
        onNodeClick={(_, n) => onSelect?.(n.id)}
        onEdgeMouseEnter={(_, e) => onEdgeHover?.((e.data as LEdge) ?? null)}
        onEdgeMouseLeave={() => onEdgeHover?.(null)}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="var(--border)" />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
