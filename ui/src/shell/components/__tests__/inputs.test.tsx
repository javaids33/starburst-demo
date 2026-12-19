import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { CronInput, FqnPicker, MonacoSql, SqlBlock, SqlDiff, describeCron } from '../index';
import { childrenSql } from '../FqnPicker';

vi.mock('../../trino', () => ({
  runSql: vi.fn(async (sql: string) => {
    if (sql.includes('system.metadata.catalogs')) return { rows: [['Iceberg'], ['tpch']], columns: [], error: null, state: 'FINISHED', queryId: 'q' };
    if (sql.includes('schemata')) return { rows: [['Sales']], columns: [], error: null, state: 'FINISHED', queryId: 'q' };
    return { rows: [['orders']], columns: [], error: null, state: 'FINISHED', queryId: 'q' };
  }),
}));
vi.mock('@monaco-editor/react', () => ({
  default: (p: { value: string; language: string }) => <pre data-testid="editor" data-language={p.language}>{p.value}</pre>,
  DiffEditor: (p: { original: string; modified: string }) => <pre data-testid="diff">{p.original}|{p.modified}</pre>,
}));

describe('describeCron', () => {
  it('describes common expressions', () => {
    expect(describeCron('0 * * * *')).toBe('Hourly, on the hour');
    expect(describeCron('0 6 * * *', 'UTC')).toBe('Daily at 06:00 UTC');
    expect(describeCron('30 9 * * 1')).toBe('Weekly on Monday at 09:30');
    expect(describeCron('*/15 * * * *')).toBe('Every 15 minutes');
    expect(describeCron('1 2 3 4 5')).toBe('Custom schedule: 1 2 3 4 5');
    expect(describeCron('bad')).toMatch(/Invalid/);
  });
});

describe('CronInput', () => {
  it('presets produce expressions', () => {
    const onChange = vi.fn();
    function H() {
      const [v, setV] = useState('0 * * * *');
      return <CronInput value={v} onChange={(x) => { onChange(x); setV(x); }} />;
    }
    render(<H />);
    expect(screen.getByTestId('cron-description')).toHaveTextContent('Hourly');
    fireEvent.change(screen.getByLabelText('Schedule type'), { target: { value: 'daily' } });
    expect(onChange).toHaveBeenLastCalledWith('0 0 * * *');
    fireEvent.change(screen.getByLabelText('Hour'), { target: { value: '6' } });
    expect(onChange).toHaveBeenLastCalledWith('0 6 * * *');
    fireEvent.change(screen.getByLabelText('Schedule type'), { target: { value: 'weekly' } });
    fireEvent.change(screen.getByLabelText('Day of week'), { target: { value: '5' } });
    expect(onChange).toHaveBeenLastCalledWith('0 6 * * 5');
    expect(screen.getByTestId('cron-description')).toHaveTextContent('Weekly on Friday at 06:00');
    fireEvent.change(screen.getByLabelText('Schedule type'), { target: { value: 'custom' } });
    fireEvent.change(screen.getByLabelText('Cron expression'), { target: { value: '*/5 * * * *' } });
    expect(onChange).toHaveBeenLastCalledWith('*/5 * * * *');
  });
  it('detects existing value mode', () => {
    render(<CronInput value="*/5 * * * *" onChange={() => {}} />);
    expect(screen.getByLabelText('Schedule type')).toHaveValue('custom');
  });
});

describe('FqnPicker', () => {
  it('builds SQL safely', () => {
    expect(childrenSql('table', ['c"x', "s'y"])).toBe(`SELECT table_name FROM "c""x".information_schema.tables WHERE table_schema = 's''y' ORDER BY 1`);
  });
  it('lazily loads and emits lowercase dotted values', async () => {
    const onChange = vi.fn();
    render(<FqnPicker value="" level="table" onChange={onChange} />);
    expect(screen.queryByLabelText('schema')).toBeNull();
    await waitFor(() => expect(screen.getByRole('option', { name: 'iceberg' })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('catalog'), { target: { value: 'iceberg' } });
    expect(onChange).toHaveBeenCalledWith('iceberg');
  });
  it('shows deeper levels when the parent is set', async () => {
    render(<FqnPicker value="iceberg.sales" level="table" onChange={() => {}} />);
    await waitFor(() => expect(screen.getByRole('option', { name: 'orders' })).toBeInTheDocument());
    expect(screen.getByLabelText('table')).toBeInTheDocument();
    expect(screen.queryByLabelText('column')).toBeNull();
  });
});

describe('Monaco wrappers', () => {
  it('render sql / diff', () => {
    render(<><SqlBlock sql="select 1" /><MonacoSql value="select 2" /><SqlDiff original="a" modified="b" /></>);
    expect(screen.getAllByTestId('editor').map((e) => e.getAttribute('data-language'))).toEqual(['sql', 'sql']);
    expect(screen.getByTestId('diff')).toHaveTextContent('a|b');
  });
});
