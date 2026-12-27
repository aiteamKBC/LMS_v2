import { useEffect, useRef, useState, type RefObject } from 'react';
import { PencilLine } from 'lucide-react';
import type { LearnerKind } from '@/api/learnerDetail';
import { loadLearningReflectionSubmission, type StoredLearningReflectionSubmission } from '@/api/reflectionSubmission';
import { amendAssignmentSubmission, AssignmentAmendmentError } from '@/api/assignmentAmendments';
import { fetchEvidence, uploadEvidence, type EvidenceRecord } from '@/api/evidence';
import { Modal } from '@/pages/users/components/Modal';
import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { formatSystemTimestamp } from '@/lib/format';
import styles from './monthlySubmission.module.css';

function useExpired(expiresAt?: string | null) {
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    const remaining = Date.parse(expiresAt || '') - Date.now();
    setExpired(!Number.isFinite(remaining) || remaining <= 0);
    if (!Number.isFinite(remaining) || remaining <= 0) return;
    // One local UI deadline, with no network read or recurring refresh.
    const timer = window.setTimeout(() => setExpired(true), Math.min(remaining, 2_147_483_647));
    return () => window.clearTimeout(timer);
  }, [expiresAt]);
  return expired;
}

export function AssignmentAmendmentButton({ kind, learnerId, activityId, submission, onSaved }: {
  kind: LearnerKind; learnerId: string; activityId: string;
  submission?: StoredLearningReflectionSubmission | null; onSaved: () => void;
}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const expired = useExpired(submission?.assignmentEdit?.expiresAt);
  return <>
    {submission?.assignmentEdit?.canEdit && !expired && <button ref={trigger} type="button" className={styles.secondary}
      aria-haspopup="dialog" onClick={() => setOpen(true)}><PencilLine size={16} aria-hidden="true" />Edit submission</button>}
    {open && submission && <AssignmentAmendmentDialog kind={kind} learnerId={learnerId} activityId={activityId}
      submission={submission} returnFocusRef={trigger} onClose={() => setOpen(false)}
      onSaved={() => { setOpen(false); onSaved(); }} />}
  </>;
}

