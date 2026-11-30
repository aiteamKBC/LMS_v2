import { useEffect, useState } from 'react';
import { feedbackApi, type AttendeeEmailContext, type AttendeeEmailCopy } from '@/api/feedback';
import { EmailCopyField } from './EmailCopyField';
import { emailCopyProblem } from './emailCopyVariables';

export function AttendeeEmailEditor({ formId, disabled, onReadyChange, onDirtyChange, onBusyChange }: {
  formId: number; disabled: boolean; onReadyChange: (ready: boolean) => void;
  onDirtyChange: (dirty: boolean) => void; onBusyChange: (busy: boolean) => void;
}) {
  const [context, setContext] = useState<AttendeeEmailContext | null>(null);
  const [copy, setCopy] = useState<AttendeeEmailCopy>({ subject: '', body: '' });
  const [preview, setPreview] = useState<{ subject: string; html: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [reload, setReload] = useState(0);
  const [templateKey, setTemplateKey] = useState('');
  const dirty = Boolean(context && (copy.subject !== context.setting.subject || copy.body !== context.setting.body));
  const valid = Boolean(copy.subject.trim() && copy.body.trim() && copy.subject.length <= 255 && copy.body.length <= 10000
    && !emailCopyProblem(copy.subject) && !emailCopyProblem(copy.body));
  const field = 'mt-1 w-full rounded-lg border border-foreground-200 bg-white px-3 py-2 text-sm disabled:opacity-50';

  useEffect(() => {
    let active = true;
    setError(''); setContext(null); setPreview(null); onReadyChange(false);
    feedbackApi.attendeeEmail(formId).then(result => {
      if (active) { setContext(result); setCopy(result.setting); setTemplateKey(result.templates.find(template => template.subject === result.setting.subject && template.body === result.setting.body)?.key ?? ''); }
    }).catch(reason => { if (active) setError(reason instanceof Error ? reason.message : 'Could not load invitation settings.'); });
    return () => { active = false; };
  }, [formId, reload, onReadyChange]);

  useEffect(() => { onReadyChange(Boolean(context && valid && !dirty && !busy)); }, [context, valid, dirty, busy, onReadyChange]);
  useEffect(() => { onDirtyChange(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => { onBusyChange(busy); }, [busy, onBusyChange]);

  function update(next: AttendeeEmailCopy) { setCopy(next); setTemplateKey(''); setPreview(null); setNotice(''); setError(''); }

  async function previewEmail() {
    if (!valid) return;
    setBusy(true); setError(''); setNotice('');
    try { setPreview(await feedbackApi.previewAttendeeEmail(formId, copy)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not preview the email.'); }
    finally { setBusy(false); }
  }

  async function save() {
    if (!valid) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await feedbackApi.saveAttendeeEmail(formId, copy);
      setCopy(result.setting); setContext(current => current ? { ...current, setting: result.setting } : current);
      setNotice('Email saved for this form. Sending and retries will use this message.');
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not save the email.'); }
    finally { setBusy(false); }
  }

  return <section aria-label="Invitation email settings" className="rounded-xl border border-primary-200 bg-primary-50/40 p-4">
    <h3 className="text-sm font-semibold text-primary-900">Invitation email</h3>
    <p className="mt-1 text-xs text-foreground-600">Customise the invitation saved for this form. The logo, feedback button and private 30-day link are included automatically.</p>
    {!context && !error && <p role="status" className="mt-3 text-sm">Loading email settings…</p>}
    {error && <p role="alert" className="mt-3 text-sm text-red-700">{error}{!context && <button type="button" className="ml-2 underline" onClick={() => setReload(value => value + 1)}>Reload email settings</button>}</p>}
    {context && <>
      <dl className="my-3 space-y-1 break-words text-xs"><div><dt className="inline font-semibold">From: </dt><dd className="inline">{context.sender || 'Configured sender unavailable'}</dd></div><div><dt className="inline font-semibold">To: </dt><dd className="inline">Guests in this form's attendee list</dd></div><div><dt className="inline font-semibold">Reply to: </dt><dd className="inline">{context.replyTo || 'Configured sender'}</dd></div></dl>
      <fieldset disabled={disabled || busy} className="space-y-3">
        <label className="block text-xs font-semibold">Message template<select className={field} value={templateKey} onChange={event => {
          const template = context.templates.find(item => item.key === event.target.value);
          if (template) update({ subject: template.subject, body: template.body });
          setTemplateKey(event.target.value);
        }}><option value="">Write your own message</option>{context.templates.map(template => <option key={template.key} value={template.key}>{template.name}</option>)}</select></label>
        <EmailCopyField label="Subject" value={copy.subject} maxLength={255} disabled={disabled || busy} onChange={subject => update({ ...copy, subject })} />
        <EmailCopyField label="Message" value={copy.body} maxLength={10000} multiline disabled={disabled || busy} onChange={body => update({ ...copy, body })} />
        <p className="text-xs text-foreground-500">Use the insert buttons to personalise your message. Preview uses an example attendee.</p>
        <div className="flex flex-wrap gap-2"><button type="button" disabled={!valid} onClick={() => void previewEmail()} className="rounded-lg bg-primary-600 px-3 py-2 text-xs font-semibold text-white disabled:opacity-40">Preview email</button>{dirty && <button type="button" onClick={() => { update(context.setting); }} className="rounded-lg border bg-white px-3 py-2 text-xs font-semibold">Discard email changes</button>}</div>
      </fieldset>
      {dirty && <p role="status" className="mt-3 text-xs text-amber-800">Unsaved email changes. Preview and save, or discard them before distributing feedback.</p>}
      {preview && <section aria-label="Invitation email preview" className="mt-4 space-y-3 rounded-lg border bg-white p-3">
        <p className="break-words text-sm font-semibold">Subject: {preview.subject}</p>
        <iframe title="Invitation email preview" sandbox="allow-popups allow-popups-to-escape-sandbox" srcDoc={preview.html} className="h-[660px] w-full rounded-lg border" />
        <p className="text-xs text-foreground-500">Preview only. The feedback button opens a read-only form preview in a new tab. No email is sent and no response is recorded.</p>
        <button type="button" disabled={disabled || busy || !dirty} onClick={() => void save()} className="rounded-lg bg-primary-600 px-3 py-2 text-xs font-semibold text-white disabled:opacity-40">{busy ? 'Saving…' : 'Save email for this form'}</button>
      </section>}
      {notice && <p role="status" className="mt-3 text-sm text-emerald-800">{notice}</p>}
    </>}
  </section>;
}
