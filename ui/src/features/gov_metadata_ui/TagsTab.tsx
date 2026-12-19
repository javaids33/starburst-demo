import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { Spinner, errorMessage, pushToast } from '../../shell/components';
import { GOV_TAGS, invalidateMetadata, objectPath, qk } from './api';
import { SENSITIVITY_VALUES, type Effective, type Items, type TagRow, type TagsWriteResult } from './types';
import { distinctKeys, isInherited } from './model';

const RESERVED = 'sensitivity, domain, tier, description';

export function TagsTab({ fqn }: { fqn: string }) {
  const qc = useQueryClient();
  const tags = useQuery({
    queryKey: qk.tags(fqn),
    queryFn: () => api.get<Items<TagRow>>(objectPath(fqn, 'tags')),
    retry: false,
  });
  const eff = useQuery({
    queryKey: qk.effective(fqn),
    queryFn: () => api.get<Effective>(objectPath(fqn, 'effective')),
    retry: false,
  });
  const keyList = useQuery({
    queryKey: qk.tagKeys,
    queryFn: () => api.get<Items<TagRow>>(`${GOV_TAGS}/tags`),
    staleTime: 60_000,
    retry: false,
  });
  const [key, setKey] = useState('');
  const [value, setValue] = useState('');

  const keys = distinctKeys(keyList.data?.items ?? []);

  const add = useMutation({
    mutationFn: (body: { key: string; value: string }) => api.put<TagsWriteResult>(objectPath(fqn, 'tags'), body),
    onSuccess: (res, body) => {
      invalidateMetadata(qc);
      if (res.skipped?.includes(body.key)) {
        pushToast(`'${body.key}' was not written: a manual value is protected`, 'warn');
      } else {
        setKey('');
        setValue('');
        pushToast('Tag saved', 'success');
      }
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const remove = useMutation({
    mutationFn: (k: string) => api.del(objectPath(fqn, 'tags'), { key: k }),
    onSuccess: () => invalidateMetadata(qc),
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const k = key.trim();
    const v = value.trim();
    if (!k || !v) return;
    add.mutate({ key: k, value: v });
  };

  if (tags.isLoading) return <Spinner label="Loading tags" />;
  if (tags.error) return <div className="gm-error">{errorMessage(tags.error)}</div>;

  const own = tags.data?.items ?? [];
  const ownKeys = new Set(own.map((t) => t.key));
  const inherited = Object.entries(eff.data?.tags ?? {}).filter(
    ([k, t]) => !ownKeys.has(k) && isInherited(fqn, t.inherited_from),
  );

  return (
    <div data-testid="gm-tags">
      <div className="gm-chips" data-testid="gm-own-tags">
        {own.length === 0 && inherited.length === 0 && <span className="gm-muted">No tags on this object.</span>}
        {own.map((t) => (
          <span key={t.key} className="gm-chip" data-testid="gm-tag">
            <span>
              {t.key}: {t.value}
            </span>
            <span className="gm-chip-meta">
              {t.source}
              {t.confidence != null ? ` ${Math.round(t.confidence * 100)}%` : ''}
            </span>
            <button
              type="button"
              aria-label={`Remove ${t.key}`}
              disabled={remove.isPending}
              onClick={() => remove.mutate(t.key)}
            >
              ×
            </button>
          </span>
        ))}
      </div>

      {inherited.length > 0 && (
        <div className="gm-chips" data-testid="gm-inherited-tags">
          {inherited.map(([k, t]) => (
            <span key={k} className="gm-chip is-inherited" title={`inherited from ${t.inherited_from}`}>
              <span>
                {k}: {t.value}
              </span>
              <span className="gm-chip-meta">from {t.inherited_from}</span>
            </span>
          ))}
        </div>
      )}

      <form className="gm-form" onSubmit={submit} aria-label="Add tag">
        <input
          className="gm-input"
          aria-label="Tag key"
          placeholder="key"
          list="gm-tag-keys"
          value={key}
          onChange={(e) => setKey(e.target.value)}
        />
        <datalist id="gm-tag-keys">
          {keys.map((k) => (
            <option key={k} value={k} />
          ))}
        </datalist>
        <input
          className="gm-input"
          aria-label="Tag value"
          placeholder="value"
          list={key.trim() === 'sensitivity' ? 'gm-sensitivity-values' : undefined}
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
        <datalist id="gm-sensitivity-values">
          {SENSITIVITY_VALUES.map((v) => (
            <option key={v} value={v} />
          ))}
        </datalist>
        <button type="submit" className="sk-btn sk-btn-primary" disabled={!key.trim() || !value.trim() || add.isPending}>
          Add tag
        </button>
      </form>
      <div className="gm-hint">Reserved keys: {RESERVED}. Manual tags are never overwritten by inferred or AI values.</div>
    </div>
  );
}
