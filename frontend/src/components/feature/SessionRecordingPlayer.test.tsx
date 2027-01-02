import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { loadRecordingWatch, recordRecordingWatch } from '@/api/sessionResults';
import { SessionRecordingPlayer } from './SessionRecordingPlayer';

vi.mock('./RecordingInsights', () => ({ RecordingInsights: () => null }));
vi.mock('@/api/sessionResults', async original => ({
  ...await original<typeof import('@/api/sessionResults')>(),
  loadRecordingWatch: vi.fn(), recordRecordingWatch: vi.fn(),
}));

const sourceUrl = 'https://iframe.mediadelivery.net/embed/123/00000000-0000-0000-0000-000000000001';
let clock = 0;
let saved = 0;
beforeEach(() => {
  vi.clearAllMocks(); clock = 0; saved = 0;
  vi.spyOn(performance, 'now').mockImplementation(() => clock);
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected live request'); }));
  vi.mocked(loadRecordingWatch).mockResolvedValue({ watchedSeconds: 0, durationSeconds: 600, csrfToken: 'synthetic-token' });
  vi.mocked(recordRecordingWatch).mockImplementation(async (_series, _file, _learner, report) => {
    saved += report.watchedSeconds;
    return { watchedSeconds: saved, durationSeconds: 600 };
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

async function embedded(trackWatch = true) {
  const onWatchTimeChange = vi.fn();
  await act(async () => { render(<SessionRecordingPlayer seriesId="S1"
    file={{ id: 'R1', type: 'recording', state: 'ready', playbackProvider: 'bunny' }}
    transcripts={[]} learner={{ kind: 'commercial', id: '7' }} label="Recording" sourceUrl={sourceUrl}
    trackWatch={trackWatch} onWatchTimeChange={onWatchTimeChange} />); });
  const frame = screen.getByTitle('Recording') as HTMLIFrameElement;
  const emit = (event: string, value?: unknown, origin = new URL(sourceUrl).origin) => act(() => {
    window.dispatchEvent(new MessageEvent('message', { origin, source: frame.contentWindow,
      data: { context: 'player.js', event, value } }));
  });
  const sample = (elapsed: number, position: number) => {
    clock += elapsed * 1000;
    emit('timeupdate', { seconds: position, duration: 600 });
  };
  emit('ready'); emit('play');
  return { sample, emit, onWatchTimeChange };
}

it('counts uninterrupted playback when embedded updates arrive more than two seconds apart', async () => {
  const player = await embedded();
  player.sample(3, 3); player.sample(4, 7); player.sample(8, 15);
  expect(player.onWatchTimeChange).toHaveBeenLastCalledWith(15);
  player.emit('pause');
  expect(recordRecordingWatch).toHaveBeenCalledWith('S1', expect.objectContaining({ id: 'R1' }),
    { kind: 'commercial', id: '7' }, { watchedSeconds: 15, position: 15, duration: 600 }, 'synthetic-token', false);
});

it('excludes seeking and paused time while continuing to count playback after resume', async () => {
  const player = await embedded();
  player.sample(1, 1);
  player.sample(0.1, 11); // Forward seek, not ten seconds of viewing.
  player.sample(1, 12);
  player.sample(0.1, 2); // Backward seek.
  player.sample(1, 3);
  expect(player.onWatchTimeChange).toHaveBeenLastCalledWith(3);
  player.emit('pause');
  player.sample(120, 3);
  player.emit('play');
  player.sample(4, 7);
  expect(player.onWatchTimeChange).toHaveBeenLastCalledWith(7);
});

it('keeps the accumulated saved viewing time separate from the current playback position', async () => {
  vi.mocked(loadRecordingWatch).mockResolvedValue({ watchedSeconds: 60, durationSeconds: 600, csrfToken: 'synthetic-token' });
  const player = await embedded();
  player.sample(3, 3);
  expect(player.onWatchTimeChange).toHaveBeenLastCalledWith(63);
});

it('does not track read-only playback', async () => {
  const player = await embedded(false);
  player.sample(15, 15);
  player.emit('pause');
  expect(loadRecordingWatch).not.toHaveBeenCalled();
  expect(recordRecordingWatch).not.toHaveBeenCalled();
  expect(player.onWatchTimeChange).not.toHaveBeenCalled();
});

it('does not accept another origin as playback evidence', async () => {
  const player = await embedded();
  clock += 15000;
  player.emit('timeupdate', { seconds: 15, duration: 600 }, 'https://other.example.test');
  expect(player.onWatchTimeChange).toHaveBeenLastCalledWith(0);
  player.sample(0, 15);
  expect(player.onWatchTimeChange).toHaveBeenLastCalledWith(15);
});

it('counts media progress rather than buffering time', async () => {
  const player = await embedded();
  player.sample(15, 3);
  expect(player.onWatchTimeChange).toHaveBeenLastCalledWith(3);
});

it('preserves native playback-rate handling and excludes explicit seeks and buffering', async () => {
  const onWatchTimeChange = vi.fn();
  await act(async () => { render(<SessionRecordingPlayer seriesId="S1"
    file={{ id: 'native', type: 'recording', state: 'ready' }}
    transcripts={[]} learner={{ kind: 'apprenticeship', id: '8' }} label="Native recording"
    sourceUrl="/synthetic-recording.webm" trackWatch onWatchTimeChange={onWatchTimeChange} />); });
  const video = screen.getByLabelText('Native recording') as HTMLVideoElement;
  Object.defineProperties(video, { paused: { configurable: true, value: false }, duration: { configurable: true, value: 600 } });
  video.playbackRate = 2;
  fireEvent.playing(video);
  clock += 3000; video.currentTime = 6; fireEvent.timeUpdate(video);
  expect(onWatchTimeChange).toHaveBeenLastCalledWith(6);
  fireEvent.waiting(video);
  clock += 60000; fireEvent.timeUpdate(video);
  expect(onWatchTimeChange).toHaveBeenLastCalledWith(6);
  fireEvent.playing(video);
  video.currentTime = 120; fireEvent.seeking(video); fireEvent.seeked(video); fireEvent.playing(video);
  clock += 3000; video.currentTime = 126; fireEvent.timeUpdate(video);
  expect(onWatchTimeChange).toHaveBeenLastCalledWith(12);
});
