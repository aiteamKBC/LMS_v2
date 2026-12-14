import { StudioActivityNavigation, StudioAdjacentActivities } from '../shared/StudioActivityNavigation';
import type { ReactNode } from 'react';
import { ClipboardCheck, NotebookPen } from 'lucide-react';
import type { StudioReadingNavigation } from '../reading/StudioReadingRoom';

export const assessmentAction = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-[var(--studio-content-ink)] bg-[var(--studio-content-ink)] px-4 py-3 text-sm font-bold text-[var(--studio-on-accent)] disabled:cursor-not-allowed disabled:opacity-50';

/** Presentation shared by the two canonical assessment experiences. */
export function StudioAssessmentFrame({ title, type, navigation, navigationEnabled = true, children }: {
  title: string; type: 'Quiz' | 'Reflection'; navigation: StudioReadingNavigation;
  navigationEnabled?: boolean; children: ReactNode;
}) {
  const Icon = type === 'Quiz' ? ClipboardCheck : NotebookPen;
  return <div data-studio-tone={type === 'Quiz' ? 'assessment' : 'reflection'} className="mx-auto max-w-6xl space-y-5 text-[var(--studio-text)]">
    {navigationEnabled && <StudioActivityNavigation navigation={navigation} />}
    <section aria-label={`Studio ${type.toLowerCase()}`} className="min-w-0 overflow-hidden rounded-3xl border border-[var(--studio-border)] bg-[var(--studio-surface)] shadow-sm">
      <header className="flex items-center gap-4 border-b border-[var(--studio-border)] p-5 sm:p-7">
        <span className="grid h-12 w-12 shrink-0 place-items-center rounded-2xl bg-[var(--studio-content-surface)]"><Icon size={24} aria-hidden="true" /></span>
        <div className="min-w-0"><p className="mb-1 text-xs font-bold uppercase tracking-widest text-[var(--studio-text-muted)]">{type}</p>
          <h1 className="break-words text-2xl font-bold leading-tight sm:text-3xl">{title}</h1></div>
      </header>
      <div className="min-w-0 p-3 sm:p-5 [&_.card-premium]:shadow-none [&&&_.bg-primary-600]:!bg-[var(--studio-content-ink)] [&&&_.bg-primary-600]:!text-[var(--studio-on-accent)] [&&&_.bg-primary-600]:!shadow-none [&_.bg-emerald-600]:bg-[var(--studio-sage-surface)] [&_.bg-emerald-600]:text-[var(--studio-sage-ink)] [&_.bg-emerald-100]:bg-[var(--studio-sage-surface)] [&_.bg-purple-100]:bg-[var(--studio-content-surface)] [&_.text-purple-500]:text-[var(--studio-content-ink)] [&_.text-purple-600]:text-[var(--studio-content-ink)] [&_.bg-gradient-to-br]:bg-none [&_input]:max-w-full [&_textarea]:max-w-full">{children}</div>
    </section>
    {navigationEnabled && <StudioAdjacentActivities navigation={navigation} />}
  </div>;
}
