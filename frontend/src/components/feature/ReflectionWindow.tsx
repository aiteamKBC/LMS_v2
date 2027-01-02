import { FeedbackUpdatedLabel } from './FeedbackUpdatedLabel';
import { useActivityGuidanceWorkflow } from '@/features/studio/ai/guidance';
import { GuidanceScreenRegistration } from '@/features/studio/ai/GuidanceProvider';
import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { formatClock, parseClockSeconds, formatRecordedClock } from './ReflectionWindow.helpers';
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import type { ComponentKsbMapping, LearnerKind, LearnerKsbItem } from '@/api/learnerDetail';
import { uploadEvidence } from '@/api/evidence';
import { proofreadLearningReflection, transcribeVoiceReflection } from '@/api/reflectionVoice';
import {
  loadLearningReflectionSubmission,
  type LearningReflectionSubmissionInput,
  type StoredLearningReflectionSubmission,
  type LectureReflectionTime,
  type ReflectionTimeOperation,
} from '@/api/reflectionSubmission';
import { useReflectionAutosave } from './useReflectionAutosave';
import { useManualTimeConfirmation } from '@/hooks/useManualTimeConfirmation';
import { CompletionTimeDialog } from './CompletionTimeDialog';
import { CompletionValidationError } from '@/lib/completionValidation';
import type { WorkingHoursHoliday } from '@/lib/componentAccessWindow';
import { ActivityRetakeTimeDialog } from './ActivityRetakeTimeDialog';
import { applyActivityTime, type ActivityTimeChoice } from '@/lib/activityTimeDecision';
import { reflectionKsbOptions } from './ReflectionWindow.ksbs';


/** Normalise stored completion clocks. Older records use MM:SS (and may have
 * more than 59 minutes); newer UI always displays HH:MM:SS. */

/** The saved reflection always stores hours; show it in the field's unit. */
function savedActualTime(hours: string, inMinutes: boolean): string {
  if (!inMinutes || !hours.trim()) return hours;
  const value = Number(hours);
  return Number.isFinite(value) && value >= 0 ? String(Number((value * 60).toFixed(2))) : '';
}


function formatKsbWeight(weight: number): string {
  const rounded = Math.round((Number(weight) || 0) * 10) / 10;
  return `${rounded}%`;
}

const TABS = [
  { id: 'learning', label: 'Learning' },
  { id: 'ksbs', label: 'KSBs' },
  { id: 'apply', label: 'Apply' },
  { id: 'evidence', label: 'Evidence' },
  { id: 'benefit', label: 'Benefit' },
  { id: 'otjh', label: 'OTJH' },
  { id: 'review', label: 'Review' },
] as const;

type TabId = (typeof TABS)[number]['id'];

const KSB_GROUPS = [
  { key: 'K', label: 'Knowledge' },
  { key: 'S', label: 'Skills' },
  { key: 'B', label: 'Behaviours' },
] as const;

const KSB_FILTERS = [{ key: 'all', label: 'All KSBs' }, ...KSB_GROUPS] as const;
type KsbFilterKey = (typeof KSB_FILTERS)[number]['key'];

const BENEFITS = [
  'Improved productivity',
  'Better customer service',
  'Better marketing performance',
  'Better project planning or control',
  'Improved communication',
  'Better data use',
  'Reduced errors',
  'Better compliance',
  'Cost saving',
  'Improved quality',
  'Improved teamwork',
  'Stronger innovation',
];

interface ReflectionSubmission {
  ksbs: string[];
  feedback: string;
  reportedTime: string;
  confidenceBefore?: Record<string, number>;
  confidenceAfter?: Record<string, number>;
  ksbExplanations?: Record<string, string>;
  applicationType?: string;
  applicationText?: string;
  evidenceFiles?: string[];
  coachVisibilityConfirmed?: boolean;
  selectedBenefits?: string[];
  benefitExplanation?: string;
  completedDuringPaidHours?: string;
  dateCompleted?: string;
  signedDeclaration?: boolean;
  timeTakenSeconds?: number;
  timeEntrySource?: 'input';
  additionalReflectionSeconds?: number;
  reflectionTimeChoice?: ActivityTimeChoice;
}

export function ReflectionWindow(props: Parameters<typeof ReflectionWindowForm>[0]) {
  return <ReflectionWindowForm key={`${props.learnerKind}:${props.learnerId}:${props.noun}:${props.evidenceSectionRef}`} {...props} />;
}

