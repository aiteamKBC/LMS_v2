// ============================================================================
// Instant chat messages over AWS AppSync Events.
//
// GET /learner_api/messaging/realtime/ gives this sign-in its own channel and a
// short-lived token (backend/messaging/realtime.py). There is no polling: load
// from the API in onSync, then apply each message as it arrives.
// ============================================================================

import type { ChatMessage, MessageReactions } from './messaging';

export interface RealtimeMessage {
  type: 'message';
  threadId: string;
  /** The message before this one. If it is not the last one held, fetch the thread. */
  previousId: number | null;
  message: ChatMessage;
}

/** Everyone else has now read this person's messages up to `seenThrough`. */
export interface RealtimeRead { type: 'read'; threadId: string; seenThrough: number }

/** The sender deleted this message for everyone. */
export interface RealtimeDeleted { type: 'deleted'; threadId: string; messageId: number }

/** All the reactions to one message, after a change. */
export interface RealtimeReaction extends MessageReactions { type: 'reaction'; threadId: string; messageId: number }

/** `off` means messages arrive only on refresh; `connecting` retries by itself. */
export type RealtimeStatus = 'connecting' | 'live' | 'off';

interface Handlers {
  onMessage: (event: RealtimeMessage) => void;
  onRead?: (event: RealtimeRead) => void;
  onDeleted?: (event: RealtimeDeleted) => void;
  onReaction?: (event: RealtimeReaction) => void;
  /** Listening has just started or resumed: load what may have been missed. */
  onSync: () => void;
  onStatus?: (status: RealtimeStatus) => void;
  /** How long to go on listening while the page is hidden. */
  hiddenMs?: () => number;
}

interface Details {
  enabled: boolean;
  url: string;
  host: string;
  channel: string;
  token: string;
  renewAfterSeconds: number;
}

const HIDDEN_MS = 60_000;
const CONNECT_MS = 15_000;
const MAX_RETRY_MS = 30_000;

/** Not signed in, not allowed, or switched off. Trying again would not help. */
class Unavailable extends Error {}

async function fetchDetails(): Promise<Details> {
  const response = await fetch('/learner_api/messaging/realtime/', {
    credentials: 'include',
    headers: { 'X-Requested-With': 'XMLHttpRequest' },
  });
  if (response.status === 401 || response.status === 403) throw new Unavailable();
  if (!response.ok) throw new Error(`Realtime details failed (${response.status}).`);
  const details: Details = await response.json();
  if (!details.enabled) throw new Unavailable();
  return details;
}

const base64Url = (value: string) => btoa(value).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

/** Listen until the returned function is called. Pauses while the page stays hidden. */
export function listenForMessages({ onMessage, onRead, onDeleted, onReaction, onSync, onStatus, hiddenMs = () => HIDDEN_MS }: Handlers): () => void {
  let socket: WebSocket | null = null;
  let run = 0; // a newer run makes every callback of an older one do nothing
  let failures = 0;
  let running = false;
  let retry: number | undefined;
  let silence: number | undefined;
  let renewal: number | undefined;
  let hidden: number | undefined;

  const close = () => {
    run += 1;
    running = false;
    [retry, silence, renewal].forEach(timer => window.clearTimeout(timer));
    socket?.close();
    socket = null;
  };

  const turnOff = () => { close(); onStatus?.('off'); };

  const tryAgain = () => {
    close();
    running = true;
    onStatus?.('connecting');
    // Spread out, so everyone does not return at once after an outage.
    const delay = Math.min(MAX_RETRY_MS, 1000 * 2 ** failures) * (0.5 + Math.random() / 2);
    failures += 1;
    retry = window.setTimeout(() => void open(), delay);
  };

  const failed = (reason: unknown) => (reason instanceof Unavailable ? turnOff() : tryAgain());

  const open = async () => {
    close();
    running = true;
    const mine = run;
    const current = () => mine === run;
    onStatus?.('connecting');
    let details: Details;
    try {
      details = await fetchDetails();
    } catch (reason) {
      if (current()) failed(reason);
      return;
    }
    if (!current()) return;

    const authorization = { host: details.host, Authorization: details.token };
    const opened = new WebSocket(details.url, ['aws-appsync-event-ws', `header-${base64Url(JSON.stringify(authorization))}`]);
    socket = opened;
    let allowedSilence = CONNECT_MS;
    const heard = () => {
      window.clearTimeout(silence);
      silence = window.setTimeout(tryAgain, allowedSilence);
    };
    heard();

    const renewLater = () => {
      renewal = window.setTimeout(async () => {
        try {
          const next = await fetchDetails();
          if (!current()) return;
          if (next.channel !== details.channel) void open();
          else renewLater();
        } catch (reason) {
          if (current()) failed(reason);
        }
      }, details.renewAfterSeconds * 1000);
    };

    opened.onopen = () => opened.send(JSON.stringify({ type: 'connection_init' }));
    opened.onclose = () => { if (current()) tryAgain(); };
    opened.onmessage = ({ data }) => {
      if (!current()) return;
      const frame = JSON.parse(data);
      if (frame.type === 'connection_ack') {
        opened.send(JSON.stringify({ type: 'subscribe', id: 'messages', channel: details.channel, authorization }));
      } else if (frame.type === 'subscribe_success') {
        failures = 0;
        allowedSilence = 300_000; // AppSync sends a keep-alive every minute
        renewLater();
        onStatus?.('live');
        onSync();
      } else if (frame.type === 'data') {
        for (const item of [frame.event].flat()) {
          const event = JSON.parse(item);
          if (event.type === 'message') onMessage(event);
          else if (event.type === 'read') onRead?.(event);
          else if (event.type === 'deleted') onDeleted?.(event);
          else if (event.type === 'reaction') onReaction?.(event);
        }
      } else if (/error$/.test(frame.type)) {
        tryAgain();
        return;
      }
      heard();
    };
  };

  const visibility = () => {
    window.clearTimeout(hidden);
    if (document.hidden) hidden = window.setTimeout(close, hiddenMs());
    else if (!running) void open();
  };
  document.addEventListener('visibilitychange', visibility);
  void open();

  return () => {
    document.removeEventListener('visibilitychange', visibility);
    window.clearTimeout(hidden);
    close();
  };
}
