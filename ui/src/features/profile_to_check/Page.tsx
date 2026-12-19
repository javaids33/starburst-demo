import { useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { useFeatureInstalled } from '../../shell/api';
import { ErrorState, Modal, Spinner, describeCron, errorMessage, pushToast } from '../../shell/components';
import {
  buildAssertion,
  createCheck,
  hourOf,
  presetCron,
  useChannels,
  usePreview,
  type AssertionType,
  type CreateResult,
  type Preset,
} from './api';

const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const BACK = '/insights/users/mine';

export default function Page() {
  const [params] = useSearchParams();
  const fingerprint = params.get('fingerprint') ?? '';
  const navigate = useNavigate();
  const preview = usePreview(fingerprint);
  const notifyInstalled = useFeatureInstalled('notify');
  const schedulesInstalled = useFeatureInstalled('schedules');
  const channels = useChannels(notifyInstalled);

  const [preset, setPreset] = useState<Preset>('daily');
  const [dow, setDow] = useState(1);
  const [type, setType] = useState<AssertionType>('non_empty');
  const [min, setMin] = useState('');
  const [max, setMax] = useState('');
  const [channel, setChannel] = useState('');
  const [done, setDone] = useState<CreateResult | null>(null);

  const close = () => navigate(BACK);
  const hour = hourOf(preview.data?.suggested_cron);
  const cron = presetCron(preset, hour, dow);
  const built = buildAssertion(type, min, max);

  const create = useMutation({
    mutationFn: () =>
      createCheck({
        fingerprint,
        cron,
        assertion: built.assertion!,
        ...(channel ? { notify_channel_id: Number(channel) } : {}),
      }),
    onSuccess: (r) => {
      setDone(r);
      pushToast(`Check ${r.check_id} scheduled`, 'success');
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  let body;
  if (!fingerprint) {
    body = <ErrorState error={new Error('Open this page from My queries (missing fingerprint).')} />;
  } else if (preview.isLoading) {
    body = <Spinner label="Loading query" />;
  } else if (preview.error) {
    body = <ErrorState error={preview.error} onRetry={() => preview.refetch()} />;
  } else if (done) {
    body = (
      <div>
        <p>
          Scheduled <strong>{done.name}</strong> on <span className="sk-mono">{done.fqn}</span>, {describeCron(done.cron)}.
        </p>
        {done.warnings.map((w) => (
          <p key={w} className="sk-muted">{w}</p>
        ))}
        {schedulesInstalled && <Link to="/workflows/schedules">View schedules</Link>}
      </div>
    );
  } else {
    const p = preview.data!;
    body = (
      <div className="sk-cron">
        <div className="sk-muted">Owner {p.owner} · target <span className="sk-mono">{p.fqn}</span></div>
        <pre className="sk-sqlblock">{p.sample_sql}</pre>

        <fieldset>
          <legend>When</legend>
          <div className="sk-row">
            {(['hourly', 'daily', 'weekly'] as const).map((k) => (
              <button key={k} type="button" className="sk-btn" aria-pressed={preset === k} onClick={() => setPreset(k)}>
                {k === 'hourly' ? 'Hourly' : k === 'daily' ? `Daily at ${String(hour).padStart(2, '0')}:00` : 'Weekly'}
              </button>
            ))}
            {preset === 'weekly' && (
              <select className="sk-input" aria-label="Day of week" value={dow} onChange={(e) => setDow(Number(e.target.value))}>
                {DAYS.map((d, i) => (
                  <option key={d} value={i}>{d}</option>
                ))}
              </select>
            )}
          </div>
          <div className="sk-muted">{describeCron(cron)} <span className="sk-mono">({cron})</span></div>
        </fieldset>

        <fieldset>
          <legend>Pass when</legend>
          <select className="sk-input" aria-label="Assertion" value={type} onChange={(e) => setType(e.target.value as AssertionType)}>
            <option value="non_empty">Result is not empty</option>
            <option value="row_count_between">Row count is between</option>
            <option value="scalar_threshold">First value is at least / at most</option>
          </select>
          {type !== 'non_empty' && (
            <div className="sk-row">
              <input className="sk-input" aria-label="Min" placeholder="min" inputMode="decimal" value={min} onChange={(e) => setMin(e.target.value)} />
              <input className="sk-input" aria-label="Max" placeholder="max" inputMode="decimal" value={max} onChange={(e) => setMax(e.target.value)} />
            </div>
          )}
          {built.error && <div className="sk-muted">{built.error}</div>}
        </fieldset>

        {notifyInstalled && (
          <fieldset>
            <legend>Notify</legend>
            <select className="sk-input" aria-label="Channel" value={channel} onChange={(e) => setChannel(e.target.value)}>
              <option value="">No channel</option>
              {(channels.data ?? []).map((c) => (
                <option key={c.id} value={c.id}>{c.name}</option>
              ))}
            </select>
          </fieldset>
        )}
      </div>
    );
  }

  const footer = done ? (
    <button type="button" className="sk-btn sk-btn-primary" onClick={close}>Done</button>
  ) : (
    <>
      <button type="button" className="sk-btn sk-btn-ghost" onClick={close}>Cancel</button>
      <button
        type="button"
        className="sk-btn sk-btn-primary"
        disabled={!preview.data || !!built.error || create.isPending}
        onClick={() => create.mutate()}
      >
        {create.isPending ? 'Scheduling…' : 'Create check'}
      </button>
    </>
  );

  return (
    <Modal open onClose={close} title="Schedule check from query" footer={footer} width={620}>
      {body}
    </Modal>
  );
}
