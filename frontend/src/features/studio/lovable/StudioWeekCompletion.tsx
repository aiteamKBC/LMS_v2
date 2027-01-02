import { GuidanceScreenRegistration } from '../ai/GuidanceProvider';
import { useScreenGuidance } from '../ai/guidance';
import { lazy, Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, Award, CheckCircle2, Download, Eye } from 'lucide-react';
import { useAuth } from '@/hooks/useAuth';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import { fetchLearnerCertificateStatus, peekLearnerCertificateStatus, fetchLearnerCertificateTemplate, issueLearnerModuleCertificate, type LearnerCertificateStatus } from '@/api/learnerCertificates';
import { invalidateLearnerReads } from '@/api/learnerRead';
import type { LearnerKind } from '@/api/learnerDetail';
import type { CanonicalWeek } from '@/api/weeklyLearning';
import CertificateVerificationPage, { type CertificatePresentation } from '@/pages/certificates/verify/page';
import { studioWeekHref } from '../learning/model';
import { StudioLoading } from '../shared/StudioLoading';
import { useReferenceStudio } from './context';
import { useVisibleResource } from './useVisibleResource';
import { StudioDialog } from './StudioDialog';
import { Topo } from './Art';
import { studioWeeklyCertificateDesign } from '../certificate/studioWeeklyCertificateDesign';

const DevelopmentCertificate = import.meta.env.DEV ? lazy(() => import('./DevelopmentWeekCertificate')) : null;
const action = 'inline-flex items-center justify-center gap-2 rounded-full border border-primary/20 bg-card px-5 py-3 text-sm font-semibold text-primary transition hover:bg-sage disabled:opacity-50';
const incompleteWeek = "You haven't completed this week yet. Complete all required activities for this week, except posters, before requesting your certificate.";

export function StudioWeekCompletion({ week, nextWeek, developmentPreview }: {
  week: CanonicalWeek; nextWeek?: CanonicalWeek; developmentPreview: boolean;
}) {
  const { identity } = useReferenceStudio();
  const { ref, visible } = useVisibleResource();
  const { context: guidance } = useScreenGuidance();
  if (!identity || !week.weekId) return null;
  return <section ref={ref}>
    {developmentPreview && DevelopmentCertificate
      ? <CompletionLayout week={week} nextWeek={nextWeek} sample><Suspense fallback={<StudioLoading compact label="Loading sample certificate…" />}>
          <DevelopmentCertificate identity={identity} week={week} />
        </Suspense></CompletionLayout>
      : (visible || guidance?.workflow === 'certificate') && <EligibleCompletion key={`${identity.kind}:${identity.id}:${week.moduleId}:${week.weekId}`} identity={identity} week={week} nextWeek={nextWeek} />}
  </section>;
}

