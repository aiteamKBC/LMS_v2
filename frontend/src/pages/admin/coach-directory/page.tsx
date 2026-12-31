import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { useEffect, useRef, useState, type ComponentProps, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, ArrowDownAZ, CalendarDays, Check, Copy, Info, LayoutGrid, Link2, List, MoreVertical, Pencil, Plus, Search, Trash2, Users } from 'lucide-react';
import { FloatingMenu } from '@/components/ui/FloatingMenu';
import baseStyles from './directory.module.css';
import enrolmentStyles from '@/pages/users/presentation/CoachDirectory.module.css';
import motion from '@/pages/users/presentation/EnrolmentMotion.module.css';
import { EnrolmentPage } from '@/pages/users/presentation/EnrolmentPage';
import { EnrolmentDrawer } from '@/pages/users/presentation/EnrolmentDrawer';
import { AdminPage } from '../_shared/AdminPage';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { AdminBackgroundFluid } from '@/pages/workspace/admin/AdminBackgroundFluid';
import { useAuth } from '@/hooks/useAuth';
import { roleNavMap } from '@/mocks/navigation';
import deliveryStyles from '@/pages/curriculum/hubs/DeliveryWorkspace.module.css';
import { EnrolmentCoachCard } from './EnrolmentCoachCard';
import { bookingTypes, coachPagePath, deleteCoach, emptyLinks, listCoaches, saveCoach, type BookingLinks, type DirectoryCoach } from '@/api/coachBookingDirectory';

function CoachEditorFrame({ enrolment, onClose, returnFocusTo, children }: { enrolment: boolean; onClose: () => void; returnFocusTo: HTMLElement | null; children: ReactNode }) {
  return enrolment ? <EnrolmentDrawer onClose={onClose} returnFocusTo={returnFocusTo}>{children}</EnrolmentDrawer> : children;
}

function CurriculumDirectoryPage({ workspaceRole = 'curriculum', title, subtitle, heroTitle, heroBlurb, stats, actions, children }: ComponentProps<typeof AdminPage>) {
  const { auth } = useAuth();
  const role = workspaceRole === 'admin' ? 'admin' : 'curriculum';
  const nav = roleNavMap[role];
  return <WorkspaceShell role={role} roleLabel={nav.label} navItems={nav.items} workspaceLabel={nav.workspaceLabel}
    pageTitle={title} pageSubtitle={subtitle} userName={auth.account?.displayName || auth.user?.fullName || 'Platform Admin'} userRole={role === 'admin' ? 'Super Administrator' : nav.label}>
    <AdminBackgroundFluid enabled={role === 'admin'}>
    <main className={`${deliveryStyles.page} ${role === 'admin' ? baseStyles.adminFluidPage : ''}`}>
      <div className={deliveryStyles.watermark} aria-hidden="true" />
      <div className={deliveryStyles.content}>
        <section className={`${deliveryStyles.hero} ${deliveryStyles.glassHero}`} aria-labelledby="coach-directory-title">
          <div className={deliveryStyles.campusPhoto} aria-hidden="true" />
          <svg className={deliveryStyles.campusWaves} viewBox="0 0 1440 150" preserveAspectRatio="none" aria-hidden="true">
            <path d="M250 150 C650 -30 960 210 1440 30 L1440 150Z" fill="#b69af4" opacity=".15" />
            <path d="M0 146 C500 165 810 130 1440 146 L1440 150 L0 150Z" fill="#eee8fa" opacity=".8" />
            <path d="M0 144 C500 163 810 128 1440 144" fill="none" stroke="#ddb86b" strokeWidth="1.6" />
          </svg>
          <div className={deliveryStyles.heroHeading}><span className={deliveryStyles.heroIcon}><Users size={25} aria-hidden="true" /></span><div><p className={deliveryStyles.eyebrow}>Delivery workspace</p><h1 id="coach-directory-title">{heroTitle}</h1></div></div>
          <p className={deliveryStyles.heroDescription}>{heroBlurb}</p>
          <div className={baseStyles.curriculumSummary}>{stats?.map(stat => <div key={stat.label}><Users size={16} aria-hidden="true" /><strong>{stat.value}</strong><span>{stat.label}</span></div>)}</div>
          <div className={baseStyles.heroActions}>{actions}</div>
        </section>
        {children}
      </div>
    </main>
    </AdminBackgroundFluid>
  </WorkspaceShell>;
}

