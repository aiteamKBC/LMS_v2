import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { JourneyComponent } from '@/utils/learnerJourney';
import { ComponentBody } from './page';

vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: null } }) }));
vi.mock('@/components/feature/SlideDeckViewer', () => ({
  SlideDeckViewer: ({ title, onReady }: { title: string; onReady?: () => void }) =>
    <div role="region" aria-label={title}><button onClick={onReady}>Finish loading slides</button></div>,
}));

const primary = { url: '/curriculum_api/curriculum/uploads/slides.pptx', fileName: 'Lesson.pptx', size: 128,
  contentType: 'application/vnd.openxmlformats-officedocument.presentationml.presentation' };
const deck: JourneyComponent = {
  componentId: 'DECK', type: 'powerpoint', title: 'Assigned slides', expectedOtjh: 1,
  resourceUrl: primary.url, fileName: primary.fileName, downloadAllowed: true,
};
const show = (singleSlideDownload = false, component = deck, onContentReady = vi.fn()) => render(
  <ComponentBody component={component} contentKind="slides" parsed={null} title="Assigned slides"
    singleSlideDownload={singleSlideDownload} onContentReady={onContentReady}
    onDuration={vi.fn()} onProgress={vi.fn()} onPlayingChange={vi.fn()} onEnded={vi.fn()} onUnsupported={vi.fn()} />,
);

beforeEach(() => vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('Unexpected network request')))));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('offers one primary download in Studio and preserves the viewer readiness callback', () => {
  const ready = vi.fn();
  show(true, deck, ready);
  const download = screen.getByRole('link', { name: 'Download deck' });
  expect(download).toHaveAttribute('href', deck.resourceUrl);
  expect(download).toHaveAttribute('download', 'Lesson.pptx');
  expect(screen.queryByRole('link', { name: 'Download file' })).not.toBeInTheDocument();
  expect(screen.queryByText('Save a copy to read it outside the platform.')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Finish loading slides' }));
  expect(ready).toHaveBeenCalledOnce();
});

it('preserves the existing Tab View download presentation by default', () => {
  show();
  expect(screen.getByRole('link', { name: 'Download deck' })).toHaveAttribute('href', deck.resourceUrl);
  expect(screen.getByRole('link', { name: 'Download file' })).toHaveAttribute('href', deck.resourceUrl);
});

it('keeps distinct attachments while removing only the repeated primary download', () => {
  const extra = { ...primary, url: '/curriculum_api/curriculum/uploads/appendix.pptx', fileName: 'Appendix.pptx' };
  show(true, { ...deck, files: [primary, extra] });
  expect(screen.getByRole('link', { name: 'Download deck' })).toHaveAttribute('href', deck.resourceUrl);
  expect(screen.getAllByRole('link', { name: 'Download file' }).map(link => link.getAttribute('href'))).toEqual([extra.url]);
});

it('does not invent a download when the primary resource is missing', () => {
  show(true, { ...deck, resourceUrl: null });
  expect(screen.queryByRole('link', { name: /Download/ })).not.toBeInTheDocument();
});

it('keeps the author permission gate on the header download', () => {
  show(true, { ...deck, downloadAllowed: false });
  expect(screen.queryByRole('link', { name: 'Download deck' })).not.toBeInTheDocument();
});
