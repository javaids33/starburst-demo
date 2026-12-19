import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api, useFeatureInstalled } from '../../shell/api';
import { EmptyState, ErrorState, PageHeader, Spinner, errorMessage, pushToast } from '../../shell/components';
import {
  COLLAPSE_PER_HOUR, COMMON_TIMEZONES, bucket, rollingWeek, totalRuns, browserTimezone, daysOf, describeInterval, fmtTime, partsIn, rangeFor, shift,
  stateCounts, type CalState, type Cell, type Conflict, type Detected, type ListOf, type Occurrence, type View,
} from './lib';
import './calendar.css';

const STATES: CalState[] = ['planned', 'fired', 'succeeded', 'failed', 'skipped'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const DOWS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

export function Chips({ cell, tz }: { cell: Cell | undefined; tz: string }) {
  if (!cell || cell.items.length === 0) return null;
  if (totalRuns(cell.items) > COLLAPSE_PER_HOUR) {
    const counts = stateCounts(cell.items);
    return (
      <>
        {STATES.filter((s) => counts[s]).map((s) => (
          <span key={s} className="cal-chip" data-state={s} title={`${counts[s]} ${s}`}>
            {counts[s]} {s}
          </span>
        ))}
      </>
    );
  }
  return (
    <>
      {cell.items.map((o) => (
        <span key={`${o.schedule_id}-${o.start}`} className="cal-chip" data-state={o.state} data-type={o.target_type}
          title={`${o.name} (${o.target_type}) ${fmtTime(Date.parse(o.start), tz)} - ${fmtTime(Date.parse(o.end), tz)} ${o.state}`}>
          {o.count && o.count > 1 ? `${o.count}x ` : `${fmtTime(Date.parse(o.start), tz).slice(3)} `}{o.target_type === 'mv' ? `MV ${o.name.replace(/^mv:/, '')}` : o.target_type === 'release' ? `Release ${o.name.replace(/^release:(\d+):?/, '#$1 ')}` : o.name}
        </span>
      ))}
    </>
  );
}

function title(view: View, from: number, to: number, tz: string): string {
  const a = partsIn(from, tz);
  if (view === 'day') return `${DOWS[a.dow]} ${MONTHS[a.m]} ${a.d}, ${a.y}`;
  if (view === 'week') {
    const b = partsIn(to - 1, tz);
    return `${MONTHS[a.m]} ${a.d} - ${MONTHS[b.m]} ${b.d}, ${b.y}`;
  }
  const mid = partsIn((from + to) / 2, tz);
  return `${MONTHS[mid.m]} ${mid.y}`;
}

function Grid({ view, from, to, tz, cells }: { view: View; from: number; to: number; tz: string; cells: Map<string, Cell> }) {
  const days = daysOf({ from, to }, tz);
  if (view === 'month') {
    return (
      <div className="cal-grid" style={{ gridTemplateColumns: 'repeat(7, minmax(90px, 1fr))' }} role="grid" aria-label="month">
        {DOWS.map((d) => <div key={d} className="cal-head">{d}</div>)}
        {days.map((d) => {
          const cell = cells.get(d.key);
          const p = partsIn(d.from + 2 * 3600_000, tz);
          return (
            <div key={d.key} className="cal-cell cal-month-cell" data-conflict={!!cell?.conflict} data-testid={`day-${d.key}`}>
              <span className="cal-daynum">{p.d}</span>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 2 }}>
                {cell && <Chips cell={cell} tz={tz} />}
              </div>
            </div>
          );
        })}
      </div>
    );
  }
  const hours = Array.from({ length: 24 }, (_, h) => h);
  return (
    <div className="cal-grid" style={{ gridTemplateColumns: `52px repeat(${days.length}, minmax(${view === 'week' ? 110 : 300}px, 1fr))` }}
      role="grid" aria-label={view}>
      <div className="cal-head" />
      {days.map((d) => {
        const p = partsIn(d.from + 2 * 3600_000, tz);
        return <div key={d.key} className="cal-head">{DOWS[p.dow]} {p.d}</div>;
      })}
      {hours.map((h) => (
        <HourRow key={h} h={h} days={days} cells={cells} tz={tz} />
      ))}
    </div>
  );
}

