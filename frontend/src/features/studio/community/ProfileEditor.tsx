import { useEffect, useState } from 'react';
import { Camera, Users } from 'lucide-react';
import { communityRequest, type CommunityBootstrap, type CommunityProfile } from './api';

export const actionClass = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-[#145849] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[#104738] disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#145849]';
export const secondaryClass = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-[#d4e2d9] bg-white px-4 py-2 text-sm font-semibold text-[#145849] hover:bg-[#E9F3ED] disabled:opacity-50';
export function Avatar({ profile, large = false }: { profile: CommunityProfile; large?: boolean }) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [profile.photoUrl]);
  const size = large ? 'h-24 w-24 text-2xl' : 'h-10 w-10 text-sm';
  return profile.photoUrl && !failed
    ? <img src={profile.photoUrl} alt="" onError={() => setFailed(true)} className={`${size} shrink-0 rounded-full object-cover`} />
    : <span aria-hidden="true" className={`${size} flex shrink-0 items-center justify-center rounded-full bg-[#dcece2] font-semibold text-[#145849]`}>{profile.displayName.slice(0, 2).toUpperCase()}</span>;
}
export function ProfileEditor({ data, onboarding = false, onSaved }: { data: CommunityBootstrap; onboarding?: boolean; onSaved: () => Promise<void> }) {
  const [name, setName] = useState(data.profile.displayName);
  const [photo, setPhoto] = useState<File>();
  const [preview, setPreview] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!photo) { setPreview(undefined); return; }
    const url = URL.createObjectURL(photo); setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [photo]);
  async function save() {
    setBusy(true); setError('');
    try {
      if (photo) await communityRequest(`photos/${data.profile.id}/`, { photo, csrf: data.csrfToken });
      await communityRequest(onboarding ? 'join/' : 'profile/', { data: { displayName: name }, csrf: data.csrfToken });
      await onSaved();
    } catch (e) { setError(e instanceof Error ? e.message : 'Your profile could not be saved.'); }
    finally { setBusy(false); }
  }
  return <section className="mx-auto max-w-3xl overflow-hidden rounded-3xl border border-[#d4e2d9] bg-white shadow-sm">
    <div className="bg-[#E9F3ED] p-6 sm:p-9"><Users className="mb-4 text-[#145849]" size={30} /><p className="text-xs font-semibold uppercase tracking-[.16em] text-[#426453]">Your learning community</p><h1 className="mt-2 text-3xl font-semibold text-[#253b32]">{onboarding ? 'Better learning, together.' : 'Your community profile'}</h1><p className="mt-3 max-w-xl text-[#53685c]">{onboarding ? 'Meet the people on your journey. Share ideas, ask questions and support each other in your own group.' : 'Choose how you appear to your group. Your email and phone number stay private.'}</p></div>
    <form className="space-y-6 p-6 sm:p-9" onSubmit={e => { e.preventDefault(); void save(); }}>
      <div className="flex flex-wrap items-center gap-5"><Avatar large profile={{ ...data.profile, displayName: name || 'You', photoUrl: preview || data.profile.photoUrl }} /><div><p className="font-semibold">Profile preview</p><label className={`${secondaryClass} mt-2 cursor-pointer`}><Camera size={16} />Choose photo<input aria-label="Profile picture" type="file" accept="image/jpeg,image/png,image/webp" className="sr-only" onChange={e => { setPhoto(e.target.files?.[0]); }} /></label><p className="mt-2 text-xs text-[#53685c]">Optional · JPG, PNG or WebP · up to 5 MB</p></div></div>
      <label className="block text-sm font-semibold">Community display name<input required maxLength={80} value={name} onChange={e => setName(e.target.value)} className="mt-2 block min-h-12 w-full rounded-xl border border-[#ccdcd1] bg-white px-4 font-normal" /></label>
      <dl className="grid gap-4 rounded-2xl bg-[#f4f8f5] p-5 sm:grid-cols-3">{[['Programme', data.community.programme], ['Cohort', data.community.cohort], ['Your group', data.community.group]].map(([label, value]) => <div key={label}><dt className="text-xs text-[#53685c]">{label}</dt><dd className="mt-1 break-words text-sm font-semibold">{value}</dd></div>)}</dl>
      <p className="text-sm text-[#53685c]">Be respectful. Share learning ideas, and keep personal or confidential information out of messages. Your photo also updates your learner profile.</p>
      {error && <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      <button disabled={busy || !name.trim()} className={actionClass}>{busy ? 'Saving…' : onboarding ? 'Join my group community' : 'Save profile'}</button>
    </form>
  </section>;
}
