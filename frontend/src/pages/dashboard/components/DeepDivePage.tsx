import { RecordingButton } from '@/components/feature/RecordingControls';
import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { SelectMenu } from '@/components/feature/SelectField';
import { useEffect, useMemo, useRef, useState } from "react";
import { fetchEnrolmentBoard } from "@/api/enrolmentUsers";
import { fetchDeepDiveIlrContact, fetchDeepDiveRecord, fetchDeepDiveSummaries, importDeepDiveWorkbook, markDeepDiveRecordReviewed, sha256File, syncDeepDiveFromCreatedUsers, updateDeepDiveRecord, workbookToDeepDiveRows, type DeepDiveOperationalDetails, type DeepDiveRecord, type DeepDiveReviewItem } from "@/api/deepDive";
import { BUSINESS_TIME_ZONE } from "@/lib/timeZones";
import type { EnrolmentBoard, UserListRow } from "@/pages/users/types";
import { AlertTriangle, ArrowRight, BarChart3, CalendarCheck2, CalendarDays, CheckCircle2, ChevronDown, ChevronLeft, ChevronRight, Clock3, ClipboardCheck, HandHeart, LayoutDashboard, LayoutGrid, List, Pencil, RefreshCw, Search, ShieldCheck, Upload, Users, X } from "lucide-react";
import styles from "./DeepDivePage.module.css";

type ReviewStatusFilter = "all" | "reviewed" | "awaiting";
type ReviewListKind = "reviewed" | "awaiting";
type JourneyRow = { key: string; learner: UserListRow; record: DeepDiveRecord | null; lmsId: string | null };
const JOURNEY_PAGE_SIZE = 5;

function LearnerIdentity({ learner }: { learner: UserListRow }) {
  const name = learner.name || "Unnamed learner";
  return <span className={styles.rowIdentity}><span className={styles.rowAvatar} aria-hidden="true">{name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join("")}</span><span><strong>{name}</strong><small>{learner.email || learner.referenceNumber || "No reference recorded"}</small></span></span>;
}

function JourneyReviewBadge({ reviewed }: { reviewed: boolean }) {
  return <span className={`${styles.journeyReviewBadge} ${reviewed ? styles.reviewed : styles.awaiting}`}><span aria-hidden="true" />{reviewed ? "Reviewed" : "Awaiting review"}</span>;
}
type DeepDiveEditValues = Pick<DeepDiveRecord, "firstName" | "surname" | "fullName" | "dateOfBirth" | "uln" | "qualification" | "level" | "startDate" | "practicalEndDate" | "apprenticeshipEndDate" | "plannedGatewayDate" | "plannedEpaDate" | "reviewedBy" | "notes">;

const monthFormatter = new Intl.DateTimeFormat("en-GB", { timeZone: BUSINESS_TIME_ZONE, year: "numeric", month: "2-digit" });
// Every render asks for the month of every record; Intl formatting is slow, so
// remember record instants (bounded). "Now" is never cached.
const monthKeyCache = new Map<string, string>();
function monthKey(value: string | Date | null): string {
  if (!value) return "";
  if (typeof value === "string") {
    const cached = monthKeyCache.get(value);
    if (cached !== undefined) return cached;
  }
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const parts = monthFormatter.formatToParts(date);
  const key = `${parts.find((part) => part.type === "year")?.value}-${parts.find((part) => part.type === "month")?.value}`;
  if (typeof value === "string") {
    if (monthKeyCache.size >= 50000) monthKeyCache.clear();
    monthKeyCache.set(value, key);
  }
  return key;
}

function learnerMatchesFrom(records: DeepDiveRecord[]): Record<string, UserListRow> {
  return Object.fromEntries(records.flatMap((record) => record.lmsLearner ? [[record.id, record.lmsLearner] as const] : []));
}

function monthLabel(key: string): string {
  return new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: BUSINESS_TIME_ZONE }).format(new Date(`${key}-15T12:00:00Z`));
}

function displayDate(value?: string | null) {
  if (!value) return "Not available";
  const match = value.match(/^\d{4}-\d{2}-\d{2}$/);
  if (!match) return value;
  return new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" }).format(new Date(`${value}T00:00:00Z`));
}

function programmeLabel(learner: UserListRow) {
  return [learner.programme, learner.cohort].filter(Boolean).join(" · ") || "Programme not recorded";
}

function recordText(record: DeepDiveRecord, key: string) {
  const value = record.raw?.[key];
  return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

function learnerPostcode(row: JourneyRow) {
  return (row.record?.postcode || (row.record ? recordText(row.record, "postcode") : "") || "").trim();
}

function postcodeArea(row: JourneyRow) {
  const match = learnerPostcode(row).toUpperCase().match(/^([A-Z]{1,2})[0-9]/);
  return match?.[1] || "No postcode";
}

function IlrContactFields({ recordId }: { recordId: string }) {
  const [contact, setContact] = useState<{ uln: string | null; postcode: string | null } | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setContact(null);
    setError(false);
    void fetchDeepDiveIlrContact(recordId)
      .then((value) => { if (!cancelled) setContact(value); })
      .catch(() => { if (!cancelled) setError(true); });
    return () => { cancelled = true; };
  }, [recordId]);

  const display = (value: string | null | undefined) => error ? "Unavailable" : contact ? value || "Not recorded" : "Loading…";
  return <>
    <div className="flex justify-between gap-3 border-b border-background-100 pb-2"><dt className="text-foreground-500">ULN</dt><dd className="text-right text-foreground-800">{display(contact?.uln)}</dd></div>
    <div className="flex justify-between gap-3 border-b border-background-100 pb-2"><dt className="text-foreground-500">Learner postcode</dt><dd className="text-right text-foreground-800">{display(contact?.postcode)}</dd></div>
  </>;
}

function operationalText(value?: string | null) {
  return value || "Not recorded";
}

function operationalStatusClass(status?: string) {
  const normalized = (status || "").toLowerCase();
  if (normalized.includes("completed") || normalized === "green" || normalized === "on track") return "bg-emerald-50 text-emerald-700";
  if (normalized.includes("scheduled") && !normalized.includes("not")) return "bg-sky-50 text-sky-700";
  if (normalized.includes("not scheduled") || normalized === "amber") return "bg-amber-50 text-amber-800";
  if (normalized === "red") return "bg-red-50 text-red-700";
  return "bg-background-100 text-foreground-600";
}

function SnapshotMetric({ label, value, emphasize = false }: { label: string; value?: string | null; emphasize?: boolean }) {
  return <div className={styles.snapshotMetric}><dt>{label}</dt><dd>{emphasize && value ? <span className={`${styles.statusBadge} ${operationalStatusClass(value)}`}>{value}</span> : operationalText(value)}</dd></div>;
}

function ReviewScheduleCard({ title, review }: { title: string; review?: DeepDiveOperationalDetails["mcm"] }) {
  return <article className={styles.snapshotCard}>
    <div className={styles.cardHeading}><h4><CalendarCheck2 size={17} aria-hidden="true" />{title}</h4><span className={styles.countBadge}>{review?.dates?.length || 0} dates</span></div>
    <dl className={styles.scheduleSummary}><SnapshotMetric label="Last" value={review?.last} /><SnapshotMetric label="Next" value={review?.next} /></dl>
    <div className={styles.scheduleList} role="region" aria-label={`${title} dates`} tabIndex={0}>
      {review?.dates?.length ? review.dates.map((item) => <div key={`${title}-${item.number}`} className={styles.scheduleRow}><span className={styles.scheduleNumber}>{String(item.number).padStart(2, "0")}</span><span className={styles.scheduleDate}>{item.date || "No date"}</span><span className={`${styles.statusBadge} ${operationalStatusClass(item.status)}`}>{item.status || "No status"}</span></div>) : <p className={styles.emptyText}>No dates recorded.</p>}
    </div>
  </article>;
}