export default function CoachDirectoryPage({ workspaceRole = "admin" }: { workspaceRole?: "admin" | "compliance" | "curriculum" }) {
  const enrolment = workspaceRole === 'compliance';
  const styles = workspaceRole === 'compliance' ? enrolmentStyles : baseStyles;
  const button = styles.button;
  const primary = `${styles.button} ${styles.primary}`;
  const Page = workspaceRole === 'compliance' ? EnrolmentPage : CurriculumDirectoryPage;
  const [view, setView] = useState<'list' | 'cards'>(workspaceRole !== 'compliance' ? 'cards' : 'list');
  const [coaches, setCoaches] = useState<DirectoryCoach[]>([]);
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [search, setSearch] = useState('');
  const [sort, setSort] = useState('asc');
  const [bookingType, setBookingType] = useState('');
  const [editing, setEditing] = useState<{ id?: number; version?: number; name: string; links: BookingLinks } | null>(null);
  const [busy, setBusy] = useState(false);
  const nameInput = useRef<HTMLInputElement>(null);
  const editorTrigger = useRef<HTMLElement | null>(null);
  const editorOpen = editing !== null;
  useEffect(() => { if (editorOpen) nameInput.current?.focus(); }, [editorOpen]);
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError('');
    listCoaches(controller.signal).then(data => setCoaches(data.coaches))
      .catch(reason => { if (!controller.signal.aborted) setError(reason.message); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [version]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => { if (editing) { event.preventDefault(); event.returnValue = ''; } };
    window.addEventListener('beforeunload', warn); return () => window.removeEventListener('beforeunload', warn);
  }, [editing]);
  async function submit(event: React.FormEvent) {
    event.preventDefault(); if (!editing || busy) return;
    setBusy(true); setError(''); setNotice('');
    try { await saveCoach(editing); setEditing(null); setVersion(value => value + 1); setNotice('Coach saved. The public booking page is up to date.'); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not save coach.'); }
    finally { setBusy(false); }
  }
  async function remove(coach: DirectoryCoach) {
    if (!window.confirm(`Permanently remove ${coach.name} from the booking directory? Their public LMS booking page will stop working. This does not delete their LMS account or cancel existing bookings.`)) return;
    setBusy(true); setError('');
    try { await deleteCoach(coach); setVersion(value => value + 1); setNotice('Coach removed from the directory.'); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not remove coach.'); }
    finally { setBusy(false); }
  }
  async function copy(slug: string) {
    try { await navigator.clipboard.writeText(new URL(coachPagePath(slug), window.location.origin).href); setNotice('Public booking page link copied.'); }
    catch { setError('Could not copy the link. Open the booking page and copy its address.'); }
  }
  const shown = coaches.filter(coach => {
    const query = (enrolment ? search.trim() : search).toLowerCase();
    return (enrolment ? `${coach.name} ${coach.slug} ${coachPagePath(coach.slug)}` : coach.name).toLowerCase().includes(query)
      && (!enrolment || !bookingType || Boolean(coach.links[bookingType as keyof BookingLinks]));
  });
  if (enrolment) shown.sort((left, right) => (sort === 'desc' ? -1 : 1) * left.name.localeCompare(right.name, 'en', { sensitivity: 'base', numeric: true }));
  return <Page workspaceRole={workspaceRole} title="Coach directory" subtitle="Manage coach booking pages" icon="ri-team-line" heroTitle="Coach directory"
    {...(enrolment ? { directoryLayout: true, heroClassName: enrolmentStyles.hero } : {})}
    heroBlurb={enrolment ? 'Public booking links and bookable session types for every coach.' : 'Manage public booking links for each coach. Super admins, enrolment and curriculum staff can add, edit or remove coaches.'}
    stats={[{ label: 'Coaches', value: enrolment && (loading || error) ? '—' : coaches.length }]}
    actions={<button className={`${primary} ${baseStyles.heroButton}`} disabled={Boolean(editing) || busy} onClick={event => { editorTrigger.current = event.currentTarget; setEditing({ name: '', links: emptyLinks() }); }}><Plus size={18} aria-hidden="true" />Add coach</button>}>
    <div className={`${styles.directory} ${!enrolment ? baseStyles.curriculum : ''}`}>
    {error && workspaceRole !== 'compliance' && <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-red-800">{error}<button className={`${button} ml-4`} disabled={busy} onClick={() => setVersion(value => value + 1)}>Reload directory</button></div>}
    {notice && <p role="status" className="rounded-xl bg-green-50 p-4 text-green-900">{notice}</p>}
    {editing && <CoachEditorFrame enrolment={workspaceRole === 'compliance'} returnFocusTo={editorTrigger.current} onClose={() => { if (!busy && window.confirm('Discard changes to this coach?')) setEditing(null); }}><form aria-label="Coach editor" onSubmit={submit} className={styles.editor}>
      <div className={styles.editorHeading}><span className={styles.headingIcon}><Pencil size={22} aria-hidden="true" /></span><h2>{editing.id ? 'Edit coach' : 'Add coach'}</h2></div>
      <p className="text-sm text-foreground-500">These details will be public. Leave unavailable session links blank.</p>
      {error && workspaceRole === 'compliance' && <p role="alert" className={enrolmentStyles.editorError}>{error}<button type="button" className={button} disabled={busy} onClick={() => setVersion(value => value + 1)}>Reload directory</button></p>}
      <label className="block text-sm font-semibold">Coach name<input ref={nameInput} required maxLength={255} disabled={busy} value={editing.name} onChange={event => setEditing({ ...editing, name: event.target.value })} className="mt-2 block w-full rounded-xl border p-3" /></label>
      <div className="grid gap-5 md:grid-cols-2">{bookingTypes.map(type => <label key={type.key} className="block text-sm font-semibold">{type.label} URL<input type="url" maxLength={2048} disabled={busy} value={editing.links[type.key]} onChange={event => setEditing({ ...editing, links: { ...editing.links, [type.key]: event.target.value } })} placeholder="https://..." className="mt-2 block w-full rounded-xl border p-3" /></label>)}</div>
      <div className="flex justify-end gap-3"><button type="button" className={button} disabled={busy} onClick={() => { if (window.confirm('Discard changes to this coach?')) setEditing(null); }}>Cancel</button><button className={primary} disabled={busy}>{busy ? 'Saving...' : 'Save coach'}</button></div>
    </form></CoachEditorFrame>}
    <section className={styles.panel}>
      <div className={styles.toolbar}><div className={workspaceRole === 'compliance' ? enrolmentStyles.srOnly : styles.sectionTitle}><span className={styles.headingIcon}><Users size={23} aria-hidden="true" /></span><div><h2>Coach booking pages</h2><p>Share a page, manage links and keep booking options up to date.</p></div></div><label data-search-field className={styles.search}><Search size={16} aria-hidden="true" /><input aria-label="Search coaches" placeholder={enrolment ? 'Search name or link' : 'Search coaches'} value={search} onChange={event => setSearch(event.target.value)} /></label>
        {enrolment && <>
          <label className={enrolmentStyles.selectControl}><ArrowDownAZ size={15} aria-hidden="true" /><select aria-label="Sort coaches" value={sort} onChange={event => setSort(event.target.value)}><option value="asc">Name A–Z</option><option value="desc">Name Z–A</option></select></label>
          <label className={enrolmentStyles.selectControl}><CalendarDays size={15} aria-hidden="true" /><select aria-label="Filter booking types" value={bookingType} onChange={event => setBookingType(event.target.value)}><option value="">All booking types</option>{bookingTypes.map(type => <option key={type.key} value={type.key}>{type.label}</option>)}</select></label>
          <p className={enrolmentStyles.resultCount} aria-live="polite">{loading ? <LoadingSkeleton label="Loading coaches…" variant="text" /> : error && !coaches.length ? 'Directory unavailable' : `Showing ${shown.length} of ${coaches.length} coaches`}</p>
        </>}
        <div className={enrolment ? enrolmentStyles.viewToggle : baseStyles.viewToggle} role="group" aria-label="Coach directory layout">
          <button type="button" aria-pressed={view === 'list'} onClick={() => setView('list')}><List size={15} aria-hidden="true" />List</button>
          <button type="button" aria-pressed={view === 'cards'} onClick={() => setView('cards')}><LayoutGrid size={15} aria-hidden="true" />Cards</button>
        </div>
      </div>
      {workspaceRole === 'compliance' && <p className={enrolmentStyles.infoStrip}><Info size={14} aria-hidden="true" />A public page means the link is live. It does not confirm appointment slots — check the coach’s availability before promising a learner a time.</p>}
      {error && workspaceRole === 'compliance' && !editing && <div role="alert" className={enrolmentStyles.errorState}><span className={styles.headingIcon}><Users size={22} aria-hidden="true" /></span><h3>{coaches.length ? 'The directory action could not be completed' : 'The coach directory could not be read'}</h3><p>{error}</p><button className={primary} disabled={busy} onClick={() => setVersion(value => value + 1)}>Reload directory</button></div>}
      {loading ? <p  className={styles.empty}><LoadingSkeleton label="Loading coaches..." variant="rows" /></p> : <div className={`${styles.grid} ${enrolment ? view === 'cards' ? motion.staggerCards : motion.staggerRows : ''}`} data-view={view}>{shown.map((coach, index) => enrolment ? <EnrolmentCoachCard key={coach.id} coach={coach} busy={busy || Boolean(editing)} onCopy={() => void copy(coach.slug)} onRemove={() => void remove(coach)} onEdit={trigger => { editorTrigger.current = trigger; setEditing({ ...coach, links: { ...emptyLinks(), ...coach.links } }); setNotice(''); }} /> : <article key={coach.id} className={`${styles.card} ${workspaceRole === 'admin' ? baseStyles.cardEnter : ''}`} style={workspaceRole === 'admin' ? { animationDelay: `${index * 45}ms` } : undefined}>
        {!enrolment && view === 'list' && <Link className={styles.cardLink} to={coachPagePath(coach.slug)} target="_blank" rel="noopener noreferrer" aria-label={`Open booking page for ${coach.name} (opens in a new tab)`} />}
        <div className={styles.cardHeading}><span className={styles.avatar} aria-hidden="true">{coach.name.trim().split(/\s+/).slice(0, 2).map(part => part[0]).join('')}</span><div><h3>{coach.name}</h3><p>{bookingTypes.filter(type => coach.links[type.key]).length} booking options</p></div><span className={styles.publicBadge}>Public page</span></div>
        <div className={styles.pageAddress}><Link2 size={15} aria-hidden="true" /><span>{coachPagePath(coach.slug)}</span></div>
        <ul className={styles.sessions} aria-label={`Booking options for ${coach.name}`}>{bookingTypes.map(type => <li key={type.key} data-available={Boolean(coach.links[type.key])}><span>{coach.links[type.key] ? <Check size={13} aria-hidden="true" /> : <span aria-hidden="true">–</span>}</span>{type.label}<span className={styles.srOnly}>{coach.links[type.key] ? ': Available' : ': Not available'}</span></li>)}</ul>
        {!enrolment ? <div className={styles.bookingActions}>
          {view !== 'list' && <Link className={`${primary} ${styles.openPage}`} to={coachPagePath(coach.slug)} target="_blank" rel="noopener noreferrer">Open booking page<ArrowUpRight size={18} aria-hidden="true" /></Link>}
          <FloatingMenu label={`More actions for ${coach.name}`} panelLabel={`Actions for ${coach.name}`} trigger={<MoreVertical size={18} aria-hidden="true" />} triggerClassName={`${button} ${styles.menuTrigger}`} panelClassName={styles.actionMenu}>
            {close => <>
              <button type="button" onClick={() => { close(); void copy(coach.slug); }}><Copy size={15} aria-hidden="true" />Copy page link</button>
              <button type="button" disabled={busy || Boolean(editing)} onClick={event => { editorTrigger.current = event.currentTarget; close({ restoreFocus: false }); setEditing({ ...coach, links: { ...emptyLinks(), ...coach.links } }); setNotice(''); }}><Pencil size={15} aria-hidden="true" />Edit</button>
              <button type="button" disabled={busy || Boolean(editing)} onClick={() => { close(); void remove(coach); }}><Trash2 size={15} aria-hidden="true" />Remove</button>
            </>}
          </FloatingMenu>
        </div> : <>
          <Link className={`${primary} ${styles.openPage}`} to={coachPagePath(coach.slug)} target="_blank" rel="noopener noreferrer">Open booking page<ArrowUpRight size={18} aria-hidden="true" /></Link>
          <div className={styles.cardActions}><button className={button} onClick={() => void copy(coach.slug)}><Copy size={15} aria-hidden="true" />Copy page link</button><button className={button} disabled={busy || Boolean(editing)} onClick={event => { editorTrigger.current = event.currentTarget; setEditing({ ...coach, links: { ...emptyLinks(), ...coach.links } }); setNotice(''); }}><Pencil size={15} aria-hidden="true" />Edit</button><button className={`${button} ${styles.remove}`} disabled={busy || Boolean(editing)} onClick={() => void remove(coach)}><Trash2 size={15} aria-hidden="true" />Remove</button></div>
        </>}
      </article>)}</div>}
      {!loading && !(workspaceRole === 'compliance' && error) && shown.length === 0 && <p className={styles.empty}>No coaches found.</p>}
    </section>
    </div>
  </Page>;
}
