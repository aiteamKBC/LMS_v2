const MAX_BYTES = 32 * 1024 * 1024;

/** Reduce decoded samples to actual amplitude envelopes; no synthetic waveform. */
export function recordingPeaks(buffer: Pick<AudioBuffer, 'numberOfChannels' | 'length' | 'getChannelData'>, count = 240): number[] {
  const channels = Array.from({ length: buffer.numberOfChannels }, (_, index) => buffer.getChannelData(index));
  const peaks = Array.from({ length: count }, (_, bin) => {
    const start = Math.floor(bin * buffer.length / count);
    const end = Math.floor((bin + 1) * buffer.length / count);
    let squares = 0;
    let peak = 0;
    for (const channel of channels) for (let index = start; index < end; index++) {
      const value = Math.abs(channel[index]);
      squares += value * value;
      peak = Math.max(peak, value);
    }
    return end > start && channels.length ? Math.sqrt(squares / ((end - start) * channels.length)) * 0.75 + peak * 0.25 : 0;
  });
  const max = Math.max(...peaks);
  return max ? peaks.map(peak => peak / max) : peaks;
}

/** Read only the already-authorized player source, with bounded download/decoding. */
export async function loadRecordingPeaks(source: string, signal: AbortSignal): Promise<number[]> {
  const response = await fetch(source, { signal });
  if (!response.ok || Number(response.headers.get('content-length')) > MAX_BYTES) throw new Error('Waveform source unavailable');
  const reader = response.body?.getReader();
  if (!reader) throw new Error('Waveform source unavailable');
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > MAX_BYTES) throw new Error('Recording exceeds waveform limit');
      chunks.push(value);
    }
  } catch (error) { await reader.cancel(); throw error; }
  finally { reader.releaseLock(); }
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
  // Decode without creating an output device, starting playback or adding a learning timer.
  const context = new OfflineAudioContext(1, 1, 8000);
  const decoded = await context.decodeAudioData(bytes.buffer);
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  return recordingPeaks(decoded);
}
