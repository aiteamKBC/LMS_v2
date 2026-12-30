export const DELETED = 'This message was deleted';

/** One line for a message in the list of conversations or above a reply. */
export function previewText({ deleted, body, imageCount }: { deleted: boolean; body: string; imageCount: number }) {
  if (deleted) return DELETED;
  if (!imageCount) return body;
  return `📷 ${body || (imageCount === 1 ? 'Photo' : `${imageCount} photos`)}`;
}