function EligibleCompletion({ identity, week, nextWeek }: {
  identity: { kind: LearnerKind; id: string }; week: CanonicalWeek; nextWeek?: CanonicalWeek;
}) {
  const { auth } = useAuth();
  const weekRef = `week:${week.moduleId}:${week.weekId}`;
  const owner = auth.account?.role === 'learner' && String(auth.account.subjectId) === identity.id && auth.account.learnerType === identity.kind;
  const read = useCallback((kind: LearnerKind, id: string, signal?: AbortSignal, fresh?: boolean) => fetchLearnerCertificateStatus(kind, id, weekRef, signal, fresh), [weekRef]);
  const peek = useCallback((kind: LearnerKind, id: string) => peekLearnerCertificateStatus(kind, id, weekRef), [weekRef]);
  // Navigation follows required-activity eligibility, independently of issuance.
  // Request Certificate still performs its own fresh check before any write.
  const status = useLiveLearnerRead(identity.kind, identity.id, !owner || !!nextWeek, read, peek);
  const [checked, setChecked] = useState<LearnerCertificateStatus | null>(null);
  const [stage, setStage] = useState<'idle' | 'checking' | 'issuing'>('idle');
  const pending = useRef<AbortController | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    setChecked(null); setStage('idle'); setError('');
    return () => { pending.current?.abort(); pending.current = null; };
  }, [auth.account?.id, owner]);
  const data = owner ? checked : status.data;
  const certificate = data?.certificate;
  const eligible = data?.eligibility?.eligible === true;
  const issue = async () => {
    if (!owner || certificate || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setStage('checking'); setError('');
    try {
      const result = await fetchLearnerCertificateStatus(identity.kind, identity.id, weekRef, controller.signal, true);
      if (controller.signal.aborted) return;
      if (!result.configured || !result.template || !result.eligibility) throw new Error('Weekly certificate eligibility is unavailable. Please try again.');
      if (!result.eligibility.eligible) { setError(incompleteWeek); return; }
      if (result.certificate) { setChecked(result); return; }
      setStage('issuing');
      const template = await fetchLearnerCertificateTemplate(identity.kind, identity.id, controller.signal, true);
      if (controller.signal.aborted) return;
      const issued = await issueLearnerModuleCertificate(identity.kind, identity.id, weekRef, template.csrfToken ?? '');
      if (!issued.certificate?.verificationToken) throw new Error('The certificate could not be confirmed. Please try again.');
      invalidateLearnerReads();
      if (!controller.signal.aborted) setChecked({ ...result, certificate: issued.certificate });
    } catch (failure) {
      if (!controller.signal.aborted) {
        const message = failure instanceof Error ? failure.message : 'Could not request the certificate. Please try again.';
        setError(message === 'Learner is not eligible for this module certificate yet.' ? incompleteWeek : message);
      }
    } finally {
      if (pending.current === controller) pending.current = null;
      if (!controller.signal.aborted) setStage('idle');
    }
  };
  if (owner && !certificate) return <><GuidanceScreenRegistration workflow="certificate" page="Week Overview" step={stage === 'idle' ? 'Request weekly certificate' : 'Checking certificate request'} priority={-15}
    state={error ? 'blocked' : stage === 'idle' ? 'available' : 'loading'} next="certificate-request"
    errors={error ? ['Review the certificate eligibility or request error shown on the page.'] : []}
    actions={[{ target: 'certificate-request', label: 'Request Certificate', enabled: stage === 'idle', instruction: 'Select Request Certificate yourself when ready. The server checks the required activities and eligibility; the guide never issues a certificate.' }]} /><div className="rounded-2xl border border-primary/15 bg-sage p-6 sm:p-8">
    <Award className="text-primary" size={32} /><h3 className="mt-4 font-display text-2xl">Your weekly certificate</h3>
    <p className="mt-3 text-sm text-muted-foreground">Request your certificate after completing all required activities for this week. Posters are excluded.</p>
    <button type="button" className={`${action} mt-5`} disabled={stage !== 'idle'} data-studio-guide="certificate-request" onClick={() => void issue()}>{stage === 'checking' ? 'Checking completion…' : stage === 'issuing' ? 'Requesting certificate…' : 'Request Certificate'}</button>
    {error && <p role="alert" className="mt-3 text-sm">{error}</p>}
  </div>
    {nextWeek && !status.isFetching && !status.error && status.data?.configured && status.data.eligibility?.eligible === true && <ContinueWeekLink week={nextWeek} />}
    {nextWeek && status.error && !error && <p role="alert" className="mt-3 text-sm">Could not check next-week availability. <button className="underline" onClick={status.refresh}>Retry next-week check</button></p>}
  </>;
  if (status.loading) return <StudioLoading compact label="Checking weekly certificate eligibility…" />;
  if (status.error || status.data?.configured === false) return <p role="alert" className="rounded-lg border p-4 text-sm">{status.error || 'Weekly certificate eligibility is unavailable.'} <button className="underline" onClick={status.refresh}>Retry certificate check</button></p>;
  if (!eligible) return null;
  return <CompletionLayout week={week} nextWeek={nextWeek}>
    {certificate ? <CertificateVerificationPage certificateToken={certificate.verificationToken} documentDesign={studioWeeklyCertificateDesign} frame={presentation => <IssuedWeekCertificate presentation={presentation} readOnly={!owner} />} />
      : <div className="rounded-2xl border bg-card p-6"><Award className="text-primary" size={32} /><h3 className="mt-4 font-display text-2xl">Your weekly certificate</h3><p className="mt-3 text-sm text-muted-foreground">All required activities for this week are complete. Posters are excluded. Request your certificate to view and download the official copy.</p>
        <p className="mt-4 text-sm">Only the learner can request this certificate.</p>
        {error && <p role="alert" className="mt-3 text-sm">{error}</p>}
      </div>}
  </CompletionLayout>;
}

