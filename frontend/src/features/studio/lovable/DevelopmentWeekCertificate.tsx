import { useCallback, useRef, useState } from 'react';
import { Download, Eye } from 'lucide-react';
import type { CertificateTemplate } from '@/api/platformAdmin';
import type { CanonicalWeek } from '@/api/weeklyLearning';
import type { StudioLearnerIdentity } from '../learning/useStudioLearning';
import { readLearnerJson, peekLearnerJson } from '@/api/learnerRead';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import { CertificateDocument } from '@/components/feature/CertificateDocument';
import { StudioDialog } from './StudioDialog';
import { StudioLoading } from '../shared/StudioLoading';

type TemplateResponse = { configured: boolean; template: CertificateTemplate | null };
const templateUrl = (kind: string, id: string) => `/learner_api/certificates/${kind}/${encodeURIComponent(id)}/template/`;
const action = 'inline-flex items-center justify-center gap-2 rounded-full border border-primary/20 bg-card px-4 py-3 text-sm font-semibold text-primary disabled:opacity-50';

/** Dynamically imported only in a local Vite development build. */
export default function DevelopmentWeekCertificate({ identity, week }: { identity: StudioLearnerIdentity; week: CanonicalWeek }) {
  const read = useCallback((kind: string, id: string, signal?: AbortSignal, fresh?: boolean) => readLearnerJson<TemplateResponse>(templateUrl(kind, id), { signal, revalidate: fresh }), []);
  const peek = useCallback((kind: string, id: string) => peekLearnerJson<TemplateResponse>(templateUrl(kind, id)), []);
  const template = useLiveLearnerRead(identity.kind, identity.id, true, read, peek);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const exportSource = useRef<HTMLDivElement>(null);
  const download = async () => {
    if (!exportSource.current || busy) return;
    setBusy(true); setError('');
    try {
      // The canonical renderer and A4 export stack, with watermark inside exported DOM.
      const [{ toPng }, { jsPDF }] = await Promise.all([import('html-to-image'), import('jspdf')]);
      const image = await toPng(exportSource.current, { backgroundColor: '#ffffff', cacheBust: true, pixelRatio: 2 });
      const pdf = new jsPDF({ orientation: 'landscape', unit: 'mm', format: 'a4' });
      pdf.addImage(image, 'PNG', 0, 0, 297, 210);
      pdf.save('SAMPLE-weekly-certificate-NOT-VALID.pdf');
    } catch (failure) { setError(failure instanceof Error ? failure.message : 'Could not export the sample certificate.'); }
    finally { setBusy(false); }
  };
  if (template.loading) return <StudioLoading compact label="Loading published certificate template…" />;
  if (template.error || !template.data?.template) return <p role="alert">{template.error || 'No published certificate template is available. A replacement template has not been invented.'} <button onClick={template.refresh} className="underline">Retry template</button></p>;
  const document = <SampleDocument template={template.data.template} week={week} />;
  return <div className="rounded-2xl border border-primary/15 bg-card p-4 shadow-sm sm:p-5">
    <div className="overflow-hidden rounded-lg border bg-white" aria-label="Sample weekly certificate">{document}</div>
    <h3 className="mt-5 font-display text-xl">Your weekly certificate</h3><p className="mt-2 text-sm text-muted-foreground">Published KBC template · watermarked sample only</p>
    <div className="mt-5 flex flex-wrap gap-3"><button className={action} onClick={() => setOpen(true)}><Eye size={16} />View Certificate</button><button className={action} disabled={busy} onClick={() => void download()}><Download size={16} />{busy ? 'Preparing sample…' : 'Download Certificate'}</button></div>
    {error && <p role="alert" className="mt-3 text-sm">{error}</p>}
    <div aria-hidden="true" style={{ position: 'fixed', left: -10000, top: 0, width: 1024, pointerEvents: 'none' }}><div ref={exportSource}>{document}</div></div>
    {open && <StudioDialog title="Sample weekly certificate" onClose={() => setOpen(false)} opaqueBackdrop wide><div className="p-5 pt-12 sm:p-10">
      <p className="text-xs font-semibold uppercase tracking-widest text-primary">Development preview · no certificate issued</p><h2 className="mb-5 mt-2 font-display text-3xl">A record of your weekly achievement</h2>
      {document}<p className="mt-4 text-sm text-muted-foreground">Sample only. No award date, certificate number or verification identifier has been created.</p>
      <button className={`${action} mt-5`} disabled={busy} onClick={() => void download()}>{busy ? 'Preparing sample…' : 'Download Certificate'}</button>{error && <p role="alert">{error}</p>}
    </div></StudioDialog>}
  </div>;
}

function SampleDocument({ template, week }: { template: CertificateTemplate; week: CanonicalWeek }) {
  return <div className="relative overflow-hidden bg-white" data-sample-certificate>
    <CertificateDocument title={template.title} bodyText={template.bodyText} learnerName="Sample Learner" programmeName={`Week ${week.weekNumber} — ${week.title}`} progressLabel="100% (sample)"
      layoutConfig={{ ...template.layoutConfig, showQr: false, showCertificateNumber: false, showAwardDate: false, showOtjHours: false }} />
    <div className="pointer-events-none absolute inset-0 flex rotate-[-24deg] items-center justify-center text-center font-bold text-red-800/65" style={{ fontSize: 'clamp(14px, 3.3vw, 46px)' }} data-certificate-watermark>SAMPLE — NOT VALID</div>
    <p className="absolute inset-x-0 bottom-0 bg-white/95 py-1 text-center font-semibold text-red-900" style={{ fontSize: 'clamp(7px, 1vw, 12px)' }}>DEVELOPMENT PREVIEW · NOT AN ISSUED CERTIFICATE</p>
  </div>;
}
