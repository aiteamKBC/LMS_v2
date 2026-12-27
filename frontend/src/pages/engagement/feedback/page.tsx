import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AuthContext } from '@/hooks/useAuth.helpers';
import { FeedbackLeaveGuard, positiveId, useFeedbackNavigation, useFeedbackOverlay, useFeedbackScroll } from '@/features/feedback/useFeedbackNavigation';
import { useNavigate } from 'react-router-dom';
import { Users } from 'lucide-react';
import Swal from 'sweetalert2';
import { feedbackApi, type FeedbackAnalyticsData, type FeedbackAssignmentSource, type FeedbackForm, type FeedbackFormVersion, type FeedbackLearnerOption, type FeedbackQrResponseDetail, type FeedbackRecipient, type FeedbackResponse, type FeedbackResponseActivity } from '@/api/feedback';
import { FeedbackDashboard } from '@/features/feedback/FeedbackDashboard';
import { ResponseEmailPanel } from '@/features/feedback/ResponseEmailPanel';
import { AttendeeFeedbackManager } from '@/features/feedback/AttendeeFeedbackManager';
import { ReviewRecipients } from '@/features/feedback/McmRecipients';
import { AssignmentEmailStatus } from '@/features/feedback/AssignmentEmailStatus';
import { FEEDBACK_TYPE_LABELS } from '@/features/feedback/feedbackDashboardData';
import { feedbackRespondentLabel } from '@/features/feedback/feedbackRespondentLabel';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { WorkspaceHeroBanner } from '@/components/feature/WorkspaceHeroBanner';
import QualityModal from '@/pages/coaching-recordings/QualityModal';
import { FormRenderer } from '@/features/feedback/FormRenderer';
import { useOperatorIdentity } from '@/hooks/useOperatorIdentity';
import { roleNavMap } from '@/mocks/navigation';
import responseTableStyles from './ResponsesTable.module.css';
import { EmployerAssignments } from './EmployerAssignments';
import { useFeedbackTabResource } from '@/features/feedback/useFeedbackTabResource';

import { SatisfactionInbox } from './SatisfactionInbox';

type Tab = 'overview' | 'forms' | 'responses' | 'insights' | 'satisfaction';
const tabLabels: Record<Tab, string> = { overview: 'Overview', forms: 'Forms', responses: 'Responses', insights: 'Analytics', satisfaction: 'Satisfaction' };
type ResponseRow = Omit<FeedbackResponse, 'id' | 'formId' | 'templateKey' | 'startedAt'> & {
  id: number | string; formId: number | null; templateKey: string | null; startedAt: string | null; enteredEmail?: string;
};
const nav = roleNavMap.engagement;
const button = 'rounded-lg px-3 py-2 text-xs font-semibold transition-colors';
const loadResponses = () => feedbackApi.responses({ includeQrResponses: true });

export default function FeedbackPage() {
  const auth = useContext(AuthContext);
  return <FeedbackWorkspace key={auth?.auth.account?.id ?? 'preview'} />;
}

