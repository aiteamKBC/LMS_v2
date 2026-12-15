import { useEffect, useRef, useState } from 'react';
import type { ReadingPreferences } from '@/pages/learner/video-watch/readingAccessibility';
import { clearReadingDraftWarning, updateReadingDraftWarning } from './readingDraftMemory';

export interface ReadingNote { id: string; quote: string; note: string; colour: 'yellow' | 'green' | 'pink'; createdAt?: string; updatedAt?: string }
interface Snapshot { ownerId: number; documentVersion: string; csrfToken: string; revision: number; preferences: ReadingPreferences | null;
  notes: ReadingNote[]; previousVersions: { version: string; notes: number; updatedAt: string }[] }
const unsaved = new Map<string, { notes: ReadingNote[]; preferences: ReadingPreferences | null; revision: number }>();
export const clearReadingWorkspaceDrafts = () => { unsaved.clear(); clearReadingDraftWarning(); };

/** Uses the account session, never a learner ID or the progress/OTJH transports. */
export function useReadingWorkspace({ componentId, source, accountId, preview }: {
  componentId: string; source: string; accountId: number | null; preview: boolean;
}) {
  const scope = JSON.stringify([accountId, componentId, source, preview]);
  const active = useRef(scope); active.current = scope;
  const editVersion = useRef(0);
  const pendingPreferences = useRef<ReadingPreferences | null>(null);
  const [state, setState] = useState<{ scope: string; version: string; snapshot: Snapshot | null; notes: ReadingNote[]; error: string; ready: boolean; saving: boolean; dirty: boolean }>(
    { scope, version: '', snapshot: null, notes: [], error: '', ready: preview, saving: false, dirty: false });
  const [reload, setReload] = useState(0);
  const current = state.scope === scope ? state : { scope, version: '', snapshot: null, notes: [], error: '', ready: preview, saving: false, dirty: false };
  const currentRef = useRef(current); currentRef.current = current;
  const url = (version: string) => `/learner_api/reading/workspace/${encodeURIComponent(componentId)}/?version=${version}`;
  const parse = async (response: Response, version: string): Promise<Snapshot> => {
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || 'Your reading notebook could not be loaded.');
    if (body.ownerId !== accountId || body.documentVersion !== version || !Array.isArray(body.notes) || !Number.isInteger(body.revision)) throw new Error('The notebook response does not match this account and source.');
    return body;
  };
  useEffect(() => {
    const controller = new AbortController();
    editVersion.current = 0;
    pendingPreferences.current = null;
    if (preview) { setState({ scope, version: '', snapshot: null, notes: [], error: '', ready: true, saving: false, dirty: false }); return; }
    setState({ scope, version: '', snapshot: null, notes: [], error: '', ready: false, saving: false, dirty: false });
    if (!accountId) return;
    void (async () => {
      try {
        if (!crypto.subtle) throw new Error('Source verification is unavailable in this browser. Your reading is still available.');
        const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(source));
        const version = Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, '0')).join('');
        const response = await fetch(url(version), { credentials: 'include', cache: 'no-store', signal: controller.signal });
        const snapshot = await parse(response, version);
        const draft = unsaved.get(scope) || (pendingPreferences.current && editVersion.current > 0
          ? { notes: snapshot.notes, preferences: pendingPreferences.current, revision: snapshot.revision } : undefined);
        if (!controller.signal.aborted && active.current === scope) {
          pendingPreferences.current = draft?.preferences || null;
          setState({ scope, version, snapshot: draft ? { ...snapshot, revision: draft.revision, preferences: draft.preferences || snapshot.preferences } : snapshot,
            notes: draft?.notes || snapshot.notes, error: draft && draft.revision !== snapshot.revision ? 'The notebook changed elsewhere. Your unsaved draft is retained; reload to use the server copy.' : '',
            ready: true, saving: false, dirty: !!draft });
        }
      } catch (error) {
        if (!controller.signal.aborted && active.current === scope) setState(previous => ({ ...previous, scope, error: error instanceof Error ? error.message : 'Your notebook could not load.', ready: false }));
      }
    })();
    return () => controller.abort();
    // Identity contains every request input; helpers must not restart in-flight reads on typing.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope, reload]);
  useEffect(() => {
    if (preview || !current.snapshot) return;
    if (current.dirty) {
      unsaved.set(scope, { notes: current.notes, preferences: pendingPreferences.current, revision: current.snapshot.revision });
    } else unsaved.delete(scope);
    updateReadingDraftWarning(scope, current.dirty);
  }, [scope, preview, current.dirty, current.notes, current.snapshot]);
  const changed = (preferences?: ReadingPreferences) => { editVersion.current += 1; if (preferences) pendingPreferences.current = preferences; setState(previous => previous.scope === scope ? { ...previous, dirty: true } : previous); };
  const setNotes = (notes: ReadingNote[]) => { editVersion.current += 1; setState(previous => previous.scope === scope ? { ...previous, notes, dirty: true } : previous); };
  const save = async (preferences: ReadingPreferences) => {
    const sent = currentRef.current;
    if (preview || !sent.ready || !sent.snapshot || sent.saving || !accountId) return false;
    const sentEdits = editVersion.current;
    setState(previous => ({ ...previous, saving: true, error: '' }));
    try {
      const response = await fetch(url(sent.version), { method: 'PUT', credentials: 'include', cache: 'no-store',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': sent.snapshot.csrfToken },
        body: JSON.stringify({ expectedRevision: sent.snapshot.revision, preferences, notes: sent.notes }) });
      const snapshot = await parse(response, sent.version);
      if (active.current !== scope) return false;
      setState(previous => ({ ...previous, snapshot, saving: false,
        notes: previous.notes === sent.notes ? snapshot.notes : previous.notes,
        dirty: editVersion.current !== sentEdits }));
      return true;
    } catch (error) {
      if (active.current === scope) setState(previous => ({ ...previous, saving: false, dirty: true, error: error instanceof Error ? error.message : 'Notebook could not save. Your notes are kept.' }));
      return false;
    }
  };
  const readVersion = async (version: string) => parse(await fetch(url(version), { credentials: 'include', cache: 'no-store' }), version);
  return { ...current, setNotes, changed, save, reload: () => { unsaved.delete(scope); pendingPreferences.current = null; setReload(value => value + 1); }, readVersion };
}
