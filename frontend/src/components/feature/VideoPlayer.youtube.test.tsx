import { act, cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { VideoPlayer, parseVideoUrl } from './VideoPlayer';

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

it('reports YouTube playback on its first playing event, and stops on pause or buffering', async () => {
  let stateChange!: (event: { data: number }) => void;
  class Player {
    constructor(_element: HTMLElement | string, options: unknown) {
      stateChange = (options as { events: { onStateChange: typeof stateChange } }).events.onStateChange;
    }
    getDuration = () => 1200;
    getCurrentTime = () => 0;
    isMuted = () => false;
    getVolume = () => 100;
    destroy = () => undefined;
  }
  vi.stubGlobal('YT', { Player, PlayerState: { ENDED: 0, PLAYING: 1, PAUSED: 2 } });
  const playing = vi.fn();
  await act(async () => { render(<VideoPlayer parsed={parseVideoUrl('https://youtu.be/syntheticVideo')}
    title="Synthetic lesson" onPlayingChange={playing} />); });
  act(() => stateChange({ data: 1 }));
  expect(playing).toHaveBeenLastCalledWith(true);
  act(() => stateChange({ data: 2 }));
  expect(playing).toHaveBeenLastCalledWith(false);
  act(() => stateChange({ data: 1 }));
  expect(playing).toHaveBeenLastCalledWith(true);
  act(() => stateChange({ data: 3 }));
  expect(playing).toHaveBeenLastCalledWith(false);
});
