import { useState } from 'react';
import { Ban } from 'lucide-react';
import { useToast } from '@/hooks/useToast';
import { setBlocked, type ChatTarget } from '@/lib/messagingStore';

const pill = 'min-h-9 rounded-full px-4 text-xs font-semibold disabled:opacity-60';

/** For a conversation between two learners. The other learner is not told. */
export function BlockLearner({ target, name, blocked }: { target: ChatTarget; name: string; blocked: boolean }) {
  const toast = useToast();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);

  const change = async (next: boolean) => {
    setBusy(true);
    try {
      await setBlocked(target, next);
      setAsking(false);
    } catch (failure) {
      toast.error(next ? 'Not blocked' : 'Not unblocked', failure instanceof Error ? failure.message : 'Please try again.');
    } finally {
      setBusy(false);
    }
  };

  if (asking && !blocked) {
    return <div role="group" aria-label={`Block ${name}?`} className="flex w-full flex-wrap items-center gap-2 text-xs text-foreground-700">
      <span>Stop private messages between you? You will still see each other in the group.</span>
      <button type="button" autoFocus disabled={busy} onClick={() => void change(true)} className={`${pill} bg-red-700 text-white hover:bg-red-800`}>Block</button>
      <button type="button" disabled={busy} onClick={() => setAsking(false)} className={`${pill} text-primary-700 hover:bg-primary-50`}>Cancel</button>
    </div>;
  }
  return <button type="button" disabled={busy} onClick={() => (blocked ? void change(false) : setAsking(true))} aria-label={`${blocked ? 'Unblock' : 'Block'} ${name}`}
    className={`${pill} inline-flex shrink-0 items-center gap-1.5 border border-[var(--kbc-border)] text-foreground-700 hover:bg-primary-50`}>
    <Ban size={14} aria-hidden="true" />{blocked ? 'Unblock' : 'Block'}</button>;
}
