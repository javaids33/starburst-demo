import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, useFeatureInstalled } from '../../shell/api';
import { Spinner, errorMessage, pushToast } from '../../shell/components';
import { GOV_OWNER, invalidateMetadata, objectPath, qk } from './api';
import {
  CONTACT_FIELDS,
  CONTACT_LABEL,
  type ContactField,
  type ContactsRow,
  type Effective,
  type Items,
  type Writer,
} from './types';
import { contactPatch, draftFromContacts, isHttpUrl, isInherited } from './model';

export function ContactsTab({ fqn }: { fqn: string }) {
  const qc = useQueryClient();
  const own = useQuery({
    queryKey: qk.contacts(fqn),
    queryFn: () => api.get<ContactsRow>(objectPath(fqn, 'contacts')),
    retry: false,
  });
  const eff = useQuery({
    queryKey: qk.effective(fqn),
    queryFn: () => api.get<Effective>(objectPath(fqn, 'effective')),
    retry: false,
  });
  const ownerInference = useFeatureInstalled('gov_owner_inference');
  const writers = useQuery({
    queryKey: qk.writers(fqn),
    queryFn: () => api.get<Items<Writer>>(`${GOV_OWNER}/writers`, { fqn }),
    enabled: ownerInference,
    retry: false,
  });

  const [draft, setDraft] = useState(() => draftFromContacts(undefined));
  useEffect(() => {
    if (own.data) setDraft(draftFromContacts(own.data));
  }, [own.data]);

  const patch = contactPatch(own.data, draft);
  const dirty = Object.keys(patch).length > 0;

  const save = useMutation({
    mutationFn: (body: Partial<Record<ContactField, string | null>>) =>
      api.put<ContactsRow>(objectPath(fqn, 'contacts'), body),
    onSuccess: () => {
      invalidateMetadata(qc);
      pushToast('Contacts saved', 'success');
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  if (own.isLoading || eff.isLoading) return <Spinner label="Loading contacts" />;
  if (own.error) return <div className="gm-error">{errorMessage(own.error)}</div>;

  const topWriters = (writers.data?.items ?? []).slice(0, 3);

  return (
    <div data-testid="gm-contacts">
      <table className="gm-table">
        <thead>
          <tr>
            <th>Field</th>
            <th>Effective</th>
            <th>Override</th>
            <th aria-label="Actions" />
          </tr>
        </thead>
        <tbody>
          {CONTACT_FIELDS.map((f) => {
            const e = eff.data?.contacts[f];
            const inh = isInherited(fqn, e?.inherited_from);
            const stored = own.data?.[f];
            return (
              <tr key={f} data-testid={`gm-contact-${f}`}>
                <td>{CONTACT_LABEL[f]}</td>
                <td>
                  {e ? (
                    <>
                      {f === 'support_channel' && isHttpUrl(e.value) ? (
                        <a className="gm-link" href={e.value.trim()} target="_blank" rel="noopener noreferrer">
                          {e.value}
                        </a>
                      ) : (
                        <span>{e.value}</span>
                      )}
                      {inh ? (
                        <span className="gm-badge" data-testid={`gm-inherited-${f}`}>
                          inherited from {e.inherited_from}
                        </span>
                      ) : (
                        <span className="gm-badge gm-badge-own">set here</span>
                      )}
                    </>
                  ) : (
                    <span className="gm-muted">unset</span>
                  )}
                </td>
                <td>
                  <input
                    className="gm-input"
                    aria-label={CONTACT_LABEL[f]}
                    value={draft[f]}
                    placeholder={inh && e ? `inherits ${e.value}` : ''}
                    onChange={(ev) => setDraft((d) => ({ ...d, [f]: ev.target.value }))}
                  />
                </td>
                <td>
                  {stored ? (
                    <button type="button" className="sk-btn" onClick={() => setDraft((d) => ({ ...d, [f]: '' }))}>
                      Clear
                    </button>
                  ) : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {topWriters.length > 0 && (
        <div className="gm-hint" data-testid="gm-writers">
          Top writers (90 days): {topWriters.map((w) => `${w.user_name} (${w.writes})`).join(', ')}
        </div>
      )}
      <div className="gm-actions">
        <button
          type="button"
          className="sk-btn sk-btn-primary"
          disabled={!dirty || save.isPending}
          onClick={() => save.mutate(patch)}
        >
          Save contacts
        </button>
        <span className="gm-muted">Only changed fields are sent. Clearing a field removes this object's own value.</span>
      </div>
    </div>
  );
}
