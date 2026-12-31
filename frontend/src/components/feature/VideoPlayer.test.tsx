import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { VideoPlayer, parseVideoUrl } from './VideoPlayer';
import { EMBED_HANDSHAKE_TIMEOUT_MS, useEmbeddedVideoPlayback } from './embeddedVideoPlayback';

afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); });

const BUNNY = 'https://iframe.mediadelivery.net/embed/123/0b7f6c2e-1d2a-4f8e-9c3b-5a6d7e8f9a0b?autoplay=false';

function mount(url: string) {
  const callbacks = { onPlayingChange: vi.fn(), onUnsupported: vi.fn(), onEnded: vi.fn(), onDuration: vi.fn() };
  render(<VideoPlayer parsed={parseVideoUrl(url)} title="Lecture" {...callbacks} />);
  const frame = screen.getByTitle('Lecture') as HTMLIFrameElement;
  const posted = vi.spyOn(frame.contentWindow!, 'postMessage');
  const emit = (data: unknown, options: { origin?: string; source?: Window | null } = {}) => act(() => {
    window.dispatchEvent(new MessageEvent('message', {
      data: JSON.stringify(data),
      origin: options.origin ?? new URL(parseVideoUrl(url).src).origin,
      source: options.source === undefined ? frame.contentWindow : options.source,
    }));
  });
  return { ...callbacks, frame, posted, emit };
}

const playerJs = (event: string, value?: unknown) => ({ context: 'player.js', version: '0.0.11', event, value });

function pausedRequest(view: ReturnType<typeof mount>): string {
  const requests = view.posted.mock.calls.map(([message]) => JSON.parse(String(message)) as { method?: string; listener?: string });
  const request = requests.reverse().find(message => message.method === 'getPaused');
  expect(request).toBeDefined();
  expect(typeof request?.listener).toBe('string');
  if (!request?.listener) throw new Error('Missing playback-state query');
  return request.listener;
}

it('probes an already loaded Bunny iframe when installing the listener and cleans up playback', () => {
  const frame = document.createElement('iframe');
  document.body.appendChild(frame);
  try {
    if (!frame.contentWindow) throw new Error('Frame window unavailable');
    const posted = vi.spyOn(frame.contentWindow, 'postMessage');
    const onPlayingChange = vi.fn();
    const ref = { current: frame };
    const hook = renderHook(() => useEmbeddedVideoPlayback(ref, BUNNY, true, { onPlayingChange }));
    const command = JSON.parse(String(posted.mock.calls[0][0])) as { method: string; listener: string };
    expect(command.method).toBe('getPaused');
    act(() => window.dispatchEvent(new MessageEvent('message', { source: frame.contentWindow,
      origin: new URL(BUNNY).origin, data: JSON.stringify({ ...playerJs('getPaused', false), listener: command.listener }) })));
    expect(onPlayingChange).toHaveBeenLastCalledWith(true);
    hook.unmount();
    expect(onPlayingChange).toHaveBeenLastCalledWith(false);
  } finally {
    frame.remove();
  }
});

it('recovers Bunny playback that began before the ready subscription, without seeking', () => {
  const view = mount(BUNNY);
  view.emit(playerJs('ready'));
  view.emit({ ...playerJs('getPaused', false), listener: pausedRequest(view) });
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(true);
  view.emit(playerJs('pause'));
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(false);
});

it('checks actual playback after time updates without treating a seek as watched time', () => {
  const view = mount(BUNNY);
  view.emit(playerJs('ready'));
  view.emit({ ...playerJs('getPaused', true), listener: pausedRequest(view) });
  view.posted.mockClear();
  view.emit(playerJs('timeupdate', { seconds: 240, duration: 536 }));
  view.emit({ ...playerJs('getPaused', true), listener: pausedRequest(view) });
  expect(view.onPlayingChange).not.toHaveBeenCalledWith(true);
  view.posted.mockClear();
  view.emit(playerJs('timeupdate', { seconds: 241, duration: 536 }));
  view.emit({ ...playerJs('getPaused', false), listener: pausedRequest(view) });
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(true);
});

it('does not let a delayed state query restart Bunny after a pause or buffering event', () => {
  const view = mount(BUNNY);
  view.emit(playerJs('ready'));
  const listener = pausedRequest(view);
  view.emit(playerJs('play'));
  view.emit(playerJs('pause'));
  view.emit({ ...playerJs('getPaused', false), listener });
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(false);
  view.emit(playerJs('timeupdate', { seconds: 10, duration: 536 }));
  const whilePaused = pausedRequest(view);
  view.emit(playerJs('bufferstart'));
  view.emit({ ...playerJs('getPaused', false), listener: whilePaused });
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(false);
});

