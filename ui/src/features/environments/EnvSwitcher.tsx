import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useFeatureInstalled } from '../../shell/api';
import { useEnvironments } from './model';
import { readStoredEnv, writeStoredEnv } from './localEnv';

/** Topbar env switcher. Choosing an env stores it in localStorage 'console.env' (sent by shell/trino.ts runSql). */
export function EnvSwitcher() {
  const installed = useFeatureInstalled('environments');
  const envs = useEnvironments(installed);
  const qc = useQueryClient();
  const [selected, setSelected] = useState<string | null>(() => readStoredEnv());

  if (!installed || !envs.data) return null;
  const items = envs.data.items;
  if (items.length === 0) return null;
  const local = items.find((e) => e.is_local)?.name ?? items[0].name;
  const value = selected && items.some((e) => e.name === selected) ? selected : local;

  const onChange = (name: string) => {
    setSelected(name);
    writeStoredEnv(name === local ? null : name);
    void qc.invalidateQueries();
  };

  return (
    <label className="sk-env-switcher" title="Environment for editor queries">
      <span className="sk-env-switcher-label">Env</span>
      <select aria-label="Environment" value={value} onChange={(e) => onChange(e.target.value)}>
        {items.map((e) => (
          <option key={e.name} value={e.name}>
            {e.name} ({e.kind})
          </option>
        ))}
      </select>
    </label>
  );
}
