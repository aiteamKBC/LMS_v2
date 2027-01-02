import { useState } from 'react';
import { useToast } from '@/hooks/useToast';
import { setBlocked, type ChatTarget } from '@/lib/messagingStore';

const pill = 'min-h-9 rounded-full px-4 text-xs font-semibold disabled:opacity-60';

/** Asks before blocking a classmate. The other learner is not told. */
export function BlockLearner({ target, name, onClose }: { target: ChatTarget; name: string; onClose: () => void }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);

  const block = async () => {
    setBusy(true);
    try {
      await setBlocked(target, true);
      onClose();
    } catch (failure) {
      toast.error('Not blocked', failure instanceof Error ? failure.message : 'Please try again.');
      setBusy(false);
    }
  };

  return <div role="group" aria-label={`Block ${name}?`} className="flex w-full flex-wrap items-center gap-2 text-xs text-foreground-700">
    <span>Stop private messages between you? You will still see each other in the group.</span>
    <button type="button" autoFocus disabled={busy} onClick={() => void block()} className={`${pill} bg-red-700 text-white hover:bg-red-800`}>Block</button>
    <button type="button" disabled={busy} onClick={onClose} className={`${pill} text-primary-700 hover:bg-primary-50`}>Cancel</button>
  </div>;
}
