import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import Editor, { type OnMount } from '@monaco-editor/react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { format } from 'sql-formatter';
import { useFeatureInstalled } from '../../shell/api';
import { extensionsVersion, getEditorActions, subscribeExtensions, type Marker } from '../../shell/extensions';
import { useToast } from '../../shell/components';
import { buildEditorCtx, SEVERITY } from './actions';
import { suggest, type CompletionEnv } from './completion';
import { listCatalogs, listSchemas } from './metadata';
import { ResultsPane, type BottomTab, type PanelDef } from './ResultsPane';
import { SchemaTree } from './SchemaTree';
import { HistoryList, SavedList, type SavedRow } from './SidePanel';
import { startRun, type RunHandle, type RunSnapshot } from './run';
import { errorPosition, splitStatements, statementAt, type Statement } from './sql';
import { loadTabs, newTab, saveTabs, type EditorTab, type TabsState } from './store';
import './editor.css';

type MonacoEditor = Parameters<OnMount>[0];
type Monaco = Parameters<OnMount>[1];

// Completion env shared with the (global, register-once) Monaco provider.
const envRef: { current: CompletionEnv } = { current: { remote: false } };
let providerRegistered = false;

function registerProvider(monaco: Monaco) {
  if (providerRegistered) return;
  providerRegistered = true;
  let seq = 0;
  monaco.languages.registerCompletionItemProvider('sql', {
    triggerCharacters: ['.', ' '],
    provideCompletionItems: async (model, position) => {
      const mine = ++seq;
      await new Promise((r) => setTimeout(r, 150));
      if (mine !== seq) return { suggestions: [] };
      const word = model.getWordUntilPosition(position);
      const range = {
        startLineNumber: position.lineNumber,
        endLineNumber: position.lineNumber,
        startColumn: word.startColumn,
        endColumn: word.endColumn,
      };
      const kinds = monaco.languages.CompletionItemKind;
      const map = { catalog: kinds.Module, schema: kinds.Folder, table: kinds.Struct, column: kinds.Field, function: kinds.Function, keyword: kinds.Keyword };
      const items = await suggest(model.getValue(), model.getOffsetAt(position), envRef.current);
      return {
        suggestions: items.map((s, i) => ({ sortText: String(i).padStart(5, '0'), label: s.label, kind: map[s.kind], insertText: s.insertText, detail: s.detail, range })),
      };
    },
  });
}

function toMonacoMarkers(ms: Marker[]) {
  return ms.map((m) => ({ ...m, severity: SEVERITY[m.severity] ?? SEVERITY.error }) as unknown as Parameters<Monaco['editor']['setModelMarkers']>[2][number]);
}

