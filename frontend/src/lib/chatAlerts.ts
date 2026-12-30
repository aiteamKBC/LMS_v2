// ============================================================================
// A sound and a browser notification for a new chat message.
//
// The notification never has the message or a name in it: it can appear on a
// locked or shared screen.
// ============================================================================
import { chatSettings } from './chatSettings';

const CLAIM = 'kbc.chat.alerted';
const OTHER_TABS_MS = 400;

let viewing: string | null = null;
let audio: AudioContext | null = null;
let openInPage: ((key: string) => void) | null = null;
let openFromAnywhere: ((key: string) => void) | null = null;

/** The conversation on screen, which needs no alert. */
export function setViewing(threadId: string) {
  viewing = threadId;
  return () => { if (viewing === threadId) viewing = null; };
}

/** What a click on a notification does. The Messages page, when open, comes before `anywhere`. */
export function onOpenChat(open: (key: string) => void, anywhere = false) {
  if (anywhere) openFromAnywhere = open; else openInPage = open;
  return () => {
    if (openFromAnywhere === open) openFromAnywhere = null;
    if (openInPage === open) openInPage = null;
  };
}

export async function playSound() {
  try {
    audio ??= new AudioContext();
    // Browsers keep a page silent until it has been clicked. Do not leave the sound waiting for that.
    if (audio.state !== 'running') await Promise.race([audio.resume(), new Promise(resolve => { window.setTimeout(resolve, 500); })]);
    if (audio.state !== 'running') return;
    const start = audio.currentTime;
    [[660, 0], [880, 0.12]].forEach(([pitch, delay]) => {
      const tone = audio!.createOscillator();
      const volume = audio!.createGain();
      tone.frequency.value = pitch;
      volume.gain.setValueAtTime(0.0001, start + delay);
      volume.gain.exponentialRampToValueAtTime(0.15, start + delay + 0.02);
      volume.gain.exponentialRampToValueAtTime(0.0001, start + delay + 0.25);
      tone.connect(volume).connect(audio!.destination);
      tone.start(start + delay);
      tone.stop(start + delay + 0.3);
    });
  } catch { /* no sound on this device */ }
}

function notify(title: string, body: string, keyOf?: () => string | undefined) {
  const shown = new Notification(title, { body, icon: '/kbc-logo.png', tag: 'kbc-chat' });
  shown.onclick = () => {
    window.focus();
    shown.close();
    const key = keyOf?.();
    if (key) (openInPage ?? openFromAnywhere)?.(key);
  };
}

/** Ask the browser. Returns why notifications cannot be used, or null when they are on. */
export async function allowNotifications(): Promise<string | null> {
  if (typeof Notification === 'undefined') return 'This browser does not support notifications.';
  if (await Notification.requestPermission() !== 'granted') return 'Notifications are blocked. Allow them for this site in your browser settings, then try again.';
  try {
    notify('Notifications are on', 'You will be told here about new messages.');
    return null;
  } catch {
    return 'This browser does not support notifications.'; // Chrome on Android
  }
}

const canNotify = () => chatSettings().desktop && typeof Notification !== 'undefined' && Notification.permission === 'granted';

/** True in one tab only, so several open tabs alert once. */
async function claim(messageId: number): Promise<boolean> {
  const take = async () => {
    try {
      if (Number(localStorage.getItem(CLAIM)) >= messageId) return false;
      localStorage.setItem(CLAIM, String(messageId));
    } catch { /* storage is blocked: each tab alerts */ }
    return true;
  };
  return navigator.locks ? navigator.locks.request(CLAIM, take) : take();
}

/** `keyOf` is asked on a click: a new conversation is not in the list yet when its first message arrives. */
export async function alertFor({ threadId, keyOf, messageId, muted }: { threadId: string; keyOf: () => string | undefined; messageId: number; muted: boolean }) {
  if (muted) return;
  const focused = !document.hidden && document.hasFocus();
  if (focused && viewing === threadId) { await claim(messageId); return; }
  // A tab where it is being read goes first.
  if (!focused) await new Promise(resolve => { window.setTimeout(resolve, OTHER_TABS_MS); });
  if (!await claim(messageId)) return;
  if (chatSettings().sound) void playSound();
  if (!focused && canNotify()) {
    try { notify('New message', 'Open Messages to read it.', keyOf); } catch { /* not supported here */ }
  }
}

/** How long to stay connected in a hidden tab. Each ten minutes costs one small request and keeps the sign-in in use, so not for ever. */
export const hiddenConnectionMs = () => (canNotify() ? 2 * 60 * 60_000 : 60_000);
