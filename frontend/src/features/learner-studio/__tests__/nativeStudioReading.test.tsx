import { cleanup, fireEvent, render, screen, within, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { StudioContext } from '../studioContext';
import { ComponentBody } from '@/pages/learner/video-watch/page';
import type { JourneyComponent } from '@/utils/learnerJourney';
import { DEFAULT_READING_PREFERENCES } from '@/pages/learner/video-watch/readingAccessibility';

beforeEach(() => { localStorage.clear(); vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Preview must not make an account/progress request'); })); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const openTools = () => fireEvent.click(screen.getByLabelText('Reading tools'));
const reading = (overrides: Partial<JourneyComponent> = {}) => <StudioContext.Provider value={{ enabled: true, preview: true, accountId: null }}><ComponentBody
  component={{ componentId: 'STUDIO-READ', title: 'Synthetic reading', type: 'reading', contentHtml: '<p>First source paragraph.</p><p>Second source paragraph.</p><video controls src="https://example.test/source.mp4"></video>', ...overrides } as JourneyComponent}
  contentKind="reading" parsed={null} title="Synthetic reading" preview onDuration={vi.fn()} onProgress={vi.fn()} onPlayingChange={vi.fn()} onEnded={vi.fn()} onUnsupported={vi.fn()} /></StudioContext.Provider>;

describe('Studio tools in the native content renderer', () => {
  it('resets the device reading surface when the signed-in owner changes', () => {
    const content = <ComponentBody component={{ componentId: 'OWNER-READ', type: 'reading', contentHtml: '<p>Shared source.</p>' } as JourneyComponent}
      contentKind="reading" parsed={null} title="Reading" onDuration={vi.fn()} onProgress={vi.fn()} onPlayingChange={vi.fn()} onEnded={vi.fn()} onUnsupported={vi.fn()} />;
    const view = render(<StudioContext.Provider value={{ enabled: true, preview: true, accountId: 7 }}>{content}</StudioContext.Provider>);
    openTools();
    fireEvent.change(screen.getByRole('slider', { name: 'Text size' }), { target: { value: '28' } });
    fireEvent.change(screen.getByLabelText('My note'), { target: { value: 'First owner draft.' } });
    view.rerender(<StudioContext.Provider value={{ enabled: true, preview: true, accountId: 8 }}>{content}</StudioContext.Provider>);
    openTools();
    expect(screen.getByRole('slider', { name: 'Text size' })).toHaveValue(String(DEFAULT_READING_PREFERENCES.fontSize));
    expect(screen.getByLabelText('My note')).toHaveValue('');
    expect(fetch).not.toHaveBeenCalled();
  });
  it('focuses paragraphs and changes comfort settings without replacing or rewinding a player', async () => {
    const { container } = render(reading());
    const video = container.querySelector('video')!; video.currentTime = 42;
    expect(screen.getByLabelText('Reading tools').closest('details')).not.toHaveAttribute('open');
    expect(screen.getByRole('button', { name: 'Try dyslexia-friendly spacing' })).not.toBeVisible();
    openTools();
    fireEvent.click(screen.getByLabelText('Focus on the current paragraph'));
    const focus = await screen.findByRole('region', { name: 'Reading text' });
    expect(within(screen.getByRole('region', { name: 'Current paragraph focus' })).getByText('First source paragraph.')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Next paragraph' }));
    expect(within(screen.getByRole('region', { name: 'Current paragraph focus' })).getByText('Second source paragraph.')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Try dyslexia-friendly spacing' }));
    expect(focus).toHaveStyle({ backgroundColor: '#fff7dc', lineHeight: '2.1' });
    expect(container.querySelector('video')).toBe(video);
    expect(video.currentTime).toBe(42);
    openTools();
    expect(screen.getByLabelText('Reading tools').closest('details')).not.toHaveAttribute('open');
    expect(screen.getByRole('button', { name: 'Try dyslexia-friendly spacing' })).not.toBeVisible();
    expect(container.querySelector('video')).toBe(video);
    expect(video.currentTime).toBe(42);
    expect(fetch).not.toHaveBeenCalled();
  });
  it('keeps preview notes separate from reflection submission and makes no storage/account write', async () => {
    const storage = vi.spyOn(Storage.prototype, 'setItem');
    render(reading());
    openTools();
    fireEvent.change(screen.getByLabelText('My note'), { target: { value: 'Private preview insight.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add note' }));
    expect(screen.getByText('Private preview insight.')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Save notebook' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Highlights saved' }));
    expect(fetch).not.toHaveBeenCalled(); expect(storage).not.toHaveBeenCalled();
  });
  it('uses the chosen speech rate and prevents narration and authored audio playing together', async () => {
    const speak = vi.fn(), cancel = vi.fn();
    vi.stubGlobal('speechSynthesis', { speak, cancel, getVoices: () => [] });
    vi.stubGlobal('SpeechSynthesisUtterance', class { text: string; rate = 1; constructor(text: string) { this.text = text; } });
    const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined);
    const view = render(reading({ audioUrl: 'https://example.test/approved-reading.mp3' }));
    openTools();
    fireEvent.change(screen.getByLabelText('Speed'), { target: { value: '1.2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Read aloud' }));
    await waitFor(() => expect(speak).toHaveBeenCalledOnce());
    expect(speak.mock.calls[0][0].rate).toBe(1.2);
    expect(pause).toHaveBeenCalledOnce();
    fireEvent.play(view.container.querySelector('audio')!);
    expect(cancel).toHaveBeenCalledOnce();
    expect(screen.getByRole('button', { name: 'Read aloud' })).toBeVisible();
    expect(fetch).not.toHaveBeenCalled();
  });
  it('saves the account notebook even when device highlight storage is blocked and reports partial success', async () => {
    vi.stubGlobal('crypto', { randomUUID: () => 'note-1', subtle: { digest: async () => new Uint8Array(32).buffer } });
    const fetcher = vi.fn(async (_url, init?: RequestInit) => new Response(JSON.stringify({ ownerId: 7, documentVersion: '0'.repeat(64), csrfToken: 'synthetic',
      revision: init?.method ? 1 : 0, preferences: null, notes: init?.body ? JSON.parse(String(init.body)).notes : [], previousVersions: [] })));
    vi.stubGlobal('fetch', fetcher);
    render(<StudioContext.Provider value={{ enabled: true, preview: false, accountId: 7 }}><ComponentBody component={{ componentId: 'PRIVATE-READ', title: 'Reading', type: 'reading', contentHtml: '<p>Private source.</p>' } as JourneyComponent}
      contentKind="reading" parsed={null} title="Reading" onDuration={vi.fn()} onProgress={vi.fn()} onPlayingChange={vi.fn()} onEnded={vi.fn()} onUnsupported={vi.fn()} /></StudioContext.Provider>);
    openTools();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save notebook' })).toBeEnabled());
    fireEvent.change(screen.getByLabelText('My note'), { target: { value: 'Keep this account note.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add note' }));
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('Device storage blocked'); });
    fireEvent.click(screen.getByRole('button', { name: 'Save notebook' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('saved to your account, but highlights could not be saved');
    expect(fetcher.mock.calls.filter(call => call[1]?.method === 'PUT')).toHaveLength(1);
    expect(screen.getByText('Keep this account note.')).toBeVisible();
  });
});
