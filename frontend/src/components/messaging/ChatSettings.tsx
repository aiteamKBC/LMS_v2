import { useEffect, useRef, useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import { fetchBlocks, type ChatDirectory } from '@/api/messaging';
import { useChatSettings } from '@/hooks/useMessaging';
import { useToast } from '@/hooks/useToast';
import { allowNotifications, playSound } from '@/lib/chatAlerts';
import { changeChatSettings, TEXT_SIZES, WALLPAPERS } from '@/lib/chatSettings';
import { changePhoto, unblock } from '@/lib/messagingStore';
import { Avatar } from './Avatar';
import styles from './Chat.module.css';

const reason = (failure: unknown) => (failure instanceof Error ? failure.message : 'Please try again.');
const heading = 'mb-2 text-xs font-bold uppercase tracking-wide text-foreground-500';
const titled = (value: string) => value[0].toUpperCase() + value.slice(1);

function Switch({ label, detail, on, disabled, onChange }: { label: string; detail: string; on: boolean; disabled?: boolean; onChange: () => void }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={onChange} className={styles.setting}>
    <span className="min-w-0 flex-1"><span className="block text-sm font-medium text-foreground-900">{label}</span><span className="block text-xs text-foreground-500">{detail}</span></span>
    <span aria-hidden="true" className={styles.switch} /></button>;
}

const pill = 'min-h-9 rounded-full border border-[var(--kbc-border)] px-3 text-xs font-semibold text-foreground-700 hover:bg-primary-50 disabled:opacity-60';

function OwnPhoto({ me, learner }: { me: ChatDirectory['me']; learner: boolean }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const change = async (file: File | null) => {
    setBusy(true);
    try {
      await changePhoto(file);
    } catch (failure) {
      toast.error(file ? 'Photo not saved' : 'Photo not removed', reason(failure));
    } finally {
      setBusy(false);
    }
  };
  return <section aria-label="Your photo">
    <h3 className={heading}>Your photo</h3>
    <div className="flex items-center gap-3">
      <Avatar name={me.name} photo={me.photo} />
      <input ref={picker} type="file" hidden accept="image/jpeg,image/png,image/webp" aria-label="Choose your photo"
        onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; if (file) void change(file); }} />
      <button type="button" disabled={busy} onClick={() => picker.current?.click()} className={pill}>{busy ? 'Saving…' : me.photo ? 'Change photo' : 'Add photo'}</button>
      {me.photo && <button type="button" disabled={busy} onClick={() => void change(null)} className={pill}>Remove</button>}
    </div>
    <p className="mt-2 text-xs text-foreground-500">{learner ? 'Your group and your coach will see it in chat. It is separate from the photo on your LMS profile.' : 'Your learners and groups will see it in chat.'}</p>
  </section>;
}

/** Learners only. */
function BlockedLearners() {
  const toast = useToast();
  const [people, setPeople] = useState<{ id: string; name: string }[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let current = true;
    setError(null);
    fetchBlocks().then(found => { if (current) setPeople(found); }, failure => { if (current) setError(reason(failure)); });
    return () => { current = false; };
  }, [attempt]);

  const remove = async (id: string) => {
    setBusy(true);
    try {
      await unblock(id);
      setPeople(current => current?.filter(person => person.id !== id) ?? null);
    } catch (failure) {
      toast.error('Not unblocked', reason(failure));
    } finally {
      setBusy(false);
    }
  };

  return <section aria-label="Blocked classmates">
    <h3 className={heading}>Blocked classmates</h3>
    {error ? <p role="alert" className="text-xs text-foreground-700">The list could not be loaded. {error}{' '}
      <button type="button" onClick={() => setAttempt(attempt + 1)} className="font-semibold text-primary-700 underline">Try again</button></p>
      : !people ? <p role="status" className="text-xs text-foreground-500">Loading…</p>
        : !people.length ? <p className="text-xs text-foreground-500">You have not blocked anyone. To block a classmate, open your private chat with them.</p>
          : <ul className="space-y-1">{people.map(person => <li key={person.id} className="flex items-center gap-3">
            <Avatar name={person.name} small />
            <span dir="auto" className="min-w-0 flex-1 truncate text-sm text-foreground-900">{person.name}</span>
            <button type="button" disabled={busy} onClick={() => void remove(person.id)} aria-label={`Unblock ${person.name}`}
              className={pill}>Unblock</button>
          </li>)}</ul>}
  </section>;
}

/** In place of the list of conversations. */
export function ChatSettings({ me, canBlock, onClose }: { me: ChatDirectory['me']; canBlock: boolean; onClose: () => void }) {
  const settings = useChatSettings();
  const toast = useToast();
  const [asking, setAsking] = useState(false);
  const allowed = settings.desktop && typeof Notification !== 'undefined' && Notification.permission === 'granted';

  const switchDesktop = async () => {
    if (allowed) { changeChatSettings({ desktop: false }); return; }
    setAsking(true);
    const problem = await allowNotifications().catch(reason);
    setAsking(false);
    changeChatSettings({ desktop: !problem });
    if (problem) toast.error('Notifications are off', problem);
  };

  return <section aria-label="Chat settings" className="flex min-h-0 flex-1 flex-col">
    <div className="flex items-center gap-2 p-3">
      <button type="button" autoFocus onClick={onClose} aria-label="Back to conversations" title="Back" className={`${styles.round} text-primary-700 hover:bg-primary-50`}><ArrowLeft size={18} aria-hidden="true" /></button>
      <h2 className="font-semibold text-foreground-900">Chat settings</h2>
    </div>
    <div className="min-h-0 flex-1 space-y-6 overflow-y-auto px-4 pb-4">
      <OwnPhoto me={me} learner={canBlock} />
      <section aria-label="Notifications">
        <h3 className={heading}>Notifications</h3>
        <Switch label="Sound" detail="Play a sound for a new message" on={settings.sound}
          onChange={() => { changeChatSettings({ sound: !settings.sound }); if (!settings.sound) void playSound(); }} />
        <Switch label="Browser notifications" detail="When you are in another tab or program. The message itself is not shown." on={allowed} disabled={asking} onChange={() => void switchDesktop()} />
        <p className="mt-1 text-xs text-foreground-500">Keep the LMS open in a tab. To silence one conversation, open it and choose Mute from its menu.</p>
      </section>
      <section aria-label="Appearance">
        <h3 className={heading}>Appearance</h3>
        <div role="group" aria-label="Background" className="mb-3 flex flex-wrap gap-2">
          {WALLPAPERS.map(value => <button key={value} type="button" aria-pressed={settings.wallpaper === value} aria-label={titled(value)} title={titled(value)} data-wallpaper={value}
            onClick={() => changeChatSettings({ wallpaper: value })} className={styles.swatch} />)}
        </div>
        <div role="group" aria-label="Text size" className="flex gap-1.5">
          {TEXT_SIZES.map(value => <button key={value} type="button" aria-pressed={settings.textSize === value} onClick={() => changeChatSettings({ textSize: value })}
            className={`${styles.chip} text-foreground-700`}>{titled(value)}</button>)}
        </div>
        <p className="mt-2 text-xs text-foreground-500">Sound, notifications and appearance are saved on this device.</p>
      </section>
      {canBlock && <BlockedLearners />}
    </div>
  </section>;
}
