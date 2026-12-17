/** Presentation only. Actions remain in the existing validated action envelope. */
export type ResponseItem = { id: string; title: string; context?: string; status?: string; detail?: string };
export type ResponseBlock =
  | { kind: 'markdown'; text: string }
  | { kind: 'progress'; title: string; completed: number | null; total: number | null; percent: number | null; note?: string; unit?: string }
  | { kind: 'metrics'; title: string; items: { label: string; value: number | null; unit: string }[]; note?: string }
  | { kind: 'items'; title: string; variant: 'assignment' | 'meeting' | 'status'; items: ResponseItem[]; note?: string }
  | { kind: 'certificate'; title: string; status: string; completed: number | null; total: number | null; percent: number | null; missing: string[]; issued: boolean }
  | { kind: 'steps'; title: string; steps: string[]; note?: string };

const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);
const text = (v: unknown): v is string => typeof v === 'string' && v.length <= 16000;
const number = (v: unknown) => v === null || (typeof v === 'number' && Number.isFinite(v));
const keys = (v: Record<string, unknown>, allowed: string[]) => Object.keys(v).every(k => allowed.includes(k));
export function isResponseBlock(v: unknown): v is ResponseBlock {
  if (!record(v)) return false;
  if (v.kind === 'markdown') return text(v.text) && keys(v, ['kind', 'text']);
  if (!text(v.title) || (v.note !== undefined && !text(v.note))) return false;
  if (v.kind === 'progress' || v.kind === 'certificate') {
    if (![v.completed, v.total, v.percent].every(number)) return false;
    if (v.kind === 'progress') return (v.unit === undefined || text(v.unit)) && keys(v, ['kind', 'title', 'completed', 'total', 'percent', 'note', 'unit']);
    return text(v.status) && typeof v.issued === 'boolean' && Array.isArray(v.missing) && v.missing.length <= 100 && v.missing.every(text)
      && keys(v, ['kind', 'title', 'status', 'completed', 'total', 'percent', 'missing', 'issued']);
  }
  if (v.kind === 'steps') return Array.isArray(v.steps) && v.steps.length <= 30 && v.steps.every(text) && keys(v, ['kind', 'title', 'steps', 'note']);
  if (!Array.isArray(v.items) || v.items.length > 100) return false;
  if (v.kind === 'metrics') return v.items.every(item => record(item) && text(item.label) && number(item.value) && text(item.unit)
    && keys(item, ['label', 'value', 'unit'])) && keys(v, ['kind', 'title', 'items', 'note']);
  return v.kind === 'items' && ['assignment', 'meeting', 'status'].includes(String(v.variant)) && v.items.every(item =>
    record(item) && text(item.id) && !!item.id && text(item.title) && ['context', 'status', 'detail'].every(k => item[k] === undefined || text(item[k]))
    && keys(item, ['id', 'title', 'context', 'status', 'detail'])) && keys(v, ['kind', 'title', 'variant', 'items', 'note']);
}
