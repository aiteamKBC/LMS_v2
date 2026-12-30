import { useEffect, useRef, useState } from 'react';

export const MAX_VOICE_SECONDS = 5 * 60;
/** Not on old browsers, nor on a page that is not HTTPS or localhost. */
export const canRecord = () => typeof MediaRecorder !== 'undefined' && Boolean(navigator.mediaDevices?.getUserMedia);

export interface Recording { file: File; seconds: number }

const reasonFor = (error: unknown) => {
  const name = error instanceof DOMException ? error.name : '';
  if (name === 'NotAllowedError') return 'Allow the microphone for this site in your browser, then try again.';
  if (name === 'NotFoundError') return 'No microphone was found.';
  return 'The microphone could not be used. Another program may be using it.';
};

/** The microphone. It is released when recording ends, is cancelled, or the conversation is closed. */
export function useRecorder(onError: (message: string) => void) {
  const [state, setState] = useState<'idle' | 'starting' | 'recording' | 'full'>('idle');
  const [seconds, setSeconds] = useState(0);
  const attempt = useRef(0); // a permission answered after cancelling is ignored
  const current = useRef<{ recorder: MediaRecorder; started: number; parts: Blob[]; timer: number; ended: Promise<void>; seconds: number } | null>(null);

  const release = () => {
    attempt.current += 1;
    const held = current.current;
    current.current = null;
    if (!held) return;
    window.clearInterval(held.timer);
    if (held.recorder.state !== 'inactive') held.recorder.stop();
    held.recorder.stream.getTracks().forEach(track => track.stop());
  };
  useEffect(() => release, []);

  const cancel = () => { release(); setState('idle'); setSeconds(0); };

  const start = async () => {
    const mine = attempt.current += 1;
    setState('starting');
    setSeconds(0);
    let stream: MediaStream | undefined;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (mine !== attempt.current) { stream.getTracks().forEach(track => track.stop()); return; }
      const recorder = new MediaRecorder(stream, { audioBitsPerSecond: 48_000 });
      const parts: Blob[] = [];
      recorder.ondataavailable = event => { if (event.data.size) parts.push(event.data); };
      const ended = new Promise<void>(resolve => { recorder.onstop = () => resolve(); });
      recorder.start();
      const held = { recorder, parts, ended, started: Date.now(), seconds: 0, timer: 0 };
      held.timer = window.setInterval(() => {
        held.seconds = (Date.now() - held.started) / 1000;
        setSeconds(Math.min(held.seconds, MAX_VOICE_SECONDS));
        if (held.seconds < MAX_VOICE_SECONDS && recorder.state !== 'inactive') return;
        // Full, or the microphone was unplugged: keep what there is, to send or discard.
        window.clearInterval(held.timer);
        if (recorder.state !== 'inactive') recorder.stop();
        recorder.stream.getTracks().forEach(track => track.stop());
        setState('full');
      }, 200);
      current.current = held;
      setState('recording');
    } catch (error) {
      stream?.getTracks().forEach(track => track.stop());
      if (mine !== attempt.current) return;
      setState('idle');
      onError(reasonFor(error));
    }
  };

  /** Stop, and return what was recorded. Null when there is nothing to send. */
  const finish = async (): Promise<Recording | null> => {
    const held = current.current;
    if (!held) return null;
    const length = held.recorder.state === 'inactive' ? held.seconds : (Date.now() - held.started) / 1000;
    release();
    setState('idle');
    setSeconds(0);
    await held.ended;
    if (length < 1 || !held.parts.length) { onError('Record for at least a second.'); return null; }
    const type = held.recorder.mimeType || held.parts[0].type;
    return { file: new File(held.parts, 'voice', { type }), seconds: Math.min(MAX_VOICE_SECONDS, Math.round(length)) };
  };

  return { state, seconds, start, cancel, finish };
}
