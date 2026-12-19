import { fireEvent, render, screen } from '@testing-library/react';
import { DataTable, sortRows, toCsv, type Column } from '../index';

const cols: Column[] = [
  { key: 'id', label: 'ID', type: 'number' },
  { key: 'name', label: 'Name' },
];
const big = Array.from({ length: 10000 }, (_, i) => ({ id: i, name: `row ${i}` }));

describe('DataTable', () => {
  it('renders 10k rows with < 200 DOM rows', () => {
    const { container } = render(<DataTable columns={cols} rows={big} />);
    const n = container.querySelectorAll('.sk-row').length;
    expect(n).toBeGreaterThan(0);
    expect(n).toBeLessThan(200);
    expect(screen.getByText('10,000 rows')).toBeInTheDocument();
  });
  it('sortRows handles numbers, text, nulls', () => {
    const rows = [{ id: 10, name: 'b' }, { id: 2, name: null }, { id: 33, name: 'a' }];
    expect(sortRows(rows, cols[0], 'asc').map((r) => r.id)).toEqual([2, 10, 33]);
    expect(sortRows(rows, cols[0], 'desc').map((r) => r.id)).toEqual([33, 10, 2]);
    expect(sortRows(rows, cols[1], 'asc').map((r) => r.name)).toEqual(['a', 'b', null]);
    expect(sortRows(rows, cols[1], 'desc').map((r) => r.name)).toEqual(['b', 'a', null]);
  });
  it('clicking a header sorts', () => {
    const { container } = render(<DataTable columns={cols} rows={[{ id: 1, name: 'x' }, { id: 3, name: 'y' }, { id: 2, name: 'z' }]} />);
    const first = () => container.querySelector('.sk-row .sk-cell')?.textContent;
    expect(first()).toBe('1');
    fireEvent.click(screen.getByText('ID'));
    fireEvent.click(screen.getByText(/^ID/));
    expect(screen.getAllByRole('columnheader')[0]).toHaveAttribute('aria-sort', 'descending');
    expect(first()).toBe('3');
  });
  it('toCsv quotes and uses raw values', () => {
    const csv = toCsv(
      [{ key: 'a', label: 'A, col' }, { key: 'b', label: 'B', type: 'bytes' as const }],
      [{ a: 'he said "hi"', b: 2048 }, { a: 'line\nbreak', b: null }],
    );
    expect(csv).toBe('"A, col",B\r\n"he said ""hi""",2048\r\n"line\nbreak",');
  });
  it('row click and server paging', () => {
    const onRow = vi.fn();
    const onPage = vi.fn();
    render(<DataTable columns={cols} rows={[{ id: 1, name: 'x' }]} onRowClick={onRow} serverPaging={{ total: 95, page: 2, pageSize: 10, onPage }} />);
    fireEvent.click(screen.getByText('x'));
    expect(onRow).toHaveBeenCalledWith({ id: 1, name: 'x' });
    expect(screen.getByText('Page 2 of 10')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Next'));
    expect(onPage).toHaveBeenCalledWith(3);
  });
  it('empty state', () => {
    render(<DataTable columns={cols} rows={[]} />);
    expect(screen.getByText('No rows')).toBeInTheDocument();
  });
});
