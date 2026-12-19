import { deployState, nameProblem, routineCatalogWarning, toMarkers } from '../lib';

describe('business_logic lib', () => {
  it('maps diagnostics to markers, shifting view lines for the CREATE VIEW wrapper', () => {
    const d = [{ idx: 0, severity: 'error' as const, message: 'x', line: 2, col: 5 }];
    expect(toMarkers(d, 'view')[0]).toMatchObject({ startLine: 1, startColumn: 5, severity: 'error' });
    expect(toMarkers(d, 'snippet')[0].startLine).toBe(2);
  });

  it('describes deploy state', () => {
    expect(deployState({ kind: 'snippet', deployed: false, stale: false })).toBe('n/a');
    expect(deployState({ kind: 'view', deployed: false, stale: false })).toBe('not deployed');
    expect(deployState({ kind: 'view', deployed: true, stale: true })).toBe('stale');
    expect(deployState({ kind: 'view', deployed: true, stale: false })).toBe('deployed');
  });

  it('validates names and routine catalogs', () => {
    expect(nameProblem('view', 'a.b')).toMatch(/catalog/);
    expect(nameProblem('view', 'a.b.c')).toBeNull();
    expect(nameProblem('snippet', 'daily_filter')).toBeNull();
    expect(routineCatalogWarning('routine', 'iceberg.s.f')).toMatch(/memory/);
    expect(routineCatalogWarning('routine', 'memory.s.f')).toBeNull();
  });
});
