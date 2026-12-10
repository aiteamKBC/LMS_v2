import { afterEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { AppIcon } from '@/components/feature/AppIcon';
import { ToastProvider, useToast } from '@/hooks/useToast';
import { ToastContainer } from '../ToastContainer';

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

function Trigger({ onClick }: { onClick?: () => void }) {
  const { success } = useToast();
  return <button type="button" onClick={() => (onClick
    ? success('Tutor created', 'Saved.', { action: { label: 'Open Accounts', onClick } })
    : success('Tutor created', 'Saved.'))}>fire</button>;
}

function mount(onClick?: () => void) {
  vi.stubGlobal('AppIcon', AppIcon);
  render(<ToastProvider><Trigger onClick={onClick} /><ToastContainer /></ToastProvider>);
  fireEvent.click(screen.getByRole('button', { name: 'fire' }));
}

it('runs the action and closes the toast when its button is pressed', () => {
  const onClick = vi.fn();
  mount(onClick);
  fireEvent.click(screen.getByRole('button', { name: 'Open Accounts' }));
  expect(onClick).toHaveBeenCalledTimes(1);
  expect(screen.queryByText('Tutor created')).not.toBeInTheDocument();
});

it('keeps a toast with an action up longer than a plain one', () => {
  vi.useFakeTimers();
  mount(vi.fn());
  act(() => { vi.advanceTimersByTime(5000); });
  expect(screen.getByText('Tutor created')).toBeInTheDocument();
  act(() => { vi.advanceTimersByTime(3500); });
  expect(screen.queryByText('Tutor created')).not.toBeInTheDocument();
});

it('shows no button for a plain toast', () => {
  mount();
  expect(screen.getByText('Tutor created')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Open Accounts' })).not.toBeInTheDocument();
});