function ReflectionWindowForm({
  learnerKsbs,
  plannedTimeLabel,
  plannedHours: plannedHoursProp,
  actualTimeUnit = 'hours',
  selectedTimeSeconds,
  selectedTimeSource,
  readOnlyTime = false,
  allowAdditionalTime = false,
  additionalTimeAvailable = true,
  initialTab = 'learning',
  workingHoursHolidays = [],
  noun = 'quiz',
  submitting,
  submitError,
  onSubmit,
  autoKsbs,
  activityTitle = '',
  weekLabel = '',
  moduleLabel = '',
  learnerName = 'Learner',
  programmeName = 'Programme not set',
  learnerKind,
  learnerId,
  evidenceSectionRef,
  reflectionQuestion,
  onClose,
}: {
  learnerKsbs: LearnerKsbItem[];
  elapsedSeconds: number;
  plannedTimeLabel: string;
  /**
   * The planned time as a number of **hours**, used to preset "Actual time
   * spent (hours)".
   *
   * Separate from `plannedTimeLabel` because that is only ever a display
   * string, and its unit depends on which fallback produced it — a component's
   * authored OTJH renders as "1h 42m", a real video length as "01:42:25" (HH:MM:SS),
   * an authored duration as "45 min". Reading a number back out of that text
   * cannot tell hours from minutes, so a 102-minute video was preset as 102
   * hours and submitted as such. Callers now convert to hours once, here.
   */
  plannedHours?: number;
  /**
   * Unit of the "Actual time spent" field. Quizzes use minutes because their
   * planned time is shown in minutes; a bare "14" typed beside "60 minutes"
   * was otherwise read as 14 hours. Minutes are submitted with an explicit
   * unit ("14 minutes") so every OTJ parser reads them the same way, and the
   * reflection record still receives hours.
   */
  actualTimeUnit?: 'hours' | 'minutes';
  /** Timer/Input duration already selected on the activity completion screen. */
  selectedTimeSeconds?: number;
  selectedTimeSource?: 'timer' | 'input';
  /** A reflection added separately must not edit or re-submit session time. */
  readOnlyTime?: boolean;
  allowAdditionalTime?: boolean;
  /** Additional time follows an existing completion or attendance credit. */
  additionalTimeAvailable?: boolean;
  initialTab?: TabId;
  workingHoursHolidays?: WorkingHoursHoliday[];
  noun?: string;
  submitting: boolean;
  submitError: string | null;
  onSubmit: (result: ReflectionSubmission) => void | Promise<void>;
  autoKsbs?: ComponentKsbMapping[];
  activityTitle?: string;
  weekLabel?: string;
  moduleLabel?: string;
  learnerName?: string;
  programmeName?: string;
  learnerKind?: LearnerKind;
  learnerId?: string;
  evidenceSectionRef?: string;
  reflectionQuestion?: string | null;
  onClose?: () => void;
}) {
  const guidanceWorkflow = useActivityGuidanceWorkflow(noun);
  const applyQuestion = reflectionQuestion?.trim()
    || 'How can this learning be applied in your workplace?';
  // Two decimals, and no trailing ".00" — the field takes a plain hours number,
  // so "1.71" and "2" both read correctly while 102 minutes can no longer
  // arrive as 102 hours. Falls back to blank rather than to a parsed label: an
  // empty field is an honest "unknown", a wrong number is not.
  const inMinutes = actualTimeUnit === 'minutes';
  const plannedHours =
    plannedHoursProp != null && Number.isFinite(plannedHoursProp) && plannedHoursProp > 0
      ? String(Number((inMinutes ? plannedHoursProp * 60 : plannedHoursProp).toFixed(2)))
      : '';
  const [tab, setTab] = useState<TabId>(initialTab);
  const [reflection, setReflection] = useState('');
  // Start new reflections with the curriculum mapping selected. Restoring a
  // saved draft below remains authoritative, including an empty selection.
  const [selectedKsbs, setSelectedKsbs] = useState<string[]>(() => {
    const programmeCodes = new Set(learnerKsbs.map(item => item.code));
    return autoKsbs?.filter(item => !programmeCodes.size || programmeCodes.has(item.code))
      .map(item => item.code) ?? [];
  });
  const [savedKsbWeights, setSavedKsbWeights] = useState<Record<string, number>>({});
  const [ksbExplanations, setKsbExplanations] = useState<Record<string, string>>({});
  const [confidenceBefore, setConfidenceBefore] = useState<Record<string, number>>({});
  const [confidenceAfter, setConfidenceAfter] = useState<Record<string, number>>({});
  const [applicationType, setApplicationType] = useState('');
  const [applicationText, setApplicationText] = useState('');
  const [evidenceFiles, setEvidenceFiles] = useState<File[]>([]);
  const [storedEvidenceFileNames, setStoredEvidenceFileNames] = useState<string[]>([]);
  const [coachVisibilityConfirmed, setCoachVisibilityConfirmed] = useState(false);
  const [selectedBenefits, setSelectedBenefits] = useState<string[]>([]);
  const [benefitExplanation, setBenefitExplanation] = useState('');
  const [actualTime, setActualTime] = useState(readOnlyTime && allowAdditionalTime ? '' : plannedHours);
  const [dateCompleted, setDateCompleted] = useState(new Date().toISOString().split('T')[0]);
  const [paidHours, setPaidHours] = useState('yes');
  const [otjhConfirmed, setOtjhConfirmed] = useState(false);
  const [signedDeclaration, setSignedDeclaration] = useState(false);
  const [aiChecked, setAiChecked] = useState(false);
  const [editedClock, setEditedClock] = useState<string | null>(null);
  const [timeEdited, setTimeEdited] = useState(false);
  const [addTime, setAddTime] = useState(false);
  const [additionalMinutes, setAdditionalMinutes] = useState('');
  const [timeReceipt, setTimeReceipt] = useState<LectureReflectionTime | null>(null);
  const [timeOperation, setTimeOperation] = useState<ReflectionTimeOperation | null>(null);
  const [timeChoicesOpen, setTimeChoicesOpen] = useState(false);
  const [timeCorrection, setTimeCorrection] = useState<CompletionValidationError | null>(null);
  const [recording, setRecording] = useState(false);
  const [voiceProcessing, setVoiceProcessing] = useState(false);
  const [voiceError, setVoiceError] = useState('');
  const [proofreading, setProofreading] = useState(false);
  const [evidenceUploading, setEvidenceUploading] = useState(false);
  const [evidenceUploadError, setEvidenceUploadError] = useState('');
  const [reflectionSaving, setReflectionSaving] = useState(false);
  const [reflectionSaveError, setReflectionSaveError] = useState('');
  const [submissionStatus, setSubmissionStatus] = useState('');
  const [submittedSnapshot, setSubmittedSnapshot] = useState<string | null>(null);
  // Accepted reflections are historical, read-only records. A new activity
  // selection must not replace their saved duration when they are reopened.
  const initialSelectedSeconds = submissionStatus !== 'accepted'
    && selectedTimeSeconds != null && Number.isFinite(selectedTimeSeconds)
    ? Math.max(0, Math.floor(selectedTimeSeconds)) : null;
  const usesClock = initialSelectedSeconds != null;
  const clockValue = readOnlyTime && allowAdditionalTime && usesClock ? formatClock(initialSelectedSeconds)
    : editedClock ?? (usesClock ? formatClock(initialSelectedSeconds) : '');
  const selectedSeconds = usesClock && /^\d+:[0-5]\d:[0-5]\d$/.test(clockValue)
    ? parseClockSeconds(clockValue) : null;
  const actualTimeHours = () => {
    if (usesClock) return selectedSeconds == null ? '' : String(selectedSeconds / 3600);
    const value = actualTime.trim();
    return inMinutes && value ? String(Number((Number(value) / 60).toFixed(4))) : value;
  };
  const [coachFeedback, setCoachFeedback] = useState<string | null>(null);
  const [feedbackUpdatedAt, setFeedbackUpdatedAt] = useState<string | null>(null);
  const [loadingExisting, setLoadingExisting] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const microphoneStreamRef = useRef<MediaStream | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const recordingTimeoutRef = useRef<number | null>(null);
  const submissionInFlightRef = useRef(false);
  const { confirmTime, timeConfirmation } = useManualTimeConfirmation();
  const timeInputRef = useRef<HTMLInputElement>(null);
  const timeHelpId = useId();

  const draftKey = learnerKind && learnerId && evidenceSectionRef
    ? `reflection-draft:${learnerKind}:${learnerId}:${noun}:${evidenceSectionRef}` : null;
  const [loadedDraftKey, setLoadedDraftKey] = useState<string | null>(null);
  const [serverLoaded, setServerLoaded] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [localRecoveryAvailable, setLocalRecoveryAvailable] = useState(true);

  const hasAuthoredKsbs = Array.isArray(autoKsbs) && autoKsbs.length > 0;
  const availableKsbs = useMemo(() => reflectionKsbOptions(
    learnerKsbs, autoKsbs ?? [], selectedKsbs, savedKsbWeights, submissionStatus === 'accepted',
  ), [autoKsbs, learnerKsbs, selectedKsbs, savedKsbWeights, submissionStatus]);
  const selectableKsbs = useMemo(() => availableKsbs.filter(item => !item.savedOnly), [availableKsbs]);
  const selectionRequired = availableKsbs.length > 0;

  const [ksbGroup, setKsbGroup] = useState<KsbFilterKey>('all');
  const [ksbPickerOpen, setKsbPickerOpen] = useState(false);
  const [ksbSearch, setKsbSearch] = useState('');
  const ksbPickerId = useId();
  const ksbPickerButton = useRef<HTMLButtonElement>(null);
  const ksbSearchInput = useRef<HTMLInputElement>(null);
  useEffect(() => { if (ksbPickerOpen) ksbSearchInput.current?.focus(); }, [ksbPickerOpen]);
  const programmeKsbGroups = useMemo(() => {
    const groups: Record<KsbFilterKey, typeof selectableKsbs> = { all: selectableKsbs, K: [], S: [], B: [] };
    for (const item of selectableKsbs) {
      const kind = String(item.code || '').trim().charAt(0).toUpperCase();
      // Anything that is not an S or B code is listed with Knowledge so it can
      // still be selected.
      groups[kind === 'S' || kind === 'B' ? kind : 'K'].push(item);
    }
    return groups;
  }, [selectableKsbs]);
  const activeKsbGroup = programmeKsbGroups[ksbGroup].length
    ? ksbGroup
    : 'all';
  const visibleKsbs = programmeKsbGroups[activeKsbGroup].filter(item =>
    `${item.code} ${item.description ?? ''}`.toLowerCase().includes(ksbSearch.trim().toLowerCase()));

  const mappedKsbs = useMemo(() => {
    return availableKsbs.filter(item => selectedKsbs.includes(item.code));
  }, [availableKsbs, selectedKsbs]);
  const hasMappedSelection = mappedKsbs.some(item => item.mapped);

  const mappedKsbWeightSummary = useMemo(() => mappedKsbs.reduce(
    (summary, item) => {
      if (!item.mapped) return summary;
      const weight = Number(item.weight) || 0;
      const kind = String(item.code || '').trim().charAt(0).toUpperCase();
      summary.total += weight;
      if (kind === 'K' || kind === 'S' || kind === 'B') summary[kind] += weight;
      return summary;
    },
    { total: 0, K: 0, S: 0, B: 0 },
  ), [mappedKsbs]);

  const ksbCodes = mappedKsbs.map(item => item.code);
  const ksbWeights = Object.fromEntries(
    mappedKsbs.map(item => [item.code, Number(item.weight) || 0]),
  );
  const wordCount = reflection.trim().split(/\s+/).filter(Boolean).length;
  const learningReady = wordCount >= 100;
  const missingKsbInputs = ksbCodes.flatMap(code => {
    const missing = [
      !ksbExplanations[code]?.trim() && 'explanation',
      confidenceBefore[code] == null && 'confidence before',
      confidenceAfter[code] == null && 'confidence after',
    ].filter(Boolean);
    return missing.length ? [`${code}: ${missing.join(', ')}`] : [];
  });
  const ksbReady = ksbCodes.length === 0
    ? !selectionRequired
    : missingKsbInputs.length === 0;
  const applicationReady = Boolean(applicationType && applicationText.trim());
  const allEvidenceFileNames = [
    ...storedEvidenceFileNames,
    ...evidenceFiles.map(file => file.name),
  ];
  const evidenceReady = allEvidenceFileNames.length === 0 || coachVisibilityConfirmed;
  const benefitReady = selectedBenefits.length > 0 && Boolean(benefitExplanation.trim());
  const validTime = readOnlyTime && allowAdditionalTime ? true : usesClock ? selectedSeconds != null
    : actualTime.trim() !== '' && Number.isFinite(Number(actualTime)) && Number(actualTime) >= 0;
  const additionalSeconds = addTime && (!timeReceipt || timeOperation) ? Math.round(Number(additionalMinutes) * 60) : 0;
  const validAdditionalTime = !allowAdditionalTime || !addTime || Boolean((additionalTimeAvailable || timeReceipt) && additionalMinutes.trim()
    && Number.isFinite(Number(additionalMinutes)) && Number(additionalMinutes) > 0 && additionalSeconds <= 8 * 3600);
  const otjhReady = Boolean(validTime && dateCompleted && paidHours && otjhConfirmed && validAdditionalTime);
  const canSubmit = learningReady && ksbReady && applicationReady && evidenceReady
    && benefitReady && otjhReady && signedDeclaration && validAdditionalTime;

  const readiness: Record<TabId, boolean> = {
    learning: learningReady,
    ksbs: ksbReady,
    apply: applicationReady,
    evidence: evidenceReady,
    benefit: benefitReady,
    otjh: otjhReady,
    review: canSubmit,
  };

  const checklist = [
    { label: 'Reflection (≥ 100 words)', complete: learningReady },
    {
      label: selectionRequired
        ? 'Selected KSBs explained and rated (any K, S or B)'
        : ksbCodes.length ? 'Mapped KSBs explained and rated' : 'No mapped KSBs to rate',
      complete: ksbReady,
    },
    { label: 'Workplace application or support request', complete: applicationReady },
    { label: 'Consent confirmed (if evidence uploaded)', complete: evidenceReady },
    { label: 'Employer benefit selected and explained', complete: benefitReady },
    { label: 'OTJH confirmed', complete: otjhReady },
    { label: 'Signed declaration', complete: signedDeclaration },
  ];

  const qualityChecks = [
    learningReady,
    ksbReady,
    applicationReady,
    benefitReady,
    otjhReady,
    signedDeclaration,
  ];
  const qualityScore = Math.round(
    (qualityChecks.filter(Boolean).length / qualityChecks.length) * 100,
  );
  const qualitySuggestions = [
    ...(wordCount === 0
      ? ['No learning reflection has been provided']
      : !learningReady
        ? [`Increase the reflection to at least 100 words (currently ${wordCount})`]
        : []),
    ...(!ksbReady
      ? [selectionRequired && ksbCodes.length === 0
        ? 'Select at least one relevant KSB; you do not need one from each category'
        : 'Explain and rate each selected KSB']
      : []),
    ...(!applicationReady ? ['Describe workplace application or the support you need'] : []),
    ...(!benefitReady ? ['Select and explain an employer or business benefit'] : []),
    ...(!otjhReady ? ['Complete and confirm the OTJH record'] : []),
    ...(allEvidenceFileNames.length > 0 && !coachVisibilityConfirmed
      ? ['Confirm permission and consent for the uploaded evidence']
      : []),
    ...(!signedDeclaration ? ['Confirm the learner declaration and signature'] : []),
  ];
  const qualitySummary = qualityScore === 100
    ? 'Your reflection is complete and clearly demonstrates your learning, workplace application and employer benefit.'
    : wordCount === 0
      ? 'This reflection is currently empty and requires your input to demonstrate your learning and its application.'
      : 'Your reflection has a good start, but some areas still need attention before it is ready for tutor review.';

  const activeIndex = TABS.findIndex(item => item.id === tab);
  const completedSections = TABS.filter(item => readiness[item.id]).length;
  const progress = Math.round((completedSections / TABS.length) * 100);
  const submissionLocked = submissionStatus === 'accepted';
  const draftPayload: LearningReflectionSubmissionInput | null = learnerKind && learnerId && evidenceSectionRef ? {
    submissionMode: 'draft', learnerKind, learnerId, learnerName, programmeName,
    activityType: noun, activityId: evidenceSectionRef, activityTitle,
    moduleTitle: moduleLabel, weekTitle: weekLabel, plannedOtjh: plannedTimeLabel,
    learningReflection: reflection, ksbCodes, ksbWeights, ksbExplanations,
    confidenceBefore, confidenceAfter, applicationType, applicationText,
    evidenceFiles: allEvidenceFileNames, evidenceConsentConfirmed: coachVisibilityConfirmed,
    selectedBenefits, benefitExplanation, actualTimeHours: actualTimeHours(), reflectionTimeEdited: timeEdited,
    completedDuringPaidHours: paidHours, dateCompleted, otjhConfirmed, signedDeclaration, qualityScore,
    ...(allowAdditionalTime && (!timeReceipt || timeOperation) ? { additionalReflectionSeconds: additionalSeconds } : {}),
    ...(timeOperation && addTime ? { reflectionTimeOperation: timeOperation } : {}),
  } : null;
  const draftSerialized = JSON.stringify(draftPayload);
  const unchangedSubmission = allowAdditionalTime && submissionStatus === 'submitted_for_tutor_review' && submittedSnapshot === draftSerialized;
  const editableDraft = !submissionLocked && submissionStatus !== 'submitted_for_tutor_review';
  const autosave = useReflectionAutosave(draftPayload,
    Boolean(draftKey && loadedDraftKey === draftKey && serverLoaded && !loadingExisting && editableDraft));

  useEffect(() => {
    if (allowAdditionalTime && serverLoaded && !loadingExisting && submissionStatus === 'submitted_for_tutor_review' && submittedSnapshot === null) {
      setSubmittedSnapshot(draftSerialized);
    }
  }, [allowAdditionalTime, serverLoaded, loadingExisting, submissionStatus, submittedSnapshot, draftSerialized]);

  useEffect(() => {
    if (!learnerKind || !learnerId || !evidenceSectionRef) return;

    let cancelled = false;
    setLoadingExisting(true);
    setServerLoaded(false);
    setReflectionSaveError('');

    let localDraft: (Partial<StoredLearningReflectionSubmission> & { tab?: TabId; synced?: boolean }) | null = null;
    try {
      const raw = draftKey ? localStorage.getItem(draftKey) : null;
      localDraft = raw ? JSON.parse(raw) : null;
    } catch { /* Server loading still works when browser storage is unavailable. */ }

    const restore = (saved: Partial<StoredLearningReflectionSubmission> & { tab?: TabId }) => {
      if (initialTab !== 'learning') setTab(initialTab);
      else if (saved.tab && TABS.some(item => item.id === saved.tab)) setTab(saved.tab);
      setSubmissionStatus(saved.status || '');
      setSubmittedSnapshot(null);
      setCoachFeedback(saved.coachFeedback || null);
      setFeedbackUpdatedAt(saved.feedbackUpdatedAt || null);
      setReflection(saved.learningReflection || '');
      setSelectedKsbs(Array.isArray(saved.ksbCodes) ? saved.ksbCodes : []);
      setSavedKsbWeights(saved.ksbWeights || {});
      setKsbExplanations(saved.ksbExplanations || {});
      setConfidenceBefore(saved.confidenceBefore || {});
      setConfidenceAfter(saved.confidenceAfter || {});
      setApplicationType(saved.applicationType || '');
      setApplicationText(saved.applicationText || '');
      setStoredEvidenceFileNames(Array.isArray(saved.evidenceFiles) ? saved.evidenceFiles : []);
      setCoachVisibilityConfirmed(Boolean(saved.evidenceConsentConfirmed));
      setSelectedBenefits(Array.isArray(saved.selectedBenefits) ? saved.selectedBenefits : []);
      setBenefitExplanation(saved.benefitExplanation || '');
      setActualTime(savedActualTime(saved.actualTimeHours || '', inMinutes) || (readOnlyTime && allowAdditionalTime ? '' : plannedHours));
      setTimeEdited(Boolean(saved.reflectionTimeEdited));
      if (allowAdditionalTime) {
        const receipt = saved.lectureReflectionTime || null;
        const seconds = receipt?.seconds ?? saved.additionalReflectionSeconds ?? 0;
        setTimeReceipt(receipt);
        setTimeOperation(null);
        setAddTime(seconds > 0);
        setAdditionalMinutes(seconds > 0 ? String(seconds / 60) : '');
        try {
          const raw = draftKey ? localStorage.getItem(`${draftKey}:time-action`) : null;
          const local = raw ? JSON.parse(raw) as { operation: ReflectionTimeOperation; minutes: string } : null;
          const server = saved.lectureReflectionPendingTime;
          const pending = [local, server ? { operation: server.operation, minutes: server.seconds > 0 ? String(server.seconds / 60) : '' } : null]
            .find(value => value?.operation && value.operation.expectedProgressEntryId === (receipt?.progressEntryId || 0)
              && value.operation.expectedReflectionSeconds === (receipt?.seconds || 0));
          if (pending && saved.status !== 'accepted') {
            setTimeOperation(pending.operation); setAddTime(true); setAdditionalMinutes(pending.minutes);
          }
        } catch { /* The server record remains authoritative if recovery storage is unavailable. */ }
      }
      setEditedClock((readOnlyTime || saved.reflectionTimeEdited) && saved.actualTimeHours?.trim() && Number.isFinite(Number(saved.actualTimeHours))
        ? formatClock(Math.round(Number(saved.actualTimeHours) * 3600)) : null);
      setPaidHours(saved.completedDuringPaidHours || 'yes');
      setDateCompleted(saved.dateCompleted || new Date().toISOString().split('T')[0]);
      setOtjhConfirmed(Boolean(saved.otjhConfirmed));
      setSignedDeclaration(Boolean(saved.signedDeclaration));
      setAiChecked((saved.qualityScore || 0) > 0);
    };

    void loadLearningReflectionSubmission({
      learnerKind,
      learnerId,
      activityType: noun,
      activityId: evidenceSectionRef,
    })
      .then(saved => {
        if (cancelled) return;
        setLoadedDraftKey(draftKey);
        setServerLoaded(true);
        if (localDraft && (!saved || !['accepted', 'submitted_for_tutor_review'].includes(saved.status))) {
          // A successfully saved browser copy must not overwrite a newer server
          // draft edited on another device. Keep its last-open section only.
          restore(saved && localDraft.synced ? { ...saved, tab: localDraft.tab }
            : { ...saved, ...localDraft, status: saved?.status || 'draft' });
        } else if (saved) {
          restore(saved);
          if (draftKey && ['accepted', 'submitted_for_tutor_review'].includes(saved.status)) {
            try { localStorage.removeItem(draftKey); } catch { /* The server record remains authoritative. */ }
          }
        }
      })
      .catch(error => {
        if (!cancelled) {
          if (localDraft) restore(localDraft);
          setLoadedDraftKey(draftKey);
          setReflectionSaveError(
            error instanceof Error ? error.message : 'Could not load the saved reflection.',
          );
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingExisting(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [evidenceSectionRef, learnerId, learnerKind, noun, plannedHours, inMinutes, draftKey, loadAttempt, readOnlyTime, allowAdditionalTime, initialTab]);

  // Persist each edit locally so leaving the activity does not lose progress.
  // Files themselves are uploaded by the evidence flow; only uploaded names are stored.
  useEffect(() => {
    if (!draftKey || loadedDraftKey !== draftKey || loadingExisting || submissionStatus === 'accepted'
      || submissionStatus === 'submitted_for_tutor_review') return;
    try {
      localStorage.setItem(draftKey, JSON.stringify({ ...JSON.parse(draftSerialized), tab, synced: autosave.saved }));
      setLocalRecoveryAvailable(true);
    } catch { setLocalRecoveryAvailable(false); }
  }, [draftKey, loadedDraftKey, loadingExisting, submissionStatus, tab, draftSerialized, autosave.saved]);

  useEffect(() => {
    if ((!editableDraft && !timeOperation) || !draftKey || loadedDraftKey !== draftKey || (!timeOperation && autosave.saved)) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [editableDraft, draftKey, loadedDraftKey, autosave.saved, timeOperation]);

  useEffect(() => {
    if (!allowAdditionalTime || !serverLoaded || !draftKey || loadedDraftKey !== draftKey) return;
    try {
      if (timeOperation && addTime) localStorage.setItem(`${draftKey}:time-action`, JSON.stringify({ operation: timeOperation, minutes: additionalMinutes }));
      else localStorage.removeItem(`${draftKey}:time-action`);
    } catch { setLocalRecoveryAvailable(false); }
  }, [allowAdditionalTime, serverLoaded, draftKey, loadedDraftKey, timeOperation, addTime, additionalMinutes]);

  const handleNext = () => {
    const nextTab = TABS[activeIndex + 1];
    if (nextTab) setTab(nextTab.id);
  };

  const handleSubmit = async (mode: 'draft' | 'submit' = 'submit', declaredAt?: string) => {
    if (submissionInFlightRef.current) return;
    if (submissionLocked) {
      setReflectionSaveError('This reflection has already been accepted and can no longer be changed.');
      return;
    }
    if (mode === 'submit' && !canSubmit) {
      const firstIncomplete = TABS.find(item => !readiness[item.id]);
      if (firstIncomplete && firstIncomplete.id !== 'review') setTab(firstIncomplete.id);
      return;
    }

    if (!draftPayload || !serverLoaded) {
      setReflectionSaveError('This activity is missing the learner details required to save the submission.');
      return;
    }

    const result: ReflectionSubmission = {
      ksbs: ksbCodes,
      feedback: reflection.trim(),
      reportedTime: selectedSeconds != null
        ? `${selectedSeconds / 60} minutes`
        : inMinutes && actualTime.trim() ? `${actualTime.trim()} minutes` : actualTime.trim(),
      ...(selectedSeconds != null ? { timeTakenSeconds: selectedSeconds }
        : timeEdited && validTime ? { timeTakenSeconds: Math.round(Number(actualTimeHours()) * 3600) } : {}),
      ...(timeEdited ? { timeEntrySource: 'input' as const } : {}),
      confidenceBefore,
      confidenceAfter,
      ksbExplanations,
      applicationType,
      applicationText: applicationText.trim(),
      evidenceFiles: allEvidenceFileNames,
      coachVisibilityConfirmed,
      selectedBenefits,
      benefitExplanation: benefitExplanation.trim(),
      completedDuringPaidHours: paidHours,
      dateCompleted,
      signedDeclaration,
      ...(allowAdditionalTime ? { additionalReflectionSeconds: additionalSeconds } : {}),
      ...(timeOperation ? { reflectionTimeChoice: timeOperation.choice } : {}),
    };

    submissionInFlightRef.current = true;
    if (mode === 'submit' && allowAdditionalTime && addTime && (!timeReceipt || timeOperation) && !declaredAt
      && !await confirmTime(additionalSeconds)) {
      submissionInFlightRef.current = false;
      setTab('otjh');
      return;
    }
    if (mode === 'submit' && !readOnlyTime && (timeEdited || selectedTimeSource === 'input' || !usesClock)
      && !await confirmTime(selectedSeconds ?? Math.round(Number(actualTimeHours()) * 3600))) {
      submissionInFlightRef.current = false;
      setTab('otjh');
      requestAnimationFrame(() => timeInputRef.current?.focus());
      return;
    }
    if (mode === 'submit') autosave.pause();
    setReflectionSaving(true);
    setReflectionSaveError('');
    try {
      const saved = await autosave.save({ ...draftPayload, submissionMode: mode,
        ...(mode === 'draft' ? { reflectionDraftIntent: 'manual' as const } : {}),
        ...(declaredAt ? { declaredCompletedAt: declaredAt } : {}),
        ...(mode === 'submit' ? {
          learningReflection: reflection.trim(), applicationText: applicationText.trim(), benefitExplanation: benefitExplanation.trim(),
        } : {}),
      });
      if (mode === 'draft') {
        setSubmissionStatus(saved.status || 'draft');
        setSubmittedSnapshot(null);
        if ((!saved.status || saved.status === 'draft') && submissionStatus === 'submitted_for_tutor_review') autosave.resume();
      }
      if (mode === 'submit') {
        if (saved.lectureReflectionTime) {
          setTimeReceipt(saved.lectureReflectionTime);
          setAdditionalMinutes(String(saved.lectureReflectionTime.seconds / 60));
          setTimeOperation(null);
          try { if (draftKey) localStorage.removeItem(`${draftKey}:time-action`); } catch { setLocalRecoveryAvailable(false); }
        }
        setTimeCorrection(null);
        setSubmissionStatus(saved.status || 'submitted_for_tutor_review');
        setSubmittedSnapshot(null);
        try { if (draftKey) localStorage.removeItem(draftKey); } catch { /* Storage unavailable. */ }
        await onSubmit(result);
      }
    } catch (error) {
      // Draft failures are displayed by autosave and cleared by its next
      // successful retry. Completion failures also need to remain visible.
      if (mode === 'submit') {
        if (error instanceof CompletionValidationError) setTimeCorrection(error);
        setReflectionSaveError(error instanceof Error ? error.message : 'Could not save the reflection for tutor review.');
        autosave.resume();
      }
    } finally {
      submissionInFlightRef.current = false;
      setReflectionSaving(false);
    }
  };

  const proofreadReflection = async () => {
    if (!reflection.trim()) return;
    setProofreading(true);
    setVoiceError('');
    try {
      const result = await proofreadLearningReflection(reflection, {
        activityTitle,
        moduleLabel,
        weekLabel,
      });
      setReflection(result.text);
    } catch (error) {
      setVoiceError(error instanceof Error ? error.message : 'The reflection could not be proofread.');
    } finally {
      setProofreading(false);
    }
  };

  const releaseMicrophone = useCallback(() => {
    microphoneStreamRef.current?.getTracks().forEach(track => track.stop());
    microphoneStreamRef.current = null;
    if (recordingTimeoutRef.current !== null) {
      window.clearTimeout(recordingTimeoutRef.current);
      recordingTimeoutRef.current = null;
    }
  }, []);

  useEffect(() => () => {
    if (mediaRecorderRef.current?.state === 'recording') {
      mediaRecorderRef.current.onstop = null;
      mediaRecorderRef.current.stop();
    }
    releaseMicrophone();
  }, [releaseMicrophone]);

  const processVoiceRecording = async (audio: Blob) => {
    if (!audio.size) {
      setVoiceError('No audio was captured. Please try again.');
      return;
    }
    setVoiceProcessing(true);
    setVoiceError('');
    try {
      const result = await transcribeVoiceReflection(audio, {
        activityTitle,
        moduleLabel,
        weekLabel,
      });
      setReflection(previous => [previous.trim(), result.text.trim()].filter(Boolean).join('\n\n'));
    } catch (error) {
      setVoiceError(error instanceof Error ? error.message : 'The recording could not be processed.');
    } finally {
      setVoiceProcessing(false);
    }
  };

  const startRecording = async () => {
    setVoiceError('');
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setVoiceError('Voice recording is not supported by this browser.');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
        },
      });
      const preferredTypes = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'];
      const mimeType = preferredTypes.find(type => MediaRecorder.isTypeSupported(type));
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      microphoneStreamRef.current = stream;
      mediaRecorderRef.current = recorder;
      audioChunksRef.current = [];
      recorder.ondataavailable = event => {
        if (event.data.size) audioChunksRef.current.push(event.data);
      };
      recorder.onerror = () => {
        setVoiceError('The microphone recording failed. Please try again.');
        setRecording(false);
        releaseMicrophone();
      };
      recorder.onstop = () => {
        const audio = new Blob(audioChunksRef.current, { type: recorder.mimeType || 'audio/webm' });
        audioChunksRef.current = [];
        setRecording(false);
        releaseMicrophone();
        void processVoiceRecording(audio);
      };
      recorder.start(1000);
      setRecording(true);
      recordingTimeoutRef.current = window.setTimeout(() => {
        if (recorder.state === 'recording') recorder.stop();
      }, 5 * 60 * 1000);
    } catch (error) {
      releaseMicrophone();
      setRecording(false);
      if (error instanceof DOMException && error.name === 'NotAllowedError') {
        setVoiceError('Microphone access was blocked. Allow microphone access and try again.');
      } else {
        setVoiceError('The microphone could not be started. Please try again.');
      }
    }
  };

  const stopRecording = () => {
    const recorder = mediaRecorderRef.current;
    if (recorder?.state === 'recording') recorder.stop();
  };

  const handleEvidenceUpload = async (files: File[]) => {
    setEvidenceUploadError('');
    if (!learnerKind || !learnerId || !evidenceSectionRef) {
      setEvidenceUploadError('This activity is missing the learner details required for evidence upload.');
      if (fileInputRef.current) fileInputRef.current.value = '';
      return;
    }

    setEvidenceUploading(true);
    try {
      for (const file of files) {
        if (file.size > 50 * 1024 * 1024) {
          throw new Error(`${file.name} exceeds the 50 MB size limit.`);
        }
        await uploadEvidence(learnerKind, learnerId, file, evidenceSectionRef, {
          moduleTitle: moduleLabel || null,
          weekTitle: weekLabel || null,
          componentId: evidenceSectionRef,
          componentTitle: activityTitle || null,
          componentType: noun,
        });
        setEvidenceFiles(previous => [...previous, file]);
      }
    } catch (error) {
      setEvidenceUploadError(error instanceof Error ? error.message : 'Evidence upload failed.');
    } finally {
      setEvidenceUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const timeInput = (location: string) => (
    <div>
      <Field label={readOnlyTime ? 'Recorded session time (reference)' : usesClock ? 'Selected activity time' : `Actual time spent (${inMinutes ? 'minutes' : 'hours'})`}>
        <input
          ref={timeInputRef}
          type={usesClock || (readOnlyTime && allowAdditionalTime) ? 'text' : 'number'}
          min={usesClock ? undefined : '0'}
          step={usesClock ? undefined : inMinutes ? '1' : '0.25'}
          value={readOnlyTime && allowAdditionalTime ? timeReceipt ? formatClock(timeReceipt.countedSeconds) : usesClock ? clockValue : 'Not recorded' : usesClock ? clockValue : actualTime}
          readOnly={readOnlyTime}
          onChange={event => {
            if (readOnlyTime) return;
            setTimeEdited(true);
            if (usesClock) setEditedClock(event.target.value);
            else setActualTime(event.target.value);
          }}
          aria-invalid={!validTime}
          aria-describedby={`${timeHelpId}-${location}`}
          placeholder={usesClock ? 'HH:MM:SS' : inMinutes ? 'e.g. 30' : 'e.g. 2'}
          className="h-11 w-full rounded-xl border border-foreground-200 bg-white px-3 font-mono text-sm focus:border-primary-400 focus:outline-none"
        />
      </Field>
      <p id={`${timeHelpId}-${location}`} className="mt-2 text-sm text-foreground-700">
        {readOnlyTime ? allowAdditionalTime ? 'Your existing lecture time is kept. You can add reflection time separately below.' : 'Your session time and attendance stay unchanged. This reflection does not add study hours.'
          : usesClock ? 'Format: hours : minutes : seconds. For 30 minutes, enter 00:30:00.'
          : inMinutes ? 'Enter minutes. For 30 minutes, enter 30.'
          : 'Enter hours. For 30 minutes, enter 0.5; for 1 hour 30 minutes, enter 1.5.'}
      </p>
      {!submissionLocked && !readOnlyTime && <p className="mt-1 text-xs text-foreground-500">
        {usesClock && !validTime ? 'Enter hours, minutes and seconds, for example 00:30:00.'
          : 'You can increase or reduce this time. Your final value will be saved.'}
      </p>}
      {allowAdditionalTime && <div className="mt-4 space-y-2 rounded-xl border border-primary-200 bg-white p-3">
        <label className="flex items-center gap-2 text-sm font-semibold">
          <input type="checkbox" checked={addTime} disabled={submissionLocked || Boolean(timeReceipt && !timeOperation) || (!additionalTimeAvailable && !addTime)} onChange={event => {
            if (!event.target.checked) {
              setTimeOperation(null); setAddTime(Boolean(timeReceipt)); setAdditionalMinutes(timeReceipt ? String(timeReceipt.seconds / 60) : '');
              return;
            }
            setAddTime(true);
            if (event.target.checked && !timeOperation) setTimeOperation({ id: crypto.randomUUID(), choice: 'add', reason: '',
              expectedReflectionSeconds: timeReceipt?.seconds || 0, expectedProgressEntryId: timeReceipt?.progressEntryId || 0 });
          }} />
          {timeOperation?.choice === 'correct' ? 'Correct recorded reflection time' : timeOperation?.choice === 'retry'
            ? 'Record another reflection attempt' : 'Add more learning time for this reflection'}
        </label>
        <p className="text-xs text-foreground-600">Enter only reflection writing time. Your lecture time and attendance are kept. Each confirmed time action is recorded once.</p>
        {!submissionLocked && additionalTimeAvailable && <button type="button" disabled={reflectionSaving || submitting || !serverLoaded}
          onClick={() => setTimeChoicesOpen(true)} className="rounded-lg border border-primary-300 px-3 py-2 text-sm font-semibold text-primary-700">Manage reflection time</button>}
        {timeOperation && <button type="button" onClick={() => {
          setTimeOperation(null); setAddTime(Boolean(timeReceipt)); setAdditionalMinutes(timeReceipt ? String(timeReceipt.seconds / 60) : '');
        }} className="ml-2 text-sm font-semibold underline">Cancel time action</button>}
        {submissionLocked && <p className="text-sm text-foreground-700">This reflection is accepted. Ask your coach to review any time correction.</p>}
        {!additionalTimeAvailable && !timeReceipt && <p className="text-sm text-foreground-700">Complete the lecture through the existing submission or attendance process before adding reflection time. You can still save this reflection without adding time.</p>}
        {addTime && <Field label={timeOperation && timeOperation.choice !== 'add' ? 'Reflection time for this action (minutes)' : 'Additional reflection time (minutes)'}>
          <input type="number" min="1" max="480" step="1" value={additionalMinutes} readOnly={submissionLocked || Boolean(timeReceipt && !timeOperation) || !additionalTimeAvailable}
            onChange={event => { if ((!timeReceipt || timeOperation) && additionalTimeAvailable) setAdditionalMinutes(event.target.value); }}
            aria-invalid={!validAdditionalTime} className="h-11 w-full rounded-xl border px-3 font-mono text-sm" />
        </Field>}
        {addTime && additionalTimeAvailable && !validAdditionalTime && <p role="alert" className="text-sm text-red-700">Enter a reflection duration greater than zero, up to 480 minutes. The combined activity total cannot exceed 8 hours.</p>}
        {timeReceipt && <p role="status" className="text-sm text-emerald-800">{timeReceipt.seconds / 60} minutes of reflection time have already been added. Saving this reflection again will not add them twice.</p>}
        {timeOperation && addTime && validAdditionalTime && <p role="status" className="text-sm text-primary-800">
          {timeOperation.choice === 'correct' ? 'Correction' : timeOperation.choice === 'retry' ? 'Another attempt' : 'Addition'}:
          {' '}reflection time will be {formatClock(applyActivityTime(timeReceipt?.seconds || 0, additionalSeconds, timeOperation.choice))}.
          {timeReceipt ? <> Activity total will be {formatClock(Math.max(0, timeReceipt.countedSeconds - timeReceipt.seconds)
            + applyActivityTime(timeReceipt.seconds, additionalSeconds, timeOperation.choice))}.</>
            : ' The server will confirm the activity total on submission.'}
        </p>}
      </div>}
    </div>
  );

  return (
    <div className="w-full bg-[#f7fbff] rounded-2xl border border-[#bcc6d1] shadow-xl overflow-hidden">
      {timeConfirmation}
      {guidanceWorkflow && <GuidanceScreenRegistration workflow={guidanceWorkflow} page={noun === 'quiz' ? 'Quiz' : 'Reading Room'} dialog="Activity reflection" step={tab} priority={90}
        state={submissionLocked || unchangedSubmission ? 'complete' : submitting || reflectionSaving || loadingExisting ? 'loading' : 'available'}
        next={submissionLocked || unchangedSubmission ? undefined : tab === 'review' ? 'reflection-submit' : 'reflection-next'}
        actions={[{ target: 'reflection-next', label: 'Next', instruction: 'Complete the fields and declarations shown in this section yourself, then select Next.' },
          { target: 'reflection-submit', label: 'Submit', instruction: 'Review the reflection and time claims. Select Submit yourself when ready.', enabled: !submitting && !reflectionSaving && !loadingExisting && serverLoaded && canSubmit && !unchangedSubmission }]} />}
      {timeChoicesOpen && <ActivityRetakeTimeDialog previousSeconds={timeReceipt?.seconds || 0}
        timeLabel="Previously recorded reflection time" notice="These choices affect reflection writing time only. Lecture time and attendance are kept."
        onClose={() => setTimeChoicesOpen(false)} onChoose={(choice, reason) => {
          setTimeOperation({ id: crypto.randomUUID(), choice, reason, expectedReflectionSeconds: timeReceipt?.seconds || 0,
            expectedProgressEntryId: timeReceipt?.progressEntryId || 0 });
          setAddTime(true); setAdditionalMinutes(choice === 'correct' ? String((timeReceipt?.seconds || 0) / 60) : '');
          setTimeChoicesOpen(false); setTab('otjh');
        }} />}
      {timeCorrection && <CompletionTimeDialog reason={timeCorrection.reason} holidayName={timeCorrection.holidayName}
        holidays={workingHoursHolidays} submitting={reflectionSaving} serverError={reflectionSaveError}
        onSubmit={declaredAt => { void handleSubmit('submit', declaredAt); }} onClose={() => setTimeCorrection(null)} />}
      <div className="p-5 md:px-8 md:pt-7 md:pb-5">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-xs font-medium uppercase tracking-widest text-[#607086]">
              {[weekLabel, moduleLabel, noun].filter(Boolean).join(' · ')}
            </p>
            <h1 className="mt-1 text-xl font-heading font-bold text-[#142033]">
              My Learning Evidence and Reflection
            </h1>
            <p className="mt-0.5 text-sm text-[#607086]">
              {activityTitle || `Complete your ${noun} reflection`}
            </p>
          </div>
          {onClose && (
            <button
              onClick={onClose}
              aria-label="Close reflection"
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-[#607086] transition-colors hover:bg-[#e7eef5] hover:text-[#142033]"
            >
              <AppIcon className="ri-close-line text-xl" />
            </button>
          )}
        </div>

        <div className="mt-5 grid grid-cols-2 gap-4 rounded-xl border border-[#d4e0eb] bg-[#eef6fd] px-4 py-4 md:grid-cols-4 md:px-5">
          <MetaItem label="Learner" value={learnerName} />
          <MetaItem label="Programme" value={programmeName} />
          <MetaItem label="Planned OTJH" value={plannedTimeLabel || 'Not set'} />
          <MetaItem
            label="Selected KSBs"
            value={ksbCodes.length ? ksbCodes.join(', ') : 'None'}
          />
        </div>

        <div className="mt-7 flex items-center gap-3">
          <div className="h-2 flex-1 overflow-hidden rounded-full bg-[#cbd3dc]">
            <div className="h-full rounded-full bg-[#102d52] transition-all" style={{ width: `${progress}%` }} />
          </div>
          <span className="text-sm text-[#607086]">{progress}%</span>
        </div>

        <div className="mt-6 overflow-x-auto">
          <div className="grid min-w-[680px] grid-cols-7 rounded-xl bg-[#e7eef5]">
            {TABS.map(item => (
              <button
                key={item.id}
                onClick={() => setTab(item.id)}
                className={`rounded-xl px-3 py-2.5 text-sm transition-colors ${
                  tab === item.id
                    ? 'bg-[#f7fbff] font-medium text-[#142033] shadow-sm ring-2 ring-inset ring-[#3191cf]'
                    : readiness[item.id]
                      ? 'text-emerald-700'
                      : 'text-[#607086] hover:text-[#142033]'
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {loadingExisting && (
        <div className="border-t border-[#d7e0e8] bg-white px-5 py-3 text-sm text-[#607086] md:px-8"><LoadingSkeleton label="Loading your saved reflection..." variant="rows" /></div>
      )}

      {submissionLocked && (
        <div className="border-t border-emerald-200 bg-emerald-50 px-5 py-4 md:px-8">
          <div className="flex items-start gap-3">
            <AppIcon className="ri-lock-2-line mt-0.5 text-lg text-emerald-700" />
            <div>
              <p className="text-sm font-semibold text-emerald-900">
                Accepted by your coach — this submission is now locked.
              </p>
              <p className="mt-1 text-xs leading-relaxed text-emerald-800">
                You can review the submitted information, but you cannot edit it, upload more evidence or submit it again.
              </p>
              {coachFeedback && <FeedbackUpdatedLabel at={feedbackUpdatedAt} />}
              {coachFeedback && (
                <p className="mt-2 rounded-lg border border-emerald-200 bg-white/70 px-3 py-2 text-sm text-emerald-900">
                  <strong>Coach feedback:</strong> {coachFeedback}
                </p>
              )}
            </div>
          </div>
        </div>
      )}

      {allowAdditionalTime && submissionStatus === 'submitted_for_tutor_review' && <p role="status" className="border-t border-emerald-200 bg-emerald-50 px-5 py-3 text-sm font-semibold text-emerald-900 md:px-8">
        Submitted for tutor review. Your reflection is saved and awaiting review.
      </p>}

      <fieldset
        disabled={submissionLocked || loadingExisting || reflectionSaving || submitting}
        className="min-w-0 border-t border-[#d7e0e8] px-5 py-5 disabled:cursor-not-allowed md:px-8 md:py-6"
      >
        {tab === 'learning' && (
          <section>
            <div className="mb-5 max-w-sm">{timeInput('learning')}</div>
            <h2 className="text-base font-semibold text-[#142033]">What have you learnt from this activity?</h2>
            <p className="mt-1 text-sm text-[#607086]">
              Explain the key ideas, methods, models, tools, concepts or techniques you have understood. Aim for at least 100 words.
            </p>
            <textarea
              value={reflection}
              onChange={event => setReflection(event.target.value)}
              rows={8}
              placeholder="Type or use the microphone..."
              className="mt-4 w-full resize-none rounded-xl border border-[#d3dee8] bg-[#f8fcff] px-4 py-3 text-base text-[#142033] shadow-sm focus:border-[#3191cf] focus:outline-none focus:ring-2 focus:ring-[#3191cf]/20"
            />
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button
                onClick={recording ? stopRecording : startRecording}
                disabled={voiceProcessing}
                className={`inline-flex items-center gap-2 rounded-xl border px-4 py-2.5 text-sm font-medium shadow-sm ${
                  recording
                    ? 'border-red-300 bg-red-50 text-red-700'
                    : 'border-[#d3dee8] bg-[#f8fcff] text-[#24354a] disabled:cursor-not-allowed disabled:opacity-60'
                }`}
              >
                <AppIcon className={`${voiceProcessing ? 'ri-loader-4-line animate-spin' : recording ? 'ri-stop-circle-line' : 'ri-mic-line'} text-lg`} />
                {voiceProcessing ? 'Processing recording...' : recording ? 'Stop recording' : 'Record my answer'}
              </button>
              <button
                onClick={proofreadReflection}
                disabled={!reflection.trim() || proofreading}
                className="inline-flex items-center gap-2 rounded-xl border border-[#d3dee8] bg-[#f8fcff] px-4 py-2.5 text-sm font-medium text-[#7a8797] shadow-sm disabled:cursor-not-allowed disabled:opacity-50"
              >
                <AppIcon className={`${proofreading ? 'ri-loader-4-line animate-spin' : 'ri-sparkling-line'} text-lg`} />
                {proofreading ? 'Improving wording...' : 'Proofread & improve my wording'}
              </button>
              <p className={`ml-auto text-sm ${learningReady ? 'text-emerald-600' : 'text-[#607086]'}`}>
                {wordCount} words
              </p>
            </div>
            <p className="mt-3 text-xs text-[#607086]">
              AI can help improve your wording, but the final answer must be based on your real learning and workplace experience.
            </p>
            {recording && (
              <p className="mt-2 text-xs font-medium text-red-600">
                <AppIcon className="ri-record-circle-line mr-1 animate-pulse" />
                Recording in English... select Stop recording when you finish.
              </p>
            )}
            {voiceError && (
              <p className="mt-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
                {voiceError}
              </p>
            )}
          </section>
        )}

        {tab === 'ksbs' && (
          <section>
            <h2 className="text-sm font-semibold text-foreground-900">KSB confidence check</h2>
            <p className="mt-1 text-xs text-foreground-500">
              {selectionRequired
                ? hasAuthoredKsbs
                  ? `Mapped KSBs are selected automatically for a new reflection. Keep at least one relevant KSB this ${noun} developed, then explain and rate your selection.`
                  : `Select at least one relevant programme KSB this ${noun} developed. You do not need to select from every K, S and B category. Explain and rate only the KSBs you select.`
                : `Explain each mapped KSB, then rate your confidence before and after this ${noun}.`}
            </p>

            {hasMappedSelection && (
              <div className="mt-4 overflow-hidden rounded-2xl border border-primary-200 bg-gradient-to-r from-primary-50 via-white to-white shadow-sm">
                <div className="flex flex-col gap-4 p-4 sm:flex-row sm:items-center sm:justify-between">
                  <div>
                    <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-primary-500">Curriculum mapping</p>
                    <div className="mt-1 flex items-baseline gap-2">
                      <span className="text-2xl font-bold text-primary-800">{formatKsbWeight(mappedKsbWeightSummary.total)}</span>
                      <span className="text-xs font-medium text-foreground-500">selected mapped weight</span>
                    </div>
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    {[
                      { key: 'K' as const, label: 'Knowledge', className: 'bg-violet-50 text-violet-700 ring-violet-100' },
                      { key: 'S' as const, label: 'Skills', className: 'bg-sky-50 text-sky-700 ring-sky-100' },
                      { key: 'B' as const, label: 'Behaviours', className: 'bg-emerald-50 text-emerald-700 ring-emerald-100' },
                    ].map(group => (
                      <div key={group.key} className={`min-w-[88px] rounded-xl px-3 py-2 ring-1 ${group.className}`}>
                        <p className="text-[10px] font-semibold">{group.label}</p>
                        <p className="mt-0.5 text-base font-bold">{formatKsbWeight(mappedKsbWeightSummary[group.key])}</p>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}

            {selectionRequired && (
              <div className="mt-4 min-w-0 rounded-xl border border-foreground-200 bg-white p-3">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <p className="text-xs font-semibold text-foreground-700">{learnerKsbs.length ? 'Select the programme KSBs this activity developed' : 'Select the mapped KSBs this activity developed'}</p>
                  <span className="shrink-0 text-xs text-foreground-500">{ksbCodes.length} selected</span>
                </div>
                {hasAuthoredKsbs && learnerKsbs.length > 0 && <p className="mb-3 text-xs text-foreground-600">
                  Suggested KSBs are mapped to this activity. You can also choose other KSBs from your programme.
                </p>}
                <button ref={ksbPickerButton} type="button" aria-expanded={ksbPickerOpen} aria-controls={ksbPickerId}
                  onClick={() => setKsbPickerOpen(open => !open)}
                  className="flex w-full items-center justify-between gap-3 rounded-lg border border-foreground-300 bg-white px-3 py-2.5 text-left text-sm font-semibold text-foreground-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-400">
                  <span>Choose KSBs</span><AppIcon className={ksbPickerOpen ? 'ri-arrow-up-s-line' : 'ri-arrow-down-s-line'} />
                </button>
                {ksbPickerOpen && <div id={ksbPickerId} role="group" aria-label="KSB choices"
                  onKeyDown={event => { if (event.key === 'Escape') { setKsbPickerOpen(false); ksbPickerButton.current?.focus(); } }}
                  className="mt-2 rounded-lg border border-foreground-200 p-3">
                <label htmlFor={`${ksbPickerId}-search`} className="mb-1 block text-xs font-semibold text-foreground-700">Search KSBs</label>
                <input ref={ksbSearchInput} id={`${ksbPickerId}-search`} type="search" value={ksbSearch}
                  onChange={event => setKsbSearch(event.target.value)} placeholder="Search by code or description"
                  className="mb-3 w-full rounded-lg border border-foreground-300 px-3 py-2 text-sm focus:border-primary-400 focus:outline-none" />
                <div role="tablist" aria-label="KSB type" className="mb-3 inline-flex gap-1 rounded-lg bg-background-100 p-1">
                  {KSB_FILTERS.map(group => {
                    const count = programmeKsbGroups[group.key].length;
                    const selectedCount = programmeKsbGroups[group.key]
                      .filter(item => selectedKsbs.includes(item.code)).length;
                    const active = activeKsbGroup === group.key;
                    return (
                      <button
                        key={group.key}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        disabled={count === 0}
                        title={group.label}
                        onClick={() => setKsbGroup(group.key)}
                        className={`rounded-md px-3 py-1 text-xs font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                          active ? 'bg-white text-primary-700 shadow-sm' : 'text-foreground-600 hover:text-foreground-900'
                        }`}
                      >
                        {group.key === 'all' ? 'All' : group.key}
                        <span className="ml-1 font-normal text-foreground-500">
                          {selectedCount > 0 ? `${selectedCount}/${count}` : count}
                        </span>
                      </button>
                    );
                  })}
                </div>
                <div role="tabpanel" aria-label={KSB_FILTERS.find(group => group.key === activeKsbGroup)?.label} className="max-h-64 space-y-1.5 overflow-y-auto pr-1">
                  {visibleKsbs.length === 0 && <p role="status" className="p-3 text-sm text-foreground-500">No KSBs match your search in this category.</p>}
                  {visibleKsbs.map(item => {
                    const selected = selectedKsbs.includes(item.code);
                    return (
                      <label
                        key={item.code}
                        className={`flex cursor-pointer items-start gap-2 rounded-lg border px-3 py-2 transition-colors ${
                          selected
                            ? 'border-primary-500 bg-primary-50'
                            : 'border-foreground-200 hover:border-primary-300'
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={selected}
                          onChange={() => setSelectedKsbs(previous =>
                            previous.includes(item.code)
                              ? previous.filter(code => code !== item.code)
                              : [...previous, item.code]
                          )}
                          className="mt-0.5 shrink-0 accent-primary-600"
                        />
                        <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-semibold ${
                          selected ? 'bg-primary-100 text-primary-700' : 'bg-background-100 text-foreground-600'
                        }`}>{item.code}</span>
                        <span className="min-w-0 break-words text-xs leading-relaxed text-foreground-600">
                          {item.description || 'Description not available for this KSB.'}
                          {item.mapped && <span className="mt-1 block text-[10px] font-semibold text-primary-700">Suggested for this activity</span>}
                        </span>
                      </label>
                    );
                  })}
                </div>
                </div>}
              </div>
            )}

            <div className="mt-4 space-y-3">
              {mappedKsbs.map(item => {
                const hasExplanation = Boolean(ksbExplanations[item.code]?.trim());
                const hasRatings = confidenceBefore[item.code] != null && confidenceAfter[item.code] != null;
                const requirementsComplete = hasExplanation && hasRatings;

                return (
                <div key={item.code} className={`overflow-hidden rounded-2xl border bg-white shadow-sm transition ${
                  requirementsComplete ? 'border-emerald-200' : 'border-foreground-200'
                }`}>
                  <div className={`h-1 ${requirementsComplete ? 'bg-emerald-400' : 'bg-primary-400'}`} />
                  <div className="p-4">
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                      <div className="flex min-w-0 items-start gap-2">
                        <span className="shrink-0 rounded-full bg-primary-100 px-2 py-1 text-xs font-semibold text-primary-700">{item.code}</span>
                        <p className="text-xs leading-relaxed text-foreground-600">{item.description || 'Description not available for this KSB.'}</p>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        {(item.mapped || (item.savedOnly && item.weight > 0)) && (
                          <span className="rounded-lg bg-primary-50 px-2.5 py-1.5 text-[10px] font-bold text-primary-700 ring-1 ring-primary-100">
                            {formatKsbWeight(item.weight)} weight
                          </span>
                        )}
                        <span className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[10px] font-semibold ${
                          requirementsComplete
                            ? 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-100'
                            : 'bg-amber-50 text-amber-700 ring-1 ring-amber-100'
                        }`}>
                          <AppIcon className={requirementsComplete ? 'ri-check-line' : 'ri-time-line'} />
                          {requirementsComplete ? 'Evidence complete' : 'Needs input'}
                        </span>
                      </div>
                    </div>
                  {item.savedOnly && <p className="mt-3 rounded-lg bg-amber-50 p-3 text-xs text-amber-900">
                    This saved KSB is outside the current programme list. Your explanation and ratings have been kept.
                    {!submissionLocked && <button type="button" onClick={() => setSelectedKsbs(previous => previous.filter(code => code !== item.code))}
                      className="ml-2 font-semibold underline">Remove {item.code}</button>}
                  </p>}
                  <textarea
                    value={ksbExplanations[item.code] || ''}
                    onChange={event => setKsbExplanations(previous => ({ ...previous, [item.code]: event.target.value }))}
                    rows={2}
                    placeholder={`Why is ${item.code} relevant to this activity? What did you do?`}
                    className="mt-3 w-full resize-none rounded-xl border border-foreground-200 px-3 py-2 text-sm focus:border-primary-400 focus:outline-none"
                  />
                  <div className="mt-3 grid grid-cols-1 gap-4 sm:grid-cols-2">
                    <ConfidenceRange
                      label="Confidence before"
                      code={item.code}
                      value={confidenceBefore[item.code]}
                      onChange={value => setConfidenceBefore(previous => ({ ...previous, [item.code]: value }))}
                    />
                    <ConfidenceRange
                      label="Confidence after"
                      code={item.code}
                      value={confidenceAfter[item.code]}
                      onChange={value => setConfidenceAfter(previous => ({ ...previous, [item.code]: value }))}
                    />
                  </div>
                </div>
                </div>
                );
              })}
              {mappedKsbs.length === 0 && (
                <p className="rounded-xl bg-background-100 p-4 text-sm text-foreground-500">
                  {selectionRequired
                    ? 'Select at least one KSB above to explain and rate it.'
                    : !hasAuthoredKsbs
                      ? 'No KSBs are mapped to this activity and your programme has no KSBs to choose from.'
                      : 'No KSBs are mapped to this activity.'}
                </p>
              )}
            </div>
          </section>
        )}

        {tab === 'apply' && (
          <section>
            <h2 className="text-sm font-semibold text-foreground-900">{applyQuestion}</h2>
            <div className="mt-3 space-y-2">
              {[
                ['already', 'I have already applied this learning'],
                ['plan', 'I plan to apply this learning'],
                ['unsure', "I'm not sure how to apply — I need support"],
              ].map(([value, label]) => (
                <label key={value} className="flex cursor-pointer items-center gap-2 rounded-xl border border-foreground-200 bg-white px-3 py-2.5 text-sm text-foreground-700">
                  <input
                    type="radio"
                    name="application"
                    checked={applicationType === value}
                    onChange={() => {
                      setApplicationType(value);
                      setApplicationText('');
                    }}
                    className="accent-primary-600"
                  />
                  {label}
                </label>
              ))}
            </div>
            {applicationType && (
              <>
                <textarea
                  value={applicationText}
                  onChange={event => setApplicationText(event.target.value)}
                  rows={6}
                  placeholder={applicationType === 'unsure'
                    ? 'Describe what support you need from your coach or employer.'
                    : 'Describe how you have applied or plan to apply this learning.'}
                  className="mt-3 w-full resize-none rounded-xl border border-foreground-200 bg-white px-4 py-3 text-sm focus:border-primary-400 focus:outline-none"
                />
                {applicationType === 'unsure' && (
                  <p className="mt-3 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-800">
                    <AppIcon className="ri-alert-line mr-1" />
                    Submitting this will alert your coach to discuss the support you need in your next meeting.
                  </p>
                )}
              </>
            )}
          </section>
        )}

        {tab === 'evidence' && (
          <section>
            <h2 className="text-sm font-semibold text-foreground-900">Upload evidence of workplace application (optional but recommended)</h2>
            <p className="mt-1 text-xs text-foreground-500">
              Word, PDF, PowerPoint, Excel, screenshot, photo, email, meeting notes, report, work product, link, audio or video.
            </p>
            <p className="mt-1 text-xs text-foreground-500">
              Uploaded files also appear in your Evidence Library under this activity, with their upload date.
            </p>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept="application/pdf,image/png,image/jpeg,video/mp4"
              className="hidden"
              onChange={event => void handleEvidenceUpload(Array.from(event.target.files || []))}
            />
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={evidenceUploading}
              className="mt-4 inline-flex items-center gap-2 rounded-xl border border-foreground-200 bg-white px-4 py-2.5 text-sm font-medium text-foreground-700 shadow-sm disabled:cursor-wait disabled:opacity-60"
            >
              <AppIcon className={evidenceUploading ? 'ri-loader-4-line animate-spin' : 'ri-upload-2-line'} />
              {evidenceUploading ? 'Uploading to Azure...' : 'Add evidence file'}
            </button>
            {evidenceUploadError && (
              <p className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
                {evidenceUploadError}
              </p>
            )}
            {allEvidenceFileNames.length > 0 && (
              <div className="mt-3 space-y-2">
                {allEvidenceFileNames.map((fileName, index) => (
                  <div key={`${fileName}-${index}`} className="flex items-center justify-between rounded-lg bg-background-100 px-3 py-2 text-xs text-foreground-700">
                    <span className="truncate"><AppIcon className="ri-file-line mr-2" />{fileName}</span>
                    <span className="ml-3 inline-flex shrink-0 items-center gap-1 font-medium text-emerald-700">
                      <AppIcon className="ri-checkbox-circle-line" /> Uploaded
                    </span>
                  </div>
                ))}
              </div>
            )}
            <label className="mt-4 flex cursor-pointer items-start gap-2 rounded-xl border border-foreground-200 bg-white p-4">
              <input
                type="checkbox"
                checked={coachVisibilityConfirmed}
                onChange={event => setCoachVisibilityConfirmed(event.target.checked)}
                className="mt-0.5 accent-primary-600"
              />
              <span className="text-sm leading-relaxed text-foreground-700">
                I confirm I have permission to upload this evidence and have removed/hidden any confidential, personal or commercially sensitive information where necessary.
              </span>
            </label>
          </section>
        )}

        {tab === 'benefit' && (
          <section>
            <h2 className="text-sm font-semibold text-foreground-900">How could your employer or business benefit from this learning?</h2>
            <div className="mt-3 flex flex-wrap gap-2">
              {BENEFITS.map(benefit => (
                <button
                  key={benefit}
                  onClick={() => setSelectedBenefits(previous =>
                    previous.includes(benefit)
                      ? previous.filter(item => item !== benefit)
                      : [...previous, benefit]
                  )}
                  className={`rounded-full border px-3 py-1.5 text-xs ${
                    selectedBenefits.includes(benefit)
                      ? 'border-primary-600 bg-primary-600 text-white'
                      : 'border-[#d4e0eb] bg-[#eef6fd] text-foreground-600'
                  }`}
                >
                  {benefit}
                </button>
              ))}
            </div>
            <textarea
              value={benefitExplanation}
              onChange={event => setBenefitExplanation(event.target.value)}
              rows={4}
              placeholder="Explain how this could improve your team, employer or business outcomes."
              className="mt-4 w-full resize-none rounded-xl border border-foreground-200 bg-white px-4 py-3 text-sm focus:border-primary-400 focus:outline-none"
            />
          </section>
        )}

        {tab === 'otjh' && (
          <section>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <Field label="Planned time">
                <div className="flex h-11 items-center rounded-xl border border-foreground-200 bg-background-100 px-3 text-sm text-foreground-500">
                  {plannedTimeLabel || 'Not set'}
                </div>
              </Field>
              {timeInput('otjh')}
              <Field label="Date completed">
                <input
                  type="date"
                  value={dateCompleted}
                  onChange={event => setDateCompleted(event.target.value)}
                  className="h-11 w-full rounded-xl border border-foreground-200 bg-white px-3 text-sm focus:border-primary-400 focus:outline-none"
                />
              </Field>
            </div>
            <fieldset className="mt-5">
              <legend className="text-sm font-medium text-foreground-800">Completed during paid working hours?</legend>
              <div className="mt-2 flex gap-5">
                {[['yes', 'Yes'], ['no', 'No'], ['partly', 'Partly']].map(([value, label]) => (
                  <label key={value} className="flex cursor-pointer items-center gap-2 text-sm text-foreground-700">
                    <input type="radio" name="paidHours" checked={paidHours === value} onChange={() => setPaidHours(value)} className="accent-primary-600" />
                    {label}
                  </label>
                ))}
              </div>
            </fieldset>
            <div className="mt-5 rounded-xl border border-foreground-200 bg-primary-50/30 p-4 text-xs leading-relaxed text-foreground-600">
              I confirm that the time recorded is accurate. I confirm that this activity supported development of my apprenticeship KSBs. I confirm it was completed during my normal paid working hours, unless I have explained an agreed exception.
            </div>
            <label className="mt-4 flex cursor-pointer items-center gap-2 text-sm text-foreground-700">
              <input type="checkbox" checked={otjhConfirmed} onChange={event => setOtjhConfirmed(event.target.checked)} className="accent-primary-600" />
              I confirm this OTJH record is accurate.
            </label>
          </section>
        )}

        {tab === 'review' && (
          <section className="space-y-4">
            <div className="max-w-sm">{timeInput('review')}</div>
            <div className="rounded-xl border border-foreground-200 bg-white p-3">
              <div className="flex items-center justify-between gap-3">
                <span className="text-sm font-medium text-foreground-800">AI quality check</span>
                <button
                  onClick={() => setAiChecked(true)}
                  className="inline-flex items-center gap-2 rounded-lg border border-foreground-200 px-3 py-2 text-xs font-medium text-foreground-700 shadow-sm"
                >
                  <AppIcon className="ri-sparkling-line" /> {aiChecked ? 'Run again' : 'Run check'}
                </button>
              </div>
              {aiChecked && (
                <div className="mt-3 border-t border-foreground-100 pt-3">
                  <div className="flex items-center gap-3">
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-[#cbd3dc]">
                      <div
                        className={`h-full rounded-full transition-all ${
                          qualityScore === 100 ? 'bg-emerald-500' : 'bg-[#102d52]'
                        }`}
                        style={{ width: `${qualityScore}%` }}
                      />
                    </div>
                    <strong className="min-w-12 text-right text-sm font-medium text-foreground-700">
                      {qualityScore}/100
                    </strong>
                  </div>
                  <p className="mt-3 text-sm leading-relaxed text-foreground-600">{qualitySummary}</p>
                  {qualitySuggestions.length > 0 && (
                    <div className="mt-2">
                      <p className="text-sm font-medium text-foreground-800">Suggestions</p>
                      <ul className="mt-1 list-disc pl-5 text-xs leading-relaxed text-foreground-700">
                        {qualitySuggestions.map(suggestion => (
                          <li key={suggestion}>{suggestion}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </div>
            <div className="rounded-xl border border-primary-200 bg-primary-50/30 p-4">
              <h2 className="text-sm font-semibold text-foreground-900"><AppIcon className="ri-shield-check-line mr-2 text-primary-600" />Learner declaration &amp; signature</h2>
              <p className="mt-2 text-xs leading-relaxed text-foreground-500">
                Your stored signature is reused on every submission and saved with the document dated and time-stamped for legal and compliance reasons.
              </p>
              <div className="mt-3 rounded-xl border border-foreground-200 bg-white px-4 py-2.5 text-sm italic text-foreground-700">{learnerName}</div>
              <label className="mt-3 flex cursor-pointer items-center gap-2 text-sm text-foreground-700">
                <input type="checkbox" checked={signedDeclaration} onChange={event => setSignedDeclaration(event.target.checked)} className="accent-primary-600" />
                I confirm this evidence is accurate and electronically sign it.
              </label>
              <p className="mt-2 text-xs text-foreground-500">
                Will be stored as: <strong>{learnerName}</strong> · {new Date().toLocaleDateString('en-GB')} · {new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}
              </p>
            </div>
            <div className="rounded-xl border border-foreground-200 bg-white p-4">
              <h2 className="mb-2 text-xs font-semibold text-foreground-900">Submission checklist</h2>
              <div className="space-y-1.5">
                {checklist.map(item => (
                  <p key={item.label} className={`flex items-center gap-2 text-xs ${item.complete ? 'text-emerald-700' : 'text-foreground-500'}`}>
                    <AppIcon className={item.complete ? 'ri-checkbox-circle-line' : 'ri-alert-line'} /> {item.label}
                  </p>
                ))}
                {!ksbReady && <div className="rounded-lg bg-amber-50 p-3 text-xs text-amber-900">
                  <p className="font-semibold">KSB information still needed</p>
                  {missingKsbInputs.length > 0 ? <ul className="mt-1 list-disc pl-4">
                    {missingKsbInputs.map(message => <li key={message}>{message}</li>)}
                  </ul> : <p>Select at least one relevant KSB.</p>}
                  <button type="button" onClick={() => setTab('ksbs')} className="mt-2 font-semibold underline">Complete KSBs</button>
                </div>}
              </div>
            </div>
          </section>
        )}

        {(reflectionSaveError || autosave.error || submitError) && (
          <p className="mt-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
            {reflectionSaveError || autosave.error || submitError}
          </p>
        )}
        {!localRecoveryAvailable && !autosave.saved && editableDraft && (
          <p role="alert" className="mt-3 text-sm text-amber-800">Browser recovery is unavailable. Keep this page open until your draft is saved to the server.</p>
        )}
        {!serverLoaded && loadedDraftKey === draftKey && draftKey && (
          <button type="button" className="mt-3 text-sm underline" onClick={() => setLoadAttempt(value => value + 1)}>
            Retry loading saved reflection
          </button>
        )}
      </fieldset>

      <div className="flex flex-col gap-4 border-t border-[#bfc9d3] bg-[#f7fbff] px-5 py-4 sm:flex-row sm:items-center sm:justify-between md:px-8 md:py-5">
        <p className="max-w-xl text-sm leading-relaxed text-[#607086]">
          {submissionLocked ? (
            <>Marking status: <strong className="text-emerald-700">Accepted</strong> — this submission is read-only.</>
          ) : (
            <>Status on submit: <strong>Submitted for coach review</strong> — KSBs &amp; OTJH stay pending until validated.</>
          )}
        </p>
        <div className="flex flex-wrap items-center justify-end gap-2 shrink-0">
          {editableDraft && draftKey && <span role="status" className="text-xs text-foreground-500">
            {autosave.saving ? 'Saving draft...' : autosave.error ? 'Draft not saved to server — retry Save draft.'
              : autosave.saved ? 'All changes saved' : serverLoaded ? 'Changes waiting to save' : 'Server draft not loaded'}
          </span>}
          {submissionLocked ? (
            <span className="inline-flex items-center gap-2 rounded-xl bg-emerald-100 px-5 py-2.5 text-sm font-semibold text-emerald-800">
              <AppIcon className="ri-lock-2-line" /> Accepted &amp; locked
            </span>
          ) : (
            <>
              <button
                onClick={() => void handleSubmit('draft')}
                disabled={loadingExisting || !serverLoaded || reflectionSaving || submitting || evidenceUploading || unchangedSubmission}
                className="rounded-xl border border-[#cbd5df] bg-[#f8fcff] px-5 py-2.5 text-sm font-medium text-[#142033] shadow-sm disabled:cursor-not-allowed disabled:opacity-50"
              >
                {autosave.saved ? 'Draft saved' : 'Save draft'}
              </button>
              {tab === 'review' ? (
                <button
                  data-studio-guide="reflection-submit" onClick={() => void handleSubmit()}
                  disabled={submitting || reflectionSaving || loadingExisting || !serverLoaded || !canSubmit || unchangedSubmission}
                  className="inline-flex items-center gap-2 rounded-xl bg-[#102d52] px-5 py-2.5 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:bg-[#91a0b3]"
                >
                  {submitting || reflectionSaving
                    ? <><AppIcon className="ri-loader-4-line animate-spin" /> Saving...</>
                    : unchangedSubmission ? 'Submitted for tutor review' : <><AppIcon className="ri-edit-line" /> Submit</>}
                </button>
              ) : (
                <button
                  data-studio-guide="reflection-next" onClick={handleNext}
                  disabled={loadingExisting}
                  className="rounded-xl bg-[#102d52] px-6 py-2.5 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Next
                </button>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function ConfidenceRange({
  label,
  code,
  value,
  onChange,
}: {
  label: string;
  code: string;
  value?: number;
  onChange: (value: number) => void;
}) {
  const inputId = useId();
  return (
    <div>
      <label htmlFor={inputId} className="mb-1 flex items-center justify-between text-xs text-foreground-600">
        {label} <strong>{value == null ? 'Not rated' : `${value}/5`}</strong>
      </label>
      <input
        id={inputId}
        aria-label={`${code}: ${label}`}
        aria-valuetext={value == null ? 'Not rated' : `${value} out of 5`}
        type="range"
        min="1"
        max="5"
        value={value ?? 1}
        onChange={event => onChange(Number(event.target.value))}
        className="w-full accent-primary-700"
      />
      {value == null && <p className="mt-1 text-xs text-amber-800">
        Choose a rating, or <button type="button" aria-label={`${code}: set ${label.toLowerCase()} to 1 out of 5`}
          onClick={() => onChange(1)} className="font-semibold underline">confirm 1/5</button>.
      </p>}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1.5 block text-xs font-medium text-foreground-700">{label}</span>
      {children}
    </label>
  );
}

function MetaItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <p className="text-[11px] font-medium uppercase tracking-wider text-[#607086]">{label}</p>
      <p className="mt-0.5 text-sm font-medium leading-snug text-[#142033]">{value}</p>
    </div>
  );
}
