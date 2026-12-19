import { useState } from 'react';
import { EmptyState, PageHeader, Spinner, errorMessage } from '../../shell/components';
import { useFeatures } from '../../shell/api';
import { Dropzone } from './Dropzone';
import { PlanView } from './PlanView';
import { PushPanel } from './PushPanel';
import { useUploadPlan } from './model';

export default function ImportPage() {
  const features = useFeatures();
  const upload = useUploadPlan();
  const [planId, setPlanId] = useState<string | null>(null);

  if (features.isLoading) return <Spinner label="Checking features" />;
  const installed = !!features.data?.some((f) => f.id === 'bundle_import' && f.status === 'ok');
  if (!installed) {
    return (
      <EmptyState
        title="Bundle import is not available"
        description="The bundle_import API feature is not installed or failed to load on this server."
      />
    );
  }

  return (
    <div className="bi-page">
      <PageHeader
        title="Import promotion bundle"
        subtitle="Verify a .skbundle, review the plan, supply secrets, apply selected items, then optionally push to another environment."
        actions={
          planId ? (
            <button
              type="button"
              className="sk-btn"
              onClick={() => {
                setPlanId(null);
                upload.reset();
              }}
            >
              New import
            </button>
          ) : undefined
        }
      />

      {!planId && (
        <section className="bi-card" aria-label="Upload bundle">
          <Dropzone
            disabled={upload.isPending}
            onFile={(file) =>
              upload.mutate(file, {
                onSuccess: (plan) => setPlanId(plan.id),
              })
            }
          />
          {upload.isPending && <Spinner label="Verifying and planning" />}
          {upload.isError && (
            <p className="bi-error" role="alert">
              {errorMessage(upload.error)}
            </p>
          )}
        </section>
      )}

      {planId && <PlanView planId={planId} />}

      <PushPanel />
    </div>
  );
}
