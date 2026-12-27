import { expect, it, vi } from 'vitest';
import type { ReviewInstanceFormDefinition } from '@/api/reviewInstances';

const adoptMigratedReviewBooking = vi.hoisted(() => vi.fn());
vi.mock('@/api/reviewInstances', async importOriginal => ({
  ...(await importOriginal<typeof import('@/api/reviewInstances')>()),
  adoptMigratedReviewBooking,
}));

import { adoptExistingMigratedMeeting } from './importedReviewBooking';

it('reuses a verified meeting for an in-progress imported Progress Review', async () => {
  const definition = {
    source: 'aptem', migratedForm: true, readOnly: false, previewOnly: false,
    localStatus: 'in-progress',
    instance: { id: 'imported-review:synthetic', learnerId: 42, status: 'in-progress',
      targetDate: '2027-01-15', completedAt: null },
    template: { reviewTypeCode: 'aptem_progress_review' },
    booking: { canAttach: true, booked: true, conflict: false, syncState: 'synced' },
  } as ReviewInstanceFormDefinition;
  const linked = { ...definition, booking: { ...definition.booking, canAttach: false } };
  adoptMigratedReviewBooking.mockResolvedValueOnce(linked);

  await expect(adoptExistingMigratedMeeting(definition, { viewingAsCoach: false }))
    .resolves.toBe(linked);
  expect(adoptMigratedReviewBooking).toHaveBeenCalledOnce();
  expect(adoptMigratedReviewBooking).toHaveBeenCalledWith(definition.instance.id, undefined);
});
