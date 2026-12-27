import type { ComponentProps } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CombinedStudentMaterial } from './CombinedStudentMaterial';
import type { SubjectEntry } from './learningSummary';
import type { StudentMaterial } from './StudentMaterial';

vi.mock('./DeferredStudentMaterial', async () => {
  const { StudentMaterial: Reading } = await import('./StudentMaterial');
  return {
    DeferredStudentMaterial: (props: ComponentProps<typeof StudentMaterial>) => props.readingOnly
      ? <Reading {...props} />
      : <span>{props.active && !props.readOnly ? 'Quiz active' : 'Quiz inactive'}</span>,
  };
});

const common = { title: 'Example', position: 1, schedule: { date: null }, completed: false };
const pair: SubjectEntry = {
  ...common, id: 'material:12', category: 'Reading + Quiz',
  legacy: { group_id: 5, source_activity_id: 12, catalogue_kind: 'material' } as SubjectEntry['legacy'],
  pairedQuiz: { ...common, id: 'quiz:12', category: 'Quiz',
    legacy: { group_id: 5, source_activity_id: 12, catalogue_kind: 'quiz' } as SubjectEntry['legacy'] },
};

function open(status: number, code: string, readOnly = false) {
  const request = vi.fn(async () => new Response(JSON.stringify({
    error: status === 403 ? 'Access denied' : 'No separate reading is attached to this quiz.', code,
  }), { status, headers: { 'Content-Type': 'application/json' } }));
  vi.stubGlobal('fetch', request);
  const onProgress = vi.fn();
  render(<CombinedStudentMaterial entry={pair} kind="commercial" learnerId="7"
    readOnly={readOnly} onProgress={onProgress} />);
  return { request, onProgress };
}

afterEach(() => vi.unstubAllGlobals());

describe('legacy quiz without a separate reading', () => {
  it('offers the exact quiz without automatically activating it or changing completion', async () => {
    const { onProgress, request } = open(404, 'quiz_without_reading');
    const button = await screen.findByRole('button', { name: 'Open quiz' });
    expect(screen.getByText('Quiz inactive')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.click(button);
    expect(screen.getByText('Quiz active')).toBeVisible();
    expect(screen.queryByText('Switch to reading')).not.toBeInTheDocument();
    expect(request).toHaveBeenCalledTimes(1);
    expect(onProgress).not.toHaveBeenCalled();
  });

  it('preserves read-only access', async () => {
    open(404, 'quiz_without_reading', true);
    expect(await screen.findByText('No separate reading is attached to this quiz.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Open quiz' })).not.toBeInTheDocument();
    expect(screen.getByText('Quiz inactive')).toBeVisible();
  });

  it.each([[403, 'quiz_without_reading'], [404, 'not_found']] as const)('retains other errors (%s)', async (status, code) => {
    open(status, code);
    expect(await screen.findByRole('alert')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Open quiz' })).not.toBeInTheDocument();
    expect(screen.getByText('Quiz inactive')).toBeVisible();
  });
});
