import { useState, type FormEvent } from 'react';
import { Navigate, useParams } from 'react-router-dom';
import type { FeedbackAnswerValue, FeedbackFormType, FeedbackQrLayout } from '@/api/feedback';
import { qrFeedbackApi } from '@/api/qrFeedback';
import { FeedbackEmailForm, FeedbackEntryCard } from '@/features/feedback/FeedbackEntryCard';
import { FeedbackFormExperience } from '@/features/feedback/FormRenderer';
import { FEEDBACK_TYPE_LABELS } from '@/features/feedback/feedbackDashboardData';
import { missingRequiredQuestionIds } from '@/features/feedback/formPresentation';
import { useAuth } from '@/hooks/useAuth';
import { assignedFeedbackRole, assignedFeedbackType } from '@/lib/assignedFeedback';

export default function AssignedFeedbackEntryPage() {
  const { formType: routeType } = useParams();
  const formType = assignedFeedbackType(routeType);
  if (!formType) return <FeedbackEntryCard title="Feedback">
    <p className="mt-4 text-sm text-foreground-600">This feedback link is unavailable.</p>
  </FeedbackEntryCard>;
  if (formType === 'post_lecture') return <Navigate to="/lecture-feedback" replace />;
  return <PublicQrFeedback key={formType} formType={formType} />;
}

function PublicQrFeedback({ formType }: { formType: FeedbackFormType }) {
  const [email, setEmail] = useState('');
  const [opening, setOpening] = useState(false);
  const [form, setForm] = useState<{ layout: FeedbackQrLayout; token: string; email: string } | null>(null);
  const [submitted, setSubmitted] = useState(false);
  const [error, setError] = useState('');
  const title = FEEDBACK_TYPE_LABELS[formType];

  async function open(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (opening) return;
    const address = email.trim();
    if (!address) return;
    setOpening(true);
    setError('');
    try {
      const { form: layout, token } = await qrFeedbackApi.open(formType, address);
      setForm({ layout, token, email: address });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not open this feedback.');
    } finally {
      setOpening(false);
    }
  }

  if (submitted) return <FeedbackEntryCard title={title}>
    <p role="status" className="mt-4 text-sm text-foreground-700">Thank you. Your feedback has been submitted.</p>
  </FeedbackEntryCard>;

  if (form) return <QrResponseForm formType={formType} {...form} onSubmitted={() => { setForm(null); setEmail(''); setSubmitted(true); }}
    onReset={() => { setEmail(''); setForm(null); }} />;

  return <FeedbackEntryCard title={title}>
    <p className="mt-4 text-sm leading-relaxed text-foreground-600">Enter your email to open the feedback form.</p>
    <FeedbackEmailForm email={email} label="Email address" onEmailChange={setEmail} onSubmit={event => void open(event)} busy={opening} />
    {error && <p role="alert" className="mt-4 text-sm text-red-700">{error}</p>}
  </FeedbackEntryCard>;
}

function QrResponseForm({ formType, layout, email, token, onSubmitted, onReset }: {
  formType: FeedbackFormType; layout: FeedbackQrLayout; email: string; token: string; onSubmitted: () => void; onReset: () => void;
}) {
  const { auth: { account } } = useAuth();
  const [answers, setAnswers] = useState<Record<string, FeedbackAnswerValue>>({});
  const [step, setStep] = useState(0);
  const [invalid, setInvalid] = useState<Set<number>>(new Set());
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const { sections } = layout;
  const role = assignedFeedbackRole(formType);
  const ownName = account?.role === role && account.subjectType === role && account.email.trim().toLowerCase() === email.toLowerCase()
    ? account.displayName?.trim() : undefined;

  async function submit() {
    if (submitting) return;
    for (const [index, section] of sections.entries()) {
      const missing = missingRequiredQuestionIds(section, answers);
      if (missing.size) {
        setStep(index);
        setInvalid(missing);
        return;
      }
    }
    setSubmitting(true);
    setError('');
    try {
      await qrFeedbackApi.submit(formType, email, token, answers);
      onSubmitted();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not submit your feedback.');
      setSubmitting(false);
    }
  }

  return <main className="min-h-screen bg-background-100 px-4 py-8">
    <section className="mx-auto max-w-4xl rounded-2xl border border-foreground-200/60 bg-white p-5 shadow-sm sm:p-8" aria-busy={submitting}>
      <div className="mb-5 rounded-xl bg-primary-50 p-4 text-sm text-foreground-800">
        {ownName && <p className="mb-1 font-semibold">Welcome, {ownName}.</p>}
        <p className="break-all">Email: <span className="font-semibold">{email}</span></p>
        <button type="button" onClick={onReset} disabled={submitting} className="mt-2 text-xs font-semibold text-primary-700 underline disabled:opacity-50">
          Use a different email
        </button>
      </div>
      <FeedbackFormExperience {...layout} answers={answers} activeSection={step} invalidQuestionIds={invalid}
        onChange={(id, value) => {
          setAnswers(current => ({ ...current, [id]: value }));
          setInvalid(current => { const next = new Set(current); next.delete(id); return next; });
        }}
        onBack={() => { setStep(step - 1); setInvalid(new Set()); }}
        onNext={() => {
          const missing = missingRequiredQuestionIds(sections[step], answers);
          setInvalid(missing);
          if (!missing.size) setStep(step + 1);
        }}
        onSubmit={() => void submit()} submitting={submitting} />
      {error && <p role="alert" className="mt-4 text-sm text-red-700">{error}</p>}
    </section>
  </main>;
}
