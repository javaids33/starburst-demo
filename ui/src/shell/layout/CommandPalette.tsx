import { useEffect, useMemo, useRef, useState } from 'react';
import { visibleModules } from '../registry';
import { toRoutePath } from '../routes';
import type { FeatureModule } from '../types';

export function CommandPalette({
  modules,
  onClose,
  onGo,
}: {
  modules: FeatureModule[];
  onClose: () => void;
  onGo: (path: string) => void;
}) {
  const [q, setQ] = useState('');
  const [sel, setSel] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => input.current?.focus(), []);

  const items = useMemo(() => {
    const all = visibleModules(modules).filter((m) => !/[:*]/.test(m.path.replace(/\/\*$/, '')));
    const needle = q.trim().toLowerCase();
    return all
      .filter((m) => !needle || m.title.toLowerCase().includes(needle) || m.id.includes(needle) || m.section.toLowerCase().includes(needle))
      .sort((a, b) => a.title.localeCompare(b.title));
  }, [modules, q]);

  const go = (m?: FeatureModule) => m && onGo(toRoutePath(m.path.replace(/\/?\*$/, '')));
  return (
    <div className="sk-palette-backdrop" onMouseDown={onClose}>
      <div className="sk-palette" role="dialog" aria-label="Command palette" onMouseDown={(e) => e.stopPropagation()}>
        <input
          ref={input}
          value={q}
          placeholder="Go to..."
          aria-label="Search pages"
          onChange={(e) => {
            setQ(e.target.value);
            setSel(0);
          }}
          onKeyDown={(e) => {
            if (e.key === 'Escape') onClose();
            else if (e.key === 'ArrowDown') {
              e.preventDefault();
              setSel((s) => Math.min(s + 1, items.length - 1));
            } else if (e.key === 'ArrowUp') {
              e.preventDefault();
              setSel((s) => Math.max(s - 1, 0));
            } else if (e.key === 'Enter') go(items[sel]);
          }}
        />
        <ul role="listbox">
          {items.map((m, i) => (
            <li key={m.id} role="option" aria-selected={i === sel} className={i === sel ? 'sel' : ''} onMouseEnter={() => setSel(i)} onClick={() => go(m)}>
              <span>{m.title}</span>
              <span className="sk-muted">{m.section}</span>
            </li>
          ))}
          {items.length === 0 && <li className="sk-muted">No matches</li>}
        </ul>
      </div>
    </div>
  );
}
