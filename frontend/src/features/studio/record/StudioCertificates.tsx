import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';
import { fetchLearnerCertificateStatus, fetchLearnerCertificateTemplate, issueLearnerModuleCertificate, issueLearnerProgrammeCertificate, peekLearnerCertificateStatus } from '@/api/learnerCertificates';
import { invalidateLearnerReads, peekLearnerJson } from '@/api/learnerRead';
import type { LearnerKind } from '@/api/learnerDetail';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import CertificateVerificationPage, { type CertificatePresentation } from '@/pages/certificates/verify/page';
import { studioWeeklyCertificateDesign } from '../certificate/studioWeeklyCertificateDesign';
import type { Subject } from '@/pages/learner/my-learning/learningSummary';
import type { StudioLearnerIdentity } from '../learning/useStudioLearning';
import { ReadState, studioCard } from '../progress/StudioProgress';

const peekTemplate = (kind: LearnerKind, id: string) => peekLearnerJson<Awaited<ReturnType<typeof fetchLearnerCertificateTemplate>>>(`/learner_api/certificates/${kind}/${id}/template/?summary=1`);
const actionClass = 'rounded-xl border border-[var(--studio-border-strong)] bg-[var(--studio-accent-surface)] px-4 py-3 text-sm font-semibold disabled:opacity-50';

export function StudioCertificates({ identity, subjects, preview, weekRef }: { identity: StudioLearnerIdentity; subjects: Subject[]; preview: boolean; weekRef?: string }) {
  const template = useLiveLearnerRead(identity.kind, identity.id, true, fetchLearnerCertificateTemplate, peekTemplate);
  const [moduleRef, setModuleRef] = useState('');
  const refs = [...new Set([...subjects.map(subject => subject.id), ...(template.data?.template?.issuedModuleRefs ?? [])])];
  // The selector is deliberately local to this account-keyed component. A URL or another account cannot supply a certificate token.
  return <section className={studioCard} aria-labelledby="studio-certificates-heading">
    <h2 id="studio-certificates-heading" className="text-xl font-semibold">Certificates</h2>
    <p className="mt-2 text-sm text-[var(--studio-text-muted)]">{weekRef ? 'Complete all required activities in this week’s Points to request your weekly learning certificate. Optional activities do not block it.' : 'Issued learning certificates and eligibility confirmed by Kent Business College. Activity completion alone does not award a qualification.'}</p>
    <ReadState loading={template.loading} error={template.error} retry={template.refresh}>
      {!weekRef && <><label className="mt-5 block text-sm font-semibold" htmlFor="studio-certificate-scope">Course or module</label>
      <select id="studio-certificate-scope" className="mt-2 w-full max-w-full rounded-xl border border-[var(--studio-border-strong)] bg-[var(--studio-surface)] p-3" value={moduleRef} onChange={event => setModuleRef(event.target.value)}>
        <option value="">Programme certificate</option>
        {refs.map(ref => <option key={ref} value={ref}>{subjects.find(subject => subject.id === ref)?.title ?? `Issued module · ${ref}`}</option>)}
      </select></>}
      <CertificateStatus key={weekRef ?? moduleRef} identity={identity} moduleRef={weekRef ?? (moduleRef || undefined)} csrfToken={template.data?.csrfToken ?? ''} preview={preview} />
    </ReadState>
  </section>;
}

