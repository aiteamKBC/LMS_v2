import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { SharedQuizPicker } from '../free-courses/SharedQuizPicker';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { AppIcon } from '@/components/feature/AppIcon';
import { showCurriculumConfirm } from '@/components/feature/CurriculumSweetAlert';
import { curriculumNavItems } from '@/mocks/navigation';
import {
  CurriculumApiError, createFreeCourseAuthoring, createFreeCourseQuiz, fetchFreeCourseAuthoringCatalogue, fetchFreeCourseAuthoringCourse, unlinkFreeCourseQuiz,
  updateFreeCourseAuthoring, type FreeCourseAuthoringDocument, type FreeCourseAuthoringWeek,
} from '@/lib/curriculumApi';
import { ComponentEditor, WeekComponentRail } from '../shared/components/weekAuthoringLazy';
import { fetchComponentPointsDefaults, uploadWeekComponentResource } from '../week-builder/weekTemplateData';
import type { ModuleComponent } from './moduleAuthoringData';
import { freeCourseComponentChange, freeCourseEditorComponent, freeCourseReturnTo, freeCourseSaveInput, newFreeCourseWeek } from './freeCourseBuilderData';
import { WeekTemplateImportModal } from './WeekTemplateImportModal';
import { FreeCourseVideoSavesContext, FreeCourseVideoScopeContext, PendingVideoFilesContext, usePendingVideoFiles } from '../shared/pendingVideoFiles';
import { COVER_IMAGE_ACCEPT, coverSrcSet } from '../../../lib/coverImage';

const QuizEditor = lazy(() => import('../quiz-xml/edit/QuizEditorPanel').then(module => ({ default: module.QuizEditorPanel })));
const inputClass = 'w-full rounded-lg border border-background-200 bg-white px-3 py-2 text-sm outline-none focus:border-primary-400';
const freeCourseTypes = ['reading', 'video', 'podcast', 'powerpoint', 'quiz', 'assignment'] as const;

/** The course details "+ Free course" passes in before the course exists. */
export interface FreeCourseDraftDetails {
  courseName: string;
  description: string;
  isForSale: boolean;
  price: string;
  coverImageUrl: string;
  /** Empty weeks to open with (from the drawer's Weeks field). */
  weeks?: number;
}

/** `?freeCourse=new`: a course that is not saved yet; the first save creates it. */
export const NEW_FREE_COURSE_ID = 'new';

function newCourseDocument(details?: Partial<FreeCourseDraftDetails>): FreeCourseAuthoringDocument {
  return {
    schemaVersion: '', scope: 'course', revision: '',
    course: {
      courseId: '', courseName: details?.courseName || '', description: details?.description || '',
      coverImageUrl: details?.coverImageUrl || '', displayOrder: 0, courseType: 'free',
      isForSale: Boolean(details?.isForSale), price: details?.isForSale ? details?.price || '' : null, currency: 'GBP',
    },
    weeks: [],
    integrity: { status: 'ok', issues: [], legacyQuizReferenceCount: 0 },
  };
}

