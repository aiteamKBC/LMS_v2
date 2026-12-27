import { useMemo } from 'react';
import { Link } from 'react-router-dom';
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
  return <CurriculumHub kind="quality" />;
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
  return <WorkspaceShell role="curriculum" roleLabel="Curriculum Designer" navItems={curriculumNavItems}
    workspaceLabel="Curriculum Studio" pageTitle={copy.title} pageSubtitle={copy.description}
    userName="Rachel Myers" userRole="Curriculum Designer">{children}</WorkspaceShell>;
}

function DeliveryHub() {
  const { data, loading, error, reload } = useDeliveryOverview();
  const modules = data?.modules ?? []; const cohorts = data?.cohorts ?? []; const groups = data?.groups ?? [];
  return <HubShell kind="delivery"><DeliveryHubContent overview={data} loading={loading} error={error}
    unavailable={!data && !loading && Boolean(error)} onRetry={reload} description={HUB_COPY.delivery.description}
    cards={hubCards('delivery', { modules: modules.length, cohorts: cohorts.length, groups: groups.length, sessions: 0, draftModules: 0, mappingGaps: 0 })}
    attentionItems={[
      { label: 'Groups without a coach', value: groups.filter(group => isMissingAssignment(group.coach)).length, href: '/curriculum/groups', icon: 'ri-user-search-line' },
      { label: 'Modules without a tutor', value: modules.filter(module => isMissingAssignment(module.tutor)).length, href: '/curriculum/module-builder', icon: 'ri-user-settings-line' },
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

  const draftModules = modules.filter(module => normalise(module.status) !== 'published');
  const modulesWithoutKsb = modules.filter(module => Number(module.ksbCount || 0) === 0);
  const unassignedTutors = modules.filter(module => isMissingAssignment(module.tutor));
  const unassignedCoaches = groups.filter(group => isMissingAssignment(group.coach));
  const programmesWithoutKsb = programmes.filter(programme => (
    Number(programme.ksbTotal || 0) === 0 && !clean(programme.ksbProfileSourceId)
  ));
  const activeCohorts = cohorts.filter(cohort => normalise(cohort.status) === 'active');

  const cards = hubCards(kind, {
    modules: modules.length,
    cohorts: cohorts.length,
    groups: groups.length,
    sessions: sessions.length,
    draftModules: draftModules.length,
    mappingGaps: modulesWithoutKsb.length,
  });
  const copy = HUB_COPY[kind];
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
    const accents = ['violet', 'sky', 'gold', 'green'] as const;
    return (
      <HubShell kind="library">
        <main className={deliveryStyles.page}>
          <div className={deliveryStyles.watermark} aria-hidden="true" />
          <div className={deliveryStyles.content}>
            <section className={`${deliveryStyles.hero} ${deliveryStyles.glassHero}`} aria-labelledby="library-title">
              <div className={deliveryStyles.campusPhoto} aria-hidden="true" />
              <div className={deliveryStyles.heroHeading}>
                <span className={deliveryStyles.heroIcon}><AppIcon className="ri-folder-open-line" size={25} /></span>
                <div><p className={deliveryStyles.eyebrow}>Learning resources</p><h1 id="library-title">{copy.title}</h1></div>
              </div>
              <p className={deliveryStyles.heroDescription}>{copy.description}</p>
              <Link className={deliveryStyles.primaryAction} to={primary.href}>
                <AppIcon className={primary.icon} size={17} /> Open {primary.title}<AppIcon className="ri-arrow-right-line" size={16} />
              </Link>
            </section>
            {error && <div className={deliveryStyles.error} role="alert">Some live curriculum counts could not be loaded: {error}</div>}
            <section className={deliveryStyles.stats} aria-label="Library numbers" aria-busy={loading}>
              {summaryStats.map((stat, index) => (
                <article key={stat.label} className={deliveryStyles.stat} data-accent={accents[index]}>
                  <div className={deliveryStyles.statHeading}>
                    <div><h2>{stat.label}</h2><p className={deliveryStyles.value}>{stat.value}</p></div>
                    <span className={deliveryStyles.icon}><AppIcon className={stat.icon} size={20} /></span>
                  </div>
                </article>
              ))}
            </section>
            <section aria-labelledby="library-workspaces-title">
              <div className={deliveryStyles.sectionHeading}>
                <div><p className={deliveryStyles.eyebrow}>Workspaces</p><h2 id="library-workspaces-title">Choose what you want to do</h2><p>Each destination owns one job, so you always know where a change will be saved.</p></div>
                <span className={deliveryStyles.workspaceCount}><span aria-hidden="true" />{cards.length} workspaces</span>
              </div>
              <div className={deliveryStyles.grid}>
                {cards.map((card, index) => (
                  <Link to={card.href} key={card.href} className={deliveryStyles.card} data-accent={accents[index % accents.length]}>
                    <div className={deliveryStyles.cardTop}><span className={deliveryStyles.icon}><AppIcon className={card.icon} size={23} /></span></div>
                    <h3>{card.title}</h3><p>{card.description}</p>
                    <span className={deliveryStyles.cardAction}>Open workspace <AppIcon className="ri-arrow-right-line" size={16} /></span>
                  </Link>
                ))}
              </div>
            </section>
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
      { title: 'Free Courses', description: 'Manage curriculum content that sits outside apprenticeship delivery.', href: '/curriculum/free-courses', icon: 'ri-graduation-cap-line', tone: 'emerald' },
      { title: 'Week Templates', description: 'Prepare reusable week structures for faster authoring.', href: '/curriculum/week-builder', icon: 'ri-calendar-line', tone: 'emerald' },
      { title: 'Review Templates', description: 'Create and manage reusable migrated review forms for MCM, PR and PR + Skills Radar.', href: '/curriculum/library/review-templates', icon: 'ri-file-list-3-line', tone: 'primary' },
      { title: 'KSB Standards', description: 'Browse the published Skills England standards and their KSBs.', href: '/curriculum/standards', icon: 'ri-node-tree', tone: 'sky' },
      { title: 'Quiz Workspace', description: 'Create and edit quizzes connected to curriculum components.', href: '/curriculum/quiz-xml', icon: 'ri-question-answer-line', tone: 'amber' },
      { title: 'Knowledge Base', description: 'Upload programme books once and use them to generate questions from the right chapters.', href: '/curriculum/knowledge-base', icon: 'ri-book-2-line', tone: 'primary' },
      { title: 'Question Bank', description: 'Reuse assessment questions across quizzes and modules.', href: '/curriculum/question-bank', icon: 'ri-questionnaire-line', tone: 'sky' },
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

function StatCard({ label, value, icon, tone, loading }: { label: string; value: number; icon: string; tone?: 'amber'; loading: boolean }) {
  return (
    <div className="coach-metric-card">
      <div className="flex items-center gap-3">
        <span className={`flex h-10 w-10 items-center justify-center rounded-xl ${tone === 'amber' ? 'bg-amber-50 text-amber-700' : 'bg-primary-50 text-primary-700'}`}>
          <AppIcon className={`${icon} text-lg`} />
        </span>
        <div>
          <p className="text-[11px] font-bold uppercase tracking-wide text-foreground-400">{label}</p>
          <p className="mt-0.5 font-heading text-xl font-bold text-foreground-950">{loading ? '—' : value}</p>
        </div>
      </div>
    </div>
  );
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
