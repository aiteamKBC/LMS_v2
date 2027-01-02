import { accountReadingStorageKey } from './useReadingPreferences';
import { AuthContext, type RbacContextValue } from '@/hooks/useAuth.helpers';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JourneyComponent } from '@/utils/learnerJourney';
import { ComponentBody } from './page';

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('Unexpected network request'))));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const media = [
  { name: 'iframe', selector: 'iframe', html: '<iframe title="Training clip" src="https://www.youtube.com/embed/training-clip" allowfullscreen></iframe>' },
  { name: 'video', selector: 'video', html: '<video controls src="https://media.example.test/training.mp4"></video>' },
  { name: 'video with a nested source', selector: 'video', html: '<video controls preload="metadata"><source src="https://media.example.test/training.mp4" type="video/mp4"></video>' },
] as const;

function reading(contentHtml: string) {
  const auth = { auth: { account: { id: 42, role: 'learner', subjectType: 'learner', subjectId: 42 } } } as RbacContextValue;
  return <AuthContext.Provider value={auth}><ComponentBody component={{ componentId: 'READING-MEDIA', type: 'reading', contentHtml } as JourneyComponent}
    contentKind="reading" parsed={null} title="Reading" onDuration={vi.fn()} onProgress={vi.fn()}
    onPlayingChange={vi.fn()} onEnded={vi.fn()} onUnsupported={vi.fn()} preview /></AuthContext.Provider>;
}

function selectContents(element: Element) {
  const range = document.createRange();
  range.selectNodeContents(element);
  const selection = window.getSelection()!;
  selection.removeAllRanges();
  selection.addRange(range);
}

describe('Embedded reading playback', () => {
  it.each(media)('preserves the $name player while adding, saving and clearing text highlights', ({ selector, html }) => {
    const content = `<p>Watch the training clip.</p>${html}`;
    const view = render(reading(content));
    const original = view.container.querySelector(selector)!;
    if (original instanceof HTMLVideoElement) original.currentTime = 42;

    selectContents(screen.getByText('Watch the training clip.'));
    fireEvent.click(screen.getByRole('button', { name: 'Highlight selection' }));
    expect(view.container.querySelector('mark[data-learner-highlight]')).not.toBeNull();
    expect(view.container.querySelector(selector)).toBe(original);

    fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
    expect(localStorage.getItem(accountReadingStorageKey(42, 'READING-MEDIA', 'document'))).toContain('data-learner-highlight');
    expect(view.container.querySelector(selector)).toBe(original);

    selectContents(view.container.querySelector('mark[data-learner-highlight]')!);
    fireEvent.click(screen.getByRole('button', { name: 'Clear selected highlight' }));
    expect(view.container.querySelector('mark[data-learner-highlight]')).toBeNull();
    expect(view.container.querySelector(selector)).toBe(original);
    expect(original.isConnected).toBe(true);
    if (original instanceof HTMLVideoElement) expect(original.currentTime).toBe(42);
    expect(fetch).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
    view.unmount();
    const reopened = render(reading(content));
    expect(reopened.container.querySelector('mark[data-learner-highlight]')).toBeNull();
    expect(reopened.container.querySelector(selector)).not.toBeNull();
  });

  it('preserves all players and page boundaries when highlighting multiple reading pages', () => {
    const content = `<p>First page. ${'Training notes. '.repeat(200)}</p>${media[0].html}<p>Second page. ${'Further notes. '.repeat(200)}</p>${media[2].html}`;
    const view = render(reading(content));
    const originalFrame = view.container.querySelector('iframe')!;
    const originalVideo = view.container.querySelector('video')!;
    originalVideo.currentTime = 42;

    selectContents(screen.getByText(/^First page\./));
    fireEvent.click(screen.getByRole('button', { name: 'Highlight selection' }));
    expect(screen.getByText('Page 1 of 2')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    selectContents(screen.getByText(/^Second page\./));
    fireEvent.click(screen.getByRole('button', { name: 'Highlight selection' }));
    expect(screen.getByText('Page 2 of 2')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
    view.rerender(reading(content));

    expect(view.container.querySelector('iframe')).toBe(originalFrame);
    expect(view.container.querySelector('video')).toBe(originalVideo);
    expect(originalVideo.currentTime).toBe(42);
    expect(view.container.querySelectorAll('mark[data-learner-highlight]')).toHaveLength(2);

    view.unmount();
    const reopened = render(reading(content));
    expect(reopened.container.querySelectorAll('mark[data-learner-highlight]')).toHaveLength(2);
    expect(screen.getByText('Page 1 of 2')).toBeVisible();
    expect(reopened.container.querySelectorAll('iframe,video')).toHaveLength(2);
  });

  it.each(media)('keeps the same $name player when the activity timer rerenders its parent', ({ selector, html }) => {
    const content = `<p>Watch the training clip.</p>${html}`;
    const view = render(reading(content));
    const original = view.container.querySelector(selector)!;
    expect(original).not.toBeNull();
    if (original instanceof HTMLVideoElement) original.currentTime = 42;

    for (let tick = 0; tick < 5; tick += 1) view.rerender(reading(content));

    expect(view.container.querySelector(selector)).toBe(original);
    expect(original.isConnected).toBe(true);
    if (original instanceof HTMLVideoElement) expect(original.currentTime).toBe(42);
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each(media)('keeps the $name player when reading preferences change', ({ selector, html }) => {
    const view = render(reading(`<p>Watch the training clip.</p>${html}`));
    const original = view.container.querySelector(selector)!;
    expect(original).not.toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Increase text size' }));
    fireEvent.change(screen.getByLabelText('Reading colour mode'), { target: { value: 'cream' } });

    expect(view.container.querySelector(selector)).toBe(original);
    expect(original.isConnected).toBe(true);
  });

  it('preserves players on every reading page when navigating and rerendering', () => {
    const content = `<p>${'Training notes. '.repeat(400)}</p>${media[0].html}<p>${'Further notes. '.repeat(400)}</p>${media[2].html}`;
    const view = render(reading(content));
    const originalFrame = view.container.querySelector('iframe')!;
    const originalVideo = view.container.querySelector('video')!;
    expect(originalFrame).not.toBeNull();
    expect(originalVideo).not.toBeNull();
    expect(screen.getByRole('navigation', { name: 'Reading pages' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    view.rerender(reading(content));
    fireEvent.click(screen.getByRole('button', { name: 'Previous page' }));

    expect(view.container.querySelector('iframe')).toBe(originalFrame);
    expect(view.container.querySelector('video')).toBe(originalVideo);
  });
});

vi.mock('@/hooks/useAuth.helpers', async importOriginal => ({
  ...await importOriginal<typeof import('@/hooks/useAuth.helpers')>(),
  AuthContext: (await import('react')).createContext({ auth: { account: { id: 501, role: 'learner', subjectType: 'learner', subjectId: 42 } } }),
}));
