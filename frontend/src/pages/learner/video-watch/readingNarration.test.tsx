import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { stopReadingNarration, useReadingNarration, type NarrationBlock } from './readingNarration';
import { AccessibleReadingMaterial } from './page';
import { StudioReadingListening } from '@/features/studio/reading/StudioReadingListening';
import type { JourneyComponent } from '@/utils/learnerJourney';

class TestUtterance {
  rate = 1;
  voice: SpeechSynthesisVoice | null = null;
  lang = '';
  onend: (() => void) | null = null;
  onerror: (() => void) | null = null;
  text: string;
  constructor(text: string) { this.text = text; }
}
const spoken: TestUtterance[] = [];
const speech = {
  speak: vi.fn((utterance: TestUtterance) => spoken.push(utterance)),
  cancel: vi.fn(), pause: vi.fn(), resume: vi.fn(), getVoices: () => [],
  addEventListener: vi.fn(), removeEventListener: vi.fn(),
};
const blocks: NarrationBlock[] = [{ text: 'First sentence. Second sentence. Third sentence.', pauseMs: 650 }];

beforeEach(() => {
  vi.useFakeTimers();
  spoken.length = 0;
  vi.clearAllMocks();
  vi.stubGlobal('SpeechSynthesisUtterance', TestUtterance);
  vi.stubGlobal('speechSynthesis', speech);
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('Unexpected network request'))));
});
afterEach(() => { cleanup(); stopReadingNarration(); vi.useRealTimers(); vi.unstubAllGlobals(); });

