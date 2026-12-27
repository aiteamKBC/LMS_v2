import { RecordingButton } from '@/components/feature/RecordingControls';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Download, Eye } from 'lucide-react';
import { loadCoachingPdf } from '@/api/coachingRecordings';
import EvidencePdfDialog from './EvidencePdfDialog';

export default function SavedEvidencePdf({ eventKey, reference, kind, analysisId, onPreviewChange }: {
  eventKey: string; reference?: string; kind: 'transcript' | 'analysis'; analysisId?: string;
  onPreviewChange?: (open: boolean) => void;
}) {
  return <EvidencePdfActions kind={kind} filename={`coaching-${kind}.pdf`} onPreviewChange={onPreviewChange}
    previewFilename={kind === 'transcript' ? 'Coaching session - full transcript.pdf' : 'Coaching session - saved AI report.pdf'}
    loadPdf={signal => loadCoachingPdf(eventKey, kind, reference, analysisId, signal)} />;
}

export function EvidencePdfActions({ kind, filename, previewFilename, loadPdf, onPreviewChange, autoPreview = false }: {
  kind: 'transcript' | 'analysis'; filename: string; loadPdf: (signal: AbortSignal) => Promise<Blob>;
  previewFilename?: string;
  onPreviewChange?: (open: boolean) => void;
  autoPreview?: boolean;
}) {
  const [url, setUrl] = useState('');
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const request = useRef<AbortController | null>(null);
  const objectUrl = useRef('');
  const callback = useRef(onPreviewChange);
  const loader = useRef(loadPdf);
  const autoStarted = useRef(false);
  callback.current = onPreviewChange;
  loader.current = loadPdf;
  useEffect(() => () => {
    request.current?.abort();
    request.current = null;
    if (objectUrl.current) URL.revokeObjectURL(objectUrl.current);
    objectUrl.current = '';
    autoStarted.current = false;
    callback.current?.(false);
  }, []);
  const prepare = useCallback(async () => {
    if (objectUrl.current) return objectUrl.current;
    if (request.current) return '';
    const controller = new AbortController(); request.current = controller;
    setBusy(true); setError('');
    try {
      const blob = await loader.current(controller.signal);
      if (controller.signal.aborted) return '';
      const value = URL.createObjectURL(blob);
      objectUrl.current = value; setUrl(value);
      return value;
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'The PDF could not be prepared.');
      return '';
    } finally {
      if (!controller.signal.aborted) { setBusy(false); request.current = null; }
    }
  }, []);
  useEffect(() => {
    if (!autoPreview || autoStarted.current) return;
    autoStarted.current = true;
    setOpen(true); callback.current?.(true);
    void prepare();
  }, [autoPreview, prepare]);
  const preview = async () => {
    if (open) { setOpen(false); callback.current?.(false); return; }
    setOpen(true); callback.current?.(true);
    await prepare();
  };
  const download = async () => {
    const value = await prepare();
    if (!value) return;
    const anchor = document.createElement('a');
    anchor.href = value; anchor.download = filename;
    document.body.append(anchor); anchor.click(); anchor.remove();
  };
  const button = 'inline-flex items-center gap-1.5 rounded-lg border border-primary-200 px-3 py-2 text-xs font-semibold text-primary-700 disabled:opacity-50';
  return <div aria-label={kind === 'transcript' ? 'Transcript PDF' : 'AI analysis PDF'}>
    <div hidden={open} className={open ? 'hidden' : 'flex flex-wrap gap-2'}>
      <RecordingButton type="button" disabled={busy} className={button} aria-expanded={open} onClick={() => void preview()}>
        <Eye size={13} />Preview PDF</RecordingButton>
      <RecordingButton variant="primary" type="button" disabled={busy} className={`${button} bg-primary-600 text-white`} onClick={() => void download()}><Download size={13} />Download PDF</RecordingButton>
    </div>
    {busy && !open && <p role="status" className="mt-2 text-xs text-foreground-600">Preparing PDF…</p>}
    {error && !open && <p role="alert" className="mt-2 text-xs text-amber-900">{error} Use Preview PDF or Download PDF to retry.</p>}
    {(open || url) && <EvidencePdfDialog open={open} url={url} kind={kind} filename={previewFilename ?? filename} busy={busy} error={error} onRetry={() => void prepare()}
      onClose={() => { setOpen(false); callback.current?.(false); }} onDownload={() => void download()} />}
  </div>;
}
