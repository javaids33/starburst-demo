import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { listTemplates, type Template } from './api';
import { isNotInstalled } from '../../shell/api';
import { EmptyState, ErrorState, PageHeader, Spinner } from '../../shell/components/basic';
import { Modal } from '../../shell/components/overlays';
import { TemplateForm, useDebounced } from './TemplateForm';
import './templates.css';

/** Mounted at workflows/templates. Gallery of job templates; "Use template" opens the generated form. */
export default function TemplatesPage() {
  const [q, setQ] = useState('');
  const debouncedQ = useDebounced(q.trim(), 250);
  const [active, setActive] = useState<Template | null>(null);

  const list = useQuery({
    queryKey: ['workflow_templates', 'list', debouncedQ],
    queryFn: () => listTemplates(debouncedQ || undefined),
    retry: false,
  });

  if (list.error && isNotInstalled(list.error)) {
    return (
      <EmptyState
        title="Workflow templates are not installed"
        description="Enable the workflow_templates feature on the control plane to use the gallery."
      />
    );
  }

  const items = list.data?.items ?? [];

  return (
    <div className="wt-page">
      <PageHeader
        title="Workflow templates"
        subtitle="Create a job from a reviewed template: fill in the parameters, check the generated SQL, then create."
        actions={
          <input
            className="sk-input wt-search"
            aria-label="Search templates"
            placeholder="Search templates"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        }
      />

      {list.isLoading && <Spinner label="Loading templates" />}
      {list.error && !isNotInstalled(list.error) && <ErrorState error={list.error} onRetry={() => list.refetch()} />}
      {list.data && items.length === 0 && (
        <EmptyState title="No templates match" description="Try a different search." />
      )}

      <div className="wt-grid">
        {items.map((t) => (
          <article className="wt-card" key={t.id} aria-label={t.name}>
            <header className="wt-card-head">
              <h3>{t.name}</h3>
              <span className="sk-mono wt-id">{t.id}</span>
            </header>
            <p className="wt-card-desc">{t.description ?? 'No description.'}</p>
            <div className="wt-card-meta sk-muted">
              {t.parameters.length} parameter{t.parameters.length === 1 ? '' : 's'} · {t.statements.length} statement
              {t.statements.length === 1 ? '' : 's'} · v{t.version}
            </div>
            <div className="wt-card-foot">
              <button type="button" className="sk-btn sk-btn-primary" aria-label={`Use ${t.name}`} onClick={() => setActive(t)}>
                Use template
              </button>
            </div>
          </article>
        ))}
      </div>

      <Modal open={!!active} onClose={() => setActive(null)} title={active?.name} width={720}>
        {active && <TemplateForm key={active.id} template={active} onClose={() => setActive(null)} />}
      </Modal>
    </div>
  );
}
