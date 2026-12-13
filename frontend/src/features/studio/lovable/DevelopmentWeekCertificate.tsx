import { useRef, useState } from 'react';
import { Download, Eye } from 'lucide-react';
import type { CanonicalWeek } from '@/api/weeklyLearning';
import type { StudioLearnerIdentity } from '../learning/useStudioLearning';
import { useAuth } from '@/hooks/useAuth';
import { StudioWeeklyCertificateDocument } from '../certificate/StudioWeeklyCertificateDocument';
import { weeklyCertificatePageMm } from '../certificate/weeklyCertificateModel';
import { StudioDialog } from './StudioDialog';
const action = 'inline-flex items-center justify-center gap-2 rounded-full border border-primary/20 bg-card px-4 py-3 text-sm font-semibold text-primary disabled:opacity-50';

/** Dynamically imported only in a local Vite development build. */
export default function DevelopmentWeekCertificate({ identity, week }: { identity: StudioLearnerIdentity; week: CanonicalWeek }) {
  const { auth } = useAuth();
  const owner = auth.account?.role === 'learner' && String(auth.account.subjectId) === identity.id && auth.account.learnerType === identity.kind;
  const learnerName = owner && auth.account?.displayName?.trim() || 'Sample Learner';
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const exportSource = useRef<HTMLDivElement>(null);
  const download = async () => {
    if (!exportSource.current || busy) return;
    setBusy(true); setError('');
    try {
      // Same document and export stack as the verified award, with no API calls.
      const [{ toPng }, { jsPDF }] = await Promise.all([import('html-to-image'), import('jspdf')]);
      await document.fonts?.ready;
      const image = await toPng(exportSource.current, { backgroundColor: '#f9f6ed', cacheBust: true, pixelRatio: 3 });
      const pdf = new jsPDF({ orientation: 'landscape', unit: 'mm', format: weeklyCertificatePageMm, compress: true });
      pdf.addImage(image, 'PNG', 0, 0, ...weeklyCertificatePageMm);
      pdf.save('SAMPLE-weekly-certificate-NOT-VALID.pdf');
    } catch (failure) { setError(failure instanceof Error ? failure.message : 'Could not export the sample certificate.'); }
    finally { setBusy(false); }
  };
  const sampleDocument = <StudioWeeklyCertificateDocument title="Certificate of Completion" bodyText="" learnerName={learnerName}
    programmeName={/^\s*week\s+\d+\b/i.test(week.title) ? week.title : `Week ${week.weekNumber} — ${week.title}`}
    progressLabel="" awardedOn="Not issued" certificateNumber="NOT ISSUED" sample />;
  return <div className="rounded-2xl border border-primary/15 bg-card p-4 shadow-sm sm:p-5">
    <div className="overflow-hidden rounded-lg border bg-white" aria-label="Sample weekly certificate">{sampleDocument}</div>
    <h3 className="mt-5 font-display text-xl">Your weekly certificate</h3><p className="mt-2 text-sm text-muted-foreground">KBC reference design · watermarked sample only</p>
    <div className="mt-5 flex flex-wrap gap-3"><button className={action} onClick={() => setOpen(true)}><Eye size={16} />View Certificate</button><button className={action} disabled={busy} onClick={() => void download()}><Download size={16} />{busy ? 'Preparing sample…' : 'Download Certificate'}</button></div>
    {error && <p role="alert" className="mt-3 text-sm">{error}</p>}
    <div aria-hidden="true" style={{ position: 'fixed', left: -10000, top: 0, width: 1024, pointerEvents: 'none' }}><div ref={exportSource}>{sampleDocument}</div></div>
    {open && <StudioDialog title="Sample weekly certificate" onClose={() => setOpen(false)} opaqueBackdrop wide><div className="p-5 pt-12 sm:p-10">
      <p className="text-xs font-semibold uppercase tracking-widest text-primary">Development preview · no certificate issued</p><h2 className="mb-5 mt-2 font-display text-3xl">A record of your weekly achievement</h2>
      {sampleDocument}<p className="mt-4 text-sm text-muted-foreground">Sample only. No award date, certificate number or verification identifier has been created.</p>
      <button className={`${action} mt-5`} disabled={busy} onClick={() => void download()}>{busy ? 'Preparing sample…' : 'Download Certificate'}</button>{error && <p role="alert">{error}</p>}
    </div></StudioDialog>}
  </div>;
}
