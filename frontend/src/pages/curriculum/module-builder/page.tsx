import { LoadingControl, LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { AssignedLearners, LearnerDirectoryProvider } from '../shared/entities/AssignedLearners';
import { useWeekPointDrafts, type WeekPointDrafts } from './useWeekPointDrafts';
import { WebWeekPointsEditor } from './WebWeekPointsEditor';
import { WeekPointsNavigation } from './WeekPointsNavigation';
import { componentSessionTitle } from '../shared/sessionDisplayTitle';
import { ModuleLearnerCount } from './ModuleLearnerCount';
import { catalogueModuleActive } from './useCatalogueActivity';
import { useModuleCatalogueStatus } from './useModuleCatalogueStatus';
import type { ModuleCatalogueActivity } from '@/api/moduleCatalogueActivity';
import { ModuleFixedHoursCard } from '../shared/components/ModuleHours';
import { Context as LearnerDirectoryContext, useRefreshAssignedLearners } from '../shared/entities/assignedLearnerDirectory';
import { sessionDeliveryDate } from '@/lib/deliveryWeek';
import { EditScope, ModulePresence } from './CollaborativeField';
import { CollaborationContext } from './collaborationContext';
import { useModuleCollaboration } from './useModuleCollaboration';
import { dirtyFields, projectAvailable } from './collaborationProtocol';
import { ModuleEditReservedError } from './moduleAuthoringData';
import { confirmModuleSave, sameAuthoredModule } from './confirmModuleSave';
import { AssignmentTopicsEditor } from '../shared/AssignmentTopicsEditor';
import { Fragment, useCallback, useContext, useEffect, useId, useMemo, useRef, useState, type DragEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import catalogueStyles from './ModuleCatalogue.module.css';
import { Link, useSearchParams } from 'react-router-dom';
import Swal from 'sweetalert2';
import { AppIcon } from '@/components/feature/AppIcon';
import { SelectMenu, type SelectOption } from '@/components/feature/SelectField';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { showCurriculumAlert, showCurriculumConfirm } from '@/components/feature/CurriculumSweetAlert';
import { framingRefusedHost } from '@/components/feature/VideoPlayer';
import { useCurriculumModules } from '@/hooks/useCurriculumModules';
import { useCurriculumKsbSets } from '@/hooks/useCurriculumKsbSets';
import { useCurriculumProgrammes } from '@/hooks/useCurriculumProgrammes';
import { useLiveRefresh } from '@/hooks/useRefreshOnReturn';
import { formatHoursMinutes } from '@/lib/format';
import { curriculumNavItems } from '@/mocks/navigation';
import { fetchLearnerAssignments, unassignCurriculumLearners, type LearnerAssignmentTarget } from '@/api/curriculumLearnerAssignments';
import {
  curriculumErrorMessage,
  fetchCurriculumHolidays,
  fetchCurriculumKsbSets,
  fetchCurriculumDeliveryScope,
  fetchCurriculumModules,
  fetchCurriculumScopeLearnerKsbImpact,
  fetchCurriculumStandards,
  fetchCurriculumTutors,
  type CurriculumCohort,
  type CurriculumGroup,
  type CurriculumHoliday,
  type CurriculumKsbSet,
  type CurriculumProgrammeAssignedLearner,
  type CurriculumProgramme,
  type CurriculumScopeLearnerKsbImpactResponse,
  type LibraryComponent,
  type CurriculumStaffProfile,
  type CurriculumStandard,
  type CurriculumTeamsMeetingSummary,
} from '@/lib/curriculumApi';
// The delivery side of a module -- which cohort and group run it, when it runs
// and whether its Teams series exists -- used to live on a separate Curriculum
// -> Modules page. This catalogue lists it now, and each delivery row opens the
// module workspace where that delivery (tutor included) is edited.
import {
  cleanText,
  findByIdentifierThenName,
  formatDateLabel,
  formatDateTimeLabel,
  moduleIdentity,
  namedCurriculumWorkspacePath,
  sortEntities,
  workspaceEditPath,
  MODULE_SORT_OPTIONS,
} from '../shared/entities/model';
import { COMPONENT_UPLOAD_MAX_LABEL } from '../shared/componentUploadPolicy';
import { CurriculumVideoUpload } from '../shared/CurriculumVideoUpload';
import { PendingVideoFilesContext, usePendingVideoFiles, withUploadedVideo } from '../shared/pendingVideoFiles';
// Creating a module and moving it between programmes, cohorts and groups is one
// dedicated form, shared with the Group and Module workspaces. It replaced the
// six-step structure wizard this page used to open for both jobs.
import { LearnerPreview } from './LearnerPreview';
import { FreeCourseMoveDrawer } from './FreeCourseMoveDrawer';
import { AiMaterialModal } from './AiMaterialModal';
import { ModuleLearnerProgressDialog } from './ModuleLearnerProgressDialog';
import { LearnerAssignmentDrawer } from '../shared/entities/LearnerAssignmentDrawer';
import { PersonalLearningEntry } from '@/components/feature/PersonalLearningEntry';
import { useAuth } from "@/hooks/useAuth";
import { SessionResultsDialog } from '../module-workspace/ModuleSessions';
import { ModuleFormDrawer, ModuleSessionPreview, type ModuleFormTarget, type SavedModuleRef } from '../shared/entities/moduleForm';
// The holiday notice, shared with the module workspace so a week touched by a
// ticked holiday reads the same wherever the curriculum is shown.
import { WeekHolidayNotice } from '../shared/entities/sessionShiftPreview';
import { showFullTextWhenTruncated } from '../shared/entities/truncationTitle';
import { moduleCountForGroup, moduleMatchesGroup } from '../shared/entities/groupModuleMatch';
import { CoverImageControl, EntityDrawer } from '../shared/entities/ui';
import { mergeModuleStructures } from '../shared/entities/mergeModuleStructure';
import { ComponentLibraryModal } from './ComponentLibraryModal';
import { isSelfStudyComponent, requireSelfStudyContent } from './freeCoursePolicy';
import { PlaceWeekDrawer } from './PlaceWeekDrawer';
import { ModuleConflictPanel } from './ModuleConflictPanel';
import { applyTheirs, conflictsFromCollisions, conflictsFromServer, mergeConflictLists, type ModuleConflict } from './moduleConflicts';
import { announceModuleWrite, useModuleLiveSync } from './useModuleLiveSync';
import {
  calculateQualityChecklist,
  componentTypeGroups,
  componentTypes,
  copyComponentIntoWeek,
  createEmptyComponent,
  createEmptyWeek,
  createNewModule,
  groupWeeksByMonth,
  moduleWeekDeliveryDate,
  deleteModuleStructure,
  curriculumModuleToCatalogue,
  duplicateModuleStructure,
  duplicateWeekInModule,
  cloneComponentToWeek,
  isUnbookedCopiedLiveSession,
  flattenKsbEntries,
  getDefaultStructure,
  getDefaultComponentSettings,
  loadModuleStructure,
  loadModuleWeekSessionPlan,
  applyModuleWeekSessionPlan,
  preserveComponentSessionSchedules,
  // The live-session title each planned date carries, keyed by session number.
  // Read from the weeks in the editor, so the timeline names a session the way
  // the rail behind it does.
  liveSessionNamesByNumber,
  // The one walk that pairs weeks with planned dates. A week owns a RUN of
  // dates, not one date, the moment a group delivers more than once a week.
  moduleWeekSessionDates,
  moduleWeekLiveSessionDates,
  moduleUsesSessionRows,
  // Every live session the module delivers: one entry per live-session
  // component, which is what the count in the rail and the Teams series are
  // both built from.
  moduleAuthoredLiveSessions,
  applyLiveSessionLinkToComponents,
  replaceModuleTeamsLinks,
  applyModuleComponentUpdate,
  // Which authored weeks a ticked holiday falls on. States the fact only --
  // the plan is unchanged, and what the week becomes is the author's call.
  weeksTouchedByHoliday,
  moduleWeekPlanOffset,
  // Live sessions left behind on an old date when their week was re-planned.
  // States the fact; the correction is a button the author presses.
  moduleLiveSessionDateDrift,
  // Adding more live sessions to a week than its group has delivery days for.
  // The extras are allowed, they simply have no date to run on -- so the
  // author is told before it happens rather than finding "No date yet" later.
  liveSessionSlotOverflow,
  liveSessionSlotOverflowNotice,
  weekDeliverySlotCapacity,
  type LiveSessionSlotOverflow,
  resequenceWeekSessionDates,
  makeAuthoringId,
  recalculateModule,
  restoreModuleTeamsMeeting,
  ModuleStructureConflictError,
  CurriculumRequestTimeout,
  loadModuleStructureChanges,
  saveModuleStructure,
  serverCopyOf,
  type ServerStructureCopy,
  uploadComponentResource,
  utcIsoToCalendarParts,
  weekExpectedOtjhTotal,
  weekPlacementLabel,
  type AdvancedModuleDetails,
  type CompletionCriteria,
  type KsbMapping,
  type DuplicateKsbSource,
  type KsbRemapReport,
  type KsbMappingType,
  type KsbWeightClass,
  type KsbOption,
  type ModuleCatalogueItem,
  type ModuleComponent,
  type ModuleComponentType,
  type ModuleWeek,
  type ModuleWeekSessionPlan,
  type TeamsMeetingInput,
  type TeamsMeetingResult,
} from './moduleAuthoringData';
// The shared week-authoring UI arrives through curriculum/shared/components rather
// than from week-builder/page directly: these three components only render once a
// week is expanded, so the lazy wrappers keep Week Builder's ~159 kB chunk (dnd-kit
// and the RichTextEditor included) off the initial Module Builder load. Types come
// from the non-lazy barrel — type imports are erased and pull in no runtime code.
import { ComponentEditor as WeekComponentEditor, WeekComponentRail, WeekOverviewPanel } from '@/pages/curriculum/shared/components/weekAuthoringLazy';
import type { GroupOption, WeekComponentUploader, WeekScope } from '@/pages/curriculum/shared/components/weekAuthoring';
import { fetchComponentPointsDefaults, loadCurriculumScope, type WeekTemplate } from '@/pages/curriculum/week-builder/weekTemplateData';
import { WeekTemplateImportModal } from './WeekTemplateImportModal';
import { appendWeekTemplateCopies } from './weekTemplateImport';
// Round-trip the module's components to Excel so KSBs can be filled in ChatGPT
// and imported back. xlsx is dynamically imported inside these helpers, so it
// stays off this page's initial bundle.
import { buildKsbMappingPrompt, ksbImportNotice, exportModuleKsbWorkbook, importModuleKsbWorkbook, type KsbImportSource, type KsbProfileEntry } from './ksbExcel';
import { reviewKsbImport } from './ksbImportReview';
// Shared labelled form atoms and the Teams meeting modal live in their own files
// so the modal (rendered by the shared week editor, which the Week Builder also
// uses) can reuse them without importing this page.
import { Checkbox, DurationInput, NumberInput, ReadOnlyInput, SelectInput, TextArea, TextInput } from './formInputs';
import { nextReadingWeekDate } from './readingWeek';
import { TeamsMeetingModal } from './TeamsMeetingModal';
import { ReplaceTeamsLinksDialog } from './ReplaceTeamsLinksDialog';
import { RestoreTeamsDataDialog } from './RestoreTeamsDataDialog';
import { KsbExcelPanel } from './KsbExcelPanel';
import {
  CONTENT_STATUSES,
  MEDIA_SOURCE_TYPES,
  PODCAST_SOURCE_TYPES,
  READING_SOURCE_TYPES,
  componentTypeDescription,
  firstValidationMessage,
  normaliseVideoSourceType,
  providerForVideoSourceType,
  validateComponentAuthoring,
  validateModuleAuthoringStructure,
} from './componentAuthoringModel';
import { RichTextDraft } from './RichTextEditor';
import { componentTypeCounts, mergeFilteredComponents } from './courseStructureFilter';
import { useOffScheduleRuns } from './useOffScheduleRuns';
import { offScheduleRunLabel } from '../teams-meetings/offScheduleRuns';
import { OffScheduleRunDetails } from '../teams-meetings/OffScheduleRunDetails';
import { KsbRemapNotice } from './KsbRemapNotice';
import { reviewDateLabel } from '../teams-meetings/calendarTime';
import { linkedRecordingsOf, moveComponentToWeek, relinkCopiedComponents, withLinkedRecordings, withRecordingLink, type RecordingLinkContext } from '../shared/entities/liveSessionRecordingLink';

// Course structure accordion: whether expanding a week collapses the others.
// false = classic single-open accordion (the current default look/feel).
/**
 * How long the workspace waits for the typing to stop before it saves.
 *
 * Not zero, because a save PATCHes the module's WHOLE week structure back --
 * every week, every component, every KSB mapping. One request per keystroke in
 * a week title would be hundreds of full-structure writes, each of which also
 * retires the curriculum caches behind it. The quiet period is what turns a
 * burst of edits into a single save without the reader having to think about it.
 *
 * A second is long enough to swallow ordinary typing and short enough that
 * nobody watching the footer wonders whether it noticed.
 */
const AUTO_SAVE_QUIET_MS = 1000;

/**
 * Same shape the backend hands out as a module's canonical catalogue id
 * (`moduleAuthoringData.ts`'s own `isCanonicalModuleCatalogueId`, not
 * importable from here without a page <-> data-module cycle). A deep link
 * carrying one of these names its module outright, so opening it can skip the
 * catalogue lookup entirely -- see the mount effect below.
 */
const MODULE_CATALOGUE_ID_PATTERN = /^MOD-[A-Z0-9][A-Z0-9_-]*$/i;

/**
 * Auto save starts off, every time, on every module.
 *
 * Deliberately not remembered. A save on this endpoint replaces the whole
 * module -- every week, every component, every KSB mapping -- so the workspace
 * writing on its own is something the reader turns on for the module in front
 * of them, not a setting that follows them into the next one without being
 * asked for again.
 */

/**
 * What the workspace has done with the reader's edits.
 *
 * Kept as one value rather than a pair of booleans because the states are
 * genuinely exclusive and two of them are refusals -- a footer that reads
 * "Unsaved changes" after a save was turned down says nothing about why, and
 * "Saved" must never appear for a write the backend has not confirmed.
 */
type WorkspaceSaveStatus = 'saved' | 'pending' | 'manual' | 'saving' | 'saving-more' | 'checking' | 'unconfirmed' | 'failed' | 'conflict' | 'locked';

const WORKSPACE_SAVE_STATUS: Record<WorkspaceSaveStatus, { text: string; tone: string; icon: string }> = {
  saved: { text: 'All changes saved', tone: 'text-emerald-700', icon: 'ri-checkbox-circle-line' },
  pending: { text: 'Unsaved changes', tone: 'text-foreground-600', icon: 'ri-edit-line' },
  // Auto save is off, so nothing is coming to collect these edits. The sentence
  // has to name the thing the reader must do, not just report the state.
  manual: { text: 'Unsaved changes - press Save', tone: 'text-amber-700', icon: 'ri-edit-line' },
  saving: { text: 'Saving module structure...', tone: 'text-amber-700', icon: 'ri-loader-4-line animate-spin' },
  // The reader kept typing while a save was in flight. Those keystrokes are not
  // in the request that is running, and saying "Saving..." on its own would
  // claim they were.
  'saving-more': { text: 'Saving... later edits still pending', tone: 'text-amber-700', icon: 'ri-loader-4-line animate-spin' },
  failed: { text: 'Save failed - your changes are still here', tone: 'text-rose-700', icon: 'ri-error-warning-line' },
  checking: { text: 'Checking saved changes...', tone: 'text-amber-700', icon: 'ri-loader-4-line animate-spin' },
  unconfirmed: { text: 'Save not confirmed - your changes are still here', tone: 'text-amber-700', icon: 'ri-time-line' },
  // Reached only when a refused save could not be merged because the stored
  // version would not read. An ordinary conflict never gets this far: it is
  // merged and re-sent, and the footer goes back to saying "Saving...".
  conflict: { text: 'Not saved - the saved version could not be read', tone: 'text-rose-700', icon: 'ri-git-branch-line' },
  locked: { text: 'Read-only - archived programme', tone: 'text-amber-700', icon: 'ri-lock-line' },
};

/** A save the backend turned down. `conflict` is never worth retrying as-is. */
type WorkspaceSaveFailure = { kind: 'error' | 'conflict' | 'unconfirmed'; message: string };

/**
 * The floor between two live reads of the open module's structure.
 *
 * The epoch poll reports that curriculum changed, never what changed, so every
 * write in the estate arrives here as a reason to look. Looking costs a forced
 * rebuild of the whole structure -- 175 KB and every week, component and
 * mapping for a module the size of the one this was found on -- so a busy hour
 * elsewhere in the LMS must not turn into one of those per write. Writes to
 * this module survive the wait: the next tick still finds them.
 *
 * 3s rather than the 8s it was set to while a write to this module only ever
 * produced a notice. It now produces a merge -- the other editor's weeks land
 * in front of this reader -- and that is a thing people wait for, so the floor
 * is the slowest it can be without being felt. It stays a floor and not a
 * timer: a quiet module costs nothing at all, because nothing asks.
 */
const LIVE_SYNC_MIN_INTERVAL_MS = 3_000;

/**
 * What the reader is told when a refused save cannot be merged.
 *
 * Reached only when the stored module would not read back, so there is nothing
 * to merge with -- the network, or the module having been deleted underneath
 * this workspace. It says what happened and what is safe, and nothing about
 * revisions or fingerprints, which are our problem and not the reader's.
 */
const MODULE_CONFLICT_UNREADABLE_NOTICE = 'Someone else saved this module and their version could not be read just now, so your changes were not saved. Everything you typed is still here. Check your connection and press Save again.';

/**
 * How many times one save may rebase onto a newer stored version before it
 * gives up and puts the decision to the reader.
 *
 * Each attempt re-reads what is stored and merges onto THAT, so a chain of
 * them is not the same request being fired again -- it is the save following a
 * module that is moving underneath it. Bounded because the module can be
 * written to faster than this tab can answer, and a save that chased it for
 * ever would be a loop with a human watching it.
 */
const MODULE_CONFLICT_REBASE_LIMIT = 3;

/** Said when the module moved again during every one of those attempts. */
const MODULE_CONFLICT_BUSY_NOTICE = 'This module is being saved by someone else faster than your changes can be added to it. Nothing of yours is lost -- everything you typed is still on this screen. Press Save to try again, or load their version to start from it.';

/**
 * The same fact as the banner puts it, which is not the same sentence.
 *
 * The save panel above it is already carrying the explanation; repeating it
 * word for word in the banner made the screen say one thing twice and the
 * reader read it twice to check it was the same thing. The banner's job here is
 * the button beside it, so it says only what that button is for.
 */
// Somebody else changed the same thing this author did. Saving waits for the
// author to choose, in the panel above the workspace.
const MODULE_CONFLICT_CHOICE_NOTICE = 'Someone else changed some of the same things you did. Choose which version to keep in the box above the weeks, then save. Nothing of yours has been lost.';

/** Every week and component id in a module, for telling what a save deleted. */
function moduleItemIds(module: ModuleCatalogueItem): Set<string> {
  const ids = new Set<string>();
  module.weekStructure.forEach(week => {
    ids.add(week.id);
    week.components.forEach(component => ids.add(component.id));
  });
  return ids;
}

const MODULE_CONFLICT_BUSY_BANNER ='Your changes are all still here and were not saved. Load their version to start again from it.';

const ALLOW_MULTIPLE_EXPANDED_WEEKS = false;

const WEIGHT_CLASS_OPTIONS: SelectOption[] = [
  { value: 'hard', label: 'Hard' },
  { value: 'soft', label: 'Soft' },
  { value: 'possible', label: 'Possible' },
];

type Selection =
  | { kind: 'week'; weekId: string }
  | { kind: 'component'; weekId: string; componentId: string };

type KsbTarget =
  | { scope: 'module' }
  | { scope: 'week'; weekId: string }
  | { scope: 'component'; weekId: string; componentId: string };

type DragState = { type: 'week'; weekId: string } | null;

type ModuleDeliveryUsage = {
  id: string;
  moduleId: string;
  /**
   * The identity the per-module endpoints answer to, resolved exactly the way
   * the entity pages resolve it. `moduleId` above keeps its own legacy order and
   * is used for matching, so the two are deliberately separate.
   */
  deliveryModuleId: string;
  sourceId: string;
  catalogueId: string;
  structureId: string;
  programmeId: string;
  programme: string;
  moduleTitle: string;
  cohortId?: string;
  cohort: string;
  groupId?: string;
  group: string;
  tutor: string;
  deliveryStatus: string;
  startDate?: string;
  endDate?: string;
  sessions: number;
  weekDays?: string;
  startTime?: string;
  endTime?: string;
};

type ModuleBuilderListItem = ModuleCatalogueItem & {
  deliveryUsages?: ModuleDeliveryUsage[];
};

type ProgrammeKsbMapState = {
  programmeName: string;
  modules: ModuleBuilderListItem[];
};

type ModuleScopeLock = {
  programmeId: string;
  programmeName: string;
  ksbSourceId: string;
  ksbSourceLabel: string;
  locked: boolean;
};

type ModuleHierarchyLink = { label: string; href: string };
type ModuleHierarchyInfo = {
  programme?: ModuleHierarchyLink;
  cohort?: ModuleHierarchyLink;
  group?: ModuleHierarchyLink;
  current: string;
};

type QuizPackageSummary = {
  id: number;
  title: string;
  programmeId?: number | string | null;
  programme?: string | null;
  module?: string | null;
  weekId?: string | null;
  questions?: number;
  status?: string;
  version?: string;
  assessmentType?: string;
  packageType?: string;
  duration?: number | null;
  timeUnit?: string | null;
  passingGrade?: number | null;
  linkedCourses?: number;
};

function wait(ms: number) {
  return new Promise(resolve => window.setTimeout(resolve, ms));
}

function moduleSnapshot(module: ModuleCatalogueItem | null) {
  return module ? JSON.stringify(recalculateModule(module)) : '';
}

// Keep the full saved snapshot for restore/merge and in-flight reply guards.
// Read-only planner metadata must not turn an untouched module into a draft.
function hasAuthoredModuleChanges(module: ModuleCatalogueItem | null, savedSnapshot: string) {
  return Boolean(module && savedSnapshot && !sameAuthoredModule(module, JSON.parse(savedSnapshot) as ModuleCatalogueItem));
}

/**
 * Does this module already have a Teams calendar?
 *
 * The button that opens the calendar says what it will do. Once a calendar
 * exists, the dialog it opens is the calendar's own view -- update it, edit
 * the dates, cancel a session or the series -- so calling it "Create" promised
 * a second calendar that pressing it never makes.
 */
function moduleHasTeamsCalendar(module: ModuleCatalogueItem | null) {
  if (!module) return false;
  return module.weekStructure.some(week => week.components.some(component => (
    component.type === 'live-session'
    && Boolean(String(component.settings?.teamsLiveSessionId || component.settings?.liveSessionUrl
      || component.settings?.teamsMeetingUrl || '').trim())
  )));
}

function moduleNeedsTeamsRestore(module: ModuleCatalogueItem | null) {
  if (!module) return false;
  return module.weekStructure.some(week => week.components.some(component => (
    component.type === 'live-session'
    && !String(component.settings?.liveSessionUrl || component.settings?.teamsMeetingUrl || '').trim()
  )));
}

async function showBuilderDeleteSwal({
  title,
  message,
  confirmButtonText,
  successTitle,
  successText,
  onConfirm,
}: {
  title: string;
  message: string;
  warning?: string;
  confirmButtonText: string;
  processingText: string;
  successTitle?: string;
  successText?: string;
  onConfirm: () => Promise<void>;
}) {
  return showCurriculumConfirm({
    title,
    text: message,
    icon: 'warning',
    confirmButtonText,
    cancelButtonText: 'Cancel',
    successTitle,
    successText,
    onConfirm,
  });
}

type DuplicateDestination = {
  programme: CurriculumProgramme;
  cohort: CurriculumCohort;
  group: CurriculumGroup;
};

type DuplicateDialogResult = DuplicateDestination & {
  startDate: string;
};

function htmlEscape(value: unknown) {
  return String(value || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

function curriculumProgrammeId(programme: CurriculumProgramme) {
  return String(programme.sourceId || programme.id || '').trim();
}

function curriculumProgrammeMatches(record: { programmeId?: string; programme?: string }, programme: CurriculumProgramme) {
  const values = [record.programmeId, record.programme].map(normaliseDeepLinkValue).filter(Boolean);
  return values.includes(normaliseDeepLinkValue(curriculumProgrammeId(programme)))
    || values.includes(normaliseDeepLinkValue(programme.id))
    || values.includes(normaliseDeepLinkValue(programme.name));
}

function duplicateTargetKsbSource(programme: CurriculumProgramme, ksbSets: CurriculumKsbSet[], standards: CurriculumStandard[]): DuplicateKsbSource | undefined {
  const configured = cleanKsbSourceId(programme.ksbProfileSourceId);
  const set = ksbSets.find(candidate => (
    (configured && ksbSourceIdsMatch(ksbSetSourceId(candidate), configured))
      || (!configured && ([candidate.programmeId, ...(candidate.programmeIds || []), candidate.programmeName].map(normaliseDeepLinkValue).includes(normaliseDeepLinkValue(curriculumProgrammeId(programme)))
        || normaliseDeepLinkValue(candidate.programmeName) === normaliseDeepLinkValue(programme.name)))
  ));
  if (set) {
    return {
      sourceType: 'framework',
      sourceId: ksbSetSourceId(set),
      programmeId: curriculumProgrammeId(programme),
      programmeName: programme.name,
      entries: flattenKsbEntries(set.ksbs),
    };
  }
  const standard = standards.find(candidate => {
    const keys = [candidate.id, candidate.code, candidate.standardRef, candidate.name].map(normaliseDeepLinkValue);
    return (configured && ksbSourceIdsMatch(ksbStandardSourceId(candidate), configured))
      || keys.includes(normaliseDeepLinkValue(programme.standard))
      || keys.includes(normaliseDeepLinkValue(programme.name));
  });
  if (!standard) return undefined;
  return {
    sourceType: 'standard',
    sourceId: ksbStandardSourceId(standard),
    programmeId: curriculumProgrammeId(programme),
    programmeName: programme.name,
    entries: standardToKsbOptions(standard),
  };
}

async function showDuplicateModuleSwal(
  module: ModuleCatalogueItem,
  options: { programmes: CurriculumProgramme[]; cohorts: CurriculumCohort[]; groups: CurriculumGroup[] },
): Promise<DuplicateDialogResult | null> {
  const liveProgrammes = options.programmes.filter(programme => !programmeRecordArchived(programme));
  const sourceProgramme = liveProgrammes.find(programme => (
    normaliseDeepLinkValue(curriculumProgrammeId(programme)) === normaliseDeepLinkValue(module.programmeId)
      || normaliseDeepLinkValue(programme.id) === normaliseDeepLinkValue(module.programmeId)
      || normaliseDeepLinkValue(programme.name) === normaliseDeepLinkValue(module.programmeName)
  ));
  if (!sourceProgramme) {
    await showCurriculumAlert({ title: 'Choose a destination Programme first', text: 'No active Programme is available for this duplicate.', icon: 'warning', confirmButtonText: 'Close' });
    return null;
  }
  const sourceProgrammeValue = curriculumProgrammeId(sourceProgramme);
  const programmeOptions = liveProgrammes.map(programme => `<option value="${htmlEscape(curriculumProgrammeId(programme))}" ${curriculumProgrammeId(programme) === sourceProgrammeValue ? 'selected' : ''}>${htmlEscape(programme.name)}</option>`).join('');
  const sourceCohort = options.cohorts.find(cohort => cohort.id === module.cohortId && curriculumProgrammeMatches(cohort, sourceProgramme));
  const sourceGroup = options.groups.find(group => group.id === module.groupId && group.cohortId === sourceCohort?.id);
  const cohortOptions = (programme: CurriculumProgramme, selectedId = '') => options.cohorts
    .filter(cohort => curriculumProgrammeMatches(cohort, programme) && cohort.status !== 'archived')
    .map(cohort => `<option value="${htmlEscape(cohort.id)}" ${cohort.id === selectedId ? 'selected' : ''}>${htmlEscape(cohort.name)}</option>`).join('');
  const groupOptions = (cohortId: string, selectedId = '') => options.groups
    .filter(group => group.cohortId === cohortId && group.status !== 'archived')
    .map(group => `<option value="${htmlEscape(group.id)}" ${group.id === selectedId ? 'selected' : ''}>${htmlEscape(group.name)}</option>`).join('');
  const destination = await Swal.fire({
    title: `Duplicate ${module.title}`,
    html: `
      <p style="margin:0 0 12px;text-align:left">Choose where the new module will run. The new module starts with no learners; assign them on it afterwards.</p>
      <p style="margin:0 0 12px;text-align:left">Progress, submissions, attendance and files are never copied.</p>
      <label style="display:block;text-align:left;font-weight:700;margin:10px 0 4px">Programme</label>
      <select id="duplicate-programme" class="swal2-select" style="display:flex;width:100%;margin:0">${programmeOptions}</select>
      <label style="display:block;text-align:left;font-weight:700;margin:10px 0 4px">Cohort</label>
      <select id="duplicate-cohort" class="swal2-select" style="display:flex;width:100%;margin:0">${cohortOptions(sourceProgramme, sourceCohort?.id || '')}</select>
      <label style="display:block;text-align:left;font-weight:700;margin:10px 0 4px">Group</label>
      <select id="duplicate-group" class="swal2-select" style="display:flex;width:100%;margin:0">${groupOptions(sourceCohort?.id || '', sourceGroup?.id || '')}</select>
    `,
    icon: 'question',
    width: 600,
    showCancelButton: true,
    confirmButtonText: 'Continue',
    cancelButtonText: 'Cancel',
    reverseButtons: true,
    focusCancel: true,
    buttonsStyling: false,
    customClass: { popup: 'kbc-standard-swal-popup', title: 'kbc-standard-swal-title', htmlContainer: 'kbc-standard-swal-text', actions: 'kbc-standard-swal-actions', confirmButton: 'kbc-standard-swal-confirm', cancelButton: 'kbc-standard-swal-cancel', validationMessage: 'kbc-standard-swal-validation' },
    didOpen: () => {
      const popup = Swal.getPopup();
      const programmeSelect = popup?.querySelector<HTMLSelectElement>('#duplicate-programme');
      const cohortSelect = popup?.querySelector<HTMLSelectElement>('#duplicate-cohort');
      const groupSelect = popup?.querySelector<HTMLSelectElement>('#duplicate-group');
      const refreshCohorts = () => {
        const programme = liveProgrammes.find(item => curriculumProgrammeId(item) === programmeSelect?.value);
        if (!programme || !cohortSelect || !groupSelect) return;
        cohortSelect.innerHTML = cohortOptions(programme);
        groupSelect.innerHTML = '';
      };
      const refreshGroups = () => {
        if (groupSelect && cohortSelect) groupSelect.innerHTML = groupOptions(cohortSelect.value);
      };
      programmeSelect?.addEventListener('change', refreshCohorts);
      cohortSelect?.addEventListener('change', refreshGroups);
    },
    preConfirm: () => {
      const popup = Swal.getPopup();
      const programmeId = popup?.querySelector<HTMLSelectElement>('#duplicate-programme')?.value || '';
      const cohortId = popup?.querySelector<HTMLSelectElement>('#duplicate-cohort')?.value || '';
      const groupId = popup?.querySelector<HTMLSelectElement>('#duplicate-group')?.value || '';
      const programme = liveProgrammes.find(item => curriculumProgrammeId(item) === programmeId);
      const cohort = options.cohorts.find(item => item.id === cohortId);
      const group = options.groups.find(item => item.id === groupId);
      if (!programme || !cohort || !group || group.cohortId !== cohort.id || !curriculumProgrammeMatches(cohort, programme) || !curriculumProgrammeMatches(group, programme)) {
        Swal.showValidationMessage('Choose a valid Programme, Cohort and Group combination.');
        return false;
      }
      return { programme, cohort, group };
    },
  });
  if (!destination.isConfirmed || !destination.value) return null;
  const selected = destination.value as DuplicateDestination;
  // A standalone duplicate is new teaching content with an empty class and
  // calendar. Meeting sharing belongs to the explicit shared-delivery flow.
  const teams = await Swal.fire({
    title: 'New module start date',
    html: '<p style="margin:0 0 12px;text-align:left">Copy the module and its learning materials without learners, meeting participants or Teams meeting links. Assign learners and create new meetings on the copied module when it is ready.</p><div style="text-align:left;margin-top:12px"><label for="duplicate-start-date" style="font-weight:700">Start Date</label><input id="duplicate-start-date" type="date" class="swal2-input" style="width:100%;margin:4px 0"></div>',
    icon: 'question',
    width: 560,
    showCancelButton: true,
    confirmButtonText: 'Duplicate module',
    cancelButtonText: 'Back',
    reverseButtons: true,
    focusCancel: true,
    buttonsStyling: false,
    customClass: { popup: 'kbc-standard-swal-popup', title: 'kbc-standard-swal-title', htmlContainer: 'kbc-standard-swal-text', actions: 'kbc-standard-swal-actions', confirmButton: 'kbc-standard-swal-confirm', cancelButton: 'kbc-standard-swal-cancel', validationMessage: 'kbc-standard-swal-validation' },
    preConfirm: () => {
      const popup = Swal.getPopup();
      const startDate = popup?.querySelector<HTMLInputElement>('#duplicate-start-date')?.value || '';
      if (!startDate) {
        Swal.showValidationMessage('Choose the Start Date for the new module.');
        return false;
      }
      return { startDate };
    },
  });
  if (!teams.isConfirmed || !teams.value) return null;
  const teamsValue = teams.value as { startDate: string };
  return { ...selected, ...teamsValue };
}

export default function ModuleBuilder() {
  return <LearnerDirectoryProvider><ModuleBuilderContent /></LearnerDirectoryProvider>;
}

function ModuleBuilderContent() {
  const refreshAssignedLearners = useRefreshAssignedLearners();
  const learnerDirectory = useContext(LearnerDirectoryContext);
  const { auth } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedCreateScopeRef = useRef({
    programmeId: (searchParams.get('programme') || searchParams.get('programmeId') || '').trim(),
    programmeName: (searchParams.get('programmeName') || '').trim(),
    cohortId: (searchParams.get('cohort') || '').trim(),
    groupId: (searchParams.get('group') || '').trim(),
  });
  // Kept in the address with the filters (as `q`), so Back from a learner's
  // progress page returns to the catalogue exactly as it was left.
  const [search, setSearch] = useState(() => searchParams.get('q') || '');
  const [catalogueMode, setCatalogueMode] = useState<'active' | 'all' | 'free'>(() => {
    const requested = searchParams.get('catalogue');
    return requested === 'all' || requested === 'free' ? requested : 'active';
  });
  const allModules = catalogueMode === 'all';
  const freeCoursesOnly = catalogueMode === 'free';
  const [programmeFilter, setProgrammeFilter] = useState<string>(() => requestedCreateScopeRef.current.programmeName || 'All');
  // The delivery filters the Modules page used to carry. They read the module's
  // own deliveries rather than a second fetch of cohorts and groups, so the
  // cascade can never offer a cohort or group no module is actually delivered to.
  const [cohortFilter, setCohortFilter] = useState(() => searchParams.get('cohort') || '');
  const [groupFilter, setGroupFilter] = useState(() => searchParams.get('group') || '');
  const [tutorFilter, setTutorFilter] = useState(() => searchParams.get('tutor') || '');
  const [tutorProfiles, setTutorProfiles] = useState<CurriculumStaffProfile[]>([]);
  // A tutor is assigned where the rest of a delivery is edited: the module form
  // behind "Edit module", and the delivery workspace each delivery row opens.
  // Both run the same clash check and the same assignment notification, so the
  // catalogue no longer carries a third change-tutor drawer of its own.
  const [workingModule, setWorkingModule] = useState<ModuleCatalogueItem | null>(null);
  const videoFiles = usePendingVideoFiles(workingModule?.catalogueId || '');
  const { uploadSaved: uploadPendingVideos, clear: clearPendingVideos } = videoFiles;
  /**
   * The module as it is *right now*, readable from inside a callback that has
   * already started.
   *
   * The live merge reads the stored copy over the network and then folds it
   * into the reader's. Between those two moments the reader keeps typing, and a
   * merge that folded into the copy captured before the request would drop
   * every keystroke made while it was in the air -- the same out-of-order
   * overwrite the save path guards against, arriving by a different door.
   */
  const collaboration = useModuleCollaboration(workingModule?.catalogueId || '', () => { void liveSyncRef.current('live'); });
  const workingModuleRef = useRef<ModuleCatalogueItem | null>(null);
  workingModuleRef.current = workingModule;
  /**
   * The fetched session plan, for the same reason: the add/reuse/import
   * callbacks are declared above the state that holds it and run long after
   * the render that filled it. Null while it is still loading, which the
   * delivery-slot capacity reads as "fall back to the module's own pattern".
   */
  const sessionPlanRef = useRef<ModuleWeekSessionPlan | null>(null);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [focusedComponentId, setFocusedComponentId] = useState('');
  // Said when a link (the audit trail's "archived" row) names an item archived
  // out of this module: it is no longer on screen, so without this the reader
  // lands on its week and sees nothing of what they followed.
  const [archivedItemNotice, setArchivedItemNotice] = useState('');
  const [expandedWeekIds, setExpandedWeekIds] = useState<Set<string>>(new Set());
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [placementModule, setPlacementModule] = useState<ModuleFormTarget | null>(null);
  const [createOpen, setCreateOpen] = useState(() => searchParams.get('create') === '1');
  const [createFreeCourse, setCreateFreeCourse] = useState(false);
  const [movingFreeCourse, setMovingFreeCourse] = useState<ModuleCatalogueItem | null>(null);
  // Programme -> cohort -> group tree plus the holiday list: read only by the
  // module form, so it is fetched the first time that drawer opens rather than
  // on every Module Builder load.
  const [moduleFormScope, setModuleFormScope] = useState<{ cohorts: CurriculumCohort[]; groups: CurriculumGroup[]; holidays: CurriculumHoliday[] }>({ cohorts: [], groups: [], holidays: [] });
  const [openingModule, setOpeningModule] = useState<{ title: string; mode: 'builder' | 'settings' } | null>(null);
  const [openingModuleComplete, setOpeningModuleComplete] = useState(false);
  const [duplicatingModule, setDuplicatingModule] = useState<ModuleCatalogueItem | null>(null);
  const [duplicatingModuleComplete, setDuplicatingModuleComplete] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [sessionResultsOpen, setSessionResultsOpen] = useState(false);
  const [aiMaterialOpen, setAiMaterialOpen] = useState(false);
  const [deletingModuleId, setDeletingModuleId] = useState<string | null>(null);
  const [hiddenModuleIds, setHiddenModuleIds] = useState<Set<string>>(new Set());
  const [noticeAlert, setNoticeAlert] = useState<{ title: string; message: string; icon?: 'success' | 'warning'; downloadableModule?: ModuleCatalogueItem } | null>(null);
  const [lessonPickerWeekId, setLessonPickerWeekId] = useState<string | null>(null);
  const [reusePickerWeekId, setReusePickerWeekId] = useState<string | null>(null);
  const [weekTemplateImportOpen, setWeekTemplateImportOpen] = useState(false);
  // The Course structure rail's own Teams create dialog. Module-wide, not tied
  // to one live-session component, so it carries no component of its own.
  const [moduleTeamsMeetingOpen, setModuleTeamsMeetingOpen] = useState(false);
  const [restoreTeamsDataOpen, setRestoreTeamsDataOpen] = useState(false);
  const [replaceTeamsLinksOpen, setReplaceTeamsLinksOpen] = useState(false);
  const [ksbTarget, setKsbTarget] = useState<KsbTarget | null>(null);
  const [ksbMapModule, setKsbMapModule] = useState<ModuleBuilderListItem | null>(null);
  const [programmeKsbMap, setProgrammeKsbMap] = useState<ProgrammeKsbMapState | null>(null);
  const [ksbMapLoadingId, setKsbMapLoadingId] = useState<string | null>(null);
  const [programmeKsbLoading, setProgrammeKsbLoading] = useState(false);
  const [sessionKsbMappingOpen, setSessionKsbMappingOpen] = useState(false);
  const [learnerAssignmentTarget, setLearnerAssignmentTarget] = useState<LearnerAssignmentTarget | null>(null);
  // The card's "Learners (N)" comes from the module list, and that read is the
  // slow one -- it times out often enough that a save would otherwise leave the
  // badge showing the number from before it. The save already knows the new
  // figure, so it paints it here and the next successful list read takes over.
  const [learnerCountOverrides, setLearnerCountOverrides] = useState<Record<string, number>>({});
  const learnerAssignmentModuleIdRef = useRef('');
  const learnerRequestRef = useRef(0);
  const [learnerProgress, setLearnerProgress] = useState<{
    target: LearnerAssignmentTarget;
    impact: CurriculumScopeLearnerKsbImpactResponse;
    assignedLearners: CurriculumProgrammeAssignedLearner[];
  } | null>(null);
  const [dragState, setDragState] = useState<DragState>(null);
  const [standards, setStandards] = useState<CurriculumStandard[]>([]);
  const [standardsLoading, setStandardsLoading] = useState(false);
  const [storageVersion, setStorageVersion] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saveFailure, setSaveFailure] = useState<WorkspaceSaveFailure | null>(null);
  const [confirmingSave, setConfirmingSave] = useState(false);
  /**
   * Somebody else's save landed on the module this workspace is holding.
   *
   * With nothing unsaved the stored version is adopted silently -- there is no
   * decision to put to the reader -- and this stays null. With edits in the
   * workspace the two copies are merged instead: their weeks and components
   * arrive, the reader's stay, and this is the receipt.
   *
   * `notices` is one sentence per field they *both* changed, which is the only
   * case the reader has to know about; the reader's version is what survived
   * each one. An empty `notices` with a non-zero `adopted` is the quiet case --
   * work arrived and nothing of the reader's was in its way. `revision` is what
   * was seen, so the same write is not announced twice.
   */
  const [remoteUpdate, setRemoteUpdate] = useState<{ revision: string; notices: string[]; adopted: number } | null>(null);
  /**
   * Things this author and someone else both changed, waiting for the author
   * to choose. Nothing is saved over the other editor while any is open: the
   * ref is what the save path reads, the state is what the panel shows.
   */
  const [moduleConflicts, setModuleConflictsState] = useState<ModuleConflict[]>([]);
  const moduleConflictsRef = useRef<ModuleConflict[]>([]);
  const setModuleConflicts = useCallback((next: ModuleConflict[]) => {
    moduleConflictsRef.current = next;
    setModuleConflictsState(next);
  }, []);
  /**
   * When the live sync last asked the server for this module's structure.
   *
   * Every curriculum write in the estate reaches this tab as "something
   * changed" -- the epoch counter says that much and no more -- and a module
   * this size is a 175 KB rebuild. Without a floor, a colleague saving a
   * different programme repeatedly would have this workspace re-reading 222
   * components each time for a module nobody touched.
   */
  const liveSyncReadAtRef = useRef(0);
  /** The trailing half of that floor: a tick waiting for the cooldown to pass. */
  const liveSyncPendingRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** Read through a ref so the trailing tick runs today's callback, not the one that scheduled it. */
  const liveSyncRef = useRef<(trigger?: 'return' | 'live') => void | Promise<void>>(() => undefined);
  // A live read that arrived while a save was in flight, run once it settles.
  const liveSyncAfterSaveRef = useRef<'return' | 'live' | ''>('');
  // Module settings is open: its own save is read back by its onSaved as this
  // author's write, so a live read heard meanwhile waits for the drawer to close
  // rather than reporting that save as somebody else's.
  const placementOpenRef = useRef(false);
  const liveSyncAfterPlacementRef = useRef<'return' | 'live' | ''>('');
  /** The live merge, reachable from the save path that is declared above it. */
  const mergeStoredRef = useRef<(structureId: string) => Promise<boolean>>(async () => false);
  /**
   * Which live read is the newest one to have been started.
   *
   * The floor above keeps these 3s apart, but a forced structure rebuild can
   * take longer than that, so two can be in the air at once. Whichever replies
   * last would otherwise decide what the workspace holds -- and if that is the
   * older one, it reinstates the values the newer read had just corrected and
   * puts the workspace back onto a superseded revision. Only the newest read
   * applies; an older one that arrives late is dropped.
   */
  const liveSyncSequenceRef = useRef(0);
  // The state the in-flight save is carrying. Anything the reader types after
  // this is not in that request, which is what the footer has to be able to say.
  const [savingSnapshot, setSavingSnapshot] = useState('');
  const [saveStartedAt, setSaveStartedAt] = useState<number | null>(null);
  const [saveElapsedSeconds, setSaveElapsedSeconds] = useState(0);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  // Set alongside `actionMessage` only when the failure is one the same click can
  // just try again -- opening a module that timed out reading its structure.
  // Left null for every other action-failure banner, which have no single retry
  // step (a delete, an export) and are better dismissed than re-run blind.
  const [actionMessageRetry, setActionMessageRetry] = useState<(() => void) | null>(null);
  const deepLinkedModuleRef = useRef('');
  // `setSearchParams` and the editor state are scheduled independently. This
  // marks the short hand-off while a catalogue click adds its module param.
  const pendingModuleNavigationRef = useRef('');
  // Until the user drives a filter themselves the URL is read-only: the existing
  // programme deep link resolves an id into a name a beat later, and a sync that
  // deleted params it had not written would erase it before that happens.
  const filtersTouchedRef = useRef(false);
  const savedModuleSnapshotRef = useRef('');
  const saveRequestRef = useRef(0);
  /**
   * `saving`, readable from inside a callback that has already started.
   *
   * The state is a render away; the overlap guard cannot wait for it. Two saves
   * of the same module in flight at once is the race this exists to prevent --
   * whichever reply lands second would decide what the module is.
   */
  const savingRef = useRef(false);
  /**
   * The stored revision this workspace's copy was built from.
   *
   * Sent with every save. The backend refuses the write if the module has moved
   * since, so a tab that has been open while somebody else saved is told rather
   * than allowed to replace their weeks and components with its own.
   */
  const serverRevisionRef = useRef('');
  /**
   * The server's own copy of the module at `serverRevisionRef`, item by item
   * with the fingerprint it gave each one (moduleAuthoringData.serverCopyOf).
   * Sent with a save so the server can merge it with anyone else's save item
   * by item, and used by live sync to read only what changed.
   */
  const serverCopyRef = useRef<ServerStructureCopy | null>(null);
  /**
   * Week and component ids this workspace deleted in its own saves. Bringing
   * one of those back (undo) is this author's own decision; any other deleted
   * id a save names is refused by the server rather than silently restored.
   */
  const ownDeletedIdsRef = useRef<Set<string>>(new Set());
  /** Ids someone else deleted that the author chose to keep ("Keep mine"). */
  const explicitRestoreIdsRef = useRef<Set<string>>(new Set());
  /**
   * Whether the workspace may save without being asked.
   *
   * Only for a module whose stored structure this workspace actually read. A
   * local draft, or a module opened from the compact catalogue row, has weeks
   * that were fabricated rather than loaded -- saving those unprompted is the
   * accident `openModule`'s own guard exists to prevent. Also dropped after a
   * conflict: the payload in hand is the one the server just refused, and
   * re-sending it every time the reader types is noise at best.
   */
  const autoSaveArmedRef = useRef(false);
  const [autoSaveEnabled, setAutoSaveEnabled] = useState(false);
  const ksbImportInputRef = useRef<HTMLInputElement>(null);
  const ksbImportBusyRef = useRef(false);
  const moduleTemplateImportInputRef = useRef<HTMLInputElement>(null);
  // Both revalidate rather than skipCache. The request still goes to the network
  // every time, and every curriculum write calls invalidate_curriculum_cache() on
  // the backend, so a reload after a save still rebuilds and returns our write.
  // What it no longer does is send Cache-Control: no-cache on the *mount* read,
  // which forced a rebuild from Neon and cost these two ~9s and ~14s.
  const { modules, loading, error, reload } = useCurriculumModules({ compact: true, revalidate: true });
  const catalogueActivityKey = modules.map(module => [module.moduleCatalogueId || module.id, module.lastUpdated, module.startDate, module.endDate, module.sourceType].join(':')).join('|');
  const catalogueAccountScope = JSON.stringify([auth?.account?.id, auth?.account?.role, auth?.account?.access, auth?.tenant?.id]);
  const { activity: catalogueActivity, teamsMeetings, meetingsError, reloadMeetings } =
    useModuleCatalogueStatus(catalogueActivityKey, catalogueAccountScope, Boolean(workingModule));
  const { programmes: curriculumProgrammes } = useCurriculumProgrammes({ revalidate: true, visibility: 'all' });
  const programmeDesignUrl = useMemo(() => {
    const requested = (searchParams.get('programme') || searchParams.get('programmeId') || '').trim();
    if (!requested) return '';
    const programme = findByIdentifierThenName(
      curriculumProgrammes,
      requested,
      item => [item.id, item.sourceId, item.standard],
      item => [item.name],
      normaliseDeepLinkValue,
    );
    const programmeId = String(programme?.sourceId || programme?.id || requested).trim();
    return programmeId ? `/curriculum/programmes/${encodeURIComponent(programmeId)}?tab=modules` : '';
  }, [curriculumProgrammes, searchParams]);
  // KSB sets, standards and their derived labels only matter once something on
  // the page actually asks for KSB data: the build drawer, a card's KSB map, or
  // the programme-wide KSB map. The plain catalogue list never reads them, so
  // fetching them on every page load bought nothing but three wasted requests.
  const needsKsbData = Boolean(workingModule) || Boolean(ksbMapModule) || Boolean(programmeKsbMap);
  const { ksbSets, loading: ksbSetsLoading } = useCurriculumKsbSets({ all: true, enabled: needsKsbData });
  const liveCurriculumProgrammes = curriculumProgrammes;

  // Reuse of the week-builder component editor needs group options, rule-driven
  // points and a scope — sourced the same way the week builder does.
  const [componentGroupOptions, setComponentGroupOptions] = useState<GroupOption[]>([]);
  const [componentPointsByType, setComponentPointsByType] = useState<Partial<Record<ModuleComponentType, number>>>({});
  const componentPointsLoadedRef = useRef(false);
  useEffect(() => {
    // Only the build drawer's component editor reads this -- nothing on the
    // plain catalogue list does.
    if (!workingModule || componentPointsLoadedRef.current) return undefined;
    componentPointsLoadedRef.current = true;
    let active = true;
    fetchComponentPointsDefaults().then(map => { if (active) setComponentPointsByType(map); }).catch(() => {});
    return () => { active = false; };
  }, [workingModule]);
  useEffect(() => {
    let active = true;
    const norm = (value?: string) => String(value ?? '').trim().toLowerCase();
    loadCurriculumScope().then(({ groups, modules, programmes }) => {
      if (!active) return;
      // The picker only ever offers live programmes — an archived programme
      // has nothing left to deliver into, so its cohorts and groups would
      // just be dead ends in the dropdown.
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
      // Every group stays reachable here, not just this module's own programme:
      // a live-session component is routinely shared across a duplicated
      // module living in a *different* programme/cohort (same Teams link, two
      // cohorts), and "Assigned groups" is exactly where that other group is
      // picked to place the shared copy. Own-programme groups are only
      // surfaced first for convenience.
      const ownProgramme = liveGroups.filter(group => norm(group.programmeId) === norm(workingModule?.programmeId) || norm(group.programme) === norm(workingModule?.programmeName));
      const ownProgrammeIds = new Set(ownProgramme.map(group => group.id));
      const ordered = [...ownProgramme, ...liveGroups.filter(group => !ownProgrammeIds.has(group.id))];
      // A group's own `programme` name is blank on plenty of records — the raw
      // programmeId (e.g. "PROG-20260827123438706373") is meaningless to a
      // tutor, so resolve the readable name from the programme list instead,
      // the same id/sourceId keys `moduleBelongsToVisibleProgramme` matches on.
      const programmeNameByKey = new Map<string, string>();
      programmes.forEach(programme => {
        [programme.id, programme.sourceId, programme.name].forEach(key => {
          if (key && !programmeNameByKey.has(norm(key))) programmeNameByKey.set(norm(key), programme.name);
        });
      });
      const resolveProgrammeName = (group: typeof groups[number]) => (
        group.programme || programmeNameByKey.get(norm(group.programmeId)) || group.programmeId || ''
      );
      setComponentGroupOptions(ordered.map(group => ({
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
    }).catch(() => {});
    return () => { active = false; };
  }, [workingModule?.programmeId, workingModule?.programmeName]);

  // The cohort and group filters below list the records themselves, not only the
  // ones a module already reaches: a programme with two cohorts and no modules
  // must still show its two cohorts, or the filter contradicts every other page.
  // Load the delivery scope without downloading the overview's modules/KSBs.
  const [scopeCohorts, setScopeCohorts] = useState<CurriculumCohort[]>([]);
  const [scopeGroups, setScopeGroups] = useState<CurriculumGroup[]>([]);
  // Settled either way — a failed load must not hold the cascade below forever.
  const [scopeLoaded, setScopeLoaded] = useState(false);
  useEffect(() => {
    let active = true;
    fetchCurriculumDeliveryScope()
      .then((scope) => {
        if (!active) return;
        setScopeCohorts(scope.cohorts);
        setScopeGroups(scope.groups);
      })
      .catch(() => {})
      .finally(() => { if (active) setScopeLoaded(true); });
    return () => { active = false; };
  }, []);

  const catalogueModules = useMemo(() => {
    void storageVersion;
    const remoteModules = modules.map(module => curriculumModuleToCatalogue(module));
    return buildMasterModuleList(remoteModules, [])
      .filter(module => (
        !hiddenModuleIds.has(module.catalogueId)
        && moduleBelongsToVisibleProgramme(module, curriculumProgrammes)
      ))
      .map(module => (module.catalogueId in learnerCountOverrides
        ? { ...module, assignedLearnerCount: learnerCountOverrides[module.catalogueId] }
        : module));
  }, [modules, storageVersion, hiddenModuleIds, curriculumProgrammes, learnerCountOverrides]);

  // A successful list read is the authority again, so the save-time figure is
  // dropped. A failed one never replaces `modules`, which is what keeps the
  // painted count on screen instead of reverting to the stale one.
  useEffect(() => {
    setLearnerCountOverrides(previous => (Object.keys(previous).length ? {} : previous));
  }, [modules]);

  const programmeOptions = useMemo(() => {
    const byName = new Map<string, string>();
    curriculumProgrammes
      // `curriculumProgrammes` is fetched with visibility 'all' so archived
      // programmes stay resolvable elsewhere (naming an already-archived
      // module's programme) — but the filter itself should only ever offer
      // programmes still open for delivery.
      .filter(programme => !programme.isArchived && programme.status !== 'archived')
      .forEach(programme => {
        const name = String(programme.name || programme.sourceId || programme.id || '').trim();
        if (!name) return;
        byName.set(normaliseDeepLinkValue(name) || name.toLowerCase(), name);
      });
    return ['All', ...Array.from(byName.values()).sort((a, b) => a.localeCompare(b))];
  }, [curriculumProgrammes]);

  const programmeLookup = useMemo(() => {
    const lookup = new Map<string, { id: string; name: string }>();
    curriculumProgrammes.forEach(programme => {
      const id = String(programme.id || programme.sourceId || programme.name || '').trim();
      const name = String(programme.name || programme.sourceId || programme.id || '').trim();
      if (!id || !name) return;
      [programme.name, programme.id, programme.sourceId].forEach(value => {
        const key = normaliseDeepLinkValue(value);
        if (key) lookup.set(key, { id, name });
      });
    });
    catalogueModules.forEach(module => {
      const id = String(module.programmeId || '').trim();
      const name = String(module.programmeName || '').trim();
      const key = normaliseDeepLinkValue(name);
      if (id && name && key && !lookup.has(key)) lookup.set(key, { id, name });
    });
    return lookup;
  }, [catalogueModules, curriculumProgrammes]);

  const resolveProgrammeIdentity = useCallback((programmeName: string, fallbackId = '') => {
    const cleanedName = String(programmeName || '').trim() || 'Unassigned programme';
    const matched = programmeLookup.get(normaliseDeepLinkValue(cleanedName));
    return {
      programmeName: matched?.name || cleanedName,
      programmeId: matched?.id || fallbackId || cleanedName,
    };
  }, [programmeLookup]);

  const initialKsbSourceId = useMemo(() => {
    const selectedSource = cleanKsbSourceId(workingModule?.ksbProfileSourceId);
    if (selectedSource && ksbSourceMatchesModule(selectedSource, ksbSets, standards, workingModule, curriculumProgrammes)) return selectedSource;
    const ksbSet = ksbSetForModule(ksbSets, workingModule, curriculumProgrammes);
    if (ksbSet) return ksbSetSourceId(ksbSet);
    const standard = standardForModule(standards, workingModule, curriculumProgrammes);
    return standard ? ksbStandardSourceId(standard) : '';
  }, [curriculumProgrammes, ksbSets, standards, workingModule]);

  const ksbSourceLabels = useMemo(() => ksbSourceLabelMap(standards, ksbSets), [ksbSets, standards]);

  const ksbProfileOptions = useMemo(() => (
    ksbSourceOptions(ksbSets, standards)
  ), [ksbSets, standards]);
  const workspaceKsbProfileValue = useMemo(() => {
    const selectedSource = cleanKsbSourceId(workingModule?.ksbProfileSourceId);
    if (selectedSource && ksbSourceMatchesModule(selectedSource, ksbSets, standards, workingModule, curriculumProgrammes)) return selectedSource;
    const matchingProfile = ksbSetForModule(ksbSets, workingModule, curriculumProgrammes);
    if (matchingProfile) return ksbSetSourceId(matchingProfile);
    const matchingStandard = standardForModule(standards, workingModule, curriculumProgrammes);
    return matchingStandard ? ksbStandardSourceId(matchingStandard) : '';
  }, [curriculumProgrammes, ksbSets, standards, workingModule]);

  // The KSBs the module's selected source actually offers — the profile the
  // ChatGPT prompt pins its mapping to. Resolved the same way the Add-KSB picker
  // resolves its options, so the prompt lists exactly what can be mapped.
  const workspaceKsbProfileEntries = useMemo<KsbProfileEntry[]>(() => {
    const sourceId = workspaceKsbProfileValue;
    if (!sourceId) return [];
    if (sourceId.startsWith('standard:')) {
      const standard = standards.find(item => ksbSourceIdsMatch(ksbStandardSourceId(item), sourceId));
      return standard ? standardToKsbOptions(standard).map(({ code, description, type }) => ({ code, description, type })) : [];
    }
    const set = ksbSets.find(item => ksbSourceIdsMatch(ksbSetSourceId(item), sourceId));
    return set ? flattenKsbEntries(set.ksbs).map(({ code, description, type }) => ({ code, description, type })) : [];
  }, [ksbSets, standards, workspaceKsbProfileValue]);

  const ksbMappingPrompt = useMemo(
    () => buildKsbMappingPrompt({ title: workingModule?.title || '', profile: workspaceKsbProfileEntries }),
    [workingModule?.title, workspaceKsbProfileEntries],
  );

  // The module's programme and KSB source, read off the delivery it is used in.
  // A second branch used to override both from query parameters the structure
  // wizard put on the URL; with the wizard gone the delivery is the only source.
  const resolveModuleScopeLock = useCallback((module: ModuleCatalogueItem | ModuleBuilderListItem): ModuleScopeLock => {
    const usage = deliveryUsageForModuleScope(module as ModuleBuilderListItem, programmeFilter, curriculumProgrammes);
    const rawProgrammeName = usage?.programme || module.programmeName || module.sourceModule?.programme || '';
    const rawProgrammeId = usage?.programmeId || module.programmeId || module.sourceModule?.programmeId || '';
    const programmeIdentity = resolveProgrammeIdentity(rawProgrammeName, String(rawProgrammeId || ''));
    const programmeRecord = programmeForScope(curriculumProgrammes, [
      programmeIdentity.programmeId,
      programmeIdentity.programmeName,
      rawProgrammeId,
      rawProgrammeName,
    ]);
    const programmeKsbSourceId = cleanKsbSourceId(programmeRecord?.ksbProfileSourceId);
    const scopedModule = {
      ...module,
      programmeName: programmeIdentity.programmeName,
      programmeId: programmeIdentity.programmeId,
      ksbProfileSourceId: programmeKsbSourceId || module.ksbProfileSourceId,
    } as ModuleCatalogueItem;
    const matchingProfile = ksbSetForModule(ksbSets, scopedModule, curriculumProgrammes);
    const matchingStandard = standardForModule(standards, scopedModule, curriculumProgrammes);
    const ksbSourceId = programmeKsbSourceId || (matchingProfile ? ksbSetSourceId(matchingProfile) : matchingStandard ? ksbStandardSourceId(matchingStandard) : cleanKsbSourceId(module.ksbProfileSourceId));
    const ksbSourceLabel = ksbSourceLabels[ksbSourceId] || ksbSourceLabels[`profile:${ksbSourceId}`] || ksbSourceLabels[`standard:${ksbSourceId}`] || ksbSourceId;
    const locked = Boolean(
      programmeIdentity.programmeName
      && programmeIdentity.programmeName !== 'Unassigned programme'
      && (usage || programmeRecord || matchingProfile || matchingStandard),
    );
    return {
      programmeId: programmeIdentity.programmeId,
      programmeName: programmeIdentity.programmeName,
      ksbSourceId,
      ksbSourceLabel,
      locked,
    };
  }, [curriculumProgrammes, ksbSets, ksbSourceLabels, programmeFilter, resolveProgrammeIdentity, standards]);

  const workingModuleScopeLock = useMemo(
    () => (workingModule ? resolveModuleScopeLock(workingModule) : null),
    [resolveModuleScopeLock, workingModule],
  );

  /**
   * The module sits under an archived programme and is still visible, so the
   * backend refuses its structure save.
   *
   * Same rule as `archived_programme_module_edit_error` on the server, which is
   * what actually enforces it -- this only stops someone authoring a whole
   * module before the Save tells them. Saving would re-derive
   * `is_programme_deleted` from the archived programme and withdraw the module
   * from every list, which is the "I edited it and it vanished" report.
   *
   * A module that is ALREADY withdrawn is deliberately left editable: moving it
   * onto a live programme is how it is brought back, and locking it would
   * strand it. `useCurriculumProgrammes` is read with `visibility: 'all'` here,
   * so the archived programme is in the list to be recognised at all.
   */
  const workingModuleProgrammeArchived = useMemo(() => {
    if (!workingModule) return false;
    if (workingModule.isProgrammeDeleted) return false;
    const programme = programmeForScope(curriculumProgrammes, [
      workingModule.programmeId,
      workingModule.programmeName,
      workingModule.sourceModule?.programmeId,
      workingModule.sourceModule?.programme,
    ]);
    return Boolean(programme) && programmeRecordArchived(programme);
  }, [curriculumProgrammes, workingModule]);

  // "Module settings" used to reopen the structure wizard on its Modules step
  // just to move a module between programmes, cohorts and groups. That is the
  // same job the Add-module drawer does, so it opens that instead.
  const openPlacementForm = useCallback((module: ModuleCatalogueItem) => {
    setSettingsOpen(false);
    const target = moduleFormTargetFromCatalogue(
      module,
      deliveryUsageForModuleScope(module as ModuleBuilderListItem, programmeFilter, curriculumProgrammes),
    );
    placementOpenRef.current = true;
    setPlacementModule(target);
  }, [curriculumProgrammes, programmeFilter]);

  const closePlacementForm = useCallback(() => {
    placementOpenRef.current = false;
    setPlacementModule(null);
    const deferred = liveSyncAfterPlacementRef.current;
    liveSyncAfterPlacementRef.current = '';
    // After the drawer's onSaved has started its own read (it runs in the same
    // tick as this close), so this one finds the module already up to date.
    if (deferred) setTimeout(() => { void liveSyncRef.current(deferred); }, 0);
  }, []);

  // The copy this workspace last agreed on with the server: what Module
  // settings' PATCH will resize, so the drawer can say what that does first.
  const storedStructureForPlacement = useCallback((): ModuleCatalogueItem | null => {
    try {
      return savedModuleSnapshotRef.current ? JSON.parse(savedModuleSnapshotRef.current) as ModuleCatalogueItem : null;
    } catch {
      return null;
    }
  }, []);

  const moduleFormOpen = createOpen || Boolean(placementModule);
  const moduleFormScopeLoadedRef = useRef(false);
  useEffect(() => {
    if (!moduleFormOpen || moduleFormScopeLoadedRef.current) return undefined;
    let active = true;
    void Promise.all([
      fetchCurriculumDeliveryScope().catch(() => null),
      fetchCurriculumHolidays().catch(() => [] as CurriculumHoliday[]),
    ]).then(([overview, holidays]) => {
      if (!active) return;
      moduleFormScopeLoadedRef.current = true;
      setModuleFormScope({
        cohorts: overview?.cohorts || [],
        groups: overview?.groups || [],
        holidays,
      });
    });
    return () => { active = false; };
  }, [moduleFormOpen]);

  // The ticked holidays, read as soon as a module is open rather than waiting
  // for the Edit module drawer.
  //
  // The Course structure rail names the closure that moved a session, and the
  // name is looked up from these rows -- so while they were only fetched with
  // the drawer's picker scope, every clash in the rail read "blocked by a
  // holiday closure" instead of naming the holiday, on a page where the drawer
  // is usually never opened at all.
  const moduleHolidaysLoadedRef = useRef(false);
  const holidayScopeWanted = moduleFormOpen || Boolean(workingModule);
  useEffect(() => {
    if (!holidayScopeWanted || moduleHolidaysLoadedRef.current) return undefined;
    let active = true;
    moduleHolidaysLoadedRef.current = true;
    void fetchCurriculumHolidays()
      .then(holidays => { if (active) setModuleFormScope(current => ({ ...current, holidays })); })
      // Left unloaded rather than remembered as empty: a failed read must not
      // make every clash below read as an unnamed one for the rest of the visit.
      .catch(() => { moduleHolidaysLoadedRef.current = false; });
    return () => { active = false; };
  }, [holidayScopeWanted]);

  const closeCreateDrawer = useCallback(() => {
    setCreateOpen(false);
    setCreateFreeCourse(false);
    setSearchParams(previous => {
      const next = new URLSearchParams(previous);
      next.delete('create');
      return next;
    }, { replace: true });
  }, [setSearchParams]);

  const requestedHierarchy = requestedCreateScopeRef.current;
  const hierarchyProgramme = useMemo(() => {
    // Tried in this order, and each candidate is spent against every programme's
    // ids before any programme's name is considered. Collapsing all three into
    // one key set let the weakest candidate (the name-shaped filter) claim a
    // programme that the stronger one (the id) named outright.
    const candidates = [
      requestedHierarchy.programmeId,
      requestedHierarchy.programmeName,
      programmeFilter === 'All' ? '' : programmeFilter,
    ];
    for (const candidate of candidates) {
      const match = findByIdentifierThenName(
        curriculumProgrammes,
        candidate,
        programme => [programme.id, programme.sourceId, programme.standard],
        programme => [programme.name],
        normaliseDeepLinkValue,
      );
      if (match) return match;
    }
    return null;
  }, [curriculumProgrammes, programmeFilter, requestedHierarchy.programmeId, requestedHierarchy.programmeName]);
  const hierarchyCohort = useMemo(() => {
    // Cohort names repeat across programmes ("October 2026"), so the id has to
    // be spent across every cohort before any name is tried.
    return findByIdentifierThenName(
      moduleFormScope.cohorts,
      requestedHierarchy.cohortId || cohortFilter,
      cohort => [cohort.id],
      cohort => [cohort.name],
      normaliseDeepLinkValue,
    ) || null;
  }, [cohortFilter, moduleFormScope.cohorts, requestedHierarchy.cohortId]);
  const hierarchyGroup = useMemo(() => {
    // Group names repeat harder than cohort names do ("G1", "Group A").
    return findByIdentifierThenName(
      moduleFormScope.groups,
      requestedHierarchy.groupId || groupFilter,
      group => [group.id],
      group => [group.name],
      normaliseDeepLinkValue,
    ) || null;
  }, [groupFilter, moduleFormScope.groups, requestedHierarchy.groupId]);

  const catalogueHierarchy = useMemo(() => {
    const programmeId = String(hierarchyProgramme?.sourceId || hierarchyProgramme?.id || requestedHierarchy.programmeId || '').trim();
    const programmeName = String(
      hierarchyProgramme?.name
      || requestedHierarchy.programmeName
      || (programmeFilter === 'All' ? requestedHierarchy.programmeId : programmeFilter)
      || '',
    ).trim();
    if (!programmeName) return null;
    return {
      programme: { label: programmeName, href: programmeId ? `/curriculum/programmes/${encodeURIComponent(programmeId)}?tab=modules` : '' },
      cohort: hierarchyCohort ? { label: hierarchyCohort.name, href: `/curriculum/cohorts/${encodeURIComponent(hierarchyCohort.id)}` } : undefined,
      group: hierarchyGroup ? { label: hierarchyGroup.name, href: namedCurriculumWorkspacePath('groups', hierarchyGroup.id, hierarchyGroup.name) } : undefined,
      current: 'Modules',
    };
  }, [hierarchyCohort, hierarchyGroup, hierarchyProgramme, programmeFilter, requestedHierarchy.programmeId, requestedHierarchy.programmeName]);

  const workingHierarchy = useMemo(() => {
    if (!workingModule) return null;
    const usage = deliveryUsageForModuleScope(workingModule as ModuleBuilderListItem, programmeFilter, curriculumProgrammes)
      || moduleDeliveryUsageFallback(workingModule as ModuleBuilderListItem);
    const programmeIdentity = resolveProgrammeIdentity(usage.programme || workingModule.programmeName, usage.programmeId || workingModule.programmeId);
    return {
      programme: programmeIdentity.programmeName && programmeIdentity.programmeName !== 'Unassigned programme'
        ? { label: programmeIdentity.programmeName, href: `/curriculum/programmes/${encodeURIComponent(programmeIdentity.programmeId)}?tab=modules` }
        : undefined,
      cohort: usage.cohort ? { label: usage.cohort, href: usage.cohortId ? `/curriculum/cohorts/${encodeURIComponent(usage.cohortId)}` : '' } : undefined,
      group: usage.group ? { label: usage.group, href: usage.groupId ? namedCurriculumWorkspacePath('groups', usage.groupId, usage.group) : '' } : undefined,
      current: workingModule.title,
    };
  }, [curriculumProgrammes, programmeFilter, resolveProgrammeIdentity, workingModule]);

  // Scope + module-scoped uploader passed to the shared week-builder editor.
  const weekScopeForModule = useMemo<WeekScope>(() => ({
    courseType: 'paid',
    programmeId: workingModule?.programmeId || '',
    programmeName: workingModule?.programmeName || '',
    moduleName: workingModule?.title || '',
    groupName: workingModule?.group || '',
  }), [workingModule?.programmeId, workingModule?.programmeName, workingModule?.title, workingModule?.group]);
  const uploadComponentForModule = useCallback<WeekComponentUploader>(
    (componentId, file, componentType, topicResource) => uploadComponentResource({ moduleCatalogueId: workingModule?.catalogueId || '', componentId, componentType, file, topicResource }),
    [workingModule?.catalogueId],
  );


  // Staff data is optional. The catalogue must still render if it is unavailable.
  useEffect(() => {
    const controller = new AbortController();
    fetchCurriculumTutors(controller.signal)
      .then(profiles => setTutorProfiles(profiles))
      .catch(() => {});
    return () => controller.abort();
  }, []);

  const deliveryUsages = useMemo(
    () => catalogueModules.flatMap(module => module.deliveryUsages || []),
    [catalogueModules],
  );

  /**
   * The cohorts of the programme in the filter, whether or not a module reaches
   * them. The deliveries are folded in afterwards so a module scoped to a cohort
   * the overview does not carry still gets an option to be found by — but they
   * are no longer the only source, which is what made a programme with two
   * cohorts and no modules report "no cohorts".
   */
  const cohortFilterOptions = useMemo(() => {
    // The catalogue filter follows the delivery hierarchy. Showing every
    // cohort before its programme is chosen makes it possible to assemble an
    // impossible Programme / Cohort / Group combination.
    if (programmeFilter === 'All') return [];
    const options = new Map<string, string>();
    scopeCohorts
      .filter(cohort => recordMatchesProgrammeFilter(cohort.programme, cohort.programmeId, programmeFilter, curriculumProgrammes))
      .forEach(cohort => {
        const value = deliveryFilterValue(cohort.id, cohort.name);
        if (value) options.set(value, cleanModuleMeta(cohort.name) || value);
      });
    deliveryUsages
      .filter(usage => usageMatchesProgrammeFilter(usage, programmeFilter, curriculumProgrammes))
      .forEach(usage => {
        const value = deliveryFilterValue(usage.cohortId, usage.cohort);
        if (value && !options.has(value)) options.set(value, cleanModuleMeta(usage.cohort) || value);
      });
    return Array.from(options, ([value, label]) => ({ value, label })).sort((a, b) => a.label.localeCompare(b.label));
  }, [curriculumProgrammes, deliveryUsages, programmeFilter, scopeCohorts]);

  /** The groups of the programme and cohort in the filter, on the same terms. */
  const groupFilterOptions = useMemo(() => {
    // A group is always owned by one cohort, so it is not a meaningful filter
    // until both of its parents have been selected.
    if (programmeFilter === 'All' || !cohortFilter) return [];
    const options = new Map<string, string>();
    scopeGroups
      .filter(group => (
        recordMatchesProgrammeFilter(group.programme, group.programmeId, programmeFilter, curriculumProgrammes)
        && deliveryFilterMatches(cohortFilter, group.cohortId, group.cohort)
      ))
      .forEach(group => {
        const value = deliveryFilterValue(group.id, group.name);
        if (value) options.set(value, cleanModuleMeta(group.name) || value);
      });
    deliveryUsages
      .filter(usage => (
        usageMatchesProgrammeFilter(usage, programmeFilter, curriculumProgrammes)
        && deliveryFilterMatches(cohortFilter, usage.cohortId, usage.cohort)
      ))
      .forEach(usage => {
        const value = deliveryFilterValue(usage.groupId, usage.group);
        if (value && !options.has(value)) options.set(value, cleanModuleMeta(usage.group) || value);
      });
    return Array.from(options, ([value, label]) => ({ value, label })).sort((a, b) => a.label.localeCompare(b.label));
  }, [cohortFilter, curriculumProgrammes, deliveryUsages, programmeFilter, scopeGroups]);

  /** Every tutor who could be assigned: the staff roster plus anyone already on a delivery. */
  const tutorNames = useMemo(() => {
    const names = new Set<string>();
    tutorProfiles.forEach(profile => {
      const name = tutorDisplayName(profile.name) || tutorDisplayName(profile.email);
      if (name) names.add(name);
    });
    deliveryUsages.forEach(usage => { if (usage.tutor) names.add(usage.tutor); });
    return Array.from(names).sort((a, b) => a.localeCompare(b));
  }, [deliveryUsages, tutorProfiles]);

  // Drop a child filter its parent no longer contains, so the cascade can never
  // show a contradictory Programme / Cohort / Group combination. Held until the
  // cohort and group records have landed: until then the options are the
  // deliveries alone, and a deep link to a cohort with no modules would be
  // thrown away a beat before the option that justifies it arrives.
  // The programme option the address names, '' until the options can answer.
  const requestedProgramme = (searchParams.get('programme') || searchParams.get('programmeId') || '').trim();
  const requestedProgrammeOption = useMemo(() => {
    if (!requestedProgramme) return '';
    const requestedNormalised = normaliseDeepLinkValue(requestedProgramme);
    // The Programme workspace links with a canonical id, not a name, so resolve
    // the id back to its programme before matching the (name-based) options.
    const byIdentifier = findByIdentifierThenName(
      curriculumProgrammes,
      requestedProgramme,
      programme => [programme.id, programme.sourceId, programme.standard],
      programme => [programme.name],
      normaliseDeepLinkValue,
    );
    const resolvedName = normaliseDeepLinkValue(byIdentifier?.name);
    return programmeOptions.find(option => (
      option !== 'All' && (
        option === requestedProgramme
        || normaliseDeepLinkValue(option) === requestedNormalised
        || (Boolean(resolvedName) && normaliseDeepLinkValue(option) === resolvedName)
      )
    )) || '';
  }, [curriculumProgrammes, programmeOptions, requestedProgramme]);
  // Also held while the address still names a programme the filter has not
  // taken yet: with no programme chosen there are no cohort options, and a
  // return to the catalogue would lose its cohort and group a beat before the
  // programme they belong to is restored. Once everything has loaded and the
  // name matches nothing, the check runs as before.
  const programmeRestorePending = programmeFilter === 'All'
    && !filtersTouchedRef.current
    && Boolean(requestedProgramme)
    && (loading || !curriculumProgrammes.length || Boolean(requestedProgrammeOption));
  useEffect(() => {
    if (!scopeLoaded || programmeRestorePending) return;
    if (cohortFilter && !cohortFilterOptions.some(option => option.value === cohortFilter)) setCohortFilter('');
  }, [cohortFilter, cohortFilterOptions, programmeRestorePending, scopeLoaded]);
  useEffect(() => {
    if (!scopeLoaded || programmeRestorePending) return;
    if (groupFilter && !groupFilterOptions.some(option => option.value === groupFilter)) setGroupFilter('');
  }, [groupFilter, groupFilterOptions, programmeRestorePending, scopeLoaded]);

  useEffect(() => {
    if (!filtersTouchedRef.current) return;
    const next = new URLSearchParams(searchParams);
    // The current filter replaces every programme alias accepted by deep links.
    // Leaving these behind would restore a cleared programme after a reload.
    next.delete('programmeId');
    next.delete('programmeName');
    ([
      ['programme', programmeFilter === 'All' ? '' : programmeFilter],
      ['cohort', cohortFilter],
      ['group', groupFilter],
      ['tutor', tutorFilter],
      ['q', search],
      ['catalogue', catalogueMode === 'active' ? '' : catalogueMode],
    ] as const).forEach(([key, value]) => { if (value) next.set(key, value); else next.delete(key); });
    if (next.toString() !== searchParams.toString()) setSearchParams(next, { replace: true });
  }, [catalogueMode, cohortFilter, groupFilter, programmeFilter, search, searchParams, setSearchParams, tutorFilter]);

  const changeFilter = useCallback((apply: () => void) => {
    filtersTouchedRef.current = true;
    apply();
  }, []);

  const teamsByModule = useMemo(() => {
    const map = new Map<string, CurriculumTeamsMeetingSummary>();
    teamsMeetings.forEach(summary => {
      const key = normaliseDeepLinkValue(summary.moduleCatalogueId);
      if (key) map.set(key, summary);
    });
    return map;
  }, [teamsMeetings]);

  const deliveryFiltersActive = Boolean(cohortFilter || groupFilter || tutorFilter);

  const searchMatchingModules = catalogueModules.filter(module => {
    const text = `${module.title} ${module.catalogueId} ${module.programmeName} ${moduleIdentityText(module)} ${moduleDeliverySearchText(module)}`.toLowerCase();
    return !search || text.includes(search.toLowerCase());
  });
  const matchingModules = searchMatchingModules.filter(module => {
    if (programmeFilter !== 'All' && !moduleBelongsToProgrammeFilter(module, programmeFilter, curriculumProgrammes)) return false;
    // A delivery filter is a question about deliveries, so a module qualifies
    // only when one single delivery answers all of them at once -- never one
    // delivery for the cohort and a different one for the tutor.
    if (!deliveryFiltersActive) return true;
    return (module.deliveryUsages || []).some(usage => (
      deliveryFilterMatches(cohortFilter, usage.cohortId, usage.cohort)
      && deliveryFilterMatches(groupFilter, usage.groupId, usage.group)
      && (!tutorFilter || normaliseDeepLinkValue(usage.tutor) === normaliseDeepLinkValue(tutorFilter))
    ));
  });
  const activeModules = matchingModules.filter(module => catalogueModuleActive(catalogueActivity.data?.[module.catalogueId], catalogueActivity.today));
  // Standalone courses have no delivery scope or live-teaching requirement.
  // Keep delivery filters for returning to the module catalogue, but don't
  // apply them to this view of independent courses.
  const freeCourses = searchMatchingModules.filter(module => module.isFreeCourse);
  const filtered = freeCoursesOnly ? freeCourses : allModules ? matchingModules : activeModules;

  const deliveryStats = useMemo(() => ({
    deliveries: deliveryUsages.length,
    withTutor: deliveryUsages.filter(usage => Boolean(usage.tutor)).length,
    sessions: deliveryUsages.reduce((total, usage) => total + (usage.sessions || 0), 0),
    teams: teamsMeetings.length,
  }), [deliveryUsages, teamsMeetings]);

  const published = catalogueModules.filter(module => module.status === 'published').length;
  const draftCount = catalogueModules.filter(module => module.status === 'draft').length;
  const totalComponents = catalogueModules.reduce((total, module) => total + (module.lessonCount || 0), 0);

  const selectedWeek = workingModule?.weekStructure.find(week => week.id === selection?.weekId) || null;
  const selectedComponent =
    selection?.kind === 'component'
      ? selectedWeek?.components.find(component => component.id === selection.componentId) || null
      : null;
  const ksbMapDisplayModule = useMemo(() => {
    if (!ksbMapModule || !workingModule) return ksbMapModule;
    const requestedId = moduleStructureIdentifier(ksbMapModule);
    const workingId = moduleStructureIdentifier(workingModule);
    if (!requestedId || requestedId !== workingId) return ksbMapModule;
    return {
      ...ksbMapModule,
      ...workingModule,
      deliveryUsages: ksbMapModule.deliveryUsages,
    };
  }, [ksbMapModule, workingModule]);
  // Serialising the whole module is the dirty check, the auto-save trigger and
  // the "is this still what we sent" comparison, so it is done once per render
  // rather than three times.
  const pointDrafts = useWeekPointDrafts(workingModule?.catalogueId || workingModule?.id || '', workingModule?.weekStructure.map(week => week.id) || []);
  const { save: savePointDrafts, discard: discardPointDrafts, update: updatePointDrafts, signature: pointDraftSignature } = pointDrafts;
  const workingModuleSnapshot = useMemo(() => moduleSnapshot(workingModule), [workingModule]);
  const hasUnsavedWorkingModuleChanges = hasAuthoredModuleChanges(workingModule, savedModuleSnapshotRef.current)
    || videoFiles.hasPending || Boolean(pointDraftSignature);
  const workspaceSaveSnapshot = workingModuleSnapshot + pointDraftSignature;
  const workspaceSaveStatus: WorkspaceSaveStatus = workingModuleProgrammeArchived
    ? 'locked'
    : saving
      ? (confirmingSave ? 'checking' : savingSnapshot && workingModuleSnapshot !== savingSnapshot ? 'saving-more' : 'saving')
      : saveFailure?.kind === 'conflict'
        ? 'conflict'
        : saveFailure?.kind === 'unconfirmed'
          ? 'unconfirmed'
        : saveFailure
          ? 'failed'
          : !hasUnsavedWorkingModuleChanges
            ? 'saved'
            : autoSaveEnabled ? 'pending' : 'manual';

  const finishLoadingProgress = useCallback(async (markComplete: (value: boolean) => void) => {
    markComplete(true);
    await new Promise(resolve => window.setTimeout(resolve, 120));
  }, []);

  const openModule = useCallback(async (
    module: ModuleCatalogueItem,
    openSettings = false,
    historyMode: 'replace' | 'push' = 'replace',
  ) => {
    const structureId = moduleStructureIdentifier(module);
    setOpeningModule({ title: module.title, mode: openSettings ? 'settings' : 'builder' });
    setOpeningModuleComplete(false);
    setActionMessage(null);
    setActionMessageRetry(null);
    setNoticeAlert(null);
    try {
      // Check with the server on every open. Its write-invalidated cache carries
      // the payload's own revision, which the save guard checks before writing.
      const remote = structureId ? await loadModuleStructure(structureId, { revalidate: true }) : null;
      // A stored module whose structure could not be read must not be opened.
      // `getDefaultStructure` below fabricates empty week shells for a module
      // that arrives without weeks -- right for a brand new draft, catastrophic
      // here, because the catalogue row is compact (it carries no weeks at all)
      // and the first save would replace every authored week and component with
      // the fabricated blanks while reporting itself as saved.
      if (structureId && !remote) {
        setActionMessage(
          `${module.title} could not be opened: its saved weeks and components could not be read. `
          + 'Reload the page and try again - do not rebuild it here, or the save would overwrite what is stored.',
        );
        return;
      }
      const loadedBase = remote
        ? {
            ...module,
            ...remote,
            // Each count keeps to its own field. Cross-falling-back between them
            // is what let a delivery-multiplied session total surface as the
            // module's week count (and vice versa) after a reload.
            sessionsNumber: remote.sessionsNumber || module.sessionsNumber,
            weeks: remote.weeks || module.weeks,
            sourceModule: module.sourceModule || remote.sourceModule,
          }
        : module;
      const base = getDefaultStructure(loadedBase);
      const scopeLock = resolveModuleScopeLock(base);
      const scopedBase = {
        ...base,
        programmeId: scopeLock.programmeId || base.programmeId,
        programmeName: scopeLock.programmeName || base.programmeName,
        ksbProfileSourceId: scopeLock.ksbSourceId || base.ksbProfileSourceId,
      } as ModuleBuilderListItem;
      scopedBase.deliveryUsages = (module as ModuleBuilderListItem).deliveryUsages;
      let next = recalculateModule(scopedBase);
      if (moduleNeedsTeamsRestore(next)) {
        try {
          const restored = await restoreModuleTeamsMeeting(next.catalogueId);
          if (restored.module) {
            next = recalculateModule({ ...next, ...restored.module, sourceModule: next.sourceModule || restored.module.sourceModule });
          }
        } catch (err) {
          console.warn('No saved Teams data could be restored for this module.', err);
        }
      }
      const deepLinkTarget = moduleBuilderDeepLinkTarget(next, new URLSearchParams(window.location.search));
      savedModuleSnapshotRef.current = moduleSnapshot(next);
      // The version every save from here on is measured against. It came with
      // the structure that was just read, so a save based on this copy is
      // accepted only while the module is still that copy.
      serverRevisionRef.current = next.structureRevision || '';
      // The server's own copy of that version. A Teams restore above moves the
      // revision past it, and a save then simply leaves it out.
      serverCopyRef.current = serverCopyOf(remote);
      ownDeletedIdsRef.current = new Set();
      explicitRestoreIdsRef.current = new Set();
      setModuleConflicts([]);
      // This read IS the latest version, so any notice about one left over from
      // the module before this has nothing left to announce. The live-sync
      // cooldown is deliberately NOT armed here: the first write this workspace
      // hears after opening is the one worth looking at immediately.
      setRemoteUpdate(null);
      // Armed only for a module whose stored structure was actually read back.
      // Anything else is a fabricated shell -- see the guard above, which is the
      // same reason spelt out for the manual save.
      autoSaveArmedRef.current = Boolean(remote);
      autoSaveAttemptRef.current = '';
      // Opening a module is where the default applies: a workspace left saving
      // itself does not carry that into the next module the reader opens.
      setAutoSaveEnabled(false);
      setSaveFailure(null);
      // The workspace is a place, so the address bar has to name it. Without
      // this the module lived in component state alone: a browser reload -- or
      // Back, or restoring the tab -- landed on the catalogue, and a person who
      // had been authoring for an hour was shown a module list instead of their
      // module and read that as their work being gone.
      //
      // A direct link and a newly created module replace their provisional
      // address: Back should leave the workspace. A catalogue action is a real
      // drill-in, though, so it pushes one entry and Back returns to the same
      // filtered module list instead of skipping to the page before it.
      //
      // The ref is stamped here as well as in the deep-link effect below. It is
      // that effect's "this key is already dealt with" mark, and without it
      // closing the module -- which clears the param -- could be raced by the
      // effect re-reading the param that is still there and re-opening it.
      deepLinkedModuleRef.current = next.catalogueId || '';
      pendingModuleNavigationRef.current = next.catalogueId || '';
      setSearchParams(previous => {
        const params = new URLSearchParams(previous);
        if (next.catalogueId) params.set('module', next.catalogueId);
        params.delete('moduleTitle');
        // Read into the notice above; left in the address they would follow the
        // reader into the next module they open.
        ['archived', 'archivedName', 'archivedAt'].forEach(key => params.delete(key));
        return params;
      }, { replace: historyMode === 'replace' });
      setWorkingModule(next);
      setSelection(deepLinkTarget.selection || (next.weekStructure[0] ? { kind: 'week', weekId: next.weekStructure[0].id } : null));
      setFocusedComponentId(deepLinkTarget.selection?.kind === 'component' && new URLSearchParams(window.location.search).get('focus') === 'component'
        ? deepLinkTarget.selection.componentId
        : '');
      setSettingsOpen(openSettings || deepLinkTarget.openSettings);
      setArchivedItemNotice(archivedItemNoticeFor(next, new URLSearchParams(window.location.search)));
      await finishLoadingProgress(setOpeningModuleComplete);
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : 'Unable to load module structure.');
      // Whatever failed was reading this same module's structure, so the same
      // click tried again is a real retry, not a guess.
      setActionMessageRetry(() => () => { void openModule(module, openSettings, historyMode); });
    } finally {
      setOpeningModule(null);
      setOpeningModuleComplete(false);
    }
  }, [finishLoadingProgress, resolveModuleScopeLock, setModuleConflicts, setSearchParams]);

  /**
   * What happens once the Add module form has written the module.
   *
   * Straight into the workspace for the module that was just created, with no
   * wait in between: the reader pressed Create, so the module is what they
   * asked to see.
   */
  const openSavedModule = useCallback(async (saved: SavedModuleRef) => {
    // Deliberately not awaited. The catalogue list is a full rebuild that takes
    // seconds (see the comment on useCurriculumModules above), and opening the
    // module that was just created does not depend on it: `openModule` reads
    // that module's own structure from its own endpoint. Awaiting the list
    // first is what left the drawer closed over an untouched page for seconds
    // before the workspace finally appeared. It still runs, so the list behind
    // is current for whenever the reader presses "Back to modules".
    void reload({ silent: true });
    if (!saved.created || !saved.catalogueId) return;
    // `openModule` fills everything real in from the structure it reads back;
    // this shell only carries what it needs before that lands -- the id to read
    // and the title to name the module while it is loading.
    await openModule(moduleShellForOpening(saved.catalogueId, saved.name));
  }, [openModule, reload]);

  const openKsbMap = useCallback(async (module: ModuleBuilderListItem) => {
    const loadingId = module.catalogueId || moduleStructureIdentifier(module) || module.title;
    const requestedId = moduleStructureIdentifier(module);
    const workingId = workingModule ? moduleStructureIdentifier(workingModule) : '';
    setKsbMapLoadingId(loadingId);
    if (!requestedId) {
      await wait(180);
      setKsbMapModule(module);
      setKsbMapLoadingId(null);
      return;
    }
    if (workingModule && requestedId && requestedId === workingId) {
      await wait(180);
      setKsbMapModule({ ...module, ...workingModule, deliveryUsages: module.deliveryUsages });
      setKsbMapLoadingId(null);
      return;
    }

    try {
      const [remote] = await Promise.all([loadModuleStructure(requestedId), wait(180)]);
      setKsbMapModule(remote ? { ...module, ...remote, deliveryUsages: module.deliveryUsages } : module);
    } catch (err) {
      console.warn('Unable to load full module structure for KSB map.', err);
      setKsbMapModule(module);
    } finally {
      setKsbMapLoadingId(null);
    }
  }, [workingModule]);

  // The open learner-progress dialog is kept in the address too (`learners`,
  // replaced rather than pushed), so Back from a learner's progress page
  // reopens it over the same catalogue instead of starting the search again.
  const rememberOpenLearners = useCallback((catalogueId: string) => {
    setSearchParams(previous => {
      const next = new URLSearchParams(previous);
      if (catalogueId) next.set('learners', catalogueId);
      else {
        next.delete('learners');
        next.delete('learnerStatus');
      }
      return next;
    }, { replace: true });
  }, [setSearchParams]);

  const openLearnerAction = useCallback(async (module: ModuleBuilderListItem) => {
    const request = ++learnerRequestRef.current;
    const identifier = moduleLearnerIdentifier(module);
    if (!identifier) {
      setActionMessage(`Unable to open learner assignments for ${module.title}: no module identifier was returned.`);
      return null;
    }
    const target: LearnerAssignmentTarget = { scope: 'module', id: identifier, name: module.title };
    // The drawer reports back a count, not a module, and the card is keyed by
    // catalogueId rather than by the assignment identifier.
    learnerAssignmentModuleIdRef.current = module.catalogueId;
    setActionMessage(null);
    setActionMessageRetry(null);
    try {
      const directory = await fetchLearnerAssignments(target);
      if (request !== learnerRequestRef.current) return null;
      // The assignment directory is the membership authority. The impact
      // endpoint adds OTJH/KSB progress, but may not return a newly/directly
      // assigned learner that has no placement or activity to aggregate yet.
      const assignedLearners: CurriculumProgrammeAssignedLearner[] = directory.learners
        .filter(learner => learner.assigned)
        .map(learner => ({
          id: learner.id,
          enrolmentId: learner.id,
          name: learner.name,
          email: learner.email,
          programme: learner.programme,
          programmeStatus: learner.programmeStatus,
          cohort: learner.cohort,
          group: learner.group,
          lifecycleStatus: learner.programmeStatus,
        }));
      const assignedCount = assignedLearners.length;
      if (module.catalogueId) setLearnerCountOverrides(previous => ({ ...previous, [module.catalogueId]: assignedCount }));
      if (assignedCount === 0) {
        setLearnerAssignmentTarget(target);
        return 0;
      }
      const impact = await fetchCurriculumScopeLearnerKsbImpact('module', identifier, { learnerStatus: 'all', moduleProgress: true });
      if (request !== learnerRequestRef.current) return null;
      setLearnerProgress({ target, impact, assignedLearners });
      rememberOpenLearners(module.catalogueId);
      return assignedCount;
    } catch (err) {
      if (request !== learnerRequestRef.current) return null;
      setActionMessage(err instanceof Error ? err.message : `Unable to load learners for ${module.title}.`);
      return null;
    }
  }, [rememberOpenLearners]);

  // Reopen the dialog the address names, once the catalogue it belongs to has
  // loaded. A module that is no longer listed just drops the stale param.
  const learnersToRestoreRef = useRef((searchParams.get('learners') || '').trim());
  useEffect(() => {
    const catalogueId = learnersToRestoreRef.current;
    if (!catalogueId || loading) return;
    learnersToRestoreRef.current = '';
    const module = catalogueModules.find(item => item.catalogueId === catalogueId);
    if (module) void openLearnerAction(module);
    else rememberOpenLearners('');
  }, [catalogueModules, loading, openLearnerAction, rememberOpenLearners]);

  const openProgrammeKsbMap = useCallback(async () => {
    if (programmeFilter === 'All' || programmeKsbLoading) return;
    const programmeModules = catalogueModules.filter(module => moduleBelongsToProgrammeFilter(module, programmeFilter, curriculumProgrammes));
    if (!programmeModules.length) return;
    setProgrammeKsbLoading(true);
    setActionMessage(null);
    try {
      const loadedModules = await Promise.all(programmeModules.map(async module => {
        const structureId = moduleStructureIdentifier(module);
        if (!structureId) return module;
        try {
          const remote = await loadModuleStructure(structureId);
          return remote ? mergeKsbStructureForReview(module, remote) : module;
        } catch (err) {
          console.warn('Unable to load full module structure for programme KSB map.', err);
          return module;
        }
      }));
      setProgrammeKsbMap({ programmeName: programmeFilter, modules: loadedModules });
    } finally {
      setProgrammeKsbLoading(false);
    }
  }, [catalogueModules, curriculumProgrammes, programmeFilter, programmeKsbLoading]);

  const standardsLoadedRef = useRef(false);
  useEffect(() => {
    // Same trigger as needsKsbData: standards only feed KSB source
    // resolution, never the plain catalogue list.
    if (!needsKsbData || standardsLoadedRef.current) return undefined;
    standardsLoadedRef.current = true;
    const controller = new AbortController();
    setStandardsLoading(true);
    fetchCurriculumStandards(controller.signal)
      .then(result => setStandards(result))
      .catch(error => {
        if (controller.signal.aborted) return;
        console.warn('Unable to load Skills England standards.', error);
        setStandards([]);
      })
      .finally(() => {
        if (!controller.signal.aborted) setStandardsLoading(false);
      });
    return () => controller.abort();
  }, [needsKsbData]);

  useEffect(() => {
    if (!saving || !saveStartedAt) {
      setSaveElapsedSeconds(0);
      return;
    }
    const tick = () => setSaveElapsedSeconds(Math.max(0, Math.floor((Date.now() - saveStartedAt) / 1000)));
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [saveStartedAt, saving]);

  useEffect(() => {
    // Once the reader changes filters, local state owns the selection. The URL
    // can still contain the previous programme until the sync effect commits.
    if (filtersTouchedRef.current || !requestedProgrammeOption || loading || programmeFilter !== 'All') return;
    setProgrammeFilter(requestedProgrammeOption);
  }, [loading, programmeFilter, requestedProgrammeOption]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const requestedModule = params.get('module') || params.get('moduleId') || params.get('catalogueId') || '';
    const requestedKey = requestedModule.trim();
    // Carried only so the not-found message can name the module the way the
    // reader saw it. It is NOT a lookup key: titles are not unique (the same
    // title is authored in more than one programme), so resolving by name can
    // only ever guess, and a guess here opens a different module's weeks and
    // OTJH under the name the reader clicked.
    const requestedTitle = (params.get('moduleTitle') || '').trim();
    const dedupeKey = requestedKey || (requestedTitle ? `title:${requestedTitle}` : '');
    if (!dedupeKey || workingModule || deepLinkedModuleRef.current === dedupeKey) return;

    // A canonical id names its module outright -- every link this workspace
    // itself writes uses one (openModule stamps it into the address bar,
    // openSavedModule opens a brand new module by it before it is even in the
    // catalogue). Opening it does not need the catalogue list at all, so a
    // browser refresh, or a link followed straight in, goes right into the
    // module instead of sitting on the skeleton catalogue for however long the
    // full list rebuild takes -- which, mid-edit, reads as the workspace
    // having kicked the reader out to the list and lost their place.
    if (MODULE_CATALOGUE_ID_PATTERN.test(requestedKey)) {
      deepLinkedModuleRef.current = dedupeKey;
      openModule(moduleShellForOpening(requestedKey, requestedTitle || requestedKey));
      return;
    }

    // Anything else -- a legacy delivery id, a bare sourceId, a title -- only
    // resolves by scanning the catalogue for a matching row, so those still
    // wait for the list.
    if (loading || error) return;

    // The id, and nothing else. An id that matches no catalogue module is a
    // dead link, and saying so is the honest answer -- falling back to the
    // title produced a module that looked right and was not.
    const target = requestedKey
      ? catalogueModules.find(module => moduleDeepLinkIdentifiers(module).some(value => value === requestedKey))
      : undefined;

    // A deep link only ever *opens* a module. It used to fall through to creating
    // one from the rest of the query string, which meant a link naming a module
    // that had been renamed or deleted silently wrote a new record instead.
    if (!target) {
      if (catalogueModules.length) {
        deepLinkedModuleRef.current = dedupeKey;
        // Named the way the reader saw it, with the id that failed alongside --
        // that id is the whole diagnosis when a link goes dead.
        const label = requestedTitle || requestedKey;
        const identifier = requestedTitle && requestedKey ? ` (${requestedKey})` : '';
        setActionMessage(`Unable to find module "${label}"${identifier} in Module Builder.`);
      }
      return;
    }

    deepLinkedModuleRef.current = requestedKey;
    openModule(target);
  }, [catalogueModules, error, loading, openModule, workingModule]);

  const updateWorkingModule = useCallback((updater: (module: ModuleCatalogueItem) => ModuleCatalogueItem) => {
    // One chokepoint for every authoring edit in the workspace, so the
    // archived-programme lock is a single guard rather than a second read-only
    // editing path bolted alongside this one. The structure stays on screen and
    // fully readable -- only writing to it is refused.
    if (workingModuleProgrammeArchived) {
      setActionMessage(ARCHIVED_PROGRAMME_BUILDER_NOTICE);
      return;
    }
    setActionMessage(null);
    setWorkingModule(current => (current ? recalculateModule(updater(current)) : current));
  }, [workingModuleProgrammeArchived]);

  // Saved on its own, straight away, rather than left as an unsaved edit for
  // the full structure save: on a large module that save sends and rewrites
  // every component, and it timed out for a change touching a dozen rows. A
  // rejection propagates to the dialog, which stays open and shows why.
  const applyTeamsLinkReplacement = useCallback(async (weekIds: string[], link: string) => {
    const selectedWeekIds = [...new Set(weekIds.map(value => String(value || '').trim()).filter(Boolean))];
    const replacement = String(link || '').trim();
    const current = workingModuleRef.current;
    if (!selectedWeekIds.length || !replacement || !current) return;
    if (workingModuleProgrammeArchived) throw new Error(ARCHIVED_PROGRAMME_BUILDER_NOTICE);
    const result = await replaceModuleTeamsLinks(current.catalogueId, {
      weekIds: selectedWeekIds,
      link: replacement,
      expectedRevision: serverRevisionRef.current,
    });
    const patch = (module: ModuleCatalogueItem) => recalculateModule(
      applyLiveSessionLinkToComponents(module, result.updatedComponentIds, result.link),
    );
    // The stored copy now holds the new links, so they are part of what
    // "saved" means: patched into the baseline as well as the workspace, they
    // read as saved rather than as an edit still waiting, and any other unsaved
    // work in the tab stays exactly as unsaved as it was.
    if (savedModuleSnapshotRef.current) {
      savedModuleSnapshotRef.current = moduleSnapshot(patch(JSON.parse(savedModuleSnapshotRef.current) as ModuleCatalogueItem));
    }
    // Only when nothing else had moved the module: then the new revision is
    // exactly this workspace plus these links. Otherwise the old one stays, and
    // the next save merges the stored module first, as for any outside write.
    if (result.revisionWasCurrent && result.structureRevision) serverRevisionRef.current = result.structureRevision;
    setWorkingModule(latest => (latest && latest.catalogueId === current.catalogueId ? patch(latest) : latest));
    setReplaceTeamsLinksOpen(false);
    const weekCount = selectedWeekIds.length;
    void showCurriculumAlert(result.updated
      ? {
        title: `${result.updated} Teams link${result.updated === 1 ? '' : 's'} replaced`,
        text: `Saved across ${weekCount} week${weekCount === 1 ? '' : 's'}. The live sessions in those weeks now use the new link.${result.recordingsSourceModuleId ? ' Reopen the module to load recordings and attendance for dates that match the source calendar.' : ''} The Teams meetings and their invitations were not changed.`,
        icon: 'success',
      }
      : {
        title: 'No links were replaced',
        text: 'None of the selected weeks has a live-session component that can use this link. Save the module first if you have just added one.',
        icon: 'info',
      });
  }, [workingModuleProgrammeArchived]);

  // A week can plan as many live sessions as its group has delivery days. Past
  // that there is no date to give one, so the author is asked before it
  // happens instead of discovering a "No date yet" row afterwards. Nothing is
  // refused -- an unplanned live session is a legitimate thing to author, it
  // just has to be dated by hand -- so a yes goes ahead exactly as before.
  //
  // Read through a ref because the fetched plan is state declared further
  // down; these callbacks run long after the render that filled it.
  const confirmLiveSessionSlotOverflow = useCallback(async (overflow: LiveSessionSlotOverflow | null) => {
    if (!overflow) return true;
    const notice = liveSessionSlotOverflowNotice(overflow);
    return showCurriculumConfirm({
      title: notice.title,
      text: notice.text,
      icon: 'warning',
      confirmButtonText: overflow.beyond === 1 ? 'Add it anyway' : 'Add them anyway',
      cancelButtonText: 'Cancel',
      onConfirm: async () => {},
    });
  }, []);

  /** The overflow of adding live sessions to a week this module already has. */
  const weekSlotOverflow = useCallback((weekId: string, adding: number) => {
    const module = workingModuleRef.current;
    if (!module) return null;
    return liveSessionSlotOverflow(
      module,
      module.weekStructure.findIndex(week => week.id === weekId),
      adding,
      sessionPlanRef.current?.sessions,
    );
  }, []);

  /**
   * The overflow of a week that does not exist yet — a template copy or a
   * clone. It lands at the end, past anything the fetched plan covers, so its
   * capacity is the group's own delivery pattern.
   */
  const newWeekSlotOverflow = useCallback((liveSessions: number): LiveSessionSlotOverflow | null => {
    const module = workingModuleRef.current;
    if (!module || liveSessions <= 0) return null;
    const capacity = weekDeliverySlotCapacity(module, module.weekStructure.length);
    const beyond = Math.max(0, liveSessions - capacity);
    if (!beyond) return null;
    return {
      weekNumber: module.weekStructure.length + 1,
      capacity,
      existing: 0,
      adding: liveSessions,
      beyond,
    };
  }, []);

  // One state update appends the requested number of independent template copies.
  const importWeekTemplateAsNewWeek = useCallback(async (template: WeekTemplate, count: number) => {
    if (workingModule?.isFreeCourse) requireSelfStudyContent((template.components || []).map(component => component.type));
    // Every copy is the same week, so they all raise the same question: ask it
    // once, about the week the template describes.
    const liveSessions = (template.components || []).filter(component => component.type === 'live-session').length;
    if (!(await confirmLiveSessionSlotOverflow(newWeekSlotOverflow(liveSessions)))) return;
    updateWorkingModule(module => appendWeekTemplateCopies(module, template, count));
    setWeekTemplateImportOpen(false);
  }, [updateWorkingModule, confirmLiveSessionSlotOverflow, newWeekSlotOverflow, workingModule?.isFreeCourse]);

  // Copy components chosen from the reuse library into an existing week. The
  // copies land in client state and are persisted by the normal module save -
  // a per-component write would be undone by it, because saving re-upserts the
  // module's whole week structure.
  const addLibraryComponentsToWeek = useCallback(async (weekId: string, picked: LibraryComponent[]) => {
    if (workingModule?.isFreeCourse) requireSelfStudyContent(picked.map(component => component.componentType));
    // `componentType` is the authoring type; `type` carries a human label that
    // several activity types share (see LibraryComponent).
    const liveSessions = picked.filter(source => source.componentType === 'live-session').length;
    if (liveSessions && workingModule?.weekStructure.find(week => week.id === weekId)?.liveSessionsClosed) {
      await showCurriculumAlert({ title: 'Reading week', icon: 'warning',
        text: 'Add the live session directly in the target week to confirm its date. You can reuse other components separately.' });
      return;
    }
    if (!(await confirmLiveSessionSlotOverflow(weekSlotOverflow(weekId, liveSessions)))) return;
    let lastComponentId = '';
    updateWorkingModule(module => ({
      ...module,
      weekStructure: module.weekStructure.map(week => {
        if (week.id !== weekId) return week;
        const copies = picked.map(source => copyComponentIntoWeek(source, week.id, module.id));
        if (copies.length) lastComponentId = copies[copies.length - 1].id;
        return { ...week, components: [...week.components, ...copies] };
      }),
    }));
    if (lastComponentId) setSelection({ kind: 'component', weekId, componentId: lastComponentId });
    setReusePickerWeekId(null);
  }, [updateWorkingModule, confirmLiveSessionSlotOverflow, weekSlotOverflow, workingModule]);

  // Clone a week in place: the twin lands directly beneath its source, carrying
  // every component in full except the live session (`duplicateWeekInModule`
  // says why). Client state only -- the normal module save writes the whole week
  // structure, so a per-week write here would only be undone by it.
  const duplicateWeek = useCallback(async (weekId: string) => {
    // The clone is a week of its own at the end of the run, so it faces the
    // same question the source did -- and answers it differently only when the
    // source was already carrying more live sessions than a week can date.
    const source = workingModuleRef.current?.weekStructure.find(week => week.id === weekId);
    const liveSessions = (source?.components || []).filter(component => component.type === 'live-session').length;
    if (!(await confirmLiveSessionSlotOverflow(newWeekSlotOverflow(liveSessions)))) return;
    let copyId = '';
    updateWorkingModule(module => {
      const next = duplicateWeekInModule(module, weekId);
      const sourceIndex = module.weekStructure.findIndex(week => week.id === weekId);
      if (sourceIndex >= 0) copyId = next.weekStructure[sourceIndex + 1]?.id || '';
      return next;
    });
    if (!copyId) return;
    // Open it straight away: the point of a clone is the edit you make to it.
    setExpandedWeekIds(prev => new Set(prev).add(copyId));
    setSelection({ kind: 'week', weekId: copyId });
  }, [updateWorkingModule, confirmLiveSessionSlotOverflow, newWeekSlotOverflow]);

  // The clone button's "copy to another week" option: the twin lands at the
  // end of the target week, carrying the source in full except a live
  // session's Teams meeting and date (`copyComponentToWeek` says why). Client
  // state only, same as `duplicateWeek` -- the normal module save writes the
  // whole week structure.
  //
  // A live session copies with its same-week linked recordings, and the copies
  // are linked to each other. A recording copied on its own keeps its link:
  // the session it names is still in this module.
  const copyComponentToAnotherWeek = useCallback((component: ModuleComponent, targetWeekId: string) => {
    if (component.type === 'live-session' && workingModuleRef.current?.weekStructure.find(week => week.id === targetWeekId)?.liveSessionsClosed) {
      void showCurriculumAlert({ title: 'Reading week', icon: 'warning',
        text: 'Add a live session directly in this week to confirm a teaching date. Copying does not transfer an approval.' });
      return;
    }
    let copyId = '';
    updateWorkingModule(module => {
      const sourceWeek = module.weekStructure.find(week => week.components.some(item => item.id === component.id));
      const sources = component.type === 'live-session' && sourceWeek
        ? [component, ...linkedRecordingsOf(sourceWeek.components, component)]
        : [component];
      return {
        ...module,
        weekStructure: module.weekStructure.map(week => {
          if (week.id !== targetWeekId) return week;
          const copies = relinkCopiedComponents(sources, sources.map(source => cloneComponentToWeek(source, targetWeekId, module.id)), { sameModule: true });
          copyId = copies[0].id;
          return { ...week, components: [...week.components, ...copies] };
        }),
      };
    });
    if (!copyId) return;
    // Open the target week and select the copy -- the point of a clone is the
    // edit you make to it, and here that edit happens on a different week.
    setExpandedWeekIds(prev => new Set(prev).add(targetWeekId));
    setSelection({ kind: 'component', weekId: targetWeekId, componentId: copyId });
  }, [updateWorkingModule]);

  // Everything the recording/live-session link needs beyond one week: this
  // module's weeks, the other modules a recording may link into (read on
  // demand, only when an author picks one), and the writes that set a link on
  // a recording wherever it sits or add one after a live session.
  const workingModuleLinkId = workingModule ? (workingModule.catalogueId || workingModule.id) : '';
  const linkWeeks = useMemo(() => (workingModule?.weekStructure || []).map(week => ({
    id: week.id, label: week.title || `Week ${week.weekNumber}`, components: week.components,
  })), [workingModule?.weekStructure]);
  const linkableModules = useMemo(() => catalogueModules
    .filter(module => module.catalogueId && module.catalogueId !== workingModuleLinkId)
    .map(module => ({
      id: module.catalogueId,
      label: [module.title, module.group || module.cohort || module.programmeName].filter(Boolean).join(' · '),
      programmeId: module.programmeId || '',
      programme: module.programmeName || '',
      cohortId: module.cohortId || '',
      cohort: module.cohort || '',
      groupId: module.groupId || '',
      group: module.group || '',
    })), [catalogueModules, workingModuleLinkId]);
  const loadLinkableModuleWeeks = useCallback(async (moduleId: string) => {
    const structure = await loadModuleStructure(moduleId);
    if (!structure) throw new Error('That module could not be found.');
    return structure.weekStructure.map(week => ({ id: week.id, label: week.title || `Week ${week.weekNumber}`, components: week.components }));
  }, []);
  const setRecordingLink = useCallback((recordingId: string, liveSessionId: string, moduleId: string) => {
    updateWorkingModule(module => ({
      ...module,
      weekStructure: module.weekStructure.map(week => ({
        ...week,
        components: week.components.map(component => (component.id === recordingId ? withRecordingLink(component, liveSessionId, moduleId) : component)),
      })),
    }));
  }, [updateWorkingModule]);
  const addLinkedRecording = useCallback((liveSession: ModuleComponent) => {
    updateWorkingModule(module => ({
      ...module,
      weekStructure: module.weekStructure.map(week => {
        const index = week.components.findIndex(component => component.id === liveSession.id);
        if (index < 0) return week;
        const [, recording] = withLinkedRecordings([liveSession], () => createNamedComponent(week, 'recording-placeholder'));
        const components = [...week.components];
        components.splice(index + 1, 0, recording);
        return { ...week, components };
      }),
    }));
  }, [updateWorkingModule]);
  const removeLinkedComponents = useCallback((componentIds: string[]) => {
    const removing = new Set(componentIds);
    updateWorkingModule(module => ({
      ...module,
      weekStructure: module.weekStructure.map(week => (week.components.some(component => removing.has(component.id))
        ? { ...week, components: week.components.filter(component => !removing.has(component.id)) }
        : week)),
    }));
  }, [updateWorkingModule]);
  const recordingLinks = useMemo<RecordingLinkContext>(() => ({
    moduleId: workingModuleLinkId,
    weeks: linkWeeks,
    otherModules: linkableModules,
    loadModuleWeeks: loadLinkableModuleWeeks,
    setLink: setRecordingLink,
    addLinkedRecording,
    removeComponents: removeLinkedComponents,
  }), [workingModuleLinkId, linkWeeks, linkableModules, loadLinkableModuleWeeks, setRecordingLink, addLinkedRecording, removeLinkedComponents]);

  // Move to another week. Linked within this module, the live session and all
  // its recordings move there together, from whatever weeks they were in, in
  // one update; unlinked, the component moves alone. A link into another
  // module never moves anything there. Both unbooked and booked sessions retain
  // their dates. Moving content retains its original delivery
  // slot; it does not reschedule the session. Saved with the normal module save.
  const moveComponentToAnotherWeek = useCallback((component: ModuleComponent, targetWeekId: string) => {
    const current = workingModuleRef.current;
    if (!current || workingModuleProgrammeArchived || !current.weekStructure.some(week => week.id === targetWeekId)) return;
    const movedWeeks = moveComponentToWeek(current.weekStructure, component.id, targetWeekId, current.catalogueId || current.id);
    // Points belong to a week. A component moved through Move leaves its old
    // Point and arrives outside Points in the destination week.
    for (const week of current.weekStructure) {
      const retained = new Set(movedWeeks.find(next => next.id === week.id)?.components.map(item => item.id) || []);
      const removed = new Set(week.components.filter(item => !retained.has(item.id)).map(item => item.id));
      if (!removed.size) continue;
      updatePointDrafts(current.catalogueId || current.id, week.id, points => points.map(point => ({
        ...point, componentIds: point.componentIds.filter(id => !removed.has(id)),
      })));
    }
    updateWorkingModule(module => preserveComponentSessionSchedules(module, {
      ...module,
      weekStructure: moveComponentToWeek(module.weekStructure, component.id, targetWeekId, module.catalogueId || module.id),
    }));
    setExpandedWeekIds(prev => new Set(prev).add(targetWeekId));
    setSelection({ kind: 'component', weekId: targetWeekId, componentId: component.id });
  }, [updateWorkingModule, updatePointDrafts, workingModuleProgrammeArchived]);

  const confirmDeleteWeek = async (weekId: string) => {
    if (!workingModule) return;
    const week = workingModule.weekStructure.find(item => item.id === weekId);
    const title = week?.title || 'this week';
    const componentCount = week?.components.length || 0;

    await showBuilderDeleteSwal({
      title: 'Delete week?',
      message: `${title} and ${componentCount} component${componentCount === 1 ? '' : 's'} inside it will be removed.`,
      warning: 'This removes the week, its components, KSB mappings, OTJH and points from the module totals.',
      confirmButtonText: 'Delete week',
      processingText: 'Deleting week...',
      onConfirm: async () => {
        const deletedIndex = workingModule.weekStructure.findIndex(item => item.id === weekId);
        const remainingWeeks = workingModule.weekStructure.filter(item => item.id !== weekId);
        const nextSelectedWeek = remainingWeeks[Math.min(Math.max(deletedIndex, 0), Math.max(remainingWeeks.length - 1, 0))] || null;

        await wait(550);
        updateWorkingModule(module => removeWeekFromModule(module, weekId));
        setDragState(null);
        if (lessonPickerWeekId === weekId) setLessonPickerWeekId(null);
        if (reusePickerWeekId === weekId) setReusePickerWeekId(null);
        if (selection?.weekId === weekId) {
          setSelection(nextSelectedWeek ? { kind: 'week', weekId: nextSelectedWeek.id } : null);
        }
      },
    });
  };

  // Saving keeps you exactly where you are, on the component you were editing.
  // This used to take a `closeAfterSave` option that defaulted to true, and the
  // footer passed this function straight to onClick -- so the click event
  // arrived as `options`, `options.closeAfterSave` read undefined, and every
  // save threw up a "Returning to the modules list" alert and then closed the
  // workspace. Leaving is what the guarded Back button is for.
  // `source` only labels the save for the audit trail; it changes nothing about
  // what is sent or how. Callers that are the reader pressing Save leave it
  // alone, and the auto-save effect names itself so its writes are recorded as
  // ordinary edits with an auto-save source rather than as an action of their
  // own. Never passed straight to an onClick -- see the note above.
  const persistWorkingModule = useCallback(async (
    source: 'auto-save' | 'manual' = 'manual',
    // How many more times this save may rebase onto a newer stored version. It
    // counts down across the chain, so a module being written to in a tight
    // loop somewhere else cannot turn one click into an unbounded run of saves.
    rebasesLeft = MODULE_CONFLICT_REBASE_LIMIT,
  ) => {
    if (!workingModule) return null;
    // Set in the catch below when the refusal is one a merge can answer. Acted
    // on after the `finally` has released the in-flight guard, because the
    // retry is a second save and the overlap guard would otherwise refuse it.
    let retryAfterMerge = '';
    let retryAfterReservation = false;
    // What the server said both editors changed, kept for after the merge: the
    // browser's own merge normally finds the same things, and when it cannot
    // (a row deleted that this copy never knew of) these are what is asked.
    let serverConflicts: ModuleConflict[] = [];
    // The backend refuses this with a 400 anyway; saying so here keeps the
    // reader's unsaved work in the workspace instead of round-tripping it.
    if (workingModuleProgrammeArchived) {
      setActionMessage(ARCHIVED_PROGRAMME_BUILDER_NOTICE);
      return null;
    }
    // Someone else changed what this author changed, and they have not chosen
    // yet. Sending now would decide it for them.
    if (moduleConflictsRef.current.length && !collaboration.enabled) {
      setActionMessage(MODULE_CONFLICT_CHOICE_NOTICE);
      return null;
    }
    // The ref rather than the state: identical on an ordinary save, and the
    // difference on a retry after a merge, where the merged module exists but
    // the render carrying it has not happened yet. Sending the state there
    // would write back the very payload the server had just refused.
    const liveModule = workingModuleRef.current?.catalogueId === workingModule.catalogueId
      ? workingModuleRef.current
      : workingModule;
    const scopedWorkingModule = workingModuleScopeLock?.locked ? {
      ...liveModule,
      programmeId: workingModuleScopeLock.programmeId || liveModule.programmeId,
      programmeName: workingModuleScopeLock.programmeName || liveModule.programmeName,
      ksbProfileSourceId: workingModuleScopeLock.ksbSourceId || liveModule.ksbProfileSourceId,
    } : liveModule;
    const validationIssues = validateModuleAuthoringStructure(scopedWorkingModule);
    if (validationIssues.length && !collaboration.enabled) {
      setActionMessage(firstValidationMessage(validationIssues));
      return null;
    }
    // One save of this module at a time. A second request started while the
    // first is running is not a second save, it is a race: the two replies can
    // land in either order, and the loser's payload would decide what the
    // module is. The edit that prompted this is not lost -- clearing the
    // attempt mark below lets the auto-save effect pick it up the moment the
    // save in flight settles, which is what "save the latest pending state"
    // means here.
    if (savingRef.current) {
      autoSaveAttemptRef.current = '';
      return null;
    }
    const requestId = saveRequestRef.current + 1;
    saveRequestRef.current = requestId;
    savingRef.current = true;
    setSaving(true);
    setSaveStartedAt(Date.now());
    setActionMessage(null);
    setSaveFailure(null);
    const normalisedModule = normaliseComponentTitles(scopedWorkingModule);
    const selectedKsbSourceId = cleanKsbSourceId(workingModuleScopeLock?.locked ? workingModuleScopeLock.ksbSourceId : normalisedModule.ksbProfileSourceId);
    let moduleToSave = recalculateModule({
      ...normalisedModule,
      ksbProfileSourceId: selectedKsbSourceId && (workingModuleScopeLock?.locked || ksbSourceMatchesModule(selectedKsbSourceId, ksbSets, standards, normalisedModule, curriculumProgrammes))
        ? selectedKsbSourceId
        : '',
    });
    const base = savedModuleSnapshotRef.current
      ? JSON.parse(savedModuleSnapshotRef.current) as ModuleCatalogueItem : null;
    const draftBeforeSave = moduleToSave;
    let ownership: { editorId: string; proofs: Record<string, string> } | undefined;
    let pendingFields = false;
    try {
      if (collaboration.enabled) {
        // A disagreement blocks that field, not independent work elsewhere.
        moduleConflictsRef.current.forEach(conflict => { moduleToSave = applyTheirs(moduleToSave, conflict); });
        if (!base) throw new Error('Read the saved module before saving collaboratively. Your draft is retained.');
        const prepared = await collaboration.prepare(base, moduleToSave);
        moduleToSave = prepared.module;
        let validationDraft = scopedWorkingModule;
        moduleConflictsRef.current.forEach(conflict => { validationDraft = applyTheirs(validationDraft, conflict); });
        const availableIssues = validateModuleAuthoringStructure(projectAvailable(base, validationDraft, prepared.blocked));
        if (availableIssues.length) {
          setActionMessage(firstValidationMessage(availableIssues));
          return null;
        }
        ownership = prepared.collaboration;
        pendingFields = prepared.blocked.length > 0 || moduleConflictsRef.current.length > 0;
        if (pendingFields) autoSaveArmedRef.current = false;
        if (pendingFields && !dirtyFields(base, moduleToSave).length) {
          setActionMessage('These fields are reserved or need your choice. Your draft is retained; other fields remain editable.');
          return null;
        }
      }
    } catch (error) {
      setActionMessage(error instanceof Error ? error.message : 'Editing coordination is unavailable. Your draft is retained.');
      return null;
    } finally {
      // Preparation may return before the content-save try/finally below.
      savingRef.current = false;
      setSaving(false);
    }
    savingRef.current = true;
    setSaving(true);
    // Exactly what this request carries. Everything below compares against it
    // rather than against "is the module dirty", because those become different
    // questions the moment somebody types while the request is in the air.
    const sentSnapshot = moduleSnapshot(moduleToSave);
    setSavingSnapshot(sentSnapshot);
    // What was actually attempted, which is not what the auto-save timer saw:
    // the payload is normalised and recalculated on the way out, and
    // `setWorkingModule(moduleToSave)` below makes that the workspace's state.
    // Marking the pre-normalisation snapshot alone left the two disagreeing, so
    // a refused save came straight back round as a second attempt at the same
    // payload -- the one thing a refusal must not do.
    autoSaveAttemptRef.current = sentSnapshot + pointDraftSignature;
    try {
      if (!pendingFields) setWorkingModule(moduleToSave);
      // The copy the server holds at that revision, so only what the reader
      // changed since is sent and written. Without one -- a module never saved
      // -- the whole structure goes, as it always did.

      let saved = await saveModuleStructure(moduleToSave.catalogueId, moduleToSave, {
        expectedRevision: serverRevisionRef.current,
        collaboration: ownership,
        source,
        importVideoComponentIds: source === 'manual' && !pendingFields && selectedComponent?.type === 'video'
          ? [selectedComponent.id] : undefined,
        base,
        // Lets the server merge this save with one that landed first, item by
        // item, instead of refusing it outright.
        serverCopy: serverCopyRef.current,
        restoreIds: [...new Set([...ownDeletedIdsRef.current, ...explicitRestoreIdsRef.current])],
      }).catch(async (error: unknown) => {
        if (!(error instanceof CurriculumRequestTimeout)) throw error;
        setConfirmingSave(true);
        const confirmed = await confirmModuleSave(moduleToSave, () => loadModuleStructure(moduleToSave.catalogueId, { skipCache: true }));
        setConfirmingSave(false);
        if (!confirmed) throw error;
        return confirmed;
      });
      if (saveRequestRef.current !== requestId) return null;
      // The write landed, so this is the version the next save is measured
      // against, whether or not its result is adopted below.
      serverRevisionRef.current = saved.structureRevision || '';
      serverCopyRef.current = serverCopyOf(saved);
      if (base) {
        // Deleted here by this author: an undo may bring them back.
        const sent = moduleItemIds(moduleToSave);
        moduleItemIds(base).forEach(id => { if (!sent.has(id)) ownDeletedIdsRef.current.add(id); });
      }
      explicitRestoreIdsRef.current = new Set();
      // Other tabs of this browser hear it at once rather than on their next poll.
      announceModuleWrite(moduleToSave.catalogueId);
      setWorkingModule(current => {
        if (!current || current.catalogueId !== moduleToSave.catalogueId) return current;
        // The server normalises what it stores -- session counts, dates, the
        // quality score -- so adopting its answer is what keeps the screen and
        // the database telling the same story. But only when the reader has not
        // typed since: otherwise adopting it would put their keystrokes back to
        // what was sent, which is the out-of-order overwrite in person. Their
        // copy stays, still marked as needing a save, and the effect below
        // sends it next.
        //
        // Writing the ref from here is deliberate and idempotent: the branch
        // depends only on `current`, so a repeated call cannot leave the two
        // disagreeing.
        const unchangedSinceSent = moduleSnapshot(current) === sentSnapshot;
        if (pendingFields) {
          savedModuleSnapshotRef.current = moduleSnapshot(saved);
          return mergeModuleStructures(moduleToSave, current, saved).module;
        }
        savedModuleSnapshotRef.current = unchangedSinceSent ? moduleSnapshot(saved) : sentSnapshot;
        return unchangedSinceSent ? saved : current;
      });
      await collaboration.saved(moduleToSave, workingModuleRef.current || draftBeforeSave);
      if (!pendingFields) await uploadPendingVideos('module', saved.catalogueId, saved.weekStructure.flatMap(week => week.components), (id, settings, originalSource) => {
        const apply = (module: ModuleCatalogueItem): ModuleCatalogueItem => ({ ...module,
          weekStructure: module.weekStructure.map(week => ({ ...week,
            components: week.components.map(component => withUploadedVideo(component, id, settings, originalSource)),
          })),
        });
        saved = apply(saved);
        serverCopyRef.current = serverCopyOf(saved);
        if (savedModuleSnapshotRef.current) savedModuleSnapshotRef.current = moduleSnapshot(apply(JSON.parse(savedModuleSnapshotRef.current) as ModuleCatalogueItem));
        setWorkingModule(current => current?.catalogueId === saved.catalogueId ? apply(current) : current);
      });
      await savePointDrafts(saved.catalogueId || saved.id, saved.weekStructure.map(week => week.id));
      setStorageVersion(version => version + 1);
      setActionMessage(pendingFields ? 'Available changes saved. Reserved fields and unresolved choices remain in your draft.' : null);
      setSaveFailure(null);
      // No dialog on a successful save. The footer already reads "All changes
      // saved" with a green Saved button, and a modal on every save is an
      // interruption in a screen people save constantly.
      reload();
      return pendingFields ? null : saved;
    } catch (err) {
      // Nothing is reset, reloaded or refetched here on purpose. Every refusal
      // leaves the weeks, components, OTJH and KSB mappings the reader has
      // authored exactly where they are -- `savedModuleSnapshotRef` is left
      // alone too, so the workspace still knows it has unsaved work.
      if (err instanceof ModuleEditReservedError && collaboration.enabled && err.fields.length && rebasesLeft > 0) {
        collaboration.rejectFields(err.fields);
        retryAfterReservation = true;
      } else if (err instanceof ModuleStructureConflictError) {
        serverConflicts = err.conflicts.length ? conflictsFromServer(moduleToSave, err.conflicts) : [];
        // Somebody else's write got there first. Re-sending this payload as it
        // stands would replace every week and component with the pre-edit ones,
        // so it is not re-sent: the stored version is merged into the workspace
        // and the merged module -- which contains both editors' work -- is what
        // goes next. The reader is told only about the fields both of them
        // changed, and only once the merge knows what those are.
        const mergeTarget = rebasesLeft > 0 ? moduleStructureIdentifier(moduleToSave) : '';
        if (mergeTarget) {
          retryAfterMerge = mergeTarget;
        } else {
          // Out of attempts. The reader's work is intact and already merged
          // with everything that was read along the way, so the auto-save is
          // disarmed -- not because the payload is unsafe, but because a timer
          // must not keep chasing a module that is moving this fast. The Save
          // button still works and still rebases.
          autoSaveArmedRef.current = false;
          setSaveFailure({ kind: 'conflict', message: MODULE_CONFLICT_BUSY_NOTICE });
          // Carries a sentence rather than an empty list, because the banner
          // reads the list to decide what it is: a list makes it the amber
          // "here is what you have to decide", which is what this is, and it is
          // what puts "Load their version" back on screen.
          if (err.currentRevision) {
            setRemoteUpdate({
              revision: err.currentRevision,
              notices: [MODULE_CONFLICT_BUSY_BANNER],
              adopted: 0,
            });
          }
        }
      } else {
        // `curriculumErrorMessage` unwraps the handler's own sentence -- the
        // archived-programme refusal among them -- from the "Curriculum API
        // returned 400 for /path:" diagnostic CurriculumApiError carries.
        const message = curriculumErrorMessage(err, err instanceof Error ? err.message : 'Unable to save module structure.');
        setSaveFailure(err instanceof CurriculumRequestTimeout
          ? { kind: 'unconfirmed', message: 'The save response was delayed and the saved changes could not be confirmed yet. Your draft is retained. Bunny copy progress is shown separately below.' }
          : { kind: 'error', message });
        return null;
      }
    } finally {
      if (saveRequestRef.current === requestId) {
        savingRef.current = false;
        setSaving(false);
        setConfirmingSave(false);
        setSaveStartedAt(null);
        setSavingSnapshot('');
        // A colleague's save heard while this one was in the air. A retry below
        // reads the stored module anyway; otherwise it is read now.
        const pendingLive = liveSyncAfterSaveRef.current;
        liveSyncAfterSaveRef.current = '';
        if (pendingLive && !retryAfterMerge) setTimeout(() => { void liveSyncRef.current(pendingLive); }, 0);
      }
    }
    // Only reachable from the conflict branch above: every other path has
    // already returned. The merge installs the stored weeks alongside the
    // reader's and moves the workspace onto the revision that refused this
    // save, which is what makes the second attempt a legal one.
    if (retryAfterReservation) return persistRef.current(source, rebasesLeft - 1);
    if (retryAfterMerge) {
      const merged = await mergeStoredRef.current(retryAfterMerge).catch(() => false);
      if (!moduleConflictsRef.current.length && serverConflicts.length) {
        setModuleConflicts(serverConflicts);
      }
      if (moduleConflictsRef.current.length && !collaboration.enabled) {
        // A real disagreement: the merge has put their side next to this
        // author's, and nothing goes until the author chooses.
        autoSaveArmedRef.current = false;
        setSaveFailure({ kind: 'conflict', message: MODULE_CONFLICT_CHOICE_NOTICE });
        return null;
      }
      if (merged) return persistRef.current(source, rebasesLeft - 1);
      // The stored version could not be read, so the refusal stands and the
      // reader is told, exactly as it was before there was a merge to try.
      autoSaveArmedRef.current = false;
      setSaveFailure({ kind: 'conflict', message: MODULE_CONFLICT_UNREADABLE_NOTICE });
    }
    return null;
  }, [pointDraftSignature, savePointDrafts, collaboration, curriculumProgrammes, ksbSets, reload, selectedComponent?.id, selectedComponent?.type, setModuleConflicts, standards, uploadPendingVideos, workingModule, workingModuleProgrammeArchived, workingModuleScopeLock]);
  /**
   * `persistWorkingModule` and the live merge, readable from inside each other.
   *
   * They call each other -- a refused save merges, and a merge finishes a
   * refused save -- and they are declared pages apart. Naming either directly
   * would put the later one in a dependency array that is evaluated before it
   * exists, so each is reached through a ref that is re-pointed on every
   * render and therefore always the current one.
   */
  const persistRef = useRef(persistWorkingModule);
  persistRef.current = persistWorkingModule;

  /**
   * The state the auto-save has already tried, so a refused one cannot loop.
   *
   * A save the backend or the validator turns down leaves the module dirty,
   * and "dirty" is this effect's trigger -- without this it would retry the
   * same refused structure every quiet period for as long as the workspace is
   * open. Stamped with the state that was attempted; editing again produces a
   * different state, which is a new attempt.
   */
  const autoSaveAttemptRef = useRef('');

  // Auto-save. Every authoring edit in this workspace funnels through
  // `updateWorkingModule`, so the module's snapshot moving is the whole signal:
  // a week title typed, a quiz added, a PDF uploaded onto a component, a
  // reading material placed, a KSB mapped. None of it waits for the Save
  // button, which stays as a "save it now" and as the way back after a refusal.
  useEffect(() => {
    if (!workingModule || !hasUnsavedWorkingModuleChanges) return;
    // Turned off in the footer. Nothing else changes: the Save button, the
    // revision check and the unsaved-change guards are the same pipeline, so
    // this is a choice about *when* a save is sent, not about how.
    if (!autoSaveEnabled) return;
    // Archived programmes are read-only: the save would be refused, and saying
    // so once (when the reader tries to edit) is enough.
    if (workingModuleProgrammeArchived) return;
    // Not a structure this workspace read back, or one the server has already
    // refused as stale. Either way an unprompted full-structure write would be
    // the wrong thing to do with it; the Save button still works.
    if (!autoSaveArmedRef.current) return;
    // A save is already in flight. `saving` is a dependency, so the edits made
    // during it are picked up the moment it settles.
    if (saving) return;
    if (autoSaveAttemptRef.current === workspaceSaveSnapshot) return;
    const timer = window.setTimeout(() => {
      // Stamped with the state being attempted, so a refusal cannot loop: the
      // module is still dirty afterwards, and dirty is this effect's trigger.
      // Editing again produces a different state, which is a new attempt.
      autoSaveAttemptRef.current = workspaceSaveSnapshot;
      void persistWorkingModule('auto-save');
    }, AUTO_SAVE_QUIET_MS);
    // Every further edit cancels the pending save and starts the wait again, so
    // a long burst of typing costs one request rather than one per pause.
    return () => window.clearTimeout(timer);
  }, [
    autoSaveEnabled,
    hasUnsavedWorkingModuleChanges,
    persistWorkingModule,
    saving,
    workingModule,
    workingModuleProgrammeArchived,
    workspaceSaveSnapshot,
  ]);

  /**
   * Turn the workspace's own saving on or off.
   *
   * Switching off cancels whatever quiet period was running -- the effect above
   * re-runs and clears its timer -- and leaves every edit exactly where it is,
   * to be sent when the reader presses Save. Switching on clears the attempt
   * mark so work that was typed while it was off is picked up straight away
   * rather than being treated as already tried.
   */
  const toggleAutoSave = useCallback(() => {
    setAutoSaveEnabled(current => {
      const next = !current;
      if (next) autoSaveAttemptRef.current = '';
      return next;
    });
  }, []);

  /**
   * Save now, without waiting out the quiet period.
   *
   * The same pipeline as the auto-save rather than a second one beside it --
   * the revision check, the overlap guard and the conflict handling are the
   * save, not decoration on one route to it. Clearing the attempt mark is what
   * makes this work after a refusal: the state is otherwise recorded as already
   * tried, which is exactly what stops the auto-save retrying it.
   */
  const saveWorkingModuleNow = useCallback(() => {
    autoSaveAttemptRef.current = '';
    return persistWorkingModule();
  }, [persistWorkingModule]);

  // Export every component to an Excel sheet, one row each, for a curriculum
  // worker to have ChatGPT fill the KSBs against each title/description.
  const exportKsbSheet = useCallback(async () => {
    if (!workingModule) return;
    setActionMessage(null);
    setNoticeAlert(null);
    // Guard before exporting so an empty module never downloads a blank sheet.
    if (!workingModule.weekStructure.some(week => week.components.length)) {
      setActionMessage('This module has no components to export yet.');
      return;
    }
    try {
      const { rows, fileName } = await exportModuleKsbWorkbook(workingModule);
      setNoticeAlert({ title: 'KSB sheet exported', message: `Downloaded ${fileName} with ${rows} component${rows === 1 ? '' : 's'}. Fill the KSBs column in ChatGPT, then re-upload it here.` });
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : 'Unable to export the KSB sheet.');
    }
  }, [workingModule]);

  // Read a filled KSB sheet back onto the components and stage the change as an
  // unsaved edit — the person reviews it and saves like any other authoring change.
  const importKsbSheet = useCallback(async (file: File) => {
    if (!workingModule || ksbImportBusyRef.current) return;
    ksbImportBusyRef.current = true;
    const snapshot = JSON.stringify(workingModule);
    setActionMessage(null);
    setNoticeAlert(null);
    try {
      // The workbook is authored against the module's locked KSB source. Pass
      // that source into the import so codes already present on a component do
      // not bring a stale source identity back into the new mapping. The API
      // validates both the code and its source, not the code alone.
      const sourceId = cleanKsbSourceId(
        workingModuleScopeLock?.ksbSourceId
        || workspaceKsbProfileValue
        || workingModule.ksbProfileSourceId,
      );
      const source: KsbImportSource | undefined = sourceId
        ? {
          sourceType: sourceId.startsWith('standard:') ? 'standard' : 'framework',
          sourceId,
          allowedCodes: workspaceKsbProfileEntries.map(entry => entry.code),
        }
        : undefined;
      const { module: nextModule, summary, cancelled } = await importModuleKsbWorkbook(file, workingModule, source, {
        review: reviewKsbImport,
        isCurrent: () => JSON.stringify(workingModuleRef.current) === snapshot,
      });
      if (cancelled) return;
      if (!summary.rowsWithKsbs) {
        setActionMessage('No KSBs were found in the uploaded sheet. Fill the KSBs column before re-uploading.');
        return;
      }
      if (summary.componentsUpdated) updateWorkingModule(() => nextModule);
      const notice = ksbImportNotice(summary);
      setNoticeAlert({ title: notice.title, message: notice.text, icon: notice.icon, downloadableModule: nextModule });
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : 'Unable to read the uploaded KSB sheet.');
    } finally {
      ksbImportBusyRef.current = false;
    }
  }, [updateWorkingModule, workingModule, workingModuleScopeLock?.ksbSourceId, workspaceKsbProfileEntries, workspaceKsbProfileValue]);

  const duplicateModule = async (module: ModuleCatalogueItem, dialog: DuplicateDialogResult) => {
    setDuplicatingModule(module);
    setDuplicatingModuleComplete(false);
    setActionMessage(null);
    setActionMessageRetry(null);
    setNoticeAlert(null);
    try {
      const source = getDefaultStructure((await loadModuleStructure(moduleStructureIdentifier(module))) || module);
      const sourceProgrammeId = normaliseDeepLinkValue(module.programmeId || module.programmeName || '');
      const targetProgrammeId = normaliseDeepLinkValue(curriculumProgrammeId(dialog.programme));
      const sameProgramme = sourceProgrammeId === targetProgrammeId
        || sourceProgrammeId === normaliseDeepLinkValue(dialog.programme.name);
      let ksbSource: DuplicateKsbSource | undefined;
      if (!sameProgramme) {
        const [allKsbSets, allStandards] = await Promise.all([
          fetchCurriculumKsbSets(undefined, { all: true }),
          fetchCurriculumStandards(),
        ]);
        ksbSource = duplicateTargetKsbSource(dialog.programme, allKsbSets, allStandards)
          || { sourceType: '', sourceId: '', programmeId: curriculumProgrammeId(dialog.programme), programmeName: dialog.programme.name, entries: [] };
      }
      // A copy starts with no learners. The original's learners already meet
      // this content on the original; inheriting or re-assigning them put the
      // same module on their plan twice, doubling progress and hours. The
      // manual roster holds only learners someone assigns to the copy later.
      const duplicate = await duplicateModuleStructure(source, {
        learnerRosterMode: 'manual',
        teamsCopyMode: 'independent',
        keepDates: false,
        startDate: dialog.startDate,
        programmeId: curriculumProgrammeId(dialog.programme),
        programmeName: dialog.programme.name,
        cohortId: dialog.cohort.id,
        cohortName: dialog.cohort.name,
        groupId: dialog.group.id,
        groupName: dialog.group.name,
        ksbSource,
        deliveryMetadata: {
              ...(source.deliveryMetadata || {}),
              cohortId: dialog.cohort.id,
              cohort: dialog.cohort.name,
              groupId: dialog.group.id,
              group: dialog.group.name,
              weekDays: dialog.group.weekDays || source.deliveryMetadata?.weekDays || '',
              startTime: dialog.group.startTime || source.deliveryMetadata?.startTime || '',
              endTime: dialog.group.endTime || source.deliveryMetadata?.endTime || '',
            },
      });
      const report = duplicate.ksbRemapReport as KsbRemapReport | null | undefined;
      const ksbMessage = report && report.unmatched?.length
        ? ` ${report.matchedCount} KSBs matched; ${report.unmatched.length} need review in the saved remap report.`
        : '';
      setNoticeAlert({
        title: 'Module duplicated',
        message: `${duplicate.title} was created in ${dialog.programme.name} / ${dialog.cohort.name} / ${dialog.group.name} with no learners or Teams meeting links. Assign learners and create new meetings on the new module when it is ready.${ksbMessage}`,
      });
      reload();
      await finishLoadingProgress(setDuplicatingModuleComplete);
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : 'Unable to duplicate module.');
    } finally {
      setDuplicatingModule(null);
      setDuplicatingModuleComplete(false);
    }
  };

  const confirmDuplicateModule = async (module: ModuleCatalogueItem) => {
    if (duplicatingModule) return;
    if (module.isFreeCourse) {
      await showCurriculumConfirm({
        title: 'Duplicate free course?',
        text: 'Create an independent copy of this course and its content. Learner assignments and progress stay with the original.',
        confirmButtonText: 'Duplicate free course',
        onConfirm: async () => {
          setDuplicatingModule(module);
          try {
            const source = await loadModuleStructure(moduleStructureIdentifier(module));
            if (!source) throw new Error('The course could not be loaded. Please try again.');
            await duplicateModuleStructure(source);
            await reload({ silent: true });
          } catch (error) {
            setActionMessage(error instanceof Error ? error.message : 'Unable to duplicate free course.');
          } finally {
            setDuplicatingModule(null);
          }
        },
      });
      return;
    }
    const dialog = await showDuplicateModuleSwal(module, {
      programmes: curriculumProgrammes,
      cohorts: scopeCohorts,
      groups: scopeGroups,
    });
    if (!dialog) return;
    await duplicateModule(module, dialog);
  };

  const deleteModule = async (module: ModuleCatalogueItem) => {
    if (deletingModuleId) return;
    setDeletingModuleId(module.catalogueId);
    setActionMessage(null);
    try {
      await deleteModuleStructure(moduleStructureIdentifier(module));
      setHiddenModuleIds(current => new Set(current).add(module.catalogueId));
      if (workingModule?.catalogueId === module.catalogueId) {
        savedModuleSnapshotRef.current = '';
        setWorkingModule(null);
        setSelection(null);
      }
      setStorageVersion(version => version + 1);
      setDeletingModuleId(null);
      setActionMessage(null);
      reload({ silent: true });
    } catch (err) {
      setDeletingModuleId(null);
      setActionMessage(err instanceof Error ? err.message : 'Unable to archive module.');
      throw err;
    }
  };

  const confirmDeleteModule = async (module: ModuleCatalogueItem) => {
    if (deletingModuleId) return;
    const hasUpcomingTeamsSessions = teamsMeetings.some(summary => (
      normaliseDeepLinkValue(summary.moduleCatalogueId) === normaliseDeepLinkValue(module.catalogueId)
      && summary.upcomingCount > 0
    ));
    if (hasUpcomingTeamsSessions) {
      setActionMessage(null);
      setActionMessageRetry(null);
      await showCurriculumAlert({
        title: 'Module could not be archived',
        text: 'This module has an active Teams calendar with future sessions. Cancel the Teams calendar before archiving the module.',
        icon: 'error',
        timer: 6000,
      });
      return;
    }
    const weekCount = module.weekStructure.length || module.weeks || 0;
    const componentCount = module.lessonCount || module.weekStructure.reduce((total, week) => total + week.components.length, 0);
    await showCurriculumConfirm({
      title: 'Archive this module?',
      text: `${module.title} leaves the catalogue with its ${weekCount} weeks, ${componentCount} components, KSB mappings, completion criteria and advanced details. Nothing is deleted - it can be brought back from Curriculum > Archive.`,
      icon: 'warning',
      confirmButtonText: 'Yes, archive module',
      cancelButtonText: 'Cancel',
      successTitle: 'Module archived',
      successText: `${module.title} is in the archive, with everything authored under it.`,
      onConfirm: async () => {
        await deleteModule(module);
      },
      onConfirmError: error => {
        setActionMessage(null);
        setActionMessageRetry(null);
        return {
          title: 'Module could not be archived',
          text: error instanceof Error ? error.message : 'This module could not be archived. Please try again.',
        };
      },
    });
  };

  const clearWorkingModule = useCallback(() => {
    savedModuleSnapshotRef.current = '';
    // Everything the save pipeline knows belonged to the module being left.
    // Carrying a revision or an armed auto-save into the next one would have it
    // write the module just closed, or refuse a module it has never read.
    serverRevisionRef.current = '';
    serverCopyRef.current = null;
    ownDeletedIdsRef.current = new Set();
    explicitRestoreIdsRef.current = new Set();
    liveSyncAfterSaveRef.current = '';
    setModuleConflicts([]);
    autoSaveArmedRef.current = false;
    autoSaveAttemptRef.current = '';
    // Announced about the module being left. Carrying it into the next one
    // would report somebody else's write on a module it never happened to.
    setRemoteUpdate(null);
    setArchivedItemNotice('');
    liveSyncReadAtRef.current = 0;
    setSaveFailure(null);
    setSavingSnapshot('');
    setWorkingModule(null);
    setSelection(null);
    setSettingsOpen(false);
    setPreviewOpen(false);
    setLessonPickerWeekId(null);
    setNoticeAlert(null);
    setActionMessage(null);
    // Browser Forward must reload the module from the restored address.
    deepLinkedModuleRef.current = '';
  }, [setModuleConflicts]);

  const closeWorkingModule = () => {
    clearWorkingModule();
    // Back out of the address too, or a reload from the catalogue would re-open
    // the module the reader just left. The week/component deep-link targets go
    // with it: they only mean anything inside the module that owns them.
    setSearchParams(previous => {
      const params = new URLSearchParams(previous);
      ['module', 'moduleId', 'catalogueId', 'moduleTitle', 'week', 'weekId', 'component', 'componentId', 'settings', 'focus',
        'archived', 'archivedName', 'archivedAt']
        .forEach(key => params.delete(key));
      return params;
    }, { replace: true });
  };

  // A catalogue click adds the editor to browser history. This route stays
  // mounted after browser Back, so clear the editor when its catalogue URL
  // returns instead of leaving the previous module on screen.
  useEffect(() => {
    const moduleTarget = ['module', 'moduleId', 'catalogueId', 'moduleTitle']
      .map(key => searchParams.get(key) || '')
      .find(Boolean) || '';
    if (moduleTarget) {
      pendingModuleNavigationRef.current = '';
      return;
    }
    if (!workingModule || pendingModuleNavigationRef.current) return;
    clearWorkingModule();
  }, [clearWorkingModule, searchParams, workingModule]);

  const restoreSavedWorkingModule = useCallback(() => {
    collaboration.cancel();
    clearPendingVideos();
    if (!savedModuleSnapshotRef.current) return workingModule;
    try {
      const restored = recalculateModule(JSON.parse(savedModuleSnapshotRef.current) as ModuleCatalogueItem);
      setWorkingModule(restored);
      // Discarding puts the workspace back to what was last stored, so whatever
      // the server refused is no longer waiting to be sent.
      setSaveFailure(null);
      autoSaveAttemptRef.current = '';
      return restored;
    } catch {
      return workingModule;
    }
  }, [clearPendingVideos, collaboration, workingModule]);

  const applySelectionSafely = useCallback((nextSelection: Selection, moduleOverride?: ModuleCatalogueItem | null) => {
    const source = moduleOverride || workingModule;
    if (!source) return;
    const week = source.weekStructure.find(item => item.id === nextSelection.weekId);
    if (!week) {
      const firstWeek = source.weekStructure[0];
      setSelection(firstWeek ? { kind: 'week', weekId: firstWeek.id } : null);
      return;
    }
    if (nextSelection.kind === 'component' && !week.components.some(component => component.id === nextSelection.componentId)) {
      setSelection({ kind: 'week', weekId: week.id });
      return;
    }
    setSelection(nextSelection);
  }, [workingModule]);

  /**
   * The module as it is stored now.
   *
   * Through the changes feed when this workspace holds the server's copy of
   * the module: the server sends only the weeks and components whose
   * fingerprints differ, and the rest is rebuilt from the copy -- the same
   * module a full read returns, in kilobytes. A whole read otherwise, or if
   * the feed cannot answer. `unchanged` (only with `allowUnchanged`) means the
   * stored version is the one already held, and nothing was sent at all.
   */
  const readStoredModule = useCallback(async (
    structureId: string,
    options: { allowUnchanged?: boolean } = {},
  ): Promise<{ unchanged: true } | { unchanged: false; module: ModuleCatalogueItem | null }> => {
    const copy = serverCopyRef.current;
    const current = workingModuleRef.current;
    if (copy && current && moduleStructureIdentifier(current) === structureId) {
      try {
        const changes = await loadModuleStructureChanges(structureId, copy, { allowUnchanged: options.allowUnchanged === true });
        if (changes && changes.unchanged === false) return { unchanged: false, module: changes.module };
        if (changes) return { unchanged: true };
      } catch {
        // Read whole below: the feed is a shortcut, never the only way.
      }
    }
    return { unchanged: false, module: await loadModuleStructure(structureId, { skipCache: true }) };
  }, []);

  /**
   * Replace what this workspace holds with the module as it is stored now.
   *
   * The whole structure, not a merge: the weeks and components are the ones the
   * other writer saved, and the revision that arrives with them is what makes
   * the next save from here legal again. Only ever called with nothing unsaved
   * to lose, or after the reader has chosen to let their edits go.
   *
   * Throws rather than returning quietly when the read fails, so a caller
   * showing a confirmation keeps it open and says so instead of reporting a
   * version it never loaded.
   */
  const adoptStoredModule = useCallback(async (options: { skipIfUnchanged?: boolean } = {}): Promise<boolean> => {
    const current = workingModule;
    if (!current) return false;
    const structureId = moduleStructureIdentifier(current);
    if (!structureId) return false;
    // The read can overlap an import or another authoring edit. Capture the
    // exact copy we started reading; installing the response unconditionally
    // would put the workspace back onto the older server copy and make a just-
    // imported KSB mapping appear for a moment before disappearing.
    const snapshotAtRead = moduleSnapshot(current);
    liveSyncReadAtRef.current = Date.now();
    const sequence = liveSyncSequenceRef.current + 1;
    liveSyncSequenceRef.current = sequence;
    // Fresh for the same reason opening a module is: this copy is the one the
    // next save writes back in full, and a cached answer would put pre-write
    // weeks into a workspace that then stores them. Read through the changes
    // feed when this workspace holds the server's copy, so only what changed
    // travels.
    const read = await readStoredModule(structureId, { allowUnchanged: Boolean(options.skipIfUnchanged) });
    // Overtaken while this was in the air. Installing it now would put the
    // workspace back onto a version that has already been superseded, and onto
    // the revision that goes with it -- so the newer read stands and this one
    // is dropped. Not an error: the workspace is up to date, by another route.
    if (liveSyncSequenceRef.current !== sequence) return false;
    if (read.unchanged !== false) return false;
    const remote = read.module;
    if (!remote) throw new Error('The saved version of this module could not be read.');
    const latest = workingModuleRef.current;
    if (
      !latest
      || latest.catalogueId !== current.catalogueId
      || moduleSnapshot(latest) !== snapshotAtRead
    ) return false;
    const stored = recalculateModule(getDefaultStructure({
      ...current,
      ...remote,
      sessionsNumber: remote.sessionsNumber || current.sessionsNumber,
      weeks: remote.weeks || current.weeks,
      sourceModule: current.sourceModule || remote.sourceModule,
      deliveryUsages: (remote as ModuleBuilderListItem).deliveryUsages || (current as ModuleBuilderListItem).deliveryUsages,
    } as ModuleBuilderListItem));
    savedModuleSnapshotRef.current = moduleSnapshot(stored);
    serverRevisionRef.current = stored.structureRevision || remote.structureRevision || '';
    serverCopyRef.current = serverCopyOf(remote);
    // The stored structure has been read back, which is the one condition that
    // makes saving unprompted safe -- the same condition openModule arms on.
    // It is also how a workspace that was disarmed by a conflict is allowed to
    // save again.
    autoSaveArmedRef.current = true;
    setWorkingModule(latest => (latest && latest.catalogueId === current.catalogueId ? stored : latest));
    if (selection) applySelectionSafely(selection, stored);
    setRemoteUpdate(null);
    // Taking the stored module whole answers every open question with theirs.
    setModuleConflicts([]);
    // Nothing of the reader's is waiting any more, so a refusal from before
    // this read is answered rather than left sitting on screen.
    setSaveFailure(null);
    return true;
  }, [applySelectionSafely, readStoredModule, selection, setModuleConflicts, workingModule]);

  /**
   * Fold the stored module into the one the reader is editing.
   *
   * This is what makes two people on one module work. The copy this workspace
   * was last agreed on with the server is the base; the reader's copy and the
   * stored copy are compared against it field by field, week by week, component
   * by component. A field only they changed arrives. A field only the reader
   * changed stays. A field they both changed keeps the reader's and is said out
   * loud -- that sentence is the whole of what the reader has to know.
   *
   * Taking the stored revision afterwards is safe here, and only here, because
   * the copy now in the workspace *contains* their write. The state the old
   * code refused to enter was {revision: theirs, weeks: mine}, which let the
   * next save replace their work with no error raised. This is {revision:
   * theirs, weeks: theirs merged with mine}, which is the thing the revision is
   * supposed to certify.
   *
   * Returns false when nothing was read, so a caller can leave the workspace
   * exactly as it was.
   */
  const mergeStoredIntoWorkspace = useCallback(async (
    structureId: string,
    // The write being read back is this author's own (Module settings): it is
    // folded in without "someone else" being said anywhere.
    options: { ownWrite?: boolean } = {},
  ): Promise<boolean> => {
    liveSyncReadAtRef.current = Date.now();
    const sequence = liveSyncSequenceRef.current + 1;
    liveSyncSequenceRef.current = sequence;
    const read = await readStoredModule(structureId, { allowUnchanged: true }).catch(() => null);
    const remote = read && read.unchanged === false ? read.module : null;
    // A later read has already answered while this one was in the air, so this
    // reply describes a version of the module that has since been superseded.
    // Reported as a success rather than a failure: the workspace HAS been
    // brought up to date, just not by this call, so a save waiting on it is
    // right to go ahead.
    if (liveSyncSequenceRef.current !== sequence) return true;
    const revision = remote?.structureRevision || '';
    // The write was somewhere else in the curriculum: this module is still the
    // one this workspace read, so there is nothing to merge or to mention.
    if (!remote || !revision || revision === serverRevisionRef.current) return false;
    // Read after the await, never before: the reader has been typing into this
    // the whole time the request was in the air.
    const current = workingModuleRef.current;
    if (!current || moduleStructureIdentifier(current) !== structureId) return false;
    const stored = recalculateModule(getDefaultStructure({
      ...current,
      ...remote,
      sessionsNumber: remote.sessionsNumber || current.sessionsNumber,
      weeks: remote.weeks || current.weeks,
      sourceModule: current.sourceModule || remote.sourceModule,
      deliveryUsages: (remote as ModuleBuilderListItem).deliveryUsages || (current as ModuleBuilderListItem).deliveryUsages,
    } as ModuleBuilderListItem));
    const base = savedModuleSnapshotRef.current
      ? JSON.parse(savedModuleSnapshotRef.current) as ModuleCatalogueItem
      : null;
    const result = mergeModuleStructures(base, current, stored, { ownWrite: options.ownWrite });
    const { adopted, collisions } = result;
    // A delayed response can leave only old derived metadata in the draft.
    // Once all authored values match, use the confirmed snapshot so the footer
    // and banner both stop reporting a save that has already completed.
    const merged = !collisions.length && sameAuthoredModule(result.module, stored) ? stored : result.module;
    // What the server holds is the stored copy, so that is what "saved" means
    // from here: the difference between it and the merged copy is exactly the
    // reader's outstanding work, which is what keeps the footer honest.
    savedModuleSnapshotRef.current = moduleSnapshot(stored);
    serverRevisionRef.current = revision;
    serverCopyRef.current = serverCopyOf(remote);
    // A field both of them changed keeps this reader's value on screen, but is
    // now a question rather than a decision: saving waits until they answer it.
    const conflicts = collisions.length
      ? mergeConflictLists(moduleConflictsRef.current, conflictsFromCollisions(merged, collisions))
      : moduleConflictsRef.current;
    if (collisions.length) setModuleConflicts(conflicts);
    // The stored structure has been read back, which is the condition that
    // makes saving unprompted safe again -- including for a workspace a
    // conflict had disarmed -- unless there is a choice still to make.
    autoSaveArmedRef.current = !conflicts.length;
    // Ahead of the render, because a save refused for a conflict merges and
    // then re-sends immediately: the retry has to carry the merged module, and
    // the state it would otherwise read is still a render away.
    if (workingModuleRef.current?.catalogueId === current.catalogueId) workingModuleRef.current = merged;
    setWorkingModule(latest => (latest && latest.catalogueId === current.catalogueId ? merged : latest));
    if (selection) applySelectionSafely(selection, merged);
    // A refusal from before this read has been answered by it: the payload that
    // was turned down has since been merged with what turned it down.
    setSaveFailure(null);
    // The disagreements have their own panel; this line only says that their
    // other changes arrived.
    if (adopted && !options.ownWrite) setRemoteUpdate({ revision, notices: [], adopted });
    return true;
  }, [applySelectionSafely, readStoredModule, selection, setModuleConflicts]);
  mergeStoredRef.current = mergeStoredIntoWorkspace;

  /**
   * The author answered one of the questions the conflict panel asks. When the
   * last is answered, saving resumes: what goes now is a decision, not a guess.
   */
  const settleConflict = useCallback((conflict: ModuleConflict) => {
    const remaining = moduleConflictsRef.current.filter(item => item.key !== conflict.key);
    setModuleConflicts(remaining);
    if (!remaining.length) {
      autoSaveArmedRef.current = true;
      autoSaveAttemptRef.current = '';
      setSaveFailure(null);
      setActionMessage(null);
    }
  }, [setModuleConflicts]);

  /** "Keep mine": the author's version stays. A deleted item they kept is restored on save. */
  const keepMineInConflict = useCallback((conflict: ModuleConflict) => {
    if (conflict.kind === 'remote-deleted' && conflict.itemId) explicitRestoreIdsRef.current.add(conflict.itemId);
    settleConflict(conflict);
  }, [settleConflict]);

  /** "Use theirs": the other editor's version goes into the workspace; nothing else moves. */
  const takeTheirsInConflict = useCallback((conflict: ModuleConflict) => {
    const current = workingModuleRef.current;
    if (current) {
      const next = applyTheirs(current, conflict);
      workingModuleRef.current = next;
      setWorkingModule(latest => (latest && latest.catalogueId === current.catalogueId ? next : latest));
      if (selection) applySelectionSafely(selection, next);
    }
    settleConflict(conflict);
  }, [applySelectionSafely, selection, settleConflict]);

  /**
   * The placement drawer PATCHes the name, dates, tutor and group straight to
   * the store while the builder is holding its own copy of the module, so the
   * workspace has to be told what was just written or it keeps showing the old
   * placement and writes it back on its next save.
   *
   * Which it does depends on the same question everything else here turns on.
   * Nothing unsaved: take the stored module whole -- content and revision
   * together, from one read. Unsaved edits: merge, so the drawer's new dates,
   * tutor and group arrive without the weeks the reader is part-way through
   * being thrown away or held back.
   */
  const syncWorkingModuleFromStore = useCallback(async () => {
    const current = workingModule;
    if (!current) return;
    const structureId = moduleStructureIdentifier(current);
    if (!structureId) return;
    const dirty = hasAuthoredModuleChanges(current, savedModuleSnapshotRef.current);
    if (!dirty) {
      // A failed read leaves the workspace as it was; the drawer has still
      // saved, and the banner or the next write says so.
      await adoptStoredModule().catch(() => undefined);
      return;
    }
    await mergeStoredIntoWorkspace(structureId, { ownWrite: true });
  }, [adoptStoredModule, mergeStoredIntoWorkspace, workingModule]);

  /**
   * What this workspace does when a write lands somewhere else -- another tab,
   * another person, another machine.
   *
   * Nothing unsaved: take it. The reader is looking at a record rather than
   * editing one, and a screen that quietly disagrees with the database is the
   * whole complaint this answers.
   *
   * Unsaved edits: merge the two copies. Their weeks and components arrive,
   * the reader's stay, and the only thing put on screen is the list of fields
   * both of them changed -- where the reader's version is the one kept. That
   * is what lets two people build one module at the same time without either
   * of them losing work or being told to reload.
   */
  const liveSyncWorkingModule = useCallback(async (trigger: 'return' | 'live' = 'return') => {
    const current = workingModule;
    // Nothing open: the catalogue behind this is the live surface.
    if (!current) {
      reload({ silent: true });
      return;
    }
    const structureId = moduleStructureIdentifier(current);
    if (!structureId) return;
    // A save in flight is already deciding what this module is. Reading now
    // would race its reply, and whichever landed second would win -- so the
    // read waits for the save and runs as soon as it settles, rather than
    // being dropped with a colleague's write in it.
    if (savingRef.current) {
      liveSyncAfterSaveRef.current = trigger;
      return;
    }
    if (placementOpenRef.current) {
      liveSyncAfterPlacementRef.current = trigger;
      return;
    }
    const sinceLastRead = Date.now() - liveSyncReadAtRef.current;
    if (sinceLastRead < LIVE_SYNC_MIN_INTERVAL_MS) {
      // Held back, not dropped. A colleague's only save of the hour landing a
      // second after this workspace last looked would otherwise go unmentioned
      // until something else happened to write.
      if (!liveSyncPendingRef.current) {
        liveSyncPendingRef.current = setTimeout(() => {
          liveSyncPendingRef.current = null;
          void liveSyncRef.current(trigger);
        }, LIVE_SYNC_MIN_INTERVAL_MS - sinceLastRead);
      }
      return;
    }
    const dirty = hasAuthoredModuleChanges(current, savedModuleSnapshotRef.current);
    // A live poll that finds the module as it already is (this tab's own save,
    // or a write elsewhere in its group) changes nothing and reloads nothing.
    // Coming back to the tab still refreshes the catalogue, as it always did.
    if (!dirty) {
      // A failed read leaves the workspace exactly as it was. The next write in
      // the estate, or the reader coming back to the tab, asks again.
      const changed = await adoptStoredModule({ skipIfUnchanged: trigger === 'live' }).catch(() => false);
      if (changed || trigger === 'return') reload({ silent: true });
      return;
    }
    const merged = await mergeStoredIntoWorkspace(structureId).catch(() => false);
    if (merged || trigger === 'return') reload({ silent: true });
  }, [adoptStoredModule, mergeStoredIntoWorkspace, reload, workingModule]);

  liveSyncRef.current = liveSyncWorkingModule;
  useEffect(() => () => {
    if (liveSyncPendingRef.current) clearTimeout(liveSyncPendingRef.current);
  }, []);

  // Both triggers: a write heard while the tab is open, and the reader coming
  // back to it. Held off while a module is still opening, because the copy it
  // is about to install is the fresh one anyway.
  useLiveRefresh(liveSyncWorkingModule, { enabled: !openingModule });
  // Somebody else saving this module, heard within a couple of seconds. Off
  // unless the server has live sync switched on (CURRICULUM_LIVE_SYNC); the
  // hook then asks once and stops. Reads only what changed, merges it in, and
  // leaves the reader's unsaved work, selection, dialogs and scroll alone.
  useModuleLiveSync({
    moduleId: workingModule ? moduleStructureIdentifier(workingModule) : '',
    groupId: workingModule?.groupId || '',
    enabled: Boolean(workingModule) && !openingModule && !collaboration.connected,
    onChange: () => { void liveSyncRef.current('live'); },
  });

  const loadRemoteModuleVersion = useCallback(async () => {
    await showCurriculumConfirm({
      title: 'Load the saved version?',
      text: 'Your unsaved edits are dropped and this screen starts again from the version stored now, including the changes the other editor made where the two of you disagreed. This cannot be undone.',
      icon: 'warning',
      confirmButtonText: 'Yes, load it',
      cancelButtonText: 'Keep my edits',
      successTitle: 'Saved version loaded',
      successText: 'You are now editing the version that was just saved.',
      onConfirm: async () => { await adoptStoredModule(); },
    });
  }, [adoptStoredModule]);

  const requestDirtyNavigation = useCallback(async (onNavigate: (moduleAfterDiscard?: ModuleCatalogueItem | null) => void | Promise<void>) => {
    if (saving) return;
    if (!hasUnsavedWorkingModuleChanges) {
      await onNavigate();
      return;
    }
    const result = await Swal.fire({
      title: 'Save changes first?',
      text: 'This module has unsaved edits. Save before continuing, discard the edits, or cancel.',
      icon: 'warning',
      width: 512,
      showCancelButton: true,
      showDenyButton: true,
      confirmButtonText: 'Save',
      denyButtonText: 'Discard',
      cancelButtonText: 'Cancel',
      reverseButtons: true,
      focusCancel: true,
      buttonsStyling: false,
      customClass: {
        popup: 'kbc-standard-swal-popup',
        title: 'kbc-standard-swal-title',
        htmlContainer: 'kbc-standard-swal-text',
        actions: 'kbc-standard-swal-actions',
        confirmButton: 'kbc-standard-swal-confirm',
        denyButton: 'kbc-standard-swal-cancel',
        cancelButton: 'kbc-standard-swal-cancel',
      },
    });
    if (result.isConfirmed) {
      const saved = await persistWorkingModule();
      if (saved) await onNavigate(saved);
      return;
    }
    if (result.isDenied) {
      discardPointDrafts(workingModule?.catalogueId || workingModule?.id || '');
      const restored = restoreSavedWorkingModule();
      await onNavigate(restored);
    }
  }, [discardPointDrafts, workingModule, hasUnsavedWorkingModuleChanges, persistWorkingModule, restoreSavedWorkingModule, saving]);

  const pendingSelectionRef = useRef<{ catalogueId: string; selection: Selection } | null>(null);
  const requestSelectionChange = useCallback((nextSelection: Selection) => {
    setFocusedComponentId('');
    pendingSelectionRef.current = { catalogueId: workingModuleRef.current?.catalogueId || '', selection: nextSelection };
    setSelection(nextSelection);
  }, []);

  useEffect(() => {
    const pending = pendingSelectionRef.current;
    if (!pending) return;
    pendingSelectionRef.current = null;
    // A rail can append and select a component in the same event. Validate
    // after React commits both updates, against the module that owns the click.
    if (pending.catalogueId === workingModule?.catalogueId) applySelectionSafely(pending.selection, workingModule);
  }, [selection, workingModule, applySelectionSafely]);

  useEffect(() => {
    if (!focusedComponentId) return undefined;
    const timer = window.setTimeout(() => setFocusedComponentId(''), 6000);
    return () => window.clearTimeout(timer);
  }, [focusedComponentId]);

  // The dates the weeks run on come from the module's own session plan, so
  // adding or removing a week has to re-read it: week N is session N, and the
  // seventh week of a six-week module lands on the seventh planned delivery day
  // -- the next one the cohort has not closed for a holiday. Reordering weeks
  // does not ask: it moves content around a timetable that stays put.
  //
  // A module is dated on sight as well, which is what gives weeks the builder
  // had to invent (a delivery slot authored as six sessions with no structure
  // saved yet) the dates the rest of the module already runs to. Only a change
  // in the count moves the module's end date -- opening a module is not an edit
  // to when it finishes.
  const deliveryCalendarKey = JSON.stringify([workingModule?.calendarPolicy, workingModule?.startDate, workingModule?.endDate,
    workingModule?.groupId, workingModule?.weeklySchedule, workingModule?.weekStructure.flatMap(week =>
      week.components.filter(item => item.settings?.readingWeekApproval).map(item => item.id))]);
  const plannedWeekCountRef = useRef<{ catalogueId: string; weeks: number; sessions?: number; calendar: string } | null>(null);
  const workingModuleCatalogueId = workingModule?.catalogueId || '';
  const workingModuleWeekCount = workingModule?.weekStructure.length || 0;
  const workingModuleFlatSessionCount = workingModule && moduleUsesSessionRows(workingModule)
    ? workingModule.sessionsNumber : undefined;
  // Keep the fetched plan alongside the module it belongs to. The plan drives
  // both holiday-clash messaging and the dated session preview.
  const [weekSessionPlanState, setWeekSessionPlanState] = useState<{ catalogueId: string; plan: ModuleWeekSessionPlan } | null>(null);
  const workingModuleSessionPlan = weekSessionPlanState?.catalogueId === workingModuleCatalogueId
    ? weekSessionPlanState.plan
    : null;
  sessionPlanRef.current = workingModuleSessionPlan;
  const [sessionPreviewOpen, setSessionPreviewOpen] = useState(false);
  useEffect(() => {
    if (!workingModuleCatalogueId || !workingModuleWeekCount) {
      plannedWeekCountRef.current = null;
      return undefined;
    }
    const planned = plannedWeekCountRef.current;
    if (planned?.catalogueId === workingModuleCatalogueId && planned.weeks === workingModuleWeekCount && planned.sessions === workingModuleFlatSessionCount && planned.calendar === deliveryCalendarKey) return undefined;
    const countChanged = planned?.catalogueId === workingModuleCatalogueId && planned.weeks !== workingModuleWeekCount;
    plannedWeekCountRef.current = { catalogueId: workingModuleCatalogueId, weeks: workingModuleWeekCount, sessions: workingModuleFlatSessionCount, calendar: deliveryCalendarKey };
    let active = true;
    void loadModuleWeekSessionPlan(workingModuleCatalogueId, workingModuleWeekCount).then(plan => {
      if (!active || !plan) return;
      setWeekSessionPlanState({ catalogueId: workingModuleCatalogueId, plan });
      setWorkingModule(current => (
        current && current.catalogueId === workingModuleCatalogueId && current.weekStructure.length === workingModuleWeekCount
          ? applyModuleWeekSessionPlan(current, plan, { followEndDate: countChanged, stored: serverCopyRef.current?.components })
          : current
      ));
    });
    return () => { active = false; };
  }, [workingModuleCatalogueId, workingModuleWeekCount, workingModuleFlatSessionCount, deliveryCalendarKey]);

  // How many live sessions each week holds, in week order. Adding one is the
  // edit that creates a session needing a date, and nothing about the week
  // count changes when it happens -- so the plan effect above never re-ran and
  // the new component sat undated until the next save round-trip told the
  // author it had no date.
  const workingModuleLiveSessionShape = useMemo(
    () => (workingModule?.weekStructure || [])
      .map(week => week.components.filter(component => component.type === 'live-session').length)
      .join(','),
    [workingModule],
  );

  // Date a live session the moment it is added, by the same rule everything
  // else uses: its week owns the group's delivery days inside its own Monday-to-
  // Sunday window, and the session takes the next of them. This only ever fills
  // a component that has no date and no meeting tracked against it, and returns
  // the module untouched when there is nothing to fill, so re-running it cannot
  // move an authored date or a booked occurrence.
  //
  // A week already carrying a live session for each of its delivery days has no
  // date left to give, and an extra session there stays undated rather than
  // being put on a day the group does not deliver.
  useEffect(() => {
    if (!workingModuleSessionPlan || !workingModuleCatalogueId) return;
    setWorkingModule(current => (
      current && current.catalogueId === workingModuleCatalogueId
        ? applyModuleWeekSessionPlan(current, workingModuleSessionPlan, { followEndDate: false, stored: serverCopyRef.current?.components })
        : current
    ));
  }, [workingModuleLiveSessionShape, workingModuleSessionPlan, workingModuleCatalogueId]);

  /**
   * The day each week's live session runs on, keyed by week. This is the same
   * delivered date the week now shows after holiday shifts, so a new live
   * session never lands on the closed slot the plan skipped.
   */
  const liveSessionDateByWeekId = useMemo(() => {
    const plan = weekSessionPlanState?.catalogueId === workingModuleCatalogueId ? weekSessionPlanState.plan : null;
    const byWeekId = new Map<string, string>();
    if (!workingModule || !plan) return byWeekId;
    moduleWeekLiveSessionDates(workingModule, plan.sessions).forEach((dates, index) => {
      const week = workingModule.weekStructure[index];
      if (week && dates[0]) byWeekId.set(week.id, dates[0]);
    });
    return byWeekId;
  }, [workingModule, weekSessionPlanState, workingModuleCatalogueId]);

  // Whichever week is selected (directly, or via one of its components) is
  // always expanded in the Course structure accordion — this is the single
  // source of "make sure the active week's parts are visible."
  useEffect(() => {
    const weekId = selection?.weekId;
    if (!weekId) return;
    setExpandedWeekIds(prev => {
      if (prev.has(weekId) && (ALLOW_MULTIPLE_EXPANDED_WEEKS || prev.size === 1)) return prev;
      return ALLOW_MULTIPLE_EXPANDED_WEEKS ? new Set([...prev, weekId]) : new Set([weekId]);
    });
  }, [selection?.weekId]);

  useEffect(() => {
    if (!hasUnsavedWorkingModuleChanges) return;
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => window.removeEventListener('beforeunload', handleBeforeUnload);
  }, [hasUnsavedWorkingModuleChanges]);

  useEffect(() => {
    if (!noticeAlert) return;
    let active = true;
    showCurriculumAlert({
      title: noticeAlert.title,
      text: noticeAlert.message,
      icon: noticeAlert.icon || 'success',
      confirmButtonText: 'OK',
      denyButtonText: noticeAlert.downloadableModule ? 'Download valid file' : undefined,
      onDeny: noticeAlert.downloadableModule
        ? async () => {
          await exportModuleKsbWorkbook(noticeAlert.downloadableModule!, { fileNameSuffix: '-valid' });
        }
        : undefined,
    }).finally(() => {
      if (active) setNoticeAlert(null);
    });
    return () => {
      active = false;
    };
  }, [noticeAlert]);

  const prepareLive = async (component: ModuleComponent) => {
    const current = workingModuleRef.current;
    const week = current?.weekStructure.find(item => item.id === component.weekId);
    if (!current || !week) return false;
    const plan = sessionPlanRef.current;
    if (!plan && current.startDate && serverCopyRef.current) {
      await showCurriculumAlert({ title: 'Check the delivery plan first', icon: 'warning',
        text: 'The schedule is not available yet. Wait for it to load or reopen the module before adding a session.' });
      return false;
    }
    if (!plan) return true;
    const number = weeksTouchedByHoliday(current, plan).get(week.id)?.[0]?.weekNumber
      || current.weekStructure.indexOf(week) + 1 - (current.weekBoundaryMode === 'calendar' ? 0 : moduleWeekPlanOffset(current, plan.sessions));
    const choice = nextReadingWeekDate(current, week, plan, number);
    if (!choice && !week.liveSessionsClosed) return true;
    const slot = choice?.slot;
    if (!slot || !['admin', 'staff'].includes(auth.account?.role || '')) {
      await showCurriculumAlert({ title: 'Reading week', icon: 'warning', text: !slot
        ? 'There is no free teaching date outside the holiday this week. Choose another week. Your materials are unchanged.'
        : 'Only authorised staff can approve an exceptional live session.' });
      return false;
    }
    const labels = choice.window.holidays.map(h => h.label + ' (' + h.startDate + ')').join(', ');
    const accepted = await showCurriculumConfirm({
      title: 'Add an exceptional session?',
      text: `Reading week due to ${labels}. Allow only ${slot.day}, ${slot.date} for ${current.title} (${current.group || 'this group'})? The week stays a reading week. Saving does not send invitations.`,
      icon: 'warning', confirmButtonText: 'Add exceptional session', cancelButtonText: 'Cancel', onConfirm: async () => {},
    });
    if (!accepted) return false;
    if (workingModuleRef.current !== current || sessionPlanRef.current !== plan) {
      await showCurriculumAlert({ title: 'The module changed', text: 'Review the updated dates and try again.', icon: 'warning' });
      return false;
    }
    component.settings = { ...component.settings, sessionDate: slot.date, sessionDay: slot.day,
      readingWeekRequest: component.id, teamsMeetingScope: 'main' };
    return true;
  };

  if (workingModule) {
    return (
      <PendingVideoFilesContext.Provider value={videoFiles}>
      <CollaborationContext.Provider value={collaboration}>
      <EditScope kind="module" id={workingModule.catalogueId}>
      <WorkspaceShell role="curriculum" roleLabel="Curriculum Designer" navItems={curriculumNavItems} workspaceLabel="Curriculum Studio" pageTitle="Module Builder" pageSubtitle={`${workingModule.title} - authoring workspace`} userName="Rachel Myers" userRole="Curriculum Designer">
        <div className="min-h-[calc(100vh-96px)] bg-background-100 px-3 py-4 sm:px-5 lg:px-6">
          <div className="flex w-full min-w-0 flex-col gap-4">
          <WorkspaceHeader
            module={workingModule}
            programmeOptions={programmeOptions.filter(option => option !== 'All')}
            hierarchy={workingHierarchy}
            scopeLock={workingModuleScopeLock}
            saving={saving}
            saved={!hasUnsavedWorkingModuleChanges}
            onBack={() => { void requestDirtyNavigation(() => closeWorkingModule()); }}
            onProgrammeChange={programmeName => {
              if (workingModuleScopeLock?.locked) return;
              void requestDirtyNavigation(() => {
                updateWorkingModule(module => {
                  const programmeIdentity = resolveProgrammeIdentity(programmeName, module.programmeId);
                  const nextModule = { ...module, programmeName: programmeIdentity.programmeName, programmeId: programmeIdentity.programmeId };
                  const nextProfile = ksbSetForModule(ksbSets, nextModule, curriculumProgrammes);
                  return { ...nextModule, ksbProfileSourceId: nextProfile ? ksbSetSourceId(nextProfile) : '' };
                });
              });
            }}
            ksbProfileOptions={ksbProfileOptions}
            ksbProfileValue={workingModuleScopeLock?.locked ? workingModuleScopeLock.ksbSourceId : workspaceKsbProfileValue}
            standardsLoading={standardsLoading}
            onKsbProfileChange={sourceId => {
              if (workingModuleScopeLock?.locked) return;
              updateWorkingModule(module => ({ ...module, ksbProfileSourceId: cleanKsbSourceId(sourceId) }));
            }}
          />

          <div className="flex flex-wrap justify-end gap-2 py-3">
            <button type="button" onClick={() => setPreviewOpen(true)} className="rounded-lg border border-primary-200 bg-white px-4 py-2 text-sm font-semibold text-primary-700">Preview as learner</button>
            <button type="button" onClick={() => setAiMaterialOpen(true)} className="rounded-lg border border-primary-200 bg-white px-4 py-2 text-sm font-semibold text-primary-700">AI Material</button>
            <AssignedLearners target={{ scope: 'module', id: workingModule.catalogueId, name: workingModule.title }} />
            <button type="button" onClick={() => setSessionResultsOpen(true)} className="rounded-lg bg-primary-600 px-4 py-2 text-sm font-semibold text-white">Sessions & Recordings</button>
          </div>
          {sessionResultsOpen && <SessionResultsDialog moduleId={workingModule.catalogueId || workingModule.id} onClose={() => setSessionResultsOpen(false)} />}
          {aiMaterialOpen && <AiMaterialModal moduleCatalogueId={workingModule.catalogueId || workingModule.id} moduleTitle={workingModule.title} onClose={() => setAiMaterialOpen(false)} />}
          {archivedItemNotice && (
            <div
              data-testid="module-builder-archived-item"
              className="flex items-start justify-between gap-3 rounded-xl border border-amber-200/70 bg-amber-50 px-4 py-3 text-[12px] font-medium text-amber-800"
            >
              <span className="flex min-w-0 items-start gap-2">
                <AppIcon className="ri-archive-line mt-0.5 shrink-0 text-base"></AppIcon>
                <span className="min-w-0">{archivedItemNotice}</span>
              </span>
              <button
                type="button"
                onClick={() => setArchivedItemNotice('')}
                className="shrink-0 rounded-lg border border-amber-200 bg-white px-3 py-1.5 font-bold text-amber-800 hover:bg-amber-100"
              >
                Dismiss
              </button>
            </div>
          )}
          {(saving || saveFailure || (actionMessage && !deletingModuleId)) && (
            <SaveStatusPanel
              saving={saving}
              confirming={confirmingSave}
              unconfirmed={saveFailure?.kind === 'unconfirmed'}
              elapsedSeconds={saveElapsedSeconds}
              error={(actionMessage && !deletingModuleId ? actionMessage : null) || saveFailure?.message || null}
              module={workingModule}
            />
          )}
          <KsbRemapNotice report={workingModule.ksbRemapReport} onReview={() => { void openKsbMap(workingModule); }} />

          {/* The receipt for a merge that has already happened -- their work is
              in the weeks on screen by the time this renders.

              Two shapes, because there are two different things to say. With
              no disagreement it is a quiet line that the screen caught up, in
              the calm colour, because nothing needs deciding. With a
              disagreement it names each field both editors changed and says
              whose version survived, in amber, and offers the one way back:
              dropping this reader's side of it and starting from theirs.
              Neither button is destructive by accident -- loading confirms
              first, and dismissing changes nothing at all. */}
          {remoteUpdate && (
            <div
              data-testid="module-builder-remote-update"
              className={`flex flex-wrap items-start justify-between gap-3 rounded-xl border px-4 py-3 text-[12px] font-medium ${
                remoteUpdate.notices.length
                  ? 'border-amber-200/70 bg-amber-50 text-amber-800'
                  : 'border-primary-200/70 bg-primary-50 text-primary-800'
              }`}
            >
              <span className="flex min-w-0 items-start gap-2">
                <AppIcon className="ri-refresh-line mt-0.5 shrink-0 text-base"></AppIcon>
                <span className="min-w-0">
                  {remoteUpdate.notices.length ? (
                    <>
                      <span className="block font-bold">
                        Someone else saved this module while you were editing. Their changes are now on this screen, and yours are still here.
                      </span>
                      <ul className="mt-1 list-disc space-y-0.5 pl-4">
                        {remoteUpdate.notices.map(notice => <li key={notice}>{notice}</li>)}
                      </ul>
                    </>
                  ) : (
                    <>
                      {remoteUpdate.adopted === 1
                        ? 'One change someone else saved has been added to this screen. Nothing of yours was affected.'
                        : `${remoteUpdate.adopted} changes someone else saved have been added to this screen. Nothing of yours was affected.`}
                    </>
                  )}
                </span>
              </span>
              <span className="flex shrink-0 items-center gap-2">
                {remoteUpdate.notices.length > 0 && (
                  <button
                    type="button"
                    onClick={() => { void loadRemoteModuleVersion(); }}
                    className="rounded-lg border border-amber-300 bg-white px-3 py-1.5 font-bold text-amber-800 hover:bg-amber-100"
                  >
                    Load their version
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setRemoteUpdate(null)}
                  className={`rounded-lg px-3 py-1.5 font-bold ${remoteUpdate.notices.length ? 'text-amber-700 hover:bg-amber-100' : 'text-primary-700 hover:bg-primary-100'}`}
                >
                  {remoteUpdate.notices.length ? 'Keep editing' : 'Got it'}
                </button>
              </span>
            </div>
          )}

          {/* What this author and someone else both changed, each with its two
              choices. Above the weeks rather than over them, so nothing the
              reader is looking at or typing into moves. */}
          <ModuleConflictPanel
            conflicts={moduleConflicts}
            saveOtherFields={collaboration.enabled}
            onKeepMine={keepMineInConflict}
            onUseTheirs={takeTheirsInConflict}
          />

          {workingModuleProgrammeArchived && (
            <ArchivedProgrammeBuilderNotice programmeName={workingModule.programmeName} />
          )}

          {/* One `fieldset` rather than a read-only prop threaded through every
              panel: it disables every control inside it natively, so the weeks,
              components, OTJH, KSB mappings and notes stay on screen and
              readable while none of them can be changed. */}
          <fieldset
            disabled={workingModuleProgrammeArchived}
            aria-disabled={workingModuleProgrammeArchived || undefined}
            data-testid="module-builder-structure"
            className="m-0 min-w-0 border-0 p-0"
          >
          <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[380px_minmax(0,1fr)_290px] 2xl:grid-cols-[420px_minmax(560px,1fr)_310px]">
            <CourseStructure
              pointDrafts={pointDrafts}
              readOnly={workingModuleProgrammeArchived}
              module={workingModule}
              selection={selection}
              dragState={dragState}
              onDragState={setDragState}
              onSelectWeek={weekId => { void requestSelectionChange({ kind: 'week', weekId }); }}
              onSelectComponent={(weekId, componentId) => { void requestSelectionChange({ kind: 'component', weekId, componentId }); }}
              onAddWeekFromTemplate={() => setWeekTemplateImportOpen(true)}
              onReuseComponents={weekId => setReusePickerWeekId(weekId)}
              onCreateTeamsMeeting={() => setModuleTeamsMeetingOpen(true)}
              onReplaceTeamsLinks={() => setReplaceTeamsLinksOpen(true)}
              onRestoreTeamsData={() => setRestoreTeamsDataOpen(true)}
              focusedComponentId={focusedComponentId}
              onAddWeek={() => {
                const week = createEmptyWeek(workingModule.id, workingModule.weekStructure.length + 1);
                updateWorkingModule(module => ({ ...module, weekStructure: [...module.weekStructure, week] }));
                setSelection({ kind: 'week', weekId: week.id });
              }}
              onDeleteWeek={weekId => {
                void confirmDeleteWeek(weekId);
              }}
              onDuplicateWeek={duplicateWeek}
              onDropReorder={targetWeekId => {
                if (!dragState) return;
                // Reordering moves what is taught, not when the module meets, so
                // the dates stay with the positions rather than travelling with
                // the week that was dragged.
                updateWorkingModule(module => ({
                  ...module,
                  weekStructure: resequenceWeekSessionDates(moveById(module.weekStructure, dragState.weekId, targetWeekId)),
                }));
                setDragState(null);
              }}
              onComponentsChange={(weekId, components) => updateWorkingModule(module => preserveComponentSessionSchedules(module, {
                ...module,
                weekStructure: module.weekStructure.map(week => (week.id === weekId ? { ...week, components } : week)),
              }))}
              onCopyComponentToWeek={copyComponentToAnotherWeek}
              onMoveComponentToWeek={moveComponentToAnotherWeek}
              recordingLinks={recordingLinks}
              onWeekHolidayNoteChange={(weekId, next) => updateWorkingModule(module => ({
                ...module,
                weekStructure: module.weekStructure.map(week => (week.id === weekId
                  ? { ...week, holidayNoteEnabled: next.enabled, holidayNote: next.message }
                  : week)),
              }))}
              pointsByType={componentPointsByType}
              plannedSessions={workingModuleSessionPlan?.sessions}
              plannedSlots={workingModuleSessionPlan?.slots}
              closedWeeks={workingModuleSessionPlan?.closedWeeks}
              prepareLive={prepareLive}
              expandedWeekIds={expandedWeekIds}
              onExpandedWeekIdsChange={setExpandedWeekIds}
              allowMultipleExpanded={ALLOW_MULTIPLE_EXPANDED_WEEKS}
            />

            <div className="min-w-0">
              {selectedComponent && selectedWeek ? (
                <ModuleBuilderScrollArea className={`h-[calc(100vh-140px)] min-h-[420px] ${focusedComponentId === selectedComponent.id ? 'rounded-xl ring-2 ring-primary-400 ring-offset-2 ring-offset-background-100' : ''}`} contentClassName="pr-2.5">
                  {focusedComponentId === selectedComponent.id && (
                    <div className="mb-3 flex items-center gap-2 rounded-lg border border-primary-200 bg-primary-50 px-3 py-2 text-[11px] font-semibold text-primary-800" role="status">
                      <AppIcon className="ri-focus-3-line shrink-0 text-primary-600" />
                      This is the component you opened from Audit Trail.
                    </div>
                  )}
                  <EditScope kind="component" id={selectedComponent.id}>
                  <WeekComponentEditor
                    component={selectedComponent}
                    onSelectComponent={componentId => { void requestSelectionChange({ kind: 'component', weekId: selectedWeek.id, componentId }); }}
                    selfStudyOnly={workingModule.isFreeCourse}
                    displayWeek={selectedWeek}
                    onChange={updates => updateWorkingModule(module =>
                      applyModuleComponentUpdate(module, selectedComponent.id, updates),
                    )}
                    onBack={() => requestSelectionChange({ kind: 'week', weekId: selectedWeek.id })}
                    groupOptions={componentGroupOptions}
                    rulePoints={componentPointsByType[selectedComponent.type]}
                    weekScope={weekScopeForModule}
                    weekSessionDate={liveSessionDateByWeekId.get(selectedWeek.id) || selectedWeek.sessionDate}
                    weekSessionTime={selectedWeek.sessionStartTime}
                    uploadResource={uploadComponentForModule}
                    moduleId={workingModule.catalogueId || workingModule.id}
                    recordingLinks={recordingLinks}
                  />
                  </EditScope>
                </ModuleBuilderScrollArea>
              ) : selectedWeek ? (
                <EditScope kind="week" id={selectedWeek.id}>
                <ModuleWeekPanel
                  pointDrafts={pointDrafts}
                  saving={saving}
                  week={selectedWeek}
                  module={workingModule}
                  groupOptions={componentGroupOptions}
                  onChange={updates => updateWorkingModule(module => ({
                    ...module,
                    weekStructure: module.weekStructure.map(week => week.id === selectedWeek.id ? { ...week, ...updates } : week),
                  }))}
                  onAddLesson={() => {
                    setLessonPickerWeekId(selectedWeek.id);
                  }}
                  onReuseComponents={() => setReusePickerWeekId(selectedWeek.id)}
                />
                </EditScope>
              ) : (
                <EmptyEditor onAddWeek={() => {
                  const week = createEmptyWeek(workingModule.id, 1);
                  updateWorkingModule(module => ({ ...module, weekStructure: [week] }));
                  setSelection({ kind: 'week', weekId: week.id });
                }} />
              )}
            </div>

              <div className={collaboration.enabled ? 'min-w-0 self-start xl:sticky xl:top-4' : 'contents'}>
              <ModulePresence collaboration={collaboration} />
              <ApprenticeshipSettings
                module={workingModule}
                week={selectedWeek}
                component={selectedComponent}
                ksbSourceLabels={ksbSourceLabels}
              ksbPrompt={ksbMappingPrompt}
              ksbProfileCount={workspaceKsbProfileEntries.length}
              onExportKsb={() => { void exportKsbSheet(); }}
              onImportKsb={() => ksbImportInputRef.current?.click()}
              onAddKsb={target => setKsbTarget(target)}
              onRemoveKsb={(target, mappingId) => updateWorkingModule(module => removeKsbMapping(module, target, mappingId))}
              onUpdateKsbWeight={(target, mappingId, weight) => updateWorkingModule(module => updateKsbMappingWeight(module, target, mappingId, weight))}
              onUpdateKsbWeightClass={(target, mappingId, weightClass) => updateWorkingModule(module => updateKsbMappingWeightClass(module, target, mappingId, weightClass))}
            />
              </div>
          </div>
          </fieldset>
          <WorkspaceActionFooter
            saving={saving}
            saved={!hasUnsavedWorkingModuleChanges}
            status={workspaceSaveStatus}
            autoSave={autoSaveEnabled}
            onToggleAutoSave={toggleAutoSave}
            locked={workingModuleProgrammeArchived}
            onEditModule={() => openPlacementForm(workingModule)}
            onModuleSettings={() => setSettingsOpen(true)}
            onDelete={() => confirmDeleteModule(workingModule)}
            onSave={() => { void saveWorkingModuleNow(); }}
          />
          <input
            ref={ksbImportInputRef}
            type="file"
            accept=".xlsx,.xls,.csv"
            className="hidden"
            onChange={event => {
              const file = event.target.files?.[0];
              // Reset first so re-uploading the same file name fires change again.
              event.target.value = '';
              if (file) void importKsbSheet(file);
            }}
          />
          </div>
        </div>

        {settingsOpen && (
          <ModuleSettingsModal
            module={workingModule}
            ksbSourceLabels={ksbSourceLabels}
            saving={saving}
            saved={!hasUnsavedWorkingModuleChanges}
            onClose={() => setSettingsOpen(false)}
            onSave={() => { void saveWorkingModuleNow(); }}
            onChange={updates => updateWorkingModule(module => ({ ...module, ...updates }))}
            onCompletionChange={updates => updateWorkingModule(module => ({ ...module, completionCriteria: { ...module.completionCriteria, ...updates } }))}
            onAdvancedChange={updates => updateWorkingModule(module => ({ ...module, advancedDetails: { ...module.advancedDetails, ...updates } }))}
            onAddKsb={() => setKsbTarget({ scope: 'module' })}
            onRemoveKsb={mappingId => updateWorkingModule(module => removeKsbMapping(module, { scope: 'module' }, mappingId))}
            onUpdateKsbWeight={(mappingId, weight) => updateWorkingModule(module => updateKsbMappingWeight(module, { scope: 'module' }, mappingId, weight))}
            onUpdateKsbWeightClass={(mappingId, weightClass) => updateWorkingModule(module => updateKsbMappingWeightClass(module, { scope: 'module' }, mappingId, weightClass))}
          />
        )}
        <ModuleFormDrawer
          open={Boolean(placementModule)}
          module={placementModule}
          programmes={curriculumProgrammes}
          cohorts={moduleFormScope.cohorts}
          groups={moduleFormScope.groups}
          holidays={moduleFormScope.holidays}
          tutorNames={tutorNames}
          onClose={closePlacementForm}
          storedStructure={storedStructureForPlacement}
          onSaved={async () => {
            await syncWorkingModuleFromStore();
            await reload({ silent: true });
          }}
        />
        {previewOpen && (auth.account?.role === 'admin'
          ? <PersonalLearningEntry moduleId={workingModule.catalogueId} title={workingModule.title} unsaved={hasUnsavedWorkingModuleChanges} onClose={() => setPreviewOpen(false)} />
          : <LearnerPreview module={workingModule} initialComponentId={selectedComponent?.id} onClose={() => setPreviewOpen(false)} />)}
        {sessionKsbMappingOpen && (
          <SessionKsbMappingModal
            module={workingModule}
            sourceLabels={ksbSourceLabels}
            onClose={() => setSessionKsbMappingOpen(false)}
          />
        )}
        {lessonPickerWeekId && (
          <ComponentTypeModal
            selfStudyOnly={workingModule.isFreeCourse}
            description="Select one or more component types — use Select all for a blank set of everything. Each becomes an empty component to fill in; nothing is copied from a saved template."
            onClose={() => setLessonPickerWeekId(null)}
            onAdd={async types => {
              if (workingModule.isFreeCourse) requireSelfStudyContent(types);
              const week = workingModule.weekStructure.find(item => item.id === lessonPickerWeekId);
              if (!week) return;
              // Each live session arrives with its session recording right after it, linked.
              const picked = createNamedComponents(week, types);
              for (const component of picked) {
                if (component.type === 'live-session' && !await prepareLive(component)) return;
              }
              const components = withLinkedRecordings(picked, () => createNamedComponent(week, 'recording-placeholder'));
              if (!components.length) return;
              const liveSessions = components.filter(component => component.type === 'live-session').length;
              if (!picked.some(c => c.settings.readingWeekRequest) && !(await confirmLiveSessionSlotOverflow(weekSlotOverflow(week.id, liveSessions)))) return;
              updateWorkingModule(module => ({
                ...module,
                weekStructure: module.weekStructure.map(item => item.id === week.id ? { ...item, components: [...item.components, ...components] } : item),
              }));
              setSelection({ kind: 'component', weekId: week.id, componentId: components[components.length - 1].id });
              setLessonPickerWeekId(null);
            }}
          />
        )}
        {weekTemplateImportOpen && workingModule && (
          <WeekTemplateImportModal
            scope={{ programmeId: workingModule.programmeId, programmeName: workingModule.programmeName }}
            onClose={() => setWeekTemplateImportOpen(false)}
            onImport={importWeekTemplateAsNewWeek}
          />
        )}
        {moduleTeamsMeetingOpen && workingModule && !workingModule.isFreeCourse && (
          /* The same create form the Teams Meetings page shows, opened over the
             builder rather than instead of it. No component: the calendar is
             the module's, so every live session it holds takes its own day's
             link back from the series that was just created. */
          <TeamsMeetingModal
            module={workingModule}
            unsavedChanges={hasUnsavedWorkingModuleChanges}
            onSaveModule={saveWorkingModuleNow}
            moduleSaving={saving}
            moduleSaveError={actionMessage || saveFailure?.message}
            onRestored={restored => {
              if (restored.catalogueId !== workingModule.catalogueId) return;
              const next = recalculateModule({ ...workingModule, ...restored, sourceModule: workingModule.sourceModule || restored.sourceModule });
              savedModuleSnapshotRef.current = moduleSnapshot(next);
              serverRevisionRef.current = restored.structureRevision || '';
              setWorkingModule(next);
            }}
            onClose={() => setModuleTeamsMeetingOpen(false)}
          />
        )}
        {restoreTeamsDataOpen && workingModule && (
          <RestoreTeamsDataDialog
            module={workingModule}
            unsavedChanges={hasUnsavedWorkingModuleChanges}
            onRestored={restored => {
              if (restored.catalogueId !== workingModule.catalogueId) return;
              const next = recalculateModule({ ...workingModule, ...restored, sourceModule: workingModule.sourceModule || restored.sourceModule });
              savedModuleSnapshotRef.current = moduleSnapshot(next);
              serverRevisionRef.current = restored.structureRevision || '';
              setWorkingModule(next);
            }}
            onClose={() => setRestoreTeamsDataOpen(false)}
          />
        )}
        {replaceTeamsLinksOpen && workingModule && (
          <ReplaceTeamsLinksDialog
            weeks={workingModule.weekStructure}
            moduleId={workingModule.catalogueId}
            unsavedChanges={hasUnsavedWorkingModuleChanges}
            onSeriesLinked={restored => {
              if (restored.catalogueId !== workingModuleRef.current?.catalogueId) return;
              const current = workingModuleRef.current;
              if (hasAuthoredModuleChanges(current, savedModuleSnapshotRef.current)) {
                setActionMessage('The series was linked. Your newer unsaved edits were kept; save or reload this module to refresh its calendar.');
                setReplaceTeamsLinksOpen(false);
                return;
              }
              const next = recalculateModule({ ...current, ...restored, sourceModule: current.sourceModule || restored.sourceModule });
              savedModuleSnapshotRef.current = moduleSnapshot(next);
              serverRevisionRef.current = restored.structureRevision || '';
              setWorkingModule(next);
              setReplaceTeamsLinksOpen(false);
            }}
            onClose={() => setReplaceTeamsLinksOpen(false)}
            onApply={applyTeamsLinkReplacement}
          />
        )}
        {reusePickerWeekId && (
          <ComponentLibraryModal
            selfStudyOnly={workingModule.isFreeCourse}
            weekLabel={(() => {
              const week = workingModule.weekStructure.find(item => item.id === reusePickerWeekId);
              return week ? `Week ${week.weekNumber}${week.title ? ` — ${week.title}` : ''}` : 'this week';
            })()}
            onClose={() => setReusePickerWeekId(null)}
            onAddMany={picked => addLibraryComponentsToWeek(reusePickerWeekId, picked)}
          />
        )}
        {openingModule && (
          <OpeningModuleAlert
            title={openingModule.title}
            mode={openingModule.mode}
            complete={openingModuleComplete}
          />
        )}
        {duplicatingModule && (
          <ModuleBusyAlert
            title="Duplicating module..."
            message={`Copying ${duplicatingModule.title}, weeks, components and mappings.`}
            detail="Creating an independent draft copy..."
            icon="ri-file-copy-line"
            complete={duplicatingModuleComplete}
          />
        )}
        {ksbTarget && (
            <KsbSelectorModal
              standards={standards}
            standardsLoading={standardsLoading && !standards.length}
            ksbSets={ksbSets}
            ksbSetsLoading={ksbSetsLoading}
            initialSourceId={workspaceKsbProfileValue}
            lockedSourceId={workspaceKsbProfileValue}
            onClose={() => setKsbTarget(null)}
            onAddMany={(items) => {
              updateWorkingModule(module => items.reduce(
                (current, item) => addKsbMapping(current, ksbTarget, item.option, item.weight, item.weightClass),
                module,
              ));
              setKsbTarget(null);
            }}
          />
        )}
      </WorkspaceShell>
      </EditScope>
      </CollaborationContext.Provider>
      </PendingVideoFilesContext.Provider>
    );
  }

  return (
    <WorkspaceShell role="curriculum" roleLabel="Curriculum Designer" navItems={curriculumNavItems} workspaceLabel="Curriculum Studio" pageTitle="Module Builder" pageSubtitle={`${catalogueModules.length} modules - ${published} published - ${draftCount} draft - ${totalComponents} components`} userName="Rachel Myers" userRole="Curriculum Designer">
      <div className={catalogueStyles.page}>
        <div className={catalogueStyles.backdrop} aria-hidden="true">
          <img src="/assets/patterns/kbc-ibis-wreath.webp" alt="" className={catalogueStyles.ibis} decoding="async" />
          <img src="/assets/patterns/kbc-horse-growth.webp" alt="" className={catalogueStyles.horse} decoding="async" />
        </div>
        <div className={catalogueStyles.summary}>
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex min-w-0 items-center gap-3">
              <span className="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-primary-50 text-primary-600 ring-1 ring-primary-100">
                <AppIcon className="ri-layout-4-line text-xl"></AppIcon>
              </span>
              <div className="min-w-0">
                <h2 className="text-lg font-heading font-bold text-foreground-950">Module Builder</h2>
                <p className="mt-1 max-w-2xl text-[12px] leading-5 text-foreground-500">
                  {loading ? <LoadingSkeleton label="Loading live LMS modules..." variant="text" /> : 'Manage module structures, delivery scope and KSB mapping in one workspace.'}
                </p>
              </div>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <button onClick={() => { setCreateFreeCourse(true); setCreateOpen(true); }} disabled={saving} className="inline-flex h-10 items-center justify-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-4 text-[12px] font-bold text-primary-700 transition-smooth hover:bg-primary-100 disabled:cursor-wait disabled:opacity-70">
                <AppIcon className="ri-add-line"></AppIcon>
                Free course
              </button>
              <button onClick={() => setCreateOpen(true)} disabled={saving} className="inline-flex h-10 items-center justify-center gap-1.5 rounded-lg bg-primary-600 px-4 text-[12px] font-bold text-white shadow-sm transition-smooth hover:bg-primary-700 disabled:cursor-wait disabled:opacity-70">
                <AppIcon className="ri-add-line"></AppIcon>
                New module
              </button>
            </div>
          </div>
          <div className={catalogueStyles.summaryStats}>
            <BuilderStatChip icon="ri-stack-line" label="Modules" value={catalogueModules.length} />
            <BuilderStatChip icon="ri-route-line" label="Deliveries" value={deliveryStats.deliveries} />
            <BuilderStatChip icon="ri-presentation-line" label="With tutor" value={deliveryStats.withTutor} />
            <BuilderStatChip icon="ri-calendar-2-line" label="Weeks" value={deliveryStats.sessions} />
            <BuilderStatChip icon="ri-vidicon-line" label="Teams meetings" value={deliveryStats.teams} />
          </div>
        </div>

        {error && (
          <div className="flex items-center justify-between gap-3 rounded-xl border border-red-200/60 bg-red-50 px-4 py-3 text-[12px] font-medium text-red-700">
            <span>Unable to refresh modules: {error}</span>
            <button type="button" onClick={() => reload()} className="shrink-0 rounded-lg border border-red-200 bg-white px-3 py-1.5 font-bold text-red-700 hover:bg-red-100">
              Retry
            </button>
          </div>
        )}
        {actionMessage && !deletingModuleId && (
          <div className="flex items-center justify-between gap-3 rounded-xl border border-red-200/60 bg-red-50 px-4 py-3 text-[12px] font-medium text-red-700">
            <span>{actionMessage}</span>
            <span className="flex shrink-0 items-center gap-2">
              {actionMessageRetry && (
                <button
                  type="button"
                  onClick={() => { const retry = actionMessageRetry; setActionMessage(null); setActionMessageRetry(null); retry?.(); }}
                  className="rounded-lg border border-red-200 bg-white px-3 py-1.5 font-bold text-red-700 hover:bg-red-100"
                >
                  Retry
                </button>
              )}
              <button
                type="button"
                onClick={() => { setActionMessage(null); setActionMessageRetry(null); }}
                aria-label="Dismiss"
                className="rounded-lg px-2 py-1.5 text-red-600 hover:bg-red-100"
              >
                <AppIcon className="ri-close-line text-sm"></AppIcon>
              </button>
            </span>
          </div>
        )}

        <div className={catalogueStyles.catalogue}>
          <div className={`space-y-3 ${catalogueStyles.toolbar}`}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="min-w-0 flex-[1_1_22rem]">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-[13px] font-bold text-foreground-950">Module catalogue</p>
                  <span className="rounded-full bg-background-100 px-2.5 py-1 text-[10px] font-bold text-foreground-500">{filtered.length} shown</span>
                  <span className={`text-[10px] font-semibold ${catalogueMode === 'active' ? 'text-emerald-700' : 'text-foreground-500'}`}>{freeCoursesOnly ? 'Free courses' : allModules ? 'All modules' : 'Active modules'}</span>
                </div>
                <p className="mt-1 text-[11px] text-foreground-500">Scoped modules can share titles while keeping their own programme, delivery and KSB mapping.</p>
              </div>
              <div className="flex min-w-0 flex-wrap items-center justify-end gap-2 sm:flex-nowrap xl:shrink-0">
                <div role="group" aria-label="Catalogue view" className="grid w-full min-w-0 grid-cols-3 gap-1 rounded-xl border border-background-200 bg-background-100 p-1 sm:flex sm:w-auto">
                  <button
                    type="button"
                    aria-pressed={catalogueMode === 'active'}
                    onClick={() => changeFilter(() => setCatalogueMode('active'))}
                    className={`inline-flex h-14 min-w-0 flex-col items-center justify-center gap-0.5 rounded-lg border px-2 text-[11px] font-bold leading-tight transition-smooth focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-400 sm:h-9 sm:flex-row sm:gap-1.5 sm:whitespace-nowrap sm:px-3 sm:text-[12px] ${catalogueMode === 'active' ? 'border-emerald-200 bg-emerald-50 text-emerald-800 shadow-sm' : 'border-transparent text-foreground-600 hover:bg-background-50'}`}
                  >
                    <span className="inline-flex min-w-0 items-center gap-1.5">
                      <AppIcon className="ri-checkbox-circle-line hidden text-sm sm:inline-block" />
                      Active
                    </span>
                    <span className="shrink-0 rounded-md bg-background-50/70 px-1.5 py-0.5 text-[10px] tabular-nums" aria-hidden="true">{catalogueActivity.data ? activeModules.length : '—'}</span>
                  </button>
                  <button
                    type="button"
                    aria-pressed={allModules}
                    onClick={() => changeFilter(() => setCatalogueMode('all'))}
                    className={`inline-flex h-14 min-w-0 flex-col items-center justify-center gap-0.5 rounded-lg border px-2 text-[11px] font-bold leading-tight transition-smooth focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-400 sm:h-9 sm:flex-row sm:gap-1.5 sm:whitespace-nowrap sm:px-3 sm:text-[12px] ${allModules ? 'border-primary-200 bg-primary-50 text-primary-700 shadow-sm' : 'border-transparent text-foreground-600 hover:bg-background-50'}`}
                  >
                    <span className="inline-flex min-w-0 items-center gap-1.5">
                      <AppIcon className="ri-stack-line hidden text-sm sm:inline-block" />
                      All modules
                    </span>
                    <span className="shrink-0 rounded-md bg-background-50/70 px-1.5 py-0.5 text-[10px] tabular-nums" aria-hidden="true">{loading && !modules.length ? '—' : matchingModules.length}</span>
                  </button>
                  <button
                    type="button"
                    aria-pressed={freeCoursesOnly}
                    onClick={() => changeFilter(() => setCatalogueMode('free'))}
                    className={`inline-flex h-14 min-w-0 flex-col items-center justify-center gap-0.5 rounded-lg border px-2 text-[11px] font-bold leading-tight transition-smooth focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-400 sm:h-9 sm:flex-row sm:gap-1.5 sm:whitespace-nowrap sm:px-3 sm:text-[12px] ${freeCoursesOnly ? 'border-primary-200 bg-primary-50 text-primary-700 shadow-sm' : 'border-transparent text-foreground-600 hover:bg-background-50'}`}
                  >
                    <span className="inline-flex min-w-0 items-center gap-1.5">
                      <AppIcon className="ri-book-open-line hidden text-sm sm:inline-block" />
                      Free courses
                    </span>
                    <span className="shrink-0 rounded-md bg-background-50/70 px-1.5 py-0.5 text-[10px] tabular-nums" aria-hidden="true">{loading && !modules.length ? '—' : freeCourses.length}</span>
                  </button>
                </div>
                <button
                  type="button"
                  disabled={catalogueMode === 'active' && !search && programmeFilter === 'All' && !deliveryFiltersActive}
                  onClick={() => changeFilter(() => {
                    setCatalogueMode('active');
                    setSearch('');
                    setProgrammeFilter('All');
                    setCohortFilter('');
                    setGroupFilter('');
                    setTutorFilter('');
                  })}
                  className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-lg border border-background-200 bg-background-50 px-3 text-[12px] font-bold text-foreground-600 transition-smooth hover:bg-background-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-400 disabled:opacity-40 disabled:hover:bg-background-50"
                >
                  <AppIcon className="ri-refresh-line text-sm"></AppIcon>
                  Reset
                </button>
              </div>
            </div>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 2xl:grid-cols-12">
              <div className="relative min-w-0 sm:col-span-2 2xl:col-span-4">
                <AppIcon className="ri-search-line absolute left-3 top-1/2 -translate-y-1/2 text-foreground-400 text-sm"></AppIcon>
                <input type="text" aria-label="Search modules" value={search} onChange={event => { const value = event.target.value; changeFilter(() => setSearch(value)); }} placeholder="Search modules, tutors, cohorts..." className="h-11 w-full rounded-lg border border-foreground-200/70 bg-background-100 pl-9 pr-3 text-[13px] text-foreground-900 outline-none transition-smooth placeholder:text-foreground-400 focus:border-primary-300 focus:bg-background-50" />
              </div>
              {!freeCoursesOnly && <>
              <SelectMenu
                ariaLabel="Programme"
                value={programmeFilter}
                placeholder={programmeFilter === 'All' ? 'All programmes' : programmeFilter}
                onChange={value => changeFilter(() => {
                  setProgrammeFilter(value);
                  setCohortFilter('');
                  setGroupFilter('');
                })}
                options={programmeOptions.map(option => ({ value: option, label: option === 'All' ? 'All programmes' : option }))}
                size="sm"
                className="min-w-0 w-full 2xl:col-span-2"
              />
              {/* Empty here now means the records genuinely do not exist, not
                  that no module reaches them, so the labels can say so plainly. */}
              <SelectMenu
                ariaLabel="Cohort"
                value={cohortFilter}
                onChange={value => changeFilter(() => { setCohortFilter(value); setGroupFilter(''); })}
                disabled={programmeFilter === 'All'}
                options={cohortFilterOptions}
                placeholder={cohortFilterOptions.length
                  ? 'All cohorts'
                  : programmeFilter === 'All' ? 'Choose programme first' : 'No cohorts in this programme'}
                clearable
                size="sm"
                className="min-w-0 w-full 2xl:col-span-2"
              />
              <SelectMenu
                ariaLabel="Group"
                value={groupFilter}
                onChange={value => changeFilter(() => setGroupFilter(value))}
                disabled={programmeFilter === 'All' || !cohortFilter}
                options={groupFilterOptions}
                placeholder={groupFilterOptions.length
                  ? 'All groups'
                  : !cohortFilter ? 'Choose cohort first' : 'No groups in this cohort'}
                clearable
                size="sm"
                className="min-w-0 w-full 2xl:col-span-2"
              />
              <SelectMenu
                ariaLabel="Tutor"
                value={tutorFilter}
                onChange={value => changeFilter(() => setTutorFilter(value))}
                options={tutorNames.map(name => ({ value: name, label: name }))}
                placeholder="All tutors"
                clearable
                size="sm"
                className="min-w-0 w-full 2xl:col-span-2"
              />
              </>}
            </div>
          </div>
          {catalogueActivity.error && !freeCoursesOnly && <div role="status" className="flex flex-wrap items-center gap-2 px-4 py-2 text-[12px] text-amber-800">
            <span>{catalogueActivity.error}</span>
            <button type="button" onClick={catalogueActivity.reload} className="font-semibold underline">Retry activity check</button>
          </div>}
          {meetingsError && !freeCoursesOnly && <div role="status" className="flex flex-wrap items-center gap-2 px-4 py-2 text-[12px] text-amber-800">
            <span>{meetingsError}</span>
            <button type="button" onClick={reloadMeetings} className="font-semibold underline">Retry session counts</button>
          </div>}
          <div className={`module-catalogue-scroll ${catalogueStyles.list}`}>
            {/* The skeleton stands in for a catalogue that has never been read.
                Once rows are on screen a re-read keeps them there: somebody
                else's save moves the shared epoch while this reader is part-way
                through their own work, and replacing what they are reading with
                grey bars loses their scroll position and their place for no
                reason. The subtitle already says a read is in flight. */}
            {(loading && !modules.length) || (catalogueMode === 'active' && !catalogueActivity.data && !catalogueActivity.error) ? (
              <ModuleListSkeleton />
            ) : filtered.length > 0 ? (
              <div className={catalogueStyles.moduleList}>
                {filtered.map(module => (
                  <ModuleCatalogueCard
                    key={module.catalogueId}
                    module={module}
                    active={catalogueModuleActive(catalogueActivity.data?.[module.catalogueId], catalogueActivity.today)}
                    source={catalogueActivity.data?.[module.catalogueId]?.source || (module.sourceModule?.sourceType === 'mba-legacy' ? 'old_lms' : ['module_authoring', 'authoring', 'training_plan'].includes(module.sourceModule?.sourceType || '') ? 'new_lms' : 'unknown')}
                    teamsSummary={teamsByModule.get(normaliseDeepLinkValue(module.catalogueId))}
                    onKsbMap={() => { void openKsbMap(module); }}
                    ksbMapLoading={ksbMapLoadingId === (module.catalogueId || moduleStructureIdentifier(module) || module.title)}
                    onLearners={() => openLearnerAction(module)}
                    // Opening a module from the catalogue is a real drill-in:
                    // keep the catalogue entry in browser history so Back
                    // returns to this list instead of the page that led here.
                    onBuild={() => openModule(module, false, 'push')}
                    onSettings={() => openPlacementForm(module)}
                    onDuplicate={() => void confirmDuplicateModule(module)}
                    onMove={() => setMovingFreeCourse(module)}
                    onDelete={() => confirmDeleteModule(module)}
                  />
                ))}
              </div>
            ) : catalogueModules.length > 0 ? (
              <div className="flex flex-col items-center justify-center gap-3 px-4 py-16 text-center">
                <span className="grid h-14 w-14 place-items-center rounded-full bg-background-100 text-foreground-300">
                  <AppIcon className="ri-search-eye-line text-2xl"></AppIcon>
                </span>
                <div>
                  <p className="text-[13px] font-semibold text-foreground-700">{freeCoursesOnly ? 'No free courses match the current search.' : allModules ? 'No modules match the current filters.' : 'No active modules match the current filters.'}</p>
                  <p className="mt-1 text-[12px] text-foreground-400">{freeCoursesOnly ? 'Try another search or create a free course.' : allModules ? 'Try changing the search, or the programme, cohort, group or tutor filter.' : 'Choose All modules to see other modules, or adjust the current filters.'}</p>
                </div>
                <button
                  type="button"
                  onClick={() => changeFilter(() => {
                    setCatalogueMode('active');
                    setSearch('');
                    setProgrammeFilter('All');
                    setCohortFilter('');
                    setGroupFilter('');
                    setTutorFilter('');
                  })}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-background-200 bg-background-50 px-3 text-[12px] font-bold text-foreground-600 transition-smooth hover:bg-background-100"
                >
                  <AppIcon className="ri-refresh-line text-sm"></AppIcon>
                  Reset filters
                </button>
              </div>
            ) : (
              <div className="flex flex-col items-center justify-center gap-3 px-4 py-16 text-center">
                <span className="grid h-14 w-14 place-items-center rounded-full bg-primary-50 text-primary-500">
                  <AppIcon className="ri-book-open-line text-2xl"></AppIcon>
                </span>
                <div>
                  <p className="text-[13px] font-semibold text-foreground-700">No modules yet</p>
                  <p className="mt-1 max-w-xs text-[12px] text-foreground-400">Create your first module to start mapping its delivery, weeks and KSBs.</p>
                </div>
                <button
                  type="button"
                  onClick={() => setCreateOpen(true)}
                  disabled={saving}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-primary-600 px-3 text-[12px] font-bold text-white shadow-sm transition-smooth hover:bg-primary-700 disabled:cursor-wait disabled:opacity-70"
                >
                  <AppIcon className="ri-add-line text-sm"></AppIcon>
                  New module
                </button>
              </div>
            )}
          </div>
        </div>
        {movingFreeCourse && <FreeCourseMoveDrawer
          key={movingFreeCourse.catalogueId}
          module={movingFreeCourse}
          programmes={curriculumProgrammes}
          onClose={() => setMovingFreeCourse(null)}
          onMoved={async result => {
            // The hook reports load failures through state, so first verify a
            // fresh read here. The drawer can then retry a failed refresh
            // without repeating a conversion that already committed.
            await fetchCurriculumModules(undefined, { compact: true, revalidate: true });
            await reload({ silent: true, revalidate: false });
            announceModuleWrite(result.moduleCatalogueId);
            refreshAssignedLearners?.({ scope: 'module', id: result.moduleCatalogueId, name: movingFreeCourse.title });
            changeFilter(() => {
              setCatalogueMode('all');
              setProgrammeFilter(result.programmeName);
              setCohortFilter(result.cohortId);
              setGroupFilter(result.groupId);
              setTutorFilter('');
              setSearch('');
            });
            setMovingFreeCourse(null);
            setNoticeAlert({ title: 'Course moved', message: `${movingFreeCourse.title} is now a module in ${result.programmeName} / ${result.cohortName} / ${result.groupName}. Its content, hours and learner history have been preserved.` });
          }}
        />}
        <ModuleFormDrawer
          open={createOpen}
          freeCourse={createFreeCourse}
          defaults={{
            programmeId: programmeFilter === 'All' ? '' : resolveProgrammeIdentity(programmeFilter).programmeId,
            cohortId: cohortFilter,
            groupId: groupFilter,
          }}
          programmes={curriculumProgrammes}
          cohorts={moduleFormScope.cohorts}
          groups={moduleFormScope.groups}
          holidays={moduleFormScope.holidays}
          tutorNames={tutorNames}
          onClose={closeCreateDrawer}
          onSaved={saved => {
            if (createFreeCourse) changeFilter(() => {
              setCatalogueMode('free');
              setProgrammeFilter('All');
              setCohortFilter('');
              setGroupFilter('');
              setTutorFilter('');
              setSearch('');
            });
            return openSavedModule(saved);
          }}
        />
        <ModuleFormDrawer
          open={Boolean(placementModule)}
          module={placementModule}
          programmes={curriculumProgrammes}
          cohorts={moduleFormScope.cohorts}
          groups={moduleFormScope.groups}
          holidays={moduleFormScope.holidays}
          tutorNames={tutorNames}
          onClose={closePlacementForm}
          storedStructure={storedStructureForPlacement}
          onSaved={async () => {
            await reload({ silent: true });
          }}
        />
        {ksbMapDisplayModule && (
          <ModuleKsbMapModal
            module={ksbMapDisplayModule}
            sourceLabels={ksbSourceLabels}
            ksbSets={ksbSets}
            standards={standards}
            programmes={curriculumProgrammes}
            onClose={() => setKsbMapModule(null)}
            onBuild={() => {
              const module = ksbMapDisplayModule;
              setKsbMapModule(null);
              void openModule(module, false, 'push');
            }}
          />
        )}
        {programmeKsbMap && (
          <ProgrammeKsbMapModal
            programmeName={programmeKsbMap.programmeName}
            modules={programmeKsbMap.modules}
            sourceLabels={ksbSourceLabels}
            onClose={() => setProgrammeKsbMap(null)}
          />
        )}
        <LearnerAssignmentDrawer
          target={learnerAssignmentTarget}
          onClose={() => setLearnerAssignmentTarget(null)}
          onAssigned={result => {
            const catalogueId = learnerAssignmentModuleIdRef.current;
            setLearnerAssignmentTarget(null);
            if (catalogueId) setLearnerCountOverrides(previous => ({ ...previous, [catalogueId]: result.learnerCount }));
            if (catalogueId) refreshAssignedLearners?.({ scope: 'module', id: catalogueId, name: '' });
            if (learnerAssignmentTarget) learnerDirectory?.statusStore.refresh(learnerAssignmentTarget);
            void reload({ silent: true });
          }}
        />
        {learnerProgress && (
          <ModuleLearnerProgressDialog
            key={learnerProgress.target.id}
            moduleName={learnerProgress.target.name}
            moduleId={learnerProgress.target.id}
            impact={learnerProgress.impact}
            assignedLearners={learnerProgress.assignedLearners}
            initialStatus={searchParams.get('learnerStatus') || 'all'}
            onStatusChange={status => setSearchParams(previous => {
              const next = new URLSearchParams(previous);
              if (status === 'all') next.delete('learnerStatus');
              else next.set('learnerStatus', status);
              return next;
            }, { replace: true })}
            onClose={() => {
              setLearnerProgress(null);
              rememberOpenLearners('');
            }}
            onAssignMore={() => {
              setLearnerProgress(null);
              rememberOpenLearners('');
              setLearnerAssignmentTarget(learnerProgress.target);
            }}
            onRemoveLearner={async learner => {
              const learnerId = String(learner.id);
              const result = await unassignCurriculumLearners(learnerProgress.target, [learnerId]);
              const failedIds = new Set((result.failedIds || []).map(String));
              if (failedIds.has(learnerId)) {
                throw new Error(result.failureMessage || 'Unable to remove this learner from the module.');
              }
              setLearnerProgress(current => current
                ? { ...current, assignedLearners: current.assignedLearners.filter(row => String(row.id) !== learnerId) }
                : current);
              learnerDirectory?.statusStore.refresh(learnerProgress.target);
              const catalogueId = learnerAssignmentModuleIdRef.current;
              if (catalogueId) {
                refreshAssignedLearners?.({ scope: 'module', id: catalogueId, name: '' });
                setLearnerCountOverrides(previous => ({
                  ...previous,
                  [catalogueId]: Math.max(0, (previous[catalogueId] ?? learnerProgress.assignedLearners.length) - 1),
                }));
              }
              void reload({ silent: true });
            }}
          />
        )}
        {openingModule && (
          <OpeningModuleAlert
            title={openingModule.title}
            mode={openingModule.mode}
            complete={openingModuleComplete}
          />
        )}
        {duplicatingModule && (
          <ModuleBusyAlert
            title="Duplicating module..."
            message={`Copying ${duplicatingModule.title}, weeks, components and mappings.`}
            detail="Creating an independent draft copy..."
            icon="ri-file-copy-line"
            complete={duplicatingModuleComplete}
          />
        )}
      </div>
    </WorkspaceShell>
  );
}

// Only the two states worth taking space for: a save in flight, and one that
// failed. A finished save says so in the footer and nowhere else.
function SaveStatusPanel({ saving, confirming, unconfirmed, elapsedSeconds, error, module }: {
  saving: boolean;
  confirming: boolean;
  unconfirmed: boolean;
  elapsedSeconds: number;
  error: string | null;
  module: ModuleCatalogueItem;
}) {
  const componentCount = module.weekStructure.reduce((total, week) => total + week.components.length, 0);
  const tone = error && !unconfirmed ? 'red' : 'amber';
  const icon = error ? 'ri-error-warning-line' : 'ri-loader-4-line animate-spin';
  const title = confirming ? 'Checking saved changes' : unconfirmed ? 'Save not confirmed'
    : error ? 'Save failed' : elapsedSeconds > 8 ? 'Still saving module structure' : 'Saving module structure';
  const message = (confirming ? 'Checking whether your changes reached the LMS. Video copying continues separately.' : error)
    || `${module.weekStructure.length} weeks and ${componentCount} components are being written to the curriculum database. ${elapsedSeconds ? `${elapsedSeconds}s elapsed.` : ''}`;
  const classes = {
    amber: 'border-amber-200 bg-amber-50 text-amber-800',
    red: 'border-red-200 bg-red-50 text-red-800',
  }[tone];
  const barClass = { amber: 'bg-amber-500', red: 'bg-red-500' }[tone];

  return (
    <div className={`overflow-hidden rounded-xl border ${classes}`}>
      <div className="flex flex-col gap-3 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/70">
            <AppIcon className={`${icon} text-base`}></AppIcon>
          </span>
          <div className="min-w-0">
            <p className="text-[12px] font-heading font-bold">{title}</p>
            <p className="mt-0.5 text-[11px] font-semibold opacity-85">{message}</p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2 text-[10px] font-bold uppercase">
          <span className="rounded-full bg-white/70 px-2.5 py-1">{module.weekStructure.length} weeks</span>
          <span className="rounded-full bg-white/70 px-2.5 py-1">{componentCount} components</span>
        </div>
      </div>
      {saving && (
        <div className="h-1.5 bg-white/60">
          <div className={`h-full w-2/3 animate-pulse rounded-r-full ${barClass}`} />
        </div>
      )}
    </div>
  );
}

function WorkspaceHeader({ module, programmeOptions, hierarchy, ksbProfileOptions, ksbProfileValue, scopeLock, standardsLoading, saved, onBack, onProgrammeChange, onKsbProfileChange }: {
  module: ModuleCatalogueItem;
  programmeOptions: string[];
  hierarchy: ModuleHierarchyInfo | null;
  ksbProfileOptions: Array<{ id: string; label: string }>;
  ksbProfileValue: string;
  scopeLock: ModuleScopeLock | null;
  saving?: boolean;
  saved?: boolean;
  standardsLoading: boolean;
  onBack: () => void;
  onProgrammeChange: (programmeName: string) => void;
  onKsbProfileChange: (sourceId: string) => void;
}) {
  const moduleMetrics = [
    { label: 'Weeks', value: String(module.weekStructure.length), icon: 'ri-stack-line' },
    { label: 'Components', value: String(module.lessonCount), icon: 'ri-layout-grid-line' },
    { label: 'OTJH', value: module.totalOtjh.toFixed(1), icon: 'ri-time-line' },
  ];
  const programmeLocked = Boolean(scopeLock?.locked);
  const lockedKsbLabel = scopeLock?.ksbSourceLabel || (ksbProfileValue ? ksbProfileValue.replace(/^(profile|standard):/, '') : 'No source selected');

  return (
    <div className="rounded-2xl border border-foreground-200/70 bg-background-50 shadow-sm">
      <div className="flex flex-col gap-3 px-4 py-3 xl:flex-row xl:items-center xl:justify-between lg:px-5">
        <div className="flex min-w-0 items-center gap-3">
          <button onClick={onBack} className="inline-flex h-10 shrink-0 items-center gap-2 rounded-lg bg-primary-600 px-4 text-[12px] font-bold text-white shadow-sm shadow-primary-500/20 transition-smooth hover:bg-primary-700 focus:outline-none focus:ring-2 focus:ring-primary-200 focus:ring-offset-1" title="Back to modules" aria-label="Back to modules">
            <AppIcon className="ri-arrow-left-line text-base"></AppIcon>
            Back to modules
          </button>
          <div className="min-w-0 border-l border-background-200 pl-3">
            <h2 className="max-w-[calc(100vw-180px)] truncate text-lg font-heading font-bold text-foreground-950 lg:max-w-[760px]" title={module.title}>{module.title}</h2>
            {moduleListSubLabel(module) && (
              <p className="mt-0.5 max-w-[calc(100vw-180px)] truncate text-[12px] text-foreground-500 lg:max-w-[760px]">{moduleListSubLabel(module)}</p>
            )}
          </div>
        </div>

        <div className="flex flex-col gap-2 sm:flex-row sm:items-center lg:justify-end">
          <div role="group" aria-label="Module totals" className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {moduleMetrics.map(metric => (
              <div key={metric.label} className="min-w-[78px] rounded-lg border border-background-200 bg-background-100/50 px-2.5 py-1.5">
                <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wide text-foreground-400">
                  <AppIcon className={`${metric.icon} text-[12px]`}></AppIcon>{metric.label}
                </div>
                <div className="mt-0.5 text-[15px] font-heading font-bold text-foreground-950">{metric.value}</div>
              </div>
            ))}
            <ModuleFixedHoursCard moduleId={module.catalogueId || module.id} totalHours={module.totalOtjh} unsaved={saved === false} />
          </div>
        </div>
      </div>

      <div className="grid gap-2 border-t border-background-200 bg-background-100/30 px-4 py-2.5 sm:grid-cols-2 lg:max-w-[760px] lg:px-5">
          <div className="block min-w-0">
            <span className="mb-1 block text-[9px] font-bold uppercase tracking-wide text-foreground-400">Programme</span>
            <SelectMenu
              ariaLabel="Programme"
              value={module.programmeName}
              disabled={programmeLocked}
              onChange={onProgrammeChange}
              options={[
                ...programmeOptions.map(option => ({ value: option, label: option })),
                ...(!programmeOptions.includes(module.programmeName) ? [{ value: module.programmeName, label: module.programmeName }] : []),
              ]}
              size="sm"
            />
            {programmeLocked && <span className="mt-0.5 block text-[9px] font-semibold text-foreground-400">Locked from programme delivery scope</span>}
          </div>
          <div className="block min-w-0">
            <span className="mb-1 block text-[9px] font-bold uppercase tracking-wide text-foreground-400">KSB source</span>
            {<LoadingControl loading={(standardsLoading)}><SelectMenu
              ariaLabel="KSB source"
              value={ksbProfileValue}
              disabled={programmeLocked}
              onChange={onKsbProfileChange}
              options={[
                ...ksbProfileOptions.map(option => ({ value: option.id, label: option.label })),
                ...(ksbProfileValue && !ksbProfileOptions.some(option => option.id === ksbProfileValue) ? [{ value: ksbProfileValue, label: lockedKsbLabel }] : []),
              ]}
              placeholder={standardsLoading ? 'Loading standards...' : 'No source selected'}
              clearable
              size="sm"
            /></LoadingControl>}
            {programmeLocked && <span className="mt-0.5 block text-[9px] font-semibold text-foreground-400">Locked to programme KSB source</span>}
          </div>
          <div className="block min-w-0">
            <span className="mb-1 block text-[9px] font-bold uppercase tracking-wide text-foreground-400">Cohort</span>
            {hierarchy?.cohort ? (
              <a href={hierarchy.cohort.href} className="flex h-8 w-full items-center truncate rounded-lg border border-background-200 bg-background-100 px-3 text-[12px] font-semibold text-foreground-700 hover:text-primary-600" title={hierarchy.cohort.label}>{hierarchy.cohort.label}</a>
            ) : (
              <div className="flex h-8 w-full items-center rounded-lg border border-background-200 bg-background-100 px-3 text-[12px] font-semibold text-foreground-500">Unassigned</div>
            )}
            <span className="mt-0.5 block text-[9px] font-semibold text-foreground-400">Locked from module delivery scope</span>
          </div>
          <div className="block min-w-0">
            <span className="mb-1 block text-[9px] font-bold uppercase tracking-wide text-foreground-400">Group</span>
            {hierarchy?.group ? (
              <a href={hierarchy.group.href} className="flex h-8 w-full items-center truncate rounded-lg border border-background-200 bg-background-100 px-3 text-[12px] font-semibold text-foreground-700 hover:text-primary-600" title={hierarchy.group.label}>{hierarchy.group.label}</a>
            ) : (
              <div className="flex h-8 w-full items-center rounded-lg border border-background-200 bg-background-100 px-3 text-[12px] font-semibold text-foreground-500">Unassigned</div>
            )}
            <span className="mt-0.5 block text-[9px] font-semibold text-foreground-400">Locked from module delivery scope</span>
          </div>
      </div>
    </div>
  );
}

/**
 * What the Builder says, and the backend's refusal says, about an archived
 * programme. One sentence pair so the two never drift apart.
 */
const ARCHIVED_PROGRAMME_BUILDER_NOTICE = 'This module belongs to an archived programme. Restore the programme, or move the module to a live programme, before editing its structure.';

function ArchivedProgrammeBuilderNotice({ programmeName }: { programmeName?: string }) {
  return (
    <div role="status" className="rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-[12px] font-semibold text-amber-900">
      <div className="flex items-start gap-2">
        <AppIcon className="ri-archive-line mt-0.5 text-base"></AppIcon>
        <div className="min-w-0">
          <p>{ARCHIVED_PROGRAMME_BUILDER_NOTICE}</p>
          <p className="mt-1 font-medium text-amber-800">
            {programmeName ? `${programmeName} is archived. ` : ''}
            Everything below stays exactly as it was authored — it is read-only until the module has a live
            programme to belong to.
          </p>
        </div>
      </div>
    </div>
  );
}

/** Is this programme record archived, however the row spells it? */
function programmeRecordArchived(programme: CurriculumProgramme | null): boolean {
  if (!programme) return false;
  if (programme.isArchived) return true;
  return String(programme.status || '').trim().toLowerCase() === 'archived';
}

function WorkspaceActionFooter({ saving, saved, status, autoSave, onToggleAutoSave, locked = false, onEditModule, onDelete, onSave }: {
  saving: boolean;
  saved: boolean;
  /** What the workspace has done with the edits — the sentence in the footer. */
  status: WorkspaceSaveStatus;
  /** The workspace sends edits itself; off means Save is the only way out. */
  autoSave: boolean;
  onToggleAutoSave: () => void;
  /** The programme is archived, so the structure is read-only and Save is off. */
  locked?: boolean;
  /** Name, placement, dates and tutor — the shared module form. */
  onEditModule: () => void;
  /** Completion criteria, advanced details and module-level KSBs. */
  onModuleSettings: () => void;
  onDelete: () => void;
  onSave: () => void;
}) {
  const saveButtonIcon = saving ? 'ri-loader-4-line animate-spin' : saved ? 'ri-check-line' : 'ri-save-3-line';
  // "Save now" while the workspace is saving itself, because the button is then
  // for not waiting out the quiet period. With auto save off it is the only way
  // the module is written at all, so it says the plain thing.
  const saveButtonLabel = saving ? 'Saving module changes...' : saved ? 'Module saved' : autoSave ? 'Save module now' : 'Save module changes';
  // One sentence for the whole save pipeline. "Saved" is shown only for a write
  // the backend has confirmed — `saved` comes from the stored snapshot, which
  // moves on a successful reply and nothing else.
  const { text: stateText, tone: stateTone, icon: stateIcon } = WORKSPACE_SAVE_STATUS[status];

  return (
    <div className="sticky bottom-0 z-20 -mx-3 mt-2 border-t border-background-200/80 bg-background-50/95 px-3 py-3 shadow-[0_-12px_30px_rgba(15,23,42,0.08)] backdrop-blur sm:-mx-5 sm:px-5 lg:-mx-6 lg:px-6">
      <div className="flex w-full min-w-0 flex-wrap items-center justify-between gap-3 pr-0 lg:pr-44">
        <div className={`flex items-center gap-2 text-[12px] font-semibold ${stateTone}`}>
          <AppIcon className={stateIcon}></AppIcon>
          <span data-testid="module-builder-save-state">{stateText}</span>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2">
          <button
            type="button"
            onClick={onToggleAutoSave}
            data-testid="module-builder-auto-save-toggle"
            aria-pressed={autoSave}
            disabled={locked}
            title={locked
              ? ARCHIVED_PROGRAMME_BUILDER_NOTICE
              : autoSave
                ? 'Auto save is on. Edits are saved a moment after you stop typing.'
                : 'Auto save is off. Your edits are kept here until you press Save module changes.'}
            className={`inline-flex h-10 items-center justify-center gap-1.5 rounded-lg border px-3 text-[12px] font-semibold transition-smooth disabled:cursor-not-allowed disabled:opacity-70 whitespace-nowrap ${autoSave
              ? 'border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
              : 'border-background-200 bg-background-50 text-foreground-600 hover:bg-background-100'}`}
          >
            <AppIcon className={autoSave ? 'ri-toggle-fill' : 'ri-toggle-line'}></AppIcon>
            Auto save{autoSave ? ' on' : ' off'}
          </button>
          <IconButton label="Edit module" icon="ri-edit-line" onClick={onEditModule} />
          <IconButton label="Archive module" icon="ri-archive-line" tone="danger" onClick={onDelete} />
          <button
            onClick={onSave}
            data-testid="module-builder-save"
            disabled={saving || locked}
            title={locked ? ARCHIVED_PROGRAMME_BUILDER_NOTICE : undefined}
            className={`inline-flex h-10 min-w-[120px] items-center justify-center gap-1.5 rounded-lg px-4 text-[12px] font-semibold text-white shadow-sm transition-smooth disabled:cursor-not-allowed disabled:opacity-70 whitespace-nowrap ${saved ? 'bg-emerald-500 hover:bg-emerald-600' : 'bg-primary-500 hover:bg-primary-600'}`}
          >
            <AppIcon className={saveButtonIcon}></AppIcon>{saveButtonLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

// Course structure: a week navigator whose rows double as an accordion —
// expanding a week renders its parts timeline (the shared WeekComponentRail,
// nested variant) indented underneath, so the week list and "the week, in
// order" view are one nested panel instead of two side-by-side ones.
function CourseStructure({ pointDrafts, readOnly = false, module, selection, dragState, onDragState, onSelectWeek, onSelectComponent, onAddWeek, onAddWeekFromTemplate, onDeleteWeek, onDuplicateWeek, onDropReorder, onComponentsChange, onCopyComponentToWeek, onMoveComponentToWeek, recordingLinks, onWeekHolidayNoteChange, onReuseComponents, onCreateTeamsMeeting, onReplaceTeamsLinks, onRestoreTeamsData, focusedComponentId = '', pointsByType, plannedSessions, plannedSlots, closedWeeks, prepareLive, expandedWeekIds, onExpandedWeekIdsChange, allowMultipleExpanded = false }: {
  pointDrafts: WeekPointDrafts;
  readOnly?: boolean;
  module: ModuleCatalogueItem;
  selection: Selection | null;
  dragState: DragState;
  onDragState: (state: DragState) => void;
  onSelectWeek: (weekId: string) => void;
  onSelectComponent: (weekId: string, componentId: string) => void;
  onAddWeek: () => void;
  onAddWeekFromTemplate: () => void;
  onDeleteWeek: (weekId: string) => void;
  onDuplicateWeek: (weekId: string) => void;
  onDropReorder: (targetWeekId: string) => void;
  onComponentsChange: (weekId: string, components: ModuleComponent[]) => void;
  // The clone button's "copy to another week" option, one component at a time.
  onCopyComponentToWeek: (component: ModuleComponent, targetWeekId: string) => void;
  onMoveComponentToWeek: (component: ModuleComponent, targetWeekId: string) => void;
  recordingLinks: RecordingLinkContext;
  /**
   * The curriculum author's hint for a week a holiday lands on, and whether
   * learners see it. Only this rail passes an editor to `WeekHolidayNotice`,
   * so the control exists only where the module is authored.
   */
  onWeekHolidayNoteChange: (weekId: string, next: { enabled: boolean; message: string }) => void;
  onReuseComponents: (weekId: string) => void;
  /**
   * Opens this module's Teams create dialog here, over the rail that lists the
   * live sessions it is built from. The Teams Meetings page still owns the
   * calendar itself -- its detail, its updates, its attendance -- so only the
   * first create is offered from inside the builder.
   */
  onCreateTeamsMeeting: () => void;
  onReplaceTeamsLinks: () => void;
  onRestoreTeamsData: () => void;
  focusedComponentId?: string;
  pointsByType: Partial<Record<ModuleComponentType, number>>;
  /**
   * The module's flat dated plan. A week owns one slot per delivery day, so the
   * rail needs the plan itself to say which run of days each week occupies --
   * `week.sessionDate` is only the first of them.
   */
  plannedSessions?: ModuleWeekSessionPlan['sessions'];
  /**
   * The curriculum spine, including which delivery slots a ticked holiday
   * falls on. Those slots stay ordinary live-session slots -- the holiday is
   * only a notice on the week that owns them.
   */
  plannedSlots?: ModuleWeekSessionPlan['slots'];
  closedWeeks?: ModuleWeekSessionPlan['closedWeeks'];
  prepareLive: (component: ModuleComponent) => Promise<boolean>;
  expandedWeekIds: Set<string>;
  onExpandedWeekIdsChange: (next: Set<string>) => void;
  allowMultipleExpanded?: boolean;
}) {
  const totalComponents = module.weekStructure.reduce((total, week) => total + week.components.length, 0);
  // Teams calls on a week's link that were not its session, shown on the week.
  const offScheduleByWeek = useOffScheduleRuns(module);
  const actualWeekCount = module.weekStructure.length;
  // How many live sessions this module delivers: the live-session components
  // authored into it, and nothing else. A module can run fourteen weeks and
  // deliver no live session at all -- the weeks still hold their reading, their
  // assignments and the rest -- so there is no number of sessions a week count
  // implies and none is claimed here. Each one of these is one Teams meeting.
  const authoredLiveSessions = moduleAuthoredLiveSessions(module);
  const authoredLiveSessionCount = authoredLiveSessions.length;
  const datedLiveSessionCount = authoredLiveSessions.filter(session => session.date).length;

  // The dates each week delivers on, keyed by week. A ten-week module running
  // Mon+Fri delivers twenty sessions, so every row here owns two dates -- the
  // rail said one and the other nine-plus dates read as belonging to no week.
  const sessionDatesByWeekId = new Map<string, string[]>();
  moduleWeekSessionDates(module, plannedSessions).forEach((dates, index) => {
    const week = module.weekStructure[index];
    if (week) sessionDatesByWeekId.set(week.id, dates);
  });
  // Where each week's live sessions actually run. Same walk, the other of the
  // two dates a planned session carries -- a live-session component with no date
  // of its own is dated from here, not from the week, because after a closure
  // the week's day is not the session's day.
  const liveSessionDatesByWeekId = new Map<string, string[]>();
  moduleWeekLiveSessionDates(module, plannedSessions).forEach((dates, index) => {
    const week = module.weekStructure[index];
    if (week) liveSessionDatesByWeekId.set(week.id, dates);
  });
  // The live sessions the planner could not move with their week: the ones
  // Microsoft already has a confirmed meeting for. Only the plan can tell, so
  // this is empty until it loads -- nothing to compare against is an unknown,
  // not a disagreement.
  const dateDriftByComponentId = moduleLiveSessionDateDrift(module, plannedSessions ? { sessions: plannedSessions } : null);
  // Falls back to the single date the week already carries, so a module whose
  // plan has not loaded yet reads exactly as it did before rather than blank.
  const sessionDatesOf = (week: ModuleWeek): string[] => {
    const run = sessionDatesByWeekId.get(week.id);
    const mainSessions = week.components.filter(component => component.type === 'live-session' && !component.settings?.extraTeamsMeetingUrl);
    const delivered = mainSessions.map((component, index) => sessionDeliveryDate(component.settings || {}) || run?.[index] || '').filter(Boolean);
    if (delivered.length) return delivered;
    if (run?.length) return run;
    const date = moduleWeekDeliveryDate(week);
    return date ? [date] : [];
  };
  const deliveryDays = Array.from(new Set([
    ...(module.weeklySchedule || []).map(slot => cleanText(slot.day)),
    ...cleanText(module.deliveryMetadata?.weekDays).split(',').map(day => day.trim()),
  ].filter(Boolean))).join(', ');
  const moduleStartDate = cleanText(module.startDate).slice(0, 10);
  const moduleStartWeekday = moduleStartDate
    ? new Intl.DateTimeFormat('en-US', { weekday: 'long', timeZone: 'UTC' }).format(new Date(`${moduleStartDate}T12:00:00Z`))
    : '';
  const firstDeliveryDate = module.weekStructure.flatMap(sessionDatesOf).find(Boolean) || '';
  // The module's own end date, as typed on its Edit drawer. A week whose
  // delivery date lands after it is not wrong -- the author may have set the
  // end date by hand, ahead of or behind the delivery pattern -- so this only
  // ever states the mismatch; it never moves the week or the end date to
  // agree. It clears itself the moment either one is edited to cover the
  // other, because the check re-runs off both live values every render.
  const moduleEndDate = cleanText(module.endDate).slice(0, 10);

  // The weeks, split into the months they run in. A module is authored week by
  // week but delivered and reported on by month, so the rail says which month
  // each stretch of weeks belongs to. Empty until the module has session dates.
  const monthGroups = groupWeeksByMonth(module.weekStructure);
  const monthHeadings = new Map(monthGroups.flatMap(group => {
    const first = group.weeks[0];
    if (!first) return [];
    const otjh = group.weeks.reduce((total, week) => total + weekExpectedOtjhTotal(week), 0);
    const components = group.weeks.reduce((total, week) => total + week.components.length, 0);
    // Every date these weeks deliver on, not just the first of each. A month of
    // four Mon+Fri weeks runs eight sessions, and saying "4 weeks" alone was the
    // gap between this rail and the twenty rows in the sessions drawer.
    const sessionDates = group.weeks.flatMap(week => sessionDatesOf(week));
    const calendarWeeks = new Set(sessionDates.map(value => {
      const date = new Date(`${value.slice(0, 10)}T12:00:00`);
      const day = date.getDay();
      date.setDate(date.getDate() - (day === 0 ? 6 : day - 1));
      return date.toISOString().slice(0, 10);
    })).size;
    // How many days a week the module runs on, to explain why the row numbers
    // outrun the week count.
    const daysPerWeek = new Set(
      sessionDates.map(value => new Date(`${value.slice(0, 10)}T12:00:00`).getDay()),
    ).size;
    return [[first.id, { key: group.key, label: group.label, rows: group.weeks.length, calendarWeeks, daysPerWeek, sessions: sessionDates.length, components, otjh }]];
  }));
  // Which month heading each week falls under, so collapsing a heading (keyed
  // by its first week's id) can hide every week in that stretch, not just the
  // heading row itself.
  const monthGroupIdByWeekId = new Map(monthGroups.flatMap(group => {
    const first = group.weeks[0];
    if (!first) return [];
    return group.weeks.map(week => [week.id, first.id] as const);
  }));
  // Which authored weeks have a delivery day a ticked holiday falls on. The
  // plan is unchanged by it -- the week keeps its date and its live session --
  // this is only where the rail hangs the notice.
  const holidayNoticesByWeekId = weeksTouchedByHoliday(module, { sessions: plannedSessions, slots: plannedSlots, closedWeeks });

  const [collapsedMonthIds, setCollapsedMonthIds] = useState<Set<string>>(new Set());
  const toggleMonthCollapsed = (monthId: string) => {
    setCollapsedMonthIds(prev => {
      const next = new Set(prev);
      if (next.has(monthId)) {
        next.delete(monthId);
      } else {
        next.add(monthId);
      }
      return next;
    });
  };

  // The component-type filter. Empty is "All". A type that no longer exists in
  // the module (its last component was deleted) reads as All rather than an
  // empty rail. While filtering, every week holding a match is open; the
  // author can still fold one away without touching the normal accordion.
  const typeCounts = componentTypeCounts(module.weekStructure);
  const [typeFilter, setTypeFilter] = useState('');
  const activeTypeFilter = typeCounts.some(item => item.type === typeFilter) ? typeFilter : '';
  const activeTypeLabel = typeCounts.find(item => item.type === activeTypeFilter)?.label || '';
  const [filterFoldedWeekIds, setFilterFoldedWeekIds] = useState<Set<string>>(new Set());
  const chooseTypeFilter = (type: string) => {
    setTypeFilter(type);
    setFilterFoldedWeekIds(new Set());
  };
  const shownComponentsOf = (week: ModuleWeek) => (activeTypeFilter
    ? week.components.filter(component => component.type === activeTypeFilter)
    : week.components);
  // With a filter on, a month's heading moves to the first week of that month
  // still shown, so hiding the month's opening week does not lose its label.
  const filteredMonthHeadingWeekIds = new Map<string, string>();
  if (activeTypeFilter) {
    monthGroups.forEach(group => {
      const first = group.weeks[0];
      const shown = group.weeks.find(week => shownComponentsOf(week).length > 0);
      if (first && shown) filteredMonthHeadingWeekIds.set(shown.id, first.id);
    });
  }

  const toggleExpanded = (weekId: string) => {
    if (activeTypeFilter) {
      const folded = new Set(filterFoldedWeekIds);
      if (folded.has(weekId)) folded.delete(weekId); else folded.add(weekId);
      setFilterFoldedWeekIds(folded);
      return;
    }
    const next = new Set(expandedWeekIds);
    if (next.has(weekId)) {
      next.delete(weekId);
    } else if (allowMultipleExpanded) {
      next.add(weekId);
    } else {
      next.clear();
      next.add(weekId);
    }
    onExpandedWeekIdsChange(next);
  };

  const structureScrollRef = useRef<HTMLDivElement | null>(null);
  const [structureScrollbar, setStructureScrollbar] = useState({ visible: false, top: 0, height: 0 });
  const updateStructureScrollbar = useCallback(() => {
    const node = structureScrollRef.current;
    if (!node) return;
    const visible = node.scrollHeight > node.clientHeight + 1;
    if (!visible) {
      setStructureScrollbar({ visible: false, top: 0, height: 0 });
      return;
    }
    const trackHeight = Math.max(1, node.clientHeight - 20);
    const height = Math.max(44, Math.round((node.clientHeight / node.scrollHeight) * trackHeight));
    const maxTop = Math.max(0, trackHeight - height);
    const maxScroll = Math.max(1, node.scrollHeight - node.clientHeight);
    const top = Math.round((node.scrollTop / maxScroll) * maxTop);
    setStructureScrollbar({ visible: true, top, height });
  }, []);
  const moveStructureScrollbar = useCallback((clientY: number, track: DOMRect) => {
    const node = structureScrollRef.current;
    if (!node) return;
    const trackHeight = Math.max(1, track.height);
    const maxTop = Math.max(0, trackHeight - structureScrollbar.height);
    const nextTop = Math.min(maxTop, Math.max(0, clientY - track.top - structureScrollbar.height / 2));
    const maxScroll = Math.max(1, node.scrollHeight - node.clientHeight);
    node.scrollTop = maxTop ? (nextTop / maxTop) * maxScroll : 0;
    updateStructureScrollbar();
  }, [structureScrollbar.height, updateStructureScrollbar]);
  const startStructureScrollbarDrag = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    if (!structureScrollbar.visible) return;
    event.preventDefault();
    const track = event.currentTarget.getBoundingClientRect();
    event.currentTarget.setPointerCapture(event.pointerId);
    moveStructureScrollbar(event.clientY, track);
    const handlePointerMove = (moveEvent: PointerEvent) => moveStructureScrollbar(moveEvent.clientY, track);
    const handlePointerUp = () => {
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerUp);
    };
    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', handlePointerUp);
  }, [moveStructureScrollbar, structureScrollbar.visible]);

  useEffect(() => {
    updateStructureScrollbar();
    const timer = window.setTimeout(updateStructureScrollbar, 0);
    window.addEventListener('resize', updateStructureScrollbar);
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined' && structureScrollRef.current) {
      observer = new ResizeObserver(updateStructureScrollbar);
      observer.observe(structureScrollRef.current);
    }
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('resize', updateStructureScrollbar);
      observer?.disconnect();
    };
  }, [expandedWeekIds.size, module.weekStructure.length, activeTypeFilter, filterFoldedWeekIds.size, updateStructureScrollbar]);

  useEffect(() => {
    if (!focusedComponentId) return;
    const focusedWeek = module.weekStructure.find(week => week.components.some(component => component.id === focusedComponentId));
    if (!focusedWeek) return;
    if (!expandedWeekIds.has(focusedWeek.id)) {
      onExpandedWeekIdsChange(new Set([focusedWeek.id]));
      return;
    }
    document.getElementById(`node-${focusedComponentId}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [expandedWeekIds, focusedComponentId, module.weekStructure, onExpandedWeekIdsChange]);

  return (
    <aside className="flex h-[calc(100vh-140px)] min-h-0 flex-col overflow-hidden rounded-2xl border border-foreground-200/70 bg-background-50 shadow-sm xl:sticky xl:top-4">
      <div className="shrink-0 border-b border-background-200 bg-background-50 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-[13px] font-heading font-bold text-foreground-950">Course structure</h3>
            <p className="mt-0.5 text-[11px] text-foreground-500">Weeks, in order</p>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {/* The only control on this screen that reads the saved week-template
                library, which is why it is the only one still called a template. */}
            <button onClick={onAddWeekFromTemplate} title="Add a whole new week, built from a saved week template" className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-2.5 text-[11px] font-bold text-primary-700 transition-smooth hover:bg-primary-100">
              <AppIcon className="ri-folder-open-line"></AppIcon>
              From template
            </button>
            <button onClick={onAddWeek} className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg bg-primary-500 px-3 text-[11px] font-bold text-white transition-smooth hover:bg-primary-600">
              <AppIcon className="ri-add-line"></AppIcon>
              Week
            </button>
          </div>
        </div>
        {/* Teams actions stay over the structure the author is reading. The
            calendar dialog owns Microsoft updates; restoration is a local,
            explicit write-back into this module's saved components. */}
        {module.catalogueId && !module.isFreeCourse && (
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={onCreateTeamsMeeting}
              title={moduleHasTeamsCalendar(module)
                ? "Open this module's Teams calendar to update it, edit session dates or cancel a session, without leaving the builder"
                : "Create one Teams meeting on each of this module's live-session dates, without leaving the builder"}
              className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg bg-primary-500 px-2.5 text-[11px] font-bold text-white transition-smooth hover:bg-primary-600"
            >
              <AppIcon className="ri-calendar-event-line"></AppIcon>
              {moduleHasTeamsCalendar(module) ? 'Update Teams meeting' : 'Create Teams meeting'}
            </button>
            <button
              type="button"
              onClick={onReplaceTeamsLinks}
              title="Replace the saved link in live-session components from selected weeks"
              className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-2.5 text-[11px] font-bold text-primary-700 transition-smooth hover:border-primary-300 hover:bg-primary-100"
            >
              <AppIcon className="ri-link-m"></AppIcon>
              Replace Teams links
            </button>
            <button
              type="button"
              onClick={onRestoreTeamsData}
              aria-haspopup="dialog"
              title="Review and restore this module's saved Teams calendar without leaving the builder"
              className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg border border-violet-200 bg-violet-50 px-2.5 text-[11px] font-bold text-violet-700 transition-smooth hover:border-violet-300 hover:bg-violet-100"
            >
              <AppIcon className="ri-database-2-line"></AppIcon>
              Restore Teams data
            </button>
          </div>
        )}
        {/* What this module actually delivers, stated rather than implied: one
            live-session component is one live session and one Teams meeting, so
            a module with none delivers none however many weeks it runs. The
            undated tail is named separately because only a dated session
            reaches the calendar. */}
        <p
          title="Each live-session component in the weeks below is one live session and one Teams meeting. A week count implies nothing — add a live session to a week to deliver one."
          className="mt-2 flex h-8 w-full items-center justify-center gap-1.5 rounded-lg border border-violet-200 bg-violet-50 px-3 text-[11px] font-bold text-violet-700"
        >
          <AppIcon className="ri-group-line"></AppIcon>
          {authoredLiveSessionCount === 0
            ? `No live sessions in ${actualWeekCount} week${actualWeekCount === 1 ? '' : 's'}`
            : `${authoredLiveSessionCount} live session${authoredLiveSessionCount === 1 ? '' : 's'} across ${actualWeekCount} week${actualWeekCount === 1 ? '' : 's'}${
              datedLiveSessionCount === authoredLiveSessionCount ? '' : ` · ${authoredLiveSessionCount - datedLiveSessionCount} undated`
            }`}
        </p>
        <div className="mt-3 grid grid-cols-3 gap-1.5">
          <MiniStructureMetric label="Items" value={String(totalComponents)} />
          <MiniStructureMetric label="OTJH" value={module.totalOtjh.toFixed(1)} />
          <MiniStructureMetric label="KSBs" value={String(module.ksbCount)} />
        </div>
        {typeCounts.length > 1 && (
          <div role="group" aria-label="Show components by type" className="mt-2.5 flex flex-wrap gap-1">
            {[{ type: '', label: 'All', icon: 'ri-stack-line', count: totalComponents }, ...typeCounts].map(item => {
              const pressed = activeTypeFilter === item.type;
              return (
                <button
                  key={item.type || 'all'}
                  type="button"
                  aria-pressed={pressed}
                  onClick={() => chooseTypeFilter(item.type)}
                  title={item.type ? `Show only ${item.label} components, across every week` : 'Show every component'}
                  className={`inline-flex h-7 items-center gap-1 rounded-full border px-2.5 text-[10px] font-bold transition-smooth ${pressed ? 'border-primary-500 bg-primary-500 text-white' : 'border-background-200 bg-background-50 text-foreground-600 hover:border-primary-200 hover:text-primary-700'}`}
                >
                  <AppIcon className={item.icon}></AppIcon>
                  {item.label}
                  <span className={`tabular-nums ${pressed ? 'text-white/80' : 'text-foreground-400'}`}>{item.count}</span>
                </button>
              );
            })}
          </div>
        )}
      </div>
      <div className="relative min-h-0 flex-1">
        {structureScrollbar.visible && (
          <div
            aria-hidden
            onPointerDown={startStructureScrollbarDrag}
            className="kbc-scrollbar-track absolute bottom-2.5 left-1 top-2.5 z-20 w-2 cursor-pointer rounded-full shadow-inner"
          >
            <div
              className="kbc-scrollbar-thumb absolute left-0 right-0 rounded-full shadow-sm"
              style={{ height: `${structureScrollbar.height}px`, transform: `translateY(${structureScrollbar.top}px)` }}
            />
          </div>
        )}
        <div ref={structureScrollRef} onScroll={updateStructureScrollbar} className="module-course-structure-scroll min-h-0 h-full overflow-y-scroll py-2.5 pl-4 pr-2.5">
          <div className="module-course-structure-scroll-content space-y-2">
          {module.weekStructure.map((week, index) => {
          const selected = selection?.kind === 'week' && selection.weekId === week.id;
          const selectedChild = selection?.kind === 'component' && selection.weekId === week.id;
          const active = selected || selectedChild;
          const dragging = dragState?.type === 'week' && dragState.weekId === week.id;
          const shownComponents = shownComponentsOf(week);
          if (activeTypeFilter && !shownComponents.length) return null;
          const expanded = activeTypeFilter ? !filterFoldedWeekIds.has(week.id) : expandedWeekIds.has(week.id);
          const totalOtjh = weekExpectedOtjhTotal(week);
          const monthHeading = activeTypeFilter
            ? monthHeadings.get(filteredMonthHeadingWeekIds.get(week.id) || '')
            : monthHeadings.get(week.id);
          const monthId = monthGroupIdByWeekId.get(week.id);
          const monthCollapsed = Boolean(monthId && collapsedMonthIds.has(monthId));
          const weekHolidayNotices = holidayNoticesByWeekId.get(week.id) || [];
          // A module can start part-way through a calendar week. If no delivery
          // day falls in that short opening window, this week is intentionally
          // undated rather than failed or unsaved.
          const weekDeliveryDates = sessionDatesOf(week);
          const hasDeliveryDate = weekDeliveryDates.length > 0;
          // The latest of the week's own delivery days, compared against the
          // module's end date -- not the first, so a Mon+Fri week whose Friday
          // alone spills past it still gets the note.
          const latestWeekDeliveryDate = weekDeliveryDates.reduce((latest, date) => (date > latest ? date : latest), '');
          const pastModuleEndDate = Boolean(moduleEndDate && latestWeekDeliveryDate && latestWeekDeliveryDate > moduleEndDate);
          // A copied live session carries no meeting of its own, and nothing
          // about the row says so -- so the week says it, until it is booked.
          const unbookedCopiedSessions = week.components.filter(isUnbookedCopiedLiveSession).length;
          return (
            <Fragment key={week.id}>
            {monthHeading && (monthHeading.key ? (
              <div className="flex items-baseline justify-between gap-2 px-1 pb-0.5 pt-2 first:pt-0">
                <p className="text-[11px] font-heading font-bold uppercase tracking-wider text-primary-700">{monthHeading.label}</p>
                <p className="text-[10px] font-semibold text-foreground-400">
                  {monthHeading.rows} {monthHeading.rows === 1 ? 'week' : 'weeks'} · {monthHeading.otjh.toFixed(1)}h
                </p>
              </div>
            ) : (
              <div className="rounded-lg border border-background-200 bg-background-50 px-3 py-2">
                <p className="flex items-center gap-1.5 text-[13px] font-semibold leading-5 text-foreground-700">
                  <AppIcon className="ri-calendar-event-line text-base text-primary-600"></AppIcon>
                  No delivery date in this calendar week
                </p>
                <p className="mt-1 text-[12px] leading-5 text-foreground-600">
                  {moduleStartDate && moduleStartWeekday && deliveryDays ? (
                    <>
                      This module starts on {moduleStartWeekday}, {formatDateLabel(moduleStartDate)}. Its delivery day{deliveryDays.includes(',') ? 's are' : ' is'} {deliveryDays}, which {deliveryDays.includes(',') ? 'do' : 'does'} not fall within this opening calendar week.
                      {firstDeliveryDate && <> First delivery: {new Intl.DateTimeFormat('en-US', { weekday: 'long', timeZone: 'UTC' }).format(new Date(`${firstDeliveryDate}T12:00:00Z`))}, {formatDateLabel(firstDeliveryDate)}.</>}
                    </>
                  ) : (
                    <>This is not an unsaved week. No scheduled delivery day falls within this short start window, so the next week is shown under its delivery month.</>
                  )}
                </p>
              </div>
            ))}
            {monthCollapsed ? null : <div
              className={`relative overflow-visible rounded-xl border transition-smooth ${dragging ? 'border-primary-300 bg-background-50 shadow-lg ring-2 ring-primary-200' : active ? 'border-primary-300 bg-primary-50/70 shadow-sm shadow-primary-100/60' : 'border-background-200 bg-background-50 hover:border-primary-200'}`}
            >
              {/* The holiday mark belongs to the whole week, not to the notice
                  strip alone: run down the card's full height so an expanded
                  week's components stay under it. */}
              {weekHolidayNotices.length > 0 && (
                <span aria-hidden className="pointer-events-none absolute inset-y-0 left-0 w-[3px] rounded-l-xl bg-primary-200"></span>
              )}
              <div
                draggable
                onDragStart={event => {
                  event.dataTransfer.effectAllowed = 'move';
                  onDragState({ type: 'week', weekId: week.id });
                }}
                onDragEnd={() => onDragState(null)}
                onDragOver={event => event.preventDefault()}
                onDrop={event => {
                  event.preventDefault();
                  onDropReorder(week.id);
                }}
                className="group/week grid grid-cols-[20px_28px_28px_minmax(0,1fr)] items-start gap-x-1.5 gap-y-2 px-2.5 py-2.5"
              >
                <button type="button" aria-label="Drag to reorder" className="grid h-7 w-5 shrink-0 place-items-center text-foreground-300 hover:text-foreground-600 cursor-grab active:cursor-grabbing touch-none"><AppIcon className="ri-draggable"></AppIcon></button>
                <button type="button" onClick={() => toggleExpanded(week.id)} aria-label={expanded ? `Collapse ${week.title || `Week ${week.weekNumber}`}` : `Expand ${week.title || `Week ${week.weekNumber}`}`} aria-expanded={expanded} className="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-foreground-400 hover:bg-background-100 hover:text-foreground-700">
                  <AppIcon className={expanded ? 'ri-arrow-down-s-line' : 'ri-arrow-right-s-line'}></AppIcon>
                </button>
                <span className={`grid h-7 w-7 shrink-0 place-items-center rounded-full text-[11px] font-bold shadow-sm ${active ? 'bg-primary-500 text-white ring-4 ring-primary-100' : 'bg-background-200 text-foreground-600'}`}>{index + 1}</span>
                <button type="button" onClick={() => onSelectWeek(week.id)} className="min-w-0 text-left">
                  <span className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                    <span className="min-w-0 break-words text-[12px] font-bold text-foreground-900 [overflow-wrap:anywhere]">{week.title || `Week ${week.weekNumber}`}</span>
                    {week.studyWeekStartDate ? (
                      <span className="inline-flex flex-wrap items-center gap-x-1 text-[10px] font-medium text-foreground-500">
                        <AppIcon className="ri-calendar-line shrink-0" />
                        Study week: <time dateTime={week.studyWeekStartDate}>{formatDateLabel(week.studyWeekStartDate)}</time>
                        – <time dateTime={week.studyWeekEndDate}>{formatDateLabel(week.studyWeekEndDate || '')}</time>
                      </span>
                    ) : moduleWeekDeliveryDate(week) && (
                      <span className="inline-flex flex-wrap items-center gap-x-1 text-[10px] font-medium text-foreground-400">
                        <AppIcon className="ri-calendar-line shrink-0" />
                        Delivery:
                        <time dateTime={moduleWeekDeliveryDate(week)} className="whitespace-nowrap tabular-nums">{formatDateLabel(moduleWeekDeliveryDate(week))}</time>
                      </span>
                    )}
                  </span>
                </button>
                <div className="col-span-4 flex flex-wrap items-center justify-between gap-x-2 gap-y-1 pl-7">
                  <p className="flex min-w-0 flex-1 flex-wrap items-center gap-x-1.5 gap-y-1 text-[10px] font-medium text-foreground-400">
                    <span>{activeTypeFilter ? `${shownComponents.length} ${activeTypeLabel} of ${week.components.length}` : `${week.components.length} components`}</span>
                    <span className="h-1 w-1 rounded-full bg-foreground-300"></span>
                    <span>{totalOtjh.toFixed(1)}h</span>
                    {!hasDeliveryDate && (
                      <>
                        <span className="h-1 w-1 rounded-full bg-foreground-300"></span>
                        <span className="text-[12px] font-semibold text-foreground-500">No delivery date this week</span>
                      </>
                    )}
                    {offScheduleByWeek.has(week.id) && (
                      <>
                        <span className="h-1 w-1 rounded-full bg-foreground-300"></span>
                        <span className="font-semibold text-foreground-500">
                          {offScheduleRunLabel(offScheduleByWeek.get(week.id)!.runs)}
                        </span>
                      </>
                    )}
                  </p>
                  <div className="ml-auto flex shrink-0 items-center gap-0.5">
                    {/* Duplicating copies the week's components in full. The live
                        session comes too, but without the booking behind it -- a
                        copied meeting id is the ORIGINAL's meeting, not a second one
                        (see `duplicateWeekInModule`) -- so the twin's card carries
                        the note above until its own meeting is created. */}
                    <button
                      type="button"
                      onMouseDown={event => event.stopPropagation()}
                      onClick={event => {
                        event.stopPropagation();
                        onDuplicateWeek(week.id);
                      }}
                      className="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-foreground-400 transition-smooth hover:bg-primary-50 hover:text-primary-600"
                      title="Duplicate week — copies every component; the live session comes without its Teams meeting"
                      aria-label={`Duplicate ${week.title || `Week ${week.weekNumber}`}`}
                    >
                      <AppIcon className="ri-file-copy-line text-sm"></AppIcon>
                    </button>
                    <button
                      type="button"
                      onMouseDown={event => event.stopPropagation()}
                      onClick={event => {
                        event.stopPropagation();
                        onDeleteWeek(week.id);
                      }}
                      className="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-foreground-400 transition-smooth hover:bg-red-50 hover:text-red-600"
                      title="Delete week"
                      aria-label={`Delete ${week.title || `Week ${week.weekNumber}`}`}
                    >
                      <AppIcon className="ri-delete-bin-line text-sm"></AppIcon>
                    </button>
                  </div>
                </div>
              </div>
              {/* Holiday notices keep their own strip below the week header,
                  so their text stays readable alongside the expanded components. */}
              {/* Stated on the week it belongs to, on the card's own
                  background: this week is completely ordinary and its live
                  session runs as authored. Whether it becomes a reading week,
                  keeps its session or something else is the author's call. */}
              {/* The note belongs to the WEEK, so it is offered once even when
                  a Mon+Fri week has two closed days: two editors over one value
                  would be two controls writing the same note. */}
              {weekHolidayNotices.map((slot, slotIndex) => (
                <WeekHolidayNotice
                  key={`holiday-${slot.date}`}
                  slot={slot}
                  weekDate={week.sessionDate}
                  compact
                  note={slotIndex === 0 ? {
                    enabled: Boolean(week.holidayNoteEnabled),
                    message: week.holidayNote || '',
                    onChange: next => onWeekHolidayNoteChange(week.id, next),
                  } : undefined}
                />
              ))}
              {pastModuleEndDate && <WeekPastEndDateNotice weekDate={latestWeekDeliveryDate} moduleEndDate={moduleEndDate} />}
              {unbookedCopiedSessions > 0 && <CopiedLiveSessionNotice count={unbookedCopiedSessions} />}
              {expanded && (
                <div className="border-t border-background-200 pb-2 pl-3 pr-2 pt-2">
                  {/* `holidayDates` is drawn from the same slots the week's
                      own notice above uses, so the warning on the week and the
                      warning on its live session always name the same day. It
                      warns and stops there -- the session keeps its date, its
                      week and its Teams meeting. */}
                  <WeekComponentRail
                    prepareLive={prepareLive}
                    pointStructure={{ points: pointDrafts.get(module.catalogueId || module.id, week.id)?.points || [],
                      onChange: points => { if (!readOnly) pointDrafts.update(module.catalogueId || module.id, week.id, () => points); } }}
                    componentSectionKey={componentId => pointDrafts.get(module.catalogueId || module.id, week.id)?.points
                      .find(point => point.componentIds.includes(componentId))?.id || null}
                    renderComponentList={(items, searchTerm, actions) => <WeekPointsNavigation
                      key={`${module.catalogueId || module.id}:${week.id}`}
                      moduleId={module.catalogueId || module.id}
                      weekId={week.id}
                      drafts={pointDrafts}
                      components={items.flatMap(item => item.members || [item.component])}
                      selectedId={selection?.kind === 'component' && selection.weekId === week.id ? selection.componentId : null}
                      onSelect={componentId => onSelectComponent(week.id, componentId)}
                      renderActivity={componentId => items.find(item => item.component.id === componentId)?.node}
                      onAddComponent={actions?.addComponent}
                      readOnly={readOnly}
                      expandAll={Boolean(searchTerm)}
                      revealComponentId={focusedComponentId}
                    />}
                    selfStudyOnly={module.isFreeCourse}
                    weekId={week.id}
                    displayWeek={week}
                    components={shownComponents}
                    selectedId={selection?.kind === 'component' && selection.weekId === week.id ? selection.componentId : null}
                    focusedId={focusedComponentId}
                    onSelectId={componentId => { if (componentId) onSelectComponent(week.id, componentId); }}
                    onChange={next => onComponentsChange(week.id, activeTypeFilter
                      ? mergeFilteredComponents(week.components, new Set(shownComponents.map(component => component.id)), next)
                      : next)}
                    pointsByType={pointsByType}
                    variant="nested"
                    weekSessionDate={week.sessionDate}
                    holidayDates={weekHolidayNotices.flatMap(slot => slot.holidays.map(holiday => holiday.startDate))}
                    dateDriftByComponentId={dateDriftByComponentId}
                    onReuseComponents={() => onReuseComponents(week.id)}
                    otherWeeks={module.weekStructure
                      .filter(other => other.id !== week.id)
                      .map(other => ({ id: other.id, label: other.title || `Week ${other.weekNumber}` }))}
                    onCopyComponentToWeek={onCopyComponentToWeek}
                    onMoveComponentToWeek={onMoveComponentToWeek}
                    recordingLinks={recordingLinks}
                  />
                </div>
              )}
            </div>}
            </Fragment>
          );
          })}
          </div>
        </div>
      </div>
    </aside>
  );
}

/**
 * The note a week carries when its own delivery date runs past the module's
 * end date.
 *
 * The end date can be typed by hand on the Edit module drawer, ahead of or
 * behind what the delivery pattern actually generates, so the two disagreeing
 * is not an error to fix here -- it is a fact for the author to see and act on
 * (stretch the end date, or trim the week). This states it and stops there:
 * the week keeps its date, its components and its live session exactly as
 * authored. It clears itself the moment the end date is edited to cover it.
 */
function WeekPastEndDateNotice({ weekDate, moduleEndDate }: { weekDate: string; moduleEndDate: string }) {
  return (
    <div data-testid="week-past-end-date-notice" className="relative border-t border-rose-200 bg-rose-50/70 px-2.5 py-1.5">
      <span aria-hidden className="pointer-events-none absolute inset-y-0 left-0 w-[3px] bg-rose-400"></span>
      <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[10px] font-semibold text-rose-900">
        <AppIcon className="ri-calendar-close-line shrink-0 text-sm text-rose-600"></AppIcon>
        <span>This week runs past the module's end date</span>
      </p>
      <p className="mt-0.5 text-[10px] leading-snug text-rose-900">
        This week delivers on {formatDateLabel(weekDate)}, after the module's end date of {formatDateLabel(moduleEndDate)}.
        Extend the end date on Edit module, or trim the week count, to bring them back in line.
      </p>
    </div>
  );
}

/**
 * The note a duplicated week carries until its live session is booked.
 *
 * Duplicating copies the session's authoring and none of its booking, because a
 * copied `teamsLiveSessionId` is not a second meeting -- it is the original's
 * meeting, its join link and its attendance, claimed by a second week. What that
 * leaves behind is a session that reads as completely ordinary and has nowhere
 * to join, so the week says so plainly rather than letting a reader find out on
 * the day. It is stated on the week's card, in the same strip the holiday notice
 * uses, and it disappears by itself once the meeting exists.
 */
function CopiedLiveSessionNotice({ count }: { count: number }) {
  return (
    <div data-testid="copied-live-session-notice" className="relative border-t border-sky-200 bg-sky-50/70 px-2.5 py-1.5">
      <span aria-hidden className="pointer-events-none absolute inset-y-0 left-0 w-[3px] bg-sky-400"></span>
      <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[10px] font-semibold text-sky-900">
        <AppIcon className="ri-information-line shrink-0 text-sm text-sky-600"></AppIcon>
        <span>
          {count === 1
            ? 'Copied live session: no Teams meeting yet'
            : `${count} copied live sessions: no Teams meeting yet`}
        </span>
      </p>
      <p className="mt-0.5 text-[10px] leading-snug text-sky-900">
        Everything else was copied. Use <span className="font-bold">Create Teams meeting</span> to book
        {count === 1 ? ' it' : ' them'} and give learners a join link.
      </p>
    </div>
  );
}

function MiniStructureMetric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-background-200 bg-background-50 px-2 py-1">
      <p className="text-[9px] font-bold uppercase tracking-wide text-foreground-400">{label}</p>
      <p className="text-[12px] font-heading font-bold text-foreground-950">{value}</p>
    </div>
  );
}

function ModuleBuilderScrollArea({ children, className = '', contentClassName = '' }: { children: ReactNode; className?: string; contentClassName?: string }) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [scrollbar, setScrollbar] = useState({ visible: false, top: 0, height: 0 });
  const updateScrollbar = useCallback(() => {
    const node = scrollRef.current;
    if (!node) return;
    const visible = node.scrollHeight > node.clientHeight + 1;
    if (!visible) {
      setScrollbar({ visible: false, top: 0, height: 0 });
      return;
    }
    const trackHeight = Math.max(1, node.clientHeight - 20);
    const height = Math.max(44, Math.round((node.clientHeight / node.scrollHeight) * trackHeight));
    const maxTop = Math.max(0, trackHeight - height);
    const maxScroll = Math.max(1, node.scrollHeight - node.clientHeight);
    const top = Math.round((node.scrollTop / maxScroll) * maxTop);
    setScrollbar({ visible: true, top, height });
  }, []);
  const moveScrollbar = useCallback((clientY: number, track: DOMRect) => {
    const node = scrollRef.current;
    if (!node) return;
    const maxTop = Math.max(0, track.height - scrollbar.height);
    const nextTop = Math.min(maxTop, Math.max(0, clientY - track.top - scrollbar.height / 2));
    const maxScroll = Math.max(1, node.scrollHeight - node.clientHeight);
    node.scrollTop = maxTop ? (nextTop / maxTop) * maxScroll : 0;
    updateScrollbar();
  }, [scrollbar.height, updateScrollbar]);
  const startScrollbarDrag = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    if (!scrollbar.visible) return;
    event.preventDefault();
    const track = event.currentTarget.getBoundingClientRect();
    event.currentTarget.setPointerCapture(event.pointerId);
    moveScrollbar(event.clientY, track);
    const handlePointerMove = (moveEvent: PointerEvent) => moveScrollbar(moveEvent.clientY, track);
    const handlePointerUp = () => {
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerUp);
    };
    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', handlePointerUp);
  }, [moveScrollbar, scrollbar.visible]);

  useEffect(() => {
    updateScrollbar();
    const timer = window.setTimeout(updateScrollbar, 0);
    window.addEventListener('resize', updateScrollbar);
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined' && scrollRef.current) {
      observer = new ResizeObserver(updateScrollbar);
      observer.observe(scrollRef.current);
    }
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('resize', updateScrollbar);
      observer?.disconnect();
    };
  }, [children, updateScrollbar]);

  return (
    <div className={`relative min-h-0 overflow-hidden ${className}`}>
      {scrollbar.visible && (
        <div
          aria-hidden
          onPointerDown={startScrollbarDrag}
          className="kbc-scrollbar-track absolute bottom-2.5 left-1 top-2.5 z-20 w-2 cursor-pointer rounded-full shadow-inner"
        >
          <div
            className="kbc-scrollbar-thumb absolute left-0 right-0 rounded-full shadow-sm"
            style={{ height: `${scrollbar.height}px`, transform: `translateY(${scrollbar.top}px)` }}
          />
        </div>
      )}
      <div ref={scrollRef} onScroll={updateScrollbar} className="module-course-structure-scroll h-full min-h-0 overflow-y-scroll py-2.5 pl-4">
        <div className={contentClassName}>{children}</div>
      </div>
    </div>
  );
}

function selectedComponentTypes(selectedTypes: Set<ModuleComponentType>) {
  return componentTypes
    .map(item => item.type)
    .filter(type => selectedTypes.has(type));
}

function toggleComponentType(selectedTypes: Set<ModuleComponentType>, type: ModuleComponentType) {
  const next = new Set(selectedTypes);
  if (next.has(type)) {
    next.delete(type);
  } else {
    next.add(type);
  }
  return next;
}

function ComponentTypeChecklist({ selectedTypes, onToggle, selfStudyOnly = false }: {
  selectedTypes: Set<ModuleComponentType>;
  onToggle: (type: ModuleComponentType) => void;
  selfStudyOnly?: boolean;
}) {
  const availableTypes = componentTypes.filter(item => !selfStudyOnly || isSelfStudyComponent(item.type));
  return (
    <div className="space-y-4">
      {componentTypeGroups.map(group => (
        <section key={group} className="rounded-lg border border-background-200 bg-background-50 p-3">
          <div className="mb-2 flex items-center justify-between gap-2">
            <p className="text-[10px] font-bold uppercase tracking-wide text-foreground-500">{group}</p>
            <span className="rounded-md bg-background-100 px-2 py-1 text-[9px] font-bold text-foreground-400">
              {availableTypes.filter(item => item.group === group).length}
            </span>
          </div>
          <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
            {availableTypes.filter(item => item.group === group).map(item => {
              const tone = componentToneClasses(item.tone);
              const checked = selectedTypes.has(item.type);
              return (
                <label
                  key={item.type}
                  className={`group grid min-h-[68px] cursor-pointer grid-cols-[18px_38px_minmax(0,1fr)_18px] items-center gap-3 rounded-lg border px-3 py-2.5 text-left transition-smooth ${checked ? 'border-primary-300 bg-primary-50 text-primary-800 shadow-sm shadow-primary-100/70' : 'border-background-200 bg-background-100/40 text-foreground-700 hover:border-primary-200 hover:bg-primary-50/50'}`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => onToggle(item.type)}
                    className="h-4 w-4 rounded border-foreground-300 accent-primary-500"
                  />
                  <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${tone.soft} ${tone.text}`}>
                    <AppIcon className={`${item.icon} text-base`}></AppIcon>
                  </span>
                  <span className="min-w-0">
                    <span className="block truncate text-[13px] font-bold text-foreground-900 group-hover:text-primary-800">{item.label}</span>
                    <span className="mt-0.5 block truncate text-[11px] font-medium leading-snug text-foreground-500">{componentTypeDescription(item.type)}</span>
                  </span>
                  <AppIcon className={`${checked ? 'ri-checkbox-circle-fill text-primary-500' : 'ri-add-circle-line text-foreground-300 group-hover:text-primary-400'} text-base`}></AppIcon>
                </label>
              );
            })}
          </div>
        </section>
      ))}
    </div>
  );
}

function ComponentTypeModal({ onClose, onAdd, title = 'What do you want to add?', description = 'Select one or more component types. You can edit the details after.', submitLabel = 'Add', initialSelectedTypes = [], selfStudyOnly = false }: {
  onClose: () => void;
  onAdd: (types: ModuleComponentType[]) => void | Promise<void>;
  title?: string;
  description?: string;
  submitLabel?: string;
  initialSelectedTypes?: ModuleComponentType[];
  selfStudyOnly?: boolean;
}) {
  const availableTypes = componentTypes.filter(item => !selfStudyOnly || isSelfStudyComponent(item.type));
  const [selectedTypes, setSelectedTypes] = useState<Set<ModuleComponentType>>(() => new Set(initialSelectedTypes));
  const selected = selectedComponentTypes(selectedTypes);
  return (
    <div className="fixed inset-0 z-[80] flex items-center justify-center bg-black/45 p-4 backdrop-blur-sm" onClick={onClose}>
      <div className="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-background-200 bg-background-50 shadow-2xl" onClick={event => event.stopPropagation()}>
        <div className="border-b border-background-200 bg-background-50 px-5 py-4">
          <div className="flex items-start justify-between gap-4">
            <div className="flex min-w-0 items-start gap-3">
              <span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-primary-50 text-primary-600">
                <AppIcon className="ri-layout-grid-line text-lg"></AppIcon>
              </span>
              <div className="min-w-0">
                <h3 className="text-base font-heading font-bold text-foreground-950">{title}</h3>
                <p className="mt-1 text-[12px] font-medium text-foreground-500">{description}</p>
              </div>
            </div>
            <button onClick={onClose} className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-foreground-500 transition-smooth hover:bg-background-100 hover:text-foreground-900" aria-label="Close">
              <AppIcon className="ri-close-line text-lg"></AppIcon>
            </button>
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="rounded-lg border border-primary-100 bg-primary-50 px-2.5 py-1 text-[11px] font-bold text-primary-700">{selected.length} selected</span>
            <span className="rounded-lg border border-background-200 bg-background-100 px-2.5 py-1 text-[11px] font-bold text-foreground-500">{availableTypes.length} available</span>
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto bg-background-100/45 p-4">
          <ComponentTypeChecklist
            selfStudyOnly={selfStudyOnly}
            selectedTypes={selectedTypes}
            onToggle={type => setSelectedTypes(current => toggleComponentType(current, type))}
          />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-background-200 bg-background-50 px-5 py-3">
          <div className="flex items-center gap-2">
            <button type="button" onClick={() => setSelectedTypes(new Set(availableTypes.map(item => item.type)))} className="h-9 rounded-lg border border-background-200 bg-background-50 px-3 text-[11px] font-bold text-foreground-600 transition-smooth hover:border-primary-200 hover:bg-primary-50 hover:text-primary-700">
              Select all
            </button>
            <button type="button" onClick={() => setSelectedTypes(new Set())} disabled={!selected.length} className="h-9 rounded-lg border border-background-200 bg-background-50 px-3 text-[11px] font-bold text-foreground-600 transition-smooth hover:bg-background-100 disabled:opacity-40">
              Clear
            </button>
          </div>
          <div className="flex items-center gap-2">
            <button type="button" onClick={onClose} className="h-9 rounded-lg border border-background-200 bg-background-50 px-3 text-[11px] font-bold text-foreground-700 transition-smooth hover:bg-background-100">
              Cancel
            </button>
            <button type="button" onClick={() => onAdd(selected)} disabled={!selected.length} className="inline-flex h-9 min-w-[150px] items-center justify-center gap-1.5 rounded-lg bg-primary-500 px-4 text-[11px] font-bold text-white shadow-sm transition-smooth hover:bg-primary-600 disabled:cursor-not-allowed disabled:opacity-50">
              <AppIcon className="ri-add-line"></AppIcon>
              {submitLabel} {selected.length || ''} component{selected.length === 1 ? '' : 's'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function OpeningModuleAlert({ title, mode, complete }: { title: string; mode: 'builder' | 'settings'; complete: boolean }) {
  const isSettings = mode === 'settings';
  // Escape the catalogue's direct-child positioning rule and stacking context.
  return createPortal(
    <div className="fixed inset-0 z-[90] flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm" aria-live="polite" aria-busy="true">
      <div className="w-full max-w-md overflow-hidden rounded-2xl border border-white/10 bg-background-50 text-center shadow-2xl">
        <div className="p-6">
          <LoadingSkeleton label={`Opening ${title} ${isSettings ? 'settings' : 'builder'}`} className="w-full" variant="rows" />
          <div aria-hidden="true" className="mt-5 rounded-xl border border-background-200 bg-background-100/70 p-3 text-left">
            <LoadingProgressBar complete={complete} />
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}

function ModuleBusyAlert({ title, message, detail, icon, complete }: { title: string; message: string; detail: string; icon: string; complete: boolean }) {
  return (
    <div className="fixed inset-0 z-[92] flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm" aria-live="polite" aria-busy="true">
      <div className="w-full max-w-md overflow-hidden rounded-2xl border border-white/10 bg-background-50 text-center shadow-2xl">
        <div className="p-6">
          <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full border-4 border-primary-100 bg-primary-50 text-primary-600">
            <AppIcon className={`${icon} text-2xl`}></AppIcon>
          </div>
          <h3 className="mt-4 text-lg font-heading font-bold text-foreground-950">{title}</h3>
          <p className="mx-auto mt-2 max-w-xs text-[13px] leading-relaxed text-foreground-500">{message}</p>
          <div className="mt-5 rounded-xl border border-background-200 bg-background-100/70 p-3 text-left">
            <div className="flex items-center gap-2 text-[12px] font-semibold text-foreground-700">
              <AppIcon className="ri-loader-4-line animate-spin text-primary-600"></AppIcon>
              {detail}
            </div>
            <LoadingProgressBar complete={complete} />
          </div>
        </div>
      </div>
    </div>
  );
}

function LoadingProgressBar({ tone = 'primary', complete }: { tone?: 'primary' | 'danger'; complete: boolean }) {
  const barClass = tone === 'danger' ? 'bg-red-500' : 'bg-primary-500';
  const glowClass = tone === 'danger' ? 'from-red-300/0 via-red-100/70 to-red-300/0' : 'from-primary-300/0 via-white/65 to-primary-300/0';
  const [progress, setProgress] = useState(0);

  useEffect(() => {
    if (complete) {
      setProgress(100);
      return;
    }

    setProgress(4);
    const timer = window.setInterval(() => {
      setProgress(current => {
        if (current >= 90) return current;
        const remaining = 90 - current;
        return Math.min(90, current + Math.max(0.4, remaining * 0.08));
      });
    }, 180);

    return () => window.clearInterval(timer);
  }, [complete]);

  return (
    <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-background-200" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress)} aria-label="Loading progress">
      <div
        className={`relative h-full overflow-hidden rounded-full ${barClass}`}
        style={{ width: `${progress}%`, transition: complete ? 'width 380ms ease-out' : 'width 180ms ease-out' }}
      >
        <div
          className={`absolute inset-y-0 right-0 w-20 bg-gradient-to-r ${glowClass}`}
        />
      </div>
    </div>
  );
}

// Merge note: the former WeekEditor signature was left incomplete when its
// replacement, ModuleWeekPanel, was introduced:
// function WeekEditor({ week, ksbSourceLabels, dragState, onDragState,
//   onDropReorder, onSelectComponent, onChange, onApplyTemplate, onAddLesson })
// The per-week panel, shown when a week is selected but no component is.
// The parts timeline itself now lives inline under the week's row in
// CourseStructure's accordion (WeekComponentRail, variant="nested") — this
// panel just keeps the week-level header actions (Reuse, Session KSB
// Mapping, Add component) and the summary/KSB-coverage inspector.
//
// "Add component" used to have a sibling, "Blank set", that opened the exact
// same multi-select modal and produced the exact same empty components — the
// only differences were which types started ticked and the button's wording.
// They were merged into this one button; the modal's own "Select all" already
// covers what "Blank set" was for. "Reuse" is the one that is actually
// different: it copies real authored components out of the library instead
// of creating empty ones. The only saved-template control on this screen is
// "From template" in the Course structure rail, which builds a whole new week.
function ModuleWeekPanel({ pointDrafts, saving, week, module, groupOptions, onChange, onOpenSessionKsbMapping, onAddLesson, onReuseComponents }: {
  pointDrafts: WeekPointDrafts;
  saving: boolean;
  week: ModuleWeek;
  module: ModuleCatalogueItem;
  groupOptions: GroupOption[];
  onChange: (updates: Partial<ModuleWeek>) => void;
  onOpenSessionKsbMapping?: () => void;
  onAddLesson: () => void;
  onReuseComponents: () => void;
}) {
  const totalOtjh = weekExpectedOtjhTotal(week);
  const offSchedule = useOffScheduleRuns(module).get(week.id);

  return (
    <section className="space-y-4">
      {offSchedule && (
        <OffScheduleRunDetails key={week.id} runs={offSchedule.runs} when={iso => reviewDateLabel(iso, offSchedule.timeZone)} />
      )}
      <div className="grid gap-3 rounded-2xl border border-foreground-200/60 bg-background-50 px-4 py-3 shadow-sm lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center lg:px-5">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex rounded-full bg-primary-100 px-2.5 py-1 text-[10px] font-bold text-primary-700">Week {week.weekNumber}</span>
            <span className="rounded-full bg-background-100 px-2.5 py-1 text-[10px] font-bold text-foreground-500">{week.components.length} components</span>
            <span className="rounded-full bg-emerald-50 px-2.5 py-1 text-[10px] font-bold text-emerald-700">{totalOtjh.toFixed(1)}h OTJH</span>
          </div>
          <div className="mt-1.5">
            <TextInput editField="title" label="Week title" value={week.title} onChange={value => onChange({ title: value })} />
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 lg:justify-end">
          <button onClick={onReuseComponents} className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-3 text-[11px] font-semibold text-primary-700 transition-smooth hover:bg-primary-100">
            <AppIcon className="ri-file-copy-line"></AppIcon>
            Reuse
          </button>
          <button onClick={onAddLesson} className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg bg-primary-500 px-3 text-[11px] font-semibold text-white shadow-sm transition-smooth hover:bg-primary-600">
            <AppIcon className="ri-add-line"></AppIcon>
            Add component
          </button>
        </div>
      </div>

      <WebWeekPointsEditor key={`${module.catalogueId || module.id}:${week.id}`} moduleId={module.catalogueId || module.id} weekId={week.id} drafts={pointDrafts} busy={saving}
        activities={week.components.map(component => ({ id: component.id, title: component.title, type: component.type }))} />

      <WeekOverviewPanel
        components={week.components}
        ksbMappings={week.ksbMappings}
        summary={week.summary}
        learningOutcomes={week.learningOutcomes}
        onChangeSummary={value => onChange({ summary: value })}
        onChangeLearningOutcomes={value => onChange({ learningOutcomes: value })}
      />

      <WeekAssignedGroupsSection week={week} module={module} groupOptions={groupOptions} />
    </section>
  );
}

function WeekAssignedGroupsSection({ week, module, groupOptions }: {
  week: ModuleWeek;
  module: ModuleCatalogueItem;
  groupOptions: GroupOption[];
}) {
  const normalise = (value?: string) => String(value || '').trim().toLowerCase();
  const [programmeFilter, setProgrammeFilter] = useState('');
  const [cohortFilter, setCohortFilter] = useState('');
  const [placingGroupKey, setPlacingGroupKey] = useState('');
  const [placedGroupKeys, setPlacedGroupKeys] = useState<string[]>([]);
  const [savedPlacedGroupKeys, setSavedPlacedGroupKeys] = useState<string[]>([]);
  const programmes = useMemo(() => Array.from(new Map(groupOptions
    .map(option => [option.programmeId || option.programme || '', option.programme || option.programmeId || ''] as const)
    .filter(([id]) => Boolean(id))).entries()).map(([id, name]) => ({ id, name })), [groupOptions]);
  const cohorts = useMemo(() => Array.from(new Map(groupOptions
    .filter(option => !programmeFilter || option.programmeId === programmeFilter || option.programme === programmeFilter)
    .map(option => [option.cohortId || option.cohort || '', option.cohort || option.cohortId || ''] as const)
    .filter(([id]) => Boolean(id))).entries()).map(([id, name]) => ({ id, name })), [groupOptions, programmeFilter]);
  const visibleGroups = useMemo(() => groupOptions.filter(option => (
    (!programmeFilter || option.programmeId === programmeFilter || option.programme === programmeFilter)
    && (!cohortFilter || option.cohortId === cohortFilter || option.cohort === cohortFilter)
  )), [groupOptions, programmeFilter, cohortFilter]);
  const sourceGroup = groupOptions.find(option => (
    normalise(option.key) === normalise(module.groupId)
    || normalise(option.name) === normalise(module.group)
  ));
  const placingGroup = groupOptions.find(option => option.key === placingGroupKey) || null;

  // The destination stores an independent week with its source `copiedFromId`.
  // Read that provenance once a programme/cohort is narrowed so the section
  // still says Placed after this source module has been reopened.
  useEffect(() => {
    if (!programmeFilter || !cohortFilter || !visibleGroups.length) {
      setSavedPlacedGroupKeys([]);
      return undefined;
    }
    let active = true;
    void loadCurriculumScope().then(async scope => {
      const candidates = scope.modules
        .map(module => ({
          module,
          group: visibleGroups.find(option => moduleMatchesGroup(module, {
            groupId: option.key,
            groupName: option.name,
            programmeId: option.programmeId,
          })),
        }))
        .filter((entry): entry is { module: typeof scope.modules[number]; group: GroupOption } => Boolean(entry.group));
      const matches = await Promise.all(candidates.map(async entry => {
        const id = entry.module.moduleCatalogueId || entry.module.catalogueId || entry.module.id;
        const structure = id ? await loadModuleStructure(id) : null;
        return structure?.weekStructure.some(candidate => candidate.copiedFromId === week.id) ? entry.group.key : '';
      }));
      if (active) setSavedPlacedGroupKeys(matches.filter(Boolean));
    }).catch(() => { if (active) setSavedPlacedGroupKeys([]); });
    return () => { active = false; };
  }, [cohortFilter, programmeFilter, visibleGroups, week.id]);

  return (
    <section className="rounded-2xl border border-background-200 bg-background-50 p-4 shadow-sm">
      <div className="flex items-start gap-2">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-primary-50 text-primary-700"><AppIcon className="ri-group-line" /></span>
        <div>
          <h3 className="text-[13px] font-heading font-bold text-foreground-900">Assigned groups</h3>
          <p className="mt-0.5 text-[11px] leading-4 text-foreground-500">Copy this complete week, including its outcomes, KSBs and components, into another delivery group.</p>
        </div>
      </div>
      <div className="mt-3 grid gap-2 md:grid-cols-2">
        <SelectMenu
          ariaLabel="Week assigned groups programme"
          value={programmeFilter}
          onChange={value => { setProgrammeFilter(value); setCohortFilter(''); }}
          options={programmes.map(option => ({ value: option.id, label: option.name }))}
          placeholder="All programmes"
          clearable
          size="sm"
        />
        <SelectMenu
          ariaLabel="Week assigned groups cohort"
          value={cohortFilter}
          onChange={setCohortFilter}
          disabled={!programmeFilter}
          options={cohorts.map(option => ({ value: option.id, label: option.name }))}
          placeholder={programmeFilter ? 'All cohorts' : 'Choose programme first'}
          clearable
          size="sm"
        />
      </div>
      {!programmeFilter ? <p className="mt-3 rounded-lg border border-dashed border-background-300 bg-background-100/60 px-3 py-3 text-center text-[11px] font-semibold text-foreground-500">Choose a programme, then a cohort, to view delivery groups.</p>
        : !cohortFilter ? <p className="mt-3 rounded-lg border border-dashed border-background-300 bg-background-100/60 px-3 py-3 text-center text-[11px] font-semibold text-foreground-500">Choose a cohort to view delivery groups.</p>
          : visibleGroups.length ? <div className="mt-3 grid gap-2 md:grid-cols-2">{visibleGroups.map(option => {
            const ownGroup = option.key === sourceGroup?.key;
            const placed = placedGroupKeys.includes(option.key) || savedPlacedGroupKeys.includes(option.key);
            return <div key={option.key} className="flex items-start gap-2 rounded-lg border border-background-200 bg-background-50 px-3 py-2">
              <span className={`mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full ${ownGroup || placed ? 'bg-primary-100 text-primary-700' : 'bg-background-100 text-foreground-400'}`}><AppIcon className={ownGroup || placed ? 'ri-check-line text-[11px]' : 'ri-group-line text-[10px]'} /></span>
              <span className="min-w-0 flex-1"><span className="block truncate text-[11px] font-bold text-foreground-800">{option.name}</span><span className="block truncate text-[10px] text-foreground-400">{option.cohort || 'No cohort'}</span></span>
              {ownGroup ? <span className="text-[10px] font-bold text-foreground-400">Current</span>
                : placed ? <span className="text-[10px] font-bold text-emerald-700">Placed</span>
                  : <button type="button" onClick={() => setPlacingGroupKey(option.key)} className="shrink-0 rounded-md bg-primary-50 px-2 py-1 text-[10px] font-bold text-primary-700 hover:bg-primary-100">Place week</button>}
            </div>;
          })}</div> : <p className="mt-3 text-center text-[11px] text-foreground-400">No groups match this programme and cohort.</p>}
      {placingGroup && <PlaceWeekDrawer
        week={week}
        groupId={placingGroup.key}
        groupName={placingGroup.name}
        programmeId={placingGroup.programmeId || module.programmeId}
        onClose={() => setPlacingGroupKey('')}
        onPlaced={() => {
          setPlacedGroupKeys(current => current.includes(placingGroup.key) ? current : [...current, placingGroup.key]);
          setPlacingGroupKey('');
        }}
      />}
    </section>
  );
}

function ComponentEditor({ component, module, week, availableModules, liveProgrammes, quizzes, quizzesLoading, onChange, onSettingChange, onAddKsb, onRemoveKsb }: {
  component: ModuleComponent;
  module: ModuleCatalogueItem;
  week: ModuleWeek;
  availableModules: ModuleBuilderListItem[];
  liveProgrammes: CurriculumProgramme[];
  quizzes: QuizPackageSummary[];
  quizzesLoading: boolean;
  onChange: (updates: Partial<ModuleComponent>) => void;
  onSettingChange: (key: string, value: string | number | boolean | string[]) => void;
  onAddKsb: () => void;
  onRemoveKsb: (mappingId: string) => void;
}) {
  const meta = componentTypes.find(item => item.type === component.type);
  const tone = componentToneClasses(meta?.tone);
  const validationIssues = validateComponentAuthoring(component);
  const fieldError = (path: string) => validationIssues.find(issue => issue.path.endsWith(path))?.message || '';
  const showApprenticeshipSettings = component.type !== 'quiz' && component.type !== 'monthly-ksb-quiz';
  return (
    <section className="overflow-hidden rounded-2xl border border-foreground-200/70 bg-background-50 shadow-sm">
      <div className="border-b border-background-200 bg-background-100/60 px-5 py-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex min-w-0 items-start gap-3">
            <span className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-xl ${tone.soft} ${tone.text}`}>
              <AppIcon className={`${meta?.icon || 'ri-file-line'} text-xl`}></AppIcon>
            </span>
            <div className="min-w-0 flex-1">
              <span className={`inline-flex items-center rounded-full px-3 py-1 text-[10px] font-bold ${tone.soft} ${tone.text}`}>{meta?.label || 'Component'}</span>
              <h3 className="mt-2 text-lg font-heading font-bold text-foreground-950 truncate">{componentSessionTitle(component, week, readableComponentTitle(component.title) || 'Untitled component')}</h3>
              <p className="mt-1 text-[12px] text-foreground-500">Content, completion rules, OTJH, points and apprenticeship mappings.</p>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <MiniMetric label="OTJH" value={Number(component.expectedOtjh || 0).toFixed(1)} />
            <MiniMetric label="Points" value={String(component.points || 0)} />
          </div>
        </div>
      </div>

      <div className="space-y-5 p-5">
        <EditorSection title="Identity" icon="ri-edit-line">
          <TextInput editField="title" label="Title" value={readableComponentTitle(component.title)} onChange={value => onChange({ title: value })} error={fieldError('title')} />
          <TextArea editField="description" label="Description" value={component.description} onChange={value => onChange({ description: value })} rows={4} />
        </EditorSection>

        <EditorSection title="Component content" icon="ri-file-list-3-line">
          <TypeSpecificFields
            component={component}
            module={module}
            week={week}
            availableModules={availableModules}
            liveProgrammes={liveProgrammes}
            quizzes={quizzes}
            quizzesLoading={quizzesLoading}
            onChange={onChange}
            onSettingChange={onSettingChange}
            fieldError={fieldError}
          />
        </EditorSection>

        <EditorSection title="Completion and reward" icon="ri-checkbox-circle-line">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <NumberInput editField="expectedOtjh" label="Expected OTJH hours" value={component.expectedOtjh} min={0} step={0.25} onChange={value => onChange({ expectedOtjh: value })} error={fieldError('expectedOtjh')} />
            <NumberInput editField="points" label="Points" value={component.points} min={0} step={1} onChange={value => onChange({ points: value })} error={fieldError('points')} />
          </div>
        </EditorSection>

        {showApprenticeshipSettings && (
          <EditorSection title="Apprenticeship settings" icon="ri-settings-3-line">
            <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
              <Checkbox editField="reflectionRequired" label="Reflection required" checked={component.reflectionRequired} onChange={value => onChange({ reflectionRequired: value })} />
              <Checkbox editField="tutorValidationRequired" label="Tutor validation" checked={component.tutorValidationRequired} onChange={value => onChange({ tutorValidationRequired: value })} />
            </div>
            <TextArea label="Completion rule" value={String(component.settings.completionRule ?? 'Mark complete')} onChange={value => onSettingChange('completionRule', value)} rows={2} />
            {/* Only asked for once reflection is required — there is nowhere for
                the learner's answer to go while the toggle above is off. */}
            {component.reflectionRequired && (
              <TextArea editField="reflectionQuestion" label="Reflection question" value={component.reflectionQuestion} onChange={value => onChange({ reflectionQuestion: value })} rows={3} error={fieldError('reflectionQuestion')} />
            )}
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <SelectInput label="Status" value={String(component.settings.contentStatus ?? 'Draft')} options={CONTENT_STATUSES} onChange={value => onSettingChange('contentStatus', value)} error={fieldError('settings.contentStatus')} />
              <TextInput label="Version" value={String(component.settings.version ?? '0.1')} onChange={value => onSettingChange('version', value)} error={fieldError('settings.version')} />
            </div>
          </EditorSection>
        )}
      </div>
    </section>
  );
}

function EditorSection({ title, icon, children }: { title: string; icon: string; children: React.ReactNode }) {
  return (
    <section className="space-y-3 rounded-xl border border-background-200 bg-background-50 p-4">
      <div className="flex items-center gap-2">
        <span className="grid h-7 w-7 place-items-center rounded-lg bg-background-100 text-foreground-500">
          <AppIcon className={`${icon} text-sm`}></AppIcon>
        </span>
        <h4 className="text-[12px] font-heading font-bold text-foreground-900">{title}</h4>
      </div>
      <div className="space-y-3">
        {children}
      </div>
    </section>
  );
}

function TypeSpecificFields({
  component,
  module,
  week,
  availableModules,
  liveProgrammes,
  quizzes,
  quizzesLoading,
  onChange,
  onSettingChange,
  fieldError,
}: {
  component: ModuleComponent;
  module: ModuleCatalogueItem;
  week: ModuleWeek;
  availableModules: ModuleBuilderListItem[];
  liveProgrammes: CurriculumProgramme[];
  quizzes: QuizPackageSummary[];
  quizzesLoading: boolean;
  onChange: (patch: Partial<ModuleComponent>) => void;
  onSettingChange: (key: string, value: string | number | boolean | string[]) => void;
  fieldError: (path: string) => string;
}) {
  const s = component.settings;
  const getString = (key: string) => String(s[key] ?? '');
  const getNumber = (key: string) => Number(s[key] ?? 0);
  const getBool = (key: string) => Boolean(s[key]);
  const getStringArray = (key: string) => Array.isArray(s[key]) ? (s[key] as string[]).map(value => String(value || '').trim()).filter(Boolean) : [];
  const [uploadingResource, setUploadingResource] = useState(false);
  const [uploadError, setUploadError] = useState('');
  const [teamsMeetingOpen, setTeamsMeetingOpen] = useState(false);
  const [groupProgrammeFilter, setGroupProgrammeFilter] = useState('');
  const [groupCohortFilter, setGroupCohortFilter] = useState('');
  const [groupFilter, setGroupFilter] = useState('');
  useEffect(() => {
    setGroupProgrammeFilter('');
    setGroupCohortFilter('');
    setGroupFilter('');
  }, [component.id, module.catalogueId]);

  const handleResourceUpload = async (file: File, componentType: 'podcast' | 'powerpoint' | 'reading' | 'assignment') => {
    setUploadingResource(true);
    setUploadError('');
    try {
      const result = await uploadComponentResource({
        moduleCatalogueId: module.catalogueId,
        componentId: component.id,
        componentType,
        file,
      });
      const uploaded = result.file;
      onSettingChange('uploadedFileName', uploaded.fileName);
      onSettingChange('uploadedFileUrl', uploaded.url);
      onSettingChange('uploadedFileSize', uploaded.size);
      onSettingChange('uploadedFileContentType', uploaded.contentType);
      onSettingChange('uploadSource', 'Device upload');
      if (componentType === 'podcast') {
        onSettingChange('podcastSource', 'Device upload');
        onSettingChange('podcastUrl', uploaded.url);
      } else if (componentType === 'powerpoint') {
        onSettingChange('fileName', uploaded.fileName);
        onSettingChange('presentationUrl', uploaded.url);
      } else if (componentType === 'reading') {
        onSettingChange('readingSource', 'File');
        onSettingChange('resourceUrl', uploaded.url);
      } else {
        onSettingChange('assignmentFileName', uploaded.fileName);
        onSettingChange('assignmentFileUrl', uploaded.url);
      }
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : 'Unable to upload file.');
    } finally {
      setUploadingResource(false);
    }
  };

  if (component.type === 'live-session') {
    const groupOptions = liveSessionGroupOptions(module);
    const selectedGroupKeys = getStringArray('selectedGroupKeys');
    const selectedGroupSet = new Set(selectedGroupKeys);
    const programmeOptions = Array.from(new Map(groupOptions.map(option => [option.programmeId || option.programme, option.programme])).entries())
      .filter(([value, label]) => value && label)
      .map(([value, label]) => ({ value, label }));
    const cohortOptions = Array.from(new Map(groupOptions
      .filter(option => !groupProgrammeFilter || option.programmeId === groupProgrammeFilter || option.programme === groupProgrammeFilter)
      .map(option => [option.cohortId || option.cohort, option.cohort])).entries())
      .filter(([value, label]) => value && label)
      .map(([value, label]) => ({ value, label }));
    const filteredGroupOptions = groupOptions.filter(option => (
      (!groupProgrammeFilter || option.programmeId === groupProgrammeFilter || option.programme === groupProgrammeFilter)
      && (!groupCohortFilter || option.cohortId === groupCohortFilter || option.cohort === groupCohortFilter)
      && (!groupFilter || option.key === groupFilter)
    ));
    const updateSelectedGroups = (nextKeys: string[]) => {
      const nextSet = new Set(nextKeys);
      onSettingChange('selectedGroupKeys', nextKeys);
      onSettingChange('selectedGroupNames', groupOptions.filter(option => nextSet.has(option.key)).map(option => option.group));
    };
    const toggleGroup = (key: string) => {
      const nextSet = new Set(selectedGroupKeys);
      if (nextSet.has(key)) nextSet.delete(key);
      else nextSet.add(key);
      updateSelectedGroups(groupOptions.map(option => option.key).filter(optionKey => nextSet.has(optionKey)));
    };
    return (
      <EditorBlock title="Live Teams session">
        <p className="rounded-lg border border-primary-100 bg-primary-50 px-3 py-2 text-[11px] font-medium text-primary-700">
          Create the Microsoft Teams meeting here, invite attendees, and keep its join link with this live-session component.
        </p>
        <div className="rounded-xl border border-background-200 bg-background-50 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p className="text-[10px] font-bold uppercase text-foreground-400">Assigned groups</p>
              <p className="mt-0.5 text-[11px] font-semibold text-foreground-500">{selectedGroupKeys.length} of {groupOptions.length} selected</p>
            </div>
            {!!groupOptions.length && groupProgrammeFilter && groupCohortFilter && (
              <div className="flex items-center gap-1.5">
                <button type="button" onClick={() => updateSelectedGroups(Array.from(new Set([...selectedGroupKeys, ...filteredGroupOptions.map(option => option.key)])))} disabled={!filteredGroupOptions.length} className="h-7 rounded-md bg-background-100 px-2 text-[10px] font-bold text-foreground-700 transition-smooth hover:bg-background-200 disabled:opacity-40">
                  Select all
                </button>
                <button type="button" onClick={() => updateSelectedGroups([])} className="h-7 rounded-md bg-background-100 px-2 text-[10px] font-bold text-foreground-700 transition-smooth hover:bg-background-200">
                  Clear
                </button>
              </div>
            )}
          </div>
          {groupOptions.length ? (
            <>
              <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-3">
                <SelectMenu
                  ariaLabel="Assigned groups programme"
                  value={groupProgrammeFilter}
                  onChange={value => { setGroupProgrammeFilter(value); setGroupCohortFilter(''); setGroupFilter(''); }}
                  options={programmeOptions}
                  placeholder="Select a programme"
                  clearable
                  size="sm"
                />
                <SelectMenu
                  ariaLabel="Assigned groups cohort"
                  value={groupCohortFilter}
                  onChange={value => { setGroupCohortFilter(value); setGroupFilter(''); }}
                  disabled={!groupProgrammeFilter}
                  options={cohortOptions}
                  placeholder={groupProgrammeFilter ? 'Select a cohort' : 'Choose programme first'}
                  clearable
                  size="sm"
                />
                <SelectMenu
                  ariaLabel="Assigned groups group"
                  value={groupFilter}
                  onChange={setGroupFilter}
                  disabled={!groupCohortFilter}
                  options={groupOptions.filter(option => (!groupProgrammeFilter || option.programmeId === groupProgrammeFilter || option.programme === groupProgrammeFilter) && (!groupCohortFilter || option.cohortId === groupCohortFilter || option.cohort === groupCohortFilter)).map(option => ({ value: option.key, label: option.group }))}
                  placeholder={groupCohortFilter ? 'All groups in cohort' : 'Choose cohort first'}
                  clearable
                  size="sm"
                />
              </div>
              {!groupProgrammeFilter || !groupCohortFilter ? (
                <p className="mt-3 rounded-lg border border-dashed border-background-300 bg-background-100/60 px-3 py-4 text-center text-[11px] font-semibold text-foreground-500">Choose a programme, then a cohort, to view delivery groups.</p>
              ) : (
              <div className="mt-3 grid max-h-64 grid-cols-1 gap-2 overflow-y-auto pr-1 md:grid-cols-2">
              {filteredGroupOptions.map(option => (
                <label key={option.key} className={`flex min-h-10 items-start gap-2 rounded-lg border px-3 py-2 transition-smooth ${selectedGroupSet.has(option.key) ? 'border-primary-300 bg-primary-50 text-primary-900' : 'border-background-200 bg-background-100/50 text-foreground-700 hover:border-primary-200'}`}>
                  <input
                    type="checkbox"
                    checked={selectedGroupSet.has(option.key)}
                    onChange={() => toggleGroup(option.key)}
                    className="mt-0.5 h-4 w-4 rounded border-foreground-300 text-primary-600 focus:ring-primary-300"
                  />
                  <span className="min-w-0">
                    <span className="block truncate text-[12px] font-bold">{option.group}</span>
                    {option.cohort && <span className="mt-0.5 block truncate text-[10px] font-semibold opacity-70">{option.cohort}</span>}
                  </span>
                </label>
              ))}
              {!filteredGroupOptions.length && <p className="col-span-full rounded-lg border border-dashed border-background-300 px-3 py-4 text-center text-[11px] font-semibold text-foreground-500">No groups match these filters.</p>}
            </div>)
            }
            </>
          ) : (
            <p className="mt-3 rounded-lg border border-dashed border-background-300 bg-background-100/60 px-3 py-4 text-center text-[11px] font-semibold text-foreground-500">
              No delivery groups are linked to this module yet.
            </p>
          )}
        </div>
        <div className="rounded-xl border border-background-200 bg-background-50 p-3">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              <p className="text-[10px] font-bold uppercase text-foreground-400">Microsoft Teams meeting</p>
              {getString('liveSessionUrl') ? (
                <a href={getString('liveSessionUrl')} target="_blank" rel="noreferrer" className="mt-1 block truncate text-[12px] font-bold text-primary-600 hover:text-primary-700">
                  <AppIcon className="ri-microsoft-teams-line mr-1"></AppIcon>
                  Open meeting link
                </a>
              ) : (
                <p className="mt-1 text-[11px] font-semibold text-foreground-500">No Teams meeting has been created yet.</p>
              )}
              {getString('teamsOrganizerEmail') && <p className="mt-1 truncate text-[10px] font-semibold text-foreground-400">Organizer: {getString('teamsOrganizerEmail')}</p>}
            </div>
            <button
              type="button"
              onClick={() => setTeamsMeetingOpen(true)}
              className="inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-lg bg-primary-500 px-4 text-[11px] font-bold text-white shadow-sm transition-smooth hover:bg-primary-600"
            >
              <AppIcon className="ri-calendar-event-line"></AppIcon>
              {/* The same dialog either way. With a calendar already booked it
                  opens on that calendar, so this updates it rather than
                  making a second one. */}
              {getString('liveSessionUrl') ? 'Update Teams meeting' : 'Create Teams meeting'}
            </button>
          </div>
          {getString('liveSessionUrl') && (
            <div className="mt-3">
              <TextInput label="Teams meeting URL" value={getString('liveSessionUrl')} onChange={value => onSettingChange('liveSessionUrl', value)} />
            </div>
          )}
          {/* This live session is delivered by its own additional meeting, so
              that meeting IS its Teams link — the module's calendar skips this
              session entirely and never writes its link here. Read-only: the
              meeting lives in Microsoft, booked with its own organiser and
              guests from the Additional week meeting tab. */}
          {getString('extraTeamsMeetingUrl') && (
            <div className="mt-3 rounded-lg border border-violet-200 bg-violet-50/70 px-3 py-2.5">
              <p className="text-[10px] font-bold uppercase text-violet-700">This session runs as an additional meeting</p>
              <a href={getString('extraTeamsMeetingUrl')} target="_blank" rel="noreferrer" className="mt-1 block truncate text-[12px] font-bold text-primary-600 hover:text-primary-700">
                <AppIcon className="ri-microsoft-teams-line mr-1"></AppIcon>
                {getString('extraTeamsSubject') || 'Open the additional meeting link'}
              </a>
              <p className="mt-1 truncate text-[10px] font-semibold text-foreground-500">
                {getString('extraTeamsOrganizerEmail') ? `Organizer: ${getString('extraTeamsOrganizerEmail')} · ` : ''}
                Not on this module&rsquo;s Teams calendar, and not counted among its sessions.
              </p>
            </div>
          )}
        </div>
        <TextArea label="Session outline" value={getString('sessionPurpose')} onChange={value => onSettingChange('sessionPurpose', value)} rows={3} />
        {teamsMeetingOpen && (
          <TeamsMeetingModal
            module={module}
            /* Opened from this live session, so the additional-meeting tab
               starts on the week this live session actually belongs to. */
            initialWeekId={component.weekId}
            onRestored={restored => {
              const saved = restored.weekStructure.flatMap(item => item.components).find(item => item.id === component.id);
              if (saved) onChange({ settings: { ...component.settings, ...saved.settings } });
            }}
            onClose={() => setTeamsMeetingOpen(false)}
          />
        )}
      </EditorBlock>
    );
  }

  if (component.type === 'video') {
    const sourceType = normaliseVideoSourceType(getString('sourceType') || getString('provider'));
    const updateSourceType = (value: string) => {
      onSettingChange('sourceType', value);
      onSettingChange('provider', providerForVideoSourceType(value));
      onSettingChange('legacyUnsupportedSource', false);
      onSettingChange('legacySourceType', '');
    };

    return (
      <EditorBlock title="Video component">
        <CurriculumVideoUpload key={`${module.catalogueId}:${component.id}`} targetId={module.catalogueId} componentId={component.id} title={component.title}
          source={getString('videoUrl') || getString('embedCode')}
          onUploaded={settings => onChange({ settings: { ...component.settings, ...settings } })} />
        {(getString('legacySourceType') === 'Shortcode' || getString('sourceType') === 'Shortcode' || getBool('legacyUnsupportedSource')) && (
          <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] font-semibold text-amber-800">
            This component uses a legacy Shortcode source. Shortcode playback is not supported in the new Module Builder, so the original value is preserved until you choose a supported source.
          </p>
        )}
        <div className="grid grid-cols-1 gap-3 md:grid-cols-[220px_minmax(0,1fr)]">
          <SelectInput label="Source type" value={sourceType} options={MEDIA_SOURCE_TYPES} onChange={updateSourceType} />
          {sourceType === 'Embed' ? (
            <div>
              <TextArea label="Embed iframe content" value={getString('embedCode')} onChange={value => onSettingChange('embedCode', value)} rows={4} error={fieldError('settings.embedCode')} />
              <EmbedFramingNotice value={getString('embedCode')} />
            </div>
          ) : (
            <TextInput label={sourceType === 'HTML (MP4)' ? 'MP4 file URL' : 'Video URL'} value={getString('videoUrl')} onChange={value => onSettingChange('videoUrl', value)} error={fieldError('settings.videoUrl')} />
          )}
        </div>

        <div className="grid grid-cols-1 gap-2 md:grid-cols-2 md:items-end">
          <NumberInput label="Component duration (minutes)" value={getNumber('durationMinutes')} min={0} step={1} onChange={value => onSettingChange('durationMinutes', value)} />
          <NumberInput label="Required progress (%)" value={getNumber('requiredProgressPercentage')} min={0} max={100} step={1} onChange={value => onSettingChange('requiredProgressPercentage', value)} error={fieldError('settings.requiredProgressPercentage')} />
        </div>

        <RichTextDraft label="Component content" value={getString('lessonContent')} onChange={value => onSettingChange('lessonContent', value)} rows={10} />
      </EditorBlock>
    );
  }

  if (component.type === 'podcast') {
    const sourceType = getString('podcastSource') || 'External URL';
    return (
      <EditorBlock title="Podcast source">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-[220px_minmax(0,1fr)]">
          <SelectInput label="Source type" value={sourceType} options={PODCAST_SOURCE_TYPES} onChange={value => onSettingChange('podcastSource', value)} />
          {sourceType === 'Embed' ? (
            <div>
              <TextArea label="Embed code" value={getString('embedCode')} onChange={value => onSettingChange('embedCode', value)} rows={4} error={fieldError('settings.embedCode')} />
              <EmbedFramingNotice value={getString('embedCode')} />
            </div>
          ) : sourceType === 'Shortcode' ? (
            <TextInput label="Shortcode" value={getString('shortcode')} onChange={value => onSettingChange('shortcode', value)} />
          ) : (
            <TextInput label={sourceType === 'Device upload' ? 'Uploaded audio URL' : 'Podcast URL'} value={getString('podcastUrl')} onChange={value => onSettingChange('podcastUrl', value)} error={fieldError('settings.podcastUrl')} />
          )}
        </div>
        <ComponentResourceUpload
          label="Upload podcast audio"
          accept="audio/*,.mp3,.m4a,.mp4,.wav,.aac,.ogg,.oga,.webm"
          uploadedName={getString('uploadedFileName')}
          uploadedUrl={getString('uploadedFileUrl')}
          uploadedSize={getNumber('uploadedFileSize')}
          uploading={uploadingResource}
          error={uploadError}
          onUpload={file => handleResourceUpload(file, 'podcast')}
        />
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <NumberInput label="Duration in minutes" value={getNumber('durationMinutes')} min={0} step={1} onChange={value => onSettingChange('durationMinutes', value)} />
          <NumberInput label="Required progress (%)" value={getNumber('requiredProgressPercentage')} min={0} max={100} step={1} onChange={value => onSettingChange('requiredProgressPercentage', value)} error={fieldError('settings.requiredProgressPercentage')} />
        </div>
      </EditorBlock>
    );
  }

  if (component.type === 'reading') {
    const rawReadingSource = getString('readingSource');
    const readingSource = rawReadingSource === 'File'
      ? 'LMS resource'
      : rawReadingSource === 'Text'
        ? 'Written in LMS'
        : (rawReadingSource || 'Written in LMS');
    const isReadingFile = readingSource === 'LMS resource';
    const isReadingUrl = readingSource === 'URL';
    return (
      <EditorBlock title="Reading source and content">
        <SelectInput label="Reading source" value={readingSource} options={READING_SOURCE_TYPES} onChange={value => onSettingChange('readingSource', value === 'LMS resource' ? 'File' : value === 'Written in LMS' ? 'Text' : value)} />
        {isReadingUrl && <TextInput label="Reading URL" value={getString('resourceUrl')} onChange={value => onSettingChange('resourceUrl', value)} error={fieldError('settings.resourceUrl')} />}
        {isReadingFile && (
          <ComponentResourceUpload
            label="Upload reading file"
            accept=".txt,.doc,.docx,.pdf,.rtf,.odt,text/plain,application/pdf,application/msword,application/vnd.openxmlformats-officedocument.wordprocessingml.document,application/rtf,application/vnd.oasis.opendocument.text"
            uploadedName={getString('uploadedFileName')}
            uploadedUrl={getString('uploadedFileUrl') || getString('resourceUrl')}
            uploadedSize={getNumber('uploadedFileSize')}
            uploading={uploadingResource}
            error={uploadError}
            onUpload={file => handleResourceUpload(file, 'reading')}
          />
        )}
        <RichTextDraft label="Short description of the component" value={getString('shortDescription')} onChange={value => onSettingChange('shortDescription', value)} rows={5} compact />
        {!isReadingFile && <RichTextDraft label="Component content" value={getString('readingContent')} onChange={value => onSettingChange('readingContent', value)} rows={14} htmlOnly />}
      </EditorBlock>
    );
  }

  if (component.type === 'powerpoint') {
    return (
      <EditorBlock title="PowerPoint resource">
        <TextInput label="Presentation URL" value={getString('presentationUrl')} onChange={value => onSettingChange('presentationUrl', value)} error={fieldError('settings.presentationUrl')} />
        <ComponentResourceUpload
          label="Upload slide deck"
          accept=".ppt,.pptx,.pps,.ppsx,.pdf,application/vnd.ms-powerpoint,application/vnd.openxmlformats-officedocument.presentationml.presentation,application/pdf"
          uploadedName={getString('uploadedFileName') || getString('fileName')}
          uploadedUrl={getString('uploadedFileUrl')}
          uploadedSize={getNumber('uploadedFileSize')}
          uploading={uploadingResource}
          error={uploadError}
          onUpload={file => handleResourceUpload(file, 'powerpoint')}
        />
      </EditorBlock>
    );
  }

  if (component.type === 'quiz' || component.type === 'monthly-ksb-quiz') {
    return (
      <EditorBlock title={component.type === 'monthly-ksb-quiz' ? 'Monthly KSB quiz link' : 'Linked LMS quiz'}>
        {component.type === 'monthly-ksb-quiz' && <TextInput label="Month focus" value={getString('monthFocus')} onChange={value => onSettingChange('monthFocus', value)} />}
        <LinkedQuizSelector
          component={component}
          module={module}
          week={week}
          availableModules={availableModules}
          liveProgrammes={liveProgrammes}
          quizzes={quizzes}
          loading={quizzesLoading}
          onSettingChange={onSettingChange}
        />
      </EditorBlock>
    );
  }

  if (component.type === 'reflection') {
    return (
      <EditorBlock title="Reflection and guidance">
        {/* For a reflection component the question *is* its content, so this is
            the same first-class field the assurance section edits -- not a
            second copy of it in `settings`. */}
        <TextArea editField="reflectionQuestion" label="Reflection question" value={component.reflectionQuestion} onChange={value => onChange({ reflectionQuestion: value })} rows={4} />
        <NumberInput label="Minimum word count" value={getNumber('minimumWordCount')} min={0} step={50} onChange={value => onSettingChange('minimumWordCount', value)} />
      </EditorBlock>
    );
  }

  if (component.type === 'assignment') {
    return (
      <EditorBlock title="Assignment">
        <TextInput label="Title shown to learners" value={getString('learnerTitle')} onChange={value => onSettingChange('learnerTitle', value)} />
        <p className="text-[11px] text-foreground-400">All assignments appear automatically in Monthly submission and use the 8-step submission.</p>
        <AssignmentTopicsEditor value={component.settings.assignmentTopics}
          legacyQuestion={getString('assignmentBrief') || getString('assignmentContent')}
          legacyInstructions={getString('submissionInstructions')}
          legacyResources={(getString('assignmentFileUrl') || getString('uploadedFileUrl')) ? [{ fileName: getString('assignmentFileName') || getString('uploadedFileName'), url: getString('assignmentFileUrl') || getString('uploadedFileUrl'), size: getNumber('uploadedFileSize'), contentType: getString('uploadedFileContentType') }] : []}
          onChange={value => onSettingChange('assignmentTopics', value)}
          onUpload={async file => (await uploadComponentResource({ moduleCatalogueId: module.catalogueId, componentId: component.id, componentType: 'assignment', file, topicResource: true })).file} />
        <TextInput label="Due timing relative to week" value={getString('dueTiming')} onChange={value => onSettingChange('dueTiming', value)} />
      </EditorBlock>
    );
  }

  if (component.type === 'coaching-preparation') {
    return (
      <EditorBlock title="Coaching preparation">
        <TextArea label="Preparation prompt" value={getString('preparationPrompt')} onChange={value => onSettingChange('preparationPrompt', value)} rows={4} />
      </EditorBlock>
    );
  }

  return (
    <EditorBlock title="Checkpoint quiz">
      <TextInput label="Checkpoint title" value={getString('checkpointTitle')} onChange={value => onSettingChange('checkpointTitle', value)} />
      <TextArea label="Checkpoint questions" value={getString('checkpointQuestions')} onChange={value => onSettingChange('checkpointQuestions', value)} rows={4} />
    </EditorBlock>
  );
}

function LinkedQuizSelector({
  component,
  module,
  week,
  availableModules,
  liveProgrammes,
  quizzes,
  loading,
  onSettingChange,
}: {
  component: ModuleComponent;
  module: ModuleCatalogueItem;
  week: ModuleWeek;
  availableModules: ModuleBuilderListItem[];
  liveProgrammes: CurriculumProgramme[];
  quizzes: QuizPackageSummary[];
  loading: boolean;
  onSettingChange: (key: string, value: string | number | boolean | string[]) => void;
}) {
  const settings = component.settings;
  const allDeliveryUsages = uniqueDeliveryUsages([
    ...((module as ModuleBuilderListItem).deliveryUsages || []),
    ...availableModules.flatMap(item => item.deliveryUsages || []),
    ...availableModules.map(moduleDeliveryUsageFallback),
  ]);
  const programmeAliases = buildProgrammeAliasMap(liveProgrammes, allDeliveryUsages);
  const liveProgrammeKeys = new Set(Array.from(programmeAliases.keys()));
  const deliveryUsages = allDeliveryUsages.filter(usage => !liveProgrammeKeys.size || programmeAliases.has(normaliseQuizKey(usage.programme)) || programmeAliases.has(normaliseQuizKey(usage.programmeId)));
  const requestedProgramme = String(settings.quizProgramme || module.programmeName || '');
  const programmeOptions = uniqueTextOptions([
    ...liveProgrammes.map(programme => programme.name),
    ...deliveryUsages.map(usage => usage.programme),
  ]);
  const selectedProgramme = optionOrFirst(canonicalProgrammeName(requestedProgramme, programmeAliases), programmeOptions);

  const selectedProgrammeKeys = programmeMatchKeys(selectedProgramme, programmeAliases);
  const pathsForProgramme = deliveryUsages.filter(usage => matchesProgrammeUsage(usage, selectedProgrammeKeys));
  const cohortOptions = uniqueTextOptions(pathsForProgramme.map(usage => usage.cohort));
  const selectedCohort = optionOrFirst(String(settings.quizCohort || ''), cohortOptions);

  const pathsForCohort = pathsForProgramme.filter(usage => matchesPathValue(usage.cohort, usage.cohortId, selectedCohort));
  const groupOptions = uniqueTextOptions(pathsForCohort.map(usage => usage.group));
  const selectedGroup = optionOrFirst(String(settings.quizGroup || ''), groupOptions);

  const pathsForGroup = pathsForCohort.filter(usage => matchesPathValue(usage.group, usage.groupId, selectedGroup));
  const moduleOptions = uniqueTextOptions(pathsForGroup.map(usage => usage.moduleTitle));
  const selectedModule = optionOrFirst(String(settings.quizModule || module.title || ''), moduleOptions);
  const selectedWeekNumber = String(settings.quizWeekNumber || week.weekNumber || 1);
  const selectedQuizId = String(settings.linkedQuizId || '');

  const selectedModuleItem = findModuleForDeliveryPath(availableModules, {
    programme: selectedProgramme,
    cohort: selectedCohort,
    group: selectedGroup,
    moduleTitle: selectedModule,
  }) || module;
  const weekOptions = uniqueWeekOptions([
    ...selectedModuleItem.weekStructure.map(item => ({
      value: String(item.weekNumber || item.title || item.id),
      label: item.title || `Week ${item.weekNumber}`,
      week: item,
    })),
    {
      value: selectedWeekNumber,
      label: week.title || `Week ${selectedWeekNumber}`,
      week,
    },
  ]);
  const selectedWeek = weekOptions.find(option => option.value === selectedWeekNumber)?.week || week;
  const weekCandidates = quizWeekIdCandidates(selectedModuleItem, selectedWeek, selectedProgramme);
  const eligibleQuizzes = quizzes.filter(quiz => {
    if (String(quiz.status || '').toLowerCase() === 'trash') return false;
    if (quiz.assessmentType && !['quiz', 'monthly-ksb-quiz'].includes(String(quiz.assessmentType).toLowerCase())) return false;
    return true;
  });
  const programmeQuizzes = eligibleQuizzes.filter(quiz => !selectedProgrammeKeys.size || selectedProgrammeKeys.has(normaliseQuizKey(quiz.programme)) || selectedProgrammeKeys.has(normaliseQuizKey(quiz.programmeId)));
  const moduleQuizzes = programmeQuizzes.filter(quiz => !selectedModule || matchesQuizText(quiz.module, selectedModule));
  const weekQuizzes = moduleQuizzes.filter(quiz => weekCandidates.has(String(quiz.weekId || '')));
  const quizOptions = uniqueQuizzes(weekQuizzes.length ? weekQuizzes : moduleQuizzes.length ? moduleQuizzes : programmeQuizzes);
  const selectedQuiz = quizOptions.find(quiz => String(quiz.id) === selectedQuizId)
    || null;
  const selectedQuizValue = selectedQuiz ? selectedQuizId : '';
  const resolvedQuizWeekId = String(selectedQuiz?.weekId || settings.quizWeekId || Array.from(weekCandidates)[0] || '');
  const [technicalOpen, setTechnicalOpen] = useState(false);
  const pathSummary = [
    { label: 'Programme', value: selectedProgramme || 'Not set' },
    { label: 'Cohort', value: selectedCohort || 'Not set' },
    { label: 'Group', value: selectedGroup || 'Not set' },
    { label: 'Module', value: selectedModule || 'Not set' },
    { label: 'Week', value: weekOptions.find(option => option.value === selectedWeekNumber)?.label || selectedWeekNumber || 'Not set' },
  ];

  const applyQuiz = (quizId: string) => {
    const quiz = quizOptions.find(item => String(item.id) === quizId);
    onSettingChange('linkedQuizId', quizId);
    onSettingChange('linkedActivity', quiz?.title || '');
    onSettingChange('quizWeekId', quiz?.weekId || Array.from(weekCandidates)[0] || '');
    onSettingChange('numberOfQuestions', Number(quiz?.questions || 0));
    onSettingChange('passMarkPercentage', Number(quiz?.passingGrade || 0));
    onSettingChange('quizDuration', Number(quiz?.duration || 0));
    onSettingChange('quizStatus', quiz?.status || '');
  };

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-primary-100 bg-primary-50/80 px-3 py-3">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex min-w-0 items-center gap-2">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary-600 text-white">
              <AppIcon className="ri-questionnaire-line text-sm"></AppIcon>
            </span>
            <div className="min-w-0">
              <p className="text-[12px] font-bold text-primary-950">Linked LMS quiz</p>
              <p className="truncate text-[11px] font-semibold text-primary-700">{selectedQuiz ? selectedQuiz.title : `${quizOptions.length} quiz${quizOptions.length === 1 ? '' : 'zes'} available`}</p>
            </div>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {pathSummary.map(item => (
              <span key={item.label} className="inline-flex max-w-[12rem] items-center gap-1 rounded-full bg-background-50 px-2.5 py-1 text-[10px] font-bold text-foreground-700 ring-1 ring-primary-100" title={`${item.label}: ${item.value}`}>
                <span className="text-foreground-400">{item.label}</span>
                <span className="truncate">{item.value}</span>
              </span>
            ))}
          </div>
        </div>
      </div>
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
        <SelectInput label="Programme" value={selectedProgramme} options={programmeOptions} onChange={value => {
          onSettingChange('quizProgramme', value);
          onSettingChange('quizCohort', '');
          onSettingChange('quizGroup', '');
          onSettingChange('quizModule', '');
          onSettingChange('quizWeekNumber', '');
          onSettingChange('quizWeekId', '');
          onSettingChange('linkedQuizId', '');
          onSettingChange('linkedActivity', '');
        }} />
        <SelectInput label="Cohort" value={selectedCohort} options={cohortOptions} onChange={value => {
          onSettingChange('quizCohort', value);
          onSettingChange('quizGroup', '');
          onSettingChange('quizModule', '');
          onSettingChange('quizWeekNumber', '');
          onSettingChange('quizWeekId', '');
          onSettingChange('linkedQuizId', '');
          onSettingChange('linkedActivity', '');
        }} disabled={!cohortOptions.filter(Boolean).length} helper={!cohortOptions.filter(Boolean).length ? 'No cohorts for this programme.' : undefined} />
        <SelectInput label="Group" value={selectedGroup} options={groupOptions} onChange={value => {
          onSettingChange('quizGroup', value);
          onSettingChange('quizModule', '');
          onSettingChange('quizWeekNumber', '');
          onSettingChange('quizWeekId', '');
          onSettingChange('linkedQuizId', '');
          onSettingChange('linkedActivity', '');
        }} disabled={!groupOptions.filter(Boolean).length} helper={!groupOptions.filter(Boolean).length ? 'No groups for this cohort.' : undefined} />
        <SelectInput label="Module" value={selectedModule} options={moduleOptions} onChange={value => {
          onSettingChange('quizModule', value);
          onSettingChange('quizWeekNumber', '');
          onSettingChange('quizWeekId', '');
          onSettingChange('linkedQuizId', '');
          onSettingChange('linkedActivity', '');
        }} disabled={!moduleOptions.filter(Boolean).length} helper={!moduleOptions.filter(Boolean).length ? 'No modules for this group.' : undefined} />
        <SelectInput
          label="Week"
          value={selectedWeekNumber}
          options={weekOptions.map(option => option.value)}
          labels={Object.fromEntries(weekOptions.map(option => [option.value, option.label]))}
          onChange={value => {
            const nextWeek = weekOptions.find(option => option.value === value)?.week;
            onSettingChange('quizWeekNumber', value);
            onSettingChange('quizWeekId', nextWeek ? Array.from(quizWeekIdCandidates(selectedModuleItem, nextWeek, selectedProgramme))[0] || '' : '');
            onSettingChange('linkedQuizId', '');
            onSettingChange('linkedActivity', '');
          }}
          disabled={!weekOptions.length}
        />
        <SelectInput
          label={loading ? 'Loading quizzes...' : 'Quiz'}
          value={selectedQuizValue}
          options={['', ...quizOptions.map(quiz => String(quiz.id))]}
          labels={{ '': quizOptions.length ? 'Choose quiz' : 'No quizzes available', ...Object.fromEntries(quizOptions.map(quiz => [String(quiz.id), quiz.title])) }}
          onChange={applyQuiz}
          disabled={loading || !quizOptions.length}
          helper={!loading && !quizOptions.length ? 'No quiz matches this delivery path.' : undefined}
        />
      </div>
      {selectedQuiz ? (
        <div className="grid grid-cols-2 gap-3 rounded-xl border border-background-200 bg-background-50 p-3 sm:grid-cols-4">
          <MiniMetric label="Questions" value={String(selectedQuiz.questions || 0)} />
          <MiniMetric label="Pass mark" value={`${selectedQuiz.passingGrade || 0}%`} />
          <MiniMetric label="Duration" value={`${selectedQuiz.duration || 0} ${selectedQuiz.timeUnit || 'mins'}`} />
          <MiniMetric label="Status" value={selectedQuiz.status || 'draft'} />
        </div>
      ) : (
        <div className="rounded-xl border border-dashed border-background-300 bg-background-50 px-3 py-4 text-center text-[12px] font-semibold text-foreground-500">
          {loading ? <LoadingSkeleton label="Loading LMS quizzes..." variant="text" /> : 'No quiz selected. Choose any available LMS quiz from the list above.'}
        </div>
      )}
      <div className="rounded-xl border border-background-200 bg-background-50">
        <button
          type="button"
          onClick={() => setTechnicalOpen(open => !open)}
          className="flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-[11px] font-bold text-foreground-600 transition-smooth hover:bg-background-100/70"
        >
          <span className="inline-flex items-center gap-2">
            <AppIcon className="ri-code-s-slash-line text-primary-600"></AppIcon>
            Technical link details
          </span>
          <AppIcon className={`ri-arrow-down-s-line text-base transition-transform ${technicalOpen ? 'rotate-180' : ''}`}></AppIcon>
        </button>
        {technicalOpen && (
          <div className="border-t border-background-200 p-3">
            <ReadOnlyInput label="Resolved quiz week id" value={resolvedQuizWeekId} />
          </div>
        )}
      </div>
    </div>
  );
}

function uniqueTextOptions(values: Array<unknown>) {
  const seen = new Set<string>();
  const options = values
    .map(value => String(value || '').trim())
    .filter(Boolean)
    .filter(value => {
      const key = normaliseQuizText(value);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  return options.length ? options : [''];
}

function optionOrFirst(value: string, options: string[]) {
  const requested = String(value || '').trim();
  if (requested && options.some(option => matchesQuizText(option, requested))) {
    return options.find(option => matchesQuizText(option, requested)) || requested;
  }
  return options.find(Boolean) || '';
}

function uniqueWeekOptions(options: Array<{ value: string; label: string; week: ModuleWeek }>) {
  const seen = new Set<string>();
  return options.filter(option => {
    const key = String(option.value || option.week.id || '').trim();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function uniqueQuizzes(quizzes: QuizPackageSummary[]) {
  const seen = new Set<string>();
  return quizzes.filter(quiz => {
    const key = String(quiz.id || '').trim();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function normaliseQuizText(value: unknown) {
  return String(value || '').trim().toLowerCase().replace(/\s+/g, ' ');
}

function normaliseQuizKey(value: unknown) {
  return normaliseQuizText(value).replace(/[^a-z0-9]+/g, '');
}

function matchesQuizText(left: unknown, right: unknown) {
  return normaliseQuizText(left) === normaliseQuizText(right);
}

function buildProgrammeAliasMap(programmes: CurriculumProgramme[], usages: ModuleDeliveryUsage[] = []) {
  const aliases = new Map<string, string>();
  programmes.forEach(programme => {
    const name = String(programme.name || programme.sourceId || programme.id || '').trim();
    if (!name) return;
    [programme.name, programme.id, programme.sourceId].forEach(value => {
      const key = normaliseQuizKey(value);
      if (key) aliases.set(key, name);
    });
  });
  usages.forEach(usage => {
    const name = String(usage.programme || usage.programmeId || '').trim();
    if (!name) return;
    [usage.programme, usage.programmeId].forEach(value => {
      const key = normaliseQuizKey(value);
      if (key && !aliases.has(key)) aliases.set(key, name);
    });
  });
  return aliases;
}

function canonicalProgrammeName(value: unknown, aliases: Map<string, string>) {
  const key = normaliseQuizKey(value);
  return key && aliases.has(key) ? aliases.get(key) || String(value || '') : String(value || '');
}

function programmeMatchKeys(programmeName: string, aliases: Map<string, string>) {
  const canonicalName = canonicalProgrammeName(programmeName, aliases);
  const keys = new Set<string>();
  const canonicalKey = normaliseQuizKey(canonicalName);
  if (canonicalKey) keys.add(canonicalKey);
  aliases.forEach((name, aliasKey) => {
    if (matchesQuizText(name, canonicalName)) keys.add(aliasKey);
  });
  return keys;
}

function matchesProgrammeUsage(usage: ModuleDeliveryUsage, programmeKeys: Set<string>) {
  if (!programmeKeys.size) return true;
  return programmeKeys.has(normaliseQuizKey(usage.programme)) || programmeKeys.has(normaliseQuizKey(usage.programmeId));
}

function matchesPathValue(label: unknown, id: unknown, selected: unknown) {
  const selectedText = String(selected || '').trim();
  if (!selectedText) return true;
  return matchesQuizText(label, selectedText)
    || normaliseQuizKey(label) === normaliseQuizKey(selectedText)
    || normaliseQuizKey(id) === normaliseQuizKey(selectedText);
}

function quizWeekIdCandidates(module: ModuleCatalogueItem, week: ModuleWeek, selectedProgramme: string) {
  const candidates = new Set<string>();
  const weekNumber = Number(week.weekNumber || String(week.title || '').match(/\d+/)?.[0] || 0);
  const programmeId = String(module.programmeId || module.sourceModule?.programmeId || '').trim();
  [week.id, String(week.weekNumber || ''), week.title].forEach(value => {
    const text = String(value || '').trim();
    if (text) candidates.add(text);
  });
  if (programmeId && weekNumber) candidates.add(`week-training-module-${programmeId}-${weekNumber}`);
  if (selectedProgramme && weekNumber) candidates.add(`week-training-module-${selectedProgramme}-${weekNumber}`);
  return candidates;
}

function moduleDeliveryUsageFallback(module: ModuleCatalogueItem): ModuleDeliveryUsage {
  const cohort = cleanModuleMeta(module.cohort || module.sourceModule?.cohort);
  const group = cleanModuleMeta(module.group || module.sourceModule?.group);
  return {
    id: [
      'module',
      module.programmeName,
      module.catalogueId,
      cohort,
      group,
    ].filter(Boolean).join('::'),
    moduleId: String(module.sourceModule?.id || module.id || ''),
    deliveryModuleId: (module.sourceModule ? moduleIdentity(module.sourceModule) : '') || String(module.catalogueId || module.id || ''),
    sourceId: String(module.sourceModule?.sourceId || module.sourceId || ''),
    catalogueId: String(module.catalogueId || ''),
    structureId: moduleStructureIdentifier(module),
    programmeId: String(module.programmeId || module.sourceModule?.programmeId || ''),
    programme: module.programmeName || module.sourceModule?.programme || 'Unassigned programme',
    moduleTitle: module.title || module.sourceModule?.name || 'Untitled module',
    cohortId: String(module.sourceModule?.cohortId || module.cohortId || ''),
    cohort,
    groupId: String(module.sourceModule?.groupId || module.groupId || ''),
    group,
    tutor: tutorDisplayName(module.tutor || module.sourceModule?.tutor),
    deliveryStatus: deliveryStatusText(module.deliveryStatus || module.sourceModule?.deliveryStatus).replace(/^Delivery: /, ''),
    startDate: module.startDate || module.sourceModule?.startDate,
    endDate: module.endDate || module.sourceModule?.endDate,
    sessions: module.sourceModule?.sessionsNumber || module.sourceModule?.weeks || module.sessionsNumber || module.weeks || 0,
    weekDays: String(module.deliveryMetadata?.weekDays || module.sourceModule?.weekDays || ''),
    startTime: String(module.deliveryMetadata?.startTime || module.sourceModule?.startTime || ''),
    endTime: String(module.deliveryMetadata?.endTime || module.sourceModule?.endTime || ''),
  };
}

function findModuleForDeliveryPath(
  modules: ModuleBuilderListItem[],
  path: Pick<ModuleDeliveryUsage, 'programme' | 'cohort' | 'group' | 'moduleTitle'>,
) {
  return modules.find(item => {
    const usages = item.deliveryUsages?.length ? item.deliveryUsages : [moduleDeliveryUsageFallback(item)];
    return usages.some(usage => (
      matchesQuizText(usage.programme, path.programme)
      && (!path.cohort || matchesQuizText(usage.cohort, path.cohort))
      && (!path.group || matchesQuizText(usage.group, path.group))
      && matchesQuizText(usage.moduleTitle, path.moduleTitle)
    ));
  }) || null;
}


function ApprenticeshipSettings({ module, week, component, ksbSourceLabels, ksbPrompt, ksbProfileCount, onExportKsb, onImportKsb, onAddKsb, onRemoveKsb, onUpdateKsbWeight, onUpdateKsbWeightClass }: {
  module: ModuleCatalogueItem;
  week: ModuleWeek | null;
  component: ModuleComponent | null;
  ksbSourceLabels: Record<string, string>;
  /** The comprehensive ChatGPT mapping prompt, pinned to the module's KSB profile. */
  ksbPrompt: string;
  /** How many KSBs the module's source offers — 0 warns the prompt has no profile. */
  ksbProfileCount: number;
  onExportKsb: () => void;
  onImportKsb: () => void;
  onAddKsb: (target: KsbTarget) => void;
  onRemoveKsb: (target: KsbTarget, mappingId: string) => void;
  onUpdateKsbWeight: (target: KsbTarget, mappingId: string, weight: number) => void;
  onUpdateKsbWeightClass: (target: KsbTarget, mappingId: string, weightClass: KsbWeightClass) => void;
}) {
  const ksbExcelPanel = <KsbExcelPanel prompt={ksbPrompt} profileCount={ksbProfileCount} onExport={onExportKsb} onImport={onImportKsb} />;
  if (!week) {
    return (
      <aside className="rounded-2xl border border-foreground-200/70 bg-background-50 p-4 shadow-sm xl:sticky xl:top-4">
        <p className="text-[10px] font-bold uppercase tracking-wide text-foreground-400">Readiness</p>
        <h3 className="mt-1 text-sm font-heading font-bold text-foreground-950">No week selected</h3>
        <EmptyState text="Select a week or component." />
        <div className="mt-4">{ksbExcelPanel}</div>
      </aside>
    );
  }

  if (!component) {
    const totalOtjh = weekExpectedOtjhTotal(week);
    const totalPoints = week.components.reduce((total, item) => total + Number(item.points || 0), 0);
    const mappedKsbs = uniqueMappings([...week.ksbMappings, ...week.components.flatMap(item => item.ksbMappings)]);
    const weekWeightSummary = ksbWeightSummary(mappedKsbs);
    const readinessItems = [
      { label: 'Components', ready: week.components.length > 0, value: week.components.length ? `${week.components.length} added` : 'Missing' },
      { label: 'OTJH', ready: totalOtjh > 0, value: totalOtjh > 0 ? `${totalOtjh.toFixed(1)} h` : 'Missing' },
      { label: 'KSBs', ready: mappedKsbs.length > 0, value: mappedKsbs.length ? `${mappedKsbs.length} mapped` : 'Needs mapping' },
    ];
    const readyCount = readinessItems.filter(item => item.ready).length;
    const readyPercent = Math.round((readyCount / readinessItems.length) * 100);
    return (
      <aside className="overflow-hidden rounded-2xl border border-foreground-200/70 bg-background-50 shadow-sm xl:sticky xl:top-4">
        <div className="border-b border-background-200 bg-background-50 p-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="text-[10px] font-bold uppercase tracking-wide text-foreground-400">Week readiness</p>
              <h3 onMouseEnter={showFullTextWhenTruncated} className="mt-1 truncate text-sm font-heading font-bold text-foreground-950">{week.title || `Week ${week.weekNumber}`}</h3>
            </div>
            <span className={`rounded-full px-2.5 py-1 text-[10px] font-bold ${readyPercent === 100 ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'}`}>
              {readyPercent}%
            </span>
          </div>
        </div>
        <div className="space-y-4 p-4">
          <div className="space-y-2">
            {readinessItems.map(item => (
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
            <MiniMetric label="Points" value={totalPoints.toString()} />
            <MiniMetric label="Quality" value={`${module.qualityScore}%`} />
          </div>
          <KsbWeightSummary summary={weekWeightSummary} />
          <WeekKsbCodeSection mappings={mappedKsbs} sourceLabels={ksbSourceLabels} />
          {ksbExcelPanel}
        </div>
      </aside>
    );
  }

  const inheritedWeekMappings = uniqueMappings(week.ksbMappings).filter(weekMapping => (
    !component.ksbMappings.some(componentMapping => String(componentMapping.code || '').trim().toUpperCase() === String(weekMapping.code || '').trim().toUpperCase())
  ));
  const effectiveComponentMappings = uniqueMappings([...component.ksbMappings, ...inheritedWeekMappings]);
  const componentChecks = [
    { label: 'Content', ready: component.description.trim().length > 0 },
    { label: 'OTJH', ready: Number(component.expectedOtjh || 0) > 0 },
    { label: 'Points', ready: Number(component.points || 0) > 0 },
    { label: 'KSBs', ready: effectiveComponentMappings.length > 0 },
  ];
  const componentReadyCount = componentChecks.filter(item => item.ready).length;
  const componentReadyPercent = Math.round((componentReadyCount / componentChecks.length) * 100);
  const componentWeightSummary = ksbWeightSummary(effectiveComponentMappings);

  return (
    <aside className="overflow-hidden rounded-2xl border border-foreground-200/70 bg-background-50 shadow-sm xl:sticky xl:top-4">
      <div className="border-b border-background-200 bg-background-50 p-4">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-[10px] font-bold uppercase tracking-wide text-foreground-400">Component readiness</p>
            <h3 onMouseEnter={showFullTextWhenTruncated} className="mt-1 truncate text-sm font-heading font-bold text-foreground-950">{componentSessionTitle(component, week, readableComponentTitle(component.title) || 'Selected component')}</h3>
          </div>
          <span className={`rounded-full px-2.5 py-1 text-[10px] font-bold ${componentReadyPercent === 100 ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'}`}>
            {componentReadyPercent}%
          </span>
        </div>
      </div>
      <div className="space-y-4 p-4">
        <div className="grid grid-cols-2 gap-1.5">
          {componentChecks.map(item => (
            <div key={item.label} className={`rounded-lg border px-2 py-2 ${item.ready ? 'border-emerald-100 bg-emerald-50 text-emerald-700' : 'border-amber-100 bg-amber-50 text-amber-700'}`}>
              <div className="flex items-center gap-1.5 text-[10px] font-bold">
                <AppIcon className={item.ready ? 'ri-check-line' : 'ri-error-warning-line'}></AppIcon>
                {item.label}
              </div>
            </div>
          ))}
        </div>
        <div className="grid grid-cols-2 gap-2">
          <MiniMetric label="OTJH" value={Number(component.expectedOtjh || 0).toFixed(1)} />
          <MiniMetric label="Points" value={String(component.points || 0)} />
        </div>
        <KsbWeightSummary summary={componentWeightSummary} />
        <button onClick={() => onAddKsb({ scope: 'component', weekId: week.id, componentId: component.id })} className="inline-flex h-8 w-full items-center justify-center gap-1 rounded-md bg-primary-500 px-3 text-[11px] font-semibold text-white transition-smooth hover:bg-primary-600">
          <AppIcon className="ri-add-line"></AppIcon>
          Add KSBs
        </button>
        {!!inheritedWeekMappings.length && <KsbCards title="Inherited week KSBs" mappings={inheritedWeekMappings} sourceLabels={ksbSourceLabels} />}
        <KsbCards
          title={inheritedWeekMappings.length ? 'Component KSBs' : 'KSBs'}
          mappings={component.ksbMappings}
          sourceLabels={ksbSourceLabels}
          onRemove={mappingId => onRemoveKsb({ scope: 'component', weekId: week.id, componentId: component.id }, mappingId)}
          onWeightChange={(mappingId, weight) => onUpdateKsbWeight({ scope: 'component', weekId: week.id, componentId: component.id }, mappingId, weight)}
          onWeightClassChange={(mappingId, weightClass) => onUpdateKsbWeightClass({ scope: 'component', weekId: week.id, componentId: component.id }, mappingId, weightClass)}
        />
        {ksbExcelPanel}
      </div>
    </aside>
  );
}

function ModuleSettingsModal({ module, ksbSourceLabels, saving, saved, onClose, onSave, onChange, onCompletionChange, onAdvancedChange, onAddKsb, onRemoveKsb, onUpdateKsbWeight, onUpdateKsbWeightClass }: {
  module: ModuleCatalogueItem;
  ksbSourceLabels: Record<string, string>;
  saving: boolean;
  saved: boolean;
  onClose: () => void;
  onSave: () => void;
  onChange: (updates: Partial<ModuleCatalogueItem>) => void;
  onCompletionChange: (updates: Partial<CompletionCriteria>) => void;
  onAdvancedChange: (updates: Partial<AdvancedModuleDetails>) => void;
  onAddKsb: () => void;
  onRemoveKsb: (mappingId: string) => void;
  onUpdateKsbWeight: (mappingId: string, weight: number) => void;
  onUpdateKsbWeightClass: (mappingId: string, weightClass: KsbWeightClass) => void;
}) {
  const checklist = calculateQualityChecklist(module);
  const moduleWeightSummary = ksbWeightSummary(module.moduleKsbMappings);
  const saveButtonIcon = saving ? 'ri-loader-4-line animate-spin' : saved ? 'ri-check-line' : 'ri-save-3-line';
  const saveButtonLabel = saving ? 'Saving...' : saved ? 'Saved' : 'Save changes';
  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center bg-black/45 backdrop-blur-sm p-4" onClick={saving ? undefined : onClose}>
      <div className="flex w-full max-w-6xl max-h-[92vh] flex-col overflow-hidden rounded-2xl bg-background-50 shadow-2xl" onClick={event => event.stopPropagation()}>
        <div className="shrink-0 px-5 py-4 bg-primary-950 text-white flex items-center justify-between">
          <div>
            <h3 className="text-sm font-heading font-bold text-white">Module settings</h3>
            <p className="mt-1 text-[12px] text-white/70">{module.catalogueId} - {module.qualityScore}% quality</p>
          </div>
          <button onClick={onClose} disabled={saving} className="w-8 h-8 rounded-lg bg-white/10 flex items-center justify-center hover:bg-white/20 disabled:opacity-50"><AppIcon className="ri-close-line"></AppIcon></button>
        </div>
        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          <SettingsSection title="Basic details">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <TextInput editField="title" label="Module title" value={module.title} onChange={value => onChange({ title: value })} />
              <SelectInput editField="status" label="Status" value={module.status} options={['draft', 'review', 'published']} onChange={value => onChange({ status: value })} />
              <NumberInput label="Weeks" value={module.weeks} min={1} step={1} onChange={value => resizeWeeks(module, value, onChange)} />
              <NumberInput label="Total OTJH hours" value={module.declaredTotalOtjh ?? module.totalOtjh} min={0} step={0.25} onChange={value => onChange({ declaredTotalOtjh: value })} />
            </div>
            <TextArea editField="description" label="Short description" value={module.description} onChange={value => onChange({ description: value })} rows={3} />
          </SettingsSection>

          <SettingsSection title="KSBs targeted by this module">
            <KsbWeightSummary summary={moduleWeightSummary} />
            <button onClick={onAddKsb} className="inline-flex h-8 items-center justify-center gap-1 rounded-md bg-primary-500 px-3 text-[11px] font-semibold text-white transition-smooth hover:bg-primary-600">
              <AppIcon className="ri-add-line"></AppIcon>
              Add KSBs
            </button>
            <KsbCards title="KSBs" mappings={module.moduleKsbMappings} sourceLabels={ksbSourceLabels} onRemove={onRemoveKsb} onWeightChange={onUpdateKsbWeight} onWeightClassChange={onUpdateKsbWeightClass} />
          </SettingsSection>

          <SettingsSection title="Compliance/context fields">
            <TextArea editField="background" label="Background" value={module.background} onChange={value => onChange({ background: value })} rows={3} />
            <TextArea editField="epaRequirements" label="EPA Requirements Covered" value={module.epaRequirements.join('\n')} onChange={value => onChange({ epaRequirements: lines(value) })} rows={4} />
            <TextArea editField="qualificationOutcomes" label="Professional Qualification Outcomes" value={module.qualificationOutcomes.join('\n')} onChange={value => onChange({ qualificationOutcomes: lines(value) })} rows={4} />
          </SettingsSection>

          <SettingsSection title="Completion criteria">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
              <Checkbox label="Quizzes completed" checked={module.completionCriteria.quizzesCompletedRequired} onChange={value => onCompletionChange({ quizzesCompletedRequired: value })} />
              <Checkbox label="Checkpoints completed" checked={module.completionCriteria.checkpointsCompletedRequired} onChange={value => onCompletionChange({ checkpointsCompletedRequired: value })} />
              <Checkbox label="Accepted average score on quizzes and checkpoints" checked={module.completionCriteria.averageScoreRequiredEnabled} onChange={value => onCompletionChange({ averageScoreRequiredEnabled: value })} />
              <NumberInput label="Average score percentage" value={module.completionCriteria.averageScoreRequired} min={0} max={100} step={1} onChange={value => onCompletionChange({ averageScoreRequired: value })} />
              <Checkbox label="Accepted total score across quizzes and checkpoints" checked={module.completionCriteria.totalScoreRequiredEnabled} onChange={value => onCompletionChange({ totalScoreRequiredEnabled: value })} />
              <NumberInput label="Total score points" value={module.completionCriteria.totalScoreRequired} min={0} step={1} onChange={value => onCompletionChange({ totalScoreRequired: value })} />
            </div>
            <TextArea label="Additional notes" value={module.completionCriteria.additionalNotes} onChange={value => onCompletionChange({ additionalNotes: value })} rows={3} />
          </SettingsSection>

          <SettingsSection title="Advanced module details">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <TextArea label="Intent" value={module.advancedDetails.intent} onChange={value => onAdvancedChange({ intent: value })} rows={3} />
              <TextArea label="Learner benefit" value={module.advancedDetails.learnerBenefit} onChange={value => onAdvancedChange({ learnerBenefit: value })} rows={3} />
              <TextArea label="Employer benefit" value={module.advancedDetails.employerBenefit} onChange={value => onAdvancedChange({ employerBenefit: value })} rows={3} />
              <TextArea label="Sequence purpose" value={module.advancedDetails.sequencePurpose} onChange={value => onAdvancedChange({ sequencePurpose: value })} rows={3} />
            </div>
          </SettingsSection>

          <SettingsSection title="Quality check">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
              {checklist.map(item => (
                <div key={item.label} className={`rounded-xl border px-3 py-2 flex items-center gap-2 ${item.passed ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-red-200 bg-red-50 text-red-700'}`}>
                  <AppIcon className={item.passed ? 'ri-checkbox-circle-line' : 'ri-error-warning-line'}></AppIcon>
                  <span className="text-[12px] font-semibold">{item.label}</span>
                </div>
              ))}
            </div>
          </SettingsSection>
        </div>
        <div className="shrink-0 border-t border-background-200 bg-background-50 px-5 py-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-[12px] text-foreground-500">Changes here update the draft. Use Save changes to persist them.</p>
            <div className="flex items-center justify-end gap-2">
              <button type="button" onClick={onClose} disabled={saving} className="rounded-lg border border-background-200 bg-background-50 px-4 py-2 text-[12px] font-semibold text-foreground-700 transition-smooth hover:bg-background-100 disabled:opacity-60">
                Close
              </button>
              <button type="button" onClick={onSave} disabled={saving} className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-4 py-2 text-[12px] font-semibold text-white transition-smooth disabled:opacity-70 ${saved ? 'bg-emerald-500 hover:bg-emerald-600' : 'bg-primary-500 hover:bg-primary-600'}`}>
                <AppIcon className={saveButtonIcon}></AppIcon>{saveButtonLabel}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

function SessionKsbMappingModal({ module, sourceLabels, onClose }: {
  module: ModuleCatalogueItem;
  sourceLabels: Record<string, string>;
  onClose: () => void;
}) {
  const components = module.weekStructure.flatMap(week => week.components.map(component => ({ week, component })));
  const moduleMappings = uniqueMappings([
    ...module.moduleKsbMappings,
    ...module.weekStructure.flatMap(week => week.ksbMappings),
    ...components.flatMap(item => item.component.ksbMappings),
  ]);
  const uniqueMappedCount = moduleMappings.length;
  const occurrenceCount = module.moduleKsbMappings.length
    + module.weekStructure.reduce((total, week) => total + week.ksbMappings.length, 0)
    + components.reduce((total, item) => total + item.component.ksbMappings.length, 0);

  return (
    <div className="fixed inset-0 z-[75] flex items-center justify-center bg-black/45 p-4 backdrop-blur-sm" onClick={onClose}>
      <div className="flex max-h-[88vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl bg-background-50 shadow-2xl" onClick={event => event.stopPropagation()}>
        <div className="flex flex-col gap-3 bg-primary-950 px-5 py-4 text-white lg:flex-row lg:items-center lg:justify-between">
          <div className="min-w-0">
            <p className="text-[10px] font-bold uppercase tracking-wide text-white/60">KSB Trace</p>
            <h3 className="mt-0.5 text-base font-heading font-bold text-white">Review Module KSBs</h3>
            <p className="mt-1 line-clamp-1 text-[12px] font-semibold text-white/70">{module.title}</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <MetricPill label="Components" value={String(components.length)} />
            <MetricPill label="KSB codes" value={String(uniqueMappedCount)} />
            <MetricPill label="Mappings" value={String(occurrenceCount)} />
            <button onClick={onClose} className="ml-1 flex h-8 w-8 items-center justify-center rounded-lg bg-white/10 text-white transition-smooth hover:bg-white/20">
              <AppIcon className="ri-close-line"></AppIcon>
            </button>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-5">
          {moduleMappings.length ? (
            <div className="space-y-4">
              {!!module.moduleKsbMappings.length && (
                <ReviewKsbBand title="Module-level KSBs" mappings={uniqueMappings(module.moduleKsbMappings)} sourceLabels={sourceLabels} />
              )}
              {module.weekStructure.map(week => (
                <ReviewKsbWeekSection key={week.id} week={week} sourceLabels={sourceLabels} />
              ))}
            </div>
          ) : (
            <EmptyState text="No KSBs are mapped to this module yet." />
          )}
        </div>

        <div className="flex flex-col gap-3 border-t border-background-200 bg-background-50 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-[11px] font-semibold text-foreground-500">
            Read-only review of module, week, and component KSB coverage.
          </p>
          <div className="flex flex-wrap items-center justify-end gap-2">
            <button type="button" onClick={onClose} className="rounded-lg border border-background-200 bg-background-50 px-4 py-2 text-[12px] font-semibold text-foreground-700 transition-smooth hover:bg-background-100">
              Done
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function MetricPill({ label, value }: { label: string; value: string }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-white/10 px-2.5 py-1 text-[10px] font-bold text-white">
      <span className="text-white/60">{label}</span>
      <span>{value}</span>
    </span>
  );
}

function ReviewKsbWeekSection({ week, sourceLabels }: { week: ModuleWeek; sourceLabels: Record<string, string> }) {
  const componentMappings = week.components.flatMap(component => component.ksbMappings);
  const weekMappedKsbs = uniqueMappings([...week.ksbMappings, ...componentMappings]);
  return (
    <section className="overflow-hidden rounded-2xl border border-background-200 bg-background-50">
      <div className="flex flex-col gap-2 border-b border-background-200 bg-background-100/70 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="text-[10px] font-bold uppercase text-primary-600">Week {week.weekNumber}</p>
          <h4 className="text-sm font-heading font-bold text-foreground-950">{week.title || `Week ${week.weekNumber}`}</h4>
        </div>
        <div className="flex flex-wrap gap-2">
          <span className="rounded-full bg-background-50 px-2.5 py-1 text-[10px] font-bold text-foreground-500">{week.components.length} components</span>
          <span className="rounded-full bg-background-50 px-2.5 py-1 text-[10px] font-bold text-foreground-500">{weekMappedKsbs.length} KSBs</span>
        </div>
      </div>
      <div className="space-y-3 p-4">
        {!!week.ksbMappings.length && (
          <ReviewKsbBand title="Week-level KSBs" mappings={uniqueMappings(week.ksbMappings)} sourceLabels={sourceLabels} />
        )}
        {week.components.map(component => (
          <ReviewKsbComponentRow key={component.id} week={week} component={component} sourceLabels={sourceLabels} />
        ))}
        {!week.ksbMappings.length && !week.components.length && (
          <EmptyState text="No KSBs or components in this week yet." />
        )}
      </div>
    </section>
  );
}

function ReviewKsbComponentRow({ week, component, sourceLabels }: { week: ModuleWeek; component: ModuleComponent; sourceLabels: Record<string, string> }) {
  const meta = componentTypes.find(item => item.type === component.type);
  const tone = componentToneClasses(meta?.tone);
  const mappings = uniqueMappings(component.ksbMappings);
  return (
    <article className="rounded-xl border border-background-200 bg-background-100/35 p-3">
      <div className="mb-3 flex flex-col gap-2 lg:flex-row lg:items-start lg:justify-between">
        <div className="flex min-w-0 items-start gap-2.5">
          <span className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${tone.soft} ${tone.text}`}>
            <AppIcon className={`${meta?.icon || 'ri-file-line'} text-sm`}></AppIcon>
          </span>
          <div className="min-w-0">
            <p className="truncate text-[12px] font-bold text-foreground-950">{componentSessionTitle(component, week, readableComponentTitle(component.title))}</p>
            <p className="mt-0.5 text-[10px] font-semibold text-foreground-400">Week {week.weekNumber} - {meta?.label || component.type}</p>
          </div>
        </div>
        <span className="w-fit rounded-full bg-background-50 px-2 py-0.5 text-[10px] font-bold text-foreground-500">{mappings.length} KSB{mappings.length === 1 ? '' : 's'}</span>
      </div>
      {mappings.length ? (
        <div className="grid gap-2 lg:grid-cols-3">
          {(['knowledge', 'skill', 'behaviour'] as const).map(kind => (
            <ReviewKsbKindColumn
              key={kind}
              kind={kind}
              mappings={mappings.filter(mapping => sessionKsbKind(mapping.code) === kind)}
              sourceLabels={sourceLabels}
            />
          ))}
        </div>
      ) : (
        <p className="rounded-lg border border-dashed border-background-300 bg-background-50 px-3 py-4 text-center text-[11px] font-semibold text-foreground-400">No KSBs mapped to this component.</p>
      )}
    </article>
  );
}

function ReviewKsbBand({ title, mappings, sourceLabels }: { title: string; mappings: KsbMapping[]; sourceLabels: Record<string, string> }) {
  return (
    <div className="rounded-xl border border-primary-100 bg-primary-50/50 p-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <p className="text-[10px] font-bold uppercase text-primary-700">{title}</p>
        <span className="rounded-full bg-white/70 px-2 py-0.5 text-[9px] font-bold text-primary-700">{mappings.length}</span>
      </div>
      <div className="grid gap-2 lg:grid-cols-3">
        {(['knowledge', 'skill', 'behaviour'] as const).map(kind => (
          <ReviewKsbKindColumn
            key={kind}
            kind={kind}
            mappings={mappings.filter(mapping => sessionKsbKind(mapping.code) === kind)}
            sourceLabels={sourceLabels}
          />
        ))}
      </div>
    </div>
  );
}

function ReviewKsbKindColumn({ kind, mappings, sourceLabels }: {
  kind: 'knowledge' | 'skill' | 'behaviour';
  mappings: KsbMapping[];
  sourceLabels: Record<string, string>;
}) {
  const labels = {
    knowledge: 'Knowledge',
    skill: 'Skills',
    behaviour: 'Behaviours',
  };
  return (
    <div className="min-w-0 rounded-lg border border-background-200 bg-background-50 p-2">
      <div className="mb-2 flex items-center justify-between gap-2">
        <p className="text-[9px] font-bold uppercase text-foreground-400">{labels[kind]}</p>
        <span className="rounded-full bg-background-100 px-1.5 py-0.5 text-[9px] font-bold text-foreground-500">{mappings.length}</span>
      </div>
      <div className="space-y-1.5">
        {mappings.map(mapping => <ReviewKsbChip key={mapping.id} mapping={mapping} sourceLabels={sourceLabels} />)}
        {!mappings.length && <p className="text-[10px] font-semibold text-foreground-300">None</p>}
      </div>
    </div>
  );
}

function ReviewKsbChip({ mapping, sourceLabels }: { mapping: KsbMapping; sourceLabels: Record<string, string> }) {
  const sourceLabel = ksbSourceLabel(mapping, sourceLabels);
  const classification = normaliseKsbMappingType(mapping.classification || mapping.type);
  const weightClass = normaliseKsbWeightClass(mapping.weightClass || mapping.weight_class, classification);
  return (
    <div title={mapping.description || mapping.code} className={`rounded-md border px-2 py-1.5 ${ksbCodeChipClass(mapping.code)}`}>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-[10px] font-extrabold text-foreground-950">{mapping.code}</span>
        <span className="rounded bg-white/70 px-1 py-0.5 text-[8px] font-bold">{ksbWeightClassLabel(weightClass)}</span>
        <span className="rounded bg-white/70 px-1 py-0.5 text-[8px] font-bold">{clampKsbWeight(mapping.weight)}%</span>
      </div>
      {mapping.description && <p className="mt-1 line-clamp-2 text-[10px] font-semibold leading-relaxed text-foreground-700">{mapping.description}</p>}
      {sourceLabel && <p className="mt-1 truncate text-[9px] font-bold text-foreground-400">{sourceLabel}</p>}
    </div>
  );
}

function SessionKsbSummaryColumn({ kind, mappings, module, sourceLabels }: {
  kind: 'knowledge' | 'skill' | 'behaviour';
  mappings: KsbMapping[];
  module: ModuleCatalogueItem;
  sourceLabels: Record<string, string>;
}) {
  const labels = {
    knowledge: 'Knowledge',
    skill: 'Skills',
    behaviour: 'Behaviours',
  };
  return (
    <section className="min-w-0 rounded-2xl border border-background-200 bg-background-100/35 p-3">
      <div className="mb-3 flex items-center justify-between gap-2">
        <p className="text-[11px] font-bold uppercase text-foreground-600">{labels[kind]}</p>
        <span className="rounded-full bg-background-50 px-2 py-0.5 text-[10px] font-bold text-foreground-600">{mappings.length}</span>
      </div>
      <div className="space-y-2">
        {mappings.map(mapping => (
          <SessionKsbReadableCard key={mapping.id} mapping={mapping} module={module} />
        ))}
        {!mappings.length && <p className="rounded-xl border border-dashed border-background-300 bg-background-50 px-3 py-6 text-center text-[11px] font-semibold text-foreground-400">None mapped.</p>}
      </div>
    </section>
  );
}

function SessionKsbReadableCard({ mapping, module }: { mapping: KsbMapping; module: ModuleCatalogueItem }) {
  const classification = normaliseKsbMappingType(mapping.classification || mapping.type);
  const weightClass = normaliseKsbWeightClass(mapping.weightClass || mapping.weight_class, classification);
  const placements = ksbMappingPlacements(module, mapping);
  return (
    <article
      title={mapping.description || mapping.code}
      className={`rounded-xl border p-3 ${ksbCodeChipClass(mapping.code)}`}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-[12px] font-extrabold text-foreground-950">{mapping.code}</span>
        <span className="rounded bg-white/70 px-1.5 py-0.5 text-[9px] font-bold">{ksbWeightClassLabel(weightClass)}</span>
        <span className="rounded bg-white/70 px-1.5 py-0.5 text-[9px] font-bold">{clampKsbWeight(mapping.weight)}%</span>
      </div>
      {mapping.description && <p className="mt-2 text-[11px] font-semibold leading-relaxed text-foreground-700">{mapping.description}</p>}
      <div className="mt-2 flex flex-wrap gap-1">
        {placements.slice(0, 4).map(placement => (
          <span key={placement} className="rounded-full bg-white/70 px-2 py-0.5 text-[9px] font-bold text-foreground-600">{placement}</span>
        ))}
        {placements.length > 4 && <span className="rounded-full bg-white/70 px-2 py-0.5 text-[9px] font-bold text-foreground-500">+{placements.length - 4} more</span>}
      </div>
    </article>
  );
}

function ksbMappingPlacements(module: ModuleCatalogueItem, mapping: KsbMapping) {
  const code = String(mapping.code || '').trim().toUpperCase();
  const placements: string[] = [];
  if (module.moduleKsbMappings.some(item => String(item.code || '').trim().toUpperCase() === code)) {
    placements.push('Module level');
  }
  module.weekStructure.forEach(week => {
    if (week.ksbMappings.some(item => String(item.code || '').trim().toUpperCase() === code)) {
      placements.push(`Week ${week.weekNumber}`);
    }
    week.components.forEach(component => {
      if (!component.ksbMappings.some(item => String(item.code || '').trim().toUpperCase() === code)) return;
      const meta = componentTypes.find(item => item.type === component.type);
      placements.push(`Week ${week.weekNumber} - ${readableComponentTitle(component.title) || meta?.label || 'Component'}`);
    });
  });
  return [...new Set(placements)];
}

function SessionKsbMappingRow({ module, week, component, sourceLabels, onAddKsb, onRemoveKsb }: {
  module: ModuleCatalogueItem;
  week: ModuleWeek;
  component: ModuleComponent;
  sourceLabels: Record<string, string>;
  onAddKsb: () => void;
  onRemoveKsb: (mappingId: string) => void;
}) {
  const meta = componentTypes.find(item => item.type === component.type);
  const tone = componentToneClasses(meta?.tone);
  const groups = componentGroupLabels(module, component);
  return (
    <div className="grid gap-3 px-4 py-3 xl:grid-cols-[minmax(260px,0.95fr)_minmax(180px,0.55fr)_repeat(3,minmax(160px,1fr))_auto] xl:items-start">
      <div className="min-w-0">
        <div className="flex items-start gap-2.5">
          <span className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${tone.soft} ${tone.text}`}>
            <AppIcon className={`${meta?.icon || 'ri-file-line'} text-sm`}></AppIcon>
          </span>
          <div className="min-w-0">
            <p className="truncate text-[12px] font-bold text-foreground-950">{readableComponentTitle(component.title)}</p>
            <p className="mt-0.5 text-[10px] font-semibold text-foreground-400">Week {week.weekNumber} · {meta?.label || component.type}</p>
            <p className="mt-1 text-[10px] text-foreground-400">{component.ksbMappings.length} mapping{component.ksbMappings.length === 1 ? '' : 's'}</p>
          </div>
        </div>
      </div>
      <div>
        <p className="mb-1 text-[9px] font-bold uppercase text-foreground-400 xl:hidden">Groups</p>
        <div className="flex flex-wrap gap-1">
          {groups.map(group => (
            <span key={group} className="rounded-full border border-primary-100 bg-primary-50 px-2 py-0.5 text-[10px] font-bold text-primary-700">{group}</span>
          ))}
          {!groups.length && <span className="text-[10px] font-semibold text-foreground-300">No group selected</span>}
        </div>
      </div>
      {(['knowledge', 'skill', 'behaviour'] as const).map(kind => (
        <SessionKsbColumn
          key={kind}
          kind={kind}
          mappings={component.ksbMappings.filter(mapping => sessionKsbKind(mapping.code) === kind)}
          sourceLabels={sourceLabels}
          onRemove={onRemoveKsb}
        />
      ))}
      <div className="flex justify-start xl:justify-end">
        <button type="button" onClick={onAddKsb} className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg bg-primary-500 px-3 text-[11px] font-bold text-white transition-smooth hover:bg-primary-600">
          <AppIcon className="ri-add-line"></AppIcon>
          Add KSBs
        </button>
      </div>
    </div>
  );
}

function SessionKsbColumn({ kind, mappings, sourceLabels, onRemove }: {
  kind: 'knowledge' | 'skill' | 'behaviour';
  mappings: KsbMapping[];
  sourceLabels: Record<string, string>;
  onRemove: (mappingId: string) => void;
}) {
  const labels = {
    knowledge: 'Knowledge',
    skill: 'Skills',
    behaviour: 'Behaviours',
  };
  return (
    <div className="min-w-0 rounded-xl border border-background-200 bg-background-100/45 p-2">
      <div className="mb-2 flex items-center justify-between gap-2">
        <p className="text-[9px] font-bold uppercase text-foreground-400">{labels[kind]}</p>
        <span className="rounded-full bg-background-50 px-1.5 py-0.5 text-[9px] font-bold text-foreground-500">{mappings.length}</span>
      </div>
      <div className="flex flex-wrap gap-1">
        {mappings.map(mapping => (
          <SessionKsbChip key={mapping.id} mapping={mapping} sourceLabels={sourceLabels} onRemove={() => onRemove(mapping.id)} />
        ))}
        {!mappings.length && <span className="text-[10px] font-semibold text-foreground-300">None</span>}
      </div>
    </div>
  );
}

function SessionKsbChip({ mapping, sourceLabels, onRemove }: { mapping: KsbMapping; sourceLabels: Record<string, string>; onRemove: () => void }) {
  const sourceLabel = ksbSourceLabel(mapping, sourceLabels);
  const classification = normaliseKsbMappingType(mapping.classification || mapping.type);
  const weightClass = normaliseKsbWeightClass(mapping.weightClass || mapping.weight_class, classification);
  return (
    <span
      title={`${mapping.description || mapping.code} - ${sourceLabel}`}
      className={`inline-flex max-w-full items-center gap-1 rounded-md border px-2 py-1 text-[10px] font-bold ${ksbCodeChipClass(mapping.code)}`}
    >
      <span>{mapping.code}</span>
      <span className="rounded bg-white/70 px-1 text-[8px] font-semibold">{ksbWeightClassLabel(weightClass)}</span>
      <span className="rounded bg-white/70 px-1 text-[8px] font-semibold">{clampKsbWeight(mapping.weight)}%</span>
      <span className="max-w-[90px] truncate rounded bg-white/70 px-1 text-[8px] font-semibold">{sourceLabel}</span>
      <button type="button" onClick={onRemove} className="ml-0.5 flex h-4 w-4 items-center justify-center rounded text-red-500 transition-smooth hover:bg-red-50" aria-label={`Remove ${mapping.code}`}>
        <AppIcon className="ri-close-line text-[11px]"></AppIcon>
      </button>
    </span>
  );
}

function sessionKsbKind(code: string): 'knowledge' | 'skill' | 'behaviour' {
  const prefix = String(code || '').trim().toUpperCase().slice(0, 1);
  if (prefix === 'S') return 'skill';
  if (prefix === 'B') return 'behaviour';
  return 'knowledge';
}

function componentGroupLabels(module: ModuleCatalogueItem, component: ModuleComponent) {
  const settings = component.settings || {};
  const names = Array.isArray(settings.selectedGroupNames) ? settings.selectedGroupNames : [];
  const keys = Array.isArray(settings.selectedGroupKeys) ? settings.selectedGroupKeys : [];
  const fallback = [module.group, module.groupId].filter(Boolean);
  const labels = [...names, ...(names.length ? [] : keys), ...(names.length || keys.length ? [] : fallback)]
    .map(value => String(value || '').trim())
    .filter(Boolean);
  return [...new Set(labels)];
}

function KsbSelectorModal({ standards, standardsLoading, ksbSets, ksbSetsLoading, initialSourceId, lockedSourceId, onClose, onAddMany }: {
  standards: CurriculumStandard[];
  standardsLoading: boolean;
  ksbSets: CurriculumKsbSet[];
  ksbSetsLoading: boolean;
  initialSourceId: string;
  lockedSourceId?: string;
  onClose: () => void;
  onAddMany: (items: Array<{ option: KsbOption; weight: number; weightClass: KsbWeightClass }>) => void;
}) {
  const [weightsByKsbId, setWeightsByKsbId] = useState<Record<string, number>>({});
  const [weightClassesByKsbId, setWeightClassesByKsbId] = useState<Record<string, KsbWeightClass>>({});
  const [selectedKsbIds, setSelectedKsbIds] = useState<Set<string>>(new Set());
  const [selectedSourceId, setSelectedSourceId] = useState(initialSourceId);
  const [sourceMode, setSourceMode] = useState<'standard' | 'profile'>('profile');
  const [addingKsbs, setAddingKsbs] = useState(false);
  const [ksbSearch, setKsbSearch] = useState('');
  const [ksbTypeFilter, setKsbTypeFilter] = useState<'all' | 'knowledge' | 'skill' | 'behaviour'>('all');
  const sourceLocked = Boolean(lockedSourceId);
  const standardSourceOptions = useMemo(() => standards.map(standard => ({
      id: ksbStandardSourceId(standard),
      label: `${standard.code} - ${standard.name} (${standard.total} KSBs)`,
      options: standardToKsbOptions(standard),
    })), [standards]);
  const profileSourceOptions = useMemo(() => ksbSets.map(set => {
    const sourceId = ksbSetSourceId(set);
    const options = flattenKsbEntries(set.ksbs).map(option => ({ ...option, sourceType: 'framework', sourceId }));
    return {
      id: sourceId,
      label: `${set.programmeName || set.standard || 'Profile'}${set.standard ? ` (${set.standard})` : ''} (${options.length} KSBs)`,
      options,
    };
  }), [ksbSets]);
  const sourceOptions = [...profileSourceOptions, ...standardSourceOptions];
  useEffect(() => {
    const preferredSourceId = lockedSourceId;
    if (sourceLocked && preferredSourceId) {
      setSourceMode(preferredSourceId.startsWith('standard:') ? 'standard' : 'profile');
      setSelectedSourceId(preferredSourceId);
    }
  }, [lockedSourceId, sourceLocked]);
  const selectedSource = sourceOptions.find(source => ksbSourceIdsMatch(source.id, selectedSourceId)) || null;
  const resolvedSelectedSource = selectedSource
    || sourceOptions.find(source => ksbSourceIdsMatch(source.id, selectedSourceId))
    || null;
  const selectedSourceValue = resolvedSelectedSource?.id || (sourceLocked ? selectedSourceId : '');
  const sourceLabels = Object.fromEntries([
    [
      '',
      ksbSetsLoading || standardsLoading ? 'Loading KSB sources...' : 'No source selected',
    ],
    ...sourceOptions.flatMap(source => ksbSourceIdAliases(source.id).map(alias => [alias, source.label])),
  ]);
  const sourceKsbOptions = useMemo(() => resolvedSelectedSource?.options || [], [resolvedSelectedSource]);
  const filteredKsbOptions = useMemo(() => {
    const query = ksbSearch.trim().toLowerCase();
    return sourceKsbOptions.filter(option => {
      const tone = ksbVisualTone(option.code, option.type);
      if (ksbTypeFilter !== 'all' && tone.label.toLowerCase() !== ksbTypeFilter) return false;
      if (!query) return true;
      return option.code.toLowerCase().includes(query) || option.description.toLowerCase().includes(query);
    });
  }, [sourceKsbOptions, ksbSearch, ksbTypeFilter]);
  const weightForOption = (option: KsbOption) => weightsByKsbId[option.id] ?? defaultKsbWeight(weightClassForOption(option));
  const updateOptionWeight = (option: KsbOption, value: number) => {
    setWeightsByKsbId(current => ({ ...current, [option.id]: clampKsbWeight(value) }));
  };
  const weightClassForOption = (option: KsbOption) => weightClassesByKsbId[option.id] ?? DEFAULT_KSB_WEIGHT_CLASS;
  const updateOptionWeightClass = (option: KsbOption, value: string) => {
    const nextWeightClass = normaliseKsbWeightClass(value);
    setWeightClassesByKsbId(current => ({ ...current, [option.id]: nextWeightClass }));
    setWeightsByKsbId(current => ({ ...current, [option.id]: defaultKsbWeight(nextWeightClass) }));
  };
  const toggleOption = (option: KsbOption) => {
    setSelectedKsbIds(current => {
      const next = new Set(current);
      if (next.has(option.id)) next.delete(option.id);
      else next.add(option.id);
      return next;
    });
  };
  const selectedItems = sourceKsbOptions
    .filter(option => selectedKsbIds.has(option.id))
    .map(option => {
      const weightClass = weightClassForOption(option);
      return { option, weight: clampPositiveKsbWeight(weightForOption(option), weightClass), weightClass };
    });
  const handleAddSelectedKsbs = () => {
    if (!selectedItems.length || addingKsbs) return;
    const count = selectedItems.length;
    setAddingKsbs(true);
    void Swal.fire({
      title: 'Adding KSBs...',
      text: `Mapping ${count} selected KSB${count === 1 ? '' : 's'}.`,
      allowOutsideClick: false,
      allowEscapeKey: false,
      showConfirmButton: false,
      customClass: {
        popup: 'kbc-standard-swal-popup',
        title: 'kbc-standard-swal-title',
        htmlContainer: 'kbc-standard-swal-text',
      },
      didOpen: () => Swal.showLoading(),
    });
    window.setTimeout(() => {
      onAddMany(selectedItems);
      void Swal.fire({
        icon: 'success',
        title: 'KSBs added',
        text: `${count} KSB${count === 1 ? ' has' : 's have'} been mapped successfully.`,
        timer: 1400,
        timerProgressBar: true,
        showConfirmButton: false,
        customClass: {
          popup: 'kbc-standard-swal-popup',
          title: 'kbc-standard-swal-title',
          htmlContainer: 'kbc-standard-swal-text',
        },
      });
    }, 250);
  };
  return (
    <div className="fixed inset-0 z-[80] flex items-center justify-center bg-black/45 backdrop-blur-sm p-4" onClick={onClose}>
      <div className="w-full max-w-2xl rounded-2xl bg-background-50 shadow-2xl overflow-hidden" onClick={event => event.stopPropagation()}>
        <div className="px-5 py-4 bg-primary-950 text-white flex items-center justify-between">
          <h3 className="text-sm font-heading font-bold text-white">Add KSBs</h3>
          <button onClick={onClose} className="w-8 h-8 rounded-lg bg-white/10 flex items-center justify-center hover:bg-white/20"><AppIcon className="ri-close-line"></AppIcon></button>
        </div>
        <div className="p-5 space-y-4">
          <div className="space-y-3">
            {!sourceLocked ? (
              <div className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-3">
                <p className="text-[10px] font-bold uppercase text-amber-700">Choose KSB source first</p>
                <p className="mt-0.5 text-[11px] font-semibold text-amber-800">Select a KSB Source from the module-level dropdown, then click Add KSBs again.</p>
              </div>
            ) : (
              <div className="rounded-xl border border-primary-100 bg-primary-50 px-3 py-2">
                <p className="text-[10px] font-semibold uppercase text-primary-600">KSB source</p>
                <p className="mt-0.5 truncate text-[12px] font-bold text-primary-950">{sourceLabels[selectedSourceValue] || selectedSourceValue.replace(/^(profile|standard):/, '')}</p>
              </div>
            )}
          </div>
          {resolvedSelectedSource && Boolean(sourceKsbOptions.length) && (
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <div className="relative flex-1 sm:max-w-[220px]">
                <AppIcon className="ri-search-line absolute left-2.5 top-1/2 -translate-y-1/2 text-[12px] text-foreground-400"></AppIcon>
                <input
                  type="text"
                  value={ksbSearch}
                  onChange={event => setKsbSearch(event.target.value)}
                  placeholder="Search KSB code or text"
                  className="h-8 w-full rounded-md border border-foreground-200/60 bg-background-50 pl-7 pr-2 text-[11px] font-semibold text-foreground-900 outline-none focus:border-primary-300"
                />
              </div>
              <div className="flex flex-wrap gap-1">
                {(['all', 'knowledge', 'skill', 'behaviour'] as const).map(filterValue => (
                  <button
                    key={filterValue}
                    type="button"
                    onClick={() => setKsbTypeFilter(filterValue)}
                    className={`rounded-full px-2.5 py-1 text-[10px] font-bold capitalize transition-smooth ${
                      ksbTypeFilter === filterValue
                        ? 'bg-primary-500 text-white'
                        : 'bg-background-100 text-foreground-500 hover:bg-background-200'
                    }`}
                  >
                    {filterValue}
                  </button>
                ))}
              </div>
            </div>
          )}
          <div className="max-h-96 overflow-y-auto space-y-2">
            {filteredKsbOptions.map(option => {
              const tone = ksbVisualTone(option.code, option.type);
              const selected = selectedKsbIds.has(option.id);
              return (
              <div key={option.id} className={`rounded-xl border border-l-4 px-3 py-2 transition-smooth ${selected ? tone.selectedRow : tone.row}`}>
                <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                  <div className="flex min-w-0 flex-1 items-start gap-2">
                    <input
                      type="checkbox"
                      checked={selected}
                      onChange={() => toggleOption(option)}
                      className="mt-1 h-4 w-4 rounded border-foreground-300 text-primary-600 focus:ring-primary-300"
                    />
                    <span className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-lg ${tone.iconClass}`}>
                      <AppIcon className={`${tone.icon} text-[13px]`}></AppIcon>
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[12px] font-bold text-foreground-900">{option.code}</span>
                        <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${tone.badgeClass}`}>{tone.label}</span>
                        <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${tone.weightClass}`}>{clampKsbWeight(weightForOption(option))}%</span>
                      </div>
                      <p className="mt-1 text-[11px] text-foreground-600 leading-relaxed">{option.description}</p>
                    </div>
                  </div>
                  <div className="grid shrink-0 grid-cols-2 gap-2 sm:w-56">
                    <div className="block">
                      <span className="text-[9px] font-semibold uppercase text-foreground-400">Weight class</span>
                      <div className="mt-1">
                        <SelectMenu
                          ariaLabel="Weight class"
                          value={weightClassForOption(option)}
                          onChange={value => updateOptionWeightClass(option, value)}
                          options={WEIGHT_CLASS_OPTIONS}
                          size="sm"
                        />
                      </div>
                    </div>
                    <label className="block">
                      <span className="text-[9px] font-semibold uppercase text-foreground-400">Weight</span>
                      <input
                        type="number"
                        min={1}
                        step={1}
                        value={clampPositiveKsbWeight(weightForOption(option), weightClassForOption(option))}
                        onChange={event => updateOptionWeight(option, Number(event.target.value))}
                        className="mt-1 h-8 w-full rounded-md border border-foreground-200/60 bg-background-50 px-2 text-[12px] font-bold text-foreground-900 outline-none focus:border-primary-300"
                      />
                    </label>
                  </div>
                </div>
              </div>
              );
            })}
            {!sourceLocked && !resolvedSelectedSource && <EmptyState text="Choose a KSB Source from the module-level dropdown first." />}
            {sourceLocked && !resolvedSelectedSource && (ksbSetsLoading || standardsLoading
              ? <LoadingSkeleton label="Loading the selected KSB Source" variant="rows" />
              : <EmptyState text="The selected KSB Source is no longer available." />)}
            {resolvedSelectedSource && !sourceKsbOptions.length && <EmptyState text="No KSBs are available for this selection." />}
            {resolvedSelectedSource && Boolean(sourceKsbOptions.length) && !filteredKsbOptions.length && <EmptyState text="No KSBs match your search or filter." />}
          </div>
          <div className="flex items-center justify-between gap-3 border-t border-background-200 pt-3">
            <p className="text-[11px] font-semibold text-foreground-500">{selectedItems.length} KSB{selectedItems.length === 1 ? '' : 's'} selected</p>
            <button
              type="button"
              disabled={!selectedItems.length || addingKsbs}
              onClick={handleAddSelectedKsbs}
              className="h-9 rounded-lg bg-primary-500 px-4 text-[12px] font-bold text-white transition-smooth hover:bg-primary-600 disabled:cursor-not-allowed disabled:bg-foreground-200 disabled:text-foreground-400"
            >
              {addingKsbs ? 'Adding...' : 'Add KSBs'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function CreateModuleModal({ programmeOptions, onClose, onCreate }: { programmeOptions: string[]; onClose: () => void; onCreate: (input: { programme: string; title: string; description: string; weeks: number; status: string }) => Promise<void> | void }) {
  const [programme, setProgramme] = useState(programmeOptions[0] || 'Unassigned programme');
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [startMode, setStartMode] = useState<'blank' | 'weeks'>('blank');
  const [weeks, setWeeks] = useState(1);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const selectedWeeks = startMode === 'blank' ? 0 : Math.max(1, Math.round(weeks || 1));
  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center bg-black/50 backdrop-blur-sm p-4" onClick={submitting ? undefined : onClose}>
      <form
        className="relative w-full max-w-2xl rounded-2xl bg-background-50 shadow-2xl overflow-hidden"
        onClick={event => event.stopPropagation()}
        onSubmit={async event => {
          event.preventDefault();
          if (!title.trim() || submitting) return;
          setSubmitting(true);
          setSubmitError(null);
          try {
            await onCreate({ programme, title: title.trim(), description, weeks: selectedWeeks, status: 'draft' });
          } catch (err) {
            setSubmitError(err instanceof Error ? err.message : 'Unable to create module.');
            setSubmitting(false);
          }
        }}
      >
        <div className="px-5 py-4 bg-primary-950 text-white flex items-start justify-between gap-4">
          <div>
            <h3 className="text-base font-heading font-bold text-white">Create new module</h3>
            <p className="mt-1 text-[12px] text-white/70">Set the module details first, then open the builder to add weeks, components and KSBs.</p>
          </div>
          <button type="button" onClick={onClose} disabled={submitting} className="w-8 h-8 shrink-0 rounded-lg bg-white/10 flex items-center justify-center hover:bg-white/20 disabled:opacity-50" aria-label="Close"><AppIcon className="ri-close-line"></AppIcon></button>
        </div>
        <fieldset disabled={submitting} className="p-5 space-y-5 disabled:opacity-70">
          <div className="grid grid-cols-[32px_1fr] gap-3 rounded-xl border border-primary-100 bg-primary-50 px-4 py-3">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary-500 text-white text-[12px] font-bold">1</span>
            <div>
              <p className="text-[12px] font-bold text-primary-900">Module identity</p>
              <p className="mt-1 text-[11px] text-primary-700">This is what designers will see in the catalogue and builder.</p>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <SelectInput label="Programme" value={programme} options={programmeOptions.length ? programmeOptions : ['Unassigned programme']} onChange={setProgramme} />
            <TextInput label="Module title" value={title} onChange={setTitle} required />
          </div>
          <TextArea label="Short description" value={description} onChange={setDescription} rows={3} />

          <div className="space-y-3">
            <div className="grid grid-cols-[32px_1fr] gap-3 rounded-xl border border-background-200 bg-background-100/60 px-4 py-3">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-background-50 text-foreground-700 text-[12px] font-bold">2</span>
              <div>
                <p className="text-[12px] font-bold text-foreground-900">Starting structure</p>
                <p className="mt-1 text-[11px] text-foreground-500">Choose whether to start clean or pre-create week shells.</p>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <button
                type="button"
                onClick={() => setStartMode('blank')}
                className={`rounded-xl border px-4 py-3 text-left transition-smooth ${startMode === 'blank' ? 'border-primary-300 bg-primary-50 ring-2 ring-primary-100' : 'border-background-200 bg-background-50 hover:bg-background-100'}`}
              >
                <span className="flex items-center gap-2 text-[13px] font-bold text-foreground-950"><AppIcon className="ri-layout-row-line text-primary-600"></AppIcon>Blank builder</span>
                <span className="mt-1 block text-[11px] leading-relaxed text-foreground-500">Create the module only. Add Week 1 manually when you are ready.</span>
              </button>
              <button
                type="button"
                onClick={() => setStartMode('weeks')}
                className={`rounded-xl border px-4 py-3 text-left transition-smooth ${startMode === 'weeks' ? 'border-primary-300 bg-primary-50 ring-2 ring-primary-100' : 'border-background-200 bg-background-50 hover:bg-background-100'}`}
              >
                <span className="flex items-center gap-2 text-[13px] font-bold text-foreground-950"><AppIcon className="ri-calendar-check-line text-primary-600"></AppIcon>Pre-create weeks</span>
                <span className="mt-1 block text-[11px] leading-relaxed text-foreground-500">Open with week shells already created for a faster build.</span>
              </button>
            </div>

            {startMode === 'weeks' && (
              <div className="max-w-xs">
                <NumberInput label="Number of weeks" value={weeks} min={1} step={1} onChange={setWeeks} />
              </div>
            )}
          </div>

          <div className="rounded-xl border border-background-200 bg-background-100/50 px-4 py-3">
            <p className="text-[11px] font-semibold text-foreground-500">The module will be saved as a draft and opened in the authoring workspace.</p>
          </div>

          {submitError && (
            <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[12px] font-semibold text-red-700">
              {submitError}
            </div>
          )}

          <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2 pt-1">
            <button type="button" onClick={onClose} className="px-4 py-2 rounded-lg border border-background-200 text-[12px] font-semibold text-foreground-700 hover:bg-background-100">Cancel</button>
            <button type="submit" disabled={!title.trim() || submitting} className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-lg bg-primary-500 text-white text-[12px] font-semibold hover:bg-primary-600 disabled:opacity-70 disabled:cursor-not-allowed">
              {submitting && <span className="h-3.5 w-3.5 rounded-full border-2 border-white/40 border-t-white animate-spin" aria-hidden="true"></span>}
              {submitting ? 'Creating module...' : 'Create and open builder'}
            </button>
          </div>
        </fieldset>
        {submitting && (
          <div className="absolute inset-x-0 bottom-0 border-t border-primary-100 bg-primary-50 px-5 py-3">
            <div className="flex items-center gap-3">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary-500 text-white">
                <LoadingSkeleton />
              </span>
              <div>
                <p className="text-[12px] font-bold text-primary-900">Creating draft module</p>
                <p className="mt-0.5 text-[11px] text-primary-700">Saving the structure and opening the authoring workspace.</p>
              </div>
            </div>
          </div>
        )}
      </form>
    </div>
  );
}

function KsbMappingPanel({ mappings, onAdd, onRemove }: { mappings: KsbMapping[]; onAdd: () => void; onRemove: (mappingId: string) => void }) {
  return <KsbCards title="KSB mappings" mappings={mappings} onAdd={onAdd} onRemove={onRemove} />;
}

function ComponentKsbChips({ mappings, sourceLabels }: { mappings: KsbMapping[]; sourceLabels: Record<string, string> }) {
  if (!mappings.length) {
    return <span className="mt-1 block text-[9px] font-medium text-foreground-300">No KSBs mapped</span>;
  }
  return (
    <span className="mt-1 flex flex-wrap gap-1">
      {mappings.map(mapping => (
        <span
          key={mapping.id}
          title={`${mapping.description || `${mapping.code} applied`} - ${ksbSourceLabel(mapping, sourceLabels)}`}
          className={`inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[9px] font-bold ${ksbCodeChipClass(mapping.code)}`}
        >
          {mapping.code} applied
          <span className="rounded-full bg-white/70 px-1 text-[8px]">{Number(mapping.weight || 0)}%</span>
          <span className="max-w-[120px] truncate rounded-full bg-white/70 px-1 text-[8px] font-semibold">{ksbSourceLabel(mapping, sourceLabels)}</span>
        </span>
      ))}
    </span>
  );
}

function standardToKsbOptions(standard: CurriculumStandard): KsbOption[] {
  return (standard.ksbs || []).map(ksb => ({
    id: `${standard.id}-${ksb.id || ksb.code}`,
    code: ksb.code,
    description: ksb.description,
    type: ksb.type,
    title: ksb.code,
    sourceType: 'standard',
    sourceId: ksbStandardSourceId(standard),
  }));
}

function ksbStandardSourceId(standard: CurriculumStandard) {
  return `standard:${standard.id}`;
}

function ksbSetSourceId(set: CurriculumKsbSet) {
  const key = set.frameworkId || set.ksbProfileId || set.profileId || set.programmeId || set.standard || set.programmeName;
  return String(key || 'ksb-set').trim();
}

function ksbSourceIdAliases(value?: string) {
  const raw = String(value || '').trim();
  const cleaned = cleanKsbSourceId(raw);
  const aliases = new Set<string>();
  [raw, cleaned].forEach(source => {
    const id = String(source || '').trim();
    if (!id) return;
    aliases.add(id);
    aliases.add(id.replace(/^profile:/, ''));
    if (!id.startsWith('standard:')) aliases.add(`profile:${id.replace(/^profile:/, '')}`);
    if (/^ksb-\d+$/i.test(id)) aliases.add(id.replace(/^ksb-/i, ''));
    if (/^\d+$/.test(id)) {
      aliases.add(`ksb-${id}`);
      aliases.add(`KSBP-${id}`);
      aliases.add(`profile:KSBP-${id}`);
    }
  });
  return Array.from(aliases).filter(Boolean);
}

function ksbSourceIdsMatch(left?: string, right?: string) {
  const leftAliases = ksbSourceIdAliases(left).map(normaliseDeepLinkValue).filter(Boolean);
  const rightAliases = new Set(ksbSourceIdAliases(right).map(normaliseDeepLinkValue).filter(Boolean));
  return leftAliases.some(alias => rightAliases.has(alias));
}

function ksbSetSourceAliases(set: CurriculumKsbSet) {
  return [
    ksbSetSourceId(set),
    set.frameworkId,
    set.ksbProfileId,
    set.profileId,
    set.profileId ? `KSBP-${set.profileId}` : '',
    set.programmeId,
    set.standard,
    set.programmeName,
    ...(set.programmeIds || []),
  ].flatMap(value => ksbSourceIdAliases(String(value || '').trim())).filter(Boolean);
}

function cleanKsbSourceId(value?: string) {
  const text = String(value || '').trim();
  if (!text) return '';
  if (text.startsWith('profile:')) return text.replace(/^profile:/, '');
  return text;
}

function ksbSourceOptions(ksbSets: CurriculumKsbSet[], standards: CurriculumStandard[]) {
  const seen = new Set<string>();
  const profileOptions = ksbSets
    .map(set => {
      const id = ksbSetSourceId(set);
      const title = ksbSetDisplayTitle(set);
      return {
        id,
        label: title,
      };
    });
  const standardOptions = standards
    .map(standard => ({
      id: ksbStandardSourceId(standard),
      label: standard.name || standard.code || standard.standardRef || standard.id,
    }));
  return [...profileOptions, ...standardOptions].filter(option => {
      if (seen.has(option.id)) return false;
      seen.add(option.id);
      return true;
    });
}

function ksbMapSourceOptions(ksbSets: CurriculumKsbSet[], standards: CurriculumStandard[]): KsbSourceOption[] {
  const profileOptions = ksbSets.map(set => {
    const id = ksbSetSourceId(set);
    const options = flattenKsbEntries(set.ksbs).map(option => ({ ...option, sourceType: 'framework', sourceId: id }));
    const name = ksbSetDisplayTitle(set);
    return {
      id,
      label: `${name} - ${options.length} KSBs`,
      title: name,
      subtitle: set.programmeName || set.standard || '',
      options,
    };
  });
  const standardOptions = standards.map(standard => {
    const options = standardToKsbOptions(standard);
    const name = `${standard.code || standard.standardRef || standard.id} - ${standard.name}`;
    return {
      id: ksbStandardSourceId(standard),
      label: `Standard: ${name} - ${options.length || standard.total} KSBs`,
      title: standard.name || standard.code || 'Standard',
      subtitle: standard.code || standard.standardRef || '',
      options,
    };
  });
  const seen = new Set<string>();
  return [...profileOptions, ...standardOptions].filter(option => {
    if (seen.has(option.id)) return false;
    seen.add(option.id);
    return true;
  });
}

function ksbSourceMatchesModule(sourceId: string, ksbSets: CurriculumKsbSet[], standards: CurriculumStandard[], module: ModuleCatalogueItem | null, programmes: CurriculumProgramme[]) {
  const selectedSource = cleanKsbSourceId(sourceId);
  if (!selectedSource) return false;
  if (ksbSourceOptions(ksbSets, standards).some(option => ksbSourceIdsMatch(option.id, selectedSource))) return true;
  if (ksbSets.some(set => ksbSetSourceAliases(set).some(alias => ksbSourceIdsMatch(alias, selectedSource)))) return true;
  if (!module) return false;
  const matchedSet = ksbSetForModule(ksbSets, module, programmes);
  const matchedStandard = standardForModule(standards, module, programmes);
  return Boolean(
    (matchedSet && ksbSetSourceAliases(matchedSet).some(alias => ksbSourceIdsMatch(alias, selectedSource)))
    || (matchedStandard && ksbSourceIdsMatch(ksbStandardSourceId(matchedStandard), selectedSource))
  );
}

function valuesMatchAny(values: unknown[] | undefined, candidates: unknown[]) {
  const expected = (values || []).map(normaliseDeepLinkValue).filter(Boolean);
  if (!expected.length) return true;
  const actual = new Set(candidates.map(normaliseDeepLinkValue).filter(Boolean));
  return expected.some(value => actual.has(value));
}

function ksbSetMatchesModule(set: CurriculumKsbSet, module: ModuleCatalogueItem | null, programmes: CurriculumProgramme[]) {
  if (!module) return false;
  const programmeCandidates = Array.from(moduleStandardCandidates(module, programmes));
  const moduleCandidates = [module.catalogueId, module.id, module.sourceId, module.sourceModule?.id, module.sourceModule?.sourceId];
  const cohortCandidates = [module.cohortId, module.cohort];
  const groupCandidates = [module.groupId, module.group];
  return valuesMatchAny(set.programmeIds?.length ? set.programmeIds : [set.programmeId], programmeCandidates)
    && valuesMatchAny(set.moduleCatalogueIds, moduleCandidates)
    && valuesMatchAny(set.cohortIds, cohortCandidates)
    && valuesMatchAny(set.groupIds, groupCandidates);
}

function ksbSourceLabelMap(standards: CurriculumStandard[], ksbSets: CurriculumKsbSet[]) {
  const labels: Record<string, string> = {};
  standards.forEach(standard => {
    const label = `Skills standard: ${standard.code || standard.standardRef || standard.id} - ${standard.name}`;
    labels[ksbStandardSourceId(standard)] = label;
    labels[String(standard.id || '').trim()] = label;
  });
  ksbSets.forEach(set => {
    const label = readableKsbSetLabel(set);
    const prefixedSourceId = ksbSetSourceId(set);
    [
      prefixedSourceId,
      prefixedSourceId.replace(/^profile:/, ''),
      set.frameworkId,
      set.profileId,
      set.ksbProfileId,
      set.programmeId,
      ...(set.programmeIds || []),
    ].forEach(value => {
      const id = String(value || '').trim();
      if (!id) return;
      labels[id] = label;
      labels[`profile:${id}`] = label;
      const legacyNumeric = legacyKsbProfileNumericId(id);
      if (legacyNumeric) labels[`ksb-${legacyNumeric}`] = label;
    });
    [set.programmeName, set.standard].forEach(value => {
      const key = normaliseDeepLinkValue(value);
      if (key) labels[`programme:${key}`] = label;
    });
  });
  return labels;
}

function readableKsbSetLabel(set: CurriculumKsbSet) {
  return ksbSetDisplayTitle(set);
}

function ksbSetDisplayTitle(set: CurriculumKsbSet) {
  return String(set.standard || set.programmeName || set.ksbProfileId || set.profileId || set.frameworkId || 'KSB profile').trim();
}

function legacyKsbProfileNumericId(value: string) {
  const match = String(value || '').match(/(?:KSBP-)?\d*?(\d{1,6})$/i);
  if (!match) return '';
  return String(Number(match[1]));
}

function ksbSourceLabel(mapping: KsbMapping, sourceLabels: Record<string, string> = {}, fallbackProgrammeName = '') {
  const sourceId = String(mapping.sourceId || '').trim();
  if (sourceId && sourceLabels[sourceId]) return sourceLabels[sourceId];
  if (sourceId && sourceLabels[`profile:${sourceId}`]) return sourceLabels[`profile:${sourceId}`];
  const programmeLabel = sourceLabels[`programme:${normaliseDeepLinkValue(fallbackProgrammeName)}`];
  if (programmeLabel && /^ksb-\d+$/i.test(sourceId)) return programmeLabel;
  const sourceType = String(mapping.sourceType || '').trim().toLowerCase();
  if (sourceId && sourceId.startsWith('profile:')) return `KSB profile: ${sourceId.replace(/^profile:/, '')}`;
  if (sourceId && sourceId.startsWith('standard:')) return `Skills standard: ${sourceId.replace(/^standard:/, '')}`;
  if (sourceType === 'framework') return sourceId ? `KSB profile: ${sourceId}` : 'KSB profile';
  if (sourceType === 'standard') return sourceId ? `Skills standard: ${sourceId}` : 'Skills standard';
  return 'No source';
}

function conciseKsbSourceLabel(label: string) {
  const text = String(label || '').trim();
  if (!text || text === 'No source') return 'No source';
  return text
    .replace(/^KSB profile:\s*/i, 'Profile - ')
    .replace(/^Skills standard:\s*/i, 'Standard - ');
}

function standardForModule(standards: CurriculumStandard[], module: ModuleCatalogueItem | null, programmes: CurriculumProgramme[]) {
  if (!module || !standards.length) return null;
  const candidates = moduleStandardCandidates(module, programmes);
  if (!candidates.size) return null;
  return standards.find(standard => {
    const standardCandidates = [
      standard.id,
      standard.code,
      standard.standardRef,
      standard.name,
      standard.larsCode,
      `${standard.code} v${standard.version}`,
      `${standard.standardRef} v${standard.version}`,
    ].map(normaliseDeepLinkValue).filter(Boolean);
    return standardCandidates.some(candidate => candidates.has(candidate));
  }) || null;
}

function ksbSetForModule(ksbSets: CurriculumKsbSet[], module: ModuleCatalogueItem | null, programmes: CurriculumProgramme[]) {
  if (!module || !ksbSets.length) return null;
  const candidates = moduleStandardCandidates(module, programmes);
  if (!candidates.size) return null;
  return ksbSets.find(set => {
    if (!ksbSetMatchesModule(set, module, programmes)) return false;
    const setCandidates = [
      set.frameworkId,
      set.profileId,
      set.programmeId,
      ...(set.programmeIds || []),
      set.programmeName,
      set.standard,
    ].map(normaliseDeepLinkValue).filter(Boolean);
    return setCandidates.some(candidate => candidates.has(candidate));
  }) || null;
}

function moduleStandardCandidates(module: ModuleCatalogueItem, programmes: CurriculumProgramme[]) {
  const rawCandidates = [
    module.programmeId,
    module.programmeName,
    module.sourceModule?.programmeId,
    module.sourceModule?.programme,
    ...((module as ModuleBuilderListItem).deliveryUsages || []).flatMap(usage => [usage.programmeId, usage.programme]),
  ];
  const moduleKeys = new Set(rawCandidates.map(normaliseDeepLinkValue).filter(Boolean));
  programmes.forEach(programme => {
    const programmeKeys = [programme.id, programme.sourceId, programme.name].map(normaliseDeepLinkValue).filter(Boolean);
    if (programmeKeys.some(key => moduleKeys.has(key))) {
      rawCandidates.push(programme.standard);
    }
  });
  return new Set(rawCandidates.map(normaliseDeepLinkValue).filter(Boolean));
}

function ksbWeightSummary(mappings: KsbMapping[]) {
  return mappings.reduce(
    (summary, mapping) => {
      const weight = Number(mapping.weight || 0);
      const code = String(mapping.code || '').trim().toUpperCase();
      if (code.startsWith('K')) summary.knowledge += weight;
      else if (code.startsWith('S')) summary.skills += weight;
      else if (code.startsWith('B')) summary.behaviours += weight;
      summary.total += weight;
      return summary;
    },
    { knowledge: 0, skills: 0, behaviours: 0, total: 0 },
  );
}

function KsbWeightSummary({ summary }: { summary: ReturnType<typeof ksbWeightSummary> }) {
  const items = [
    ['K', summary.knowledge],
    ['S', summary.skills],
    ['B', summary.behaviours],
    ['Total', summary.total],
  ] as const;
  return (
    <div className="grid grid-cols-4 gap-1.5 rounded-xl border border-background-200 bg-background-100/35 p-2">
      {items.map(([label, value]) => (
        <div key={label} className="rounded-lg bg-background-50 px-2 py-1.5 text-center">
          <p className="text-[9px] font-bold uppercase text-foreground-400">{label}</p>
          <p className="text-[12px] font-heading font-bold text-foreground-900">{Number(value || 0)}%</p>
        </div>
      ))}
    </div>
  );
}

function KsbCards({ title, mappings, sourceLabels = {}, onAdd, onRemove, onWeightChange, onWeightClassChange }: { title: string; mappings: KsbMapping[]; sourceLabels?: Record<string, string>; onAdd?: () => void; onRemove?: (mappingId: string) => void; onWeightChange?: (mappingId: string, weight: number) => void; onWeightClassChange?: (mappingId: string, weightClass: KsbWeightClass) => void }) {
  const totalWeight = mappings.reduce((total, mapping) => total + Number(mapping.weight || 0), 0);
  return (
    <div className="space-y-2 rounded-xl border border-background-200 bg-background-100/35 p-3">
      <div className="flex items-center justify-between gap-2">
        <div>
          <p className="text-[10px] font-bold uppercase text-foreground-400">{title}</p>
          {!!mappings.length && <p className="mt-0.5 text-[10px] font-semibold text-foreground-500">{totalWeight}% total weight</p>}
        </div>
        {onAdd && (
          <button onClick={onAdd} className="inline-flex h-7 items-center justify-center gap-1 rounded-md bg-primary-500 px-2 text-[10px] font-semibold text-white transition-smooth hover:bg-primary-600">
            <AppIcon className="ri-add-line"></AppIcon>
            KSB
          </button>
        )}
      </div>
      <div className="space-y-2">
        {mappings.map(mapping => (
          <KsbCard
            key={mapping.id}
            mapping={mapping}
            sourceLabels={sourceLabels}
            onRemove={onRemove ? () => onRemove(mapping.id) : undefined}
            onWeightChange={onWeightChange ? weight => onWeightChange(mapping.id, weight) : undefined}
            onWeightClassChange={onWeightClassChange ? weightClass => onWeightClassChange(mapping.id, weightClass) : undefined}
          />
        ))}
        {!mappings.length && <p className="text-[11px] text-foreground-400">No KSBs mapped.</p>}
      </div>
    </div>
  );
}

function KsbCard({ mapping, sourceLabels = {}, onRemove, onWeightChange, onWeightClassChange }: { mapping: KsbMapping; sourceLabels?: Record<string, string>; onRemove?: () => void; onWeightChange?: (weight: number) => void; onWeightClassChange?: (weightClass: KsbWeightClass) => void }) {
  const tone = ksbVisualTone(mapping.code, mapping.type);
  const classification = normaliseKsbMappingType(mapping.classification || mapping.type);
  const weightClass = normaliseKsbWeightClass(mapping.weightClass || mapping.weight_class, classification);
  const sourceLabel = ksbSourceLabel(mapping, sourceLabels);
  return (
    <div className={`rounded-lg border border-l-4 p-2 ${tone.row}`} title={mapping.description || `${mapping.code} applied`}>
      <div className="flex items-center gap-2">
        <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-lg ${tone.iconClass}`}>
          <AppIcon className={`${tone.icon} text-[13px]`}></AppIcon>
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
            <p className="truncate text-[11px] font-bold text-foreground-900">{mapping.code} applied</p>
            <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${tone.badgeClass}`}>{tone.label}</span>
            <span className="rounded-full bg-background-50 px-2 py-0.5 text-[9px] font-bold text-foreground-600">{ksbWeightClassLabel(weightClass)}</span>
            <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${tone.weightClass}`}>{Number(mapping.weight || 0)}%</span>
          </div>
          <p className="mt-1 truncate text-[10px] font-semibold text-foreground-400">{sourceLabel}</p>
          {(onWeightChange || onWeightClassChange) && (
            <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-[112px_88px]">
              {onWeightClassChange && (
                <div className="text-[10px] font-semibold uppercase text-foreground-400">
                  Weight class
                  <div className="mt-1">
                    <SelectMenu
                      ariaLabel="Weight class"
                      value={weightClass}
                      onChange={value => onWeightClassChange(normaliseKsbWeightClass(value))}
                      options={WEIGHT_CLASS_OPTIONS}
                      size="sm"
                    />
                  </div>
                </div>
              )}
              {onWeightChange && (
                <label className="text-[10px] font-semibold uppercase text-foreground-400">
                  Weight
                  <input
                    type="number"
                    min={0}
                    step={1}
                    value={Number(mapping.weight || 0)}
                    onChange={event => onWeightChange(clampKsbWeight(Number(event.target.value)))}
                    className="mt-1 h-7 w-full rounded-md border border-foreground-200/60 bg-background-50 px-2 text-[12px] font-bold text-foreground-900 outline-none focus:border-primary-300"
                  />
                </label>
              )}
            </div>
          )}
          {Number(mapping.weight || 0) <= 0 && (
            <p className="mt-1 text-[10px] font-semibold text-amber-700">Set a positive weight before saving.</p>
          )}
        </div>
        {onRemove && <button onClick={onRemove} className="h-6 w-6 shrink-0 rounded-md text-red-500 hover:bg-red-50"><AppIcon className="ri-close-line text-xs"></AppIcon></button>}
      </div>
    </div>
  );
}

function WeekKsbCodeSection({ mappings, sourceLabels }: { mappings: KsbMapping[]; sourceLabels: Record<string, string> }) {
  const groups = [
    { key: 'K', label: 'Knowledge', items: mappings.filter(mapping => String(mapping.code || '').toUpperCase().startsWith('K')) },
    { key: 'S', label: 'Skills', items: mappings.filter(mapping => String(mapping.code || '').toUpperCase().startsWith('S')) },
    { key: 'B', label: 'Behaviours', items: mappings.filter(mapping => String(mapping.code || '').toUpperCase().startsWith('B')) },
  ];
  return (
    <div className="space-y-2 rounded-xl border border-primary-100 bg-primary-50/35 p-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-[10px] font-bold uppercase text-primary-700">Week KSBs</p>
        {!!mappings.length && <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-bold text-primary-700">{mappings.length}</span>}
      </div>
      {mappings.length ? (
        <div className="space-y-2">
          {groups.map(group => group.items.length ? (
            <div key={group.key} className="space-y-1">
              <p className="text-[9px] font-bold uppercase text-foreground-400">{group.label}</p>
              <div className="flex flex-wrap gap-1">
                {group.items.map(mapping => <KsbCodeOnlyChip key={mapping.id} mapping={mapping} sourceLabels={sourceLabels} />)}
              </div>
            </div>
          ) : null)}
        </div>
      ) : (
        <p className="text-[11px] text-foreground-400">No KSBs mapped.</p>
      )}
    </div>
  );
}

function KsbCodeOnlyChip({ mapping, sourceLabels }: { mapping: KsbMapping; sourceLabels: Record<string, string> }) {
  const sourceLabel = ksbSourceLabel(mapping, sourceLabels);
  return (
    <span
      title={`${mapping.description || mapping.code} - ${sourceLabel}`}
      className={`inline-flex max-w-full items-center gap-1 rounded-md border px-2 py-1 text-[10px] font-bold ${ksbCodeChipClass(mapping.code)}`}
    >
      <span>{mapping.code}</span>
      <span className="max-w-[140px] truncate rounded bg-white/70 px-1 text-[8px] font-semibold">{sourceLabel}</span>
    </span>
  );
}

function ksbVisualTone(code: string, type?: string) {
  const rawType = String(type || '').trim().toLowerCase();
  const prefix = String(code || '').trim().toUpperCase().slice(0, 1);
  if (prefix === 'S' || rawType.startsWith('skill')) {
    return {
      label: 'Skill',
      icon: 'ri-tools-line',
      row: 'border-amber-100 border-l-amber-500 bg-amber-50/35 hover:bg-amber-50',
      selectedRow: 'border-amber-300 border-l-amber-600 bg-amber-50 ring-1 ring-amber-100',
      iconClass: 'bg-amber-100 text-amber-700',
      badgeClass: 'bg-amber-100 text-amber-700',
      weightClass: 'bg-amber-50 text-amber-700',
      chipClass: 'border-amber-100 bg-amber-50 text-amber-700',
    };
  }
  if (prefix === 'B' || rawType.startsWith('behaviour')) {
    return {
      label: 'Behaviour',
      icon: 'ri-user-heart-line',
      row: 'border-emerald-100 border-l-emerald-500 bg-emerald-50/35 hover:bg-emerald-50',
      selectedRow: 'border-emerald-300 border-l-emerald-600 bg-emerald-50 ring-1 ring-emerald-100',
      iconClass: 'bg-emerald-100 text-emerald-700',
      badgeClass: 'bg-emerald-100 text-emerald-700',
      weightClass: 'bg-emerald-50 text-emerald-700',
      chipClass: 'border-emerald-100 bg-emerald-50 text-emerald-700',
    };
  }
  return {
    label: 'Knowledge',
    icon: 'ri-book-open-line',
    row: 'border-primary-100 border-l-primary-500 bg-primary-50/35 hover:bg-primary-50',
    selectedRow: 'border-primary-300 border-l-primary-600 bg-primary-50 ring-1 ring-primary-100',
    iconClass: 'bg-primary-100 text-primary-700',
    badgeClass: 'bg-primary-100 text-primary-700',
    weightClass: 'bg-primary-50 text-primary-700',
    chipClass: 'border-primary-100 bg-primary-50 text-primary-700',
  };
}

function ksbCodeChipClass(code: string) {
  return ksbVisualTone(code).chipClass;
}

function SettingsSection({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-2xl border border-foreground-200/60 bg-background-50 p-4 space-y-4">
      <h4 className="text-sm font-heading font-bold text-foreground-950">{title}</h4>
      {children}
    </section>
  );
}

function EditorBlock({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="rounded-2xl border border-background-200 bg-background-100/50 p-4 space-y-4">
      <h4 className="text-[12px] font-bold text-foreground-700">{title}</h4>
      {children}
    </div>
  );
}

/**
 * Warns while authoring that a pasted embed will not play for a learner.
 *
 * SharePoint and Stream allow framing only by Microsoft's own surfaces, so the
 * learner gets "refused to connect" in place of the video. The snippet is still
 * saved as authored — this reports the problem where it can be fixed rather
 * than deciding for the author what the component should be.
 */
function EmbedFramingNotice({ value }: { value: string }) {
  const host = framingRefusedHost(value);
  if (!host) return null;
  return (
    <p role="status" className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] font-semibold text-amber-800">
      {host} does not allow its pages to be shown inside another site, so learners will see
      “refused to connect” instead of this video. Use the Teams session recording, upload the
      file to the component, or host it somewhere that permits embedding (such as YouTube).
    </p>
  );
}

function ComponentResourceUpload({
  label,
  accept,
  uploadedName,
  uploadedUrl,
  uploadedSize,
  uploading,
  error,
  onUpload,
}: {
  label: string;
  accept: string;
  uploadedName: string;
  uploadedUrl: string;
  uploadedSize: number;
  uploading: boolean;
  error: string;
  onUpload: (file: File) => void | Promise<void>;
}) {
  const inputId = useMemo(() => `component-upload-${Math.random().toString(36).slice(2)}`, []);
  return (
    <div className="rounded-xl border border-background-200 bg-background-50 p-3">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <p className="text-[10px] font-bold uppercase text-foreground-400">{label}</p>
          <p className="mt-1 truncate text-[12px] font-semibold text-foreground-700">
            {uploadedName ? uploadedName : 'No file uploaded yet'}
            {uploadedSize > 0 && <span className="ml-2 text-foreground-400">{formatFileSize(uploadedSize)}</span>}
          </p>
          {uploadedUrl && (
            <a href={uploadedUrl} target="_blank" rel="noreferrer" className="mt-1 inline-flex items-center gap-1 text-[11px] font-bold text-primary-700 hover:text-primary-800">
              <AppIcon className="ri-external-link-line"></AppIcon>
              Open uploaded file
            </a>
          )}
        </div>
        <div className="shrink-0">
          <input
            id={inputId}
            type="file"
            accept={accept}
            disabled={uploading}
            className="hidden"
            onChange={event => {
              const file = event.target.files?.[0];
              event.target.value = '';
              if (file) void onUpload(file);
            }}
          />
          <label htmlFor={inputId} className={`inline-flex h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg px-3 text-[11px] font-bold text-white transition-smooth ${uploading ? 'bg-foreground-300' : 'bg-primary-500 hover:bg-primary-600'}`}>
            <AppIcon className={uploading ? 'ri-loader-4-line animate-spin' : 'ri-upload-cloud-2-line'}></AppIcon>
            {uploading ? 'Uploading...' : 'Upload from device'}
          </label>
        </div>
      </div>
      {error && <p className="mt-2 rounded-lg border border-red-100 bg-red-50 px-3 py-2 text-[11px] font-semibold text-red-700">{error}</p>}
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

function DateInput({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return (
    <label className="block">
      <span className="text-[10px] font-semibold text-foreground-400 uppercase">{label}</span>
      <input type="date" value={value} onChange={event => onChange(event.target.value)} className="mt-1 w-full px-3 py-2 bg-background-50 border border-foreground-200/60 rounded-lg text-[13px] text-foreground-900 focus:outline-none focus:border-primary-300" />
    </label>
  );
}

function ReadOnlyMetricChip({ label, value, suffix, tone }: {
  label: string;
  value: string;
  suffix: string;
  tone: 'emerald' | 'amber';
}) {
  const toneClass = tone === 'emerald'
    ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
    : 'border-amber-200 bg-amber-50 text-amber-800';

  return (
    <span className={`min-w-16 rounded-md border px-2 py-1 text-right text-[10px] font-bold ${toneClass}`} title={`${label}: ${value} ${suffix}`}>
      <span className="block text-left text-[8px] uppercase text-foreground-400">{label}</span>
      <span>
        {value}
        <span className="ml-1 text-[8px] opacity-70">{suffix}</span>
      </span>
    </span>
  );
}

function CatalogueCover({ url, title }: { url: string; title: string }) {
  const [failed, setFailed] = useState(false);

  if (failed) return <div role="img" aria-label={`Cover unavailable for ${title}`} className={catalogueStyles.coverFallback}>
    <AppIcon name="ri-image-line" size={28} aria-hidden="true" />
    <span>Image unavailable</span>
  </div>;

  return <img src={url} alt={`Cover for ${title}`} className={catalogueStyles.cover} loading="lazy" decoding="async" onError={() => setFailed(true)} />;
}

function CatalogueDescription({ text }: { text: string }) {
  const [expanded, setExpanded] = useState(false);
  const descriptionId = useId();

  return <div className={`${catalogueStyles.descriptionBlock} ${expanded ? catalogueStyles.descriptionOpen : ''}`}>
    <p id={descriptionId} className={expanded ? catalogueStyles.expandedDescription : catalogueStyles.description}>{text}</p>
    <button type="button" aria-expanded={expanded} aria-controls={descriptionId} onClick={() => setExpanded(value => !value)} className={catalogueStyles.descriptionToggle}>
      <AppIcon name={expanded ? 'ri-arrow-up-s-line' : 'ri-arrow-down-s-line'} />
      {expanded ? 'Show less' : 'Show full description'}
    </button>
  </div>;
}

function ModuleCatalogueCard({
  module,
  source,
  active,
  teamsSummary,
  onKsbMap,
  ksbMapLoading,
  onLearners,
  onBuild,
  onSettings,
  onDuplicate,
  onMove,
  onDelete,
}: {
  module: ModuleBuilderListItem;
  source: ModuleCatalogueActivity['source'];
  active: boolean;
  teamsSummary?: CurriculumTeamsMeetingSummary;
  onKsbMap: () => void;
  ksbMapLoading: boolean;
  onLearners: () => Promise<number | null>;
  onBuild: () => void;
  onSettings: () => void;
  onDuplicate: () => void;
  onMove: () => void;
  onDelete: () => void;
}) {
  // weekStructure is only populated once a module is opened/built. For modules
  // fetched from the catalogue it stays empty, so fall back to lessonCount,
  // which the backend sets to the real authored component count.
  const componentCount = module.weekStructure.reduce((total, week) => total + week.components.length, 0) || module.lessonCount || 0;
  const componentOtjh = module.weekStructure.reduce((total, week) => total + weekExpectedOtjhTotal(week), 0) || Number(module.totalOtjh || 0);
  // The authored week count. `sessionsNumber` is no longer a fallback for it: a
  // module delivered twice a week has twice as many sessions as weeks, so
  // borrowing that number here overstated the card.
  const weekCount = module.weekStructure.length || module.weeks || 0;
  const hasContent = componentCount > 0;
  const subLabel = moduleListSubLabel(module);
  const primaryDelivery = (module.deliveryUsages || []).find(usage => usage.deliveryModuleId);
  const primaryDeliveryHref = primaryDelivery ? `/curriculum/modules/${encodeURIComponent(primaryDelivery.deliveryModuleId)}` : '';
  const imageActionLabel = module.coverImage ? 'Change image' : 'Upload image';

  return (
    <article
      className={`${catalogueStyles.card} ${hasContent ? '' : catalogueStyles.emptyCard}`}
    >
      <header className={`${catalogueStyles.cardHeading} ${module.coverImage ? catalogueStyles.coverHeader : ''}`}>
        <div className={catalogueStyles.cardMain}>
        <div className={catalogueStyles.cardHeader}>
            {!module.coverImage && <span className={`hidden h-11 w-11 shrink-0 items-center justify-center rounded-xl sm:flex ${hasContent ? 'bg-primary-50 text-primary-600 ring-1 ring-primary-100' : 'bg-amber-50 text-amber-700 ring-1 ring-amber-100'}`}>
              <AppIcon className={hasContent ? 'ri-layout-4-line text-lg' : 'ri-draft-line text-lg'}></AppIcon>
            </span>}
            <div className={catalogueStyles.identity}>
                <h3 className="max-w-full break-words text-[15px] font-heading font-bold text-foreground-950">{module.title}</h3>
              <div className={catalogueStyles.badges}>
                {module.isFreeCourse && <span className="shrink-0 whitespace-nowrap rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-800 ring-1 ring-emerald-200">Free course</span>}
                {module.isForSale && module.price && <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-900 ring-1 ring-amber-200">
                  For sale · {new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' }).format(Number(module.price))}
                </span>}
                <span className={source === 'new_lms' ? catalogueStyles.newLms : `inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold ring-1 ${source === 'old_lms' ? 'bg-blue-50 text-blue-800 ring-blue-200' : 'bg-background-100 text-foreground-500 ring-background-200'}`}>
                  {source !== 'unknown' && <AppIcon className={`${source === 'new_lms' ? 'ri-stack-line' : 'ri-archive-line'} text-[10px]`} />}
                  {source === 'old_lms' ? 'Old LMS' : source === 'new_lms' ? 'New LMS' : 'Source not set'}
                </span>
                {active && <span className={catalogueStyles.active} title="Started module with a non-cancelled Teams teaching date that has not passed">
                  <AppIcon className="ri-checkbox-circle-line text-[10px]" />
                  Active
                </span>}
                <span className={catalogueStyles.learnerBadge}>
                  <ModuleLearnerCount
                    moduleId={moduleLearnerIdentifier(module)}
                    moduleName={module.title}
                    onOpen={onLearners}
                    refreshKey={module.sourceModule}
                    enabled={module.isFreeCourse || Boolean(module.deliveryUsages?.length)}
                  />
                </span>
                {!hasContent && (
                  <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[9px] font-bold uppercase tracking-wide text-amber-700 ring-1 ring-amber-100">
                    <AppIcon className="ri-error-warning-line text-[10px]"></AppIcon>
                    No components
                  </span>
                )}
              </div>
            </div>
          </div>
      <div className={catalogueStyles.cardBody}>
          {subLabel && <CatalogueDescription text={subLabel} />}
          <div className={catalogueStyles.facts}>
            <div className={catalogueStyles.overviewRow}>
              <div className={catalogueStyles.programme}>
                <ModuleFactPill
                  icon="ri-graduation-cap-line"
                  label={module.isFreeCourse ? 'Course' : 'Programme'}
                  value={module.isFreeCourse ? 'Independent' : cleanModuleMeta(module.programmeName) || 'Not set'}
                  tone={cleanModuleMeta(module.programmeName) ? 'accent' : 'muted'}
                />
              </div>
              <div className={catalogueStyles.metrics}>
                <ModuleMetricPill icon="ri-stack-line" value={String(weekCount)} label={weekCount === 1 ? 'week' : 'weeks'} />
                <ModuleMetricPill icon="ri-puzzle-line" value={String(componentCount)} label={componentCount === 1 ? 'component' : 'components'} tone={hasContent ? 'default' : 'muted'} />
                <ModuleMetricPill icon="ri-time-line" value={formatHoursMinutes(componentOtjh)} label="OTJH" tone={componentOtjh ? 'default' : 'muted'} />
              </div>
            </div>
              <ModuleDeliveryRows module={module} teamsSummary={teamsSummary} expectedSessions={module.sessionsNumber || weekCount} />
          </div>
      </div>
        </div>
        <div className={module.coverImage ? catalogueStyles.mediaPanel : catalogueStyles.emptyMedia}>
          <button type="button" onClick={onSettings} className={catalogueStyles.imageAction} aria-label={imageActionLabel} title={`${imageActionLabel} for ${module.title}`}>
            <AppIcon name={module.coverImage ? 'ri-image-edit-line' : 'ri-image-add-line'} size={17} />
          </button>
          {module.coverImage && <div className={catalogueStyles.coverFrame}>
            <CatalogueCover key={module.coverImage} url={module.coverImage} title={module.title} />
          </div>}
        </div>
      </header>

      <div className={catalogueStyles.actions}>
        <div className={catalogueStyles.primaryActions}>
          <button onClick={onBuild} className={`${catalogueStyles.buildAction} inline-flex h-9 items-center gap-1.5 rounded-lg bg-primary-600 px-4 font-bold text-white shadow-sm transition-smooth hover:bg-primary-700 hover:shadow`}>
            <AppIcon name="ri-hammer-line" size={16}></AppIcon>
            Edit components
          </button>
          {primaryDeliveryHref && (
            <Link
              to={primaryDeliveryHref}
              className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-3 text-[11px] font-bold text-primary-700 transition-smooth hover:border-primary-300 hover:bg-primary-100 focus:outline-none focus:ring-2 focus:ring-primary-100 focus:ring-offset-1"
            >
              <AppIcon name="ri-external-link-line" size={15}></AppIcon>
              Open delivery
            </Link>
          )}
          <button
            onClick={onKsbMap}
            disabled={ksbMapLoading}
            aria-busy={ksbMapLoading}
            className="inline-flex h-9 min-w-[126px] items-center justify-center gap-1.5 rounded-lg border border-background-200 bg-background-50 px-3 text-[11px] font-bold text-foreground-700 transition-all duration-150 hover:border-primary-200 hover:bg-primary-50 hover:text-primary-700 focus:outline-none focus:ring-2 focus:ring-primary-100 focus:ring-offset-1 active:translate-y-px disabled:cursor-wait disabled:border-primary-200 disabled:bg-primary-50 disabled:text-primary-700 disabled:shadow-inner"
          >
            <AppIcon name={ksbMapLoading ? 'ri-loader-4-line' : 'ri-node-tree'} className={ksbMapLoading ? 'animate-spin' : ''} size={15}></AppIcon>
            {ksbMapLoading ? <LoadingSkeleton label="Loading module KSBs..." variant="text" /> : 'Review module KSBs'}
          </button>
        </div>
        <div className={catalogueStyles.secondaryActions}>
          <ModuleCardActionButton label={module.isFreeCourse ? 'Edit course' : 'Edit module'} icon="ri-edit-line" onClick={onSettings} />
          <ModuleCardActionButton label={module.isFreeCourse ? 'Duplicate free course' : 'Duplicate module'} icon="ri-file-copy-line" onClick={onDuplicate} />
          {module.isFreeCourse && <ModuleCardActionButton label="Move to module" icon="ri-arrow-right-line" onClick={onMove} />}
          <ModuleCardActionButton label="Archive module" icon="ri-archive-line" tone="danger" onClick={onDelete} />
        </div>
      </div>
    </article>
  );
}

function ModuleCardActionButton({ label, icon, onClick, tone = 'default' }: { label: string; icon: string; onClick: () => void; tone?: 'default' | 'danger' }) {
  const classes = tone === 'danger'
    ? 'border-red-100 bg-red-50 text-red-600 hover:border-red-200 hover:bg-red-100 hover:text-red-700 focus:ring-red-100'
    : 'border-background-200 bg-background-50 text-foreground-700 hover:border-primary-200 hover:bg-primary-50 hover:text-primary-700 focus:ring-primary-100';
  return (
    <button
      type="button"
      onClick={onClick}
      className={`inline-flex h-9 items-center justify-center gap-1.5 rounded-lg border px-3 text-[11px] font-bold transition-smooth focus:outline-none focus:ring-2 focus:ring-offset-1 ${classes} ${tone === 'danger' ? catalogueStyles.dangerAction : ''}`}
    >
      <AppIcon name={icon} size={15}></AppIcon>
      {label}
    </button>
  );
}

type KsbSourceOption = {
  id: string;
  label: string;
  title: string;
  subtitle: string;
  options: KsbOption[];
};

type ModuleKsbMapRow = {
  code: string;
  description: string;
  source: string;
  sourceFull: string;
  weight: number;
  locations: string[];
  placements: ModuleKsbPlacement[];
  applied: boolean;
  classificationLabels: string[];
};

type ModuleKsbPlacement = {
  label: string;
  scope: 'Module' | 'Week' | 'Component';
  otjh: number;
  points: number;
  /**
   * Which column of the heatmap this placement belongs in: 'module' for a
   * module-level mapping, `week:<index>` for anything inside a week. Set by
   * `moduleKsbMapRows` from the week structure itself rather than parsed back
   * out of the label, so a week titled "Week 3 / Intro" cannot be misread.
   */
  columnKey?: string;
  /** The component's own title, when the placement is a component. */
  detail?: string;
};

function ModuleKsbMapModal({ module, sourceLabels, ksbSets, standards, programmes, onClose, onBuild }: {
  module: ModuleBuilderListItem;
  sourceLabels: Record<string, string>;
  ksbSets: CurriculumKsbSet[];
  standards: CurriculumStandard[];
  programmes: CurriculumProgramme[];
  onClose: () => void;
  onBuild: () => void;
}) {
  const [query, setQuery] = useState('');
  const allSourceOptions = useMemo(() => ksbMapSourceOptions(ksbSets, standards), [ksbSets, standards]);
  const defaultSourceId = useMemo(() => {
    const selected = cleanKsbSourceId(module.ksbProfileSourceId);
    if (selected && allSourceOptions.some(option => option.id === selected)) return selected;
    const matchingProfile = ksbSetForModule(ksbSets, module, programmes);
    if (matchingProfile) return ksbSetSourceId(matchingProfile);
    const matchingStandard = standardForModule(standards, module, programmes);
    return matchingStandard ? ksbStandardSourceId(matchingStandard) : allSourceOptions[0]?.id || '';
  }, [allSourceOptions, ksbSets, module, programmes, standards]);
  const sourceOptions = useMemo(() => {
    return allSourceOptions
      .map(option => {
        const appliedCount = moduleKsbMapRows(module, sourceLabels, option, option.id === defaultSourceId).length;
        return {
          ...option,
          appliedCount,
        };
      })
      .filter(option => option.appliedCount > 0 || option.id === defaultSourceId);
  }, [allSourceOptions, defaultSourceId, module, sourceLabels]);
  const [selectedSourceId, setSelectedSourceId] = useState(defaultSourceId);
  useEffect(() => {
    if (!selectedSourceId && defaultSourceId) setSelectedSourceId(defaultSourceId);
    else if (selectedSourceId && sourceOptions.length && !sourceOptions.some(option => option.id === selectedSourceId)) setSelectedSourceId(defaultSourceId);
  }, [defaultSourceId, selectedSourceId, sourceOptions]);
  const selectedSource = sourceOptions.find(option => option.id === selectedSourceId) || allSourceOptions.find(option => option.id === selectedSourceId) || null;
  const rows = moduleKsbMapRows(module, sourceLabels, selectedSource, selectedSource?.id === defaultSourceId);
  const filteredRows = useMemo(() => {
    const search = query.trim().toLowerCase();
    return rows.filter(row => {
      const matchesSearch = !search || [
        row.code,
        row.description,
        row.source,
        row.applied ? 'mapped applied used' : 'not mapped unused',
        ...row.locations,
      ].some(value => String(value || '').toLowerCase().includes(search));
      return matchesSearch;
    });
  }, [query, rows]);
  const groups = [
    { key: 'K' as const, title: 'Knowledge', icon: 'ri-book-open-line', rows: filteredRows.filter(row => row.code.toUpperCase().startsWith('K')) },
    { key: 'S' as const, title: 'Skills', icon: 'ri-tools-line', rows: filteredRows.filter(row => row.code.toUpperCase().startsWith('S')) },
    { key: 'B' as const, title: 'Behaviours', icon: 'ri-user-heart-line', rows: filteredRows.filter(row => row.code.toUpperCase().startsWith('B')) },
  ];
  const visiblePlacementCount = filteredRows.reduce((total, row) => total + row.placements.length, 0);
  const visibleWeight = filteredRows.reduce((total, row) => total + row.weight, 0);
  const visibleOtjh = uniquePlacementOtjh(filteredRows);
  // The heatmap is the way in — it answers "where in this module is this
  // taught?" at a glance, the same question the programme heatmap answers one
  // level up. The card view is kept for the per-placement OTJH and points
  // breakdown the matrix has no room for.
  const [view, setView] = useState<'heatmap' | 'cards'>('heatmap');
  const columns = useMemo(() => moduleKsbHeatmapColumns(module), [module]);
  const weekCount = module.weekStructure.length;
  const coveredWeeks = useMemo(() => {
    const touched = new Set<string>();
    filteredRows.forEach(row => {
      row.placements.forEach(placement => {
        if (placement.columnKey && placement.columnKey !== MODULE_KSB_COLUMN) touched.add(placement.columnKey);
      });
    });
    return touched.size;
  }, [filteredRows]);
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
  const dialog = (
    <div role="dialog" aria-modal="true" aria-labelledby="module-ksb-map-title" className="fixed inset-0 z-[110] flex items-center justify-center bg-black/45 p-4 backdrop-blur-sm" onClick={onClose}>
      <div className="flex max-h-[88vh] w-full max-w-7xl flex-col overflow-hidden rounded-2xl bg-background-50 shadow-2xl" onClick={event => event.stopPropagation()}>
        <div className="border-b border-background-200 bg-primary-950 px-5 py-4 text-white">
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0">
              <p className="text-[10px] font-bold uppercase tracking-wide text-white/60">KSB Coverage</p>
              <h3 id="module-ksb-map-title" className="mt-1 truncate text-base font-heading font-bold text-white">{module.title}</h3>
              <p className="mt-1 text-[11px] font-semibold text-white/70">Applied KSBs, placement, weight and OTJH for this module.</p>
            </div>
            <button type="button" aria-label="Close module KSB review" onClick={onClose} className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-white/10 text-white transition-smooth hover:bg-white/20">
              <AppIcon className="ri-close-line"></AppIcon>
            </button>
          </div>
        </div>
        <div className="border-b border-background-200 bg-background-50 px-5 py-3">
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-[300px_minmax(260px,1fr)_auto] xl:items-end">
            <div className="block">
              <span className="mb-1 block text-[9px] font-bold uppercase tracking-wide text-foreground-400">KSB source</span>
              <div className="flex min-h-10 w-full items-center rounded-lg border border-background-200 bg-background-100 px-3 py-2">
                {selectedSource ? (
                  <div className="min-w-0">
                    <p className="truncate text-[12px] font-bold text-foreground-950">{selectedSource.title}</p>
                    <p className="mt-0.5 truncate text-[11px] font-medium text-foreground-500">{selectedSource.subtitle}</p>
                  </div>
                ) : (
                  <span className="text-[12px] font-semibold text-foreground-500">No applied KSB sources</span>
                )}
              </div>
            </div>
            <div className="relative">
              <AppIcon className="ri-search-line absolute left-3 top-1/2 -translate-y-1/2 text-foreground-400 text-sm"></AppIcon>
              <input value={query} onChange={event => setQuery(event.target.value)} placeholder="Search code, description, week or component..." className="h-10 w-full rounded-lg border border-background-200 bg-background-100 pl-9 pr-3 text-[12px] text-foreground-900 outline-none transition-smooth focus:border-primary-300 focus:bg-background-50" />
            </div>
            <div className="grid grid-cols-3 gap-2">
              <KsbCoverageMetric label="KSBs" value={String(filteredRows.length)} />
              <KsbCoverageMetric label="Placements" value={String(visiblePlacementCount)} />
              <KsbCoverageMetric label="OTJH" value={formatKsbOtjh(visibleOtjh)} />
            </div>
          </div>
          <div className="mt-3 flex flex-wrap gap-2 text-[10px] font-bold text-foreground-500">
            <span className="rounded-md border border-background-200 bg-background-100 px-2 py-1">Mapped weight: {formatKsbWeight(visibleWeight)}</span>
            <span className="rounded-md border border-background-200 bg-background-100 px-2 py-1">Applied KSBs only</span>
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-5">
          {rows.length ? (
            <div className="space-y-4">
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
                {groups.map(group => (
                  <ModuleKsbGroupPanel key={group.key} group={group} />
                ))}
              </div>
            </div>
          ) : (
            <div className="rounded-2xl border border-dashed border-background-300 bg-background-100 p-8 text-center">
              <AppIcon className="ri-node-tree text-3xl text-foreground-300"></AppIcon>
              <p className="mt-2 text-[13px] font-bold text-foreground-700">No applied KSBs for this source</p>
              <p className="mt-1 text-[12px] text-foreground-500">Choose another source or use Edit mappings to attach KSBs to weeks or components.</p>
            </div>
          )}
        </div>
        <div className="flex flex-col gap-3 border-t border-background-200 bg-background-50 px-5 py-4 sm:flex-row sm:items-center sm:justify-end">
          <button type="button" onClick={onClose} className="rounded-lg border border-background-200 bg-background-50 px-4 py-2 text-[12px] font-semibold text-foreground-700 transition-smooth hover:bg-background-100">
            Close
          </button>
          <button type="button" onClick={onBuild} className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-primary-500 px-4 py-2 text-[12px] font-bold text-white transition-smooth hover:bg-primary-600">
            <AppIcon className="ri-hammer-line"></AppIcon>
            Edit mappings
          </button>
        </div>
      </div>
    </div>
  );
  return typeof document === 'undefined' ? dialog : createPortal(dialog, document.body);
}

function ProgrammeKsbMapModal({ programmeName, modules, sourceLabels, onClose }: {
  programmeName: string;
  modules: ModuleBuilderListItem[];
  sourceLabels: Record<string, string>;
  onClose: () => void;
}) {
  const [query, setQuery] = useState('');
  const rows = useMemo(() => programmeKsbMapRows(modules, sourceLabels, programmeName), [modules, programmeName, sourceLabels]);
  const filteredRows = useMemo(() => {
    const search = query.trim().toLowerCase();
    return rows.filter(row => {
      if (!search) return true;
      return [
        row.code,
        row.description,
        row.source,
        ...row.locations,
      ].some(value => String(value || '').toLowerCase().includes(search));
    });
  }, [query, rows]);
  const groups = [
    { key: 'K' as const, title: 'Knowledge', icon: 'ri-book-open-line', rows: filteredRows.filter(row => row.code.toUpperCase().startsWith('K')) },
    { key: 'S' as const, title: 'Skills', icon: 'ri-tools-line', rows: filteredRows.filter(row => row.code.toUpperCase().startsWith('S')) },
    { key: 'B' as const, title: 'Behaviours', icon: 'ri-user-heart-line', rows: filteredRows.filter(row => row.code.toUpperCase().startsWith('B')) },
  ];

  return (
    <div className="fixed inset-0 z-[88] flex items-center justify-center bg-black/45 p-4 backdrop-blur-sm" onClick={onClose}>
      <div className="flex max-h-[88vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl bg-background-50 shadow-2xl" onClick={event => event.stopPropagation()}>
        <div className="border-b border-background-200 bg-primary-950 px-5 py-4 text-white">
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0">
              <p className="text-[10px] font-bold uppercase tracking-wide text-white/60">Programme KSB Coverage</p>
              <h3 className="mt-1 truncate text-base font-heading font-bold text-white">{programmeName}</h3>
              <p className="mt-1 text-[11px] font-semibold text-white/70">Applied KSBs across {modules.length} module{modules.length === 1 ? '' : 's'} in this programme.</p>
            </div>
            <button onClick={onClose} className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-white/10 text-white transition-smooth hover:bg-white/20">
              <AppIcon className="ri-close-line"></AppIcon>
            </button>
          </div>
        </div>
        <div className="border-b border-background-200 bg-background-50 px-5 py-3">
          <div className="relative">
            <AppIcon className="ri-search-line absolute left-3 top-1/2 -translate-y-1/2 text-foreground-400 text-sm"></AppIcon>
            <input value={query} onChange={event => setQuery(event.target.value)} placeholder="Search code, source, module, week or component..." className="h-10 w-full rounded-lg border border-background-200 bg-background-100 pl-9 pr-3 text-[12px] text-foreground-900 outline-none transition-smooth focus:border-primary-300 focus:bg-background-50" />
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-5">
          {rows.length ? (
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
              {groups.map(group => (
                <ModuleKsbGroupPanel key={group.key} group={group} />
              ))}
            </div>
          ) : (
            <div className="rounded-2xl border border-dashed border-background-300 bg-background-100 p-8 text-center">
              <AppIcon className="ri-node-tree text-3xl text-foreground-300"></AppIcon>
              <p className="mt-2 text-[13px] font-bold text-foreground-700">No detailed KSB mappings in this programme</p>
              <p className="mt-1 text-[12px] text-foreground-500">Add KSB mappings to weeks or components to see programme coverage here.</p>
            </div>
          )}
        </div>
        <div className="flex items-center justify-end border-t border-background-200 bg-background-50 px-5 py-4">
          <button type="button" onClick={onClose} className="rounded-lg border border-background-200 bg-background-50 px-4 py-2 text-[12px] font-semibold text-foreground-700 transition-smooth hover:bg-background-100">
            Close
          </button>
        </div>
      </div>
    </div>
  );
}

function ModuleKsbGroupPanel({ group }: {
  group: { key: 'K' | 'S' | 'B'; title: string; icon: string; rows: ModuleKsbMapRow[] };
}) {
  const tone = ksbVisualTone(group.key);
  const placementCount = group.rows.reduce((total, row) => total + row.placements.length, 0);
  const groupOtjh = uniquePlacementOtjh(group.rows);
  return (
    <section className={`flex min-h-0 flex-col rounded-xl border border-l-4 bg-background-100/35 ${tone.row}`}>
      <div className="border-b border-background-200 px-4 py-3">
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <span className={`grid h-9 w-9 place-items-center rounded-lg ${tone.iconClass}`}>
              <AppIcon className={`${group.icon} text-sm`}></AppIcon>
            </span>
            <div>
              <h4 className="text-[12px] font-black uppercase text-foreground-800">{group.title}</h4>
              <p className="mt-0.5 text-[10px] font-semibold text-foreground-400">{placementCount} placement{placementCount === 1 ? '' : 's'} - {formatKsbOtjh(groupOtjh)} OTJH</p>
            </div>
          </div>
          <span className={`rounded-full px-2.5 py-1 text-[11px] font-black ${tone.badgeClass}`}>{group.rows.length}</span>
        </div>
      </div>
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
        {group.rows.map(row => (
          <ModuleKsbMapCard key={row.code} row={row} />
        ))}
        {!group.rows.length && <p className="rounded-xl border border-dashed border-background-300 bg-background-50 px-3 py-8 text-center text-[11px] font-semibold text-foreground-400">None mapped.</p>}
      </div>
    </section>
  );
}

function ModuleKsbMapCard({ row }: { row: ModuleKsbMapRow }) {
  const kind = row.code.toUpperCase().slice(0, 1);
  const tone = ksbVisualTone(kind);
  const totalOtjh = row.placements.reduce((total, placement) => total + Number(placement.otjh || 0), 0);
  const totalPoints = row.placements.reduce((total, placement) => total + Number(placement.points || 0), 0);
  return (
    <article className={`rounded-xl border bg-background-50 p-3 shadow-sm transition-smooth hover:border-primary-200 hover:shadow-md ${tone.selectedRow}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className={`rounded-lg border px-2.5 py-1 text-[12px] font-black ${ksbCodeChipClass(row.code)}`}>{row.code}</span>
            <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${row.applied ? 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-100' : 'bg-slate-100 text-slate-500 ring-1 ring-slate-200'}`}>{row.applied ? `${row.placements.length} place${row.placements.length === 1 ? '' : 's'}` : 'Not mapped'}</span>
            {row.classificationLabels.map(label => <span key={label} className="rounded-full bg-background-100 px-2 py-0.5 text-[9px] font-bold text-foreground-500">{label}</span>)}
          </div>
        </div>
        <span className={`shrink-0 rounded-full px-2.5 py-1 text-[10px] font-black ${row.applied ? ksbCodeChipClass(row.code) : 'bg-slate-100 text-slate-500 ring-1 ring-slate-200'}`}>{formatKsbWeight(row.weight)}</span>
      </div>
      <p className="mt-2 line-clamp-3 text-[12px] font-medium leading-relaxed text-foreground-700">{row.description || 'No description available.'}</p>
      <div className="mt-3 grid grid-cols-3 gap-2">
        <KsbCoverageMetric label="Weight" value={formatKsbWeight(row.weight)} compact />
        <KsbCoverageMetric label="OTJH" value={formatKsbOtjh(totalOtjh)} compact />
        <KsbCoverageMetric label="Points" value={String(totalPoints)} compact />
      </div>
      <div className="mt-3 space-y-2">
        {row.applied ? <div>
          <p className="mb-1 flex items-center gap-1 text-[8px] font-black uppercase text-foreground-400">
            <AppIcon className="ri-map-pin-line text-[10px]"></AppIcon>
            Applied in
          </p>
          <div className="space-y-1.5">
            {row.placements.map(placement => (
              <div key={`${placement.scope}:${placement.label}`} className="grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-2 rounded-lg border border-background-200 bg-background-100 px-2.5 py-2">
                <div className="min-w-0">
                  <p className="truncate text-[10px] font-black text-foreground-800">{placement.label}</p>
                  <p className="mt-0.5 text-[8px] font-bold uppercase text-foreground-400">{placement.scope}</p>
                </div>
                <span className="rounded-md bg-background-50 px-2 py-1 text-[9px] font-black text-emerald-700">{formatKsbOtjh(placement.otjh)}</span>
                <span className="rounded-md bg-background-50 px-2 py-1 text-[9px] font-black text-foreground-600">{placement.points} pts</span>
              </div>
            ))}
          </div>
        </div> : (
          <div className="rounded-lg border border-dashed border-background-300 bg-background-50 px-2.5 py-2 text-[10px] font-bold text-foreground-400">
            Not applied to any week or component yet.
          </div>
        )}
      </div>
    </article>
  );
}

/**
 * The module-scope answer to the programme's KSB heatmap. Same question asked
 * one level down: the programme matrix puts a module in every column, so this
 * one puts a week there, with the module's own mappings pinned in the first
 * column. Rows stay grouped by Knowledge / Skills / Behaviours, because a
 * flat alphabetical list of forty codes is what made the old panel view hard to
 * read in the first place.
 */
function ModuleKsbHeatmapMatrix({ columns, groups, onBuild }: {
  columns: ReturnType<typeof moduleKsbHeatmapColumns>;
  groups: { key: 'K' | 'S' | 'B'; title: string; icon: string; rows: ModuleKsbMapRow[] }[];
  onBuild: () => void;
}) {
  // Weeks are narrow because a week column only ever holds a count; the KSB and
  // the trail are what need room. Everything scrolls inside the box rather than
  // pushing the modal, so the header stays put while a 40-week module is read.
  const gridTemplateColumns = `minmax(230px, 1.1fr) repeat(${columns.length}, minmax(60px, 72px)) minmax(96px, 0.4fr) minmax(220px, 1fr)`;
  const visibleGroups = groups.filter(group => group.rows.length);

  return (
    <div className="max-h-[58vh] overflow-auto rounded-2xl border border-background-200 bg-background-50 shadow-sm">
      <div className="min-w-[900px]">
        <div className="sticky top-0 z-30 grid items-end gap-2 border-b border-background-200 bg-background-100 px-4 py-3" style={{ gridTemplateColumns }}>
          {/* Frozen both ways, the same way the programme matrix does it: the
              column heads must survive scrolling down and the KSB column must
              survive scrolling right, or a cell loses the row it belongs to. */}
          <span className="sticky left-0 z-10 -ml-4 bg-background-100 pl-4 text-[10px] font-bold uppercase text-foreground-400 shadow-[6px_0_8px_-8px_rgba(15,23,42,0.35)]">KSB outcome</span>
          {columns.map(column => (
            <span
              key={column.key}
              title={column.label}
              className={`truncate text-center text-[10px] font-bold uppercase ${column.isModule ? 'text-sky-700' : 'text-foreground-400'}`}
            >
              {column.short}
            </span>
          ))}
          <span className="text-center text-[10px] font-bold uppercase text-foreground-400">Weight</span>
          <span className="text-[10px] font-bold uppercase text-foreground-400">Taught in</span>
        </div>
        <div className="divide-y divide-background-200">
          {visibleGroups.map(group => (
            <div key={group.key}>
              <div className="sticky top-[45px] z-20 flex items-center gap-2 border-b border-background-200 bg-background-100/95 px-4 py-1.5 backdrop-blur-sm">
                <AppIcon className={`${group.icon} text-[12px] text-foreground-500`}></AppIcon>
                <span className="text-[10px] font-black uppercase tracking-wide text-foreground-600">{group.title}</span>
                <span className={`rounded-full px-2 py-0.5 text-[9px] font-black ${ksbVisualTone(group.key).badgeClass}`}>{group.rows.length}</span>
              </div>
              <div className="divide-y divide-background-200">
                {group.rows.map(row => (
                  <ModuleKsbHeatmapRow key={`${row.code}-${row.source}`} row={row} columns={columns} />
                ))}
              </div>
            </div>
          ))}
          {!visibleGroups.length && (
            <div className="px-4 py-10 text-center">
              <p className="text-[12px] font-bold text-foreground-600">Nothing matches that search.</p>
              <button type="button" onClick={onBuild} className="mt-2 text-[11px] font-bold text-primary-600 underline-offset-2 hover:underline">
                Open Edit mappings
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function ModuleKsbHeatmapRow({ row, columns }: {
  row: ModuleKsbMapRow;
  columns: ReturnType<typeof moduleKsbHeatmapColumns>;
}) {
  const cells = moduleKsbRowCells(row);
  const kind = row.code.toUpperCase().slice(0, 1);
  const tone = ksbVisualTone(kind);
  const gridTemplateColumns = `minmax(230px, 1.1fr) repeat(${columns.length}, minmax(60px, 72px)) minmax(96px, 0.4fr) minmax(220px, 1fr)`;
  const touchedColumns = columns.filter(column => (cells.get(column.key) || []).length);
  const totalOtjh = row.placements.reduce((total, placement) => total + Number(placement.otjh || 0), 0);

  return (
    // Opaque, because the frozen first cell inherits this background to hide the
    // week cells sliding underneath it.
    <div className="grid items-stretch gap-2 bg-background-50 px-4 py-2.5 transition-smooth hover:bg-background-100" style={{ gridTemplateColumns }}>
      <div className="sticky left-0 z-10 -ml-4 min-w-0 bg-inherit pl-4 shadow-[6px_0_8px_-8px_rgba(15,23,42,0.35)]">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className={`rounded-lg border px-2 py-0.5 text-[11px] font-black ${ksbCodeChipClass(row.code)}`}>{row.code}</span>
          <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${tone.badgeClass}`}>{tone.label}</span>
          {row.source && <span className="truncate rounded-full bg-background-100 px-2 py-0.5 text-[9px] font-bold text-foreground-500">{row.source}</span>}
        </div>
        <p className="mt-1 line-clamp-2 text-[11px] font-medium leading-relaxed text-foreground-700">{row.description || 'No description available.'}</p>
      </div>
      {columns.map(column => (
        <ModuleKsbHeatCell key={column.key} column={column} placements={cells.get(column.key) || []} />
      ))}
      <div className="flex flex-col items-center justify-center gap-0.5">
        <span className={`rounded-full px-2 py-0.5 text-[11px] font-black ${ksbCodeChipClass(row.code)}`}>{formatKsbWeight(row.weight)}</span>
        <span className="text-[9px] font-semibold text-foreground-400">{formatKsbOtjh(totalOtjh)} · {row.placements.length} place{row.placements.length === 1 ? '' : 's'}</span>
      </div>
      <div className="flex min-w-0 flex-wrap content-start items-start gap-1">
        {touchedColumns.map(column => {
          const placements = cells.get(column.key) || [];
          const components = placements.filter(placement => placement.detail).map(placement => placement.detail);
          return (
            <span
              key={column.key}
              title={components.length ? `${column.label}: ${components.join(', ')}` : `${column.label}: mapped at ${placements[0]?.scope.toLowerCase()} level`}
              className="inline-flex max-w-full items-center gap-1 truncate rounded-md border border-background-200 bg-background-100 px-1.5 py-0.5 text-[9px] font-bold text-foreground-600"
            >
              <AppIcon className={`${column.isModule ? 'ri-stack-line' : 'ri-calendar-check-line'} text-[10px]`}></AppIcon>
              <span className="truncate">{column.short}{components.length ? ` · ${components[0]}` : ''}{components.length > 1 ? ` +${components.length - 1}` : ''}</span>
            </span>
          );
        })}
        {!touchedColumns.length && <span className="text-[9px] font-bold text-foreground-300">Not placed</span>}
      </div>
    </div>
  );
}

function ModuleKsbHeatCell({ column, placements }: {
  column: ReturnType<typeof moduleKsbHeatmapColumns>[number];
  placements: ModuleKsbPlacement[];
}) {
  const count = placements.length;
  // A week can hold the KSB at week level and again on its components; saying
  // which is what tells an author whether the teaching is actually placed.
  const scopes = Array.from(new Set(placements.map(placement => placement.scope)));
  const title = count
    ? `${column.label} — ${placements.map(placement => placement.label).join(', ')}`
    : `${column.label} — not mapped`;
  return (
    <div
      title={title}
      className={`grid min-h-11 place-items-center rounded-lg border text-[11px] font-black ${moduleKsbHeatCellClass(count, column.isModule)}`}
    >
      {count ? (
        <span className="flex flex-col items-center leading-none">
          <span>{count}</span>
          <span className="mt-0.5 text-[8px] font-bold uppercase opacity-80">{scopes.includes('Component') ? 'comp' : scopes[0].toLowerCase()}</span>
        </span>
      ) : (
        <span className="text-[10px] font-bold">·</span>
      )}
    </div>
  );
}

function ModuleKsbHeatmapLegend({ weekCount }: { weekCount: number }) {
  return (
    <div className="mb-3 flex flex-col gap-3 rounded-xl border border-background-200 bg-background-50 px-4 py-2.5 lg:flex-row lg:items-center lg:justify-between">
      <div className="flex flex-wrap items-center gap-2">
        {(['K', 'S', 'B'] as const).map(key => {
          const tone = ksbVisualTone(key);
          return (
            <span key={key} className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[10px] font-bold ${tone.badgeClass}`}>
              <AppIcon className={`${tone.icon} text-[11px]`}></AppIcon>
              {tone.label}
            </span>
          );
        })}
      </div>
      <div className="flex flex-wrap items-center gap-2 text-[10px] font-semibold text-foreground-500">
        <span>Placements per week</span>
        <span className="grid h-5 w-8 place-items-center rounded border border-primary-100 bg-primary-50 text-primary-700">1</span>
        <span className="grid h-5 w-8 place-items-center rounded border border-primary-300 bg-primary-200 text-primary-900">2</span>
        <span className="grid h-5 w-8 place-items-center rounded border border-primary-500 bg-primary-600 text-white">3+</span>
        <span className="grid h-5 w-14 place-items-center rounded border border-sky-200 bg-sky-50 text-[9px] text-sky-800">Module</span>
        <span className="ml-1 text-foreground-400">{weekCount} week{weekCount === 1 ? '' : 's'} across the columns; weight is the mapping total, not a per-week split</span>
      </div>
    </div>
  );
}

function KsbCoverageMetric({ label, value, compact = false }: { label: string; value: string; compact?: boolean }) {
  return (
    <div className={`rounded-lg border border-background-200 bg-background-100 ${compact ? 'px-2 py-1.5' : 'min-w-20 px-3 py-2'}`}>
      <p className="text-[8px] font-black uppercase text-foreground-400">{label}</p>
      <p className={`${compact ? 'text-[11px]' : 'text-[13px]'} mt-0.5 font-black text-foreground-900`}>{value}</p>
    </div>
  );
}

/**
 * A catalogue fact with the word for what it is next to it. A bare value —
 * "Test-Zyad", "Sept 2026 / Group A", a date range — reads as an unexplained
 * string to anyone who did not author the module, so the card names the field
 * rather than leaving the reader to infer it from position.
 */
function ModuleFactPill({ icon, label, value, tone = 'default' }: { icon: string; label: string; value: string; tone?: 'default' | 'accent' | 'muted' }) {
  const classes = tone === 'accent'
    ? 'border-primary-100 bg-primary-50 text-primary-700'
    : tone === 'muted'
      ? 'border-background-200 bg-background-100 text-foreground-400'
      : 'border-background-200 bg-background-100 text-foreground-700';
  const iconClass = tone === 'accent' ? 'text-primary-600' : tone === 'muted' ? 'text-foreground-400' : 'text-primary-600';
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[10px] ${classes}`}
      title={`${label}: ${value}`}
    >
      <AppIcon className={`${icon} text-[11px] ${iconClass}`}></AppIcon>
      <span className="font-bold uppercase tracking-wide opacity-70">{label}</span>
      <span className="font-semibold">{value}</span>
    </span>
  );
}

type FactTone = 'default' | 'accent' | 'muted' | 'warning' | 'positive' | 'info';

const FACT_TONE_CLASSES: Record<FactTone, string> = {
  default: 'border-background-200 bg-background-50 text-foreground-700',
  accent: 'border-primary-100 bg-primary-50 text-primary-800',
  muted: 'border-background-200 bg-background-100 text-foreground-400',
  warning: 'border-amber-200 bg-amber-50 text-amber-700',
  positive: 'border-emerald-200 bg-emerald-50 text-emerald-700',
  info: 'border-sky-200 bg-sky-50 text-sky-700',
};

/**
 * The same labelled fact as a badge, for the delivery rows under the card.
 *
 * `value` stays the plain text of the fact even when `children` render it, so
 * the hover title still reads the whole fact in one line.
 */
function ModuleFact({ icon, label, value, tone = 'default', title, children }: {
  icon: string;
  label: string;
  value: string;
  tone?: FactTone;
  title?: string;
  /** A richer rendering of the same `value` — links, for instance. */
  children?: ReactNode;
}) {
  return (
    <span
      className={`${catalogueStyles.deliveryFact} ${FACT_TONE_CLASSES[tone]} ${label === 'Runs' ? catalogueStyles.deliveryHighlight : ''}`}
      data-fact={label}
      title={title || `${label}: ${value}`}
    >
      <AppIcon className={`${icon} text-[12px] opacity-70`}></AppIcon>
      <span className="text-[9px] font-bold uppercase tracking-wide opacity-70">{label}</span>
      <span className={label === 'Teams' ? catalogueStyles.teamsStatus : 'font-bold'} data-tone={label === 'Teams' ? tone : undefined}>{children || value}</span>
    </span>
  );
}

/**
 * The delivery's cohort and group, each one a link to that record's own
 * workspace with its edit drawer open.
 *
 * A reader who notices the wrong group or the wrong cohort dates here wants to
 * correct them, and both are edited on their own page — this card never becomes
 * a second place to edit them. A part without an id stays plain text: there is
 * nothing to open.
 */
function DeliveryScopeValue({ usage }: { usage: ModuleDeliveryUsage }) {
  const cohort = cleanModuleMeta(usage.cohort);
  const group = cleanModuleMeta(usage.group);
  if (!cohort && !group) return <span className={catalogueStyles.scopePart}><span className={catalogueStyles.scopeLabel}>Cohort / group</span><span>{formatDeliveryUsage(usage)}</span></span>;
  const cohortId = String(usage.cohortId || '').trim();
  const groupId = String(usage.groupId || '').trim();
  const linkClass = 'rounded-sm underline decoration-dotted underline-offset-2 transition-smooth hover:decoration-solid hover:text-primary-900 focus:outline-none focus:ring-2 focus:ring-primary-300';
  return (
    <span className={catalogueStyles.scopeValues}>
      {cohort && <span className={catalogueStyles.scopePart}>
        <span className={catalogueStyles.scopeLabel}>Cohort</span>
        {cohortId ? (
          <Link
            to={workspaceEditPath(`/curriculum/cohorts/${encodeURIComponent(cohortId)}`)}
            className={linkClass}
            title={`Open ${cohort} and edit this cohort`}
          >
            {cohort}
          </Link>
        ) : (
          <span title={cohort}>{cohort}</span>
        )}
      </span>}
      {group && <span className={catalogueStyles.scopePart}>
        <span className={catalogueStyles.scopeLabel}>Group</span>
        {groupId ? (
          <Link
            to={workspaceEditPath(namedCurriculumWorkspacePath('groups', groupId, group))}
            className={linkClass}
            title={`Open ${group} and edit this group`}
          >
            {group}
          </Link>
        ) : (
          <span title={group}>{group}</span>
        )}
      </span>}
    </span>
  );
}

function ModuleMetricPill({ icon, value, label, tone = 'default' }: { icon: string; value: string; label: string; tone?: 'default' | 'muted' }) {
  const classes = tone === 'muted'
    ? 'border-amber-200 bg-amber-50 text-amber-700'
    : 'border-background-200 bg-background-50 text-foreground-600';
  return (
    <span role="group" aria-label={`${value} ${label}`} className={`${catalogueStyles.metric} ${icon === 'ri-time-line' ? catalogueStyles.hours : ''} ${classes}`}>
      <AppIcon className={`${icon} text-[11px]`}></AppIcon>
      <span><strong>{value}</strong><span>{label}</span></span>
    </span>
  );
}

function BuilderStatChip({ icon, label, value }: { icon: string; label: string; value: number }) {
  return (
    <div className={catalogueStyles.summaryStat}>
      <AppIcon className={icon}></AppIcon>
      <div><strong>{value}</strong><span>{label}</span></div>
    </div>
  );
}

/**
 * Which deliveries run this module: one row per cohort/group, because the same
 * authored module can run for several groups on different dates.
 *
 * The row is a compact facts line; the named Open delivery action lives with
 * the other module actions so it is visible before the reader scans details.
 *
 * Staffing is deliberately not shown here: the tutor is changed on the delivery
 * this row opens, where the clash check and the assignment notification live.
 */
function ModuleDeliveryRows({ module, teamsSummary, expectedSessions }: {
  module: ModuleBuilderListItem;
  teamsSummary?: CurriculumTeamsMeetingSummary;
  /** The module's own calendar session count. A delivery only earns a chip when its count disagrees. */
  expectedSessions: number;
}) {
  if (module.isFreeCourse) return <p className="mt-3 text-[11px] font-semibold text-foreground-500">Independent course. Assign learners directly; their existing programme and group stay unchanged.</p>;
  const usages = module.deliveryUsages || [];
  if (!usages.length) {
    return (
      <p className="mt-3 rounded-lg border border-dashed border-background-300 bg-background-100/70 px-3 py-2 text-[11px] font-semibold text-foreground-500">
        Not attached to a delivery yet. Add it to a group from New module to give it a cohort, tutor and dates.
      </p>
    );
  }
  const teams = teamsMeetingLabel(teamsSummary);
  const rowClasses = catalogueStyles.deliveryRow;
  return (
    <div className={catalogueStyles.deliveryRows}>
      {usages.map(usage => {
        const sessions = usage.sessions || 0;
        const facts = (
          <>
            <span className={`${catalogueStyles.deliveryScope} ${catalogueStyles.deliveryHighlight}`} title={`Cohort / group: ${formatDeliveryUsage(usage)}`}>
              <DeliveryScopeValue usage={usage} />
            </span>
            <ModuleFact
              icon="ri-calendar-event-line"
              label="Runs"
              value={`${formatDateLabel(usage.startDate)} – ${formatDateLabel(usage.endDate)}`}
            />
            <span className={catalogueStyles.meetingFacts}>
              <ModuleFact
                icon="ri-vidicon-line"
                label="Teams"
                value={teams.text}
                tone={teams.tone}
              />
              {sessions > 0 && sessions !== expectedSessions && (
                <ModuleFact
                  icon="ri-calendar-2-line"
                  label="Sessions"
                  value={String(sessions)}
                  tone="warning"
                  title={`Sessions: ${sessions} in this delivery, which differs from the module plan`}
                />
              )}
            </span>
          </>
        );
        if (!usage.deliveryModuleId) {
          return <div key={usage.id} className={rowClasses}>{facts}</div>;
        }
        return (
          <div
            key={usage.id}
            className={rowClasses}
          >
            {facts}
          </div>
        );
      })}
    </div>
  );
}

function hasAnyKsbMappings(module: ModuleCatalogueItem) {
  return Boolean(
    module.moduleKsbMappings.length ||
    module.weekStructure.some(week => week.ksbMappings.length || week.components.some(component => component.ksbMappings.length)),
  );
}

function mergeKsbStructureForReview(base: ModuleBuilderListItem, remote: ModuleCatalogueItem): ModuleBuilderListItem {
  const remoteHasMappings = hasAnyKsbMappings(remote);
  return {
    ...base,
    ...remote,
    moduleKsbMappings: remote.moduleKsbMappings.length ? remote.moduleKsbMappings : base.moduleKsbMappings,
    deliveryUsages: base.deliveryUsages,
    ksbProfileSourceId: remote.ksbProfileSourceId || base.ksbProfileSourceId,
    weekStructure: remoteHasMappings ? remote.weekStructure : (remote.weekStructure.length ? remote.weekStructure : base.weekStructure),
  };
}

function buildMasterModuleList(remoteModules: ModuleCatalogueItem[], localModules: ModuleCatalogueItem[]): ModuleBuilderListItem[] {
  const masters = new Map<string, ModuleBuilderListItem>();

  remoteModules.forEach(module => {
    const key = moduleDefinitionKey(module);
    const usage = moduleDeliveryUsage(module);
    const existing = masters.get(key);
    if (!existing) {
      masters.set(key, {
        ...module,
        deliveryUsages: usage ? [usage] : [],
      });
      return;
    }

    const preferred = preferMasterModule(existing, module);
    masters.set(key, {
      ...preferred,
      deliveryUsages: uniqueDeliveryUsages([...(existing.deliveryUsages || []), ...(usage ? [usage] : [])]),
    });
  });

  localModules.forEach(module => {
    const key = moduleDefinitionKey(module);
    const existing = masters.get(key);
    if (!existing) {
      masters.set(key, { ...module, deliveryUsages: [] });
      return;
    }
    const preferred = preferMasterModule(existing, module);
    masters.set(key, {
      ...preferred,
      deliveryUsages: existing.deliveryUsages || [],
    });
  });

  return Array.from(masters.values()).sort(sortCatalogueOptionsForPicker);
}

function moduleDefinitionKey(module: ModuleCatalogueItem) {
  const canonicalId = cleanModuleMeta(module.catalogueId || module.sourceModule?.moduleCatalogueId || module.sourceModule?.moduleId);
  if (canonicalId) return `catalogue::${canonicalId}`;
  const title = cleanModuleMeta(module.title).toLowerCase();
  const programme = cleanModuleMeta(module.programmeName).toLowerCase();
  if (!module.sourceModule) return `local::${programme}::${title || module.catalogueId}`;
  return `${programme || 'programme'}::${title || module.catalogueId}`;
}

/** Every identifier the selected programme answers to: name, id, source id, standard. */
function programmeFilterKeys(programmeName: string, programmes: CurriculumProgramme[]) {
  const selected = programmes.find(programme => normaliseDeepLinkValue(programme.name) === normaliseDeepLinkValue(programmeName));
  return [
    programmeName,
    selected?.name,
    selected?.id,
    selected?.sourceId,
    selected?.standard,
  ].map(normaliseDeepLinkValue).filter(Boolean);
}

function usageMatchesProgrammeFilter(usage: ModuleDeliveryUsage, programmeName: string, programmes: CurriculumProgramme[]) {
  return recordMatchesProgrammeFilter(usage.programme, usage.programmeId, programmeName, programmes);
}

/**
 * The same programme test for a stored cohort or group, which carries its
 * programme under the same two fields a delivery does.
 */
function recordMatchesProgrammeFilter(programme: string | undefined, programmeId: string | undefined, programmeName: string, programmes: CurriculumProgramme[]) {
  if (programmeName === 'All') return true;
  const selectedKeys = programmeFilterKeys(programmeName, programmes);
  return [programme, programmeId]
    .map(normaliseDeepLinkValue)
    .filter(Boolean)
    .some(key => selectedKeys.includes(key));
}

/**
 * The value a cohort / group filter carries. The id is preferred so a deep link
 * from a Cohort or Group workspace lands exactly; the name is the fallback for
 * deliveries the backend never gave an id.
 */
function deliveryFilterValue(id?: string, name?: string) {
  return String(id || '').trim() || String(name || '').trim();
}

/** Empty means "all". A set filter matches either the delivery's id or its name. */
function deliveryFilterMatches(filter: string, id?: string, name?: string) {
  const key = normaliseDeepLinkValue(filter);
  if (!key) return true;
  return [id, name].map(normaliseDeepLinkValue).filter(Boolean).includes(key);
}

function teamsMeetingLabel(summary?: CurriculumTeamsMeetingSummary): { text: string; tone: FactTone } {
  // The row prints the field name, so the value says only what the state is.
  if (!summary) return { text: 'Not created', tone: 'muted' };
  if (summary.upcomingCount > 0) return { text: `${summary.upcomingCount} upcoming`, tone: 'positive' };
  if (summary.occurrenceCount > 0) return { text: `${summary.occurrenceCount} held`, tone: 'default' };
  return { text: 'Scheduled', tone: 'info' };
}

function moduleBelongsToProgrammeFilter(module: ModuleBuilderListItem, programmeName: string, programmes: CurriculumProgramme[]) {
  const selectedKeys = programmeFilterKeys(programmeName, programmes);
  const moduleKeys = [
    module.programmeName,
    module.programmeId,
    module.sourceModule?.programme,
    module.sourceModule?.programmeId,
    ...(module.deliveryUsages || []).flatMap(usage => [usage.programme, usage.programmeId]),
  ].map(normaliseDeepLinkValue).filter(Boolean);
  return moduleKeys.some(key => selectedKeys.includes(key));
}

/**
 * The stand-ins `curriculumModuleToCatalogue` stamps on a module that carries no
 * programme of its own: `programmeId: 'programme'`, `programmeName: 'Unassigned
 * programme'`. They are label text for the row, never an identity, so the
 * visibility check must not read them as a programme the module claims.
 */
const UNASSIGNED_PROGRAMME_KEYS = new Set(['programme', 'unassignedprogramme', 'unassigned']);

function moduleBelongsToVisibleProgramme(module: ModuleBuilderListItem, programmes: CurriculumProgramme[]) {
  if (module.isProgrammeDeleted || module.sourceModule?.isProgrammeDeleted) return false;
  if (!programmes.length) return true;
  const visibleKeys = new Set(
    programmes
      .flatMap(programme => [programme.name, programme.id, programme.sourceId, programme.standard])
      .map(normaliseDeepLinkValue)
      .filter(Boolean),
  );
  const moduleKeys = [
    module.programmeName,
    module.programmeId,
    module.sourceModule?.programme,
    module.sourceModule?.programmeId,
    ...(module.deliveryUsages || []).flatMap(usage => [usage.programme, usage.programmeId]),
  ].map(normaliseDeepLinkValue).filter(key => Boolean(key) && !UNASSIGNED_PROGRAMME_KEYS.has(key));
  // No programme of its own means nothing to check it against -- the module
  // stays listed, exactly as the backend keeps it in the operational payload.
  // Counting the placeholder as a key instead made every unassigned module
  // paint with the list and then vanish the moment the programmes arrived.
  if (!moduleKeys.length) return true;
  return moduleKeys.some(key => visibleKeys.has(key));
}

function programmeForScope(programmes: CurriculumProgramme[], values: unknown[]) {
  const wanted = new Set(values.map(normaliseDeepLinkValue).filter(Boolean));
  if (!wanted.size) return null;
  const matches = (candidates: unknown[]) => candidates
    .map(normaliseDeepLinkValue)
    .filter(Boolean)
    .some(key => wanted.has(key));
  // Ids first across the whole list, names only once none matched.
  return programmes.find(programme => matches([programme.id, programme.sourceId]))
    || programmes.find(programme => matches([programme.name]))
    || null;
}

function deliveryUsageForModuleScope(module: ModuleBuilderListItem, programmeName: string, programmes: CurriculumProgramme[]) {
  const usages = module.deliveryUsages || [];
  if (!usages.length) return null;
  if (programmeName === 'All') return usages[0];
  const selectedKeys = programmeFilterKeys(programmeName, programmes);
  return usages.find(usage => (
    [usage.programme, usage.programmeId].map(normaliseDeepLinkValue).some(key => selectedKeys.includes(key))
  )) || usages[0];
}

function moduleDeliveryUsage(module: ModuleCatalogueItem): ModuleDeliveryUsage | null {
  const cohort = cleanModuleMeta(module.sourceModule?.cohort);
  const group = cleanModuleMeta(module.sourceModule?.group);
  if (!cohort && !group) return null;
  return {
    deliveryModuleId: (module.sourceModule ? moduleIdentity(module.sourceModule) : '') || String(module.catalogueId || module.id || ''),
    id: [
      module.sourceModule?.id,
      module.sourceModule?.sourceId,
      module.catalogueId,
      cohort,
      group,
    ].filter(Boolean).join('::'),
    moduleId: String(module.sourceModule?.moduleId || module.sourceModule?.moduleCatalogueId || module.catalogueId || module.id || ''),
    sourceId: String(module.sourceModule?.sourceId || module.sourceId || ''),
    catalogueId: String(module.catalogueId || ''),
    structureId: moduleStructureIdentifier(module),
    programmeId: String(module.programmeId || module.sourceModule?.programmeId || ''),
    programme: module.programmeName || module.sourceModule?.programme || 'Unassigned programme',
    moduleTitle: module.title || module.sourceModule?.name || 'Untitled module',
    cohortId: String(module.cohortId || module.sourceModule?.cohortId || ''),
    cohort,
    groupId: String(module.groupId || module.sourceModule?.groupId || ''),
    group,
    tutor: tutorDisplayName(module.tutor || module.sourceModule?.tutor),
    deliveryStatus: deliveryStatusText(module.deliveryStatus || module.sourceModule?.deliveryStatus).replace(/^Delivery: /, ''),
    startDate: module.startDate || module.sourceModule?.startDate,
    endDate: module.endDate || module.sourceModule?.endDate,
    sessions: module.sourceModule?.sessionsNumber || module.sourceModule?.weeks || module.sessionsNumber || module.weeks || 0,
    weekDays: String(module.deliveryMetadata?.weekDays || module.sourceModule?.weekDays || ''),
    startTime: String(module.deliveryMetadata?.startTime || module.sourceModule?.startTime || ''),
    endTime: String(module.deliveryMetadata?.endTime || module.sourceModule?.endTime || ''),
  };
}

function uniqueDeliveryUsages(usages: ModuleDeliveryUsage[]) {
  const seen = new Set<string>();
  return usages.filter(usage => {
    const key = usage.id || `${usage.cohort}::${usage.group}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function liveSessionGroupOptions(module: ModuleCatalogueItem) {
  const usages = uniqueDeliveryUsages([
    ...((module as ModuleBuilderListItem).deliveryUsages || []),
    moduleDeliveryUsageFallback(module),
  ]);
  const seen = new Set<string>();
  return usages
    .map(usage => {
      const group = cleanModuleMeta(usage.group);
      if (!group) return null;
      const programme = cleanModuleMeta(usage.programme);
      const programmeId = cleanModuleMeta(usage.programmeId);
      const cohort = cleanModuleMeta(usage.cohort);
      const groupId = cleanModuleMeta(usage.groupId);
      const cohortId = cleanModuleMeta(usage.cohortId);
      const key = groupId || [cohortId || cohort, group].filter(Boolean).join('::') || group;
      return { key, group, cohort, groupId, cohortId, programme, programmeId };
    })
    .filter((option): option is { key: string; group: string; cohort: string; groupId: string; cohortId: string; programme: string; programmeId: string } => Boolean(option?.key && option.group))
    .filter(option => {
      const uniqueKey = normaliseQuizText(option.key);
      if (seen.has(uniqueKey)) return false;
      seen.add(uniqueKey);
      return true;
    });
}

function preferMasterModule(current: ModuleCatalogueItem, candidate: ModuleCatalogueItem) {
  const currentScore = moduleCompletenessScore(current);
  const candidateScore = moduleCompletenessScore(candidate);
  if (candidateScore !== currentScore) return candidateScore > currentScore ? candidate : current;
  return moduleCatalogueRecency(candidate) > moduleCatalogueRecency(current) ? candidate : current;
}

function moduleCompletenessScore(module: ModuleCatalogueItem) {
  const componentCount = module.weekStructure.reduce((total, week) => total + week.components.length, 0);
  return componentCount * 1000 + (module.ksbCount || 0) * 100 + (module.lessonCount || 0) + (module.weekStructure.length ? 50 : 0);
}

function moduleIdentityText(module: ModuleCatalogueItem) {
  const cohort = cleanModuleMeta(module.sourceModule?.cohort);
  const group = cleanModuleMeta(module.sourceModule?.group);
  const parts = [
    cohort ? `Cohort: ${cohort}` : '',
    group ? `Group: ${group}` : '',
  ].filter(Boolean);
  return parts.join(' - ');
}

function normaliseDeepLinkValue(value: unknown) {
  return String(value || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
}

function isCanonicalModuleCatalogueId(value: unknown) {
  return /^MOD-[A-Z0-9][A-Z0-9_-]*$/i.test(String(value || '').trim());
}

function moduleDeepLinkIdentifiers(module: ModuleBuilderListItem) {
  const values = [
    module.catalogueId,
    module.sourceModule?.moduleId,
    module.sourceModule?.moduleCatalogueId,
    module.sourceModule?.structureId,
    module.sourceModule?.deliveryModuleId,
    module.id,
    module.sourceId,
    module.sourceModule?.id,
    module.sourceModule?.sourceId,
    moduleStructureIdentifier(module),
    ...(module.deliveryUsages || []).flatMap(usage => [
      usage.id,
      usage.moduleId,
      usage.sourceId,
      usage.catalogueId,
      usage.structureId,
    ]),
  ];
  const identifiers = new Set<string>();
  values.forEach(value => {
    const text = String(value || '').trim();
    if (!text) return;
    identifiers.add(text);
    if (/^\d+$/.test(text)) identifiers.add(`training-module-${text}`);
    if (text.startsWith('training-module-')) identifiers.add(text.replace(/^training-module-/, ''));
  });
  return Array.from(identifiers);
}

function moduleOptionKey(module: ModuleCatalogueItem) {
  return [
    module.catalogueId,
    module.sourceModule?.moduleId,
    module.sourceModule?.moduleCatalogueId,
    module.id,
    module.sourceModule?.id,
    module.sourceModule?.sourceId,
    cleanModuleMeta(module.sourceModule?.cohort),
    cleanModuleMeta(module.sourceModule?.group),
  ].filter(Boolean).join('::');
}

/** A catalogue item as the shared module form's target. */
function moduleFormTargetFromCatalogue(module: ModuleCatalogueItem, usage?: ModuleDeliveryUsage | null): ModuleFormTarget {
  return {
    isFreeCourse: module.isFreeCourse,
    isForSale: module.isForSale,
    price: module.price,
    currency: module.currency,
    id: moduleStructureIdentifier(module) || module.catalogueId,
    name: module.title,
    programmeId: usage?.programmeId || module.programmeId,
    programme: usage?.programme || module.programmeName,
    cohortId: usage?.cohortId || module.cohortId,
    groupId: usage?.groupId || module.groupId,
    sessionsNumber: module.sessionsNumber || usage?.sessions,
    sessionHolidays: module.sessionHolidays || module.sourceModule?.sessionHolidays,
    calendarPolicy: module.calendarPolicy !== undefined ? module.calendarPolicy : module.sourceModule?.calendarPolicy,
    deliveryWeeks: module.deliveryWeeks || module.sourceModule?.deliveryWeeks,
    weeklySchedule: module.weeklySchedule || module.sourceModule?.weeklySchedule || [],
    scheduleMode: module.scheduleMode || module.sourceModule?.scheduleMode,
    weekStartsOn: module.weekStartsOn ?? module.sourceModule?.weekStartsOn,
    weekBoundaryMode: module.weekBoundaryMode ?? module.sourceModule?.weekBoundaryMode,
    weekDays: usage?.weekDays || String(module.deliveryMetadata?.weekDays || module.sourceModule?.weekDays || ''),
    startTime: usage?.startTime || String(module.deliveryMetadata?.startTime || module.sourceModule?.startTime || ''),
    endTime: usage?.endTime || String(module.deliveryMetadata?.endTime || module.sourceModule?.endTime || ''),
    weeks: module.weeks || module.weekStructure?.length,
    startDate: module.startDate || usage?.startDate,
    endDate: module.endDate || usage?.endDate,
    tutor: module.tutor || usage?.tutor,
    status: module.status,
    notes: module.description,
    color: module.color,
    deliveryUsages: (module as ModuleBuilderListItem).deliveryUsages,
  };
}

/**
 * The least a module can be and still be opened.
 *
 * `openModule` reads the real structure from the module's own endpoint and
 * spreads it over whatever it was handed, so a module that was just created --
 * and is therefore not in the catalogue list yet -- can be opened from its id
 * alone. Only two of these fields are ever read before the structure lands: the
 * id it is read by, and the title the loading overlay names. The rest are here
 * because the type requires them, and every one of them is overwritten.
 *
 * Never use this to open a module that IS in the list: pass the real row, so
 * the fields the structure endpoint does not carry (delivery usages, the
 * programme the row was filtered under) survive the merge.
 */
function moduleShellForOpening(catalogueId: string, title: string): ModuleCatalogueItem {
  return {
    id: catalogueId,
    catalogueId,
    programmeId: '',
    programmeName: '',
    title,
    description: '',
    status: 'draft',
    weeks: 0,
    totalOtjh: 0,
    ksbCount: 0,
    lessonCount: 0,
    quizCount: 0,
    qualityScore: 0,
    moduleKsbMappings: [],
    completionCriteria: {
      quizzesCompletedRequired: false,
      checkpointsCompletedRequired: false,
      averageScoreRequiredEnabled: false,
      averageScoreRequired: 0,
      totalScoreRequiredEnabled: false,
      totalScoreRequired: 0,
      additionalNotes: '',
    },
    advancedDetails: { intent: '', learnerBenefit: '', employerBenefit: '', sequencePurpose: '' },
    background: '',
    epaRequirements: [],
    qualificationOutcomes: [],
    weekStructure: [],
  };
}

function moduleStructureIdentifier(module: ModuleCatalogueItem) {
  if (isCanonicalModuleCatalogueId(module.catalogueId)) return module.catalogueId;
  const canonicalId = [
    module.sourceModule?.moduleCatalogueId,
    module.sourceModule?.moduleId,
    module.sourceModule?.structureId,
  ].map(value => String(value || '').trim()).find(isCanonicalModuleCatalogueId);
  if (canonicalId) return canonicalId;
  const sourceId = String(module.sourceModule?.id || module.id || '');
  return sourceId.startsWith('training-module-') ? sourceId : module.catalogueId;
}

/**
 * The sentence for an item a link says was archived out of this module, or ''
 * when there is nothing to say: no such link, or the item is back on screen
 * because it has been restored since.
 */
function archivedItemNoticeFor(module: ModuleCatalogueItem, params: URLSearchParams): string {
  const kind = String(params.get('archived') || '').trim();
  if (!['week', 'component', 'ksb_mapping'].includes(kind)) return '';
  // Only about the module the link named, never one opened after it.
  if (String(params.get('module') || '').trim() !== module.catalogueId) return '';
  const name = String(params.get('archivedName') || '').trim();
  const at = String(params.get('archivedAt') || '').trim();
  const weekId = String(params.get('week') || '').trim();
  const componentId = String(params.get('component') || '').trim();
  const week = module.weekStructure.find(item => item.id === weekId);
  const component = module.weekStructure
    .flatMap(item => item.components)
    .find(item => item.id === componentId);
  const when = at ? ` on ${formatDateTimeLabel(at)}` : '';
  if (kind === 'ksb_mapping') {
    const named = name ? `The KSB mapping ${name}` : 'A KSB mapping';
    return component
      ? `${named} was archived from the component "${component.title}"${when}. The component is selected below.`
      : `${named} was archived${when}. The component it belonged to is no longer in this module either.`;
  }
  if (kind === 'component') {
    if (component) return '';
    const named = name ? `The component "${name}"` : 'This component';
    return week
      ? `${named} was archived${when}, so it is no longer in this module. The week it was in is selected below.`
      : `${named} was archived${when}, so it is no longer in this module.`;
  }
  if (week) return '';
  const named = name ? `The week "${name}"` : 'This week';
  return `${named} was archived${when}, so it is no longer in this module.`;
}

function moduleBuilderDeepLinkTarget(module: ModuleCatalogueItem, params: URLSearchParams): { selection: Selection | null; openSettings: boolean } {
  const focus = String(params.get('focus') || '').trim();
  const weekId = String(params.get('week') || params.get('weekId') || '').trim();
  const componentId = String(params.get('component') || params.get('componentId') || '').trim();
  const openSettings = focus === 'module-settings' || params.get('settings') === '1';
  if (componentId) {
    const week = module.weekStructure.find(item => item.components.some(component => component.id === componentId));
    if (week) return { selection: { kind: 'component', weekId: week.id, componentId }, openSettings };
  }
  if (weekId && module.weekStructure.some(week => week.id === weekId)) {
    return { selection: { kind: 'week', weekId }, openSettings };
  }
  return { selection: null, openSettings };
}

function sortCatalogueOptionsForPicker(a: ModuleCatalogueItem, b: ModuleCatalogueItem) {
  const statusRank = (module: ModuleCatalogueItem) => (module.status === 'draft' ? 0 : 1);
  const statusDelta = statusRank(a) - statusRank(b);
  if (statusDelta !== 0) return statusDelta;

  const recencyDelta = moduleCatalogueRecency(b) - moduleCatalogueRecency(a);
  if (recencyDelta !== 0) return recencyDelta;

  return a.title.localeCompare(b.title);
}

function moduleCatalogueRecency(module: ModuleCatalogueItem) {
  const text = `${module.catalogueId} ${module.id}`;
  const timestampMatch = text.match(/20\d{12,}/);
  if (timestampMatch) return Number(timestampMatch[0].slice(0, 14));
  const numericMatch = text.match(/\d+/g);
  return numericMatch ? Number(numericMatch.join('').slice(0, 14)) || 0 : 0;
}

/**
 * The module's own description, and nothing else. It used to read "Scoped
 * module - used in 1 delivery", which restated the delivery rows underneath it
 * in wording only this codebase uses. An empty result means no line is drawn.
 */
function moduleListSubLabel(module: ModuleCatalogueItem) {
  return cleanModuleMeta(module.description);
}

function moduleDeliverySearchText(module: ModuleBuilderListItem) {
  return (module.deliveryUsages || [])
    .map(usage => `${usage.cohort} ${usage.group} ${usage.tutor} ${usage.deliveryStatus}`)
    .join(' ');
}

/** A tutor name, with the backend's "Unassigned" placeholder read as no tutor. */
function tutorDisplayName(value?: string) {
  const text = String(value || '').trim();
  return text.toLowerCase() === 'unassigned' ? '' : text;
}

function formatDeliveryUsage(usage: ModuleDeliveryUsage) {
  const cohort = cleanModuleMeta(usage.cohort);
  const group = cleanModuleMeta(usage.group);
  if (cohort && group) return `${cohort} / ${group}`;
  return cohort || group || 'Delivery';
}

function deliveryStatusText(status?: string) {
  if (!status || status === 'unknown') return '';
  return `Delivery: ${status.replace(/_/g, ' ')}`;
}

function moduleScheduleText(module: ModuleCatalogueItem) {
  const weeks = module.weekStructure?.length || module.weeks || 0;
  const sessions = module.sessionsNumber || weeks;
  const range = module.startDate && module.endDate ? ` - ${module.startDate} to ${module.endDate}` : '';
  return `${sessions} session${sessions === 1 ? '' : 's'} / ${weeks} week${weeks === 1 ? '' : 's'}${range}`;
}

function cleanModuleMeta(value?: string) {
  const text = String(value || '').trim();
  if (!text || ['unassigned cohort', 'default group', 'unassigned'].includes(text.toLowerCase())) return '';
  return text;
}

function moduleLearnerIdentifier(module: Pick<ModuleCatalogueItem, 'catalogueId' | 'id' | 'sourceModule'>) {
  return cleanModuleMeta(module.catalogueId || module.sourceModule?.moduleCatalogueId || module.sourceModule?.moduleId || module.id);
}

function IconButton({ label, icon, onClick, tone = 'default' }: { label: string; icon: string; onClick: () => void; tone?: 'default' | 'danger' }) {
  const classes = tone === 'danger'
    ? 'bg-red-50 text-red-500 hover:bg-red-100 hover:text-red-700'
    : 'bg-background-100 text-foreground-600 hover:bg-primary-50 hover:text-primary-700';
  return (
    <button onClick={onClick} title={label} aria-label={label} className={`inline-flex h-8 w-8 items-center justify-center rounded-lg transition-smooth ${classes}`}>
      <AppIcon name={icon} size={15}></AppIcon>
    </button>
  );
}

function MiniMetric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-background-200 bg-background-100/60 p-3">
      <p className="text-[9px] uppercase font-bold text-foreground-400">{label}</p>
      <p className="text-lg font-heading font-bold text-foreground-950">{value}</p>
    </div>
  );
}

function EmptyState({ text }: { text: string }) {
  return <div className="rounded-xl border border-dashed border-background-300 bg-background-100/40 px-3 py-5 text-center text-[12px] font-medium text-foreground-400">{text}</div>;
}

function EmptyEditor({ onAddWeek }: { onAddWeek: () => void }) {
  return (
    <section className="rounded-2xl border border-foreground-200/60 bg-background-50 p-8 text-center">
      <AppIcon className="ri-layout-row-line text-3xl text-foreground-300"></AppIcon>
      <p className="mt-2 text-sm font-semibold text-foreground-700">No week selected</p>
      <button onClick={onAddWeek} className="mt-4 px-4 py-2 rounded-lg bg-primary-500 text-white text-[12px] font-semibold hover:bg-primary-600">Add week</button>
    </section>
  );
}

function ModuleListSkeleton() {
  return (
    <div className="space-y-3">
      {Array.from({ length: 6 }).map((_, index) => (
        <div key={index} className="rounded-xl border border-background-200 bg-background-50 p-4 animate-pulse">
          <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_280px_auto] lg:items-center">
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <span className="h-9 w-9 rounded-lg bg-background-200"></span>
                <div className="space-y-2">
                  <span className="block h-3 w-44 rounded bg-background-200"></span>
                  <span className="block h-2.5 w-32 rounded bg-background-200"></span>
                </div>
              </div>
              <div className="flex gap-2">
                <span className="h-6 w-24 rounded-full bg-background-200"></span>
                <span className="h-6 w-20 rounded-full bg-background-200"></span>
                <span className="h-6 w-24 rounded-full bg-background-200"></span>
              </div>
            </div>
            <span className="h-16 rounded-xl bg-background-200"></span>
            <div className="flex gap-2 lg:justify-end">
              <span className="h-8 w-16 rounded-lg bg-background-200"></span>
              <span className="h-8 w-8 rounded-md bg-background-200"></span>
              <span className="h-8 w-8 rounded-md bg-background-200"></span>
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

const DEFAULT_KSB_MAPPING_TYPE: KsbMappingType = 'main';
const DEFAULT_KSB_WEIGHT_CLASS: KsbWeightClass = 'hard';
const DEFAULT_KSB_WEIGHTS: Record<KsbWeightClass, number> = {
  hard: 50,
  soft: 30,
  possible: 20,
};

function defaultKsbWeight(weightClass: KsbWeightClass = DEFAULT_KSB_WEIGHT_CLASS) {
  return DEFAULT_KSB_WEIGHTS[normaliseKsbWeightClass(weightClass)];
}

function clampKsbWeight(value: number) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return 0;
  return Math.max(0, Math.round(parsed * 100) / 100);
}

function clampPositiveKsbWeight(value: number, weightClass: KsbWeightClass = DEFAULT_KSB_WEIGHT_CLASS) {
  const weight = clampKsbWeight(value);
  return weight > 0 ? weight : defaultKsbWeight(weightClass);
}

function normaliseKsbMappingType(value?: string): KsbMappingType {
  const raw = String(value || '').trim().toLowerCase();
  if (raw === 'main' || raw === 'secondary' || raw === 'possible') return raw;
  if (raw === 'practice') return 'possible';
  return 'secondary';
}

function normaliseKsbWeightClass(value?: string, fallbackClassification?: KsbMappingType): KsbWeightClass {
  const raw = String(value || '').trim().toLowerCase();
  if (raw === 'hard' || raw === 'soft' || raw === 'possible') return raw;
  const legacy = normaliseKsbMappingType(fallbackClassification);
  if (legacy === 'main') return 'hard';
  if (legacy === 'possible') return 'possible';
  return 'soft';
}

function ksbWeightClassLabel(value?: string) {
  const weightClass = normaliseKsbWeightClass(value);
  if (weightClass === 'hard') return 'Hard';
  if (weightClass === 'soft') return 'Soft';
  return 'Possible';
}

function ksbMappingIdentity(value: Pick<KsbMapping, 'code' | 'sourceType' | 'sourceId'> | Pick<KsbOption, 'code' | 'sourceType' | 'sourceId'>) {
  return [
    String(value.code || '').trim().toUpperCase(),
    String(value.sourceType || '').trim().toLowerCase(),
    String(value.sourceId || '').trim().toLowerCase(),
  ].join('|');
}

function mappingsForTarget(module: ModuleCatalogueItem, target: KsbTarget) {
  if (target.scope === 'module') return module.moduleKsbMappings;
  const week = module.weekStructure.find(item => item.id === target.weekId);
  if (!week) return [];
  if (target.scope === 'week') return week.ksbMappings;
  return week.components.find(component => component.id === target.componentId)?.ksbMappings || [];
}

function addKsbMapping(module: ModuleCatalogueItem, target: KsbTarget, option: KsbOption, weight = defaultKsbWeight(), weightClass: KsbWeightClass = DEFAULT_KSB_WEIGHT_CLASS): ModuleCatalogueItem {
  const nextIdentity = ksbMappingIdentity(option);
  if (mappingsForTarget(module, target).some(mapping => ksbMappingIdentity(mapping) === nextIdentity)) return module;
  const mapping: KsbMapping = {
    id: makeAuthoringId('KSBMAP'),
    ksbId: option.id,
    code: option.code,
    description: option.description,
    sourceType: option.sourceType,
    sourceId: option.sourceId,
    type: DEFAULT_KSB_MAPPING_TYPE,
    classification: DEFAULT_KSB_MAPPING_TYPE,
    weight: clampKsbWeight(weight),
    weightClass: normaliseKsbWeightClass(weightClass),
    weight_class: normaliseKsbWeightClass(weightClass),
  };
  if (target.scope === 'module') return { ...module, moduleKsbMappings: [...module.moduleKsbMappings, mapping] };
  return {
    ...module,
    weekStructure: module.weekStructure.map(week => {
      if (week.id !== target.weekId) return week;
      if (target.scope === 'week') return { ...week, ksbMappings: [...week.ksbMappings, mapping] };
      return { ...week, components: week.components.map(component => component.id === target.componentId ? { ...component, ksbMappings: [...component.ksbMappings, mapping] } : component) };
    }),
  };
}

function updateKsbMappingWeight(module: ModuleCatalogueItem, target: KsbTarget, mappingId: string, weight: number): ModuleCatalogueItem {
  const updateMappings = (mappings: KsbMapping[]) => mappings.map(mapping => (
    mapping.id === mappingId ? { ...mapping, weight: clampKsbWeight(weight) } : mapping
  ));
  if (target.scope === 'module') return { ...module, moduleKsbMappings: updateMappings(module.moduleKsbMappings) };
  return {
    ...module,
    weekStructure: module.weekStructure.map(week => {
      if (week.id !== target.weekId) return week;
      if (target.scope === 'week') return { ...week, ksbMappings: updateMappings(week.ksbMappings) };
      return { ...week, components: week.components.map(component => component.id === target.componentId ? { ...component, ksbMappings: updateMappings(component.ksbMappings) } : component) };
    }),
  };
}

function updateKsbMappingWeightClass(module: ModuleCatalogueItem, target: KsbTarget, mappingId: string, weightClass: KsbWeightClass): ModuleCatalogueItem {
  const nextWeightClass = normaliseKsbWeightClass(weightClass);
  const updateMappings = (mappings: KsbMapping[]) => mappings.map(mapping => (
    mapping.id === mappingId
      ? {
          ...mapping,
          weight: defaultKsbWeight(nextWeightClass),
          weightClass: nextWeightClass,
          weight_class: nextWeightClass,
        }
      : mapping
  ));
  if (target.scope === 'module') return { ...module, moduleKsbMappings: updateMappings(module.moduleKsbMappings) };
  return {
    ...module,
    weekStructure: module.weekStructure.map(week => {
      if (week.id !== target.weekId) return week;
      if (target.scope === 'week') return { ...week, ksbMappings: updateMappings(week.ksbMappings) };
      return { ...week, components: week.components.map(component => component.id === target.componentId ? { ...component, ksbMappings: updateMappings(component.ksbMappings) } : component) };
    }),
  };
}

function removeKsbMapping(module: ModuleCatalogueItem, target: KsbTarget, mappingId: string): ModuleCatalogueItem {
  if (target.scope === 'module') return { ...module, moduleKsbMappings: module.moduleKsbMappings.filter(mapping => mapping.id !== mappingId) };
  return {
    ...module,
    weekStructure: module.weekStructure.map(week => {
      if (week.id !== target.weekId) return week;
      if (target.scope === 'week') return { ...week, ksbMappings: week.ksbMappings.filter(mapping => mapping.id !== mappingId) };
      return { ...week, components: week.components.map(component => component.id === target.componentId ? { ...component, ksbMappings: component.ksbMappings.filter(mapping => mapping.id !== mappingId) } : component) };
    }),
  };
}

function moveById<T extends { id: string }>(items: T[], sourceId: string, targetId: string): T[] {
  const sourceIndex = items.findIndex(item => item.id === sourceId);
  const targetIndex = items.findIndex(item => item.id === targetId);
  if (sourceIndex < 0 || targetIndex < 0 || sourceIndex === targetIndex) return items;
  const next = [...items];
  const [moved] = next.splice(sourceIndex, 1);
  next.splice(targetIndex, 0, moved);
  return next;
}

function uniqueMappings(mappings: KsbMapping[]) {
  const seen = new Set<string>();
  return mappings.filter(mapping => {
    const key = ksbMappingIdentity(mapping);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** The heatmap's first column: mappings made against the module as a whole. */
const MODULE_KSB_COLUMN = 'module';

function moduleKsbWeekColumnKey(index: number) {
  return `week:${index}`;
}

/**
 * The heatmap's columns, in delivery order. A module's children are its weeks,
 * which is what the programme heatmap's module columns become one scope down —
 * so a reader sees the same shape and asks the same question of it: where in the
 * run is this KSB actually taught?
 */
function moduleKsbHeatmapColumns(module: ModuleCatalogueItem) {
  return [
    { key: MODULE_KSB_COLUMN, short: 'Module', label: 'Module level', isModule: true },
    ...module.weekStructure.map((week, index) => ({
      key: moduleKsbWeekColumnKey(index),
      short: `W${week.weekNumber || index + 1}`,
      label: week.title || `Week ${week.weekNumber || index + 1}`,
      isModule: false,
    })),
  ];
}

/**
 * One row's placements bucketed by column. A placement with no column key —
 * only possible for rows built by the programme-wide builder — is dropped
 * rather than guessed at.
 *
 * Deliberately no per-cell weight: the weight lives on the mapping, not the
 * placement, so it cannot be split between the cells a KSB appears in without
 * inventing precision. The row total gets its own column, and each cell says
 * only what it can stand behind — how many times, at what scope, and where.
 */
function moduleKsbRowCells(row: ModuleKsbMapRow) {
  const cells = new Map<string, ModuleKsbPlacement[]>();
  row.placements.forEach(placement => {
    if (!placement.columnKey) return;
    cells.set(placement.columnKey, [...(cells.get(placement.columnKey) || []), placement]);
  });
  return cells;
}

/** Cell shading: how densely this KSB lands in one week, not its weight. */
function moduleKsbHeatCellClass(count: number, isModule: boolean) {
  if (!count) return 'border-dashed border-background-200 bg-background-100/40 text-foreground-300';
  if (isModule) return 'border-sky-200 bg-sky-50 text-sky-800';
  if (count >= 3) return 'border-primary-500 bg-primary-600 text-white';
  if (count === 2) return 'border-primary-300 bg-primary-200 text-primary-900';
  return 'border-primary-100 bg-primary-50 text-primary-700';
}

function moduleKsbMapRows(module: ModuleCatalogueItem, sourceLabels: Record<string, string>, source?: KsbSourceOption | null, allowSelectedSourceCodeFallback = false): ModuleKsbMapRow[] {
  const rows = new Map<string, ModuleKsbMapRow>();
  const fallbackSourceFull = source ? (sourceLabels[source.id] || source.label) : '';
  const fallbackSource = conciseKsbSourceLabel(fallbackSourceFull);
  const sourceCodes = new Set<string>();
  source?.options.forEach(option => {
    const code = String(option.code || '').trim().toUpperCase();
    if (!code) return;
    sourceCodes.add(code);
    const sourceId = String(option.sourceId || source.id || '').trim();
    const key = ksbMappingIdentity({ code, sourceType: option.sourceType || (sourceId.startsWith('standard:') ? 'standard' : 'framework'), sourceId });
    rows.set(key, {
      code,
      description: option.description || option.title || '',
      source: fallbackSource,
      sourceFull: fallbackSourceFull,
      weight: 0,
      locations: [],
      placements: [],
      applied: false,
      classificationLabels: [],
    });
  });
  const addMapping = (mapping: KsbMapping, placement: ModuleKsbPlacement) => {
    const location = placement.label;
    const code = String(mapping.code || '').trim().toUpperCase();
    if (!code) return;
    if (isLegacyModuleLevelKsbFallback(mapping, location)) return;
    const sourceFull = ksbSourceLabel(mapping, sourceLabels);
    const sourceLabel = conciseKsbSourceLabel(sourceFull);
    const mappingSourceId = cleanKsbSourceId(mapping.sourceId);
    const selectedSourceId = cleanKsbSourceId(source?.id);
    const mappingKey = ksbMappingIdentity(mapping);
    const selectedSourceKey = selectedSourceId
      ? ksbMappingIdentity({
        code,
        sourceType: selectedSourceId.startsWith('standard:') ? 'standard' : 'framework',
        sourceId: selectedSourceId,
      })
      : '';
    const canUseSelectedSourceByCode = Boolean(allowSelectedSourceCodeFallback && selectedSourceId && sourceCodes.has(code));
    if (selectedSourceId && mappingSourceId && mappingSourceId !== selectedSourceId && !canUseSelectedSourceByCode) return;
    const rowKey = selectedSourceKey && canUseSelectedSourceByCode && rows.has(selectedSourceKey)
      ? selectedSourceKey
      : rows.has(mappingKey)
        ? mappingKey
        : (selectedSourceKey && rows.has(selectedSourceKey) ? selectedSourceKey : mappingKey);
    const current = rows.get(rowKey) || {
      code,
      description: mapping.description || '',
      source: canUseSelectedSourceByCode ? fallbackSource : sourceLabel || fallbackSource,
      sourceFull: canUseSelectedSourceByCode ? fallbackSourceFull : sourceFull || fallbackSourceFull,
      weight: 0,
      locations: [],
      placements: [],
      applied: false,
      classificationLabels: [],
    };
    current.weight += Number(mapping.weight || 0);
    current.applied = true;
    const classification = ksbWeightClassLabel(mapping.weightClass || mapping.weight_class);
    if (classification && !current.classificationLabels.includes(classification)) current.classificationLabels.push(classification);
    if (!current.description && mapping.description) current.description = mapping.description;
    if (!current.locations.includes(location)) current.locations.push(location);
    if (!current.placements.some(item => item.label === placement.label && item.scope === placement.scope)) current.placements.push(placement);
    rows.set(rowKey, current);
  };

  const modulePlacement = {
    label: 'Module',
    scope: 'Module' as const,
    otjh: Number(module.declaredTotalOtjh ?? module.totalOtjh ?? 0) || 0,
    points: module.weekStructure.reduce((total, week) => total + week.components.reduce((weekTotal, component) => weekTotal + Number(component.points || 0), 0), 0),
    columnKey: MODULE_KSB_COLUMN,
  };
  module.moduleKsbMappings.forEach(mapping => addMapping(mapping, modulePlacement));
  module.weekStructure.forEach((week, index) => {
    const weekLabel = week.title || `Week ${week.weekNumber}`;
    const columnKey = moduleKsbWeekColumnKey(index);
    const weekPlacement = {
      label: weekLabel,
      scope: 'Week' as const,
      otjh: weekExpectedOtjhTotal(week),
      points: week.components.reduce((total, component) => total + Number(component.points || 0), 0),
      columnKey,
    };
    week.ksbMappings.forEach(mapping => addMapping(mapping, weekPlacement));
    week.components.forEach(component => {
      const componentTitle = readableComponentTitle(component.title) || 'Component';
      const location = `${weekLabel} / ${componentTitle}`;
      const componentPlacement = {
        label: location,
        scope: 'Component' as const,
        otjh: Number(component.expectedOtjh || 0),
        points: Number(component.points || 0),
        columnKey,
        detail: componentTitle,
      };
      component.ksbMappings.forEach(mapping => addMapping(mapping, componentPlacement));
    });
  });

  return Array.from(rows.values()).filter(row => row.applied).sort((a, b) => {
    const codeSort = a.code.localeCompare(b.code, undefined, { numeric: true });
    if (codeSort) return codeSort;
    return a.source.localeCompare(b.source);
  });
}

function programmeKsbMapRows(modules: ModuleCatalogueItem[], sourceLabels: Record<string, string>, programmeName = ''): ModuleKsbMapRow[] {
  const rows = new Map<string, ModuleKsbMapRow>();
  const addMapping = (mapping: KsbMapping, placement: ModuleKsbPlacement) => {
    const location = placement.label;
    const code = String(mapping.code || '').trim().toUpperCase();
    if (!code) return;
    if (isLegacyModuleLevelKsbFallback(mapping, location)) return;
    const sourceFull = ksbSourceLabel(mapping, sourceLabels, programmeName);
    const source = conciseKsbSourceLabel(sourceFull);
    const key = `${code}::${normaliseDeepLinkValue(sourceFull) || normaliseDeepLinkValue(mapping.description) || 'source'}`;
    const current = rows.get(key) || {
      code,
      description: mapping.description || '',
      source,
      sourceFull,
      weight: 0,
      locations: [],
      placements: [],
      applied: true,
      classificationLabels: [],
    };
    current.weight += Number(mapping.weight || 0);
    const classification = ksbWeightClassLabel(mapping.weightClass || mapping.weight_class);
    if (classification && !current.classificationLabels.includes(classification)) current.classificationLabels.push(classification);
    if (!current.description && mapping.description) current.description = mapping.description;
    if (!current.locations.includes(location)) current.locations.push(location);
    if (!current.placements.some(item => item.label === placement.label && item.scope === placement.scope)) current.placements.push(placement);
    rows.set(key, current);
  };

  modules.forEach(module => {
    const moduleLabel = module.title || module.programmeName || 'Module';
    const modulePlacement = {
      label: `${moduleLabel} / Module`,
      scope: 'Module' as const,
      otjh: Number(module.declaredTotalOtjh ?? module.totalOtjh ?? 0) || 0,
      points: module.weekStructure.reduce((total, week) => total + week.components.reduce((weekTotal, component) => weekTotal + Number(component.points || 0), 0), 0),
    };
    module.moduleKsbMappings.forEach(mapping => addMapping(mapping, modulePlacement));
    module.weekStructure.forEach(week => {
      const weekLabel = week.title || `Week ${week.weekNumber}`;
      const weekPlacement = {
        label: `${moduleLabel} / ${weekLabel}`,
        scope: 'Week' as const,
        otjh: weekExpectedOtjhTotal(week),
        points: week.components.reduce((total, component) => total + Number(component.points || 0), 0),
      };
      week.ksbMappings.forEach(mapping => addMapping(mapping, weekPlacement));
      week.components.forEach(component => {
        const componentLabel = readableComponentTitle(component.title) || 'Component';
        const componentPlacement = {
          label: `${moduleLabel} / ${weekLabel} / ${componentLabel}`,
          scope: 'Component' as const,
          otjh: Number(component.expectedOtjh || 0),
          points: Number(component.points || 0),
        };
        component.ksbMappings.forEach(mapping => addMapping(mapping, componentPlacement));
      });
    });
  });

  return Array.from(rows.values()).filter(hasReadableKsbSource).sort((a, b) => {
    const codeSort = a.code.localeCompare(b.code, undefined, { numeric: true });
    if (codeSort) return codeSort;
    return a.source.localeCompare(b.source);
  });
}

function isLegacyModuleLevelKsbFallback(mapping: KsbMapping, location: string) {
  return (
    /\/ Module$/i.test(location) &&
    /^Mapped KSB\s+/i.test(String(mapping.description || '').trim())
  );
}

function hasReadableKsbSource(row: Pick<ModuleKsbMapRow, 'source' | 'sourceFull'>) {
  const source = String(row.source || '').trim().toLowerCase();
  const sourceFull = String(row.sourceFull || '').trim().toLowerCase();
  if (!source || source === 'no source' || !sourceFull || sourceFull === 'no source') return false;
  return !/^profile\s*-\s*ksbp-/i.test(row.source) && !/^ksb profile:\s*ksbp-/i.test(row.sourceFull);
}

function uniquePlacementOtjh(rows: ModuleKsbMapRow[]) {
  const placements = new Map<string, number>();
  rows.forEach(row => {
    row.placements.forEach(placement => {
      const key = `${placement.scope}:${placement.label}`;
      if (!placements.has(key)) placements.set(key, Number(placement.otjh || 0));
    });
  });
  return Array.from(placements.values()).reduce((total, value) => total + value, 0);
}

function formatKsbOtjh(value: number) {
  const amount = Number(value || 0);
  return `${Number.isInteger(amount) ? amount.toFixed(0) : amount.toFixed(1)}h`;
}

function formatKsbWeight(value: number) {
  const amount = Number(value || 0);
  return `${Number.isInteger(amount) ? amount.toFixed(0) : amount.toFixed(1)}%`;
}

function componentDisplayTitle(title: string) {
  return title.replace(/\s*(?:-|—)\s*Week\s*\d+\s*$/i, '').trim();
}

function readableComponentTitle(title: string) {
  const cleaned = componentDisplayTitle(title);
  if (!cleaned || /\s/.test(cleaned)) return cleaned;
  return cleaned
    .replace(/([A-Za-z])of([A-Z])/g, '$1 of $2')
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .replace(/([A-Z]+)([A-Z][a-z])/g, '$1 $2')
    .trim();
}

function normaliseComponentTitles(module: ModuleCatalogueItem): ModuleCatalogueItem {
  return {
    ...module,
    weekStructure: module.weekStructure.map(week => ({
      ...week,
      components: week.components.map(component => ({
        ...component,
        title: readableComponentTitle(component.title) || component.title,
      })),
    })),
  };
}

function resizeWeeks(module: ModuleCatalogueItem, count: number, onChange: (updates: Partial<ModuleCatalogueItem>) => void) {
  const nextCount = Math.max(1, Math.round(count || 1));
  let weekStructure = module.weekStructure;
  if (nextCount > weekStructure.length) {
    weekStructure = [
      ...weekStructure,
      ...Array.from({ length: nextCount - weekStructure.length }, (_, index) => createEmptyWeek(module.id, weekStructure.length + index + 1)),
    ];
  } else {
    weekStructure = weekStructure.slice(0, nextCount);
  }
  onChange({ weekStructure, weeks: nextCount });
}

function removeWeekFromModule(module: ModuleCatalogueItem, weekId: string): ModuleCatalogueItem {
  const weekStructure = module.weekStructure
    .filter(week => week.id !== weekId)
    .map((week, index) => ({
      ...week,
      weekNumber: index + 1,
      title: /^Week\s+\d+$/i.test(week.title.trim()) ? `Week ${index + 1}` : week.title,
    }));
  return {
    ...module,
    weekStructure,
    weeks: weekStructure.length,
    sessionsNumber: moduleUsesSessionRows(module)
      ? weekStructure.reduce((total, week) => total + week.components.filter(component => component.type === 'live-session').length, 0)
      : weekStructure.length * moduleDeliveryDaysPerWeek(module),
  };
}

// sessionsNumber is the calendar session count (weeks x delivery days per
// week) while weekStructure.length is the authored week count — a module
// delivered twice a week runs two live sessions per authored week, not one.
function moduleDeliveryDaysPerWeek(module: ModuleCatalogueItem) {
  const weeks = module.weekStructure.length || module.weeks || 0;
  if (!weeks) return 1;
  return Math.max(1, Math.round((module.sessionsNumber || weeks) / weeks));
}

// A module's live sessions are the live-session components its author put in
// its weeks, so there is no shortfall to top up and nothing here generates
// them: a week delivers a live session when somebody adds one to it. The rail
// states the authored count; "Add component" is how it grows.

function createNamedComponent(week: ModuleWeek, type: ModuleComponentType, index = week.components.length + 1) {
  const component = createEmptyComponent(week.id, type, index);
  const label = componentTypes.find(item => item.type === type)?.label || 'Component';
  return {
    ...component,
    title: label,
    description: componentTypeDescription(type),
  };
}

function createNamedComponents(week: ModuleWeek, types: ModuleComponentType[]) {
  return types.map((type, index) => createNamedComponent(week, type, week.components.length + index + 1));
}

function nextModuleNumber(modules: ModuleCatalogueItem[]) {
  const numbers = modules.flatMap(module => {
    const text = `${module.title} ${module.catalogueId}`;
    const matches = Array.from(text.matchAll(/\b(?:M|Module)\s*-?\s*(\d+)\b/gi));
    return matches.map(match => Number(match[1])).filter(Number.isFinite);
  });
  return Math.max(modules.length, 0, ...numbers) + 1;
}

function componentToneClasses(tone = 'slate') {
  const map: Record<string, { soft: string; text: string; ring: string }> = {
    violet: { soft: 'bg-violet-100', text: 'text-violet-700', ring: 'border-violet-200' },
    slate: { soft: 'bg-slate-100', text: 'text-slate-700', ring: 'border-slate-200' },
    rose: { soft: 'bg-rose-100', text: 'text-rose-700', ring: 'border-rose-200' },
    amber: { soft: 'bg-amber-100', text: 'text-amber-700', ring: 'border-amber-200' },
    emerald: { soft: 'bg-emerald-100', text: 'text-emerald-700', ring: 'border-emerald-200' },
    orange: { soft: 'bg-orange-100', text: 'text-orange-700', ring: 'border-orange-200' },
    sky: { soft: 'bg-sky-100', text: 'text-sky-700', ring: 'border-sky-200' },
    purple: { soft: 'bg-purple-100', text: 'text-purple-700', ring: 'border-purple-200' },
    teal: { soft: 'bg-teal-100', text: 'text-teal-700', ring: 'border-teal-200' },
    lime: { soft: 'bg-lime-100', text: 'text-lime-700', ring: 'border-lime-200' },
    blue: { soft: 'bg-blue-100', text: 'text-blue-700', ring: 'border-blue-200' },
    pink: { soft: 'bg-pink-100', text: 'text-pink-700', ring: 'border-pink-200' },
  };
  return map[tone] || map.slate;
}

function lines(value: string) {
  return value.split('\n').map(item => item.trim()).filter(Boolean);
}