function FeedbackWorkspace() {
  const operator = useOperatorIdentity();
  const navigate = useNavigate();
  const { params, change, open, remember, privateFilters } = useFeedbackNavigation();
  const requestedTab = params.get('tab');
  const tab: Tab = requestedTab === 'analytics' || requestedTab === 'insights' ? 'insights'
    : requestedTab === 'forms' || requestedTab === 'responses' || requestedTab === 'satisfaction' ? requestedTab : 'overview';
  const setTab = (next: Tab, formId?: number) => {
    if (next !== tab) change({ satisfactionId: null, tab: next === 'insights' ? 'analytics' : next, ...(formId ? { formId, status: null } : {}) },
      formId ? { privateFilters: { tutor: '', coach: '', learner: '' } } : { overlay: false });
  };
  const [revision, setRevision] = useState(0);
  const responseId = positiveId(params.get('response'));
  const qr = params.get('qrResponse');
  const qrId = qr && /^[\w-]{1,80}$/.test(qr) ? qr : null;
  const hasDetail = Boolean(responseId || qrId);
  // A pasted detail URL should never start the list or dashboard behind the dialog.
  const [listMounted, setListMounted] = useState(!hasDetail);
  useEffect(() => { if (!hasDetail) setListMounted(true); }, [hasDetail]);
  const loadDetail = useCallback(async (): Promise<FeedbackResponse | FeedbackQrResponseDetail> => {
    const { response } = responseId ? await feedbackApi.response(responseId) : await feedbackApi.qrResponse(qrId!);
    if (response.id !== (responseId ?? qrId)) throw new Error('The requested response is unavailable.');
    return response;
  }, [responseId, qrId]);
  const detailKey = responseId ? 'response-' + responseId : 'qr-' + qrId;
  const detail = useFeedbackTabResource(loadDetail, hasDetail, revision, detailKey);
  const viewing = hasDetail ? detail.data : null;
  const [insightsOpened, setInsightsOpened] = useState(tab === 'insights' && listMounted);
  useEffect(() => { if (tab === 'insights' && listMounted) setInsightsOpened(true); }, [tab, listMounted]);
  const formData = useFeedbackTabResource(feedbackApi.listForms, listMounted && tab !== 'insights' && tab !== 'satisfaction', revision);
  const selectedForm = positiveId(params.get('formId'));
  const showResponses = listMounted && tab === 'responses';
  const allResponses = useFeedbackTabResource(loadResponses, showResponses && !selectedForm, revision);
  const loadFormResponses = useCallback(() => feedbackApi.responses({
    formId: selectedForm!, includeVersions: true, includeQrResponses: true,
  }), [selectedForm]);
  const useAll = useMemo(() => !selectedForm || Boolean(showResponses && allResponses.data
    && Date.now() - (allResponses.loadedAt ?? 0) < 30000), [selectedForm, showResponses, allResponses.data, allResponses.loadedAt]);
  const scopedResponses = useFeedbackTabResource(loadFormResponses, showResponses && !useAll, revision, String(selectedForm));
  const responseData = useAll ? allResponses : scopedResponses;
  const analyticsData = useFeedbackTabResource(feedbackApi.analytics, listMounted && tab === 'overview', revision);
  const forms = useMemo(() => formData.data?.forms || [], [formData.data]);
  const responses = useMemo<ResponseRow[]>(() => {
    if (!responseData.data) return [];
    const { responses, qrResponses = [] } = responseData.data;
    const publicRows = qrResponses.map<ResponseRow>(row => ({
      id: row.id, formId: row.formId ?? null, templateKey: row.templateKey ?? null, formTitle: row.title, formType: row.formType,
      learnerId: null, learnerName: row.respondentName || '', enteredEmail: row.email, programme: '', status: 'completed', activity: { kind: 'general', title: 'Feedback link', date: null, tutorName: '' },
      deliveryId: null, sessionTitle: '', sessionStartsAt: null, tutorName: '',
      startedAt: null, updatedAt: row.submittedAt, submittedAt: row.submittedAt,
    }));
    return [...responses, ...publicRows].sort((left, right) => Date.parse(right.updatedAt) - Date.parse(left.updatedAt));
  }, [responseData.data]);
  const analytics = analyticsData.data?.analytics || null;
  const summary = formData.data?.summary;
  const search = privateFilters.formSearch ?? '';
  const status = params.get('formStatus') || 'all';
  const modalForm = (key: string) => tab === 'forms' ? forms.find(form => form.id === positiveId(params.get(key))) : undefined;
  const assignment = modalForm('assign');
  const assigning = assignment?.status === 'published' && ['general', 'attendee_feedback'].includes(assignment.formType)
    ? assignment : undefined;
  const recipientForm = modalForm('assigned');
  const versionForm = modalForm('versions');
  const hasFormDialog = tab === 'forms' && ['assign', 'assigned', 'versions'].some(key => params.has(key));
  const missingForm = hasFormDialog && formData.data && !assigning && !recipientForm && !versionForm;
  const closeForm = useFeedbackOverlay(hasFormDialog && !hasDetail, 'assign', 'assigned', 'versions', 'source', 'recipientPage', 'mcm', 'reviewView', 'period', 'day', 'dayPage', 'from', 'to', 'coachPage');
  const closeResponse = useFeedbackOverlay(hasDetail, 'response', 'qrResponse');
  const refresh = useCallback(() => setRevision(value => value + 1), []);
  const required = tab === 'insights' || tab === 'satisfaction' ? [] : tab === 'responses' ? [formData, responseData] : [formData];
  const loading = required.some(resource => resource.loading);
  const unavailable = required.some(resource => !resource.data);

  const filtered = useMemo(() => forms.filter(form => (status === 'all' || form.status === status) && form.title.toLowerCase().includes(search.toLowerCase())), [forms, search, status]);

  async function action(form: FeedbackForm, kind: 'publish' | 'draft' | 'close' | 'duplicate' | 'delete') {
    if (kind === 'delete') {
      const result = await Swal.fire({ icon: 'warning', title: 'Delete feedback form?', text: 'This cannot be undone.', showCancelButton: true, confirmButtonText: 'Delete', confirmButtonColor: '#dc2626' });
      if (!result.isConfirmed) return;
    }
    try {
      if (kind === 'duplicate') await feedbackApi.duplicateForm(form.id);
      else if (kind === 'delete') await feedbackApi.deleteForm(form.id);
      else await feedbackApi.setStatus(form.id, kind === 'publish' ? 'published' : kind === 'draft' ? 'draft' : 'closed');
      await refresh();
    } catch (error) { await Swal.fire({ icon: 'error', title: 'Action failed', text: error instanceof Error ? error.message : 'Unexpected error.' }); }
  }

  function openResponse(id: ResponseRow['id']) {
    open(typeof id === 'string' ? { qrResponse: id } : { response: id });
  }

  return <WorkspaceShell role="engagement" roleLabel={nav.label} navItems={nav.items} workspaceLabel={nav.workspaceLabel} pageTitle="Feedback" pageSubtitle="Create, assign, and analyse learner feedback forms" userName={operator.name} userRole={operator.role}>
    {listMounted && <div className="space-y-5 p-6">
      {tab !== 'insights' && tab !== 'satisfaction' && <>
      <WorkspaceHeroBanner
        heading="h1"
        title="Feedback Forms"
        eyebrow="Reports / Feedback"
        description="Build flexible forms, assign them to learners, monitor completion, and review responses."
        icon="ri-chat-3-line"
        actions={<button onClick={() => navigate('/engagement/reports/feedback/create', { state: { fromFeedback: true } })} className="rounded-lg border border-foreground-200 bg-background-50 px-4 py-2.5 text-xs font-bold text-primary-700">+ Create Feedback Form</button>}
      />
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{[
        ['Total Forms', summary?.totalForms ?? '—', 'ri-file-list-3-line'], ['Published', summary?.publishedForms ?? '—', 'ri-send-plane-line'], ['Draft', summary?.draftForms ?? '—', 'ri-draft-line'], ['Responses', summary?.totalResponses ?? '—', 'ri-chat-check-line'],
      ].map(([label, value, icon]) => <div key={String(label)} className="rounded-xl border border-foreground-200/60 bg-background-50 p-4"><div className="flex items-center justify-between"><div><p className="text-xs text-foreground-500">{label}</p><p className="mt-1 text-2xl font-bold text-foreground-900">{value}</p></div><span className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary-50 text-primary-600"><i className={`${icon} text-lg`} /></span></div></div>)}</div>
      </>}
      <div className="ui-page-tabs flex gap-1 overflow-x-auto rounded-lg bg-background-100 p-1">{(Object.keys(tabLabels) as Tab[]).map(value => <button key={value} aria-pressed={tab === value} onClick={() => setTab(value)} className={`${button} !transition-none whitespace-nowrap ${tab === value ? 'primary-action text-white shadow-sm' : 'bg-transparent text-foreground-600 hover:bg-background-50'}`}>{tabLabels[value]}</button>)}</div>
      {tab === 'satisfaction' && <SatisfactionInbox />}
      {required.map((resource, index) => resource.error && <div key={index} role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">{resource.error} <button type="button" className="font-semibold underline" onClick={resource.reload}>Retry feedback</button></div>)}
       {loading ? <div  className="rounded-xl border bg-white p-10 text-center text-sm text-foreground-400"><LoadingSkeleton label={"Loading feedback…"} variant="rows" /></div> : !unavailable && <>
        {tab === 'overview' && <><Overview analytics={analytics} forms={forms} analyticsLoading={analyticsData.loading} onViewForms={() => setTab('forms')} />{analyticsData.error && <div role="alert" className="text-sm text-rose-700">{analyticsData.error} <button type="button" onClick={analyticsData.reload}>Retry overview analytics</button></div>}</>}
        {tab === 'forms' && <FormsTable forms={filtered} search={search} status={status} onSearch={value => remember({ formSearch: value })} onStatus={value => change({ formStatus: value })} onEdit={form => navigate(`/engagement/reports/feedback/forms/${form.id}/edit`, { state: { fromFeedback: true } })} onPreview={form => navigate(`/engagement/reports/feedback/forms/${form.id}/preview`, { state: { fromFeedback: true } })} onAssign={form => open({ assign: form.id })} onViewRecipients={form => open({ assigned: form.id })} onViewVersions={form => open({ versions: form.id })} onResponses={form => setTab('responses', form.id)} onAction={action} />}
        {tab === 'responses' && <>
          {responseData.data?.qrResponsesError && <p role="status" className="rounded-lg bg-amber-50 p-3 text-sm text-amber-800">{responseData.data.qrResponsesError}</p>}
          <ResponsesTable responses={responses} forms={forms} onOpen={id => void openResponse(id)} />
        </>}
      </>}
      {insightsOpened && <div hidden={tab !== 'insights'}><FeedbackDashboard active={tab === 'insights'} revision={revision} onViewResponse={id => void openResponse(id)} /></div>}
    </div>}
    {missingForm && <Modal title="Feedback form" onClose={closeForm}><p role="alert">This form or action is unavailable.</p></Modal>}
    {assigning?.formType === 'attendee_feedback' && <AttendeeFeedbackManager form={assigning} onClose={closeForm} onChanged={refresh} />}
    {assigning && assigning.formType !== 'attendee_feedback' && <AssignmentDialog form={assigning} onClose={closeForm} onAssigned={() => { closeForm(); refresh(); }} />}
    {recipientForm && (recipientForm.formType === 'post_mcm_review' || recipientForm.formType === 'post_progress_review'
      ? <Modal title={`Assigned learners — ${recipientForm.title}`} onClose={closeForm} hideClose wide>
        <ReviewRecipients key={recipientForm.id} formId={recipientForm.id} formType={recipientForm.formType} />
        <div className="sticky bottom-4 z-10 ml-auto mt-5 flex w-fit flex-wrap justify-end gap-3">
          <button type="button" onClick={closeForm} className={`${button} primary-action bg-primary-600 text-white shadow-sm hover:bg-primary-700 disabled:opacity-50`}>Back</button>
        </div>
      </Modal>
      : <RecipientsDialog form={recipientForm} onClose={closeForm} />)}
    {versionForm && <VersionsDialog form={versionForm} onClose={closeForm} onPreview={id => navigate(`/engagement/reports/feedback/forms/${id}/preview`, { state: { fromFeedback: true } })} />}
    {hasDetail && <QualityModal key={detailKey} title="Feedback response" onClose={closeResponse}>
      {!viewing ? <>
        {detail.error
          ? <div role="alert">{detail.error} <button className={button} onClick={detail.reload}>Retry response</button></div>
          : <LoadingSkeleton label="Loading feedback response…" variant="rows" />}
        <button type="button" onClick={closeResponse} className={button}>Back</button>
      </> : 'layout' in viewing
        ? <PublicResponseDetails response={viewing} />
        : <ResponseDetails response={viewing} onClose={closeResponse} />}
    </QualityModal>}
  </WorkspaceShell>;
}

function Overview({ analytics, forms, onViewForms, analyticsLoading = false }: { analytics: FeedbackAnalyticsData | null; forms: FeedbackForm[]; onViewForms: () => void; analyticsLoading?: boolean }) {
  return <div className="grid gap-5 xl:grid-cols-[1.4fr_1fr]"><div className="rounded-xl border border-foreground-200/60 bg-background-50 p-5"><div className="mb-4 flex items-center justify-between"><h2 className="font-heading text-sm font-semibold text-foreground-900">Recently updated forms</h2><button onClick={onViewForms} className="text-xs font-semibold text-primary-600">View all</button></div><div className="divide-y divide-background-200">{forms.slice(0, 5).map(form => <div key={form.id} className="flex items-center justify-between py-3"><div><p className="text-sm font-medium text-foreground-800">{form.title}</p><p className="text-[11px] text-foreground-400">Updated {formatDate(form.updatedAt)}</p></div><Status status={form.status} /></div>)}{!forms.length && <p className="py-8 text-center text-sm text-foreground-400">Create your first feedback form to get started.</p>}</div></div>{analytics ? <AnalyticsKpis data={analytics} compact /> : analyticsLoading && <p role="status" className="p-5 text-sm text-foreground-500">Loading overview analytics…</p>}</div>;
}

function FormsTable({ forms, search, status, onSearch, onStatus, onEdit, onPreview, onAssign, onViewRecipients, onViewVersions, onResponses, onAction }: { forms: FeedbackForm[]; search: string; status: string; onSearch: (v: string) => void; onStatus: (v: string) => void; onEdit: (f: FeedbackForm) => void; onPreview: (f: FeedbackForm) => void; onAssign: (f: FeedbackForm) => void; onViewRecipients: (f: FeedbackForm) => void; onViewVersions: (f: FeedbackForm) => void; onResponses: (form: FeedbackForm) => void; onAction: (f: FeedbackForm, a: 'publish' | 'draft' | 'close' | 'duplicate' | 'delete') => void }) {
  const scroll = useFeedbackScroll<HTMLDivElement>('forms');
  return <div className={responseTableStyles.card}>
    <div className={`${responseTableStyles.toolbar} ${responseTableStyles.filters} ${responseTableStyles.formFilters}`}><input aria-label="Search forms" value={search} onChange={e => onSearch(e.target.value)} placeholder="Search forms…" className="min-w-56 flex-1 rounded-lg border border-foreground-200 px-3 py-2 text-xs" /><select aria-label="Filter forms by status" value={status} onChange={e => onStatus(e.target.value)} className="rounded-lg border border-foreground-200 px-3 py-2 text-xs"><option value="all">All statuses</option><option value="draft">Draft</option><option value="published">Published</option><option value="closed">Closed</option></select></div>
    <div ref={scroll} role="region" aria-label="Scroll feedback forms" tabIndex={0} className={`${responseTableStyles.scrollArea} ${responseTableStyles.formScroll}`}>
      <table aria-label="Feedback forms" className={`w-full text-left text-xs ${responseTableStyles.table} ${responseTableStyles.formsTable}`}><thead className="bg-background-100 text-foreground-500"><tr>{['Form Name', 'Status', 'Assigned', 'Responses', 'Created', 'Last Updated', 'Actions'].map(x => <th scope="col" key={x} className="px-4 py-3 font-semibold">{x}</th>)}</tr></thead><tbody>{forms.map(form => {
      const versioned = ['post_lecture', 'post_mcm_review', 'post_progress_review', 'post_progress_review_employer', 'post_epa_review', 'mid_module', 'end_module'].includes(form.formType);
      return <tr key={form.id}><td className="px-4 py-3 font-semibold text-foreground-900"><span>{form.title}</span>{versioned && <span className="ml-2 rounded-full bg-primary-50 px-2 py-0.5 text-[10px] text-primary-700">v{form.version}</span>}</td><td className="px-4 py-3"><span className={responseTableStyles.status} data-status={form.status}><Status status={form.status} /></span></td>
        <td className="px-4 py-3">
          <span aria-hidden="true" className={responseTableStyles.formFieldLabel}>Assigned</span>
          <button
            type="button"
            className={responseTableStyles.assignedButton}
            aria-label={`View list of assignments for ${form.title} (${form.assignedCount})`}
            aria-haspopup="dialog"
            disabled={!form.assignedCount}
            onClick={() => onViewRecipients(form)}
          >
            <Users size={15} aria-hidden="true" />
            View list
            <span className={responseTableStyles.assignedCount}>{form.assignedCount}</span>
          </button>
        </td>
        <td className="px-4 py-3"><span aria-hidden="true" className={responseTableStyles.formFieldLabel}>Responses</span>{form.responseCount} / {form.assignedCount || '—'}</td>
        <td className="px-4 py-3 text-foreground-500"><span aria-hidden="true" className={responseTableStyles.formFieldLabel}>Created</span>{formatDate(form.createdAt)}</td>
        <td className="px-4 py-3 text-foreground-500"><span aria-hidden="true" className={responseTableStyles.formFieldLabel}>Last Updated</span>{formatDate(form.updatedAt)}</td>
        <td className="px-4 py-3"><div className={`flex flex-wrap gap-x-3 gap-y-1 text-[11px] font-semibold ${responseTableStyles.formActions}`}><button onClick={() => onEdit(form)} className="text-primary-600">Edit</button><button onClick={() => onPreview(form)} className="text-primary-600">Preview</button>{versioned && <button onClick={() => onViewVersions(form)} className="text-primary-600">Versions</button>}<button onClick={() => void onAction(form, 'duplicate')} className="text-primary-600">Duplicate</button>{form.formType === 'attendee_feedback' && <button disabled={form.status !== 'published'} onClick={() => onAssign(form)} className="text-primary-600 disabled:text-foreground-300">Import attendees</button>}{form.formType === 'general' && <button disabled={form.status !== 'published'} onClick={() => onAssign(form)} className="text-primary-600 disabled:text-foreground-300">Assign</button>}{form.status === 'draft' && <button onClick={() => void onAction(form, 'publish')} className="text-emerald-600">Publish</button>}{form.status === 'published' && <><button onClick={() => void onAction(form, 'draft')} className="text-amber-600">Unpublish</button><button onClick={() => void onAction(form, 'close')} className="text-amber-700">Close</button></>}<button onClick={() => onResponses(form)} className="text-primary-600">Responses</button><button onClick={() => void onAction(form, 'delete')} className="text-red-600">Delete</button></div></td></tr>;
    })}{!forms.length && <tr><td colSpan={7} className="p-10 text-center text-foreground-400">No feedback forms match these filters.</td></tr>}</tbody></table></div>
  </div>;
}

function ResponsesTable({ responses, forms, onOpen }: { responses: ResponseRow[]; forms: FeedbackForm[]; onOpen: (id: ResponseRow['id']) => void }) {
  const { params, change, remember, privateFilters } = useFeedbackNavigation();
  const scroll = useFeedbackScroll<HTMLDivElement>('responses');
  const formId = String(positiveId(params.get('formId')) ?? 'all');
  const status = params.get('status') || 'all';
  const { tutor = 'all', learner = '', coach = 'all' } = privateFilters;
  const selectedTemplateKey = forms.find(form => form.id === Number(formId))?.templateKey;
  const formResponses = responses.filter(response => formId === 'all' || response.formId === Number(formId)
    || Boolean(selectedTemplateKey && response.templateKey === selectedTemplateKey));
  const hasLectures = formResponses.some(response => response.formType === 'post_lecture');
  const tutors = [...new Set(formResponses.filter(response => response.formType === 'post_lecture').map(response => response.tutorName.trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  const activeTutor = tutors.includes(tutor) ? tutor : 'all';
  const reviewResponses = formResponses.filter(response => response.activity?.kind === 'review');
  const coaches = [...new Set(reviewResponses.map(response => response.activity?.coachName?.trim() || '').filter(Boolean))].sort((a, b) => a.localeCompare(b));
  const activeCoach = coaches.includes(coach) ? coach : 'all';
  const filtered = formResponses.filter(response => (
    (status === 'all' || response.status === status)
    && (activeTutor === 'all' || response.tutorName.trim() === activeTutor)
    && (activeCoach === 'all' || (response.activity?.kind === 'review' && response.activity.coachName?.trim() === activeCoach))
    && [response.learnerName, response.enteredEmail].some(value => value?.toLowerCase().includes(learner.toLowerCase()))
  ));
  return <div className={responseTableStyles.card}>
    <div className={responseTableStyles.toolbar}>
      <div className={responseTableStyles.filters}>
      <select aria-label="Filter by form" value={formId} onChange={e => change({ formId: e.target.value === 'all' ? null : e.target.value }, { privateFilters: { coach: 'all', tutor: 'all' } })} className="rounded-lg border px-3 py-2 text-xs"><option value="all">All forms</option>{forms.map(form => <option key={form.id} value={form.id}>{form.title}</option>)}</select>
      <select aria-label="Filter by status" value={status} onChange={e => change({ status: e.target.value })} className="rounded-lg border px-3 py-2 text-xs"><option value="all">All statuses</option><option value="in_progress">In progress</option><option value="completed">Completed</option></select>
      {hasLectures && <select aria-label="Filter by tutor" value={activeTutor} onChange={e => remember({ tutor: e.target.value, coach: 'all' })} className="rounded-lg border px-3 py-2 text-xs"><option value="all">All tutors</option>{tutors.map(name => <option key={name} value={name}>{name}</option>)}</select>}
      {reviewResponses.length > 0 && <select aria-label="Filter by coach" value={activeCoach} onChange={e => remember({ coach: e.target.value, tutor: 'all' })} className="rounded-lg border px-3 py-2 text-xs"><option value="all">All coaches</option>{coaches.map(name => <option key={name} value={name}>{name}</option>)}</select>}
      <input aria-label="Search respondent" value={learner} onChange={e => remember({ learner: e.target.value })} placeholder="Search respondent…" className="rounded-lg border px-3 py-2 text-xs" />
      </div>
    </div>
    <div ref={scroll} role="region" aria-label="Scroll feedback responses" tabIndex={0} className={responseTableStyles.scrollArea}><table aria-label="Feedback responses" className={`w-full text-left text-xs ${responseTableStyles.table}`}>
      <thead className="bg-background-100 text-foreground-500"><tr>{['Form', 'Related activity', 'Respondent', 'Programme', 'Status', 'Assigned', 'Started', 'Submitted'].map(label => <th key={label} className="px-4 py-3">{label}</th>)}</tr></thead>
      <tbody>{filtered.map(response => <tr key={response.id} onClick={() => onOpen(response.id)} className="cursor-pointer">
        <td className="px-4 py-3"><button type="button" className="text-left font-semibold text-foreground-900 hover:text-primary-700 focus-visible:outline-primary-500" onClick={event => { event.stopPropagation(); onOpen(response.id); }}>{response.formTitle}</button><p className="mt-1 text-[10px] text-foreground-500">{FEEDBACK_TYPE_LABELS[response.formType]}</p></td>
        <td className="min-w-64 max-w-sm px-4 py-3"><ResponseActivity response={response} /></td>
        <td className="px-4 py-3">
          <p className={responseTableStyles.respondent}>{response.learnerName || response.enteredEmail}</p>
          <p className="mt-1 break-all text-[10px] text-foreground-500">{response.enteredEmail
            ? response.learnerName ? response.enteredEmail : 'Email entered'
            : feedbackRespondentLabel(response)}</p>
        </td>
        <td className="px-4 py-3">{response.programme || '—'}</td>
        <td className="px-4 py-3"><span className={responseTableStyles.status} data-status={response.status}><Status status={response.status} /></span></td>
        <td className="whitespace-nowrap px-4 py-3">{response.assignedAt ? new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', year: 'numeric', timeZone: 'Europe/London' }).format(new Date(response.assignedAt)) : 'Not recorded'}</td>
        <td className="whitespace-nowrap px-4 py-3">{formatDate(response.startedAt)}</td>
        <td className="whitespace-nowrap px-4 py-3">{formatDate(response.submittedAt)}</td>
      </tr>)}{!filtered.length && <tr><td colSpan={8} className="p-10 text-center text-foreground-400">No responses found.</td></tr>}</tbody>
    </table></div>
  </div>;
}

function ResponseActivity({ response }: { response: ResponseRow }) {
  // Lecture fields also support a frontend rollout ahead of the additive list
  // API field. Missing non-lecture context is explicit, never guessed from dates.
  const fallback: FeedbackResponseActivity = response.formType === 'post_lecture'
    ? { kind: 'lecture', title: response.sessionTitle || 'Lecture details not recorded', date: response.sessionStartsAt, tutorName: response.tutorName }
    : response.formType === 'general'
      ? { kind: 'general', title: 'General feedback', date: null, tutorName: '' }
      : { kind: 'general', title: 'Activity details not recorded', date: null, tutorName: '' };
  const activity = response.activity || fallback;
  const dateLabel = { lecture: 'Lecture date', review: '', event: 'Event date', module: '', general: '' }[activity.kind];
  return <div className="break-words"><p className="font-semibold text-foreground-800">{activity.title}</p>
    {activity.relatedLearnerName && <p className="mt-1 text-[11px] text-foreground-500">Learner: {activity.relatedLearnerName}</p>}
    <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-foreground-500">
      {dateLabel && <span>{dateLabel}: <span>{activity.date ? new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', year: 'numeric', timeZone: 'Europe/London' }).format(new Date(activity.date)) : activity.dateText || 'Not recorded'}</span></span>}
      {activity.kind === 'lecture' && <span>Tutor: <span>{activity.tutorName || 'Not recorded'}</span></span>}
      {activity.kind === 'review' && <span>Coach: <span>{activity.coachName || 'Not recorded'}</span></span>}
    </div>
  </div>;
}


function AnalyticsKpis({ data, compact = false }: { data: FeedbackAnalyticsData; compact?: boolean }) {
  const cards = [
    ['Assigned', data.totalAssigned, 'ri-file-list-3-line', 'bg-violet-50 text-violet-700'],
    ['Not started', data.notStarted, 'ri-time-line', 'bg-slate-100 text-slate-600'],
    ['In progress', data.inProgress, 'ri-loader-4-line', 'bg-amber-50 text-amber-700'],
    ['Submitted', data.completed, 'ri-checkbox-circle-line', 'bg-emerald-50 text-emerald-700'],
    ['Completion rate', `${data.completionRate}%`, 'ri-percent-line', 'bg-blue-50 text-blue-700'],
  ] as const;
  return <section aria-label="Feedback completion metrics" className={compact ? 'rounded-xl border border-foreground-200/60 bg-background-50 p-5' : ''}>{compact && <h2 className="mb-4 font-heading text-sm font-semibold text-foreground-900">Completion analytics</h2>}<div className="grid grid-cols-2 gap-3 lg:grid-cols-5">{cards.map(([label, value, icon, tone]) => <div key={label} className={`rounded-xl border border-foreground-200/60 p-4 ${compact ? 'bg-white' : 'bg-white shadow-sm'}`}><div className={`flex h-9 w-9 items-center justify-center rounded-lg text-lg ${tone}`}><i className={icon} /></div><p className="mt-3 text-2xl font-bold text-foreground-900">{value}</p><p className="mt-0.5 text-xs font-semibold text-foreground-500">{label}</p></div>)}</div></section>;
}


function AssignmentDialog({ form, onClose, onAssigned }: { form: FeedbackForm; onClose: () => void; onAssigned: () => void }) {
  const [mode, setMode] = useState<'all_learners' | 'learner'>('learner'); const [learners, setLearners] = useState<FeedbackLearnerOption[]>([]); const [selected, setSelected] = useState<string[]>([]); const [search, setSearch] = useState('');
  useEffect(() => { const timer = setTimeout(() => feedbackApi.learners(search).then(x => setLearners(x.learners)), 200); return () => clearTimeout(timer); }, [search]);
  async function assign() { try { await feedbackApi.assign(form.id, mode, selected, form.dueDate); await Swal.fire({ toast: true, position: 'top-end', icon: 'success', title: 'Learners assigned', timer: 1500, showConfirmButton: false }); onAssigned(); } catch (error) { void Swal.fire({ icon: 'error', title: 'Could not assign form', text: error instanceof Error ? error.message : '' }); } }
  return <Modal title={`Assign ${form.title}`} onClose={onClose}><div className="space-y-4"><div className="flex gap-2"><button onClick={() => setMode('learner')} className={`${button} ${mode === 'learner' ? 'bg-primary-600 text-white' : 'bg-background-100'}`}>Specific Learners</button><button onClick={() => setMode('all_learners')} className={`${button} ${mode === 'all_learners' ? 'bg-primary-600 text-white' : 'bg-background-100'}`}>All Learners</button></div>{mode === 'learner' && <><input value={search} onChange={e => setSearch(e.target.value)} placeholder="Search learners…" className="w-full rounded-lg border px-3 py-2 text-xs" /><div className="max-h-64 space-y-1 overflow-y-auto">{learners.map(learner => <label key={learner.id} className="flex items-center gap-3 rounded-lg p-2 hover:bg-background-100"><input type="checkbox" checked={selected.includes(learner.id)} onChange={() => setSelected(current => current.includes(learner.id) ? current.filter(x => x !== learner.id) : [...current, learner.id])} /><span><span className="block text-xs font-semibold">{learner.name}</span><span className="text-[10px] text-foreground-400">{learner.programme || learner.email}</span></span></label>)}</div></>}<div className="flex justify-end gap-2"><button onClick={onClose} className={`${button} border`}>Cancel</button><button disabled={mode === 'learner' && !selected.length} onClick={() => void assign()} className={`${button} bg-primary-600 text-white disabled:opacity-40`}>Assign</button></div></div></Modal>;
}

function VersionsDialog({ form, onClose, onPreview }: { form: FeedbackForm; onClose: () => void; onPreview: (id: number) => void }) {
  const [versions, setVersions] = useState<FeedbackFormVersion[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setLoading(true); setError('');
    feedbackApi.versions(form.id).then(data => {
      if (active) setVersions(data.versions);
    }).catch(reason => {
      if (active) setError(reason instanceof Error ? reason.message : 'Could not load form versions.');
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [form.id]);
  return <Modal title={`Version history — ${form.title}`} onClose={onClose}>
    <p className="mb-4 text-xs text-foreground-500">Each lecture remains linked to the exact form version learners received. Historical versions are read-only.</p>
    {error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-700">{error}</div>}
    {loading ? <p className="py-10 text-center text-sm text-foreground-400"><LoadingSkeleton label="Loading versions…" variant="rows" /></p> : <div className="overflow-x-auto rounded-lg border"><table className="w-full min-w-[720px] text-left text-xs"><thead className="bg-background-100 text-foreground-500"><tr>{['Version', 'State', 'Status', 'Deliveries', 'Assigned', 'Responses', 'Updated', 'Action'].map(label => <th key={label} className="px-3 py-2.5 font-semibold">{label}</th>)}</tr></thead><tbody className="divide-y">{versions.map(version => <tr key={version.id}><td className="px-3 py-3 font-bold text-foreground-900">v{version.version}</td><td className="px-3 py-3"><span className={`rounded-full px-2 py-1 text-[10px] font-semibold ${version.isCurrent ? 'bg-primary-100 text-primary-700' : 'bg-background-200 text-foreground-600'}`}>{version.isCurrent ? 'Current' : 'Historical'}</span></td><td className="px-3 py-3"><Status status={version.status} /></td><td className="px-3 py-3">{version.deliveryCount}</td><td className="px-3 py-3">{version.assignedCount}</td><td className="px-3 py-3">{version.responseCount} / {version.startedCount || '—'}</td><td className="px-3 py-3 text-foreground-500">{formatDate(version.updatedAt)}</td><td className="px-3 py-3"><button type="button" onClick={() => onPreview(version.id)} className="font-semibold text-primary-600">Preview</button></td></tr>)}{!versions.length && !error && <tr><td colSpan={8} className="p-10 text-center text-foreground-400">No versions found.</td></tr>}</tbody></table></div>}
  </Modal>;
}

function RecipientsDialog({ form, onClose }: { form: FeedbackForm; onClose: () => void }) {
  const [recipients, setRecipients] = useState<FeedbackRecipient[]>([]);
  const [sources, setSources] = useState<FeedbackAssignmentSource[]>([]);
  const { params, change, privateFilters } = useFeedbackNavigation();
  const [defaultSource, setDefaultSource] = useState('');
  const isEmployer = form.formType === 'post_progress_review_employer';
  // A manager review normally has just one recipient. Search all reviews unless a specific one was requested.
  const selectedSource = params.get('source') ?? (isEmployer ? 'all' : null);
  const sourceKey = selectedSource === 'all' ? '' : selectedSource ?? defaultSource;
  const [total, setTotal] = useState(0);
  const page = positiveId(params.get('recipientPage')) ?? 1;
  const search = privateFilters.recipientSearch || '';
  const setSource = (source: string) => change({ source: source || 'all', recipientPage: null }, { replace: true });
  const setPage = (value: number) => change({ recipientPage: value, source: sourceKey || 'all' }, { replace: true });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const pageSize = 50;
  useEffect(() => {
    let active = true;
    setLoading(true); setError('');
    const timer = setTimeout(() => {
      feedbackApi.recipients(form.id, search, page, pageSize, selectedSource === 'all' ? '' : selectedSource ?? undefined).then(data => {
        if (!active) return;
        setRecipients(data.recipients); setSources(data.sources); setTotal(data.total);
        setDefaultSource(data.selectedSource || '');
      }).catch(reason => {
        if (active) setError(reason instanceof Error ? reason.message : isEmployer ? 'Could not load assigned employers.' : 'Could not load assigned learners.');
      }).finally(() => { if (active) setLoading(false); });
    }, search ? 250 : 0);
    return () => { active = false; clearTimeout(timer); };
  }, [form.id, isEmployer, page, search, selectedSource]);
  const pages = Math.max(Math.ceil(total / pageSize), 1);
  const pagination = total > pageSize && <div className={isEmployer ? 'flex flex-wrap items-center gap-3' : 'mt-4 flex items-center justify-between'}>
    <button type="button" disabled={page === 1} onClick={() => setPage(page - 1)} className={`${button} border disabled:opacity-40`}>Previous</button>
    <span className="text-xs text-foreground-500">Page {page} of {pages}</span>
    <button type="button" disabled={page >= pages} onClick={() => setPage(page + 1)} className={`${button} border disabled:opacity-40`}>Next</button>
  </div>;
  const back = <button type="button" onClick={onClose} className={`${button} primary-action bg-primary-600 text-white shadow-sm hover:bg-primary-700 disabled:opacity-50`}>Back</button>;
  if (isEmployer) return <Modal title={`Assigned employers — ${form.title}`} onClose={onClose} hideClose wide>
    <EmployerAssignments recipients={recipients} sources={sources} search={search} sourceKey={sourceKey}
      total={total} offset={(page - 1) * pageSize} loading={loading} error={error}
      onFilter={(recipientSearch, source) => change({ recipientPage: null, source: source || 'all' },
        { replace: true, privateFilters: { recipientSearch } })} />
    <div className="mt-4 flex flex-wrap items-center gap-3">
      {!loading && !error && pagination}
      <div className="ml-auto">{back}</div>
    </div>
  </Modal>;
  const isEvent = form.formType === 'post_event' || form.formType === 'attendee_feedback' || form.formType === 'event_rsvp';
  const isReview = form.formType === 'post_epa_review';
  const isLecture = form.formType === 'post_lecture';
  const contextHeading = isEvent ? 'Event' : isLecture ? 'Lecture' : isReview ? 'Review' : ['mid_module', 'end_module'].includes(form.formType) ? 'Module' : 'Assignment';
  const recipientHeading = isEvent ? 'Attendee' : 'Learner';
  const columns = [recipientHeading, 'Programme', 'Assigned From', contextHeading, 'Assigned', 'Response', 'Email status'];
  return <Modal title={`${isEvent ? 'Assigned attendees' : 'Assigned learners'} — ${form.title}`} onClose={onClose} hideClose wide>
    {sources.length > 0 && sources.some(source => source.type !== 'manual') && <div className="mb-3 rounded-xl border border-primary-100 bg-primary-50/40 p-3"><label htmlFor="feedback-source-filter" className="mb-1.5 block text-xs font-semibold text-foreground-700">{contextHeading}</label>{contextHeading === 'Lecture'
      ? <GroupedLectureFilter sources={sources.filter(source => source.type === 'lecture')} value={sourceKey} onChange={value => setSource(value)} />
      : <select id="feedback-source-filter" aria-label={`Filter by ${contextHeading.toLowerCase()}`} value={sourceKey} onChange={event => setSource(event.target.value)} className="w-full rounded-lg border border-foreground-200 bg-white px-3 py-2.5 text-xs text-foreground-800"><option value="">All {contextHeading.toLowerCase()}s ({sources.reduce((count, source) => count + source.assignedCount, 0)} assignments)</option>{sources.map(source => <option key={source.key} value={source.key}>{sourceOptionLabel(source)}</option>)}</select>}</div>}
    <div className="mb-3 flex flex-wrap items-center justify-between gap-3"><p className="text-xs text-foreground-500">{total} assignment{total === 1 ? '' : 's'}{sourceKey ? ` for this ${contextHeading.toLowerCase()}` : ''}. Each recipient keeps the source that assigned this form.</p><input aria-label="Search assigned learners" value={search} onChange={event => change({ recipientPage: null, source: sourceKey || 'all' }, { replace: true, privateFilters: { recipientSearch: event.target.value } })} placeholder={`Search name, email, programme or ${contextHeading.toLowerCase()}…`} className="min-w-64 rounded-lg border px-3 py-2 text-xs" /></div>
    {error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-700">{error}</div>}
    {loading ? <p className="py-10 text-center text-sm text-foreground-400"><LoadingSkeleton label="Loading assignments…" variant="rows" /></p> : (
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full min-w-[900px] text-left text-xs">
          <thead className="bg-background-100 text-foreground-500">
            <tr>{columns.map(label => <th key={label} scope="col" className="px-3 py-2.5 font-semibold">{label}</th>)}</tr>
          </thead>
          <tbody className="divide-y">
            {recipients.map(recipient => (
              <tr key={recipient.key}>
                <td className="px-3 py-3">
                  <span className="block font-semibold text-foreground-900">{recipient.learnerName}</span>
                  <span className="text-[10px] text-foreground-400">{recipient.email || `Learner ${recipient.learnerId}`}</span>
                  {recipient.recipientType === 'guest' && <span className="ml-2 rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-700">Guest</span>}
                </td>
                <td className="px-3 py-3">{recipient.programme || '—'}</td>
                <td className="px-3 py-3"><span className={`rounded-full px-2 py-1 text-[10px] font-semibold ${recipient.sourceType === 'lecture' ? 'bg-blue-100 text-blue-700' : recipient.sourceType === 'event' ? 'bg-emerald-100 text-emerald-700' : 'bg-purple-100 text-purple-700'}`}>{recipient.sourceLabel}</span></td>
                <td className="px-3 py-3">
                  <span className="block">{recipient.sourceTitle || '—'}</span>
                  {recipient.sourceSubtitle && <span className="text-[10px] text-foreground-400">{recipient.sourceSubtitle}{recipient.sourceType === 'lecture' ? ` · v${recipient.formVersion}` : ''}</span>}
                  {recipient.sourceStartsAt && <span className="block text-[10px] text-foreground-400">{formatSourceDate(recipient.sourceStartsAt)}</span>}
                </td>
                <td className="px-3 py-3 text-foreground-500">{formatDate(recipient.assignedAt)}</td>
                <td className="px-3 py-3"><Status status={recipient.responseStatus} /></td>
                <td className="px-3 py-3"><AssignmentEmailStatus email={recipient.assignmentEmail} /></td>
              </tr>
            ))}
            {!recipients.length && !error && <tr><td colSpan={columns.length} className="p-10 text-center text-foreground-400">No assigned recipients found.</td></tr>}
          </tbody>
        </table>
      </div>
    )}
    {pagination}
    <div className="sticky bottom-4 z-10 ml-auto mt-5 flex w-fit flex-wrap justify-end gap-3">{back}</div>
  </Modal>;
}

function GroupedLectureFilter({ sources, value, onChange }: { sources: FeedbackAssignmentSource[]; value: string; onChange: (value: string) => void }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const selected = sources.find(source => source.key === value);
  const totalAssignments = sources.reduce((count, source) => count + source.assignedCount, 0);
  const groups = useMemo(() => {
    const normalised = query.trim().toLowerCase();
    const grouped = new Map<string, { name: string; context: string; items: FeedbackAssignmentSource[] }>();
    for (const source of sources) {
      const key = lectureSourceGroupKey(source);
      const name = source.subtitle.trim() || 'Other lectures';
      const context = lectureSourceContext(source);
      const groupMatches = `${name} ${context}`.toLowerCase().includes(normalised);
      if (normalised && !groupMatches && !sourceOptionLabel(source).toLowerCase().includes(normalised)) continue;
      const group = grouped.get(key) || { name, context, items: [] };
      group.items.push(source);
      grouped.set(key, group);
    }
    return [...grouped.entries()].map(([key, group]) => ({
      key, ...group, items: group.items.sort((left, right) => (right.startsAt || '').localeCompare(left.startsAt || '')),
    })).sort((left, right) => left.name.localeCompare(right.name) || left.context.localeCompare(right.context));
  }, [query, sources]);

  useEffect(() => {
    if (!selected) return;
    const key = lectureSourceGroupKey(selected);
    setExpanded(current => current.has(key) ? current : new Set([...current, key]));
  }, [selected]);

  const choose = (nextValue: string) => {
    onChange(nextValue);
    setOpen(false);
    setQuery('');
  };
  const toggleGroup = (name: string) => setExpanded(current => {
    const next = new Set(current);
    if (next.has(name)) next.delete(name); else next.add(name);
    return next;
  });

  return <div className="relative">
    <button id="feedback-source-filter" type="button" role="combobox" aria-label="Filter by lecture" aria-controls="feedback-lecture-options" aria-expanded={open} onClick={() => setOpen(current => !current)} className="flex w-full items-center justify-between gap-3 rounded-lg border border-foreground-200 bg-white px-3 py-2.5 text-left text-xs text-foreground-800 shadow-sm">
      <span className="min-w-0"><span className="block truncate font-semibold">{selected ? selected.title : `All lectures (${totalAssignments} assignments)`}</span>{selected && <span className="mt-0.5 block truncate text-[10px] text-foreground-400">{selected.subtitle}{selected.startsAt ? ` · ${formatSourceDate(selected.startsAt)}` : ''} · {selected.assignedCount} assigned · {selected.responseCount} responses</span>}</span>
      <i className={`ri-arrow-down-s-line shrink-0 text-base text-foreground-400 transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden="true" />
    </button>
    {open && <div id="feedback-lecture-options" className="absolute inset-x-0 top-full z-30 mt-1 overflow-hidden rounded-xl border border-foreground-200 bg-white shadow-xl">
      <div className="border-b border-foreground-100 p-2"><div data-search-field className="flex items-center gap-2 rounded-lg border border-foreground-200 px-3 py-2"><i className="ri-search-line text-foreground-400" aria-hidden="true" /><input autoFocus type="search" aria-label="Search lectures" value={query} onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Escape') setOpen(false); }} placeholder="Search module, lecture or date" className="min-w-0 flex-1 bg-transparent text-xs outline-none" /></div></div>
      <div role="listbox" aria-label="Lectures grouped by module" className="max-h-80 overflow-y-auto p-2">
        <button type="button" role="option" aria-selected={!value} onClick={() => choose('')} className={`mb-1 flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-xs ${!value ? 'bg-primary-50 font-semibold text-primary-700' : 'text-foreground-700 hover:bg-background-100'}`}><span>All lectures</span><span className="text-[10px] text-foreground-400">{totalAssignments} assignments</span></button>
        {groups.map(group => {
          const isExpanded = Boolean(query) || expanded.has(group.key);
          const assigned = group.items.reduce((count, item) => count + item.assignedCount, 0);
          return <div key={group.key} className="border-t border-foreground-100 pt-1 first:border-0">
            <button type="button" aria-expanded={isExpanded} onClick={() => toggleGroup(group.key)} className="flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left hover:bg-background-100"><span className="min-w-0"><span className="block truncate text-xs font-bold text-foreground-800">{group.name}</span>{group.context && <span className="mt-0.5 block truncate text-[10px] text-foreground-400">{group.context}</span>}</span><span className="flex shrink-0 items-center gap-2 text-[10px] text-foreground-400">{group.items.length} session{group.items.length === 1 ? '' : 's'} · {assigned} assigned<i className={`ri-arrow-down-s-line text-sm transition-transform ${isExpanded ? 'rotate-180' : ''}`} aria-hidden="true" /></span></button>
            {isExpanded && <div role="group" aria-label={`${group.name}${group.context ? ` — ${group.context}` : ''} lectures`} className="mb-1 ml-3 border-l-2 border-primary-100 pl-2">{group.items.map(source => <button key={source.key} type="button" role="option" aria-selected={source.key === value} onClick={() => choose(source.key)} className={`mb-1 w-full rounded-lg px-3 py-2 text-left ${source.key === value ? 'bg-primary-50 text-primary-700' : 'text-foreground-700 hover:bg-background-100'}`}><span className="block truncate text-xs font-semibold">{source.title}</span><span className="mt-0.5 block text-[10px] text-foreground-400">{source.startsAt ? formatSourceDate(source.startsAt) : 'Date not recorded'} · {source.assignedCount} assigned · {source.responseCount} responses</span></button>)}</div>}
          </div>;
        })}
        {!groups.length && <p role="status" className="px-3 py-8 text-center text-xs text-foreground-400">No lectures match your search.</p>}
      </div>
    </div>}
  </div>;
}

function lectureSourceGroupKey(source: FeedbackAssignmentSource) {
  return source.moduleCatalogueId && source.groupId
    ? `${source.moduleCatalogueId}::${source.groupId}`
    : source.moduleCatalogueId || source.groupId || source.subtitle.trim() || source.key;
}

function lectureSourceContext(source: FeedbackAssignmentSource) {
  return [source.programmeName, source.cohortName, source.groupName].filter(Boolean).join(' · ');
}

function PublicResponseDetails({ response }: { response: FeedbackQrResponseDetail }) {
  return <>
    <div className="mb-4 grid gap-3 rounded-lg bg-background-100 p-3 text-xs sm:grid-cols-3">
      <div>
        {response.respondentName && <><span className="text-foreground-400">Name matched by email</span><p className="mb-1 font-semibold">{response.respondentName}</p></>}
        <span className="text-foreground-400">Email entered</span><p className="break-all font-semibold">{response.email}</p>
      </div>
      <div><span className="text-foreground-400">Form</span><p className="font-semibold">{response.title}</p></div>
      <div><span className="text-foreground-400">Submitted</span><p className="font-semibold">{formatDate(response.submittedAt)}</p></div>
    </div>
    <FormRenderer sections={response.layout.sections} answers={response.answers} readOnly />
  </>;
}

function ResponseDetails({ response, onClose }: { response: FeedbackResponse; onClose: () => void }) {
  const [downloading, setDownloading] = useState(false);
  const [emailOpen, setEmailOpen] = useState(false);
  const [emailMounted, setEmailMounted] = useState(false);
  const [emailDirty, setEmailDirty] = useState(false);
  const [emailSending, setEmailSending] = useState(false);
  const emailPanel = useRef<HTMLDivElement>(null);
  const emailToggle = useRef<HTMLButtonElement>(null);
  const emailPanelId = `feedback-response-email-${response.id}`;
  useEffect(() => {
    if (emailOpen) {
      emailPanel.current?.scrollIntoView?.({ block: 'start', behavior: 'smooth' });
      emailPanel.current?.querySelector<HTMLButtonElement>('button')?.focus();
    }
  }, [emailOpen]);
  const closeEmail = () => {
    if (emailSending) return;
    setEmailOpen(false);
    emailToggle.current?.focus();
  };
  const close = () => {
    if (emailSending) return;
    onClose();
  };
  const download = async () => {
    setDownloading(true);
    try {
      const { downloadFeedbackResponsePdf } = await import('@/features/feedback/feedbackResponsePdf');
      await downloadFeedbackResponsePdf(response);
    } catch {
      await Swal.fire('Download failed', 'The feedback response PDF could not be prepared. Please try again.', 'error');
    } finally {
      setDownloading(false);
    }
  };
  return <>
    {(emailDirty || emailSending) && <FeedbackLeaveGuard busy={emailSending} message="Discard your unsent email message?" />}
    <div className="mb-4 grid gap-3 rounded-lg bg-background-100 p-3 text-xs [overflow-wrap:anywhere] sm:grid-cols-3">
      <div><span className="text-foreground-400">{feedbackRespondentLabel(response)}</span><p className="font-semibold">{response.learnerName}</p></div>
      <div><span className="text-foreground-400">Form</span><p className="font-semibold">{response.formTitle}</p></div>
      <div><span className="text-foreground-400">Submitted</span><p className="font-semibold">{formatDate(response.submittedAt)}</p></div>
    </div>
    {response.formType === 'post_lecture' && <div className="mb-4 grid gap-3 rounded-lg bg-background-100 p-3 text-xs [overflow-wrap:anywhere] sm:grid-cols-3">
      <div><span className="text-foreground-400">Lecture</span><p className="font-semibold">{response.sessionTitle || 'Lecture'}</p></div>
      <div><span className="text-foreground-400">Lecture date</span><p className="font-semibold">{formatDate(response.sessionStartsAt)}</p></div>
      <div><span className="text-foreground-400">Tutor</span><p className="font-semibold">{response.tutorName || 'Not recorded'}</p></div>
    </div>}
    <div id={emailPanelId} ref={emailPanel} hidden={!emailOpen}>
      {emailMounted && <ResponseEmailPanel response={response} onDirtyChange={setEmailDirty} onSendingChange={setEmailSending} onClose={closeEmail} />}
    </div>
    <FormRenderer sections={response.sections || []} answers={Object.fromEntries((response.sections || []).flatMap(s => s.questions.map(q => [String(q.id), q.answer ?? null])))} readOnly />
    <div className="sticky bottom-4 z-10 ml-auto mt-5 flex w-fit flex-wrap justify-end gap-3">
      <button ref={emailToggle} type="button" disabled={emailSending} aria-expanded={emailOpen} aria-controls={emailPanelId} onClick={() => {
        if (emailOpen) closeEmail();
        else { setEmailMounted(true); setEmailOpen(true); }
      }} className={`${button} primary-action bg-primary-600 text-white shadow-sm hover:bg-primary-700 disabled:opacity-50`}>{emailOpen ? 'Close email' : 'Email respondent'}</button>
      <button type="button" disabled={downloading} onClick={() => void download()} className={`${button} inline-flex items-center gap-1.5 bg-primary-600 text-white shadow-sm hover:bg-primary-700 disabled:opacity-50`}><i className="ri-download-2-line" aria-hidden="true" />{downloading ? 'Preparing PDF...' : 'Export PDF'}</button>
      <button type="button" disabled={emailSending} onClick={close} className={`${button} primary-action bg-primary-600 text-white shadow-sm hover:bg-primary-700 disabled:opacity-50`}>Back</button>
    </div>
  </>;
}
function Modal({ title, onClose, hideClose = false, wide = false, children }: { title: string; onClose: () => void; hideClose?: boolean; wide?: boolean; children: React.ReactNode }) { return <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true"><div className={`max-h-[90vh] w-full ${wide ? 'max-w-5xl' : 'max-w-3xl'} overflow-y-auto rounded-2xl bg-white p-5 shadow-xl`}><div className="mb-4 flex items-center justify-between gap-3"><h2 className="font-heading text-lg font-bold">{title}</h2>{!hideClose && <button onClick={onClose} aria-label="Close" className="text-xl text-foreground-400">×</button>}</div>{children}</div></div>; }
function Status({ status }: { status: string }) { const styles = status === 'published' || status === 'completed' ? 'bg-emerald-100 text-emerald-700' : status === 'draft' || status === 'in_progress' ? 'bg-amber-100 text-amber-700' : 'bg-background-200 text-foreground-600'; return <span className={`rounded-full px-2 py-1 text-[10px] font-semibold ${styles}`}>{status.replace('_', ' ').replace(/\b\w/g, x => x.toUpperCase())}</span>; }
function formatDate(value: string | null) { return value ? new Date(value).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' }) : '—'; }
function formatDateTime(value: string) { return new Date(value).toLocaleString('en-GB', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }); }
function sourceOptionLabel(source: FeedbackAssignmentSource) {
  const name = [source.subtitle, source.title].filter(Boolean).join(' — ') || source.label;
  const date = source.startsAt ? ` — ${formatSourceDate(source.startsAt)}` : '';
  return `${name}${date} (${source.assignedCount} assigned, ${source.responseCount} responses)`;
}
function formatSourceDate(value: string) { return value.includes('T') ? formatDateTime(value) : formatDate(value); }