function OperationalSnapshot({ operational, open, onToggle, onEdit, editing }: { operational?: DeepDiveOperationalDetails; open: boolean; onToggle: () => void; onEdit: () => void; editing: boolean }) {
  return <section className={styles.operationalSection}>
    <div className={styles.operationalHeading}>
      <RecordingButton variant="surface" type="button" aria-expanded={open} aria-controls="deep-dive-operational-content" className={styles.operationalToggle} onClick={onToggle}><span className={styles.sectionIcon}><LayoutDashboard size={18} aria-hidden="true" /></span><span><span className={styles.sectionTitle}>Operational snapshot</span><span className={styles.sectionDescription}>Meetings, progression and learner support</span></span>{open ? <ChevronDown size={18} aria-hidden="true" /> : <ChevronRight size={18} aria-hidden="true" />}</RecordingButton>
      <RecordingButton type="button" className={styles.secondaryButton} onClick={onEdit}><Pencil size={13} aria-hidden="true" />{editing ? "Editing operational details" : "Edit operational details"}</RecordingButton>
    </div>
    {open ? <div id="deep-dive-operational-content" className={styles.snapshotGrid}>
      {operational?.meetingsUnavailable ? <p role="alert" className="lg:col-span-2 text-[12px] text-amber-800">LMS meetings could not be loaded. The meeting dates below may be incomplete.</p> : null}
      <ReviewScheduleCard title="Monthly Coaching Meetings" review={operational?.mcm} />
      <ReviewScheduleCard title="Progress Reviews" review={operational?.pr} />
      <article className={styles.snapshotCard}><div className={styles.cardHeading}><h4><BarChart3 size={17} aria-hidden="true" />OTJH & progression</h4></div><dl className={styles.metricGrid}><SnapshotMetric label="OTJH planned" value={operational?.progress?.otjhPlanned} /><SnapshotMetric label="OTJH expected" value={operational?.progress?.otjhExpected} /><SnapshotMetric label="OTJH actual" value={operational?.progress?.otjhActual} /><SnapshotMetric label="Expected progression" value={operational?.progress?.expectedProgression} /><SnapshotMetric label="Actual progression" value={operational?.progress?.actualProgression} /><SnapshotMetric label="Progress variance" value={operational?.progress?.progressVariance} /><SnapshotMetric label="Risk rating" value={operational?.progress?.riskRating} emphasize /><SnapshotMetric label="KSB progress" value={operational?.progress ? `${operational.progress.ksbCompleted || "Not recorded"} / ${operational.progress.ksbTarget || "Not recorded"}` : null} /></dl></article>
      <article className={styles.snapshotCard}><div className={styles.cardHeading}><h4><HandHeart size={17} aria-hidden="true" />Inclusion support</h4></div><dl className={styles.metricGrid}><SnapshotMetric label="LLDD" value={operational?.inclusion?.lldd} /><SnapshotMetric label="Support categories" value={operational?.inclusion?.llddCategories?.length ? operational.inclusion.llddCategories.join(", ") : null} /><SnapshotMetric label="Demographics matched" value={operational?.inclusion?.demographicsMatched == null ? null : operational.inclusion.demographicsMatched ? "Yes" : "No"} /><SnapshotMetric label="Inclusion OTJH" value={operational?.inclusion?.otjStatus} /><SnapshotMetric label="Latest review" value={operational?.inclusion?.latestReview} /><SnapshotMetric label="PLR records" value={operational?.plr?.records == null ? null : String(operational.plr.records)} /></dl></article>
    </div> : null}
  </section>;
}

function operationalDraft(value?: DeepDiveOperationalDetails): DeepDiveOperationalDetails {
  return {
    mcm: { last: "", next: "", lastCompleted: "", ...value?.mcm, dates: [...(value?.mcm?.dates || [])] },
    pr: { last: "", next: "", lastCompleted: "", ...value?.pr, dates: [...(value?.pr?.dates || [])] },
    progress: {
      otjhPlanned: "", otjhExpected: "", otjhActual: "", expectedProgression: "", actualProgression: "", progressVariance: "",
      progressHours: "", riskRating: "", otjhStatus: "", ksbTarget: "", ksbCompleted: "", ksbStatus: "", disability: "", ...value?.progress,
    },
    inclusion: {
      lldd: "", demographicsMatched: null, otjStatus: "", otjCompleted: "", otjExpected: "", ksbCompleted: "",
      ksbTarget: "", latestMonthly: "", latestReview: "", ...value?.inclusion, llddCategories: [...(value?.inclusion?.llddCategories || [])],
    },
    ...(value?.plr ? { plr: { records: value.plr.records } } : {}),
  };
}

function OperationalInput({ label, value, onChange, type = "text" }: { label: string; value?: string | number | null; onChange: (value: string) => void; type?: "text" | "number" }) {
  return <label className="text-[10px] font-semibold uppercase tracking-[0.08em] text-foreground-500">{label}<input type={type} value={value ?? ""} onChange={(event) => onChange(event.target.value)} className="mt-1 h-9 w-full rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px] font-normal normal-case tracking-normal text-foreground-900 outline-none focus:border-primary-400 focus:ring-2 focus:ring-primary-100" /></label>;
}

function bilLabel(value: boolean | null | undefined) {
  return value === true ? "Yes" : value === false ? "No" : "Not recorded";
}

export function BilRecordCheck({ record, onSaved }: { record: DeepDiveRecord; onSaved: (updated: DeepDiveRecord) => void }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<"source" | "yes" | "no">("source");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const compliance = record.operational?.compliance;
  const start = () => {
    setDraft(compliance?.bilOverridden ? compliance.bilRecord ? "yes" : "no" : "source");
    setError("");
    setEditing(true);
  };
  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const updated = await updateDeepDiveRecord(record.id, record.version, { bilRecord: draft === "source" ? null : draft === "yes" });
      onSaved(updated);
      setEditing(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The BIL record decision could not be saved.");
    } finally {
      setSaving(false);
    }
  };
  return <div className="sm:col-span-2">
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <dt className="text-foreground-500">Break in learning (BIL) record</dt>
      <dd className="flex items-center gap-2 text-foreground-800">
        <span>{bilLabel(compliance?.bilRecord)}</span>
        <button type="button" className="inline-flex size-7 items-center justify-center rounded-md text-primary-700 hover:bg-primary-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-400 disabled:opacity-50" onClick={start} disabled={editing || saving} aria-label="Edit BIL record"><Pencil size={14} aria-hidden="true" /></button>
      </dd>
    </div>
    {compliance?.bilOverridden ? <p className="mt-1 text-[11px] text-foreground-500">Quality edit · Aptem: {bilLabel(compliance.bilSource)}</p> : null}
    {editing ? <div className="mt-3 flex flex-wrap items-end gap-2">
      <label className="grid gap-1 text-[11px] font-medium text-foreground-600">BIL record decision
        <select value={draft} onChange={(event) => setDraft(event.target.value as "source" | "yes" | "no")} className="h-9 rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px] text-foreground-900">
          <option value="source">Use Aptem value ({bilLabel(compliance?.bilSource)})</option>
          <option value="yes">Yes</option>
          <option value="no">No</option>
        </select>
      </label>
      <button type="button" onClick={() => { setEditing(false); setError(""); }} disabled={saving} className="h-9 rounded-md border border-background-300 px-3 text-[11px] font-semibold text-foreground-700">Cancel</button>
      <button type="button" onClick={() => void save()} disabled={saving} className="h-9 rounded-md bg-primary-600 px-3 text-[11px] font-semibold text-background-50 disabled:opacity-60">{saving ? "Saving…" : "Save BIL"}</button>
    </div> : null}
    {error ? <p role="alert" className="mt-2 text-[11px] text-red-700">{error}</p> : null}
  </div>;
}

