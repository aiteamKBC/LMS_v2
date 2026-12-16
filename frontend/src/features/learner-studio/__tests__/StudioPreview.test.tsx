import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import StudioPreviewPage from '../StudioPreviewPage';

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('The public Studio preview must not call a learner API'); }));
  vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
const open = (url = '/learner/studio-preview/read?point=p2&document=core') => render(<MemoryRouter initialEntries={[url]}><Routes><Route path="/learner/studio-preview/*" element={<StudioPreviewPage />} /></Routes></MemoryRouter>);

describe('read-only Studio preview', () => {
  it('shows the source reading and comfort tools; notes and drafts survive navigation without a write', () => {
    const storage = vi.spyOn(Storage.prototype, 'setItem');
    open();
    expect(screen.getByRole('heading', { name: 'Investment and the programme environment' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Try dyslexia-friendly spacing' }));
    expect(screen.getByLabelText('Page colour')).toHaveValue('cream');
    expect(screen.getByLabelText('Line spacing')).toHaveValue('2.1');
    fireEvent.click(screen.getByLabelText('Focus on the current paragraph'));
    expect(screen.getByRole('button', { name: 'Next paragraph' })).toBeVisible();
    fireEvent.change(screen.getByLabelText('My note'), { target: { value: 'A synthetic insight.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add note to preview' }));
    expect(screen.getByText('A synthetic insight.')).toBeVisible();
    fireEvent.change(screen.getByLabelText('Choose your reading'), { target: { value: 'extended' } });
    expect(screen.queryByText('A synthetic insight.')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Choose your reading'), { target: { value: 'core' } });
    expect(screen.getByText('A synthetic insight.')).toBeVisible();
    expect(screen.getByLabelText('Page colour')).toHaveValue('cream');
    fireEvent.click(screen.getByRole('button', { name: 'Return to the module' }));
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('The First Horizon');
    fireEvent.click(screen.getAllByRole('button', { name: 'Open reading room' })[1]);
    expect(screen.getByText('A synthetic insight.')).toBeVisible();
    expect(fetch).not.toHaveBeenCalled();
    expect(storage).not.toHaveBeenCalled();
  });
  it('isolates a fresh preview and rejects an unknown source rather than showing another document', () => {
    open('/learner/studio-preview/read?point=p999&document=core');
    expect(screen.getByRole('heading', { name: 'Reading unavailable' })).toBeVisible();
    expect(fetch).not.toHaveBeenCalled();
  });
  it('offers original PDF and clear speech-unavailable feedback', () => {
    vi.stubGlobal('speechSynthesis', undefined);
    open();
    fireEvent.click(screen.getByRole('button', { name: 'Read aloud' }));
    expect(screen.getByRole('alert')).toHaveTextContent('not available in this browser');
    fireEvent.click(screen.getByRole('button', { name: 'Original PDF' }));
    expect(screen.getByTitle('Original source PDF')).toHaveAttribute('src', expect.stringContaining('https://kentbusinesscollege.com/'));
    expect(screen.getByRole('button', { name: 'Read aloud' })).toBeDisabled();
    expect(fetch).not.toHaveBeenCalled();
  });
  it('exposes the three learning ideas and labelled media without starting external media automatically', () => {
    const { container } = open('/learner/studio-preview');
    const nav = screen.getByRole('navigation', { name: "This week's learning" });
    expect(within(nav).getByRole('link', { name: /Follow the investment promise/ })).toHaveAttribute('href', '#studio-point-2');
    expect(screen.getAllByRole('button', { name: 'Open reading room' })).toHaveLength(3);
    expect(container.querySelector('iframe')).toBeNull();
    expect(screen.getByText('No learner record connected')).toBeVisible();
    expect(fetch).not.toHaveBeenCalled();
  });
});
