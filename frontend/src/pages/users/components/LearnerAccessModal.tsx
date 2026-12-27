import { useState } from 'react';
import { changeLearnerAccess, type SuspensionReason } from '@/api/enrolmentUsers';
import type { UserListRow } from '../types';
import { Modal } from './Modal';
import { btnDestructive, btnPrimary, btnSecondary, inputClass } from './ui';

export function LearnerAccessModal({ row, onClose, onSaved }: {
  row: UserListRow;
  onClose: () => void;
  onSaved: (access: 'enabled' | 'suspended') => void;
}) {
  const [reason, setReason] = useState<SuspensionReason | ''>('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const suspend = row.lmsAccess === 'enabled';
  const label = suspend ? 'Suspend LMS access' : 'Restore LMS access';

  async function save() {
    if (busy || (!suspend && row.lmsAccess !== 'suspended')) return;
    if (suspend && !reason) return;
    setBusy(true);
    setError('');
    try {
      const result = await changeLearnerAccess(row.id, suspend && reason
        ? { action: 'suspend', reason } : { action: 'restore' });
      if (result?.id !== row.id || result.lmsAccess !== (suspend ? 'suspended' : 'enabled')) {
        throw new Error('Could not confirm access. Refresh the directory to check this learner.');
      }
      onSaved(result.lmsAccess);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not update LMS access.');
      setBusy(false);
    }
  }

  return <Modal title={label} onClose={onClose} dismissible={!busy} size="max-w-lg" footer={<>
    <button type="button" className={btnSecondary} disabled={busy} onClick={onClose}>Cancel</button>
    <button type="button" className={suspend ? btnDestructive : btnPrimary}
      disabled={busy || (suspend && !reason)} onClick={save}>{busy ? 'Saving…' : label}</button>
  </>}>
    <div className="space-y-3 text-[13px] text-foreground-700">
      <div className="break-words"><strong className="block text-foreground-900">{row.name}</strong>{row.email}</div>
      <p>{suspend
        ? 'This will sign the learner out on all devices and block sign-in until access is restored.'
        : 'This will allow the learner to sign in again. Previous sessions will stay signed out.'}
        {' '}Enrolment, progress and grades will stay unchanged.</p>
      {suspend && <label className="block font-medium">Reason for suspension
        <select required disabled={busy} className={`${inputClass} mt-1`} value={reason}
          onChange={event => setReason(event.target.value as SuspensionReason | '')}>
          <option value="">Select a reason</option>
          <option value="payment">Payment outstanding</option>
          <option value="administrative">Administrative hold</option>
          <option value="other">Other</option>
        </select>
      </label>}
      {error && <p role="alert" className="text-red-600">{error}</p>}
    </div>
  </Modal>;
}
