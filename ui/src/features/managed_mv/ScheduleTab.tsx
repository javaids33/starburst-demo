import { useState } from 'react';
import { CronInput, EmptyState, ErrorState, RelativeTime, Spinner, StatusBadge, describeCron, errorMessage, useToast } from '../../shell/components';
import { useMvSchedules, useScheduleMutations, type Schedule } from './api';
import { validateCron } from './lib';

/** Schedules for one MV (target_type 'mv', target_id = MV id). Only mounted when the schedules feature is installed. */
export function ScheduleTab({ mvId, fqn }: { mvId: number; fqn: string }) {
  const list = useMvSchedules(mvId, true);
  const mutations = useScheduleMutations(mvId);
  const toast = useToast();
  if (list.isLoading) return <Spinner label="Loading schedules" />;
  if (list.error) return <ErrorState error={list.error} onRetry={() => void list.refetch()} />;
  const items = list.data?.items ?? [];

  if (items.length === 0) {
    return (
      <ScheduleEditor
        key="new"
        busy={mutations.create.isPending}
        serverError={mutations.create.error ? errorMessage(mutations.create.error) : null}
        submitLabel="Create schedule"
        onSubmit={(f) =>
          mutations.create.mutate(
            { name: `mv:${fqn}`, target_type: 'mv', target_id: String(mvId), target_name: fqn, ...f, max_concurrent: 1, failure_limit: 5, params: {} },
            { onSuccess: () => toast.success('Schedule created') },
          )
        }
      />
    );
  }

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      {items.map((s) => (
        <ScheduleCard
          key={s.id}
          s={s}
          busy={mutations.toggle.isPending || mutations.update.isPending}
          onToggle={() => mutations.toggle.mutate(s, { onSuccess: () => toast.success(s.enabled ? 'Schedule paused' : 'Schedule resumed') })}
          onSave={(f) => mutations.update.mutate({ sid: s.id, body: f }, { onSuccess: () => toast.success('Schedule saved') })}
          serverError={mutations.update.error ? errorMessage(mutations.update.error) : null}
        />
      ))}
    </div>
  );
}

function ScheduleCard({
  s,
  busy,
  onToggle,
  onSave,
  serverError,
}: {
  s: Schedule;
  busy: boolean;
  onToggle: () => void;
  onSave: (f: ScheduleFields) => void;
  serverError: string | null;
}) {
  const [editing, setEditing] = useState(false);
  return (
    <section>
      <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
        <strong>{s.name}</strong>
        <StatusBadge state={s.enabled ? 'ENABLED' : 'PAUSED'} />
        {s.last_state && <StatusBadge state={s.last_state} />}
        <span className="sk-muted">{describeCron(s.cron, s.timezone)}</span>
        <span className="sk-muted">
          next {s.next_run_at ? <RelativeTime value={s.next_run_at} /> : 'not scheduled'}
        </span>
        <button type="button" className="sk-btn" onClick={onToggle} disabled={busy}>
          {s.enabled ? 'Pause' : 'Resume'}
        </button>
        <button type="button" className="sk-btn" onClick={() => setEditing((v) => !v)}>
          {editing ? 'Close editor' : 'Edit'}
        </button>
      </div>
      {editing && (
        <div style={{ marginTop: 12 }}>
          <ScheduleEditor
            key={`${s.id}:${s.cron}:${s.timezone}:${s.misfire_policy}`}
            initial={{ cron: s.cron, timezone: s.timezone, misfire_policy: s.misfire_policy }}
            busy={busy}
            serverError={serverError}
            submitLabel="Save schedule"
            onSubmit={(f) => {
              onSave(f);
              setEditing(false);
            }}
          />
        </div>
      )}
    </section>
  );
}

export type ScheduleFields = {
  cron: string;
  timezone: string;
  misfire_policy: 'skip' | 'run_once';
};

function ScheduleEditor({
  initial,
  busy,
  serverError,
  submitLabel,
  onSubmit,
}: {
  initial?: Partial<ScheduleFields>;
  busy: boolean;
  serverError: string | null;
  submitLabel: string;
  onSubmit: (f: ScheduleFields) => void;
}) {
  const [cron, setCron] = useState(initial?.cron ?? '0 * * * *');
  const [timezone, setTimezone] = useState(initial?.timezone ?? 'UTC');
  const [misfire, setMisfire] = useState<ScheduleFields['misfire_policy']>(initial?.misfire_policy ?? 'skip');
  const err = validateCron(cron);
  return (
    <form
      aria-label="Schedule form"
      style={{ display: 'grid', gap: 10, maxWidth: 560 }}
      onSubmit={(e) => {
        e.preventDefault();
        if (!err) onSubmit({ cron: cron.trim(), timezone: timezone.trim() || 'UTC', misfire_policy: misfire });
      }}
    >
      {initial == null && <EmptyState title="No schedule yet" description="This MV runs only when refreshed by hand. Add a cron to refresh it on a timer." />}
      <div>
        Cron
        <CronInput value={cron} onChange={setCron} timezone={timezone} />
      </div>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        <label>
          Timezone
          <input className="sk-input" style={{ display: 'block' }} aria-label="Timezone" value={timezone} onChange={(e) => setTimezone(e.target.value)} />
        </label>
        <label>
          Misfire policy
          <select
            className="sk-input"
            style={{ display: 'block' }}
            aria-label="Misfire policy"
            value={misfire}
            onChange={(e) => setMisfire(e.target.value as ScheduleFields['misfire_policy'])}
          >
            <option value="skip">Skip missed runs</option>
            <option value="run_once">Run once to catch up</option>
          </select>
        </label>
      </div>
      {err && <span className="sk-muted">{err}</span>}
      {serverError && (
        <div className="sk-error" role="alert">
          <pre>{serverError}</pre>
        </div>
      )}
      <div>
        <button type="submit" className="sk-btn" disabled={!!err || busy}>
          {submitLabel}
        </button>
      </div>
    </form>
  );
}
