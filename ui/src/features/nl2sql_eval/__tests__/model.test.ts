import { compareRuns, pct, type EvalResult } from '../model';

const r = (case_id: string, match: boolean, question = `q ${case_id}`): EvalResult => ({
  case_id,
  question,
  gold_sql: 'SELECT 1',
  generated_sql: 'SELECT 1',
  validated: true,
  match,
  error: null,
  latency_ms: 1,
});

describe('compareRuns', () => {
  it('classifies every case by pass/fail change and orders by case id', () => {
    const a = [r('c2', true), r('c1', true), r('c3', false), r('c4', false)];
    const b = [r('c1', true), r('c2', false), r('c3', true), r('c4', false)];
    const out = compareRuns(a, b);
    expect(out.map((c) => c.case_id)).toEqual(['c1', 'c2', 'c3', 'c4']);
    expect(out.map((c) => c.verdict)).toEqual(['both-pass', 'regressed', 'improved', 'both-fail']);
  });

  it('marks cases present in only one run as missing', () => {
    const out = compareRuns([r('c1', true)], [r('c2', true)]);
    expect(out.map((c) => c.verdict)).toEqual(['missing', 'missing']);
    expect(out[1].question).toBe('q c2');
  });
});

describe('pct', () => {
  it('formats fractions and nulls', () => {
    expect(pct(0.875)).toBe('87.5%');
    expect(pct(null)).toBe('\u2014');
    expect(pct(undefined)).toBe('\u2014');
  });
});
