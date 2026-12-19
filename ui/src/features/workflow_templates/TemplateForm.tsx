import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { instantiateTemplate, previewTemplate, type Template } from './api';
import { errorMessage } from '../../shell/components/basic';
import { pushToast } from '../../shell/components/Toast';
import {
  identifierError,
  initialValues,
  inputType,
  missingRequired,
  toParams,
  validJobName,
  type FormValues,
} from './form';

export function useDebounced<T>(value: T, ms: number): T {
  const [out, setOut] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setOut(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return out;
}

/** Generated form for one template: typed inputs, live SQL preview and job creation. */
export function TemplateForm({ template, onClose }: { template: Template; onClose: () => void }) {
  const navigate = useNavigate();
  const [values, setValues] = useState<FormValues>(() => initialValues(template.parameters));
  const [jobName, setJobName] = useState('');
  const [team, setTeam] = useState('');

  const params = useMemo(() => toParams(template.parameters, values), [template.parameters, values]);
  const key = JSON.stringify(params);
  const debouncedKey = useDebounced(key, 300);

  const missing = missingRequired(template.parameters, values);
  const badIdents = template.parameters
    .map((p) => ({ name: p.name, msg: identifierError(p.type, values[p.name] ?? '') }))
    .filter((x) => x.msg);
  const ready = missing.length === 0 && badIdents.length === 0;

  const preview = useQuery({
    queryKey: ['workflow_templates', 'preview', template.id, debouncedKey],
    queryFn: () => previewTemplate(template.id, JSON.parse(debouncedKey) as Record<string, string | number>),
    enabled: ready && debouncedKey === key,
    retry: false,
  });

  const create = useMutation({
    mutationFn: () =>
      instantiateTemplate(template.id, { name: jobName.trim(), team: team.trim() || null, params }),
    onSuccess: (out) => {
      pushToast(`Created job ${out.name}`, 'success');
      onClose();
      navigate(`/workflows/jobs/${out.id}`);
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const canCreate = ready && validJobName(jobName) && !!preview.data && !create.isPending;

  return (
    <form
      className="wt-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (canCreate) create.mutate();
      }}
    >
      {template.description && <p className="wt-desc">{template.description}</p>}

      <div className="wt-fields">
        <label className="wt-field">
          <span>
            Job name <em>*</em>
          </span>
          <input
            className="sk-input"
            aria-label="Job name"
            value={jobName}
            placeholder="orders_maintenance"
            onChange={(e) => setJobName(e.target.value)}
          />
          {jobName && !validJobName(jobName) && (
            <small className="wt-err">letters, digits, _ - . (max 128)</small>
          )}
        </label>
        <label className="wt-field">
          <span>Team</span>
          <input className="sk-input" aria-label="Team" value={team} onChange={(e) => setTeam(e.target.value)} />
        </label>

        {template.parameters.map((p) => {
          const err = badIdents.find((b) => b.name === p.name)?.msg;
          return (
            <label className="wt-field" key={p.name}>
              <span>
                {p.name}
                {p.required && <em> *</em>} <small className="wt-type">{p.type}</small>
              </span>
              <input
                className="sk-input"
                aria-label={p.name}
                type={inputType(p.type)}
                value={values[p.name] ?? ''}
                placeholder={p.default !== undefined ? String(p.default) : undefined}
                onChange={(e) => setValues((v) => ({ ...v, [p.name]: e.target.value }))}
              />
              {err && <small className="wt-err">{err}</small>}
            </label>
          );
        })}
      </div>

      <div className="wt-preview-head">SQL preview</div>
      {!ready ? (
        <pre className="sk-sqlblock wt-preview wt-muted" aria-label="SQL preview">
          {missing.length ? `Fill in: ${missing.join(', ')}` : 'Fix the highlighted parameters to see the SQL.'}
        </pre>
      ) : preview.error ? (
        <div className="sk-error" role="alert">
          {errorMessage(preview.error)}
        </div>
      ) : (
        <pre className="sk-sqlblock wt-preview" aria-label="SQL preview">
          {preview.data?.sql ?? (preview.isFetching ? 'Rendering...' : '')}
        </pre>
      )}

      <div className="wt-actions">
        <button type="button" className="sk-btn" onClick={onClose}>
          Cancel
        </button>
        <button type="submit" className="sk-btn sk-btn-primary" disabled={!canCreate}>
          {create.isPending ? 'Creating...' : 'Create job'}
        </button>
      </div>
    </form>
  );
}
