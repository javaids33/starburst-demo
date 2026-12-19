import { useMemo, useRef, useState, type ReactNode } from 'react';
import { FixedSizeList, type ListChildComponentProps } from 'react-window';
import { fmtBytes, fmtDuration, fmtNumber } from './format';

export type ColumnType = 'text' | 'number' | 'bytes' | 'duration' | 'time';
export type Row = Record<string, unknown>;
export interface Column<R extends Row = Row> {
  key: string;
  label: string;
  type?: ColumnType;
  render?: (value: unknown, row: R) => ReactNode;
  width?: number;
}
export interface ServerPaging {
  total: number;
  /** 1-based */
  page: number;
  pageSize: number;
  onPage: (page: number) => void;
}
export interface DataTableProps<R extends Row = Row> {
  columns: Column<R>[];
  rows: R[];
  onRowClick?: (row: R) => void;
  height?: number;
  rowHeight?: number;
  /** default true */
  sortable?: boolean;
  serverPaging?: ServerPaging;
  /** file name for CSV export; false hides the button */
  csvName?: string | false;
  emptyText?: string;
}

const NUMERIC: ColumnType[] = ['number', 'bytes', 'duration'];

function toNum(v: unknown): number {
  if (typeof v === 'number') return v;
  const n = Number(v);
  return Number.isNaN(n) ? Number.NEGATIVE_INFINITY : n;
}
function toTime(v: unknown): number {
  if (v instanceof Date) return v.getTime();
  if (typeof v === 'number') return v;
  const t = Date.parse(String(v));
  return Number.isNaN(t) ? Number.NEGATIVE_INFINITY : t;
}

/** Stable sort; null/undefined always last. */
export function sortRows<R extends Row>(rows: R[], col: Column<R>, dir: 'asc' | 'desc'): R[] {
  const type = col.type ?? 'text';
  const sign = dir === 'asc' ? 1 : -1;
  const nil = (v: unknown) => v == null || v === '';
  return rows
    .map((r, i) => [r, i] as const)
    .sort(([a, ia], [b, ib]) => {
      const va = a[col.key];
      const vb = b[col.key];
      if (nil(va) || nil(vb)) return nil(va) && nil(vb) ? ia - ib : nil(va) ? 1 : -1;
      let c: number;
      if (NUMERIC.includes(type)) c = toNum(va) - toNum(vb);
      else if (type === 'time') c = toTime(va) - toTime(vb);
      else c = String(va).localeCompare(String(vb), undefined, { numeric: true, sensitivity: 'base' });
      return c === 0 || Number.isNaN(c) ? ia - ib : c * sign;
    })
    .map(([r]) => r);
}

export function formatCell(value: unknown, type: ColumnType = 'text'): string {
  if (value == null) return '';
  switch (type) {
    case 'number':
      return fmtNumber(Number(value));
    case 'bytes':
      return fmtBytes(Number(value));
    case 'duration':
      return fmtDuration(Number(value));
    case 'time': {
      const d = new Date(value as string | number | Date);
      return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString();
    }
    default:
      return typeof value === 'object' ? JSON.stringify(value) : String(value);
  }
}