export default function Page() {
  const [state, setState] = useState<TabsState>(loadTabs);
  const [runs, setRuns] = useState<Record<string, RunSnapshot | null>>({});
  const [plans, setPlans] = useState<Record<string, string | null>>({});
  const [planBusy, setPlanBusy] = useState(false);
  const [bottom, setBottom] = useState<BottomTab>('results');
  const [drawer, setDrawer] = useState<'history' | 'saved' | null>(null);
  const [treeOpen, setTreeOpen] = useState(true);
  const [panels, setPanels] = useState<PanelDef[]>([]);
  const [resultsH, setResultsH] = useState(280);
  const editorRef = useRef<MonacoEditor | null>(null);
  const monacoRef = useRef<Monaco | null>(null);
  const handles = useRef<Record<string, RunHandle>>({});
  const prefilled = useRef(false);
  const [params, setParams] = useSearchParams();
  const qc = useQueryClient();
  const toast = useToast();
  const hasAutocomplete = useFeatureInstalled('autocomplete');
  useSyncExternalStore(subscribeExtensions, extensionsVersion);

  const tab = state.tabs.find((t) => t.id === state.active) ?? state.tabs[0];
  const run = runs[tab.id] ?? null;

  useEffect(() => saveTabs(state), [state]);
  useEffect(() => {
    envRef.current = { catalog: tab.catalog, schema: tab.schema, remote: hasAutocomplete };
  }, [tab.catalog, tab.schema, hasAutocomplete]);

  const patchTab = useCallback((id: string, patch: Partial<EditorTab>) => {
    setState((s) => ({ ...s, tabs: s.tabs.map((t) => (t.id === id ? { ...t, ...patch } : t)) }));
  }, []);
  const addTab = useCallback((init: Partial<EditorTab> = {}) => {
    setState((s) => {
      const t = newTab(init, s.tabs.length + 1);
      return { tabs: [...s.tabs, t], active: t.id };
    });
  }, []);
  const closeTab = (id: string) => {
    void handles.current[id]?.cancel();
    setState((s) => {
      if (s.tabs.length === 1) {
        const t = newTab();
        return { tabs: [t], active: t.id };
      }
      const tabs = s.tabs.filter((t) => t.id !== id);
      return { tabs, active: s.active === id ? tabs[Math.max(0, s.tabs.findIndex((t) => t.id === id) - 1)].id : s.active };
    });
  };

  // ?sql=&catalog=&schema= opens a new tab
  useEffect(() => {
    if (prefilled.current) return;
    const sql = params.get('sql');
    if (sql == null) return;
    prefilled.current = true;
    addTab({ sql, catalog: params.get('catalog') ?? undefined, schema: params.get('schema') ?? undefined, title: 'Shared query' });
    setParams({}, { replace: true });
  }, [params, setParams, addTab]);

  const catalogs = useQuery({ queryKey: ['qe', 'catalogs'], queryFn: listCatalogs, staleTime: 60_000, retry: false });
  const schemas = useQuery({
    queryKey: ['qe', 'schemas', tab.catalog],
    queryFn: () => listSchemas(tab.catalog as string),
    enabled: !!tab.catalog,
    staleTime: 60_000,
    retry: false,
  });

  const setMarkers = useCallback((owner: string, ms: Marker[]) => {
    const ed = editorRef.current;
    const monaco = monacoRef.current;
    const model = ed?.getModel();
    if (ed && monaco && model) monaco.editor.setModelMarkers(model, owner, toMonacoMarkers(ms));
  }, []);

  const setRun = (id: string, s: RunSnapshot | null) => setRuns((r) => ({ ...r, [id]: s }));

  const markError = (fullSql: string, s: RunSnapshot) => {
    if (!s.error) return;
    const pos = errorPosition(fullSql, s.stmtStart, s.error.line, s.error.column);
    const lineText = fullSql.split('\n')[pos.line - 1] ?? '';
    const word = /^[\w$]+/.exec(lineText.slice(pos.column - 1))?.[0].length ?? 1;
    setMarkers('qe-run', [
      { startLineNumber: pos.line, startColumn: pos.column, endLineNumber: pos.line, endColumn: pos.column + word, message: s.error.message, severity: 'error' },
    ]);
  };

  const runStatements = async (stmts: Statement[], fullSql: string) => {
    if (!stmts.length) {
      toast.toast('Nothing to run');
      return;
    }
    const id = tab.id;
    setMarkers('qe-run', []);
    setBottom('results');
    for (const st of stmts) {
      const h = startRun(st.text, { catalog: tab.catalog, schema: tab.schema, stmtStart: st.start }, (s) => setRun(id, s));
      handles.current[id] = h;
      const final = await h.done;
      if (final.status !== 'done') {
        markError(fullSql, final);
        if (final.error) setBottom('messages');
        break;
      }
    }
    // history is fed by the event listener; check back shortly
    setTimeout(() => void qc.invalidateQueries({ queryKey: ['qe', 'history'] }), 2500);
  };

  const getSelectionRange = () => {
    const ed = editorRef.current;
    const sel = ed?.getSelection();
    const model = ed?.getModel();
    if (!ed || !sel || !model || sel.isEmpty()) return null;
    return { text: model.getValueInRange(sel), start: model.getOffsetAt(sel.getStartPosition()) };
  };

  const runCurrent = () => {
    const ed = editorRef.current;
    const sql = ed?.getValue() ?? tab.sql;
    const sel = getSelectionRange();
    if (sel) {
      const parts = splitStatements(sel.text).map((p) => ({ ...p, start: p.start + sel.start, end: p.end + sel.start }));
      return void runStatements(parts, sql);
    }
    const pos = ed?.getPosition();
    const offset = pos && ed?.getModel() ? ed.getModel()!.getOffsetAt(pos) : 0;
    const st = statementAt(sql, offset);
    void runStatements(st ? [st] : [], sql);
  };
  const runAll = () => {
    const sql = editorRef.current?.getValue() ?? tab.sql;
    void runStatements(splitStatements(sql), sql);
  };
  const runRef = useRef(runCurrent);
  runRef.current = runCurrent;

  const cancel = () => void handles.current[tab.id]?.cancel();

  const explain = async (analyze: boolean) => {
    const ed = editorRef.current;
    const sql = ed?.getValue() ?? tab.sql;
    const sel = getSelectionRange();
    const model = ed?.getModel();
    const pos = ed?.getPosition();
    const st = sel ? splitStatements(sel.text)[0] && { ...splitStatements(sel.text)[0], start: sel.start } : statementAt(sql, pos && model ? model.getOffsetAt(pos) : 0);
    if (!st) return;
    setPlanBusy(true);
    setBottom('plan');
    setMarkers('qe-run', []);
    const h = startRun(`EXPLAIN ${analyze ? 'ANALYZE ' : ''}${st.text}`, { catalog: tab.catalog, schema: tab.schema, stmtStart: st.start }, () => {});
    const final = await h.done;
    setPlanBusy(false);
    if (final.error) {
      setPlans((p) => ({ ...p, [tab.id]: `ERROR: ${final.error?.message}` }));
      // error positions are relative to "EXPLAIN ": shift columns on line 1
      const prefix = analyze ? 'EXPLAIN ANALYZE '.length : 'EXPLAIN '.length;
      const col = final.error.line === 1 && final.error.column ? Math.max(1, final.error.column - prefix) : final.error.column;
      markError(sql, { ...final, error: { ...final.error, column: col } });
    } else {
      setPlans((p) => ({ ...p, [tab.id]: final.rows.map((r) => String(r[0])).join('\n') }));
    }
  };

  const doFormat = () => {
    const ed = editorRef.current;
    if (!ed) return;
    try {
      const out = format(ed.getValue(), { language: 'trino', keywordCase: 'upper' });
      ed.setValue(out);
    } catch (e) {
      toast.error(`Cannot format: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const insertText = useCallback((text: string) => {
    const ed = editorRef.current;
    if (!ed) return;
    const sel = ed.getSelection();
    if (sel) ed.executeEdits('console', [{ range: sel, text, forceMoveMarkers: true }]);
    ed.focus();
  }, []);

  const runAction = async (id: string) => {
    const a = getEditorActions().find((x) => x.id === id);
    if (!a) return;
    const ctx = buildEditorCtx({
      getText: () => editorRef.current?.getValue() ?? tab.sql,
      getSelection: () => getSelectionRange()?.text ?? '',
      catalog: tab.catalog,
      schema: tab.schema,
      setMarkers: (m) => setMarkers(`action:${a.id}`, m),
      openPanel: (title: string, node: ReactNode) => {
        const pid = `panel:${a.id}`;
        setPanels((p) => [...p.filter((x) => x.id !== pid), { id: pid, title, node }]);
        setBottom(pid);
      },
      insertText,
    });
    try {
      await a.run(ctx);
    } catch (e) {
      toast.error(`${a.label}: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const onMount: OnMount = (editor, monaco) => {
    editorRef.current = editor;
    monacoRef.current = monaco;
    registerProvider(monaco);
    editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => runRef.current());
  };

  const openSql = (sql: string, extra: Partial<EditorTab> = {}) => addTab({ sql, ...extra });
  const openSaved = (r: SavedRow) =>
    openSql(r.sql, { title: r.title, catalog: r.catalog ?? undefined, schema: r.schema_name ?? undefined, savedId: r.id });

  const actions = getEditorActions();
  const running = run?.status === 'running';
  const theme = useMemo(() => {
    const t = typeof document !== 'undefined' ? document.documentElement.getAttribute('data-theme') : null;
    if (t) return t === 'dark' ? 'vs-dark' : 'vs';
    return typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'vs-dark' : 'vs';
  }, []);

  return (
    <div className="qe-root" data-testid="query-editor">
      {treeOpen && (
        <aside className="qe-left">
          <div className="qe-side-head">Catalogs</div>
          <SchemaTree onInsert={insertText} />
        </aside>
      )}
      <section className="qe-center">
        <div className="qe-tabbar" role="tablist">
          {state.tabs.map((t) => (
            <div key={t.id} className={'qe-tab' + (t.id === tab.id ? ' active' : '')} role="tab" aria-selected={t.id === tab.id} onClick={() => setState((s) => ({ ...s, active: t.id }))}>
              <span>{t.title}</span>
              <button type="button" className="qe-x" aria-label={`Close ${t.title}`} onClick={(e) => { e.stopPropagation(); closeTab(t.id); }}>
                {'\u00D7'}
              </button>
            </div>
          ))}
          <button type="button" className="sk-btn sk-btn-ghost" aria-label="New tab" onClick={() => addTab()}>+</button>
        </div>
        <div className="qe-toolbar">
          <button type="button" className="sk-btn" onClick={() => setTreeOpen((v) => !v)} title="Toggle catalog tree">{'\u2630'}</button>
          <select aria-label="Catalog" value={tab.catalog ?? ''} onChange={(e) => patchTab(tab.id, { catalog: e.target.value || undefined, schema: undefined })}>
            <option value="">catalog</option>
            {(catalogs.data ?? []).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <select aria-label="Schema" value={tab.schema ?? ''} disabled={!tab.catalog} onChange={(e) => patchTab(tab.id, { schema: e.target.value || undefined })}>
            <option value="">schema</option>
            {(schemas.data ?? []).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <button type="button" className="sk-btn qe-primary" disabled={running} onClick={runCurrent} title="Ctrl+Enter">Run</button>
          <button type="button" className="sk-btn" disabled={running} onClick={runAll}>Run all</button>
          <button type="button" className="sk-btn" disabled={!running} onClick={cancel}>Cancel</button>
          <button type="button" className="sk-btn" onClick={doFormat}>Format</button>
          <button type="button" className="sk-btn" onClick={() => void explain(false)}>Explain</button>
          <button type="button" className="sk-btn" onClick={() => void explain(true)}>Explain analyze</button>
          {actions.map((a) => (
            <button key={a.id} type="button" className="sk-btn" onClick={() => void runAction(a.id)}>{a.label}</button>
          ))}
          <span className="sk-spacer" />
          <button type="button" className={'sk-btn' + (drawer === 'history' ? ' qe-on' : '')} onClick={() => setDrawer(drawer === 'history' ? null : 'history')}>History</button>
          <button type="button" className={'sk-btn' + (drawer === 'saved' ? ' qe-on' : '')} onClick={() => setDrawer(drawer === 'saved' ? null : 'saved')}>Saved</button>
        </div>
        <div className="qe-editor">
          <Editor
            path={tab.id}
            value={tab.sql}
            language="sql"
            theme={theme}
            onChange={(v) => patchTab(tab.id, { sql: v ?? '' })}
            onMount={onMount}
            options={{ minimap: { enabled: false }, scrollBeyondLastLine: false, fontSize: 13, automaticLayout: true, quickSuggestions: true, suggestOnTriggerCharacters: true }}
          />
        </div>
        <div className="qe-resizer" onMouseDown={(e) => {
          const y0 = e.clientY;
          const h0 = resultsH;
          const move = (ev: MouseEvent) => setResultsH(Math.min(700, Math.max(120, h0 + (y0 - ev.clientY))));
          const up = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up); };
          window.addEventListener('mousemove', move);
          window.addEventListener('mouseup', up);
        }} />
        <ResultsPane
          tab={bottom}
          onTab={setBottom}
          run={run}
          plan={plans[tab.id] ?? null}
          planBusy={planBusy}
          panels={panels}
          height={resultsH}
          onLoadMore={() => void handles.current[tab.id]?.loadMore()}
        />
      </section>
      {drawer && (
        <aside className="qe-right">
          <div className="qe-side-head">{drawer === 'history' ? 'History' : 'Saved queries'}</div>
          {drawer === 'history' ? (
            <HistoryList onOpen={(sql) => openSql(sql, { title: 'From history', catalog: tab.catalog, schema: tab.schema })} />
          ) : (
            <SavedList tab={tab} onOpen={openSaved} onSavedId={(id, title) => patchTab(tab.id, { savedId: id, title })} />
          )}
        </aside>
      )}
    </div>
  );
}
