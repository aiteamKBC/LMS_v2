export type AIAction = { kind: 'activity' | 'point' | 'week'; componentId: string; moduleId: string; weekId: string; label: string };
export type AISource = { id: string; title: string; pointId: string | null; pointTitle: string | null; pointNumber: number | null;
  reference: string; moduleId: string; weekId: string; physicalWeekId: string | null; componentId: string | null; action: AIAction };
export type AIMessage = { role: 'user' | 'assistant'; content: string };
import { isResponseBlock, type ResponseBlock } from './responseTypes';
export type AISelection = { moduleId: string; weekId: string; activityId?: string };
export type AIEvent = { type: 'delta'; text: string } | { type: 'done'; actions: AIAction[]; sources?: AISource[];
  privateFacts?: boolean; destinations?: IntelligenceDestination[]; controls?: string[]; blocks?: ResponseBlock[] } | { type: 'status'; text: string };

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}
export function isAIAction(value: unknown): value is AIAction {
  return record(value) && (value.kind === 'activity' || value.kind === 'point' || value.kind === 'week')
    && ['componentId', 'moduleId', 'weekId', 'label'].every(k => typeof value[k] === 'string' && value[k].length > 0 && value[k].length <= 500)
    && Object.keys(value).every(k => ['kind', 'componentId', 'moduleId', 'weekId', 'label'].includes(k));
}

export function isAISource(value: unknown): value is AISource {
  if (!record(value) || !isAIAction(value.action)) return false;
  const text = (v: unknown): v is string => typeof v === 'string' && v.length > 0 && v.length <= 500;
  const nullable = (v: unknown) => v === null || text(v);
  return text(value.id) && /^S\d+$/.test(value.id) && text(value.title) && text(value.reference)
    && text(value.moduleId) && text(value.weekId) && nullable(value.physicalWeekId) && nullable(value.componentId)
    && nullable(value.pointId) && nullable(value.pointTitle)
    && (value.pointNumber === null || (typeof value.pointNumber === 'number' && Number.isInteger(value.pointNumber) && value.pointNumber > 0))
    && value.action.moduleId === value.moduleId && value.action.weekId === value.weekId
    && (value.componentId === null ? value.action.kind === 'week' : value.action.kind === 'activity' && value.action.componentId === value.componentId);
}

export async function askStudioAI(kind: string, id: string, selection: AISelection | null, messages: AIMessage[],
  signal: AbortSignal, onEvent: (event: AIEvent) => void) {
  const url = `/learner_api/studio/${encodeURIComponent(kind)}/${encodeURIComponent(id)}/ai/`;
  const options = { credentials: 'include' as const, cache: 'no-store' as const, signal };
  const csrf = await fetch(url, options);
  const token: unknown = await csrf.json();
  if (!csrf.ok || !record(token) || typeof token.csrfToken !== 'string') throw new Error('Please sign in again to use Studio AI.');
  const response = await fetch(url, { ...options, method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token.csrfToken },
    body: JSON.stringify({ selection, messages }) });
  if (!response.ok) {
    const error: unknown = await response.json().catch(() => null);
    throw new Error(record(error) && typeof error.error === 'string' ? error.error : 'Studio AI is unavailable. Please retry.');
  }
  if (!response.body) throw new Error('Streaming is unavailable. Please retry.');
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let pending = '', size = 0, finished = false;
  const consume = (line: string) => {
    if (!line.trim()) return;
    const event: unknown = JSON.parse(line);
    if (!record(event) || finished) throw new Error('Studio AI returned an invalid response.');
    if (event.type === 'error') throw new Error(typeof event.message === 'string' ? event.message : 'Studio AI could not finish. Please retry.');
    if ((event.type === 'delta' || event.type === 'status') && typeof event.text === 'string') onEvent({ type: event.type, text: event.text });
    else if (event.type === 'done' && Array.isArray(event.actions) && event.actions.length <= 4 && event.actions.every(isAIAction)
      && (event.sources === undefined || (Array.isArray(event.sources) && event.sources.length <= 4 && event.sources.every(isAISource)))
      && (event.privateFacts === undefined || typeof event.privateFacts === 'boolean')
      && (event.blocks === undefined || (event.privateFacts === true && Array.isArray(event.blocks) && event.blocks.length <= 40 && event.blocks.every(isResponseBlock)))
      && (event.destinations === undefined || (Array.isArray(event.destinations) && event.destinations.length <= 6
        && event.destinations.every(id => intelligenceDestinations.includes(id as IntelligenceDestination))))
      && (event.controls === undefined || (Array.isArray(event.controls) && event.controls.every(id => id === 'weekly-certificate')))) {
      finished = true; onEvent({ type: 'done', actions: event.actions,
        ...(event.sources ? { sources: event.sources as AISource[] } : {}),
        ...(event.privateFacts ? { privateFacts: true } : {}),
        ...(event.blocks ? { blocks: event.blocks as ResponseBlock[] } : {}),
        ...(event.destinations ? { destinations: event.destinations as IntelligenceDestination[] } : {}),
        ...(event.controls ? { controls: event.controls as string[] } : {}) });
    } else throw new Error('Studio AI returned an invalid response.');
  };
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 100000) throw new Error('Studio AI response was too large.');
      pending += decoder.decode(value, { stream: true });
      const lines = pending.split('\n'); pending = lines.pop() ?? '';
      lines.forEach(consume);
    }
    pending += decoder.decode();
    consume(pending);
    if (!finished) throw new Error('The answer was interrupted. Please retry.');
  } finally { await reader.cancel(); reader.releaseLock(); }
}
import { intelligenceDestinations, type IntelligenceDestination } from './intelligence';
