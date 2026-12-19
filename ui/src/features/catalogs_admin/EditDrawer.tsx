import { useState } from 'react';
import { Drawer } from '../../shell/components';
import { catalogApi, useWrite } from './api';
import { ConnectorForm } from './ConnectorForm';
import {
  buildProperties,
  defaultValues,
  EDIT_WARNING,
  PLAINTEXT_WARNING,
  SECRET_REENTER_HINT,
  valuesFromProperties,
  type CatalogRow,
  type ConnectorTemplate,
} from './model';

export interface EditDrawerProps {
  open: boolean;
  onClose: () => void;
  mode: 'edit' | 'adopt';
  catalog: CatalogRow;
  templates: ConnectorTemplate[];
  /** current properties (secrets redacted by the API); edit mode only */
  current: Record<string, unknown>;
  onSaved?: () => void;
}

/** Edit (PUT, drop + create) or adopt (POST /adopt) a catalog. Mounts its form only while open. */
export function EditDrawer(props: EditDrawerProps) {
  if (!props.open) return null;
  return <EditForm {...props} />;
}

function EditForm({ onClose, mode, catalog, templates, current, onSaved }: EditDrawerProps) {
  const [connector, setConnector] = useState<string>(mode === 'edit' ? (catalog.connector ?? '') : '');
  const tpl = templates.find((t) => t.connector === connector);
  const [values, setValues] = useState<Record<string, string>>(() => {
    const t = templates.find((x) => x.connector === (mode === 'edit' ? (catalog.connector ?? '') : ''));
    return t ? valuesFromProperties(t.fields, current) : {};
  });
  const [note, setNote] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});

  const chooseConnector = (c: string) => {
    const t = templates.find((x) => x.connector === c);
    setConnector(c);
    setValues(t ? defaultValues(t.fields) : {});
    setErrors({});
  };

  const save = useWrite(
    (a: { properties: Record<string, string>; connector: string }) =>
      mode === 'edit'
        ? catalogApi.update(catalog.name, { properties: a.properties, note: note.trim() || undefined })
        : catalogApi.adopt(catalog.name, { connector: a.connector, properties: a.properties }),
    mode === 'edit' ? `Saved ${catalog.name} (new version)` : `Adopted ${catalog.name}`,
  );

  const submit = () => {
    if (!tpl) {
      setErrors({ connector: 'Pick a connector' });
      return;
    }
    // Keep existing non-template properties on edit so the drop + create does not lose them.
    const extra = mode === 'edit' ? current : {};
    const { properties, errors: fErr } = buildProperties(tpl.fields, values, extra);
    setErrors(fErr);
    if (Object.keys(fErr).length) return;
    save.mutate(
      { properties, connector: tpl.connector },
      {
        onSuccess: () => {
          onSaved?.();
          onClose();
        },
      },
    );
  };

  const title = mode === 'edit' ? `Edit ${catalog.name}` : `Adopt ${catalog.name}`;
  const body = (
    <div style={{ display: 'grid', gap: 12 }}>
      <div role="note" style={{ border: '1px solid var(--warn)', padding: 8, borderRadius: 4 }}>
        <div>{EDIT_WARNING}</div>
        <div>{PLAINTEXT_WARNING}</div>
        <div className="sk-muted">{SECRET_REENTER_HINT}</div>
      </div>
      {mode === 'adopt' && (
        <div>
          <label htmlFor="adopt-connector">Connector *</label>
          <select id="adopt-connector" value={connector} onChange={(e) => chooseConnector(e.target.value)}>
            <option value="">Select a connector</option>
            {templates.map((t) => (
              <option key={t.connector} value={t.connector}>
                {t.label}
              </option>
            ))}
          </select>
          {errors.connector && <span role="alert">{errors.connector}</span>}
        </div>
      )}
      {tpl ? (
        <ConnectorForm idPrefix="edit" fields={tpl.fields} values={values} errors={errors} onChange={(k, v) => setValues((cur) => ({ ...cur, [k]: v }))} />
      ) : (
        <p className="sk-muted">Pick a connector to show its properties.</p>
      )}
      {mode === 'edit' && (
        <div>
          <label htmlFor="edit-note">Version note (optional)</label>
          <input id="edit-note" value={note} onChange={(e) => setNote(e.target.value)} style={{ width: '100%' }} />
        </div>
      )}
    </div>
  );
  const footer = (
    <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
      <button type="button" className="sk-btn" onClick={onClose}>
        Cancel
      </button>
      <button type="button" className="sk-btn" disabled={save.isPending || !tpl} onClick={submit}>
        {mode === 'edit' ? 'Save (drop + create)' : 'Adopt catalog'}
      </button>
    </div>
  );
  return (
    <Drawer open onClose={onClose} title={title} footer={footer}>
      {body}
    </Drawer>
  );
}

