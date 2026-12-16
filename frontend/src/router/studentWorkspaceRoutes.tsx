import type { RouteObject } from 'react-router-dom';
import { lazyRoute } from './lazyRoute';
import { STUDIO_PREVIEW_ENABLED } from '@/features/learner-studio/studioModel';

const StudentHome = lazyRoute(() => import('../pages/learner/home/page'));
const LearnerDashboard = lazyRoute(() => import('../pages/workspace/learner/page'));
const StudioPreview = lazyRoute(() => import('../features/learner-studio/StudioPreviewPage'));
const StudioModuleEntry = lazyRoute(() => import('../features/learner-studio/StudioModuleEntry'));

// The workspace entry is the landing page. The full console is an explicit
// destination reached through its Dashboard action, including staff previews.
export const studentWorkspaceRoutes: RouteObject[] = [
  ...(STUDIO_PREVIEW_ENABLED ? [{ path: '/learner/studio-preview/*', element: <StudioPreview /> }] : []),
  ...(STUDIO_PREVIEW_ENABLED ? [{ path: '/learner/studio/module/:moduleId', element: <StudioModuleEntry /> }] : []),
  { path: '/workspace/learner', element: <StudentHome /> },
  { path: '/learner/home', element: <StudentHome /> },
  { path: '/workspace/learner/:kind/:id', element: <StudentHome /> },
  { path: '/workspace/learner/dashboard', element: <LearnerDashboard /> },
  { path: '/workspace/learner/dashboard/:kind/:id', element: <LearnerDashboard /> },
  { path: '/workspace/learner/:kind/:id/dashboard', element: <LearnerDashboard /> },
];
