import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { LearningCatalogue } from './LearningCatalogue';
import type { Subject } from './learningSummary';

describe('Learning catalogue continuation', () => {
  it('offers the assigned subject when it has no activities', () => {
    const subject: Subject = { id: 'current:1', title: 'Assigned module', source: 'current', activities: [] };
    const onContinue = vi.fn();
    render(<MemoryRouter><LearningCatalogue summary={{ subjects: [subject], subjectCount: 1, activityCount: 0, completedActivityCount: 0, percent: 0 }}
      search="" onSearch={vi.fn()} current={subject} renderCard={() => null} onContinue={onContinue}
      moduleStartDate={() => null} total={0} done={0} percent={0} /></MemoryRouter>);

    const shortcuts = screen.getByRole('complementary', { name: 'Learning shortcuts' });
    expect(within(shortcuts).getByText('0 of 0 activities')).toBeVisible();
    fireEvent.click(within(shortcuts).getByRole('button', { name: 'Continue learning' }));
    expect(onContinue).toHaveBeenCalledWith(subject);
  });
});
