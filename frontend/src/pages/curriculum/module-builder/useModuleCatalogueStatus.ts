import { useEffect, useState } from 'react';
import { useLiveRefresh } from '@/hooks/useRefreshOnReturn';
import { fetchCurriculumTeamsMeetingSummaries, type CurriculumTeamsMeetingSummary } from '@/lib/curriculumApi';
import { useCatalogueActivity } from './useCatalogueActivity';

export function useModuleCatalogueStatus(refreshKey: string, accountScope: string, editing: boolean) {
  // The editor and catalogue share a mounted page. Recheck both dates and
  // counts on return, even when removing a session left the run dates unchanged.
  const activity = useCatalogueActivity(editing ? '' : refreshKey, accountScope, { revalidateOnMount: true });
  const [summary, setSummary] = useState<{ scope: string; rows: CurriculumTeamsMeetingSummary[]; error: string }>();
  const [revision, setRevision] = useState(0);
  const reloadMeetings = () => setRevision(value => value + 1);
  useLiveRefresh(reloadMeetings, { enabled: !editing });
  useEffect(() => {
    if (editing) return;
    const controller = new AbortController();
    fetchCurriculumTeamsMeetingSummaries(controller.signal, { revalidate: true })
      .then(rows => {
        if (!controller.signal.aborted) setSummary({ scope: accountScope, rows, error: '' });
      })
      .catch(() => {
        if (!controller.signal.aborted) setSummary(previous => ({
          scope: accountScope,
          rows: previous?.scope === accountScope ? previous.rows : [],
          error: 'Teams session counts could not be refreshed.',
        }));
      });
    return () => controller.abort();
  }, [accountScope, editing, revision]);

  const current = summary?.scope === accountScope ? summary : undefined;
  return { activity, teamsMeetings: current?.rows ?? [], meetingsError: current?.error, reloadMeetings };
}
