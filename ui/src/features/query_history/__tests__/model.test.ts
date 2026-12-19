import { fmtPct, pathFor, queryParams } from '../model';

describe('queryParams', () => {
  it('drops empty filters and maps text to q', () => {
    const p = queryParams({ since: '7d', user: ' alice ', source: '', state: 'FAILED', text: 'nation', tag: '', table: '', query_type: '' }, 2, 50);
    expect(p).toEqual({ since: '7d', internal: 'false', exclude_platform: 'true', limit: 50, offset: 50, user: 'alice', state: 'FAILED', q: 'nation' });
  });
  it('defaults since to 24h and offset to 0 on page 1', () => {
    const p = queryParams({ since: '', user: '' } as Record<string, string>, 1, 50);
    expect(p.since).toBe('24h');
    expect(p.offset).toBe(0);
    expect(p).not.toHaveProperty('user');
  });
});

describe('helpers', () => {
  it('fmtPct handles zero totals', () => {
    expect(fmtPct(0, 0)).toBe('0%');
    expect(fmtPct(1, 4)).toBe('25.0%');
  });
  it('pathFor encodes ids', () => {
    expect(pathFor('20260101_000000_00001_abcde')).toBe('/insights/queries/20260101_000000_00001_abcde');
    expect(pathFor('a/b')).toBe('/insights/queries/a%2Fb');
  });
});

describe('platform toggle', () => {
  it('excludes platform traffic by default and includes it when toggled', async () => {
    const { includePlatform } = await import('../model');
    expect(queryParams({ since: '24h' }, 1, 50).exclude_platform).toBe('true');
    expect(queryParams({ since: '24h', platform: '1' }, 1, 50).exclude_platform).toBe('false');
    expect(includePlatform({ platform: '1' })).toBe(true);
  });
});