export function CompletionLayout({ week, nextWeek, children, sample = false }: {
  week: CanonicalWeek; nextWeek?: CanonicalWeek; children: ReactNode; sample?: boolean;
}) {
  return <section aria-label="Week complete" className="relative overflow-hidden rounded-2xl border border-primary/15 bg-sage px-5 py-8 sm:p-10">
    <Topo className="pointer-events-none absolute -left-24 -top-28 h-96 w-96 text-primary" opacity={0.15} />
    <div className="relative grid items-center gap-8 lg:grid-cols-2 lg:gap-12">
      <div><p className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[.18em] text-primary"><CheckCircle2 size={18} />Week complete{sample && ' · Sample'}</p>
        <h2 className="mt-5 font-display text-4xl font-medium leading-tight sm:text-5xl">Congratulations.<br /><span className="italic text-primary">A week well learned.</span></h2>
        <p className="mt-5 font-display text-xl">{week.title}</p>
        <p className="mt-4 max-w-md text-sm leading-relaxed text-muted-foreground">You have completed the required activities in this week’s Learning Points. Take a moment to recognise what you have achieved.</p>
        <div className="mt-6 flex items-center gap-3 border-y border-primary/15 py-4"><Award className="text-primary" size={28} /><div><p className="font-semibold">Weekly achievement</p><p className="text-sm text-muted-foreground">Required Point activities completed · 100%</p></div></div>
      </div><div className="min-w-0">{children}</div>
    </div>
    {nextWeek && <ContinueWeekLink week={nextWeek} />}
  </section>;
}

function ContinueWeekLink({ week }: { week: CanonicalWeek }) {
  return <Link className="relative mt-7 inline-flex items-center gap-3 rounded-full bg-primary px-6 py-3 text-sm font-semibold text-primary-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-primary" to={studioWeekHref(week)}>Continue to next week<ArrowRight size={17} aria-hidden="true" /></Link>;
}

function IssuedWeekCertificate({ presentation: p, readOnly }: { presentation: CertificatePresentation; readOnly: boolean }) {
  const [open, setOpen] = useState(false);
  return <div className="rounded-2xl border bg-card p-5 shadow-sm">
    <GuidanceScreenRegistration workflow="certificate" page="Week Overview" step="Certificate issued" state="complete" priority={open ? 100 : -15} dialog={open ? 'Weekly certificate' : undefined} next={open ? 'certificate-download' : 'certificate-view'}
      actions={[{ target: 'certificate-view', label: 'View Certificate', instruction: 'Select View Certificate to inspect the issued document.' },
        { target: 'certificate-download', label: 'Download Certificate', enabled: !readOnly && !p.pdfBusy, instruction: 'Use Download Certificate yourself to save the issued document.' }]} />
    {p.documentStyles}{p.printDocument}
    {p.loading ? <StudioLoading compact label="Loading official certificate…" /> : p.error ? <p role="alert">{p.error.message} <button onClick={p.retry} className="underline">Retry</button></p> : p.certificate && <>
      <div className="overflow-hidden rounded-lg border bg-white">{p.preview}</div><h3 className="mt-5 font-display text-xl">Your weekly certificate</h3>
      <div className="mt-4 flex flex-wrap gap-3"><button className={action} data-studio-guide="certificate-view" onClick={() => setOpen(true)}><Eye size={16} />View Certificate</button>
        {!readOnly && <button className={action} disabled={p.pdfBusy} data-studio-guide="certificate-download" onClick={() => void p.downloadPdf()}><Download size={16} />{p.pdfBusy ? 'Preparing PDF…' : 'Download Certificate'}</button>}</div>
      {p.pdfError && <p role="alert" className="mt-3">{p.pdfError}</p>}
      {open && <StudioDialog title="Weekly certificate" onClose={() => setOpen(false)} opaqueBackdrop wide>
        <div className="p-5 pt-12 sm:p-10"><p className="text-xs font-semibold uppercase tracking-widest text-primary">Weekly achievement</p><h2 className="mb-6 mt-2 font-display text-3xl">{p.title}</h2>
          {p.revisionLabel && <p role="status">{p.revisionLabel}</p>}{p.certificate.refreshWarnings?.map(warning => <p key={warning} role="alert">{warning}</p>)}
          {p.preview}<div className="mt-6 flex justify-end">{!readOnly && <button className={action} disabled={p.pdfBusy} data-studio-guide="certificate-download" onClick={() => void p.downloadPdf()}>Download Certificate</button>}</div>{p.pdfError && <p role="alert">{p.pdfError}</p>}
        </div></StudioDialog>}
    </>}
  </div>;
}
