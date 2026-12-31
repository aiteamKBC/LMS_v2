import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RecordingWaveform } from './StudioRecordingWaveform';
import { loadRecordingPeaks, recordingPeaks } from './recordingAudioPeaks';

const decoded = () => ({ numberOfChannels: 1, length: 480, getChannelData: () => Float32Array.from({ length: 480 }, (_, index) => index < 240 ? 0 : 0.8) });
const decode = vi.fn();
beforeEach(() => {
  decode.mockReset().mockResolvedValue(decoded());
  vi.stubGlobal('OfflineAudioContext', class { decodeAudioData = decode; });
  vi.stubGlobal('fetch', vi.fn(async () => new Response(new Uint8Array([1, 2, 3]), { status: 200 })));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('Actual recording waveform', () => {
  it('preserves silence and derives relative amplitudes from every decoded channel', () => {
    const peaks = recordingPeaks({ numberOfChannels: 2, length: 4,
      getChannelData: channel => Float32Array.from(channel ? [0, 0.25, 0.5, 1] : [0, 0, 0, 0]) }, 4);
    expect(peaks).toEqual([0, 0.25, 0.5, 1]);
    expect(recordingPeaks({ numberOfChannels: 1, length: 4, getChannelData: () => new Float32Array(4) }, 4)).toEqual([0, 0, 0, 0]);
  });
  it('reads the supplied source once and decodes it without starting audio playback', async () => {
    const signal = new AbortController().signal;
    const peaks = await loadRecordingPeaks('/authorized/audio.mp3', signal);
    expect(fetch).toHaveBeenCalledExactlyOnceWith('/authorized/audio.mp3', { signal });
    expect(decode).toHaveBeenCalledOnce();
    expect(peaks).toHaveLength(240);
    expect(peaks.slice(0, 120)).toEqual(Array(120).fill(0));
    expect(peaks.slice(120)).toEqual(Array(120).fill(1));
  });
  it('rejects failed responses and oversized content before decoding', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response(null, { status: 403 }));
    await expect(loadRecordingPeaks('/denied.mp3', new AbortController().signal)).rejects.toThrow();
    vi.mocked(fetch).mockResolvedValueOnce(new Response(null, { headers: { 'Content-Length': String(33 * 1024 * 1024) } }));
    await expect(loadRecordingPeaks('/large.mp3', new AbortController().signal)).rejects.toThrow();
    expect(decode).not.toHaveBeenCalled();
  });
  it('renders decoded bars and preserves accessible seeking without fetching again on progress', async () => {
    const onSeek = vi.fn();
    const view = render(<RecordingWaveform source="/audio.mp3" duration={120} current={30} onSeek={onSeek} />);
    await waitFor(() => expect(screen.queryByText('Loading waveform…')).not.toBeInTheDocument());
    expect(view.container.querySelectorAll('svg line')).toHaveLength(243);
    const slider = screen.getByRole('slider', { name: 'Recording position' });
    expect(slider).toHaveAttribute('aria-valuetext', '0:30 of 2:00');
    fireEvent.change(slider, { target: { value: '60' } }); expect(onSeek).toHaveBeenCalledWith(60);
    view.rerender(<RecordingWaveform source="/audio.mp3" duration={120} current={60} onSeek={onSeek} />);
    expect(fetch).toHaveBeenCalledOnce();
  });
  it('leaves seeking available when audio cannot be decoded and shows no fake waveform', async () => {
    decode.mockRejectedValueOnce(new Error('unsupported'));
    const view = render(<RecordingWaveform source="/audio.mp3" duration={120} current={0} onSeek={vi.fn()} />);
    expect(await screen.findByText('Waveform unavailable · seeking still available')).toBeVisible();
    expect(view.container.querySelectorAll('svg line')).toHaveLength(3);
    expect(screen.getByRole('slider')).not.toBeDisabled();
  });
  it('waits for metadata and avoids decoding unbounded recordings', async () => {
    const view = render(<RecordingWaveform source="/audio.mp3" duration={0} current={0} onSeek={vi.fn()} />);
    expect(screen.getByRole('slider')).toBeDisabled(); expect(fetch).not.toHaveBeenCalled();
    view.rerender(<RecordingWaveform source="/audio.mp3" duration={1801} current={0} onSeek={vi.fn()} />);
    expect(await screen.findByText('Waveform unavailable · seeking still available')).toBeVisible();
    expect(fetch).not.toHaveBeenCalled();
  });
  it('cancels source work on unmount and does not display a previous recording waveform', async () => {
    const view = render(<RecordingWaveform source="/first.mp3" duration={120} current={0} onSeek={vi.fn()} />);
    await waitFor(() => expect(view.container.querySelectorAll('svg line')).toHaveLength(243));
    vi.mocked(fetch).mockImplementationOnce(() => new Promise(() => undefined));
    view.rerender(<RecordingWaveform source="/second.mp3" duration={120} current={0} onSeek={vi.fn()} />);
    expect(view.container.querySelectorAll('svg line')).toHaveLength(3);
    const signal = vi.mocked(fetch).mock.calls.at(-1)![1]!.signal!;
    view.unmount(); expect(signal.aborted).toBe(true);
  });
});
