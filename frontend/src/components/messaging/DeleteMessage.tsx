import { useState } from 'react';
import type { ChatMessage } from '@/api/messaging';
import { useToast } from '@/hooks/useToast';
import { removeMessage } from '@/lib/messagingStore';

const pill = 'min-h-9 rounded-full px-4 font-semibold disabled:opacity-60';

export function DeleteMessage({ threadId, message, onClose }: { threadId: string; message: ChatMessage; onClose: () => void }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);

  const remove = async () => {
    setBusy(true);
    try {
      await removeMessage(threadId, message.id);
      onClose();
    } catch (failure) {
      toast.error('The message was not deleted', failure instanceof Error ? failure.message : 'Please try again.');
      setBusy(false);
    }
  };

  return <div role="group" aria-label="Delete this message?" className="mt-2 flex max-w-md flex-wrap items-center gap-2 rounded-xl border border-[var(--kbc-border)] bg-[var(--kbc-surface)] p-3 text-xs text-foreground-700">
    <span>Delete this message for everyone? They will see that a message was deleted. The college keeps a copy.</span>
    <button type="button" autoFocus disabled={busy} onClick={() => void remove()} className={`${pill} bg-red-700 text-white hover:bg-red-800`}>Delete</button>
    <button type="button" disabled={busy} onClick={onClose} className={`${pill} text-primary-700 hover:bg-primary-50`}>Cancel</button>
  </div>;
}