function csvEscape(s: string): string {
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/** Raw (unformatted) values, RFC 4180 quoting, CRLF line endings. */
export function toCsv<R extends Row>(columns: Column<R>[], rows: R[]): string {
  const raw = (v: unknown) => (v == null ? '' : v instanceof Date ? v.toISOString() : typeof v === 'object' ? JSON.stringify(v) : String(v));
  const lines = [columns.map((c) => csvEscape(c.label)).join(',')];
  for (const r of rows) lines.push(columns.map((c) => csvEscape(raw(r[c.key]))).join(','));
  return lines.join('\r\n');
}

function downloadCsv(name: string, csv: string) {
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name.endsWith('.csv') ? name : `${name}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

interface ItemData {
  columns: Column[];
  rows: Row[];
  template: string;
  onRowClick?: (r: Row) => void;
}

function copyText(text: string) {
  void navigator.clipboard?.writeText(text);
}

function RowView({ index, style, data }: ListChildComponentProps<ItemData>) {
  const row = data.rows[index];
  return (
    <div
      className="sk-row"
      role="row"
      data-clickable={data.onRowClick ? 'true' : 'false'}
      style={{ ...style, gridTemplateColumns: data.template }}
      onClick={() => data.onRowClick?.(row)}
    >
      {data.columns.map((c) => {
        const text = formatCell(row[c.key], c.type);
        return (
          <div key={c.key} className="sk-cell" role="cell" data-type={c.type ?? 'text'} title={text} onDoubleClick={() => copyText(text)}>
            {c.render ? c.render(row[c.key], row) : text}
          </div>
        );
      })}
    </div>
  );
}

export function DataTable<R extends Row = Row>({ columns, rows, onRowClick, height = 400, rowHeight = 28, sortable = true, serverPaging, csvName = 'export', emptyText = 'No rows' }: DataTableProps<R>) {
  const [sort, setSort] = useState<{ key: string; dir: 'asc' | 'desc' } | null>(null);
  const [widths, setWidths] = useState<Record<string, number>>({});
  const drag = useRef<{ key: string; x: number; w: number } | null>(null);

  const sorted = useMemo(() => {
    const col = sort && columns.find((c) => c.key === sort.key);
    return col && sort ? sortRows(rows, col, sort.dir) : rows;
  }, [rows, columns, sort]);

  const template = columns.map((c) => `${widths[c.key] ?? c.width ?? 160}px`).join(' ');
  const totalWidth = columns.reduce((s, c) => s + (widths[c.key] ?? c.width ?? 160), 0);

  const toggleSort = (key: string) =>
    setSort((s) => (s?.key !== key ? { key, dir: 'asc' } : s.dir === 'asc' ? { key, dir: 'desc' } : null));

  const startResize = (e: React.MouseEvent, c: Column<R>) => {
    e.stopPropagation();
    e.preventDefault();
    drag.current = { key: c.key, x: e.clientX, w: widths[c.key] ?? c.width ?? 160 };
    const move = (ev: MouseEvent) => {
      const d = drag.current;
      if (d) setWidths((w) => ({ ...w, [d.key]: Math.max(40, d.w + ev.clientX - d.x) }));
    };
    const up = () => {
      drag.current = null;
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  };

  const pages = serverPaging ? Math.max(1, Math.ceil(serverPaging.total / serverPaging.pageSize)) : 1;
  const bodyHeight = Math.max(rowHeight, height - rowHeight - (csvName === false ? 0 : 29) - (serverPaging ? 29 : 0));

  return (
    <div className="sk-table" role="table" aria-rowcount={serverPaging?.total ?? sorted.length}>
      {csvName !== false && (
        <div className="sk-table-toolbar">
          <span>{serverPaging ? `${fmtNumber(serverPaging.total)} rows` : `${fmtNumber(sorted.length)} rows`}</span>
          <button type="button" className="sk-btn" onClick={() => downloadCsv(csvName, toCsv(columns as Column[], sorted))}>
            Export CSV
          </button>
        </div>
      )}
      <div style={{ overflowX: 'auto' }}>
        <div style={{ minWidth: totalWidth }}>
          <div className="sk-table-head" role="row" style={{ gridTemplateColumns: template }}>
            {columns.map((c) => (
              <div
                key={c.key}
                className="sk-th"
                role="columnheader"
                aria-sort={sort?.key === c.key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}
                style={{ textAlign: NUMERIC.includes(c.type ?? 'text') ? 'right' : 'left' }}
                onClick={sortable ? () => toggleSort(c.key) : undefined}
              >
                {c.label}
                {sort?.key === c.key && (sort.dir === 'asc' ? ' \u25B2' : ' \u25BC')}
                <span className="sk-th-resize" role="separator" onMouseDown={(e) => startResize(e, c)} onClick={(e) => e.stopPropagation()} />
              </div>
            ))}
          </div>
          {sorted.length === 0 ? (
            <div className="sk-empty">{emptyText}</div>
          ) : (
            <FixedSizeList<ItemData>
              height={bodyHeight}
              width="100%"
              itemCount={sorted.length}
              itemSize={rowHeight}
              overscanCount={8}
              itemData={{ columns: columns as Column[], rows: sorted, template, onRowClick: onRowClick as ((r: Row) => void) | undefined }}
            >
              {RowView}
            </FixedSizeList>
          )}
        </div>
      </div>
      {serverPaging && (
        <div className="sk-table-footer">
          <button type="button" className="sk-btn" disabled={serverPaging.page <= 1} onClick={() => serverPaging.onPage(serverPaging.page - 1)}>
            Prev
          </button>
          <span>
            Page {serverPaging.page} of {pages}
          </span>
          <button type="button" className="sk-btn" disabled={serverPaging.page >= pages} onClick={() => serverPaging.onPage(serverPaging.page + 1)}>
            Next
          </button>
        </div>
      )}
    </div>
  );
}
