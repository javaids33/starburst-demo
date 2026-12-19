import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { ErrorState, JsonViewer, errorMessage } from '../../shell/components';
import { SEVERITIES, traceLines, type SimulateInput, type SimulateResult } from './model';

const EMPTY: SimulateInput = { fqn: '', kind: '', severity: 'warning' };

/** Dry run: which route and channel an alert would reach, as an ordered trace. */
export default function SimulateTab() {
  const [input, setInput] = useState<SimulateInput>(EMPTY);
  const [result, setResult] = useState<SimulateResult | null>(null);
  const run = useMutation({
    mutationFn: (body: SimulateInput) => api.post<SimulateResult>('/notify/simulate', body),
    onSuccess: setResult,
  });
  const lines = traceLines(result?.trace);

  return (
    <div className="sk-stack">
      <form
        className="sk-filterbar"
        onSubmit={(e) => {
          e.preventDefault();
          if (input.fqn.trim() && input.kind.trim()) run.mutate({ ...input, fqn: input.fqn.trim(), kind: input.kind.trim() });
        }}
      >
        <label>
          FQN
          <input className="sk-input" aria-label="FQN" placeholder="catalog.schema.table" value={input.fqn} onChange={(e) => setInput({ ...input, fqn: e.target.value })} />
        </label>
        <label>
          Kind
          <input className="sk-input" aria-label="Kind" placeholder="freshness.breach" value={input.kind} onChange={(e) => setInput({ ...input, kind: e.target.value })} />
        </label>
        <label>
          Severity
          <select className="sk-input" aria-label="Severity" value={input.severity} onChange={(e) => setInput({ ...input, severity: e.target.value })}>
            {SEVERITIES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" className="sk-btn sk-btn-primary" disabled={run.isPending || !input.fqn.trim() || !input.kind.trim()}>
          Simulate
        </button>
      </form>
      {run.error && <ErrorState error={run.error} />}
      {result && (
        <div>
          <h3>Trace</h3>
          {lines.length > 0 ? (
            <ol aria-label="Simulation trace">
              {lines.map((l, i) => (
                <li key={i}>{l}</li>
              ))}
            </ol>
          ) : (
            <p className="sk-muted">No trace steps returned.</p>
          )}
          <JsonViewer value={result.trace ?? null} />
        </div>
      )}
      {run.isError && <p className="sk-muted">{errorMessage(run.error)}</p>}
    </div>
  );
}
