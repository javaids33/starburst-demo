import { fmtBytes, fmtDuration } from '../../shell/components';
import type { Anomaly } from './types';

export function causeText(m: Record<string, unknown>): string {
  const n = (k: string) => (typeof m[k] === 'number' ? (m[k] as number) : null);
  switch (m.cause) {
    case 'queueing':
      return `Queued ${fmtDuration(n('queued_s'))} (baseline ${fmtDuration(n('baseline_queued_s'))})${m.resource_group ? ` in resource group ${String(m.resource_group)}` : ''}`;
    case 'plan_change':
      return `Plan hash ${String(m.plan_hash)} differs from the usual ${String(m.baseline_plan_hash)}`;
    case 'data_growth':
      return n('bytes_ratio') != null
        ? `Input grew ${n('bytes_ratio')!.toFixed(2)}x (${fmtBytes(n('input_bytes'))} vs ${fmtBytes(n('baseline_input_bytes'))})`
        : `Input snapshot changed and records grew ${n('records_ratio')?.toFixed(2)}x`;
    case 'planning_slow':
      return `Planning took ${fmtDuration(n('planning_s'))} (baseline ${fmtDuration(n('baseline_planning_s'))})`;
    case 'connector_latency': {
      const op = m.dominant_operator as { operator?: string; wall_s?: number } | null | undefined;
      return `Same input size but CPU was only ${Math.round((n('cpu_wall_ratio') ?? 0) * 100)}% of wall time${op?.operator ? `; slowest operator ${op.operator} (${fmtDuration(op.wall_s)})` : ''}`;
    }
    default:
      return 'No single cause stands out';
  }
}

export default function Evidence({ a }: { a: Anomaly }) {
  const matches = a.cause_details?.matches ?? [{ cause: a.cause }];
  return (
    <ul>
      {matches.map((m, i) => (
        <li key={i}>
          <span className="sk-badge" data-tone={i === 0 ? 'warn' : 'muted'}>{String(m.cause)}</span> {causeText(m)}
        </li>
      ))}
    </ul>
  );
}
