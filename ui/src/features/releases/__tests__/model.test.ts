import { describe, expect, it } from 'vitest';
import { actionsFor, defaultWindow, diffLineClass, fmtUtc, riskTone, stateTone, windowToIso } from '../model';

describe('releases model', () => {
  it('defaults the apply window to tomorrow 06:00 UTC', () => {
    expect(defaultWindow(new Date('2026-12-19T22:30:00Z'))).toBe('2026-12-20T06:00');
    expect(defaultWindow(new Date('2026-12-31T01:00:00Z'))).toBe('2027-01-01T06:00');
    expect(windowToIso('2026-12-20T06:00')).toBe('2026-12-20T06:00:00Z');
  });

  it('offers actions by state and blocks approval on errors', () => {
    expect(actionsFor('draft', 0).map((a) => a.action)).toEqual(['plan', 'delete']);
    const planned = actionsFor('planned', 0);
    expect(planned.find((a) => a.action === 'approve')).toMatchObject({ admin: true, primary: true });
    expect(actionsFor('planned', 2).find((a) => a.action === 'approve')?.primary).toBe(false);
    expect(actionsFor('scheduled', 0).map((a) => a.action)).toEqual(['unschedule', 'apply']);
    expect(actionsFor('applied', 0).map((a) => a.action)).toEqual(['rollback']);
    expect(actionsFor('failed', 0).map((a) => a.action)).toEqual(['apply', 'rollback']);
    expect(actionsFor('applying', 0)).toEqual([]);
    expect(actionsFor('rolled_back', 0)).toEqual([]);
  });

  it('maps tones and formats', () => {
    expect(stateTone('applied')).toBe('success');
    expect(stateTone('failed')).toBe('danger');
    expect(riskTone('critical')).toBe('danger');
    expect(riskTone(null)).toBe('muted');
    expect(fmtUtc('2026-12-20T06:00:00Z')).toBe('2026-12-20 06:00 UTC');
    expect(fmtUtc(null)).toBe('-');
    expect(diffLineClass('+x')).toBe('add');
    expect(diffLineClass('-x')).toBe('del');
    expect(diffLineClass('@@ -1 +1 @@')).toBe('hunk');
    expect(diffLineClass(' x')).toBe('ctx');
  });
});
