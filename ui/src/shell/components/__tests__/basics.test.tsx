import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { useState } from 'react';
import { ConfirmDialog, Drawer, EmptyState, ErrorState, FilterBar, JsonViewer, KeyValueList, Modal, PageHeader, Spinner, StatTile, StatusBadge, Tabs, ToastHost, pushToast, statusTone, useUrlFilters, _resetToasts } from '../index';

describe('basics', () => {
  it('PageHeader, StatTile, KeyValueList, EmptyState, ErrorState, Spinner', () => {
    render(
      <>
        <PageHeader title="Jobs" subtitle="all" actions={<button>Go</button>} />
        <StatTile label="Queries" value="42" delta={5} href="/q" />
        <KeyValueList items={[{ label: 'Owner', value: 'me' }]} />
        <EmptyState title="Empty" />
        <ErrorState error={Object.assign(new Error('boom'), { status: 500 })} />
        <Spinner />
      </>,
    );
    expect(screen.getByRole('heading', { name: 'Jobs' })).toBeInTheDocument();
    expect(screen.getByText('+5%')).toHaveAttribute('data-tone', 'success');
    expect(screen.getByText('Queries').closest('a')).toHaveAttribute('href', '/q');
    expect(screen.getByText('Owner').nextSibling).toHaveTextContent('me');
    expect(screen.getByText('Error 500')).toBeInTheDocument();
    expect(screen.getByText('boom')).toBeInTheDocument();
    expect(screen.getByRole('status')).toBeInTheDocument();
  });
  it('StatusBadge tones', () => {
    expect(statusTone('FINISHED')).toBe('success');
    expect(statusTone('failed')).toBe('danger');
    expect(statusTone('RUNNING')).toBe('info');
    expect(statusTone('QUEUED')).toBe('warn');
    expect(statusTone('whatever')).toBe('muted');
    render(<StatusBadge state="FAILED" />);
    expect(screen.getByText('FAILED')).toHaveAttribute('data-tone', 'danger');
  });
  it('Tabs uncontrolled and URL-synced', () => {
    const tabs = [{ id: 'a', label: 'A', content: <p>content a</p> }, { id: 'b', label: 'B', content: <p>content b</p> }];
    const { unmount } = render(<Tabs tabs={tabs} />);
    expect(screen.getByText('content a')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'B' }));
    expect(screen.getByText('content b')).toBeInTheDocument();
    unmount();
    render(
      <MemoryRouter initialEntries={['/x?tab=b']}>
        <Tabs tabs={tabs} urlParam="tab" />
      </MemoryRouter>,
    );
    expect(screen.getByText('content b')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'A' }));
    expect(screen.getByText('content a')).toBeInTheDocument();
  });
  it('FilterBar + useUrlFilters', () => {
    function Harness() {
      const [f, set] = useUrlFilters({ q: '', state: '' });
      return (
        <>
          <FilterBar fields={[{ key: 'q', label: 'Search' }, { key: 'state', label: 'State', type: 'select', options: [{ value: 'FAILED', label: 'Failed' }] }]} value={f} onChange={set} />
          <span data-testid="q">{f.q}</span>
        </>
      );
    }
    render(
      <MemoryRouter initialEntries={['/?q=abc']}>
        <Harness />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('q')).toHaveTextContent('abc');
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'zzz' } });
    expect(screen.getByTestId('q')).toHaveTextContent('zzz');
    fireEvent.change(screen.getByLabelText('State'), { target: { value: 'FAILED' } });
    expect(screen.getByLabelText('State')).toHaveValue('FAILED');
  });
  it('Modal / Drawer open, escape closes', () => {
    const onClose = vi.fn();
    const { rerender } = render(<Modal open={false} onClose={onClose} title="T">body</Modal>);
    expect(screen.queryByRole('dialog')).toBeNull();
    rerender(<Drawer open onClose={onClose} title="T">body</Drawer>);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
  });
  it('ConfirmDialog with typedName blocks until typed', () => {
    const onConfirm = vi.fn();
    render(<ConfirmDialog open title="Delete" body="sure?" confirmText="Delete it" typedName="my_table" onConfirm={onConfirm} onCancel={() => {}} />);
    const btn = screen.getByRole('button', { name: 'Delete it' });
    expect(btn).toBeDisabled();
    fireEvent.click(btn);
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('Confirmation name'), { target: { value: 'my_tabl' } });
    expect(btn).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Confirmation name'), { target: { value: 'my_table' } });
    expect(btn).toBeEnabled();
    fireEvent.click(btn);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
  it('ConfirmDialog without typedName is immediately enabled', () => {
    render(<ConfirmDialog open title="Go" confirmText="Yes" onConfirm={() => {}} onCancel={() => {}} />);
    expect(screen.getByRole('button', { name: 'Yes' })).toBeEnabled();
  });
  it('Toast host shows and dismisses', () => {
    _resetToasts();
    render(<ToastHost />);
    act(() => {
      pushToast('saved!', 'success', 0);
    });
    const t = screen.getByText('saved!');
    expect(t).toHaveAttribute('data-kind', 'success');
    fireEvent.click(t);
    expect(screen.queryByText('saved!')).toBeNull();
  });
  it('JsonViewer renders nested values', () => {
    render(<JsonViewer value={{ a: 1, b: ['x', null], c: { d: true } }} />);
    expect(screen.getByText('"x"')).toBeInTheDocument();
    expect(screen.getByText('true')).toBeInTheDocument();
    expect(screen.getByText('{3}')).toBeInTheDocument();
  });
});
