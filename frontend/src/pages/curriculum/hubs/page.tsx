import { WorkspaceHeroBanner } from '@/components/feature/WorkspaceHeroBanner';
import { useQualityAlerts } from './qualityAlertsContext';
import { useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import QualityWorkspace, { QualityNavigation, QualityAlerts, QualityProvider } from './QualityWorkspace';
import { AppIcon } from '@/components/feature/AppIcon';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { useCurriculumData } from '@/hooks/useCurriculumData';
import { useCurriculumProgrammes } from '@/hooks/useCurriculumProgrammes';
import type { CurriculumProgramme } from '@/lib/curriculumApi';
import type { ReactNode } from 'react';
import { curriculumNavItems } from '@/mocks/navigation';
import DeliveryHubContent from './DeliveryHubContent';
import { useDeliveryOverview } from './useDeliveryData';
import deliveryStyles from './DeliveryWorkspace.module.css';

type HubKind = 'library' | 'delivery' | 'quality';
const isLibraryHub = (kind: HubKind): boolean => kind === 'library';
type HubCard = {
  title: string;
  description: string;
  href: string;
  icon: string;
  meta?: string;
  comingSoon?: boolean;
  tone?: 'primary' | 'sky' | 'emerald' | 'amber';
};

const HUB_COPY: Record<HubKind, { eyebrow: string; title: string; description: string }> = {
  library: {
    eyebrow: 'Reusable curriculum',
    title: 'Library',
    description: 'Create and reuse modules, KSB standards, and assessments without mixing authoring work with delivery setup.',
  },
  delivery: {
    eyebrow: 'Run the curriculum',
    title: 'Delivery',
    description: 'Set up cohorts and groups, assign staff and keep every scheduled session visible from one place.',
  },
  quality: {
    eyebrow: 'Evidence-based checks',
    title: 'Quality',
    description: 'Find real curriculum gaps and go straight to the record that fixes them. No placeholder approval states.',
  },
};

export function CurriculumLibraryHub() {
  return <CurriculumHub kind="library" />;
}

export function CurriculumDeliveryHub() {
  return <CurriculumHub kind="delivery" />;
}

/** Quality availability is shown on individual feature cards. */
export function CurriculumQualityHub() {
  const [params] = useSearchParams();
  return <QualityProvider>{params.get('view') ? <HubShell kind="quality"><QualityWorkspace /></HubShell> : <CurriculumHub kind="quality" />}</QualityProvider>;
}

/** Broader quality workflows beyond the available meeting checks. */
const QUALITY_NOT_BUILT: Array<{ title: string; description: string; missing: string; icon: string }> = [
  {
    title: 'IQA review cycles and sign-off',
    description: 'Manage wider curriculum review cycles and approval decisions.',
    missing: 'Meeting forms and saved quality checks are available above. Wider IQA cycles and sign-off are not yet available.',
    icon: 'ri-shield-check-line',
  },
];

function NotBuiltPanel() {
  return (
    <section className="rounded-2xl border border-dashed border-foreground-200 bg-background-50 p-5 shadow-sm">
      <div>
        <h2 className="font-heading text-base font-bold text-foreground-950">Not built yet</h2>
        <p className="mt-1 text-[12px] text-foreground-500">
          Meeting quality checks are available above. The wider workflows below still need their own implementation.
        </p>
      </div>
      <div className="mt-4 grid gap-3 md:grid-cols-2">
        {QUALITY_NOT_BUILT.map(item => (
          <div key={item.title} className="flex min-h-32 flex-col rounded-2xl border border-background-200 bg-background-100/50 p-4">
            <div className="flex items-start justify-between gap-3">
              <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-background-50 text-foreground-400">
                <AppIcon className={`${item.icon} text-lg`} />
              </span>
              <span className="rounded-full bg-amber-50 px-2.5 py-1 text-[10px] font-extrabold uppercase tracking-wide text-amber-700">
                Coming soon
              </span>
            </div>
            <h3 className="mt-3 font-heading text-[13px] font-bold text-foreground-700">{item.title}</h3>
            <p className="mt-1 text-[12px] leading-5 text-foreground-400">{item.description}</p>
            <p className="mt-2 flex items-start gap-1.5 text-[11px] leading-5 text-amber-700">
              <AppIcon className="ri-information-line mt-0.5 shrink-0" />
              <span>{item.missing}</span>
            </p>
          </div>
        ))}
      </div>
    </section>
  );
}

function CurriculumHub({ kind }: { kind: HubKind }) {
  // Delivery has no programme-list consumer. Do not mount that reader (or its
  // refresh subscriptions) merely to render the shared shell.
  return kind === 'delivery' ? <DeliveryHub /> : <ReferenceHub kind={kind} />;
}

function HubShell({ kind, children }: { kind: HubKind; children: ReactNode }) {
  const copy = HUB_COPY[kind];
  const alerts = useQualityAlerts();
  return <WorkspaceShell role="curriculum" roleLabel="Curriculum Designer" navItems={curriculumNavItems}
    notifications={alerts?.notifications} notificationsLoading={alerts?.loading} notificationsError={alerts?.error} onNotificationClick={alerts?.select}
    workspaceLabel="Curriculum Studio" pageTitle={copy.title} pageSubtitle={copy.description}
    userName="Rachel Myers" userRole="Curriculum Designer">{children}</WorkspaceShell>;
}

function DeliveryHub() {
  const { data, loading, error, reload } = useDeliveryOverview();
  const modules = data?.modules ?? []; const cohorts = data?.cohorts ?? []; const groups = data?.groups ?? [];
  return <HubShell kind="delivery"><DeliveryHubContent overview={data} loading={loading} error={error}
    unavailable={!data && !loading && Boolean(error)} onRetry={reload} description={HUB_COPY.delivery.description}
    cards={hubCards('delivery', { modules: modules.length, cohorts: cohorts.length, groups: groups.length, sessions: 0, draftModules: 0, mappingGaps: 0 })
      .map(card => card.href === '/curriculum/module-builder' ? { ...card, meta: `${modules.length} in groups`, note: moduleTotalsNote(modules.length, data?.moduleTotals) } : card)}
    attentionItems={[
      { label: 'Groups without a coach', value: groups.filter(group => isMissingAssignment(group.coach)).length, href: '/curriculum/groups', icon: 'ri-user-search-line', staffing: 'coach' },
      { label: 'Modules without a tutor', value: modules.filter(module => isMissingAssignment(module.tutor)).length, href: '/curriculum/module-builder', icon: 'ri-user-settings-line', staffing: 'tutor' },
      { label: 'Planned or inactive cohorts', value: cohorts.filter(cohort => normalise(cohort.status) !== 'active').length, href: '/curriculum/cohorts', icon: 'ri-calendar-todo-line' },
    ]} /></HubShell>;
}

function ReferenceHub({ kind }: { kind: 'library' | 'quality' }) {
  const programmes = useCurriculumProgrammes();
  return <CurriculumHubView kind={kind} programmes={programmes.programmes}
    programmesLoading={programmes.loading} programmesError={programmes.error} />;
}

function CurriculumHubView({ kind, programmes, programmesLoading = false, programmesError = null }: {
  kind: 'library' | 'quality'; programmes: CurriculumProgramme[]; programmesLoading?: boolean; programmesError?: string | null;
}) {
  const { data, loading: dataLoading, error: dataError } = useCurriculumData({ compact: true });
  const loading = dataLoading || programmesLoading;
  const error = dataError || programmesError;
  const modules = useMemo(() => data?.modules ?? [], [data?.modules]);
  const cohorts = useMemo(() => data?.cohorts ?? [], [data?.cohorts]);
  const groups = useMemo(() => data?.groups ?? [], [data?.groups]);
  const sessions = useMemo(() => data?.sessions ?? [], [data?.sessions]);

  // A module keeps one lifecycle status and has no draft step: an active module
  // is live, which this count has always called published.
  const draftModules = modules.filter(module => !['published', 'active'].includes(normalise(module.status)));
  const modulesWithoutKsb = modules.filter(module => Number(module.ksbCount || 0) === 0);
  const unassignedTutors = modules.filter(module => isMissingAssignment(module.tutor));
  const unassignedCoaches = groups.filter(group => isMissingAssignment(group.coach));
  const activeCohorts = cohorts.filter(cohort => normalise(cohort.status) === 'active');
  const programmesWithoutKsb = programmes.filter(programme => (
    Number(programme.ksbTotal || 0) === 0 && !clean(programme.ksbProfileSourceId)
  ));

  const cards = hubCards(kind, {
    modules: modules.length,
    cohorts: cohorts.length,
    groups: groups.length,
    sessions: sessions.length,
    draftModules: draftModules.length,
    mappingGaps: modulesWithoutKsb.length,
  });
  const copy = HUB_COPY[kind];
  const alerts = useQualityAlerts();
  const primary = cards[0];
  const summaryStats = hubStats(kind, {
    programmes: programmes.length,
    modules: modules.length,
    cohorts: activeCohorts.length,
    groups: groups.length,
    sessions: sessions.length,
    issues: programmesWithoutKsb.length + modulesWithoutKsb.length + unassignedTutors.length + unassignedCoaches.length,
  });

  if (isLibraryHub(kind)) {
  return (
    <HubShell kind={kind}>
      <main className={`min-h-full bg-background-100 p-4 sm:p-5 lg:p-6 ${kind === 'library' ? 'curriculum-library-page curriculum-library-overview' : ''}`}>
        <div className="mx-auto max-w-[1560px] space-y-4">
          {kind === 'quality' && <><QualityNavigation /><QualityAlerts /></>}
          <WorkspaceHeroBanner
            className={kind === 'library' ? 'curriculum-library-hero' : undefined}
            decorative={kind === 'library'}
            eyebrow={kind === 'library' ? 'Learning resources' : undefined}
            title={copy.title}
            description={copy.description}
            icon={kind === 'library' ? 'ri-folder-open-line' : 'ri-shield-check-line'}
            statIconPosition={kind === 'library' ? 'leading' : 'inline'}
            stats={summaryStats.map(stat => ({ label: stat.label, value: String(stat.value), icon: kind === 'library' ? stat.icon : undefined }))}
            actions={(
              <Link
                to={primary.href}
                className={`inline-flex h-11 shrink-0 items-center justify-center gap-2 rounded-xl px-5 text-[12px] font-bold text-white ${
                  kind === 'library'
                    ? 'bg-[#b27715] shadow-[0_6px_16px_rgba(178,119,21,0.28)] transition-all duration-200 hover:bg-[#965f0d] hover:shadow-[0_9px_20px_rgba(178,119,21,0.38)] focus:outline-none focus:ring-2 focus:ring-[#b27715] focus:ring-offset-2 active:translate-y-px'
                    : 'bg-primary-600 shadow-sm transition-smooth hover:bg-primary-700 focus:outline-none focus:ring-2 focus:ring-primary-300 focus:ring-offset-2'
                }`}
              >
                <AppIcon className={primary.icon} size={18} />
                Open {primary.title}
                <AppIcon className="ri-arrow-right-line" />
              </Link>
            )}
          />

          {error && (
            <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[12px] font-semibold text-red-700">
              Some live curriculum counts could not be loaded: {error}
            </div>
          )}

          <section>
            <div className="mb-3 flex items-end justify-between gap-4">
              <div>
                <h2 className="font-heading text-lg font-bold text-foreground-950">Choose what you want to do</h2>
                <p className="mt-1 text-[12px] text-foreground-500">Each destination owns one job, so you always know where a change will be saved.</p>
              </div>
            </div>
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {cards.map(card => <DestinationCard key={card.title} card={card} />)}
            </div>
          </section>

          {kind === 'quality' && (
            <LiveAttentionPanel
              title="Checks that need attention"
              description="Counts come from live curriculum records, not a simulated approval workflow."
              items={[
                { label: 'Programmes without a KSB source', value: programmesWithoutKsb.length, href: '/curriculum/programmes', icon: 'ri-node-tree' },
                { label: 'Modules without KSB mappings', value: modulesWithoutKsb.length, href: '/curriculum/ksb-mapping', icon: 'ri-link-unlink' },
                { label: 'Modules not yet published', value: draftModules.length, href: '/curriculum/published', icon: 'ri-draft-line' },
              ]}
            />
          )}

          {kind === 'quality' && <NotBuiltPanel />}
        </div>
      </main>
    </HubShell>
  );
  }

  const accents = ['violet', 'green', 'green', 'sky', 'violet', 'sky', 'gold'] as const;
  const attentionItems = [
    { label: 'Programmes without a KSB source', value: programmesWithoutKsb.length, href: '/curriculum/programmes', icon: 'ri-node-tree' },
    { label: 'Modules without KSB mappings', value: modulesWithoutKsb.length, href: '/curriculum/ksb-mapping', icon: 'ri-link-unlink' },
    { label: 'Modules not yet published', value: draftModules.length, href: '/curriculum/published', icon: 'ri-draft-line' },
  ];

  return (
    <HubShell kind="quality">
      <main className={deliveryStyles.page}>
        <div className={deliveryStyles.watermark} aria-hidden="true" />
        <div className={deliveryStyles.content}>
          <QualityNavigation /><QualityAlerts />
          <section className={`${deliveryStyles.hero} ${deliveryStyles.glassHero}`} aria-labelledby="quality-title">
            <div className={deliveryStyles.campusPhoto} aria-hidden="true" />
            <div className={deliveryStyles.heroHeading}>
              <span className={deliveryStyles.heroIcon}><AppIcon className="ri-shield-check-line" size={25} /></span>
              <div><p className={deliveryStyles.eyebrow}>Quality workspace</p><h1 id="quality-title">{copy.title}</h1></div>
            </div>
            <p className={deliveryStyles.heroDescription}>{copy.description}</p>
            <Link className={deliveryStyles.primaryAction} to={primary.href}>
              <AppIcon className={primary.icon} size={17} /> Open {primary.title}<AppIcon className="ri-arrow-right-line" size={16} />
            </Link>
          </section>
          {error && <div className={deliveryStyles.error} role="alert">Some live curriculum counts could not be loaded: {error}</div>}
          <section className={deliveryStyles.stats} aria-label="Quality numbers" aria-busy={loading}>
            {summaryStats.map((stat, index) => (
              <article key={stat.label} className={deliveryStyles.stat} data-accent={accents[index]}>
                <div className={deliveryStyles.statHeading}>
                  <div><h2>{stat.label}</h2><p className={deliveryStyles.value}>{stat.value}</p></div>
                  <span className={deliveryStyles.icon}><AppIcon className={stat.icon} size={20} /></span>
                </div>
              </article>
            ))}
          </section>
          <section aria-labelledby="quality-workspaces-title">
            <div className={deliveryStyles.sectionHeading}>
              <div><p className={deliveryStyles.eyebrow}>Workspaces</p><h2 id="quality-workspaces-title">Choose what you want to do</h2><p>Each destination owns one job, so you always know where a change will be saved.</p></div>
              <span className={deliveryStyles.workspaceCount}><span aria-hidden="true" />{cards.length} workspaces</span>
            </div>
            <div className={deliveryStyles.grid}>
              {cards.map((card, index) => (
                <Link to={card.href} key={card.href} className={deliveryStyles.card} data-accent={accents[index]}>
                  <div className={deliveryStyles.cardTop}>
                    <span className={deliveryStyles.icon}><AppIcon className={card.icon} size={23} /></span>
                    <div className="flex flex-wrap justify-end gap-1.5">
                      {card.meta && <span className={deliveryStyles.badge}>{card.meta}</span>}
                      {card.comingSoon && <span className={deliveryStyles.badge}>Coming soon</span>}
                    </div>
                  </div>
                  <h3>{card.title}</h3><p>{card.description}</p>
                  <span className={deliveryStyles.cardAction}>Open workspace <AppIcon className="ri-arrow-right-line" size={16} /></span>
                </Link>
              ))}
            </div>
          </section>
          <section className={deliveryStyles.readiness} aria-labelledby="quality-attention-title">
            <div className={deliveryStyles.readinessHeading}>
              <div><p className={deliveryStyles.eyebrow}>Quality checks</p><h2 id="quality-attention-title">Checks that need attention</h2><p>Counts come from live curriculum records, not a simulated approval workflow.</p></div>
            </div>
            <ul>{attentionItems.map(item => <li key={item.label}>
              <Link to={item.href} className={deliveryStyles.attention} data-clear={item.value === 0 || undefined}>
                <span className={deliveryStyles.attentionIcon}><AppIcon className={item.value ? item.icon : 'ri-checkbox-circle-line'} size={20} /></span>
                <span className={deliveryStyles.attentionLabel}>{item.label}</span>
                <span className={deliveryStyles.attentionValue}>{item.value || 'Clear'}</span>
                <AppIcon className={`ri-arrow-right-s-line ${deliveryStyles.chevron}`} size={18} />
              </Link>
            </li>)}</ul>
          </section>
          <div className="mt-7"><NotBuiltPanel /></div>
        </div>
      </main>
    </HubShell>
  );
}

function hubCards(kind: HubKind, counts: {
  modules: number;
  cohorts: number;
  groups: number;
  sessions: number;
  draftModules: number;
  mappingGaps: number;
}): HubCard[] {
  if (kind === 'library') {
    return [
      { title: 'Week Templates', description: 'Prepare reusable week structures for faster authoring.', href: '/curriculum/week-builder', icon: 'ri-calendar-line', tone: 'emerald' },
      { title: 'Review Templates', description: 'Create and manage reusable migrated review forms for MCM, PR and PR + Skills Radar.', href: '/curriculum/library/review-templates', icon: 'ri-file-list-3-line', tone: 'primary' },
      { title: 'KSB Standards', description: 'Browse the published Skills England standards and their KSBs.', href: '/curriculum/standards', icon: 'ri-node-tree', tone: 'sky' },
      { title: 'Quiz Workspace', description: 'Create and edit quizzes connected to curriculum components.', href: '/curriculum/quiz-xml', icon: 'ri-question-answer-line', tone: 'amber' },
      { title: 'Knowledge Base', description: 'Upload programme books once and use them to generate questions from the right chapters.', href: '/curriculum/knowledge-base', icon: 'ri-book-2-line', tone: 'primary' },
      { title: 'Question Bank', description: 'Reuse assessment questions across quizzes and modules.', href: '/curriculum/question-bank', icon: 'ri-questionnaire-line', tone: 'sky' },
      { title: 'Module Hours', description: 'Preview module targets, configure defaults and review operation history.', href: '/curriculum/module-hours', icon: 'ri-time-line', tone: 'primary' },
    ];
  }
  if (kind === 'delivery') {
    return [
      { title: 'Cohorts', description: 'Set delivery windows and the groups running inside them.', href: '/curriculum/cohorts', icon: 'ri-group-line', meta: `${counts.cohorts} cohorts`, tone: 'primary' },
      { title: 'Groups', description: 'Assign coaches, delivery days and group schedules.', href: '/curriculum/groups', icon: 'ri-team-line', meta: `${counts.groups} groups`, tone: 'sky' },
      { title: 'Module Builder', description: 'Build reusable module content with weeks and components.', href: '/curriculum/module-builder', icon: 'ri-layout-4-line', meta: `${counts.modules} modules`, tone: 'primary' },
      { title: 'Teams Meetings', description: 'Review and restore the meetings attached to live sessions.', href: '/curriculum/teams-meetings', icon: 'ri-vidicon-line', tone: 'primary' },
      { title: 'Holiday Calendars', description: 'One non-delivery calendar: GOV.UK bank holidays stay synced here, and workshops or closures can be added with start and end dates.', href: '/curriculum/england-holidays', icon: 'ri-flag-line', tone: 'amber' },
      { title: 'Session Calendar', description: 'See every curriculum session in one chronological view.', href: '/curriculum/session-calendar', icon: 'ri-calendar-schedule-line', meta: `${counts.sessions} sessions`, tone: 'emerald' },
    ];
  }
  return [
    { title: 'Quality Forms', description: 'Edit, preview and publish the questions used to assess coach meetings.', href: '/curriculum/quality/forms', icon: 'ri-survey-line', tone: 'primary' },
    { title: 'Quality Checks', description: 'Open saved meeting reviews, screenshots, action plans and completed PDFs.', href: '/curriculum/coaching-recordings/reviews', icon: 'ri-checkbox-circle-line', tone: 'emerald' },
    { title: 'Published Content', description: 'What is live, what is ready to run, and what an active cohort is already delivering before it was published.', href: '/curriculum/published', icon: 'ri-book-open-line', meta: `${counts.draftModules} not published`, tone: 'emerald', comingSoon: true },
    { title: 'Curriculum Reports', description: 'Coverage, delivery and staffing read from live records, previewed on screen and exportable as CSV.', href: '/curriculum/reports', icon: 'ri-bar-chart-box-line', tone: 'sky', comingSoon: true },
    { title: 'Audit Trail', description: 'Every create, edit and archive across programmes, modules, weeks, components, cohorts and groups.', href: '/curriculum/audit-trail', icon: 'ri-history-line', tone: 'primary' },
    { title: 'Version Control', description: 'Every version of a module, week or component: what it held, what changed between one version and the next, and who saved it.', href: '/curriculum/version-control', icon: 'ri-git-branch-line', tone: 'sky', comingSoon: true },
    { title: 'KSB Coverage', description: 'Trace missing mappings back to the modules and components that own them.', href: '/curriculum/ksb-mapping', icon: 'ri-node-tree', meta: `${counts.mappingGaps} module gaps`, tone: 'amber', comingSoon: true },
  ];
}

function hubStats(kind: HubKind, counts: { programmes: number; modules: number; cohorts: number; groups: number; sessions: number; issues: number }) {
  if (kind === 'library') return [
    { label: 'Programmes', value: counts.programmes, icon: 'ri-stack-line' },
    { label: 'Reusable modules', value: counts.modules, icon: 'ri-layout-4-line' },
    { label: 'Authoring issues', value: counts.issues, icon: 'ri-error-warning-line', tone: 'amber' as const },
  ];
  if (kind === 'delivery') return [
    { label: 'Active cohorts', value: counts.cohorts, icon: 'ri-group-line' },
    { label: 'Delivery groups', value: counts.groups, icon: 'ri-team-line' },
    { label: 'Scheduled sessions', value: counts.sessions, icon: 'ri-calendar-check-line' },
  ];
  return [
    { label: 'Programmes checked', value: counts.programmes, icon: 'ri-stack-line' },
    { label: 'Modules checked', value: counts.modules, icon: 'ri-layout-4-line' },
    { label: 'Open checks', value: counts.issues, icon: 'ri-error-warning-line', tone: 'amber' as const },
  ];
}

function DestinationCard({ card }: { card: HubCard }) {
  const tones = {
    primary: 'bg-primary-50 text-primary-700',
    sky: 'bg-sky-50 text-sky-700',
    emerald: 'bg-emerald-50 text-emerald-700',
    amber: 'bg-amber-50 text-amber-700',
  };
  return (
    <Link
      to={card.href}
      className="group flex min-h-40 flex-col rounded-2xl border border-foreground-200 bg-background-50 p-5 shadow-sm transition-smooth hover:-translate-y-0.5 hover:border-primary-200 hover:shadow-md focus:outline-none focus:ring-2 focus:ring-primary-300"
    >
      <div className="flex items-start justify-between gap-3">
        <span className={`flex h-11 w-11 items-center justify-center rounded-xl ${tones[card.tone || 'primary']}`}>
          <AppIcon className={`${card.icon} text-xl`} />
        </span>
        <div className="flex flex-wrap justify-end gap-1.5">
          {card.meta && <span className="rounded-full bg-background-100 px-2.5 py-1 text-[10px] font-bold text-foreground-500">{card.meta}</span>}
          {card.comingSoon && (
            <span className="rounded-full bg-amber-50 px-2.5 py-1 text-[10px] font-extrabold uppercase tracking-wide text-amber-700">
              Coming soon
            </span>
          )}
        </div>
      </div>
      <h3 className="mt-4 font-heading text-base font-bold text-foreground-950">{card.title}</h3>
      <p className="mt-1 flex-1 text-[12px] leading-5 text-foreground-500">{card.description}</p>
      <span className="mt-4 inline-flex items-center gap-1.5 text-[11px] font-bold text-primary-700">
        Open workspace <AppIcon className="ri-arrow-right-line transition-transform group-hover:translate-x-0.5" />
      </span>
    </Link>
  );
}

function LiveAttentionPanel({ title, description, items }: {
  title: string;
  description: string;
  items: Array<{ label: string; value: number; href: string; icon: string }>;
}) {
  return (
    <section className="rounded-2xl border border-foreground-200 bg-background-50 p-5 shadow-sm">
      <div>
        <h2 className="font-heading text-base font-bold text-foreground-950">{title}</h2>
        <p className="mt-1 text-[12px] text-foreground-500">{description}</p>
      </div>
      <div className="mt-4 grid gap-2 md:grid-cols-3">
        {items.map(item => (
          <Link key={item.label} to={item.href} className="group flex items-center gap-3 rounded-xl border border-background-200 bg-background-100/60 p-3 hover:border-primary-200 hover:bg-primary-50/40">
            <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${item.value ? 'bg-amber-50 text-amber-700' : 'bg-emerald-50 text-emerald-700'}`}>
              <AppIcon className={item.value ? item.icon : 'ri-checkbox-circle-line'} />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[11px] font-bold text-foreground-800">{item.label}</span>
              <span className={`mt-0.5 block text-[12px] font-extrabold ${item.value ? 'text-amber-700' : 'text-emerald-700'}`}>{item.value || 'Clear'}</span>
            </span>
            <AppIcon className="ri-arrow-right-s-line text-foreground-400 group-hover:text-primary-600" />
          </Link>
        ))}
      </div>
    </section>
  );
}

/** Delivery counts modules placed in a group; Module Builder counts every live module. */
function moduleTotalsNote(inGroups: number, totals?: { all: number; cohortOnly: number; unplaced: number }) {
  if (!totals || totals.all === inGroups) return undefined;
  const parts = [totals.cohortOnly && `${totals.cohortOnly} in a cohort with no group`, totals.unplaced && `${totals.unplaced} not placed yet`].filter(Boolean);
  return `${totals.all} in Module Builder${parts.length ? ` Â· ${parts.join(', ')}` : ''}`;
}

function clean(value: unknown) {
  return String(value ?? '').trim();
}

function normalise(value: unknown) {
  return clean(value).toLowerCase();
}

function isMissingAssignment(value: unknown) {
  const key = normalise(value);
  return !key || key === 'unassigned' || key === 'not assigned' || key === 'tbc';
}
