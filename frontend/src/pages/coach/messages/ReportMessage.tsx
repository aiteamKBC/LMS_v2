import { useId, useState, type FormEvent } from 'react';
import { reportMessage, type ChatMessage, type ReportReason } from '@/api/messaging';
import { useToast } from '@/hooks/useToast';

const REASONS: [ReportReason, string][] = [
  ['bullying', 'Bullying'], ['inappropriate', 'Inappropriate'], ['spam', 'Spam'], ['safety', 'Safety concern'], ['other', 'Other'],
];
const field = 'mt-1 w-full rounded-lg border border-[var(--kbc-border)] bg-[var(--kbc-surface)] px-3 py-2 text-sm text-foreground-900';

export function ReportMessage({ message, onClose }: { message: ChatMessage; onClose: () => void }) {
  const toast = useToast();
  const id = useId();
  const [reason, setReason] = useState<ReportReason>('inappropriate');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      await reportMessage(message.id, reason, note);
      toast.success('Message reported');
      onClose();
    } catch (failure) {
      toast.error('The report was not sent', failure instanceof Error ? failure.message : 'Please try again.');
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} aria-label={`Report a message from ${message.sender}`}
      className="mt-2 w-full max-w-md space-y-3 rounded-xl border border-[var(--kbc-border)] bg-[var(--kbc-surface)] p-3 text-xs text-foreground-700">
      <label htmlFor={`${id}-reason`} className="block font-semibold">Why are you reporting this message?
        <select id={`${id}-reason`} autoFocus value={reason} onChange={event => setReason(event.target.value as ReportReason)} className={field}>
          {REASONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <label htmlFor={`${id}-note`} className="block font-semibold">Note (optional)
        <textarea id={`${id}-note`} dir="auto" rows={2} maxLength={500} value={note} onChange={event => setNote(event.target.value)} className={field} />
      </label>
      <div className="flex gap-2">
        <button type="submit" disabled={busy} className="min-h-9 rounded-full bg-primary-700 px-4 font-semibold text-white hover:bg-primary-800 disabled:opacity-60">Send report</button>
        <button type="button" onClick={onClose} className="min-h-9 rounded-full px-4 font-semibold text-primary-700 hover:bg-primary-50">Cancel</button>
      </div>
    </form>
  );
}
