import { useEffect, useRef, type RefObject } from 'react';

/**
 * Playback reporting for videos embedded in a provider's iframe.
 *
 * The activity timer counts audible playback only, so an embed has to tell the
 * page when it plays. Two postMessage protocols cover the providers we host:
 *   - Vimeo's player API (player.vimeo.com)
 *   - player.js (Bunny Stream and other players that implement it)
 * Messages are accepted only from this iframe's window at the embed's origin.
 * An embed that never answers cannot be linked to playback: `onUnsupported`
 * fires and no time is counted for it.
 */

type Protocol = 'vimeo' | 'playerjs';

export interface EmbeddedPlaybackCallbacks {
  onDuration?: (seconds: number) => void;
  onProgress?: (currentSeconds: number) => void;
  onPlayingChange?: (playing: boolean) => void;
  onEnded?: () => void;
  onUnsupported?: () => void;
}

// Long enough for a slow provider page to load its player script.
export const EMBED_HANDSHAKE_TIMEOUT_MS = 15_000;
const AUDIO_POLL_MS = 1_000;
let nextPlaybackRequest = 0;

function embedTarget(src: string): { origin: string; protocol: Protocol } | null {
  try {
    const url = new URL(src);
    if (url.protocol !== 'https:') return null;
    return { origin: url.origin, protocol: url.hostname === 'player.vimeo.com' ? 'vimeo' : 'playerjs' };
  } catch {
    return null;
  }
}