function OperationalEditor({ value, onChange, onCancel, onSave, saving }: { value: DeepDiveOperationalDetails; onChange: (value: DeepDiveOperationalDetails) => void; onCancel: () => void; onSave: () => void; saving: boolean }) {
  const updateSection = (section: "mcm" | "pr" | "progress" | "inclusion", key: string, next: string) => onChange({ ...value, [section]: { ...(value[section] as Record<string, unknown>), [key]: next } } as DeepDiveOperationalDetails);
  const updateDate = (section: "mcm" | "pr", index: number, key: "date" | "status", next: string) => {
    const dates = [...(value[section]?.dates || [])];
    dates[index] = { ...dates[index], [key]: next };
    onChange({ ...value, [section]: { ...value[section], dates } } as DeepDiveOperationalDetails);
  };
  const addDate = (section: "mcm" | "pr") => {
    const dates = [...(value[section]?.dates || []), { number: (value[section]?.dates?.length || 0) + 1, date: "", status: "" }];
    onChange({ ...value, [section]: { ...value[section], dates } } as DeepDiveOperationalDetails);
  };
  const removeDate = (section: "mcm" | "pr", index: number) => {
    const dates = (value[section]?.dates || []).filter((_, itemIndex) => itemIndex !== index).map((item, itemIndex) => ({ ...item, number: itemIndex + 1 }));
    onChange({ ...value, [section]: { ...value[section], dates } } as DeepDiveOperationalDetails);
  };
  const scheduleEditor = (section: "mcm" | "pr", title: string) => <article className="rounded-xl border border-background-200 bg-background-50 p-4"><h4 className="font-heading text-[13px] font-semibold text-foreground-900">{title}</h4><div className="mt-3 grid gap-3 sm:grid-cols-3"><OperationalInput label="Last" value={value[section]?.last} onChange={(next) => updateSection(section, "last", next)} /><OperationalInput label="Next" value={value[section]?.next} onChange={(next) => updateSection(section, "next", next)} /><OperationalInput label="Last completed" value={value[section]?.lastCompleted} onChange={(next) => updateSection(section, "lastCompleted", next)} /></div><div className="mt-4 space-y-2">{(value[section]?.dates || []).map((item, index) => <div key={`${section}-${item.number}-${index}`} className="grid gap-2 sm:grid-cols-[64px_1fr_1fr_auto] sm:items-end"><span className="pb-2 text-[11px] font-semibold text-foreground-600">#{item.number}</span><OperationalInput label="Date" value={item.date} onChange={(next) => updateDate(section, index, "date", next)} /><OperationalInput label="Status" value={item.status} onChange={(next) => updateDate(section, index, "status", next)} /><RecordingButton variant="danger" type="button" className="h-9 rounded-md border border-red-200 px-2 text-[11px] font-semibold text-red-700 hover:bg-red-50" onClick={() => removeDate(section, index)}>Remove</RecordingButton></div>)}<RecordingButton type="button" className="rounded-md border border-primary-200 px-2.5 py-1.5 text-[11px] font-semibold text-primary-700 hover:bg-primary-50" onClick={() => addDate(section)}>+ Add date</RecordingButton></div></article>;
  const progress = value.progress || operationalDraft().progress;
  const inclusion = value.inclusion || operationalDraft().inclusion;
  return <section className="rounded-xl border border-primary-200 bg-primary-50/30 p-4"><div className="flex items-start justify-between gap-3"><div><h3 className="font-heading text-[14px] font-semibold text-foreground-900">Edit operational snapshot</h3><p className="mt-1 text-[11px] text-foreground-600">These edits are saved as QMS overrides and do not overwrite the connected LMS reporting tables.</p></div><span className="rounded-full bg-background-50 px-2 py-1 text-[10px] font-semibold text-primary-700">Editable</span></div><div className="mt-4 grid gap-4 lg:grid-cols-2">{scheduleEditor("mcm", "Monthly Coaching Meetings")}{scheduleEditor("pr", "Progress Reviews")}</div><div className="mt-4 grid gap-4 lg:grid-cols-2"><article className="rounded-xl border border-background-200 bg-background-50 p-4"><h4 className="font-heading text-[13px] font-semibold text-foreground-900">OTJH & progression</h4><div className="mt-3 grid gap-3 sm:grid-cols-2"><OperationalInput label="OTJH planned" value={progress.otjhPlanned} onChange={(next) => updateSection("progress", "otjhPlanned", next)} /><OperationalInput label="OTJH expected" value={progress.otjhExpected} onChange={(next) => updateSection("progress", "otjhExpected", next)} /><OperationalInput label="OTJH actual" value={progress.otjhActual} onChange={(next) => updateSection("progress", "otjhActual", next)} /><OperationalInput label="Expected progression" value={progress.expectedProgression} onChange={(next) => updateSection("progress", "expectedProgression", next)} /><OperationalInput label="Actual progression" value={progress.actualProgression} onChange={(next) => updateSection("progress", "actualProgression", next)} /><OperationalInput label="Progress variance" value={progress.progressVariance} onChange={(next) => updateSection("progress", "progressVariance", next)} /><OperationalInput label="Risk rating" value={progress.riskRating} onChange={(next) => updateSection("progress", "riskRating", next)} /><OperationalInput label="Progress hours" value={progress.progressHours} onChange={(next) => updateSection("progress", "progressHours", next)} /><OperationalInput label="OTJH status" value={progress.otjhStatus} onChange={(next) => updateSection("progress", "otjhStatus", next)} /><OperationalInput label="KSB progress" value={progress.ksbCompleted && progress.ksbTarget ? `${progress.ksbCompleted} / ${progress.ksbTarget}` : ""} onChange={(next) => { const [completed, target] = next.split("/").map((item) => item.trim()); onChange({ ...value, progress: { ...progress, ksbCompleted: completed || "", ksbTarget: target || "" } }); }} /><OperationalInput label="KSB status" value={progress.ksbStatus} onChange={(next) => updateSection("progress", "ksbStatus", next)} /><OperationalInput label="Disability" value={progress.disability} onChange={(next) => updateSection("progress", "disability", next)} /></div></article><article className="rounded-xl border border-background-200 bg-background-50 p-4"><h4 className="font-heading text-[13px] font-semibold text-foreground-900">Inclusion support</h4><div className="mt-3 grid gap-3 sm:grid-cols-2"><OperationalInput label="LLDD" value={inclusion.lldd} onChange={(next) => updateSection("inclusion", "lldd", next)} /><OperationalInput label="Support categories" value={inclusion.llddCategories.join(", ")} onChange={(next) => onChange({ ...value, inclusion: { ...inclusion, llddCategories: next.split(",").map((item) => item.trim()).filter(Boolean) } })} /><label className="text-[10px] font-semibold uppercase tracking-[0.08em] text-foreground-500">Demographics matched<select value={inclusion.demographicsMatched == null ? "" : inclusion.demographicsMatched ? "yes" : "no"} onChange={(event) => onChange({ ...value, inclusion: { ...inclusion, demographicsMatched: event.target.value === "" ? null : event.target.value === "yes" } })} className="mt-1 h-9 w-full rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px] font-normal normal-case tracking-normal text-foreground-900"><option value="">Not recorded</option><option value="yes">Yes</option><option value="no">No</option></select></label><OperationalInput label="Inclusion OTJH" value={inclusion.otjStatus} onChange={(next) => updateSection("inclusion", "otjStatus", next)} /><OperationalInput label="OTJH completed" value={inclusion.otjCompleted} onChange={(next) => updateSection("inclusion", "otjCompleted", next)} /><OperationalInput label="OTJH expected" value={inclusion.otjExpected} onChange={(next) => updateSection("inclusion", "otjExpected", next)} /><OperationalInput label="Latest review" value={inclusion.latestReview} onChange={(next) => updateSection("inclusion", "latestReview", next)} /><OperationalInput label="Latest monthly" value={inclusion.latestMonthly} onChange={(next) => updateSection("inclusion", "latestMonthly", next)} /></div><div className="mt-3"><OperationalInput label="PLR records" type="number" value={value.plr?.records ?? ""} onChange={(next) => onChange({ ...value, plr: { records: Number(next) || 0 } })} /></div></article></div><div className="mt-4 flex justify-end gap-2"><RecordingButton type="button" className="rounded-md border border-background-300 px-3 py-2 text-[11px] font-semibold text-foreground-700 hover:bg-background-100" onClick={onCancel}>Cancel</RecordingButton><RecordingButton variant="primary" type="button" disabled={saving} className="rounded-md bg-primary-600 px-3 py-2 text-[11px] font-semibold text-background-50 hover:bg-primary-700 disabled:opacity-60" onClick={onSave}>{saving ? "Saving…" : "Save operational details"}</RecordingButton></div></section>;
}

function EditableOperationalSnapshot({ operational, open, onToggle, onSave }: { operational?: DeepDiveOperationalDetails; open: boolean; onToggle: () => void; onSave: (value: DeepDiveOperationalDetails) => Promise<void> }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<DeepDiveOperationalDetails>(() => operationalDraft(operational));
  const [saving, setSaving] = useState(false);
  useEffect(() => { if (!editing) setDraft(operationalDraft(operational)); }, [editing, operational]);
  const startEditing = () => { setDraft(operationalDraft(operational)); setEditing(true); if (!open) onToggle(); };
  const save = async () => { setSaving(true); try { await onSave(draft); setEditing(false); } finally { setSaving(false); } };
  return <div className="space-y-3"><OperationalSnapshot operational={operational} open={open} onToggle={onToggle} onEdit={startEditing} editing={editing} />{editing ? <OperationalEditor value={draft} onChange={setDraft} onCancel={() => setEditing(false)} onSave={() => void save()} saving={saving} /> : null}</div>;
}

function statusClass(status?: string) {
  switch (status) {
    case "Active":
    case "Delivery":
      return "bg-emerald-50 text-emerald-700";
    case "Completed":
      return "bg-sky-50 text-sky-700";
    case "Withdrawn":
    case "On break":
      return "bg-amber-50 text-amber-800";
    default:
      return "bg-background-100 text-foreground-600";
  }
}

export default function DeepDivePage() {
  // Matched learner-directory rows by record id, from the summary list. Kept apart
  // from the records so replacing a record with its detail keeps the match.
  const [learnerMatches, setLearnerMatches] = useState<Record<string, UserListRow>>({});
  const [deepDiveRecords, setDeepDiveRecords] = useState<DeepDiveRecord[]>([]);
  const [selectedMonth, setSelectedMonth] = useState(() => monthKey(new Date()));
  const [query, setQuery] = useState("");
  const [programme, setProgramme] = useState("All programmes");
  const [status, setStatus] = useState("All statuses");
  const [reviewStatus, setReviewStatus] = useState<ReviewStatusFilter>("all");
  const [journeyView, setJourneyView] = useState<"list" | "grid">("list");
  const [page, setPage] = useState(1);
  const [reviewListKind, setReviewListKind] = useState<ReviewListKind | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedBoard, setSelectedBoard] = useState<EnrolmentBoard | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState("");
  const [loadedRecordId, setLoadedRecordId] = useState<string | null>(null);
  const [recordDetailLoading, setRecordDetailLoading] = useState(false);
  const [recordDetailError, setRecordDetailError] = useState("");
  const [recordRetry, setRecordRetry] = useState(0);
  const [loading, setLoading] = useState(true);
  const [deepDiveError, setDeepDiveError] = useState("");
  const [importing, setImporting] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [importMessage, setImportMessage] = useState("");
  const [editing, setEditing] = useState(false);
  const [savingEdit, setSavingEdit] = useState(false);
  const [markingReviewed, setMarkingReviewed] = useState(false);
  const [editError, setEditError] = useState("");
  const [operationalOpen, setOperationalOpen] = useState(true);
  const [notesEditing, setNotesEditing] = useState(false);
  const [notesDraft, setNotesDraft] = useState("");
  const [savingNotes, setSavingNotes] = useState(false);
  const [editValues, setEditValues] = useState<DeepDiveEditValues>({ firstName: "", surname: "", fullName: "", dateOfBirth: "", uln: "", qualification: "", level: "", startDate: "", practicalEndDate: "", apprenticeshipEndDate: "", plannedGatewayDate: "", plannedEpaDate: "", reviewedBy: "", notes: "" });
  const learnerDialog = useRef<HTMLElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setDeepDiveError("");
    setImportMessage("");

    // One bounded request: the summary carries each record's matched learner
    // row, so the page no longer downloads the whole learner directory.
    void fetchDeepDiveSummaries()
      .then((result) => {
        if (cancelled) return;
        setDeepDiveRecords(result.records);
        setLearnerMatches(learnerMatchesFrom(result.records));
      })
      .catch((reason) => { if (!cancelled) setDeepDiveError(reason instanceof Error ? reason.message : "Deep Dive records could not be loaded."); })
      .finally(() => { if (!cancelled) setLoading(false); });

    return () => { cancelled = true; };
  }, [retry]);

  // Records added by an import or sync arrive without their learner match;
  // fetch the matches again in the background (the records themselves stay).
  const refreshLearnerMatches = () => {
    void fetchDeepDiveSummaries()
      .then((result) => setLearnerMatches(learnerMatchesFrom(result.records)))
      .catch(() => { /* Rows keep the details stored on the record until the next load. */ });
  };

  const currentMonth = monthKey(new Date());
  const months = useMemo(() => Array.from(new Set([currentMonth, ...deepDiveRecords.map((record) => monthKey(record.createdAt))].filter(Boolean))).sort().reverse(), [currentMonth, deepDiveRecords]);
  const monthlySyncCount = useMemo(() => deepDiveRecords.filter((record) => record.sourceSheet === "Created_users" && record.lmsLearnerId && monthKey(record.createdAt) === currentMonth).length, [currentMonth, deepDiveRecords]);
  const monthRecords = useMemo(() => deepDiveRecords.filter((record) => monthKey(record.createdAt) === selectedMonth), [deepDiveRecords, selectedMonth]);

  const mergedRows = useMemo<JourneyRow[]>(() => {
    return monthRecords.map((record) => {
      const matchedLearner = learnerMatches[record.id];
      const learner = matchedLearner ?? {
        id: `deep-dive:${record.id}`, uuid: null, name: record.fullName, type: "User", email: recordText(record, "email"), group: recordText(record, "group"),
        subscriptionStatus: "", subscriptionVerified: false, learningPlan: false,
        programme: recordText(record, "programme") || record.qualification || "Deep Dive record",
        cohort: recordText(record, "cohort"), programmeStatus: recordText(record, "programmeStatus") || "Status not recorded",
        source: recordText(record, "learnerType") === "commercial" ? "commercial" : "apprenticeship",
        referenceNumber: record.uln || recordText(record, "reference"),
      } satisfies UserListRow;
      return { key: `deep-dive:${record.id}`, learner, record, lmsId: matchedLearner?.id ?? record.lmsLearnerId };
    });
  }, [monthRecords, learnerMatches]);

  const programmes = useMemo(
    () => Array.from(new Set(mergedRows.map(({ learner }) => learner.programme).filter(Boolean))).sort(),
    [mergedRows],
  );
  const statuses = useMemo(
    () => Array.from(new Set(mergedRows.map(({ learner }) => learner.programmeStatus).filter(Boolean))).sort(),
    [mergedRows],
  );

  const filteredRows = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return mergedRows.filter((row) => {
      const { learner, record } = row;
      if (needle && ![learner.name, learner.email, learner.referenceNumber, learner.coachName, record?.uln, record?.qualification, record?.level].some((value) => value?.toLowerCase().includes(needle))) return false;
      if (programme !== "All programmes" && learner.programme !== programme) return false;
      if (status !== "All statuses" && learner.programmeStatus !== status) return false;
      if (reviewStatus === "reviewed" && !record?.reviewedBy) return false;
      if (reviewStatus === "awaiting" && record?.reviewedBy) return false;
      return true;
    }).sort((left, right) => {
      const leftArea = postcodeArea(left);
      const rightArea = postcodeArea(right);
      if (leftArea === "No postcode" && rightArea !== "No postcode") return 1;
      if (leftArea !== "No postcode" && rightArea === "No postcode") return -1;
      const areaOrder = leftArea.localeCompare(rightArea, "en", { sensitivity: "base" });
      if (areaOrder) return areaOrder;
      const leftPostcode = learnerPostcode(left);
      const rightPostcode = learnerPostcode(right);
      const postcodeOrder = leftPostcode.localeCompare(rightPostcode, "en", { numeric: true, sensitivity: "base" });
      return postcodeOrder || left.learner.name.localeCompare(right.learner.name, "en", { sensitivity: "base" });
    });
  }, [mergedRows, programme, query, reviewStatus, status]);

  const pageCount = Math.max(1, Math.ceil(filteredRows.length / JOURNEY_PAGE_SIZE));
  const currentPage = Math.min(page, pageCount);
  const pageOffset = (currentPage - 1) * JOURNEY_PAGE_SIZE;
  const pageRows = filteredRows.slice(pageOffset, pageOffset + JOURNEY_PAGE_SIZE);
  const pageNumbers = Array.from({ length: pageCount }, (_, index) => index + 1)
    .filter((number) => number === 1 || number === pageCount || Math.abs(number - currentPage) <= 1 || (currentPage <= 3 && number <= 5));

  const selectedRow = selectedId ? mergedRows.find((row) => row.key === selectedId) ?? null : null;
  const selected = selectedRow?.learner ?? null;
  const selectedRecordSummary = selectedRow?.record ?? null;
  const selectedRecord = loadedRecordId === selectedRecordSummary?.id ? selectedRecordSummary : null;
  const selectedLmsId = selectedRow?.lmsId ?? null;
  const operational = selectedRecord?.operational;
  const deepDiveReviewedCount = mergedRows.filter(({ record }) => Boolean(record?.reviewedBy)).length;
  const deepDiveAwaitingReviewCount = Math.max(0, mergedRows.length - deepDiveReviewedCount);
  const reviewListRows = mergedRows.filter(({ record }) => reviewListKind === "reviewed" ? Boolean(record?.reviewedBy) : reviewListKind === "awaiting" ? !record?.reviewedBy : false);
  const summaryCards = [
    { label: "Learners in scope", value: mergedRows.length, caption: `${monthLabel(selectedMonth)} · ${monthRecords.filter((record) => record.sourceSheet === "Created_users").length} synced + ${monthRecords.filter((record) => record.sourceSheet !== "Created_users").length} workbook`, kind: null },
    { label: "Learners reviewed", value: deepDiveReviewedCount, caption: "Deep Dive records marked reviewed", kind: "reviewed" as const },
    { label: "Awaiting review", value: deepDiveAwaitingReviewCount, caption: "Deep Dive records not yet reviewed", kind: "awaiting" as const },
  ];

  useEffect(() => {
    const id = selectedRecordSummary?.id;
    if (!id) {
      setLoadedRecordId(null);
      setRecordDetailLoading(false);
      setRecordDetailError("");
      return;
    }
    let cancelled = false;
    setLoadedRecordId(null);
    setRecordDetailLoading(true);
    setRecordDetailError("");
    void fetchDeepDiveRecord(id)
      .then((detail) => {
        if (cancelled) return;
        setDeepDiveRecords((current) => current.map((record) => record.id === id && detail.version >= record.version ? detail : record));
        setLoadedRecordId(id);
      })
      .catch((reason) => { if (!cancelled) setRecordDetailError(reason instanceof Error ? reason.message : "Deep Dive details could not be loaded."); })
      .finally(() => { if (!cancelled) setRecordDetailLoading(false); });
    return () => { cancelled = true; };
  }, [selectedRecordSummary?.id, recordRetry]);

  useEffect(() => {
    if (!selectedLmsId) {
      setSelectedBoard(null);
      setDetailError("");
      setDetailLoading(false);
      return;
    }
    let cancelled = false;
    setSelectedBoard(null);
    setDetailError("");
    setDetailLoading(true);
    void fetchEnrolmentBoard(selectedLmsId)
      .then((board) => { if (!cancelled) setSelectedBoard(board); })
      .catch((reason) => { if (!cancelled) setDetailError(reason instanceof Error ? reason.message : "Learner details could not be loaded."); })
      .finally(() => { if (!cancelled) setDetailLoading(false); });
    return () => { cancelled = true; };
  }, [selectedLmsId]);

  useEffect(() => {
    if (!selectedRecord) return;
    const { firstName, surname, fullName, dateOfBirth, uln, qualification, level, startDate, practicalEndDate, apprenticeshipEndDate, plannedGatewayDate, plannedEpaDate, reviewedBy, notes } = selectedRecord;
    if (!editing) setEditValues({ firstName, surname, fullName, dateOfBirth, uln, qualification, level, startDate, practicalEndDate, apprenticeshipEndDate, plannedGatewayDate, plannedEpaDate, reviewedBy, notes });
    if (!notesEditing) setNotesDraft(notes);
  }, [selectedRecord, editing, notesEditing]);

  useEffect(() => {
    setNotesEditing(false);
    setOperationalOpen(true);
    setEditing(false);
    setEditError("");
  }, [selectedRecord?.id]);

  useEffect(() => {
    if (!selectedId) return;
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    learnerDialog.current?.querySelector<HTMLButtonElement>('[aria-label="Close learner details"]')?.focus();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") { event.preventDefault(); setSelectedId(null); }
      if (event.key !== "Tab") return;
      const focusable = Array.from(learnerDialog.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), [tabindex="0"]') ?? []).filter((element) => element.getClientRects().length > 0);
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener("keydown", handleKeyDown);
      previouslyFocused?.focus();
    };
  }, [selectedId]);

  const handleWorkbookImport = async (file: File) => {
    setImporting(true);
    setImportMessage("");
    setDeepDiveError("");
    try {
      const [rows, hash] = await Promise.all([workbookToDeepDiveRows(file), sha256File(file)]);
      const result = await importDeepDiveWorkbook(file.name, hash, rows);
      setDeepDiveRecords((current) => {
        const byId = new Map(current.map((record) => [record.id, record]));
        result.records.forEach((record) => byId.set(record.id, record));
        return Array.from(byId.values());
      });
      setImportMessage(`${result.count} workbook learners imported · ${result.matched} matched to LMS`);
      refreshLearnerMatches();
    } catch (reason) {
      setDeepDiveError(reason instanceof Error ? reason.message : "The Deep Dive workbook could not be imported.");
    } finally {
      setImporting(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  };

  const handleCreatedUsersSync = async () => {
    setSyncing(true);
    setImportMessage("");
    setDeepDiveError("");
    try {
      const result = await syncDeepDiveFromCreatedUsers();
      setDeepDiveRecords((current) => {
        const byId = new Map(current.map((record) => [record.id, record]));
        result.records.forEach((record) => byId.set(record.id, record));
        return Array.from(byId.values());
      });
      setSelectedMonth(result.month);
      setPage(1);
      setImportMessage(`${result.added} new learners synced for ${result.month} · ${result.remaining} remaining`);
      refreshLearnerMatches();
    } catch (reason) {
      setDeepDiveError(reason instanceof Error ? reason.message : "Learner sync failed.");
    } finally {
      setSyncing(false);
    }
  };

  const saveDeepDiveEdit = async () => {
    if (!selectedRecord) return;
    setSavingEdit(true);
    setEditError("");
    try {
      const updated = await updateDeepDiveRecord(selectedRecord.id, selectedRecord.version, editValues);
      setDeepDiveRecords((current) => current.map((record) => record.id === updated.id ? updated : record));
      setEditing(false);
      setImportMessage("Deep Dive learner details saved.");
    } catch (reason) {
      setEditError(reason instanceof Error ? reason.message : "The Deep Dive learner details could not be saved.");
    } finally {
      setSavingEdit(false);
    }
  };

  const saveNotes = async () => {
    if (!selectedRecord) return;
    setSavingNotes(true);
    setEditError("");
    try {
      const updated = await updateDeepDiveRecord(selectedRecord.id, selectedRecord.version, { notes: notesDraft });
      setDeepDiveRecords((current) => current.map((record) => record.id === updated.id ? updated : record));
      setNotesEditing(false);
      setImportMessage("Learner notes saved.");
    } catch (reason) {
      setEditError(reason instanceof Error ? reason.message : "The learner notes could not be saved.");
    } finally {
      setSavingNotes(false);
    }
  };

  const saveOperational = async (operationalDetails: DeepDiveOperationalDetails) => {
    if (!selectedRecord) return;
    setEditError("");
    try {
      const updated = await updateDeepDiveRecord(selectedRecord.id, selectedRecord.version, { operational: operationalDetails });
      setDeepDiveRecords((current) => current.map((record) => record.id === updated.id ? updated : record));
      setImportMessage("Operational details saved.");
    } catch (reason) {
      setEditError(reason instanceof Error ? reason.message : "The operational details could not be saved.");
      throw reason;
    }
  };

  const markSelectedReviewed = async () => {
    if (!selectedRecord || markingReviewed || selectedRecord.reviewedBy) return;
    setMarkingReviewed(true);
    setEditError("");
    try {
      const updated = await markDeepDiveRecordReviewed(selectedRecord.id, selectedRecord.version);
      setDeepDiveRecords((current) => current.map((record) => record.id === updated.id ? updated : record));
      setImportMessage("Learner marked as reviewed.");
    } catch (reason) {
      setEditError(reason instanceof Error ? reason.message : "The learner could not be marked as reviewed.");
    } finally {
      setMarkingReviewed(false);
    }
  };

  if (loading) {
    return <div  className="rounded-xl border border-background-200 bg-background-50 p-8 text-sm text-foreground-600"><LoadingSkeleton label={"Loading Deep Dive learner journey…"} /></div>;
  }

  return (
    <div className={styles.page}>
      <header className={styles.hero}>
        <div className={styles.heroCopy}>
          <p className={styles.heroEyebrow}>Quality Assurance</p>
          <h1>Deep Dive</h1>
          <p className={styles.heroDescription}>A monthly review workspace for planned learner milestones, programme progress and review coverage.</p>
        </div>
        <div className={styles.heroActions}>
          <input ref={fileInput} type="file" accept=".ods,.xlsx,.xls" className="hidden" aria-label="Deep Dive workbook" onChange={(event) => { const file = event.target.files?.[0]; if (file) void handleWorkbookImport(file); }} />
          <RecordingButton variant="primary" type="button" disabled={importing || syncing} onClick={() => fileInput.current?.click()} className={styles.importButton}><Upload size={17} aria-hidden="true" />{importing ? "Importing…" : "Import Deep Dive workbook"}</RecordingButton>
          <RecordingButton type="button" disabled={importing || syncing || monthlySyncCount >= 30} onClick={() => void handleCreatedUsersSync()} className={styles.syncButton}>{syncing ? <RefreshCw size={17} className="animate-spin" aria-hidden="true" /> : <Users size={17} aria-hidden="true" />}{syncing ? "Syncing…" : monthlySyncCount >= 30 ? "30 learners synced this month" : "Sync up to 30 learners"}</RecordingButton>
          <span className={styles.period}>{monthlySyncCount}/30 synced in {monthLabel(currentMonth)}</span>
        </div>
      </header>

      {deepDiveError ? <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-[12px] text-amber-950">{deepDiveError}<RecordingButton type="button" className="ml-3 font-semibold underline" onClick={() => setRetry((value) => value + 1)}>Retry</RecordingButton></div> : null}
      {importMessage ? <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-[12px] text-emerald-900">{importMessage}</div> : null}

      <section className={styles.summary} aria-label="Deep Dive summary">
        {summaryCards.map((card, index) => {
          const Icon = [Users, ClipboardCheck, AlertTriangle][index];
          const content = <><span className={styles.summaryIcon}><Icon size={26} aria-hidden="true" /></span><div className={styles.summaryContent}><p>{card.label}</p><strong>{card.value}</strong><small>{card.caption}</small></div><svg className={styles.summaryWave} viewBox="0 0 220 75" fill="none" aria-hidden="true"><path d="M0 55 C32 55 38 23 72 29 S116 49 147 28 S183 7 220 10 L220 75 L0 75Z" fill="currentColor" opacity=".07" /><path d="M0 55 C32 55 38 23 72 29 S116 49 147 28 S183 7 220 10" stroke="currentColor" strokeWidth="1.8" /></svg></>;
          return card.kind ? <RecordingButton variant="surface" key={card.label} type="button" className={styles.summaryCard} onClick={() => setReviewListKind(card.kind)}>{content}</RecordingButton> : <article key={card.label} className={styles.summaryCard}>{content}</article>;
        })}
      </section>

      {reviewListKind ? <div className="fixed inset-0 z-[70] flex items-center justify-center bg-foreground-950/35 p-4" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setReviewListKind(null); }}>
        <section className="max-h-[calc(100vh-2rem)] w-full max-w-2xl overflow-y-auto rounded-2xl border border-background-200 bg-background-50 shadow-xl" role="dialog" aria-modal="true" aria-labelledby="deep-dive-review-list-title">
          <div className="sticky top-0 z-10 flex items-start justify-between gap-4 border-b border-background-200 bg-background-50 px-5 py-4"><div><p className="font-label text-[10.5px] font-semibold uppercase tracking-[0.1em] text-primary-700">Deep Dive review status</p><h2 id="deep-dive-review-list-title" className="mt-1 font-heading text-[20px] font-semibold text-foreground-950">{reviewListKind === "reviewed" ? "Learners reviewed" : "Awaiting review"}</h2><p className="mt-1 text-[12px] text-foreground-600">{reviewListRows.length} learner{reviewListRows.length === 1 ? "" : "s"}</p></div><RecordingButton variant="icon" type="button" aria-label="Close review status list" className="flex size-8 items-center justify-center rounded-md border border-background-300 text-foreground-600 hover:bg-background-100" onClick={() => setReviewListKind(null)}><i className="ri-close-line text-[17px]" aria-hidden="true" /></RecordingButton></div>
          <div className="space-y-2 p-5">{reviewListRows.length ? reviewListRows.map(({ key, learner, record }) => <RecordingButton variant="surface" key={key} type="button" className="flex w-full flex-col gap-2 rounded-lg border border-background-200 px-3 py-3 text-left transition hover:border-primary-300 hover:bg-primary-50/30 sm:flex-row sm:items-center sm:justify-between" onClick={() => { setReviewListKind(null); setSelectedId(key); }}><div><p className="text-[13px] font-semibold text-primary-700">{learner.name || record?.fullName || "Unnamed learner"}</p><p className="mt-0.5 text-[11px] text-foreground-500">{programmeLabel(learner)}</p></div><div className="text-[11px] text-foreground-600 sm:text-right">{record?.reviewedBy ? <><p><span className="font-semibold text-foreground-800">Reviewed by:</span> {record.reviewedBy}</p><p className="mt-0.5">{displayDate(record.reviewedAt?.slice(0, 10))}</p></> : <p className="font-semibold text-amber-700">Not reviewed yet</p>}</div></RecordingButton>) : <p className="rounded-lg bg-background-100 px-4 py-6 text-center text-[12px] text-foreground-500">No learners in this list.</p>}</div>
        </section>
      </div> : null}

      <section className={styles.filters} aria-label="Deep Dive filters">
        <div className={styles.filterGrid}>
          <div className="min-w-0">
            <label htmlFor="deep-dive-month" className="mb-1.5 block text-[11px] font-medium text-foreground-600">Sync month</label>
            <SelectMenu id="deep-dive-month" value={selectedMonth} onChange={(value) => { setSelectedMonth(value); setPage(1); }} size="sm" options={months.map((month) => ({ value: month, label: monthLabel(month) }))} />
          </div>
          <label className={styles.searchField}>Search learner, email, reference or coach<span><Search size={17} aria-hidden="true" /><input value={query} onChange={(event) => { setQuery(event.target.value); setPage(1); }} placeholder="Search…" /></span></label>
          <div className="min-w-0">
            <label htmlFor="deep-dive-programme" className="mb-1.5 block text-[11px] font-medium text-foreground-600">Programme</label>
            <SelectMenu id="deep-dive-programme" value={programme} onChange={(value) => { setProgramme(value); setPage(1); }} size="sm" searchable searchPlaceholder="Search programmes…" options={[{ value: "All programmes", label: "All programmes" }, ...programmes.map((item) => ({ value: item, label: item }))]} />
          </div>
          <div className="min-w-0">
            <label htmlFor="deep-dive-programme-status" className="mb-1.5 block text-[11px] font-medium text-foreground-600">Programme status</label>
            <SelectMenu id="deep-dive-programme-status" value={status} onChange={(value) => { setStatus(value); setPage(1); }} size="sm" options={[{ value: "All statuses", label: "All statuses" }, ...statuses.map((item) => ({ value: item, label: item }))]} />
          </div>
          <div className="min-w-0">
            <label htmlFor="deep-dive-review-status" className="mb-1.5 block text-[11px] font-medium text-foreground-600">Review status</label>
            <SelectMenu id="deep-dive-review-status" value={reviewStatus} onChange={(value) => { setReviewStatus(value as ReviewStatusFilter); setPage(1); }} size="sm" options={[{ value: "all", label: "All learners" }, { value: "reviewed", label: "Reviewed" }, { value: "awaiting", label: "Awaiting review" }]} />
          </div>
        </div>
      </section>

      <section className={styles.journey} aria-label="Learner Deep Dive table">
        <div className={styles.journeyHeading}>
          <div className={styles.journeyTitle}><span className={styles.journeyIcon}><Users size={24} aria-hidden="true" /></span><div><h2 id="deep-dive-journey-title">Learner journey</h2><p>{filteredRows.length} of {mergedRows.length} learners in scope</p></div></div>
          <div className={styles.journeyTools}><div className={styles.viewToggle} role="group" aria-label="Learner journey view"><RecordingButton variant="surface" type="button" aria-label="List view" aria-pressed={journeyView === "list"} onClick={() => setJourneyView("list")}><List size={19} aria-hidden="true" /></RecordingButton><RecordingButton variant="surface" type="button" aria-label="Grid view" aria-pressed={journeyView === "grid"} onClick={() => setJourneyView("grid")}><LayoutGrid size={18} aria-hidden="true" /></RecordingButton></div><span>Click a row for details</span></div>
        </div>
        <div className={styles.journeyPanel}>
        {journeyView === "list" ? <div
          role="region"
          aria-labelledby="deep-dive-journey-title"
          tabIndex={0}
          className={styles.tableScroll}
        >
          <table aria-labelledby="deep-dive-journey-title" className={styles.journeyTable}>
            <thead className="bg-background-100 text-[10.5px] uppercase tracking-[0.08em] text-foreground-500"><tr><th scope="col" className="w-[23%] px-4 py-3 font-semibold">Learner</th><th scope="col" className="w-[25%] px-4 py-3 font-semibold">Programme / cohort</th><th scope="col" className="px-4 py-3 font-semibold">Status</th><th scope="col" className="px-4 py-3 font-semibold">Planned dates</th><th scope="col" className="px-4 py-3 font-semibold">Reviewed date</th><th scope="col" className="px-4 py-3 font-semibold">Review status</th><th scope="col" className="px-4 py-3 font-semibold">Details</th></tr></thead>
            <tbody className="divide-y divide-background-100">
              {pageRows.map((row, rowIndex) => {
                  const { learner, record } = row;
                  const isSelected = selectedId === row.key;
                  const groupDivider = rowIndex > 0 && postcodeArea(pageRows[rowIndex - 1]) !== postcodeArea(row) ? styles.groupDivider : "";
                  return <tr key={row.key} className={groupDivider} aria-selected={isSelected} onClick={() => setSelectedId(isSelected ? null : row.key)}>
                    <td><RecordingButton variant="surface" type="button" className={styles.learnerNameButton} onClick={(event) => { event.stopPropagation(); setSelectedId(isSelected ? null : row.key); }}><LearnerIdentity learner={learner} /></RecordingButton></td>
                    <td className="break-words px-4 py-3 text-foreground-700">{programmeLabel(learner)}</td>
                    <td><span className={`${styles.programmeStatus} ${statusClass(learner.programmeStatus)}`}><span aria-hidden="true" />{learner.programmeStatus || "Not recorded"}</span></td>
                    <td><span className={styles.plannedDates}><CalendarDays size={15} aria-hidden="true" /><span>{displayDate(record?.startDate || learner.learnerStartDate || learner.startDate)} – {displayDate(record?.practicalEndDate || learner.learnerEndDate || learner.endDate)}</span></span></td>
                    <td className="whitespace-nowrap px-4 py-3 text-foreground-700">{record?.reviewedAt ? displayDate(record.reviewedAt.slice(0, 10)) : "Not reviewed"}</td>
                    <td><JourneyReviewBadge reviewed={Boolean(record?.reviewedBy)} /></td>
                    <td><RecordingButton type="button" className={styles.detailsButton} aria-label={`View details for ${learner.name || "Unnamed learner"}`} onClick={(event) => { event.stopPropagation(); setSelectedId(row.key); }}><span>View details</span><ArrowRight size={15} aria-hidden="true" /></RecordingButton></td>
                  </tr>;
                })}
            </tbody>
          </table>
        </div> : <div className={styles.learnerGrid} aria-label="Learner journey cards">{pageRows.map(({ key, learner, record }) => <article key={key} className={styles.learnerCard}>
          <LearnerIdentity learner={learner} />
          <p className={styles.cardProgramme}>{programmeLabel(learner)}</p>
          <span className={`${styles.programmeStatus} ${statusClass(learner.programmeStatus)}`}><span aria-hidden="true" />{learner.programmeStatus || "Not recorded"}</span>
          <dl><div><dt>Planned start</dt><dd>{displayDate(record?.startDate || learner.learnerStartDate || learner.startDate)}</dd></div><div><dt>Planned end</dt><dd>{displayDate(record?.practicalEndDate || learner.learnerEndDate || learner.endDate)}</dd></div><div><dt>Reviewed date</dt><dd>{record?.reviewedAt ? displayDate(record.reviewedAt.slice(0, 10)) : "Not reviewed"}</dd></div></dl>
          <div className={styles.cardFooter}><JourneyReviewBadge reviewed={Boolean(record?.reviewedBy)} /><RecordingButton type="button" className={styles.detailsButton} aria-label={`View details for ${learner.name || "Unnamed learner"}`} onClick={() => setSelectedId(key)}><span>View details</span><ArrowRight size={15} aria-hidden="true" /></RecordingButton></div>
        </article>)}</div>}
        {filteredRows.length === 0 ? <div className={styles.emptyState}><Search size={28} aria-hidden="true" /><p>No learners match the selected filters.</p></div> : null}
        <footer className={styles.tableFooter}>
          <p role="status">Showing {filteredRows.length ? pageOffset + 1 : 0}–{Math.min(pageOffset + JOURNEY_PAGE_SIZE, filteredRows.length)} of {filteredRows.length} learners</p>
          <nav className={styles.pagination} aria-label="Learner journey pagination">
            <RecordingButton variant="surface" type="button" aria-label="Previous page" disabled={currentPage === 1} onClick={() => setPage(currentPage - 1)}><ChevronLeft size={17} aria-hidden="true" /></RecordingButton>
            {pageNumbers.map((number, index) => <span key={number}>{index > 0 && number - pageNumbers[index - 1] > 1 ? <span className={styles.pageGap}>…</span> : null}<RecordingButton variant="surface" type="button" aria-label={`Page ${number}`} aria-current={currentPage === number ? "page" : undefined} onClick={() => setPage(number)}>{number}</RecordingButton></span>)}
            <RecordingButton variant="surface" type="button" aria-label="Next page" disabled={currentPage === pageCount} onClick={() => setPage(currentPage + 1)}><ChevronRight size={17} aria-hidden="true" /></RecordingButton>
          </nav>
        </footer>
        </div>
      </section>

      <footer className={styles.pageFooter}><details className={styles.sourceDetails}><summary>Source and sync details</summary><p>Imported Deep Dive workbook rows and matched LMS learner records. The monthly sync adds up to 30 learners of any programme status grouped by ILR postcode area; learners without an ILR postcode remain eligible. It does not create accounts or overwrite authoritative LMS fields.</p></details><p><span aria-hidden="true" />Form submission and quality approval are tracked separately.</p></footer>

      {selected ? <div className={styles.learnerOverlay} role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setSelectedId(null); }}>
        <section ref={learnerDialog} className={styles.learnerDialog} role="dialog" aria-modal="true" aria-labelledby="deep-dive-learner-title">
          <header className={styles.dialogHeader}>
            <div className={styles.learnerIdentity}><div className={styles.learnerAvatar} aria-hidden="true">{selected.name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join("")}</div><div><p className={styles.eyebrow}>Learner details</p><h2 id="deep-dive-learner-title">{selected.name}</h2><p className={styles.programmeName}>{programmeLabel(selected)}</p></div></div>
            <div className={styles.headerActions}><span className={`${styles.reviewBadge} ${selectedRecordSummary?.reviewedBy ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-800"}`}>{selectedRecordSummary?.reviewedBy ? <CheckCircle2 size={14} aria-hidden="true" /> : <Clock3 size={14} aria-hidden="true" />}{selectedRecordSummary?.reviewedBy ? "Reviewed" : "Awaiting review"}</span><RecordingButton variant="icon" type="button" aria-label="Close learner details" className={styles.closeButton} onClick={() => setSelectedId(null)}><X size={18} aria-hidden="true" /></RecordingButton></div>
          </header>
          <div className={styles.dialogBody}>
            <div className={styles.learnerOverview}><div className="rounded-lg bg-background-100 p-3"><p className="text-[10px] font-semibold uppercase tracking-[0.08em] text-foreground-500">Status</p><p className="mt-1 text-[12px] font-semibold text-foreground-900">{selected.programmeStatus || "Not recorded"}</p></div><div className="rounded-lg bg-background-100 p-3"><p className="text-[10px] font-semibold uppercase tracking-[0.08em] text-foreground-500">Coach</p><p className="mt-1 text-[12px] text-foreground-800">{selectedBoard?.user.owner || selected.coachName || "Not recorded"}</p></div><div className="rounded-lg bg-background-100 p-3"><p className="text-[10px] font-semibold uppercase tracking-[0.08em] text-foreground-500">Start</p><p className="mt-1 text-[12px] text-foreground-800">{displayDate(selectedRecord?.startDate || selectedBoard?.programme.learnerStartDate || selected.learnerStartDate || selected.startDate)}</p></div><div className="rounded-lg bg-background-100 p-3"><p className="text-[10px] font-semibold uppercase tracking-[0.08em] text-foreground-500">Practical end</p><p className="mt-1 text-[12px] text-foreground-800">{displayDate(selectedRecord?.practicalEndDate || selectedBoard?.programme.learnerEndDate || selected.learnerEndDate || selected.endDate)}</p></div></div>
            {selectedRecord ? <section className={styles.complianceCard}>
              <h3 className="font-heading text-[14px] font-semibold text-foreground-900">Compliance checks</h3>
              <dl className="mt-2 grid gap-2 text-[12px] sm:grid-cols-2">
                <div className="flex justify-between gap-3"><dt className="text-foreground-500">PLR records</dt><dd className="text-right text-foreground-800">{operational?.plr?.records ?? "Not recorded"}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-foreground-500">Declaration / exemptions</dt><dd className="text-right text-foreground-800">{operational?.declarations ? "Recorded" : "Not recorded"}</dd></div>
                <BilRecordCheck key={selectedRecord.id} record={selectedRecord} onSaved={(updated) => setDeepDiveRecords((current) => current.map((record) => record.id === updated.id ? updated : record))} />
              </dl>
            </section> : null}
            {selectedRecord ? <EditableOperationalSnapshot operational={operational} open={operationalOpen} onToggle={() => setOperationalOpen((value) => !value)} onSave={saveOperational} /> : null}
            {selectedRecord && !editing ? <section className={styles.notesCard}><div className="flex items-center justify-between gap-3"><h3 className="font-heading text-[14px] font-semibold text-foreground-900">Notes</h3>{!notesEditing ? <RecordingButton type="button" className="rounded-md border border-primary-200 bg-background-50 px-2.5 py-1.5 text-[11px] font-semibold text-primary-700 hover:bg-primary-50" onClick={() => setNotesEditing(true)}>Edit notes</RecordingButton> : null}</div>{notesEditing ? <div className="mt-3"><textarea value={notesDraft} onChange={(event) => setNotesDraft(event.target.value)} rows={6} placeholder="Write notes for this learner…" className="w-full resize-y rounded-lg border border-background-300 bg-background-50 px-3 py-2.5 text-[12px] leading-relaxed text-foreground-900 outline-none focus:border-primary-400 focus:ring-2 focus:ring-primary-100" />{editError ? <p role="alert" className="mt-2 text-[11px] text-red-700">{editError}</p> : null}<div className="mt-3 flex justify-end gap-2"><RecordingButton type="button" className="rounded-md border border-background-300 px-3 py-1.5 text-[11px] font-semibold text-foreground-700 hover:bg-background-100" onClick={() => { setNotesDraft(selectedRecord.notes); setNotesEditing(false); setEditError(""); }}>Cancel</RecordingButton><RecordingButton variant="primary" type="button" disabled={savingNotes} className="rounded-md bg-primary-600 px-3 py-1.5 text-[11px] font-semibold text-background-50 hover:bg-primary-700 disabled:opacity-60" onClick={() => void saveNotes()}>{savingNotes ? "Saving…" : "Save notes"}</RecordingButton></div></div> : <p className="mt-2 whitespace-pre-wrap text-[12px] leading-relaxed text-foreground-700">{selectedRecord.notes || "No notes recorded."}</p>}</section> : null}
            {editing && selectedRecord ? <section className="rounded-xl border border-primary-100 bg-primary-50/40 p-4"><label className="text-[11px] font-medium text-foreground-700">Notes<textarea value={editValues.notes} onChange={(event) => setEditValues((current) => ({ ...current, notes: event.target.value }))} rows={5} placeholder="Add operational notes for this learner…" className="mt-1.5 w-full resize-y rounded-md border border-background-300 bg-background-50 px-3 py-2 text-[12px] text-foreground-900 outline-none focus:border-primary-400 focus:ring-2 focus:ring-primary-100" /></label></section> : null}
            {detailLoading ? <div  className="rounded-lg bg-background-100 px-4 py-5 text-[12px] text-foreground-600"><LoadingSkeleton label={"Loading learner details…"} /></div> : null}
            {detailError ? <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-[12px] text-amber-950">{detailError}</div> : null}
            {recordDetailLoading ? <div role="status" className="rounded-lg bg-background-100 px-4 py-5 text-[12px] text-foreground-600">Loading Deep Dive details…</div> : null}
            {recordDetailError ? <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-[12px] text-amber-950">{recordDetailError}<RecordingButton type="button" className="ml-3 font-semibold underline" onClick={() => setRecordRetry((value) => value + 1)}>Retry</RecordingButton></div> : null}

            <div className={styles.detailsGrid}><div><h3 className="font-heading text-[14px] font-semibold text-foreground-900">Contact & ownership</h3><dl className="mt-2 space-y-2 text-[12px]"><div className="flex justify-between gap-3 border-b border-background-100 pb-2"><dt className="text-foreground-500">Email</dt><dd className="text-right text-foreground-800">{selectedBoard?.contact.email || selected.email || "Not recorded"}</dd></div>{selectedRecordSummary ? <IlrContactFields key={selectedRecordSummary.id} recordId={selectedRecordSummary.id} /> : null}<div className="flex justify-between gap-3 border-b border-background-100 pb-2"><dt className="text-foreground-500">Qualification / level</dt><dd className="text-right text-foreground-800">{[selectedRecord?.qualification, selectedRecord?.level].filter(Boolean).join(" · ") || "Not recorded"}</dd></div></dl></div><div><h3 className="font-heading text-[14px] font-semibold text-foreground-900">Gateway / EPA</h3><dl className="mt-2 space-y-2 text-[12px]"><div className="flex justify-between gap-3 border-b border-background-100 pb-2"><dt className="text-foreground-500">Apprenticeship end</dt><dd className="text-right text-foreground-800">{displayDate(selectedRecord?.apprenticeshipEndDate)}</dd></div><div className="flex justify-between gap-3 border-b border-background-100 pb-2"><dt className="text-foreground-500">Planned Gateway</dt><dd className="text-right text-foreground-800">{displayDate(selectedRecord?.plannedGatewayDate)}</dd></div><div className="flex justify-between gap-3 border-b border-background-100 pb-2"><dt className="text-foreground-500">Planned EPA</dt><dd className="text-right text-foreground-800">{displayDate(selectedRecord?.plannedEpaDate)}</dd></div></dl></div><div><h3 className="font-heading text-[14px] font-semibold text-foreground-900">Review ownership</h3><dl className="mt-2 text-[12px]"><div className="flex justify-between gap-3 border-b border-background-100 pb-2"><dt className="text-foreground-500">Reviewed by</dt><dd className="text-right text-foreground-800">{selectedRecord?.reviewedBy || "Not recorded"}</dd></div><div className="flex justify-between gap-3 border-b border-background-100 pb-2"><dt className="text-foreground-500">Reviewed at</dt><dd className="text-right text-foreground-800">{displayDate(selectedRecord?.reviewedAt?.slice(0, 10))}</dd></div></dl></div></div>
            {editing && selectedRecord ? <div className="rounded-xl border border-primary-100 bg-primary-50/40 p-4"><div className="flex items-start justify-between gap-3"><div><h3 className="font-heading text-[14px] font-semibold text-foreground-900">Edit Deep Dive details</h3><p className="mt-1 text-[11px] text-foreground-600">These values are saved to the imported Deep Dive record and do not overwrite the LMS learner profile.</p></div><span className="text-[10px] text-foreground-500">v{selectedRecord.version}</span></div><div className="mt-3 grid gap-3 sm:grid-cols-2"><label className="text-[11px] font-medium text-foreground-700">Full name<input value={editValues.fullName} onChange={(event) => setEditValues((current) => ({ ...current, fullName: event.target.value }))} className="mt-1 h-9 w-full rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px]" /></label><label className="text-[11px] font-medium text-foreground-700">ULN<input value={editValues.uln} onChange={(event) => setEditValues((current) => ({ ...current, uln: event.target.value }))} className="mt-1 h-9 w-full rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px]" /></label><label className="text-[11px] font-medium text-foreground-700">Qualification<input value={editValues.qualification} onChange={(event) => setEditValues((current) => ({ ...current, qualification: event.target.value }))} className="mt-1 h-9 w-full rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px]" /></label><label className="text-[11px] font-medium text-foreground-700">Level<input value={editValues.level} onChange={(event) => setEditValues((current) => ({ ...current, level: event.target.value }))} className="mt-1 h-9 w-full rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px]" /></label><label className="text-[11px] font-medium text-foreground-700">Start date<input type="date" value={editValues.startDate} onChange={(event) => setEditValues((current) => ({ ...current, startDate: event.target.value }))} className="mt-1 h-9 w-full rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px]" /></label><label className="text-[11px] font-medium text-foreground-700">Practical end date<input type="date" value={editValues.practicalEndDate} onChange={(event) => setEditValues((current) => ({ ...current, practicalEndDate: event.target.value }))} className="mt-1 h-9 w-full rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px]" /></label><label className="text-[11px] font-medium text-foreground-700">Planned Gateway<input type="date" value={editValues.plannedGatewayDate} onChange={(event) => setEditValues((current) => ({ ...current, plannedGatewayDate: event.target.value }))} className="mt-1 h-9 w-full rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px]" /></label><label className="text-[11px] font-medium text-foreground-700">Planned EPA<input type="date" value={editValues.plannedEpaDate} onChange={(event) => setEditValues((current) => ({ ...current, plannedEpaDate: event.target.value }))} className="mt-1 h-9 w-full rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px]" /></label><label className="text-[11px] font-medium text-foreground-700">Reviewed by<input value={editValues.reviewedBy} onChange={(event) => setEditValues((current) => ({ ...current, reviewedBy: event.target.value }))} className="mt-1 h-9 w-full rounded-md border border-background-300 bg-background-50 px-2.5 text-[12px]" /></label></div>{editError ? <p role="alert" className="mt-3 text-[11px] text-red-700">{editError}</p> : null}<div className="mt-3 flex justify-end"><RecordingButton variant="primary" type="button" disabled={savingEdit} onClick={() => void saveDeepDiveEdit()} className="rounded-md bg-primary-600 px-3 py-2 text-[11px] font-semibold text-background-50 disabled:opacity-60">{savingEdit ? "Saving…" : "Save changes"}</RecordingButton></div></div> : null}
            <div className={styles.milestonesCard}><h3 className="font-heading text-[14px] font-semibold text-foreground-900">Programme milestones</h3>{selectedBoard?.milestones?.length ? <div className="mt-2 space-y-2">{selectedBoard.milestones.slice(0, 8).map((milestone) => <div key={milestone.id} className="flex flex-col gap-1 rounded-lg border border-background-200 px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between"><div><p className="text-[12px] font-semibold text-foreground-800">{milestone.description || "Milestone"}</p><p className="text-[11px] text-foreground-500">{milestone.programme || programmeLabel(selected)}</p></div><span className="text-[11px] text-foreground-600">{displayDate(milestone.date)} · {milestone.status || "Not recorded"}</span></div>)}</div> : <p className="mt-2 text-[12px] text-foreground-500">No milestones are recorded on this learner board.</p>}</div>
          </div>
          {selectedRecord ? <footer className={styles.dialogFooter}><span className={styles.footerHint}><ShieldCheck size={16} aria-hidden="true" />Learner review</span><div className={styles.footerButtons}><RecordingButton type="button" className={styles.secondaryButton} onClick={() => setEditing((value) => !value)}>{editing ? "Cancel edit" : "Edit details"}</RecordingButton><RecordingButton variant="success" type="button" disabled={Boolean(selectedRecord.reviewedBy) || markingReviewed} className={`${styles.primaryButton} ${selectedRecord.reviewedBy ? "border border-emerald-200 bg-emerald-50 text-emerald-700" : "bg-primary-600 text-background-50 hover:bg-primary-700 disabled:opacity-60"}`} onClick={() => void markSelectedReviewed()}>{selectedRecord.reviewedBy ? "Reviewed" : markingReviewed ? "Marking…" : "Mark reviewed"}</RecordingButton></div></footer> : null}
        </section>
      </div> : null}
    </div>
  );
}
