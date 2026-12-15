import { Link } from 'react-router-dom';
import { useScreenGuidance } from './guidance';

export function ScreenGuidance({ onShow, compact = false }: { onShow: (target: string) => void; compact?: boolean }) {
  const { context, currentScreen, active, next, title } = useScreenGuidance();
  if (!context || (compact && !context.workflow)) return null;
  return <section aria-label="Current screen guidance" className="rounded-xl border border-primary/30 bg-card p-4 text-sm shadow-sm">
    <div className="flex items-start justify-between gap-2">
      <p className="text-xs font-semibold uppercase tracking-wider text-primary">{context.workflow ? title : 'Current screen'}</p>
      {context.workflow && <button type="button" className="shrink-0 text-xs underline" onClick={context.stop}>End guidance</button>}
    </div>
    <p className="mt-2 font-semibold">{currentScreen?.page ?? context.page}{currentScreen?.dialog ? ` · ${currentScreen.dialog}` : ''}</p>
    <p className="mt-1 text-xs text-muted-foreground">{currentScreen?.step ?? 'Choose an available workflow'}{currentScreen ? ` · ${currentScreen.state}` : ''}</p>
    {!compact && <p className="mt-1 break-all text-xs text-muted-foreground">{context.route}</p>}
    {context.workflow && <>
      {!context.screens.some(screen => screen.workflow === context.workflow) && !currentScreen?.dialog && context.externalAllowed && (context.workflow === 'monthly-logs' || context.workflow === 'progress-reviews') && <Link
        className="mt-3 inline-block rounded-lg border px-3 py-2 font-semibold text-primary" to={`/learner/${context.workflow}`}>Open {title}</Link>}
      <p className="mt-3 leading-relaxed">{next?.instruction ?? (active?.workflow === context.workflow && active.state === 'complete'
        ? 'This workflow is complete. You can review the saved result.'
        : active?.state === 'loading' ? 'Wait for the existing page to finish loading.'
          : 'No next control is registered on this screen. Use the existing navigation or Back / Close control to reach this workflow; guidance will resume there.')}</p>
      {!!active?.errors?.length && <ul className="mt-2 list-inside list-disc text-xs">{active.errors.map(error => <li key={error}>{error}</li>)}</ul>}
      {!!active?.actions.some(action => action.required) && !compact && <p className="mt-2 text-xs text-muted-foreground">Required here: {active.actions.filter(action => action.required).map(action => action.label).join(', ')}</p>}
      {next && <button type="button" disabled={next.enabled === false} onClick={() => onShow(next.target)} className="mt-3 rounded-lg border border-primary/30 px-3 py-2 font-semibold text-primary disabled:opacity-50">Show Me: {next.label}</button>}
      <p className="mt-2 text-xs text-muted-foreground">{active?.workflow === context.workflow && active.state === 'complete' ? 'Saved state confirmed by the existing page.' : 'Waiting for you to use the page. Guidance never fills or submits work.'}</p>
    </>}
  </section>;
}
