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
  return <ComponentBody component={{ componentId: 'READING-MEDIA', type: 'reading', contentHtml } as JourneyComponent}
    contentKind="reading" parsed={null} title="Reading" onDuration={vi.fn()} onProgress={vi.fn()}
    onPlayingChange={vi.fn()} onEnded={vi.fn()} onUnsupported={vi.fn()} preview />;
}

describe('Embedded reading playback', () => {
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
