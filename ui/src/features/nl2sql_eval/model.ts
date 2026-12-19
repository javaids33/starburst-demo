export interface EvalRun {
  id: string;
  provider: string | null;
  model: string | null;
  run_as: string;
  state: string;
  total: number;
  started_at: string | null;
  finished_at: string | null;
  accuracy: number | null;
  validated_rate: number | null;
  avg_latency_ms: number | null;
  error: string | null;
}

export interface EvalResult {
  case_id: string;
  question: string;
  gold_sql: string;
  generated_sql: string | null;
  validated: boolean;
  match: boolean;
  error: string | null;
  latency_ms: number | null;
}

export interface EvalRunDetail extends EvalRun {
  results: EvalResult[];
  total_results: number;
}

export type Verdict = 'both-pass' | 'both-fail' | 'improved' | 'regressed' | 'missing';

export interface CaseComparison {
  case_id: string;
  question: string;
  a: EvalResult | undefined;
  b: EvalResult | undefined;
  verdict: Verdict;
}

/** Per-case comparison of run A (baseline) against run B (candidate), in case id order. */
export function compareRuns(a: EvalResult[], b: EvalResult[]): CaseComparison[] {
  const ma = new Map(a.map((r) => [r.case_id, r] as const));
  const mb = new Map(b.map((r) => [r.case_id, r] as const));
  const ids = Array.from(new Set([...ma.keys(), ...mb.keys()])).sort();
  return ids.map((id) => {
    const ra = ma.get(id);
    const rb = mb.get(id);
    const question = (ra ?? rb)?.question ?? '';
    let verdict: Verdict;
    if (!ra || !rb) verdict = 'missing';
    else if (ra.match && rb.match) verdict = 'both-pass';
    else if (!ra.match && !rb.match) verdict = 'both-fail';
    else if (rb.match) verdict = 'improved';
    else verdict = 'regressed';
    return { case_id: id, question, a: ra, b: rb, verdict };
  });
}

/** Fraction -> "87.5%"; null/undefined -> em dash. */
export function pct(v: number | null | undefined): string {
  return v == null ? '\u2014' : `${(v * 100).toFixed(1)}%`;
}

export function isRunning(state: string | null | undefined): boolean {
  return state === 'running';
}

/** Runs recorded before the provider guard (provider "none") scored nothing; their accuracy is not meaningful. */
export function scored(r: Pick<EvalRun, 'provider' | 'state'>): boolean {
  return r.state === 'succeeded' && !!r.provider && r.provider !== 'none';
}
