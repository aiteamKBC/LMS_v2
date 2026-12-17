import { useContext, useEffect, useRef, useState } from 'react';
import { coachFetch } from '@/lib/coachFetch';
import { assertComponentUploadAllowed, COMPONENT_UPLOAD_TIMEOUT_MS } from './componentUploadPolicy';
import { FreeCourseVideoSavesContext, PendingVideoFilesContext } from './pendingVideoFiles';

type ImportState = { id: string; status: string; error: string; bunnyUrl?: string };
type VideoSettingsPatch = Record<string, string | number | boolean>;
type ResponseData = { enabled?: boolean; saved?: boolean; import?: ImportState | null; error?: string; scope?: Record<string, string>; savedSettings?: VideoSettingsPatch };

export function CurriculumVideoUpload({ targetKind = 'module', targetId, componentId, title, source, onUploaded, deferUpload = false }: {
  targetKind?: 'module' | 'template' | 'free_course'; targetId?: string; componentId: string;
  title: string; source: string; onUploaded?: (settings: VideoSettingsPatch) => void; deferUpload?: boolean;
}) {
  const [state, setState] = useState<ImportState | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [available, setAvailable] = useState(true);
  const [saved, setSaved] = useState(false);
  const [statusRefresh, setStatusRefresh] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const pendingFiles = useContext(PendingVideoFilesContext);
  const pending = pendingFiles?.files[componentId];
  const scope = useRef<Record<string, string>>({});
  const uploadController = useRef<AbortController | null>(null);
  const editor = useRef({ source, onUploaded });
  editor.current = { source, onUploaded };
  const freeCourse = targetKind === 'free_course';
  const videoSaves = useContext(FreeCourseVideoSavesContext);
  const savedVersion = freeCourse && targetId ? videoSaves[targetId]?.[componentId] || 0 : 0;
  const youtubeAccessNeedsAttention = /youtube.*(?:verification|session|sign-in)/i.test(state?.error || '');
  // `new` is the builder's unsaved route, never a server-side course identity.
  const url = targetId && (!freeCourse || targetId !== 'new')
    ? `/curriculum_api/curriculum/videos/${targetKind}/${encodeURIComponent(targetId)}/${encodeURIComponent(componentId)}/` : '';
  const accept = (data: ResponseData) => {
    if (data.scope) scope.current = data.scope;
    setSaved(data.saved !== false);
    setState(data.import || null);
  };
  const acceptRef = useRef(accept);
  acceptRef.current = accept;
  useEffect(() => {
    setState(null); setError(''); setSaved(false); setAvailable(true);
    scope.current = {};
    if (!url) { setRefreshing(false); return; }
    let disposed = false;
    const controller = new AbortController();
    const loadStatus = async () => {
      setRefreshing(true);
      try {
        const response = await coachFetch(url, { signal: controller.signal });
        const data = await response.json() as ResponseData;
        if (disposed) return;
        if (!response.ok) {
          setAvailable(data.enabled !== false);
          setError(data.error || 'Video import status could not be loaded.');
        } else {
          setAvailable(true);
          setError('');
          acceptRef.current(data);
        }
      } catch {
        if (!disposed) setError('Video import status could not be loaded.');
      } finally {
        if (!disposed) setRefreshing(false);
      }
    };
    // Read once on opening, a completed save of this video, or manual refresh.
    void loadStatus();
    return () => { disposed = true; controller.abort(); uploadController.current?.abort(); };
  }, [url, statusRefresh, savedVersion]);
  const upload = async (file: File) => {
    if (!url) return;
    setBusy(true); setError('');
    const controller = new AbortController();
    uploadController.current = controller;
    const originalSource = source;
    const timer = setTimeout(() => controller.abort(), COMPONENT_UPLOAD_TIMEOUT_MS);
    try {
      assertComponentUploadAllowed(file);
      const body = new FormData();
      body.set('title', title);
      for (const key of ['programme_id', 'cohort_id', 'group_id']) if (key in scope.current) body.set(key, scope.current[key]);
      body.set('file', file);
      const response = await coachFetch(url, { method: 'POST', body, signal: controller.signal });
      const data = await response.json() as ResponseData;
      if (controller.signal.aborted) return;
      if (!response.ok) throw new Error(data.error || 'The video could not be imported.');
      acceptRef.current(data);
      if (data.savedSettings) {
        if (editor.current.source === originalSource) editor.current.onUploaded?.(data.savedSettings);
        else setError('The MP4 was saved, but you changed the video source during upload. Your current draft was kept.');
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'The video could not be imported.');
    } finally { clearTimeout(timer); setBusy(false); }
  };
  const chooseFile = (file: File) => {
    try {
      assertComponentUploadAllowed(file);
      if (!file.name.toLowerCase().endsWith('.mp4')) throw new Error('Choose an MP4 video file.');
      setError('');
      if ((deferUpload || !saved || pending) && pendingFiles) pendingFiles.select(componentId, file, source);
      else void upload(file);
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Choose an MP4 video file.'); }
  };
  return <div className="mt-4 space-y-2 rounded-lg border border-background-200 p-3">
    <p className="text-sm font-semibold">Bunny video storage</p>
    <p className="text-xs text-foreground-500">Save starts copying this video to Bunny automatically; the LMS keeps the original link. MP4 uploads are saved for LMS playback and copied to Bunny.</p>
    {(!saved || deferUpload) && <p className="text-xs text-foreground-500">Choose an MP4, then Save to upload it to the LMS and Bunny.</p>}
    <label className="block text-sm">Upload MP4 (up to 300 MB)
      <input aria-label="Upload MP4 to LMS and Bunny" type="file" accept=".mp4,video/mp4" disabled={busy || pending?.uploading || !available || (!pendingFiles && (!url || !saved))} className="mt-1 block w-full text-xs" onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; if (file) chooseFile(file); }} />
    </label>
    {pending && <p role="status" className="text-xs">{pending.file.name} — {pending.uploading ? 'Uploading MP4…' : 'Selected. Save to upload.'}</p>}
    {pending && !pending.uploading && <button type="button" className="text-xs underline" onClick={() => pendingFiles?.remove(componentId)}>Remove selected file</button>}
    {busy && <p role="status" className="text-xs">Saving MP4…</p>}
    {state && <p role="status" className="text-xs">{({ queued: 'Waiting to upload', uploading: 'Uploading to Bunny', processing: 'Bunny is processing the video', ready: 'Stored on Bunny', superseded: 'Source changed; the previous copy is retained on Bunny', failed: 'Import failed' } as Record<string, string>)[state.status] || state.status}</p>}
    {url && <button type="button" className="text-xs underline disabled:opacity-50" disabled={refreshing || busy || pending?.uploading}
      aria-busy={refreshing} onClick={() => setStatusRefresh(value => value + 1)}>Refresh video status</button>}
    {(error || pending?.error || state?.error) && <p role="alert" className="text-xs text-red-600">{error || pending?.error || state?.error}</p>}
    {state?.status === 'failed' && <p className="text-xs text-foreground-500">{youtubeAccessNeedsAttention
      ? 'Ask an administrator to check YouTube access before retrying, or choose an MP4 file and save. Saving the same link again does not refresh the YouTube session.'
      : 'Save this video again to retry the Bunny copy.'}</p>}
  </div>;
}
