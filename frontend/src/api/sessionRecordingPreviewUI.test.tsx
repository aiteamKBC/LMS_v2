import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { loadSessionResult, resolveRecordingUrl } from './sessionResults';
import RecordingItem from '@/pages/curriculum/recordings/components/RecordingItem';
import type { Lecture, Recording } from '@/pages/curriculum/recordings/types';

vi.mock('@/api/sessionResults', async original => ({
  ...await original<typeof import('./sessionResults')>(),
  loadSessionResult: vi.fn(), resolveRecordingUrl: vi.fn(),
}));

afterEach(() => { cleanup(); vi.resetAllMocks(); });

it('retries a failed preview while retaining the already loaded recording details', async () => {
  const recording: Recording = { id: 'R', label: 'Recording', status: 'ready', source: {
    id: 'R', seriesId: 'S', occurrenceId: 'O', sessionNumber: 2, startsAt: '2026-10-14T08:00:00Z',
    recordedAt: '2026-10-14T08:00:00Z', endsAt: '2026-10-14T10:00:00Z', state: 'ready', status: 'available',
    duplicateCount: 0, hiddenFromLearners: false,
  } };
  const lecture: Lecture = { id: 'M:O', moduleId: 'M', seriesId: 'S', occurrenceId: 'O', sessionNumber: 2,
    title: 'Synthetic lecture', date: '2026-10-14', startTime: '09:00', endTime: '11:00',
    programme: 'Level 4', cohort: 'October', group: 'A', module: 'Data', week: 2, weekTitle: 'Introduction',
    archived: false, programmeActive: true, status: 'ready', recordings: [recording] };
  vi.mocked(loadSessionResult).mockResolvedValue({ sessions: [{ id: 'O', seriesId: 'S', sessionNumber: 2,
    startsAt: '2026-10-14T08:00:00Z', endsAt: '2026-10-14T10:00:00Z', state: 'completed', reportReady: true,
    artifacts: [{ id: 'R', type: 'recording', state: 'ready' }],
  }] });
  vi.mocked(resolveRecordingUrl).mockRejectedValueOnce(new Error('The video preview timed out.'))
    .mockResolvedValueOnce('https://storage.invalid/saved-video');
  render(<RecordingItem lecture={lecture} recording={recording} isPlaying onPlay={vi.fn()} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('preview timed out');
  fireEvent.click(screen.getByRole('button', { name: 'Retry video' }));
  expect(await screen.findByLabelText(lecture.title)).toHaveAttribute('src', 'https://storage.invalid/saved-video');
  expect(resolveRecordingUrl).toHaveBeenCalledTimes(2);
  expect(loadSessionResult).toHaveBeenCalledTimes(1);
});
