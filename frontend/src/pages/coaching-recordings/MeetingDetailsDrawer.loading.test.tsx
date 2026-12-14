import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { loadCoachingSession, type CoachingMeeting, type CoachingSessionDetails } from '@/api/coachingRecordings';
import { meetingQualityChecks } from '@/api/coachingQualityReviews';
import { prepareRecordingPlayback } from './recordingPlayback';
import type { EvidenceTab } from './location';
import MeetingDetailsDrawer from './MeetingDetailsDrawer';

vi.mock('@/api/coachingRecordings', () => ({
  loadCoachingSession: vi.fn(), invalidateCoachingPdfs: vi.fn(), invalidateCoachingDetails: vi.fn(),
  coachingRecordingUrl: () => '/recording/download', coachingEvidenceUrl: () => '/evidence/download',
}));
vi.mock('@/api/coachingQualityReviews', () => ({ meetingQualityChecks: vi.fn(), invalidateQualityReviews: vi.fn() }));
vi.mock('./recordingPlayback', () => ({ prepareRecordingPlayback: vi.fn() }));
vi.mock('./SavedMeetingEvidence', () => ({ default: () => null }));
vi.mock('./QualitySuggestion', () => ({ default: () => null }));
vi.mock('./QualityPdfActions', () => ({ default: () => null }));
vi.mock('./QualityReviewDialog', () => ({ default: () => null }));

const meeting: CoachingMeeting = {
  calendarEventId: 'meeting-one', coachEmail: 'coach@example.invalid', eventKey: 'booking-one',
  candidateEventKeys: [], learnerIds: ['1'], family: 'MCM', meetingId: 'a'.repeat(32),
  category: 'MCM', title: 'Synthetic meeting', startsAt: '2026-11-03T10:00:00Z', endsAt: '2026-11-03T11:00:00Z',
  phase: 'ended', match: 'matched', readyToAction: true,
  media: { state: 'ready', readyCount: 1, recordings: [{ id: 'file-one', state: 'ready' }] },
};
const details: CoachingSessionDetails = {
  eventKey: 'booking-one', partial: false, media: meeting.media,
  attendance: { state: 'available', reportCount: 1, rows: [{ name: 'Synthetic learner', role: 'attendee', status: 'attended' }] },
};
const props = { meeting, reference: 'synthetic-reference', timeZone: 'UTC', now: Date.parse('2026-11-03T12:00:00Z'),
  coachName: 'Synthetic coach', learnerNames: ['Synthetic learner'], onClose: vi.fn(), qualityEnabled: true };

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(loadCoachingSession).mockResolvedValue(details);
  vi.mocked(meetingQualityChecks).mockResolvedValue({ reviews: [], nextOffset: null });
  vi.mocked(prepareRecordingPlayback).mockResolvedValue({ url: '/recording/play', reference: 'renewed-reference' });
});

it('opens Overview without requesting hidden evidence, quality checks or video', () => {
  render(<MeetingDetailsDrawer {...props} />);
  expect(screen.getByRole('tabpanel', { name: 'Overview' })).toBeVisible();
  expect(loadCoachingSession).not.toHaveBeenCalled();
  expect(meetingQualityChecks).not.toHaveBeenCalled();
  expect(prepareRecordingPlayback).not.toHaveBeenCalled();
});

it('loads quality checks on the first visit and retains them without loading session evidence', async () => {
  render(<MeetingDetailsDrawer {...props} />);
  fireEvent.click(screen.getByRole('tab', { name: 'Quality check' }));
  expect(await screen.findByText('No quality check has been saved for this meeting yet.')).toBeVisible();
  expect(meetingQualityChecks).toHaveBeenCalledExactlyOnceWith(meeting.meetingId, expect.any(AbortSignal), 0);
  expect(loadCoachingSession).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('tab', { name: 'Overview' }));
  fireEvent.click(screen.getByRole('tab', { name: 'Quality check' }));
  expect(screen.getByText('No quality check has been saved for this meeting yet.')).toBeVisible();
  expect(meetingQualityChecks).toHaveBeenCalledOnce();
});

