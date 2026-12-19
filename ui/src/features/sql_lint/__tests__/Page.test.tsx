import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const post = vi.fn();
vi.mock('../../../shell/api', () => ({ api: { post: (...args: unknown[]) => post(...args) } }));

import Page from '../Page';

describe('sql_lint Page', () => {
  it('validates pasted SQL and shows the diagnostic and reads', async () => {
    post.mockResolvedValue({
      diagnostics: [{ idx: 0, severity: 'warning', message: 'DROP removes the object and its data', line: 1, col: 1 }],
      io: [{ idx: 0, reads: ['tpch.tiny.nation'], writes: null }],
    });
    render(<Page />);
    fireEvent.change(screen.getByLabelText('SQL statements'), { target: { value: 'drop table x' } });
    fireEvent.click(screen.getByRole('button', { name: 'Validate' }));
    await waitFor(() => expect(screen.getByText(/DROP removes the object/)).toBeInTheDocument());
    expect(screen.getByText('tpch.tiny.nation')).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith('/sql_lint/check', { statements: ['drop table x'], catalog: undefined, schema: undefined });
  });
});
