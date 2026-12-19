import { useState, type KeyboardEvent, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { ApiError, api, useFeatureInstalled, useFeatures } from '../../shell/api';
import { openInEditor, runSql, type SqlResult } from '../../shell/trino';
import {
  DataTable,
  EmptyState,
  ErrorState,
  RelativeTime,
  Spinner,
  SqlBlock,
  errorMessage,
  pushToast,
  type Column,
  type Row,
} from '../../shell/components';
import { PREVIEW_ROWS, newId, previewSql, tableLabel } from './sql';
import './nl2sql.css';

export const FEATURE_ID = 'nl2sql_ui';
const ASSIST_ID = 'nl2sql_assistant';
const ASSIST = `/${ASSIST_ID}`;

/** One answer as the panel shows it (from /ask or a history row). */
export interface Answer {
  id: string;
  question: string;
  sql: string;
  explanation?: string;
  validated: boolean;
  attempts?: number;
  tables?: unknown[];
  provider?: string;
  latency_ms?: number;
  feedback?: number | null;
  created_at?: string;
}

interface AskResponse {
  id: string;
  sql: string;
  explanation?: string;
  validated: boolean;
  attempts?: number;
  tables?: unknown[];
  provider?: string;
  latency_ms?: number;
  conversation_id?: string;
}

interface HistoryItem {
  id: string;
  question: string;
  sql: string;
  validated: boolean;
  provider?: string;
  latency_ms?: number;
  feedback?: number | null;
  created_at?: string;
}

interface Turn {
  key: string;
  question: string;
  answer?: Answer;
  error?: unknown;
}

interface Preview {
  id: string;
  result?: SqlResult;
  error?: unknown;
}

const HISTORY_KEY = [FEATURE_ID, 'history'] as const;

function fromHistory(h: HistoryItem): Answer {
  return { id: h.id, question: h.question, sql: h.sql, validated: h.validated, provider: h.provider, latency_ms: h.latency_ms, feedback: h.feedback, created_at: h.created_at };
}

function previewColumns(result: SqlResult): Column[] {
  return result.columns.map((c, i) => ({ key: `c${i}`, label: c.name, type: 'text' as const }));
}

function previewRows(result: SqlResult): Row[] {
  return result.rows.map((r) => Object.fromEntries(result.columns.map((_, i) => [`c${i}`, r[i]])));
}

function ValidatedBadge({ validated }: { validated: boolean }) {
  return (
    <span className={`sk-nl-badge ${validated ? 'sk-nl-ok' : 'sk-nl-warn'}`} title={validated ? 'Trino validated this SQL' : 'Not validated by Trino'}>
      {validated ? 'Validated' : 'Not validated'}
    </span>
  );
}

function Feedback({ answer, onVote, busy }: { answer: Answer; onVote: (value: number) => void; busy: boolean }) {
  const current = answer.feedback ?? 0;
  return (
    <div className="sk-nl-feedback" role="group" aria-label="Answer feedback">
      <button
        type="button"
        className={`sk-btn${current === 1 ? ' sk-btn-primary' : ''}`}
        aria-label="Thumbs up"
        aria-pressed={current === 1}
        disabled={busy}
        onClick={() => onVote(current === 1 ? 0 : 1)}
      >
        +1
      </button>
      <button
        type="button"
        className={`sk-btn${current === -1 ? ' sk-btn-danger' : ''}`}
        aria-label="Thumbs down"
        aria-pressed={current === -1}
        disabled={busy}
        onClick={() => onVote(current === -1 ? 0 : -1)}
      >
        -1
      </button>
    </div>
  );
}

function AnswerPane({
  answer,
  preview,
  previewBusy,
  onPreview,
  onOpen,
  onVote,
  voteBusy,
}: {
  answer: Answer | null;
  preview: Preview | null;
  previewBusy: boolean;
  onPreview: (a: Answer) => void;
  onOpen: (a: Answer) => void;
  onVote: (a: Answer, value: number) => void;
  voteBusy: boolean;
}) {
  if (!answer) {
    return <EmptyState title="No SQL yet" description="Ask a question on the left. The generated SQL appears here; it is never executed unless you run the preview." />;
  }
  const showPreview = preview && preview.id === answer.id ? preview : null;
  return (
    <div className="sk-nl-answer" data-testid="nl-answer">
      <div className="sk-nl-answer-head">
        <div className="sk-nl-question">{answer.question}</div>
        <div className="sk-nl-meta">
          <ValidatedBadge validated={answer.validated} />
          {answer.attempts != null && <span className="sk-muted">attempts {answer.attempts}</span>}
          {answer.provider && <span className="sk-muted">{answer.provider}</span>}
          {answer.latency_ms != null && <span className="sk-muted">{answer.latency_ms} ms</span>}
        </div>
      </div>
      <SqlBlock sql={answer.sql} />
      <div className="sk-nl-actions">
        <button type="button" className="sk-btn" onClick={() => onOpen(answer)}>
          Open in editor
        </button>
        <button type="button" className="sk-btn sk-btn-primary" onClick={() => onPreview(answer)} disabled={previewBusy}>
          {previewBusy ? 'Running...' : 'Run and preview'}
        </button>
        <Feedback answer={answer} busy={voteBusy} onVote={(v) => onVote(answer, v)} />
      </div>
      {answer.explanation && <p className="sk-nl-explanation">{answer.explanation}</p>}
      {answer.tables && answer.tables.length > 0 && (
        <div className="sk-nl-tables">
          <span className="sk-muted">Tables used:</span>{' '}
          {answer.tables.map((t, i) => (
            <span key={`${tableLabel(t)}-${i}`} className="sk-fqn">
              {tableLabel(t)}
            </span>
          ))}
        </div>
      )}
      {showPreview && <PreviewResult preview={showPreview} />}
    </div>
  );
}

function PreviewResult({ preview }: { preview: Preview }) {
  if (preview.error) return <ErrorState error={preview.error} />;
  const r = preview.result;
  if (!r) return null;
  if (r.error) {
    return (
      <div className="sk-error" role="alert">
        <h3>Query failed</h3>
        <pre>{r.error.message}</pre>
      </div>
    );
  }
  const cols = previewColumns(r);
  return (
    <div className="sk-nl-preview" data-testid="nl-preview">
      <div className="sk-muted">
        {r.rows.length} row{r.rows.length === 1 ? '' : 's'} (preview, max {PREVIEW_ROWS})
      </div>
      <DataTable columns={cols} rows={previewRows(r)} height={260} csvName="nl2sql_preview" emptyText="The query returned no rows" />
    </div>
  );
}

export default function Page() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const features = useFeatures();
  const installed = useFeatureInstalled(ASSIST_ID);
  const [question, setQuestion] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [selected, setSelected] = useState<Answer | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [conversationId] = useState(newId);

  const history = useQuery({
    queryKey: [...HISTORY_KEY],
    queryFn: () => api.get<{ items: HistoryItem[]; total: number }>(`${ASSIST}/history`, { limit: 50 }),
    enabled: installed,
    retry: false,
  });

  // Provider readiness is checked on load so the user is warned before typing.
  // If the status endpoint is unavailable we do not block; /ask still reports 503.
  const llm = useQuery({
    queryKey: [FEATURE_ID, 'llm-status'],
    queryFn: () => api.get<{ configured: boolean; message?: string }>('/llm_gateway/status'),
    enabled: installed,
    retry: false,
  });
  const providerMissing = llm.data?.configured === false;
  const providerMessage = banner ?? (providerMissing ? llm.data?.message ?? 'No LLM provider configured.' : null);

  const ask = useMutation({
    mutationFn: (q: string) => api.post<AskResponse>(`${ASSIST}/ask`, { question: q, conversation_id: conversationId }),
    onSuccess: (a, q) => {
      const answer: Answer = { ...a, question: q, feedback: 0 };
      setBanner(null);
      setTurns((t) => [...t, { key: a.id, question: q, answer }]);
      setSelected(answer);
      setPreview(null);
      setQuestion('');
      void qc.invalidateQueries({ queryKey: [...HISTORY_KEY] });
    },
    onError: (e, q) => {
      if (e instanceof ApiError && e.status === 503) {
        setBanner(errorMessage(e));
        setTurns((t) => [...t, { key: newId(), question: q, error: e }]);
        setQuestion('');
        return;
      }
      setTurns((t) => [...t, { key: newId(), question: q, error: e }]);
    },
  });

  const vote = useMutation({
    mutationFn: (v: { id: string; value: number }) => api.post(`${ASSIST}/feedback`, { id: v.id, value: v.value }),
    onSuccess: (_d, v) => {
      setSelected((s) => (s && s.id === v.id ? { ...s, feedback: v.value } : s));
      setTurns((ts) => ts.map((t) => (t.answer?.id === v.id ? { ...t, answer: { ...t.answer, feedback: v.value } } : t)));
      void qc.invalidateQueries({ queryKey: [...HISTORY_KEY] });
    },
    onError: (e) => pushToast(errorMessage(e), 'error'),
  });

  const submit = () => {
    const q = question.trim();
    if (!q || ask.isPending || providerMissing) return;
    ask.mutate(q);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      submit();
    }
  };

  const runPreview = async (a: Answer) => {
    setPreviewBusy(true);
    setPreview({ id: a.id });
    try {
      const result = await runSql(previewSql(a.sql, PREVIEW_ROWS), {
        maxRows: PREVIEW_ROWS,
        source: 'console-nl2sql_ui',
        clientTags: ['console', `feature:${FEATURE_ID}`],
      });
      setPreview({ id: a.id, result });
    } catch (e) {
      setPreview({ id: a.id, error: e });
    } finally {
      setPreviewBusy(false);
    }
  };

  if (features.isLoading) return <Spinner label="Loading features" />;
  if (!installed) {
    return <EmptyState title="NL to SQL is not installed" description="Enable the nl2sql_assistant feature on the API to ask questions in English." />;
  }

  let historyBody: ReactNode;
  if (history.isLoading) historyBody = <Spinner label="Loading history" />;
  else if (history.isError) historyBody = <ErrorState error={history.error} onRetry={() => void history.refetch()} />;
  else if (!history.data?.items.length) historyBody = <div className="sk-muted">No questions yet.</div>;
  else
    historyBody = (
      <ul className="sk-nl-history" aria-label="Question history">
        {history.data.items.map((h) => (
          <li key={h.id}>
            <button
              type="button"
              className="sk-nl-history-item"
              onClick={() => {
                setSelected(fromHistory(h));
                setPreview(null);
              }}
            >
              <span className="sk-nl-history-q">{h.question}</span>
              <span className="sk-nl-history-meta">
                <ValidatedBadge validated={h.validated} /> {h.created_at && <RelativeTime value={h.created_at} />}
              </span>
            </button>
          </li>
        ))}
      </ul>
    );

  return (
    <div className="sk-nl-page">
      <div className="sk-nl-left">
        <div className="sk-nl-section-title">Conversation</div>
        {providerMessage && (
          <div className="sk-nl-banner" role="alert">
            <strong>Provider unavailable.</strong> {providerMessage}
          </div>
        )}
        <div className="sk-nl-thread" aria-live="polite">
          {turns.length === 0 && <div className="sk-muted">Ask a question about your data in plain English.</div>}
          {turns.map((t) => (
            <div key={t.key} className="sk-nl-turn">
              <div className="sk-nl-bubble sk-nl-user">{t.question}</div>
              {t.answer && (
                <button type="button" className="sk-nl-bubble sk-nl-bot" onClick={() => setSelected(t.answer ?? null)}>
                  <ValidatedBadge validated={t.answer.validated} /> <span className="sk-mono">{t.answer.sql.split('\n')[0]}</span>
                </button>
              )}
              {t.error !== undefined && <ErrorState error={t.error} />}
            </div>
          ))}
        </div>
        <div className="sk-nl-composer">
          <textarea
            aria-label="Question"
            className="sk-input sk-nl-input"
            placeholder="e.g. total orders per month in 2024 (Ctrl+Enter to ask)"
            rows={3}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={onKeyDown}
            maxLength={4000}
          />
          <div className="sk-nl-composer-foot">
            <span className="sk-muted">Ctrl+Enter submits</span>
            <button type="button" className="sk-btn sk-btn-primary" onClick={submit} disabled={!question.trim() || ask.isPending || providerMissing}
              title={providerMissing ? 'No LLM provider configured' : undefined}>
              {ask.isPending ? 'Asking...' : 'Ask'}
            </button>
          </div>
        </div>
        <div className="sk-nl-section-title">History</div>
        {historyBody}
      </div>
      <div className="sk-nl-right">
        <AnswerPane
          answer={selected}
          preview={preview}
          previewBusy={previewBusy}
          onPreview={(a) => void runPreview(a)}
          onOpen={(a) => openInEditor(navigate, a.sql)}
          onVote={(a, value) => vote.mutate({ id: a.id, value })}
          voteBusy={vote.isPending}
        />
      </div>
    </div>
  );
}
