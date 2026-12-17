import { InclusionSignIn } from '@/components/InclusionSignIn';
import { BrowserRouter } from 'react-router-dom';
import { SafeguardingSignIn } from '@/components/SafeguardingSignIn';
import { AuthProvider } from '@/hooks/useAuth';
import { AiSettingsProvider } from '@/hooks/useAiSettings';
import { ToastProvider } from '@/hooks/useToast';
import { ToastContainer } from '@/components/feature/ToastContainer';
import { AppRoutes } from '@/router';
import { ThemeProvider } from '@/hooks/useTheme';
import { AnnouncementBanner } from '@/components/feature/AnnouncementBanner';
import { lazy, Suspense } from 'react';
import { GuidanceContinuity } from '@/features/studio/ai/GuidanceContinuity';

const MonthlyLearnerUnsubscribePage = lazy(() => import('@/pages/monthly-learner-unsubscribe/page'));

export default function App() {
  // This emailed public page must render even when the LMS session service is
  // unavailable. It has no account data and submits only through its own API.
  if (window.location.pathname === '/unsubscribe/monthly-learner-resources') {
    return <Suspense fallback={<main aria-busy="true">Opening your email preferences…</main>}>
      <MonthlyLearnerUnsubscribePage />
    </Suspense>;
  }

  return (
    <ThemeProvider>
      <AnnouncementBanner />
      <BrowserRouter basename={__BASE_PATH__}>
        <ToastProvider>
          <AiSettingsProvider>
            <AuthProvider>
              <GuidanceContinuity><InclusionSignIn><SafeguardingSignIn><AppRoutes /></SafeguardingSignIn></InclusionSignIn></GuidanceContinuity>
              <ToastContainer />
            </AuthProvider>
          </AiSettingsProvider>
        </ToastProvider>
      </BrowserRouter>
    </ThemeProvider>
  );
}
