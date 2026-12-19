import { describe, expect, it } from 'vitest';
import { flattenPlan, parseDuration, parseLineage, parseOperators, parsePlanTree, parseSimilar, parseSize, timingSegments } from '../model';

describe('model', () => {
  it('parses durations and sizes', () => {
    expect(parseDuration('324.87us')).toBeCloseTo(0.00032487);
    expect(parseDuration('1.5m')).toBe(90);
    expect(parseDuration('0.00ns')).toBe(0);
    expect(parseDuration(undefined)).toBe(0);
    expect(parseSize('749B')).toBe(749);
    expect(parseSize('1.5MB')).toBe(1.5 * 1024 * 1024);
  });
  it('aggregates operators by plan node and accepts JSON strings', () => {
    const ops = parseOperators([
      { stageId: 1, operatorId: 0, planNodeId: '6', operatorType: 'ScanFilterAndProjectOperator', addInputWall: '10ms', getOutputWall: '5ms', inputPositions: 100, outputPositions: 50, blockedWall: '1ms' },
      JSON.stringify({ stageId: 1, operatorId: 1, planNodeId: '6', operatorType: 'TaskOutputOperator', getOutputWall: '5ms', inputPositions: 50, outputPositions: 50 }),
      'not json',
    ]);
    expect(ops).toHaveLength(2);
    const tree = parsePlanTree({ '1': { id: '8', name: 'Output', children: [{ id: '6', name: 'TableScan', descriptor: { table: 't' }, children: [] }] } });
    const rows = flattenPlan(tree, ops);
    expect(rows.map((r) => [r.node.name, r.depth])).toEqual([['Output', 0], ['TableScan', 1]]);
    expect(rows[1].stats?.wall).toBeCloseTo(0.02);
    expect(rows[1].stats?.inputRows).toBe(150);
    expect(rows[0].stats).toBeNull();
  });
  it('handles missing data', () => {
    expect(parseOperators(null)).toEqual([]);
    expect(parsePlanTree(null)).toEqual([]);
    expect(parseLineage(null).columns).toEqual([]);
    expect(parseSimilar({ items: [{ query_id: 'a' }, 5] })).toHaveLength(1);
  });
  it('computes timing percentages', () => {
    const s = timingSegments({ queued_s: 1, analysis_s: 1, planning_s: 2, execution_s: 4 });
    expect(s.map((x) => x.pct)).toEqual([12.5, 12.5, 25, 50]);
    expect(timingSegments({}).every((x) => x.pct === 0)).toBe(true);
  });
});

import { parseSqlInputTables, statementLabel } from '../model';
describe('sql fallbacks', () => {
  it('parses input tables and skips CTEs', () => {
    const sql = 'CREATE TABLE iceberg.acme.out AS WITH x AS (SELECT * FROM iceberg.acme.stg_lineitem) SELECT * FROM x JOIN "iceberg"."acme_src"."supplier" s ON 1=1 -- from nope.t';
    expect(parseSqlInputTables(sql)).toEqual(['iceberg.acme.stg_lineitem', 'iceberg.acme_src.supplier']);
  });
  it('labels CTAS', () => {
    expect(statementLabel('create table a.b.c as select 1', 'INSERT')).toBe('CREATE TABLE AS');
    expect(statementLabel('insert into a select 1', 'INSERT')).toBe('INSERT');
  });
});
