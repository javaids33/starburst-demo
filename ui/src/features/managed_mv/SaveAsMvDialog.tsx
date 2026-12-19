import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { Modal, errorMessage, useToast } from '../../shell/components';
import { buildSaveAsMvBody, emptySaveAsMvForm, mvHref, validateSaveAsMv, type Mv, type RefreshMode, type SaveAsMvForm } from './lib';
import { MVS_KEY } from './api';

export interface SaveAsMvDialogProps {
  /** Selection when one is made in the editor, otherwise the whole buffer. */
  definition: string;
  defaultCatalog?: string;
  defaultSchema?: string;
}

/** Editor action "Save as MV": creates a managed MV from the SQL in the editor. Rendered in the editor's bottom panel. */
export function SaveAsMvDialog({ definition, defaultCatalog, defaultSchema }: SaveAsMvDialogProps) {
  const [open, setOpen] = useState(true);
  const [f, setF] = useState<SaveAsMvForm>(() => emptySaveAsMvForm(defaultCatalog ?? '', defaultSchema ?? ''));
  const qc = useQueryClient();
  const toast = useToast();
  const set = <K extends keyof SaveAsMvForm>(k: K, v: SaveAsMvForm[K]) => setF((p) => ({ ...p, [k]: v }));
  const err = validateSaveAsMv(f, definition);

  const create = useMutation({
    mutationFn: (body: Record<string, unknown>) => api.post<Mv>('/managed_mv/mvs', body),
    onSuccess: (mv) => {
      void qc.invalidateQueries({ queryKey: [...MVS_KEY] });
      toast.success(`Created ${mv.name}`);
    },
  });

  if (!open) return <p className="sk-muted">Materialized view dialog closed.</p>;

  const created = create.data;
  return (
    <Modal
      open
      onClose={() => setOpen(false)}
      title="Save as materialized view"
      width={620}
      footer={
        created ? (
          <>
            <button type="button" className="sk-btn" onClick={() => setOpen(false)}>
              Close
            </button>
            <Link className="sk-btn" to={mvHref(created.id)} onClick={() => setOpen(false)}>
              Open MV
            </Link>
          </>
        ) : (
          <>
            <button type="button" className="sk-btn" onClick={() => setOpen(false)}>
              Cancel
            </button>
            <button
              type="submit"
              form="save-as-mv-form"
              className="sk-btn"
              disabled={!!err || create.isPending}
              title={err ?? undefined}
            >
              {create.isPending ? 'Creating...' : 'Create MV'}
            </button>
          </>
        )
      }
    >
      {created ? (
        <p>
          Created <strong>{created.catalog}.{created.schema_name}.{created.name}</strong>. It is built on the first refresh, which you can start
          from the MV page.
        </p>
      ) : (
        <form
          id="save-as-mv-form"
          aria-label="Save as MV form"
          style={{ display: 'grid', gap: 10 }}
          onSubmit={(e) => {
            e.preventDefault();
            if (!err) create.mutate(buildSaveAsMvBody(f, definition));
          }}
        >
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <label>
              Catalog
              <input className="sk-input" style={{ display: 'block' }} aria-label="Catalog" value={f.catalog} onChange={(e) => set('catalog', e.target.value)} />
            </label>
            <label>
              Schema
              <input className="sk-input" style={{ display: 'block' }} aria-label="Schema" value={f.schema} onChange={(e) => set('schema', e.target.value)} />
            </label>
            <label style={{ flex: 1 }}>
              Name
              <input className="sk-input" style={{ width: '100%' }} aria-label="Name" value={f.name} onChange={(e) => set('name', e.target.value)} />
            </label>
          </div>
          <label>
            Refresh mode
            <select
              className="sk-input"
              style={{ display: 'block' }}
              aria-label="Refresh mode"
              value={f.mode}
              onChange={(e) => set('mode', e.target.value as RefreshMode)}
            >
              <option value="replace">Replace (versioned CTAS + view swap)</option>
              <option value="append_incremental">Append incremental</option>
            </select>
          </label>
          {f.mode === 'append_incremental' && (
            <label>
              Incremental key
              <input
                className="sk-input"
                style={{ width: '100%' }}
                aria-label="Incremental key"
                value={f.incrementalKey}
                onChange={(e) => set('incrementalKey', e.target.value)}
              />
            </label>
          )}
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <label>
              Owner
              <input className="sk-input" style={{ display: 'block' }} aria-label="Owner" value={f.owner} onChange={(e) => set('owner', e.target.value)} />
            </label>
            <label>
              Team
              <input className="sk-input" style={{ display: 'block' }} aria-label="Team" value={f.team} onChange={(e) => set('team', e.target.value)} />
            </label>
            <label>
              Versions kept
              <input
                className="sk-input"
                style={{ display: 'block', width: 90 }}
                aria-label="Versions kept"
                type="number"
                min={1}
                value={f.keepVersions}
                onChange={(e) => set('keepVersions', e.target.value)}
              />
            </label>
          </div>
          <label>
            Description
            <input className="sk-input" style={{ width: '100%' }} aria-label="Description" value={f.description} onChange={(e) => set('description', e.target.value)} />
          </label>
          <div className="sk-muted">Definition: {definition.trim().split('\n').length} line(s) from the editor</div>
          {err && <span className="sk-muted">{err}</span>}
          {create.error && (
            <div className="sk-error" role="alert">
              <pre>{errorMessage(create.error)}</pre>
            </div>
          )}
        </form>
      )}
    </Modal>
  );
}
