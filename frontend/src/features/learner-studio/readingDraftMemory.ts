/** Tab-memory drafts survive SPA navigation; source/account keys never cross. */
export const readingEditorDrafts = new Map<string, { note: string; quote: string }>();
const workspaceKeys = new Set<string>();
let bound = false;
const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ''; };
export function updateReadingDraftWarning(scope?: string, dirty?: boolean) {
  if (scope) { if (dirty) workspaceKeys.add(scope); else workspaceKeys.delete(scope); }
  const needed = workspaceKeys.size > 0 || readingEditorDrafts.size > 0;
  if (needed && !bound) window.addEventListener('beforeunload', warn);
  if (!needed && bound) window.removeEventListener('beforeunload', warn);
  bound = needed;
}
export function clearReadingDraftWarning() {
  workspaceKeys.clear(); readingEditorDrafts.clear(); updateReadingDraftWarning();
}
