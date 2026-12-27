import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { MigratedMeetingIntelligence } from './MigratedMeetingIntelligence';

vi.mock('./CoachMeetingArtifactsPanel', () => ({
  CoachMeetingArtifactsPanel: ({ canCheck, showCheckAction }: { canCheck: boolean; showCheckAction: boolean }) =>
    showCheckAction ? <button disabled={!canCheck}>Check Session</button> : null,
}));

describe('imported review session checks', () => {
  it.each(['scheduled', 'in-progress', 'awaiting-signature', 'completed'])(
    'keeps Check Session available for the assigned coach at %s', status => {
      render(<MigratedMeetingIntelligence instanceId="imported-review:synthetic" family="aptem_mcm"
        status={status} viewAs={false} meetingLink="https://example.invalid/meeting" />);
      expect(screen.getByRole('button', { name: 'Check Session' })).toBeEnabled();
    },
  );

  it('keeps view-as and conflicting templates unable to check', () => {
    const { rerender } = render(<MigratedMeetingIntelligence instanceId="imported-review:synthetic"
      family="aptem_mcm" status="completed" viewAs meetingLink="https://example.invalid/meeting" />);
    expect(screen.queryByRole('button', { name: 'Check Session' })).not.toBeInTheDocument();
    rerender(<MigratedMeetingIntelligence instanceId="imported-review:synthetic"
      family="aptem_mcm" status="completed" viewAs={false} readOnly meetingLink="https://example.invalid/meeting" />);
    expect(screen.queryByRole('button', { name: 'Check Session' })).not.toBeInTheDocument();
  });
});
