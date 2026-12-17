import type { ReadingNote, ReadingNoteAnchor } from '@/api/readingWorkspaces';
import type { ReadingHighlightColour } from '@/pages/learner/video-watch/readingAccessibility';

/** Ephemeral UI state only. Owned by one account/learner/week Reading Room. */
export interface ReadingRoomDraft {
  documents?: Record<string, ReadingRoomDraft>;
  passage?: string;
  passageAnchor?: ReadingNoteAnchor;
  editor?: { draft: string; colour: ReadingHighlightColour; editing: ReadingNote | null; pending: ReadingNote[] | null };
  conversationId?: string;
}

/** Playback position is not activity time and never feeds OTJH or completion. */
export interface RecordingBookmark { source?: string; position?: number; rate?: number; volume?: number }
