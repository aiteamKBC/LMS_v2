import { useCallback, useEffect, useRef, useState } from 'react';
import { cleanNarrationText } from '@/pages/learner/video-watch/readingNarration';

let stopOtherStudioSpeech: (() => void) | null = null;

export function useStudioSpeech(sourceId: string, onStart: () => void, onStop: () => void) {
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [speaking, setSpeaking] = useState(false);
  const [paused, setPaused] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const generation = useRef(0);
  const ownStop = useRef<(() => void) | null>(null);
  const handlers = useRef({ onStart, onStop });
  handlers.current = { onStart, onStop };
  const stop = useCallback(() => {
    generation.current += 1;
    if (stopOtherStudioSpeech === ownStop.current) { stopOtherStudioSpeech = null; window.speechSynthesis?.cancel(); }
    setSpeaking(false); setPaused(false); handlers.current.onStop();
  }, []);
  ownStop.current = stop;
  useEffect(() => {
    const synthesis = window.speechSynthesis;
    if (!synthesis) return;
    const update = () => setVoices(synthesis.getVoices());
    update(); synthesis.addEventListener?.('voiceschanged', update);
    return () => synthesis.removeEventListener?.('voiceschanged', update);
  }, []);
  useEffect(() => { setError(null); return stop; }, [sourceId, stop]);
  useEffect(() => {
    const hidden = () => { if (document.hidden) stop(); };
    document.addEventListener('visibilitychange', hidden);
    return () => document.removeEventListener('visibilitychange', hidden);
  }, [stop]);
  const read = useCallback((paragraphs: string[], voiceURI: string, rate: number) => {
    stopOtherStudioSpeech?.(); stop(); setError(null);
    if (!window.speechSynthesis || typeof SpeechSynthesisUtterance === 'undefined') { setError('Read aloud is not available in this browser. You can use the tutor conversation or read the text.'); return; }
    const chunks = paragraphs.flatMap(text => cleanNarrationText(text).match(/.{1,240}(?:\s|$)|\S{1,240}/gu) || []).filter(text => text.trim());
    if (!chunks.length) { setError('There is no readable text on this page.'); return; }
    stopOtherStudioSpeech = stop;
    const request = generation.current;
    const voice = voices.find(item => item.voiceURI === voiceURI) || voices.find(item => item.lang === 'en-GB');
    setSpeaking(true); setPaused(false); handlers.current.onStart();
    const speak = (index: number) => {
      if (request !== generation.current) return;
      if (index >= chunks.length) { stop(); return; }
      const utterance = new SpeechSynthesisUtterance(chunks[index]);
      utterance.rate = Math.min(1.4, Math.max(.6, rate));
      if (voice) utterance.voice = voice;
      utterance.onend = () => speak(index + 1);
      utterance.onerror = () => { if (request === generation.current) { stop(); setError('The browser could not read this text aloud. Please try again.'); } };
      try { window.speechSynthesis.speak(utterance); } catch { stop(); setError('The browser could not start read aloud.'); }
    };
    speak(0);
  }, [stop, voices]);
  const pause = () => { window.speechSynthesis?.pause(); setPaused(true); handlers.current.onStop(); };
  const resume = () => { window.speechSynthesis?.resume(); setPaused(false); handlers.current.onStart(); };
  return { voices, speaking, paused, error, read, pause, resume, stop };
}
