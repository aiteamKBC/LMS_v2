import type { LearnerKind } from '@/api/learnerDetail';

/**
 * Private reading notebook for the signed-in learner account.
 *
 * Backed by the existing `"Learner".reading_workspaces` table through
 * /learner_api/reading-workspaces/. Notes belong to the account and to one
 * server-derived version of the reading; staff previews are refused (403).
 * Display preferences are not part of this contract: they stay in the
 * device-local key shared with Tab View (see readingAccessibility.ts).
 */
export interface ReadingNote {
  id: string;
  text: string;
  passage?: string;
  colour?: 'yellow' | 'green' | 'pink';
  anchor?: ReadingNoteAnchor;
  createdAt?: string;
  updatedAt?: string;
}

/** Exact text location within the server-verified reading version. */
export interface ReadingNoteAnchor {
  surface: string;
  start: number;
  end: number;
  prefix: string;
  suffix: string;
}

export interface ReadingWorkspace {
  componentId: string;
  documentVersion: string;
  revision: number;
  notes: ReadingNote[];
  updatedAt: string | null;
}

export const READING_NOTE_MAX_LENGTH = 500;
export const READING_PASSAGE_MAX_LENGTH = 1000;

export class ReadingWorkspaceConflictError extends Error {
  readonly code: 'revision_conflict' | 'document_version_changed';
  readonly latest: ReadingWorkspace | null;
  constructor(message: string, code: 'revision_conflict' | 'document_version_changed', latest: ReadingWorkspace | null) {
    super(message);
    this.name = 'ReadingWorkspaceConflictError';
    this.code = code;
    this.latest = latest;
  }
}

export class ReadingWorkspaceUnavailableError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = 'ReadingWorkspaceUnavailableError';
    this.status = status;
  }
}

function workspaceUrl(kind: LearnerKind, learnerId: string, componentId: string, document?: string): string {
  return `/learner_api/reading-workspaces/${encodeURIComponent(kind)}/${encodeURIComponent(learnerId)}/${encodeURIComponent(componentId)}/` + (document ? `?document=${encodeURIComponent(document)}` : '');
}

async function parse(response: Response): Promise<Record<string, unknown>> {
  const text = await response.text();
  try {
    const data = text ? JSON.parse(text) : {};
    return data && typeof data === 'object' ? data : {};
  } catch {
    return {};
  }
}

function failure(response: Response, data: Record<string, unknown>): Error {
  const message = typeof data.error === 'string' && data.error
    ? data.error
    : `Your reading notebook is unavailable (${response.status}). Please try again.`;
  if (response.status === 409 && (data.code === 'revision_conflict' || data.code === 'document_version_changed')) {
    return new ReadingWorkspaceConflictError(message, data.code, (data.workspace as ReadingWorkspace | undefined) ?? null);
  }
  return new ReadingWorkspaceUnavailableError(message, response.status);
}

export async function fetchReadingWorkspace(kind: LearnerKind, learnerId: string, componentId: string, signal?: AbortSignal, document?: string): Promise<ReadingWorkspace> {
  const response = await fetch(workspaceUrl(kind, learnerId, componentId, document), {
    credentials: 'include', signal, headers: { 'X-Requested-With': 'XMLHttpRequest' },
  });
  const data = await parse(response);
  if (!response.ok) throw failure(response, data);
  return data as unknown as ReadingWorkspace;
}

export async function saveReadingWorkspace(
  kind: LearnerKind,
  learnerId: string,
  componentId: string,
  edit: { documentVersion: string; revision: number; notes: ReadingNote[] },
  document?: string,
): Promise<ReadingWorkspace> {
  const response = await fetch(workspaceUrl(kind, learnerId, componentId, document), {
    method: 'PUT',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    body: JSON.stringify({
      documentVersion: edit.documentVersion,
      revision: edit.revision,
      notes: edit.notes.map(({ id, text, passage, colour, anchor }) => ({
        id, text, ...(passage ? { passage } : {}), ...(colour ? { colour } : {}), ...(anchor ? { anchor } : {}),
      })),
    }),
  });
  const data = await parse(response);
  if (!response.ok) throw failure(response, data);
  return data as unknown as ReadingWorkspace;
}