it('retains session data and the native video position across all visited tabs', async () => {
  const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  try {
    render(<MeetingDetailsDrawer {...props} />);
    fireEvent.click(screen.getByRole('tab', { name: 'Recording' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Play recording 1' }));
    const player = await screen.findByLabelText('Coaching recording player') as HTMLVideoElement;
    player.currentTime = 42;
    expect(loadCoachingSession).toHaveBeenCalledOnce();
    expect(meetingQualityChecks).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('tab', { name: 'Overview' }));
    expect(player).not.toBeVisible();
    expect(pause).toHaveBeenCalled();
    fireEvent.click(screen.getByRole('tab', { name: 'Quality check' }));
    await screen.findByText('No quality check has been saved for this meeting yet.');
    fireEvent.click(screen.getByRole('tab', { name: 'Attendance' }));
    expect(screen.getByRole('table', { name: 'Saved meeting attendance' })).toBeVisible();
    fireEvent.click(screen.getByRole('tab', { name: 'Recording' }));
    expect(screen.getByLabelText('Coaching recording player')).toBe(player);
    expect(player.currentTime).toBe(42);
    expect(player).toBeVisible();
    expect(loadCoachingSession).toHaveBeenCalledOnce();
    expect(prepareRecordingPlayback).toHaveBeenCalledOnce();
    expect(meetingQualityChecks).toHaveBeenCalledOnce();
  } finally { pause.mockRestore(); }
});

it.each(['recordings', 'attendance', 'transcript', 'analysis', 'quality'] as const)(
  'loads the requested %s deep link without visiting other panels', async (activeTab: EvidenceTab) => {
    render(<MeetingDetailsDrawer {...props} activeTab={activeTab} />);
    if (activeTab === 'quality') {
      await screen.findByText('No quality check has been saved for this meeting yet.');
      expect(loadCoachingSession).not.toHaveBeenCalled();
      expect(meetingQualityChecks).toHaveBeenCalledOnce();
    } else {
      await waitFor(() => expect(loadCoachingSession).toHaveBeenCalledOnce());
      expect(meetingQualityChecks).not.toHaveBeenCalled();
    }
    expect(prepareRecordingPlayback).not.toHaveBeenCalled();
  },
);

it('keeps a forbidden quality deep link on Overview without requesting protected panels', () => {
  render(<MeetingDetailsDrawer {...props} qualityEnabled={false} activeTab="quality" />);
  expect(screen.getByRole('tabpanel', { name: 'Overview' })).toBeVisible();
  expect(screen.queryByRole('tab', { name: 'Quality check' })).not.toBeInTheDocument();
  expect(loadCoachingSession).not.toHaveBeenCalled();
  expect(meetingQualityChecks).not.toHaveBeenCalled();
});

it('keeps an evidence error until the user retries without reading quality checks', async () => {
  vi.mocked(loadCoachingSession).mockRejectedValueOnce(new Error('Synthetic session failure'));
  render(<MeetingDetailsDrawer {...props} />);
  fireEvent.click(screen.getByRole('tab', { name: 'Attendance' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Synthetic session failure');
  fireEvent.click(screen.getByRole('tab', { name: 'Overview' }));
  fireEvent.click(screen.getByRole('tab', { name: 'Attendance' }));
  expect(loadCoachingSession).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('button', { name: 'Retry details' }));
  await screen.findByRole('table', { name: 'Saved meeting attendance' });
  expect(loadCoachingSession).toHaveBeenCalledTimes(2);
  expect(meetingQualityChecks).not.toHaveBeenCalled();
});

it('pauses pending detail checks while evidence is hidden and resumes on return', async () => {
  vi.useFakeTimers();
  const view = render(<MeetingDetailsDrawer {...props} />);
  try {
    vi.mocked(loadCoachingSession).mockResolvedValue({ ...details,
      attendance: { state: 'pending', reportCount: 0, rows: [] } });
    fireEvent.click(screen.getByRole('tab', { name: 'Recording' }));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(loadCoachingSession).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('tab', { name: 'Overview' }));
    await act(async () => { await vi.advanceTimersByTimeAsync(60000); });
    expect(loadCoachingSession).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('tab', { name: 'Attendance' }));
    await act(async () => { await vi.advanceTimersByTimeAsync(20000); });
    expect(loadCoachingSession).toHaveBeenCalledTimes(2);
  } finally { view.unmount(); vi.useRealTimers(); }
});