describe('Device narration seeking', () => {
  it('seeks forward and backward with the chosen voice and rate, ignoring cancelled utterance callbacks', async () => {
    const { result } = renderHook(() => useReadingNarration('reading-1'));
    const voice = { name: 'Test voice', voiceURI: 'test', lang: 'en-GB', default: true, localService: true };
    await act(async () => { await result.current.read(() => blocks, { voice, rate: 1.5 }); });
    expect(result.current.navigation).toMatchObject({ partIndex: 0, partCount: 3 });
    const staleEnd = spoken[0].onend;
    const staleError = spoken[0].onerror;
    act(() => result.current.navigation.seek(2));
    expect(spoken.at(-1)).toMatchObject({ text: 'Third sentence.', rate: 1.5, voice, lang: 'en-GB' });
    act(() => { staleEnd?.(); staleError?.(); vi.advanceTimersByTime(1000); });
    expect(spoken).toHaveLength(2);
    expect(result.current.speechError).toBeNull();
    expect(result.current.speaking).toBe(true);
    act(() => result.current.navigation.seek(0));
    expect(spoken.at(-1)?.text).toBe('First sentence.');
    expect(result.current.navigation.partIndex).toBe(0);
  });

  it('keeps a seek paused until resume, then continues from the selected part', async () => {
    const { result } = renderHook(() => useReadingNarration('reading-1'));
    await act(async () => { await result.current.read(() => blocks); });
    act(() => result.current.pause());
    act(() => result.current.navigation.seek(1));
    act(() => vi.advanceTimersByTime(1000));
    expect(spoken).toHaveLength(1);
    expect(result.current.paused).toBe(true);
    expect(result.current.navigation.partIndex).toBe(1);
    act(() => { result.current.resume(); vi.advanceTimersByTime(0); });
    expect(spoken.at(-1)?.text).toBe('Second sentence.');
    expect(speech.resume).toHaveBeenCalled();
    act(() => { spoken.at(-1)?.onend?.(); vi.advanceTimersByTime(180); });
    expect(spoken.at(-1)?.text).toBe('Third sentence.');
    act(() => spoken.at(-1)?.onend?.());
    expect(result.current.speaking).toBe(false);
    expect(result.current.navigation.partCount).toBe(0);
  });

  it('cancels an inter-part delay when seeking and preserves ordinary progress updates', async () => {
    const { result } = renderHook(() => useReadingNarration('reading-1'));
    await act(async () => { await result.current.read(() => blocks); });
    act(() => spoken.at(-1)?.onend?.());
    act(() => result.current.navigation.seek(2));
    act(() => vi.advanceTimersByTime(1000));
    expect(spoken.map(item => item.text)).toEqual(['First sentence.', 'Third sentence.']);
    act(() => result.current.navigation.seek(0));
    act(() => { spoken.at(-1)?.onend?.(); vi.advanceTimersByTime(180); });
    expect(result.current.navigation.partIndex).toBe(1);
  });

  it('clamps positions and ignores non-finite positions', async () => {
    const { result } = renderHook(() => useReadingNarration('reading-1'));
    await act(async () => { await result.current.read(() => blocks); });
    act(() => result.current.navigation.seek(999));
    expect(spoken.at(-1)?.text).toBe('Third sentence.');
    act(() => result.current.navigation.seek(-99));
    expect(spoken.at(-1)?.text).toBe('First sentence.');
    act(() => { result.current.navigation.seek(NaN); result.current.navigation.seek(Infinity); });
    expect(spoken).toHaveLength(3);
  });

  it('resets seeking on stop and source changes without replaying stale content', async () => {
    const { result, rerender, unmount } = renderHook(({ source }) => useReadingNarration(source), { initialProps: { source: 'page-1' } });
    await act(async () => { await result.current.read(() => blocks); });
    act(() => result.current.navigation.seek(2));
    act(() => result.current.stop());
    act(() => result.current.navigation.seek(1));
    expect(spoken).toHaveLength(2);
    expect(result.current.navigation).toMatchObject({ partCount: 0, partIndex: 0 });
    await act(async () => { await result.current.read(() => blocks); });
    rerender({ source: 'page-2' });
    act(() => result.current.navigation.seek(2));
    expect(spoken).toHaveLength(3);
    expect(result.current.speaking).toBe(false);
    await act(async () => { await result.current.read(() => blocks); });
    const end = spoken.at(-1)?.onend;
    unmount();
    act(() => { end?.(); vi.advanceTimersByTime(1000); });
    expect(spoken).toHaveLength(4);
  });

  it('does not populate seeking when a cancelled PDF extraction finishes later', async () => {
    let finish: (value: NarrationBlock[]) => void = () => {};
    const deferred = new Promise<NarrationBlock[]>(resolve => { finish = resolve; });
    const { result } = renderHook(() => useReadingNarration('reading-1'));
    let task: Promise<void> | undefined;
    act(() => { task = result.current.read(() => deferred); });
    expect(result.current.navigation.partCount).toBe(0);
    act(() => result.current.stop());
    await act(async () => { finish(blocks); await task; });
    expect(result.current.navigation.partCount).toBe(0);
    expect(speech.speak).not.toHaveBeenCalled();
  });

  it('clears the previous reader when another narration or tutor recording takes over', async () => {
    const first = renderHook(() => useReadingNarration('reading-1'));
    const second = renderHook(() => useReadingNarration('reading-2'));
    await act(async () => { await first.result.current.read(() => blocks); });
    await act(async () => { await second.result.current.read(() => blocks); });
    act(() => first.result.current.navigation.seek(2));
    expect(spoken).toHaveLength(2);
    expect(first.result.current.navigation.partCount).toBe(0);
    act(() => stopReadingNarration());
    expect(second.result.current.speaking).toBe(false);
    expect(second.result.current.navigation.partCount).toBe(0);
  });

  it('retains an honest error and disables seeking when speech fails', async () => {
    const { result } = renderHook(() => useReadingNarration('reading-1'));
    await act(async () => { await result.current.read(() => blocks); });
    act(() => spoken.at(-1)?.onerror?.());
    expect(result.current.speechError).toMatch(/Could not read/);
    expect(result.current.navigation.partCount).toBe(0);
    vi.stubGlobal('speechSynthesis', undefined);
    await act(async () => { await result.current.read(() => blocks); });
    expect(result.current.speechError).toMatch(/not available/);
  });

  it('connects the Studio slider to the reading engine without showing a transcript or fetching audio', async () => {
    const component: JourneyComponent = { componentId: 'SEEK-1', title: 'Reading', expectedOtjh: 0, type: 'reading', contentHtml: `<p>${blocks[0].text}</p>` };
    render(<AccessibleReadingMaterial component={component} title="Reading" showToolbar={false}
      renderListening={controls => <StudioReadingListening kind="commercial" learnerId="42" controls={controls} companions={[]} />} />);
    const slider = screen.getByRole('slider', { name: 'Reading position' });
    expect(slider).toBeDisabled();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Read aloud' })); });
    expect(slider).toBeEnabled();
    expect(slider).toHaveAttribute('aria-valuetext', 'Part 1 of 3');
    fireEvent.change(slider, { target: { value: '2' } });
    expect(spoken.at(-1)?.text).toBe('Third sentence.');
    expect(slider).toHaveAttribute('aria-valuetext', 'Part 3 of 3');
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    fireEvent.change(slider, { target: { value: '1' } });
    expect(spoken).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }));
    act(() => vi.advanceTimersByTime(0));
    expect(spoken.at(-1)?.text).toBe('Second sentence.');
    fireEvent.click(screen.getByRole('tab', { name: 'Tutor conversation' }));
    expect(screen.queryByRole('slider', { name: 'Reading position' })).toBeNull();
    fireEvent.click(screen.getByRole('tab', { name: 'Device read-aloud' }));
    expect(screen.getByRole('slider', { name: 'Reading position' })).toBeDisabled();
    expect(screen.queryByText(/transcript/i)).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });
});
