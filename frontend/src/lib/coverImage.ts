/**
 * Covers stored by the backend's image pipeline (curriculum_api image_assets)
 * are WebP files named `<content id>-<width>.webp` under /media/images/covers/,
 * written at every width in COVER_WIDTHS. The record keeps the 800px URL; this
 * builds the srcset so a card downloads the width it is drawn at.
 * Any other URL (an external or legacy cover) gets no srcset and loads as-is.
 */
export const COVER_WIDTHS = [400, 800, 1600] as const;

const STORED_COVER = /(\/media\/images\/covers\/[0-9a-f]{32})-\d+\.webp(?=$|\?)/;

/** Image types the cover pickers offer; SVG is refused by the server. */
export const COVER_IMAGE_ACCEPT = 'image/jpeg,image/png,image/webp,image/avif,image/gif,image/bmp';

export function coverSrcSet(url?: string | null): string | undefined {
  if (!url || !STORED_COVER.test(url)) return undefined;
  return COVER_WIDTHS.map(width => `${url.replace(STORED_COVER, `$1-${width}.webp`)} ${width}w`).join(', ');
}
