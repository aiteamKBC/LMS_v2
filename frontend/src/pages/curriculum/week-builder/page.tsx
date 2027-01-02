import { LoadingControl, LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { CollaborativeField } from '../module-builder/CollaborativeField';
import { componentSessionTitle, type SessionTitleWeek } from '../shared/sessionDisplayTitle';
import { AssignmentTopicsEditor } from '../shared/AssignmentTopicsEditor';
import { componentFileList, legacyComponentFile, serialiseComponentFiles, type ComponentFile } from '@/lib/componentFiles';
import { moduleUploadedFiles, withStoredUploads } from './moduleUploadedFiles';
import { MoveComponentButton } from './MoveComponentButton';
import { Fragment, Suspense, createContext, lazy, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { DndContext, DragOverlay, KeyboardSensor, PointerSensor, closestCenter, pointerWithin, useSensor, useSensors, type CollisionDetection, type DragEndEvent, type DragStartEvent } from '@dnd-kit/core';
import type { WebPoint } from '@/api/webWeekPoints';
import { assignPointComponents, movePointComponents, pointOfComponent } from '../module-builder/weekPointStructure';
import { SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from '@dnd-kit/sortable';
import { restrictToFirstScrollableAncestor, restrictToVerticalAxis } from '@dnd-kit/modifiers';
import { CSS } from '@dnd-kit/utilities';
import DOMPurify from 'dompurify';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { WorkspaceHeroBanner } from '@/components/feature/WorkspaceHeroBanner';
import { AppIcon } from '@/components/feature/AppIcon';
import { roleNavMap } from '@/mocks/navigation';
import { exceptionalDate, exceptionBooked } from '../module-builder/readingWeek';
import { showCurriculumAlert, showCurriculumConfirm } from '@/components/feature/CurriculumSweetAlert';
import { formatHoursMinutes, hoursMinutesToHours, splitHoursMinutes } from '@/lib/format';
import { useLiveRefresh } from '@/hooks/useRefreshOnReturn';
import { mergeWeekTemplates } from './weekTemplateMerge';
// Deck preview below: the same one the learner's page uses, so an author sees
// what the learner will (see UploadedDeckPreview).
import { resolveDocEmbed } from '@/lib/docEmbed';
import { SlideDeckViewer } from '@/components/feature/SlideDeckViewer';
import { type CurriculumGroup } from '@/lib/curriculumApi';
import {
  createEmptyComponent,
  createEmptyWeekTemplate,
  createWeekTemplate,
  deleteWeekTemplate,
  fetchComponentPointsDefaults,
  fetchWeekTemplates,
  fetchWeekTemplateDetail,
  filterQuizzesForScope,
  getComponentDefinition,
  loadCurriculumScope,
  makeAuthoringId,
  recalcWeekTemplate,
  reorderComponents,
  fetchWorkspaceQuizzes,
  toWeekTemplateInput,
  updateWeekTemplate,
  weekTemplateConflict,
  uploadWeekComponentResource,
  fetchModuleStoredUploads,
  type StoredModuleUpload,
  validateWeekComponent,
  weekPaletteGroups,
  weekPaletteTypes,
  weekAutoTitleLabels,
  weekTypeLabel,
  type KsbMapping,
  type ModuleComponent,
  type ModuleComponentType,
  type WeekComponentUploadResult,
  type WeekScope,
  type WeekTemplate,
  type WeekTemplateCourseType,
  type WorkspaceQuizSummary,
} from './weekTemplateData';
import { MEDIA_SOURCE_TYPES, componentLooksUnedited, normaliseVideoSourceType, providerForVideoSourceType, type ComponentSettingValue } from '@/pages/curriculum/module-builder/componentAuthoringModel';
// Round-trip this week's components to Excel for ChatGPT KSB mapping. xlsx is
// dynamically imported inside the helpers, so it stays off this page's bundle.
import { buildKsbMappingPrompt, ksbImportNotice, exportWeekKsbWorkbook, importWeekKsbWorkbook } from '@/pages/curriculum/module-builder/ksbExcel';
import { reviewKsbImport } from '@/pages/curriculum/module-builder/ksbImportReview';
import { KsbExcelPanel } from '@/pages/curriculum/module-builder/KsbExcelPanel';
import { GroupPlacementPanel, type PlacementResult } from './PlaceComponentDrawer';
import { moduleCountForGroup } from '../shared/entities/groupModuleMatch';
import { loadModuleStructure, saveModuleStructure, manualLiveSessionLinkSettings, type LiveSessionDateDrift } from '@/pages/curriculum/module-builder/moduleAuthoringData';
import { liveSessionDriftCause } from '@/pages/curriculum/shared/entities/liveSessionDriftCause';
import { LiveSessionScheduleEditor } from '@/pages/curriculum/module-builder/LiveSessionScheduleEditor';
import { LiveSessionArtifactsPanel, ModuleLiveSessionResults } from '@/pages/curriculum/shared/entities/liveSessionArtifacts';
import { authoredSessionGroups } from '@/pages/curriculum/shared/entities/sessionActivityPresentation';
import { RichTextDraft } from '@/pages/curriculum/module-builder/RichTextEditor';
import { formatDateLabel } from '@/pages/curriculum/shared/entities/model';
import {
  describeRecordingLink,
  isSessionRecording,
  keepRecordingsWithTheirSession,
  linkedRecordingsByPlace,
  linkedRecordingsOf,
  liveSessionsByWeek,
  movingPartnersOf,
  recordingLinkTarget,
  relinkCopiedComponents,
  removeComponentFromWeek,
  withLinkedRecordings,
  withRecordingLink,
  type LinkableModule,
  type RecordingLinkContext,
  type RecordingLinkWeek,
} from '@/pages/curriculum/shared/entities/liveSessionRecordingLink';
import { showFullTextWhenTruncated } from '@/pages/curriculum/shared/entities/truncationTitle';
import { COMPONENT_UPLOAD_MAX_LABEL } from '@/pages/curriculum/shared/componentUploadPolicy';
import { CurriculumVideoUpload } from '@/pages/curriculum/shared/CurriculumVideoUpload';
import { FreeCourseVideoScopeContext, PendingVideoFilesContext, usePendingVideoFiles, withUploadedVideo } from '@/pages/curriculum/shared/pendingVideoFiles';
// Both panels are heavy and only mount when their modal opens — GuidedQuizUpload
// alone pulls in xlsx (~420 kB). Splitting them keeps that weight off the initial
// load of this page and of module-builder, which imports from this module.
const QuizEditorPanel = lazy(() => import('@/pages/curriculum/quiz-xml/edit/QuizEditorPanel').then(m => ({ default: m.QuizEditorPanel })));
const GuidedQuizUpload = lazy(() => import('./GuidedQuizUpload').then(m => ({ default: m.GuidedQuizUpload })));

export type { WeekScope };
export interface GroupOption { key: string; name: string; cohort?: string; cohortId?: string; programmeId?: string; programme?: string; moduleCount?: number }
export type WeekComponentUploader = (componentId: string, file: File, componentType: 'reading' | 'podcast' | 'powerpoint' | 'assignment', topicResource?: boolean) => Promise<WeekComponentUploadResult>;

const curriculumNav = roleNavMap.curriculum;

const KSB_TYPES: KsbMapping['type'][] = ['main', 'secondary', 'possible'];

// The course type is the one structural identity signal on the page.
const COURSE: Record<WeekTemplateCourseType, { label: string; kicker: string; icon: string; text: string; bar: string; soft: string; ring: string }> = {
  paid: { label: 'Paid course', kicker: 'Scoped week', icon: 'ri-vip-crown-2-line', text: 'text-primary-600', bar: 'bg-primary-500', soft: 'bg-primary-50', ring: 'ring-primary-200' },
  free: { label: 'Free course', kicker: 'Open week', icon: 'ri-compass-3-line', text: 'text-emerald-600', bar: 'bg-emerald-500', soft: 'bg-emerald-50', ring: 'ring-emerald-200' },
};

// Categorical palette driven by each component type's own `tone` (from the
// authoring model) — colour on the page always means "kind of learning".
type ToneStyle = { dot: string; marker: string; chip: string; soft: string; border: string; text: string; grip: string };
const TONE: Record<string, ToneStyle> = {
  violet: { dot: 'bg-violet-400', marker: 'bg-violet-500', chip: 'bg-violet-100 text-violet-700', soft: 'bg-violet-50', border: 'border-violet-200', text: 'text-violet-600', grip: 'bg-violet-400/40' },
  slate: { dot: 'bg-slate-400', marker: 'bg-slate-500', chip: 'bg-slate-100 text-slate-700', soft: 'bg-slate-50', border: 'border-slate-200', text: 'text-slate-600', grip: 'bg-slate-400/40' },
  rose: { dot: 'bg-rose-400', marker: 'bg-rose-500', chip: 'bg-rose-100 text-rose-700', soft: 'bg-rose-50', border: 'border-rose-200', text: 'text-rose-600', grip: 'bg-rose-400/40' },
  amber: { dot: 'bg-amber-400', marker: 'bg-amber-500', chip: 'bg-amber-100 text-amber-700', soft: 'bg-amber-50', border: 'border-amber-200', text: 'text-amber-600', grip: 'bg-amber-400/40' },
  emerald: { dot: 'bg-emerald-400', marker: 'bg-emerald-500', chip: 'bg-emerald-100 text-emerald-700', soft: 'bg-emerald-50', border: 'border-emerald-200', text: 'text-emerald-600', grip: 'bg-emerald-400/40' },
  orange: { dot: 'bg-orange-400', marker: 'bg-orange-500', chip: 'bg-orange-100 text-orange-700', soft: 'bg-orange-50', border: 'border-orange-200', text: 'text-orange-600', grip: 'bg-orange-400/40' },
  sky: { dot: 'bg-sky-400', marker: 'bg-sky-500', chip: 'bg-sky-100 text-sky-700', soft: 'bg-sky-50', border: 'border-sky-200', text: 'text-sky-600', grip: 'bg-sky-400/40' },
  purple: { dot: 'bg-purple-400', marker: 'bg-purple-500', chip: 'bg-purple-100 text-purple-700', soft: 'bg-purple-50', border: 'border-purple-200', text: 'text-purple-600', grip: 'bg-purple-400/40' },
  teal: { dot: 'bg-teal-400', marker: 'bg-teal-500', chip: 'bg-teal-100 text-teal-700', soft: 'bg-teal-50', border: 'border-teal-200', text: 'text-teal-600', grip: 'bg-teal-400/40' },
  blue: { dot: 'bg-blue-400', marker: 'bg-blue-500', chip: 'bg-blue-100 text-blue-700', soft: 'bg-blue-50', border: 'border-blue-200', text: 'text-blue-600', grip: 'bg-blue-400/40' },
  pink: { dot: 'bg-pink-400', marker: 'bg-pink-500', chip: 'bg-pink-100 text-pink-700', soft: 'bg-pink-50', border: 'border-pink-200', text: 'text-pink-600', grip: 'bg-pink-400/40' },
};
function toneFor(type: string): ToneStyle {
  return TONE[getComponentDefinition(type).tone] || TONE.slate;
}

// ---------------------------------------------------------------------------
// Root — catalogue ⇄ editor.
// ---------------------------------------------------------------------------
export default function WeekBuilderPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [templates, setTemplates] = useState<WeekTemplate[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [working, setWorking] = useState<WeekTemplate | null>(null);
  const [workingIsNew, setWorkingIsNew] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);

  const loadTemplates = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setLoadError('');
    try {
      const rows = await fetchWeekTemplates({}, signal);
      setTemplates(rows);
    } catch (err) {
      if (!signal?.aborted) setLoadError(err instanceof Error ? err.message : 'Unable to load week templates.');
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    loadTemplates(controller.signal);
    return () => controller.abort();
  }, [loadTemplates]);

  const openEditorForNew = useCallback((template: WeekTemplate) => {
    setWorking(template);
    setWorkingIsNew(true);
    setCreateOpen(false);
  }, []);

  const openEditorForExisting = useCallback(async (id: string) => {
    try {
      const detail = await fetchWeekTemplateDetail(id);
      setWorking(detail);
      setWorkingIsNew(false);
    } catch (err) {
      showCurriculumAlert({ title: 'Could not open template', text: err instanceof Error ? err.message : undefined, icon: 'error' });
    }
  }, []);

  useEffect(() => {
    const templateId = searchParams.get('template');
    if (!templateId || working?.id === templateId) return;
    void openEditorForExisting(templateId);
  }, [openEditorForExisting, searchParams, working?.id]);

  const closeEditor = useCallback((changed: boolean, returnToPrevious = false) => {
    setWorking(null);
    setWorkingIsNew(false);
    if (returnToPrevious) {
      navigate(-1);
      return;
    }
    setSearchParams({}, { replace: true });
    if (changed) loadTemplates();
  }, [loadTemplates, navigate, setSearchParams]);

  const handleDelete = useCallback(async (template: WeekTemplate) => {
    const confirmed = await showCurriculumConfirm({
      title: 'Delete week template?',
      text: `"${template.title || 'Untitled week'}" and its components will be permanently removed.`,
      confirmButtonText: 'Delete',
      icon: 'warning',
      onConfirm: async () => { await deleteWeekTemplate(template.id); },
    });
    if (confirmed) loadTemplates();
  }, [loadTemplates]);

  const handleDuplicate = useCallback(async (template: WeekTemplate) => {
    try {
      const detail = await fetchWeekTemplateDetail(template.id);
      await createWeekTemplate(toWeekTemplateInput({
        ...detail,
        title: `${detail.title} (copy)`,
        components: relinkCopiedComponents(detail.components, detail.components.map(component => ({ ...component, id: makeAuthoringId('component') }))),
      }));
      loadTemplates();
      showCurriculumAlert({ title: 'Template duplicated', icon: 'success', timer: 1500 });
    } catch (err) {
      showCurriculumAlert({ title: 'Could not duplicate', text: err instanceof Error ? err.message : undefined, icon: 'error' });
    }
  }, [loadTemplates]);

  return (
    <WorkspaceShell
      role="curriculum"
      roleLabel={curriculumNav.label}
      navItems={curriculumNav.items}
      workspaceLabel={curriculumNav.workspaceLabel}
      pageTitle="Week Builder"
      pageSubtitle="Compose a week of learning once — reuse it across modules"
      userName="Rachel Myers"
      userRole="Curriculum Designer"
    >
      {working ? (
        <TemplateEditor initial={working} isNew={workingIsNew} onClose={closeEditor} returnToPrevious={searchParams.get('from') === 'free-courses'} />
      ) : (
        <TemplateListView
          templates={templates}
          loading={loading}
          error={loadError}
          onReload={() => loadTemplates()}
          onNew={() => setCreateOpen(true)}
          onOpen={openEditorForExisting}
          onDelete={handleDelete}
          onDuplicate={handleDuplicate}
        />
      )}
      {createOpen && <CreateTemplateModal onClose={() => setCreateOpen(false)} onCreated={openEditorForNew} />}
    </WorkspaceShell>
  );
}

// ---------------------------------------------------------------------------
// Catalogue
// ---------------------------------------------------------------------------
function TemplateListView({
  templates, loading, error, onReload, onNew, onOpen, onDelete, onDuplicate,
}: {
  templates: WeekTemplate[];
  loading: boolean;
  error: string;
  onReload: () => void;
  onNew: () => void;
  onOpen: (id: string) => void;
  onDelete: (template: WeekTemplate) => void;
  onDuplicate: (template: WeekTemplate) => void;
}) {
  const [courseFilter, setCourseFilter] = useState<'all' | WeekTemplateCourseType>('all');
  const [search, setSearch] = useState('');

  const filtered = useMemo(() => {
    const term = search.trim().toLowerCase();
    return templates.filter(template => {
      if (courseFilter !== 'all' && template.courseType !== courseFilter) return false;
      if (term && !template.title.toLowerCase().includes(term)) return false;
      return true;
    });
  }, [templates, courseFilter, search]);

  const paidCount = templates.filter(t => t.courseType === 'paid').length;
  const freeCount = templates.filter(t => t.courseType === 'free').length;
  const totalOtjh = Math.round(templates.reduce((sum, t) => sum + t.totalOtjh, 0) * 10) / 10;

  return (
    <div className="curriculum-library-page w-full min-w-0 space-y-4 p-4 sm:p-5 lg:p-6">
      {/* Masthead */}
      <header className="hidden">
        <div>
          <p className="text-[11px] font-bold tracking-[0.2em] uppercase text-primary-500">Curriculum · Week Builder</p>
          <h1 className="mt-1 font-heading text-[28px] leading-none font-black text-foreground-950">Week templates</h1>
          <p className="mt-2 text-[13px] text-foreground-500 max-w-md">A week is a sequence of learning. Build the shape once, drop it into any module.</p>
        </div>
        <button onClick={onNew} className="primary-action group inline-flex items-center gap-2 rounded-full bg-primary-600 pl-5 pr-2 py-2 text-[13px] font-bold text-background-50 hover:bg-primary-700 transition-smooth self-start sm:self-auto">
          New template
          <span className="grid place-items-center w-7 h-7 rounded-full bg-background-50 text-foreground-950 group-hover:rotate-90 transition-transform"><AppIcon className="ri-add-line"></AppIcon></span>
        </button>
      </header>

      {/* Ledger stats — quiet, tabular, no gradient tiles */}
      <div className="hidden">
        <LedgerCell value={String(templates.length)} label="Templates" />
        <LedgerCell value={String(paidCount)} label="Paid" accent="text-primary-600" />
        <LedgerCell value={String(freeCount)} label="Free" accent="text-emerald-600" />
        <LedgerCell value={`${totalOtjh}`} label="OTJH banked" />
      </div>

      <WorkspaceHeroBanner
        className="curriculum-library-hero"
        decorative
        eyebrow="Learning resources"
        title="Week templates"
        description="A week is a sequence of learning. Build the shape once, drop it into any module."
        icon="ri-calendar-schedule-line"
        statIconPosition="leading"
        stats={[
          { label: 'Templates', value: String(templates.length), icon: 'ri-calendar-schedule-line' },
          { label: 'Paid', value: String(paidCount), icon: 'ri-vip-crown-2-line' },
          { label: 'Free', value: String(freeCount), icon: 'ri-compass-3-line' },
          { label: 'OTJH banked', value: String(totalOtjh), icon: 'ri-time-line' },
        ]}
        actions={(
          <button onClick={onNew} className="primary-action group inline-flex h-10 items-center gap-2 rounded-lg bg-white px-4 text-[13px] font-bold text-primary-900 transition-smooth hover:bg-primary-50">
            New template
            <AppIcon className="ri-add-line" />
          </button>
        )}
      />

      {/* Controls */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="inline-flex items-center gap-0.5 rounded-full bg-background-100 p-1">
          {(['all', 'paid', 'free'] as const).map(value => (
            <button key={value} onClick={() => setCourseFilter(value)} className={`px-4 py-1.5 rounded-full text-[11px] font-bold transition-smooth ${courseFilter === value ? 'bg-background-50 text-foreground-900 shadow-sm' : 'text-foreground-500 hover:text-foreground-800'}`}>
              {value === 'all' ? 'All' : COURSE[value].label}
            </button>
          ))}
        </div>
        <div className="relative flex-1 min-w-[180px] max-w-[300px]">
          <AppIcon className="ri-search-line absolute left-3.5 top-1/2 -translate-y-1/2 text-foreground-400 text-sm"></AppIcon>
          <input value={search} onChange={e => setSearch(e.target.value)} placeholder="Search templates" className="w-full rounded-full border border-background-200 bg-background-50 pl-9 pr-4 py-2 text-[12px]" />
        </div>
        <button onClick={onReload} title="Refresh" className="grid place-items-center w-9 h-9 rounded-full border border-background-200 bg-background-50 text-foreground-500 hover:text-foreground-800 hover:bg-background-100 transition-smooth"><AppIcon className="ri-refresh-line"></AppIcon></button>
      </div>

      {error && <div className="rounded-2xl border border-red-200 bg-red-50 p-4 text-[12px] text-red-700"><AppIcon className="ri-error-warning-line mr-1"></AppIcon>{error}</div>}

      {loading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, index) => <div key={index} className="h-44 rounded-2xl border border-background-200 bg-background-100/50 animate-pulse" />)}
        </div>
      ) : filtered.length === 0 ? (
        <EmptyCatalogue onNew={onNew} hasAny={templates.length > 0} />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 stagger-children">
          {filtered.map(template => (
            <TemplateCard key={template.id} template={template} onOpen={() => onOpen(template.id)} onDuplicate={() => onDuplicate(template)} onDelete={() => onDelete(template)} />
          ))}
        </div>
      )}
    </div>
  );
}

function LedgerCell({ value, label, accent = 'text-foreground-900' }: { value: string; label: string; accent?: string }) {
  return (
    <div className="p-4">
      <p className={`font-heading text-[24px] leading-none font-black tabular-nums ${accent}`}>{value}</p>
      <p className="mt-1 text-[10px] font-bold uppercase tracking-[0.14em] text-foreground-400">{label}</p>
    </div>
  );
}

function TemplateCard({ template, onOpen, onDuplicate, onDelete }: { template: WeekTemplate; onOpen: () => void; onDuplicate: () => void; onDelete: () => void }) {
  const course = COURSE[template.courseType];
  return (
    <article className="group relative rounded-2xl border border-background-200 bg-background-50 hover:border-foreground-300 hover:shadow-[0_8px_30px_-12px_rgba(0,0,0,0.18)] transition-all overflow-hidden flex flex-col">
      <span className={`absolute left-0 top-0 bottom-0 w-1 ${course.bar}`} />
      <button onClick={onOpen} className="text-left p-5 pl-6 flex-1">
        <div className="flex items-center justify-between gap-2">
          <span className={`inline-flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-[0.12em] ${course.text}`}><AppIcon className={course.icon}></AppIcon>{course.kicker}</span>
        </div>
        <h3 className="mt-2.5 font-heading text-[16px] font-bold text-foreground-950 leading-snug line-clamp-2 group-hover:text-primary-700 transition-smooth">{template.title || 'Untitled week'}</h3>
        <p className="mt-1 text-[11px] text-foreground-400 truncate">{template.courseType === 'paid' ? `${template.programmeName || 'Programme'} · ${template.groupName || 'Group'}` : 'Standalone open content'}</p>
        <DensityRibbon count={template.componentCount} tone={template.courseType === 'paid' ? 'bg-primary-300' : 'bg-emerald-300'} />
        <div className="mt-3 flex items-center gap-4 text-[11px] text-foreground-500">
          <span className="tabular-nums"><strong className="text-foreground-800">{template.componentCount}</strong> parts</span>
          <span className="tabular-nums"><strong className="text-foreground-800">{template.totalOtjh}</strong> OTJH</span>
          <span className="tabular-nums"><strong className="text-foreground-800">{template.points}</strong> pts</span>
        </div>
      </button>
      <div className="flex items-center gap-1 px-5 pl-6 pb-4">
        <button onClick={onOpen} className="flex-1 rounded-lg bg-primary-600 py-2 text-[11px] font-bold text-background-50 hover:bg-primary-700 transition-smooth">Open builder</button>
        <IconButton label="Duplicate" icon="ri-file-copy-line" onClick={onDuplicate} />
        <IconButton label="Delete" icon="ri-delete-bin-line" tone="danger" onClick={onDelete} />
      </div>
    </article>
  );
}

// A week's "fingerprint": segments encode length/density, not real types
// (the list endpoint returns counts only). Echoes the editor's rail motif.
function DensityRibbon({ count, tone }: { count: number; tone: string }) {
  const shown = Math.min(count, 14);
  return (
    <div className="mt-3 flex items-center gap-0.5 h-1.5">
      {count === 0 ? (
        <span className="text-[10px] text-foreground-300 italic">Empty week</span>
      ) : (
        <>
          {Array.from({ length: shown }).map((_, index) => <span key={index} className={`h-full flex-1 rounded-full ${tone}`} style={{ opacity: 0.45 + (index / shown) * 0.55 }} />)}
          {count > 14 && <span className="ml-1 text-[9px] font-bold text-foreground-400 tabular-nums">+{count - 14}</span>}
        </>
      )}
    </div>
  );
}

