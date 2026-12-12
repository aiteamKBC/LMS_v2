import { Component, Suspense, useEffect, useState, type ErrorInfo, type ReactNode } from 'react';
import { LoaderCircle } from 'lucide-react';
import { Outlet, useLocation } from 'react-router-dom';

/** Route chunks and rendering errors belong to main, below the persistent shell. */
export function StudioRouteContent() {
  const { pathname, search } = useLocation();
  const route = pathname + search;
  return <StudioContentErrorBoundary route={route}>
    <Suspense fallback={<StudioRouteLoading key={route} />}><Outlet /></Suspense>
  </StudioContentErrorBoundary>;
}

function StudioRouteLoading() {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setSlow(true), 15_000);
    return () => window.clearTimeout(timer);
  }, []);
  return <section className="rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-6">
    <p role="status" className="flex items-center gap-3 text-sm text-[var(--studio-text-muted)]">
      <LoaderCircle size={18} className="shrink-0 animate-spin motion-reduce:animate-none" aria-hidden="true" />
      {slow ? 'This page is taking longer than usual.' : 'Loading Studio content…'}
    </p>
    {slow && <><p className="mt-3 text-sm text-[var(--studio-text-muted)]">You can open another Studio page or reload to try again.</p><ReloadButton /></>}
  </section>;
}

function ReloadButton() {
  return <button type="button" onClick={() => window.location.reload()}
    className="mt-4 min-h-11 rounded-xl border border-[var(--studio-border)] bg-[var(--studio-brand-surface)] px-4 text-sm font-semibold text-[var(--studio-accent-ink)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--studio-focus)]">
    Reload this page
  </button>;
}

class StudioContentErrorBoundary extends Component<{ route: string; children: ReactNode }, { route: string; error: Error | null }> {
  state = { route: this.props.route, error: null as Error | null };
  static getDerivedStateFromProps(props: { route: string }, state: { route: string }) {
    return props.route !== state.route ? { route: props.route, error: null } : null;
  }
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error, info: ErrorInfo) { console.error('Studio content could not render', error, info.componentStack); }
  render() {
    if (!this.state.error) return this.props.children;
    return <section role="alert" className="rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-6">
      <h1 className="text-lg font-semibold">This Studio page could not open</h1>
      <p className="mt-2 text-sm text-[var(--studio-text-muted)]">Reload to try again, or use the Studio navigation to open another page.</p>
      <ReloadButton />
    </section>;
  }
}
