import { createContext } from 'react';

/** Presentation/reader capability only; never grants a learning action. */
export const StudioContext = createContext({ enabled: false, preview: false, accountId: null as number | null });

export function studioHref(href: string): string {
  const [pathAndSearch, hash] = href.split('#', 2);
  const [path, query] = pathAndSearch.split('?', 2);
  const parameters = new URLSearchParams(query);
  parameters.set('studio', '1');
  return `${path}?${parameters}${hash ? `#${hash}` : ''}`;
}
