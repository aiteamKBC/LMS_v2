import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ReferencePoster } from './ReferencePoster';

const mocks = vi.hoisted(() => ({ account: 501, preview: vi.fn(), peek: vi.fn() }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { id: mocks.account } } }) }));
vi.mock('../home/posterPreview', () => ({ posterPreview: mocks.preview, peekPosterPreview: mocks.peek }));
const poster = { componentId: 'POSTER', title: 'Weekly cover', url: '/poster.pdf', version: null };
beforeEach(() => { mocks.account = 501; mocks.peek.mockReset(); mocks.preview.mockReset().mockResolvedValue('data:image/png;base64,Y292ZXI='); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('starts the hero preview without waiting for intersection and keeps the full poster link', async () => {
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} });
  render(<ReferencePoster poster={poster} weekNumber={4} />);
  expect(mocks.preview).toHaveBeenCalledExactlyOnceWith('501:POSTER', poster.url, null);
  expect(await screen.findByRole('img')).toHaveAttribute('src', 'data:image/png;base64,Y292ZXI=');
  fireEvent.click(screen.getByRole('button', { name: 'View poster' }));
  expect(screen.getByRole('link', { name: 'Open original poster' })).toHaveAttribute('href', poster.url);
});

it('shows a cached cover on the first render without a loading placeholder', async () => {
  mocks.peek.mockReturnValue('data:image/png;base64,Y292ZXI=');
  render(<ReferencePoster poster={poster} weekNumber={4} />);
  expect(screen.getByRole('img')).toBeVisible();
  expect(screen.queryByText(/Loading weekly poster/)).toBeNull();
  await act(async () => {});
});

it('never flashes a previous document/account image and ignores late responses', async () => {
  let resolve!: (value: string) => void;
  mocks.preview.mockReturnValueOnce(new Promise<string>(done => { resolve = done; }));
  const view = render(<ReferencePoster poster={poster} weekNumber={4} />);
  mocks.account = 502;
  mocks.preview.mockRejectedValueOnce(new Error('unavailable'));
  view.rerender(<ReferencePoster poster={{ ...poster, url: '/new.pdf' }} weekNumber={5} />);
  expect(screen.queryByRole('img')).toBeNull();
  await act(async () => resolve('data:image/png;base64,b2xk'));
  expect(screen.queryByRole('img')).toBeNull();
  expect(await screen.findByText(/Poster preview is unavailable/)).toBeVisible();
  expect(mocks.preview).toHaveBeenLastCalledWith('502:POSTER', '/new.pdf', null);
});
