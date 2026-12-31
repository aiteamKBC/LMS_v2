import { useEffect } from 'react';

import { TUTOR_DASHBOARD_URL } from './tutorDashboard';

export function TutorWorkspaceRedirect({
  redirect = (url: string) => window.location.assign(url),
}: { redirect?: (url: string) => void }) {
  useEffect(() => {
    redirect(TUTOR_DASHBOARD_URL);
  }, [redirect]);

  return null;
}
