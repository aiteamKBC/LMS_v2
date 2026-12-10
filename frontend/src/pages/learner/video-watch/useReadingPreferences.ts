import { useCallback, useContext, useEffect, useState } from 'react';
import { AuthContext } from '@/hooks/useAuth.helpers';
import { DEFAULT_READING_PREFERENCES, readStoredJson, type ReadingPreferences } from './readingAccessibility';

/** Legacy component-only keys deliberately remain unread: their owner is unknown. */
export function accountReadingStorageKey(accountId: string | number | null, componentId: string, suffix: string) {
  return accountId == null ? '' : `kbc-reading:v2:account:${encodeURIComponent(accountId)}:${encodeURIComponent(componentId)}:${suffix}`;
}

export function useReadingStorage() {
  const auth = useContext(AuthContext);
  const account = auth?.auth.account;
  const accountId = account?.role === 'learner' && account.subjectType === 'learner' ? account.id : null;
  const key = useCallback((componentId: string, suffix: string) => accountReadingStorageKey(accountId, componentId, suffix), [accountId]);
  return { accountId, key };
}

/** One preference implementation for both views; preview changes stay in memory. */
export function useReadingPreferences(componentId: string, persist = true) {
  const storage = useReadingStorage();
  const key = persist ? storage.key(componentId, 'preferences') : '';
  const [state, setState] = useState(() => ({ key, value: readStoredJson(key, DEFAULT_READING_PREFERENCES) }));
  const [saveError, setSaveError] = useState('');
  const preferences = state.key === key ? state.value : readStoredJson(key, DEFAULT_READING_PREFERENCES);
  useEffect(() => {
    setState({ key, value: readStoredJson(key, DEFAULT_READING_PREFERENCES) });
    setSaveError('');
    const refresh = (event: StorageEvent) => {
      if (key && event.key === key) setState({ key, value: readStoredJson(key, DEFAULT_READING_PREFERENCES) });
    };
    window.addEventListener('storage', refresh);
    return () => window.removeEventListener('storage', refresh);
  }, [key]);
  const update = useCallback((value: ReadingPreferences) => setState({ key, value }), [key]);
  const save = useCallback((value: ReadingPreferences) => {
    if (key) window.localStorage.setItem(key, JSON.stringify(value));
  }, [key]);
  const updateAndSave = useCallback((value: ReadingPreferences) => {
    update(value);
    try { save(value); setSaveError(''); }
    catch { setSaveError('These settings apply now but could not be kept on this device (storage may be full or blocked).'); }
  }, [update, save]);
  return { preferences, update, save, updateAndSave, saveError, persisted: Boolean(key) };
}
