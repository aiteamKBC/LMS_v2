import { StudioGuidanceProvider } from '../ai/GuidanceProvider';
﻿import { useCallback, useEffect, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { Menu } from 'lucide-react';
import { ExplicitDialogDismissal } from '@/components/feature/DialogDismissalPolicy';
import { ActivityDialogPresentation } from '@/components/feature/ActivityDialogPresentation';
import { useAuth } from '@/hooks/useAuth';
import { rememberLearningViewSelection } from '@/features/learning-view/session';
import { studioPageForPath } from '../shared/navigation';
import { StudioRemindersProvider } from '../reminders/StudioRemindersProvider';
import { StudioCoachingProvider } from '../coaching/StudioCoachingProvider';
import { StudioRouteContent } from './StudioRouteContent';
import { StudioAccountMenu } from './StudioAccountMenu';
import { StudioLearningProvider } from '../lovable/StudioLearningProvider';
import { StudioWeekMenu } from '../lovable/StudioWeekMenu';
import { useReferenceStudio } from '../lovable/context';
import { studioSelectedWeek, studioDisplayWeekNumber } from '../learning/model';
import tokens from '../shared/studioTokens.module.css';
import '../lovable/reference.css';
import '../lovable/integration.css';
import { StudioPenCursor } from '../cursor/StudioPenCursor';
import '../assessment/completionRecovery.css';
import { StudioAI } from '../ai/StudioAI';
import { StudioEligibilityGate } from '@/features/learning-view/StudioEligibilityGate';

export default function StudioLayout() {
  return <StudioEligibilityGate><EligibleStudioLayout /></StudioEligibilityGate>;
}

function EligibleStudioLayout() {
  const { auth } = useAuth();
  const { kind, learnerId } = useParams();
  const scope = `${auth.account?.id}:${kind ?? ''}:${learnerId ?? ''}`;
  return <ActivityDialogPresentation.Provider value="studio"><ExplicitDialogDismissal.Provider value={true}><StudioGuidanceProvider key={scope}><StudioCoachingProvider><StudioRemindersProvider>
    <StudioLearningProvider><StudioWorkspace /></StudioLearningProvider>
  </StudioRemindersProvider></StudioCoachingProvider></StudioGuidanceProvider></ExplicitDialogDismissal.Provider></ActivityDialogPresentation.Provider>;
}

function StudioWorkspace() {
  const { auth, logout } = useAuth();
  const account = auth.account;
  const { weekly, learningRoute, requestMenu } = useReferenceStudio();
  const location = useLocation();
  const navigate = useNavigate();
  const { kind, learnerId } = useParams();
  const [menuOpen, setMenuOpen] = useState(false);
  const pagePath = kind && learnerId ? location.pathname.replace(`/studio/${kind}/${learnerId}`, '/studio') : location.pathname;
  const page = studioPageForPath(pagePath);
  const selected = weekly.real && studioSelectedWeek(weekly.real);
  const moduleTitle = weekly.real?.modules.find(module => module.id === selected?.moduleId)?.title;
  useEffect(() => {
    if (account?.role === 'learner') rememberLearningViewSelection(account.id, 'studio');
  }, [account?.id, account?.role]);
  useEffect(() => { setMenuOpen(false); requestMenu(false); }, [location.pathname, requestMenu]);
  const switchToTab = useCallback(() => {
    if (account) rememberLearningViewSelection(account.id, 'tab');
    navigate(kind && learnerId ? `/workspace/learner/${kind}/${learnerId}` : '/learner/home');
  }, [account, kind, learnerId, navigate]);
  const openMenu = () => { requestMenu(); setMenuOpen(true); };
  const closeMenu = () => { requestMenu(false); setMenuOpen(false); };
  const initials = (account?.displayName || 'Learner').trim().split(/\s+/).slice(0, 2).map(part => part[0]).join('').toUpperCase();
  const Content = learningRoute ? 'div' : 'main';
  return <div data-studio-shell data-studio-page={page.id} className={`${tokens.theme} studio-lovable studio-workspace`}>
    <StudioPenCursor />
    <a className="studio-skip-link" href="#studio-main-content">Skip to Studio content</a>
    <header aria-label="Studio workspace" className="studio-workspace-heading sticky top-0 z-40 border-b border-border/60 bg-background/80 backdrop-blur-md">
      <div className="mx-auto flex max-w-7xl items-center gap-3 px-4 py-3 sm:px-6">
        <button className="grid h-10 w-10 shrink-0 place-items-center rounded-full border bg-card" aria-label="Open Studio navigation" aria-haspopup="dialog" aria-expanded={menuOpen} onClick={openMenu}><Menu size={20} /></button>
        <div className="min-w-0 flex-1"><p className="truncate font-display text-lg font-semibold leading-tight">LMS Studio</p><p className="truncate text-xs text-muted-foreground">{learningRoute ? selected ? `${moduleTitle ?? ''} · Week ${String(studioDisplayWeekNumber(selected)).padStart(2, '0')}` : 'Your learning week' : page.label}</p></div>
        <StudioAccountMenu name={account?.displayName || 'Learner'} initials={initials} onOpen={closeMenu} onSwitchToTab={switchToTab} onLogout={logout} />
      </div>
    </header>
    <Content id="studio-main-content" tabIndex={-1} className={learningRoute ? '' : 'studio-other-page'}><StudioRouteContent /></Content>
    {menuOpen && <StudioWeekMenu onClose={closeMenu} />}
    <StudioAI />
  </div>;
}
