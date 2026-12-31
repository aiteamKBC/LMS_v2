import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DataPanel, Pager, StatusBadge } from './AdminPage';

afterEach(cleanup);

describe('admin page presentation helpers', () => {
  it('keeps the error retry action available', () => {
    const retry = vi.fn();
    render(<DataPanel loading={false} error="Example error" onRetry={retry}><p>Content</p></DataPanel>);
    expect(screen.getByText('Example error')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(retry).toHaveBeenCalledOnce();
    expect(screen.queryByText('Content')).not.toBeInTheDocument();
  });

  it('retains status labels and pagination behaviour', () => {
    const onPage = vi.fn();
    render(<><StatusBadge status="suspended" tone="bad" /><Pager page={2} pageSize={10} count={25} onPage={onPage} /></>);
    expect(screen.getByText('suspended')).toBeVisible();
    expect(screen.getByText('Showing 11–20 of 25')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Previous' }));
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(onPage.mock.calls).toEqual([[1], [3]]);
  });
});
