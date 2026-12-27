import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { fetchSlideDeck, type SlideDeck } from '@/api/slideDeck';
import { SlideDeckViewer } from './SlideDeckViewer';

vi.mock('@/api/slideDeck', () => ({ fetchSlideDeck: vi.fn() }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it('plays embedded slide media and leaves video keyboard controls to the player', async () => {
  vi.mocked(fetchSlideDeck).mockResolvedValue({
    slideWidthPx: 960, slideHeightPx: 540, slideCount: 2,
    slides: [
      { number: 1, layout: '', background: null, notes: '', shapes: [
        { kind: 'video', x: 20, y: 20, w: 320, h: 180,
          src: '/curriculum_api/curriculum/uploads/_slide_renders/test/video.mp4',
          poster: '/curriculum_api/curriculum/uploads/_slide_renders/test/poster.png',
          label: 'Lecture clip', rotation: null },
      ] },
      { number: 2, layout: '', background: null, notes: '', shapes: [
        { kind: 'video', x: 20, y: 20, w: 320, h: 180,
          src: '/curriculum_api/curriculum/uploads/_slide_renders/test/second.mp4',
          poster: null, label: 'Second clip', rotation: null },
      ] },
    ],
  } satisfies SlideDeck);
  render(<SlideDeckViewer src="/slides.pptx" title="Lesson" fallback={reason => <p>{reason}</p>} />);
  const video = await screen.findByLabelText('Lecture clip');
  expect(video).toHaveAttribute('controls');
  expect(video).toHaveAttribute('poster', expect.stringContaining('poster.png'));
  fireEvent.keyDown(video, { key: 'ArrowRight' });
  expect(screen.getByText('Slide 1 of 2')).toBeInTheDocument();
  fireEvent.error(video);
  expect(screen.getByRole('alert', { hidden: true })).toHaveTextContent('cannot play in this browser');
  fireEvent.click(screen.getByRole('button', { name: 'Next slide' }));
  expect(screen.getByText('Slide 2 of 2')).toBeInTheDocument();
  expect(screen.getByLabelText('Second clip')).toBeInTheDocument();
  expect(screen.queryByRole('alert', { hidden: true })).not.toBeInTheDocument();
});
