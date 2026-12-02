import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { SharedQuizPicker } from './SharedQuizPicker';

HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('links the existing identity without creating a definition', async () => {
  const onSelect = vi.fn().mockResolvedValue(undefined);
  const onClose = vi.fn();
  const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ results: [{ id: 42, title: 'Shared quiz' }] }) });
  vi.stubGlobal('fetch', fetcher);
  render(<SharedQuizPicker onSelect={onSelect} onClose={onClose} />);
  await screen.findByRole('option', { name: 'Shared quiz' });
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '42' } });
  fireEvent.click(screen.getByRole('button', { name: 'Link quiz' }));
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  expect(onSelect).toHaveBeenCalledWith(42);
  expect(fetcher).toHaveBeenCalledOnce();
});

it('keeps the selection when linking fails', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ results: [{ id: 42, title: 'Shared quiz' }] }) }));
  const onClose = vi.fn();
  render(<SharedQuizPicker onSelect={vi.fn().mockRejectedValue(new Error('Course changed. Reload it.'))} onClose={onClose} />);
  await screen.findByRole('option', { name: 'Shared quiz' });
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '42' } });
  fireEvent.click(screen.getByRole('button', { name: 'Link quiz' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Course changed');
  expect(screen.getByRole('combobox')).toHaveValue('42');
  expect(onClose).not.toHaveBeenCalled();
});
