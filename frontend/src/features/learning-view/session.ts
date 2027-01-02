export type LearningView = 'tab' | 'studio';

const STORAGE_KEY = 'kbc.learning-view';

interface StoredLearningView {
  accountId: string;
  view: LearningView;
}

export function readLearningViewSelection(accountId: number | string): LearningView | null {
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || 'null');
    if (!stored || typeof stored !== 'object') return null;
    const candidate = stored as Partial<StoredLearningView>;
    if (candidate.accountId !== String(accountId)) return null;
    return candidate.view === 'tab' || candidate.view === 'studio' ? candidate.view : null;
  } catch {
    return null;
  }
}

export function rememberLearningViewSelection(accountId: number | string, view: LearningView): void {
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ accountId: String(accountId), view }));
  } catch {
    // Storage can be unavailable in privacy-restricted browsers. Navigation
    // still works; only the session preference is unavailable.
  }
}

export function clearLearningViewSelection(): void {
  try {
    sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // Signing out must continue even when browser storage is unavailable.
  }
}

