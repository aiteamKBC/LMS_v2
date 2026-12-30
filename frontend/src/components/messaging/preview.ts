import type { ChatVoice } from '@/api/messaging';
import { clock } from './dates';

export const DELETED = 'This message was deleted';

/** One line for a message in the list of conversations or above a reply. */
export function previewText({ deleted, body, imageCount, voice }: { deleted: boolean; body: string; imageCount: number; voice: ChatVoice | null }) {
  if (deleted) return DELETED;
  if (voice) return `🎤 Voice message (${clock(voice.seconds)})`;
  if (!imageCount) return body;
  return `📷 ${body || (imageCount === 1 ? 'Photo' : `${imageCount} photos`)}`;
}