function CertificateStatus({ identity, moduleRef, csrfToken, preview }: { identity: StudioLearnerIdentity; moduleRef?: string; csrfToken: string; preview: boolean }) {
  const read = useCallback((kind: LearnerKind, id: string, signal?: AbortSignal, fresh?: boolean) => fetchLearnerCertificateStatus(kind, id, moduleRef, signal, fresh), [moduleRef]);
  const peek = useCallback((kind: LearnerKind, id: string) => peekLearnerCertificateStatus(kind, id, moduleRef), [moduleRef]);
  const status = useLiveLearnerRead(identity.kind, identity.id, true, read, peek);
  const [open, setOpen] = useState(false);
  const [issuing, setIssuing] = useState(false);
  const [issueError, setIssueError] = useState('');
  const certificate = status.data?.certificate;
  const eligibility = status.data?.eligibility;
  const issue = async () => {
    if (preview || issuing || !eligibility?.eligible || certificate || status.error || status.isFetching) return;
    setIssuing(true); setIssueError('');
    try {
      if (moduleRef) await issueLearnerModuleCertificate(identity.kind, identity.id, moduleRef, csrfToken);
      else await issueLearnerProgrammeCertificate(identity.kind, identity.id, csrfToken);
      invalidateLearnerReads();
    } catch (error) { setIssueError(error instanceof Error ? error.message : 'Could not issue the certificate. Please try again.'); }
    finally { setIssuing(false); }
  };
  return <div className="mt-5"><ReadState loading={status.loading} error={status.error} retry={status.refresh}>
    {certificate ? <article className="rounded-xl border border-[var(--studio-brand-border)] bg-[var(--studio-sage-surface)] p-5">
      <p className="text-sm font-semibold text-[var(--studio-sage-ink)]">Issued certificate</p>
      <h3 className="mt-2 text-lg font-semibold">{certificate.snapshot.certificateTitle || status.data?.template?.title || 'Learning certificate'}</h3>
      <p className="mt-2 break-words">{certificate.moduleTitle || certificate.snapshot.moduleTitle || certificate.snapshot.programme || 'Programme'}</p>
      <p className="mt-2 text-sm">Issued: {certificate.issuedAt ? new Date(certificate.issuedAt).toLocaleDateString('en-GB') : 'Not recorded'}</p>
      <p className="mt-1 break-words text-sm">Certificate number: {certificate.certificateNumber}</p>
      <button type="button" className={`${actionClass} mt-4`} onClick={() => setOpen(value => !value)} aria-expanded={open}>{open ? 'Close certificate preview' : 'Preview certificate'}</button>
      {!preview && <Link className="ml-4 inline-block py-3 text-sm underline" to={`/verify-certificate/${encodeURIComponent(certificate.verificationToken)}`}>Open certificate verification</Link>}
    </article> : <div className="rounded-xl border border-[var(--studio-border)] p-5">
      <h3 className="font-semibold">No certificate has been issued</h3>
      <p className="mt-2 text-sm">{eligibility ? eligibility.eligible ? 'Eligible to request this certificate.' : 'Not yet eligible for this certificate.' : 'Certificate eligibility is unavailable.'}</p>
      {!!eligibility?.missing.length && <ul className="mt-3 list-disc space-y-1 pl-5 text-sm">{eligibility.missing.map(reason => <li key={reason}>{reason}</li>)}</ul>}
      {!preview && eligibility?.eligible && <button type="button" disabled={issuing || status.isFetching || !csrfToken} className={`${actionClass} mt-4`} onClick={() => void issue()}>{issuing ? 'Requesting certificate…' : 'Request certificate'}</button>}
      {issueError && <p role="alert" className="mt-3">{issueError}</p>}
    </div>}
    {preview && <p className="mt-3 text-sm text-[var(--studio-text-muted)]">Read-only preview. Certificate issuance and PDF generation are available only to the learner.</p>}
    {open && certificate && <CertificateVerificationPage key={certificate.verificationToken} certificateToken={certificate.verificationToken} documentDesign={moduleRef?.startsWith('week:') ? studioWeeklyCertificateDesign : undefined} frame={presentation => <StudioCertificateFrame presentation={presentation} preview={preview} />} />}
  </ReadState></div>;
}

export function StudioCertificateFrame({ presentation: p, preview }: { presentation: CertificatePresentation; preview: boolean }) {
  return <div className="mt-5 min-w-0 space-y-4" aria-label="Official certificate preview">
    {p.documentStyles}
    <ReadState loading={p.loading} error={p.error?.message ?? ''} retry={p.retry}>
      {p.certificate && <>
        <div className="flex flex-wrap items-start justify-between gap-4"><div><h3 className="text-lg font-semibold">{p.title}</h3><p className="mt-1 text-sm">{p.awardTarget} · Awarded {p.awardedOn}</p></div>
          {!preview && <button type="button" disabled={p.pdfBusy} className={actionClass} onClick={() => void p.downloadPdf()}>{p.pdfBusy ? 'Preparing PDF…' : 'Download PDF'}</button>}
        </div>
        {p.revisionLabel && <p role="status" className="rounded-xl bg-[var(--studio-accent-surface)] p-3 text-sm">{p.revisionLabel}. The original award date is retained.</p>}
        {!!p.certificate.refreshWarnings?.length && <div role="alert">{p.certificate.refreshWarnings.map(warning => <p key={warning}>{warning}</p>)}</div>}
        {p.pdfError && <p role="alert">{p.pdfError}</p>}
        <div className="min-w-0 overflow-hidden rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)]">{p.preview}</div>
        {p.printDocument}
      </>}
    </ReadState>
  </div>;
}
