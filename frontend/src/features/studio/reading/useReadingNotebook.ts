import { useCallback, useEffect, useRef, useState } from 'react';
import type { LearnerKind } from '@/api/learnerDetail';
import {
  fetchReadingWorkspace,
  ReadingWorkspaceConflictError,
  saveReadingWorkspace,
  type ReadingNote,
  type ReadingWorkspace,
} from '@/api/readingWorkspaces';

export type NotebookStatus =
  | 'private' // viewer is not the owning learner: never requested
  | 'loading' | 'ready' | 'saving' | 'saved'
  | 'load-error' | 'save-error' | 'conflict';

export interface ReadingNotebook {
  status: NotebookStatus;
  notes: ReadingNote[];
  message: string;
  /** Latest server copy offered after a conflict. */
  latest: ReadingWorkspace | null;
  save: (notes: ReadingNote[]) => Promise<boolean>;
  retry: () => void;
  acceptLatest: () => void;
}

function newNoteId(): string {
  const random = typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
  return `n-${random}`.slice(0, 64);
}

export function createReadingNote(text: string, passage: string): ReadingNote {
  const note: ReadingNote = { id: newNoteId(), text: text.trim() };
  if (passage.trim()) note.passage = passage.trim();
  return note;
}

/**
 * The signed-in learner's private notebook for one reading.
 *
 * Every change is saved against the revision it was made from. A change made
 * elsewhere in the meantime is reported as a conflict with the latest copy;
 * nothing is overwritten silently. `enabled` is false for any viewer who is
 * not the owning learner, so a preview never requests or writes notes.
 */
export function useReadingNotebook(kind: LearnerKind, learnerId: string, componentId: string, enabled: boolean, document?: string): ReadingNotebook {
  const [workspace, setWorkspace] = useState<ReadingWorkspace | null>(null);
  const [status, setStatus] = useState<NotebookStatus>(enabled ? 'loading' : 'private');
  const [message, setMessage] = useState('');
  const [latest, setLatest] = useState<ReadingWorkspace | null>(null);
  const [reload, setReload] = useState(0);
  const workspaceRef = useRef<ReadingWorkspace | null>(null);
  workspaceRef.current = workspace;

  useEffect(() => {
    if (!enabled) { setStatus('private'); setWorkspace(null); return; }
    const controller = new AbortController();
    setStatus('loading'); setMessage(''); setLatest(null); setWorkspace(null);
    fetchReadingWorkspace(kind, learnerId, componentId, controller.signal, document)
      .then(loaded => { setWorkspace(loaded); setStatus('ready'); })
      .catch(error => {
        if (controller.signal.aborted) return;
        setStatus('load-error');
        setMessage(error instanceof Error ? error.message : 'Your notes could not be loaded.');
      });
    return () => controller.abort();
  }, [kind, learnerId, componentId, enabled, reload, document]);

  const save = useCallback(async (notes: ReadingNote[]) => {
    const current = workspaceRef.current;
    if (!enabled || !current) return false;
    setStatus('saving'); setMessage('');
    try {
      const saved = await saveReadingWorkspace(kind, learnerId, componentId, {
        documentVersion: current.documentVersion, revision: current.revision, notes,
      }, document);
      setWorkspace(saved); setLatest(null); setStatus('saved');
      return true;
    } catch (error) {
      if (error instanceof ReadingWorkspaceConflictError) {
        setLatest(error.latest); setStatus('conflict'); setMessage(error.message);
      } else {
        setStatus('save-error');
        setMessage(error instanceof Error ? error.message : 'Your note could not be saved.');
      }
      return false;
    }
  }, [kind, learnerId, componentId, enabled, document]);

  const retry = useCallback(() => setReload(value => value + 1), []);
  const acceptLatest = useCallback(() => {
    if (latest) { setWorkspace(latest); setLatest(null); setStatus('ready'); setMessage(''); return; }
    // A changed reading version carries no copy: reload the current one.
    setReload(value => value + 1);
  }, [latest]);

  return { status, notes: workspace?.notes ?? [], message, latest, save, retry, acceptLatest };
}
