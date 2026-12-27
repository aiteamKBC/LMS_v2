import { useEffect, useState } from 'react';
import { loadCoachLearners } from '@/api/coachingRecordings';
import { CalendarEventDialog } from '@/components/feature/CalendarEventDialog';
import { LearnerReviewTimelineDialog } from '../../shared/LearnerReviewTimelineDialog';
import type { OutlookMeeting, OutlookReviewLinkPurpose } from '../outlookCalendar';

type Learner = { id: string; name: string };

interface Props {
  coachEmail: string;
  viewingAsCoach: boolean;
  meeting: OutlookMeeting;
  dateLabel: string;
  onClose: () => void;
  onLinked: (purpose: OutlookReviewLinkPurpose) => void;
}

export function LinkOutlookMeetingDialog({ coachEmail, viewingAsCoach, meeting, dateLabel, onClose, onLinked }: Props) {
  const [learners, setLearners] = useState<Learner[] | null>(null);
  const [selected, setSelected] = useState<Learner | null>(null);
  const [search, setSearch] = useState('');
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      setError('');
      setLearners(null);
      const roster = new Map<string, Learner>();
      let offset: number | null = 0;
      try {
        do {
          const page = await loadCoachLearners({ coachEmail, start: meeting.day, end: meeting.day, timeZone: 'Europe/London', offset }, controller.signal);
          if (controller.signal.aborted) return;
          page.learners.forEach(({ id, name }) => roster.set(id, { id, name }));
          offset = page.coverage.nextOffset;
        } while (offset !== null);
        setLearners([...roster.values()].sort((a, b) => a.name.localeCompare(b.name)));
      } catch {
        if (!controller.signal.aborted) setError('Your caseload could not be loaded.');
      }
    }
    void load();
    return () => controller.abort();
  }, [coachEmail, meeting.day, retry]);

  if (selected) return <LearnerReviewTimelineDialog key={selected.id}
    learnerId={selected.id} learnerName={selected.name}
    initialCategory={meeting.category === 'PR' ? 'progress-review' : 'mcr'} initialEventId=""
    viewingAsCoach={viewingAsCoach} onEventUpdated={() => {}} outlookMeeting={meeting}
    onChangeLearner={() => setSelected(null)} onClose={onClose} onLinked={onLinked} />;

  const term = search.trim().toLocaleLowerCase();
  const matches = learners?.filter(learner => learner.name.toLocaleLowerCase().includes(term) || learner.id === term);
  return <CalendarEventDialog contextLabel="Link Outlook meeting" title="Choose a learner" onClose={onClose}>
    <div className="mb-4 rounded-xl bg-background-50 px-4 py-3">
      <p className="break-words font-semibold text-foreground-900">{meeting.title}</p>
      <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-foreground-600">
        <span>{dateLabel} · {meeting.clock} UK time</span>
        {meeting.meetingLink && <a className="whitespace-nowrap font-semibold text-primary-700 underline" href={meeting.meetingLink} target="_blank" rel="noreferrer">Join Teams</a>}
      </p>
    </div>
    <input type="search" aria-label="Search your learners" placeholder="Search your learners" data-dialog-initial-focus
      value={search} onChange={e => setSearch(e.target.value)}
      className="mb-2 w-full rounded-lg border border-foreground-200 px-3 py-2 text-sm focus-visible:outline-primary-500" />
    {error ? <div role="alert" className="flex items-center gap-3 p-3 text-sm">{error}
      <button type="button" className="font-semibold text-primary-700 underline" onClick={() => setRetry(value => value + 1)}>Retry</button>
    </div> : !matches ? <p role="status" className="p-3 text-sm">Loading your caseload…</p>
      : matches.length === 0 ? <p role="status" className="p-3 text-sm">{term ? 'No matching learners.' : 'Your caseload is empty.'}</p>
      : <ul aria-label="Choose a learner to open their review timeline" className="max-h-72 divide-y divide-background-200 overflow-y-auto">
        {matches.map(learner => <li key={learner.id}>
          <button type="button" className="flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-sm hover:bg-primary-50 focus-visible:outline-primary-500"
            onClick={() => setSelected(learner)}>
            <span className="min-w-0 flex-1 break-words font-semibold">{learner.name}</span>
            <span className="text-xs text-foreground-500">ID {learner.id}</span>
            <span aria-hidden="true" className="text-primary-600">›</span>
          </button>
        </li>)}
      </ul>}
  </CalendarEventDialog>;
}
