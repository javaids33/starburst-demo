import { useEffect, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ErrorState, Spinner, errorMessage, pushToast } from '../../shell/components';
import {
  FONT_MAX,
  FONT_MIN,
  THEME_OPTIONS,
  applyThemePref,
  fetchPrefs,
  savePrefs,
  type Prefs,
  type ThemePref,
} from './model';

const PREFS_KEY = ['settings', 'prefs'] as const;

interface Form {
  theme: ThemePref;
  default_catalog: string;
  default_schema: string;
  editor_font_size: number;
}

function toForm(p: Prefs): Form {
  return {
    theme: p.theme,
    default_catalog: p.default_catalog ?? '',
    default_schema: p.default_schema ?? '',
    editor_font_size: p.editor_font_size,
  };
}

export function ProfileTab() {
  const qc = useQueryClient();
  const prefs = useQuery({ queryKey: PREFS_KEY, queryFn: fetchPrefs, retry: false });
  const [form, setForm] = useState<Form | null>(null);

  useEffect(() => {
    if (prefs.data && !form) setForm(toForm(prefs.data));
  }, [prefs.data, form]);

  const save = useMutation({
    mutationFn: (body: Partial<Prefs>) => savePrefs(body),
    onSuccess: (p) => {
      applyThemePref(p.theme);
      setForm(toForm(p));
      qc.setQueryData(PREFS_KEY, p);
      pushToast('Preferences saved', 'success');
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  if (prefs.isLoading) return <Spinner label="Loading preferences" />;
  if (prefs.error) return <ErrorState error={prefs.error} onRetry={() => void prefs.refetch()} />;
  if (!form) return null;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const size = Number(form.editor_font_size);
    if (!Number.isInteger(size) || size < FONT_MIN || size > FONT_MAX) {
      pushToast(`Editor font size must be ${FONT_MIN} to ${FONT_MAX}`, 'warn');
      return;
    }
    save.mutate({
      theme: form.theme,
      default_catalog: form.default_catalog.trim() || null,
      default_schema: form.default_schema.trim() || null,
      editor_font_size: size,
    });
  };

  const reset = () => {
    save.mutate({ theme: 'system', default_catalog: null, default_schema: null, editor_font_size: 13 });
  };

  return (
    <form className="sk-form" onSubmit={submit} style={{ maxWidth: 480, display: 'grid', gap: 12 }}>
      <label>
        Theme{' '}
        <select value={form.theme} onChange={(e) => setForm({ ...form, theme: e.target.value as ThemePref })}>
          {THEME_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </label>
      <label>
        Default catalog{' '}
        <input
          type="text"
          value={form.default_catalog}
          placeholder="none"
          onChange={(e) => setForm({ ...form, default_catalog: e.target.value })}
        />
      </label>
      <label>
        Default schema{' '}
        <input
          type="text"
          value={form.default_schema}
          placeholder="none"
          onChange={(e) => setForm({ ...form, default_schema: e.target.value })}
        />
      </label>
      <label>
        Editor font size{' '}
        <input
          type="number"
          min={FONT_MIN}
          max={FONT_MAX}
          value={form.editor_font_size}
          onChange={(e) => setForm({ ...form, editor_font_size: Number(e.target.value) })}
        />
      </label>
      <div style={{ display: 'flex', gap: 8 }}>
        <button type="submit" className="sk-btn primary" disabled={save.isPending}>
          Save preferences
        </button>
        <button type="button" className="sk-btn" disabled={save.isPending} onClick={reset}>
          Reset to defaults
        </button>
      </div>
    </form>
  );
}
