import { useEffect, useRef } from 'react';
import Editor, { DiffEditor, type OnMount } from '@monaco-editor/react';

export interface SqlMarker {
  startLine: number;
  startColumn: number;
  endLine: number;
  endColumn: number;
  message: string;
  severity?: 'error' | 'warning' | 'info';
}

function monacoTheme(): string {
  if (typeof document === 'undefined') return 'vs';
  const t = document.documentElement.getAttribute('data-theme');
  if (t) return t === 'dark' ? 'vs-dark' : 'vs';
  return typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'vs-dark' : 'vs';
}

const baseOptions = { minimap: { enabled: false }, scrollBeyondLastLine: false, fontSize: 13, automaticLayout: true } as const;

export function SqlBlock({ sql, height }: { sql: string; height?: number | string }) {
  const lines = sql.split('\n').length;
  return (
    <div className="sk-sqlblock" data-testid="sql-block">
      <Editor
        value={sql}
        language="sql"
        theme={monacoTheme()}
        height={height ?? Math.min(Math.max(lines, 2), 24) * 19 + 8}
        options={{ ...baseOptions, readOnly: true, lineNumbers: 'off', renderLineHighlight: 'none', folding: false }}
      />
    </div>
  );
}

export interface MonacoSqlProps {
  value: string;
  onChange?: (value: string) => void;
  /** Ctrl/Cmd+Enter; receives the selection if any, else the full text */
  onRun?: (sql: string) => void;
  markers?: SqlMarker[];
  height?: number | string;
  readOnly?: boolean;
}

export function MonacoSql({ value, onChange, onRun, markers, height = 240, readOnly }: MonacoSqlProps) {
  const editorRef = useRef<Parameters<OnMount>[0] | null>(null);
  const monacoRef = useRef<Parameters<OnMount>[1] | null>(null);
  const runRef = useRef(onRun);
  runRef.current = onRun;

  const applyMarkers = () => {
    const ed = editorRef.current;
    const monaco = monacoRef.current;
    const model = ed?.getModel();
    if (!ed || !monaco || !model) return;
    const sev = { error: monaco.MarkerSeverity.Error, warning: monaco.MarkerSeverity.Warning, info: monaco.MarkerSeverity.Info };
    monaco.editor.setModelMarkers(
      model,
      'starkey',
      (markers ?? []).map((m) => ({
        startLineNumber: m.startLine,
        startColumn: m.startColumn,
        endLineNumber: m.endLine,
        endColumn: m.endColumn,
        message: m.message,
        severity: sev[m.severity ?? 'error'],
      })),
    );
  };

  useEffect(applyMarkers, [markers]);

  return (
    <Editor
      value={value}
      language="sql"
      theme={monacoTheme()}
      height={height}
      onChange={(v) => onChange?.(v ?? '')}
      options={{ ...baseOptions, readOnly }}
      onMount={(editor, monaco) => {
        editorRef.current = editor;
        monacoRef.current = monaco;
        editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => {
          const sel = editor.getSelection();
          const model = editor.getModel();
          const selected = sel && !sel.isEmpty() && model ? model.getValueInRange(sel) : '';
          runRef.current?.(selected || editor.getValue());
        });
        applyMarkers();
      }}
    />
  );
}

export function SqlDiff({ original, modified, height = 300, sideBySide = true }: { original: string; modified: string; height?: number | string; sideBySide?: boolean }) {
  return (
    <div className="sk-sqlblock">
      <DiffEditor original={original} modified={modified} language="sql" theme={monacoTheme()} height={height} options={{ ...baseOptions, readOnly: true, renderSideBySide: sideBySide }} />
    </div>
  );
}