function EmptyCatalogue({ onNew, hasAny }: { onNew: () => void; hasAny: boolean }) {
  return (
    <div className="rounded-2xl border border-dashed border-background-300 bg-background-50/60 py-16 text-center">
      <div className="mx-auto w-12 h-12 rounded-2xl bg-primary-50 grid place-items-center text-primary-500 text-2xl"><AppIcon className="ri-route-line"></AppIcon></div>
      <p className="mt-4 font-heading text-[15px] font-bold text-foreground-800">{hasAny ? 'Nothing matches those filters' : 'No week templates yet'}</p>
      <p className="mt-1 text-[12px] text-foreground-400">{hasAny ? 'Try clearing a filter or the search box.' : 'Build a week once and reuse it everywhere.'}</p>
      {!hasAny && <button onClick={onNew} className="primary-action mt-5 inline-flex items-center gap-2 rounded-full bg-primary-600 px-5 py-2 text-[12px] font-bold text-background-50 hover:bg-primary-700 transition-smooth"><AppIcon className="ri-add-line"></AppIcon> New template</button>}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Create flow
// ---------------------------------------------------------------------------
function CreateTemplateModal({ onClose, onCreated }: { onClose: () => void; onCreated: (template: WeekTemplate) => void }) {
  const [title, setTitle] = useState('');
  // Focused on open: the dialog asks one thing, so the caret should already be
  // where the answer goes rather than costing a click.
  const titleRef = useRef<HTMLInputElement>(null);
  useEffect(() => { titleRef.current?.focus(); }, []);

  const canCreate = title.trim().length > 0;

  // Programme, group and module used to be chosen here, before a single
  // component existed. They are not needed to start: the template library
  // lists everything regardless of scope, and scope only decides which group
  // the editor locks. Naming the week is the one thing that cannot be deferred,
  // so it is the one thing asked. A template is pointed at a module when it is
  // actually placed.
  // Created free, never paid. "Paid" means *scoped* -- tied to a programme,
  // module and group -- and this dialog no longer asks for any of that, so
  // calling the result paid claimed a scope it does not have. Free is what an
  // unscoped week actually is, and the server clears the scope columns to match
  // instead of leaving them half-set.
  const handleCreate = () => {
    if (!canCreate) return;
    const base = createEmptyWeekTemplate('free');
    base.title = title.trim();
    onCreated(base);
  };

  return (
    <ModalShell title="New week template" onClose={onClose}>
      <div className="space-y-5">
        <div>
          <label htmlFor="week-template-title" className="text-[12px] font-bold text-foreground-800">
            Name the week
          </label>
          <input
            id="week-template-title"
            ref={titleRef}
            value={title}
            onChange={e => setTitle(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter') handleCreate(); }}
            placeholder="e.g. Week 1 — Foundations of communication"
            className="mt-2 w-full rounded-xl border border-background-200 bg-background-50 px-4 py-2.5 text-[13px] outline-none focus:border-primary-400 focus:ring-2 focus:ring-primary-100"
          />
          <p className="mt-2 text-[11px] text-foreground-400 leading-snug">
            You can rename it, and point it at a programme or module, at any time while building.
          </p>
        </div>

        <div className="flex items-center justify-end gap-2">
          <button onClick={onClose} className="px-4 py-2 rounded-full text-[12px] font-semibold text-foreground-500 hover:text-foreground-800 transition-smooth">Cancel</button>
          <button onClick={handleCreate} disabled={!canCreate} className="primary-action inline-flex items-center gap-2 px-5 py-2 rounded-full bg-primary-600 text-background-50 text-[12px] font-bold hover:bg-primary-700 transition-smooth disabled:opacity-30">Start building <AppIcon className="ri-arrow-right-line"></AppIcon></button>
        </div>
      </div>
    </ModalShell>
  );
}

// ---------------------------------------------------------------------------
// Editor
// ---------------------------------------------------------------------------
// Exported for the same reason WeekComponentRail, WeekOverviewPanel and
// ComponentEditor above are: what happens when two people save this template at
// once is decided in here, and it is not worth reaching through the library
// page and a URL parameter to ask it.
export function TemplateEditor({ initial, isNew, onClose, returnToPrevious = false }: { initial: WeekTemplate; isNew: boolean; onClose: (changed: boolean, returnToPrevious?: boolean) => void; returnToPrevious?: boolean }) {
  const [template, setTemplate] = useState<WeekTemplate>(initial);
  const videoFiles = usePendingVideoFiles(initial.id);
  const [persistedId, setPersistedId] = useState(isNew ? '' : initial.id);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [groupOptions, setGroupOptions] = useState<GroupOption[]>([]);
  const [pointsByType, setPointsByType] = useState<Partial<Record<ModuleComponentType, number>>>({});
  const savedChanges = useRef(false);

  // Group options for component assignment + the week's resolved module name.
  // Groups are scoped to the template's programme AND module (paid weeks):
  // CurriculumGroup.modules[] holds module *names*, and the template only
  // stores moduleCatalogueId, so we resolve the name from the overview first.
  const [moduleName, setModuleName] = useState('');
  const [scopeReady, setScopeReady] = useState(false);
  useEffect(() => {
    let active = true;
    const norm = (value?: string) => String(value ?? '').trim().toLowerCase();
    loadCurriculumScope()
      .then(({ groups, modules, programmes }) => {
        if (!active) return;
        const weekModule = modules.find(module => (module.moduleCatalogueId || module.id) === initial.moduleCatalogueId);
        const resolvedModuleName = weekModule?.name || '';
        setModuleName(resolvedModuleName);

        // The "Assigned groups" picker only ever offers live programmes — an
        // archived programme has nothing left to deliver into, so its cohorts
        // and groups would just be dead ends in the dropdown.
        const archivedProgrammeKeys = new Set<string>();
        programmes.forEach(programme => {
          if (programme.isArchived || programme.status === 'archived') {
            [programme.id, programme.sourceId, programme.name].forEach(key => {
              if (key) archivedProgrammeKeys.add(norm(key));
            });
          }
        });
        const liveGroups = groups.filter(group => (
          ![group.programmeId, group.programme].some(key => key && archivedProgrammeKeys.has(norm(key)))
        ));

        let scoped = initial.courseType === 'paid'
          ? liveGroups.filter(group => group.programmeId === initial.programmeId || group.programme === initial.programmeName)
          : liveGroups;
        // Narrow to the week's module when we can resolve it — but only if that
        // actually leaves some groups, so a naming mismatch never empties the
        // picker (fall back to the programme-scoped set).
        if (initial.courseType === 'paid' && resolvedModuleName) {
          const byModule = scoped.filter(group => (group.modules || []).some(mod => norm(mod) === norm(resolvedModuleName)));
          if (byModule.length) scoped = byModule;
        }
        // Every group stays reachable here, not just the ones scoped above:
        // "Assigned groups" is also where a live-session component gets a
        // copy placed into a *different* programme/cohort's group (sharing
        // the same Teams link across a duplicated module), so the picker
        // must never hide groups outside this week's own programme/module —
        // it only lists the scoped-in ones first, for convenience.
        const preferred = scoped.length ? scoped : liveGroups;
        const preferredIds = new Set(preferred.map(group => group.id));
        const ordered = [...preferred, ...liveGroups.filter(group => !preferredIds.has(group.id))];
        // A group's own `programme` name is blank on plenty of records — the
        // raw programmeId is meaningless to a tutor, so resolve the readable
        // name from the programme list instead (matching id/sourceId/name,
        // same keys `moduleBelongsToVisibleProgramme` uses).
        const programmeNameByKey = new Map<string, string>();
        programmes.forEach(programme => {
          [programme.id, programme.sourceId, programme.name].forEach(key => {
            if (key && !programmeNameByKey.has(norm(key))) programmeNameByKey.set(norm(key), programme.name);
          });
        });
        const resolveProgrammeName = (group: typeof groups[number]) => (
          group.programme || programmeNameByKey.get(norm(group.programmeId)) || group.programmeId || ''
        );
        // `group.modules` is a compact, occasionally stale name list. Count
        // the same concrete module rows the placement modal will display so
        // the group card never says "No modules" when the next click finds some.
        setGroupOptions(ordered.map(group => ({
          key: group.id,
          name: group.name,
          cohort: group.cohort,
          cohortId: group.cohortId,
          programmeId: group.programmeId,
          programme: resolveProgrammeName(group),
          moduleCount: moduleCountForGroup(modules, {
            groupId: group.id,
            groupName: group.name,
            programmeId: group.programmeId,
          }),
        })));
      })
      .catch(() => { /* picker stays empty */ })
      .finally(() => { if (active) setScopeReady(true); });
    return () => { active = false; };
  }, [initial.courseType, initial.programmeId, initial.programmeName, initial.moduleCatalogueId]);

  const weekScope = useMemo<WeekScope>(() => ({
    courseType: template.courseType,
    programmeId: template.programmeId,
    programmeName: template.programmeName,
    moduleName,
    groupName: template.groupName,
  }), [template.courseType, template.programmeId, template.programmeName, moduleName, template.groupName]);

  useEffect(() => {
    let active = true;
    fetchComponentPointsDefaults().then(map => { if (active) setPointsByType(map); }).catch(() => {});
    return () => { active = false; };
  }, []);

  const savedSnapshot = useRef(JSON.stringify(initial));
  const ksbImportInputRef = useRef<HTMLInputElement>(null);
  const ksbImportBusyRef = useRef(false);

  // Points are never hand-edited — they always mirror the Engagement points
  // rule for the component's type (e.g. a live session's points come from the
  // "attended live session" rule). Rules load asynchronously, so a
  // newly-added (or previously-saved) component can briefly hold a fallback
  // point value until this resolves. That catch-up is an enforcement step,
  // not a user edit — so it's applied to the saved snapshot too, otherwise
  // it would flash the page into a false "unsaved changes" state that
  // "discard" would revert to the stale fallback value instead of the rule.
  useEffect(() => {
    if (!Object.keys(pointsByType).length) return;
    const syncPoints = (tpl: WeekTemplate) => recalcWeekTemplate({
      ...tpl,
      components: tpl.components.map(component => {
        const rulePoints = pointsByType[component.type];
        return typeof rulePoints === 'number' && component.points !== rulePoints ? { ...component, points: rulePoints } : component;
      }),
    });
    setTemplate(prev => syncPoints(prev));
    try {
      savedSnapshot.current = JSON.stringify(syncPoints(JSON.parse(savedSnapshot.current)));
    } catch { /* snapshot stays as-is if it somehow isn't valid JSON */ }
  }, [pointsByType]);

  const dirty = JSON.stringify(template) !== savedSnapshot.current || videoFiles.hasPending;

  /**
   * Somebody else's save landing on the template this editor is holding.
   *
   * The editor read this template once, when it opened, and until now that was
   * the only read it ever did: a colleague's save was invisible here and the
   * next save from this screen replaced it outright, because the endpoint takes
   * the whole template and there is no revision on it to refuse with.
   *
   * So the stored copy is re-read and merged. `savedSnapshot` is the base --
   * the copy this editor last agreed with the server on -- which is what tells
   * a component the reader edited apart from one their colleague edited. Their
   * components arrive, the reader's stay, and a field both of them changed
   * keeps the reader's and is named on screen.
   */
  const [coEditNotices, setCoEditNotices] = useState<string[]>([]);
  const templateRef = useRef(template);
  templateRef.current = template;
  /**
   * Which read is the newest one to have been started. Two can be in the air at
   * once when a colleague saves twice in quick succession, and the older reply
   * landing last would reinstate what the newer one had just corrected.
   */
  const readSequence = useRef(0);
  /**
   * How many times a refused save will rebase and try again before it stops
   * and says so. Three, the same bound the Module Builder uses.
   */
  const WEEK_TEMPLATE_REBASE_LIMIT = 3;
  const mergeStoredTemplate = useCallback(async () => {
    if (!persistedId || saving) return;
    const sequence = readSequence.current + 1;
    readSequence.current = sequence;
    const stored = await fetchWeekTemplateDetail(persistedId).catch(() => null);
    // A later read has already answered; this reply is a version of the
    // template that has since been superseded.
    if (readSequence.current !== sequence) return;
    if (!stored) return;
    const storedJson = JSON.stringify(stored);
    // Nothing moved: the write that woke this up was somewhere else in the
    // curriculum, and there is nothing to merge or to mention.
    if (storedJson === savedSnapshot.current) return;
    const base = JSON.parse(savedSnapshot.current) as WeekTemplate;
    const { template: merged, notices } = mergeWeekTemplates(base, templateRef.current, stored);
    savedSnapshot.current = storedJson;
    // The token comes from the stored copy, never from the merge: the next save
    // has to be checked against the version this editor has just agreed with.
    setTemplate({ ...merged, revision: stored.revision });
    // A component the other editor deleted takes the selection with it, rather
    // than leaving the panel on the right editing something that is gone.
    setSelectedId(prev => (prev && merged.components.some(component => component.id === prev) ? prev : null));
    setCoEditNotices(notices);
  }, [persistedId, saving]);
  useLiveRefresh(mergeStoredTemplate, { enabled: Boolean(persistedId) });

  const update = useCallback((updater: (prev: WeekTemplate) => WeekTemplate) => {
    setTemplate(prev => recalcWeekTemplate(updater(prev)));
  }, []);

  const selected = template.components.find(c => c.id === selectedId) || null;
  const course = COURSE[template.courseType];
  const issues = useMemo(() => template.components.reduce((count, component) => count + validateWeekComponent(component).length, 0), [template.components]);
  // A week template carries no attached KSB source, so the prompt lists no fixed
  // profile — it falls back to the codes already in the sheet's Current KSBs.
  const ksbMappingPrompt = useMemo(() => buildKsbMappingPrompt({ title: template.title, profile: [] }), [template.title]);

  const patchComponent = (id: string, patch: Partial<ModuleComponent>) => {
    update(prev => ({ ...prev, components: prev.components.map(c => (c.id === id ? { ...c, ...patch } : c)) }));
  };

  // A template is one week with no module, so its recordings link only to its
  // own live sessions.
  const templateRecordingLinks: RecordingLinkContext = {
    moduleId: '',
    weeks: [{ id: template.id, label: 'This week', components: template.components }],
    setLink: (recordingId, liveSessionId) => update(prev => ({
      ...prev,
      components: prev.components.map(c => (c.id === recordingId ? withRecordingLink(c, liveSessionId) : c)),
    })),
    addLinkedRecording: liveSession => update(prev => {
      const index = prev.components.findIndex(c => c.id === liveSession.id);
      const [, recording] = withLinkedRecordings([liveSession], () => createEmptyComponent(template.id, 'recording-placeholder', prev.components.length + 1));
      const components = [...prev.components];
      components.splice(index + 1, 0, recording);
      return { ...prev, components };
    }),
  };

  const save = async () => {
    if (!template.title.trim()) {
      showCurriculumAlert({ title: 'Add a week title', text: 'A template needs a title before saving.', icon: 'warning' });
      return;
    }
    setSaving(true);
    try {
      // The server refuses a save built on a version somebody else has already
      // replaced -- it has to, because this PATCH deletes every component row
      // the template owns and re-inserts the list it was sent, so a stale save
      // used to take a colleague's whole afternoon with it. The refusal carries
      // the stored template, which is merged here and sent again.
      //
      // Bounded at three, like the Module Builder: a busy template is the normal
      // reason to be here, so one attempt is too few, and an unbounded chain is
      // an editor that never finishes saving and never says why.
      let working = template;
      let result: WeekTemplate | null = null;
      for (let rebases = 0; ; rebases += 1) {
        try {
          const selectedVideo = working.components.find(component => component.id === selectedId && component.type === 'video');
          const videoImport = selectedVideo ? { importVideoComponentIds: [selectedVideo.id] } : {};
          const input = { ...toWeekTemplateInput(working), ...videoImport };
          result = persistedId
            ? await updateWeekTemplate(persistedId, {
              // An unchanged Save may retry the selected video. It must not
              // replace every template component just to request that copy.
              ...(dirty ? input : videoImport),
              ...(working.revision ? { expectedRevision: working.revision } : {}),
            })
            : await createWeekTemplate(input);
          break;
        } catch (err) {
          const conflict = weekTemplateConflict(err);
          // Nothing to rebase onto, or this template is being written faster
          // than one person can answer. Either way the work is still on screen.
          if (!conflict?.template || rebases >= WEEK_TEMPLATE_REBASE_LIMIT) throw err;
          const base = JSON.parse(savedSnapshot.current) as WeekTemplate;
          const merged = mergeWeekTemplates(base, working, conflict.template);
          working = { ...merged.template, revision: conflict.currentRevision };
          savedSnapshot.current = JSON.stringify(conflict.template);
          setTemplate(working);
          setSelectedId(prev => (prev && working.components.some(item => item.id === prev) ? prev : null));
          setCoEditNotices(merged.notices);
        }
      }
      setPersistedId(result.id);
      setTemplate(result);
      savedSnapshot.current = JSON.stringify(result);
      setSelectedId(prev => (prev && result.components.some(c => c.id === prev) ? prev : null));
      savedChanges.current = true;
      await videoFiles.uploadSaved('template', result.id, result.components, (id, settings, originalSource) => {
        const apply = (value: WeekTemplate): WeekTemplate => ({ ...value,
          components: value.components.map(component => withUploadedVideo(component, id, settings, originalSource)),
        });
        result = apply(result!);
        savedSnapshot.current = JSON.stringify(apply(JSON.parse(savedSnapshot.current) as WeekTemplate));
        setTemplate(current => apply(current));
      });
      showCurriculumAlert({ title: 'Week template saved', icon: 'success', timer: 1400 });
    } catch (err) {
      showCurriculumAlert({ title: 'Save failed', text: err instanceof Error ? err.message : undefined, icon: 'error' });
    } finally {
      setSaving(false);
    }
  };

  const discard = () => {
    videoFiles.clear();
    const restored = JSON.parse(savedSnapshot.current) as WeekTemplate;
    setTemplate(restored);
    setSelectedId(prev => (prev && restored.components.some(c => c.id === prev) ? prev : restored.components[0]?.id ?? null));
  };

  // Export this week's components to Excel for a curriculum worker to have
  // ChatGPT map KSBs against each title/description, then re-import the file.
  const exportKsbSheet = async () => {
    if (!template.components.length) {
      showCurriculumAlert({ title: 'No components to export', text: 'Add a component before exporting the KSB sheet.', icon: 'info' });
      return;
    }
    try {
      const { rows, fileName } = await exportWeekKsbWorkbook(template.title || 'week', template.components);
      showCurriculumAlert({ title: 'KSB sheet exported', text: `Downloaded ${fileName} with ${rows} component${rows === 1 ? '' : 's'}. Fill the KSBs column in ChatGPT, then re-upload it here.`, icon: 'success' });
    } catch (err) {
      showCurriculumAlert({ title: 'Export failed', text: err instanceof Error ? err.message : undefined, icon: 'error' });
    }
  };

  const importKsbSheet = async (file: File) => {
    if (ksbImportBusyRef.current) return;
    ksbImportBusyRef.current = true;
    const snapshot = JSON.stringify(template);
    try {
      const { components, summary, cancelled } = await importWeekKsbWorkbook(file, template.components, undefined, {
        review: reviewKsbImport,
        weekTitle: template.title,
        isCurrent: () => JSON.stringify(templateRef.current) === snapshot,
      });
      if (cancelled) return;
      if (!summary.rowsWithKsbs) {
        showCurriculumAlert({ title: 'No KSBs found', text: 'Fill the KSBs column in the sheet before re-uploading.', icon: 'warning' });
        return;
      }
      if (summary.componentsUpdated) update(prev => ({ ...prev, components }));
      showCurriculumAlert(ksbImportNotice(summary));
    } catch (err) {
      showCurriculumAlert({ title: 'Import failed', text: err instanceof Error ? err.message : undefined, icon: 'error' });
    } finally {
      ksbImportBusyRef.current = false;
    }
  };

  const back = async () => {
    if (dirty) {
      const leave = await showCurriculumConfirm({ title: 'Discard unsaved changes?', text: 'Your edits to this week template will be lost.', confirmButtonText: 'Discard', cancelButtonText: 'Keep editing', onConfirm: async () => {} });
      if (!leave) return;
    }
    onClose(savedChanges.current, returnToPrevious);
  };

  useEffect(() => {
    const handler = (event: BeforeUnloadEvent) => { if (!dirty) return; event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [dirty]);

  const jumpTo = (id: string) => {
    setSelectedId(id);
    document.getElementById(`node-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };

  if (!scopeReady) {
    return (
      <div className="px-5 lg:px-8 py-6">
        <div className="flex flex-col items-center justify-center gap-3 rounded-2xl border border-background-200 bg-background-50 py-24 text-center">
          <span className="h-8 w-8 animate-spin rounded-full border-2 border-background-300 border-t-primary-500" aria-hidden="true" />
          <p className="text-[13px] font-bold text-foreground-700">Preparing the week builder…</p>
          <p className="text-[11px] text-foreground-400"><LoadingSkeleton label="Loading programme, module and group data." variant="rows" /></p>
        </div>
      </div>
    );
  }

  return (
    <PendingVideoFilesContext.Provider value={videoFiles}>
    <div className="px-5 lg:px-8 py-6 space-y-6">
      {/* The receipt for a merge that has already happened: their components
          are in the rail by the time this renders, and the ones the reader had
          also changed still hold what they typed. It reports rather than asks,
          so dismissing is the only button it needs. */}
      {coEditNotices.length > 0 && (
        <div
          data-testid="week-builder-co-edit"
          className="flex items-start justify-between gap-3 rounded-xl border border-amber-200/70 bg-amber-50 px-4 py-3 text-[12px] font-medium text-amber-800"
        >
          <span className="flex min-w-0 items-start gap-2">
            <AppIcon className="ri-refresh-line mt-0.5 shrink-0 text-base"></AppIcon>
            <span className="min-w-0">
              <span className="block font-bold">Someone else saved this week template while you were editing. Their changes are on this screen; yours are still here.</span>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {coEditNotices.map(notice => <li key={notice}>{notice}</li>)}
              </ul>
            </span>
          </span>
          <button type="button" onClick={() => setCoEditNotices([])} className="shrink-0 rounded-lg px-2 py-1 font-bold text-amber-700 hover:bg-amber-100">Got it</button>
        </div>
      )}
      {/* Header band — the hero identity + at-a-glance flow */}
      <div className="relative rounded-2xl border border-background-200 bg-background-50 overflow-hidden">
        <span className={`absolute left-0 top-0 bottom-0 w-1.5 ${course.bar}`} />
        <div className="p-5 pl-7">
          <button onClick={back} className="inline-flex items-center gap-1 text-[11px] font-bold text-foreground-400 hover:text-foreground-800 transition-smooth"><AppIcon className="ri-arrow-left-line"></AppIcon>{returnToPrevious ? 'Back' : 'All templates'}</button>
          <div className="mt-2 flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2 text-[11px]">
                <span className={`inline-flex items-center gap-1 font-bold uppercase tracking-[0.12em] ${course.text}`}><AppIcon className={course.icon}></AppIcon>{course.kicker}</span>
                {template.courseType === 'paid' && <span className="text-foreground-400"><Breadcrumb parts={[template.programmeName || 'Programme', template.groupName || 'Group']} /></span>}
                <SaveStatus dirty={dirty} saving={saving} isNew={!persistedId} />
              </div>
              <input value={template.title} onChange={e => update(prev => ({ ...prev, title: e.target.value }))} placeholder="Untitled week" className="mt-1 w-full max-w-[600px] bg-transparent font-heading text-[24px] font-black text-foreground-950 outline-none placeholder:text-foreground-300 border-b-2 border-transparent focus:border-primary-300 transition-colors" />
              <FlowStrip components={template.components} selectedId={selectedId} onJump={jumpTo} displayWeek={template} />
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <input
                ref={ksbImportInputRef}
                type="file"
                accept=".xlsx,.xls,.csv"
                className="hidden"
                onChange={event => {
                  const file = event.target.files?.[0];
                  // Reset so re-uploading the same file name fires change again.
                  event.target.value = '';
                  if (file) void importKsbSheet(file);
                }}
              />
              <button onClick={save} disabled={saving || (!dirty && selected?.type !== 'video')} className="primary-action inline-flex items-center gap-1.5 rounded-full bg-primary-600 px-5 py-2 text-[12px] font-bold text-background-50 hover:bg-primary-700 transition-smooth disabled:opacity-30">
                {saving ? <><AppIcon className="ri-loader-4-line animate-spin"></AppIcon>Saving</> : <><AppIcon className="ri-save-3-line"></AppIcon>{persistedId ? 'Save' : 'Create'}</>}
              </button>
            </div>
          </div>
          {/* Quiet meter row */}
          <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-2 text-[12px] text-foreground-500 border-t border-background-200 pt-3">
            <Meter icon="ri-puzzle-line" value={String(template.componentCount)} label="components" />
            <Meter icon="ri-time-line" value={String(template.totalOtjh)} label="OTJH" />
            <Meter icon="ri-medal-line" value={String(template.points)} label="points" />
            {issues > 0 && (
              <span className="inline-flex items-center gap-1.5 font-semibold text-amber-600">
                <AppIcon className="ri-error-warning-line"></AppIcon>
                {issues} to resolve
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Workspace: rail (left, fixed) + inspector (right, fills the width) */}
      <div className="grid gap-6 lg:grid-cols-[380px_minmax(0,1fr)] xl:grid-cols-[420px_minmax(0,1fr)] items-start">
        {/* Week rail + KSB side panel */}
        <div className="space-y-4">
          <WeekComponentRail
            weekId={template.id}
            displayWeek={template}
            components={template.components}
            selectedId={selectedId}
            onSelectId={setSelectedId}
            onChange={next => update(prev => ({ ...prev, components: next }))}
            pointsByType={pointsByType}
          />
          <KsbExcelPanel
            prompt={ksbMappingPrompt}
            profileCount={0}
            onExport={() => void exportKsbSheet()}
            onImport={() => ksbImportInputRef.current?.click()}
          />
        </div>

        {/* Inspector — the wide working canvas */}
        <div>
          {selected ? (
            <ComponentEditor key={selected.id} component={selected} displayWeek={template} onChange={patch => patchComponent(selected.id, patch)} onBack={() => setSelectedId(null)} onSelectComponent={setSelectedId} groupOptions={groupOptions} rulePoints={pointsByType[selected.type]} weekScope={weekScope} recordingLinks={templateRecordingLinks} videoTemplateId={template.id} />
          ) : (
            <WeekOverviewPanel
              components={template.components}
              ksbMappings={template.ksbMappings}
              summary={template.summary}
              learningOutcomes={template.learningOutcomes}
              onChangeSummary={value => update(prev => ({ ...prev, summary: value }))}
              onChangeLearningOutcomes={value => update(prev => ({ ...prev, learningOutcomes: value }))}
            />
          )}
        </div>
      </div>

      {/* Floating save bar — appears only when there is something to save */}
      {(dirty || saving) && (
        <div className="wb-savebar fixed bottom-6 left-1/2 z-40 flex items-center gap-3 rounded-full border border-background-200 bg-background-50/95 backdrop-blur px-3 py-2 shadow-2xl">
          <span className="inline-flex items-center gap-2 pl-2 text-[12px] font-semibold text-foreground-600">
            {saving ? <><AppIcon className="ri-loader-4-line animate-spin text-primary-500"></AppIcon>Saving changes…</> : <><span className="w-2 h-2 rounded-full bg-amber-500 animate-pulse" />Unsaved changes</>}
          </span>
          {!saving && <button onClick={discard} className="rounded-full px-3 py-1.5 text-[12px] font-semibold text-foreground-500 hover:text-foreground-900 hover:bg-background-100 transition-smooth">Discard</button>}
          <button onClick={save} disabled={saving} className="primary-action inline-flex items-center gap-1.5 rounded-full bg-primary-600 px-5 py-1.5 text-[12px] font-bold text-background-50 hover:bg-primary-700 transition-smooth disabled:opacity-40">
            <AppIcon className="ri-save-3-line"></AppIcon>{persistedId ? 'Save changes' : 'Create template'}
          </button>
        </div>
      )}

      <style>{`@keyframes wbRise{from{opacity:0;transform:translate(-50%,14px)}to{opacity:1;transform:translate(-50%,0)}}.wb-savebar{transform:translate(-50%,0);animation:wbRise .2s ease-out}@media (prefers-reduced-motion:reduce){.wb-savebar{animation:none}}`}</style>
    </div>
    </PendingVideoFilesContext.Provider>
  );
}

function Breadcrumb({ parts }: { parts: string[] }) {
  return (
    <span className="inline-flex items-center gap-1">
      {parts.map((part, index) => (
        <Fragment key={index}>
          {index > 0 && <AppIcon className="ri-arrow-right-s-line opacity-50"></AppIcon>}
          <span className="truncate max-w-[160px]">{part}</span>
        </Fragment>
      ))}
    </span>
  );
}

function Meter({ icon, value, label }: { icon: string; value: string; label: string }) {
  return (
    <span className="inline-flex items-baseline gap-1.5">
      <AppIcon className={`${icon} text-foreground-400 self-center`}></AppIcon>
      <strong className="font-heading text-[15px] font-black text-foreground-900 tabular-nums leading-none">{value}</strong>
      <span className="text-[11px] text-foreground-400">{label}</span>
    </span>
  );
}

// At-a-glance sequence — click a dot to jump to that part.
function FlowStrip({ components, selectedId, onJump, displayWeek }: { components: ModuleComponent[]; selectedId: string | null; onJump: (id: string) => void; displayWeek?: SessionTitleWeek }) {
  if (components.length === 0) return null;
  return (
    <div className="mt-3 flex items-center gap-1 flex-wrap">
      {components.map((component, index) => {
        const tone = toneFor(component.type);
        const active = component.id === selectedId;
        return (
          <button
            key={component.id}
            onClick={() => onJump(component.id)}
            title={`${index + 1}. ${componentSessionTitle(component, displayWeek, component.title || weekTypeLabel(component.type))}`}
            className={`h-2 rounded-full transition-all ${tone.marker} ${active ? 'w-7 ring-2 ring-offset-1 ring-foreground-300' : 'w-4 opacity-70 hover:opacity-100 hover:w-6'}`}
          />
        );
      })}
    </div>
  );
}

// A "+" threaded into the spine records exactly where the new component lands;
// the actual picker opens in a roomy dialog instead of squeezing into the rail.
function InsertionZone({ active, onOpen, first, last }: { active: boolean; onOpen: () => void; first?: boolean; last?: boolean }) {
  return (
    <div className={`group/insert flex gap-3 ${active ? 'py-1' : ''}`}>
      <SpineGutter connectTop={!first} connectBottom={!last} />
      <div className="flex-1 flex items-center">
        <button onClick={onOpen} className={`relative flex w-full items-center justify-center transition-all ${active ? 'h-8' : 'h-5'}`} aria-label="Add a component here">
          <span className={`absolute inset-x-0 h-px bg-primary-200 transition-opacity ${active ? 'opacity-100' : 'opacity-0 group-hover/insert:opacity-100'}`} />
          <span className={`relative inline-flex items-center gap-1 rounded-full border bg-background-50 px-2 py-0.5 text-[10px] font-bold transition-all ${active ? 'border-primary-300 text-primary-700 shadow-sm' : 'border-background-200 text-foreground-400 opacity-0 group-hover/insert:border-primary-200 group-hover/insert:text-primary-600 group-hover/insert:opacity-100'}`}>
            <AppIcon className="ri-add-line"></AppIcon> {active ? 'Adding here' : 'Add here'}
          </span>
        </button>
      </div>
    </div>
  );
}

// The left "spine" gutter — a continuous line threaded through every node and
// insertion point, with a slot for the node marker.
function SpineGutter({ connectTop = true, connectBottom = true, children }: { connectTop?: boolean; connectBottom?: boolean; children?: ReactNode }) {
  return (
    <div className="relative w-7 shrink-0 flex justify-center">
      <span className={`absolute left-1/2 -translate-x-1/2 top-0 h-1/2 w-0.5 ${connectTop ? 'bg-background-200' : 'bg-transparent'}`} />
      <span className={`absolute left-1/2 -translate-x-1/2 bottom-0 h-1/2 w-0.5 ${connectBottom ? 'bg-background-200' : 'bg-transparent'}`} />
      <div className="relative z-10 flex items-center h-full">{children}</div>
    </div>
  );
}

interface RailNodeProps {
  component: ModuleComponent;
  displayWeek?: SessionTitleWeek;
  index: number;
  selected: boolean;
  focused?: boolean;
  issues: number;
  nested?: boolean;
  weekSessionDate?: string;
  /**
   * The delivery days of this week a ticked holiday falls on, as `YYYY-MM-DD`.
   *
   * A warning and nothing else: a live session dated to one of these still runs
   * on that date, still belongs to this week and is still scheduled, created
   * and pushed to Teams exactly as it was. Nothing here reads it as a clash to
   * resolve -- whether the session runs is the author's call, made on the week.
   */
  holidayDates?: string[];
  /**
   * Set only for a live session Microsoft has a confirmed meeting for, on a date
   * its week no longer runs on.
   *
   * Every other live session follows its week automatically -- the planner
   * re-dates it. This one is held on the booked date because real attendees were
   * invited to it, so it moves from the Teams Meetings page, which asks
   * Microsoft. Stated here and nowhere corrected.
   */
  dateDrift?: LiveSessionDateDrift;
  onSelect?: () => void;
  onDuplicate?: () => void;
  onDelete?: () => void;
  /**
   * Other weeks in the same module the clone button can copy this component
   * into. Left unset (the standalone week builder and templates, which only
   * ever hold one week) collapses the clone button back to its old
   * single-click "duplicate in this week" behaviour.
   */
  otherWeeks?: { id: string; label: string }[];
  onCopyToWeek?: (weekId: string) => void;
  /** Moves this component (and its linked partner) to another week of the module. */
  onMoveToWeek?: (weekId: string) => void;
  /** The live-session/recording link, in words; empty for a component that has none. */
  linkLabel?: string;
  /** What else moves with this component, in words; empty when it moves alone. */
  moveNote?: string;
  recordings?: ModuleComponent[];
  recordingActions?: {
    selectedId: string | null;
    onSelect: (id: string) => void;
    onDelete: (id: string) => void;
    onDuplicate: (component: ModuleComponent) => void;
    onCopy?: (component: ModuleComponent, weekId: string) => void;
    onMove?: (component: ModuleComponent, weekId: string) => void;
  };
}

// Sortable wrapper — @dnd-kit gives smooth transforms + keyboard support, and
// the drag is contained (vertical, within the rail's scroll area) via modifiers
// on the context. A Point's list item wraps just one row, so the immediate
// parent cannot be the boundary for reordering components.
function SortableRailNode(props: RailNodeProps) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: props.component.id });
  const style = { transform: CSS.Transform.toString(transform), transition };
  return (
    <div ref={setNodeRef} style={style} className={isDragging ? 'opacity-40' : ''}>
      <RailNodeCard {...props} handleProps={{ ...attributes, ...listeners }} />
    </div>
  );
}

function RailNodeCard({ component, displayWeek, index, selected, focused = false, issues, nested = false, weekSessionDate, holidayDates, dateDrift, dragging, onSelect, onDuplicate, onDelete, otherWeeks, onCopyToWeek, onMoveToWeek, linkLabel = '', moveNote = '', recordings = [], recordingActions, handleProps }: RailNodeProps & { dragging?: boolean; handleProps?: Record<string, unknown> }) {
  const displayTitle = componentSessionTitle(component, displayWeek, component.title || weekTypeLabel(component.type));
  const definition = getComponentDefinition(component.type);
  const tone = toneFor(component.type);
  const isLiveSession = component.type === 'live-session';
  const externalTeamsCalendar = isLiveSession && !component.settings.extraTeamsMeetingUrl
    && (component.settings.teamsMeetingType === 'linked-external' || Boolean(component.settings.liveSessionLinkOverride));
  // The date this live session itself holds. It used to fall back to the week's
  // date, which read as a scheduled session -- but a live session with no date
  // of its own is not placed on the calendar and is not sent to Teams, so a
  // borrowed date said the opposite of what was true. The week's date is still
  // shown below, labelled as the week's.
  const scheduledDate = isLiveSession ? String(component.settings.sessionDate || '') : '';
  const weekDate = isLiveSession && !scheduledDate ? String(weekSessionDate || '') : '';
  // The week already says a holiday falls on it. This says WHICH live session
  // it lands on, which is the part an author acts on in a week running more
  // than one. Stated only -- the row is otherwise completely ordinary.
  const onHoliday = Boolean(
    isLiveSession
    && scheduledDate
    && (holidayDates || []).includes(scheduledDate.slice(0, 10)),
  );
  // Nobody has opened this one yet: it still carries the title, the defaults and
  // the empty settings that adding it produced. Said on the row so a week of
  // twenty components shows at a glance which ones are still placeholders --
  // it is a hint and nothing else, and it disappears on the first real edit.
  const unedited = componentLooksUnedited(component, weekAutoTitleLabels(component.type));
  return (
    <div id={`node-${component.id}`} data-focused={focused || undefined} className="group/node">
      {/* Its own row above the card rather than beside the title: the title
          line already truncates in a narrow rail, and a component's name is
          what an author scans for -- the hint says something ABOUT the row,
          so it sits over the row instead of competing with what's in it. */}
      {unedited && (
        <div className="ml-10 flex items-center">
          <span
            data-testid="component-unedited-hint"
            title="Nothing has been filled in on this component yet — it still has its default title, hours and empty content. Select it to author it."
            className="inline-flex items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50 px-1.5 py-px text-[9px] font-bold uppercase tracking-wide text-indigo-700"
          >
            <AppIcon className="ri-edit-box-line text-[10px]"></AppIcon>
            Not edited yet
          </span>
        </div>
      )}
      <div className="flex gap-3">
        <SpineGutter>
          <span className={`grid place-items-center w-7 h-7 rounded-full text-white text-[11px] font-bold shadow-sm ${tone.marker} ${selected ? 'ring-4 ' + tone.grip : ''}`}>{index + 1}</span>
        </SpineGutter>
        <div
          onClick={onSelect}
          className={`min-w-0 flex-1 my-1 ${nested ? 'grid grid-cols-[20px_32px_minmax(0,1fr)] items-start gap-x-2 gap-y-1.5' : 'flex flex-wrap items-center gap-2'} rounded-xl border px-2.5 py-2.5 transition-all cursor-pointer ${dragging ? 'border-primary-300 bg-background-50 shadow-xl ring-2 ring-primary-200' : focused ? 'border-primary-400 bg-primary-50 shadow-md ring-4 ring-primary-200/70' : selected ? `${tone.border} ${tone.soft} shadow-sm` : 'border-background-200 bg-background-50 hover:border-background-300 hover:shadow-sm'}`}
        >
          <button type="button" {...(handleProps || {})} onClick={e => e.stopPropagation()} aria-label="Drag to reorder" className="grid place-items-center w-5 h-8 -ml-0.5 shrink-0 text-foreground-300 hover:text-foreground-600 cursor-grab active:cursor-grabbing touch-none rounded"><AppIcon className="ri-draggable"></AppIcon></button>
          <span className={`grid place-items-center w-8 h-8 rounded-lg shrink-0 ${tone.chip}`}><AppIcon className={`${definition.icon} text-base`}></AppIcon></span>
          <span className="flex-1 min-w-0">
          <span className={`flex min-w-0 gap-2 ${nested ? 'items-start' : 'items-center'}`}>
            <span onMouseEnter={showFullTextWhenTruncated} className={`min-w-0 flex-1 text-[13px] font-bold ${nested ? 'break-words [overflow-wrap:anywhere]' : 'truncate'} ${unedited ? 'text-foreground-500' : 'text-foreground-900'}`}>{displayTitle}</span>
            {issues > 0 && <span className="shrink-0 inline-flex items-center gap-0.5 text-[9px] font-bold text-amber-600"><AppIcon className="ri-error-warning-fill"></AppIcon>{issues}</span>}
          </span>
          {nested && scheduledDate && (
            <span className="mt-1 flex flex-wrap items-center gap-x-1 text-[10px] text-foreground-400">
              <AppIcon className="ri-calendar-line shrink-0" />
              Session:
              <time dateTime={scheduledDate} className="whitespace-nowrap tabular-nums">{formatDateLabel(scheduledDate)}</time>
            </span>
          )}
          <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-foreground-400">
            <span className={`font-semibold ${tone.text}`}>{recordings.length ? 'Live session & recording' : weekTypeLabel(component.type)}</span>
            <span className="tabular-nums">{formatHoursMinutes(component.expectedOtjh)}</span>
            <span className="tabular-nums">{component.points}pts</span>
            {component.ksbMappings.length > 0 && <span className="tabular-nums">{component.ksbMappings.length} KSB</span>}
            {!nested && scheduledDate && <span className="tabular-nums">{formatDateLabel(scheduledDate)}</span>}
            {isLiveSession && ['missing', 'ambiguous'].includes(String(component.settings?.teamsCalendarBinding || '')) && (
              <span
                title={externalTeamsCalendar
                  ? 'This date has no confirmed session in the imported Teams calendar. The organizer must check or extend the original series in Teams, then its updated dates can be imported and matched here. The existing meeting link is preserved.'
                  : 'This date has no confirmed calendar session. Open Update Teams meeting to review the module calendar.'}
                className="inline-flex items-center gap-1 rounded-full border border-amber-300 bg-amber-100 px-1.5 py-px text-[9px] font-bold text-amber-800"
              >
                <AppIcon className="ri-calendar-schedule-line text-[10px]"></AppIcon>
                Teams date awaiting confirmation
              </span>
            )}
            {/* Says what is missing rather than filling it in: this session is
                not on the calendar and not in the Teams series until it has a
                date of its own. The week's date is offered as context, marked
                as the week's so it cannot be read as this session's. */}
            {isLiveSession && !scheduledDate && (
              <span
                title="This live session has no date, so it is not on the calendar and is not sent to Teams. Give it one in its settings."
                className="inline-flex items-center gap-1 rounded-full border border-amber-300 bg-amber-100 px-1.5 py-px text-[9px] font-bold text-amber-800"
              >
                <AppIcon className="ri-calendar-close-line text-[10px]"></AppIcon>
                No date
              </span>
            )}
            {weekDate && <span className="tabular-nums text-foreground-300">week: {formatDateLabel(weekDate)}</span>}
            {linkLabel && !recordings.length && (
              <span
                data-testid="component-link-label"
                title={linkLabel === 'Not linked'
                  ? 'This recording is not linked to a live session. It needs its own recording link and moves on its own.'
                  : linkLabel === 'Linked session missing'
                    ? 'The live session this recording was linked to no longer exists, so it plays nothing. Open the recording to link it again.'
                    : moveNote
                      ? 'Linked: the recording plays the live session’s recording and takes its date. Moving either one to another week moves both, whichever weeks they are in now.'
                      : 'Linked to a live session in another module: the recording plays that session’s recording. Moving this recording never moves that session, and they stay linked.'}
                className={`inline-flex min-w-0 max-w-full items-center gap-1 rounded-full border px-1.5 py-px text-[9px] font-bold ${linkLabel === 'Not linked' ? 'border-background-300 bg-background-100 text-foreground-500' : linkLabel === 'Linked session missing' ? 'border-amber-300 bg-amber-100 text-amber-800' : 'border-purple-200 bg-purple-50 text-purple-700'}`}
              >
                <AppIcon className={`${linkLabel === 'Not linked' || linkLabel === 'Linked session missing' ? 'ri-link-unlink-m' : 'ri-link-m'} text-[10px]`}></AppIcon>
                <span className="truncate">{linkLabel}</span>
              </span>
            )}
            {exceptionalDate(component, true) && (
              <span className="inline-flex items-center gap-1 rounded-full border border-purple-200 bg-purple-50 px-2 py-0.5 text-[10px] font-semibold text-purple-800">
                <AppIcon className="ri-calendar-check-line" /> {component.settings.readingWeekRequest ? 'Exception pending save' : 'Exceptional session'}
                {onDelete && !exceptionBooked(component) && (
                  <button type="button" className="underline underline-offset-2" onClick={event => { event.stopPropagation(); onDelete(); }}>
                    Withdraw
                  </button>
                )}
              </span>
            )}
            {onHoliday && (
              <span
                title="This live session falls on a holiday. It is unchanged: same date, same week, still scheduled."
                className="inline-flex items-center gap-1 rounded-full border border-amber-300 bg-amber-100 px-1.5 py-px text-[9px] font-bold text-amber-800"
              >
                <AppIcon className="ri-error-warning-line text-[10px]"></AppIcon>
                Holiday
              </span>
            )}
          </span>
        </span>
        {recordings.length > 0 && recordingActions && (
          <div className={`min-w-0 space-y-1 border-t border-background-200 pt-2 ${nested ? 'col-span-3' : 'basis-full'}`}>
            <button type="button" aria-pressed={recordingActions.selectedId === component.id}
              onClick={event => { event.stopPropagation(); onSelect?.(); }}
              className="flex min-h-9 w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[12px] font-semibold text-primary-700 hover:bg-primary-50">
              <AppIcon className="ri-group-line" />Live session settings
            </button>
            {recordings.map(recording => (
              <div key={recording.id} id={`node-${recording.id}`} data-testid="grouped-session-recording" className={`flex min-w-0 flex-wrap items-center gap-1 rounded-lg border px-2 py-1 ${recordingActions.selectedId === recording.id ? 'border-primary-300 bg-primary-50' : 'border-background-200 bg-background-50'}`}>
                <button type="button" aria-pressed={recordingActions.selectedId === recording.id}
                  onClick={event => { event.stopPropagation(); recordingActions.onSelect(recording.id); }}
                  className="min-h-9 min-w-0 flex-1 text-left text-[12px] font-semibold text-primary-700">
                  <span className="flex items-center gap-2"><AppIcon className="ri-record-circle-line shrink-0" />{recordings.length === 1 ? 'Recording settings' : recording.title || 'Recording settings'}</span>
                  <span className="mt-0.5 block text-[10px] font-normal text-foreground-500">{formatHoursMinutes(recording.expectedOtjh)} · {recording.points}pts · {recording.ksbMappings.length} KSB{validateWeekComponent(recording).length > 0 ? ` · ${validateWeekComponent(recording).length} to fix` : ''}</span>
                </button>
                <CloneComponentButton label={recording.title || 'Session Recording'} otherWeeks={otherWeeks}
                  onDuplicateSameWeek={() => recordingActions.onDuplicate(recording)}
                  onCopyToWeek={recordingActions.onCopy ? targetWeekId => recordingActions.onCopy?.(recording, targetWeekId) : undefined} />
                {recordingActions.onMove && otherWeeks?.length ? <MoveComponentButton label={recording.title || 'Session Recording'} otherWeeks={otherWeeks} moveNote={moveNote}
                  onMoveToWeek={targetWeekId => recordingActions.onMove?.(recording, targetWeekId)} /> : null}
                <button type="button" aria-label={`Delete ${recording.title || 'Session Recording'}`} onClick={event => { event.stopPropagation(); recordingActions.onDelete(recording.id); }}
                  className="grid h-8 w-8 shrink-0 place-items-center rounded-lg text-foreground-400 hover:bg-red-100 hover:text-red-600"><AppIcon className="ri-delete-bin-line" /></button>
              </div>
            ))}
          </div>
        )}
        {(onDuplicate || onDelete) && (
          <span className={`flex shrink-0 items-center gap-0.5 ${nested ? 'col-span-3 justify-end border-t border-background-200 pt-1' : ''}`}>
            {onDuplicate && (
              <CloneComponentButton
                label={component.title || weekTypeLabel(component.type)}
                otherWeeks={otherWeeks}
                onDuplicateSameWeek={onDuplicate}
                onCopyToWeek={onCopyToWeek}
              />
            )}
            {onMoveToWeek && otherWeeks && otherWeeks.length > 0 && (
              <MoveComponentButton
                label={component.title || weekTypeLabel(component.type)}
                moveNote={moveNote}
                otherWeeks={otherWeeks}
                onMoveToWeek={onMoveToWeek}
              />
            )}
            <button type="button" aria-label={`Delete ${component.title || weekTypeLabel(component.type)}`} title="Delete component" onClick={e => { e.stopPropagation(); onDelete?.(); }} className="grid h-7 w-7 place-items-center rounded-lg text-foreground-400 hover:bg-red-100 hover:text-red-600"><AppIcon className="ri-delete-bin-line text-[13px]"></AppIcon></button>
          </span>
        )}
        {/* The session and its week disagree about when this runs, and the
            session's date is the one that wins everywhere downstream. Its own
            full-width line under the row: in the narrow meta line the cause,
            both dates and the action wrapped into a tall pill. */}
        {dateDrift && (
          <div
            data-testid="live-session-date-drift"
            title={`${liveSessionDriftCause(dateDrift)?.sentence ? `${liveSessionDriftCause(dateDrift)?.sentence} ` : ''}Teams calendar currently has this meeting on ${formatDateLabel(dateDrift.storedDate)}. This week is now planned for ${dateDrift.weekDates.map(formatDateLabel).join(' and ')}. ${externalTeamsCalendar
              ? 'This is an imported Teams series. Open Update Teams meeting to review and re-match its saved dates. If the planned date is missing, the organizer must update the original series in Teams before its dates can be imported. The LMS keeps the existing link and does not reschedule this series.'
              : 'This session keeps its confirmed date because attendees were invited to it. Open the Teams Meetings page and run Update to move the Microsoft meeting to the planned date and notify attendees.'}`}
            className={`${nested ? 'col-span-3' : 'basis-full'} rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[10px] leading-snug text-amber-900`}
          >
            <p className="flex items-center gap-1 font-bold">
              <AppIcon className="ri-calendar-schedule-line text-[11px] text-amber-600"></AppIcon>
              {liveSessionDriftCause(dateDrift)?.short || 'Teams date differs from the plan'}
            </p>
            <p className="mt-0.5 tabular-nums">
              Teams: {formatDateLabel(dateDrift.storedDate)} <span className="text-amber-600">→</span> planned: {formatDateLabel(dateDrift.weekDates[0])}
            </p>
            <p className="mt-0.5 font-semibold text-amber-700">
              {externalTeamsCalendar ? 'Review the imported calendar' : 'Update Teams to match'}
            </p>
          </div>
        )}
        </div>
      </div>
    </div>
  );
}

// The clone button: a single click still just duplicates in place wherever the
// rail has nowhere else to put the copy (the standalone week builder, week
// templates). Inside the module builder, where a week sits alongside its
// siblings, it opens a small menu instead so the same button can also send the
// copy to another week -- one action, offered where it applies.
function CloneComponentButton({ label, otherWeeks, onDuplicateSameWeek, onCopyToWeek }: {
  label: string;
  otherWeeks?: { id: string; label: string }[];
  onDuplicateSameWeek: () => void;
  onCopyToWeek?: (weekId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const hasOtherWeeks = Boolean(onCopyToWeek && otherWeeks && otherWeeks.length > 0);

  useEffect(() => {
    if (!open) return;
    const closeOnOutsideClick = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', closeOnOutsideClick);
    window.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('mousedown', closeOnOutsideClick);
      window.removeEventListener('keydown', closeOnEscape);
    };
  }, [open]);

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        aria-label={`Duplicate ${label}`}
        aria-haspopup={hasOtherWeeks ? 'menu' : undefined}
        aria-expanded={hasOtherWeeks ? open : undefined}
        title={hasOtherWeeks ? 'Duplicate component' : 'Duplicate component in this week'}
        onClick={e => {
          e.stopPropagation();
          if (!hasOtherWeeks) { onDuplicateSameWeek(); return; }
          setOpen(prev => !prev);
        }}
        className="grid h-7 w-7 place-items-center rounded-lg text-foreground-400 hover:bg-background-100 hover:text-primary-600"
      >
        <AppIcon className="ri-file-copy-line text-[13px]"></AppIcon>
      </button>
      {open && hasOtherWeeks && (
        <div role="menu" onClick={e => e.stopPropagation()} className="absolute right-0 top-full z-20 mt-1 w-56 overflow-hidden rounded-xl border border-background-200 bg-background-50 py-1 shadow-xl">
          <button type="button" role="menuitem" onClick={() => { setOpen(false); onDuplicateSameWeek(); }} className="flex w-full items-center gap-2 px-3 py-2 text-left text-[11px] font-semibold text-foreground-800 hover:bg-background-100">
            <AppIcon className="ri-file-copy-line text-[13px] text-foreground-400"></AppIcon>
            Duplicate in this week
          </button>
          <p className="mt-1 border-t border-background-200 px-3 pb-1 pt-1.5 text-[9px] font-bold uppercase tracking-wide text-foreground-400">Copy to another week</p>
          <div className="max-h-48 overflow-y-auto">
            {otherWeeks!.map(week => (
              <button key={week.id} type="button" role="menuitem" onClick={() => { setOpen(false); onCopyToWeek?.(week.id); }} className="flex w-full items-center gap-2 px-3 py-2 text-left text-[11px] font-semibold text-foreground-700 hover:bg-primary-50 hover:text-primary-700">
                <AppIcon className="ri-arrow-right-up-line text-[13px] text-foreground-400"></AppIcon>
                <span className="truncate">{week.label}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

const COMPONENT_PICKER_DESCRIPTIONS: Partial<Record<ModuleComponentType, string>> = {
  'live-session': 'Schedule a tutor-led Teams session.',
  'recording-placeholder': 'Play a live session’s Teams recording. Link it to any session, in any week or module.',
  video: 'Add a recorded lesson or external video.',
  reading: 'Share written guidance, a document or PDF.',
  podcast: 'Add audio learners can listen to in their own time.',
  powerpoint: 'Upload a slide deck or learner presentation.',
  quiz: 'Check understanding with a linked quiz.',
  assignment: 'Set a task for learners to submit.',
};

function ComponentTypePickerDialog({ atIndex, componentCount, onPick, onClose, onReuse, selfStudyOnly = false, allowedTypes }: {
  atIndex: number;
  componentCount: number;
  onPick: (type: ModuleComponentType) => void;
  onClose: () => void;
  onReuse?: () => void;
  selfStudyOnly?: boolean;
  allowedTypes?: readonly ModuleComponentType[];
}) {
  const [search, setSearch] = useState('');
  const query = search.trim().toLowerCase();
  const visibleTypes = weekPaletteTypes.filter(type => (!selfStudyOnly || type.type !== 'live-session') && (!allowedTypes || allowedTypes.includes(type.type)) && (
    !query
    || type.label.toLowerCase().includes(query)
    || type.group.toLowerCase().includes(query)
    || String(COMPONENT_PICKER_DESCRIPTIONS[type.type] || '').toLowerCase().includes(query)
  ));
  const placement = componentCount === 0
    ? 'This will be the first component in the week.'
    : atIndex === 0
      ? 'The new component will be added at the start of the week.'
      : atIndex >= componentCount
        ? 'The new component will be added at the end of the week.'
        : `The new component will be inserted at position ${atIndex + 1}.`;

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    window.addEventListener('keydown', closeOnEscape);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener('keydown', closeOnEscape);
    };
  }, [onClose]);

  return createPortal(
    <div className="fixed inset-0 z-[90] flex items-end justify-center bg-black/45 p-0 backdrop-blur-sm sm:items-center sm:p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-labelledby="component-picker-title" className="flex max-h-[92vh] w-full flex-col overflow-hidden rounded-t-2xl border border-background-200 bg-background-50 shadow-2xl sm:max-w-3xl sm:rounded-2xl" onClick={event => event.stopPropagation()}>
        <div className="border-b border-background-200 px-4 py-4 sm:px-5">
          <div className="flex items-start justify-between gap-4">
            <div className="flex min-w-0 items-start gap-3">
              <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-primary-50 text-primary-600"><AppIcon className="ri-add-box-line text-lg"></AppIcon></span>
              <div className="min-w-0">
                <h3 id="component-picker-title" className="text-base font-heading font-bold text-foreground-950">Add a component</h3>
                <p className="mt-1 text-[12px] font-medium text-foreground-500">Choose one learning activity. It will open immediately so you can complete its details.</p>
              </div>
            </div>
            <button type="button" onClick={onClose} aria-label="Close component picker" className="grid h-8 w-8 shrink-0 place-items-center rounded-lg text-foreground-500 transition-smooth hover:bg-background-100 hover:text-foreground-900"><AppIcon className="ri-close-line text-lg"></AppIcon></button>
          </div>
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-primary-100 bg-primary-50/60 px-3 py-2 text-[11px] font-semibold text-primary-700">
            <AppIcon className="ri-map-pin-line shrink-0"></AppIcon>
            {placement}
          </div>
          <label className="relative mt-3 block">
            <AppIcon className="ri-search-line pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-foreground-400"></AppIcon>
            <input autoFocus value={search} onChange={event => setSearch(event.target.value)} placeholder="Search component types..." className="h-10 w-full rounded-lg border border-foreground-200/70 bg-background-50 pl-9 pr-3 text-[12px] font-medium text-foreground-900 outline-none transition-smooth placeholder:text-foreground-300 focus:border-primary-300 focus:ring-2 focus:ring-primary-100" />
          </label>
        </div>
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto bg-background-100/45 p-4 sm:p-5">
          {weekPaletteGroups.map(group => {
            const groupTypes = visibleTypes.filter(type => type.group === group);
            if (!groupTypes.length) return null;
            return (
              <section key={group}>
                <p className="mb-2 text-[10px] font-bold uppercase tracking-[0.14em] text-foreground-400">{group}</p>
                <div className="grid gap-2 sm:grid-cols-2">
                  {groupTypes.map(type => {
                    const tone = TONE[type.tone] || TONE.slate;
                    const definition = getComponentDefinition(type.type);
                    return (
                      <button key={type.type} type="button" onClick={() => onPick(type.type)} className="group/tile flex min-h-[88px] items-start gap-3 rounded-xl border border-background-200 bg-background-50 p-3 text-left shadow-sm transition-all hover:-translate-y-0.5 hover:border-primary-200 hover:shadow-md focus:outline-none focus:ring-2 focus:ring-primary-200">
                        <span className={`grid h-10 w-10 shrink-0 place-items-center rounded-xl ${tone.chip} transition-transform group-hover/tile:scale-105`}><AppIcon className={`${type.icon} text-lg`}></AppIcon></span>
                        <span className="min-w-0 flex-1">
                          <span className="flex items-start justify-between gap-2">
                            <span className="text-[13px] font-bold text-foreground-900">{type.label}</span>
                            <AppIcon className="ri-arrow-right-line shrink-0 text-primary-500 opacity-0 transition-opacity group-hover/tile:opacity-100"></AppIcon>
                          </span>
                          <span className="mt-1 block text-[11px] leading-relaxed text-foreground-500">{COMPONENT_PICKER_DESCRIPTIONS[type.type]}</span>
                          <span className="mt-2 flex items-center gap-2 text-[10px] font-semibold text-foreground-400 tabular-nums">
                            <span>{definition.defaultOtjh}h OTJH</span><span className="h-1 w-1 rounded-full bg-foreground-300"></span><span>{definition.defaultPoints} points</span>
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              </section>
            );
          })}
          {!visibleTypes.length && <div className="rounded-xl border border-dashed border-background-300 bg-background-50 px-4 py-10 text-center text-[12px] font-medium text-foreground-500">No component types match “{search}”.</div>}
        </div>
        <div className="flex flex-col-reverse gap-2 border-t border-background-200 bg-background-50 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-5">
          <p className="text-[10px] font-medium text-foreground-400">You can reorder components from the week timeline at any time.</p>
          <div className="flex items-center justify-end gap-2">
            {onReuse && <button type="button" onClick={onReuse} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-3 text-[11px] font-bold text-primary-700 hover:bg-primary-100"><AppIcon className="ri-file-copy-line"></AppIcon>Reuse existing</button>}
            <button type="button" onClick={onClose} className="h-9 rounded-lg border border-background-200 bg-background-50 px-3 text-[11px] font-bold text-foreground-700 hover:bg-background-100">Cancel</button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}

// Shared week rail: the sortable, insertable list of a week's components.
// Used by both the standalone week builder and the module builder's per-week
// panel, so a week looks and behaves identically in both places. Owns its own
// add/duplicate/remove/reorder UI state; the parent owns the actual component
// list (and whatever persistence — save-to-template vs save-to-module — sits
// on top of it), via a single `onChange(nextComponents)` callback.
const pointCollisionDetection: CollisionDetection = args => {
  const cards = args.droppableContainers.filter(container => container.data.current?.kind !== 'week-point-target');
  const hits = pointerWithin({ ...args, droppableContainers: cards });
  if (hits.length) return hits;
  const sections = args.droppableContainers.filter(container => container.data.current?.kind === 'week-point-target');
  const sectionHits = pointerWithin({ ...args, droppableContainers: sections });
  return sectionHits.length ? sectionHits : closestCenter({ ...args, droppableContainers: cards });
};

export interface WeekComponentRailProps {
  allowedTypes?: readonly ModuleComponentType[];
  /** Each new value opens the component picker at the end of the week (an "Add component" button outside the rail). */
  addRequest?: number;
  prepareLive?: (component: ModuleComponent) => Promise<boolean>;
  /** Optional presentation of the same editable rows, without slicing mutation state. */
  renderComponentList?: (items: { component: ModuleComponent; members: ModuleComponent[]; node: ReactNode }[], searchTerm: string, actions: { addComponent: (pointId: string) => void }) => ReactNode;
  pointStructure?: { points: WebPoint[]; onChange: (points: WebPoint[]) => void };
  /** Keep presentation-only session groups inside the author's Point boundaries. */
  componentSectionKey?: (componentId: string) => string | null;
  selfStudyOnly?: boolean;
  weekId: string;
  displayWeek?: SessionTitleWeek;
  components: ModuleComponent[];
  selectedId: string | null;
  focusedId?: string;
  onSelectId: (id: string | null) => void;
  onChange: (next: ModuleComponent[]) => void;
  pointsByType: Partial<Record<ModuleComponentType, number>>;
  // 'standalone' (default) is the full card used by the week builder and the
  // module builder's per-component editor view. 'nested' drops the outer
  // card/sticky chrome and the "The week, in order" header — used when the
  // rail is embedded inline under a week row (module builder's accordion),
  // where that framing/label would just repeat what the week row already says.
  variant?: 'standalone' | 'nested';
  // The week's own calendar date, for a live-session row that has not been
  // given its own date yet. Unset for a template, which has no calendar date.
  weekSessionDate?: string;
  // The delivery days of this week a ticked holiday falls on. Passed only by a
  // caller that has read the module's session plan; see RailNodeProps for what
  // it does (warn) and does not do (anything else).
  holidayDates?: string[];
  // Live sessions in this week whose own date no longer matches the week's,
  // keyed by component id. Passed only by a caller holding the module's session
  // plan -- there is nothing to compare a date against without one.
  dateDriftByComponentId?: Map<string, LiveSessionDateDrift>;
  // Opens the caller's reuse picker. Optional because the rail is shared: the
  // module builder owns the picker and the copy, and a surface without one (a
  // week template, say) simply does not pass it and shows no Reuse action.
  onReuseComponents?: () => void;
  // The module's other weeks, for the clone button's "copy to another week"
  // option. Only the module builder has other weeks to offer; a standalone
  // week builder or template editor holds a single week and leaves this unset,
  // which collapses the clone button back to a plain in-place duplicate.
  otherWeeks?: { id: string; label: string }[];
  // Sends a copy of the given component to the chosen week. Paired with
  // `otherWeeks` -- the caller owns the module's week structure, so this is
  // where the clone actually lands.
  onCopyComponentToWeek?: (component: ModuleComponent, weekId: string) => void;
  // Moves the given component -- and, while linked, its live session or
  // recording with it -- to the chosen week. Paired with `otherWeeks`, like the
  // copy above; a single-week surface leaves it unset and shows no Move action.
  onMoveComponentToWeek?: (component: ModuleComponent, weekId: string) => void;
  // The module's weeks and other modules, so a recording's row can name a
  // session in another week or module. Unset, links are read within this week.
  recordingLinks?: RecordingLinkContext;
}

export function WeekComponentRail({ prepareLive, renderComponentList, componentSectionKey, pointStructure, weekId, displayWeek, components, selectedId, focusedId = '', onSelectId, onChange, pointsByType, variant = 'standalone', weekSessionDate, holidayDates, dateDriftByComponentId, onReuseComponents, otherWeeks, onCopyComponentToWeek, onMoveComponentToWeek, recordingLinks, selfStudyOnly = false, allowedTypes, addRequest = 0 }: WeekComponentRailProps) {
  const [pickerIndex, setPickerIndex] = useState<number | null>(null);
  useEffect(() => {
    if (addRequest > 0) { setPickerPointId(null); setPickerIndex(components.length); }
    // Only a new request opens the picker.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [addRequest]);
  const [pickerPointId, setPickerPointId] = useState<string | null>(null);
  const [activeDragId, setActiveDragId] = useState<string | null>(null);
  const [componentSearch, setComponentSearch] = useState('');
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const openPicker = (index: number, pointId: string | null = null) => {
    setPickerPointId(pointId);
    setPickerIndex(index);
  };
  const listActions = { addComponent: (pointId: string) => {
    const memberIds = new Set(pointStructure?.points.find(point => point.id === pointId)?.componentIds || []);
    const last = components.reduce((at, component, index) => memberIds.has(component.id) ? index : at, -1);
    openPicker(last < 0 ? components.length : last + 1, pointId);
  } };

  const addComponentAt = async (type: ModuleComponentType, index: number) => {
    const component = createEmptyComponent(weekId, type, components.length + 1);
    component.title = `${weekTypeLabel(type)} ${components.length + 1}`;
    const rulePoints = pointsByType[type];
    if (typeof rulePoints === 'number') component.points = rulePoints;
    if (type === 'live-session' && prepareLive && !await prepareLive(component)) return;
    // A live session arrives with its session recording right after it, linked.
    const added = withLinkedRecordings([component], () => {
      const recording = createEmptyComponent(weekId, 'recording-placeholder', components.length + 2);
      const recordingPoints = pointsByType['recording-placeholder'];
      return typeof recordingPoints === 'number' ? { ...recording, points: recordingPoints } : recording;
    });
    const next = [...components];
    next.splice(index, 0, ...added);
    onChange(next);
    if (pointStructure && pickerPointId) pointStructure.onChange(assignPointComponents(pointStructure.points, pickerPointId, added.map(item => item.id), next));
    onSelectId(component.id);
    setPickerIndex(null);
    setPickerPointId(null);
  };

  const duplicateComponent = (component: ModuleComponent) => {
    if (component.type === 'live-session' && prepareLive && (exceptionalDate(component, true) || holidayDates?.length)) {
      void addComponentAt('live-session', components.indexOf(component) + 1);
      return;
    }
    const clone: ModuleComponent = { ...component, id: makeAuthoringId('component'), ksbMappings: component.ksbMappings.map(k => ({ ...k, id: makeAuthoringId('ksb') })) };
    const index = components.findIndex(c => c.id === component.id);
    const next = [...components];
    next.splice(index + 1, 0, clone);
    onChange(next);
    const pointId = pointStructure && pointOfComponent(pointStructure.points, component.id);
    if (pointStructure && pointId) pointStructure.onChange(assignPointComponents(pointStructure.points, pointId, [clone.id], next));
    onSelectId(clone.id);
  };

  // What the row says about its link, in words: the recording names its
  // session (and its week or module when elsewhere), the session says it has a
  // recording, and an unlinked recording says so rather than looking like an
  // ordinary one. Without the module's context the rail reads this week alone.
  const linkContext = recordingLinks || { moduleId: '', weeks: [{ id: weekId, label: 'This week', components }] };
  const linkLabel = (component: ModuleComponent) => describeRecordingLink(component, linkContext, weekId);
  // What else a Move takes along, named with the week each sits in now.
  const moveNote = (component: ModuleComponent) => {
    const partners = movingPartnersOf(component, linkContext);
    if (!partners.length) return '';
    const names = partners.map(item => `${item.component.title || weekTypeLabel(item.component.type)} (${item.week.id === weekId ? 'this week' : item.week.label})`);
    return `Linked, so this also moves: ${names.join(', ')}. Unlink them first to move one alone.`;
  };

  // Deleting a live session asks about every recording linked to it in this
  // module, in this week or another: delete them too, or keep them unlinked.
  // Recordings in other weeks are changed through the module-wide context; a
  // surface without one (a template) only ever holds this week.
  const removeComponent = (id: string) => {
    const component = components.find(c => c.id === id);
    if (component && exceptionalDate(component, true) && exceptionBooked(component)) {
      void showCurriculumAlert({ title: 'Review this Teams booking first', icon: 'warning',
        text: 'This exception has a meeting. Review the booking in Teams Meetings before removing the session. No invitations have changed.' });
      return;
    }
    const { sameWeek, otherWeeks: elsewhere } = component
      ? linkedRecordingsByPlace(linkContext, component, weekId)
      : { sameWeek: [], otherWeeks: [] };
    const recordings = [...sameWeek, ...elsewhere.map(item => item.recording)];
    const remove = (withRecordings: boolean) => {
      const next = removeComponentFromWeek(components, id, withRecordings);
      onChange(next);
      if (pointStructure) {
        const retained = new Set(next.map(item => item.id));
        const removed = new Set(components.filter(item => !retained.has(item.id)).map(item => item.id));
        pointStructure.onChange(pointStructure.points.map(point => ({ ...point, componentIds: point.componentIds.filter(member => !removed.has(member)) })));
      }
      if (elsewhere.length && withRecordings && recordingLinks?.removeComponents) {
        recordingLinks.removeComponents(elsewhere.map(item => item.recording.id));
      } else {
        elsewhere.forEach(({ recording }) => recordingLinks?.setLink(recording.id, '', ''));
      }
      if (selectedId === id || (withRecordings && recordings.some(item => item.id === selectedId))) onSelectId(null);
    };
    if (!recordings.length) {
      if (component && exceptionalDate(component, true)) {
        void showCurriculumConfirm({ title: 'Withdraw this exception?', text: 'This removes the live session when you save the module.',
          confirmButtonText: 'Withdraw exception', onConfirm: () => remove(false) });
      } else remove(false);
      return;
    }
    const where = elsewhere.length ? ` (${Array.from(new Set(elsewhere.map(item => item.week.label))).join(', ')}${sameWeek.length ? ' and this week' : ''})` : '';
    const one = recordings.length === 1;
    void showCurriculumConfirm({
      title: component && exceptionalDate(component, true) ? 'Withdraw this exception and remove the session?'
        : one ? 'Delete the session recording too?' : 'Delete the session recordings too?',
      text: `“${component?.title || 'This live session'}” is linked to ${one ? 'a session recording' : `${recordings.length} session recordings`}${where}. ${one ? 'Delete both, or keep the recording as a separate component' : 'Delete them all, or keep the recordings as separate components'} that ${one ? 'is' : 'are'} no longer linked. Neither choice touches the Teams meeting, its recording files or attendance.`,
      confirmButtonText: one ? 'Delete both' : 'Delete all',
      denyButtonText: one ? 'Keep the recording' : 'Keep the recordings',
      onConfirm: () => remove(true),
      onDeny: () => remove(false),
    });
  };

  const onDragStart = (event: DragStartEvent) => setActiveDragId(String(event.active.id));
  const onDragEnd = (event: DragEndEvent) => {
    setActiveDragId(null);
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    if (pointStructure) {
      const source = visibleGroups.find(group => group.primary.id === String(active.id));
      if (!source) return;
      const target = visibleGroups.find(group => group.primary.id === String(over.id));
      if (!target && over.data.current?.kind !== 'week-point-target') return;
      const targetPointId = over.data.current?.kind === 'week-point-target'
        ? over.data.current.pointId : pointOfComponent(pointStructure.points, String(over.id));
      const moved = movePointComponents(components, pointStructure.points,
        [source.primary, ...source.recordings].map(item => item.id), targetPointId,
        target ? [target.primary, ...target.recordings].map(item => item.id) : []);
      onChange(moved.components);
      pointStructure.onChange(moved.points);
      return;
    }
    // A linked recording follows its live session wherever the session is dropped.
    onChange(keepRecordingsWithTheirSession(reorderComponents(components, String(active.id), String(over.id))));
  };
  const activeComponent = components.find(c => c.id === activeDragId) || null;
  const searchTerm = componentSearch.trim().toLocaleLowerCase();
  const authoredGroups = authoredSessionGroups(components, recordingLinks?.moduleId);
  const sessionGroups = componentSectionKey ? authoredGroups.flatMap(group => {
    const section = componentSectionKey(group.primary.id);
    const recordings = group.recordings.filter(recording => componentSectionKey(recording.id) === section);
    const separate = group.recordings.filter(recording => componentSectionKey(recording.id) !== section);
    return [{ primary: group.primary, recordings }, ...separate.map(primary => ({ primary, recordings: [] }))];
  }).sort((left, right) => components.indexOf(left.primary) - components.indexOf(right.primary)) : authoredGroups;
  const matchingGroups = searchTerm
    ? sessionGroups.filter(group => [group.primary, ...group.recordings].some(component =>
      [componentSessionTitle(component, displayWeek), component.title, component.description, component.type, weekTypeLabel(component.type)]
        .some(value => value.toLocaleLowerCase().includes(searchTerm))))
    : sessionGroups;
  const visibleGroups = pointStructure ? [...matchingGroups].sort((left, right) => {
    const sectionIndex = (id: string) => {
      const index = pointStructure.points.findIndex(point => point.componentIds.includes(id));
      return index < 0 ? pointStructure.points.length : index;
    };
    return sectionIndex(left.primary.id) - sectionIndex(right.primary.id)
      || components.indexOf(left.primary) - components.indexOf(right.primary);
  }) : matchingGroups;
  const visibleComponents = visibleGroups.map(group => group.primary);

  const nested = variant === 'nested';
  const componentRows = visibleGroups.map(({ primary: component, recordings }, index) => ({ component, members: [component, ...recordings], node: (
    <Fragment key={component.id}>
      <SortableRailNode
        component={component}
        displayWeek={displayWeek}
        nested={nested}
        index={index}
        selected={component.id === selectedId || recordings.some(recording => recording.id === selectedId)}
        focused={component.id === focusedId || recordings.some(recording => recording.id === focusedId)}
        onSelect={() => onSelectId(component.id)}
        onDuplicate={() => duplicateComponent(component)}
        onDelete={() => removeComponent(component.id)}
        otherWeeks={otherWeeks}
        onCopyToWeek={targetWeekId => onCopyComponentToWeek?.(component, targetWeekId)}
        onMoveToWeek={onMoveComponentToWeek ? targetWeekId => onMoveComponentToWeek(component, targetWeekId) : undefined}
        linkLabel={linkLabel(component)}
        moveNote={moveNote(component)}
        issues={validateWeekComponent(component).length}
        weekSessionDate={weekSessionDate}
        holidayDates={holidayDates}
        dateDrift={dateDriftByComponentId?.get(component.id)}
        recordings={recordings}
        recordingActions={{ selectedId, onSelect: onSelectId, onDelete: removeComponent, onDuplicate: duplicateComponent,
          onCopy: onCopyComponentToWeek, onMove: onMoveComponentToWeek }}
      />
      {!searchTerm && (() => {
        const nextGroup = visibleGroups[index + 1];
        const insertionIndex = pointStructure ? components.indexOf(recordings[recordings.length - 1] || component) + 1
          : nextGroup ? components.indexOf(nextGroup.primary) : components.length;
        return <InsertionZone active={pickerIndex === insertionIndex} onOpen={() => openPicker(insertionIndex, pointStructure ? pointOfComponent(pointStructure.points, component.id) : null)} last={index === visibleComponents.length - 1} />;
      })()}
    </Fragment>
  ) }));

  return (
    <div className={nested ? 'min-w-0' : 'min-w-0 lg:sticky lg:top-6 rounded-2xl border border-background-200 bg-background-50 p-4 sm:p-5'}>
      {!nested && (
        <div className="flex items-center justify-between mb-1">
          <h4 className="text-[11px] font-bold uppercase tracking-[0.14em] text-foreground-400">The week, in order</h4>
          <span className="text-[11px] text-foreground-400 tabular-nums">{components.length} {components.length === 1 ? 'part' : 'parts'}</span>
        </div>
      )}
      {components.length > 0 && (
        <div className={nested ? 'space-y-2' : 'mt-3 space-y-2 border-y border-background-200 py-2'}>
          <div className={`flex flex-wrap items-center gap-2 ${nested ? 'justify-end' : 'justify-between'}`}>
            {!nested && <p className="text-[10px] font-medium text-foreground-400">Select a component to edit it, or add another.</p>}
            <div className="flex items-center gap-2">
              {onReuseComponents && <ReuseComponentsButton onClick={onReuseComponents} />}
              <button type="button" onClick={() => openPicker(components.length)} className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-primary-500 px-3 text-[11px] font-bold text-white shadow-sm transition-smooth hover:bg-primary-600">
                <AppIcon className="ri-add-line"></AppIcon>
                Add component
              </button>
            </div>
          </div>
          <label className="relative block">
            <span className="sr-only">Search components in this week</span>
            <AppIcon className="ri-search-line pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-foreground-400"></AppIcon>
            <input
              type="search"
              value={componentSearch}
              onChange={event => setComponentSearch(event.target.value)}
              placeholder="Search this week's components"
              aria-label="Search components in this week"
              className="h-8 w-full rounded-lg border border-background-200 bg-background-50 pl-8 pr-3 text-[11px] font-medium text-foreground-800 outline-none transition-smooth placeholder:text-foreground-400 focus:border-primary-300 focus:ring-2 focus:ring-primary-100"
            />
          </label>
        </div>
      )}

      {components.length === 0 && pickerIndex === null ? (
        <div className="mt-3">
          {renderComponentList?.([], searchTerm, listActions)}
          <button onClick={() => openPicker(0)} className="w-full rounded-xl border-2 border-dashed border-background-300 bg-background-50 py-10 text-center hover:border-primary-300 hover:bg-primary-50/40 transition-all group">
            <span className="grid place-items-center w-11 h-11 mx-auto rounded-full bg-primary-500 text-white text-xl group-hover:scale-110 transition-transform"><AppIcon className="ri-add-line"></AppIcon></span>
            <p className="mt-3 text-[13px] font-bold text-foreground-800">Add the first component</p>
            <p className="text-[11px] text-foreground-400">Choose a live session, recording, learning material or assessment.</p>
          </button>
          {onReuseComponents && (
            <div className="mt-2 flex justify-center">
              <ReuseComponentsButton onClick={onReuseComponents} label="Or reuse an existing component" />
            </div>
          )}
        </div>
      ) : (
        <DndContext sensors={sensors} collisionDetection={pointStructure ? pointCollisionDetection : closestCenter} onDragStart={onDragStart} onDragEnd={onDragEnd} onDragCancel={() => setActiveDragId(null)} modifiers={[restrictToVerticalAxis, restrictToFirstScrollableAncestor]}>
          <SortableContext items={visibleComponents.map(c => c.id)} strategy={verticalListSortingStrategy}>
            <div className="mt-2 max-h-[calc(100vh-15rem)] overflow-y-auto overflow-x-hidden px-1.5 py-1.5">
              {visibleComponents.length === 0 && searchTerm ? (
                <p className="rounded-xl border border-dashed border-background-300 px-3 py-6 text-center text-[11px] font-medium text-foreground-500">No components match “{componentSearch.trim()}”.</p>
              ) : <>
              {!searchTerm && <InsertionZone active={pickerIndex === 0} onOpen={() => openPicker(0)} first />}
              {renderComponentList ? renderComponentList(componentRows, searchTerm, listActions) : componentRows.map(item => item.node)}
              </>}
            </div>
          </SortableContext>
          <DragOverlay>
            {activeComponent ? <RailNodeCard component={activeComponent} displayWeek={displayWeek} index={components.findIndex(c => c.id === activeComponent.id)} selected dragging issues={0} nested={nested} weekSessionDate={weekSessionDate} holidayDates={holidayDates} dateDrift={dateDriftByComponentId?.get(activeComponent.id)} /> : null}
          </DragOverlay>
        </DndContext>
      )}
      {pickerIndex !== null && (
        <ComponentTypePickerDialog
          allowedTypes={allowedTypes}
          selfStudyOnly={selfStudyOnly}
          atIndex={pickerIndex}
          componentCount={components.length}
          onPick={type => addComponentAt(type, pickerIndex)}
          onClose={() => setPickerIndex(null)}
          onReuse={!pickerPointId && onReuseComponents ? () => {
            setPickerIndex(null);
            onReuseComponents();
          } : undefined}
        />
      )}
    </div>
  );
}

function ReuseComponentsButton({ onClick, label = 'Reuse' }: { onClick: () => void; label?: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-2.5 text-[11px] font-semibold text-primary-700 transition-smooth hover:bg-primary-100"
    >
      <AppIcon className="ri-file-copy-line text-[12px]"></AppIcon>
      {label}
    </button>
  );
}

// Fixed tone per pedagogical group, for the composition bar.
const GROUP_TONE: Record<string, string> = {
  'Live & recorded': 'violet',
  'Learning materials': 'emerald',
  'Assessment': 'sky',
  'Monthly cycle': 'blue',
};

interface WeekStats {
  count: number;
  totalOtjh: number;
  points: number;
  byGroup: { group: string; count: number; otjh: number }[];
  ksbCodes: string[];
  partsWithKsb: number;
  reflection: number;
  evidence: number;
  tutor: number;
  coach: number;
  assessment: number;
  cleanParts: number;
  issues: number;
}

function computeWeekStats(components: ModuleComponent[], weekKsbs: KsbMapping[]): WeekStats {
  const groups = new Map<string, { count: number; otjh: number }>();
  const codes = new Set<string>();
  weekKsbs.forEach(mapping => mapping.code && codes.add(mapping.code.toUpperCase()));
  let reflection = 0, evidence = 0, tutor = 0, coach = 0, assessment = 0, partsWithKsb = 0, cleanParts = 0, issues = 0;
  components.forEach(component => {
    const definition = getComponentDefinition(component.type);
    const bucket = groups.get(definition.group) || { count: 0, otjh: 0 };
    bucket.count += 1;
    bucket.otjh += Number(component.expectedOtjh) || 0;
    groups.set(definition.group, bucket);
    if (component.reflectionRequired) reflection += 1;
    if (component.workplaceEvidenceRequired) evidence += 1;
    if (component.tutorValidationRequired) tutor += 1;
    if (component.coachValidationRequired) coach += 1;
    if (definition.group === 'Assessment' || definition.group === 'Monthly cycle') assessment += 1;
    if (component.ksbMappings.length) { partsWithKsb += 1; component.ksbMappings.forEach(mapping => mapping.code && codes.add(mapping.code.toUpperCase())); }
    const componentIssues = validateWeekComponent(component).length;
    issues += componentIssues;
    if (componentIssues === 0) cleanParts += 1;
  });
  return {
    count: components.length,
    totalOtjh: Math.round(components.reduce((sum, c) => sum + (Number(c.expectedOtjh) || 0), 0) * 100) / 100,
    points: components.reduce((sum, c) => sum + (Number(c.points) || 0), 0),
    byGroup: [...groups.entries()].map(([group, value]) => ({ group, ...value })),
    ksbCodes: [...codes].sort(),
    partsWithKsb, reflection, evidence, tutor, coach, assessment, cleanParts, issues,
  };
}

export interface WeekOverviewPanelProps {
  components: ModuleComponent[];
  ksbMappings: KsbMapping[];
  summary: string;
  learningOutcomes: string[];
  onChangeSummary: (value: string) => void;
  onChangeLearningOutcomes: (value: string[]) => void;
}

export function WeekOverviewPanel({ components, ksbMappings, summary, learningOutcomes, onChangeSummary, onChangeLearningOutcomes }: WeekOverviewPanelProps) {
  const stats = useMemo(() => computeWeekStats(components, ksbMappings), [components, ksbMappings]);
  const readiness = stats.count ? Math.round((stats.cleanParts / stats.count) * 100) : 0;

  return (
    <div className="min-w-0 rounded-2xl border border-background-200 bg-background-50 overflow-hidden">
      <div className="px-6 py-4 border-b border-background-200 bg-background-100/40 flex items-center justify-between">
        <div>
          <p className="text-[11px] font-bold uppercase tracking-[0.14em] text-foreground-400">Week at a glance</p>
          <p className="mt-0.5 text-[12px] text-foreground-500">Select a part on the rail to edit it.</p>
        </div>
        <ReadinessDial value={readiness} />
      </div>

      <div className="divide-y divide-background-200">
        {/* Headline metrics */}
        <div className="grid min-w-0 grid-cols-2 sm:grid-cols-4 divide-x divide-y sm:divide-y-0 divide-background-200">
          <BigStat value={String(stats.count)} label="Parts" icon="ri-puzzle-line" />
          <BigStat value={String(stats.totalOtjh)} label="OTJH" icon="ri-time-line" />
          <BigStat value={String(stats.points)} label="Points" icon="ri-medal-line" />
          <BigStat value={String(stats.ksbCodes.length)} label="KSBs" icon="ri-node-tree" accent="text-primary-600" />
        </div>

        {/* Composition — the shape/balance of the week */}
        <Section title="Composition" hint="mix of learning types">
          {stats.count === 0 ? (
            <p className="text-[12px] text-foreground-400">Add parts to see the week take shape.</p>
          ) : (
            <>
              <div className="flex h-3 w-full overflow-hidden rounded-full bg-background-100">
                {stats.byGroup.map(group => (
                  <span key={group.group} title={`${group.group}: ${group.count}`} className={(TONE[GROUP_TONE[group.group]] || TONE.slate).marker} style={{ width: `${(group.count / stats.count) * 100}%` }} />
                ))}
              </div>
              <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1.5">
                {stats.byGroup.map(group => {
                  const tone = TONE[GROUP_TONE[group.group]] || TONE.slate;
                  return (
                    <span key={group.group} className="inline-flex items-center gap-1.5 text-[11px] text-foreground-600">
                      <span className={`w-2.5 h-2.5 rounded-full ${tone.marker}`} />
                      {group.group}
                      <strong className="tabular-nums text-foreground-900">{group.count}</strong>
                      <span className="text-foreground-400 tabular-nums">· {Math.round(group.otjh * 10) / 10}h</span>
                    </span>
                  );
                })}
              </div>
            </>
          )}
        </Section>

        {/* KSB coverage — compliance-critical */}
        <Section title="KSB coverage" hint={`${stats.partsWithKsb}/${stats.count} parts map KSBs`}>
          {stats.ksbCodes.length === 0 ? (
            <p className="text-[12px] text-foreground-400">No KSBs mapped yet. Open a part to map Knowledge, Skills & Behaviours.</p>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {stats.ksbCodes.map(code => <span key={code} className="rounded-md bg-primary-100 px-2 py-0.5 text-[11px] font-bold text-primary-700 tabular-nums">{code}</span>)}
            </div>
          )}
        </Section>

        {/* Assurance load */}
        <Section title="Assurance" hint="what the week demands of learners">
          <div className="grid min-w-0 grid-cols-2 sm:grid-cols-3 xl:grid-cols-5 gap-2">
            <AssureChip icon="ri-chat-quote-line" value={stats.reflection} label="Reflection" />
            <AssureChip icon="ri-briefcase-4-line" value={stats.evidence} label="Evidence" />
            <AssureChip icon="ri-user-star-line" value={stats.tutor} label="Tutor sign-off" />
            <AssureChip icon="ri-shield-user-line" value={stats.coach} label="Coach sign-off" />
            <AssureChip icon="ri-award-line" value={stats.assessment} label="Assessments" />
          </div>
        </Section>

        {/* Editable week detail */}
        <Section title="Week detail">
          <Field editField="summary" label="Summary"><textarea value={summary} onChange={e => onChangeSummary(e.target.value)} rows={2} placeholder="What this week is about…" className={`${inputClass} resize-none`} /></Field>
          <Field editField="learningOutcomes" label="Learning outcomes" className="mt-4"><textarea value={learningOutcomes.join('\n')} onChange={e => onChangeLearningOutcomes(e.target.value.split('\n'))} rows={3} placeholder="One outcome per line" className={`${inputClass} resize-none`} /></Field>
          <p className="mt-3 text-[11px] text-foreground-400"><AppIcon className="ri-lightbulb-flash-line mr-1 text-amber-500"></AppIcon>Hover the spine between parts to insert exactly where you want.</p>
        </Section>
      </div>
    </div>
  );
}

function ReadinessDial({ value }: { value: number }) {
  const ready = value >= 100;
  return (
    <div className="flex items-center gap-2.5">
      <div className="relative w-11 h-11">
        <svg viewBox="0 0 36 36" className="w-11 h-11 -rotate-90">
          <circle cx="18" cy="18" r="15.5" fill="none" strokeWidth="4" className="stroke-background-200" />
          <circle cx="18" cy="18" r="15.5" fill="none" strokeWidth="4" strokeLinecap="round" className={ready ? 'stroke-emerald-500' : 'stroke-primary-500'} strokeDasharray={`${(value / 100) * 97.4} 97.4`} />
        </svg>
        <span className="absolute inset-0 grid place-items-center text-[11px] font-black tabular-nums text-foreground-800">{value}%</span>
      </div>
      <span className={`text-[11px] font-bold ${ready ? 'text-emerald-600' : 'text-foreground-500'}`}>{ready ? 'Ready' : 'In progress'}</span>
    </div>
  );
}

function BigStat({ value, label, icon, accent = 'text-foreground-900' }: { value: string; label: string; icon: string; accent?: string }) {
  return (
    <div className="coach-metric-card min-w-0">
      <AppIcon className={`${icon} text-foreground-300`}></AppIcon>
      <p className={`mt-1 truncate font-heading text-[18px] sm:text-[22px] leading-none font-black tabular-nums ${accent}`}>{value}</p>
      <p className="mt-1 truncate text-[10px] font-bold uppercase tracking-[0.12em] text-foreground-400">{label}</p>
    </div>
  );
}

function AssureChip({ icon, value, label }: { icon: string; value: number; label: string }) {
  const on = value > 0;
  return (
    <div className={`min-w-0 rounded-xl border px-3 py-2 ${on ? 'border-primary-200 bg-primary-50/60' : 'border-background-200 bg-background-50'}`}>
      <div className="flex items-center gap-1.5">
        <AppIcon className={`${icon} ${on ? 'text-primary-600' : 'text-foreground-300'}`}></AppIcon>
        <span className="font-heading text-[16px] font-black tabular-nums text-foreground-900">{value}</span>
      </div>
      <p className="mt-0.5 truncate text-[10px] font-semibold text-foreground-400">{label}</p>
    </div>
  );
}

function SaveStatus({ dirty, saving, isNew }: { dirty: boolean; saving: boolean; isNew: boolean }) {
  if (saving) return <span className="inline-flex items-center gap-1.5 text-primary-600 font-semibold"><AppIcon className="ri-loader-4-line animate-spin" />Saving…</span>;
  if (dirty) return <span className="inline-flex items-center gap-1.5 text-amber-600 font-semibold"><span className="w-1.5 h-1.5 rounded-full bg-amber-500 animate-pulse" />{isNew ? 'Not created yet' : 'Unsaved changes'}</span>;
  return <span className="inline-flex items-center gap-1.5 text-emerald-600 font-semibold"><AppIcon className="ri-checkbox-circle-fill" />All changes saved</span>;
}

// The week's fixed scope (programme + module), resolved once in the editor.
// Threaded to component bodies that need it — today the quiz body, to match
// importable quizzes and stamp newly-created ones.
export interface ComponentBodyProps {
  component: ModuleComponent;
  selfStudyOnly?: boolean;
  onChange: (patch: Partial<ModuleComponent>) => void;
  setSetting: (key: string, value: ComponentSettingValue) => void;
  groupOptions: GroupOption[];
  rulePoints?: number;
  weekScope: WeekScope;
  // The parent week's own calendar date (only set for a real module week, never
  // a reusable template) -- lets a live session default to when its week
  // actually runs instead of asking the date to be typed in again.
  weekSessionDate?: string;
  // The parent week's group-creation start time, from the module's session plan.
  // Lets a live session's start time default to when the group actually meets
  // instead of reading blank until someone types it in.
  weekSessionTime?: string;
  // Injected file uploader so the same bodies work in both the week builder
  // (posts to week-components/) and the module builder (module-scoped upload).
  uploadResource?: WeekComponentUploader;
  videoTemplateId?: string;
  // The module this component is authored in (module builder only). A live
  // session saved without its own Teams series reads its recording from the
  // module's saved sessions, the same list Sessions & Recordings shows.
  moduleId?: string;
  // The module's weeks (and other modules) for the live-session/recording
  // link: linking or unlinking edits the recording wherever it sits, and a
  // live session can add one. A surface that does not pass it cannot link.
  recordingLinks?: RecordingLinkContext;
}

const CanonicalFreeCourseContext = createContext(false);

export function ComponentEditor({ component, displayWeek, onChange, onBack, onSelectComponent, groupOptions, rulePoints, weekScope, weekSessionDate, weekSessionTime, uploadResource, moduleId, recordingLinks, videoTemplateId, selfStudyOnly = false, canonicalFreeCourse = false, quizEditor }: { component: ModuleComponent; displayWeek?: SessionTitleWeek; onChange: (patch: Partial<ModuleComponent>) => void; onBack: () => void; onSelectComponent?: (id: string) => void; groupOptions: GroupOption[]; rulePoints?: number; weekScope: WeekScope; weekSessionDate?: string; weekSessionTime?: string; uploadResource?: WeekComponentUploader; moduleId?: string; recordingLinks?: RecordingLinkContext; videoTemplateId?: string; selfStudyOnly?: boolean; canonicalFreeCourse?: boolean; quizEditor?: ReactNode }) {
  const editorRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    editor.focus({ preventScroll: true });
    editor.scrollIntoView?.({ block: 'start', behavior: 'smooth' });
  }, [component.id]);
  const definition = getComponentDefinition(component.type);
  const tone = toneFor(component.type);
  const issues = validateWeekComponent(component).filter(issue => !canonicalFreeCourse || !issue.path.endsWith('.reflectionQuestion'));
  const setSetting = (key: string, value: ComponentSettingValue) => onChange({
    settings: component.type === 'live-session' && key === 'liveSessionUrl'
      ? manualLiveSessionLinkSettings(component.settings, String(value))
      : { ...component.settings, [key]: value },
  });
  const bodyProps: ComponentBodyProps = { component, onChange, setSetting, groupOptions, rulePoints, weekScope, weekSessionDate, weekSessionTime, uploadResource, moduleId, recordingLinks, videoTemplateId, selfStudyOnly };
  const sessionWeek = recordingLinks?.weeks.find(week => week.components.some(item => item.id === component.id));
  const sessionGroup = sessionWeek && authoredSessionGroups(sessionWeek.components, recordingLinks?.moduleId)
    .find(group => group.recordings.length > 0 && (group.primary.id === component.id || group.recordings.some(item => item.id === component.id)));
  const sessionComponent = sessionGroup?.primary || component;

  return (
    <CanonicalFreeCourseContext.Provider value={canonicalFreeCourse}>
    <div ref={editorRef} tabIndex={-1} role="region" aria-label="Component editor" className="scroll-mt-6 rounded-2xl border border-background-200 bg-background-50 overflow-hidden">
      <div className={`flex items-center gap-3 px-5 py-4 border-b ${tone.border} ${tone.soft}`}>
        <button onClick={onBack} title="Back to week overview" className="grid place-items-center w-8 h-8 shrink-0 rounded-lg text-foreground-500 hover:bg-background-50 hover:text-foreground-900 transition-smooth"><AppIcon className="ri-arrow-left-line"></AppIcon></button>
        <span className={`grid place-items-center w-11 h-11 rounded-xl text-white ${tone.marker}`}><AppIcon className={`${definition.icon} text-xl`}></AppIcon></span>
        <div className="flex-1 min-w-0">
          <p className={`text-[10px] font-bold uppercase tracking-[0.12em] ${tone.text}`}>{definition.group}</p>
          <p onMouseEnter={showFullTextWhenTruncated} className="text-[16px] font-heading font-black text-foreground-950 leading-tight truncate">{componentSessionTitle(sessionComponent, displayWeek, sessionComponent.title || weekTypeLabel(sessionComponent.type))}</p>
        </div>
        <span className={`shrink-0 inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[10px] font-bold ${issues.length ? 'bg-amber-100 text-amber-700' : 'bg-emerald-100 text-emerald-700'}`}>
          <AppIcon className={issues.length ? 'ri-error-warning-fill' : 'ri-checkbox-circle-fill'}></AppIcon>{issues.length ? `${issues.length} to fix` : 'Valid'}
        </span>
      </div>

      {sessionGroup && onSelectComponent && (
        <nav aria-label="Session sections" className="flex flex-wrap gap-2 border-b border-background-200 px-5 py-3">
          {[sessionGroup.primary, ...sessionGroup.recordings].map(item => (
            <button key={item.id} type="button" aria-pressed={component.id === item.id} onClick={() => onSelectComponent(item.id)}
              className={`min-h-10 rounded-lg border px-3 py-2 text-[12px] font-semibold ${component.id === item.id ? 'border-primary-300 bg-primary-50 text-primary-800' : 'border-background-200 text-foreground-600 hover:bg-background-100'}`}>
              {item.type === 'live-session' ? 'Live session' : sessionGroup.recordings.length === 1 ? 'Recording settings' : item.title || 'Recording settings'}
            </button>
          ))}
        </nav>
      )}
      <div className="divide-y divide-background-200">
        {component.type === 'live-session' ? <LiveSessionBody {...bodyProps} />
          : component.type === 'video' ? <VideoBody {...bodyProps} />
          : component.type === 'reading' ? <ReadingBody {...bodyProps} />
          : component.type === 'podcast' ? <PodcastBody {...bodyProps} />
          : component.type === 'powerpoint' ? <PowerPointBody {...bodyProps} />
          : component.type === 'quiz' ? quizEditor ?? <QuizBody {...bodyProps} />
          : component.type === 'assignment' ? <AssignmentBody {...bodyProps} />
          : component.type === 'recording-placeholder' ? <SessionRecordingBody {...bodyProps} />
          : <GenericComponentBody {...bodyProps} />}

        {/* Group assignment applies to every component type — scoped to the
            week's programme + module (resolved in the editor). */}
        {!canonicalFreeCourse && <AssignedGroupsSection component={component} onChange={onChange} groupOptions={groupOptions} programmeId={weekScope.programmeId} groupName={weekScope.groupName} />}

        {issues.length > 0 && (
          <Section title="To fix before publish">
            <ul className="rounded-xl border border-amber-200 bg-amber-50 p-3 space-y-1">
              {issues.map(issue => <li key={issue.path} className="text-[11px] text-amber-700 flex gap-1.5"><AppIcon className="ri-error-warning-line mt-0.5 shrink-0"></AppIcon>{issue.message}</li>)}
            </ul>
          </Section>
        )}
      </div>
    </div>
    </CanonicalFreeCourseContext.Provider>
  );
}

// Generic body — used by types that don't yet have a bespoke editor.
function GenericComponentBody({ component, onChange, setSetting, rulePoints }: ComponentBodyProps) {
  const settingEntries = Object.entries(component.settings);
  return (
    <>
      <Section title="Basics">
        <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_repeat(2,minmax(0,1fr))]">
          <Field editField="title" label="Title"><input value={component.title} onChange={e => onChange({ title: e.target.value })} className={inputClass} /></Field>
          <Field editField="expectedOtjh" label="Expected OTJH"><OtjhHoursMinutesInput value={component.expectedOtjh} onChange={value => onChange({ expectedOtjh: value })} /></Field>
          <Field label="Points"><input type="number" min="0" value={component.points} disabled readOnly title="Points are set by the Engagement points rule for this component type and can't be edited here." className={`${inputClass} tabular-nums cursor-not-allowed opacity-70`} /></Field>
        </div>
        <p className="mt-2 text-[11px] text-foreground-400"><AppIcon className="ri-flashlight-line mr-1 text-amber-500"></AppIcon>{typeof rulePoints === 'number' ? `Fixed by the Engagement points rule for ${weekTypeLabel(component.type)} (${rulePoints} pts).` : 'Points are fixed by the Engagement points rules — not editable here.'}</p>
        <Field editField="description" label="Description" className="mt-4"><textarea value={component.description} onChange={e => onChange({ description: e.target.value })} rows={2} className={`${inputClass} resize-none`} /></Field>
      </Section>

      <Section title="Requirements" hint="What completing this part demands">
        <div className="flex flex-wrap gap-2">
          <Toggle editField="reflectionRequired" label="Reflection" checked={component.reflectionRequired} onChange={value => onChange({ reflectionRequired: value })} />
          <Toggle editField="workplaceEvidenceRequired" label="Workplace evidence" checked={component.workplaceEvidenceRequired} onChange={value => onChange({ workplaceEvidenceRequired: value })} />
          <Toggle editField="tutorValidationRequired" label="Tutor validation" checked={component.tutorValidationRequired} onChange={value => onChange({ tutorValidationRequired: value })} />
          <CoachValidationToggle component={component} onChange={onChange} />
        </div>
        {component.reflectionRequired && (
          <Field editField="reflectionQuestion" label="Reflection question" className="mt-4"><textarea value={component.reflectionQuestion} onChange={e => onChange({ reflectionQuestion: e.target.value })} rows={2} placeholder={`What should the learner reflect on after this ${weekTypeLabel(component.type).toLowerCase()}?`} className={`${inputClass} resize-none`} /></Field>
        )}
      </Section>

      <Section title={`${weekTypeLabel(component.type)} settings`} hint={`${settingEntries.length} fields`}>
        <div className="grid gap-x-5 gap-y-4 sm:grid-cols-2 xl:grid-cols-3">
          {settingEntries.map(([key, value]) => <SettingField key={key} settingKey={key} value={value} onChange={next => setSetting(key, next)} />)}
        </div>
      </Section>

    </>
  );
}

// A module's programme, cohort or group as a filter key: its id, or its name
// when the module carries no id for that level.
function placementKey(module: LinkableModule | undefined, level: 'programme' | 'cohort' | 'group'): string {
  if (!module) return '';
  return String(module[`${level}Id`] || module[level] || '');
}

// The distinct programmes, cohorts or groups among these modules, by name.
function placementOptions(modules: LinkableModule[], level: 'programme' | 'cohort' | 'group'): [string, string][] {
  const options = new Map<string, string>();
  modules.forEach(module => {
    const key = placementKey(module, level);
    if (key && !options.has(key)) options.set(key, module[level] || key);
  });
  return [...options.entries()].sort((a, b) => a[1].localeCompare(b[1]));
}

// Session recording editor. Linked, it has no recording of its own to set: it
// plays its live session's Teams recording, on that session's date. The
// session may be in any week of this module or in another group's module.
// Unlinked, it is a recording like any other and needs its own link.
function SessionRecordingBody({ component, onChange, setSetting, rulePoints, weekSessionDate, moduleId, recordingLinks }: ComponentBodyProps) {
  const ownModuleId = recordingLinks?.moduleId || '';
  const target = recordingLinkTarget(component, ownModuleId);
  const otherModules = recordingLinks?.otherModules || [];
  const canLinkElsewhere = Boolean(recordingLinks?.loadModuleWeeks && otherModules.length);
  const [scope, setScope] = useState<'this' | 'other'>(target?.moduleId ? 'other' : 'this');
  const [pickedModuleId, setPickedModuleId] = useState(target?.moduleId || '');
  // Programme → cohort → group narrow the module list. They start on the
  // linked module's own placement; changing one clears the ones below it, and
  // drops a picked module it no longer covers (the link itself is untouched).
  const pickedPlacement = otherModules.find(item => item.id === pickedModuleId);
  const [filters, setFilters] = useState(() => ({
    programme: placementKey(pickedPlacement, 'programme'),
    cohort: placementKey(pickedPlacement, 'cohort'),
    group: placementKey(pickedPlacement, 'group'),
  }));
  const inProgramme = otherModules.filter(item => !filters.programme || placementKey(item, 'programme') === filters.programme);
  const inCohort = inProgramme.filter(item => !filters.cohort || placementKey(item, 'cohort') === filters.cohort);
  const filteredModules = inCohort.filter(item => !filters.group || placementKey(item, 'group') === filters.group);
  const setFilter = (level: 'programme' | 'cohort' | 'group', value: string) => {
    const next = level === 'programme' ? { programme: value, cohort: '', group: '' }
      : level === 'cohort' ? { ...filters, cohort: value, group: '' }
        : { ...filters, group: value };
    setFilters(next);
    const still = otherModules.some(item => item.id === pickedModuleId
      && (!next.programme || placementKey(item, 'programme') === next.programme)
      && (!next.cohort || placementKey(item, 'cohort') === next.cohort)
      && (!next.group || placementKey(item, 'group') === next.group));
    if (!still) setPickedModuleId('');
  };
  const [otherWeeks, setOtherWeeks] = useState<{ moduleId: string; status: 'loading' | 'ready' | 'error'; weeks: RecordingLinkWeek[]; message?: string } | null>(null);

  useEffect(() => {
    const loader = recordingLinks?.loadModuleWeeks;
    if (scope !== 'other' || !pickedModuleId || !loader) return undefined;
    let cancelled = false;
    setOtherWeeks({ moduleId: pickedModuleId, status: 'loading', weeks: [] });
    loader(pickedModuleId)
      .then(weeks => { if (!cancelled) setOtherWeeks({ moduleId: pickedModuleId, status: 'ready', weeks }); })
      .catch((error: unknown) => {
        if (!cancelled) setOtherWeeks({ moduleId: pickedModuleId, status: 'error', weeks: [], message: error instanceof Error ? error.message : 'That module could not be loaded.' });
      });
    return () => { cancelled = true; };
  }, [scope, pickedModuleId, recordingLinks?.loadModuleWeeks]);

  const ownSessions = liveSessionsByWeek(recordingLinks?.weeks || []);
  const otherSessions = otherWeeks?.moduleId === pickedModuleId ? liveSessionsByWeek(otherWeeks.weeks) : [];
  const linked = target
    ? (target.moduleId ? otherSessions : ownSessions).find(item => item.liveSession.id === target.componentId) || null
    : null;
  const brokenLink = Boolean(target && !linked && (!target.moduleId || otherWeeks?.status === 'ready'));
  // `weekSessionDate` is the date of the week this recording sits in, so it
  // only stands in for an undated session that sits in that same week.
  const sessionWeekDate = linked && !target?.moduleId && linked.week.components.some(item => item.id === component.id) ? weekSessionDate : undefined;
  const liveDate = linked ? String(linked.liveSession.settings.sessionDate || sessionWeekDate || '') : '';
  const linkedModuleLabel = target?.moduleId ? (otherModules.find(item => item.id === target.moduleId)?.label || 'another module') : '';
  const sessionOption = ({ week, liveSession }: { week: RecordingLinkWeek; liveSession: ModuleComponent }) => (
    <option key={liveSession.id} value={liveSession.id}>
      {week.label} · {liveSession.title || 'Live session'}{liveSession.settings.sessionDate ? ` · ${formatDateLabel(String(liveSession.settings.sessionDate))}` : ''}
    </option>
  );

  return (
    <>
      <Section title="Recording details">
        <Field editField="title" label="Title"><input value={component.title} onChange={e => onChange({ title: e.target.value })} className={inputClass} /></Field>
        <Field editField="description" label="Description" className="mt-4"><textarea value={component.description} onChange={e => onChange({ description: e.target.value })} rows={2} placeholder="What learners will watch…" className={`${inputClass} resize-none`} /></Field>
      </Section>

      <Section title="Linked live session" hint={target ? (linked ? 'Linked' : 'Link needs attention') : 'Not linked'}>
        {!recordingLinks ? (
          <p className="text-[12px] text-foreground-500">Open this recording from its module or week to link it to a live session.</p>
        ) : (
          <>
            {canLinkElsewhere && (
              <div role="radiogroup" aria-label="Where the live session is" className="mb-3 inline-flex rounded-lg border border-background-200 p-0.5">
                {([['this', 'This module'], ['other', 'Another module']] as const).map(([value, label]) => (
                  <button key={value} type="button" role="radio" aria-checked={scope === value} onClick={() => setScope(value)}
                    className={`h-7 rounded-md px-3 text-[11px] font-semibold ${scope === value ? 'bg-primary-500 text-white' : 'text-foreground-600 hover:bg-background-100'}`}>
                    {label}
                  </button>
                ))}
              </div>
            )}
            {scope === 'this' ? (
              <Field label="Live session in this module">
                <select
                  value={target && !target.moduleId ? target.componentId : ''}
                  onChange={e => recordingLinks.setLink(component.id, e.target.value, '')}
                  className={inputClass}
                >
                  <option value="">Not linked</option>
                  {ownSessions.map(sessionOption)}
                </select>
              </Field>
            ) : (
              <>
              <div className="mb-4 grid gap-4 sm:grid-cols-3">
                <Field label="Programme">
                  <select value={filters.programme} onChange={e => setFilter('programme', e.target.value)} className={inputClass}>
                    <option value="">All programmes</option>
                    {placementOptions(otherModules, 'programme').map(([key, name]) => <option key={key} value={key}>{name}</option>)}
                  </select>
                </Field>
                <Field label="Cohort">
                  <select value={filters.cohort} onChange={e => setFilter('cohort', e.target.value)} className={inputClass}>
                    <option value="">All cohorts</option>
                    {placementOptions(inProgramme, 'cohort').map(([key, name]) => <option key={key} value={key}>{name}</option>)}
                  </select>
                </Field>
                <Field label="Group">
                  <select value={filters.group} onChange={e => setFilter('group', e.target.value)} className={inputClass}>
                    <option value="">All groups</option>
                    {placementOptions(inCohort, 'group').map(([key, name]) => <option key={key} value={key}>{name}</option>)}
                  </select>
                </Field>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Module">
                  <select value={pickedModuleId} onChange={e => setPickedModuleId(e.target.value)} className={inputClass}>
                    <option value="">{filteredModules.length ? 'Choose a module…' : 'No modules match these filters'}</option>
                    {filteredModules.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
                  </select>
                </Field>
                <Field label="Live session in that module">
                  {<LoadingControl loading={(otherWeeks?.status === 'loading')}><select
                    value={target?.moduleId && target.moduleId === pickedModuleId ? target.componentId : ''}
                    disabled={!pickedModuleId || otherWeeks?.status !== 'ready'}
                    onChange={e => recordingLinks.setLink(component.id, e.target.value, e.target.value ? pickedModuleId : '')}
                    className={inputClass}
                  >
                    <option value="">{otherWeeks?.status === 'loading' ? 'Loading sessions…' : 'Not linked'}</option>
                    {otherSessions.map(sessionOption)}
                  </select></LoadingControl>}
                </Field>
              </div>
              </>
            )}
            {otherWeeks?.status === 'error' && <p className="mt-2 text-[11px] text-red-700">{otherWeeks.message}</p>}
            {scope === 'other' && otherWeeks?.status === 'ready' && otherSessions.length === 0 && (
              <p className="mt-2 text-[11px] text-foreground-500">That module has no live sessions to link to.</p>
            )}
            {brokenLink && (
              <p className="mt-2 text-[11px] text-amber-700">The live session this recording was linked to no longer exists, so it plays nothing. Choose a session above, or set it to Not linked and add a recording link.</p>
            )}
            {target?.moduleId && (
              <p className="mt-2 text-[11px] text-purple-700">Linked to a session in {linkedModuleLabel}. Learners on this module can watch that session’s recording and transcript only — they can’t join that meeting, and watching does not count as their attendance.</p>
            )}
            <p className="mt-2 text-[11px] text-foreground-500">
              {linked
                ? `Plays “${linked.liveSession.title || 'the live session'}”’s Teams recording and takes its date${liveDate ? ` (${formatDateLabel(liveDate)})` : ', which it does not have yet'}. ${target?.moduleId ? 'That session is in another module, so moving this recording never moves it; they stay linked.' : 'Moving either one to another week moves both, whichever weeks they are in now.'}`
                : 'Not linked: this recording needs its own recording link below, and it moves between weeks on its own.'}
            </p>
          </>
        )}
      </Section>

      <Section title="Recording">
        {linked ? (
          <LiveSessionResults liveSession={linked.liveSession} weekSessionDate={sessionWeekDate} moduleId={target?.moduleId || moduleId} />
        ) : (
          <Field editField="settings.recordingUrl" label="Recording link"><input value={String(component.settings.recordingUrl ?? '')} onChange={e => setSetting('recordingUrl', e.target.value)} placeholder="https://…" className={inputClass} /></Field>
        )}
      </Section>

      <Section title="Effort & reward">
        <div className="grid gap-4 sm:grid-cols-2 max-w-md">
          <Field editField="expectedOtjh" label="Expected OTJH hours"><OtjhHoursMinutesInput value={component.expectedOtjh} onChange={value => onChange({ expectedOtjh: value })} /></Field>
          <Field label="Points"><input type="number" min="0" value={component.points} disabled readOnly title="Points are set by the Engagement points rule for this component type and can't be edited here." className={`${inputClass} tabular-nums cursor-not-allowed opacity-70`} /></Field>
        </div>
        <p className="mt-2 text-[11px] text-foreground-400"><AppIcon className="ri-flashlight-line mr-1 text-amber-500"></AppIcon>{typeof rulePoints === 'number' ? `Fixed by the Engagement points rule for ${weekTypeLabel(component.type)} (${rulePoints} pts).` : 'Points are fixed by the Engagement points rules — not editable here.'}</p>
      </Section>

      <Section title="Assurance">
        <div className="flex flex-wrap gap-2">
          <Toggle editField="reflectionRequired" label="Reflection required" checked={component.reflectionRequired} onChange={value => onChange({ reflectionRequired: value })} />
          <Toggle editField="tutorValidationRequired" label="Tutor validation" checked={component.tutorValidationRequired} onChange={value => onChange({ tutorValidationRequired: value })} />
          <CoachValidationToggle component={component} onChange={onChange} />
        </div>
        {component.reflectionRequired && (
          <Field editField="reflectionQuestion" label="Reflection question" className="mt-4"><textarea value={component.reflectionQuestion} onChange={e => onChange({ reflectionQuestion: e.target.value })} rows={2} placeholder="What should the learner reflect on after watching?" className={`${inputClass} resize-none`} /></Field>
        )}
      </Section>
    </>
  );
}

// The saved recording, transcript and attendance of one live session, read
// the way its own editor always has. A linked session recording shows the same
// panel for the session it is linked to.
function LiveSessionResults({ liveSession, weekSessionDate, moduleId }: { liveSession: ModuleComponent; weekSessionDate?: string; moduleId?: string }) {
  const s = (key: string) => String(liveSession.settings[key] ?? '');
  const sessionDate = s('sessionDate') || weekSessionDate || '';
  const hasMeeting = Boolean(s('liveSessionUrl') || s('teamsMeetingUrl'));
  if (['unverified', 'missing', 'ambiguous'].includes(s('teamsCalendarBinding'))) {
    return <p className="rounded-xl border border-background-200 bg-background-50/60 p-4 text-[12px] text-foreground-500">
      This join link has not been matched to its original calendar. Use Replace Teams links, then Existing Teams series, to connect its recording and attendance.
    </p>;
  }
  // A live session delivered by its own additional meeting reads that
  // meeting's results (a single event, so always session 1); every other live
  // session reads its occurrence of the module's calendar.
  const additionalLiveSessionId = s('extraTeamsMeetingUrl') ? s('extraTeamsLiveSessionId') : '';
  const teamsLiveSessionId = additionalLiveSessionId || s('teamsLiveSessionId');
  if (teamsLiveSessionId) {
    return (
      <LiveSessionArtifactsPanel
        moduleId={moduleId}
        session={{
          liveSessionId: teamsLiveSessionId,
          title: liveSession.title,
          dateIso: (additionalLiveSessionId && s('extraTeamsStartDateTimeUtc')) || s('sessionDateTimeUtc') || s('teamsStartDateTimeUtc') || sessionDate,
          date: sessionDate,
          actualStart: '',
          artifactsSyncedAt: '',
        }}
        sessionNumber={additionalLiveSessionId ? 1 : Number(s('teamsSessionNumber')) || undefined}
        occurrenceId={additionalLiveSessionId ? undefined : s('teamsOccurrenceId') || undefined}
      />
    );
  }
  if (moduleId && hasMeeting) {
    return (
      <ModuleLiveSessionResults
        moduleId={moduleId}
        date={sessionDate}
        unmatched={sessionDate
          ? 'No saved Teams session for this module is held on this session’s date yet. Its recording and attendance will appear here once Teams has them.'
          : 'This session has no date, so its saved Teams session can’t be found. Set a session date to see its recording and attendance.'}
      />
    );
  }
  return (
    <p className="rounded-xl border border-background-200 bg-background-50/60 p-4 text-[12px] text-foreground-500">
      {hasMeeting
        ? 'This session’s Teams link was entered by hand, so it isn’t connected to a Teams calendar session. Its recording and attendance will appear here once the session is linked to its module’s Teams meeting.'
        : 'No Teams meeting is linked to this session yet. Its recording and attendance will appear here once one is.'}
    </p>
  );
}

// The live session's side of the link: the recordings in this module that
// play it (any week), with Unlink on each; this week's unlinked recordings
// with Link; and Add when it has none. A recording in another week or module
// is linked from that recording's own editor.
function LinkedRecordingsSection({ component, recordingLinks }: Pick<ComponentBodyProps, 'component' | 'recordingLinks'>) {
  if (!recordingLinks) return null;
  const linked = recordingLinks.weeks.flatMap(week => linkedRecordingsOf(week.components, component, recordingLinks.moduleId)
    .map(recording => ({ week, recording })));
  const thisWeek = recordingLinks.weeks.find(week => week.components.some(item => item.id === component.id));
  const unlinked = (thisWeek?.components || []).filter(item => isSessionRecording(item) && !recordingLinkTarget(item, recordingLinks.moduleId));
  return (
    <Section title="Session recording" hint={linked.length ? 'Linked: plays this session’s recording' : 'Not linked'}>
      {linked.length === 0 && (
        <p className="text-[12px] text-foreground-500">No session recording in this module is linked to this live session.</p>
      )}
      <ul className="mt-2 space-y-2">
        {linked.map(({ week, recording }) => (
          <li key={recording.id} className="flex items-center justify-between gap-3 rounded-xl border border-purple-200 bg-purple-50/60 px-3 py-2">
            <span className="flex min-w-0 items-center gap-2 text-[12px] font-semibold text-purple-800">
              <AppIcon className="ri-link-m shrink-0"></AppIcon>
              <span className="truncate">{recording.title || 'Session Recording'}{week.id !== thisWeek?.id && <span className="font-normal text-purple-600"> · {week.label}</span>}</span>
            </span>
            <button type="button" onClick={() => recordingLinks.setLink(recording.id, '', '')} className="inline-flex h-7 shrink-0 items-center gap-1 rounded-lg border border-purple-200 bg-background-50 px-2 text-[11px] font-semibold text-purple-700 hover:bg-purple-100">
              <AppIcon className="ri-link-unlink-m"></AppIcon>Unlink
            </button>
          </li>
        ))}
        {unlinked.map(recording => (
          <li key={recording.id} className="flex items-center justify-between gap-3 rounded-xl border border-background-200 bg-background-50 px-3 py-2">
            <span className="flex min-w-0 items-center gap-2 text-[12px] font-semibold text-foreground-600">
              <AppIcon className="ri-link-unlink-m shrink-0"></AppIcon>
              <span className="truncate">{recording.title || 'Session Recording'} <span className="font-normal text-foreground-400">· not linked</span></span>
            </span>
            <button type="button" onClick={() => recordingLinks.setLink(recording.id, component.id, '')} className="inline-flex h-7 shrink-0 items-center gap-1 rounded-lg border border-background-200 px-2 text-[11px] font-semibold text-foreground-700 hover:bg-background-100">
              <AppIcon className="ri-link-m"></AppIcon>Link to this session
            </button>
          </li>
        ))}
      </ul>
      {recordingLinks.addLinkedRecording && linked.length === 0 && unlinked.length === 0 && (
        <button type="button" onClick={() => recordingLinks.addLinkedRecording?.(component)} className="mt-2 inline-flex h-8 items-center gap-1.5 rounded-lg border border-purple-200 bg-purple-50 px-3 text-[11px] font-semibold text-purple-700 hover:bg-purple-100">
          <AppIcon className="ri-add-line"></AppIcon>Add a linked session recording
        </button>
      )}
      <p className="mt-2 text-[11px] text-foreground-400">To link a recording in another week or module, open that recording and choose this session.</p>
    </Section>
  );
}

// Bespoke Live Teams Session editor. (Group assignment is rendered once for
// every component type by ComponentEditor, so it isn't repeated here.)
function LiveSessionBody({ component, onChange, setSetting, rulePoints, weekSessionDate, weekSessionTime, moduleId, recordingLinks, selfStudyOnly }: ComponentBodyProps) {
  const s = (key: string) => String(component.settings[key] ?? '');
  // An explicit edit always wins; otherwise default to the date/time the week is
  // actually scheduled on (the group-creation clock), so the fields read
  // correctly before anyone types into them rather than sitting blank until
  // someone repeats what the session plan already worked out.
  const sessionDate = s('sessionDate') || weekSessionDate || '';
  const sessionTime = s('sessionTime') || String(weekSessionTime || '').slice(0, 5) || '';
  const hasMeeting = Boolean(s('teamsLiveSessionId') || s('extraTeamsLiveSessionId')) && s('teamsCalendarBinding') !== 'unverified';

  return (
    <>
      <Section title="Session details">
        <Field editField="title" label="Title"><input value={component.title} onChange={e => onChange({ title: e.target.value })} className={inputClass} /></Field>
        <Field editField="description" label="Description" className="mt-4"><textarea value={component.description} onChange={e => onChange({ description: e.target.value })} rows={2} placeholder="What this session is about…" className={`${inputClass} resize-none`} /></Field>

        {selfStudyOnly ? (
          <div className="mt-4">
            <Field label="Existing Microsoft Teams link"><input value={s('liveSessionUrl') || s('teamsMeetingUrl')} readOnly className={inputClass} /></Field>
            <p className="mt-2 text-xs text-foreground-500">This existing live activity is retained. Meeting changes are unavailable in a free course.</p>
          </div>
        ) : hasMeeting ? (
          // Meeting created: the join link is read-only (copy/open only).
          <LiveSessionScheduleEditor
            component={component}
          />
        ) : (
          <div className="mt-4">
            <Field label="Microsoft Teams link"><input value={s('liveSessionUrl')} onChange={e => setSetting('liveSessionUrl', e.target.value)} placeholder="https://teams.microsoft.com/…" className={inputClass} /></Field>
          </div>
        )}

        <Field editField="settings.sessionPurpose" label="Session outline" className="mt-4"><textarea value={s('sessionPurpose')} onChange={e => setSetting('sessionPurpose', e.target.value)} rows={3} placeholder="A short summary of what this session covers…" className={`${inputClass} resize-none`} /></Field>
      </Section>

      {/* Read this component's saved results through the same archive-backed
          panel used by the module workspace and learner preview. The section
          always shows, so a missing link reads as a reason, not an absence. */}
      <Section title="Recording & attendance">
        <LiveSessionResults liveSession={component} weekSessionDate={weekSessionDate} moduleId={moduleId} />
      </Section>

      <LinkedRecordingsSection component={component} recordingLinks={recordingLinks} />

      <Section title="Effort & reward">
        <div className="grid gap-4 sm:grid-cols-2 max-w-md">
          <Field editField="expectedOtjh" label="Expected OTJH hours"><OtjhHoursMinutesInput value={component.expectedOtjh} onChange={value => onChange({ expectedOtjh: value })} /></Field>
          <Field label="Points"><input type="number" min="0" value={component.points} disabled readOnly title="Points are set by the Engagement points rule for this component type and can't be edited here." className={`${inputClass} tabular-nums cursor-not-allowed opacity-70`} /></Field>
        </div>
        <p className="mt-2 text-[11px] text-foreground-400"><AppIcon className="ri-flashlight-line mr-1 text-amber-500"></AppIcon>{typeof rulePoints === 'number' ? `Fixed by the "Attendance" points rule for live sessions (${rulePoints} pts).` : 'Points are fixed by the Engagement points rules — not editable here.'}</p>
      </Section>

      <Section title="Assurance">
        <div className="flex flex-wrap gap-2">
          <Toggle editField="reflectionRequired" label="Reflection required" checked={component.reflectionRequired} onChange={value => onChange({ reflectionRequired: value })} />
          <Toggle editField="tutorValidationRequired" label="Tutor validation" checked={component.tutorValidationRequired} onChange={value => onChange({ tutorValidationRequired: value })} />
          <CoachValidationToggle component={component} onChange={onChange} />
        </div>
        {component.reflectionRequired && (
          <Field editField="reflectionQuestion" label="Reflection question" className="mt-4"><textarea value={component.reflectionQuestion} onChange={e => onChange({ reflectionQuestion: e.target.value })} rows={2} placeholder="What should the learner reflect on after this session?" className={`${inputClass} resize-none`} /></Field>
        )}
      </Section>

      <Section title="Publishing">
        <div className="grid gap-4 max-w-md">
          <Field editField="settings.version" label="Version"><input value={s('version') || '0.1'} onChange={e => setSetting('version', e.target.value)} placeholder="0.1" className={inputClass} /></Field>
        </div>
      </Section>

    </>
  );
}

// Bespoke Video editor — mirrors the Live Teams Session layout (details →
// effort & reward → assurance → publishing → KSBs), swapping the session
// details for a source-type-driven video field, matching the Module
// Builder's video authoring fields (source type, URL/embed, duration,
// required progress, component content).
function VideoBody({ component, onChange, setSetting, rulePoints, moduleId, videoTemplateId }: ComponentBodyProps) {
  const canonicalFreeCourse = useContext(CanonicalFreeCourseContext);
  const freeCourseId = useContext(FreeCourseVideoScopeContext);
  const s = (key: string) => String(component.settings[key] ?? '');
  const sourceType = normaliseVideoSourceType(s('sourceType') || s('provider'));
  const updateSourceType = (value: string) => onChange({
    settings: { ...component.settings, sourceType: value, provider: providerForVideoSourceType(value) },
  });

  return (
    <>
      <Section title="Video details">
        {(!canonicalFreeCourse || freeCourseId) && <CurriculumVideoUpload key={`${freeCourseId || moduleId || videoTemplateId}:${component.id}`} targetKind={canonicalFreeCourse ? 'free_course' : moduleId ? 'module' : 'template'} targetId={canonicalFreeCourse ? freeCourseId : moduleId || videoTemplateId} componentId={component.id} title={component.title} deferUpload={canonicalFreeCourse}
          source={s('videoUrl') || s('embedCode')}
          onUploaded={settings => onChange({ settings: { ...component.settings, ...settings } })} />}
        <Field editField="title" label="Title"><input value={component.title} onChange={e => onChange({ title: e.target.value })} className={inputClass} /></Field>
        <Field editField="description" label="Description" className="mt-4"><textarea value={component.description} onChange={e => onChange({ description: e.target.value })} rows={2} placeholder="What this video is about…" className={`${inputClass} resize-none`} /></Field>

        <div className="mt-4 grid gap-4 sm:grid-cols-[220px_minmax(0,1fr)]">
          <Field label="Source type">
            <select value={sourceType} onChange={e => updateSourceType(e.target.value)} className={inputClass}>
              {MEDIA_SOURCE_TYPES.map(type => <option key={type} value={type}>{type}</option>)}
            </select>
          </Field>
          {sourceType === 'Embed' ? (
            <Field editField="settings.embedCode" label="Embed iframe content"><textarea value={s('embedCode')} onChange={e => setSetting('embedCode', e.target.value)} rows={4} className={`${inputClass} resize-none`} /></Field>
          ) : (
            <Field editField="settings.videoUrl" label={sourceType === 'HTML (MP4)' ? 'MP4 file URL' : 'Video URL'}><input value={s('videoUrl')} onChange={e => setSetting('videoUrl', e.target.value)} placeholder="https://…" className={inputClass} /></Field>
          )}
        </div>

        <div className="mt-4 grid gap-4 sm:grid-cols-2 max-w-md">
          <Field label="Component duration (minutes)"><input type="number" min="0" value={Number(component.settings.durationMinutes) || 0} onChange={e => setSetting('durationMinutes', Number(e.target.value) || 0)} className={`${inputClass} tabular-nums`} /></Field>
          <Field editField="settings.requiredProgressPercentage" label="Required progress (%)"><input type="number" min="0" max="100" value={Number(component.settings.requiredProgressPercentage) || 0} onChange={e => setSetting('requiredProgressPercentage', Number(e.target.value) || 0)} className={`${inputClass} tabular-nums`} /></Field>
        </div>
        {/* The same editor as the Module Builder writes this key with: its
            content is HTML, which a plain textarea showed as raw tags. */}
        <div className="mt-4"><RichTextDraft editField="settings.lessonContent" label="Component content" value={s('lessonContent')} onChange={value => setSetting('lessonContent', value)} rows={6} /></div>
      </Section>

      <Section title="Effort & reward">
        <div className="grid gap-4 sm:grid-cols-2 max-w-md">
          <Field editField="expectedOtjh" label="Expected OTJH hours"><OtjhHoursMinutesInput value={component.expectedOtjh} onChange={value => onChange({ expectedOtjh: value })} /></Field>
          <Field label="Points"><input type="number" min="0" value={component.points} disabled readOnly title="Points are set by the Engagement points rule for this component type and can't be edited here." className={`${inputClass} tabular-nums cursor-not-allowed opacity-70`} /></Field>
        </div>
        <p className="mt-2 text-[11px] text-foreground-400"><AppIcon className="ri-flashlight-line mr-1 text-amber-500"></AppIcon>{typeof rulePoints === 'number' ? `Fixed by the Engagement points rule for videos (${rulePoints} pts).` : 'Points are fixed by the Engagement points rules — not editable here.'}</p>
      </Section>

      <Section title="Assurance">
        <div className="flex flex-wrap gap-2">
          <Toggle editField="reflectionRequired" label="Reflection required" checked={component.reflectionRequired} onChange={value => onChange({ reflectionRequired: value })} />
          <Toggle editField="tutorValidationRequired" label="Tutor validation" checked={component.tutorValidationRequired} onChange={value => onChange({ tutorValidationRequired: value })} />
          <CoachValidationToggle component={component} onChange={onChange} />
        </div>
        {component.reflectionRequired && (
          <Field editField="reflectionQuestion" label="Reflection question" className="mt-4"><textarea value={component.reflectionQuestion} onChange={e => onChange({ reflectionQuestion: e.target.value })} rows={2} placeholder="What should the learner reflect on after this video?" className={`${inputClass} resize-none`} /></Field>
        )}
      </Section>

      <Section title="Publishing">
        <div className="grid gap-4 max-w-md">
          <Field editField="settings.version" label="Version"><input value={s('version') || '0.1'} onChange={e => setSetting('version', e.target.value)} placeholder="0.1" className={inputClass} /></Field>
        </div>
      </Section>

    </>
  );
}

const READING_UPLOAD_ACCEPT = '.txt,.doc,.docx,.pdf,.rtf,.odt,text/plain,application/pdf,application/msword,application/vnd.openxmlformats-officedocument.wordprocessingml.document,application/rtf,application/vnd.oasis.opendocument.text';
const PODCAST_UPLOAD_ACCEPT = '.mp3,.ogg,.oga,.wav,.m4a,.aac,.webm,audio/*';
const POWERPOINT_UPLOAD_ACCEPT = '.ppt,.pptx,.pps,.ppsx,.pdf,application/vnd.ms-powerpoint,application/vnd.openxmlformats-officedocument.presentationml.presentation,application/pdf';

/**
 * The legacy single-file keys, kept in step with the list's first entry.
 *
 * `componentFiles` is the whole ordered set, but the learner API, the Excel
 * export, the Module Builder's own readers and every component authored before
 * the list existed all look at these four keys. They must therefore always
 * describe `files[0]` -- a component whose first file changed but whose
 * `uploadedFileUrl` did not would serve the learner a different document than
 * the one the author put first.
 */
function componentFileSettings(files: ComponentFile[]) {
  const first = files[0];
  return {
    componentFiles: serialiseComponentFiles(files),
    uploadedFileName: first?.fileName || '',
    uploadedFileUrl: first?.url || '',
    uploadedFileSize: first?.size || 0,
    uploadedFileContentType: first?.contentType || '',
    uploadSource: first ? 'Device upload' : '',
  };
}

// Bespoke Reading Material editor — the source has just two shapes: written
// text (a plain content field, matching the Module Builder's text editor
// intent) or an uploaded document (Word/PDF/text/RTF/OpenDocument), each with
// its own field beneath the toggle.
function ReadingBody({ component, onChange, setSetting, rulePoints, uploadResource, recordingLinks, moduleId }: ComponentBodyProps) {
  const s = (key: string) => String(component.settings[key] ?? '');
  const sourceMode = ['File', 'LMS resource'].includes(s('readingSource')) ? 'File' : 'Text';
  // The stored list when one exists, otherwise the single file this component
  // has always carried: a reading authored before multi-file support keeps it
  // in `resourceUrl`, and nothing re-saves a component on its own.
  const readingFileList = useMemo(() => componentFileList(
    component.settings.componentFiles,
    legacyComponentFile(
      component.settings.uploadedFileUrl || component.settings.resourceUrl,
      component.settings.uploadedFileName,
      component.settings.uploadedFileSize,
      component.settings.uploadedFileContentType,
    ),
  ), [component.settings]);
  const [writtenPreviewOpen, setWrittenPreviewOpen] = useState(false);
  // Stable innerHTML object: React 19 re-applies innerHTML on every new identity,
  // so an inline literal would restart preview videos on each keystroke anywhere
  // in the form. Only sanitised while the preview is open.
  const readingContent = s('readingContent');
  const writtenPreviewHtml = useMemo(
    () => (writtenPreviewOpen ? { __html: DOMPurify.sanitize(normalizeAuthoredPreviewHtml(readingContent)) } : undefined),
    [writtenPreviewOpen, readingContent],
  );

  return (
    <>
      <Section title="Reading details">
        <Field editField="title" label="Title"><input value={component.title} onChange={e => onChange({ title: e.target.value })} className={inputClass} /></Field>
        <Field editField="description" label="Description" className="mt-4"><textarea value={component.description} onChange={e => onChange({ description: e.target.value })} rows={2} placeholder="What this reading covers…" className={`${inputClass} resize-none`} /></Field>

        <div className="mt-4">
          <span className="block text-[11px] font-semibold text-foreground-500 mb-1.5">Source</span>
          <div className="inline-flex items-center gap-0.5 rounded-full bg-background-100 p-1">
            {(['Text', 'File'] as const).map(mode => (
              <button key={mode} type="button" onClick={() => setSetting('readingSource', mode)} className={`px-4 py-1.5 rounded-full text-[11px] font-bold transition-smooth ${sourceMode === mode ? 'bg-background-50 text-foreground-900 shadow-sm' : 'text-foreground-500 hover:text-foreground-800'}`}>
                {mode === 'Text' ? 'Written text' : 'Uploaded file'}
              </button>
            ))}
          </div>
        </div>

        {sourceMode === 'Text' ? (
          <div className="mt-4">
            <RichTextDraft editField="settings.readingContent" label="Component content" value={s('readingContent')} onChange={value => setSetting('readingContent', value)} rows={14} htmlOnly />
            <div className="mt-3 flex justify-end">
              <button type="button" disabled={!s('readingContent').trim()} onClick={() => setWrittenPreviewOpen(current => !current)} className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-3 text-[11px] font-bold text-primary-700 hover:bg-primary-100 disabled:cursor-not-allowed disabled:opacity-50" aria-expanded={writtenPreviewOpen}>
                <AppIcon className={writtenPreviewOpen ? 'ri-eye-off-line' : 'ri-eye-line'} />
                {writtenPreviewOpen ? 'Hide preview' : 'Preview content'}
              </button>
            </div>
            {writtenPreviewOpen && s('readingContent').trim() && (
              <div className="mt-3 overflow-hidden rounded-xl border border-background-200 bg-white">
                <div className="flex items-center gap-2 border-b border-background-200 bg-background-100/60 px-3 py-2 text-[11px] font-bold text-foreground-700"><AppIcon className="ri-eye-line text-primary-600" />Learner preview</div>
                <div className="rich-text-surface max-h-[520px] overflow-auto p-5 text-sm leading-relaxed text-foreground-800" dangerouslySetInnerHTML={writtenPreviewHtml} />
              </div>
            )}
          </div>
        ) : (
          <div className="mt-4">
            <span className="block text-[11px] font-semibold text-foreground-500 mb-1.5">File</span>
            <WeekComponentFileUpload
              componentId={component.id}
              componentType="reading"
              onUpload={uploadResource}
              moduleLibrary={recordingLinks ? { weeks: recordingLinks.weeks, label: recordingLinks.moduleId ? 'module' : 'template', moduleId: recordingLinks.moduleId ? moduleId || '' : '' } : undefined}
              accept={READING_UPLOAD_ACCEPT}
              files={readingFileList}
              onFilesChange={files => onChange({
                settings: {
                  ...component.settings,
                  readingSource: 'File',
                  resourceUrl: files[0]?.url || '',
                  ...componentFileSettings(files),
                },
              })}
            />
            <p className="mt-2 text-[11px] text-foreground-400">Accepted formats: Word (.doc, .docx), PDF, plain text (.txt), RTF, OpenDocument (.odt).</p>
          </div>
        )}
      </Section>

      <Section title="Effort & reward">
        <div className="grid gap-4 sm:grid-cols-2 max-w-md">
          <Field editField="expectedOtjh" label="Expected OTJH hours"><OtjhHoursMinutesInput value={component.expectedOtjh} onChange={value => onChange({ expectedOtjh: value })} /></Field>
          <Field label="Points"><input type="number" min="0" value={component.points} disabled readOnly title="Points are set by the Engagement points rule for this component type and can't be edited here." className={`${inputClass} tabular-nums cursor-not-allowed opacity-70`} /></Field>
        </div>
        <p className="mt-2 text-[11px] text-foreground-400"><AppIcon className="ri-flashlight-line mr-1 text-amber-500"></AppIcon>{typeof rulePoints === 'number' ? `Fixed by the Engagement points rule for reading materials (${rulePoints} pts).` : 'Points are fixed by the Engagement points rules — not editable here.'}</p>
      </Section>

      <Section title="Assurance">
        <div className="flex flex-wrap gap-2">
          <Toggle editField="reflectionRequired" label="Reflection required" checked={component.reflectionRequired} onChange={value => onChange({ reflectionRequired: value })} />
          <Toggle editField="tutorValidationRequired" label="Tutor validation" checked={component.tutorValidationRequired} onChange={value => onChange({ tutorValidationRequired: value })} />
          <CoachValidationToggle component={component} onChange={onChange} />
        </div>
        {component.reflectionRequired && (
          <Field editField="reflectionQuestion" label="Reflection question" className="mt-4"><textarea value={component.reflectionQuestion} onChange={e => onChange({ reflectionQuestion: e.target.value })} rows={2} placeholder="What should the learner reflect on after this reading?" className={`${inputClass} resize-none`} /></Field>
        )}
      </Section>

      <Section title="Publishing">
        <div className="grid gap-4 max-w-md">
          <Field editField="settings.version" label="Version"><input value={s('version') || '0.1'} onChange={e => setSetting('version', e.target.value)} placeholder="0.1" className={inputClass} /></Field>
        </div>
      </Section>

    </>
  );
}

const PODCAST_SOURCE_TYPES_WEEK = ['Audio File', 'External Link', 'Embed'] as const;

// Bespoke Podcast editor — three source shapes: an uploaded audio file, an
// external link, or an embed snippet (Apple Podcasts / SoundCloud / Deezer /
// Spotify) — each with its own field beneath the selector. A component
// authored while Shortcode still existed keeps whatever `podcastShortcode` it
// has in storage — this editor no longer shows or writes it.
function PodcastBody({ component, onChange, setSetting, rulePoints, uploadResource }: ComponentBodyProps) {
  const s = (key: string) => String(component.settings[key] ?? '');
  const rawSourceType = s('podcastSource');
  // Stable identity so typing in other fields does not re-apply innerHTML and
  // reload the embedded player iframe (React 19 compares by reference).
  const podcastEmbedCode = s('podcastEmbedCode');
  const podcastEmbedHtml = useMemo(() => ({ __html: podcastEmbedCode }), [podcastEmbedCode]);
  // Same fallback as reading, against the key a podcast keeps its audio in.
  const podcastFileList = useMemo(() => componentFileList(
    component.settings.componentFiles,
    legacyComponentFile(
      component.settings.uploadedFileUrl || component.settings.podcastUrl,
      component.settings.uploadedFileName,
      component.settings.uploadedFileSize,
      component.settings.uploadedFileContentType,
    ),
  ), [component.settings]);
  const sourceType = rawSourceType === 'Device upload'
    ? 'Audio File'
    : rawSourceType === 'External URL'
      ? 'External Link'
      : (PODCAST_SOURCE_TYPES_WEEK as readonly string[]).includes(rawSourceType)
        ? rawSourceType
        : 'Audio File';

  return (
    <>
      <Section title="Podcast details">
        <Field editField="title" label="Title"><input value={component.title} onChange={e => onChange({ title: e.target.value })} className={inputClass} /></Field>
        <Field editField="description" label="Description" className="mt-4"><textarea value={component.description} onChange={e => onChange({ description: e.target.value })} rows={2} placeholder="What this podcast is about…" className={`${inputClass} resize-none`} /></Field>

        <Field editField="settings.podcastSource" label="Source type" className="mt-4">
          <select value={sourceType} onChange={e => setSetting('podcastSource', e.target.value)} className={inputClass}>
            {PODCAST_SOURCE_TYPES_WEEK.map(type => <option key={type} value={type}>{type}</option>)}
          </select>
        </Field>

        {sourceType === 'Audio File' ? (
          <div className="mt-4">
            <WeekComponentFileUpload
              componentId={component.id}
              componentType="podcast"
              onUpload={uploadResource}
              accept={PODCAST_UPLOAD_ACCEPT}
              files={podcastFileList}
              onFilesChange={files => onChange({
                settings: {
                  ...component.settings,
                  podcastSource: 'Audio File',
                  podcastUrl: files[0]?.url || '',
                  ...componentFileSettings(files),
                },
              })}
            />
            <p className="mt-2 text-[11px] text-foreground-400">Accepted formats: MP3, OGG, WAV (plus M4A, AAC, WEBM).</p>
          </div>
        ) : sourceType === 'External Link' ? (
          <Field editField="settings.podcastUrl" label="Podcast URL" className="mt-4"><input value={s('podcastUrl')} onChange={e => setSetting('podcastUrl', e.target.value)} placeholder="https://…" className={inputClass} /></Field>
        ) : (
          <div className="mt-4">
            <Field editField="settings.podcastEmbedCode" label="Embed code"><textarea value={s('podcastEmbedCode')} onChange={e => setSetting('podcastEmbedCode', e.target.value)} rows={4} placeholder="Paste the Apple Podcasts / SoundCloud / Deezer / Spotify embed snippet…" className={`${inputClass} resize-none`} /></Field>
            {s('podcastEmbedCode') && (
              <div className="mt-3">
                <span className="block text-[11px] font-semibold text-foreground-500 mb-1.5">Preview</span>
                <div className="rich-text-surface rounded-lg border border-background-200 bg-background-50 p-3" dangerouslySetInnerHTML={podcastEmbedHtml} />
              </div>
            )}
          </div>
        )}
      </Section>

      <Section title="Listening settings">
        <div className="grid gap-4 sm:grid-cols-2 max-w-md">
          <Field label="Duration (minutes)"><input type="number" min="0" value={Number(component.settings.durationMinutes) || 0} onChange={e => setSetting('durationMinutes', Number(e.target.value) || 0)} className={`${inputClass} tabular-nums`} /></Field>
          <Field editField="settings.requiredProgressPercentage" label="Required progress (%)"><input type="number" min="0" max="100" value={Number(component.settings.requiredProgressPercentage) || 0} onChange={e => setSetting('requiredProgressPercentage', Number(e.target.value) || 0)} className={`${inputClass} tabular-nums`} /></Field>
        </div>
      </Section>

      <Section title="Effort & reward">
        <div className="grid gap-4 sm:grid-cols-2 max-w-md">
          <DurationFields editField="expectedOtjh" value={component.expectedOtjh} onChange={value => onChange({ expectedOtjh: value })} />
          <Field label="Points"><input type="number" min="0" value={component.points} disabled readOnly title="Points are set by the Engagement points rule for this component type and can't be edited here." className={`${inputClass} tabular-nums cursor-not-allowed opacity-70`} /></Field>
        </div>
        <p className="mt-2 text-[11px] text-foreground-400"><AppIcon className="ri-flashlight-line mr-1 text-amber-500"></AppIcon>{typeof rulePoints === 'number' ? `Fixed by the Engagement points rule for podcasts (${rulePoints} pts).` : 'Points are fixed by the Engagement points rules — not editable here.'}</p>
      </Section>

      <Section title="Assurance">
        <div className="flex flex-wrap gap-2">
          <Toggle editField="reflectionRequired" label="Reflection required" checked={component.reflectionRequired} onChange={value => onChange({ reflectionRequired: value })} />
          <Toggle editField="tutorValidationRequired" label="Tutor validation" checked={component.tutorValidationRequired} onChange={value => onChange({ tutorValidationRequired: value })} />
          <CoachValidationToggle component={component} onChange={onChange} />
        </div>
        {component.reflectionRequired && (
          <Field editField="reflectionQuestion" label="Reflection question" className="mt-4"><textarea value={component.reflectionQuestion} onChange={e => onChange({ reflectionQuestion: e.target.value })} rows={2} placeholder="What should the learner reflect on after this podcast?" className={`${inputClass} resize-none`} /></Field>
        )}
      </Section>

      <Section title="Publishing">
        <div className="grid gap-4 max-w-md">
          <Field editField="settings.version" label="Version"><input value={s('version') || '0.1'} onChange={e => setSetting('version', e.target.value)} placeholder="0.1" className={inputClass} /></Field>
        </div>
      </Section>

    </>
  );
}

/** Preview of an uploaded deck, rendered by the same component the learner
 * page uses — an author sees exactly what the learner will. */
function UploadedDeckPreview({ url }: { url: string }) {
  const embed = resolveDocEmbed(url);
  if (embed.mode !== 'deck') {
    return (
      <p className="rounded-lg border border-background-200 bg-background-50 px-3 py-4 text-center text-[11px] text-foreground-500">
        {embed.mode === 'unavailable' ? embed.reason : 'This file is previewed for learners, but not here.'}
      </p>
    );
  }
  return (
    <SlideDeckViewer
      src={embed.src}
      title="Uploaded deck"
      fallback={reason => (
        <p className="rounded-lg border border-background-200 bg-background-50 px-3 py-4 text-center text-[11px] text-foreground-500">{reason}</p>
      )}
    />
  );
}

// Bespoke PowerPoint editor — an uploaded file only, previewed by the same
// in-house renderer the learner sees. Slicing is still a "slide range" hint
// field rather than a real range. A component authored while an external-link
// source still existed keeps whatever `presentationUrl` it has in storage —
// this editor no longer shows or writes it, but nothing here deletes it.
function PowerPointBody({ component, onChange, setSetting, rulePoints, uploadResource, recordingLinks, moduleId }: ComponentBodyProps) {
  const s = (key: string) => String(component.settings[key] ?? '');
  // Same fallback as reading. A deck's name lives in `fileName` when the upload
  // predates the shared `uploadedFileName` key.
  const deckFileList = useMemo(() => componentFileList(
    component.settings.componentFiles,
    legacyComponentFile(
      component.settings.uploadedFileUrl,
      component.settings.uploadedFileName || component.settings.fileName,
      component.settings.uploadedFileSize,
      component.settings.uploadedFileContentType,
    ),
  ), [component.settings]);

  return (
    <>
      <Section title="PowerPoint details">
        <Field editField="title" label="Title"><input value={component.title} onChange={e => onChange({ title: e.target.value })} className={inputClass} /></Field>
        <Field editField="description" label="Description" className="mt-4"><textarea value={component.description} onChange={e => onChange({ description: e.target.value })} rows={2} placeholder="What this presentation covers…" className={`${inputClass} resize-none`} /></Field>

        <div className="mt-4">
          <WeekComponentFileUpload
            componentId={component.id}
            componentType="powerpoint"
            onUpload={uploadResource}
            moduleLibrary={recordingLinks ? { weeks: recordingLinks.weeks, label: recordingLinks.moduleId ? 'module' : 'template', moduleId: recordingLinks.moduleId ? moduleId || '' : '' } : undefined}
            accept={POWERPOINT_UPLOAD_ACCEPT}
            files={deckFileList}
            onFilesChange={files => onChange({
              settings: { ...component.settings, fileName: files[0]?.fileName || '', ...componentFileSettings(files) },
            })}
          />
          <p className="mt-2 text-[11px] text-foreground-400">Accepted formats: PowerPoint (.ppt, .pptx, .pps, .ppsx) or PDF. The preview below is what a learner sees.</p>
        </div>

        <Field editField="settings.speakerNotes" label="Speaker notes" className="mt-4"><textarea value={s('speakerNotes')} onChange={e => setSetting('speakerNotes', e.target.value)} rows={3} placeholder="Notes for whoever presents or reviews this deck…" className={`${inputClass} resize-none`} /></Field>
        <div className="mt-3">
          <Toggle editField="settings.downloadAllowed" label="Download allowed" checked={component.settings.downloadAllowed !== false} onChange={value => setSetting('downloadAllowed', value)} />
        </div>
      </Section>

      <Section title="Effort & reward">
        <div className="grid gap-4 sm:grid-cols-2 max-w-md">
          <Field editField="expectedOtjh" label="Expected OTJH hours"><OtjhHoursMinutesInput value={component.expectedOtjh} onChange={value => onChange({ expectedOtjh: value })} /></Field>
          <Field label="Points"><input type="number" min="0" value={component.points} disabled readOnly title="Points are set by the Engagement points rule for this component type and can't be edited here." className={`${inputClass} tabular-nums cursor-not-allowed opacity-70`} /></Field>
        </div>
        <p className="mt-2 text-[11px] text-foreground-400"><AppIcon className="ri-time-line mr-1 text-primary-500"></AppIcon>2 hours is the starting estimate for a PowerPoint component. It is not calculated from the uploaded file or slide count; adjust it to the learner's expected off-the-job learning time.</p>
        <p className="mt-2 text-[11px] text-foreground-400"><AppIcon className="ri-flashlight-line mr-1 text-amber-500"></AppIcon>{typeof rulePoints === 'number' ? `Fixed by the Engagement points rule for PowerPoint decks (${rulePoints} pts).` : 'Points are fixed by the Engagement points rules — not editable here.'}</p>
      </Section>

      <Section title="Assurance">
        <div className="flex flex-wrap gap-2">
          <Toggle editField="reflectionRequired" label="Reflection required" checked={component.reflectionRequired} onChange={value => onChange({ reflectionRequired: value })} />
          <Toggle editField="tutorValidationRequired" label="Tutor validation" checked={component.tutorValidationRequired} onChange={value => onChange({ tutorValidationRequired: value })} />
          <CoachValidationToggle component={component} onChange={onChange} />
        </div>
        {component.reflectionRequired && (
          <Field editField="reflectionQuestion" label="Reflection question" className="mt-4"><textarea value={component.reflectionQuestion} onChange={e => onChange({ reflectionQuestion: e.target.value })} rows={2} placeholder="What should the learner reflect on after this presentation?" className={`${inputClass} resize-none`} /></Field>
        )}
      </Section>

      <Section title="Publishing">
        <div className="grid gap-4 max-w-md">
          <Field editField="settings.version" label="Version"><input value={s('version') || '0.1'} onChange={e => setSetting('version', e.target.value)} placeholder="0.1" className={inputClass} /></Field>
        </div>
      </Section>

    </>
  );
}

// Bespoke Quiz editor. A week's quiz is a real Quiz Workspace record: the
// author either imports an existing quiz (matched to the week's programme +
// module — group is irrelevant, a week is reused across groups and quizzes
// carry no group) or creates a new draft here, which is saved straight into
// the workspace via quiz_api. Question authoring happens in the workspace's
// full editor, opened in a new tab so week-builder edits aren't lost.
interface LinkedQuizPreview {
  quiz: { id: string | number; title: string; programme?: string; packageType?: string };
  questions: Array<{
    id: string | number;
    text: string;
    questionType: string;
    explanation?: string;
    answers?: Array<{ id: string | number; text: string }>;
  }>;
}

function QuizBody({ component, onChange, setSetting, rulePoints, weekScope }: ComponentBodyProps) {
  const s = (key: string) => String(component.settings[key] ?? '');
  const linkedQuizId = s('linkedQuizId');

  const [quizzes, setQuizzes] = useState<WorkspaceQuizSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [editorOpen, setEditorOpen] = useState(false);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [togglingCheckpoint, setTogglingCheckpoint] = useState(false);
  const [studentPreview, setStudentPreview] = useState<LinkedQuizPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState('');

  const quizLoadGeneration = useRef(0);
  const loadQuizzes = useCallback(async (signal?: AbortSignal) => {
    const generation = ++quizLoadGeneration.current;
    setLoading(true);
    setLoadError('');
    try {
      const rows = await fetchWorkspaceQuizzes(signal, { refresh: !signal });
      if (!signal?.aborted && generation === quizLoadGeneration.current) setQuizzes(rows);
    } catch (err) {
      if (!signal?.aborted && generation === quizLoadGeneration.current) setLoadError(err instanceof Error ? err.message : 'Unable to load quizzes.');
    } finally {
      if (!signal?.aborted && generation === quizLoadGeneration.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    loadQuizzes(controller.signal);
    return () => controller.abort();
  }, [loadQuizzes]);

  const norm = (value?: string | number | null) => String(value ?? '').trim().toLowerCase();
  const matchingQuizzes = useMemo(() => filterQuizzesForScope(quizzes, weekScope), [quizzes, weekScope]);

  const linkedQuiz = quizzes.find(quiz => String(quiz.id) === linkedQuizId) || null;
  const linkedQuestions = linkedQuiz ? Number(linkedQuiz.questions || 0) : Number(s('numberOfQuestions') || 0);
  const linkedTitle = linkedQuiz?.title || s('linkedActivity');
  // A checkpoint quiz is intentionally excluded from the workspace quiz list
  // (that list is assessmentType=quiz), so track the type from the linked quiz
  // when it's present and fall back to what we stored on the component.
  const linkedAssessmentType = norm(linkedQuiz?.assessmentType) || norm(s('quizAssessmentType')) || 'quiz';
  const isCheckpoint = linkedAssessmentType === 'checkpoint';

  const link = (quiz: WorkspaceQuizSummary | null) => {
    const patch: Partial<ModuleComponent> = {
      settings: {
        ...component.settings,
        linkedQuizId: quiz ? String(quiz.id) : '',
        linkedActivity: quiz?.title || '',
        quizProgramme: quiz?.programme || weekScope.programmeName || '',
        quizModule: quiz?.module || weekScope.moduleName || '',
        quizWeekId: quiz?.weekId || '',
        numberOfQuestions: Number(quiz?.questions || 0),
        passMarkPercentage: Number(quiz?.passingGrade || 0),
        quizDuration: Number(quiz?.duration || 0),
        quizStatus: quiz?.status || '',
        quizAssessmentType: quiz?.assessmentType || (quiz ? 'quiz' : ''),
      },
    };
    // Adopt the quiz's title only when the component hasn't been named yet.
    if (quiz && !component.title.trim()) patch.title = quiz.title;
    onChange(patch);
  };

  // Mark/unmark the linked quiz as a checkpoint assessment. This flips the
  // quiz's assessment type in quiz_api (PATCH), so it moves in/out of the
  // Checkpoints page's list — the quiz stays linked to this week either way.
  const toggleCheckpoint = async (checked: boolean) => {
    if (!linkedQuizId || togglingCheckpoint) return;
    const nextType = checked ? 'checkpoint' : 'quiz';
    setTogglingCheckpoint(true);
    try {
      const response = await fetch(`/quiz_api/quizzes/${linkedQuizId}/`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ assessmentType: nextType }),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => null);
        throw new Error(data?.error || 'Could not update the quiz.');
      }
      setSetting('quizAssessmentType', nextType);
      setQuizzes(prev => prev.map(quiz => (String(quiz.id) === linkedQuizId ? { ...quiz, assessmentType: nextType } : quiz)));
    } catch (err) {
      showCurriculumAlert({ title: 'Could not update checkpoint', text: err instanceof Error ? err.message : undefined, icon: 'error' });
    } finally {
      setTogglingCheckpoint(false);
    }
  };

  const closeEditor = () => { setEditorOpen(false); void loadQuizzes(); };

  const openStudentPreview = async () => {
    if (!linkedQuizId || previewLoading) return;
    setPreviewLoading(true);
    setPreviewError('');
    try {
      const response = await fetch(`/quiz_api/quizzes/${linkedQuizId}/preview/`);
      const data = await response.json().catch(() => null);
      if (!response.ok || !data) throw new Error(data?.error || 'Could not load quiz preview.');
      setStudentPreview(data as LinkedQuizPreview);
    } catch (err) {
      setPreviewError(err instanceof Error ? err.message : 'Could not load quiz preview.');
    } finally {
      setPreviewLoading(false);
    }
  };

  return (
    <>
      {editorOpen && linkedQuizId && (
        <div className="fixed inset-0 z-[60] overflow-y-auto bg-foreground-950/50 backdrop-blur-sm" onClick={closeEditor}>
          <div className="mx-auto my-6 w-full max-w-[1140px] overflow-hidden rounded-2xl bg-background-50 shadow-2xl" onClick={e => e.stopPropagation()}>
            {/* Local boundary: the route-level one would blank the whole page while
                this chunk downloads. */}
            <Suspense fallback={<div className="p-10 text-center text-[13px] text-foreground-400"><LoadingSkeleton label="Loading quiz editor…" variant="rows" /></div>}>
              <QuizEditorPanel quizId={linkedQuizId} onClose={closeEditor} onSaved={() => void loadQuizzes()} />
            </Suspense>
          </div>
        </div>
      )}

      {studentPreview && <LinkedQuizPreviewModal preview={studentPreview} onClose={() => setStudentPreview(null)} />}

      {wizardOpen && (
        <Suspense fallback={null}>
          <GuidedQuizUpload
            open={wizardOpen}
            onClose={() => setWizardOpen(false)}
            scope={{ programmeId: weekScope.programmeId, programmeName: weekScope.programmeName, moduleName: weekScope.moduleName }}
            onUploaded={quiz => {
              setQuizzes(prev => [quiz as WorkspaceQuizSummary, ...prev.filter(item => String(item.id) !== String(quiz.id))]);
              link(quiz as WorkspaceQuizSummary);
              void loadQuizzes();
            }}
          />
        </Suspense>
      )}

      <Section title="Quiz source">
        <Field editField="title" label="Title"><input value={component.title} onChange={e => onChange({ title: e.target.value })} placeholder="e.g. Week 1 knowledge check" className={inputClass} /></Field>

        {weekScope.courseType === 'paid' && (
          <p className="mt-2 text-[11px] text-foreground-400">
            <AppIcon className="ri-filter-3-line mr-1"></AppIcon>
            Matched to <strong className="text-foreground-600">{weekScope.programmeName || 'this programme'}</strong>
            {weekScope.moduleName ? <> · <strong className="text-foreground-600">{weekScope.moduleName}</strong></> : ''} — group isn't matched, since a week is reused across groups.
          </p>
        )}

        {linkedQuizId ? (
          <div className="mt-4 rounded-xl border border-primary-200 bg-primary-50/70 p-4">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-primary-600">Linked workspace quiz</p>
                <p className="mt-0.5 text-[15px] font-heading font-black text-foreground-950 truncate">{linkedTitle || 'Untitled quiz'}</p>
                <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-foreground-500">
                  <span className="tabular-nums"><strong className="text-foreground-800">{linkedQuestions}</strong> question{linkedQuestions === 1 ? '' : 's'}</span>
                  {isCheckpoint && <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 font-bold text-amber-700"><AppIcon className="ri-flag-2-line"></AppIcon>Checkpoint</span>}
                  {!linkedQuiz && !loading && !isCheckpoint && <span className="text-amber-600"><AppIcon className="ri-error-warning-line mr-0.5"></AppIcon>Not found in workspace</span>}
                </p>
              </div>
              <span className="grid place-items-center w-10 h-10 shrink-0 rounded-xl bg-primary-500 text-white"><AppIcon className="ri-questionnaire-line text-lg"></AppIcon></span>
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button type="button" onClick={() => void openStudentPreview()} disabled={previewLoading} className="inline-flex items-center gap-1.5 rounded-full border border-primary-200 bg-background-50 px-4 py-1.5 text-[12px] font-bold text-primary-700 hover:bg-primary-100 disabled:cursor-wait disabled:opacity-60 transition-smooth">
                <AppIcon className={previewLoading ? 'ri-loader-4-line animate-spin' : 'ri-eye-line'}></AppIcon>{previewLoading ? <LoadingSkeleton label="Loading preview..." variant="text" /> : 'Preview quiz'}
              </button>
              <button type="button" onClick={() => setEditorOpen(true)} className="primary-action inline-flex items-center gap-1.5 rounded-full bg-primary-600 px-4 py-1.5 text-[12px] font-bold text-background-50 hover:bg-primary-700 transition-smooth">
                <AppIcon className="ri-edit-2-line"></AppIcon>Edit questions
              </button>
              <button type="button" onClick={() => loadQuizzes()} className="inline-flex items-center gap-1.5 rounded-full border border-background-200 bg-background-50 px-3 py-1.5 text-[12px] font-semibold text-foreground-600 hover:bg-background-100 transition-smooth"><AppIcon className={loading ? 'ri-loader-4-line animate-spin' : 'ri-refresh-line'}></AppIcon>Refresh</button>
              <button type="button" onClick={() => link(null)} className="inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[12px] font-semibold text-foreground-500 hover:text-red-600 transition-smooth"><AppIcon className="ri-link-unlink"></AppIcon>Unlink</button>
            </div>
            {previewError && <p className="mt-2 rounded-lg border border-red-100 bg-red-50 px-3 py-2 text-[11px] font-semibold text-red-700">{previewError}</p>}
            <label className="mt-3 flex cursor-pointer select-none items-center gap-2">
              <input type="checkbox" checked={isCheckpoint} disabled={togglingCheckpoint} onChange={e => void toggleCheckpoint(e.target.checked)} className="h-4 w-4 rounded border-background-300 accent-primary-600 disabled:cursor-not-allowed" />
              <span className="text-[12px] font-semibold text-foreground-700">Mark as checkpoint assessment</span>
              {togglingCheckpoint && <AppIcon className="ri-loader-4-line animate-spin text-foreground-400"></AppIcon>}
            </label>
            <p className="mt-1 text-[11px] text-foreground-400">{isCheckpoint ? 'Listed on the Checkpoints assessment page. It stays linked to this week.' : 'Tick to also list this quiz on the Checkpoints assessment page. Edits still save to the Quiz Workspace.'}</p>
          </div>
        ) : (
          <div className="mt-4 space-y-3">
            <div>
              <span className="block text-[11px] font-semibold text-foreground-500 mb-1.5">Import an existing quiz</span>
              <div className="flex items-center gap-2">
                {<LoadingControl loading={(loading)}><select value="" onChange={e => { const quiz = quizzes.find(item => String(item.id) === e.target.value); if (quiz) link(quiz); }} className={inputClass} disabled={loading || !matchingQuizzes.length}>
                  <option value="">{loading ? 'Loading quizzes…' : matchingQuizzes.length ? 'Choose a quiz to import' : 'No matching quizzes'}</option>
                  {matchingQuizzes.map(quiz => <option key={quiz.id} value={quiz.id}>{quiz.title} · {Number(quiz.questions || 0)} q</option>)}
                </select></LoadingControl>}
                <button type="button" onClick={() => loadQuizzes()} title="Refresh" className="grid place-items-center w-9 h-9 shrink-0 rounded-lg border border-background-200 bg-background-50 text-foreground-500 hover:bg-background-100 transition-smooth"><AppIcon className={loading ? 'ri-loader-4-line animate-spin' : 'ri-refresh-line'}></AppIcon></button>
              </div>
              {!loading && !matchingQuizzes.length && <p className="mt-2 text-[11px] text-foreground-400">No workspace quizzes match this programme{weekScope.moduleName ? ' + module' : ''} yet — upload one below, or build it in the Quiz Workspace.</p>}
              {loadError && <p className="mt-2 text-[11px] text-red-600">{loadError}</p>}
            </div>

            <div className="flex items-center gap-3" aria-hidden="true">
              <span className="h-px flex-1 bg-background-200"></span>
              <span className="text-[10px] font-bold uppercase tracking-wider text-foreground-400">or</span>
              <span className="h-px flex-1 bg-background-200"></span>
            </div>

            <button type="button" onClick={() => setWizardOpen(true)} className="flex w-full items-center gap-3 rounded-xl border border-dashed border-primary-300 bg-primary-50/50 px-4 py-3 text-left transition-smooth hover:border-primary-400 hover:bg-primary-50">
              <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-primary-500 text-white"><AppIcon className="ri-upload-cloud-2-line"></AppIcon></span>
              <span className="min-w-0">
                <span className="block text-[13px] font-bold text-foreground-900">Upload a new quiz file</span>
                <span className="block text-[11px] text-foreground-500">CSV, Excel, XML or SCORM — guided, with structure checks. Links to this week automatically.</span>
              </span>
            </button>
          </div>
        )}
      </Section>

      <Section title="Effort & reward">
        <div className="grid gap-4 sm:grid-cols-2 max-w-md">
          <Field editField="expectedOtjh" label="Expected OTJH hours"><OtjhHoursMinutesInput value={component.expectedOtjh} onChange={value => onChange({ expectedOtjh: value })} /></Field>
          <Field label="Points"><input type="number" min="0" value={component.points} disabled readOnly title="Points are set by the Engagement points rule for this component type and can't be edited here." className={`${inputClass} tabular-nums cursor-not-allowed opacity-70`} /></Field>
        </div>
        <p className="mt-2 text-[11px] text-foreground-400"><AppIcon className="ri-flashlight-line mr-1 text-amber-500"></AppIcon>{typeof rulePoints === 'number' ? `Fixed by the Engagement points rule for a passed quiz (${rulePoints} pts).` : 'Points are fixed by the Engagement points rules — not editable here.'}</p>
      </Section>

      <Section title="Assurance">
        <div className="flex flex-wrap gap-2">
          <Toggle editField="reflectionRequired" label="Reflection required" checked={component.reflectionRequired} onChange={value => onChange({ reflectionRequired: value })} />
          <Toggle editField="tutorValidationRequired" label="Tutor validation" checked={component.tutorValidationRequired} onChange={value => onChange({ tutorValidationRequired: value })} />
          <CoachValidationToggle component={component} onChange={onChange} />
        </div>
        {component.reflectionRequired && (
          <Field editField="reflectionQuestion" label="Reflection question" className="mt-4"><textarea value={component.reflectionQuestion} onChange={e => onChange({ reflectionQuestion: e.target.value })} rows={2} placeholder="What should the learner reflect on after this quiz?" className={`${inputClass} resize-none`} /></Field>
        )}
      </Section>

    </>
  );
}

function LinkedQuizPreviewModal({ preview, onClose }: { preview: LinkedQuizPreview; onClose: () => void }) {
  const isScorm = String(preview.quiz.packageType || '').toLowerCase() === 'scorm';
  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center bg-foreground-950/50 p-4 backdrop-blur-sm" onClick={onClose}>
      <div className="flex max-h-[92vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-background-200 bg-white shadow-2xl" onClick={event => event.stopPropagation()}>
        <div className="flex items-start justify-between gap-4 border-b border-background-200 bg-background-50 px-5 py-4 sm:px-7">
          <div className="min-w-0">
            <p className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-[0.12em] text-primary-600"><AppIcon className="ri-eye-line" />Learner preview</p>
            <h3 className="mt-1 truncate text-xl font-heading font-black text-foreground-950">{preview.quiz.title || 'Untitled quiz'}</h3>
            <p className="mt-1 text-[12px] text-foreground-500">{isScorm ? 'SCORM package preview' : `${preview.questions.length} question${preview.questions.length === 1 ? '' : 's'}`}{preview.quiz.programme ? ` · ${preview.quiz.programme}` : ''}</p>
          </div>
          <button type="button" onClick={onClose} className="grid h-10 w-10 shrink-0 place-items-center rounded-xl border border-background-200 bg-white text-foreground-600 hover:bg-background-100" aria-label="Close quiz preview"><AppIcon className="ri-close-line text-lg" /></button>
        </div>
        {isScorm ? (
          <iframe title={`${preview.quiz.title} SCORM preview`} src={`/quiz_api/quizzes/${preview.quiz.id}/scorm/`} className="min-h-[620px] w-full flex-1 border-0" sandbox="allow-scripts allow-forms allow-same-origin" />
        ) : (
          <div className="flex-1 overflow-y-auto bg-background-100/60 p-4 sm:p-6">
            {!preview.questions.length ? (
              <div className="grid min-h-64 place-items-center text-center"><div><AppIcon className="ri-questionnaire-line text-3xl text-foreground-300" /><p className="mt-2 text-sm font-bold text-foreground-600">No saved questions yet</p></div></div>
            ) : (
              <div className="mx-auto max-w-4xl space-y-4">
                {preview.questions.map((question, index) => (
                  <article key={question.id} className="rounded-2xl border border-background-200 bg-white p-5 shadow-sm">
                    <div className="flex items-start gap-4">
                      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-xl border border-primary-100 bg-primary-50 text-sm font-bold text-primary-700">{index + 1}</span>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                          <p className="text-[14px] font-semibold leading-6 text-foreground-900">{question.text}</p>
                          <span className="w-fit shrink-0 rounded-md bg-background-200/70 px-2 py-1 text-[9px] font-bold uppercase text-foreground-600">{question.questionType.replaceAll('_', ' ')}</span>
                        </div>
                        {question.answers?.length ? (
                          <div className="mt-4 grid gap-2">
                            {question.answers.map(answer => <div key={answer.id} className="flex items-start gap-2 rounded-lg border border-background-200 bg-background-50 px-3 py-2 text-[12px] text-foreground-700"><span className="mt-0.5 h-3.5 w-3.5 shrink-0 rounded-full border-2 border-foreground-300" />{answer.text}</div>)}
                          </div>
                        ) : <p className="mt-3 text-[11px] text-foreground-400">The learner enters or arranges the answer for this question type.</p>}
                      </div>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

// Topics share the component's planned hours and existing marking policy.
function AssignmentBody({ component, onChange, setSetting, rulePoints, uploadResource }: ComponentBodyProps) {
  const s = (key: string) => String(component.settings[key] ?? '');

  return (
    <>
      <Section title="Assignment details">
        <Field editField="title" label="Title"><input value={component.title} onChange={e => onChange({ title: e.target.value })} className={inputClass} /></Field>
        <Field editField="settings.learnerTitle" label="Title shown to learners" className="mt-4"><input value={s('learnerTitle')} onChange={e => setSetting('learnerTitle', e.target.value)} placeholder="Leave blank to show the title above" className={inputClass} /></Field>
        <p className="mt-1 text-[11px] text-foreground-400">Use the name learners were given, for example the assignment named in their training plan.</p>
        <p className="mt-4 text-[11px] text-foreground-400">All assignments appear automatically in Monthly submission and use the 8-step submission.</p>
        <Field editField="description" label="Description" className="mt-4"><textarea value={component.description} onChange={e => onChange({ description: e.target.value })} rows={2} placeholder="What this assignment asks the learner to do…" className={`${inputClass} resize-none`} /></Field>

        <div className="mt-4">
          <AssignmentTopicsEditor value={component.settings.assignmentTopics}
            legacyQuestion={s('assignmentContent') || s('assignmentBrief')}
            legacyInstructions={s('submissionInstructions')}
            legacyResources={(s('assignmentFileUrl') || s('uploadedFileUrl')) ? [{ fileName: s('assignmentFileName') || s('uploadedFileName'), url: s('assignmentFileUrl') || s('uploadedFileUrl'), size: Number(component.settings.uploadedFileSize) || 0, contentType: s('uploadedFileContentType') }] : []}
            onChange={value => setSetting('assignmentTopics', value)}
            onUpload={async file => (await (uploadResource || uploadWeekComponentResource)(component.id, file, 'assignment', true)).file} />
        </div>
      </Section>

      <Section title="Effort & reward">
        <div className="grid gap-4 sm:grid-cols-2 max-w-md">
          <Field editField="expectedOtjh" label="Expected OTJH hours"><OtjhHoursMinutesInput value={component.expectedOtjh} onChange={value => onChange({ expectedOtjh: value })} /></Field>
          <Field label="Points"><input type="number" min="0" value={component.points} disabled readOnly title="Points are set by the Engagement points rule for this component type and can't be edited here." className={`${inputClass} tabular-nums cursor-not-allowed opacity-70`} /></Field>
        </div>
        <p className="mt-2 text-[11px] text-foreground-400"><AppIcon className="ri-flashlight-line mr-1 text-amber-500"></AppIcon>{typeof rulePoints === 'number' ? `Fixed by the Engagement points rule for assignments (${rulePoints} pts).` : 'Points are fixed by the Engagement points rules — not editable here.'}</p>
      </Section>

      <Section title="Assurance">
        <div className="flex flex-wrap gap-2">
          <Toggle editField="reflectionRequired" label="Reflection required" checked={component.reflectionRequired} onChange={value => onChange({ reflectionRequired: value })} />
          <Toggle editField="tutorValidationRequired" label="Tutor validation" checked={component.tutorValidationRequired} onChange={value => onChange({ tutorValidationRequired: value })} />
          <CoachValidationToggle component={component} onChange={onChange} />
        </div>
        {component.reflectionRequired && (
          <Field editField="reflectionQuestion" label="Reflection question" className="mt-4"><textarea value={component.reflectionQuestion} onChange={e => onChange({ reflectionQuestion: e.target.value })} rows={2} placeholder="What should the learner reflect on after this assignment?" className={`${inputClass} resize-none`} /></Field>
        )}
      </Section>

      <Section title="Publishing">
        <div className="grid gap-4 max-w-md">
          <Field editField="settings.version" label="Version"><input value={s('version') || '0.1'} onChange={e => setSetting('version', e.target.value)} placeholder="0.1" className={inputClass} /></Field>
        </div>
      </Section>

    </>
  );
}

/**
 * Every file attached to one component, in the order they were uploaded.
 *
 * A Reading Material, a slide deck or a podcast rarely is one file: a workbook
 * comes with its answer sheet, a deck with the handout. The list is the whole
 * truth — `files[0]` is the first upload and stays the one the legacy
 * single-file keys mirror, so nothing that reads a component the old way sees
 * a different first file than it did before.
 *
 * The author never types an index. Position is the order, shown as #1, #2, …
 * one above the zero-based array so the list reads the way a person counts.
 */
function WeekComponentFileUpload({ componentId, componentType, accept, files, onFilesChange, onUpload = uploadWeekComponentResource, moduleLibrary }: {
  componentId: string;
  componentType: 'reading' | 'podcast' | 'powerpoint' | 'assignment';
  accept: string;
  /** Ordered; index 0 is the first file uploaded. */
  files: ComponentFile[];
  onFilesChange: (files: ComponentFile[]) => void;
  onUpload?: WeekComponentUploader;
  /**
   * When given, files uploaded elsewhere can be reused here: those attached in
   * `weeks`, plus (with a `moduleId`) files stored for the module that no
   * component uses any more. A week template has no module folder of its own.
   */
  moduleLibrary?: { weeks: RecordingLinkWeek[]; label: 'module' | 'template'; moduleId: string };
}) {
  const [uploading, setUploading] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [error, setError] = useState('');
  const [failedFiles, setFailedFiles] = useState<File[]>([]);
  const inputId = useMemo(() => `week-component-upload-${Math.random().toString(36).slice(2)}`, []);
  // The upload loop reads the list it is appending to. Reading `files` straight
  // from props would make every file in a multi-file selection overwrite the
  // previous one, because the parent's re-render lands after the loop.
  const latest = useRef(files);
  latest.current = files;

  const handleFiles = async (chosen: File[]) => {
    if (!chosen.length) return;
    setUploading(true);
    setError('');
    setFailedFiles([]);
    const failed: File[] = [];
    let lastError = '';
    for (const file of chosen) {
      try {
        const result = await onUpload(componentId, file, componentType);
        // Appended one at a time rather than collected and written once: a
        // five-file upload that fails on the fourth keeps the three that
        // landed, instead of discarding them with the failure.
        const next = [...latest.current, result.file];
        latest.current = next;
        onFilesChange(next);
      } catch (err) {
        failed.push(file);
        lastError = err instanceof Error ? err.message : 'Unable to upload file.';
      }
    }
    if (failed.length) {
      setFailedFiles(failed);
      setError(failed.length === 1 ? lastError : `${failed.length} files could not be uploaded. ${lastError}`);
    }
    setUploading(false);
  };

  // Reuses the stored path; nothing is uploaded or copied.
  const attachExisting = (file: ComponentFile) => {
    if (latest.current.some(existing => existing.url === file.url)) return;
    const next = [...latest.current, file];
    latest.current = next;
    onFilesChange(next);
  };
  const moduleLabel = moduleLibrary?.label || 'module';
  const libraryWeeks = moduleLibrary?.weeks;
  const libraryModuleId = moduleLibrary?.moduleId || '';
  const attachedInModule = useMemo(() => (libraryWeeks ? moduleUploadedFiles(libraryWeeks) : []), [libraryWeeks]);
  const [stored, setStored] = useState<{ moduleId: string; status: 'loading' | 'ready' | 'error'; files: StoredModuleUpload[]; truncated: boolean }>({ moduleId: '', status: 'ready', files: [], truncated: false });
  // Fetched each time the list opens, so a file uploaded or removed since shows up.
  useEffect(() => {
    if (!pickerOpen || !libraryModuleId) return;
    const controller = new AbortController();
    setStored({ moduleId: libraryModuleId, status: 'loading', files: [], truncated: false });
    fetchModuleStoredUploads(libraryModuleId, controller.signal)
      .then(result => setStored({ moduleId: libraryModuleId, status: 'ready', ...result }))
      .catch(() => { if (!controller.signal.aborted) setStored({ moduleId: libraryModuleId, status: 'error', files: [], truncated: false }); });
    return () => controller.abort();
  }, [pickerOpen, libraryModuleId]);
  const storedFiles = stored.moduleId === libraryModuleId && stored.status === 'ready' ? stored.files : [];
  const reusable = withStoredUploads(attachedInModule, storedFiles, libraryWeeks || [])
    .filter(item => !files.some(existing => existing.url === item.file.url));

  const removeAt = (index: number) => {
    const next = latest.current.filter((_, position) => position !== index);
    latest.current = next;
    onFilesChange(next);
  };

  const moveTo = (index: number, target: number) => {
    if (target < 0 || target >= latest.current.length) return;
    const next = [...latest.current];
    const [moved] = next.splice(index, 1);
    next.splice(target, 0, moved);
    latest.current = next;
    onFilesChange(next);
  };

  return (
    <div className="rounded-xl border border-background-200 bg-background-50 p-3">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <p className="text-[12px] font-bold text-foreground-800">
            {files.length ? `${files.length} file${files.length === 1 ? '' : 's'} attached` : 'No file uploaded yet'}
          </p>
          <p className="mt-0.5 text-[11px] text-foreground-400">Learners see them in this order. Upload as many as the component needs.</p>
        </div>
        <div className="w-full shrink-0 sm:w-auto">
          <input
            id={inputId}
            type="file"
            accept={accept}
            multiple
            disabled={uploading}
            className="hidden"
            onChange={event => {
              const chosen = Array.from(event.target.files || []);
              // Reset first so re-picking the same file name fires change again.
              event.target.value = '';
              void handleFiles(chosen);
            }}
          />
          <label htmlFor={inputId} aria-disabled={uploading} className={`primary-action inline-flex h-9 w-full min-w-[124px] items-center justify-center gap-1.5 rounded-lg px-3 text-[11px] font-bold !text-white shadow-sm transition-smooth sm:w-auto ${uploading ? 'cursor-wait bg-foreground-300' : 'cursor-pointer bg-primary-600 hover:bg-primary-700'}`}>
            <AppIcon className={`${uploading ? 'ri-loader-4-line animate-spin' : 'ri-upload-cloud-2-line'} !text-white`}></AppIcon>
            {uploading ? 'Uploading…' : files.length ? 'Add more files' : 'Upload files'}
          </label>
        </div>
      </div>
      <p className="mt-2 flex items-center gap-1 text-[10px] font-medium text-foreground-400">
        <AppIcon className="ri-information-line shrink-0"></AppIcon>
        Maximum file size: {COMPONENT_UPLOAD_MAX_LABEL} each.
      </p>

      {moduleLibrary && (
        <div className="mt-2">
          <button type="button" disabled={uploading} onClick={() => setPickerOpen(open => !open)} aria-expanded={pickerOpen}
            className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-3 text-[11px] font-bold text-primary-700 hover:bg-primary-100 disabled:cursor-not-allowed disabled:opacity-50">
            <AppIcon className={pickerOpen ? 'ri-close-line' : 'ri-folder-open-line'}></AppIcon>
            {pickerOpen ? 'Close file list' : `Use a file already uploaded in this ${moduleLabel}`}
          </button>
          {pickerOpen && libraryModuleId && stored.status === 'loading' && (
            <p className="mt-2 text-[11px] text-foreground-400">Checking the files stored for this module…</p>
          )}
          {pickerOpen && libraryModuleId && stored.status === 'error' && (
            <p role="alert" className="mt-2 text-[11px] font-semibold text-red-700">The stored files for this module could not be loaded, so only files attached to components are listed. Close and reopen the list to retry.</p>
          )}
          {pickerOpen && stored.truncated && (
            <p className="mt-2 text-[11px] text-foreground-400">Showing the 500 most recent stored files.</p>
          )}
          {pickerOpen && !(libraryModuleId && stored.status === 'loading') && (
            reusable.length ? (
              <ul aria-label={`Files already uploaded in this ${moduleLabel}`} className="mt-2 max-h-72 space-y-1.5 overflow-auto rounded-lg border border-background-200 bg-white p-2">
                {reusable.map(item => (
                  <li key={item.file.url} className="flex flex-col gap-2 rounded-md px-2 py-1.5 hover:bg-background-100 sm:flex-row sm:items-center sm:justify-between">
                    <div className="min-w-0">
                      <p className="truncate text-[12px] font-bold text-foreground-800">
                        {item.file.fileName || 'Uploaded file'}
                        {item.file.size > 0 && <span className="ml-2 font-normal tabular-nums text-foreground-400">{formatFileSize(item.file.size)}</span>}
                      </p>
                      {item.source && <p className="truncate text-[10px] text-foreground-400">Used in {item.source}</p>}
                      {item.note && <p className="truncate text-[10px] text-amber-700">{item.note}</p>}
                    </div>
                    <button type="button" onClick={() => attachExisting(item.file)}
                      className="inline-flex h-7 shrink-0 items-center justify-center gap-1 rounded-md bg-primary-600 px-2.5 text-[11px] font-bold !text-white hover:bg-primary-700">
                      <AppIcon className="ri-add-line !text-white"></AppIcon> Use this file
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-2 text-[11px] text-foreground-400">No other files have been uploaded in this {moduleLabel} yet.</p>
            )
          )}
        </div>
      )}

      {files.length > 0 && (
        <ul className="mt-3 space-y-2">
          {files.map((file, index) => (
            <WeekComponentFileRow
              key={`${file.url}:${index}`}
              file={file}
              index={index}
              total={files.length}
              componentType={componentType}
              busy={uploading}
              onRemove={() => removeAt(index)}
              onMoveUp={() => moveTo(index, index - 1)}
              onMoveDown={() => moveTo(index, index + 1)}
            />
          ))}
        </ul>
      )}

      {error && (
        <div className="mt-2 flex flex-col gap-2 rounded-lg border border-red-100 bg-red-50 px-3 py-2 text-red-700 sm:flex-row sm:items-center sm:justify-between">
          <p className="flex min-w-0 items-start gap-1.5 text-[11px] font-semibold">
            <AppIcon className="ri-error-warning-line mt-0.5 shrink-0"></AppIcon>
            <span>{error}</span>
          </p>
          {failedFiles.length > 0 && (
            <button type="button" disabled={uploading} onClick={() => void handleFiles(failedFiles)} className="inline-flex h-8 shrink-0 items-center justify-center gap-1 rounded-md border border-red-200 bg-background-50 px-3 text-[11px] font-bold text-red-700 hover:bg-red-100 disabled:opacity-50">
              <AppIcon className="ri-refresh-line"></AppIcon>
              Retry upload
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** One attached file: its place in the order, its preview, and its removal. */
function WeekComponentFileRow({ file, index, total, componentType, busy, onRemove, onMoveUp, onMoveDown }: {
  file: ComponentFile;
  index: number;
  total: number;
  componentType: 'reading' | 'podcast' | 'powerpoint' | 'assignment';
  busy: boolean;
  onRemove: () => void;
  onMoveUp: () => void;
  onMoveDown: () => void;
}) {
  // Only the first file opens expanded. Opening all of them at once would fetch
  // and convert every Word document on the component the moment it is selected.
  const [previewOpen, setPreviewOpen] = useState(index === 0);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const label = file.fileName || 'Uploaded file';

  return (
    <li className="rounded-lg border border-background-200 bg-white p-2.5">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 items-start gap-2">
          <span aria-hidden="true" className="mt-0.5 grid h-5 w-6 shrink-0 place-items-center rounded bg-background-100 text-[10px] font-bold tabular-nums text-foreground-500">#{index + 1}</span>
          <div className="min-w-0">
            <p className="truncate text-[12px] font-bold text-foreground-800">
              {label}
              {file.size > 0 && <span className="ml-2 font-normal tabular-nums text-foreground-400">{formatFileSize(file.size)}</span>}
            </p>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
              <button type="button" onClick={() => setPreviewOpen(current => !current)} className="inline-flex items-center gap-1 text-[11px] font-bold text-primary-600 hover:text-primary-700" aria-expanded={previewOpen}>
                <AppIcon className={previewOpen ? 'ri-eye-off-line' : 'ri-eye-line'}></AppIcon>
                {previewOpen ? 'Hide preview' : 'Preview file'}
              </button>
              <a href={file.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-[11px] font-bold text-foreground-500 hover:text-foreground-700">
                <AppIcon className="ri-external-link-line"></AppIcon> Open in new tab
              </a>
              {!confirmRemove && (
                <button type="button" disabled={busy} onClick={() => setConfirmRemove(true)} className="inline-flex items-center gap-1 text-[11px] font-bold text-red-600 hover:text-red-700 disabled:opacity-50">
                  <AppIcon className="ri-delete-bin-line"></AppIcon> Remove file
                </button>
              )}
            </div>
          </div>
        </div>
        {total > 1 && (
          <div className="flex shrink-0 items-center gap-1">
            <button type="button" disabled={busy || index === 0} onClick={onMoveUp} aria-label={`Move ${label} earlier`} title="Move earlier" className="grid h-7 w-7 place-items-center rounded-md border border-background-200 text-foreground-500 hover:bg-background-100 disabled:opacity-40">
              <AppIcon className="ri-arrow-up-line text-[13px]"></AppIcon>
            </button>
            <button type="button" disabled={busy || index === total - 1} onClick={onMoveDown} aria-label={`Move ${label} later`} title="Move later" className="grid h-7 w-7 place-items-center rounded-md border border-background-200 text-foreground-500 hover:bg-background-100 disabled:opacity-40">
              <AppIcon className="ri-arrow-down-line text-[13px]"></AppIcon>
            </button>
          </div>
        )}
      </div>

      {confirmRemove && (
        <div className="mt-2 flex flex-col gap-2 rounded-lg border border-red-100 bg-red-50 px-3 py-2 sm:flex-row sm:items-center sm:justify-between">
          <p className="flex min-w-0 items-start gap-1.5 text-[11px] font-semibold text-red-700">
            <AppIcon className="ri-error-warning-line mt-0.5 shrink-0"></AppIcon>
            <span>Remove {label} from the component? The other files and the component&apos;s details are kept.</span>
          </p>
          <div className="flex shrink-0 items-center gap-2">
            <button type="button" onClick={() => setConfirmRemove(false)} className="inline-flex h-8 items-center justify-center rounded-md border border-background-200 bg-background-50 px-3 text-[11px] font-bold text-foreground-600 hover:bg-background-100">
              Cancel
            </button>
            <button type="button" onClick={() => { setConfirmRemove(false); onRemove(); }} className="inline-flex h-8 items-center justify-center gap-1 rounded-md bg-red-600 px-3 text-[11px] font-bold text-white hover:bg-red-700">
              <AppIcon className="ri-delete-bin-line !text-white"></AppIcon> Remove file
            </button>
          </div>
        </div>
      )}

      {previewOpen && (
        <UploadedComponentFilePreview
          url={file.url}
          fileName={file.fileName}
          contentType={file.contentType}
          componentType={componentType}
        />
      )}
    </li>
  );
}

function normalizeAuthoredPreviewHtml(value: string) {
  if (!/&lt;\/?[a-z][a-z0-9]*(?:&gt;|\s)/i.test(value)) return value;
  const lines = value.replace(/<br\s*\/?>/gi, '\n').replace(/<\/div>\s*<div>/gi, '\n').replace(/<\/?div>/gi, '');
  const textarea = document.createElement('textarea');
  textarea.innerHTML = lines;
  return textarea.value;
}

type UploadedPreviewState =
  | { status: 'loading' }
  | { status: 'html'; value: string }
  | { status: 'text'; value: string; truncated: boolean }
  | { status: 'error'; message: string };

function UploadedComponentFilePreview({ url, fileName, contentType, componentType }: {
  url: string;
  fileName: string;
  contentType: string;
  componentType: 'reading' | 'podcast' | 'powerpoint' | 'assignment';
}) {
  const probe = `${fileName} ${url.split(/[?#]/, 1)[0]}`.toLowerCase();
  const mime = contentType.toLowerCase();
  const isAudio = componentType === 'podcast' || mime.startsWith('audio/') || /\.(mp3|ogg|oga|wav|m4a|aac|webm)\b/.test(probe);
  const isWord = mime === 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' || /\.docx\b/.test(probe);
  const isText = mime.startsWith('text/plain') || /\.txt\b/.test(probe);
  const [loaded, setLoaded] = useState<UploadedPreviewState | null>((isWord || isText) ? { status: 'loading' } : null);

  useEffect(() => {
    if (!isWord && !isText) {
      setLoaded(null);
      return;
    }

    let cancelled = false;
    setLoaded({ status: 'loading' });

    async function loadPreview() {
      try {
        const response = await fetch(url, { credentials: 'same-origin' });
        if (!response.ok) throw new Error(`File request failed (${response.status})`);

        if (isWord) {
          const mammoth = await import('mammoth/mammoth.browser');
          const result = await mammoth.convertToHtml({ arrayBuffer: await response.arrayBuffer() });
          if (!cancelled) {
            setLoaded({ status: 'html', value: DOMPurify.sanitize(result.value || '<p>No preview content found.</p>') });
          }
          return;
        }

        const fullText = await response.text();
        const limit = 200_000;
        if (!cancelled) setLoaded({ status: 'text', value: fullText.slice(0, limit), truncated: fullText.length > limit });
      } catch (err) {
        if (!cancelled) setLoaded({ status: 'error', message: err instanceof Error ? err.message : 'Could not load the preview.' });
      }
    }

    void loadPreview();
    return () => { cancelled = true; };
  }, [isText, isWord, url]);

  let content: ReactNode;
  if (isAudio) {
    content = <audio controls preload="metadata" src={url} className="w-full" />;
  } else if (loaded?.status === 'loading') {
    content = <div className="grid min-h-40 place-items-center text-[12px] font-semibold text-foreground-500"><span className="inline-flex items-center gap-2"><LoadingSkeleton label="Loading preview..." variant="text" /></span></div>;
  } else if (loaded?.status === 'html') {
    content = <div className="max-h-[420px] overflow-auto bg-white p-5"><div className="max-w-none text-sm leading-relaxed text-foreground-800 [&_h1]:mb-3 [&_h1]:text-2xl [&_h1]:font-bold [&_h2]:mb-2 [&_h2]:mt-4 [&_h2]:text-xl [&_h2]:font-bold [&_p]:mb-3 [&_ul]:mb-3 [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:mb-3 [&_ol]:list-decimal [&_ol]:pl-5" dangerouslySetInnerHTML={{ __html: loaded.value }} /></div>;
  } else if (loaded?.status === 'text') {
    content = <div><pre className="max-h-[420px] overflow-auto whitespace-pre-wrap bg-white p-5 text-sm leading-relaxed text-foreground-800">{loaded.value}</pre>{loaded.truncated && <p className="border-t border-background-200 bg-amber-50 px-4 py-2 text-[11px] font-semibold text-amber-800">Preview limited to the first 200,000 characters. Open the file to see the rest.</p>}</div>;
  } else if (loaded?.status === 'error') {
    content = <PreviewUnavailable message={`The uploaded file could not be previewed: ${loaded.message}`} />;
  } else {
    const embed = resolveDocEmbed(url);
    if (embed.mode === 'deck') {
      content = <SlideDeckViewer src={embed.src} title={fileName || 'Uploaded file'} fallback={message => <PreviewUnavailable message={message} />} />;
    } else if (embed.mode === 'native' || embed.mode === 'office') {
      content = <iframe title={`Preview of ${fileName || 'uploaded file'}`} src={embed.src} className="h-[420px] w-full bg-white" />;
    } else {
      content = <PreviewUnavailable message={embed.reason} />;
    }
  }

  return (
    <div className="mt-3 overflow-hidden rounded-xl border border-background-200 bg-background-100/50">
      <div className="flex items-center gap-2 border-b border-background-200 px-3 py-2 text-[11px] font-bold text-foreground-700">
        <AppIcon className="ri-eye-line text-primary-600" />
        File preview
      </div>
      {content}
    </div>
  );
}

function PreviewUnavailable({ message }: { message: string }) {
  return (
    <div className="flex min-h-36 flex-col items-center justify-center gap-2 bg-amber-50 px-5 py-6 text-center">
      <AppIcon className="ri-file-warning-line text-2xl text-amber-600" />
      <p className="text-[12px] font-bold text-amber-900">Inline preview is not available for this file.</p>
      <p className="max-w-xl text-[11px] leading-5 text-amber-800">{message} You can still open it in a new tab using the link above.</p>
    </div>
  );
}

function formatFileSize(size: number) {
  const value = Number(size || 0);
  if (value <= 0) return '';
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

// Group assignment, shown for every component type. A week is reused across
// groups, so this is a multi-select scoped to the week's programme + module
// (the option list is prepared by the editor). Stored as parallel key/name
// arrays so a saved template keeps readable names even if a group is later
// renamed or removed from the picker.
function AssignedGroupsSection({ component, onChange, groupOptions, programmeId, groupName }: Pick<ComponentBodyProps, 'component' | 'onChange' | 'groupOptions'> & { programmeId: string; groupName?: string }) {
  const rawSelectedKeys = component.settings.selectedGroupKeys as string[] | undefined;
  const norm = (value?: string) => String(value ?? '').trim().toLowerCase();
  // Legacy components inherit the module's group for display. Opening their
  // editor must not write that default and mark the module as edited. An
  // explicit empty selection stays empty; only an assignment action persists it.
  const moduleGroupOption = groupName ? groupOptions.find(option => norm(option.name) === norm(groupName)) : undefined;
  const selectedKeys = Array.isArray(rawSelectedKeys) ? rawSelectedKeys : moduleGroupOption ? [moduleGroupOption.key] : [];
  const [browsingKey, setBrowsingKey] = useState<string | null>(null);
  const setGroups = (keys: string[]) => onChange({
    settings: { ...component.settings, selectedGroupKeys: keys, selectedGroupNames: groupOptions.filter(option => keys.includes(option.key)).map(option => option.name) },
  });

  // Placed copies this component has produced elsewhere, one entry per copy
  // (parallel arrays — ComponentSettingValue has no object type). A single
  // group can now hold several entries — one per week it was placed into —
  // since the placement panel places into any number of weeks at once.
  const placedGroupKeys = (component.settings.placedCopyGroupKeys as string[] | undefined) ?? [];
  const placedModuleCatalogueIds = (component.settings.placedCopyModuleCatalogueIds as string[] | undefined) ?? [];
  const placedWeekIds = (component.settings.placedCopyWeekIds as string[] | undefined) ?? [];
  const placedComponentIds = (component.settings.placedCopyComponentIds as string[] | undefined) ?? [];

  const recordPlacement = (key: string, results: PlacementResult[]) => {
    setBrowsingKey(null);
    if (!results.length) return;
    onChange({
      settings: {
        ...component.settings,
        selectedGroupKeys: [...selectedKeys, key],
        selectedGroupNames: groupOptions.filter(option => [...selectedKeys, key].includes(option.key)).map(option => option.name),
        placedCopyGroupKeys: [...placedGroupKeys, ...results.map(() => key)],
        placedCopyModuleCatalogueIds: [...placedModuleCatalogueIds, ...results.map(result => result.moduleCatalogueId)],
        placedCopyWeekIds: [...placedWeekIds, ...results.map(result => result.weekId)],
        placedCopyComponentIds: [...placedComponentIds, ...results.map(result => result.componentId)],
      },
    });
  };

  const handleToggle = async (key: string) => {
    if (!selectedKeys.includes(key)) {
      setGroups([...selectedKeys, key]);
      return;
    }
    const placementIndices = placedGroupKeys.reduce<number[]>((indices, groupKey, index) => (groupKey === key ? [...indices, index] : indices), []);
    if (placementIndices.length === 0) {
      setGroups(selectedKeys.filter(existing => existing !== key));
      return;
    }
    const groupLabel = groupOptions.find(option => option.key === key)?.name || 'this group';
    const multiple = placementIndices.length > 1;
    await showCurriculumConfirm({
      title: 'Remove this group?',
      text: `This part was copied into ${placementIndices.length} of ${groupLabel}'s week${multiple ? 's' : ''}. Removing the group also deletes ${multiple ? 'those copies' : 'that copy'} from their module.`,
      icon: 'warning',
      confirmButtonText: `Remove and delete the cop${multiple ? 'ies' : 'y'}`,
      cancelButtonText: 'Keep it',
      onConfirm: async () => {
        const targets = placementIndices.map(index => ({
          moduleCatalogueId: placedModuleCatalogueIds[index],
          weekId: placedWeekIds[index],
          componentId: placedComponentIds[index],
        }));
        // Every placement for one group comes from the same browse session,
        // so this is almost always one module — grouped defensively in case
        // it ever isn't, so each module structure is only saved once.
        const moduleIds = Array.from(new Set(targets.map(target => target.moduleCatalogueId)));
        for (const moduleCatalogueId of moduleIds) {
          // Fresh, not cached: the save below replaces the whole structure, so a
          // stale read would revert everything else edited since.
          const structure = await loadModuleStructure(moduleCatalogueId, { skipCache: true });
          if (!structure) continue;
          const removeComponentIds = new Set(targets.filter(target => target.moduleCatalogueId === moduleCatalogueId).map(target => target.componentId));
          const nextWeekStructure = structure.weekStructure.map(week => ({
            ...week,
            components: week.components.filter(item => !removeComponentIds.has(item.id)),
          }));
          await saveModuleStructure(moduleCatalogueId, { ...structure, weekStructure: nextWeekStructure });
        }
        const nextSelectedKeys = selectedKeys.filter(existing => existing !== key);
        const removeIndices = new Set(placementIndices);
        onChange({
          settings: {
            ...component.settings,
            selectedGroupKeys: nextSelectedKeys,
            selectedGroupNames: groupOptions.filter(option => nextSelectedKeys.includes(option.key)).map(option => option.name),
            placedCopyGroupKeys: placedGroupKeys.filter((_, index) => !removeIndices.has(index)),
            placedCopyModuleCatalogueIds: placedModuleCatalogueIds.filter((_, index) => !removeIndices.has(index)),
            placedCopyWeekIds: placedWeekIds.filter((_, index) => !removeIndices.has(index)),
            placedCopyComponentIds: placedComponentIds.filter((_, index) => !removeIndices.has(index)),
          },
        });
      },
    });
  };

  const browsingOption = groupOptions.find(option => option.key === browsingKey) ?? null;
  return (
    <Section title="Assigned groups" hint="Which delivery groups this part is for">
      <GroupMultiSelect
        options={groupOptions}
        selectedKeys={selectedKeys}
        onChange={setGroups}
        onToggle={key => void handleToggle(key)}
        browsingKey={browsingKey}
        onBrowse={key => setBrowsingKey(current => (current === key ? null : key))}
      />
      {browsingOption && (
        <GroupPlacementPanel
          key={browsingOption.key}
          component={component}
          groupId={browsingOption.key}
          groupName={browsingOption.name}
          programmeId={browsingOption.programmeId || programmeId}
          onClose={() => setBrowsingKey(null)}
          onPlaced={result => recordPlacement(browsingOption.key, result)}
        />
      )}
    </Section>
  );
}

function GroupMultiSelect({ options, selectedKeys, onChange, onToggle, browsingKey, onBrowse }: {
  options: GroupOption[];
  selectedKeys: string[];
  onChange: (keys: string[]) => void;
  onToggle: (key: string) => void;
  browsingKey: string | null;
  onBrowse: (key: string) => void;
}) {
  const selectedSet = new Set(selectedKeys);
  // Groups now span every programme/cohort (not just this module's own), so
  // this narrows the picker in two steps — programme, then that programme's
  // cohorts — before the groups themselves are listed. The module's own
  // The selected group list follows the active programme and cohort filters.
  const programmeChoices = useMemo(() => {
    const byId = new Map<string, string>();
    options.forEach(option => {
      const id = option.programmeId || option.programme;
      if (id && !byId.has(id)) byId.set(id, option.programme || option.programmeId || '');
    });
    return Array.from(byId, ([id, label]) => ({ id, label })).sort((a, b) => a.label.localeCompare(b.label));
  }, [options]);
  const [programmeFilter, setProgrammeFilter] = useState('');
  const [cohortFilter, setCohortFilter] = useState('');
  const [groupFilter, setGroupFilter] = useState('');
  const cohortChoices = useMemo(() => {
    const scoped = programmeFilter
      ? options.filter(option => (option.programmeId || option.programme) === programmeFilter)
      : options;
    const byId = new Map<string, string>();
    scoped.forEach(option => {
      const id = option.cohortId || option.cohort;
      if (id && !byId.has(id)) byId.set(id, option.cohort || option.cohortId || '');
    });
    return Array.from(byId, ([id, label]) => ({ id, label })).sort((a, b) => a.label.localeCompare(b.label));
  }, [options, programmeFilter]);
  const groupChoices = useMemo(() => {
    if (!programmeFilter || !cohortFilter) return [];
    return options
      .filter(option => (option.programmeId || option.programme) === programmeFilter && (option.cohortId || option.cohort) === cohortFilter)
      .sort((a, b) => a.name.localeCompare(b.name));
  }, [cohortFilter, options, programmeFilter]);
  const filteredOptions = options.filter(option => {
    if (!programmeFilter || !cohortFilter) return false;
    if ((option.programmeId || option.programme) !== programmeFilter) return false;
    if ((option.cohortId || option.cohort) !== cohortFilter) return false;
    if (groupFilter && option.key !== groupFilter) return false;
    return true;
  });
  const filtering = Boolean(programmeFilter || cohortFilter || groupFilter);
  const clearBrowsing = () => {
    if (browsingKey) onBrowse(browsingKey);
  };
  return (
    <div className="rounded-xl border border-background-200 bg-background-100/30 p-3">
      <div className="flex items-center justify-between mb-2">
        <span className="text-[11px] font-semibold text-foreground-500 tabular-nums">{selectedKeys.length} of {options.length} selected</span>
        {options.length > 0 && programmeFilter && cohortFilter && (
          <div className="flex items-center gap-1">
            <button onClick={() => onChange(Array.from(new Set([...selectedKeys, ...filteredOptions.map(option => option.key)])))} className="rounded-md px-2 py-0.5 text-[10px] font-bold text-primary-600 hover:bg-primary-50 transition-smooth">
              {filtering ? 'Select shown' : 'Select all'}
            </button>
            <button onClick={() => onChange([])} className="rounded-md px-2 py-0.5 text-[10px] font-bold text-foreground-400 hover:bg-background-100 transition-smooth">Clear</button>
          </div>
        )}
      </div>
      {programmeChoices.length > 0 && (
        <div className="mb-2 grid grid-cols-1 gap-2 md:grid-cols-3">
          <select
            aria-label="Assigned groups programme"
            value={programmeFilter}
            onChange={event => {
              setProgrammeFilter(event.target.value);
              setCohortFilter('');
              setGroupFilter('');
              clearBrowsing();
            }}
            className="w-full rounded-lg border border-background-200 bg-background-50 px-2 py-1.5 text-[11px] outline-none transition-shadow focus:border-primary-300 focus:ring-2 focus:ring-primary-100"
          >
            <option value="">Select a programme</option>
            {programmeChoices.map(choice => <option key={choice.id} value={choice.id}>{choice.label}</option>)}
          </select>
          <select
            aria-label="Assigned groups cohort"
            value={cohortFilter}
            onChange={event => {
              setCohortFilter(event.target.value);
              setGroupFilter('');
              clearBrowsing();
            }}
            disabled={!programmeFilter || cohortChoices.length === 0}
            className="w-full rounded-lg border border-background-200 bg-background-50 px-2 py-1.5 text-[11px] outline-none transition-shadow focus:border-primary-300 focus:ring-2 focus:ring-primary-100 disabled:opacity-50"
          >
            <option value="">{programmeFilter ? 'Select a cohort' : 'Choose programme first'}</option>
            {cohortChoices.map(choice => <option key={choice.id} value={choice.id}>{choice.label}</option>)}
          </select>
          <select
            aria-label="Assigned groups group"
            value={groupFilter}
            onChange={event => {
              setGroupFilter(event.target.value);
              clearBrowsing();
            }}
            disabled={!cohortFilter}
            className="w-full rounded-lg border border-background-200 bg-background-50 px-2 py-1.5 text-[11px] outline-none transition-shadow focus:border-primary-300 focus:ring-2 focus:ring-primary-100 disabled:opacity-50"
          >
            <option value="">{cohortFilter ? 'All groups in cohort' : 'Choose cohort first'}</option>
            {groupChoices.map(option => <option key={option.key} value={option.key}>{option.name}</option>)}
          </select>
        </div>
      )}
      {options.length === 0 ? (
        <p className="text-[11px] text-foreground-400">No delivery groups are linked to this programme yet.</p>
      ) : !programmeFilter || !cohortFilter ? (
        <p className="rounded-lg border border-dashed border-background-300 bg-background-100/60 px-3 py-4 text-center text-[11px] font-semibold text-foreground-500">Choose a programme, then a cohort, to view delivery groups.</p>
      ) : filteredOptions.length === 0 ? (
        <p className="text-[11px] text-foreground-400">No groups match this programme/cohort.</p>
      ) : (
        <div className="grid gap-2 sm:grid-cols-2">
          {filteredOptions.map(option => {
            const on = selectedSet.has(option.key);
            const browsing = browsingKey === option.key;
            const locked = false;
            if (locked) {
              return (
                <div
                  key={option.key}
                  title="This module was built for this group — it can't be removed."
                  className="flex items-start gap-2 rounded-lg border border-background-200 bg-background-100/70 px-3 py-2 opacity-60 cursor-not-allowed"
                >
                  <input type="checkbox" checked disabled className="mt-0.5 accent-primary-600" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[12px] font-bold text-foreground-800">{option.name}</span>
                    {option.cohort && <span className="block truncate text-[10px] text-foreground-400">{option.cohort}</span>}
                    <span className="mt-0.5 block truncate text-[10px] font-semibold text-foreground-400">This module's own group</span>
                  </span>
                </div>
              );
            }
            return (
              <div
                key={option.key}
                role="button"
                tabIndex={0}
                onClick={() => (on ? onToggle(option.key) : onBrowse(option.key))}
                onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); on ? onToggle(option.key) : onBrowse(option.key); } }}
                title={on ? 'Click to unassign' : `${option.moduleCount ? 'Contains modules' : 'No modules'} — click to place this part in this group's week`}
                className={`flex items-start gap-2 rounded-lg border px-3 py-2 cursor-pointer transition-colors ${browsing ? 'border-primary-400 bg-primary-50 ring-2 ring-primary-200' : on ? 'border-primary-300 bg-primary-50' : 'border-background-200 bg-background-50 hover:border-primary-200'}`}
              >
                <input
                  type="checkbox"
                  checked={on}
                  onClick={event => event.stopPropagation()}
                  onChange={() => onToggle(option.key)}
                  className="mt-0.5 accent-primary-600"
                />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[12px] font-bold text-foreground-800">{option.name}</span>
                  {(option.cohort || option.programme) && (
                    <span className="block truncate text-[10px] text-foreground-400">
                      {[option.cohort, option.programme].filter(Boolean).join(' · ')}
                    </span>
                  )}
                  {!on && <span className="mt-0.5 block truncate text-[10px] font-semibold text-primary-500">{browsing ? 'Browsing…' : `${option.moduleCount ? 'Contains modules' : 'No modules'} — click to place a copy here`}</span>}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

const inputClass = 'w-full rounded-xl border border-background-200 bg-background-50 px-3 py-2 text-[12px] focus:border-primary-300 focus:ring-2 focus:ring-primary-100 outline-none transition-shadow';

/** Expected OTJH, entered as separate hours/minutes fields but stored as the same decimal-hours number the rest of the app reads. */
function OtjhHoursMinutesInput({ value, onChange }: { value: number; onChange: (value: number) => void }) {
  const { hours, minutes } = splitHoursMinutes(value);
  const [hoursDraft, setHoursDraft] = useState(String(hours));
  const [minutesDraft, setMinutesDraft] = useState(String(minutes));
  const [focused, setFocused] = useState<'hours' | 'minutes' | null>(null);

  useEffect(() => {
    if (focused !== 'hours') setHoursDraft(String(hours));
    if (focused !== 'minutes') setMinutesDraft(String(minutes));
  }, [focused, hours, minutes]);

  const commit = (nextHours: string, nextMinutes: string) => {
    const parsedHours = Number(nextHours);
    const parsedMinutes = Number(nextMinutes);
    const safeHours = nextHours.trim() === '' || !Number.isFinite(parsedHours) || parsedHours < 0 ? 0 : parsedHours;
    const safeMinutes = nextMinutes.trim() === '' || !Number.isFinite(parsedMinutes) || parsedMinutes < 0 ? 0 : parsedMinutes;
    onChange(hoursMinutesToHours(safeHours, safeMinutes));
  };

  return (
    <div className="flex items-center gap-2">
      <div className="flex flex-1 items-center gap-1">
        <input
          type="number"
          min={0}
          step={1}
          value={focused === 'hours' ? hoursDraft : String(hours)}
          onFocus={() => { setFocused('hours'); setHoursDraft(String(hours)); }}
          onBlur={() => { setFocused(null); commit(hoursDraft, minutesDraft); }}
          onChange={e => { setHoursDraft(e.target.value); commit(e.target.value, minutesDraft); }}
          className={`${inputClass} tabular-nums`}
        />
        <span className="text-[11px] font-semibold text-foreground-400">h</span>
      </div>
      <div className="flex flex-1 items-center gap-1">
        <input
          type="number"
          min={0}
          max={59}
          step={1}
          value={focused === 'minutes' ? minutesDraft : String(minutes)}
          onFocus={() => { setFocused('minutes'); setMinutesDraft(String(minutes)); }}
          onBlur={() => { setFocused(null); commit(hoursDraft, minutesDraft); }}
          onChange={e => { setMinutesDraft(e.target.value); commit(hoursDraft, e.target.value); }}
          className={`${inputClass} tabular-nums`}
        />
        <span className="text-[11px] font-semibold text-foreground-400">m</span>
      </div>
    </div>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="px-6 py-5">
      <div className="flex items-baseline gap-2 mb-3">
        <h4 className="text-[11px] font-bold uppercase tracking-[0.14em] text-foreground-500">{title}</h4>
        {hint && <span className="text-[10px] text-foreground-400">· {hint}</span>}
      </div>
      {children}
    </section>
  );
}

function SettingField({ settingKey, value, onChange }: { settingKey: string; value: ComponentSettingValue; onChange: (value: ComponentSettingValue) => void }) {
  const label = settingKey.replace(/([A-Z])/g, ' $1').replace(/^./, c => c.toUpperCase());
  if (typeof value === 'boolean') {
    return (
      <label className="flex items-center gap-2 self-end rounded-xl border border-background-200 bg-background-50 px-3 py-2.5 text-[12px] font-medium text-foreground-700 cursor-pointer hover:border-background-300 transition-colors">
        <input type="checkbox" checked={value} onChange={e => onChange(e.target.checked)} className="accent-primary-600" />{label}
      </label>
    );
  }
  if (typeof value === 'number') {
    return <Field label={label}><input type="number" value={value} onChange={e => onChange(Number(e.target.value) || 0)} className={`${inputClass} tabular-nums`} /></Field>;
  }
  if (Array.isArray(value)) {
    return <Field label={label} className="sm:col-span-2 xl:col-span-3"><input value={value.join(', ')} onChange={e => onChange(e.target.value.split(',').map(item => item.trim()).filter(Boolean))} placeholder="Comma-separated" className={inputClass} /></Field>;
  }
  const isLong = /content|prompt|instruction|brief|notes|transcript|questions|guidance|description|outcomes|rationale|focus/i.test(settingKey);
  return (
    <Field label={label} className={isLong ? 'sm:col-span-2 xl:col-span-3' : ''}>
      {isLong
        ? <textarea value={String(value)} onChange={e => onChange(e.target.value)} rows={2} className={`${inputClass} resize-none`} />
        : <input value={String(value)} onChange={e => onChange(e.target.value)} className={inputClass} />}
    </Field>
  );
}

function KsbMappingEditor({ mappings, onChange }: { mappings: KsbMapping[]; onChange: (mappings: KsbMapping[]) => void }) {
  const [code, setCode] = useState('');
  const add = () => {
    const trimmed = code.trim().toUpperCase();
    if (!trimmed) return;
    onChange([...mappings, { id: makeAuthoringId('ksb'), ksbId: '', code: trimmed, description: '', type: 'main', classification: 'main', weight: 40, weightClass: 'hard' }]);
    setCode('');
  };
  const patch = (id: string, next: Partial<KsbMapping>) => onChange(mappings.map(m => (m.id === id ? { ...m, ...next } : m)));
  const remove = (id: string) => onChange(mappings.filter(m => m.id !== id));

  return (
    <div className="rounded-xl bg-background-100/40 p-3.5 space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <p className="text-[11px] font-semibold text-foreground-500">Add codes and weight their emphasis</p>
        <div className="flex items-center gap-1">
          <input value={code} onChange={e => setCode(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') add(); }} placeholder="K1" className="w-16 rounded-lg border border-background-200 bg-background-50 px-2 py-1 text-[11px] uppercase" />
          <button onClick={add} className="rounded-lg bg-primary-500 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-primary-600 transition-smooth">Add</button>
        </div>
      </div>
      {mappings.length === 0 ? (
        <p className="text-[11px] text-foreground-400">No KSBs mapped yet.</p>
      ) : (
        <ul className="space-y-1.5">
          {mappings.map(mapping => (
            <li key={mapping.id} className="flex items-center gap-2">
              <span className="grid place-items-center min-w-[44px] px-2 py-1 rounded-lg bg-primary-100 text-primary-700 text-[11px] font-bold tabular-nums">{mapping.code}</span>
              <select value={mapping.type} onChange={e => patch(mapping.id, { type: e.target.value as KsbMapping['type'], classification: e.target.value as KsbMapping['type'] })} className="rounded-lg border border-background-200 bg-background-50 px-2 py-1 text-[11px]">
                {KSB_TYPES.map(type => <option key={type} value={type}>{type}</option>)}
              </select>
              <div className="flex items-center gap-1 ml-auto">
                <input type="number" min="0" max="100" value={mapping.weight} onChange={e => patch(mapping.id, { weight: Number(e.target.value) || 0 })} className="w-14 rounded-lg border border-background-200 bg-background-50 px-2 py-1 text-[11px] tabular-nums" />
                <span className="text-[10px] text-foreground-400">wt</span>
                <button onClick={() => remove(mapping.id)} className="grid place-items-center w-6 h-6 rounded-md text-foreground-400 hover:bg-red-100 hover:text-red-600"><AppIcon className="ri-close-line text-[13px]"></AppIcon></button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Primitives
// ---------------------------------------------------------------------------
function IconButton({ label, icon, tone = 'default', onClick }: { label: string; icon: string; tone?: 'default' | 'danger'; onClick: () => void }) {
  return (
    <button title={label} aria-label={label} onClick={onClick} className={`grid place-items-center w-9 h-9 rounded-lg border border-background-200 bg-background-50 transition-smooth ${tone === 'danger' ? 'text-foreground-500 hover:bg-red-50 hover:text-red-600 hover:border-red-200' : 'text-foreground-500 hover:bg-background-100 hover:text-foreground-800'}`}>
      <AppIcon className={icon}></AppIcon>
    </button>
  );
}

function Field({ label, children, className = '', editField }: { label: string; children: ReactNode; className?: string; editField?: string }) {
  const canonicalFreeCourse = useContext(CanonicalFreeCourseContext);
  // Canonical Free Courses retain their independent stored hours, but this
  // apprenticeship OTJH control must not project them into the main ledger.
  if (canonicalFreeCourse && (editField === 'reflectionQuestion' || editField === 'expectedOtjh')) return null;
  return (
    <label className={`block ${className}`}>
      <span className="block text-[11px] font-semibold text-foreground-500 mb-1">{label}</span>
      <CollaborativeField field={editField}>{children}</CollaborativeField>
    </label>
  );
}

function DurationFieldsControl({ value, onChange, label = 'Expected OTJH' }: { value: number; onChange: (value: number) => void; label?: string }) {
  const { hours, minutes } = splitHoursMinutes(value);
  const update = (nextHours: number, nextMinutes: number) => {
    onChange(hoursMinutesToHours(nextHours, nextMinutes));
  };
  return (
    <div>
      <span className="block text-[11px] font-semibold text-foreground-500 mb-1">{label}</span>
      <div className="grid grid-cols-2 gap-2">
        <div className="relative"><input type="number" min="0" step="1" value={hours} onChange={event => update(Number(event.target.value), minutes)} className={`${inputClass} pr-12 tabular-nums`} /><span className="pointer-events-none absolute right-3 top-2.5 text-[11px] font-semibold text-foreground-400">hours</span></div>
        <div className="relative"><input type="number" min="0" max="59" step="5" value={minutes} onChange={event => update(hours, Number(event.target.value))} className={`${inputClass} pr-14 tabular-nums`} /><span className="pointer-events-none absolute right-3 top-2.5 text-[11px] font-semibold text-foreground-400">minutes</span></div>
      </div>
    </div>
  );
}

// Coach sign-off is on for every part unless an author deliberately exempts
// one, so switching it off asks first — the same confirm the Module Builder
// puts on its Coach validation checkbox.
function CoachValidationToggle({ component, onChange }: { component: ModuleComponent; onChange: (patch: Partial<ModuleComponent>) => void }) {
  const canonicalFreeCourse = useContext(CanonicalFreeCourseContext);
  if (canonicalFreeCourse) return null;
  return (
    <Toggle editField="coachValidationRequired"
      label="Coach validation"
      checked={component.coachValidationRequired}
      onChange={value => {
        if (value) {
          onChange({ coachValidationRequired: true });
          return;
        }
        void showCurriculumConfirm({
          title: 'Turn off coach validation?',
          text: 'Coach validation is on for every part. Turn it off and no coach has to sign this part off before it counts.',
          icon: 'warning',
          confirmButtonText: 'Turn it off',
          cancelButtonText: 'Keep it on',
          onConfirm: () => onChange({ coachValidationRequired: false }),
        });
      }}
    />
  );
}

function ToggleControl({ label, checked, onChange }: { label: string; checked: boolean; onChange: (value: boolean) => void }) {
  return (
    <button onClick={() => onChange(!checked)} className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[11px] font-bold transition-all ${checked ? 'border-primary-300 bg-primary-50 text-primary-700' : 'border-background-200 bg-background-50 text-foreground-500 hover:border-background-300'}`}>
      <AppIcon className={checked ? 'ri-checkbox-circle-fill' : 'ri-circle-line'}></AppIcon>{label}
    </button>
  );
}

function ModalShell({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-foreground-950/50 backdrop-blur-sm" onClick={onClose}>
      <div className="w-full max-w-lg rounded-3xl bg-background-50 shadow-2xl border border-background-200 max-h-[90vh] overflow-y-auto" onClick={e => e.stopPropagation()}>
        <div className="flex items-center justify-between px-6 py-4 border-b border-background-200 sticky top-0 bg-background-50 z-10">
          <h3 className="font-heading text-[16px] font-black text-foreground-950">{title}</h3>
          <button onClick={onClose} className="grid place-items-center w-8 h-8 rounded-lg text-foreground-400 hover:bg-background-100 hover:text-foreground-800"><AppIcon className="ri-close-line text-lg"></AppIcon></button>
        </div>
        <div className="p-6">{children}</div>
      </div>
    </div>
  );
}

function Toggle({ editField, ...props }: Parameters<typeof ToggleControl>[0] & { editField?: string }) {
  return <CollaborativeField field={editField}><ToggleControl {...props} /></CollaborativeField>;
}

function DurationFields({ editField, ...props }: Parameters<typeof DurationFieldsControl>[0] & { editField?: string }) {
  return <CollaborativeField field={editField}><DurationFieldsControl {...props} /></CollaborativeField>;
}