it('keeps mute and volume gates when recovering initial Bunny playback', () => {
  const view = mount(BUNNY);
  view.emit(playerJs('ready'));
  view.emit(playerJs('getMuted', true));
  view.emit({ ...playerJs('getPaused', false), listener: pausedRequest(view) });
  expect(view.onPlayingChange).not.toHaveBeenCalledWith(true);
  view.emit(playerJs('getVolume', 0));
  view.emit(playerJs('getMuted', false));
  expect(view.onPlayingChange).not.toHaveBeenCalledWith(true);
  view.emit(playerJs('getVolume', 60));
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(true);
});

it('accepts playback-state replies only from the current iframe, origin and query', () => {
  const view = mount(BUNNY);
  view.emit(playerJs('ready'));
  const reply = { ...playerJs('getPaused', false), listener: pausedRequest(view) };
  view.emit(reply, { origin: 'https://evil.example' });
  view.emit(reply, { source: window });
  view.emit({ ...reply, listener: 'another-query' });
  expect(view.onPlayingChange).not.toHaveBeenCalledWith(true);
  view.emit(reply);
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(true);
});

it('links the activity timer to Bunny playback over player.js', () => {
  const view = mount(BUNNY);
  view.emit(playerJs('ready'));
  const subscribed = view.posted.mock.calls.map(([message]) => JSON.parse(String(message)));
  expect(subscribed).toEqual(expect.arrayContaining([
    expect.objectContaining({ context: 'player.js', method: 'addEventListener', value: 'play' }),
    expect.objectContaining({ context: 'player.js', method: 'addEventListener', value: 'pause' }),
  ]));
  expect(view.posted.mock.calls[0][1]).toBe('https://iframe.mediadelivery.net');

  view.emit(playerJs('play'));
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(true);
  view.emit(playerJs('timeupdate', { seconds: 12, duration: 536 }));
  expect(view.onDuration).toHaveBeenCalledWith(536);
  view.emit(playerJs('pause'));
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(false);
  view.emit(playerJs('play'));
  view.emit(playerJs('ended'));
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(false);
  expect(view.onEnded).toHaveBeenCalledTimes(1);
  expect(view.onUnsupported).not.toHaveBeenCalled();
});

it('does not count muted embedded playback', () => {
  const view = mount(BUNNY);
  view.emit(playerJs('ready'));
  view.emit(playerJs('play'));
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(true);
  view.emit(playerJs('getMuted', true));
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(false);
  view.emit(playerJs('getMuted', false));
  view.emit(playerJs('getVolume', 0));
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(false);
  view.emit(playerJs('getVolume', 60));
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(true);
});

it('ignores playback messages from another origin or window', () => {
  const view = mount(BUNNY);
  view.emit(playerJs('play'), { origin: 'https://evil.example' });
  view.emit(playerJs('play'), { source: window });
  expect(view.onPlayingChange).not.toHaveBeenCalledWith(true);
});

it('stops counting when the player unmounts mid-playback', () => {
  const view = mount(BUNNY);
  view.emit(playerJs('play'));
  cleanup();
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(false);
});

it('links Vimeo playback through the Vimeo player API', () => {
  const view = mount('https://vimeo.com/76979871');
  fireEvent.load(view.frame);
  expect(JSON.parse(String(view.posted.mock.calls[0][0]))).toEqual({ method: 'ping' });
  view.emit({ method: 'ping' });
  expect(view.posted.mock.calls.map(([message]) => JSON.parse(String(message))))
    .toEqual(expect.arrayContaining([{ method: 'addEventListener', value: 'play' }]));
  view.emit({ event: 'play', data: { seconds: 0 } });
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(true);
  view.emit({ event: 'bufferstart' });
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(false);
  view.emit({ event: 'bufferend' });
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(true);
  view.emit({ event: 'volumechange', data: { volume: 0 } });
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(false);
  view.emit({ event: 'volumechange', data: { volume: 0.5 } });
  view.emit({ event: 'pause', data: {} });
  expect(view.onPlayingChange).toHaveBeenLastCalledWith(false);
  expect(view.onUnsupported).not.toHaveBeenCalled();
});

it('reports an embed that never answers as unable to report playback', () => {
  vi.useFakeTimers();
  const view = mount('https://videos.example.com/player/42');
  act(() => { vi.advanceTimersByTime(EMBED_HANDSHAKE_TIMEOUT_MS - 1); });
  expect(view.onUnsupported).not.toHaveBeenCalled();
  act(() => { vi.advanceTimersByTime(1); });
  expect(view.onUnsupported).toHaveBeenCalledTimes(1);
  expect(view.onPlayingChange).not.toHaveBeenCalledWith(true);
});