function AssignmentAmendmentDialog({ kind, learnerId, activityId, submission: initial, returnFocusRef, onClose, onSaved }: {
  kind: LearnerKind; learnerId: string; activityId: string; submission: StoredLearningReflectionSubmission;
  returnFocusRef: RefObject<HTMLButtonElement | null>; onClose: () => void; onSaved: () => void;
}) {
  const [submission, setSubmission] = useState<StoredLearningReflectionSubmission | null>(null);
  const [answer, setAnswer] = useState('');
  const [files, setFiles] = useState<EvidenceRecord[]>([]);
  const [added, setAdded] = useState<Array<{ id: string; name: string }>>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [filesError, setFilesError] = useState('');
  const [locked, setLocked] = useState(false);
  const running = useRef(false);
  const expired = useExpired(submission?.assignmentEdit?.expiresAt);
  const editable = Boolean(submission?.assignmentEdit?.canEdit && !expired && !locked);
  const dirty = Boolean(submission && (answer !== (submission.assignmentAnswer || '') || added.length));
  const close = () => { if (!busy && (!dirty || window.confirm('Close without saving your answer changes? Uploaded files will remain available.'))) onClose(); };
  const refreshFiles = async () => {
    setFilesError('');
    try { setFiles(await fetchEvidence(kind, learnerId, { sectionRef: activityId })); }
    catch { setFilesError('Could not load uploaded files. Try refreshing the file list.'); }
  };
  useEffect(() => {
    let active = true;
    void loadLearningReflectionSubmission({ learnerKind: kind, learnerId, activityType: 'assignment', activityId,
      assignmentTopicId: initial.assignmentTopicId || '' }, { revalidate: true }).then(saved => {
      if (!active) return;
      if (!saved || saved.id !== initial.id) throw new Error('This submission has changed. Close and reopen the editor.');
      setSubmission(saved); setAnswer(saved.assignmentAnswer || '');
    }).catch(reason => { if (active) setError(reason instanceof Error ? reason.message : 'Could not load this submission.'); })
      .finally(() => { if (active) setLoading(false); });
    void fetchEvidence(kind, learnerId, { sectionRef: activityId }).then(rows => { if (active) setFiles(rows); })
      .catch(() => { if (active) setFilesError('Could not load uploaded files. Try refreshing the file list.'); });
    return () => { active = false; };
  }, [kind, learnerId, activityId, initial.id, initial.assignmentTopicId]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => { if (dirty) { event.preventDefault(); event.returnValue = ''; } };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  const monthly = submission?.monthlyAssignment;
  const retained = [...new Map([...(monthly?.evidence || []), ...(monthly?.answerFile ? [monthly.answerFile] : []),
    ...(monthly?.uploadedPresentation ? [monthly.uploadedPresentation] : [])].map(file => [file.id, file])).values()];
  const included = new Set([...retained, ...added].map(file => file.id));
  const upload = async (file: File) => {
    if (!editable || running.current) return;
    if (file.size < 1 || file.size > 50 * 1024 * 1024) { setError('Choose a file between 1 byte and 50 MB.'); return; }
    running.current = true; setBusy(true); setError('');
    try {
      const result = await uploadEvidence(kind, learnerId, file, activityId, { componentId: activityId, componentTitle: initial.activityTitle, componentType: 'assignment' });
      if (result.status !== 'approved') throw new Error('This file is not ready to attach. Refresh uploaded files to check its status.');
      setAdded(current => [...current, { id: result.id, name: result.filename }]);
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not upload the file.'); }
    finally { running.current = false; setBusy(false); }
  };
  const save = async () => {
    if (!submission || !editable || running.current) return;
    running.current = true; setBusy(true); setError('');
    try {
      await amendAssignmentSubmission({ learnerKind: kind, learnerId, activityId, submissionId: submission.id,
        revision: submission.assignmentEdit!.revision, assignmentAnswer: answer, addedFileIds: added.map(file => file.id) });
      onSaved();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save your changes. Please try again.');
      if (reason instanceof AssignmentAmendmentError && reason.status === 409) setLocked(true);
    } finally { running.current = false; setBusy(false); }
  };
  return <Modal title="Edit submission" onClose={close} dismissible={!busy} returnFocusRef={returnFocusRef}
    footer={<><button type="button" className={styles.secondary} disabled={busy} onClick={close}>Cancel</button>
      <button type="button" className={styles.primary} disabled={!editable || busy || !dirty || added.length > 20} onClick={() => void save()}>{busy ? 'Please wait…' : 'Save changes'}</button></>}>
    {loading ? <LoadingSkeleton label="Loading your submitted assignment…" variant="rows" /> : <div className={styles.amendmentForm}>
      {submission && <p className={styles.amendmentNotice}>{editable
        ? <>You can edit your answer and add files until <strong>{formatSystemTimestamp(submission.assignmentEdit!.expiresAt!, { dateStyle: 'medium', timeStyle: 'short' })} (UK time)</strong>, or until your coach reviews this submission. Saving does not extend this deadline.</>
        : 'Editing is closed. The 24-hour window has ended, your coach has reviewed this submission, or it was updated elsewhere.'}</p>}
      {error && <p role="alert" className={styles.error}>{error}</p>}
      {submission && <>
        <label className={styles.amendmentAnswer}>Assignment answer<textarea rows={12} value={answer} disabled={!editable || busy}
          onChange={event => setAnswer(event.target.value)} /></label>
        <section aria-label="Retained submission files"><h3>Files already submitted</h3>
          <p>Uploaded files are retained and cannot be removed or replaced.</p>
          {retained.length ? <ul>{retained.map(file => <li key={file.id}>{file.name}</li>)}</ul> : <p>No attached files.</p>}
        </section>
        <section aria-label="Add submission files"><h3>Additional files</h3>
          <label>Add a file<input type="file" disabled={!editable || busy || added.length >= 20}
            accept=".pdf,.doc,.docx,.ppt,.pptx,.ppsx,.png,.jpg,.jpeg,.mp4"
            onChange={event => { const file = event.target.files?.[0]; if (file) void upload(file); event.target.value = ''; }} /></label>
          <p>PDF, Word, PowerPoint, images or MP4, up to 50 MB each. Use Save changes to attach the files to this submission.</p>
          {added.length > 0 && <ul>{added.map(file => <li key={file.id}>{file.name} — added</li>)}</ul>}
          {filesError && <p role="alert">{filesError}</p>}
          <button type="button" className={styles.secondary} disabled={busy} onClick={() => void refreshFiles()}>Refresh uploaded files</button>
          {files.filter(file => file.status === 'approved' && !included.has(file.id)).map(file => <div key={file.id} className={styles.amendmentFile}>
            <span>{file.filename}</span><button type="button" className={styles.secondary} disabled={!editable || busy || added.length >= 20}
              onClick={() => setAdded(current => [...current, { id: file.id, name: file.filename }])}>Add to submission</button>
          </div>)}
        </section>
      </>}
    </div>}
  </Modal>;
}
