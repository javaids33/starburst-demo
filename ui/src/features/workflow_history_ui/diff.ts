/** Pure helpers for comparing two mirrored definition versions. */

export type DiffOp = { kind: 'same' | 'add' | 'del'; text: string };

/** Stable JSON with sorted object keys, so two equal definitions always produce equal text. */
export function stableJson(value: unknown): string {
  const sort = (v: unknown): unknown => {
    if (Array.isArray(v)) return v.map(sort);
    if (v && typeof v === 'object') {
      return Object.fromEntries(
        Object.keys(v as Record<string, unknown>)
          .sort()
          .map((k) => [k, sort((v as Record<string, unknown>)[k])]),
      );
    }
    return v;
  };
  return JSON.stringify(sort(value) ?? null, null, 2);
}

/** Line diff (LCS). Returns ops in order: same / del (only in a) / add (only in b). */
export function lineDiff(a: string, b: string): DiffOp[] {
  const x = a === '' ? [] : a.split('\n');
  const y = b === '' ? [] : b.split('\n');
  const n = x.length;
  const m = y.length;
  // dp[i][j] = LCS length of x[i:] and y[j:]
  const dp: Uint32Array[] = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      dp[i][j] = x[i] === y[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const out: DiffOp[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (x[i] === y[j]) {
      out.push({ kind: 'same', text: x[i] });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      out.push({ kind: 'del', text: x[i] });
      i++;
    } else {
      out.push({ kind: 'add', text: y[j] });
      j++;
    }
  }
  while (i < n) out.push({ kind: 'del', text: x[i++] });
  while (j < m) out.push({ kind: 'add', text: y[j++] });
  return out;
}

export function diffStats(ops: DiffOp[]): { added: number; removed: number } {
  let added = 0;
  let removed = 0;
  for (const o of ops) {
    if (o.kind === 'add') added++;
    else if (o.kind === 'del') removed++;
  }
  return { added, removed };
}

/**
 * The SQL text carried by a definition, if any: a string `sql` field, or `statements`
 * (a string or an array of strings). Returns null for definitions with no SQL.
 */
export function extractSql(definition: unknown): string | null {
  if (!definition || typeof definition !== 'object') return null;
  const d = definition as Record<string, unknown>;
  if (typeof d.sql === 'string') return d.sql;
  if (typeof d.statements === 'string') return d.statements;
  if (Array.isArray(d.statements) && d.statements.every((s) => typeof s === 'string')) {
    return (d.statements as string[]).map((s) => (s.trim().endsWith(';') ? s : s + ';')).join('\n\n');
  }
  return null;
}
