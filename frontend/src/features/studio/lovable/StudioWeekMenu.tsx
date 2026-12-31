import { StudioLoading } from '../shared/StudioLoading';
import { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useWeeklyLearning } from '@/hooks/useWeeklyLearning';
import type { WeeklyLearningDetail } from '@/api/weeklyLearning';
import { weeklyPresentationHome } from '../home/weeklyPresentationRead';
import { studioSelectedWeek, studioWeekHref } from '../learning/model';
import { useReferenceStudio } from './context';
import { StudioDialog } from './StudioDialog';
import { Topo } from './Art';
import { ProgressBar } from './common';
import { partitionHomeResources } from '../home/weeklyResources';
import { assignedWeeklyPoster } from '../home/weeklyPoster';
import { requiredWeekProgress } from './requiredWeekProgress';

export function StudioWeekMenu({ onClose }: { onClose: () => void }) {
  const { identity, navigation: currentPlan } = useReferenceStudio();
  const plan = currentPlan.real;
  const { kind, learnerId } = useParams();
  const calendarPath = kind && learnerId ? `/studio/${kind}/${learnerId}/calendar` : '/studio/calendar';
  return <StudioDialog title="Modules & weeks" onClose={onClose} drawer>
    <header className="relative overflow-hidden bg-brand-deep px-6 py-7 text-left text-primary-foreground">
      <div className="pattern-grid-light absolute inset-0" aria-hidden="true" /><Topo className="absolute -right-20 -top-24 h-72 w-72" stroke="var(--paper)" opacity={0.18} />
      <p className="relative text-xs font-semibold text-quiz">LMS Studio</p><h2 className="relative font-display text-3xl font-medium text-primary-foreground">Modules &amp; weeks</h2>
    </header>
    <nav className="px-4 pt-4" aria-label="Studio pages">
      <Link to={calendarPath} onClick={onClose} className="block rounded-md px-4 py-3 hover:bg-sage">Calendar</Link>
    </nav>
    <nav className="space-y-3 p-4" aria-label="Assigned modules and weeks">
      {currentPlan.loading && !plan && <StudioLoading compact label="Loading modules…" />}
      {currentPlan.loadError && <p role="alert">{currentPlan.loadError} <button onClick={currentPlan.refresh}>Retry</button></p>}
      {!currentPlan.loading && !currentPlan.loadError && !plan?.modules.length && <p>No modules are available in your learning plan.</p>}
      {plan?.modules.map(module => <StudioModule key={`${identity?.kind}:${identity?.id}:${module.id}`} module={module} home={plan} onClose={onClose} />)}
    </nav>
  </StudioDialog>;
}

function StudioModule({ module, home, onClose }: {
  module: WeeklyLearningDetail['modules'][number]; home: WeeklyLearningDetail; onClose: () => void;
}) {
  const { identity, weekly, points } = useReferenceStudio();
  const isCurrent = studioSelectedWeek(home)?.moduleId === module.id;
  const [expanded, setExpanded] = useState(isCurrent);
  const opened = weekly.real && studioSelectedWeek(weekly.real)?.moduleId === module.id ? weekly.real : null;
  // Home already owns the current rail. Fetch another module only when opened,
  // explicitly retaining its selection instead of reverting to the current module.
  const requested = useWeeklyLearning(identity?.kind ?? null, identity?.id, expanded && !isCurrent && !opened,
    module.id, expanded, true, false, weeklyPresentationHome);
  const plan = isCurrent ? home : opened ?? requested.real;
  const weeks = plan?.weeks.filter(week => week.moduleId === module.id) ?? [];
  const selected = weekly.real && studioSelectedWeek(weekly.real);
  const partition = selected && opened?.selectedWeek
    ? partitionHomeResources(selected, opened.selectedWeek, points?.data ?? null) : null;
  const openedProgress = opened?.showRequiredActivitiesOnly && opened.requiredActivityProgress
    ? opened.requiredActivityProgress.progress : opened?.selectedWeek && partition
    ? requiredWeekProgress(opened.selectedWeek, [...partition.groups, ...partition.caseStudies], assignedWeeklyPoster(opened.selectedWeek)?.componentId).progress : null;
  const navigate = useNavigate();
  return <section className="border-b pb-2">
          <button onClick={() => setExpanded(value => !value)} aria-expanded={expanded} className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left">
            <span className="min-w-0"><span className="block font-display text-xl">{module.title}</span>{weeks.length > 0 && <span className="text-xs text-muted-foreground">{weeks.length} weeks</span>}</span><ChevronDown className={`h-4 w-4 shrink-0 transition ${expanded ? 'rotate-180' : ''}`} />
          </button>
          {expanded && <div>
            {!isCurrent && requested.loading && !plan && <StudioLoading compact label="Loading weeks…" />}
            {!isCurrent && !opened && requested.loadError && <p role="alert" className="px-4">{requested.loadError} <button onClick={requested.refresh}>Retry</button></p>}
            {plan && !weeks.length && <p className="px-4 text-sm text-muted-foreground">No weeks are available for this module.</p>}
            <ul className="space-y-1 px-2 pb-2">
            {weeks.map(week => { const active = selected?.moduleId === week.moduleId && selected.id === week.id;
              const progress = active && openedProgress != null ? openedProgress : week.progress;
              return <li key={week.id}><button
              aria-current={active ? 'page' : undefined} onClick={() => { navigate(studioWeekHref(week)); onClose(); window.scrollTo({ top: 0 }); }}
              className={`w-full rounded-md px-3 py-2.5 text-left transition ${active ? 'bg-forest text-primary-foreground' : 'hover:bg-sage'}`}>
              <span className="flex items-baseline justify-between gap-2"><span className="min-w-0 text-sm"><span className="mr-2 font-display text-base">{String(week.weekNumber).padStart(2, '0')}</span>{week.title}</span><span className="shrink-0 text-xs font-semibold">{progress}%</span></span>
              <span className="mt-1.5 flex items-center gap-2"><ProgressBar value={progress} className={`h-1 ${active ? 'bg-primary-foreground/25' : ''}`} tone={active ? 'bg-primary-foreground' : 'bg-primary'} /><span className="shrink-0 text-xs">{active ? 'Selected' : week.status}</span></span>
            </button></li>; })}
          </ul></div>}
        </section>;
}
