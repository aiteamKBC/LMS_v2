import { StrictMode } from 'react';
import { cleanup, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { CoachCalendarEvent } from './calendarEvents';

const loadImportedReviewForBooking = vi.hoisted(() => vi.fn());
vi.mock('./importedReviewBooking', async importOriginal => ({
  ...(await importOriginal<typeof import('./importedReviewBooking')>()),
  loadImportedReviewForBooking,
}));

import ImportedReviewBookingDialog from './ImportedReviewBookingDialog';

const originalShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal');
const originalClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'close');

function restoreMethod(name: string, original?: PropertyDescriptor) {
  if (original) Object.defineProperty(HTMLDialogElement.prototype, name, original);
  else Reflect.deleteProperty(HTMLDialogElement.prototype, name);
}

beforeEach(() => {
  loadImportedReviewForBooking.mockReset();
  loadImportedReviewForBooking.mockReturnValue(new Promise(() => undefined));
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', {
    configurable: true, value: function (this: HTMLDialogElement) { this.open = true; },
  });
  Object.defineProperty(HTMLDialogElement.prototype, 'close', {
    configurable: true, value: function (this: HTMLDialogElement) { this.open = false; },
  });
});

afterEach(() => {
  cleanup();
  restoreMethod('showModal', originalShowModal);
  restoreMethod('close', originalClose);
});

it('starts one imported booking load when StrictMode replays the opening effect', async () => {
  const event: CoachCalendarEvent = {
    id: 'imported-review:synthetic', eventKey: 'imported-review:synthetic', learnerId: 'learner-1',
    learner: 'Example Learner', source: 'mcr', type: 'coaching', title: 'Monthly Coaching Meeting',
    status: 'not-scheduled', reviewSource: 'aptem', importedReviewType: 'Monthly Coaching Meeting',
  };
  render(<StrictMode><ImportedReviewBookingDialog event={event} viewingAsCoach={false}
    onClose={() => undefined} onSaved={() => undefined} /></StrictMode>);

  await waitFor(() => expect(loadImportedReviewForBooking).toHaveBeenCalledTimes(1));
});
