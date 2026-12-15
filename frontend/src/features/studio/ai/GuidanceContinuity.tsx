import { useEffect, useRef, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useLocation } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { StudioGuidanceProvider } from './GuidanceProvider';
import { guidanceTarget, highlightGuidanceTarget, useScreenGuidance } from './guidance';
import { ScreenGuidance } from './ScreenGuidance';
import './studioAI.css';

/** Retains an explicitly started Studio guide on the existing Logs / Reviews routes.
 * Ordinary Tab View has no active guide and renders no additional UI. */
export function GuidanceContinuity({ children }: { children: ReactNode }) {
  const { auth } = useAuth();
  const account = auth.account;
  const { pathname } = useLocation();
  const previewScope = account?.role !== 'learner' ? pathname.match(/^\/studio\/(commercial|apprenticeship)\/([^/]+)/)?.slice(1) : null;
  const scope = JSON.stringify([account?.id, account?.role, account?.subjectId, account?.learnerType, previewScope]);
  return <StudioGuidanceProvider key={scope} externalAllowed={account?.role === 'learner'}>{children}<ContinuedGuide /></StudioGuidanceProvider>;
}

function ContinuedGuide() {
  const { pathname } = useLocation();
  const { auth } = useAuth();
  const guide = useScreenGuidance();
  const cleanup = useRef<(() => void) | null>(null);
  useEffect(() => () => cleanup.current?.(), [guide.active?.step, guide.context?.routeKey]);
  if (auth.account?.role !== 'learner' || !guide.context?.workflow || !/^\/learner\/(monthly-logs|progress-reviews)(?:\/|$)/.test(pathname)) return null;
  const show = (id: string) => {
    if (!guide.active?.actions.some(action => action.target === id && action.enabled !== false)) return;
    const target = guidanceTarget(id);
    if (!target) return;
    cleanup.current?.();
    cleanup.current = highlightGuidanceTarget(target);
  };
  const host = guide.currentScreen?.host ? guidanceTarget(guide.currentScreen.host) : null;
  return createPortal(<div className="studio-ai-root studio-ai-guide"><ScreenGuidance onShow={show} /></div>, host ?? document.body);
}