function requestKey(prefix: string) {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/**
 * Module Builder tools, backed exclusively by the independent Free Course document.
 * With courseId `new` it opens the same screen for a course that does not exist
 * yet: the backend refuses an empty course, so the first save creates it with
 * its content and the screen moves to the saved course.
 */
export default function FreeCourseBuilder({ courseId }: { courseId: string }) {
  const navigate = useNavigate();
  const location = useLocation();
  const [params] = useSearchParams();
  const isNew = courseId === NEW_FREE_COURSE_ID;
  const returnTo = freeCourseReturnTo(params.get('returnTo'));
  const [stored, setStored] = useState<FreeCourseAuthoringDocument | null>(null);
  const creating = isNew && !stored?.course.courseId;
  const [draft, setDraft] = useState<FreeCourseAuthoringDocument | null>(null);
  const [weekId, setWeekId] = useState('');
  const [componentId, setComponentId] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  const [saving, setSaving] = useState(false);
  const [savedNotice, setSavedNotice] = useState('');
  const [videoSaves, setVideoSaves] = useState<Record<string, Record<string, number>>>({});
  const busy = useRef(false);
  const [quiz, setQuiz] = useState<{ id: number; componentId: string; revision: string } | null>(null);
  const [sharedQuizOpen, setSharedQuizOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [points, setPoints] = useState<Partial<Record<ModuleComponent['type'], number>>>({});
  const videoFiles = usePendingVideoFiles(courseId);
  const dirty = videoFiles.hasPending || Boolean(draft && stored && JSON.stringify(draft) !== JSON.stringify(stored));
  const week = draft?.weeks.find(item => item.freeCourseWeekId === weekId);
  const component = week?.components.find(item => item.id === componentId);

  useEffect(() => {
    if (isNew) {
      const details = (location.state as { freeCourseDraft?: Partial<FreeCourseDraftDetails> } | null)?.freeCourseDraft;
      const empty = newCourseDocument(details);
      const count = Math.min(100, Math.max(1, Math.trunc(Number(details?.weeks) || 1)));
      const weeks = Array.from({ length: count }, (_, index) => newFreeCourseWeek(index));
      setStored(empty);
      setDraft({ ...empty, weeks });
      setWeekId(weeks[0].freeCourseWeekId);
      setLoading(false);
      return undefined;
    }
    const controller = new AbortController();
    setLoading(true);
    setError('');
    fetchFreeCourseAuthoringCourse(courseId, controller.signal).then(document => {
      if (controller.signal.aborted) return;
      setStored(document);
      setDraft(document);
      setWeekId(document.weeks[0]?.freeCourseWeekId || '');
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not load this free course.');
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
    // location.state is read once, when the new course opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [courseId, retry, isNew]);

  useEffect(() => {
    let active = true;
    fetchComponentPointsDefaults().then(value => { if (active) setPoints(value); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  const changeWeek = (id: string, patch: Partial<FreeCourseAuthoringWeek>) => {
    setSavedNotice('');
    setDraft(current => current && ({ ...current, weeks: current.weeks.map(item => item.freeCourseWeekId === id ? { ...item, ...patch } : item) }));
  };
  const changeCourse = (patch: Partial<FreeCourseAuthoringDocument['course']>) => {
    setSavedNotice('');
    setDraft(current => current && ({ ...current, course: { ...current.course, ...patch } }));
  };
  const back = async () => {
    if (busy.current) return;
    if (!dirty) { navigate(returnTo); return; }
    await showCurriculumConfirm({
      title: 'Discard unsaved changes?', text: 'Your changes to this free course have not been saved.',
      confirmButtonText: 'Discard changes', cancelButtonText: 'Keep editing', onConfirm: async () => { navigate(returnTo); },
    });
  };
  const save = async () => {
    if (!draft || !stored || busy.current) return;
    if (!draft.course.courseName.trim()) { setError('Give the course a name.'); return; }
    const price = draft.course.price || '';
    if (draft.course.isForSale && (!/^[0-9]+(?:\.[0-9]{1,2})?$/.test(price.trim()) || Number(price) <= 0 || Number(price) > 99999999.99)) {
      setError('Enter a GBP price between £0.01 and £99,999,999.99, with at most two decimal places.'); return;
    }
    if (!draft.weeks.some(item => item.status === 'active' && item.components.length) || draft.weeks.some(item => item.status === 'active' && !item.components.length)) {
      setError('Each active week needs at least one component, and the course needs at least one active week.'); return;
    }
    busy.current = true;
    setSaving(true);
    setError('');
    try {
      const input = freeCourseSaveInput(stored, draft);
      let saved = creating
        ? await createFreeCourseAuthoring({
          expectedRevision: (await fetchFreeCourseAuthoringCatalogue()).revision,
          clientId: requestKey('course-client'),
          course: input.course,
          weeks: input.weeks,
        }, requestKey('create'))
        : await updateFreeCourseAuthoring(stored.course.courseId || courseId, {
          ...input,
          importVideoComponentIds: component?.type === 'video' && !videoFiles.files[component.id] ? [component.id] : [],
        });
      const savedCourseId = saved.course.courseId;
      const weekIndex = draft.weeks.findIndex(item => item.freeCourseWeekId === weekId);
      const componentIndex = week?.components.findIndex(item => item.id === componentId) ?? -1;
      setStored(saved);
      setDraft(saved);
      setWeekId(saved.weeks[weekIndex]?.freeCourseWeekId || saved.weeks[0]?.freeCourseWeekId || '');
      setComponentId(saved.weeks[weekIndex]?.components[componentIndex]?.id || '');
      const mapping = saved.clientIdMap?.components;
      videoFiles.remapIds(mapping && typeof mapping === 'object'
        ? Object.fromEntries(Object.entries(mapping).filter((entry): entry is [string, string] => typeof entry[1] === 'string')) : {});
      await videoFiles.uploadSaved('free_course', savedCourseId, saved.weeks.flatMap(item => item.components), () => {}, {
        fields: () => ({ expectedRevision: saved.revision }),
        onResponse: data => {
          const document = data.course as FreeCourseAuthoringDocument | undefined;
          if (!document?.revision || document.course.courseId !== savedCourseId) throw new Error('The MP4 response could not confirm the saved course. Reopen the course before retrying.');
          saved = document;
          setStored(document); setDraft(document);
        },
      });
      const savedComponentId = saved.weeks[weekIndex]?.components[componentIndex]?.id;
      if (component?.type === 'video' && savedComponentId) {
        setVideoSaves(previous => ({ ...previous, [savedCourseId]: {
          ...previous[savedCourseId], [savedComponentId]: (previous[savedCourseId]?.[savedComponentId] || 0) + 1,
        } }));
      }
      setSavedNotice('Free course saved');
      if (isNew) {
        // The course exists now: continue on its own address, as Edit components opens it.
        const next = new URLSearchParams(params);
        next.set('freeCourse', savedCourseId);
        navigate(`/curriculum/module-builder?${next.toString()}`, { replace: true });
      }
    } catch (reason) {
      const code = reason instanceof CurriculumApiError && reason.data && typeof reason.data === 'object' && 'code' in reason.data ? reason.data.code : undefined;
      setError(code === 'free_course_writer_disabled'
        ? 'Free course saving is temporarily unavailable. Your draft and selected files have been kept. Try again once saving is enabled.'
        : reason instanceof CurriculumApiError && reason.status === 409 && (!code || code === 'stale_revision')
        ? 'This Free Course changed after you opened it. Your draft is still here. Reopen the course to read the latest version before saving.'
        : reason instanceof Error ? reason.message : 'Could not save this free course. Your draft is still here.');
    } finally { busy.current = false; setSaving(false); }
  };
  const changeComponents = (next: ModuleComponent[]) => {
    if (!week) return;
    for (const item of week.components) if (!next.some(part => part.id === item.id)) videoFiles.remove(item.id);
    changeWeek(week.freeCourseWeekId, { components: next.map((item, index) => {
      const existing = week.components.find(part => part.id === item.id);
      if (existing) return { ...freeCourseComponentChange(existing, item), displayOrder: index };
      const settings = { ...item.settings };
      // A new activity cannot claim another activity's canonical quiz.
      delete settings.linkedQuizId;
      return { id: item.id, freeCourseWeekId: week.freeCourseWeekId, type: item.type,
        title: item.title, description: item.description, expectedOtjh: Math.max(0, Number(item.expectedOtjh) || 0), points: item.points,
        reflectionRequired: item.reflectionRequired, workplaceEvidenceRequired: item.workplaceEvidenceRequired,
        tutorValidationRequired: item.tutorValidationRequired, displayOrder: index, settings };
    }) });
  };
  const openQuiz = async (existingQuizId?: number) => {
    if (!component || !week || !stored || busy.current) return;
    if (dirty) { setError('Save your course changes before opening its quiz.'); return; }
    busy.current = true;
    setSaving(true);
    setError('');
    try {
      let id = Number(component.settings.linkedQuizId || 0);
      let document = stored;
      if (!id) {
        const result = await createFreeCourseQuiz(courseId, { expectedRevision: stored.revision,
          freeCourseWeekId: week.freeCourseWeekId, componentId: component.id, title: component.title,
          ...(existingQuizId ? { quizId: existingQuizId } : {}) });
        id = result.quiz.quiz.id;
        document = result.course;
        setStored(document); setDraft(document);
      }
      setQuiz({ id, componentId: component.id, revision: document.revision });
    } catch (reason) {
      if (existingQuizId) throw reason;
      setError(reason instanceof Error ? reason.message : 'Could not open the quiz.');
    }
    finally { busy.current = false; setSaving(false); }
  };
  const closeQuiz = async () => {
    setQuiz(null);
    setSaving(true); busy.current = true;
    try {
      const document = await fetchFreeCourseAuthoringCourse(courseId);
      setStored(document); setDraft(document);
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not refresh the course after editing its quiz.'); }
    finally { setSaving(false); busy.current = false; }
  };
  const unlinkQuiz = async () => {
    if (!stored || !component || busy.current) return;
    if (dirty) { setError('Save your course changes before unlinking its quiz.'); return; }
    await showCurriculumConfirm({ title: 'Unlink quiz?', text: 'The quiz record is preserved. This activity will no longer open it for learners.',
      confirmButtonText: 'Unlink quiz', cancelButtonText: 'Keep linked', onConfirm: async () => {
        busy.current = true; setSaving(true);
        try {
          const result = await unlinkFreeCourseQuiz(courseId, Number(component.settings.linkedQuizId), { expectedRevision: stored.revision, componentId: component.id });
          setStored(result.course); setDraft(result.course);
        } finally { busy.current = false; setSaving(false); }
      } });
  };
  const uploadCover = async (file?: File) => {
    if (!file) return;
    if (!file.type.startsWith('image/') || file.size > 1024 * 1024) { setError('Choose an image under 1 MB.'); return; }
    try {
      const value = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader(); reader.onload = () => resolve(String(reader.result)); reader.onerror = () => reject(new Error('Could not read the image.')); reader.readAsDataURL(file);
      });
      changeCourse({ coverImageUrl: value });
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not read the image.'); }
  };

  // Same layout as the module editor in Module Builder (header with totals,
  // Course structure, week editor, Week readiness, save bar), on the free
  // course's own data. Module-only parts (programme, KSB source, Teams, Week
  // Points, Sessions & Recordings) are not shown: free courses have none.
  const totalComponents = draft?.weeks.reduce((sum, item) => sum + item.components.length, 0) || 0;
  const totalOtjh = draft?.weeks.reduce((sum, item) => sum + item.components.reduce((hours, part) => hours + Number(part.expectedOtjh || 0), 0), 0) || 0;
  const totalPoints = draft?.weeks.reduce((sum, item) => sum + item.components.reduce((points, part) => points + Number(part.points || 0), 0), 0) || 0;
  const weekOtjh = week ? week.components.reduce((hours, part) => hours + Number(part.expectedOtjh || 0), 0) : 0;
  const weekPoints = week ? week.components.reduce((points, part) => points + Number(part.points || 0), 0) : 0;
  const readiness = week ? [
    { label: 'Components', ready: week.components.length > 0, value: week.components.length ? `${week.components.length} added` : 'Missing' },
    { label: 'Title', ready: Boolean(week.title.trim()), value: week.title.trim() ? 'Set' : 'Missing' },
    { label: 'Status', ready: week.status === 'active', value: week.status === 'active' ? 'Active' : 'Inactive' },
  ] : [];
  const readyPercent = readiness.length ? Math.round(readiness.filter(item => item.ready).length / readiness.length * 100) : 0;
  const metrics = [
    { label: 'Weeks', value: String(draft?.weeks.length || 0), icon: 'ri-stack-line' },
    { label: 'Components', value: String(totalComponents), icon: 'ri-layout-grid-line' },
    { label: 'OTJH', value: totalOtjh.toFixed(1), icon: 'ri-time-line' },
    { label: 'Points', value: String(totalPoints), icon: 'ri-trophy-line' },
  ];
  const statusText = saving ? 'Saving...' : creating ? 'Not saved yet: add at least one component, then create the course' : dirty ? 'Unsaved changes' : savedNotice || 'All changes saved';
  const addWeek = () => {
    if (!draft) return;
    const next = newFreeCourseWeek(draft.weeks.length);
    setDraft({ ...draft, weeks: [...draft.weeks, next] }); setWeekId(next.freeCourseWeekId); setComponentId('');
  };

  return <PendingVideoFilesContext.Provider value={videoFiles}><FreeCourseVideoScopeContext.Provider value={stored?.course.courseId || courseId}><FreeCourseVideoSavesContext.Provider value={videoSaves}><WorkspaceShell role="curriculum" roleLabel="Curriculum Designer" navItems={curriculumNavItems} workspaceLabel="Curriculum Studio"
    pageTitle="Module Builder" pageSubtitle={`${draft?.course.courseName || 'Free course'} - authoring workspace`} userName="Rachel Myers" userRole="Curriculum Designer">
    <div className="min-h-[calc(100vh-96px)] bg-background-100 px-3 pb-24 pt-4 sm:px-5 lg:px-6">
      <div className="mx-auto flex max-w-[1840px] flex-col gap-4">
        <div className="rounded-2xl border border-foreground-200/70 bg-background-50 shadow-sm">
          <div className="flex flex-col gap-3 px-4 py-3 xl:flex-row xl:items-center xl:justify-between lg:px-5">
            <div className="flex min-w-0 items-center gap-3">
              <button type="button" disabled={saving} onClick={() => { void back(); }} className="inline-flex h-10 shrink-0 items-center gap-2 rounded-lg bg-primary-600 px-4 text-[12px] font-bold text-white shadow-sm shadow-primary-500/20 transition-smooth hover:bg-primary-700 focus:outline-none focus:ring-2 focus:ring-primary-200 focus:ring-offset-1">
                <AppIcon className="ri-arrow-left-line text-base"></AppIcon>
                Back to free courses
              </button>
              <div className="min-w-0 border-l border-background-200 pl-3">
                <h2 className="max-w-[calc(100vw-180px)] truncate text-lg font-heading font-bold text-foreground-950 lg:max-w-[760px]">{draft?.course.courseName || 'Free course'}</h2>
                <p className="mt-0.5 text-[12px] text-foreground-500">Free course · Independent self-study</p>
              </div>
            </div>
            <div role="group" aria-label="Course totals" className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {metrics.map(metric => (
                <div key={metric.label} className="min-w-[78px] rounded-lg border border-background-200 bg-background-100/50 px-2.5 py-1.5">
                  <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wide text-foreground-400">
                    <AppIcon className={`${metric.icon} text-[12px]`}></AppIcon>{metric.label}
                  </div>
                  <div className="mt-0.5 text-[15px] font-heading font-bold text-foreground-950">{metric.value}</div>
                </div>
              ))}
            </div>
          </div>
          {draft && <fieldset disabled={saving || Boolean(quiz)} className="m-0 grid min-w-0 gap-2 border-0 border-t border-background-200 bg-background-100/30 px-4 py-2.5 sm:grid-cols-2 lg:grid-cols-4 lg:px-5">
            <label className="block min-w-0">
              <span className="mb-1 block text-[9px] font-bold uppercase tracking-wide text-foreground-400">Course name</span>
              <input className={inputClass} placeholder="Name this free course" value={draft.course.courseName} onChange={event => changeCourse({ courseName: event.target.value })} />
            </label>
            <label className="block min-w-0">
              <span className="mb-1 block text-[9px] font-bold uppercase tracking-wide text-foreground-400">Description</span>
              <input className={inputClass} placeholder="What learners get from this course" value={draft.course.description} onChange={event => changeCourse({ description: event.target.value })} />
            </label>
            <div className="min-w-0">
              <span className="mb-1 block text-[9px] font-bold uppercase tracking-wide text-foreground-400">Course pricing</span>
              <div className="flex items-center gap-2">
                <label className="flex shrink-0 items-center gap-2 text-[12px] font-semibold text-foreground-800"><input type="checkbox" checked={draft.course.isForSale} onChange={event => changeCourse({ isForSale: event.target.checked })} className="h-4 w-4 accent-primary-600" />For sale</label>
                {draft.course.isForSale
                  ? <input className={inputClass} aria-label="Price (GBP)" placeholder="Price in £, e.g. 49.99" inputMode="decimal" value={draft.course.price || ''} onChange={event => changeCourse({ price: event.target.value })} />
                  : <span className="text-[11px] text-foreground-500">No sale price</span>}
              </div>
            </div>
            <div className="min-w-0">
              <span className="mb-1 block text-[9px] font-bold uppercase tracking-wide text-foreground-400">Cover image</span>
              <div className="flex items-center gap-2">
                {draft.course.coverImageUrl && <img src={draft.course.coverImageUrl} srcSet={coverSrcSet(draft.course.coverImageUrl)} sizes="56px" alt="Course cover" className="h-9 w-14 shrink-0 rounded object-cover" />}
                <label className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-3 text-[11px] font-bold text-primary-700 hover:bg-primary-100">
                  <AppIcon className="ri-upload-2-line" />{draft.course.coverImageUrl ? 'Change image' : 'Upload image'}
                  <input type="file" accept={COVER_IMAGE_ACCEPT} className="sr-only" onChange={event => { void uploadCover(event.target.files?.[0]); event.target.value = ''; }} />
                </label>
                {draft.course.coverImageUrl && <button type="button" onClick={() => changeCourse({ coverImageUrl: '' })} className="text-[11px] font-semibold text-red-700 underline">Remove</button>}
              </div>
            </div>
          </fieldset>}
        </div>

        {error && <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{error}
          {!draft && !loading && <button type="button" onClick={() => setRetry(value => value + 1)} className="ml-3 underline">Retry</button>}</div>}
        {loading && <p role="status">Loading free course...</p>}

        {draft && <fieldset disabled={saving || Boolean(quiz)} className="m-0 min-w-0 border-0 p-0">
          <div className="grid items-start gap-4 xl:grid-cols-[360px_minmax(0,1fr)_300px]">
            <aside aria-label="Course structure" className="flex min-h-0 flex-col overflow-hidden rounded-2xl border border-foreground-200/70 bg-background-50 shadow-sm">
              <div className="shrink-0 border-b border-background-200 bg-background-50 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-[13px] font-heading font-bold text-foreground-950">Course structure</h3>
                    <p className="mt-0.5 text-[11px] text-foreground-500">Weeks, in order</p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <button type="button" onClick={() => setImportOpen(true)} title="Add a whole new week, built from a saved week template" className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-2.5 text-[11px] font-bold text-primary-700 transition-smooth hover:bg-primary-100">
                      <AppIcon className="ri-folder-open-line"></AppIcon>
                      From template
                    </button>
                    <button type="button" onClick={addWeek} className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg bg-primary-500 px-3 text-[11px] font-bold text-white transition-smooth hover:bg-primary-600">
                      <AppIcon className="ri-add-line"></AppIcon>
                      Week
                    </button>
                  </div>
                </div>
                <div className="mt-2 grid grid-cols-3 gap-2">
                  {[['Items', String(totalComponents)], ['OTJH', totalOtjh.toFixed(1)], ['Points', String(totalPoints)]].map(([label, value]) => (
                    <div key={label} className="rounded-lg border border-background-200 bg-white px-2.5 py-1.5">
                      <p className="text-[9px] font-bold uppercase tracking-wide text-foreground-400">{label}</p>
                      <p className="text-[13px] font-bold text-foreground-900">{value}</p>
                    </div>
                  ))}
                </div>
              </div>
              <div className="space-y-2 overflow-auto p-3">
                {draft.weeks.length === 0 && <p className="rounded-lg border border-dashed border-background-300 px-3 py-6 text-center text-[12px] text-foreground-500">No weeks yet. Add a week or one from a template.</p>}
                {draft.weeks.map((item, index) => {
                  const open = weekId === item.freeCourseWeekId;
                  const hours = item.components.reduce((sum, part) => sum + Number(part.expectedOtjh || 0), 0);
                  return <div key={item.freeCourseWeekId} className={`overflow-hidden rounded-xl border ${open ? 'border-primary-300 bg-primary-50/40 shadow-sm' : 'border-background-200 bg-white'}`}>
                    <button type="button" aria-expanded={open} onClick={() => { setWeekId(item.freeCourseWeekId); setComponentId(''); }} className="flex w-full items-start gap-2.5 p-3 text-left">
                      <AppIcon className={`${open ? 'ri-arrow-down-s-line' : 'ri-arrow-right-s-line'} mt-1 text-foreground-400`} />
                      <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-primary-600 text-[11px] font-bold text-white">{index + 1}</span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[12.5px] font-bold text-foreground-900">{item.title || `Week ${index + 1}`}</span>
                        <span className="mt-1 block text-[10px] text-foreground-500">{item.components.length} components • {hours.toFixed(1)}h{item.status === 'inactive' ? ' • Inactive' : ''}</span>
                      </span>
                    </button>
                    {open && <div className="border-t border-background-200 bg-white"><WeekComponentRail weekId={weekId} displayWeek={{ id: weekId, title: item.title }}
                      components={item.components.map(freeCourseEditorComponent)} selectedId={componentId || null} onSelectId={id => setComponentId(id || '')}
                      onChange={changeComponents} pointsByType={points} variant="nested" selfStudyOnly allowedTypes={freeCourseTypes} /></div>}
                  </div>;
                })}
              </div>
            </aside>

            <div className="min-w-0 space-y-4">
              {week && <div className="grid gap-3 rounded-2xl border border-foreground-200/60 bg-background-50 px-4 py-3 shadow-sm lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center lg:px-5">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="inline-flex rounded-full bg-primary-100 px-2.5 py-1 text-[10px] font-bold text-primary-700">Week {draft.weeks.indexOf(week) + 1}</span>
                    <span className="rounded-full bg-background-100 px-2.5 py-1 text-[10px] font-bold text-foreground-500">{week.components.length} components</span>
                    <span className="rounded-full bg-emerald-50 px-2.5 py-1 text-[10px] font-bold text-emerald-700">{weekOtjh.toFixed(1)}h OTJH</span>
                  </div>
                  <label className="mt-1.5 block">
                    <span className="mb-1 block text-[9px] font-bold uppercase tracking-wide text-foreground-400">Week title</span>
                    <input className={inputClass} value={week.title} onChange={event => changeWeek(weekId, { title: event.target.value })} />
                  </label>
                </div>
              </div>}
              {component && week ? <ComponentEditor key={component.id} component={freeCourseEditorComponent(component)} displayWeek={{ id: weekId, title: week.title }}
                onChange={patch => changeWeek(weekId, { components: week.components.map(item => item.id === component.id ? freeCourseComponentChange(item, patch) : item) })}
                onBack={() => setComponentId('')} groupOptions={[]} rulePoints={points[component.type as ModuleComponent['type']]}
                weekScope={{ courseType: 'free', programmeId: '', programmeName: '', moduleName: draft.course.courseName }}
                uploadResource={uploadWeekComponentResource} selfStudyOnly canonicalFreeCourse
                quizEditor={<div className="space-y-4 p-4"><label className="block text-sm font-semibold">Title<input className={inputClass} value={component.title} onChange={event => changeWeek(weekId, { components: week.components.map(item => item.id === component.id ? { ...item, title: event.target.value } : item) })} /></label>
                  <button type="button" onClick={() => { void openQuiz(); }} className="rounded-lg bg-primary-600 px-4 py-2 text-sm font-bold text-white">{component.settings.linkedQuizId ? 'Edit quiz' : 'Create quiz'}</button>
                  {!component.settings.linkedQuizId && <button type="button" disabled={dirty || saving || isNew} onClick={() => setSharedQuizOpen(true)} className="ml-2 text-sm text-primary-700 underline">Link existing quiz</button>}
                  {Boolean(component.settings.linkedQuizId) && <button type="button" onClick={() => { void unlinkQuiz(); }} className="ml-2 text-sm text-red-700 underline">Unlink quiz</button>}
                  <label className="flex gap-2 text-sm"><input type="checkbox" checked={Boolean(component.settings.manualUnlock)} onChange={event => changeWeek(weekId, { components: week.components.map(item => item.id === component.id ? { ...item, settings: { ...item.settings, manualUnlock: event.target.checked } } : item) })} />Manual unlock</label>
                </div>} />
                : week && <section className="space-y-4 rounded-2xl border border-foreground-200/60 bg-background-50 p-5 shadow-sm">
                  <div>
                    <p className="text-[11px] font-bold uppercase tracking-[0.14em] text-foreground-400">Week at a glance</p>
                    <p className="mt-1 text-[12px] text-foreground-500">Select a part on the rail to edit it.</p>
                  </div>
                  <div className="grid grid-cols-3 gap-3">
                    {[['Parts', String(week.components.length), 'ri-checkbox-blank-circle-line'], ['OTJH', String(weekOtjh), 'ri-timer-line'], ['Points', String(weekPoints), 'ri-trophy-line']].map(([label, value, icon]) => (
                      <div key={label} className="rounded-xl border border-background-200 bg-white p-4">
                        <AppIcon className={`${icon} text-foreground-500`} />
                        <p className="mt-1 text-2xl font-black text-foreground-950">{value}</p>
                        <p className="text-[10px] font-bold uppercase tracking-wide text-foreground-500">{label}</p>
                      </div>
                    ))}
                  </div>
                  <label className="block text-sm font-semibold">Summary<textarea className={inputClass} rows={4} value={week.summary} onChange={event => changeWeek(weekId, { summary: event.target.value })} /></label>
                  <label className="block text-sm font-semibold">Status<select className={inputClass} value={week.status} onChange={event => changeWeek(weekId, { status: event.target.value as 'active' | 'inactive' })}><option value="active">Active</option><option value="inactive">Inactive</option></select></label>
                  <div className="flex flex-wrap gap-3">
                    {([-1, 1] as const).map(direction => <button type="button" key={direction} disabled={draft.weeks.indexOf(week) + direction < 0 || draft.weeks.indexOf(week) + direction >= draft.weeks.length}
                      className="text-sm text-primary-700 underline disabled:opacity-30" onClick={() => { const next = [...draft.weeks]; const index = next.indexOf(week); [next[index], next[index + direction]] = [next[index + direction], next[index]]; setDraft({ ...draft, weeks: next }); }}>Move week {direction === -1 ? 'up' : 'down'}</button>)}
                    <button type="button" className="text-sm text-red-700 underline" onClick={() => { void showCurriculumConfirm({ title: 'Remove week?', text: `Remove "${week.title}" and its components from this free course?`, confirmButtonText: 'Remove week', cancelButtonText: 'Keep week', onConfirm: async () => {
                      for (const item of week.components) videoFiles.remove(item.id);
                      const weeks = draft.weeks.filter(item => item.freeCourseWeekId !== weekId); setDraft({ ...draft, weeks }); setWeekId(weeks[0]?.freeCourseWeekId || ''); setComponentId('');
                    } }); }}>Remove week</button>
                  </div>
                </section>}
            </div>

            {week && <aside aria-label="Week readiness" className="overflow-hidden rounded-2xl border border-foreground-200/70 bg-background-50 shadow-sm xl:sticky xl:top-4">
              <div className="border-b border-background-200 bg-background-50 p-4">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-[10px] font-bold uppercase tracking-wide text-foreground-400">Week readiness</p>
                    <h3 className="mt-1 truncate text-sm font-heading font-bold text-foreground-950">{week.title || `Week ${draft.weeks.indexOf(week) + 1}`}</h3>
                  </div>
                  <span className={`rounded-full px-2.5 py-1 text-[10px] font-bold ${readyPercent === 100 ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'}`}>{readyPercent}%</span>
                </div>
              </div>
              <div className="space-y-4 p-4">
                <div className="space-y-2">
                  {readiness.map(item => (
                    <div key={item.label} className="flex items-center justify-between gap-3 rounded-lg border border-background-200 bg-background-50 px-3 py-2">
                      <div className="flex items-center gap-2">
                        <span className={`grid h-6 w-6 place-items-center rounded-full ${item.ready ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'}`}>
                          <AppIcon className={item.ready ? 'ri-check-line' : 'ri-error-warning-line'}></AppIcon>
                        </span>
                        <span className="text-[11px] font-bold text-foreground-700">{item.label}</span>
                      </div>
                      <span className="text-[10px] font-semibold text-foreground-500">{item.value}</span>
                    </div>
                  ))}
                </div>
                <div className="grid grid-cols-2 gap-2">
                  {[['Points', String(weekPoints)], ['OTJH', `${weekOtjh.toFixed(1)} h`]].map(([label, value]) => (
                    <div key={label} className="rounded-xl border border-background-200 bg-white p-3">
                      <p className="text-[9px] font-bold uppercase tracking-wide text-foreground-400">{label}</p>
                      <p className="mt-1 text-xl font-black text-foreground-950">{value}</p>
                    </div>
                  ))}
                </div>
                <p className="text-[11px] leading-5 text-foreground-500">Free courses carry no KSB mapping. An active week needs at least one component before the course can be saved.</p>
              </div>
            </aside>}
          </div>
        </fieldset>}

        {draft && <div className="fixed inset-x-0 bottom-0 z-30 border-t border-background-200 bg-white/95 px-4 py-3 shadow-[0_-4px_16px_rgba(15,23,42,0.06)] backdrop-blur lg:left-[240px]">
          <div className="mx-auto flex max-w-[1840px] flex-wrap items-center justify-between gap-3">
            <span role="status" className="inline-flex items-center gap-2 text-[12px] font-semibold text-foreground-600">
              <AppIcon className={saving ? 'ri-loader-4-line animate-spin' : dirty || creating ? 'ri-error-warning-line text-amber-600' : 'ri-checkbox-circle-line text-emerald-600'} />
              {statusText}
            </span>
            <button type="button" disabled={saving || Boolean(quiz)} onClick={() => { void save(); }}
              aria-label={creating ? 'Create free course' : dirty ? 'Save free course' : 'Free course saved'}
              className={`inline-flex h-10 items-center gap-2 rounded-lg px-5 text-[12px] font-bold text-white shadow-sm disabled:opacity-50 ${dirty || creating ? 'bg-primary-600 hover:bg-primary-700' : 'bg-emerald-500 hover:bg-emerald-600'}`}>
              <AppIcon className={dirty || creating ? 'ri-save-3-line' : 'ri-check-line'} />
              {creating ? 'Create free course' : dirty ? 'Save free course' : 'Saved'}
            </button>
          </div>
        </div>}

        {importOpen && draft && <WeekTemplateImportModal courseType="free" scope={{ programmeId: '', programmeName: '' }} onClose={() => setImportOpen(false)} onImport={(template, count) => {
          if (template.components.some(item => item.type === 'live-session')) throw new Error('Choose self-study content for this free course.');
          const added = Array.from({ length: count }, (_, index) => {
            const next = newFreeCourseWeek(draft.weeks.length + index);
            return { ...next, title: template.title, summary: template.summary, learningOutcomes: template.learningOutcomes, legacyCopiedFromWeekId: template.id,
              components: template.components.map((item, componentIndex) => ({
                id: `draft-component:${crypto.randomUUID()}`, freeCourseWeekId: next.freeCourseWeekId, type: item.type,
                title: item.title, description: item.description, expectedOtjh: item.expectedOtjh, points: item.points,
                reflectionRequired: item.reflectionRequired, workplaceEvidenceRequired: item.workplaceEvidenceRequired,
                tutorValidationRequired: item.tutorValidationRequired, displayOrder: componentIndex, settings: { ...item.settings },
              })),
            };
          });
          setDraft({ ...draft, weeks: [...draft.weeks, ...added] }); setWeekId(added[0].freeCourseWeekId); setComponentId(''); setImportOpen(false);
        }} />}
        {sharedQuizOpen && <SharedQuizPicker onClose={() => setSharedQuizOpen(false)} onSelect={openQuiz} />}
        {quiz && <div role="dialog" aria-modal="true" aria-label="Free course quiz editor" className="fixed inset-0 z-50 overflow-y-auto bg-background-100 p-5">
          <Suspense fallback={<p role="status">Loading quiz editor...</p>}><QuizEditor quizId={quiz.id} freeCourseContext={{ courseId, componentId: quiz.componentId, expectedRevision: quiz.revision }} onClose={() => { void closeQuiz(); }} /></Suspense>
        </div>}
      </div>
    </div>
  </WorkspaceShell></FreeCourseVideoSavesContext.Provider></FreeCourseVideoScopeContext.Provider></PendingVideoFilesContext.Provider>;
}
