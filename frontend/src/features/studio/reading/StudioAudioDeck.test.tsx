import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JourneyComponent } from '@/utils/learnerJourney';
import { ComponentBody } from '@/pages/learner/video-watch/page';
import { StudioReadingListening } from './StudioReadingListening';
import { StudioRecordingTransport } from './StudioRecordingTransport';

vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: null } }) }));
vi.mock('@/pages/learner/video-watch/readingNarration', async original => ({
  ...await original<typeof import('@/pages/learner/video-watch/readingNarration')>(), stopReadingNarration: vi.fn(),
}));

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('Unexpected network request'))));
  vi.stubGlobal('speechSynthesis', { getVoices: () => [{ name: 'Test voice', voiceURI: 'test', lang: 'en-GB' }], addEventListener: vi.fn(), removeEventListener: vi.fn() });
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(function (this: HTMLMediaElement) {
    Object.defineProperty(this, 'paused', { configurable: true, value: true }); this.dispatchEvent(new Event('pause'));
  });
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(async function (this: HTMLMediaElement) {
    Object.defineProperty(this, 'paused', { configurable: true, value: false }); this.dispatchEvent(new Event('playing'));
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const controls = () => ({ speaking: false, paused: false, onRead: vi.fn(), stop: vi.fn(), pause: vi.fn(), resume: vi.fn() });
const recording = (custom = true, onPlayingChange = vi.fn()) => <ComponentBody
  component={{ componentId: 'AUDIO-1', type: 'podcast', audioUrl: 'https://media.example.test/lesson.mp3' } as JourneyComponent}
  title="Assigned lesson" contentKind="audio" parsed={null} preview readingCompanion
  onDuration={vi.fn()} onProgress={vi.fn()} onEnded={vi.fn()} onUnsupported={vi.fn()} onPlayingChange={onPlayingChange}
  renderAudio={custom ? (player, ref) => <StudioRecordingTransport title="Assigned lesson" audioRef={ref}>{player}</StudioRecordingTransport> : undefined} />;

describe('Studio recorder presentation', () => {
  it('uses the chosen device voice and speed and preserves pause, resume and stop', () => {
    const value = controls();
    const view = render(<StudioReadingListening kind="commercial" learnerId="1" controls={value} companions={[]} />);
    fireEvent.change(screen.getByLabelText('Voice'), { target: { value: 'test' } });
    fireEvent.change(screen.getByLabelText('Speed'), { target: { value: '1.5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Read aloud' }));
    expect(value.onRead).toHaveBeenCalledWith({ voice: expect.objectContaining({ voiceURI: 'test' }), rate: 1.5 });
    view.rerender(<StudioReadingListening kind="commercial" learnerId="1" controls={{ ...value, speaking: true }} companions={[]} />);
    fireEvent.click(screen.getByRole('button', { name: 'Pause' })); expect(value.pause).toHaveBeenCalledOnce();
    view.rerender(<StudioReadingListening kind="commercial" learnerId="1" controls={{ ...value, speaking: true, paused: true }} companions={[]} />);
    fireEvent.click(screen.getByRole('button', { name: 'Resume' })); expect(value.resume).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: 'Stop' })); expect(value.stop).toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  });
  it('keeps mode keyboard navigation and displays missing recordings without fake controls', () => {
    render(<StudioReadingListening kind="commercial" learnerId="1" controls={controls()} companions={[]} />);
    fireEvent.keyDown(screen.getByRole('tab', { name: 'Device read-aloud' }), { key: 'ArrowRight' });
    expect(screen.getByRole('tab', { name: 'Tutor conversation' })).toHaveFocus();
    expect(screen.getByText(/No tutor recording is linked/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Play recording' })).not.toBeInTheDocument();
  });
  it('retains device errors', () => {
    render(<StudioReadingListening kind="commercial" learnerId="1" controls={{ ...controls(), error: 'Voice unavailable' }} companions={[]} />);
    expect(screen.getByRole('alert')).toHaveTextContent('Voice unavailable');
  });
  it('controls one canonical audio element, its position, speed, volume and stop', async () => {
    const playing = vi.fn(); const view = render(recording(true, playing));
    const audio = view.container.querySelector('audio')!;
    expect(view.container.querySelectorAll('audio')).toHaveLength(1);
    expect(audio.controls).toBe(false);
    expect(screen.getByRole('slider', { name: 'Recording position' })).toBeDisabled();
    Object.defineProperty(audio, 'duration', { configurable: true, value: 120 }); fireEvent.loadedMetadata(audio);
    expect(screen.getByRole('slider', { name: 'Recording position' })).toHaveAttribute('aria-valuetext', '0:00 of 2:00');
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Play recording' })); });
    expect(playing).toHaveBeenCalledWith(true);
    fireEvent.waiting(audio);
    expect(screen.getByRole('status')).toHaveTextContent('Buffering recording');
    fireEvent.click(screen.getByRole('button', { name: 'Pause recording' }));
    expect(playing).toHaveBeenCalledWith(false);
    expect(screen.getByRole('status')).not.toHaveTextContent('Buffering');
    fireEvent.change(screen.getByRole('slider', { name: 'Recording position' }), { target: { value: '35' } });
    expect(audio.currentTime).toBe(35);
    fireEvent.change(screen.getByLabelText('Conversation speed'), { target: { value: '1.5' } }); expect(audio.playbackRate).toBe(1.5);
    fireEvent.change(screen.getByRole('slider', { name: 'Volume' }), { target: { value: '0.5' } }); expect(audio.volume).toBe(0.5);
    fireEvent.click(screen.getByRole('button', { name: 'Stop' })); expect(audio.currentTime).toBe(0);
    expect(view.container.querySelector('audio')).toBe(audio);
    expect(screen.getByRole('link', { name: 'Open in a new tab' })).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });
  it('shows playback rejection and media failures, without claiming playback succeeded', async () => {
    const view = render(recording());
    vi.mocked(HTMLMediaElement.prototype.play).mockRejectedValueOnce(new Error('blocked'));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Play recording' })); });
    expect(screen.getByRole('alert')).toHaveTextContent('Playback could not start');
    fireEvent.error(view.container.querySelector('audio')!);
    expect(screen.getByRole('alert')).toHaveTextContent('could not be played');
  });
  it('resets the controls on ended and pauses when leaving the recording', async () => {
    const view = render(recording()); const audio = view.container.querySelector('audio')!;
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Play recording' })); });
    Object.defineProperty(audio, 'ended', { configurable: true, value: true }); fireEvent.ended(audio);
    expect(screen.getByRole('button', { name: 'Play recording' })).toBeInTheDocument();
    view.unmount(); expect(audio.pause).toHaveBeenCalled();
  });
  it('leaves the existing native audio controls and speed selector unchanged without Studio opt-in', () => {
    const view = render(recording(false));
    expect(view.container.querySelector('audio')?.controls).toBe(true);
    expect(view.container.querySelector('audio')?.hidden).toBe(false);
    expect(screen.getByLabelText('Conversation speed')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Play recording' })).not.toBeInTheDocument();
  });
});
