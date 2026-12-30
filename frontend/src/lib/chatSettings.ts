// How chat looks and alerts on this device, for each account that uses it.
// Muting is kept by the server instead, so the app can follow it too.

export const WALLPAPERS = ['lilac', 'plain', 'sky', 'mint', 'sand'] as const;
export const TEXT_SIZES = ['small', 'normal', 'large'] as const;

export interface ChatSettings {
  sound: boolean;
  /** Browser notifications while another tab or program is in use. Off until asked for. */
  desktop: boolean;
  wallpaper: typeof WALLPAPERS[number];
  textSize: typeof TEXT_SIZES[number];
}

const DEFAULTS: ChatSettings = { sound: true, desktop: false, wallpaper: 'lilac', textSize: 'normal' };

let key: string | null = null;
let settings = DEFAULTS;
const views = new Set<() => void>();

function read(): ChatSettings {
  try {
    const saved = JSON.parse((key && localStorage.getItem(key)) || '{}');
    return {
      sound: typeof saved.sound === 'boolean' ? saved.sound : DEFAULTS.sound,
      desktop: saved.desktop === true,
      wallpaper: WALLPAPERS.includes(saved.wallpaper) ? saved.wallpaper : DEFAULTS.wallpaper,
      textSize: TEXT_SIZES.includes(saved.textSize) ? saved.textSize : DEFAULTS.textSize,
    };
  } catch {
    return DEFAULTS; // storage is blocked, or holds something else
  }
}

const show = (next: ChatSettings) => { settings = next; views.forEach(view => view()); };

export const chatSettings = () => settings;
export function subscribeChatSettings(view: () => void) { views.add(view); return () => { views.delete(view); }; }

export function loadChatSettings(accountId: string) {
  key = `kbc.chat.settings.${accountId}`;
  show(read());
}

export function changeChatSettings(change: Partial<ChatSettings>) {
  show({ ...settings, ...change });
  try {
    if (key) localStorage.setItem(key, JSON.stringify(settings));
  } catch { /* it still applies until the page is reloaded */ }
}

// Changed in another tab.
window.addEventListener('storage', event => { if (key && event.key === key) show(read()); });
