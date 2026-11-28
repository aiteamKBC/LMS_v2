import { useId, useState } from 'react';
import type { LearnerKind } from '@/api/learnerDetail';
import { fetchEvidence, getEvidenceDownloadUrl, uploadEvidence, type EvidenceRecord, type EvidenceTrainingPlanDetails } from '@/api/evidence';
import type { MonthlyAssignment } from '@/api/monthlyAssignment';

const MAX_BYTES = 50 * 1024 * 1024;
const ACCEPT = '.pdf,.doc,.docx,application/pdf,application/msword,application/vnd.openxmlformats-officedocument.wordprocessingml.document';

export function AssignmentAnswerUpload({ kind, learnerId, componentId, details, selected, onSelected, onEvidenceChanged, disabled }: {
  kind: LearnerKind;
  learnerId: string;
  componentId: string;
  details: EvidenceTrainingPlanDetails;
  selected?: MonthlyAssignment['answerFile'];
  onSelected: (file?: MonthlyAssignment['answerFile']) => void;
  onEvidenceChanged: (files: EvidenceRecord[]) => void;
  disabled: boolean;
}) {
  const inputId = useId();
  const [uploading, setUploading] = useState(false);
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState('');

  const upload = async (file: File) => {
    setError('');
    if (!/\.(pdf|docx?)$/i.test(file.name) || file.size < 1 || file.size > MAX_BYTES) {
      setError('Choose a PDF or Word file between 1 byte and 50 MB.');
      return;
    }
    setUploading(true);
    try {
      const saved = await uploadEvidence(kind, learnerId, file, componentId, details);
      if (saved.status !== 'approved') {
        setError('The file did not pass the upload scan. Choose another file.');
        return;
      }
      onSelected({ id: saved.id, name: saved.filename });
      try {
        onEvidenceChanged(await fetchEvidence(kind, learnerId, { sectionRef: componentId }));
      } catch {
        // The selected file is already stored; refreshing the portfolio can be retried later.
        setError('The answer file was uploaded, but the file list could not refresh. Reload to see all files.');
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not upload the answer file.');
    } finally {
      setUploading(false);
    }
  };

  const open = async () => {
    if (!selected || opening) return;
    const tab = window.open('', '_blank');
    if (tab) tab.opener = null;
    setOpening(true);
    setError('');
    try {
      const url = await getEvidenceDownloadUrl(kind, learnerId, selected.id);
      if (tab) tab.location.href = url;
      else setError('Allow pop-ups to open the answer file.');
    } catch (reason) {
      tab?.close();
      setError(reason instanceof Error ? reason.message : 'Could not open the answer file.');
    } finally {
      setOpening(false);
    }
  };

  return <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5" aria-label="Upload assignment answer">
    <label htmlFor={inputId} className="block text-sm font-semibold text-slate-900">Or upload your assignment answer</label>
    <p className="mt-1 text-xs leading-5 text-slate-600">PDF or Word, up to 50 MB. A completed upload lets you continue to Evidence. You can write your learning statements before final submission.</p>
    <input id={inputId} type="file" accept={ACCEPT} disabled={disabled || uploading}
      className="mt-3 block w-full rounded-lg border border-slate-200 bg-white p-2 text-sm file:mr-3 file:rounded-md file:border-0 file:bg-primary-50 file:px-3 file:py-2 file:font-semibold file:text-primary-700 disabled:opacity-50"
      onChange={event => { const file = event.target.files?.[0]; if (file) void upload(file); event.target.value = ''; }} />
    {uploading && <p role="status" className="mt-2 text-sm text-slate-600">Uploading and scanning your answer file…</p>}
    {selected && <div className="mt-3 flex flex-wrap items-center gap-3 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm">
      <span className="min-w-0 flex-1 truncate font-semibold text-emerald-900">Answer file: {selected.name}</span>
      <button type="button" disabled={opening} onClick={() => void open()} className="font-semibold text-primary-700 underline disabled:opacity-50">{opening ? 'Opening…' : 'Open file'}</button>
      {!disabled && <button type="button" onClick={() => onSelected(undefined)} className="font-semibold text-slate-700 underline">Remove from answer</button>}
    </div>}
    {selected && !disabled && <p className="mt-1 text-xs text-slate-600">Removing it from the answer keeps the uploaded file in your evidence library. You can delete it there before submitting.</p>}
    {error && <p role="alert" className="mt-2 text-sm font-medium text-red-700">{error}</p>}
  </section>;
}
