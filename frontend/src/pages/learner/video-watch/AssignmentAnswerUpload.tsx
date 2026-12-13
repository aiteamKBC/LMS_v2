import { useEffect, useId, useRef, useState } from 'react';
import type { LearnerKind } from '@/api/learnerDetail';
import { getEvidenceDownloadUrl } from '@/api/evidence';
import { importAssignmentAnswer } from '@/api/assignmentAnswer';
import type { MonthlyAssignment } from '@/api/monthlyAssignment';

const MAX_BYTES = 50 * 1024 * 1024;
const ACCEPT = '.pdf,.doc,.docx,application/pdf,application/msword,application/vnd.openxmlformats-officedocument.wordprocessingml.document';

export function AssignmentAnswerUpload({ kind, learnerId, componentId, selected, onSelected, onTextRead, disabled }: {
  kind: LearnerKind;
  learnerId: string;
  componentId: string;
  selected?: MonthlyAssignment['answerFile'];
  onSelected: (file?: MonthlyAssignment['answerFile']) => void;
  onTextRead: (text: string) => boolean;
  disabled: boolean;
}) {
  const inputId = useId();
  const fileInput = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState(false);
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState('');
  const [pendingName, setPendingName] = useState('');
  const [readName, setReadName] = useState('');
  const requestRef = useRef<AbortController | null>(null);
  const latest = useRef({ onTextRead, disabled });
  latest.current = { onTextRead, disabled };

  useEffect(() => {
    requestRef.current?.abort();
    requestRef.current = null;
    setUploading(false); setPendingName(''); setReadName(''); setError('');
    return () => { requestRef.current?.abort(); requestRef.current = null; };
  }, [kind, learnerId, componentId, disabled]);

  const upload = async (file: File) => {
    if (latest.current.disabled || requestRef.current) return;
    setError('');
    if (!/\.(pdf|docx?)$/i.test(file.name) || file.size < 1 || file.size > MAX_BYTES) {
      setError('Choose a PDF or Word file between 1 byte and 50 MB.');
      return;
    }
    setPendingName(file.name);
    setUploading(true);
    const controller = new AbortController();
    requestRef.current = controller;
    let timedOut = false;
    const timeout = window.setTimeout(() => { timedOut = true; controller.abort(); }, 90_000);
    try {
      const text = await importAssignmentAnswer(kind, learnerId, file, controller.signal);
      if (controller.signal.aborted || latest.current.disabled) return;
      if (latest.current.onTextRead(text)) setReadName(file.name);
    } catch (reason) {
      if (requestRef.current === controller && timedOut) setError('Reading this file took too long. Try a PDF with selectable text, or paste your answer.');
      else if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not read the answer file.');
    } finally {
      window.clearTimeout(timeout);
      if (requestRef.current === controller) {
        requestRef.current = null;
        setUploading(false); setPendingName('');
      }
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
    <p className="mt-1 text-xs leading-5 text-slate-600">PDF or Word, up to 50 MB. Text from your file fills the answer below for you to review and save for marking. To attach the original document as evidence, add it in the Evidence step.</p>
    <div className="mt-3 flex w-full items-center gap-3 rounded-lg border border-slate-200 bg-white p-2 text-sm">
      <input ref={fileInput} id={inputId} type="file" accept={ACCEPT} disabled={disabled || uploading}
        className="hidden"
        onChange={event => { const file = event.target.files?.[0]; if (file) void upload(file); event.target.value = ''; }} />
      <button type="button" disabled={disabled || uploading} onClick={() => fileInput.current?.click()}
        className="shrink-0 rounded-xl bg-primary-600 px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-primary-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-500 disabled:shadow-none">Choose file</button>
      <span className="min-w-0 truncate text-slate-700" aria-live="polite">{uploading ? pendingName : readName || selected?.name || 'No file selected'}</span>
    </div>
    {uploading && <p role="status" className="mt-2 text-sm text-slate-600">Reading your answer file… Scanned PDFs may take up to a minute.</p>}
    {readName && !uploading && <p role="status" className="mt-2 text-sm text-emerald-800">Text added to your answer. Review it, then save your draft.</p>}
    {selected && <div className="mt-3 flex flex-wrap items-center gap-3 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm">
      <span className="min-w-0 flex-1 truncate font-semibold text-emerald-900">Answer file: {selected.name}</span>
      <button type="button" disabled={opening} onClick={() => void open()} className="font-semibold text-primary-700 underline disabled:opacity-50">{opening ? 'Opening…' : 'Open file'}</button>
      {!disabled && <button type="button" onClick={() => onSelected(undefined)} className="font-semibold text-slate-700 underline">Remove from answer</button>}
    </div>}
    {selected && !disabled && <p className="mt-1 text-xs text-slate-600">Removing it from the answer keeps the uploaded file in your evidence library. You can delete it there before submitting.</p>}
    {error && <p role="alert" className="mt-2 text-sm font-medium text-red-700">{error}</p>}
  </section>;
}