function HourRow({ h, days, cells, tz }: { h: number; days: { key: string }[]; cells: Map<string, Cell>; tz: string }) {
  return (
    <>
      <div className="cal-hour">{String(h).padStart(2, '0')}:00</div>
      {days.map((d) => {
        const cell = cells.get(`${d.key}T${h}`);
        return (
          <div key={d.key} className="cal-cell" data-conflict={!!cell?.conflict} data-testid={`cell-${d.key}T${h}`}
            title={cell?.conflict ? `${cell.conflict} overlapping runs` : undefined}>
            <Chips cell={cell} tz={tz} />
          </div>
        );
      })}
    </>
  );
}

export default function CalendarPage() {
  const qc = useQueryClient();
  const hasJobs = useFeatureInstalled('jobs');
  const hasChecks = useFeatureInstalled('quality_checks');
  const [view, setView] = useState<View>('week');
  const [tz, setTz] = useState(browserTimezone());
  const [anchor, setAnchor] = useState(() => Date.now());
  const [rolling, setRolling] = useState(true); // default week = today + next 6 days so upcoming runs are visible
  const [owner, setOwner] = useState('');
  const [targetType, setTargetType] = useState('');

  const { from, to } = useMemo(
    () => (rolling && view === 'week' ? rollingWeek(anchor, tz) : rangeFor(view, anchor, tz)),
    [view, anchor, tz, rolling],
  );
  const qs = new URLSearchParams({ from: new Date(from).toISOString(), to: new Date(to).toISOString() });
  if (owner.trim()) qs.set('owner', owner.trim());
  if (targetType) qs.set('target_type', targetType);
  const qstr = qs.toString();

  const occ = useQuery({ queryKey: ['calendar', 'occ', qstr], queryFn: () => api.get<ListOf<Occurrence>>(`/calendar/occurrences?${qstr}`), retry: false });
  const conf = useQuery({ queryKey: ['calendar', 'conf', qstr], queryFn: () => api.get<ListOf<Conflict>>(`/calendar/conflicts?${qstr}`), retry: false });
  const next = useQuery({ queryKey: ['calendar', 'next'], queryFn: () => api.get<ListOf<Occurrence>>('/calendar/next?limit=10'), refetchInterval: 30_000 });
  const detected = useQuery({ queryKey: ['calendar', 'detected'], queryFn: () => api.get<ListOf<Detected>>('/calendar/detected'), staleTime: 60_000 });
  const adopt = useMutation({
    mutationFn: (fp: string) => api.post(`/calendar/detected/${encodeURIComponent(fp)}/adopt`, {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['calendar', 'detected'] }),
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const cells = useMemo(
    () => bucket(occ.data?.items ?? [], conf.data?.items ?? [], tz, view === 'month' ? 'day' : 'hour'),
    [occ.data, conf.data, tz, view],
  );
  const tzOptions = COMMON_TIMEZONES.includes(tz) ? COMMON_TIMEZONES : [tz, ...COMMON_TIMEZONES];
  const nConf = conf.data?.total ?? 0;

  return (
    <div>
      <PageHeader title="Calendar" subtitle="Planned and past schedule runs, overlaps, and recurring queries worth scheduling" />
      <div className="cal-toolbar">
        <button className="sk-btn" onClick={() => { setRolling(false); setAnchor(shift(view, anchor, -1, tz)); }} aria-label="Previous">&lsaquo;</button>
        <button className="sk-btn" onClick={() => { setRolling(true); setAnchor(Date.now()); }}>Today</button>
        <button className="sk-btn" onClick={() => { setRolling(false); setAnchor(shift(view, anchor, 1, tz)); }} aria-label="Next">&rsaquo;</button>
        <span className="cal-title">{title(view, from, to, tz)} <span className="cal-muted">{tz}</span></span>
        {(['day', 'week', 'month'] as View[]).map((v) => (
          <button key={v} className={`sk-btn${v === view ? ' sk-btn-primary' : ''}`} onClick={() => setView(v)} aria-pressed={v === view}>{v}</button>
        ))}
        <select className="sk-input" value={tz} onChange={(e) => setTz(e.target.value)} aria-label="Timezone">
          {tzOptions.map((z) => <option key={z} value={z}>{z}</option>)}
        </select>
        <input className="sk-input" placeholder="owner" value={owner} onChange={(e) => setOwner(e.target.value)} aria-label="Owner" style={{ width: 110 }} />
        <select className="sk-input" value={targetType} onChange={(e) => setTargetType(e.target.value)} aria-label="Target type">
          <option value="">all types</option>
          {['job', 'dag', 'mv', 'check', 'repl', 'release'].map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
        {nConf > 0 && <span className="sk-badge" data-tone="danger">{nConf} overlap{nConf === 1 ? '' : 's'}</span>}
      </div>
      <div className="cal-layout">
        <div>
          {occ.isLoading && <Spinner label="Loading calendar" />}
          {occ.error && <ErrorState error={occ.error} onRetry={() => occ.refetch()} />}
          {occ.data && <Grid view={view} from={from} to={to} tz={tz} cells={cells} />}
          {occ.data && occ.data.total === 0 && <EmptyState title="No scheduled runs in this range" description="Create schedules under Workflows / Schedules." />}
          <div className="cal-legend">
            {STATES.map((s) => <span key={s} className="cal-chip" data-state={s}>{s}</span>)}
            <span className="cal-chip" style={{ borderColor: 'var(--danger)' }}>red band = {'>'}= 3 overlapping runs</span>
            <span className="cal-muted">More than {COLLAPSE_PER_HOUR} runs in an hour are collapsed to counts.</span>
          </div>
        </div>
        <div className="cal-side">
          <section className="cal-panel" aria-label="Up next">
            <h3>Up next <span className="cal-muted">({tz})</span></h3>
            {next.data?.items.length ? (
              <ul className="cal-list">
                {next.data.items.map((o) => (
                  <li key={`${o.schedule_id}-${o.start}`}>
                    {o.target_type === 'release' ? (
                      <Link to={`/workflows/releases?id=${/^release:(\d+)/.exec(o.name)?.[1] ?? ''}`}><strong>{o.name}</strong></Link>
                    ) : <strong>{o.name}</strong>}{' '}<span className="cal-muted">({o.target_type})</span>
                    <div className="cal-muted">{fmtTime(Date.parse(o.start), tz, true)}</div>
                  </li>
                ))}
              </ul>
            ) : <span className="cal-muted">Nothing scheduled.</span>}
          </section>
          <section className="cal-panel" aria-label="Detected schedules">
            <h3>Detected schedules</h3>
            {detected.error && <span className="cal-muted">Unavailable: {errorMessage(detected.error)}</span>}
            {detected.data && detected.data.items.length === 0 && <span className="cal-muted">No recurring queries found.</span>}
            <ul className="cal-list">
              {detected.data?.items.map((d) => (
                <li key={d.fingerprint}>
                  <div><strong>{describeInterval(d.interval_s)}</strong> <span className="cal-muted">by {d.user ?? 'unknown'}</span></div>
                  {d.suggested_cron && <code>{d.suggested_cron}</code>}
                  <div className="cal-sql" title={d.sample_sql ?? ''}>{d.sample_sql}</div>
                  <div className="cal-actions">
                    {hasJobs && <Link to={`/workflows/jobs/new?sql=${encodeURIComponent(d.sample_sql ?? '')}&cron=${encodeURIComponent(d.suggested_cron ?? '')}`}>Make a job</Link>}
                    {hasChecks && <Link to={`/workflows/checks?sql=${encodeURIComponent(d.sample_sql ?? '')}`}>Make a check</Link>}
                    <button className="sk-btn" onClick={() => adopt.mutate(d.fingerprint)} disabled={adopt.isPending}>Dismiss</button>
                  </div>
                </li>
              ))}
            </ul>
          </section>
        </div>
      </div>
    </div>
  );
}