export function useEmbeddedVideoPlayback(
  frame: RefObject<HTMLIFrameElement | null>,
  src: string,
  enabled: boolean,
  callbacks: EmbeddedPlaybackCallbacks,
): { onFrameLoad: () => void } {
  const cbRef = useRef(callbacks);
  cbRef.current = callbacks;
  const loadRef = useRef<() => void>(() => undefined);

  useEffect(() => {
    loadRef.current = () => undefined;
    if (!enabled) return;
    const target = embedTarget(src);
    if (!target) {
      cbRef.current.onUnsupported?.();
      return;
    }
    const { origin, protocol } = target;
    let connected = false;
    let subscribed = false;
    let playing = false;
    let stalled = false;
    let muted: boolean | null = null;
    let volume: number | null = null;
    let reported = false;
    let durationKnown = false;
    let audioPoll: ReturnType<typeof setInterval> | null = null;
    let pendingPlaybackRequest: string | null = null;

    const send = (method: string, value?: unknown, listener?: string) => {
      const message = protocol === 'vimeo'
        ? { method, ...(value === undefined ? {} : { value }) }
        : { context: 'player.js', version: '0.0.11', method, ...(value === undefined ? {} : { value }), ...(listener ? { listener } : {}) };
      frame.current?.contentWindow?.postMessage(JSON.stringify(message), origin);
    };
    const requestPlaybackState = (force = false) => {
      if (pendingPlaybackRequest && !force) return;
      pendingPlaybackRequest = `lms-playback-${++nextPlaybackRequest}`;
      send('getPaused', undefined, pendingPlaybackRequest);
    };
    const report = () => {
      // Unknown mute/volume counts as audible: a provider that does not answer
      // those getters still reports play and pause.
      const next = playing && !stalled && muted !== true && volume !== 0;
      if (next === reported) return;
      reported = next;
      cbRef.current.onPlayingChange?.(next);
    };
    const pollAudio = () => { send('getMuted'); send('getVolume'); };
    const setPlaying = (value: boolean) => {
      // A newer play/pause event wins over an outstanding getter response.
      pendingPlaybackRequest = null;
      playing = value;
      if (value) stalled = false;
      if (value && !audioPoll) { pollAudio(); audioPoll = setInterval(pollAudio, AUDIO_POLL_MS); }
      if (!value && audioPoll) { clearInterval(audioPoll); audioPoll = null; }
      report();
    };
    const subscribe = () => {
      connected = true;
      if (subscribed) return;
      subscribed = true;
      const events = protocol === 'vimeo'
        ? ['play', 'playing', 'pause', 'ended', 'timeupdate', 'volumechange', 'bufferstart', 'bufferend', 'seeking', 'seeked', 'error']
        : ['play', 'pause', 'ended', 'timeupdate', 'error'];
      events.forEach(name => send('addEventListener', name));
      send('getDuration');
    };
    const progress = (seconds: unknown, duration: unknown) => {
      if (typeof seconds === 'number' && Number.isFinite(seconds) && seconds >= 0) cbRef.current.onProgress?.(seconds);
      if (!durationKnown && typeof duration === 'number' && Number.isFinite(duration) && duration > 0) {
        durationKnown = true;
        cbRef.current.onDuration?.(Math.round(duration));
      }
    };

    const onMessage = (event: MessageEvent) => {
      if (event.origin !== origin || !frame.current || event.source !== frame.current.contentWindow) return;
      let data: Record<string, unknown> | null;
      try { data = typeof event.data === 'string' ? JSON.parse(event.data) : event.data; } catch { return; }
      if (!data || typeof data !== 'object') return;
      if (protocol === 'playerjs' && data.context !== 'player.js') return;
      // Vimeo answers a method call with { method, value }; every other message,
      // and every player.js message, names its event.
      const name = String((protocol === 'vimeo' && !data.event ? data.method : data.event) ?? '');
      const value = protocol === 'vimeo' && data.event ? data.data : data.value;
      const detail = (value && typeof value === 'object' ? value : {}) as Record<string, unknown>;

      if (protocol === 'playerjs' && name === 'getPaused') {
        if (!pendingPlaybackRequest || data.listener !== pendingPlaybackRequest || typeof value !== 'boolean') return;
        pendingPlaybackRequest = null;
        subscribe();
        setPlaying(!value);
        return;
      }
      if (name === 'ready' || name === 'ping' || name === 'getPaused') {
        subscribe();
        // Play may already have happened before the subscriptions reached Bunny.
        // Read its actual state rather than waiting for another play/seek action.
        if (protocol === 'playerjs') requestPlaybackState(true);
        if (name === 'getPaused' && typeof value === 'boolean') setPlaying(!value);
        return;
      }
      if (!connected) subscribe();
      switch (name) {
        case 'play':
        case 'playing':
          setPlaying(true);
          break;
        case 'pause':
        case 'error':
          setPlaying(false);
          break;
        case 'ended':
          setPlaying(false);
          cbRef.current.onEnded?.();
          break;
        case 'bufferstart':
        case 'seeking':
          pendingPlaybackRequest = null;
          stalled = true; report();
          break;
        case 'bufferend':
        case 'seeked':
          stalled = false; report();
          break;
        case 'timeupdate':
          progress(detail.seconds, detail.duration);
          // A timestamp can also be a paused seek. It is only a reason to query
          // playback, never evidence to start the clock or credit skipped time.
          if (protocol === 'playerjs' && !playing && !stalled
              && typeof detail.seconds === 'number' && Number.isFinite(detail.seconds) && detail.seconds >= 0) requestPlaybackState();
          break;
        case 'getDuration':
          progress(undefined, value);
          break;
        case 'getMuted':
          if (typeof value === 'boolean') { muted = value; report(); }
          break;
        case 'getVolume':
        case 'volumechange': {
          const level = name === 'volumechange' ? detail.volume : value;
          if (typeof level === 'number' && Number.isFinite(level)) { volume = level; report(); }
          break;
        }
        default:
          break;
      }
    };

    window.addEventListener('message', onMessage);
    // A player that loaded before this listener existed has already sent its
    // ready event; asking for its state is the handshake the same way.
    loadRef.current = () => { if (protocol === 'playerjs') requestPlaybackState(true); else send('ping'); };
    // Cached iframes can finish loading before this passive effect is installed.
    loadRef.current();
    const handshake = setTimeout(() => { if (!connected) cbRef.current.onUnsupported?.(); }, EMBED_HANDSHAKE_TIMEOUT_MS);
    return () => {
      window.removeEventListener('message', onMessage);
      clearTimeout(handshake);
      if (audioPoll) clearInterval(audioPoll);
      loadRef.current = () => undefined;
      if (reported) cbRef.current.onPlayingChange?.(false);
    };
  }, [frame, src, enabled]);

  return { onFrameLoad: () => loadRef.current() };
}
