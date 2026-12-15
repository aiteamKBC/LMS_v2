import { useEffect, useRef } from 'react';
import { useStudioReminders } from '../reminders/context';
import { useStudioCoaching } from '../coaching/context';
import type { IntelligenceDestination } from './intelligence';
import type { ResponseBlock } from './responseTypes';

type Reply = { text: string; destinations: IntelligenceDestination[]; blocks: ResponseBlock[] };
/** Ask existing providers to refresh; present their canonical action decisions.
 * Never mark reminders read, book a meeting or recompute a due/overdue rule.
 */
export function useReminderAnswer() {
  const reminders = useStudioReminders();
  const coaching = useStudioCoaching();
  const waiting = useRef<{ resolve: (value: Reply) => void; reject: (error: Error) => void; cleanup: () => void } | null>(null);
  useEffect(() => {
    const pending = waiting.current;
    if (!pending || !reminders || reminders.loading) return;
    const active = reminders.items.filter(row => ['action-required', 'missed', 'overdue'].includes(row.status));
    const lines = active.length ? active.slice(0, 8).map(row => `${row.title}: ${row.statusLabel}. ${row.detail}`)
      : [reminders.errors.length ? 'Some action information is unavailable.' : 'No outstanding actions are currently shown in Reminders.'];
    if (active.length > 8) lines.push('Showing the first eight. Open Reminders for the rest.');
    if (reminders.errors.length) lines.push(...reminders.errors);
    lines.push('Open Reminders to review the existing actions. Nothing has been marked read or completed.');
    pending.cleanup(); waiting.current = null;
    pending.resolve({ text: lines.join('\n'), destinations: ['reminders'], blocks: active.length ? [
      { kind: 'items', title: 'Outstanding actions', variant: 'status', items: active.slice(0, 8).map(row => ({ id: row.id, title: row.title, status: row.statusLabel, detail: row.detail })) },
      { kind: 'markdown', text: lines.slice(Math.min(active.length, 8)).join('\n') },
    ] : [{ kind: 'markdown', text: lines.join('\n') }] });
  }, [reminders]);
  useEffect(() => () => { waiting.current?.cleanup(); waiting.current?.reject(new Error('Answer stopped.')); waiting.current = null; }, []);
  return (signal: AbortSignal): Promise<Reply> => new Promise((resolve, reject) => {
    if (!reminders) { reject(new Error('Your reminders are unavailable on this screen.')); return; }
    const abort = () => { waiting.current?.cleanup(); waiting.current = null; reject(new DOMException('Aborted', 'AbortError')); };
    if (signal.aborted) { abort(); return; }
    const timer = window.setTimeout(() => { waiting.current?.cleanup(); waiting.current = null; reject(new Error('Your reminders took too long to load. Please retry.')); }, 30000);
    const cleanup = () => { window.clearTimeout(timer); signal.removeEventListener('abort', abort); };
    waiting.current = { resolve, reject, cleanup };
    signal.addEventListener('abort', abort, { once: true });
    coaching?.requestLoad(); reminders.requestLoad(); reminders.refresh();
  });
}
