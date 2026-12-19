import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

const root = join(__dirname, '..');
const files = readdirSync(root).filter((f) => /\.(tsx?|css)$/.test(f));

describe('theme discipline', () => {
  it('finds component sources', () => expect(files.length).toBeGreaterThan(10));
  it.each(files)('%s has no hex colors or rgb()/hsl() literals', (f) => {
    const src = readFileSync(join(root, f), 'utf8');
    expect(src.match(/#[0-9a-fA-F]{3,8}\b/g) ?? []).toEqual([]);
    expect(src.match(/\b(rgba?|hsla?)\(/g) ?? []).toEqual([]);
  });
  it('index exports every component module', () => {
    const idx = readFileSync(join(root, 'index.ts'), 'utf8');
    for (const f of files.filter((x) => /\.tsx?$/.test(x) && x !== 'index.ts')) expect(idx).toContain(`'./${f.replace(/\.tsx?$/, '')}'`);
  });
});
